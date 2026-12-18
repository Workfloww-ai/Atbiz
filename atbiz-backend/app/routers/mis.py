import calendar
import csv
import io
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user

router = APIRouter(prefix="/api/mis", tags=["MIS & Reports"])

EXIT_STATUSES = {"terminated", "resigned"}


def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str] = None) -> str:
    if user.is_developer and tenant_id:
        return tenant_id
    return user.tenant_id or tenant_id or settings.DEFAULT_TENANT_ID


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
        .select("id, client_id, site_name")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    sites_map: Dict[str, Dict[str, Any]] = {
        s["id"]: s for s in (sites_res.data or [])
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
        .select("id, employee_id, client_id, site_id, designation, start_date, end_date, status, created_at")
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
