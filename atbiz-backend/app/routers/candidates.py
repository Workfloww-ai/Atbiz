import re
from fastapi import APIRouter, HTTPException, Query, Body, Depends
from pydantic import BaseModel
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from app.database import get_supabase
from app.config import settings
from app.dependencies.auth import AuthUser, get_current_user, resolve_tenant_id

router = APIRouter(prefix="/api/candidates", tags=["Candidates"])

LOCAL_FALLBACK_USER_ID = "00000000-0000-0000-0000-000000000001"

# Stage to Display Status mapping
STAGE_TO_DISPLAY = {
    "applied": "New",
    "screened": "Ready for AI Call",
    "interview_scheduled": "AI Call Initiated",
    "interviewed": "AI Call Completed",
    "offered": "Offer Sent",
    "onboarding": "Accepted",
    "joined": "Accepted",
    "rejected": "Rejected",
}

DISPLAY_TO_STAGE = {
    "New": ("applied", "active"),
    "Ready for AI Call": ("screened", "active"),
    "AI Call Initiated": ("interview_scheduled", "active"),
    "AI Call Completed": ("interviewed", "active"),
    "Offer Sent": ("offered", "active"),
    "Accepted": ("onboarding", "active"),
    "Rejected": ("rejected", "rejected"),
}


def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str]) -> str:
    """Resolve the active tenant ID respecting developer cross-tenant overrides."""
    return resolve_tenant_id(user, tenant_id)


def _require_candidate_access(supabase, t_id: str, candidate_id: str, user: AuthUser) -> None:
    """Ensure non-admin users have client or site access to at least one application of the candidate."""
    if user.is_admin:
        return
    apps_res = supabase.table("applications")\
        .select("id, client_id, site_id")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", candidate_id)\
        .execute()
    apps_data = apps_res.data or []
    if not apps_data or not any(user.can_access_site(a.get("site_id"), a.get("client_id")) for a in apps_data):
        raise HTTPException(status_code=403, detail="Access denied for this candidate's client/site")


def _filter_authorized_applications(
    apps_data: List[Dict[str, Any]],
    user: AuthUser,
) -> List[Dict[str, Any]]:
    """Return only applications the caller is authorized to access, raising 403 if none."""
    if user.is_admin:
        return apps_data
    authorized = [
        a for a in apps_data
        if user.can_access_site(a.get("site_id"), a.get("client_id"))
    ]
    if not authorized:
        raise HTTPException(status_code=403, detail="Access denied for this candidate's client/site")
    return authorized


def _format_stage_display(stage: Optional[str]) -> Optional[str]:
    if not stage:
        return None
    return STAGE_TO_DISPLAY.get(stage, stage)


_SUPABASE_BATCH_SIZE = 1000
_IN_FILTER_CHUNK_SIZE = 200


def _fetch_all_rows(build_query, batch_size: int = _SUPABASE_BATCH_SIZE) -> List[Dict[str, Any]]:
    """Fetch all rows across Supabase/PostgREST row-cap pages using deterministic range pagination."""
    all_rows: List[Dict[str, Any]] = []
    offset = 0
    while True:
        res = build_query().range(offset, offset + batch_size - 1).execute()
        batch = res.data or []
        all_rows.extend(batch)
        if len(batch) < batch_size:
            break
        offset += batch_size
    return all_rows


def _apply_user_scope_to_app_query(app_query, user: AuthUser):
    """Push non-admin client/site assignment filters to the database query."""
    if user.is_admin:
        return app_query
    if user.assigned_client_ids and user.assigned_site_ids:
        c_list = ",".join(user.assigned_client_ids)
        s_list = ",".join(user.assigned_site_ids)
        return app_query.or_(f"client_id.in.({c_list}),site_id.in.({s_list})")
    if user.assigned_client_ids:
        return app_query.in_("client_id", user.assigned_client_ids)
    if user.assigned_site_ids:
        return app_query.in_("site_id", user.assigned_site_ids)
    return app_query


