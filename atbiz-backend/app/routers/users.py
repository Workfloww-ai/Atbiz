import base64
import secrets
import string
import urllib.parse
import uuid
from fastapi import APIRouter, Depends, HTTPException, status, Body, UploadFile, File
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from app.dependencies.auth import (
    AuthUser,
    get_current_user,
    invalidate_auth_cache,
    require_admin,
    require_developer,
    require_super_admin,
    resolve_tenant_id,
)
from app.database import get_supabase
from app.config import settings
from app.services.email_service import EmailService
from app.utils.secret_crypto import decrypt_secret, encrypt_secret, mask_secret

router = APIRouter(prefix="/api/users", tags=["User Management & Auth"])


TIER_TO_ROLE_NAME = {
    "developer": "Developer",
    "tenant_super_admin": "Tenant Super Admin",
    "tenant_admin": "Tenant Admin",
    "tenant_user": "User",
}


def _validate_tier_assignment(caller: AuthUser, target_tier: str) -> None:
    """Enforces the 4-tier hierarchy for user creation and permission updates."""
    if target_tier not in TIER_TO_ROLE_NAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid account_tier '{target_tier}'."
        )
    if target_tier == "developer" and not caller.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Developers can assign the Developer role."
        )
    if not caller.is_super_admin and target_tier != "tenant_user":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admins can only add or manage standard Team Members."
        )


def _validate_tenant_clients_and_sites(
    supabase: Any,
    target_tenant_id: Optional[str],
    client_ids: Optional[List[str]],
    site_ids: Optional[List[str]],
) -> Dict[str, str]:
    """
    Verifies that all requested client_ids and site_ids belong to target_tenant_id.
    Returns a {site_id: client_id} mapping for validated sites.
    """
    clean_client_ids = list(dict.fromkeys(cid.strip() for cid in (client_ids or []) if cid and cid.strip()))
    clean_site_ids = list(dict.fromkeys(sid.strip() for sid in (site_ids or []) if sid and sid.strip()))

    if (clean_client_ids or clean_site_ids) and not target_tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid tenant_id is required for client or site assignments.",
        )

    if clean_client_ids:
        c_res = (
            supabase.table("clients")
            .select("id")
            .eq("tenant_id", target_tenant_id)
            .in_("id", clean_client_ids)
            .execute()
        )
        valid_client_ids = {r["id"] for r in (c_res.data or []) if r.get("id")}
        invalid_clients = [cid for cid in clean_client_ids if cid not in valid_client_ids]
        if invalid_clients:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="One or more client_ids do not belong to the target tenant.",
            )

    site_client_map: Dict[str, str] = {}
    if clean_site_ids:
        s_res = (
            supabase.table("client_sites")
            .select("id, client_id")
            .eq("tenant_id", target_tenant_id)
            .in_("id", clean_site_ids)
            .execute()
        )
        site_client_map = {
            r["id"]: r["client_id"]
            for r in (s_res.data or [])
            if r.get("id")
        }
        invalid_sites = [sid for sid in clean_site_ids if sid not in site_client_map]
        if invalid_sites:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="One or more site_ids do not belong to the target tenant.",
            )

    return site_client_map


def _resolve_canonical_role_id(
    supabase: Any,
    account_tier: str,
    tenant_id: Optional[str]
) -> Optional[str]:
    """Looks up one of the 4 canonical roles in public.roles without creating custom role rows."""
    canonical_name = TIER_TO_ROLE_NAME.get(account_tier, "User")
    try:
        query = supabase.table("roles").select("id").eq("name", canonical_name)
        if account_tier == "developer" or not tenant_id:
            query = query.is_("tenant_id", "null")
        else:
            query = query.eq("tenant_id", tenant_id)
        res = query.limit(1).execute()
        if res.data:
            return res.data[0]["id"]
    except Exception as e:
        print(f"Canonical role lookup warning: {e}")
    return None


class InviteUserRequest(BaseModel):
    email: str
    full_name: str
    phone: Optional[str] = None
    account_tier: str = "tenant_user"  # 'developer', 'tenant_super_admin', 'tenant_admin', 'tenant_user'
    role_name: Optional[str] = "Team Member"
    designation: Optional[str] = None
    client_ids: List[str] = []
    site_ids: List[str] = []
    modules: List[str] = ["resume_desk"]
    permissions: Optional[List[str]] = None
    target_tenant_id: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    new_password: str


class ForgotPasswordRequest(BaseModel):
    email: str


class UpdateUserPermissionsRequest(BaseModel):
    account_tier: Optional[str] = None
    role_name: Optional[str] = None
    designation: Optional[str] = None
    client_ids: Optional[List[str]] = None
    site_ids: Optional[List[str]] = None
    modules: Optional[List[str]] = None
    permissions: Optional[List[str]] = None


class CreateTenantRequest(BaseModel):
    name: str
    slug: str
    billing_tier: str = "standard"
    logo_url: Optional[str] = None


