-- ==============================================================================
-- Migration 14: Atomic Application Status Update + Audit History RPC
-- Ensures applications.stage/status update and application_status_history insert
-- succeed or fail together within a single PostgreSQL transaction.
-- ==============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.update_application_status_atomic(
    p_tenant_id UUID,
    p_application_id UUID,
    p_new_stage VARCHAR(32),
    p_new_status VARCHAR(32),
    p_changed_by UUID DEFAULT NULL,
    p_remarks TEXT DEFAULT NULL,
    p_default_remarks TEXT DEFAULT NULL,
    p_changed_at TIMESTAMPTZ DEFAULT now()
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_old_stage VARCHAR(32);
    v_old_status VARCHAR(32);
    v_trimmed_remarks TEXT;
    v_status_changed BOOLEAN;
    v_effective_remarks TEXT;
    v_history_id UUID;
    v_history_created_at TIMESTAMPTZ;
BEGIN
    SELECT stage, status
      INTO v_old_stage, v_old_status
      FROM public.applications
     WHERE id = p_application_id
       AND tenant_id = p_tenant_id
       FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Application % not found for tenant %', p_application_id, p_tenant_id;
    END IF;

    UPDATE public.applications
       SET stage = p_new_stage,
           status = p_new_status,
           updated_at = p_changed_at
     WHERE id = p_application_id
       AND tenant_id = p_tenant_id;

    v_trimmed_remarks := NULLIF(BTRIM(COALESCE(p_remarks, '')), '');
    v_status_changed := (v_old_stage IS DISTINCT FROM p_new_stage)
                     OR (v_old_status IS DISTINCT FROM p_new_status);

    IF v_status_changed OR v_trimmed_remarks IS NOT NULL THEN
        v_effective_remarks := COALESCE(v_trimmed_remarks, p_default_remarks);

        INSERT INTO public.application_status_history (
            tenant_id,
            application_id,
            from_stage,
            to_stage,
            changed_by,
            remarks,
            created_at
        )
        VALUES (
            p_tenant_id,
            p_application_id,
            v_old_stage,
            p_new_stage,
            p_changed_by,
            v_effective_remarks,
            p_changed_at
        )
        RETURNING id, created_at
          INTO v_history_id, v_history_created_at;
    END IF;

    RETURN jsonb_build_object(
        'old_stage', v_old_stage,
        'old_status', v_old_status,
        'history_id', v_history_id,
        'history_created_at', v_history_created_at,
        'remarks', v_effective_remarks
    );
END;
$$;

REVOKE ALL ON FUNCTION public.update_application_status_atomic(
    UUID, UUID, VARCHAR, VARCHAR, UUID, TEXT, TEXT, TIMESTAMPTZ
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.update_application_status_atomic(
    UUID, UUID, VARCHAR, VARCHAR, UUID, TEXT, TEXT, TIMESTAMPTZ
) TO service_role;

COMMIT;
