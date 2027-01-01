/* TradeSense AI — Sensibull-Style Option Chain, OI Walls & Multi-Leg Payoff Studio (Phase U3) */

let payoffChartInstance = null;
let oiTrendChartInstance = null;

async function refreshOptionChainAndPayoff() {
  await Promise.all([refreshOptionChain(), computeCurrentPayoff(), refreshOITrend()]);
}

function switchOptionsSubTab(tabName) {
  ['chain', 'oitrend'].forEach((t) => {
    const p = document.getElementById(`opt-panel-${t}`);
    const b = document.getElementById(`opt-subtab-${t}`);
    if (p) p.classList.add('hidden');
    if (b) b.className = 'subtab-inactive px-3 py-2.5 text-xs font-medium transition';
  });
  const ap = document.getElementById(`opt-panel-${tabName}`);
  const ab = document.getElementById(`opt-subtab-${tabName}`);
  if (ap) ap.classList.remove('hidden');
  if (ab) ab.className = 'subtab-active px-3 py-2.5 text-xs font-semibold transition';
  if (tabName === 'oitrend') {
    refreshOITrend();
  }
}

function onPayoffWhatIfChange() {
  const days = parseFloat((document.getElementById('opt-slider-days') && document.getElementById('opt-slider-days').value) || '0');
  const iv = parseFloat((document.getElementById('opt-slider-iv') && document.getElementById('opt-slider-iv').value) || '0');
  const spot = parseFloat((document.getElementById('opt-slider-spot') && document.getElementById('opt-slider-spot').value) || '0');

  const dEl = document.getElementById('opt-days-val');
  const ivEl = document.getElementById('opt-iv-val');
  const spEl = document.getElementById('opt-spot-val');
  if (dEl) dEl.textContent = `T+${days.toFixed(1)}d`;
  if (ivEl) ivEl.textContent = `${iv >= 0 ? '+' : ''}${iv.toFixed(1)}%`;
  if (spEl) spEl.textContent = `${spot >= 0 ? '+' : ''}${spot.toFixed(1)}%`;
  computeCurrentPayoff();
}

function resetPayoffWhatIf() {
  const sD = document.getElementById('opt-slider-days');
  const sI = document.getElementById('opt-slider-iv');
  const sS = document.getElementById('opt-slider-spot');
  if (sD) sD.value = '0';
  if (sI) sI.value = '0';
  if (sS) sS.value = '0';
  onPayoffWhatIfChange();
}

async function refreshOptionChain() {
  const underlying = (document.getElementById('opt-underlying') && document.getElementById('opt-underlying').value) || 'NIFTY 50';
  if (typeof refreshMarketRegime === 'function') refreshMarketRegime(underlying);
  try {
    const res = await fetch(`/api/v1/options/chain?underlying=${encodeURIComponent(underlying)}&strikes_each_side=10`);
    if (!res.ok) return;
    const data = await res.json();

    const srcBadge = document.getElementById('opt-source-badge');
    if (srcBadge) {
      srcBadge.textContent = data.source === 'upstox' ? 'UPSTOX LIVE' : 'SIMULATED';
      srcBadge.className = data.source === 'upstox'
        ? 'text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-400'
        : 'text-[10px] font-mono px-2 py-0.5 rounded bg-white/[0.06] text-slate-300';
    }
    document.getElementById('opt-spot').textContent = Number(data.spot_price).toLocaleString('en-IN', { minimumFractionDigits: 2 });
    document.getElementById('opt-expiry').textContent = data.expiry_label;
    document.getElementById('opt-max-pain').textContent = Number(data.max_pain_strike).toLocaleString('en-IN');
    document.getElementById('opt-call-wall').textContent = Number(data.call_resistance_strike).toLocaleString('en-IN');
    document.getElementById('opt-put-wall').textContent = Number(data.put_support_strike).toLocaleString('en-IN');
    document.getElementById('opt-straddle').textContent = `₹${Number(data.atm_straddle_premium).toLocaleString('en-IN')}`;
    document.getElementById('opt-range').textContent = `${Math.round(data.expected_range_low)} – ${Math.round(data.expected_range_high)}`;
    document.getElementById('opt-pcr').textContent = Number(data.pcr).toFixed(2);
    const sentEl = document.getElementById('opt-sentiment');
    sentEl.textContent = data.sentiment;
    sentEl.className = `text-[10px] font-mono font-semibold ${data.sentiment === 'BULLISH' ? 'text-emerald-400' : data.sentiment === 'BEARISH' ? 'text-rose-400' : 'text-slate-400'}`;

    renderOptionChainTable(data.strikes || [], data.spot_price);
  } catch (e) {}
}

