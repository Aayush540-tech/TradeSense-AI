import logging
from typing import List
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse

from app.schemas.options import OptionsPayoffRequest, PaperOptionDeployResult
from app.schemas.paper import (
    PaperOrderRequest,
    PaperOrderResult,
    PaperPortfolioSummary,
    PaperResetRequest,
    PaperStrategyRequest,
    PaperStrategyState,
    PaperTradeRecord,
)
from app.services.options_service import options_service
from app.services.paper_trading_service import paper_engine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/paper", tags=["Live Paper Trading & Strategy Forward-Testing"])


@router.get("/portfolio", response_model=PaperPortfolioSummary)
async def get_paper_portfolio(
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Returns live virtual capital, MTM unrealized P&L, open positions, active strategies, and closed paper trades."""
    return paper_engine.get_portfolio_summary(user_id=user_id)


@router.post("/orders", response_model=PaperOrderResult)
async def place_paper_order(
    request: PaperOrderRequest,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Places a virtual MARKET or LIMIT order with realistic Indian slippage, ₹20 brokerage, and SL/Target brackets."""
    try:
        return await paper_engine.place_order(request, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/orders/{order_id}")
async def cancel_paper_limit_order(
    order_id: str,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Cancels a queued virtual LIMIT order."""
    ok = paper_engine.cancel_pending_order(order_id, user_id=user_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Pending order '{order_id}' not found.")
    return {"status": "cancelled", "order_id": order_id}


@router.post("/positions/{position_id}/close", response_model=PaperTradeRecord)
async def close_paper_position(
    position_id: str,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Squares off an open virtual position immediately at current live LTP (deducting simulated slippage & charges)."""
    try:
        return await paper_engine.close_position(position_id, user_id=user_id, exit_reason="MANUAL_CLOSE")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/strategies/start", response_model=PaperStrategyState)
async def start_paper_strategy(
    request: PaperStrategyRequest,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Deploys a natural-language trading strategy to forward-test live on real-time market ticks."""
    return await paper_engine.start_strategy(request, user_id=user_id)


@router.get("/strategies", response_model=List[PaperStrategyState])
async def list_paper_strategies(
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Returns all deployed paper-trading strategies with real-time EMA/RSI indicator values and live win rate."""
    return paper_engine.get_strategies(user_id=user_id)


@router.post("/strategies/{strategy_id}/pause", response_model=PaperStrategyState)
async def pause_paper_strategy(
    strategy_id: str,
    user_id: str = Query("trader_default", description="Trader ID")
):
    try:
        return await paper_engine.set_strategy_status(strategy_id, "PAUSED", user_id=user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/strategies/{strategy_id}/resume", response_model=PaperStrategyState)
async def resume_paper_strategy(
    strategy_id: str,
    user_id: str = Query("trader_default", description="Trader ID")
):
    try:
        return await paper_engine.set_strategy_status(strategy_id, "RUNNING", user_id=user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/strategies/{strategy_id}/stop", response_model=PaperStrategyState)
async def stop_paper_strategy(
    strategy_id: str,
    close_positions: bool = Query(True, description="Also square off open positions owned by this strategy"),
    user_id: str = Query("trader_default", description="Trader ID")
):
    try:
        return await paper_engine.set_strategy_status(
            strategy_id,
            "STOPPED",
            user_id=user_id,
            close_open_positions=close_positions,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/options/deploy", response_model=PaperOptionDeployResult)
async def deploy_options_strategy_to_paper(
    request: OptionsPayoffRequest,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """
    Resolves a multi-leg F&O strategy (Short Straddle, Iron Condor, Spread, or custom legs)
    at current option chain premiums and opens every leg inside your virtual Paper Trading portfolio.
    """
    payoff = await options_service.compute_payoff(request)
    try:
        res = await paper_engine.deploy_options_legs(
            strategy_name=payoff.strategy_name,
            underlying=payoff.underlying,
            legs=payoff.legs,
            net_credit_debit=payoff.net_credit_debit,
            user_id=user_id,
        )
        return PaperOptionDeployResult(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/reset", response_model=PaperPortfolioSummary)
async def reset_paper_portfolio(
    request: PaperResetRequest = PaperResetRequest(),
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Resets virtual capital, open positions, strategies, and paper trade ledger."""
    return await paper_engine.reset_account(initial_capital=request.initial_capital, user_id=user_id)


@router.get("/export", response_class=PlainTextResponse)
async def export_paper_trades_csv(
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Exports closed paper trades (with gross P&L, brokerage charges, and net P&L) as a CSV download."""
    csv_data = paper_engine.export_trades_csv(user_id=user_id)
    return PlainTextResponse(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="tradesense_paper_trades.csv"'},
    )
