-- ==============================================================================
-- Rollback Migration 37: Employee Exit Tracking
-- ==============================================================================

DROP INDEX IF EXISTS public.idx_employees_tenant_doj;
DROP INDEX IF EXISTS public.idx_employees_tenant_exit_date;

ALTER TABLE public.employees
    DROP COLUMN IF EXISTS exit_recorded_at,
    DROP COLUMN IF EXISTS exit_reason,
    DROP COLUMN IF EXISTS exit_date;
