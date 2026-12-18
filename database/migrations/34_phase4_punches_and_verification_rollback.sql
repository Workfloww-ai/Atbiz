-- ==============================================================================
-- Rollback for Migration 34 (Phase 4): Punches & Verification
-- ==============================================================================

BEGIN;

DROP TRIGGER IF EXISTS trg_prevent_punches_mutation ON public.punches;
DROP FUNCTION IF EXISTS public.prevent_punches_mutation();
DROP TABLE IF EXISTS public.punches;
DROP TABLE IF EXISTS public.employee_otp_sessions;

ALTER TABLE public.attendance_sites
    DROP COLUMN IF EXISTS punch_go_live_date;

ALTER TABLE public.attendance_monthly_summary
    DROP COLUMN IF EXISTS nv_count;

ALTER TABLE public.attendance_days
    DROP COLUMN IF EXISTS approved_at,
    DROP COLUMN IF EXISTS approved_by,
    DROP COLUMN IF EXISTS verification_reason,
    DROP COLUMN IF EXISTS verification_status;

ALTER TABLE public.attendance_days
    DROP CONSTRAINT IF EXISTS attendance_days_status_check;

ALTER TABLE public.attendance_days
    ADD CONSTRAINT attendance_days_status_check
    CHECK (status IN ('P', 'H', 'A', 'L', 'WO', 'HOL', 'MP'));

COMMIT;
