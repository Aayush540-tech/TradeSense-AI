import logging
from fastapi import APIRouter, Query

from app.schemas.options import (
    FullOptionChainResponse,
    OISnapshotPoint,
    OITrendResponse,
    OptionsPayoffRequest,
    OptionsPayoffResponse,
)
from app.services.options_service import options_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/options", tags=["Option Chain, OI Walls & Payoff Builder"])


@router.get("/chain", response_model=FullOptionChainResponse)
async def get_full_option_chain(
    underlying: str = Query("NIFTY 50", description="Underlying index (NIFTY 50, BANKNIFTY, FINNIFTY, SENSEX)"),
    strikes_each_side: int = Query(10, ge=4, le=20, description="Number of strikes above and below ATM"),
):
    """
    Returns strike-by-strike live Option Chain (CE/PE LTP, OI, IV, Delta, Theta, Gamma, Vega),
    exact Max Pain strike, Call Resistance & Put Support OI walls, and ATM Straddle expected range.
    """
    return await options_service.get_full_option_chain(
        underlying=underlying,
        num_strikes_each_side=strikes_each_side,
    )


@router.post("/payoff", response_model=OptionsPayoffResponse)
async def compute_options_payoff(request: OptionsPayoffRequest):
    """
    Computes multi-leg F&O expiry payoff curve AND dynamic T+N / What-If IV & Spot Black-Scholes
    curve, Calendar/Diagonal spreads, Max Profit/Loss, Breakevens, POP, Margin, and Net Greeks.
    """
    return await options_service.compute_payoff(request)


@router.get("/oi-trend", response_model=OITrendResponse)
async def get_intraday_oi_trend(
    underlying: str = Query("NIFTY 50", description="Underlying index (NIFTY 50, BANKNIFTY, FINNIFTY, SENSEX)"),
    limit: int = Query(36, ge=6, le=120, description="Maximum intraday snapshots to return"),
):
    """
    Returns intraday Call OI vs Put OI & PCR time-series from SQLite plus strike-level
    Long/Short Buildup, Short Covering, and Long Unwinding classifications.
    """
    return await options_service.get_oi_trend(underlying=underlying, limit=limit)


@router.post("/oi-snapshot", response_model=OISnapshotPoint)
async def capture_oi_snapshot(
    underlying: str = Query("NIFTY 50", description="Underlying index"),
):
    """Captures and persists an immediate live Option Chain OI & PCR snapshot into local SQLite."""
    return await options_service.record_oi_snapshot(underlying=underlying)
