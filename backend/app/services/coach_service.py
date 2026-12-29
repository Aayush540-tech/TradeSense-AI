import asyncio
from datetime import datetime, timezone, timedelta
import logging
from typing import Any, Dict, List, Optional
from google.genai import types

from app.core.config import settings
from app.core.database import local_db
from app.core.guardrails import MANDATORY_SYSTEM_PROMPT
from app.schemas.analytics import (
    AnalyticsOverviewResponse,
    CoachDebriefRequest,
    CoachDebriefResponse,
    HourlyPerformanceBucket,
    StrategyDriftItem,
    SymbolPerformanceItem,
)
from app.services.gemini_service import gemini_service
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine
from app.services.upstox_service import upstox_client

logger = logging.getLogger(__name__)

IST_TZ = timezone(timedelta(hours=5, minutes=30))

SESSION_BUCKETS = [
    "09:15–10:00",
    "10:00–12:00",
    "12:00–14:00",
    "14:00–15:30",
    "After-Hours / Sim",
]


def _parse_ist_datetime(ts_str: Optional[str]) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(IST_TZ)
    except Exception:
        return None


def _classify_ist_window(ts_str: Optional[str]) -> str:
    dt = _parse_ist_datetime(ts_str)
    if dt is None:
        return "After-Hours / Sim"
    mins = dt.hour * 60 + dt.minute
    if 9 * 60 + 15 <= mins < 10 * 60:
        return "09:15–10:00"
    if 10 * 60 <= mins < 12 * 60:
        return "10:00–12:00"
    if 12 * 60 <= mins < 14 * 60:
        return "12:00–14:00"
    if 14 * 60 <= mins <= 15 * 60 + 30:
        return "14:00–15:30"
    return "After-Hours / Sim"


