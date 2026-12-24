-- Migration 43: Non-destructive employee site transfer tracking on employee_assignments

ALTER TABLE public.employee_assignments
    ADD COLUMN IF NOT EXISTS transfer_reason TEXT,
    ADD COLUMN IF NOT EXISTS transferred_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS transferred_by UUID,
    ADD COLUMN IF NOT EXISTS previous_assignment_id UUID REFERENCES public.employee_assignments(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_emp_assignments_emp_history
    ON public.employee_assignments(tenant_id, employee_id, start_date DESC, created_at DESC);
