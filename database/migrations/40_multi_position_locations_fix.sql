-- Migration 40: Fix multi-position / multi-folder visibility in tree counts and locations_present
--   1. Updates get_candidate_tree_counts to prefer applications.role_name so multi-role
--      candidates at the same site or across sites are counted under every role they applied to.
--   2. Backfills extracted_attributes.locations_present from candidate_files for existing
--      multi-file candidates so UI badges and folder context match applications.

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
                    NULLIF(btrim(a.role_name), ''),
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

-- Backfill locations_present on candidates that have multiple candidate_files rows
UPDATE public.candidates c
SET extracted_attributes = jsonb_set(
    COALESCE(c.extracted_attributes, '{}'::jsonb),
    '{locations_present}',
    sub.locs
)
FROM (
    SELECT
        cf.candidate_id,
        jsonb_agg(
            jsonb_build_object(
                'client_id', cf.client_id,
                'site_id', cf.site_id,
                'role_name', cf.role_name,
                'path', cf.folder_path,
                'file_id', cf.drive_file_id
            )
            ORDER BY cf.created_at ASC
        ) AS locs
    FROM public.candidate_files cf
    GROUP BY cf.candidate_id
    HAVING COUNT(*) > 1
) sub
WHERE c.id = sub.candidate_id
  AND (
      c.extracted_attributes->'locations_present' IS NULL
      OR jsonb_array_length(
          CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
               THEN c.extracted_attributes->'locations_present'
               ELSE '[]'::jsonb END
      ) < jsonb_array_length(sub.locs)
  );

-- 3. Update search_candidates_page to filter roles via applications.role_name and candidate_files.role_name
--    (in addition to locations_present and drive_folder_path) so multi-position candidates appear in every folder.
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
              OR EXISTS (
                  SELECT 1
                  FROM public.applications ar
                  WHERE ar.tenant_id = p_tenant_id
                    AND ar.candidate_id = c.id
                    AND (p_site_id IS NULL OR ar.site_id = p_site_id)
                    AND (p_client_id IS NULL OR ar.client_id = p_client_id)
                    AND LOWER(BTRIM(COALESCE(ar.role_name, ''))) = v_role
              )
              OR EXISTS (
                  SELECT 1
                  FROM public.candidate_files cf
                  WHERE cf.tenant_id = p_tenant_id
                    AND cf.candidate_id = c.id
                    AND (p_site_id IS NULL OR cf.site_id = p_site_id)
                    AND (p_client_id IS NULL OR cf.client_id = p_client_id)
                    AND LOWER(BTRIM(COALESCE(cf.role_name, ''))) = v_role
              )
              OR EXISTS (
                  SELECT 1
                  FROM jsonb_array_elements(
                      CASE WHEN jsonb_typeof(c.extracted_attributes->'locations_present') = 'array'
                           THEN c.extracted_attributes->'locations_present'
                           ELSE '[]'::jsonb END
                  ) loc
                  WHERE (p_site_id IS NULL OR loc->>'site_id' = p_site_id::text)
                    AND (p_client_id IS NULL OR loc->>'client_id' = p_client_id::text)
                    AND LOWER(BTRIM(COALESCE(loc->>'role_name', ''))) = v_role
              )
              OR (
                  NOT EXISTS (
                      SELECT 1
                      FROM public.applications ax
                      WHERE ax.tenant_id = p_tenant_id
                        AND ax.candidate_id = c.id
                        AND (p_site_id IS NULL OR ax.site_id = p_site_id)
                        AND (p_client_id IS NULL OR ax.client_id = p_client_id)
                        AND NULLIF(BTRIM(COALESCE(ax.role_name, '')), '') IS NOT NULL
                  )
                  AND LOWER(COALESCE(NULLIF(split_part(trim(both '/' from COALESCE(c.drive_folder_path, '')), '/', 3), ''), 'General')) = v_role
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
                        AND sc.status <> 'CANCELLED'
                      ORDER BY sc.cycle_number DESC, sc.created_at DESC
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
