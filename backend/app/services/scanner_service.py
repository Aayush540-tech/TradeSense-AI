from datetime import datetime, timezone, timedelta
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from google.genai import types

from app.core.config import settings
from app.core.database import local_db
from app.core.guardrails import MANDATORY_SYSTEM_PROMPT
from app.schemas.scanner import (
    LiveScannerResponse,
    MorningBriefRequest,
    MorningBriefResponse,
    PivotLevels,
    ScannerSetupHit,
    ScannerSymbolRow,
)
from app.services.gemini_service import gemini_service
from app.services.market_feed import market_feed
from app.services.options_service import INDEX_SPECS, options_service
from app.services.paper_trading_service import DEFAULT_PRICES, paper_engine
from app.services.strategy_compiler import compute_dataframe_indicators
from app.services.upstox_service import upstox_client

logger = logging.getLogger(__name__)

IST_TZ = timezone(timedelta(hours=5, minutes=30))
CORE_INDICES = ["NIFTY 50", "BANKNIFTY", "FINNIFTY", "SENSEX"]


def calculate_cpr_and_pivots(
    symbol: str,
    pdh: float,
    pdl: float,
    pdc: float,
    spot_price: float,
    today_open: Optional[float] = None,
    data_source: str = "simulated",
) -> PivotLevels:
    """
    Computes textbook Central Pivot Range (TC, Pivot, BC), CPR width classification
    (NARROW <0.25%, AVERAGE 0.25-0.55%, WIDE >0.55%), classic Floor Pivots (R1-R3, S1-S3),
    and Opening Gap % from Previous Day High / Low / Close.
    """
    pdh = float(pdh)
    pdl = float(pdl)
    pdc = float(pdc)
    if pdh < pdl:
        pdh, pdl = pdl, pdh
    if pdh == pdl:
        pdh = round(pdl * 1.004, 2)

    pivot = (pdh + pdl + pdc) / 3.0
    bc_raw = (pdh + pdl) / 2.0
    tc_raw = (2.0 * pivot) - bc_raw
    cpr_top = max(tc_raw, bc_raw)
    cpr_bottom = min(tc_raw, bc_raw)
    cpr_width_pct = ((cpr_top - cpr_bottom) / max(pivot, 0.01)) * 100.0

    if cpr_width_pct < 0.25:
        cpr_type = "NARROW"
    elif cpr_width_pct <= 0.55:
        cpr_type = "AVERAGE"
    else:
        cpr_type = "WIDE"

    day_range = pdh - pdl
    r1 = (2.0 * pivot) - pdl
    r2 = pivot + day_range
    r3 = pdh + 2.0 * (pivot - pdl)
    s1 = (2.0 * pivot) - pdh
    s2 = pivot - day_range
    s3 = pdl - 2.0 * (pdh - pivot)

    open_ref = float(today_open) if today_open is not None else float(spot_price)
    gap_pct = ((open_ref - pdc) / max(pdc, 0.01)) * 100.0
    if gap_pct > 0.25:
        gap_type = "GAP_UP"
    elif gap_pct < -0.25:
        gap_type = "GAP_DOWN"
    else:
        gap_type = "FLAT"

    return PivotLevels(
        symbol=symbol,
        spot_price=round(float(spot_price), 2),
        pdh=round(pdh, 2),
        pdl=round(pdl, 2),
        pdc=round(pdc, 2),
        pivot=round(pivot, 2),
        cpr_top=round(cpr_top, 2),
        cpr_bottom=round(cpr_bottom, 2),
        cpr_width_pct=round(cpr_width_pct, 3),
        cpr_type=cpr_type,
        r1=round(r1, 2),
        r2=round(r2, 2),
        r3=round(r3, 2),
        s1=round(s1, 2),
        s2=round(s2, 2),
        s3=round(s3, 2),
        gap_pct=round(gap_pct, 2),
        gap_type=gap_type,
        data_source="upstox" if data_source == "upstox" else "simulated",
    )


