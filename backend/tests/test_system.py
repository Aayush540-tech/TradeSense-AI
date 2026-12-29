import json
from unittest.mock import patch
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import settings
from app.main import app
from app.services.risk_engine import risk_engine
from app.services.upstox_service import upstox_client


@pytest.mark.anyio
async def test_json_backup_excludes_secrets_and_restores_transactionally():
    uid = "backup_roundtrip_user"
    risk_engine.reset_state(uid)
    upstox_client.set_access_token("secret_upstox_token_must_not_export", "SecretUser")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Seed saved strategy, watchlist stock, and journal trade
        await ac.post(
            f"/api/v1/backtest/strategies/saved?user_id={uid}",
            json={"title": "Backup Test Strat", "prompt": "Buy Nifty when close crosses above 200 EMA"},
        )
        await ac.post("/api/v1/broker/watchlist", json={"symbol": "TCS"})
        await ac.post(
            f"/api/v1/risk/orders/record?user_id={uid}",
            json={
                "order_id": "ord_bak_1",
                "symbol": "TCS",
                "transaction_type": "BUY",
                "quantity": 10,
                "price": 4180.0,
                "capital_allocated": 41800.0,
                "pnl": 1200.0,
            },
        )

        # Download JSON archive
        bak_res = await ac.get("/api/v1/system/backup")
        assert bak_res.status_code == 200
        archive = bak_res.json()
        assert archive["archive_version"] == 1
        # Broker OAuth secrets must never be leaked into portable JSON backup
        assert "broker_tokens" not in archive["tables"]
        assert "secret_upstox_token_must_not_export" not in bak_res.text

        # Wipe user data & watchlist, then restore from JSON archive
        risk_engine.reset_state(uid)
        await ac.delete("/api/v1/broker/watchlist/TCS")
        assert len(risk_engine.get_trades(uid)) == 0

        restore_res = await ac.post(
            "/api/v1/system/restore",
            files={"file": ("backup.json", json.dumps(archive).encode("utf-8"), "application/json")},
        )
        assert restore_res.status_code == 200
        assert restore_res.json()["status"] == "restored"

        # Verify data reloaded cleanly
        trades_after = risk_engine.get_trades(uid)
        assert any(t.order_id == "ord_bak_1" for t in trades_after)
        wl_after = await ac.get("/api/v1/broker/watchlist")
        assert any(i["symbol"] == "TCS" for i in wl_after.json()["items"])

        # Clean up
        await ac.delete("/api/v1/broker/watchlist/TCS")
        upstox_client.disconnect()


@pytest.mark.anyio
async def test_sqlite_hot_snapshot_and_rolling_backup():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Raw SQLite snapshot download begins with SQLite magic header
        db_res = await ac.get("/api/v1/system/backup/sqlite")
        assert db_res.status_code == 200
        assert db_res.content.startswith(b"SQLite format 3\x00")

        # Trigger rolling backup and inspect /system/status
        roll_res = await ac.post("/api/v1/system/backup/rolling")
        assert roll_res.status_code == 200
        assert roll_res.json()["status"] == "created"
        assert len(roll_res.json()["rolling_backups"]) >= 1

        st_res = await ac.get("/api/v1/system/status")
        assert st_res.status_code == 200
        st = st_res.json()
        assert st["db_size_kb"] > 0
        assert "table_counts" in st
        assert len(st["rolling_backups"]) >= 1


@pytest.mark.anyio
async def test_optional_workstation_pin_guard_and_cookie_unlock():
    transport = ASGITransport(app=app)
    with patch.object(settings, "WORKSTATION_PIN", "4829"):
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # 1. Protected API returns 401 when locked
            locked_res = await ac.get("/api/v1/risk/scorecard")
            assert locked_res.status_code == 401
            assert locked_res.json()["pin_required"] is True

            # 2. /health and /pin/status remain accessible
            health_res = await ac.get("/health")
            assert health_res.status_code == 200
            pin_st = await ac.get("/api/v1/system/pin/status")
            assert pin_st.status_code == 200
            assert pin_st.json() == {"pin_enabled": True, "unlocked": False}

            # 3. Wrong PIN rejected
            bad_pin = await ac.post("/api/v1/system/pin/verify", json={"pin": "0000"})
            assert bad_pin.status_code == 401

            # 4. Header-based PIN unlocks API cleanly
            hdr_ok = await ac.get("/api/v1/risk/scorecard", headers={"X-Workstation-Pin": "4829"})
            assert hdr_ok.status_code == 200

            # 5. Cookie-based PIN verify unlocks subsequent requests
            ok_pin = await ac.post("/api/v1/system/pin/verify", json={"pin": "4829"})
            assert ok_pin.status_code == 200
            unlocked_res = await ac.get("/api/v1/risk/scorecard")
            assert unlocked_res.status_code == 200

            # 6. Logout re-locks session
            await ac.post("/api/v1/system/pin/logout")
            relocked_res = await ac.get("/api/v1/risk/scorecard")
            assert relocked_res.status_code == 401
