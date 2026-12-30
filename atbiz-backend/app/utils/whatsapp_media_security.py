import io
import ipaddress
import os
import re
import socket
import zipfile
from typing import Dict, Iterable, Optional, Set, Tuple
from urllib.parse import urljoin, urlparse
import requests
from app.config import settings


class MediaSecurityError(ValueError):
    """Raised when a media URL or downloaded payload fails security validation."""


class MediaSizeLimitError(MediaSecurityError):
    """Raised when a media file exceeds the maximum allowed byte size."""


class InvalidResumeFileError(MediaSecurityError):
    """Raised when a file is not a valid PDF, DOC, or DOCX based on content."""


def get_allowed_media_hosts() -> Set[str]:
    raw = getattr(settings, "WHATSAPP_ALLOWED_MEDIA_HOSTS", "") or ""
    return {h.strip().lower() for h in raw.split(",") if h.strip()}


def _is_host_allowed(hostname: str, allowed_hosts: Set[str]) -> bool:
    host = hostname.strip().lower().rstrip(".")
    if not host or not allowed_hosts:
        return False
    for allowed in allowed_hosts:
        if host == allowed or host.endswith(f".{allowed}"):
            return True
    return False


def _assert_public_ip(ip_str: str) -> None:
    ip_obj = ipaddress.ip_address(ip_str)
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        raise MediaSecurityError("Media URL resolves to a disallowed IP range.")


def validate_media_url(url: str, allowed_hosts: Optional[Set[str]] = None) -> str:
    """
    Validate that a media URL uses HTTPS, targets an allowlisted provider host,
    and does not resolve to private, loopback, link-local, or reserved IPs.
    """
    if not url or not isinstance(url, str):
        raise MediaSecurityError("Empty media URL.")

    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        raise MediaSecurityError("Only HTTPS media URLs are allowed.")
    if not parsed.hostname:
        raise MediaSecurityError("Media URL is missing a hostname.")
    if parsed.username or parsed.password:
        raise MediaSecurityError("Media URL must not contain embedded credentials.")

    hosts = allowed_hosts if allowed_hosts is not None else get_allowed_media_hosts()
    if not _is_host_allowed(parsed.hostname, hosts):
        raise MediaSecurityError("Media URL host is not in the provider allowlist.")

    # Reject literal private IPs or hostnames that resolve to private/internal IPs
    try:
        ipaddress.ip_address(parsed.hostname)
        _assert_public_ip(parsed.hostname)
    except ValueError:
        port = parsed.port or 443
        try:
            addr_info = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise MediaSecurityError("Failed to resolve media URL host.") from exc

        if not addr_info:
            raise MediaSecurityError("Media URL host resolved to no addresses.")
        for entry in addr_info:
            sockaddr = entry[4]
            if sockaddr and sockaddr[0]:
                _assert_public_ip(sockaddr[0])

    return url.strip()


def safe_stream_download(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    allowed_hosts: Optional[Set[str]] = None,
    max_bytes: Optional[int] = None,
    max_redirects: int = 5,
    timeout: Tuple[int, int] = (10, 30),
) -> bytes:
    """
    Download a media URL safely:
    - Validates initial URL and every redirect hop (HTTPS, allowlisted host, public IP).
    - Streams response body and aborts if Content-Length or streamed bytes exceed max_bytes.
    """
    limit = max_bytes if max_bytes is not None else settings.WHATSAPP_MAX_MEDIA_BYTES
    current_url = validate_media_url(url, allowed_hosts=allowed_hosts)

    for _ in range(max_redirects + 1):
        resp = requests.get(
            current_url,
            headers=headers,
            stream=True,
            allow_redirects=False,
            timeout=timeout,
        )
        try:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                if not location:
                    raise MediaSecurityError("Redirect response missing Location header.")
                next_url = urljoin(current_url, location)
                current_url = validate_media_url(next_url, allowed_hosts=allowed_hosts)
                continue

            if resp.status_code != 200:
                raise MediaSecurityError(f"Media download failed with HTTP {resp.status_code}.")

            content_len = resp.headers.get("Content-Length")
            if content_len:
                parsed_len = None
                try:
                    parsed_len = int(content_len)
                except (TypeError, ValueError):
                    parsed_len = None
                if parsed_len is not None and parsed_len > limit:
                    raise MediaSizeLimitError("File exceeds maximum allowed size.")

            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > limit:
                    raise MediaSizeLimitError("File exceeds maximum allowed size.")
                chunks.append(chunk)

            return b"".join(chunks)
        finally:
            resp.close()

    raise MediaSecurityError("Too many redirects while downloading media.")


def validate_resume_file_content(file_bytes: bytes) -> Tuple[str, str]:
    """
    Verify actual file content (magic bytes + ZIP/DOCX structure).
    Accepts only PDF, DOC, and DOCX. Returns (canonical_ext, mime_type).
    """
    if not file_bytes:
        raise InvalidResumeFileError("Empty file.")

    # PDF: %PDF-
    if file_bytes.startswith(b"%PDF-"):
        return ".pdf", "application/pdf"

    # Legacy MS Word .doc: OLE2 Compound File Binary Format
    if file_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return ".doc", "application/msword"

    # Modern MS Word .docx: ZIP archive containing [Content_Types].xml and word/document.xml
    if file_bytes.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                names = set(zf.namelist())
                if "[Content_Types].xml" in names and "word/document.xml" in names:
                    return ".docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        except zipfile.BadZipFile as exc:
            raise InvalidResumeFileError("Corrupted or invalid DOCX archive.") from exc

    raise InvalidResumeFileError("Only valid PDF, DOC, or DOCX files are accepted.")


def sanitize_resume_filename(
    filename: Optional[str],
    canonical_ext: str,
    max_stem_len: int = 60,
) -> str:
    """
    Sanitize and shorten a resume filename, stripping path components and
    enforcing the verified canonical extension.
    """
    base = os.path.basename((filename or "").replace("\\", "/")).strip()
    stem, _ = os.path.splitext(base)
    clean_stem = re.sub(r"[^\w\-]+", "_", stem).strip("._-")
    if not clean_stem:
        clean_stem = "resume"
    clean_stem = clean_stem[:max_stem_len].rstrip("._-") or "resume"
    ext = canonical_ext if canonical_ext.startswith(".") else f".{canonical_ext}"
    return f"{clean_stem}{ext.lower()}"
