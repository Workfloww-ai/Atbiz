"""
Independent Sarvam Analytics Polling, Resumable 30-Day Backfill, and Report Sync.

Rules enforced:
- Operates 100% independently of webhooks (safe when unsigned webhooks are rejected).
- Resolves Analytics records strictly via attempt_id, user_identifier, cohort_id,
  and authoritative screening_cycles mappings. NEVER matches by phone number.
- Unmatched records are quarantined in screening_webhook_events for reconciliation.
- Fixed (window_start, window_end) pagination ensures new attempts arriving mid-sync
  do not shift offsets.
- Preserves attempt_id (sarvam_interaction_id) vs interaction_id
  (sarvam_analytics_interaction_id).
- Never reads, computes, or includes match_score.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from app.config import settings
from app.database import get_supabase
from app.services.report_builder import (
    build_screening_report,
    is_newer_completed_attempt,
    redact_pii_text,
    select_latest_completed_interaction,
)
from app.services.sarvam_service import sarvam_service
from app.utils.structured_logging import log_event
from app.utils.interaction_status import (
    normalize_interaction_status,
    normalize_recommendation,
    resolve_next_interaction_status,
)

logger = logging.getLogger("analytics_sync_service")


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_unix_millis(dt: Optional[datetime] = None) -> int:
    """Returns UTC Unix epoch in milliseconds for BIGINT timestamp columns."""
    target = dt if dt is not None else datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    return int(target.timestamp() * 1000)


def _is_systemic_error(exc: Exception) -> bool:
    """Distinguishes systemic DB/network/auth failures from per-record data errors."""
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return True
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "connection refused",
            "connection reset",
            "timed out",
            "timeout",
            "unauthorized",
            "invalid api key",
            "401",
            "403",
            "502",
            "503",
            "504",
        )
    )


def _is_valid_uuid(value: Optional[str]) -> bool:
    if not value or not isinstance(value, str):
        return False
    try:
        uuid.UUID(value.strip())
        return True
    except (ValueError, AttributeError, TypeError):
        return False


class AnalyticsSyncService:
    """Reconciles Sarvam Analytics call attempts into Supabase and builds reports."""

    def __init__(self, db_client=None, sarvam_client=None):
        self.supabase = db_client or get_supabase()
        self.sarvam = sarvam_client or sarvam_service
        self._sync_lock: Optional[asyncio.Lock] = None

    def _get_sync_lock(self) -> asyncio.Lock:
        if self._sync_lock is None:
            self._sync_lock = asyncio.Lock()
        return self._sync_lock

    def _quarantine_unmatched_record(
        self,
        tenant_id: str,
        attempt_id: Optional[str],
        analytics_interaction_id: Optional[str],
        cohort_id: Optional[str],
        user_identifier: Optional[str],
        reason: str = "unmatched_analytics_record",
    ) -> bool:
        """
        Quarantines an Analytics record that could not be matched confidently
        without using phone number fallback. Redacts PII before storing.
        Returns True if persisted (or already quarantined), False on DB error.
        """
        safe_attempt = redact_pii_text(attempt_id)[:255] if attempt_id else None
        safe_interaction = redact_pii_text(analytics_interaction_id)[:255] if analytics_interaction_id else None
        safe_cohort = redact_pii_text(cohort_id)[:255] if cohort_id else None
        safe_user_id = redact_pii_text(user_identifier)[:255] if user_identifier else None
        event_key = (safe_attempt or safe_interaction or f"unknown-{datetime.now(timezone.utc).timestamp()}")[:240]
        event_id = f"quarantine:{event_key}"
        sarvam_ref = (safe_attempt or safe_interaction)[:255] if (safe_attempt or safe_interaction) else None
        try:
            existing = (
                self.supabase.table("screening_webhook_events")
                .select("id")
                .eq("tenant_id", tenant_id)
                .eq("event_id", event_id)
                .execute()
            )
            if existing.data:
                return True
            self.supabase.table("screening_webhook_events").insert({
                "tenant_id": tenant_id,
                "event_id": event_id,
                "sarvam_interaction_id": sarvam_ref,
                "event_type": "analytics_unmatched_quarantine",
                "sarvam_timestamp": _to_unix_millis(),
                "processed": False,
                "processing_error": redact_pii_text(reason)[:300],
                "payload": {
                    "attempt_id": safe_attempt,
                    "analytics_interaction_id": safe_interaction,
                    "cohort_id": safe_cohort,
                    "user_identifier": safe_user_id,
                },
            }).execute()
            return True
        except Exception as exc:
            logger.warning(
                f"Failed to record quarantine entry ({type(exc).__name__}): {redact_pii_text(str(exc))[:300]}"
            )
            return False

    def _resolve_cycle(
        self,
        tenant_id: str,
        attempt_id: Optional[str],
        user_identifier: Optional[str],
        cohort_id: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """
        Resolves the authoritative screening_cycle using:
        1) attempt_id -> screening_call_interactions.sarvam_interaction_id -> cycle_id
        2) user_identifier -> screening_cycles.id (optionally verified against cohort_id)
        3) cohort_id (sarvam_cohort_id) -> screening_cohorts -> screening_cycles ONLY when unambiguous (1 cycle)
        Never falls back to phone number matching.
        """
        if attempt_id:
            inter_res = (
                self.supabase.table("screening_call_interactions")
                .select("id, cycle_id")
                .eq("tenant_id", tenant_id)
                .eq("sarvam_interaction_id", attempt_id)
                .limit(1)
                .execute()
            )
            if inter_res.data:
                cycle_id = inter_res.data[0].get("cycle_id")
                if cycle_id and _is_valid_uuid(str(cycle_id)):
                    c_res = (
                        self.supabase.table("screening_cycles")
                        .select("*")
                        .eq("tenant_id", tenant_id)
                        .eq("id", cycle_id)
                        .limit(1)
                        .execute()
                    )
                    if c_res.data:
                        return c_res.data[0]

        if user_identifier and _is_valid_uuid(user_identifier):
            c_res = (
                self.supabase.table("screening_cycles")
                .select("*")
                .eq("tenant_id", tenant_id)
                .eq("id", user_identifier)
                .limit(1)
                .execute()
            )
            if c_res.data:
                cycle = c_res.data[0]
                if cohort_id and cycle.get("cohort_id"):
                    coh_res = (
                        self.supabase.table("screening_cohorts")
                        .select("id, sarvam_cohort_id")
                        .eq("tenant_id", tenant_id)
                        .eq("id", cycle["cohort_id"])
                        .limit(1)
                        .execute()
                    )
                    if coh_res.data:
                        expected_sarvam_cohort = coh_res.data[0].get("sarvam_cohort_id")
                        if expected_sarvam_cohort and expected_sarvam_cohort != cohort_id:
                            return None
                return cycle

        if cohort_id and cohort_id != "NO_COHORT_ID":
            coh_res = (
                self.supabase.table("screening_cohorts")
                .select("id")
                .eq("tenant_id", tenant_id)
                .eq("sarvam_cohort_id", cohort_id)
                .limit(1)
                .execute()
            )
            if coh_res.data:
                internal_cohort_id = coh_res.data[0]["id"]
                cy_res = (
                    self.supabase.table("screening_cycles")
                    .select("*")
                    .eq("tenant_id", tenant_id)
                    .eq("cohort_id", internal_cohort_id)
                    .execute()
                )
                cycles = cy_res.data or []
                if len(cycles) == 1:
                    return cycles[0]
                # Multiple cycles in this cohort: ambiguous without attempt_id/user_identifier;
                # quarantine rather than guessing via phone number.

        return None

    async def reconcile_attempt(
        self,
        tenant_id: str,
        attempt_item: Dict[str, Any],
        app_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Reconciles a single Analytics attempt item into screening_call_interactions,
        screening_results, and (when completed & latest) builds report_data.
        """
        metadata = attempt_item.get("metadata") if isinstance(attempt_item.get("metadata"), dict) else {}
        attempt_id = str(
            attempt_item.get("attempt_id")
            or attempt_item.get("job_id")
            or attempt_item.get("id")
            or ""
        ).strip() or None
        raw_interaction_id = str(attempt_item.get("interaction_id") or "").strip()
        analytics_interaction_id = None if (not raw_interaction_id or raw_interaction_id == "NO_INTERACTION_ID") else raw_interaction_id
        user_identifier = str(
            attempt_item.get("user_identifier")
            or metadata.get("user_identifier")
            or attempt_item.get("user_id")
            or ""
        ).strip() or None
        cohort_id = str(attempt_item.get("cohort_id") or metadata.get("cohort_id") or "").strip() or None

        cycle = self._resolve_cycle(
            tenant_id=tenant_id,
            attempt_id=attempt_id,
            user_identifier=user_identifier,
            cohort_id=cohort_id,
        )
        if not cycle:
            persisted = self._quarantine_unmatched_record(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                analytics_interaction_id=analytics_interaction_id,
                cohort_id=cohort_id,
                user_identifier=user_identifier,
            )
            return {
                "status": "quarantined",
                "attempt_id": attempt_id,
                "quarantine_persisted": persisted,
            }

        cycle_id = cycle["id"]
        application_id = cycle["application_id"]
        raw_status = attempt_item.get("status")
        if raw_status is None:
            conn_status = str(attempt_item.get("connectivity_status") or "").strip().lower()
            end_reason = str(attempt_item.get("end_reason") or "").strip().upper()
            if conn_status == "connected" and (end_reason in ("AGENT_ENDS", "USER_ENDS") or attempt_item.get("end_datetime")):
                raw_status = "completed"
            elif conn_status:
                raw_status = conn_status
        try:
            norm_status = normalize_interaction_status(str(raw_status) if raw_status is not None else None)
        except ValueError as exc:
            safe_diag = redact_pii_text(str(exc))
            logger.warning(f"Unsupported Analytics interaction status: {safe_diag}")
            persisted = self._quarantine_unmatched_record(
                tenant_id=tenant_id,
                attempt_id=attempt_id,
                analytics_interaction_id=analytics_interaction_id,
                cohort_id=cohort_id,
                user_identifier=user_identifier,
                reason=f"unsupported_status:{safe_diag}",
            )
            return {
                "status": "quarantined",
                "attempt_id": attempt_id,
                "reason": "unsupported_status",
                "quarantine_persisted": persisted,
            }

        # Fetch full interaction & transcript only if completed and we have interaction_id
        detail_payload: Dict[str, Any] = dict(attempt_item)
        transcript_text: Optional[str] = None
        if analytics_interaction_id and norm_status == "COMPLETED":
            try:
                detail = await self.sarvam.fetch_analytics_interaction(analytics_interaction_id, app_id=app_id)
                if isinstance(detail, dict):
                    detail_payload.update(detail)
            except Exception as exc:
                logger.warning(f"Analytics interaction detail fetch failed: {redact_pii_text(str(exc))}")

            try:
                tr = await self.sarvam.fetch_analytics_transcript(analytics_interaction_id, app_id=app_id)
                if isinstance(tr, dict):
                    turns = tr.get("turns") or tr.get("transcript") or []
                    if isinstance(turns, list):
                        transcript_text = "\n".join(
                            f"{t.get('role', 'speaker')}: {t.get('text', '')}"
                            for t in turns if isinstance(t, dict) and t.get("text")
                        )
                    elif isinstance(turns, str):
                        transcript_text = turns
            except Exception as exc:
                logger.warning(f"Analytics transcript fetch failed: {redact_pii_text(str(exc))}")

        # Upsert interaction preserving attempt_id in sarvam_interaction_id
        interaction_row = self._upsert_interaction(
            tenant_id=tenant_id,
            cycle_id=cycle_id,
            attempt_id=attempt_id,
            analytics_interaction_id=analytics_interaction_id,
            status=norm_status,
            payload=detail_payload,
        )

        # Ensure screening_results row exists (without touching legacy match_score)
        output_vars = (
            detail_payload.get("output_variables")
            or detail_payload.get("output_agent_variables")
            or detail_payload.get("final_agent_variables")
            or detail_payload.get("final_variables")
            or detail_payload.get("variables")
            or {}
        )
        recommendation = (
            output_vars.get("recommendation")
            or output_vars.get("final_recommendation")
            or output_vars.get("recruitment_recommendation")
            or detail_payload.get("recommendation")
            or detail_payload.get("recruitment_recommendation")
        )
        notes = output_vars.get("call_summary") or output_vars.get("summary")

        if norm_status == "COMPLETED" and interaction_row:
            if cycle.get("status") not in ("COMPLETED", "CANCELLED"):
                try:
                    self.supabase.table("screening_cycles").update({
                        "status": "COMPLETED"
                    }).eq("id", cycle_id).execute()
                except Exception as cy_err:
                    logger.warning(f"Could not update cycle status to COMPLETED: {redact_pii_text(str(cy_err))}")

            rec_interaction_id = analytics_interaction_id or detail_payload.get("interaction_id")
            rec_app_id = detail_payload.get("app_id")
            current_storage_url: Optional[str] = None

            if transcript_text or rec_interaction_id:
                try:
                    existing_rec = (
                        self.supabase.table("voice_recordings")
                        .select("id, storage_url")
                        .eq("tenant_id", tenant_id)
                        .eq("cycle_id", cycle_id)
                        .limit(1)
                        .execute()
                    )
                    dur_val = (
                        detail_payload.get("duration_in_seconds")
                        or detail_payload.get("call_duration_seconds")
                        or detail_payload.get("duration_seconds")
                    )
                    rec_fields: Dict[str, Any] = {
                        "duration_seconds": int(round(float(dur_val))) if dur_val is not None else None,
                    }
                    if transcript_text:
                        rec_fields["transcription"] = transcript_text

                    if existing_rec.data:
                        current_storage_url = existing_rec.data[0].get("storage_url")
                        self.supabase.table("voice_recordings").update(rec_fields).eq("id", existing_rec.data[0]["id"]).execute()
                    elif cycle.get("candidate_id"):
                        rec_url = str(
                            detail_payload.get("recording_url")
                            or f"https://agents.sarvam.ai/campaigns/{getattr(settings, 'SARVAM_CAMPAIGN_ID', 'test-atbiz-7fa8c7a0-49b9')}"
                        ).strip()
                        current_storage_url = rec_url
                        self.supabase.table("voice_recordings").insert({
                            "tenant_id": tenant_id,
                            "candidate_id": cycle["candidate_id"],
                            "application_id": application_id,
                            "cycle_id": cycle_id,
                            "storage_url": rec_url,
                            **rec_fields,
                        }).execute()
                except Exception as rec_err:
                    logger.warning(f"Could not upsert voice_recordings from analytics sync: {redact_pii_text(str(rec_err))}")

            if rec_interaction_id and (
                not current_storage_url or str(current_storage_url).startswith("https://agents.sarvam.ai/")
            ):
                try:
                    audio_bytes = await self.sarvam.download_recording(
                        str(rec_interaction_id),
                        app_id=str(rec_app_id) if rec_app_id else None,
                    )
                    if audio_bytes:
                        safe_name = f"{str(rec_interaction_id).strip().replace('/', '_')}.wav"
                        stored_ref = f"voice-recordings/{safe_name}"

                        def _upload_and_update_rec() -> None:
                            self.supabase.storage.from_("voice-recordings").upload(
                                safe_name,
                                audio_bytes,
                                {"content-type": "audio/wav", "upsert": "true"},
                            )
                            self.supabase.table("voice_recordings").update({
                                "storage_url": stored_ref,
                            }).eq("cycle_id", cycle_id).eq("tenant_id", tenant_id).execute()

                        await asyncio.to_thread(_upload_and_update_rec)
                        log_event(
                            logger,
                            logging.INFO,
                            "recording_download",
                            tenant_id=tenant_id,
                            screening_cycle_id=cycle_id,
                            reconciliation_outcome="recording_stored",
                        )
                    else:
                        log_event(
                            logger,
                            logging.WARNING,
                            "recording_download",
                            tenant_id=tenant_id,
                            screening_cycle_id=cycle_id,
                            reconciliation_outcome="recording_unavailable",
                        )
                except Exception as dl_err:
                    log_event(
                        logger,
                        logging.WARNING,
                        "recording_download",
                        tenant_id=tenant_id,
                        screening_cycle_id=cycle_id,
                        reconciliation_outcome="recording_download_failed",
                        error_type=type(dl_err).__name__,
                    )

            self._generate_or_refresh_report_for_application(
                tenant_id=tenant_id,
                application_id=application_id,
                cycle_id=cycle_id,
                candidate_interaction=interaction_row,
                recommendation=recommendation,
                notes=notes,
                transcript_text=transcript_text,
            )

        return {"status": "reconciled", "cycle_id": cycle_id, "attempt_id": attempt_id}

    def _upsert_interaction(
        self,
        tenant_id: str,
        cycle_id: str,
        attempt_id: Optional[str],
        analytics_interaction_id: Optional[str],
        status: str,
        payload: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        norm_status = normalize_interaction_status(status)
        existing = None
        if attempt_id:
            res = (
                self.supabase.table("screening_call_interactions")
                .select("*")
                .eq("tenant_id", tenant_id)
                .eq("sarvam_interaction_id", attempt_id)
                .limit(1)
                .execute()
            )
            if res.data:
                existing = res.data[0]

        final_status = (
            resolve_next_interaction_status(existing.get("status"), norm_status)
            if existing
            else norm_status
        )

        update_fields: Dict[str, Any] = {
            "status": final_status,
            "connectivity_status": payload.get("connectivity_status") or (existing.get("connectivity_status") if existing else None),
            "call_duration_seconds": (
                payload.get("call_duration_seconds")
                if payload.get("call_duration_seconds") is not None
                else (
                    payload.get("duration_seconds")
                    if payload.get("duration_seconds") is not None
                    else (
                        int(round(float(payload["duration_in_seconds"])))
                        if payload.get("duration_in_seconds") is not None
                        else (existing.get("call_duration_seconds") if existing else None)
                    )
                )
            ),
            "failure_reason": payload.get("failure_reason") or (existing.get("failure_reason") if existing else None),
            "raw_payload": payload,
            "initiated_at": payload.get("initiated_at") or payload.get("started_at") or (existing.get("initiated_at") if existing else None),
            "completed_at": payload.get("completed_at") or payload.get("ended_at") or (existing.get("completed_at") if existing else None),
        }
        if analytics_interaction_id:
            update_fields["sarvam_analytics_interaction_id"] = analytics_interaction_id

        if existing:
            res = (
                self.supabase.table("screening_call_interactions")
                .update(update_fields)
                .eq("id", existing["id"])
                .execute()
            )
            return res.data[0] if res.data else {**existing, **update_fields}

        # Compute next interaction_number for this cycle
        count_res = (
            self.supabase.table("screening_call_interactions")
            .select("interaction_number")
            .eq("tenant_id", tenant_id)
            .eq("cycle_id", cycle_id)
            .order("interaction_number", desc=True)
            .limit(1)
            .execute()
        )
        next_num = (int(count_res.data[0]["interaction_number"]) + 1) if count_res.data else 1
        insert_row = {
            "tenant_id": tenant_id,
            "cycle_id": cycle_id,
            "sarvam_interaction_id": attempt_id,
            "interaction_number": next_num,
            **update_fields,
        }
        res = self.supabase.table("screening_call_interactions").insert(insert_row).execute()
        return res.data[0] if res.data else insert_row

    def _generate_or_refresh_report_for_application(
        self,
        tenant_id: str,
        application_id: str,
        cycle_id: str,
        candidate_interaction: Dict[str, Any],
        recommendation: Optional[str] = None,
        notes: Optional[str] = None,
        transcript_text: Optional[str] = None,
    ) -> None:
        """
        Ensures older or incomplete attempts never overwrite a newer completed report.
        Never reads, writes, or modifies match_score.
        """
        sr_res = (
            self.supabase.table("screening_results")
            .select("id, cycle_id, recommendation, notes, report_status, report_source_interaction_id")
            .eq("tenant_id", tenant_id)
            .eq("cycle_id", cycle_id)
            .limit(1)
            .execute()
        )
        existing_sr = sr_res.data[0] if sr_res.data else None

        current_source_row = None
        if existing_sr and existing_sr.get("report_source_interaction_id"):
            src_res = (
                self.supabase.table("screening_call_interactions")
                .select("*")
                .eq("id", existing_sr["report_source_interaction_id"])
                .limit(1)
                .execute()
            )
            if src_res.data:
                current_source_row = src_res.data[0]

        if existing_sr and existing_sr.get("report_status") == "ready" and current_source_row is not None:
            if str(current_source_row.get("id")) == str(candidate_interaction.get("id")):
                return

        same_source = (
            current_source_row is not None
            and str(current_source_row.get("id")) == str(candidate_interaction.get("id"))
            and existing_sr.get("report_status") in ("not_generated", "pending", "failed", "partial")
        )
        if not same_source and not is_newer_completed_attempt(candidate_interaction, current_source_row):
            return

        app_res = (
            self.supabase.table("applications")
            .select("id, candidate_id, vacancy_id, client_id, site_id")
            .eq("tenant_id", tenant_id)
            .eq("id", application_id)
            .limit(1)
            .execute()
        )
        app_row = dict(app_res.data[0]) if app_res.data else {"id": application_id}

        # Resolve authoritative job title via applications.vacancy_id -> vacancies.designation_id -> designations.title
        if app_row.get("vacancy_id"):
            try:
                vac_res = (
                    self.supabase.table("vacancies")
                    .select("id, designation_id")
                    .eq("tenant_id", tenant_id)
                    .eq("id", app_row["vacancy_id"])
                    .limit(1)
                    .execute()
                )
                designation_id = vac_res.data[0].get("designation_id") if vac_res.data else None
                if designation_id:
                    des_res = (
                        self.supabase.table("designations")
                        .select("id, title")
                        .eq("tenant_id", tenant_id)
                        .eq("id", designation_id)
                        .limit(1)
                        .execute()
                    )
                    if des_res.data and des_res.data[0].get("title"):
                        app_row["job_role"] = des_res.data[0]["title"]
            except Exception as vac_err:
                logger.debug(f"Vacancy title lookup skipped for app {application_id}: {type(vac_err).__name__}")

        cand_row: Dict[str, Any] = {}
        if app_row.get("candidate_id"):
            cand_res = (
                self.supabase.table("candidates")
                .select("id, first_name, last_name, phone, email, location, last_qualification, experience_years")
                .eq("tenant_id", tenant_id)
                .eq("id", app_row["candidate_id"])
                .limit(1)
                .execute()
            )
            if cand_res.data:
                raw_cand = cand_res.data[0]
                full_name = " ".join(
                    part.strip()
                    for part in (raw_cand.get("first_name"), raw_cand.get("last_name"))
                    if isinstance(part, str) and part.strip()
                )
                exp_val = raw_cand.get("experience_years")
                cand_row = {
                    **raw_cand,
                    "full_name": full_name or None,
                    "experience": f"{exp_val} Years" if exp_val is not None else None,
                }

        norm_rec = normalize_recommendation(recommendation)
        existing_valid_rec = normalize_recommendation(existing_sr.get("recommendation")) if existing_sr else None
        effective_rec = norm_rec or existing_valid_rec

        log_event(
            logger,
            logging.INFO,
            "report_generation_start",
            tenant_id=tenant_id,
            screening_cycle_id=cycle_id,
        )
        try:
            report_data, report_status, report_error = build_screening_report(
                candidate=cand_row,
                application=app_row,
                interaction=candidate_interaction,
                existing_recommendation=effective_rec,
                transcript_text=transcript_text,
            )
            log_event(
                logger,
                logging.INFO,
                "report_generation",
                tenant_id=tenant_id,
                screening_cycle_id=cycle_id,
                reconciliation_outcome=report_status,
            )
        except Exception as exc:
            safe_err = redact_pii_text(str(exc))[:300]
            log_event(
                logger,
                logging.ERROR,
                "report_generation",
                exc_info=True,
                tenant_id=tenant_id,
                screening_cycle_id=cycle_id,
                reconciliation_outcome="failed",
                error_type=type(exc).__name__,
            )
            report_data = None
            report_status = "failed"
            report_error = safe_err

        # Never let a partial attempt overwrite an already ready report
        if existing_sr and existing_sr.get("report_status") == "ready" and report_status == "partial":
            return

        payload: Dict[str, Any] = {
            "report_status": report_status,
            "report_error": report_error,
            "report_source_interaction_id": candidate_interaction.get("id"),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if norm_rec is not None:
            payload["recommendation"] = norm_rec
        if notes:
            payload["notes"] = notes
        if report_data is not None:
            payload["report_data"] = report_data
            payload["report_generated_at"] = report_data["metadata"]["report_generated_at"]

        if existing_sr:
            self.supabase.table("screening_results").update(payload).eq("id", existing_sr["id"]).execute()
        else:
            self.supabase.table("screening_results").insert({
                "tenant_id": tenant_id,
                "application_id": application_id,
                "cycle_id": cycle_id,
                "recommendation": norm_rec,
                "notes": notes or "Screening completed",
                **payload,
            }).execute()

    def build_report_for_application(
        self,
        tenant_id: str,
        application_id: str,
    ) -> Dict[str, Any]:
        """
        Deterministically selects the latest completed interaction for an application
        and builds/refreshes its report without touching match_score.
        """
        cycles_res = (
            self.supabase.table("screening_cycles")
            .select("id")
            .eq("tenant_id", tenant_id)
            .eq("application_id", application_id)
            .execute()
        )
        cycle_ids = [c["id"] for c in (cycles_res.data or [])]
        if not cycle_ids:
            return {"report_status": "not_generated", "report_data": None}

        inter_res = (
            self.supabase.table("screening_call_interactions")
            .select("*")
            .eq("tenant_id", tenant_id)
            .in_("cycle_id", cycle_ids)
            .execute()
        )
        latest = select_latest_completed_interaction(inter_res.data or [])
        if not latest:
            return {"report_status": "not_generated", "report_data": None}

        rec_res = (
            self.supabase.table("voice_recordings")
            .select("transcription")
            .eq("tenant_id", tenant_id)
            .eq("cycle_id", latest["cycle_id"])
            .limit(1)
            .execute()
        )
        transcript_text = rec_res.data[0].get("transcription") if rec_res.data else None

        self._generate_or_refresh_report_for_application(
            tenant_id=tenant_id,
            application_id=application_id,
            cycle_id=latest["cycle_id"],
            candidate_interaction=latest,
            transcript_text=transcript_text,
        )
        sr_res = (
            self.supabase.table("screening_results")
            .select("report_status, report_generated_at, report_data, report_error")
            .eq("tenant_id", tenant_id)
            .eq("cycle_id", latest["cycle_id"])
            .limit(1)
            .execute()
        )
        return sr_res.data[0] if sr_res.data else {"report_status": "not_generated", "report_data": None}

    def backfill_reports_from_stored_webhooks(
        self,
        tenant_id: str,
        force_regenerate: bool = False,
    ) -> Dict[str, Any]:
        """
        Idempotently generates candidate screening reports directly from existing stored
        completed interactions and webhook payloads without making outbound calls or
        calling Sarvam Analytics.
        """
        cycles_res = (
            self.supabase.table("screening_cycles")
            .select("id, application_id")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        cycles = cycles_res.data or []
        app_ids = sorted({str(c["application_id"]) for c in cycles if c.get("application_id")})

        generated = 0
        skipped_ready = 0
        no_completed_attempt = 0
        failed = 0
        sample_errors: List[Dict[str, str]] = []

        for app_id in app_ids:
            if not _is_valid_uuid(app_id):
                continue
            if not force_regenerate:
                sr_res = (
                    self.supabase.table("screening_results")
                    .select("report_status")
                    .eq("tenant_id", tenant_id)
                    .eq("application_id", app_id)
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                if sr_res.data and sr_res.data[0].get("report_status") == "ready":
                    skipped_ready += 1
                    continue
            try:
                res = self.build_report_for_application(tenant_id=tenant_id, application_id=app_id)
                st = res.get("report_status")
                if st in ("ready", "partial"):
                    generated += 1
                elif st == "failed":
                    failed += 1
                    if len(sample_errors) < 5:
                        sample_errors.append({
                            "application_id": app_id,
                            "error": redact_pii_text(str(res.get("report_error") or "report_generation_failed"))[:200],
                        })
                else:
                    no_completed_attempt += 1
            except Exception as exc:
                failed += 1
                safe_err = redact_pii_text(f"{type(exc).__name__}: {str(exc)}")[:200]
                logger.warning(f"Webhook backfill failed for app {app_id}: {safe_err}")
                if len(sample_errors) < 5:
                    sample_errors.append({
                        "application_id": app_id,
                        "error": safe_err,
                    })

        return {
            "status": "completed",
            "applications_scanned": len(app_ids),
            "generated": generated,
            "skipped_ready": skipped_ready,
            "no_completed_attempt": no_completed_attempt,
            "failed": failed,
            "sample_errors": sample_errors,
        }

    async def sync_window(
        self,
        tenant_id: str,
        campaign_id: Optional[str] = None,
        lookback_days: int = 30,
        resume: bool = True,
    ) -> Dict[str, Any]:
        """
        Executes a resumable, paginated Analytics sync over a fixed
        [window_start, window_end] so new attempts arriving during sync
        do not shift pagination offsets.
        """
        target_campaign = campaign_id or getattr(settings, "SARVAM_CAMPAIGN_ID", "test-atbiz-7fa8c7a0-49b9")
        lock = self._get_sync_lock()
        if lock.locked():
            log_event(
                logger,
                logging.WARNING,
                "analytics_sync_window",
                tenant_id=tenant_id,
                reconciliation_outcome="skipped_overlapping_sync",
            )
            return {
                "status": "skipped_overlapping_sync",
                "campaign_id": target_campaign,
                "reason": "sync_already_in_progress",
            }
        async with lock:
            log_event(
                logger,
                logging.INFO,
                "analytics_sync_window_start",
                tenant_id=tenant_id,
                lookback_days=lookback_days,
                resume=resume,
            )
            return await self._sync_window_locked(
                tenant_id=tenant_id,
                target_campaign=target_campaign,
                lookback_days=lookback_days,
                resume=resume,
            )

    async def _sync_window_locked(
        self,
        tenant_id: str,
        target_campaign: str,
        lookback_days: int = 30,
        resume: bool = True,
    ) -> Dict[str, Any]:
        state_res = (
            self.supabase.table("screening_analytics_sync_state")
            .select("*")
            .eq("tenant_id", tenant_id)
            .eq("campaign_id", target_campaign)
            .limit(1)
            .execute()
        )
        state = state_res.data[0] if state_res.data else None

        now_utc = datetime.now(timezone.utc)
        if resume and state and state.get("status") in ("running", "failed"):
            window_start = state["window_start"]
            window_end = state["window_end"]
            offset = int(state.get("last_offset") or 0)
        else:
            window_end_dt = now_utc
            window_start_dt = (
                datetime.fromisoformat(str(state["last_synced_at"]).replace("Z", "+00:00")) - timedelta(minutes=15)
                if (resume and state and state.get("last_synced_at") and lookback_days < 30)
                else (window_end_dt - timedelta(days=lookback_days))
            )
            window_start = _utc_iso(window_start_dt)
            window_end = _utc_iso(window_end_dt)
            offset = 0

        self.supabase.table("screening_analytics_sync_state").upsert({
            "tenant_id": tenant_id,
            "campaign_id": target_campaign,
            "window_start": window_start,
            "window_end": window_end,
            "last_offset": offset,
            "status": "running",
            "last_error": None,
            "updated_at": _utc_iso(now_utc),
        }, on_conflict="tenant_id,campaign_id").execute()

        reconciled_count = 0
        quarantined_count = 0
        quarantine_persist_failed = 0
        skipped_count = 0
        failed_count = 0
        sample_errors: List[Dict[str, str]] = []

        try:
            while True:
                page = await self.sarvam.fetch_analytics_attempts(
                    start_datetime=window_start,
                    end_datetime=window_end,
                    offset=offset,
                    limit=500,
                )
                items: List[Dict[str, Any]] = page.get("items") or page.get("attempts") or []
                for item in items:
                    if not isinstance(item, dict):
                        skipped_count += 1
                        continue
                    try:
                        result = await self.reconcile_attempt(tenant_id=tenant_id, attempt_item=item)
                        st = result.get("status")
                        if st == "quarantined":
                            quarantined_count += 1
                            if result.get("quarantine_persisted") is False:
                                quarantine_persist_failed += 1
                        elif st == "skipped":
                            skipped_count += 1
                        else:
                            reconciled_count += 1
                    except Exception as rec_exc:
                        if _is_systemic_error(rec_exc):
                            raise
                        failed_count += 1
                        safe_rec_err = redact_pii_text(f"{type(rec_exc).__name__}: {str(rec_exc)}")[:200]
                        logger.warning(f"analytics_sync_record_failed campaign={target_campaign}: {safe_rec_err}")
                        if len(sample_errors) < 5:
                            sample_errors.append({
                                "attempt_id": redact_pii_text(
                                    str(item.get("attempt_id") or item.get("job_id") or item.get("id") or "unknown")
                                )[:100],
                                "error": safe_rec_err,
                            })

                log_event(
                    logger,
                    logging.INFO if failed_count == 0 else logging.WARNING,
                    "analytics_sync_page",
                    tenant_id=tenant_id,
                    reconciliation_outcome=f"offset={offset},items={len(items)},reconciled={reconciled_count},quarantined={quarantined_count},failed={failed_count}",
                )

                pagination = page.get("pagination") or {}
                has_more = bool(pagination.get("more"))
                next_offset = pagination.get("next_offset")
                if not has_more or next_offset is None:
                    break

                offset = int(next_offset)
                self.supabase.table("screening_analytics_sync_state").update({
                    "last_offset": offset,
                    "updated_at": _utc_iso(datetime.now(timezone.utc)),
                }).eq("tenant_id", tenant_id).eq("campaign_id", target_campaign).execute()

            if failed_count > 0:
                self.supabase.table("screening_analytics_sync_state").update({
                    "status": "failed",
                    "last_offset": offset,
                    "last_error": f"{failed_count} record(s) failed reconciliation",
                    "updated_at": _utc_iso(datetime.now(timezone.utc)),
                }).eq("tenant_id", tenant_id).eq("campaign_id", target_campaign).execute()
            else:
                self.supabase.table("screening_analytics_sync_state").update({
                    "status": "completed",
                    "last_offset": 0,
                    "last_synced_at": window_end,
                    "last_error": None,
                    "updated_at": _utc_iso(datetime.now(timezone.utc)),
                }).eq("tenant_id", tenant_id).eq("campaign_id", target_campaign).execute()

            log_event(
                logger,
                logging.WARNING if failed_count > 0 else logging.INFO,
                "analytics_sync_window",
                tenant_id=tenant_id,
                reconciliation_outcome="completed_with_errors" if failed_count > 0 else "completed",
            )
            return {
                "status": "completed_with_errors" if failed_count > 0 else "completed",
                "window_start": window_start,
                "window_end": window_end,
                "reconciled": reconciled_count,
                "quarantined": quarantined_count,
                "quarantine_write_failures": quarantine_persist_failed,
                "skipped": skipped_count,
                "failed": failed_count,
                "sample_errors": sample_errors,
            }
        except Exception as exc:
            safe_err = redact_pii_text(str(exc))[:300]
            log_event(
                logger,
                logging.ERROR,
                "analytics_sync_window",
                exc_info=True,
                tenant_id=tenant_id,
                reconciliation_outcome="failed",
                error_type=type(exc).__name__,
            )
            self.supabase.table("screening_analytics_sync_state").update({
                "status": "failed",
                "last_offset": offset,
                "last_error": safe_err,
                "updated_at": _utc_iso(datetime.now(timezone.utc)),
            }).eq("tenant_id", tenant_id).eq("campaign_id", target_campaign).execute()
            raise


analytics_sync_service = AnalyticsSyncService()