def generate_temp_password(length: int = 12) -> str:
    """Generates a secure, human-readable temporary password with symbols and digits."""
    upper = secrets.choice(string.ascii_uppercase)
    lower = secrets.choice(string.ascii_lowercase)
    digit = secrets.choice(string.digits)
    symbol = secrets.choice("@#$%!*")
    all_chars = string.ascii_letters + string.digits + "@#$%!*"
    rest = "".join(secrets.choice(all_chars) for _ in range(length - 4))
    combined = list(upper + lower + digit + symbol + rest)
    secrets.SystemRandom().shuffle(combined)
    return "".join(combined)


@router.get("/me")
def get_current_user_profile(user: AuthUser = Depends(get_current_user)):
    """Returns the authenticated user's profile, role, tenant, and allowed scopes."""
    return {
        "status": "success",
        "user": user.model_dump()
    }


@router.get("")
def list_tenant_users(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin)
):
    """
    Lists users under the current tenant.
    Developer accounts can query any tenant; Tenant Admins can only query their own.
    """
    supabase = get_supabase()
    # Developers see all users across all tenants (and developer accounts with tenant_id IS NULL)
    # unless they explicitly filter by ?tenant_id=...
    if user.is_developer:
        target_tenant = tenant_id
    else:
        target_tenant = user.tenant_id

    query = supabase.table("profiles").select(
        "id, email, full_name, phone, account_tier, tenant_id, primary_role_id, designation, status, must_change_password, created_at, roles(name), tenants(name)"
    )
    if target_tenant:
        query = query.eq("tenant_id", target_tenant)

    profiles = query.order("created_at", desc=True).execute().data or []

    # Enrich each profile with assigned clients, modules, role_name, tenant_name
    user_ids = [p["id"] for p in profiles]
    client_assigns = {}
    module_assigns = {}
    permission_assigns = {}

    if user_ids:
        # Fetch client assignments
        ca_data = supabase.table("user_client_assignments").select(
            "user_id, client_id, clients(name)"
        ).in_("user_id", user_ids).eq("status", "active").execute().data or []
        for r in ca_data:
            uid = r["user_id"]
            cname = (r.get("clients") or {}).get("name") or r["client_id"]
            client_assigns.setdefault(uid, []).append({"id": r["client_id"], "name": cname})

        # Fetch module & sub-module permission assignments (single JSONB row per user, with legacy module_id fallback)
        ma_data = supabase.table("user_module_assignments").select(
            "user_id, module_ids, module_id, permission_ids"
        ).in_("user_id", user_ids).execute().data or []
        for r in ma_data:
            uid = r["user_id"]
            raw_mods = r.get("module_ids")
            if isinstance(raw_mods, list):
                for mid in raw_mods:
                    if mid and mid not in module_assigns.get(uid, []):
                        module_assigns.setdefault(uid, []).append(mid)
            elif r.get("module_id"):
                mid = r["module_id"]
                if mid not in module_assigns.get(uid, []):
                    module_assigns.setdefault(uid, []).append(mid)
            if isinstance(r.get("permission_ids"), list):
                permission_assigns[uid] = [p for p in r["permission_ids"] if p]

    for p in profiles:
        uid = p["id"]
        role_obj = p.get("roles") or {}
        tenant_obj = p.get("tenants") or {}
        designation = p.get("designation") or role_obj.get("name") or None
        p["designation"] = designation
        p["role_name"] = designation
        p["tenant_name"] = tenant_obj.get("name") or None
        p["assigned_clients"] = client_assigns.get(uid, [])
        p["assigned_modules"] = module_assigns.get(uid, [])
        p["assigned_permissions"] = permission_assigns.get(uid)

    return {
        "status": "success",
        "total": len(profiles),
        "users": profiles
    }


