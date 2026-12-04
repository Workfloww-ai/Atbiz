-- ==============================================================================
-- Migration 12: Store User Designation on Profiles & Restrict Roles to 4 Tiers
-- ==============================================================================
-- Separates job title/designation (stored on public.profiles.designation) from
-- the 4 fixed access roles in public.roles:
--   1. Developer (global, tenant_id IS NULL)
--   2. Tenant Super Admin
--   3. Tenant Admin
--   4. User
-- ==============================================================================

BEGIN;

-- 1. Add designation column to public.profiles
ALTER TABLE public.profiles
ADD COLUMN IF NOT EXISTS designation TEXT;

-- 2. Backfill profiles.designation from any existing linked role name
UPDATE public.profiles p
SET designation = r.name
FROM public.roles r
WHERE p.primary_role_id = r.id
  AND p.designation IS NULL;

-- 3. Ensure the global Developer role exists (tenant_id IS NULL)
INSERT INTO public.roles (tenant_id, name, description, is_system_default)
SELECT NULL, 'Developer', 'Global platform developer with cross-tenant access', TRUE
WHERE NOT EXISTS (
    SELECT 1 FROM public.roles WHERE tenant_id IS NULL AND name = 'Developer'
);

-- 4. Ensure each existing tenant has the 3 tenant-scoped canonical roles
INSERT INTO public.roles (tenant_id, name, description, is_system_default)
SELECT t.id, r_def.name, r_def.description, TRUE
FROM public.tenants t
CROSS JOIN (
    VALUES
        ('Tenant Super Admin', 'Full control over the tenant organization and its members'),
        ('Tenant Admin', 'Operational management of team users within the tenant'),
        ('User', 'Standard team member with access only to allotted tabs and clients')
) AS r_def(name, description)
ON CONFLICT (tenant_id, name) DO NOTHING;

-- 5. Re-point profiles.primary_role_id to the canonical role matching account_tier
UPDATE public.profiles p
SET primary_role_id = (
    CASE
        WHEN p.account_tier = 'developer' THEN (
            SELECT id FROM public.roles WHERE tenant_id IS NULL AND name = 'Developer' LIMIT 1
        )
        WHEN p.account_tier = 'tenant_super_admin' THEN (
            SELECT id FROM public.roles WHERE tenant_id = p.tenant_id AND name = 'Tenant Super Admin' LIMIT 1
        )
        WHEN p.account_tier = 'tenant_admin' THEN (
            SELECT id FROM public.roles WHERE tenant_id = p.tenant_id AND name = 'Tenant Admin' LIMIT 1
        )
        ELSE (
            SELECT id FROM public.roles WHERE tenant_id = p.tenant_id AND name = 'User' LIMIT 1
        )
    END
);

-- 6. Remove all extra/non-canonical roles from public.roles
DELETE FROM public.roles
WHERE name NOT IN ('Developer', 'Tenant Super Admin', 'Tenant Admin', 'User');

COMMIT;
