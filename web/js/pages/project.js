// Project page: threads of a single project directory.

import { api } from '../api.js';
import { esc, icon, toast } from '../ui.js';
import { navigate, chatUrl, newChatUrl, filesUrl } from '../router.js';
import { threadItemHtml, threadSkeletonHtml } from '../threadlist.js';
import { confirmSheet } from '../ui.js';

export function ProjectPage({ root, params, ctx }) {
  const path = params.path || '';
  if (!path) {
    navigate('/', { replace: true });
    return { unmount() {} };
  }
  const name = path.split('/').filter(Boolean).pop() || path;

  root.innerHTML = `
    <div class="page project-page">
      <header class="topbar">
        <button class="icon-btn" id="btn-back" type="button" aria-label="返回">${icon('back', 22)}</button>
        <div class="chat-head">
          <div class="chat-crumb">项目</div>
          <div class="chat-title">${esc(name)}</div>
        </div>
        <button class="icon-btn" id="btn-remove" type="button" aria-label="移除项目">${icon('trash', 18)}</button>
      </header>
      <div class="project-path-bar">
        <code title="${esc(path)}">${esc(path)}</code>
        <button class="mini-btn" id="btn-files" type="button">${icon('folder', 14)}<span>文件</span></button>
      </div>
      <main class="page-body" id="project-body">
        <div class="thread-list" id="project-threads">${threadSkeletonHtml(4)}</div>
      </main>
      <button class="fab" id="new-chat-btn" type="button">${icon('plus', 18)}<span>新建对话</span></button>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const listEl = $('#project-threads');
  let destroyed = false;
  let reloadTimer = null;
  let loading = false;
  let pendingRefresh = false;

  function renderThreads(threads) {
    if (!threads.length) {
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">${icon('chat', 26)}</div>
          <div class="empty-title">这个项目还没有对话</div>
          <div class="empty-sub">点击右下角按钮，在此目录中新建一个对话。</div>
        </div>`;
      return;
    }
    listEl.innerHTML = threads.map((thread) => threadItemHtml(thread, { showProject: false })).join('');
  }

  async function load() {
    if (loading) { pendingRefresh = true; return; }
    loading = true;
    try {
      const data = await api.threads(path);
      if (destroyed) return;
      renderThreads(data.threads || []);
    } catch (error) {
      if (destroyed) return;
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">${icon('warning', 24)}</div>
          <div class="empty-title">加载失败</div>
          <div class="empty-sub">${esc(error.message || '')}</div>
          <button class="btn btn-primary" id="retry-btn" type="button">重试</button>
        </div>`;
      const retry = listEl.querySelector('#retry-btn');
      if (retry) retry.addEventListener('click', () => load());
    } finally {
      loading = false;
      if (pendingRefresh && !destroyed) {
        pendingRefresh = false;
        scheduleReload();
      }
    }
  }

  function scheduleReload() {
    if (reloadTimer) return;
    reloadTimer = setTimeout(() => { reloadTimer = null; if (!destroyed) load(); }, 700);
  }

  $('#btn-back').addEventListener('click', () => navigate('/', { replace: true }));
  $('#btn-files').addEventListener('click', () => navigate(filesUrl(path)));
  $('#new-chat-btn').addEventListener('click', () => navigate(newChatUrl(path)));
  $('#btn-remove').addEventListener('click', async () => {
    const ok = await confirmSheet({
      title: '移除项目',
      message: `从 PocketDex 项目列表中移除「${name}」？服务器上的文件和历史对话不会被删除，再次添加该目录即可恢复显示。`,
      confirmText: '移除',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.removeProject(path);
      toast('已移除项目', 'success');
      navigate('/', { replace: true });
    } catch (error) { toast(error.message, 'error'); }
  });
  listEl.addEventListener('click', (event) => {
    const btn = event.target.closest('[data-thread]');
    if (btn) navigate(chatUrl(btn.dataset.thread));
  });

  const offEvent = ctx.socket ? ctx.socket.on((event) => {
    if (!event || !event.type) return;
    if (['thread.updated', 'thread.status', 'thread.name', 'turn.completed', 'thread.removed'].includes(event.type)) scheduleReload();
  }) : () => {};
  load();

  return {
    unmount() {
      destroyed = true;
      offEvent();
      if (reloadTimer) clearTimeout(reloadTimer);
    },
  };
}