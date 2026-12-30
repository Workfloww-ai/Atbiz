import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

class Settings:
    # Supabase Configuration
    _raw_url = os.getenv("SUPABASE_URL", "")
    if _raw_url.startswith("http"):
        SUPABASE_URL = _raw_url
    else:
        SUPABASE_URL = "https://lhmcqiwjdgtszxyjvtuj.supabase.co"
    
    SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY", "")
    SUPABASE_JWT_SECRET = os.getenv("SUPABASE_JWT_SECRET", "")
    TENANT_SETTINGS_ENCRYPTION_KEY = os.getenv("TENANT_SETTINGS_ENCRYPTION_KEY", "")
    AUTH_CACHE_TTL_SECONDS = int(os.getenv("AUTH_CACHE_TTL_SECONDS", "45"))

    # Default Organization Tenant (from Phase 1 seed data)
    DEFAULT_TENANT_ID = os.getenv("DEFAULT_TENANT_ID", "a0000000-0000-0000-0000-000000000001")

    # Google Drive & Google Workspace Configuration (Absolute Paths)
    GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", os.path.join(BASE_DIR, "service_account.json"))
    GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    GOOGLE_DRIVE_ROOT_FOLDER_ID = os.getenv("GOOGLE_DRIVE_ROOT_FOLDER_ID", "")
    TOKEN_FILE = os.path.join(BASE_DIR, "token.json")
    OFFER_GMAIL_TOKEN_FILE = os.getenv("OFFER_GMAIL_TOKEN_FILE", os.path.join(BASE_DIR, "token_offer_gmail.json"))
    GMAIL_DELEGATION_TENANT_MAP = os.getenv("GMAIL_DELEGATION_TENANT_MAP", "")
    OAUTH_CLIENT_FILE = os.path.join(BASE_DIR, "credentials.json")
    MAX_RESUME_SIZE_MB = int(os.getenv("MAX_RESUME_SIZE_MB", "15"))

    # WhatsApp Configuration (Meta Cloud API & Dovesoft)
    WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET", "") or os.getenv("META_APP_SECRET", "")
    WHATSAPP_API_TOKEN = os.getenv("WHATSAPP_API_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    DOVESOFT_API_KEY = os.getenv("DOVESOFT_API_KEY", "")
    DOVESOFT_WABA_NUMBER = os.getenv("DOVESOFT_WABA_NUMBER", os.getenv("WABA_NUMBER", ""))
    DOVESOFT_WEBHOOK_SECRET = os.getenv("DOVESOFT_WEBHOOK_SECRET", "")
    WHATSAPP_TENANT_MAP = os.getenv("WHATSAPP_TENANT_MAP", "")
    DOVESOFT_DOWNLOAD_URL = os.getenv("DOVESOFT_DOWNLOAD_URL", "https://api.dovesoft.io/REST/directApi/downloadAttachmentFile")
    DOVESOFT_SEND_URL = os.getenv("DOVESOFT_SEND_URL") or os.getenv("DOVESOFT_WHATSAPP_URL") or "https://api.dovesoft.io/REST/directApi/message"
    WHATSAPP_RATE_LIMIT_PER_HOUR = int(os.getenv("WHATSAPP_RATE_LIMIT_PER_HOUR", "50"))
    WHATSAPP_MAX_MEDIA_BYTES = int(os.getenv("WHATSAPP_MAX_MEDIA_BYTES", str(10 * 1024 * 1024)))
    WHATSAPP_ALLOWED_MEDIA_HOSTS = os.getenv(
        "WHATSAPP_ALLOWED_MEDIA_HOSTS",
        "lookaside.fbsbx.com,graph.facebook.com,scontent.whatsapp.net,api.dovesoft.io,dovesoft.io",
    )
    WHATSAPP_SESSION_REMIND_HOURS = int(os.getenv("WHATSAPP_SESSION_REMIND_HOURS", "24"))
    WHATSAPP_SESSION_EXPIRE_DAYS = int(os.getenv("WHATSAPP_SESSION_EXPIRE_DAYS", "7"))

    # Email / Resend Configuration (used for user welcome emails & Resend fallback)
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
    RESEND_FROM_EMAIL = os.getenv("RESEND_FROM_EMAIL", "Sparq <noreply@notifications.atbiz.in>")
    RESEND_TENANT_SENDER_MAP = os.getenv("RESEND_TENANT_SENDER_MAP", "")
    OFFER_FROM_EMAIL = os.getenv("OFFER_FROM_EMAIL", "").strip()
    OFFER_REPLY_TO_EMAIL = os.getenv("OFFER_REPLY_TO_EMAIL", "").strip()
    OFFER_SMTP_PASSWORD = os.getenv("OFFER_SMTP_PASSWORD", "")
    FRONTEND_URL = os.getenv("FRONTEND_URL", "https://sparq.workfloww.ai")

    # Sarvam AI Configuration
    SARVAM_API_KEY = os.getenv("SARVAM_API_KEY", "")
    SARVAM_ACCESS_TOKEN = os.getenv("SARVAM_ACCESS_TOKEN", "")
    SARVAM_ORG_ID = os.getenv("SARVAM_ORG_ID", "01a12f81-9826-7a7e-b651-b385b5409531")
    SARVAM_WORKSPACE_ID = os.getenv("SARVAM_WORKSPACE_ID", "01a12f81-982c-7e96-a0c4-2ab8a36aff22")
    SARVAM_CAMPAIGN_ID = os.getenv("SARVAM_CAMPAIGN_ID", "test-atbiz-7fa8c7a0-49b9")
    SARVAM_WEBHOOK_AUTH_MODE = os.getenv("SARVAM_WEBHOOK_AUTH_MODE", "inline_token").strip().lower()
    SARVAM_SIGNING_SECRET = os.getenv("SARVAM_SIGNING_SECRET", "")
    SARVAM_WEBHOOK_TOKEN = os.getenv("SARVAM_WEBHOOK_TOKEN") or os.getenv("SARVAM_INLINE_WEBHOOK_TOKEN", "")
    SARVAM_WEBHOOK_SECRET = os.getenv("SARVAM_WEBHOOK_SECRET", "")
    SARVAM_BASE_URL = os.getenv("SARVAM_BASE_URL", "https://apps.sarvam.ai")
    SARVAM_APP_ID = os.getenv("SARVAM_APP_ID", "atbiz-lobby-e8435ee8-3725")
    MAX_SCREENING_ATTEMPTS = int(os.getenv("MAX_SCREENING_ATTEMPTS", "3"))

    # Analytics Sync & Screening Report Configuration
    ANALYTICS_SYNC_ENABLED = os.getenv("ANALYTICS_SYNC_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    ANALYTICS_SYNC_INTERVAL_MINUTES = int(os.getenv("ANALYTICS_SYNC_INTERVAL_MINUTES", "10"))
    IN_PROCESS_DRIVE_SCHEDULER_ENABLED = os.getenv("IN_PROCESS_DRIVE_SCHEDULER_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    SCHEDULER_SECRET = os.getenv("SCHEDULER_SECRET", "").strip()
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    # Model-Agnostic LLM Configuration (supports: gemini, openai, anthropic, openai_compatible)
    LLM_PROVIDER = os.getenv("LLM_PROVIDER", "").strip().lower()
    LLM_MODEL = os.getenv("LLM_MODEL", "").strip()
    LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
    LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip()
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
    LLM_INPUT_COST_PER_1M = os.getenv("LLM_INPUT_COST_PER_1M", "").strip()
    LLM_OUTPUT_COST_PER_1M = os.getenv("LLM_OUTPUT_COST_PER_1M", "").strip()
    RESUME_LLM_FALLBACK_ENABLED = os.getenv("RESUME_LLM_FALLBACK_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")

    # Devosoft Attendance Integration (global credentials across tenants, backend-only)
    DEVOSOFT_API_BASE_URL = os.getenv("DEVOSOFT_API_BASE_URL", "").strip()
    DEVOSOFT_API_KEY = os.getenv("DEVOSOFT_API_KEY", "").strip()
    DEVOSOFT_USERNAME = os.getenv("DEVOSOFT_USERNAME", "").strip()
    DEVOSOFT_PASSWORD = os.getenv("DEVOSOFT_PASSWORD", "").strip()
    DEVOSOFT_WEBHOOK_SECRET = os.getenv("DEVOSOFT_WEBHOOK_SECRET", "").strip()
    DEVOSOFT_POLL_ENABLED = os.getenv("DEVOSOFT_POLL_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")
    DEVOSOFT_POLL_INTERVAL_MINUTES = int(os.getenv("DEVOSOFT_POLL_INTERVAL_MINUTES", "15"))

    # Configurable Resume Image/OCR Quality Thresholds
    RESUME_MIN_IMAGE_WIDTH = int(os.getenv("RESUME_MIN_IMAGE_WIDTH", "250"))
    RESUME_MIN_IMAGE_HEIGHT = int(os.getenv("RESUME_MIN_IMAGE_HEIGHT", "250"))
    RESUME_MIN_IMAGE_PIXELS = int(os.getenv("RESUME_MIN_IMAGE_PIXELS", "80000"))
    RESUME_MIN_MEAN_BRIGHTNESS = float(os.getenv("RESUME_MIN_MEAN_BRIGHTNESS", "45.0"))
    RESUME_MIN_P95_BRIGHTNESS = float(os.getenv("RESUME_MIN_P95_BRIGHTNESS", "90.0"))
    RESUME_MIN_BLUR_LAPLACIAN_VAR = float(os.getenv("RESUME_MIN_BLUR_LAPLACIAN_VAR", "35.0"))
    RESUME_MAX_EDGE_CUT_RATIO = float(os.getenv("RESUME_MAX_EDGE_CUT_RATIO", "0.28"))
    RESUME_MIN_READABLE_ALPHA_WORDS = int(os.getenv("RESUME_MIN_READABLE_ALPHA_WORDS", "8"))
    RESUME_MIN_READABLE_ALNUM_RATIO = float(os.getenv("RESUME_MIN_READABLE_ALNUM_RATIO", "0.50"))

    @classmethod
    def get_resume_quality_thresholds(cls) -> dict:
        return {
            "min_image_width": cls.RESUME_MIN_IMAGE_WIDTH,
            "min_image_height": cls.RESUME_MIN_IMAGE_HEIGHT,
            "min_image_pixels": cls.RESUME_MIN_IMAGE_PIXELS,
            "min_mean_brightness": cls.RESUME_MIN_MEAN_BRIGHTNESS,
            "min_p95_brightness": cls.RESUME_MIN_P95_BRIGHTNESS,
            "min_blur_laplacian_var": cls.RESUME_MIN_BLUR_LAPLACIAN_VAR,
            "max_edge_cut_ratio": cls.RESUME_MAX_EDGE_CUT_RATIO,
            "min_readable_alpha_words": cls.RESUME_MIN_READABLE_ALPHA_WORDS,
            "min_readable_alnum_ratio": cls.RESUME_MIN_READABLE_ALNUM_RATIO,
        }

settings = Settings()
