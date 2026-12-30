import hashlib
import hmac
import json
from fastapi import APIRouter, Request, Response, BackgroundTasks, HTTPException, Query, Depends, status
from typing import Optional, Dict, Any
from app.config import settings
from app.dependencies.auth import AuthUser, require_admin
from app.database import get_supabase
from app.services.whatsapp_punch_service import handle_whatsapp_punch_if_applicable
from app.services.whatsapp_service import WhatsAppService

# Router that responds to /api/webhooks/whatsapp AND /api/whatsapp
router = APIRouter(tags=["WhatsApp"])


def _verify_meta_signature(raw_body: bytes, signature_header: str) -> bool:
    """Verify Meta Cloud API X-Hub-Signature-256 HMAC-SHA256 signature."""
    app_secret = (settings.WHATSAPP_APP_SECRET or "").strip()
    if not app_secret or not signature_header:
        return False
    expected = "sha256=" + hmac.new(
        app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature_header.strip(), expected)


def _verify_dovesoft_token(provided_token: Optional[str]) -> bool:
    """Verify Dovesoft webhook secret token using constant-time comparison."""
    expected_token = (settings.DOVESOFT_WEBHOOK_SECRET or "").strip()
    if not expected_token or not provided_token:
        return False
    return hmac.compare_digest(provided_token.strip(), expected_token)


@router.get("/api/webhooks/whatsapp")
@router.get("/api/whatsapp")
def verify_whatsapp_webhook(
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
):
    """
    Verification endpoint called by Meta / Dovesoft when setting up or checking callback URL.
    """
    expected_token = (settings.WHATSAPP_VERIFY_TOKEN or "").strip()

    if (
        hub_mode == "subscribe"
        and expected_token
        and hub_verify_token
        and hmac.compare_digest(hub_verify_token.strip(), expected_token)
    ):
        print("[WhatsApp Webhook] Verification successful.")
        return Response(content=hub_challenge or "", media_type="text/plain", status_code=200)

    # Some providers like Dovesoft simply do a GET request to verify URL is reachable
    if not hub_mode and not hub_verify_token:
        print("[WhatsApp Webhook GET] Ping check received, returning 200 OK.")
        return {"status": "ok", "message": "WhatsApp webhook endpoint is active and listening"}

    print("[WhatsApp Webhook] Verification token mismatch.")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Verification token mismatch")


@router.post("/api/webhooks/whatsapp")
@router.post("/api/whatsapp")
async def handle_whatsapp_message(
    request: Request,
    background_tasks: BackgroundTasks,
):
    """
    Receives incoming WhatsApp message notifications from Meta or Dovesoft.
    Requires valid Meta X-Hub-Signature-256 HMAC or Dovesoft secret token.
    """
    raw_body = await request.body()
    x_hub_signature_256 = request.headers.get("X-Hub-Signature-256")
    x_webhook_secret = request.headers.get("X-Webhook-Secret")
    token = request.query_params.get("token")

    if x_hub_signature_256 is not None:
        if not _verify_meta_signature(raw_body, x_hub_signature_256):
            print("[WhatsApp Webhook] Rejected request: invalid Meta X-Hub-Signature-256.")
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid webhook signature",
            )
    else:
        provided_token = x_webhook_secret or token
        if not _verify_dovesoft_token(provided_token):
            print("[WhatsApp Webhook] Rejected request: missing or invalid webhook authentication.")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or invalid webhook authentication",
            )

    body: Dict[str, Any] = {}
    content_type = request.headers.get("content-type", "")

    try:
        if "application/json" in content_type:
            body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        elif "form" in content_type:
            form = await request.form()
            body = dict(form)
        else:
            try:
                body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
            except Exception:
                body = {}
    except Exception as e:
        print(f"[WhatsApp Webhook] Failed to parse request body ({type(e).__name__}).")
        body = {}

    print(f"[WhatsApp Webhook POST] Authenticated event received (content_type={content_type}, bytes={len(raw_body)}).")

    punch_res = handle_whatsapp_punch_if_applicable(get_supabase(), body)
    if punch_res is not None:
        return {"status": "received", "success": True, **punch_res}

    wa_service = WhatsAppService()
    enq = wa_service.enqueue_inbound_jobs(body, raw_body=raw_body)
    for job_id in enq.get("job_ids", []):
        background_tasks.add_task(wa_service.process_inbound_job, job_id)

    return {"status": "received", "success": True}


@router.get("/api/webhooks/whatsapp/status")
@router.get("/api/whatsapp/status")
def get_whatsapp_config_status(
    user: AuthUser = Depends(require_admin),
):
    """Returns the current WhatsApp integration status (Meta & Dovesoft). Admin only."""
    has_dovesoft = bool(settings.DOVESOFT_API_KEY and settings.DOVESOFT_WABA_NUMBER)
    has_meta = bool(settings.WHATSAPP_API_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID)

    return {
        "is_configured": has_dovesoft or has_meta,
        "provider": "dovesoft" if has_dovesoft else ("meta" if has_meta else "none"),
        "has_dovesoft_configured": has_dovesoft,
        "has_meta_configured": has_meta,
        "dovesoft_waba_number": settings.DOVESOFT_WABA_NUMBER,
        "webhook_url": "/api/webhooks/whatsapp",
    }
