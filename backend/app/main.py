from contextlib import asynccontextmanager
import logging
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.database import local_db
from app.core.redis_client import redis_client
from app.services.coach_service import auto_order_sync
from app.services.market_feed import market_feed
from app.services.paper_trading_service import paper_engine
from app.routers import stream, chat, research, risk, backtest, paper, broker, options, analytics

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("tradesense")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize local SQLite DB, connect Redis, and start market ingestion feed
    logger.info("Initializing TradeSense AI Backend...")
    local_db.init_db()
    await redis_client.connect()
    await market_feed.start()
    await paper_engine.start()
    await auto_order_sync.start()
    yield
    # Shutdown: Cleanly close background services, feeds and Redis pool
    logger.info("Shutting down TradeSense AI Backend...")
    await auto_order_sync.stop()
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
