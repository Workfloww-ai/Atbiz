import csv
import io
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user
from app.services.site_master_service import can_access_attendance_site

router = APIRouter(prefix="/api/employees", tags=["Employees"])

VALID_EMPLOYEE_STATUSES = {"active", "suspended", "terminated", "resigned"}


class EmployeeUpdateRequest(BaseModel):
    status: Optional[str] = None
    exit_date: Optional[str] = None
    exit_reason: Optional[str] = Field(default=None, max_length=500)
    designation: Optional[str] = Field(default=None, max_length=150)
    site_address: Optional[str] = Field(default=None, max_length=500)
    client_employee_code: Optional[str] = Field(default=None, max_length=64)
    tenant_id: Optional[str] = None


class EmployeeTransferRequest(BaseModel):
    attendance_site_id: str
    effective_date: Optional[str] = None
    floor_id: Optional[str] = None
    position_id: Optional[str] = None
    reason: Optional[str] = Field(default=None, max_length=500)
    tenant_id: Optional[str] = None


def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str] = None) -> str:
    if user.is_developer and tenant_id:
        return tenant_id
    return user.tenant_id or tenant_id or settings.DEFAULT_TENANT_ID


def _require_employees_access(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("employees"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Employees module permission required.",
    )


def _require_employees_manage(user: AuthUser) -> None:
    if user.is_admin or user.has_permission("employees:manage") or user.can_access_module("employees"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Employee management permission required.",
    )


@router.get("")
def list_employees_headcount(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_employees_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    supabase = get_supabase()
    try:
        emp_res = (
            supabase.table("employees")
            .select("*")
            .eq("tenant_id", t_id)
            .order("created_at", desc=True)
            .execute()
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to load employees: {exc}",
        )

    raw_employees = emp_res.data or []
    if not raw_employees:
        return {
            "employees": [],
            "site_headcount": [],
            "stats": {
                "total_headcount": 0,
                "active_headcount": 0,
                "sites_covered": 0,
                "joined_this_month": 0,
            },
        }

    emp_ids = [e["id"] for e in raw_employees]
    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .in_("employee_id", emp_ids)
        .order("created_at", desc=True)
        .execute()
    )
    assignments_by_emp: Dict[str, Dict[str, Any]] = {}
    for a in assign_res.data or []:
        eid = a.get("employee_id")
        if not eid:
            continue
        # Prefer active assignment; otherwise keep most recent
        existing = assignments_by_emp.get(eid)
        if not existing or (existing.get("status") != "active" and a.get("status") == "active"):
            assignments_by_emp[eid] = a

    all_client_ids = list(
        {a["client_id"] for a in assignments_by_emp.values() if a.get("client_id")}
    )
    all_site_ids = list(
        {a["site_id"] for a in assignments_by_emp.values() if a.get("site_id")}
    )

    clients_map: Dict[str, str] = {}
    if all_client_ids:
        cl_res = supabase.table("clients").select("id, name").in_("id", all_client_ids).execute()
        clients_map = {r["id"]: r["name"] for r in (cl_res.data or [])}

    sites_map: Dict[str, Dict[str, Any]] = {}
    if all_site_ids:
        st_res = (
            supabase.table("client_sites")
            .select("id, site_name, address, city, state")
            .in_("id", all_site_ids)
            .execute()
        )
        sites_map = {r["id"]: r for r in (st_res.data or [])}

    all_floor_ids = list(
        {a["floor_id"] for a in assignments_by_emp.values() if a.get("floor_id")}
    )
    floors_map: Dict[str, Dict[str, Any]] = {}
    if all_floor_ids:
        try:
            fl_res = (
                supabase.table("site_floors")
                .select("id, floor_name, floor_number")
                .in_("id", all_floor_ids)
                .execute()
            )
            floors_map = {r["id"]: r for r in (fl_res.data or [])}
        except Exception:
            floors_map = {}

    all_att_site_ids = list(
        {a["attendance_site_id"] for a in assignments_by_emp.values() if a.get("attendance_site_id")}
    )
    att_sites_map: Dict[str, Dict[str, Any]] = {}
    if all_att_site_ids:
        try:
            as_res = (
                supabase.table("attendance_sites")
                .select("id, client_id, name, code, address, status, supervisor_id")
                .eq("tenant_id", t_id)
                .in_("id", all_att_site_ids)
                .execute()
            )
            att_sites_map = {r["id"]: r for r in (as_res.data or [])}
        except Exception:
            att_sites_map = {}

    all_case_ids = list({e["onboarding_case_id"] for e in raw_employees if e.get("onboarding_case_id")})
    all_candidate_ids = list({e["candidate_id"] for e in raw_employees if e.get("candidate_id")})
    case_to_app: Dict[str, str] = {}
    cand_to_app: Dict[str, str] = {}
    if all_case_ids or all_candidate_ids:
        try:
            if all_candidate_ids:
                oc_res = (
                    supabase.table("onboarding_cases")
                    .select("id, application_id, candidate_id")
                    .eq("tenant_id", t_id)
                    .in_("candidate_id", all_candidate_ids)
                    .order("created_at", desc=True)
                    .execute()
                )
                for oc in oc_res.data or []:
                    if oc.get("id") and oc.get("application_id"):
                        case_to_app[oc["id"]] = oc["application_id"]
                    if oc.get("candidate_id") and oc.get("application_id") and oc["candidate_id"] not in cand_to_app:
                        cand_to_app[oc["candidate_id"]] = oc["application_id"]
            missing_case_ids = [cid for cid in all_case_ids if cid not in case_to_app]
            if missing_case_ids:
                oc_res2 = (
                    supabase.table("onboarding_cases")
                    .select("id, application_id, candidate_id")
                    .eq("tenant_id", t_id)
                    .in_("id", missing_case_ids)
                    .execute()
                )
                for oc in oc_res2.data or []:
                    if oc.get("id") and oc.get("application_id"):
                        case_to_app[oc["id"]] = oc["application_id"]
        except Exception:
            pass

    all_app_ids = list(set(case_to_app.values()) | set(cand_to_app.values()))
    offers_by_app: Dict[str, Dict[str, Any]] = {}
    if all_app_ids:
        try:
            off_res = (
                supabase.table("offers")
                .select("id, application_id, gross_salary_monthly, ctc_annual, offer_status")
                .eq("tenant_id", t_id)
                .in_("application_id", all_app_ids)
                .order("created_at", desc=True)
                .execute()
            )
            for o in off_res.data or []:
                app_id = o.get("application_id")
                if not app_id:
                    continue
                existing_offer = offers_by_app.get(app_id)
                if not existing_offer or (existing_offer.get("offer_status") != "accepted" and o.get("offer_status") == "accepted"):
                    offers_by_app[app_id] = o
        except Exception:
            offers_by_app = {}

    current_month_prefix = date.today().isoformat()[:7]
    enriched: List[Dict[str, Any]] = []

    for e in raw_employees:
        assign = assignments_by_emp.get(e["id"], {})
        c_id = assign.get("client_id")
        s_id = assign.get("site_id")
        as_id = assign.get("attendance_site_id")
        att_site_row = att_sites_map.get(as_id, {}) if as_id else {}
        if not user.is_admin:
            if as_id and att_site_row:
                if not can_access_attendance_site(user, att_site_row):
                    continue
            elif (c_id or s_id) and not user.can_access_site(s_id, c_id):
                continue

        site_row = sites_map.get(s_id, {}) if s_id else {}
        fallback_addr = ", ".join(
            p
            for p in [
                (site_row.get("address") or "").strip(),
                (site_row.get("city") or "").strip(),
            ]
            if p
        )
        site_address = (
            (att_site_row.get("address") or "").strip()
            or (assign.get("site_address") or "").strip()
            or fallback_addr
        )

        f_id = assign.get("floor_id")
        floor_row = floors_map.get(f_id, {}) if f_id else {}
        app_id = (
            case_to_app.get(e.get("onboarding_case_id") or "")
            or cand_to_app.get(e.get("candidate_id") or "")
        )
        offer_row = offers_by_app.get(app_id, {}) if app_id else {}
        full_name = f"{e.get('first_name') or ''} {e.get('last_name') or ''}".strip() or "Employee"
        enriched.append(
            {
                "id": e["id"],
                "tenant_id": e["tenant_id"],
                "candidate_id": e.get("candidate_id"),
                "onboarding_case_id": e.get("onboarding_case_id"),
                "employee_code": e["employee_code"],
                "client_employee_code": (assign.get("client_employee_code") or "").strip(),
                "first_name": e.get("first_name") or "",
                "last_name": e.get("last_name") or "",
                "full_name": full_name,
                "email": e.get("email") or "",
                "phone": e.get("phone") or "",
                "date_of_joining": e.get("date_of_joining"),
                "exit_date": e.get("exit_date"),
                "exit_reason": e.get("exit_reason"),
                "exit_recorded_at": e.get("exit_recorded_at"),
                "status": e.get("status") or "active",
                "client_id": c_id,
                "client_name": clients_map.get(c_id, "Unassigned") if c_id else "Unassigned",
                "site_id": s_id,
                "site_name": site_row.get("site_name") or "Unassigned",
                "attendance_site_id": as_id,
                "attendance_site_name": att_site_row.get("name") or site_address or site_row.get("site_name") or "Unassigned",
                "attendance_site_status": att_site_row.get("status") or ("ACTIVE" if site_address else "UNMAPPED"),
                "position_id": assign.get("position_id"),
                "floor_id": f_id,
                "floor_name": floor_row.get("floor_name") or "",
                "site_address": site_address,
                "designation": assign.get("designation") or "Employee",
                "gross_salary_monthly": (
                    e.get("gross_salary_monthly")
                    if e.get("gross_salary_monthly") is not None
                    else offer_row.get("gross_salary_monthly")
                ),
                "ctc_annual": (
                    e.get("ctc_annual")
                    if e.get("ctc_annual") is not None
                    else offer_row.get("ctc_annual")
                ),
                "assignment_start_date": assign.get("start_date"),
                "created_at": e.get("created_at"),
            }
        )

    # Headcount stats & site breakdown across all accessible employees
    active_emps = [e for e in enriched if e["status"] == "active"]
    joined_this_month = sum(
        1
        for e in enriched
        if (e.get("date_of_joining") or "").startswith(current_month_prefix)
    )

    site_buckets: Dict[str, Dict[str, Any]] = {}
    for e in enriched:
        as_id = e.get("attendance_site_id")
        key = f"{e.get('client_id') or 'none'}::{as_id or e.get('site_id') or 'none'}::{e.get('site_address') or ''}"
        if key not in site_buckets:
            site_buckets[key] = {
                "client_id": e.get("client_id"),
                "client_name": e.get("client_name"),
                "site_id": e.get("site_id"),
                "attendance_site_id": as_id,
                "site_name": e.get("attendance_site_name") if as_id else (e.get("site_name") or "Unassigned"),
                "site_status": e.get("attendance_site_status") if as_id else "ACTIVE",
                "site_address": e.get("site_address") or "Address not specified",
                "active_count": 0,
                "total_count": 0,
            }
        site_buckets[key]["total_count"] += 1
        if e["status"] == "active":
            site_buckets[key]["active_count"] += 1

    site_headcount = sorted(
        site_buckets.values(),
        key=lambda item: (-item["active_count"], item["client_name"], item["site_name"]),
    )
    sites_covered = len(
        {
            e["site_id"]
            for e in active_emps
            if e.get("site_id")
        }
    )

    # Apply query filters
    filtered = enriched
    if client_id:
        filtered = [e for e in filtered if e.get("client_id") == client_id]
    if site_id:
        filtered = [e for e in filtered if e.get("site_id") == site_id]
    if status_filter and status_filter != "all":
        filtered = [e for e in filtered if e["status"] == status_filter]
    if search:
        q = search.strip().lower()
        filtered = [
            e
            for e in filtered
            if q in e["employee_code"].lower()
            or q in e["client_employee_code"].lower()
            or q in e["full_name"].lower()
            or q in e["email"].lower()
            or q in e["phone"].lower()
            or q in e["designation"].lower()
            or q in e["client_name"].lower()
            or q in e["site_name"].lower()
            or q in e["site_address"].lower()
        ]

    return {
        "employees": filtered,
        "site_headcount": site_headcount,
        "stats": {
            "total_headcount": len(enriched),
            "active_headcount": len(active_emps),
            "sites_covered": sites_covered,
            "joined_this_month": joined_this_month,
        },
    }


@router.patch("/{employee_id}")
def update_employee(
    employee_id: str,
    req: EmployeeUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_employees_manage(user)
    t_id = _resolve_tenant_id(user, req.tenant_id or tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", employee_id)
        .limit(1)
        .execute()
    )
    if not emp_res.data:
        raise HTTPException(status_code=404, detail="Employee not found.")

    if req.status is not None:
        target_status = req.status.strip().lower()
        if target_status not in VALID_EMPLOYEE_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status '{req.status}'. Allowed: {sorted(VALID_EMPLOYEE_STATUSES)}",
            )
        now_iso = datetime.now(timezone.utc).isoformat()
        emp_updates: Dict[str, Any] = {"status": target_status, "updated_at": now_iso}
        exit_date_str: Optional[str] = None

        if target_status in {"terminated", "resigned"}:
            if req.exit_date:
                try:
                    exit_date_str = date.fromisoformat(req.exit_date.strip()[:10]).isoformat()
                except ValueError:
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid exit_date format. Expected YYYY-MM-DD.",
                    )
            else:
                exit_date_str = date.today().isoformat()
            emp_updates["exit_date"] = exit_date_str
            emp_updates["exit_recorded_at"] = now_iso
            if req.exit_reason is not None:
                emp_updates["exit_reason"] = req.exit_reason.strip() or None
        elif target_status == "active":
            emp_updates["exit_date"] = None
            emp_updates["exit_reason"] = None
            emp_updates["exit_recorded_at"] = None

        try:
            supabase.table("employees").update(emp_updates).eq("id", employee_id).execute()
        except Exception as exc:
            err_msg = str(exc).lower()
            if "exit_" in err_msg and ("pgrst204" in err_msg or "column" in err_msg):
                supabase.table("employees").update(
                    {"status": target_status, "updated_at": now_iso}
                ).eq("id", employee_id).execute()
            else:
                raise

        if exit_date_str is not None:
            # Close active client/site assignments so historical monthly headcount is accurate.
            assign_res = (
                supabase.table("employee_assignments")
                .select("id, status, end_date")
                .eq("tenant_id", t_id)
                .eq("employee_id", employee_id)
                .eq("status", "active")
                .execute()
            )
            for active_assign in assign_res.data or []:
                if not active_assign.get("end_date"):
                    supabase.table("employee_assignments").update(
                        {"end_date": exit_date_str, "status": "completed"}
                    ).eq("id", active_assign["id"]).execute()
        elif target_status == "active":
            # If reactivating an exited employee who has no active assignment, restore their latest completed assignment.
            assign_res = (
                supabase.table("employee_assignments")
                .select("id, status, end_date")
                .eq("tenant_id", t_id)
                .eq("employee_id", employee_id)
                .order("created_at", desc=True)
                .execute()
            )
            assign_rows = assign_res.data or []
            has_active = any(a.get("status") == "active" for a in assign_rows)
            if not has_active and assign_rows:
                latest_assign = assign_rows[0]
                if latest_assign.get("status") == "completed":
                    supabase.table("employee_assignments").update(
                        {"end_date": None, "status": "active"}
                    ).eq("id", latest_assign["id"]).execute()

    if (
        req.designation is not None
        or req.site_address is not None
        or req.client_employee_code is not None
    ):
        assign_res = (
            supabase.table("employee_assignments")
            .select("id, client_id")
            .eq("tenant_id", t_id)
            .eq("employee_id", employee_id)
            .order("created_at", desc=True)
            .execute()
        )
        assign_rows = assign_res.data or []
        target_assign = next((a for a in assign_rows if a.get("status") == "active"), None) or (
            assign_rows[0] if assign_rows else None
        )
        if not target_assign:
            if req.client_employee_code is not None:
                raise HTTPException(
                    status_code=400,
                    detail="Employee has no client/site assignment to attach a client employee code.",
                )
        else:
            updates: Dict[str, Any] = {}
            if req.designation is not None:
                updates["designation"] = req.designation.strip() or "Employee"
            if req.site_address is not None:
                updates["site_address"] = req.site_address.strip() or None
            if req.client_employee_code is not None:
                code_val = req.client_employee_code.strip() or None
                if code_val and target_assign.get("client_id"):
                    try:
                        dup_res = (
                            supabase.table("employee_assignments")
                            .select("id, employee_id")
                            .eq("tenant_id", t_id)
                            .eq("client_id", target_assign["client_id"])
                            .eq("client_employee_code", code_val)
                            .neq("id", target_assign["id"])
                            .limit(1)
                            .execute()
                        )
                        if dup_res.data:
                            raise HTTPException(
                                status_code=409,
                                detail=f"Client employee code '{code_val}' is already assigned to another employee at this client.",
                            )
                    except HTTPException:
                        raise
                    except Exception as exc:
                        err_msg = str(exc).lower()
                        if "client_employee_code" in err_msg and ("pgrst204" in err_msg or "column" in err_msg):
                            raise HTTPException(
                                status_code=500,
                                detail="Migration 27_client_employee_code.sql must be applied in Supabase first.",
                            )
                        raise
                updates["client_employee_code"] = code_val
            if updates:
                try:
                    supabase.table("employee_assignments").update(updates).eq(
                        "id", target_assign["id"]
                    ).execute()
                except Exception as exc:
                    err_msg = str(exc).lower()
                    if "client_employee_code" in err_msg and ("pgrst204" in err_msg or "column" in err_msg):
                        raise HTTPException(
                            status_code=500,
                            detail="Migration 27_client_employee_code.sql must be applied in Supabase first.",
                        )
                    raise HTTPException(status_code=500, detail=f"Failed to update employee: {exc}")

    return {"status": "success", "employee_id": employee_id}


