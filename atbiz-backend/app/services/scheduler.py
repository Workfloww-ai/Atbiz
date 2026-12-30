import asyncio
from datetime import datetime, timedelta
from typing import Optional, Dict, Any
from app.services.ingestion_service import IngestionService
from app.database import get_supabase
from app.config import settings

class SyncScheduler:
    INTERVAL_SECONDS = 3 * 3600  # 3 hours
    ANALYTICS_INTERVAL_SECONDS = max(60, int(getattr(settings, "ANALYTICS_SYNC_INTERVAL_MINUTES", 10)) * 60)

    def __init__(self):
        self.last_synced_at: Optional[datetime] = None
        self.last_stats: Dict[str, Any] = {}
        self.is_running: bool = False
        self._task: Optional[asyncio.Task] = None
        self._analytics_task: Optional[asyncio.Task] = None
        self._attendance_task: Optional[asyncio.Task] = None
        self._whatsapp_task: Optional[asyncio.Task] = None
        self.current_run_id: Optional[str] = None

    def get_status(self) -> Dict[str, Any]:
        """Returns the current scheduler state, last updated time, and next sync countdown."""
        next_sync = None
        seconds_remaining = None
        if self.last_synced_at:
            next_dt = self.last_synced_at + timedelta(seconds=self.INTERVAL_SECONDS)
            next_sync = next_dt.isoformat() + "Z"
            seconds_remaining = max(0, int((next_dt - datetime.utcnow()).total_seconds()))

        return {
            "is_scheduler_active": self.is_running,
            "sync_interval_hours": 3,
            "last_synced_at": (self.last_synced_at.isoformat() + "Z") if self.last_synced_at else None,
            "next_scheduled_sync": next_sync,
            "seconds_until_next_sync": seconds_remaining,
            "last_sync_stats": self.last_stats,
            "is_syncing": self.current_run_id is not None
        }

    def _acquire_db_lock(
        self,
        tenant_id: Optional[str] = None,
        triggered_by: str = "scheduler",
        stale_minutes: int = 10,
    ) -> Optional[str]:
        """Attempt to acquire distributed sync lock via Postgres start_sync_run function."""
        effective_tenant_id = tenant_id or settings.DEFAULT_TENANT_ID
        supabase = get_supabase()
        try:
            res = supabase.rpc("start_sync_run", {
                "p_tenant_id": effective_tenant_id,
                "p_triggered_by": triggered_by,
                "p_stale_minutes": stale_minutes
            }).execute()
            return res.data
        except Exception:
            # Fallback if migration not yet applied
            return f"local_{effective_tenant_id}_{datetime.utcnow().timestamp()}"

    def _get_active_sync_tenants(self) -> list[Dict[str, str]]:
        """Return all active tenants that have a Google Drive root folder configured."""
        supabase = get_supabase()
        targets: list[Dict[str, str]] = []
        try:
            res = (
                supabase.table("tenants")
                .select("id, status, settings")
                .eq("status", "active")
                .execute()
            )
            for row in res.data or []:
                t_id = row.get("id")
                t_settings = row.get("settings") or {}
                root_id = (t_settings.get("drive_root_folder_id") or "").strip()
                if not root_id and t_id == settings.DEFAULT_TENANT_ID:
                    root_id = (settings.GOOGLE_DRIVE_ROOT_FOLDER_ID or "").strip()
                if t_id and root_id:
                    targets.append({"tenant_id": t_id, "root_folder_id": root_id})
        except Exception as e:
            print(f"[Scheduler] Failed to list active sync tenants: {e}")

        if not targets and settings.DEFAULT_TENANT_ID and (settings.GOOGLE_DRIVE_ROOT_FOLDER_ID or "").strip():
            targets.append({
                "tenant_id": settings.DEFAULT_TENANT_ID,
                "root_folder_id": settings.GOOGLE_DRIVE_ROOT_FOLDER_ID.strip(),
            })
        return targets

    def _send_heartbeat(self, run_id: str) -> bool:
        """Update heartbeat_at in Postgres. Returns False if cancelled or expired."""
        if str(run_id).startswith("local_"):
            return True
        supabase = get_supabase()
        try:
            res = supabase.rpc("heartbeat_sync_run", {"p_run_id": run_id}).execute()
            return bool(res.data)
        except Exception:
            return True

    def _finish_db_run(self, run_id: str, status: str, stats: Dict[str, Any], errors: list):
        """Record completion in sync_runs table."""
        if str(run_id).startswith("local_"):
            return
        supabase = get_supabase()
        try:
            supabase.rpc("finish_sync_run", {
                "p_run_id": run_id,
                "p_status": status,
                "p_stats": stats,
                "p_errors": errors
            }).execute()
        except Exception:
            pass

    async def _heartbeat_loop(self, run_id: str, stop_event: asyncio.Event):
        """Background task sending heartbeat every 45 seconds."""
        while not stop_event.is_set():
            try:
                await asyncio.sleep(45)
                if stop_event.is_set():
                    break
                is_alive = await asyncio.to_thread(self._send_heartbeat, run_id)
                if not is_alive:
                    print(f"[Scheduler] Run {run_id} was expired or cancelled by another process.")
                    break
            except Exception as e:
                print(f"[Scheduler] Heartbeat error: {e}")

    def run_sync_sync(
        self,
        triggered_by: str = "scheduler",
        tenant_id: Optional[str] = None,
        root_folder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Synchronous sync runner with per-tenant heartbeat lock."""
        t_id = tenant_id or settings.DEFAULT_TENANT_ID
        run_id = self._acquire_db_lock(tenant_id=t_id, triggered_by=triggered_by)
        if not run_id:
            return {
                "status": "already_running",
                "tenant_id": t_id,
                "message": "A sync is already active for this tenant. Please wait."
            }

        self.current_run_id = run_id
        service = IngestionService(tenant_id=t_id)
        stats = {
            "total_scanned": 0,
            "newly_ingested": 0,
            "skipped_duplicates": 0,
            "renamed_in_drive": 0,
            "unchanged_files": 0,
            "deleted_from_drive": 0,
            "deleted_candidates": 0,
            "errors": []
        }
        sync_status = "completed"

        try:
            stats = service.run_gdrive_sync_delta_first(root_folder_id=root_folder_id)
            if stats.get("errors"):
                sync_status = "completed" if (stats.get("newly_ingested", 0) + stats.get("unchanged_files", 0)) > 0 else "failed"
            self.last_synced_at = datetime.utcnow()
            self.last_stats = stats
            return stats
        except Exception as e:
            sync_status = "failed"
            stats["errors"].append({"error": str(e), "at": datetime.utcnow().isoformat()})
            raise e
        finally:
            self._finish_db_run(run_id, sync_status, stats, stats.get("errors", []))
            self.current_run_id = None

    async def _run_single_tenant_sync(
        self,
        tenant_id: str,
        root_folder_id: Optional[str],
        triggered_by: str = "scheduler",
    ) -> Dict[str, Any]:
        """Asynchronously trigger sync for a single tenant without blocking event loop."""
        run_id = await asyncio.to_thread(self._acquire_db_lock, tenant_id, triggered_by)
        if not run_id:
            return {
                "status": "already_running",
                "tenant_id": tenant_id,
                "message": "A sync is already active for this tenant."
            }

        self.current_run_id = run_id
        stop_event = asyncio.Event()
        heartbeat_task = asyncio.create_task(self._heartbeat_loop(run_id, stop_event))

        service = IngestionService(tenant_id=tenant_id)
        sync_status = "completed"
        stats: Dict[str, Any] = {}
        try:
            stats = await asyncio.to_thread(
                service.run_gdrive_sync_delta_first,
                root_folder_id=root_folder_id,
            )
            self.last_synced_at = datetime.utcnow()
            self.last_stats = stats
            return stats
        except Exception as e:
            sync_status = "failed"
            stats = {"errors": [{"error": str(e)}]}
            return {"status": "failed", "tenant_id": tenant_id, "error": str(e)}
        finally:
            stop_event.set()
            heartbeat_task.cancel()
            await asyncio.to_thread(self._finish_db_run, run_id, sync_status, stats, stats.get("errors", []))
            self.current_run_id = None

    async def run_sync_once(
        self,
        triggered_by: str = "scheduler",
        tenant_id: Optional[str] = None,
        root_folder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Asynchronously sync either a specific tenant or all active tenants with Drive configured."""
        if tenant_id:
            return await self._run_single_tenant_sync(tenant_id, root_folder_id, triggered_by=triggered_by)

        targets = await asyncio.to_thread(self._get_active_sync_tenants)
        results: Dict[str, Any] = {}
        for target in targets:
            t_id = target["tenant_id"]
            r_id = target["root_folder_id"]
            results[t_id] = await self._run_single_tenant_sync(t_id, r_id, triggered_by=triggered_by)
        return {"tenants_synced": len(results), "results": results}

    async def _loop(self):
        self.is_running = True
        # Run first sync on startup after 5 seconds
        await asyncio.sleep(5)
        while self.is_running:
            try:
                print(f"[{datetime.utcnow().isoformat()}] Starting scheduled 6-hour Google Drive sync...")
                await self.run_sync_once(triggered_by="scheduler")
                print(f"[{datetime.utcnow().isoformat()}] 6-hour sync complete. Next sync in 6 hours.")
            except Exception as e:
                print(f"Error during scheduled sync: {e}")
            await asyncio.sleep(self.INTERVAL_SECONDS)

    async def _analytics_loop(self):
        if not getattr(settings, "ANALYTICS_SYNC_ENABLED", False):
            return

        from app.services.analytics_sync_service import analytics_sync_service

        await asyncio.sleep(15)
        while self.is_running and getattr(settings, "ANALYTICS_SYNC_ENABLED", False):
            try:
                await analytics_sync_service.sync_window(
                    tenant_id=settings.DEFAULT_TENANT_ID,
                    lookback_days=1,
                    resume=True,
                )
            except Exception as e:
                print(f"Error during scheduled analytics sync: {e}")
            await asyncio.sleep(self.ANALYTICS_INTERVAL_SECONDS)

    async def _attendance_recompute_loop(self):
        from app.services.punch_service import run_daily_attendance_recompute

        await asyncio.sleep(30)
        while self.is_running:
            try:
                supabase = get_supabase()
                await asyncio.to_thread(run_daily_attendance_recompute, supabase)
            except Exception as e:
                print(f"Error during scheduled attendance recompute: {e}")
            await asyncio.sleep(3600)

    async def _whatsapp_recovery_loop(self):
        from app.services.whatsapp_resume_flow import WhatsAppResumeWorkflow
        from app.services.whatsapp_service import WhatsAppService

        await asyncio.sleep(10)
        tick = 0
        while self.is_running:
            try:
                wf = WhatsAppResumeWorkflow()
                await asyncio.to_thread(wf.recover_stuck_jobs, WhatsAppService)
                if tick % 15 == 0:
                    await asyncio.to_thread(wf.run_retention_sweep, WhatsAppService)
                tick += 1
            except Exception as e:
                print(f"[WhatsAppRecovery] Error: {type(e).__name__}")
            await asyncio.sleep(60)

    def start(self):
        self.is_running = True
        if getattr(settings, "IN_PROCESS_DRIVE_SCHEDULER_ENABLED", False):
            if self._task is None or self._task.done():
                self._task = asyncio.create_task(self._loop())
        if self._attendance_task is None or self._attendance_task.done():
            self._attendance_task = asyncio.create_task(self._attendance_recompute_loop())
        if getattr(settings, "ANALYTICS_SYNC_ENABLED", False):
            if self._analytics_task is None or self._analytics_task.done():
                self._analytics_task = asyncio.create_task(self._analytics_loop())
        if self._whatsapp_task is None or self._whatsapp_task.done():
            self._whatsapp_task = asyncio.create_task(self._whatsapp_recovery_loop())

    def stop(self):
        self.is_running = False
        if self._task and not self._task.done():
            self._task.cancel()
        if self._attendance_task and not self._attendance_task.done():
            self._attendance_task.cancel()
        if self._analytics_task and not self._analytics_task.done():
            self._analytics_task.cancel()
        if self._whatsapp_task and not self._whatsapp_task.done():
            self._whatsapp_task.cancel()

scheduler = SyncScheduler()
