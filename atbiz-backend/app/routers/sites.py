from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user, resolve_tenant_id
from app.services.site_master_service import (
    can_access_attendance_site,
    find_similar_sites,
    generate_site_code,
    merge_attendance_sites,
    run_site_backfill,
)

router = APIRouter(prefix="/api/sites", tags=["Site Master"])

VALID_SITE_STATUSES = {"DRAFT", "ACTIVE"}
VALID_GEOFENCE_MODES = {"OFF", "FLAG", "BLOCK"}


def _require_site_admin(user: AuthUser) -> None:
    if user.is_admin:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Admin permission required to configure or activate sites.",
    )


def _require_site_creator(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("offers") or user.can_access_module("attendance"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Permission required to create a draft site.",
    )


class SiteCreateRequest(BaseModel):
    client_id: str
    state_site_id: str
    name: str = Field(..., min_length=2, max_length=150)
    address: str = Field(..., min_length=3, max_length=500)
    code: Optional[str] = Field(default=None, max_length=48)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    alt: Optional[float] = Field(default=None, ge=-500, le=9000)
    radius_m: int = Field(default=100, gt=0, le=50000)
    geofence_mode: str = Field(default="FLAG")
    supervisor_id: Optional[str] = None
    status: str = Field(default="DRAFT")
    ignore_warnings: bool = False
    tenant_id: Optional[str] = None


class SiteUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=150)
    address: Optional[str] = Field(default=None, min_length=3, max_length=500)
    code: Optional[str] = Field(default=None, max_length=48)
    lat: Optional[float] = Field(default=None, ge=-90, le=90)
    lng: Optional[float] = Field(default=None, ge=-180, le=180)
    alt: Optional[float] = Field(default=None, ge=-500, le=9000)
    radius_m: Optional[int] = Field(default=None, gt=0, le=50000)
    geofence_mode: Optional[str] = None
    supervisor_id: Optional[str] = None
    status: Optional[str] = None
    weekly_off_days: Optional[List[str]] = None
    punch_go_live_date: Optional[date] = None


class PositionCreateRequest(BaseModel):
    client_id: Optional[str] = None
    code: str = Field(..., min_length=1, max_length=48)
    name: str = Field(..., min_length=2, max_length=150)
    tenant_id: Optional[str] = None


class SitePositionItem(BaseModel):
    position_id: str
    headcount_required: int = Field(default=1, ge=0)


class SitePositionsUpdateRequest(BaseModel):
    positions: List[SitePositionItem]


class BackfillRequest(BaseModel):
    dry_run: bool = True
    tenant_id: Optional[str] = None


class BackfillResolveRequest(BaseModel):
    action: str = Field(..., description="link_existing | create_draft | ignore")
    attendance_site_id: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=500)


class SiteMergeRequest(BaseModel):
    source_site_id: str
    target_site_id: str
    reason: Optional[str] = Field(default=None, max_length=500)
    tenant_id: Optional[str] = None


