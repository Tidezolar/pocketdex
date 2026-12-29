// Chat page: message stream, live streaming, history paging, composer, approvals.

import { api } from '../api.js';
import {
  esc, icon, toast, openSheet, openTextPrompt, openLightbox, copyText,
  confirmSheet,
} from '../ui.js';
import { renderMarkdown, enhanceMarkdown } from '../markdown.js';
import { navigate, chatUrl, projectUrl } from '../router.js';

const PAGE_LIMIT = 8;
const MAX_ATTACH = 8;
const MAX_FILES = 4;
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
const SEARCH_DEBOUNCE_MS = 160;
const MENU_LIMIT = 30;
const SLASH_COMMANDS = [
  { id: 'model', label: '/model', hint: '切换模型与推理强度', keywords: 'model 模型 推理' },
  { id: 'review', label: '/review', hint: '审查当前未提交改动', keywords: 'review 审查 代码审查' },
  { id: 'compact', label: '/compact', hint: '压缩当前对话上下文', keywords: 'compact 压缩 上下文' },
  { id: 'mention', label: '/mention', hint: '引用项目文件（等同输入 @）', keywords: 'mention 文件 引用' },
];
const EFFORT_LABELS = {
  minimal: '最低', low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultra: '超高',
};

function formatBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10240 ? 1 : 0)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function skillMarkerPresent(text, name) {
  if (!text || !name) return false;
  return new RegExp(`\\$${escapeRegExp(name)}(?![A-Za-z0-9_:-])`).test(text);
}

