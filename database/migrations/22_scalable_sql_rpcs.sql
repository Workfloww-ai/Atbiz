-- ==============================================================================
-- Migration 22: Scalable SQL Aggregation & Pagination RPCs
-- 1. get_ingest_candidate_counts: SQL COUNT(*) / SUM() for /api/ingest/status
-- 2. get_candidate_tree_counts: SQL GROUP BY for /api/candidates/meta/tree
-- 3. search_candidates_page: SQL JOIN/EXISTS filtering & pagination for /api/candidates
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 1. Ingest Status Candidate & Duplicate Counts
-- ------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.get_ingest_candidate_counts(
    p_tenant_id UUID
)
RETURNS JSONB
LANGUAGE sql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
    SELECT jsonb_build_object(
        'total_candidates', COUNT(*)::bigint,
        'latest_created_at', MAX(created_at),
        'duplicate_files_count', COALESCE(SUM(
            CASE
                WHEN jsonb_typeof(extracted_attributes->'duplicate_files') = 'array'
                     AND jsonb_array_length(extracted_attributes->'duplicate_files') > 0
                THEN jsonb_array_length(extracted_attributes->'duplicate_files')
                WHEN jsonb_typeof(extracted_attributes->'flags') = 'array'
                     AND (extracted_attributes->'flags') ? 'duplicate_resume_uploaded'
                THEN 1
                ELSE 0
            END
        ), 0)::bigint,
        'candidates_with_duplicates', COUNT(*) FILTER (
            WHERE (
                jsonb_typeof(extracted_attributes->'duplicate_files') = 'array'
                AND jsonb_array_length(extracted_attributes->'duplicate_files') > 0
            ) OR (
                jsonb_typeof(extracted_attributes->'flags') = 'array'
                AND (extracted_attributes->'flags') ? 'duplicate_resume_uploaded'
            )
        )::bigint
    )
    FROM public.candidates
    WHERE tenant_id = p_tenant_id;
$$;

REVOKE ALL ON FUNCTION public.get_ingest_candidate_counts(UUID) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_ingest_candidate_counts(UUID) TO service_role;