def _norm_header(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def _norm_phone(val: str) -> str:
    digits = re.sub(r"\D+", "", val or "")
    return digits[-10:] if len(digits) >= 10 else digits


@router.post("/import-client-codes")
async def import_client_employee_codes(
    file: UploadFile = File(...),
    dry_run: bool = Form(True),
    client_id: Optional[str] = Form(None),
    tenant_id: Optional[str] = Form(None),
    user: AuthUser = Depends(get_current_user),
):
    """Bulk import client_employee_code values from a CSV file (supports dry_run preview)."""
    _require_employees_manage(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    if not t_id:
        raise HTTPException(status_code=400, detail="Missing tenant_id.")

    filename = (file.filename or "").lower()
    if not filename.endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Please upload a .csv file (you can export the template directly from the Employees page).",
        )

    raw_bytes = await file.read()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV file is empty or missing headers.")

    norm_map = {_norm_header(h): h for h in reader.fieldnames if h}

    def _pick(row: Dict[str, Any], aliases: List[str]) -> str:
        for alias in aliases:
            orig = norm_map.get(alias)
            if orig and row.get(orig) is not None:
                return str(row.get(orig)).strip()
        return ""

    supabase = get_supabase()
    emp_res = (
        supabase.table("employees")
        .select("id, employee_code, first_name, last_name, email, phone")
        .eq("tenant_id", t_id)
        .execute()
    )
    employees_list = emp_res.data or []
    emp_ids = [e["id"] for e in employees_list]

    assignments_by_emp: Dict[str, Dict[str, Any]] = {}
    existing_codes_by_client: Dict[str, Dict[str, str]] = {}
    if emp_ids:
        try:
            assign_res = (
                supabase.table("employee_assignments")
                .select("id, employee_id, client_id, status, client_employee_code")
                .eq("tenant_id", t_id)
                .in_("employee_id", emp_ids)
                .order("created_at", desc=True)
                .execute()
            )
        except Exception as exc:
            err_msg = str(exc).lower()
            if "client_employee_code" in err_msg and ("pgrst204" in err_msg or "column" in err_msg):
                raise HTTPException(
                    status_code=500,
                    detail="Migration 27_client_employee_code.sql must be applied in Supabase first.",
                )
            raise

        for a in assign_res.data or []:
            eid = a.get("employee_id")
            if eid:
                prev = assignments_by_emp.get(eid)
                if not prev or (prev.get("status") != "active" and a.get("status") == "active"):
                    assignments_by_emp[eid] = a
            cid = a.get("client_id")
            ccode = (a.get("client_employee_code") or "").strip()
            if cid and ccode:
                existing_codes_by_client.setdefault(cid, {})[ccode.lower()] = a["id"]

    by_atbiz: Dict[str, Dict[str, Any]] = {}
    by_email: Dict[str, Dict[str, Any]] = {}
    by_phone: Dict[str, Dict[str, Any]] = {}
    for e in employees_list:
        if e.get("employee_code"):
            by_atbiz[e["employee_code"].strip().upper()] = e
        if e.get("email"):
            by_email[e["email"].strip().lower()] = e
        pnorm = _norm_phone(e.get("phone") or "")
        if pnorm:
            by_phone[pnorm] = e

    seen_in_file: Dict[str, Dict[str, int]] = {}
    results: List[Dict[str, Any]] = []
    ready_updates: List[Dict[str, str]] = []

    for idx, raw_row in enumerate(reader, start=2):
        atbiz_code = _pick(raw_row, ["atbiz_code", "employee_code", "atbiz_emp_code"]).upper()
        email = _pick(raw_row, ["email", "email_address"]).lower()
        phone = _norm_phone(_pick(raw_row, ["phone", "mobile", "phone_number"]))
        client_code = _pick(
            raw_row,
            ["client_employee_code", "client_code", "client_emp_code", "external_code", "emp_code"],
        )

        if not client_code:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": atbiz_code,
                    "full_name": _pick(raw_row, ["full_name", "name"]),
                    "client_employee_code": "",
                    "status": "skipped",
                    "message": "Blank client employee code",
                }
            )
            continue

        matched_emp = (
            (by_atbiz.get(atbiz_code) if atbiz_code else None)
            or (by_email.get(email) if email else None)
            or (by_phone.get(phone) if phone else None)
        )
        if not matched_emp:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": atbiz_code,
                    "full_name": _pick(raw_row, ["full_name", "name"]),
                    "client_employee_code": client_code,
                    "status": "unmatched",
                    "message": "No matching employee found by ATBiZ code, email, or phone",
                }
            )
            continue

        full_name = f"{matched_emp.get('first_name') or ''} {matched_emp.get('last_name') or ''}".strip()
        assign = assignments_by_emp.get(matched_emp["id"])
        if not assign:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": matched_emp["employee_code"],
                    "full_name": full_name,
                    "client_employee_code": client_code,
                    "status": "unmatched",
                    "message": "Employee has no client assignment",
                }
            )
            continue

        target_client_id = assign.get("client_id")
        if client_id and target_client_id != client_id:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": matched_emp["employee_code"],
                    "full_name": full_name,
                    "client_employee_code": client_code,
                    "status": "unmatched",
                    "message": "Employee belongs to a different client",
                }
            )
            continue

        current_code = (assign.get("client_employee_code") or "").strip()
        if current_code == client_code:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": matched_emp["employee_code"],
                    "full_name": full_name,
                    "client_employee_code": client_code,
                    "status": "unchanged",
                    "message": "Already set to this code",
                }
            )
            continue

        client_key = target_client_id or "none"
        code_key = client_code.lower()
        file_dups = seen_in_file.setdefault(client_key, {})
        if code_key in file_dups:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": matched_emp["employee_code"],
                    "full_name": full_name,
                    "client_employee_code": client_code,
                    "status": "conflict",
                    "message": f"Duplicate code in CSV (already used on row {file_dups[code_key]})",
                }
            )
            continue
        file_dups[code_key] = idx

        existing_assign_id = existing_codes_by_client.get(client_key, {}).get(code_key)
        if existing_assign_id and existing_assign_id != assign["id"]:
            results.append(
                {
                    "row": idx,
                    "atbiz_code": matched_emp["employee_code"],
                    "full_name": full_name,
                    "client_employee_code": client_code,
                    "status": "conflict",
                    "message": "Code already assigned to another employee at this client",
                }
            )
            continue

        ready_updates.append({"assignment_id": assign["id"], "client_employee_code": client_code})
        results.append(
            {
                "row": idx,
                "atbiz_code": matched_emp["employee_code"],
                "full_name": full_name,
                "client_employee_code": client_code,
                "status": "ready",
                "message": f"Update from '{current_code}'" if current_code else "Assign new client code",
            }
        )

    updated_count = 0
    if not dry_run and ready_updates:
        for item in ready_updates:
            supabase.table("employee_assignments").update(
                {"client_employee_code": item["client_employee_code"]}
            ).eq("id", item["assignment_id"]).execute()
            updated_count += 1

    counts = {
        "total_rows": len(results),
        "ready_count": sum(1 for r in results if r["status"] == "ready"),
        "updated_count": updated_count,
        "unchanged_count": sum(1 for r in results if r["status"] == "unchanged"),
        "conflict_count": sum(1 for r in results if r["status"] == "conflict"),
        "unmatched_count": sum(1 for r in results if r["status"] == "unmatched"),
        "skipped_count": sum(1 for r in results if r["status"] == "skipped"),
    }
    return {
        "dry_run": dry_run,
        **counts,
        "rows": results[:300],
    }


