-- ==============================================================================
-- Migration 20: Multi-Tenant WhatsApp Processed Messages Deduplication
-- Replaces in-memory _PROCESSED_MESSAGES dict with durable, multi-worker safe
-- Postgres deduplication across Cloud Run / uvicorn instances.
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.whatsapp_processed_messages (
    message_id TEXT PRIMARY KEY,
    tenant_id UUID REFERENCES public.tenants(id) ON DELETE CASCADE,
    processed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + interval '24 hours')
);

CREATE INDEX IF NOT EXISTS idx_whatsapp_processed_messages_expires_at
    ON public.whatsapp_processed_messages(expires_at);

ALTER TABLE public.whatsapp_processed_messages ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.whatsapp_processed_messages FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.whatsapp_processed_messages TO service_role;

COMMIT;
