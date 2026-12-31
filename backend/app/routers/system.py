from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import os
import tempfile
from typing import Optional
from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.database import local_db
from app.services.alerts_service import alert_engine
from app.services.market_feed import market_feed
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/system", tags=["System Backup, Restore & Workstation Security"])

PIN_COOKIE_NAME = "tradesense_pin_session"


def compute_pin_cookie_token(pin: str) -> str:
    return hmac.new(
        f"tradesense-pin-salt:{settings.APP_NAME}".encode("utf-8"),
        pin.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def is_request_pin_authorized(request: Request) -> bool:
    """Returns True when WORKSTATION_PIN is unset OR request carries valid PIN header/cookie."""
    configured_pin = (settings.WORKSTATION_PIN or "").strip()
    if not configured_pin:
        return True

    header_pin = (request.headers.get("X-Workstation-Pin") or "").strip()
    if header_pin and hmac.compare_digest(header_pin, configured_pin):
        return True

    cookie_tok = (request.cookies.get(PIN_COOKIE_NAME) or "").strip()
    expected_tok = compute_pin_cookie_token(configured_pin)
    if cookie_tok and hmac.compare_digest(cookie_tok, expected_tok):
        return True

    return False


class PinVerifyRequest(BaseModel):
    pin: str = Field(..., min_length=1, max_length=32)


@router.get("/pin/status")
async def get_pin_status(request: Request):
    """Returns whether single-user WORKSTATION_PIN lock is enabled and currently unlocked."""
    enabled = bool((settings.WORKSTATION_PIN or "").strip())
    return {
        "pin_enabled": enabled,
        "unlocked": is_request_pin_authorized(request),
    }


@router.post("/pin/verify")
async def verify_workstation_pin(payload: PinVerifyRequest, response: Response):
    """Verifies WORKSTATION_PIN and sets an HttpOnly session cookie for seamless LAN/phone browsing."""
    configured_pin = (settings.WORKSTATION_PIN or "").strip()
    if not configured_pin:
        return {"status": "unlocked", "pin_enabled": False}
    if not hmac.compare_digest(payload.pin.strip(), configured_pin):
        raise HTTPException(status_code=401, detail="Invalid workstation PIN.")

    token = compute_pin_cookie_token(configured_pin)
    response.set_cookie(
        key=PIN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=86400 * 7,
    )
    return {"status": "unlocked", "pin_enabled": True}


@router.post("/pin/logout")
async def lock_workstation_session(response: Response):
    """Clears the PIN session cookie to re-lock remote/phone access."""
    response.delete_cookie(PIN_COOKIE_NAME)
    return {"status": "locked"}


@router.get("/status")
async def get_system_status(request: Request):
    """Returns SQLite database stats, table row counts, rolling backups, and PIN lock status."""
    db_size_kb = 0.0
    if local_db.db_path != ":memory:" and os.path.exists(local_db.db_path):
        db_size_kb = round(os.path.getsize(local_db.db_path) / 1024.0, 1)
    return {
        "db_path": local_db.db_path,
        "db_size_kb": db_size_kb,
        "table_counts": local_db.get_table_counts(),
        "rolling_backups": local_db.list_rolling_backups(),
        "pin_enabled": bool((settings.WORKSTATION_PIN or "").strip()),
        "pin_unlocked": is_request_pin_authorized(request),
    }


@router.get("/backup")
async def download_json_backup():
    """Exports all personal strategies, trade journal, paper trades, and watchlist as a JSON download."""
    archive = local_db.export_json_archive()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return JSONResponse(
        content=archive,
        headers={"Content-Disposition": f'attachment; filename="tradesense_backup_{stamp}.json"'},
    )


@router.get("/backup/sqlite")
async def download_raw_sqlite_backup():
    """Creates a WAL-safe online SQLite hot snapshot and returns it for download."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tmp_path = os.path.join(tempfile.gettempdir(), f"tradesense_snapshot_{stamp}.db")
    local_db.create_sqlite_snapshot(tmp_path)
    return FileResponse(
        path=tmp_path,
        media_type="application/octet-stream",
        filename=f"tradesense_{stamp}.db",
    )


@router.post("/backup/rolling")
async def trigger_rolling_backup():
    """Creates/updates today's rolling SQLite snapshot inside backend/data/backups/."""
    path = local_db.create_rolling_backup(keep_last=settings.AUTO_BACKUP_KEEP_DAYS)
    return {
        "status": "created" if path else "skipped",
        "path": path,
        "rolling_backups": local_db.list_rolling_backups(),
    }


@router.post("/restore")
async def restore_from_json_backup(file: UploadFile = File(...)):
    """
    Restores personal data transactionally from an uploaded TradeSense JSON backup archive
    and refreshes all in-memory caches immediately.
    """
    raw = await file.read()
    try:
        archive = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON backup file: {exc}")

    try:
        counts = local_db.import_json_archive(archive)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Reload all in-memory engines cleanly from restored SQLite tables
    risk_engine.clear_memory_cache()
    paper_engine.clear_memory_cache()
    alert_engine.clear_memory_cache()
    market_feed.refresh_watchlist()
    return {
        "status": "restored",
        "imported_counts": counts,
    }
