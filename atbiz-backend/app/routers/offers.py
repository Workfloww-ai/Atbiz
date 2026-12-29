from datetime import date, datetime, timezone
import io
import re
import socket
import subprocess
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from pypdf import PdfReader

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user
from app.services.email_service import EmailService
from app.services.offer_pdf_service import (
    AVAILABLE_PLACEHOLDERS,
    DEFAULT_OFFER_TEMPLATE_CONTENT,
    DEFAULT_PDF_LAYOUT,
    build_offer_context,
    generate_offer_pdf_bytes,
    merge_pdf_layout,
    render_template_text,
)

router = APIRouter(prefix="/api/offers", tags=["Offer Management"])

LOCAL_FALLBACK_USER_ID = "00000000-0000-0000-0000-000000000001"
OFFER_STORAGE_BUCKET = "offer-letters"
VALID_OFFER_STATUSES = {
    "draft",
    "generated",
    "sent",
    "accepted",
    "rejected",
    "expired",
    "cancelled",
}


# ------------------------------------------------------------------------------
# Request Schemas
# ------------------------------------------------------------------------------
class OfferTemplateCreateRequest(BaseModel):
    template_name: str = Field(..., min_length=2, max_length=150)
    client_id: Optional[str] = None
    content: str = Field(..., min_length=10)
    variables_schema: Dict[str, Any] = Field(default_factory=dict)
    pdf_layout: Dict[str, Any] = Field(default_factory=dict)
    is_active: bool = True
    tenant_id: Optional[str] = None


class OfferTemplateUpdateRequest(BaseModel):
    template_name: Optional[str] = Field(None, min_length=2, max_length=150)
    client_id: Optional[str] = None
    clear_client: bool = False
    content: Optional[str] = Field(None, min_length=10)
    variables_schema: Optional[Dict[str, Any]] = None
    pdf_layout: Optional[Dict[str, Any]] = None
    is_active: Optional[bool] = None


class OfferTemplatePreviewRequest(BaseModel):
    content: str = Field(default=DEFAULT_OFFER_TEMPLATE_CONTENT)
    pdf_layout: Dict[str, Any] = Field(default_factory=dict)
    variables_schema: Dict[str, Any] = Field(default_factory=dict)
    client_id: Optional[str] = None
    template_id: Optional[str] = None
    tenant_id: Optional[str] = None


class OfferCreateRequest(BaseModel):
    candidate_id: str
    application_id: Optional[str] = None
    client_id: Optional[str] = None
    site_id: Optional[str] = None
    template_id: Optional[str] = None
    salutation: Optional[str] = Field(default="Mr./Ms.", max_length=20)
    designation: str = Field(..., min_length=2, max_length=150)
    candidate_address: Optional[str] = None
    candidate_location: Optional[str] = None
    site_address: Optional[str] = None
    attendance_site_id: Optional[str] = None
    position_id: Optional[str] = None
    address_snapshot: Optional[str] = None
    offer_date: Optional[str] = None
    gross_salary_monthly: float = Field(..., ge=0)
    ctc_annual: float = Field(..., ge=0)
    salary_breakup: Dict[str, Any] = Field(default_factory=dict)
    joining_date: str
    valid_until: str
    generate_pdf: bool = True
    tenant_id: Optional[str] = None


class OfferUpdateRequest(BaseModel):
    template_id: Optional[str] = None
    salutation: Optional[str] = Field(None, max_length=20)
    designation: Optional[str] = Field(None, min_length=2, max_length=150)
    candidate_address: Optional[str] = None
    candidate_location: Optional[str] = None
    site_address: Optional[str] = None
    attendance_site_id: Optional[str] = None
    position_id: Optional[str] = None
    address_snapshot: Optional[str] = None
    offer_date: Optional[str] = None
    gross_salary_monthly: Optional[float] = Field(None, ge=0)
    ctc_annual: Optional[float] = Field(None, ge=0)
    salary_breakup: Optional[Dict[str, Any]] = None
    joining_date: Optional[str] = None
    valid_until: Optional[str] = None
    custom_template_content: Optional[str] = None
    revision_reason: Optional[str] = None


class OfferStatusUpdateRequest(BaseModel):
    offer_status: str
    reason: Optional[str] = None


class SendOfferEmailRequest(BaseModel):
    recipient_email: Optional[str] = None
    subject: Optional[str] = None
    message: Optional[str] = None
    email_body: Optional[str] = None
    cc: Optional[List[str]] = None
    bcc: Optional[List[str]] = None


class VerifyOfferEmailRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)


class OfferEmailSettingsUpsertRequest(BaseModel):
    provider: str = Field(default="resend")
    from_email: str = Field(..., min_length=3, max_length=255)
    from_name: str = Field(default="AT BiZ HR", max_length=255)
    reply_to_email: Optional[str] = Field(default=None, max_length=255)
    google_auth_mode: str = Field(default="service_account")
    google_oauth_refresh_token: Optional[str] = None
    smtp_host: Optional[str] = Field(default=None, max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: Optional[str] = Field(default=None, max_length=255)
    smtp_password: Optional[str] = None
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    is_active: bool = True
    welcome_from_email: Optional[str] = Field(default=None, max_length=255)
    welcome_from_name: Optional[str] = Field(default=None, max_length=255)
    tenant_id: Optional[str] = None


class TestOfferEmailRequest(BaseModel):
    recipient_email: str = Field(..., min_length=3, max_length=255)
    tenant_id: Optional[str] = None


# ------------------------------------------------------------------------------
# Internal Helpers
# ------------------------------------------------------------------------------
def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str]) -> str:
    if user.is_developer and tenant_id:
        return tenant_id
    return user.tenant_id or tenant_id or settings.DEFAULT_TENANT_ID


def _require_offers_access(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("offers") or user.can_access_module("onboarding"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Offer Management permission required.",
    )


def _changed_by_id(user: AuthUser) -> Optional[str]:
    return None if user.id == LOCAL_FALLBACK_USER_ID else user.id


def _normalize_date(val: str, field_name: str) -> str:
    raw = (val or "").strip()
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name} format. Expected YYYY-MM-DD.",
        )


def _normalize_timestamptz(val: str, field_name: str) -> str:
    raw = (val or "").strip()
    try:
        if len(raw) == 10:
            dt = datetime.fromisoformat(f"{raw}T23:59:59+00:00")
        else:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {field_name} format. Expected ISO date/datetime.",
        )


def _is_offer_expired(offer: Dict[str, Any]) -> bool:
    if offer.get("offer_status") not in ("draft", "generated", "sent"):
        return False
    valid_until = offer.get("valid_until")
    if not valid_until:
        return False
    try:
        dt = datetime.fromisoformat(str(valid_until).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt < datetime.now(timezone.utc)
    except ValueError:
        return False


def _ensure_offer_bucket(supabase) -> None:
    try:
        buckets = supabase.storage.list_buckets()
        existing_names = {
            (b.name if hasattr(b, "name") else b.get("name"))
            for b in (buckets or [])
        }
        if OFFER_STORAGE_BUCKET not in existing_names:
            supabase.storage.create_bucket(
                OFFER_STORAGE_BUCKET,
                options={"public": False},
            )
    except Exception as e:
        err_msg = str(e).lower()
        if "already exists" not in err_msg and "duplicate" not in err_msg:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Storage bucket setup failed: {e}",
            )


def _extract_letterhead_path(template_row: Optional[Dict[str, Any]]) -> Optional[str]:
    if not template_row:
        return None
    direct = template_row.get("letterhead_storage_path")
    if direct:
        return direct
    layout = template_row.get("pdf_layout")
    if isinstance(layout, dict):
        return layout.get("letterhead_storage_path")
    return None


def _is_missing_column_error(err: Exception, column_name: str) -> bool:
    msg = str(err)
    return ("PGRST204" in msg or "schema cache" in msg.lower()) and column_name in msg


def _safe_pdf_filename(candidate_name: str, offer_id: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (candidate_name or "Candidate").strip()).strip("_") or "Candidate"
    return f"Offer_{slug}_{offer_id[:8]}.pdf"


