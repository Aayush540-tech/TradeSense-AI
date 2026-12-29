/* TradeSense AI — Risk Guardian, Slide-Over Trade Drawer, Session Analytics & AI Coach (Phase U4) */

let hourlyPnlChartInstance = null;

/* ==================== RISK SUB-TABS & SLIDE-OVER DRAWER ==================== */
function switchRiskSubTab(tabName) {
  ['journal', 'analytics', 'coach'].forEach((t) => {
    const p = document.getElementById(`risk-panel-${t}`);
    const b = document.getElementById(`risk-subtab-${t}`);
    if (p) p.classList.add('hidden');
    if (b) b.className = 'subtab-inactive px-3 py-2.5 text-xs font-medium transition';
  });
  const ap = document.getElementById(`risk-panel-${tabName}`);
  const ab = document.getElementById(`risk-subtab-${tabName}`);
  if (ap) ap.classList.remove('hidden');
  if (ab) ab.className = 'subtab-active px-3 py-2.5 text-xs font-semibold transition';

  if (tabName === 'analytics' || tabName === 'coach') {
    refreshAnalyticsOverview();
  }
}

function openLogTradeDrawer() {
  const drawer = document.getElementById('log-trade-drawer');
  if (drawer) {
    drawer.classList.remove('hidden');
    const sym = document.getElementById('order-symbol');
    if (sym) setTimeout(() => sym.focus(), 50);
  }
}

function closeLogTradeDrawer() {
  const drawer = document.getElementById('log-trade-drawer');
  if (drawer) drawer.classList.add('hidden');
}

function togglePortfolioSettings() {
  const form = document.getElementById('portfolio-settings-form');
  if (form) form.classList.toggle('hidden');
}

