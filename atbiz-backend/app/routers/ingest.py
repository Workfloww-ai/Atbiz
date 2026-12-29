import hmac
import os
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, UploadFile, File, Form
from typing import Optional
from datetime import datetime
from app.services.ingestion_service import IngestionService
from app.services.scheduler import scheduler
from app.config import settings
from app.database import get_supabase
from app.dependencies.auth import AuthUser, get_current_user, require_admin, require_developer, resolve_tenant_id

router = APIRouter(prefix="/api/ingest", tags=["Ingest"])


def _resolve_authorized_drive_root(
    supabase,
    t_id: str,
    user: AuthUser,
    requested_root_folder_id: Optional[str],
) -> str:
    """Resolve the destination tenant's configured Drive root and reject unauthorized or unconfigured roots."""
    tenant_settings: dict = {}
    try:
        t_res = supabase.table("tenants").select("settings").eq("id", t_id).execute()
        if t_res.data:
            tenant_settings = t_res.data[0].get("settings") or {}
    except Exception:
        tenant_settings = {}

    configured_root = (tenant_settings.get("drive_root_folder_id") or "").strip() or None
    if not configured_root and t_id == settings.DEFAULT_TENANT_ID:
        configured_root = (settings.GOOGLE_DRIVE_ROOT_FOLDER_ID or "").strip() or None

    requested = (requested_root_folder_id or "").strip() or None
    if requested:
        if user.is_developer or (configured_root and requested == configured_root):
            return requested
        raise HTTPException(
            status_code=403,
            detail="Access denied: root_folder_id override requires developer privileges.",
        )

    if not configured_root:
        raise HTTPException(
            status_code=400,
            detail="No Google Drive root folder is configured for this tenant.",
        )
    return configured_root

