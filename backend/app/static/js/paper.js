/* TradeSense AI — Paper Trading Desk, Lightweight Candlestick Chart & Docked Blotter (Phase U2) */

let lwChart = null;
let lwCandleSeries = null;
let lwEma20Series = null;
let lwEma50Series = null;
let lwVwapSeries = null;
let lwPriceLines = [];
let lwPivotLines = [];
let lwLastCandle = null;
const lwOverlayVisible = { ema20: true, ema50: true, vwap: true };
const lwPivotVisible = { cpr: false, pivots: false };

/* ==================== LIGHTWEIGHT CANDLESTICK CHART ==================== */
function ensureLightweightChart() {
  const container = document.getElementById('liveCandleChart');
  if (!container || typeof window.LightweightCharts === 'undefined') return false;
  if (!lwChart) {
    lwChart = window.LightweightCharts.createChart(container, {
      layout: {
        background: { color: '#0b0e14' },
        textColor: '#94a3b8',
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(255,255,255,0.035)' },
        horzLines: { color: 'rgba(255,255,255,0.045)' },
      },
      rightPriceScale: { borderColor: 'rgba(255,255,255,0.08)' },
      timeScale: { borderColor: 'rgba(255,255,255,0.08)', timeVisible: true, secondsVisible: false },
      crosshair: { mode: 1 },
      width: container.clientWidth || 720,
      height: 340,
    });

    lwCandleSeries = lwChart.addCandlestickSeries({
      upColor: '#22c55e',
      downColor: '#ef4444',
      borderUpColor: '#22c55e',
      borderDownColor: '#ef4444',
      wickUpColor: '#22c55e',
      wickDownColor: '#ef4444',
    });
    lwEma20Series = lwChart.addLineSeries({ color: '#3b82f6', lineWidth: 1.5, priceLineVisible: false });
    lwEma50Series = lwChart.addLineSeries({ color: '#f59e0b', lineWidth: 1.5, priceLineVisible: false });
    lwVwapSeries = lwChart.addLineSeries({ color: '#06b6d4', lineWidth: 1.5, lineStyle: 2, priceLineVisible: false });

    lwChart.subscribeCrosshairMove((param) => {
      const readout = document.getElementById('chart-ohlc-readout');
      if (!readout) return;
      if (!param || !param.time || !param.seriesData) {
        if (lwLastCandle) updateOhlcReadout(lwLastCandle);
        return;
      }
      const bar = param.seriesData.get(lwCandleSeries);
      if (bar) updateOhlcReadout(bar);
    });

    window.addEventListener('resize', () => {
      if (lwChart && container.clientWidth > 0) {
        lwChart.applyOptions({ width: container.clientWidth });
      }
    });
  } else if (container.clientWidth > 0) {
    lwChart.applyOptions({ width: container.clientWidth });
  }
  return true;
}

function updateOhlcReadout(bar) {
  const el = document.getElementById('chart-ohlc-readout');
  if (!el || !bar) return;
  const up = Number(bar.close) >= Number(bar.open);
  el.className = `text-[11px] font-mono ${up ? 'text-emerald-400' : 'text-rose-400'}`;
  el.textContent = `O ${Number(bar.open).toFixed(2)}  H ${Number(bar.high).toFixed(2)}  L ${Number(bar.low).toFixed(2)}  C ${Number(bar.close).toFixed(2)}`;
}

function toggleChartOverlay(name) {
  lwOverlayVisible[name] = !lwOverlayVisible[name];
  const map = { ema20: lwEma20Series, ema50: lwEma50Series, vwap: lwVwapSeries };
  const btn = document.getElementById(`btn-ov-${name}`);
  if (map[name]) map[name].applyOptions({ visible: lwOverlayVisible[name] });
  if (btn) {
    btn.classList.toggle('opacity-40', !lwOverlayVisible[name]);
  }
}

async function togglePivotOverlay(kind) {
  lwPivotVisible[kind] = !lwPivotVisible[kind];
  const btn = document.getElementById(`btn-ov-${kind}`);
  if (btn) btn.classList.toggle('opacity-40', !lwPivotVisible[kind]);
  const sym = (document.getElementById('chart-symbol-select') && document.getElementById('chart-symbol-select').value) || 'NIFTY 50';
  await renderChartPivotLines(sym);
}

