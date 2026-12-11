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


def _fetch_tenant_checklist(supabase, t_id: str) -> Dict[str, Any]:
    res = (
        supabase.table("tenant_onboarding_document_checklists")
        .select("id, tenant_id, documents, updated_at")
        .eq("tenant_id", t_id)
        .limit(1)
        .execute()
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
    supabase = get_supabase()

    normalized_docs = _normalize_checklist_documents(req.documents)
    now_iso = datetime.now(timezone.utc).isoformat()

    payload: Dict[str, Any] = {
        "tenant_id": t_id,
        "documents": normalized_docs,
        "updated_by": _actor_id(user),
        "updated_at": now_iso,
    }

    res = (
        supabase.table("tenant_onboarding_document_checklists")
        .upsert(payload, on_conflict="tenant_id")
        .execute()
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
                "notes": (sub.get("notes") or "") if sub else "",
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
            "updated_at": now_iso,
        }
        try:
            supabase.table("onboarding_submissions").update(update_fields).eq("id", sub_id).execute()
        except Exception:
            supabase.table("onboarding_submissions").update(
                {"status": db_status, "file_storage_url": next_url}
            ).eq("id", sub_id).execute()
    else:
        try:
            ins = supabase.table("onboarding_submissions").insert(
                {
                    "tenant_id": t_id,
                    "case_id": case_id,
                    "document_type": doc_id,
                    "file_storage_url": storage_marker,
                    "status": db_status,
                    "notes": notes_val,
                    "uploaded_at": now_iso,
                    "updated_at": now_iso,
                }
            ).execute()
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

    supabase.table("onboarding_cases").update(
        {"overall_status": target, "updated_at": datetime.now(timezone.utc).isoformat()}
    ).eq("id", case_id).execute()

    return {"status": "success", "case_id": case_id, "overall_status": target}
