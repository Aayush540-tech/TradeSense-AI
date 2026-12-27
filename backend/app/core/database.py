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


local_db = LocalDatabase()
