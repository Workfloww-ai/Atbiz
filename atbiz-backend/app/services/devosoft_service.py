from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional
import httpx

from app.config import settings
from app.services.attendance_service import (
    calculate_shift_metrics,
    merge_shift_config,
    normalize_phone,
    parse_iso_datetime,
    validate_geo_and_floor,
)


class DevosoftNotConfiguredError(RuntimeError):
    """Raised when Devosoft API credentials/base URL are not yet configured."""


def is_devosoft_configured() -> bool:
    has_base = bool(settings.DEVOSOFT_API_BASE_URL)
    has_auth = bool(settings.DEVOSOFT_API_KEY) or bool(
        settings.DEVOSOFT_USERNAME and settings.DEVOSOFT_PASSWORD
    )
    return has_base and has_auth


def get_devosoft_status() -> Dict[str, Any]:
    """Return safe integration status without exposing any secret credentials."""
    auth_mode = "unconfigured"
    if settings.DEVOSOFT_API_KEY:
        auth_mode = "api_key"
    elif settings.DEVOSOFT_USERNAME and settings.DEVOSOFT_PASSWORD:
        auth_mode = "basic_or_token"

    return {
        "configured": is_devosoft_configured(),
        "base_url_configured": bool(settings.DEVOSOFT_API_BASE_URL),
        "webhook_secret_configured": bool(settings.DEVOSOFT_WEBHOOK_SECRET),
        "auth_mode": auth_mode,
        "poll_enabled": settings.DEVOSOFT_POLL_ENABLED,
        "poll_interval_minutes": settings.DEVOSOFT_POLL_INTERVAL_MINUTES,
        "credential_scope": "global",
    }


