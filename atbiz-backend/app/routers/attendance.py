from datetime import date, datetime, timedelta, timezone
import hmac
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user
from app.services.attendance_service import (
    DEFAULT_ALTITUDE_TOLERANCE_M,
    DEFAULT_GEOFENCE_RADIUS_M,
    calculate_shift_metrics,
    ensure_attendance_site_for_offer_address,
    merge_shift_config,
    parse_iso_datetime,
    validate_geo_and_floor,
)
from app.services.devosoft_service import (
    DevosoftNotConfiguredError,
    fetch_devosoft_attendance_logs,
    get_devosoft_status,
    ingest_attendance_batch,
)
from app.services.monthly_grid_service import (
    VALID_DAY_STATUSES,
    build_monthly_attendance_grid,
    validate_mark_permission_and_date,
)
from app.services.shift_rules_service import (
    build_scope_key,
    create_shift_rule_version,
    resolve_shift_rule,
)

router = APIRouter(prefix="/api/attendance", tags=["Attendance"])

VALID_ATTENDANCE_STATUSES = {"present", "late", "absent", "half_day", "leave", "holiday"}
VALID_GEO_STATUSES = {"valid", "out_of_geofence", "floor_mismatch", "location_unverified"}


def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str] = None) -> str:
    if user.is_developer and tenant_id:
        return tenant_id
    return user.tenant_id or tenant_id or settings.DEFAULT_TENANT_ID


def _require_attendance_view(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("attendance") or user.has_permission("attendance:view"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Attendance view permission required.",
    )


def _require_attendance_log(user: AuthUser) -> None:
    if (
        user.is_admin
        or user.has_permission("attendance:log")
        or user.has_permission("attendance:edit")
    ):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Attendance log permission required.",
    )


def _require_attendance_edit(user: AuthUser) -> None:
    if user.is_admin or user.has_permission("attendance:edit"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Attendance edit permission required.",
    )


def _require_geo_admin(user: AuthUser) -> None:
    if user.is_developer:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Only Developer accounts can configure site/floor geo-fencing.",
    )


class ShiftConfigPayload(BaseModel):
    shift_start_time: Optional[str] = Field(default="09:00", max_length=10)
    shift_duration_hours: Optional[float] = Field(default=8.0, gt=0, le=24)
    grace_period_minutes: Optional[int] = Field(default=15, ge=0, le=240)
    half_day_threshold_hours: Optional[float] = Field(default=4.0, gt=0, le=12)
    overtime_after_hours: Optional[float] = Field(default=8.0, gt=0, le=24)
    timezone: Optional[str] = Field(default="Asia/Kolkata", max_length=64)


class SiteGeoUpdateRequest(BaseModel):
    address: Optional[str] = Field(default=None, max_length=500)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    altitude_m: Optional[float] = Field(default=None, ge=-500, le=9000)
    geofence_radius_m: Optional[int] = Field(default=DEFAULT_GEOFENCE_RADIUS_M, gt=0, le=50000)
    altitude_tolerance_m: Optional[float] = Field(default=DEFAULT_ALTITUDE_TOLERANCE_M, ge=0, le=500)
    shift_config: Optional[ShiftConfigPayload] = None


class FloorCreateRequest(BaseModel):
    floor_name: str = Field(..., min_length=1, max_length=100)
    floor_number: Optional[int] = None
    address: Optional[str] = Field(default=None, max_length=500)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    altitude_m: Optional[float] = Field(default=None, ge=-500, le=9000)
    geofence_radius_m: int = Field(default=DEFAULT_GEOFENCE_RADIUS_M, gt=0, le=50000)
    altitude_tolerance_m: float = Field(default=DEFAULT_ALTITUDE_TOLERANCE_M, ge=0, le=500)


class FloorUpdateRequest(BaseModel):
    floor_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    floor_number: Optional[int] = None
    address: Optional[str] = Field(default=None, max_length=500)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    altitude_m: Optional[float] = Field(default=None, ge=-500, le=9000)
    geofence_radius_m: Optional[int] = Field(default=None, gt=0, le=50000)
    altitude_tolerance_m: Optional[float] = Field(default=None, ge=0, le=500)
    status: Optional[str] = None


class EmployeeSiteFloorAssignRequest(BaseModel):
    site_id: str
    floor_id: Optional[str] = None
    designation: Optional[str] = Field(default=None, max_length=150)
    shift_timing: Optional[str] = Field(default=None, max_length=32)


class ManualAttendanceCreateRequest(BaseModel):
    employee_id: str
    attendance_date: date
    check_in_time: Optional[str] = None
    check_out_time: Optional[str] = None
    status: Optional[str] = None
    floor_id: Optional[str] = None
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    altitude_m: Optional[float] = Field(default=None, ge=-500, le=9000)
    notes: Optional[str] = Field(default=None, max_length=500)


class AttendanceCorrectionRequest(BaseModel):
    status: Optional[str] = None
    check_in_time: Optional[str] = None
    check_out_time: Optional[str] = None
    geo_validation_status: Optional[str] = None
    needs_supervisor_review: Optional[bool] = None
    floor_id: Optional[str] = None
    reason: str = Field(..., min_length=2, max_length=500)


class DevosoftSyncRequest(BaseModel):
    from_date: Optional[date] = None
    to_date: Optional[date] = None


# ------------------------------------------------------------------------------
# 1. Site & Floor Geo-Configuration Endpoints
# ------------------------------------------------------------------------------

