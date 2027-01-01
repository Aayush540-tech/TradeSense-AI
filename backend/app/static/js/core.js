/* TradeSense AI — Core State, Navigation, WebSockets, Toasts, Command Palette & Safe Markdown */

window.TS = {
  activeTab: 'paper',
  ws: null,
  isAuthenticated: false,
  pinEnabled: false,
  intervalsStarted: false,
  traderHandle: 'Trader',
  liveMarketPrices: {
    'NIFTY 50': 24150.0,
    'BANKNIFTY': 51800.0,
    'FINNIFTY': 23900.0,
    'SENSEX': 79500.0,
  },
  latestBacktestTrades: [],
  latestBacktestWinRate: null,
  latestBacktestResult: null,
  selectedBacktestCsvFile: null,
  currentPayoffPreset: 'IRON_CONDOR',
  customPayoffLegs: [],
  cooldownInterval: null,
};

function renderIcons() {
  if (window.lucide && typeof window.lucide.createIcons === 'function') {
    window.lucide.createIcons();
  }
}

function fmtInr(val, showPlus = false) {
  const n = Number(val || 0);
  const sign = n < 0 ? '-' : (showPlus && n > 0 ? '+' : '');
  return `${sign}₹${Math.abs(n).toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/* ==================== TOAST NOTIFICATIONS (Zero browser alert()) ==================== */
function showToast(message, type = 'info', durationMs = 3600) {
  const stack = document.getElementById('toast-container');
  if (!stack) return;

  const palette = {
    success: 'border-emerald-500/40 bg-[#0d1c16] text-emerald-200',
    error: 'border-rose-500/40 bg-[#1f1014] text-rose-200',
    warning: 'border-amber-500/40 bg-[#1f190d] text-amber-200',
    info: 'border-blue-500/40 bg-[#0f1726] text-slate-200',
  };
  const dotColor = {
    success: 'bg-emerald-400',
    error: 'bg-rose-400',
    warning: 'bg-amber-400',
    info: 'bg-blue-400',
  };

  const el = document.createElement('div');
  el.className = `ts-toast pointer-events-auto flex items-center space-x-2.5 px-3.5 py-2.5 rounded-lg border text-xs shadow-xl max-w-sm ${palette[type] || palette.info}`;

  const dot = document.createElement('span');
  dot.className = `w-2 h-2 rounded-full flex-shrink-0 ${dotColor[type] || dotColor.info}`;
  const txt = document.createElement('span');
  txt.className = 'flex-1 leading-snug';
  txt.textContent = message;
  const closeBtn = document.createElement('button');
  closeBtn.type = 'button';
  closeBtn.className = 'text-slate-400 hover:text-white ml-2 text-xs';
  closeBtn.textContent = '✕';
  closeBtn.onclick = () => el.remove();

  el.appendChild(dot);
  el.appendChild(txt);
  el.appendChild(closeBtn);
  stack.appendChild(el);

  setTimeout(() => {
    if (el.parentNode) el.remove();
  }, durationMs);
}

/* ==================== CUSTOM ACTION MODAL (Zero confirm()/prompt()) ==================== */
let _dialogResolve = null;

function openCustomDialog({ title, message, mode = 'confirm', defaultValue = '', placeholder = '', confirmLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    _dialogResolve = resolve;
    const modal = document.getElementById('ts-dialog-modal');
    document.getElementById('ts-dialog-title').textContent = title;
    document.getElementById('ts-dialog-message').textContent = message;
    const inputWrap = document.getElementById('ts-dialog-input-wrap');
    const input = document.getElementById('ts-dialog-input');
    const confirmBtn = document.getElementById('ts-dialog-confirm');

    confirmBtn.textContent = confirmLabel;
    confirmBtn.className = danger
      ? 'px-4 py-2 rounded-lg text-xs font-semibold bg-rose-600 hover:bg-rose-500 text-white transition'
      : 'px-4 py-2 rounded-lg text-xs font-semibold ts-btn-primary';

    if (mode === 'prompt') {
      inputWrap.classList.remove('hidden');
      input.value = defaultValue || '';
      input.placeholder = placeholder || '';
      setTimeout(() => input.focus(), 40);
    } else {
      inputWrap.classList.add('hidden');
    }

    modal.classList.remove('hidden');
  });
}

function submitCustomDialog(e) {
  if (e) e.preventDefault();
  const modal = document.getElementById('ts-dialog-modal');
  const inputWrap = document.getElementById('ts-dialog-input-wrap');
  const input = document.getElementById('ts-dialog-input');
  modal.classList.add('hidden');
  if (_dialogResolve) {
    const fn = _dialogResolve;
    _dialogResolve = null;
    fn(inputWrap.classList.contains('hidden') ? true : input.value.trim());
  }
}

function cancelCustomDialog() {
  document.getElementById('ts-dialog-modal').classList.add('hidden');
  if (_dialogResolve) {
    const fn = _dialogResolve;
    _dialogResolve = null;
    fn(null);
  }
}

/* ==================== SAFE LIGHTWEIGHT MARKDOWN RENDERER (XSS-Safe DOM) ==================== */
function appendInlineMarkdown(parent, text) {
  const tokenRegex = /(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g;
  let lastIndex = 0;
  let match;
  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      const strong = document.createElement('strong');
      strong.textContent = token.slice(2, -2);
      parent.appendChild(strong);
    } else if (token.startsWith('`') && token.endsWith('`')) {
      const code = document.createElement('code');
      code.textContent = token.slice(1, -1);
      parent.appendChild(code);
    } else if (token.startsWith('*') && token.endsWith('*')) {
      const em = document.createElement('em');
      em.textContent = token.slice(1, -1);
      parent.appendChild(em);
    }
    lastIndex = match.index + token.length;
  }
  if (lastIndex < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function renderMarkdownInto(container, rawText) {
  container.innerHTML = '';
  const lines = String(rawText || '').split('\n');
  let activeList = null;

  lines.forEach((rawLine) => {
    const line = rawLine.trim();
    if (!line) {
      activeList = null;
      return;
    }
    if (line === '---' || line === '***') {
      activeList = null;
      container.appendChild(document.createElement('hr'));
      return;
    }
    if (line.startsWith('### ') || line.startsWith('## ')) {
      activeList = null;
      const h = document.createElement('h3');
      appendInlineMarkdown(h, line.replace(/^#{2,3}\s+/, ''));
      container.appendChild(h);
      return;
    }
    if (/^([•\-*]|\d+\.)\s+/.test(line)) {
      if (!activeList) {
        activeList = document.createElement('ul');
        container.appendChild(activeList);
      }
      const li = document.createElement('li');
      appendInlineMarkdown(li, line.replace(/^([•\-*]|\d+\.)\s+/, ''));
      activeList.appendChild(li);
      return;
    }
    activeList = null;
    const p = document.createElement('p');
    appendInlineMarkdown(p, line);
    container.appendChild(p);
  });
}

/* ==================== WORKSPACE NAVIGATION & SIDEBAR ==================== */
const WORKSPACE_TABS = ['paper', 'options', 'guardian', 'backtest', 'scanner', 'copilot', 'research'];

function switchTab(tabId) {
  if (!WORKSPACE_TABS.includes(tabId)) tabId = 'paper';
  window.TS.activeTab = tabId;

  const baseDesktop = 'sidebar-nav-item w-full flex items-center space-x-2.5 px-3 py-2 rounded-lg text-[13px] font-medium transition-all';
  WORKSPACE_TABS.forEach((t) => {
    const panel = document.getElementById(`tab-${t}`);
    const btn = document.getElementById(`tab-btn-${t}`);
    const mobBtn = document.getElementById(`mob-tab-${t}`);
    if (panel) panel.classList.add('hidden');
    if (btn) btn.className = `tab-btn-inactive ${baseDesktop}`;
    if (mobBtn) mobBtn.className = 'flex flex-col items-center justify-center py-1.5 text-[10px] text-slate-400';
  });

  const activePanel = document.getElementById(`tab-${tabId}`);
  const activeBtn = document.getElementById(`tab-btn-${tabId}`);
  const activeMob = document.getElementById(`mob-tab-${tabId}`);
  if (activePanel) activePanel.classList.remove('hidden');
  if (activeBtn) activeBtn.className = `tab-btn-active ${baseDesktop}`;
  if (activeMob) activeMob.className = 'flex flex-col items-center justify-center py-1.5 text-[10px] text-blue-400 font-semibold';

  if (tabId === 'paper') {
    if (typeof refreshPaperPortfolio === 'function') refreshPaperPortfolio();
    if (typeof loadLiveCandleChart === 'function') setTimeout(loadLiveCandleChart, 30);
  } else if (tabId === 'options') {
    if (typeof refreshOptionChainAndPayoff === 'function') refreshOptionChainAndPayoff();
  } else if (tabId === 'backtest') {
    if (typeof initBacktestView === 'function') initBacktestView();
  } else if (tabId === 'scanner') {
    if (typeof initScannerView === 'function') initScannerView();
  } else if (tabId === 'guardian') {
    if (typeof refreshScorecard === 'function') refreshScorecard();
    if (typeof refreshAnalyticsOverview === 'function') refreshAnalyticsOverview();
  }
}

function toggleSidebarCollapse() {
  document.body.classList.toggle('sidebar-collapsed');
  const collapsed = document.body.classList.contains('sidebar-collapsed');
  localStorage.setItem('ts_sidebar_collapsed', collapsed ? '1' : '0');
  setTimeout(() => window.dispatchEvent(new Event('resize')), 220);
}

function toggleCompactDensity() {
  document.body.classList.toggle('density-compact');
  const compact = document.body.classList.contains('density-compact');
  localStorage.setItem('ts_density_compact', compact ? '1' : '0');
  const lbl = document.getElementById('density-toggle-label');
  if (lbl) lbl.textContent = compact ? 'Density: Compact' : 'Density: Standard';
  showToast(compact ? 'Switched to High-Density Compact mode' : 'Switched to Standard density', 'info', 2000);
}

/* ==================== ⌘K COMMAND PALETTE & SHORTCUTS ==================== */
const COMMAND_ITEMS = [
  { id: 'cmd-paper', label: 'Paper Trading & Live Candlestick Chart', group: 'Workspaces', shortcut: '1', run: () => switchTab('paper') },
  { id: 'cmd-options', label: 'Option Chain, OI Walls & Payoff Builder', group: 'Workspaces', shortcut: '2', run: () => switchTab('options') },
  { id: 'cmd-guardian', label: 'Risk Guardian, Journal & AI Coach', group: 'Workspaces', shortcut: '3', run: () => switchTab('guardian') },
  { id: 'cmd-backtest', label: 'No-Code Long/Short Backtest Studio', group: 'Workspaces', shortcut: '4', run: () => switchTab('backtest') },
  { id: 'cmd-scanner', label: 'Pre-Market CPR Brief & Live NSE Scanner', group: 'Workspaces', shortcut: '5', run: () => switchTab('scanner') },
  { id: 'cmd-copilot', label: 'Gemini Flash AI Risk Copilot', group: 'Workspaces', shortcut: '6', run: () => switchTab('copilot') },
  { id: 'cmd-research', label: 'Vernacular PDF & Interview Research Desk', group: 'Workspaces', shortcut: '7', run: () => switchTab('research') },
  { id: 'cmd-morning-brief', label: 'Generate 09:00 AM Pre-Market Morning Brief', group: 'Actions', shortcut: '', run: () => { switchTab('scanner'); generateMorningBrief(true); } },
  { id: 'cmd-broker', label: 'Open Upstox Broker, Watchlist & Backup Settings', group: 'System', shortcut: 'B', run: () => openBrokerModal() },
  { id: 'cmd-alerts', label: 'Open Price, Indicator & OI Alerts Drawer', group: 'Actions', shortcut: 'A', run: () => openAlertsDrawer() },
  { id: 'cmd-debrief', label: 'Generate End-of-Day AI Trading Coach Debrief', group: 'Actions', shortcut: '', run: () => { switchTab('guardian'); switchRiskSubTab('coach'); generateCoachDebrief(); } },
  { id: 'cmd-log-trade', label: 'Log Manual Trade to SQLite Journal', group: 'Actions', shortcut: '', run: () => { switchTab('guardian'); openLogTradeDrawer(); } },
  { id: 'cmd-backup', label: 'Download Local SQLite JSON Backup', group: 'System', shortcut: '', run: () => { window.location.href = '/api/v1/system/backup'; } },
  { id: 'cmd-density', label: 'Toggle Compact / Standard Table Density', group: 'View', shortcut: '', run: () => toggleCompactDensity() },
  { id: 'cmd-sidebar', label: 'Collapse / Expand Navigation Sidebar', group: 'View', shortcut: '[', run: () => toggleSidebarCollapse() },
  { id: 'cmd-signout', label: 'Lock & Sign Out to Hero Login Screen', group: 'Session', shortcut: '', run: () => signOutToHero() },
];

function openCommandPalette() {
  const modal = document.getElementById('cmd-palette-modal');
  const input = document.getElementById('cmd-palette-input');
  if (!modal) return;
  modal.classList.remove('hidden');
  input.value = '';
  renderCommandItems('');
  setTimeout(() => input.focus(), 30);
}

function closeCommandPalette() {
  const modal = document.getElementById('cmd-palette-modal');
  if (modal) modal.classList.add('hidden');
}

function renderCommandItems(query) {
  const list = document.getElementById('cmd-palette-list');
  if (!list) return;
  const q = (query || '').toLowerCase().trim();
  const filtered = COMMAND_ITEMS.filter(
    (item) => !q || item.label.toLowerCase().includes(q) || item.group.toLowerCase().includes(q)
  );
  list.innerHTML = '';
  if (!filtered.length) {
    const empty = document.createElement('div');
    empty.className = 'px-4 py-6 text-center text-xs text-slate-500';
    empty.textContent = 'No matching commands.';
    list.appendChild(empty);
    return;
  }
  filtered.forEach((item) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'w-full flex items-center justify-between px-3.5 py-2.5 rounded-lg text-left text-xs text-slate-200 hover:bg-white/[0.06] transition';
    btn.onclick = () => {
      closeCommandPalette();
      item.run();
    };
    const left = document.createElement('div');
    left.className = 'flex items-center space-x-2.5';
    const grp = document.createElement('span');
    grp.className = 'text-[10px] font-mono uppercase text-slate-500 w-20';
    grp.textContent = item.group;
    const lbl = document.createElement('span');
    lbl.className = 'font-medium';
    lbl.textContent = item.label;
    left.appendChild(grp);
    left.appendChild(lbl);
    btn.appendChild(left);

    if (item.shortcut) {
      const kbd = document.createElement('kbd');
      kbd.className = 'px-1.5 py-0.5 text-[10px] font-mono rounded bg-white/[0.06] text-slate-400 border border-white/10';
      kbd.textContent = item.shortcut;
      btn.appendChild(kbd);
    }
    list.appendChild(btn);
  });
}

document.addEventListener('keydown', (e) => {
  if (!window.TS.isAuthenticated) return;
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    const modal = document.getElementById('cmd-palette-modal');
    if (modal && modal.classList.contains('hidden')) openCommandPalette();
    else closeCommandPalette();
    return;
  }
  if (e.key === 'Escape') {
    closeCommandPalette();
    cancelCustomDialog();
    if (typeof closeBrokerModal === 'function') closeBrokerModal();
    if (typeof closeLogTradeDrawer === 'function') closeLogTradeDrawer();
    if (typeof closeAlertsDrawer === 'function') closeAlertsDrawer();
    return;
  }
  // Ignore single-key shortcuts when typing inside inputs/textareas/selects
  const tag = (e.target && e.target.tagName) || '';
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) return;
  if (e.metaKey || e.ctrlKey || e.altKey) return;

  if (e.key >= '1' && e.key <= '7') {
    const idx = parseInt(e.key, 10) - 1;
    if (WORKSPACE_TABS[idx]) switchTab(WORKSPACE_TABS[idx]);
  } else if (e.key === '[') {
    toggleSidebarCollapse();
  } else if (e.key.toLowerCase() === 'a') {
    if (typeof openAlertsDrawer === 'function') openAlertsDrawer();
  } else if (e.key.toLowerCase() === 'r') {
    if (window.TS.activeTab === 'paper' && typeof refreshPaperPortfolio === 'function') {
      refreshPaperPortfolio();
      loadLiveCandleChart();
    } else if (window.TS.activeTab === 'options' && typeof refreshOptionChainAndPayoff === 'function') {
      refreshOptionChainAndPayoff();
    } else if (window.TS.activeTab === 'scanner' && typeof refreshLiveScanner === 'function') {
      refreshLiveScanner();
    } else if (window.TS.activeTab === 'guardian' && typeof refreshScorecard === 'function') {
      refreshScorecard();
      refreshAnalyticsOverview();
    }
    showToast('Refreshed active workspace', 'info', 1500);
  }
});

/* ==================== LIVE WEBSOCKET & TOP RIBBON TICKERS ==================== */
function connectWebSocket() {
  const loc = window.location;
  const wsProto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  const wsUrl = `${wsProto}//${loc.host}/api/v1/stream/ws`;

  const ws = new WebSocket(wsUrl);
  window.TS.ws = ws;

  ws.onopen = () => {
    const ind = document.getElementById('ws-indicator');
    const lbl = document.getElementById('ws-label');
    if (ind) ind.className = 'w-1.5 h-1.5 rounded-full bg-emerald-400';
    if (lbl) lbl.textContent = 'WS Live';
  };

  ws.onmessage = (event) => {
    try {
      const payload = JSON.parse(event.data);
      if (payload.type === 'TICK') {
        handleLiveTick(payload.data);
      } else if (payload.type === 'OPTION_CHAIN') {
        handleLiveOptionChain(payload.data);
      } else if (payload.type === 'RISK_ALERT' && typeof showRiskAlert === 'function') {
        showRiskAlert(payload.data);
      } else if (payload.type === 'PRICE_ALERT' && typeof handleIncomingPriceAlert === 'function') {
        handleIncomingPriceAlert(payload.data);
      } else if (payload.type === 'PAPER_UPDATE' && typeof renderPaperPortfolio === 'function') {
        renderPaperPortfolio(payload.data);
      }
    } catch (e) {}
  };

  ws.onclose = () => {
    const ind = document.getElementById('ws-indicator');
    const lbl = document.getElementById('ws-label');
    if (ind) ind.className = 'w-1.5 h-1.5 rounded-full bg-amber-400';
    if (lbl) lbl.textContent = 'Reconnecting';
    if (window.TS.isAuthenticated) {
      setTimeout(connectWebSocket, 3000);
    }
  };
}

