from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Header, Query, status, Response
from fastapi.security import HTTPAuthorizationCredentials
from typing import List, Optional
from pydantic import BaseModel, Field

from app.dependencies.auth import AuthUser, bearer_scheme, get_current_user
from app.config import settings
from app.services.analytics_sync_service import analytics_sync_service
from app.services.report_builder import render_report_pdf
from app.services.screening_service import screening_service

router = APIRouter(prefix="/api/screening", tags=["AI Screening"])

_LOCAL_AUTH_FALLBACK_ID = "00000000-0000-0000-0000-000000000001"


def require_screening_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    authorization: Optional[str] = Header(None),
    current_user: AuthUser = Depends(get_current_user),
) -> AuthUser:
    """
    Requires a real, non-empty Bearer JWT, valid tenant assignment (or developer),
    and screening-module access without modifying shared get_current_user.
    """
    has_credentials = bool(
        credentials and credentials.scheme.lower() == "bearer" and credentials.credentials.strip()
    )
    has_header = bool(
        authorization and authorization.startswith("Bearer ") and authorization[7:].strip()
    )
    if not has_credentials and not has_header:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: Bearer token missing",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if current_user.id == _LOCAL_AUTH_FALLBACK_ID:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required: Valid user session required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not current_user.tenant_id and not current_user.is_developer:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: User is not assigned to a tenant",
        )
    if not (
        current_user.is_admin
        or current_user.can_access_module("resume_desk")
        or current_user.can_access_module("pipeline")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Screening module permission required",
        )
    return current_user


def require_screening_admin(
    current_user: AuthUser = Depends(require_screening_user),
) -> AuthUser:
    """Requires an authenticated administrator (or developer) for administrative sync/backfill."""
    if not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: Administrator privileges required for analytics sync",
        )
    return current_user


def _resolve_screening_tenant_id(user: AuthUser) -> str:
    if user.tenant_id:
        return user.tenant_id
    if user.is_developer:
        return settings.DEFAULT_TENANT_ID
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Access denied: User is not assigned to a tenant",
    )


class TriggerScreeningRequest(BaseModel):
    application_ids: List[str] = Field(
        ...,
        min_length=1,
        description="List of application UUIDs to trigger screening for"
    )
    force_rescreen: bool = Field(
        default=False,
        description="Whether to allow re-screening of previously completed applications"
    )


class AnalyticsSyncRequest(BaseModel):
    application_id: Optional[str] = Field(
        default=None,
        description="Optional application UUID to refresh report for"
    )
    lookback_days: int = Field(
        default=1,
        ge=1,
        le=30,
        description="Number of days to sync (1-30)"
    )
    resume: bool = Field(
        default=True,
        description="Whether to resume an interrupted backfill window"
    )


class ExportCohortCsvRequest(BaseModel):
    cohort_id: Optional[str] = Field(
        default=None,
        description="Existing screening cohort UUID to export CSV for"
    )
    application_ids: Optional[List[str]] = Field(
        default=None,
        description="List of application UUIDs to queue and generate CSV for"
    )
    force_rescreen: bool = Field(
        default=False,
        description="Whether to allow re-screening of completed applications if application_ids provided"
    )


