/* TradeSense AI — Sensibull-Style Option Chain, OI Walls & Multi-Leg Payoff Studio (Phase U3) */

let payoffChartInstance = null;

async function refreshOptionChainAndPayoff() {
  await Promise.all([refreshOptionChain(), computeCurrentPayoff()]);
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
  const payload = window.TS.currentPayoffPreset === 'CUSTOM' && window.TS.customPayoffLegs.length
    ? { underlying, preset: 'CUSTOM', lots, legs: window.TS.customPayoffLegs }
    : { underlying, preset: window.TS.currentPayoffPreset, lots };

  try {
    const res = await fetch('/api/v1/options/payoff', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return;
    const data = await res.json();

    document.getElementById('payoff-strategy-title').textContent = `${data.strategy_name} · ${data.underlying}`;
    document.getElementById('payoff-max-profit').textContent = data.max_profit_label;
    document.getElementById('payoff-max-loss').textContent = data.max_loss_label;
    document.getElementById('payoff-breakevens').textContent = (data.breakevens && data.breakevens.length) ? data.breakevens.join(' / ') : 'N/A';
    document.getElementById('payoff-pop').textContent = `${data.probability_of_profit_pct}%`;
    document.getElementById('payoff-margin').textContent = `₹${Math.round(data.estimated_margin_inr).toLocaleString('en-IN')}`;
    document.getElementById('payoff-greeks').textContent = `Δ ${data.net_delta} · Θ ${data.net_theta}/d · Γ ${data.net_gamma} · ν ${data.net_vega}`;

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

    renderPayoffChart(data.payoff_curve || []);
  } catch (e) {}
}

function renderPayoffChart(curve) {
  const canvas = document.getElementById('payoffChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (payoffChartInstance) payoffChartInstance.destroy();

  payoffChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: curve.map((p) => Math.round(p.spot)),
      datasets: [{
        label: 'Expiry P&L',
        data: curve.map((p) => p.pnl),
        borderWidth: 2,
        pointRadius: 0,
        tension: 0.1,
        fill: { target: 'origin', above: 'rgba(34, 197, 94, 0.18)', below: 'rgba(239, 68, 68, 0.18)' },
        segment: {
          borderColor: (c) => (c.p0.parsed.y >= 0 && c.p1.parsed.y >= 0 ? '#22c55e' : '#ef4444'),
        },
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
          callbacks: {
            title: (items) => `Expiry Spot: ${items[0].label}`,
            label: (c) => ` P&L: ${fmtInr(c.parsed.y, true)}`,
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
