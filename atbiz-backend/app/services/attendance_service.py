import math
import re
from datetime import datetime, time, timezone
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo


EARTH_RADIUS_METERS = 6_371_000.0
DEFAULT_GEOFENCE_RADIUS_M = 100
DEFAULT_ALTITUDE_TOLERANCE_M = 5.0

DEFAULT_SHIFT_CONFIG: Dict[str, Any] = {
    "shift_start_time": "09:00",
    "shift_duration_hours": 8.0,
    "grace_period_minutes": 15,
    "half_day_threshold_hours": 4.0,
    "overtime_after_hours": 8.0,
    "timezone": "Asia/Kolkata",
}


def normalize_phone(phone: Optional[str]) -> str:
    """Normalize a phone number to its trailing 10 digits for cross-system matching."""
    digits = re.sub(r"\D+", "", str(phone or ""))
    if len(digits) > 10:
        return digits[-10:]
    return digits


def haversine_distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate great-circle distance in metres between two WGS84 coordinates."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return round(EARTH_RADIUS_METERS * c, 2)


def _to_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def validate_geo_and_floor(
    punch_lat: Any,
    punch_lng: Any,
    punch_alt: Any,
    site: Optional[Dict[str, Any]],
    floor: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Optional[float], Optional[float], bool, str]:
    """
    Validate a punch coordinate against the employee's assigned floor (or site fallback).

    Returns:
        (geo_validation_status, distance_m, altitude_diff_m, needs_supervisor_review, notes)
    """
    p_lat = _to_float(punch_lat)
    p_lng = _to_float(punch_lng)
    p_alt = _to_float(punch_alt)

    if p_lat is None or p_lng is None:
        return (
            "location_unverified",
            None,
            None,
            True,
            "No GPS coordinates received from attendance source.",
        )

    target = floor if (floor and _to_float(floor.get("latitude")) is not None and _to_float(floor.get("longitude")) is not None) else site
    if not target:
        return (
            "location_unverified",
            None,
            None,
            True,
            "Employee has no assigned site/floor geo-fence configured.",
        )

    t_lat = _to_float(target.get("latitude"))
    t_lng = _to_float(target.get("longitude"))
    if t_lat is None or t_lng is None:
        return (
            "location_unverified",
            None,
            None,
            True,
            "Assigned site/floor does not have latitude and longitude configured.",
        )

    radius_m = float(_to_float(target.get("geofence_radius_m")) or DEFAULT_GEOFENCE_RADIUS_M)
    distance_m = haversine_distance_m(p_lat, p_lng, t_lat, t_lng)

    if distance_m > radius_m:
        return (
            "out_of_geofence",
            distance_m,
            None,
            True,
            f"Punch is {distance_m:.1f}m away (allowed radius: {radius_m:.0f}m).",
        )

    # Floor-level altitude validation (only when both floor altitude and punch altitude exist)
    t_alt = _to_float(floor.get("altitude_m")) if floor else _to_float(target.get("altitude_m"))
    alt_diff: Optional[float] = None
    if t_alt is not None and p_alt is not None:
        tolerance_m = float(
            _to_float((floor or target).get("altitude_tolerance_m"))
            if (floor or target).get("altitude_tolerance_m") is not None
            else DEFAULT_ALTITUDE_TOLERANCE_M
        )
        alt_diff = round(abs(p_alt - t_alt), 2)
        if alt_diff > tolerance_m:
            return (
                "floor_mismatch",
                distance_m,
                alt_diff,
                True,
                f"Altitude diff {alt_diff:.1f}m exceeds ±{tolerance_m:.1f}m tolerance.",
            )

    return ("valid", distance_m, alt_diff, False, "Within site/floor geo-fence.")


def parse_iso_datetime(value: Any) -> Optional[datetime]:
    """Parse ISO-8601 datetime string or datetime object to timezone-aware UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    raw = str(value).strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def merge_shift_config(site_shift_config: Optional[Dict[str, Any]], client_config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Merge default shift config with client-level and site-level overrides."""
    merged = dict(DEFAULT_SHIFT_CONFIG)
    if isinstance(client_config, dict):
        client_shift = client_config.get("shift_config") if isinstance(client_config.get("shift_config"), dict) else {}
        for k, v in client_shift.items():
            if v is not None and v != "":
                merged[k] = v
    if isinstance(site_shift_config, dict):
        for k, v in site_shift_config.items():
            if v is not None and v != "":
                merged[k] = v
    return merged


