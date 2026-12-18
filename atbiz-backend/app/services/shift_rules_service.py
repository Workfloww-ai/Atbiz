from datetime import date
import re
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException, status

from app.services.site_master_service import normalize_text

ALL_WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]

RULE_FIELDS = [
    "in_time",
    "out_time",
    "overnight",
    "break_minutes",
    "late_grace_minutes",
    "early_grace_minutes",
    "min_hours_full_day",
    "min_hours_half_day",
    "weekly_off_pattern",
    "geofence_mode",
    "regularization_window_days",
    "consecutive_absence_flag_threshold",
    "consecutive_nv_flag_threshold",
    "max_gps_accuracy_m",
]

BASE_RULE_DEFAULTS: Dict[str, Any] = {
    "in_time": None,
    "out_time": None,
    "overnight": False,
    "break_minutes": 60,
    "late_grace_minutes": 15,
    "early_grace_minutes": 15,
    "min_hours_full_day": 8.0,
    "min_hours_half_day": 4.0,
    "weekly_off_pattern": {
        "days": ["SUN"],
        "second_fourth_sat": False,
        "rotational": False,
        "rotational_interval_days": None,
        "rotational_anchor_date": None,
    },
    "geofence_mode": "FLAG",
    "regularization_window_days": 7,
    "consecutive_absence_flag_threshold": 3,
    "consecutive_nv_flag_threshold": 3,
    "max_gps_accuracy_m": 150,
}


def derive_working_days(weekly_off_pattern: Optional[Dict[str, Any]]) -> List[str]:
    """Derive working days directly from weekly_off_pattern so they never conflict."""
    pattern = weekly_off_pattern or {}
    off_days = {str(d).upper() for d in (pattern.get("days") or ["SUN"])}
    return [d for d in ALL_WEEKDAYS if d not in off_days]


def is_weekly_off_date(target_date: date, weekly_off_pattern: Optional[Dict[str, Any]]) -> bool:
    """Evaluate whether target_date is a weekly off under days, 2nd/4th Sat, or rotational anchor."""
    pattern = weekly_off_pattern or {}
    off_days = {str(d).upper() for d in (pattern.get("days") or ["SUN"])}
    wd_code = ALL_WEEKDAYS[target_date.weekday()]
    if wd_code in off_days:
        return True

    if pattern.get("second_fourth_sat") and target_date.weekday() == 5:
        if (8 <= target_date.day <= 14) or (22 <= target_date.day <= 28):
            return True

    if pattern.get("rotational"):
        anchor_raw = pattern.get("rotational_anchor_date")
        interval = pattern.get("rotational_interval_days")
        try:
            interval_int = int(interval)
            if anchor_raw and interval_int > 0:
                anchor = date.fromisoformat(str(anchor_raw)[:10])
                diff = (target_date - anchor).days
                if diff >= 0 and diff % interval_int == 0:
                    return True
        except Exception:
            pass

    return False


def build_scope_key(
    scope: str,
    tenant_id: str,
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    employee_id: Optional[str] = None,
) -> str:
    if scope == "tenant":
        return tenant_id
    if scope == "client" and client_id:
        return client_id
    if scope == "client_position" and client_id and position_id:
        return f"{client_id}:{position_id}"
    if scope == "site" and attendance_site_id:
        return attendance_site_id
    if scope == "site_position" and attendance_site_id and position_id:
        return f"{attendance_site_id}:{position_id}"
    if scope == "employee" and employee_id:
        return employee_id
    raise HTTPException(status_code=400, detail=f"Missing required IDs for scope '{scope}'.")


def _latest_effective_rule(
    rules_rows: List[Dict[str, Any]],
    scope: str,
    scope_key: str,
    target_date: date,
) -> Optional[Dict[str, Any]]:
    candidates = []
    for r in rules_rows:
        if r.get("scope") != scope or r.get("scope_key") != scope_key:
            continue
        eff_raw = r.get("effective_from")
        eff_d = date.fromisoformat(str(eff_raw)[:10]) if eff_raw else date(2026, 1, 1)
        if eff_d <= target_date:
            candidates.append((eff_d, int(r.get("version") or 1), r))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return candidates[0][2]


