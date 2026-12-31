from typing import List, Literal, Optional
from pydantic import BaseModel, Field


AlertKind = Literal["PRICE", "INDICATOR", "OPTIONS"]
AlertMetric = Literal["LTP", "RSI_14", "VWAP_DIFF_PCT", "SUPERTREND_DIR", "PCR", "ATM_IV"]
AlertOperator = Literal["GTE", "LTE", "CROSS_ABOVE", "CROSS_BELOW"]
AlertStatus = Literal["ACTIVE", "TRIGGERED", "PAUSED"]


class PriceAlertCreate(BaseModel):
    symbol: str = Field(..., min_length=2, max_length=24, description="Target NSE index or watchlist stock")
    alert_kind: AlertKind = Field(default="PRICE")
    metric: AlertMetric = Field(default="LTP")
    operator: AlertOperator = Field(default="GTE")
    threshold: float = Field(..., description="Trigger threshold (e.g. 24300, RSI 30, PCR 0.80, SuperTrend 1/-1)")
    note: Optional[str] = Field(default=None, max_length=160)
    repeating: bool = Field(default=False, description="Keep alert active after firing with cooldown")
    cooldown_seconds: int = Field(default=300, ge=10, le=86400)


class PriceAlertUpdate(BaseModel):
    status: Optional[AlertStatus] = None
    threshold: Optional[float] = None
    note: Optional[str] = Field(default=None, max_length=160)
    repeating: Optional[bool] = None


class PriceAlertItem(BaseModel):
    alert_id: str
    symbol: str
    alert_kind: AlertKind
    metric: AlertMetric
    operator: AlertOperator
    threshold: float
    note: Optional[str] = None
    status: AlertStatus = "ACTIVE"
    repeating: bool = False
    cooldown_seconds: int = 300
    trigger_count: int = 0
    last_value: Optional[float] = None
    last_triggered_at: Optional[str] = None
    created_at: str


class AlertTriggeredEvent(BaseModel):
    alert_id: str
    symbol: str
    alert_kind: AlertKind
    metric: AlertMetric
    operator: AlertOperator
    threshold: float
    actual_value: float
    message: str
    note: Optional[str] = None
    triggered_at: str


class AlertsListResponse(BaseModel):
    alerts: List[PriceAlertItem]
    active_count: int
    triggered_count: int
    recent_events: List[AlertTriggeredEvent]


class MarketRegimeResponse(BaseModel):
    symbol: str
    regime: Literal["TRENDING_BULL", "TRENDING_BEAR", "RANGEBOUND_LOW_IV", "HIGH_VOL_CHOP"]
    regime_label: str
    confidence_pct: int = Field(..., ge=0, le=100)
    spot_price: float
    atr_14: float
    atr_pct: float
    rsi_14: float
    trend_strength: float
    supertrend_bias: Literal["BULLISH", "BEARISH"]
    vwap_position: Literal["ABOVE", "BELOW"]
    atm_iv: float
    iv_rank_pct: float
    pcr: float
    recommended_playbook: str
    timestamp: str
