import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from app.utils.pii_sanitizer import redact_pii_text

_request_id_var: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("request_id", default=None)

_PROVIDER_NAME_RE = re.compile(r"sarvam", re.IGNORECASE)

_FORBIDDEN_LOG_KEYS = frozenset({
    "phone",
    "user_phone_number",
    "normalized_phone",
    "email",
    "triggered_by_email",
    "api_key",
    "access_token",
    "token",
    "secret",
    "signing_secret",
    "webhook_secret",
    "authorization",
    "raw_payload",
    "payload",
    "transcript",
    "candidate_name",
    "first_name",
    "last_name",
})


_PROVIDER_NAME_RE = re.compile(r"sarvam", re.IGNORECASE)
_SECRET_PATTERNS_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+(?:\.[A-Za-z0-9_\-]+)?|sk_[A-Za-z0-9_\-]+|([?&]token=)[^&\s]+)",
    re.IGNORECASE,
)


def _neutralize_log_text(text: str) -> str:
    redacted = redact_pii_text(text)
    redacted = _SECRET_PATTERNS_RE.sub(
        lambda m: f"{m.group(2)}[REDACTED_SECRET]" if m.group(2) else "[REDACTED_SECRET]",
        redacted,
    )
    return _PROVIDER_NAME_RE.sub("calling_service", redacted)


def set_request_id(request_id: Optional[str]) -> contextvars.Token:
    """Binds a correlation request_id to the current async context."""
    return _request_id_var.set(request_id)


def reset_request_id(token: contextvars.Token) -> None:
    """Restores the previous correlation request_id context."""
    _request_id_var.reset(token)


def get_request_id() -> Optional[str]:
    """Returns the correlation request_id for the current async context, if any."""
    return _request_id_var.get()


class CloudRunJsonFormatter(logging.Formatter):
    """
    Formats Python LogRecords as single-line structured JSON compatible with
    Google Cloud Logging (severity, message, timestamp, request_id, traceback).
    """

    def format(self, record: logging.LogRecord) -> str:
        raw_msg = record.getMessage()
        entry: Dict[str, Any] = {
            "severity": record.levelname,
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z"),
            "logger": record.name,
            "request_id": get_request_id(),
        }

        structured_fields = getattr(record, "structured_fields", None)
        if isinstance(structured_fields, dict):
            for k, v in structured_fields.items():
                if k.lower() in _FORBIDDEN_LOG_KEYS or v is None:
                    continue
                entry[k] = _neutralize_log_text(v) if isinstance(v, str) else v
            entry["message"] = _neutralize_log_text(
                str(structured_fields.get("message") or structured_fields.get("operation") or raw_msg)
            )
        else:
            parsed_msg: Optional[Dict[str, Any]] = None
            if raw_msg.startswith("{") and raw_msg.endswith("}"):
                try:
                    candidate = json.loads(raw_msg)
                    if isinstance(candidate, dict) and "operation" in candidate:
                        parsed_msg = candidate
                except Exception:
                    parsed_msg = None

            if parsed_msg is not None:
                for k, v in parsed_msg.items():
                    if k.lower() in _FORBIDDEN_LOG_KEYS or v is None:
                        continue
                    entry[k] = _neutralize_log_text(v) if isinstance(v, str) else v
                entry["message"] = _neutralize_log_text(
                    str(parsed_msg.get("message") or parsed_msg.get("operation") or raw_msg)
                )
            else:
                entry["message"] = _neutralize_log_text(raw_msg)

        if record.exc_info:
            entry["traceback"] = _neutralize_log_text(self.formatException(record.exc_info))

        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_cloud_run_logging(level: int = logging.INFO) -> None:
    """Configures root logger with a single stdout CloudRunJsonFormatter handler."""
    root = logging.getLogger()
    root.setLevel(level)
    for existing in list(root.handlers):
        if getattr(existing, "_is_cloud_run_json_handler", False):
            return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(CloudRunJsonFormatter())
    handler._is_cloud_run_json_handler = True  # type: ignore[attr-defined]
    root.handlers = [handler]


def log_event(
    logger: logging.Logger,
    level: int,
    operation: str,
    exc_info: Any = False,
    **fields: Any,
) -> None:
    """
    Emits a structured JSON log line with correlation fields while strictly
    excluding PII, credentials, provider names, and unredacted payloads.
    """
    event: Dict[str, Any] = {
        "operation": operation,
        "request_id": fields.pop("request_id", None) or get_request_id(),
    }
    for key, value in fields.items():
        if key.lower() in _FORBIDDEN_LOG_KEYS or value is None:
            continue
        if isinstance(value, str):
            event[key] = _neutralize_log_text(value)
        elif isinstance(value, (int, float, bool)):
            event[key] = value
        else:
            event[key] = _neutralize_log_text(str(value))

    logger.log(
        level,
        json.dumps(event, ensure_ascii=False, default=str),
        exc_info=exc_info,
        extra={"structured_fields": event},
    )
