"""Symmetric encryption and masking helpers for per-tenant integration secrets."""

import base64
import hashlib
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings

_ENC_PREFIX = "enc:v1:"


def _get_fernet() -> Fernet:
    """Derive a deterministic Fernet key from configured secret material."""
    raw_secret = (
        getattr(settings, "TENANT_SETTINGS_ENCRYPTION_KEY", "")
        or settings.SUPABASE_JWT_SECRET
        or settings.SUPABASE_KEY
        or "atbiz-fallback-dev-secret"
    ).strip()
    digest = hashlib.sha256(raw_secret.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: Optional[str]) -> Optional[str]:
    """Encrypt a secret string with Fernet, returning an 'enc:v1:' prefixed token."""
    cleaned = (plaintext or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith(_ENC_PREFIX):
        return cleaned
    token = _get_fernet().encrypt(cleaned.encode("utf-8")).decode("utf-8")
    return f"{_ENC_PREFIX}{token}"


def decrypt_secret(value: Optional[str]) -> Optional[str]:
    """Decrypt an 'enc:v1:' secret string; returns legacy plaintext values unchanged."""
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if not cleaned.startswith(_ENC_PREFIX):
        return cleaned
    token = cleaned[len(_ENC_PREFIX):]
    try:
        return _get_fernet().decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken:
        return None


def mask_secret(value: Optional[str], visible_tail: int = 4) -> Optional[str]:
    """Return a masked representation of a secret (decrypting first if encrypted)."""
    plain = decrypt_secret(value)
    if not plain:
        return None
    if len(plain) <= visible_tail:
        return "*" * len(plain)
    return ("*" * max(4, len(plain) - visible_tail)) + plain[-visible_tail:]
