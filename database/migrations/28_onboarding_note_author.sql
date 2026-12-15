-- ==============================================================================
-- Migration 28: Onboarding Document Note Author & Timestamp
-- Tracks who left/updated a note on an onboarding document checklist item.
-- ==============================================================================

BEGIN;

ALTER TABLE public.onboarding_submissions
    ADD COLUMN IF NOT EXISTS note_by_name TEXT,
    ADD COLUMN IF NOT EXISTS note_updated_at TIMESTAMPTZ;

COMMIT;