function handleLiveTick(tick) {
  window.TS.liveMarketPrices[tick.symbol] = tick.ltp;
  if (typeof updatePaperTicketLtp === 'function') updatePaperTicketLtp();
  if (typeof updateLiveCandleFromTick === 'function') updateLiveCandleFromTick(tick);

  const formatted = Number(tick.ltp).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const chgText = `${tick.change_percent >= 0 ? '+' : ''}${tick.change_percent}%`;
  const chgCls = tick.change_percent >= 0 ? 'text-emerald-400' : 'text-rose-400';
  const flashCls = tick.change_percent >= 0 ? 'flash-green' : 'flash-red';

  const map = {
    'NIFTY 50': { val: 'val-nifty', chg: 'chg-nifty', wrap: 'tick-nifty' },
    'BANKNIFTY': { val: 'val-banknifty', chg: 'chg-banknifty', wrap: 'tick-banknifty' },
    'SENSEX': { val: 'val-sensex', chg: 'chg-sensex', wrap: 'tick-sensex' },
  };
  const target = map[tick.symbol];
  if (target) {
    const vEl = document.getElementById(target.val);
    const cEl = document.getElementById(target.chg);
    const wEl = document.getElementById(target.wrap);
    if (vEl) vEl.textContent = formatted;
    if (cEl) {
      cEl.textContent = chgText;
      cEl.className = `text-[11px] font-mono ${chgCls}`;
    }
    if (wEl) {
      wEl.classList.remove('flash-green', 'flash-red');
      void wEl.offsetWidth;
      wEl.classList.add(flashCls);
    }
  }
}

