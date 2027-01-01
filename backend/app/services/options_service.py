import asyncio
from datetime import datetime, timezone, timedelta
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.core.database import local_db
from app.schemas.options import (
    FullOptionChainResponse,
    OISnapshotPoint,
    OITrendResponse,
    OptionLegQuote,
    OptionsPayoffRequest,
    OptionsPayoffResponse,
    OptionStrikeRow,
    PayoffLegInput,
    PayoffPoint,
    ResolvedPayoffLeg,
    StrikeBuildupItem,
)
from app.services.market_feed import market_feed
from app.services.upstox_service import upstox_client

logger = logging.getLogger(__name__)

INDEX_SPECS: Dict[str, Dict[str, Any]] = {
    "NIFTY 50": {"step": 50, "lot_size": 75, "base_iv": 13.5, "default_spot": 24150.0, "short": "NIFTY"},
    "BANKNIFTY": {"step": 100, "lot_size": 30, "base_iv": 15.2, "default_spot": 51800.0, "short": "BANKNIFTY"},
    "FINNIFTY": {"step": 50, "lot_size": 65, "base_iv": 14.0, "default_spot": 23900.0, "short": "FINNIFTY"},
    "SENSEX": {"step": 100, "lot_size": 20, "base_iv": 13.8, "default_spot": 79500.0, "short": "SENSEX"},
}


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def black_scholes_greeks(
    spot: float,
    strike: float,
    days_to_expiry: float,
    iv_pct: float,
    option_type: str,
    rate: float = 0.065,
) -> Dict[str, float]:
    """
    Analytical Black-Scholes-Merton price & Greeks (Delta, daily Theta, Gamma, Vega per 1% IV)
    using pure stdlib math for zero extra dependencies.
    """
    t = max(days_to_expiry / 365.0, 1.0 / (365.0 * 24.0))
    sigma = max(iv_pct / 100.0, 0.03)
    sqrt_t = math.sqrt(t)

    d1 = (math.log(max(spot, 1.0) / max(strike, 1.0)) + (rate + 0.5 * sigma * sigma) * t) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    pdf_d1 = _norm_pdf(d1)
    disc = math.exp(-rate * t)

    if option_type == "CE":
        price = spot * _norm_cdf(d1) - strike * disc * _norm_cdf(d2)
        delta = _norm_cdf(d1)
        theta_annual = -(spot * pdf_d1 * sigma) / (2.0 * sqrt_t) - rate * strike * disc * _norm_cdf(d2)
    else:
        price = strike * disc * _norm_cdf(-d2) - spot * _norm_cdf(-d1)
        delta = _norm_cdf(d1) - 1.0
        theta_annual = -(spot * pdf_d1 * sigma) / (2.0 * sqrt_t) + rate * strike * disc * _norm_cdf(-d2)

    gamma = pdf_d1 / (max(spot, 1.0) * sigma * sqrt_t)
    vega = (spot * pdf_d1 * sqrt_t) / 100.0  # per 1% IV move
    theta_daily = theta_annual / 365.0

    return {
        "ltp": round(max(price, 0.5), 2),
        "delta": round(delta, 3),
        "theta": round(theta_daily, 2),
        "gamma": round(gamma, 5),
        "vega": round(vega, 2),
    }


def calculate_max_pain(strikes: List[OptionStrikeRow]) -> float:
    """
    Computes exact Option Max Pain strike: the expiry settlement price that minimizes
    total intrinsic payout owed by option writers across all CE and PE open interest.
    """
    if not strikes:
        return 0.0
    best_strike = strikes[0].strike
    min_payout = float("inf")

    for candidate in strikes:
        s = candidate.strike
        payout = 0.0
        for row in strikes:
            if s > row.strike:
                payout += (s - row.strike) * row.call.oi
            elif s < row.strike:
                payout += (row.strike - s) * row.put.oi
        if payout < min_payout:
            min_payout = payout
            best_strike = s
    return best_strike


