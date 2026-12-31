/* TradeSense AI — Personal Price/Indicator/OI Alerts Drawer & Volatility Regime Meter (Phase P9) */

const ALERT_METRICS_BY_KIND = {
  PRICE: [
    { value: 'LTP', label: 'Last Traded Price (₹)', placeholder: 'e.g. 24300' },
  ],
  INDICATOR: [
    { value: 'RSI_14', label: 'RSI (14)', placeholder: 'e.g. 30 or 70' },
    { value: 'VWAP_DIFF_PCT', label: 'Distance from VWAP (%)', placeholder: 'e.g. 0.0 (cross VWAP)' },
    { value: 'SUPERTREND_DIR', label: 'SuperTrend Bias (+1 Bull / -1 Bear)', placeholder: '1 or -1' },
  ],
  OPTIONS: [
    { value: 'PCR', label: 'Option Chain PCR', placeholder: 'e.g. 0.80 or 1.25' },
    { value: 'ATM_IV', label: 'ATM Implied Volatility (%)', placeholder: 'e.g. 16.0' },
  ],
};

function openAlertsDrawer() {
  const drawer = document.getElementById('alerts-drawer');
  if (!drawer) return;
  drawer.classList.remove('hidden');
  onAlertKindChange();
  refreshAlertsList();
  updateAlertSoundLabel();
}

function closeAlertsDrawer() {
  const drawer = document.getElementById('alerts-drawer');
  if (drawer) drawer.classList.add('hidden');
}

function onAlertKindChange() {
  const kindSel = document.getElementById('alert-kind-select');
  const metricSel = document.getElementById('alert-metric-select');
  const thrInput = document.getElementById('alert-threshold-input');
  if (!kindSel || !metricSel) return;

  const kind = kindSel.value || 'PRICE';
  const list = ALERT_METRICS_BY_KIND[kind] || ALERT_METRICS_BY_KIND.PRICE;
  const prev = metricSel.value;
  metricSel.innerHTML = '';
  list.forEach((m) => {
    const opt = document.createElement('option');
    opt.value = m.value;
    opt.textContent = m.label;
    metricSel.appendChild(opt);
  });
  if (list.some((m) => m.value === prev)) {
    metricSel.value = prev;
  }
  const active = list.find((m) => m.value === metricSel.value) || list[0];
  if (thrInput && active) {
    thrInput.placeholder = active.placeholder;
    if (kind === 'PRICE' && !thrInput.value) {
      const sym = (document.getElementById('alert-symbol-select') && document.getElementById('alert-symbol-select').value) || 'NIFTY 50';
      const ltp = window.TS.liveMarketPrices[sym];
      if (ltp) thrInput.placeholder = `Live ~${Number(ltp).toFixed(1)}`;
    }
  }
}

function playAlertChime() {
  if (localStorage.getItem('ts_alerts_muted') === '1') return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.setValueAtTime(880, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(1174.66, ctx.currentTime + 0.14);
    gain.gain.setValueAtTime(0.08, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.36);
  } catch (e) {}
}

function updateAlertSoundLabel() {
  const lbl = document.getElementById('btn-alerts-sound-label');
  if (!lbl) return;
  lbl.textContent = localStorage.getItem('ts_alerts_muted') === '1' ? 'Chime: Off' : 'Chime: On';
}

function toggleAlertSound() {
  const muted = localStorage.getItem('ts_alerts_muted') === '1';
  localStorage.setItem('ts_alerts_muted', muted ? '0' : '1');
  updateAlertSoundLabel();
  if (muted) playAlertChime();
}

function handleIncomingPriceAlert(event) {
  if (!event) return;
  playAlertChime();
  showToast(`Alert Triggered: ${event.message}`, 'warning', 6000);
  refreshAlertsList();
}

async function refreshAlertsList() {
  try {
    const res = await fetch('/api/v1/alerts');
    if (!res.ok) return;
    const data = await res.json();

    const badge = document.getElementById('alerts-active-badge');
    if (badge) {
      badge.textContent = String(data.active_count || 0);
      badge.className = (data.active_count || 0) > 0
        ? 'px-1.5 py-0.2 rounded-full font-mono text-[10px] font-semibold bg-blue-500/20 text-blue-300'
        : 'px-1.5 py-0.2 rounded-full font-mono text-[10px] text-slate-500 bg-white/[0.05]';
    }

    renderAlertsList(data.alerts || []);
    renderRecentAlertEvents(data.recent_events || []);
  } catch (e) {}
}

