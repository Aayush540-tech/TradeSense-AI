import logging
from fastapi import APIRouter, Query

from app.schemas.scanner import (
    LiveScannerResponse,
    MorningBriefRequest,
    MorningBriefResponse,
    PivotLevels,
)
from app.services.scanner_service import scanner_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/scanner", tags=["Pre-Market Morning Brief & Live NSE Scanner"])


@router.get("/pivots", response_model=PivotLevels)
async def get_cpr_and_floor_pivots(
    symbol: str = Query("NIFTY 50", description="Target NSE index or watchlist stock"),
):
    """
    Returns textbook Central Pivot Range (TC, Pivot, BC), CPR Width classification,
    Floor Pivots (R1-R3, S1-S3), PDH/PDL/PDC, and Opening Gap % for chart overlay or planning.
    """
    return await scanner_service.compute_pivots(symbol=symbol)


@router.post("/morning-brief", response_model=MorningBriefResponse)
async def generate_premarket_morning_brief(
    request: MorningBriefRequest = MorningBriefRequest(),
):
    """
    Generates (or returns today's SQLite-cached) Pre-Market Morning Brief combining CPR,
    Floor Pivots, Option Chain OI Walls, and a SEBI-compliant 3-bullet pre-market gameplan.
    """
    return await scanner_service.generate_morning_brief(request)


@router.get("/signals", response_model=LiveScannerResponse)
async def get_live_scanner_signals(
    timeframe_seconds: int = Query(60, ge=15, le=900, description="Candle timeframe in seconds (60=1m, 300=5m, 900=15m)"),
    bias: str = Query("ALL", description="Filter: ALL, BULLISH, BEARISH, NEUTRAL, or WATCHLIST"),
):
    """
    Scans NIFTY 50, BANKNIFTY, FINNIFTY, SENSEX, and every Custom NSE Watchlist stock
    for ORB Breakouts, VWAP Reclaims/Rejections, SuperTrend Flips, Narrow CPR, and RSI extremes.
    """
    return await scanner_service.scan_live_markets(
        timeframe_seconds=timeframe_seconds,
        bias_filter=bias,
    )