-- ------------------------------------------------------------------------------
-- 2. Resume Desk Sidebar Tree Counts (GROUP BY in SQL)
-- ------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.get_candidate_tree_counts(
    p_tenant_id UUID,
    p_is_admin BOOLEAN DEFAULT TRUE,
    p_assigned_client_ids UUID[] DEFAULT NULL,
    p_assigned_site_ids UUID[] DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_total_count BIGINT := 0;
    v_client_counts JSONB := '{}'::jsonb;
    v_site_counts JSONB := '{}'::jsonb;
    v_site_roles JSONB := '{}'::jsonb;
BEGIN
    IF p_is_admin THEN
        SELECT COUNT(*) INTO v_total_count
        FROM public.candidates
        WHERE tenant_id = p_tenant_id;
    ELSE
        SELECT COUNT(DISTINCT a.candidate_id) INTO v_total_count
        FROM public.applications a
        JOIN public.candidates c ON c.id = a.candidate_id AND c.tenant_id = p_tenant_id
        WHERE a.tenant_id = p_tenant_id
          AND (
              (p_assigned_client_ids IS NOT NULL AND a.client_id = ANY(p_assigned_client_ids))
              OR (p_assigned_site_ids IS NOT NULL AND a.site_id = ANY(p_assigned_site_ids))
          );
    END IF;

    SELECT COALESCE(jsonb_object_agg(client_id::text, cnt), '{}'::jsonb)
    INTO v_client_counts
    FROM (
        SELECT a.client_id, COUNT(*)::bigint AS cnt
        FROM public.applications a
        JOIN public.candidates c ON c.id = a.candidate_id AND c.tenant_id = p_tenant_id
        WHERE a.tenant_id = p_tenant_id
          AND a.client_id IS NOT NULL
          AND (
              p_is_admin
              OR (p_assigned_client_ids IS NOT NULL AND a.client_id = ANY(p_assigned_client_ids))
              OR (p_assigned_site_ids IS NOT NULL AND a.site_id = ANY(p_assigned_site_ids))
          )
        GROUP BY a.client_id
    ) sub_c;

    SELECT COALESCE(jsonb_object_agg(site_id::text, cnt), '{}'::jsonb)
    INTO v_site_counts
    FROM (
        SELECT a.site_id, COUNT(*)::bigint AS cnt
        FROM public.applications a
        JOIN public.candidates c ON c.id = a.candidate_id AND c.tenant_id = p_tenant_id
        WHERE a.tenant_id = p_tenant_id
          AND a.site_id IS NOT NULL
          AND (
              p_is_admin
              OR (p_assigned_client_ids IS NOT NULL AND a.client_id = ANY(p_assigned_client_ids))
              OR (p_assigned_site_ids IS NOT NULL AND a.site_id = ANY(p_assigned_site_ids))
          )
        GROUP BY a.site_id
    ) sub_s;

    SELECT COALESCE(jsonb_object_agg(site_id::text, roles_obj), '{}'::jsonb)
    INTO v_site_roles
    FROM (
        SELECT site_id, jsonb_object_agg(role_name, cnt) AS roles_obj
        FROM (
            SELECT
                a.site_id,
                COALESCE(
                    NULLIF((
                        SELECT loc->>'role_name'
                        FROM jsonb_array_elements(
                            CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
                                 THEN c.extracted_attributes->'locations_present'
                                 ELSE '[]'::jsonb END
                        ) loc
                        WHERE loc->>'site_id' = a.site_id::text
                        LIMIT 1
                    ), ''),
                    NULLIF(split_part(trim(both '/' from COALESCE(c.drive_folder_path, '')), '/', 3), ''),
                    'General'
                ) AS role_name,
                COUNT(*)::bigint AS cnt
            FROM public.applications a
            JOIN public.candidates c ON c.id = a.candidate_id AND c.tenant_id = p_tenant_id
            WHERE a.tenant_id = p_tenant_id
              AND a.site_id IS NOT NULL
              AND (
                  p_is_admin
                  OR (p_assigned_client_ids IS NOT NULL AND a.client_id = ANY(p_assigned_client_ids))
                  OR (p_assigned_site_ids IS NOT NULL AND a.site_id = ANY(p_assigned_site_ids))
              )
            GROUP BY a.site_id, role_name
        ) role_counts
        GROUP BY site_id
    ) sub_r;

    RETURN jsonb_build_object(
        'total_count', v_total_count,
        'client_counts', v_client_counts,
        'site_counts', v_site_counts,
        'site_roles', v_site_roles
    );
END;
$$;

REVOKE ALL ON FUNCTION public.get_candidate_tree_counts(UUID, BOOLEAN, UUID[], UUID[]) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.get_candidate_tree_counts(UUID, BOOLEAN, UUID[], UUID[]) TO service_role;


-- ------------------------------------------------------------------------------
-- 3. Candidate Search, Filtering, and Pagination in SQL
-- ------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.search_candidates_page(
    p_tenant_id UUID,
    p_is_admin BOOLEAN DEFAULT TRUE,
    p_assigned_client_ids UUID[] DEFAULT NULL,
    p_assigned_site_ids UUID[] DEFAULT NULL,
    p_client_id UUID DEFAULT NULL,
    p_site_id UUID DEFAULT NULL,
    p_role TEXT DEFAULT NULL,
    p_status TEXT DEFAULT NULL,
    p_search TEXT DEFAULT NULL,
    p_sort_by TEXT DEFAULT 'created_at',
    p_sort_order TEXT DEFAULT 'desc',
    p_limit INTEGER DEFAULT 50,
    p_offset INTEGER DEFAULT 0
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_status TEXT := LOWER(BTRIM(COALESCE(p_status, '')));
    v_has_status BOOLEAN := (v_status <> '' AND v_status <> 'all');
    v_role TEXT := LOWER(BTRIM(COALESCE(p_role, '')));
    v_has_role BOOLEAN := (v_role <> '');
    v_search TEXT := BTRIM(COALESCE(p_search, ''));
    v_has_search BOOLEAN := (v_search <> '');
    v_need_app_exists BOOLEAN := (NOT p_is_admin OR p_client_id IS NOT NULL OR p_site_id IS NOT NULL OR v_has_status);
    v_sort_col TEXT := LOWER(COALESCE(p_sort_by, 'created_at'));
    v_sort_desc BOOLEAN := (LOWER(COALESCE(p_sort_order, 'desc')) = 'desc');
    v_limit INTEGER := GREATEST(1, LEAST(COALESCE(p_limit, 50), 500));
    v_offset INTEGER := GREATEST(0, COALESCE(p_offset, 0));
    v_total BIGINT := 0;
    v_rows JSONB := '[]'::jsonb;
BEGIN
    IF NOT p_is_admin
       AND COALESCE(array_length(p_assigned_client_ids, 1), 0) = 0
       AND COALESCE(array_length(p_assigned_site_ids, 1), 0) = 0 THEN
        RETURN jsonb_build_object('total_count', 0, 'candidates', '[]'::jsonb);
    END IF;

    WITH filtered AS (
        SELECT
            c.id,
            c.first_name,
            c.last_name,
            c.email,
            c.phone,
            c.dob,
            c.location,
            c.last_qualification,
            c.drive_file_id,
            c.drive_folder_path,
            c.extracted_attributes,
            c.created_at
        FROM public.candidates c
        WHERE c.tenant_id = p_tenant_id
          AND (
              NOT v_has_search
              OR c.first_name ILIKE '%' || v_search || '%'
              OR c.phone ILIKE '%' || v_search || '%'
              OR c.email ILIKE '%' || v_search || '%'
              OR c.location ILIKE '%' || v_search || '%'
          )
          AND (
              NOT v_has_role
              OR (
                  CASE
                      WHEN p_site_id IS NOT NULL THEN
                          LOWER(COALESCE(
                              NULLIF((
                                  SELECT loc->>'role_name'
                                  FROM jsonb_array_elements(
                                      CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
                                           THEN c.extracted_attributes->'locations_present'
                                           ELSE '[]'::jsonb END
                                  ) loc
                                  WHERE loc->>'site_id' = p_site_id::text
                                  LIMIT 1
                              ), ''),
                              NULLIF(split_part(trim(both '/' from COALESCE(c.drive_folder_path, '')), '/', 3), ''),
                              'General'
                          )) = v_role
                      WHEN p_client_id IS NOT NULL THEN
                          LOWER(COALESCE(
                              NULLIF((
                                  SELECT loc->>'role_name'
                                  FROM jsonb_array_elements(
                                      CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
                                           THEN c.extracted_attributes->'locations_present'
                                           ELSE '[]'::jsonb END
                                  ) loc
                                  WHERE loc->>'client_id' = p_client_id::text
                                  LIMIT 1
                              ), ''),
                              NULLIF(split_part(trim(both '/' from COALESCE(c.drive_folder_path, '')), '/', 3), ''),
                              'General'
                          )) = v_role
                      ELSE
                          COALESCE(c.drive_folder_path, '') ILIKE '%/' || v_role || '/%'
                          OR EXISTS (
                              SELECT 1
                              FROM jsonb_array_elements(
                                  CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
                                       THEN c.extracted_attributes->'locations_present'
                                       ELSE '[]'::jsonb END
                              ) loc
                              WHERE LOWER(COALESCE(loc->>'role_name', '')) = v_role
                          )
                  END
              )
          )
          AND (
              NOT v_need_app_exists
              OR EXISTS (
                  SELECT 1
                  FROM public.applications a
                  LEFT JOIN LATERAL (
                      SELECT sc.status
                      FROM public.screening_cycles sc
                      WHERE sc.tenant_id = p_tenant_id
                        AND sc.application_id = a.id
                        AND sc.deleted_at IS NULL
                      ORDER BY sc.created_at DESC
                      LIMIT 1
                  ) cy ON v_has_status
                  WHERE a.tenant_id = p_tenant_id
                    AND a.candidate_id = c.id
                    AND (p_site_id IS NULL OR a.site_id = p_site_id)
                    AND (p_client_id IS NULL OR a.client_id = p_client_id)
                    AND (
                        p_is_admin
                        OR (p_assigned_client_ids IS NOT NULL AND a.client_id = ANY(p_assigned_client_ids))
                        OR (p_assigned_site_ids IS NOT NULL AND a.site_id = ANY(p_assigned_site_ids))
                    )
                    AND (
                        NOT v_has_status
                        OR LOWER(COALESCE(a.stage, '')) = v_status
                        OR LOWER(COALESCE(a.status, '')) = v_status
                        OR LOWER(
                            CASE COALESCE(a.stage, 'applied')
                                WHEN 'applied' THEN 'New'
                                WHEN 'screened' THEN 'Ready for AI Call'
                                WHEN 'interview_scheduled' THEN 'AI Call Initiated'
                                WHEN 'interviewed' THEN 'AI Call Completed'
                                WHEN 'offered' THEN 'Offer Sent'
                                WHEN 'onboarding' THEN 'Accepted'
                                WHEN 'joined' THEN 'Accepted'
                                WHEN 'rejected' THEN 'Rejected'
                                ELSE COALESCE(a.stage, 'applied')
                            END
                        ) = v_status
                        OR (
                            COALESCE(a.stage, 'applied') IN ('applied', 'screened', 'interview_scheduled', 'interviewed')
                            AND LOWER(
                                CASE
                                    WHEN cy.status IN ('QUEUED', 'IN_PROGRESS', 'RECONCILIATION_PENDING') THEN 'AI Call Initiated'
                                    WHEN cy.status = 'COMPLETED' THEN 'AI Call Completed'
                                    WHEN cy.status = 'FAILED' THEN 'AI Calling Failed'
                                    ELSE ''
                                END
                            ) = v_status
                        )
                    )
              )
          )
    ),
    counted AS (
        SELECT COUNT(*)::bigint AS total_count FROM filtered
    ),
    paged AS (
        SELECT f.*
        FROM filtered f
        ORDER BY
            CASE WHEN v_sort_col IN ('name', 'first_name') AND NOT v_sort_desc THEN f.first_name END ASC NULLS LAST,
            CASE WHEN v_sort_col IN ('name', 'first_name') AND v_sort_desc THEN f.first_name END DESC NULLS LAST,
            CASE WHEN v_sort_col = 'phone' AND NOT v_sort_desc THEN f.phone END ASC NULLS LAST,
            CASE WHEN v_sort_col = 'phone' AND v_sort_desc THEN f.phone END DESC NULLS LAST,
            CASE WHEN v_sort_col = 'location' AND NOT v_sort_desc THEN f.location END ASC NULLS LAST,
            CASE WHEN v_sort_col = 'location' AND v_sort_desc THEN f.location END DESC NULLS LAST,
            CASE WHEN v_sort_col = 'email' AND NOT v_sort_desc THEN f.email END ASC NULLS LAST,
            CASE WHEN v_sort_col = 'email' AND v_sort_desc THEN f.email END DESC NULLS LAST,
            CASE WHEN v_sort_col NOT IN ('name', 'first_name', 'phone', 'location', 'email') AND NOT v_sort_desc THEN f.created_at END ASC NULLS LAST,
            CASE WHEN v_sort_col NOT IN ('name', 'first_name', 'phone', 'location', 'email') AND v_sort_desc THEN f.created_at END DESC NULLS LAST,
            f.created_at DESC
        LIMIT v_limit OFFSET v_offset
    )
    SELECT
        (SELECT total_count FROM counted),
        COALESCE((SELECT jsonb_agg(to_jsonb(p)) FROM paged p), '[]'::jsonb)
    INTO v_total, v_rows;

    RETURN jsonb_build_object(
        'total_count', COALESCE(v_total, 0),
        'candidates', COALESCE(v_rows, '[]'::jsonb)
    );
END;
$$;

REVOKE ALL ON FUNCTION public.search_candidates_page(UUID, BOOLEAN, UUID[], UUID[], UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, INTEGER, INTEGER) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.search_candidates_page(UUID, BOOLEAN, UUID[], UUID[], UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, INTEGER, INTEGER) TO service_role;

COMMIT;
