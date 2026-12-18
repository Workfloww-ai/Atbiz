-- ==============================================================================
-- Migration 35: WhatsApp Punch Sessions & 'whatsapp' Punch Source
-- ==============================================================================

BEGIN;

ALTER TABLE public.punches
    DROP CONSTRAINT IF EXISTS punches_source_check;

ALTER TABLE public.punches
    ADD CONSTRAINT punches_source_check
    CHECK (source IN ('mobile_web', 'biometric', 'devosoft', 'manual', 'whatsapp'));

CREATE TABLE IF NOT EXISTS public.whatsapp_punch_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    employee_id UUID NOT NULL REFERENCES public.employees(id) ON DELETE CASCADE,
    phone VARCHAR(24) NOT NULL,
    punch_type VARCHAR(8) NOT NULL CHECK (punch_type IN ('IN', 'OUT')),
    expires_at TIMESTAMPTZ NOT NULL,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_wa_punch_sessions_lookup
    ON public.whatsapp_punch_sessions(tenant_id, employee_id, created_at DESC);

ALTER TABLE public.whatsapp_punch_sessions ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS wa_punch_sessions_tenant_isolation ON public.whatsapp_punch_sessions;
CREATE POLICY wa_punch_sessions_tenant_isolation ON public.whatsapp_punch_sessions
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

COMMIT;