@router.post("/invite")
def invite_user(
    req: InviteUserRequest,
    user: AuthUser = Depends(require_admin)
):
    """
    Super Admin / Admin provisions a new team member.
    - Generates temporary password.
    - Sets must_change_password = TRUE.
    - Binds user to specified clients, sites, and modules.
    - Sends Welcome Email with credentials via Resend.
    """
    supabase = get_supabase()

    # Determine tenant
    if req.account_tier == "developer":
        target_tenant_id = None
    elif user.is_developer:
        target_tenant_id = req.target_tenant_id or settings.DEFAULT_TENANT_ID
    else:
        target_tenant_id = user.tenant_id or settings.DEFAULT_TENANT_ID

    if req.account_tier != "developer" and not target_tenant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A valid tenant_id is required to provision a user."
        )

    # Permission check: enforce 4-tier hierarchy
    _validate_tier_assignment(user, req.account_tier)

    # Validate client_ids and site_ids belong to target_tenant_id before creating user
    site_map = _validate_tenant_clients_and_sites(
        supabase,
        target_tenant_id,
        req.client_ids,
        req.site_ids,
    )

    # Determine designation (stored on profiles.designation)
    designation = (req.designation or req.role_name or "").strip() or None

    # 1. Generate secure temporary password
    temp_password = generate_temp_password(12)

    # 2. Create user in Supabase Auth via Admin API
    try:
        auth_resp = supabase.auth.admin.create_user({
            "email": req.email,
            "password": temp_password,
            "email_confirm": True,
            "app_metadata": {
                "tenant_id": target_tenant_id,
                "account_tier": req.account_tier
            },
            "user_metadata": {
                "full_name": req.full_name,
                "phone": req.phone or "",
                "tenant_id": target_tenant_id,
                "account_tier": req.account_tier
            }
        })
        new_auth_user = auth_resp.user
        new_user_id = str(new_auth_user.id)
    except Exception as e:
        err_msg = str(e)
        if "already registered" in err_msg.lower() or "unique" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"User with email '{req.email}' is already registered."
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create user account: {err_msg}"
        )

    # 3. Resolve canonical primary_role_id (one of the 4 fixed roles)
    role_id = _resolve_canonical_role_id(supabase, req.account_tier, target_tenant_id)

    # 4. Ensure profile in public.profiles with designation & must_change_password = True
    try:
        supabase.table("profiles").upsert({
            "id": new_user_id,
            "tenant_id": target_tenant_id,
            "email": req.email,
            "full_name": req.full_name,
            "phone": req.phone or "",
            "account_tier": req.account_tier,
            "primary_role_id": role_id,
            "designation": designation,
            "must_change_password": True,
            "status": "active"
        }).execute()
    except Exception as e:
        try:
            supabase.auth.admin.delete_user(new_user_id)
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to provision user profile: {str(e)}"
        )

    # 4. Save Client Assignments
    if req.client_ids:
        client_records = [
            {
                "tenant_id": target_tenant_id,
                "user_id": new_user_id,
                "client_id": cid,
                "assigned_by": user.id,
                "status": "active"
            }
            for cid in req.client_ids
        ]
        try:
            supabase.table("user_client_assignments").upsert(
                client_records, on_conflict="tenant_id, user_id, client_id"
            ).execute()
        except Exception as e:
            print(f"Warning: Failed to insert client assignments: {e}")

    # 5. Save Site Assignments (if provided)
    if req.site_ids:
        site_records = [
            {
                "tenant_id": target_tenant_id,
                "user_id": new_user_id,
                "client_id": site_map[sid],
                "site_id": sid,
                "assigned_by": user.id,
                "status": "active"
            }
            for sid in req.site_ids if sid in site_map
        ]
        if site_records:
            try:
                supabase.table("user_site_assignments").upsert(
                    site_records, on_conflict="tenant_id, user_id, site_id"
                ).execute()
            except Exception as e:
                print(f"Warning: Failed to insert site assignments: {e}")

    # 6. Save Module & Sub-Module Assignments (single JSONB row per user)
    if req.modules is not None or req.permissions is not None:
        clean_modules = list(dict.fromkeys(mid.strip() for mid in (req.modules or []) if mid and mid.strip()))
        clean_permissions = (
            list(dict.fromkeys(pid.strip() for pid in req.permissions if pid and pid.strip()))
            if req.permissions is not None
            else None
        )
        row_payload: Dict[str, Any] = {
            "tenant_id": target_tenant_id,
            "user_id": new_user_id,
            "module_ids": clean_modules,
            "assigned_by": user.id,
        }
        if clean_permissions is not None:
            row_payload["permission_ids"] = clean_permissions
        try:
            supabase.table("user_module_assignments").upsert(
                row_payload,
                on_conflict="tenant_id, user_id",
            ).execute()
        except Exception as e:
            print(f"Warning: Failed to insert module assignments: {e}")

    # 7. Fetch tenant organization name & welcome sender settings when provisioned under a tenant
    tenant_name: Optional[str] = None
    welcome_from_email: Optional[str] = None
    welcome_from_name: Optional[str] = None
    if target_tenant_id:
        try:
            t_resp = supabase.table("tenants").select("name").eq("id", target_tenant_id).execute()
            if t_resp.data:
                tenant_name = t_resp.data[0].get("name") or None
        except Exception:
            pass
        try:
            es_resp = (
                supabase.table("offer_email_settings")
                .select("welcome_from_email, welcome_from_name, is_active")
                .eq("tenant_id", target_tenant_id)
                .limit(1)
                .execute()
            )
            if es_resp.data:
                es_row = es_resp.data[0]
                if es_row.get("is_active", True) and es_row.get("welcome_from_email"):
                    welcome_from_email = es_row.get("welcome_from_email")
                    welcome_from_name = es_row.get("welcome_from_name")
        except Exception:
            pass

    effective_role_name = (req.role_name or "").strip() or TIER_TO_ROLE_NAME.get(req.account_tier, "Team Member")

    # 8. Send Welcome Email
    EmailService.send_welcome_email(
        to_email=req.email,
        full_name=req.full_name,
        temporary_password=temp_password,
        organization_name=tenant_name,
        role_name=effective_role_name,
        assigned_modules=req.modules,
        from_email=welcome_from_email,
        from_name=welcome_from_name,
    )

    return {
        "status": "success",
        "message": f"User {req.email} successfully provisioned.",
        "user_id": new_user_id,
        "email": req.email,
        "temporary_password": temp_password,  # Returned so Admin can view/copy directly
        "must_change_password": True,
        "modules": req.modules
    }