@router.post("/{employee_id}/rollback")
def rollback_employee_provisioning(
    employee_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Safely rollback an accidentally provisioned employee:
    - Blocks if attendance_records exist for this employee.
    - Deletes the employee record (cascading to employee_assignments).
    - Reverts linked onboarding_cases.overall_status to 'verified'.
    - Reverts linked applications.stage from 'joined' back to 'onboarding'.
    """
    _require_employees_manage(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("id, employee_code, candidate_id, onboarding_case_id")
        .eq("tenant_id", t_id)
        .eq("id", employee_id)
        .limit(1)
        .execute()
    )
    if not emp_res.data:
        raise HTTPException(status_code=404, detail="Employee not found.")
    emp_row = emp_res.data[0]

    for att_table in ("attendance_records", "attendance_days", "punches"):
        try:
            att_res = (
                supabase.table(att_table)
                .select("id")
                .eq("tenant_id", t_id)
                .eq("employee_id", employee_id)
                .limit(1)
                .execute()
            )
            if att_res.data:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "Cannot rollback: attendance records already exist for this employee. "
                        "Mark the employee as terminated/resigned instead."
                    ),
                )
        except HTTPException:
            raise
        except Exception:
            # Table may not exist in older schemas; continue checking others.
            pass

    onboarding_case_id = emp_row.get("onboarding_case_id")
    app_id: Optional[str] = None
    if onboarding_case_id:
        case_res = (
            supabase.table("onboarding_cases")
            .select("id, application_id")
            .eq("tenant_id", t_id)
            .eq("id", onboarding_case_id)
            .limit(1)
            .execute()
        )
        if case_res.data:
            app_id = case_res.data[0].get("application_id")

    try:
        supabase.table("employees").delete().eq("id", employee_id).eq("tenant_id", t_id).execute()
    except Exception as exc:
        err_msg = str(exc)
        if "attendance_audit" in err_msg.lower() or "immutable" in err_msg.lower():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot rollback: immutable attendance audit logs exist for this employee. "
                    "Mark the employee as terminated/resigned instead."
                ),
            )
        raise HTTPException(status_code=500, detail=f"Failed to rollback employee: {err_msg}")

    if onboarding_case_id:
        supabase.table("onboarding_cases").update(
            {
                "overall_status": "verified",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", onboarding_case_id).eq("tenant_id", t_id).execute()

    if app_id:
        supabase.table("applications").update(
            {
                "stage": "onboarding",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", app_id).eq("tenant_id", t_id).eq("stage", "joined").execute()

    return {
        "status": "success",
        "rolled_back_employee_id": employee_id,
        "rolled_back_employee_code": emp_row.get("employee_code"),
        "onboarding_case_id": onboarding_case_id,
        "reverted_case_status": "verified" if onboarding_case_id else None,
        "reverted_application_stage": "onboarding" if app_id else None,
    }


def _enrich_assignment_history(supabase, t_id: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not rows:
        return []
    client_ids = list({r["client_id"] for r in rows if r.get("client_id")})
    site_ids = list({r["site_id"] for r in rows if r.get("site_id")})
    att_site_ids = list({r["attendance_site_id"] for r in rows if r.get("attendance_site_id")})

    clients_map: Dict[str, str] = {}
    if client_ids:
        cl_res = supabase.table("clients").select("id, name").in_("id", client_ids).execute()
        clients_map = {r["id"]: r["name"] for r in (cl_res.data or [])}

    sites_map: Dict[str, str] = {}
    if site_ids:
        st_res = supabase.table("client_sites").select("id, site_name, state").in_("id", site_ids).execute()
        sites_map = {
            r["id"]: (r.get("site_name") or r.get("state") or "")
            for r in (st_res.data or [])
        }

    att_sites_map: Dict[str, Dict[str, Any]] = {}
    if att_site_ids:
        as_res = (
            supabase.table("attendance_sites")
            .select("id, name, code, address")
            .eq("tenant_id", t_id)
            .in_("id", att_site_ids)
            .execute()
        )
        att_sites_map = {r["id"]: r for r in (as_res.data or [])}

    out: List[Dict[str, Any]] = []
    for r in rows:
        as_info = att_sites_map.get(r.get("attendance_site_id") or "") or {}
        out.append({
            "id": r["id"],
            "employee_id": r["employee_id"],
            "client_id": r.get("client_id"),
            "client_name": clients_map.get(r.get("client_id") or "", ""),
            "site_id": r.get("site_id"),
            "site_name": sites_map.get(r.get("site_id") or "", ""),
            "attendance_site_id": r.get("attendance_site_id"),
            "attendance_site_name": as_info.get("name") or sites_map.get(r.get("site_id") or "", ""),
            "site_address": r.get("address_snapshot") or as_info.get("address"),
            "designation": r.get("designation"),
            "start_date": r.get("start_date"),
            "end_date": r.get("end_date"),
            "status": r.get("status"),
            "transfer_reason": r.get("transfer_reason"),
            "transferred_at": r.get("transferred_at"),
            "created_at": r.get("created_at"),
        })
    return out


@router.get("/{employee_id}/transfers")
def list_employee_transfers(
    employee_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Return full assignment & transfer history for an employee without losing past sites."""
    _require_employees_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("id")
        .eq("tenant_id", t_id)
        .eq("id", employee_id)
        .limit(1)
        .execute()
    )
    if not emp_res.data:
        raise HTTPException(status_code=404, detail="Employee not found.")

    assign_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", employee_id)
        .order("start_date", desc=True)
        .order("created_at", desc=True)
        .execute()
    )
    return {"transfers": _enrich_assignment_history(supabase, t_id, assign_res.data or [])}


