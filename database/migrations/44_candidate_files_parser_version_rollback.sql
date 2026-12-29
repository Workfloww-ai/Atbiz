-- Rollback Migration 44: Remove parser_version and resume_status from candidate_files
BEGIN;

ALTER TABLE public.candidate_files
    DROP COLUMN IF EXISTS parser_version,
    DROP COLUMN IF EXISTS resume_status;

COMMIT;
