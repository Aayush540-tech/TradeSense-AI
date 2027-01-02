from typing import Any, Dict, List, Optional, Literal
from pydantic import BaseModel, Field


class BacktestRequest(BaseModel):
    prompt: str = Field(
        ...,
        description="Natural language trading strategy description (e.g., 'Short BankNifty below VWAP and RSI < 45')"
    )
    symbol: str = Field(default="NIFTY 50", description="Target index or stock symbol")
    initial_capital: float = Field(default=500000.0, gt=0, description="Starting capital in INR (₹5,00,000)")
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0, description="Risk per trade percentage")
    stop_loss_pct: float = Field(default=0.8, gt=0, description="Stop loss percentage threshold")
    target_pct: float = Field(default=1.6, gt=0, description="Target profit percentage threshold (1:2 R:R)")
    trailing_sl_pct: Optional[float] = Field(default=None, gt=0, le=20.0, description="Optional trailing stop loss %")


class UpstoxBacktestRequest(BacktestRequest):
    days: int = Field(default=15, ge=2, le=90, description="Number of past calendar days to fetch from Upstox")
    interval: Literal["1minute", "5minute", "15minute", "30minute"] = Field(
        default="5minute",
        description="Candle timeframe interval for Upstox historical data",
    )


class CompileStrategyRequest(BaseModel):
    prompt: str = Field(..., min_length=3, description="Natural language trading rule to compile")


class TradeLog(BaseModel):
    trade_id: str
    entry_time: str
    exit_time: str
    type: Literal["BUY", "SELL"]
    entry_price: float
    exit_price: float
    pnl: float
    return_pct: float
    exit_reason: Literal["TARGET_HIT", "STOP_LOSS_HIT", "TRAILING_SL_HIT", "SESSION_CLOSE"]


class EquityPoint(BaseModel):
    timestamp: str
    equity: float
    drawdown_pct: float


class BacktestResult(BaseModel):
    strategy_name: str
    parsed_rule_summary: str
    direction: Literal["BUY", "SELL"] = "BUY"
    compiled_rule: Optional[Dict[str, Any]] = None
    data_source: str = "sample_nifty_5min"
    symbol: str
    total_candles_analyzed: int
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: float
    profit_factor: float
    max_drawdown_pct: float
    total_return_pct: float
    sharpe_ratio: float
    equity_curve: List[EquityPoint]
    recent_trades: List[TradeLog]
    disclaimer: str


class SampleStrategy(BaseModel):
    id: str
    title: str
    prompt: str
    category: str
    expected_win_rate: str


class SaveStrategyRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=80)
    prompt: str = Field(..., min_length=3)
    symbol: str = Field(default="NIFTY 50")
    stop_loss_pct: float = Field(default=0.8, gt=0)
    target_pct: float = Field(default=1.6, gt=0)
    trailing_sl_pct: Optional[float] = Field(default=None, gt=0)
    last_win_rate_pct: Optional[float] = None
    last_sharpe: Optional[float] = None
    last_return_pct: Optional[float] = None


class SavedStrategyItem(BaseModel):
    strategy_id: str
    title: str
    prompt: str
    symbol: str
    direction: Literal["BUY", "SELL"] = "BUY"
    compiled_rule: Dict[str, Any] = Field(default_factory=dict)
    stop_loss_pct: float
    target_pct: float
    trailing_sl_pct: Optional[float] = None
    last_win_rate_pct: Optional[float] = None
    last_sharpe: Optional[float] = None
    last_return_pct: Optional[float] = None
    created_at: str
    updated_at: str


# ==================== Phase P12: Quant Validation Lab Schemas ====================

class OptimizeSweepRequest(BaseModel):
    prompt: str = Field(..., min_length=3)
    symbol: str = Field(default="NIFTY 50")
    initial_capital: float = Field(default=500000.0, gt=0)
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0)
    sl_values: List[float] = Field(default_factory=lambda: [0.4, 0.6, 0.8, 1.0, 1.2])
    target_values: List[float] = Field(default_factory=lambda: [0.8, 1.2, 1.6, 2.0, 2.4])
    metric: Literal["sharpe_ratio", "profit_factor", "total_return_pct", "win_rate_pct"] = Field(
        default="sharpe_ratio"
    )


