-- ==============================================================================
-- Migration 32 (Phase 2): Monthly Attendance Grid, Weekly Offs, Holidays,
-- Outbox, Immutable Audit & Atomic Marking RPC
-- Does NOT drop any tables from Migrations 04 or 29.
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 1. Extend attendance_sites with editable weekly_off_days (default Sunday)
-- ------------------------------------------------------------------------------
ALTER TABLE public.attendance_sites
    ADD COLUMN IF NOT EXISTS weekly_off_days JSONB NOT NULL DEFAULT '["SUN"]'::jsonb;

-- ------------------------------------------------------------------------------
-- 2. site_holidays: Per-tenant / client / site holidays
--    Unique index includes COALESCE(client_id, zero-uuid) so two clients can
--    have a holiday on the same date.
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.site_holidays (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    client_id UUID REFERENCES public.clients(id) ON DELETE CASCADE,
    attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    holiday_date DATE NOT NULL,
    name VARCHAR(150) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_site_holidays_tenant_client_site_date
    ON public.site_holidays (
        tenant_id,
        COALESCE(client_id, '00000000-0000-0000-0000-000000000000'::uuid),
        COALESCE(attendance_site_id, '00000000-0000-0000-0000-000000000000'::uuid),
        holiday_date
    );

-- ------------------------------------------------------------------------------
-- 3. event_outbox: Idempotent onboarding -> attendance assignment outbox
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.event_outbox (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    event_type VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(150) NOT NULL,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processed', 'failed')),
    processed_at TIMESTAMPTZ,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_event_outbox_idempotency UNIQUE (tenant_id, event_type, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_event_outbox_status
    ON public.event_outbox(tenant_id, status, created_at);

-- ------------------------------------------------------------------------------
-- 4. attendance_days: One record per employee per day
--    Unique on (tenant_id, employee_id, attendance_date).
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance_days (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL REFERENCES public.employees(id) ON DELETE CASCADE,
    assignment_id UUID REFERENCES public.employee_assignments(id) ON DELETE SET NULL,
    client_id UUID NOT NULL,
    attendance_site_id UUID NOT NULL REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    attendance_date DATE NOT NULL,
    status VARCHAR(8) NOT NULL CHECK (status IN ('P', 'H', 'A', 'L', 'WO', 'HOL', 'MP')),
    in_time TIMESTAMPTZ,
    out_time TIMESTAMPTZ,
    is_late BOOLEAN NOT NULL DEFAULT FALSE,
    flags JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_manual BOOLEAN NOT NULL DEFAULT FALSE,
    manual_reason TEXT,
    marked_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    rule_version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_attendance_days_emp_date UNIQUE (tenant_id, employee_id, attendance_date)
);

CREATE INDEX IF NOT EXISTS idx_attendance_days_site_date
    ON public.attendance_days(tenant_id, attendance_site_id, attendance_date);

CREATE INDEX IF NOT EXISTS idx_attendance_days_emp_date
    ON public.attendance_days(tenant_id, employee_id, attendance_date);

-- ------------------------------------------------------------------------------
-- 5. attendance_audit: Immutable audit log (blocks UPDATE and DELETE via trigger)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance_audit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    attendance_day_id UUID NOT NULL REFERENCES public.attendance_days(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL,
    attendance_site_id UUID NOT NULL,
    attendance_date DATE NOT NULL,
    previous_status VARCHAR(8),
    new_status VARCHAR(8) NOT NULL,
    reason TEXT NOT NULL,
    actor_user_id UUID NOT NULL REFERENCES public.profiles(id),
    actor_tier VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_attendance_audit_day
    ON public.attendance_audit(tenant_id, attendance_day_id, created_at DESC);

CREATE OR REPLACE FUNCTION public.prevent_attendance_audit_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'attendance_audit is immutable: % is not allowed', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_attendance_audit_mutation ON public.attendance_audit;
CREATE TRIGGER trg_prevent_attendance_audit_mutation
    BEFORE UPDATE OR DELETE ON public.attendance_audit
    FOR EACH ROW
    EXECUTE FUNCTION public.prevent_attendance_audit_mutation();

-- ------------------------------------------------------------------------------
-- 6. attendance_monthly_summary: Cached monthly counters per employee + site
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance_monthly_summary (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL REFERENCES public.employees(id) ON DELETE CASCADE,
    attendance_site_id UUID NOT NULL REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    month_key VARCHAR(7) NOT NULL,
    p_count INTEGER NOT NULL DEFAULT 0,
    h_count INTEGER NOT NULL DEFAULT 0,
    a_count INTEGER NOT NULL DEFAULT 0,
    l_count INTEGER NOT NULL DEFAULT 0,
    wo_count INTEGER NOT NULL DEFAULT 0,
    hol_count INTEGER NOT NULL DEFAULT 0,
    mp_count INTEGER NOT NULL DEFAULT 0,
    flags_count INTEGER NOT NULL DEFAULT 0,
    attendance_pct NUMERIC(5, 1),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_attendance_monthly_summary UNIQUE (tenant_id, employee_id, attendance_site_id, month_key)
);

-- ------------------------------------------------------------------------------
-- 7. Atomic RPC: mark_attendance_day
--    Upserts attendance_days, inserts attendance_audit, and updates
--    attendance_monthly_summary in one database transaction.
-- ------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.mark_attendance_day(
    p_tenant_id UUID,
    p_employee_id UUID,
    p_assignment_id UUID,
    p_client_id UUID,
    p_attendance_site_id UUID,
    p_attendance_date DATE,
    p_status VARCHAR(8),
    p_is_late BOOLEAN,
    p_flags JSONB,
    p_reason TEXT,
    p_actor_user_id UUID,
    p_actor_tier VARCHAR(32)
)
RETURNS TABLE (
    day_id UUID,
    previous_status VARCHAR(8),
    new_status VARCHAR(8),
    month_key VARCHAR(7),
    p_count INTEGER,
    h_count INTEGER,
    a_count INTEGER,
    l_count INTEGER,
    attendance_pct NUMERIC(5, 1)
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    v_prev_status VARCHAR(8);
    v_day_id UUID;
    v_month_key VARCHAR(7);
    v_month_start DATE;
    v_month_end DATE;
    v_p INTEGER;
    v_h INTEGER;
    v_a INTEGER;
    v_l INTEGER;
    v_wo INTEGER;
    v_hol INTEGER;
    v_mp INTEGER;
    v_flags INTEGER;
    v_denom NUMERIC;
    v_pct NUMERIC(5, 1);
BEGIN
    SELECT ad.id, ad.status
      INTO v_day_id, v_prev_status
      FROM public.attendance_days ad
     WHERE ad.tenant_id = p_tenant_id
       AND ad.employee_id = p_employee_id
       AND ad.attendance_date = p_attendance_date
     FOR UPDATE;

    INSERT INTO public.attendance_days (
        tenant_id,
        employee_id,
        assignment_id,
        client_id,
        attendance_site_id,
        attendance_date,
        status,
        is_late,
        flags,
        is_manual,
        manual_reason,
        marked_by,
        updated_at
    )
    VALUES (
        p_tenant_id,
        p_employee_id,
        p_assignment_id,
        p_client_id,
        p_attendance_site_id,
        p_attendance_date,
        p_status,
        COALESCE(p_is_late, FALSE),
        COALESCE(p_flags, '[]'::jsonb),
        TRUE,
        p_reason,
        p_actor_user_id,
        now()
    )
    ON CONFLICT (tenant_id, employee_id, attendance_date)
    DO UPDATE SET
        assignment_id = EXCLUDED.assignment_id,
        client_id = EXCLUDED.client_id,
        attendance_site_id = EXCLUDED.attendance_site_id,
        status = EXCLUDED.status,
        is_late = EXCLUDED.is_late,
        flags = EXCLUDED.flags,
        is_manual = TRUE,
        manual_reason = EXCLUDED.manual_reason,
        marked_by = EXCLUDED.marked_by,
        updated_at = now()
    RETURNING id INTO v_day_id;

    INSERT INTO public.attendance_audit (
        tenant_id,
        attendance_day_id,
        employee_id,
        attendance_site_id,
        attendance_date,
        previous_status,
        new_status,
        reason,
        actor_user_id,
        actor_tier
    )
    VALUES (
        p_tenant_id,
        v_day_id,
        p_employee_id,
        p_attendance_site_id,
        p_attendance_date,
        v_prev_status,
        p_status,
        p_reason,
        p_actor_user_id,
        p_actor_tier
    );

    v_month_key := to_char(p_attendance_date, 'YYYY-MM');
    v_month_start := date_trunc('month', p_attendance_date)::date;
    v_month_end := (date_trunc('month', p_attendance_date) + interval '1 month - 1 day')::date;

    SELECT
        COUNT(*) FILTER (WHERE ad.status = 'P'),
        COUNT(*) FILTER (WHERE ad.status = 'H'),
        COUNT(*) FILTER (WHERE ad.status = 'A'),
        COUNT(*) FILTER (WHERE ad.status = 'L'),
        COUNT(*) FILTER (WHERE ad.status = 'WO'),
        COUNT(*) FILTER (WHERE ad.status = 'HOL'),
        COUNT(*) FILTER (WHERE ad.status = 'MP'),
        COUNT(*) FILTER (WHERE ad.is_late = TRUE OR jsonb_array_length(ad.flags) > 0)
      INTO v_p, v_h, v_a, v_l, v_wo, v_hol, v_mp, v_flags
      FROM public.attendance_days ad
     WHERE ad.tenant_id = p_tenant_id
       AND ad.employee_id = p_employee_id
       AND ad.attendance_site_id = p_attendance_site_id
       AND ad.attendance_date BETWEEN v_month_start AND v_month_end;

    v_denom := v_p + v_a + v_h;
    IF v_denom > 0 THEN
        v_pct := ROUND(((v_p + 0.5 * v_h) / v_denom) * 100.0, 1);
    ELSE
        v_pct := NULL;
    END IF;

    INSERT INTO public.attendance_monthly_summary (
        tenant_id,
        employee_id,
        attendance_site_id,
        month_key,
        p_count,
        h_count,
        a_count,
        l_count,
        wo_count,
        hol_count,
        mp_count,
        flags_count,
        attendance_pct,
        updated_at
    )
    VALUES (
        p_tenant_id,
        p_employee_id,
        p_attendance_site_id,
        v_month_key,
        v_p,
        v_h,
        v_a,
        v_l,
        v_wo,
        v_hol,
        v_mp,
        v_flags,
        v_pct,
        now()
    )
    ON CONFLICT ON CONSTRAINT uq_attendance_monthly_summary
    DO UPDATE SET
        p_count = EXCLUDED.p_count,
        h_count = EXCLUDED.h_count,
        a_count = EXCLUDED.a_count,
        l_count = EXCLUDED.l_count,
        wo_count = EXCLUDED.wo_count,
        hol_count = EXCLUDED.hol_count,
        mp_count = EXCLUDED.mp_count,
        flags_count = EXCLUDED.flags_count,
        attendance_pct = EXCLUDED.attendance_pct,
        updated_at = now();

    RETURN QUERY SELECT v_day_id, v_prev_status, p_status, v_month_key, v_p, v_h, v_a, v_l, v_pct;
END;
$$;

REVOKE ALL ON FUNCTION public.mark_attendance_day(UUID, UUID, UUID, UUID, UUID, DATE, VARCHAR, BOOLEAN, JSONB, TEXT, UUID, VARCHAR) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.mark_attendance_day(UUID, UUID, UUID, UUID, UUID, DATE, VARCHAR, BOOLEAN, JSONB, TEXT, UUID, VARCHAR) TO authenticated, service_role;

-- ------------------------------------------------------------------------------
-- 8. RLS Policies
-- ------------------------------------------------------------------------------
ALTER TABLE public.site_holidays ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.event_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_days ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_monthly_summary ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS site_holidays_tenant_isolation ON public.site_holidays;
CREATE POLICY site_holidays_tenant_isolation ON public.site_holidays
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS event_outbox_tenant_isolation ON public.event_outbox;
CREATE POLICY event_outbox_tenant_isolation ON public.event_outbox
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS attendance_days_tenant_isolation ON public.attendance_days;
CREATE POLICY attendance_days_tenant_isolation ON public.attendance_days
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS attendance_audit_tenant_isolation ON public.attendance_audit;
CREATE POLICY attendance_audit_tenant_isolation ON public.attendance_audit
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS attendance_monthly_summary_tenant_isolation ON public.attendance_monthly_summary;
CREATE POLICY attendance_monthly_summary_tenant_isolation ON public.attendance_monthly_summary
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

COMMIT;
