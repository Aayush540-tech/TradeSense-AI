from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class HourlyPerformanceBucket(BaseModel):
    window: str
    trade_count: int
    wins: int
    win_rate_pct: float
    net_pnl: float


class StrategyDriftItem(BaseModel):
    strategy_id: str
    name: str
    symbol: str
    direction: Literal["BUY", "SELL"] = "BUY"
    status: str
    live_trades: int
    live_win_rate_pct: float
    backtest_win_rate_pct: Optional[float] = None
    drift_pct: Optional[float] = None
    realized_net_pnl: float


class SymbolPerformanceItem(BaseModel):
    symbol: str
    trade_count: int
    win_rate_pct: float
    net_pnl: float


class AnalyticsOverviewResponse(BaseModel):
    user_id: str
    total_trades: int
    journal_trades: int
    paper_trades: int
    combined_net_pnl: float
    combined_win_rate_pct: float
    profit_factor: float
    avg_win_inr: float
    avg_loss_inr: float
    best_trade_inr: float
    worst_trade_inr: float
    avg_discipline_score: float
    total_alerts: int
    emotional_tilt_cost_inr: float
    best_window: Optional[str] = None
    worst_window: Optional[str] = None
    hourly_breakdown: List[HourlyPerformanceBucket]
    strategy_drift: List[StrategyDriftItem]
    symbol_breakdown: List[SymbolPerformanceItem]
    generated_at: str


class CoachDebriefRequest(BaseModel):
    language: Literal["en", "hi", "gu", "mr"] = Field(default="en")
    days: int = Field(default=30, ge=1, le=365)


class CoachDebriefResponse(BaseModel):
    headline_verdict: str
    strengths: List[str]
    mistake_patterns: List[str]
    action_plan_tomorrow: List[str]
    tilt_cost_inr: float
    best_window: Optional[str] = None
    worst_window: Optional[str] = None
    vernacular_summary: str
    language: str
    model: str
    disclaimer: str
    generated_at: str