function renderAlertsList(alerts) {
  const container = document.getElementById('alerts-list');
  if (!container) return;
  container.innerHTML = '';

  if (!alerts.length) {
    const empty = document.createElement('div');
    empty.className = 'py-6 text-center text-xs text-slate-500';
    empty.textContent = 'No personal alerts created yet. Add a Price, RSI, VWAP, or PCR trigger above.';
    container.appendChild(empty);
    return;
  }

  const opMap = { GTE: '≥', LTE: '≤', CROSS_ABOVE: '↗', CROSS_BELOW: '↘' };
  alerts.forEach((a) => {
    const card = document.createElement('div');
    card.className = 'p-3 rounded-lg bg-[#0c0f16] border border-white/[0.07] space-y-1.5';

    const top = document.createElement('div');
    top.className = 'flex items-center justify-between gap-2';

    const left = document.createElement('div');
    left.className = 'flex items-center gap-1.5 min-w-0';
    const stCls = a.status === 'ACTIVE'
      ? 'bg-emerald-500/15 text-emerald-400'
      : a.status === 'TRIGGERED'
        ? 'bg-amber-500/20 text-amber-300'
        : 'bg-white/[0.06] text-slate-400';
    const stBadge = document.createElement('span');
    stBadge.className = `px-1.5 py-0.5 rounded font-mono text-[9px] font-semibold ${stCls}`;
    stBadge.textContent = a.status;

    const title = document.createElement('span');
    title.className = 'text-xs font-mono font-semibold text-white truncate';
    title.textContent = `${a.symbol} ${a.metric} ${opMap[a.operator] || a.operator} ${a.threshold}`;
    left.append(stBadge, title);

    const actions = document.createElement('div');
    actions.className = 'flex items-center gap-1 flex-shrink-0';
    const toggleBtn = document.createElement('button');
    toggleBtn.type = 'button';
    toggleBtn.className = 'px-2 py-0.5 rounded text-[10px] bg-white/[0.05] hover:bg-white/[0.1] text-slate-300 transition';
    if (a.status === 'ACTIVE') {
      toggleBtn.textContent = 'Pause';
      toggleBtn.onclick = () => updatePriceAlertStatus(a.alert_id, 'PAUSED');
    } else {
      toggleBtn.textContent = 'Re-arm';
      toggleBtn.onclick = () => updatePriceAlertStatus(a.alert_id, 'ACTIVE');
    }
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'px-1.5 py-0.5 rounded text-[10px] text-slate-500 hover:text-rose-400 transition';
    delBtn.textContent = '✕';
    delBtn.title = 'Delete alert';
    delBtn.onclick = () => deletePriceAlert(a.alert_id);
    actions.append(toggleBtn, delBtn);

    top.append(left, actions);
    card.appendChild(top);

    const meta = document.createElement('div');
    meta.className = 'text-[10px] font-mono text-slate-500 flex items-center justify-between gap-2';
    const metaLeft = document.createElement('span');
    metaLeft.textContent = `${a.alert_kind} · ${a.repeating ? 'Repeating' : 'One-shot'}${a.trigger_count ? ` · Fired ${a.trigger_count}x` : ''}`;
    meta.appendChild(metaLeft);
    if (a.note) {
      const noteEl = document.createElement('span');
      noteEl.className = 'text-slate-400 truncate max-w-[160px]';
      noteEl.textContent = a.note;
      meta.appendChild(noteEl);
    }
    card.appendChild(meta);
    container.appendChild(card);
  });
}

