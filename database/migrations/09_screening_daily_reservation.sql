-- ==============================================================================
-- Migration: 09_screening_daily_reservation.sql
-- Description: Enforces Daily Duplicate Prevention for AI Screening.
-- Business Rule: A candidate must not be scheduled for more than one AI screening call
-- per calendar day (Asia/Kolkata), regardless of which recruiter or cohort selects them.
-- An unuploaded cohort may be cancelled and its reservation released.
-- A submitted cohort must retain its daily reservation even if its call fails or is unanswered.
--
-- Safety Review:
-- - Target Table: public.screening_cycles
-- - Nature: Additive columns (candidate_id, screening_local_date) and Partial Unique Index.
-- - Partial Condition: WHERE status != 'CANCELLED' AND deleted_at IS NULL
-- - Rollback Statement:
--   DROP INDEX IF EXISTS public.uq_screening_cycles_daily_candidate;
--   DROP INDEX IF EXISTS public.idx_screening_cycles_daily_lookup;
--   ALTER TABLE public.screening_cycles DROP COLUMN IF EXISTS screening_local_date;
--   ALTER TABLE public.screening_cycles DROP COLUMN IF EXISTS candidate_id;
-- ==============================================================================

-- 1. Add candidate_id and screening_local_date to screening_cycles
ALTER TABLE public.screening_cycles 
ADD COLUMN IF NOT EXISTS candidate_id UUID REFERENCES public.candidates(id) ON DELETE CASCADE,
ADD COLUMN IF NOT EXISTS screening_local_date DATE NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Kolkata')::DATE;

-- Backfill existing cycles from applications if any exist
UPDATE public.screening_cycles sc
SET candidate_id = a.candidate_id,
    screening_local_date = (sc.created_at AT TIME ZONE 'Asia/Kolkata')::DATE
FROM public.applications a
WHERE sc.application_id = a.id
  AND (sc.candidate_id IS NULL OR sc.screening_local_date IS NULL);

-- 2. Pre-flight check for duplicate active daily cycles
DO $$
DECLARE
    dup_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO dup_count
    FROM (
        SELECT tenant_id, candidate_id, screening_local_date
        FROM public.screening_cycles
        WHERE status != 'CANCELLED' AND deleted_at IS NULL AND candidate_id IS NOT NULL
        GROUP BY tenant_id, candidate_id, screening_local_date
        HAVING COUNT(*) > 1
    ) dups;

    IF dup_count > 0 THEN
        RAISE EXCEPTION 'Cannot create unique index: % duplicate daily candidate reservations exist in screening_cycles', dup_count;
    END IF;
END $$;

-- 3. Create Partial Unique Index to enforce daily candidate reservation
CREATE UNIQUE INDEX IF NOT EXISTS uq_screening_cycles_daily_candidate 
ON public.screening_cycles (tenant_id, candidate_id, screening_local_date) 
WHERE status != 'CANCELLED' AND deleted_at IS NULL;

-- 4. Fast Lookup Index
CREATE INDEX IF NOT EXISTS idx_screening_cycles_daily_lookup
ON public.screening_cycles (tenant_id, candidate_id, screening_local_date, status)
WHERE deleted_at IS NULL;

COMMENT ON INDEX public.uq_screening_cycles_daily_candidate IS 
'Enforces exactly one active/submitted AI screening cycle per candidate per calendar day (Asia/Kolkata). Cancelled cycles release the reservation.';
