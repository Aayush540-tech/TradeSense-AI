from contextlib import asynccontextmanager
import logging
import os
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.database import local_db
from app.core.redis_client import redis_client
from app.services.alerts_service import alert_engine
from app.services.coach_service import auto_order_sync
from app.services.market_feed import market_feed
from app.services.options_service import oi_snapshot_scheduler
from app.services.paper_trading_service import paper_engine
from app.routers import stream, chat, research, risk, backtest, paper, broker, options, analytics, system, alerts, scanner
from app.routers.system import is_request_pin_authorized

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("tradesense")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize local SQLite DB + rolling daily backup, connect Redis, and start feeds
    logger.info("Initializing TradeSense AI Backend...")
    local_db.init_db()
    try:
        local_db.create_rolling_backup(keep_last=settings.AUTO_BACKUP_KEEP_DAYS)
    except Exception as exc:
        logger.warning(f"Startup rolling backup skipped: {exc}")
    await redis_client.connect()
    await market_feed.start()
    await paper_engine.start()
    await alert_engine.start()
    await oi_snapshot_scheduler.start()
    await auto_order_sync.start()
    yield
    # Shutdown: Cleanly close background services, feeds and Redis pool
    logger.info("Shutting down TradeSense AI Backend...")
    await auto_order_sync.stop()
    await oi_snapshot_scheduler.stop()
    await alert_engine.stop()
    await paper_engine.stop()
    await market_feed.stop()
    await redis_client.disconnect()


app = FastAPI(
    title=settings.APP_NAME,
    description="AI Trading Co-Pilot & Risk-Intelligence Platform (Startup Buildathon India 2026)",
    version="0.1.0",
    lifespan=lifespan
)

# CORS Configuration for Flutter Web and Mobile
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Optional Single-User Workstation PIN Guard (active only when WORKSTATION_PIN is set in .env)
@app.middleware("http")
async def workstation_pin_guard(request: Request, call_next):
    configured_pin = (settings.WORKSTATION_PIN or "").strip()
    path = request.url.path
    if configured_pin and path.startswith("/api/v1/"):
        exempt = (
            path.startswith("/api/v1/system/pin/")
            or path == "/api/v1/auth/upstox/callback"
        )
        if not exempt and not is_request_pin_authorized(request):
            return JSONResponse(
                status_code=401,
                content={"detail": "Workstation PIN required.", "pin_required": True},
            )
    return await call_next(request)


# Mount Routers
app.include_router(stream.router)
app.include_router(chat.router)
app.include_router(research.router)
app.include_router(risk.router)
app.include_router(backtest.router)
app.include_router(paper.router)
app.include_router(broker.router)
app.include_router(options.router)
app.include_router(analytics.router)
app.include_router(system.router)
app.include_router(alerts.router)
app.include_router(scanner.router)

# Mount Static UI Directory
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health", tags=["Health"])
async def health_check():
    redis_latency = await redis_client.get_latency_ms()
    return {
        "status": "healthy",
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
        "redis_connected": redis_client.is_connected,
        "redis_latency_ms": redis_latency,
        "market_feed_running": market_feed.is_running,
        "disclaimer": settings.SEBI_DISCLAIMER_TEXT,
    }


@app.get("/", tags=["Dashboard UI"])
async def root():
    index_file = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_file):
        return FileResponse(index_file)
    return {
        "message": "Welcome to TradeSense AI — Low-Latency Risk Intelligence Platform",
        "docs": "/docs",
        "stream_status": "/api/v1/stream/status",
        "disclaimer": settings.SEBI_DISCLAIMER_TEXT,
    }
