import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app


@pytest.mark.anyio
async def test_phase_p12_parameter_sweep_heatmap():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/backtest/optimize",
            json={
                "prompt": "Buy NIFTY when price crosses above VWAP and RSI < 65",
                "sl_values": [0.5, 0.8, 1.2],
                "target_values": [1.0, 1.6, 2.2],
                "metric": "sharpe_ratio",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["total_combinations"] == 9
        assert len(data["cells"]) == 9
        best = data["best_cell"]
        max_sharpe = max(c["sharpe_ratio"] for c in data["cells"])
        assert best["sharpe_ratio"] == max_sharpe


@pytest.mark.anyio
async def test_phase_p12_walk_forward_and_monte_carlo():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Walk-Forward 3-Fold 70/30 Validation
        wf_res = await ac.post(
            "/api/v1/backtest/walk-forward",
            json={
                "prompt": "Buy NIFTY when price crosses above VWAP and RSI < 65 with 0.8% SL and 1.6% target",
                "train_ratio": 0.70,
                "folds": 3,
            },
        )
        assert wf_res.status_code == 200
        wf = wf_res.json()
        assert len(wf["folds"]) == 3
        assert wf["overfit_risk"] in ("LOW", "MODERATE", "HIGH")
        assert len(wf["verdict"]) > 15

        # 2. Monte Carlo 500-Path Stress Test
        mc_res = await ac.post(
            "/api/v1/backtest/monte-carlo",
            json={
                "prompt": "Buy NIFTY when price crosses above VWAP and RSI < 65 with 0.8% SL and 1.6% target",
                "simulations": 500,
                "ruin_drawdown_pct": 20.0,
                "seed": 42,
            },
        )
        assert mc_res.status_code == 200
        mc = mc_res.json()
        assert mc["simulations"] == 500
        assert mc["p5_return_pct"] <= mc["median_return_pct"] <= mc["p95_return_pct"]
        assert mc["median_max_dd_pct"] <= mc["p95_max_dd_pct"] <= mc["p99_max_dd_pct"]
        assert 0.0 <= mc["risk_of_ruin_pct"] <= 100.0
        assert set(mc["percentile_paths"].keys()) == {"p5", "p50", "p95"}
        assert len(mc["percentile_paths"]["p50"]) >= 5


@pytest.mark.anyio
async def test_phase_p12_multi_strategy_portfolio_combiner():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.post(
            "/api/v1/backtest/portfolio-combine",
            json={
                "strategies": [
                    {
                        "name": "VWAP Long",
                        "prompt": "Buy NIFTY when price crosses above VWAP and RSI < 65 with 0.8% SL and 1.6% target",
                        "weight": 1.0,
                    },
                    {
                        "name": "SuperTrend Short",
                        "prompt": "Short NIFTY when SuperTrend is bearish and price < VWAP with 0.6% SL and 1.4% target",
                        "weight": 1.0,
                    },
                    {
                        "name": "EMA MACD Cross",
                        "prompt": "Buy NIFTY when EMA 9 crosses above EMA 20 and MACD > MACD signal",
                        "weight": 1.0,
                    },
                ],
                "initial_capital": 500000.0,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert len(data["strategy_summaries"]) == 3
        total_wt = sum(s["weight_pct"] for s in data["strategy_summaries"])
        assert abs(total_wt - 100.0) < 0.5
        assert len(data["combined_equity_curve"]) >= 20

        # Correlation matrix diagonal == 1.0 and symmetric bounds [-1, 1]
        corr = data["correlation_matrix"]
        names = list(corr.keys())
        assert len(names) == 3
        for a in names:
            assert corr[a][a] == 1.0
            for b in names:
                assert -1.0 <= corr[a][b] <= 1.0
                assert abs(corr[a][b] - corr[b][a]) < 0.01
