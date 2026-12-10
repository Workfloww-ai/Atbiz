# SKILLS.md — Project Operational Skills & Workflows

> **Role:** Specialized operational guide, integration playbooks, and troubleshooting workflows for the **Lucid / AT BiZ** repository.
> **Authoritative Rules:** Always follow [AGENTS.md](AGENTS.md) for non-negotiable engineering principles, architecture contracts, and the **Strict Database Execution Boundary**. This file complements `AGENTS.md` and does not override it.

---

## A. Project Understanding

### Actual Repository Layout
- `atbiz-backend/` — FastAPI / Python backend (`main.py`, `app/config.py`, `app/database.py`, `app/dependencies/`, `app/routers/`, `app/services/`, `app/utils/`, `tests/`).
- `atbiz-frontend/` — Next.js 16 / React 19 / TypeScript frontend (`app/` App Router pages: `/`, `/login`, `/resume-desk`, `/offers`, `/team`; `src/components/`, `src/context/AuthContext.tsx`, `src/lib/supabase.ts`, `next.config.ts`).
- `database/migrations/` — Sequential PostgreSQL / Supabase SQL migrations (`01`–`13`).
- `start.sh` — Local launcher starting FastAPI (`127.0.0.1:8000`) and Next.js (`localhost:3000`).
- `RESUME_INGESTION_GUARDRAILS.md` — Guardrails for resume ingestion and parsing.

### Application Boundaries & Entry Points
- **Frontend (`atbiz-frontend`):** Presentation, Supabase Auth session (`src/context/AuthContext.tsx`), and API calls to relative `/api/:path*` routes. `next.config.ts` rewrites `/api/:path*` to `BACKEND_URL || NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000"`. Never call external voice/LLM APIs directly from browser code.
- **Backend (`atbiz-backend`):**
  - Entry point: `atbiz-backend/main.py` (FastAPI `lifespan` manages `scheduler` and shared `sarvam_service` `httpx.AsyncClient`; `request_correlation_middleware` attaches `X-Request-Id`; `/health` and `/health/ready` expose liveness and DB readiness).
  - Settings: `atbiz-backend/app/config.py` (`Settings` loading `.env`).
  - Auth & RBAC: `atbiz-backend/app/dependencies/auth.py` (`get_current_user`, `AuthUser`, `bearer_scheme`) and router-level permission guards (e.g. `require_screening_user`, `require_screening_admin`).
  - Routers (`atbiz-backend/app/routers/`): `ingest.py`, `candidates.py`, `whatsapp.py`, `users.py`, `offers.py`, `screening.py`.
- **Database (`database/migrations/` & Supabase):** Relational data, unique constraints, RLS policies, and private storage buckets (`voice-recordings`, offer assets).

---

## B. Development Skills

### Frontend Workflow (`atbiz-frontend/`)
- Install/run locally: `npm run dev` (port `3000`).
- Type-check: `npx tsc --noEmit` (must pass with `0` errors).
- Lint: `npm run lint` (ESLint).
- Production build: `npm run build` (note: if Turbopack encounters CSS/workspace-root issues locally, `npx next build --webpack` can be used to verify compilation).
- Keep all API calls relative (`/api/...`) so `next.config.ts` handles environment-specific backend routing.

### Backend Workflow (`atbiz-backend/`)
- Virtual environment: `/Users/khwaish/Desktop/atbiz/.venv/bin/python` (or `atbiz-backend/venv/bin/uvicorn`).
- Run locally: `PYTHONPATH=. uvicorn main:app --host 127.0.0.1 --port 8000 --reload`.
- Database client (`app/database.py`): `get_supabase()` returns a synchronous `supabase-py` `Client`. Inside `async def` handlers (`screening_service.py`, `main.py`), offload blocking Supabase calls with `await asyncio.to_thread(...)` while preserving exact sequential ordering.
- Logging (`app/utils/structured_logging.py`): Use `log_event(logger, level, operation, ...)` and `CloudRunJsonFormatter` (stdout JSON). Never log PII (phones, emails, names, transcripts), credentials, or provider names.
- User-facing errors: Always use friendly, Lucid/ATBIZ product-native wording (`calling service`, `screening`, `screening analytics`, `call recording`, `screening report`) — never expose provider names, raw tracebacks, or generic external-API phrasing.

---

## C. Supabase and Database Skills

