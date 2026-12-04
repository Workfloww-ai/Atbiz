-- ==============================================================================
-- Migration 16: Fix handle_new_auth_user() for Admin Invites
-- Supabase GoTrue executes auth.users triggers as supabase_auth_admin rather
-- than service_role, so current_setting('role', true) = 'service_role' was
-- always false and forced every invited user (including developers) to
-- 'tenant_user'.
-- Instead, trust account_tier only from raw_app_meta_data (which only
-- service_role / admin.create_user can set; public signups cannot forge it).
-- ==============================================================================

BEGIN;

CREATE OR REPLACE FUNCTION public.handle_new_auth_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_tier VARCHAR(32);
    v_tenant_id UUID;
BEGIN
    -- Only trust account_tier from app_metadata (set exclusively by admin/service_role)
    v_tier := COALESCE(NULLIF(BTRIM(new.raw_app_meta_data->>'account_tier'), ''), 'tenant_user');

    IF v_tier = 'developer' THEN
        v_tenant_id := NULL;
    ELSE
        v_tenant_id := NULLIF(BTRIM(new.raw_app_meta_data->>'tenant_id'), '')::UUID;
        IF v_tenant_id IS NULL THEN
            -- GoTrue's admin/users endpoint may fire AFTER INSERT before custom
            -- app_metadata is persisted, and /api/users/invite immediately upserts
            -- public.profiles with server-validated tenant_id and account_tier.
            -- Public signups without trusted app_metadata receive no profile row
            -- and are blocked by get_current_user (403) and RLS.
            RETURN new;
        END IF;
    END IF;

    INSERT INTO public.profiles (
        id,
        tenant_id,
        email,
        full_name,
        phone,
        account_tier,
        status
    ) VALUES (
        new.id,
        v_tenant_id,
        new.email,
        COALESCE(new.raw_user_meta_data->>'full_name', split_part(new.email, '@', 1)),
        new.raw_user_meta_data->>'phone',
        v_tier,
        'active'
    );
    RETURN new;
END;
$$;

COMMIT;