@router.post("/change-password")
def change_user_password(
    req: ChangePasswordRequest,
    user: AuthUser = Depends(get_current_user)
):
    """
    Updates the authenticated user's password and removes the must_change_password requirement.
    """
    if len(req.new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 6 characters long."
        )

    supabase = get_supabase()

    # Update password in Supabase Auth via Admin API
    try:
        supabase.auth.admin.update_user_by_id(
            user.id,
            {"password": req.new_password}
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to update password: {str(e)}"
        )

    # Clear must_change_password flag
    try:
        supabase.table("profiles").update({
            "must_change_password": False
        }).eq("id", user.id).execute()
    except Exception as e:
        print(f"Warning: Failed to reset must_change_password flag: {e}")

    return {
        "status": "success",
        "message": "Password changed successfully. Your account is now fully active."
    }


@router.post("/forgot-password")
def forgot_password(req: ForgotPasswordRequest):
    """
    Generates a Supabase recovery token via Admin API and sends the reset link
    using the platform's Resend email service (settings.RESEND_FROM_EMAIL + settings.FRONTEND_URL)
    instead of Supabase Auth's built-in mailer.
    """
    target_email = (req.email or "").strip().lower()
    if not target_email or "@" not in target_email or "\r" in target_email or "\n" in target_email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a valid work email address.",
        )

    frontend_url = (settings.FRONTEND_URL or "https://sparq.workfloww.ai").strip().rstrip("/")
    supabase = get_supabase()

    try:
        link_res = supabase.auth.admin.generate_link(
            {
                "type": "recovery",
                "email": target_email,
                "options": {"redirect_to": f"{frontend_url}/login"},
            }
        )
    except Exception as e:
        print(f"Password reset link generation skipped/failed for {target_email}: {e}")
        return {
            "status": "success",
            "message": "If an account exists for that email, a password reset link has been sent.",
        }

    props = getattr(link_res, "properties", None)
    hashed_token = getattr(props, "hashed_token", None) if props else None
    action_link = getattr(props, "action_link", None) if props else None

    if hashed_token:
        reset_url = f"{frontend_url}/login?token_hash={urllib.parse.quote(hashed_token)}&type=recovery"
    elif action_link:
        reset_url = action_link
    else:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to generate password reset link.",
        )

    full_name: Optional[str] = None
    try:
        prof = supabase.table("profiles").select("full_name").eq("email", target_email).limit(1).execute()
        if prof.data:
            full_name = prof.data[0].get("full_name")
    except Exception:
        pass

    sent = EmailService.send_password_reset_email(
        to_email=target_email,
        reset_url=reset_url,
        full_name=full_name,
    )
    if not sent:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to send password reset email. Please try again.",
        )

    return {
        "status": "success",
        "message": "If an account exists for that email, a password reset link has been sent.",
    }


@router.get("/tenants")
def list_all_tenants(user: AuthUser = Depends(get_current_user)):
    """Lists available tenants. Developers see all tenants; standard users see their assigned tenant."""
    supabase = get_supabase()
    if user.is_developer:
        try:
            raw_tenants = supabase.table("tenants").select("id, name, slug, billing_tier, status, settings").order("created_at").execute().data or []
            tenants = [
                {
                    "id": t["id"],
                    "name": t["name"],
                    "slug": t.get("slug"),
                    "billing_tier": t.get("billing_tier", "standard"),
                    "status": t.get("status", "active"),
                    "logo_url": (t.get("settings") or {}).get("logo_url"),
                }
                for t in raw_tenants
            ]
        except Exception:
            tenants = []
        if not tenants:
            tenants = [
                {
                    "id": settings.DEFAULT_TENANT_ID,
                    "name": "AT BiZ Workforce Solutions Ltd.",
                    "slug": "atbiz-workforce",
                    "billing_tier": "enterprise",
                    "status": "active",
                    "logo_url": None,
                }
            ]
        return {"status": "success", "tenants": tenants}
    else:
        return {
            "status": "success",
            "tenants": [
                {
                    "id": user.tenant_id or settings.DEFAULT_TENANT_ID,
                    "name": user.tenant_name or "AT BiZ Workforce Solutions Ltd.",
                    "logo_url": user.tenant_logo_url,
                }
            ]
        }