function handleLiveOptionChain(chain) {
  if (chain.underlying !== 'NIFTY 50') return;
  const pcrEl = document.getElementById('val-pcr');
  const sentEl = document.getElementById('val-sentiment');
  if (pcrEl) pcrEl.textContent = Number(chain.pcr).toFixed(2);
  if (sentEl) {
    sentEl.textContent = chain.sentiment;
    sentEl.className = chain.sentiment === 'BULLISH'
      ? 'text-[10px] px-1.5 py-0.5 rounded font-mono font-semibold bg-emerald-500/15 text-emerald-400'
      : chain.sentiment === 'BEARISH'
        ? 'text-[10px] px-1.5 py-0.5 rounded font-mono font-semibold bg-rose-500/15 text-rose-400'
        : 'text-[10px] px-1.5 py-0.5 rounded font-mono font-semibold bg-white/[0.06] text-slate-300';
  }
}

async function refreshStreamStatus() {
  try {
    const res = await fetch('/api/v1/stream/status');
    if (!res.ok) return;
    const data = await res.json();
    const brokerEl = document.getElementById('stream-broker-badge');
    const latEl = document.getElementById('stream-latency-badge');
    const dotEl = document.getElementById('stream-broker-dot');
    const prov = (data.broker_provider || 'mock').toUpperCase();
    const transport = (data.feed_transport || '').toLowerCase();
    if (brokerEl) {
      if (prov === 'UPSTOX') {
        brokerEl.textContent = transport === 'websocket' ? 'UPSTOX WS' : 'UPSTOX LIVE';
      } else {
        brokerEl.textContent = 'SIMULATOR';
      }
    }
    if (dotEl) {
      dotEl.className = prov === 'UPSTOX' && !data.data_delayed
        ? 'w-1.5 h-1.5 rounded-full bg-emerald-400'
        : 'w-1.5 h-1.5 rounded-full bg-blue-400';
    }
    if (latEl) {
      const ms = Number(data.cache_latency_ms || 0);
      latEl.textContent = ms < 1 ? '<1ms' : `${ms.toFixed(1)}ms`;
    }
  } catch (e) {}
}

