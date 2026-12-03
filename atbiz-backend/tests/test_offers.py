import unittest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient

from main import app
from app.dependencies.auth import AuthUser, get_current_user
from app.services.offer_pdf_service import compute_annexure_a_totals, generate_offer_pdf_bytes


class FakeQuery:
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
        self._limit = None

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

    def delete(self):
        self._op = "delete"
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

    def limit(self, n):
        self._limit = n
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
            new_row = dict(self._payload)
            new_row.setdefault("id", f"{self.table_name}-{len(rows) + 1}")
            new_row.setdefault("created_at", "2026-12-01T10:00:00+00:00")
            rows.append(new_row)
            return MagicMock(data=[new_row], count=1)

        matched = [r for r in rows if self._matches(r)]

        if self._op == "update":
            for r in matched:
                r.update(self._payload)
            return MagicMock(data=matched, count=len(matched))

        if self._op == "delete":
            self.store[self.table_name] = [r for r in rows if not self._matches(r)]
            return MagicMock(data=matched, count=len(matched))

        if self._order_col:
            matched.sort(key=lambda r: r.get(self._order_col) or "", reverse=self._order_desc)

        total = len(matched)
        if self._range:
            start, end = self._range
            matched = matched[start : end + 1]
        if self._limit is not None:
            matched = matched[: self._limit]

        return MagicMock(data=matched, count=total)


class FakeBucket:
    def __init__(self, files_store: dict):
        self.files_store = files_store

    def upload(self, path: str, file: bytes, file_options=None):
        self.files_store[path] = file
        return {"Key": path}

    def download(self, path: str) -> bytes:
        return self.files_store[path]

    def create_signed_url(self, path: str, expires_in: int):
        return {"signedURL": f"https://example.supabase.co/storage/v1/object/sign/offer-letters/{path}?token=abc"}

    def remove(self, paths):
        for p in paths:
            self.files_store.pop(p, None)
        return {"removed": paths}


class FakeStorage:
    def __init__(self):
        self.buckets = ["offer-letters"]
        self.files = {}

    def list_buckets(self):
        return [{"name": b} for b in self.buckets]

    def create_bucket(self, name: str, options=None):
        self.buckets.append(name)

    def from_(self, name: str):
        return FakeBucket(self.files)


class FakeSupabase:
    def __init__(self, store: dict):
        self.store = store
        self.storage = FakeStorage()

    def table(self, name: str) -> FakeQuery:
        return FakeQuery(name, self.store)


