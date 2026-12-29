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
