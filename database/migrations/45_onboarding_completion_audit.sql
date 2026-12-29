-- ==============================================================================
-- Migration 45: Onboarding Completion Audit (completed_at, completed_by)
-- Description:
--   Adds completed_at and completed_by to public.onboarding_cases so the exact
--   timestamp and user who completed onboarding (approved) are preserved.
-- ==============================================================================

BEGIN;

ALTER TABLE public.onboarding_cases
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS completed_by UUID REFERENCES auth.users(id) ON DELETE SET NULL;

-- Backfill existing approved cases using updated_at if completed_at is NULL
UPDATE public.onboarding_cases
SET completed_at = COALESCE(completed_at, updated_at)
WHERE overall_status = 'approved'
  AND completed_at IS NULL;

COMMIT;
