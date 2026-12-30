-- Migration 46: Per-tenant WhatsApp outbound notification logs & idempotency
-- Ensures a candidate is not messaged twice for the same application/event during Drive syncs.

CREATE TABLE IF NOT EXISTS whatsapp_notification_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    candidate_id UUID REFERENCES candidates(id) ON DELETE CASCADE,
    application_id UUID REFERENCES applications(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL DEFAULT 'resume_synced_screening',
    recipient_phone TEXT NOT NULL,
    waba_number TEXT,
    template_name TEXT,
    role_name TEXT,
    status TEXT NOT NULL DEFAULT 'pending', -- pending | sent | failed | skipped
    provider_message_id TEXT,
    provider_response JSONB,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    sent_at TIMESTAMPTZ
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_whatsapp_notification_once
    ON whatsapp_notification_logs (
        tenant_id,
        candidate_id,
        COALESCE(application_id, '00000000-0000-0000-0000-000000000000'::uuid),
        event_type
    );

CREATE INDEX IF NOT EXISTS idx_whatsapp_notification_logs_tenant_created
    ON whatsapp_notification_logs (tenant_id, created_at DESC);
