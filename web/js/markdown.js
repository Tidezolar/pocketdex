// Markdown rendering (marked + DOMPurify) and post-processing (highlight.js, code copy, table scroll, image zoom).

import { esc, openLightbox, copyText } from './ui.js';
import { fileUrl } from './router.js';

let configured = false;

function ensureConfigured() {
  if (configured) return;
  configured = true;
  // marked 12: options are passed per call; nothing global needed.
}

// CommonMark requires a closing ** preceded by punctuation to be followed by
// whitespace/punctuation. Chinese replies often write **注意：**不要…, which
// would otherwise show literal asterisks. Move the trailing punctuation out of
// the bold span (rendered text stays identical) while skipping code spans.
const CJK_TRAILING_PUNCT = '：，。！？；、）】」』》〉…—';
const BOLD_CJK_END = new RegExp(`\\*\\*((?:(?!\\*\\*)[^\\n])+?)([${CJK_TRAILING_PUNCT}])\\*\\*(?=[^\\s*])`, 'g');

export function normalizeCjkEmphasis(raw) {
  const parts = String(raw ?? '').split(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/g);
  for (let i = 0; i < parts.length; i += 2) {
    parts[i] = parts[i].replace(BOLD_CJK_END, '**$1**$2');
  }
  return parts.join('');
}

export function renderMarkdown(text) {
  const raw = normalizeCjkEmphasis(text);
  ensureConfigured();
  if (!window.marked || !window.DOMPurify) return `<pre class="md-raw">${esc(String(text ?? ''))}</pre>`;
  let html;
  try {
    html = window.marked.parse(raw, { gfm: true, breaks: true, async: false });
  } catch (error) {
    return `<pre class="md-raw">${esc(raw)}</pre>`;
  }
  try {
    return window.DOMPurify.sanitize(html, {
      ADD_ATTR: ['target', 'rel'],
      FORBID_TAGS: ['style', 'iframe', 'form', 'input', 'button', 'textarea', 'select', 'object', 'embed', 'audio', 'video'],
      FORBID_ATTR: ['style', 'onerror', 'onload'],
    });
  } catch (error) {
    return `<pre class="md-raw">${esc(raw)}</pre>`;
  }
}

function decodeSafe(value) {
  try { return decodeURIComponent(value); } catch { return value; }
}

function normalizePosixPath(value) {
  const parts = [];
  for (const segment of String(value).split('/')) {
    if (!segment || segment === '.') continue;
    if (segment === '..') {
      if (parts.length) parts.pop();
      continue;
    }
    parts.push(segment);
  }
  return `/${parts.join('/')}`;
}

const NON_LOCAL_PREFIXES = ['http://', 'https://', 'mailto:', 'tel:', 'data:', 'javascript:', 'blob:'];

export function resolveLocalHref(href, basePath = '') {
  const raw = String(href || '').trim();
  if (!raw) return null;
  const lower = raw.toLowerCase();
  if (NON_LOCAL_PREFIXES.some((prefix) => lower.startsWith(prefix))) return null;
  if (raw.startsWith('#')) return null;
  let value = raw;
  if (lower.startsWith('file://')) value = raw.slice(7);
  value = decodeSafe(value.split('#')[0].split('?')[0]).trim();
  if (!value) return null;
  if (value.startsWith('~/')) return value;
  if (value.startsWith('/')) return normalizePosixPath(value);
  const base = String(basePath || '').trim();
  if (!base) return null;
  return normalizePosixPath(`${base.replace(/\/+$/, '')}/${value}`);
}

export function enhanceMarkdown(container, { basePath = '' } = {}) {
  if (!container) return;

  container.querySelectorAll('a[href]').forEach((link) => {
    const href = link.getAttribute('href') || '';
    if (/^https?:/i.test(href)) {
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      return;
    }
    const localPath = resolveLocalHref(href, basePath);
    if (!localPath) return;
    link.setAttribute('href', fileUrl(localPath));
    link.classList.add('md-local-link');
    link.dataset.localPath = localPath;
  });

  container.querySelectorAll('img').forEach((img) => {
    img.loading = 'lazy';
    img.decoding = 'async';
    img.classList.add('md-img');
    if (!img.dataset.zoom) {
      img.dataset.zoom = '1';
      img.addEventListener('click', () => openLightbox(img.currentSrc || img.src, img.alt || ''));
    }
  });

  container.querySelectorAll('pre > code').forEach((code) => {
    const pre = code.parentElement;
    if (pre.parentElement && pre.parentElement.classList.contains('code-block')) return;
    const langClass = Array.from(code.classList).find((cls) => cls.startsWith('language-'));
    const lang = langClass ? langClass.slice('language-'.length) : '';
    if (window.hljs) {
      try { window.hljs.highlightElement(code); } catch { /* ignore */ }
    }
    const wrapper = document.createElement('div');
    wrapper.className = 'code-block';
    const head = document.createElement('div');
    head.className = 'code-head';
    const label = document.createElement('span');
    label.className = 'code-lang';
    label.textContent = lang || 'code';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'code-copy';
    button.textContent = '复制';
    button.addEventListener('click', async () => {
      const ok = await copyText(code.textContent || '');
      button.textContent = ok ? '已复制' : '复制失败';
      setTimeout(() => { button.textContent = '复制'; }, 1400);
    });
    head.append(label, button);
    pre.parentNode.insertBefore(wrapper, pre);
    wrapper.append(head, pre);
  });

  container.querySelectorAll('table').forEach((table) => {
    if (table.parentElement && table.parentElement.classList.contains('table-wrap')) return;
    const wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    table.parentNode.insertBefore(wrap, table);
    wrap.appendChild(table);
  });
}