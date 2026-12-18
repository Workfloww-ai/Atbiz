-- ==============================================================================
-- Rollback for Migration 35: WhatsApp Punch Sessions
-- ==============================================================================

BEGIN;

DROP TABLE IF EXISTS public.whatsapp_punch_sessions;

ALTER TABLE public.punches
    DROP CONSTRAINT IF EXISTS punches_source_check;

ALTER TABLE public.punches
    ADD CONSTRAINT punches_source_check
    CHECK (source IN ('mobile_web', 'biometric', 'devosoft', 'manual'));

COMMIT;
