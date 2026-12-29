from datetime import datetime, timezone, timedelta
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from app.core.config import settings
from app.schemas.options import (
    FullOptionChainResponse,
    OptionLegQuote,
    OptionsPayoffRequest,
    OptionsPayoffResponse,
    OptionStrikeRow,
    PayoffLegInput,
    PayoffPoint,
    ResolvedPayoffLeg,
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
            if row:
                q = row.call if leg.option_type == "CE" else row.put
                prem = leg.premium if leg.premium is not None else q.ltp
                delta, theta, gamma, vega = q.delta, q.theta, q.gamma, q.vega
            else:
                bs = black_scholes_greeks(chain.spot_price, leg.strike, dte, spec["base_iv"], leg.option_type)
                prem = leg.premium if leg.premium is not None else bs["ltp"]
                delta, theta, gamma, vega = bs["delta"], bs["theta"], bs["gamma"], bs["vega"]

            qty = leg.lots * lot_size
            sign = 1.0 if leg.action == "BUY" else -1.0
            # Net credit (+ when selling, - when buying)
            net_credit_debit += (-sign) * prem * qty
            net_delta += sign * delta * qty
            net_theta += sign * theta * qty
            net_gamma += sign * gamma * qty
            net_vega += sign * vega * qty

            resolved.append(
                ResolvedPayoffLeg(
                    symbol=f"{spec['short']} {int(leg.strike)} {leg.option_type}",
                    option_type=leg.option_type,
                    action=leg.action,
                    strike=leg.strike,
                    lots=leg.lots,
                    quantity=qty,
                    premium=round(prem, 2),
                    delta=round(delta * sign, 3),
                    theta=round(theta * sign, 2),
                    gamma=round(gamma * sign, 5),
                    vega=round(vega * sign, 2),
                )
            )

        def _expiry_pnl(spot_at_exp: float) -> float:
            total = 0.0
            for l in resolved:
                intrinsic = max(0.0, spot_at_exp - l.strike) if l.option_type == "CE" else max(0.0, l.strike - spot_at_exp)
                if l.action == "BUY":
                    total += (intrinsic - l.premium) * l.quantity
                else:
                    total += (l.premium - intrinsic) * l.quantity
            return round(total, 2)

        # Sample payoff curve ±6% around spot
        low_spot = round(chain.spot_price * 0.94, 2)
        high_spot = round(chain.spot_price * 1.06, 2)
        points: List[PayoffPoint] = []
        n_pts = 81
        for i in range(n_pts):
            s = round(low_spot + (high_spot - low_spot) * (i / (n_pts - 1)), 2)
            points.append(PayoffPoint(spot=s, pnl=_expiry_pnl(s)))

        # Detect uncapped tails by evaluating asymptotic slopes at far right & spot=0
        net_ce_qty = sum(l.quantity * (1 if l.action == "BUY" else -1) for l in resolved if l.option_type == "CE")
        unlimited_profit = net_ce_qty > 0
        unlimited_loss = net_ce_qty < 0

        # Evaluate critical points (all strikes + endpoints + 0)
        critical_spots = sorted({0.0, low_spot, high_spot, chain.spot_price} | {l.strike for l in resolved})
        crit_pnls = [_expiry_pnl(s) for s in critical_spots]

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
            payoff_curve=points,
            disclaimer=(
                f"{settings.SEBI_DISCLAIMER_TEXT} "
                "Payoff diagrams and Greeks are mathematical expiry estimates for educational paper-testing only."
            ),
        )


options_service = OptionsAnalyticsService()
