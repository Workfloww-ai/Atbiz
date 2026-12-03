import hmac
import os
import uuid
from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, UploadFile, File, Form
from typing import Optional
from datetime import datetime, timezone
from app.services.gdrive_service import GoogleDriveService
from app.services.ingestion_service import IngestionService
from app.services.scheduler import scheduler
from app.database import get_supabase
from app.config import settings

router = APIRouter(prefix="/api/ingest", tags=["Ingest"])

@router.get("/status")
def get_sync_status(tenant_id: Optional[str] = None):
    """
    Returns sync status, last updated timestamp, countdown to next 6-hour sync,
    and total candidates in database.
    """
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    status = scheduler.get_status()

    # Query live candidate count, duplicates count, and latest ingestion time
    try:
        sb = get_supabase()
        res = sb.table("candidates").select("id, created_at, extracted_attributes", count="exact").eq("tenant_id", t_id).order("created_at", desc=True).execute()
        cands_data = res.data or []
        total_unique = len(cands_data)

        # Count duplicate resume files and candidates with duplicates
        duplicate_files_count = 0
        candidates_with_duplicates = 0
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

        total_scanned = scheduler.last_stats.get("total_scanned") or (total_unique + duplicate_files_count)
        # Duplicate resumes are the extra copies uploaded beyond unique candidate identities
        duplicates_count = duplicate_files_count if duplicate_files_count > 0 else max(0, total_scanned - total_unique)

        status["total_candidates"] = total_unique
        status["total_scanned"] = total_scanned
        status["total_duplicates"] = duplicates_count
        status["candidates_with_duplicates"] = candidates_with_duplicates
        status["last_synced_resumes_count"] = total_scanned

        if not status["last_synced_at"]:
            try:
                runs_res = sb.table("sync_runs")\
                    .select("status, completed_at, started_at, total_scanned, newly_ingested, skipped_duplicates, renamed_in_drive, unchanged_files, errors")\
                    .eq("tenant_id", t_id)\
                    .order("started_at", desc=True)\
                    .limit(5)\
                    .execute()
                runs_data = runs_res.data or []
                latest_completed = next((r for r in runs_data if r.get("status") == "completed" and r.get("completed_at")), None)
                if latest_completed:
                    status["last_synced_at"] = latest_completed["completed_at"]
                    if not status["last_sync_stats"]:
                        status["last_sync_stats"] = {
                            "total_scanned": latest_completed.get("total_scanned") or 0,
                            "newly_ingested": latest_completed.get("newly_ingested") or 0,
                            "skipped_duplicates": latest_completed.get("skipped_duplicates") or 0,
                            "renamed_in_drive": latest_completed.get("renamed_in_drive") or 0,
                            "unchanged_files": latest_completed.get("unchanged_files") or 0,
                        }
                    if latest_completed.get("total_scanned"):
                        status["total_scanned"] = latest_completed["total_scanned"]
                        status["last_synced_resumes_count"] = latest_completed["total_scanned"]
            except Exception:
                pass

        if not status["last_synced_at"] and cands_data:
            latest_cand_time = cands_data[0].get("created_at")
            if latest_cand_time:
                status["last_synced_at"] = latest_cand_time

        if status["last_synced_at"] and not status.get("next_scheduled_sync"):
            try:
                from datetime import timedelta
                dt = datetime.fromisoformat(str(status["last_synced_at"]).replace("Z", "+00:00"))
                next_dt = dt + timedelta(hours=6)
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
    force: bool = False
):
    """
    Manually trigger Google Drive resume sync in the background.
    Returns HTTP 409 Conflict if another sync is already active for this tenant.
    Pass force=True to unlock/expire any stuck sync run.
    """
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    stale_mins = 0 if force else 10
    run_id = scheduler._acquire_db_lock(triggered_by="manual", stale_minutes=stale_mins)
    if not run_id:
        raise HTTPException(
            status_code=409,
            detail="A sync is already active for this tenant. Please wait for it to complete."
        )

    def run_worker():
        service = IngestionService(tenant_id=t_id)
        scheduler.current_run_id = run_id
        stats = {}
        sync_status = "completed"
        try:
            stats = service.run_gdrive_sync(root_folder_id=root_folder_id)
            scheduler.last_synced_at = datetime.utcnow()
            scheduler.last_stats = stats
        except Exception as e:
            sync_status = "failed"
            stats = {"errors": [{"error": str(e), "at": datetime.utcnow().isoformat()}]}
        finally:
            scheduler._finish_db_run(run_id, sync_status, stats, stats.get("errors", []))
            scheduler.current_run_id = None

    background_tasks.add_task(run_worker)
    return {
        "status": "started",
        "run_id": run_id,
        "message": "Google Drive resume ingestion has started in the background."
    }

