import logging
from fastapi import APIRouter, Query

from app.schemas.options import (
    FullOptionChainResponse,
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
    Computes multi-leg F&O expiry payoff curve, Max Profit, Max Loss, Breakevens,
    Probability of Profit, SPAN margin estimate, and Net Portfolio Greeks (Delta, Theta, Gamma, Vega).
    """
    return await options_service.compute_payoff(request)
