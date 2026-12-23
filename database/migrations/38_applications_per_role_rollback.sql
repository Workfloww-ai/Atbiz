-- ==============================================================================
-- Rollback Migration 38: Per-Role Applications
-- ==============================================================================

BEGIN;

DROP INDEX IF EXISTS public.uq_applications_candidate_site_role;

CREATE UNIQUE INDEX IF NOT EXISTS uq_applications_candidate_site
    ON public.applications (tenant_id, candidate_id, client_id, site_id);

ALTER TABLE public.applications
    DROP COLUMN IF EXISTS role_name;

COMMIT;
