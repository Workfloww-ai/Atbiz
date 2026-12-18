-- ==============================================================================
-- Migration 38: Per-Role Applications (Allow same candidate to apply & be
-- screened independently for different roles at the same client/site)
-- ==============================================================================

BEGIN;

-- 1. Add role_name to applications
ALTER TABLE public.applications
    ADD COLUMN IF NOT EXISTS role_name VARCHAR(150) NOT NULL DEFAULT '';

-- 2. Backfill role_name on existing applications from candidate_files where available
UPDATE public.applications a
SET role_name = COALESCE(
    (
        SELECT NULLIF(btrim(cf.role_name), '')
        FROM public.candidate_files cf
        WHERE cf.tenant_id = a.tenant_id
          AND cf.candidate_id = a.candidate_id
          AND cf.client_id = a.client_id
          AND cf.site_id = a.site_id
          AND NULLIF(btrim(cf.role_name), '') IS NOT NULL
        ORDER BY cf.created_at ASC
        LIMIT 1
    ),
    ''
)
WHERE a.role_name = '';

-- 3. Replace uniqueness from (tenant, candidate, client, site) to
--    (tenant, candidate, client, site, role_name)
DROP INDEX IF EXISTS public.uq_applications_candidate_site;

CREATE UNIQUE INDEX IF NOT EXISTS uq_applications_candidate_site_role
    ON public.applications (tenant_id, candidate_id, client_id, site_id, role_name);

-- 4. Update ingest_candidate_atomic to create/match applications per role_name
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
    v_drive_file_id  TEXT := p_file->>'drive_file_id';
    v_email_raw      TEXT := NULLIF(btrim(p_candidate->>'email'), '');
    v_email          TEXT := lower(NULLIF(btrim(p_candidate->>'email'), ''));
    v_phone_norm     TEXT;
    v_first_name     TEXT := NULLIF(btrim(p_candidate->>'first_name'), '');
    v_last_name      TEXT := NULLIF(btrim(p_candidate->>'last_name'), '');
    v_name_norm      TEXT;
    v_client_id      UUID := NULLIF(p_file->>'client_id', '')::uuid;
    v_site_id        UUID := NULLIF(p_file->>'site_id', '')::uuid;
    v_role_name      TEXT := COALESCE(
        NULLIF(btrim(p_application->>'role_name'), ''),
        NULLIF(btrim(p_file->>'role_name'), ''),
        ''
    );
    v_candidate_id   UUID;
    v_file_existed   BOOLEAN := false;
    v_matched        BOOLEAN := false;
    v_app_id         UUID;
    v_app_created    BOOLEAN := false;
    v_task_id        UUID;
    v_task_module    TEXT := NULLIF(p_task->>'module_id', '');
    v_task_title     TEXT := NULLIF(p_task->>'title', '');
