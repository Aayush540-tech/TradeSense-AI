import asyncio
from collections import deque
from datetime import datetime, timezone
import json
import logging
import time
import uuid
from typing import Deque, Dict, List, Optional, Tuple

from app.core.database import local_db
from app.schemas.alerts import (
    AlertTriggeredEvent,
    AlertsListResponse,
    MarketRegimeResponse,
    PriceAlertCreate,
    PriceAlertItem,
    PriceAlertUpdate,
)
from app.schemas.market import OptionChainSummary, StreamMessage, TickData
from app.services.market_feed import market_feed
from app.services.notification_service import notification_service
from app.services.paper_trading_service import DEFAULT_PRICES, paper_engine

logger = logging.getLogger(__name__)

METRIC_LABELS: Dict[str, str] = {
    "LTP": "Price",
    "RSI_14": "RSI(14)",
    "VWAP_DIFF_PCT": "VWAP Diff %",
    "SUPERTREND_DIR": "SuperTrend",
    "PCR": "PCR",
    "ATM_IV": "ATM IV %",
}

OP_SYMBOLS: Dict[str, str] = {
    "GTE": "≥",
    "LTE": "≤",
    "CROSS_ABOVE": "crossed above",
    "CROSS_BELOW": "crossed below",
}


class AlertEngine:
    """
    Real-time Personal Price, Indicator & Option-Chain Alerts Engine (Phase P9).
    - Persists user-created alert rules in local SQLite (`price_alerts`)
    - Evaluates live ticks, 1-min indicator snapshots (RSI, VWAP, SuperTrend),
      and live Option Chain metrics (PCR, ATM IV)
    - Supports GTE, LTE, CROSS_ABOVE, CROSS_BELOW, one-shot and repeating cooldown modes
    - Broadcasts `PRICE_ALERT` over WebSockets + fires macOS & Telegram notifications
    """

    def __init__(self):
        self._alerts_cache: Dict[str, List[PriceAlertItem]] = {}
        self._prev_values: Dict[Tuple[str, str], float] = {}
        self._cooldown_until: Dict[str, float] = {}
        self._recent_events: Deque[AlertTriggeredEvent] = deque(maxlen=40)
        self._is_running: bool = False
        self._consumer_task: Optional[asyncio.Task] = None

    def clear_memory_cache(self):
        self._alerts_cache.clear()
        self._prev_values.clear()
        self._cooldown_until.clear()
        self._recent_events.clear()

    def _ensure_loaded(self, user_id: str) -> List[PriceAlertItem]:
        if user_id not in self._alerts_cache:
            rows = local_db.load_price_alerts(user_id)
            self._alerts_cache[user_id] = [PriceAlertItem(**r) for r in rows]
        return self._alerts_cache[user_id]

    def list_alerts(self, user_id: str = "trader_default") -> AlertsListResponse:
        alerts = self._ensure_loaded(user_id)
        active = sum(1 for a in alerts if a.status == "ACTIVE")
        triggered = sum(1 for a in alerts if a.status == "TRIGGERED")
        return AlertsListResponse(
            alerts=list(alerts),
            active_count=active,
            triggered_count=triggered,
            recent_events=list(self._recent_events),
        )

    def create_alert(self, payload: PriceAlertCreate, user_id: str = "trader_default") -> PriceAlertItem:
        alerts = self._ensure_loaded(user_id)
        sym = payload.symbol.upper().strip()
        if sym in ("NIFTY", "NIFTY50"):
            sym = "NIFTY 50"

        item = PriceAlertItem(
            alert_id=f"alrt_{uuid.uuid4().hex[:10]}",
            symbol=sym,
            alert_kind=payload.alert_kind,
            metric=payload.metric,
            operator=payload.operator,
            threshold=round(float(payload.threshold), 4),
            note=payload.note.strip() if payload.note else None,
            status="ACTIVE",
            repeating=payload.repeating,
            cooldown_seconds=payload.cooldown_seconds,
            trigger_count=0,
            last_value=None,
            last_triggered_at=None,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        alerts.insert(0, item)
        local_db.upsert_price_alert(user_id, item.model_dump())
        return item

    def update_alert(
        self,
        alert_id: str,
        payload: PriceAlertUpdate,
        user_id: str = "trader_default",
    ) -> Optional[PriceAlertItem]:
        alerts = self._ensure_loaded(user_id)
        for idx, item in enumerate(alerts):
            if item.alert_id == alert_id:
                updated_data = item.model_dump()
                if payload.status is not None:
                    updated_data["status"] = payload.status
                    if payload.status == "ACTIVE":
                        self._cooldown_until.pop(alert_id, None)
                if payload.threshold is not None:
                    updated_data["threshold"] = round(float(payload.threshold), 4)
                if payload.note is not None:
                    updated_data["note"] = payload.note.strip() or None
                if payload.repeating is not None:
                    updated_data["repeating"] = payload.repeating
                new_item = PriceAlertItem(**updated_data)
                alerts[idx] = new_item
                local_db.upsert_price_alert(user_id, new_item.model_dump())
                return new_item
        return None

    def delete_alert(self, alert_id: str, user_id: str = "trader_default") -> bool:
        alerts = self._ensure_loaded(user_id)
        before = len(alerts)
        self._alerts_cache[user_id] = [a for a in alerts if a.alert_id != alert_id]
        self._cooldown_until.pop(alert_id, None)
        deleted_db = local_db.delete_price_alert(user_id, alert_id)
        return deleted_db or (len(self._alerts_cache[user_id]) < before)

    @staticmethod
    def _condition_met(operator: str, current: float, threshold: float, previous: Optional[float]) -> bool:
        if operator == "GTE":
            return current >= threshold
        if operator == "LTE":
            return current <= threshold
        if operator == "CROSS_ABOVE":
            if previous is None:
                return False
            return previous < threshold <= current
        if operator == "CROSS_BELOW":
            if previous is None:
                return False
            return previous > threshold >= current
        return False

    async def _evaluate_metric_value(
        self,
        symbol: str,
        metric: str,
        value: float,
        user_id: str = "trader_default",
    ) -> List[AlertTriggeredEvent]:
        alerts = self._ensure_loaded(user_id)
        key = (symbol, metric)
        prev = self._prev_values.get(key)
        self._prev_values[key] = value
        now_ts = time.time()
        fired_events: List[AlertTriggeredEvent] = []

        for idx, alert in enumerate(alerts):
            if alert.status != "ACTIVE":
                continue
            if alert.symbol != symbol or alert.metric != metric:
                continue
            if now_ts < self._cooldown_until.get(alert.alert_id, 0.0):
                continue

            if self._condition_met(alert.operator, value, alert.threshold, prev):
                now_iso = datetime.now(timezone.utc).isoformat()
                metric_lbl = METRIC_LABELS.get(metric, metric)
                op_lbl = OP_SYMBOLS.get(alert.operator, alert.operator)
                val_fmt = f"{value:,.2f}" if metric == "LTP" else f"{value:.2f}"
                thr_fmt = f"{alert.threshold:,.2f}" if metric == "LTP" else f"{alert.threshold:.2f}"
                msg = f"{symbol} {metric_lbl} ({val_fmt}) {op_lbl} {thr_fmt}"
                if alert.note:
                    msg = f"{msg} — {alert.note}"

                updated = alert.model_copy(
                    update={
                        "status": "ACTIVE" if alert.repeating else "TRIGGERED",
                        "trigger_count": alert.trigger_count + 1,
                        "last_value": round(value, 4),
                        "last_triggered_at": now_iso,
                    }
                )
                alerts[idx] = updated
                local_db.upsert_price_alert(user_id, updated.model_dump())

                if alert.repeating:
                    self._cooldown_until[alert.alert_id] = now_ts + alert.cooldown_seconds

                event = AlertTriggeredEvent(
                    alert_id=alert.alert_id,
                    symbol=symbol,
                    alert_kind=alert.alert_kind,
                    metric=alert.metric,
                    operator=alert.operator,
                    threshold=alert.threshold,
                    actual_value=round(value, 4),
                    message=msg,
                    note=alert.note,
                    triggered_at=now_iso,
                )
                self._recent_events.appendleft(event)
                fired_events.append(event)

                # Broadcast over live WebSocket + dispatch native macOS / Telegram notification
                await market_feed.broadcast(
                    StreamMessage(
                        type="PRICE_ALERT",
                        data=event.model_dump(),
                        timestamp=now_iso,
                        latency_ms=0.4,
                    )
                )
                await notification_service.notify(
                    title=f"TradeSense Alert: {symbol}",
                    message=msg,
                    subtitle=f"{alert.alert_kind} · {metric_lbl}",
                )
        return fired_events

    async def evaluate_tick(
        self,
        tick: TickData,
        indicators: Optional[Dict[str, float]] = None,
        user_id: str = "trader_default",
    ) -> List[AlertTriggeredEvent]:
        """Evaluates price and indicator alerts for an incoming tick."""
        events: List[AlertTriggeredEvent] = []
        events.extend(await self._evaluate_metric_value(tick.symbol, "LTP", float(tick.ltp), user_id=user_id))

        ind = indicators if indicators is not None else paper_engine.candle_agg.get_indicators(tick.symbol, 60)
        if ind:
            if ind.get("rsi_14") is not None:
                events.extend(
                    await self._evaluate_metric_value(tick.symbol, "RSI_14", float(ind["rsi_14"]), user_id=user_id)
                )
            vwap = float(ind.get("vwap") or 0.0)
            if vwap > 0:
                vwap_diff_pct = round(((float(tick.ltp) - vwap) / vwap) * 100.0, 4)
                events.extend(
                    await self._evaluate_metric_value(tick.symbol, "VWAP_DIFF_PCT", vwap_diff_pct, user_id=user_id)
                )
            if ind.get("supertrend_dir") is not None:
                events.extend(
                    await self._evaluate_metric_value(
                        tick.symbol, "SUPERTREND_DIR", float(ind["supertrend_dir"]), user_id=user_id
                    )
                )
        return events

    async def evaluate_option_chain(
        self,
        chain: OptionChainSummary,
        user_id: str = "trader_default",
    ) -> List[AlertTriggeredEvent]:
        """Evaluates PCR and ATM IV option-chain alerts."""
        events: List[AlertTriggeredEvent] = []
        events.extend(await self._evaluate_metric_value(chain.underlying, "PCR", float(chain.pcr), user_id=user_id))
        events.extend(await self._evaluate_metric_value(chain.underlying, "ATM_IV", float(chain.atm_iv), user_id=user_id))
        return events

    async def start(self):
        if self._is_running:
            return
        self._is_running = True
        self._ensure_loaded("trader_default")
        self._consumer_task = asyncio.create_task(self._consume_stream())
        logger.info("Personal Alerts Engine started.")

    async def stop(self):
        self._is_running = False
        if self._consumer_task:
            self._consumer_task.cancel()
            try:
                await self._consumer_task
            except asyncio.CancelledError:
                pass
            self._consumer_task = None
        logger.info("Personal Alerts Engine stopped.")

    async def _consume_stream(self):
        queue = await market_feed.subscribe()
        try:
            while self._is_running:
                raw = await queue.get()
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                mtype = msg.get("type")
                data = msg.get("data") or {}
                if mtype == "TICK" and data.get("symbol"):
                    await self.evaluate_tick(TickData(**data))
                elif mtype == "OPTION_CHAIN" and data.get("underlying"):
                    await self.evaluate_option_chain(OptionChainSummary(**data))
        except asyncio.CancelledError:
            pass
        finally:
            market_feed.unsubscribe(queue)


async def compute_market_regime(symbol: str = "NIFTY 50") -> MarketRegimeResponse:
    """
    Classifies live intraday market regime (TRENDING_BULL, TRENDING_BEAR, RANGEBOUND_LOW_IV,
    or HIGH_VOL_CHOP) using rolling ATR(14), EMA20/50 trend separation, SuperTrend, VWAP,
    RSI(14), and live Option Chain ATM IV / PCR.
    """
    sym = symbol.strip()
    if sym.upper() in ("NIFTY", "NIFTY50"):
        sym = "NIFTY 50"

    ref_price = paper_engine.latest_prices.get(sym)
    if ref_price is None:
        tick = await market_feed.get_latest_tick(sym)
        ref_price = tick.ltp if tick else DEFAULT_PRICES.get(sym, 24150.0)

    # Ensure 1-min candles are seeded & indicators computed
    series = paper_engine.candle_agg.get_candle_series(sym, 60, ref_price=float(ref_price), limit=60)
    ind = paper_engine.candle_agg.get_indicators(sym, 60)

    spot = round(float(ind.get("close") or ref_price), 2)
    atr_14 = round(float(ind.get("atr_14") or (spot * 0.0012)), 2)
    atr_pct = round((atr_14 / max(spot, 0.01)) * 100.0, 3)
    rsi_14 = round(float(ind.get("rsi_14") or 50.0), 1)
    ema_20 = float(ind.get("ema_20") or spot)
    ema_50 = float(ind.get("ema_50") or spot)
    vwap = float(ind.get("vwap") or spot)
    st_dir = float(ind.get("supertrend_dir") or 1.0)

    supertrend_bias = "BULLISH" if st_dir > 0 else "BEARISH"
    vwap_position = "ABOVE" if spot >= vwap else "BELOW"

    # Pull live Option Chain IV & PCR (fallback to NIFTY 50 index sentiment for equities)
    chain_sym = sym if sym in ("NIFTY 50", "BANKNIFTY", "FINNIFTY", "SENSEX") else "NIFTY 50"
    chain = await market_feed.get_latest_option_chain(chain_sym)
    atm_iv = round(float(chain.atm_iv if chain else 13.5), 2)
    pcr = round(float(chain.pcr if chain else 1.02), 2)

    # Calibrated IV Rank (Indian NSE index IV band ~9% low to ~26% high)
    iv_rank_pct = round(max(0.0, min(100.0, ((atm_iv - 9.0) / 17.0) * 100.0)), 1)

    # Directional trend strength (0–100) from EMA separation + recent net displacement vs ATR
    ema_spread_pct = abs(ema_20 - ema_50) / max(spot, 0.01) * 100.0
    net_move = abs(series[-1]["close"] - series[0]["close"]) if len(series) >= 10 else 0.0
    efficiency = net_move / max(atr_14 * 4.0, 0.01)
    trend_strength = round(min(100.0, (ema_spread_pct * 180.0) + (efficiency * 28.0)), 1)

    bull_votes = sum([
        1 if spot > vwap else 0,
        1 if ema_20 > ema_50 else 0,
        1 if st_dir > 0 else 0,
        1 if rsi_14 >= 54 else 0,
    ])
    bear_votes = sum([
        1 if spot < vwap else 0,
        1 if ema_20 < ema_50 else 0,
        1 if st_dir < 0 else 0,
        1 if rsi_14 <= 46 else 0,
    ])

    if (atm_iv >= 19.0 or atr_pct >= 0.45) and trend_strength < 45.0:
        regime = "HIGH_VOL_CHOP"
        regime_label = "High-Vol Chop"
        confidence = min(92, int(62 + iv_rank_pct * 0.25))
        playbook = "Elevated volatility without clean directional follow-through. Reduce lot size, widen stops, and avoid naked option selling."
    elif bull_votes >= 3 and trend_strength >= 25.0:
        regime = "TRENDING_BULL"
        regime_label = "Trending Bullish"
        confidence = min(95, int(58 + bull_votes * 7 + min(12, trend_strength * 0.15)))
        playbook = "Bullish tape above VWAP & trend averages. Favor VWAP/EMA20 pullback longs or defined-risk Bull Call / Bull Put spreads."
    elif bear_votes >= 3 and trend_strength >= 25.0:
        regime = "TRENDING_BEAR"
        regime_label = "Trending Bearish"
        confidence = min(95, int(58 + bear_votes * 7 + min(12, trend_strength * 0.15)))
        playbook = "Bearish distribution below VWAP. Favor breakdown retest shorts or Bear Put / Bear Call credit spreads; avoid catching falling knives."
    else:
        regime = "RANGEBOUND_LOW_IV"
        regime_label = "Rangebound / Theta"
        confidence = min(90, int(60 + max(0.0, 35.0 - trend_strength) * 0.6))
        playbook = "Contained intraday range. Avoid chasing mid-range breakouts; monitor Option Chain Call/Put OI walls and mean-reversion / Iron Condor zones."

    return MarketRegimeResponse(
        symbol=sym,
        regime=regime,
        regime_label=regime_label,
        confidence_pct=confidence,
        spot_price=spot,
        atr_14=atr_14,
        atr_pct=atr_pct,
        rsi_14=rsi_14,
        trend_strength=trend_strength,
        supertrend_bias=supertrend_bias,
        vwap_position=vwap_position,
        atm_iv=atm_iv,
        iv_rank_pct=iv_rank_pct,
        pcr=pcr,
        recommended_playbook=playbook,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )


alert_engine = AlertEngine()
