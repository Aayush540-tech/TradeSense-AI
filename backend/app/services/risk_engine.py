import csv
import io
from datetime import datetime, timezone, timedelta
import logging
import uuid
from typing import Dict, List, Optional

from app.core.database import local_db
from app.core.redis_client import redis_client
from app.schemas.risk import (
    TradeOrder,
    PortfolioState,
    BehavioralRiskAlert,
    DisciplineScorecard,
    DailyDisciplineRecord,
)
from app.schemas.market import StreamMessage
from app.services.market_feed import market_feed
from app.services.notification_service import notification_service

logger = logging.getLogger(__name__)


class DisciplineRiskEngine:
    """
    Background Behavioral Risk Intelligence Engine with local SQLite persistence.
    Continuously monitors portfolio trades in real time, detects revenge trading,
    position sizing breaches (>10% capital), and daily max drawdown breaches,
    and persists all trades, alerts, and daily discipline scores locally.
    """

    def __init__(self):
        self.portfolios: Dict[str, PortfolioState] = {}
        self.trade_history: Dict[str, List[TradeOrder]] = {}
        self.active_alerts: Dict[str, List[BehavioralRiskAlert]] = {}
        self.cooldown_until: Dict[str, Optional[datetime]] = {}

    def _ensure_loaded(self, user_id: str):
        """Lazy-loads persisted user state from local SQLite if not cached in memory."""
        if user_id in self.portfolios:
            return

        saved_portfolio = local_db.load_portfolio(user_id)
        if saved_portfolio:
            cooldown_str = saved_portfolio.get("cooldown_until")
            self.portfolios[user_id] = PortfolioState(
                user_id=user_id,
                total_capital=saved_portfolio["total_capital"],
                available_margin=saved_portfolio["available_margin"],
                realized_pnl_today=saved_portfolio["realized_pnl_today"],
                unrealized_pnl=saved_portfolio["unrealized_pnl"],
                max_daily_drawdown_limit=saved_portfolio["max_daily_drawdown_limit"],
                total_trades_today=saved_portfolio["total_trades_today"],
            )
            self.cooldown_until[user_id] = (
                self._safe_parse_time(cooldown_str) if cooldown_str else None
            )
            self.trade_history[user_id] = [
                TradeOrder(**row) for row in local_db.load_trades(user_id)
            ]
            self.active_alerts[user_id] = [
                BehavioralRiskAlert(**row) for row in local_db.load_alerts(user_id)
            ]
        else:
            self.portfolios[user_id] = PortfolioState(user_id=user_id)
            self.trade_history[user_id] = []
            self.active_alerts[user_id] = []
            self.cooldown_until[user_id] = None

    def clear_memory_cache(self):
        """Clears in-memory cache so subsequent calls reload cleanly from SQLite."""
        self.portfolios.clear()
        self.trade_history.clear()
        self.active_alerts.clear()
        self.cooldown_until.clear()

    def _persist_portfolio_and_snapshot(self, user_id: str):
        portfolio = self.portfolios[user_id]
        cooldown = self.cooldown_until.get(user_id)
        local_db.upsert_portfolio(
            portfolio.model_dump(),
            cooldown_until=cooldown.isoformat() if cooldown else None,
        )
        scorecard = self.get_scorecard(user_id)
        # Use IST date (UTC+5:30) for Indian trading day journal
        ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
        local_db.upsert_daily_snapshot(
            user_id=user_id,
            trade_date=ist_now.strftime("%Y-%m-%d"),
            discipline_score=scorecard.discipline_score,
            risk_level=scorecard.risk_level,
            total_trades=portfolio.total_trades_today,
            realized_pnl=portfolio.realized_pnl_today,
            alerts_count=len(self.active_alerts.get(user_id, [])),
        )

    def get_portfolio(self, user_id: str = "trader_default") -> PortfolioState:
        self._ensure_loaded(user_id)
        return self.portfolios[user_id]

    def update_portfolio_settings(
        self,
        user_id: str = "trader_default",
        total_capital: Optional[float] = None,
        max_daily_drawdown_limit: Optional[float] = None,
    ) -> PortfolioState:
        """Updates and persists personal capital & daily drawdown circuit limit."""
        self._ensure_loaded(user_id)
        portfolio = self.portfolios[user_id]
        if total_capital is not None:
            portfolio.total_capital = round(total_capital, 2)
            portfolio.available_margin = round(max(0.0, total_capital + portfolio.realized_pnl_today), 2)
        if max_daily_drawdown_limit is not None:
            portfolio.max_daily_drawdown_limit = round(max_daily_drawdown_limit, 2)
        self._persist_portfolio_and_snapshot(user_id)
        return portfolio

    async def record_trade(
        self,
        order: TradeOrder,
        user_id: str = "trader_default"
    ) -> Optional[BehavioralRiskAlert]:
        """
        Ingests a trade order, updates portfolio state, persists to local SQLite,
        and evaluates behavioral risk rules.
        """
        self._ensure_loaded(user_id)
        portfolio = self.portfolios[user_id]
        trades = self.trade_history[user_id]

        order_time = self._safe_parse_time(order.timestamp)

        # Update portfolio accounting
        portfolio.total_trades_today += 1
        if order.pnl is not None:
            portfolio.realized_pnl_today = round(portfolio.realized_pnl_today + order.pnl, 2)
            portfolio.available_margin = round(
                max(0.0, portfolio.total_capital + portfolio.realized_pnl_today), 2
            )
        trades.append(order)

        # Persist trade immediately to local SQLite
        local_db.insert_trade(user_id, order.model_dump())

        # Cache latest order in Redis
        await redis_client.set_json(
            f"user:{user_id}:last_trade",
            order.model_dump(),
            ttl_seconds=86400
        )

        triggered_alert: Optional[BehavioralRiskAlert] = None

        # 1. Check Rule: Over-Leveraging (>10% of total capital in one position)
        capital_ratio = order.capital_allocated / max(portfolio.total_capital, 1.0)
        if capital_ratio > 0.10:
            pct_formatted = round(capital_ratio * 100, 1)
            triggered_alert = self._create_alert(
                user_id=user_id,
                alert_type="OVER_LEVERAGING",
                severity="WARNING",
                trigger_reason=f"Position sizing exceeded 10% rule: {pct_formatted}% of total capital allocated to {order.symbol}.",
                nudge_en=f"You committed {pct_formatted}% of your capital to a single trade. Adhere to your 2% maximum-risk parameter to prevent severe account drawdowns.",
                nudge_hi=f"आपने अपने कुल कैपिटल का {pct_formatted}% एक ही ट्रेड में लगा दिया है। भारी नुकसान से बचने के लिए प्रति ट्रेड अधिकतम 2% जोखिम नियम का पालन करें।",
                cooldown_minutes=5
            )

        # 2. Check Rule: Max Daily Drawdown Breach
        elif portfolio.realized_pnl_today <= -portfolio.max_daily_drawdown_limit:
            loss_formatted = abs(round(portfolio.realized_pnl_today, 2))
            triggered_alert = self._create_alert(
                user_id=user_id,
                alert_type="MAX_DRAWDOWN_BREACH",
                severity="CRITICAL",
                trigger_reason=f"Daily loss limit breached: -₹{loss_formatted} (Limit: -₹{portfolio.max_daily_drawdown_limit}).",
                nudge_en=f"Daily maximum loss limit breached (-₹{loss_formatted}). Terminal cooldown engaged—step away from the terminal for today to protect capital.",
                nudge_hi=f"आज का दैनिक नुकसान सीमा पार हो गया है (-₹{loss_formatted})। कृपया आज के लिए ट्रेडिंग रोकें और मानसिक शांति बनाए रखें।",
                cooldown_minutes=60
            )
            self.cooldown_until[user_id] = datetime.now(timezone.utc) + timedelta(minutes=60)

        # 3. Check Rule: Revenge Trading (>5 trades in 30 minutes following a loss)
        else:
            cutoff_30m = order_time - timedelta(minutes=30)
            recent_trades = [
                t for t in trades
                if self._safe_parse_time(t.timestamp) >= cutoff_30m
            ]
            has_earlier_loss = any((t.pnl or 0) < 0 for t in recent_trades[:-1])

            if len(recent_trades) >= 5 and has_earlier_loss:
                triggered_alert = self._create_alert(
                    user_id=user_id,
                    alert_type="REVENGE_TRADING",
                    severity="CRITICAL",
                    trigger_reason=f"Revenge trading pattern detected: {len(recent_trades)} trades executed in under 30 minutes following a loss.",
                    nudge_en="You are displaying signs of revenge trading with rapid consecutive orders after a loss. Take a 15-minute emotional cooldown to reset.",
                    nudge_hi="नुकसान के बाद आप लगातार तेजी से ट्रेड ले रहे हैं (रिवेंज ट्रेडिंग)। कृपया 15 मिनट का ब्रेक लें और अपनी रणनीति की समीक्षा करें।",
                    cooldown_minutes=15
                )
                self.cooldown_until[user_id] = datetime.now(timezone.utc) + timedelta(minutes=15)

        # Persist updated portfolio, cooldown, and daily discipline snapshot
        self._persist_portfolio_and_snapshot(user_id)

        if triggered_alert:
            await self._dispatch_alert(triggered_alert)
            return triggered_alert

        return None

    def _safe_parse_time(self, ts_str: Optional[str]) -> datetime:
        if not ts_str:
            return datetime.now(timezone.utc)
        try:
            dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return datetime.now(timezone.utc)

    def _create_alert(
        self,
        user_id: str,
        alert_type: str,
        severity: str,
        trigger_reason: str,
        nudge_en: str,
        nudge_hi: str,
        cooldown_minutes: int
    ) -> BehavioralRiskAlert:
        alert = BehavioralRiskAlert(
            alert_id=f"alt_{uuid.uuid4().hex[:8]}",
            alert_type=alert_type,
            severity=severity,
            trigger_reason=trigger_reason,
            ai_calm_nudge_en=nudge_en,
            ai_calm_nudge_hi=nudge_hi,
            cooldown_recommended_minutes=cooldown_minutes,
            timestamp=datetime.now(timezone.utc).isoformat()
        )
        self.active_alerts[user_id].append(alert)
        local_db.insert_alert(user_id, alert.model_dump())
        return alert

    async def _dispatch_alert(self, alert: BehavioralRiskAlert):
        """Dispatches alert immediately over WebSocket for instant UI popups."""
        logger.warning(f"BEHAVIORAL ALERT DISPATCHED: [{alert.alert_type}] {alert.trigger_reason}")
        msg = StreamMessage(
            type="RISK_ALERT",
            data=alert.model_dump(),
            timestamp=alert.timestamp,
            latency_ms=0.5,
            is_delayed=False
        )
        await market_feed.broadcast(msg)
        await notification_service.notify(
            title=f"TradeSense Risk Alert: {alert.alert_type}",
            message=alert.ai_calm_nudge_en,
            subtitle=f"{alert.severity} · {alert.cooldown_recommended_minutes}m Cooldown",
        )

    def get_scorecard(self, user_id: str = "trader_default") -> DisciplineScorecard:
        """
        Calculates real-time Behavioral Discipline Score (0-100) based on historical violations.
        """
        self._ensure_loaded(user_id)
        trades = self.trade_history[user_id]
        alerts = self.active_alerts[user_id]

        score = 100
        now = datetime.now(timezone.utc)

        # Count 30-min window trades
        cutoff_30m = now - timedelta(minutes=30)
        recent_30m = [t for t in trades if self._safe_parse_time(t.timestamp) >= cutoff_30m]

        # Calculate loss streak
        loss_streak = 0
        for t in reversed(trades):
            if (t.pnl or 0) < 0:
                loss_streak += 1
            else:
                break

        # Deduct score for violations
        overleveraged_count = sum(1 for a in alerts if a.alert_type == "OVER_LEVERAGING")
        revenge_count = sum(1 for a in alerts if a.alert_type == "REVENGE_TRADING")
        drawdown_count = sum(1 for a in alerts if a.alert_type == "MAX_DRAWDOWN_BREACH")

        score -= (overleveraged_count * 15)
        score -= (revenge_count * 25)
        score -= (drawdown_count * 30)
        score = max(0, min(100, score))

        # Determine risk level
        if score >= 85:
            risk_level = "SAFE"
        elif score >= 70:
            risk_level = "MODERATE"
        elif score >= 50:
            risk_level = "ELEVATED"
        else:
            risk_level = "DANGEROUS"

        # Check active cooldown
        cooldown_exp = self.cooldown_until[user_id]
        active_cooldown = False
        remaining_secs = 0
        if cooldown_exp and now < cooldown_exp:
            active_cooldown = True
            remaining_secs = int((cooldown_exp - now).total_seconds())

        # Actionable feedback
        feedback = []
        if active_cooldown:
            feedback.append(f"Cooldown active: {remaining_secs // 60}m remaining. Step away from order window.")
        if overleveraged_count > 0:
            feedback.append("Position sizing exceeded 10% limit. Cap per-trade risk to 1-2% of total equity.")
        if revenge_count > 0:
            feedback.append("Revenge trading detected today. Review trading rules and maintain a trading journal.")
        if drawdown_count > 0:
            feedback.append("Daily max drawdown limit breached. Step away from the terminal for the rest of the session.")
        if not feedback:
            feedback.append("Excellent emotional discipline maintained. Trading within mathematical risk parameters.")

        return DisciplineScorecard(
            user_id=user_id,
            discipline_score=score,
            risk_level=risk_level,
            loss_streak=loss_streak,
            rapid_trades_30m_count=len(recent_30m),
            overleveraged_trades_count=overleveraged_count,
            active_cooldown=active_cooldown,
            cooldown_remaining_seconds=remaining_secs,
            actionable_feedback=feedback,
            timestamp=now.isoformat()
        )

    def get_recent_alerts(self, user_id: str = "trader_default") -> List[BehavioralRiskAlert]:
        self._ensure_loaded(user_id)
        return list(reversed(self.active_alerts.get(user_id, [])))

    def get_trades(self, user_id: str = "trader_default", limit: int = 50) -> List[TradeOrder]:
        self._ensure_loaded(user_id)
        return list(reversed(self.trade_history.get(user_id, [])[-limit:]))

    def get_history(self, user_id: str = "trader_default", days: int = 30) -> List[DailyDisciplineRecord]:
        rows = local_db.load_history(user_id, days=days)
        return [DailyDisciplineRecord(**r) for r in rows]

    def export_trades_csv(self, user_id: str = "trader_default") -> str:
        self._ensure_loaded(user_id)
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "order_id", "timestamp", "symbol", "transaction_type",
            "quantity", "price", "capital_allocated", "pnl"
        ])
        for t in self.trade_history.get(user_id, []):
            writer.writerow([
                t.order_id, t.timestamp, t.symbol, t.transaction_type,
                t.quantity, t.price, t.capital_allocated, t.pnl or 0.0
            ])
        return buf.getvalue()

    def reset_state(self, user_id: str = "trader_default"):
        """Resets user trade history, alerts, and scorecard in memory and local SQLite."""
        local_db.clear_user_data(user_id)
        self.portfolios[user_id] = PortfolioState(user_id=user_id)
        self.trade_history[user_id] = []
        self.active_alerts[user_id] = []
        self.cooldown_until[user_id] = None


risk_engine = DisciplineRiskEngine()
