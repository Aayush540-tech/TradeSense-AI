/* TradeSense AI — Upstox Broker Modal, NSE Watchlist Manager, Alerts & SQLite Backup/Restore (Phase U5) */

function openBrokerModal() {
  const modal = document.getElementById('broker-modal');
  if (!modal) return;
  modal.classList.remove('hidden');
  refreshBrokerModal();
  refreshWatchlist();
  refreshSystemStatus();
}

function closeBrokerModal() {
  const modal = document.getElementById('broker-modal');
  if (modal) modal.classList.add('hidden');
}

function setBrokerModalStatus(msg, tone = 'info') {
  const el = document.getElementById('broker-modal-status');
  if (!el) return;
  el.textContent = msg;
  el.className = tone === 'error'
    ? 'text-xs text-rose-400 font-mono'
    : tone === 'success'
      ? 'text-xs text-emerald-400 font-mono'
      : 'text-xs text-slate-400 font-mono';
}

async function refreshBrokerModal() {
  try {
    const res = await fetch('/api/v1/broker/status');
    if (!res.ok) return;
    const data = await res.json();

    const activeProv = (data.active_provider || 'mock').toUpperCase();
    const transport = (data.feed_transport || 'simulator').toUpperCase();
    const activeEl = document.getElementById('broker-modal-active');
    if (activeEl) {
      activeEl.textContent = data.using_fallback_mock
        ? `${activeProv} (Fallback Sim)`
        : `${activeProv} · ${transport}`;
    }

    const btnMock = document.getElementById('btn-feed-mock');
    const btnUpx = document.getElementById('btn-feed-upstox');
    if (btnMock && btnUpx) {
      if (data.active_provider === 'upstox') {
        btnUpx.className = 'flex-1 py-2 rounded-lg text-xs font-semibold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40';
        btnMock.className = 'flex-1 py-2 rounded-lg text-xs font-medium bg-white/[0.04] text-slate-400 border border-white/[0.08] hover:text-white';
      } else {
        btnMock.className = 'flex-1 py-2 rounded-lg text-xs font-semibold bg-blue-500/20 text-blue-300 border border-blue-500/40';
        btnUpx.className = 'flex-1 py-2 rounded-lg text-xs font-medium bg-white/[0.04] text-slate-400 border border-white/[0.08] hover:text-white';
      }
    }

    const upx = data.upstox || {};
    const acctEl = document.getElementById('broker-modal-account');
    if (acctEl) {
      acctEl.textContent = upx.connected
        ? `Connected (${upx.user_name || 'Upstox'} · ${upx.token_date || 'today'})`
        : 'Not connected — authenticate once each morning (9:00 AM IST)';
      acctEl.className = upx.connected ? 'text-xs text-emerald-400 font-mono' : 'text-xs text-slate-400';
    }

    // Auto-order sync toggle
    const sync = data.auto_order_sync || {};
    const chkSync = document.getElementById('chk-auto-sync-orders');
    if (chkSync) chkSync.checked = Boolean(sync.enabled);
    const syncBadge = document.getElementById('auto-sync-badge');
    if (syncBadge) {
      syncBadge.textContent = sync.enabled
        ? `Active · every ${sync.interval_seconds || 45}s (${sync.total_imported || 0} synced)`
        : 'Off';
    }

    // Notification preferences
    const notif = data.notifications || {};
    const chkMac = document.getElementById('chk-macos-notify');
    const chkTg = document.getElementById('chk-telegram-notify');
    const lblTg = document.getElementById('lbl-telegram-notify');
    if (chkMac) chkMac.checked = Boolean(notif.macos_enabled);
    if (chkTg) chkTg.checked = Boolean(notif.telegram_enabled);
    if (lblTg) {
      lblTg.textContent = notif.telegram_configured
        ? 'Telegram Bot Alerts (Configured)'
        : 'Telegram Bot Alerts (Set bot token in backend/.env)';
    }

    if (data.last_feed_error) {
      setBrokerModalStatus(`Feed notice: ${data.last_feed_error}`, 'error');
    }
  } catch (e) {}
}

async function startUpstoxOAuth() {
  try {
    const res = await fetch('/api/v1/broker/upstox/login-url');
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Configure UPSTOX_API_KEY & UPSTOX_API_SECRET in backend/.env', 'warning', 4500);
      setBrokerModalStatus(data.detail || 'Missing Upstox API keys in .env', 'error');
      return;
    }
    window.location.href = data.login_url;
  } catch (err) {
    showToast(`OAuth error: ${err}`, 'error');
  }
}

