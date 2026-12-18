from datetime import date, datetime, time, timedelta, timezone
import hashlib
import os
import secrets
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo
import httpx
import jwt
from fastapi import HTTPException, status

from app.config import settings
from app.services.attendance_service import haversine_distance_m, normalize_phone
from app.services.shift_rules_service import is_weekly_off_date, resolve_shift_rule

IST = ZoneInfo("Asia/Kolkata")


def _get_employee_jwt_secret() -> str:
    return (
        settings.SUPABASE_JWT_SECRET
        or os.getenv("EMPLOYEE_PUNCH_JWT_SECRET", "")
        or "atbiz-employee-punch-dev-secret-key"
    )


def _hash_otp(otp: str) -> str:
    return hashlib.sha256(otp.strip().encode("utf-8")).hexdigest()


def create_employee_punch_token(employee_id: str, tenant_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": employee_id,
        "tenant_id": tenant_id,
        "role": "employee_punch",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=7)).timestamp()),
    }
    return jwt.encode(payload, _get_employee_jwt_secret(), algorithm="HS256")


def decode_employee_punch_token(token: str) -> Dict[str, str]:
    try:
        decoded = jwt.decode(token, _get_employee_jwt_secret(), algorithms=["HS256"])
        if decoded.get("role") != "employee_punch" or not decoded.get("sub") or not decoded.get("tenant_id"):
            raise HTTPException(status_code=401, detail="Invalid employee punch token.")
        return {"employee_id": decoded["sub"], "tenant_id": decoded["tenant_id"]}
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Expired or invalid employee punch token.")


def _find_single_active_employee_by_phone(supabase: Any, phone: str) -> Dict[str, Any]:
    norm = normalize_phone(phone)
    if len(norm) < 10:
        raise HTTPException(status_code=400, detail="Enter a valid 10-digit phone number.")

    emp_res = (
        supabase.table("employees")
        .select("id, tenant_id, employee_code, first_name, last_name, phone, status")
        .eq("status", "active")
        .execute()
    )
    matches = [e for e in (emp_res.data or []) if normalize_phone(e.get("phone")) == norm]
    if not matches:
        raise HTTPException(status_code=404, detail="No active employee found with this phone number.")
    if len(matches) > 1:
        raise HTTPException(
            status_code=409,
            detail="Multiple active employees share this phone number. Contact HR/Admin to resolve.",
        )
    return matches[0]


def _send_otp_via_dovesoft(phone: str, otp: str) -> None:
    """Send 6-digit OTP via configured Dovesoft WhatsApp/SMS gateway. Never logs OTP."""
    if not settings.DOVESOFT_API_KEY or not settings.DOVESOFT_WABA_NUMBER:
        raise HTTPException(
            status_code=503,
            detail="OTP delivery provider (Dovesoft) is not configured on the server.",
        )
    to_number = f"91{normalize_phone(phone)}"
    payload = {
        "messaging_product": "whatsapp",
        "to": to_number,
        "type": "text",
        "text": {"body": f"Your AT BiZ attendance verification OTP is {otp}. Valid for 5 minutes."},
    }
    headers = {
        "wabaNumber": settings.DOVESOFT_WABA_NUMBER,
        "Key": settings.DOVESOFT_API_KEY,
        "Content-Type": "application/json",
    }
    resp = httpx.post(settings.DOVESOFT_SEND_URL, json=payload, headers=headers, timeout=10.0)
    resp.raise_for_status()