@router.get("/status")
def get_sync_status(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """
    Returns sync status, last updated timestamp, countdown to next 6-hour sync,
    and total candidates in database.
    """
    t_id = resolve_tenant_id(user, tenant_id)
    status = {
        "is_scheduler_active": scheduler.is_running,
        "sync_interval_hours": 3,
        "last_synced_at": None,
        "next_scheduled_sync": None,
        "seconds_until_next_sync": None,
        "last_sync_stats": {},
        "is_syncing": False,
    }

    # Query live candidate count, duplicates count, and tenant-scoped sync_runs
    try:
        sb = get_supabase()
        total_unique = 0
        duplicate_files_count = 0
        candidates_with_duplicates = 0
        latest_cand_time = None

        used_rpc = False
        try:
            cnt_res = sb.rpc("get_ingest_candidate_counts", {"p_tenant_id": t_id}).execute()
            if isinstance(cnt_res.data, dict):
                total_unique = int(cnt_res.data.get("total_candidates") or 0)
                duplicate_files_count = int(cnt_res.data.get("duplicate_files_count") or 0)
                candidates_with_duplicates = int(cnt_res.data.get("candidates_with_duplicates") or 0)
                latest_cand_time = cnt_res.data.get("latest_created_at")
                used_rpc = True
        except Exception:
            used_rpc = False

        if not used_rpc:
            res = sb.table("candidates").select("id, created_at, extracted_attributes", count="exact").eq("tenant_id", t_id).order("created_at", desc=True).execute()
            cands_data = res.data or []
            total_unique = res.count if res.count is not None else len(cands_data)
            latest_cand_time = cands_data[0].get("created_at") if cands_data else None

            for c in cands_data:
                attrs = c.get("extracted_attributes") or {}
                dup_files = attrs.get("duplicate_files") or []
                flags = attrs.get("flags") or []
                if dup_files:
                    duplicate_files_count += len(dup_files)
                    candidates_with_duplicates += 1
                elif "duplicate_resume_uploaded" in flags:
                    duplicate_files_count += 1
                    candidates_with_duplicates += 1

        latest_completed = None
        try:
            runs_res = sb.table("sync_runs")\
                .select("status, completed_at, started_at, total_scanned, newly_ingested, skipped_duplicates, renamed_in_drive, unchanged_files, errors")\
                .eq("tenant_id", t_id)\
                .order("started_at", desc=True)\
                .limit(5)\
                .execute()
            runs_data = runs_res.data or []
            status["is_syncing"] = any(r.get("status") == "running" for r in runs_data)
            latest_completed = next((r for r in runs_data if r.get("status") == "completed" and r.get("completed_at")), None)
            if latest_completed:
                status["last_synced_at"] = latest_completed["completed_at"]
                status["last_sync_stats"] = {
                    "total_scanned": latest_completed.get("total_scanned") or 0,
                    "newly_ingested": latest_completed.get("newly_ingested") or 0,
                    "skipped_duplicates": latest_completed.get("skipped_duplicates") or 0,
                    "renamed_in_drive": latest_completed.get("renamed_in_drive") or 0,
                    "unchanged_files": latest_completed.get("unchanged_files") or 0,
                }
        except Exception:
            pass

        total_scanned = (
            latest_completed.get("total_scanned")
            if latest_completed and latest_completed.get("total_scanned")
            else (total_unique + duplicate_files_count)
        )
        # Duplicate resumes are the extra copies uploaded beyond unique candidate identities
        duplicates_count = duplicate_files_count if duplicate_files_count > 0 else max(0, total_scanned - total_unique)

        status["total_candidates"] = total_unique
        status["total_scanned"] = total_scanned
        status["total_duplicates"] = duplicates_count
        status["candidates_with_duplicates"] = candidates_with_duplicates
        status["last_synced_resumes_count"] = total_scanned

        if not status["last_synced_at"] and latest_cand_time:
            status["last_synced_at"] = latest_cand_time

        if status["last_synced_at"]:
            try:
                from datetime import timedelta
                dt = datetime.fromisoformat(str(status["last_synced_at"]).replace("Z", "+00:00"))
                next_dt = dt + timedelta(hours=3)
                status["next_scheduled_sync"] = next_dt.isoformat()
                now = datetime.now(dt.tzinfo)
                status["seconds_until_next_sync"] = max(0, int((next_dt - now).total_seconds()))
            except Exception:
                pass
    except Exception as e:
        print(f"Error fetching sync status: {e}")
        status["total_candidates"] = 0
        status["total_scanned"] = 0
        status["total_duplicates"] = 0
        status["candidates_with_duplicates"] = 0
        status["last_synced_resumes_count"] = 0

    return status

@router.post("/sync")
def trigger_sync(
    background_tasks: BackgroundTasks,
    root_folder_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    force: bool = False,
    force_full: bool = False,
    force_reprocess: bool = False,
    user: AuthUser = Depends(get_current_user),
):
    """
    Manually trigger Google Drive resume sync in the background.
    Uses delta sync (changes since last sync's page_token) when available,
    falling back to a full crawl on first run or when force_full=True.
    Returns HTTP 409 Conflict if another sync is already active for this tenant.
    Pass force=True to unlock/expire any stuck sync run.
    """
    t_id = resolve_tenant_id(user, tenant_id)
    effective_root_folder_id = _resolve_authorized_drive_root(get_supabase(), t_id, user, root_folder_id)
    stale_mins = 0 if force else 10
    run_id = scheduler._acquire_db_lock(tenant_id=t_id, triggered_by="manual", stale_minutes=stale_mins)
    if not run_id:
        raise HTTPException(
            status_code=409,
            detail="A sync is already active for this tenant. Please wait for it to complete."
        )

    def run_worker():
        import threading

        service = IngestionService(tenant_id=t_id)
        scheduler.current_run_id = run_id
        stats = {}
        sync_status = "completed"
        stop_heartbeat = threading.Event()

        def heartbeat_worker():
            while not stop_heartbeat.wait(45):
                if not scheduler._send_heartbeat(run_id):
                    break

        hb_thread = threading.Thread(target=heartbeat_worker, daemon=True)
        hb_thread.start()
        try:
            stats = service.run_gdrive_sync_delta_first(
                root_folder_id=effective_root_folder_id,
                force_full=force_full,
                force_reprocess=force_reprocess,
            )
            scheduler.last_synced_at = datetime.utcnow()
            scheduler.last_stats = stats
        except Exception as e:
            sync_status = "failed"
            stats = {"errors": [{"error": str(e), "at": datetime.utcnow().isoformat()}]}
        finally:
            stop_heartbeat.set()
            scheduler._finish_db_run(run_id, sync_status, stats, stats.get("errors", []))
            scheduler.current_run_id = None

    background_tasks.add_task(run_worker)
    return {
        "status": "started",
        "run_id": run_id,
        "message": "Google Drive resume ingestion has started in the background."
    }

@router.post("/scheduled-sync")
async def trigger_scheduled_sync(
    tenant_id: Optional[str] = None,
    x_scheduler_secret: Optional[str] = Header(default=None, alias="X-Scheduler-Secret"),
):
    """
    Cloud Scheduler endpoint for running the Drive sync inline within the HTTP request.
    Running inline keeps Cloud Run CPU allocated until the sync finishes.
    """
    expected = settings.SCHEDULER_SECRET
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="SCHEDULER_SECRET is not configured on this server.",
        )
    if not x_scheduler_secret or not hmac.compare_digest(x_scheduler_secret, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing scheduler secret.")

    result = await scheduler.run_sync_once(triggered_by="scheduler", tenant_id=tenant_id)
    return {"status": "completed", "result": result}

@router.get("/runs")
def list_sync_runs(
    limit: int = 10,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin),
):
    """Observability endpoint: Returns recent sync run records and their stats/errors."""
    t_id = resolve_tenant_id(user, tenant_id)
    supabase = get_supabase()
    try:
        res = supabase.table("sync_runs").select("*").eq("tenant_id", t_id).order("started_at", desc=True).limit(limit).execute()
        return {"runs": res.data or []}
    except Exception as e:
        return {"runs": [], "error": str(e)}