async function saveUpstoxManualToken() {
  const input = document.getElementById('upstox-token-input');
  const token = (input && input.value.trim()) || '';
  if (token.length < 10) {
    showToast('Paste a valid Upstox API v2 Bearer token first', 'warning');
    return;
  }
  try {
    const res = await fetch('/api/v1/broker/upstox/token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ access_token: token, switch_to_live: true }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Invalid token', 'error');
      return;
    }
    input.value = '';
    showToast('Upstox token saved & switched to Live NSE Feed', 'success');
    setBrokerModalStatus('Connected to Upstox Live NSE feed.', 'success');
    await refreshBrokerModal();
    await refreshStreamStatus();
  } catch (err) {
    showToast(`Token save error: ${err}`, 'error');
  }
}

async function switchBrokerFeed(provider) {
  try {
    const res = await fetch('/api/v1/broker/switch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Feed switch failed', 'warning');
      setBrokerModalStatus(data.detail || 'Switch failed', 'error');
      return;
    }
    showToast(`Switched active feed to ${provider.toUpperCase()}`, 'success');
    await refreshBrokerModal();
    await refreshStreamStatus();
  } catch (err) {
    showToast(`Switch error: ${err}`, 'error');
  }
}

async function syncUpstoxRealOrders() {
  try {
    const res = await fetch('/api/v1/broker/upstox/sync-orders', { method: 'POST' });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Order sync failed', 'warning');
      return;
    }
    showToast(`Synced ${data.new_orders_imported} Upstox order(s) into Risk Guardian`, 'success');
    setBrokerModalStatus(`Imported ${data.new_orders_imported} completed orders.`, 'success');
    if (typeof refreshScorecard === 'function') await refreshScorecard();
  } catch (err) {
    showToast(`Sync error: ${err}`, 'error');
  }
}

async function disconnectUpstox() {
  await fetch('/api/v1/broker/upstox/disconnect', { method: 'POST' });
  showToast('Disconnected Upstox — reverted to 24/7 Simulator', 'info');
  await refreshBrokerModal();
  await refreshStreamStatus();
}

async function toggleAutoOrderSync() {
  const chk = document.getElementById('chk-auto-sync-orders');
  const enabled = Boolean(chk && chk.checked);
  const res = await fetch('/api/v1/broker/auto-sync', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  if (res.ok) {
    showToast(enabled ? 'Hands-free Upstox order auto-sync enabled' : 'Auto-sync paused', 'info', 2200);
    await refreshBrokerModal();
  }
}

/* ==================== CUSTOM NSE WATCHLIST ==================== */
const CORE_INDEX_SYMBOLS = ['NIFTY 50', 'BANKNIFTY', 'FINNIFTY', 'SENSEX'];

function syncSymbolDropdowns(watchlistItems) {
  const extraSyms = (watchlistItems || []).map((w) => w.symbol);
  const allSyms = [...CORE_INDEX_SYMBOLS, ...extraSyms.filter((s) => !CORE_INDEX_SYMBOLS.includes(s))];

  ['paper-order-symbol', 'paper-strat-symbol', 'chart-symbol-select', 'backtest-upstox-symbol', 'alert-symbol-select', 'brief-symbol-select'].forEach((id) => {
    const sel = document.getElementById(id);
    if (!sel) return;
    const prev = sel.value || 'NIFTY 50';
    sel.innerHTML = '';
    allSyms.forEach((sym) => {
      const opt = document.createElement('option');
      opt.value = sym;
      opt.textContent = sym;
      sel.appendChild(opt);
    });
    if (allSyms.includes(prev)) sel.value = prev;
  });
}

async function refreshWatchlist() {
  try {
    const res = await fetch('/api/v1/broker/watchlist');
    if (!res.ok) return;
    const data = await res.json();
    const items = data.items || [];
    const catalog = data.catalog || [];

    syncSymbolDropdowns(items);

    const badge = document.getElementById('watchlist-count-badge');
    if (badge) badge.textContent = `${items.length} stocks`;

    const activeWrap = document.getElementById('watchlist-active-list');
    if (activeWrap) {
      activeWrap.innerHTML = '';
      if (!items.length) {
        const empty = document.createElement('span');
        empty.className = 'text-[11px] text-slate-500';
        empty.textContent = 'No NSE stocks added yet — click any stock chip below to stream & paper-trade it.';
        activeWrap.appendChild(empty);
      } else {
        items.forEach((it) => {
          const chip = document.createElement('span');
          chip.className = 'inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-blue-500/15 border border-blue-500/30 text-blue-200 text-[11px] font-mono';
          const lbl = document.createElement('span');
          lbl.textContent = `${it.symbol} ₹${Number(it.ltp || it.base_price).toLocaleString('en-IN')}`;
          const rm = document.createElement('button');
          rm.type = 'button';
          rm.className = 'text-slate-400 hover:text-rose-400 ml-0.5';
          rm.textContent = '✕';
          rm.onclick = () => removeWatchlistStock(it.symbol);
          chip.append(lbl, rm);
          activeWrap.appendChild(chip);
        });
      }
    }

    const catalogWrap = document.getElementById('watchlist-catalog-chips');
    if (catalogWrap) {
      catalogWrap.innerHTML = '';
      const activeSet = new Set(items.map((i) => i.symbol));
      catalog.forEach((c) => {
        const already = activeSet.has(c.symbol);
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.disabled = already;
        btn.className = already
          ? 'px-2 py-1 rounded text-[10px] font-mono bg-white/[0.03] text-slate-600 border border-white/[0.05] cursor-default'
          : 'px-2 py-1 rounded text-[10px] font-mono bg-white/[0.04] hover:bg-blue-500/20 text-slate-300 hover:text-blue-200 border border-white/[0.08] transition';
        btn.textContent = already ? `✓ ${c.symbol}` : `+ ${c.symbol}`;
        btn.onclick = () => addWatchlistStock(c.symbol);
        catalogWrap.appendChild(btn);
      });
    }
  } catch (e) {}
}

async function addWatchlistStock(symbol) {
  const res = await fetch('/api/v1/broker/watchlist', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol }),
  });
  if (res.ok) {
    showToast(`Added ${symbol} to live NSE watchlist & paper desk`, 'success', 2400);
    await refreshWatchlist();
  } else {
    const err = await res.json();
    showToast(err.detail || 'Could not add stock', 'error');
  }
}

