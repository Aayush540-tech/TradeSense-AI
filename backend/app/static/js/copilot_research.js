/* TradeSense AI — Streaming Markdown AI Copilot & Split-Pane Vernacular Research Desk (Phase U4) */

const chatConversationHistory = [];
let cachedSampleFilings = [];

/* ==================== AI COPILOT (STREAMING SSE + CLEAN MARKDOWN) ==================== */
function insertPrompt(text) {
  const input = document.getElementById('chat-input');
  if (!input) return;
  input.value = text;
  input.focus();
}

function appendUserMessage(text) {
  const container = document.getElementById('chat-messages');
  if (!container) return;
  const wrap = document.createElement('div');
  wrap.className = 'flex justify-end';
  const bubble = document.createElement('div');
  bubble.className = 'max-w-[80%] px-3.5 py-2.5 rounded-xl rounded-tr-sm bg-blue-600/20 border border-blue-500/30 text-slate-100 text-[13px] leading-relaxed';
  bubble.textContent = text;
  wrap.appendChild(bubble);
  container.appendChild(wrap);
  container.scrollTop = container.scrollHeight;
}

function createAssistantMessageBubble() {
  const container = document.getElementById('chat-messages');
  const wrap = document.createElement('div');
  wrap.className = 'flex justify-start';

  const card = document.createElement('div');
  card.className = 'max-w-[88%] w-full md:w-auto px-4 py-3 rounded-xl rounded-tl-sm bg-[#10131a] border border-white/[0.08] space-y-2';

  const header = document.createElement('div');
  header.className = 'flex items-center justify-between gap-4 pb-1.5 border-b border-white/[0.05]';
  const label = document.createElement('span');
  label.className = 'text-[10px] font-mono uppercase tracking-wider text-blue-400 font-semibold';
  label.textContent = 'Gemini Flash Copilot';
  const copyBtn = document.createElement('button');
  copyBtn.type = 'button';
  copyBtn.className = 'text-[10px] text-slate-400 hover:text-white transition';
  copyBtn.textContent = 'Copy';
  header.append(label, copyBtn);

  const prose = document.createElement('div');
  prose.className = 'md-prose text-[13px] text-slate-200 leading-relaxed';
  prose.textContent = 'Thinking...';

  card.append(header, prose);
  wrap.appendChild(card);
  container.appendChild(wrap);
  container.scrollTop = container.scrollHeight;
  return { prose, copyBtn, container };
}

async function sendChatMessage(e) {
  e.preventDefault();
  const input = document.getElementById('chat-input');
  const sendBtn = document.getElementById('chat-send-btn');
  const lang = (document.getElementById('chat-lang') && document.getElementById('chat-lang').value) || 'en';
  const message = (input.value || '').trim();
  if (!message) return;

  input.value = '';
  if (sendBtn) sendBtn.disabled = true;
  appendUserMessage(message);

  const { prose, copyBtn, container } = createAssistantMessageBubble();
  let accumulated = '';

  copyBtn.onclick = () => {
    if (!accumulated) return;
    navigator.clipboard.writeText(accumulated).then(() => {
      showToast('Copied analysis to clipboard', 'info', 1800);
    }).catch(() => {});
  };

  try {
    const res = await fetch('/api/v1/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message,
        language: lang,
        include_market_context: true,
        conversation_history: chatConversationHistory.slice(-6),
      }),
    });

    if (!res.ok || !res.body) {
      prose.textContent = 'Unable to reach AI Copilot stream right now.';
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const events = buffer.split('\n\n');
      buffer = events.pop() || '';

      for (const evt of events) {
        const lines = evt.split('\n').filter((l) => l.startsWith('data: '));
        for (const line of lines) {
          const chunk = line.slice(6);
          if (chunk.trim() === '[DONE]') continue;
          accumulated += chunk;
          renderMarkdownInto(prose, accumulated);
          container.scrollTop = container.scrollHeight;
        }
      }
    }

    if (!accumulated.trim()) {
      prose.textContent = 'No response received from model.';
    } else {
      renderMarkdownInto(prose, accumulated);
      chatConversationHistory.push({ role: 'user', content: message });
      chatConversationHistory.push({ role: 'assistant', content: accumulated });
    }
  } catch (err) {
    prose.textContent = `Stream error: ${err}`;
  } finally {
    if (sendBtn) sendBtn.disabled = false;
    input.focus();
  }
}

