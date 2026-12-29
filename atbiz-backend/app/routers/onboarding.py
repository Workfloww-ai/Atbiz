from datetime import date, datetime, timezone
import re
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field

from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user

router = APIRouter(prefix="/api/onboarding", tags=["Onboarding"])

LOCAL_FALLBACK_USER_ID = "00000000-0000-0000-0000-000000000001"
ONBOARDING_STORAGE_BUCKET = "onboarding-documents"
VALID_CASE_STATUSES = {
    "documents_pending",
    "under_review",
    "verified",
    "approved",
    "rejected",
}
VALID_DOC_STATUSES = {"pending", "verified", "rejected", "done", "na"}


# ------------------------------------------------------------------------------
# Request Schemas
# ------------------------------------------------------------------------------
class ChecklistDocumentItem(BaseModel):
    id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=150)
    description: Optional[str] = Field(default="", max_length=500)
    is_mandatory: bool = True
    order: Optional[int] = None


class ChecklistUpsertRequest(BaseModel):
    tenant_id: Optional[str] = None
    documents: List[ChecklistDocumentItem] = Field(default_factory=list)


class DocumentVerifyRequest(BaseModel):
    status: str = Field(..., description="pending, done, verified, na, or rejected")
    reason: Optional[str] = Field(default=None, max_length=500)
    notes: Optional[str] = Field(default=None, max_length=500)
    tenant_id: Optional[str] = None


class CaseStatusUpdateRequest(BaseModel):
    overall_status: str
    tenant_id: Optional[str] = None


# ------------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------------
def _resolve_tenant_id(user: AuthUser, tenant_id: Optional[str] = None) -> str:
    if user.is_developer and tenant_id:
        return tenant_id
    return user.tenant_id or tenant_id or settings.DEFAULT_TENANT_ID


def _require_onboarding_access(user: AuthUser) -> None:
    if user.is_admin or user.can_access_module("onboarding"):
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: Onboarding module permission required.",
    )


def _require_developer(user: AuthUser) -> None:
    if user.is_developer:
        return
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Only platform developers can configure tenant document checklists.",
    )


def _actor_id(user: AuthUser) -> Optional[str]:
    return None if user.id == LOCAL_FALLBACK_USER_ID else user.id


def _slugify_doc_id(name: str, existing_ids: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_") or "document"
    base = base[:48]
    candidate = base
    idx = 2
    while candidate in existing_ids:
        suffix = f"_{idx}"
        candidate = f"{base[: 48 - len(suffix)]}{suffix}"
        idx += 1
    existing_ids.add(candidate)
    return candidate


def _normalize_checklist_documents(items: List[ChecklistDocumentItem]) -> List[Dict[str, Any]]:
    seen_ids: set = set()
    normalized: List[Dict[str, Any]] = []
    for idx, item in enumerate(items, start=1):
        name = (item.name or "").strip()
        if not name:
            continue
        raw_id = re.sub(r"[^a-z0-9_]+", "_", (item.id or "").strip().lower()).strip("_")
        if raw_id and raw_id not in seen_ids:
            doc_id = raw_id[:48]
            seen_ids.add(doc_id)
        else:
            doc_id = _slugify_doc_id(name, seen_ids)

        normalized.append(
            {
                "id": doc_id,
                "name": name,
                "description": (item.description or "").strip(),
                "is_mandatory": bool(item.is_mandatory),
                "order": item.order if item.order is not None else idx,
            }
        )
    normalized.sort(key=lambda d: d.get("order", 0))
    for i, doc in enumerate(normalized, start=1):
        doc["order"] = i
    return normalized


def _ensure_onboarding_bucket(supabase) -> None:
    try:
        buckets = supabase.storage.list_buckets()
        existing = {
            getattr(b, "name", None) or (b.get("name") if isinstance(b, dict) else None)
            for b in (buckets or [])
        }
        if ONBOARDING_STORAGE_BUCKET not in existing:
            supabase.storage.create_bucket(
                ONBOARDING_STORAGE_BUCKET,
                options={"public": False},
            )
    except Exception as exc:
        if "already exists" not in str(exc).lower():
            raise HTTPException(
                status_code=500,
                detail=f"Onboarding storage bucket setup failed: {exc}",
            )


def _is_missing_checklist_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "tenant_onboarding_document_checklists" in msg and (
        "pgrst205" in msg
        or "does not exist" in msg
        or "could not find the table" in msg
        or "42p01" in msg
    )


def _fetch_tenant_checklist(supabase, t_id: str) -> Dict[str, Any]:
    if not t_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing tenant_id for onboarding checklist.",
        )
    try:
        res = (
            supabase.table("tenant_onboarding_document_checklists")
            .select("id, tenant_id, documents, updated_at")
            .eq("tenant_id", t_id)
            .limit(1)
            .execute()
        )
    except Exception as exc:
        if _is_missing_checklist_table_error(exc):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Onboarding checklist table is missing in the database. "
                    "Please apply migration 25_tenant_onboarding_document_checklists.sql."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to load tenant document checklist: {exc}",
        )
    if not res.data:
        return {"tenant_id": t_id, "documents": [], "updated_at": None}
    row = res.data[0]
    docs = row.get("documents")
    if not isinstance(docs, list):
        docs = []
    return {
        "id": row.get("id"),
        "tenant_id": row.get("tenant_id", t_id),
        "documents": docs,
        "updated_at": row.get("updated_at"),
    }