@router.post("/tenants")
def create_tenant(
    req: CreateTenantRequest,
    user: AuthUser = Depends(require_developer)
):
    """Creates a new tenant organization and seeds its 3 tenant-level canonical roles. Developer only."""
    supabase = get_supabase()
    clean_slug = req.slug.strip().lower()
    clean_name = req.name.strip()
    if not clean_slug or not clean_name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tenant name and slug are required."
        )

    tenant = None
    try:
        res = supabase.rpc("create_tenant_with_roles", {
            "p_name": clean_name,
            "p_slug": clean_slug,
            "p_billing_tier": req.billing_tier,
        }).execute()
        if res.data:
            tenant = res.data[0] if isinstance(res.data, list) else res.data
    except Exception as e:
        err_msg = str(e)
        if "unique" in err_msg.lower() or "duplicate" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"A tenant with slug '{clean_slug}' already exists."
            )
        # Fallback if create_tenant_with_roles RPC is not deployed
        try:
            t_insert = supabase.table("tenants").insert({
                "name": clean_name,
                "slug": clean_slug,
                "billing_tier": req.billing_tier,
                "status": "active",
                "settings": {"logo_url": req.logo_url} if req.logo_url else {},
            }).execute()
            if t_insert.data:
                tenant = t_insert.data[0]
                t_id = tenant["id"]
                supabase.table("roles").insert([
                    {"tenant_id": t_id, "name": "Tenant Super Admin", "description": "Full tenant control", "is_system_default": True},
                    {"tenant_id": t_id, "name": "Tenant Admin", "description": "Operational management", "is_system_default": True},
                    {"tenant_id": t_id, "name": "User", "description": "Standard user", "is_system_default": True},
                ]).execute()
        except Exception as fallback_err:
            fb_msg = str(fallback_err)
            if "unique" in fb_msg.lower() or "duplicate" in fb_msg.lower():
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"A tenant with slug '{clean_slug}' already exists."
                )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to create tenant: {fb_msg}"
            )

    if not tenant:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create tenant."
        )

    if req.logo_url and not (tenant.get("settings") or {}).get("logo_url"):
        try:
            new_settings = dict(tenant.get("settings") or {})
            new_settings["logo_url"] = req.logo_url
            supabase.table("tenants").update({"settings": new_settings}).eq("id", tenant["id"]).execute()
            tenant["settings"] = new_settings
        except Exception:
            pass

    tenant["logo_url"] = (tenant.get("settings") or {}).get("logo_url")
    return {"status": "success", "tenant": tenant}


@router.post("/tenants/{tenant_id}/logo")
async def upload_tenant_logo(
    tenant_id: str,
    file: UploadFile = File(...),
    user: AuthUser = Depends(require_developer),
):
    """Uploads or updates a tenant's logo image in tenants.settings.logo_url. Developer only."""
    supabase = get_supabase()

    t_res = supabase.table("tenants").select("id, settings").eq("id", tenant_id).execute()
    if not t_res.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")

    content_type = (file.content_type or "").lower()
    allowed = {"image/png", "image/jpeg", "image/jpg", "image/webp", "image/svg+xml"}
    if content_type not in allowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image format. Please upload PNG, JPG, WEBP, or SVG."
        )

    raw_bytes = await file.read()
    if not raw_bytes or len(raw_bytes) > 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Logo file must be non-empty and under 1MB."
        )

    logo_url: Optional[str] = None
    ext = "png"
    if "jpeg" in content_type or "jpg" in content_type:
        ext = "jpg"
    elif "webp" in content_type:
        ext = "webp"
    elif "svg" in content_type:
        ext = "svg"

    storage_path = f"{tenant_id}/logo_{uuid.uuid4().hex[:8]}.{ext}"
    bucket_name = "tenant-logos"
    try:
        try:
            supabase.storage.create_bucket(bucket_name, options={"public": True})
        except Exception:
            pass
        supabase.storage.from_(bucket_name).upload(
            path=storage_path,
            file=raw_bytes,
            file_options={"content-type": content_type, "upsert": "true"},
        )
        logo_url = supabase.storage.from_(bucket_name).get_public_url(storage_path)
    except Exception as storage_err:
        print(f"[Tenant Logo] Storage upload fallback to data URL: {storage_err}")
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        logo_url = f"data:{content_type};base64,{b64}"

    existing_settings = dict(t_res.data[0].get("settings") or {})
    existing_settings["logo_url"] = logo_url
    supabase.table("tenants").update({"settings": existing_settings}).eq("id", tenant_id).execute()

    return {"status": "success", "tenant_id": tenant_id, "logo_url": logo_url}


