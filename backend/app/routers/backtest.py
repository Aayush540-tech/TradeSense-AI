import logging
from typing import List
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from app.services.backtest_service import backtest_engine
from app.services.quant_lab_service import quant_lab_service
from app.schemas.backtest import (
    BacktestRequest,
    BacktestResult,
    CompileStrategyRequest,
    MonteCarloRequest,
    MonteCarloResponse,
    OptimizeSweepRequest,
    OptimizeSweepResponse,
    PortfolioCombineRequest,
    PortfolioCombineResponse,
    SampleStrategy,
    SavedStrategyItem,
    SaveStrategyRequest,
    UpstoxBacktestRequest,
    WalkForwardRequest,
    WalkForwardResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/backtest", tags=["Conversational No-Code Backtesting"])


@router.post("/compile")
async def compile_strategy_prompt(request: CompileStrategyRequest):
    """Compiles a natural-language strategy prompt into a validated Long/Short multi-indicator rule AST."""
    return backtest_engine.compile_prompt(request.prompt).model_dump()


@router.post("/run", response_model=BacktestResult)
async def run_conversational_backtest(request: BacktestRequest):
    """
    Translates a natural language strategy prompt (Long or Short, compound AND rules across
    EMA/VWAP/SuperTrend/MACD/Bollinger/RSI) into quantitative rules and runs a historical backtest.
    """
    return backtest_engine.run_backtest(request)


@router.post("/run-csv", response_model=BacktestResult)
async def run_backtest_with_custom_csv(
    file: UploadFile = File(...),
    prompt: str = Form("Buy when 5-min candle crosses above 200 EMA"),
    symbol: str = Form("CUSTOM CSV"),
    initial_capital: float = Form(500000.0),
    risk_per_trade_pct: float = Form(2.0),
    stop_loss_pct: float = Form(0.8),
    target_pct: float = Form(1.6),
):
    """
    Runs the conversational backtesting engine on a user-uploaded OHLCV CSV file
    (auto-computes EMA, VWAP, SuperTrend, MACD, Bollinger Bands, and RSI 14).
    """
    content = await file.read()
    req = BacktestRequest(
        prompt=prompt,
        symbol=symbol or (file.filename or "CUSTOM CSV"),
        initial_capital=initial_capital,
        risk_per_trade_pct=risk_per_trade_pct,
        stop_loss_pct=stop_loss_pct,
        target_pct=target_pct,
    )
    try:
        return backtest_engine.run_backtest_from_csv(req, content)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/run-upstox", response_model=BacktestResult)
async def run_backtest_with_upstox_history(request: UpstoxBacktestRequest):
    """
    Fetches real multi-day intraday historical candles directly from Upstox API v2
    and executes the compiled Long/Short strategy over real NSE market data.
    """
    try:
        return await backtest_engine.run_backtest_from_upstox(request)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Upstox historical fetch failed: {exc}")


@router.get("/strategies/sample", response_model=List[SampleStrategy])
async def get_sample_backtest_strategies():
    """Returns popular pre-configured Indian market strategies (Long, Short & Multi-Indicator)."""
    return backtest_engine.get_sample_strategies()


@router.get("/strategies/saved", response_model=List[SavedStrategyItem])
async def list_saved_strategies(
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Returns personally saved strategies from local SQLite."""
    return backtest_engine.list_saved_strategies(user_id=user_id)


@router.post("/strategies/saved", response_model=SavedStrategyItem)
async def save_personal_strategy(
    request: SaveStrategyRequest,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Saves a compiled personal strategy (with latest backtest metrics) to local SQLite."""
    return backtest_engine.save_strategy(request, user_id=user_id)


@router.delete("/strategies/saved/{strategy_id}")
async def delete_personal_strategy(
    strategy_id: str,
    user_id: str = Query("trader_default", description="Trader ID")
):
    """Deletes a saved strategy from the local library."""
    deleted = backtest_engine.delete_saved_strategy(strategy_id, user_id=user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Saved strategy '{strategy_id}' not found.")
    return {"status": "deleted", "strategy_id": strategy_id}


# ==================== Phase P12: Quant Validation Lab Endpoints ====================

@router.post("/optimize", response_model=OptimizeSweepResponse)
async def optimize_strategy_parameters(request: OptimizeSweepRequest):
    """Runs a 2D Stop-Loss × Target parameter sweep and returns a Sharpe/PF/Return/WR heatmap."""
    return quant_lab_service.run_parameter_sweep(request)


@router.post("/walk-forward", response_model=WalkForwardResponse)
async def run_walk_forward_validation(request: WalkForwardRequest):
    """Splits history into rolling In-Sample / Out-of-Sample folds to detect strategy overfitting."""
    return quant_lab_service.run_walk_forward(request)


@router.post("/monte-carlo", response_model=MonteCarloResponse)
async def run_monte_carlo_stress_test(request: MonteCarloRequest):
    """Runs 1,000 bootstrap shuffles of trade PnLs to estimate 95th/99th Max DD and Risk of Ruin %."""
    return quant_lab_service.run_monte_carlo(request)


@router.post("/portfolio-combine", response_model=PortfolioCombineResponse)
async def combine_multi_strategy_portfolio(request: PortfolioCombineRequest):
    """Combines 2–6 strategies into a weighted portfolio with pairwise return correlation matrix."""
    return quant_lab_service.combine_portfolio(request)

