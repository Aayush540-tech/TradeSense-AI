/* TradeSense AI — Clean Long/Short Backtest Studio & Saved Strategy Library (Phase U3) */

let equityChartInstance = null;

function initBacktestView() {
  refreshSavedStrategies();
  if (!equityChartInstance) {
    executeBacktest();
  }
}

function setBacktestPrompt(p) {
  document.getElementById('backtest-input').value = p;
  executeBacktest();
}

function onBacktestSourceChange() {
  const src = document.getElementById('backtest-source').value;
  const upxCtrl = document.getElementById('backtest-upstox-controls');
  const csvLabel = document.getElementById('backtest-csv-label');
  const statusEl = document.getElementById('backtest-csv-status');

  if (src === 'upstox') {
    upxCtrl.classList.remove('hidden');
    if (csvLabel) csvLabel.classList.add('hidden');
    statusEl.textContent = 'Upstox Real NSE History';
  } else if (src === 'csv') {
    upxCtrl.classList.add('hidden');
    if (csvLabel) csvLabel.classList.remove('hidden');
    statusEl.textContent = window.TS.selectedBacktestCsvFile
      ? `CSV: ${window.TS.selectedBacktestCsvFile.name}`
      : 'Select an OHLCV CSV file';
  } else {
    upxCtrl.classList.add('hidden');
    if (csvLabel) csvLabel.classList.add('hidden');
    window.TS.selectedBacktestCsvFile = null;
    document.getElementById('btn-clear-csv').classList.add('hidden');
    statusEl.textContent = 'Sample NIFTY 5m (3,000 bars)';
  }
}

function handleBacktestCsvSelect(input) {
  const file = input.files && input.files[0];
  if (!file) return;
  window.TS.selectedBacktestCsvFile = file;
  document.getElementById('backtest-source').value = 'csv';
  document.getElementById('backtest-upstox-controls').classList.add('hidden');
  document.getElementById('backtest-csv-status').textContent = `CSV: ${file.name}`;
  document.getElementById('btn-clear-csv').classList.remove('hidden');
  executeBacktest();
}

function clearBacktestCsv() {
  window.TS.selectedBacktestCsvFile = null;
  const input = document.getElementById('backtest-csv-input');
  if (input) input.value = '';
  document.getElementById('backtest-source').value = 'sample';
  onBacktestSourceChange();
  executeBacktest();
}

function renderCompiledRulePreview(data) {
  const dirBadge = document.getElementById('compiled-direction-badge');
  const condText = document.getElementById('compiled-conditions-text');
  const metaBadge = document.getElementById('compiled-meta-badge');
  if (!dirBadge || !data) return;

  const dir = data.direction || 'BUY';
  dirBadge.textContent = dir === 'SELL' ? 'SHORT · SELL' : 'LONG · BUY';
  dirBadge.className = dir === 'SELL'
    ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/15 text-rose-300'
    : 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400';

  const rule = data.compiled_rule || {};
  const conds = rule.conditions || [];
  if (condText) {
    condText.textContent = conds.length
      ? conds.map((c) => `${c.left} ${String(c.operator).replace(/_/g, ' ')} ${c.right}`).join('  AND  ')
      : data.parsed_rule_summary;
  }
  if (metaBadge) {
    const parts = [rule.compiler_source === 'gemini' ? 'Gemini AST' : 'Quant AST'];
    if (rule.entry_start_time || rule.entry_end_time) {
      parts.push(`${rule.entry_start_time || '09:15'}–${rule.entry_end_time || '15:15'} IST`);
    }
    if (rule.stop_loss_pct) parts.push(`SL ${rule.stop_loss_pct}%`);
    if (rule.target_pct) parts.push(`TGT ${rule.target_pct}%`);
    metaBadge.textContent = parts.join(' · ');
  }
}

