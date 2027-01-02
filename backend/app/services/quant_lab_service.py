import logging
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from app.schemas.backtest import (
    EquityPoint,
    MonteCarloRequest,
    MonteCarloResponse,
    OptimizeGridCell,
    OptimizeSweepRequest,
    OptimizeSweepResponse,
    PortfolioCombineRequest,
    PortfolioCombineResponse,
    PortfolioStrategySummary,
    WalkForwardFold,
    WalkForwardRequest,
    WalkForwardResponse,
)
from app.services.backtest_service import backtest_engine
from app.services.strategy_compiler import CompiledStrategyRule, evaluate_compiled_conditions

logger = logging.getLogger(__name__)


def _simulate_compiled(
    records: List[Dict[str, Any]],
    compiled: CompiledStrategyRule,
    initial_capital: float,
    risk_per_trade_pct: float,
    sl_pct: float,
    tgt_pct: float,
    tsl_pct: Optional[float] = None,
    capture_curve: bool = False,
) -> Dict[str, Any]:
    """
    Fast deterministic strategy simulator over pre-computed OHLCV indicator records.
    Returns trade PnLs, KPI metrics, and optional sampled equity series for Quant Lab analytics.
    """
    direction = compiled.direction
    equity = float(initial_capital)
    peak_equity = equity
    max_dd_pct = 0.0

    in_position = False
    entry_price = 0.0
    position_size = 0
    target_price = 0.0
    stop_loss_price = 0.0

    trade_pnls: List[float] = []
    trade_returns: List[float] = []
    equity_curve: List[EquityPoint] = []
    total_rows = len(records)

    for i in range(1, total_rows):
        row = records[i]
        prev_row = records[i - 1]
        t_stamp = str(row["timestamp"])

        if in_position:
            high = float(row["high"])
            low = float(row["low"])
            exit_price = None

            if direction == "BUY":
                if tsl_pct:
                    stop_loss_price = max(stop_loss_price, round(high * (1.0 - tsl_pct / 100.0), 2))
                if high >= target_price:
                    exit_price = target_price
                elif low <= stop_loss_price:
                    exit_price = stop_loss_price
            else:
                if tsl_pct:
                    stop_loss_price = min(stop_loss_price, round(low * (1.0 + tsl_pct / 100.0), 2))
                if low <= target_price:
                    exit_price = target_price
                elif high >= stop_loss_price:
                    exit_price = stop_loss_price

            if exit_price is None and ("15:25" in t_stamp or "15:30" in t_stamp):
                exit_price = float(row["close"])

            if exit_price is not None:
                if direction == "BUY":
                    pnl = round((exit_price - entry_price) * position_size, 2)
                    ret_pct = round(((exit_price - entry_price) / max(entry_price, 0.01)) * 100.0, 2)
                else:
                    pnl = round((entry_price - exit_price) * position_size, 2)
                    ret_pct = round(((entry_price - exit_price) / max(entry_price, 0.01)) * 100.0, 2)
                equity += pnl
                trade_pnls.append(pnl)
                trade_returns.append(ret_pct)
                in_position = False

        if not in_position and i < total_rows - 5:
            if evaluate_compiled_conditions(compiled, prev_row, row, timestamp_str=t_stamp):
                in_position = True
                entry_price = float(row["close"])
                risk_amt = max(equity, initial_capital * 0.1) * (risk_per_trade_pct / 100.0)
                sl_dist = entry_price * (sl_pct / 100.0)
                position_size = max(1, int(risk_amt / max(sl_dist, 1.0)))
                if direction == "BUY":
                    stop_loss_price = round(entry_price * (1.0 - sl_pct / 100.0), 2)
                    target_price = round(entry_price * (1.0 + tgt_pct / 100.0), 2)
                else:
                    stop_loss_price = round(entry_price * (1.0 + sl_pct / 100.0), 2)
                    target_price = round(entry_price * (1.0 - tgt_pct / 100.0), 2)

        if i % 10 == 0 or i == total_rows - 1:
            peak_equity = max(peak_equity, equity)
            dd_pct = round(((peak_equity - equity) / max(peak_equity, 1.0)) * 100.0, 2)
            max_dd_pct = max(max_dd_pct, dd_pct)
            if capture_curve:
                equity_curve.append(
                    EquityPoint(timestamp=t_stamp, equity=round(equity, 2), drawdown_pct=dd_pct)
                )

    total_trades = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p <= 0]
    win_rate = round((len(wins) / max(total_trades, 1)) * 100.0, 1) if total_trades else 0.0
    gross_p = sum(wins)
    gross_l = abs(sum(losses))
    pf = round(gross_p / max(gross_l, 1.0), 2) if gross_l > 0 else (2.5 if gross_p > 0 else 1.0)
    tot_ret = round(((equity - initial_capital) / initial_capital) * 100.0, 2)

    if total_trades >= 3:
        std = float(np.std(trade_returns)) if len(trade_returns) > 1 else 1.0
        avg = float(np.mean(trade_returns))
        sharpe = round((avg - (6.5 / 252.0)) / max(std, 0.01) * float(np.sqrt(252.0)), 2)
    else:
        sharpe = 0.0

    return {
        "total_trades": total_trades,
        "win_rate_pct": win_rate,
        "profit_factor": pf,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "total_return_pct": tot_ret,
        "sharpe_ratio": sharpe,
        "trade_pnls": trade_pnls,
        "trade_returns": trade_returns,
        "equity_curve": equity_curve,
    }