@router.post("/sync-local")
def trigger_local_sync(
    local_path: str,
    tenant_id: Optional[str] = None,
    force_reprocess: bool = False,
    user: AuthUser = Depends(require_developer),
):
    """
    Test resume ingestion from a local folder structured as:
    local_path / Client / Site / Role / resume.pdf
    """
    if os.getenv("ENVIRONMENT", "").strip().lower() != "local":
        raise HTTPException(status_code=404, detail="Not found")

    import_root = os.getenv("LOCAL_IMPORT_DIR", "").strip()
    if not import_root:
        raise HTTPException(status_code=403, detail="LOCAL_IMPORT_DIR is not configured")

    base_dir = Path(import_root).resolve()
    candidate_path = Path(local_path)
    target_dir = (base_dir / candidate_path).resolve() if not candidate_path.is_absolute() else candidate_path.resolve()
    if not target_dir.is_relative_to(base_dir):
        raise HTTPException(status_code=400, detail="local_path must be inside LOCAL_IMPORT_DIR")

    t_id = resolve_tenant_id(user, tenant_id)
    service = IngestionService(tenant_id=t_id)
    try:
        stats = service.run_local_sync(str(target_dir), force_reprocess=force_reprocess)
        return {
            "status": "completed",
            "stats": stats
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/upload")
async def upload_single_resume(
    file: UploadFile = File(...),
    client_name: str = Form(...),
    site_name: str = Form(...),
    role_name: str = Form(...),
    candidate_id: Optional[str] = Form(None),
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin),
):
    """
    Directly upload a resume for instant parsing and DB ingestion.
    """
    t_id = resolve_tenant_id(user, tenant_id)
    service = IngestionService(tenant_id=t_id)
    content = await file.read()
    
    file_data = {
        "file_id": f"upload_{file.filename}",
        "file_name": file.filename,
        "client_name": client_name,
        "site_name": site_name,
        "role_name": role_name,
        "folder_path": f"/{client_name}/{site_name}/{role_name}/{file.filename}",
        "file_bytes": content,
        "web_link": None,
        "candidate_id": candidate_id,
    }
    
    try:
        result = service.ingest_single_file(file_data)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/init-drive-folders")