/* ==================== HERO LOGIN GATE & WORKSTATION PIN ==================== */
function toggleHeroPinVisibility() {
  const input = document.getElementById('hero-pin-input');
  if (!input) return;
  input.type = input.type === 'password' ? 'text' : 'password';
}

function updateTraderBadge(handle) {
  const clean = (handle || 'Trader').trim() || 'Trader';
  window.TS.traderHandle = clean;
  const el = document.getElementById('topbar-trader-name');
  if (el) el.textContent = clean;
}

async function handleHeroLogin(e) {
  e.preventDefault();
  const traderInput = document.getElementById('hero-trader-input');
  const pinInput = document.getElementById('hero-pin-input');
  const rememberEl = document.getElementById('hero-remember-checkbox');
  const errEl = document.getElementById('hero-login-error');
  const btn = document.getElementById('btn-hero-login');

  const handle = (traderInput && traderInput.value.trim()) || 'Trader';
  const pin = (pinInput && pinInput.value.trim()) || '';
  if (errEl) errEl.textContent = '';

  if (window.TS.pinEnabled) {
    if (!pin) {
      if (errEl) errEl.textContent = 'Enter your configured WORKSTATION_PIN to unlock.';
      if (pinInput) pinInput.focus();
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Verifying...';
    }
    try {
      const res = await fetch('/api/v1/system/pin/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin }),
      });
      if (!res.ok) {
        if (errEl) errEl.textContent = 'Invalid Workstation PIN. Check WORKSTATION_PIN in backend/.env.';
        if (pinInput) pinInput.focus();
        return;
      }
    } catch (err) {
      if (errEl) errEl.textContent = `Connection error: ${err}`;
      return;
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = 'Enter Terminal';
      }
    }
  }

  localStorage.setItem('ts_trader_handle', handle);
  sessionStorage.setItem('ts_session_active', '1');
  if (rememberEl && rememberEl.checked) {
    localStorage.setItem('ts_remember_session', '1');
  } else {
    localStorage.removeItem('ts_remember_session');
  }
  if (pinInput) pinInput.value = '';

  enterTerminalApp(handle);
  showToast(`Welcome back, ${handle}`, 'success', 2600);
}