@router.patch("/{target_user_id}/permissions")
def update_user_permissions(
    target_user_id: str,
    req: UpdateUserPermissionsRequest,
    user: AuthUser = Depends(require_admin)
):
    """
    Updates a user's permissions, role, assigned clients, and assigned modules.
    Only Admins and Developers can update permissions.
    """
    supabase = get_supabase()

    # 1. Fetch target user's current profile to verify tenant boundary
    target_prof_res = supabase.table("profiles").select("*").eq("id", target_user_id).execute()
    if not target_prof_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User with ID '{target_user_id}' not found."
        )
    target_prof = target_prof_res.data[0]
    target_tenant_id = target_prof.get("tenant_id") or user.tenant_id or settings.DEFAULT_TENANT_ID

    # Enforce tenant isolation: Tenant Admins cannot edit users outside their own tenant
    if not user.is_developer and user.tenant_id and target_prof.get("tenant_id") != user.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot modify users from another tenant."
        )

    # Permission check: enforce 4-tier hierarchy against both existing and requested tiers
    existing_tier = target_prof.get("account_tier") or "tenant_user"
    _validate_tier_assignment(user, existing_tier)
    if req.account_tier:
        _validate_tier_assignment(user, req.account_tier)

    # Validate client_ids and site_ids belong to target_tenant_id before mutating assignments
    site_map = _validate_tenant_clients_and_sites(
        supabase,
        target_tenant_id,
        req.client_ids,
        req.site_ids,
    )

    # 2. Update profiles table
    profile_updates: Dict[str, Any] = {}
    if req.account_tier:
        profile_updates["account_tier"] = req.account_tier
        canonical_role_id = _resolve_canonical_role_id(supabase, req.account_tier, target_tenant_id)
        if canonical_role_id:
            profile_updates["primary_role_id"] = canonical_role_id

    designation_input = req.designation if req.designation is not None else req.role_name
    if designation_input is not None:
        profile_updates["designation"] = designation_input.strip() or None

    if profile_updates:
        supabase.table("profiles").update(profile_updates).eq("id", target_user_id).execute()

    # 3. Update Module & Sub-Module Assignments (single JSONB row per user)
    if req.modules is not None or req.permissions is not None:
        row_payload: Dict[str, Any] = {
            "tenant_id": target_tenant_id,
            "user_id": target_user_id,
            "assigned_by": user.id,
        }
        if req.modules is not None:
            row_payload["module_ids"] = list(
                dict.fromkeys(mid.strip() for mid in req.modules if mid and mid.strip())
            )
        if req.permissions is not None:
            row_payload["permission_ids"] = list(
                dict.fromkeys(pid.strip() for pid in req.permissions if pid and pid.strip())
            )
        try:
            supabase.table("user_module_assignments").upsert(
                row_payload,
                on_conflict="tenant_id, user_id",
            ).execute()
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to update module and permission assignments: {e}",
            )

    # 4. Update Client Assignments
    if req.client_ids is not None:
        try:
            supabase.table("user_client_assignments").delete().eq("user_id", target_user_id).execute()
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to clear previous client assignments: {e}",
            )

        if req.client_ids:
            client_records = [
                {
                    "tenant_id": target_tenant_id,
                    "user_id": target_user_id,
                    "client_id": cid,
                    "assigned_by": user.id,
                    "status": "active"
                }
                for cid in req.client_ids
            ]
            try:
                supabase.table("user_client_assignments").upsert(
                    client_records, on_conflict="tenant_id, user_id, client_id"
                ).execute()
            except Exception as e:
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to update client assignments: {e}",
                )

    # 5. Update Site Assignments
    if req.site_ids is not None:
        try:
            supabase.table("user_site_assignments").delete().eq("user_id", target_user_id).execute()
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to clear previous site assignments: {e}",
            )

        if req.site_ids:
            site_records = [
                {
                    "tenant_id": target_tenant_id,
                    "user_id": target_user_id,
                    "client_id": site_map[sid],
                    "site_id": sid,
                    "assigned_by": user.id,
                    "status": "active"
                }
                for sid in req.site_ids if sid in site_map
            ]
            if site_records:
                try:
                    supabase.table("user_site_assignments").upsert(
                        site_records, on_conflict="tenant_id, user_id, site_id"
                    ).execute()
                except Exception as e:
                    raise HTTPException(
                        status_code=500,
                        detail=f"Failed to update site assignments: {e}",
                    )

    invalidate_auth_cache(user_id=target_user_id)

    return {
        "status": "success",
        "message": f"Permissions updated successfully for user {target_user_id}",
        "user_id": target_user_id,
        "modules": req.modules,
        "permissions": req.permissions,
        "client_ids": req.client_ids,
        "site_ids": req.site_ids,
        "account_tier": req.account_tier,
        "role_name": req.role_name
    }


class UpdateRolePermissionsRequest(BaseModel):
    permission_ids: List[str]
    tenant_id: Optional[str] = None