class OptimizeGridCell(BaseModel):
    stop_loss_pct: float
    target_pct: float
    total_trades: int
    win_rate_pct: float
    profit_factor: float
    max_drawdown_pct: float
    total_return_pct: float
    sharpe_ratio: float


class OptimizeSweepResponse(BaseModel):
    strategy_name: str
    direction: Literal["BUY", "SELL"]
    metric: str
    sl_values: List[float]
    target_values: List[float]
    cells: List[OptimizeGridCell]
    best_cell: OptimizeGridCell
    total_combinations: int


class WalkForwardRequest(BaseModel):
    prompt: str = Field(..., min_length=3)
    symbol: str = Field(default="NIFTY 50")
    initial_capital: float = Field(default=500000.0, gt=0)
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0)
    stop_loss_pct: float = Field(default=0.8, gt=0)
    target_pct: float = Field(default=1.6, gt=0)
    train_ratio: float = Field(default=0.70, ge=0.5, le=0.85)
    folds: int = Field(default=3, ge=1, le=5)


class WalkForwardFold(BaseModel):
    fold_index: int
    train_candles: int
    test_candles: int
    in_sample_return_pct: float
    out_of_sample_return_pct: float
    in_sample_sharpe: float
    out_of_sample_sharpe: float
    in_sample_win_rate_pct: float
    out_of_sample_win_rate_pct: float
    out_of_sample_trades: int


class WalkForwardResponse(BaseModel):
    strategy_name: str
    direction: Literal["BUY", "SELL"]
    train_ratio: float
    folds: List[WalkForwardFold]
    avg_is_sharpe: float
    avg_oos_sharpe: float
    avg_is_return_pct: float
    avg_oos_return_pct: float
    efficiency_ratio: float
    overfit_risk: Literal["LOW", "MODERATE", "HIGH"]
    verdict: str


class MonteCarloRequest(BaseModel):
    prompt: str = Field(..., min_length=3)
    symbol: str = Field(default="NIFTY 50")
    initial_capital: float = Field(default=500000.0, gt=0)
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0)
    stop_loss_pct: float = Field(default=0.8, gt=0)
    target_pct: float = Field(default=1.6, gt=0)
    simulations: int = Field(default=1000, ge=100, le=2500)
    ruin_drawdown_pct: float = Field(default=20.0, ge=5.0, le=80.0)
    seed: Optional[int] = Field(default=42)


class MonteCarloResponse(BaseModel):
    strategy_name: str
    simulations: int
    base_trades_count: int
    initial_capital: float
    median_return_pct: float
    p5_return_pct: float
    p95_return_pct: float
    median_max_dd_pct: float
    p95_max_dd_pct: float
    p99_max_dd_pct: float
    risk_of_ruin_pct: float
    ruin_threshold_pct: float
    percentile_paths: Dict[str, List[float]]
    verdict: str


class PortfolioStrategyInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    prompt: str = Field(..., min_length=3)
    weight: float = Field(default=1.0, gt=0)
    stop_loss_pct: float = Field(default=0.8, gt=0)
    target_pct: float = Field(default=1.6, gt=0)


class PortfolioCombineRequest(BaseModel):
    strategies: List[PortfolioStrategyInput] = Field(..., min_length=2, max_length=6)
    initial_capital: float = Field(default=500000.0, gt=0)
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0)


class PortfolioStrategySummary(BaseModel):
    name: str
    direction: Literal["BUY", "SELL"]
    weight_pct: float
    total_trades: int
    win_rate_pct: float
    total_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: float


class PortfolioCombineResponse(BaseModel):
    combined_return_pct: float
    combined_max_dd_pct: float
    combined_sharpe: float
    avg_standalone_max_dd_pct: float
    diversification_dd_reduction_pct: float
    strategy_summaries: List[PortfolioStrategySummary]
    correlation_matrix: Dict[str, Dict[str, float]]
    combined_equity_curve: List[EquityPoint]

