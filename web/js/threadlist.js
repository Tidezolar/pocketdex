// Shared thread list item markup for home / project pages.

import { esc, icon, timeAgo } from './ui.js';

export function threadItemHtml(thread, { showProject = true } = {}) {
  const active = thread.active || thread.status === 'active';
  const title = thread.title || '未命名对话';
  const metaParts = [];
  if (showProject && thread.project) metaParts.push(thread.project);
  const when = thread.recency_at || thread.updated_at;
  if (when) metaParts.push(timeAgo(when));
  return `
    <button class="thread-item" type="button" data-thread="${esc(thread.id)}">
      <span class="thread-status${active ? ' active' : ''}"></span>
      <span class="thread-main">
        <span class="thread-title-row"><span class="thread-title">${esc(title)}</span>${active ? '<span class="thread-running">运行中</span>' : ''}</span>
        <span class="thread-meta">${esc(metaParts.join(' · '))}</span>
        ${thread.preview ? `<span class="thread-preview">${esc(thread.preview)}</span>` : ''}
      </span>
      <span class="thread-chev">${icon('right', 16)}</span>
    </button>`;
}

export function threadSkeletonHtml(count = 4) {
  return Array.from({ length: count }).map(() => `
    <div class="thread-item skeleton">
      <span class="skeleton-dot"></span>
      <span class="thread-main">
        <span class="skeleton-line w60"></span>
        <span class="skeleton-line w40"></span>
      </span>
    </div>`).join('');
}