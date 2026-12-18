-- ==============================================================================
-- Migration 31: Site Merge Audit (Non-destructive, preserves all existing tables)
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.site_merge_audit (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    source_site_id UUID NOT NULL,
    target_site_id UUID NOT NULL REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    source_name VARCHAR(150),
    source_address TEXT,
    target_name VARCHAR(150),
    moved_offers INTEGER NOT NULL DEFAULT 0,
    moved_assignments INTEGER NOT NULL DEFAULT 0,
    moved_attendance INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    merged_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_site_merge_audit_tenant
    ON public.site_merge_audit(tenant_id, created_at DESC);

ALTER TABLE public.site_merge_audit ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS site_merge_audit_tenant_isolation ON public.site_merge_audit;
CREATE POLICY site_merge_audit_tenant_isolation ON public.site_merge_audit
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

COMMIT;