@router.get("/runs")
def list_sync_runs(limit: int = 10, tenant_id: Optional[str] = None):
    """Observability endpoint: Returns recent sync run records and their stats/errors."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    supabase = get_supabase()
    try:
        res = supabase.table("sync_runs").select("*").eq("tenant_id", t_id).order("started_at", desc=True).limit(limit).execute()
        return {"runs": res.data or []}
    except Exception as e:
        return {"runs": [], "error": str(e)}

@router.post("/sync-local")
def trigger_local_sync(
    local_path: str,
    tenant_id: Optional[str] = None
):
    """
    Test resume ingestion from a local folder structured as:
    local_path / Client / Site / Role / resume.pdf
    """
    service = IngestionService(tenant_id=tenant_id)
    try:
        stats = service.run_local_sync(local_path)
        return {
            "status": "completed",
            "stats": stats
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _register_drive_watch(t_id: str, webhook_url: str) -> dict:
    """Stops any old Drive watch channel and registers a fresh changes.watch channel."""
    sb = get_supabase()
    gdrive = GoogleDriveService()

    existing_state = None
    try:
        res = sb.table("gdrive_watch_state").select("*").eq("tenant_id", t_id).execute()
        existing_state = (res.data or [None])[0]
    except Exception:
        existing_state = None

    if existing_state and existing_state.get("channel_id") and existing_state.get("resource_id"):
        gdrive.stop_channel(existing_state["channel_id"], existing_state["resource_id"])

    page_token = (existing_state or {}).get("page_token") or gdrive.get_start_page_token()
    channel_id = f"sparq-drive-{uuid.uuid4().hex[:16]}"
    channel_token = os.getenv("GDRIVE_WEBHOOK_SECRET", "").strip() or uuid.uuid4().hex

    watch_res = gdrive.watch_changes(
        page_token=page_token,
        webhook_url=webhook_url,
        channel_id=channel_id,
        channel_token=channel_token,
    )

    exp_ms = watch_res.get("expiration")
    exp_iso = None
    if exp_ms:
        try:
            exp_iso = datetime.fromtimestamp(int(exp_ms) / 1000.0, tz=timezone.utc).isoformat()
        except Exception:
            exp_iso = None

    payload = {
        "tenant_id": t_id,
        "page_token": page_token,
        "channel_id": channel_id,
        "resource_id": watch_res.get("resourceId"),
        "channel_token": channel_token,
        "webhook_url": webhook_url,
        "expiration_at": exp_iso,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    sb.table("gdrive_watch_state").upsert(payload, on_conflict="tenant_id").execute()
    return {
        "status": "registered",
        "channel_id": channel_id,
        "resource_id": watch_res.get("resourceId"),
        "webhook_url": webhook_url,
        "expiration_at": exp_iso,
    }


@router.post("/watch/register")
def register_gdrive_watch(
    request: Request,
    webhook_url: Optional[str] = None,
    tenant_id: Optional[str] = None,
):
    """Registers a Google Drive push notification channel for real-time folder/file change detection."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    target_url = (
        (webhook_url or "").strip()
        or os.getenv("GDRIVE_WEBHOOK_URL", "").strip()
        or f"{str(request.base_url).rstrip('/')}/api/ingest/webhooks/gdrive"
    )
    if not target_url.startswith("https://"):
        raise HTTPException(
            status_code=400,
            detail="Google Drive webhooks require a public https:// URL (pass webhook_url or set GDRIVE_WEBHOOK_URL on Cloud Run).",
        )
    try:
        return _register_drive_watch(t_id, target_url)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to register Drive watch: {e}")