async function renderChartPivotLines(sym) {
  if (!lwCandleSeries) return;
  lwPivotLines.forEach((pl) => { try { lwCandleSeries.removePriceLine(pl); } catch (e) {} });
  lwPivotLines = [];
  if (!lwPivotVisible.cpr && !lwPivotVisible.pivots) return;

  try {
    const res = await fetch(`/api/v1/scanner/pivots?symbol=${encodeURIComponent(sym)}`);
    if (!res.ok) return;
    const p = await res.json();

    if (lwPivotVisible.cpr) {
      [
        { price: p.cpr_top, title: 'TC', color: '#818cf8' },
        { price: p.pivot, title: 'PIVOT', color: '#a5b4fc' },
        { price: p.cpr_bottom, title: 'BC', color: '#818cf8' },
      ].forEach((lvl) => {
        lwPivotLines.push(lwCandleSeries.createPriceLine({
          price: lvl.price,
          color: lvl.color,
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: lvl.title,
        }));
      });
    }

    if (lwPivotVisible.pivots) {
      [
        { price: p.pdh, title: 'PDH', color: '#34d399' },
        { price: p.pdl, title: 'PDL', color: '#fb7185' },
      ].forEach((lvl) => {
        lwPivotLines.push(lwCandleSeries.createPriceLine({
          price: lvl.price,
          color: lvl.color,
          lineWidth: 1,
          lineStyle: 3,
          axisLabelVisible: true,
          title: lvl.title,
        }));
      });
    }
  } catch (e) {}
}

async function loadLiveCandleChart() {
  const sym = (document.getElementById('chart-symbol-select') && document.getElementById('chart-symbol-select').value) || 'NIFTY 50';
  const tf = parseInt((document.getElementById('chart-tf-select') && document.getElementById('chart-tf-select').value) || '60', 10);
  if (typeof refreshMarketRegime === 'function') refreshMarketRegime(sym);
  try {
    const res = await fetch(`/api/v1/stream/candles?symbol=${encodeURIComponent(sym)}&timeframe_seconds=${tf}&limit=120`);
    if (!res.ok) return;
    const data = await res.json();
    if (!ensureLightweightChart()) return;

    const candles = data.candles || [];
    lwCandleSeries.setData(candles.map((c) => ({ time: c.time, open: c.open, high: c.high, low: c.low, close: c.close })));
    lwEma20Series.setData(candles.map((c) => ({ time: c.time, value: c.ema_20 })));
    lwEma50Series.setData(candles.map((c) => ({ time: c.time, value: c.ema_50 })));
    lwVwapSeries.setData(candles.map((c) => ({ time: c.time, value: c.vwap })));
    lwLastCandle = candles.length ? Object.assign({}, candles[candles.length - 1]) : null;
    if (lwLastCandle) updateOhlcReadout(lwLastCandle);

    lwPriceLines.forEach((pl) => { try { lwCandleSeries.removePriceLine(pl); } catch (e) {} });
    lwPriceLines = [];
    (data.open_positions || []).forEach((pos) => {
      lwPriceLines.push(lwCandleSeries.createPriceLine({
        price: pos.entry_price,
        color: '#3b82f6',
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `${pos.side} ${pos.quantity}`,
      }));
      if (pos.stop_loss_price) {
        lwPriceLines.push(lwCandleSeries.createPriceLine({
          price: pos.stop_loss_price,
          color: '#ef4444',
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: 'SL',
        }));
      }
      if (pos.target_price) {
        lwPriceLines.push(lwCandleSeries.createPriceLine({
          price: pos.target_price,
          color: '#22c55e',
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: 'TGT',
        }));
      }
    });
    await renderChartPivotLines(sym);
    lwChart.timeScale().fitContent();
  } catch (e) {}
}

function updateLiveCandleFromTick(tick) {
  if (!lwCandleSeries || !lwLastCandle) return;
  const symSel = document.getElementById('chart-symbol-select');
  if (!symSel || symSel.value !== tick.symbol) return;
  const tf = parseInt((document.getElementById('chart-tf-select') && document.getElementById('chart-tf-select').value) || '60', 10);
  const bucketTime = Math.floor(Date.now() / 1000 / tf) * tf;
  if (bucketTime > lwLastCandle.time) {
    lwLastCandle = { time: bucketTime, open: tick.ltp, high: tick.ltp, low: tick.ltp, close: tick.ltp };
  } else {
    lwLastCandle.high = Math.max(lwLastCandle.high, tick.ltp);
    lwLastCandle.low = Math.min(lwLastCandle.low, tick.ltp);
    lwLastCandle.close = tick.ltp;
  }
  try {
    lwCandleSeries.update(lwLastCandle);
    updateOhlcReadout(lwLastCandle);
  } catch (e) {}
}

