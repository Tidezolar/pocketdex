// Home page: recent threads + projects + new chat entry.

import { api } from '../api.js';
import { esc, icon, toast, timeAgo } from '../ui.js';
import { navigate, chatUrl, projectUrl, newChatUrl, filesUrl } from '../router.js';
import { openDirPicker } from '../dirpicker.js';
import { threadItemHtml, threadSkeletonHtml } from '../threadlist.js';
import { openModelPicker, fetchModels, currentModelView, getModelChoice } from '../modelpicker.js';

export function HomePage({ root, ctx }) {
  root.innerHTML = `
    <div class="page home-page">
      <header class="topbar home-topbar">
        <div class="brand">
          <img class="brand-logo" src="/static/icons/icon-192.png" alt="">
          <span class="brand-name">PocketDex</span>
        </div>
        <div class="topbar-actions">
          <span class="conn-pill" id="conn-pill"><span class="conn-dot"></span><span class="conn-text">连接中</span></span>
          <button class="icon-btn" id="go-files" type="button" aria-label="服务器文件" title="服务器文件">${icon('folder', 19)}</button>
          <button class="icon-btn" id="go-settings" type="button" aria-label="设置">${icon('settings', 20)}</button>
        </div>
      </header>
      <main class="page-body" id="home-body">
        <div class="ptr" id="ptr" aria-hidden="true"><span class="spinner"></span><span id="ptr-text">下拉刷新</span></div>
        <section class="home-dashboard" id="home-dashboard" aria-label="模型与额度"></section>
        <div id="home-content">
          <div class="section-head"><span class="section-title">最近对话</span></div>
          <div class="thread-list">${threadSkeletonHtml(4)}</div>
        </div>
      </main>
      <button class="fab" id="new-chat-btn" type="button">${icon('plus', 18)}<span>新建对话</span></button>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const bodyEl = $('#home-body');
  const contentEl = $('#home-content');
  const dashboardEl = $('#home-dashboard');
  const pillEl = $('#conn-pill');
  const ptrEl = $('#ptr');
  const ptrTextEl = $('#ptr-text');
  let destroyed = false;
  let loading = false;
  let loadPromise = null;
  let reloadTimer = null;
  let pendingRefresh = false;
  let cachedProjects = [];
  let touchStartY = null;
  let pulling = false;
  let refreshing = false;
  let accountData = null;
  let accountLoading = false;
  let accountError = '';
  let accountSequence = 0;
  let quotaEventTimer = null;
  let quotaEventForce = false;
  let quotaInterval = null;

  function resetPtr() {
    ptrEl.style.transform = '';
    ptrEl.classList.remove('visible', 'ready', 'refreshing');
    ptrTextEl.textContent = '下拉刷新';
  }

  function updatePill(state) {
    pillEl.classList.remove('ok', 'warn', 'bad');
    const textEl = pillEl.querySelector('.conn-text');
    if (state === 'connected') { pillEl.classList.add('ok'); textEl.textContent = '已连接'; }
    else if (state === 'connecting' || state === 'reconnecting') { pillEl.classList.add('warn'); textEl.textContent = state === 'reconnecting' ? '重连中' : '连接中'; }
    else { pillEl.classList.add('bad'); textEl.textContent = '离线'; }
  }

  function renderError(message) {
    contentEl.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">${icon('warning', 24)}</div>
        <div class="empty-title">加载失败</div>
        <div class="empty-sub">${esc(message || '请检查与服务器的连接')}</div>
        <button class="btn btn-primary" id="retry-btn" type="button">重试</button>
      </div>`;
    const retry = contentEl.querySelector('#retry-btn');
    if (retry) retry.addEventListener('click', () => load());
  }

  // -- dashboard: current model + Codex quota ---------------------------

  function quotaWindowLabel(info) {
    const mins = Number(info && info.window_minutes);
    if (mins === 300) return '5 小时额度';
    if (mins === 10080) return '每周额度';
    if (mins === 1440) return '每日额度';
    if (mins > 0 && mins % 1440 === 0) return `${mins / 1440} 天额度`;
    if (mins > 0 && mins % 60 === 0) return `${mins / 60} 小时额度`;
    return mins > 0 ? `${mins} 分钟额度` : '额度';
  }

  function resetText(resetsAt) {
    const ts = Number(resetsAt);
    if (!Number.isFinite(ts) || ts <= 0) return '';
    const date = new Date(ts * 1000);
    const now = new Date();
    const diff = date.getTime() - now.getTime();
    if (diff <= 0) return '重置时间已过';
    const hm = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
    if (diff < 60 * 60 * 1000) return `${Math.max(1, Math.round(diff / 60000))} 分钟后重置`;
    if (date.toDateString() === now.toDateString()) return `今天 ${hm} 重置`;
    const tomorrow = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
    if (date.toDateString() === tomorrow.toDateString()) return `明天 ${hm} 重置`;
    return `${date.getMonth() + 1}月${date.getDate()}日 ${hm} 重置`;
  }

  function quotaCardBody(account) {
    const cells = [];
    for (const bucket of account.buckets || []) {
      for (const key of ['primary', 'secondary']) {
        const info = bucket && bucket[key];
        if (!info) continue;
        const used = Math.max(0, Math.min(100, Number(info.used_percent) || 0));
        const remaining = Math.max(0, Math.round(100 - used));
        const level = remaining <= 10 ? 'critical' : remaining <= 30 ? 'low' : '';
        const label = quotaWindowLabel(info);
        const reset = resetText(info.resets_at);
        cells.push(`
          <div class="quota-window ${level}">
            <div class="quota-window-head">
              <span class="quota-window-label">${esc(label)}</span>
              <span class="quota-remain"><b>${remaining}%</b> 剩余</span>
            </div>
            <div class="quota-track" role="img" aria-label="${esc(label)}已用 ${used}%"><span class="quota-fill" style="width:${used}%"></span></div>
            ${reset ? `<div class="quota-reset">${esc(reset)}</div>` : ''}
          </div>`);
      }
    }
    if (!cells.length) {
      const credits = (account.buckets || []).map((bucket) => bucket && bucket.credits).find(Boolean);
      if (credits && credits.unlimited) return '<div class="quota-empty-mini">当前账号为无限额度</div>';
      return '<div class="quota-empty-mini">未返回额度窗口信息</div>';
    }
    const extras = [];
    const credits = (account.buckets || []).map((bucket) => bucket && bucket.credits).find((item) => item && (item.unlimited || item.has_credits));
    if (credits && credits.unlimited) extras.push('额外额度：无限');
    else if (credits && credits.has_credits && credits.balance != null) extras.push(`额外额度：${credits.balance}`);
    const resetCount = (account.reset_credits && Number(account.reset_credits.available_count)) || 0;
    if (resetCount > 0) extras.push(`可用重置 ×${resetCount}`);
    const notes = [];
    if (account.warning) {
      const when = account.updated_at ? ` · ${timeAgo(account.updated_at)}更新` : '';
      notes.push(`<div class="quota-note">${icon('warning', 13)}<span>${esc(account.warning)}${esc(when)}</span></div>`);
    }
    const extrasHtml = extras.length ? `<div class="quota-extras">${extras.map((text) => `<span class="quota-chip">${esc(text)}</span>`).join('')}</div>` : '';
    return `<div class="quota-grid${cells.length === 1 ? ' single' : ''}">${cells.join('')}</div>${extrasHtml}${notes.join('')}`;
  }

  function quotaCardHtml() {
    const plan = accountData && accountData.plan_label ? `<span class="quota-plan">${esc(accountData.plan_label)}</span>` : '';
    let body = '';
    if (!accountData && accountLoading) {
      body = `
        <div class="quota-grid">
          <div class="quota-window quota-skeleton"><span class="skeleton-line w60"></span><span class="skeleton-line"></span><span class="skeleton-line w40"></span></div>
          <div class="quota-window quota-skeleton"><span class="skeleton-line w60"></span><span class="skeleton-line"></span><span class="skeleton-line w40"></span></div>
        </div>`;
    } else if (accountData && accountData.available) {
      body = quotaCardBody(accountData);
    } else {
      const message = (accountData && accountData.error) || accountError || '暂时无法读取额度';
      body = `<div class="quota-error">${icon('warning', 15)}<span class="quota-error-text">${esc(message)}</span><button type="button" class="mini-btn quota-retry" data-quota-retry>重试</button></div>`;
    }
    return `
      <div class="dash-card quota-card">
        <div class="dash-head">
          <span class="dash-label">${icon('gauge', 14)}<span>Codex 额度</span>${plan}</span>
          <button type="button" class="mini-btn quota-refresh${accountLoading ? ' is-loading' : ''}" id="quota-refresh" aria-label="刷新额度" title="刷新额度">${icon('refresh', 14)}</button>
        </div>
        ${body}
      </div>`;
  }

  function modelCardHtml() {
    const view = currentModelView();
    return `
      <button type="button" class="dash-card model-card" id="dash-model-card" title="切换模型">
        <span class="dash-head">
          <span class="dash-label">${icon('spark', 14)}<span>当前模型</span></span>
          <span class="dash-more">切换 ${icon('right', 13)}</span>
        </span>
        <span class="dash-model-name">${esc(view.title)}</span>
        <span class="dash-model-sub">${esc(view.detail || '')}</span>
      </button>`;
  }

  function renderDashboard() {
    if (destroyed || !dashboardEl) return;
    dashboardEl.innerHTML = `${modelCardHtml()}${quotaCardHtml()}`;
  }

  function loadQuota({ force = false, silent = false } = {}) {
    if (destroyed) return Promise.resolve();
    const sequence = ++accountSequence;
    accountLoading = true;
    accountError = '';
    if (force || (!accountData && !silent)) renderDashboard();
    return api.account(force).then((data) => {
      if (destroyed || sequence !== accountSequence) return;
      accountData = data;
    }).catch((error) => {
      if (destroyed || sequence !== accountSequence) return;
      accountError = (error && error.message) || '额度读取失败';
      // Keep the last successful snapshot on a transient refresh failure.
    }).finally(() => {
      if (destroyed || sequence !== accountSequence) return;
      accountLoading = false;
      renderDashboard();
    });
  }

  function scheduleQuotaReload(delay = 600, force = false) {
    quotaEventForce = quotaEventForce || force;
    if (quotaEventTimer) return;
    quotaEventTimer = setTimeout(() => {
      const runForce = quotaEventForce;
      quotaEventTimer = null;
      quotaEventForce = false;
      if (!destroyed) loadQuota({ force: runForce, silent: true });
    }, delay);
  }

  function refreshModelLabels() {
    fetchModels().then(() => {
      if (!destroyed) renderDashboard();
    }).catch(() => {});
  }

  dashboardEl.addEventListener('click', (event) => {
    if (event.target.closest('#dash-model-card')) {
      openModelPicker({
        title: '切换模型',
        onSelect: () => renderDashboard(),
      });
      return;
    }
    if (event.target.closest('#quota-refresh') || event.target.closest('[data-quota-retry]')) {
      if (!accountLoading) loadQuota({ force: true });
    }
  });

  function renderData(data) {
    const threads = (data.threads || []).slice().sort((a, b) => (b.recency_at || b.updated_at || 0) - (a.recency_at || a.updated_at || 0));
    const projects = data.projects || [];
    cachedProjects = projects;
    const recent = threads.slice(0, 10);
    const parts = [];
    if (recent.length) {
      parts.push(`
        <section class="home-section">
          <div class="section-head"><span class="section-title">最近对话</span></div>
          <div class="thread-list">${recent.map((thread) => threadItemHtml(thread, { showProject: true })).join('')}</div>
        </section>`);
    }
    parts.push(`
      <section class="home-section">
        <div class="section-head">
          <span class="section-title">项目</span>
          <button class="text-btn" id="add-project-btn" type="button">${icon('plus', 14)}<span>添加项目</span></button>
        </div>
        <div class="project-list">
          ${projects.length ? projects.map((project) => `
            <button class="project-card" type="button" data-path="${esc(project.path)}">
              <span class="project-icon">${icon('folder', 20)}</span>
              <span class="project-main">
                <span class="project-name">${esc(project.name || project.path)}</span>
                <span class="project-path">${esc(project.path)}</span>
                <span class="project-meta">${project.thread_count || 0} 个对话${project.active_count ? ` · <b class="running-text">${project.active_count} 个运行中</b>` : ''}</span>
                ${project.last_title ? `<span class="project-last">最近：${esc(project.last_title)}</span>` : ''}
              </span>
              <span class="project-new" data-new="${esc(project.path)}" role="button" aria-label="在此项目新建对话">${icon('plus', 16)}</span>
            </button>`).join('') : `
            <div class="empty-mini-card">
              <div>还没有添加项目。添加服务器上的目录后，可以在其中新建对话、查看历史。</div>
              <button class="btn btn-primary btn-sm" id="add-project-empty" type="button">添加项目</button>
            </div>`}
        </div>
      </section>`);
    if (!recent.length && !projects.length) {
      parts.unshift(`
        <div class="empty-state home-empty">
          <div class="empty-icon">${icon('chat', 26)}</div>
          <div class="empty-title">开始使用 PocketDex</div>
          <div class="empty-sub">先添加一个服务器上的项目目录，然后新建对话。</div>
        </div>`);
    }
    contentEl.innerHTML = parts.join('');
  }

  function load({ silent = false } = {}) {
    if (loading) {
      if (silent) pendingRefresh = true;
      return loadPromise;
    }
    loading = true;
    if (!silent && !contentEl.querySelector('.home-section')) {
      contentEl.innerHTML = `<div class="section-head"><span class="section-title">最近对话</span></div><div class="thread-list">${threadSkeletonHtml(4)}</div>`;
    }
    loadPromise = (async () => {
      try {
        const data = await api.projects();
        if (destroyed) return;
        renderData(data);
      } catch (error) {
        if (destroyed) return;
        if (!silent) renderError(error.message);
      } finally {
        loading = false;
        loadPromise = null;
        if (pendingRefresh && !destroyed) {
          pendingRefresh = false;
          scheduleReload();
        }
      }
    })();
    return loadPromise;
  }

  function scheduleReload() {
    if (reloadTimer) return;
    reloadTimer = setTimeout(() => { reloadTimer = null; if (!destroyed) load({ silent: true }); }, 700);
  }

  function bindContent() {
    contentEl.addEventListener('click', (event) => {
      const newBtn = event.target.closest('[data-new]');
      if (newBtn) {
        event.stopPropagation();
        navigate(newChatUrl(newBtn.dataset.new));
        return;
      }
      const threadBtn = event.target.closest('[data-thread]');
      if (threadBtn) { navigate(chatUrl(threadBtn.dataset.thread)); return; }
      const projectBtn = event.target.closest('[data-path]');
      if (projectBtn) { navigate(projectUrl(projectBtn.dataset.path)); return; }
      if (event.target.closest('#add-project-btn') || event.target.closest('#add-project-empty')) {
        openDirPicker({
          title: '添加项目目录',
          onSelected: async (path) => {
            await api.addProject(path);
            toast('已添加项目', 'success');
            await load({ silent: true });
          },
        });
      }
    });
  }

  $('#go-files').addEventListener('click', () => navigate(filesUrl('~')));
  $('#go-settings').addEventListener('click', () => navigate('/settings'));
  $('#new-chat-btn').addEventListener('click', () => {
    // Prefer the most recently used project; reuse the last loaded list to skip a round trip.
    if (cachedProjects.length) {
      const target = cachedProjects.find((p) => p.path);
      if (target) { navigate(newChatUrl(target.path)); return; }
    }
    if (loading && loadPromise) {
      loadPromise.then((ok) => {
        const target = cachedProjects.find((p) => p.path);
        if (target) navigate(newChatUrl(target.path));
        else navigate(cachedProjects.length ? '/settings' : '/settings?add=1');
      });
      return;
    }
    api.projects().then((data) => {
      cachedProjects = data.projects || [];
      const projects = cachedProjects.filter((p) => p.path);
      if (projects.length) navigate(newChatUrl(projects[0].path));
      else navigate('/settings?add=1');
    }).catch(() => navigate('/settings'));
  });

  // Pull to refresh (touch). The indicator stays hidden until the user pulls down at the top.
  bodyEl.addEventListener('touchstart', (event) => {
    if (!refreshing && bodyEl.scrollTop <= 0 && event.touches.length === 1) {
      touchStartY = event.touches[0].clientY;
      pulling = true;
    }
  }, { passive: true });
  bodyEl.addEventListener('touchmove', (event) => {
    if (!pulling || touchStartY === null) return;
    if (bodyEl.scrollTop > 0) { pulling = false; touchStartY = null; resetPtr(); return; }
    const delta = event.touches[0].clientY - touchStartY;
    if (delta > 0) {
      const shift = Math.min(delta * 0.4, 48);
      const ready = shift > 34;
      ptrEl.style.transform = `translate(-50%, ${shift}px)`;
      ptrEl.classList.add('visible');
      ptrEl.classList.toggle('ready', ready);
      ptrTextEl.textContent = ready ? '松开刷新' : '下拉刷新';
    } else {
      ptrEl.style.transform = '';
      ptrEl.classList.remove('visible', 'ready');
      ptrTextEl.textContent = '下拉刷新';
    }
  }, { passive: true });
  const endPull = () => {
    if (!pulling) return;
    pulling = false;
    touchStartY = null;
    const ready = ptrEl.classList.contains('ready');
    if (!ready) { resetPtr(); return; }
    refreshing = true;
    ptrEl.style.transform = 'translate(-50%, 12px)';
    ptrEl.classList.add('visible', 'refreshing');
    ptrEl.classList.remove('ready');
    ptrTextEl.textContent = '刷新中…';
    Promise.allSettled([
      load({ silent: true }),
      loadQuota({ force: true, silent: true }),
    ]).finally(() => {
      refreshing = false;
      resetPtr();
    });
  };
  bodyEl.addEventListener('touchend', endPull, { passive: true });
  bodyEl.addEventListener('touchcancel', endPull, { passive: true });

  bindContent();
  updatePill(ctx.socket ? ctx.socket.state : 'connecting');
  renderDashboard();
  loadQuota();
  if (!getModelChoice()) refreshModelLabels();
  quotaInterval = setInterval(() => {
    if (!destroyed && !document.hidden && !accountLoading) loadQuota({ silent: true });
  }, 120000);
  const offEvent = ctx.socket ? ctx.socket.on((event) => {
    if (!event || !event.type) return;
    if (['thread.updated', 'thread.status', 'thread.name', 'turn.completed', 'thread.removed', 'connection'].includes(event.type)) scheduleReload();
    if (event.type === 'account.updated' || event.type === 'connection') scheduleQuotaReload(600);
    if (event.type === 'turn.completed') scheduleQuotaReload(1500, true);
  }) : () => {};
  const offState = ctx.socket ? ctx.socket.onState((state) => updatePill(state)) : () => {};
  const onVisible = () => {
    if (!destroyed && !accountLoading) loadQuota({ silent: true });
  };
  window.addEventListener('pocketdex:visible', onVisible);
  window.addEventListener('pocketdex:online', onVisible);
  load();

  return {
    unmount() {
      destroyed = true;
      offEvent();
      offState();
      window.removeEventListener('pocketdex:visible', onVisible);
      window.removeEventListener('pocketdex:online', onVisible);
      if (reloadTimer) clearTimeout(reloadTimer);
      if (quotaEventTimer) clearTimeout(quotaEventTimer);
      if (quotaInterval) clearInterval(quotaInterval);
    },
  };
}