@router.post("/watch/renew")
def renew_gdrive_watch(
    request: Request,
    tenant_id: Optional[str] = None,
):
    """Renews the existing Google Drive watch channel (intended for daily Cloud Scheduler cron)."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    res = sb.table("gdrive_watch_state").select("webhook_url").eq("tenant_id", t_id).execute()
    saved_url = ((res.data or [None])[0] or {}).get("webhook_url")
    target_url = (
        saved_url
        or os.getenv("GDRIVE_WEBHOOK_URL", "").strip()
        or f"{str(request.base_url).rstrip('/')}/api/ingest/webhooks/gdrive"
    )
    if not target_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="No HTTPS webhook_url configured to renew.")
    try:
        return _register_drive_watch(t_id, target_url)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to renew Drive watch: {e}")


@router.post("/webhooks/gdrive")
def gdrive_webhook_receiver(
    background_tasks: BackgroundTasks,
    x_goog_channel_id: Optional[str] = Header(None, alias="X-Goog-Channel-ID"),
    x_goog_resource_state: Optional[str] = Header(None, alias="X-Goog-Resource-State"),
    x_goog_channel_token: Optional[str] = Header(None, alias="X-Goog-Channel-Token"),
):
    """
    Receives Google Drive push notifications and runs a delta sync in the background
    to ingest additions, update moved/edited files, prune deletions, and flag dashboard events.
    """
    if not x_goog_channel_id:
        raise HTTPException(status_code=400, detail="Missing X-Goog-Channel-ID header.")

    sb = get_supabase()
    state_res = sb.table("gdrive_watch_state").select("*").eq("channel_id", x_goog_channel_id).execute()
    watch_row = (state_res.data or [None])[0]
    if not watch_row:
        raise HTTPException(status_code=404, detail="Unknown Drive watch channel.")

    expected_token = watch_row.get("channel_token") or ""
    if expected_token and not hmac.compare_digest(expected_token, x_goog_channel_token or ""):
        raise HTTPException(status_code=401, detail="Invalid X-Goog-Channel-Token.")

    t_id = watch_row["tenant_id"]
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        sb.table("gdrive_watch_state").update({"last_webhook_at": now_iso, "updated_at": now_iso}).eq("tenant_id", t_id).execute()
    except Exception:
        pass

    if (x_goog_resource_state or "").lower() == "sync":
        return {"status": "ok", "state": "sync"}

    page_token = watch_row.get("page_token")
    if not page_token:
        return {"status": "ignored", "reason": "no_page_token"}

    run_id = scheduler._acquire_db_lock(triggered_by="webhook", stale_minutes=5)
    if not run_id:
        return {"status": "queued_or_busy", "message": "Sync already in progress."}

    def _run_delta_worker():
        service = IngestionService(tenant_id=t_id)
        scheduler.current_run_id = run_id
        stats = {}
        sync_status = "completed"
        try:
            out = service.run_gdrive_delta_sync(page_token=page_token)
            stats = out.get("stats") or {}
            new_token = out.get("new_start_page_token")
            if new_token:
                sb.table("gdrive_watch_state").update({
                    "page_token": new_token,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("tenant_id", t_id).execute()
            scheduler.last_synced_at = datetime.utcnow()
            scheduler.last_stats = stats
        except Exception as e:
            sync_status = "failed"
            stats = {"errors": [{"error": str(e), "at": datetime.utcnow().isoformat()}]}
        finally:
            scheduler._finish_db_run(run_id, sync_status, stats, stats.get("errors", []))
            scheduler.current_run_id = None

    background_tasks.add_task(_run_delta_worker)
    return {"status": "accepted", "run_id": run_id, "resource_state": x_goog_resource_state}


@router.get("/changes")
def list_drive_change_events(
    limit: int = 20,
    only_unacked: bool = True,
    tenant_id: Optional[str] = None,
):
    """Returns recent Drive change events (added, edited, deleted) for dashboard flagging."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    try:
        q = sb.table("drive_change_events").select("*").eq("tenant_id", t_id)
        if only_unacked:
            q = q.eq("acknowledged", False)
        res = q.order("created_at", desc=True).limit(limit).execute()
        return {"events": res.data or []}
    except Exception as e:
        return {"events": [], "error": str(e)}