/* ==================== SEGMENTED TICKET & DOCKED BLOTTER CONTROLS ==================== */
function switchTicketMode(mode) {
  const manualForm = document.getElementById('paper-order-form');
  const botForm = document.getElementById('paper-strategy-form');
  const btnM = document.getElementById('btn-ticket-manual');
  const btnB = document.getElementById('btn-ticket-bot');
  if (mode === 'bot') {
    manualForm.classList.add('hidden');
    botForm.classList.remove('hidden');
    btnM.className = 'flex-1 py-1.5 text-xs font-medium rounded-md text-slate-400 hover:text-slate-200 transition';
    btnB.className = 'flex-1 py-1.5 text-xs font-semibold rounded-md bg-white/[0.08] text-white transition';
  } else {
    botForm.classList.add('hidden');
    manualForm.classList.remove('hidden');
    btnB.className = 'flex-1 py-1.5 text-xs font-medium rounded-md text-slate-400 hover:text-slate-200 transition';
    btnM.className = 'flex-1 py-1.5 text-xs font-semibold rounded-md bg-white/[0.08] text-white transition';
  }
}

function setPaperOrderSide(side) {
  const sel = document.getElementById('paper-order-side');
  if (sel) sel.value = side;
  const buyBtn = document.getElementById('btn-side-buy');
  const sellBtn = document.getElementById('btn-side-sell');
  const submitBtn = document.getElementById('btn-place-paper-order');
  if (side === 'SELL') {
    if (buyBtn) buyBtn.className = 'flex-1 py-1.5 text-xs rounded-md text-slate-400 hover:text-slate-200 transition';
    if (sellBtn) sellBtn.className = 'flex-1 py-1.5 text-xs rounded-md seg-sell-active transition';
    if (submitBtn) {
      submitBtn.className = 'w-full py-2.5 rounded-lg text-xs font-semibold text-white bg-rose-600 hover:bg-rose-500 transition';
      submitBtn.textContent = 'Place Virtual SELL';
    }
  } else {
    if (sellBtn) sellBtn.className = 'flex-1 py-1.5 text-xs rounded-md text-slate-400 hover:text-slate-200 transition';
    if (buyBtn) buyBtn.className = 'flex-1 py-1.5 text-xs rounded-md seg-buy-active transition';
    if (submitBtn) {
      submitBtn.className = 'w-full py-2.5 rounded-lg text-xs font-semibold text-[#04130a] bg-emerald-500 hover:bg-emerald-400 transition';
      submitBtn.textContent = 'Place Virtual BUY';
    }
  }
  updatePaperMarginEstimate();
}

function setQuickPaperQty(qty) {
  const input = document.getElementById('paper-order-qty');
  if (input) {
    input.value = qty;
    updatePaperMarginEstimate();
  }
}

