import calendar
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException, status

from app.dependencies.auth import AuthUser
from app.services.shift_rules_service import is_weekly_off_date, resolve_shift_rule
from app.services.site_master_service import can_access_attendance_site

WEEKDAY_CODES = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
VALID_DAY_STATUSES = {"P", "H", "A", "L", "WO", "HOL", "MP", "NV"}


def compute_attendance_percentage(p_count: int, h_count: int, a_count: int) -> Optional[float]:
    """
    % = (P + 0.5 * H) / (P + A + H) * 100, rounded to 1 decimal.
    Returns None (displayed as '—') when denominator is 0.
    """
    denom = p_count + a_count + h_count
    if denom <= 0:
        return None
    return round(((p_count + 0.5 * h_count) / denom) * 100.0, 1)


def parse_month_bounds(month_key: Optional[str], today: Optional[date] = None) -> Tuple[str, date, date, int]:
    ref = today or date.today()
    if not month_key:
        year, month = ref.year, ref.month
    else:
        try:
            parts = month_key.strip().split("-")
            year = int(parts[0])
            month = int(parts[1])
            if not (1 <= month <= 12):
                raise ValueError("month out of range")
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")
    days_in_month = calendar.monthrange(year, month)[1]
    start_d = date(year, month, 1)
    end_d = date(year, month, days_in_month)
    return f"{year:04d}-{month:02d}", start_d, end_d, days_in_month


def validate_mark_permission_and_date(
    user: AuthUser,
    site_row: Dict[str, Any],
    target_date: date,
    today: Optional[date] = None,
) -> None:
    """
    Enforce role-based marking rules:
    - No future dates (target_date > today -> 400).
    - Client manager (view only) -> 403.
    - Site supervisor (attendance:log or site.supervisor_id == user.id, without attendance:edit / admin):
      own sites only, today and up to 3 days back.
    - HR (attendance:edit) and tenant_admin / tenant_super_admin / developer:
      any past date or today.
    """
    ref_today = today or date.today()
    if target_date > ref_today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot mark attendance for future dates.",
        )

    if not can_access_attendance_site(user, site_row):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: You do not have access to this site.",
        )

    is_hr_or_admin = user.is_admin or user.has_permission("attendance:edit")
    if is_hr_or_admin:
        return

    is_supervisor = (
        user.has_permission("attendance:log")
        or (site_row.get("supervisor_id") and str(site_row.get("supervisor_id")) == str(user.id))
    )
    if is_supervisor:
        min_allowed = ref_today - timedelta(days=3)
        if target_date < min_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Site supervisors can only mark attendance for today and up to 3 days back.",
            )
        return

    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: View-only role cannot mark or override attendance.",
    )


