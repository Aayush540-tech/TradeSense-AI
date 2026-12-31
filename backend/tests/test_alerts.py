import asyncio
from datetime import datetime, timezone
import json
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.database import local_db
from app.main import app
from app.schemas.market import OptionChainSummary, TickData
from app.services.alerts_service import alert_engine
from app.services.market_feed import market_feed
from app.services.upstox_service import upstox_client


def test_upstox_ws_v3_subscribe_frame_and_feed_parser():
    raw_bytes = upstox_client.build_ws_subscribe_payload(
        ["NSE_INDEX|Nifty 50", "NSE_EQ|INE002A01018"],
        mode="ltpc",
    )
    frame = json.loads(raw_bytes.decode("utf-8"))
    assert frame["method"] == "sub"
    assert frame["data"]["mode"] == "ltpc"
    assert "NSE_INDEX|Nifty 50" in frame["data"]["instrumentKeys"]

    ws_payload = {
        "type": "live_feed",
        "feeds": {
            "NSE_INDEX|Nifty 50": {
                "ltpc": {"ltp": 24310.5, "cp": 24150.0},
            },
            "NSE_EQ|INE002A01018": {
                "fullFeed": {
                    "marketFF": {
                        "ltpc": {"ltp": 1305.25, "cp": 1285.0},
                        "marketOHLC": {
                            "ohlc": [
                                {"interval": "1d", "open": 1290.0, "high": 1312.0, "low": 1286.0, "vol": 420000}
                            ]
                        },
                    }
                }
            },
        },
    }
    ticks = upstox_client.parse_ws_feed_json(
        ws_payload,
        instrument_map={
            "NIFTY 50": "NSE_INDEX|Nifty 50",
            "RELIANCE": "NSE_EQ|INE002A01018",
        },
    )
    by_sym = {t.symbol: t for t in ticks}
    assert "NIFTY 50" in by_sym
    assert by_sym["NIFTY 50"].ltp == 24310.5
    assert by_sym["NIFTY 50"].change == 160.5
    assert "RELIANCE" in by_sym
    assert by_sym["RELIANCE"].ltp == 1305.25
    assert by_sym["RELIANCE"].volume == 420000


