import math
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.services.options_service import (
    black_scholes_greeks,
    calculate_max_pain,
    options_service,
)
from app.services.paper_trading_service import paper_engine
from app.schemas.options import OptionLegQuote, OptionStrikeRow


def test_black_scholes_greeks_and_put_call_parity():
    spot = 24000.0
    strike = 24000.0
    dte = 7.0
    iv = 14.0
    rate = 0.065

    ce = black_scholes_greeks(spot, strike, dte, iv, "CE", rate=rate)
    pe = black_scholes_greeks(spot, strike, dte, iv, "PE", rate=rate)

    # Put-Call parity: C - P == S - K * exp(-rT)
    expected_diff = spot - strike * math.exp(-rate * (dte / 365.0))
    assert abs((ce["ltp"] - pe["ltp"]) - expected_diff) < 1.0

    # Standard ATM Greek properties
    assert 0.45 < ce["delta"] < 0.60
    assert -0.60 < pe["delta"] < -0.40
    assert ce["theta"] < 0 and pe["theta"] < 0
    assert ce["gamma"] > 0 and ce["vega"] > 0


def test_exact_max_pain_calculation():
    def _q(oi):
        return OptionLegQuote(ltp=50.0, oi=oi, iv=13.5, delta=0.5, theta=-10.0, gamma=0.001, vega=8.0)

    # Heavy both-side OI concentrated at 24200 -> Max Pain must be 24200
    rows = [
        OptionStrikeRow(strike=24000.0, call=_q(100000), put=_q(200000)),
        OptionStrikeRow(strike=24200.0, call=_q(5000000), put=_q(5000000)),
        OptionStrikeRow(strike=24400.0, call=_q(200000), put=_q(100000)),
    ]
    assert calculate_max_pain(rows) == 24200.0


@pytest.mark.anyio
async def test_live_candles_stream_endpoint_and_position_overlay():
    uid = "candles_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Open a position so open_positions overlay returns entry/SL/target lines
        await ac.post(
            f"/api/v1/paper/orders?user_id={uid}",
            json={"symbol": "NIFTY 50", "side": "BUY", "quantity": 10, "stop_loss_pct": 0.5, "target_pct": 1.0},
        )
        res = await ac.get(f"/api/v1/stream/candles?symbol=NIFTY+50&timeframe_seconds=60&limit=80&user_id={uid}")
        assert res.status_code == 200
        data = res.json()
        assert data["symbol"] == "NIFTY 50"
        candles = data["candles"]
        assert len(candles) >= 50
        # Strictly ascending timestamps required by TradingView Lightweight Charts
        times = [c["time"] for c in candles]
        assert times == sorted(set(times))
        assert all(k in candles[-1] for k in ("open", "high", "low", "close", "ema_20", "ema_50", "vwap"))
        assert len(data["open_positions"]) == 1
        assert data["open_positions"][0]["stop_loss_price"] is not None


@pytest.mark.anyio
async def test_option_chain_payoff_presets_and_paper_deploy():
    uid = "options_paper_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Full strike-by-strike Option Chain
        chain_res = await ac.get("/api/v1/options/chain?underlying=NIFTY+50&strikes_each_side=8")
        assert chain_res.status_code == 200
        chain = chain_res.json()
        assert chain["underlying"] == "NIFTY 50"
        assert chain["lot_size"] == 75
        assert len(chain["strikes"]) == 17
        assert chain["atm_straddle_premium"] > 0
        assert chain["call_resistance_strike"] >= chain["atm_strike"]
        assert chain["put_support_strike"] <= chain["atm_strike"]
        assert any(r["is_atm"] for r in chain["strikes"])
        assert any(r["is_max_pain"] for r in chain["strikes"])

        # 2. Iron Condor payoff (defined profit & defined loss, 2 breakevens, positive Theta)
        ic_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "NIFTY 50", "preset": "IRON_CONDOR", "lots": 1},
        )
        assert ic_res.status_code == 200
        ic = ic_res.json()
        assert len(ic["legs"]) == 4
        assert ic["max_profit"] is not None and ic["max_profit"] > 0
        assert ic["max_loss"] is not None and ic["max_loss"] < 0
        assert len(ic["breakevens"]) == 2
        assert ic["net_theta"] > 0
        assert len(ic["payoff_curve"]) == 81

        # 3. Short Straddle payoff (unlimited upside risk)
        ss_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "BANKNIFTY", "preset": "SHORT_STRADDLE", "lots": 1},
        )
        assert ss_res.status_code == 200
        ss = ss_res.json()
        assert ss["max_loss"] is None
        assert ss["max_loss_label"] == "Unlimited"
        assert ss["max_profit"] > 0

        # 4. Bull Call Spread (positive net Delta, defined risk)
        bcs_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "NIFTY 50", "preset": "BULL_CALL_SPREAD", "lots": 1},
        )
        assert bcs_res.status_code == 200
        assert bcs_res.json()["net_delta"] > 0

        # 5. Deploy 4-leg Iron Condor directly into Paper Trading portfolio
        dep_res = await ac.post(
            f"/api/v1/paper/options/deploy?user_id={uid}",
            json={"underlying": "NIFTY 50", "preset": "IRON_CONDOR", "lots": 1},
        )
        assert dep_res.status_code == 200
        dep = dep_res.json()
        assert dep["legs_deployed"] == 4

        port_res = await ac.get(f"/api/v1/paper/portfolio?user_id={uid}")
        assert port_res.status_code == 200
        assert len(port_res.json()["open_positions"]) == 4


