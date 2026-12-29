import re
from collections import Counter
import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app


@pytest.mark.anyio
async def test_root_serves_html_dashboard():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/")
        assert res.status_code == 200
        content = res.text
        assert "TradeSense AI" in content
        assert "Emotional Discipline Score" in content
        assert "Gemini Flash Copilot" in content
        assert "Conversational Strategy Backtesting" in content
        assert "SEBI" in content
        assert "Retail F&O Reality" in content
        assert "93%" in content
        assert "Four Intelligent Pillars" in content
        assert "Autonomous Risk & Tilt Guardian" in content
        assert "Conversational Backtester" in content
        assert "Vernacular Filing Desk" in content
        assert "Sub-50ms Cloud Run Telemetry" in content
        assert "Capital & Drawdown Shield" in content
        assert "Theta vs Delta Greeks" in content
        assert "Vernacular Multimodal Filing Analyzer" in content
        assert "Statutory Regulatory Notice" in content
        assert "tab-btn-active" in content
        # Phase P2 UI wiring checks
        assert "manual-trade-form" in content
        assert "trade-journal-body" in content
        assert "backtest-csv-input" in content
        assert "backtest-trades-body" in content
        assert "filing-dropzone" in content
        assert "research-panel-interview" in content
        assert "stream-broker-badge" in content
        # Phase P3 Paper Trading UI checks
        assert "tab-paper" in content
        assert "tab-btn-paper" in content
        assert "btn-deploy-paper" in content
        assert "paper-strategy-form" in content
        assert "paper-order-form" in content
        assert "paper-positions-body" in content
        assert "paper-trades-body" in content
        # Phase P4 Upstox Broker & Notifications UI checks
        assert "btn-open-broker-modal" in content
        assert "broker-modal" in content
        assert "btn-upstox-oauth" in content
        assert "btn-feed-upstox" in content
        assert "chk-macos-notify" in content
        # Phase P5 AI Strategy Compiler & Saved Library UI checks
        assert "backtest-source" in content
        assert "compiled-rule-card" in content
        assert "btn-save-strategy" in content
        assert "saved-strategies-list" in content
        # Phase P6 Live Candlestick Chart & Option Chain / Payoff UI checks
        assert "liveCandleChart" in content
        assert "tab-options" in content
        assert "tab-btn-options" in content
        assert "payoffChart" in content
        assert "option-chain-body" in content
        assert "btn-deploy-options-paper" in content
        # Phase P7 AI Trading Coach, Analytics & NSE Watchlist UI checks
        assert "coach-analytics-section" in content
        assert "hourlyPnlChart" in content
        assert "btn-generate-debrief" in content
        assert "watchlist-manager-section" in content
        assert "chk-auto-sync-orders" in content
        # Phase P8 Backup/Restore & PIN Lock UI checks
        assert "system-backup-section" in content
        assert "restore-backup-input" in content
        assert "pin-lock-overlay" in content
        assert "pin-unlock-form" in content

        # Verify all HTML element IDs are unique
        ids = re.findall(r'\bid="([^"]+)"', content)
        dups = [k for k, v in Counter(ids).items() if v > 1]
        assert dups == [], f"Duplicate HTML IDs found: {dups}"

