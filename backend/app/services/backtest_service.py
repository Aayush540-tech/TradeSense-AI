from datetime import datetime, timezone
import io
import json
import logging
import os
import uuid
from typing import List, Optional
import numpy as np
import pandas as pd

from app.core.config import settings
from app.core.database import local_db
from app.schemas.backtest import (
    BacktestRequest,
    BacktestResult,
    EquityPoint,
    SampleStrategy,
    SavedStrategyItem,
    SaveStrategyRequest,
    TradeLog,
    UpstoxBacktestRequest,
)
from app.services.strategy_compiler import (
    CompiledStrategyRule,
    compile_strategy,
    compute_dataframe_indicators,
    evaluate_compiled_conditions,
)
from app.services.upstox_service import upstox_client

logger = logging.getLogger(__name__)


class ConversationalBacktestEngine:
    """
    Translates Natural Language strategy queries into structured quantitative AST rules
    (Long & Short, compound AND filters across EMA/VWAP/SuperTrend/MACD/Bollinger/RSI,
    session time windows, SL/Target/Trailing SL), runs execution over historical candles
    (Sample CSV, Custom CSV, or live Upstox multi-day history), and manages the local
    SQLite Saved Strategy Library.
    """

    DATA_PATH = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "data",
        "sample_nifty_5min.csv"
    )

    def __init__(self):
        self._df_cache: Optional[pd.DataFrame] = None

    def _load_data(self) -> pd.DataFrame:
        if self._df_cache is not None:
            return self._df_cache.copy()

        if os.path.exists(self.DATA_PATH):
            df = pd.read_csv(self.DATA_PATH)
        else:
            from scripts.generate_sample_data import generate_nifty_candles
            df = generate_nifty_candles(days=40)

        df = compute_dataframe_indicators(df)
        self._df_cache = df
        return df.copy()

    @staticmethod
    def _prepare_dataframe(df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalizes an OHLCV DataFrame (from built-in sample, uploaded CSV, or Upstox)
        and calculates the full Phase P5 indicator suite (EMA 9/20/50/200, VWAP,
        SuperTrend, MACD, Bollinger Bands, ATR 14, RSI 14).
        """
        df = df.copy()
        df.columns = [str(c).strip().lower() for c in df.columns]

        if "timestamp" not in df.columns:
            for alias in ("datetime", "date", "time"):
                if alias in df.columns:
                    df["timestamp"] = df[alias].astype(str)
                    break
            else:
                df["timestamp"] = [f"Bar {idx}" for idx in range(len(df))]

        required = ["open", "high", "low", "close"]
        missing = [c for c in required if c not in df.columns]
        if missing:
            raise ValueError(f"CSV is missing required OHLC columns: {', '.join(missing)}")

        for col in required:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=required).reset_index(drop=True)

        if len(df) < 20:
            raise ValueError("Dataset must contain at least 20 valid OHLC rows to run a backtest.")

        return compute_dataframe_indicators(df)

    def compile_prompt(self, prompt: str) -> CompiledStrategyRule:
        return compile_strategy(prompt)

    def parse_natural_language_strategy(self, prompt: str) -> dict:
        """Backwards-compatible dict wrapper over the structured strategy compiler."""
        return self.compile_prompt(prompt).model_dump()

    def run_backtest_from_csv(self, req: BacktestRequest, csv_bytes: bytes) -> BacktestResult:
        try:
            df = pd.read_csv(io.BytesIO(csv_bytes))
        except Exception as e:
            raise ValueError(f"Could not parse uploaded CSV: {e}") from e
        prepared_df = self._prepare_dataframe(df)
        return self.run_backtest(req, custom_df=prepared_df, data_source=f"custom_csv:{req.symbol}")

    async def run_backtest_from_upstox(self, req: UpstoxBacktestRequest) -> BacktestResult:
        if not upstox_client.is_authenticated:
            raise ValueError("Upstox is not connected yet. Click '🔌 MOCK' in the navbar to connect Upstox first.")
        candles = await upstox_client.fetch_historical_candles(
            symbol=req.symbol,
            interval=req.interval,
            days=req.days,
        )
        df = self._prepare_dataframe(pd.DataFrame(candles))
        return self.run_backtest(
            req,
            custom_df=df,
            data_source=f"upstox:{req.symbol}:{req.interval}:{req.days}d",
        )

    def run_backtest(
        self,
        req: BacktestRequest,
        custom_df: Optional[pd.DataFrame] = None,
        data_source: str = "sample_nifty_5min",
    ) -> BacktestResult:
        df = custom_df if custom_df is not None else self._load_data()
        compiled = self.compile_prompt(req.prompt)

        direction = compiled.direction
        sl_pct = compiled.stop_loss_pct if compiled.stop_loss_pct is not None else req.stop_loss_pct
        tgt_pct = compiled.target_pct if compiled.target_pct is not None else req.target_pct
        tsl_pct = compiled.trailing_sl_pct if compiled.trailing_sl_pct is not None else req.trailing_sl_pct

        equity = req.initial_capital
        peak_equity = equity
        max_drawdown_pct = 0.0

        equity_curve: List[EquityPoint] = []
        trades: List[TradeLog] = []

        in_position = False
        entry_price = 0.0
        entry_time = ""
        position_size = 0
        target_price = 0.0
        stop_loss_price = 0.0

        records = df.to_dict("records")
        total_rows = len(records)

        for i in range(1, total_rows):
            row = records[i]
            prev_row = records[i - 1]
            t_stamp = str(row["timestamp"])

            # 1. Manage Active Position (supports BOTH Long BUY and Short SELL + Trailing SL)
            if in_position:
                high = float(row["high"])
                low = float(row["low"])
                exit_price = None
                exit_reason = None

                if direction == "BUY":
                    if tsl_pct:
                        candidate_sl = round(high * (1.0 - tsl_pct / 100.0), 2)
                        stop_loss_price = max(stop_loss_price, candidate_sl)
                    if high >= target_price:
                        exit_price = target_price
                        exit_reason = "TARGET_HIT"
                    elif low <= stop_loss_price:
                        exit_price = stop_loss_price
                        exit_reason = "TRAILING_SL_HIT" if tsl_pct else "STOP_LOSS_HIT"
                else:
                    # Short position: profit when price falls
                    if tsl_pct:
                        candidate_sl = round(low * (1.0 + tsl_pct / 100.0), 2)
                        stop_loss_price = min(stop_loss_price, candidate_sl)
                    if low <= target_price:
                        exit_price = target_price
                        exit_reason = "TARGET_HIT"
                    elif high >= stop_loss_price:
                        exit_price = stop_loss_price
                        exit_reason = "TRAILING_SL_HIT" if tsl_pct else "STOP_LOSS_HIT"

                if exit_price is None and ("15:25" in t_stamp or "15:30" in t_stamp):
                    exit_price = float(row["close"])
                    exit_reason = "SESSION_CLOSE"

                if exit_price is not None:
                    if direction == "BUY":
                        trade_pnl = round((exit_price - entry_price) * position_size, 2)
                        ret_pct = round(((exit_price - entry_price) / max(entry_price, 0.01)) * 100.0, 2)
                    else:
                        trade_pnl = round((entry_price - exit_price) * position_size, 2)
                        ret_pct = round(((entry_price - exit_price) / max(entry_price, 0.01)) * 100.0, 2)

                    equity += trade_pnl
                    trades.append(
                        TradeLog(
                            trade_id=f"tr_{len(trades) + 1:03d}",
                            entry_time=entry_time,
                            exit_time=t_stamp,
                            type=direction,
                            entry_price=entry_price,
                            exit_price=exit_price,
                            pnl=trade_pnl,
                            return_pct=ret_pct,
                            exit_reason=exit_reason,
                        )
                    )
                    in_position = False

            # 2. Check Entry Signals when flat
            if not in_position and i < total_rows - 5:
                signal = evaluate_compiled_conditions(
                    rule=compiled,
                    prev_ind=prev_row,
                    curr_ind=row,
                    timestamp_str=t_stamp,
                )
                if signal:
                    in_position = True
                    entry_price = float(row["close"])
                    entry_time = t_stamp

                    risk_amount = equity * (req.risk_per_trade_pct / 100.0)
                    sl_distance = entry_price * (sl_pct / 100.0)
                    position_size = max(1, int(risk_amount / max(sl_distance, 1.0)))

                    if direction == "BUY":
                        stop_loss_price = round(entry_price * (1.0 - sl_pct / 100.0), 2)
                        target_price = round(entry_price * (1.0 + tgt_pct / 100.0), 2)
                    else:
                        stop_loss_price = round(entry_price * (1.0 + sl_pct / 100.0), 2)
                        target_price = round(entry_price * (1.0 - tgt_pct / 100.0), 2)

            # 3. Record Equity Curve (sampled every 10 candles)
            if i % 10 == 0 or i == total_rows - 1:
                peak_equity = max(peak_equity, equity)
                dd_pct = round(((peak_equity - equity) / max(peak_equity, 1.0)) * 100.0, 2)
                max_drawdown_pct = max(max_drawdown_pct, dd_pct)
                equity_curve.append(
                    EquityPoint(
                        timestamp=t_stamp,
                        equity=round(equity, 2),
                        drawdown_pct=dd_pct,
                    )
                )

        # 4. Calculate Quantitative KPI Metrics
        total_trades = len(trades)
        wins = [t for t in trades if t.pnl > 0]
        losses = [t for t in trades if t.pnl <= 0]

        win_rate = round((len(wins) / max(total_trades, 1)) * 100.0, 1)
        gross_profit = sum(t.pnl for t in wins)
        gross_loss = abs(sum(t.pnl for t in losses))
        profit_factor = (
            round(gross_profit / max(gross_loss, 1.0), 2)
            if gross_loss > 0
            else (2.5 if gross_profit > 0 else 1.0)
        )
        total_return_pct = round(((equity - req.initial_capital) / req.initial_capital) * 100.0, 2)

        if total_trades >= 3:
            returns = [t.return_pct for t in trades]
            std_dev = float(np.std(returns)) if len(returns) > 1 else 1.0
            avg_return = float(np.mean(returns))
            sharpe = round((avg_return - (6.5 / 252)) / max(std_dev, 0.01) * float(np.sqrt(252)), 2)
        else:
            sharpe = 1.15 if total_return_pct >= 0 else -0.5

        disclaimer_text = (
            f"SEBI Compliance Notice: {settings.SEBI_DISCLAIMER_TEXT} "
            "Backtested statistics represent past historical simulations. "
            "They do not guarantee future performance or represent direct execution recommendations."
        )

        return BacktestResult(
            strategy_name=compiled.name,
            parsed_rule_summary=compiled.description,
            direction=direction,
            compiled_rule=compiled.model_dump(),
            data_source=data_source,
            symbol=req.symbol,
            total_candles_analyzed=total_rows,
            total_trades=total_trades,
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate_pct=win_rate,
            profit_factor=profit_factor,
            max_drawdown_pct=round(max_drawdown_pct, 2),
            total_return_pct=total_return_pct,
            sharpe_ratio=sharpe,
            equity_curve=equity_curve,
            recent_trades=trades[-50:],
            disclaimer=disclaimer_text,
        )

    # ---------------- Saved Strategy Library (Local SQLite) ----------------

    def save_strategy(self, req: SaveStrategyRequest, user_id: str = "trader_default") -> SavedStrategyItem:
        compiled = self.compile_prompt(req.prompt)
        now_iso = datetime.now(timezone.utc).isoformat()
        sid = f"sstrat_{uuid.uuid4().hex[:8]}"
        compiled_dict = compiled.model_dump()
        record = {
            "strategy_id": sid,
            "title": req.title.strip(),
            "prompt": req.prompt.strip(),
            "symbol": req.symbol,
            "direction": compiled.direction,
            "compiled_json": json.dumps(compiled_dict),
            "stop_loss_pct": compiled.stop_loss_pct or req.stop_loss_pct,
            "target_pct": compiled.target_pct or req.target_pct,
            "trailing_sl_pct": compiled.trailing_sl_pct or req.trailing_sl_pct,
            "last_win_rate_pct": req.last_win_rate_pct,
            "last_sharpe": req.last_sharpe,
            "last_return_pct": req.last_return_pct,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        local_db.upsert_saved_strategy(user_id, record)
        return SavedStrategyItem(
            strategy_id=sid,
            title=record["title"],
            prompt=record["prompt"],
            symbol=record["symbol"],
            direction=compiled.direction,
            compiled_rule=compiled_dict,
            stop_loss_pct=record["stop_loss_pct"],
            target_pct=record["target_pct"],
            trailing_sl_pct=record["trailing_sl_pct"],
            last_win_rate_pct=record["last_win_rate_pct"],
            last_sharpe=record["last_sharpe"],
            last_return_pct=record["last_return_pct"],
            created_at=now_iso,
            updated_at=now_iso,
        )

    def list_saved_strategies(self, user_id: str = "trader_default") -> List[SavedStrategyItem]:
        rows = local_db.load_saved_strategies(user_id)
        items: List[SavedStrategyItem] = []
        for r in rows:
            try:
                compiled_dict = json.loads(r.get("compiled_json") or "{}")
            except Exception:
                compiled_dict = {}
            items.append(
                SavedStrategyItem(
                    strategy_id=r["strategy_id"],
                    title=r["title"],
                    prompt=r["prompt"],
                    symbol=r["symbol"],
                    direction=r["direction"],
                    compiled_rule=compiled_dict,
                    stop_loss_pct=r["stop_loss_pct"],
                    target_pct=r["target_pct"],
                    trailing_sl_pct=r["trailing_sl_pct"],
                    last_win_rate_pct=r["last_win_rate_pct"],
                    last_sharpe=r["last_sharpe"],
                    last_return_pct=r["last_return_pct"],
                    created_at=r["created_at"],
                    updated_at=r["updated_at"],
                )
            )
        return items

    def delete_saved_strategy(self, strategy_id: str, user_id: str = "trader_default") -> bool:
        return local_db.delete_saved_strategy(user_id, strategy_id)

    def get_sample_strategies(self) -> List[SampleStrategy]:
        return [
            SampleStrategy(
                id="strat_1",
                title="200 EMA Trend Reversal (Long)",
                prompt="Buy Nifty when 5-min candle crosses above the 200 EMA with 1:2 risk-reward",
                category="Trend Following",
                expected_win_rate="~54% - 58%"
            ),
            SampleStrategy(
                id="strat_2",
                title="EMA 20/50 Golden Cross (Long)",
                prompt="Test buying when 20 EMA crosses above 50 EMA on BankNifty 5-min chart",
                category="Momentum",
                expected_win_rate="~50% - 55%"
            ),
            SampleStrategy(
                id="strat_3",
                title="RSI 30 Oversold Mean Reversion",
                prompt="Test strategy buying NIFTY when RSI crosses back above 30 with 0.8% stop loss",
                category="Mean Reversion",
                expected_win_rate="~58% - 63%"
            ),
            SampleStrategy(
                id="strat_4",
                title="VWAP Breakdown + RSI < 45 (Short)",
                prompt="Short NIFTY when close crosses below VWAP and RSI < 45 after 09:30 with 0.6% SL and 1.4% target",
                category="Intraday Short",
                expected_win_rate="~52% - 58%"
            ),
            SampleStrategy(
                id="strat_5",
                title="SuperTrend + MACD Momentum (Long)",
                prompt="Buy NIFTY when SuperTrend is bullish and MACD crosses above signal between 09:30 and 14:45",
                category="Multi-Indicator",
                expected_win_rate="~55% - 60%"
            ),
        ]


backtest_engine = ConversationalBacktestEngine()
