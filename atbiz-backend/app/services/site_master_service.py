from datetime import datetime, timezone
from difflib import SequenceMatcher
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.dependencies.auth import AuthUser


def normalize_text(val: Optional[str]) -> str:
    """Normalize name/address string for deduplication and similarity checks."""
    cleaned = re.sub(r"[^a-z0-9\s]+", " ", str(val or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def similarity_ratio(a: Optional[str], b: Optional[str]) -> float:
    na = normalize_text(a)
    nb = normalize_text(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return round(SequenceMatcher(None, na, nb).ratio(), 3)


def find_similar_sites(
    existing_sites: List[Dict[str, Any]],
    name: str,
    address: str,
    threshold: float = 0.72,
) -> List[Dict[str, Any]]:
    """Return existing sites under the same client with similar name or address."""
    warnings: List[Dict[str, Any]] = []
    for s in existing_sites:
        name_sim = similarity_ratio(name, s.get("name"))
        addr_sim = similarity_ratio(address, s.get("address"))
        best = max(name_sim, addr_sim)
        if best >= threshold:
            warnings.append(
                {
                    "site_id": s.get("id"),
                    "code": s.get("code"),
                    "name": s.get("name"),
                    "address": s.get("address"),
                    "status": s.get("status"),
                    "similarity": best,
                }
            )
    warnings.sort(key=lambda x: -x["similarity"])
    return warnings[:5]


def generate_site_code(
    client_code: Optional[str],
    site_name: str,
    existing_codes: Set[str],
) -> str:
    """Generate a unique per-client site code (e.g. RIL-ALTF-01)."""
    c_prefix = re.sub(r"[^A-Z0-9]+", "", (client_code or "SITE").upper())[:6] or "SITE"
    n_slug = re.sub(r"[^A-Z0-9]+", "", normalize_text(site_name).upper())[:6] or "LOC"
    idx = 1
    while True:
        candidate = f"{c_prefix}-{n_slug}-{idx:02d}"
        if candidate not in existing_codes:
            existing_codes.add(candidate)
            return candidate
        idx += 1


def can_access_attendance_site(user: AuthUser, site_row: Dict[str, Any]) -> bool:
    """
    Enforce attendance_site-level access:
    - Admins (developer, tenant_super_admin, tenant_admin) see all tenant sites.
    - Client managers (assigned_client_ids) see sites for their assigned clients.
    - Site supervisors see sites where supervisor_id == user.id or site_id in assigned_site_ids.
    """
    if user.is_admin:
        return True
    if site_row.get("supervisor_id") and str(site_row.get("supervisor_id")) == str(user.id):
        return True
    c_id = site_row.get("client_id")
    if c_id and c_id in user.assigned_client_ids:
        return True
    s_id = site_row.get("id")
    st_id = site_row.get("state_site_id")
    if s_id and s_id in user.assigned_site_ids:
        return True
    if st_id and st_id in user.assigned_site_ids:
        return True
    return False


def _match_address_to_sites(
    raw_address: str,
    candidate_sites: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], float]:
    best_site: Optional[Dict[str, Any]] = None
    best_score = 0.0
    for s in candidate_sites:
        score = similarity_ratio(raw_address, s.get("address"))
        if score > best_score:
            best_score = score
            best_site = s
    return best_site, best_score


def run_site_backfill(
    supabase: Any,
    tenant_id: str,
    dry_run: bool = True,
    actor_user_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Backfill historical offer _site_address and employee_assignments.site_address
    into attendance_sites.
    - dry_run=True: returns full preview without modifying the database.
    - dry_run=False: creates DRAFT sites for clear new addresses, links exact matches,
      and queues ambiguous matches (0.65 <= score < 0.95) in site_backfill_review_queue.
    """
    clients_res = (
        supabase.table("clients")
        .select("id, code, name")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    clients_map = {c["id"]: c for c in (clients_res.data or [])}

    states_res = (
        supabase.table("client_sites")
        .select("id, client_id, site_name, state")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    states_map = {s["id"]: s for s in (states_res.data or [])}

    sites_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    existing_sites: List[Dict[str, Any]] = list(sites_res.data or [])
    codes_by_client: Dict[str, Set[str]] = {}
    for s in existing_sites:
        codes_by_client.setdefault(s["client_id"], set()).add(s["code"])

    offers_res = (
        supabase.table("offers")
        .select("id, client_id, site_id, attendance_site_id, salary_breakup")
        .eq("tenant_id", tenant_id)
        .execute()
    )
    assign_res = (
        supabase.table("employee_assignments")
        .select("id, employee_id, client_id, site_id, attendance_site_id, site_address")
        .eq("tenant_id", tenant_id)
        .execute()
    )

    matched_items: List[Dict[str, Any]] = []
    new_drafts: List[Dict[str, Any]] = []
    review_items: List[Dict[str, Any]] = []

    # Cache of newly planned/created draft sites keyed by (client_id, state_site_id, norm_addr)
    planned_drafts: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    def process_source(
        source_type: str,
        source_id: str,
        client_id: Optional[str],
        state_site_id: Optional[str],
        raw_addr: Optional[str],
    ) -> None:
        cleaned = (raw_addr or "").strip()
        if not cleaned or not client_id or not state_site_id:
            return
        norm = normalize_text(cleaned)
        if not norm:
            return

        pool = [
            s
            for s in existing_sites
            if s.get("client_id") == client_id and s.get("state_site_id") == state_site_id
        ]
        best_site, score = _match_address_to_sites(cleaned, pool)

        if best_site and score >= 0.95:
            matched_items.append(
                {
                    "source_type": source_type,
                    "source_id": source_id,
                    "raw_address": cleaned,
                    "matched_site_id": best_site["id"],
                    "matched_site_name": best_site["name"],
                    "similarity": score,
                }
            )
            if not dry_run:
                table = "offers" if source_type == "offer" else "employee_assignments"
                upd: Dict[str, Any] = {"attendance_site_id": best_site["id"]}
                if source_type == "offer":
                    upd["address_snapshot"] = cleaned
                supabase.table(table).update(upd).eq("tenant_id", tenant_id).eq("id", source_id).execute()
            return

        if best_site and score >= 0.65:
            review_items.append(
                {
                    "source_type": source_type,
                    "source_id": source_id,
                    "client_id": client_id,
                    "state_site_id": state_site_id,
                    "raw_address": cleaned,
                    "suggested_attendance_site_id": best_site["id"],
                    "suggested_site_name": best_site["name"],
                    "similarity": score,
                }
            )
            if not dry_run:
                supabase.table("site_backfill_review_queue").upsert(
                    {
                        "tenant_id": tenant_id,
                        "source_type": source_type,
                        "source_id": source_id,
                        "client_id": client_id,
                        "state_site_id": state_site_id,
                        "raw_address": cleaned,
                        "suggested_attendance_site_id": best_site["id"],
                        "similarity_score": score,
                        "status": "pending",
                    },
                    on_conflict="tenant_id,source_type,source_id",
                ).execute()
            return

        # Distinct new address -> create or reuse planned DRAFT site
        draft_key = (client_id, state_site_id, norm)
        draft_site = planned_drafts.get(draft_key)
        if not draft_site:
            cl = clients_map.get(client_id, {})
            st = states_map.get(state_site_id, {})
            client_codes = codes_by_client.setdefault(client_id, set())
            site_name = cleaned[:100].strip()
            code = generate_site_code(cl.get("code"), site_name, client_codes)
            draft_site = {
                "id": None,
                "tenant_id": tenant_id,
                "client_id": client_id,
                "state_site_id": state_site_id,
                "state": st.get("state") or st.get("site_name") or "Unknown",
                "code": code,
                "name": site_name,
                "address": cleaned,
                "status": "DRAFT",
                "geofence_mode": "FLAG",
                "radius_m": 100,
                "created_by": actor_user_id,
            }
            if not dry_run:
                ins = (
                    supabase.table("attendance_sites")
                    .insert({k: v for k, v in draft_site.items() if k != "id"})
                    .execute()
                )
                if ins.data:
                    draft_site = ins.data[0]
                    existing_sites.append(draft_site)
            planned_drafts[draft_key] = draft_site
            new_drafts.append(
                {
                    "client_id": client_id,
                    "client_name": cl.get("name") or "",
                    "state": draft_site["state"],
                    "code": draft_site["code"],
                    "name": draft_site["name"],
                    "address": cleaned,
                    "site_id": draft_site.get("id"),
                }
            )

        if not dry_run and draft_site.get("id"):
            table = "offers" if source_type == "offer" else "employee_assignments"
            upd = {"attendance_site_id": draft_site["id"]}
            if source_type == "offer":
                upd["address_snapshot"] = cleaned
            supabase.table(table).update(upd).eq("tenant_id", tenant_id).eq("id", source_id).execute()

    for off in offers_res.data or []:
        if off.get("attendance_site_id"):
            continue
        sb = off.get("salary_breakup") if isinstance(off.get("salary_breakup"), dict) else {}
        process_source("offer", off["id"], off.get("client_id"), off.get("site_id"), sb.get("_site_address"))

    for asg in assign_res.data or []:
        if asg.get("attendance_site_id"):
            continue
        process_source("assignment", asg["id"], asg.get("client_id"), asg.get("site_id"), asg.get("site_address"))

    return {
        "dry_run": dry_run,
        "summary": {
            "matched_count": len(matched_items),
            "new_draft_sites_count": len(new_drafts),
            "review_queue_count": len(review_items),
        },
        "matched": matched_items[:100],
        "new_drafts": new_drafts[:100],
        "review_queue": review_items[:100],
    }


def find_or_create_attendance_site_for_address(
    supabase: Any,
    tenant_id: str,
    client_id: str,
    state_site_id: str,
    site_address: Optional[str],
    actor_user_id: Optional[str] = None,
) -> Optional[str]:
    """
    Find an existing attendance_site under (tenant_id, client_id, state_site_id) whose
    normalized address matches (ignoring case, spaces, punctuation). Otherwise create one
    automatically as DRAFT (lat/lng/alt optional).
    """
    cleaned = (site_address or "").strip()
    norm = normalize_text(cleaned)
    if not cleaned or not norm or not tenant_id or not client_id or not state_site_id:
        return None
    try:
        existing_res = (
            supabase.table("attendance_sites")
            .select("id, code, name, address")
            .eq("tenant_id", tenant_id)
            .eq("client_id", client_id)
            .eq("state_site_id", state_site_id)
            .execute()
        )
        existing_sites = existing_res.data or []
        for s in existing_sites:
            if normalize_text(s.get("address")) == norm:
                return s["id"]

        cl_res = (
            supabase.table("clients")
            .select("code")
            .eq("tenant_id", tenant_id)
            .eq("id", client_id)
            .execute()
        )
        st_res = (
            supabase.table("client_sites")
            .select("state, site_name")
            .eq("tenant_id", tenant_id)
            .eq("id", state_site_id)
            .execute()
        )
        cl_code = cl_res.data[0].get("code") if cl_res.data else "SITE"
        st_name = (
            (st_res.data[0].get("state") or st_res.data[0].get("site_name"))
            if st_res.data
            else "Unknown"
        )
        all_client_sites = (
            supabase.table("attendance_sites")
            .select("code")
            .eq("tenant_id", tenant_id)
            .eq("client_id", client_id)
            .execute()
        )
        existing_codes = {r["code"] for r in (all_client_sites.data or []) if r.get("code")}
        site_name = cleaned[:100].strip()
        code = generate_site_code(cl_code, site_name, existing_codes)

        ins = (
            supabase.table("attendance_sites")
            .insert(
                {
                    "tenant_id": tenant_id,
                    "client_id": client_id,
                    "state_site_id": state_site_id,
                    "state": st_name,
                    "code": code,
                    "name": site_name,
                    "address": cleaned,
                    "status": "DRAFT",
                    "geofence_mode": "FLAG",
                    "radius_m": 100,
                    "created_by": actor_user_id,
                }
            )
            .execute()
        )
        if ins.data:
            return ins.data[0].get("id")
    except Exception:
        return None
    return None


def merge_attendance_sites(
    supabase: Any,
    tenant_id: str,
    source_site_id: str,
    target_site_id: str,
    merged_by: Optional[str] = None,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Merge a duplicate attendance site into a target site:
    - Moves offers, employee_assignments, and attendance_records to target_site_id.
    - Archives source site name (no data deletion) and writes site_merge_audit.
    """
    if source_site_id == target_site_id:
        raise ValueError("Source and target site must be different.")

    src_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", tenant_id)
        .eq("id", source_site_id)
        .execute()
    )
    tgt_res = (
        supabase.table("attendance_sites")
        .select("*")
        .eq("tenant_id", tenant_id)
        .eq("id", target_site_id)
        .execute()
    )
    if not src_res.data or not tgt_res.data:
        raise LookupError("Source or target attendance site not found.")

    src = src_res.data[0]
    tgt = tgt_res.data[0]

    off_upd = (
        supabase.table("offers")
        .update({"attendance_site_id": target_site_id, "address_snapshot": tgt.get("address")})
        .eq("tenant_id", tenant_id)
        .eq("attendance_site_id", source_site_id)
        .execute()
    )
    moved_offers = len(off_upd.data or [])

    asg_upd = (
        supabase.table("employee_assignments")
        .update({"attendance_site_id": target_site_id, "site_address": tgt.get("address")})
        .eq("tenant_id", tenant_id)
        .eq("attendance_site_id", source_site_id)
        .execute()
    )
    moved_assignments = len(asg_upd.data or [])

    moved_attendance = 0
    try:
        att_upd = (
            supabase.table("attendance_records")
            .update({"floor_id": target_site_id})
            .eq("tenant_id", tenant_id)
            .eq("floor_id", source_site_id)
            .execute()
        )
        moved_attendance = len(att_upd.data or [])
    except Exception:
        moved_attendance = 0

    src_name = src.get("name") or ""
    if not src_name.startswith("[Merged]"):
        supabase.table("attendance_sites").update(
            {
                "name": f"[Merged] {src_name}"[:150],
                "status": "DRAFT",
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("tenant_id", tenant_id).eq("id", source_site_id).execute()

    audit_row = {
        "tenant_id": tenant_id,
        "source_site_id": source_site_id,
        "target_site_id": target_site_id,
        "source_name": src_name,
        "source_address": src.get("address"),
        "target_name": tgt.get("name"),
        "moved_offers": moved_offers,
        "moved_assignments": moved_assignments,
        "moved_attendance": moved_attendance,
        "reason": (reason or "Manual duplicate site merge").strip(),
        "merged_by": merged_by,
    }
    try:
        supabase.table("site_merge_audit").insert(audit_row).execute()
    except Exception:
        pass

    return {
        "merged": True,
        "source_site_id": source_site_id,
        "target_site_id": target_site_id,
        "moved_offers": moved_offers,
        "moved_assignments": moved_assignments,
        "moved_attendance": moved_attendance,
    }
