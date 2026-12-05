-- ==============================================================================
-- Migration 13: Security & RLS Hardening
-- ==============================================================================
-- Addresses critical & high-priority database security findings:
--   1. Pins search_path on all SECURITY DEFINER functions & revokes anon execute.
--   2. Prevents self-service privilege escalation on public.profiles (trigger + RLS WITH CHECK).
--   3. Hardens handle_new_auth_user() against forged raw_user_meta_data on public signups.
--   4. Sets voice-recordings storage bucket to private (public = false).
--   5. Tightens RLS on candidates, screening_results, voice_recordings, and screening_* tables.
--
-- Rollback Guidance:
--   - Drop trg_prevent_profile_privilege_escalation on public.profiles.
--   - Restore previous policies from 01_phase1_foundation.sql / 03_phase3_tasks_and_recruitment.sql.
-- ==============================================================================

BEGIN;

-- ==============================================================================
-- 1. Lock down SECURITY DEFINER functions (fixed search_path + revoke anon)
-- ==============================================================================
ALTER FUNCTION public.get_current_tenant_id() SET search_path = public, pg_temp;
ALTER FUNCTION public.is_developer() SET search_path = public, pg_temp;
ALTER FUNCTION public.is_tenant_super_admin() SET search_path = public, pg_temp;
ALTER FUNCTION public.is_tenant_admin() SET search_path = public, pg_temp;
ALTER FUNCTION public.has_site_access(UUID) SET search_path = public, pg_temp;
ALTER FUNCTION public.handle_new_auth_user() SET search_path = public, pg_temp;

REVOKE ALL ON FUNCTION public.get_current_tenant_id() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_developer() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_tenant_super_admin() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.is_tenant_admin() FROM PUBLIC, anon;
REVOKE ALL ON FUNCTION public.has_site_access(UUID) FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION public.get_current_tenant_id() TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.is_developer() TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.is_tenant_super_admin() TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.is_tenant_admin() TO authenticated, service_role;
GRANT EXECUTE ON FUNCTION public.has_site_access(UUID) TO authenticated, service_role;

-- ==============================================================================
-- 2. Prevent self-service privilege escalation on public.profiles
-- ==============================================================================
CREATE OR REPLACE FUNCTION public.prevent_profile_privilege_escalation()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
BEGIN
    -- Backend service_role and platform developers may manage all profile fields
    IF current_setting('role', true) = 'service_role' OR public.is_developer() THEN
        RETURN NEW;
    END IF;

    -- Non-admins updating their own profile cannot alter privileged columns
    IF NOT public.is_tenant_admin() THEN
        IF NEW.account_tier IS DISTINCT FROM OLD.account_tier
           OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
           OR NEW.primary_role_id IS DISTINCT FROM OLD.primary_role_id
           OR NEW.status IS DISTINCT FROM OLD.status THEN
            RAISE EXCEPTION 'Unauthorized profile privilege modification';
        END IF;
        RETURN NEW;
    END IF;

    -- Tenant admins cannot promote anyone to developer or move users across tenants
    IF NEW.account_tier = 'developer' AND OLD.account_tier IS DISTINCT FROM 'developer' THEN
        RAISE EXCEPTION 'Only platform developers may assign developer tier';
    END IF;

    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'Tenant admins cannot reassign profile tenant_id';
    END IF;

    -- Tenant admins (non-super-admin) cannot modify super admins or developers
    IF NOT public.is_tenant_super_admin()
       AND OLD.account_tier IN ('developer', 'tenant_super_admin') THEN
        RAISE EXCEPTION 'Only Tenant Super Admin or Developer may modify this account';
    END IF;

    RETURN NEW;
END;
$$;

REVOKE ALL ON FUNCTION public.prevent_profile_privilege_escalation() FROM PUBLIC, anon;

DROP TRIGGER IF EXISTS trg_prevent_profile_privilege_escalation ON public.profiles;
CREATE TRIGGER trg_prevent_profile_privilege_escalation
    BEFORE UPDATE ON public.profiles
    FOR EACH ROW
    EXECUTE FUNCTION public.prevent_profile_privilege_escalation();