@router.post("/changes/ack")
def acknowledge_drive_change_events(tenant_id: Optional[str] = None):
    """Marks unacknowledged Drive change events as acknowledged."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    try:
        sb.table("drive_change_events").update({"acknowledged": True}).eq("tenant_id", t_id).eq("acknowledged", False).execute()
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


@router.post("/upload")
async def upload_single_resume(
    file: UploadFile = File(...),
    client_name: str = Form(...),
    site_name: str = Form(...),
    role_name: str = Form(...),
    tenant_id: Optional[str] = None
):
    """
    Directly upload a resume for instant parsing and DB ingestion.
    """
    service = IngestionService(tenant_id=tenant_id)
    content = await file.read()
    
    file_data = {
        "file_id": f"upload_{file.filename}",
        "file_name": file.filename,
        "client_name": client_name,
        "site_name": site_name,
        "role_name": role_name,
        "folder_path": f"/{client_name}/{site_name}/{role_name}/{file.filename}",
        "file_bytes": content,
        "web_link": None
    }
    
    try:
        result = service.ingest_single_file(file_data)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/init-drive-folders")
def initialize_drive_folders(
    root_folder_id: Optional[str] = None,
    tenant_id: Optional[str] = None
):
    """
    Checks your Google Drive and automatically creates the full folder hierarchy 
    (Client -> Site -> Role) for all records in the database if they don't already exist.
    """
    service = IngestionService(tenant_id=tenant_id)
    try:
        result = service.provision_drive_folders(root_folder_id)
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _register_drive_watch(t_id: str, webhook_url: str) -> dict:
    """Stops any old Drive watch channel and registers a fresh changes.watch channel."""
    sb = get_supabase()
    gdrive = GoogleDriveService()

    existing_state = None
    try:
        res = sb.table("gdrive_watch_state").select("*").eq("tenant_id", t_id).execute()
        existing_state = (res.data or [None])[0]
    except Exception:
        existing_state = None

    if existing_state and existing_state.get("channel_id") and existing_state.get("resource_id"):
        gdrive.stop_channel(existing_state["channel_id"], existing_state["resource_id"])

    page_token = (existing_state or {}).get("page_token") or gdrive.get_start_page_token()
    channel_id = f"sparq-drive-{uuid.uuid4().hex[:16]}"
    channel_token = os.getenv("GDRIVE_WEBHOOK_SECRET", "").strip() or uuid.uuid4().hex

    watch_res = gdrive.watch_changes(
        page_token=page_token,
        webhook_url=webhook_url,
        channel_id=channel_id,
        channel_token=channel_token,
    )

    exp_ms = watch_res.get("expiration")
    exp_iso = None
    if exp_ms:
        try:
            exp_iso = datetime.fromtimestamp(int(exp_ms) / 1000.0, tz=timezone.utc).isoformat()
        except Exception:
            exp_iso = None

    payload = {
        "tenant_id": t_id,
        "page_token": page_token,
        "channel_id": channel_id,
        "resource_id": watch_res.get("resourceId"),
        "channel_token": channel_token,
        "webhook_url": webhook_url,
        "expiration_at": exp_iso,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    sb.table("gdrive_watch_state").upsert(payload, on_conflict="tenant_id").execute()
    return {
        "status": "registered",
        "channel_id": channel_id,
        "resource_id": watch_res.get("resourceId"),
        "webhook_url": webhook_url,
        "expiration_at": exp_iso,
    }


@router.post("/watch/register")
def register_gdrive_watch(
    request: Request,
    webhook_url: Optional[str] = None,
    tenant_id: Optional[str] = None,
):
    """Registers a Google Drive push notification channel for real-time folder/file change detection."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    target_url = (
        (webhook_url or "").strip()
        or os.getenv("GDRIVE_WEBHOOK_URL", "").strip()
        or f"{str(request.base_url).rstrip('/')}/api/ingest/webhooks/gdrive"
    )
    if not target_url.startswith("https://"):
        raise HTTPException(
            status_code=400,
            detail="Google Drive webhooks require a public https:// URL (pass webhook_url or set GDRIVE_WEBHOOK_URL on Cloud Run).",
        )
    try:
        return _register_drive_watch(t_id, target_url)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to register Drive watch: {e}")