function enterTerminalApp(handle) {
  window.TS.isAuthenticated = true;
  updateTraderBadge(handle || localStorage.getItem('ts_trader_handle') || 'Trader');

  const hero = document.getElementById('landing-hero-gate');
  const shell = document.getElementById('app-shell');
  const pinOverlay = document.getElementById('pin-lock-overlay');
  if (hero) hero.classList.add('hidden');
  if (pinOverlay) pinOverlay.classList.add('hidden');
  if (shell) {
    shell.classList.remove('hidden');
    shell.classList.add('ts-app-enter');
  }

  bootWorkstation();
  setTimeout(() => {
    window.dispatchEvent(new Event('resize'));
    if (typeof loadLiveCandleChart === 'function' && window.TS.activeTab === 'paper') {
      loadLiveCandleChart();
    }
  }, 60);
}

async function signOutToHero() {
  window.TS.isAuthenticated = false;
  sessionStorage.removeItem('ts_session_active');
  localStorage.removeItem('ts_remember_session');

  if (window.TS.ws) {
    try { window.TS.ws.close(); } catch (e) {}
    window.TS.ws = null;
  }
  try {
    await fetch('/api/v1/system/pin/logout', { method: 'POST' });
  } catch (e) {}

  const hero = document.getElementById('landing-hero-gate');
  const shell = document.getElementById('app-shell');
  if (shell) shell.classList.add('hidden');
  if (hero) hero.classList.remove('hidden');
  renderIcons();
  showToast('Signed out of TradeSense AI', 'info', 2200);
}