def calculate_shift_metrics(
    check_in: Optional[datetime],
    check_out: Optional[datetime],
    shift_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Calculate AT BiZ attendance status, hours_worked, overtime_hours, and late_minutes
    from raw check-in/check-out timestamps and configurable shift rules.
    """
    cfg = merge_shift_config(shift_config)
    tz_name = str(cfg.get("timezone") or "Asia/Kolkata")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    if not check_in:
        return {
            "status": "absent",
            "hours_worked": 0.0,
            "overtime_hours": 0.0,
            "late_minutes": 0,
        }

    local_in = check_in.astimezone(tz)
    start_str = str(cfg.get("shift_start_time") or "09:00")
    try:
        hh, mm = [int(p) for p in start_str.split(":")[:2]]
        shift_start_t = time(hour=hh, minute=mm)
    except Exception:
        shift_start_t = time(hour=9, minute=0)

    scheduled_start = datetime.combine(local_in.date(), shift_start_t, tzinfo=tz)
    grace_minutes = int(float(cfg.get("grace_period_minutes") or 15))
    raw_late = int((local_in - scheduled_start).total_seconds() // 60)
    late_minutes = max(0, raw_late) if raw_late > grace_minutes else 0

    hours_worked: Optional[float] = None
    overtime_hours = 0.0
    half_day_threshold = float(cfg.get("half_day_threshold_hours") or 4.0)
    overtime_after = float(cfg.get("overtime_after_hours") or cfg.get("shift_duration_hours") or 8.0)

    if check_out and check_out >= check_in:
        hours_worked = round((check_out - check_in).total_seconds() / 3600.0, 2)
        if hours_worked > overtime_after:
            overtime_hours = round(hours_worked - overtime_after, 2)

        if hours_worked < half_day_threshold:
            computed_status = "half_day"
        elif late_minutes > 0:
            computed_status = "late"
        else:
            computed_status = "present"
    else:
        # Checked in but not yet checked out
        computed_status = "late" if late_minutes > 0 else "present"

    return {
        "status": computed_status,
        "hours_worked": hours_worked,
        "overtime_hours": overtime_hours,
        "late_minutes": late_minutes,
    }


def ensure_attendance_site_for_offer_address(
    supabase: Any,
    tenant_id: str,
    client_id: str,
    state_site_id: str,
    site_address: Optional[str],
) -> Optional[str]:
    """
    Ensure a physical attendance site entry exists in `site_floors` for an offer letter's
    `site_address` under (tenant_id, client_id, state_site_id). Returns the floor/site ID
    if found or created, or None on empty address / error.
    """
    cleaned = (site_address or "").strip()
    if not cleaned or not tenant_id or not client_id or not state_site_id:
        return None
    try:
        existing_res = (
            supabase.table("site_floors")
            .select("id, address, floor_name")
            .eq("tenant_id", tenant_id)
            .eq("site_id", state_site_id)
            .execute()
        )
        target_lower = cleaned.lower()
        for row in existing_res.data or []:
            if (row.get("address") or "").strip().lower() == target_lower:
                return row.get("id")

        base_name = cleaned[:90].strip()
        existing_names = {(row.get("floor_name") or "").strip().lower() for row in (existing_res.data or [])}
        floor_name = base_name
        idx = 2
        while floor_name.lower() in existing_names:
            suffix = f" ({idx})"
            floor_name = f"{base_name[: 100 - len(suffix)]}{suffix}"
            idx += 1

        insert_res = (
            supabase.table("site_floors")
            .insert(
                {
                    "tenant_id": tenant_id,
                    "client_id": client_id,
                    "site_id": state_site_id,
                    "floor_name": floor_name,
                    "address": cleaned,
                    "geofence_radius_m": DEFAULT_GEOFENCE_RADIUS_M,
                    "altitude_tolerance_m": DEFAULT_ALTITUDE_TOLERANCE_M,
                    "status": "active",
                }
            )
            .execute()
        )
        if insert_res.data:
            return insert_res.data[0].get("id")
    except Exception:
        return None
    return None
