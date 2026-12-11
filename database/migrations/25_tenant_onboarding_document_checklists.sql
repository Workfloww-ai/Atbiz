-- ==============================================================================
-- Migration 25: Tenant-Level Onboarding Document Checklists (1 Row Per Tenant)
-- Stores each tenant's configurable onboarding document checklist in JSONB,
-- and adds minor metadata columns to onboarding_submissions for clean UI tracking.
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.tenant_onboarding_document_checklists (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    documents JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_tenant_onboarding_document_checklists_tenant UNIQUE (tenant_id)
);

CREATE INDEX IF NOT EXISTS idx_tenant_onboarding_doc_checklists_tenant
    ON public.tenant_onboarding_document_checklists(tenant_id);

ALTER TABLE public.tenant_onboarding_document_checklists ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tenant_onboarding_doc_checklists_select_policy
    ON public.tenant_onboarding_document_checklists;
CREATE POLICY tenant_onboarding_doc_checklists_select_policy
    ON public.tenant_onboarding_document_checklists
    FOR SELECT
    USING (
        tenant_id IN (
            SELECT p.tenant_id FROM public.profiles p WHERE p.id = auth.uid()
        )
    );

REVOKE INSERT, UPDATE, DELETE ON public.tenant_onboarding_document_checklists FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.tenant_onboarding_document_checklists TO authenticated;
GRANT ALL ON public.tenant_onboarding_document_checklists TO service_role;

-- Ensure one onboarding_case per (tenant_id, application_id)
CREATE UNIQUE INDEX IF NOT EXISTS uq_onboarding_cases_tenant_application
    ON public.onboarding_cases(tenant_id, application_id);

-- Helpful metadata columns on onboarding_submissions for document file names & review notes
ALTER TABLE public.onboarding_submissions
    ADD COLUMN IF NOT EXISTS file_name TEXT,
    ADD COLUMN IF NOT EXISTS notes TEXT,
    ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

COMMIT;
