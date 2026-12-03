-- ============================================================================
-- Migration 11: Phase 1 Individual Candidate Screening Reports & Analytics Sync
-- Notes:
--   - Additive & backward-compatible; existing screening_results rows default
--     to report_status = 'not_generated' with zero data rewrite.
--   - No match_score columns added or modified.
--   - service_role bypasses RLS (relforcerowsecurity = false).
--   - Authenticated reads/writes remain tenant-isolated via existing RLS.
-- ============================================================================

BEGIN;

-- 1. Extend screening_call_interactions to preserve attempt_id vs interaction_id
ALTER TABLE public.screening_call_interactions
  ADD COLUMN IF NOT EXISTS sarvam_analytics_interaction_id TEXT;

CREATE INDEX IF NOT EXISTS idx_screening_interactions_analytics_id
  ON public.screening_call_interactions (tenant_id, sarvam_analytics_interaction_id)
  WHERE sarvam_analytics_interaction_id IS NOT NULL;

-- 2. Extend screening_results with report storage & status tracking
ALTER TABLE public.screening_results
  ADD COLUMN IF NOT EXISTS report_status TEXT NOT NULL DEFAULT 'not_generated',
  ADD COLUMN IF NOT EXISTS report_data JSONB,
  ADD COLUMN IF NOT EXISTS report_generated_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS report_source_interaction_id UUID
    REFERENCES public.screening_call_interactions(id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS report_error TEXT,
  ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'chk_screening_results_report_status'
      AND conrelid = 'public.screening_results'::regclass
  ) THEN
    ALTER TABLE public.screening_results
      ADD CONSTRAINT chk_screening_results_report_status
      CHECK (report_status IN ('not_generated', 'pending', 'partial', 'ready', 'failed'));
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_screening_results_app_report_status
  ON public.screening_results (tenant_id, application_id, report_status);

-- 3. Resumable Analytics backfill/sync state table
CREATE TABLE IF NOT EXISTS public.screening_analytics_sync_state (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL,
  campaign_id TEXT NOT NULL,
  window_start TIMESTAMPTZ NOT NULL,
  window_end TIMESTAMPTZ NOT NULL,
  last_offset INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'idle'
    CHECK (status IN ('idle', 'running', 'completed', 'failed')),
  last_synced_at TIMESTAMPTZ,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_screening_analytics_sync_tenant_campaign UNIQUE (tenant_id, campaign_id)
);

ALTER TABLE public.screening_analytics_sync_state ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS rls_screening_analytics_sync_state_tenant_policy
  ON public.screening_analytics_sync_state;

CREATE POLICY rls_screening_analytics_sync_state_tenant_policy
  ON public.screening_analytics_sync_state
  FOR ALL
  TO authenticated
  USING (is_developer() OR (tenant_id = get_current_tenant_id()))
  WITH CHECK (is_developer() OR (tenant_id = get_current_tenant_id()));

COMMIT;
