-- ==============================================================================
-- Migration 11: Google Drive Watch State & Live Dashboard Change Events
-- ==============================================================================
BEGIN;

CREATE TABLE IF NOT EXISTS public.gdrive_watch_state (
    tenant_id UUID PRIMARY KEY REFERENCES public.tenants(id) ON DELETE CASCADE,
    page_token TEXT,
    channel_id TEXT,
    resource_id TEXT,
    channel_token TEXT,
    webhook_url TEXT,
    expiration_at TIMESTAMPTZ,
    last_webhook_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.drive_change_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    event_type VARCHAR(20) NOT NULL CHECK (event_type IN ('added', 'edited', 'deleted')),
    candidate_id UUID REFERENCES public.candidates(id) ON DELETE SET NULL,
    drive_file_id TEXT NOT NULL,
    file_name TEXT,
    folder_path TEXT,
    previous_path TEXT,
    client_name TEXT,
    site_name TEXT,
    role_name TEXT,
    acknowledged BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_drive_change_events_tenant_created
    ON public.drive_change_events (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_drive_change_events_unacked
    ON public.drive_change_events (tenant_id, acknowledged, created_at DESC);

-- Enable Supabase Realtime for live dashboard flagging (idempotent)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
        IF NOT EXISTS (
            SELECT 1 FROM pg_publication_tables
            WHERE pubname = 'supabase_realtime'
              AND schemaname = 'public'
              AND tablename = 'drive_change_events'
        ) THEN
            ALTER PUBLICATION supabase_realtime ADD TABLE public.drive_change_events;
        END IF;
    END IF;
END $$;

COMMIT;
