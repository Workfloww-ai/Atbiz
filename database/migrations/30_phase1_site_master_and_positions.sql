-- ==============================================================================
-- Migration 30 (Phase 1): Site Master, Positions, Offer Site Picker & Backfill
-- Does NOT alter or drop Migration 29 tables.
-- Every table carries tenant_id with RLS enabled.
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 1. positions: Job/role positions per tenant (optionally scoped to client)
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.positions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    client_id UUID REFERENCES public.clients(id) ON DELETE CASCADE,
    code VARCHAR(48) NOT NULL,
    name VARCHAR(150) NOT NULL,
    status VARCHAR(24) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_positions_tenant_code UNIQUE (tenant_id, code)
);

CREATE INDEX IF NOT EXISTS idx_positions_tenant_client
    ON public.positions(tenant_id, client_id, status);

-- ------------------------------------------------------------------------------
-- 2. attendance_sites: Physical site master under Tenant -> Client -> State
--    Note: client_sites remains the State/Circle table.
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance_sites (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    client_id UUID NOT NULL,
    state_site_id UUID NOT NULL,
    state VARCHAR(64) NOT NULL,
    code VARCHAR(48) NOT NULL,
    name VARCHAR(150) NOT NULL,
    address TEXT NOT NULL,
    lat NUMERIC(10, 7),
    lng NUMERIC(10, 7),
    alt NUMERIC(8, 2),
    radius_m INTEGER NOT NULL DEFAULT 100 CHECK (radius_m > 0),
    geofence_mode VARCHAR(16) NOT NULL DEFAULT 'FLAG' CHECK (geofence_mode IN ('OFF', 'FLAG', 'BLOCK')),
    supervisor_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT', 'ACTIVE')),
    created_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_attendance_sites_tenant_id UNIQUE (tenant_id, id),
    CONSTRAINT uq_attendance_sites_client_code UNIQUE (tenant_id, client_id, code),
    CONSTRAINT fk_attendance_sites_state_site FOREIGN KEY (tenant_id, client_id, state_site_id)
        REFERENCES public.client_sites(tenant_id, client_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_attendance_sites_lookup
    ON public.attendance_sites(tenant_id, client_id, state_site_id, status);

CREATE INDEX IF NOT EXISTS idx_attendance_sites_supervisor
    ON public.attendance_sites(tenant_id, supervisor_id);

-- ------------------------------------------------------------------------------
-- 3. site_positions: Required headcount per position at an attendance site
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.site_positions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    attendance_site_id UUID NOT NULL REFERENCES public.attendance_sites(id) ON DELETE CASCADE,
    position_id UUID NOT NULL REFERENCES public.positions(id) ON DELETE CASCADE,
    headcount_required INTEGER NOT NULL DEFAULT 1 CHECK (headcount_required >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_site_positions_unique UNIQUE (tenant_id, attendance_site_id, position_id)
);

CREATE INDEX IF NOT EXISTS idx_site_positions_site
    ON public.site_positions(tenant_id, attendance_site_id);

-- ------------------------------------------------------------------------------
-- 4. site_backfill_review_queue: Manual review queue for ambiguous offer/assignment addresses
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.site_backfill_review_queue (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    source_type VARCHAR(24) NOT NULL CHECK (source_type IN ('offer', 'assignment')),
    source_id UUID NOT NULL,
    client_id UUID NOT NULL,
    state_site_id UUID NOT NULL,
    raw_address TEXT NOT NULL,
    suggested_attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE SET NULL,
    similarity_score NUMERIC(4, 3),
    status VARCHAR(24) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'resolved', 'ignored')),
    resolution_notes TEXT,
    resolved_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_backfill_queue_source UNIQUE (tenant_id, source_type, source_id)
);

CREATE INDEX IF NOT EXISTS idx_backfill_review_status
    ON public.site_backfill_review_queue(tenant_id, status);

-- ------------------------------------------------------------------------------
-- 5. Extend offers & employee_assignments with attendance_site_id, position_id, address_snapshot
-- ------------------------------------------------------------------------------
ALTER TABLE public.offers
    ADD COLUMN IF NOT EXISTS attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS position_id UUID REFERENCES public.positions(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS address_snapshot TEXT;

CREATE INDEX IF NOT EXISTS idx_offers_attendance_site
    ON public.offers(tenant_id, attendance_site_id);

ALTER TABLE public.employee_assignments
    ADD COLUMN IF NOT EXISTS attendance_site_id UUID REFERENCES public.attendance_sites(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS position_id UUID REFERENCES public.positions(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_employee_assignments_attendance_site
    ON public.employee_assignments(tenant_id, attendance_site_id, status);

-- ------------------------------------------------------------------------------
-- 6. RLS Policies (tenant isolation)
-- ------------------------------------------------------------------------------
ALTER TABLE public.positions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_sites ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.site_positions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.site_backfill_review_queue ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS positions_tenant_isolation ON public.positions;
CREATE POLICY positions_tenant_isolation ON public.positions
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS attendance_sites_tenant_isolation ON public.attendance_sites;
CREATE POLICY attendance_sites_tenant_isolation ON public.attendance_sites
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS site_positions_tenant_isolation ON public.site_positions;
CREATE POLICY site_positions_tenant_isolation ON public.site_positions
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

DROP POLICY IF EXISTS site_backfill_review_tenant_isolation ON public.site_backfill_review_queue;
CREATE POLICY site_backfill_review_tenant_isolation ON public.site_backfill_review_queue
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer())
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid OR public.is_developer());

COMMIT;
