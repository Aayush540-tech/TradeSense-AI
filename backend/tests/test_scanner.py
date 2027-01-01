import pytest
from httpx import AsyncClient, ASGITransport

from app.core.database import local_db
from app.main import app
from app.services.scanner_service import calculate_cpr_and_pivots


def test_cpr_and_floor_pivot_math_narrow_vs_wide():
    # Narrow CPR case: close very near midpoint (24150) -> tight TC/BC
    narrow = calculate_cpr_and_pivots(
        symbol="NIFTY 50",
        pdh=24200.0,
        pdl=24100.0,
        pdc=24155.0,
        spot_price=24230.0,
        today_open=24225.0,
    )
    assert narrow.cpr_type == "NARROW"
    assert narrow.cpr_bottom <= narrow.pivot <= narrow.cpr_top
    assert narrow.s3 < narrow.s2 < narrow.s1 < narrow.pivot < narrow.r1 < narrow.r2 < narrow.r3
    assert narrow.gap_type == "GAP_UP"
    assert narrow.gap_pct > 0.25

    # Wide CPR case: close near high of a wide range -> large TC-BC spread
    wide = calculate_cpr_and_pivots(
        symbol="NIFTY 50",
        pdh=24500.0,
        pdl=23700.0,
        pdc=24480.0,
        spot_price=24380.0,
        today_open=24390.0,
    )
    assert wide.cpr_type == "WIDE"
    assert wide.cpr_width_pct > 0.55
    assert wide.gap_type == "GAP_DOWN"


@pytest.mark.anyio
async def test_pivots_endpoint_and_morning_brief_caching():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Pivots endpoint for chart CPR / PDH / PDL overlay
        piv_res = await ac.get("/api/v1/scanner/pivots?symbol=NIFTY%2050")
        assert piv_res.status_code == 200
        piv = piv_res.json()
        assert piv["symbol"] == "NIFTY 50"
        assert piv["cpr_bottom"] <= piv["pivot"] <= piv["cpr_top"]
        assert piv["s1"] < piv["pivot"] < piv["r1"]

        # 2. Generate Morning Brief (fresh)
        b1 = await ac.post(
            "/api/v1/scanner/morning-brief",
            json={"symbol": "NIFTY 50", "language": "en", "force_refresh": True},
        )
        assert b1.status_code == 200
        data1 = b1.json()
        assert data1["cached"] is False
        assert data1["call_resistance_strike"] is not None
        assert data1["put_support_strike"] is not None
        assert data1["max_pain_strike"] is not None
        assert len(data1["gameplan_bullets"]) >= 2

        # 3. Second call loads cached SQLite brief
        b2 = await ac.post(
            "/api/v1/scanner/morning-brief",
            json={"symbol": "NIFTY 50", "language": "en", "force_refresh": False},
        )
        assert b2.status_code == 200
        assert b2.json()["cached"] is True

        # 4. Hindi vernacular brief + backup verification
        b_hi = await ac.post(
            "/api/v1/scanner/morning-brief",
            json={"symbol": "BANKNIFTY", "language": "hi", "force_refresh": True},
        )
        assert b_hi.status_code == 200
        assert b_hi.json()["language"] == "hi"

        archive = local_db.export_json_archive()
        assert "morning_briefs" in archive["tables"]
        assert len(archive["tables"]["morning_briefs"]) >= 2


@pytest.mark.anyio
async def test_live_multi_symbol_scanner_and_watchlist_filter():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Ensure a custom NSE stock is in the watchlist
        await ac.post("/api/v1/broker/watchlist", json={"symbol": "RELIANCE"})

        res = await ac.get("/api/v1/scanner/signals?timeframe_seconds=60&bias=ALL")
        assert res.status_code == 200
        data = res.json()
        assert data["total_scanned"] >= 5
        symbols = [r["symbol"] for r in data["rows"]]
        assert "NIFTY 50" in symbols
        assert "RELIANCE" in symbols

        # Verify sorting by conviction_score descending & valid fields
        scores = [r["conviction_score"] for r in data["rows"]]
        assert scores == sorted(scores, reverse=True)
        for r in data["rows"]:
            assert r["orb_high"] >= r["orb_low"]
            assert len(r["setups"]) >= 1

        # Watchlist filter returns only custom equity stocks
        wl_res = await ac.get("/api/v1/scanner/signals?timeframe_seconds=300&bias=WATCHLIST")
        assert wl_res.status_code == 200
        wl_rows = wl_res.json()["rows"]
        assert len(wl_rows) >= 1
        assert all(r["is_watchlist"] for r in wl_rows)