def _sync_accepted_offers_to_onboarding_cases(supabase, t_id: str) -> None:
    """
    Ensures every accepted offer or onboarding/joined application in the tenant
    has a corresponding onboarding_cases row.
    """
    offers_res = (
        supabase.table("offers")
        .select("id, application_id, client_id, site_id, joining_date")
        .eq("tenant_id", t_id)
        .eq("offer_status", "accepted")
        .execute()
    )
    accepted_offers = offers_res.data or []
    offer_by_app = {o["application_id"]: o for o in accepted_offers if o.get("application_id")}

    apps_stage_res = (
        supabase.table("applications")
        .select("id, candidate_id, client_id, site_id")
        .eq("tenant_id", t_id)
        .in_("stage", ["onboarding", "joined"])
        .execute()
    )
    onboarding_apps = apps_stage_res.data or []

    all_app_ids = list(
        set(offer_by_app.keys()) | {a["id"] for a in onboarding_apps if a.get("id")}
    )
    if not all_app_ids:
        return

    existing_res = (
        supabase.table("onboarding_cases")
        .select("application_id")
        .eq("tenant_id", t_id)
        .in_("application_id", all_app_ids)
        .execute()
    )
    existing_app_ids = {r["application_id"] for r in (existing_res.data or [])}

    missing_app_ids = [aid for aid in all_app_ids if aid not in existing_app_ids]
    if not missing_app_ids:
        return

    apps_res = (
        supabase.table("applications")
        .select("id, candidate_id, client_id, site_id")
        .eq("tenant_id", t_id)
        .in_("id", missing_app_ids)
        .execute()
    )
    app_map = {a["id"]: a for a in (apps_res.data or [])}

    rows_to_insert: List[Dict[str, Any]] = []
    for app_id in missing_app_ids:
        app_row = app_map.get(app_id)
        offer_row = offer_by_app.get(app_id)
        if not app_row or not app_row.get("candidate_id"):
            continue
        rows_to_insert.append(
            {
                "tenant_id": t_id,
                "application_id": app_id,
                "client_id": (offer_row or app_row)["client_id"],
                "site_id": (offer_row or app_row)["site_id"],
                "candidate_id": app_row["candidate_id"],
                "overall_status": "documents_pending",
                "target_joining_date": (offer_row or {}).get("joining_date")
                or date.today().isoformat(),
            }
        )

    if rows_to_insert:
        try:
            supabase.table("onboarding_cases").insert(rows_to_insert).execute()
        except Exception as exc:
            # Handle concurrent inserts gracefully
            print(f"[Onboarding] Non-fatal sync insert note: {exc}")