BEGIN
    IF v_drive_file_id IS NULL THEN
        RAISE EXCEPTION 'p_file.drive_file_id is required';
    END IF;

    -- Normalize phone to last 10 digits; treat all-zero / short numbers as absent.
    v_phone_norm := right(regexp_replace(
        COALESCE(p_candidate->>'phone', ''), '\D', '', 'g'), 10);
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

    -- Serialize concurrent ingests of the same file / identity.
    PERFORM pg_advisory_xact_lock(
        hashtextextended(p_tenant_id::text || ':file:' || v_drive_file_id, 0));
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

    -- Tier 1: file already known? Reuse its candidate.
    SELECT candidate_id INTO v_candidate_id
    FROM public.candidate_files
    WHERE tenant_id = p_tenant_id AND drive_file_id = v_drive_file_id;
    v_file_existed := FOUND;

    -- Tier 2: exact (name + mobile + email) combination match.
    IF v_candidate_id IS NULL AND v_name_norm IS NOT NULL AND v_phone_norm IS NOT NULL AND v_email IS NOT NULL THEN
        SELECT id INTO v_candidate_id
        FROM public.candidates
        WHERE tenant_id = p_tenant_id
          AND right(regexp_replace(phone, '\D', '', 'g'), 10) = v_phone_norm
          AND lower(email) = v_email
          AND regexp_replace(lower(btrim(COALESCE(first_name, '') || ' ' || COALESCE(last_name, ''))), '\s+', ' ', 'g') = v_name_norm
        ORDER BY created_at LIMIT 1;
    END IF;

    -- Tier 3: identity match by phone (preferring matching name), then email (preferring matching name).
    IF v_candidate_id IS NULL AND v_phone_norm IS NOT NULL THEN
        SELECT id INTO v_candidate_id
        FROM public.candidates
        WHERE tenant_id = p_tenant_id
          AND right(regexp_replace(phone, '\D', '', 'g'), 10) = v_phone_norm
        ORDER BY
            (CASE WHEN v_name_norm IS NOT NULL
                   AND regexp_replace(lower(btrim(COALESCE(first_name, '') || ' ' || COALESCE(last_name, ''))), '\s+', ' ', 'g') = v_name_norm
                  THEN 0 ELSE 1 END),
            created_at
        LIMIT 1;
    END IF;
    IF v_candidate_id IS NULL AND v_email IS NOT NULL THEN
        SELECT id INTO v_candidate_id
        FROM public.candidates
        WHERE tenant_id = p_tenant_id AND lower(email) = v_email
        ORDER BY
            (CASE WHEN v_name_norm IS NOT NULL
                   AND regexp_replace(lower(btrim(COALESCE(first_name, '') || ' ' || COALESCE(last_name, ''))), '\s+', ' ', 'g') = v_name_norm
                  THEN 0 ELSE 1 END),
            created_at
        LIMIT 1;
    END IF;

    -- Tier 4: exact name match when both phone and email are absent.
    IF v_candidate_id IS NULL AND v_phone_norm IS NULL AND v_email IS NULL AND v_name_norm IS NOT NULL THEN
        SELECT id INTO v_candidate_id
        FROM public.candidates
        WHERE tenant_id = p_tenant_id
          AND regexp_replace(lower(btrim(COALESCE(first_name, '') || ' ' || COALESCE(last_name, ''))), '\s+', ' ', 'g') = v_name_norm
        ORDER BY created_at LIMIT 1;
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
            COALESCE(NULLIF(btrim(p_candidate->>'phone'), ''), '+91-0000000000'),
            NULLIF(p_candidate->>'dob', '')::date,
            NULLIF(p_candidate->>'gender', ''),
            NULLIF(p_candidate->>'location', ''),
            NULLIF(p_candidate->>'last_qualification', ''),
            NULLIF(p_candidate->>'experience_years', '')::numeric,
            left(p_candidate->>'raw_resume_text', 5000),
            v_drive_file_id,
            p_file->>'folder_path',
            COALESCE(p_candidate->'extracted_attributes', '{}'::jsonb)
        ) RETURNING id INTO v_candidate_id;
    ELSIF v_matched THEN
        -- Existing person, new file: existing values win, blank contact fields get filled.
        UPDATE public.candidates
        SET email = COALESCE(NULLIF(btrim(email), ''), v_email_raw),
            phone = CASE
                WHEN (phone IS NULL OR btrim(phone) = '' OR phone = '+91-0000000000')
                     AND v_phone_norm IS NOT NULL
                THEN COALESCE(NULLIF(btrim(p_candidate->>'phone'), ''), phone)
                ELSE phone
            END,
            first_name = CASE
                WHEN (first_name IS NULL OR first_name = 'Candidate') AND v_first_name IS NOT NULL AND v_first_name <> 'Candidate'
                THEN v_first_name
                ELSE first_name
            END,
            last_name = COALESCE(NULLIF(btrim(last_name), ''), v_last_name),
            extracted_attributes =
                COALESCE(p_candidate->'extracted_attributes', '{}'::jsonb)
                || extracted_attributes,
            updated_at = now()
        WHERE id = v_candidate_id;
    END IF;

    -- File row: upsert on drive_file_id.
    INSERT INTO public.candidate_files (
        tenant_id, candidate_id, drive_file_id, file_hash, file_name, folder_path,
        client_id, site_id, role_name, file_size_bytes, mime_type, is_unresolved
    ) VALUES (
        p_tenant_id, v_candidate_id, v_drive_file_id,
        NULLIF(p_file->>'file_hash', ''),
        COALESCE(NULLIF(p_file->>'file_name', ''), v_drive_file_id),
        COALESCE(p_file->>'folder_path', ''),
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

    RETURN jsonb_build_object(
        'success',               true,
        'candidate_id',          v_candidate_id,
        'is_existing_candidate', (v_file_existed OR v_matched),
        'file_already_known',    v_file_existed,
        'is_unresolved',         (v_site_id IS NULL),
        'application_id',        v_app_id,
        'application_created',   v_app_created,
        'task_id',               v_task_id
    );
END;
$$;

REVOKE ALL ON FUNCTION public.ingest_candidate_atomic(UUID, JSONB, JSONB, JSONB, JSONB)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.ingest_candidate_atomic(UUID, JSONB, JSONB, JSONB, JSONB)
    TO service_role;

COMMIT;
