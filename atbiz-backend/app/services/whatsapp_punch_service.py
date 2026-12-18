from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
import httpx

from app.config import settings
from app.services.attendance_service import normalize_phone
from app.services.punch_service import (
    IST,
    apply_consecutive_streak_flags,
    evaluate_punch_geofence,
    recompute_employee_day_status,
)
from app.services.shift_rules_service import resolve_shift_rule


def send_whatsapp_reply(phone: str, message: str) -> bool:
    """
    Provider adapter for outbound WhatsApp text replies.
    Uses Dovesoft if configured, otherwise Meta Cloud API.
    """
    norm = normalize_phone(phone)
    to_number = f"91{norm}" if len(norm) == 10 else norm

    if settings.DOVESOFT_API_KEY and settings.DOVESOFT_WABA_NUMBER:
        payload = {
            "messaging_product": "whatsapp",
            "to": to_number,
            "type": "text",
            "text": {"body": message},
        }
        headers = {
            "wabaNumber": settings.DOVESOFT_WABA_NUMBER,
            "Key": settings.DOVESOFT_API_KEY,
            "Content-Type": "application/json",
        }
        try:
            resp = httpx.post(settings.DOVESOFT_SEND_URL, json=payload, headers=headers, timeout=10.0)
            return resp.status_code < 400
        except Exception:
            return False

    if settings.WHATSAPP_API_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID:
        url = f"https://graph.facebook.com/v19.0/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": to_number,
            "type": "text",
            "text": {"body": message},
        }
        headers = {
            "Authorization": f"Bearer {settings.WHATSAPP_API_TOKEN}",
            "Content-Type": "application/json",
        }
        try:
            resp = httpx.post(url, json=payload, headers=headers, timeout=10.0)
            return resp.status_code < 400
        except Exception:
            return False

    return False


