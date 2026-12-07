import os
from fastapi import Header, HTTPException, status, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from typing import Optional, List, Dict, Any
from pydantic import BaseModel
from app.database import get_supabase
from app.config import settings

class AuthUser(BaseModel):
    id: str
    email: str
    full_name: str
    tenant_id: Optional[str]
    tenant_name: Optional[str] = None
    tenant_logo_url: Optional[str] = None
    account_tier: str  # 'developer', 'tenant_super_admin', 'tenant_admin', 'tenant_user'
    role_name: Optional[str] = None
    designation: Optional[str] = None
    must_change_password: bool = False
    assigned_client_ids: List[str] = []
    assigned_site_ids: List[str] = []
    assigned_modules: List[str] = []

    @property
    def is_developer(self) -> bool:
        return self.account_tier == "developer"

    @property
    def is_super_admin(self) -> bool:
        return self.account_tier in ("developer", "tenant_super_admin")

    @property
    def is_admin(self) -> bool:
        return self.account_tier in ("developer", "tenant_super_admin", "tenant_admin")

    def can_access_client(self, client_id: str) -> bool:
        if self.is_admin:
            return True
        return client_id in self.assigned_client_ids

    def can_access_site(self, site_id: Optional[str], client_id: Optional[str] = None) -> bool:
        if self.is_admin:
            return True
        if client_id and client_id in self.assigned_client_ids:
            return True
        if site_id and site_id in self.assigned_site_ids:
            return True
        return False

    def can_access_module(self, module_id: str) -> bool:
        if self.is_admin:
            return True
        return module_id in self.assigned_modules


def resolve_tenant_id(user: AuthUser, requested_tenant_id: Optional[str] = None) -> str:
    """
    Resolve the active tenant ID from the authenticated user.
    Only platform developers may override tenant_id via request parameters.
    """
    if user.is_developer and requested_tenant_id:
        return requested_tenant_id
    if user.tenant_id:
        return user.tenant_id
    if user.is_developer:
        return settings.DEFAULT_TENANT_ID
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No tenant context associated with user."
    )


bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    authorization: Optional[str] = Header(None),
    x_tenant_id: Optional[str] = Header(None, alias="X-Tenant-Id"),
) -> AuthUser:
    """
    Validates Supabase Bearer JWT.
    Resolves caller profile, tenant context, client assignments, and module access.
    """
    supabase = get_supabase()

    token: Optional[str] = None
    if credentials and credentials.scheme.lower() == "bearer" and credentials.credentials.strip():
        token = credentials.credentials.strip()
    elif authorization and authorization.startswith("Bearer "):
        token = authorization.split("Bearer ", 1)[1].strip()

    if token is not None or (authorization and authorization.startswith("Bearer ")):
        if not token:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid Authorization header",
                headers={"WWW-Authenticate": "Bearer"},
            )
        try:
            user_resp = supabase.auth.get_user(token)
            if not user_resp or not user_resp.user:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Invalid or expired session token"
                )
            
            user_id = str(user_resp.user.id)
            user_email = str(user_resp.user.email)

            # Query profile
            prof_resp = supabase.table("profiles").select("*").eq("id", user_id).execute()
            profiles = prof_resp.data or []
            if not profiles:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="User profile not provisioned in database"
                )
            prof = profiles[0]

            if prof.get("status") == "suspended":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is suspended. Please contact your administrator."
                )

            tenant_id = prof.get("tenant_id")
            tier = prof.get("account_tier", "tenant_user")
            tenant_name = None
            tenant_logo_url = None

            lookup_tenant_id = (
                (x_tenant_id.strip() if (tier == "developer" and x_tenant_id and x_tenant_id.strip()) else None)
                or tenant_id
                or (settings.DEFAULT_TENANT_ID if tier == "developer" else None)
            )
            if lookup_tenant_id:
                t_resp = supabase.table("tenants").select("id, name, settings").eq("id", lookup_tenant_id).execute()
                if t_resp.data:
                    if tier == "developer":
                        tenant_id = t_resp.data[0].get("id")
                    tenant_name = t_resp.data[0].get("name")
                    t_settings = t_resp.data[0].get("settings") or {}
                    tenant_logo_url = t_settings.get("logo_url")

            # Fetch assignments if not admin
            client_ids = []
            site_ids = []
            modules = []

            if tier not in ("developer", "tenant_super_admin"):
                # Clients
                c_resp = supabase.table("user_client_assignments").select("client_id").eq("user_id", user_id).eq("status", "active").execute()
                client_ids = [r["client_id"] for r in (c_resp.data or [])]

                # Sites
                s_resp = supabase.table("user_site_assignments").select("site_id").eq("user_id", user_id).eq("status", "active").execute()
                site_ids = [r["site_id"] for r in (s_resp.data or [])]

                # Modules
                m_resp = supabase.table("user_module_assignments").select("module_id").eq("user_id", user_id).execute()
                modules = [r["module_id"] for r in (m_resp.data or [])]

            return AuthUser(
                id=user_id,
                email=user_email,
                full_name=prof.get("full_name") or user_email.split("@")[0],
                tenant_id=tenant_id,
                tenant_name=tenant_name,
                tenant_logo_url=tenant_logo_url,
                account_tier=tier,
                role_name=prof.get("designation"),
                designation=prof.get("designation"),
                must_change_password=prof.get("must_change_password", False),
                assigned_client_ids=client_ids,
                assigned_site_ids=site_ids,
                assigned_modules=modules
            )

        except HTTPException:
            raise
        except Exception as e:
            err_lower = str(e).lower()
            print(f"[Auth Warning] JWT verification failed: {type(e).__name__}")
            detail = (
                "Session expired: please sign in again and retry."
                if "expired" in err_lower
                else "Invalid or expired session token"
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=detail,
                headers={"WWW-Authenticate": "Bearer"},
            )

    # Only allow unauthenticated local dev fallback when explicitly opted in
    if (
        os.getenv("ENVIRONMENT", "").strip().lower() == "local"
        and os.getenv("ALLOW_INSECURE_LOCAL_AUTH", "").strip().lower() == "true"
    ):
        return AuthUser(
            id="00000000-0000-0000-0000-000000000001",
            email="admin@atbiz.com",
            full_name="Local Administrator",
            tenant_id=settings.DEFAULT_TENANT_ID,
            tenant_name="AT BiZ Workforce Solutions Ltd.",
            account_tier="tenant_super_admin",
            must_change_password=False,
            assigned_client_ids=[],
            assigned_site_ids=[],
            assigned_modules=["resume_desk", "pipeline", "attendance", "onboarding", "employees", "mis"]
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing or invalid Authorization header"
    )


def require_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Administrator privileges required."
        )
    return user


def require_super_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_super_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Tenant Super Admin or Developer privileges required."
        )
    return user


def require_developer(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Cross-tenant Developer privileges required."
        )
    return user
