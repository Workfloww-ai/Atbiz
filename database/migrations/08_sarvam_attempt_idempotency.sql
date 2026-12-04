-- ==============================================================================
-- Migration: 08_sarvam_attempt_idempotency.sql
-- Description: Enforces call-attempt idempotency for Sarvam Voice Agent webhooks.
-- Guarantees that duplicate deliveries of the same attempt_id cannot insert
-- duplicate interaction records or increment interaction numbers erroneously.
--
-- Safety Review:
-- - Target Table: public.screening_call_interactions
-- - Nature: Additive Unique Index (Partial: WHERE sarvam_interaction_id IS NOT NULL)
-- - Breaking Risk: Zero. NULL interaction IDs remain unconstrained.
-- - Pre-condition: Table contains no duplicate active (tenant_id, sarvam_interaction_id) pairs.
--
-- Rollback Statement:
-- DROP INDEX IF EXISTS public.uq_screening_interactions_attempt_id;
-- ==============================================================================

-- 1. Pre-flight check / validation (informational check)
DO $$
DECLARE
    dup_count INTEGER;
BEGIN
    SELECT COUNT(*) INTO dup_count
    FROM (
        SELECT tenant_id, sarvam_interaction_id
        FROM public.screening_call_interactions
        WHERE sarvam_interaction_id IS NOT NULL
        GROUP BY tenant_id, sarvam_interaction_id
        HAVING COUNT(*) > 1
    ) dups;

    IF dup_count > 0 THEN
        RAISE EXCEPTION 'Cannot create unique index: % duplicate (tenant_id, sarvam_interaction_id) records exist in screening_call_interactions', dup_count;
    END IF;
END $$;

-- 2. Create the Partial Unique Index for Attempt Idempotency
CREATE UNIQUE INDEX IF NOT EXISTS uq_screening_interactions_attempt_id 
ON public.screening_call_interactions (tenant_id, sarvam_interaction_id) 
WHERE sarvam_interaction_id IS NOT NULL;

COMMENT ON INDEX public.uq_screening_interactions_attempt_id IS 
'Enforces idempotency on Sarvam call attempts (attempt_id) per tenant to prevent duplicate webhook delivery anomalies.';