async function executeBacktest() {
  const promptText = document.getElementById('backtest-input').value.trim();
  const btn = document.getElementById('btn-run-backtest');
  const src = (document.getElementById('backtest-source') && document.getElementById('backtest-source').value) || 'sample';
  btn.textContent = 'Running...';
  btn.disabled = true;

  try {
    let res;
    if (src === 'upstox') {
      res = await fetch('/api/v1/backtest/run-upstox', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prompt: promptText,
          symbol: document.getElementById('backtest-upstox-symbol').value,
          days: parseInt(document.getElementById('backtest-upstox-days').value, 10),
          interval: document.getElementById('backtest-upstox-interval').value,
          initial_capital: 500000.0,
        }),
      });
    } else if (window.TS.selectedBacktestCsvFile) {
      const formData = new FormData();
      formData.append('file', window.TS.selectedBacktestCsvFile);
      formData.append('prompt', promptText);
      formData.append('symbol', window.TS.selectedBacktestCsvFile.name.replace(/\.csv$/i, ''));
      formData.append('initial_capital', '500000.0');
      res = await fetch('/api/v1/backtest/run-csv', { method: 'POST', body: formData });
    } else {
      res = await fetch('/api/v1/backtest/run', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: promptText, symbol: 'NIFTY 50', initial_capital: 500000.0 }),
      });
    }
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Backtest failed', 'error');
      return;
    }

    document.getElementById('kpi-winrate').textContent = `${data.win_rate_pct}%`;
    document.getElementById('kpi-trades').textContent = `${data.total_trades}T (${data.winning_trades}W/${data.losing_trades}L)`;
    document.getElementById('kpi-pf').textContent = data.profit_factor.toFixed(2);
    document.getElementById('kpi-dd').textContent = `${data.max_drawdown_pct}%`;
    const retEl = document.getElementById('kpi-return');
    retEl.textContent = `${data.total_return_pct >= 0 ? '+' : ''}${data.total_return_pct}%`;
    retEl.className = `text-lg font-bold font-mono mt-0.5 ${data.total_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    document.getElementById('kpi-sharpe').textContent = data.sharpe_ratio.toFixed(2);
    document.getElementById('chart-strategy-name').textContent = data.strategy_name;
    document.getElementById('chart-rule-desc').textContent = data.parsed_rule_summary;
    const candleBadge = document.getElementById('backtest-candle-badge');
    if (candleBadge) candleBadge.textContent = `${Number(data.total_candles_analyzed).toLocaleString('en-IN')} bars · ${data.data_source}`;
    const discEl = document.getElementById('backtest-disclaimer');
    if (discEl && data.disclaimer) discEl.textContent = data.disclaimer;

    window.TS.latestBacktestResult = data;
    window.TS.latestBacktestTrades = data.recent_trades || [];
    window.TS.latestBacktestWinRate = data.win_rate_pct;
    renderCompiledRulePreview(data);
    renderBacktestTrades(window.TS.latestBacktestTrades);
    renderEquityChart(data.equity_curve || []);
  } catch (e) {
    showToast(`Backtest error: ${e}`, 'error');
  } finally {
    btn.textContent = 'Run Backtest';
    btn.disabled = false;
  }
}

function renderEquityChart(curve) {
  const canvas = document.getElementById('equityChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (equityChartInstance) equityChartInstance.destroy();

  const areaGrad = ctx.createLinearGradient(0, 0, 0, 260);
  areaGrad.addColorStop(0, 'rgba(59, 130, 246, 0.22)');
  areaGrad.addColorStop(1, 'rgba(59, 130, 246, 0.0)');

  equityChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: curve.map((_, idx) => `B${idx * 10}`),
      datasets: [{
        label: 'Equity (₹)',
        data: curve.map((c) => c.equity),
        borderColor: '#3b82f6',
        backgroundColor: areaGrad,
        fill: true,
        tension: 0.25,
        borderWidth: 2,
        pointRadius: 0,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#10131a',
          borderColor: 'rgba(255,255,255,0.12)',
          borderWidth: 1,
          callbacks: { label: (c) => ` Equity: ₹${Number(c.parsed.y).toLocaleString('en-IN')}` },
        },
      },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.035)' }, ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' } } },
        y: {
          grid: { color: 'rgba(255,255,255,0.045)' },
          ticks: {
            color: '#64748b',
            font: { size: 10, family: 'JetBrains Mono' },
            callback: (v) => `₹${Number(v).toLocaleString('en-IN')}`,
          },
        },
      },
    },
  });
}

function renderBacktestTrades(trades) {
  const tbody = document.getElementById('backtest-trades-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!trades || !trades.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 8;
    td.className = 'px-3 py-6 text-center text-slate-500 font-sans text-xs';
    td.textContent = 'No simulated trades triggered on this dataset.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  trades.slice().reverse().forEach((t) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const pnlCls = t.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400';
    const rCls = t.exit_reason === 'TARGET_HIT' ? 'text-emerald-400' : t.exit_reason.includes('SL') ? 'text-rose-400' : 'text-amber-400';
    const cells = [
      { text: `${t.trade_id} · ${t.type}`, cls: 'px-3 py-2 text-slate-400' },
      { text: String(t.entry_time).slice(0, 16).replace('T', ' '), cls: 'px-3 py-2 text-slate-300' },
      { text: String(t.exit_time).slice(0, 16).replace('T', ' '), cls: 'px-3 py-2 text-slate-300' },
      { text: `₹${Number(t.entry_price).toLocaleString('en-IN')}`, cls: 'px-3 py-2 text-right text-slate-300' },
      { text: `₹${Number(t.exit_price).toLocaleString('en-IN')}`, cls: 'px-3 py-2 text-right text-slate-300' },
      { text: fmtInr(t.pnl, true), cls: `px-3 py-2 text-right font-semibold ${pnlCls}` },
      { text: `${t.return_pct >= 0 ? '+' : ''}${t.return_pct}%`, cls: `px-3 py-2 text-right ${pnlCls}` },
      { text: t.exit_reason, cls: `px-3 py-2 text-[10px] font-semibold ${rCls}` },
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

function exportBacktestTradesCsv() {
  if (!window.TS.latestBacktestTrades.length) {
    showToast('Run a backtest first before exporting', 'warning');
    return;
  }
  const header = ['trade_id', 'entry_time', 'exit_time', 'type', 'entry_price', 'exit_price', 'pnl', 'return_pct', 'exit_reason'];
  const rows = window.TS.latestBacktestTrades.map((t) => header.map((k) => JSON.stringify(t[k] ?? '')).join(','));
  const blob = new Blob([[header.join(','), ...rows].join('\n')], { type: 'text/csv;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'tradesense_backtest_trades.csv';
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function deployFromBacktest() {
  const promptText = document.getElementById('backtest-input').value.trim();
  if (!promptText) return;
  document.getElementById('paper-strat-prompt').value = promptText;
  const symSel = document.getElementById('paper-strat-symbol');
  if (symSel) {
    symSel.value = promptText.toLowerCase().includes('banknifty') ? 'BANKNIFTY' : 'NIFTY 50';
  }
  switchTab('paper');
  if (typeof switchTicketMode === 'function') switchTicketMode('bot');
  showToast('Strategy loaded into Auto Bot ticket — review SL/Target and click Deploy', 'info', 4000);
}

async function refreshSavedStrategies() {
  try {
    const res = await fetch('/api/v1/backtest/strategies/saved');
    if (!res.ok) return;
    renderSavedStrategies(await res.json());
  } catch (e) {}
}

function renderSavedStrategies(items) {
  const container = document.getElementById('saved-strategies-list');
  const countEl = document.getElementById('saved-strategies-count');
  if (countEl) countEl.textContent = String(items.length);
  if (!container) return;
  container.innerHTML = '';
  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'py-6 text-center text-xs text-slate-500';
    empty.textContent = 'No saved strategies yet. Click "Save" after running any strategy.';
    container.appendChild(empty);
    return;
  }
  items.forEach((item) => {
    const card = document.createElement('div');
    card.className = 'p-3 rounded-lg bg-[#0d1017] border border-white/[0.06] space-y-2';

    const top = document.createElement('div');
    top.className = 'flex items-center justify-between gap-2';
    const title = document.createElement('span');
    title.className = 'text-xs font-semibold text-white truncate';
    title.textContent = item.title;
    const dir = document.createElement('span');
    dir.className = item.direction === 'SELL'
      ? 'px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/15 text-rose-300'
      : 'px-1.5 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400';
    dir.textContent = item.direction;
    top.append(title, dir);

    const kpi = document.createElement('div');
    kpi.className = 'text-[10px] font-mono text-slate-400';
    kpi.textContent = item.last_win_rate_pct != null
      ? `WR ${item.last_win_rate_pct}% · Sharpe ${item.last_sharpe ?? '-'} · SL ${item.stop_loss_pct}%`
      : `${item.symbol} · SL ${item.stop_loss_pct}% / TGT ${item.target_pct}%`;

    const actions = document.createElement('div');
    actions.className = 'flex items-center justify-between pt-1 border-t border-white/[0.05]';
    const leftBtns = document.createElement('div');
    leftBtns.className = 'flex items-center gap-1.5';
    const runBtn = document.createElement('button');
    runBtn.type = 'button';
    runBtn.className = 'px-2 py-0.5 rounded text-[10px] font-medium bg-blue-500/15 text-blue-300 hover:bg-blue-500/25';
    runBtn.textContent = 'Run';
    runBtn.onclick = () => setBacktestPrompt(item.prompt);
    const depBtn = document.createElement('button');
    depBtn.type = 'button';
    depBtn.className = 'px-2 py-0.5 rounded text-[10px] font-medium bg-cyan-500/15 text-cyan-300 hover:bg-cyan-500/25';
    depBtn.textContent = 'Paper';
    depBtn.onclick = () => {
      document.getElementById('backtest-input').value = item.prompt;
      window.TS.latestBacktestWinRate = item.last_win_rate_pct;
      deployFromBacktest();
    };
    leftBtns.append(runBtn, depBtn);

    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'text-[10px] text-slate-500 hover:text-rose-400 px-1';
    delBtn.textContent = 'Delete';
    delBtn.onclick = () => deleteSavedStrategy(item.strategy_id);

    actions.append(leftBtns, delBtn);
    card.append(top, kpi, actions);
    container.appendChild(card);
  });
}

async function saveCurrentStrategy() {
  const promptText = document.getElementById('backtest-input').value.trim();
  if (!promptText) return;
  const r = window.TS.latestBacktestResult;
  const defaultTitle = (r && r.strategy_name) || 'Custom Strategy';

  const title = await openCustomDialog({
    title: 'Save Personal Strategy',
    message: 'Enter a name to store this rule and its latest metrics in your local SQLite library.',
    mode: 'prompt',
    defaultValue: defaultTitle,
    placeholder: 'e.g. VWAP Short Scalper',
    confirmLabel: 'Save Strategy',
  });
  if (!title) return;

  const payload = {
    title,
    prompt: promptText,
    symbol: (r && r.symbol) || 'NIFTY 50',
    stop_loss_pct: (r && r.compiled_rule && r.compiled_rule.stop_loss_pct) || 0.8,
    target_pct: (r && r.compiled_rule && r.compiled_rule.target_pct) || 1.6,
    last_win_rate_pct: r ? r.win_rate_pct : null,
    last_sharpe: r ? r.sharpe_ratio : null,
    last_return_pct: r ? r.total_return_pct : null,
  };
  const res = await fetch('/api/v1/backtest/strategies/saved', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    showToast(`Saved "${title}" to local strategy library`, 'success');
    await refreshSavedStrategies();
  }
}

async function deleteSavedStrategy(strategyId) {
  await fetch(`/api/v1/backtest/strategies/saved/${strategyId}`, { method: 'DELETE' });
  showToast('Strategy removed from library', 'info', 2000);
  await refreshSavedStrategies();
}

/* ==================== PHASE P12: QUANT VALIDATION LAB ==================== */
let mcFanChartInstance = null;
let portfolioCombineChartInstance = null;
let _cachedPortfolioCandidates = [];

const DEFAULT_PORTFOLIO_STRATEGIES = [
  { name: 'VWAP Momentum Long', prompt: 'Buy NIFTY when price crosses above VWAP and RSI < 65 with 0.8% SL and 1.6% target', sl: 0.8, tgt: 1.6 },
  { name: 'SuperTrend Bear Short', prompt: 'Short NIFTY when SuperTrend is bearish and price < VWAP with 0.6% SL and 1.4% target', sl: 0.6, tgt: 1.4 },
  { name: 'EMA9/20 + MACD Cross', prompt: 'Buy NIFTY when EMA 9 crosses above EMA 20 and MACD > MACD signal with 0.8% SL and 1.8% target', sl: 0.8, tgt: 1.8 },
  { name: 'RSI + BB Mean Reversion', prompt: 'Buy NIFTY when RSI < 32 and price < lower Bollinger band with 0.7% SL and 1.4% target', sl: 0.7, tgt: 1.4 },
];

function switchBacktestSubTab(tabName) {
  ['single', 'heatmap', 'validate', 'portfolio'].forEach((t) => {
    const p = document.getElementById(`bt-panel-${t}`);
    const b = document.getElementById(`bt-subtab-${t}`);
    if (p) p.classList.add('hidden');
    if (b) b.className = 'subtab-inactive px-3 py-2.5 text-xs font-medium transition';
  });
  const ap = document.getElementById(`bt-panel-${tabName}`);
  const ab = document.getElementById(`bt-subtab-${tabName}`);
  if (ap) ap.classList.remove('hidden');
  if (ab) ab.className = 'subtab-active px-3 py-2.5 text-xs font-semibold transition';

  if (tabName === 'portfolio') {
    populatePortfolioStrategyCheckboxes();
  }
}

async function runParameterHeatmap() {
  const promptText = document.getElementById('backtest-input').value.trim();
  const metric = (document.getElementById('opt-sweep-metric') && document.getElementById('opt-sweep-metric').value) || 'sharpe_ratio';
  const btn = document.getElementById('btn-run-heatmap');
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Sweeping...';
  }
  try {
    const res = await fetch('/api/v1/backtest/optimize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ prompt: promptText, metric }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Sweep failed', 'error');
      return;
    }
    renderHeatmapMatrix(data);
    showToast(`Swept ${data.total_combinations} SL × Target combinations`, 'success', 2400);
  } catch (err) {
    showToast(`Heatmap error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Run 25-Cell Sweep';
    }
  }
}

