import asyncio
from collections import deque
import csv
from datetime import datetime, timezone, timedelta
import io
import json
import logging
import math
import time
import uuid
from typing import Deque, Dict, List, Optional, Tuple

from app.core.database import local_db
from app.schemas.market import StreamMessage, TickData
from app.schemas.paper import (
    PaperOrderRequest,
    PaperOrderResult,
    PaperPendingOrder,
    PaperPortfolioSummary,
    PaperPosition,
    PaperStrategyRequest,
    PaperStrategyState,
    PaperTradeRecord,
)
from app.schemas.risk import TradeOrder
from app.services.backtest_service import backtest_engine
from app.services.market_feed import market_feed
from app.services.notification_service import notification_service
from app.services.risk_engine import risk_engine
from app.services.strategy_compiler import (
    CompiledStrategyRule,
    compile_strategy,
    compute_dataframe_indicators,
    compute_latest_bar_indicators,
    evaluate_compiled_conditions,
)
from app.services.upstox_service import upstox_client

logger = logging.getLogger(__name__)

DEFAULT_PRICES: Dict[str, float] = {
    "NIFTY 50": 24150.0,
    "BANKNIFTY": 51800.0,
    "FINNIFTY": 23900.0,
    "SENSEX": 79500.0,
}

# Realistic Indian intraday / F&O margin ratio (5x intraday leverage = 20% margin)
INTRADAY_MARGIN_FACTOR = 0.20


def calculate_indian_charges(turnover: float, side: str) -> float:
    """
    Models realistic Indian discount-broker execution costs per executed leg:
    - Flat brokerage: ₹20/order
    - STT (on SELL leg): 0.025%
    - NSE Exchange transaction charge: 0.00325%
    - SEBI turnover charge: 0.0001%
    - Stamp duty (on BUY leg): 0.003%
    - GST: 18% on (brokerage + exchange + SEBI)
    """
    turnover = max(0.0, turnover)
    brokerage = 20.0
    stt = turnover * 0.00025 if side == "SELL" else 0.0
    exchange_txn = turnover * 0.0000325
    sebi_fee = turnover * 0.000001
    stamp_duty = turnover * 0.00003 if side == "BUY" else 0.0
    gst = 0.18 * (brokerage + exchange_txn + sebi_fee)
    return round(brokerage + stt + exchange_txn + sebi_fee + stamp_duty + gst, 2)