async function checkPinGate() {
  try {
    const res = await fetch('/api/v1/system/pin/status');
    if (!res.ok) return { pin_enabled: false, unlocked: true };
    const data = await res.json();
    window.TS.pinEnabled = Boolean(data.pin_enabled);

    const badge = document.getElementById('hero-auth-badge');
    const pinHint = document.getElementById('hero-pin-hint');
    const pinInput = document.getElementById('hero-pin-input');
    if (data.pin_enabled) {
      if (badge) {
        badge.textContent = 'PIN Protected';
        badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30';
      }
      if (pinHint) pinHint.textContent = 'Verified against WORKSTATION_PIN in backend/.env';
      if (pinInput) pinInput.required = true;
    } else {
      if (badge) {
        badge.textContent = 'Local Workstation';
        badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-blue-500/15 text-blue-300 border border-blue-500/30';
      }
      if (pinHint) pinHint.textContent = 'Optional local passcode (set WORKSTATION_PIN in .env to enforce lock)';
      if (pinInput) pinInput.required = false;
    }
    return data;
  } catch (e) {
    return { pin_enabled: false, unlocked: true };
  }
}

async function submitWorkstationPin(e) {
  e.preventDefault();
  const pin = (document.getElementById('workstation-pin-input').value || '').trim();
  const errEl = document.getElementById('pin-error-msg');
  errEl.textContent = '';
  try {
    const res = await fetch('/api/v1/system/pin/verify', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pin }),
    });
    if (!res.ok) {
      errEl.textContent = 'Incorrect PIN. Verify WORKSTATION_PIN in backend/.env.';
      return;
    }
    document.getElementById('workstation-pin-input').value = '';
    document.getElementById('pin-lock-overlay').classList.add('hidden');
    sessionStorage.setItem('ts_session_active', '1');
    showToast('Workstation unlocked', 'success');
    enterTerminalApp(localStorage.getItem('ts_trader_handle') || 'Trader');
  } catch (err) {
    errEl.textContent = `Error: ${err}`;
  }
}

