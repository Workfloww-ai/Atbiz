-- ==============================================================================
-- Migration 15: Atomic Tenant Creation + Canonical Role Seeding RPC
-- Ensures tenant creation and its 3 canonical default roles commit or roll
-- back together in a single PostgreSQL transaction.
-- ==============================================================================

BEGIN;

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