def build_monthly_attendance_grid(
    supabase: Any,
    tenant_id: str,
    user: AuthUser,
    month_key: Optional[str] = None,
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    search: Optional[str] = None,
    flagged_only: bool = False,
    page: int = 1,
    page_size: int = 25,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    ref_today = today or date.today()
    norm_month, month_start, month_end, days_in_month = parse_month_bounds(month_key, ref_today)

    # 1. Load attendance_sites scoped by tenant & user site access
    sites_q = supabase.table("attendance_sites").select("*").eq("tenant_id", tenant_id)
    if client_id:
        sites_q = sites_q.eq("client_id", client_id)
    if attendance_site_id:
        sites_q = sites_q.eq("id", attendance_site_id)
    raw_sites = sites_q.execute().data or []
    accessible_sites = {
        s["id"]: s for s in raw_sites if can_access_attendance_site(user, s)
    }
    if not accessible_sites:
        return {
            "month": norm_month,
            "days_in_month": days_in_month,
            "today": ref_today.isoformat(),
            "page": page,
            "page_size": page_size,
            "total": 0,
            "rows": [],
        }

    # 2. Load assignments overlapping [month_start, month_end]
    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", tenant_id)
        .in_("attendance_site_id", list(accessible_sites.keys()))
        .execute()
    )
    active_assignments: List[Dict[str, Any]] = []
    for a in assign_res.data or []:
        as_id = a.get("attendance_site_id")
        if not as_id or as_id not in accessible_sites:
            continue
        s_date_raw = a.get("start_date")
        e_date_raw = a.get("end_date")
        s_date = date.fromisoformat(str(s_date_raw)[:10]) if s_date_raw else month_start
        e_date = date.fromisoformat(str(e_date_raw)[:10]) if e_date_raw else None
        if s_date > month_end:
            continue
        if e_date and e_date < month_start:
            continue
        active_assignments.append({**a, "_start": s_date, "_end": e_date})

    if not active_assignments:
        return {
            "month": norm_month,
            "days_in_month": days_in_month,
            "today": ref_today.isoformat(),
            "page": page,
            "page_size": page_size,
            "total": 0,
            "rows": [],
        }

    emp_ids = list({a["employee_id"] for a in active_assignments})
    emp_res = (
        supabase.table("employees")
        .select("id, employee_code, first_name, last_name, phone, status")
        .eq("tenant_id", tenant_id)
        .in_("id", emp_ids)
        .execute()
    )
    emp_map = {e["id"]: e for e in (emp_res.data or [])}

    clients_res = supabase.table("clients").select("id, name").eq("tenant_id", tenant_id).execute()
    clients_map = {c["id"]: c["name"] for c in (clients_res.data or [])}

    # Filter & sort assignments by Client -> Site Address -> Employee Name
    search_q = (search or "").strip().lower()
    filtered_assignments: List[Dict[str, Any]] = []
    for a in active_assignments:
        emp = emp_map.get(a["employee_id"])
        if not emp:
            continue
        site = accessible_sites[a["attendance_site_id"]]
        c_name = clients_map.get(a["client_id"], "Client")
        full_name = f"{emp.get('first_name') or ''} {emp.get('last_name') or ''}".strip() or "Employee"
        if search_q:
            hay = " ".join([
                full_name,
                emp.get("employee_code", ""),
                emp.get("phone", ""),
                c_name,
                site.get("address", ""),
                site.get("name", ""),
            ]).lower()
            if search_q not in hay:
                continue
        filtered_assignments.append({
            **a,
            "_emp": emp,
            "_site": site,
            "_client_name": c_name,
            "_emp_name": full_name,
        })

    filtered_assignments.sort(
        key=lambda x: (
            x["_client_name"].lower(),
            (x["_site"].get("address") or x["_site"].get("name") or "").lower(),
            x["_emp_name"].lower(),
        )
    )

    total = len(filtered_assignments)
    offset = max(0, (page - 1) * page_size)
    page_items = filtered_assignments[offset : offset + page_size]

    if not page_items:
        return {
            "month": norm_month,
            "days_in_month": days_in_month,
            "today": ref_today.isoformat(),
            "page": page,
            "page_size": page_size,
            "total": total,
            "rows": [],
        }

    page_emp_ids = list({x["employee_id"] for x in page_items})
    days_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    try:
        days_res = (
            supabase.table("attendance_days")
            .select("*")
            .eq("tenant_id", tenant_id)
            .in_("employee_id", page_emp_ids)
            .gte("attendance_date", month_start.isoformat())
            .lte("attendance_date", month_end.isoformat())
            .execute()
        )
        for drow in days_res.data or []:
            days_map[(drow["employee_id"], str(drow["attendance_date"])[:10])] = drow
    except Exception:
        days_map = {}

    holidays_list: List[Dict[str, Any]] = []
    try:
        holidays_res = (
            supabase.table("site_holidays")
            .select("client_id, attendance_site_id, holiday_date, name")
            .eq("tenant_id", tenant_id)
            .gte("holiday_date", month_start.isoformat())
            .lte("holiday_date", month_end.isoformat())
            .execute()
        )
        holidays_list = holidays_res.data or []
    except Exception:
        holidays_list = []

    shift_rules_rows: List[Dict[str, Any]] = []
    try:
        sr_res = (
            supabase.table("shift_rules")
            .select("*")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        shift_rules_rows = sr_res.data or []
    except Exception:
        shift_rules_rows = []

    rows: List[Dict[str, Any]] = []
    for item in page_items:
        emp = item["_emp"]
        site = item["_site"]
        s_date: date = item["_start"]
        e_date: Optional[date] = item["_end"]
        weekly_offs: Set[str] = set(site.get("weekly_off_days") or ["SUN"])

        site_holidays: Dict[str, str] = {}
        for h in holidays_list:
            h_site = h.get("attendance_site_id")
            h_client = h.get("client_id")
            if h_site and h_site != site["id"]:
                continue
            if h_client and h_client != site["client_id"]:
                continue
            site_holidays[str(h["holiday_date"])[:10]] = h.get("name") or "Holiday"

        cells: Dict[str, Dict[str, Any]] = {}
        p_cnt = h_cnt = a_cnt = l_cnt = nv_cnt = flags_cnt = 0

        for day_num in range(1, days_in_month + 1):
            cur_d = date(month_start.year, month_start.month, day_num)
            d_iso = cur_d.isoformat()

            if cur_d > ref_today or cur_d < s_date or (e_date and cur_d > e_date):
                cells[d_iso] = {"status": "", "editable": False, "is_blank": True}
                continue

            rec = days_map.get((emp["id"], d_iso))
            if rec and rec.get("attendance_site_id") == site["id"]:
                st = rec["status"]
                is_late = bool(rec.get("is_late"))
                flags = rec.get("flags") or []
                is_manual = bool(rec.get("is_manual"))
                reason = rec.get("manual_reason") or rec.get("verification_reason")
                ver_status = rec.get("verification_status") or "verified"
            elif d_iso in site_holidays:
                st = "HOL"
                is_late = False
                flags = []
                is_manual = False
                reason = site_holidays[d_iso]
                ver_status = "verified"
            else:
                resolved_rule = resolve_shift_rule(
                    shift_rules_rows,
                    tenant_id=tenant_id,
                    client_id=site["client_id"],
                    attendance_site_id=site["id"],
                    position_id=item.get("position_id"),
                    employee_id=emp["id"],
                    target_date=cur_d,
                )
                wo_pattern = resolved_rule["effective"].get("weekly_off_pattern")
                if is_weekly_off_date(cur_d, wo_pattern):
                    st = "WO"
                else:
                    st = ""
                is_late = False
                flags = []
                is_manual = False
                reason = None
                ver_status = "verified"

            if st == "P":
                p_cnt += 1
            elif st == "H":
                h_cnt += 1
            elif st == "A":
                a_cnt += 1
            elif st == "L":
                l_cnt += 1
            elif st == "NV":
                nv_cnt += 1

            if is_late or len(flags) > 0:
                flags_cnt += 1

            cells[d_iso] = {
                "status": st,
                "is_late": is_late,
                "flags": flags,
                "is_manual": is_manual,
                "reason": reason,
                "verification_status": ver_status,
                "editable": True,
                "is_blank": False,
            }

        pct = compute_attendance_percentage(p_cnt, h_cnt, a_cnt)
        if flagged_only and flags_cnt == 0 and nv_cnt == 0:
            continue
        rows.append(
            {
                "employee_id": emp["id"],
                "employee_code": emp.get("employee_code") or "",
                "employee_name": item["_emp_name"],
                "assignment_id": item["id"],
                "client_id": item["client_id"],
                "client_name": item["_client_name"],
                "attendance_site_id": site["id"],
                "site_name": site.get("name") or "",
                "site_address": site.get("address") or "",
                "site_status": site.get("status") or "DRAFT",
                "weekly_off_days": list(weekly_offs),
                "start_date": s_date.isoformat(),
                "end_date": e_date.isoformat() if e_date else None,
                "cells": cells,
                "summary": {
                    "P": p_cnt,
                    "A": a_cnt,
                    "H": h_cnt,
                    "L": l_cnt,
                    "NV": nv_cnt,
                    "pct": pct,
                    "flags": flags_cnt,
                },
            }
        )

    return {
        "month": norm_month,
        "days_in_month": days_in_month,
        "today": ref_today.isoformat(),
        "page": page,
        "page_size": page_size,
        "total": total,
        "rows": rows,
    }


def emit_and_process_employee_onboarded(
    supabase: Any,
    tenant_id: str,
    onboarding_case_id: str,
    employee_id: str,
    client_id: str,
    state_site_id: str,
    attendance_site_id: Optional[str],
    start_date: str,
    designation: str,
    site_address: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Emit `employee.onboarded` into `event_outbox` and idempotently ensure the
    employee_assignments row exists (replaying creates no duplicate assignment).
    """
    idem_key = f"employee.onboarded:{onboarding_case_id}"
    payload = {
        "onboarding_case_id": onboarding_case_id,
        "employee_id": employee_id,
        "client_id": client_id,
        "state_site_id": state_site_id,
        "attendance_site_id": attendance_site_id,
        "start_date": start_date,
        "designation": designation,
    }
    try:
        supabase.table("event_outbox").upsert(
            {
                "tenant_id": tenant_id,
                "event_type": "employee.onboarded",
                "idempotency_key": idem_key,
                "payload": payload,
                "status": "pending",
            },
            on_conflict="tenant_id,event_type,idempotency_key",
            ignore_duplicates=True,
        ).execute()
    except Exception:
        pass

    # Idempotent assignment check: do not duplicate active assignment for same employee + site
    existing_q = (
        supabase.table("employee_assignments")
        .select("id, attendance_site_id")
        .eq("tenant_id", tenant_id)
        .eq("employee_id", employee_id)
        .eq("status", "active")
    )
    existing = existing_q.execute().data or []
    created = False
    if not existing:
        supabase.table("employee_assignments").insert(
            {
                "tenant_id": tenant_id,
                "employee_id": employee_id,
                "client_id": client_id,
                "site_id": state_site_id,
                "attendance_site_id": attendance_site_id,
                "designation": designation,
                "start_date": start_date,
                "site_address": site_address,
                "status": "active",
            }
        ).execute()
        created = True

    try:
        supabase.table("event_outbox").update(
            {
                "status": "processed",
                "processed_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("tenant_id", tenant_id).eq("event_type", "employee.onboarded").eq(
            "idempotency_key", idem_key
        ).execute()
    except Exception:
        pass

    return {"idempotency_key": idem_key, "assignment_created": created}
