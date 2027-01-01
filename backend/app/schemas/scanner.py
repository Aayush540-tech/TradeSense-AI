from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class PivotLevels(BaseModel):
    symbol: str
    spot_price: float
    pdh: float = Field(..., description="Previous Day High")
    pdl: float = Field(..., description="Previous Day Low")
    pdc: float = Field(..., description="Previous Day Close")
    pivot: float = Field(..., description="Central Pivot (P)")
    cpr_top: float = Field(..., description="Top Central Pivot (TC)")
    cpr_bottom: float = Field(..., description="Bottom Central Pivot (BC)")
    cpr_width_pct: float = Field(..., description="CPR Width as % of Pivot")
    cpr_type: Literal["NARROW", "AVERAGE", "WIDE"]
    r1: float
    r2: float
    r3: float
    s1: float
    s2: float
    s3: float
    gap_pct: float
    gap_type: Literal["GAP_UP", "GAP_DOWN", "FLAT"]
    data_source: Literal["upstox", "simulated"] = "simulated"


class MorningBriefRequest(BaseModel):
    symbol: str = Field(default="NIFTY 50", max_length=24)
    language: Literal["en", "hi", "gu", "mr"] = Field(default="en")
    force_refresh: bool = Field(default=False)


class MorningBriefResponse(BaseModel):
    trade_date: str
    symbol: str
    pivots: PivotLevels
    max_pain_strike: Optional[float] = None
    call_resistance_strike: Optional[float] = None
    put_support_strike: Optional[float] = None
    atm_straddle_premium: Optional[float] = None
    pcr: Optional[float] = None
    bias: Literal["BULLISH", "BEARISH", "NEUTRAL", "VOLATILE"]
    headline: str
    gameplan_bullets: List[str]
    key_watch_levels: List[str]
    risk_reminder: str
    language: str = "en"
    model: str = "quant-engine"
    cached: bool = False
    disclaimer: str
    generated_at: str


class ScannerSetupHit(BaseModel):
    code: str
    label: str
    direction: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    detail: str
    weight: int


class ScannerSymbolRow(BaseModel):
    symbol: str
    is_watchlist: bool = False
    ltp: float
    change_pct: float
    rsi_14: float
    vwap: float
    vwap_position: Literal["ABOVE", "BELOW"]
    supertrend_bias: Literal["BULLISH", "BEARISH"]
    cpr_type: Literal["NARROW", "AVERAGE", "WIDE"]
    cpr_position: Literal["ABOVE_CPR", "INSIDE_CPR", "BELOW_CPR"]
    orb_high: float
    orb_low: float
    primary_bias: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    conviction_score: int = Field(..., ge=0, le=100)
    setups: List[ScannerSetupHit]


class LiveScannerResponse(BaseModel):
    timeframe_seconds: int
    total_scanned: int
    bullish_count: int
    bearish_count: int
    neutral_count: int
    rows: List[ScannerSymbolRow]
    scanned_at: str