async function removeWatchlistStock(symbol) {
  const res = await fetch(`/api/v1/broker/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' });
  if (res.ok) {
    showToast(`Removed ${symbol} from watchlist`, 'info', 2000);
    await refreshWatchlist();
  }
}

/* ==================== NOTIFICATIONS & SQLITE BACKUP/RESTORE ==================== */
async function updateNotificationPrefs() {
  const macos_enabled = Boolean(document.getElementById('chk-macos-notify') && document.getElementById('chk-macos-notify').checked);
  const telegram_enabled = Boolean(document.getElementById('chk-telegram-notify') && document.getElementById('chk-telegram-notify').checked);
  await fetch('/api/v1/broker/notifications', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ macos_enabled, telegram_enabled }),
  });
  showToast('Notification preferences saved', 'info', 1800);
}

async function sendTestNotification() {
  const res = await fetch('/api/v1/broker/notifications/test', { method: 'POST' });
  if (res.ok) {
    showToast('Test notification dispatched', 'success');
  }
}

async function refreshSystemStatus() {
  try {
    const res = await fetch('/api/v1/system/status');
    if (!res.ok) return;
    const data = await res.json();
    const counts = data.table_counts || {};
    const statsEl = document.getElementById('system-db-stats');
    if (statsEl) {
      statsEl.textContent = `SQLite ${data.db_size_kb} KB · ${counts.trades || 0} journal · ${counts.paper_trades || 0} paper · ${counts.saved_strategies || 0} strategies · ${(data.rolling_backups || []).length} daily snapshots`;
    }
    const pinEl = document.getElementById('system-pin-badge');
    if (pinEl) {
      pinEl.textContent = data.pin_enabled ? 'PIN Lock Active' : 'Local Mode (No PIN)';
      pinEl.className = data.pin_enabled
        ? 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-emerald-500/15 text-emerald-400'
        : 'px-2 py-0.5 rounded font-mono text-[10px] font-semibold bg-white/[0.06] text-slate-400';
    }
  } catch (e) {}
}

async function triggerRollingBackup() {
  const res = await fetch('/api/v1/system/backup/rolling', { method: 'POST' });
  if (res.ok) {
    showToast('Created today\'s rolling SQLite snapshot in backend/data/backups/', 'success');
    await refreshSystemStatus();
  }
}

async function restoreSystemBackup(input) {
  const file = input && input.files && input.files[0];
  if (!file) return;

  const ok = await openCustomDialog({
    title: 'Restore Local SQLite Backup',
    message: `Restore personal data from "${file.name}"? This replaces current strategies, journal trades, paper ledger, and watchlist.`,
    mode: 'confirm',
    confirmLabel: 'Restore Archive',
    danger: true,
  });
  if (!ok) {
    input.value = '';
    return;
  }

  const formData = new FormData();
  formData.append('file', file);
  try {
    const res = await fetch('/api/v1/system/restore', { method: 'POST', body: formData });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Restore failed', 'error');
      return;
    }
    showToast('SQLite backup restored successfully — refreshing workspace', 'success', 4000);
    await Promise.all([
      refreshSystemStatus(),
      refreshWatchlist(),
      typeof refreshPaperPortfolio === 'function' ? refreshPaperPortfolio() : Promise.resolve(),
      typeof refreshScorecard === 'function' ? refreshScorecard() : Promise.resolve(),
      typeof refreshSavedStrategies === 'function' ? refreshSavedStrategies() : Promise.resolve(),
    ]);
  } catch (err) {
    showToast(`Restore error: ${err}`, 'error');
  } finally {
    input.value = '';
  }
}