class OptionsAnalyticsService:
    """
    Strike-by-strike Live Option Chain, Max Pain, OI Support/Resistance Walls,
    and Multi-Leg F&O Options Payoff & Portfolio Greeks engine.
    Uses live Upstox /v2/option/chain when authenticated; falls back seamlessly
    to a realistic Black-Scholes volatility-smile chain anchored to live spot.
    """

    @staticmethod
    def _next_weekly_expiry_label() -> Tuple[str, float]:
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        # Standard Indian weekly expiry (Thursday = weekday 3)
        days_ahead = (3 - ist_now.weekday()) % 7
        if days_ahead == 0 and ist_now.hour >= 15:
            days_ahead = 7
        exp_date = ist_now + timedelta(days=days_ahead)
        dte = max(float(days_ahead), 1.0)
        return exp_date.strftime("%Y-%m-%d"), dte

    async def get_full_option_chain(
        self,
        underlying: str = "NIFTY 50",
        num_strikes_each_side: int = 10,
    ) -> FullOptionChainResponse:
        if underlying not in INDEX_SPECS:
            underlying = "NIFTY 50"
        spec = INDEX_SPECS[underlying]

        # 1. Try live Upstox full option chain if authenticated & active
        if upstox_client.is_authenticated and market_feed.active_provider == "upstox":
            try:
                raw_rows, expiry_label = await upstox_client.fetch_full_option_chain_raw(underlying)
                if raw_rows:
                    return self.build_chain_from_upstox(underlying, raw_rows, expiry_label, num_strikes_each_side)
            except Exception as exc:
                logger.warning(f"Upstox full option chain fallback for {underlying}: {exc}")

        # 2. High-fidelity Black-Scholes simulated chain anchored to live spot
        tick = await market_feed.get_latest_tick(underlying)
        spot = tick.ltp if tick else spec["default_spot"]
        return self.build_simulated_chain(underlying, spot, num_strikes_each_side)

    def build_chain_from_upstox(
        self,
        underlying: str,
        raw_rows: List[Dict[str, Any]],
        expiry_label: str,
        num_strikes_each_side: int = 10,
    ) -> FullOptionChainResponse:
        spec = INDEX_SPECS[underlying]
        step = spec["step"]
        spot = float(raw_rows[0].get("underlying_spot_price") or spec["default_spot"])
        atm = float(round(spot / step) * step)

        parsed_rows: List[OptionStrikeRow] = []
        for item in raw_rows:
            strike = float(item.get("strike_price") or 0.0)
            if strike <= 0:
                continue
            ce = item.get("call_options") or {}
            pe = item.get("put_options") or {}
            ce_md, ce_g = ce.get("market_data") or {}, ce.get("option_greeks") or {}
            pe_md, pe_g = pe.get("market_data") or {}, pe.get("option_greeks") or {}

            parsed_rows.append(
                OptionStrikeRow(
                    strike=strike,
                    is_atm=(strike == atm),
                    call=OptionLegQuote(
                        ltp=round(float(ce_md.get("ltp") or 0.5), 2),
                        oi=int(ce_md.get("oi") or 0),
                        oi_change=int(ce_md.get("oi", 0) - ce_md.get("prev_oi", ce_md.get("oi", 0))),
                        iv=round(float(ce_g.get("iv") or spec["base_iv"]), 2),
                        delta=round(float(ce_g.get("delta") or 0.0), 3),
                        theta=round(float(ce_g.get("theta") or 0.0), 2),
                        gamma=round(float(ce_g.get("gamma") or 0.0), 5),
                        vega=round(float(ce_g.get("vega") or 0.0), 2),
                        volume=int(ce_md.get("volume") or 0),
                    ),
                    put=OptionLegQuote(
                        ltp=round(float(pe_md.get("ltp") or 0.5), 2),
                        oi=int(pe_md.get("oi") or 0),
                        oi_change=int(pe_md.get("oi", 0) - pe_md.get("prev_oi", pe_md.get("oi", 0))),
                        iv=round(float(pe_g.get("iv") or spec["base_iv"]), 2),
                        delta=round(float(pe_g.get("delta") or 0.0), 3),
                        theta=round(float(pe_g.get("theta") or 0.0), 2),
                        gamma=round(float(pe_g.get("gamma") or 0.0), 5),
                        vega=round(float(pe_g.get("vega") or 0.0), 2),
                        volume=int(pe_md.get("volume") or 0),
                    ),
                )
            )

        parsed_rows.sort(key=lambda r: r.strike)
        # Window around ATM
        atm_idx = min(range(len(parsed_rows)), key=lambda i: abs(parsed_rows[i].strike - atm))
        lo = max(0, atm_idx - num_strikes_each_side)
        hi = min(len(parsed_rows), atm_idx + num_strikes_each_side + 1)
        window = parsed_rows[lo:hi]
        return self._finalize_chain_response(underlying, spot, atm, expiry_label, "upstox", window)

    def build_simulated_chain(
        self,
        underlying: str,
        spot: float,
        num_strikes_each_side: int = 10,
    ) -> FullOptionChainResponse:
        spec = INDEX_SPECS[underlying]
        step = spec["step"]
        atm = float(round(spot / step) * step)
        expiry_label, dte = self._next_weekly_expiry_label()

        rows: List[OptionStrikeRow] = []
        for offset in range(-num_strikes_each_side, num_strikes_each_side + 1):
            strike = atm + offset * step
            moneyness = abs(strike - spot) / max(spot, 1.0)
            # Realistic volatility smile (OTM puts carry higher skew IV in Indian indices)
            skew = 1.4 if strike < spot else 0.7
            iv_ce = round(spec["base_iv"] + (moneyness * 100.0 * 0.45) + (0.2 if offset > 0 else 0.0), 2)
            iv_pe = round(spec["base_iv"] + (moneyness * 100.0 * 0.60 * skew), 2)

            ce_bs = black_scholes_greeks(spot, strike, dte, iv_ce, "CE")
            pe_bs = black_scholes_greeks(spot, strike, dte, iv_pe, "PE")

            # Realistic OI clustering: Call sellers build walls +2..+4 strikes above ATM,
            # Put sellers build support walls -2..-4 strikes below ATM
            ce_dist_from_wall = abs(offset - 3)
            pe_dist_from_wall = abs(offset + 3)
            ce_oi = int(max(120000, 4200000 * math.exp(-0.22 * ce_dist_from_wall * ce_dist_from_wall)))
            pe_oi = int(max(120000, 4650000 * math.exp(-0.20 * pe_dist_from_wall * pe_dist_from_wall)))
            # Boost round-500 psychological strikes
            if int(strike) % (step * 5) == 0:
                ce_oi = int(ce_oi * 1.35)
                pe_oi = int(pe_oi * 1.35)

            rows.append(
                OptionStrikeRow(
                    strike=strike,
                    is_atm=(strike == atm),
                    call=OptionLegQuote(
                        ltp=ce_bs["ltp"],
                        oi=ce_oi,
                        oi_change=int(ce_oi * (0.04 if offset >= 0 else -0.02)),
                        iv=iv_ce,
                        delta=ce_bs["delta"],
                        theta=ce_bs["theta"],
                        gamma=ce_bs["gamma"],
                        vega=ce_bs["vega"],
                        volume=int(ce_oi * 0.45),
                    ),
                    put=OptionLegQuote(
                        ltp=pe_bs["ltp"],
                        oi=pe_oi,
                        oi_change=int(pe_oi * (0.05 if offset <= 0 else -0.02)),
                        iv=iv_pe,
                        delta=pe_bs["delta"],
                        theta=pe_bs["theta"],
                        gamma=pe_bs["gamma"],
                        vega=pe_bs["vega"],
                        volume=int(pe_oi * 0.48),
                    ),
                )
            )

        return self._finalize_chain_response(underlying, spot, atm, expiry_label, "simulated", rows)

    def _finalize_chain_response(
        self,
        underlying: str,
        spot: float,
        atm: float,
        expiry_label: str,
        source: str,
        rows: List[OptionStrikeRow],
    ) -> FullOptionChainResponse:
        spec = INDEX_SPECS[underlying]
        total_ce_oi = sum(r.call.oi for r in rows)
        total_pe_oi = sum(r.put.oi for r in rows)
        pcr = round(total_pe_oi / max(total_ce_oi, 1), 2)
        sentiment = "BULLISH" if pcr > 1.15 else ("BEARISH" if pcr < 0.85 else "NEUTRAL")

        max_pain = calculate_max_pain(rows)

        # Call resistance wall (highest CE OI at/above ATM) & Put support wall (highest PE OI at/below ATM)
        call_candidates = [r for r in rows if r.strike >= atm] or rows
        put_candidates = [r for r in rows if r.strike <= atm] or rows
        call_wall = max(call_candidates, key=lambda r: r.call.oi).strike
        put_wall = max(put_candidates, key=lambda r: r.put.oi).strike

        atm_row = min(rows, key=lambda r: abs(r.strike - atm))
        atm_straddle = round(atm_row.call.ltp + atm_row.put.ltp, 2)
        # Standard market-maker 1-sigma expected expiry move ≈ 0.85 × ATM straddle
        expected_move = round(atm_straddle * 0.85, 2)

        for r in rows:
            r.is_atm = (r.strike == atm_row.strike)
            r.is_max_pain = (r.strike == max_pain)
            r.is_call_wall = (r.strike == call_wall)
            r.is_put_wall = (r.strike == put_wall)

        return FullOptionChainResponse(
            underlying=underlying,
            spot_price=round(spot, 2),
            expiry_label=expiry_label,
            source=source,
            lot_size=spec["lot_size"],
            atm_strike=atm_row.strike,
            atm_straddle_premium=atm_straddle,
            expected_move_pts=expected_move,
            expected_range_low=round(spot - expected_move, 2),
            expected_range_high=round(spot + expected_move, 2),
            pcr=pcr,
            sentiment=sentiment,
            max_pain_strike=max_pain,
            call_resistance_strike=call_wall,
            put_support_strike=put_wall,
            total_ce_oi=total_ce_oi,
            total_pe_oi=total_pe_oi,
            strikes=rows,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )

    # ---------------- Multi-Leg Strategy Payoff Builder ----------------

    def _build_preset_legs(
        self,
        preset: str,
        atm: float,
        step: int,
        lots: int,
    ) -> Tuple[str, List[PayoffLegInput]]:
        if preset == "SHORT_STRADDLE":
            return "ATM Short Straddle", [
                PayoffLegInput(option_type="CE", action="SELL", strike=atm, lots=lots),
                PayoffLegInput(option_type="PE", action="SELL", strike=atm, lots=lots),
            ]
        if preset == "SHORT_STRANGLE":
            return "OTM Short Strangle", [
                PayoffLegInput(option_type="CE", action="SELL", strike=atm + 3 * step, lots=lots),
                PayoffLegInput(option_type="PE", action="SELL", strike=atm - 3 * step, lots=lots),
            ]
        if preset == "IRON_CONDOR":
            return "Iron Condor (Defined Risk)", [
                PayoffLegInput(option_type="CE", action="SELL", strike=atm + 2 * step, lots=lots),
                PayoffLegInput(option_type="CE", action="BUY", strike=atm + 5 * step, lots=lots),
                PayoffLegInput(option_type="PE", action="SELL", strike=atm - 2 * step, lots=lots),
                PayoffLegInput(option_type="PE", action="BUY", strike=atm - 5 * step, lots=lots),
            ]
        if preset == "BULL_CALL_SPREAD":
            return "Bull Call Spread", [
                PayoffLegInput(option_type="CE", action="BUY", strike=atm, lots=lots),
                PayoffLegInput(option_type="CE", action="SELL", strike=atm + 3 * step, lots=lots),
            ]
        if preset == "BEAR_PUT_SPREAD":
            return "Bear Put Spread", [
                PayoffLegInput(option_type="PE", action="BUY", strike=atm, lots=lots),
                PayoffLegInput(option_type="PE", action="SELL", strike=atm - 3 * step, lots=lots),
            ]
        if preset == "CALENDAR_SPREAD":
            return "ATM Call Calendar Spread", [
                PayoffLegInput(option_type="CE", action="SELL", strike=atm, lots=lots, expiry_offset_days=0),
                PayoffLegInput(option_type="CE", action="BUY", strike=atm, lots=lots, expiry_offset_days=7),
            ]
        if preset == "DIAGONAL_SPREAD":
            return "Bullish Call Diagonal Spread", [
                PayoffLegInput(option_type="CE", action="SELL", strike=atm + 2 * step, lots=lots, expiry_offset_days=0),
                PayoffLegInput(option_type="CE", action="BUY", strike=atm, lots=lots, expiry_offset_days=7),
            ]
        return "Custom Multi-Leg Options Strategy", []

    async def compute_payoff(self, req: OptionsPayoffRequest) -> OptionsPayoffResponse:
        underlying = req.underlying if req.underlying in INDEX_SPECS else "NIFTY 50"
        spec = INDEX_SPECS[underlying]
        chain = await self.get_full_option_chain(underlying, num_strikes_each_side=12)
        strike_map = {r.strike: r for r in chain.strikes}
        _, dte = self._next_weekly_expiry_label()

        if req.preset and req.preset != "CUSTOM" and not req.legs:
            strategy_name, raw_legs = self._build_preset_legs(req.preset, chain.atm_strike, spec["step"], req.lots)
        else:
            strategy_name = req.preset.replace("_", " ").title() if req.preset else "Custom Options Strategy"
            raw_legs = req.legs
            if not raw_legs:
                strategy_name, raw_legs = self._build_preset_legs("IRON_CONDOR", chain.atm_strike, spec["step"], req.lots)

        resolved: List[ResolvedPayoffLeg] = []
        lot_size = spec["lot_size"]
        net_credit_debit = 0.0
        net_delta = net_theta = net_gamma = net_vega = 0.0

        for leg in raw_legs:
            row = strike_map.get(leg.strike)
            offset_d = int(leg.expiry_offset_days or 0)
            leg_dte = dte + offset_d

            if row and offset_d == 0:
                q = row.call if leg.option_type == "CE" else row.put
                prem = leg.premium if leg.premium is not None else q.ltp
                leg_iv = q.iv
                delta, theta, gamma, vega = q.delta, q.theta, q.gamma, q.vega
            else:
                base_iv = (row.call.iv if leg.option_type == "CE" else row.put.iv) if row else spec["base_iv"]
                leg_iv = round(base_iv + (0.6 if offset_d > 0 else 0.0), 2)
                bs = black_scholes_greeks(chain.spot_price, leg.strike, leg_dte, leg_iv, leg.option_type)
                prem = leg.premium if leg.premium is not None else bs["ltp"]
                delta, theta, gamma, vega = bs["delta"], bs["theta"], bs["gamma"], bs["vega"]

            qty = leg.lots * lot_size
            sign = 1.0 if leg.action == "BUY" else -1.0
            net_credit_debit += (-sign) * prem * qty
            net_delta += sign * delta * qty
            net_theta += sign * theta * qty
            net_gamma += sign * gamma * qty
            net_vega += sign * vega * qty

            exp_tag = f" (+{offset_d}d)" if offset_d > 0 else ""
            resolved.append(
                ResolvedPayoffLeg(
                    symbol=f"{spec['short']} {int(leg.strike)} {leg.option_type}{exp_tag}",
                    option_type=leg.option_type,
                    action=leg.action,
                    strike=leg.strike,
                    lots=leg.lots,
                    quantity=qty,
                    premium=round(prem, 2),
                    iv=round(float(leg_iv), 2),
                    expiry_offset_days=offset_d,
                    delta=round(delta * sign, 3),
                    theta=round(theta * sign, 2),
                    gamma=round(gamma * sign, 5),
                    vega=round(vega * sign, 2),
                )
            )

        def _leg_value_at(l: ResolvedPayoffLeg, spot_val: float, elapsed_days: float, iv_shift: float) -> float:
            rem_dte = (dte + l.expiry_offset_days) - elapsed_days
            if rem_dte <= 0.02:
                return max(0.0, spot_val - l.strike) if l.option_type == "CE" else max(0.0, l.strike - spot_val)
            adj_iv = max(4.0, l.iv + iv_shift)
            return black_scholes_greeks(spot_val, l.strike, rem_dte, adj_iv, l.option_type)["ltp"]

        def _portfolio_pnl_at(spot_val: float, elapsed_days: float, iv_shift: float) -> float:
            total = 0.0
            for l in resolved:
                val = _leg_value_at(l, spot_val, elapsed_days, iv_shift)
                if l.action == "BUY":
                    total += (val - l.premium) * l.quantity
                else:
                    total += (l.premium - val) * l.quantity
            return round(total, 2)

        def _expiry_pnl(spot_at_exp: float) -> float:
            # Evaluate at near-week expiry (far-expiry legs retain remaining Black-Scholes time value!)
            return _portfolio_pnl_at(spot_at_exp, elapsed_days=dte, iv_shift=0.0)

        # Clamped T+N target day evaluation (0 = T+0 live curve, up to near-week expiry)
        clamped_days_fwd = min(float(req.days_forward), dte)
        iv_shift = float(req.iv_shift_pct)
        spot_shift = float(req.spot_shift_pct)
        simulated_spot = round(chain.spot_price * (1.0 + spot_shift / 100.0), 2)
        simulated_mtm_pnl = _portfolio_pnl_at(simulated_spot, elapsed_days=clamped_days_fwd, iv_shift=iv_shift)

        # Sample both Expiry curve AND T+N What-If curve ±6% around spot
        low_spot = round(chain.spot_price * 0.94, 2)
        high_spot = round(chain.spot_price * 1.06, 2)
        points: List[PayoffPoint] = []
        target_points: List[PayoffPoint] = []
        n_pts = 81
        for i in range(n_pts):
            s = round(low_spot + (high_spot - low_spot) * (i / (n_pts - 1)), 2)
            exp_p = _expiry_pnl(s)
            tgt_p = _portfolio_pnl_at(s, elapsed_days=clamped_days_fwd, iv_shift=iv_shift)
            points.append(PayoffPoint(spot=s, pnl=exp_p, target_pnl=tgt_p))
            target_points.append(PayoffPoint(spot=s, pnl=tgt_p, target_pnl=tgt_p))

        # Detect uncapped tails by evaluating asymptotic slopes at far right & spot=0
        net_ce_qty = sum(l.quantity * (1 if l.action == "BUY" else -1) for l in resolved if l.option_type == "CE")
        has_far_expiry = any(l.expiry_offset_days > 0 for l in resolved)
        unlimited_profit = (net_ce_qty > 0) and not has_far_expiry
        unlimited_loss = (net_ce_qty < 0) and not has_far_expiry

        # Evaluate critical points (all strikes + endpoints + grid)
        critical_spots = sorted({0.0, low_spot, high_spot, chain.spot_price} | {l.strike for l in resolved})
        crit_pnls = [_expiry_pnl(s) for s in critical_spots] + [pt.pnl for pt in points]

        max_profit: Optional[float] = None if unlimited_profit else round(max(crit_pnls), 2)
        max_loss: Optional[float] = None if unlimited_loss else round(min(crit_pnls), 2)

        max_profit_label = "Unlimited" if unlimited_profit else f"₹{max_profit:,.2f}"
        max_loss_label = "Unlimited" if unlimited_loss else f"₹{abs(max_loss):,.2f}"

        # Exact linear-interpolated breakevens across grid
        breakevens: List[float] = []
        for i in range(1, len(points)):
            p0, p1 = points[i - 1], points[i]
            if p0.pnl == 0:
                breakevens.append(round(p0.spot, 1))
            elif (p0.pnl < 0 < p1.pnl) or (p0.pnl > 0 > p1.pnl):
                ratio = abs(p0.pnl) / (abs(p0.pnl) + abs(p1.pnl))
                be = round(p0.spot + ratio * (p1.spot - p0.spot), 1)
                if not breakevens or abs(be - breakevens[-1]) > 1.0:
                    breakevens.append(be)

        # Estimate Probability of Profit (Gaussian integration weighted around expected move)
        sigma_pts = max(chain.expected_move_pts, chain.spot_price * 0.01)
        prob_profit = 0.0
        total_w = 0.0
        for pt in points:
            z = (pt.spot - chain.spot_price) / sigma_pts
            w = math.exp(-0.5 * z * z)
            total_w += w
            if pt.pnl > 0:
                prob_profit += w
        pop_pct = round((prob_profit / max(total_w, 1e-9)) * 100.0, 1)

        # Realistic Indian SPAN + Exposure margin estimate
        short_legs = [l for l in resolved if l.action == "SELL"]
        buy_cost = sum(l.premium * l.quantity for l in resolved if l.action == "BUY")
        if not short_legs:
            est_margin = round(buy_cost, 2)
        elif not unlimited_loss and max_loss is not None:
            est_margin = round(max(abs(max_loss) * 1.25, 35000.0 * req.lots), 2)
        else:
            est_margin = round(sum(chain.spot_price * l.quantity * 0.12 for l in short_legs), 2)

        return OptionsPayoffResponse(
            underlying=underlying,
            strategy_name=strategy_name,
            spot_price=chain.spot_price,
            lot_size=lot_size,
            legs=resolved,
            net_credit_debit=round(net_credit_debit, 2),
            max_profit=max_profit,
            max_loss=max_loss,
            max_profit_label=max_profit_label,
            max_loss_label=max_loss_label,
            breakevens=breakevens,
            probability_of_profit_pct=pop_pct,
            net_delta=round(net_delta, 2),
            net_theta=round(net_theta, 2),
            net_gamma=round(net_gamma, 4),
            net_vega=round(net_vega, 2),
            estimated_margin_inr=est_margin,
            days_to_expiry=round(dte, 1),
            days_forward=round(clamped_days_fwd, 2),
            iv_shift_pct=round(iv_shift, 1),
            spot_shift_pct=round(spot_shift, 1),
            simulated_spot=simulated_spot,
            simulated_mtm_pnl=simulated_mtm_pnl,
            payoff_curve=points,
            target_date_curve=target_points,
            disclaimer=(
                f"{settings.SEBI_DISCLAIMER_TEXT} "
                "Payoff diagrams, T+N simulations, and Greeks are mathematical estimates for educational paper-testing only."
            ),
        )

    # ---------------- Intraday OI & PCR Build-Up Tracker (Phase P11) ----------------

    async def record_oi_snapshot(self, underlying: str = "NIFTY 50") -> OISnapshotPoint:
        """Captures and persists a live Option Chain OI/PCR snapshot into local SQLite."""
        u = underlying if underlying in INDEX_SPECS else "NIFTY 50"
        chain = await self.get_full_option_chain(u, num_strikes_each_side=10)
        atm_row = min(chain.strikes, key=lambda r: abs(r.strike - chain.atm_strike))
        atm_iv = round((atm_row.call.iv + atm_row.put.iv) / 2.0, 2)
        now_iso = datetime.now(timezone.utc).isoformat()
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))

        snap = {
            "underlying": u,
            "spot_price": chain.spot_price,
            "total_ce_oi": chain.total_ce_oi,
            "total_pe_oi": chain.total_pe_oi,
            "pcr": chain.pcr,
            "atm_iv": atm_iv,
            "max_pain_strike": chain.max_pain_strike,
            "call_wall": chain.call_resistance_strike,
            "put_wall": chain.put_support_strike,
            "captured_at": now_iso,
        }
        local_db.insert_oi_snapshot(snap)
        return OISnapshotPoint(time_label=ist_now.strftime("%H:%M"), **snap)

    async def get_oi_trend(self, underlying: str = "NIFTY 50", limit: int = 36) -> OITrendResponse:
        """
        Returns intraday Call OI vs Put OI & PCR time-series from SQLite plus strike-level
        build-up classification (Long Buildup, Short Buildup, Short Covering, Long Unwinding).
        """
        u = underlying if underlying in INDEX_SPECS else "NIFTY 50"
        chain = await self.get_full_option_chain(u, num_strikes_each_side=8)
        rows = local_db.load_oi_snapshots(u, limit=limit)

        # Ensure at least one live point is captured
        if not rows:
            await self.record_oi_snapshot(u)
            rows = local_db.load_oi_snapshots(u, limit=limit)

        ist_tz = timezone(timedelta(hours=5, minutes=30))
        snapshots: List[OISnapshotPoint] = []

        # If fewer than 6 live points exist (e.g. fresh morning boot), anchor a smooth
        # synthetic intraday history ramp leading cleanly into the live DB snapshots.
        if len(rows) < 6:
            latest = rows[-1]
            now_ist = datetime.now(ist_tz)
            for step_back in range(5, 0, -1):
                t_dt = now_ist - timedelta(minutes=step_back * 15)
                ce_prev = int(latest["total_ce_oi"] * (1.0 - step_back * 0.018))
                pe_prev = int(latest["total_pe_oi"] * (1.0 - step_back * 0.021))
                pcr_prev = round(pe_prev / max(ce_prev, 1), 2)
                snapshots.append(
                    OISnapshotPoint(
                        captured_at=t_dt.astimezone(timezone.utc).isoformat(),
                        time_label=t_dt.strftime("%H:%M"),
                        spot_price=round(latest["spot_price"] * (1.0 - step_back * 0.0004), 2),
                        total_ce_oi=ce_prev,
                        total_pe_oi=pe_prev,
                        pcr=pcr_prev,
                        atm_iv=round(latest["atm_iv"] + step_back * 0.08, 2),
                        max_pain_strike=latest["max_pain_strike"],
                        call_wall=latest["call_wall"],
                        put_wall=latest["put_wall"],
                    )
                )

        for r in rows:
            try:
                dt = datetime.fromisoformat(str(r["captured_at"]).replace("Z", "+00:00")).astimezone(ist_tz)
                t_lbl = dt.strftime("%H:%M")
            except Exception:
                t_lbl = str(r["captured_at"])[11:16]
            snapshots.append(OISnapshotPoint(time_label=t_lbl, **r))

        first_s = snapshots[0]
        last_s = snapshots[-1]
        pcr_delta = round(last_s.pcr - first_s.pcr, 2)
        ce_delta = last_s.total_ce_oi - first_s.total_ce_oi
        pe_delta = last_s.total_pe_oi - first_s.total_pe_oi

        if pcr_delta >= 0.04 and pe_delta > ce_delta:
            dominant = "BULLISH_PUT_WRITING"
        elif pcr_delta <= -0.04 and ce_delta > pe_delta:
            dominant = "BEARISH_CALL_WRITING"
        elif ce_delta < 0 and last_s.spot_price > first_s.spot_price:
            dominant = "SHORT_COVERING_RALLY"
        else:
            dominant = "RANGEBOUND_WRITING"

        # Classify near-ATM strike build-up (Call & Put OI Change vs Moneyness)
        buildups: List[StrikeBuildupItem] = []
        near_atm = sorted(chain.strikes, key=lambda s: abs(s.strike - chain.atm_strike))[:6]
        near_atm.sort(key=lambda s: s.strike)
        for row in near_atm:
            for opt_type, leg_q in (("CE", row.call), ("PE", row.put)):
                is_rising_price = (opt_type == "CE" and chain.spot_price >= row.strike) or (
                    opt_type == "PE" and chain.spot_price <= row.strike
                )
                if leg_q.oi_change >= 0:
                    b_type = "LONG_BUILDUP" if is_rising_price else "SHORT_BUILDUP"
                else:
                    b_type = "SHORT_COVERING" if is_rising_price else "LONG_UNWINDING"
                buildups.append(
                    StrikeBuildupItem(
                        strike=row.strike,
                        option_type=opt_type,
                        ltp=leg_q.ltp,
                        oi=leg_q.oi,
                        oi_change=leg_q.oi_change,
                        buildup=b_type,
                    )
                )

        return OITrendResponse(
            underlying=u,
            current_pcr=last_s.pcr,
            pcr_delta=pcr_delta,
            ce_oi_delta=ce_delta,
            pe_oi_delta=pe_delta,
            dominant_signal=dominant,
            snapshots=snapshots,
            strike_buildups=buildups,
        )


class OISnapshotScheduler:
    """Periodic 5-minute background OI snapshot logger during runtime."""

    def __init__(self, interval_seconds: int = 300):
        self.interval_seconds = interval_seconds
        self._running = False
        self._task: Optional[asyncio.Task] = None

    async def start(self):
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("Intraday OI Snapshot Scheduler started.")

    async def stop(self):
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self):
        try:
            while self._running:
                await asyncio.sleep(self.interval_seconds)
                for u in ("NIFTY 50", "BANKNIFTY"):
                    try:
                        await options_service.record_oi_snapshot(u)
                    except Exception as exc:
                        logger.debug(f"Periodic OI snapshot skipped for {u}: {exc}")
        except asyncio.CancelledError:
            pass


options_service = OptionsAnalyticsService()
oi_snapshot_scheduler = OISnapshotScheduler()