class TradingCoachService:
    """
    Phase P7 End-of-Day AI Trading Coach & Performance Analytics Engine.
    Combines Risk Guardian journal trades, behavioral alerts, discipline history,
    and closed Paper Trades from local SQLite to diagnose emotional tilt cost,
    hour-of-day edge, and Backtest vs. Live Forward-Test strategy drift.
    """

    def compute_overview(self, user_id: str = "trader_default", days: int = 30) -> AnalyticsOverviewResponse:
        # Collect trades from Risk Guardian (excluding [PAPER] duplicates already in paper_trades)
        risk_trades = [
            t for t in risk_engine.get_trades(user_id=user_id, limit=500)
            if "[PAPER]" not in t.symbol
        ]
        paper_summary = paper_engine.get_portfolio_summary(user_id=user_id)
        paper_trades = paper_summary.recent_trades
        alerts = risk_engine.get_recent_alerts(user_id=user_id)
        history = risk_engine.get_history(user_id=user_id, days=days)

        # Unified normalized records
        unified: List[Dict[str, Any]] = []
        for t in risk_trades:
            unified.append({
                "symbol": t.symbol,
                "pnl": float(t.pnl or 0.0),
                "timestamp": t.timestamp,
                "source": "JOURNAL",
            })
        for pt in paper_trades:
            unified.append({
                "symbol": pt.symbol,
                "pnl": float(pt.net_pnl),
                "timestamp": pt.closed_at,
                "source": f"PAPER_{pt.source}",
            })

        total_trades = len(unified)
        pnls = [u["pnl"] for u in unified]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]

        combined_net = round(sum(pnls), 2)
        win_rate = round((len(wins) / max(total_trades, 1)) * 100.0, 1) if total_trades else 0.0
        gross_profit = sum(wins)
        gross_loss = abs(sum(losses))
        profit_factor = round(gross_profit / max(gross_loss, 1.0), 2) if gross_loss > 0 else (2.5 if gross_profit > 0 else 0.0)
        avg_win = round(sum(wins) / len(wins), 2) if wins else 0.0
        avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
        best_trade = round(max(pnls), 2) if pnls else 0.0
        worst_trade = round(min(pnls), 2) if pnls else 0.0

        # Average discipline score from daily snapshots (fallback to current scorecard)
        if history:
            avg_disc = round(sum(h.discipline_score for h in history) / len(history), 1)
        else:
            avg_disc = float(risk_engine.get_scorecard(user_id=user_id).discipline_score)

        # Calculate Emotional Tilt Cost (losses on trades within 30 minutes of any risk alert)
        alert_times = [dt for dt in (_parse_ist_datetime(a.timestamp) for a in alerts) if dt is not None]
        tilt_cost = 0.0
        for u in unified:
            if u["pnl"] >= 0:
                continue
            tdt = _parse_ist_datetime(u["timestamp"])
            if tdt and any(abs((tdt - at).total_seconds()) <= 1800 for at in alert_times):
                tilt_cost += abs(u["pnl"])
        tilt_cost = round(tilt_cost, 2)

        # Hourly IST bucket breakdown
        bucket_map: Dict[str, List[float]] = {w: [] for w in SESSION_BUCKETS}
        for u in unified:
            w = _classify_ist_window(u["timestamp"])
            bucket_map[w].append(u["pnl"])

        hourly_breakdown: List[HourlyPerformanceBucket] = []
        active_buckets: List[HourlyPerformanceBucket] = []
        for w in SESSION_BUCKETS:
            vals = bucket_map[w]
            w_cnt = len(vals)
            w_wins = sum(1 for v in vals if v > 0)
            b = HourlyPerformanceBucket(
                window=w,
                trade_count=w_cnt,
                wins=w_wins,
                win_rate_pct=round((w_wins / w_cnt) * 100.0, 1) if w_cnt else 0.0,
                net_pnl=round(sum(vals), 2),
            )
            hourly_breakdown.append(b)
            if w_cnt > 0:
                active_buckets.append(b)

        best_window = max(active_buckets, key=lambda b: b.net_pnl).window if active_buckets else None
        worst_window = min(active_buckets, key=lambda b: b.net_pnl).window if active_buckets else None

        # Strategy Backtest vs Live Forward-Test Drift
        strategy_drift: List[StrategyDriftItem] = []
        for s in paper_summary.active_strategies:
            drift = None
            if s.backtest_win_rate_pct is not None and s.live_trades > 0:
                drift = round(s.win_rate_pct - s.backtest_win_rate_pct, 1)
            strategy_drift.append(
                StrategyDriftItem(
                    strategy_id=s.strategy_id,
                    name=s.name,
                    symbol=s.symbol,
                    direction=s.direction,
                    status=s.status,
                    live_trades=s.live_trades,
                    live_win_rate_pct=s.win_rate_pct,
                    backtest_win_rate_pct=s.backtest_win_rate_pct,
                    drift_pct=drift,
                    realized_net_pnl=s.realized_net_pnl,
                )
            )

        # Symbol breakdown
        sym_map: Dict[str, List[float]] = {}
        for u in unified:
            sym_map.setdefault(u["symbol"], []).append(u["pnl"])
        symbol_breakdown = sorted(
            [
                SymbolPerformanceItem(
                    symbol=sym,
                    trade_count=len(vals),
                    win_rate_pct=round((sum(1 for v in vals if v > 0) / len(vals)) * 100.0, 1),
                    net_pnl=round(sum(vals), 2),
                )
                for sym, vals in sym_map.items()
            ],
            key=lambda x: x.net_pnl,
            reverse=True,
        )

        return AnalyticsOverviewResponse(
            user_id=user_id,
            total_trades=total_trades,
            journal_trades=len(risk_trades),
            paper_trades=len(paper_trades),
            combined_net_pnl=combined_net,
            combined_win_rate_pct=win_rate,
            profit_factor=profit_factor,
            avg_win_inr=avg_win,
            avg_loss_inr=avg_loss,
            best_trade_inr=best_trade,
            worst_trade_inr=worst_trade,
            avg_discipline_score=avg_disc,
            total_alerts=len(alerts),
            emotional_tilt_cost_inr=tilt_cost,
            best_window=best_window,
            worst_window=worst_window,
            hourly_breakdown=hourly_breakdown,
            strategy_drift=strategy_drift,
            symbol_breakdown=symbol_breakdown,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    def generate_debrief(self, req: CoachDebriefRequest, user_id: str = "trader_default") -> CoachDebriefResponse:
        ov = self.compute_overview(user_id=user_id, days=req.days)

        strengths: List[str] = []
        mistakes: List[str] = []
        actions: List[str] = []

        if ov.total_trades == 0:
            headline = "No closed trades yet — start paper-testing a setup to unlock personalized coaching."
            strengths.append("Clean slate with 100/100 Emotional Discipline baseline.")
            mistakes.append("No behavioral infractions recorded yet.")
            actions.append("Deploy at least one Long or Short rule in Paper Trading Desk before risking live capital.")
            actions.append("Set your exact daily max drawdown limit inside Risk Guardian before 09:15 IST.")
        else:
            if ov.combined_net_pnl >= 0:
                headline = f"Constructive edge: Net +₹{ov.combined_net_pnl:,.2f} across {ov.total_trades} trades ({ov.combined_win_rate_pct}% WR, PF {ov.profit_factor})."
            else:
                headline = f"Drawdown review needed: Net -₹{abs(ov.combined_net_pnl):,.2f} across {ov.total_trades} trades ({ov.combined_win_rate_pct}% WR)."

            if ov.combined_win_rate_pct >= 50.0:
                strengths.append(f"Solid execution accuracy at {ov.combined_win_rate_pct}% win rate across {ov.total_trades} closed trades.")
            if ov.best_window:
                strengths.append(f"Strongest trading window: {ov.best_window} IST — concentrate size during this regime.")
            if ov.avg_discipline_score >= 85.0:
                strengths.append(f"High emotional discipline maintained (avg score {ov.avg_discipline_score}/100).")
            if not strengths:
                strengths.append("Consistent trade logging gives objective data to refine entry timing and stops.")

            if ov.emotional_tilt_cost_inr > 0:
                mistakes.append(f"Emotional tilt cost you ₹{ov.emotional_tilt_cost_inr:,.2f} in losses near behavioral alert events.")
            if ov.total_alerts > 0:
                mistakes.append(f"{ov.total_alerts} behavioral risk alert(s) triggered (revenge/sizing/drawdown).")
            if ov.worst_window and ov.worst_window != ov.best_window:
                mistakes.append(f"Weakest performance observed during {ov.worst_window} IST session.")
            if abs(ov.avg_loss_inr) > max(ov.avg_win_inr, 1.0) and ov.avg_loss_inr < 0:
                mistakes.append(f"Asymmetric risk-reward: average loss (₹{abs(ov.avg_loss_inr):,.0f}) exceeds average win (₹{ov.avg_win_inr:,.0f}).")
            if not mistakes:
                mistakes.append("No major tilt or risk-reward leaks detected in this sample.")

            actions.append("Respect the 15-minute cooldown automatically after 2 consecutive losses.")
            if ov.worst_window == "09:15–10:00":
                actions.append("Add 'after 09:30' time-window filter to your strategies to skip opening-bell whipsaws.")
            else:
                actions.append("Keep per-trade risk capped at 1%–2% of equity and enforce Trailing SL on winners.")
            if ov.strategy_drift:
                drifted = [s for s in ov.strategy_drift if s.drift_pct is not None and s.drift_pct < -10.0]
                if drifted:
                    actions.append(f"Review live slippage on '{drifted[0].name}' (live WR trailed backtest by {drifted[0].drift_pct}%).")

        model_used = settings.GEMINI_CHAT_MODEL
        vernacular_summary = self._build_vernacular_coach_summary(req.language, ov, headline)

        # Enhance with live Gemini Coach synthesis when API key is configured
        if gemini_service.is_live and gemini_service.client:
            try:
                prompt = (
                    f"Act as a strict, calm Indian F&O trading performance coach.\n"
                    f"Trader stats ({req.days}d): Trades={ov.total_trades}, Net PnL=₹{ov.combined_net_pnl}, "
                    f"Win Rate={ov.combined_win_rate_pct}%, PF={ov.profit_factor}, "
                    f"Discipline={ov.avg_discipline_score}/100, Tilt Cost=₹{ov.emotional_tilt_cost_inr}, "
                    f"Best Window={ov.best_window}, Worst Window={ov.worst_window}.\n"
                    f"Write a concise 4-line End-of-Day coaching debrief in language '{req.language}' "
                    "focusing strictly on discipline, session timing, and risk control (no buy/sell signals)."
                )
                resp = gemini_service.client.models.generate_content(
                    model=settings.GEMINI_CHAT_MODEL,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.25,
                        system_instruction=MANDATORY_SYSTEM_PROMPT,
                    ),
                )
                if resp.text and resp.text.strip():
                    vernacular_summary = resp.text.strip()
            except Exception as exc:
                logger.debug(f"Gemini coach debrief fallback to deterministic synthesizer: {exc}")
                model_used = f"{settings.GEMINI_CHAT_MODEL} (quant-fallback)"
        else:
            model_used = f"{settings.GEMINI_CHAT_MODEL} (quant-coach)"

        return CoachDebriefResponse(
            headline_verdict=headline,
            strengths=strengths,
            mistake_patterns=mistakes,
            action_plan_tomorrow=actions,
            tilt_cost_inr=ov.emotional_tilt_cost_inr,
            best_window=ov.best_window,
            worst_window=ov.worst_window,
            vernacular_summary=vernacular_summary,
            language=req.language,
            model=model_used,
            disclaimer=settings.SEBI_DISCLAIMER_TEXT,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    @staticmethod
    def _build_vernacular_coach_summary(language: str, ov: AnalyticsOverviewResponse, headline: str) -> str:
        if language == "hi":
            return (
                f"📊 दैनिक ट्रेडिंग कोच रिपोर्ट: कुल {ov.total_trades} ट्रेड, नेट P&L ₹{ov.combined_net_pnl:,.2f} "
                f"(विन रेट {ov.combined_win_rate_pct}%)। औसत अनुशासन स्कोर {ov.avg_discipline_score}/100 है। "
                f"इमोशनल टिल्ट की लागत: ₹{ov.emotional_tilt_cost_inr:,.2f}। "
                f"कल केवल अपने सबसे मजबूत समय ({ov.best_window or '10:00–12:00'} IST) में 1-2% जोखिम नियम के साथ ट्रेड करें।"
            )
        if language == "gu":
            return (
                f"📊 દૈનિક ટ્રેડિંગ કોચ સારાંશ: કુલ {ov.total_trades} ટ્રેડ્સ, નેટ P&L ₹{ov.combined_net_pnl:,.2f} "
                f"(વિન રેટ {ov.combined_win_rate_pct}%). શિસ્ત સ્કોર {ov.avg_discipline_score}/100 અને ટિલ્ટ નુકસાન ₹{ov.emotional_tilt_cost_inr:,.2f}. "
                f"આવતીકાલે સ્ટોપ-લોસ અને 2% જોખમ મર્યાદાનું કડક પાલન કરો."
            )
        if language == "mr":
            return (
                f"📊 दैनिक ट्रेडिंग कोच अहवाल: एकूण {ov.total_trades} ट्रेड्स, निव्वळ P&L ₹{ov.combined_net_pnl:,.2f} "
                f"(विन रेट {ov.combined_win_rate_pct}%). शिस्त गुण {ov.avg_discipline_score}/100 आणि टिल्ट तोटा ₹{ov.emotional_tilt_cost_inr:,.2f}. "
                f"उद्या केवळ शिस्तबद्ध सेटअप्स आणि 1-2% जोखीम मर्यादेत ट्रेड करा."
            )
        return (
            f"{headline} Average discipline score stands at {ov.avg_discipline_score}/100 "
            f"with ₹{ov.emotional_tilt_cost_inr:,.2f} attributed to emotional tilt events. "
            f"Prioritize your highest-edge window ({ov.best_window or '10:00–12:00'} IST) and enforce stop-loss discipline tomorrow."
        )


class AutoOrderSyncManager:
    """
    Hands-free background poller for real completed Upstox orders -> Risk Guardian.
    Disabled by default; runs every N seconds during NSE market hours (09:15–15:30 IST) when toggled ON.
    """

    def __init__(self):
        self.enabled: bool = False
        self.interval_seconds: int = 30
        self.last_sync_at: Optional[str] = None
        self.total_orders_synced: int = 0
        self.last_error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None

    def get_status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "interval_seconds": self.interval_seconds,
            "last_sync_at": self.last_sync_at,
            "total_orders_synced": self.total_orders_synced,
            "last_error": self.last_error,
        }

    async def start(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def configure(self, enabled: Optional[bool] = None, interval_seconds: Optional[int] = None) -> Dict[str, Any]:
        if enabled is not None:
            self.enabled = bool(enabled)
        if interval_seconds is not None:
            self.interval_seconds = max(10, min(300, int(interval_seconds)))
        return self.get_status()

    @staticmethod
    def _is_nse_market_hours() -> bool:
        now_ist = datetime.now(IST_TZ)
        if now_ist.weekday() >= 5:
            return False
        mins = now_ist.hour * 60 + now_ist.minute
        return (9 * 60 + 15) <= mins <= (15 * 60 + 30)

    async def sync_once(self, user_id: str = "trader_default") -> int:
        if not upstox_client.is_authenticated:
            return 0
        orders = await upstox_client.fetch_completed_orders()
        for order in orders:
            await risk_engine.record_trade(order, user_id=user_id)
        self.total_orders_synced += len(orders)
        self.last_sync_at = datetime.now(timezone.utc).isoformat()
        self.last_error = None
        return len(orders)

    async def _loop(self):
        while True:
            try:
                await asyncio.sleep(self.interval_seconds)
                if self.enabled and upstox_client.is_authenticated and self._is_nse_market_hours():
                    await self.sync_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.last_error = str(exc)
                logger.debug(f"Auto order sync cycle skipped: {exc}")


coach_service = TradingCoachService()
auto_order_sync = AutoOrderSyncManager()