def _fetch_latest_screening_cycles(supabase, t_id: str, app_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch the latest non-deleted, non-cancelled screening cycle per application ID."""
    cycles_map: Dict[str, Dict[str, Any]] = {}
    if not app_ids:
        return cycles_map
    try:
        for i in range(0, len(app_ids), _IN_FILTER_CHUNK_SIZE):
            chunk = app_ids[i : i + _IN_FILTER_CHUNK_SIZE]
            rows = _fetch_all_rows(
                lambda c=chunk: supabase.table("screening_cycles")
                    .select("id, application_id, status, cycle_number, created_at")
                    .eq("tenant_id", t_id)
                    .in_("application_id", c)
                    .is_("deleted_at", "null")
                    .order("created_at", desc=True)
            )
            non_cancelled = [cy for cy in rows if (cy.get("status") or "").upper() != "CANCELLED"]
            non_cancelled.sort(
                key=lambda cy: (int(cy.get("cycle_number") or 0), str(cy.get("created_at") or "")),
                reverse=True,
            )
            for cy in non_cancelled:
                aid = cy.get("application_id")
                if aid and aid not in cycles_map:
                    cycles_map[aid] = cy
    except Exception:
        pass
    return cycles_map


def _fetch_latest_screening_recommendations(supabase, t_id: str, app_ids: List[str]) -> Dict[str, Optional[str]]:
    """Fetch the latest AI screening recommendation per application ID."""
    recs_map: Dict[str, Optional[str]] = {}
    if not app_ids:
        return recs_map
    try:
        for i in range(0, len(app_ids), _IN_FILTER_CHUNK_SIZE):
            chunk = app_ids[i : i + _IN_FILTER_CHUNK_SIZE]
            rows = _fetch_all_rows(
                lambda c=chunk: supabase.table("screening_results")
                    .select("application_id, recommendation, created_at")
                    .eq("tenant_id", t_id)
                    .in_("application_id", c)
                    .order("created_at", desc=True)
            )
            for row in rows:
                aid = row.get("application_id")
                if aid and aid not in recs_map:
                    recs_map[aid] = row.get("recommendation")
    except Exception:
        pass
    return recs_map


def _compute_display_status_and_badge(
    stage: str,
    cycle_status: Optional[str],
    default_badge: str = "AI Call",
) -> tuple[str, str]:
    """Compute dashboard display status and AI call badge from application stage and screening cycle."""
    if stage in ("applied", "screened", "interview_scheduled", "interviewed"):
        if cycle_status in ("QUEUED", "IN_PROGRESS", "RECONCILIATION_PENDING"):
            return "AI Call Initiated", "In Progress"
        if cycle_status == "COMPLETED":
            return "AI Call Completed", "Completed"
        if cycle_status == "FAILED":
            return "AI Calling Failed", "Failed (Retry)"
        return STAGE_TO_DISPLAY.get(stage, "New"), default_badge

    badge = "Completed" if cycle_status == "COMPLETED" else default_badge
    return STAGE_TO_DISPLAY.get(stage, "New"), badge


def _application_matches_status(
    app: Dict[str, Any],
    cycle: Optional[Dict[str, Any]],
    requested_status: str,
) -> bool:
    """Return True if an application (with optional latest screening cycle) matches the requested status filter."""
    req = requested_status.strip().lower()
    if not req or req == "all":
        return True
    stage = app.get("stage") or "applied"
    cycle_status = cycle.get("status") if cycle else None
    display_status, _ = _compute_display_status_and_badge(stage, cycle_status)
    stage_display = STAGE_TO_DISPLAY.get(stage, "")
    return (
        display_status.lower() == req
        or stage_display.lower() == req
        or stage.lower() == req
        or (app.get("status") or "").lower() == req
    )


def _enrich_status_history(supabase, history_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Batch-resolve changer profile names/emails for application_status_history rows."""
    if not history_rows:
        return []

    changer_ids = list({r["changed_by"] for r in history_rows if r.get("changed_by")})
    profiles_map: Dict[str, Dict[str, Any]] = {}
    if changer_ids:
        prof_res = supabase.table("profiles")\
            .select("id, full_name, email")\
            .in_("id", changer_ids)\
            .execute()
        profiles_map = {p["id"]: p for p in (prof_res.data or [])}

    enriched: List[Dict[str, Any]] = []
    for r in history_rows:
        changer_id = r.get("changed_by")
        prof = profiles_map.get(changer_id) if changer_id else None
        enriched.append({
            "id": r.get("id"),
            "application_id": r.get("application_id"),
            "from_stage": r.get("from_stage"),
            "to_stage": r.get("to_stage"),
            "from_status": _format_stage_display(r.get("from_stage")),
            "to_status": _format_stage_display(r.get("to_stage")),
            "changed_by": changer_id,
            "changed_by_name": prof.get("full_name") if prof else "System",
            "changed_by_email": prof.get("email") if prof else None,
            "remarks": r.get("remarks"),
            "changed_at": r.get("created_at"),
        })
    return enriched


@router.get("/meta/tree")
def get_clients_and_sites_tree(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Returns the Clients -> Sites -> Roles/Positions hierarchy with real-time candidate counts
    for the Resume Desk sidebar.
    """
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    # 1. Fetch clients
    clients = supabase.table("clients").select("id, code, name").eq("tenant_id", t_id).execute().data or []

    # 2. Fetch sites
    sites = supabase.table("client_sites").select("id, client_id, state, site_name, site_code").eq("tenant_id", t_id).execute().data or []

    # 3. Compute candidate/client/site/role counts via SQL GROUP BY / COUNT(*) RPC
    site_counts: Dict[str, int] = {}
    client_counts: Dict[str, int] = {}
    site_roles: Dict[str, Dict[str, int]] = {}  # { site_id: { role_name: count } }
    total_count = 0
    used_tree_rpc = False

    if not user.is_admin:
        sites = [s for s in sites if user.can_access_site(s.get("id"), s.get("client_id"))]
        accessible_client_ids = {s["client_id"] for s in sites if s.get("client_id")} | set(user.assigned_client_ids)
        clients = [c for c in clients if c["id"] in accessible_client_ids]

    try:
        rpc_res = supabase.rpc("get_candidate_tree_counts", {
            "p_tenant_id": t_id,
            "p_is_admin": user.is_admin,
            "p_assigned_client_ids": user.assigned_client_ids or None,
            "p_assigned_site_ids": user.assigned_site_ids or None,
        }).execute()
        if isinstance(rpc_res.data, dict):
            rpc_total_count = int(rpc_res.data.get("total_count") or 0)
            rpc_client_counts = {k: int(v) for k, v in (rpc_res.data.get("client_counts") or {}).items()}
            rpc_site_counts = {k: int(v) for k, v in (rpc_res.data.get("site_counts") or {}).items()}
            rpc_site_roles = {
                s_id: {r_name: int(r_cnt) for r_name, r_cnt in (roles_obj or {}).items()}
                for s_id, roles_obj in (rpc_res.data.get("site_roles") or {}).items()
            }
            total_count = rpc_total_count
            client_counts = rpc_client_counts
            site_counts = rpc_site_counts
            site_roles = rpc_site_roles
            used_tree_rpc = True
    except Exception:
        used_tree_rpc = False

    if not used_tree_rpc:
        apps = supabase.table("applications").select("client_id, site_id, candidate_id, role_name").eq("tenant_id", t_id).execute().data or []
        cands = supabase.table("candidates").select("id, drive_folder_path, extracted_attributes").eq("tenant_id", t_id).execute().data or []
        cands_map = {c["id"]: c for c in cands}

        if not user.is_admin:
            apps = [a for a in apps if user.can_access_site(a.get("site_id"), a.get("client_id"))]

        for a in apps:
            c_id = a.get("client_id")
            s_id = a.get("site_id")
            cand_id = a.get("candidate_id")
            cand = cands_map.get(cand_id)
            if not cand:
                continue
            if c_id:
                client_counts[c_id] = client_counts.get(c_id, 0) + 1
            if s_id:
                site_counts[s_id] = site_counts.get(s_id, 0) + 1
                role = (a.get("role_name") or "").strip()
                if not role:
                    attrs = cand.get("extracted_attributes") or {}
                    locs = attrs.get("locations_present") or []
                    matched_loc = next((l for l in locs if l.get("site_id") == s_id), None)
                    if matched_loc and matched_loc.get("role_name"):
                        role = matched_loc["role_name"]
                    else:
                        parts = [p.strip() for p in (cand.get("drive_folder_path") or "").strip("/").split("/") if p.strip()]
                        role = parts[2] if len(parts) >= 3 else "General"
                site_roles.setdefault(s_id, {})
                site_roles[s_id][role] = site_roles[s_id].get(role, 0) + 1

        total_count = (
            len(cands)
            if user.is_admin
            else len({a["candidate_id"] for a in apps if a.get("candidate_id") in cands_map})
        )

    # 4. Fetch active drive_tree from tenant settings
    drive_tree = None
    try:
        t_res = supabase.table("tenants").select("settings").eq("id", t_id).execute()
        if t_res.data:
            drive_tree = (t_res.data[0].get("settings") or {}).get("drive_tree")
    except Exception:
        pass

    def _normalize(s: str) -> str:
        import re
        return re.sub(r'[^a-zA-Z0-9]', '', s or '').lower()

    tree = []
    for c in clients:
        c_id = c["id"]
        c_count = client_counts.get(c_id, 0)
        c_sites = [s for s in sites if s["client_id"] == c_id]

        matched_drive_client_sites = None
        if drive_tree:
            c_name_norm = _normalize(c.get("name"))
            c_code_norm = _normalize(c.get("code"))
            for drive_c_name, drive_c_sites in drive_tree.items():
                dc_norm = _normalize(drive_c_name)
                if dc_norm in c_name_norm or c_name_norm in dc_norm or dc_norm == c_code_norm:
                    matched_drive_client_sites = drive_c_sites
                    break

        # If drive_tree is active and this client folder was deleted/not in Drive, and has 0 candidates, omit it
        if drive_tree is not None and matched_drive_client_sites is None and c_count == 0:
            continue

        site_items = []
        for s in c_sites:
            s_id = s["id"]
            s_count = site_counts.get(s_id, 0)

            matched_drive_roles = None
            if matched_drive_client_sites is not None:
                s_state_norm = _normalize(s.get("state"))
                s_name_norm = _normalize(s.get("site_name"))
                s_code_norm = _normalize(s.get("site_code"))
                for drive_s_name, drive_roles in matched_drive_client_sites.items():
                    ds_norm = _normalize(drive_s_name)
                    if ds_norm == s_state_norm or ds_norm in s_name_norm or s_state_norm in ds_norm or ds_norm == s_code_norm:
                        matched_drive_roles = drive_roles
                        break

            # If drive_tree is active and this site folder was deleted/not in Drive, and has 0 candidates, omit it
            if matched_drive_client_sites is not None and matched_drive_roles is None and s_count == 0:
                continue

            # Roles under site: active in Drive or having active candidates
            roles_set = set()
            if matched_drive_roles is not None:
                roles_set.update(matched_drive_roles)
            roles_set.update(site_roles.get(s_id, {}).keys())

            role_items = [
                {"name": role_name, "count": site_roles.get(s_id, {}).get(role_name, 0)}
                for role_name in roles_set
            ]
            role_items.sort(key=lambda x: (-x["count"], x["name"]))

            site_items.append({
                "id": s["id"],
                "state": s["state"],
                "name": s["site_name"] or s["state"],
                "count": s_count,
                "roles": role_items
            })

        tree.append({
            "id": c["id"],
            "code": c["code"],
            "name": c["name"],
            "count": c_count,
            "sites": site_items
        })

    return {
        "total_count": total_count,
        "tree": tree
    }


@router.get("")
def list_candidates(
    client_id: Optional[str] = None,
    site_id: Optional[str] = None,
    role: Optional[str] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    limit: int = 50,
    sort_by: Optional[str] = "created_at",
    sort_order: Optional[str] = "desc",
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Fast query endpoint for Dashboard with site, client, role/position filters, status, search,
    sorting, and pagination.
    """
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    start = max(0, (page - 1) * limit)
    end = start + limit - 1

    # Enforce client/site scoping for non-admin users early
    if not user.is_admin:
        if not user.assigned_client_ids and not user.assigned_site_ids:
            return {"data": [], "count": 0, "page": page, "limit": limit}
        if site_id:
            effective_client_id = client_id
            if not effective_client_id:
                site_res = supabase.table("client_sites")\
                    .select("client_id")\
                    .eq("tenant_id", t_id)\
                    .eq("id", site_id)\
                    .execute()
                if site_res.data:
                    effective_client_id = site_res.data[0].get("client_id")
            if not user.can_access_site(site_id, effective_client_id):
                raise HTTPException(status_code=403, detail="Access denied for this site")

    # Primary path: SQL JOIN / EXISTS filtering and pagination via search_candidates_page RPC
    candidate_list: List[Dict[str, Any]] = []
    total_candidates_count: Optional[int] = None
    used_search_rpc = False
    try:
        rpc_res = supabase.rpc("search_candidates_page", {
            "p_tenant_id": t_id,
            "p_is_admin": user.is_admin,
            "p_assigned_client_ids": user.assigned_client_ids or None,
            "p_assigned_site_ids": user.assigned_site_ids or None,
            "p_client_id": client_id,
            "p_site_id": site_id,
            "p_role": role,
            "p_status": status,
            "p_search": search,
            "p_sort_by": sort_by or "created_at",
            "p_sort_order": sort_order or "desc",
            "p_limit": limit,
            "p_offset": start,
        }).execute()
        if isinstance(rpc_res.data, dict) and "candidates" in rpc_res.data:
            candidate_list = list(rpc_res.data.get("candidates") or [])
            total_candidates_count = int(rpc_res.data.get("total_count") or 0)
            used_search_rpc = True
    except Exception:
        used_search_rpc = False

    if not used_search_rpc:
        query = supabase.table("candidates")\
            .select("id, first_name, last_name, email, phone, dob, location, last_qualification, drive_file_id, drive_folder_path, extracted_attributes, created_at", count="exact")\
            .eq("tenant_id", t_id)

        if search:
            import re
            safe_search = re.sub(r"[,()\"']", " ", search).strip()
            if safe_search:
                query = query.or_(f"first_name.ilike.%{safe_search}%,phone.ilike.%{safe_search}%,email.ilike.%{safe_search}%,location.ilike.%{safe_search}%")

        # Candidate ID filters from role, site, client, or status
        filtered_candidate_ids = None

        if role:
            role_norm = role.strip()
            app_role_q = supabase.table("applications").select("candidate_id").eq("tenant_id", t_id).ilike("role_name", role_norm)
            cf_role_q = supabase.table("candidate_files").select("candidate_id").eq("tenant_id", t_id).ilike("role_name", role_norm)
            if site_id:
                app_role_q = app_role_q.eq("site_id", site_id)
                cf_role_q = cf_role_q.eq("site_id", site_id)
                m1 = supabase.table("candidates").select("id").eq("tenant_id", t_id).contains(
                    "extracted_attributes", {"locations_present": [{"site_id": site_id, "role_name": role_norm}]}
                ).execute().data or []
                m2 = supabase.table("candidates").select("id").eq("tenant_id", t_id).ilike("drive_folder_path", f"%/{role_norm}/%").execute().data or []
            elif client_id:
                app_role_q = app_role_q.eq("client_id", client_id)
                cf_role_q = cf_role_q.eq("client_id", client_id)
                m1 = supabase.table("candidates").select("id").eq("tenant_id", t_id).contains(
                    "extracted_attributes", {"locations_present": [{"client_id": client_id, "role_name": role_norm}]}
                ).execute().data or []
                m2 = supabase.table("candidates").select("id").eq("tenant_id", t_id).ilike("drive_folder_path", f"%/{role_norm}/%").execute().data or []
            else:
                m1 = supabase.table("candidates").select("id").eq("tenant_id", t_id).ilike("drive_folder_path", f"%/{role_norm}/%").execute().data or []
                m2 = supabase.table("candidates").select("id").eq("tenant_id", t_id).contains(
                    "extracted_attributes", {"locations_present": [{"role_name": role_norm}]}
                ).execute().data or []
            m3 = app_role_q.execute().data or []
            m4 = cf_role_q.execute().data or []
            filtered_candidate_ids = (
                {c["id"] for c in m1}
                | {c["id"] for c in m2}
                | {a["candidate_id"] for a in m3 if a.get("candidate_id")}
                | {f["candidate_id"] for f in m4 if f.get("candidate_id")}
            )

        status_filter = (status or "").strip()
        has_status_filter = bool(status_filter and status_filter.lower() != "all")

        # If site_id, client_id, status, or non-admin scoping is active, join through applications
        if site_id or client_id or has_status_filter or not user.is_admin:
            def _build_elig_app_query():
                q = supabase.table("applications")\
                    .select("id, candidate_id, client_id, site_id, role_name, stage, status")\
                    .eq("tenant_id", t_id)\
                    .order("id")
                if site_id:
                    q = q.eq("site_id", site_id)
                if client_id:
                    q = q.eq("client_id", client_id)
                return _apply_user_scope_to_app_query(q, user)

            app_rows = _fetch_all_rows(_build_elig_app_query)
            if not user.is_admin:
                app_rows = [
                    row for row in app_rows
                    if user.can_access_site(row.get("site_id"), row.get("client_id"))
                ]
            if has_status_filter and app_rows:
                elig_cycles = _fetch_latest_screening_cycles(
                    supabase,
                    t_id,
                    [row["id"] for row in app_rows if row.get("id")],
                )
                app_rows = [
                    row for row in app_rows
                    if _application_matches_status(row, elig_cycles.get(row.get("id")), status_filter)
                ]
            app_cand_ids = set(row["candidate_id"] for row in app_rows)
            if filtered_candidate_ids is not None:
                filtered_candidate_ids = filtered_candidate_ids.intersection(app_cand_ids)
            else:
                filtered_candidate_ids = app_cand_ids

        # When both role and site_id/client_id are filtered, verify across ALL applications,
        # locations_present entries, and fallback drive_folder_path (not just the first location).
        if role and (site_id or client_id) and filtered_candidate_ids:
            role_lower = role.strip().lower()
            apps_by_cand: Dict[str, List[str]] = {}
            app_role_rows = supabase.table("applications")\
                .select("candidate_id, client_id, site_id, role_name")\
                .eq("tenant_id", t_id)\
                .in_("candidate_id", list(filtered_candidate_ids))\
                .execute().data or []
            for ar in app_role_rows:
                if site_id and ar.get("site_id") != site_id:
                    continue
                if client_id and ar.get("client_id") != client_id:
                    continue
                r_val = (ar.get("role_name") or "").strip().lower()
                if r_val:
                    apps_by_cand.setdefault(ar["candidate_id"], []).append(r_val)

            c_rows = supabase.table("candidates").select("id, drive_folder_path, extracted_attributes").in_("id", list(filtered_candidate_ids)).execute().data or []
            verified_ids = set()
            for cand in c_rows:
                cid = cand["id"]
                if role_lower in apps_by_cand.get(cid, []):
                    verified_ids.add(cid)
                    continue

                attrs = cand.get("extracted_attributes") or {}
                locs = attrs.get("locations_present") or []
                loc_roles = [
                    (l.get("role_name") or "").strip().lower()
                    for l in locs
                    if (not site_id or l.get("site_id") == site_id)
                    and (not client_id or l.get("client_id") == client_id)
                    and l.get("role_name")
                ]
                if role_lower in loc_roles:
                    verified_ids.add(cid)
                    continue

                parts = [p.strip() for p in (cand.get("drive_folder_path") or "").strip("/").split("/") if p.strip()]
                fallback_role = (parts[2] if len(parts) >= 3 else "General").strip().lower()
                if fallback_role == role_lower:
                    verified_ids.add(cid)

            filtered_candidate_ids = verified_ids

        if filtered_candidate_ids is not None:
            if not filtered_candidate_ids:
                return {"data": [], "count": 0, "page": page, "limit": limit}
            query = query.in_("id", list(filtered_candidate_ids))

        valid_sort_columns = {
            "name": "first_name",
            "first_name": "first_name",
            "phone": "phone",
            "location": "location",
            "email": "email",
            "created_at": "created_at",
            "date": "created_at",
        }
        col = valid_sort_columns.get((sort_by or "").lower(), "created_at")
        desc = ((sort_order or "").lower() == "desc")

        query = query.order(col, desc=desc).range(start, end)
        res = query.execute()
        candidate_list = res.data or []
        total_candidates_count = res.count if res.count is not None else len(candidate_list)

    status_filter = (status or "").strip()
    has_status_filter = bool(status_filter and status_filter.lower() != "all")
    desc = ((sort_order or "").lower() == "desc")

    # Attach application info, contextual location, and notes to candidate objects
    if candidate_list:
        c_ids = [c["id"] for c in candidate_list]
        apps_query = supabase.table("applications")\
            .select("id, candidate_id, client_id, site_id, stage, status")\
            .eq("tenant_id", t_id)\
            .in_("candidate_id", c_ids)
        if site_id:
            apps_query = apps_query.eq("site_id", site_id)
        if client_id:
            apps_query = apps_query.eq("client_id", client_id)
        apps_res = apps_query.execute()
        apps_data = apps_res.data or []
        if not user.is_admin:
            apps_data = [
                a for a in apps_data
                if user.can_access_site(a.get("site_id"), a.get("client_id"))
            ]

        cycles_map: Dict[str, Dict[str, Any]] = {}
        if has_status_filter and apps_data:
            cycles_map = _fetch_latest_screening_cycles(
                supabase,
                t_id,
                [a["id"] for a in apps_data if a.get("id")],
            )
            apps_data = [
                a for a in apps_data
                if _application_matches_status(a, cycles_map.get(a.get("id")), status_filter)
            ]

        apps_map = {a["candidate_id"]: a for a in apps_data}

        app_ids = [a["id"] for a in apps_map.values() if a.get("id")]
        latest_history_by_app: Dict[str, Dict[str, Any]] = {}
        if app_ids:
            hist_res = supabase.table("application_status_history")\
                .select("id, application_id, from_stage, to_stage, changed_by, remarks, created_at")\
                .eq("tenant_id", t_id)\
                .in_("application_id", app_ids)\
                .order("created_at", desc=True)\
                .execute()
            latest_raw_rows: List[Dict[str, Any]] = []
            seen_apps = set()
            for row in (hist_res.data or []):
                aid = row.get("application_id")
                if aid and aid not in seen_apps:
                    seen_apps.add(aid)
                    latest_raw_rows.append(row)
            for enriched_row in _enrich_status_history(supabase, latest_raw_rows):
                aid = enriched_row.get("application_id")
                if aid:
                    latest_history_by_app[aid] = enriched_row

        # Fetch active or latest screening cycles for these applications (if not already fetched for status filter)
        if not has_status_filter and app_ids:
            cycles_map = _fetch_latest_screening_cycles(supabase, t_id, app_ids)

        recommendations_map = _fetch_latest_screening_recommendations(supabase, t_id, app_ids) if app_ids else {}

        for c in candidate_list:
            app = apps_map.get(c["id"])
            attrs = c.get("extracted_attributes") or {}
            c["application_id"] = app["id"] if app else None
            c["client_id"] = app.get("client_id") if app else None
            c["site_id"] = app.get("site_id") if app else None
            c["role_name"] = app.get("role_name") if app else None
            stage = app["stage"] if app else "applied"
            c["stage"] = stage
            c["app_status"] = app["status"] if app else "active"
            c["last_status_change"] = latest_history_by_app.get(app["id"]) if app else None
            c["flags"] = attrs.get("flags", [])
            c["resume_status"] = attrs.get("resume_status") or ("resume_unreadable" if "resume_unreadable" in c["flags"] else "parsed")
            c["unreadable_reason"] = attrs.get("unreadable_reason")
            c["recruiter_message"] = attrs.get("recruiter_message") or ("Please upload a clearer resume" if c["resume_status"] == "resume_unreadable" else None)
            c["is_renamed"] = bool(attrs.get("is_renamed", False))
            c["notes"] = attrs.get("notes", [])
            c["comments_count"] = len(c["notes"])

            # Check screening cycle state to dynamically show AI Call In Progress / Completed
            cycle = cycles_map.get(c["application_id"]) if c.get("application_id") else None
            c["screening_status"] = cycle.get("status") if cycle else None
            c["screening_recommendation"] = (
                recommendations_map.get(c["application_id"])
                if (c.get("application_id") and c["screening_status"] == "COMPLETED")
                else None
            )
            default_badge = attrs.get("ai_call_badge", "AI Call")
            c["display_status"], c["ai_call_badge"] = _compute_display_status_and_badge(
                stage,
                c["screening_status"],
                default_badge=default_badge,
            )
            file_id = c.get("drive_file_id")
            c["resume_url"] = f"https://drive.google.com/file/d/{file_id}/view" if file_id else None
            
            # Locations Present support (enrich missing site_name/role_name from path so "Also in ," never renders blank)
            raw_locs = attrs.get("locations_present") or []
            locs = []
            for loc in raw_locs:
                loc_copy = dict(loc)
                path_parts = [p.strip() for p in (loc_copy.get("path") or "").strip("/").split("/") if p.strip()]
                if not loc_copy.get("client_name") and len(path_parts) >= 1:
                    loc_copy["client_name"] = path_parts[0]
                if not loc_copy.get("site_name") and len(path_parts) >= 2:
                    loc_copy["site_name"] = path_parts[1]
                if not loc_copy.get("role_name") and len(path_parts) >= 3:
                    loc_copy["role_name"] = path_parts[2]
                locs.append(loc_copy)
            c["locations_present"] = locs
            c["is_multi_location"] = len(locs) > 1

            # If user filtered by site_id (and/or role), set contextual display for that site/role
            if site_id and locs:
                matched_loc = None
                if role:
                    matched_loc = next(
                        (
                            l for l in locs
                            if l.get("site_id") == site_id
                            and (l.get("role_name") or "").strip().lower() == role.strip().lower()
                        ),
                        None,
                    )
                if not matched_loc:
                    matched_loc = next((l for l in locs if l.get("site_id") == site_id), None)
                if matched_loc:
                    c["contextual_role"] = role or matched_loc.get("role_name")
                    c["contextual_path"] = matched_loc.get("path")
                    c["contextual_site"] = matched_loc.get("site_name")
                    c["other_locations"] = [l for l in locs if l != matched_loc]
                else:
                    c["other_locations"] = locs
            else:
                c["other_locations"] = locs

            if role and not c.get("contextual_role"):
                c["contextual_role"] = role

            if not c.get("contextual_role"):
                parts = [p.strip() for p in (c.get("drive_folder_path") or "").strip("/").split("/") if p.strip()]
                if len(parts) >= 3:
                    c["contextual_role"] = parts[2]

        if (sort_by or "").lower() == "status":
            candidate_list.sort(key=lambda x: (x.get("display_status") or "").lower(), reverse=desc)
        elif (sort_by or "").lower() == "comments":
            candidate_list.sort(key=lambda x: x.get("comments_count", 0), reverse=desc)

    return {
        "data": candidate_list,
        "count": total_candidates_count if total_candidates_count is not None else len(candidate_list),
        "page": page,
        "limit": limit
    }


@router.patch("/{candidate_id}/status")
def update_candidate_status(
    candidate_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Update a candidate's status from the Resume Desk or Pipeline dropdown.
    Updates applications.stage and records who changed it and when in application_status_history.
    """
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    raw_status = payload.get("status")
    if not isinstance(raw_status, str) or not raw_status.strip():
        raise HTTPException(status_code=400, detail="Status is required")
    new_display_status = raw_status.strip()
    if new_display_status not in DISPLAY_TO_STAGE:
        raise HTTPException(status_code=400, detail=f"Unsupported status: '{new_display_status}'")

    raw_remarks = payload.get("remarks")
    if raw_remarks is not None and not isinstance(raw_remarks, str):
        raise HTTPException(status_code=400, detail="Remarks must be a string")
    custom_remarks = (raw_remarks or "").strip()

    target_application_id = payload.get("application_id")
    if target_application_id is not None and not isinstance(target_application_id, str):
        raise HTTPException(status_code=400, detail="application_id must be a string")

    mapped_stage, mapped_status = DISPLAY_TO_STAGE[new_display_status]

    # Fetch active application for candidate
    app_query = supabase.table("applications")\
        .select("id, client_id, site_id, stage, status")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", candidate_id)
    if target_application_id:
        app_query = app_query.eq("id", target_application_id)

    app_res = app_query.execute()

    if not app_res.data:
        raise HTTPException(status_code=404, detail="Application not found for candidate")

    authorized_apps = _filter_authorized_applications(app_res.data, user)
    if not authorized_apps:
        raise HTTPException(
            status_code=403,
            detail="Access denied for this candidate's application.",
        )
    if len(authorized_apps) > 1:
        raise HTTPException(
            status_code=400,
            detail="Multiple applications found for candidate; application_id is required.",
        )
    app = authorized_apps[0]

    old_stage = app["stage"]
    now_iso = datetime.now(timezone.utc).isoformat()
    changed_by_id = None if user.id == LOCAL_FALLBACK_USER_ID else user.id
    old_display = _format_stage_display(old_stage) or old_stage
    default_remarks = f"Updated from '{old_display}' to '{new_display_status}'"

    rpc_data: Dict[str, Any] = {}
    try:
        rpc_res = supabase.rpc("update_application_status_atomic", {
            "p_tenant_id": t_id,
            "p_application_id": app["id"],
            "p_new_stage": mapped_stage,
            "p_new_status": mapped_status,
            "p_changed_by": changed_by_id,
            "p_remarks": custom_remarks or None,
            "p_default_remarks": default_remarks,
            "p_changed_at": now_iso,
        }).execute()
        if isinstance(rpc_res.data, dict):
            rpc_data = rpc_res.data
    except Exception as rpc_err:
        print(f"[Candidates] update_application_status_atomic fallback ({rpc_err})")
        supabase.table("applications").update({
            "stage": mapped_stage,
            "status": mapped_status,
            "updated_at": now_iso,
        }).eq("id", app["id"]).eq("tenant_id", t_id).execute()

        effective_remarks = custom_remarks or default_remarks
        if old_stage != mapped_stage or app.get("status") != mapped_status or custom_remarks:
            hist_res = supabase.table("application_status_history").insert({
                "tenant_id": t_id,
                "application_id": app["id"],
                "from_stage": old_stage,
                "to_stage": mapped_stage,
                "changed_by": changed_by_id,
                "remarks": effective_remarks,
                "created_at": now_iso,
            }).execute()
            hist_row = hist_res.data[0] if hist_res.data else {}
            rpc_data = {
                "old_stage": old_stage,
                "history_id": hist_row.get("id"),
                "history_created_at": hist_row.get("created_at") or now_iso,
                "remarks": effective_remarks,
            }

    effective_old_stage = rpc_data.get("old_stage") or old_stage
    effective_old_display = _format_stage_display(effective_old_stage) or effective_old_stage

    # When marked Accepted from Resume Desk / Pipeline, sync offer & onboarding_cases
    if new_display_status == "Accepted":
        try:
            offer_res = (
                supabase.table("offers")
                .select("id, joining_date, offer_status")
                .eq("tenant_id", t_id)
                .eq("application_id", app["id"])
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            joining_date_val = None
            if offer_res.data:
                latest_offer = offer_res.data[0]
                joining_date_val = latest_offer.get("joining_date")
                if latest_offer.get("offer_status") != "accepted":
                    supabase.table("offers").update(
                        {"offer_status": "accepted", "updated_at": now_iso}
                    ).eq("id", latest_offer["id"]).execute()

            existing_case = (
                supabase.table("onboarding_cases")
                .select("id")
                .eq("tenant_id", t_id)
                .eq("application_id", app["id"])
                .limit(1)
                .execute()
            )
            if not existing_case.data:
                supabase.table("onboarding_cases").insert(
                    {
                        "tenant_id": t_id,
                        "application_id": app["id"],
                        "client_id": app["client_id"],
                        "site_id": app["site_id"],
                        "candidate_id": candidate_id,
                        "overall_status": "documents_pending",
                        "target_joining_date": joining_date_val or datetime.now(timezone.utc).date().isoformat(),
                    }
                ).execute()
        except Exception as ob_err:
            print(f"[Candidates] Non-fatal onboarding sync error: {ob_err}")

    last_status_change = None
    if rpc_data.get("history_id"):
        last_status_change = {
            "id": rpc_data.get("history_id"),
            "application_id": app["id"],
            "from_stage": effective_old_stage,
            "to_stage": mapped_stage,
            "from_status": effective_old_display,
            "to_status": new_display_status,
            "changed_by": changed_by_id,
            "changed_by_name": user.full_name,
            "changed_by_email": user.email,
            "remarks": rpc_data.get("remarks") or custom_remarks or default_remarks,
            "changed_at": rpc_data.get("history_created_at") or now_iso,
        }

    return {
        "status": "success",
        "display_status": new_display_status,
        "stage": mapped_stage,
        "app_status": mapped_status,
        "last_status_change": last_status_change,
    }


def _fetch_enriched_history_for_apps(supabase, t_id: str, app_ids: List[str]) -> List[Dict[str, Any]]:
    """Fetch and enrich all status history entries for the given application IDs."""
    if not app_ids:
        return []
    all_rows: List[Dict[str, Any]] = []
    for i in range(0, len(app_ids), _IN_FILTER_CHUNK_SIZE):
        chunk = app_ids[i : i + _IN_FILTER_CHUNK_SIZE]
        rows = _fetch_all_rows(
            lambda c=chunk: supabase.table("application_status_history")
                .select("id, application_id, from_stage, to_stage, changed_by, remarks, created_at")
                .eq("tenant_id", t_id)
                .in_("application_id", c)
                .order("created_at", desc=True)
                .order("id", desc=True)
        )
        all_rows.extend(rows)
    all_rows.sort(key=lambda r: (r.get("created_at") or "", r.get("id") or ""), reverse=True)
    return _enrich_status_history(supabase, all_rows)


@router.get("/{candidate_id}/status-history")
def get_candidate_status_history(
    candidate_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Fetch full chronological status change audit history for a candidate."""
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    apps_res = supabase.table("applications")\
        .select("id, client_id, site_id")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", candidate_id)\
        .execute()
    apps_data = apps_res.data or []
    if not apps_data:
        return {"status": "success", "history": []}

    apps_data = _filter_authorized_applications(apps_data, user)
    app_ids = [a["id"] for a in apps_data if a.get("id")]
    return {
        "status": "success",
        "history": _fetch_enriched_history_for_apps(supabase, t_id, app_ids),
    }


@router.post("/{candidate_id}/notes")
def add_candidate_note(
    candidate_id: str,
    payload: Dict[str, Any] = Body(...),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Add an audio or text comment/note to a candidate profile.
    """
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    note_text = payload.get("note") or payload.get("text")
    if not note_text:
        raise HTTPException(status_code=400, detail="Note text is required")

    _require_candidate_access(supabase, t_id, candidate_id, user)

    cand_res = supabase.table("candidates")\
        .select("id, extracted_attributes")\
        .eq("tenant_id", t_id)\
        .eq("id", candidate_id)\
        .execute()

    if not cand_res.data:
        raise HTTPException(status_code=404, detail="Candidate not found")

    cand = cand_res.data[0]
    attrs = cand.get("extracted_attributes") or {}
    notes = attrs.get("notes") or []

    new_note = {
        "id": len(notes) + 1,
        "text": note_text,
        "author": user.full_name or payload.get("author", "Recruiter"),
        "created_at": datetime.utcnow().isoformat() + "Z"
    }
    notes.append(new_note)
    attrs["notes"] = notes

    supabase.table("candidates").update({
        "extracted_attributes": attrs
    }).eq("id", candidate_id).execute()

    return {
        "status": "success",
        "notes": notes,
        "comments_count": len(notes)
    }


@router.get("/{candidate_id}")
def get_candidate(
    candidate_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Fetch complete candidate profile, applications, and status history."""
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    res = supabase.table("candidates")\
        .select("*")\
        .eq("tenant_id", t_id)\
        .eq("id", candidate_id)\
        .execute()

    if not res.data:
        raise HTTPException(status_code=404, detail="Candidate not found")

    candidate = res.data[0]

    # Fetch applications
    apps_res = supabase.table("applications")\
        .select("id, client_id, site_id, stage, status, created_at")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", candidate_id)\
        .execute()
    apps_data = _filter_authorized_applications(apps_res.data or [], user)
    candidate["applications"] = apps_data

    app_ids = [a["id"] for a in apps_data if a.get("id")]
    history = _fetch_enriched_history_for_apps(supabase, t_id, app_ids)
    candidate["status_history"] = history
    candidate["last_status_change"] = history[0] if history else None

    attrs = candidate.get("extracted_attributes") or {}
    candidate["notes"] = attrs.get("notes", [])
    candidate["flags"] = attrs.get("flags", [])
    candidate["is_renamed"] = bool(attrs.get("is_renamed", False))
    file_id = candidate.get("drive_file_id")
    candidate["resume_url"] = f"https://drive.google.com/file/d/{file_id}/view" if file_id else None

    try:
        dup_res = supabase.table("duplicate_audit_events")\
            .select("id, uploaded_file_id, matched_file_id, detection_type, matched_fields, matching_score, uploaded_file_name, matched_file_name, uploaded_folder_path, matched_folder_path, action_taken, fields_backfilled, fields_changed, application_id, application_created, created_at")\
            .eq("tenant_id", t_id)\
            .eq("candidate_id", candidate_id)\
            .order("created_at", desc=True)\
            .limit(25)\
            .execute()
        candidate["duplicate_events"] = dup_res.data or []
    except Exception:
        candidate["duplicate_events"] = []

    return candidate


class CandidateUpdatePayload(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    dob: Optional[str] = None
    location: Optional[str] = None
    last_qualification: Optional[str] = None
    experience_years: Optional[float] = None


@router.patch("/{candidate_id}")
def update_candidate_details(
    candidate_id: str,
    payload: CandidateUpdatePayload,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Update candidate profile fields from the Resume Desk edit modal."""
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    existing_res = supabase.table("candidates")\
        .select("id, first_name, last_name, phone, email, dob, location, last_qualification, experience_years, extracted_attributes")\
        .eq("tenant_id", t_id)\
        .eq("id", candidate_id)\
        .execute()
    if not existing_res.data:
        raise HTTPException(status_code=404, detail="Candidate not found")

    apps_res = supabase.table("applications")\
        .select("id, client_id, site_id")\
        .eq("tenant_id", t_id)\
        .eq("candidate_id", candidate_id)\
        .execute()
    apps_data = apps_res.data or []
    if apps_data and not _filter_authorized_applications(apps_data, user):
        raise HTTPException(status_code=403, detail="Access denied: you do not have access to this candidate")
    if not apps_data and not (user.is_developer or user.is_admin):
        raise HTTPException(status_code=403, detail="Access denied: you do not have access to this candidate")

    updates: Dict[str, Any] = {}
    provided = payload.model_fields_set

    if "first_name" in provided:
        fn = (payload.first_name or "").strip()
        if not fn:
            raise HTTPException(status_code=400, detail="First name cannot be empty")
        updates["first_name"] = fn

    if "last_name" in provided:
        ln = (payload.last_name or "").strip()
        updates["last_name"] = ln or None

    if "phone" in provided:
        raw_phone = (payload.phone or "").strip()
        if not raw_phone:
            updates["phone"] = "+91-0000000000"
        else:
            digits = re.sub(r"\D", "", raw_phone)
            if len(digits) == 10 and digits[0] in "6789":
                updates["phone"] = "+91" + digits
            elif len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
                updates["phone"] = "+" + digits
            elif len(digits) == 11 and digits.startswith("0") and digits[1] in "6789":
                updates["phone"] = "+91" + digits[1:]
            else:
                updates["phone"] = raw_phone

    if "email" in provided:
        em = (payload.email or "").strip().lower()
        if em and "@" not in em:
            raise HTTPException(status_code=400, detail="Invalid email address")
        updates["email"] = em or None

    if "dob" in provided:
        raw_dob = (payload.dob or "").strip()
        if not raw_dob:
            updates["dob"] = None
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", raw_dob):
            updates["dob"] = raw_dob
        else:
            raise HTTPException(status_code=400, detail="DOB must be in YYYY-MM-DD format")

    if "location" in provided:
        loc = (payload.location or "").strip()
        updates["location"] = loc or None

    if "last_qualification" in provided:
        qual = (payload.last_qualification or "").strip()
        updates["last_qualification"] = qual or None

    if "experience_years" in provided:
        if payload.experience_years is not None and payload.experience_years < 0:
            raise HTTPException(status_code=400, detail="Experience years cannot be negative")
        updates["experience_years"] = payload.experience_years

    if not updates:
        return {"status": "success", "candidate": existing_res.data[0], "duplicate_email_candidates": []}

    duplicate_email_candidates: List[Dict[str, Any]] = []
    existing_attrs = dict((existing_res.data[0].get("extracted_attributes") or {}))
    confirmed_fields = set(existing_attrs.get("recruiter_confirmed_fields") or [])

    for field_name in ("first_name", "last_name", "phone", "email"):
        if field_name in updates and updates[field_name]:
            confirmed_fields.add(field_name)

    if "email" in updates and updates["email"]:
        confirmed_email = updates["email"]
        # Check for duplicates on the confirmed email without auto-merging
        dup_res = supabase.table("candidates")\
            .select("id, first_name, last_name, phone, email")\
            .eq("tenant_id", t_id)\
            .ilike("email", confirmed_email)\
            .neq("id", candidate_id)\
            .execute()
        for row in (dup_res.data or []):
            if (row.get("email") or "").strip().lower() == confirmed_email:
                duplicate_email_candidates.append({
                    "id": row["id"],
                    "name": f"{row.get('first_name') or ''} {row.get('last_name') or ''}".strip(),
                    "email": row.get("email"),
                    "phone": row.get("phone"),
                })

        ft = dict(existing_attrs.get("field_tracking") or {})
        email_ft = dict(ft.get("email") or {})
        email_ft.update({
            "normalized_value": confirmed_email,
            "status": "extracted",
            "validation_status": "valid",
            "needs_manual_review": False,
            "confirmed_by_recruiter": True,
        })
        ft["email"] = email_ft
        existing_attrs["field_tracking"] = ft
        flags = [f for f in (existing_attrs.get("flags") or []) if f not in ("unverified_ocr_email", "email_missing")]
        existing_attrs["flags"] = flags

    existing_attrs["recruiter_confirmed_fields"] = sorted(confirmed_fields)
    updates["extracted_attributes"] = existing_attrs
    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
    upd_res = supabase.table("candidates")\
        .update(updates)\
        .eq("tenant_id", t_id)\
        .eq("id", candidate_id)\
        .execute()

    updated_row = (upd_res.data or [None])[0] or {**existing_res.data[0], **updates}
    return {
        "status": "success",
        "candidate": updated_row,
        "duplicate_email_candidates": duplicate_email_candidates,
    }


@router.get("/{candidate_id}/resume")
def open_candidate_resume(
    candidate_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Returns the direct Google Drive URL and metadata for opening the candidate resume.
    """
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    _require_candidate_access(supabase, t_id, candidate_id, user)

    res = supabase.table("candidates")\
        .select("id, first_name, last_name, drive_file_id, drive_folder_path")\
        .eq("tenant_id", t_id)\
        .eq("id", candidate_id)\
        .execute()

    if not res.data:
        raise HTTPException(status_code=404, detail="Candidate not found")

    cand = res.data[0]
    file_id = cand.get("drive_file_id")
    if not file_id:
        raise HTTPException(status_code=404, detail="No resume file associated with candidate")

    drive_url = f"https://drive.google.com/file/d/{file_id}/view"
    return {
        "status": "success",
        "resume_url": drive_url,
        "drive_file_id": file_id,
        "drive_folder_path": cand.get("drive_folder_path")
    }
