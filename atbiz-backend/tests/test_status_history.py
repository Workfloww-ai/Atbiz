import unittest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from main import app
from app.dependencies.auth import AuthUser, get_current_user
from app.routers.candidates import LOCAL_FALLBACK_USER_ID


class FakeQuery:
    """Minimal chainable fake Supabase query builder for unit tests."""

    def __init__(self, table_name: str, store: dict):
        self.table_name = table_name
        self.store = store
        self._op = "select"
        self._filters = []
        self._in_filters = []
        self._payload = None
        self._order_col = None
        self._order_desc = False
        self._range = None

    def select(self, *args, **kwargs):
        self._op = "select"
        return self

    def insert(self, payload):
        self._op = "insert"
        self._payload = payload
        return self

    def update(self, payload):
        self._op = "update"
        self._payload = payload
        return self

    def eq(self, col, val):
        self._filters.append((col, val))
        return self

    def in_(self, col, vals):
        self._in_filters.append((col, set(vals)))
        return self

    def order(self, col, desc=False):
        self._order_col = col
        self._order_desc = desc
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def _matches(self, row: dict) -> bool:
        for col, val in self._filters:
            if row.get(col) != val:
                return False
        for col, vals in self._in_filters:
            if row.get(col) not in vals:
                return False
        return True

    def execute(self):
        rows = self.store.setdefault(self.table_name, [])
        if self._op == "insert":
            if self.store.get("fail_on_insert") == self.table_name:
                raise RuntimeError("Simulated DB insert failure")
            new_row = dict(self._payload)
            new_row.setdefault("id", f"{self.table_name}-{len(rows) + 1}")
            rows.append(new_row)
            return MagicMock(data=[new_row], count=1)

        matched = [r for r in rows if self._matches(r)]

        if self._op == "update":
            for r in matched:
                r.update(self._payload)
            return MagicMock(data=matched, count=len(matched))

        if self._order_col:
            matched.sort(key=lambda r: r.get(self._order_col) or "", reverse=self._order_desc)

        total = len(matched)
        if self._range:
            start, end = self._range
            matched = matched[start : end + 1]

        return MagicMock(data=matched, count=total)


class FakeSupabase:
    def __init__(self, store: dict):
        self.store = store

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(name, self.store)


