-- Migration 47: WhatsApp Resume Workflow (Durable Jobs, Sessions, Queue, Tracked Copies)
-- Enables RLS with service_role-only access for server-side webhook & worker processing.

CREATE TABLE IF NOT EXISTS public.whatsapp_inbound_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    message_id VARCHAR(255) NOT NULL,
    sender_wa_id VARCHAR(32) NOT NULL,
    event_type VARCHAR(32) NOT NULL CHECK (event_type IN ('document', 'text', 'other')),
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(24) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'completed', 'failed', 'dead_letter')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    locked_at TIMESTAMPTZ,
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_wa_inbound_jobs_tenant_msg UNIQUE (tenant_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_wa_inbound_jobs_recovery
    ON public.whatsapp_inbound_jobs(status, next_retry_at)
    WHERE status IN ('pending', 'failed', 'processing');

CREATE INDEX IF NOT EXISTS idx_wa_inbound_jobs_rate_limit
    ON public.whatsapp_inbound_jobs(tenant_id, sender_wa_id, event_type, created_at DESC);


CREATE TABLE IF NOT EXISTS public.whatsapp_resume_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    sender_wa_id VARCHAR(32) NOT NULL,
    profile_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    step VARCHAR(32) NOT NULL
        CHECK (step IN ('awaiting_state', 'awaiting_position', 'copying', 'completed', 'expired', 'failed')),
    staged_drive_file_id VARCHAR(255) NOT NULL,
    staged_folder_id VARCHAR(255),
    file_name VARCHAR(255) NOT NULL,
    mime_type VARCHAR(128) NOT NULL,
    file_sha256 VARCHAR(64),
    menu_options JSONB NOT NULL DEFAULT '[]'::jsonb,
    selected_state VARCHAR(150),
    selected_position VARCHAR(150),
    reminded_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL DEFAULT (now() + INTERVAL '7 days'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_wa_resume_active_session
    ON public.whatsapp_resume_sessions(tenant_id, sender_wa_id)
    WHERE step IN ('awaiting_state', 'awaiting_position', 'copying');

CREATE INDEX IF NOT EXISTS idx_wa_resume_sessions_retention
    ON public.whatsapp_resume_sessions(step, created_at, expires_at)
    WHERE step IN ('awaiting_state', 'awaiting_position');


CREATE TABLE IF NOT EXISTS public.whatsapp_resume_queue (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    sender_wa_id VARCHAR(32) NOT NULL,
    profile_id UUID REFERENCES public.profiles(id) ON DELETE SET NULL,
    source_message_id VARCHAR(255) NOT NULL,
    staged_drive_file_id VARCHAR(255) NOT NULL,
    staged_folder_id VARCHAR(255),
    file_name VARCHAR(255) NOT NULL,
    mime_type VARCHAR(128) NOT NULL,
    file_sha256 VARCHAR(64),
    status VARCHAR(24) NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued', 'promoted', 'expired', 'cancelled')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_wa_resume_queue_tenant_msg UNIQUE (tenant_id, source_message_id)
);

CREATE INDEX IF NOT EXISTS idx_wa_resume_queue_fifo
    ON public.whatsapp_resume_queue(tenant_id, sender_wa_id, status, created_at ASC)
    WHERE status = 'queued';


CREATE TABLE IF NOT EXISTS public.whatsapp_resume_copies (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID NOT NULL REFERENCES public.whatsapp_resume_sessions(id) ON DELETE CASCADE,
    tenant_id UUID NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
    client_id UUID NOT NULL,
    client_name VARCHAR(255) NOT NULL,
    site_id UUID NOT NULL,
    state_name VARCHAR(150) NOT NULL,
    position_name VARCHAR(150) NOT NULL,
    target_folder_id VARCHAR(255) NOT NULL,
    target_file_name VARCHAR(255) NOT NULL,
    target_drive_file_id VARCHAR(255),
    status VARCHAR(24) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'copied', 'failed')),
    last_error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_wa_resume_copies_session_folder UNIQUE (session_id, target_folder_id)
);

CREATE INDEX IF NOT EXISTS idx_wa_resume_copies_pending
    ON public.whatsapp_resume_copies(session_id, status);

-- Strict Row-Level Security: server-side service_role only
ALTER TABLE public.whatsapp_inbound_jobs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.whatsapp_inbound_jobs FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.whatsapp_inbound_jobs TO service_role;

ALTER TABLE public.whatsapp_resume_sessions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.whatsapp_resume_sessions FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.whatsapp_resume_sessions TO service_role;

ALTER TABLE public.whatsapp_resume_queue ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.whatsapp_resume_queue FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.whatsapp_resume_queue TO service_role;

ALTER TABLE public.whatsapp_resume_copies ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.whatsapp_resume_copies FROM PUBLIC, anon, authenticated;
GRANT ALL ON public.whatsapp_resume_copies TO service_role;
