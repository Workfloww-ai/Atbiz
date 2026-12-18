import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import get_supabase
from app.routers import ingest, candidates, whatsapp, users, offers, screening, onboarding, employees, attendance, sites, punch, mis
from app.services.sarvam_service import sarvam_service
from app.services.scheduler import scheduler
from app.utils.structured_logging import (
    configure_cloud_run_logging,
    log_event,
    set_request_id,
    reset_request_id,
)

configure_cloud_run_logging()
_http_logger = logging.getLogger("atbiz.http")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize shared HTTPX pool and start automated scheduler
    await sarvam_service.startup()
    scheduler.start()
    print("Automated 6-Hour Google Drive Sync Scheduler Started.")
    yield
    # Shutdown: Stop scheduler and close shared HTTPX pool
    scheduler.stop()
    await sarvam_service.shutdown()

app = FastAPI(
    title="Sparq API",
    description="Sparq Recruitment and Workforce Platform Backend (Client: AT BiZ)",
    version="1.0.0",
    lifespan=lifespan
)

def build_cors_config() -> dict:
    """Build strict CORS configuration from CORS_ORIGINS, FRONTEND_URL, and ENVIRONMENT."""
    cors_origins = [
        origin.strip().rstrip("/")
        for origin in os.getenv("CORS_ORIGINS", "").split(",")
        if origin.strip()
    ]
    if settings.FRONTEND_URL:
        frontend_origin = settings.FRONTEND_URL.strip().rstrip("/")
        if frontend_origin and frontend_origin not in cors_origins:
            cors_origins.append(frontend_origin)

    is_local = os.getenv("ENVIRONMENT", "").strip().lower() == "local"
    allow_origin_regex = (
        r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?$"
        if is_local
        else None
    )
    return {
        "allow_origins": cors_origins,
        "allow_origin_regex": allow_origin_regex,
    }


_cors_cfg = build_cors_config()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_cfg["allow_origins"],
    allow_origin_regex=_cors_cfg["allow_origin_regex"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_correlation_middleware(request: Request, call_next):
    req_id = (request.headers.get("X-Request-Id") or "").strip() or str(uuid.uuid4())
    token = set_request_id(req_id)
    started_at = time.monotonic()
    try:
        response = await call_next(request)
        response.headers["X-Request-Id"] = req_id
        duration_ms = int((time.monotonic() - started_at) * 1000)
        route_obj = request.scope.get("route")
        route_tpl = getattr(route_obj, "path", None) or request.url.path
        if route_tpl != "/health":
            level = (
                logging.ERROR
                if response.status_code >= 500
                else (logging.WARNING if response.status_code >= 400 else logging.INFO)
            )
            log_event(
                _http_logger,
                level,
                "http_request",
                method=request.method,
                route=route_tpl,
                http_status=response.status_code,
                duration_ms=duration_ms,
            )
        return response
    except Exception as exc:
        route_obj = request.scope.get("route")
        route_tpl = getattr(route_obj, "path", None) or request.url.path
        log_event(
            _http_logger,
            logging.ERROR,
            "http_request",
            exc_info=True,
            method=request.method,
            route=route_tpl,
            http_status=500,
            duration_ms=int((time.monotonic() - started_at) * 1000),
            error_type=type(exc).__name__,
        )
        raise
    finally:
        reset_request_id(token)




# Mount Routers
app.include_router(ingest.router)
app.include_router(candidates.router)
app.include_router(whatsapp.router)
app.include_router(users.router)
app.include_router(offers.router)
app.include_router(onboarding.router)
app.include_router(employees.router)
app.include_router(attendance.router)
app.include_router(sites.router)
app.include_router(punch.router)
app.include_router(mis.router)
app.include_router(screening.router)
# Webhook alias for /api/webhooks/sarvam (with and without trailing slash to avoid 307 redirects)
app.add_api_route("/api/webhooks/sarvam", screening.sarvam_webhook, methods=["POST"], tags=["AI Screening"])
app.add_api_route("/api/webhooks/sarvam/", screening.sarvam_webhook, methods=["POST"], include_in_schema=False)
app.add_api_route("/api/webhooks/sarvam", screening.sarvam_webhook_health, methods=["GET"], tags=["AI Screening"])

@app.get("/")
def home():
    return {
        "status": "success",
        "message": "Sparq Backend is running (Client: AT BiZ)",
        "version": "1.0.0",
        "docs_url": "/docs"
    }





@app.post("/")
async def root_post_fallback(request: Request, background_tasks: BackgroundTasks):
    """Fallback handler in case external webhook callback is configured without path suffix"""
    from app.routers.whatsapp import handle_whatsapp_message
    return await handle_whatsapp_message(request, background_tasks)

@app.get("/health")
def health():
    return {"status": "healthy"}


@app.get("/health/ready")
async def health_ready():
    """Verifies essential database connectivity with a short timeout (independent of external voice APIs)."""
    try:
        supabase = get_supabase()
        await asyncio.wait_for(
            asyncio.to_thread(lambda: supabase.table("tenants").select("id").limit(1).execute()),
            timeout=3.0,
        )
        log_event(
            _http_logger,
            logging.INFO,
            "health_ready",
            http_status=200,
            reconciliation_outcome="ready",
        )
        return {"status": "ready", "database": "ok"}
    except Exception as exc:
        log_event(
            _http_logger,
            logging.WARNING,
            "health_ready",
            http_status=503,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "database": "unavailable"},
        )
