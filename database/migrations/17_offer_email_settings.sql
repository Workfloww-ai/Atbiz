-- ==============================================================================
-- Migration 17: Database-Configured Offer Letter Email Settings (Gmail / SMTP / Resend)
-- Allows each tenant to configure a dedicated sender email (e.g. hr.ops@atbiz.in
-- on Google Workspace via Gmail API) without affecting Resend welcome/user emails.
-- ==============================================================================

BEGIN;

CREATE TABLE IF NOT EXISTS public.offer_email_settings (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    provider VARCHAR(32) NOT NULL DEFAULT 'gmail'
        CHECK (provider IN ('gmail', 'smtp', 'resend')),
    from_email VARCHAR(255) NOT NULL,
    from_name VARCHAR(255) NOT NULL DEFAULT 'AT BiZ HR',
    reply_to_email VARCHAR(255),
    google_auth_mode VARCHAR(32) NOT NULL DEFAULT 'service_account'
        CHECK (google_auth_mode IN ('service_account', 'oauth')),
    google_oauth_refresh_token TEXT,
    smtp_host VARCHAR(255),
    smtp_port INTEGER NOT NULL DEFAULT 587
        CHECK (smtp_port > 0 AND smtp_port <= 65535),
    smtp_username VARCHAR(255),
    smtp_password TEXT,
    smtp_use_tls BOOLEAN NOT NULL DEFAULT true,
    smtp_use_ssl BOOLEAN NOT NULL DEFAULT false,
    is_active BOOLEAN NOT NULL DEFAULT true,
    updated_by UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_offer_email_settings_tenant UNIQUE (tenant_id)
);

-- Track which sender email was used for each dispatched offer email
ALTER TABLE public.offer_email_logs
    ADD COLUMN IF NOT EXISTS from_email VARCHAR(255);

CREATE INDEX IF NOT EXISTS idx_offer_email_settings_tenant_active
    ON public.offer_email_settings(tenant_id, is_active);

-- Restrict offer_email_settings to developers and tenant admins only (contains SMTP config)
ALTER TABLE public.offer_email_settings ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS offer_email_settings_select_policy ON public.offer_email_settings;
CREATE POLICY offer_email_settings_select_policy ON public.offer_email_settings
FOR SELECT USING (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
);

DROP POLICY IF EXISTS offer_email_settings_write_policy ON public.offer_email_settings;
CREATE POLICY offer_email_settings_write_policy ON public.offer_email_settings
FOR ALL USING (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
)
WITH CHECK (
    public.is_developer()
    OR (tenant_id = public.get_current_tenant_id() AND public.is_tenant_admin())
);

COMMIT;
