/* TradeSense AI — Pre-Market Morning Brief (CPR & Pivots) & Live NSE Multi-Symbol Scanner (Phase P10) */

let _scannerInitialized = false;

function initScannerView() {
  refreshLiveScanner();
  if (!_scannerInitialized) {
    _scannerInitialized = true;
    generateMorningBrief(false);
  }
}

async function generateMorningBrief(forceRefresh = false) {
  const sym = (document.getElementById('brief-symbol-select') && document.getElementById('brief-symbol-select').value) || 'NIFTY 50';
  const lang = (document.getElementById('brief-lang-select') && document.getElementById('brief-lang-select').value) || 'en';
  const btn = document.getElementById('btn-generate-brief');

  if (btn) {
    btn.disabled = true;
    btn.textContent = forceRefresh ? 'Refreshing...' : 'Loading...';
  }

  try {
    const res = await fetch('/api/v1/scanner/morning-brief', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol: sym, language: lang, force_refresh: Boolean(forceRefresh) }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Could not generate morning brief', 'error');
      return;
    }

    renderMorningBrief(data);
    if (forceRefresh) {
      showToast(`Refreshed Pre-Market Brief for ${data.symbol}`, 'success', 2400);
    }
  } catch (err) {
    showToast(`Morning Brief error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Generate Brief';
    }
  }
}

function renderMorningBrief(data) {
  if (!data) return;
  const p = data.pivots || {};

  document.getElementById('brief-headline').textContent = data.headline || '';
  document.getElementById('brief-model-badge').textContent = `${data.model}${data.cached ? ' · cached' : ''}`;

  const biasEl = document.getElementById('brief-bias-badge');
  if (biasEl) {
    biasEl.textContent = data.bias;
    const bMap = {
      BULLISH: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30',
      BEARISH: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/30',
      VOLATILE: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/30',
      NEUTRAL: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-white/[0.06] text-slate-300 border border-white/10',
    };
    biasEl.className = bMap[data.bias] || bMap.NEUTRAL;
  }

  const cprBadge = document.getElementById('brief-cpr-badge');
  if (cprBadge) {
    cprBadge.textContent = `${p.cpr_type || 'AVERAGE'} CPR · ${Number(p.cpr_width_pct || 0).toFixed(2)}%`;
    cprBadge.className = p.cpr_type === 'NARROW'
      ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-indigo-500/20 text-indigo-300 border border-indigo-500/35'
      : p.cpr_type === 'WIDE'
        ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-cyan-500/15 text-cyan-300 border border-cyan-500/30'
        : 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-white/[0.06] text-slate-300 border border-white/10';
  }

  const setTxt = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };

  setTxt('brief-cpr-levels', `${Number(p.cpr_bottom || 0).toLocaleString('en-IN')} · ${Number(p.pivot || 0).toLocaleString('en-IN')} · ${Number(p.cpr_top || 0).toLocaleString('en-IN')}`);
  setTxt('brief-pdh-pdl', `${Number(p.pdh || 0).toLocaleString('en-IN')} / ${Number(p.pdl || 0).toLocaleString('en-IN')}`);
  setTxt('brief-r1-s1', `R1 ${Number(p.r1 || 0).toLocaleString('en-IN')} · S1 ${Number(p.s1 || 0).toLocaleString('en-IN')}`);
  const gp = Number(p.gap_pct || 0);
  setTxt('brief-gap', `${gp >= 0 ? '+' : ''}${gp.toFixed(2)}% (${String(p.gap_type || 'FLAT').replace('_', ' ')})`);

  if (data.call_resistance_strike && data.put_support_strike) {
    setTxt(
      'brief-oi-walls',
      `CE ${Number(data.call_resistance_strike).toLocaleString('en-IN')} · PE ${Number(data.put_support_strike).toLocaleString('en-IN')} · MP ${Number(data.max_pain_strike || 0).toLocaleString('en-IN')}`
    );
  } else {
    setTxt('brief-oi-walls', `R2 ${Number(p.r2 || 0).toLocaleString('en-IN')} · S2 ${Number(p.s2 || 0).toLocaleString('en-IN')}`);
  }

  const ul = document.getElementById('brief-bullets');
  if (ul) {
    ul.innerHTML = '';
    (data.gameplan_bullets || []).forEach((b) => {
      const li = document.createElement('li');
      li.className = 'flex items-start gap-2 text-xs text-slate-200 leading-relaxed';
      const dot = document.createElement('span');
      dot.className = 'w-1.5 h-1.5 rounded-full bg-blue-400 mt-1.5 flex-shrink-0';
      const sp = document.createElement('span');
      sp.textContent = b;
      li.append(dot, sp);
      ul.appendChild(li);
    });
  }
  setTxt('brief-risk-reminder', data.risk_reminder || '');
}

async function refreshLiveScanner() {
  const tf = (document.getElementById('scanner-tf-select') && document.getElementById('scanner-tf-select').value) || '60';
  const bias = (document.getElementById('scanner-bias-select') && document.getElementById('scanner-bias-select').value) || 'ALL';
  const btn = document.getElementById('btn-run-scanner');
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Scanning...';
  }

  try {
    const res = await fetch(`/api/v1/scanner/signals?timeframe_seconds=${encodeURIComponent(tf)}&bias=${encodeURIComponent(bias)}`);
    if (!res.ok) return;
    const data = await res.json();

    const summaryEl = document.getElementById('scanner-summary-counts');
    if (summaryEl) {
      summaryEl.textContent = `${data.total_scanned} symbols · ${data.bullish_count} Bull · ${data.bearish_count} Bear · ${data.neutral_count} Neutral`;
    }
    renderScannerTable(data.rows || []);
  } catch (e) {} finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Scan Now';
    }
  }
}

function renderScannerTable(rows) {
  const tbody = document.getElementById('scanner-table-body');
  if (!tbody) return;
  tbody.innerHTML = '';

  if (!rows.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 8;
    td.className = 'px-3 py-8 text-center text-xs text-slate-500 font-sans';
    td.textContent = 'No symbols match the selected filter. Switch to "All Signals" or add NSE stocks to your Watchlist.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  rows.forEach((r) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';

    // Symbol
    const symTd = document.createElement('td');
    symTd.className = 'px-3 py-2.5';
    const symName = document.createElement('div');
    symName.className = 'font-semibold text-white';
    symName.textContent = r.symbol;
    const symSub = document.createElement('div');
    symSub.className = 'text-[10px] text-slate-500';
    symSub.textContent = r.is_watchlist ? 'Watchlist Equity' : 'NSE Index';
    symTd.append(symName, symSub);

    // LTP & Chg%
    const ltpTd = document.createElement('td');
    ltpTd.className = 'px-3 py-2.5 text-right';
    const ltpVal = document.createElement('div');
    ltpVal.className = 'font-semibold text-white';
    ltpVal.textContent = `₹${Number(r.ltp).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`;
    const chgVal = document.createElement('div');
    chgVal.className = `text-[10px] ${r.change_pct >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    chgVal.textContent = `${r.change_pct >= 0 ? '+' : ''}${r.change_pct}%`;
    ltpTd.append(ltpVal, chgVal);

    // CPR
    const cprTd = document.createElement('td');
    cprTd.className = 'px-3 py-2.5';
    const cprPill = document.createElement('span');
    cprPill.className = r.cpr_type === 'NARROW'
      ? 'px-1.5 py-0.5 rounded text-[10px] font-semibold bg-indigo-500/20 text-indigo-300'
      : 'px-1.5 py-0.5 rounded text-[10px] bg-white/[0.05] text-slate-300';
    cprPill.textContent = `${r.cpr_type} · ${r.cpr_position.replace('_CPR', '')}`;
    cprTd.appendChild(cprPill);

    // RSI
    const rsiTd = document.createElement('td');
    rsiTd.className = `px-3 py-2.5 text-right font-semibold ${r.rsi_14 <= 32 ? 'text-emerald-400' : r.rsi_14 >= 68 ? 'text-rose-400' : 'text-slate-300'}`;
    rsiTd.textContent = Number(r.rsi_14).toFixed(1);

    // VWAP / ST
    const vwapTd = document.createElement('td');
    vwapTd.className = 'px-3 py-2.5 text-[11px]';
    const vLine = document.createElement('div');
    vLine.className = r.vwap_position === 'ABOVE' ? 'text-emerald-400' : 'text-rose-400';
    vLine.textContent = `VWAP ${r.vwap_position}`;
    const sLine = document.createElement('div');
    sLine.className = r.supertrend_bias === 'BULLISH' ? 'text-emerald-300/80 text-[10px]' : 'text-rose-300/80 text-[10px]';
    sLine.textContent = `ST ${r.supertrend_bias}`;
    vwapTd.append(vLine, sLine);

    // Detected Setups
    const setupTd = document.createElement('td');
    setupTd.className = 'px-3 py-2.5';
    const badges = document.createElement('div');
    badges.className = 'flex flex-wrap gap-1';
    (r.setups || []).slice(0, 3).forEach((s) => {
      const sp = document.createElement('span');
      sp.title = s.detail;
      sp.className = s.direction === 'BULLISH'
        ? 'px-1.5 py-0.5 rounded text-[10px] font-sans font-medium bg-emerald-500/15 text-emerald-300 border border-emerald-500/25'
        : s.direction === 'BEARISH'
          ? 'px-1.5 py-0.5 rounded text-[10px] font-sans font-medium bg-rose-500/15 text-rose-300 border border-rose-500/25'
          : 'px-1.5 py-0.5 rounded text-[10px] font-sans text-slate-400 bg-white/[0.05]';
      sp.textContent = s.label;
      badges.appendChild(sp);
    });
    setupTd.appendChild(badges);

    // Conviction Score
    const scoreTd = document.createElement('td');
    scoreTd.className = 'px-3 py-2.5 text-right';
    const scVal = document.createElement('div');
    scVal.className = `font-semibold ${r.primary_bias === 'BULLISH' ? 'text-emerald-400' : r.primary_bias === 'BEARISH' ? 'text-rose-400' : 'text-slate-400'}`;
    scVal.textContent = `${r.conviction_score}`;
    const scSub = document.createElement('div');
    scSub.className = 'text-[9px] text-slate-500';
    scSub.textContent = r.primary_bias;
    scoreTd.append(scVal, scSub);

    // Quick Actions: Chart | Trade
    const actTd = document.createElement('td');
    actTd.className = 'px-3 py-2.5 text-right whitespace-nowrap';
    const chartBtn = document.createElement('button');
    chartBtn.type = 'button';
    chartBtn.className = 'px-2 py-1 rounded text-[10px] font-sans font-medium bg-blue-500/15 hover:bg-blue-500/25 text-blue-300 border border-blue-500/30 mr-1.5 transition';
    chartBtn.textContent = 'Chart';
    chartBtn.onclick = () => openSymbolInPaperChart(r.symbol);

    const tradeBtn = document.createElement('button');
    tradeBtn.type = 'button';
    const side = r.primary_bias === 'BEARISH' ? 'SELL' : 'BUY';
    tradeBtn.className = side === 'SELL'
      ? 'px-2 py-1 rounded text-[10px] font-sans font-medium bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 border border-rose-500/30 transition'
      : 'px-2 py-1 rounded text-[10px] font-sans font-medium bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 transition';
    tradeBtn.textContent = side === 'SELL' ? 'Short' : 'Trade';
    tradeBtn.onclick = () => openSymbolInOrderTicket(r.symbol, side);
    actTd.append(chartBtn, tradeBtn);

    tr.append(symTd, ltpTd, cprTd, rsiTd, vwapTd, setupTd, scoreTd, actTd);
    tbody.appendChild(tr);
  });
}

function _ensureSelectHasSymbol(selectId, symbol) {
  const sel = document.getElementById(selectId);
  if (!sel) return;
  if (!Array.from(sel.options).some((o) => o.value === symbol)) {
    const opt = document.createElement('option');
    opt.value = symbol;
    opt.textContent = symbol;
    sel.appendChild(opt);
  }
  sel.value = symbol;
}

function openSymbolInPaperChart(symbol) {
  _ensureSelectHasSymbol('chart-symbol-select', symbol);
  switchTab('paper');
  if (typeof loadLiveCandleChart === 'function') loadLiveCandleChart();
  showToast(`Loaded ${symbol} live chart`, 'info', 2000);
}

function openSymbolInOrderTicket(symbol, side = 'BUY') {
  _ensureSelectHasSymbol('chart-symbol-select', symbol);
  _ensureSelectHasSymbol('paper-order-symbol', symbol);
  switchTab('paper');
  if (typeof switchTicketMode === 'function') switchTicketMode('manual');
  if (typeof setPaperOrderSide === 'function') setPaperOrderSide(side);
  if (typeof updatePaperTicketLtp === 'function') updatePaperTicketLtp();
  if (typeof loadLiveCandleChart === 'function') loadLiveCandleChart();
  showToast(`Prepared ${side} ticket for ${symbol}`, 'info', 2200);
}
