from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class PaperOrderRequest(BaseModel):
    symbol: str = Field(default="NIFTY 50", description="Symbol to paper trade (e.g. NIFTY 50, BANKNIFTY)")
    side: Literal["BUY", "SELL"] = Field(default="BUY")
    quantity: int = Field(default=25, gt=0, description="Virtual quantity / units")
    order_type: Literal["MARKET", "LIMIT"] = Field(default="MARKET")
    limit_price: Optional[float] = Field(default=None, gt=0, description="Required when order_type is LIMIT")
    stop_loss_pct: Optional[float] = Field(default=0.8, gt=0, le=20.0)
    target_pct: Optional[float] = Field(default=1.6, gt=0, le=50.0)
    trailing_sl_pct: Optional[float] = Field(default=None, gt=0, le=20.0)
    slippage_pct: float = Field(default=0.03, ge=0.0, le=2.0)
    feed_risk_guardian: bool = Field(
        default=True,
        description="Forward closed manual paper trades to Risk Guardian for behavioral tilt training",
    )


class PaperPosition(BaseModel):
    position_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: int
    entry_price: float
    current_price: float
    stop_loss_price: Optional[float] = None
    target_price: Optional[float] = None
    trailing_sl_pct: Optional[float] = None
    unrealized_pnl: float = 0.0
    return_pct: float = 0.0
    margin_used: float
    entry_charges: float
    source: Literal["MANUAL", "STRATEGY"] = "MANUAL"
    strategy_id: Optional[str] = None
    opened_at: str


class PaperPendingOrder(BaseModel):
    order_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: int
    limit_price: float
    stop_loss_pct: Optional[float] = None
    target_pct: Optional[float] = None
    trailing_sl_pct: Optional[float] = None
    slippage_pct: float = 0.03
    feed_risk_guardian: bool = True
    created_at: str


class PaperTradeRecord(BaseModel):
    trade_id: str
    position_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: int
    entry_price: float
    exit_price: float
    gross_pnl: float
    charges: float
    net_pnl: float
    return_pct: float
    exit_reason: Literal[
        "MANUAL_CLOSE",
        "TARGET_HIT",
        "STOP_LOSS_HIT",
        "TRAILING_SL_HIT",
        "SESSION_CLOSE",
        "STRATEGY_STOPPED",
    ]
    source: Literal["MANUAL", "STRATEGY"] = "MANUAL"
    strategy_id: Optional[str] = None
    opened_at: str
    closed_at: str


class PaperStrategyRequest(BaseModel):
    prompt: str = Field(
        ...,
        description="Natural language strategy prompt (same grammar as Backtest Studio)",
    )
    symbol: str = Field(default="NIFTY 50")
    timeframe_seconds: int = Field(
        default=60,
        ge=5,
        le=300,
        description="Live candle aggregation period in seconds (e.g. 10 for fast test, 60 for 1-min, 300 for 5-min)",
    )
    capital_allocation: float = Field(default=100000.0, gt=0)
    risk_per_trade_pct: float = Field(default=2.0, ge=0.5, le=5.0)
    stop_loss_pct: float = Field(default=0.8, gt=0, le=20.0)
    target_pct: float = Field(default=1.6, gt=0, le=50.0)
    trailing_sl_pct: Optional[float] = Field(default=None, gt=0, le=20.0)
    slippage_pct: float = Field(default=0.03, ge=0.0, le=2.0)
    auto_square_off_ist: bool = Field(default=True, description="Auto square-off open strategy positions at 15:15 IST")
    backtest_win_rate_pct: Optional[float] = Field(
        default=None,
        description="Optional historical backtest win rate for live vs backtest comparison",
    )


class PaperStrategyState(BaseModel):
    strategy_id: str
    name: str
    direction: Literal["BUY", "SELL"] = "BUY"
    prompt: str
    parsed_rule_summary: str
    symbol: str
    timeframe_seconds: int
    status: Literal["RUNNING", "PAUSED", "STOPPED"]
    capital_allocation: float
    risk_per_trade_pct: float
    stop_loss_pct: float
    target_pct: float
    trailing_sl_pct: Optional[float] = None
    slippage_pct: float = 0.03
    auto_square_off_ist: bool = True
    live_trades: int = 0
    winning_trades: int = 0
    win_rate_pct: float = 0.0
    realized_net_pnl: float = 0.0
    backtest_win_rate_pct: Optional[float] = None
    latest_indicators: Dict[str, float] = Field(default_factory=dict)
    last_signal: Optional[str] = None
    started_at: str


class PaperResetRequest(BaseModel):
    initial_capital: float = Field(default=500000.0, gt=0)


class PaperOrderResult(BaseModel):
    status: Literal["FILLED", "PENDING"]
    message: str
    position: Optional[PaperPosition] = None
    pending_order: Optional[PaperPendingOrder] = None


class PaperPortfolioSummary(BaseModel):
    user_id: str = "trader_default"
    initial_capital: float
    cash_balance: float
    margin_used: float
    realized_gross_pnl: float
    total_charges: float
    realized_net_pnl: float
    unrealized_pnl: float
    total_equity: float
    total_return_pct: float
    total_closed_trades: int
    win_rate_pct: float
    open_positions: List[PaperPosition]
    pending_orders: List[PaperPendingOrder]
    recent_trades: List[PaperTradeRecord]
    active_strategies: List[PaperStrategyState]
    market_prices: Dict[str, float]
    updated_at: str
