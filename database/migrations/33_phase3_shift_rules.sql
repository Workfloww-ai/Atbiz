-- ==============================================================================
-- Migration 33 (Phase 3): Versioned Shift Rules (Immutable, Inherited)
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.shift_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    scope VARCHAR(24) NOT NULL CHECK (
        scope IN ('tenant', 'client', 'client_position', 'site', 'site_position', 'employee')
    ),
    scope_key VARCHAR(150) NOT NULL,
    client_id UUID REFERENCES public.clients(id) ON DELETE CASCADE,
    attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    position_id UUID REFERENCES public.positions(id) ON DELETE CASCADE,
    employee_id UUID REFERENCES public.employees(id) ON DELETE CASCADE,
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    effective_from DATE NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_shift_rules_scope_version UNIQUE (tenant_id, scope, scope_key, version)
);

CREATE INDEX IF NOT EXISTS idx_shift_rules_lookup
    ON public.shift_rules(tenant_id, scope, scope_key, effective_from DESC, version DESC);

-- Block UPDATE and DELETE on shift_rules (immutable version ledger)
CREATE OR REPLACE FUNCTION public.prevent_shift_rules_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    RAISE EXCEPTION 'shift_rules is immutable: % is not allowed', TG_OP;
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_shift_rules_mutation ON public.shift_rules;
CREATE TRIGGER trg_prevent_shift_rules_mutation
    BEFORE UPDATE OR DELETE ON public.shift_rules
    FOR EACH ROW
    EXECUTE FUNCTION public.prevent_shift_rules_mutation();

-- RLS Policy
ALTER TABLE public.shift_rules ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS shift_rules_tenant_isolation ON public.shift_rules;
CREATE POLICY shift_rules_tenant_isolation ON public.shift_rules
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

-- Seed tenant-level base rule (in_time and out_time left null until admin sets them)
INSERT INTO public.shift_rules (
    tenant_id,
    scope,
    scope_key,
    config,
    effective_from,
    version
)
SELECT
    t.id,
    'tenant',
    t.id::text,
    '{
        "in_time": null,
        "out_time": null,
        "overnight": false,
        "break_minutes": 60,
        "late_grace_minutes": 15,
        "early_grace_minutes": 15,
        "min_hours_full_day": 8.0,
        "min_hours_half_day": 4.0,
        "weekly_off_pattern": {
            "days": ["SUN"],
            "second_fourth_sat": false,
            "rotational": false,
            "rotational_interval_days": null,
            "rotational_anchor_date": null
        },
        "geofence_mode": "FLAG",
        "regularization_window_days": 7
    }'::jsonb,
    DATE '2026-01-01',
    1
FROM public.tenants t
ON CONFLICT (tenant_id, scope, scope_key, version) DO NOTHING;

-- Seed site-level rules ONLY where weekly_off_days differs from the default ["SUN"]
INSERT INTO public.shift_rules (
    tenant_id,
    scope,
    scope_key,
    client_id,
    attendance_site_id,
    config,
    effective_from,
    version
)
SELECT
    s.tenant_id,
    'site',
    s.id::text,
    s.client_id,
    s.id,
    jsonb_build_object(
        'weekly_off_pattern',
        jsonb_build_object(
            'days', s.weekly_off_days,
            'second_fourth_sat', false,
            'rotational', false,
            'rotational_interval_days', null,
            'rotational_anchor_date', null
        )
    ),
    DATE '2026-01-01',
    1
FROM public.attendance_sites s
WHERE s.weekly_off_days IS NOT NULL
  AND s.weekly_off_days <> '["SUN"]'::jsonb
ON CONFLICT (tenant_id, scope, scope_key, version) DO NOTHING;

COMMIT;
