import hashlib
import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.database import get_supabase
from app.services.gdrive_service import GoogleDriveService
from app.utils.secret_crypto import decrypt_secret
from app.utils.structured_logging import log_event
from app.utils.whatsapp_media_security import (
    InvalidResumeFileError,
    MediaSecurityError,
    MediaSizeLimitError,
    sanitize_resume_filename,
    validate_resume_file_content,
)

logger = logging.getLogger(__name__)

DPDP_CONSENT_LINE = (
    "Note: Please forward resumes only with the candidate's consent "
    "(India DPDP Act)."
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_digits(value: Optional[str]) -> str:
    return re.sub(r"\D", "", str(value or ""))


def _normalize_phone_last10(value: Optional[str]) -> str:
    digits = _normalize_digits(value)
    if len(digits) >= 10:
        return digits[-10:]
    return digits


class WhatsAppResumeWorkflow:
    """
    Handles the multi-step WhatsApp resume intake workflow:
    document -> stage in Drive -> ask State -> ask Position ->
    copy to every matching [Client]/[State]/[Position] -> delete staged file.
    """

    def __init__(self, supabase: Any = None, gdrive: Optional[GoogleDriveService] = None):
        self.supabase = supabase or get_supabase()
        self.gdrive = gdrive or GoogleDriveService()

    # ------------------------------------------------------------------
    # Tenant & Sender Authorization
    # ------------------------------------------------------------------

    def get_tenant_drive_root(self, tenant_id: str) -> Optional[str]:
        res = (
            self.supabase.table("tenants")
            .select("settings")
            .eq("id", tenant_id)
            .eq("status", "active")
            .execute()
        )
        if not res.data:
            return None
        t_settings = res.data[0].get("settings") or {}
        root_id = (t_settings.get("drive_root_folder_id") or "").strip()
        return root_id or None

    def authorize_sender(self, tenant_id: str, sender_wa_id: str) -> Tuple[bool, Optional[Dict[str, Any]], str]:
        """
        Allow only active profiles in `tenant_id` with Resume Desk access.
        A phone number matching 0 or >1 profiles (across any tenant) is rejected.
        """
        norm_sender = _normalize_phone_last10(sender_wa_id)
        if not norm_sender or len(norm_sender) < 10:
            return False, None, "invalid_sender"

        res = (
            self.supabase.table("profiles")
            .select("id, tenant_id, account_tier, status, phone")
            .ilike("phone", f"%{norm_sender[-4:]}%")
            .execute()
        )
        matches = [
            row
            for row in (res.data or [])
            if _normalize_phone_last10(row.get("phone")) == norm_sender
        ]

        if len(matches) == 0:
            return False, None, "unknown_sender"
        if len(matches) > 1:
            return False, None, "ambiguous_sender"

        profile = matches[0]
        if profile.get("tenant_id") != tenant_id:
            return False, None, "cross_tenant_sender"
        if profile.get("status") != "active":
            return False, None, "inactive_sender"

        tier = profile.get("account_tier")
        if tier in ("tenant_admin", "tenant_super_admin", "developer"):
            return True, profile, "authorized"

        mod_res = (
            self.supabase.table("user_module_assignments")
            .select("module_ids, module_id")
            .eq("user_id", profile["id"])
            .execute()
        )
        has_resume_desk = False
        for row in mod_res.data or []:
            mod_ids = row.get("module_ids") or []
            if isinstance(mod_ids, list) and "resume_desk" in mod_ids:
                has_resume_desk = True
                break
            if row.get("module_id") == "resume_desk":
                has_resume_desk = True
                break

        if not has_resume_desk:
            return False, None, "missing_resume_desk_access"

        return True, profile, "authorized"

    def check_document_rate_limit(self, tenant_id: str, sender_wa_id: str) -> bool:
        """Returns True if sender is within hourly document limit, False if exceeded."""
        limit = max(1, int(getattr(settings, "WHATSAPP_RATE_LIMIT_PER_HOUR", 50)))
        cutoff = (_utc_now() - timedelta(hours=1)).isoformat()
        res = (
            self.supabase.table("whatsapp_inbound_jobs")
            .select("id", count="exact")
            .eq("tenant_id", tenant_id)
            .eq("sender_wa_id", sender_wa_id)
            .eq("event_type", "document")
            .gte("created_at", cutoff)
            .execute()
        )
        count = res.count if getattr(res, "count", None) is not None else len(res.data or [])
        return count <= limit

    # ------------------------------------------------------------------
    # State & Position Menus (Strictly Tenant-Scoped)
    # ------------------------------------------------------------------

    def get_tenant_states(self, tenant_id: str) -> List[str]:
        res = (
            self.supabase.table("client_sites")
            .select("state, site_name")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        states = sorted({
            str(r.get("state") or r.get("site_name") or "").strip()
            for r in (res.data or [])
            if (r.get("state") or r.get("site_name") or "").strip()
        })
        return states

    def get_positions_for_state(self, tenant_id: str, state_name: str) -> List[str]:
        sites_res = (
            self.supabase.table("client_sites")
            .select("client_id, state, site_name")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        norm_target = state_name.strip().lower()
        matching_client_ids = {
            r["client_id"]
            for r in (sites_res.data or [])
            if r.get("client_id")
            and str(r.get("state") or r.get("site_name") or "").strip().lower() == norm_target
        }
        if not matching_client_ids:
            return []

        desig_res = (
            self.supabase.table("designations")
            .select("client_id, title")
            .eq("tenant_id", tenant_id)
            .in_("client_id", list(matching_client_ids))
            .execute()
        )
        positions = sorted({
            str(r.get("title") or "").strip()
            for r in (desig_res.data or [])
            if (r.get("title") or "").strip()
        })
        return positions

    def find_matching_client_targets(
        self,
        tenant_id: str,
        state_name: str,
        position_name: str,
    ) -> List[Dict[str, str]]:
        """
        Return every (client_id, client_name, site_id, state_name, position_name)
        in `tenant_id` where both the State and Position exist for that client.
        """
        clients_res = (
            self.supabase.table("clients")
            .select("id, code, name")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        clients_by_id = {c["id"]: c for c in (clients_res.data or []) if c.get("id")}

        sites_res = (
            self.supabase.table("client_sites")
            .select("id, client_id, state, site_name")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        desig_res = (
            self.supabase.table("designations")
            .select("client_id, title")
            .eq("tenant_id", tenant_id)
            .execute()
        )

        norm_state = state_name.strip().lower()
        norm_pos = position_name.strip().lower()

        clients_with_pos: Dict[str, str] = {}
        for d in desig_res.data or []:
            cid = d.get("client_id")
            title = str(d.get("title") or "").strip()
            if cid and title.lower() == norm_pos:
                clients_with_pos[cid] = title

        targets: List[Dict[str, str]] = []
        seen_clients = set()
        for s in sites_res.data or []:
            cid = s.get("client_id")
            s_label = str(s.get("state") or s.get("site_name") or "").strip()
            if (
                not cid
                or cid in seen_clients
                or cid not in clients_with_pos
                or cid not in clients_by_id
                or s_label.lower() != norm_state
            ):
                continue
            seen_clients.add(cid)
            c = clients_by_id[cid]
            client_folder_name = str(c.get("code") or c.get("name") or cid).strip()
            targets.append({
                "client_id": cid,
                "client_name": client_folder_name,
                "site_id": s["id"],
                "state_name": s_label,
                "position_name": clients_with_pos[cid],
            })
        return targets

    # ------------------------------------------------------------------
    # Menu Formatting & Reply Validation
    # ------------------------------------------------------------------

    @staticmethod
    def _format_numbered_menu(header: str, options: List[str], include_consent: bool = False) -> str:
        lines = [header, ""]
        for idx, opt in enumerate(options, start=1):
            lines.append(f"{idx}. {opt}")
        lines.append("")
        lines.append("Reply with the number (e.g. 1) or exact name.")
        if include_consent:
            lines.append("")
            lines.append(DPDP_CONSENT_LINE)
        return "\n".join(lines)

    @staticmethod
    def _match_menu_reply(reply_text: str, menu_options: List[str]) -> Optional[str]:
        raw = (reply_text or "").strip()
        if not raw or not menu_options:
            return None
        if raw.isdigit():
            idx = int(raw)
            if 1 <= idx <= len(menu_options):
                return menu_options[idx - 1]
            return None
        lowered = raw.lower()
        for opt in menu_options:
            if opt.strip().lower() == lowered:
                return opt
        return None

    # ------------------------------------------------------------------
    # Active Session & Queue Management
    # ------------------------------------------------------------------

    def _get_active_session(self, tenant_id: str, sender_wa_id: str) -> Optional[Dict[str, Any]]:
        res = (
            self.supabase.table("whatsapp_resume_sessions")
            .select("*")
            .eq("tenant_id", tenant_id)
            .eq("sender_wa_id", sender_wa_id)
            .in_("step", ["awaiting_state", "awaiting_position", "copying"])
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def _start_session_for_staged_file(
        self,
        tenant_id: str,
        sender_wa_id: str,
        profile_id: str,
        staged_file_id: str,
        staged_folder_id: str,
        file_name: str,
        mime_type: str,
        file_sha256: str,
        wa_sender: Any,
    ) -> Dict[str, Any]:
        states = self.get_tenant_states(tenant_id)
        if not states:
            self.gdrive.delete_file(staged_file_id)
            wa_sender.send_text_message(
                sender_wa_id,
                "⚠️ No states are configured for your organization yet. File was not accepted.",
            )
            return {"status": "no_states_configured"}

        expires_at = (_utc_now() + timedelta(days=settings.WHATSAPP_SESSION_EXPIRE_DAYS)).isoformat()
        session_row = {
            "tenant_id": tenant_id,
            "sender_wa_id": sender_wa_id,
            "profile_id": profile_id,
            "step": "awaiting_state",
            "staged_drive_file_id": staged_file_id,
            "staged_folder_id": staged_folder_id,
            "file_name": file_name,
            "mime_type": mime_type,
            "file_sha256": file_sha256,
            "menu_options": states,
            "expires_at": expires_at,
        }
        ins = self.supabase.table("whatsapp_resume_sessions").insert(session_row).execute()
        session_id = ins.data[0]["id"] if ins.data else None

        prompt = self._format_numbered_menu(
            f"📄 Received *{file_name}*.\nWhich *State* is this resume for?",
            states,
            include_consent=True,
        )
        wa_sender.send_text_message(sender_wa_id, prompt)
        return {"status": "awaiting_state", "session_id": session_id}

    def _promote_next_queued_file(
        self,
        tenant_id: str,
        sender_wa_id: str,
        wa_sender: Any,
    ) -> Optional[Dict[str, Any]]:
        q_res = (
            self.supabase.table("whatsapp_resume_queue")
            .select("*")
            .eq("tenant_id", tenant_id)
            .eq("sender_wa_id", sender_wa_id)
            .eq("status", "queued")
            .order("created_at", desc=False)
            .limit(1)
            .execute()
        )
        if not q_res.data:
            return None

        item = q_res.data[0]
        upd = (
            self.supabase.table("whatsapp_resume_queue")
            .update({"status": "promoted"})
            .eq("id", item["id"])
            .eq("status", "queued")
            .execute()
        )
        if not upd.data:
            return None

        return self._start_session_for_staged_file(
            tenant_id=tenant_id,
            sender_wa_id=sender_wa_id,
            profile_id=item.get("profile_id"),
            staged_file_id=item["staged_drive_file_id"],
            staged_folder_id=item.get("staged_folder_id") or "",
            file_name=item["file_name"],
            mime_type=item["mime_type"],
            file_sha256=item.get("file_sha256") or "",
            wa_sender=wa_sender,
        )

    # ------------------------------------------------------------------
    # Document & Reply Handlers
    # ------------------------------------------------------------------

    def handle_document_job(
        self,
        tenant_id: str,
        sender_wa_id: str,
        message_id: str,
        media_id: Optional[str],
        direct_url: Optional[str],
        orig_filename: Optional[str],
        wa_service: Any,
    ) -> Dict[str, Any]:
        authorized, profile, auth_reason = self.authorize_sender(tenant_id, sender_wa_id)
        if not authorized:
            log_event(
                logger,
                logging.WARNING,
                "wa_sender_rejected",
                tenant_id=tenant_id,
                reason=auth_reason,
            )
            return {"status": "rejected_sender", "reason": auth_reason}

        if not self.check_document_rate_limit(tenant_id, sender_wa_id):
            wa_service.send_text_message(
                sender_wa_id,
                f"⚠️ Hourly upload limit reached ({settings.WHATSAPP_RATE_LIMIT_PER_HOUR} files/hour). "
                "This file was not accepted; please try again later.",
            )
            return {"status": "rate_limited"}

        drive_root = self.get_tenant_drive_root(tenant_id)
        if not drive_root:
            wa_service.send_text_message(
                sender_wa_id,
                "⚠️ Google Drive root folder is not configured for your organization. File was not accepted.",
            )
            return {"status": "missing_drive_root"}

        try:
            file_bytes, _ = wa_service.download_media_bytes(media_id, direct_url=direct_url)
        except (MediaSizeLimitError, MediaSecurityError) as exc:
            wa_service.send_text_message(
                sender_wa_id,
                f"⚠️ File not accepted: {exc}",
            )
            return {"status": "rejected_media_security"}

        if not file_bytes:
            wa_service.send_text_message(
                sender_wa_id,
                "⚠️ Could not download the file. Please try forwarding it again.",
            )
            return {"status": "download_failed"}

        if len(file_bytes) > settings.WHATSAPP_MAX_MEDIA_BYTES:
            wa_service.send_text_message(
                sender_wa_id,
                "⚠️ File exceeds the maximum allowed size (10 MB) and was not accepted.",
            )
            return {"status": "oversized_file"}

        try:
            canonical_ext, canonical_mime = validate_resume_file_content(file_bytes)
        except InvalidResumeFileError as exc:
            wa_service.send_text_message(
                sender_wa_id,
                f"⚠️ File not accepted: {exc}",
            )
            return {"status": "invalid_file_content"}

        clean_name = sanitize_resume_filename(orig_filename, canonical_ext)
        staged_name = f"staged_{uuid.uuid4().hex[:8]}_{clean_name}"
        file_sha256 = hashlib.sha256(file_bytes).hexdigest()

        whatsapp_folder_id = self.gdrive.get_whatsapp_folder_id(root_folder_id=drive_root)
        drive_file = self.gdrive.upload_file(
            folder_id=whatsapp_folder_id,
            file_name=staged_name,
            file_bytes=file_bytes,
            mime_type=canonical_mime,
        )
        staged_file_id = drive_file["id"]

        active_session = self._get_active_session(tenant_id, sender_wa_id)
        if active_session:
            try:
                self.supabase.table("whatsapp_resume_queue").insert({
                    "tenant_id": tenant_id,
                    "sender_wa_id": sender_wa_id,
                    "profile_id": profile["id"],
                    "source_message_id": message_id,
                    "staged_drive_file_id": staged_file_id,
                    "staged_folder_id": whatsapp_folder_id,
                    "file_name": clean_name,
                    "mime_type": canonical_mime,
                    "file_sha256": file_sha256,
                    "status": "queued",
                }).execute()
            except Exception as exc:
                if "23505" in str(exc) or "duplicate" in str(exc).lower():
                    return {"status": "duplicate_queued"}
                raise

            wa_service.send_text_message(
                sender_wa_id,
                f"📥 Queued *{clean_name}*. Please finish selecting for *{active_session['file_name']}* first.",
            )
            return {"status": "queued", "staged_drive_file_id": staged_file_id}

        return self._start_session_for_staged_file(
            tenant_id=tenant_id,
            sender_wa_id=sender_wa_id,
            profile_id=profile["id"],
            staged_file_id=staged_file_id,
            staged_folder_id=whatsapp_folder_id,
            file_name=clean_name,
            mime_type=canonical_mime,
            file_sha256=file_sha256,
            wa_sender=wa_service,
        )

    def handle_text_job(
        self,
        tenant_id: str,
        sender_wa_id: str,
        text_body: str,
        wa_service: Any,
    ) -> Dict[str, Any]:
        authorized, _, auth_reason = self.authorize_sender(tenant_id, sender_wa_id)
        if not authorized:
            log_event(
                logger,
                logging.WARNING,
                "wa_text_sender_rejected",
                tenant_id=tenant_id,
                reason=auth_reason,
            )
            return {"status": "rejected_sender", "reason": auth_reason}

        session = self._get_active_session(tenant_id, sender_wa_id)
        if not session:
            wa_service.send_text_message(
                sender_wa_id,
                f"Please forward a PDF, DOC, or DOCX resume to begin.\n\n{DPDP_CONSENT_LINE}",
            )
            return {"status": "no_active_session"}

        step = session.get("step")
        menu_options = session.get("menu_options") or []

        if step == "copying":
            return self._execute_session_copies(session, wa_service)

        chosen = self._match_menu_reply(text_body, menu_options)
        if not chosen:
            label = "State" if step == "awaiting_state" else "Position"
            retry_msg = self._format_numbered_menu(
                f"⚠️ Invalid selection. Please choose a *{label}* from the list:",
                menu_options,
            )
            wa_service.send_text_message(sender_wa_id, retry_msg)
            return {"status": "invalid_menu_reply", "step": step}

        if step == "awaiting_state":
            positions = self.get_positions_for_state(tenant_id, chosen)
            if not positions:
                wa_service.send_text_message(
                    sender_wa_id,
                    f"⚠️ No positions are configured for *{chosen}*. Please pick another State.",
                )
                return {"status": "no_positions_for_state"}

            upd = (
                self.supabase.table("whatsapp_resume_sessions")
                .update({
                    "step": "awaiting_position",
                    "selected_state": chosen,
                    "menu_options": positions,
                    "updated_at": _utc_now().isoformat(),
                })
                .eq("id", session["id"])
                .eq("step", "awaiting_state")
                .execute()
            )
            if not upd.data:
                return {"status": "session_step_conflict"}

            prompt = self._format_numbered_menu(
                f"State: *{chosen}*\nWhich *Position* is *{session['file_name']}* for?",
                positions,
            )
            wa_service.send_text_message(sender_wa_id, prompt)
            return {"status": "awaiting_position", "selected_state": chosen}

        if step == "awaiting_position":
            upd = (
                self.supabase.table("whatsapp_resume_sessions")
                .update({
                    "step": "copying",
                    "selected_position": chosen,
                    "updated_at": _utc_now().isoformat(),
                })
                .eq("id", session["id"])
                .eq("step", "awaiting_position")
                .execute()
            )
            if not upd.data:
                return {"status": "session_step_conflict"}

            updated_session = upd.data[0]
            return self._execute_session_copies(updated_session, wa_service)

        return {"status": "ignored_step", "step": step}

    def _execute_session_copies(self, session: Dict[str, Any], wa_service: Any) -> Dict[str, Any]:
        tenant_id = session["tenant_id"]
        session_id = session["id"]
        sender_wa_id = session["sender_wa_id"]
        state_name = session.get("selected_state") or ""
        position_name = session.get("selected_position") or ""

        drive_root = self.get_tenant_drive_root(tenant_id)
        if not drive_root:
            raise ValueError("Tenant drive_root_folder_id is not configured")

        # 1. Ensure copy plan rows exist in whatsapp_resume_copies
        existing_copies = (
            self.supabase.table("whatsapp_resume_copies")
            .select("*")
            .eq("session_id", session_id)
            .execute()
        ).data or []

        if not existing_copies:
            targets = self.find_matching_client_targets(tenant_id, state_name, position_name)
            if not targets:
                wa_service.send_text_message(
                    sender_wa_id,
                    f"⚠️ No matching Client folders found for *{state_name} / {position_name}*.",
                )
                return {"status": "no_matching_targets"}

            target_file_name = f"{sender_wa_id}_{session['file_name']}"
            plan_rows = []
            for t in targets:
                client_fid = self.gdrive.get_or_create_folder_cached(t["client_name"], drive_root)
                state_fid = self.gdrive.get_or_create_folder_cached(t["state_name"], client_fid)
                pos_fid = self.gdrive.get_or_create_folder_cached(t["position_name"], state_fid)
                plan_rows.append({
                    "session_id": session_id,
                    "tenant_id": tenant_id,
                    "client_id": t["client_id"],
                    "client_name": t["client_name"],
                    "site_id": t["site_id"],
                    "state_name": t["state_name"],
                    "position_name": t["position_name"],
                    "target_folder_id": pos_fid,
                    "target_file_name": target_file_name,
                    "status": "pending",
                })

            self.supabase.table("whatsapp_resume_copies").upsert(
                plan_rows,
                on_conflict="session_id, target_folder_id",
            ).execute()
            existing_copies = (
                self.supabase.table("whatsapp_resume_copies")
                .select("*")
                .eq("session_id", session_id)
                .execute()
            ).data or []

        # 2. Retry-safe copy for each pending/failed target folder
        all_succeeded = True
        copied_clients: List[str] = []
        for row in existing_copies:
            if row.get("status") == "copied" and row.get("target_drive_file_id"):
                copied_clients.append(row["client_name"])
                continue

            try:
                existing_drive = self.gdrive.find_file_in_folder(
                    row["target_file_name"],
                    row["target_folder_id"],
                )
                if existing_drive and existing_drive.get("id"):
                    target_drive_id = existing_drive["id"]
                else:
                    copied = self.gdrive.copy_file(
                        file_id=session["staged_drive_file_id"],
                        target_folder_id=row["target_folder_id"],
                        new_name=row["target_file_name"],
                    )
                    target_drive_id = copied["id"]

                self.supabase.table("whatsapp_resume_copies").update({
                    "status": "copied",
                    "target_drive_file_id": target_drive_id,
                    "last_error": None,
                    "updated_at": _utc_now().isoformat(),
                }).eq("id", row["id"]).execute()
                copied_clients.append(row["client_name"])
            except Exception as exc:
                all_succeeded = False
                self.supabase.table("whatsapp_resume_copies").update({
                    "status": "failed",
                    "last_error": type(exc).__name__,
                    "updated_at": _utc_now().isoformat(),
                }).eq("id", row["id"]).execute()

        if not all_succeeded:
            return {"status": "partial_copy_retry_needed", "session_id": session_id}

        # 3. Delete staged file ONLY after all target copies succeeded
        self.gdrive.delete_file(session["staged_drive_file_id"])

        self.supabase.table("whatsapp_resume_sessions").update({
            "step": "completed",
            "updated_at": _utc_now().isoformat(),
        }).eq("id", session_id).execute()

        client_list = ", ".join(copied_clients)
        wa_service.send_text_message(
            sender_wa_id,
            f"✅ Saved *{session['file_name']}* to:\n"
            f"📁 {state_name} → {position_name}\n"
            f"🏢 Clients: {client_list}\n\n"
            "It will appear in Resume Desk on the next sync.",
        )

        # 4. Promote next queued file for this sender (if any)
        self._promote_next_queued_file(tenant_id, sender_wa_id, wa_service)

        return {
            "status": "completed",
            "session_id": session_id,
            "copied_clients": copied_clients,
        }

    # ------------------------------------------------------------------
    # Recovery & Retention Workers
    # ------------------------------------------------------------------

    def recover_stuck_jobs(self, wa_service_factory: Any) -> Dict[str, int]:
        """
        Retry pending/failed jobs whose next_retry_at <= now, and reclaim
        processing jobs whose lock is older than 5 minutes (e.g. server restart).
        Also retries sessions stuck in 'copying'.
        """
        now = _utc_now()
        stale_lock = (now - timedelta(minutes=5)).isoformat()
        stats = {"jobs_retried": 0, "jobs_dead_lettered": 0, "copy_sessions_retried": 0}

        res = (
            self.supabase.table("whatsapp_inbound_jobs")
            .select("*")
            .in_("status", ["pending", "failed", "processing"])
            .execute()
        )
        for job in res.data or []:
            status = job.get("status")
            if status == "processing" and (job.get("locked_at") or "") > stale_lock:
                continue
            if status in ("pending", "failed") and (job.get("next_retry_at") or "") > now.isoformat():
                continue

            if int(job.get("attempts") or 0) >= int(job.get("max_attempts") or 5):
                self.supabase.table("whatsapp_inbound_jobs").update({
                    "status": "dead_letter",
                    "updated_at": now.isoformat(),
                }).eq("id", job["id"]).execute()
                stats["jobs_dead_lettered"] += 1
                continue

            svc = wa_service_factory(tenant_id=job["tenant_id"])
            svc.process_inbound_job(job["id"])
            stats["jobs_retried"] += 1

        copy_res = (
            self.supabase.table("whatsapp_resume_sessions")
            .select("*")
            .eq("step", "copying")
            .execute()
        )
        for sess in copy_res.data or []:
            svc = wa_service_factory(tenant_id=sess["tenant_id"])
            self._execute_session_copies(sess, svc)
            stats["copy_sessions_retried"] += 1

        return stats

    def run_retention_sweep(self, wa_service_factory: Any) -> Dict[str, int]:
        """
        - Remind senders after 24h for unanswered active sessions.
        - Delete staged Drive files and expire sessions after 7 days, notifying the sender.
        """
        now = _utc_now()
        remind_cutoff = (now - timedelta(hours=settings.WHATSAPP_SESSION_REMIND_HOURS)).isoformat()
        stats = {"reminded": 0, "expired": 0}

        res = (
            self.supabase.table("whatsapp_resume_sessions")
            .select("*")
            .in_("step", ["awaiting_state", "awaiting_position"])
            .execute()
        )
        for sess in res.data or []:
            svc = wa_service_factory(tenant_id=sess["tenant_id"])
            if (sess.get("expires_at") or "") <= now.isoformat():
                self.gdrive.delete_file(sess["staged_drive_file_id"])
                self.supabase.table("whatsapp_resume_sessions").update({
                    "step": "expired",
                    "updated_at": now.isoformat(),
                }).eq("id", sess["id"]).execute()
                svc.send_text_message(
                    sess["sender_wa_id"],
                    f"🗑️ Your pending resume *{sess['file_name']}* was deleted after "
                    f"{settings.WHATSAPP_SESSION_EXPIRE_DAYS} days without selection.",
                )
                stats["expired"] += 1
                self._promote_next_queued_file(sess["tenant_id"], sess["sender_wa_id"], svc)
            elif not sess.get("reminded_at") and (sess.get("created_at") or "") <= remind_cutoff:
                self.supabase.table("whatsapp_resume_sessions").update({
                    "reminded_at": now.isoformat(),
                    "updated_at": now.isoformat(),
                }).eq("id", sess["id"]).execute()
                svc.send_text_message(
                    sess["sender_wa_id"],
                    f"⏰ Reminder: please reply to categorize *{sess['file_name']}*, "
                    f"or it will be deleted after {settings.WHATSAPP_SESSION_EXPIRE_DAYS} days.",
                )
                stats["reminded"] += 1

        return stats