function bootWorkstation() {
  if (!window.TS.ws || window.TS.ws.readyState > 1) {
    connectWebSocket();
  }
  refreshStreamStatus();
  if (typeof refreshWatchlist === 'function') refreshWatchlist();
  if (typeof refreshPaperPortfolio === 'function') refreshPaperPortfolio();
  if (typeof refreshScorecard === 'function') refreshScorecard();
  if (typeof refreshSavedStrategies === 'function') refreshSavedStrategies();
  if (typeof refreshAnalyticsOverview === 'function') refreshAnalyticsOverview();
  if (typeof refreshAlertsList === 'function') refreshAlertsList();
  if (typeof refreshMarketRegime === 'function') refreshMarketRegime();
  switchTab(window.TS.activeTab || 'paper');

  if (!window.TS.intervalsStarted) {
    window.TS.intervalsStarted = true;
    setInterval(() => {
      if (window.TS.isAuthenticated) refreshStreamStatus();
    }, 10000);
    setInterval(() => {
      if (window.TS.isAuthenticated && typeof refreshScorecard === 'function') refreshScorecard();
      if (window.TS.isAuthenticated && typeof refreshMarketRegime === 'function') refreshMarketRegime();
    }, 15000);
  }
}

window.addEventListener('DOMContentLoaded', async () => {
  if (localStorage.getItem('ts_sidebar_collapsed') === '1') {
    document.body.classList.add('sidebar-collapsed');
  }
  if (localStorage.getItem('ts_density_compact') === '1') {
    document.body.classList.add('density-compact');
    const lbl = document.getElementById('density-toggle-label');
    if (lbl) lbl.textContent = 'Density: Compact';
  }

  const savedHandle = localStorage.getItem('ts_trader_handle');
  const traderInput = document.getElementById('hero-trader-input');
  if (traderInput && savedHandle) traderInput.value = savedHandle;

  renderIcons();

  const pinState = await checkPinGate();
  const params = new URLSearchParams(window.location.search);
  const upstoxReturn = params.get('upstox');
  const hasSession =
    sessionStorage.getItem('ts_session_active') === '1' ||
    localStorage.getItem('ts_remember_session') === '1';

  const canEnter = !pinState.pin_enabled || pinState.unlocked;

  if ((hasSession || upstoxReturn) && canEnter) {
    enterTerminalApp(savedHandle || 'Trader');
    if (upstoxReturn) {
      if (upstoxReturn === 'connected') {
        showToast('Upstox OAuth connected — Live NSE market feed is active', 'success', 5000);
      } else {
        showToast('Upstox OAuth did not complete. Check API credentials in backend/.env', 'warning', 5000);
      }
      if (typeof openBrokerModal === 'function') openBrokerModal();
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }
});
