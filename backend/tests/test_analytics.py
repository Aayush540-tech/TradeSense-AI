from unittest.mock import AsyncMock, patch
import pytest
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.schemas.risk import TradeOrder
from app.services.coach_service import auto_order_sync
from app.services.paper_trading_service import paper_engine
from app.services.risk_engine import risk_engine
from app.services.upstox_service import upstox_client


@pytest.mark.anyio
async def test_custom_nse_watchlist_and_equity_paper_trading():
    uid = "watchlist_paper_user"
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Add RELIANCE from built-in NSE catalog
        add_res = await ac.post("/api/v1/broker/watchlist", json={"symbol": "RELIANCE"})
        assert add_res.status_code == 200
        assert add_res.json()["instrument_key"] == "NSE_EQ|INE002A01018"

        # 2. Verify watchlist GET returns RELIANCE + full catalog
        get_res = await ac.get("/api/v1/broker/watchlist")
        assert get_res.status_code == 200
        wl = get_res.json()
        assert any(i["symbol"] == "RELIANCE" for i in wl["items"])
        assert len(wl["catalog"]) >= 10

        # 3. Paper trade RELIANCE at equity price (~₹1,285, not index price)
        ord_res = await ac.post(
            f"/api/v1/paper/orders?user_id={uid}",
            json={"symbol": "RELIANCE", "side": "BUY", "quantity": 50, "order_type": "MARKET", "slippage_pct": 0.0},
        )
        assert ord_res.status_code == 200
        pos = ord_res.json()["position"]
        assert 1000.0 < pos["entry_price"] < 2000.0

        # 4. Delete RELIANCE from watchlist
        del_res = await ac.delete("/api/v1/broker/watchlist/RELIANCE")
        assert del_res.status_code == 200
        after_res = await ac.get("/api/v1/broker/watchlist")
        assert all(i["symbol"] != "RELIANCE" for i in after_res.json()["items"])


@pytest.mark.anyio
async def test_auto_order_sync_toggle_and_cycle():
    uid = "auto_sync_user"
    risk_engine.reset_state(uid)
    upstox_client.set_access_token("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_autosync", "Ayush")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        cfg_res = await ac.patch(
            "/api/v1/broker/auto-sync",
            json={"enabled": True, "interval_seconds": 45},
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["enabled"] is True
        assert cfg_res.json()["interval_seconds"] == 45

        # Run single sync cycle against mocked completed Upstox order
        mock_orders = [
            TradeOrder(
                order_id="upx_auto_501",
                symbol="HDFCBANK",
                transaction_type="BUY",
                quantity=10,
                price=1760.0,
                pnl=0.0,
                capital_allocated=17600.0,
            )
        ]
        with patch.object(upstox_client, "fetch_completed_orders", new=AsyncMock(return_value=mock_orders)):
            count = await auto_order_sync.sync_once(user_id=uid)
            assert count == 1
            assert len(risk_engine.get_trades(uid)) == 1

        # Clean up toggle & disconnect
        await ac.patch("/api/v1/broker/auto-sync", json={"enabled": False})
        upstox_client.disconnect()


@pytest.mark.anyio
async def test_analytics_overview_hourly_tilt_cost_and_coach_debrief():
    uid = "coach_test_user"
    risk_engine.reset_state(uid)
    await paper_engine.reset_account(initial_capital=500000.0, user_id=uid)

    # 1. Record a disciplined winning trade during 10:00–12:00 IST (10:30 IST = 05:00 UTC)
    await risk_engine.record_trade(
        TradeOrder(
            order_id="ord_good_morning",
            symbol="NIFTY 50",
            transaction_type="BUY",
            quantity=50,
            price=24100.0,
            pnl=6500.0,
            capital_allocated=20000.0,
            timestamp="2026-12-29T10:30:00+05:30",
        ),
        user_id=uid,
    )

    # 2. Record an over-leveraged losing trade during 09:15–10:00 IST (triggers OVER_LEVERAGING alert!)
    await risk_engine.record_trade(
        TradeOrder(
            order_id="ord_tilt_open",
            symbol="BANKNIFTY",
            transaction_type="BUY",
            quantity=120,
            price=51800.0,
            pnl=-4200.0,
            capital_allocated=85000.0,  # >10% of 5L -> triggers alert immediately!
            timestamp="2026-12-29T09:22:00+05:30",
        ),
        user_id=uid,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        ov_res = await ac.get(f"/api/v1/analytics/overview?user_id={uid}&days=30")
        assert ov_res.status_code == 200
        ov = ov_res.json()
        assert ov["total_trades"] == 2
        assert ov["combined_net_pnl"] == 2300.0
        assert ov["combined_win_rate_pct"] == 50.0
        assert ov["best_window"] == "10:00–12:00"
        assert ov["worst_window"] == "09:15–10:00"
        assert ov["total_alerts"] >= 1
        assert len(ov["hourly_breakdown"]) == 5

        # English End-of-Day AI Coach Debrief
        en_res = await ac.post(
            f"/api/v1/analytics/debrief?user_id={uid}",
            json={"language": "en", "days": 30},
        )
        assert en_res.status_code == 200
        debrief_en = en_res.json()
        assert "headline_verdict" in debrief_en
        assert len(debrief_en["strengths"]) >= 1
        assert len(debrief_en["mistake_patterns"]) >= 1
        assert len(debrief_en["action_plan_tomorrow"]) >= 1
        assert any("09:30" in a for a in debrief_en["action_plan_tomorrow"])
        assert "TradeSense AI" in debrief_en["disclaimer"]

        # Hindi End-of-Day AI Coach Debrief
        hi_res = await ac.post(
            f"/api/v1/analytics/debrief?user_id={uid}",
            json={"language": "hi", "days": 30},
        )
        assert hi_res.status_code == 200
        assert "दैनिक ट्रेडिंग कोच" in hi_res.json()["vernacular_summary"]