export function ChatPage({ root, params, ctx }) {
  let threadId = params.id || null;
  const newCwd = params.cwd || null;
  let cwd = newCwd;
  if (!threadId && !cwd) {
    navigate('/', { replace: true });
    return { unmount() {} };
  }

  let thread = null;
  let running = false;
  let activeTurnId = null;
  let lastTurnStatus = null;
  let deleting = false;
  let blocks = [];
  const blockMap = new Map();
  const blockEls = new Map();
  let nextCursor = null;
  let hasMore = false;
  let loadingMore = false;
  let sending = false;
  let attachments = [];
  let skillsCache = null;
  let skillsLoading = false;
  let skillsError = '';
  let skillsErrorAt = 0;
  let modelsCache = null;
  let selectedModel = null;
  const pickedSkills = new Map();
  let menu = null;
  let searchTimer = null;
  let searchSeq = 0;
  let appServerConnected = true;
  let socketState = ctx.socket ? ctx.socket.state : 'connecting';
  let approvalSheet = null;
  let approvalId = null;
  let destroyed = false;
  const timers = new Set();
  const dirtyStreams = new Set();
  let streamTimer = null;

  root.innerHTML = `
    <div class="page chat-page">
      <header class="topbar chat-topbar">
        <button class="icon-btn" id="btn-back" aria-label="返回">${icon('back', 22)}</button>
        <div class="chat-head">
          <div class="chat-crumb" id="chat-crumb"></div>
          <div class="chat-title" id="chat-title">加载中…</div>
        </div>
        <div class="chat-status" id="chat-status"></div>
        <button class="icon-btn" id="btn-more" aria-label="更多操作">${icon('more', 20)}</button>
      </header>
      <div class="banner" id="banner" hidden></div>
      <main class="chat-messages" id="messages">
        <div class="load-top" id="load-top"></div>
        <div class="empty-chat" id="empty-chat" hidden></div>
        <div class="msg-list" id="msg-list"></div>
      </main>
      <button class="scroll-bottom" id="scroll-bottom" hidden aria-label="回到底部">↓</button>
      <footer class="composer" id="composer">
        <div class="composer-pop" id="composer-pop" hidden></div>
        <div class="composer-meta" id="composer-meta" hidden></div>
        <div class="attach-strip" id="attach-strip" hidden></div>
        <div class="composer-row">
          <button class="icon-btn attach-btn" id="btn-attach" aria-label="添加附件">${icon('paperclip', 22)}</button>
          <input type="file" id="file-input" multiple hidden>
          <textarea id="chat-input" rows="1" placeholder="给 Codex 发消息…" enterkeyhint="send" autocomplete="off" autocapitalize="sentences"></textarea>
          <button class="round-btn stop" id="btn-stop" aria-label="中断任务" hidden>${icon('stop', 18)}</button>
          <button class="round-btn send" id="btn-send" aria-label="发送">${icon('send', 20)}</button>
        </div>
      </footer>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const messagesEl = $('#messages');
  const listEl = $('#msg-list');
  const loadTopEl = $('#load-top');
  const emptyEl = $('#empty-chat');
  const crumbEl = $('#chat-crumb');
  const titleEl = $('#chat-title');
  const statusEl = $('#chat-status');
  const bannerEl = $('#banner');
  const inputEl = $('#chat-input');
  const sendBtn = $('#btn-send');
  const stopBtn = $('#btn-stop');
  const attachBtn = $('#btn-attach');
  const fileInput = $('#file-input');
  const attachStrip = $('#attach-strip');
  const composerPop = $('#composer-pop');
  const composerMeta = $('#composer-meta');
  const scrollBottomBtn = $('#scroll-bottom');
  const pageEl = root.querySelector('.chat-page');
  const composerEl = $('#composer');
  let composerObserver = null;
  if ('ResizeObserver' in window) {
    composerObserver = new ResizeObserver(() => {
      pageEl.style.setProperty('--composer-h', `${composerEl.offsetHeight}px`);
    });
    composerObserver.observe(composerEl);
  }
  pageEl.style.setProperty('--composer-h', `${composerEl.offsetHeight}px`);

  // -- helpers ---------------------------------------------------------
  function setTimer(fn, ms) {
    const id = setTimeout(() => { timers.delete(id); if (!destroyed) fn(); }, ms);
    timers.add(id);
    return id;
  }

  function isNearBottom() {
    return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 140;
  }

  function scrollToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
    scrollBottomBtn.hidden = true;
  }

  function maybeAutoScroll() {
    if (isNearBottom()) scrollToBottom();
    else scrollBottomBtn.hidden = false;
  }

  function projectName() {
    const value = (thread && thread.cwd) || cwd || '';
    const parts = value.split('/').filter(Boolean);
    return parts.length ? parts[parts.length - 1] : '';
  }

  function currentBasePath() {
    return (thread && thread.cwd) || cwd || '';
  }

  function updateHeader() {
    const crumb = projectName();
    const title = (thread && thread.title) || '新对话';
    crumbEl.textContent = crumb || 'PocketDex';
    titleEl.textContent = title;
    const displayThread = { status: thread && thread.status, last_turn_status: lastTurnStatus };
    statusEl.innerHTML = running
      ? '<span class="status-chip running"><span class="spinner"></span>运行中</span>'
      : statusChipFor(lastTurnStatus);
    updateComposer();
    updateBanner();
  }

  function statusChipFor(status) {
    if (status === 'failed') return '<span class="status-chip failed">⚠️ 失败</span>';
    if (status === 'interrupted') return '<span class="status-chip interrupted">⏸️ 已中断</span>';
    if (status === 'completed') return '<span class="status-chip done">已完成</span>';
    return '<span class="status-chip idle">空闲</span>';
  }

  function updateBanner() {
    let text = '';
    if (socketState !== 'connected') text = '连接已断开，正在重连…';
    else if (!appServerConnected) text = 'Codex app-server 未连接，正在重试…';
    if (text) { bannerEl.textContent = text; bannerEl.hidden = false; }
    else { bannerEl.hidden = true; }
  }

  function updateComposer() {
    const hasText = !!inputEl.value.trim();
    const uploading = attachments.some((a) => a.uploading);
    const readyAttachments = attachments.filter((a) => a.assetId).length;
    sendBtn.disabled = sending || uploading || (!hasText && !readyAttachments);
    sendBtn.classList.toggle('ready', !sendBtn.disabled);
    stopBtn.hidden = !running;
    inputEl.placeholder = running ? '补充要求，引导当前任务…' : '给 Codex 发消息…';
    updateComposerMeta();
  }

  function updateComposerMeta() {
    if (!selectedModel) {
      composerMeta.hidden = true;
      composerMeta.innerHTML = '';
      return;
    }
    const effortLabel = EFFORT_LABELS[selectedModel.effort] || selectedModel.effort || '';
    composerMeta.hidden = false;
    composerMeta.innerHTML = `<button type="button" class="model-pill" data-open-models>${icon('spark', 13)}<span>${esc(selectedModel.displayName || selectedModel.id)}${effortLabel ? ` · ${esc(effortLabel)}` : ''}</span></button>`;
  }

  function autosize() {
    inputEl.style.height = 'auto';
    inputEl.style.height = `${Math.min(inputEl.scrollHeight, 136)}px`;
  }

  function updateEmptyState() {
    if (threadId) { emptyEl.hidden = true; return; }
    emptyEl.hidden = blocks.length > 0;
    if (!blocks.length) {
      emptyEl.innerHTML = `
        <div class="empty-chat-icon">${icon('chat', 26)}</div>
        <div class="empty-chat-title">在 ${esc(projectName() || '项目')} 中开始新对话</div>
        <div class="empty-chat-sub">发送文字、图片或任意文件；输入 / 选择技能，输入 @ 引用项目文件。</div>`;
    }
  }

  function renderLoadTop() {
    if (!threadId) { loadTopEl.innerHTML = ''; return; }
    if (loadingMore) loadTopEl.innerHTML = '<div class="list-loading"><span class="spinner"></span>加载更早消息…</div>';
    else if (hasMore && blocks.length) loadTopEl.innerHTML = '<button class="load-more-btn" type="button">加载更早消息</button>';
    else if (blocks.length) loadTopEl.innerHTML = '<div class="load-end">已到最早内容</div>';
    else loadTopEl.innerHTML = '';
  }

  // -- block rendering -------------------------------------------------
  function statusLabel(status) {
    if (status === 'inProgress') return '运行中';
    if (status === 'completed') return '完成';
    if (status === 'failed') return '失败';
    if (status === 'declined') return '已拒绝';
    return status || '';
  }

  function cleanReasoningText(text) {
    return String(text || '')
      .replace(/\*\*/g, '')
      .replace(/^[\s>*#`_-]+/, '')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function reasoningLinesFrom(parts) {
    const out = [];
    for (const part of parts || []) {
      for (const line of String(part || '').split('\n')) {
        const clean = cleanReasoningText(line);
        if (clean && !out.includes(clean)) out.push(clean);
      }
    }
    return out;
  }

  function reasoningSteps(block) {
    const steps = [];
    for (const entry of block.entries || []) {
      for (const line of entry.lines || []) {
        if (line && !steps.includes(line)) steps.push(line);
      }
    }
    return steps;
  }

  function reasoningLabel(block) {
    if (block.streaming) return '思考中…';
    const count = reasoningSteps(block).length;
    return count > 1 ? `思考过程 · ${count} 步` : '思考过程';
  }

  function reasoningBodyHtml(block) {
    const steps = reasoningSteps(block);
    const parts = [];
    if (steps.length) {
      parts.push(`<ul class="reasoning-steps">${steps.map((step) => `<li>${esc(step)}</li>`).join('')}</ul>`);
    }
    if (block.streaming && block.draft && block.draft.trim()) {
      const draft = cleanReasoningText(block.draft) || block.draft.trim();
      parts.push(`<div class="reasoning-draft">${esc(draft)}</div>`);
    }
    return parts.join('') || '<div class="reasoning-draft">…</div>';
  }

  function renderAssistantBody(md, block) {
    if (!md) return;
    if (block.streaming) {
      // 流式输出期间只更新纯文本，避免每个增量都重跑 Markdown/高亮解析；
      // 完成后由 fillBlock 统一渲染一次 Markdown。
      md.classList.add('streaming-md');
      md.textContent = block.streamText ?? block.text ?? '';
      const cursor = document.createElement('span');
      cursor.className = 'stream-cursor';
      md.appendChild(cursor);
      return;
    }
    md.classList.remove('streaming-md');
    md.innerHTML = renderMarkdown(block.text || '');
    enhanceMarkdown(md, { basePath: currentBasePath() });
  }

  function detailsBodyHtml(block) {
    if (block.type === 'file_change') {
      const changes = block.changes || [];
      return changes.map((change) => `
        <div class="file-item">
          <div class="file-path"><span class="file-kind kind-${esc(change.kind)}">${esc(change.kind === 'add' ? '新增' : change.kind === 'delete' ? '删除' : '修改')}</span><code>${esc(change.path)}</code></div>
          ${change.diff ? `<pre class="file-diff">${esc(change.diff)}</pre>` : ''}
        </div>`).join('');
    }
    if (block.type === 'tool') {
      return `${block.detail ? `<pre class="tool-cmd">${esc(block.detail)}</pre>` : ''}${block.error ? `<div class="tool-error">${esc(block.error)}</div>` : ''}`;
    }
    if (block.type === 'web_search') {
      return `<pre class="tool-cmd">${esc(block.query || '')}</pre>${block.url ? `<a class="tool-link" href="${esc(block.url)}" target="_blank" rel="noopener noreferrer">${esc(block.url)}</a>` : ''}`;
    }
    return '';
  }

  function splitUserAttachments(text, files) {
    const attached = Array.isArray(files) ? files.slice() : [];
    let body = typeof text === 'string' ? text : '';
    const marker = '[已上传附件，请直接读取]';
    const idx = body.lastIndexOf(marker);
    if (idx !== -1) {
      const tail = body.slice(idx + marker.length).trim();
      const lines = tail ? tail.split(/\r?\n/).filter((line) => line.trim()) : [];
      const isUploadBlock = lines.length > 0 && lines.every((line) => line.startsWith('@.pocketdex/uploads/'));
      if (isUploadBlock) {
        body = body.slice(0, idx).replace(/\s+$/, '');
        for (const ref of lines) {
          const raw = (ref.split('/').pop() || ref.replace(/^@/, '')).replace(/^\d{8}-\d{6}-[0-9a-f]{4}-/i, '');
          attached.push({ name: raw });
        }
      }
    }
    return { text: body, files: attached };
  }

  function blockHtml(block) {
    const type = block.type;
    if (type === 'user') {
      const userView = splitUserAttachments(block.text, block.files);
      return `<div class="msg msg-user">
        ${block.images && block.images.length ? `<div class="msg-images">${block.images.map((url) => `<img src="${esc(url)}" alt="" loading="lazy">`).join('')}</div>` : ''}
        ${userView.files.length ? `<div class="msg-files">${userView.files.map((file) => `<span class="msg-file-chip">${icon('file', 14)}<span>${esc(typeof file === 'string' ? file : file.name)}</span></span>`).join('')}</div>` : ''}
        ${userView.text ? `<div class="msg-text">${esc(userView.text).replace(/\n/g, '<br>')}</div>` : ''}
        ${block.pending ? '<div class="pending-tag">发送中…</div>' : ''}
      </div>`;
    }
    if (type === 'assistant') {
      return `<div class="msg msg-assistant">
        <div class="msg-role">Codex</div>
        <div class="md"></div>
        <div class="msg-actions"><button class="mini-btn" type="button" data-copy="1">${icon('copy', 13)}<span>复制</span></button></div>
      </div>`;
    }
    if (type === 'reasoning') {
      const openAttr = block.open ? ' open' : '';
      return `<details class="reasoning"${openAttr}>
        <summary><span class="reasoning-ic">✦</span><span class="reasoning-label">${esc(reasoningLabel(block))}</span></summary>
        <div class="reasoning-body">${reasoningBodyHtml(block)}</div>
      </details>`;
    }
    if (type === 'command') {
      const status = block.status || '';
      const open = block.open !== undefined ? block.open : (status === 'inProgress' || status === 'failed' || status === 'declined');
      const cmdFirst = (block.command || '').split('\n')[0];
      return `<details class="tool-card command status-${esc(status)}"${open ? ' open' : ''}>
        <summary>
          <span class="tool-icon">${icon('terminal', 15)}</span>
          <span class="tool-main"><span class="tool-title">${status === 'inProgress' ? '正在运行命令' : '运行命令'}</span><code class="tool-cmd-preview">${esc(cmdFirst)}</code></span>
          <span class="tool-state">${esc(statusLabel(status))}</span>
          <span class="tool-chevron">${icon('right', 14)}</span>
        </summary>
        <div class="tool-body"></div>
      </details>`;
    }
    if (type === 'file_change') {
      const changes = block.changes || [];
      return `<details class="tool-card files status-${esc(block.status || '')}"${block.open ? ' open' : ''}>
        <summary>
          <span class="tool-icon">${icon('edit', 15)}</span>
          <span class="tool-main"><span class="tool-title">修改文件</span><span class="tool-cmd-preview">${changes.length} 个文件</span></span>
          <span class="tool-state">${esc(statusLabel(block.status))}</span>
          <span class="tool-chevron">${icon('right', 14)}</span>
        </summary>
        <div class="tool-body"></div>
      </details>`;
    }
    if (type === 'tool') {
      return `<details class="tool-card tool status-${esc(block.status || '')}"${block.open ? ' open' : ''}>
        <summary>
          <span class="tool-icon">${icon('settings', 15)}</span>
          <span class="tool-main"><span class="tool-title">${esc(block.name || '工具调用')}</span></span>
          <span class="tool-state">${esc(statusLabel(block.status))}</span>
          <span class="tool-chevron">${icon('right', 14)}</span>
        </summary>
        <div class="tool-body"></div>
      </details>`;
    }
    if (type === 'web_search') {
      return `<details class="tool-card web"${block.open ? ' open' : ''}>
        <summary>
          <span class="tool-icon">${icon('search', 15)}</span>
          <span class="tool-main"><span class="tool-title">搜索网页</span><span class="tool-cmd-preview">${esc(block.query || '')}</span></span>
          <span class="tool-state">完成</span>
          <span class="tool-chevron">${icon('right', 14)}</span>
        </summary>
        <div class="tool-body"></div>
      </details>`;
    }
    if (type === 'image') {
      return block.url
        ? `<div class="msg-image"><img src="${esc(block.url)}" alt="${esc(block.alt || '图片')}" loading="lazy"></div>`
        : '<div class="sys-note">图片不可用或已失效</div>';
    }
    if (type === 'plan') {
      return `<div class="plan-card"><div class="plan-head">${icon('check', 14)}<span>计划</span></div><pre class="plan-text">${esc(block.text || '')}</pre></div>`;
    }
    if (type === 'note' || type === 'turn_note') {
      return `<div class="sys-note">${esc(block.text || '')}</div>`;
    }
    if (type === 'turn_error') {
      return `<div class="turn-error">${icon('warning', 16)}<div class="turn-error-text">${esc(block.message || '任务失败')}</div></div>`;
    }
    return '';
  }

  function populateDetails(block, details) {
    const body = details.querySelector('.tool-body');
    if (!body || body.dataset.filled === '1') return;
    body.dataset.filled = '1';
    if (block.type === 'command') {
      const cmd = `<pre class="tool-cmd">${esc(block.command || '')}</pre>`;
      if (block.output_deferred && !block.outputLoaded) {
        if (block.outputError) {
          body.innerHTML = `${cmd}<div class="tool-error">输出加载失败：${esc(block.outputError)} <button class="mini-btn" type="button" data-retry-output>重试</button></div>`;
          const retry = body.querySelector('[data-retry-output]');
          if (retry) {
            retry.addEventListener('click', () => {
              block.outputError = null;
              body.dataset.filled = '';
              body.innerHTML = '';
              populateDetails(block, details);
            });
          }
        } else {
          body.innerHTML = `${cmd}<div class="tool-loading"><span class="spinner"></span>正在加载输出…</div>`;
          ensureOutputDetail(block);
        }
      } else {
        body.innerHTML = `${cmd}<pre class="cmd-out">${esc(block.output || '')}</pre>`;
      }
      return;
    }
    body.innerHTML = detailsBodyHtml(block);
  }

  function ensureOutputDetail(block) {
    if (block.outputLoading || block.outputLoaded || !block.output_deferred) return;
    const refresh = () => {
      const el = blockEls.get(block.id);
      const details = el && el.querySelector('details');
      const body = el && el.querySelector('.tool-body');
      if (body) {
        body.dataset.filled = '';
        body.innerHTML = '';
      }
      if (details && details.open) populateDetails(block, details);
    };
    if (!threadId || !block.turn_id || !block.id) {
      block.outputError = '缺少步骤信息，无法加载输出';
      refresh();
      return;
    }
    block.outputLoading = true;
    api.item(threadId, block.turn_id, block.id).then((res) => {
      if (destroyed) return;
      const item = (res && res.item) || res || {};
      block.outputLoading = false;
      block.outputLoaded = true;
      block.output_deferred = false;
      block.outputError = null;
      block.output = typeof item.output === 'string' ? item.output : '';
      block.truncated = !!item.truncated;
      refresh();
    }).catch((error) => {
      if (destroyed) return;
      block.outputLoading = false;
      block.outputError = (error && error.message) || '加载失败';
      refresh();
    });
  }

  function bindBlock(block, el) {
    el.querySelectorAll('details').forEach((details) => {
      if (block.type === 'reasoning') {
        if (block.open === undefined) block.open = false;
      } else {
        if (block.open === undefined) block.open = details.open;
        if (details.open) populateDetails(block, details);
      }
      details.addEventListener('toggle', () => {
        block.open = details.open;
        if (details.open && block.type !== 'reasoning') populateDetails(block, details);
      });
    });
    el.querySelectorAll('img').forEach((img) => {
      img.addEventListener('click', () => openLightbox(img.currentSrc || img.src, img.alt || ''));
    });
    if (block.type === 'assistant') {
      const md = el.querySelector('.md');
      if (md) renderAssistantBody(md, block);
      const copyBtn = el.querySelector('[data-copy]');
      if (copyBtn) {
        copyBtn.addEventListener('click', async () => {
          const ok = await copyText(block.streaming ? (block.streamText ?? block.text ?? '') : (block.text || ''));
          toast(ok ? '已复制回复' : '复制失败', ok ? 'success' : 'error');
        });
      }
    }
  }

  function fillBlock(block, el) {
    if (!el) return;
    el.className = `block block-${String(block.type).replace(/_/g, '-')}`;
    el.innerHTML = blockHtml(block);
    bindBlock(block, el);
  }

  function createBlockEl(block) {
    const el = document.createElement('div');
    el.dataset.id = block.id || '';
    fillBlock(block, el);
    return el;
  }

  function mountBlock(block) {
    const el = createBlockEl(block);
    blockEls.set(block.id, el);
    listEl.appendChild(el);
    return el;
  }

  function addBlock(block) {
    const stick = isNearBottom();
    const existing = blockMap.get(block.id);
    if (existing) {
      Object.assign(existing, block);
      fillBlock(existing, blockEls.get(existing.id));
    } else {
      blockMap.set(block.id, block);
      blocks.push(block);
      mountBlock(block);
    }
    updateEmptyState();
    if (stick) scrollToBottom(); else maybeAutoScroll();
  }

  function getOrCreateReasoningBlock(turnId) {
    const key = turnId || 'current';
    const id = `reasoning:${key}`;
    let block = blockMap.get(id);
    if (!block) {
      block = {
        id, type: 'reasoning', turnId: turnId || null,
        entries: [], draft: '', activeItemId: null, open: false, streaming: true,
      };
      blockMap.set(id, block);
      blocks.push(block);
      mountBlock(block);
      updateEmptyState();
    }
    return block;
  }

  function upsertReasoningEntry(block, itemId, summary) {
    const lines = reasoningLinesFrom(summary || []);
    if (!lines.length) return false;
    const key = itemId || `draft:${lines[0]}`;
    const entry = { key, lines };
    const index = (block.entries || []).findIndex((item) => item.key === key);
    if (!block.entries) block.entries = [];
    if (index >= 0) block.entries[index] = entry;
    else block.entries.push(entry);
    if (block.activeItemId === itemId) {
      block.activeItemId = null;
      block.draft = '';
    }
    return true;
  }

  function refreshReasoningBlock(block) {
    const el = blockEls.get(block.id);
    if (!el) return;
    const label = el.querySelector('.reasoning-label');
    if (label) label.textContent = reasoningLabel(block);
    const body = el.querySelector('.reasoning-body');
    if (body) body.innerHTML = reasoningBodyHtml(block);
  }

  function mergeReasoningItem(turnId, item, streaming) {
    if (!item || item.type !== 'reasoning') return;
    const block = getOrCreateReasoningBlock(turnId || item.turn_id);
    block.streaming = !!streaming;
    upsertReasoningEntry(block, item.id, item.summary || []);
    refreshReasoningBlock(block);
  }

  function syncTurnReasoning(turn) {
    if (!turn || !turn.id) return;
    const entries = [];
    for (const item of turn.items || []) {
      if (!item || item.type !== 'reasoning') continue;
      const lines = reasoningLinesFrom(item.summary || []);
      if (lines.length) entries.push({ key: item.id, lines });
    }
    if (!entries.length) return;
    const id = `reasoning:${turn.id}`;
    let block = blockMap.get(id);
    if (!block) {
      block = { id, type: 'reasoning', turnId: turn.id, entries, draft: '', activeItemId: null, open: false, streaming: false };
      blockMap.set(id, block);
      blocks.push(block);
      mountBlock(block);
      updateEmptyState();
    } else {
      block.entries = entries;
      block.draft = '';
      block.activeItemId = null;
      block.streaming = false;
      refreshReasoningBlock(block);
    }
  }

  function applyCompleteItem(item, turnId) {
    if (item.type === 'reasoning') {
      mergeReasoningItem(turnId || item.turn_id, item, running);
      return;
    }
    const stick = isNearBottom();
    const old = blockMap.get(item.id);
    const incoming = turnId ? { ...item, turn_id: turnId } : { ...item };
    if (old) {
      const openState = old.open;
      Object.assign(old, incoming);
      old.streaming = false;
      delete old.streamText;
      delete old.summaryText;
      if (item.type === 'command') {
        old.output_deferred = false;
        old.outputLoading = false;
        old.outputLoaded = true;
        old.outputError = null;
      }
      if (openState !== undefined) old.open = openState;
      fillBlock(old, blockEls.get(old.id));
    } else {
      const block = { ...incoming };
      if (item.type === 'command') block.outputLoaded = true;
      blockMap.set(block.id, block);
      blocks.push(block);
      mountBlock(block);
    }
    updateEmptyState();
    if (stick) scrollToBottom(); else maybeAutoScroll();
  }

  function applyStartItem(item, turnId) {
    if (item.type === 'reasoning') {
      mergeReasoningItem(turnId || item.turn_id, item, true);
      return;
    }
    const stick = isNearBottom();
    const extra = turnId ? { turn_id: turnId } : {};
    let block = blockMap.get(item.id);
    if (block) {
      const openState = block.open;
      const previousOutput = block.output;
      Object.assign(block, item, extra);
      if (item.type === 'assistant') { block.streaming = true; block.streamText = item.text || ''; }
      if (item.type === 'command') { block.streaming = true; block.output = previousOutput || item.output || ''; block.output_deferred = false; }
      if (openState !== undefined) block.open = openState;
      fillBlock(block, blockEls.get(block.id));
    } else {
      block = { ...item, ...extra };
      if (item.type === 'assistant') { block.streaming = true; block.streamText = item.text || ''; }
      if (item.type === 'command') { block.streaming = true; block.output = item.output || ''; block.output_deferred = false; }
      blockMap.set(block.id, block);
      blocks.push(block);
      mountBlock(block);
    }
    updateEmptyState();
    if (stick) scrollToBottom(); else maybeAutoScroll();
  }

  function removeBlock(id) {
    const block = blockMap.get(id);
    if (!block) return;
    blockMap.delete(id);
    blocks = blocks.filter((item) => item.id !== id);
    const el = blockEls.get(id);
    if (el) el.remove();
    blockEls.delete(id);
  }

  function removeOptimisticUser() {
    for (const [id, block] of [...blockMap.entries()]) {
      if (block.type === 'user' && block.pending) removeBlock(id);
    }
  }

  function updateStreamingDom(block) {
    const el = blockEls.get(block.id);
    if (!el) return;
    if (block.type === 'assistant') {
      const md = el.querySelector('.md');
      if (md) renderAssistantBody(md, block);
    } else if (block.type === 'reasoning') {
      refreshReasoningBlock(block);
    } else if (block.type === 'command') {
      const out = el.querySelector('.cmd-out');
      if (out) out.textContent = block.output || '';
    }
  }

  function scheduleStreamUpdate(block) {
    dirtyStreams.add(block);
    if (streamTimer) return;
    streamTimer = setTimer(() => {
      streamTimer = null;
      const items = [...dirtyStreams];
      dirtyStreams.clear();
      for (const item of items) updateStreamingDom(item);
      maybeAutoScroll();
    }, 80);
  }

  function ensureTurnMarker(turn) {
    if (turn.status === 'failed') {
      const id = `turnerr:${turn.id}`;
      const block = { id, type: 'turn_error', message: turn.error || '任务失败' };
      if (blockMap.has(id)) { Object.assign(blockMap.get(id), block); fillBlock(blockMap.get(id), blockEls.get(id)); }
      else addBlock(block);
    } else if (turn.status === 'interrupted') {
      const id = `turnnote:${turn.id}`;
      const block = { id, type: 'turn_note', text: '已中断' };
      if (blockMap.has(id)) { Object.assign(blockMap.get(id), block); fillBlock(blockMap.get(id), blockEls.get(id)); }
      else addBlock(block);
    }
  }

  function blocksFromTurns(turns) {
    const out = [];
    for (const turn of turns || []) {
      let reasoningBlock = null;
      for (const item of turn.items || []) {
        if (item.type === 'reasoning') {
          const lines = reasoningLinesFrom(item.summary || []);
          if (!lines.length) continue;
          if (!reasoningBlock) {
            reasoningBlock = {
              id: `reasoning:${turn.id}`, type: 'reasoning', turnId: turn.id,
              entries: [], draft: '', activeItemId: null, open: false, streaming: false,
            };
            out.push(reasoningBlock);
          }
          reasoningBlock.entries.push({ key: item.id, lines });
          continue;
        }
        out.push({ ...item, turn_id: turn.id });
      }
      if (turn.status === 'failed') out.push({ id: `turnerr:${turn.id}`, type: 'turn_error', message: turn.error || '任务失败' });
      else if (turn.status === 'interrupted') out.push({ id: `turnnote:${turn.id}`, type: 'turn_note', text: '已中断' });
    }
    return out;
  }

  function prependBlocks(list) {
    const fragment = document.createDocumentFragment();
    const fresh = [];
    for (const block of list) {
      if (!block.id || blockMap.has(block.id)) continue;
      blockMap.set(block.id, block);
      blocks.push(block);
      fresh.push(block);
      const el = createBlockEl(block);
      blockEls.set(block.id, el);
      fragment.appendChild(el);
    }
    if (fresh.length) {
      // keep `blocks` chronological (older page goes in front)
      const freshSet = new Set(fresh);
      blocks = [...fresh, ...blocks.filter((item) => !freshSet.has(item))];
      listEl.insertBefore(fragment, listEl.firstChild);
    }
    updateEmptyState();
  }

  function resetBlocks() {
    blocks = [];
    blockMap.clear();
    blockEls.clear();
    dirtyStreams.clear();
    if (streamTimer) {
      clearTimeout(streamTimer);
      timers.delete(streamTimer);
      streamTimer = null;
    }
    listEl.innerHTML = '';
  }

  function renderTurns(turns) {
    resetBlocks();
    const fragment = document.createDocumentFragment();
    for (const block of blocksFromTurns(turns)) {
      if (!block.id || blockMap.has(block.id)) continue;
      blockMap.set(block.id, block);
      blocks.push(block);
      const el = createBlockEl(block);
      blockEls.set(block.id, el);
      fragment.appendChild(el);
    }
    listEl.appendChild(fragment);
  }

  // -- data loading ----------------------------------------------------
  async function loadInitial() {
    loadTopEl.innerHTML = '<div class="list-loading"><span class="spinner"></span>正在加载对话…</div>';
    updateEmptyState();
    if (!threadId) {
      crumbEl.textContent = projectName() || 'PocketDex';
      titleEl.textContent = '新对话';
      loadTopEl.innerHTML = '';
      updateEmptyState();
      updateHeader();
      return;
    }
    try {
      const [threadRes, turnsRes, approvalsRes] = await Promise.all([
        api.thread(threadId),
        api.turns(threadId, { limit: PAGE_LIMIT, lite: true }),
        api.approvals(threadId).catch(() => ({ approvals: [] })),
      ]);
      if (destroyed) return;
      thread = threadRes.thread;
      cwd = thread.cwd || cwd;
      activeTurnId = threadRes.active_turn_id || null;
      running = !!activeTurnId;
      nextCursor = turnsRes.next_cursor || null;
      hasMore = !!nextCursor;
      const turns = turnsRes.turns || [];
      const lastTurn = turns[turns.length - 1];
      lastTurnStatus = lastTurn ? lastTurn.status : null;
      renderTurns(turns);
      renderLoadTop();
      updateEmptyState();
      updateHeader();
      scrollToBottom();
      const pending = (approvalsRes.approvals || [])[0];
      if (pending) showApproval(pending);
    } catch (error) {
      if (destroyed) return;
      loadTopEl.innerHTML = `<div class="load-error">${esc(error.message || '加载失败')}<button type="button" class="mini-btn" id="retry-load">重试</button></div>`;
      const retry = root.querySelector('#retry-load');
      if (retry) retry.addEventListener('click', () => loadInitial());
      toast(error.message || '加载对话失败', 'error');
    }
  }

  async function loadOlder() {
    if (!threadId || !hasMore || loadingMore || !nextCursor) return;
    loadingMore = true;
    renderLoadTop();
    const beforeHeight = messagesEl.scrollHeight;
    const beforeTop = messagesEl.scrollTop;
    try {
      const res = await api.turns(threadId, { cursor: nextCursor, limit: PAGE_LIMIT, lite: true });
      if (destroyed) return;
      prependBlocks(blocksFromTurns(res.turns || []));
      nextCursor = res.next_cursor || null;
      hasMore = !!nextCursor;
    } catch (error) {
      toast(error.message || '加载更早消息失败', 'error');
    } finally {
      loadingMore = false;
      if (!destroyed) {
        renderLoadTop();
        messagesEl.scrollTop = beforeTop + (messagesEl.scrollHeight - beforeHeight);
      }
    }
  }

  async function reloadThread() {
    if (!threadId) return;
    try {
      const res = await api.thread(threadId);
      if (destroyed) return;
      thread = res.thread;
      activeTurnId = res.active_turn_id || null;
      running = !!activeTurnId;
      updateHeader();
    } catch (error) { toast(error.message, 'error'); }
  }

  async function refreshThreadQuietly() {
    if (!threadId) return;
    try {
      const res = await api.thread(threadId);
      if (destroyed) return;
      thread = res.thread;
      if (res.active_turn_id) { running = true; activeTurnId = res.active_turn_id; }
      updateHeader();
    } catch { /* ignore */ }
  }

  async function resync() {
    if (!threadId) return;
    try {
      const [threadRes, turnsRes] = await Promise.all([
        api.thread(threadId),
        api.turns(threadId, { limit: PAGE_LIMIT, lite: true }),
      ]);
      if (destroyed) return;
      thread = threadRes.thread;
      cwd = thread.cwd || cwd;
      activeTurnId = threadRes.active_turn_id || null;
      running = !!activeTurnId;
      nextCursor = turnsRes.next_cursor || null;
      hasMore = !!nextCursor;
      const turns = turnsRes.turns || [];
      const lastTurn = turns[turns.length - 1];
      lastTurnStatus = lastTurn ? lastTurn.status : lastTurnStatus;
      renderTurns(turns);
      renderLoadTop();
      updateEmptyState();
      updateHeader();
      scrollToBottom();
    } catch { /* keep current view */ }
  }

  // -- socket events ---------------------------------------------------
  function handleDelta(event) {
    const id = event.item_id;
    if (!id) return;
    let block = blockMap.get(id);
    if (event.kind === 'text') {
      if (!block) {
        block = { id, type: 'assistant', text: '', phase: null, streaming: true, streamText: '' };
        blockMap.set(id, block); blocks.push(block); mountBlock(block); updateEmptyState();
      }
      block.streaming = true;
      block.streamText = (block.streamText ?? block.text ?? '') + (event.delta || '');
      scheduleStreamUpdate(block);
    } else if (event.kind === 'reasoning') {
      const turnKey = event.turn_id || id;
      const groupId = `reasoning:${turnKey}`;
      let group = blockMap.get(groupId);
      if (!group) {
        group = {
          id: groupId, type: 'reasoning', turnId: event.turn_id || null,
          entries: [], draft: '', activeItemId: null, open: false, streaming: true,
        };
        blockMap.set(groupId, group);
        blocks.push(group);
        mountBlock(group);
        updateEmptyState();
      }
      if (group.activeItemId && group.activeItemId !== id) group.draft = '';
      group.activeItemId = id;
      group.streaming = true;
      group.draft = (group.draft || '') + (event.delta || '');
      scheduleStreamUpdate(group);
    } else if (event.kind === 'command_output') {
      if (!block) return;
      block.output = (block.output || '') + (event.delta || '');
      // 输出拼接由 scheduleStreamUpdate 合批更新到 DOM，避免每个字节触发重排。
      scheduleStreamUpdate(block);
    }
  }

  function finalizeStreamingBlocks() {
    for (const block of blocks) {
      if (!block.streaming) continue;
      block.streaming = false;
      if (block.type === 'assistant' && block.streamText !== undefined) {
        block.text = block.streamText;
        delete block.streamText;
        const el = blockEls.get(block.id);
        if (el) fillBlock(block, el);
      } else if (block.type === 'reasoning') {
        if (!(block.entries || []).length && block.draft) {
          upsertReasoningEntry(block, block.activeItemId || `draft:${Date.now()}`, [block.draft]);
        }
        block.draft = '';
        block.activeItemId = null;
        refreshReasoningBlock(block);
      } else if (block.type === 'command') {
        const el = blockEls.get(block.id);
        if (el) fillBlock(block, el);
      }
    }
  }

  function onSocketEvent(event) {
    if (!event || !event.type) return;
    const tid = event.thread_id || '';
    switch (event.type) {
      case 'connection':
        appServerConnected = !!event.app_server_connected;
        updateBanner();
        if (appServerConnected) refreshThreadQuietly();
        break;
      case 'thread.removed':
        if (tid !== threadId || deleting) break;
        toast('该对话已被删除', 'info');
        navigate((thread && thread.cwd) || cwd ? projectUrl((thread && thread.cwd) || cwd) : '/', { replace: true });
        break;
      case 'thread.status':
        if (tid !== threadId) break;
        if (event.status !== 'active') {
          running = false; activeTurnId = null;
        }
        if (thread) thread.status = event.status;
        updateHeader();
        break;
      case 'thread.name':
        if (tid !== threadId) break;
        if (thread) thread.title = event.name || thread.title;
        else thread = { title: event.name || '新对话' };
        updateHeader();
        break;
      case 'turn.started':
        if (tid !== threadId) break;
        running = true;
        activeTurnId = (event.turn && event.turn.id) || activeTurnId;
        lastTurnStatus = null;
        removeOptimisticUser();
        for (const item of (event.turn && event.turn.items) || []) applyStartItem(item, event.turn && event.turn.id);
        updateHeader();
        if (isNearBottom()) scrollToBottom();
        break;
      case 'item.started':
        if (tid !== threadId || !event.item) break;
        if (event.item.type === 'user') removeOptimisticUser();
        applyStartItem(event.item, event.turn_id);
        break;
      case 'item.delta':
        if (tid !== threadId) break;
        handleDelta(event);
        break;
      case 'item.completed':
        if (tid !== threadId || !event.item) break;
        if (event.item.type === 'user') removeOptimisticUser();
        applyCompleteItem(event.item, event.turn_id);
        break;
      case 'turn.completed': {
        if (tid !== threadId) break;
        const wasNearBottom = isNearBottom();
        running = false;
        activeTurnId = null;
        const turn = event.turn || {};
        syncTurnReasoning(turn);
        for (const item of turn.items || []) {
          if (!item || item.type === 'reasoning') continue;
          if (item.type === 'user') removeOptimisticUser();
          applyCompleteItem(item, turn.id);
        }
        finalizeStreamingBlocks();
        lastTurnStatus = turn.status || null;
        ensureTurnMarker(turn);
        // 完成时 Markdown 重新渲染可能改变高度，仍停留在底部，避免被“甩”到中间。
        if (wasNearBottom) scrollToBottom();
        if (approvalSheet && approvalId) { try { approvalSheet.close(); } catch { /* ignore */ } approvalSheet = null; approvalId = null; }
        updateHeader();
        refreshThreadQuietly();
        break;
      }
      case 'turn.error':
        if (tid !== threadId) break;
        if (event.will_retry) toast('请求出现波动，Codex 正在重试…', 'info');
        break;
      case 'turn.plan':
        if (tid !== threadId) break;
        applyPlan(event);
        break;
      case 'approval.requested':
        if (event.approval && event.approval.thread_id === threadId) showApproval(event.approval);
        break;
      case 'approval.resolved':
        if (event.id === approvalId) {
          if (approvalSheet) { try { approvalSheet.close(); } catch { /* ignore */ } }
          approvalSheet = null; approvalId = null;
        }
        break;
      default:
        break;
    }
  }

  function applyPlan(event) {
    const id = `plan:${event.turn_id || 'current'}`;
    const statusIcon = (status) => status === 'completed' ? '✓' : status === 'inProgress' ? '◐' : '○';
    const text = (event.plan || []).map((step) => `${statusIcon(step.status)} ${step.step}`).join('\n');
    if (!text) return;
    const block = { id, type: 'plan', text };
    if (blockMap.has(id)) {
      Object.assign(blockMap.get(id), block);
      fillBlock(blockMap.get(id), blockEls.get(id));
    } else addBlock(block);
  }

  function onSocketState(state) {
    socketState = state;
    updateBanner();
    if (state === 'connected' && threadId) resync();
  }

  // -- approvals -------------------------------------------------------
  function showApproval(approval) {
    if (approvalSheet && approvalId === approval.id) return;
    if (approvalSheet) { try { approvalSheet.close(); } catch { /* ignore */ } }
    approvalId = approval.id;
    const isCommand = approval.kind === 'command';
    const body = document.createElement('div');
    body.className = 'approval-card';
    body.innerHTML = `
      <div class="approval-kind">${isCommand ? 'Codex 请求执行命令' : 'Codex 请求修改文件'}</div>
      ${approval.command ? `<pre class="approval-cmd">${esc(approval.command)}</pre>` : ''}
      ${approval.cwd ? `<div class="approval-meta"><span>工作目录</span><code>${esc(approval.cwd)}</code></div>` : ''}
      ${approval.grant_root ? `<div class="approval-meta"><span>申请写入</span><code>${esc(approval.grant_root)}</code></div>` : ''}
      ${approval.reason ? `<div class="approval-meta"><span>原因</span><span>${esc(approval.reason)}</span></div>` : ''}
      <div class="approval-actions">
        <button class="btn btn-ghost btn-danger-text" type="button" data-decision="decline">拒绝</button>
        ${isCommand ? '<button class="btn btn-ghost" type="button" data-decision="acceptForSession">本会话允许</button>' : ''}
        <button class="btn btn-primary" type="button" data-decision="accept">允许一次</button>
      </div>`;
    approvalSheet = openSheet({ title: '需要你的确认', body, className: 'approval-sheet', onClose: () => { approvalSheet = null; approvalId = null; } });
    let busy = false;
    body.addEventListener('click', async (event) => {
      const btn = event.target.closest('[data-decision]');
      if (!btn || busy) return;
      busy = true;
      const decision = btn.dataset.decision;
      try {
        await api.resolveApproval(approvalId, decision);
        toast(decision === 'decline' ? '已拒绝' : '已允许', decision === 'decline' ? 'info' : 'success');
        approvalSheet && approvalSheet.close();
      } catch (error) {
        toast(error.message || '提交失败', 'error');
        busy = false;
      }
    });
  }

  // -- attachments -----------------------------------------------------
  function renderAttachments() {
    if (!attachments.length) { attachStrip.hidden = true; attachStrip.innerHTML = ''; return; }
    attachStrip.hidden = false;
    attachStrip.innerHTML = attachments.map((item) => {
      if (item.kind === 'image') {
        return `<div class="attach-item ${item.error ? 'attach-error' : ''}" data-local="${esc(item.localId)}" title="${esc(item.error || item.name)}">
          ${item.previewUrl ? `<img src="${esc(item.previewUrl)}" alt="">` : `<span class="attach-file-ic">${icon('image', 20)}</span>`}
          ${item.uploading ? '<div class="attach-loading"><span class="spinner"></span></div>' : ''}
          <button type="button" class="attach-remove" data-remove="${esc(item.localId)}" aria-label="移除">${icon('close', 12)}</button>
        </div>`;
      }
      return `<div class="attach-item attach-file ${item.error ? 'attach-error' : ''}" data-local="${esc(item.localId)}" title="${esc(item.error || item.name)}">
        <span class="attach-file-ic">${icon('file', 18)}</span>
        <span class="attach-file-name">${esc(item.name || '文件')}</span>
        <span class="attach-file-size">${item.error ? esc(item.error) : item.uploading ? '上传中…' : esc(formatBytes(item.size))}</span>
        ${item.uploading ? '<span class="attach-file-loading"><span class="spinner"></span></span>' : ''}
        <button type="button" class="attach-remove" data-remove="${esc(item.localId)}" aria-label="移除">${icon('close', 12)}</button>
      </div>`;
    }).join('');
  }

  async function addFiles(fileList) {
    const pending = [];
    for (const file of Array.from(fileList || [])) {
      if (!file || !file.size) { toast('不能添加空文件', 'error'); continue; }
      if (file.size > MAX_UPLOAD_BYTES) { toast(`文件超过 10MB 限制：${file.name || '文件'}`, 'error'); continue; }
      if (attachments.length >= MAX_ATTACH) { toast(`最多附带 ${MAX_ATTACH} 个附件`, 'error'); break; }
      const looksImage = !!(file.type && file.type.startsWith('image/'));
      if (!looksImage && attachments.filter((item) => item.kind === 'file').length >= MAX_FILES) {
        toast(`最多附带 ${MAX_FILES} 个文件`, 'error'); continue;
      }
      const item = {
        localId: `a${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
        previewUrl: looksImage ? URL.createObjectURL(file) : null,
        name: file.name || '文件',
        size: file.size,
        kind: looksImage ? 'image' : 'file',
        mime: file.type || '',
        uploading: true,
        assetId: null,
        error: null,
      };
      attachments.push(item);
      pending.push({ item, file });
    }
    if (!pending.length) return;
    renderAttachments();
    updateComposer();
    await Promise.all(pending.map(async ({ item, file }) => {
      try {
        const res = await api.upload(file);
        if (destroyed) return;
        item.assetId = res.id;
        item.url = res.url;
        item.name = res.name || item.name;
        item.size = res.size || item.size;
        item.mime = res.mime || item.mime;
        item.kind = res.kind === 'image' ? 'image' : 'file';
        if (item.kind === 'file' && item.previewUrl) {
          URL.revokeObjectURL(item.previewUrl);
          item.previewUrl = null;
        } else if (item.kind === 'image' && !item.previewUrl) {
          item.previewUrl = URL.createObjectURL(file);
        }
        item.uploading = false;
      } catch (error) {
        if (destroyed) return;
        item.uploading = false;
        item.error = error.message || '上传失败';
        toast(`文件上传失败：${item.error}`, 'error');
      }
      if (!destroyed) {
        renderAttachments();
        updateComposer();
      }
    }));
  }

  function removeAttachment(localId) {
    const index = attachments.findIndex((item) => item.localId === localId);
    if (index < 0) return;
    const [item] = attachments.splice(index, 1);
    if (item.previewUrl) URL.revokeObjectURL(item.previewUrl);
    renderAttachments();
    updateComposer();
  }

  function clearAttachments() {
    for (const item of attachments) { if (item.previewUrl) URL.revokeObjectURL(item.previewUrl); }
    attachments = [];
    renderAttachments();
  }

  // -- composer menus: @ files and / commands + skills ------------------
  function composerCwd() {
    return (thread && thread.cwd) || cwd || '';
  }

  function detectTrigger() {
    const value = inputEl.value;
    const pos = inputEl.selectionStart;
    if (pos == null || pos !== inputEl.selectionEnd) return null;
    let start = pos;
    while (start > 0 && !/\s/.test(value[start - 1])) start -= 1;
    const segment = value.slice(start, pos);
    if (!segment || segment.length > 120) return null;
    const kind = segment[0] === '@' ? 'mention' : segment[0] === '/' ? 'slash' : null;
    if (!kind) return null;
    if (start > 0 && !/\s/.test(value[start - 1])) return null;
    return { kind, query: segment.slice(1), start, end: pos };
  }

  function closeMenu() {
    searchSeq += 1;
    if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
    menu = null;
    composerPop.hidden = true;
    composerPop.innerHTML = '';
  }

  function refreshMenu(force = false) {
    const trigger = detectTrigger();
    if (!trigger) { if (menu) closeMenu(); return; }
    if (menu && !force && menu.kind === trigger.kind && menu.query === trigger.query && menu.start === trigger.start) {
      menu.end = trigger.end;
      return;
    }
    const state = {
      kind: trigger.kind, query: trigger.query, start: trigger.start, end: trigger.end,
      groups: [], items: [], index: -1, loading: false, loadingText: '', hint: '', error: '',
    };
    menu = state;
    if (trigger.kind === 'slash') populateSlashMenu(state);
    else scheduleMentionSearch(state);
  }

  function pickInitialMenuIndex(items) {
    if (!Array.isArray(items) || !items.length) return -1;
    return items.findIndex((item) => !item.disabled);
  }

  function renderMenuState(state) {
    if (!state || menu !== state) return;
    const all = state.groups.flatMap((group) => group.items);
    state.items = all;
    if (!all.length) state.index = -1;
    else if (state.index < 0 || state.index >= all.length || (all[state.index] && all[state.index].disabled)) {
      state.index = pickInitialMenuIndex(all);
    }
    let html = '';
    let index = 0;
    for (const group of state.groups) {
      if (!group.items || !group.items.length) continue;
      if (group.title) html += `<div class="menu-group-title">${esc(group.title)}</div>`;
      for (const item of group.items) {
        const i = index++;
        const active = i === state.index ? ' active' : '';
        const disabled = item.disabled ? ' disabled' : '';
        html += `<button type="button" class="composer-menu-item${active}${disabled}" data-menu-index="${i}"${item.disabled ? ' disabled' : ''}>
          <span class="menu-ic">${icon(item.icon || 'file', 16)}</span>
          <span class="menu-main"><span class="menu-label">${esc(item.label)}</span>${item.meta ? `<span class="menu-meta">${esc(item.meta)}</span>` : ''}</span>
          ${item.type === 'command' ? '<span class="menu-tag">命令</span>' : ''}
        </button>`;
      }
    }
    if (state.loading) html += `<div class="menu-hint"><span class="spinner"></span>${esc(state.loadingText || '加载中…')}</div>`;
    if (state.hint && !state.error) html += `<div class="menu-hint">${esc(state.hint)}</div>`;
    if (state.error) html += `<div class="menu-hint menu-error">${esc(state.error)}</div>`;
    composerPop.innerHTML = html || '<div class="menu-hint">没有可用选项</div>';
    composerPop.hidden = false;
    const active = composerPop.querySelector('.composer-menu-item.active');
    if (active && active.scrollIntoView) active.scrollIntoView({ block: 'nearest' });
  }

  function ensureSkills() {
    if (skillsLoading) return;
    const cwdNow = composerCwd();
    if (!cwdNow) return;
    skillsLoading = true;
    skillsError = '';
    const requestedCwd = cwdNow;
    api.skills(cwdNow).then((res) => {
      if (destroyed) return;
      skillsLoading = false;
      skillsCache = { cwd: requestedCwd, items: Array.isArray(res.skills) ? res.skills : [] };
      if (menu && menu.kind === 'slash' && composerCwd() === requestedCwd) populateSlashMenu(menu);
    }).catch((error) => {
      if (destroyed) return;
      skillsLoading = false;
      skillsError = (error && error.message) || '请求失败';
      skillsErrorAt = Date.now();
      if (menu && menu.kind === 'slash') populateSlashMenu(menu);
    });
  }

  function populateSlashMenu(state) {
    const query = state.query.trim().toLowerCase();
    const needsThread = !threadId || running;
    const commands = [];
    for (const cmd of SLASH_COMMANDS) {
      const haystack = `${cmd.label.slice(1)} ${cmd.hint} ${cmd.keywords}`.toLowerCase();
      if (query && !haystack.includes(query)) continue;
      const blocked = (cmd.id === 'review' || cmd.id === 'compact') && needsThread;
      let hint = cmd.hint;
      if (blocked) hint = !threadId ? '发送消息创建对话后可用' : '任务完成后可用';
      commands.push({
        id: `command:${cmd.id}`, type: 'command', action: cmd.id, label: cmd.label, meta: hint,
        icon: cmd.id === 'model' ? 'settings' : cmd.id === 'review' ? 'search' : cmd.id === 'compact' ? 'refresh' : 'file',
        disabled: blocked,
      });
    }
    const groups = [];
    if (commands.length) groups.push({ title: '快捷命令', items: commands });
    const cwdNow = composerCwd();
    const hasSkills = !!(skillsCache && skillsCache.cwd === cwdNow);
    let skillItems = [];
    if (hasSkills) {
      const ranked = [];
      for (const skill of skillsCache.items) {
        const name = String(skill.name || '').toLowerCase();
        const display = String(skill.displayName || '').toLowerCase();
        const short = String(skill.shortDescription || '').toLowerCase();
        const desc = String(skill.description || '').toLowerCase();
        if (query) {
          let rank = -1;
          if (name.startsWith(query) || display.startsWith(query)) rank = 0;
          else if (name.includes(query) || display.includes(query)) rank = 1;
          else if (short.includes(query) || desc.includes(query)) rank = 2;
          if (rank < 0) continue;
          ranked.push({ rank, skill });
        } else {
          ranked.push({ rank: 0, skill });
        }
      }
      ranked.sort((a, b) => a.rank - b.rank || String(a.skill.name || '').localeCompare(String(b.skill.name || '')));
      skillItems = ranked.slice(0, MENU_LIMIT).map(({ skill }) => ({
        id: `skill:${skill.name}`, type: 'skill', value: skill, label: `$${skill.name}`,
        meta: skill.shortDescription || skill.description || skill.displayName || '', icon: 'spark', disabled: false,
      }));
      if (skillItems.length) groups.push({
        title: query ? `技能 · 匹配 ${skillItems.length} / ${skillsCache.items.length}` : `技能 · ${skillsCache.items.length}`,
        items: skillItems,
      });
    }
    state.groups = groups;
    state.loading = false;
    state.loadingText = '';
    state.hint = '';
    state.error = '';
    if (!commands.length && !skillItems.length) {
      state.hint = query ? '没有匹配的命令或技能' : '输入 / 选择命令或技能';
    } else if (query && skillItems.length >= MENU_LIMIT) {
      state.hint = `仅显示前 ${MENU_LIMIT} 项，继续输入可缩小范围`;
    }
    if (!hasSkills) {
      if (!cwdNow) {
        state.error = '当前没有可用的项目目录';
      } else {
        if (!skillsLoading && (!skillsError || Date.now() - skillsErrorAt > 10000)) ensureSkills();
        if (skillsLoading) { state.loading = true; state.loadingText = '正在加载技能…'; }
        if (skillsError) state.error = `技能列表加载失败：${skillsError}`;
      }
    }
    state.index = pickInitialMenuIndex(state.groups.flatMap((group) => group.items));
    renderMenuState(state);
  }

  function scheduleMentionSearch(state) {
    const cwdNow = composerCwd();
    const query = state.query;
    state.groups = [];
    state.items = [];
    state.index = -1;
    state.error = '';
    state.hint = '';
    state.loading = false;
    const seq = ++searchSeq;
    if (searchTimer) { clearTimeout(searchTimer); searchTimer = null; }
    if (!query) {
      state.hint = cwdNow ? '输入文件名搜索项目文件' : '当前没有可搜索的项目目录';
      renderMenuState(state);
      return;
    }
    if (!cwdNow) {
      state.hint = '当前没有可搜索的项目目录';
      renderMenuState(state);
      return;
    }
    state.loading = true;
    state.loadingText = '正在搜索文件…';
    renderMenuState(state);
    searchTimer = setTimeout(async () => {
      searchTimer = null;
      try {
        const res = await api.searchFiles(cwdNow, query);
        if (destroyed || seq !== searchSeq || menu !== state) return;
        state.loading = false;
        const files = Array.isArray(res.files) ? res.files.slice(0, MENU_LIMIT) : [];
        state.groups = files.length ? [{
          title: `项目文件${res.truncated ? ` · 仅显示前 ${files.length} 项` : ''}`,
          items: files.map((file) => ({
            id: `file:${file.path}`, type: 'file', value: file, label: file.name || file.path,
            meta: file.path || '', icon: file.type === 'dir' ? 'folder' : 'file', disabled: false,
          })),
        }] : [];
        state.hint = files.length ? '' : '没有匹配的文件';
        state.index = files.length ? 0 : -1;
        renderMenuState(state);
      } catch (error) {
        if (destroyed || seq !== searchSeq || menu !== state) return;
        state.loading = false;
        state.groups = [];
        state.index = -1;
        state.hint = '';
        state.error = (error && error.message) || '文件搜索失败';
        renderMenuState(state);
      }
    }, SEARCH_DEBOUNCE_MS);
  }

  function insertCompletion(state, replacement) {
    if (!state) return;
    const value = inputEl.value;
    const before = value.slice(0, state.start);
    const tail = value.slice(state.end).replace(/^[ \t]+/, '');
    const inserted = `${replacement} `;
    inputEl.value = before + inserted + tail;
    const cursor = before.length + inserted.length;
    closeMenu();
    inputEl.setSelectionRange(cursor, cursor);
    autosize();
    updateComposer();
    inputEl.focus();
  }

  function removeMenuToken(state) {
    if (!state) return 0;
    const value = inputEl.value;
    const start = state.start;
    inputEl.value = value.slice(0, start) + value.slice(state.end);
    closeMenu();
    inputEl.setSelectionRange(start, start);
    autosize();
    updateComposer();
    return start;
  }

  function selectMention(file) {
    if (!menu || !file) return;
    insertCompletion(menu, `@${file.path}`);
  }

  function selectSkill(skill) {
    if (!menu || !skill) return;
    if (pickedSkills.size >= 4 && !pickedSkills.has(skill.name)) {
      toast('一条消息最多启用 4 个技能', 'info');
      return;
    }
    pickedSkills.set(skill.name, { name: skill.name, path: skill.path });
    insertCompletion(menu, `$${skill.name}`);
  }

  function selectCommand(action) {
    if (!menu) return;
    const start = removeMenuToken(menu);
    if (action === 'mention') {
      const value = inputEl.value;
      inputEl.value = value.slice(0, start) + '@' + value.slice(start);
      inputEl.setSelectionRange(start + 1, start + 1);
      autosize();
      updateComposer();
      inputEl.focus();
      refreshMenu(true);
    } else if (action === 'model') {
      openModelPicker();
    } else if (action === 'review') {
      startReview();
    } else if (action === 'compact') {
      compactThread();
    }
  }

  function selectMenuIndex(index) {
    if (!menu) return;
    const item = menu.items[index];
    if (!item || item.disabled) return;
    if (menu.kind === 'mention') selectMention(item.value);
    else if (item.type === 'skill') selectSkill(item.value);
    else if (item.type === 'command') selectCommand(item.action);
  }

  function moveMenu(delta) {
    if (!menu || !menu.items.length) return;
    let index = menu.index;
    for (let step = 0; step < menu.items.length; step += 1) {
      index = (index + delta + menu.items.length) % menu.items.length;
      if (!menu.items[index].disabled) { menu.index = index; break; }
    }
    renderMenuState(menu);
  }

  async function fetchModels(force = false) {
    if (!force && modelsCache) return modelsCache;
    const res = await api.models(force);
    modelsCache = res;
    return res;
  }

  function openModelPicker() {
    let data = null;
    let errorText = '';
    let loading = true;
    let closed = false;
    let draft = selectedModel ? { ...selectedModel } : null;
    const body = document.createElement('div');
    body.className = 'model-picker';
    const sheet = openSheet({ title: '模型与推理强度', body, onClose: () => { closed = true; } });
    const findModel = (id) => (data && Array.isArray(data.models) ? data.models.find((model) => model.id === id) : null);

    const render = () => {
      if (closed) return;
      if (loading) {
        body.innerHTML = '<div class="menu-hint"><span class="spinner"></span>正在读取模型列表…</div>';
        return;
      }
      if (errorText) {
        body.innerHTML = `<div class="menu-hint menu-error">${esc(errorText)}</div><div class="sheet-actions"><button type="button" class="btn btn-primary" data-act="retry">重试</button></div>`;
        return;
      }
      if (!data || !Array.isArray(data.models) || !data.models.length) {
        body.innerHTML = '<div class="menu-hint">没有可用的模型</div>';
        return;
      }
      if (!draft) {
        const def = findModel(data.default) || data.models[0];
        draft = { id: def.id, displayName: def.displayName || def.id, effort: def.defaultReasoningEffort || 'medium' };
      }
      const current = findModel(draft.id) || data.models[0];
      if (draft.id !== current.id) draft.id = current.id;
      draft.displayName = current.displayName || current.id;
      const efforts = Array.isArray(current.reasoningEfforts) ? current.reasoningEfforts : [];
      if (efforts.length && !efforts.some((option) => option.effort === draft.effort)) {
        draft.effort = current.defaultReasoningEffort || efforts[0].effort;
      }
      if (!draft.effort) draft.effort = current.defaultReasoningEffort || (efforts[0] && efforts[0].effort) || '';
      body.innerHTML = `
        <div class="model-list">${data.models.map((model) => `
          <button type="button" class="model-item${model.id === draft.id ? ' selected' : ''}" data-model="${esc(model.id)}">
            <span class="model-main">
              <span class="model-name">${esc(model.displayName || model.id)}${model.isDefault ? '<span class="model-default-tag">默认</span>' : ''}</span>
              ${model.description ? `<span class="model-desc">${esc(model.description)}</span>` : ''}
            </span>
            ${model.id === draft.id ? `<span class="model-check">${icon('check', 16)}</span>` : ''}
          </button>`).join('')}</div>
        <div class="model-effort-head">推理强度</div>
        <div class="effort-list">${efforts.map((option) => `
          <button type="button" class="effort-chip${option.effort === draft.effort ? ' selected' : ''}" data-effort="${esc(option.effort)}" title="${esc(option.description || '')}">
            ${esc(EFFORT_LABELS[option.effort] || option.effort)}<span>${esc(option.effort)}</span>
          </button>`).join('')}</div>
        <div class="model-actions">
          <button type="button" class="btn btn-ghost" data-act="reset">恢复默认</button>
          <button type="button" class="btn btn-primary" data-act="apply">使用此模型</button>
        </div>`;
    };

    const load = (force = false) => {
      loading = true;
      errorText = '';
      render();
      fetchModels(force).then((res) => {
        if (closed) return;
        data = res;
        loading = false;
        render();
      }).catch((error) => {
        if (closed) return;
        loading = false;
        errorText = (error && error.message) || '模型列表加载失败';
        render();
      });
    };

    body.addEventListener('click', (event) => {
      const modelBtn = event.target.closest('[data-model]');
      if (modelBtn) {
        const model = findModel(modelBtn.dataset.model);
        if (model) {
          draft = { id: model.id, displayName: model.displayName || model.id, effort: model.defaultReasoningEffort || 'medium' };
          render();
        }
        return;
      }
      const effortBtn = event.target.closest('[data-effort]');
      if (effortBtn && draft) {
        draft.effort = effortBtn.dataset.effort;
        render();
        return;
      }
      const actBtn = event.target.closest('[data-act]');
      if (!actBtn) return;
      const act = actBtn.dataset.act;
      if (act === 'retry') {
        load(true);
      } else if (act === 'reset') {
        selectedModel = null;
        updateComposerMeta();
        sheet.close();
        toast('已恢复默认模型', 'success');
      } else if (act === 'apply' && draft) {
        selectedModel = { id: draft.id, displayName: draft.displayName || draft.id, effort: draft.effort || '' };
        updateComposerMeta();
        sheet.close();
        const label = selectedModel.effort ? ` · ${EFFORT_LABELS[selectedModel.effort] || selectedModel.effort}` : '';
        toast(`已切换模型：${selectedModel.displayName}${label}`, 'success');
      }
    });

    load(false);
  }

  async function startReview() {
    if (!threadId) { toast('请先发送一条消息创建对话', 'info'); return; }
    if (running) { toast('任务运行中，请等待完成或中断', 'info'); return; }
    try {
      const res = await api.review(threadId);
      running = true;
      activeTurnId = res.turn_id || null;
      lastTurnStatus = null;
      updateHeader();
      scrollToBottom();
      toast('已开始代码审查', 'success');
    } catch (error) {
      toast(error.message || '发起审查失败', 'error');
    }
  }

  async function compactThread() {
    if (!threadId) { toast('请先发送一条消息创建对话', 'info'); return; }
    if (running) { toast('任务运行中，请等待完成或中断', 'info'); return; }
    try {
      await api.compact(threadId);
      toast('已开始压缩上下文', 'success');
    } catch (error) {
      toast(error.message || '压缩上下文失败', 'error');
    }
  }

  // -- actions ---------------------------------------------------------
  async function sendMessage() {
    if (sending) return;
    if (attachments.some((item) => item.uploading)) { toast('附件仍在上传中，请稍候', 'info'); return; }
    const text = inputEl.value;
    const ready = attachments.filter((item) => item.assetId);
    if (!text.trim() && !ready.length) return;
    const images = ready.filter((item) => item.kind === 'image');
    const files = ready.filter((item) => item.kind === 'file');
    const skills = [];
    for (const skill of pickedSkills.values()) {
      if (skillMarkerPresent(text, skill.name)) skills.push({ name: skill.name, path: skill.path });
    }
    sending = true;
    closeMenu();
    updateComposer();
    const optimisticId = `local:${Date.now()}`;
    addBlock({
      id: optimisticId, type: 'user', text: text.trim(), images: images.map((item) => item.url || item.previewUrl).filter(Boolean),
      files: files.map((item) => ({ name: item.name, size: item.size })), pending: true,
    });
    scrollToBottom();
    const payload = {
      text: text.trim(),
      images: images.map((item) => item.assetId),
      files: files.map((item) => ({ id: item.assetId, name: item.name })),
    };
    if (skills.length) payload.skills = skills.slice(0, 4);
    if (selectedModel) {
      payload.model = selectedModel.id;
      if (selectedModel.effort) payload.effort = selectedModel.effort;
    }
    try {
      if (!threadId) payload.cwd = cwd;
      const res = await api.sendMessage(threadId || 'new', payload);
      if (destroyed) return;
      if (!threadId && res.thread_id) {
        threadId = res.thread_id;
        history.replaceState(null, '', chatUrl(res.thread_id));
        thread = { ...(thread || {}), id: res.thread_id, title: res.title || '新对话', cwd, status: 'active' };
        updateHeader();
      }
      running = true;
      activeTurnId = res.turn_id || null;
      lastTurnStatus = null;
      inputEl.value = '';
      pickedSkills.clear();
      autosize();
      clearAttachments();
      updateHeader();
    } catch (error) {
      if (!destroyed) {
        removeBlock(optimisticId);
        toast(error.message || '发送失败', 'error');
      }
    } finally {
      sending = false;
      if (!destroyed) updateComposer();
    }
  }

  async function interrupt() {
    if (!threadId) return;
    stopBtn.disabled = true;
    try {
      const res = await api.interrupt(threadId);
      if (res.interrupted) toast('已请求中断', 'info');
      else {
        toast('当前没有运行中的任务', 'info');
        running = false; activeTurnId = null;
        updateHeader();
      }
    } catch (error) {
      toast(error.message || '中断失败', 'error');
    } finally {
      stopBtn.disabled = false;
    }
  }

  function openMore() {
    const projectPath = (thread && thread.cwd) || cwd || '';
    const body = document.createElement('div');
    body.className = 'action-list';
    body.innerHTML = `
      ${threadId ? `<button class="action-item" type="button" data-act="rename">${icon('edit', 18)}<span>重命名对话</span></button>` : ''}
      ${threadId ? `<button class="action-item" type="button" data-act="refresh">${icon('refresh', 18)}<span>重新加载对话</span></button>` : ''}
      ${projectPath ? `<button class="action-item" type="button" data-act="project">${icon('folder', 18)}<span>查看项目</span></button>` : ''}
      ${threadId ? `<button class="action-item" type="button" data-act="copy-id">${icon('copy', 18)}<span>复制对话编号</span></button>` : ''}
      ${threadId ? `<button class="action-item action-danger" type="button" data-act="delete">${icon('trash', 18)}<span>删除对话</span></button>` : ''}`;
    const sheet = openSheet({ title: '对话操作', body });
    body.addEventListener('click', async (event) => {
      const btn = event.target.closest('[data-act]');
      if (!btn) return;
      const act = btn.dataset.act;
      sheet.close();
      if (act === 'rename' && threadId) {
        const name = await openTextPrompt({ title: '重命名对话', value: (thread && thread.title) || '', placeholder: '输入对话标题' });
        if (!name) return;
        try {
          await api.rename(threadId, name);
          thread = { ...(thread || {}), title: name };
          updateHeader();
          toast('已重命名', 'success');
        } catch (error) { toast(error.message, 'error'); }
      } else if (act === 'refresh') {
        resync();
      } else if (act === 'project' && projectPath) {
        navigate(projectUrl(projectPath));
      } else if (act === 'copy-id' && threadId) {
        const ok = await copyText(threadId);
        toast(ok ? '已复制对话编号' : '复制失败', ok ? 'success' : 'error');
      } else if (act === 'delete' && threadId) {
        if (running) { toast('任务运行中，请先中断后再删除', 'info'); return; }
        const title = (thread && thread.title) || '未命名对话';
        const ok = await confirmSheet({
          title: '删除对话',
          message: `永久删除「${title}」？对话记录将从 Codex 中移除，无法恢复；项目文件和已上传文件不会被删除。`,
          confirmText: '删除',
          danger: true,
        });
        if (!ok) return;
        deleting = true;
        try {
          await api.deleteThread(threadId);
          toast('已删除对话', 'success');
          if (projectPath) navigate(projectUrl(projectPath), { replace: true });
          else navigate('/', { replace: true });
        } catch (error) {
          deleting = false;
          toast(error.message || '删除失败', 'error');
        }
      }
    });
  }

  // -- event wiring ----------------------------------------------------
  $('#btn-back').addEventListener('click', () => {
    const projectPath = (thread && thread.cwd) || cwd || '';
    if (history.length > 1 && document.referrer) history.back();
    else if (projectPath) navigate(projectUrl(projectPath), { replace: true });
    else navigate('/', { replace: true });
  });
  $('#btn-more').addEventListener('click', openMore);
  sendBtn.addEventListener('click', () => sendMessage());
  stopBtn.addEventListener('click', () => interrupt());
  attachBtn.addEventListener('click', () => {
    if (attachments.length >= MAX_ATTACH) { toast(`最多附带 ${MAX_ATTACH} 个附件`, 'info'); return; }
    closeMenu();
    fileInput.click();
  });
  fileInput.addEventListener('change', () => { addFiles(fileInput.files); fileInput.value = ''; });
  attachStrip.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-remove]');
    if (btn) removeAttachment(btn.dataset.remove);
  });
  composerMeta.addEventListener('click', (event) => {
    if (event.target.closest('[data-open-models]')) openModelPicker();
  });
  composerPop.addEventListener('mousedown', (event) => event.preventDefault());
  composerPop.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-menu-index]');
    if (!btn) return;
    selectMenuIndex(Number(btn.dataset.menuIndex));
  });
  const onRootPointerDown = (event) => {
    if (!menu) return;
    const target = event.target;
    if (target instanceof Element && (target.closest('#composer-pop') || target.closest('#chat-input') || target.closest('#btn-attach') || target.closest('#file-input'))) return;
    closeMenu();
  };
  root.addEventListener('pointerdown', onRootPointerDown, true);
  loadTopEl.addEventListener('click', (event) => { if (event.target.closest('.load-more-btn')) loadOlder(); });

  inputEl.addEventListener('input', () => { autosize(); updateComposer(); refreshMenu(); });
  inputEl.addEventListener('keydown', (event) => {
    if (event.isComposing) return;
    if (menu) {
      if (event.key === 'ArrowDown') { event.preventDefault(); moveMenu(1); return; }
      if (event.key === 'ArrowUp') { event.preventDefault(); moveMenu(-1); return; }
      if (event.key === 'Escape') { event.preventDefault(); closeMenu(); return; }
      if ((event.key === 'Enter' || event.key === 'Tab') && !event.shiftKey) {
        const active = menu.items[menu.index];
        if (active && !active.disabled) {
          event.preventDefault();
          selectMenuIndex(menu.index);
          return;
        }
      }
    }
    if (event.key !== 'Enter' || event.shiftKey) return;
    const coarse = window.matchMedia && window.matchMedia('(pointer: coarse)').matches;
    if (coarse) return; // mobile keyboards insert newline; the send button sends
    event.preventDefault();
    if (menu) closeMenu();
    sendMessage();
  });
  inputEl.addEventListener('paste', (event) => {
    const files = event.clipboardData && event.clipboardData.files;
    if (files && files.length) { event.preventDefault(); addFiles(files); }
  });

  messagesEl.addEventListener('scroll', () => {
    const nearBottom = isNearBottom();
    scrollBottomBtn.hidden = nearBottom;
    if (nearBottom) scrollBottomBtn.classList.remove('has-new');
    if (messagesEl.scrollTop < 120 && hasMore && !loadingMore) loadOlder();
  }, { passive: true });
  scrollBottomBtn.addEventListener('click', () => scrollToBottom());

  function onViewportChange() {
    const vv = window.visualViewport;
    if (!vv) return;
    const height = Math.round(vv.height);
    document.documentElement.style.setProperty('--app-height', `${height}px`);
    if (isNearBottom()) scrollToBottom();
  }
  const vv = window.visualViewport;
  if (vv) { vv.addEventListener('resize', onViewportChange); vv.addEventListener('scroll', onViewportChange); onViewportChange(); }

  const offEvent = ctx.socket ? ctx.socket.on(onSocketEvent) : () => {};
  const offState = ctx.socket ? ctx.socket.onState(onSocketState) : () => {};
  const onVisible = () => { if (ctx.socket) ctx.socket.kick(); if (socketState === 'connected') refreshThreadQuietly(); };
  window.addEventListener('pocketdex:visible', onVisible);
  window.addEventListener('pocketdex:online', onVisible);

  updateHeader();
  updateComposer();
  loadInitial();

  return {
    onSocketEvent,
    unmount() {
      destroyed = true;
      offEvent();
      offState();
      window.removeEventListener('pocketdex:visible', onVisible);
      window.removeEventListener('pocketdex:online', onVisible);
      if (vv) { vv.removeEventListener('resize', onViewportChange); vv.removeEventListener('scroll', onViewportChange); }
      root.removeEventListener('pointerdown', onRootPointerDown, true);
      if (searchTimer) clearTimeout(searchTimer);
      if (composerObserver) composerObserver.disconnect();
      for (const id of timers) clearTimeout(id);
      timers.clear();
      for (const item of attachments) { if (item.previewUrl) URL.revokeObjectURL(item.previewUrl); }
      if (approvalSheet) { try { approvalSheet.close(); } catch { /* ignore */ } }
      document.documentElement.style.removeProperty('--app-height');
    },
  };
}