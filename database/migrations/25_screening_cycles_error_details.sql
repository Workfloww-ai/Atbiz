-- ==============================================================================
-- Migration: 25_screening_cycles_error_details.sql
-- Description: Adds nullable JSONB column `error_details` to `public.screening_cycles`
-- so failed call webhooks in `process_sarvam_webhook` can persist structured
-- attempt_id and sanitized failure_reason details without PGRST204 errors.
--
-- Safety Review:
-- - Target Table: public.screening_cycles
-- - Nature: Additive nullable column (`JSONB`), zero table rewrite / lock risk.
-- - Backward Compatibility: 100% compatible with existing rows (defaults to NULL).
--
-- Rollback Statement:
--   ALTER TABLE public.screening_cycles DROP COLUMN IF EXISTS error_details;
--   NOTIFY pgrst, 'reload schema';
-- ==============================================================================

ALTER TABLE public.screening_cycles
ADD COLUMN IF NOT EXISTS error_details JSONB;

COMMENT ON COLUMN public.screening_cycles.error_details IS
'Structured failure metadata (e.g. attempt_id, sanitized failure_reason) recorded when a screening call fails.';

-- Refresh PostgREST schema cache so the new column is immediately visible
NOTIFY pgrst, 'reload schema';
