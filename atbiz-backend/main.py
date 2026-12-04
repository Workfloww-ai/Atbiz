import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.routers import ingest, candidates, whatsapp, users, offers, screening
from app.services.scheduler import scheduler

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Start automated 6-hour Google Drive sync scheduler
    scheduler.start()
    print("Automated 6-Hour Google Drive Sync Scheduler Started.")
    yield
    # Shutdown: Stop scheduler
    scheduler.stop()

app = FastAPI(
    title="Sparq API",
    description="Sparq Recruitment and Workforce Platform Backend (Client: AT BiZ)",
    version="1.0.0",
    lifespan=lifespan
)

# Enable CORS for Next.js frontend (local dev, Vercel deployments, and configured origins)
cors_origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv("CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if settings.FRONTEND_URL:
    frontend_origin = settings.FRONTEND_URL.strip().rstrip("/")
    if frontend_origin and frontend_origin not in cors_origins:
        cors_origins.append(frontend_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+)(:\d+)?$|^https://([a-zA-Z0-9-]+\.)+vercel\.app$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)




# Mount Routers
app.include_router(ingest.router)
app.include_router(candidates.router)
app.include_router(whatsapp.router)
app.include_router(users.router)
app.include_router(offers.router)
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