@router.post("/watch/renew")
def renew_gdrive_watch(
    request: Request,
    tenant_id: Optional[str] = None,
):
    """Renews the existing Google Drive watch channel (intended for daily Cloud Scheduler cron)."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    res = sb.table("gdrive_watch_state").select("webhook_url").eq("tenant_id", t_id).execute()
    saved_url = ((res.data or [None])[0] or {}).get("webhook_url")
    target_url = (
        saved_url
        or os.getenv("GDRIVE_WEBHOOK_URL", "").strip()
        or f"{str(request.base_url).rstrip('/')}/api/ingest/webhooks/gdrive"
    )
    if not target_url.startswith("https://"):
        raise HTTPException(status_code=400, detail="No HTTPS webhook_url configured to renew.")
    try:
        return _register_drive_watch(t_id, target_url)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to renew Drive watch: {e}")


@router.post("/webhooks/gdrive")
def gdrive_webhook_receiver(
    background_tasks: BackgroundTasks,
    x_goog_channel_id: Optional[str] = Header(None, alias="X-Goog-Channel-ID"),
    x_goog_resource_state: Optional[str] = Header(None, alias="X-Goog-Resource-State"),
    x_goog_channel_token: Optional[str] = Header(None, alias="X-Goog-Channel-Token"),
):
    """
    Receives Google Drive push notifications and runs a delta sync in the background
    to ingest additions, update moved/edited files, prune deletions, and flag dashboard events.
    """
    if not x_goog_channel_id:
        raise HTTPException(status_code=400, detail="Missing X-Goog-Channel-ID header.")

    sb = get_supabase()
    state_res = sb.table("gdrive_watch_state").select("*").eq("channel_id", x_goog_channel_id).execute()
    watch_row = (state_res.data or [None])[0]
    if not watch_row:
        raise HTTPException(status_code=404, detail="Unknown Drive watch channel.")

    expected_token = watch_row.get("channel_token") or ""
    if expected_token and not hmac.compare_digest(expected_token, x_goog_channel_token or ""):
        raise HTTPException(status_code=401, detail="Invalid X-Goog-Channel-Token.")

    t_id = watch_row["tenant_id"]
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        sb.table("gdrive_watch_state").update({"last_webhook_at": now_iso, "updated_at": now_iso}).eq("tenant_id", t_id).execute()
    except Exception:
        pass

    if (x_goog_resource_state or "").lower() == "sync":
        return {"status": "ok", "state": "sync"}

    page_token = watch_row.get("page_token")
    if not page_token:
        return {"status": "ignored", "reason": "no_page_token"}

    run_id = scheduler._acquire_db_lock(triggered_by="webhook", stale_minutes=5)
    if not run_id:
        return {"status": "queued_or_busy", "message": "Sync already in progress."}

    def _run_delta_worker():
        service = IngestionService(tenant_id=t_id)
        scheduler.current_run_id = run_id
        stats = {}
        sync_status = "completed"
        try:
            out = service.run_gdrive_delta_sync(page_token=page_token)
            stats = out.get("stats") or {}
            new_token = out.get("new_start_page_token")
            if new_token:
                sb.table("gdrive_watch_state").update({
                    "page_token": new_token,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }).eq("tenant_id", t_id).execute()
            scheduler.last_synced_at = datetime.utcnow()
            scheduler.last_stats = stats
        except Exception as e:
            sync_status = "failed"
            stats = {"errors": [{"error": str(e), "at": datetime.utcnow().isoformat()}]}
        finally:
            scheduler._finish_db_run(run_id, sync_status, stats, stats.get("errors", []))
            scheduler.current_run_id = None

    background_tasks.add_task(_run_delta_worker)
    return {"status": "accepted", "run_id": run_id, "resource_state": x_goog_resource_state}


@router.get("/changes")
def list_drive_change_events(
    limit: int = 20,
    only_unacked: bool = True,
    tenant_id: Optional[str] = None,
):
    """Returns recent Drive change events (added, edited, deleted) for dashboard flagging."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    try:
        q = sb.table("drive_change_events").select("*").eq("tenant_id", t_id)
        if only_unacked:
            q = q.eq("acknowledged", False)
        res = q.order("created_at", desc=True).limit(limit).execute()
        return {"events": res.data or []}
    except Exception as e:
        return {"events": [], "error": str(e)}


@router.post("/changes/ack")
def acknowledge_drive_change_events(tenant_id: Optional[str] = None):
    """Marks unacknowledged Drive change events as acknowledged."""
    t_id = tenant_id or settings.DEFAULT_TENANT_ID
    sb = get_supabase()
    try:
        sb.table("drive_change_events").update({"acknowledged": True}).eq("tenant_id", t_id).eq("acknowledged", False).execute()
        return {"status": "success"}
    except Exception as e:
        return {"status": "error", "detail": str(e)}


