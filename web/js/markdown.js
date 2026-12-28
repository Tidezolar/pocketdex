// Markdown rendering (marked + DOMPurify) and post-processing (highlight.js, code copy, table scroll, image zoom).

import { esc, openLightbox, copyText } from './ui.js';

let configured = false;

function ensureConfigured() {
  if (configured) return;
  configured = true;
  // marked 12: options are passed per call; nothing global needed.
}

export function renderMarkdown(text) {
  const raw = String(text ?? '');
  ensureConfigured();
  if (!window.marked || !window.DOMPurify) return `<pre class="md-raw">${esc(raw)}</pre>`;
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

export function enhanceMarkdown(container) {
  if (!container) return;

  container.querySelectorAll('a[href]').forEach((link) => {
    const href = link.getAttribute('href') || '';
    if (/^https?:/i.test(href)) {
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
    }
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