-- ==============================================================================
-- Migration 37: Employee Exit Tracking for Monthly MIS & Attrition Reporting
-- ==============================================================================

ALTER TABLE public.employees
    ADD COLUMN IF NOT EXISTS exit_date DATE,
    ADD COLUMN IF NOT EXISTS exit_reason TEXT,
    ADD COLUMN IF NOT EXISTS exit_recorded_at TIMESTAMPTZ;

-- Backfill exit_date from updated_at for already terminated/resigned employees
-- so historical attrition is not left null.
UPDATE public.employees
SET exit_date = (updated_at AT TIME ZONE 'UTC')::date,
    exit_recorded_at = COALESCE(exit_recorded_at, updated_at)
WHERE status IN ('terminated', 'resigned')
  AND exit_date IS NULL;

CREATE INDEX IF NOT EXISTS idx_employees_tenant_exit_date
    ON public.employees(tenant_id, exit_date)
    WHERE exit_date IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_employees_tenant_doj
    ON public.employees(tenant_id, date_of_joining);