@router.get("/meta")
def get_site_master_meta(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    clients_res = (
        supabase.table("clients")
        .select("id, code, name, status")
        .eq("tenant_id", t_id)
        .order("name")
        .execute()
    )
    states_res = (
        supabase.table("client_sites")
        .select("id, client_id, site_code, site_name, state, status")
        .eq("tenant_id", t_id)
        .order("site_name")
        .execute()
    )
    profiles_res = (
        supabase.table("profiles")
        .select("id, full_name, email, account_tier")
        .eq("tenant_id", t_id)
        .order("full_name")
        .execute()
    )
    pos_res = (
        supabase.table("positions")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("status", "ACTIVE")
        .order("name")
        .execute()
    )

    clients = [
        c for c in (clients_res.data or [])
        if user.is_admin or user.can_access_client(c["id"])
    ]
    states = [
        s for s in (states_res.data or [])
        if user.is_admin or user.can_access_site(s["id"], s["client_id"])
    ]
    return {
        "clients": clients,
        "states": states,
        "supervisors": profiles_res.data or [],
        "positions": pos_res.data or [],
    }


@router.get("")
def list_attendance_sites(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    state_site_id: Optional[str] = None,
    status_filter: Optional[str] = None,
    search: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    query = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .order("created_at", desc=True)
    )
    if client_id:
        query = query.eq("client_id", client_id)
    if state_site_id:
        query = query.eq("state_site_id", state_site_id)
    if status_filter and status_filter != "all":
        query = query.eq("status", status_filter.upper())

    try:
        raw_sites = query.execute().data or []
    except Exception:
        raw_sites = []
    accessible = [s for s in raw_sites if can_access_attendance_site(user, s)]

    search_q = (search or "").strip().lower()
    if search_q:
        accessible = [
            s for s in accessible
            if search_q in " ".join([s.get("name", ""), s.get("code", ""), s.get("address", ""), s.get("state", "")]).lower()
        ]

    if not accessible:
        return {"sites": []}

    clients_res = supabase.table("clients").select("id, name, code").eq("tenant_id", t_id).execute()
    clients_map = {c["id"]: c for c in (clients_res.data or [])}

    states_res = supabase.table("client_sites").select("id, site_name, state").eq("tenant_id", t_id).execute()
    states_map = {s["id"]: s for s in (states_res.data or [])}

    profiles_res = supabase.table("profiles").select("id, full_name, email").eq("tenant_id", t_id).execute()
    profiles_map = {p["id"]: p for p in (profiles_res.data or [])}

    sp_res = supabase.table("site_positions").select("*, positions(id, code, name)").eq("tenant_id", t_id).execute()
    sp_by_site: Dict[str, List[Dict[str, Any]]] = {}
    for sp in sp_res.data or []:
        sp_by_site.setdefault(sp["attendance_site_id"], []).append(sp)

    assign_res = (
        supabase.table("employee_assignments")
        .select("attendance_site_id, status")
        .eq("tenant_id", t_id)
        .eq("status", "active")
        .execute()
    )
    emp_counts: Dict[str, int] = {}
    for a in assign_res.data or []:
        asid = a.get("attendance_site_id")
        if asid:
            emp_counts[asid] = emp_counts.get(asid, 0) + 1

    enriched = []
    for s in accessible:
        cl = clients_map.get(s["client_id"], {})
        st = states_map.get(s["state_site_id"], {})
        sup = profiles_map.get(s.get("supervisor_id"), {}) if s.get("supervisor_id") else {}
        enriched.append(
            {
                **s,
                "client_name": cl.get("name") or "",
                "client_code": cl.get("code") or "",
                "state_site_name": st.get("site_name") or s.get("state") or "",
                "supervisor_name": sup.get("full_name") or sup.get("email") or "",
                "positions": sp_by_site.get(s["id"], []),
                "assigned_employee_count": emp_counts.get(s["id"], 0),
            }
        )
    return {"sites": enriched}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_attendance_site(
    payload: SiteCreateRequest,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_creator(user)
    t_id = resolve_tenant_id(user, payload.tenant_id)
    supabase = get_supabase()

    if payload.geofence_mode not in VALID_GEOFENCE_MODES:
        raise HTTPException(status_code=400, detail="Invalid geofence_mode.")

    target_status = payload.status.upper()
    if target_status not in VALID_SITE_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid site status.")

    if target_status == "ACTIVE":
        _require_site_admin(user)
        if payload.lat is None or payload.lng is None:
            raise HTTPException(
                status_code=400,
                detail="Latitude and longitude are required to create an ACTIVE site.",
            )

    cl_res = (
        supabase.table("clients")
        .select("id, code, name")
        .eq("tenant_id", t_id)
        .eq("id", payload.client_id)
        .execute()
    )
    if not cl_res.data:
        raise HTTPException(status_code=404, detail="Client not found in tenant.")
    client_row = cl_res.data[0]

    st_res = (
        supabase.table("client_sites")
        .select("id, site_name, state")
        .eq("tenant_id", t_id)
        .eq("client_id", payload.client_id)
        .eq("id", payload.state_site_id)
        .execute()
    )
    if not st_res.data:
        raise HTTPException(status_code=404, detail="State/Circle not found for this client.")
    state_row = st_res.data[0]

    existing_res = (
        supabase.table("attendance_sites")
        .select("id, code, name, address, status")
        .eq("tenant_id", t_id)
        .eq("client_id", payload.client_id)
        .execute()
    )
    existing_sites = existing_res.data or []
    warnings = find_similar_sites(existing_sites, payload.name, payload.address)

    if warnings and not payload.ignore_warnings:
        # Return 409 with warnings so offer picker / UI can prompt the user before forcing
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Similar site name or address already exists for this client.",
                "warnings": warnings,
            },
        )

    existing_codes = {s["code"] for s in existing_sites}
    site_code = (payload.code or "").strip().upper() or generate_site_code(
        client_row.get("code"), payload.name, existing_codes
    )
    if site_code in existing_codes:
        raise HTTPException(status_code=400, detail=f"Site code '{site_code}' already exists for this client.")

    insert_data = {
        "tenant_id": t_id,
        "client_id": payload.client_id,
        "state_site_id": payload.state_site_id,
        "state": state_row.get("state") or state_row.get("site_name") or "Unknown",
        "code": site_code,
        "name": payload.name.strip(),
        "address": payload.address.strip(),
        "lat": payload.lat,
        "lng": payload.lng,
        "alt": payload.alt,
        "radius_m": payload.radius_m,
        "geofence_mode": payload.geofence_mode,
        "supervisor_id": payload.supervisor_id,
        "status": target_status,
        "created_by": user.id,
    }
    res = supabase.table("attendance_sites").insert(insert_data).execute()
    return {"site": res.data[0], "warnings": warnings}