function renderRecentAlertEvents(events) {
  const wrap = document.getElementById('alerts-recent-events');
  if (!wrap) return;
  wrap.innerHTML = '';
  if (!events.length) {
    const empty = document.createElement('div');
    empty.className = 'text-[11px] text-slate-500';
    empty.textContent = 'No alerts triggered in this session yet.';
    wrap.appendChild(empty);
    return;
  }
  events.slice(0, 8).forEach((ev) => {
    const row = document.createElement('div');
    row.className = 'px-2.5 py-1.5 rounded bg-amber-500/[0.07] border border-amber-500/20 text-[11px] text-amber-200 flex items-center justify-between gap-2';
    const msg = document.createElement('span');
    msg.className = 'truncate';
    msg.textContent = ev.message;
    const ts = document.createElement('span');
    ts.className = 'font-mono text-[10px] text-slate-400 flex-shrink-0';
    ts.textContent = String(ev.triggered_at || '').slice(11, 19);
    row.append(msg, ts);
    wrap.appendChild(row);
  });
}

async function createPriceAlert(e) {
  e.preventDefault();
  const threshold = parseFloat(document.getElementById('alert-threshold-input').value);
  if (Number.isNaN(threshold)) {
    showToast('Enter a valid numeric threshold', 'warning');
    return;
  }
  const payload = {
    symbol: document.getElementById('alert-symbol-select').value,
    alert_kind: document.getElementById('alert-kind-select').value,
    metric: document.getElementById('alert-metric-select').value,
    operator: document.getElementById('alert-operator-select').value,
    threshold,
    note: (document.getElementById('alert-note-input').value || '').trim() || null,
    repeating: Boolean(document.getElementById('alert-repeating-checkbox') && document.getElementById('alert-repeating-checkbox').checked),
  };

  try {
    const res = await fetch('/api/v1/alerts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Could not create alert', 'error');
      return;
    }
    document.getElementById('alert-threshold-input').value = '';
    document.getElementById('alert-note-input').value = '';
    showToast(`Alert armed: ${data.symbol} ${data.metric} ${data.operator} ${data.threshold}`, 'success');
    await refreshAlertsList();
  } catch (err) {
    showToast(`Alert error: ${err}`, 'error');
  }
}

async function updatePriceAlertStatus(alertId, status) {
  const res = await fetch(`/api/v1/alerts/${encodeURIComponent(alertId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  });
  if (res.ok) {
    showToast(status === 'ACTIVE' ? 'Alert re-armed' : 'Alert paused', 'info', 1800);
    await refreshAlertsList();
  }
}

async function deletePriceAlert(alertId) {
  const res = await fetch(`/api/v1/alerts/${encodeURIComponent(alertId)}`, { method: 'DELETE' });
  if (res.ok) {
    showToast('Alert deleted', 'info', 1800);
    await refreshAlertsList();
  }
}

/* ==================== MARKET VOLATILITY & REGIME CLASSIFIER ==================== */
async function refreshMarketRegime(symbolOverride) {
  const chartSym = document.getElementById('chart-symbol-select');
  const sym = symbolOverride || (chartSym && chartSym.value) || 'NIFTY 50';
  try {
    const res = await fetch(`/api/v1/stream/regime?symbol=${encodeURIComponent(sym)}`);
    if (!res.ok) return;
    const data = await res.json();

    const styles = {
      TRENDING_BULL: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30',
      TRENDING_BEAR: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/30',
      RANGEBOUND_LOW_IV: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-blue-500/15 text-blue-300 border border-blue-500/30',
      HIGH_VOL_CHOP: 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/30',
    };

    const pillCls = styles[data.regime] || styles.RANGEBOUND_LOW_IV;
    const labelText = `${data.regime_label.toUpperCase()} (${data.confidence_pct}%)`;

    const paperPill = document.getElementById('regime-pill-paper');
    if (paperPill) {
      paperPill.className = pillCls;
      paperPill.textContent = labelText;
    }
    const optPill = document.getElementById('regime-pill-options');
    if (optPill) {
      optPill.className = pillCls;
      optPill.textContent = `${data.regime_label} · IVR ${data.iv_rank_pct}%`;
    }
    const metricsEl = document.getElementById('regime-metrics-paper');
    if (metricsEl) {
      metricsEl.textContent = `${data.symbol} · ATR ${data.atr_pct}% · IV ${data.atm_iv}% (IVR ${data.iv_rank_pct}%) · VWAP ${data.vwap_position} · ST ${data.supertrend_bias}`;
    }
    const playEl = document.getElementById('regime-playbook-paper');
    if (playEl) {
      playEl.textContent = data.recommended_playbook;
    }
  } catch (e) {}
}
