-- Rollback Migration 43: Remove transfer metadata columns from employee_assignments

DROP INDEX IF EXISTS public.idx_emp_assignments_emp_history;

ALTER TABLE public.employee_assignments
    DROP COLUMN IF EXISTS previous_assignment_id,
    DROP COLUMN IF EXISTS transferred_by,
    DROP COLUMN IF EXISTS transferred_at,
    DROP COLUMN IF EXISTS transfer_reason;