function updatePaperTicketLtp() {
  const symEl = document.getElementById('paper-order-symbol');
  const ltpEl = document.getElementById('paper-order-ltp');
  if (!symEl || !ltpEl) return;
  const ltp = window.TS.liveMarketPrices[symEl.value] || 24150.0;
  ltpEl.textContent = `₹${Number(ltp).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  updatePaperMarginEstimate();
}

function updatePaperMarginEstimate() {
  const sym = (document.getElementById('paper-order-symbol') && document.getElementById('paper-order-symbol').value) || 'NIFTY 50';
  const qty = parseInt((document.getElementById('paper-order-qty') && document.getElementById('paper-order-qty').value) || '25', 10);
  const ltp = window.TS.liveMarketPrices[sym] || 24150.0;
  const margin = ltp * qty * 0.2;
  const estEl = document.getElementById('paper-margin-preview');
  if (estEl) {
    estEl.textContent = `Est. Margin ~₹${Math.round(margin).toLocaleString('en-IN')} · ₹20 brokerage`;
  }
}

function toggleLimitPriceInput() {
  const type = document.getElementById('paper-order-type').value;
  const wrap = document.getElementById('paper-limit-wrap');
  if (type === 'LIMIT') {
    wrap.classList.remove('hidden');
    const sym = document.getElementById('paper-order-symbol').value;
    const limitInput = document.getElementById('paper-order-limit');
    if (!limitInput.value && window.TS.liveMarketPrices[sym]) {
      limitInput.value = window.TS.liveMarketPrices[sym].toFixed(2);
    }
  } else {
    wrap.classList.add('hidden');
  }
}

function switchBlotterTab(tabName) {
  ['positions', 'bots', 'pending', 'ledger'].forEach((t) => {
    const p = document.getElementById(`blotter-panel-${t}`);
    const b = document.getElementById(`blotter-tab-${t}`);
    if (p) p.classList.add('hidden');
    if (b) b.className = 'subtab-inactive px-3 py-2.5 text-xs font-medium transition';
  });
  const ap = document.getElementById(`blotter-panel-${tabName}`);
  const ab = document.getElementById(`blotter-tab-${tabName}`);
  if (ap) ap.classList.remove('hidden');
  if (ab) ab.className = 'subtab-active px-3 py-2.5 text-xs font-semibold transition';
}

/* ==================== PORTFOLIO RENDER & API ACTIONS ==================== */
async function refreshPaperPortfolio() {
  try {
    const res = await fetch('/api/v1/paper/portfolio');
    if (!res.ok) return;
    const data = await res.json();
    renderPaperPortfolio(data);
  } catch (e) {}
}

function renderPaperPortfolio(data) {
  if (!data) return;
  if (data.market_prices) {
    Object.assign(window.TS.liveMarketPrices, data.market_prices);
    updatePaperTicketLtp();
  }

  const setTxt = (id, txt, cls) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.textContent = txt;
    if (cls) el.className = cls;
  };

  setTxt('paper-equity', fmtInr(data.total_equity));
  const ret = Number(data.total_return_pct || 0);
  setTxt('paper-return-pct', `${ret >= 0 ? '+' : ''}${ret.toFixed(2)}%`, `text-[11px] font-mono ${ret >= 0 ? 'text-emerald-400' : 'text-rose-400'}`);

  const mtm = Number(data.unrealized_pnl || 0);
  setTxt('paper-mtm', fmtInr(mtm, true), `text-sm font-bold font-mono ${mtm >= 0 ? 'text-emerald-400' : 'text-rose-400'}`);
  setTxt('paper-margin-used', `Margin ₹${Math.round(data.margin_used || 0).toLocaleString('en-IN')}`);

  const real = Number(data.realized_net_pnl || 0);
  setTxt('paper-realized', fmtInr(real, true), `text-sm font-bold font-mono ${real >= 0 ? 'text-emerald-400' : 'text-rose-400'}`);
  setTxt('paper-charges', `Charges ₹${Number(data.total_charges || 0).toFixed(2)}`);

  setTxt('paper-winrate', `${Number(data.win_rate_pct || 0).toFixed(1)}%`);
  setTxt('paper-closed-count', `${data.total_closed_trades || 0} trades`);
  setTxt('paper-cash', `₹${Math.round(data.cash_balance || 0).toLocaleString('en-IN')}`);

  const openPos = data.open_positions || [];
  const strats = data.active_strategies || [];
  const pending = data.pending_orders || [];
  const closed = data.recent_trades || [];

  setTxt('paper-open-count', String(openPos.length));
  setTxt('paper-bots-count', String(strats.filter((s) => s.status === 'RUNNING').length));
  setTxt('paper-pending-count', String(pending.length));
  setTxt('paper-ledger-count', String(closed.length));

  renderPaperStrategies(strats);
  renderPaperPositions(openPos);
  renderPaperPendingOrders(pending);
  renderPaperTrades(closed);
}

function renderPaperStrategies(strats) {
  const list = document.getElementById('paper-strategies-list');
  if (!list) return;
  list.innerHTML = '';
  if (!strats.length) {
    const empty = document.createElement('div');
    empty.className = 'py-8 text-center text-xs text-slate-500';
    empty.textContent = 'No automated forward-testing strategies active. Switch the ticket to "Auto Bot" or deploy from Backtest Studio.';
    list.appendChild(empty);
    return;
  }
  strats.forEach((s) => {
    const card = document.createElement('div');
    card.className = 'p-3.5 rounded-lg bg-[#0d1017] border border-white/[0.06] flex flex-col md:flex-row md:items-center justify-between gap-3';

    const left = document.createElement('div');
    left.className = 'space-y-1';

    const titleRow = document.createElement('div');
    titleRow.className = 'flex flex-wrap items-center gap-2';
    const stCls = s.status === 'RUNNING'
      ? 'bg-emerald-500/15 text-emerald-400'
      : s.status === 'PAUSED'
        ? 'bg-amber-500/15 text-amber-300'
        : 'bg-white/[0.06] text-slate-400';
    const badge = document.createElement('span');
    badge.className = `px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold ${stCls}`;
    badge.textContent = s.status;

    const dirBadge = document.createElement('span');
    dirBadge.className = s.direction === 'SELL'
      ? 'px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold bg-rose-500/15 text-rose-300'
      : 'px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold bg-emerald-500/15 text-emerald-400';
    dirBadge.textContent = s.direction === 'SELL' ? 'SHORT' : 'LONG';

    const nameEl = document.createElement('span');
    nameEl.className = 'font-semibold text-white text-xs';
    nameEl.textContent = `${s.name} · ${s.symbol} (${s.timeframe_seconds}s)`;
    titleRow.append(badge, dirBadge, nameEl);

    const sigEl = document.createElement('div');
    sigEl.className = 'text-[11px] text-slate-400';
    sigEl.textContent = `${s.parsed_rule_summary} — ${s.last_signal || ''}`;

    const ind = s.latest_indicators || {};
    const indEl = document.createElement('div');
    indEl.className = 'text-[10px] font-mono text-slate-400';
    if (ind.close !== undefined) {
      const stDir = ind.supertrend_dir > 0 ? '▲' : '▼';
      indEl.textContent = `Spot ${ind.close} · VWAP ${ind.vwap ?? '-'} · ST ${ind.supertrend ?? '-'}${stDir} · EMA20 ${ind.ema_20} · RSI ${ind.rsi_14} · MACD ${ind.macd ?? '-'}`;
    }

    left.append(titleRow, sigEl);
    if (indEl.textContent) left.appendChild(indEl);

    const right = document.createElement('div');
    right.className = 'flex flex-wrap items-center gap-2.5';

    const stats = document.createElement('div');
    stats.className = 'text-right font-mono text-[11px] mr-1';
    const pnl = document.createElement('div');
    pnl.className = `font-semibold ${s.realized_net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    pnl.textContent = fmtInr(s.realized_net_pnl, true);
    const wr = document.createElement('div');
    wr.className = 'text-slate-400 text-[10px]';
    const btTxt = s.backtest_win_rate_pct != null ? ` (BT ${s.backtest_win_rate_pct}%)` : '';
    wr.textContent = `${s.live_trades}T · ${s.win_rate_pct}% WR${btTxt}`;
    stats.append(pnl, wr);
    right.appendChild(stats);

    if (s.status !== 'STOPPED') {
      const toggleBtn = document.createElement('button');
      toggleBtn.type = 'button';
      toggleBtn.className = 'ts-btn-ghost px-2.5 py-1 text-[11px] font-medium';
      if (s.status === 'RUNNING') {
        toggleBtn.textContent = 'Pause';
        toggleBtn.onclick = () => controlPaperStrategy(s.strategy_id, 'pause');
      } else {
        toggleBtn.textContent = 'Resume';
        toggleBtn.onclick = () => controlPaperStrategy(s.strategy_id, 'resume');
      }
      const stopBtn = document.createElement('button');
      stopBtn.type = 'button';
      stopBtn.className = 'px-2.5 py-1 rounded-md text-[11px] font-medium bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/25';
      stopBtn.textContent = 'Stop';
      stopBtn.onclick = () => controlPaperStrategy(s.strategy_id, 'stop');
      right.append(toggleBtn, stopBtn);
    }

    card.append(left, right);
    list.appendChild(card);
  });
}

