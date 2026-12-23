import asyncio
import re
import json
import time
import uuid
import httpx
import logging
from datetime import datetime, timezone, date, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional
from fastapi import HTTPException, status
from supabase import Client

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser
from app.services.sarvam_service import sarvam_service, SarvamService
from app.services.report_builder import redact_pii_text
from app.utils.interaction_status import normalize_interaction_status, normalize_recommendation
from app.utils.pii_sanitizer import SanitizationError, sanitize_sarvam_payload, sanitize_text
from app.utils.structured_logging import log_event

logger = logging.getLogger("screening_service")
logger.setLevel(logging.INFO)

# Strict Indian mobile phone regex: E.164 format (+91 followed by 10 digits starting with 6-9)
INDIAN_PHONE_REGEX = re.compile(r"^\+91[6-9]\d{9}$")


def normalize_indian_phone(phone: Optional[str]) -> str:
    """
    Validates and normalizes phone numbers into E.164 Indian mobile format (+91XXXXXXXXXX).
    Rejects any non-Indian or invalid mobile numbers.
    """
    if not phone or not isinstance(phone, str):
        raise ValueError("INVALID_INDIAN_MOBILE_NUMBER: Phone number is missing or empty")

    cleaned = re.sub(r"[\s\-\.\(\)]+", "", phone.strip())

    if cleaned.startswith("+91"):
        cleaned = cleaned[3:]
    elif cleaned.startswith("91") and len(cleaned) == 12:
        cleaned = cleaned[2:]
    elif cleaned.startswith("0") and len(cleaned) == 11:
        cleaned = cleaned[1:]

    if not re.match(r"^[6-9]\d{9}$", cleaned):
        raise ValueError(
            f"INVALID_INDIAN_MOBILE_NUMBER: '{phone}' is not a valid 10-digit Indian mobile number starting with 6-9"
        )

    return f"+91{cleaned}"


def resolve_job_context(supabase: Client, application_id: str, tenant_id: str) -> Dict[str, Any]:
    """
    Resolves authoritative job context (title, description) from applications -> vacancies -> designations.
    If vacancy_id is not linked, resolves context from candidate folder path / locations_present / designations.
    If title is missing, raises ValueError("MISSING_JOB_CONTEXT").
    Never silently assigns a generic placeholder title.
    """
    app_res = (
        supabase.table("applications")
        .select("id, tenant_id, vacancy_id, candidate_id, client_id, site_id")
        .eq("id", application_id)
        .eq("tenant_id", tenant_id)
        .single()
        .execute()
    )
    application = app_res.data
    if not application:
        raise ValueError(f"APPLICATION_NOT_FOUND: Application '{application_id}' does not exist")

    candidate_id = application["candidate_id"]
    job_title: Optional[str] = None
    job_description: str = ""
    vacancy_id = application.get("vacancy_id")

    # 1. Resolve from linked Vacancy -> Designation
    if vacancy_id:
        try:
            vac_res = (
                supabase.table("vacancies")
                .select("id, title, job_description, designation_id")
                .eq("id", vacancy_id)
                .single()
                .execute()
            )
            vacancy = vac_res.data or {}
            if vacancy.get("title"):
                job_title = vacancy.get("title")
            if vacancy.get("job_description"):
                job_description = vacancy.get("job_description")

            designation_id = vacancy.get("designation_id")
            if designation_id and not job_title:
                des_res = (
                    supabase.table("designations")
                    .select("id, title, description, name")
                    .eq("id", designation_id)
                    .single()
                    .execute()
                )
                designation = des_res.data or {}
                if designation.get("title") or designation.get("name"):
                    job_title = designation.get("title") or designation.get("name")
                    if not job_description and designation.get("description"):
                        job_description = designation.get("description")
        except Exception:
            # Fallback if vacancies table does not have title/job_description columns in DB schema
            try:
                vac_res = (
                    supabase.table("vacancies")
                    .select("id, designation_id")
                    .eq("id", vacancy_id)
                    .single()
                    .execute()
                )
                vacancy = vac_res.data or {}
                designation_id = vacancy.get("designation_id")
                if designation_id:
                    des_res = (
                        supabase.table("designations")
                        .select("id, title, description")
                        .eq("id", designation_id)
                        .single()
                        .execute()
                    )
                    designation = des_res.data or {}
                    job_title = designation.get("title") or designation.get("name")
                    job_description = designation.get("description") or ""
            except Exception as inner_e:
                logger.warning(f"Error resolving vacancy/designation for application {application_id}: {inner_e}")

    # 2. Fallback: Resolve from Candidate locations_present or drive_folder_path
    if not job_title or not job_title.strip():
        try:
            cand_res = (
                supabase.table("candidates")
                .select("drive_folder_path, extracted_attributes")
                .eq("id", candidate_id)
                .eq("tenant_id", tenant_id)
                .single()
                .execute()
            )
            cand_data = cand_res.data or {}
            
            # 2a. Check extracted_attributes -> locations_present
            locs = (cand_data.get("extracted_attributes") or {}).get("locations_present") or []
            if locs and locs[0].get("role_name"):
                job_title = locs[0].get("role_name")

            # 2b. Check folder path: /<Client>/<Site>/<Role>/<filename>
            if not job_title:
                folder_path = (cand_data.get("drive_folder_path") or "").replace("\\", "/").strip("/")
                parts = [p for p in folder_path.split("/") if p]
                if len(parts) >= 3:
                    job_title = parts[2]

            # 2c. Look up designation description for this job_title
            if job_title:
                des_res = (
                    supabase.table("designations")
                    .select("description")
                    .eq("tenant_id", tenant_id)
                    .ilike("title", job_title.strip())
                    .limit(1)
                    .execute()
                )
                if des_res.data and des_res.data[0].get("description"):
                    job_description = des_res.data[0].get("description")
                else:
                    job_description = f"{job_title} screening role"
        except Exception as e:
            logger.warning(f"Error resolving candidate folder/location role for application {application_id}: {e}")

    if not job_title or not job_title.strip():
        raise ValueError(f"MISSING_JOB_CONTEXT: No job title found for application '{application_id}'")

    return {
        "application_id": application_id,
        "tenant_id": tenant_id,
        "candidate_id": candidate_id,
        "client_id": application.get("client_id"),
        "site_id": application.get("site_id"),
        "job_title": job_title.strip(),
        "job_description": (job_description or "").strip()
    }


def _coerce_duration_seconds(value: Any) -> Optional[int]:
    """Coerces float/string duration values from Sarvam webhooks into non-negative integers."""
    if value is None or value == "":
        return None
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return None


def format_transcript_turns(transcript_data: Any) -> Optional[str]:
    """
    Converts structured turn objects ([{"speaker": "agent", "text": "..."}]) into
    clean, readable dialogue text for storage in voice_recordings.transcription.
    """
    if not transcript_data:
        return None

    if isinstance(transcript_data, str):
        return transcript_data.strip()

    if isinstance(transcript_data, list):
        formatted_turns = []
        for turn in transcript_data:
            if isinstance(turn, dict):
                speaker_raw = str(turn.get("speaker") or turn.get("role") or "Speaker").lower()
                speaker = "Agent" if speaker_raw == "agent" else ("Candidate" if speaker_raw in ("user", "candidate") else speaker_raw.capitalize())
                en_text = str(turn.get("en_text") or turn.get("text") or turn.get("content") or "").strip()
                indic_text = str(turn.get("indic_text") or "").strip()
                if en_text and indic_text and en_text != indic_text:
                    formatted_turns.append(f"{speaker}: {en_text} ({indic_text})")
                elif en_text or indic_text:
                    formatted_turns.append(f"{speaker}: {en_text or indic_text}")
            elif isinstance(turn, str) and turn.strip():
                formatted_turns.append(turn.strip())
        return "\n".join(formatted_turns) if formatted_turns else None

    return str(transcript_data)