function renderHeatmapMatrix(data) {
  const best = data.best_cell || {};
  const sumEl = document.getElementById('heatmap-best-summary');
  if (sumEl) {
    sumEl.textContent = `Optimal: SL ${best.stop_loss_pct}% / TGT ${best.target_pct}% → Sharpe ${best.sharpe_ratio} · PF ${best.profit_factor} · Return ${best.total_return_pct >= 0 ? '+' : ''}${best.total_return_pct}% · WR ${best.win_rate_pct}%`;
  }

  const head = document.getElementById('heatmap-grid-head');
  const body = document.getElementById('heatmap-grid-body');
  if (!head || !body) return;

  const metric = data.metric || 'sharpe_ratio';
  const cellMap = {};
  const vals = [];
  (data.cells || []).forEach((c) => {
    cellMap[`${c.stop_loss_pct}:${c.target_pct}`] = c;
    vals.push(Number(c[metric] || 0));
  });
  const minV = Math.min(...vals);
  const maxV = Math.max(...vals);

  head.innerHTML = '';
  const hTr = document.createElement('tr');
  const corner = document.createElement('th');
  corner.className = 'px-3 py-2 text-left text-slate-400';
  corner.textContent = 'SL \\ TGT';
  hTr.appendChild(corner);
  (data.target_values || []).forEach((t) => {
    const th = document.createElement('th');
    th.className = 'px-3 py-2 text-center text-slate-300';
    th.textContent = `TGT ${t}%`;
    hTr.appendChild(th);
  });
  head.appendChild(hTr);

  body.innerHTML = '';
  (data.sl_values || []).forEach((sl) => {
    const tr = document.createElement('tr');
    const rowLbl = document.createElement('td');
    rowLbl.className = 'px-3 py-2.5 font-semibold text-slate-300 bg-[#0c0f16]';
    rowLbl.textContent = `SL ${sl}%`;
    tr.appendChild(rowLbl);

    (data.target_values || []).forEach((tgt) => {
      const c = cellMap[`${sl}:${tgt}`];
      const td = document.createElement('td');
      td.className = 'px-2.5 py-2 text-center cursor-pointer transition border border-white/[0.04]';
      if (!c) {
        td.textContent = '—';
        tr.appendChild(td);
        return;
      }
      const v = Number(c[metric] || 0);
      const norm = maxV > minV ? (v - minV) / (maxV - minV) : 0.5;
      const isBest = c.stop_loss_pct === best.stop_loss_pct && c.target_pct === best.target_pct;
      td.style.backgroundColor = norm >= 0.5
        ? `rgba(34, 197, 94, ${(0.08 + (norm - 0.5) * 0.48).toFixed(2)})`
        : `rgba(239, 68, 68, ${(0.08 + (0.5 - norm) * 0.42).toFixed(2)})`;
      if (isBest) td.className += ' ring-1 ring-inset ring-emerald-400';

      const topVal = document.createElement('div');
      topVal.className = 'font-bold text-white text-xs';
      topVal.textContent = metric === 'total_return_pct' || metric === 'win_rate_pct' ? `${v.toFixed(1)}%` : v.toFixed(2);
      const sub = document.createElement('div');
      sub.className = 'text-[9px] text-slate-300/80';
      sub.textContent = `${c.total_trades}T · DD ${c.max_drawdown_pct}%`;
      td.title = `Click to apply SL ${sl}% / Target ${tgt}% into strategy prompt`;
      td.onclick = () => applyOptimalSlTarget(sl, tgt);
      td.append(topVal, sub);
      tr.appendChild(td);
    });
    body.appendChild(tr);
  });
}

