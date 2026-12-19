import asyncio
import os
import time
import uuid
import jwt
from jwt import PyJWKClient
from fastapi import Header, HTTPException, status, Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from typing import Optional, List, Dict, Any, Tuple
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
    primary_role_id: Optional[str] = None
    role_name: Optional[str] = None
    designation: Optional[str] = None
    must_change_password: bool = False
    assigned_client_ids: List[str] = []
    assigned_site_ids: List[str] = []
    assigned_modules: List[str] = []
    permissions: List[str] = []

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

    def has_permission(self, permission_id: str) -> bool:
        if self.is_super_admin:
            return True
        return permission_id in self.permissions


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

_JWKS_CLIENT: Optional[PyJWKClient] = None
# In-process bounded short-TTL cache keyed by (user_id, effective_requested_tenant_id)
_AUTH_CONTEXT_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_AUTH_CACHE_MAX_SIZE = 2048


def _normalize_tenant_uuid(raw_tenant_id: Optional[str]) -> str:
    """Return canonical UUID string if valid, otherwise empty string."""
    if not raw_tenant_id:
        return ""
    candidate = raw_tenant_id.strip()
    if not candidate:
        return ""
    try:
        return str(uuid.UUID(candidate))
    except ValueError:
        return ""


def _prune_auth_cache(now: float, ttl: int, max_size: int) -> None:
    """Evict expired entries and bound cache size to prevent unbounded memory growth."""
    if ttl <= 0:
        _AUTH_CONTEXT_CACHE.clear()
        return
    expired_keys = [k for k, (ts, _) in _AUTH_CONTEXT_CACHE.items() if (now - ts) >= ttl]
    for k in expired_keys:
        _AUTH_CONTEXT_CACHE.pop(k, None)
    if len(_AUTH_CONTEXT_CACHE) >= max_size:
        # Evict oldest entries first
        overflow = len(_AUTH_CONTEXT_CACHE) - max_size + 1
        oldest_keys = sorted(_AUTH_CONTEXT_CACHE.keys(), key=lambda k: _AUTH_CONTEXT_CACHE[k][0])[:overflow]
        for k in oldest_keys:
            _AUTH_CONTEXT_CACHE.pop(k, None)


def _get_jwks_client() -> Optional[PyJWKClient]:
    global _JWKS_CLIENT
    supabase_url = (settings.SUPABASE_URL or "").strip().rstrip("/")
    if not supabase_url:
        return None
    if _JWKS_CLIENT is None:
        _JWKS_CLIENT = PyJWKClient(
            f"{supabase_url}/auth/v1/.well-known/jwks.json",
            cache_keys=True,
            lifespan=3600,
        )
    return _JWKS_CLIENT


def invalidate_auth_cache(user_id: Optional[str] = None, tenant_id: Optional[str] = None) -> None:
    """Invalidate cached auth context for a user, a tenant, or all entries."""
    if user_id:
        keys = [k for k in _AUTH_CONTEXT_CACHE if k[0] == user_id]
        for k in keys:
            _AUTH_CONTEXT_CACHE.pop(k, None)
        return
    if tenant_id:
        keys = [
            k for k, (_, ctx) in _AUTH_CONTEXT_CACHE.items()
            if ctx.get("tenant_id") == tenant_id
        ]
        for k in keys:
            _AUTH_CONTEXT_CACHE.pop(k, None)
        return
    _AUTH_CONTEXT_CACHE.clear()


def _verify_jwt_locally(token: str) -> Optional[Dict[str, Any]]:
    """
    Verify Supabase JWT locally using SUPABASE_JWT_SECRET (HS256) or cached JWKS (RS256/ES256).
    Returns decoded claims dict on success, or None if local verification is not configured for this alg.
    Raises HTTPException(401) immediately on expired or invalid tokens.
    """
    try:
        header = jwt.get_unverified_header(token)
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    alg = str(header.get("alg") or "").upper()
    jwt_secret = (getattr(settings, "SUPABASE_JWT_SECRET", "") or "").strip()

    try:
        if alg.startswith("HS"):
            if not jwt_secret:
                return None
            return jwt.decode(
                token,
                jwt_secret,
                algorithms=[alg],
                audience="authenticated",
                options={"verify_exp": True},
            )
        if alg.startswith(("RS", "ES")):
            jwks_client = _get_jwks_client()
            if not jwks_client:
                return None
            try:
                signing_key = jwks_client.get_signing_key_from_jwt(token)
                return jwt.decode(
                    token,
                    signing_key.key,
                    algorithms=[alg],
                    audience="authenticated",
                    options={"verify_exp": True},
                )
            except jwt.ExpiredSignatureError:
                raise
            except jwt.InvalidSignatureError as sig_exc:
                unverified = jwt.decode(token, options={"verify_signature": False})
                print(
                    f"[Auth Warning] JWKS InvalidSignatureError: alg={alg}, "
                    f"token_iss={unverified.get('iss')}, backend_supabase_url={settings.SUPABASE_URL}"
                )
                raise sig_exc
            except Exception as jwks_exc:
                # Fall back to supabase.auth.get_user(token) if cryptography/JWKS is unavailable
                print(f"[Auth Warning] JWKS local verification skipped ({type(jwks_exc).__name__}: {jwks_exc}); falling back to Supabase auth.")
                return None
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired: please sign in again and retry.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return None