def request_employee_otp(supabase: Any, phone: str) -> Dict[str, Any]:
    norm = normalize_phone(phone)
    matched = _find_single_active_employee_by_phone(supabase, phone)

    now = datetime.now(timezone.utc)
    one_hour_ago = (now - timedelta(hours=1)).isoformat()
    recent_res = (
        supabase.table("employee_otp_sessions")
        .select("id, created_at")
        .eq("tenant_id", matched["tenant_id"])
        .eq("employee_id", matched["id"])
        .gte("created_at", one_hour_ago)
        .order("created_at", desc=True)
        .execute()
    )
    recent_otps = recent_res.data or []
    if len(recent_otps) >= 5:
        raise HTTPException(status_code=429, detail="Too many OTP requests. Try again after an hour.")
    if recent_otps:
        last_raw = str(recent_otps[0].get("created_at") or "").replace("Z", "+00:00")
        if last_raw and (now - datetime.fromisoformat(last_raw)).total_seconds() < 60:
            raise HTTPException(status_code=429, detail="Please wait 60 seconds before requesting another OTP.")

    otp = f"{secrets.randbelow(900000) + 100000}"
    expires_at = (now + timedelta(minutes=5)).isoformat()
    _send_otp_via_dovesoft(norm, otp)

    supabase.table("employee_otp_sessions").insert(
        {
            "tenant_id": matched["tenant_id"],
            "employee_id": matched["id"],
            "phone": norm,
            "otp_hash": _hash_otp(otp),
            "expires_at": expires_at,
            "attempts": 0,
        }
    ).execute()

    return {
        "sent": True,
        "expires_in_seconds": 300,
        "employee_name": f"{matched.get('first_name') or ''} {matched.get('last_name') or ''}".strip(),
    }