function renderPaperPositions(positions) {
  const tbody = document.getElementById('paper-positions-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!positions.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 9;
    td.className = 'px-3 py-8 text-center text-slate-500 font-sans text-xs';
    td.textContent = 'No open virtual positions. Place a Market/Limit order or deploy an automated strategy.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  positions.forEach((p) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const pnlCls = p.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const cells = [
      { text: p.symbol, cls: 'px-3 py-2 text-white font-semibold' },
      { text: p.source === 'STRATEGY' ? 'BOT' : 'MANUAL', cls: 'px-3 py-2 text-[10px] text-blue-400' },
      { text: p.side, cls: `px-3 py-2 font-semibold ${p.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: String(p.quantity), cls: 'px-3 py-2 text-right text-slate-300' },
      { text: `₹${Number(p.entry_price).toLocaleString('en-IN')}`, cls: 'px-3 py-2 text-right text-slate-300' },
      { text: `₹${Number(p.current_price).toLocaleString('en-IN')}`, cls: 'px-3 py-2 text-right text-white font-semibold' },
      { text: `${p.stop_loss_price ? '₹' + p.stop_loss_price : '-'} / ${p.target_price ? '₹' + p.target_price : '-'}`, cls: 'px-3 py-2 text-right text-[11px] text-slate-400' },
      { text: `${fmtInr(p.unrealized_pnl, true)} (${p.return_pct >= 0 ? '+' : ''}${p.return_pct}%)`, cls: `px-3 py-2 text-right font-semibold ${pnlCls}` },
    ];
    cells.forEach((c) => {
      const td = document.createElement('td');
      td.className = c.cls;
      td.textContent = c.text;
      tr.appendChild(td);
    });
    const actTd = document.createElement('td');
    actTd.className = 'px-3 py-2 text-right';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'px-2.5 py-1 rounded text-[11px] font-medium bg-rose-500/15 hover:bg-rose-500/30 text-rose-300 border border-rose-500/25 transition';
    btn.textContent = 'Close';
    btn.onclick = () => closePaperPosition(p.position_id);
    actTd.appendChild(btn);
    tr.appendChild(actTd);
    tbody.appendChild(tr);
  });
}

function renderPaperPendingOrders(orders) {
  const list = document.getElementById('paper-pending-list');
  if (!list) return;
  list.innerHTML = '';
  if (!orders.length) {
    const empty = document.createElement('div');
    empty.className = 'py-8 text-center text-xs text-slate-500 font-sans';
    empty.textContent = 'No queued virtual limit orders.';
    list.appendChild(empty);
    return;
  }
  orders.forEach((o) => {
    const pill = document.createElement('div');
    pill.className = 'px-3 py-2 rounded-lg bg-[#0d1017] border border-amber-500/25 text-amber-200 flex items-center justify-between text-xs font-mono';
    const txt = document.createElement('span');
    txt.textContent = `${o.side} ${o.quantity} ${o.symbol} @ Limit ₹${o.limit_price}`;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'px-2 py-0.5 rounded text-[11px] text-rose-300 hover:bg-rose-500/20';
    btn.textContent = 'Cancel';
    btn.onclick = () => cancelPaperPendingOrder(o.order_id);
    pill.append(txt, btn);
    list.appendChild(pill);
  });
}

function renderPaperTrades(trades) {
  const tbody = document.getElementById('paper-trades-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!trades.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 9;
    td.className = 'px-3 py-8 text-center text-slate-500 font-sans text-xs';
    td.textContent = 'No closed paper trades yet.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  trades.forEach((t) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const netCls = t.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const cells = [
      { text: t.symbol, cls: 'px-3 py-2 text-white font-semibold' },
      { text: t.source === 'STRATEGY' ? 'BOT' : 'MANUAL', cls: 'px-3 py-2 text-[10px] text-blue-400' },
      { text: t.side, cls: `px-3 py-2 font-semibold ${t.side === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: String(t.quantity), cls: 'px-3 py-2 text-right text-slate-300' },
      { text: `₹${t.entry_price} → ₹${t.exit_price}`, cls: 'px-3 py-2 text-right text-slate-300' },
      { text: fmtInr(t.gross_pnl, true), cls: `px-3 py-2 text-right ${t.gross_pnl >= 0 ? 'text-emerald-300' : 'text-rose-300'}` },
      { text: `₹${Number(t.charges).toFixed(2)}`, cls: 'px-3 py-2 text-right text-amber-400/90' },
      { text: fmtInr(t.net_pnl, true), cls: `px-3 py-2 text-right font-semibold ${netCls}` },
      { text: t.exit_reason, cls: 'px-3 py-2 text-[10px] text-slate-400' },
    ];
    cells.forEach((c) => {
      const td = document.createElement('td');
      td.className = c.cls;
      td.textContent = c.text;
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
}

async function submitPaperOrder(e) {
  e.preventDefault();
  const orderType = document.getElementById('paper-order-type').value;
  const limitVal = document.getElementById('paper-order-limit').value;
  const payload = {
    symbol: document.getElementById('paper-order-symbol').value,
    side: document.getElementById('paper-order-side').value,
    order_type: orderType,
    limit_price: orderType === 'LIMIT' && limitVal ? parseFloat(limitVal) : null,
    quantity: parseInt(document.getElementById('paper-order-qty').value, 10),
    stop_loss_pct: parseFloat(document.getElementById('paper-order-sl').value),
    target_pct: parseFloat(document.getElementById('paper-order-tgt').value),
    feed_risk_guardian: true,
  };
  try {
    const res = await fetch('/api/v1/paper/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Order rejected', 'error');
      return;
    }
    showToast(data.message, 'success');
    await refreshPaperPortfolio();
    await loadLiveCandleChart();
  } catch (err) {
    showToast(`Order error: ${err}`, 'error');
  }
}

async function startPaperStrategy(e) {
  e.preventDefault();
  const tslVal = document.getElementById('paper-strat-tsl').value;
  const payload = {
    prompt: document.getElementById('paper-strat-prompt').value.trim(),
    symbol: document.getElementById('paper-strat-symbol').value,
    timeframe_seconds: parseInt(document.getElementById('paper-strat-tf').value, 10),
    capital_allocation: parseFloat(document.getElementById('paper-strat-alloc').value),
    stop_loss_pct: parseFloat(document.getElementById('paper-strat-sl').value),
    target_pct: parseFloat(document.getElementById('paper-strat-tgt').value),
    trailing_sl_pct: tslVal ? parseFloat(tslVal) : null,
    slippage_pct: parseFloat(document.getElementById('paper-strat-slip').value || '0.03'),
    backtest_win_rate_pct: window.TS.latestBacktestWinRate,
  };
  try {
    const res = await fetch('/api/v1/paper/strategies/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Failed to start strategy', 'error');
      return;
    }
    showToast(`Strategy "${data.name}" (${data.direction}) live on ${data.symbol}`, 'success');
    switchBlotterTab('bots');
    await refreshPaperPortfolio();
  } catch (err) {
    showToast(`Strategy error: ${err}`, 'error');
  }
}

async function controlPaperStrategy(strategyId, action) {
  await fetch(`/api/v1/paper/strategies/${strategyId}/${action}`, { method: 'POST' });
  showToast(`Strategy ${action}d`, 'info', 2000);
  await refreshPaperPortfolio();
}

async function closePaperPosition(positionId) {
  const res = await fetch(`/api/v1/paper/positions/${positionId}/close`, { method: 'POST' });
  if (res.ok) {
    const tr = await res.json();
    showToast(`Closed ${tr.symbol} · Net ${fmtInr(tr.net_pnl, true)}`, tr.net_pnl >= 0 ? 'success' : 'warning');
  }
  await refreshPaperPortfolio();
  if (typeof refreshScorecard === 'function') await refreshScorecard();
  await loadLiveCandleChart();
}

async function cancelPaperPendingOrder(orderId) {
  await fetch(`/api/v1/paper/orders/${orderId}`, { method: 'DELETE' });
  showToast('Pending limit order cancelled', 'info');
  await refreshPaperPortfolio();
}

async function resetPaperAccount() {
  const ok = await openCustomDialog({
    title: 'Reset Virtual Paper Account',
    message: 'Reset virtual capital back to ₹5,00,000 and clear open paper positions, bots, and closed paper history?',
    mode: 'confirm',
    confirmLabel: 'Reset ₹5L Account',
    danger: true,
  });
  if (!ok) return;
  await fetch('/api/v1/paper/reset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initial_capital: 500000.0 }),
  });
  showToast('Paper trading account reset to ₹5,00,000', 'success');
  await refreshPaperPortfolio();
  await loadLiveCandleChart();
}