def normalize_devosoft_record(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize a raw Devosoft attendance log or webhook payload into canonical fields."""
    phone = (
        raw.get("phone")
        or raw.get("mobile")
        or raw.get("phone_number")
        or raw.get("employee_phone")
        or raw.get("number")
        or ""
    )
    check_in_raw = (
        raw.get("check_in_time")
        or raw.get("check_in")
        or raw.get("punch_in")
        or raw.get("in_time")
    )
    check_out_raw = (
        raw.get("check_out_time")
        or raw.get("check_out")
        or raw.get("punch_out")
        or raw.get("out_time")
    )
    lat = raw.get("latitude") if raw.get("latitude") is not None else raw.get("lat")
    lng = (
        raw.get("longitude")
        if raw.get("longitude") is not None
        else (raw.get("lng") if raw.get("lng") is not None else raw.get("lon"))
    )
    alt = (
        raw.get("altitude_m")
        if raw.get("altitude_m") is not None
        else (raw.get("altitude") if raw.get("altitude") is not None else raw.get("alt"))
    )

    return {
        "phone": str(phone).strip(),
        "normalized_phone": normalize_phone(str(phone)),
        "attendance_date": raw.get("attendance_date") or raw.get("date"),
        "check_in_time": check_in_raw,
        "check_out_time": check_out_raw,
        "latitude": lat,
        "longitude": lng,
        "altitude_m": alt,
        "external_status": raw.get("status") or raw.get("external_status"),
        "external_record_id": str(
            raw.get("external_record_id")
            or raw.get("record_id")
            or raw.get("id")
            or ""
        ).strip()
        or None,
        "raw_payload": raw,
    }


async def fetch_devosoft_attendance_logs(
    from_date: date,
    to_date: date,
) -> List[Dict[str, Any]]:
    """
    Fetch raw attendance logs from Devosoft API.
    Once Devosoft API documentation & endpoints are provided, update the path/headers here.
    """
    if not is_devosoft_configured():
        raise DevosoftNotConfiguredError(
            "Devosoft API credentials are not configured yet. "
            "Set DEVOSOFT_API_BASE_URL and DEVOSOFT_API_KEY (or username/password) in backend .env."
        )

    headers: Dict[str, str] = {"Accept": "application/json"}
    if settings.DEVOSOFT_API_KEY:
        headers["Authorization"] = f"Bearer {settings.DEVOSOFT_API_KEY}"

    url = f"{settings.DEVOSOFT_API_BASE_URL.rstrip('/')}/attendance/logs"
    params = {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()}

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(url, headers=headers, params=params)
        resp.raise_for_status()
        payload = resp.json()

    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("records", "data", "logs", "items"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def ingest_attendance_batch(
    supabase: Any,
    tenant_id: str,
    raw_records: List[Dict[str, Any]],
    source: str = "devosoft_webhook",
) -> Dict[str, Any]:
    """
    Ingest a batch of Devosoft attendance logs for a tenant:
    - Match employees by normalized phone number
    - Resolve active employee_assignments (site_id, floor_id)
    - Validate geo-fence & altitude (Option A: always save, flag for review on mismatch)
    - Compute AT BiZ shift metrics (status, hours_worked, overtime_hours, late_minutes)
    - Record sync run summary in attendance_sync_runs
    """
    started_at = datetime.now(timezone.utc).isoformat()
    run_id: Optional[str] = None
    try:
        run_res = (
            supabase.table("attendance_sync_runs")
            .insert(
                {
                    "tenant_id": tenant_id,
                    "source": source,
                    "status": "running",
                    "started_at": started_at,
                    "records_fetched": len(raw_records),
                }
            )
            .execute()
        )
        if run_res.data:
            run_id = run_res.data[0].get("id")
    except Exception:
        run_id = None

    synced = 0
    flagged = 0
    unmatched = 0
    errors: List[str] = []
    unmatched_phones: List[str] = []

    try:
        emp_res = (
            supabase.table("employees")
            .select("id, phone, employee_code, first_name, last_name, status")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        emp_by_phone: Dict[str, Dict[str, Any]] = {}
        for emp in emp_res.data or []:
            norm = normalize_phone(emp.get("phone"))
            if norm:
                emp_by_phone[norm] = emp

        assign_res = (
            supabase.table("employee_assignments")
            .select("employee_id, client_id, site_id, floor_id, site_address, status, created_at")
            .eq("tenant_id", tenant_id)
            .order("created_at", desc=True)
            .execute()
        )
        assign_by_emp: Dict[str, Dict[str, Any]] = {}
        for a in assign_res.data or []:
            eid = a.get("employee_id")
            if not eid:
                continue
            existing = assign_by_emp.get(eid)
            if not existing or (existing.get("status") != "active" and a.get("status") == "active"):
                assign_by_emp[eid] = a

        sites_res = (
            supabase.table("client_sites")
            .select("*")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        sites_map = {s["id"]: s for s in (sites_res.data or [])}

        floors_res = (
            supabase.table("site_floors")
            .select("*")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        floors_map = {f["id"]: f for f in (floors_res.data or [])}
        floors_by_site_addr: Dict[tuple, Dict[str, Any]] = {}
        for f in floors_res.data or []:
            f_addr = (f.get("address") or "").strip().lower()
            if f.get("site_id") and f_addr and f.get("status", "active") == "active":
                floors_by_site_addr[(f["site_id"], f_addr)] = f

        client_settings_res = (
            supabase.table("client_settings")
            .select("client_id, config")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        client_cfg_map = {c["client_id"]: (c.get("config") or {}) for c in (client_settings_res.data or [])}

        for raw in raw_records:
            rec = normalize_devosoft_record(raw)
            norm_phone = rec["normalized_phone"]
            emp = emp_by_phone.get(norm_phone) if norm_phone else None
            if not emp:
                unmatched += 1
                if rec["phone"]:
                    unmatched_phones.append(rec["phone"])
                continue

            assign = assign_by_emp.get(emp["id"])
            if not assign or not assign.get("site_id"):
                unmatched += 1
                errors.append(f"Employee {emp.get('employee_code')} has no active site assignment.")
                continue

            site_id = assign["site_id"]
            client_id = assign["client_id"]
            floor_id = assign.get("floor_id")
            site_row = sites_map.get(site_id)
            floor_row = floors_map.get(floor_id) if floor_id else None
            if not floor_row and assign.get("site_address"):
                offer_addr_key = (site_id, str(assign["site_address"]).strip().lower())
                floor_row = floors_by_site_addr.get(offer_addr_key)
                if floor_row:
                    floor_id = floor_row["id"]

            check_in_dt = parse_iso_datetime(rec["check_in_time"])
            check_out_dt = parse_iso_datetime(rec["check_out_time"])

            att_date_str = rec.get("attendance_date")
            if not att_date_str and check_in_dt:
                att_date_str = check_in_dt.date().isoformat()
            if not att_date_str:
                att_date_str = date.today().isoformat()

            geo_status, dist_m, alt_diff_m, needs_review, geo_notes = validate_geo_and_floor(
                rec.get("latitude"),
                rec.get("longitude"),
                rec.get("altitude_m"),
                site_row,
                floor_row,
            )

            shift_cfg = merge_shift_config(
                site_row.get("shift_config") if site_row else None,
                client_cfg_map.get(client_id),
            )
            metrics = calculate_shift_metrics(check_in_dt, check_out_dt, shift_cfg)

            upsert_row = {
                "tenant_id": tenant_id,
                "employee_id": emp["id"],
                "client_id": client_id,
                "site_id": site_id,
                "floor_id": floor_id,
                "attendance_date": att_date_str,
                "check_in_time": check_in_dt.isoformat() if check_in_dt else None,
                "check_out_time": check_out_dt.isoformat() if check_out_dt else None,
                "hours_worked": metrics["hours_worked"],
                "overtime_hours": metrics["overtime_hours"],
                "late_minutes": metrics["late_minutes"],
                "status": metrics["status"],
                "verification_mode": "geo_tag" if geo_status == "valid" else "biometric",
                "check_in_lat": rec.get("latitude"),
                "check_in_lng": rec.get("longitude"),
                "check_in_altitude_m": rec.get("altitude_m"),
                "distance_from_site_m": dist_m,
                "altitude_diff_m": alt_diff_m,
                "geo_validation_status": geo_status,
                "geo_validation_notes": geo_notes,
                "needs_supervisor_review": needs_review,
                "external_source": "devosoft",
                "external_record_id": rec.get("external_record_id"),
                "external_status": rec.get("external_status"),
                "raw_payload": rec.get("raw_payload") or {},
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

            supabase.table("attendance_records").upsert(
                upsert_row,
                on_conflict="tenant_id,employee_id,attendance_date",
            ).execute()

            synced += 1
            if needs_review:
                flagged += 1

        if run_id:
            supabase.table("attendance_sync_runs").update(
                {
                    "status": "completed",
                    "completed_at": datetime.now(timezone.utc).isoformat(),
                    "records_synced": synced,
                    "records_flagged": flagged,
                    "records_unmatched": unmatched,
                    "details": {
                        "unmatched_phones": unmatched_phones[:25],
                        "errors": errors[:25],
                    },
                }
            ).eq("id", run_id).execute()

        return {
            "run_id": run_id,
            "status": "completed",
            "records_fetched": len(raw_records),
            "records_synced": synced,
            "records_flagged": flagged,
            "records_unmatched": unmatched,
            "unmatched_phones": unmatched_phones[:25],
            "errors": errors[:25],
        }
    except Exception as exc:
        if run_id:
            try:
                supabase.table("attendance_sync_runs").update(
                    {
                        "status": "failed",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                        "error_message": str(exc),
                    }
                ).eq("id", run_id).execute()
            except Exception:
                pass
        raise
