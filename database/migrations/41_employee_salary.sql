-- ==============================================================================
-- Migration 41: Store Salary Fields on Employees
-- ==============================================================================

ALTER TABLE public.employees
    ADD COLUMN IF NOT EXISTS gross_salary_monthly NUMERIC(12, 2),
    ADD COLUMN IF NOT EXISTS ctc_annual NUMERIC(12, 2);

-- Backfill from linked offers (via onboarding_cases.application_id) for existing employees
UPDATE public.employees e
SET
    gross_salary_monthly = COALESCE(e.gross_salary_monthly, o.gross_salary_monthly),
    ctc_annual = COALESCE(e.ctc_annual, o.ctc_annual)
FROM (
    SELECT DISTINCT ON (oc.candidate_id, oc.tenant_id)
        oc.candidate_id,
        oc.tenant_id,
        off.gross_salary_monthly,
        off.ctc_annual
    FROM public.onboarding_cases oc
    JOIN public.offers off
      ON off.application_id = oc.application_id
     AND off.tenant_id = oc.tenant_id
    ORDER BY
        oc.candidate_id,
        oc.tenant_id,
        (off.offer_status = 'accepted') DESC,
        off.created_at DESC
) o
WHERE e.candidate_id = o.candidate_id
  AND e.tenant_id = o.tenant_id
  AND (e.gross_salary_monthly IS NULL OR e.ctc_annual IS NULL);