def _fetch_offer_context_record(supabase, t_id: str, offer: Dict[str, Any]) -> Dict[str, Any]:
    """Resolves candidate, client, site, tenant, and template details for a single offer."""
    app_res = supabase.table("applications")\
        .select("id, candidate_id, client_id, site_id, stage, status")\
        .eq("tenant_id", t_id)\
        .eq("id", offer["application_id"])\
        .execute()
    app = (app_res.data or [None])[0]

    candidate = None
    if app and app.get("candidate_id"):
        c_res = supabase.table("candidates")\
            .select("id, first_name, last_name, email, phone, location")\
            .eq("tenant_id", t_id)\
            .eq("id", app["candidate_id"])\
            .execute()
        candidate = (c_res.data or [None])[0]

    client_res = supabase.table("clients").select("id, name, code").eq("id", offer["client_id"]).execute()
    client = (client_res.data or [None])[0]

    site_res = supabase.table("client_sites").select("id, site_name, state").eq("id", offer["site_id"]).execute()
    site = (site_res.data or [None])[0]

    tenant_res = supabase.table("tenants").select("id, name").eq("id", t_id).execute()
    tenant = (tenant_res.data or [None])[0]

    template = None
    if offer.get("template_id"):
        tpl_res = supabase.table("offer_templates")\
            .select("*")\
            .eq("tenant_id", t_id)\
            .eq("id", offer["template_id"])\
            .execute()
        template = (tpl_res.data or [None])[0]

    merged_layout = merge_pdf_layout(
        template.get("pdf_layout") if template else None,
        template.get("variables_schema") if template else None,
    )

    breakup = offer.get("salary_breakup") or {}
    cand_name = (
        f"{candidate.get('first_name', '')} {candidate.get('last_name') or ''}".strip()
        if candidate
        else "Candidate"
    )
    return {
        "id": offer["id"],
        "application_id": offer["application_id"],
        "candidate_id": candidate["id"] if candidate else None,
        "salutation": (breakup.get("_salutation") if isinstance(breakup, dict) else None) or "Mr./Ms.",
        "candidate_name": cand_name,
        "candidate_email": candidate.get("email") if candidate else None,
        "candidate_phone": candidate.get("phone") if candidate else None,
        "candidate_address": (
            offer.get("candidate_address")
            or (breakup.get("_candidate_address") if isinstance(breakup, dict) else None)
            or (candidate.get("location") if candidate else None)
            or ""
        ),
        "candidate_location": (
            (breakup.get("_candidate_location") if isinstance(breakup, dict) else None)
            or (candidate.get("location") if candidate else None)
            or ((site.get("site_name") or site.get("state")) if site else "")
            or ""
        ),
        "offer_date": (breakup.get("_offer_date") if isinstance(breakup, dict) else None) or offer.get("created_at"),
        "client_id": offer["client_id"],
        "client_name": client.get("name") if client else "Client",
        "site_id": offer["site_id"],
        "attendance_site_id": offer.get("attendance_site_id"),
        "address_snapshot": offer.get("address_snapshot"),
        "site_name": (
            (breakup.get("_site_address") if isinstance(breakup, dict) else None)
            or ((site.get("site_name") or site.get("state")) if site else "Site")
        ),
        "organization_name": tenant.get("name") if tenant else "AT BiZ Infra Pvt. Ltd.",
        "designation": offer["designation"],
        "gross_salary_monthly": offer["gross_salary_monthly"],
        "ctc_annual": offer["ctc_annual"],
        "salary_breakup": offer.get("salary_breakup") or {},
        "joining_date": offer["joining_date"],
        "valid_until": offer["valid_until"],
        "created_at": offer.get("created_at"),
        "template_content": (
            breakup.get("_custom_template_content")
            if isinstance(breakup, dict) and breakup.get("_custom_template_content")
            else (template.get("content") if template else DEFAULT_OFFER_TEMPLATE_CONTENT)
        ),
        "variables_schema": template.get("variables_schema") if template else {},
        "pdf_layout": merged_layout,
        "logo_storage_path": template.get("logo_storage_path") if template else None,
        "letterhead_storage_path": _extract_letterhead_path(template),
        "template_name": template.get("template_name") if template else "Standard Offer Template",
    }


def _record_offer_status_history(
    supabase,
    t_id: str,
    offer_id: str,
    from_status: Optional[str],
    to_status: str,
    reason: str,
    user: AuthUser,
) -> None:
    supabase.table("offer_status_history").insert({
        "tenant_id": t_id,
        "offer_id": offer_id,
        "from_status": from_status,
        "to_status": to_status,
        "reason": reason,
        "changed_by": _changed_by_id(user),
    }).execute()


def _sync_application_stage(
    supabase,
    t_id: str,
    application_id: str,
    new_stage: str,
    new_app_status: str,
    remarks: str,
    user: AuthUser,
) -> None:
    app_res = supabase.table("applications")\
        .select("id, stage, status")\
        .eq("tenant_id", t_id)\
        .eq("id", application_id)\
        .execute()
    if not app_res.data:
        return
    app_row = app_res.data[0]
    old_stage = app_row.get("stage")
    if old_stage == new_stage and app_row.get("status") == new_app_status:
        return
    now_iso = datetime.now(timezone.utc).isoformat()
    supabase.table("applications").update({
        "stage": new_stage,
        "status": new_app_status,
        "updated_at": now_iso,
    }).eq("id", application_id).execute()

    supabase.table("application_status_history").insert({
        "tenant_id": t_id,
        "application_id": application_id,
        "from_stage": old_stage,
        "to_stage": new_stage,
        "changed_by": _changed_by_id(user),
        "remarks": remarks,
        "created_at": now_iso,
    }).execute()


def _generate_and_store_offer_pdf(
    supabase,
    t_id: str,
    offer: Dict[str, Any],
    user: AuthUser,
) -> Dict[str, Any]:
    ctx = _fetch_offer_context_record(supabase, t_id, offer)
    logo_bytes: Optional[bytes] = None
    if ctx.get("logo_storage_path"):
        try:
            logo_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(ctx["logo_storage_path"])
        except Exception as logo_err:
            print(f"Warning: could not download template logo '{ctx['logo_storage_path']}': {logo_err}")

    letterhead_bytes: Optional[bytes] = None
    if ctx.get("letterhead_storage_path"):
        try:
            letterhead_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(ctx["letterhead_storage_path"])
        except Exception as lh_err:
            print(f"Warning: could not download template letterhead '{ctx['letterhead_storage_path']}': {lh_err}")

    pdf_bytes, md5_hex = generate_offer_pdf_bytes(
        ctx,
        template_content=ctx["template_content"],
        variables_schema=ctx["variables_schema"],
        pdf_layout=ctx["pdf_layout"],
        logo_bytes=logo_bytes,
        letterhead_bytes=letterhead_bytes,
    )
    filename = _safe_pdf_filename(ctx["candidate_name"], offer["id"])
    storage_path = f"{t_id}/{offer['id']}/{filename}"

    _ensure_offer_bucket(supabase)
    try:
        supabase.storage.from_(OFFER_STORAGE_BUCKET).upload(
            path=storage_path,
            file=pdf_bytes,
            file_options={"content-type": "application/pdf", "upsert": "true"},
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to upload generated PDF to storage: {e}",
        )

    doc_res = supabase.table("offer_documents").insert({
        "tenant_id": t_id,
        "offer_id": offer["id"],
        "file_type": "generated_pdf",
        "storage_path": storage_path,
        "hash_md5": md5_hex,
    }).execute()
    doc_row = (doc_res.data or [{}])[0]

    old_status = offer.get("offer_status")
    if old_status == "draft":
        now_iso = datetime.now(timezone.utc).isoformat()
        supabase.table("offers").update({
            "offer_status": "generated",
            "updated_at": now_iso,
        }).eq("id", offer["id"]).execute()
        offer["offer_status"] = "generated"
        _record_offer_status_history(
            supabase,
            t_id,
            offer["id"],
            "draft",
            "generated",
            f"Generated offer PDF ({filename})",
            user,
        )

    return {
        "document": doc_row,
        "filename": filename,
        "storage_path": storage_path,
        "pdf_bytes": pdf_bytes,
        "context": ctx,
    }


