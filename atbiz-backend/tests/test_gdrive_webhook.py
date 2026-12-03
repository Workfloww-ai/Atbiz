import unittest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from main import app
from tests.test_offers import FakeSupabase


class TestGDriveWebhook(unittest.TestCase):
    def setUp(self):
        self.tenant_id = "a0000000-0000-0000-0000-000000000001"
        self.store = {
            "gdrive_watch_state": [
                {
                    "tenant_id": self.tenant_id,
                    "page_token": "100",
                    "channel_id": "chan-123",
                    "resource_id": "res-456",
                    "channel_token": "secret-tok",
                    "webhook_url": "https://api.example.com/api/ingest/webhooks/gdrive",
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

    def test_webhook_rejects_unknown_channel_and_bad_token(self):
        with patch("app.routers.ingest.get_supabase", return_value=self.fake_sb):
            r1 = self.client.post(
                "/api/ingest/webhooks/gdrive",
                headers={"X-Goog-Channel-ID": "unknown", "X-Goog-Resource-State": "change"},
            )
            self.assertEqual(r1.status_code, 404)

            r2 = self.client.post(
                "/api/ingest/webhooks/gdrive",
                headers={
                    "X-Goog-Channel-ID": "chan-123",
                    "X-Goog-Resource-State": "change",
                    "X-Goog-Channel-Token": "wrong",
                },
            )
            self.assertEqual(r2.status_code, 401)

    def test_webhook_sync_and_change_delta(self):
        with patch("app.routers.ingest.get_supabase", return_value=self.fake_sb), \
             patch("app.routers.ingest.scheduler._acquire_db_lock", return_value="run-1"), \
             patch("app.routers.ingest.scheduler._finish_db_run"), \
             patch("app.routers.ingest.IngestionService.run_gdrive_delta_sync", return_value={
                 "stats": {"total_scanned": 1, "newly_ingested": 1, "errors": []},
                 "new_start_page_token": "101",
             }) as mock_delta:
            r_sync = self.client.post(
                "/api/ingest/webhooks/gdrive",
                headers={
                    "X-Goog-Channel-ID": "chan-123",
                    "X-Goog-Resource-State": "sync",
                    "X-Goog-Channel-Token": "secret-tok",
                },
            )
            self.assertEqual(r_sync.status_code, 200)
            self.assertEqual(r_sync.json()["state"], "sync")

            r_change = self.client.post(
                "/api/ingest/webhooks/gdrive",
                headers={
                    "X-Goog-Channel-ID": "chan-123",
                    "X-Goog-Resource-State": "change",
                    "X-Goog-Channel-Token": "secret-tok",
                },
            )
            self.assertEqual(r_change.status_code, 200)
            self.assertEqual(r_change.json()["status"], "accepted")
            self.assertTrue(mock_delta.called)
            self.assertEqual(self.store["gdrive_watch_state"][0]["page_token"], "101")

    def test_list_and_ack_change_events(self):
        with patch("app.routers.ingest.get_supabase", return_value=self.fake_sb):
            res = self.client.get("/api/ingest/changes?only_unacked=true")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(res.json()["events"]), 1)

            ack = self.client.post("/api/ingest/changes/ack")
            self.assertEqual(ack.status_code, 200)
            self.assertTrue(self.store["drive_change_events"][0]["acknowledged"])