@router.get("/roles/defaults")
def get_tenant_role_permission_defaults(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin),
):
    """
    Returns permission_ids grouped by account_tier ('tenant_user', 'tenant_admin',
    'tenant_super_admin') for the active tenant so the Add User form only shows
    sub-modules allowed by the selected role.
    """
    target_tenant_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    roles_res = (
        supabase.table("roles")
        .select("id, name")
        .eq("tenant_id", target_tenant_id)
        .execute()
    )
    role_id_to_tier: Dict[str, str] = {}
    name_to_tier = {
        "Tenant Super Admin": "tenant_super_admin",
        "Tenant Admin": "tenant_admin",
        "User": "tenant_user",
    }
    for r in roles_res.data or []:
        tier = name_to_tier.get(r.get("name", ""))
        if tier and r.get("id"):
            role_id_to_tier[r["id"]] = tier

    rp_res = (
        supabase.table("role_permissions")
        .select("role_id, permission_id")
        .eq("tenant_id", target_tenant_id)
        .execute()
    )
    grouped: Dict[str, List[str]] = {
        "tenant_user": [],
        "tenant_admin": [],
        "tenant_super_admin": [],
    }
    for row in rp_res.data or []:
        tier = role_id_to_tier.get(row.get("role_id", ""))
        pid = row.get("permission_id")
        if tier and pid and pid not in grouped[tier]:
            grouped[tier].append(pid)

    return {
        "status": "success",
        "tenant_id": target_tenant_id,
        "role_permissions": grouped,
    }


@router.get("/roles/permissions")
def get_role_permissions_matrix(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_developer),
):
    """
    Returns the tenant's roles, all granular permissions, and current role_permissions mappings.
    Restricted to Developers only.
    """
    target_tenant_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    roles_res = (
        supabase.table("roles")
        .select("id, name, description, is_system_default")
        .eq("tenant_id", target_tenant_id)
        .execute()
    )
    roles_data = roles_res.data or []

    perms_res = (
        supabase.table("permissions")
        .select("id, module_id, action, description")
        .order("module_id")
        .execute()
    )
    perms_data = perms_res.data or []

    modules_res = (
        supabase.table("modules")
        .select("id, name, sort_order")
        .order("sort_order")
        .execute()
    )
    modules_data = modules_res.data or []

    rp_res = (
        supabase.table("role_permissions")
        .select("role_id, permission_id")
        .eq("tenant_id", target_tenant_id)
        .execute()
    )
    rp_map: Dict[str, List[str]] = {}
    for row in rp_res.data or []:
        rid = row.get("role_id")
        pid = row.get("permission_id")
        if rid and pid:
            rp_map.setdefault(rid, []).append(pid)

    role_order = {"Tenant Super Admin": 0, "Tenant Admin": 1, "User": 2}
    roles_out = sorted(
        [
            {
                **r,
                "permission_ids": sorted(rp_map.get(r["id"], [])),
            }
            for r in roles_data
        ],
        key=lambda r: role_order.get(r.get("name", ""), 99),
    )

    return {
        "status": "success",
        "tenant_id": target_tenant_id,
        "roles": roles_out,
        "permissions": perms_data,
        "modules": modules_data,
    }


@router.put("/roles/{role_id}/permissions")
def update_role_permissions(
    role_id: str,
    req: UpdateRolePermissionsRequest,
    user: AuthUser = Depends(require_developer),
):
    """
    Replaces the granted permission_ids for a role within the target tenant.
    Restricted to Developers only.
    """
    target_tenant_id = resolve_tenant_id(user, req.tenant_id)
    supabase = get_supabase()

    role_res = (
        supabase.table("roles")
        .select("id, name, tenant_id")
        .eq("id", role_id)
        .eq("tenant_id", target_tenant_id)
        .limit(1)
        .execute()
    )
    if not role_res.data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Role not found for this tenant.",
        )

    role_row = role_res.data[0]
    if role_row.get("name") == "Tenant Super Admin":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tenant Super Admin always retains all permissions.",
        )

    requested_ids = sorted({pid.strip() for pid in req.permission_ids if pid and pid.strip()})
    if requested_ids:
        valid_res = (
            supabase.table("permissions")
            .select("id")
            .in_("id", requested_ids)
            .execute()
        )
        valid_ids = {r["id"] for r in (valid_res.data or [])}
        invalid_ids = [pid for pid in requested_ids if pid not in valid_ids]
        if invalid_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown permission IDs: {', '.join(invalid_ids)}",
            )

    supabase.table("role_permissions").delete().eq("tenant_id", target_tenant_id).eq("role_id", role_id).execute()

    if requested_ids:
        rows = [
            {
                "tenant_id": target_tenant_id,
                "role_id": role_id,
                "permission_id": pid,
            }
            for pid in requested_ids
        ]
        supabase.table("role_permissions").insert(rows).execute()

    invalidate_auth_cache(tenant_id=target_tenant_id)

    return {
        "status": "success",
        "message": f"Updated permissions for role '{role_row.get('name')}'.",
        "role_id": role_id,
        "permission_ids": requested_ids,
    }