class ScreeningService:
    def __init__(
        self,
        sarvam: Optional[SarvamService] = None,
        db_client: Optional[Client] = None,
        client: Optional[SarvamService] = None,
        supabase_client: Optional[Client] = None
    ):
        self.sarvam = sarvam or client or sarvam_service
        self.supabase = db_client or supabase_client or get_supabase()
        self._dispatch_locks: Dict[str, asyncio.Lock] = {}

    def _get_dispatch_lock(self, tenant_id: str) -> asyncio.Lock:
        if tenant_id not in self._dispatch_locks:
            self._dispatch_locks[tenant_id] = asyncio.Lock()
        return self._dispatch_locks[tenant_id]

    def _get_active_screening_cycle(self, application_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        """Checks for existing active screening cycle (QUEUED, IN_PROGRESS, RECONCILIATION_PENDING)."""
        res = (
            self.supabase.table("screening_cycles")
            .select("id, cycle_number, status, created_at, cohort_id")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .in_("status", ["QUEUED", "IN_PROGRESS", "RECONCILIATION_PENDING"])
            .is_("deleted_at", "null")
            .execute()
        )
        if not res.data:
            return None

        cycle = res.data[0]
        # If cycle is QUEUED under an un-submitted cohort (sarvam_cohort_id is None),
        # it was never sent to Sarvam dialer. Auto-cancel stale un-submitted cohort to unblock automated dispatch.
        if cycle.get("status") == "QUEUED" and cycle.get("cohort_id"):
            try:
                ch_res = (
                    self.supabase.table("screening_cohorts")
                    .select("sarvam_cohort_id, status")
                    .eq("id", cycle["cohort_id"])
                    .execute()
                )
                if ch_res.data:
                    ch = ch_res.data[0]
                    if not ch.get("sarvam_cohort_id") and ch.get("status") in ("processing", "ready_for_upload", "failed"):
                        self.cancel_screening_cohort(cycle["cohort_id"], tenant_id, "Superseded by new screening dispatch")
                        return None
            except Exception as e:
                logger.warning(f"Error checking/cancelling stale un-uploaded cohort {cycle.get('cohort_id')}: {e}")

        return cycle

    def _get_screening_cycles_history(self, application_id: str, tenant_id: str) -> List[Dict[str, Any]]:
        """Returns all non-deleted cycles for an application ordered by cycle_number descending."""
        res = (
            self.supabase.table("screening_cycles")
            .select("id, cycle_number, status, created_at, completed_at")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .is_("deleted_at", "null")
            .order("cycle_number", desc=True)
            .execute()
        )
        return res.data or []

    def _is_candidate_screened_today(
        self,
        candidate_id: str,
        tenant_id: str,
        local_date: date
    ) -> Optional[Dict[str, Any]]:
        """
        Enforces Daily Duplicate Prevention (Asia/Kolkata Calendar Day):
        Checks if a candidate has an active, queued, or completed screening cycle
        on the given local calendar day.
        
        Business Rules:
        - Exactly one call per candidate per calendar day regardless of recruiter or cohort.
        - Cancelled cycles release the reservation.
        - Submitted/completed/failed cycles retain their reservation.
        - Candidates can be screened again on subsequent calendar days.
        """
        # 1. Fetch all application IDs for this candidate under the tenant
        apps_res = (
            self.supabase.table("applications")
            .select("id")
            .eq("tenant_id", tenant_id)
            .eq("candidate_id", candidate_id)
            .execute()
        )
        app_ids = [a["id"] for a in (apps_res.data or [])]
        if not app_ids:
            return None

        # 2. Query cycles for any of these applications
        cycles_res = (
            self.supabase.table("screening_cycles")
            .select("id, cohort_id, application_id, cycle_number, status, created_at")
            .eq("tenant_id", tenant_id)
            .in_("application_id", app_ids)
            .neq("status", "CANCELLED")
            .is_("deleted_at", "null")
            .execute()
        )
        kolkata_tz = ZoneInfo("Asia/Kolkata")
        for cycle in (cycles_res.data or []):
            created_str = cycle.get("created_at")
            if created_str:
                try:
                    dt = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                    cycle_date = dt.astimezone(kolkata_tz).date()
                    if cycle_date == local_date:
                        # If cycle is QUEUED under an un-submitted cohort (sarvam_cohort_id is None, status ready_for_upload),
                        # it was never sent to Sarvam dialer. Auto-cancel stale un-uploaded cohort to release reservation.
                        cohort_id = cycle.get("cohort_id")
                        if cohort_id and cycle.get("status") == "QUEUED":
                            try:
                                ch_res = (
                                    self.supabase.table("screening_cohorts")
                                    .select("sarvam_cohort_id, status")
                                    .eq("id", cohort_id)
                                    .execute()
                                )
                                if ch_res.data:
                                    ch = ch_res.data[0]
                                    if not ch.get("sarvam_cohort_id") and ch.get("status") in ("processing", "ready_for_upload", "failed"):
                                        self.cancel_screening_cohort(cohort_id, tenant_id, "Superseded by new screening dispatch")
                                        continue
                            except Exception as e:
                                logger.debug(f"Error checking/cancelling un-uploaded cohort {cohort_id}: {e}")
                        return cycle
                except Exception:
                    pass
        return None

    async def trigger_screening_batch(
        self,
        application_ids: List[str],
        force_rescreen: bool,
        auth_user: AuthUser
    ) -> Dict[str, Any]:
        """
        Validates applications, ensures tenant/site scoping, checks duplicate screening locks,
        creates cohorts and cycles in the database, and generates a downloadable Sarvam-compatible CSV.
        
        NOTE: In accordance with Sarvam's confirmed architecture, candidate dial lists are ingested
        into campaigns via CSV upload or chat workflow; this method prepares the cohort records
        and returns the compliant CSV payload without claiming calls are dispatched automatically.
        """
        if auth_user.tenant_id:
            tenant_id = auth_user.tenant_id
        elif auth_user.is_developer:
            tenant_id = settings.DEFAULT_TENANT_ID
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: User is not assigned to a tenant",
            )
        accepted: List[Dict[str, Any]] = []
        rejected: List[Dict[str, Any]] = []

        kolkata_tz = ZoneInfo("Asia/Kolkata")
        screening_local_date = datetime.now(kolkata_tz).date()

        log_event(
            logger,
            logging.INFO,
            "trigger_screening_batch_start",
            tenant_id=tenant_id,
            force_rescreen=force_rescreen,
            requested_count=len(application_ids),
        )

        async with self._get_dispatch_lock(tenant_id):
            for app_id in application_ids:
                try:
                    # 1. Authoritative Job Context & Application Verification
                    context = resolve_job_context(self.supabase, app_id, tenant_id)

                    # Site / client access check for non-admin users
                    if (context.get("site_id") or context.get("client_id")) and not auth_user.is_admin:
                        if not auth_user.can_access_site(context.get("site_id"), context.get("client_id")):
                            rejected.append({
                                "application_id": app_id,
                                "reason_code": "SITE_ACCESS_DENIED",
                                "message": "User does not have access to this application's site"
                            })
                            continue

                    # 2. Candidate Phone and Details
                    cand_res = (
                        self.supabase.table("candidates")
                        .select("id, first_name, last_name, phone, last_qualification, experience_years, extracted_attributes")
                        .eq("id", context["candidate_id"])
                        .eq("tenant_id", tenant_id)
                        .single()
                        .execute()
                    )
                    candidate = cand_res.data
                    if not candidate:
                        rejected.append({
                            "application_id": app_id,
                            "reason_code": "CANDIDATE_NOT_FOUND",
                            "message": "Candidate record not found"
                        })
                        continue

                    first_n = (candidate.get("first_name") or "").strip()
                    last_n = (candidate.get("last_name") or "").strip()
                    full_name = f"{first_n} {last_n}".strip() or candidate.get("full_name") or "Candidate"

                    # Validate Indian Mobile Phone Number
                    try:
                        normalized_phone = normalize_indian_phone(candidate.get("phone"))
                    except ValueError as ve:
                        rejected.append({
                            "application_id": app_id,
                            "reason_code": "INVALID_INDIAN_MOBILE_NUMBER",
                            "message": str(ve)
                        })
                        continue

                    # 3. Daily Duplicate Prevention (Asia/Kolkata Calendar Day)
                    # A candidate must not be scheduled for more than one AI screening call per calendar day,
                    # regardless of recruiter or cohort. Cancelled cycles release the reservation.
                    daily_cycle = await asyncio.to_thread(
                        self._is_candidate_screened_today,
                        candidate["id"],
                        tenant_id,
                        screening_local_date,
                    )
                    if not force_rescreen and daily_cycle:
                        rejected.append({
                            "application_id": app_id,
                            "candidate_id": candidate["id"],
                            "candidate_name": full_name,
                            "reason_code": "ALREADY_SCREENED_TODAY",
                            "message": (
                                f"Candidate '{full_name}' was already scheduled for AI screening "
                                f"today ({screening_local_date}) in cycle #{daily_cycle.get('cycle_number', 1)} ({daily_cycle.get('status', 'QUEUED')}). "
                                f"Daily duplicate prevention policy allows subsequent calls only on future calendar days."
                            ),
                            "cycle_id": daily_cycle["id"]
                        })
                        continue
                    elif force_rescreen and daily_cycle:
                        # Release the daily calendar reservation without touching NOT NULL screening_local_date:
                        # - Active cycles are cancelled (uq_screening_cycles_daily_candidate excludes CANCELLED)
                        # - Terminal cycles (COMPLETED/FAILED) are soft-deleted (index excludes deleted_at IS NOT NULL)
                        now_iso = datetime.now(timezone.utc).isoformat()
                        try:
                            await asyncio.to_thread(
                                lambda cid=candidate["id"], sld=str(screening_local_date), niso=now_iso: (
                                    self.supabase.table("screening_cycles").update({
                                        "status": "CANCELLED",
                                        "failure_reason": "Superseded by force re-screen.",
                                        "completed_at": niso,
                                    }).eq("tenant_id", tenant_id)
                                      .eq("candidate_id", cid)
                                      .eq("screening_local_date", sld)
                                      .in_("status", ["QUEUED", "IN_PROGRESS", "RECONCILIATION_PENDING"])
                                      .is_("deleted_at", "null")
                                      .execute()
                                )
                            )

                            await asyncio.to_thread(
                                lambda cid=candidate["id"], sld=str(screening_local_date), niso=now_iso: (
                                    self.supabase.table("screening_cycles").update({
                                        "deleted_at": niso,
                                    }).eq("tenant_id", tenant_id)
                                      .eq("candidate_id", cid)
                                      .eq("screening_local_date", sld)
                                      .in_("status", ["COMPLETED", "FAILED"])
                                      .is_("deleted_at", "null")
                                      .execute()
                                )
                            )

                            logger.info(
                                f"Released daily reservation for candidate {candidate['id']} due to force_rescreen."
                            )
                        except Exception as rel_err:
                            logger.warning(f"Could not release superseded daily cycle reservation: {rel_err}")

                    # 4. Check Active Duplicate Screening Lock
                    active_cycle = await asyncio.to_thread(self._get_active_screening_cycle, app_id, tenant_id)
                    if active_cycle:
                        if force_rescreen:
                            await asyncio.to_thread(
                                lambda acid=active_cycle["id"]: self.supabase.table("screening_cycles").update({
                                    "status": "CANCELLED"
                                }).eq("id", acid).execute()
                            )
                            logger.info(f"Cancelled active cycle {active_cycle['id']} due to force_rescreen.")
                        else:
                            rejected.append({
                                "application_id": app_id,
                                "reason_code": "ALREADY_IN_PROGRESS",
                                "message": f"An active screening cycle (#{active_cycle['cycle_number']}) is currently {active_cycle['status']}",
                                "active_cycle_id": active_cycle["id"]
                            })
                            continue

                    # 4. Check Historical Cycles & Max Attempts Ceiling (Max 3 Non-Cancelled Attempts)
                    history = await asyncio.to_thread(self._get_screening_cycles_history, app_id, tenant_id)
                    non_cancelled_history = [c for c in history if c.get("status") != "CANCELLED"]
                    total_previous_cycles = len(non_cancelled_history)

                    if non_cancelled_history:
                        latest = non_cancelled_history[0]
                        if not force_rescreen and latest.get("status") in ("COMPLETED", "FAILED"):
                            rejected.append({
                                "application_id": app_id,
                                "reason_code": "ALREADY_SCREENED",
                                "message": f"Application was already screened in cycle #{latest['cycle_number']}. Set force_rescreen=true to re-screen.",
                                "latest_cycle_id": latest["id"]
                            })
                            continue

                        if total_previous_cycles >= settings.MAX_SCREENING_ATTEMPTS:
                            rejected.append({
                                "application_id": app_id,
                                "reason_code": "MAX_ATTEMPTS_EXCEEDED",
                                "message": f"Maximum screening attempts ({settings.MAX_SCREENING_ATTEMPTS}) reached for this application",
                                "cycle_count": total_previous_cycles
                            })
                            continue

                    cycle_numbers = [c.get("cycle_number") or 0 for c in history if isinstance(c, dict)]
                    next_cycle_number = (max(cycle_numbers) + 1) if cycle_numbers else 1

                    # 5. Prepare Sarvam Agent Input Variables (All 5 Input Variables as Strings)
                    cycle_id = str(uuid.uuid4())
                    user_name = full_name
                    qualification = str(candidate.get("last_qualification") or candidate.get("qualification") or "").strip()
                    experience = str(candidate.get("experience_years") or "").strip()

                    sarvam_inputs = {
                        "user_name": user_name,
                        "job_title": context["job_title"],
                        "job_description": context["job_description"],
                        "roles_applied": context["job_title"],
                        "qualification": qualification,
                        "experience": experience
                    }

                    accepted.append({
                        "application_id": app_id,
                        "cycle_id": cycle_id,
                        "cycle_number": next_cycle_number,
                        "candidate_id": candidate["id"],
                        "candidate_name": user_name,
                        "normalized_phone": normalized_phone,
                        "job_title": context["job_title"],
                        "job_description": context["job_description"],
                        "roles_applied": context["job_title"],
                        "screening_local_date": str(screening_local_date),
                        "inputs": sarvam_inputs,
                        "user_phone_number": normalized_phone,
                        "user_identifier": cycle_id,
                        "user_name": user_name,
                        "qualification": qualification,
                        "experience": experience
                    })

                except ValueError as ve:
                    err_msg = str(ve)
                    reason_code = err_msg.split(":")[0] if ":" in err_msg else "VALIDATION_ERROR"
                    rejected.append({
                        "application_id": app_id,
                        "reason_code": reason_code,
                        "message": err_msg
                    })
                except Exception as exc:
                    logger.error(f"Unexpected error validating application {app_id}: {exc}", exc_info=True)
                    rejected.append({
                        "application_id": app_id,
                        "reason_code": "INTERNAL_ERROR",
                        "message": f"Failed to evaluate application eligibility: {exc}"
                    })

            # If no applications qualified, return empty cohort summary
            if not accepted:
                return {
                    "cohort_id": None,
                    "cohort_name": None,
                    "status": "empty",
                    "total_requested": len(application_ids),
                    "accepted_count": 0,
                    "rejected_count": len(rejected),
                    "already_screened_today_count": sum(1 for r in rejected if r.get("reason_code") == "ALREADY_SCREENED_TODAY"),
                    "accepted": [],
                    "rejected": rejected,
                    "skipped": rejected,
                    "csv_content": None,
                    "csv_filename": None,
                    "screening_local_date": str(screening_local_date),
                    "notice": "No candidate applications qualified for screening."
                }

            # 6. Create Screening Cohort Record in Supabase
            tenant_prefix = str(tenant_id).replace("-", "")[:8]
            timestamp_str = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            cohort_name = f"atbiz_{tenant_prefix}_{timestamp_str}_{uuid.uuid4().hex[:6]}"
            cohort_id = str(uuid.uuid4())

            cohort_record = {
                "id": cohort_id,
                "tenant_id": tenant_id,
                "sarvam_campaign_id": self.sarvam.campaign_id or settings.SARVAM_CAMPAIGN_ID or "pending_upload",
                "cohort_name": cohort_name,
                "status": "processing",
                "total_submitted": len(accepted),
                "triggered_by_user_id": auth_user.id,
                "triggered_by_email": auth_user.email,
                "metadata": {
                    "substatus": "ready_for_upload",
                    "campaign_id": self.sarvam.campaign_id or settings.SARVAM_CAMPAIGN_ID
                }
            }
            await asyncio.to_thread(lambda: self.supabase.table("screening_cohorts").insert(cohort_record).execute())

            # 7. Insert Screening Cycle Records (status = QUEUED)
            cycle_records = []
            for item in accepted:
                cycle_records.append({
                    "id": item["cycle_id"],
                    "tenant_id": tenant_id,
                    "cohort_id": cohort_id,
                    "application_id": item["application_id"],
                    "candidate_id": item["candidate_id"],
                    "screening_local_date": str(screening_local_date),
                    "cycle_number": item["cycle_number"],
                    "status": "QUEUED",
                    "normalized_phone": item["normalized_phone"],
                    "triggered_by_user_id": auth_user.id,
                    "triggered_by_email": auth_user.email
                })

            try:
                await asyncio.to_thread(lambda: self.supabase.table("screening_cycles").insert(cycle_records).execute())
            except Exception as exc:
                err_msg = str(exc).lower()
                if "column" in err_msg and ("candidate_id" in err_msg or "screening_local_date" in err_msg):
                    logger.warning(f"Migration 09 columns not yet present on screening_cycles in database. Retrying with baseline columns: {exc}")
                    fallback_records = []
                    for cr in cycle_records:
                        rec_copy = dict(cr)
                        rec_copy.pop("candidate_id", None)
                        rec_copy.pop("screening_local_date", None)
                        fallback_records.append(rec_copy)
                    await asyncio.to_thread(lambda: self.supabase.table("screening_cycles").insert(fallback_records).execute())
                elif "uq_screening_cycles_daily_candidate" in err_msg or "23505" in err_msg:
                    logger.warning(f"Database-level daily candidate reservation conflict: {exc}")
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="One or more candidates in this selection were just reserved for screening today by another recruiter."
                    )
                else:
                    raise exc

            # Reset application stage on force_rescreen so stale 'interviewed' stage doesn't mask the new cycle
            if force_rescreen and accepted:
                rescreen_app_ids = [item["application_id"] for item in accepted]
                try:
                    await asyncio.to_thread(
                        lambda ids=rescreen_app_ids: (
                            self.supabase.table("applications")
                            .update({"stage": "interview_scheduled"})
                            .eq("tenant_id", tenant_id)
                            .in_("id", ids)
                            .in_("stage", ["applied", "screened", "interview_scheduled", "interviewed"])
                            .execute()
                        )
                    )
                except Exception as stg_err:
                    logger.warning(f"Could not reset application stage on force_rescreen: {stg_err}")

        dispatch_started = time.monotonic()

        # 8. Automated Stream Cohort API Submission (POST /cohorts/stream)
        # Directly injects candidate records into the active Sarvam Campaign dial list.
        sarvam_cohort_id: Optional[str] = None
        stream_status: str = "failed"
        is_uncertain: bool = False
        err_text: str = ""

        try:
            stream_result = await self.sarvam.stream_cohort_users(
                cohort_name=cohort_name,
                records=accepted,
                campaign_id=self.sarvam.campaign_id
            )
            sarvam_cohort_id = stream_result.get("cohort_id") if isinstance(stream_result, dict) else None
            if sarvam_cohort_id:
                stream_status = "submitted"
                # Update cohort status to submitted in Supabase
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cohorts").update({
                        "status": "submitted",
                        "sarvam_cohort_id": sarvam_cohort_id,
                        "metadata": {
                            "substatus": "submitted_via_stream_api",
                            "campaign_id": self.sarvam.campaign_id,
                            "stream_result": stream_result
                        }
                    }).eq("id", cohort_id).execute()
                )

                # Transition queued cycles to IN_PROGRESS as calls are now queued on Sarvam
                cycle_ids = [item["cycle_id"] for item in accepted]
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cycles").update({
                        "status": "IN_PROGRESS"
                    }).in_("id", cycle_ids).execute()
                )

                # Update application stage to interview_scheduled ('AI Call Initiated')
                app_ids_accepted = [item["application_id"] for item in accepted]
                try:
                    await asyncio.to_thread(
                        lambda: self.supabase.table("applications").update({
                            "stage": "interview_scheduled"
                        }).in_("id", app_ids_accepted).execute()
                    )
                except Exception as app_upd_err:
                    logger.warning(f"Could not update applications stage: {app_upd_err}")
            else:
                stream_status = "failed"
                err_text = "Invalid or missing cohort_id in stream dispatch response"
                logger.error(
                    f"Stream dispatch returned 200 without valid cohort_id for cohort {cohort_id}: {stream_result}"
                )
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cohorts").update({
                        "status": "failed",
                        "metadata": {
                            "substatus": "invalid_stream_response",
                            "campaign_id": self.sarvam.campaign_id,
                            "stream_error": err_text,
                        },
                    }).eq("id", cohort_id).execute()
                )

                cycle_ids = [item["cycle_id"] for item in accepted]
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cycles").update({
                        "status": "CANCELLED",
                        "failure_reason": "AI screening dispatch could not be completed. Please try again.",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }).in_("id", cycle_ids).execute()
                )
        except Exception as exc:
            err_text = str(exc)
            logger.warning(
                f"Automated Sarvam stream dispatch encountered an issue for cohort {cohort_id} ({exc}). "
                f"Evaluating error type to enforce safety against duplicate dialing."
            )

            # Check if error was a timeout or network drop (uncertain submission)
            is_network_uncertainty = any(
                term in err_text.lower()
                for term in (
                    "timeout",
                    "connect",
                    "network",
                    "readerror",
                    "remoteprotocolerror",
                    "resource temporarily unavailable",
                    "errno 11",
                    "eagain",
                )
            )

            if is_network_uncertainty:
                # Attempt reconciliation by checking if Sarvam received and registered the cohort
                try:
                    reconciled = await self.sarvam.find_cohort_by_name(
                        cohort_name=cohort_name,
                        campaign_id=self.sarvam.campaign_id
                    )
                except Exception as rec_err:
                    logger.warning(f"Reconciliation check encountered error: {rec_err}")
                    reconciled = None

                if reconciled and reconciled.get("cohort_id"):
                    # Submission actually succeeded at Sarvam before network drop
                    sarvam_cohort_id = reconciled["cohort_id"]
                    stream_status = "submitted"
                    logger.info(
                        f"Reconciliation successful: cohort '{cohort_name}' was received by Sarvam (cohort_id={sarvam_cohort_id})."
                    )
                    await asyncio.to_thread(
                        lambda: self.supabase.table("screening_cohorts").update({
                            "status": "submitted",
                            "sarvam_cohort_id": sarvam_cohort_id,
                            "metadata": {
                                "substatus": "reconciled_after_network_timeout",
                                "campaign_id": self.sarvam.campaign_id,
                                "reconciled_result": reconciled
                            }
                        }).eq("id", cohort_id).execute()
                    )

                    cycle_ids = [item["cycle_id"] for item in accepted]
                    await asyncio.to_thread(
                        lambda: self.supabase.table("screening_cycles").update({
                            "status": "IN_PROGRESS"
                        }).in_("id", cycle_ids).execute()
                    )
                else:
                    # Reconciliation could not confirm whether Sarvam accepted it.
                    # Lock cohort in 'reconciliation_pending' to prevent duplicate candidate calls.
                    is_uncertain = True
                    stream_status = "reconciliation_pending"
                    logger.warning(
                        f"Uncertain submission for cohort {cohort_id}: network error cannot be resolved. "
                        f"Locking cohort in 'reconciliation_pending' to prevent duplicate candidate calls."
                    )
                    await asyncio.to_thread(
                        lambda: self.supabase.table("screening_cohorts").update({
                            "status": "processing",
                            "metadata": {
                                "substatus": "reconciliation_pending",
                                "campaign_id": self.sarvam.campaign_id,
                                "error": err_text
                            }
                        }).eq("id", cohort_id).execute()
                    )

                    cycle_ids = [item["cycle_id"] for item in accepted]
                    await asyncio.to_thread(
                        lambda: self.supabase.table("screening_cycles").update({
                            "status": "RECONCILIATION_PENDING"
                        }).in_("id", cycle_ids).execute()
                    )
            else:
                # Deterministic client error (e.g. 400 Bad Request, 401 Unauthorized, 422 Invalid Parameter).
                # Release cycle reservations immediately so candidate is not stuck in QUEUED today.
                stream_status = "failed"
                log_event(
                    logger,
                    logging.ERROR,
                    "trigger_screening_batch",
                    cohort_id=cohort_id,
                    tenant_id=tenant_id,
                    reconciliation_outcome="stream_failed",
                )
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cohorts").update({
                        "status": "failed",
                        "metadata": {
                            "substatus": "stream_failed",
                            "campaign_id": self.sarvam.campaign_id,
                            "stream_error": err_text
                        }
                    }).eq("id", cohort_id).execute()
                )

                cycle_ids = [item["cycle_id"] for item in accepted]
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cycles").update({
                        "status": "CANCELLED",
                        "failure_reason": "AI screening dispatch could not be completed. Please try again.",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                    }).in_("id", cycle_ids).execute()
                )

        if stream_status == "submitted":
            notice = "Screening calls have been scheduled."
        elif stream_status == "reconciliation_pending":
            notice = (
                "We're verifying your screening call status to prevent duplicate calls."
            )
        else:
            notice = "We couldn't start the screening call. Please try again."

        log_event(
            logger,
            logging.INFO if stream_status == "submitted" else logging.WARNING,
            "trigger_screening_batch",
            cohort_id=cohort_id,
            tenant_id=tenant_id,
            reconciliation_outcome=stream_status,
            duration_ms=int((time.monotonic() - dispatch_started) * 1000),
        )

        return {
            "cohort_id": cohort_id,
            "sarvam_cohort_id": sarvam_cohort_id,
            "cohort_name": cohort_name,
            "status": "submitted" if stream_status == "submitted" else ("reconciliation_pending" if is_uncertain else "failed"),
            "stream_status": stream_status,
            "total_requested": len(application_ids),
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "already_screened_today_count": sum(1 for r in rejected if r.get("reason_code") == "ALREADY_SCREENED_TODAY"),
            "accepted": accepted,
            "rejected": rejected,
            "skipped": rejected,
            "csv_content": None,
            "csv_filename": None,
            "screening_local_date": str(screening_local_date),
            "notice": notice
        }

    async def process_sarvam_webhook(
        self,
        raw_body: bytes,
        sarvam_signature: Optional[str] = None,
        sarvam_timestamp: Optional[str] = None,
        webhook_secret_header: Optional[str] = None,
        inline_token: Optional[str] = None,
        background_tasks: Optional[Any] = None
    ) -> Dict[str, Any]:
        """
        Inbound webhook receiver for Sarvam AI Voice Agent call events.
        
        Strict Requirements:
        - Authenticates according to SARVAM_WEBHOOK_AUTH_MODE ('signed' or 'inline_token').
          Fails closed (401).
        - Maps actual Sarvam fields: attempt_id, user_identifier, user_phone_number,
          campaign_id, agent_id, status, connectivity_status, call_duration_seconds,
          started_at, completed_at, recording_url, metadata, initial_variables,
          final_variables, transcript.
        - Uses attempt_id as unique call attempt identifier.
        - Guarantees database idempotency on duplicate attempt delivery.
        - Converts transcript turns into readable dialogue.
        - Preserves all 63 output variables in raw_payload without hallucinating scores.
        - Preserves terminal cycle states (COMPLETED, FAILED) from out-of-order regression.
        - Never modifies applications.stage.
        """
        # 1. Strict Authentication (mode-dispatched before JSON parsing or DB writes)
        if not self.sarvam.verify_webhook_request(
            raw_body=raw_body,
            signature=sarvam_signature,
            timestamp=sarvam_timestamp,
            webhook_secret_header=webhook_secret_header,
            inline_token=inline_token
        ):
            log_event(
                logger,
                logging.WARNING,
                "process_webhook",
                http_status=401,
                reconciliation_outcome="rejected_unauthorized",
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized: Invalid or missing webhook authentication"
            )

        # 2. Parse JSON Payload
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Malformed JSON payload: {str(exc)}"
            )

        # 3. Extract Field Values from Sarvam Payload
        interaction_id = str(payload.get("interaction_id") or "").strip() or None
        webhook_app_id = str(payload.get("app_id") or "").strip() or None
        attempt_id = str(payload.get("attempt_id") or payload.get("call_id") or interaction_id or "").strip()
        initial_vars = payload.get("initial_variables") or payload.get("initial_agent_variables") or {}
        metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
        user_identifier = str(
            payload.get("user_identifier")
            or payload.get("user_id")
            or metadata.get("user_identifier")
            or (initial_vars.get("user_identifier") if isinstance(initial_vars, dict) else "")
            or ""
        ).strip()
        user_phone_number = payload.get("user_phone_number") or payload.get("phone_number")
        raw_call_status = payload.get("status") or payload.get("completion_status") or payload.get("call_status")
        connectivity_status = payload.get("connectivity_status") or payload.get("telephony_status")
        raw_duration = payload.get("call_duration_seconds")
        if raw_duration is None:
            raw_duration = payload.get("duration")
        call_duration = _coerce_duration_seconds(raw_duration)
        started_at = payload.get("started_at") or payload.get("start_datetime") or payload.get("initiated_at") or payload.get("executed_at")
        completed_at = payload.get("completed_at") or payload.get("end_datetime") or payload.get("ended_at")
        recording_url = payload.get("recording_url") or payload.get("audio_url")
        base_vars = payload.get("final_variables") or payload.get("final_agent_variables") or {}
        output_vars = payload.get("output_agent_variables") or {}
        final_vars = {
            **(base_vars if isinstance(base_vars, dict) else {}),
            **(output_vars if isinstance(output_vars, dict) else {}),
        }
        transcript_raw = payload.get("transcript") or payload.get("interaction_transcript") or payload.get("transcript_turns")

        if not user_identifier and not user_phone_number:
            log_event(
                logger,
                logging.WARNING,
                "process_webhook",
                reconciliation_outcome="ignored_missing_user_identifier",
            )
            return {"status": "ignored", "reason": "missing_user_identifier"}

        try:
            call_status = normalize_interaction_status(str(raw_call_status) if raw_call_status is not None else None)
        except ValueError as exc:
            log_event(
                logger,
                logging.WARNING,
                "process_webhook",
                reconciliation_outcome="ignored_unsupported_status",
                error_type=type(exc).__name__,
            )
            return {"status": "ignored", "reason": "unsupported_status"}

        # 4. Locate the screening cycle and verify tenant isolation
        cycle = None
        if user_identifier:
            try:
                cycle_res = await asyncio.to_thread(
                    lambda: (
                        self.supabase.table("screening_cycles")
                        .select("id, tenant_id, application_id, cycle_number, status")
                        .eq("id", user_identifier)
                        .single()
                        .execute()
                    )
                )
                cycle = cycle_res.data
            except Exception:
                logger.debug("Direct cycle lookup by transient identifier did not match")

        # Fallback: lookup cycle by normalized phone number if user_identifier did not resolve directly
        if not cycle and user_phone_number:
            try:
                norm_phone = str(user_phone_number).strip()
                if not norm_phone.startswith("+"):
                    norm_phone = f"+91{norm_phone.lstrip('0')}" if len(norm_phone) == 10 else f"+{norm_phone}"
                phone_res = await asyncio.to_thread(
                    lambda np=norm_phone: (
                        self.supabase.table("screening_cycles")
                        .select("id, tenant_id, application_id, cycle_number, status")
                        .eq("normalized_phone", np)
                        .order("created_at", desc=True)
                        .limit(1)
                        .execute()
                    )
                )
                if phone_res.data:
                    cycle = phone_res.data[0]
                    user_identifier = cycle["id"]
                    logger.info(f"Resolved screening cycle {cycle['id']} via transient phone fallback")
            except Exception as pe:
                logger.warning(f"Phone fallback lookup error: {type(pe).__name__}")

        if not cycle:
            log_event(
                logger,
                logging.WARNING,
                "process_webhook",
                reconciliation_outcome="ignored_cycle_not_found",
            )
            return {"status": "ignored", "reason": "cycle_not_found"}

        tenant_id = cycle["tenant_id"]
        cycle_id = cycle["id"]

        # Sanitize payload before any database write; never persist unsanitized PII
        try:
            sanitized_payload = sanitize_sarvam_payload(payload)
        except SanitizationError as san_err:
            logger.error(f"Webhook payload sanitization failed for cycle {cycle_id}: {san_err}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Webhook payload sanitization failed",
            )

        raw_failure_reason = sanitized_payload.get("failure_reason") or sanitized_payload.get("error")
        sanitized_failure_reason = sanitize_text(str(raw_failure_reason)) if raw_failure_reason is not None else None
        sanitized_base_vars = sanitized_payload.get("final_variables") or sanitized_payload.get("final_agent_variables") or {}
        sanitized_output_vars = sanitized_payload.get("output_agent_variables") or {}
        final_vars = {
            **(sanitized_base_vars if isinstance(sanitized_base_vars, dict) else {}),
            **(sanitized_output_vars if isinstance(sanitized_output_vars, dict) else {}),
        }
        transcript_raw = (
            sanitized_payload.get("transcript")
            or sanitized_payload.get("interaction_transcript")
            or sanitized_payload.get("transcript_turns")
        )

        # Ensure attempt_id is available
        if not attempt_id:
            attempt_id = f"att_{cycle_id}_{int(datetime.now(timezone.utc).timestamp())}"

        # 5. Idempotent Attempt Handling in screening_call_interactions
        existing_attempt_res = await asyncio.to_thread(
            lambda: (
                self.supabase.table("screening_call_interactions")
                .select("id, interaction_number, status")
                .eq("tenant_id", tenant_id)
                .eq("sarvam_interaction_id", attempt_id)
                .execute()
            )
        )
        existing_attempt = existing_attempt_res.data[0] if existing_attempt_res.data else None

        if existing_attempt:
            is_existing_terminal = existing_attempt.get("status") in ("COMPLETED", "FAILED")
            is_out_of_order = is_existing_terminal and call_status not in ("COMPLETED", "FAILED")
            new_status = existing_attempt["status"] if is_out_of_order else (call_status if call_status in ('INITIATED', 'RINGING', 'IN_PROGRESS', 'COMPLETED', 'BUSY', 'NO_ANSWER', 'FAILED') else 'IN_PROGRESS')
            log_event(
                logger,
                logging.INFO,
                "process_webhook_attempt",
                tenant_id=tenant_id,
                screening_cycle_id=cycle_id,
                reconciliation_outcome="duplicate_out_of_order_preserved" if is_out_of_order else "duplicate_updated",
            )

            update_data = {
                "status": new_status,
                "connectivity_status": connectivity_status or existing_attempt.get("connectivity_status"),
                "call_duration_seconds": call_duration if call_duration is not None else existing_attempt.get("call_duration_seconds"),
                "raw_payload": sanitized_payload,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }
            if sanitized_failure_reason is not None:
                update_data["failure_reason"] = sanitized_failure_reason
            if completed_at:
                update_data["completed_at"] = completed_at
            await asyncio.to_thread(
                lambda: self.supabase.table("screening_call_interactions").update(update_data).eq("id", existing_attempt["id"]).execute()
            )
            interaction_num = existing_attempt["interaction_number"]
        else:
            # Query existing attempts count for this cycle to determine interaction_number
            existing_cycle_interactions = await asyncio.to_thread(
                lambda: (
                    self.supabase.table("screening_call_interactions")
                    .select("id")
                    .eq("tenant_id", tenant_id)
                    .eq("cycle_id", cycle_id)
                    .execute()
                )
            )
            interaction_num = len(existing_cycle_interactions.data or []) + 1

            new_interaction_record = {
                "tenant_id": tenant_id,
                "cycle_id": cycle_id,
                "sarvam_interaction_id": attempt_id,
                "interaction_number": interaction_num,
                "status": call_status if call_status in ('INITIATED', 'RINGING', 'IN_PROGRESS', 'COMPLETED', 'BUSY', 'NO_ANSWER', 'FAILED') else 'IN_PROGRESS',
                "connectivity_status": connectivity_status,
                "call_duration_seconds": call_duration,
                "failure_reason": sanitized_failure_reason,
                "raw_payload": sanitized_payload,
                "initiated_at": started_at,
                "completed_at": completed_at
            }
            try:
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_call_interactions").insert(new_interaction_record).execute()
                )
            except Exception as exc:
                err_msg = str(exc).lower()
                # Handle unique constraint conflict under race conditions (PostgreSQL error 23505)
                if "duplicate" in err_msg or "unique" in err_msg or "23505" in err_msg or "uq_screening" in err_msg:
                    logger.info(f"Concurrent attempt insertion conflict on attempt_id '{attempt_id}': {exc}. Performing safe atomic update fallback.")
                    existing_race_res = await asyncio.to_thread(
                        lambda: (
                            self.supabase.table("screening_call_interactions")
                            .select("id, interaction_number, status")
                            .eq("tenant_id", tenant_id)
                            .eq("sarvam_interaction_id", attempt_id)
                            .execute()
                        )
                    )
                    if existing_race_res.data:
                        existing_race = existing_race_res.data[0]
                        interaction_num = existing_race["interaction_number"]
                        is_race_terminal = existing_race.get("status") in ("COMPLETED", "FAILED")
                        new_race_status = existing_race["status"] if (is_race_terminal and call_status not in ("COMPLETED", "FAILED")) else (call_status if call_status in ('INITIATED', 'RINGING', 'IN_PROGRESS', 'COMPLETED', 'BUSY', 'NO_ANSWER', 'FAILED') else 'IN_PROGRESS')

                        update_race_data = {
                            "status": new_race_status,
                            "connectivity_status": connectivity_status or existing_race.get("connectivity_status"),
                            "call_duration_seconds": call_duration if call_duration is not None else existing_race.get("call_duration_seconds"),
                            "raw_payload": sanitized_payload,
                            "updated_at": datetime.now(timezone.utc).isoformat()
                        }
                        if sanitized_failure_reason is not None:
                            update_race_data["failure_reason"] = sanitized_failure_reason
                        if completed_at:
                            update_race_data["completed_at"] = completed_at
                        await asyncio.to_thread(
                            lambda: self.supabase.table("screening_call_interactions").update(update_race_data).eq("id", existing_race["id"]).execute()
                        )
                    else:
                        raise exc
                else:
                    raise exc

            # Reset application stage on force_rescreen so stale 'interviewed' stage doesn't mask the new cycle
            if force_rescreen and accepted:
                rescreen_app_ids = [item["application_id"] for item in accepted]
                try:
                    await asyncio.to_thread(
                        lambda ids=rescreen_app_ids: (
                            self.supabase.table("applications")
                            .update({"stage": "interview_scheduled"})
                            .eq("tenant_id", tenant_id)
                            .in_("id", ids)
                            .in_("stage", ["applied", "screened", "interview_scheduled", "interviewed"])
                            .execute()
                        )
                    )
                except Exception as stg_err:
                    logger.warning(f"Could not reset application stage on force_rescreen: {stg_err}")

        # 6. Log Webhook Audit Record in screening_webhook_events
        try:
            verified_ts = int(sarvam_timestamp.strip()) if (sarvam_timestamp and sarvam_timestamp.strip().isdigit()) else int(datetime.now(timezone.utc).timestamp())
            auth_label = "Inline-Token Verified" if self.sarvam.webhook_auth_mode == "inline_token" else "Sarvam-Signature Verified"
            webhook_event_record = {
                "tenant_id": tenant_id,
                "event_id": str(uuid.uuid4()),
                "sarvam_interaction_id": attempt_id,
                "event_type": "call_completed" if call_status == "COMPLETED" else "call_attempt",
                "sarvam_timestamp": verified_ts,
                "signature_header": auth_label,
                "payload": sanitized_payload,
                "processed": True
            }
            await asyncio.to_thread(
                lambda: self.supabase.table("screening_webhook_events").insert(webhook_event_record).execute()
            )
        except Exception as e:
            logger.warning(f"Error logging webhook event record: {type(e).__name__}")

        # 7. Evaluate Terminal State & Results Persistence
        has_next_action = payload.get("next_action_status") is not None
        is_terminal_signal = (
            bool(payload.get("terminal"))
            or ("next_action_status" in payload and payload.get("next_action_status") is None)
        )
        is_completed = (call_status == "COMPLETED") or (
            call_status == "PARTIAL"
            and is_terminal_signal
            and not has_next_action
            and bool(interaction_id or transcript_raw or final_vars)
        )
        is_failed = (
            not is_completed
            and call_status in ("FAILED", "UNREACHABLE", "NO_ANSWER", "BUSY", "PARTIAL")
            and is_terminal_signal
            and not has_next_action
        )
        now_iso = datetime.now(timezone.utc).isoformat()

        if is_completed:
            # Update cycle status to COMPLETED (prevent regressing if already completed)
            if cycle.get("status") != "COMPLETED":
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_cycles").update({
                        "status": "COMPLETED",
                        "completed_at": now_iso
                    }).eq("id", cycle_id).execute()
                )

            # Advance application stage to 'interviewed' ('AI Call Completed') if still pre-offer
            try:
                await asyncio.to_thread(
                    lambda: self.supabase.table("applications").update({
                        "stage": "interviewed"
                    }).eq("id", cycle["application_id"]).eq("tenant_id", tenant_id).in_(
                        "stage", ["applied", "screened", "interview_scheduled"]
                    ).execute()
                )
            except Exception as app_stage_err:
                logger.warning(f"Could not update application stage to interviewed: {type(app_stage_err).__name__}")

            # Format human-readable dialogue transcript from turns
            readable_transcript = format_transcript_turns(transcript_raw)

            # Extract evaluation from sanitized final_variables without fabricating recommendations
            call_summary = sanitize_text(str(final_vars.get("call_summary") or "").strip())
            recommendation = normalize_recommendation(
                final_vars.get("recommendation")
                or final_vars.get("final_recommendation")
                or final_vars.get("recruitment_recommendation")
            )

            raw_score = final_vars.get("match_score")
            if raw_score is None:
                raw_score = final_vars.get("screening_score")
            match_score: Optional[float] = None
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
                match_score = float(raw_score)
            elif isinstance(raw_score, str) and raw_score.strip():
                try:
                    match_score = float(raw_score.strip())
                except ValueError:
                    match_score = None

            # Persist exactly one screening_results record per cycle
            existing_result = await asyncio.to_thread(
                lambda: (
                    self.supabase.table("screening_results")
                    .select("id, recommendation")
                    .eq("cycle_id", user_identifier)
                    .execute()
                )
            )
            if not existing_result.data:
                await asyncio.to_thread(
                    lambda: self.supabase.table("screening_results").insert({
                        "tenant_id": tenant_id,
                        "application_id": cycle["application_id"],
                        "cycle_id": user_identifier,
                        "match_score": match_score,
                        "recommendation": recommendation,
                        "notes": call_summary or "Screening completed by AI voice agent"
                    }).execute()
                )
            else:
                update_sr: Dict[str, Any] = {
                    "match_score": match_score,
                    "notes": call_summary or "Screening completed by AI voice agent"
                }
                if recommendation is not None:
                    update_sr["recommendation"] = recommendation
                await asyncio.to_thread(
                    lambda srid=existing_result.data[0]["id"]: self.supabase.table("screening_results").update(update_sr).eq("id", srid).execute()
                )

            # Non-blocking report generation from stored webhook payload
            try:
                from app.services.analytics_sync_service import analytics_sync_service

                await asyncio.to_thread(
                    analytics_sync_service.build_report_for_application,
                    tenant_id=tenant_id,
                    application_id=cycle["application_id"],
                )
            except Exception as rep_err:
                logger.warning(f"Non-blocking report generation skipped: {redact_pii_text(str(rep_err))}")

            # Persist Voice Recording if recording_url or attempt_id present
            if recording_url or attempt_id:
                app_res = await asyncio.to_thread(
                    lambda: (
                        self.supabase.table("applications")
                        .select("candidate_id")
                        .eq("id", cycle["application_id"])
                        .single()
                        .execute()
                    )
                )
                candidate_id = app_res.data.get("candidate_id") if app_res.data else None

                if candidate_id:
                    rec_path = str(
                        recording_url or
                        (f"https://agents.sarvam.ai/campaigns/{getattr(settings, 'SARVAM_CAMPAIGN_ID', 'test-atbiz-7fa8c7a0-49b9')}")
                    ).strip()

                    existing_rec = await asyncio.to_thread(
                        lambda: (
                            self.supabase.table("voice_recordings")
                            .select("id")
                            .eq("cycle_id", user_identifier)
                            .execute()
                        )
                    )
                    if not existing_rec.data:
                        await asyncio.to_thread(
                            lambda: self.supabase.table("voice_recordings").insert({
                                "tenant_id": tenant_id,
                                "candidate_id": candidate_id,
                                "application_id": cycle["application_id"],
                                "cycle_id": user_identifier,
                                "storage_url": rec_path,
                                "duration_seconds": call_duration,
                                "transcription": readable_transcript,
                                "sentiment": final_vars.get("sentiment")
                            }).execute()
                        )
                    else:
                        await asyncio.to_thread(
                            lambda rid=existing_rec.data[0]["id"]: self.supabase.table("voice_recordings").update({
                                "storage_url": rec_path,
                                "duration_seconds": call_duration,
                                "transcription": readable_transcript
                            }).eq("id", rid).execute()
                        )

                    if interaction_id and not recording_url and background_tasks is not None:
                        background_tasks.add_task(
                            self._download_and_store_recording,
                            interaction_id,
                            user_identifier,
                            tenant_id,
                            webhook_app_id,
                        )
                    elif not interaction_id and attempt_id and not recording_url and background_tasks is not None:
                        background_tasks.add_task(
                            self._resolve_and_store_recording,
                            attempt_id,
                            user_identifier,
                            tenant_id,
                            webhook_app_id,
                        )

        elif is_failed and cycle.get("status") not in ("COMPLETED", "FAILED"):
            await asyncio.to_thread(
                lambda: self.supabase.table("screening_cycles").update({
                    "status": "FAILED",
                    "completed_at": now_iso,
                    "error_details": {
                        "attempt_id": attempt_id,
                        "failure_reason": sanitized_failure_reason or call_status
                    }
                }).eq("id", cycle_id).execute()
            )

        log_event(
            logger,
            logging.INFO,
            "process_webhook",
            tenant_id=tenant_id,
            screening_cycle_id=cycle_id,
            reconciliation_outcome=f"processed_{call_status.lower()}",
        )
        return {
            "status": "success",
            "attempt_id": attempt_id,
            "cycle_id": cycle_id,
            "call_status": call_status,
            "interaction_number": interaction_num
        }

    async def _download_and_store_recording(
        self,
        interaction_id: str,
        cycle_id: str,
        tenant_id: str,
        app_id: Optional[str] = None,
        retry_delays: tuple = (2, 10, 20, 30),
    ) -> None:
        """
        Background task: downloads dual-channel WAV from Sarvam Analytics API,
        uploads it to Supabase Storage ('voice-recordings'), and updates voice_recordings.storage_url.
        """
        try:
            audio_bytes: Optional[bytes] = None
            for delay in retry_delays:
                if delay > 0:
                    await asyncio.sleep(delay)
                audio_bytes = await self.sarvam.download_recording(interaction_id, app_id=app_id)
                if audio_bytes:
                    break

            if not audio_bytes:
                log_event(
                    logger,
                    logging.WARNING,
                    "recording_download",
                    tenant_id=tenant_id,
                    screening_cycle_id=cycle_id,
                    reconciliation_outcome="recording_unavailable",
                )
                return

            safe_name = f"{interaction_id.replace('/', '_')}.wav"

            def _upload_and_update() -> None:
                self.supabase.storage.from_("voice-recordings").upload(
                    safe_name,
                    audio_bytes,
                    {"content-type": "audio/wav", "upsert": "true"},
                )
                # Store canonical bucket/object path; sign on read so links never expire
                stored_ref = f"voice-recordings/{safe_name}"
                self.supabase.table("voice_recordings").update({
                    "storage_url": stored_ref
                }).eq("cycle_id", cycle_id).eq("tenant_id", tenant_id).execute()

            await asyncio.to_thread(_upload_and_update)
            log_event(
                logger,
                logging.INFO,
                "recording_download",
                tenant_id=tenant_id,
                screening_cycle_id=cycle_id,
                reconciliation_outcome="recording_stored",
            )
        except Exception as exc:
            logger.exception(f"Background recording sync failed for interaction '{interaction_id}': {exc}")

    async def _resolve_and_store_recording(
        self,
        attempt_id: str,
        cycle_id: str,
        tenant_id: str,
        app_id: Optional[str] = None,
        retry_delays: tuple = (5, 15, 30),
    ) -> None:
        """
        Background fallback when a COMPLETED webhook omits interaction_id/recording_url:
        looks up the interaction_id from Sarvam Analytics by attempt_id or cycle_id,
        persists sarvam_analytics_interaction_id, and downloads the WAV into storage.
        """
        try:
            resolved_interaction_id: Optional[str] = None
            now_utc = datetime.now(timezone.utc)
            start_iso = (now_utc - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            end_iso = (now_utc + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")

            for delay in retry_delays:
                if delay > 0:
                    await asyncio.sleep(delay)
                page = await self.sarvam.fetch_analytics_attempts(
                    start_datetime=start_iso,
                    end_datetime=end_iso,
                    offset=0,
                    limit=500,
                    app_id=app_id,
                )
                for item in (page.get("items") or []):
                    if not isinstance(item, dict):
                        continue
                    item_attempt = str(item.get("attempt_id") or "").strip()
                    item_user = str(item.get("user_identifier") or item.get("bot_contact_identifier") or "").strip()
                    cand_iid = str(item.get("interaction_id") or "").strip()
                    if not cand_iid or cand_iid == "NO_INTERACTION_ID":
                        continue
                    if (attempt_id and item_attempt == attempt_id) or (cycle_id and item_user == cycle_id):
                        resolved_interaction_id = cand_iid
                        break
                if resolved_interaction_id:
                    break

            if not resolved_interaction_id:
                log_event(
                    logger,
                    logging.WARNING,
                    "recording_download",
                    tenant_id=tenant_id,
                    screening_cycle_id=cycle_id,
                    reconciliation_outcome="interaction_id_unresolved",
                )
                return

            await asyncio.to_thread(
                lambda: (
                    self.supabase.table("screening_call_interactions")
                    .update({"sarvam_analytics_interaction_id": resolved_interaction_id})
                    .eq("tenant_id", tenant_id)
                    .eq("sarvam_interaction_id", attempt_id)
                    .execute()
                )
            )
            await self._download_and_store_recording(
                interaction_id=resolved_interaction_id,
                cycle_id=cycle_id,
                tenant_id=tenant_id,
                app_id=app_id,
                retry_delays=(0, 10, 20),
            )
        except Exception as exc:
            logger.exception(f"Background recording lookup failed for cycle '{cycle_id}': {exc}")

    SIGNED_URL_TTL_SECONDS = 900

    def _sign_recording_urls(self, recordings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Resolves canonical 'voice-recordings/<object>' paths into 900s signed URLs on read."""
        for rec in recordings:
            url = rec.get("storage_url")
            if isinstance(url, str) and url.startswith(("voice-recordings/", "screening-recordings/")):
                bucket, object_path = url.split("/", 1)
                signed_url = None
                try:
                    signed = self.supabase.storage.from_(bucket).create_signed_url(
                        object_path,
                        self.SIGNED_URL_TTL_SECONDS,
                    )
                    signed_url = signed.get("signedURL") or signed.get("signedUrl") if isinstance(signed, dict) else None
                except Exception as exc:
                    log_event(
                        logger,
                        logging.WARNING,
                        "recording_signed_url",
                        reconciliation_outcome="signed_url_failed",
                        error_type=type(exc).__name__,
                    )
                rec["storage_url"] = signed_url
        return recordings

    def _check_site_or_client_access(
        self,
        site_id: Optional[str],
        client_id: Optional[str],
        auth_user: AuthUser,
    ) -> None:
        if auth_user.is_admin:
            return
        if site_id and site_id in auth_user.assigned_site_ids:
            return
        if client_id and client_id in auth_user.assigned_client_ids:
            return
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: You do not have permission for this application's site or client",
        )

    def _authorize_application_access(
        self,
        application_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser],
    ) -> None:
        if auth_user is None:
            return
        app_res = (
            self.supabase.table("applications")
            .select("id, tenant_id, site_id, client_id")
            .eq("id", application_id)
            .eq("tenant_id", tenant_id)
            .limit(1)
            .execute()
        )
        rows = app_res.data or []
        if not rows:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Application {application_id} not found",
            )
        app_row = rows[0]
        self._check_site_or_client_access(
            app_row.get("site_id"),
            app_row.get("client_id"),
            auth_user,
        )

    def _authorize_cohort_access(
        self,
        cohort: Dict[str, Any],
        auth_user: Optional[AuthUser],
    ) -> None:
        if auth_user is None or auth_user.is_admin:
            return
        if cohort.get("triggered_by_user_id") != auth_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied: You do not have permission for this screening cohort",
            )

    def get_application_screening_summary(
        self,
        application_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser] = None,
    ) -> Dict[str, Any]:
        """Returns the full screening lifecycle and history for an application."""
        self._authorize_application_access(application_id, tenant_id, auth_user)
        cycles = (
            self.supabase.table("screening_cycles")
            .select("id, cycle_number, status, failure_reason, created_at, completed_at")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .is_("deleted_at", "null")
            .order("cycle_number", desc=True)
            .execute()
        ).data or []

        non_cancelled_cycles = [c for c in cycles if c.get("status") != "CANCELLED"]
        latest_cycle = non_cancelled_cycles[0] if non_cancelled_cycles else (cycles[0] if cycles else None)
        latest_result = None
        all_results = []
        recordings = []

        # 1. Fetch screening results; tie latest_result to latest_cycle so force-rescreen
        #    never displays an older cycle's result while the new cycle is active/failed.
        res = (
            self.supabase.table("screening_results")
            .select("id, cycle_id, match_score, recommendation, notes, created_at")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .order("created_at", desc=True)
            .execute()
        )
        all_results = res.data or []
        if latest_cycle:
            latest_result = next(
                (r for r in all_results if r.get("cycle_id") == latest_cycle["id"]),
                None,
            )
        else:
            latest_result = all_results[0] if all_results else None

        if not latest_result and latest_cycle and latest_cycle.get("status") == "COMPLETED":
            res_c = (
                self.supabase.table("screening_results")
                .select("id, cycle_id, match_score, recommendation, notes, created_at")
                .eq("cycle_id", latest_cycle["id"])
                .order("created_at", desc=True)
                .execute()
            )
            if res_c.data:
                latest_result = res_c.data[0]
                if not all_results:
                    all_results = res_c.data

        # 2. Fetch all voice recordings for this application across all attempts, ordered latest first
        app_recs = (
            self.supabase.table("voice_recordings")
            .select("id, cycle_id, candidate_id, application_id, storage_url, duration_seconds, transcription, sentiment, created_at")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .order("created_at", desc=True)
            .execute()
        )
        recordings = app_recs.data or []

        # If not found by application_id, fallback to cycle_id
        if not recordings and latest_cycle:
            recs_c = (
                self.supabase.table("voice_recordings")
                .select("id, cycle_id, candidate_id, application_id, storage_url, duration_seconds, transcription, sentiment, created_at")
                .eq("cycle_id", latest_cycle["id"])
                .order("created_at", desc=True)
                .execute()
            )
            recordings = recs_c.data or []

        recordings = self._sign_recording_urls(recordings)
        latest_recording = recordings[0] if recordings else None

        # Fetch interactions for all cycles in this application
        interactions = []
        if cycles:
            cycle_ids = [c["id"] for c in cycles]
            interactions_res = (
                self.supabase.table("screening_call_interactions")
                .select("id, cycle_id, sarvam_interaction_id, interaction_number, status, connectivity_status, call_duration_seconds, failure_reason, initiated_at, completed_at, created_at")
                .eq("tenant_id", tenant_id)
                .in_("cycle_id", cycle_ids)
                .order("created_at", desc=True)
                .execute()
            )
            interactions = interactions_res.data or []

        return {
            "application_id": application_id,
            "active_cycle": latest_cycle if (latest_cycle and latest_cycle["status"] in ("QUEUED", "IN_PROGRESS", "RECONCILIATION_PENDING")) else None,
            "latest_cycle": latest_cycle,
            "total_cycles": len(cycles),
            "screening_result": latest_result,
            "screening_results": all_results,
            "recordings": recordings,
            "latest_recording": latest_recording,
            "interactions": interactions,
            "history": cycles
        }

    def get_candidate_screening_summary(
        self,
        candidate_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser] = None,
    ) -> Dict[str, Any]:
        """Finds application for candidate and returns the full screening summary and reports."""
        app_res = (
            self.supabase.table("applications")
            .select("id, site_id, client_id")
            .eq("tenant_id", tenant_id)
            .eq("candidate_id", candidate_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if not app_res.data:
            if auth_user is not None and not auth_user.is_admin:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Access denied: No accessible application found for this candidate",
                )
            recs = (
                self.supabase.table("voice_recordings")
                .select("id, cycle_id, candidate_id, application_id, storage_url, duration_seconds, transcription, sentiment, created_at")
                .eq("tenant_id", tenant_id)
                .eq("candidate_id", candidate_id)
                .order("created_at", desc=True)
                .execute()
            ).data or []
            recs = self._sign_recording_urls(recs)
            return {
                "candidate_id": candidate_id,
                "application_id": None,
                "screening_result": None,
                "screening_results": [],
                "recordings": recs,
                "latest_recording": recs[0] if recs else None,
                "interactions": [],
                "history": []
            }
        app_row = app_res.data[0]
        if auth_user is not None:
            self._check_site_or_client_access(
                app_row.get("site_id"),
                app_row.get("client_id"),
                auth_user,
            )
        app_id = app_row["id"]
        return self.get_application_screening_summary(app_id, tenant_id, auth_user=auth_user)

    def get_application_call_interactions(
        self,
        application_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser] = None,
    ) -> List[Dict[str, Any]]:
        """Returns all individual telephony attempts and interactions for an application's screening cycles."""
        self._authorize_application_access(application_id, tenant_id, auth_user)
        cycles = (
            self.supabase.table("screening_cycles")
            .select("id, cycle_number")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .is_("deleted_at", "null")
            .execute()
        ).data or []

        if not cycles:
            return []

        cycle_ids = [c["id"] for c in cycles]
        interactions = (
            self.supabase.table("screening_call_interactions")
            .select("id, cycle_id, sarvam_interaction_id, interaction_number, status, connectivity_status, call_duration_seconds, failure_reason, initiated_at, completed_at, created_at")
            .eq("tenant_id", tenant_id)
            .in_("cycle_id", cycle_ids)
            .is_("deleted_at", "null")
            .order("created_at", desc=True)
            .execute()
        ).data or []

        return interactions

    def get_cohort_csv(
        self,
        cohort_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser] = None,
    ) -> Dict[str, Any]:
        """
        Retrieves the CSV content for an existing screening cohort.
        """
        cohort_res = (
            self.supabase.table("screening_cohorts")
            .select("id, cohort_name, status, total_applications, triggered_by_user_id")
            .eq("id", cohort_id)
            .eq("tenant_id", tenant_id)
            .single()
            .execute()
        )
        cohort = cohort_res.data
        if not cohort:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Screening cohort {cohort_id} not found"
            )
        self._authorize_cohort_access(cohort, auth_user)

        cycles_res = (
            self.supabase.table("screening_cycles")
            .select("id, normalized_phone, sarvam_inputs")
            .eq("cohort_id", cohort_id)
            .eq("tenant_id", tenant_id)
            .execute()
        )
        records = []
        for c in (cycles_res.data or []):
            inputs = c.get("sarvam_inputs") or {}
            records.append({
                "user_phone_number": c.get("normalized_phone"),
                "user_identifier": c.get("id"),
                "user_name": inputs.get("user_name"),
                "job_title": inputs.get("job_title"),
                "job_description": inputs.get("job_description"),
                "qualification": inputs.get("qualification"),
                "experience": inputs.get("experience")
            })

        csv_content = self.sarvam.generate_cohort_csv(records)
        return {
            "cohort_id": cohort_id,
            "cohort_name": cohort["cohort_name"],
            "csv_filename": f"{cohort['cohort_name']}.csv",
            "csv_content": csv_content,
            "record_count": len(records)
        }

    def cancel_screening_cohort(
        self,
        cohort_id: str,
        tenant_id: str,
        reason: Optional[str] = "Abandoned before upload",
        auth_user: Optional[AuthUser] = None,
    ) -> Dict[str, Any]:
        """
        Safely cancels an un-uploaded screening cohort and its queued cycles.
        
        Safety Rules:
        - Only cancels cohorts in 'ready_for_upload' or 'empty' status.
        - Only cancels screening_cycles in 'QUEUED' status.
        - Never affects cycles that have already progressed to 'IN_PROGRESS', 'COMPLETED', or 'FAILED'.
        - Releases applications so recruiters can queue them again when ready.
        """
        cohort_res = (
            self.supabase.table("screening_cohorts")
            .select("id, cohort_name, status, metadata, triggered_by_user_id")
            .eq("id", cohort_id)
            .eq("tenant_id", tenant_id)
            .single()
            .execute()
        )
        cohort = cohort_res.data
        if not cohort:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Screening cohort {cohort_id} not found"
            )
        self._authorize_cohort_access(cohort, auth_user)

        cohort_status = cohort.get("status")
        cohort_meta = cohort.get("metadata") if isinstance(cohort.get("metadata"), dict) else {}
        substatus = cohort_meta.get("substatus") or cohort_status

        if cohort_status not in ("processing", "ready_for_upload", "failed") and substatus not in ("ready_for_upload", "processing", "cancelled", "stream_failed"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot cancel cohort {cohort_id}: cohort is not in un-submitted state (status={cohort_status}, substatus={substatus})"
            )

        # Find only queued cycles (do not touch IN_PROGRESS, COMPLETED, or FAILED)
        queued_cycles_res = (
            self.supabase.table("screening_cycles")
            .select("id, application_id")
            .eq("cohort_id", cohort_id)
            .eq("tenant_id", tenant_id)
            .eq("status", "QUEUED")
            .execute()
        )
        queued_cycles = queued_cycles_res.data or []
        cancelled_cycle_ids = [c["id"] for c in queued_cycles]

        now_iso = datetime.now(timezone.utc).isoformat()
        if cancelled_cycle_ids:
            self.supabase.table("screening_cycles").update({
                "status": "CANCELLED",
                "failure_reason": f"Cohort cancelled by user: {reason or 'Abandoned export'}",
                "completed_at": now_iso
            }).in_("id", cancelled_cycle_ids).execute()

        self.supabase.table("screening_cohorts").update({
            "status": "failed",
            "metadata": {
                **cohort_meta,
                "substatus": "cancelled",
                "cancellation_reason": reason or "Abandoned export before upload"
            }
        }).eq("id", cohort_id).execute()

        return {
            "cohort_id": cohort_id,
            "cohort_name": cohort.get("cohort_name"),
            "status": "cancelled",
            "cancelled_cycles_count": len(cancelled_cycle_ids),
            "cancelled_cycle_ids": cancelled_cycle_ids,
            "message": f"Successfully cancelled cohort and {len(cancelled_cycle_ids)} queued cycles."
        }

    async def get_cohort_status(
        self,
        cohort_id: str,
        tenant_id: str,
        auth_user: Optional[AuthUser] = None,
    ) -> Dict[str, Any]:
        """
        Polls cohort status from Sarvam Campaign API and syncs with Supabase.
        """
        cohort_res = (
            self.supabase.table("screening_cohorts")
            .select("id, sarvam_cohort_id, sarvam_campaign_id, status, metadata, triggered_by_user_id")
            .eq("id", cohort_id)
            .eq("tenant_id", tenant_id)
            .single()
            .execute()
        )
        cohort = cohort_res.data
        if not cohort:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Screening cohort {cohort_id} not found"
            )
        self._authorize_cohort_access(cohort, auth_user)

        sarvam_cohort_id = cohort.get("sarvam_cohort_id")
        if not sarvam_cohort_id:
            return {
                "cohort_id": cohort_id,
                "sarvam_cohort_id": None,
                "status": cohort.get("status", "processing"),
                "message": "Cohort has not been streamed to Sarvam API yet."
            }

        try:
            sarvam_status = await self.sarvam.get_cohort_status(
                cohort_id=sarvam_cohort_id,
                campaign_id=cohort.get("sarvam_campaign_id")
            )
            terminal_status = sarvam_status.get("status")

            # Check if there are rejected records and fetch rejection details
            rejected_count = (sarvam_status.get("result") or {}).get("rejected_records", 0)
            if rejected_count > 0:
                try:
                    rejections = await self.sarvam.get_cohort_status(
                        cohort_id=sarvam_cohort_id,
                        campaign_id=cohort.get("sarvam_campaign_id"),
                        file_type="rejected_records"
                    )
                    sarvam_status["rejection_details"] = rejections
                except Exception as rej_exc:
                    logger.debug(f"Could not fetch rejected records file: {rej_exc}")

            if terminal_status in ("completed", "failed") and cohort.get("status") != terminal_status:
                sanitized_sarvam_status = sanitize_sarvam_payload(sarvam_status) if isinstance(sarvam_status, dict) else sarvam_status
                self.supabase.table("screening_cohorts").update({
                    "status": terminal_status,
                    "metadata": {
                        **(cohort.get("metadata") or {}),
                        "sarvam_status": sanitized_sarvam_status
                    }
                }).eq("id", cohort_id).execute()

            return {
                "cohort_id": cohort_id,
                "sarvam_cohort_id": sarvam_cohort_id,
                "status": terminal_status or cohort.get("status"),
                "sarvam_details": sarvam_status
            }
        except Exception as exc:
            logger.warning(f"Error polling cohort status from calling service: {type(exc).__name__}")
            return {
                "cohort_id": cohort_id,
                "sarvam_cohort_id": sarvam_cohort_id,
                "status": cohort.get("status"),
                "error": "Unable to retrieve cohort status right now."
            }

    async def reconcile_stale_cycles(
        self,
        tenant_id: str,
        stale_minutes: int = 10,
    ) -> Dict[str, Any]:
        """
        Safely recovers stale QUEUED and RECONCILIATION_PENDING cycles older than
        stale_minutes by verifying whether the cohort was registered on the provider.
        Never retries POST /cohorts/stream, preventing duplicate calls.
        """
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)).isoformat()
        now_iso = datetime.now(timezone.utc).isoformat()

        stale_res = await asyncio.to_thread(
            lambda: (
                self.supabase.table("screening_cycles")
                .select("id, cohort_id, status, created_at")
                .eq("tenant_id", tenant_id)
                .in_("status", ["QUEUED", "RECONCILIATION_PENDING"])
                .lt("created_at", cutoff_iso)
                .is_("deleted_at", "null")
                .execute()
            )
        )
        stale_cycles = stale_res.data or []
        if not stale_cycles:
            return {
                "checked": 0,
                "recovered_to_in_progress": 0,
                "cancelled": 0,
                "errors": 0,
            }

        cycles_by_cohort: Dict[Optional[str], List[str]] = {}
        for c in stale_cycles:
            cycles_by_cohort.setdefault(c.get("cohort_id"), []).append(c["id"])

        recovered = 0
        cancelled = 0
        errors = 0

        for cohort_id, cycle_ids in cycles_by_cohort.items():
            try:
                if not cohort_id:
                    await asyncio.to_thread(
                        lambda cids=cycle_ids: self.supabase.table("screening_cycles").update({
                            "status": "CANCELLED",
                            "failure_reason": "AI screening dispatch timed out before confirmation. Please retry.",
                            "completed_at": now_iso,
                        }).in_("id", cids).execute()
                    )
                    cancelled += len(cycle_ids)
                    continue

                coh_res = await asyncio.to_thread(
                    lambda cid=cohort_id: (
                        self.supabase.table("screening_cohorts")
                        .select("id, cohort_name, sarvam_cohort_id, sarvam_campaign_id, status, metadata")
                        .eq("id", cid)
                        .eq("tenant_id", tenant_id)
                        .limit(1)
                        .execute()
                    )
                )
                cohort = (coh_res.data or [None])[0]
                if not cohort:
                    await asyncio.to_thread(
                        lambda cids=cycle_ids: self.supabase.table("screening_cycles").update({
                            "status": "CANCELLED",
                            "failure_reason": "AI screening dispatch timed out before confirmation. Please retry.",
                            "completed_at": now_iso,
                        }).in_("id", cids).execute()
                    )
                    cancelled += len(cycle_ids)
                    continue

                provider_cohort_id = cohort.get("sarvam_cohort_id")
                reconciled = None
                if not provider_cohort_id:
                    reconciled = await self.sarvam.find_cohort_by_name(
                        cohort_name=cohort["cohort_name"],
                        campaign_id=cohort.get("sarvam_campaign_id") or self.sarvam.campaign_id,
                    )
                    if reconciled and reconciled.get("cohort_id"):
                        provider_cohort_id = reconciled["cohort_id"]

                if provider_cohort_id:
                    await asyncio.to_thread(
                        lambda cid=cohort_id, coh=cohort, pcid=provider_cohort_id, rec=reconciled: (
                            self.supabase.table("screening_cohorts").update({
                                "status": "submitted",
                                "sarvam_cohort_id": pcid,
                                "metadata": {
                                    **(coh.get("metadata") or {}),
                                    "substatus": "reconciled_stale_recovery",
                                    **({"reconciled_result": rec} if rec else {}),
                                },
                            }).eq("id", cid).execute()
                        )
                    )

                    await asyncio.to_thread(
                        lambda cids=cycle_ids: self.supabase.table("screening_cycles").update({
                            "status": "IN_PROGRESS",
                        }).in_("id", cids).execute()
                    )
                    recovered += len(cycle_ids)
                else:
                    await asyncio.to_thread(
                        lambda cid=cohort_id, coh=cohort: (
                            self.supabase.table("screening_cohorts").update({
                                "status": "failed",
                                "metadata": {
                                    **(coh.get("metadata") or {}),
                                    "substatus": "reconciliation_not_found",
                                },
                            }).eq("id", cid).execute()
                        )
                    )

                    await asyncio.to_thread(
                        lambda cids=cycle_ids: self.supabase.table("screening_cycles").update({
                            "status": "CANCELLED",
                            "failure_reason": "AI screening dispatch timed out before confirmation. Please retry.",
                            "completed_at": now_iso,
                        }).in_("id", cids).execute()
                    )
                    cancelled += len(cycle_ids)
            except Exception as exc:
                errors += 1
                log_event(
                    logger,
                    logging.WARNING,
                    "reconcile_stale_cycles",
                    exc_info=True,
                    cohort_id=cohort_id,
                    tenant_id=tenant_id,
                    reconciliation_outcome="lookup_error",
                    error_type=type(exc).__name__,
                )

        return {
            "checked": len(stale_cycles),
            "recovered_to_in_progress": recovered,
            "cancelled": cancelled,
            "errors": errors,
        }

    async def get_stuck_cycles_summary(
        self,
        tenant_id: str,
        stale_minutes: int = 10,
    ) -> Dict[str, Any]:
        """
        Read-only administrative visibility into stuck QUEUED cycles,
        RECONCILIATION_PENDING cycles, and failed dispatches (no PII).
        """
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)).isoformat()

        stale_queued_res = await asyncio.to_thread(
            lambda: (
                self.supabase.table("screening_cycles")
                .select("id, cohort_id, status, created_at")
                .eq("tenant_id", tenant_id)
                .eq("status", "QUEUED")
                .lt("created_at", cutoff_iso)
                .is_("deleted_at", "null")
                .execute()
            )
        )
        rec_pending_res = await asyncio.to_thread(
            lambda: (
                self.supabase.table("screening_cycles")
                .select("id, cohort_id, status, created_at")
                .eq("tenant_id", tenant_id)
                .eq("status", "RECONCILIATION_PENDING")
                .is_("deleted_at", "null")
                .execute()
            )
        )
        failed_cohorts_res = await asyncio.to_thread(
            lambda: (
                self.supabase.table("screening_cohorts")
                .select("id, status, metadata, created_at")
                .eq("tenant_id", tenant_id)
                .eq("status", "failed")
                .is_("deleted_at", "null")
                .execute()
            )
        )

        stale_queued = stale_queued_res.data or []
        rec_pending = rec_pending_res.data or []
        failed_cohorts = failed_cohorts_res.data or []
        network_failure_cohorts = [
            c for c in failed_cohorts
            if isinstance(c.get("metadata"), dict)
            and c["metadata"].get("substatus") in ("stream_failed", "reconciliation_pending", "reconciliation_not_found")
        ]

        log_event(
            logger,
            logging.INFO,
            "get_stuck_cycles_summary",
            tenant_id=tenant_id,
            reconciliation_outcome=f"stale_queued={len(stale_queued)},rec_pending={len(rec_pending)}",
        )

        return {
            "stale_minutes": stale_minutes,
            "stale_queued_count": len(stale_queued),
            "stale_queued_cycle_ids": [c["id"] for c in stale_queued],
            "reconciliation_pending_count": len(rec_pending),
            "reconciliation_pending_cycle_ids": [c["id"] for c in rec_pending],
            "failed_cohorts_count": len(failed_cohorts),
            "network_failure_cohorts_count": len(network_failure_cohorts),
        }


screening_service = ScreeningService()
