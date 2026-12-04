import os
import unittest
from unittest.mock import MagicMock, patch
from fastapi import HTTPException
from fastapi.testclient import TestClient

from main import app
from app.dependencies.auth import AuthUser, get_current_user, resolve_tenant_id


class TestGetCurrentUserFailClosed(unittest.IsolatedAsyncioTestCase):
    async def test_missing_authorization_returns_401_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENVIRONMENT", None)
            os.environ.pop("ALLOW_INSECURE_LOCAL_AUTH", None)
            with patch("app.dependencies.auth.get_supabase", return_value=MagicMock()):
                with self.assertRaises(HTTPException) as ctx:
                    await get_current_user(authorization=None)
                self.assertEqual(ctx.exception.status_code, 401)
                self.assertEqual(ctx.exception.detail, "Missing or invalid Authorization header")

    async def test_empty_bearer_token_returns_401(self):
        with patch("app.dependencies.auth.get_supabase", return_value=MagicMock()):
            with self.assertRaises(HTTPException) as ctx:
                await get_current_user(authorization="Bearer   ")
            self.assertEqual(ctx.exception.status_code, 401)

    async def test_non_bearer_authorization_returns_401(self):
        with patch.dict(os.environ, {"ENVIRONMENT": "production", "ALLOW_INSECURE_LOCAL_AUTH": "true"}):
            with patch("app.dependencies.auth.get_supabase", return_value=MagicMock()):
                with self.assertRaises(HTTPException) as ctx:
                    await get_current_user(authorization="Basic dXNlcjpwYXNz")
                self.assertEqual(ctx.exception.status_code, 401)

    async def test_local_without_insecure_flag_returns_401(self):
        with patch.dict(os.environ, {"ENVIRONMENT": "local"}, clear=False):
            os.environ.pop("ALLOW_INSECURE_LOCAL_AUTH", None)
            with patch("app.dependencies.auth.get_supabase", return_value=MagicMock()):
                with self.assertRaises(HTTPException) as ctx:
                    await get_current_user(authorization=None)
                self.assertEqual(ctx.exception.status_code, 401)

    async def test_local_with_insecure_flag_returns_local_admin(self):
        with patch.dict(os.environ, {"ENVIRONMENT": "local", "ALLOW_INSECURE_LOCAL_AUTH": "true"}):
            with patch("app.dependencies.auth.get_supabase", return_value=MagicMock()):
                user = await get_current_user(authorization=None)
                self.assertEqual(user.account_tier, "tenant_super_admin")
                self.assertEqual(user.email, "admin@atbiz.com")


class TestCandidatesAndIngestSecurity(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_unauthenticated_candidates_and_ingest_routes_return_401(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENVIRONMENT", None)
            os.environ.pop("ALLOW_INSECURE_LOCAL_AUTH", None)
            endpoints = [
                ("GET", "/api/candidates/meta/tree"),
                ("GET", "/api/candidates"),
                ("POST", "/api/candidates/cand-1/notes"),
                ("GET", "/api/candidates/cand-1/resume"),
                ("GET", "/api/ingest/status"),
                ("POST", "/api/ingest/sync"),
                ("GET", "/api/ingest/runs"),
                ("GET", "/api/ingest/changes"),
                ("POST", "/api/ingest/changes/ack"),
            ]
            for method, path in endpoints:
                resp = self.client.request(method, path)
                self.assertEqual(resp.status_code, 401, f"{method} {path} should return 401")

    def test_non_admin_cannot_trigger_ingest_sync_or_runs(self):
        std_user = AuthUser(
            id="u-std",
            email="recruiter@atbiz.com",
            full_name="Recruiter",
            tenant_id="tenant-a",
            account_tier="tenant_user",
            assigned_client_ids=["client-1"],
            assigned_site_ids=["site-1"],
        )
        app.dependency_overrides[get_current_user] = lambda: std_user
        self.assertEqual(self.client.post("/api/ingest/sync").status_code, 403)
        self.assertEqual(self.client.get("/api/ingest/runs").status_code, 403)
        self.assertEqual(self.client.post("/api/ingest/init-drive-folders").status_code, 403)

    def test_resolve_tenant_id_ignores_query_override_for_non_developer(self):
        tenant_a_admin = AuthUser(
            id="u-admin",
            email="admin@a.com",
            full_name="Admin A",
            tenant_id="tenant-a",
            account_tier="tenant_admin",
        )
        self.assertEqual(resolve_tenant_id(tenant_a_admin, "tenant-b"), "tenant-a")

        dev_user = AuthUser(
            id="u-dev",
            email="dev@atbiz.com",
            full_name="Dev",
            tenant_id=None,
            account_tier="developer",
        )
        self.assertEqual(resolve_tenant_id(dev_user, "tenant-b"), "tenant-b")

    def test_non_admin_blocked_from_unassigned_site_on_list_and_resume(self):
        std_user = AuthUser(
            id="u-std",
            email="recruiter@atbiz.com",
            full_name="Recruiter",
            tenant_id="tenant-a",
            account_tier="tenant_user",
            assigned_client_ids=[],
            assigned_site_ids=["site-allowed"],
        )
        app.dependency_overrides[get_current_user] = lambda: std_user

        # Filtering by unassigned site -> 403
        resp = self.client.get("/api/candidates?site_id=site-forbidden")
        self.assertEqual(resp.status_code, 403)

        # Accessing resume for candidate at unassigned site -> 403
        fake_sb = MagicMock()
        fake_query = MagicMock()
        fake_query.select.return_value = fake_query
        fake_query.eq.return_value = fake_query
        fake_query.execute.return_value = MagicMock(
            data=[{"id": "app-1", "client_id": "client-other", "site_id": "site-forbidden"}]
        )
        fake_sb.table.return_value = fake_query
        with patch("app.routers.candidates.get_supabase", return_value=fake_sb):
            resume_resp = self.client.get("/api/candidates/cand-1/resume")
            self.assertEqual(resume_resp.status_code, 403)


if __name__ == "__main__":
    unittest.main()