class ScannerAndBriefService:
    """
    Phase P10 Pre-Market Morning Brief (CPR, Floor Pivots, OI Walls, AI Gameplan)
    and Live Multi-Symbol NSE Technical Setup Scanner.
    """

    @staticmethod
    def _normalize_symbol(symbol: str) -> str:
        s = (symbol or "NIFTY 50").strip()
        if s.upper() in ("NIFTY", "NIFTY50"):
            return "NIFTY 50"
        return s.upper()

    async def compute_pivots(self, symbol: str = "NIFTY 50") -> PivotLevels:
        sym = self._normalize_symbol(symbol)
        tick = await market_feed.get_latest_tick(sym)
        spot = tick.ltp if tick else paper_engine.latest_prices.get(sym, DEFAULT_PRICES.get(sym, 24150.0))
        today_open = tick.open if tick else spot

        # 1. Try real previous-day OHLC from Upstox when authenticated
        if upstox_client.is_authenticated:
            try:
                hist = await upstox_client.fetch_historical_candles(symbol=sym, interval="30minute", days=5)
                if hist:
                    by_day: Dict[str, List[dict]] = {}
                    for c in hist:
                        day_key = str(c["timestamp"])[:10]
                        by_day.setdefault(day_key, []).append(c)
                    today_ist = datetime.now(IST_TZ).strftime("%Y-%m-%d")
                    prior_days = sorted(d for d in by_day.keys() if d < today_ist)
                    target_day = prior_days[-1] if prior_days else sorted(by_day.keys())[-1]
                    bars = by_day[target_day]
                    pdh = max(b["high"] for b in bars)
                    pdl = min(b["low"] for b in bars)
                    pdc = bars[-1]["close"]
                    return calculate_cpr_and_pivots(
                        symbol=sym,
                        pdh=pdh,
                        pdl=pdl,
                        pdc=pdc,
                        spot_price=spot,
                        today_open=today_open,
                        data_source="upstox",
                    )
            except Exception as exc:
                logger.debug(f"Upstox prior-day pivot fallback for {sym}: {exc}")

        # 2. Deterministic realistic prior-day OHLC anchored to live prev_close & rolling volatility
        pdc = tick.close if tick and tick.close > 0 else round(spot * 0.998, 2)
        series = paper_engine.candle_agg.get_candle_series(sym, 60, ref_price=float(spot), limit=90)
        if len(series) >= 20:
            recent_hi = max(b["high"] for b in series[:-10])
            recent_lo = min(b["low"] for b in series[:-10])
            half_band = max((recent_hi - recent_lo) * 0.65, pdc * 0.0042)
        else:
            half_band = pdc * 0.0055

        # Slight realistic asymmetry so TC != BC and CPR width reflects session shape
        pdh = round(max(pdc + half_band * 1.12, pdc * 1.003), 2)
        pdl = round(min(pdc - half_band * 0.88, pdc * 0.997), 2)

        return calculate_cpr_and_pivots(
            symbol=sym,
            pdh=pdh,
            pdl=pdl,
            pdc=pdc,
            spot_price=spot,
            today_open=today_open,
            data_source="simulated",
        )

    def _build_deterministic_gameplan(
        self,
        pivots: PivotLevels,
        max_pain: Optional[float],
        call_wall: Optional[float],
        put_wall: Optional[float],
        pcr: Optional[float],
        language: str,
    ) -> Tuple[str, str, List[str], List[str], str]:
        sym = pivots.symbol
        if pivots.spot_price > pivots.cpr_top and (pcr is None or pcr >= 1.0):
            bias = "BULLISH"
        elif pivots.spot_price < pivots.cpr_bottom and (pcr is None or pcr <= 1.0):
            bias = "BEARISH"
        elif pivots.cpr_type == "NARROW":
            bias = "VOLATILE"
        else:
            bias = "NEUTRAL"

        if pivots.cpr_type == "NARROW":
            cpr_note = f"Narrow CPR ({pivots.cpr_width_pct:.2f}% width: {pivots.cpr_bottom:,.1f}–{pivots.cpr_top:,.1f}) signals a high-probability trending breakout session."
        elif pivots.cpr_type == "WIDE":
            cpr_note = f"Wide CPR ({pivots.cpr_width_pct:.2f}% width: {pivots.cpr_bottom:,.1f}–{pivots.cpr_top:,.1f}) favors rangebound mean-reversion and patience near extremes."
        else:
            cpr_note = f"Balanced CPR ({pivots.cpr_width_pct:.2f}% width: {pivots.cpr_bottom:,.1f}–{pivots.cpr_top:,.1f}) — let the first 15-min Opening Range confirm direction."

        oi_note = (
            f"Option Chain anchors: Call Wall at {call_wall:,.0f}, Put Wall at {put_wall:,.0f}, Max Pain at {max_pain:,.0f} (PCR {pcr:.2f})."
            if call_wall and put_wall and max_pain and pcr is not None
            else f"Key equity levels: PDH {pivots.pdh:,.2f} (upside trigger) vs PDL {pivots.pdl:,.2f} (downside trigger)."
        )

        gap_note = (
            f"Opening {pivots.gap_type.replace('_', ' ')} ({pivots.gap_pct:+.2f}%) vs PDC {pivots.pdc:,.2f}: watch for either an Opening Range continuation or VWAP gap-fill retest."
        )

        headline = f"{sym} Pre-Market: {pivots.cpr_type.title()} CPR ({pivots.cpr_width_pct:.2f}%) · {bias} Structural Lean"
        bullets = [cpr_note, oi_note, gap_note]
        watch_levels = [
            f"R1 {pivots.r1:,.1f} · PDH {pivots.pdh:,.1f}",
            f"CPR {pivots.cpr_bottom:,.1f} – {pivots.pivot:,.1f} – {pivots.cpr_top:,.1f}",
            f"PDL {pivots.pdl:,.1f} · S1 {pivots.s1:,.1f}",
        ]
        risk_rem = "Wait for the 09:15–09:30 IST opening volatility to settle; size every trade strictly within your daily drawdown shield."

        if language == "hi":
            headline = f"{sym} प्री-मार्केट: {pivots.cpr_type} CPR ({pivots.cpr_width_pct:.2f}%) · {bias} झुकाव"
            risk_rem = "09:15–09:30 IST के शुरुआती उतार-चढ़ाव के शांत होने का इंतज़ार करें और अपने दैनिक ड्रॉडाउन नियम का पालन करें।"
        elif language == "gu":
            headline = f"{sym} પ્રી-માર્કેટ: {pivots.cpr_type} CPR ({pivots.cpr_width_pct:.2f}%) · {bias} વલણ"
            risk_rem = "09:15–09:30 IST ની શરૂઆતની વોલેટિલિટી શાંત થાય પછી જ શિસ્તબદ્ધ રિસ્ક સાઈઝિંગ સાથે ટ્રેડ કરો."
        elif language == "mr":
            headline = f"{sym} प्री-मार्केट: {pivots.cpr_type} CPR ({pivots.cpr_width_pct:.2f}%) · {bias} कल"
            risk_rem = "09:15–09:30 IST च्या सुरुवातीच्या अस्थिरतेनंतरच जोखीम मर्यादेत ट्रेड करा."

        return bias, headline, bullets, watch_levels, risk_rem

    async def generate_morning_brief(self, req: MorningBriefRequest) -> MorningBriefResponse:
        sym = self._normalize_symbol(req.symbol)
        trade_date = datetime.now(IST_TZ).strftime("%Y-%m-%d")

        # Return today's cached brief from SQLite if language matches and not forcing refresh
        if not req.force_refresh:
            cached_row = local_db.load_morning_brief(trade_date, sym)
            if cached_row:
                try:
                    saved = json.loads(cached_row["payload_json"])
                    if saved.get("language") == req.language:
                        saved["cached"] = True
                        return MorningBriefResponse(**saved)
                except Exception:
                    pass

        pivots = await self.compute_pivots(sym)
        max_pain = call_wall = put_wall = atm_straddle = pcr = None
        if sym in INDEX_SPECS:
            try:
                chain = await options_service.get_full_option_chain(underlying=sym, num_strikes_each_side=8)
                max_pain = chain.max_pain_strike
                call_wall = chain.call_resistance_strike
                put_wall = chain.put_support_strike
                atm_straddle = chain.atm_straddle_premium
                pcr = chain.pcr
            except Exception as exc:
                logger.debug(f"Morning brief option chain lookup skipped for {sym}: {exc}")

        bias, headline, bullets, watch_levels, risk_rem = self._build_deterministic_gameplan(
            pivots=pivots,
            max_pain=max_pain,
            call_wall=call_wall,
            put_wall=put_wall,
            pcr=pcr,
            language=req.language,
        )
        model_used = "quant-cpr-engine"

        # Enrich gameplan with live Gemini if API key is active
        if gemini_service.is_live and gemini_service.client is not None:
            lang_map = {"en": "English", "hi": "Hindi", "gu": "Gujarati", "mr": "Marathi"}
            prompt = f"""
Create a concise, SEBI-compliant educational Pre-Market Morning Brief for {sym} in {lang_map.get(req.language, 'English')}.
Do NOT give direct buy/sell recommendations or price targets. Focus strictly on structural levels, volatility, and risk discipline.

Market Levels:
- Spot: {pivots.spot_price}, PDH: {pivots.pdh}, PDL: {pivots.pdl}, PDC: {pivots.pdc}
- CPR: {pivots.cpr_bottom} to {pivots.cpr_top} (Pivot {pivots.pivot}, Width {pivots.cpr_width_pct}% -> {pivots.cpr_type})
- Floor Pivots: R1 {pivots.r1}, R2 {pivots.r2}, S1 {pivots.s1}, S2 {pivots.s2}
- Gap: {pivots.gap_pct:+.2f}% ({pivots.gap_type})
- Option Chain Walls: Call Wall {call_wall}, Put Wall {put_wall}, Max Pain {max_pain}, PCR {pcr}

Respond ONLY in valid JSON with keys:
- "headline" (string, <= 100 chars)
- "gameplan_bullets" (array of exactly 3 concise actionable analytical points)
- "risk_reminder" (string, 1 sentence on discipline/sizing)
"""
            try:
                resp = gemini_service.client.models.generate_content(
                    model=settings.GEMINI_CHAT_MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=MANDATORY_SYSTEM_PROMPT,
                        temperature=0.25,
                        response_mime_type="application/json",
                    ),
                )
                parsed = json.loads(resp.text)
                if parsed.get("headline"):
                    headline = str(parsed["headline"])[:140]
                if isinstance(parsed.get("gameplan_bullets"), list) and len(parsed["gameplan_bullets"]) >= 2:
                    bullets = [str(b) for b in parsed["gameplan_bullets"][:4]]
                if parsed.get("risk_reminder"):
                    risk_rem = str(parsed["risk_reminder"])
                model_used = settings.GEMINI_CHAT_MODEL
            except Exception as exc:
                logger.warning(f"Gemini morning brief fallback: {exc}")

        now_iso = datetime.now(timezone.utc).isoformat()
        brief = MorningBriefResponse(
            trade_date=trade_date,
            symbol=sym,
            pivots=pivots,
            max_pain_strike=max_pain,
            call_resistance_strike=call_wall,
            put_support_strike=put_wall,
            atm_straddle_premium=atm_straddle,
            pcr=pcr,
            bias=bias,
            headline=headline,
            gameplan_bullets=bullets,
            key_watch_levels=watch_levels,
            risk_reminder=risk_rem,
            language=req.language,
            model=model_used,
            cached=False,
            disclaimer=settings.SEBI_DISCLAIMER_TEXT,
            generated_at=now_iso,
        )
        local_db.upsert_morning_brief(trade_date, sym, brief.model_dump_json(), now_iso)
        return brief

    async def scan_live_markets(
        self,
        timeframe_seconds: int = 60,
        bias_filter: str = "ALL",
    ) -> LiveScannerResponse:
        """
        Scans all core NSE indices + user's Custom NSE Watchlist simultaneously for
        ORB Breakout, VWAP Reclaim/Rejection, SuperTrend Bias, Narrow CPR Breakout,
        RSI Extremes, and Volume/Range Surges.
        """
        import pandas as pd

        watchlist_rows = local_db.load_watchlist()
        watchlist_set = {w["symbol"] for w in watchlist_rows}
        symbols = list(CORE_INDICES) + [w["symbol"] for w in watchlist_rows if w["symbol"] not in CORE_INDICES]

        scanned_rows: List[ScannerSymbolRow] = []

        for sym in symbols:
            tick = await market_feed.get_latest_tick(sym)
            ref_price = tick.ltp if tick else paper_engine.latest_prices.get(sym, DEFAULT_PRICES.get(sym, 1000.0))
            chg_pct = tick.change_percent if tick else 0.0

            series = paper_engine.candle_agg.get_candle_series(sym, timeframe_seconds, ref_price=float(ref_price), limit=90)
            if len(series) < 20:
                continue

            df = pd.DataFrame(series)
            df["volume"] = 100.0
            enriched = compute_dataframe_indicators(df)
            last = enriched.iloc[-1]
            prev = enriched.iloc[-2]

            ltp = round(float(last["close"]), 2)
            vwap = round(float(last["vwap"]), 2)
            rsi_14 = round(float(last["rsi_14"]), 1)
            ema_20 = float(last["ema_20"])
            ema_50 = float(last["ema_50"])
            atr_14 = max(float(last["atr_14"]), ltp * 0.0005)
            st_dir = float(last["supertrend_dir"])
            prev_st_dir = float(prev["supertrend_dir"])
            bb_upper = float(last["bb_upper"])
            bb_lower = float(last["bb_lower"])

            # Opening Range (first 15 bars of the active rolling window)
            orb_window = enriched.iloc[:15]
            orb_high = round(float(orb_window["high"].max()), 2)
            orb_low = round(float(orb_window["low"].min()), 2)

            pivots = await self.compute_pivots(sym)
            if ltp > pivots.cpr_top:
                cpr_pos = "ABOVE_CPR"
            elif ltp < pivots.cpr_bottom:
                cpr_pos = "BELOW_CPR"
            else:
                cpr_pos = "INSIDE_CPR"

            setups: List[ScannerSetupHit] = []
            bull_score = 0
            bear_score = 0

            # 1. Opening Range Breakout (ORB)
            if ltp > orb_high:
                setups.append(ScannerSetupHit(
                    code="ORB_BREAKOUT_BULL",
                    label="ORB High Breakout",
                    direction="BULLISH",
                    detail=f"Trading above 15-bar ORB High ({orb_high:,.2f})",
                    weight=26,
                ))
                bull_score += 26
            elif ltp < orb_low:
                setups.append(ScannerSetupHit(
                    code="ORB_BREAKOUT_BEAR",
                    label="ORB Low Breakdown",
                    direction="BEARISH",
                    detail=f"Trading below 15-bar ORB Low ({orb_low:,.2f})",
                    weight=26,
                ))
                bear_score += 26

            # 2. VWAP Reclaim / Rejection
            if ltp > vwap and float(prev["close"]) <= float(prev["vwap"]):
                setups.append(ScannerSetupHit(
                    code="VWAP_RECLAIM",
                    label="VWAP Reclaim",
                    direction="BULLISH",
                    detail=f"Fresh cross above VWAP ({vwap:,.2f})",
                    weight=24,
                ))
                bull_score += 24
            elif ltp < vwap and float(prev["close"]) >= float(prev["vwap"]):
                setups.append(ScannerSetupHit(
                    code="VWAP_REJECTION",
                    label="VWAP Rejection",
                    direction="BEARISH",
                    detail=f"Fresh breakdown below VWAP ({vwap:,.2f})",
                    weight=24,
                ))
                bear_score += 24
            elif ltp > vwap and ema_20 > ema_50:
                setups.append(ScannerSetupHit(
                    code="VWAP_TREND_BULL",
                    label="Above VWAP + EMA20>50",
                    direction="BULLISH",
                    detail=f"Trend alignment above VWAP ({vwap:,.2f})",
                    weight=16,
                ))
                bull_score += 16
            elif ltp < vwap and ema_20 < ema_50:
                setups.append(ScannerSetupHit(
                    code="VWAP_TREND_BEAR",
                    label="Below VWAP + EMA20<50",
                    direction="BEARISH",
                    detail=f"Bearish alignment below VWAP ({vwap:,.2f})",
                    weight=16,
                ))
                bear_score += 16

            # 3. SuperTrend Flip / Momentum
            if st_dir > 0 and prev_st_dir < 0:
                setups.append(ScannerSetupHit(
                    code="SUPERTREND_FLIP_BULL",
                    label="SuperTrend Bull Flip",
                    direction="BULLISH",
                    detail="Fresh SuperTrend(10,3) bullish reversal",
                    weight=25,
                ))
                bull_score += 25
            elif st_dir < 0 and prev_st_dir > 0:
                setups.append(ScannerSetupHit(
                    code="SUPERTREND_FLIP_BEAR",
                    label="SuperTrend Bear Flip",
                    direction="BEARISH",
                    detail="Fresh SuperTrend(10,3) bearish reversal",
                    weight=25,
                ))
                bear_score += 25
            elif st_dir > 0:
                bull_score += 10
            else:
                bear_score += 10

            # 4. Narrow CPR Breakout / PDH-PDL
            if pivots.cpr_type == "NARROW" and cpr_pos == "ABOVE_CPR":
                setups.append(ScannerSetupHit(
                    code="NARROW_CPR_BULL",
                    label="Narrow CPR Bullish",
                    direction="BULLISH",
                    detail=f"Above Narrow CPR ({pivots.cpr_top:,.1f})",
                    weight=20,
                ))
                bull_score += 20
            elif pivots.cpr_type == "NARROW" and cpr_pos == "BELOW_CPR":
                setups.append(ScannerSetupHit(
                    code="NARROW_CPR_BEAR",
                    label="Narrow CPR Bearish",
                    direction="BEARISH",
                    detail=f"Below Narrow CPR ({pivots.cpr_bottom:,.1f})",
                    weight=20,
                ))
                bear_score += 20

            # 5. RSI & Bollinger Band Extremes
            if rsi_14 <= 32.0 or ltp <= bb_lower:
                setups.append(ScannerSetupHit(
                    code="RSI_BB_OVERSOLD",
                    label=f"Oversold (RSI {rsi_14})",
                    direction="BULLISH",
                    detail="Mean-reversion zone near lower Bollinger Band",
                    weight=18,
                ))
                bull_score += 12
            elif rsi_14 >= 68.0 or ltp >= bb_upper:
                setups.append(ScannerSetupHit(
                    code="RSI_BB_OVERBOUGHT",
                    label=f"Overbought (RSI {rsi_14})",
                    direction="BEARISH",
                    detail="Extended zone near upper Bollinger Band",
                    weight=18,
                ))
                bear_score += 12

            # 6. Range Expansion Candle (> 1.4x ATR)
            bar_range = float(last["high"]) - float(last["low"])
            if bar_range >= atr_14 * 1.4:
                is_green = float(last["close"]) >= float(last["open"])
                setups.append(ScannerSetupHit(
                    code="RANGE_EXPANSION",
                    label="Momentum Surge",
                    direction="BULLISH" if is_green else "BEARISH",
                    detail=f"Candle range {bar_range:.1f} (>1.4x ATR)",
                    weight=14,
                ))
                if is_green:
                    bull_score += 14
                else:
                    bear_score += 14

            if not setups:
                setups.append(ScannerSetupHit(
                    code="CONSOLIDATING",
                    label="Consolidating",
                    direction="NEUTRAL",
                    detail="No extreme trigger — watching VWAP & CPR levels",
                    weight=5,
                ))

            if bull_score >= bear_score + 10:
                primary_bias = "BULLISH"
                conviction = min(98, 42 + bull_score)
            elif bear_score >= bull_score + 10:
                primary_bias = "BEARISH"
                conviction = min(98, 42 + bear_score)
            else:
                primary_bias = "NEUTRAL"
                conviction = min(65, 30 + max(bull_score, bear_score))

            scanned_rows.append(
                ScannerSymbolRow(
                    symbol=sym,
                    is_watchlist=sym in watchlist_set,
                    ltp=ltp,
                    change_pct=round(float(chg_pct), 2),
                    rsi_14=rsi_14,
                    vwap=vwap,
                    vwap_position="ABOVE" if ltp >= vwap else "BELOW",
                    supertrend_bias="BULLISH" if st_dir > 0 else "BEARISH",
                    cpr_type=pivots.cpr_type,
                    cpr_position=cpr_pos,
                    orb_high=orb_high,
                    orb_low=orb_low,
                    primary_bias=primary_bias,
                    conviction_score=int(conviction),
                    setups=setups,
                )
            )

        # Sort highest conviction first
        scanned_rows.sort(key=lambda r: r.conviction_score, reverse=True)

        bull_c = sum(1 for r in scanned_rows if r.primary_bias == "BULLISH")
        bear_c = sum(1 for r in scanned_rows if r.primary_bias == "BEARISH")
        neut_c = sum(1 for r in scanned_rows if r.primary_bias == "NEUTRAL")

        bf = (bias_filter or "ALL").upper().strip()
        if bf in ("BULLISH", "BEARISH", "NEUTRAL"):
            filtered = [r for r in scanned_rows if r.primary_bias == bf]
        elif bf == "WATCHLIST":
            filtered = [r for r in scanned_rows if r.is_watchlist]
        else:
            filtered = scanned_rows

        return LiveScannerResponse(
            timeframe_seconds=timeframe_seconds,
            total_scanned=len(scanned_rows),
            bullish_count=bull_c,
            bearish_count=bear_c,
            neutral_count=neut_c,
            rows=filtered,
            scanned_at=datetime.now(timezone.utc).isoformat(),
        )


scanner_service = ScannerAndBriefService()
