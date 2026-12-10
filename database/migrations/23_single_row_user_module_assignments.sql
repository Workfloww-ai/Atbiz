-- ==============================================================================
-- Migration 23: Store User Workspace Modules in One Row as JSONB (module_ids)
-- Consolidates multiple rows per (tenant_id, user_id) in user_module_assignments
-- into a single row with module_ids JSONB array.
-- ==============================================================================

BEGIN;

-- 1. Add module_ids JSONB column and updated_at
ALTER TABLE public.user_module_assignments
    ADD COLUMN IF NOT EXISTS module_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- 2. Allow legacy module_id column to be NULL for single-row JSONB records
ALTER TABLE public.user_module_assignments
    ALTER COLUMN module_id DROP NOT NULL;

-- 3. Consolidate existing multi-row assignments into one row per (tenant_id, user_id)
WITH grouped AS (
    SELECT
        tenant_id,
        user_id,
        MIN(id::text)::uuid AS keep_id,
        COALESCE(
            jsonb_agg(DISTINCT elem) FILTER (WHERE elem IS NOT NULL),
            '[]'::jsonb
        ) AS merged_modules
    FROM (
        SELECT
            id,
            tenant_id,
            user_id,
            module_id::text AS elem
        FROM public.user_module_assignments
        WHERE module_id IS NOT NULL
        UNION ALL
        SELECT
            uma.id,
            uma.tenant_id,
            uma.user_id,
            j.val AS elem
        FROM public.user_module_assignments uma,
             jsonb_array_elements_text(
                 CASE WHEN jsonb_typeof(uma.module_ids) = 'array' THEN uma.module_ids ELSE '[]'::jsonb END
             ) AS j(val)
    ) expanded
    GROUP BY tenant_id, user_id
)
UPDATE public.user_module_assignments uma
SET
    module_ids = g.merged_modules,
    module_id = NULL,
    updated_at = now()
FROM grouped g
WHERE uma.id = g.keep_id;

-- Delete any extra rows per (tenant_id, user_id)
WITH ranked AS (
    SELECT
        id,
        ROW_NUMBER() OVER (PARTITION BY tenant_id, user_id ORDER BY id) AS rn
    FROM public.user_module_assignments
)
DELETE FROM public.user_module_assignments
WHERE id IN (SELECT id FROM ranked WHERE rn > 1);

-- 4. Replace unique constraint (tenant_id, user_id, module_id) with (tenant_id, user_id)
ALTER TABLE public.user_module_assignments
    DROP CONSTRAINT IF EXISTS uq_user_module_assignment;

DROP INDEX IF EXISTS idx_user_modules_lookup;

ALTER TABLE public.user_module_assignments
    ADD CONSTRAINT uq_user_module_assignment_user UNIQUE (tenant_id, user_id);

CREATE INDEX IF NOT EXISTS idx_user_modules_lookup
    ON public.user_module_assignments(tenant_id, user_id);

