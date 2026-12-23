-- ==============================================================================
-- Migration 39: Persistent Duplicate Audit Events & Identity Backfill Fix
-- Description:
--   1. Creates public.duplicate_audit_events to persistently store file-level
--      duplicate detection details (detection_type, matched_fields, score,
--      uploaded/matched file names and Drive paths, fields backfilled/changed,
--      and action taken).
--   2. Enhances public.ingest_candidate_atomic to:
--      - Check file_hash (Tier 1.5 content match) in addition to drive_file_id
--        and (name + mobile + email) identity matching.
--      - Use consistent identity scoring (+4 mobile, +4 email, +2 name).
--      - Backfill missing candidate fields (email, phone, first_name, last_name,
--        location, last_qualification, experience_years, dob, raw_resume_text)
--        without overwriting valid existing values.
--      - Update extracted_attributes (duplicate_files, flags, locations_present).
--      - Record a persistent row in public.duplicate_audit_events.
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.duplicate_audit_events (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    candidate_id        UUID NOT NULL REFERENCES public.candidates(id) ON DELETE CASCADE,
    uploaded_file_id    TEXT NOT NULL,
    matched_file_id     TEXT,
    detection_type      TEXT NOT NULL CHECK (
        detection_type IN ('drive_file_id_match', 'file_hash_match', 'identity_match')
    ),
    matched_fields      TEXT[] NOT NULL DEFAULT '{}',
    matching_score      INTEGER,
    uploaded_file_name  TEXT,
    matched_file_name   TEXT,
    uploaded_folder_path TEXT,
    matched_folder_path TEXT,
    action_taken        TEXT NOT NULL,
    fields_backfilled   TEXT[] NOT NULL DEFAULT '{}',
    fields_changed      JSONB NOT NULL DEFAULT '{}'::jsonb,
    application_id      UUID REFERENCES public.applications(id) ON DELETE SET NULL,
    application_created BOOLEAN NOT NULL DEFAULT false,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_dup_audit_tenant_created
    ON public.duplicate_audit_events (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_dup_audit_tenant_candidate
    ON public.duplicate_audit_events (tenant_id, candidate_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_dup_audit_tenant_type
    ON public.duplicate_audit_events (tenant_id, detection_type);

ALTER TABLE public.duplicate_audit_events ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS dup_audit_select_tenant ON public.duplicate_audit_events;
CREATE POLICY dup_audit_select_tenant
    ON public.duplicate_audit_events
    FOR SELECT
    TO authenticated
    USING (tenant_id = (auth.jwt() -> 'app_metadata' ->> 'tenant_id')::uuid);

GRANT ALL ON TABLE public.duplicate_audit_events TO service_role;
GRANT SELECT ON TABLE public.duplicate_audit_events TO authenticated;

CREATE OR REPLACE FUNCTION public.ingest_candidate_atomic(
    p_tenant_id   UUID,
    p_candidate   JSONB,
    p_file        JSONB,
    p_application JSONB DEFAULT NULL,
    p_task        JSONB DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    v_drive_file_id     TEXT := p_file->>'drive_file_id';
    v_file_hash         TEXT := NULLIF(btrim(p_file->>'file_hash'), '');
    v_file_name         TEXT := COALESCE(NULLIF(p_file->>'file_name', ''), p_file->>'drive_file_id');
    v_folder_path       TEXT := COALESCE(p_file->>'folder_path', '');
    v_email_raw         TEXT := NULLIF(btrim(p_candidate->>'email'), '');
    v_email             TEXT := lower(NULLIF(btrim(p_candidate->>'email'), ''));
    v_phone_raw         TEXT := NULLIF(btrim(p_candidate->>'phone'), '');
    v_phone_norm        TEXT;
    v_first_name        TEXT := NULLIF(btrim(p_candidate->>'first_name'), '');
    v_last_name         TEXT := NULLIF(btrim(p_candidate->>'last_name'), '');
    v_name_norm         TEXT;
    v_location          TEXT := NULLIF(btrim(p_candidate->>'location'), '');
    v_last_qual         TEXT := NULLIF(btrim(p_candidate->>'last_qualification'), '');
    v_exp_years         NUMERIC := NULLIF(p_candidate->>'experience_years', '')::numeric;
    v_dob               DATE := NULLIF(p_candidate->>'dob', '')::date;
    v_raw_text          TEXT := NULLIF(left(p_candidate->>'raw_resume_text', 5000), '');
    v_client_id         UUID := NULLIF(p_file->>'client_id', '')::uuid;
    v_site_id           UUID := NULLIF(p_file->>'site_id', '')::uuid;
    v_role_name         TEXT := COALESCE(
        NULLIF(btrim(p_application->>'role_name'), ''),
        NULLIF(btrim(p_file->>'role_name'), ''),
        ''
    );

    v_candidate_id      UUID;
    v_existing_row      RECORD;
    v_file_existed      BOOLEAN := false;
    v_matched           BOOLEAN := false;
    v_detection_type    TEXT := NULL;
    v_matched_fields    TEXT[] := '{}';
    v_matching_score    INTEGER := NULL;
    v_matched_file_id   TEXT := NULL;
    v_matched_file_name TEXT := NULL;
    v_matched_path      TEXT := NULL;
    v_action_taken      TEXT := 'created';
    v_fields_backfilled TEXT[] := '{}';
    v_fields_changed    JSONB := '{}'::jsonb;

    v_app_id            UUID;
    v_app_created       BOOLEAN := false;
    v_task_id           UUID;
    v_task_module       TEXT := NULLIF(p_task->>'module_id', '');
    v_task_title        TEXT := NULLIF(p_task->>'title', '');

    v_existing_attrs    JSONB;
    v_dup_files         JSONB;
    v_flags             JSONB;
    v_locs              JSONB;
    v_existing_phone_n  TEXT;
    v_existing_email_n  TEXT;
    v_existing_name_n   TEXT;
BEGIN
    IF v_drive_file_id IS NULL THEN
        RAISE EXCEPTION 'p_file.drive_file_id is required';
    END IF;

    -- Normalize phone to last 10 digits; treat all-zero / short numbers as absent.
    v_phone_norm := right(regexp_replace(
        COALESCE(v_phone_raw, ''), '\D', '', 'g'), 10);
    IF v_phone_norm !~ '^\d{10}$' OR v_phone_norm ~ '^0+$' THEN
        v_phone_norm := NULL;
    END IF;

    -- Normalize full name for (name, mobile, email) combination dedupe.
    v_name_norm := NULLIF(regexp_replace(
        lower(btrim(COALESCE(v_first_name, '') || ' ' || COALESCE(v_last_name, ''))),
        '\s+', ' ', 'g'
    ), '');
    IF v_name_norm = 'candidate' OR char_length(COALESCE(v_name_norm, '')) < 3 THEN
        v_name_norm := NULL;
    END IF;

    -- Serialize concurrent ingests of the same file / hash / identity.
    PERFORM pg_advisory_xact_lock(
        hashtextextended(p_tenant_id::text || ':file:' || v_drive_file_id, 0));
    IF v_file_hash IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(p_tenant_id::text || ':hash:' || v_file_hash, 0));
    END IF;
    IF v_phone_norm IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(p_tenant_id::text || ':phone:' || v_phone_norm, 0));
    END IF;
    IF v_email IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(p_tenant_id::text || ':email:' || v_email, 0));
    END IF;
    IF v_phone_norm IS NULL AND v_email IS NULL AND v_name_norm IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(
            hashtextextended(p_tenant_id::text || ':name:' || v_name_norm, 0));
    END IF;

    -- Tier 1: Drive File ID match
    SELECT cf.candidate_id, cf.drive_file_id, cf.file_name, cf.folder_path
    INTO v_candidate_id, v_matched_file_id, v_matched_file_name, v_matched_path
    FROM public.candidate_files cf
    WHERE cf.tenant_id = p_tenant_id AND cf.drive_file_id = v_drive_file_id
    LIMIT 1;
    v_file_existed := FOUND;
    IF v_file_existed THEN
        v_detection_type := 'drive_file_id_match';
        v_matched_fields := ARRAY['drive_file_id'];
        v_action_taken := 'skipped';
    END IF;

    -- Tier 1.5: File Content Hash match (different Drive File ID, identical bytes)
    IF v_candidate_id IS NULL AND v_file_hash IS NOT NULL THEN
        SELECT cf.candidate_id, cf.drive_file_id, cf.file_name, cf.folder_path
        INTO v_candidate_id, v_matched_file_id, v_matched_file_name, v_matched_path
        FROM public.candidate_files cf
        WHERE cf.tenant_id = p_tenant_id AND cf.file_hash = v_file_hash
        ORDER BY cf.created_at ASC
        LIMIT 1;

        IF v_candidate_id IS NULL THEN
            SELECT c.id, c.drive_file_id, NULL, c.drive_folder_path
            INTO v_candidate_id, v_matched_file_id, v_matched_file_name, v_matched_path
            FROM public.candidates c
            WHERE c.tenant_id = p_tenant_id
              AND c.extracted_attributes->>'file_hash' = v_file_hash
            ORDER BY c.created_at ASC
            LIMIT 1;
        END IF;

        IF v_candidate_id IS NOT NULL THEN
            v_detection_type := 'file_hash_match';
            v_matched_fields := ARRAY['file_hash'];
            v_action_taken := 'duplicate_content_detected';
        END IF;
    END IF;

    -- Tier 2/3: Identity match scored by mobile (+4), email (+4), exact full name (+2)
    IF v_candidate_id IS NULL AND (v_phone_norm IS NOT NULL OR v_email IS NOT NULL) THEN
        SELECT
            c.id,
            (
                CASE WHEN v_phone_norm IS NOT NULL AND right(regexp_replace(COALESCE(c.phone, ''), '\D', '', 'g'), 10) = v_phone_norm THEN 4 ELSE 0 END
                + CASE WHEN v_email IS NOT NULL AND lower(btrim(COALESCE(c.email, ''))) = v_email THEN 4 ELSE 0 END
                + CASE WHEN v_name_norm IS NOT NULL AND regexp_replace(lower(btrim(COALESCE(c.first_name, '') || ' ' || COALESCE(c.last_name, ''))), '\s+', ' ', 'g') = v_name_norm THEN 2 ELSE 0 END
            ) AS score,
            array_remove(ARRAY[
                CASE WHEN v_name_norm IS NOT NULL AND regexp_replace(lower(btrim(COALESCE(c.first_name, '') || ' ' || COALESCE(c.last_name, ''))), '\s+', ' ', 'g') = v_name_norm THEN 'name' ELSE NULL END,
                CASE WHEN v_phone_norm IS NOT NULL AND right(regexp_replace(COALESCE(c.phone, ''), '\D', '', 'g'), 10) = v_phone_norm THEN 'mobile' ELSE NULL END,
                CASE WHEN v_email IS NOT NULL AND lower(btrim(COALESCE(c.email, ''))) = v_email THEN 'email' ELSE NULL END
            ], NULL)
        INTO v_candidate_id, v_matching_score, v_matched_fields
        FROM public.candidates c
        WHERE c.tenant_id = p_tenant_id
          AND (
              (v_phone_norm IS NOT NULL AND right(regexp_replace(COALESCE(c.phone, ''), '\D', '', 'g'), 10) = v_phone_norm)
              OR (v_email IS NOT NULL AND lower(btrim(COALESCE(c.email, ''))) = v_email)
          )
        ORDER BY score DESC, c.created_at ASC
        LIMIT 1;

        IF v_candidate_id IS NOT NULL THEN
            v_detection_type := 'identity_match';
            v_action_taken := 'existing_candidate_updated';
        END IF;
    END IF;

    -- Tier 4: Exact name match when both phone and email are absent
    IF v_candidate_id IS NULL AND v_phone_norm IS NULL AND v_email IS NULL AND v_name_norm IS NOT NULL THEN
        SELECT c.id INTO v_candidate_id
        FROM public.candidates c
        WHERE c.tenant_id = p_tenant_id
          AND regexp_replace(lower(btrim(COALESCE(c.first_name, '') || ' ' || COALESCE(c.last_name, ''))), '\s+', ' ', 'g') = v_name_norm
        ORDER BY c.created_at ASC
        LIMIT 1;

        IF v_candidate_id IS NOT NULL THEN
            v_detection_type := 'identity_match';
            v_matched_fields := ARRAY['name'];
            v_matching_score := 2;
            v_action_taken := 'existing_candidate_updated';
        END IF;
    END IF;

    v_matched := (v_candidate_id IS NOT NULL) AND NOT v_file_existed;

    IF v_candidate_id IS NULL THEN
        INSERT INTO public.candidates (
            tenant_id, first_name, last_name, email, phone, dob, gender,
            location, last_qualification, experience_years, raw_resume_text,
            drive_file_id, drive_folder_path, extracted_attributes
        ) VALUES (
            p_tenant_id,
            COALESCE(v_first_name, 'Candidate'),
            v_last_name,
            v_email_raw,
            COALESCE(v_phone_raw, '+91-0000000000'),
            v_dob,
            NULLIF(p_candidate->>'gender', ''),
            v_location,
            v_last_qual,
            v_exp_years,
            v_raw_text,
            v_drive_file_id,
            v_folder_path,
            COALESCE(p_candidate->'extracted_attributes', '{}'::jsonb)
        ) RETURNING id INTO v_candidate_id;
    ELSIF v_matched THEN
        SELECT * INTO v_existing_row
        FROM public.candidates
        WHERE id = v_candidate_id
        FOR UPDATE;

        -- Lookup existing primary file if not already captured
        IF v_matched_file_id IS NULL THEN
            SELECT cf.drive_file_id, cf.file_name, cf.folder_path
            INTO v_matched_file_id, v_matched_file_name, v_matched_path
            FROM public.candidate_files cf
            WHERE cf.tenant_id = p_tenant_id AND cf.candidate_id = v_candidate_id
            ORDER BY cf.created_at ASC
            LIMIT 1;

            IF v_matched_file_id IS NULL THEN
                v_matched_file_id := v_existing_row.drive_file_id;
                v_matched_path := v_existing_row.drive_folder_path;
            END IF;
        END IF;

        -- Track backfilled fields vs changed (conflicting) fields
        IF (v_existing_row.email IS NULL OR btrim(v_existing_row.email) = '') AND v_email_raw IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'email');
        ELSIF v_email IS NOT NULL AND v_existing_row.email IS NOT NULL AND lower(btrim(v_existing_row.email)) <> v_email THEN
            v_fields_changed := v_fields_changed || jsonb_build_object('email', jsonb_build_object('existing', v_existing_row.email, 'uploaded', v_email_raw));
        END IF;

        v_existing_phone_n := right(regexp_replace(COALESCE(v_existing_row.phone, ''), '\D', '', 'g'), 10);
        IF (v_existing_row.phone IS NULL OR btrim(v_existing_row.phone) = '' OR v_existing_row.phone = '+91-0000000000') AND v_phone_norm IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'phone');
        ELSIF v_phone_norm IS NOT NULL AND v_existing_phone_n ~ '^\d{10}$' AND v_existing_phone_n <> v_phone_norm THEN
            v_fields_changed := v_fields_changed || jsonb_build_object('phone', jsonb_build_object('existing', v_existing_row.phone, 'uploaded', v_phone_raw));
        END IF;

        IF (v_existing_row.first_name IS NULL OR v_existing_row.first_name = 'Candidate') AND v_first_name IS NOT NULL AND v_first_name <> 'Candidate' THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'first_name');
        END IF;
        IF (v_existing_row.last_name IS NULL OR btrim(v_existing_row.last_name) = '') AND v_last_name IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'last_name');
        END IF;
        IF (v_existing_row.location IS NULL OR btrim(v_existing_row.location) = '') AND v_location IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'location');
        END IF;
        IF (v_existing_row.last_qualification IS NULL OR btrim(v_existing_row.last_qualification) = '') AND v_last_qual IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'last_qualification');
        END IF;
        IF v_existing_row.experience_years IS NULL AND v_exp_years IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'experience_years');
        END IF;
        IF v_existing_row.dob IS NULL AND v_dob IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'dob');
        END IF;
        IF (v_existing_row.raw_resume_text IS NULL OR btrim(v_existing_row.raw_resume_text) = '') AND v_raw_text IS NOT NULL THEN
            v_fields_backfilled := array_append(v_fields_backfilled, 'raw_resume_text');
        END IF;

        v_existing_attrs := COALESCE(v_existing_row.extracted_attributes, '{}'::jsonb);
        v_dup_files := COALESCE(v_existing_attrs->'duplicate_files', '[]'::jsonb);
        IF v_folder_path <> '' AND v_folder_path <> COALESCE(v_existing_row.drive_folder_path, '') AND NOT (v_dup_files @> to_jsonb(v_folder_path)) THEN
            v_dup_files := v_dup_files || to_jsonb(v_folder_path);
        END IF;

        v_flags := COALESCE(v_existing_attrs->'flags', '[]'::jsonb);
        IF NOT (v_flags @> '"duplicate_resume_uploaded"'::jsonb) THEN
            v_flags := v_flags || '"duplicate_resume_uploaded"'::jsonb;
        END IF;
        IF NOT (v_flags @> '"already_present"'::jsonb) THEN
            v_flags := v_flags || '"already_present"'::jsonb;
        END IF;

        v_existing_attrs := (COALESCE(p_candidate->'extracted_attributes', '{}'::jsonb) || v_existing_attrs)
            || jsonb_build_object('duplicate_files', v_dup_files, 'flags', v_flags);

        UPDATE public.candidates
        SET email              = COALESCE(NULLIF(btrim(email), ''), v_email_raw),
            phone              = CASE
                WHEN (phone IS NULL OR btrim(phone) = '' OR phone = '+91-0000000000')
                     AND v_phone_norm IS NOT NULL
                THEN COALESCE(v_phone_raw, phone)
                ELSE phone
            END,
            first_name         = CASE
                WHEN (first_name IS NULL OR first_name = 'Candidate') AND v_first_name IS NOT NULL AND v_first_name <> 'Candidate'
                THEN v_first_name
                ELSE first_name
            END,
            last_name          = COALESCE(NULLIF(btrim(last_name), ''), v_last_name),
            location           = COALESCE(NULLIF(btrim(location), ''), v_location),
            last_qualification = COALESCE(NULLIF(btrim(last_qualification), ''), v_last_qual),
            experience_years   = COALESCE(experience_years, v_exp_years),
            dob                = COALESCE(dob, v_dob),
            raw_resume_text    = COALESCE(NULLIF(btrim(raw_resume_text), ''), v_raw_text),
            extracted_attributes = v_existing_attrs,
            updated_at         = now()
        WHERE id = v_candidate_id;
    END IF;

    -- File row: upsert on drive_file_id.
    INSERT INTO public.candidate_files (
        tenant_id, candidate_id, drive_file_id, file_hash, file_name, folder_path,
        client_id, site_id, role_name, file_size_bytes, mime_type, is_unresolved
    ) VALUES (
        p_tenant_id, v_candidate_id, v_drive_file_id,
        v_file_hash,
        v_file_name,
        v_folder_path,
        v_client_id, v_site_id,
        NULLIF(v_role_name, ''),
        NULLIF(p_file->>'file_size_bytes', '')::bigint,
        NULLIF(p_file->>'mime_type', ''),
        (v_site_id IS NULL)
    )
    ON CONFLICT (tenant_id, drive_file_id) DO UPDATE
    SET file_name     = EXCLUDED.file_name,
        folder_path   = EXCLUDED.folder_path,
        file_hash     = COALESCE(EXCLUDED.file_hash, public.candidate_files.file_hash),
        client_id     = COALESCE(EXCLUDED.client_id, public.candidate_files.client_id),
        site_id       = COALESCE(EXCLUDED.site_id, public.candidate_files.site_id),
        role_name     = COALESCE(EXCLUDED.role_name, public.candidate_files.role_name),
        is_unresolved = (COALESCE(EXCLUDED.site_id, public.candidate_files.site_id) IS NULL),
        updated_at    = now();

    IF p_application IS NOT NULL AND v_client_id IS NOT NULL AND v_site_id IS NOT NULL THEN
        INSERT INTO public.applications (
            tenant_id, candidate_id, client_id, site_id, role_name, stage, status
        ) VALUES (
            p_tenant_id, v_candidate_id, v_client_id, v_site_id, v_role_name,
            COALESCE(p_application->>'stage', 'applied'),
            COALESCE(p_application->>'status', 'active')
        )
        ON CONFLICT (tenant_id, candidate_id, client_id, site_id, role_name) DO NOTHING
        RETURNING id INTO v_app_id;

        IF v_app_id IS NOT NULL THEN
            v_app_created := true;
        ELSE
            SELECT id INTO v_app_id
            FROM public.applications
            WHERE tenant_id = p_tenant_id AND candidate_id = v_candidate_id
              AND client_id = v_client_id AND site_id = v_site_id
              AND role_name = v_role_name;
        END IF;

        IF p_task IS NOT NULL AND v_task_module IS NOT NULL AND v_task_title IS NOT NULL THEN
            INSERT INTO public.work_tasks (
                tenant_id, client_id, site_id, module_id, title, description,
                related_entity_type, related_entity_id, priority, status
            ) VALUES (
                p_tenant_id, v_client_id, v_site_id, v_task_module, v_task_title,
                p_task->>'description',
                'candidate', v_candidate_id,
                COALESCE(p_task->>'priority', 'medium'), 'pending'
            )
            ON CONFLICT (tenant_id, client_id, site_id, module_id,
                         related_entity_type, related_entity_id) DO NOTHING
            RETURNING id INTO v_task_id;
        END IF;
    END IF;

    IF v_matched THEN
        IF v_app_created AND v_detection_type = 'identity_match' AND array_length(v_fields_backfilled, 1) IS NULL THEN
            v_action_taken := 'application_created';
        END IF;

        INSERT INTO public.duplicate_audit_events (
            tenant_id, candidate_id, uploaded_file_id, matched_file_id,
            detection_type, matched_fields, matching_score,
            uploaded_file_name, matched_file_name,
            uploaded_folder_path, matched_folder_path,
            action_taken, fields_backfilled, fields_changed,
            application_id, application_created
        ) VALUES (
            p_tenant_id, v_candidate_id, v_drive_file_id, v_matched_file_id,
            v_detection_type, COALESCE(v_matched_fields, '{}'), v_matching_score,
            v_file_name, v_matched_file_name,
            v_folder_path, v_matched_path,
            v_action_taken, COALESCE(v_fields_backfilled, '{}'), COALESCE(v_fields_changed, '{}'::jsonb),
            v_app_id, v_app_created
        );
    END IF;

    RETURN jsonb_build_object(
        'success',               true,
        'candidate_id',          v_candidate_id,
        'is_existing_candidate', (v_file_existed OR v_matched),
        'file_already_known',    v_file_existed,
        'is_unresolved',         (v_site_id IS NULL),
        'application_id',        v_app_id,
        'application_created',   v_app_created,
        'task_id',               v_task_id,
        'detection_type',        v_detection_type,
        'matched_fields',        to_jsonb(COALESCE(v_matched_fields, '{}')),
        'matching_score',        v_matching_score,
        'matched_file_id',       v_matched_file_id,
        'matched_file_name',     v_matched_file_name,
        'matched_folder_path',   v_matched_path,
        'action_taken',          v_action_taken,
        'fields_backfilled',     to_jsonb(COALESCE(v_fields_backfilled, '{}')),
        'fields_changed',        COALESCE(v_fields_changed, '{}'::jsonb)
    );
END;
$$;

REVOKE ALL ON FUNCTION public.ingest_candidate_atomic(UUID, JSONB, JSONB, JSONB, JSONB)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ingest_candidate_atomic(UUID, JSONB, JSONB, JSONB, JSONB)
    TO service_role;

COMMIT;
