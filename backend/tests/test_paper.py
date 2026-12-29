from datetime import datetime, timezone
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.schemas.market import TickData
from app.services.paper_trading_service import calculate_indian_charges, paper_engine
from app.services.risk_engine import risk_engine


def _make_tick(symbol: str, ltp: float) -> TickData:
    return TickData(
        symbol=symbol,
        ltp=ltp,
        change=0.0,
        change_percent=0.0,
        high=ltp + 5.0,
        low=ltp - 5.0,
        open=ltp,
        close=ltp,
        volume=10000,
        timestamp=datetime.now(timezone.utc).isoformat(),
    )


def test_indian_charges_calculation():
    buy_chg = calculate_indian_charges(500000.0, "BUY")
    sell_chg = calculate_indian_charges(500000.0, "SELL")
    # Flat ₹20 brokerage + 18% GST alone is ₹23.60; SELL includes 0.025% STT (₹125)
    assert buy_chg > 23.6
    assert sell_chg > buy_chg + 100.0


@pytest.mark.anyio
async def test_manual_paper_order_mtm_close_risk_sync_and_sqlite_persistence():
    uid = "paper_manual_user"
    risk_engine.reset_state(uid)
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)
    await paper_engine.process_tick(_make_tick("NIFTY 50", 24000.0))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Place manual MARKET BUY
        res = await ac.post(
            f"/api/v1/paper/orders?user_id={uid}",
            json={
                "symbol": "NIFTY 50",
                "side": "BUY",
                "quantity": 25,
                "order_type": "MARKET",
                "stop_loss_pct": 1.0,
                "target_pct": 2.0,
                "slippage_pct": 0.05,
                "feed_risk_guardian": True,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "FILLED"
        pos = body["position"]
        assert pos["entry_price"] == 24012.0  # 24000 * 1.0005 slippage
        assert pos["stop_loss_price"] < pos["entry_price"]
        assert pos["target_price"] > pos["entry_price"]

        # 2. Push favorable live tick & verify live MTM unrealized PnL
        await paper_engine.process_tick(_make_tick("NIFTY 50", 24112.0))
        port_res = await ac.get(f"/api/v1/paper/portfolio?user_id={uid}")
        assert port_res.status_code == 200
        port = port_res.json()
        assert len(port["open_positions"]) == 1
        assert port["unrealized_pnl"] == 2500.0  # (24112 - 24012) * 25

        # 3. Close position manually -> check net PnL, charges, and Risk Guardian sync
        close_res = await ac.post(f"/api/v1/paper/positions/{pos['position_id']}/close?user_id={uid}")
        assert close_res.status_code == 200
        trade = close_res.json()
        assert trade["exit_reason"] == "MANUAL_CLOSE"
        assert trade["charges"] > 40.0
        assert trade["net_pnl"] == round(trade["gross_pnl"] - trade["charges"], 2)

        # Verify manual paper trade fed into Risk Guardian
        risk_trades = risk_engine.get_trades(uid)
        assert len(risk_trades) == 1
        assert "[PAPER]" in risk_trades[0].symbol

        # 4. Simulate server restart & confirm SQLite reload
        paper_engine.clear_memory_cache()
        reloaded_res = await ac.get(f"/api/v1/paper/portfolio?user_id={uid}")
        assert reloaded_res.status_code == 200
        reloaded = reloaded_res.json()
        assert reloaded["total_closed_trades"] == 1
        assert reloaded["realized_net_pnl"] == trade["net_pnl"]
        assert reloaded["win_rate_pct"] == 100.0

        # 5. CSV Export check
        csv_res = await ac.get(f"/api/v1/paper/export?user_id={uid}")
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers["content-type"]
        assert trade["trade_id"] in csv_res.text


@pytest.mark.anyio
async def test_limit_order_and_trailing_stop_loss_auto_trigger():
    uid = "paper_limit_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)
    await paper_engine.process_tick(_make_tick("BANKNIFTY", 52000.0))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Queue LIMIT BUY below current LTP
        res = await ac.post(
            f"/api/v1/paper/orders?user_id={uid}",
            json={
                "symbol": "BANKNIFTY",
                "side": "BUY",
                "quantity": 15,
                "order_type": "LIMIT",
                "limit_price": 51800.0,
                "stop_loss_pct": 0.5,
                "target_pct": 5.0,
                "trailing_sl_pct": 0.5,
                "slippage_pct": 0.0,
                "feed_risk_guardian": False,
            },
        )
        assert res.status_code == 200
        assert res.json()["status"] == "PENDING"

        # Price drops to limit -> auto fills
        await paper_engine.process_tick(_make_tick("BANKNIFTY", 51790.0))
        port = paper_engine.get_portfolio_summary(uid)
        assert len(port.pending_orders) == 0
        assert len(port.open_positions) == 1
        initial_sl = port.open_positions[0].stop_loss_price

        # Price rallies strongly -> trailing SL ratchets higher
        await paper_engine.process_tick(_make_tick("BANKNIFTY", 52500.0))
        port_up = paper_engine.get_portfolio_summary(uid)
        raised_sl = port_up.open_positions[0].stop_loss_price
        assert raised_sl > initial_sl

        # Price pulls back below raised trailing SL -> auto closes with TRAILING_SL_HIT
        await paper_engine.process_tick(_make_tick("BANKNIFTY", raised_sl - 5.0))
        port_after = paper_engine.get_portfolio_summary(uid)
        assert len(port_after.open_positions) == 0
        assert len(port_after.recent_trades) == 1
        assert port_after.recent_trades[0].exit_reason == "TRAILING_SL_HIT"
        assert port_after.recent_trades[0].gross_pnl > 0


@pytest.mark.anyio
async def test_automated_strategy_forward_tester_live_entry_target_and_controls():
    uid = "paper_strat_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)
    await paper_engine.process_tick(_make_tick("NIFTY 50", 24000.0), now_ts=1_700_000_000.0)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Deploy Intraday Breakout strategy (Close > EMA20 on candle close)
        start_res = await ac.post(
            f"/api/v1/paper/strategies/start?user_id={uid}",
            json={
                "prompt": "Intraday range breakout above high",
                "symbol": "NIFTY 50",
                "timeframe_seconds": 10,
                "capital_allocation": 150000.0,
                "risk_per_trade_pct": 2.0,
                "stop_loss_pct": 0.5,
                "target_pct": 1.0,
                "slippage_pct": 0.02,
                "auto_square_off_ist": False,
                "backtest_win_rate_pct": 58.0,
            },
        )
        assert start_res.status_code == 200
        strat = start_res.json()
        sid = strat["strategy_id"]
        assert strat["status"] == "RUNNING"
        assert strat["backtest_win_rate_pct"] == 58.0

        # Feed ticks across a candle boundary above EMA20 to trigger live bot entry
        await paper_engine.process_tick(_make_tick("NIFTY 50", 24080.0), now_ts=1_700_000_005.0)
        await paper_engine.process_tick(_make_tick("NIFTY 50", 24120.0), now_ts=1_700_000_020.0)

        port = paper_engine.get_portfolio_summary(uid)
        assert len(port.open_positions) == 1
        bot_pos = port.open_positions[0]
        assert bot_pos.source == "STRATEGY"
        assert bot_pos.strategy_id == sid

        # Push tick past Target -> auto closes with TARGET_HIT & increments strategy stats
        await paper_engine.process_tick(_make_tick("NIFTY 50", bot_pos.target_price + 10.0), now_ts=1_700_000_025.0)
        strats_res = await ac.get(f"/api/v1/paper/strategies?user_id={uid}")
        assert strats_res.status_code == 200
        s_after = next(s for s in strats_res.json() if s["strategy_id"] == sid)
        assert s_after["live_trades"] == 1
        assert s_after["winning_trades"] == 1
        assert s_after["win_rate_pct"] == 100.0
        assert s_after["realized_net_pnl"] > 0

        # Pause -> Resume -> Stop controls
        p_res = await ac.post(f"/api/v1/paper/strategies/{sid}/pause?user_id={uid}")
        assert p_res.status_code == 200 and p_res.json()["status"] == "PAUSED"
        r_res = await ac.post(f"/api/v1/paper/strategies/{sid}/resume?user_id={uid}")
        assert r_res.status_code == 200 and r_res.json()["status"] == "RUNNING"
        st_res = await ac.post(f"/api/v1/paper/strategies/{sid}/stop?user_id={uid}")
        assert st_res.status_code == 200 and st_res.json()["status"] == "STOPPED"


@pytest.mark.anyio
async def test_automated_short_vwap_strategy_live_paper_execution():
    uid = "paper_short_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)
    await paper_engine.process_tick(_make_tick("BANKNIFTY", 52000.0), now_ts=1_700_100_000.0)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.post(
            f"/api/v1/paper/strategies/start?user_id={uid}",
            json={
                "prompt": "Short BANKNIFTY below VWAP with 0.6% SL and 1.2% target",
                "symbol": "BANKNIFTY",
                "timeframe_seconds": 10,
                "capital_allocation": 150000.0,
                "stop_loss_pct": 0.6,
                "target_pct": 1.2,
                "slippage_pct": 0.02,
                "auto_square_off_ist": False,
            },
        )
        assert res.status_code == 200
        strat = res.json()
        assert strat["direction"] == "SELL"
        assert "vwap" in strat["latest_indicators"]
        assert "supertrend" in strat["latest_indicators"]
        assert "macd" in strat["latest_indicators"]

        # Drop price cleanly below VWAP across a candle boundary to trigger automated SHORT entry
        await paper_engine.process_tick(_make_tick("BANKNIFTY", 51850.0), now_ts=1_700_100_005.0)
        await paper_engine.process_tick(_make_tick("BANKNIFTY", 51750.0), now_ts=1_700_100_020.0)

        port = paper_engine.get_portfolio_summary(uid)
        assert len(port.open_positions) == 1
        short_pos = port.open_positions[0]
        assert short_pos.side == "SELL"
        assert short_pos.target_price < short_pos.entry_price
        assert short_pos.stop_loss_price > short_pos.entry_price

        # Drop below short target -> closes profitably with TARGET_HIT
        await paper_engine.process_tick(_make_tick("BANKNIFTY", short_pos.target_price - 20.0), now_ts=1_700_100_025.0)
        port_done = paper_engine.get_portfolio_summary(uid)
        assert len(port_done.open_positions) == 0
        assert len(port_done.recent_trades) == 1
        assert port_done.recent_trades[0].side == "SELL"
        assert port_done.recent_trades[0].exit_reason == "TARGET_HIT"
        assert port_done.recent_trades[0].net_pnl > 0