class TestOfferManagement(unittest.TestCase):
    def setUp(self):
        self.tenant_id = "a0000000-0000-0000-0000-000000000001"
        self.client_id = "c0000000-0000-0000-0000-000000000001"
        self.other_client_id = "c0000000-0000-0000-0000-000000000002"
        self.site_id = "s0000000-0000-0000-0000-000000000001"
        self.admin_id = "u0000000-0000-0000-0000-000000000011"
        self.candidate_id = "cand-1"
        self.app_id = "app-1"

        self.store = {
            "tenants": [{"id": self.tenant_id, "name": "AT BiZ Workforce Solutions Ltd."}],
            "clients": [{"id": self.client_id, "name": "RIL", "code": "RIL"}],
            "client_sites": [{"id": self.site_id, "site_name": "Delhi NCR", "state": "Delhi"}],
            "profiles": [{"id": self.admin_id, "full_name": "HR Admin", "email": "hr@atbiz.in"}],
            "candidates": [
                {
                    "id": self.candidate_id,
                    "tenant_id": self.tenant_id,
                    "first_name": "Aarav",
                    "last_name": "Mehta",
                    "email": "aarav@example.com",
                    "phone": "+919876543210",
                    "location": "Delhi",
                }
            ],
            "applications": [
                {
                    "id": self.app_id,
                    "tenant_id": self.tenant_id,
                    "candidate_id": self.candidate_id,
                    "client_id": self.client_id,
                    "site_id": self.site_id,
                    "stage": "interviewed",
                    "status": "active",
                }
            ],
            "application_status_history": [],
            "offer_templates": [],
            "offers": [],
            "offer_documents": [],
            "offer_status_history": [],
            "offer_email_logs": [],
        }
        self.fake_sb = FakeSupabase(self.store)
        self.client = TestClient(app)

        self.admin_user = AuthUser(
            id=self.admin_id,
            email="hr@atbiz.in",
            full_name="HR Admin",
            tenant_id=self.tenant_id,
            account_tier="tenant_admin",
        )
        app.dependency_overrides[get_current_user] = lambda: self.admin_user

    def tearDown(self):
        app.dependency_overrides.clear()

    def test_generate_offer_pdf_bytes_produces_valid_pdf(self):
        pdf_bytes, md5_hex = generate_offer_pdf_bytes(
            {
                "id": "12345678-abcd-efgh",
                "candidate_name": "Aarav Mehta",
                "candidate_email": "aarav@example.com",
                "candidate_phone": "+919876543210",
                "designation": "Site Supervisor",
                "client_name": "RIL",
                "site_name": "Delhi NCR",
                "organization_name": "AT BiZ Workforce Solutions Ltd.",
                "gross_salary_monthly": 28000,
                "ctc_annual": 336000,
                "salary_breakup": {"Basic Pay": 14000, "HRA": 7000, "Special Allowance": 7000},
                "joining_date": "2026-12-15",
                "valid_until": "2026-12-08T23:59:59+00:00",
            }
        )
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1."))
        self.assertEqual(len(md5_hex), 32)

    def test_atbiz_default_offer_pdf_and_annexure_a(self):
        import pymupdf

        breakup = {
            "_salutation": "Ms.",
            "_candidate_location": "Gwalior, Madhya Pradesh",
            "_offer_date": "2026-12-02",
            "_annexure_a": {
                "rows": {
                    "basic": {"monthly": 15000, "annual": 180000},
                    "hra": {"monthly": 6000, "annual": 72000},
                    "bonus_a": {"monthly": 1000, "annual": 12000},
                    "additional_allowance": {"monthly": 3000, "annual": 36000},
                    "emp_pf": {"monthly": 1800, "annual": 21600},
                    "emp_esic": {"monthly": 188, "annual": 2256},
                    "professional_tax": {"monthly": 200, "annual": 2400},
                    "emp_lwf": {"monthly": 20, "annual": 240},
                    "empr_pf": {"monthly": 1800, "annual": 21600},
                    "empr_esic": {"monthly": 812, "annual": 9744},
                    "empr_lwf": {"monthly": 40, "annual": 480},
                    "empr_medical_insurance": {"monthly": 500, "annual": 6000},
                    "empr_term_insurance": {"monthly": 200, "annual": 2400},
                    "bonus_d": {"monthly": 1000, "annual": 12000},
                }
            },
        }
        totals = compute_annexure_a_totals(breakup)
        self.assertEqual(totals["A"]["monthly"], 25000.0)
        self.assertEqual(totals["B"]["monthly"], 2208.0)
        self.assertEqual(totals["C"]["monthly"], 22792.0)
        self.assertEqual(totals["D"]["monthly"], 4352.0)
        self.assertEqual(totals["E"]["monthly"], 29352.0)
        self.assertEqual(totals["E"]["annual"], 352224.0)

        pdf_bytes, _ = generate_offer_pdf_bytes(
            {
                "id": "atbiz-test-1",
                "candidate_name": "Priya Sharma",
                "candidate_email": "priya@example.com",
                "candidate_phone": "9039052563",
                "candidate_address": "42 City Centre, Gwalior",
                "designation": "HR Executive",
                "client_name": "AT BiZ",
                "site_name": "Gwalior Site",
                "gross_salary_monthly": totals["A"]["monthly"],
                "ctc_annual": totals["E"]["annual"],
                "salary_breakup": breakup,
                "joining_date": "2026-12-15",
                "valid_until": "2026-12-10",
            }
        )
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        full_text = "\n".join(page.get_text("text") for page in doc)
        last_page_text = doc[-1].get_text("text")
        page_count = len(doc)
        doc.close()

        self.assertGreaterEqual(page_count, 6)
        self.assertIn("Offer Letter by AT BiZ Infra Pvt. Ltd.", full_text)
        self.assertIn("Ms. Priya Sharma", full_text)
        self.assertIn("Dear Ms. Priya,", full_text)
        self.assertIn("42 City Centre, Gwalior", full_text)
        self.assertIn("Gwalior, Madhya Pradesh", full_text)
        self.assertIn("9039052563", full_text)
        self.assertIn("priya@example.com", full_text)
        self.assertIn("15 Dec 2026", full_text)
        self.assertIn("HR Executive", full_text)
        self.assertIn("Gwalior Site", full_text)
        self.assertIn("Annexure", last_page_text)
        self.assertIn("25,000.00", last_page_text)
        self.assertIn("22,792.00", last_page_text)
        self.assertIn("352,224.00", last_page_text)

    def test_delete_offer_and_storage_cleanup(self):
        with patch("app.routers.offers.get_supabase", return_value=self.fake_sb):
            create_resp = self.client.post(
                "/api/offers",
                json={
                    "candidate_id": self.candidate_id,
                    "application_id": self.app_id,
                    "designation": "Site Supervisor",
                    "gross_salary_monthly": 25000,
                    "ctc_annual": 300000,
                    "joining_date": "2026-12-15",
                    "valid_until": "2026-12-10",
                    "generate_pdf": True,
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            offer_id = create_resp.json()["offer"]["id"]
            self.assertEqual(len(self.store["offers"]), 1)
            self.assertEqual(len(self.fake_sb.storage.files), 1)

            del_resp = self.client.delete(f"/api/offers/{offer_id}")
            self.assertEqual(del_resp.status_code, 200)
            self.assertEqual(del_resp.json()["deleted_id"], offer_id)
            self.assertEqual(len(self.store["offers"]), 0)
            self.assertEqual(len(self.fake_sb.storage.files), 0)

    def test_template_crud_and_permissions(self):
        with patch("app.routers.offers.get_supabase", return_value=self.fake_sb):
            create_resp = self.client.post(
                "/api/offers/templates",
                json={
                    "template_name": "RIL Standard Offer",
                    "client_id": self.client_id,
                    "content": "Welcome {{candidate_name}} as {{designation}} at {{site_name}}.\n\n{{salary_breakup_table}}",
                    "variables_schema": {"signatory_name": "Monika Goel", "signatory_title": "HR Head"},
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            tpl_id = create_resp.json()["template"]["id"]

            list_resp = self.client.get("/api/offers/templates")
            self.assertEqual(list_resp.status_code, 200)
            self.assertEqual(list_resp.json()["templates"][0]["client_name"], "RIL")

            patch_resp = self.client.patch(
                f"/api/offers/templates/{tpl_id}",
                json={"template_name": "RIL Field Offer v2"},
            )
            self.assertEqual(patch_resp.status_code, 200)
            self.assertEqual(patch_resp.json()["template"]["template_name"], "RIL Field Offer v2")

            # Non-admin with offers permission cannot delete templates
            std_user = AuthUser(
                id=self.admin_id,
                email="recruiter@atbiz.in",
                full_name="Recruiter",
                tenant_id=self.tenant_id,
                account_tier="tenant_user",
                assigned_client_ids=[self.client_id],
                assigned_modules=["offers"],
            )
            app.dependency_overrides[get_current_user] = lambda: std_user
            del_forbidden = self.client.delete(f"/api/offers/templates/{tpl_id}")
            self.assertEqual(del_forbidden.status_code, 403)

    def test_client_wise_pdf_layout_logo_and_preview(self):
        import io
        from PIL import Image as PILImage

        img_buf = io.BytesIO()
        PILImage.new("RGB", (40, 20), color=(15, 23, 42)).save(img_buf, format="PNG")
        png_bytes = img_buf.getvalue()

        with patch("app.routers.offers.get_supabase", return_value=self.fake_sb):
            # 1. Create client-specific template with custom pdf_layout
            create_resp = self.client.post(
                "/api/offers/templates",
                json={
                    "template_name": "RIL Branded Format",
                    "client_id": self.client_id,
                    "content": "Dear {{candidate_name}}, welcome to {{client_name}}.",
                    "pdf_layout": {
                        "page_size": "LETTER",
                        "font_family": "Times-Roman",
                        "primary_color": "#991b1b",
                        "header_alignment": "center",
                        "header_title": "{{client_name}} Operations",
                        "footer_text": "Custom RIL Footer",
                    },
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            tpl = create_resp.json()["template"]
            tpl_id = tpl["id"]
            self.assertEqual(tpl["pdf_layout"]["primary_color"], "#991b1b")
            self.assertEqual(tpl["pdf_layout"]["page_size"], "LETTER")

            # 2. Upload client logo to Supabase Storage
            logo_resp = self.client.post(
                f"/api/offers/templates/{tpl_id}/logo",
                files={"file": ("ril_logo.png", png_bytes, "image/png")},
            )
            self.assertEqual(logo_resp.status_code, 200)
            self.assertIn("logo.png", logo_resp.json()["logo_storage_path"])

            # 3. Preview PDF with client layout & embedded logo
            prev_resp = self.client.post(
                "/api/offers/templates/preview-pdf",
                json={
                    "content": tpl["content"],
                    "pdf_layout": tpl["pdf_layout"],
                    "client_id": self.client_id,
                    "template_id": tpl_id,
                },
            )
            self.assertEqual(prev_resp.status_code, 200)
            self.assertEqual(prev_resp.headers["content-type"], "application/pdf")
            self.assertTrue(prev_resp.content.startswith(b"%PDF-1."))

            # 4. Generate actual offer using the client's saved template & logo
            offer_resp = self.client.post(
                "/api/offers",
                json={
                    "candidate_id": self.candidate_id,
                    "template_id": tpl_id,
                    "designation": "Lobby Assistant",
                    "gross_salary_monthly": 22000,
                    "ctc_annual": 264000,
                    "joining_date": "2026-12-20",
                    "valid_until": "2026-12-12",
                    "generate_pdf": True,
                },
            )
            self.assertEqual(offer_resp.status_code, 201)
            offer_id = offer_resp.json()["offer"]["id"]
            doc_resp = self.client.get(f"/api/offers/{offer_id}/document")
            self.assertEqual(doc_resp.status_code, 200)
            self.assertTrue(doc_resp.content.startswith(b"%PDF-1."))

    def test_offer_create_pdf_send_email_and_accept_lifecycle(self):
        with patch("app.routers.offers.get_supabase", return_value=self.fake_sb):
            # 1. Create offer with immediate PDF generation
            create_resp = self.client.post(
                "/api/offers",
                json={
                    "candidate_id": self.candidate_id,
                    "designation": "Site Supervisor",
                    "gross_salary_monthly": 28000,
                    "ctc_annual": 336000,
                    "salary_breakup": {"Basic Pay": 14000, "HRA": 14000},
                    "joining_date": "2026-12-15",
                    "valid_until": "2026-12-10",
                    "generate_pdf": True,
                },
            )
            self.assertEqual(create_resp.status_code, 201)
            offer_id = create_resp.json()["offer"]["id"]
            self.assertEqual(create_resp.json()["offer"]["offer_status"], "generated")
            self.assertEqual(len(self.store["offer_documents"]), 1)
            self.assertEqual(len(self.fake_sb.storage.files), 1)

            # 2. Download streamed PDF
            doc_resp = self.client.get(f"/api/offers/{offer_id}/document")
            self.assertEqual(doc_resp.status_code, 200)
            self.assertEqual(doc_resp.headers["content-type"], "application/pdf")
            self.assertTrue(doc_resp.content.startswith(b"%PDF-1."))

            # 3. Send offer via Resend (mocked)
            with patch(
                "app.routers.offers.EmailService.send_offer_email",
                return_value={
                    "success": True,
                    "delivery_status": "sent",
                    "provider_message_id": "re_msg_123",
                    "subject": "Offer of Employment: Site Supervisor",
                    "error": None,
                },
            ) as mock_send:
                send_resp = self.client.post(
                    f"/api/offers/{offer_id}/send",
                    json={"recipient_email": "aarav@example.com"},
                )

            self.assertEqual(send_resp.status_code, 200)
            self.assertEqual(send_resp.json()["offer_status"], "sent")
            self.assertTrue(mock_send.called)
            self.assertTrue(mock_send.call_args.kwargs["pdf_bytes"].startswith(b"%PDF-1."))
            self.assertEqual(len(self.store["offer_email_logs"]), 1)
            self.assertEqual(self.store["offer_email_logs"][0]["delivery_status"], "sent")
            self.assertEqual(self.store["applications"][0]["stage"], "offered")

            # 4. Mark Accepted -> syncs application to onboarding
            acc_resp = self.client.patch(
                f"/api/offers/{offer_id}/status",
                json={"offer_status": "accepted", "reason": "Signed copy received"},
            )
            self.assertEqual(acc_resp.status_code, 200)
            self.assertEqual(acc_resp.json()["offer_status"], "accepted")
            self.assertEqual(self.store["applications"][0]["stage"], "onboarding")

            # 5. Fetch full detail & audit history
            detail_resp = self.client.get(f"/api/offers/{offer_id}")
            self.assertEqual(detail_resp.status_code, 200)
            detail = detail_resp.json()
            self.assertEqual(len(detail["status_history"]), 4)  # draft -> generated -> sent -> accepted
            self.assertEqual(len(detail["email_logs"]), 1)
            self.assertEqual(detail["email_logs"][0]["sent_by_name"], "HR Admin")

    def test_expire_overdue_and_module_access_guards(self):
        # Insert an overdue offer
        self.store["offers"].append({
            "id": "offer-overdue-1",
            "tenant_id": self.tenant_id,
            "application_id": self.app_id,
            "client_id": self.client_id,
            "site_id": self.site_id,
            "designation": "Technician",
            "gross_salary_monthly": 18000,
            "ctc_annual": 216000,
            "salary_breakup": {},
            "joining_date": "2026-11-25",
            "valid_until": "2025-01-01T00:00:00+00:00",
            "offer_status": "sent",
            "created_at": "2025-01-01T00:00:00+00:00",
        })

        with patch("app.routers.offers.get_supabase", return_value=self.fake_sb):
            exp_resp = self.client.post("/api/offers/expire-overdue")
            self.assertEqual(exp_resp.status_code, 200)
            self.assertEqual(exp_resp.json()["expired_count"], 1)
            self.assertEqual(self.store["offers"][0]["offer_status"], "expired")

            # User without offers permission is denied
            no_mod_user = AuthUser(
                id=self.admin_id,
                email="other@atbiz.in",
                full_name="Other",
                tenant_id=self.tenant_id,
                account_tier="tenant_user",
                assigned_client_ids=[self.client_id],
                assigned_modules=["resume_desk"],
            )
            app.dependency_overrides[get_current_user] = lambda: no_mod_user
            denied = self.client.get("/api/offers")
            self.assertEqual(denied.status_code, 403)

            # User with offers permission but different client is denied on offer detail
            cross_client_user = AuthUser(
                id=self.admin_id,
                email="otherclient@atbiz.in",
                full_name="Other Client",
                tenant_id=self.tenant_id,
                account_tier="tenant_user",
                assigned_client_ids=[self.other_client_id],
                assigned_modules=["offers"],
            )
            app.dependency_overrides[get_current_user] = lambda: cross_client_user
            denied_detail = self.client.get("/api/offers/offer-overdue-1")
            self.assertEqual(denied_detail.status_code, 403)


if __name__ == "__main__":
    unittest.main()
