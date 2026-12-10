-- ==============================================================================
-- Migration 18: Seed Default Role Permissions & Auto-Seed on Tenant Creation
-- ==============================================================================
-- Populates public.role_permissions for each tenant's canonical roles:
--   - Tenant Super Admin: all permissions (including offers:send)
--   - Tenant Admin: all permissions (including offers:send)
--   - User: operational permissions excluding admin-only actions
--     (offers:send, offers:approve, users:manage, settings:manage)
--
-- Also updates create_tenant_with_roles() so newly provisioned tenants
-- automatically receive default role_permissions.
-- ==============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.seed_default_role_permissions(p_tenant_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
    -- 1. Tenant Super Admin & Tenant Admin get all permissions
    INSERT INTO public.role_permissions (tenant_id, role_id, permission_id)
    SELECT p_tenant_id, r.id, p.id
    FROM public.roles r
    CROSS JOIN public.permissions p
    WHERE r.tenant_id = p_tenant_id
      AND r.name IN ('Tenant Super Admin', 'Tenant Admin')
    ON CONFLICT (tenant_id, role_id, permission_id) DO NOTHING;

    -- 2. Standard User gets operational permissions (excluding offers:send, offers:approve, users:manage, settings:manage)
    INSERT INTO public.role_permissions (tenant_id, role_id, permission_id)
    SELECT p_tenant_id, r.id, p.id
    FROM public.roles r
    CROSS JOIN public.permissions p
    WHERE r.tenant_id = p_tenant_id
      AND r.name = 'User'
      AND p.id NOT IN ('offers:send', 'offers:approve', 'users:manage', 'settings:manage')
    ON CONFLICT (tenant_id, role_id, permission_id) DO NOTHING;
END;
$$;

REVOKE ALL ON FUNCTION public.seed_default_role_permissions(UUID) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.seed_default_role_permissions(UUID) TO service_role;

-- Backfill all existing tenants
DO $$
DECLARE
    v_tenant_id UUID;
BEGIN
    FOR v_tenant_id IN SELECT id FROM public.tenants LOOP
        PERFORM public.seed_default_role_permissions(v_tenant_id);
    END LOOP;
END;
$$;

-- Update atomic tenant creation RPC to also seed default role_permissions
CREATE OR REPLACE FUNCTION public.create_tenant_with_roles(
    p_name VARCHAR(255),
    p_slug VARCHAR(64),
    p_billing_tier VARCHAR(32) DEFAULT 'standard'
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
DECLARE
    v_tenant public.tenants%ROWTYPE;
BEGIN
    INSERT INTO public.tenants (name, slug, billing_tier, status)
    VALUES (p_name, p_slug, p_billing_tier, 'active')
    RETURNING * INTO v_tenant;

    INSERT INTO public.roles (tenant_id, name, description, is_system_default)
    VALUES
        (v_tenant.id, 'Tenant Super Admin', 'Full control over the tenant organization and its members', TRUE),
        (v_tenant.id, 'Tenant Admin', 'Operational management of team users within the tenant', TRUE),
        (v_tenant.id, 'User', 'Standard team member with access only to allotted tabs and clients', TRUE)
    ON CONFLICT (tenant_id, name) DO NOTHING;

    PERFORM public.seed_default_role_permissions(v_tenant.id);

    RETURN to_jsonb(v_tenant);
END;
$$;

REVOKE ALL ON FUNCTION public.create_tenant_with_roles(
    VARCHAR, VARCHAR, VARCHAR
) FROM PUBLIC, anon, authenticated;

GRANT EXECUTE ON FUNCTION public.create_tenant_with_roles(
    VARCHAR, VARCHAR, VARCHAR
) TO service_role;

COMMIT;
