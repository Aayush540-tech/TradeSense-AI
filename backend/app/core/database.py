import logging
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)


class LocalDatabase:
    """
    Thread-safe local SQLite storage for single-user personal workstation persistence.
    Stores personal risk settings, trade journal records, triggered alerts,
    and daily discipline snapshots across server restarts.
    """

    def __init__(self, db_path: Optional[str] = None):
        self._lock = threading.RLock()
        self.db_path: str = db_path or settings.SQLITE_DB_PATH
        self._initialized: bool = False

    def reconfigure(self, db_path: str):
        """Switches database path (used by tests for isolated temporary DBs)."""
        with self._lock:
            self.db_path = db_path
            self._initialized = False
            self.init_db()

    def _connect(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(self.db_path))
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_db(self):
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS user_portfolios (
                        user_id TEXT PRIMARY KEY,
                        total_capital REAL NOT NULL,
                        available_margin REAL NOT NULL,
                        realized_pnl_today REAL NOT NULL,
                        unrealized_pnl REAL NOT NULL,
                        max_daily_drawdown_limit REAL NOT NULL,
                        total_trades_today INTEGER NOT NULL,
                        cooldown_until TEXT,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS risk_trades (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT NOT NULL,
                        order_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        transaction_type TEXT NOT NULL,
                        quantity INTEGER NOT NULL,
                        price REAL NOT NULL,
                        pnl REAL NOT NULL,
                        capital_allocated REAL NOT NULL,
                        timestamp TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_risk_trades_user_ts
                        ON risk_trades (user_id, timestamp);

                    CREATE TABLE IF NOT EXISTS risk_alerts (
                        alert_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        alert_type TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        trigger_reason TEXT NOT NULL,
                        ai_calm_nudge_en TEXT NOT NULL,
                        ai_calm_nudge_hi TEXT NOT NULL,
                        cooldown_recommended_minutes INTEGER NOT NULL,
                        timestamp TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_risk_alerts_user_ts
                        ON risk_alerts (user_id, timestamp);

                    CREATE TABLE IF NOT EXISTS discipline_history (
                        user_id TEXT NOT NULL,
                        trade_date TEXT NOT NULL,
                        discipline_score INTEGER NOT NULL,
                        risk_level TEXT NOT NULL,
                        total_trades INTEGER NOT NULL,
                        realized_pnl REAL NOT NULL,
                        alerts_count INTEGER NOT NULL,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (user_id, trade_date)
                    );

                    CREATE TABLE IF NOT EXISTS paper_accounts (
                        user_id TEXT PRIMARY KEY,
                        initial_capital REAL NOT NULL,
                        cash_balance REAL NOT NULL,
                        realized_gross_pnl REAL NOT NULL,
                        total_charges REAL NOT NULL,
                        realized_net_pnl REAL NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS paper_positions (
                        position_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        side TEXT NOT NULL,
                        quantity INTEGER NOT NULL,
                        entry_price REAL NOT NULL,
                        current_price REAL NOT NULL,
                        stop_loss_price REAL,
                        target_price REAL,
                        trailing_sl_pct REAL,
                        margin_used REAL NOT NULL,
                        entry_charges REAL NOT NULL,
                        source TEXT NOT NULL,
                        strategy_id TEXT,
                        opened_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_paper_positions_user
                        ON paper_positions (user_id);

                    CREATE TABLE IF NOT EXISTS paper_trades (
                        trade_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        position_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        side TEXT NOT NULL,
                        quantity INTEGER NOT NULL,
                        entry_price REAL NOT NULL,
                        exit_price REAL NOT NULL,
                        gross_pnl REAL NOT NULL,
                        charges REAL NOT NULL,
                        net_pnl REAL NOT NULL,
                        return_pct REAL NOT NULL,
                        exit_reason TEXT NOT NULL,
                        source TEXT NOT NULL,
                        strategy_id TEXT,
                        opened_at TEXT NOT NULL,
                        closed_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_paper_trades_user_ts
                        ON paper_trades (user_id, closed_at);

                    CREATE TABLE IF NOT EXISTS paper_strategies (
                        strategy_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        parsed_rule_summary TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        timeframe_seconds INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        capital_allocation REAL NOT NULL,
                        risk_per_trade_pct REAL NOT NULL,
                        stop_loss_pct REAL NOT NULL,
                        target_pct REAL NOT NULL,
                        trailing_sl_pct REAL,
                        slippage_pct REAL NOT NULL,
                        auto_square_off_ist INTEGER NOT NULL,
                        live_trades INTEGER NOT NULL,
                        winning_trades INTEGER NOT NULL,
                        realized_net_pnl REAL NOT NULL,
                        backtest_win_rate_pct REAL,
                        last_signal TEXT,
                        started_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_paper_strategies_user
                        ON paper_strategies (user_id);

                    CREATE TABLE IF NOT EXISTS broker_tokens (
                        provider TEXT PRIMARY KEY,
                        access_token TEXT NOT NULL,
                        user_name TEXT,
                        user_email TEXT,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS saved_strategies (
                        strategy_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        direction TEXT NOT NULL,
                        compiled_json TEXT NOT NULL,
                        stop_loss_pct REAL NOT NULL,
                        target_pct REAL NOT NULL,
                        trailing_sl_pct REAL,
                        last_win_rate_pct REAL,
                        last_sharpe REAL,
                        last_return_pct REAL,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_saved_strategies_user
                        ON saved_strategies (user_id, updated_at);

                    CREATE TABLE IF NOT EXISTS custom_watchlist (
                        symbol TEXT PRIMARY KEY,
                        instrument_key TEXT NOT NULL,
                        base_price REAL NOT NULL,
                        added_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS price_alerts (
                        alert_id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        alert_kind TEXT NOT NULL,
                        metric TEXT NOT NULL,
                        operator TEXT NOT NULL,
                        threshold REAL NOT NULL,
                        note TEXT,
                        status TEXT NOT NULL,
                        repeating INTEGER NOT NULL,
                        cooldown_seconds INTEGER NOT NULL,
                        trigger_count INTEGER NOT NULL,
                        last_value REAL,
                        last_triggered_at TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_price_alerts_user_status
                        ON price_alerts (user_id, status);

                    CREATE TABLE IF NOT EXISTS morning_briefs (
                        brief_key TEXT PRIMARY KEY,
                        trade_date TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        generated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_morning_briefs_date
                        ON morning_briefs (trade_date DESC);

                    CREATE TABLE IF NOT EXISTS oi_snapshots (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        underlying TEXT NOT NULL,
                        spot_price REAL NOT NULL,
                        total_ce_oi INTEGER NOT NULL,
                        total_pe_oi INTEGER NOT NULL,
                        pcr REAL NOT NULL,
                        atm_iv REAL NOT NULL,
                        max_pain_strike REAL NOT NULL,
                        call_wall REAL NOT NULL,
                        put_wall REAL NOT NULL,
                        captured_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_oi_snapshots_underlying_ts
                        ON oi_snapshots (underlying, captured_at);
                    """
                )
            self._initialized = True
            logger.info(f"Local SQLite database initialized at {self.db_path}")

    def _ensure_init(self):
        if not self._initialized:
            self.init_db()

    # ---------------- Portfolio ----------------

    def upsert_portfolio(self, portfolio_dict: Dict[str, Any], cooldown_until: Optional[str] = None):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO user_portfolios (
                        user_id, total_capital, available_margin, realized_pnl_today,
                        unrealized_pnl, max_daily_drawdown_limit, total_trades_today,
                        cooldown_until, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        total_capital = excluded.total_capital,
                        available_margin = excluded.available_margin,
                        realized_pnl_today = excluded.realized_pnl_today,
                        unrealized_pnl = excluded.unrealized_pnl,
                        max_daily_drawdown_limit = excluded.max_daily_drawdown_limit,
                        total_trades_today = excluded.total_trades_today,
                        cooldown_until = excluded.cooldown_until,
                        updated_at = excluded.updated_at
                    """,
                    (
                        portfolio_dict["user_id"],
                        portfolio_dict["total_capital"],
                        portfolio_dict["available_margin"],
                        portfolio_dict["realized_pnl_today"],
                        portfolio_dict["unrealized_pnl"],
                        portfolio_dict["max_daily_drawdown_limit"],
                        portfolio_dict["total_trades_today"],
                        cooldown_until,
                        now_iso,
                    ),
                )

    def load_portfolio(self, user_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM user_portfolios WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                return dict(row) if row else None

    # ---------------- Trades ----------------

    def insert_trade(self, user_id: str, trade_dict: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO risk_trades (
                        user_id, order_id, symbol, transaction_type,
                        quantity, price, pnl, capital_allocated, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        trade_dict["order_id"],
                        trade_dict["symbol"],
                        trade_dict["transaction_type"],
                        trade_dict["quantity"],
                        trade_dict["price"],
                        trade_dict.get("pnl") or 0.0,
                        trade_dict["capital_allocated"],
                        trade_dict.get("timestamp") or datetime.now(timezone.utc).isoformat(),
                    ),
                )

    def load_trades(self, user_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                if limit is not None:
                    rows = conn.execute(
                        """
                        SELECT order_id, symbol, transaction_type, quantity,
                               price, pnl, capital_allocated, timestamp
                        FROM risk_trades
                        WHERE user_id = ?
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (user_id, limit),
                    ).fetchall()
                    return [dict(r) for r in reversed(rows)]
                rows = conn.execute(
                    """
                    SELECT order_id, symbol, transaction_type, quantity,
                           price, pnl, capital_allocated, timestamp
                    FROM risk_trades
                    WHERE user_id = ?
                    ORDER BY id ASC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]

    # ---------------- Alerts ----------------

    def insert_alert(self, user_id: str, alert_dict: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO risk_alerts (
                        alert_id, user_id, alert_type, severity, trigger_reason,
                        ai_calm_nudge_en, ai_calm_nudge_hi,
                        cooldown_recommended_minutes, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alert_dict["alert_id"],
                        user_id,
                        alert_dict["alert_type"],
                        alert_dict["severity"],
                        alert_dict["trigger_reason"],
                        alert_dict["ai_calm_nudge_en"],
                        alert_dict["ai_calm_nudge_hi"],
                        alert_dict["cooldown_recommended_minutes"],
                        alert_dict["timestamp"],
                    ),
                )

    def load_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT alert_id, alert_type, severity, trigger_reason,
                           ai_calm_nudge_en, ai_calm_nudge_hi,
                           cooldown_recommended_minutes, timestamp
                    FROM risk_alerts
                    WHERE user_id = ?
                    ORDER BY timestamp ASC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]

    # ---------------- Daily Discipline History ----------------

    def upsert_daily_snapshot(
        self,
        user_id: str,
        trade_date: str,
        discipline_score: int,
        risk_level: str,
        total_trades: int,
        realized_pnl: float,
        alerts_count: int,
    ):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO discipline_history (
                        user_id, trade_date, discipline_score, risk_level,
                        total_trades, realized_pnl, alerts_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, trade_date) DO UPDATE SET
                        discipline_score = excluded.discipline_score,
                        risk_level = excluded.risk_level,
                        total_trades = excluded.total_trades,
                        realized_pnl = excluded.realized_pnl,
                        alerts_count = excluded.alerts_count,
                        updated_at = excluded.updated_at
                    """,
                    (
                        user_id,
                        trade_date,
                        discipline_score,
                        risk_level,
                        total_trades,
                        round(realized_pnl, 2),
                        alerts_count,
                        now_iso,
                    ),
                )

    def load_history(self, user_id: str, days: int = 30) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT trade_date, discipline_score, risk_level,
                           total_trades, realized_pnl, alerts_count, updated_at
                    FROM discipline_history
                    WHERE user_id = ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                    """,
                    (user_id, days),
                ).fetchall()
                return [dict(r) for r in rows]

    def clear_user_data(self, user_id: str):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM user_portfolios WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM risk_trades WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM risk_alerts WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM discipline_history WHERE user_id = ?", (user_id,))

    # ---------------- Paper Trading Persistence ----------------

    def upsert_paper_account(self, account_dict: Dict[str, Any]):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO paper_accounts (
                        user_id, initial_capital, cash_balance,
                        realized_gross_pnl, total_charges, realized_net_pnl, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        initial_capital = excluded.initial_capital,
                        cash_balance = excluded.cash_balance,
                        realized_gross_pnl = excluded.realized_gross_pnl,
                        total_charges = excluded.total_charges,
                        realized_net_pnl = excluded.realized_net_pnl,
                        updated_at = excluded.updated_at
                    """,
                    (
                        account_dict["user_id"],
                        account_dict["initial_capital"],
                        account_dict["cash_balance"],
                        account_dict["realized_gross_pnl"],
                        account_dict["total_charges"],
                        account_dict["realized_net_pnl"],
                        now_iso,
                    ),
                )

    def load_paper_account(self, user_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM paper_accounts WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                return dict(row) if row else None

    def upsert_paper_position(self, user_id: str, pos_dict: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO paper_positions (
                        position_id, user_id, symbol, side, quantity,
                        entry_price, current_price, stop_loss_price, target_price,
                        trailing_sl_pct, margin_used, entry_charges,
                        source, strategy_id, opened_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(position_id) DO UPDATE SET
                        current_price = excluded.current_price,
                        stop_loss_price = excluded.stop_loss_price,
                        target_price = excluded.target_price
                    """,
                    (
                        pos_dict["position_id"],
                        user_id,
                        pos_dict["symbol"],
                        pos_dict["side"],
                        pos_dict["quantity"],
                        pos_dict["entry_price"],
                        pos_dict["current_price"],
                        pos_dict.get("stop_loss_price"),
                        pos_dict.get("target_price"),
                        pos_dict.get("trailing_sl_pct"),
                        pos_dict["margin_used"],
                        pos_dict["entry_charges"],
                        pos_dict.get("source", "MANUAL"),
                        pos_dict.get("strategy_id"),
                        pos_dict["opened_at"],
                    ),
                )

    def delete_paper_position(self, position_id: str):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM paper_positions WHERE position_id = ?", (position_id,))

    def load_paper_positions(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT position_id, symbol, side, quantity, entry_price, current_price,
                           stop_loss_price, target_price, trailing_sl_pct, margin_used,
                           entry_charges, source, strategy_id, opened_at
                    FROM paper_positions
                    WHERE user_id = ?
                    ORDER BY opened_at ASC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]

    def insert_paper_trade(self, user_id: str, trade_dict: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO paper_trades (
                        trade_id, user_id, position_id, symbol, side, quantity,
                        entry_price, exit_price, gross_pnl, charges, net_pnl,
                        return_pct, exit_reason, source, strategy_id, opened_at, closed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        trade_dict["trade_id"],
                        user_id,
                        trade_dict["position_id"],
                        trade_dict["symbol"],
                        trade_dict["side"],
                        trade_dict["quantity"],
                        trade_dict["entry_price"],
                        trade_dict["exit_price"],
                        trade_dict["gross_pnl"],
                        trade_dict["charges"],
                        trade_dict["net_pnl"],
                        trade_dict["return_pct"],
                        trade_dict["exit_reason"],
                        trade_dict.get("source", "MANUAL"),
                        trade_dict.get("strategy_id"),
                        trade_dict["opened_at"],
                        trade_dict["closed_at"],
                    ),
                )

    def load_paper_trades(self, user_id: str, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                if limit is not None:
                    rows = conn.execute(
                        """
                        SELECT trade_id, position_id, symbol, side, quantity, entry_price,
                               exit_price, gross_pnl, charges, net_pnl, return_pct,
                               exit_reason, source, strategy_id, opened_at, closed_at
                        FROM paper_trades
                        WHERE user_id = ?
                        ORDER BY closed_at DESC
                        LIMIT ?
                        """,
                        (user_id, limit),
                    ).fetchall()
                    return [dict(r) for r in reversed(rows)]
                rows = conn.execute(
                    """
                    SELECT trade_id, position_id, symbol, side, quantity, entry_price,
                           exit_price, gross_pnl, charges, net_pnl, return_pct,
                           exit_reason, source, strategy_id, opened_at, closed_at
                    FROM paper_trades
                    WHERE user_id = ?
                    ORDER BY closed_at ASC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]

    def upsert_paper_strategy(self, user_id: str, strat_dict: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO paper_strategies (
                        strategy_id, user_id, name, prompt, parsed_rule_summary,
                        symbol, timeframe_seconds, status, capital_allocation,
                        risk_per_trade_pct, stop_loss_pct, target_pct, trailing_sl_pct,
                        slippage_pct, auto_square_off_ist, live_trades, winning_trades,
                        realized_net_pnl, backtest_win_rate_pct, last_signal, started_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(strategy_id) DO UPDATE SET
                        status = excluded.status,
                        live_trades = excluded.live_trades,
                        winning_trades = excluded.winning_trades,
                        realized_net_pnl = excluded.realized_net_pnl,
                        last_signal = excluded.last_signal
                    """,
                    (
                        strat_dict["strategy_id"],
                        user_id,
                        strat_dict["name"],
                        strat_dict["prompt"],
                        strat_dict["parsed_rule_summary"],
                        strat_dict["symbol"],
                        strat_dict["timeframe_seconds"],
                        strat_dict["status"],
                        strat_dict["capital_allocation"],
                        strat_dict["risk_per_trade_pct"],
                        strat_dict["stop_loss_pct"],
                        strat_dict["target_pct"],
                        strat_dict.get("trailing_sl_pct"),
                        strat_dict["slippage_pct"],
                        1 if strat_dict.get("auto_square_off_ist", True) else 0,
                        strat_dict.get("live_trades", 0),
                        strat_dict.get("winning_trades", 0),
                        strat_dict.get("realized_net_pnl", 0.0),
                        strat_dict.get("backtest_win_rate_pct"),
                        strat_dict.get("last_signal"),
                        strat_dict["started_at"],
                    ),
                )

    def load_paper_strategies(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT strategy_id, name, prompt, parsed_rule_summary, symbol,
                           timeframe_seconds, status, capital_allocation,
                           risk_per_trade_pct, stop_loss_pct, target_pct, trailing_sl_pct,
                           slippage_pct, auto_square_off_ist, live_trades, winning_trades,
                           realized_net_pnl, backtest_win_rate_pct, last_signal, started_at
                    FROM paper_strategies
                    WHERE user_id = ?
                    ORDER BY started_at DESC
                    """,
                    (user_id,),
                ).fetchall()
                result = []
                for r in rows:
                    d = dict(r)
                    d["auto_square_off_ist"] = bool(d["auto_square_off_ist"])
                    result.append(d)
                return result

    def clear_paper_data(self, user_id: str):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM paper_accounts WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM paper_positions WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM paper_trades WHERE user_id = ?", (user_id,))
                conn.execute("DELETE FROM paper_strategies WHERE user_id = ?", (user_id,))

    # ---------------- Broker OAuth Token Persistence ----------------

    def save_broker_token(
        self,
        provider: str,
        access_token: str,
        user_name: Optional[str] = None,
        user_email: Optional[str] = None,
    ):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO broker_tokens (provider, access_token, user_name, user_email, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(provider) DO UPDATE SET
                        access_token = excluded.access_token,
                        user_name = excluded.user_name,
                        user_email = excluded.user_email,
                        updated_at = excluded.updated_at
                    """,
                    (provider.lower(), access_token, user_name, user_email, now_iso),
                )

    def load_broker_token(self, provider: str) -> Optional[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT provider, access_token, user_name, user_email, updated_at FROM broker_tokens WHERE provider = ?",
                    (provider.lower(),),
                ).fetchone()
                return dict(row) if row else None

    def delete_broker_token(self, provider: str):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute("DELETE FROM broker_tokens WHERE provider = ?", (provider.lower(),))

    # ---------------- Saved Personal Strategies Library ----------------

    def upsert_saved_strategy(self, user_id: str, item: Dict[str, Any]):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO saved_strategies (
                        strategy_id, user_id, title, prompt, symbol, direction,
                        compiled_json, stop_loss_pct, target_pct, trailing_sl_pct,
                        last_win_rate_pct, last_sharpe, last_return_pct,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(strategy_id) DO UPDATE SET
                        title = excluded.title,
                        prompt = excluded.prompt,
                        symbol = excluded.symbol,
                        direction = excluded.direction,
                        compiled_json = excluded.compiled_json,
                        stop_loss_pct = excluded.stop_loss_pct,
                        target_pct = excluded.target_pct,
                        trailing_sl_pct = excluded.trailing_sl_pct,
                        last_win_rate_pct = excluded.last_win_rate_pct,
                        last_sharpe = excluded.last_sharpe,
                        last_return_pct = excluded.last_return_pct,
                        updated_at = excluded.updated_at
                    """,
                    (
                        item["strategy_id"],
                        user_id,
                        item["title"],
                        item["prompt"],
                        item["symbol"],
                        item.get("direction", "BUY"),
                        item["compiled_json"],
                        item["stop_loss_pct"],
                        item["target_pct"],
                        item.get("trailing_sl_pct"),
                        item.get("last_win_rate_pct"),
                        item.get("last_sharpe"),
                        item.get("last_return_pct"),
                        item.get("created_at") or now_iso,
                        now_iso,
                    ),
                )

    def load_saved_strategies(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT strategy_id, title, prompt, symbol, direction,
                           compiled_json, stop_loss_pct, target_pct, trailing_sl_pct,
                           last_win_rate_pct, last_sharpe, last_return_pct,
                           created_at, updated_at
                    FROM saved_strategies
                    WHERE user_id = ?
                    ORDER BY updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()
                return [dict(r) for r in rows]

    def delete_saved_strategy(self, user_id: str, strategy_id: str) -> bool:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM saved_strategies WHERE user_id = ? AND strategy_id = ?",
                    (user_id, strategy_id),
                )
                return cur.rowcount > 0

    # ---------------- Custom NSE Stock Watchlist ----------------

    def upsert_watchlist_item(self, symbol: str, instrument_key: str, base_price: float):
        self._ensure_init()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO custom_watchlist (symbol, instrument_key, base_price, added_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        instrument_key = excluded.instrument_key,
                        base_price = excluded.base_price
                    """,
                    (symbol.upper().strip(), instrument_key.strip(), float(base_price), now_iso),
                )

    def load_watchlist(self) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT symbol, instrument_key, base_price, added_at FROM custom_watchlist ORDER BY added_at ASC"
                ).fetchall()
                return [dict(r) for r in rows]

    def delete_watchlist_item(self, symbol: str) -> bool:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM custom_watchlist WHERE symbol = ?",
                    (symbol.upper().strip(),),
                )
                return cur.rowcount > 0

    # ---------------- Personal Price / Indicator / OI Alerts (Phase P9) ----------------

    def upsert_price_alert(self, user_id: str, item: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO price_alerts (
                        alert_id, user_id, symbol, alert_kind, metric, operator,
                        threshold, note, status, repeating, cooldown_seconds,
                        trigger_count, last_value, last_triggered_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(alert_id) DO UPDATE SET
                        symbol = excluded.symbol,
                        alert_kind = excluded.alert_kind,
                        metric = excluded.metric,
                        operator = excluded.operator,
                        threshold = excluded.threshold,
                        note = excluded.note,
                        status = excluded.status,
                        repeating = excluded.repeating,
                        cooldown_seconds = excluded.cooldown_seconds,
                        trigger_count = excluded.trigger_count,
                        last_value = excluded.last_value,
                        last_triggered_at = excluded.last_triggered_at
                    """,
                    (
                        item["alert_id"],
                        user_id,
                        item["symbol"],
                        item["alert_kind"],
                        item["metric"],
                        item["operator"],
                        float(item["threshold"]),
                        item.get("note"),
                        item.get("status", "ACTIVE"),
                        1 if item.get("repeating") else 0,
                        int(item.get("cooldown_seconds", 300)),
                        int(item.get("trigger_count", 0)),
                        item.get("last_value"),
                        item.get("last_triggered_at"),
                        item.get("created_at") or datetime.now(timezone.utc).isoformat(),
                    ),
                )

    def load_price_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT alert_id, symbol, alert_kind, metric, operator, threshold,
                           note, status, repeating, cooldown_seconds, trigger_count,
                           last_value, last_triggered_at, created_at
                    FROM price_alerts
                    WHERE user_id = ?
                    ORDER BY created_at DESC
                    """,
                    (user_id,),
                ).fetchall()
                result = []
                for r in rows:
                    d = dict(r)
                    d["repeating"] = bool(d["repeating"])
                    result.append(d)
                return result

    def delete_price_alert(self, user_id: str, alert_id: str) -> bool:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                cur = conn.execute(
                    "DELETE FROM price_alerts WHERE user_id = ? AND alert_id = ?",
                    (user_id, alert_id),
                )
                return cur.rowcount > 0

    # ---------------- Pre-Market Morning Brief Cache (Phase P10) ----------------

    def upsert_morning_brief(self, trade_date: str, symbol: str, payload_json: str, generated_at: str):
        self._ensure_init()
        brief_key = f"{trade_date}:{symbol.upper().strip()}"
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO morning_briefs (brief_key, trade_date, symbol, payload_json, generated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(brief_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        generated_at = excluded.generated_at
                    """,
                    (brief_key, trade_date, symbol.upper().strip(), payload_json, generated_at),
                )

    def load_morning_brief(self, trade_date: str, symbol: str) -> Optional[Dict[str, Any]]:
        self._ensure_init()
        brief_key = f"{trade_date}:{symbol.upper().strip()}"
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT brief_key, trade_date, symbol, payload_json, generated_at FROM morning_briefs WHERE brief_key = ?",
                    (brief_key,),
                ).fetchone()
                return dict(row) if row else None

    # ---------------- Intraday Option Chain OI & PCR Snapshots (Phase P11) ----------------

    def insert_oi_snapshot(self, snap: Dict[str, Any]):
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO oi_snapshots (
                        underlying, spot_price, total_ce_oi, total_pe_oi, pcr,
                        atm_iv, max_pain_strike, call_wall, put_wall, captured_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snap["underlying"],
                        float(snap["spot_price"]),
                        int(snap["total_ce_oi"]),
                        int(snap["total_pe_oi"]),
                        float(snap["pcr"]),
                        float(snap["atm_iv"]),
                        float(snap["max_pain_strike"]),
                        float(snap["call_wall"]),
                        float(snap["put_wall"]),
                        snap.get("captured_at") or datetime.now(timezone.utc).isoformat(),
                    ),
                )

    def load_oi_snapshots(self, underlying: str, limit: int = 60) -> List[Dict[str, Any]]:
        self._ensure_init()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT underlying, spot_price, total_ce_oi, total_pe_oi, pcr,
                           atm_iv, max_pain_strike, call_wall, put_wall, captured_at
                    FROM oi_snapshots
                    WHERE underlying = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (underlying, limit),
                ).fetchall()
                return [dict(r) for r in reversed(rows)]

    # ---------------- Backup, Restore & Rolling Snapshots (Phase P8) ----------------

    BACKUP_TABLES = (
        "user_portfolios",
        "risk_trades",
        "risk_alerts",
        "discipline_history",
        "paper_accounts",
        "paper_positions",
        "paper_trades",
        "paper_strategies",
        "saved_strategies",
        "custom_watchlist",
        "price_alerts",
        "morning_briefs",
        "oi_snapshots",
    )

    def get_table_counts(self) -> Dict[str, int]:
        self._ensure_init()
        counts: Dict[str, int] = {}
        with self._lock:
            with self._connect() as conn:
                for tbl in self.BACKUP_TABLES:
                    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()
                    counts[tbl] = int(row["cnt"]) if row else 0
        return counts

    def export_json_archive(self) -> Dict[str, Any]:
        """Exports all personal tables (excluding broker OAuth secrets) into a portable JSON archive."""
        self._ensure_init()
        tables_data: Dict[str, List[Dict[str, Any]]] = {}
        with self._lock:
            with self._connect() as conn:
                for tbl in self.BACKUP_TABLES:
                    rows = conn.execute(f"SELECT * FROM {tbl}").fetchall()
                    tables_data[tbl] = [dict(r) for r in rows]
        return {
            "app": "TradeSense AI",
            "archive_version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "tables": tables_data,
        }

    def import_json_archive(self, archive: Dict[str, Any]) -> Dict[str, int]:
        """Transactionally restores personal data from a JSON backup archive."""
        self._ensure_init()
        tables = archive.get("tables")
        if not isinstance(tables, dict):
            raise ValueError("Invalid backup archive: missing 'tables' object.")

        imported_counts: Dict[str, int] = {}
        with self._lock:
            with self._connect() as conn:
                # Inspect valid column names per table to avoid SQL injection / schema mismatches
                for tbl in self.BACKUP_TABLES:
                    rows = tables.get(tbl)
                    if rows is None:
                        continue
                    if not isinstance(rows, list):
                        raise ValueError(f"Invalid rows format for table '{tbl}'.")
                    col_info = conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                    valid_cols = [c["name"] for c in col_info]
                    conn.execute(f"DELETE FROM {tbl}")
                    inserted = 0
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        cols = [c for c in valid_cols if c in row]
                        if not cols:
                            continue
                        placeholders = ", ".join("?" for _ in cols)
                        col_sql = ", ".join(cols)
                        conn.execute(
                            f"INSERT OR REPLACE INTO {tbl} ({col_sql}) VALUES ({placeholders})",
                            [row[c] for c in cols],
                        )
                        inserted += 1
                    imported_counts[tbl] = inserted
        return imported_counts

    def get_backup_dir(self) -> str:
        if self.db_path == ":memory:":
            return os.path.join(os.path.dirname(os.path.abspath(settings.SQLITE_DB_PATH)), "backups")
        return os.path.join(os.path.dirname(os.path.abspath(self.db_path)), "backups")

    def create_sqlite_snapshot(self, dest_path: str) -> str:
        """Creates a WAL-safe hot online SQLite backup using sqlite3's native backup API."""
        self._ensure_init()
        os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
        with self._lock:
            src_conn = self._connect()
            dst_conn = sqlite3.connect(dest_path)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
        return dest_path

    def create_rolling_backup(self, keep_last: int = 14) -> Optional[str]:
        """Creates today's rolling SQLite backup in backend/data/backups/ and prunes old snapshots."""
        if self.db_path == ":memory:":
            return None
        self._ensure_init()
        backup_dir = self.get_backup_dir()
        os.makedirs(backup_dir, exist_ok=True)
        day_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        dest_file = os.path.join(backup_dir, f"tradesense_{day_str}.db")
        self.create_sqlite_snapshot(dest_file)

        # Prune older rolling backups beyond keep_last
        try:
            existing = sorted(
                [
                    f for f in os.listdir(backup_dir)
                    if f.startswith("tradesense_") and f.endswith(".db")
                ],
                reverse=True,
            )
            for old_name in existing[max(1, keep_last):]:
                try:
                    os.remove(os.path.join(backup_dir, old_name))
                except OSError:
                    pass
        except OSError:
            pass
        return dest_file

    def list_rolling_backups(self) -> List[Dict[str, Any]]:
        backup_dir = self.get_backup_dir()
        if not os.path.isdir(backup_dir):
            return []
        entries: List[Dict[str, Any]] = []
        for fname in sorted(os.listdir(backup_dir), reverse=True):
            if fname.startswith("tradesense_") and fname.endswith(".db"):
                fpath = os.path.join(backup_dir, fname)
                st = os.stat(fpath)
                entries.append({
                    "filename": fname,
                    "size_kb": round(st.st_size / 1024.0, 1),
                    "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                })
        return entries


local_db = LocalDatabase()