@router.post("/trigger", status_code=status.HTTP_200_OK)
async def trigger_screening(
    request: TriggerScreeningRequest,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Triggers outbound AI screening for selected candidate applications.
    Accepts application_ids only. Validates tenant access, Indian phone numbers,
    and authoritative job context before streaming to Sarvam.
    """
    if not request.application_ids:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="application_ids list cannot be empty"
        )

    result = await screening_service.trigger_screening_batch(
        application_ids=request.application_ids,
        force_rescreen=request.force_rescreen,
        auth_user=current_user
    )
    return result


@router.get("/applications/{application_id}/status")
def get_application_screening_status(
    application_id: str,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Returns the real-time AI screening status, latest assessment, and cycle history
    for a given recruitment application.
    """
    return screening_service.get_application_screening_summary(
        application_id=application_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        auth_user=current_user,
    )


@router.get("/candidates/{candidate_id}/report")
def get_candidate_screening_report(
    candidate_id: str,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Returns the real-time AI screening report, transcript, call interaction,
    and voice recording for a given candidate.
    """
    return screening_service.get_candidate_screening_summary(
        candidate_id=candidate_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        auth_user=current_user,
    )


@router.get("/applications/{application_id}/interactions")
def get_application_call_interactions(
    application_id: str,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Returns all telephony attempts and interaction events across all screening cycles
    for a given recruitment application.
    """
    interactions = screening_service.get_application_call_interactions(
        application_id=application_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        auth_user=current_user,
    )
    return {"application_id": application_id, "interactions": interactions}


def _get_or_build_application_report(application_id: str, current_user: AuthUser) -> dict:
    tenant_id = _resolve_screening_tenant_id(current_user)
    # Enforce existing application/site access checks
    screening_service.get_application_screening_summary(
        application_id=application_id,
        tenant_id=tenant_id,
        auth_user=current_user,
    )
    sr_res = (
        analytics_sync_service.supabase.table("screening_results")
        .select("report_status, report_generated_at, report_data, report_error")
        .eq("tenant_id", tenant_id)
        .eq("application_id", application_id)
        .order("created_at", desc=True)
        .limit(1)
        .execute()
    )
    row = sr_res.data[0] if sr_res.data else None
    if not row or row.get("report_status") in (None, "not_generated") or not row.get("report_data"):
        row = analytics_sync_service.build_report_for_application(
            tenant_id=tenant_id,
            application_id=application_id,
        )
    return {
        "application_id": application_id,
        "report_status": row.get("report_status") or "not_generated",
        "report_generated_at": row.get("report_generated_at"),
        "report_data": row.get("report_data"),
        "report_error": row.get("report_error"),
    }


@router.get("/applications/{application_id}/report")
def get_application_generated_report(
    application_id: str,
    current_user: AuthUser = Depends(require_screening_user),
):
    """
    Returns the read-only individual candidate screening report (latest completed attempt)
    without match_score.
    """
    return _get_or_build_application_report(application_id=application_id, current_user=current_user)


@router.get("/applications/{application_id}/report/pdf")
def download_application_report_pdf(
    application_id: str,
    current_user: AuthUser = Depends(require_screening_user),
):
    """
    Downloads the compact 1-1.5 A4 page PDF rendered from the validated report_data.
    """
    report_payload = _get_or_build_application_report(application_id=application_id, current_user=current_user)
    report_data = report_payload.get("report_data")
    if not report_data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Screening report is not available for this application yet",
        )
    pdf_bytes = render_report_pdf(report_data)
    raw_name = ((report_data.get("candidate") or {}).get("name") or "Candidate").strip()
    safe_name = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in raw_name).strip("_") or "Candidate"
    filename = f"{safe_name}_Screening_Report.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/analytics/sync")
async def trigger_analytics_sync(
    request: AnalyticsSyncRequest,
    current_user: AuthUser = Depends(require_screening_admin),
):
    """
    Manually triggers tenant-scoped Sarvam Analytics synchronization and report generation
    using existing authentication and tenant isolation.
    """
    tenant_id = _resolve_screening_tenant_id(current_user)
    if request.application_id:
        screening_service.get_application_screening_summary(
            application_id=request.application_id,
            tenant_id=tenant_id,
            auth_user=current_user,
        )
    sync_summary = await analytics_sync_service.sync_window(
        tenant_id=tenant_id,
        lookback_days=request.lookback_days,
        resume=request.resume,
    )
    if request.application_id:
        report_res = analytics_sync_service.build_report_for_application(
            tenant_id=tenant_id,
            application_id=request.application_id,
        )
        sync_summary["report_status"] = report_res.get("report_status")
    return sync_summary


@router.post("/reports/backfill-webhooks")
def backfill_reports_from_webhooks(
    force_regenerate: bool = False,
    current_user: AuthUser = Depends(require_screening_admin),
):
    """
    Backfills screening reports directly from existing stored webhook/interaction
    records for the authenticated tenant without making outbound calls.
    """
    tenant_id = _resolve_screening_tenant_id(current_user)
    return analytics_sync_service.backfill_reports_from_stored_webhooks(
        tenant_id=tenant_id,
        force_regenerate=force_regenerate,
    )