function addCustomOptionLeg(optionType, action, strike, premium) {
  window.TS.currentPayoffPreset = 'CUSTOM';
  const lots = Math.max(1, parseInt((document.getElementById('opt-lots') && document.getElementById('opt-lots').value) || '1', 10));
  window.TS.customPayoffLegs.push({
    option_type: optionType,
    action,
    strike,
    lots,
    premium,
  });
  showToast(`Added ${action} ${strike} ${optionType} to custom Payoff basket`, 'info', 2200);
  computeCurrentPayoff();
}

function clearCustomPayoffLegs() {
  window.TS.customPayoffLegs = [];
  loadPayoffPreset('IRON_CONDOR');
}

function renderOptionChainTable(strikes, spot) {
  const tbody = document.getElementById('option-chain-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!strikes.length) return;

  const maxOi = Math.max(1, ...strikes.map((s) => Math.max(s.call.oi || 0, s.put.oi || 0)));

  strikes.forEach((row) => {
    const tr = document.createElement('tr');
    const isItmCall = row.strike < spot;
    const isItmPut = row.strike > spot;
    tr.className = row.is_atm
      ? 'bg-blue-500/10 border-y border-blue-500/35'
      : 'hover:bg-white/[0.025] group';

    // CE OI Bar
    const ceOiTd = document.createElement('td');
    ceOiTd.className = `px-2.5 py-1.5 text-right relative ${isItmCall ? 'itm-call' : ''}`;
    const ceBar = document.createElement('div');
    ceBar.className = 'absolute inset-y-1 right-0 bg-rose-500/18 rounded-l';
    ceBar.style.width = `${Math.min(100, Math.round((row.call.oi / maxOi) * 100))}%`;
    const ceTxt = document.createElement('span');
    ceTxt.className = 'relative z-10 text-slate-300';
    ceTxt.textContent = `${(row.call.oi / 100000).toFixed(1)}L`;
    ceOiTd.append(ceBar, ceTxt);

    const ceIvTd = document.createElement('td');
    ceIvTd.className = `px-2 py-1.5 text-right text-slate-400 ${isItmCall ? 'itm-call' : ''}`;
    ceIvTd.textContent = `${row.call.iv}%`;

    const ceDeltaTd = document.createElement('td');
    ceDeltaTd.className = `px-2 py-1.5 text-right text-slate-400 ${isItmCall ? 'itm-call' : ''}`;
    ceDeltaTd.textContent = Number(row.call.delta).toFixed(2);

    // CE LTP + Hover +B/+S quick leg buttons
    const ceLtpTd = document.createElement('td');
    ceLtpTd.className = `px-2.5 py-1.5 text-right ${isItmCall ? 'itm-call' : ''}`;
    const ceWrap = document.createElement('div');
    ceWrap.className = 'flex items-center justify-end gap-1.5';
    const ceBtns = document.createElement('span');
    ceBtns.className = 'opacity-0 group-hover:opacity-100 inline-flex gap-1 transition-opacity';
    const ceB = document.createElement('button');
    ceB.type = 'button';
    ceB.className = 'px-1 py-0.5 rounded text-[9px] font-bold bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/40';
    ceB.textContent = 'B';
    ceB.title = `Buy ${row.strike} CE`;
    ceB.onclick = () => addCustomOptionLeg('CE', 'BUY', row.strike, row.call.ltp);
    const ceS = document.createElement('button');
    ceS.type = 'button';
    ceS.className = 'px-1 py-0.5 rounded text-[9px] font-bold bg-rose-500/20 text-rose-300 hover:bg-rose-500/40';
    ceS.textContent = 'S';
    ceS.title = `Sell ${row.strike} CE`;
    ceS.onclick = () => addCustomOptionLeg('CE', 'SELL', row.strike, row.call.ltp);
    ceBtns.append(ceB, ceS);
    const cePrice = document.createElement('span');
    cePrice.className = 'font-semibold text-emerald-300';
    cePrice.textContent = Number(row.call.ltp).toFixed(1);
    ceWrap.append(ceBtns, cePrice);
    ceLtpTd.appendChild(ceWrap);

    // Center Strike cell
    const strikeTd = document.createElement('td');
    strikeTd.className = 'px-3 py-1.5 text-center bg-white/[0.03] font-bold text-white';
    const sVal = document.createElement('div');
    sVal.textContent = String(Math.round(row.strike));
    strikeTd.appendChild(sVal);
    const tags = [];
    if (row.is_atm) tags.push({ t: 'ATM', c: 'bg-blue-500/25 text-blue-300' });
    if (row.is_max_pain) tags.push({ t: 'MP', c: 'bg-amber-500/25 text-amber-300' });
    if (row.is_call_wall) tags.push({ t: 'RES', c: 'bg-rose-500/25 text-rose-300' });
    if (row.is_put_wall) tags.push({ t: 'SUP', c: 'bg-emerald-500/25 text-emerald-300' });
    if (tags.length) {
      const trw = document.createElement('div');
      trw.className = 'flex justify-center gap-1 mt-0.5';
      tags.forEach((tg) => {
        const sp = document.createElement('span');
        sp.className = `px-1 rounded text-[9px] font-semibold ${tg.c}`;
        sp.textContent = tg.t;
        trw.appendChild(sp);
      });
      strikeTd.appendChild(trw);
    }

    // PE LTP + Hover +B/+S
    const peLtpTd = document.createElement('td');
    peLtpTd.className = `px-2.5 py-1.5 text-left ${isItmPut ? 'itm-put' : ''}`;
    const peWrap = document.createElement('div');
    peWrap.className = 'flex items-center justify-start gap-1.5';
    const pePrice = document.createElement('span');
    pePrice.className = 'font-semibold text-rose-300';
    pePrice.textContent = Number(row.put.ltp).toFixed(1);
    const peBtns = document.createElement('span');
    peBtns.className = 'opacity-0 group-hover:opacity-100 inline-flex gap-1 transition-opacity';
    const peB = document.createElement('button');
    peB.type = 'button';
    peB.className = 'px-1 py-0.5 rounded text-[9px] font-bold bg-emerald-500/20 text-emerald-300 hover:bg-emerald-500/40';
    peB.textContent = 'B';
    peB.title = `Buy ${row.strike} PE`;
    peB.onclick = () => addCustomOptionLeg('PE', 'BUY', row.strike, row.put.ltp);
    const peS = document.createElement('button');
    peS.type = 'button';
    peS.className = 'px-1 py-0.5 rounded text-[9px] font-bold bg-rose-500/20 text-rose-300 hover:bg-rose-500/40';
    peS.textContent = 'S';
    peS.title = `Sell ${row.strike} PE`;
    peS.onclick = () => addCustomOptionLeg('PE', 'SELL', row.strike, row.put.ltp);
    peBtns.append(peB, peS);
    peWrap.append(pePrice, peBtns);
    peLtpTd.appendChild(peWrap);

    const peDeltaTd = document.createElement('td');
    peDeltaTd.className = `px-2 py-1.5 text-left text-slate-400 ${isItmPut ? 'itm-put' : ''}`;
    peDeltaTd.textContent = Number(row.put.delta).toFixed(2);

    const peIvTd = document.createElement('td');
    peIvTd.className = `px-2 py-1.5 text-left text-slate-400 ${isItmPut ? 'itm-put' : ''}`;
    peIvTd.textContent = `${row.put.iv}%`;

    // PE OI Bar
    const peOiTd = document.createElement('td');
    peOiTd.className = `px-2.5 py-1.5 text-left relative ${isItmPut ? 'itm-put' : ''}`;
    const peBar = document.createElement('div');
    peBar.className = 'absolute inset-y-1 left-0 bg-emerald-500/18 rounded-r';
    peBar.style.width = `${Math.min(100, Math.round((row.put.oi / maxOi) * 100))}%`;
    const peTxt = document.createElement('span');
    peTxt.className = 'relative z-10 text-slate-300';
    peTxt.textContent = `${(row.put.oi / 100000).toFixed(1)}L`;
    peOiTd.append(peBar, peTxt);

    tr.append(ceOiTd, ceIvTd, ceDeltaTd, ceLtpTd, strikeTd, peLtpTd, peDeltaTd, peIvTd, peOiTd);
    tbody.appendChild(tr);
  });
}

function loadPayoffPreset(preset) {
  window.TS.currentPayoffPreset = preset || 'IRON_CONDOR';
  window.TS.customPayoffLegs = [];
  computeCurrentPayoff();
}

async function computeCurrentPayoff() {
  const underlying = (document.getElementById('opt-underlying') && document.getElementById('opt-underlying').value) || 'NIFTY 50';
  const lots = Math.max(1, parseInt((document.getElementById('opt-lots') && document.getElementById('opt-lots').value) || '1', 10));
  const days_forward = parseFloat((document.getElementById('opt-slider-days') && document.getElementById('opt-slider-days').value) || '0');
  const iv_shift_pct = parseFloat((document.getElementById('opt-slider-iv') && document.getElementById('opt-slider-iv').value) || '0');
  const spot_shift_pct = parseFloat((document.getElementById('opt-slider-spot') && document.getElementById('opt-slider-spot').value) || '0');

  const payload = window.TS.currentPayoffPreset === 'CUSTOM' && window.TS.customPayoffLegs.length
    ? { underlying, preset: 'CUSTOM', lots, legs: window.TS.customPayoffLegs, days_forward, iv_shift_pct, spot_shift_pct }
    : { underlying, preset: window.TS.currentPayoffPreset, lots, days_forward, iv_shift_pct, spot_shift_pct };

  try {
    const res = await fetch('/api/v1/options/payoff', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return;
    const data = await res.json();

    document.getElementById('payoff-strategy-title').textContent = `${data.strategy_name} · ${data.underlying} (${data.days_to_expiry}d DTE)`;
    document.getElementById('payoff-max-profit').textContent = data.max_profit_label;
    document.getElementById('payoff-max-loss').textContent = data.max_loss_label;
    document.getElementById('payoff-breakevens').textContent = (data.breakevens && data.breakevens.length) ? data.breakevens.join(' / ') : 'N/A';
    document.getElementById('payoff-pop').textContent = `${data.probability_of_profit_pct}%`;
    document.getElementById('payoff-margin').textContent = `₹${Math.round(data.estimated_margin_inr).toLocaleString('en-IN')}`;
    document.getElementById('payoff-greeks').textContent = `Δ ${data.net_delta} · Θ ${data.net_theta}/d · Γ ${data.net_gamma} · ν ${data.net_vega}`;

    const simMtmEl = document.getElementById('payoff-sim-mtm');
    if (simMtmEl) {
      const m = Number(data.simulated_mtm_pnl || 0);
      simMtmEl.textContent = `${fmtInr(m, true)} @ ₹${Number(data.simulated_spot || data.spot_price).toLocaleString('en-IN')}`;
      simMtmEl.className = `font-mono font-semibold text-xs ${m >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    }

    const daysSlider = document.getElementById('opt-slider-days');
    if (daysSlider && data.days_to_expiry) {
      daysSlider.max = String(Math.max(1, Number(data.days_to_expiry)));
    }

    const legsEl = document.getElementById('payoff-legs-list');
    legsEl.innerHTML = '';
    (data.legs || []).forEach((leg) => {
      const pill = document.createElement('span');
      pill.className = leg.action === 'SELL'
        ? 'px-2 py-1 rounded-md bg-rose-500/12 text-rose-300 border border-rose-500/25'
        : 'px-2 py-1 rounded-md bg-emerald-500/12 text-emerald-300 border border-emerald-500/25';
      pill.textContent = `${leg.action} ${leg.lots}L ${leg.symbol} @ ₹${leg.premium}`;
      legsEl.appendChild(pill);
    });
    if (window.TS.customPayoffLegs.length) {
      const clr = document.createElement('button');
      clr.type = 'button';
      clr.className = 'px-2 py-1 rounded-md text-[10px] text-slate-400 hover:text-white border border-white/10';
      clr.textContent = 'Clear Custom';
      clr.onclick = clearCustomPayoffLegs;
      legsEl.appendChild(clr);
    }

    renderPayoffChart(data.payoff_curve || [], data.days_forward || 0);
  } catch (e) {}
}

function renderPayoffChart(curve, daysForward = 0) {
  const canvas = document.getElementById('payoffChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (payoffChartInstance) payoffChartInstance.destroy();

  const hasTarget = curve.some((p) => p.target_pnl !== null && p.target_pnl !== undefined);
  const datasets = [{
    label: 'Expiry P&L',
    data: curve.map((p) => p.pnl),
    borderWidth: 2,
    pointRadius: 0,
    tension: 0.1,
    fill: { target: 'origin', above: 'rgba(34, 197, 94, 0.16)', below: 'rgba(239, 68, 68, 0.16)' },
    segment: {
      borderColor: (c) => (c.p0.parsed.y >= 0 && c.p1.parsed.y >= 0 ? '#22c55e' : '#ef4444'),
    },
  }];

  if (hasTarget) {
    datasets.push({
      label: `T+${Number(daysForward).toFixed(1)}d What-If P&L`,
      data: curve.map((p) => p.target_pnl),
      borderColor: '#38bdf8',
      borderWidth: 1.75,
      borderDash: [5, 3],
      pointRadius: 0,
      tension: 0.25,
      fill: false,
    });
  }

  payoffChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: curve.map((p) => Math.round(p.spot)),
      datasets,
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: {
          display: true,
          labels: { color: '#94a3b8', boxWidth: 12, font: { size: 10, family: 'JetBrains Mono' } },
        },
        tooltip: {
          backgroundColor: '#10131a',
          borderColor: 'rgba(255,255,255,0.12)',
          borderWidth: 1,
          callbacks: {
            title: (items) => `Spot: ${items[0].label}`,
            label: (c) => ` ${c.dataset.label}: ${fmtInr(c.parsed.y, true)}`,
          },
        },
      },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { color: '#64748b', maxTicksLimit: 9, font: { size: 10, family: 'JetBrains Mono' } } },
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

/* ==================== INTRADAY OI & PCR TREND TRACKER (Phase P11) ==================== */
async function refreshOITrend() {
  const underlying = (document.getElementById('opt-underlying') && document.getElementById('opt-underlying').value) || 'NIFTY 50';
  try {
    const res = await fetch(`/api/v1/options/oi-trend?underlying=${encodeURIComponent(underlying)}&limit=36`);
    if (!res.ok) return;
    const data = await res.json();

    const sigEl = document.getElementById('oi-dominant-signal');
    if (sigEl) {
      sigEl.textContent = String(data.dominant_signal || 'RANGEBOUND_WRITING').replace(/_/g, ' ');
      sigEl.className = data.dominant_signal === 'BULLISH_PUT_WRITING' || data.dominant_signal === 'SHORT_COVERING_RALLY'
        ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'
        : data.dominant_signal === 'BEARISH_CALL_WRITING'
          ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/30'
          : 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-white/[0.06] text-slate-300 border border-white/10';
    }

    const pcrDeltaEl = document.getElementById('oi-pcr-delta');
    if (pcrDeltaEl) {
      const d = Number(data.pcr_delta || 0);
      pcrDeltaEl.textContent = `PCR ${Number(data.current_pcr).toFixed(2)} (${d >= 0 ? '+' : ''}${d.toFixed(2)}) · CE Δ ${(data.ce_oi_delta / 100000).toFixed(1)}L · PE Δ ${(data.pe_oi_delta / 100000).toFixed(1)}L`;
    }

    renderOITrendChart(data.snapshots || []);
    renderStrikeBuildupTable(data.strike_buildups || []);
  } catch (e) {}
}

async function captureOISnapshotNow() {
  const underlying = (document.getElementById('opt-underlying') && document.getElementById('opt-underlying').value) || 'NIFTY 50';
  const res = await fetch(`/api/v1/options/oi-snapshot?underlying=${encodeURIComponent(underlying)}`, { method: 'POST' });
  if (res.ok) {
    showToast(`Captured live OI & PCR snapshot for ${underlying}`, 'success', 2200);
    await refreshOITrend();
  }
}

function renderOITrendChart(snaps) {
  const canvas = document.getElementById('oiTrendChart');
  if (!canvas || !snaps.length) return;
  const ctx = canvas.getContext('2d');
  if (oiTrendChartInstance) oiTrendChartInstance.destroy();

  oiTrendChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: snaps.map((s) => s.time_label),
      datasets: [
        {
          label: 'Put OI (Lakhs)',
          data: snaps.map((s) => Number((s.total_pe_oi / 100000).toFixed(1))),
          borderColor: '#22c55e',
          backgroundColor: 'rgba(34, 197, 94, 0.1)',
          borderWidth: 2,
          tension: 0.25,
          yAxisID: 'y',
        },
        {
          label: 'Call OI (Lakhs)',
          data: snaps.map((s) => Number((s.total_ce_oi / 100000).toFixed(1))),
          borderColor: '#ef4444',
          backgroundColor: 'rgba(239, 68, 68, 0.1)',
          borderWidth: 2,
          tension: 0.25,
          yAxisID: 'y',
        },
        {
          label: 'PCR',
          data: snaps.map((s) => s.pcr),
          borderColor: '#38bdf8',
          borderDash: [4, 3],
          borderWidth: 1.8,
          tension: 0.25,
          yAxisID: 'y1',
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { labels: { color: '#94a3b8', boxWidth: 12, font: { size: 10, family: 'JetBrains Mono' } } },
      },
      scales: {
        x: { grid: { color: 'rgba(255,255,255,0.035)' }, ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' } } },
        y: {
          position: 'left',
          grid: { color: 'rgba(255,255,255,0.045)' },
          ticks: { color: '#94a3b8', font: { size: 10, family: 'JetBrains Mono' }, callback: (v) => `${v}L` },
        },
        y1: {
          position: 'right',
          grid: { drawOnChartArea: false },
          ticks: { color: '#38bdf8', font: { size: 10, family: 'JetBrains Mono' } },
        },
      },
    },
  });
}

function renderStrikeBuildupTable(items) {
  const tbody = document.getElementById('oi-buildup-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  items.forEach((it) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const bCls = it.buildup === 'LONG_BUILDUP'
      ? 'text-emerald-400'
      : it.buildup === 'SHORT_BUILDUP'
        ? 'text-rose-400'
        : it.buildup === 'SHORT_COVERING'
          ? 'text-cyan-300'
          : 'text-amber-300';
    const cells = [
      { text: `${Math.round(it.strike)} ${it.option_type}`, cls: 'px-2.5 py-1.5 text-white font-semibold' },
      { text: `₹${Number(it.ltp).toFixed(1)}`, cls: 'px-2.5 py-1.5 text-right text-slate-300' },
      { text: `${(it.oi / 100000).toFixed(1)}L`, cls: 'px-2.5 py-1.5 text-right text-slate-300' },
      { text: `${it.oi_change >= 0 ? '+' : ''}${(it.oi_change / 100000).toFixed(2)}L`, cls: `px-2.5 py-1.5 text-right ${it.oi_change >= 0 ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: it.buildup.replace(/_/g, ' '), cls: `px-2.5 py-1.5 text-right text-[10px] font-semibold ${bCls}` },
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

async function deployOptionsToPaper() {
  const underlying = (document.getElementById('opt-underlying') && document.getElementById('opt-underlying').value) || 'NIFTY 50';
  const lots = Math.max(1, parseInt((document.getElementById('opt-lots') && document.getElementById('opt-lots').value) || '1', 10));
  const payload = window.TS.currentPayoffPreset === 'CUSTOM' && window.TS.customPayoffLegs.length
    ? { underlying, preset: 'CUSTOM', lots, legs: window.TS.customPayoffLegs }
    : { underlying, preset: window.TS.currentPayoffPreset, lots };

  try {
    const res = await fetch('/api/v1/paper/options/deploy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Options deployment failed', 'error');
      return;
    }
    showToast(data.message, 'success', 4500);
    if (typeof refreshPaperPortfolio === 'function') await refreshPaperPortfolio();
  } catch (err) {
    showToast(`Deploy error: ${err}`, 'error');
  }
}