def _fetch_auth_context_sync(
    supabase: Any,
    user_id: str,
    user_email: str,
    requested_tenant_id: Optional[str],
) -> Dict[str, Any]:
    """
    Fetch user profile, tenant, assignments, and permissions in a single Postgres RPC call.
    Falls back to sequential table queries if the RPC migration is not yet applied.
    """
    try:
        rpc_res = supabase.rpc(
            "get_auth_user_context",
            {
                "p_user_id": user_id,
                "p_requested_tenant_id": requested_tenant_id or None,
            },
        ).execute()
        if rpc_res.data is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User profile not provisioned in database",
            )
        if isinstance(rpc_res.data, dict):
            return rpc_res.data
    except HTTPException:
        raise
    except Exception:
        pass

    prof_resp = supabase.table("profiles").select("*").eq("id", user_id).execute()
    profiles = prof_resp.data or []
    if not profiles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User profile not provisioned in database",
        )
    prof = profiles[0]

    tenant_id = prof.get("tenant_id")
    tier = prof.get("account_tier", "tenant_user")
    tenant_name = None
    tenant_logo_url = None

    lookup_tenant_id = (
        (requested_tenant_id if (tier == "developer" and requested_tenant_id) else None)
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

    if tier == "developer" and not tenant_id:
        fallback_t = (
            supabase.table("tenants")
            .select("id, name, settings")
            .order("created_at")
            .limit(1)
            .execute()
        )
        if fallback_t.data:
            tenant_id = fallback_t.data[0].get("id")
            tenant_name = fallback_t.data[0].get("name")
            t_settings = fallback_t.data[0].get("settings") or {}
            tenant_logo_url = t_settings.get("logo_url")

    client_ids: List[str] = []
    site_ids: List[str] = []
    modules: List[str] = []
    permissions: List[str] = []
    primary_role_id = prof.get("primary_role_id")

    if tier not in ("developer", "tenant_super_admin"):
        c_resp = supabase.table("user_client_assignments").select("client_id").eq("user_id", user_id).eq("status", "active").execute()
        client_ids = [r["client_id"] for r in (c_resp.data or [])]

        s_resp = supabase.table("user_site_assignments").select("site_id").eq("user_id", user_id).eq("status", "active").execute()
        site_ids = [r["site_id"] for r in (s_resp.data or [])]

        user_custom_permissions: Optional[List[str]] = None
        m_resp = supabase.table("user_module_assignments").select("module_ids, module_id, permission_ids").eq("user_id", user_id).execute()
        for r in m_resp.data or []:
            raw_mods = r.get("module_ids")
            if isinstance(raw_mods, list):
                for mid in raw_mods:
                    if mid and mid not in modules:
                        modules.append(mid)
            elif r.get("module_id"):
                mid = r["module_id"]
                if mid not in modules:
                    modules.append(mid)
            if r.get("permission_ids") is not None and isinstance(r.get("permission_ids"), list):
                user_custom_permissions = [p for p in r["permission_ids"] if p]

        if user_custom_permissions is not None:
            permissions = user_custom_permissions
        else:
            if not primary_role_id and tenant_id:
                expected_role_name = "Tenant Admin" if tier == "tenant_admin" else "User"
                r_resp = (
                    supabase.table("roles")
                    .select("id")
                    .eq("tenant_id", tenant_id)
                    .eq("name", expected_role_name)
                    .limit(1)
                    .execute()
                )
                if r_resp.data:
                    primary_role_id = r_resp.data[0].get("id")

            if primary_role_id and tenant_id:
                rp_resp = (
                    supabase.table("role_permissions")
                    .select("permission_id")
                    .eq("tenant_id", tenant_id)
                    .eq("role_id", primary_role_id)
                    .execute()
                )
                permissions = [
                    r["permission_id"]
                    for r in (rp_resp.data or [])
                    if r.get("permission_id")
                ]

    return {
        "id": user_id,
        "email": user_email,
        "full_name": prof.get("full_name") or user_email.split("@")[0],
        "status": prof.get("status"),
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "tenant_logo_url": tenant_logo_url,
        "account_tier": tier,
        "primary_role_id": primary_role_id,
        "designation": prof.get("designation"),
        "must_change_password": prof.get("must_change_password", False),
        "assigned_client_ids": client_ids,
        "assigned_site_ids": site_ids,
        "assigned_modules": modules,
        "permissions": permissions,
    }


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    authorization: Optional[str] = Header(None),
    x_tenant_id: Optional[str] = Header(None, alias="X-Tenant-Id"),
) -> AuthUser:
    """
    Validates Supabase Bearer JWT (locally when configured, without blocking network calls).
    Resolves caller profile, tenant context, client assignments, and module access via
    short-TTL cache or a single Postgres RPC call via asyncio.to_thread.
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
            claims = await asyncio.to_thread(_verify_jwt_locally, token)
            if claims is not None:
                user_id = str(claims.get("sub") or "")
                user_email = str(claims.get("email") or "")
                if not user_id:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid or expired session token",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
            else:
                user_resp = await asyncio.to_thread(supabase.auth.get_user, token)
                if not user_resp or not user_resp.user:
                    raise HTTPException(
                        status_code=status.HTTP_401_UNAUTHORIZED,
                        detail="Invalid or expired session token",
                    )
                user_id = str(user_resp.user.id)
                user_email = str(user_resp.user.email)

            req_tid = _normalize_tenant_uuid(x_tenant_id)
            ttl = max(0, int(getattr(settings, "AUTH_CACHE_TTL_SECONDS", 45)))
            max_size = max(1, int(getattr(settings, "AUTH_CACHE_MAX_SIZE", _AUTH_CACHE_MAX_SIZE)))
            now = time.monotonic()

            ctx: Optional[Dict[str, Any]] = None
            if ttl > 0:
                cached_entry = _AUTH_CONTEXT_CACHE.get((user_id, req_tid))
                if cached_entry and (now - cached_entry[0]) < ttl:
                    ctx = cached_entry[1]
                elif req_tid:
                    # Non-developers ignore tenant overrides; reuse their base cache entry if present
                    base_entry = _AUTH_CONTEXT_CACHE.get((user_id, ""))
                    if base_entry and (now - base_entry[0]) < ttl and base_entry[1].get("account_tier") != "developer":
                        ctx = base_entry[1]

            if ctx is None:
                ctx = await asyncio.to_thread(
                    _fetch_auth_context_sync,
                    supabase,
                    user_id,
                    user_email,
                    req_tid or None,
                )
                if ttl > 0:
                    _prune_auth_cache(now, ttl, max_size)
                    effective_tid = req_tid if ctx.get("account_tier") == "developer" else ""
                    _AUTH_CONTEXT_CACHE[(user_id, effective_tid)] = (now, ctx)

            if ctx.get("status") == "suspended":
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Account is suspended. Please contact your administrator.",
                )

            resolved_email = ctx.get("email") or user_email
            return AuthUser(
                id=str(user_id),
                email=str(resolved_email),
                full_name=str(ctx.get("full_name") or (resolved_email.split("@")[0] if resolved_email else "User")),
                tenant_id=str(ctx["tenant_id"]) if ctx.get("tenant_id") else None,
                tenant_name=ctx.get("tenant_name"),
                tenant_logo_url=ctx.get("tenant_logo_url"),
                account_tier=str(ctx.get("account_tier") or "tenant_user"),
                primary_role_id=str(ctx["primary_role_id"]) if ctx.get("primary_role_id") else None,
                role_name=ctx.get("designation"),
                designation=ctx.get("designation"),
                must_change_password=bool(ctx.get("must_change_password", False)),
                assigned_client_ids=[str(x) for x in (ctx.get("assigned_client_ids") or []) if x],
                assigned_site_ids=[str(x) for x in (ctx.get("assigned_site_ids") or []) if x],
                assigned_modules=[str(x) for x in (ctx.get("assigned_modules") or []) if x],
                permissions=[str(x) for x in (ctx.get("permissions") or []) if x],
            )

        except HTTPException:
            raise
        except Exception as e:
            err_lower = str(e).lower()
            print(f"[Auth Warning] JWT verification failed: {type(e).__name__}: {e} (backend_url={settings.SUPABASE_URL})")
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
            assigned_modules=["resume_desk", "pipeline", "employees", "sites", "attendance", "onboarding", "mis"]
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


def require_permission(permission_id: str):
    """FastAPI dependency enforcing a granular permission from role_permissions."""
    def _checker(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if not user.has_permission(permission_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: '{permission_id}' permission required.",
            )
        return user

    return _checker
