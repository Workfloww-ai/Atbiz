-- Rollback Migration 46: Drop whatsapp_notification_logs
DROP INDEX IF EXISTS idx_whatsapp_notification_logs_tenant_created;
DROP INDEX IF EXISTS uq_whatsapp_notification_once;
DROP TABLE IF EXISTS whatsapp_notification_logs;
