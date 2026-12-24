-- Rollback Migration 42: Per-tenant LLM usage and cost tracking

DROP POLICY IF EXISTS llm_usage_logs_tenant_isolation ON public.llm_usage_logs;
DROP TABLE IF EXISTS public.llm_usage_logs;
