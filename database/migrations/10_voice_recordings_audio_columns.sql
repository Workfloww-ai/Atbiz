-- ==============================================================================
-- Migration: 10_voice_recordings_audio_columns.sql
-- Description: Adds audio_url and audio_file_url columns to public.voice_recordings,
-- backfills existing records, and adds index for fast retrieval of the latest recording.
--
-- Rollback Statement:
-- ALTER TABLE public.voice_recordings DROP COLUMN IF EXISTS audio_url;
-- ALTER TABLE public.voice_recordings DROP COLUMN IF EXISTS audio_file_url;
-- DROP INDEX IF EXISTS public.idx_voice_recordings_candidate_latest;
-- DROP INDEX IF EXISTS public.idx_voice_recordings_application_latest;
-- ==============================================================================

ALTER TABLE public.voice_recordings 
ADD COLUMN IF NOT EXISTS audio_url TEXT,
ADD COLUMN IF NOT EXISTS audio_file_url TEXT;

-- Backfill existing rows from storage_url
UPDATE public.voice_recordings 
SET 
    audio_url = COALESCE(audio_url, storage_url),
    audio_file_url = COALESCE(audio_file_url, storage_url)
WHERE audio_url IS NULL OR audio_file_url IS NULL;

-- Fast index to fetch the latest audio recording per candidate and application
CREATE INDEX IF NOT EXISTS idx_voice_recordings_candidate_latest 
ON public.voice_recordings (candidate_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_voice_recordings_application_latest 
ON public.voice_recordings (application_id, created_at DESC);