def extract_inbound_whatsapp_messages(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Normalize inbound webhook messages from Meta Cloud API or Dovesoft into:
    [{message_id, from_phone, msg_type, text_body, location, forwarded}]
    """
    out: List[Dict[str, Any]] = []

    # Meta Cloud API format
    entries = payload.get("entry") if isinstance(payload, dict) else None
    if isinstance(entries, list):
        for entry in entries:
            for change in entry.get("changes") or []:
                val = change.get("value") or {}
                for msg in val.get("messages") or []:
                    ctx = msg.get("context") or {}
                    loc = msg.get("location")
                    out.append(
                        {
                            "message_id": msg.get("id") or "",
                            "from_phone": msg.get("from") or "",
                            "msg_type": msg.get("type") or "",
                            "text_body": (msg.get("text") or {}).get("body") or "",
                            "location": loc,
                            "forwarded": bool(ctx.get("forwarded") or ctx.get("frequently_forwarded")),
                        }
                    )
        return out

    # Dovesoft / flat format
    if isinstance(payload, dict) and (payload.get("from") or payload.get("mobile") or payload.get("messages")):
        msgs = payload.get("messages")
        if isinstance(msgs, list):
            for msg in msgs:
                ctx = msg.get("context") or {}
                out.append(
                    {
                        "message_id": msg.get("id") or msg.get("message_id") or "",
                        "from_phone": msg.get("from") or payload.get("from") or "",
                        "msg_type": msg.get("type") or "",
                        "text_body": (msg.get("text") or {}).get("body") if isinstance(msg.get("text"), dict) else (msg.get("text") or msg.get("body") or ""),
                        "location": msg.get("location"),
                        "forwarded": bool(ctx.get("forwarded") or ctx.get("frequently_forwarded") or msg.get("forwarded")),
                    }
                )
        else:
            loc = payload.get("location")
            msg_type = payload.get("type") or ("location" if loc else "text")
            out.append(
                {
                    "message_id": payload.get("id") or payload.get("message_id") or "",
                    "from_phone": payload.get("from") or payload.get("mobile") or "",
                    "msg_type": msg_type,
                    "text_body": payload.get("text") if isinstance(payload.get("text"), str) else ((payload.get("text") or {}).get("body") or payload.get("body") or ""),
                    "location": loc,
                    "forwarded": bool(payload.get("forwarded") or payload.get("frequently_forwarded")),
                }
            )
    return out


def _is_duplicate_message(supabase: Any, message_id: str) -> bool:
    if not message_id:
        return False
    try:
        res = (
            supabase.table("whatsapp_processed_messages")
            .select("message_id")
            .eq("message_id", message_id)
            .limit(1)
            .execute()
        )
        return bool(res.data)
    except Exception:
        return False


def _mark_message_processed(supabase: Any, message_id: str, phone: str) -> None:
    if not message_id:
        return
    try:
        supabase.table("whatsapp_processed_messages").insert(
            {"message_id": message_id, "phone": normalize_phone(phone)}
        ).execute()
    except Exception:
        pass


def _lookup_active_employee_by_phone(supabase: Any, phone: str) -> Tuple[Optional[Dict[str, Any]], str]:
    norm = normalize_phone(phone)
    if len(norm) < 10:
        return None, "invalid"
    emp_res = (
        supabase.table("employees")
        .select("id, tenant_id, employee_code, first_name, last_name, phone, status")
        .eq("status", "active")
        .execute()
    )
    matches = [e for e in (emp_res.data or []) if normalize_phone(e.get("phone")) == norm]
    if not matches:
        return None, "not_found"
    if len(matches) > 1:
        return None, "duplicate"
    return matches[0], "ok"


def _resolve_shift_start_date(
    server_now: datetime,
    punch_type: str,
    effective_rule: Dict[str, Any],
) -> date:
    """
    For overnight shifts, an OUT punch in the morning counts on the shift's start date (yesterday IST).
    """
    now_ist = server_now.astimezone(IST)
    today_ist = now_ist.date()
    if punch_type != "OUT":
        return today_ist

    is_overnight = bool(effective_rule.get("overnight"))
    in_raw = effective_rule.get("in_time")
    out_raw = effective_rule.get("out_time")
    if not is_overnight and in_raw and out_raw:
        try:
            ih, im = [int(x) for x in str(in_raw).split(":")[:2]]
            oh, om = [int(x) for x in str(out_raw).split(":")[:2]]
            if (oh, om) <= (ih, im):
                is_overnight = True
        except Exception:
            pass

    if is_overnight and now_ist.hour < 12:
        return today_ist - timedelta(days=1)
    return today_ist


def handle_whatsapp_punch_if_applicable(
    supabase: Any,
    payload: Dict[str, Any],
    reply_fn: Any = send_whatsapp_reply,
) -> Optional[Dict[str, Any]]:
    """
    Inspect inbound WhatsApp payload.
    - Handles ONLY `IN` / `OUT` text intents and `location` messages for punch sessions.
    - Returns None for all other messages so existing WhatsAppService flows continue untouched.
    """
    messages = extract_inbound_whatsapp_messages(payload)
    if not messages:
        return None

    handled_results: List[Dict[str, Any]] = []
    any_non_punch = False

    for msg in messages:
        msg_id = str(msg.get("message_id") or "").strip()
        from_phone = str(msg.get("from_phone") or "").strip()
        msg_type = str(msg.get("msg_type") or "").strip().lower()
        text_clean = str(msg.get("text_body") or "").strip().upper()

        is_in_out_text = msg_type == "text" and text_clean in ("IN", "OUT")
        is_location = msg_type == "location" and isinstance(msg.get("location"), dict)

        if not is_in_out_text and not is_location:
            any_non_punch = True
            continue

        if _is_duplicate_message(supabase, msg_id):
            handled_results.append({"message_id": msg_id, "status": "duplicate_ignored"})
            continue

        emp, lookup_status = _lookup_active_employee_by_phone(supabase, from_phone)
        if lookup_status != "ok" or not emp:
            if is_in_out_text:
                _mark_message_processed(supabase, msg_id, from_phone)
                reply_fn(
                    from_phone,
                    "Sorry, we could not match a single active employee for this WhatsApp number. Please contact HR.",
                )
                handled_results.append({"message_id": msg_id, "status": f"refused_{lookup_status}"})
            else:
                any_non_punch = True
            continue

        t_id = emp["tenant_id"]
        emp_id = emp["id"]
        now_utc = datetime.now(timezone.utc)

        if is_in_out_text:
            _mark_message_processed(supabase, msg_id, from_phone)
            # Replace any existing uncompleted session for this employee
            supabase.table("whatsapp_punch_sessions").update(
                {"completed_at": now_utc.isoformat()}
            ).eq("tenant_id", t_id).eq("employee_id", emp_id).is_("completed_at", "null").execute()

            expires_at = (now_utc + timedelta(minutes=5)).isoformat()
            supabase.table("whatsapp_punch_sessions").insert(
                {
                    "tenant_id": t_id,
                    "employee_id": emp_id,
                    "phone": normalize_phone(from_phone),
                    "punch_type": text_clean,
                    "expires_at": expires_at,
                }
            ).execute()
            reply_fn(
                from_phone,
                f"Punch {text_clean} started. Please tap 'Send your current location' within 5 minutes.",
            )
            handled_results.append({"message_id": msg_id, "status": f"session_started_{text_clean}"})
            continue

        # Location message for active employee
        sess_res = (
            supabase.table("whatsapp_punch_sessions")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("employee_id", emp_id)
            .is_("completed_at", "null")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if not sess_res.data:
            _mark_message_processed(supabase, msg_id, from_phone)
            reply_fn(from_phone, "No active punch session. Please send IN or OUT first, then share your current location.")
            handled_results.append({"message_id": msg_id, "status": "no_session"})
            continue

        sess = sess_res.data[0]
        exp_raw = str(sess.get("expires_at") or "").replace("Z", "+00:00")
        if datetime.fromisoformat(exp_raw) < now_utc:
            supabase.table("whatsapp_punch_sessions").update(
                {"completed_at": now_utc.isoformat()}
            ).eq("id", sess["id"]).execute()
            _mark_message_processed(supabase, msg_id, from_phone)
            reply_fn(from_phone, "Location window expired (5 minutes). Please send IN or OUT again.")
            handled_results.append({"message_id": msg_id, "status": "session_expired"})
            continue

        # Mark session completed & message processed
        supabase.table("whatsapp_punch_sessions").update(
            {"completed_at": now_utc.isoformat()}
        ).eq("id", sess["id"]).execute()
        _mark_message_processed(supabase, msg_id, from_phone)

        p_type = sess["punch_type"]
        loc = msg["location"] or {}
        lat = loc.get("latitude")
        lng = loc.get("longitude")
        is_forwarded = bool(msg.get("forwarded"))
        is_picked_place = bool((loc.get("name") or "").strip() or (loc.get("address") or "").strip())

        asg_res = (
            supabase.table("employee_assignments")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("employee_id", emp_id)
            .eq("status", "active")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if not asg_res.data or not asg_res.data[0].get("attendance_site_id"):
            reply_fn(from_phone, "No active attendance site assigned to your profile. Please contact HR.")
            handled_results.append({"message_id": msg_id, "status": "no_site"})
            continue
        asg = asg_res.data[0]
        site_id = asg["attendance_site_id"]
        site_res = (
            supabase.table("attendance_sites")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("id", site_id)
            .execute()
        )
        site = site_res.data[0] if site_res.data else None
        if not site:
            reply_fn(from_phone, "Assigned attendance site not found. Please contact HR.")
            handled_results.append({"message_id": msg_id, "status": "site_missing"})
            continue

        try:
            sr_rows = supabase.table("shift_rules").select("*").eq("tenant_id", t_id).execute().data or []
        except Exception:
            sr_rows = []
        shift_date = _resolve_shift_start_date(now_utc, p_type, {})
        resolved = resolve_shift_rule(
            sr_rows,
            tenant_id=t_id,
            client_id=asg.get("client_id"),
            attendance_site_id=site_id,
            position_id=asg.get("position_id"),
            employee_id=emp_id,
            target_date=shift_date,
        )
        eff_rule = resolved["effective"]
        shift_date = _resolve_shift_start_date(now_utc, p_type, eff_rule)

        if is_forwarded:
            geo_verified, ver_status, ver_reason = (
                False,
                "not_verified",
                "Forwarded location is not accepted",
            )
        elif is_picked_place:
            geo_verified, ver_status, ver_reason = (
                False,
                "not_verified",
                "Picked place is not accepted; tap 'Send your current location'",
            )
        else:
            geo_verified, ver_status, ver_reason = evaluate_punch_geofence(
                site=site,
                lat=lat,
                lng=lng,
                accuracy_m=10.0 if (lat is not None and lng is not None) else None,
                max_gps_accuracy_m=float(eff_rule.get("max_gps_accuracy_m") or 150),
            )

        supabase.table("punches").insert(
            {
                "tenant_id": t_id,
                "employee_id": emp_id,
                "attendance_site_id": site_id,
                "punch_type": p_type,
                "punched_at": now_utc.isoformat(),
                "lat": lat,
                "lng": lng,
                "accuracy_m": None,
                "altitude_m": None,
                "source": "whatsapp",
                "geo_verified": geo_verified,
                "verification_reason": ver_reason,
                "location_consent": True,
            }
        ).execute()

        # Recompute shift_date attendance_days (never overwrite manual marks)
        day_start_utc = datetime.combine(shift_date, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)
        day_end_utc = day_start_utc + timedelta(hours=36 if eff_rule.get("overnight") else 24)
        day_punches = (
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
        existing_day_res = (
            supabase.table("attendance_days")
            .select("*")
            .eq("tenant_id", t_id)
            .eq("employee_id", emp_id)
            .eq("attendance_date", shift_date.isoformat())
            .execute()
        )
        existing_day = existing_day_res.data[0] if existing_day_res.data else None
        computed = recompute_employee_day_status(
            punches=day_punches,
            site=site,
            effective_rule=eff_rule,
            target_date=shift_date,
            is_holiday=False,
            existing_day=existing_day,
            is_end_of_day=False,
        )
        if computed is not None:
            supabase.table("attendance_days").upsert(
                {
                    "tenant_id": t_id,
                    "employee_id": emp_id,
                    "assignment_id": asg["id"],
                    "client_id": asg["client_id"],
                    "attendance_site_id": site_id,
                    "attendance_date": shift_date.isoformat(),
                    "status": computed["status"],
                    "in_time": computed["in_time"],
                    "out_time": computed["out_time"],
                    "is_late": computed["is_late"],
                    "flags": computed["flags"],
                    "verification_status": computed["verification_status"],
                    "verification_reason": computed["verification_reason"],
                    "is_manual": False,
                    "updated_at": now_utc.isoformat(),
                },
                on_conflict="tenant_id,employee_id,attendance_date",
            ).execute()

            recent = (
                supabase.table("attendance_days")
                .select("*")
                .eq("tenant_id", t_id)
                .eq("employee_id", emp_id)
                .eq("attendance_site_id", site_id)
                .execute()
                .data
                or []
            )
            changed = apply_consecutive_streak_flags(
                recent,
                abs_threshold=int(eff_rule.get("consecutive_absence_flag_threshold") or 3),
                nv_threshold=int(eff_rule.get("consecutive_nv_flag_threshold") or 3),
            )
            for ch in changed:
                supabase.table("attendance_days").update({"flags": ch["flags"]}).eq("id", ch["id"]).execute()

        time_ist = now_utc.astimezone(IST).strftime("%H:%M IST")
        if geo_verified:
            reply_fn(from_phone, f"Location verified ({ver_reason}). Punch {p_type} recorded at {time_ist}.")
        else:
            reply_fn(
                from_phone,
                f"Not verified (NV): {ver_reason}. Punch {p_type} recorded at {time_ist} for supervisor approval.",
            )
        handled_results.append({"message_id": msg_id, "status": ver_status, "punch_type": p_type})

    if handled_results and not any_non_punch:
        return {"status": "ok", "punch_results": handled_results}
    return None
