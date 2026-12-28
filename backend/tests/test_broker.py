from unittest.mock import AsyncMock, patch
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import settings
from app.main import app
from app.schemas.risk import TradeOrder
from app.services.market_feed import market_feed
from app.services.paper_trading_service import LiveCandleAggregator
from app.services.risk_engine import risk_engine
from app.services.upstox_service import UpstoxClient, upstox_client


def test_upstox_quotes_and_option_chain_parsers():
    sample_quotes = {
        "NSE_INDEX:Nifty 50": {
            "instrument_token": "NSE_INDEX|Nifty 50",
            "last_price": 24325.5,
            "net_change": 125.5,
            "volume": 0,
            "ohlc": {"open": 24210.0, "high": 24360.0, "low": 24180.0, "close": 24200.0},
        },
        "NSE_INDEX:Nifty Bank": {
            "instrument_token": "NSE_INDEX|Nifty Bank",
            "last_price": 52150.0,
            "net_change": -150.0,
            "volume": 0,
            "ohlc": {"open": 52300.0, "high": 52400.0, "low": 52050.0, "close": 52300.0},
        },
    }
    ticks = UpstoxClient.parse_quotes_payload(sample_quotes)
    assert len(ticks) == 2
    nifty = next(t for t in ticks if t.symbol == "NIFTY 50")
    assert nifty.ltp == 24325.5
    assert nifty.change == 125.5
    assert nifty.change_percent == 0.52

    sample_chain = [
        {
            "underlying_spot_price": 24310.0,
            "strike_price": 24300.0,
            "call_options": {"market_data": {"oi": 1000000}, "option_greeks": {"iv": 12.4}},
            "put_options": {"market_data": {"oi": 1300000}, "option_greeks": {"iv": 13.0}},
        },
        {
            "underlying_spot_price": 24310.0,
            "strike_price": 24350.0,
            "call_options": {"market_data": {"oi": 800000}, "option_greeks": {"iv": 12.1}},
            "put_options": {"market_data": {"oi": 950000}, "option_greeks": {"iv": 12.8}},
        },
    ]
    chain = UpstoxClient.parse_option_chain_payload("NIFTY 50", sample_chain)
    assert chain.spot_price == 24310.0
    assert chain.atm_strike == 24300.0
    assert chain.total_ce_oi == 1800000
    assert chain.total_pe_oi == 2250000
    assert chain.pcr == 1.25
    assert chain.atm_iv == 12.7
    assert chain.sentiment == "BULLISH"


def test_upstox_historical_candle_warmup_for_paper_engine():
    agg = LiveCandleAggregator()
    candles = [
        {"timestamp": f"2026-12-28T09:{15 + (i % 45):02d}:00+05:30", "open": 24000 + i, "high": 24005 + i, "low": 23995 + i, "close": 24002 + i}
        for i in range(60)
    ]
    seeded = agg.seed_historical_candles("NIFTY 50", 60, candles)
    assert seeded == 60
    ind = agg.get_indicators("NIFTY 50", 60)
    assert ind["close"] == 24061.0
    assert ind["ema_20"] > ind["ema_50"]
    assert ind["rsi_14"] > 70.0


@pytest.mark.anyio
async def test_upstox_oauth_url_token_persistence_feed_switch_and_order_sync():
    upstox_client.disconnect()
    await market_feed.switch_provider("mock")
    risk_engine.reset_state("upx_sync_user")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Login URL requires UPSTOX_API_KEY
        with patch.object(settings, "UPSTOX_API_KEY", None):
            err_res = await ac.get("/api/v1/broker/upstox/login-url")
            assert err_res.status_code == 400

        with patch.object(settings, "UPSTOX_API_KEY", "demo_upstox_key"):
            ok_res = await ac.get("/api/v1/broker/upstox/login-url")
            assert ok_res.status_code == 200
            assert "https://api.upstox.com/v2/login/authorization/dialog" in ok_res.json()["login_url"]
            assert "demo_upstox_key" in ok_res.json()["login_url"]

        # 2. Save manual token -> persists in SQLite and switches feed to upstox
        tok_res = await ac.post(
            "/api/v1/broker/upstox/token",
            json={"access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9_demo_token", "user_name": "Ayush"},
        )
        assert tok_res.status_code == 200
        assert tok_res.json()["active_provider"] == "upstox"
        assert tok_res.json()["upstox"]["is_authenticated"] is True

        # Simulate restart reload of saved Upstox token from SQLite
        upstox_client.clear_cached_state()
        assert upstox_client.is_authenticated is True
        assert upstox_client.get_connection_info()["user_name"] == "Ayush"

        # 3. Read-only real order sync into Risk Guardian (deduplicated)
        mock_orders = [
            TradeOrder(
                order_id="upx_1001",
                symbol="NIFTY26DEC24300CE",
                transaction_type="BUY",
                quantity=75,
                price=145.0,
                pnl=0.0,
                capital_allocated=10875.0,
            )
        ]
        with patch.object(upstox_client, "fetch_completed_orders", new=AsyncMock(return_value=mock_orders)):
            sync_res = await ac.post("/api/v1/broker/upstox/sync-orders?user_id=upx_sync_user")
            assert sync_res.status_code == 200
            assert sync_res.json()["new_orders_imported"] == 1
            assert len(risk_engine.get_trades("upx_sync_user")) == 1

        # 4. Hot-swap back to mock & disconnect cleanly
        sw_res = await ac.post("/api/v1/broker/switch", json={"provider": "mock"})
        assert sw_res.status_code == 200
        assert sw_res.json()["active_provider"] == "mock"

        disc_res = await ac.post("/api/v1/broker/upstox/disconnect")
        assert disc_res.status_code == 200
        assert upstox_client.is_authenticated is False

        # 5. Notification prefs & test ping
        n_res = await ac.post("/api/v1/broker/notifications/test")
        assert n_res.status_code == 200
        assert n_res.json()["status"] == "sent"