class QuantValidationLabService:
    """
    Phase P12 Institutional Quant Validation Lab:
    1. 2D SL × Target Parameter Sweep Heatmap
    2. Rolling Walk-Forward Out-of-Sample Validation & Overfit Risk Detector
    3. Vectorized 1,000-Path Monte Carlo Resampling (95th/99th Max DD & Risk of Ruin)
    4. Multi-Strategy Portfolio Combiner & Pairwise Correlation Matrix
    """

    def run_parameter_sweep(self, req: OptimizeSweepRequest) -> OptimizeSweepResponse:
        df = backtest_engine._load_data()
        records = df.to_dict("records")
        compiled = backtest_engine.compile_prompt(req.prompt)

        sl_grid = sorted({round(float(v), 2) for v in req.sl_values if 0.1 <= float(v) <= 10.0})[:6]
        tgt_grid = sorted({round(float(v), 2) for v in req.target_values if 0.2 <= float(v) <= 20.0})[:6]
        if not sl_grid:
            sl_grid = [0.4, 0.6, 0.8, 1.0, 1.2]
        if not tgt_grid:
            tgt_grid = [0.8, 1.2, 1.6, 2.0, 2.4]

        cells: List[OptimizeGridCell] = []
        for sl in sl_grid:
            for tgt in tgt_grid:
                sim = _simulate_compiled(
                    records=records,
                    compiled=compiled,
                    initial_capital=req.initial_capital,
                    risk_per_trade_pct=req.risk_per_trade_pct,
                    sl_pct=sl,
                    tgt_pct=tgt,
                    tsl_pct=compiled.trailing_sl_pct,
                )
                cells.append(
                    OptimizeGridCell(
                        stop_loss_pct=sl,
                        target_pct=tgt,
                        total_trades=sim["total_trades"],
                        win_rate_pct=sim["win_rate_pct"],
                        profit_factor=sim["profit_factor"],
                        max_drawdown_pct=sim["max_drawdown_pct"],
                        total_return_pct=sim["total_return_pct"],
                        sharpe_ratio=sim["sharpe_ratio"],
                    )
                )

        best_cell = max(cells, key=lambda c: getattr(c, req.metric))
        return OptimizeSweepResponse(
            strategy_name=compiled.name,
            direction=compiled.direction,
            metric=req.metric,
            sl_values=sl_grid,
            target_values=tgt_grid,
            cells=cells,
            best_cell=best_cell,
            total_combinations=len(cells),
        )

    def run_walk_forward(self, req: WalkForwardRequest) -> WalkForwardResponse:
        df = backtest_engine._load_data()
        records = df.to_dict("records")
        compiled = backtest_engine.compile_prompt(req.prompt)
        sl_pct = compiled.stop_loss_pct if compiled.stop_loss_pct is not None else req.stop_loss_pct
        tgt_pct = compiled.target_pct if compiled.target_pct is not None else req.target_pct
        tsl_pct = compiled.trailing_sl_pct

        n_total = len(records)
        fold_size = max(120, n_total // req.folds)
        folds_out: List[WalkForwardFold] = []

        for f_idx in range(req.folds):
            start = f_idx * fold_size
            end = n_total if f_idx == req.folds - 1 else min(n_total, start + fold_size)
            chunk = records[start:end]
            if len(chunk) < 60:
                continue
            split = max(30, int(len(chunk) * req.train_ratio))
            train_rec = chunk[:split]
            test_rec = chunk[split:]
            if len(test_rec) < 25:
                continue

            is_sim = _simulate_compiled(
                train_rec, compiled, req.initial_capital, req.risk_per_trade_pct, sl_pct, tgt_pct, tsl_pct
            )
            oos_sim = _simulate_compiled(
                test_rec, compiled, req.initial_capital, req.risk_per_trade_pct, sl_pct, tgt_pct, tsl_pct
            )
            folds_out.append(
                WalkForwardFold(
                    fold_index=f_idx + 1,
                    train_candles=len(train_rec),
                    test_candles=len(test_rec),
                    in_sample_return_pct=is_sim["total_return_pct"],
                    out_of_sample_return_pct=oos_sim["total_return_pct"],
                    in_sample_sharpe=is_sim["sharpe_ratio"],
                    out_of_sample_sharpe=oos_sim["sharpe_ratio"],
                    in_sample_win_rate_pct=is_sim["win_rate_pct"],
                    out_of_sample_win_rate_pct=oos_sim["win_rate_pct"],
                    out_of_sample_trades=oos_sim["total_trades"],
                )
            )

        avg_is_sharpe = round(float(np.mean([f.in_sample_sharpe for f in folds_out])), 2) if folds_out else 0.0
        avg_oos_sharpe = round(float(np.mean([f.out_of_sample_sharpe for f in folds_out])), 2) if folds_out else 0.0
        avg_is_ret = round(float(np.mean([f.in_sample_return_pct for f in folds_out])), 2) if folds_out else 0.0
        avg_oos_ret = round(float(np.mean([f.out_of_sample_return_pct for f in folds_out])), 2) if folds_out else 0.0

        if abs(avg_is_sharpe) < 0.05:
            efficiency = 1.0 if avg_oos_sharpe >= 0 else 0.0
        else:
            efficiency = round(avg_oos_sharpe / abs(avg_is_sharpe), 2)

        if avg_oos_sharpe >= 0.4 and efficiency >= 0.60:
            risk = "LOW"
            verdict = "Strong out-of-sample stability across unseen folds. Strategy generalizes well with low curve-fitting risk."
        elif avg_oos_sharpe >= -0.1 and efficiency >= 0.25:
            risk = "MODERATE"
            verdict = "Moderate out-of-sample decay detected. Validate on live Paper Trading before increasing position size."
        else:
            risk = "HIGH"
            verdict = "High overfit warning: Out-of-sample Sharpe degraded sharply vs training windows. Simplify conditions or widen SL/Target."

        return WalkForwardResponse(
            strategy_name=compiled.name,
            direction=compiled.direction,
            train_ratio=req.train_ratio,
            folds=folds_out,
            avg_is_sharpe=avg_is_sharpe,
            avg_oos_sharpe=avg_oos_sharpe,
            avg_is_return_pct=avg_is_ret,
            avg_oos_return_pct=avg_oos_ret,
            efficiency_ratio=efficiency,
            overfit_risk=risk,
            verdict=verdict,
        )

    def run_monte_carlo(self, req: MonteCarloRequest) -> MonteCarloResponse:
        df = backtest_engine._load_data()
        records = df.to_dict("records")
        compiled = backtest_engine.compile_prompt(req.prompt)
        sl_pct = compiled.stop_loss_pct if compiled.stop_loss_pct is not None else req.stop_loss_pct
        tgt_pct = compiled.target_pct if compiled.target_pct is not None else req.target_pct

        base = _simulate_compiled(
            records, compiled, req.initial_capital, req.risk_per_trade_pct, sl_pct, tgt_pct, compiled.trailing_sl_pct
        )
        pnls = np.array(base["trade_pnls"], dtype=float)
        n_trades = len(pnls)

        if n_trades < 3:
            flat = [round(req.initial_capital, 2)] * 5
            return MonteCarloResponse(
                strategy_name=compiled.name,
                simulations=req.simulations,
                base_trades_count=n_trades,
                initial_capital=req.initial_capital,
                median_return_pct=base["total_return_pct"],
                p5_return_pct=base["total_return_pct"],
                p95_return_pct=base["total_return_pct"],
                median_max_dd_pct=base["max_drawdown_pct"],
                p95_max_dd_pct=base["max_drawdown_pct"],
                p99_max_dd_pct=base["max_drawdown_pct"],
                risk_of_ruin_pct=0.0,
                ruin_threshold_pct=req.ruin_drawdown_pct,
                percentile_paths={"p5": flat, "p50": flat, "p95": flat},
                verdict="Too few trades (<3) for statistically meaningful Monte Carlo resampling.",
            )

        rng = np.random.default_rng(req.seed)
        # Vectorized bootstrap resampling: (simulations, n_trades)
        sampled = rng.choice(pnls, size=(req.simulations, n_trades), replace=True)
        cum_pnl = np.cumsum(sampled, axis=1)
        equity_paths = np.concatenate(
            [np.full((req.simulations, 1), req.initial_capital), req.initial_capital + cum_pnl],
            axis=1,
        )
        running_peaks = np.maximum.accumulate(equity_paths, axis=1)
        dd_matrix = ((running_peaks - equity_paths) / np.maximum(running_peaks, 1.0)) * 100.0
        max_dds = np.max(dd_matrix, axis=1)
        term_returns = ((equity_paths[:, -1] - req.initial_capital) / req.initial_capital) * 100.0

        p5_ret = round(float(np.percentile(term_returns, 5)), 2)
        med_ret = round(float(np.percentile(term_returns, 50)), 2)
        p95_ret = round(float(np.percentile(term_returns, 95)), 2)

        med_dd = round(float(np.percentile(max_dds, 50)), 2)
        p95_dd = round(float(np.percentile(max_dds, 95)), 2)
        p99_dd = round(float(np.percentile(max_dds, 99)), 2)
        ruin_pct = round(float(np.mean(max_dds >= req.ruin_drawdown_pct) * 100.0), 2)

        # Downsample envelope curves to at most 40 clean chart points
        step_indices = np.linspace(0, equity_paths.shape[1] - 1, min(40, equity_paths.shape[1]), dtype=int)
        p5_path = [round(float(v), 2) for v in np.percentile(equity_paths[:, step_indices], 5, axis=0)]
        p50_path = [round(float(v), 2) for v in np.percentile(equity_paths[:, step_indices], 50, axis=0)]
        p95_path = [round(float(v), 2) for v in np.percentile(equity_paths[:, step_indices], 95, axis=0)]

        if ruin_pct <= 2.0 and p95_dd <= req.ruin_drawdown_pct:
            verdict = f"Resilient equity distribution: 95th-percentile worst drawdown is {p95_dd}% with {ruin_pct}% Risk of Ruin."
        elif ruin_pct <= 10.0:
            verdict = f"Moderate tail risk: 95th-percentile drawdown reaches {p95_dd}% ({ruin_pct}% paths hit {req.ruin_drawdown_pct}% DD). Consider halving risk per trade."
        else:
            verdict = f"High Risk of Ruin ({ruin_pct}%): Reduce risk per trade below 1.0% or tighten stop-loss discipline before sizing up."

        return MonteCarloResponse(
            strategy_name=compiled.name,
            simulations=req.simulations,
            base_trades_count=n_trades,
            initial_capital=req.initial_capital,
            median_return_pct=med_ret,
            p5_return_pct=p5_ret,
            p95_return_pct=p95_ret,
            median_max_dd_pct=med_dd,
            p95_max_dd_pct=p95_dd,
            p99_max_dd_pct=p99_dd,
            risk_of_ruin_pct=ruin_pct,
            ruin_threshold_pct=req.ruin_drawdown_pct,
            percentile_paths={"p5": p5_path, "p50": p50_path, "p95": p95_path},
            verdict=verdict,
        )

    def combine_portfolio(self, req: PortfolioCombineRequest) -> PortfolioCombineResponse:
        df = backtest_engine._load_data()
        records = df.to_dict("records")

        total_w = sum(s.weight for s in req.strategies)
        summaries: List[PortfolioStrategySummary] = []
        equity_arrays: Dict[str, np.ndarray] = {}
        return_series: Dict[str, np.ndarray] = {}
        timestamps: List[str] = []

        for idx, st in enumerate(req.strategies):
            compiled = backtest_engine.compile_prompt(st.prompt)
            sl = compiled.stop_loss_pct if compiled.stop_loss_pct is not None else st.stop_loss_pct
            tgt = compiled.target_pct if compiled.target_pct is not None else st.target_pct
            sim = _simulate_compiled(
                records,
                compiled,
                req.initial_capital,
                req.risk_per_trade_pct,
                sl,
                tgt,
                compiled.trailing_sl_pct,
                capture_curve=True,
            )
            curve = sim["equity_curve"]
            if not timestamps:
                timestamps = [pt.timestamp for pt in curve]

            eq_arr = np.array([pt.equity for pt in curve], dtype=float)
            ret_arr = np.diff(eq_arr) / np.maximum(eq_arr[:-1], 1.0)
            unique_name = st.name if st.name not in equity_arrays else f"{st.name} #{idx + 1}"
            equity_arrays[unique_name] = eq_arr
            return_series[unique_name] = ret_arr

            summaries.append(
                PortfolioStrategySummary(
                    name=unique_name,
                    direction=compiled.direction,
                    weight_pct=round((st.weight / total_w) * 100.0, 1),
                    total_trades=sim["total_trades"],
                    win_rate_pct=sim["win_rate_pct"],
                    total_return_pct=sim["total_return_pct"],
                    max_drawdown_pct=sim["max_drawdown_pct"],
                    sharpe_ratio=sim["sharpe_ratio"],
                )
            )

        # Build weighted combined equity curve
        names = [s.name for s in summaries]
        weights = [s.weight_pct / 100.0 for s in summaries]
        min_len = min(len(equity_arrays[n]) for n in names)
        combined_eq = np.zeros(min_len, dtype=float)
        for n, w in zip(names, weights):
            combined_eq += w * equity_arrays[n][:min_len]

        peak = req.initial_capital
        combined_max_dd = 0.0
        combined_curve: List[EquityPoint] = []
        for i in range(min_len):
            val = float(combined_eq[i])
            peak = max(peak, val)
            dd = round(((peak - val) / max(peak, 1.0)) * 100.0, 2)
            combined_max_dd = max(combined_max_dd, dd)
            combined_curve.append(
                EquityPoint(timestamp=timestamps[i], equity=round(val, 2), drawdown_pct=dd)
            )

        comb_ret = round(((float(combined_eq[-1]) - req.initial_capital) / req.initial_capital) * 100.0, 2)
        comb_bar_rets = np.diff(combined_eq) / np.maximum(combined_eq[:-1], 1.0)
        std_c = float(np.std(comb_bar_rets))
        comb_sharpe = round((float(np.mean(comb_bar_rets)) / max(std_c, 1e-6)) * float(np.sqrt(252.0 * 7)), 2) if std_c > 1e-9 else 0.0

        avg_standalone_dd = round(float(np.mean([s.max_drawdown_pct for s in summaries])), 2)
        dd_reduction = round(avg_standalone_dd - combined_max_dd, 2)

        # Pairwise Pearson correlation matrix
        corr_matrix: Dict[str, Dict[str, float]] = {}
        for a in names:
            corr_matrix[a] = {}
            ra = return_series[a][: min_len - 1]
            for b in names:
                rb = return_series[b][: min_len - 1]
                if a == b:
                    corr_matrix[a][b] = 1.0
                elif float(np.std(ra)) < 1e-12 or float(np.std(rb)) < 1e-12:
                    corr_matrix[a][b] = 0.0
                else:
                    c = float(np.corrcoef(ra, rb)[0, 1])
                    corr_matrix[a][b] = 0.0 if np.isnan(c) else round(c, 2)

        return PortfolioCombineResponse(
            combined_return_pct=comb_ret,
            combined_max_dd_pct=round(combined_max_dd, 2),
            combined_sharpe=comb_sharpe,
            avg_standalone_max_dd_pct=avg_standalone_dd,
            diversification_dd_reduction_pct=dd_reduction,
            strategy_summaries=summaries,
            correlation_matrix=corr_matrix,
            combined_equity_curve=combined_curve,
        )


quant_lab_service = QuantValidationLabService()
