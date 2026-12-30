import hashlib
import json
import logging
import re
import time
import base64
from datetime import datetime, timedelta, timezone
import requests
from typing import Dict, Any, List, Optional, Tuple
from app.config import settings
from app.database import get_supabase
from app.services.gdrive_service import GoogleDriveService
from app.services.ingestion_service import IngestionService
from app.services.whatsapp_resume_flow import WhatsAppResumeWorkflow
from app.utils.secret_crypto import decrypt_secret
from app.utils.structured_logging import log_event
from app.utils.whatsapp_media_security import (
    MediaSecurityError,
    MediaSizeLimitError,
    safe_stream_download,
)

logger = logging.getLogger(__name__)

GRAPH_API_URL = "https://graph.facebook.com/v21.0"

# Fallback in-memory deduplication cache if Postgres table is not yet migrated
_PROCESSED_MESSAGES: Dict[str, float] = {}


class WhatsAppService:
    def __init__(self, tenant_id: Optional[str] = None):
        self.tenant_id = tenant_id
        self.api_token = settings.WHATSAPP_API_TOKEN
        self.phone_number_id = settings.WHATSAPP_PHONE_NUMBER_ID
        self.dovesoft_key = None if tenant_id else settings.DOVESOFT_API_KEY
        self.dovesoft_waba = None if tenant_id else settings.DOVESOFT_WABA_NUMBER
        self._tenant_dovesoft_config: Optional[Dict[str, Any]] = None
        self._tenant_dovesoft_loaded: bool = False
        self.gdrive = GoogleDriveService()

    def _normalize_recipient_phone(self, phone: Optional[str]) -> str:
        digits = self._normalize_digits(phone)
        if len(digits) == 10:
            return f"91{digits}"
        return digits

    def get_tenant_dovesoft_config(self) -> Optional[Dict[str, Any]]:
        """
        Load and decrypt per-tenant Dovesoft settings from tenants.settings.
        Strict multi-tenancy: returns None when tenant_id has no tenant-level config
        (no fallback to global .env credentials).
        """
        if not self.tenant_id:
            if settings.DOVESOFT_API_KEY and settings.DOVESOFT_WABA_NUMBER:
                return {
                    "api_key": settings.DOVESOFT_API_KEY,
                    "waba_number": self._normalize_digits(settings.DOVESOFT_WABA_NUMBER),
                    "template_name": None,
                    "template_language": "en",
                    "auto_notify_on_resume_sync": False,
                }
            return None

        if self._tenant_dovesoft_loaded:
            return self._tenant_dovesoft_config

        self._tenant_dovesoft_loaded = True
        try:
            supabase = get_supabase()
            res = supabase.table("tenants").select("settings").eq("id", self.tenant_id).execute()
            t_settings = (res.data[0].get("settings") or {}) if res.data else {}
        except Exception as e:
            print(f"[WhatsApp] Failed to load tenant settings for {self.tenant_id}: {type(e).__name__}")
            self._tenant_dovesoft_config = None
            return None

        api_key = decrypt_secret(t_settings.get("dovesoft_api_key"))
        waba_number = self._normalize_digits(
            t_settings.get("dovesoft_waba_number") or t_settings.get("whatsapp_waba_number")
        )
        template_name = decrypt_secret(t_settings.get("dovesoft_screening_template_name"))
        template_language = (
            str(t_settings.get("dovesoft_screening_template_language") or "en").strip() or "en"
        )
        auto_notify = bool(t_settings.get("auto_notify_on_resume_sync", False))

        if not api_key or not waba_number:
            self._tenant_dovesoft_config = None
            return None

        self.dovesoft_key = api_key
        self.dovesoft_waba = waba_number
        self._tenant_dovesoft_config = {
            "api_key": api_key,
            "waba_number": waba_number,
            "template_name": template_name,
            "template_language": template_language,
            "auto_notify_on_resume_sync": auto_notify,
        }
        return self._tenant_dovesoft_config

    def _normalize_digits(self, value: Optional[str]) -> str:
        return re.sub(r"\D", "", str(value or ""))

    def _extract_event_routing_keys(self, event_data: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
        """Extract (phone_number_id, waba_number) from Meta or Dovesoft webhook payloads."""
        phone_number_id: Optional[str] = None
        waba_number: Optional[str] = None

        for entry in event_data.get("entry") or []:
            for change in entry.get("changes") or []:
                metadata = (change.get("value") or {}).get("metadata") or {}
                if not phone_number_id and metadata.get("phone_number_id"):
                    phone_number_id = str(metadata["phone_number_id"]).strip()
                if not waba_number and metadata.get("display_phone_number"):
                    waba_number = self._normalize_digits(metadata["display_phone_number"])

        if not phone_number_id:
            raw_pid = event_data.get("phone_number_id") or event_data.get("phoneNumberId")
            if raw_pid:
                phone_number_id = str(raw_pid).strip()

        if not waba_number:
            raw_waba = (
                event_data.get("wabaNumber")
                or event_data.get("waba_number")
                or event_data.get("businessNumber")
                or event_data.get("to")
            )
            if raw_waba:
                waba_number = self._normalize_digits(raw_waba)

        return phone_number_id, waba_number

    def _resolve_tenant_for_event(self, event_data: Dict[str, Any]) -> Optional[str]:
        """
        Map incoming WhatsApp WABA number or phone_number_id to its tenant_id.
        Never falls back to DEFAULT_TENANT_ID for unmatched numbers.
        """
        if self.tenant_id:
            return self.tenant_id

        phone_number_id, waba_number = self._extract_event_routing_keys(event_data)

        # 1. Check optional env mapping WHATSAPP_TENANT_MAP
        raw_map = (getattr(settings, "WHATSAPP_TENANT_MAP", "") or "").strip()
        if raw_map:
            try:
                env_map = json.loads(raw_map)
                if isinstance(env_map, dict):
                    if phone_number_id and phone_number_id in env_map:
                        return str(env_map[phone_number_id])
                    if waba_number and waba_number in env_map:
                        return str(env_map[waba_number])
            except Exception:
                pass

        # 2. Check active tenants' settings in Postgres
        if phone_number_id or waba_number:
            try:
                supabase = get_supabase()
                res = (
                    supabase.table("tenants")
                    .select("id, settings")
                    .eq("status", "active")
                    .execute()
                )
                for row in res.data or []:
                    t_id = row.get("id")
                    t_settings = row.get("settings") or {}
                    cfg_pid = str(t_settings.get("whatsapp_phone_number_id") or "").strip()
                    cfg_waba = self._normalize_digits(
                        t_settings.get("whatsapp_waba_number")
                        or t_settings.get("dovesoft_waba_number")
                    )
                    if phone_number_id and cfg_pid and phone_number_id == cfg_pid:
                        return t_id
                    if waba_number and cfg_waba and waba_number == cfg_waba:
                        return t_id
            except Exception as e:
                log_event(logger, logging.WARNING, "wa_tenant_routing_lookup_failed", error=type(e).__name__)

        return None

    def _is_duplicate_and_mark(self, msg_id: str, tenant_id: str) -> bool:
        """Atomically record msg_id in Postgres; returns True if already processed."""
        now = time.time()
        try:
            supabase = get_supabase()
            supabase.table("whatsapp_processed_messages").insert({
                "message_id": msg_id,
                "tenant_id": tenant_id,
            }).execute()
            return False
        except Exception as e:
            err_lower = str(e).lower()
            if "duplicate" in err_lower or "unique" in err_lower or "23505" in err_lower:
                return True

        # Fallback if Postgres deduplication table is not yet applied
        stale_keys = [k for k, t in _PROCESSED_MESSAGES.items() if now - t > 86400]
        for k in stale_keys:
            _PROCESSED_MESSAGES.pop(k, None)
        if msg_id in _PROCESSED_MESSAGES:
            return True
        _PROCESSED_MESSAGES[msg_id] = now
        return False

    def send_text_message(self, to_phone: str, message: str) -> Dict[str, Any]:
        """Send a WhatsApp text message to a sender (Meta Cloud API or Dovesoft)."""
        clean_phone = self._normalize_recipient_phone(to_phone)
        if self.tenant_id:
            self.get_tenant_dovesoft_config()

        # 1. If Dovesoft is configured, send via Dovesoft REST API
        if self.dovesoft_key and self.dovesoft_waba:
            headers = {
                "key": self.dovesoft_key,
                "wabaNumber": self.dovesoft_waba,
                "Content-Type": "application/json"
            }
            payload = {
                "to": clean_phone,
                "type": "text",
                "text": {"body": message}
            }
            try:
                print("[WhatsApp] Sending reply via Dovesoft...")
                resp = requests.post(settings.DOVESOFT_SEND_URL, headers=headers, json=payload, timeout=10)
                print(f"[WhatsApp] Dovesoft send response: HTTP {resp.status_code}")
                try:
                    return resp.json()
                except Exception:
                    return {"status": resp.status_code, "text": resp.text}
            except Exception as e:
                print(f"[Dovesoft] Error sending reply: {type(e).__name__}")
                return {"error": str(e)}

        # 2. Otherwise send via Meta Cloud API
        if not self.api_token or not self.phone_number_id:
            print("[WhatsApp] Neither Dovesoft nor Meta API credentials configured. Skipping reply.")
            return {"status": "skipped_no_config"}

        url = f"{GRAPH_API_URL}/{self.phone_number_id}/messages"
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json"
        }
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": clean_phone,
            "type": "text",
            "text": {"body": message}
        }
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=10)
            return resp.json()
        except Exception as e:
            print(f"[WhatsApp] Error sending message: {type(e).__name__}")
            return {"error": str(e)}

    def send_template_message(
        self,
        to_phone: str,
        template_name: str,
        body_params: List[str],
        language_code: str = "en",
    ) -> Dict[str, Any]:
        """
        Send a pre-approved WhatsApp template message via per-tenant Dovesoft credentials.
        Skips sending when the tenant has no Dovesoft credentials configured.
        """
        clean_phone = self._normalize_recipient_phone(to_phone)
        if len(clean_phone) < 10:
            return {"status": "skipped_invalid_phone"}

        cfg = self.get_tenant_dovesoft_config()
        if not cfg or not cfg.get("api_key") or not cfg.get("waba_number"):
            return {"status": "skipped_no_tenant_config"}

        tpl_name = (template_name or "").strip()
        if not tpl_name:
            return {"status": "skipped_no_template"}

        headers = {
            "key": cfg["api_key"],
            "wabaNumber": cfg["waba_number"],
            "Content-Type": "application/json",
        }
        payload = {
            "to": clean_phone,
            "type": "template",
            "template": {
                "name": tpl_name,
                "language": {"code": (language_code or "en").strip() or "en"},
                "components": [
                    {
                        "type": "body",
                        "parameters": [
                            {"type": "text", "text": str(p or "").strip() or "-"}
                            for p in body_params
                        ],
                    }
                ],
            },
        }
        try:
            resp = requests.post(settings.DOVESOFT_SEND_URL, headers=headers, json=payload, timeout=15)
            try:
                body = resp.json()
            except Exception:
                body = {"text": resp.text}
            if 200 <= resp.status_code < 300:
                return {"status": "sent", "http_status": resp.status_code, "response": body}
            return {"status": "failed", "http_status": resp.status_code, "response": body}
        except Exception as e:
            return {"status": "failed", "error": f"{type(e).__name__}: {e}"}

    def download_dovesoft_media(self, media_id: str) -> Tuple[Optional[bytes], Optional[str]]:
        """
        Download media file from Dovesoft WhatsApp REST API.
        Endpoint: https://api.dovesoft.io//REST/directApi/downloadAttachmentFile
        Headers: key, wabaNumber
        Params: mediaId
        Decodes base64 string or byte array with retry on 429/5xx.
        """
        if not self.dovesoft_key or not self.dovesoft_waba:
            return None, "Dovesoft API Key or WABA Number not configured"

        url = settings.DOVESOFT_DOWNLOAD_URL
        headers = {
            "key": self.dovesoft_key,
            "wabaNumber": self.dovesoft_waba,
        }
        params = {"mediaId": media_id}
        print("[Dovesoft] Requesting media download...")

        for attempt in range(1, 4):
            try:
                resp = requests.post(url, headers=headers, params=params, timeout=30)
                if resp.status_code in (429, 500, 502, 503, 504):
                    time.sleep(attempt * 2)
                    continue

                if resp.status_code != 200:
                    return None, f"Dovesoft download failed HTTP {resp.status_code}: {resp.text}"

                data = resp.json()
                if isinstance(data, dict):
                    print(f"[Dovesoft] Download response received keys: {list(data.keys())}")
                    raw_file = (
                        data.get("file")
                        or data.get("data")
                        or data.get("fileContent")
                        or data.get("base64")
                        or data.get("attachment")
                        or data.get("content")
                    )
                else:
                    raw_file = data

                if isinstance(raw_file, str):
                    try:
                        file_bytes = base64.b64decode(raw_file)
                    except Exception:
                        file_bytes = raw_file.encode("latin-1")
                elif isinstance(raw_file, (list, tuple)):
                    # Handle signed byte array from Java backend (-128 to 127) -> convert to 0..255
                    file_bytes = bytes([b & 0xFF for b in raw_file])
                elif isinstance(raw_file, bytes):
                    file_bytes = raw_file
                else:
                    return None, f"Unexpected Dovesoft 'file' payload format: {type(raw_file)}"

                # Determine MIME type from magic bytes
                mime_type = "application/pdf"
                if file_bytes.startswith(b"%PDF"):
                    mime_type = "application/pdf"
                elif file_bytes.startswith(b"PK\x03\x04"):
                    mime_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                elif file_bytes.startswith(b"\xd0\xcf\x11\xe0"):
                    mime_type = "application/msword"

                print(f"✅ [Dovesoft] Successfully decoded file: {len(file_bytes)} bytes (MIME: {mime_type})")
                return file_bytes, mime_type
            except Exception as e:
                if attempt == 3:
                    return None, str(e)
                time.sleep(attempt * 2)

        return None, "Dovesoft download retries exhausted"

    def download_media_bytes(self, media_id: Optional[str], direct_url: Optional[str] = None) -> Tuple[Optional[bytes], Optional[str]]:
        """
        Download media bytes using the resolved tenant's credentials:
        - Direct URLs are validated (HTTPS, allowlisted host, public IP, redirect checks) and streamed with size cap.
        - Otherwise uses tenant Dovesoft credentials, else Meta Cloud API.
        """
        if self.tenant_id:
            self.get_tenant_dovesoft_config()

        target_url = (
            direct_url
            if (direct_url and isinstance(direct_url, str) and direct_url.lower().startswith(("http://", "https://")))
            else (
                media_id
                if (media_id and isinstance(media_id, str) and media_id.lower().startswith(("http://", "https://")))
                else None
            )
        )
        if target_url:
            dl_headers = None
            if (
                self.dovesoft_key
                and self.dovesoft_waba
                and "dovesoft.io" in target_url.lower()
            ):
                dl_headers = {
                    "key": self.dovesoft_key,
                    "wabaNumber": self.dovesoft_waba,
                }
            try:
                raw_bytes = safe_stream_download(target_url, headers=dl_headers)
                return raw_bytes, None
            except MediaSizeLimitError:
                raise
            except MediaSecurityError as exc:
                # If direct URL returned HTTP 401/403 but Dovesoft mediaId is present, fall back to Dovesoft API
                can_fallback_dovesoft = (
                    "Media download failed with HTTP" in str(exc)
                    and media_id
                    and not str(media_id).lower().startswith(("http://", "https://"))
                    and self.dovesoft_key
                    and self.dovesoft_waba
                )
                if not can_fallback_dovesoft:
                    raise

        if self.dovesoft_key and self.dovesoft_waba:
            if not media_id:
                return None, "Missing media ID"
            return self.download_dovesoft_media(media_id)

        if not self.api_token:
            return None, "WhatsApp API Token not configured"

        headers = {"Authorization": f"Bearer {self.api_token}"}
        try:
            media_info_url = f"{GRAPH_API_URL}/{media_id}"
            res = requests.get(media_info_url, headers=headers, timeout=10)
            if res.status_code != 200:
                return None, f"Failed to get media info: HTTP {res.status_code}"

            meta_json = res.json()
            download_url = meta_json.get("url")
            mime_type = meta_json.get("mime_type", "application/pdf")
            if not download_url:
                return None, "No download URL returned by Meta"

            raw_bytes = safe_stream_download(download_url, headers=headers)
            return raw_bytes, mime_type
        except (MediaSizeLimitError, MediaSecurityError):
            raise
        except Exception as e:
            return None, type(e).__name__

    def extract_normalized_messages(
        self,
        event_data: Dict[str, Any],
        raw_body: bytes = b"",
    ) -> List[Dict[str, Any]]:
        """Normalize Meta and Dovesoft webhook payloads into a uniform message list."""
        entries = event_data.get("entry") or []

        if not entries and "messages" in event_data:
            entries = [{"changes": [{"value": event_data}]}]

        if not entries and isinstance(event_data.get("data"), dict):
            nested_data = event_data["data"]
            if "messages" in nested_data:
                entries = [{"changes": [{"value": nested_data}]}]
            elif "entry" in nested_data:
                entries = nested_data["entry"]
            else:
                event_data = {**event_data, **nested_data}

        if not entries and any(k in event_data for k in ("mediaId", "from", "mobileNo", "media_id", "phone", "sender")):
            sender = (
                event_data.get("from")
                or event_data.get("mobileNo")
                or event_data.get("sender")
                or event_data.get("phone")
                or ""
            )
            media_id = (
                event_data.get("mediaId")
                or event_data.get("media_id")
                or (event_data.get("document") or {}).get("id")
            )
            doc_url = (
                event_data.get("url")
                or event_data.get("link")
                or event_data.get("attachmentUrl")
                or event_data.get("fileUrl")
                or (event_data.get("document") or {}).get("url")
            )
            filename = (
                event_data.get("filename")
                or event_data.get("fileName")
                or (event_data.get("document") or {}).get("filename")
                or "resume.pdf"
            )
            raw_text = event_data.get("text")
            if isinstance(raw_text, dict):
                text_body = str(raw_text.get("body") or "")
            else:
                text_body = str(raw_text or "")

            msg_type = (
                event_data.get("type")
                or ("document" if (media_id or doc_url or event_data.get("caption")) else "text")
            )
            provider_msg_id = (
                event_data.get("id")
                or event_data.get("messageId")
                or event_data.get("msgId")
            )
            if not provider_msg_id:
                digest_src = raw_body or json.dumps(event_data, sort_keys=True, default=str).encode("utf-8")
                provider_msg_id = f"dovesoft_{hashlib.sha256(digest_src).hexdigest()[:24]}"

            normalized_msg = {
                "id": str(provider_msg_id),
                "from": str(sender),
                "type": msg_type,
                "document": {
                    "id": media_id,
                    "url": doc_url,
                    "filename": filename,
                } if (media_id or doc_url or msg_type == "document") else {},
                "text": {"body": text_body} if msg_type == "text" else {},
            }
            entries = [{"changes": [{"value": {"messages": [normalized_msg]}}]}]

        normalized: List[Dict[str, Any]] = []
        for entry in entries:
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for msg in value.get("messages", []):
                    msg_type = msg.get("type") or "other"
                    event_type = msg_type if msg_type in ("document", "text") else "other"
                    doc = msg.get("document") or {}
                    text_obj = msg.get("text") or {}
                    msg_id = msg.get("id")
                    if not msg_id:
                        digest_src = raw_body or json.dumps(msg, sort_keys=True, default=str).encode("utf-8")
                        msg_id = f"msg_{hashlib.sha256(digest_src).hexdigest()[:24]}"

                    normalized.append({
                        "message_id": str(msg_id),
                        "sender_wa_id": str(msg.get("from") or ""),
                        "event_type": event_type,
                        "payload": {
                            "media_id": doc.get("id"),
                            "direct_url": doc.get("url") or doc.get("link") or doc.get("attachmentUrl") or doc.get("fileUrl"),
                            "filename": doc.get("filename"),
                            "text_body": text_obj.get("body") if isinstance(text_obj, dict) else str(text_obj or ""),
                        },
                    })
        return normalized

    def enqueue_inbound_jobs(
        self,
        event_data: Dict[str, Any],
        raw_body: bytes = b"",
    ) -> Dict[str, Any]:
        """
        Resolve tenant strictly (no DEFAULT_TENANT_ID fallback) and persist
        incoming messages to whatsapp_inbound_jobs BEFORE returning 200.
        """
        resolved_tenant_id = self._resolve_tenant_for_event(event_data)
        if not resolved_tenant_id:
            log_event(logger, logging.WARNING, "wa_unmatched_tenant_rejected")
            return {"status": "unmatched_tenant", "job_ids": [], "duplicates": 0}

        self.tenant_id = resolved_tenant_id
        messages = self.extract_normalized_messages(event_data, raw_body=raw_body)
        if not messages:
            return {"status": "no_messages", "tenant_id": resolved_tenant_id, "job_ids": [], "duplicates": 0}

        supabase = get_supabase()
        job_ids: List[str] = []
        duplicates = 0

        for item in messages:
            if not item["sender_wa_id"]:
                continue
            try:
                ins = supabase.table("whatsapp_inbound_jobs").insert({
                    "tenant_id": resolved_tenant_id,
                    "message_id": item["message_id"],
                    "sender_wa_id": item["sender_wa_id"],
                    "event_type": item["event_type"],
                    "payload": item["payload"],
                    "status": "pending",
                }).execute()
                if ins.data and ins.data[0].get("id"):
                    job_ids.append(ins.data[0]["id"])
            except Exception as exc:
                err_lower = str(exc).lower()
                if "duplicate" in err_lower or "unique" in err_lower or "23505" in err_lower:
                    duplicates += 1
                    continue
                raise

        return {
            "status": "enqueued",
            "tenant_id": resolved_tenant_id,
            "job_ids": job_ids,
            "duplicates": duplicates,
        }

    def process_inbound_job(self, job_id: str) -> Dict[str, Any]:
        """Process a persisted whatsapp_inbound_jobs row with retry/backoff."""
        supabase = get_supabase()
        job_res = supabase.table("whatsapp_inbound_jobs").select("*").eq("id", job_id).limit(1).execute()
        if not job_res.data:
            return {"status": "job_not_found"}

        job = job_res.data[0]
        if job.get("status") == "completed":
            return {"status": "already_completed"}

        attempts = int(job.get("attempts") or 0) + 1
        max_attempts = int(job.get("max_attempts") or 5)
        now = datetime.now(timezone.utc)

        supabase.table("whatsapp_inbound_jobs").update({
            "status": "processing",
            "attempts": attempts,
            "locked_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }).eq("id", job_id).execute()

        # Bind tenant context & load tenant credentials from DB
        self.tenant_id = job["tenant_id"]
        self.get_tenant_dovesoft_config()

        workflow = WhatsAppResumeWorkflow(supabase=supabase, gdrive=self.gdrive)
        payload = job.get("payload") or {}
        event_type = job.get("event_type")

        try:
            if event_type == "document":
                result = workflow.handle_document_job(
                    tenant_id=job["tenant_id"],
                    sender_wa_id=job["sender_wa_id"],
                    message_id=job["message_id"],
                    media_id=payload.get("media_id"),
                    direct_url=payload.get("direct_url"),
                    orig_filename=payload.get("filename"),
                    wa_service=self,
                )
            elif event_type == "text":
                result = workflow.handle_text_job(
                    tenant_id=job["tenant_id"],
                    sender_wa_id=job["sender_wa_id"],
                    text_body=payload.get("text_body") or "",
                    wa_service=self,
                )
            else:
                result = {"status": "ignored_event_type"}

            supabase.table("whatsapp_inbound_jobs").update({
                "status": "completed",
                "last_error": None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", job_id).execute()
            return result
        except Exception as exc:
            err_name = type(exc).__name__
            http_status = getattr(getattr(exc, "resp", None), "status", None)
            err_reason = getattr(exc, "reason", None)
            err_detail = f"{err_name}({http_status}:{err_reason})" if http_status else err_name
            next_status = "dead_letter" if attempts >= max_attempts else "failed"
            backoff_seconds = min(300, 15 * (2 ** (attempts - 1)))
            next_retry = (datetime.now(timezone.utc) + timedelta(seconds=backoff_seconds)).isoformat()
            supabase.table("whatsapp_inbound_jobs").update({
                "status": next_status,
                "last_error": err_detail[:200],
                "next_retry_at": next_retry,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }).eq("id", job_id).execute()
            log_event(
                logger,
                logging.ERROR,
                "wa_inbound_job_failed",
                job_id=job_id,
                tenant_id=job["tenant_id"],
                attempt=attempts,
                error=err_detail,
            )
            return {"status": next_status, "error": err_detail}

    def process_incoming_event(self, event_data: Dict[str, Any], raw_body: bytes = b"") -> Dict[str, Any]:
        """Enqueue and immediately process incoming WhatsApp webhook event."""
        enq = self.enqueue_inbound_jobs(event_data, raw_body=raw_body)
        results = [self.process_inbound_job(jid) for jid in enq.get("job_ids", [])]
        return {
            "status": enq.get("status"),
            "processed": len(results),
            "duplicates": enq.get("duplicates", 0),
            "results": results,
        }
