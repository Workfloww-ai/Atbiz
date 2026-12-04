import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

from main import app
from app.services.ingestion_service import IngestionService
from tests.test_offers import FakeSupabase


class TestGDriveDeltaSync(unittest.TestCase):
    def setUp(self):
        self.tenant_id = "a0000000-0000-0000-0000-000000000001"
        self.store = {
            "gdrive_watch_state": [
                {
                    "tenant_id": self.tenant_id,
                    "page_token": "100",
                }
            ],
            "drive_change_events": [
                {
                    "id": "ev-1",
                    "tenant_id": self.tenant_id,
                    "event_type": "added",
                    "drive_file_id": "file-1",
                    "file_name": "resume.pdf",
                    "acknowledged": False,
                    "created_at": "2026-12-02T10:00:00+00:00",
                }
            ],
        }
        self.fake_sb = FakeSupabase(self.store)
        self.client = TestClient(app)

    def test_webhook_and_watch_routes_removed(self):
        r_hook = self.client.post("/api/ingest/webhooks/gdrive")
        self.assertEqual(r_hook.status_code, 404)

        r_reg = self.client.post("/api/ingest/watch/register")
        self.assertEqual(r_reg.status_code, 404)

        r_ren = self.client.post("/api/ingest/watch/renew")
        self.assertEqual(r_ren.status_code, 404)

    def test_delta_first_uses_saved_page_token_and_updates_it(self):
        with patch("app.services.ingestion_service.get_supabase", return_value=self.fake_sb):
            svc = IngestionService(tenant_id=self.tenant_id)
            with patch.object(
                svc,
                "run_gdrive_delta_sync",
                return_value={
                    "stats": {"total_scanned": 2, "newly_ingested": 1, "errors": []},
                    "new_start_page_token": "101",
                },
            ) as mock_delta, patch.object(svc, "run_gdrive_sync") as mock_full:
                stats = svc.run_gdrive_sync_delta_first()

        self.assertTrue(mock_delta.called)
        self.assertFalse(mock_full.called)
        self.assertEqual(stats["sync_mode"], "delta")
        self.assertEqual(stats["newly_ingested"], 1)
        self.assertEqual(self.store["gdrive_watch_state"][0]["page_token"], "101")

    def test_delta_first_falls_back_to_full_when_no_token_or_force_full(self):
        self.store["gdrive_watch_state"] = []
        with patch("app.services.ingestion_service.get_supabase", return_value=self.fake_sb), \
             patch("app.services.ingestion_service.GoogleDriveService.get_start_page_token", return_value="200"):
            svc = IngestionService(tenant_id=self.tenant_id)
            with patch.object(
                svc,
                "run_gdrive_sync",
                return_value={"total_scanned": 5, "newly_ingested": 5, "errors": []},
            ) as mock_full:
                stats = svc.run_gdrive_sync_delta_first()

        self.assertTrue(mock_full.called)
        self.assertEqual(stats["sync_mode"], "full")
        self.assertEqual(self.store["gdrive_watch_state"][0]["page_token"], "200")

    def test_list_and_ack_change_events(self):
        from main import app
        from app.dependencies.auth import AuthUser, get_current_user

        admin_user = AuthUser(
            id="u-admin",
            email="admin@atbiz.com",
            full_name="Admin",
            tenant_id=self.tenant_id,
            account_tier="tenant_admin",
        )
        app.dependency_overrides[get_current_user] = lambda: admin_user
        try:
            with patch("app.routers.ingest.get_supabase", return_value=self.fake_sb):
                res = self.client.get("/api/ingest/changes?only_unacked=true")
                self.assertEqual(res.status_code, 200)
                self.assertEqual(len(res.json()["events"]), 1)

                ack = self.client.post("/api/ingest/changes/ack")
                self.assertEqual(ack.status_code, 200)
                self.assertTrue(self.store["drive_change_events"][0]["acknowledged"])
        finally:
            app.dependency_overrides.clear()