@pytest.mark.anyio
async def test_personal_alerts_crud_persistence_triggers_and_ws_broadcast():
    alert_engine.clear_memory_cache()
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Create a CROSS_ABOVE price alert, RSI indicator alert, and PCR option alert
        r1 = await ac.post(
            "/api/v1/alerts",
            json={
                "symbol": "NIFTY 50",
                "alert_kind": "PRICE",
                "metric": "LTP",
                "operator": "CROSS_ABOVE",
                "threshold": 24300.0,
                "note": "Breakout above PDH",
                "repeating": False,
            },
        )
        assert r1.status_code == 200
        price_alert_id = r1.json()["alert_id"]

        r2 = await ac.post(
            "/api/v1/alerts",
            json={
                "symbol": "NIFTY 50",
                "alert_kind": "INDICATOR",
                "metric": "RSI_14",
                "operator": "LTE",
                "threshold": 30.0,
                "repeating": True,
                "cooldown_seconds": 120,
            },
        )
        assert r2.status_code == 200
        rsi_alert_id = r2.json()["alert_id"]

        r3 = await ac.post(
            "/api/v1/alerts",
            json={
                "symbol": "NIFTY 50",
                "alert_kind": "OPTIONS",
                "metric": "PCR",
                "operator": "LTE",
                "threshold": 0.80,
                "note": "Bearish PCR shift",
            },
        )
        assert r3.status_code == 200
        pcr_alert_id = r3.json()["alert_id"]

        # 2. Simulate server restart (clear memory cache) and verify SQLite persistence
        alert_engine.clear_memory_cache()
        list_res = await ac.get("/api/v1/alerts")
        assert list_res.status_code == 200
        assert list_res.json()["active_count"] == 3

        # 3. Subscribe to MarketFeed WS queue to confirm PRICE_ALERT broadcast
        ws_q = await market_feed.subscribe()
        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            # First tick below threshold (24280) should NOT trigger CROSS_ABOVE
            t1 = TickData(
                symbol="NIFTY 50",
                ltp=24280.0,
                change=100.0,
                change_percent=0.41,
                high=24290.0,
                low=24120.0,
                open=24180.0,
                close=24180.0,
                volume=100000,
                timestamp=now_iso,
            )
            ev1 = await alert_engine.evaluate_tick(t1, indicators={"rsi_14": 55.0, "vwap": 24250.0, "supertrend_dir": 1.0})
            assert ev1 == []

            # Second tick crosses above 24300 AND RSI drops to 28.5 -> both alerts fire!
            t2 = TickData(
                symbol="NIFTY 50",
                ltp=24312.0,
                change=132.0,
                change_percent=0.55,
                high=24315.0,
                low=24120.0,
                open=24180.0,
                close=24180.0,
                volume=120000,
                timestamp=now_iso,
            )
            ev2 = await alert_engine.evaluate_tick(t2, indicators={"rsi_14": 28.5, "vwap": 24260.0, "supertrend_dir": 1.0})
            fired_ids = {e.alert_id for e in ev2}
            assert price_alert_id in fired_ids
            assert rsi_alert_id in fired_ids

            # Repeating RSI alert should NOT re-fire immediately due to cooldown
            ev3 = await alert_engine.evaluate_tick(t2, indicators={"rsi_14": 27.0, "vwap": 24260.0, "supertrend_dir": 1.0})
            assert ev3 == []

            # Option Chain PCR <= 0.80 fires PCR alert
            chain = OptionChainSummary(
                underlying="NIFTY 50",
                spot_price=24312.0,
                pcr=0.76,
                atm_strike=24300.0,
                atm_iv=14.2,
                total_ce_oi=18000000,
                total_pe_oi=13680000,
                sentiment="BEARISH",
                timestamp=now_iso,
            )
            ev_opt = await alert_engine.evaluate_option_chain(chain)
            assert len(ev_opt) == 1
            assert ev_opt[0].alert_id == pcr_alert_id

            # Verify WS broadcast received PRICE_ALERT frame
            raw_ws_msg = await asyncio.wait_for(ws_q.get(), timeout=1.0)
            ws_msg = json.loads(raw_ws_msg)
            assert ws_msg["type"] == "PRICE_ALERT"
        finally:
            market_feed.unsubscribe(ws_q)

        # 4. Verify one-shot price alert is TRIGGERED while repeating RSI alert stays ACTIVE
        after_list = (await ac.get("/api/v1/alerts")).json()
        by_id = {a["alert_id"]: a for a in after_list["alerts"]}
        assert by_id[price_alert_id]["status"] == "TRIGGERED"
        assert by_id[price_alert_id]["trigger_count"] == 1
        assert by_id[rsi_alert_id]["status"] == "ACTIVE"
        assert by_id[rsi_alert_id]["trigger_count"] == 1
        assert by_id[pcr_alert_id]["status"] == "TRIGGERED"

        # 5. Re-arm triggered alert via PATCH and verify backup includes price_alerts
        rearm = await ac.patch(f"/api/v1/alerts/{price_alert_id}", json={"status": "ACTIVE"})
        assert rearm.status_code == 200
        assert rearm.json()["status"] == "ACTIVE"

        archive = local_db.export_json_archive()
        assert "price_alerts" in archive["tables"]
        assert len(archive["tables"]["price_alerts"]) >= 3

        # 6. Delete alerts cleanly
        for aid in (price_alert_id, rsi_alert_id, pcr_alert_id):
            del_res = await ac.delete(f"/api/v1/alerts/{aid}")
            assert del_res.status_code == 200


@pytest.mark.anyio
async def test_market_volatility_regime_and_stream_transport():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/api/v1/stream/regime?symbol=NIFTY%2050")
        assert res.status_code == 200
        data = res.json()
        assert data["symbol"] == "NIFTY 50"
        assert data["regime"] in ("TRENDING_BULL", "TRENDING_BEAR", "RANGEBOUND_LOW_IV", "HIGH_VOL_CHOP")
        assert 0 <= data["confidence_pct"] <= 100
        assert data["atr_14"] > 0
        assert data["supertrend_bias"] in ("BULLISH", "BEARISH")
        assert data["vwap_position"] in ("ABOVE", "BELOW")
        assert 0.0 <= data["iv_rank_pct"] <= 100.0
        assert len(data["recommended_playbook"]) > 15

        status_res = await ac.get("/api/v1/stream/status")
        assert status_res.status_code == 200
        assert "feed_transport" in status_res.json()