function applyOptimalSlTarget(sl, tgt) {
  const input = document.getElementById('backtest-input');
  if (!input) return;
  let txt = input.value.replace(/\bwith\s+[\d.]+%\s*sl\b.*$/i, '').trim();
  input.value = `${txt} with ${sl}% SL and ${tgt}% target`;
  switchBacktestSubTab('single');
  executeBacktest();
  showToast(`Applied optimal SL ${sl}% / Target ${tgt}%`, 'success', 2400);
}

async function runWalkForwardAndMonteCarlo() {
  const promptText = document.getElementById('backtest-input').value.trim();
  const folds = parseInt((document.getElementById('wf-folds-select') && document.getElementById('wf-folds-select').value) || '3', 10);
  const btn = document.getElementById('btn-run-quant-validate');
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Validating...';
  }
  try {
    const [wfRes, mcRes] = await Promise.all([
      fetch('/api/v1/backtest/walk-forward', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: promptText, folds, train_ratio: 0.7 }),
      }),
      fetch('/api/v1/backtest/monte-carlo', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: promptText, simulations: 1000, ruin_drawdown_pct: 20.0 }),
      }),
    ]);
    if (wfRes.ok) renderWalkForwardResult(await wfRes.json());
    if (mcRes.ok) renderMonteCarloResult(await mcRes.json());
    showToast('Walk-Forward & 1,000-Path Monte Carlo complete', 'success', 2400);
  } catch (err) {
    showToast(`Validation error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Run Walk-Forward & 1,000 MC';
    }
  }
}

function renderWalkForwardResult(data) {
  const badge = document.getElementById('wf-overfit-badge');
  if (badge) {
    badge.textContent = `OVERFIT RISK: ${data.overfit_risk}`;
    badge.className = data.overfit_risk === 'LOW'
      ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'
      : data.overfit_risk === 'MODERATE'
        ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/30'
        : 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/20 text-rose-300 border border-rose-500/30';
  }
  document.getElementById('wf-verdict').textContent = data.verdict || '';
  document.getElementById('wf-is-sharpe').textContent = String(data.avg_is_sharpe);
  document.getElementById('wf-oos-sharpe').textContent = String(data.avg_oos_sharpe);
  document.getElementById('wf-efficiency').textContent = `${Math.round((data.efficiency_ratio || 0) * 100)}%`;

  const tbody = document.getElementById('wf-folds-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  (data.folds || []).forEach((f) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const cells = [
      { text: `Fold ${f.fold_index}`, cls: 'px-2.5 py-2 text-white font-semibold' },
      { text: `${f.train_candles} / ${f.test_candles}`, cls: 'px-2.5 py-2 text-right text-slate-400' },
      { text: `${f.in_sample_return_pct >= 0 ? '+' : ''}${f.in_sample_return_pct}%`, cls: `px-2.5 py-2 text-right ${f.in_sample_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: `${f.out_of_sample_return_pct >= 0 ? '+' : ''}${f.out_of_sample_return_pct}%`, cls: `px-2.5 py-2 text-right font-semibold ${f.out_of_sample_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: `${f.in_sample_sharpe} → ${f.out_of_sample_sharpe}`, cls: 'px-2.5 py-2 text-right text-slate-200' },
      { text: `${f.out_of_sample_win_rate_pct}% (${f.out_of_sample_trades}T)`, cls: 'px-2.5 py-2 text-right text-slate-300' },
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

function renderMonteCarloResult(data) {
  document.getElementById('mc-p95-dd').textContent = `${data.p95_max_dd_pct}% (P99: ${data.p99_max_dd_pct}%)`;
  document.getElementById('mc-ruin-pct').textContent = `${data.risk_of_ruin_pct}%`;
  document.getElementById('mc-median-ret').textContent = `${data.median_return_pct >= 0 ? '+' : ''}${data.median_return_pct}% (P5 ${data.p5_return_pct}% / P95 ${data.p95_return_pct}%)`;
  document.getElementById('mc-verdict').textContent = data.verdict || '';

  const canvas = document.getElementById('mcFanChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (mcFanChartInstance) mcFanChartInstance.destroy();

  const paths = data.percentile_paths || {};
  const p50 = paths.p50 || [];
  mcFanChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: p50.map((_, i) => `T${i}`),
      datasets: [
        { label: '95th Pct (Best 5%)', data: paths.p95 || [], borderColor: '#22c55e', borderWidth: 1.5, borderDash: [4, 3], pointRadius: 0, tension: 0.25 },
        { label: 'Median (50th Pct)', data: p50, borderColor: '#3b82f6', borderWidth: 2, pointRadius: 0, tension: 0.25 },
        { label: '5th Pct (Worst 5%)', data: paths.p5 || [], borderColor: '#ef4444', borderWidth: 1.5, borderDash: [4, 3], pointRadius: 0, tension: 0.25 },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { labels: { color: '#94a3b8', boxWidth: 12, font: { size: 10, family: 'JetBrains Mono' } } } },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.035)' }, ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' } } },
        y: {
          grid: { color: 'rgba(255,255,255,0.045)' },
          ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' }, callback: (v) => `₹${Number(v).toLocaleString('en-IN')}` },
        },
      },
    },
  });
}

async function populatePortfolioStrategyCheckboxes() {
  const wrap = document.getElementById('portfolio-strategy-checks');
  if (!wrap) return;
  let saved = [];
  try {
    const res = await fetch('/api/v1/backtest/strategies/saved');
    if (res.ok) saved = await res.json();
  } catch (e) {}

  _cachedPortfolioCandidates = [
    ...DEFAULT_PORTFOLIO_STRATEGIES,
    ...saved.map((s) => ({ name: s.title, prompt: s.prompt, sl: s.stop_loss_pct || 0.8, tgt: s.target_pct || 1.6 })),
  ];

  wrap.innerHTML = '';
  _cachedPortfolioCandidates.forEach((st, idx) => {
    const lbl = document.createElement('label');
    lbl.className = 'flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-[#0c0f16] border border-white/[0.07] text-xs text-slate-200 cursor-pointer hover:border-blue-500/35 transition';
    const chk = document.createElement('input');
    chk.type = 'checkbox';
    chk.className = 'port-strat-chk rounded border-white/20 bg-[#0b0e14]';
    chk.value = String(idx);
    chk.checked = idx < 3;
    const sp = document.createElement('span');
    sp.className = 'truncate';
    sp.textContent = st.name;
    lbl.append(chk, sp);
    wrap.appendChild(lbl);
  });
}

async function runPortfolioCombine() {
  const checked = Array.from(document.querySelectorAll('.port-strat-chk:checked'))
    .map((el) => _cachedPortfolioCandidates[parseInt(el.value, 10)])
    .filter(Boolean);

  if (checked.length < 2) {
    showToast('Select at least 2 strategies to combine', 'warning');
    return;
  }

  const btn = document.getElementById('btn-run-portfolio');
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Combining...';
  }
  try {
    const res = await fetch('/api/v1/backtest/portfolio-combine', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        strategies: checked.slice(0, 6).map((s) => ({
          name: s.name,
          prompt: s.prompt,
          weight: 1.0,
          stop_loss_pct: s.sl,
          target_pct: s.tgt,
        })),
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Portfolio combine failed', 'error');
      return;
    }
    renderPortfolioCombineResult(data);
    showToast(`Combined ${checked.length} strategies into diversified portfolio`, 'success', 2400);
  } catch (err) {
    showToast(`Portfolio error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Combine Selected Strategies';
    }
  }
}