@router.get("/sites")
def list_sites_with_floors(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    sites_query = (
        supabase.table("client_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .order("site_name")
    )
    if client_id:
        sites_query = sites_query.eq("client_id", client_id)
    sites_data = sites_query.execute().data or []

    clients_res = (
        supabase.table("clients")
        .select("id, name, code")
        .eq("tenant_id", t_id)
        .execute()
    )
    clients_map = {c["id"]: c for c in (clients_res.data or [])}

    floors_res = (
        supabase.table("site_floors")
        .select("*")
        .eq("tenant_id", t_id)
        .order("floor_number")
        .execute()
    )
    floors_by_site: Dict[str, List[Dict[str, Any]]] = {}
    for f in floors_res.data or []:
        floors_by_site.setdefault(f["site_id"], []).append(f)

    # Collect distinct offer-letter site_address values & floor_id counts from employee_assignments
    assign_res = (
        supabase.table("employee_assignments")
        .select("client_id, site_id, floor_id, site_address, status")
        .eq("tenant_id", t_id)
        .execute()
    )
    existing_floor_keys = {
        (f.get("site_id"), (f.get("address") or "").strip().lower())
        for f in (floors_res.data or [])
        if f.get("site_id") and (f.get("address") or "").strip()
    }
    created_any = False
    offer_addr_counts: Dict[str, Dict[str, int]] = {}
    floor_emp_counts: Dict[str, int] = {}
    for a in assign_res.data or []:
        cid = a.get("client_id")
        sid = a.get("site_id")
        fid = a.get("floor_id")
        addr = (a.get("site_address") or "").strip()
        is_active = a.get("status") == "active"
        if fid and is_active:
            floor_emp_counts[fid] = floor_emp_counts.get(fid, 0) + 1
        if not sid or not addr:
            continue
        if cid and (sid, addr.lower()) not in existing_floor_keys:
            created_id = ensure_attendance_site_for_offer_address(supabase, t_id, cid, sid, addr)
            if created_id:
                existing_floor_keys.add((sid, addr.lower()))
                created_any = True
        bucket = offer_addr_counts.setdefault(sid, {})
        if is_active:
            bucket[addr] = bucket.get(addr, 0) + 1
        elif addr not in bucket:
            bucket[addr] = 0

    if created_any:
        floors_res = (
            supabase.table("site_floors")
            .select("*")
            .eq("tenant_id", t_id)
            .order("floor_number")
            .execute()
        )
        floors_by_site = {}
        for f in floors_res.data or []:
            floors_by_site.setdefault(f["site_id"], []).append(f)

    states_map = {s["id"]: s for s in sites_data}
    result = []
    for s in sites_data:
        if not user.is_admin and not user.can_access_site(s.get("id"), s.get("client_id")):
            continue
        cl = clients_map.get(s.get("client_id"), {})
        site_floors = floors_by_site.get(s["id"], [])
        configured_addrs = {
            (fl.get("address") or "").strip().lower()
            for fl in site_floors
            if (fl.get("address") or "").strip()
        }
        addr_map = offer_addr_counts.get(s["id"], {})
        offer_site_addresses = [
            {
                "site_address": addr,
                "active_count": cnt,
                "is_configured": addr.lower() in configured_addrs,
            }
            for addr, cnt in sorted(addr_map.items(), key=lambda item: (-item[1], item[0]))
        ]
        result.append(
            {
                **s,
                "client_name": cl.get("name") or "Unknown Client",
                "client_code": cl.get("code") or "",
                "floors": site_floors,
                "offer_site_addresses": offer_site_addresses,
            }
        )

    attendance_sites = []
    for fl in floors_res.data or []:
        st = states_map.get(fl.get("site_id"), {})
        cl = clients_map.get(fl.get("client_id"), {})
        if not user.is_admin and not user.can_access_site(fl.get("site_id"), fl.get("client_id")):
            continue
        fl_addr_lower = (fl.get("address") or "").strip().lower()
        addr_count = 0
        if fl_addr_lower and fl.get("site_id") in offer_addr_counts:
            for k, v in offer_addr_counts[fl["site_id"]].items():
                if k.strip().lower() == fl_addr_lower:
                    addr_count = v
                    break
        emp_count = max(floor_emp_counts.get(fl["id"], 0), addr_count)
        attendance_sites.append(
            {
                **fl,
                "client_name": cl.get("name") or "Unknown Client",
                "state_name": st.get("site_name") or st.get("state") or "Unknown State",
                "state_shift_config": st.get("shift_config") or {},
                "active_employee_count": emp_count,
                "geo_configured": fl.get("latitude") is not None and fl.get("longitude") is not None,
            }
        )

    clients_list = [
        {"id": c["id"], "name": c.get("name") or "", "code": c.get("code") or ""}
        for c in sorted(clients_map.values(), key=lambda x: x.get("name") or "")
    ]

    return {
        "clients": clients_list,
        "states": result,
        "sites": result,
        "attendance_sites": attendance_sites,
    }


@router.get("/roster")
def get_attendance_roster(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    search: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    List active employees enrolled in Attendance under Client -> Site Address
    from their joining date (works even when lat/long/altitude/radius are not configured).
    """
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("id, employee_code, first_name, last_name, phone, date_of_joining, status")
        .eq("tenant_id", t_id)
        .eq("status", "active")
        .order("date_of_joining", desc=True)
        .execute()
    )
    employees = emp_res.data or []
    if not employees:
        return {"roster": []}

    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("status", "active")
        .execute()
    )
    assign_by_emp = {a["employee_id"]: a for a in (assign_res.data or []) if a.get("employee_id")}

    clients_res = supabase.table("clients").select("id, name").eq("tenant_id", t_id).execute()
    clients_map = {c["id"]: c["name"] for c in (clients_res.data or [])}

    states_res = supabase.table("client_sites").select("id, site_name, state, address").eq("tenant_id", t_id).execute()
    states_map = {s["id"]: s for s in (states_res.data or [])}

    att_sites_map: Dict[str, Dict[str, Any]] = {}
    try:
        as_res = supabase.table("attendance_sites").select("*").eq("tenant_id", t_id).execute()
        att_sites_map = {s["id"]: s for s in (as_res.data or [])}
    except Exception:
        att_sites_map = {}

    search_q = (search or "").strip().lower()
    roster: List[Dict[str, Any]] = []
    for emp in employees:
        asg = assign_by_emp.get(emp["id"], {})
        c_id = asg.get("client_id")
        s_id = asg.get("site_id")
        as_id = asg.get("attendance_site_id")
        if client_id and c_id != client_id:
            continue
        if site_id and s_id != site_id and as_id != site_id:
            continue
        if not user.is_admin and (c_id or s_id) and not user.can_access_site(s_id, c_id):
            continue

        st_row = states_map.get(s_id, {}) if s_id else {}
        as_row = att_sites_map.get(as_id, {}) if as_id else {}
        site_address = (
            (as_row.get("address") or "").strip()
            or (asg.get("site_address") or "").strip()
            or (st_row.get("address") or "").strip()
        )
        full_name = f"{emp.get('first_name') or ''} {emp.get('last_name') or ''}".strip() or "Employee"
        if search_q:
            hay = " ".join([full_name, emp.get("employee_code", ""), emp.get("phone", ""), site_address]).lower()
            if search_q not in hay:
                continue

        roster.append(
            {
                "employee_id": emp["id"],
                "employee_code": emp.get("employee_code") or "",
                "employee_name": full_name,
                "phone": emp.get("phone") or "",
                "date_of_joining": emp.get("date_of_joining") or asg.get("start_date"),
                "client_id": c_id,
                "client_name": clients_map.get(c_id, "Unassigned") if c_id else "Unassigned",
                "state_site_id": s_id,
                "state_name": st_row.get("site_name") or st_row.get("state") or "",
                "attendance_site_id": as_id,
                "site_name": as_row.get("name") or site_address or "Unassigned",
                "site_address": site_address,
                "geo_configured": bool(as_row.get("lat") is not None and as_row.get("lng") is not None),
            }
        )

    return {"roster": roster}


@router.patch("/sites/{site_id}/geo")
def update_site_geo_and_shift(
    site_id: str,
    payload: SiteGeoUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_geo_admin(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    site_res = (
        supabase.table("client_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Site not found.")

    update_fields: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    for field in ("address", "latitude", "longitude", "altitude_m", "geofence_radius_m", "altitude_tolerance_m"):
        val = getattr(payload, field)
        if val is not None:
            update_fields[field] = val

    if payload.shift_config is not None:
        existing_cfg = site_res.data[0].get("shift_config") or {}
        new_cfg = {**existing_cfg, **payload.shift_config.model_dump(exclude_none=True)}
        update_fields["shift_config"] = new_cfg

    updated = (
        supabase.table("client_sites")
        .update(update_fields)
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    return {"site": (updated.data or [site_res.data[0]])[0]}


@router.post("/sites/{site_id}/floors", status_code=status.HTTP_201_CREATED)
def create_site_floor(
    site_id: str,
    payload: FloorCreateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_geo_admin(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    site_res = (
        supabase.table("client_sites")
        .select("id, client_id")
        .eq("tenant_id", t_id)
        .eq("id", site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Site not found.")

    site_row = site_res.data[0]
    insert_data = {
        "tenant_id": t_id,
        "client_id": site_row["client_id"],
        "site_id": site_id,
        "floor_name": payload.floor_name.strip(),
        "floor_number": payload.floor_number,
        "address": payload.address.strip() if payload.address else None,
        "latitude": payload.latitude,
        "longitude": payload.longitude,
        "altitude_m": payload.altitude_m,
        "geofence_radius_m": payload.geofence_radius_m,
        "altitude_tolerance_m": payload.altitude_tolerance_m,
        "status": "active",
    }
    try:
        res = supabase.table("site_floors").insert(insert_data).execute()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to create floor: {exc}")

    return {"floor": res.data[0]}


@router.patch("/floors/{floor_id}")
def update_site_floor(
    floor_id: str,
    payload: FloorUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_geo_admin(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing = (
        supabase.table("site_floors")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", floor_id)
        .execute()
    )
    if not existing.data:
        raise HTTPException(status_code=404, detail="Floor not found.")

    update_fields: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
    for field in (
        "floor_name",
        "floor_number",
        "address",
        "latitude",
        "longitude",
        "altitude_m",
        "geofence_radius_m",
        "altitude_tolerance_m",
        "status",
    ):
        val = getattr(payload, field)
        if val is not None:
            if field == "status" and val not in ("active", "inactive"):
                raise HTTPException(status_code=400, detail="Invalid floor status.")
            update_fields[field] = val.strip() if isinstance(val, str) else val

    res = (
        supabase.table("site_floors")
        .update(update_fields)
        .eq("tenant_id", t_id)
        .eq("id", floor_id)
        .execute()
    )
    return {"floor": (res.data or [existing.data[0]])[0]}


@router.delete("/floors/{floor_id}")
def delete_site_floor(
    floor_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_geo_admin(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = (
        supabase.table("site_floors")
        .delete()
        .eq("tenant_id", t_id)
        .eq("id", floor_id)
        .execute()
    )
    if not res.data:
        raise HTTPException(status_code=404, detail="Floor not found.")
    return {"deleted": True, "floor_id": floor_id}


# ------------------------------------------------------------------------------
# 2. Employee Site & Floor Assignment
# ------------------------------------------------------------------------------

@router.patch("/employees/{employee_id}/assignment")
def assign_employee_site_floor(
    employee_id: str,
    payload: EmployeeSiteFloorAssignRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_geo_admin(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("id")
        .eq("tenant_id", t_id)
        .eq("id", employee_id)
        .execute()
    )
    if not emp_res.data:
        raise HTTPException(status_code=404, detail="Employee not found.")

    site_res = (
        supabase.table("client_sites")
        .select("id, client_id, address")
        .eq("tenant_id", t_id)
        .eq("id", payload.site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Target site not found.")
    site_row = site_res.data[0]

    floor_addr: Optional[str] = None
    if payload.floor_id:
        floor_res = (
            supabase.table("site_floors")
            .select("id, site_id, address")
            .eq("tenant_id", t_id)
            .eq("id", payload.floor_id)
            .eq("site_id", payload.site_id)
            .execute()
        )
        if not floor_res.data:
            raise HTTPException(
                status_code=400,
                detail="Floor not found or does not belong to the selected site.",
            )
        floor_addr = floor_res.data[0].get("address")

    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", employee_id)
        .order("created_at", desc=True)
        .execute()
    )
    active_assign = next(
        (a for a in (assign_res.data or []) if a.get("status") == "active"),
        (assign_res.data or [None])[0],
    )

    update_fields: Dict[str, Any] = {
        "client_id": site_row["client_id"],
        "site_id": payload.site_id,
        "floor_id": payload.floor_id,
        "site_address": floor_addr or site_row.get("address"),
    }
    if payload.designation is not None:
        update_fields["designation"] = payload.designation.strip()
    if payload.shift_timing is not None:
        update_fields["shift_timing"] = payload.shift_timing.strip()

    if active_assign:
        res = (
            supabase.table("employee_assignments")
            .update(update_fields)
            .eq("tenant_id", t_id)
            .eq("id", active_assign["id"])
            .execute()
        )
        return {"assignment": (res.data or [active_assign])[0]}

    insert_data = {
        "tenant_id": t_id,
        "employee_id": employee_id,
        "designation": payload.designation or "Staff",
        "start_date": date.today().isoformat(),
        "status": "active",
        **update_fields,
    }
    res = supabase.table("employee_assignments").insert(insert_data).execute()
    return {"assignment": res.data[0]}


# ------------------------------------------------------------------------------
# 3. Attendance Records, Daily Logs & Supervisor Corrections
# ------------------------------------------------------------------------------

@router.get("/records")
def list_attendance_records(
    tenant_id: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    floor_id: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    geo_status: Optional[str] = None,
    needs_review: Optional[bool] = None,
    search: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    d_to = date_to or date.today()
    d_from = date_from or d_to

    query = (
        supabase.table("attendance_records")
        .select("*")
        .eq("tenant_id", t_id)
        .gte("attendance_date", d_from.isoformat())
        .lte("attendance_date", d_to.isoformat())
        .order("attendance_date", desc=True)
    )
    if client_id:
        query = query.eq("client_id", client_id)
    if site_id:
        query = query.eq("site_id", site_id)
    if floor_id:
        query = query.eq("floor_id", floor_id)
    if status_filter and status_filter != "all":
        query = query.eq("status", status_filter)
    if geo_status and geo_status != "all":
        query = query.eq("geo_validation_status", geo_status)
    if needs_review is not None:
        query = query.eq("needs_supervisor_review", needs_review)

    raw_records = query.execute().data or []
    if not raw_records:
        return {
            "records": [],
            "stats": {
                "total": 0,
                "present": 0,
                "late": 0,
                "half_day": 0,
                "absent": 0,
                "flagged_for_review": 0,
            },
        }

    emp_ids = list({r["employee_id"] for r in raw_records if r.get("employee_id")})
    site_ids = list({r["site_id"] for r in raw_records if r.get("site_id")})
    floor_ids = list({r["floor_id"] for r in raw_records if r.get("floor_id")})
    client_ids = list({r["client_id"] for r in raw_records if r.get("client_id")})

    emp_map: Dict[str, Dict[str, Any]] = {}
    if emp_ids:
        e_res = (
            supabase.table("employees")
            .select("id, employee_code, first_name, last_name, phone")
            .in_("id", emp_ids)
            .execute()
        )
        emp_map = {e["id"]: e for e in (e_res.data or [])}

    sites_map: Dict[str, Dict[str, Any]] = {}
    if site_ids:
        s_res = (
            supabase.table("client_sites")
            .select("id, site_name, site_code")
            .in_("id", site_ids)
            .execute()
        )
        sites_map = {s["id"]: s for s in (s_res.data or [])}

    floors_map: Dict[str, Dict[str, Any]] = {}
    if floor_ids:
        f_res = (
            supabase.table("site_floors")
            .select("id, floor_name, floor_number")
            .in_("id", floor_ids)
            .execute()
        )
        floors_map = {f["id"]: f for f in (f_res.data or [])}

    clients_map: Dict[str, str] = {}
    if client_ids:
        c_res = supabase.table("clients").select("id, name").in_("id", client_ids).execute()
        clients_map = {c["id"]: c["name"] for c in (c_res.data or [])}

    search_q = (search or "").strip().lower()
    enriched: List[Dict[str, Any]] = []
    stats = {
        "total": 0,
        "present": 0,
        "late": 0,
        "half_day": 0,
        "absent": 0,
        "flagged_for_review": 0,
    }

    for r in raw_records:
        if not user.is_admin and not user.can_access_site(r.get("site_id"), r.get("client_id")):
            continue
        emp = emp_map.get(r["employee_id"], {})
        full_name = f"{emp.get('first_name', '')} {emp.get('last_name', '')}".strip() or "Employee"
        emp_code = emp.get("employee_code") or ""
        phone = emp.get("phone") or ""
        site = sites_map.get(r.get("site_id"), {})
        floor = floors_map.get(r.get("floor_id"), {}) if r.get("floor_id") else {}

        if search_q:
            haystack = " ".join([full_name, emp_code, phone, site.get("site_name", "")]).lower()
            if search_q not in haystack:
                continue

        stats["total"] += 1
        st = r.get("status")
        if st in stats:
            stats[st] += 1
        if r.get("needs_supervisor_review"):
            stats["flagged_for_review"] += 1

        enriched.append(
            {
                **r,
                "employee_name": full_name,
                "employee_code": emp_code,
                "employee_phone": phone,
                "client_name": clients_map.get(r.get("client_id"), ""),
                "site_name": site.get("site_name", ""),
                "floor_name": floor.get("floor_name", ""),
            }
        )

    return {"records": enriched, "stats": stats}


@router.post("/records", status_code=status.HTTP_201_CREATED)
def create_manual_attendance(
    payload: ManualAttendanceCreateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_log(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", payload.employee_id)
        .order("created_at", desc=True)
        .execute()
    )
    assign = next(
        (a for a in (assign_res.data or []) if a.get("status") == "active"),
        (assign_res.data or [None])[0],
    )
    if not assign:
        raise HTTPException(status_code=400, detail="Employee has no active site assignment.")

    site_id = assign["site_id"]
    client_id = assign["client_id"]
    floor_id = payload.floor_id or assign.get("floor_id")

    site_res = supabase.table("client_sites").select("*").eq("id", site_id).execute()
    site_row = site_res.data[0] if site_res.data else None
    floor_row = None
    if floor_id:
        f_res = supabase.table("site_floors").select("*").eq("id", floor_id).execute()
        floor_row = f_res.data[0] if f_res.data else None

    check_in_dt = parse_iso_datetime(payload.check_in_time)
    check_out_dt = parse_iso_datetime(payload.check_out_time)

    geo_status, dist_m, alt_diff_m, needs_review, geo_notes = validate_geo_and_floor(
        payload.latitude,
        payload.longitude,
        payload.altitude_m,
        site_row,
        floor_row,
    )

    shift_cfg = merge_shift_config(site_row.get("shift_config") if site_row else None)
    metrics = calculate_shift_metrics(check_in_dt, check_out_dt, shift_cfg)

    final_status = payload.status or metrics["status"]
    if final_status not in VALID_ATTENDANCE_STATUSES:
        raise HTTPException(status_code=400, detail="Invalid attendance status.")

    row = {
        "tenant_id": t_id,
        "employee_id": payload.employee_id,
        "client_id": client_id,
        "site_id": site_id,
        "floor_id": floor_id,
        "attendance_date": payload.attendance_date.isoformat(),
        "check_in_time": check_in_dt.isoformat() if check_in_dt else None,
        "check_out_time": check_out_dt.isoformat() if check_out_dt else None,
        "hours_worked": metrics["hours_worked"],
        "overtime_hours": metrics["overtime_hours"],
        "late_minutes": metrics["late_minutes"],
        "status": final_status,
        "verification_mode": "manual",
        "check_in_lat": payload.latitude,
        "check_in_lng": payload.longitude,
        "check_in_altitude_m": payload.altitude_m,
        "distance_from_site_m": dist_m,
        "altitude_diff_m": alt_diff_m,
        "geo_validation_status": geo_status,
        "geo_validation_notes": payload.notes or geo_notes,
        "needs_supervisor_review": needs_review,
        "external_source": "manual",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    res = (
        supabase.table("attendance_records")
        .upsert(row, on_conflict="tenant_id,employee_id,attendance_date")
        .execute()
    )
    return {"record": res.data[0]}


@router.patch("/records/{record_id}")
def correct_attendance_record(
    record_id: str,
    payload: AttendanceCorrectionRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_edit(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = (
        supabase.table("attendance_records")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", record_id)
        .execute()
    )
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Attendance record not found.")

    existing = existing_res.data[0]
    update_fields: Dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "reviewed_by": user.id,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
    }

    if payload.status is not None:
        if payload.status not in VALID_ATTENDANCE_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid attendance status.")
        update_fields["status"] = payload.status

    if payload.geo_validation_status is not None:
        if payload.geo_validation_status not in VALID_GEO_STATUSES:
            raise HTTPException(status_code=400, detail="Invalid geo_validation_status.")
        update_fields["geo_validation_status"] = payload.geo_validation_status

    if payload.needs_supervisor_review is not None:
        update_fields["needs_supervisor_review"] = payload.needs_supervisor_review
    elif payload.geo_validation_status == "valid":
        update_fields["needs_supervisor_review"] = False

    if payload.floor_id is not None:
        update_fields["floor_id"] = payload.floor_id

    check_in_dt = (
        parse_iso_datetime(payload.check_in_time)
        if payload.check_in_time is not None
        else parse_iso_datetime(existing.get("check_in_time"))
    )
    check_out_dt = (
        parse_iso_datetime(payload.check_out_time)
        if payload.check_out_time is not None
        else parse_iso_datetime(existing.get("check_out_time"))
    )

    if payload.check_in_time is not None or payload.check_out_time is not None:
        site_res = supabase.table("client_sites").select("shift_config").eq("id", existing["site_id"]).execute()
        site_cfg = site_res.data[0].get("shift_config") if site_res.data else None
        metrics = calculate_shift_metrics(check_in_dt, check_out_dt, site_cfg)
        update_fields["check_in_time"] = check_in_dt.isoformat() if check_in_dt else None
        update_fields["check_out_time"] = check_out_dt.isoformat() if check_out_dt else None
        update_fields["hours_worked"] = metrics["hours_worked"]
        update_fields["overtime_hours"] = metrics["overtime_hours"]
        update_fields["late_minutes"] = metrics["late_minutes"]
        if payload.status is None:
            update_fields["status"] = metrics["status"]

    updated_res = (
        supabase.table("attendance_records")
        .update(update_fields)
        .eq("tenant_id", t_id)
        .eq("id", record_id)
        .execute()
    )

    # Audit log in attendance_status_history
    try:
        supabase.table("attendance_status_history").insert(
            {
                "tenant_id": t_id,
                "attendance_id": record_id,
                "modified_by": user.id,
                "previous_status": existing.get("status"),
                "new_status": update_fields.get("status", existing.get("status")),
                "reason": payload.reason.strip(),
            }
        ).execute()
    except Exception:
        pass

    return {"record": (updated_res.data or [existing])[0]}


@router.get("/records/{record_id}/history")
def get_attendance_history(
    record_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = (
        supabase.table("attendance_status_history")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("attendance_id", record_id)
        .order("created_at", desc=True)
        .execute()
    )
    return {"history": res.data or []}


# ------------------------------------------------------------------------------
# 4. Devosoft Integration Status, Manual Sync & Webhook
# ------------------------------------------------------------------------------

@router.get("/devosoft/status")
def devosoft_integration_status(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    runs_res = (
        supabase.table("attendance_sync_runs")
        .select("*")
        .eq("tenant_id", t_id)
        .order("started_at", desc=True)
        .limit(10)
        .execute()
    )
    return {
        "integration": get_devosoft_status(),
        "recent_runs": runs_res.data or [],
    }


@router.post("/devosoft/sync")
async def trigger_devosoft_sync(
    payload: Optional[DevosoftSyncRequest] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_edit(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    d_to = (payload.to_date if payload and payload.to_date else date.today())
    d_from = (payload.from_date if payload and payload.from_date else d_to - timedelta(days=1))

    try:
        raw_logs = await fetch_devosoft_attendance_logs(d_from, d_to)
    except DevosoftNotConfiguredError as exc:
        try:
            supabase.table("attendance_sync_runs").insert(
                {
                    "tenant_id": t_id,
                    "source": "devosoft_poll",
                    "status": "skipped_unconfigured",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "error_message": str(exc),
                }
            ).execute()
        except Exception:
            pass
        return {
            "status": "skipped_unconfigured",
            "message": str(exc),
            "records_synced": 0,
        }

    result = ingest_attendance_batch(supabase, t_id, raw_logs, source="devosoft_poll")
    return result


@router.post("/devosoft/webhook")
async def devosoft_attendance_webhook(
    request: Request,
    tenant_id: Optional[str] = None,
    x_devosoft_secret: Optional[str] = Header(default=None),
):
    """
    Webhook receiver for Devosoft attendance check-in/out events.
    Verifies X-Devosoft-Secret when DEVOSOFT_WEBHOOK_SECRET is configured.
    """
    if settings.DEVOSOFT_WEBHOOK_SECRET:
        provided = (x_devosoft_secret or "").strip()
        if not provided or not hmac.compare_digest(provided, settings.DEVOSOFT_WEBHOOK_SECRET):
            raise HTTPException(status_code=401, detail="Invalid Devosoft webhook secret.")

    body = await request.json()
    if isinstance(body, list):
        records = body
    elif isinstance(body, dict):
        records = body.get("records") or body.get("data") or body.get("logs") or [body]
    else:
        raise HTTPException(status_code=400, detail="Unsupported webhook payload.")

    t_id = tenant_id or (body.get("tenant_id") if isinstance(body, dict) else None) or settings.DEFAULT_TENANT_ID
    supabase = get_supabase()
    return ingest_attendance_batch(supabase, t_id, records, source="devosoft_webhook")


# ------------------------------------------------------------------------------
# 5. Phase 2: Monthly Attendance Grid, Atomic Marking, Audit & Holidays
# ------------------------------------------------------------------------------

class GridMarkRequest(BaseModel):
    employee_id: str
    attendance_site_id: str
    attendance_date: date
    status: str
    is_late: bool = False
    flags: List[str] = Field(default_factory=list)
    reason: str = Field(..., min_length=2, max_length=500)


class HolidayCreateRequest(BaseModel):
    holiday_date: date
    name: str = Field(..., min_length=2, max_length=150)
    client_id: Optional[str] = None
    attendance_site_id: Optional[str] = None


@router.get("/grid")
def get_monthly_attendance_grid(
    month: Optional[str] = None,
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    search: Optional[str] = None,
    flagged_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    return build_monthly_attendance_grid(
        supabase=supabase,
        tenant_id=t_id,
        user=user,
        month_key=month,
        client_id=client_id,
        attendance_site_id=attendance_site_id,
        search=search,
        flagged_only=flagged_only,
        page=page,
        page_size=page_size,
    )


@router.post("/grid/mark")
def mark_monthly_attendance_day(
    payload: GridMarkRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    status_code = payload.status.strip().upper()
    if status_code not in VALID_DAY_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{payload.status}'. Allowed: {sorted(VALID_DAY_STATUSES)}",
        )

    site_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", payload.attendance_site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Attendance site not found.")
    site_row = site_res.data[0]

    validate_mark_permission_and_date(user, site_row, payload.attendance_date)

    # Verify employee has an assignment overlapping this date at this site
    asg_res = (
        supabase.table("employee_assignments")
        .select("id, client_id, start_date, end_date")
        .eq("tenant_id", t_id)
        .eq("employee_id", payload.employee_id)
        .eq("attendance_site_id", payload.attendance_site_id)
        .execute()
    )
    valid_asg = None
    for a in asg_res.data or []:
        s_d = date.fromisoformat(str(a.get("start_date"))[:10]) if a.get("start_date") else payload.attendance_date
        e_d = date.fromisoformat(str(a.get("end_date"))[:10]) if a.get("end_date") else None
        if s_d <= payload.attendance_date and (e_d is None or payload.attendance_date <= e_d):
            valid_asg = a
            break
    if not valid_asg:
        raise HTTPException(
            status_code=400,
            detail="Employee has no active assignment at this site on the selected date.",
        )

    flags_list = list(payload.flags or [])
    if payload.is_late and "LATE" not in flags_list:
        flags_list.append("LATE")

    try:
        rpc_res = supabase.rpc(
            "mark_attendance_day",
            {
                "p_tenant_id": t_id,
                "p_employee_id": payload.employee_id,
                "p_assignment_id": valid_asg["id"],
                "p_client_id": site_row["client_id"],
                "p_attendance_site_id": payload.attendance_site_id,
                "p_attendance_date": payload.attendance_date.isoformat(),
                "p_status": status_code,
                "p_is_late": payload.is_late,
                "p_flags": flags_list,
                "p_reason": payload.reason.strip(),
                "p_actor_user_id": user.id,
                "p_actor_tier": user.account_tier,
            },
        ).execute()
    except Exception as exc:
        err_str = str(exc)
        if "PGRST202" in err_str or "mark_attendance_day" in err_str:
            raise HTTPException(
                status_code=503,
                detail="Migration 32 (32_phase2_monthly_attendance_grid.sql) is not applied in Supabase yet. Please run it in Supabase SQL Editor.",
            )
        raise HTTPException(status_code=500, detail=f"Failed to mark attendance: {exc}")

    return {
        "marked": True,
        "result": (rpc_res.data or [{}])[0] if isinstance(rpc_res.data, list) else rpc_res.data,
    }


class NvApprovalRequest(BaseModel):
    employee_id: str
    attendance_site_id: str
    attendance_date: date
    decision: str = Field(..., description="P | H | A")
    reason: str = Field(..., min_length=2, max_length=500)


@router.post("/grid/approve-nv")
def approve_or_reject_nv_day(
    payload: NvApprovalRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    decision = payload.decision.strip().upper()
    if decision not in ("P", "H", "A"):
        raise HTTPException(status_code=400, detail="NV decision must be P, H, or A.")

    site_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", payload.attendance_site_id)
        .execute()
    )
    if not site_res.data:
        raise HTTPException(status_code=404, detail="Attendance site not found.")
    site_row = site_res.data[0]
    validate_mark_permission_and_date(user, site_row, payload.attendance_date)

    asg_res = (
        supabase.table("employee_assignments")
        .select("id, client_id, position_id")
        .eq("tenant_id", t_id)
        .eq("employee_id", payload.employee_id)
        .eq("attendance_site_id", payload.attendance_site_id)
        .limit(1)
        .execute()
    )
    if not asg_res.data:
        raise HTTPException(status_code=400, detail="Employee assignment not found for site.")
    asg = asg_res.data[0]

    rpc_res = supabase.rpc(
        "mark_attendance_day",
        {
            "p_tenant_id": t_id,
            "p_employee_id": payload.employee_id,
            "p_assignment_id": asg["id"],
            "p_client_id": site_row["client_id"],
            "p_attendance_site_id": payload.attendance_site_id,
            "p_attendance_date": payload.attendance_date.isoformat(),
            "p_status": decision,
            "p_is_late": False,
            "p_flags": [],
            "p_reason": payload.reason.strip(),
            "p_actor_user_id": user.id,
            "p_actor_tier": user.account_tier,
        },
    ).execute()

    ver_state = "rejected" if decision == "A" else "approved"
    supabase.table("attendance_days").update(
        {
            "verification_status": ver_state,
            "verification_reason": payload.reason.strip(),
            "approved_by": user.id,
            "approved_at": datetime.now(timezone.utc).isoformat(),
        }
    ).eq("tenant_id", t_id).eq("employee_id", payload.employee_id).eq(
        "attendance_date", payload.attendance_date.isoformat()
    ).execute()

    # Recompute streaks so breaking a streak clears CONSECUTIVE_ABSENT / CONSECUTIVE_NV
    from app.services.punch_service import apply_consecutive_streak_flags
    recent = (
        supabase.table("attendance_days")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", payload.employee_id)
        .eq("attendance_site_id", payload.attendance_site_id)
        .execute()
        .data
        or []
    )
    changed = apply_consecutive_streak_flags(recent)
    for ch in changed:
        supabase.table("attendance_days").update({"flags": ch["flags"]}).eq("id", ch["id"]).execute()

    return {
        "approved": decision != "A",
        "decision": decision,
        "result": (rpc_res.data or [{}])[0] if isinstance(rpc_res.data, list) else rpc_res.data,
    }


@router.get("/grid/audit")
def list_attendance_day_audit(
    employee_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    attendance_date: Optional[date] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    q = (
        supabase.table("attendance_audit")
        .select("*")
        .eq("tenant_id", t_id)
        .order("created_at", desc=True)
        .limit(50)
    )
    if employee_id:
        q = q.eq("employee_id", employee_id)
    if attendance_site_id:
        q = q.eq("attendance_site_id", attendance_site_id)
    if attendance_date:
        q = q.eq("attendance_date", attendance_date.isoformat())
    return {"audit": q.execute().data or []}


@router.get("/holidays")
def list_site_holidays(
    month: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    q = (
        supabase.table("site_holidays")
        .select("*")
        .eq("tenant_id", t_id)
        .order("holiday_date")
    )
    if month:
        q = q.gte("holiday_date", f"{month}-01").lte("holiday_date", f"{month}-31")
    return {"holidays": q.execute().data or []}


@router.post("/holidays", status_code=status.HTTP_201_CREATED)
def create_site_holiday(
    payload: HolidayCreateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    if not (user.is_admin or user.has_permission("attendance:edit")):
        raise HTTPException(status_code=403, detail="HR or Admin permission required to manage holidays.")
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    res = (
        supabase.table("site_holidays")
        .insert(
            {
                "tenant_id": t_id,
                "client_id": payload.client_id,
                "attendance_site_id": payload.attendance_site_id,
                "holiday_date": payload.holiday_date.isoformat(),
                "name": payload.name.strip(),
            }
        )
        .execute()
    )
    return {"holiday": res.data[0]}


@router.delete("/holidays/{holiday_id}")
def delete_site_holiday(
    holiday_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    if not (user.is_admin or user.has_permission("attendance:edit")):
        raise HTTPException(status_code=403, detail="HR or Admin permission required to manage holidays.")
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    supabase.table("site_holidays").delete().eq("tenant_id", t_id).eq("id", holiday_id).execute()
    return {"deleted": True}


# ------------------------------------------------------------------------------
# 6. Phase 3: Versioned Shift Rules (Resolve, History, Create Version)
# ------------------------------------------------------------------------------

class ShiftRuleCreateRequest(BaseModel):
    scope: str = Field(..., description="tenant | client | client_position | site | site_position | employee")
    client_id: Optional[str] = None
    attendance_site_id: Optional[str] = None
    position_id: Optional[str] = None
    employee_id: Optional[str] = None
    effective_from: date
    config: Dict[str, Any] = Field(default_factory=dict)


@router.get("/shift-rules/resolve")
def resolve_effective_shift_rule(
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    as_of: Optional[date] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    try:
        rows = (
            supabase.table("shift_rules")
            .select("*")
            .eq("tenant_id", t_id)
            .execute()
            .data
            or []
        )
    except Exception:
        rows = []
    return resolve_shift_rule(
        rules_rows=rows,
        tenant_id=t_id,
        client_id=client_id,
        attendance_site_id=attendance_site_id,
        position_id=position_id,
        employee_id=employee_id,
        target_date=as_of,
    )


@router.get("/shift-rules/versions")
def list_shift_rule_versions(
    scope: str,
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_attendance_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    skey = build_scope_key(scope, t_id, client_id, attendance_site_id, position_id, employee_id)
    supabase = get_supabase()
    try:
        res = (
            supabase.table("shift_rules")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("scope", scope)
            .eq("scope_key", skey)
            .order("version", desc=True)
            .execute()
        )
        return {"versions": res.data or []}
    except Exception:
        return {"versions": []}


@router.post("/shift-rules", status_code=status.HTTP_201_CREATED)
def create_shift_rule_version_endpoint(
    payload: ShiftRuleCreateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Only Admins can create or edit shift rules.",
        )
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    rule = create_shift_rule_version(
        supabase=supabase,
        tenant_id=t_id,
        scope=payload.scope,
        config=payload.config,
        effective_from=payload.effective_from,
        actor_user_id=user.id,
        client_id=payload.client_id,
        attendance_site_id=payload.attendance_site_id,
        position_id=payload.position_id,
        employee_id=payload.employee_id,
    )
    return {"rule": rule}