DROP POLICY IF EXISTS profiles_update_policy ON public.profiles;
CREATE POLICY profiles_update_policy ON public.profiles
FOR UPDATE USING (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
    OR (id = auth.uid())
)
WITH CHECK (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
    OR (id = auth.uid())
);

-- ==============================================================================
-- 3. Harden handle_new_auth_user() against forged signup metadata
-- ==============================================================================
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
    -- Only trust account_tier metadata when created by service_role (admin invite)
    IF current_setting('role', true) = 'service_role' THEN
        v_tier := COALESCE(new.raw_user_meta_data->>'account_tier', 'tenant_user');
    ELSE
        v_tier := 'tenant_user';
    END IF;

    IF v_tier = 'developer' THEN
        v_tenant_id := NULL;
    ELSE
        v_tenant_id := (new.raw_user_meta_data->>'tenant_id')::UUID;
        IF v_tenant_id IS NULL THEN
            RAISE EXCEPTION 'A valid tenant_id is required to register a non-developer user account.';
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

-- ==============================================================================
-- 4. Make voice-recordings storage bucket private
-- ==============================================================================
UPDATE storage.buckets
SET public = false
WHERE id = 'voice-recordings';

-- ==============================================================================
-- 5. Tighten RLS on candidates, screening_results, voice_recordings
-- ==============================================================================

-- 5a. candidates: site-scoped SELECT & INSERT/UPDATE; admin-only DELETE
DROP POLICY IF EXISTS candidates_select_policy ON public.candidates;
CREATE POLICY candidates_select_policy ON public.candidates
FOR SELECT USING (
    public.is_developer()
    OR (
        tenant_id = public.get_current_tenant_id()
        AND (
            public.is_tenant_admin()
            OR EXISTS (
                SELECT 1 FROM public.applications a
                WHERE a.candidate_id = candidates.id
                  AND a.tenant_id = candidates.tenant_id
                  AND public.has_site_access(a.site_id)
            )
        )
    )
);

DROP POLICY IF EXISTS candidates_write_policy ON public.candidates;
CREATE POLICY candidates_insert_policy ON public.candidates
FOR INSERT WITH CHECK (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
);

CREATE POLICY candidates_update_policy ON public.candidates
FOR UPDATE USING (
    public.is_developer()
    OR (
        tenant_id = public.get_current_tenant_id()
        AND (
            public.is_tenant_admin()
            OR EXISTS (
                SELECT 1 FROM public.applications a
                WHERE a.candidate_id = candidates.id
                  AND a.tenant_id = candidates.tenant_id
                  AND public.has_site_access(a.site_id)
            )
        )
    )
)
WITH CHECK (
    public.is_developer()
    OR tenant_id = public.get_current_tenant_id()
);

CREATE POLICY candidates_delete_policy ON public.candidates
FOR DELETE USING (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
);

-- 5b. screening_results: site-scoped SELECT; service_role-only writes
DROP POLICY IF EXISTS screening_results_policy ON public.screening_results;
CREATE POLICY screening_results_select_policy ON public.screening_results
FOR SELECT USING (
    public.is_developer()
    OR (
        tenant_id = public.get_current_tenant_id()
        AND (
            public.is_tenant_admin()
            OR EXISTS (
                SELECT 1 FROM public.applications a
                WHERE a.id = screening_results.application_id
                  AND a.tenant_id = screening_results.tenant_id
                  AND public.has_site_access(a.site_id)
            )
        )
    )
);

CREATE POLICY screening_results_service_write_policy ON public.screening_results
FOR ALL TO service_role
USING (true) WITH CHECK (true);

