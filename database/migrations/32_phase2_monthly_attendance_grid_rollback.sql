-- ==============================================================================
-- Rollback for Migration 32 (Phase 2): Monthly Attendance Grid
-- ==============================================================================

BEGIN;

DROP FUNCTION IF EXISTS public.mark_attendance_day(UUID, UUID, UUID, UUID, UUID, DATE, VARCHAR, BOOLEAN, JSONB, TEXT, UUID, VARCHAR);
DROP TRIGGER IF EXISTS trg_prevent_attendance_audit_mutation ON public.attendance_audit;
DROP FUNCTION IF EXISTS public.prevent_attendance_audit_mutation();

DROP TABLE IF EXISTS public.attendance_monthly_summary;
DROP TABLE IF EXISTS public.attendance_audit;
DROP TABLE IF EXISTS public.attendance_days;
DROP TABLE IF EXISTS public.event_outbox;
DROP TABLE IF EXISTS public.site_holidays;

ALTER TABLE public.attendance_sites
    DROP COLUMN IF EXISTS weekly_off_days;

COMMIT;