class LiveCandleAggregator:
    """
    Aggregates real-time market ticks into rolling OHLCV candles per (symbol, timeframe_seconds)
    and computes EMA 20, EMA 50, EMA 200, and RSI 14 in O(N) over a bounded window.
    Pre-warms initial history smoothly around the first live tick so indicators are valid immediately.
    """

    def __init__(self, max_bars: int = 260):
        self.max_bars = max_bars
        self._bars: Dict[Tuple[str, int], Deque[dict]] = {}
        self._current_bar: Dict[Tuple[str, int], dict] = {}
        self._latest_indicators: Dict[Tuple[str, int], Dict[str, float]] = {}

    def _seed_warmup(self, key: Tuple[str, int], base_price: float, now_ts: float):
        """Creates a smooth deterministic pre-warmup series around the live spot price."""
        bars: Deque[dict] = deque(maxlen=self.max_bars)
        tf = key[1]
        for idx in range(210, 0, -1):
            # Subtle mean-reverting oscillation so EMA20/50/200 and RSI14 start realistic
            offset = math.sin(idx / 7.0) * (base_price * 0.0012) - (idx * base_price * 0.000004)
            c = round(base_price + offset, 2)
            bars.append({
                "bucket": int((now_ts - idx * tf) // tf),
                "open": c,
                "high": round(c * 1.0004, 2),
                "low": round(c * 0.9996, 2),
                "close": c,
            })
        self._bars[key] = bars
        self._recompute_indicators(key)

    def update(self, symbol: str, timeframe_seconds: int, price: float, now_ts: Optional[float] = None) -> Tuple[bool, Dict[str, float], Dict[str, float]]:
        """
        Updates the rolling candle for (symbol, timeframe_seconds).
        Returns (candle_closed, prev_indicators, current_indicators).
        """
        ts = now_ts if now_ts is not None else time.time()
        key = (symbol, timeframe_seconds)
        if key not in self._bars:
            self._seed_warmup(key, price, ts)

        prev_ind = dict(self._latest_indicators.get(key, {}))
        bucket = int(ts // timeframe_seconds)
        cur = self._current_bar.get(key)
        candle_closed = False

        if cur is None:
            self._current_bar[key] = {
                "bucket": bucket,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }
        elif cur["bucket"] == bucket:
            cur["high"] = max(cur["high"], price)
            cur["low"] = min(cur["low"], price)
            cur["close"] = price
        else:
            # Finalize completed candle
            self._bars[key].append(cur)
            self._current_bar[key] = {
                "bucket": bucket,
                "open": price,
                "high": price,
                "low": price,
                "close": price,
            }
            candle_closed = True

        curr_ind = self._recompute_indicators(key)
        return candle_closed, prev_ind, curr_ind

    def get_indicators(self, symbol: str, timeframe_seconds: int) -> Dict[str, float]:
        return dict(self._latest_indicators.get((symbol, timeframe_seconds), {}))

    def seed_historical_candles(self, symbol: str, timeframe_seconds: int, candles: List[dict]) -> int:
        """Seeds rolling candle history from real Upstox intraday candles for exact live EMA/RSI."""
        if not candles:
            return 0
        key = (symbol, timeframe_seconds)
        bars: Deque[dict] = deque(maxlen=self.max_bars)
        now_ts = int(time.time())
        recent = candles[-self.max_bars:]
        total = len(recent)
        for idx, c in enumerate(recent):
            # Convert ISO timestamp to unix seconds if parseable, else space cleanly back from now
            ts_sec = now_ts - (total - idx) * timeframe_seconds
            ts_raw = c.get("timestamp")
            if ts_raw:
                try:
                    ts_sec = int(datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00")).timestamp())
                except Exception:
                    pass
            bars.append({
                "bucket": int(ts_sec // timeframe_seconds),
                "open": float(c["open"]),
                "high": float(c["high"]),
                "low": float(c["low"]),
                "close": float(c["close"]),
            })
        self._bars[key] = bars
        self._current_bar.pop(key, None)
        self._recompute_indicators(key)
        return len(bars)

    def get_candle_series(
        self,
        symbol: str,
        timeframe_seconds: int,
        ref_price: float,
        limit: int = 120,
    ) -> List[dict]:
        """
        Returns TradingView Lightweight Charts-ready OHLC + EMA20/EMA50/VWAP series
        with strictly ascending unique Unix epoch second timestamps.
        """
        key = (symbol, timeframe_seconds)
        if key not in self._bars:
            self._seed_warmup(key, ref_price, time.time())
        bars = list(self._bars[key])
        cur = self._current_bar.get(key)
        if cur:
            bars.append(cur)
        if not bars:
            return []

        import pandas as pd

        df = pd.DataFrame(bars)
        df["volume"] = 1.0
        enriched = compute_dataframe_indicators(df)
        tail = enriched.tail(limit)

        out: List[dict] = []
        last_time = -1
        for _, row in tail.iterrows():
            t_sec = int(row["bucket"]) * timeframe_seconds
            if t_sec <= last_time:
                t_sec = last_time + timeframe_seconds
            last_time = t_sec
            out.append({
                "time": t_sec,
                "open": round(float(row["open"]), 2),
                "high": round(float(row["high"]), 2),
                "low": round(float(row["low"]), 2),
                "close": round(float(row["close"]), 2),
                "ema_20": round(float(row["ema_20"]), 2),
                "ema_50": round(float(row["ema_50"]), 2),
                "vwap": round(float(row["vwap"]), 2),
            })
        return out

    def _recompute_indicators(self, key: Tuple[str, int]) -> Dict[str, float]:
        bars = list(self._bars[key])
        cur = self._current_bar.get(key)
        if cur:
            bars.append(cur)
        if not bars:
            return {}
        ind = compute_latest_bar_indicators(bars)
        self._latest_indicators[key] = ind
        return ind


class PaperTradingEngine:
    """
    Live Market Paper Trading & Automated Strategy Forward-Testing Engine.
    - Consumes real-time ticks from MarketFeedManager (Mock or Live Broker)
    - Simulates realistic Indian slippage & discount-broker charges (₹20/order + STT/GST)
    - Supports Manual Market/Limit Orders + Automated Natural-Language Strategy Bots
    - Evaluates SL, Target, Trailing SL, and 15:15 IST auto-square-off on every tick
    - Persists accounts, open positions, closed trades, and strategies in local SQLite
    - Feeds closed manual paper trades into DisciplineRiskEngine for tilt training
    """

    def __init__(self):
        self.accounts: Dict[str, dict] = {}
        self.open_positions: Dict[str, List[PaperPosition]] = {}
        self.pending_orders: Dict[str, List[PaperPendingOrder]] = {}
        self.closed_trades: Dict[str, List[PaperTradeRecord]] = {}
        self.strategies: Dict[str, List[PaperStrategyState]] = {}
        self._strategy_rules: Dict[str, CompiledStrategyRule] = {}
        self._position_feed_risk: Dict[str, bool] = {}

        self.latest_prices: Dict[str, float] = dict(DEFAULT_PRICES)
        self.candle_agg = LiveCandleAggregator()
        self._is_running: bool = False
        self._consumer_task: Optional[asyncio.Task] = None
        self._feed_queue: Optional[asyncio.Queue] = None
        self._last_broadcast_ts: float = 0.0

    # ---------------- Lifecycle ----------------

    async def start(self):
        if self._is_running:
            return
        self._is_running = True
        self._ensure_loaded("trader_default")
        self._feed_queue = await market_feed.subscribe()
        self._consumer_task = asyncio.create_task(self._consume_market_stream())
        logger.info("Live Paper Trading Engine started and subscribed to market feed.")

    async def stop(self):
        self._is_running = False
        if self._consumer_task:
            self._consumer_task.cancel()
            try:
                await self._consumer_task
            except asyncio.CancelledError:
                pass
            self._consumer_task = None
        if self._feed_queue:
            market_feed.unsubscribe(self._feed_queue)
            self._feed_queue = None
        logger.info("Live Paper Trading Engine stopped.")

    async def _consume_market_stream(self):
        while self._is_running and self._feed_queue is not None:
            try:
                raw_msg = await self._feed_queue.get()
                msg = json.loads(raw_msg)
                if msg.get("type") == "TICK" and msg.get("data"):
                    tick = TickData(**msg["data"])
                    await self.process_tick(tick)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Paper trading tick handler warning: {e}")

    # ---------------- Persistence Helpers ----------------

    def _ensure_loaded(self, user_id: str):
        if user_id in self.accounts:
            return

        saved_acc = local_db.load_paper_account(user_id)
        if saved_acc:
            self.accounts[user_id] = {
                "user_id": user_id,
                "initial_capital": saved_acc["initial_capital"],
                "cash_balance": saved_acc["cash_balance"],
                "realized_gross_pnl": saved_acc["realized_gross_pnl"],
                "total_charges": saved_acc["total_charges"],
                "realized_net_pnl": saved_acc["realized_net_pnl"],
            }
            self.open_positions[user_id] = [
                self._refresh_position_mtm(PaperPosition(**row))
                for row in local_db.load_paper_positions(user_id)
            ]
            self.closed_trades[user_id] = [
                PaperTradeRecord(**row) for row in local_db.load_paper_trades(user_id)
            ]
            loaded_strats = []
            for row in local_db.load_paper_strategies(user_id):
                live_trades = row.get("live_trades", 0)
                wins = row.get("winning_trades", 0)
                win_rate = round((wins / live_trades) * 100, 1) if live_trades > 0 else 0.0
                compiled = compile_strategy(row["prompt"], allow_llm=False)
                s = PaperStrategyState(
                    **row,
                    direction=compiled.direction,
                    win_rate_pct=win_rate,
                    latest_indicators=self.candle_agg.get_indicators(row["symbol"], row["timeframe_seconds"]),
                )
                self._strategy_rules[s.strategy_id] = compiled
                loaded_strats.append(s)
            self.strategies[user_id] = loaded_strats
        else:
            self.accounts[user_id] = {
                "user_id": user_id,
                "initial_capital": 500000.0,
                "cash_balance": 500000.0,
                "realized_gross_pnl": 0.0,
                "total_charges": 0.0,
                "realized_net_pnl": 0.0,
            }
            self.open_positions[user_id] = []
            self.closed_trades[user_id] = []
            self.strategies[user_id] = []

        self.pending_orders.setdefault(user_id, [])

    def clear_memory_cache(self):
        self.accounts.clear()
        self.open_positions.clear()
        self.pending_orders.clear()
        self.closed_trades.clear()
        self.strategies.clear()
        self._strategy_rules.clear()

    def _save_account(self, user_id: str):
        local_db.upsert_paper_account(self.accounts[user_id])

    def _get_reference_price(self, symbol: str) -> float:
        if symbol in self.latest_prices:
            return self.latest_prices[symbol]
        if symbol in DEFAULT_PRICES:
            return DEFAULT_PRICES[symbol]
        from app.services.upstox_service import NSE_EQUITY_CATALOG
        upper = symbol.upper().strip()
        if upper in NSE_EQUITY_CATALOG:
            return float(NSE_EQUITY_CATALOG[upper]["base_price"])
        for row in local_db.load_watchlist():
            if row["symbol"] == upper:
                return float(row["base_price"])
        return 24150.0

    @staticmethod
    def _apply_slippage(price: float, side: str, slippage_pct: float) -> float:
        factor = 1.0 + (slippage_pct / 100.0) if side == "BUY" else 1.0 - (slippage_pct / 100.0)
        return round(price * factor, 2)

    def _refresh_position_mtm(self, pos: PaperPosition, price_override: Optional[float] = None) -> PaperPosition:
        ltp = price_override if price_override is not None else self.latest_prices.get(pos.symbol, pos.current_price)
        pos.current_price = round(ltp, 2)
        if pos.side == "BUY":
            raw_pnl = (pos.current_price - pos.entry_price) * pos.quantity
            ret_pct = ((pos.current_price - pos.entry_price) / max(pos.entry_price, 0.01)) * 100.0
        else:
            raw_pnl = (pos.entry_price - pos.current_price) * pos.quantity
            ret_pct = ((pos.entry_price - pos.current_price) / max(pos.entry_price, 0.01)) * 100.0
        pos.unrealized_pnl = round(raw_pnl, 2)
        pos.return_pct = round(ret_pct, 2)
        return pos

    # ---------------- Orders & Positions ----------------

    async def place_order(self, req: PaperOrderRequest, user_id: str = "trader_default") -> PaperOrderResult:
        self._ensure_loaded(user_id)
        ltp = self._get_reference_price(req.symbol)

        if req.order_type == "LIMIT":
            if req.limit_price is None:
                raise ValueError("limit_price is required when order_type is LIMIT.")
            # Fill immediately if limit is already marketable
            marketable = (req.side == "BUY" and ltp <= req.limit_price) or (req.side == "SELL" and ltp >= req.limit_price)
            if not marketable:
                pending = PaperPendingOrder(
                    order_id=f"pord_{uuid.uuid4().hex[:8]}",
                    symbol=req.symbol,
                    side=req.side,
                    quantity=req.quantity,
                    limit_price=round(req.limit_price, 2),
                    stop_loss_pct=req.stop_loss_pct,
                    target_pct=req.target_pct,
                    trailing_sl_pct=req.trailing_sl_pct,
                    slippage_pct=req.slippage_pct,
                    feed_risk_guardian=req.feed_risk_guardian,
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                self.pending_orders[user_id].append(pending)
                await self._broadcast_update(user_id, force=True)
                return PaperOrderResult(
                    status="PENDING",
                    message=f"Virtual LIMIT {req.side} queued at ₹{pending.limit_price:.2f} (LTP ₹{ltp:.2f}).",
                    pending_order=pending,
                )

        pos = self._open_position(
            user_id=user_id,
            symbol=req.symbol,
            side=req.side,
            quantity=req.quantity,
            ref_price=ltp,
            stop_loss_pct=req.stop_loss_pct,
            target_pct=req.target_pct,
            trailing_sl_pct=req.trailing_sl_pct,
            slippage_pct=req.slippage_pct,
            source="MANUAL",
            strategy_id=None,
            feed_risk_guardian=req.feed_risk_guardian,
        )
        await self._broadcast_update(user_id, force=True)
        return PaperOrderResult(
            status="FILLED",
            message=f"Virtual {pos.side} filled: {pos.quantity} {pos.symbol} @ ₹{pos.entry_price:.2f} (incl. slippage & ₹{pos.entry_charges:.2f} charges).",
            position=pos,
        )

    def cancel_pending_order(self, order_id: str, user_id: str = "trader_default") -> bool:
        self._ensure_loaded(user_id)
        orders = self.pending_orders.get(user_id, [])
        for idx, o in enumerate(orders):
            if o.order_id == order_id:
                orders.pop(idx)
                return True
        return False

    def _open_position(
        self,
        user_id: str,
        symbol: str,
        side: str,
        quantity: int,
        ref_price: float,
        stop_loss_pct: Optional[float],
        target_pct: Optional[float],
        trailing_sl_pct: Optional[float],
        slippage_pct: float,
        source: str = "MANUAL",
        strategy_id: Optional[str] = None,
        feed_risk_guardian: bool = True,
    ) -> PaperPosition:
        acc = self.accounts[user_id]
        fill_price = self._apply_slippage(ref_price, side, slippage_pct)
        notional = fill_price * quantity
        margin_required = round(notional * INTRADAY_MARGIN_FACTOR, 2)
        entry_charges = calculate_indian_charges(notional, side)

        if acc["cash_balance"] < (margin_required + entry_charges):
            raise ValueError(
                f"Insufficient virtual margin: need ₹{margin_required + entry_charges:,.2f}, "
                f"available ₹{acc['cash_balance']:,.2f}."
            )

        sl_price = None
        if stop_loss_pct:
            sl_price = round(
                fill_price * (1.0 - stop_loss_pct / 100.0) if side == "BUY" else fill_price * (1.0 + stop_loss_pct / 100.0),
                2,
            )
        elif trailing_sl_pct:
            sl_price = round(
                fill_price * (1.0 - trailing_sl_pct / 100.0) if side == "BUY" else fill_price * (1.0 + trailing_sl_pct / 100.0),
                2,
            )

        tgt_price = None
        if target_pct:
            tgt_price = round(
                fill_price * (1.0 + target_pct / 100.0) if side == "BUY" else fill_price * (1.0 - target_pct / 100.0),
                2,
            )

        pos = PaperPosition(
            position_id=f"ppos_{uuid.uuid4().hex[:8]}",
            symbol=symbol,
            side=side,
            quantity=quantity,
            entry_price=fill_price,
            current_price=round(ref_price, 2),
            stop_loss_price=sl_price,
            target_price=tgt_price,
            trailing_sl_pct=trailing_sl_pct,
            unrealized_pnl=0.0,
            return_pct=0.0,
            margin_used=margin_required,
            entry_charges=entry_charges,
            source=source,
            strategy_id=strategy_id,
            opened_at=datetime.now(timezone.utc).isoformat(),
        )
        self._refresh_position_mtm(pos, ref_price)

        acc["cash_balance"] = round(acc["cash_balance"] - margin_required - entry_charges, 2)
        acc["total_charges"] = round(acc["total_charges"] + entry_charges, 2)
        acc["realized_net_pnl"] = round(acc["realized_gross_pnl"] - acc["total_charges"], 2)

        self.open_positions[user_id].append(pos)
        self._position_feed_risk[pos.position_id] = feed_risk_guardian
        self._save_account(user_id)
        local_db.upsert_paper_position(user_id, pos.model_dump())
        return pos

    async def close_position(
        self,
        position_id: str,
        user_id: str = "trader_default",
        exit_reason: str = "MANUAL_CLOSE",
        exit_ltp: Optional[float] = None,
        slippage_pct: float = 0.03,
    ) -> PaperTradeRecord:
        self._ensure_loaded(user_id)
        positions = self.open_positions[user_id]
        target_idx = None
        for idx, p in enumerate(positions):
            if p.position_id == position_id:
                target_idx = idx
                break
        if target_idx is None:
            raise KeyError(f"Open paper position '{position_id}' not found.")

        pos = positions.pop(target_idx)
        raw_exit = exit_ltp if exit_ltp is not None else self._get_reference_price(pos.symbol)
        exit_side = "SELL" if pos.side == "BUY" else "BUY"
        fill_exit = self._apply_slippage(raw_exit, exit_side, slippage_pct)

        if pos.side == "BUY":
            gross_pnl = round((fill_exit - pos.entry_price) * pos.quantity, 2)
            ret_pct = round(((fill_exit - pos.entry_price) / max(pos.entry_price, 0.01)) * 100.0, 2)
        else:
            gross_pnl = round((pos.entry_price - fill_exit) * pos.quantity, 2)
            ret_pct = round(((pos.entry_price - fill_exit) / max(pos.entry_price, 0.01)) * 100.0, 2)

        exit_charges = calculate_indian_charges(fill_exit * pos.quantity, exit_side)
        total_trade_charges = round(pos.entry_charges + exit_charges, 2)
        net_pnl = round(gross_pnl - total_trade_charges, 2)

        acc = self.accounts[user_id]
        acc["cash_balance"] = round(acc["cash_balance"] + pos.margin_used + gross_pnl - exit_charges, 2)
        acc["realized_gross_pnl"] = round(acc["realized_gross_pnl"] + gross_pnl, 2)
        acc["total_charges"] = round(acc["total_charges"] + exit_charges, 2)
        acc["realized_net_pnl"] = round(acc["realized_gross_pnl"] - acc["total_charges"], 2)

        trade = PaperTradeRecord(
            trade_id=f"ptr_{uuid.uuid4().hex[:8]}",
            position_id=pos.position_id,
            symbol=pos.symbol,
            side=pos.side,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            exit_price=fill_exit,
            gross_pnl=gross_pnl,
            charges=total_trade_charges,
            net_pnl=net_pnl,
            return_pct=ret_pct,
            exit_reason=exit_reason,
            source=pos.source,
            strategy_id=pos.strategy_id,
            opened_at=pos.opened_at,
            closed_at=datetime.now(timezone.utc).isoformat(),
        )
        self.closed_trades[user_id].append(trade)
        local_db.delete_paper_position(pos.position_id)
        local_db.insert_paper_trade(user_id, trade.model_dump())
        self._save_account(user_id)

        # Update parent strategy live metrics if closed from an automated bot
        if pos.strategy_id:
            for strat in self.strategies.get(user_id, []):
                if strat.strategy_id == pos.strategy_id:
                    strat.live_trades += 1
                    if net_pnl > 0:
                        strat.winning_trades += 1
                    strat.win_rate_pct = round((strat.winning_trades / strat.live_trades) * 100.0, 1)
                    strat.realized_net_pnl = round(strat.realized_net_pnl + net_pnl, 2)
                    strat.last_signal = f"EXIT ({exit_reason}) @ ₹{fill_exit:.2f} | Net ₹{net_pnl:+.2f}"
                    local_db.upsert_paper_strategy(user_id, strat.model_dump())
                    await notification_service.notify(
                        title=f"Paper Bot Exit: {strat.symbol}",
                        message=f"{strat.name} closed ({exit_reason}) @ ₹{fill_exit:.2f} | Net ₹{net_pnl:+.2f}",
                        subtitle="Live Paper Trading",
                    )
                    break

        # Feed closed manual paper trade into Behavioral Risk Guardian for discipline training
        feed_risk = self._position_feed_risk.pop(pos.position_id, True)
        if pos.source == "MANUAL" and feed_risk:
            risk_order = TradeOrder(
                order_id=trade.trade_id,
                symbol=f"{trade.symbol} [PAPER]",
                transaction_type=trade.side,
                quantity=trade.quantity,
                price=trade.exit_price,
                pnl=trade.net_pnl,
                capital_allocated=max(pos.margin_used, 1.0),
                timestamp=trade.closed_at,
            )
            await risk_engine.record_trade(risk_order, user_id=user_id)

        await self._broadcast_update(user_id, force=True)
        return trade

    # ---------------- Automated Strategy Forward-Testing ----------------

    async def start_strategy(self, req: PaperStrategyRequest, user_id: str = "trader_default") -> PaperStrategyState:
        self._ensure_loaded(user_id)
        compiled = compile_strategy(req.prompt)
        ref_price = self._get_reference_price(req.symbol)
        # If Upstox live feed is connected, warm up EMA/VWAP/SuperTrend/RSI from real intraday NSE candles
        if upstox_client.is_authenticated and market_feed.active_provider == "upstox":
            try:
                hist = await upstox_client.fetch_intraday_candles(req.symbol, interval="1minute")
                if hist:
                    self.candle_agg.seed_historical_candles(req.symbol, req.timeframe_seconds, hist)
            except Exception as exc:
                logger.debug(f"Upstox candle warmup skipped for {req.symbol}: {exc}")
        # Seed / refresh current indicators for this (symbol, timeframe)
        self.candle_agg.update(req.symbol, req.timeframe_seconds, ref_price)
        indicators = self.candle_agg.get_indicators(req.symbol, req.timeframe_seconds)

        sl_pct = compiled.stop_loss_pct if compiled.stop_loss_pct is not None else req.stop_loss_pct
        tgt_pct = compiled.target_pct if compiled.target_pct is not None else req.target_pct
        tsl_pct = compiled.trailing_sl_pct if compiled.trailing_sl_pct is not None else req.trailing_sl_pct

        strat = PaperStrategyState(
            strategy_id=f"pstrat_{uuid.uuid4().hex[:8]}",
            name=compiled.name,
            direction=compiled.direction,
            prompt=req.prompt,
            parsed_rule_summary=compiled.description,
            symbol=req.symbol,
            timeframe_seconds=req.timeframe_seconds,
            status="RUNNING",
            capital_allocation=req.capital_allocation,
            risk_per_trade_pct=req.risk_per_trade_pct,
            stop_loss_pct=sl_pct,
            target_pct=tgt_pct,
            trailing_sl_pct=tsl_pct,
            slippage_pct=req.slippage_pct,
            auto_square_off_ist=req.auto_square_off_ist,
            backtest_win_rate_pct=req.backtest_win_rate_pct,
            latest_indicators=indicators,
            last_signal=f"LIVE ({compiled.direction}) — Scanning ticks for entry signal",
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        self._strategy_rules[strat.strategy_id] = compiled
        self.strategies[user_id].insert(0, strat)
        local_db.upsert_paper_strategy(user_id, strat.model_dump())
        await self._broadcast_update(user_id, force=True)
        return strat

    async def set_strategy_status(
        self,
        strategy_id: str,
        new_status: str,
        user_id: str = "trader_default",
        close_open_positions: bool = False,
    ) -> PaperStrategyState:
        self._ensure_loaded(user_id)
        target = None
        for s in self.strategies.get(user_id, []):
            if s.strategy_id == strategy_id:
                target = s
                break
        if target is None:
            raise KeyError(f"Paper strategy '{strategy_id}' not found.")

        target.status = new_status
        if new_status == "PAUSED":
            target.last_signal = "PAUSED by user"
        elif new_status == "RUNNING":
            target.last_signal = "RESUMED — Scanning live ticks"
        elif new_status == "STOPPED":
            target.last_signal = "STOPPED"

        if close_open_positions:
            open_for_strat = [
                p.position_id for p in self.open_positions.get(user_id, [])
                if p.strategy_id == strategy_id
            ]
            for pid in open_for_strat:
                await self.close_position(pid, user_id=user_id, exit_reason="STRATEGY_STOPPED")

        local_db.upsert_paper_strategy(user_id, target.model_dump())
        await self._broadcast_update(user_id, force=True)
        return target

    # ---------------- Real-Time Tick Processor ----------------

    async def process_tick(self, tick: TickData, now_ts: Optional[float] = None):
        """
        Core tick evaluation loop:
        1. Updates LTP map
        2. Evaluates pending LIMIT orders
        3. Updates MTM, Trailing SL, SL/Target & 15:15 IST square-off on open positions
        4. Updates live candles & triggers RUNNING strategy entries
        5. Broadcasts throttled PAPER_UPDATE over WebSocket when active
        """
        self.latest_prices[tick.symbol] = tick.ltp
        ts = now_ts if now_ts is not None else time.time()
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        is_square_off_window = (ist_now.hour == 15 and 15 <= ist_now.minute <= 30)

        for user_id in list(self.accounts.keys()):
            had_activity = False

            # 1. Evaluate pending LIMIT orders for this symbol
            pending = self.pending_orders.get(user_id, [])
            remaining_pending = []
            for pord in pending:
                if pord.symbol != tick.symbol:
                    remaining_pending.append(pord)
                    continue
                triggered = (
                    (pord.side == "BUY" and tick.ltp <= pord.limit_price) or
                    (pord.side == "SELL" and tick.ltp >= pord.limit_price)
                )
                if triggered:
                    try:
                        self._open_position(
                            user_id=user_id,
                            symbol=pord.symbol,
                            side=pord.side,
                            quantity=pord.quantity,
                            ref_price=pord.limit_price,
                            stop_loss_pct=pord.stop_loss_pct,
                            target_pct=pord.target_pct,
                            trailing_sl_pct=pord.trailing_sl_pct,
                            slippage_pct=pord.slippage_pct,
                            source="MANUAL",
                            strategy_id=None,
                            feed_risk_guardian=pord.feed_risk_guardian,
                        )
                        had_activity = True
                    except ValueError as exc:
                        logger.warning(f"Pending limit order {pord.order_id} skipped: {exc}")
                else:
                    remaining_pending.append(pord)
            self.pending_orders[user_id] = remaining_pending

            # 2. Mark-to-market & evaluate exits for open positions
            to_close: List[Tuple[str, str, float]] = []
            for pos in self.open_positions.get(user_id, []):
                if pos.symbol != tick.symbol:
                    continue
                self._refresh_position_mtm(pos, tick.ltp)
                had_activity = True

                # Update Trailing SL dynamically as price moves in our favor
                if pos.trailing_sl_pct:
                    if pos.side == "BUY":
                        candidate_sl = round(tick.ltp * (1.0 - pos.trailing_sl_pct / 100.0), 2)
                        if pos.stop_loss_price is None or candidate_sl > pos.stop_loss_price:
                            pos.stop_loss_price = candidate_sl
                    else:
                        candidate_sl = round(tick.ltp * (1.0 + pos.trailing_sl_pct / 100.0), 2)
                        if pos.stop_loss_price is None or candidate_sl < pos.stop_loss_price:
                            pos.stop_loss_price = candidate_sl

                # Check Target / Stop-Loss triggers
                if pos.side == "BUY":
                    if pos.target_price and tick.ltp >= pos.target_price:
                        to_close.append((pos.position_id, "TARGET_HIT", pos.target_price))
                    elif pos.stop_loss_price and tick.ltp <= pos.stop_loss_price:
                        reason = "TRAILING_SL_HIT" if pos.trailing_sl_pct else "STOP_LOSS_HIT"
                        to_close.append((pos.position_id, reason, pos.stop_loss_price))
                else:
                    if pos.target_price and tick.ltp <= pos.target_price:
                        to_close.append((pos.position_id, "TARGET_HIT", pos.target_price))
                    elif pos.stop_loss_price and tick.ltp >= pos.stop_loss_price:
                        reason = "TRAILING_SL_HIT" if pos.trailing_sl_pct else "STOP_LOSS_HIT"
                        to_close.append((pos.position_id, reason, pos.stop_loss_price))

                # Check 15:15 IST intraday auto-square-off for strategy positions
                if is_square_off_window and pos.strategy_id and all(x[0] != pos.position_id for x in to_close):
                    parent = next((s for s in self.strategies.get(user_id, []) if s.strategy_id == pos.strategy_id), None)
                    if parent and parent.auto_square_off_ist:
                        to_close.append((pos.position_id, "SESSION_CLOSE", tick.ltp))

            for pid, reason, exit_px in to_close:
                await self.close_position(pid, user_id=user_id, exit_reason=reason, exit_ltp=exit_px)

            # 3. Evaluate RUNNING strategies on this symbol
            running_strats = [
                s for s in self.strategies.get(user_id, [])
                if s.status == "RUNNING" and s.symbol == tick.symbol
            ]
            if running_strats:
                had_activity = True
                # Group by timeframe so each (symbol, tf) updates once per tick
                tf_updates: Dict[int, Tuple[bool, Dict[str, float], Dict[str, float]]] = {}
                for strat in running_strats:
                    if strat.timeframe_seconds not in tf_updates:
                        tf_updates[strat.timeframe_seconds] = self.candle_agg.update(
                            tick.symbol, strat.timeframe_seconds, tick.ltp, now_ts=ts
                        )
                    candle_closed, prev_ind, curr_ind = tf_updates[strat.timeframe_seconds]
                    strat.latest_indicators = curr_ind

                    # Skip new entries during 15:15-15:30 IST square-off window
                    if is_square_off_window and strat.auto_square_off_ist:
                        continue

                    # Skip if strategy already has an open position
                    already_open = any(p.strategy_id == strat.strategy_id for p in self.open_positions.get(user_id, []))
                    if already_open or not prev_ind or not curr_ind:
                        continue

                    # Evaluate compiled Long/Short multi-indicator rule on live ticks
                    compiled = self._strategy_rules.get(strat.strategy_id) or compile_strategy(strat.prompt, allow_llm=False)
                    ist_hhmm = ist_now.strftime("%H:%M")
                    if evaluate_compiled_conditions(
                        rule=compiled,
                        prev_ind=prev_ind,
                        curr_ind=curr_ind,
                        timestamp_str=ist_hhmm,
                        require_candle_close_for_level_only=True,
                        candle_closed=candle_closed,
                    ):
                        risk_amt = strat.capital_allocation * (strat.risk_per_trade_pct / 100.0)
                        sl_dist = max(tick.ltp * (strat.stop_loss_pct / 100.0), 1.0)
                        qty_by_risk = max(1, int(risk_amt / sl_dist))
                        # Cap qty so margin stays within strategy's capital allocation
                        max_qty_by_alloc = max(1, int(strat.capital_allocation / max(tick.ltp * INTRADAY_MARGIN_FACTOR, 1.0)))
                        qty = min(qty_by_risk, max_qty_by_alloc)
                        side = compiled.direction
                        try:
                            pos = self._open_position(
                                user_id=user_id,
                                symbol=strat.symbol,
                                side=side,
                                quantity=qty,
                                ref_price=tick.ltp,
                                stop_loss_pct=strat.stop_loss_pct,
                                target_pct=strat.target_pct,
                                trailing_sl_pct=strat.trailing_sl_pct,
                                slippage_pct=strat.slippage_pct,
                                source="STRATEGY",
                                strategy_id=strat.strategy_id,
                                feed_risk_guardian=False,
                            )
                            strat.last_signal = f"ENTRY {side} {qty} @ ₹{pos.entry_price:.2f} (SL ₹{pos.stop_loss_price} / Tgt ₹{pos.target_price})"
                            local_db.upsert_paper_strategy(user_id, strat.model_dump())
                            await notification_service.notify(
                                title=f"Paper Bot Entry: {strat.symbol}",
                                message=f"{strat.name} {side} {qty} @ ₹{pos.entry_price:.2f} (SL ₹{pos.stop_loss_price} / Tgt ₹{pos.target_price})",
                                subtitle="Live Paper Trading",
                            )
                            await self._broadcast_update(user_id, force=True)
                        except ValueError as exc:
                            strat.last_signal = f"Signal skipped ({exc})"

            if had_activity:
                await self._broadcast_update(user_id, force=False)

    # ---------------- Portfolio Summary, Reset & CSV Export ----------------

    def get_portfolio_summary(self, user_id: str = "trader_default") -> PaperPortfolioSummary:
        self._ensure_loaded(user_id)
        acc = self.accounts[user_id]
        positions = [self._refresh_position_mtm(p) for p in self.open_positions.get(user_id, [])]
        pending = list(self.pending_orders.get(user_id, []))
        trades = list(reversed(self.closed_trades.get(user_id, [])[-50:]))
        strats = self.strategies.get(user_id, [])
        for s in strats:
            ind = self.candle_agg.get_indicators(s.symbol, s.timeframe_seconds)
            if ind:
                s.latest_indicators = ind

        margin_used = round(sum(p.margin_used for p in positions), 2)
        unrealized_pnl = round(sum(p.unrealized_pnl for p in positions), 2)
        total_equity = round(acc["cash_balance"] + margin_used + unrealized_pnl, 2)
        total_return_pct = round(
            ((total_equity - acc["initial_capital"]) / max(acc["initial_capital"], 1.0)) * 100.0, 2
        )

        all_closed = self.closed_trades.get(user_id, [])
        wins = sum(1 for t in all_closed if t.net_pnl > 0)
        win_rate = round((wins / len(all_closed)) * 100.0, 1) if all_closed else 0.0

        return PaperPortfolioSummary(
            user_id=user_id,
            initial_capital=acc["initial_capital"],
            cash_balance=acc["cash_balance"],
            margin_used=margin_used,
            realized_gross_pnl=acc["realized_gross_pnl"],
            total_charges=acc["total_charges"],
            realized_net_pnl=acc["realized_net_pnl"],
            unrealized_pnl=unrealized_pnl,
            total_equity=total_equity,
            total_return_pct=total_return_pct,
            total_closed_trades=len(all_closed),
            win_rate_pct=win_rate,
            open_positions=positions,
            pending_orders=pending,
            recent_trades=trades,
            active_strategies=strats,
            market_prices=dict(self.latest_prices),
            updated_at=datetime.now(timezone.utc).isoformat(),
        )

    def get_strategies(self, user_id: str = "trader_default") -> List[PaperStrategyState]:
        return self.get_portfolio_summary(user_id).active_strategies

    async def get_live_candles_payload(
        self,
        symbol: str = "NIFTY 50",
        timeframe_seconds: int = 60,
        limit: int = 120,
        user_id: str = "trader_default",
    ) -> dict:
        """Returns live OHLC + EMA/VWAP candle series plus open virtual positions for chart lines."""
        self._ensure_loaded(user_id)
        ref_price = self._get_reference_price(symbol)
        # Seed from Upstox if connected and candles not yet initialized
        if (symbol, timeframe_seconds) not in self.candle_agg._bars and upstox_client.is_authenticated and market_feed.active_provider == "upstox":
            try:
                hist = await upstox_client.fetch_intraday_candles(symbol, interval="1minute")
                if hist:
                    self.candle_agg.seed_historical_candles(symbol, timeframe_seconds, hist)
            except Exception:
                pass
        candles = self.candle_agg.get_candle_series(symbol, timeframe_seconds, ref_price, limit=limit)
        open_pos = [
            p.model_dump()
            for p in self.open_positions.get(user_id, [])
            if p.symbol == symbol
        ]
        return {
            "symbol": symbol,
            "timeframe_seconds": timeframe_seconds,
            "ltp": ref_price,
            "candles": candles,
            "open_positions": open_pos,
        }

    async def deploy_options_legs(
        self,
        strategy_name: str,
        underlying: str,
        legs: list,
        net_credit_debit: float,
        user_id: str = "trader_default",
    ) -> dict:
        """Opens every leg of a multi-leg F&O options strategy inside the virtual paper portfolio."""
        self._ensure_loaded(user_id)
        opened = []
        for leg in legs:
            self.latest_prices[leg.symbol] = leg.premium
            pos = self._open_position(
                user_id=user_id,
                symbol=leg.symbol,
                side=leg.action,
                quantity=leg.quantity,
                ref_price=leg.premium,
                stop_loss_pct=None,
                target_pct=None,
                trailing_sl_pct=None,
                slippage_pct=0.05,
                source="MANUAL",
                strategy_id=None,
                feed_risk_guardian=True,
            )
            opened.append(pos.model_dump())

        await self._broadcast_update(user_id, force=True)
        return {
            "strategy_name": strategy_name,
            "underlying": underlying,
            "legs_deployed": len(opened),
            "positions": opened,
            "net_credit_debit": net_credit_debit,
            "message": f"Deployed {strategy_name} ({len(opened)} legs on {underlying}) into Paper Trading portfolio.",
        }

    async def reset_account(self, initial_capital: float = 500000.0, user_id: str = "trader_default") -> PaperPortfolioSummary:
        local_db.clear_paper_data(user_id)
        self.accounts[user_id] = {
            "user_id": user_id,
            "initial_capital": round(initial_capital, 2),
            "cash_balance": round(initial_capital, 2),
            "realized_gross_pnl": 0.0,
            "total_charges": 0.0,
            "realized_net_pnl": 0.0,
        }
        self.open_positions[user_id] = []
        self.pending_orders[user_id] = []
        self.closed_trades[user_id] = []
        self.strategies[user_id] = []
        self._save_account(user_id)
        await self._broadcast_update(user_id, force=True)
        return self.get_portfolio_summary(user_id)

    def export_trades_csv(self, user_id: str = "trader_default") -> str:
        self._ensure_loaded(user_id)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "trade_id", "opened_at", "closed_at", "symbol", "side", "quantity",
            "entry_price", "exit_price", "gross_pnl", "charges", "net_pnl",
            "return_pct", "exit_reason", "source", "strategy_id"
        ])
        for t in self.closed_trades.get(user_id, []):
            writer.writerow([
                t.trade_id, t.opened_at, t.closed_at, t.symbol, t.side, t.quantity,
                t.entry_price, t.exit_price, t.gross_pnl, t.charges, t.net_pnl,
                t.return_pct, t.exit_reason, t.source, t.strategy_id or ""
            ])
        return buf.getvalue()

    async def _broadcast_update(self, user_id: str, force: bool = False):
        now = time.time()
        if not force and (now - self._last_broadcast_ts) < 0.5:
            return
        self._last_broadcast_ts = now
        summary = self.get_portfolio_summary(user_id)
        msg = StreamMessage(
            type="PAPER_UPDATE",
            data=summary.model_dump(),
            timestamp=summary.updated_at,
            latency_ms=0.4,
            is_delayed=False,
        )
        await market_feed.broadcast(msg)


paper_engine = PaperTradingEngine()
