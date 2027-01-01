from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class OptionLegQuote(BaseModel):
    ltp: float
    oi: int
    oi_change: int = 0
    iv: float
    delta: float
    theta: float
    gamma: float
    vega: float
    volume: int = 0


class OptionStrikeRow(BaseModel):
    strike: float
    is_atm: bool = False
    is_max_pain: bool = False
    is_call_wall: bool = False
    is_put_wall: bool = False
    call: OptionLegQuote
    put: OptionLegQuote


class FullOptionChainResponse(BaseModel):
    underlying: str
    spot_price: float
    expiry_label: str
    source: Literal["upstox", "simulated"] = "simulated"
    lot_size: int
    atm_strike: float
    atm_straddle_premium: float
    expected_move_pts: float
    expected_range_low: float
    expected_range_high: float
    pcr: float
    sentiment: Literal["BULLISH", "BEARISH", "NEUTRAL"]
    max_pain_strike: float
    call_resistance_strike: float
    put_support_strike: float
    total_ce_oi: int
    total_pe_oi: int
    strikes: List[OptionStrikeRow]
    timestamp: str


class PayoffLegInput(BaseModel):
    option_type: Literal["CE", "PE"]
    action: Literal["BUY", "SELL"]
    strike: float = Field(..., gt=0)
    lots: int = Field(default=1, ge=1, le=50)
    premium: Optional[float] = Field(default=None, gt=0)
    expiry_offset_days: int = Field(default=0, ge=0, le=30, description="0 = near weekly, 7 = next weekly (Calendar/Diagonal)")


class OptionsPayoffRequest(BaseModel):
    underlying: str = Field(default="NIFTY 50")
    preset: Optional[
        Literal[
            "SHORT_STRADDLE",
            "SHORT_STRANGLE",
            "IRON_CONDOR",
            "BULL_CALL_SPREAD",
            "BEAR_PUT_SPREAD",
            "CALENDAR_SPREAD",
            "DIAGONAL_SPREAD",
            "CUSTOM",
        ]
    ] = Field(default=None)
    lots: int = Field(default=1, ge=1, le=50)
    legs: List[PayoffLegInput] = Field(default_factory=list)
    days_forward: float = Field(default=0.0, ge=0.0, le=30.0, description="T+N days forward from today (0 = T+0 live curve)")
    iv_shift_pct: float = Field(default=0.0, ge=-15.0, le=15.0, description="Parallel IV stress shift in % points")
    spot_shift_pct: float = Field(default=0.0, ge=-10.0, le=10.0, description="Simulated Spot % shock for MTM P&L")


class ResolvedPayoffLeg(BaseModel):
    symbol: str
    option_type: Literal["CE", "PE"]
    action: Literal["BUY", "SELL"]
    strike: float
    lots: int
    quantity: int
    premium: float
    iv: float = 13.5
    expiry_offset_days: int = 0
    delta: float
    theta: float
    gamma: float
    vega: float


class PayoffPoint(BaseModel):
    spot: float
    pnl: float
    target_pnl: Optional[float] = None


class OptionsPayoffResponse(BaseModel):
    underlying: str
    strategy_name: str
    spot_price: float
    lot_size: int
    legs: List[ResolvedPayoffLeg]
    net_credit_debit: float
    max_profit: Optional[float] = None
    max_loss: Optional[float] = None
    max_profit_label: str
    max_loss_label: str
    breakevens: List[float]
    probability_of_profit_pct: float
    net_delta: float
    net_theta: float
    net_gamma: float
    net_vega: float
    estimated_margin_inr: float
    days_to_expiry: float = 3.0
    days_forward: float = 0.0
    iv_shift_pct: float = 0.0
    spot_shift_pct: float = 0.0
    simulated_spot: float = 0.0
    simulated_mtm_pnl: float = 0.0
    payoff_curve: List[PayoffPoint]
    target_date_curve: List[PayoffPoint] = Field(default_factory=list)
    disclaimer: str


class OISnapshotPoint(BaseModel):
    captured_at: str
    time_label: str
    spot_price: float
    total_ce_oi: int
    total_pe_oi: int
    pcr: float
    atm_iv: float
    max_pain_strike: float
    call_wall: float
    put_wall: float


class StrikeBuildupItem(BaseModel):
    strike: float
    option_type: Literal["CE", "PE"]
    ltp: float
    oi: int
    oi_change: int
    buildup: Literal["LONG_BUILDUP", "SHORT_BUILDUP", "SHORT_COVERING", "LONG_UNWINDING"]


class OITrendResponse(BaseModel):
    underlying: str
    current_pcr: float
    pcr_delta: float
    ce_oi_delta: int
    pe_oi_delta: int
    dominant_signal: Literal[
        "BULLISH_PUT_WRITING",
        "BEARISH_CALL_WRITING",
        "SHORT_COVERING_RALLY",
        "RANGEBOUND_WRITING",
    ]
    snapshots: List[OISnapshotPoint]
    strike_buildups: List[StrikeBuildupItem]


class PaperOptionDeployResult(BaseModel):
    strategy_name: str
    underlying: str
    legs_deployed: int
    positions: List[Dict]
    net_credit_debit: float
    message: str
