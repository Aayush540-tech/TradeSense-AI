import logging
from typing import List
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from app.services.backtest_service import backtest_engine
from app.schemas.backtest import BacktestRequest, BacktestResult, SampleStrategy

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/backtest", tags=["Conversational No-Code Backtesting"])


@router.post("/run", response_model=BacktestResult)
async def run_conversational_backtest(request: BacktestRequest):
    """
    Translates a natural language strategy prompt (e.g. 'Buy Nifty when 5-min crosses 200 EMA')
    into quantitative rules, simulates execution on historical 5-minute candlestick data,
    and returns Win Rate, Max Drawdown, Sharpe Ratio, and Equity Curve data for charting.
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
    (auto-computes EMA 20/50/200 and RSI 14 if not present).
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


@router.get("/strategies/sample", response_model=List[SampleStrategy])
async def get_sample_backtest_strategies():
    """
    Returns popular pre-configured Indian market strategies for one-click testing in the frontend.
    """
    return backtest_engine.get_sample_strategies()

