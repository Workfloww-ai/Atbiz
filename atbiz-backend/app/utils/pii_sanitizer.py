import json
import re
from typing import Any, Dict, List, Optional, Tuple


class SanitizationError(Exception):
    """Raised when webhook payload sanitization or post-sanitization verification fails."""


_PROHIBITED_EXACT_KEYS = frozenset({
    "user_identifier",
    "useridentifier",
    "phone",
    "phone_number",
    "phonenumber",
    "mobile",
    "mobile_number",
    "mobilenumber",
    "contact_number",
    "contactnumber",
    "telephone",
    "telephone_number",
    "telephonenumber",
    "user_phone",
    "user_phone_number",
    "candidate_phone",
    "candidate_phone_number",
    "agent_phone",
    "agent_phone_number",
    "caller_phone",
    "callee_phone",
    "from_number",
    "to_number",
    "phone_no",
    "mobile_no",
    "contact_no",
})

_PROHIBITED_SUFFIXES: Tuple[str, ...] = (
    "_phone",
    "_phone_number",
    "_phone_no",
    "_mobile",
    "_mobile_number",
    "_mobile_no",
    "_contact_number",
    "_contact_no",
    "_telephone",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Contextual phone patterns that avoid UUIDs, ISO timestamps, dates, decimals, and interaction IDs.
_INTL_PLUS_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])\+(?:\d[\d\s().-]{7,18}\d)(?![A-Za-z0-9_/-]|\.\d)"
)
_INDIAN_MOBILE_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:(?:0|91)[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?![A-Za-z0-9_/-]|\.\d)"
)
_FORMATTED_PHONE_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?:\(\d{3,5}\)\s*\d{3,5}[\s-]?\d{4}|\d{3,5}[\s-]\d{3,5}[\s-]\d{4})(?![A-Za-z0-9_/-]|\.\d)"
)
_ISO_DATE_OR_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# Token-preserving pattern for full ISO-8601 timestamps and UUIDs embedded in prose/logs
_PROTECTED_TOKEN_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}(?:[T\s]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?\b"
    r"|\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def normalize_key(key: str) -> str:
    """Normalizes a dictionary key (including camelCase) to lowercase snake_case."""
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key.strip())
    return re.sub(r"[^a-z0-9]+", "_", snake.lower()).strip("_")


def is_prohibited_key(key: Any) -> bool:
    """Returns True if key represents a prohibited phone field or external Sarvam user_identifier."""
    if not isinstance(key, str):
        return False
    norm = normalize_key(key)
    if norm in _PROHIBITED_EXACT_KEYS:
        return True
    return any(norm.endswith(suffix) for suffix in _PROHIBITED_SUFFIXES)


def _replace_if_valid_phone(match: re.Match, replacement: str = "[REDACTED]") -> str:
    candidate = match.group(0)
    if _ISO_DATE_OR_TS_RE.match(candidate) or _UUID_RE.match(candidate):
        return candidate
    digits = re.sub(r"\D", "", candidate)
    if 10 <= len(digits) <= 15:
        return replacement
    return candidate


def _sanitize_phone_numbers(text: str, replacement: str = "[REDACTED]") -> str:
    """Redacts phone numbers while protecting embedded ISO dates, ISO timestamps, and UUIDs."""
    protected: List[str] = []

    def _stash(m: re.Match) -> str:
        idx = len(protected)
        protected.append(m.group(0))
        return f"__PII_PROTECTED_{idx}__"

    masked = _PROTECTED_TOKEN_RE.sub(_stash, text)
    masked = _INTL_PLUS_PHONE_RE.sub(lambda m: _replace_if_valid_phone(m, replacement), masked)
    masked = _INDIAN_MOBILE_RE.sub(lambda m: _replace_if_valid_phone(m, replacement), masked)
    masked = _FORMATTED_PHONE_RE.sub(lambda m: _replace_if_valid_phone(m, replacement), masked)

    for idx, original in enumerate(protected):
        masked = masked.replace(f"__PII_PROTECTED_{idx}__", original)
    return masked


def sanitize_text(text: Optional[str]) -> Optional[str]:
    """
    Redacts embedded phone numbers (Indian, international, spaced, hyphenated, parenthesized)
    in English, Hindi, and Hinglish text while preserving scores, dates, timestamps, UUIDs, and IDs.
    """
    if text is None:
        return None
    if not isinstance(text, str):
        return str(text)
    if not text:
        return text

    return _sanitize_phone_numbers(text, replacement="[REDACTED]")


def redact_pii_text(text: Optional[str]) -> str:
    """
    Redacts emails and phone numbers from error messages, logs, and diagnostics
    while preserving ISO-8601 dates/timestamps, timezone offsets, and UUIDs.
    """
    if not text:
        return ""
    cleaned = _EMAIL_RE.sub("[REDACTED_EMAIL]", str(text))
    cleaned = _sanitize_phone_numbers(cleaned, replacement="[REDACTED_PHONE]")
    return cleaned


def sanitize_value(value: Any) -> Any:
    """Recursively sanitizes dicts, lists, JSON-encoded strings, and free text while preserving nulls/types."""
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, dict):
        sanitized_dict: Dict[str, Any] = {}
        for k, v in value.items():
            if is_prohibited_key(k):
                continue
            sanitized_dict[k] = sanitize_value(v)
        return sanitized_dict

    if isinstance(value, list):
        return [sanitize_value(item) for item in value]

    if isinstance(value, str):
        stripped = value.strip()
        if (stripped.startswith("{") and stripped.endswith("}")) or (
            stripped.startswith("[") and stripped.endswith("]")
        ):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, (dict, list)):
                    return json.dumps(sanitize_value(parsed), ensure_ascii=False)
            except Exception:
                pass
        return sanitize_text(value)

    return value


def sanitize_sarvam_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Produces a sanitized deep copy of a Sarvam webhook payload.
    Retains all operational/screening fields and null values while removing prohibited keys
    and redacting embedded phone numbers. Raises SanitizationError on failure.
    """
    if not isinstance(payload, dict):
        raise SanitizationError("Webhook payload must be a JSON object")
    try:
        sanitized = sanitize_value(payload)
        assert_no_prohibited_pii(sanitized)
        return sanitized
    except SanitizationError:
        raise
    except Exception as exc:
        raise SanitizationError(f"Failed to sanitize webhook payload: {type(exc).__name__}") from exc


def assert_no_prohibited_pii(obj: Any) -> None:
    """Verifies that no prohibited keys remain anywhere in a sanitized structure."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if is_prohibited_key(k):
                raise SanitizationError(f"Prohibited key '{k}' remained after sanitization")
            assert_no_prohibited_pii(v)
    elif isinstance(obj, list):
        for item in obj:
            assert_no_prohibited_pii(item)
