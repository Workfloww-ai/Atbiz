-- ==============================================================================
-- Migration 29: Multi-Site Floors, Geo-Fencing, Shift Rules & Devosoft Attendance
-- Extends client_sites, employee_assignments, and attendance_records;
-- Adds site_floors and attendance_sync_runs tables.
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 1. Extend client_sites with Geo-Fencing & Shift Configuration
-- ------------------------------------------------------------------------------
ALTER TABLE public.client_sites
    ADD COLUMN IF NOT EXISTS latitude NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS longitude NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS altitude_m NUMERIC(8, 2),
    ADD COLUMN IF NOT EXISTS geofence_radius_m INTEGER NOT NULL DEFAULT 100,
    ADD COLUMN IF NOT EXISTS altitude_tolerance_m NUMERIC(6, 2) NOT NULL DEFAULT 5.0,
    ADD COLUMN IF NOT EXISTS shift_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- ------------------------------------------------------------------------------
-- 2. Create site_floors table for multi-floor / multi-zone geo-fencing
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.site_floors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    client_id UUID NOT NULL,
    site_id UUID NOT NULL,
    floor_name VARCHAR(100) NOT NULL,
    floor_number INTEGER,
    address TEXT,
    latitude NUMERIC(10, 7),
    longitude NUMERIC(10, 7),
    altitude_m NUMERIC(8, 2),
    geofence_radius_m INTEGER NOT NULL DEFAULT 100 CHECK (geofence_radius_m > 0),
    altitude_tolerance_m NUMERIC(6, 2) NOT NULL DEFAULT 5.0 CHECK (altitude_tolerance_m >= 0),
    status VARCHAR(24) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_site_floors_name UNIQUE (tenant_id, site_id, floor_name),
    CONSTRAINT fk_site_floors_site FOREIGN KEY (tenant_id, client_id, site_id)
        REFERENCES public.client_sites(tenant_id, client_id, id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_site_floors_lookup
    ON public.site_floors(tenant_id, site_id, status);

-- ------------------------------------------------------------------------------
-- 3. Extend employee_assignments with optional floor_id
-- ------------------------------------------------------------------------------
ALTER TABLE public.employee_assignments
    ADD COLUMN IF NOT EXISTS floor_id UUID REFERENCES public.site_floors(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_employee_assignments_floor
    ON public.employee_assignments(tenant_id, floor_id);

-- ------------------------------------------------------------------------------
-- 4. Extend attendance_records for Geo-Validation, Shift Rules & Devosoft Sync
-- ------------------------------------------------------------------------------
ALTER TABLE public.attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_status_check;

ALTER TABLE public.attendance_records
    ADD CONSTRAINT attendance_records_status_check
    CHECK (status IN ('present', 'late', 'absent', 'half_day', 'leave', 'holiday'));

ALTER TABLE public.attendance_records
    ADD COLUMN IF NOT EXISTS floor_id UUID REFERENCES public.site_floors(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS check_in_lat NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS check_in_lng NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS check_in_altitude_m NUMERIC(8, 2),
    ADD COLUMN IF NOT EXISTS check_out_lat NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS check_out_lng NUMERIC(10, 7),
    ADD COLUMN IF NOT EXISTS check_out_altitude_m NUMERIC(8, 2),
    ADD COLUMN IF NOT EXISTS distance_from_site_m NUMERIC(10, 2),
    ADD COLUMN IF NOT EXISTS altitude_diff_m NUMERIC(8, 2),
    ADD COLUMN IF NOT EXISTS geo_validation_status VARCHAR(32) NOT NULL DEFAULT 'location_unverified',
    ADD COLUMN IF NOT EXISTS geo_validation_notes TEXT,
    ADD COLUMN IF NOT EXISTS late_minutes INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS external_source VARCHAR(32),
    ADD COLUMN IF NOT EXISTS external_record_id VARCHAR(128),
    ADD COLUMN IF NOT EXISTS external_status VARCHAR(64),
    ADD COLUMN IF NOT EXISTS raw_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS needs_supervisor_review BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS reviewed_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

ALTER TABLE public.attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_geo_validation_status_check;

ALTER TABLE public.attendance_records
    ADD CONSTRAINT attendance_records_geo_validation_status_check
    CHECK (geo_validation_status IN ('valid', 'out_of_geofence', 'floor_mismatch', 'location_unverified'));

CREATE INDEX IF NOT EXISTS idx_attendance_geo_review
    ON public.attendance_records(tenant_id, attendance_date, geo_validation_status, needs_supervisor_review);

-- ------------------------------------------------------------------------------
-- 5. Create attendance_sync_runs table for Devosoft sync & webhook audit history
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.attendance_sync_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    source VARCHAR(32) NOT NULL DEFAULT 'devosoft_poll',
    status VARCHAR(32) NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'completed', 'failed', 'skipped_unconfigured')),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    records_fetched INTEGER NOT NULL DEFAULT 0,
    records_synced INTEGER NOT NULL DEFAULT 0,
    records_flagged INTEGER NOT NULL DEFAULT 0,
    records_unmatched INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    details JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX IF NOT EXISTS idx_attendance_sync_runs_tenant
    ON public.attendance_sync_runs(tenant_id, started_at DESC);

-- ------------------------------------------------------------------------------
-- 6. Enable RLS (Service Role bypasses; tenant-scoped read policies for auth users)
-- ------------------------------------------------------------------------------
ALTER TABLE public.site_floors ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.attendance_sync_runs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS site_floors_tenant_isolation ON public.site_floors;
CREATE POLICY site_floors_tenant_isolation ON public.site_floors
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid)
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid);

DROP POLICY IF EXISTS attendance_sync_runs_tenant_isolation ON public.attendance_sync_runs;
CREATE POLICY attendance_sync_runs_tenant_isolation ON public.attendance_sync_runs
    FOR ALL
    USING (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid)
    WITH CHECK (tenant_id = (auth.jwt() ->> 'tenant_id')::uuid);

COMMIT;
