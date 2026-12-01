-- ==============================================================================
-- Migration 07: Offer Email Delivery Logs, Indexes & RLS Hardening
-- Extends Phase 3 Offer Letter Management (tables 25-28 in Migration 04)
-- ==============================================================================

BEGIN;

-- ------------------------------------------------------------------------------
-- 0. Client-wise PDF format configuration stored directly in offer_templates
-- ------------------------------------------------------------------------------
ALTER TABLE public.offer_templates
    ADD COLUMN IF NOT EXISTS pdf_layout JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS logo_storage_path TEXT;

-- ------------------------------------------------------------------------------
-- 1. offer_email_logs: audit trail of offer letter email dispatches via Resend
-- ------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.offer_email_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    offer_id UUID NOT NULL REFERENCES public.offers(id) ON DELETE CASCADE,
    recipient_email VARCHAR(255) NOT NULL,
    subject TEXT NOT NULL,
    provider VARCHAR(32) NOT NULL DEFAULT 'resend',
    provider_message_id VARCHAR(255),
    delivery_status VARCHAR(24) NOT NULL CHECK (delivery_status IN ('sent', 'dev_logged', 'failed')),
    error_message TEXT,
    sent_by UUID REFERENCES public.profiles(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------------------------
-- 2. Query & audit lookup indexes
-- ------------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_offer_templates_tenant_client
    ON public.offer_templates(tenant_id, client_id, is_active);

CREATE INDEX IF NOT EXISTS idx_offers_tenant_application
    ON public.offers(tenant_id, application_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_offer_documents_offer
    ON public.offer_documents(tenant_id, offer_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_offer_status_history_offer
    ON public.offer_status_history(tenant_id, offer_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_offer_email_logs_offer
    ON public.offer_email_logs(tenant_id, offer_id, created_at DESC);

-- ------------------------------------------------------------------------------
-- 3. Row Level Security policies for Offer audit & document tables
-- ------------------------------------------------------------------------------
ALTER TABLE public.offer_email_logs ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS offer_documents_policy ON public.offer_documents;
CREATE POLICY offer_documents_policy ON public.offer_documents
FOR ALL USING (
    public.is_developer() OR tenant_id = public.get_current_tenant_id()
);

DROP POLICY IF EXISTS offer_status_history_policy ON public.offer_status_history;
CREATE POLICY offer_status_history_policy ON public.offer_status_history
FOR ALL USING (
    public.is_developer() OR tenant_id = public.get_current_tenant_id()
);

DROP POLICY IF EXISTS offer_email_logs_policy ON public.offer_email_logs;
CREATE POLICY offer_email_logs_policy ON public.offer_email_logs
FOR ALL USING (
    public.is_developer() OR tenant_id = public.get_current_tenant_id()
);

-- Ensure 'offers' module exists in catalog
INSERT INTO public.modules (id, name, description, sort_order)
VALUES ('offers', 'Offer Management', 'Offer letter templates, PDF generation, dispatch, and tracking', 9)
ON CONFLICT (id) DO NOTHING;

COMMIT;
