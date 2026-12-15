-- ==============================================================================
-- Migration 26: Employees ATBiZ Code, Nullable DOB, and Offer Site Address
-- Extends public.employees and public.employee_assignments (from Migration 04)
-- so approved onboarding cases automatically provision an employee record with
-- a unique tenant-scoped ATBIZ-XXXX code and the offer letter's site address.
-- ==============================================================================

BEGIN;

ALTER TABLE public.employees
    ALTER COLUMN date_of_birth DROP NOT NULL;

ALTER TABLE public.employees
    ADD COLUMN IF NOT EXISTS onboarding_case_id UUID REFERENCES public.onboarding_cases(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_employees_onboarding_case
    ON public.employees(onboarding_case_id);

ALTER TABLE public.employee_assignments
    ADD COLUMN IF NOT EXISTS site_address TEXT;

COMMIT;
