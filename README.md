# TradeSense AI — Personal AI Trading Co-Pilot & Risk-Intelligence Workstation

*Single-user local trading desk for Indian Retail Equities & F&O (NSE / BSE) — ₹0/month personal setup powered by FastAPI, Upstox API v2, TradingView Lightweight Charts, Local SQLite, and Google Gemini.*

---

## ✨ What's Inside (6-Tab Institutional Cockpit)

| Tab | Capabilities |
|---|---|
| **🛡️ Risk Guardian & AI Coach** | Real-time **Emotional Discipline Score (0–100)**, Over-Leveraging (`>10%` capital), Revenge Trading (`>5` orders/30m post-loss), Daily Max Drawdown lockout with bilingual English/Hindi calm nudges, persistent **Local SQLite Trade Journal** (CSV export), **IST Hour-of-Day P&L Analytics**, Emotional Tilt Cost (₹), Backtest-vs-Live Strategy Drift, and **End-of-Day AI Coach Debrief** (EN/HI/GU/MR). |
| **💬 Gemini Flash Copilot** | Streaming Server-Sent Events (`TTFT < 1s`) conversational quant copilot enriched with live index spot, PCR, and ATM IV — protected by strict **SEBI non-advisory guardrails** (zero buy/sell tips). |
| **📈 No-Code Long/Short Backtest Studio** | AI-powered **Long & Short Strategy Compiler** supporting compound `AND` rules across **EMA 9/20/50/200, Session VWAP, SuperTrend (10,3), MACD (12,26,9), Bollinger Bands (20,2), ATR 14, and RSI 14**, session time filters (`after 09:30`), Trailing SL, **Upstox multi-day real NSE history**, custom OHLCV CSV uploads, Trade Audit Log, and a **Saved Personal Strategies Library**. |
| **🧪 Live Paper Trading Desk** | Interactive **TradingView Lightweight Candlestick Chart** (EMA 20/50 + VWAP + live Entry/SL/Target lines), real-time automated Long/Short strategy forward-testing, manual Market/Limit virtual orders with realistic Indian slippage & discount-broker fees (`₹20/leg` + STT + NSE/SEBI + 18% GST), 15:15 IST auto-square-off, and Risk Guardian sync. |
| **⛓️ Option Chain & Payoff Builder** | Live strike-by-strike Option Chain (Upstox live or Black-Scholes volatility smile), proportional CE/PE OI Walls, **Max Pain**, Call Resistance & Put Support strikes, ATM Straddle (±1σ range), and multi-leg F&O **Expiry Payoff & Portfolio Greeks (`Δ`, `Θ`, `Γ`, `ν`)** for Iron Condor, Short Straddle/Strangle, and Vertical Spreads — with **1-click Paper Deployment**. |
| **📑 Vernacular Research Desk** | Drag-and-drop real **NSE/BSE PDF filing extraction (`pypdf`)** and **CEO / YouTube Interview transcript** analysis extracting basis-point (`+/- bps`) EBITDA margin deltas and summaries in **Hindi, Gujarati, Marathi, and English**. |

---

## 🏗️ Architecture

```mermaid
flowchart TD
    Upstox["Upstox API v2 (₹0/mo)\nLive Quotes · Option Chain · Intraday/Multi-Day History · Order Book"] --> Feed["MarketFeedManager\n(Hot-Swap Upstox ↔ 24/7 Simulator)"]
    Feed --> Redis[("Redis / Sub-ms Memory Cache")]
    Feed --> Paper["Live Paper Trading Engine\n(Candles · Indicators · Slippage & ₹20 Brokerage)"]
    Feed --> Options["Option Chain, Max Pain & Payoff Engine"]
    Paper --> Risk["Discipline Risk Engine & AI Coach"]
    Upstox -. "Optional Auto Order Sync (30s)" .-> Risk
    Risk --> SQLite[("Local SQLite: backend/data/tradesense.db\n+ Rolling Daily Hot Backups")]
    Paper --> SQLite
    Gemini["Google Gemini 2.5 Flash / Pro\n(SEBI Guardrailed)"] --> Cockpit["6-Tab Web Cockpit + Lightweight Charts\n(localhost:8000 · Optional PIN-Locked LAN)"]
    Feed --> Cockpit
    Options --> Cockpit
    SQLite --> Cockpit
```

---

## ⚡ Quickstart (macOS / Linux)

### 1. Install Dependencies
```bash
git clone https://github.com/Aayush540-tech/TradeSense-AI.git
cd TradeSense-AI

python3 -m venv .venv
./.venv/bin/pip install -r backend/requirements.txt
```

### 2. Configure `backend/.env`
```bash
cp backend/.env.example backend/.env
```
Add your personal keys in `backend/.env` *(all optional — offline simulation works out of the box)*:
* **`GEMINI_API_KEY`**: Free key from [Google AI Studio](https://aistudio.google.com/apikey) (`GEMINI_CHAT_MODEL=gemini-2.5-flash`, `GEMINI_RESEARCH_MODEL=gemini-2.5-pro`).
* **`UPSTOX_API_KEY` & `UPSTOX_API_SECRET`**: Free developer app from [Upstox Developer Portal](https://account.upstox.com/developer/apps) with Redirect URI `http://localhost:8000/api/v1/auth/upstox/callback` *(₹0/month live NSE quotes, option chain, and historical candles)*.
* **`ENABLE_MACOS_NOTIFICATIONS=True`** *(optional)* and/or **`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`** for personal tilt & paper-fill alerts.
* **`WORKSTATION_PIN`** *(optional)*: Set a 4–8 digit PIN if accessing from your phone over LAN / Tailscale.

### 3. Launch Your Personal Workstation
```bash
# Local Mac only (binds 127.0.0.1:8000 and opens browser)
./start.sh

# Private Phone / Tablet access over home Wi-Fi or Tailscale VPN
./start.sh --lan

# Full Docker Compose stack (FastAPI + Redis)
./start.sh --docker
```

### 4. Connect Upstox, Watchlist & Backups
Click the **`🔌 MOCK / UPSTOX`** pill in the top ticker bar to:
* Sign in with **1-click Upstox OAuth** (or paste a daily token) and hot-swap between **Upstox Live NSE** and **24/7 Mock Simulator**.
* Add liquid NSE equities (`RELIANCE`, `HDFCBANK`, `TATAMOTORS`, `INFY`, `ICICIBANK`, `TCS`, `SBIN`, etc.) to your **Custom Watchlist**.
* Enable **Hands-Free Real Order Auto-Sync (30s)** during `09:15–15:30 IST`.
* Download/Restore **JSON Backups** or **WAL-safe `.db` Snapshots** *(automated daily rolling backups are also stored in gitignored `backend/data/backups/` for 14 days)*.

---

## 🧪 Automated Test Suite (50+ Tests)

All tests run against an isolated temporary SQLite database ([conftest.py](backend/tests/conftest.py)) so your personal `backend/data/tradesense.db` is never touched:

```bash
PYTHONPATH=backend ./.venv/bin/pytest backend/tests/ -v
```

---

## 🛡️ SEBI Compliance Notice
TradeSense AI is strictly an educational, analytical, and risk-management workstation. It does **not** provide buy/sell recommendations, stock tips, or directional price targets. Trading in equities, futures, and options involves substantial risk of loss.
