import re
from collections import Counter
from pathlib import Path
import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app


STATIC_DIR = Path(__file__).resolve().parents[1] / "app" / "static"
JS_MODULES = [
    "core.js",
    "paper.js",
    "options.js",
    "backtest.js",
    "risk.js",
    "copilot_research.js",
    "broker.js",
    "alerts.js",
    "scanner.js",
]


@pytest.mark.anyio
async def test_root_serves_html_dashboard():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get("/")
        assert res.status_code == 200
        content = res.text

        # Core Workstation & Compliance checks
        assert "TradeSense AI" in content
        assert "Emotional Discipline Score" in content
        assert "Gemini Flash Copilot" in content
        assert "Conversational Strategy Backtesting" in content
        assert "SEBI" in content
        assert "Capital &amp; Drawdown Shield" in content or "Capital & Drawdown Shield" in content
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

        # Phases U1–U5 Obsidian Terminal Shell + Trendy Hero Login Gate checks
        assert "/static/css/terminal.css" in content
        assert "landing-hero-gate" in content
        assert "hero-login-form" in content
        assert "hero-trader-input" in content
        assert "hero-pin-input" in content
        assert "btn-hero-login" in content
        assert "app-shell" in content
        assert "btn-sign-out" in content
        assert "topbar-trader-name" in content
        assert "toast-container" in content
        assert "cmd-palette-modal" in content
        assert "ts-dialog-modal" in content
        assert "log-trade-drawer" in content
        assert "mobile-bottom-nav" in content
        assert "chart-ohlc-readout" in content

        # Phase P9 Alerts Drawer & Volatility Regime UI checks
        assert "btn-open-alerts-drawer" in content
        assert "alerts-drawer" in content
        assert "price-alert-form" in content
        assert "regime-strip-paper" in content
        assert "regime-pill-paper" in content
        assert "regime-pill-options" in content

        # Phase P10 Pre-Market Morning Brief, Live NSE Scanner & Chart CPR Overlay checks
        assert "tab-scanner" in content
        assert "tab-btn-scanner" in content
        assert "morning-brief-section" in content
        assert "live-scanner-section" in content
        assert "btn-generate-brief" in content
        assert "scanner-table-body" in content
        assert "btn-ov-cpr" in content
        assert "btn-ov-pivots" in content

        # Phase P11 Dynamic T+N / What-If Options Simulator & Intraday OI Trend UI checks
        assert "payoff-whatif-bar" in content
        assert "opt-slider-days" in content
        assert "opt-slider-iv" in content
        assert "opt-slider-spot" in content
        assert "payoff-sim-mtm" in content
        assert "opt-subtab-oitrend" in content
        assert "oiTrendChart" in content
        assert "oi-buildup-body" in content

        # Phase P12 Quant Validation Lab (Heatmap, Walk-Forward, Monte Carlo, Portfolio Combiner) UI checks
        assert "bt-subtab-heatmap" in content
        assert "bt-subtab-validate" in content
        assert "bt-subtab-portfolio" in content
        assert "heatmap-grid-body" in content
        assert "mcFanChart" in content
        assert "portfolioCombineChart" in content
        assert "port-corr-table" in content

        # Verify all HTML element IDs are unique
        ids = re.findall(r'\bid="([^"]+)"', content)
        dups = [k for k, v in Counter(ids).items() if v > 1]
        assert dups == [], f"Duplicate HTML IDs found: {dups}"

        # Verify every literal document.getElementById('...') in modular JS exists in index.html
        html_id_set = set(ids)
        missing_dom_ids = []
        for js_name in JS_MODULES:
            js_src = (STATIC_DIR / "js" / js_name).read_text(encoding="utf-8")
            for target_id in re.findall(r"document\.getElementById\(['\"]([a-zA-Z0-9_-]+)['\"]\)", js_src):
                if target_id not in html_id_set:
                    missing_dom_ids.append(f"{js_name}:{target_id}")
        assert missing_dom_ids == [], f"JS references missing HTML IDs: {missing_dom_ids}"


@pytest.mark.anyio
async def test_modular_static_assets_served_and_popup_free():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        css_res = await ac.get("/static/css/terminal.css")
        assert css_res.status_code == 200
        assert "--bg-canvas" in css_res.text

        native_popup_re = re.compile(r"(?<![.\w])(alert|confirm|prompt)\s*\(")
        for js_name in JS_MODULES:
            res = await ac.get(f"/static/js/{js_name}")
            assert res.status_code == 200, f"Missing static JS module: {js_name}"
            assert len(res.text) > 200
            code_only = re.sub(r"/\*.*?\*/", "", res.text, flags=re.S)
            code_only = re.sub(r"//.*", "", code_only)
            assert not native_popup_re.search(code_only), f"Native browser popup found in {js_name}"