/* ==================== RISK SCORECARD & PORTFOLIO ==================== */
async function refreshScorecard() {
  try {
    const [scRes, portRes, tradesRes, histRes] = await Promise.all([
      fetch('/api/v1/risk/scorecard'),
      fetch('/api/v1/risk/portfolio'),
      fetch('/api/v1/risk/trades?limit=25'),
      fetch('/api/v1/risk/history?days=14'),
    ]);
    const sc = await scRes.json();
    const port = await portRes.json();
    const trades = tradesRes.ok ? await tradesRes.json() : [];
    const history = histRes.ok ? await histRes.json() : [];

    const score = Number(sc.discipline_score ?? 100);
    const scoreNum = document.getElementById('score-number');
    if (scoreNum) scoreNum.textContent = String(score);

    const circ = 326.73; // 2 * pi * 52
    const offset = circ - (score / 100) * circ;
    const circle = document.getElementById('score-circle');
    if (circle) {
      circle.style.strokeDashoffset = offset;
      let strokeColor = '#22c55e';
      if (sc.risk_level === 'MODERATE') strokeColor = '#f59e0b';
      else if (sc.risk_level === 'ELEVATED') strokeColor = '#f97316';
      else if (sc.risk_level === 'DANGEROUS') strokeColor = '#ef4444';
      circle.style.stroke = strokeColor;
    }

    const badge = document.getElementById('risk-badge');
    if (badge) {
      badge.textContent = sc.risk_level;
      if (sc.risk_level === 'SAFE') badge.className = 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400';
      else if (sc.risk_level === 'MODERATE') badge.className = 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-amber-500/15 text-amber-300';
      else if (sc.risk_level === 'ELEVATED') badge.className = 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-orange-500/15 text-orange-300';
      else badge.className = 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-rose-500/20 text-rose-300';
    }

    const streakEl = document.getElementById('metric-loss-streak');
    if (streakEl) {
      streakEl.textContent = String(sc.loss_streak || 0);
      streakEl.className = `text-base font-bold font-mono ${sc.loss_streak >= 3 ? 'text-rose-400' : 'text-white'}`;
    }
    const velEl = document.getElementById('metric-velocity');
    if (velEl) {
      velEl.textContent = `${sc.rapid_trades_30m_count || 0} / 5`;
      velEl.className = `text-base font-bold font-mono ${(sc.rapid_trades_30m_count || 0) >= 5 ? 'text-rose-400' : 'text-white'}`;
    }

    // Capital & Drawdown Shield
    const pnl = Number(port.realized_pnl_today || 0);
    const totalCap = Number(port.total_capital || 500000);
    const maxDD = Number(port.max_daily_drawdown_limit || 25000);
    const pnlEl = document.getElementById('val-pnl');
    if (pnlEl) {
      pnlEl.textContent = fmtInr(pnl, true);
      pnlEl.className = `text-2xl font-bold font-mono ${pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    }
    const capBadge = document.getElementById('val-capital-badge');
    if (capBadge) capBadge.textContent = `Capital ₹${totalCap.toLocaleString('en-IN')}`;
    const ddEl = document.getElementById('val-drawdown-limit');
    if (ddEl) ddEl.textContent = `-₹${maxDD.toLocaleString('en-IN')}`;
    const ddPct = totalCap > 0 ? ((maxDD / totalCap) * 100).toFixed(1) : '5.0';
    const ddNote = document.getElementById('val-drawdown-note');
    if (ddNote) ddNote.textContent = `Circuit breaker triggers at ${ddPct}% equity loss (-₹${maxDD.toLocaleString('en-IN')})`;

    const capInput = document.getElementById('settings-capital-input');
    const ddInput = document.getElementById('settings-drawdown-input');
    if (capInput && document.activeElement !== capInput) capInput.value = Math.round(totalCap);
    if (ddInput && document.activeElement !== ddInput) ddInput.value = Math.round(maxDD);

    const pnlBar = document.getElementById('pnl-bar');
    if (pnlBar) {
      const lossRatio = pnl < 0 ? Math.min(100, (Math.abs(pnl) / Math.max(1, maxDD)) * 100) : 0;
      pnlBar.style.width = pnl < 0 ? `${Math.max(4, lossRatio)}%` : '0%';
      pnlBar.className = lossRatio >= 80
        ? 'h-full rounded-full bg-rose-500 transition-all duration-500'
        : lossRatio >= 40
          ? 'h-full rounded-full bg-amber-500 transition-all duration-500'
          : 'h-full rounded-full bg-blue-500 transition-all duration-500';
    }

    // Actionable feedback list
    const fbList = document.getElementById('feedback-list');
    if (fbList) {
      fbList.innerHTML = '';
      (sc.actionable_feedback || []).forEach((item) => {
        const li = document.createElement('li');
        li.className = 'flex items-start gap-2 text-xs text-slate-300 leading-relaxed';
        const dot = document.createElement('span');
        dot.className = 'w-1.5 h-1.5 rounded-full bg-blue-400 mt-1.5 flex-shrink-0';
        const sp = document.createElement('span');
        sp.textContent = item;
        li.append(dot, sp);
        fbList.appendChild(li);
      });
    }

    renderTradeJournal(trades);
    renderDisciplineHistory(history);

    if (sc.active_cooldown && sc.cooldown_remaining_seconds > 0) {
      startCooldownTimer(sc.cooldown_remaining_seconds);
    }
  } catch (e) {}
}

function renderTradeJournal(trades) {
  const tbody = document.getElementById('trade-journal-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!trades || !trades.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6;
    td.className = 'px-3 py-8 text-center text-slate-500 font-sans text-xs';
    td.textContent = 'No trades recorded yet. Click "+ Log Trade" or close a paper position.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  trades.forEach((t) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const pnl = Number(t.pnl || 0);
    const cells = [
      { text: (t.timestamp || '').slice(0, 16).replace('T', ' '), cls: 'px-3 py-2 text-slate-400' },
      { text: t.symbol, cls: 'px-3 py-2 text-white font-semibold' },
      { text: t.transaction_type, cls: `px-3 py-2 font-semibold ${t.transaction_type === 'BUY' ? 'text-emerald-400' : 'text-rose-400'}` },
      { text: String(t.quantity), cls: 'px-3 py-2 text-right text-slate-300' },
      { text: `₹${Number(t.price).toLocaleString('en-IN')}`, cls: 'px-3 py-2 text-right text-slate-300' },
      { text: fmtInr(pnl, true), cls: `px-3 py-2 text-right font-semibold ${pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}` },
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

function renderDisciplineHistory(history) {
  const tbody = document.getElementById('discipline-history-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  if (!history || !history.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 4;
    td.className = 'px-3 py-6 text-center text-slate-500 font-sans text-xs';
    td.textContent = 'Daily score snapshots appear automatically as you log trades.';
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  history.forEach((h) => {
    const tr = document.createElement('tr');
    tr.className = 'hover:bg-white/[0.02]';
    const pnl = Number(h.realized_pnl || 0);
    const sCls = h.discipline_score >= 80 ? 'text-emerald-400' : h.discipline_score >= 55 ? 'text-amber-400' : 'text-rose-400';
    const cells = [
      { text: h.trade_date, cls: 'px-3 py-2 text-slate-300' },
      { text: `${h.discipline_score}/100`, cls: `px-3 py-2 font-semibold ${sCls}` },
      { text: String(h.total_trades), cls: 'px-3 py-2 text-right text-slate-400' },
      { text: fmtInr(pnl, true), cls: `px-3 py-2 text-right font-semibold ${pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}` },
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

/* ==================== LOG TRADE, SETTINGS & ALERTS ==================== */
async function submitManualTrade(e) {
  e.preventDefault();
  const qty = parseInt(document.getElementById('order-qty').value, 10);
  const price = parseFloat(document.getElementById('order-price').value);
  const capVal = parseFloat(document.getElementById('order-capital').value);
  const payload = {
    order_id: `man_${Date.now().toString(36)}`,
    symbol: document.getElementById('order-symbol').value.trim().toUpperCase(),
    transaction_type: document.getElementById('order-side').value,
    quantity: qty,
    price,
    capital_allocated: !isNaN(capVal) && capVal > 0 ? capVal : Math.max(1, qty * price),
    pnl: parseFloat(document.getElementById('order-pnl').value || '0'),
    timestamp: new Date().toISOString(),
  };

  try {
    const res = await fetch('/api/v1/risk/orders/record', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const alertObj = await res.json();
    if (!res.ok) {
      showToast(alertObj.detail || 'Could not log trade', 'error');
      return;
    }
    closeLogTradeDrawer();
    document.getElementById('order-pnl').value = '';
    if (alertObj && alertObj.alert_type) {
      showRiskAlert(alertObj);
      showToast(`Risk Alert: ${alertObj.alert_type.replace(/_/g, ' ')}`, 'warning', 4500);
    } else {
      showToast(`Logged ${payload.transaction_type} ${payload.symbol} to SQLite journal`, 'success');
    }
    await refreshScorecard();
    await refreshAnalyticsOverview();
  } catch (err) {
    showToast(`Log trade failed: ${err}`, 'error');
  }
}

async function savePortfolioSettings(e) {
  e.preventDefault();
  const total_capital = parseFloat(document.getElementById('settings-capital-input').value);
  const max_daily_drawdown_limit = parseFloat(document.getElementById('settings-drawdown-input').value);
  const btn = document.getElementById('btn-save-settings');
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/v1/risk/portfolio/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ total_capital, max_daily_drawdown_limit }),
    });
    if (!res.ok) {
      const err = await res.json();
      showToast(err.detail || 'Settings update failed', 'error');
      return;
    }
    showToast('Capital & daily drawdown shield updated', 'success');
    const form = document.getElementById('portfolio-settings-form');
    if (form) form.classList.add('hidden');
    await refreshScorecard();
  } catch (err) {
    showToast(`Settings error: ${err}`, 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function simulateRevengeTrading() {
  try {
    const res = await fetch('/api/v1/risk/simulate/revenge-trading', { method: 'POST' });
    const alertObj = await res.json();
    if (alertObj && alertObj.alert_type) {
      showRiskAlert(alertObj);
      showToast('Revenge-trading tilt simulation triggered', 'warning');
    }
    await refreshScorecard();
    await refreshAnalyticsOverview();
  } catch (err) {
    showToast(`Simulation error: ${err}`, 'error');
  }
}

async function resetRiskState() {
  const ok = await openCustomDialog({
    title: 'Reset Risk Guardian Session',
    message: 'Clear today\'s recorded journal trades, behavioral alerts, and cooldown timer?',
    mode: 'confirm',
    confirmLabel: 'Reset Risk State',
    danger: true,
  });
  if (!ok) return;
  await fetch('/api/v1/risk/simulate/reset', { method: 'POST' });
  dismissCooldown();
  showToast('Risk Guardian reset to 100/100 SAFE', 'success');
  await refreshScorecard();
  await refreshAnalyticsOverview();
}

function showRiskAlert(alert) {
  const banner = document.getElementById('cooldown-banner');
  if (!banner || !alert) return;
  document.getElementById('alert-title').textContent = `${String(alert.alert_type || 'RISK ALERT').replace(/_/g, ' ')} — ${alert.severity || 'WARNING'}`;
  document.getElementById('alert-nudge-en').textContent = alert.ai_calm_nudge_en || alert.trigger_reason || '';
  document.getElementById('alert-nudge-hi').textContent = alert.ai_calm_nudge_hi || '';
  banner.classList.remove('hidden');
  startCooldownTimer((alert.cooldown_recommended_minutes || 15) * 60);
}

function dismissCooldown() {
  const banner = document.getElementById('cooldown-banner');
  if (banner) banner.classList.add('hidden');
  if (window.TS.cooldownInterval) {
    clearInterval(window.TS.cooldownInterval);
    window.TS.cooldownInterval = null;
  }
}

function startCooldownTimer(seconds) {
  if (window.TS.cooldownInterval) clearInterval(window.TS.cooldownInterval);
  let remaining = Math.max(0, Math.floor(seconds));
  const timerEl = document.getElementById('cooldown-timer');
  const tick = () => {
    const mins = String(Math.floor(remaining / 60)).padStart(2, '0');
    const secs = String(remaining % 60).padStart(2, '0');
    if (timerEl) timerEl.textContent = `${mins}:${secs}`;
    if (remaining <= 0) {
      clearInterval(window.TS.cooldownInterval);
      window.TS.cooldownInterval = null;
    } else {
      remaining -= 1;
    }
  };
  tick();
  window.TS.cooldownInterval = setInterval(tick, 1000);
}

/* ==================== SESSION ANALYTICS & AI TRADING COACH ==================== */
async function refreshAnalyticsOverview() {
  try {
    const res = await fetch('/api/v1/analytics/overview?days=30');
    if (!res.ok) return;
    const data = await res.json();

    const netEl = document.getElementById('analytics-net-pnl');
    if (netEl) {
      netEl.textContent = fmtInr(data.combined_net_pnl, true);
      netEl.className = `text-lg font-bold font-mono mt-0.5 ${data.combined_net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    }
    const totEl = document.getElementById('analytics-total-trades');
    if (totEl) totEl.textContent = `${data.total_trades}T (${data.journal_trades}J / ${data.paper_trades}P)`;
    const wrEl = document.getElementById('analytics-win-rate');
    if (wrEl) wrEl.textContent = `${data.combined_win_rate_pct}%`;
    const pfEl = document.getElementById('analytics-pf');
    if (pfEl) pfEl.textContent = `PF ${Number(data.profit_factor || 0).toFixed(2)}`;
    const tiltEl = document.getElementById('analytics-tilt-cost');
    if (tiltEl) tiltEl.textContent = fmtInr(data.emotional_tilt_cost_inr || 0);
    const bestEl = document.getElementById('analytics-best-window');
    if (bestEl) bestEl.textContent = data.best_window || '—';
    const worstEl = document.getElementById('analytics-worst-window');
    if (worstEl) worstEl.textContent = data.worst_window || '—';

    renderHourlyPnlChart(data.hourly_breakdown || []);
    renderStrategyDriftList(data.strategy_drift || []);
  } catch (e) {}
}

function renderHourlyPnlChart(buckets) {
  const canvas = document.getElementById('hourlyPnlChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (hourlyPnlChartInstance) hourlyPnlChartInstance.destroy();

  hourlyPnlChartInstance = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: buckets.map((b) => b.window),
      datasets: [{
        label: 'Session Net P&L (₹)',
        data: buckets.map((b) => b.net_pnl),
        backgroundColor: buckets.map((b) => (b.net_pnl >= 0 ? 'rgba(34, 197, 94, 0.7)' : 'rgba(239, 68, 68, 0.7)')),
        borderRadius: 4,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: '#10131a',
          borderColor: 'rgba(255,255,255,0.12)',
          borderWidth: 1,
          callbacks: {
            label: (c) => {
              const b = buckets[c.dataIndex];
              return ` ${fmtInr(b.net_pnl, true)} (${b.trade_count}T · ${b.win_rate_pct}% WR)`;
            },
          },
        },
      },
      scales: {
        x: { grid: { display: false }, ticks: { color: '#64748b', font: { size: 10, family: 'JetBrains Mono' } } },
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

function renderStrategyDriftList(items) {
  const list = document.getElementById('coach-drift-list');
  if (!list) return;
  list.innerHTML = '';
  if (!items || !items.length) {
    const empty = document.createElement('div');
    empty.className = 'py-6 text-center text-xs text-slate-500';
    empty.textContent = 'Deploy strategies from Backtest Studio into Paper Trading to monitor live vs backtest win-rate drift.';
    list.appendChild(empty);
    return;
  }
  items.forEach((s) => {
    const row = document.createElement('div');
    row.className = 'p-3 rounded-lg bg-[#0d1017] border border-white/[0.06] flex items-center justify-between gap-2 text-xs';

    const left = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'font-semibold text-white';
    title.textContent = `${s.name} · ${s.symbol}`;
    const sub = document.createElement('div');
    sub.className = 'text-[11px] font-mono text-slate-400 mt-0.5';
    sub.textContent = `${s.direction} · Live ${s.live_win_rate_pct}% (${s.live_trades}T) vs BT ${s.backtest_win_rate_pct ?? '—'}%`;
    left.append(title, sub);

    const right = document.createElement('div');
    right.className = 'text-right font-mono';
    const pnl = document.createElement('div');
    pnl.className = `font-semibold ${s.realized_net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`;
    pnl.textContent = fmtInr(s.realized_net_pnl, true);
    const drift = document.createElement('div');
    if (s.drift_pct != null) {
      drift.className = `text-[10px] ${s.drift_pct >= 0 ? 'text-emerald-400' : 'text-amber-400'}`;
      drift.textContent = `Drift ${s.drift_pct >= 0 ? '+' : ''}${s.drift_pct}%`;
    } else {
      drift.className = 'text-[10px] text-slate-500';
      drift.textContent = s.status;
    }
    right.append(pnl, drift);

    row.append(left, right);
    list.appendChild(row);
  });
}

async function generateCoachDebrief() {
  const btn = document.getElementById('btn-generate-debrief');
  const lang = (document.getElementById('coach-lang') && document.getElementById('coach-lang').value) || 'en';
  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Analyzing...';
  }
  try {
    const res = await fetch('/api/v1/analytics/debrief', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ language: lang, days: 30 }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Debrief generation failed', 'error');
      return;
    }

    document.getElementById('coach-verdict').textContent = data.headline_verdict || '';
    const modelEl = document.getElementById('coach-model-badge');
    if (modelEl) modelEl.textContent = data.model || 'gemini-coach';

    const fillList = (id, items, dotClass) => {
      const ul = document.getElementById(id);
      if (!ul) return;
      ul.innerHTML = '';
      (items || []).forEach((txt) => {
        const li = document.createElement('li');
        li.className = 'flex items-start gap-2 text-xs text-slate-300 leading-relaxed';
        const d = document.createElement('span');
        d.className = `w-1.5 h-1.5 rounded-full mt-1.5 flex-shrink-0 ${dotClass}`;
        const s = document.createElement('span');
        s.textContent = txt;
        li.append(d, s);
        ul.appendChild(li);
      });
    };

    fillList('coach-strengths', data.strengths, 'bg-emerald-400');
    fillList('coach-mistakes', data.mistake_patterns, 'bg-rose-400');
    fillList('coach-actions', data.action_plan_tomorrow, 'bg-blue-400');
    document.getElementById('coach-vernacular').textContent = data.vernacular_summary || '';
    showToast('AI Trading Coach debrief generated', 'success');
  } catch (err) {
    showToast(`Coach error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Generate Debrief';
    }
  }
}