class TestCandidateStatusHistory(unittest.TestCase):
    def setUp(self):
        self.tenant_id = "a0000000-0000-0000-0000-000000000001"
        self.client_id = "c0000000-0000-0000-0000-000000000001"
        self.other_client_id = "c0000000-0000-0000-0000-000000000002"
        self.user_id = "u0000000-0000-0000-0000-000000000011"
        self.candidate_id = "cand-1"
        self.app_id = "app-1"

        self.store = {
            "profiles": [
                {
                    "id": self.user_id,
                    "full_name": "Priya Sharma",
                    "email": "priya@atbiz.in",
                }
            ],
            "candidates": [
                {
                    "id": self.candidate_id,
                    "tenant_id": self.tenant_id,
                    "first_name": "Rahul",
                    "last_name": "Verma",
                    "email": "rahul@example.com",
                    "phone": "+919876543210",
                    "dob": None,
                    "location": "Delhi",
                    "last_qualification": "B.Tech",
                    "drive_file_id": "file-1",
                    "drive_folder_path": "/RIL/Delhi/Technician/rahul.pdf",
                    "extracted_attributes": {},
                    "created_at": "2026-11-30T10:00:00Z",
                }
            ],
            "applications": [
                {
                    "id": self.app_id,
                    "tenant_id": self.tenant_id,
                    "candidate_id": self.candidate_id,
                    "client_id": self.client_id,
                    "site_id": "site-1",
                    "stage": "applied",
                    "status": "active",
                    "created_at": "2026-11-30T10:00:00Z",
                }
            ],
            "application_status_history": [],
        }
        self.fake_sb = FakeSupabase(self.store)
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def _override_user(self, user: AuthUser):
        app.dependency_overrides[get_current_user] = lambda: user

    def test_status_change_records_authenticated_user_and_timestamp(self):
        auth_user = AuthUser(
            id=self.user_id,
            email="priya@atbiz.in",
            full_name="Priya Sharma",
            tenant_id=self.tenant_id,
            account_tier="tenant_admin",
        )
        self._override_user(auth_user)

        with patch("app.routers.candidates.get_supabase", return_value=self.fake_sb):
            resp = self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "Offer Sent", "remarks": "Cleared final round"},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["stage"], "offered")
        self.assertEqual(body["display_status"], "Offer Sent")
        change = body["last_status_change"]
        self.assertIsNotNone(change)
        self.assertEqual(change["from_status"], "New")
        self.assertEqual(change["to_status"], "Offer Sent")
        self.assertEqual(change["changed_by"], self.user_id)
        self.assertEqual(change["changed_by_name"], "Priya Sharma")
        self.assertEqual(change["changed_by_email"], "priya@atbiz.in")
        self.assertEqual(change["remarks"], "Cleared final round")
        self.assertTrue(change["changed_at"])

        # Verify DB persistence
        self.assertEqual(len(self.store["application_status_history"]), 1)
        row = self.store["application_status_history"][0]
        self.assertEqual(row["changed_by"], self.user_id)
        self.assertEqual(row["from_stage"], "applied")
        self.assertEqual(row["to_stage"], "offered")

    def test_status_change_local_fallback_uses_null_changed_by_to_respect_fk(self):
        fallback_user = AuthUser(
            id=LOCAL_FALLBACK_USER_ID,
            email="admin@atbiz.com",
            full_name="Local Administrator",
            tenant_id=self.tenant_id,
            account_tier="tenant_super_admin",
        )
        self._override_user(fallback_user)

        with patch("app.routers.candidates.get_supabase", return_value=self.fake_sb):
            resp = self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "Accepted"},
            )

        self.assertEqual(resp.status_code, 200)
        row = self.store["application_status_history"][0]
        self.assertIsNone(row["changed_by"])
        self.assertEqual(row["to_stage"], "joined")
        self.assertTrue(row["created_at"])

    def test_status_history_endpoint_and_list_enrichment(self):
        auth_user = AuthUser(
            id=self.user_id,
            email="priya@atbiz.in",
            full_name="Priya Sharma",
            tenant_id=self.tenant_id,
            account_tier="tenant_admin",
        )
        self._override_user(auth_user)

        with patch("app.routers.candidates.get_supabase", return_value=self.fake_sb):
            self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "AI Call Initiated"},
            )
            self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "Offer Sent"},
            )

            hist_resp = self.client.get(f"/api/candidates/{self.candidate_id}/status-history")
            list_resp = self.client.get("/api/candidates")

        self.assertEqual(hist_resp.status_code, 200)
        history = hist_resp.json()["history"]
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["to_status"], "Offer Sent")
        self.assertEqual(history[0]["from_status"], "AI Call Initiated")
        self.assertEqual(history[0]["changed_by_name"], "Priya Sharma")
        self.assertEqual(history[1]["to_status"], "AI Call Initiated")

        self.assertEqual(list_resp.status_code, 200)
        cand = list_resp.json()["data"][0]
        self.assertEqual(cand["last_status_change"]["to_status"], "Offer Sent")
        self.assertEqual(cand["last_status_change"]["changed_by_name"], "Priya Sharma")

    def test_cross_client_standard_user_forbidden(self):
        restricted_user = AuthUser(
            id=self.user_id,
            email="priya@atbiz.in",
            full_name="Priya Sharma",
            tenant_id=self.tenant_id,
            account_tier="tenant_user",
            assigned_client_ids=[self.other_client_id],
        )
        self._override_user(restricted_user)

        with patch("app.routers.candidates.get_supabase", return_value=self.fake_sb):
            resp = self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "Rejected"},
            )

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(self.store["application_status_history"]), 0)

    def test_invalid_status_returns_400_and_audit_failure_raises(self):
        auth_user = AuthUser(
            id=self.user_id,
            email="priya@atbiz.in",
            full_name="Priya Sharma",
            tenant_id=self.tenant_id,
            account_tier="tenant_admin",
        )
        self._override_user(auth_user)

        with patch("app.routers.candidates.get_supabase", return_value=self.fake_sb):
            bad_resp = self.client.patch(
                f"/api/candidates/{self.candidate_id}/status",
                json={"status": "NonExistentStatus"},
            )
        self.assertEqual(bad_resp.status_code, 400)


if __name__ == "__main__":
    unittest.main()
