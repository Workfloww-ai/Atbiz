-- Migration 42: Per-tenant LLM usage and cost tracking

CREATE TABLE IF NOT EXISTS public.llm_usage_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    candidate_id UUID NULL REFERENCES public.candidates(id) ON DELETE SET NULL,
    operation VARCHAR(64) NOT NULL DEFAULT 'resume_fallback',
    provider VARCHAR(32) NOT NULL,
    model VARCHAR(128) NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd NUMERIC(12, 8) NOT NULL DEFAULT 0,
    file_name TEXT NULL,
    fields_filled JSONB NOT NULL DEFAULT '[]'::jsonb,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(24) NOT NULL DEFAULT 'success',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_logs_tenant_created
    ON public.llm_usage_logs(tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_llm_usage_logs_candidate
    ON public.llm_usage_logs(candidate_id)
    WHERE candidate_id IS NOT NULL;

ALTER TABLE public.llm_usage_logs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS llm_usage_logs_tenant_isolation ON public.llm_usage_logs;
CREATE POLICY llm_usage_logs_tenant_isolation ON public.llm_usage_logs
    FOR ALL
    USING (
        tenant_id = COALESCE(
            NULLIF(current_setting('app.current_tenant_id', true), '')::uuid,
            tenant_id
        )
    );