/* ==================== VERNACULAR RESEARCH DESK ==================== */
function switchResearchMode(mode) {
  const filingPanel = document.getElementById('research-panel-filing');
  const interviewPanel = document.getElementById('research-panel-interview');
  const btnF = document.getElementById('btn-mode-filing');
  const btnI = document.getElementById('btn-mode-interview');

  if (mode === 'interview') {
    filingPanel.classList.add('hidden');
    interviewPanel.classList.remove('hidden');
    btnF.className = 'flex-1 py-1.5 text-xs font-medium rounded-md text-slate-400 hover:text-slate-200 transition';
    btnI.className = 'flex-1 py-1.5 text-xs font-semibold rounded-md bg-white/[0.08] text-white transition';
  } else {
    interviewPanel.classList.add('hidden');
    filingPanel.classList.remove('hidden');
    btnI.className = 'flex-1 py-1.5 text-xs font-medium rounded-md text-slate-400 hover:text-slate-200 transition';
    btnF.className = 'flex-1 py-1.5 text-xs font-semibold rounded-md bg-white/[0.08] text-white transition';
  }
}

async function loadSampleFiling(index = 0) {
  try {
    if (!cachedSampleFilings.length) {
      const res = await fetch('/api/v1/research/samples');
      if (res.ok) cachedSampleFilings = await res.json();
    }
    const sample = cachedSampleFilings[index] || cachedSampleFilings[0];
    if (!sample) return;
    switchResearchMode('filing');
    document.getElementById('filing-company-input').value = sample.company_name;
    document.getElementById('filing-text').value = sample.snippet;
    showToast(`Loaded sample filing: ${sample.company_name}`, 'info', 2200);
    await analyzeFilingText();
  } catch (err) {
    showToast(`Could not load sample filing: ${err}`, 'error');
  }
}

function handleFilingDragOver(e) {
  e.preventDefault();
  const dz = document.getElementById('filing-dropzone');
  if (dz) dz.classList.add('border-blue-500/60', 'bg-blue-500/5');
}

function handleFilingDragLeave() {
  const dz = document.getElementById('filing-dropzone');
  if (dz) dz.classList.remove('border-blue-500/60', 'bg-blue-500/5');
}

function handleFilingDrop(e) {
  e.preventDefault();
  handleFilingDragLeave();
  const files = e.dataTransfer && e.dataTransfer.files;
  if (files && files.length) {
    uploadFilingFile(files[0]);
  }
}

function handleFilingFileUpload(input) {
  if (input && input.files && input.files[0]) {
    uploadFilingFile(input.files[0]);
  }
}

async function uploadFilingFile(file) {
  const statusEl = document.getElementById('filing-upload-status');
  const lang = (document.getElementById('research-lang') && document.getElementById('research-lang').value) || 'en';
  const company = (document.getElementById('filing-company-input') && document.getElementById('filing-company-input').value.trim()) || file.name.replace(/\.(pdf|txt)$/i, '');

  if (statusEl) statusEl.textContent = `Parsing ${file.name}...`;
  const formData = new FormData();
  formData.append('file', file);
  formData.append('company_name', company);
  formData.append('language', lang);

  try {
    const res = await fetch('/api/v1/research/upload', { method: 'POST', body: formData });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Upload analysis failed', 'error');
      if (statusEl) statusEl.textContent = 'Upload failed';
      return;
    }
    if (statusEl) statusEl.textContent = `Analyzed ${file.name}`;
    renderResearchResult(data);
    showToast(`Extracted & analyzed ${file.name}`, 'success');
  } catch (err) {
    showToast(`File upload error: ${err}`, 'error');
  }
}