@router.get("/cohorts/{cohort_id}/status")
async def get_cohort_status(
    cohort_id: str,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Polls real-time cohort ingestion status from Sarvam Voice Agent Campaign.
    Syncs terminal status (completed, failed) and rejected record summaries to Supabase.
    """
    return await screening_service.get_cohort_status(
        cohort_id=cohort_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        auth_user=current_user,
    )


@router.get("/cohorts/{cohort_id}/csv")
def download_cohort_csv(
    cohort_id: str,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Downloads the RFC 4180 compliant CSV for an existing screening cohort.
    """
    csv_data = screening_service.get_cohort_csv(
        cohort_id=cohort_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        auth_user=current_user,
    )
    return Response(
        content=csv_data["csv_content"],
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{csv_data["csv_filename"]}"'}
    )


@router.post("/cohorts/export-csv")
async def export_cohort_csv(
    request: ExportCohortCsvRequest,
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Exports or generates a downloadable RFC 4180 compliant CSV.
    If cohort_id is provided, exports the existing cohort CSV.
    If application_ids are provided, queues the screening cycles and returns the generated CSV.
    """
    if request.cohort_id:
        return screening_service.get_cohort_csv(
            cohort_id=request.cohort_id,
            tenant_id=_resolve_screening_tenant_id(current_user),
            auth_user=current_user,
        )
    elif request.application_ids:
        return await screening_service.trigger_screening_batch(
            application_ids=request.application_ids,
            force_rescreen=request.force_rescreen,
            auth_user=current_user
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Either cohort_id or application_ids must be provided"
        )


@router.get("/cohorts/stuck")
async def get_stuck_cohorts_and_cycles(
    stale_minutes: int = 10,
    current_user: AuthUser = Depends(require_screening_admin),
):
    """
    Read-only administrative visibility into stale QUEUED cycles,
    RECONCILIATION_PENDING cycles, and failed dispatches.
    """
    return await screening_service.get_stuck_cycles_summary(
        tenant_id=_resolve_screening_tenant_id(current_user),
        stale_minutes=max(1, min(stale_minutes, 1440)),
    )


@router.post("/cohorts/reconcile-pending")
async def reconcile_pending_cohorts(
    stale_minutes: int = 10,
    current_user: AuthUser = Depends(require_screening_admin),
):
    """
    Safely recovers stale QUEUED and RECONCILIATION_PENDING screening cycles
    by checking whether the screening cohort was actually registered.
    """
    return await screening_service.reconcile_stale_cycles(
        tenant_id=_resolve_screening_tenant_id(current_user),
        stale_minutes=max(1, min(stale_minutes, 1440)),
    )


@router.post("/cohorts/{cohort_id}/cancel")
def cancel_screening_cohort(
    cohort_id: str,
    reason: Optional[str] = "Abandoned before upload",
    current_user: AuthUser = Depends(require_screening_user)
):
    """
    Safely cancels an un-uploaded screening cohort and its queued cycles.
    Never cancels cycles that are already IN_PROGRESS, COMPLETED, or FAILED.
    """
    return screening_service.cancel_screening_cohort(
        cohort_id=cohort_id,
        tenant_id=_resolve_screening_tenant_id(current_user),
        reason=reason,
        auth_user=current_user,
    )


@router.get("/webhooks/sarvam", status_code=status.HTTP_200_OK)
def sarvam_webhook_health():
    """
    Health-check endpoint for the Sarvam webhook receiver.
    Returns HTTP 200 without invoking webhook processing or database writes.
    """
    return {"status": "ok", "service": "sarvam-webhook"}


@router.post("/webhooks/sarvam")
@router.post("/webhooks/sarvam/", include_in_schema=False)
async def sarvam_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    token: Optional[str] = Query(None, alias="token"),
    sarvam_signature: Optional[str] = Header(None, alias="Sarvam-Signature"),
    sarvam_timestamp: Optional[str] = Header(None, alias="Sarvam-Timestamp"),
    x_webhook_secret: Optional[str] = Header(None, alias="X-Webhook-Secret")
):
    """
    Inbound webhook receiver for Sarvam AI Voice Agent call events.
    Enforces authentication according to SARVAM_WEBHOOK_AUTH_MODE ('signed' or 'inline_token').
    Fails closed (401).
    """
    raw_body = await request.body()
    return await screening_service.process_sarvam_webhook(
        raw_body=raw_body,
        sarvam_signature=sarvam_signature,
        sarvam_timestamp=sarvam_timestamp,
        webhook_secret_header=x_webhook_secret,
        inline_token=token,
        background_tasks=background_tasks,
    )
