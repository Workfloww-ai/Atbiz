-- Rollback for Migration 47: WhatsApp Resume Workflow

DROP TABLE IF EXISTS public.whatsapp_resume_copies;
DROP TABLE IF EXISTS public.whatsapp_resume_queue;
DROP TABLE IF EXISTS public.whatsapp_resume_sessions;
DROP TABLE IF EXISTS public.whatsapp_inbound_jobs;
