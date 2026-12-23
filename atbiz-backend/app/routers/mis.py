import calendar
import csv
import io
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user, resolve_tenant_id

router = APIRouter(prefix="/api/mis", tags=["MIS & Reports"])

EXIT_STATUSES = {"terminated", "resigned"}


def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str] = None) -> str:
    return resolve_tenant_id(user, tenant_id)


def _csv_safe(val: Any) -> Any:
    """Prevent CSV/Excel formula injection on string cells."""
    if val is None or isinstance(val, (int, float)):
        return val
    s = str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{s}"
    return s


def _require_mis_view(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("mis") or user.has_permission("mis:view"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: MIS & Reports module permission required.",
    )


def _require_mis_export(user: AuthUser) -> None:
    if user.is_admin or user.has_permission("mis:export") or user.can_access_module("mis"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: MIS export permission required.",
    )


def _parse_month_range(month: Optional[str]) -> Tuple[str, date, date]:
    if not month:
        today = date.today()
        month_str = today.strftime("%Y-%m")
    else:
        month_str = month.strip()
        try:
            datetime.strptime(month_str, "%Y-%m")
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="Invalid month format. Expected YYYY-MM (e.g. 2026-12).",
            )
    year, mon = map(int, month_str.split("-"))
    last_day = calendar.monthrange(year, mon)[1]
    return month_str, date(year, mon, 1), date(year, mon, last_day)


def _safe_date(val: Any) -> Optional[date]:
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except ValueError:
        return None


def _effective_exit_date(emp: Dict[str, Any]) -> Optional[date]:
    if emp.get("exit_date"):
        return _safe_date(emp.get("exit_date"))
    if (emp.get("status") or "").lower() in EXIT_STATUSES:
        # Fallback for records marked exited before migration 37 was applied
        return _safe_date(emp.get("updated_at"))
    return None


def _calc_attrition(left_count: int, opening: int, closing: int) -> float:
    avg_hc = (opening + closing) / 2.0
    if avg_hc <= 0:
        return 0.0
    return round((left_count / avg_hc) * 100.0, 1)