def _compute_case_progress(
    checklist_docs: List[Dict[str, Any]],
    submissions_by_type: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    total = len(checklist_docs)
    if total == 0:
        uploaded = sum(
            1
            for s in submissions_by_type.values()
            if s.get("file_storage_url") and s.get("file_storage_url") != "manual_verification"
        )
        verified = sum(1 for s in submissions_by_type.values() if s.get("status") == "verified")
        rejected = sum(1 for s in submissions_by_type.values() if s.get("status") == "rejected")
        return {
            "total_required": 0,
            "uploaded_count": uploaded,
            "verified_count": verified,
            "rejected_count": rejected,
            "progress_pct": 0,
        }

    uploaded = 0
    verified = 0
    rejected = 0
    for doc in checklist_docs:
        sub = submissions_by_type.get(doc["id"])
        if not sub:
            continue
        url = sub.get("file_storage_url") or ""
        if url and url != "manual_verification":
            uploaded += 1
        if sub.get("status") == "verified":
            verified += 1
        elif sub.get("status") == "rejected":
            rejected += 1

    progress_pct = round((verified / total) * 100) if total > 0 else 0
    return {
        "total_required": total,
        "uploaded_count": uploaded,
        "verified_count": verified,
        "rejected_count": rejected,
        "progress_pct": progress_pct,
    }


def _recompute_case_overall_status(
    supabase,
    case_id: str,
    checklist_docs: List[Dict[str, Any]],
    submissions: List[Dict[str, Any]],
    current_status: str,
) -> str:
    if current_status == "approved":
        return "approved"

    subs_by_type = {s["document_type"]: s for s in submissions}
    mandatory_docs = [d for d in checklist_docs if d.get("is_mandatory", True)]
    target_docs = mandatory_docs if mandatory_docs else checklist_docs

    if target_docs and all(
        subs_by_type.get(d["id"], {}).get("status") == "verified" for d in target_docs
    ):
        new_status = "verified"
    elif len(submissions) > 0:
        new_status = "under_review"
    else:
        new_status = "documents_pending"

    if new_status != current_status:
        supabase.table("onboarding_cases").update(
            {"overall_status": new_status, "updated_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", case_id).execute()
    return new_status


# ------------------------------------------------------------------------------
# Tenant Document Checklist Endpoints (1 row per tenant, JSONB array)
# ------------------------------------------------------------------------------
@router.get("/checklist")
def get_tenant_document_checklist(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    return _fetch_tenant_checklist(supabase, t_id)


@router.put("/checklist")
def upsert_tenant_document_checklist(
    req: ChecklistUpsertRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Developer-only endpoint: saves the tenant's onboarding document checklist
    as a single row per tenant in `tenant_onboarding_document_checklists` with
    `documents` stored as a JSONB array.
    """
    _require_developer(user)
    t_id = _resolve_tenant_id(user, req.tenant_id or tenant_id)
    if not t_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing tenant_id for onboarding checklist.",
        )
    supabase = get_supabase()

    normalized_docs = _normalize_checklist_documents(req.documents)
    now_iso = datetime.now(timezone.utc).isoformat()

    payload: Dict[str, Any] = {
        "tenant_id": t_id,
        "documents": normalized_docs,
        "updated_by": _actor_id(user),
        "updated_at": now_iso,
    }

    try:
        res = (
            supabase.table("tenant_onboarding_document_checklists")
            .upsert(payload, on_conflict="tenant_id")
            .execute()
        )
    except Exception as exc:
        if _is_missing_checklist_table_error(exc):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Onboarding checklist table is missing in the database. "
                    "Please apply migration 25_tenant_onboarding_document_checklists.sql."
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to save tenant document checklist: {exc}",
        )
    saved = res.data[0] if res.data else payload
    return {
        "status": "success",
        "tenant_id": t_id,
        "documents": saved.get("documents", normalized_docs),
        "updated_at": saved.get("updated_at", now_iso),
    }


# ------------------------------------------------------------------------------
# Onboarding Cases & Document Verification Endpoints
# ------------------------------------------------------------------------------
@router.get("/cases")
def list_onboarding_cases(
    tenant_id: Optional[str] = None,
    client_id: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    pending_doc_id: Optional[str] = None,
    search: Optional[str] = None,
    past_joining_only: bool = False,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    # Ensure accepted offers are represented in onboarding_cases
    _sync_accepted_offers_to_onboarding_cases(supabase, t_id)

    checklist_data = _fetch_tenant_checklist(supabase, t_id)
    checklist_docs = checklist_data.get("documents", [])

    query = (
        supabase.table("onboarding_cases")
        .select("*")
        .eq("tenant_id", t_id)
        .order("created_at", desc=True)
    )
    if client_id:
        query = query.eq("client_id", client_id)

    cases_res = query.execute()
    raw_cases = cases_res.data or []

    # Filter by user's client/site access
    if not user.is_admin:
        raw_cases = [
            c
            for c in raw_cases
            if user.can_access_site(c.get("site_id"), c.get("client_id"))
        ]

    if not raw_cases:
        return {
            "cases": [],
            "checklist": checklist_docs,
            "doc_pending_counts": {d["id"]: 0 for d in checklist_docs},
            "stats": {
                "active_onboarding": 0,
                "past_joining_pending": 0,
                "avg_progress": 0,
                "verified_ready": 0,
            },
        }

    cand_ids = list({c["candidate_id"] for c in raw_cases if c.get("candidate_id")})
    client_ids = list({c["client_id"] for c in raw_cases if c.get("client_id")})
    site_ids = list({c["site_id"] for c in raw_cases if c.get("site_id")})
    app_ids = list({c["application_id"] for c in raw_cases if c.get("application_id")})
    case_ids = [c["id"] for c in raw_cases]

    cands_map: Dict[str, Dict[str, Any]] = {}
    if cand_ids:
        cands_res = (
            supabase.table("candidates")
            .select("id, first_name, last_name, email, phone")
            .in_("id", cand_ids)
            .execute()
        )
        cands_map = {r["id"]: r for r in (cands_res.data or [])}

    clients_map: Dict[str, str] = {}
    if client_ids:
        cl_res = supabase.table("clients").select("id, name").in_("id", client_ids).execute()
        clients_map = {r["id"]: r["name"] for r in (cl_res.data or [])}

    sites_map: Dict[str, str] = {}
    if site_ids:
        st_res = (
            supabase.table("client_sites")
            .select("id, site_name")
            .in_("id", site_ids)
            .execute()
        )
        sites_map = {r["id"]: r["site_name"] for r in (st_res.data or [])}

    offers_map: Dict[str, Dict[str, Any]] = {}
    if app_ids:
        off_res = (
            supabase.table("offers")
            .select("application_id, designation, joining_date, offer_status")
            .eq("tenant_id", t_id)
            .in_("application_id", app_ids)
            .order("created_at", desc=True)
            .execute()
        )
        for o in off_res.data or []:
            if o["application_id"] not in offers_map:
                offers_map[o["application_id"]] = o

    subs_by_case: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if case_ids:
        subs_res = (
            supabase.table("onboarding_submissions")
            .select("*")
            .eq("tenant_id", t_id)
            .in_("case_id", case_ids)
            .execute()
        )
        for s in subs_res.data or []:
            subs_by_case.setdefault(s["case_id"], {})[s["document_type"]] = s

    today_str = date.today().isoformat()
    enriched: List[Dict[str, Any]] = []

    for c in raw_cases:
        cand = cands_map.get(c.get("candidate_id"), {})
        offer = offers_map.get(c.get("application_id"), {})
        subs_map = subs_by_case.get(c["id"], {})
        progress = _compute_case_progress(checklist_docs, subs_map)

        joining_date = c.get("target_joining_date") or offer.get("joining_date")
        overall_status = c.get("overall_status") or "documents_pending"
        is_past_joining = bool(
            joining_date
            and joining_date < today_str
            and overall_status not in ("verified", "approved")
        )

        cand_name = (
            f"{cand.get('first_name') or ''} {cand.get('last_name') or ''}".strip()
            or "Unknown Candidate"
        )
        pending_doc_ids = [
            d["id"]
            for d in checklist_docs
            if subs_map.get(d["id"], {}).get("status") != "verified"
        ]
        item = {
            "id": c["id"],
            "tenant_id": c["tenant_id"],
            "application_id": c["application_id"],
            "candidate_id": c["candidate_id"],
            "candidate_name": cand_name,
            "candidate_email": cand.get("email") or "",
            "candidate_phone": cand.get("phone") or "",
            "client_id": c["client_id"],
            "client_name": clients_map.get(c["client_id"], "Unknown Client"),
            "site_id": c["site_id"],
            "site_name": sites_map.get(c["site_id"], "Unknown Site"),
            "designation": offer.get("designation") or "Candidate",
            "target_joining_date": joining_date,
            "overall_status": overall_status,
            "is_past_joining": is_past_joining,
            "pending_doc_ids": pending_doc_ids,
            "created_at": c.get("created_at"),
            "updated_at": c.get("updated_at"),
            "completed_at": c.get("completed_at") or (c.get("updated_at") if overall_status == "approved" else None),
            "completed_by": c.get("completed_by"),
            **progress,
        }
        enriched.append(item)

    # Compute KPI stats before search/status filtering (for active tenant view)
    active_cases = [c for c in enriched if c["overall_status"] != "approved"]
    past_joining_pending = sum(1 for c in active_cases if c["is_past_joining"])
    avg_progress = (
        round(sum(c["progress_pct"] for c in enriched) / len(enriched)) if enriched else 0
    )
    verified_ready = sum(
        1 for c in enriched if c["overall_status"] in ("verified", "approved")
    )
    doc_pending_counts = {
        d["id"]: sum(1 for c in enriched if d["id"] in c["pending_doc_ids"])
        for d in checklist_docs
    }

    # Apply UI filters
    filtered = enriched
    if pending_doc_id:
        filtered = [c for c in filtered if pending_doc_id in c["pending_doc_ids"]]
    if status_filter and status_filter != "all":
        filtered = [c for c in filtered if c["overall_status"] == status_filter]
    if past_joining_only:
        filtered = [c for c in filtered if c["is_past_joining"]]
    if search and search.strip():
        q = search.strip().lower()
        filtered = [
            c
            for c in filtered
            if q in (c["candidate_name"] or "").lower()
            or q in (c["candidate_email"] or "").lower()
            or q in (c["candidate_phone"] or "").lower()
            or q in (c["client_name"] or "").lower()
            or q in (c["site_name"] or "").lower()
            or q in (c["designation"] or "").lower()
        ]

    return {
        "cases": filtered,
        "checklist": checklist_docs,
        "doc_pending_counts": doc_pending_counts,
        "stats": {
            "active_onboarding": len(active_cases),
            "past_joining_pending": past_joining_pending,
            "avg_progress": avg_progress,
            "verified_ready": verified_ready,
        },
    }


@router.get("/cases/{case_id}")
def get_onboarding_case_detail(
    case_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    case_res = (
        supabase.table("onboarding_cases")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", case_id)
        .limit(1)
        .execute()
    )
    if not case_res.data:
        raise HTTPException(status_code=404, detail="Onboarding case not found.")
    case_row = case_res.data[0]

    if not user.is_admin and not user.can_access_site(
        case_row.get("site_id"), case_row.get("client_id")
    ):
        raise HTTPException(status_code=403, detail="Access denied for this onboarding case.")

    checklist_docs = _fetch_tenant_checklist(supabase, t_id).get("documents", [])

    cand_res = (
        supabase.table("candidates")
        .select("id, first_name, last_name, email, phone")
        .eq("id", case_row["candidate_id"])
        .limit(1)
        .execute()
    )
    cand = cand_res.data[0] if cand_res.data else {}
    cand_name = (
        f"{cand.get('first_name') or ''} {cand.get('last_name') or ''}".strip()
        or "Unknown Candidate"
    )

    cl_res = (
        supabase.table("clients")
        .select("id, name")
        .eq("id", case_row["client_id"])
        .limit(1)
        .execute()
    )
    client_name = cl_res.data[0]["name"] if cl_res.data else "Unknown Client"

    st_res = (
        supabase.table("client_sites")
        .select("id, site_name")
        .eq("id", case_row["site_id"])
        .limit(1)
        .execute()
    )
    site_name = st_res.data[0]["site_name"] if st_res.data else "Unknown Site"

    off_res = (
        supabase.table("offers")
        .select("id, designation, joining_date, offer_status")
        .eq("tenant_id", t_id)
        .eq("application_id", case_row["application_id"])
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    offer = off_res.data[0] if off_res.data else {}

    subs_res = (
        supabase.table("onboarding_submissions")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("case_id", case_id)
        .execute()
    )
    subs = subs_res.data or []
    subs_by_type = {s["document_type"]: s for s in subs}

    sub_ids = [s["id"] for s in subs]
    latest_review_by_sub: Dict[str, Dict[str, Any]] = {}
    reviewer_names: Dict[str, str] = {}
    if sub_ids:
        rev_res = (
            supabase.table("onboarding_reviews")
            .select("*")
            .eq("tenant_id", t_id)
            .in_("submission_id", sub_ids)
            .order("created_at", desc=True)
            .execute()
        )
        for r in rev_res.data or []:
            if r["submission_id"] not in latest_review_by_sub:
                latest_review_by_sub[r["submission_id"]] = r

        reviewer_ids = list(
            {
                r["reviewer_user_id"]
                for r in latest_review_by_sub.values()
                if r.get("reviewer_user_id")
            }
        )
        if reviewer_ids:
            prof_res = (
                supabase.table("profiles")
                .select("id, full_name, email")
                .in_("id", reviewer_ids)
                .execute()
            )
            for p in prof_res.data or []:
                reviewer_names[p["id"]] = (
                    (p.get("full_name") or "").strip()
                    or (p.get("email") or "").split("@")[0]
                    or "HR Team"
                )

    documents_view: List[Dict[str, Any]] = []
    for doc in checklist_docs:
        sub = subs_by_type.get(doc["id"])
        review = latest_review_by_sub.get(sub["id"]) if sub else None
        storage_url = (sub.get("file_storage_url") or "") if sub else ""
        has_file = bool(
            storage_url and storage_url not in ("manual_verification", "na")
        )
        if sub and storage_url == "na":
            ui_status = "na"
        elif sub and sub.get("status") == "verified":
            ui_status = "done"
        else:
            ui_status = "pending"

        note_text = (sub.get("notes") or "") if sub else ""
        fallback_reviewer_name = (
            reviewer_names.get(review.get("reviewer_user_id"))
            if review and review.get("reviewer_user_id")
            else None
        )
        note_by_name = (
            ((sub.get("note_by_name") if sub else None) or fallback_reviewer_name)
            if note_text
            else None
        )
        note_updated_at = (
            ((sub.get("note_updated_at") or sub.get("updated_at")) if sub else None)
            if note_text
            else None
        )

        documents_view.append(
            {
                "doc_id": doc["id"],
                "name": doc["name"],
                "description": doc.get("description", ""),
                "is_mandatory": doc.get("is_mandatory", True),
                "order": doc.get("order", 0),
                "submission_id": sub["id"] if sub else None,
                "status": sub["status"] if sub else "pending",
                "ui_status": ui_status,
                "notes": note_text,
                "note_by_name": note_by_name,
                "note_updated_at": note_updated_at,
                "has_file": has_file,
                "file_name": (sub.get("file_name") if sub else None)
                or (
                    storage_url.split("/")[-1]
                    if has_file and sub
                    else None
                ),
                "uploaded_at": sub.get("uploaded_at") if sub else None,
                "rejection_reason": (
                    review.get("rejection_reason")
                    if review and review.get("decision") == "rejected"
                    else (sub.get("notes") if sub and sub.get("status") == "rejected" else None)
                ),
            }
        )

    progress = _compute_case_progress(checklist_docs, subs_by_type)

    return {
        "case": {
            "id": case_row["id"],
            "tenant_id": case_row["tenant_id"],
            "application_id": case_row["application_id"],
            "candidate_id": case_row["candidate_id"],
            "candidate_name": cand_name,
            "candidate_email": cand.get("email") or "",
            "candidate_phone": cand.get("phone") or "",
            "client_id": case_row["client_id"],
            "client_name": client_name,
            "site_id": case_row["site_id"],
            "site_name": site_name,
            "designation": offer.get("designation") or "Candidate",
            "target_joining_date": case_row.get("target_joining_date")
            or offer.get("joining_date"),
            "offer_status": offer.get("offer_status") or "accepted",
            "overall_status": case_row.get("overall_status") or "documents_pending",
            **progress,
        },
        "documents": documents_view,
    }


@router.post("/cases/{case_id}/documents/{doc_id}/upload")
async def upload_onboarding_document(
    case_id: str,
    doc_id: str,
    file: UploadFile = File(...),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    case_res = (
        supabase.table("onboarding_cases")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", case_id)
        .limit(1)
        .execute()
    )
    if not case_res.data:
        raise HTTPException(status_code=404, detail="Onboarding case not found.")
    case_row = case_res.data[0]

    if not user.is_admin and not user.can_access_site(
        case_row.get("site_id"), case_row.get("client_id")
    ):
        raise HTTPException(status_code=403, detail="Access denied for this onboarding case.")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File size exceeds 15 MB limit.")

    original_name = (file.filename or f"{doc_id}.pdf").strip()
    ext = original_name.rsplit(".", 1)[-1].lower() if "." in original_name else "pdf"
    ext = re.sub(r"[^a-z0-9]", "", ext) or "pdf"
    storage_path = f"{t_id}/{case_id}/{doc_id}_{uuid.uuid4().hex[:8]}.{ext}"

    _ensure_onboarding_bucket(supabase)
    try:
        supabase.storage.from_(ONBOARDING_STORAGE_BUCKET).upload(
            path=storage_path,
            file=file_bytes,
            file_options={"content-type": file.content_type or "application/octet-stream"},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Storage upload failed: {exc}")

    now_iso = datetime.now(timezone.utc).isoformat()
    existing_sub_res = (
        supabase.table("onboarding_submissions")
        .select("id")
        .eq("tenant_id", t_id)
        .eq("case_id", case_id)
        .eq("document_type", doc_id)
        .limit(1)
        .execute()
    )

    if existing_sub_res.data:
        sub_id = existing_sub_res.data[0]["id"]
        update_payload = {
            "file_storage_url": storage_path,
            "status": "pending",
            "uploaded_at": now_iso,
            "file_name": original_name,
            "notes": None,
            "updated_at": now_iso,
        }
        try:
            supabase.table("onboarding_submissions").update(update_payload).eq("id", sub_id).execute()
        except Exception:
            # Fallback if optional columns from migration 25 aren't applied yet
            supabase.table("onboarding_submissions").update(
                {
                    "file_storage_url": storage_path,
                    "status": "pending",
                    "uploaded_at": now_iso,
                }
            ).eq("id", sub_id).execute()
    else:
        insert_payload = {
            "tenant_id": t_id,
            "case_id": case_id,
            "document_type": doc_id,
            "file_storage_url": storage_path,
            "status": "pending",
            "uploaded_at": now_iso,
            "file_name": original_name,
            "updated_at": now_iso,
        }
        try:
            ins = supabase.table("onboarding_submissions").insert(insert_payload).execute()
        except Exception:
            ins = supabase.table("onboarding_submissions").insert(
                {
                    "tenant_id": t_id,
                    "case_id": case_id,
                    "document_type": doc_id,
                    "file_storage_url": storage_path,
                    "status": "pending",
                    "uploaded_at": now_iso,
                }
            ).execute()
        sub_id = ins.data[0]["id"] if ins.data else None

    if case_row.get("overall_status") == "documents_pending":
        supabase.table("onboarding_cases").update(
            {"overall_status": "under_review", "updated_at": now_iso}
        ).eq("id", case_id).execute()

    return {
        "status": "success",
        "submission_id": sub_id,
        "doc_id": doc_id,
        "file_name": original_name,
    }


@router.get("/submissions/{submission_id}/download")
def download_onboarding_submission(
    submission_id: str,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    t_id = _resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()

    sub_res = (
        supabase.table("onboarding_submissions")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", submission_id)
        .limit(1)
        .execute()
    )
    if not sub_res.data:
        raise HTTPException(status_code=404, detail="Document submission not found.")
    sub = sub_res.data[0]
    storage_path = sub.get("file_storage_url") or ""
    if not storage_path or storage_path == "manual_verification":
        raise HTTPException(status_code=404, detail="No file uploaded for this document.")

    try:
        signed = supabase.storage.from_(ONBOARDING_STORAGE_BUCKET).create_signed_url(
            storage_path, 300
        )
        signed_url = (
            signed.get("signedURL") or signed.get("signedUrl")
            if isinstance(signed, dict)
            else None
        )
        if signed_url:
            return {"signed_url": signed_url, "file_name": sub.get("file_name") or storage_path.split("/")[-1]}
    except Exception:
        pass

    file_bytes = supabase.storage.from_(ONBOARDING_STORAGE_BUCKET).download(storage_path)
    filename = sub.get("file_name") or storage_path.split("/")[-1]
    return Response(
        content=file_bytes,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'inline; filename="{filename}"'},
    )


@router.patch("/cases/{case_id}/documents/{doc_id}/verify")
def verify_onboarding_document(
    case_id: str,
    doc_id: str,
    req: DocumentVerifyRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    if not user.is_admin and not user.has_permission("onboarding:verify") and not user.can_access_module("onboarding"):
        raise HTTPException(status_code=403, detail="Document verification permission required.")

    target_status = (req.status or "").strip().lower()
    if target_status not in VALID_DOC_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid document status '{req.status}'. Allowed: {sorted(VALID_DOC_STATUSES)}",
        )

    t_id = _resolve_tenant_id(user, req.tenant_id or tenant_id)
    supabase = get_supabase()

    case_res = (
        supabase.table("onboarding_cases")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", case_id)
        .limit(1)
        .execute()
    )
    if not case_res.data:
        raise HTTPException(status_code=404, detail="Onboarding case not found.")
    case_row = case_res.data[0]

    if not user.is_admin and not user.can_access_site(
        case_row.get("site_id"), case_row.get("client_id")
    ):
        raise HTTPException(status_code=403, detail="Access denied for this onboarding case.")

    now_iso = datetime.now(timezone.utc).isoformat()
    raw_notes = req.notes if req.notes is not None else req.reason
    notes_val = (raw_notes or "").strip() or None
    actor_name = (user.full_name or user.email.split("@")[0] or "HR Team").strip()

    if target_status == "na":
        db_status = "verified"
        storage_marker = "na"
    elif target_status in ("done", "verified"):
        db_status = "verified"
        storage_marker = "manual_verification"
    elif target_status == "rejected":
        db_status = "rejected"
        storage_marker = "manual_verification"
    else:
        db_status = "pending"
        storage_marker = "manual_verification"

    existing_sub_res = (
        supabase.table("onboarding_submissions")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("case_id", case_id)
        .eq("document_type", doc_id)
        .limit(1)
        .execute()
    )

    if existing_sub_res.data:
        existing_sub = existing_sub_res.data[0]
        sub_id = existing_sub["id"]
        existing_url = existing_sub.get("file_storage_url") or ""
        next_url = (
            "na"
            if target_status == "na"
            else (
                existing_url
                if existing_url and existing_url not in ("manual_verification", "na")
                else "manual_verification"
            )
        )
        update_fields: Dict[str, Any] = {
            "status": db_status,
            "file_storage_url": next_url,
            "notes": notes_val,
            "note_by_name": actor_name if notes_val else None,
            "note_updated_at": now_iso if notes_val else None,
            "updated_at": now_iso,
        }
        try:
            supabase.table("onboarding_submissions").update(update_fields).eq("id", sub_id).execute()
        except Exception:
            fallback_fields = {
                "status": db_status,
                "file_storage_url": next_url,
                "notes": notes_val,
                "updated_at": now_iso,
            }
            try:
                supabase.table("onboarding_submissions").update(fallback_fields).eq("id", sub_id).execute()
            except Exception:
                supabase.table("onboarding_submissions").update(
                    {"status": db_status, "file_storage_url": next_url}
                ).eq("id", sub_id).execute()
    else:
        insert_fields: Dict[str, Any] = {
            "tenant_id": t_id,
            "case_id": case_id,
            "document_type": doc_id,
            "file_storage_url": storage_marker,
            "status": db_status,
            "notes": notes_val,
            "note_by_name": actor_name if notes_val else None,
            "note_updated_at": now_iso if notes_val else None,
            "uploaded_at": now_iso,
            "updated_at": now_iso,
        }
        try:
            ins = supabase.table("onboarding_submissions").insert(insert_fields).execute()
        except Exception:
            fallback_insert = {
                "tenant_id": t_id,
                "case_id": case_id,
                "document_type": doc_id,
                "file_storage_url": storage_marker,
                "status": db_status,
                "notes": notes_val,
                "uploaded_at": now_iso,
                "updated_at": now_iso,
            }
            try:
                ins = supabase.table("onboarding_submissions").insert(fallback_insert).execute()
            except Exception:
                ins = supabase.table("onboarding_submissions").insert(
                    {
                        "tenant_id": t_id,
                        "case_id": case_id,
                        "document_type": doc_id,
                        "file_storage_url": storage_marker,
                        "status": db_status,
                        "uploaded_at": now_iso,
                    }
                ).execute()
        sub_id = ins.data[0]["id"] if ins.data else None

    if sub_id and db_status in ("verified", "rejected"):
        supabase.table("onboarding_reviews").insert(
            {
                "tenant_id": t_id,
                "submission_id": sub_id,
                "reviewer_user_id": _actor_id(user),
                "decision": "approved" if db_status == "verified" else "rejected",
                "rejection_reason": notes_val if db_status == "rejected" else None,
            }
        ).execute()

    # Recompute overall case status
    checklist_docs = _fetch_tenant_checklist(supabase, t_id).get("documents", [])
    all_subs = (
        supabase.table("onboarding_submissions")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("case_id", case_id)
        .execute()
    ).data or []
    new_case_status = _recompute_case_overall_status(
        supabase,
        case_id,
        checklist_docs,
        all_subs,
        case_row.get("overall_status", "documents_pending"),
    )

    return {
        "status": "success",
        "doc_id": doc_id,
        "doc_status": target_status,
        "overall_status": new_case_status,
    }


def _resolve_client_code_initial(supabase, t_id: str, client_id: Optional[str]) -> str:
    """Resolve short client credential initial (e.g. 'R' for Reliance, 'J' for JLL)."""
    if not client_id:
        return "X"
    try:
        res = (
            supabase.table("clients")
            .select("code, name")
            .eq("tenant_id", t_id)
            .eq("id", client_id)
            .limit(1)
            .execute()
        )
        if res.data:
            raw = (res.data[0].get("code") or res.data[0].get("name") or "").strip().upper()
            m = re.search(r"[A-Z0-9]", raw)
            if m:
                return m.group(0)
    except Exception:
        pass
    return "X"


def _generate_next_atbiz_code(supabase, t_id: str, client_id: Optional[str] = None) -> str:
    """Generate next sequential employee code in format AB/<CLIENT_CRED>/<00001> (e.g. AB/R/00001)."""
    prefix = _resolve_client_code_initial(supabase, t_id, client_id)
    res = (
        supabase.table("employees")
        .select("employee_code")
        .eq("tenant_id", t_id)
        .execute()
    )
    max_num = 0
    pattern = re.compile(rf"^AB/{re.escape(prefix)}/(\d+)$")
    for row in res.data or []:
        code = (row.get("employee_code") or "").strip().upper()
        match = pattern.match(code)
        if match:
            num = int(match.group(1))
            if num > max_num:
                max_num = num
    return f"AB/{prefix}/{max_num + 1:05d}"


def _resolve_offer_site_address(offer_row: Dict[str, Any], site_row: Dict[str, Any]) -> str:
    """Resolve work site address from offer letter breakup._site_address, falling back to client_sites."""
    breakup = offer_row.get("salary_breakup") if isinstance(offer_row, dict) else None
    if isinstance(breakup, dict):
        offer_site_addr = (breakup.get("_site_address") or "").strip()
        if offer_site_addr:
            return offer_site_addr

    if isinstance(site_row, dict):
        parts = [
            (site_row.get("address") or "").strip(),
            (site_row.get("city") or "").strip(),
            (site_row.get("state") or "").strip(),
        ]
        joined = ", ".join(p for p in parts if p)
        if joined:
            return joined
        site_name = (site_row.get("site_name") or "").strip()
        if site_name:
            return site_name

    return ""


def _provision_employee_from_onboarding_case(
    supabase,
    t_id: str,
    case_row: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Idempotently create an employee record with a unique ATBIZ-XXXX code,
    create an active site assignment using the offer letter's site address,
    and move the application stage to 'joined'.
    """
    cand_id = case_row.get("candidate_id")
    app_id = case_row.get("application_id")
    client_id = case_row.get("client_id")
    site_id = case_row.get("site_id")
    case_id = case_row.get("id")

    if not cand_id:
        raise HTTPException(status_code=400, detail="Onboarding case is missing candidate_id.")

    cand_res = (
        supabase.table("candidates")
        .select("id, first_name, last_name, email, phone")
        .eq("id", cand_id)
        .limit(1)
        .execute()
    )
    cand = cand_res.data[0] if cand_res.data else {}

    offer_row: Dict[str, Any] = {}
    if app_id:
        off_res = (
            supabase.table("offers")
            .select("id, designation, joining_date, salary_breakup, gross_salary_monthly, ctc_annual")
            .eq("tenant_id", t_id)
            .eq("application_id", app_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        offer_row = off_res.data[0] if off_res.data else {}

    site_row: Dict[str, Any] = {}
    if site_id:
        st_res = (
            supabase.table("client_sites")
            .select("id, site_name, address, city, state")
            .eq("id", site_id)
            .limit(1)
            .execute()
        )
        site_row = st_res.data[0] if st_res.data else {}

    site_address = _resolve_offer_site_address(offer_row, site_row)
    joining_date = (
        case_row.get("target_joining_date")
        or offer_row.get("joining_date")
        or date.today().isoformat()
    )
    designation = (offer_row.get("designation") or "").strip() or "Employee"

    # Check if employee already exists for this candidate
    existing_res = (
        supabase.table("employees")
        .select("id, employee_code")
        .eq("tenant_id", t_id)
        .eq("candidate_id", cand_id)
        .limit(1)
        .execute()
    )
    if existing_res.data:
        emp_id = existing_res.data[0]["id"]
        emp_code = existing_res.data[0]["employee_code"]
    else:
        emp_id = None
        emp_code = None
        last_exc: Optional[Exception] = None
        for _ in range(5):
            candidate_code = _generate_next_atbiz_code(supabase, t_id, client_id)
            emp_payload: Dict[str, Any] = {
                "tenant_id": t_id,
                "candidate_id": cand_id,
                "onboarding_case_id": case_id,
                "employee_code": candidate_code,
                "first_name": (cand.get("first_name") or "").strip() or "Employee",
                "last_name": (cand.get("last_name") or "").strip() or None,
                "email": (cand.get("email") or "").strip() or None,
                "phone": (cand.get("phone") or "").strip() or "N/A",
                "date_of_joining": joining_date,
                "gross_salary_monthly": offer_row.get("gross_salary_monthly"),
                "ctc_annual": offer_row.get("ctc_annual"),
                "status": "active",
            }
            try:
                ins_res = supabase.table("employees").insert(emp_payload).execute()
                if ins_res.data:
                    emp_id = ins_res.data[0]["id"]
                    emp_code = ins_res.data[0]["employee_code"]
                    break
            except Exception as exc:
                last_exc = exc
                err_msg = str(exc).lower()
                if "uq_employees_code" in err_msg or "duplicate key" in err_msg:
                    continue
                if ("onboarding_case_id" in err_msg or "gross_salary_monthly" in err_msg or "ctc_annual" in err_msg) and ("pgrst204" in err_msg or "column" in err_msg):
                    drop_keys = set()
                    if "onboarding_case_id" in err_msg:
                        drop_keys.add("onboarding_case_id")
                    if "gross_salary_monthly" in err_msg or "ctc_annual" in err_msg:
                        drop_keys.update({"gross_salary_monthly", "ctc_annual"})
                    fallback_emp = {k: v for k, v in emp_payload.items() if k not in drop_keys}
                    try:
                        ins_res = supabase.table("employees").insert(fallback_emp).execute()
                        if ins_res.data:
                            emp_id = ins_res.data[0]["id"]
                            emp_code = ins_res.data[0]["employee_code"]
                            break
                    except Exception as fb_exc:
                        exc = fb_exc
                        err_msg = str(fb_exc).lower()
                if "date_of_birth" in err_msg and "not-null" in err_msg:
                    raise HTTPException(
                        status_code=500,
                        detail=(
                            "Database migration 26_employees_atbiz_code_and_site_address.sql "
                            "must be applied in Supabase (employees.date_of_birth is still NOT NULL)."
                        ),
                    )
                raise HTTPException(
                    status_code=500,
                    detail=f"Failed to create employee record: {exc}",
                )
        if not emp_id or not emp_code:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to assign unique ATBiZ employee code: {last_exc}",
            )

    # Ensure active site assignment exists
    if client_id and site_id:
        auto_floor_id: Optional[str] = None
        auto_attendance_site_id: Optional[str] = offer_row.get("attendance_site_id") or None
        auto_position_id: Optional[str] = offer_row.get("position_id") or None
        if site_address:
            from app.services.attendance_service import ensure_attendance_site_for_offer_address
            from app.services.site_master_service import find_or_create_attendance_site_for_address
            auto_floor_id = ensure_attendance_site_for_offer_address(
                supabase, t_id, client_id, site_id, site_address
            )
            if not auto_attendance_site_id:
                auto_attendance_site_id = find_or_create_attendance_site_for_address(
                    supabase, t_id, client_id, site_id, site_address
                )
        if not auto_position_id and designation:
            from app.services.shift_rules_service import find_or_create_position_for_designation
            auto_position_id = find_or_create_position_for_designation(
                supabase, t_id, client_id, designation
            )
        try:
            assign_res = (
                supabase.table("employee_assignments")
                .select("id")
                .eq("tenant_id", t_id)
                .eq("employee_id", emp_id)
                .eq("status", "active")
                .limit(1)
                .execute()
            )
            if not assign_res.data:
                assign_payload: Dict[str, Any] = {
                    "tenant_id": t_id,
                    "employee_id": emp_id,
                    "client_id": client_id,
                    "site_id": site_id,
                    "designation": designation,
                    "start_date": joining_date,
                    "site_address": site_address or None,
                    "status": "active",
                }
                if auto_floor_id:
                    assign_payload["floor_id"] = auto_floor_id
                if auto_attendance_site_id:
                    assign_payload["attendance_site_id"] = auto_attendance_site_id
                if auto_position_id:
                    assign_payload["position_id"] = auto_position_id
                try:
                    supabase.table("employee_assignments").insert(assign_payload).execute()
                except Exception as exc:
                    err_msg = str(exc).lower()
                    if ("site_address" in err_msg or "floor_id" in err_msg or "attendance_site_id" in err_msg) and ("pgrst204" in err_msg or "column" in err_msg):
                        fallback_assign = {
                            k: v for k, v in assign_payload.items()
                            if k not in ("site_address", "floor_id", "attendance_site_id")
                        }
                        supabase.table("employee_assignments").insert(fallback_assign).execute()
                    else:
                        raise
            elif site_address:
                try:
                    upd_assign: Dict[str, Any] = {"site_address": site_address}
                    if auto_floor_id:
                        upd_assign["floor_id"] = auto_floor_id
                    if auto_attendance_site_id:
                        upd_assign["attendance_site_id"] = auto_attendance_site_id
                    if auto_position_id:
                        upd_assign["position_id"] = auto_position_id
                    supabase.table("employee_assignments").update(
                        upd_assign
                    ).eq("id", assign_res.data[0]["id"]).execute()
                except Exception as exc:
                    err_msg = str(exc).lower()
                    if not (("site_address" in err_msg or "floor_id" in err_msg or "attendance_site_id" in err_msg) and ("pgrst204" in err_msg or "column" in err_msg)):
                        raise
            try:
                from app.services.monthly_grid_service import emit_and_process_employee_onboarded
                emit_and_process_employee_onboarded(
                    supabase=supabase,
                    tenant_id=t_id,
                    onboarding_case_id=case_id,
                    employee_id=emp_id,
                    client_id=client_id,
                    state_site_id=site_id,
                    attendance_site_id=auto_attendance_site_id,
                    start_date=joining_date,
                    designation=designation,
                    site_address=site_address or None,
                )
            except Exception:
                pass
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to assign employee site: {exc}",
            )

    if app_id:
        try:
            supabase.table("applications").update(
                {"stage": "joined", "updated_at": datetime.now(timezone.utc).isoformat()}
            ).eq("id", app_id).eq("tenant_id", t_id).execute()
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"Failed to update application stage to joined: {exc}",
            )

    return {
        "employee_id": emp_id,
        "employee_code": emp_code,
        "site_address": site_address,
    }


@router.patch("/cases/{case_id}/status")
def update_onboarding_case_status(
    case_id: str,
    req: CaseStatusUpdateRequest,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    _require_onboarding_access(user)
    target = (req.overall_status or "").strip().lower()
    if target not in VALID_CASE_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status '{req.overall_status}'. Allowed: {sorted(VALID_CASE_STATUSES)}",
        )

    t_id = _resolve_tenant_id(user, req.tenant_id or tenant_id)
    supabase = get_supabase()

    case_res = (
        supabase.table("onboarding_cases")
        .select("*")
        .eq("tenant_id", t_id)
        .eq("id", case_id)
        .limit(1)
        .execute()
    )
    if not case_res.data:
        raise HTTPException(status_code=404, detail="Onboarding case not found.")

    case_row = case_res.data[0]
    resp: Dict[str, Any] = {
        "status": "success",
        "case_id": case_id,
        "overall_status": target,
    }
    if target == "approved":
        emp_info = _provision_employee_from_onboarding_case(supabase, t_id, case_row)
        resp.update(emp_info)

    now_iso = datetime.now(timezone.utc).isoformat()
    update_fields: Dict[str, Any] = {"overall_status": target, "updated_at": now_iso}
    if target == "approved":
        update_fields["completed_at"] = now_iso
        update_fields["completed_by"] = _actor_id(user)
        resp["completed_at"] = now_iso
        resp["completed_by"] = update_fields["completed_by"]

    try:
        supabase.table("onboarding_cases").update(update_fields).eq("id", case_id).execute()
    except Exception as upd_err:
        if "completed_at" in str(upd_err) or "completed_by" in str(upd_err):
            supabase.table("onboarding_cases").update(
                {"overall_status": target, "updated_at": now_iso}
            ).eq("id", case_id).execute()
        else:
            raise

    return resp