def verify_employee_otp(supabase: Any, phone: str, otp: str) -> Dict[str, Any]:
    norm = normalize_phone(phone)
    if not norm or not otp.strip():
        raise HTTPException(status_code=400, detail="Phone and OTP are required.")

    matched = _find_single_active_employee_by_phone(supabase, phone)

    sess_res = (
        supabase.table("employee_otp_sessions")
        .select("*")
        .eq("tenant_id", matched["tenant_id"])
        .eq("employee_id", matched["id"])
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    if not sess_res.data:
        raise HTTPException(status_code=400, detail="No OTP requested. Please request a new OTP.")
    sess = sess_res.data[0]
    if sess.get("verified_at"):
        raise HTTPException(status_code=400, detail="OTP already used. Please request a new OTP.")
    if int(sess.get("attempts") or 0) >= 5:
        raise HTTPException(status_code=429, detail="Too many failed attempts. Request a new OTP.")

    exp_raw = str(sess.get("expires_at") or "").replace("Z", "+00:00")
    if datetime.fromisoformat(exp_raw) < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="OTP expired. Please request a new OTP.")

    if sess.get("otp_hash") != _hash_otp(otp):
        supabase.table("employee_otp_sessions").update(
            {"attempts": int(sess.get("attempts") or 0) + 1}
        ).eq("id", sess["id"]).execute()
        raise HTTPException(status_code=400, detail="Invalid OTP.")

    supabase.table("employee_otp_sessions").update(
        {"verified_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", sess["id"]).execute()

    token = create_employee_punch_token(matched["id"], matched["tenant_id"])
    return {
        "token": token,
        "employee": {
            "id": matched["id"],
            "tenant_id": matched["tenant_id"],
            "employee_code": matched.get("employee_code"),
            "name": f"{matched.get('first_name') or ''} {matched.get('last_name') or ''}".strip(),
            "phone": matched.get("phone"),
        },
    }


def evaluate_punch_geofence(
    site: Optional[Dict[str, Any]],
    lat: Optional[float],
    lng: Optional[float],
    accuracy_m: Optional[float],
    max_gps_accuracy_m: float = 150.0,
) -> Tuple[bool, str, str]:
    """
    Evaluate mobile punch against site geofence.
    - Sites without lat/lng: counted normally with 'Location not set' warning.
    - Missing punch coords / poor accuracy / outside radius: NOT blocked; marked NV with reason.
    - Altitude is stored on punch, never decides verification.
    Returns (geo_verified, verification_status, reason).
    """
    if not site or site.get("lat") is None or site.get("lng") is None:
        return True, "location_not_set", "Location not set on site"

    if lat is None or lng is None:
        return False, "not_verified", "Location off or permission denied"

    if accuracy_m is None or float(accuracy_m) > float(max_gps_accuracy_m):
        acc_str = f"{float(accuracy_m):.0f}m" if accuracy_m is not None else "unknown"
        return (
            False,
            "not_verified",
            f"GPS accuracy too poor ({acc_str} > {float(max_gps_accuracy_m):.0f}m)",
        )

    radius_m = float(site.get("radius_m") or 100)
    dist_m = haversine_distance_m(float(lat), float(lng), float(site["lat"]), float(site["lng"]))
    if dist_m > radius_m:
        return (
            False,
            "not_verified",
            f"Outside site radius ({dist_m:.0f}m > {radius_m:.0f}m)",
        )

    return True, "verified", f"Inside site radius ({dist_m:.0f}m <= {radius_m:.0f}m)"


def has_shift_ended(
    target_date: date,
    effective_rule: Dict[str, Any],
    now_utc: Optional[datetime] = None,
    buffer_minutes: int = 30,
) -> bool:
    """
    Determine whether an employee's shift (plus buffer) has ended in IST.
    - If out_time is set: compare now_ist against shift_end (+1 day if overnight) + buffer.
    - If out_time is empty: return True only after target_date is completely over in IST.
    """
    now_ist = (now_utc or datetime.now(timezone.utc)).astimezone(IST)
    out_raw = effective_rule.get("out_time")
    in_raw = effective_rule.get("in_time")
    if not out_raw:
        return now_ist.date() > target_date

    try:
        oh, om = [int(x) for x in str(out_raw).split(":")[:2]]
        shift_end_ist = datetime.combine(target_date, time(hour=oh, minute=om), tzinfo=IST)
        is_overnight = bool(effective_rule.get("overnight"))
        if not is_overnight and in_raw:
            ih, im = [int(x) for x in str(in_raw).split(":")[:2]]
            if (oh, om) <= (ih, im):
                is_overnight = True
        if is_overnight:
            shift_end_ist += timedelta(days=1)
        return now_ist >= shift_end_ist + timedelta(minutes=buffer_minutes)
    except Exception:
        return now_ist.date() > target_date


def recompute_employee_day_status(
    punches: List[Dict[str, Any]],
    site: Dict[str, Any],
    effective_rule: Dict[str, Any],
    target_date: date,
    is_holiday: bool = False,
    existing_day: Optional[Dict[str, Any]] = None,
    is_end_of_day: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Derive attendance_days fields from punches + shift rules.
    Never overwrites manual marks (is_manual=True).
    """
    if existing_day and existing_day.get("is_manual"):
        return None

    wo_pattern = effective_rule.get("weekly_off_pattern")
    if is_holiday:
        return {
            "status": "HOL",
            "verification_status": "verified",
            "verification_reason": None,
            "is_late": False,
            "flags": [],
            "in_time": None,
            "out_time": None,
        }
    if is_weekly_off_date(target_date, wo_pattern):
        return {
            "status": "WO",
            "verification_status": "verified",
            "verification_reason": None,
            "is_late": False,
            "flags": [],
            "in_time": None,
            "out_time": None,
        }

    if not punches:
        if not is_end_of_day:
            return None
        return {
            "status": "A",
            "verification_status": "verified",
            "verification_reason": "No punch recorded",
            "is_late": False,
            "flags": [],
            "in_time": None,
            "out_time": None,
        }

    ins = sorted(
        [p for p in punches if p.get("punch_type") == "IN"],
        key=lambda x: str(x.get("punched_at")),
    )
    outs = sorted(
        [p for p in punches if p.get("punch_type") == "OUT"],
        key=lambda x: str(x.get("punched_at")),
    )
    first_in = ins[0] if ins else None
    last_out = outs[-1] if outs else None

    in_dt = (
        datetime.fromisoformat(str(first_in["punched_at"]).replace("Z", "+00:00"))
        if first_in
        else None
    )
    out_dt = (
        datetime.fromisoformat(str(last_out["punched_at"]).replace("Z", "+00:00"))
        if last_out
        else None
    )

    flags: List[str] = []
    site_has_coords = site.get("lat") is not None and site.get("lng") is not None
    if not site_has_coords:
        flags.append("LOCATION_NOT_SET")

    # Check if any punch failed geofence verification
    unverified_punches = [p for p in punches if not p.get("geo_verified")]
    if unverified_punches and site_has_coords:
        reason = unverified_punches[0].get("verification_reason") or "Location not verified"
        return {
            "status": "NV",
            "verification_status": "not_verified",
            "verification_reason": reason,
            "is_late": False,
            "flags": flags,
            "in_time": in_dt.isoformat() if in_dt else None,
            "out_time": out_dt.isoformat() if out_dt else None,
        }

    # Late flag check (Late is a flag, not a status)
    is_late = False
    in_time_cfg = effective_rule.get("in_time")
    if in_dt and in_time_cfg:
        try:
            hh, mm = [int(x) for x in str(in_time_cfg).split(":")[:2]]
            local_in = in_dt.astimezone(IST)
            sched_in = datetime.combine(target_date, time(hour=hh, minute=mm), tzinfo=IST)
            grace = int(effective_rule.get("late_grace_minutes") or 0)
            if (local_in - sched_in).total_seconds() > grace * 60:
                is_late = True
                flags.append("LATE")
        except Exception:
            pass

    if (first_in and not last_out) or (last_out and not first_in):
        return {
            "status": "MP",
            "verification_status": "location_not_set" if not site_has_coords else "verified",
            "verification_reason": "Location not set" if not site_has_coords else None,
            "is_late": is_late,
            "flags": flags,
            "in_time": in_dt.isoformat() if in_dt else None,
            "out_time": out_dt.isoformat() if out_dt else None,
        }

    # Compute worked hours (subtract break_minutes)
    worked_hours = 0.0
    if in_dt and out_dt and out_dt >= in_dt:
        break_mins = float(effective_rule.get("break_minutes") or 0)
        worked_hours = max(0.0, ((out_dt - in_dt).total_seconds() / 3600.0) - (break_mins / 60.0))

    min_full = float(effective_rule.get("min_hours_full_day") or 8.0)
    min_half = float(effective_rule.get("min_hours_half_day") or 4.0)
    if worked_hours >= min_full:
        day_status = "P"
    elif worked_hours >= min_half:
        day_status = "H"
    else:
        day_status = "A"

    return {
        "status": day_status,
        "verification_status": "location_not_set" if not site_has_coords else "verified",
        "verification_reason": "Location not set" if not site_has_coords else None,
        "is_late": is_late,
        "flags": flags,
        "in_time": in_dt.isoformat() if in_dt else None,
        "out_time": out_dt.isoformat() if out_dt else None,
    }


def apply_consecutive_streak_flags(
    days_rows: List[Dict[str, Any]],
    abs_threshold: int = 3,
    nv_threshold: int = 3,
) -> List[Dict[str, Any]]:
    """
    Evaluate consecutive working-day streaks for A and NV separately.
    Skips WO, HOL, and L (they neither increment nor break a streak).
    Adds or removes CONSECUTIVE_ABSENT and CONSECUTIVE_NV flags accordingly.
    Returns rows whose `flags` changed.
    """
    ordered = sorted(days_rows, key=lambda r: str(r.get("attendance_date")))
    abs_run: List[Dict[str, Any]] = []
    nv_run: List[Dict[str, Any]] = []
    should_flag_abs = set()
    should_flag_nv = set()

    for row in ordered:
        st = row.get("status")
        if st in ("WO", "HOL", "L"):
            continue

        if st == "A":
            abs_run.append(row)
        else:
            if len(abs_run) >= abs_threshold:
                for x in abs_run:
                    should_flag_abs.add(x["id"])
            abs_run = []

        if st == "NV":
            nv_run.append(row)
        else:
            if len(nv_run) >= nv_threshold:
                for x in nv_run:
                    should_flag_nv.add(x["id"])
            nv_run = []

    if len(abs_run) >= abs_threshold:
        for x in abs_run:
            should_flag_abs.add(x["id"])
    if len(nv_run) >= nv_threshold:
        for x in nv_run:
            should_flag_nv.add(x["id"])

    changed: List[Dict[str, Any]] = []
    for row in ordered:
        old_flags = list(row.get("flags") or [])
        new_flags = [f for f in old_flags if f not in ("CONSECUTIVE_ABSENT", "CONSECUTIVE_NV")]
        if row["id"] in should_flag_abs:
            new_flags.append("CONSECUTIVE_ABSENT")
        if row["id"] in should_flag_nv:
            new_flags.append("CONSECUTIVE_NV")
        if new_flags != old_flags:
            changed.append({**row, "flags": new_flags})
    return changed


def run_daily_attendance_recompute(supabase: Any, target_date: Optional[date] = None) -> Dict[str, int]:
    """
    Recompute attendance_days and streak flags for all sites with punch_go_live_date <= target_date.
    - Never marks dates before site.punch_go_live_date.
    - Never marks dates before assignment.start_date.
    - Never overwrites manual marks (is_manual=True).
    """
    ref_d = target_date or (datetime.now(IST).date() - timedelta(days=1))
    sites = supabase.table("attendance_sites").select("*").execute().data or []
    updated_days = 0
    updated_streaks = 0

    for site in sites:
        go_live_raw = site.get("punch_go_live_date")
        if not go_live_raw:
            continue
        go_live_d = date.fromisoformat(str(go_live_raw)[:10])
        if ref_d < go_live_d:
            continue

        t_id = site["tenant_id"]
        site_id = site["id"]
        asgs = (
            supabase.table("employee_assignments")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("attendance_site_id", site_id)
            .eq("status", "active")
            .execute()
            .data
            or []
        )
        if not asgs:
            continue

        sr_rows = supabase.table("shift_rules").select("*").eq("tenant_id", t_id).execute().data or []
        hol_rows = (
            supabase.table("site_holidays")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("holiday_date", ref_d.isoformat())
            .execute()
            .data
            or []
        )
        is_hol = any(
            (not h.get("attendance_site_id") or h.get("attendance_site_id") == site_id)
            and (not h.get("client_id") or h.get("client_id") == site["client_id"])
            for h in hol_rows
        )

        day_start_utc = datetime.combine(ref_d, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)
        day_end_utc = day_start_utc + timedelta(hours=24)

        for asg in asgs:
            s_raw = asg.get("start_date")
            start_d = date.fromisoformat(str(s_raw)[:10]) if s_raw else ref_d
            if ref_d < start_d:
                continue

            emp_id = asg["employee_id"]
            existing_res = (
                supabase.table("attendance_days")
                .select("*")
                .eq("tenant_id", t_id)
                .eq("employee_id", emp_id)
                .eq("attendance_date", ref_d.isoformat())
                .execute()
            )
            existing_day = existing_res.data[0] if existing_res.data else None
            if existing_day and existing_day.get("is_manual"):
                continue

            punches = (
                supabase.table("punches")
                .select("*")
                .eq("tenant_id", t_id)
                .eq("employee_id", emp_id)
                .gte("punched_at", day_start_utc.isoformat())
                .lt("punched_at", day_end_utc.isoformat())
                .execute()
                .data
                or []
            )
            resolved = resolve_shift_rule(
                sr_rows,
                tenant_id=t_id,
                client_id=asg.get("client_id"),
                attendance_site_id=site_id,
                position_id=asg.get("position_id"),
                employee_id=emp_id,
                target_date=ref_d,
            )
            eff_rule = resolved["effective"]
            is_ended = has_shift_ended(ref_d, eff_rule)
            computed = recompute_employee_day_status(
                punches=punches,
                site=site,
                effective_rule=eff_rule,
                target_date=ref_d,
                is_holiday=is_hol,
                existing_day=existing_day,
                is_end_of_day=is_ended,
            )
            if computed is None:
                continue

            supabase.table("attendance_days").upsert(
                {
                    "tenant_id": t_id,
                    "employee_id": emp_id,
                    "assignment_id": asg["id"],
                    "client_id": asg["client_id"],
                    "attendance_site_id": site_id,
                    "attendance_date": ref_d.isoformat(),
                    "status": computed["status"],
                    "in_time": computed["in_time"],
                    "out_time": computed["out_time"],
                    "is_late": computed["is_late"],
                    "flags": computed["flags"],
                    "verification_status": computed["verification_status"],
                    "verification_reason": computed["verification_reason"],
                    "is_manual": False,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                },
                on_conflict="tenant_id,employee_id,attendance_date",
            ).execute()
            updated_days += 1

            recent_days = (
                supabase.table("attendance_days")
                .select("*")
                .eq("tenant_id", t_id)
                .eq("employee_id", emp_id)
                .eq("attendance_site_id", site_id)
                .gte("attendance_date", go_live_d.isoformat())
                .execute()
                .data
                or []
            )
            changed = apply_consecutive_streak_flags(
                recent_days,
                abs_threshold=int(eff_rule.get("consecutive_absence_flag_threshold") or 3),
                nv_threshold=int(eff_rule.get("consecutive_nv_flag_threshold") or 3),
            )
            for ch in changed:
                supabase.table("attendance_days").update({"flags": ch["flags"]}).eq("id", ch["id"]).execute()
                updated_streaks += 1

    return {"updated_days": updated_days, "updated_streaks": updated_streaks}