async function analyzeFilingText() {
  const text = (document.getElementById('filing-text') && document.getElementById('filing-text').value.trim()) || '';
  if (!text) {
    showToast('Paste corporate filing text or upload a PDF first', 'warning');
    return;
  }
  const btn = document.getElementById('btn-analyze-filing');
  const company = (document.getElementById('filing-company-input') && document.getElementById('filing-company-input').value.trim()) || 'NSE Listed Company';
  const lang = (document.getElementById('research-lang') && document.getElementById('research-lang').value) || 'en';

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Analyzing...';
  }
  try {
    const res = await fetch('/api/v1/research/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        document_text: text,
        company_name: company,
        announcement_type: 'Corporate Filing',
        language: lang,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Filing analysis failed', 'error');
      return;
    }
    renderResearchResult(data);
    showToast(`Filing analyzed for ${data.company_name}`, 'success');
  } catch (err) {
    showToast(`Research error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Analyze Filing';
    }
  }
}

async function analyzeInterviewTranscript() {
  const transcript = (document.getElementById('interview-transcript') && document.getElementById('interview-transcript').value.trim()) || '';
  if (!transcript) {
    showToast('Paste an interview or earnings call transcript first', 'warning');
    return;
  }
  const btn = document.getElementById('btn-analyze-interview');
  const lang = (document.getElementById('research-lang') && document.getElementById('research-lang').value) || 'en';

  if (btn) {
    btn.disabled = true;
    btn.textContent = 'Analyzing...';
  }
  try {
    const res = await fetch('/api/v1/research/interview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        company_name: (document.getElementById('interview-company').value || 'NSE Listed Company').trim(),
        executive_name: (document.getElementById('interview-exec').value || 'Management').trim(),
        youtube_url: (document.getElementById('interview-url').value || '').trim() || null,
        transcript_text: transcript,
        language: lang,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Interview analysis failed', 'error');
      return;
    }
    renderResearchResult(data);
    showToast(`Interview analyzed for ${data.company_name}`, 'success');
  } catch (err) {
    showToast(`Interview error: ${err}`, 'error');
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = 'Analyze Interview';
    }
  }
}

function renderResearchResult(data) {
  if (!data) return;
  document.getElementById('res-company').textContent = `${data.company_name} · ${data.announcement_type}`;

  const bps = data.financial_metrics && data.financial_metrics.ebitda_margin_delta_bps;
  const badge = document.getElementById('res-margin-badge');
  if (badge) {
    if (bps !== null && bps !== undefined) {
      badge.textContent = `${bps >= 0 ? '+' : ''}${bps} bps EBITDA`;
      badge.className = bps >= 0
        ? 'px-2 py-0.5 rounded font-mono text-[11px] font-semibold bg-emerald-500/15 text-emerald-400'
        : 'px-2 py-0.5 rounded font-mono text-[11px] font-semibold bg-rose-500/15 text-rose-300';
    } else {
      badge.textContent = 'Margin Extracted';
      badge.className = 'px-2 py-0.5 rounded font-mono text-[11px] font-semibold bg-blue-500/15 text-blue-300';
    }
  }

  document.getElementById('res-margin-impact').textContent = data.margin_impact || data.executive_summary || '';

  const guidEl = document.getElementById('res-guidance');
  if (guidEl) {
    guidEl.innerHTML = '';
    const items = (data.management_guidance && data.management_guidance.length)
      ? data.management_guidance
      : (data.key_takeaways || []);
    items.forEach((g) => {
      const li = document.createElement('li');
      li.className = 'flex items-start gap-2 text-xs text-slate-300 leading-relaxed';
      const dot = document.createElement('span');
      dot.className = 'w-1.5 h-1.5 rounded-full bg-blue-400 mt-1.5 flex-shrink-0';
      const txt = document.createElement('span');
      txt.textContent = g;
      li.append(dot, txt);
      guidEl.appendChild(li);
    });
  }

  const langNames = { en: 'English', hi: 'Hindi (हिन्दी)', gu: 'Gujarati (ગુજરાતી)', mr: 'Marathi (मराठी)' };
  document.getElementById('res-lang-title').textContent = `Summary · ${langNames[data.language] || 'English'}`;
  document.getElementById('res-model-badge').textContent = data.model || 'gemini-research';
  renderMarkdownInto(document.getElementById('res-vernacular'), data.vernacular_summary || data.executive_summary || '');
}
