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


class OptionsPayoffRequest(BaseModel):
    underlying: str = Field(default="NIFTY 50")
    preset: Optional[
        Literal[
            "SHORT_STRADDLE",
            "SHORT_STRANGLE",
            "IRON_CONDOR",
            "BULL_CALL_SPREAD",
            "BEAR_PUT_SPREAD",
            "CUSTOM",
        ]
    ] = Field(default=None)
    lots: int = Field(default=1, ge=1, le=50)
    legs: List[PayoffLegInput] = Field(default_factory=list)


class ResolvedPayoffLeg(BaseModel):
    symbol: str
    option_type: Literal["CE", "PE"]
    action: Literal["BUY", "SELL"]
    strike: float
    lots: int
    quantity: int
    premium: float
    delta: float
    theta: float
    gamma: float
    vega: float


class PayoffPoint(BaseModel):
    spot: float
    pnl: float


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
    payoff_curve: List[PayoffPoint]
    disclaimer: str


class PaperOptionDeployResult(BaseModel):
    strategy_name: str
    underlying: str
    legs_deployed: int
    positions: List[Dict]
    net_credit_debit: float
    message: str