def initialize_drive_folders(
    root_folder_id: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin),
):
    """
    Checks your Google Drive and automatically creates the full folder hierarchy 
    (Client -> Site -> Role) for all records in the database if they don't already exist.
    """
    t_id = resolve_tenant_id(user, tenant_id)
    effective_root_folder_id = _resolve_authorized_drive_root(get_supabase(), t_id, user, root_folder_id)
    service = IngestionService(tenant_id=t_id)
    try:
        result = service.provision_drive_folders(effective_root_folder_id)
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/changes")
def list_drive_change_events(
    limit: int = 20,
    only_unacked: bool = True,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Returns recent Drive change events (added, edited, deleted) for dashboard flagging."""
    t_id = resolve_tenant_id(user, tenant_id)
    sb = get_supabase()
    try:
        q = sb.table("drive_change_events").select(
            "id, event_type, candidate_id, drive_file_id, file_name, folder_path, previous_path, client_name, site_name, role_name, acknowledged, created_at"
        ).eq("tenant_id", t_id)
        if only_unacked:
            q = q.eq("acknowledged", False)
        res = q.order("created_at", desc=True).limit(limit).execute()
        return {"events": res.data or []}
    except Exception as e:
        return {"events": [], "error": str(e)}


@router.post("/changes/ack")
def acknowledge_drive_change_events(
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Marks unacknowledged Drive change events as acknowledged."""
    t_id = resolve_tenant_id(user, tenant_id)
    sb = get_supabase()
    try:
        sb.table("drive_change_events").update({"acknowledged": True}).eq("tenant_id", t_id).eq("acknowledged", False).execute()
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


@router.get("/duplicates")
def list_duplicate_audit_events(
    limit: int = 50,
    offset: int = 0,
    candidate_id: Optional[str] = None,
    detection_type: Optional[str] = None,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Returns persistent, file-level duplicate detection audit events with candidate context."""
    t_id = resolve_tenant_id(user, tenant_id)
    sb = get_supabase()
    try:
        q = sb.table("duplicate_audit_events").select(
            "id, candidate_id, uploaded_file_id, matched_file_id, detection_type, "
            "matched_fields, matching_score, uploaded_file_name, matched_file_name, "
            "uploaded_folder_path, matched_folder_path, action_taken, "
            "fields_backfilled, fields_changed, application_id, application_created, created_at",
            count="exact",
        ).eq("tenant_id", t_id)

        if candidate_id:
            q = q.eq("candidate_id", candidate_id)
        if detection_type:
            q = q.eq("detection_type", detection_type)

        res = q.order("created_at", desc=True).range(offset, offset + max(1, min(limit, 200)) - 1).execute()
        events = res.data or []

        cand_ids = list({e["candidate_id"] for e in events if e.get("candidate_id")})
        cand_map = {}
        if cand_ids:
            c_res = sb.table("candidates").select(
                "id, first_name, last_name, phone, email, drive_folder_path"
            ).eq("tenant_id", t_id).in_("id", cand_ids).execute()
            for c in (c_res.data or []):
                cand_map[c["id"]] = c

        for ev in events:
            c = cand_map.get(ev.get("candidate_id")) or {}
            ev["candidate_name"] = f"{c.get('first_name') or ''} {c.get('last_name') or ''}".strip() or "Candidate"
            ev["candidate_phone"] = c.get("phone")
            ev["candidate_email"] = c.get("email")

        return {
            "events": events,
            "total": res.count if res.count is not None else len(events),
        }
    except Exception as e:
        return {"events": [], "total": 0, "error": str(e)}


@router.get("/llm-usage")
def get_tenant_llm_usage(
    limit: int = 50,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(require_admin),
):
    """Return per-tenant LLM usage logs and total estimated cost in USD."""
    t_id = resolve_tenant_id(user, tenant_id)
    sb = get_supabase()
    try:
        res = sb.table("llm_usage_logs")\
            .select("id, candidate_id, operation, provider, model, input_tokens, output_tokens, total_tokens, cost_usd, file_name, fields_filled, latency_ms, status, created_at")\
            .eq("tenant_id", t_id)\
            .order("created_at", desc=True)\
            .limit(max(1, min(limit, 500)))\
            .execute()
        rows = res.data or []
        total_cost_usd = round(sum(float(r.get("cost_usd") or 0.0) for r in rows), 8)
        total_tokens = sum(int(r.get("total_tokens") or 0) for r in rows)
        return {
            "tenant_id": t_id,
            "total_calls": len(rows),
            "total_tokens": total_tokens,
            "total_cost_usd": total_cost_usd,
            "logs": rows,
        }
    except Exception as e:
        return {
            "tenant_id": t_id,
            "total_calls": 0,
            "total_tokens": 0,
            "total_cost_usd": 0.0,
            "logs": [],
            "error": str(e),
        }


@router.get("/synced-files")
def list_synced_files(
    limit: int = 200,
    offset: int = 0,
    tenant_id: Optional[str] = None,
    user: AuthUser = Depends(get_current_user),
):
    """Returns recently synced resume files with candidate name and sync timestamps."""
    t_id = resolve_tenant_id(user, tenant_id)
    sb = get_supabase()
    try:
        res = (
            sb.table("candidate_files")
            .select(
                "id, candidate_id, drive_file_id, file_name, folder_path, role_name, "
                "client_id, site_id, created_at, updated_at, "
                "candidates(first_name, last_name, phone, email), "
                "clients(name), client_sites(site_name, state)",
                count="exact",
            )
            .eq("tenant_id", t_id)
            .order("updated_at", desc=True)
            .range(offset, offset + max(1, min(limit, 500)) - 1)
            .execute()
        )
        rows = res.data or []
        files = []
        for r in rows:
            cand = r.get("candidates")
            if isinstance(cand, list):
                cand = cand[0] if cand else {}
            cand = cand or {}
            client_rel = r.get("clients")
            if isinstance(client_rel, list):
                client_rel = client_rel[0] if client_rel else {}
            site_rel = r.get("client_sites")
            if isinstance(site_rel, list):
                site_rel = site_rel[0] if site_rel else {}

            full_name = f"{cand.get('first_name') or ''} {cand.get('last_name') or ''}".strip() or "Candidate"
            files.append({
                "id": r.get("id"),
                "candidate_id": r.get("candidate_id"),
                "candidate_name": full_name,
                "phone": cand.get("phone"),
                "email": cand.get("email"),
                "drive_file_id": r.get("drive_file_id"),
                "file_name": r.get("file_name"),
                "folder_path": r.get("folder_path"),
                "role_name": r.get("role_name"),
                "client_name": (client_rel or {}).get("name"),
                "site_name": (site_rel or {}).get("site_name") or (site_rel or {}).get("state"),
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
            })
        return {"files": files, "total": res.count if res.count is not None else len(files)}
    except Exception as e:
        return {"files": [], "total": 0, "error": str(e)}