@pytest.mark.anyio
async def test_phase_p11_dynamic_t_plus_n_what_if_and_calendar_spreads():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Iron Condor at T+0 vs T+1d with IV Crush (-3%): short-vega/positive-theta must gain MTM!
        t0_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "NIFTY 50", "preset": "IRON_CONDOR", "lots": 1, "days_forward": 0, "iv_shift_pct": 0},
        )
        assert t0_res.status_code == 200
        t0 = t0_res.json()
        assert len(t0["target_date_curve"]) == 81
        assert all(p["target_pnl"] is not None for p in t0["payoff_curve"])

        crush_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "NIFTY 50", "preset": "IRON_CONDOR", "lots": 1, "days_forward": 1.0, "iv_shift_pct": -3.0},
        )
        assert crush_res.status_code == 200
        crush = crush_res.json()
        # Positive Theta + IV Crush must lift simulated MTM P&L above T+0
        assert crush["simulated_mtm_pnl"] > t0["simulated_mtm_pnl"]

        # 2. Calendar Spread (near-week short + next-week long -> positive Vega & defined tent peak)
        cal_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "NIFTY 50", "preset": "CALENDAR_SPREAD", "lots": 1, "days_forward": 0.5, "iv_shift_pct": 2.0},
        )
        assert cal_res.status_code == 200
        cal = cal_res.json()
        assert len(cal["legs"]) == 2
        assert any(l["expiry_offset_days"] == 7 for l in cal["legs"])
        assert cal["net_vega"] > 0
        assert cal["max_profit"] is not None and cal["max_profit"] > 0

        # 3. Diagonal Spread preset
        diag_res = await ac.post(
            "/api/v1/options/payoff",
            json={"underlying": "BANKNIFTY", "preset": "DIAGONAL_SPREAD", "lots": 1},
        )
        assert diag_res.status_code == 200
        assert len(diag_res.json()["legs"]) == 2


@pytest.mark.anyio
async def test_phase_p11_intraday_oi_snapshot_and_trend_tracker():
    from app.core.database import local_db

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        snap_res = await ac.post("/api/v1/options/oi-snapshot?underlying=NIFTY%2050")
        assert snap_res.status_code == 200
        snap = snap_res.json()
        assert snap["pcr"] > 0
        assert snap["total_ce_oi"] > 0 and snap["total_pe_oi"] > 0

        trend_res = await ac.get("/api/v1/options/oi-trend?underlying=NIFTY%2050")
        assert trend_res.status_code == 200
        trend = trend_res.json()
        assert trend["underlying"] == "NIFTY 50"
        assert len(trend["snapshots"]) >= 6
        assert len(trend["strike_buildups"]) >= 6
        assert trend["dominant_signal"] in (
            "BULLISH_PUT_WRITING",
            "BEARISH_CALL_WRITING",
            "SHORT_COVERING_RALLY",
            "RANGEBOUND_WRITING",
        )

        # Verify oi_snapshots is persisted & included in SQLite JSON backup
        archive = local_db.export_json_archive()
        assert "oi_snapshots" in archive["tables"]
        assert len(archive["tables"]["oi_snapshots"]) >= 1