@router.patch("/{site_id}")
def update_attendance_site(
    site_id: str,
    payload: SiteUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Attendance site not found.")
    existing = existing_res.data[0]

    updates: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    for field in ("name", "address", "code", "lat", "lng", "alt", "radius_m", "supervisor_id"):
        val = getattr(payload, field)
        if val is not None:
            updates[field] = val.strip() if isinstance(val, str) else val

    if payload.geofence_mode is not None:
        if payload.geofence_mode not in VALID_GEOFENCE_MODES:
            raise HTTPException(status_code=400, detail="Invalid geofence_mode.")
        updates["geofence_mode"] = payload.geofence_mode

    if payload.punch_go_live_date is not None:
        updates["punch_go_live_date"] = payload.punch_go_live_date.isoformat()

    if payload.weekly_off_days is not None:
        valid_days = {"MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"}
        cleaned_days = [d.strip().upper() for d in payload.weekly_off_days if d.strip().upper() in valid_days]
        updates["weekly_off_days"] = cleaned_days
        try:
            from datetime import date as _date
            from app.services.shift_rules_service import create_shift_rule_version
            create_shift_rule_version(
                supabase=supabase,
                tenant_id=t_id,
                scope="site",
                config={
                    "weekly_off_pattern": {
                        "days": cleaned_days,
                        "second_fourth_sat": False,
                        "rotational": False,
                        "rotational_interval_days": None,
                        "rotational_anchor_date": None,
                    }
                },
                effective_from=_date.today(),
                actor_user_id=user.id,
                client_id=existing.get("client_id"),
                attendance_site_id=site_id,
            )
        except Exception:
            pass

    if payload.status is not None:
        st = payload.status.upper()
        if st not in VALID_SITE_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid status.")
        if st == "ACTIVE":
            eff_lat = updates.get("lat", existing.get("lat"))
            eff_lng = updates.get("lng", existing.get("lng"))
            eff_radius = updates.get("radius_m", existing.get("radius_m"))
            if eff_lat is None or eff_lng is None or not eff_radius:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot activate site without latitude, longitude, and radius_m.",
                )
        updates["status"] = st

    res = (
        supabase.table("attendance_sites")
        .update(updates)
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    return {"site": (res.data or [existing])[0]}


@router.get("/positions")
def list_positions(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    q = supabase.table("positions").select("*").eq("tenant_id", t_id).order("name")
    if client_id:
        q = q.eq("client_id", client_id)
    return {"positions": q.execute().data or []}


@router.post("/positions", status_code=status.HTTP_201_CREATED)
def create_position(
    payload: PositionCreateRequest,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, payload.tenant_id)
    supabase = get_supabase()
    res = (
        supabase.table("positions")
        .insert(
            {
                "tenant_id": t_id,
                "client_id": payload.client_id,
                "code": payload.code.strip().upper(),
                "name": payload.name.strip(),
                "status": "ACTIVE",
            }
        )
        .execute()
    )
    return {"position": res.data[0]}


@router.put("/{site_id}/positions")
def set_site_positions(
    site_id: str,
    payload: SitePositionsUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    site_res = (
        supabase.table("attendance_sites")
        .select("id")
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Attendance site not found.")

    supabase.table("site_positions").delete().eq("tenant_id", t_id).eq("attendance_site_id", site_id).execute()
    if payload.positions:
        rows = [
            {
                "tenant_id": t_id,
                "attendance_site_id": site_id,
                "position_id": item.position_id,
                "headcount_required": item.headcount_required,
            }
            for item in payload.positions
        ]
        supabase.table("site_positions").insert(rows).execute()

    res = (
        supabase.table("site_positions")
        .select("*, positions(id, code, name)")
        .eq("tenant_id", t_id)
        .eq("attendance_site_id", site_id)
        .execute()
    )
    return {"positions": res.data or []}


@router.post("/backfill")
def backfill_sites_from_offers(
    payload: BackfillRequest,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, payload.tenant_id)
    supabase = get_supabase()
    return run_site_backfill(
        supabase,
        t_id,
        dry_run=payload.dry_run,
        actor_user_id=user.id,
    )


@router.get("/backfill-review")
def list_backfill_review_queue(
    tenant_id: Optional[str] = None,
    status_filter: str = "pending",
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    q = (
        supabase.table("site_backfill_review_queue")
        .select("*")
        .eq("tenant_id", t_id)
        .order("created_at", desc=True)
    )
    if status_filter != "all":
        q = q.eq("status", status_filter)
    return {"items": q.execute().data or []}


@router.post("/backfill-review/{item_id}/resolve")
def resolve_backfill_review_item(
    item_id: str,
    payload: BackfillResolveRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    item_res = (
        supabase.table("site_backfill_review_queue")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", item_id)
        .execute()
    )
    if not item_res.data:
        raise HTTPException(status_code=404, detail="Review item not found.")
    item = item_res.data[0]

    target_site_id = payload.attendance_site_id or item.get("suggested_attendance_site_id")
    if payload.action == "link_existing":
        if not target_site_id:
            raise HTTPException(status_code=400, detail="attendance_site_id is required to link.")
        table = "offers" if item["source_type"] == "offer" else "employee_assignments"
        upd: Dict[str, Any] = {"attendance_site_id": target_site_id}
        if item["source_type"] == "offer":
            upd["address_snapshot"] = item["raw_address"]
        supabase.table(table).update(upd).eq("tenant_id", t_id).eq("id", item["source_id"]).execute()
    elif payload.action == "create_draft":
        cl_res = supabase.table("clients").select("code").eq("tenant_id", t_id).eq("id", item["client_id"]).execute()
        st_res = supabase.table("client_sites").select("state, site_name").eq("tenant_id", t_id).eq("id", item["state_site_id"]).execute()
        ex_res = supabase.table("attendance_sites").select("code").eq("tenant_id", t_id).eq("client_id", item["client_id"]).execute()
        ex_codes = {r["code"] for r in (ex_res.data or [])}
        cl_code = cl_res.data[0]["code"] if cl_res.data else "SITE"
        st_name = (st_res.data[0].get("state") or st_res.data[0].get("site_name")) if st_res.data else "Unknown"
        new_name = item["raw_address"][:100].strip()
        ins = (
            supabase.table("attendance_sites")
            .insert(
                {
                    "tenant_id": t_id,
                    "client_id": item["client_id"],
                    "state_site_id": item["state_site_id"],
                    "state": st_name,
                    "code": generate_site_code(cl_code, new_name, ex_codes),
                    "name": new_name,
                    "address": item["raw_address"],
                    "status": "DRAFT",
                    "geofence_mode": "FLAG",
                    "radius_m": 100,
                    "created_by": user.id,
                }
            )
            .execute()
        )
        new_site_id = ins.data[0]["id"]
        table = "offers" if item["source_type"] == "offer" else "employee_assignments"
        upd = {"attendance_site_id": new_site_id}
        if item["source_type"] == "offer":
            upd["address_snapshot"] = item["raw_address"]
        supabase.table(table).update(upd).eq("tenant_id", t_id).eq("id", item["source_id"]).execute()
    elif payload.action != "ignore":
        raise HTTPException(status_code=400, detail="Invalid resolution action.")

    new_status = "ignored" if payload.action == "ignore" else "resolved"
    upd_res = (
        supabase.table("site_backfill_review_queue")
        .update(
            {
                "status": new_status,
                "resolution_notes": payload.notes,
                "resolved_by": user.id,
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        .eq("tenant_id", t_id)
        .eq("id", item_id)
        .execute()
    )
    return {"item": upd_res.data[0]}


@router.post("/merge")
def merge_sites_endpoint(
    payload: SiteMergeRequest,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, payload.tenant_id)
    supabase = get_supabase()
    try:
        return merge_attendance_sites(
            supabase,
            t_id,
            source_site_id=payload.source_site_id,
            target_site_id=payload.target_site_id,
            merged_by=user.id,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/merge-audit")
def list_site_merge_audit(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_site_admin(user)
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    try:
        res = (
            supabase.table("site_merge_audit")
            .select("*")
            .eq("tenant_id", t_id)
            .order("created_at", desc=True)
            .limit(50)
            .execute()
        )
        return {"audits": res.data or []}
    except Exception:
        return {"audits": []}