@router.post("/{employee_id}/transfer")
def transfer_employee_site(
    employee_id: str,
    req: EmployeeTransferRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Non-destructively transfer an employee to a new site:
    1. Closes the current active assignment as status='transferred' with end_date.
    2. Creates a new active assignment at the target site starting on effective_date.
    Historical attendance, monthly grid, and MIS records at the previous site remain untouched.
    """
    _require_employees_manage(user)
    t_id = _resolve_tenant_id(user, req.tenant_id or tenant_id)
    supabase = get_supabase()

    emp_res = (
        supabase.table("employees")
        .select("id, status, employee_code, first_name, last_name")
        .eq("tenant_id", t_id)
        .eq("id", employee_id)
        .limit(1)
        .execute()
    )
    if not emp_res.data:
        raise HTTPException(status_code=404, detail="Employee not found.")
    emp_row = emp_res.data[0]
    if (emp_row.get("status") or "").lower() != "active":
        raise HTTPException(status_code=400, detail="Only active employees can be transferred.")

    target_as_id = (req.attendance_site_id or "").strip()
    if not target_as_id:
        raise HTTPException(status_code=400, detail="attendance_site_id is required.")

    as_res = (
        supabase.table("attendance_sites")
        .select("id, client_id, state_site_id, name, address, status")
        .eq("tenant_id", t_id)
        .eq("id", target_as_id)
        .limit(1)
        .execute()
    )
    if not as_res.data:
        raise HTTPException(status_code=404, detail="Target site not found.")
    target_site = as_res.data[0]
    target_client_id = target_site.get("client_id")
    target_state_site_id = target_site.get("state_site_id")
    if not target_client_id or not target_state_site_id:
        raise HTTPException(status_code=400, detail="Target site is missing client or state mapping.")

    if req.effective_date:
        try:
            eff_date = date.fromisoformat(req.effective_date.strip()[:10])
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid effective_date format. Expected YYYY-MM-DD.")
    else:
        eff_date = date.today()
    eff_date_str = eff_date.isoformat()

    active_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", employee_id)
        .eq("status", "active")
        .order("created_at", desc=True)
        .execute()
    )
    active_assignments = active_res.data or []
    prev_assign = active_assignments[0] if active_assignments else None
    if not prev_assign:
        last_res = (
            supabase.table("employee_assignments")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("employee_id", employee_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        prev_assign = (last_res.data or [None])[0]

    if prev_assign:
        same_site = prev_assign.get("attendance_site_id") == target_as_id
        same_floor = (prev_assign.get("floor_id") or None) == (req.floor_id or None)
        if same_site and same_floor:
            raise HTTPException(status_code=400, detail="Employee is already assigned to this site.")

    now_iso = datetime.now(timezone.utc).isoformat()
    reason = (req.reason or "").strip() or None

    # 1. Close all currently active assignments non-destructively
    for old_a in active_assignments:
        old_start_raw = old_a.get("start_date")
        end_dt = eff_date - timedelta(days=1)
        if old_start_raw:
            try:
                old_start = date.fromisoformat(str(old_start_raw)[:10])
                if end_dt < old_start:
                    end_dt = old_start
            except ValueError:
                pass
        close_payload: Dict[str, Any] = {
            "status": "transferred",
            "end_date": end_dt.isoformat(),
            "transferred_at": now_iso,
            "transferred_by": user.id,
            "transfer_reason": reason,
        }
        try:
            supabase.table("employee_assignments").update(close_payload).eq("id", old_a["id"]).execute()
        except Exception as exc:
            err_l = str(exc).lower()
            if "pgrst204" in err_l or "column" in err_l:
                supabase.table("employee_assignments").update({
                    "status": "transferred",
                    "end_date": end_dt.isoformat(),
                }).eq("id", old_a["id"]).execute()
            else:
                raise

    # 2. Insert new active assignment at the target site
    new_payload: Dict[str, Any] = {
        "tenant_id": t_id,
        "employee_id": employee_id,
        "client_id": target_client_id,
        "site_id": target_state_site_id,
        "attendance_site_id": target_as_id,
        "designation": (prev_assign.get("designation") if prev_assign else None) or "Staff",
        "start_date": eff_date_str,
        "end_date": None,
        "shift_timing": prev_assign.get("shift_timing") if prev_assign else None,
        "floor_id": req.floor_id or None,
        "position_id": req.position_id or (prev_assign.get("position_id") if prev_assign else None),
        "address_snapshot": target_site.get("address") or None,
        "status": "active",
        "previous_assignment_id": prev_assign["id"] if prev_assign else None,
        "transfer_reason": reason,
        "transferred_at": now_iso,
        "transferred_by": user.id,
    }

    ins_payload = {k: v for k, v in new_payload.items() if v is not None or k == "end_date"}
    ins_res = None
    for _ in range(6):
        try:
            ins_res = supabase.table("employee_assignments").insert(ins_payload).execute()
            break
        except Exception as exc:
            err_str = str(exc)
            m = re.search(r"Could not find the '([^']+)' column", err_str)
            if m and m.group(1) in ins_payload:
                ins_payload.pop(m.group(1), None)
                continue
            if "pgrst204" in err_str.lower():
                ins_payload = {
                    k: v for k, v in ins_payload.items()
                    if k in ("tenant_id", "employee_id", "client_id", "site_id", "attendance_site_id", "designation", "start_date", "end_date", "shift_timing", "status")
                }
                continue
            raise
    if ins_res is None:
        ins_res = supabase.table("employee_assignments").insert({
            "tenant_id": t_id,
            "employee_id": employee_id,
            "client_id": target_client_id,
            "site_id": target_state_site_id,
            "designation": (prev_assign.get("designation") if prev_assign else None) or "Staff",
            "start_date": eff_date_str,
            "end_date": None,
            "status": "active",
        }).execute()

    hist_res = (
        supabase.table("employee_assignments")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("employee_id", employee_id)
        .order("start_date", desc=True)
        .order("created_at", desc=True)
        .execute()
    )

    return {
        "status": "success",
        "employee_id": employee_id,
        "new_assignment": (ins_res.data or [None])[0],
        "transfers": _enrich_assignment_history(supabase, t_id, hist_res.data or []),
    }