-- 5. Update get_auth_user_context RPC to read module_ids JSONB (with legacy fallback)
CREATE OR REPLACE FUNCTION public.get_auth_user_context(
    p_user_id UUID,
    p_requested_tenant_id UUID DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_prof RECORD;
    v_tier VARCHAR(32);
    v_tenant RECORD;
    v_lookup_tenant_id UUID;
    v_primary_role_id UUID;
    v_expected_role_name TEXT;
    v_client_ids JSONB := '[]'::jsonb;
    v_site_ids JSONB := '[]'::jsonb;
    v_modules JSONB := '[]'::jsonb;
    v_permissions JSONB := '[]'::jsonb;
    v_tenant_id UUID;
    v_tenant_name TEXT;
    v_tenant_logo_url TEXT;
BEGIN
    SELECT
        id,
        tenant_id,
        email,
        full_name,
        account_tier,
        primary_role_id,
        designation,
        status,
        must_change_password
    INTO v_prof
    FROM public.profiles
    WHERE id = p_user_id
    LIMIT 1;

    IF NOT FOUND THEN
        RETURN NULL;
    END IF;

    v_tier := COALESCE(v_prof.account_tier, 'tenant_user');
    v_tenant_id := v_prof.tenant_id;

    IF v_tier = 'developer' AND p_requested_tenant_id IS NOT NULL THEN
        v_lookup_tenant_id := p_requested_tenant_id;
    ELSE
        v_lookup_tenant_id := v_tenant_id;
    END IF;

    IF v_lookup_tenant_id IS NOT NULL THEN
        SELECT id, name, settings
        INTO v_tenant
        FROM public.tenants
        WHERE id = v_lookup_tenant_id
        LIMIT 1;

        IF FOUND THEN
            IF v_tier = 'developer' THEN
                v_tenant_id := v_tenant.id;
            END IF;
            v_tenant_name := v_tenant.name;
            v_tenant_logo_url := v_tenant.settings->>'logo_url';
        END IF;
    END IF;

    IF v_tier = 'developer' AND v_tenant_id IS NULL THEN
        SELECT id, name, settings
        INTO v_tenant
        FROM public.tenants
        ORDER BY created_at ASC
        LIMIT 1;

        IF FOUND THEN
            v_tenant_id := v_tenant.id;
            v_tenant_name := v_tenant.name;
            v_tenant_logo_url := v_tenant.settings->>'logo_url';
        END IF;
    END IF;

    v_primary_role_id := v_prof.primary_role_id;

    IF v_tier NOT IN ('developer', 'tenant_super_admin') THEN
        SELECT COALESCE(jsonb_agg(client_id), '[]'::jsonb)
        INTO v_client_ids
        FROM public.user_client_assignments
        WHERE user_id = p_user_id AND status = 'active';

        SELECT COALESCE(jsonb_agg(site_id), '[]'::jsonb)
        INTO v_site_ids
        FROM public.user_site_assignments
        WHERE user_id = p_user_id AND status = 'active';

        SELECT COALESCE(
            (
                SELECT uma.module_ids
                FROM public.user_module_assignments uma
                WHERE uma.user_id = p_user_id
                  AND jsonb_typeof(uma.module_ids) = 'array'
                  AND jsonb_array_length(uma.module_ids) > 0
                LIMIT 1
            ),
            (
                SELECT COALESCE(jsonb_agg(uma.module_id) FILTER (WHERE uma.module_id IS NOT NULL), '[]'::jsonb)
                FROM public.user_module_assignments uma
                WHERE uma.user_id = p_user_id
            ),
            '[]'::jsonb
        )
        INTO v_modules;

        IF v_primary_role_id IS NULL AND v_tenant_id IS NOT NULL THEN
            v_expected_role_name := CASE WHEN v_tier = 'tenant_admin' THEN 'Tenant Admin' ELSE 'User' END;
            SELECT id
            INTO v_primary_role_id
            FROM public.roles
            WHERE tenant_id = v_tenant_id AND name = v_expected_role_name
            LIMIT 1;
        END IF;

        IF v_primary_role_id IS NOT NULL AND v_tenant_id IS NOT NULL THEN
            SELECT COALESCE(jsonb_agg(permission_id), '[]'::jsonb)
            INTO v_permissions
            FROM public.role_permissions
            WHERE tenant_id = v_tenant_id
              AND role_id = v_primary_role_id
              AND permission_id IS NOT NULL;
        END IF;
    END IF;

    RETURN jsonb_build_object(
        'id', v_prof.id,
        'email', v_prof.email,
        'full_name', v_prof.full_name,
        'status', v_prof.status,
        'tenant_id', v_tenant_id,
        'tenant_name', v_tenant_name,
        'tenant_logo_url', v_tenant_logo_url,
        'account_tier', v_tier,
        'primary_role_id', v_primary_role_id,
        'designation', v_prof.designation,
        'must_change_password', COALESCE(v_prof.must_change_password, false),
        'assigned_client_ids', v_client_ids,
        'assigned_site_ids', v_site_ids,
        'assigned_modules', v_modules,
        'permissions', v_permissions
    );
END;
$$;

COMMIT;