def _build_monthly_mis(
    supabase: Any,
    tenant_id: str,
    month_str: str,
    month_start: date,
    month_end: date,
    client_id_filter: Optional[str] = None,
    site_id_filter: Optional[str] = None,
) -> Dict[str, Any]:
    clients_res = (
        supabase.table("clients")
        .select("id, name")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    clients_map: Dict[str, str] = {
        c["id"]: c.get("name") or "Unnamed Client" for c in (clients_res.data or [])
    }

    sites_res = (
        supabase.table("client_sites")
        .select("id, client_id, site_name, state")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    sites_map: Dict[str, Dict[str, Any]] = {
        s["id"]: s for s in (sites_res.data or [])
    }

    att_sites_res = (
        supabase.table("attendance_sites")
        .select("id, name, address, state")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    att_sites_map: Dict[str, Dict[str, Any]] = {
        s["id"]: s for s in (att_sites_res.data or [])
    }

    # Fetch employees & assignments
    emp_res = (
        supabase.table("employees")
        .select("*")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    employees = emp_res.data or []

    assign_res = (
        supabase.table("employee_assignments")
        .select("id, employee_id, client_id, site_id, attendance_site_id, site_address, designation, start_date, end_date, status, created_at")
        .eq("tenant_id", tenant_id)
        .order("created_at", desc=True)
        .execute()
    )
    assign_by_emp: Dict[str, List[Dict[str, Any]]] = {}
    for a in assign_res.data or []:
        assign_by_emp.setdefault(a["employee_id"], []).append(a)

    # Fetch applications, offers, onboarding_cases
    apps_res = (
        supabase.table("applications")
        .select("id, client_id, site_id, stage, status, created_at")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    applications = apps_res.data or []

    offers_res = (
        supabase.table("offers")
        .select("id, client_id, site_id, offer_status, joining_date, created_at, updated_at")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    offers = offers_res.data or []

    onb_res = (
        supabase.table("onboarding_cases")
        .select("id, client_id, site_id, overall_status, target_joining_date, created_at, updated_at")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    onboarding_cases = onb_res.data or []

    # Optional attendance summary for the month
    att_present = 0
    att_absent = 0
    att_leave = 0
    att_half = 0
    try:
        att_res = (
            supabase.table("attendance_days")
            .select("client_id, attendance_date, status")
            .eq("tenant_id", tenant_id)
            .gte("attendance_date", month_start.isoformat())
            .lte("attendance_date", month_end.isoformat())
            .execute()
        )
        for row in att_res.data or []:
            if client_id_filter and row.get("client_id") != client_id_filter:
                continue
            st = (row.get("status") or "").upper()
            if st == "P":
                att_present += 1
            elif st == "A":
                att_absent += 1
            elif st == "L":
                att_leave += 1
            elif st == "H":
                att_half += 1
    except Exception:
        pass

    def _matches_scope(c_id: Optional[str], s_id: Optional[str]) -> bool:
        if client_id_filter and c_id != client_id_filter:
            return False
        if site_id_filter and s_id != site_id_filter:
            return False
        return True

    def _empty_bucket(c_id: Optional[str], s_id: Optional[str] = None) -> Dict[str, Any]:
        c_name = clients_map.get(c_id, "Unassigned") if c_id else "Unassigned"
        s_name = (
            (sites_map.get(s_id, {}).get("site_name") or "Unassigned")
            if s_id
            else "All Sites"
        )
        return {
            "client_id": c_id,
            "client_name": c_name,
            "site_id": s_id,
            "site_name": s_name,
            "candidates_received": 0,
            "offers_issued": 0,
            "offers_sent": 0,
            "offers_accepted": 0,
            "onboarding_pending": 0,
            "opening_headcount": 0,
            "onboarded_count": 0,
            "joined_count": 0,
            "left_count": 0,
            "resigned_count": 0,
            "terminated_count": 0,
            "net_change": 0,
            "closing_headcount": 0,
            "current_headcount": 0,
            "attrition_rate_pct": 0.0,
        }

    client_buckets: Dict[str, Dict[str, Any]] = {}
    site_buckets: Dict[str, Dict[str, Any]] = {}

    def _get_buckets(c_id: Optional[str], s_id: Optional[str]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        ck = c_id or "unassigned"
        if ck not in client_buckets:
            client_buckets[ck] = _empty_bucket(c_id, None)
        sk = f"{ck}::{s_id or 'unassigned'}"
        if sk not in site_buckets:
            site_buckets[sk] = _empty_bucket(c_id, s_id)
        return client_buckets[ck], site_buckets[sk]

    # 1. Candidates / Applications received in month
    candidates_received = 0
    screened_count = 0
    for app in applications:
        c_id = app.get("client_id")
        s_id = app.get("site_id")
        if not _matches_scope(c_id, s_id):
            continue
        created_d = _safe_date(app.get("created_at"))
        if created_d and month_start <= created_d <= month_end:
            candidates_received += 1
            cb, sb = _get_buckets(c_id, s_id)
            cb["candidates_received"] += 1
            sb["candidates_received"] += 1
            if (app.get("stage") or "applied") != "applied":
                screened_count += 1

    # 2. Offers sent & accepted in month
    offers_issued = 0
    offers_sent = 0
    offers_accepted = 0
    for off in offers:
        c_id = off.get("client_id")
        s_id = off.get("site_id")
        if not _matches_scope(c_id, s_id):
            continue
        ost = (off.get("offer_status") or "").lower()
        if ost == "cancelled":
            continue
        created_d = _safe_date(off.get("created_at"))
        if created_d and month_start <= created_d <= month_end:
            offers_issued += 1
            cb, sb = _get_buckets(c_id, s_id)
            cb["offers_issued"] += 1
            sb["offers_issued"] += 1
            if ost in {"sent", "accepted", "rejected", "expired"}:
                offers_sent += 1
                cb["offers_sent"] += 1
                sb["offers_sent"] += 1
        if ost == "accepted":
            acc_d = _safe_date(off.get("updated_at")) or created_d
            if acc_d and month_start <= acc_d <= month_end:
                offers_accepted += 1
                cb, sb = _get_buckets(c_id, s_id)
                cb["offers_accepted"] += 1
                sb["offers_accepted"] += 1

    # 3. Onboarding pending (current snapshot) & Onboarded (approved in month)
    onboarding_pending = 0
    onboarded_count = 0
    for oc in onboarding_cases:
        c_id = oc.get("client_id")
        s_id = oc.get("site_id")
        if not _matches_scope(c_id, s_id):
            continue
        ost = (oc.get("overall_status") or "").lower()
        oc_created_d = _safe_date(oc.get("created_at"))
        if ost in {"documents_pending", "under_review", "verified"}:
            if oc_created_d and oc_created_d <= month_end:
                onboarding_pending += 1
                cb, sb = _get_buckets(c_id, s_id)
                cb["onboarding_pending"] += 1
                sb["onboarding_pending"] += 1
        elif ost == "approved":
            app_d = _safe_date(oc.get("updated_at")) or _safe_date(oc.get("created_at"))
            if app_d and month_start <= app_d <= month_end:
                onboarded_count += 1
                cb, sb = _get_buckets(c_id, s_id)
                cb["onboarded_count"] += 1
                sb["onboarded_count"] += 1

    # 4. Employees: Opening, Joined, Left, Current Headcount
    opening_headcount = 0
    joined_count = 0
    left_count = 0
    resigned_count = 0
    terminated_count = 0
    closing_headcount = 0

    onboarded_employees: List[Dict[str, Any]] = []
    exited_employees: List[Dict[str, Any]] = []

    for emp in employees:
        emp_assigns = assign_by_emp.get(emp["id"], [])
        primary_assign = next(
            (a for a in emp_assigns if a.get("status") == "active"),
            emp_assigns[0] if emp_assigns else {},
        )
        c_id = primary_assign.get("client_id")
        s_id = primary_assign.get("site_id")
        if not _matches_scope(c_id, s_id):
            continue

        doj = _safe_date(emp.get("date_of_joining"))
        exit_d = _effective_exit_date(emp)
        emp_status = (emp.get("status") or "active").lower()

        cb, sb = _get_buckets(c_id, s_id)

        # Opening headcount: joined before month_start and not exited before month_start
        if doj and doj < month_start and (exit_d is None or exit_d >= month_start):
            opening_headcount += 1
            cb["opening_headcount"] += 1
            sb["opening_headcount"] += 1

        # Closing / Current headcount: joined on/before month_end and not exited on/before month_end
        if doj and doj <= month_end and (exit_d is None or exit_d > month_end):
            closing_headcount += 1
            cb["closing_headcount"] += 1
            sb["closing_headcount"] += 1
            cb["current_headcount"] += 1
            sb["current_headcount"] += 1

        full_name = " ".join(
            p for p in [emp.get("first_name"), emp.get("last_name")] if p
        ).strip() or "Unnamed"
        c_name = clients_map.get(c_id, "Unassigned") if c_id else "Unassigned"
        s_name = sites_map.get(s_id, {}).get("site_name", "Unassigned") if s_id else "Unassigned"
        as_id = primary_assign.get("attendance_site_id")
        att_row = att_sites_map.get(as_id, {}) if as_id else {}
        emp_state = att_row.get("state") or (sites_map.get(s_id, {}).get("state") if s_id else None) or s_name
        emp_site_addr = att_row.get("address") or primary_assign.get("site_address") or s_name

        # Joined in month
        if doj and month_start <= doj <= month_end:
            joined_count += 1
            cb["joined_count"] += 1
            sb["joined_count"] += 1
            onboarded_employees.append(
                {
                    "employee_id": emp["id"],
                    "employee_code": emp.get("employee_code") or "",
                    "full_name": full_name,
                    "phone": emp.get("phone") or "",
                    "client_id": c_id,
                    "client_name": c_name,
                    "site_id": s_id,
                    "site_name": s_name,
                    "state_name": emp_state,
                    "site_address": emp_site_addr,
                    "designation": primary_assign.get("designation") or "Employee",
                    "date_of_joining": doj.isoformat(),
                    "status": emp_status,
                }
            )

        # Left in month
        if emp_status in EXIT_STATUSES and exit_d and month_start <= exit_d <= month_end:
            left_count += 1
            cb["left_count"] += 1
            sb["left_count"] += 1
            if emp_status == "resigned":
                resigned_count += 1
                cb["resigned_count"] += 1
                sb["resigned_count"] += 1
            elif emp_status == "terminated":
                terminated_count += 1
                cb["terminated_count"] += 1
                sb["terminated_count"] += 1

            exited_employees.append(
                {
                    "employee_id": emp["id"],
                    "employee_code": emp.get("employee_code") or "",
                    "full_name": full_name,
                    "phone": emp.get("phone") or "",
                    "client_id": c_id,
                    "client_name": c_name,
                    "site_id": s_id,
                    "site_name": s_name,
                    "state_name": emp_state,
                    "site_address": emp_site_addr,
                    "designation": primary_assign.get("designation") or "Employee",
                    "date_of_joining": doj.isoformat() if doj else None,
                    "exit_date": exit_d.isoformat(),
                    "exit_reason": emp.get("exit_reason") or "",
                    "status": emp_status,
                }
            )

    for bucket in list(client_buckets.values()) + list(site_buckets.values()):
        bucket["net_change"] = bucket["joined_count"] - bucket["left_count"]
        bucket["attrition_rate_pct"] = _calc_attrition(
            bucket["left_count"], bucket["opening_headcount"], bucket["closing_headcount"]
        )

    by_client = sorted(
        client_buckets.values(),
        key=lambda b: (-b["closing_headcount"], -b["candidates_received"], b["client_name"]),
    )
    by_site = sorted(
        site_buckets.values(),
        key=lambda b: (b["client_name"], -b["closing_headcount"], b["site_name"]),
    )
    onboarded_employees.sort(key=lambda r: (r["date_of_joining"], r["full_name"]), reverse=True)
    exited_employees.sort(key=lambda r: (r["exit_date"], r["full_name"]), reverse=True)

    clients_list = sorted(
        [{"id": cid, "name": cname} for cid, cname in clients_map.items()],
        key=lambda x: x["name"],
    )
    sites_list = sorted(
        [
            {"id": sid, "client_id": s.get("client_id"), "site_name": s.get("site_name") or "Unnamed"}
            for sid, s in sites_map.items()
        ],
        key=lambda x: x["site_name"],
    )

    return {
        "month": month_str,
        "month_start": month_start.isoformat(),
        "month_end": month_end.isoformat(),
        "summary": {
            "candidates_received": candidates_received,
            "screened_count": screened_count,
            "offers_issued": offers_issued,
            "offers_sent": offers_sent,
            "offers_accepted": offers_accepted,
            "onboarding_pending": onboarding_pending,
            "opening_headcount": opening_headcount,
            "onboarded_count": onboarded_count,
            "joined_count": joined_count,
            "left_count": left_count,
            "resigned_count": resigned_count,
            "terminated_count": terminated_count,
            "net_change": joined_count - left_count,
            "closing_headcount": closing_headcount,
            "current_headcount": closing_headcount,
            "attrition_rate_pct": _calc_attrition(left_count, opening_headcount, closing_headcount),
            "attendance_present_days": att_present,
            "attendance_absent_days": att_absent,
            "attendance_leave_days": att_leave,
            "attendance_half_days": att_half,
        },
        "by_client": by_client,
        "by_site": by_site,
        "onboarded_employees": onboarded_employees,
        "exited_employees": exited_employees,
        "filters": {
            "clients": clients_list,
            "sites": sites_list,
        },
    }


@router.get("/monthly")
def get_monthly_mis(
    month: Optional[str] = Query(default=None, description="Month in YYYY-MM format"),
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_mis_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    month_str, month_start, month_end = _parse_month_range(month)
    supabase = get_supabase()
    return _build_monthly_mis(
        supabase=supabase,
        tenant_id=t_id,
        month_str=month_str,
        month_start=month_start,
        month_end=month_end,
        client_id_filter=client_id,
        site_id_filter=site_id,
    )


@router.get("/monthly/export")
def export_monthly_mis_csv(
    month: Optional[str] = Query(default=None, description="Month in YYYY-MM format"),
    section: str = Query(default="summary", pattern="^(summary|sites|onboarded|exits)$"),
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_mis_export(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    month_str, month_start, month_end = _parse_month_range(month)
    supabase = get_supabase()
    report = _build_monthly_mis(
        supabase=supabase,
        tenant_id=t_id,
        month_str=month_str,
        month_start=month_start,
        month_end=month_end,
        client_id_filter=client_id,
        site_id_filter=site_id,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)

    if section == "summary":
        writer.writerow([
            "Month",
            "Client",
            "Applied",
            "Offer Sent",
            "Accepted",
            "Onboarded",
            "Joined",
            "Left",
            "Current Headcount",
        ])
        for row in report["by_client"]:
            writer.writerow([
                month_str,
                row["client_name"],
                row["candidates_received"],
                row["offers_sent"],
                row["offers_accepted"],
                row["onboarded_count"],
                row["joined_count"],
                row["left_count"],
                row["current_headcount"],
            ])
        s = report["summary"]
        writer.writerow([
            month_str,
            "AT BiZ Total",
            s["candidates_received"],
            s["offers_sent"],
            s["offers_accepted"],
            s["onboarded_count"],
            s["joined_count"],
            s["left_count"],
            s["current_headcount"],
        ])
    elif section == "sites":
        writer.writerow([
            "Month",
            "Client",
            "Site",
            "Applied",
            "Offer Sent",
            "Accepted",
            "Onboarded",
            "Joined",
            "Left",
            "Current Headcount",
        ])
        for row in report["by_site"]:
            writer.writerow([
                month_str,
                row["client_name"],
                row["site_name"],
                row["candidates_received"],
                row["offers_sent"],
                row["offers_accepted"],
                row["onboarded_count"],
                row["joined_count"],
                row["left_count"],
                row["current_headcount"],
            ])
        s = report["summary"]
        writer.writerow([
            month_str,
            "AT BiZ Total",
            "All Sites",
            s["candidates_received"],
            s["offers_sent"],
            s["offers_accepted"],
            s["onboarded_count"],
            s["joined_count"],
            s["left_count"],
            s["current_headcount"],
        ])
    elif section == "onboarded":
        writer.writerow([
            "Month",
            "Employee Code",
            "Full Name",
            "Phone",
            "Client",
            "Site",
            "Designation",
            "Date of Joining",
            "Status",
        ])
        for row in report["onboarded_employees"]:
            writer.writerow([
                month_str,
                row["employee_code"],
                row["full_name"],
                row["phone"],
                row["client_name"],
                row["site_name"],
                row["designation"],
                row["date_of_joining"],
                row["status"],
            ])
    elif section == "exits":
        writer.writerow([
            "Month",
            "Employee Code",
            "Full Name",
            "Phone",
            "Client",
            "Site",
            "Designation",
            "Date of Joining",
            "Exit Date",
            "Exit Type",
            "Exit Reason",
        ])
        for row in report["exited_employees"]:
            writer.writerow([
                month_str,
                row["employee_code"],
                row["full_name"],
                row["phone"],
                row["client_name"],
                row["site_name"],
                row["designation"],
                row["date_of_joining"] or "",
                row["exit_date"],
                row["status"],
                row["exit_reason"],
            ])

    buf.seek(0)
    filename = f"mis_{section}_{month_str}.csv"
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _build_headcount_gap_mis(
    supabase: Any,
    tenant_id: str,
    client_id_filter: Optional[str] = None,
    state_site_id_filter: Optional[str] = None,
    attendance_site_id_filter: Optional[str] = None,
    position_id_filter: Optional[str] = None,
    position_name_filter: Optional[str] = None,
) -> Dict[str, Any]:
    """Build State -> Site -> Position headcount and gap report without returning PII."""
    clients_res = (
        supabase.table("clients")
        .select("id, name")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    clients_map: Dict[str, str] = {
        c["id"]: c.get("name") or "Unnamed Client" for c in (clients_res.data or [])
    }

    states_res = (
        supabase.table("client_sites")
        .select("id, client_id, site_name, state")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    states_map: Dict[str, Dict[str, Any]] = {
        s["id"]: s for s in (states_res.data or [])
    }

    att_sites_res = (
        supabase.table("attendance_sites")
        .select("id, client_id, state_site_id, state, code, name, address, status")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    att_sites_map: Dict[str, Dict[str, Any]] = {}
    sites_filter: List[Dict[str, Any]] = []
    for s in att_sites_res.data or []:
        if (s.get("name") or "").startswith("[Merged]"):
            continue
        if client_id_filter and s.get("client_id") != client_id_filter:
            continue
        if state_site_id_filter and s.get("state_site_id") != state_site_id_filter:
            continue
        sites_filter.append(
            {
                "id": s["id"],
                "name": s.get("name") or s.get("address") or "Unnamed Site",
                "state_site_id": s.get("state_site_id"),
            }
        )
        if attendance_site_id_filter and s["id"] != attendance_site_id_filter:
            continue
        att_sites_map[s["id"]] = s
    sites_filter.sort(key=lambda x: x["name"].lower())

    positions_res = (
        supabase.table("positions")
        .select("id, client_id, code, name, status")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    positions_map: Dict[str, Dict[str, Any]] = {
        p["id"]: p for p in (positions_res.data or [])
    }

    # Drive folder structure positions (applications.role_name per client + state)
    apps_res = (
        supabase.table("applications")
        .select("client_id, site_id, role_name")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    drive_positions_by_state: Dict[str, set] = {}
    drive_positions_all: Dict[str, str] = {}
    for app_row in apps_res.data or []:
        c_id = app_row.get("client_id")
        st_id = app_row.get("site_id")
        r_name = (app_row.get("role_name") or "").strip()
        if not r_name:
            continue
        if client_id_filter and c_id != client_id_filter:
            continue
        if state_site_id_filter and st_id != state_site_id_filter:
            continue
        drive_positions_all.setdefault(r_name.lower(), r_name)
        if st_id:
            drive_positions_by_state.setdefault(st_id, set()).add(r_name)

    def _resolve_pos_name(pos_id: Optional[str], fallback_name: Optional[str] = None) -> str:
        if pos_id and pos_id in positions_map:
            return (positions_map[pos_id].get("name") or "").strip() or (fallback_name or "").strip() or "Unassigned"
        return (fallback_name or "").strip() or "Unassigned"

    def _pos_matches_filter(pos_id: Optional[str], pos_name: str) -> bool:
        if position_id_filter and pos_id != position_id_filter:
            return False
        if position_name_filter and pos_name.strip().lower() != position_name_filter.strip().lower():
            return False
        return True

    sp_res = (
        supabase.table("site_positions")
        .select("attendance_site_id, position_id, headcount_required")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    required_map: Dict[Tuple[str, str], int] = {}
    pos_meta_by_key: Dict[Tuple[str, str], Dict[str, str]] = {}
    for row in sp_res.data or []:
        as_id = row.get("attendance_site_id")
        pos_id = row.get("position_id")
        if not as_id or as_id not in att_sites_map:
            continue
        pos_name = _resolve_pos_name(pos_id)
        if not _pos_matches_filter(pos_id, pos_name):
            continue
        pos_key = pos_name.lower()
        required_map[(as_id, pos_key)] = required_map.get((as_id, pos_key), 0) + int(row.get("headcount_required") or 0)
        pos_meta_by_key[(as_id, pos_key)] = {
            "position_id": pos_id or pos_key,
            "position_code": (positions_map.get(pos_id or "", {}).get("code") or ""),
            "position_name": pos_name,
        }

    assign_res = (
        supabase.table("employee_assignments")
        .select("client_id, site_id, attendance_site_id, position_id, designation, site_address, status")
        .eq("tenant_id", tenant_id)
        .eq("status", "active")
        .execute()
    )
    actual_map: Dict[Tuple[str, str], int] = {}
    unmapped_actual = 0
    for a in assign_res.data or []:
        c_id = a.get("client_id")
        st_id = a.get("site_id")
        as_id = a.get("attendance_site_id")
        pos_id = a.get("position_id")
        pos_name = _resolve_pos_name(pos_id, a.get("designation"))
        if client_id_filter and c_id != client_id_filter:
            continue
        if state_site_id_filter and st_id != state_site_id_filter:
            continue
        if attendance_site_id_filter and as_id != attendance_site_id_filter:
            continue
        if not _pos_matches_filter(pos_id, pos_name):
            continue
        if pos_name != "Unassigned":
            drive_positions_all.setdefault(pos_name.lower(), pos_name)
        if not as_id or as_id not in att_sites_map or pos_name == "Unassigned":
            unmapped_actual += 1
            continue
        pos_key = pos_name.lower()
        key = (as_id, pos_key)
        actual_map[key] = actual_map.get(key, 0) + 1
        pos_meta_by_key.setdefault(
            key,
            {
                "position_id": pos_id or pos_key,
                "position_code": (positions_map.get(pos_id or "", {}).get("code") or ""),
                "position_name": pos_name,
            },
        )

    all_keys = set(required_map.keys()) | set(actual_map.keys())

    # Also include Drive positions per state for sites that don't have targets/actuals yet
    for as_id, site_row in att_sites_map.items():
        st_id = site_row.get("state_site_id")
        for r_name in drive_positions_by_state.get(st_id, set()):
            if not _pos_matches_filter(None, r_name):
                continue
            pos_key = r_name.lower()
            key = (as_id, pos_key)
            all_keys.add(key)
            pos_meta_by_key.setdefault(
                key,
                {
                    "position_id": pos_key,
                    "position_code": "",
                    "position_name": r_name,
                },
            )

    # Group by state_site_id -> attendance_site_id -> position_id
    state_buckets: Dict[str, Dict[str, Any]] = {}
    global_pos_totals: Dict[str, Dict[str, Any]] = {}

    # Seed states that have attendance_sites even if no positions configured yet
    for as_id, site_row in att_sites_map.items():
        st_id = site_row["state_site_id"]
        st_info = states_map.get(st_id, {})
        c_id = site_row.get("client_id") or st_info.get("client_id") or ""
        if st_id not in state_buckets:
            state_buckets[st_id] = {
                "state_site_id": st_id,
                "state_name": site_row.get("state") or st_info.get("state") or st_info.get("site_name") or "Unknown State",
                "client_id": c_id,
                "client_name": clients_map.get(c_id, "Unnamed Client"),
                "sites": {},
                "positions": {},
                "required": 0,
                "actual": 0,
                "gap": 0,
            }
        state_buckets[st_id]["sites"].setdefault(
            as_id,
            {
                "attendance_site_id": as_id,
                "site_code": site_row.get("code") or "",
                "site_name": site_row.get("name") or "Unnamed Site",
                "site_address": site_row.get("address") or "",
                "site_status": site_row.get("status") or "DRAFT",
                "required": 0,
                "actual": 0,
                "gap": 0,
                "positions": [],
            },
        )

    for as_id, pos_key in all_keys:
        site_row = att_sites_map.get(as_id)
        if not site_row:
            continue
        st_id = site_row["state_site_id"]
        meta = pos_meta_by_key.get((as_id, pos_key), {})
        pos_id = meta.get("position_id") or pos_key
        pos_code = meta.get("position_code") or ""
        pos_name = meta.get("position_name") or pos_key
        req_cnt = required_map.get((as_id, pos_key), 0)
        act_cnt = actual_map.get((as_id, pos_key), 0)
        gap_cnt = req_cnt - act_cnt

        st_bucket = state_buckets[st_id]
        site_bucket = st_bucket["sites"][as_id]
        site_bucket["positions"].append(
            {
                "position_id": pos_id,
                "position_code": pos_code,
                "position_name": pos_name,
                "required": req_cnt,
                "actual": act_cnt,
                "gap": gap_cnt,
            }
        )
        site_bucket["required"] += req_cnt
        site_bucket["actual"] += act_cnt
        site_bucket["gap"] += gap_cnt

        st_pos = st_bucket["positions"].setdefault(
            pos_key,
            {
                "position_id": pos_id,
                "position_code": pos_code,
                "position_name": pos_name,
                "required": 0,
                "actual": 0,
                "gap": 0,
            },
        )
        st_pos["required"] += req_cnt
        st_pos["actual"] += act_cnt
        st_pos["gap"] += gap_cnt

        st_bucket["required"] += req_cnt
        st_bucket["actual"] += act_cnt
        st_bucket["gap"] += gap_cnt

        g_pos = global_pos_totals.setdefault(
            pos_key,
            {
                "position_id": pos_id,
                "position_code": pos_code,
                "position_name": pos_name,
                "required": 0,
                "actual": 0,
                "gap": 0,
            },
        )
        g_pos["required"] += req_cnt
        g_pos["actual"] += act_cnt
        g_pos["gap"] += gap_cnt

    states_list: List[Dict[str, Any]] = []
    total_sites = 0
    total_required = 0
    total_actual = 0

    for st_bucket in state_buckets.values():
        sites_list = sorted(st_bucket["sites"].values(), key=lambda x: x["site_name"].lower())
        for s_item in sites_list:
            s_item["positions"].sort(key=lambda x: x["position_name"].lower())
        st_positions = sorted(st_bucket["positions"].values(), key=lambda x: x["position_name"].lower())
        total_sites += len(sites_list)
        total_required += st_bucket["required"]
        total_actual += st_bucket["actual"]
        states_list.append(
            {
                "state_site_id": st_bucket["state_site_id"],
                "state_name": st_bucket["state_name"],
                "client_id": st_bucket["client_id"],
                "client_name": st_bucket["client_name"],
                "total_sites": len(sites_list),
                "required": st_bucket["required"],
                "actual": st_bucket["actual"],
                "gap": st_bucket["gap"],
                "positions": st_positions,
                "sites": sites_list,
            }
        )

    states_list.sort(key=lambda x: (x["client_name"].lower(), x["state_name"].lower()))
    by_position = sorted(global_pos_totals.values(), key=lambda x: x["position_name"].lower())

    merged_pos_names: Dict[str, str] = {}
    if not state_site_id_filter:
        for p in positions_map.values():
            if (p.get("status") or "ACTIVE") != "ACTIVE":
                continue
            if client_id_filter and p.get("client_id") and p.get("client_id") != client_id_filter:
                continue
            p_name = (p.get("name") or "").strip()
            if p_name:
                merged_pos_names.setdefault(p_name.lower(), p_name)
    for k, v in drive_positions_all.items():
        merged_pos_names.setdefault(k, v)
    for g_pos in global_pos_totals.values():
        p_name = (g_pos.get("position_name") or "").strip()
        if p_name:
            merged_pos_names.setdefault(p_name.lower(), p_name)

    positions_filter = sorted(
        [{"id": name, "name": name} for name in merged_pos_names.values()],
        key=lambda x: x["name"].lower(),
    )

    return {
        "summary": {
            "total_states": len(states_list),
            "total_sites": total_sites,
            "total_required": total_required,
            "total_actual": total_actual,
            "total_gap": total_required - total_actual,
            "unmapped_actual": unmapped_actual,
        },
        "states": states_list,
        "by_position": by_position,
        "positions": positions_filter,
        "sites": sites_filter,
    }


@router.get("/headcount-gap")
def get_headcount_gap_mis(
    client_id: Optional[str] = None,
    state_site_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    position_name: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_mis_view(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    supabase = get_supabase()
    return _build_headcount_gap_mis(
        supabase=supabase,
        tenant_id=t_id,
        client_id_filter=client_id,
        state_site_id_filter=state_site_id,
        attendance_site_id_filter=attendance_site_id,
        position_id_filter=position_id,
        position_name_filter=position_name,
    )


@router.get("/headcount-gap/export")
def export_headcount_gap_csv(
    client_id: Optional[str] = None,
    state_site_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    position_name: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_mis_export(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    supabase = get_supabase()
    report = _build_headcount_gap_mis(
        supabase=supabase,
        tenant_id=t_id,
        client_id_filter=client_id,
        state_site_id_filter=state_site_id,
        attendance_site_id_filter=attendance_site_id,
        position_id_filter=position_id,
        position_name_filter=position_name,
    )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "Client",
        "State",
        "Site Code",
        "Site Name",
        "Site Address",
        "Position Code",
        "Position",
        "Required Headcount",
        "Actual Headcount",
        "Gap",
    ])
    for st in report["states"]:
        for site in st["sites"]:
            if not site["positions"]:
                writer.writerow([
                    _csv_safe(st["client_name"]),
                    _csv_safe(st["state_name"]),
                    _csv_safe(site["site_code"]),
                    _csv_safe(site["site_name"]),
                    _csv_safe(site.get("site_address") or ""),
                    "",
                    "",
                    site["required"],
                    site["actual"],
                    site["gap"],
                ])
                continue
            for pos in site["positions"]:
                writer.writerow([
                    _csv_safe(st["client_name"]),
                    _csv_safe(st["state_name"]),
                    _csv_safe(site["site_code"]),
                    _csv_safe(site["site_name"]),
                    _csv_safe(site.get("site_address") or ""),
                    _csv_safe(pos["position_code"]),
                    _csv_safe(pos["position_name"]),
                    pos["required"],
                    pos["actual"],
                    pos["gap"],
                ])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="mis_headcount_gap.csv"'},
    )