def resolve_shift_rule(
    rules_rows: List[Dict[str, Any]],
    tenant_id: str,
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    target_date: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Resolve each shift rule field independently, most specific first:
    employee -> site_position -> site -> client_position -> client -> tenant -> default.
    """
    ref_d = target_date or date.today()
    chain: List[Tuple[str, Optional[str]]] = [
        ("employee", employee_id),
        ("site_position", f"{attendance_site_id}:{position_id}" if attendance_site_id and position_id else None),
        ("site", attendance_site_id),
        ("client_position", f"{client_id}:{position_id}" if client_id and position_id else None),
        ("client", client_id),
        ("tenant", tenant_id),
    ]

    matched_rules: List[Tuple[str, Dict[str, Any]]] = []
    for scope, skey in chain:
        if not skey:
            continue
        rule = _latest_effective_rule(rules_rows, scope, skey, ref_d)
        if rule:
            matched_rules.append((scope, rule))

    effective: Dict[str, Any] = {}
    sources: Dict[str, Dict[str, Any]] = {}

    for field in RULE_FIELDS:
        resolved_val = BASE_RULE_DEFAULTS[field]
        resolved_src = {"scope": "default", "version": 0, "effective_from": None}
        for scope, rule in matched_rules:
            cfg = rule.get("config") or {}
            if field in cfg:
                resolved_val = cfg[field]
                resolved_src = {
                    "scope": scope,
                    "version": rule.get("version"),
                    "effective_from": str(rule.get("effective_from"))[:10],
                }
                break
        effective[field] = resolved_val
        sources[field] = resolved_src

    return {
        "effective": effective,
        "sources": sources,
        "derived_working_days": derive_working_days(effective.get("weekly_off_pattern")),
        "as_of_date": ref_d.isoformat(),
    }


def create_shift_rule_version(
    supabase: Any,
    tenant_id: str,
    scope: str,
    config: Dict[str, Any],
    effective_from: date,
    actor_user_id: Optional[str],
    client_id: Optional[str] = None,
    attendance_site_id: Optional[str] = None,
    position_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    ref_today = today or date.today()
    if effective_from < ref_today:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="effective_from cannot be earlier than today.",
        )

    scope_key = build_scope_key(
        scope, tenant_id, client_id, attendance_site_id, position_id, employee_id
    )
    existing_res = (
        supabase.table("shift_rules")
        .select("version")
        .eq("tenant_id", tenant_id)
        .eq("scope", scope)
        .eq("scope_key", scope_key)
        .execute()
    )
    max_ver = max((int(r.get("version") or 0) for r in (existing_res.data or [])), default=0)

    # Strip working_days if sent; working days are derived from weekly_off_pattern
    clean_cfg = {k: v for k, v in config.items() if k in RULE_FIELDS}

    insert_data = {
        "tenant_id": tenant_id,
        "scope": scope,
        "scope_key": scope_key,
        "client_id": client_id,
        "attendance_site_id": attendance_site_id,
        "position_id": position_id,
        "employee_id": employee_id,
        "config": clean_cfg,
        "effective_from": effective_from.isoformat(),
        "version": max_ver + 1,
        "created_by": actor_user_id,
    }
    res = supabase.table("shift_rules").insert(insert_data).execute()
    return res.data[0]


def find_or_create_position_for_designation(
    supabase: Any,
    tenant_id: str,
    client_id: Optional[str],
    designation: Optional[str],
) -> Optional[str]:
    """
    Match designation to an existing position ignoring case, spaces, and punctuation.
    Creates one if no match exists.
    """
    cleaned = (designation or "").strip()
    norm = normalize_text(cleaned)
    if not cleaned or not norm or not tenant_id:
        return None
    try:
        pos_res = (
            supabase.table("positions")
            .select("id, client_id, code, name")
            .eq("tenant_id", tenant_id)
            .execute()
        )
        all_pos = pos_res.data or []
        for p in all_pos:
            if normalize_text(p.get("name")) == norm:
                if not client_id or not p.get("client_id") or p.get("client_id") == client_id:
                    return p["id"]

        existing_codes = {str(p.get("code") or "").upper() for p in all_pos}
        base_code = re.sub(r"[^A-Z0-9]+", "", norm.upper())[:10] or "POS"
        code = base_code
        idx = 2
        while code in existing_codes:
            code = f"{base_code[:8]}{idx}"
            idx += 1

        ins = (
            supabase.table("positions")
            .insert(
                {
                    "tenant_id": tenant_id,
                    "client_id": client_id,
                    "code": code,
                    "name": cleaned[:150],
                    "status": "ACTIVE",
                }
            )
            .execute()
        )
        if ins.data:
            return ins.data[0].get("id")
    except Exception:
        return None
    return None