def _batch_profiles_map(supabase, user_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    unique_ids = list({uid for uid in user_ids if uid})
    if not unique_ids:
        return {}
    res = supabase.table("profiles").select("id, full_name, email").in_("id", unique_ids).execute()
    return {p["id"]: p for p in (res.data or [])}


def _fetch_active_offer_email_config(supabase, tenant_id: str) -> Optional[Dict[str, Any]]:
    """Fetches active DB-configured offer email settings for the tenant (if Migration 17 is applied)."""
    try:
        res = (
            supabase.table("offer_email_settings")
            .select("*")
            .eq("tenant_id", tenant_id)
            .eq("is_active", True)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None
    except Exception as exc:
        err_text = str(exc).lower()
        if "pgrst205" in err_text or (
            "offer_email_settings" in err_text
            and ("does not exist" in err_text or "not find the table" in err_text)
        ):
            return None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Failed to load offer email settings; please retry.",
        ) from exc


def _sanitize_email_settings(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not row:
        return None
    sanitized = {
        k: v
        for k, v in row.items()
        if k not in ("smtp_password", "google_oauth_refresh_token")
    }
    sanitized["has_smtp_password"] = bool(row.get("smtp_password"))
    sanitized["has_google_oauth_refresh_token"] = bool(row.get("google_oauth_refresh_token"))
    return sanitized


_EMAIL_SYNTAX_RE = re.compile(
    r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$"
)


def _verify_email_deliverability(raw_email: str) -> Dict[str, Any]:
    """
    Validates email syntax and checks whether the domain has mail servers (MX)
    or DNS resolution so typos / non-existent domains are caught before adding.
    """
    email = (raw_email or "").strip().lower()
    if not email or len(email) > 255 or ".." in email or not _EMAIL_SYNTAX_RE.match(email):
        return {
            "valid": False,
            "exists": False,
            "email": email,
            "domain": None,
            "reason": "Invalid email address format.",
        }

    local_part, domain = email.split("@", 1)
    tld = domain.rsplit(".", 1)[-1]
    if not local_part or len(tld) < 2:
        return {
            "valid": False,
            "exists": False,
            "email": email,
            "domain": domain,
            "reason": "Invalid email domain.",
        }

    # 1. Try MX record lookup via dig (short timeout so offline/sandboxed envs don't hang)
    try:
        proc = subprocess.run(
            ["dig", "+short", "+time=2", "+tries=1", "MX", domain],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        mx_lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        if mx_lines:
            # RFC 7505 null MX ("0 .") means domain explicitly does not accept email
            if all(line in ("0 .", "0") or line.endswith(" .") for line in mx_lines):
                return {
                    "valid": False,
                    "exists": False,
                    "email": email,
                    "domain": domain,
                    "reason": f"Domain '{domain}' does not accept email (null MX record).",
                }
            return {
                "valid": True,
                "exists": True,
                "email": email,
                "domain": domain,
                "reason": f"Verified mail server (MX) for '{domain}'.",
            }
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass

    # 2. Fallback to DNS A/AAAA resolution (RFC 5321 implicit MX)
    try:
        socket.getaddrinfo(domain, None)
        return {
            "valid": True,
            "exists": True,
            "email": email,
            "domain": domain,
            "reason": f"Domain '{domain}' resolved.",
        }
    except socket.gaierror as exc:
        # Distinguish definitive NXDOMAIN / non-existent host from offline DNS resolver errors
        err_no = getattr(exc, "errno", None)
        nonexistent_errnos = {
            getattr(socket, "EAI_NONAME", -2),
            getattr(socket, "EAI_NODATA", -5),
        }
        if err_no in nonexistent_errnos:
            # Check if general DNS is reachable at all before rejecting
            try:
                socket.getaddrinfo("gmail.com", None)
                return {
                    "valid": False,
                    "exists": False,
                    "email": email,
                    "domain": domain,
                    "reason": f"Domain '{domain}' does not exist or has no mail server.",
                }
            except socket.gaierror:
                pass
        return {
            "valid": True,
            "exists": None,
            "email": email,
            "domain": domain,
            "reason": f"Email format is valid (live DNS check unavailable for '{domain}').",
        }


_MAX_COPY_RECIPIENTS = 25


def _normalize_verified_email_list(
    emails: Optional[List[str]],
    field_label: str,
    domain_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    deadline: Optional[float] = None,
) -> List[str]:
    if not emails:
        return []
    seen = set()
    unique_raw: List[str] = []
    for raw in emails:
        addr = (raw or "").strip()
        if not addr:
            continue
        norm = addr.lower()
        if norm in seen:
            continue
        seen.add(norm)
        unique_raw.append(addr)

    if len(unique_raw) > _MAX_COPY_RECIPIENTS:
        raise HTTPException(
            status_code=400,
            detail=f"Too many {field_label} recipients (maximum {_MAX_COPY_RECIPIENTS}).",
        )

    cleaned: List[str] = []
    cache = domain_cache if domain_cache is not None else {}
    for addr in unique_raw:
        norm = addr.lower()
        if "@" not in norm or len(norm) > 255 or ".." in norm or not _EMAIL_SYNTAX_RE.match(norm):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid {field_label} email '{addr}': Invalid email address format.",
            )
        domain = norm.split("@", 1)[1]
        if domain not in cache:
            if deadline is not None and time.monotonic() > deadline:
                cache[domain] = {
                    "valid": True,
                    "exists": None,
                    "email": norm,
                    "domain": domain,
                    "reason": "Email format is valid (DNS check deadline reached).",
                }
            else:
                cache[domain] = _verify_email_deliverability(norm)
        check = cache[domain]
        if not check["valid"]:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid {field_label} email '{addr}': {check['reason']}",
            )
        cleaned.append(norm)
    return cleaned


@router.post("/verify-email")
def verify_offer_email_address(
    req: VerifyOfferEmailRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Verifies an email address's syntax and domain mail server (MX/DNS) before adding to CC/BCC."""
    _require_offers_access(user)
    result = _verify_email_deliverability(req.email)
    return {
        "status": "success",
        **result,
    }


@router.get("/email-settings")
def get_offer_email_settings(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Returns the tenant's DB-configured offer email settings (admin/developer only; password masked)."""
    if not user.is_admin and not user.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Admin permission required to view offer email settings.",
        )
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    res = (
        supabase.table("offer_email_settings")
        .select("*")
        .eq("tenant_id", t_id)
        .limit(1)
        .execute()
    )
    row = res.data[0] if res.data else None
    return {
        "status": "success",
        "settings": _sanitize_email_settings(row),
    }


@router.put("/email-settings")
def upsert_offer_email_settings(
    req: OfferEmailSettingsUpsertRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Creates or updates the tenant's DB-configured offer letter email settings (admin/developer only)."""
    if not user.is_admin and not user.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Admin permission required to update offer email settings.",
        )
    provider = (req.provider or "gmail").strip().lower()
    if provider not in ("gmail", "smtp", "resend"):
        raise HTTPException(status_code=400, detail="Provider must be 'gmail', 'smtp', or 'resend'.")

    google_auth_mode = (req.google_auth_mode or "service_account").strip().lower()
    if google_auth_mode not in ("service_account", "oauth"):
        raise HTTPException(status_code=400, detail="google_auth_mode must be 'service_account' or 'oauth'.")

    from_email = req.from_email.strip()
    if "@" not in from_email or "\r" in from_email or "\n" in from_email:
        raise HTTPException(status_code=400, detail="A valid single-line from_email is required.")
    if "\r" in (req.from_name or "") or "\n" in (req.from_name or ""):
        raise HTTPException(status_code=400, detail="from_name must not contain newlines.")
    if "\r" in (req.reply_to_email or "") or "\n" in (req.reply_to_email or ""):
        raise HTTPException(status_code=400, detail="reply_to_email must not contain newlines.")
    welcome_from_email = (req.welcome_from_email or "").strip() or None
    welcome_from_name = (req.welcome_from_name or "").strip() or None
    if welcome_from_email and ("@" not in welcome_from_email or "\r" in welcome_from_email or "\n" in welcome_from_email):
        raise HTTPException(status_code=400, detail="welcome_from_email must be a valid single-line email address.")
    if welcome_from_name and ("\r" in welcome_from_name or "\n" in welcome_from_name):
        raise HTTPException(status_code=400, detail="welcome_from_name must not contain newlines.")

    if provider == "smtp":
        smtp_host = (req.smtp_host or "").strip()
        if not smtp_host:
            raise HTTPException(status_code=400, detail="smtp_host is required when provider is 'smtp'.")
        if not req.smtp_use_tls and not req.smtp_use_ssl:
            raise HTTPException(status_code=400, detail="SMTP requires either TLS (STARTTLS) or SSL to be enabled.")
        dest_error = EmailService._validate_smtp_destination(smtp_host, req.smtp_port)
        if dest_error:
            raise HTTPException(status_code=400, detail=dest_error)

    t_id = _resolve_tenant_id(user, req.tenant_id)
    supabase = get_supabase()
    existing_res = (
        supabase.table("offer_email_settings")
        .select("*")
        .eq("tenant_id", t_id)
        .limit(1)
        .execute()
    )
    existing = existing_res.data[0] if existing_res.data else None

    now_iso = datetime.now(timezone.utc).isoformat()
    payload: Dict[str, Any] = {
        "tenant_id": t_id,
        "provider": provider,
        "from_email": from_email,
        "from_name": (req.from_name or "AT BiZ HR").strip(),
        "reply_to_email": (req.reply_to_email or "").strip() or None,
        "google_auth_mode": google_auth_mode,
        "smtp_host": (req.smtp_host or "").strip() or None,
        "smtp_port": req.smtp_port,
        "smtp_username": (req.smtp_username or "").strip() or None,
        "smtp_use_tls": req.smtp_use_tls,
        "smtp_use_ssl": req.smtp_use_ssl,
        "is_active": req.is_active,
        "welcome_from_email": welcome_from_email,
        "welcome_from_name": welcome_from_name,
        "updated_by": _changed_by_id(user),
        "updated_at": now_iso,
    }
    if req.google_oauth_refresh_token is not None:
        payload["google_oauth_refresh_token"] = req.google_oauth_refresh_token.strip() or None
    elif existing:
        payload["google_oauth_refresh_token"] = existing.get("google_oauth_refresh_token")

    if req.smtp_password is not None:
        payload["smtp_password"] = req.smtp_password.strip() or None
    elif existing and provider == "smtp":
        same_endpoint = (
            (existing.get("smtp_host") or "").strip().lower() == ((req.smtp_host or "").strip().lower())
            and int(existing.get("smtp_port") or 587) == int(req.smtp_port)
            and (existing.get("smtp_username") or "").strip() == ((req.smtp_username or "").strip())
        )
        if not same_endpoint:
            raise HTTPException(
                status_code=400,
                detail="A new smtp_password is required when changing smtp_host, smtp_port, or smtp_username.",
            )
        payload["smtp_password"] = existing.get("smtp_password")
    elif existing:
        payload["smtp_password"] = existing.get("smtp_password")

    if existing:
        saved = (
            supabase.table("offer_email_settings")
            .update(payload)
            .eq("id", existing["id"])
            .execute()
        )
    else:
        saved = supabase.table("offer_email_settings").insert(payload).execute()

    saved_row = saved.data[0] if saved.data else payload
    return {
        "status": "success",
        "settings": _sanitize_email_settings(saved_row),
    }


@router.post("/email-settings/test")
def test_offer_email_settings(
    req: TestOfferEmailRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Sends a test email using the tenant's saved offer email settings (admin/developer only)."""
    if not user.is_admin and not user.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Admin permission required to test offer email settings.",
        )
    recipient = req.recipient_email.strip()
    if "@" not in recipient:
        raise HTTPException(status_code=400, detail="A valid recipient_email is required.")

    t_id = _resolve_tenant_id(user, req.tenant_id)
    supabase = get_supabase()
    email_config = _fetch_active_offer_email_config(supabase, t_id)
    if not email_config:
        raise HTTPException(
            status_code=400,
            detail="No active offer email settings found for this tenant. Save settings first.",
        )

    result = EmailService.send_offer_email(
        to_email=recipient,
        candidate_name="Test Candidate",
        designation="Configuration Test",
        client_name="Sparq",
        site_name="Test Verification",
        organization_name=email_config.get("from_name") or "AT BiZ HR",
        joining_date="TBD",
        valid_until="TBD",
        gross_salary_monthly="0",
        ctc_annual="0",
        pdf_bytes=None,
        custom_subject="Sparq Offer Email Configuration Test",
        custom_message="This is a test email from Sparq Offer Management confirming your tenant sender configuration.",
        email_config=email_config,
    )
    if not result.get("success"):
        raise HTTPException(status_code=502, detail=result.get("error") or "Test email dispatch failed.")
    return {
        "status": "success",
        "result": result,
    }


# ------------------------------------------------------------------------------
# Metadata & Template Endpoints
# ------------------------------------------------------------------------------
@router.get("/meta/placeholders")
def get_template_placeholders(user: AuthUser = Depends(get_current_user)):
    """Returns supported dynamic placeholders, default content, and default PDF layout config."""
    _require_offers_access(user)
    return {
        "status": "success",
        "placeholders": AVAILABLE_PLACEHOLDERS,
        "default_content": DEFAULT_OFFER_TEMPLATE_CONTENT,
        "default_pdf_layout": DEFAULT_PDF_LAYOUT,
    }


@router.get("/templates")
def list_offer_templates(
    client_id: Optional[str] = None,
    active_only: bool = False,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Lists client-specific and tenant-wide offer templates with their Supabase PDF format config."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    query = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)

    if client_id:
        query = query.eq("client_id", client_id)
    if active_only:
        query = query.eq("is_active", True)

    templates = query.order("updated_at", desc=True).execute().data or []

    # Client scope filtering for standard users
    if not user.is_admin:
        templates = [
            t for t in templates
            if not t.get("client_id") or user.can_access_client(t["client_id"])
        ]

    client_ids = list({t["client_id"] for t in templates if t.get("client_id")})
    clients_map: Dict[str, str] = {}
    if client_ids:
        c_res = supabase.table("clients").select("id, name").in_("id", client_ids).execute()
        clients_map = {c["id"]: c["name"] for c in (c_res.data or [])}

    for t in templates:
        t["client_name"] = clients_map.get(t.get("client_id")) if t.get("client_id") else "All Clients (Default)"
        t["letterhead_storage_path"] = _extract_letterhead_path(t)
        t["pdf_layout"] = merge_pdf_layout(t.get("pdf_layout"), t.get("variables_schema"))

    return {"status": "success", "templates": templates}


@router.post("/templates", status_code=status.HTTP_201_CREATED)
def create_offer_template(
    req: OfferTemplateCreateRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Creates a new client-specific or tenant-wide offer letter template and PDF format."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, req.tenant_id)
    if req.client_id and not user.is_admin and not user.can_access_client(req.client_id):
        raise HTTPException(status_code=403, detail="Access denied for the selected client.")

    supabase = get_supabase()
    now_iso = datetime.now(timezone.utc).isoformat()
    merged_layout = merge_pdf_layout(req.pdf_layout, req.variables_schema)
    res = supabase.table("offer_templates").insert({
        "tenant_id": t_id,
        "client_id": req.client_id or None,
        "template_name": req.template_name.strip(),
        "content": req.content,
        "variables_schema": req.variables_schema or {},
        "pdf_layout": merged_layout,
        "is_active": req.is_active,
        "created_at": now_iso,
        "updated_at": now_iso,
    }).execute()

    created = (res.data or [{}])[0]
    created["pdf_layout"] = merge_pdf_layout(created.get("pdf_layout"), created.get("variables_schema"))
    return {"status": "success", "template": created}


@router.post("/templates/preview-pdf")
def preview_template_pdf(
    req: OfferTemplatePreviewRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Generates a sample Offer Letter PDF using the provided client PDF layout & template body."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, req.tenant_id)
    supabase = get_supabase()

    client_name = "Sample Client"
    if req.client_id:
        c_res = supabase.table("clients").select("name").eq("id", req.client_id).execute()
        if c_res.data:
            client_name = c_res.data[0].get("name") or client_name

    tenant_name = user.tenant_name or "AT BiZ Workforce Solutions Ltd."
    logo_bytes: Optional[bytes] = None
    letterhead_bytes: Optional[bytes] = None
    if req.template_id:
        tpl_res = supabase.table("offer_templates")\
            .select("logo_storage_path, pdf_layout, letterhead_storage_path")\
            .eq("tenant_id", t_id)\
            .eq("id", req.template_id)\
            .execute()
        tpl_row = (tpl_res.data or [{}])[0]
        logo_path = tpl_row.get("logo_storage_path")
        if logo_path:
            try:
                logo_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(logo_path)
            except Exception:
                logo_bytes = None
        lh_path = _extract_letterhead_path(tpl_row)
        if lh_path:
            try:
                letterhead_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(lh_path)
            except Exception:
                letterhead_bytes = None

    sample_offer = {
        "id": "PREVIEW0-0000-0000-0000-000000000001",
        "candidate_name": "Rahul Verma",
        "candidate_email": "rahul.verma@example.com",
        "candidate_phone": "+91 9876543210",
        "candidate_address": "Flat 402, Sector 18, Noida, UP 201301",
        "designation": "Site Supervisor",
        "client_name": client_name,
        "site_name": "Delhi NCR",
        "organization_name": tenant_name,
        "gross_salary_monthly": 28500,
        "ctc_annual": 342000,
        "salary_breakup": {
            "Basic Pay": 14250,
            "HRA": 7125,
            "Special Allowance": 7125,
        },
        "joining_date": "2026-12-15",
        "valid_until": "2026-12-08T23:59:59+00:00",
    }

    pdf_bytes, _ = generate_offer_pdf_bytes(
        sample_offer,
        template_content=req.content,
        variables_schema=req.variables_schema,
        pdf_layout=req.pdf_layout,
        logo_bytes=logo_bytes,
        letterhead_bytes=letterhead_bytes,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="Offer_Template_Preview.pdf"'},
    )


@router.patch("/templates/{template_id}")
def update_offer_template(
    template_id: str,
    req: OfferTemplateUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Updates an existing offer letter template and its client PDF layout."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")

    existing = existing_res.data[0]
    if existing.get("client_id") and not user.is_admin and not user.can_access_client(existing["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this client template.")

    updates: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if req.template_name is not None:
        updates["template_name"] = req.template_name.strip()
    if req.clear_client:
        updates["client_id"] = None
    elif req.client_id is not None:
        if req.client_id and not user.is_admin and not user.can_access_client(req.client_id):
            raise HTTPException(status_code=403, detail="Access denied for the selected client.")
        updates["client_id"] = req.client_id or None
    if req.content is not None:
        updates["content"] = req.content
    if req.variables_schema is not None:
        updates["variables_schema"] = req.variables_schema
    if req.pdf_layout is not None:
        updates["pdf_layout"] = merge_pdf_layout(
            req.pdf_layout,
            req.variables_schema if req.variables_schema is not None else existing.get("variables_schema"),
        )
    if req.is_active is not None:
        updates["is_active"] = req.is_active

    res = supabase.table("offer_templates").update(updates).eq("id", template_id).eq("tenant_id", t_id).execute()
    updated = (res.data or [{}])[0]
    updated["pdf_layout"] = merge_pdf_layout(updated.get("pdf_layout"), updated.get("variables_schema"))
    return {"status": "success", "template": updated}


@router.post("/templates/{template_id}/logo")
async def upload_template_logo(
    template_id: str,
    file: UploadFile = File(...),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Uploads a client logo image (PNG/JPEG <= 2MB) to Supabase Storage for the template PDF header."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")
    existing = existing_res.data[0]
    if existing.get("client_id") and not user.is_admin and not user.can_access_client(existing["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this client template.")

    content_type = (file.content_type or "").lower()
    if content_type not in ("image/png", "image/jpeg", "image/jpg"):
        raise HTTPException(status_code=400, detail="Only PNG or JPEG logo images are supported.")

    img_bytes = await file.read()
    if not img_bytes or len(img_bytes) > 2 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Logo file must be non-empty and under 2 MB.")

    ext = "png" if content_type == "image/png" else "jpg"
    storage_path = f"templates/{t_id}/{template_id}/logo.{ext}"

    _ensure_offer_bucket(supabase)
    try:
        supabase.storage.from_(OFFER_STORAGE_BUCKET).upload(
            path=storage_path,
            file=img_bytes,
            file_options={"content-type": content_type, "upsert": "true"},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to upload logo: {e}")

    supabase.table("offer_templates").update({
        "logo_storage_path": storage_path,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }).eq("id", template_id).eq("tenant_id", t_id).execute()

    return {"status": "success", "logo_storage_path": storage_path}


@router.get("/templates/{template_id}/logo")
def get_template_logo(
    template_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Streams the stored client logo image for an offer template."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offer_templates")\
        .select("id, client_id, logo_storage_path")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    if not res.data or not res.data[0].get("logo_storage_path"):
        raise HTTPException(status_code=404, detail="Logo not found for this template.")
    logo_path = res.data[0]["logo_storage_path"]
    media_type = "image/png" if logo_path.lower().endswith(".png") else "image/jpeg"
    img_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(logo_path)
    return Response(content=img_bytes, media_type=media_type)


@router.delete("/templates/{template_id}/logo")
def remove_template_logo(
    template_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Detaches the logo from an offer template."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offer_templates").update({
        "logo_storage_path": None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }).eq("id", template_id).eq("tenant_id", t_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")
    return {"status": "success"}


@router.post("/templates/{template_id}/letterhead")
async def upload_template_letterhead(
    template_id: str,
    file: UploadFile = File(...),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Uploads a pre-designed PDF letterhead (<= 5MB) to Supabase Storage for overlaying offer text."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")
    existing = existing_res.data[0]
    if existing.get("client_id") and not user.is_admin and not user.can_access_client(existing["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this client template.")

    content_type = (file.content_type or "").lower()
    filename_lower = (file.filename or "").lower()
    if content_type != "application/pdf" and not filename_lower.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported for letterhead upload.")

    pdf_bytes = await file.read()
    if not pdf_bytes or len(pdf_bytes) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Letterhead PDF must be non-empty and under 5 MB.")

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        if not reader.pages:
            raise ValueError("PDF has no pages.")
    except Exception as pdf_err:
        raise HTTPException(status_code=400, detail=f"Invalid PDF file: {pdf_err}")

    storage_path = f"templates/{t_id}/{template_id}/letterhead.pdf"

    _ensure_offer_bucket(supabase)
    try:
        supabase.storage.from_(OFFER_STORAGE_BUCKET).upload(
            path=storage_path,
            file=pdf_bytes,
            file_options={"content-type": "application/pdf", "upsert": "true"},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to upload letterhead PDF: {e}")

    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        supabase.table("offer_templates").update({
            "letterhead_storage_path": storage_path,
            "updated_at": now_iso,
        }).eq("id", template_id).eq("tenant_id", t_id).execute()
    except Exception as upd_err:
        if _is_missing_column_error(upd_err, "letterhead_storage_path"):
            merged_layout = dict(existing.get("pdf_layout") or {})
            merged_layout["letterhead_storage_path"] = storage_path
            supabase.table("offer_templates").update({
                "pdf_layout": merged_layout,
                "updated_at": now_iso,
            }).eq("id", template_id).eq("tenant_id", t_id).execute()
        else:
            raise HTTPException(status_code=500, detail=f"Failed to save letterhead reference: {upd_err}")

    return {"status": "success", "letterhead_storage_path": storage_path}


@router.get("/templates/{template_id}/letterhead")
def get_template_letterhead(
    template_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Streams the stored letterhead PDF for an offer template."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    lh_path = _extract_letterhead_path((res.data or [None])[0])
    if not lh_path:
        raise HTTPException(status_code=404, detail="Letterhead PDF not found for this template.")
    pdf_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(lh_path)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="Template_Letterhead.pdf"'},
    )


@router.delete("/templates/{template_id}/letterhead")
def remove_template_letterhead(
    template_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Detaches the letterhead PDF from an offer template."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = supabase.table("offer_templates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", template_id)\
        .execute()
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")
    existing = existing_res.data[0]
    now_iso = datetime.now(timezone.utc).isoformat()
    merged_layout = dict(existing.get("pdf_layout") or {})
    merged_layout.pop("letterhead_storage_path", None)

    try:
        supabase.table("offer_templates").update({
            "letterhead_storage_path": None,
            "pdf_layout": merged_layout,
            "updated_at": now_iso,
        }).eq("id", template_id).eq("tenant_id", t_id).execute()
    except Exception as upd_err:
        if _is_missing_column_error(upd_err, "letterhead_storage_path"):
            supabase.table("offer_templates").update({
                "pdf_layout": merged_layout,
                "updated_at": now_iso,
            }).eq("id", template_id).eq("tenant_id", t_id).execute()
        else:
            raise HTTPException(status_code=500, detail=f"Failed to remove letterhead reference: {upd_err}")
    return {"status": "success"}


@router.delete("/templates/{template_id}")
def delete_offer_template(
    template_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Deletes an offer letter template (Admin or creator tenant)."""
    _require_offers_access(user)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Only administrators can delete offer templates.")
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offer_templates").delete().eq("id", template_id).eq("tenant_id", t_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer template not found.")
    return {"status": "success", "deleted_id": template_id}


# ------------------------------------------------------------------------------
# Offer CRUD, PDF Generation, Email Dispatch & Status Tracking
# ------------------------------------------------------------------------------
@router.get("")
def list_offers(
    status_filter: Optional[str] = Query(None, alias="status"),
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    limit: int = 50,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Lists offers with enriched candidate, client, site, document, and delivery details."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    query = supabase.table("offers").select("*", count="exact").eq("tenant_id", t_id)

    if status_filter and status_filter.lower() != "all":
        query = query.eq("offer_status", status_filter.lower())
    if client_id:
        if not user.is_admin and not user.can_access_client(client_id):
            raise HTTPException(status_code=403, detail="Access denied for selected client.")
        query = query.eq("client_id", client_id)
    elif not user.is_admin:
        if not user.assigned_client_ids:
            return {"status": "success", "data": [], "count": 0, "page": page, "limit": limit}
        query = query.in_("client_id", user.assigned_client_ids)

    if site_id:
        query = query.eq("site_id", site_id)

    start = max(0, (page - 1) * limit)
    end = start + limit - 1
    res = query.order("created_at", desc=True).range(start, end).execute()
    offers = res.data or []
    if not offers:
        return {"status": "success", "data": [], "count": res.count or 0, "page": page, "limit": limit}

    # Batch enrich
    app_ids = list({o["application_id"] for o in offers if o.get("application_id")})
    c_ids = list({o["client_id"] for o in offers if o.get("client_id")})
    s_ids = list({o["site_id"] for o in offers if o.get("site_id")})
    tpl_ids = list({o["template_id"] for o in offers if o.get("template_id")})
    offer_ids = [o["id"] for o in offers]

    apps_map: Dict[str, Dict[str, Any]] = {}
    cand_ids: List[str] = []
    if app_ids:
        apps_data = supabase.table("applications").select("id, candidate_id, stage, status").in_("id", app_ids).execute().data or []
        apps_map = {a["id"]: a for a in apps_data}
        cand_ids = list({a["candidate_id"] for a in apps_data if a.get("candidate_id")})

    cands_map: Dict[str, Dict[str, Any]] = {}
    if cand_ids:
        cands_data = supabase.table("candidates").select("id, first_name, last_name, email, phone").in_("id", cand_ids).execute().data or []
        cands_map = {c["id"]: c for c in cands_data}

    clients_map: Dict[str, str] = {}
    if c_ids:
        clients_data = supabase.table("clients").select("id, name").in_("id", c_ids).execute().data or []
        clients_map = {c["id"]: c["name"] for c in clients_data}

    sites_map: Dict[str, str] = {}
    if s_ids:
        sites_data = supabase.table("client_sites").select("id, site_name, state").in_("id", s_ids).execute().data or []
        sites_map = {s["id"]: (s.get("site_name") or s.get("state") or "") for s in sites_data}

    tpl_map: Dict[str, str] = {}
    if tpl_ids:
        tpl_data = supabase.table("offer_templates").select("id, template_name").in_("id", tpl_ids).execute().data or []
        tpl_map = {t["id"]: t["template_name"] for t in tpl_data}

    docs_by_offer: Dict[str, Dict[str, Any]] = {}
    docs_data = supabase.table("offer_documents")\
        .select("id, offer_id, file_type, storage_path, created_at")\
        .eq("tenant_id", t_id)\
        .in_("offer_id", offer_ids)\
        .order("created_at", desc=True)\
        .execute().data or []
    for d in docs_data:
        oid = d["offer_id"]
        if oid not in docs_by_offer:
            docs_by_offer[oid] = d

    emails_by_offer: Dict[str, Dict[str, Any]] = {}
    try:
        email_data = supabase.table("offer_email_logs")\
            .select("id, offer_id, recipient_email, delivery_status, created_at")\
            .eq("tenant_id", t_id)\
            .in_("offer_id", offer_ids)\
            .order("created_at", desc=True)\
            .execute().data or []
        for em in email_data:
            oid = em["offer_id"]
            if oid not in emails_by_offer:
                emails_by_offer[oid] = em
    except Exception:
        pass

    creator_ids = list({str(o["created_by"]) for o in offers if o.get("created_by")})
    creators_map: Dict[str, Dict[str, Any]] = {}
    if creator_ids:
        try:
            prof_rows = supabase.table("profiles")\
                .select("id, full_name, email")\
                .in_("id", creator_ids)\
                .execute().data or []
            creators_map = {str(p["id"]): p for p in prof_rows if p.get("id")}
        except Exception:
            pass

    enriched: List[Dict[str, Any]] = []
    search_q = (search or "").strip().lower()
    for o in offers:
        app = apps_map.get(o["application_id"], {})
        cand = cands_map.get(app.get("candidate_id"), {})
        cand_name = f"{cand.get('first_name', '')} {cand.get('last_name') or ''}".strip() or "Candidate"
        cand_email = cand.get("email") or ""
        cand_phone = cand.get("phone") or ""
        client_name = clients_map.get(o["client_id"], "Client")
        site_name = sites_map.get(o["site_id"], "Site")

        if search_q:
            haystack = f"{cand_name} {cand_email} {cand_phone} {o.get('designation', '')} {client_name} {site_name}".lower()
            if search_q not in haystack:
                continue

        creator_prof = creators_map.get(str(o.get("created_by") or "")) or {}
        enriched.append({
            **o,
            "candidate_id": app.get("candidate_id"),
            "candidate_name": cand_name,
            "candidate_email": cand_email,
            "candidate_phone": cand_phone,
            "client_name": client_name,
            "site_name": site_name,
            "template_name": tpl_map.get(o.get("template_id")) or "Standard Offer Template",
            "created_by_name": creator_prof.get("full_name") or creator_prof.get("email") or None,
            "created_by_email": creator_prof.get("email") or None,
            "latest_document": docs_by_offer.get(o["id"]),
            "latest_email": emails_by_offer.get(o["id"]),
            "is_expired": _is_offer_expired(o),
        })

    return {
        "status": "success",
        "data": enriched,
        "count": len(enriched) if search_q else (res.count or len(enriched)),
        "page": page,
        "limit": limit,
    }


def _merge_offer_meta_into_breakup(
    base_breakup: Optional[Dict[str, Any]],
    salutation: Optional[str] = None,
    candidate_location: Optional[str] = None,
    site_address: Optional[str] = None,
    offer_date: Optional[str] = None,
) -> Dict[str, Any]:
    sb = dict(base_breakup or {})
    if salutation is not None:
        cleaned_sal = salutation.strip()
        if cleaned_sal:
            sb["_salutation"] = cleaned_sal
    if candidate_location is not None:
        cleaned_loc = candidate_location.strip()
        if cleaned_loc:
            sb["_candidate_location"] = cleaned_loc
        else:
            sb.pop("_candidate_location", None)
    if site_address is not None:
        cleaned_site = site_address.strip()
        if cleaned_site:
            sb["_site_address"] = cleaned_site
        else:
            sb.pop("_site_address", None)
    if offer_date is not None:
        cleaned_date = offer_date.strip()
        if cleaned_date:
            sb["_offer_date"] = _normalize_date(cleaned_date, "offer_date")
        else:
            sb.pop("_offer_date", None)
    return sb


def _validate_offer_attendance_site(
    supabase: Any,
    tenant_id: str,
    client_id: Optional[str],
    state_site_id: Optional[str],
    attendance_site_id: str,
) -> Dict[str, Any]:
    """Ensure the selected attendance site belongs to the tenant, client, and state."""
    q = (
        supabase.table("attendance_sites")
        .select("id, address, name, state_site_id")
        .eq("tenant_id", tenant_id)
        .eq("id", attendance_site_id)
    )
    if client_id:
        q = q.eq("client_id", client_id)
    if state_site_id:
        q = q.eq("state_site_id", state_site_id)
    as_res = q.execute()
    if not as_res.data:
        raise HTTPException(
            status_code=404,
            detail="Selected attendance site not found for this client and state.",
        )
    return as_res.data[0]


def _validate_offer_position(
    supabase: Any,
    tenant_id: str,
    client_id: Optional[str],
    position_id: str,
) -> None:
    """Ensure the selected position belongs to the tenant (and client if client-scoped)."""
    pos_res = (
        supabase.table("positions")
        .select("id, client_id")
        .eq("tenant_id", tenant_id)
        .eq("id", position_id)
        .limit(1)
        .execute()
    )
    if not pos_res.data:
        raise HTTPException(status_code=404, detail="Selected position not found for this tenant.")
    pos_client_id = pos_res.data[0].get("client_id")
    if pos_client_id and client_id and pos_client_id != client_id:
        raise HTTPException(status_code=403, detail="Selected position does not belong to this client.")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_offer(
    req: OfferCreateRequest,
    user: AuthUser = Depends(get_current_user),
):
    """Creates an offer record from a candidate/application and optionally generates its PDF."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, req.tenant_id)
    supabase = get_supabase()

    # Verify candidate
    cand_res = supabase.table("candidates")\
        .select("id, first_name, last_name, email, phone")\
        .eq("tenant_id", t_id)\
        .eq("id", req.candidate_id)\
        .execute()
    if not cand_res.data:
        raise HTTPException(status_code=404, detail="Candidate not found.")

    # Resolve application
    app_query = supabase.table("applications")\
        .select("id, candidate_id, client_id, site_id, stage, status")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", req.candidate_id)
    if req.application_id:
        app_query = app_query.eq("id", req.application_id)
    apps = app_query.execute().data or []
    if not apps:
        raise HTTPException(
            status_code=400,
            detail="No application found for this candidate. Candidate must belong to a client site.",
        )

    app_row = apps[0]
    client_id = req.client_id or app_row["client_id"]
    site_id = req.site_id or app_row["site_id"]

    if not client_id or not site_id:
        raise HTTPException(
            status_code=400,
            detail="Candidate application is missing a client or site assignment. Please assign a client and site before creating an offer.",
        )

    if not user.is_admin and not user.can_access_client(client_id):
        raise HTTPException(status_code=403, detail="Access denied for this client.")

    # Use explicit template_id if provided; otherwise default to built-in AT BiZ Offer Letter
    template_id = req.template_id or None

    joining_date_str = _normalize_date(req.joining_date, "joining_date")
    valid_until_str = _normalize_timestamptz(req.valid_until, "valid_until")
    now_iso = datetime.now(timezone.utc).isoformat()

    resolved_site_address = req.site_address
    resolved_address_snapshot = req.address_snapshot
    if req.attendance_site_id:
        site_row = _validate_offer_attendance_site(
            supabase, t_id, client_id, site_id, req.attendance_site_id
        )
        resolved_address_snapshot = resolved_address_snapshot or site_row.get("address")
        if not resolved_site_address:
            resolved_site_address = resolved_address_snapshot

    merged_breakup = _merge_offer_meta_into_breakup(
        req.salary_breakup,
        salutation=req.salutation,
        candidate_location=req.candidate_location,
        site_address=resolved_site_address,
        offer_date=req.offer_date,
    )

    resolved_position_id = req.position_id
    if resolved_position_id:
        _validate_offer_position(supabase, t_id, client_id, resolved_position_id)
    elif req.designation:
        from app.services.shift_rules_service import find_or_create_position_for_designation
        resolved_position_id = find_or_create_position_for_designation(
            supabase, t_id, client_id, req.designation
        )

    insert_payload = {
        "tenant_id": t_id,
        "application_id": app_row["id"],
        "client_id": client_id,
        "site_id": site_id,
        "attendance_site_id": req.attendance_site_id,
        "position_id": resolved_position_id,
        "address_snapshot": resolved_address_snapshot or (resolved_site_address.strip() if resolved_site_address else None),
        "template_id": template_id,
        "designation": req.designation.strip(),
        "candidate_address": (req.candidate_address or "").strip() or None,
        "gross_salary_monthly": req.gross_salary_monthly,
        "ctc_annual": req.ctc_annual,
        "salary_breakup": merged_breakup,
        "joining_date": joining_date_str,
        "valid_until": valid_until_str,
        "offer_status": "draft",
        "created_by": _changed_by_id(user),
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    try:
        offer_res = supabase.table("offers").insert(insert_payload).execute()
    except Exception as ins_err:
        if _is_missing_column_error(ins_err, "candidate_address"):
            fallback_payload = {k: v for k, v in insert_payload.items() if k != "candidate_address"}
            if insert_payload.get("candidate_address"):
                sb = dict(fallback_payload.get("salary_breakup") or {})
                sb["_candidate_address"] = insert_payload["candidate_address"]
                fallback_payload["salary_breakup"] = sb
            offer_res = supabase.table("offers").insert(fallback_payload).execute()
        else:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create offer record: {ins_err}",
            )
    offer = (offer_res.data or [{}])[0]

    offer_site_addr = merged_breakup.get("_site_address")
    if offer_site_addr:
        from app.services.attendance_service import ensure_attendance_site_for_offer_address
        ensure_attendance_site_for_offer_address(supabase, t_id, client_id, site_id, offer_site_addr)

    _record_offer_status_history(
        supabase,
        t_id,
        offer["id"],
        None,
        "draft",
        f"Offer drafted for {req.designation.strip()}",
        user,
    )

    document_meta = None
    if req.generate_pdf:
        try:
            pdf_result = _generate_and_store_offer_pdf(supabase, t_id, offer, user)
            document_meta = pdf_result["document"]
        except HTTPException:
            raise
        except Exception as pdf_err:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Offer drafted, but failed to generate PDF: {pdf_err}",
            )

    return {
        "status": "success",
        "offer": offer,
        "document": document_meta,
    }


@router.post("/expire-overdue")
def expire_overdue_offers(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Marks all draft/generated/sent offers past their valid_until date as expired."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    open_offers = supabase.table("offers")\
        .select("id, client_id, offer_status, valid_until")\
        .eq("tenant_id", t_id)\
        .in_("offer_status", ["draft", "generated", "sent"])\
        .execute().data or []

    expired_ids: List[str] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for o in open_offers:
        if not user.is_admin and not user.can_access_client(o["client_id"]):
            continue
        if _is_offer_expired(o):
            old_status = o["offer_status"]
            supabase.table("offers").update({
                "offer_status": "expired",
                "updated_at": now_iso,
            }).eq("id", o["id"]).execute()
            _record_offer_status_history(
                supabase,
                t_id,
                o["id"],
                old_status,
                "expired",
                "Offer validity deadline passed",
                user,
            )
            expired_ids.append(o["id"])

    return {"status": "success", "expired_count": len(expired_ids), "expired_ids": expired_ids}


@router.get("/{offer_id}")
def get_offer(
    offer_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Returns full offer details including documents, status history, and email delivery logs."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offers").select("*").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")

    offer = res.data[0]
    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    ctx = _fetch_offer_context_record(supabase, t_id, offer)
    rendered_preview = render_template_text(ctx["template_content"], build_offer_context(ctx))

    docs = supabase.table("offer_documents")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("offer_id", offer_id)\
        .order("created_at", desc=True)\
        .execute().data or []

    hist_rows = supabase.table("offer_status_history")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("offer_id", offer_id)\
        .order("created_at", desc=True)\
        .execute().data or []

    email_rows: List[Dict[str, Any]] = []
    try:
        email_rows = supabase.table("offer_email_logs")\
            .select("*")\
            .eq("tenant_id", t_id)\
            .eq("offer_id", offer_id)\
            .order("created_at", desc=True)\
            .execute().data or []
    except Exception:
        email_rows = []

    user_ids = [h.get("changed_by") for h in hist_rows] + [e.get("sent_by") for e in email_rows]
    prof_map = _batch_profiles_map(supabase, [u for u in user_ids if u])

    for h in hist_rows:
        prof = prof_map.get(h.get("changed_by"))
        h["changed_by_name"] = prof.get("full_name") if prof else "System"
        h["changed_by_email"] = prof.get("email") if prof else None

    for em in email_rows:
        prof = prof_map.get(em.get("sent_by"))
        em["sent_by_name"] = prof.get("full_name") if prof else "System"
        em["sent_by_email"] = prof.get("email") if prof else None

    return {
        "status": "success",
        "offer": {
            **offer,
            "candidate_id": ctx["candidate_id"],
            "candidate_name": ctx["candidate_name"],
            "candidate_email": ctx["candidate_email"],
            "candidate_phone": ctx["candidate_phone"],
            "candidate_address": ctx["candidate_address"],
            "client_name": ctx["client_name"],
            "site_name": ctx["site_name"],
            "organization_name": ctx["organization_name"],
            "template_name": ctx["template_name"],
            "is_expired": _is_offer_expired(offer),
            "rendered_preview": rendered_preview,
        },
        "documents": docs,
        "status_history": hist_rows,
        "email_logs": email_rows,
    }


@router.patch("/{offer_id}")
def update_offer(
    offer_id: str,
    req: OfferUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Updates offer details while in draft or generated status."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offers").select("*").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    offer = res.data[0]

    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")
    if offer.get("offer_status") not in ("draft", "generated", "sent"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot edit offer fields when status is '{offer.get('offer_status')}'.",
        )

    updates: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if req.template_id is not None:
        updates["template_id"] = req.template_id or None
    if req.designation is not None:
        updates["designation"] = req.designation.strip()
    if req.candidate_address is not None:
        updates["candidate_address"] = req.candidate_address.strip() or None
    if req.gross_salary_monthly is not None:
        updates["gross_salary_monthly"] = req.gross_salary_monthly
    if req.ctc_annual is not None:
        updates["ctc_annual"] = req.ctc_annual
    if req.salary_breakup is not None or any(
        x is not None for x in (
            req.salutation, req.candidate_location, req.site_address, req.offer_date, req.custom_template_content
        )
    ):
        base_sb = req.salary_breakup if req.salary_breakup is not None else offer.get("salary_breakup")
        merged_sb = _merge_offer_meta_into_breakup(
            base_sb,
            salutation=req.salutation,
            candidate_location=req.candidate_location,
            site_address=req.site_address,
            offer_date=req.offer_date,
        )
        if req.custom_template_content is not None:
            sb_dict = dict(merged_sb) if isinstance(merged_sb, dict) else {}
            if req.custom_template_content.strip():
                sb_dict["_custom_template_content"] = req.custom_template_content
            else:
                sb_dict.pop("_custom_template_content", None)
            merged_sb = sb_dict
        updates["salary_breakup"] = merged_sb

    # Keep Annexure A salary breakup rows in sync when gross_salary_monthly is edited directly
    if req.gross_salary_monthly is not None and req.salary_breakup is None:
        sb_curr = dict(updates.get("salary_breakup") or offer.get("salary_breakup") or {})
        ann_a = sb_curr.get("_annexure_a")
        old_gross = float(offer.get("gross_salary_monthly") or 0)
        new_gross = float(req.gross_salary_monthly)
        if isinstance(ann_a, dict) and isinstance(ann_a.get("rows"), dict) and old_gross > 0 and new_gross != old_gross:
            ratio = new_gross / old_gross
            scaled_rows = {}
            for k, v in ann_a["rows"].items():
                if isinstance(v, dict):
                    m = round(float(v.get("monthly") or 0) * ratio, 2)
                    a = round(m * 12.0, 2)
                    scaled_rows[k] = {"monthly": m, "annual": a}
                else:
                    scaled_rows[k] = v
            sb_curr["_annexure_a"] = {**ann_a, "rows": scaled_rows}
            updates["salary_breakup"] = sb_curr
    if req.joining_date is not None:
        updates["joining_date"] = _normalize_date(req.joining_date, "joining_date")
    if req.valid_until is not None:
        updates["valid_until"] = _normalize_timestamptz(req.valid_until, "valid_until")
    if req.attendance_site_id is not None:
        site_row = _validate_offer_attendance_site(
            supabase,
            t_id,
            offer.get("client_id"),
            offer.get("site_id"),
            req.attendance_site_id,
        )
        updates["attendance_site_id"] = req.attendance_site_id
        updates["address_snapshot"] = req.address_snapshot or site_row.get("address")
    if req.position_id is not None:
        _validate_offer_position(supabase, t_id, offer.get("client_id"), req.position_id)
        updates["position_id"] = req.position_id

    try:
        upd_res = supabase.table("offers").update(updates).eq("id", offer_id).eq("tenant_id", t_id).execute()
    except Exception as upd_err:
        if _is_missing_column_error(upd_err, "candidate_address"):
            fallback_updates = {k: v for k, v in updates.items() if k != "candidate_address"}
            if "candidate_address" in updates:
                sb = dict(updates.get("salary_breakup") or offer.get("salary_breakup") or {})
                if updates["candidate_address"]:
                    sb["_candidate_address"] = updates["candidate_address"]
                else:
                    sb.pop("_candidate_address", None)
                fallback_updates["salary_breakup"] = sb
            upd_res = supabase.table("offers").update(fallback_updates).eq("id", offer_id).eq("tenant_id", t_id).execute()
        else:
            raise
    updated_offer = (upd_res.data or [{}])[0]
    if offer.get("offer_status") == "sent":
        _record_offer_status_history(
            supabase,
            t_id,
            offer_id,
            "sent",
            "sent",
            user,
            reason=(req.revision_reason or "").strip() or "Offer amended/revised after sending",
        )
    upd_sb = updated_offer.get("salary_breakup") or {}
    if isinstance(upd_sb, dict) and upd_sb.get("_site_address"):
        from app.services.attendance_service import ensure_attendance_site_for_offer_address
        ensure_attendance_site_for_offer_address(
            supabase,
            t_id,
            updated_offer.get("client_id") or offer.get("client_id"),
            updated_offer.get("site_id") or offer.get("site_id"),
            upd_sb.get("_site_address"),
        )
    return {"status": "success", "offer": updated_offer}


@router.delete("/{offer_id}")
def delete_offer(
    offer_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Deletes an offer letter and cleans up its stored PDFs."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offers").select("id, client_id").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    offer = res.data[0]

    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    # Best-effort cleanup of stored PDFs in Supabase Storage
    try:
        docs_res = supabase.table("offer_documents")\
            .select("storage_path")\
            .eq("tenant_id", t_id)\
            .eq("offer_id", offer_id)\
            .execute()
        paths = [d["storage_path"] for d in (docs_res.data or []) if d.get("storage_path")]
        if paths:
            supabase.storage.from_(OFFER_STORAGE_BUCKET).remove(paths)
    except Exception as storage_err:
        print(f"Warning: failed to remove offer storage objects for {offer_id}: {storage_err}")

    supabase.table("offers").delete().eq("id", offer_id).eq("tenant_id", t_id).execute()
    return {"status": "success", "deleted_id": offer_id}


@router.post("/{offer_id}/generate-pdf")
def generate_offer_pdf(
    offer_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Generates and stores a fresh Offer Letter PDF in private Supabase Storage."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offers").select("*").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    offer = res.data[0]
    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    result = _generate_and_store_offer_pdf(supabase, t_id, offer, user)
    return {
        "status": "success",
        "offer_status": offer["offer_status"],
        "document": result["document"],
        "filename": result["filename"],
    }


@router.get("/{offer_id}/document")
def download_offer_document(
    offer_id: str,
    mode: str = "stream",
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Downloads or returns a signed URL for the latest generated offer letter PDF."""
    _require_offers_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    offer_res = supabase.table("offers").select("id, client_id").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not offer_res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    if not user.is_admin and not user.can_access_client(offer_res.data[0]["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    doc_res = supabase.table("offer_documents")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("offer_id", offer_id)\
        .order("created_at", desc=True)\
        .limit(1)\
        .execute()
    if not doc_res.data:
        raise HTTPException(status_code=404, detail="No generated PDF document found for this offer.")

    doc = doc_res.data[0]
    storage_path = doc["storage_path"]
    filename = storage_path.split("/")[-1] or f"Offer_{offer_id[:8]}.pdf"

    if mode == "url":
        signed = supabase.storage.from_(OFFER_STORAGE_BUCKET).create_signed_url(storage_path, 300)
        signed_url = signed.get("signedURL") or signed.get("signed_url") if isinstance(signed, dict) else None
        return {"status": "success", "signed_url": signed_url, "filename": filename}

    pdf_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(storage_path)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


@router.post("/{offer_id}/send")
def send_offer_letter_email(
    offer_id: str,
    req: SendOfferEmailRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Generates PDF if needed, sends the offer letter via Resend with attachment, and logs history."""
    _require_offers_access(user)
    if not user.has_permission("offers:send"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: 'offers:send' permission required to dispatch offer letters.",
        )
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    offer_res = supabase.table("offers").select("*").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not offer_res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    offer = offer_res.data[0]
    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    if offer.get("offer_status") in ("rejected", "expired", "cancelled"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot send an offer with status '{offer.get('offer_status')}'.",
        )

    ctx = _fetch_offer_context_record(supabase, t_id, offer)
    recipient = (req.recipient_email or ctx.get("candidate_email") or "").strip()
    if not recipient or "@" not in recipient:
        raise HTTPException(
            status_code=400,
            detail="A valid recipient email address is required to send the offer letter.",
        )
    shared_domain_cache: Dict[str, Dict[str, Any]] = {}
    dns_deadline = time.monotonic() + 8.0
    cc_list = _normalize_verified_email_list(req.cc, "CC", domain_cache=shared_domain_cache, deadline=dns_deadline)
    bcc_list = _normalize_verified_email_list(req.bcc, "BCC", domain_cache=shared_domain_cache, deadline=dns_deadline)

    # Ensure latest generated PDF exists and fetch bytes
    doc_res = supabase.table("offer_documents")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("offer_id", offer_id)\
        .eq("file_type", "generated_pdf")\
        .order("created_at", desc=True)\
        .limit(1)\
        .execute()

    if doc_res.data:
        storage_path = doc_res.data[0]["storage_path"]
        filename = storage_path.split("/")[-1] or _safe_pdf_filename(ctx["candidate_name"], offer_id)
        try:
            pdf_bytes = supabase.storage.from_(OFFER_STORAGE_BUCKET).download(storage_path)
        except Exception:
            pdf_result = _generate_and_store_offer_pdf(supabase, t_id, offer, user)
            pdf_bytes = pdf_result["pdf_bytes"]
            filename = pdf_result["filename"]
    else:
        pdf_result = _generate_and_store_offer_pdf(supabase, t_id, offer, user)
        pdf_bytes = pdf_result["pdf_bytes"]
        filename = pdf_result["filename"]

    fmt_ctx = build_offer_context(ctx)
    offer_email_config = _fetch_active_offer_email_config(supabase, t_id)
    email_result = EmailService.send_offer_email(
        to_email=recipient,
        candidate_name=ctx["candidate_name"],
        designation=ctx["designation"],
        client_name=ctx["client_name"],
        site_name=ctx["site_name"],
        organization_name=ctx["organization_name"],
        joining_date=fmt_ctx["joining_date"],
        valid_until=fmt_ctx["valid_until"],
        gross_salary_monthly=fmt_ctx["gross_salary_monthly"],
        ctc_annual=fmt_ctx["ctc_annual"],
        pdf_bytes=pdf_bytes,
        pdf_filename=filename,
        custom_subject=req.subject,
        custom_message=req.message,
        custom_body=req.email_body,
        email_config=offer_email_config,
        cc_emails=cc_list,
        bcc_emails=bcc_list,
    )

    log_payload = {
        "tenant_id": t_id,
        "offer_id": offer_id,
        "recipient_email": recipient,
        "from_email": email_result.get("from_email"),
        "subject": email_result["subject"],
        "provider": email_result.get("provider", "resend"),
        "provider_message_id": email_result.get("provider_message_id"),
        "delivery_status": email_result["delivery_status"],
        "error_message": email_result.get("error"),
        "sent_by": _changed_by_id(user),
    }
    try:
        supabase.table("offer_email_logs").insert(log_payload).execute()
    except Exception as log_err:
        if _is_missing_column_error(log_err, "from_email"):
            log_payload.pop("from_email", None)
            try:
                supabase.table("offer_email_logs").insert(log_payload).execute()
            except Exception as retry_err:
                print(f"Warning: could not write to offer_email_logs: {retry_err}")
        else:
            print(f"Warning: could not write to offer_email_logs (run Migration 07 if missing): {log_err}")

    if not email_result["success"]:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=email_result.get("error") or "Failed to send offer email.",
        )

    old_status = offer.get("offer_status")
    now_iso = datetime.now(timezone.utc).isoformat()
    supabase.table("offers").update({
        "offer_status": "sent",
        "updated_at": now_iso,
    }).eq("id", offer_id).execute()

    _record_offer_status_history(
        supabase,
        t_id,
        offer_id,
        old_status,
        "sent",
        f"Offer email dispatched to {recipient} ({email_result['delivery_status']})",
        user,
    )

    _sync_application_stage(
        supabase,
        t_id,
        offer["application_id"],
        "offered",
        "active",
        f"Offer letter sent to {recipient}",
        user,
    )

    return {
        "status": "success",
        "offer_status": "sent",
        "delivery": email_result,
    }


@router.patch("/{offer_id}/status")
def update_offer_status(
    offer_id: str,
    req: OfferStatusUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Updates an offer status (accepted, rejected, expired, cancelled, etc.) and records audit history."""
    _require_offers_access(user)
    target_status = (req.offer_status or "").strip().lower()
    if target_status not in VALID_OFFER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid offer status '{req.offer_status}'. Allowed: {sorted(VALID_OFFER_STATUSES)}",
        )

    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("offers").select("*").eq("tenant_id", t_id).eq("id", offer_id).execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Offer not found.")
    offer = res.data[0]

    if not user.is_admin and not user.can_access_client(offer["client_id"]):
        raise HTTPException(status_code=403, detail="Access denied for this offer's client.")

    old_status = offer.get("offer_status")
    now_iso = datetime.now(timezone.utc).isoformat()
    supabase.table("offers").update({
        "offer_status": target_status,
        "updated_at": now_iso,
    }).eq("id", offer_id).execute()

    reason = (req.reason or "").strip() or f"Status changed from '{old_status}' to '{target_status}'"
    _record_offer_status_history(supabase, t_id, offer_id, old_status, target_status, reason, user)

    if target_status == "accepted":
        _sync_application_stage(
            supabase,
            t_id,
            offer["application_id"],
            "onboarding",
            "active",
            f"Offer accepted ({reason})",
            user,
        )
        # Ensure an onboarding_cases record exists for this accepted offer
        try:
            existing_case = (
                supabase.table("onboarding_cases")
                .select("id")
                .eq("tenant_id", t_id)
                .eq("application_id", offer["application_id"])
                .limit(1)
                .execute()
            )
            if not existing_case.data:
                app_res = (
                    supabase.table("applications")
                    .select("candidate_id")
                    .eq("id", offer["application_id"])
                    .limit(1)
                    .execute()
                )
                if app_res.data:
                    supabase.table("onboarding_cases").insert(
                        {
                            "tenant_id": t_id,
                            "application_id": offer["application_id"],
                            "client_id": offer["client_id"],
                            "site_id": offer["site_id"],
                            "candidate_id": app_res.data[0]["candidate_id"],
                            "overall_status": "documents_pending",
                            "target_joining_date": offer.get("joining_date")
                            or date.today().isoformat(),
                        }
                    ).execute()
        except Exception as ob_err:
            print(f"[Offers] Non-fatal onboarding_cases sync error: {ob_err}")
    elif target_status == "rejected":
        _sync_application_stage(
            supabase,
            t_id,
            offer["application_id"],
            "rejected",
            "rejected",
            f"Offer rejected ({reason})",
            user,
        )
    elif target_status == "sent":
        _sync_application_stage(
            supabase,
            t_id,
            offer["application_id"],
            "offered",
            "active",
            f"Offer marked sent ({reason})",
            user,
        )

    return {
        "status": "success",
        "offer_id": offer_id,
        "from_status": old_status,
        "offer_status": target_status,
    }
