-- Rollback Migration 45: Remove completed_at and completed_by from onboarding_cases
BEGIN;

ALTER TABLE public.onboarding_cases
    DROP COLUMN IF EXISTS completed_at,
    DROP COLUMN IF EXISTS completed_by;

COMMIT;