class TenantWhatsAppSettingsUpdate(BaseModel):
    dovesoft_api_key: Optional[str] = None
    dovesoft_waba_number: Optional[str] = None
    dovesoft_screening_template_name: Optional[str] = None
    dovesoft_screening_template_language: Optional[str] = None
    auto_notify_on_resume_sync: Optional[bool] = None
    clear_dovesoft_api_key: bool = False
    clear_screening_template_name: bool = False


def _authorize_tenant_settings_access(user: AuthUser, tenant_id: str) -> str:
    """Allow Developers for any tenant, or Tenant Super Admin / Admin for their own tenant."""
    if user.is_developer:
        return tenant_id
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin or Developer privileges required to manage tenant WhatsApp settings.",
        )
    if (user.tenant_id or "") != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only manage WhatsApp settings for your own tenant.",
        )
    return tenant_id


def _format_whatsapp_settings_response(tenant_id: str, tenant_settings: Dict[str, Any]) -> Dict[str, Any]:
    raw_key = tenant_settings.get("dovesoft_api_key")
    raw_template = tenant_settings.get("dovesoft_screening_template_name")
    waba = "".join(ch for ch in str(tenant_settings.get("dovesoft_waba_number") or "") if ch.isdigit()) or None
    plain_key = decrypt_secret(raw_key)
    plain_template = decrypt_secret(raw_template)
    return {
        "tenant_id": tenant_id,
        "configured": bool(plain_key and waba and plain_template),
        "auto_notify_on_resume_sync": bool(tenant_settings.get("auto_notify_on_resume_sync", False)),
        "dovesoft_waba_number": waba,
        "has_dovesoft_api_key": bool(plain_key),
        "dovesoft_api_key_masked": mask_secret(raw_key),
        "has_screening_template_name": bool(plain_template),
        "dovesoft_screening_template_name_masked": mask_secret(raw_template),
        "dovesoft_screening_template_language": (
            str(tenant_settings.get("dovesoft_screening_template_language") or "en").strip() or "en"
        ),
    }


@router.get("/tenants/{tenant_id}/whatsapp-settings")
def get_tenant_whatsapp_settings(
    tenant_id: str,
    user: AuthUser = Depends(get_current_user),
):
    """Return masked per-tenant Dovesoft WhatsApp settings from tenants.settings."""
    _authorize_tenant_settings_access(user, tenant_id)
    supabase = get_supabase()
    t_res = supabase.table("tenants").select("id, settings").eq("id", tenant_id).execute()
    if not t_res.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")
    t_settings = t_res.data[0].get("settings") or {}
    return {
        "status": "success",
        "whatsapp_settings": _format_whatsapp_settings_response(tenant_id, t_settings),
    }


@router.put("/tenants/{tenant_id}/whatsapp-settings")
def update_tenant_whatsapp_settings(
    tenant_id: str,
    req: TenantWhatsAppSettingsUpdate,
    user: AuthUser = Depends(get_current_user),
):
    """Encrypt and store per-tenant Dovesoft API key, WABA number, and template config in tenants.settings."""
    _authorize_tenant_settings_access(user, tenant_id)
    supabase = get_supabase()
    t_res = supabase.table("tenants").select("id, settings").eq("id", tenant_id).execute()
    if not t_res.data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found.")

    new_settings = dict(t_res.data[0].get("settings") or {})

    if req.clear_dovesoft_api_key:
        new_settings.pop("dovesoft_api_key", None)
    elif req.dovesoft_api_key is not None and req.dovesoft_api_key.strip():
        new_settings["dovesoft_api_key"] = encrypt_secret(req.dovesoft_api_key)

    if req.dovesoft_waba_number is not None:
        cleaned_waba = "".join(ch for ch in req.dovesoft_waba_number if ch.isdigit())
        if cleaned_waba:
            new_settings["dovesoft_waba_number"] = cleaned_waba
        else:
            new_settings.pop("dovesoft_waba_number", None)

    if req.clear_screening_template_name:
        new_settings.pop("dovesoft_screening_template_name", None)
    elif req.dovesoft_screening_template_name is not None and req.dovesoft_screening_template_name.strip():
        new_settings["dovesoft_screening_template_name"] = encrypt_secret(req.dovesoft_screening_template_name)

    if req.dovesoft_screening_template_language is not None:
        lang = req.dovesoft_screening_template_language.strip() or "en"
        new_settings["dovesoft_screening_template_language"] = lang

    if req.auto_notify_on_resume_sync is not None:
        new_settings["auto_notify_on_resume_sync"] = bool(req.auto_notify_on_resume_sync)

    supabase.table("tenants").update({"settings": new_settings}).eq("id", tenant_id).execute()
    return {
        "status": "success",
        "message": "Tenant WhatsApp settings updated.",
        "whatsapp_settings": _format_whatsapp_settings_response(tenant_id, new_settings),
    }