function renderPortfolioCombineResult(data) {
  const retEl = document.getElementById('port-comb-ret');
  if (retEl) {
    retEl.textContent = `${data.combined_return_pct >= 0 ? '+' : ''}${data.combined_return_pct}%`;
    retEl.className = `text-base font-bold font-mono mt-0.5 ${data.combined_return_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
  }
  document.getElementById('port-comb-dd').textContent = `${data.combined_max_dd_pct}%`;
  document.getElementById('port-comb-sharpe').textContent = String(data.combined_sharpe);
  const redEl = document.getElementById('port-dd-reduction');
  if (redEl) {
    const r = Number(data.diversification_dd_reduction_pct || 0);
    redEl.textContent = `${r >= 0 ? '-' : '+'}${Math.abs(r).toFixed(2)}% DD`;
  }

  // Combined Equity Chart
  const canvas = document.getElementById('portfolioCombineChart');
  if (canvas) {
    const ctx = canvas.getContext('2d');
    if (portfolioCombineChartInstance) portfolioCombineChartInstance.destroy();
    const curve = data.combined_equity_curve || [];
    portfolioCombineChartInstance = new Chart(ctx, {
      type: 'line',
      data: {
        labels: curve.map((_, i) => `B${i * 10}`),
        datasets: [{
          label: 'Combined Portfolio Equity (₹)',
          data: curve.map((c) => c.equity),
          borderColor: '#22c55e',
          backgroundColor: 'rgba(34, 197, 94, 0.14)',
          fill: true,
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.25,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { color: 'rgba(255,255,255,0.035)' }, ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' } } },
          y: {
            grid: { color: 'rgba(255,255,255,0.045)' },
            ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' }, callback: (v) => `₹${Number(v).toLocaleString('en-IN')}` },
          },
        },
      },
    });
  }

  // Correlation Matrix Table
  const tbl = document.getElementById('port-corr-table');
  if (!tbl) return;
  tbl.innerHTML = '';
  const matrix = data.correlation_matrix || {};
  const names = Object.keys(matrix);

  const thead = document.createElement('thead');
  const htr = document.createElement('tr');
  htr.className = 'text-[10px] text-slate-500 border-b border-white/[0.06]';
  const blank = document.createElement('th');
  blank.className = 'px-2 py-1.5 text-left';
  blank.textContent = 'Strategy';
  htr.appendChild(blank);
  names.forEach((n, idx) => {
    const th = document.createElement('th');
    th.className = 'px-2 py-1.5 text-center';
    th.textContent = `S${idx + 1}`;
    th.title = n;
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  tbl.appendChild(thead);

  const tbody = document.createElement('tbody');
  names.forEach((rowName, rIdx) => {
    const tr = document.createElement('tr');
    tr.className = 'border-b border-white/[0.04]';
    const lbl = document.createElement('td');
    lbl.className = 'px-2 py-1.5 text-slate-200 font-sans text-[11px] truncate max-w-[140px]';
    lbl.textContent = `S${rIdx + 1} · ${rowName}`;
    tr.appendChild(lbl);

    names.forEach((colName) => {
      const val = Number((matrix[rowName] || {})[colName] || 0);
      const td = document.createElement('td');
      td.className = 'px-2 py-1.5 text-center font-mono text-[11px]';
      if (rowName === colName) {
        td.className += ' text-slate-500 bg-white/[0.03]';
      } else if (Math.abs(val) < 0.25) {
        td.className += ' text-emerald-400 bg-emerald-500/10';
      } else if (Math.abs(val) > 0.65) {
        td.className += ' text-rose-300 bg-rose-500/15';
      } else {
        td.className += ' text-amber-300 bg-amber-500/10';
      }
      td.textContent = val.toFixed(2);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  tbl.appendChild(tbody);
}