**Mandatory Restriction (per [AGENTS.md](AGENTS.md)):**
- **Read-only inspection** (`SELECT`, schema inspection, `list_tables`, `list_migrations`, logs) is permitted across connected dev (`dev_atbiz` / `lhmcqiwjdgtszxyjvtuj`) and prod (`atbiz_prod` / `fgyymquxflityoqoeeml`) projects.
- **Never execute SQL writes, deletes, migrations, or schema changes directly** against any Supabase project (especially `atbiz_prod`) without explicit user approval.
- The agent prepares `.sql` migration files and reviews them for safety; **the user executes migrations**. Never bypass this via SQL Editor, RPCs, CLI, or direct Postgres connections.

### Migration & Schema Checklist
1. Inspect existing tables, columns, constraints, and indexes before drafting SQL (`information_schema.columns`, `pg_constraint`, `pg_indexes`).
2. Write additive, idempotent SQL (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`, `DROP POLICY IF EXISTS` + `CREATE POLICY`).
3. Verify RLS policies match backend authorization (`service_role` for backend writes; tenant-scoped `authenticated` policies using `is_developer()`, `get_current_tenant_id()`, `is_tenant_admin()`, `has_site_access()`).
4. Note that `08_sarvam_*`, `09_*`, `10_*`, `11_screening_*`, and `13_*` depend on the 4 core screening tables (`screening_cohorts`, `screening_cycles`, `screening_call_interactions`, `screening_webhook_events`) existing first.

---

## D. External Integrations

### 1. AI Voice Screening (`sarvam_service.py` & `screening_service.py`)
- **Dispatch flow (`POST /api/screening/trigger`):**
  1. `ScreeningService.trigger_screening_batch` acquires a per-tenant `asyncio.Lock` (`_get_dispatch_lock`), validates `+91` phone format, checks daily reservation (`screening_local_date` in `Asia/Kolkata`) and active cycle locks, inserts `screening_cohorts` (`processing`) + `screening_cycles` (`QUEUED`).
  2. `SarvamService.stream_cohort_users` sends `POST .../campaigns/{campaign_id}/cohorts/stream` via the lifespan-managed shared `httpx.AsyncClient` (`Limits(50, 20)`, `Timeout(connect=10, read=30, write=10, pool=5)`).
  3. Retries up to 2 times with jittered backoff + `Retry-After` **only** on pre-connection `ConnectError`/`Errno 11` or HTTP `429`/`502`/`503`/`504`. Post-connect uncertain errors (`ReadTimeout`, `ReadError`, `RemoteProtocolError`) never retry `POST`; they reconcile via paginated `find_cohort_by_name` and lock as `RECONCILIATION_PENDING` if unresolved.
  4. On `200 OK` with `cohort_id`, cycles move to `IN_PROGRESS`; if `cohort_id` is missing, cycles are safely `CANCELLED`.
- **Webhooks (`POST /api/screening/webhooks/sarvam` & `/api/webhooks/sarvam`):**
  - Enforces `SARVAM_WEBHOOK_AUTH_MODE` (`signed` HMAC-SHA256 via `Sarvam-Signature` + `Sarvam-Timestamp` 300s window, or `inline_token`), failing closed (`401`).
  - Sanitizes payloads (`pii_sanitizer.py`), enforces `attempt_id` idempotency (`uq_screening_interactions_attempt_id`), prevents terminal status regression (`COMPLETED`/`FAILED` cannot revert to `RINGING`), and persists `screening_results` + `voice_recordings`.
- **Analytics & Reports (`analytics_sync_service.py` & `report_builder.py`):**
  - `ANALYTICS_SYNC_ENABLED` (`false` by default) controls the 10-minute background loop in `scheduler.py`; `sync_window` uses an in-process `asyncio.Lock` to prevent overlapping runs and tracks resumable pagination in `screening_analytics_sync_state`.
  - `normalize_recommendation` (`app/utils/interaction_status.py`) maps `shortlist`/`ready`/`proceed`/`pass`/`selected` → `shortlist`, `hold` → `hold`, and `reject`/`not ready`/`not_ready`/`fail`/`rejected` → `reject`, reading `recommendation`, `final_recommendation`, and `recruitment_recommendation`.
  - `report_builder.py` builds deterministic reports from structured output variables; optional Gemini (`GEMINI_API_KEY`, `GEMINI_MODEL`) only copy-edits `executive_summary` and never alters `recommendation` or requirement statuses.
  - Voice recordings are stored in the private `voice-recordings` Supabase Storage bucket and served via short-lived signed URLs.

### 2. Other Verified Repo Integrations
- **Google Drive (`gdrive_service.py`, `ingestion_service.py`, `resume_parser.py`):** 6-hour scheduled sync + watch state (`11_gdrive_watch_and_change_events.sql`) for resume ingestion.
- **WhatsApp (`whatsapp.py`, `whatsapp_service.py`):** Meta Cloud API & Dovesoft webhook/message handling.
- **Email / Offers (`email_service.py`, `offers.py`, `offer_pdf_service.py`):** Resend API (`RESEND_API_KEY`) and PDF offer generation (`reportlab` / `weasyprint`).

---

## E. Testing and Verification

- **Backend tests:**
  ```bash
  /Users/khwaish/Desktop/atbiz/.venv/bin/python -m pytest atbiz-backend/tests/ -v
  ```
  Covers PII redaction, recommendation normalization, analytics sync & quarantine, auth/RBAC, `Errno 11` / `429` / `502`–`504` retries, paginated cohort lookup, `reconcile_stale_cycles`, concurrent triggers, `/health` & `/health/ready`, signed webhooks, `force_rescreen`, `httpx.MockTransport` lifecycle, `23505` conflict handling, and Cloud Run JSON logging.
- **Frontend checks:**
  ```bash
  cd atbiz-frontend && npx tsc --noEmit && npm run lint
  ```
- Always use mocks/fakes (`_FakeSupabase`, `httpx.MockTransport`) in automated tests — never trigger live outbound calls or write to real Supabase databases.

---

## F. Deployment Skills

- **Frontend (Vercel, `main` branch):**
  - Required env vars: `BACKEND_URL` (Cloud Run URL, no trailing slash), `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
  - Redeploy Vercel whenever `BACKEND_URL` or `next.config.ts` changes.
- **Backend (Google Cloud Run, `main` branch):**
  - Probes: Liveness `GET /health`, Readiness `GET /health/ready`.
  - Scaling: Deploy with `--max-instances=1` initially so in-process `_dispatch_locks` (`force_rescreen`) and `_sync_lock` provide complete concurrency safety.
  - Critical env vars: `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `DEFAULT_TENANT_ID`, `SARVAM_API_KEY`, `SARVAM_ORG_ID`, `SARVAM_WORKSPACE_ID`, `SARVAM_APP_ID`, `SARVAM_CAMPAIGN_ID`, `SARVAM_WEBHOOK_AUTH_MODE=signed`, `SARVAM_SIGNING_SECRET`, `FRONTEND_URL`, `CORS_ORIGINS`, `ANALYTICS_SYNC_ENABLED=true`, `ANALYTICS_SYNC_INTERVAL_MINUTES=10`.
  - Optional external scheduling: Cloud Scheduler calling `POST <CLOUD_RUN_URL>/api/screening/analytics/sync` every 10 minutes.
- **Webhook URL:** Point the calling service webhook to `https://<CLOUD_RUN_URL>/api/screening/webhooks/sarvam` (never to `.supabase.co`). Never deploy, rotate secrets, or trigger live calls without explicit user approval.

---

## G. Troubleshooting Playbooks

1. **Cycle stuck in `IN_PROGRESS` with `interaction_id: null`:**
   - **Locally:** Webhooks cannot reach `127.0.0.1` and `ANALYTICS_SYNC_ENABLED` defaults to `false`. Run `POST /api/screening/analytics/sync` (`{"lookback_days": 1, "resume": false}`) or set `ANALYTICS_SYNC_ENABLED=true`.
   - **In Prod:** Check `GET /api/screening/cohorts/stuck` (admin), verify webhook URL points to Cloud Run (not `.supabase.co`), and verify `SARVAM_WEBHOOK_AUTH_MODE=signed` matches the webhook's signing secret (`401` if mismatched).
2. **Stale `QUEUED` or `RECONCILIATION_PENDING` cycles:**
   - Run `POST /api/screening/cohorts/reconcile-pending` (admin). It checks `find_cohort_by_name` and only cancels cycles when a complete paginated `200 OK` lookup confirms absence.
3. **`Recommendation` shows `Not Available` despite completed call:**
   - Check `screening_call_interactions.raw_payload->'output_agent_variables'` (`recommendation`, `final_recommendation`, or `recruitment_recommendation`) and verify the value is in `RECOMMENDATION_MAP` (`Ready` / `Not Ready` / `Hold` / `Shortlist` / `Reject`). Regenerate stored reports via `POST /api/screening/reports/backfill-webhooks?force_regenerate=true`.
4. **Transient `[Errno 11] Resource temporarily unavailable` on Cloud Run:**
   - Caused by OS `EAGAIN` during outbound DNS/TCP setup. Handled by the shared `httpx.AsyncClient` pool and pre-connection retry in `sarvam_service.py` + `is_network_uncertainty` reconciliation in `screening_service.py`.
5. **Cloud Run logs not showing structured fields or leaking secrets:**
   - Ensure `configure_cloud_run_logging()` is called in `main.py` and use `log_event(...)` from `app/utils/structured_logging.py`.
