// Server file browser and read-only file viewer.

import { api } from '../api.js';
import { esc, icon, timeAgo } from '../ui.js';
import { navigate, filesUrl, fileUrl } from '../router.js';
import { renderMarkdown, enhanceMarkdown } from '../markdown.js';

const DIR_CACHE_LIMIT = 24;
const dirCache = new Map();
const dirScroll = new Map();

function getCachedDir(path) {
  return dirCache.get(path) || null;
}

function rememberDir(requestedPath, data) {
  const keys = new Set([requestedPath, data && data.path].filter(Boolean));
  for (const key of keys) {
    dirCache.delete(key);
    dirCache.set(key, data);
  }
  while (dirCache.size > DIR_CACHE_LIMIT) {
    dirCache.delete(dirCache.keys().next().value);
  }
}

function formatSize(bytes) {
  if (bytes == null || Number.isNaN(Number(bytes))) return '';
  const value = Number(bytes);
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(value < 10240 ? 1 : 0)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function dirOf(path) {
  const idx = String(path || '').lastIndexOf('/');
  return idx <= 0 ? '/' : String(path).slice(0, idx);
}

function goBack(fallback) {
  if (history.length > 1) history.back();
  else navigate(fallback, { replace: true });
}

function errorHtml(title, message, retry = true) {
  return `
    <div class="empty-state">
      <div class="empty-icon">${icon('warning', 24)}</div>
      <div class="empty-title">${esc(title)}</div>
      <div class="empty-sub">${esc(message || '')}</div>
      ${retry ? '<button class="btn btn-primary" id="retry-btn" type="button">重试</button>' : ''}
    </div>`;
}

export function FilesPage({ root, params }) {
  const path = params.path || '';
  if (!path) {
    navigate('/', { replace: true });
    return { unmount() {} };
  }

  root.innerHTML = `
    <div class="page project-page files-page">
      <header class="topbar">
        <button class="icon-btn" id="btn-back" type="button" aria-label="返回">${icon('back', 22)}</button>
        <div class="chat-head">
          <div class="chat-crumb" id="files-crumb">服务器文件</div>
          <div class="chat-title" id="files-title">文件</div>
        </div>
        <button class="icon-btn" id="btn-refresh" type="button" aria-label="刷新">${icon('refresh', 18)}</button>
      </header>
      <div class="project-path-bar"><code id="files-path" title="${esc(path)}">${esc(path)}</code></div>
      <main class="page-body" id="files-body">
        <div class="file-list" id="file-list">
          <div class="list-loading"><span class="spinner"></span>加载文件…</div>
        </div>
      </main>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const listEl = $('#file-list');
  const bodyEl = $('#files-body');
  const titleEl = $('#files-title');
  const crumbEl = $('#files-crumb');
  const pathEl = $('#files-path');
  const refreshBtn = $('#btn-refresh');
  const savedScroll = dirScroll.get(path) || 0;
  let destroyed = false;
  let loading = false;
  let requestSeq = 0;
  let loaded = false;
  let scrollRestored = false;
  let lastSignature = '';
  let canonicalPath = path;

  function setRefreshState(active) {
    refreshBtn.classList.toggle('is-loading', active);
    refreshBtn.disabled = active;
  }

  function rowHtml(entry) {
    const isDir = entry.type === 'dir';
    const meta = isDir ? '文件夹' : `${formatSize(entry.size)} · ${timeAgo(entry.mtime)}`;
    return `
      <button class="file-row ${isDir ? 'file-row-dir' : ''}" type="button" data-nav-path="${esc(entry.path)}" data-nav-kind="${isDir ? 'dir' : 'file'}">
        <span class="file-row-icon ${isDir ? 'is-dir' : ''}">${icon(isDir ? 'folder' : 'file', 18)}</span>
        <span class="file-row-main">
          <span class="file-row-name">${esc(entry.name)}</span>
          <span class="file-row-meta">${esc(meta)}</span>
        </span>
        <span class="file-row-chev" aria-hidden="true"></span>
      </button>`;
  }

  function render(data) {
    const keepScroll = scrollRestored ? bodyEl.scrollTop : savedScroll;
    const currentPath = data.path || path;
    canonicalPath = currentPath;
    const name = data.name || currentPath.split('/').filter(Boolean).pop() || currentPath;
    titleEl.textContent = name;
    crumbEl.textContent = data.is_home ? '服务器文件 · 主目录' : '服务器文件';
    pathEl.textContent = currentPath;
    pathEl.title = currentPath;
    const entries = data.entries || [];
    const parts = [];
    if (data.parent) {
      parts.push(`
        <button class="file-row file-row-parent" type="button" data-nav-path="${esc(data.parent)}" data-nav-kind="dir">
          <span class="file-row-icon">${icon('back', 18)}</span>
          <span class="file-row-main">
            <span class="file-row-name">上一级</span>
            <span class="file-row-meta">${esc(data.parent)}</span>
          </span>
        </button>`);
    }
    if (!entries.length) {
      parts.push(`
        <div class="empty-state">
          <div class="empty-icon">${icon('folder', 26)}</div>
          <div class="empty-title">这个目录是空的</div>
          <div class="empty-sub">没有可显示的非隐藏文件。</div>
        </div>`);
    } else {
      parts.push(entries.map(rowHtml).join(''));
    }
    if (data.truncated) {
      parts.push(`<div class="file-notice">${icon('warning', 16)}<span>目录项较多，仅显示前 500 项</span></div>`);
    }
    listEl.innerHTML = parts.join('');
    scrollRestored = true;
    if (keepScroll > 0) bodyEl.scrollTop = keepScroll;
  }

  function showError(message) {
    listEl.innerHTML = errorHtml('无法打开目录', message || '');
    const retry = listEl.querySelector('#retry-btn');
    if (retry) retry.addEventListener('click', () => load({ force: true }));
  }

  async function load({ force = false } = {}) {
    if (loading && !force) return;
    const seq = ++requestSeq;
    loading = true;
    setRefreshState(true);
    const cached = getCachedDir(path);
    if (cached && !loaded) {
      loaded = true;
      lastSignature = JSON.stringify(cached);
      render(cached);
    } else if (!loaded) {
      listEl.innerHTML = '<div class="list-loading"><span class="spinner"></span>加载文件…</div>';
    }
    try {
      const data = await api.files(path);
      if (destroyed || seq !== requestSeq) return;
      const signature = JSON.stringify(data);
      if (!loaded || signature !== lastSignature) {
        rememberDir(path, data);
        loaded = true;
        lastSignature = signature;
        render(data);
      } else {
        rememberDir(path, data);
      }
    } catch (error) {
      if (destroyed || seq !== requestSeq) return;
      if (!loaded) showError(error.message || '');
    } finally {
      if (seq === requestSeq) {
        loading = false;
        setRefreshState(false);
      }
    }
  }

  $('#btn-back').addEventListener('click', () => goBack('/'));
  refreshBtn.addEventListener('click', () => load({ force: true }));
  listEl.addEventListener('click', (event) => {
    const row = event.target.closest('[data-nav-path]');
    if (!row) return;
    const target = row.dataset.navPath || '';
    if (!target) return;
    if (row.dataset.navKind === 'dir') navigate(filesUrl(target));
    else navigate(fileUrl(target));
  });
  load();

  return {
    unmount() {
      dirScroll.set(canonicalPath, bodyEl.scrollTop);
      if (path !== canonicalPath) dirScroll.set(path, bodyEl.scrollTop);
      destroyed = true;
    },
  };
}

export function FilePage({ root, params }) {
  const path = params.path || '';
  if (!path) {
    navigate('/', { replace: true });
    return { unmount() {} };
  }

  root.innerHTML = `
    <div class="page project-page file-page">
      <header class="topbar">
        <button class="icon-btn" id="btn-back" type="button" aria-label="返回">${icon('back', 22)}</button>
        <div class="chat-head">
          <div class="chat-crumb">服务器文件</div>
          <div class="chat-title" id="file-title">文件</div>
        </div>
        <div class="topbar-spacer"></div>
      </header>
      <div class="project-path-bar">
        <code id="file-path" title="${esc(path)}">${esc(path)}</code>
        <button class="mini-btn" id="btn-dir" type="button" hidden>${icon('folder', 14)}<span>所在目录</span></button>
      </div>
      <main class="page-body file-viewer" id="file-body">
        <div class="list-loading"><span class="spinner"></span>加载文件…</div>
      </main>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const bodyEl = $('#file-body');
  const titleEl = $('#file-title');
  const pathEl = $('#file-path');
  const dirBtn = $('#btn-dir');
  let destroyed = false;
  let loading = false;
  let fileData = null;

  function setChrome(data) {
    fileData = data;
    titleEl.textContent = data.name || '文件';
    pathEl.textContent = data.path || path;
    pathEl.title = data.path || path;
    if (data.parent) {
      dirBtn.hidden = false;
      dirBtn.onclick = () => navigate(filesUrl(data.parent));
    } else {
      dirBtn.hidden = true;
      dirBtn.onclick = null;
    }
  }

  function metaBarHtml(data) {
    const chunks = [];
    if (data.size != null) chunks.push(formatSize(data.size));
    if (data.mtime) chunks.push(`修改于 ${timeAgo(data.mtime)}`);
    if (!chunks.length) return '';
    return `<div class="file-meta-bar">${chunks.map((item) => `<span>${esc(item)}</span>`).join('')}</div>`;
  }

  function noticeHtml(data) {
    if (!data.truncated) return '';
    return `<div class="file-notice">${icon('warning', 16)}<span>文件较大，仅显示开头部分</span></div>`;
  }

  function externalLinkHtml(url, label) {
    return `<a class="btn btn-primary file-external-link" href="${esc(url)}" target="_blank" rel="noopener" data-external-file="1">${esc(label)}</a>`;
  }

  function renderDocument(data) {
    const kind = data.kind;
    if (kind === 'markdown') {
      bodyEl.innerHTML = `${metaBarHtml(data)}${noticeHtml(data)}<article class="md file-doc"></article>`;
      const doc = bodyEl.querySelector('.file-doc');
      doc.innerHTML = renderMarkdown(data.content || '');
      enhanceMarkdown(doc, { basePath: dirOf(data.path) });
      return;
    }
    if (kind === 'text') {
      bodyEl.innerHTML = `${metaBarHtml(data)}${noticeHtml(data)}<article class="md file-doc"><pre><code></code></pre></article>`;
      const doc = bodyEl.querySelector('.file-doc');
      const code = doc.querySelector('code');
      const lang = String(data.language || '').replace(/[^A-Za-z0-9_+-]/g, '');
      if (lang) code.className = `language-${lang}`;
      code.textContent = data.content || '';
      enhanceMarkdown(doc, { basePath: dirOf(data.path) });
      return;
    }
    if (kind === 'image' && data.url) {
      bodyEl.innerHTML = `${metaBarHtml(data)}<article class="md file-doc file-image-doc"><img src="${esc(data.url)}" alt="${esc(data.name || '')}"></article>`;
      const doc = bodyEl.querySelector('.file-doc');
      enhanceMarkdown(doc, { basePath: dirOf(data.path) });
      return;
    }
    if (kind === 'video' && data.url) {
      bodyEl.innerHTML = `${metaBarHtml(data)}<article class="md file-doc file-media-doc"><video controls playsinline preload="metadata" src="${esc(data.url)}"></video></article>`;
      return;
    }
    if (kind === 'audio' && data.url) {
      bodyEl.innerHTML = `${metaBarHtml(data)}<article class="md file-doc file-media-doc"><audio controls preload="metadata" src="${esc(data.url)}"></audio></article>`;
      return;
    }
    if (kind === 'pdf' && data.url) {
      bodyEl.innerHTML = `
        ${metaBarHtml(data)}
        <div class="file-external-card">
          <div class="file-external-icon">${icon('file', 26)}</div>
          <div class="file-external-title">PDF 文档</div>
          <div class="file-external-sub">${esc(data.name || '')}</div>
          <div class="file-external-hint">应用内不直接渲染 PDF，可在系统浏览器中打开或下载。</div>
          ${externalLinkHtml(data.url, '打开 / 下载')}
        </div>`;
      return;
    }
    bodyEl.innerHTML = `
      ${metaBarHtml(data)}
      <div class="empty-state">
        <div class="empty-icon">${icon('warning', 24)}</div>
        <div class="empty-title">无法直接预览此文件</div>
        <div class="empty-sub">${esc(data.reason || '该文件不是可预览的 Markdown、文本或图片')}${data.url ? '，可在浏览器中下载或打开。' : ''}</div>
        ${data.url ? externalLinkHtml(data.url, '打开 / 下载') : ''}
      </div>`;
  }

  async function load() {
    if (loading) return;
    loading = true;
    bodyEl.innerHTML = '<div class="list-loading"><span class="spinner"></span>加载文件…</div>';
    try {
      const data = await api.readFile(path);
      if (destroyed) return;
      if (data.kind === 'dir') {
        navigate(filesUrl(data.path || path), { replace: true });
        return;
      }
      setChrome(data);
      renderDocument(data);
    } catch (error) {
      if (destroyed) return;
      bodyEl.innerHTML = errorHtml('无法打开文件', error.message || '');
      const retry = bodyEl.querySelector('#retry-btn');
      if (retry) retry.addEventListener('click', () => load());
    } finally {
      loading = false;
    }
  }

  $('#btn-back').addEventListener('click', () => goBack(filesUrl(fileData && fileData.parent ? fileData.parent : dirOf(path))));
  bodyEl.addEventListener('click', (event) => {
    const link = event.target.closest('[data-external-file]');
    if (!link) return;
    const bridge = window.PodexAndroid || window.PocketDexAndroid || null;
    if (bridge && typeof bridge.openExternalUrl === 'function') {
      event.preventDefault();
      try {
        bridge.openExternalUrl(new URL(link.getAttribute('href'), location.origin).href);
      } catch (_) { /* ignore malformed URLs */ }
    }
  });
  load();

  return { unmount() { destroyed = true; } };
}