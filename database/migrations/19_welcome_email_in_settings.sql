-- ==============================================================================
-- Migration 19: Add Per-Tenant Welcome Email Sender Columns to offer_email_settings
-- Allows each tenant to configure a dedicated Resend sender email/name for user
-- welcome emails while sharing the platform RESEND_API_KEY.
-- ==============================================================================

BEGIN;

ALTER TABLE public.offer_email_settings
    ADD COLUMN IF NOT EXISTS welcome_from_email VARCHAR(255),
    ADD COLUMN IF NOT EXISTS welcome_from_name VARCHAR(255);

COMMIT;
