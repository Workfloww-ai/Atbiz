-- ==============================================================================
-- Migration 27: Client Employee Code on Employee Assignments
-- Allows storing each client's external/HRMS employee code alongside the
-- internal ATBIZ-XXXX code without cross-client uniqueness collisions.
-- ==============================================================================

BEGIN;

ALTER TABLE public.employee_assignments
    ADD COLUMN IF NOT EXISTS client_employee_code VARCHAR(64);

CREATE UNIQUE INDEX IF NOT EXISTS uq_emp_assignments_client_code
    ON public.employee_assignments(tenant_id, client_id, client_employee_code)
    WHERE client_employee_code IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_emp_assignments_client_code
    ON public.employee_assignments(tenant_id, client_employee_code)
    WHERE client_employee_code IS NOT NULL;

COMMIT;
