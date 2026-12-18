-- ==============================================================================
-- Migration 34 (Phase 4): Mobile OTP Sessions, Append-Only Punches,
-- NV (Not Verified) State & Streak Flags
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 1. employee_otp_sessions: Phone OTP login for field employees
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.employee_otp_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL REFERENCES public.employees(id) ON DELETE CASCADE,
    phone VARCHAR(24) NOT NULL,
    otp_hash VARCHAR(128) NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    verified_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_employee_otp_lookup
    ON public.employee_otp_sessions(tenant_id, employee_id, created_at DESC);

-- ------------------------------------------------------------------------------
-- 2. punches: Append-only punch ledger (server timestamp, lat/lng/accuracy/alt)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.punches (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL REFERENCES public.employees(id) ON DELETE CASCADE,
    attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE SET NULL,
    punch_type VARCHAR(8) NOT NULL CHECK (punch_type IN ('IN', 'OUT')),
    punched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lat NUMERIC(10, 7),
    lng NUMERIC(10, 7),
    accuracy_m NUMERIC(8, 2),
    altitude_m NUMERIC(8, 2),
    source VARCHAR(24) NOT NULL DEFAULT 'mobile_web' CHECK (source IN ('mobile_web', 'biometric', 'devosoft', 'manual')),
    geo_verified BOOLEAN NOT NULL DEFAULT FALSE,
    verification_reason TEXT,
    location_consent BOOLEAN NOT NULL DEFAULT FALSE,
    device_meta JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_punches_emp_time
    ON public.punches(tenant_id, employee_id, punched_at DESC);

CREATE OR REPLACE FUNCTION public.prevent_punches_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'punches is append-only: % is not allowed', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_punches_mutation ON public.punches;
CREATE TRIGGER trg_prevent_punches_mutation
    BEFORE UPDATE OR DELETE ON public.punches
    FOR EACH ROW
    EXECUTE FUNCTION public.prevent_punches_mutation();

-- ------------------------------------------------------------------------------
-- 3. Extend attendance_days for NV (Not Verified) state & approval tracking
-- ------------------------------------------------------------------------------
ALTER TABLE public.attendance_days
    DROP CONSTRAINT IF EXISTS attendance_days_status_check;

ALTER TABLE public.attendance_days
    ADD CONSTRAINT attendance_days_status_check
    CHECK (status IN ('P', 'H', 'A', 'L', 'WO', 'HOL', 'MP', 'NV'));

ALTER TABLE public.attendance_days
    ADD COLUMN IF NOT EXISTS verification_status VARCHAR(24) NOT NULL DEFAULT 'verified'
        CHECK (verification_status IN ('verified', 'not_verified', 'location_not_set', 'approved', 'rejected')),
    ADD COLUMN IF NOT EXISTS verification_reason TEXT,
    ADD COLUMN IF NOT EXISTS approved_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS approved_at TIMESTAMPTZ;

ALTER TABLE public.attendance_sites
    ADD COLUMN IF NOT EXISTS punch_go_live_date DATE;

ALTER TABLE public.attendance_monthly_summary
    ADD COLUMN IF NOT EXISTS nv_count INTEGER NOT NULL DEFAULT 0;

-- ------------------------------------------------------------------------------
-- 4. RLS Policies
-- ------------------------------------------------------------------------------
ALTER TABLE public.employee_otp_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.punches ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS employee_otp_sessions_tenant_isolation ON public.employee_otp_sessions;
CREATE POLICY employee_otp_sessions_tenant_isolation ON public.employee_otp_sessions
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS punches_tenant_isolation ON public.punches;
CREATE POLICY punches_tenant_isolation ON public.punches
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

COMMIT;
