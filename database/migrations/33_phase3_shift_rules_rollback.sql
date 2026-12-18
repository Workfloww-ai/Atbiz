-- ==============================================================================
-- Rollback for Migration 33 (Phase 3): Shift Rules & Position Mapping
-- ==============================================================================

BEGIN;

DROP TRIGGER IF EXISTS trg_prevent_shift_rules_mutation ON public.shift_rules;
DROP FUNCTION IF EXISTS public.prevent_shift_rules_mutation();
DROP TABLE IF EXISTS public.shift_rules;

-- Undo designation-to-position mapping
UPDATE public.offers SET position_id = NULL WHERE position_id IS NOT NULL;
UPDATE public.employee_assignments SET position_id = NULL WHERE position_id IS NOT NULL;
DELETE FROM public.positions;

COMMIT;
