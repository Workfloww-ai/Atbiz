-- ==============================================================================
-- Migration 08: Offer Letterhead PDF & Candidate Address Support
-- Extends offer_templates and offers (from Migrations 04 & 07)
-- ==============================================================================

BEGIN;

ALTER TABLE public.offer_templates
    ADD COLUMN IF NOT EXISTS letterhead_storage_path TEXT;

ALTER TABLE public.offers
    ADD COLUMN IF NOT EXISTS candidate_address TEXT;

COMMIT;