-- 5c. voice_recordings: site-scoped SELECT; service_role-only writes
DROP POLICY IF EXISTS voice_recordings_policy ON public.voice_recordings;
CREATE POLICY voice_recordings_select_policy ON public.voice_recordings
FOR SELECT USING (
    public.is_developer()
    OR (
        tenant_id = public.get_current_tenant_id()
        AND (
            public.is_tenant_admin()
            OR EXISTS (
                SELECT 1 FROM public.applications a
                WHERE a.id = voice_recordings.application_id
                  AND a.tenant_id = voice_recordings.tenant_id
                  AND public.has_site_access(a.site_id)
            )
        )
    )
);

CREATE POLICY voice_recordings_service_write_policy ON public.voice_recordings
FOR ALL TO service_role
USING (true) WITH CHECK (true);

-- ==============================================================================
-- 6. Tighten RLS on screening_webhook_events, screening_cohorts,
--    screening_cycles, screening_call_interactions (if present)
-- ==============================================================================
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'screening_webhook_events') THEN
        EXECUTE 'DROP POLICY IF EXISTS rls_screening_webhooks_tenant_policy ON public.screening_webhook_events';
        EXECUTE 'DROP POLICY IF EXISTS screening_webhooks_service_only ON public.screening_webhook_events';
        EXECUTE 'CREATE POLICY screening_webhooks_service_only ON public.screening_webhook_events FOR ALL TO service_role USING (true) WITH CHECK (true)';
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'screening_cohorts') THEN
        EXECUTE 'DROP POLICY IF EXISTS rls_screening_cohorts_tenant_policy ON public.screening_cohorts';
        EXECUTE 'DROP POLICY IF EXISTS screening_cohorts_select_policy ON public.screening_cohorts';
        EXECUTE 'DROP POLICY IF EXISTS screening_cohorts_service_write_policy ON public.screening_cohorts';
        EXECUTE 'CREATE POLICY screening_cohorts_select_policy ON public.screening_cohorts FOR SELECT USING (public.is_developer() OR (tenant_id = public.get_current_tenant_id() AND deleted_at IS NULL))';
        EXECUTE 'CREATE POLICY screening_cohorts_service_write_policy ON public.screening_cohorts FOR ALL TO service_role USING (true) WITH CHECK (true)';
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'screening_cycles') THEN
        EXECUTE 'DROP POLICY IF EXISTS rls_screening_cycles_tenant_policy ON public.screening_cycles';
        EXECUTE 'DROP POLICY IF EXISTS screening_cycles_select_policy ON public.screening_cycles';
        EXECUTE 'DROP POLICY IF EXISTS screening_cycles_service_write_policy ON public.screening_cycles';
        EXECUTE 'CREATE POLICY screening_cycles_select_policy ON public.screening_cycles FOR SELECT USING (public.is_developer() OR (tenant_id = public.get_current_tenant_id() AND deleted_at IS NULL AND (public.is_tenant_admin() OR EXISTS (SELECT 1 FROM public.applications a WHERE a.id = screening_cycles.application_id AND a.tenant_id = screening_cycles.tenant_id AND public.has_site_access(a.site_id)))))';
        EXECUTE 'CREATE POLICY screening_cycles_service_write_policy ON public.screening_cycles FOR ALL TO service_role USING (true) WITH CHECK (true)';
    END IF;

    IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'screening_call_interactions') THEN
        EXECUTE 'DROP POLICY IF EXISTS rls_screening_interactions_tenant_policy ON public.screening_call_interactions';
        EXECUTE 'DROP POLICY IF EXISTS screening_interactions_select_policy ON public.screening_call_interactions';
        EXECUTE 'DROP POLICY IF EXISTS screening_interactions_service_write_policy ON public.screening_call_interactions';
        EXECUTE 'CREATE POLICY screening_interactions_select_policy ON public.screening_call_interactions FOR SELECT USING (public.is_developer() OR (tenant_id = public.get_current_tenant_id() AND deleted_at IS NULL AND public.is_tenant_admin()))';
        EXECUTE 'CREATE POLICY screening_interactions_service_write_policy ON public.screening_call_interactions FOR ALL TO service_role USING (true) WITH CHECK (true)';
    END IF;
END $$;

COMMIT;
