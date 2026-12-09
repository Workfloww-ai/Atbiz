-- ==============================================================================
-- Migration 21: Single-Round-Trip Auth User Context RPC
-- Replaces 4-7 sequential Supabase HTTP calls per request in get_current_user()
-- with a single Postgres RPC call returning profile, tenant, assignments, and
-- role permissions as JSONB.
-- ==============================================================================

BEGIN;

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

        SELECT COALESCE(jsonb_agg(module_id), '[]'::jsonb)
        INTO v_modules
        FROM public.user_module_assignments
        WHERE user_id = p_user_id;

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

REVOKE ALL ON FUNCTION public.get_auth_user_context(UUID, UUID) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_auth_user_context(UUID, UUID) TO service_role;

COMMIT;
