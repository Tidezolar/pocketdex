// Settings page: server status, devices, notifications, theme, about.

import { api, clearSession, getDevice } from '../api.js';
import { esc, icon, toast, confirmSheet, timeAgo } from '../ui.js';
import { navigate } from '../router.js';
import { getThemePref, setThemePref } from '../theme.js';
import {
  pushSupported, currentPushSubscription, enableWebPush, disableWebPush,
} from '../push.js';
import { openDirPicker } from '../dirpicker.js';

export function SettingsPage({ root, params, ctx }) {
  root.innerHTML = `
    <div class="page settings-page">
      <header class="topbar">
        <button class="icon-btn" id="btn-back" type="button" aria-label="返回">${icon('back', 22)}</button>
        <div class="chat-head"><div class="chat-crumb">PocketDex</div><div class="chat-title">设置</div></div>
        <span class="topbar-spacer"></span>
      </header>
      <main class="page-body" id="settings-body">
        <section class="settings-section">
          <div class="section-head"><span class="section-title">${icon('server', 16)} 服务器</span></div>
          <div class="card" id="server-card"><div class="list-loading"><span class="spinner"></span>读取中…</div></div>
        </section>

        <section class="settings-section" id="android-section" hidden>
          <div class="section-head"><span class="section-title">${icon('phone', 16)} Android 应用</span></div>
          <div class="card">
            <div class="setting-row">
              <div class="setting-main">
                <div class="setting-title">PocketDex for Android <span id="android-version"></span></div>
                <div class="setting-desc">当前运行在 Android 应用壳中，可更换要连接的服务器地址。</div>
              </div>
            </div>
            <div class="setting-actions">
              <button class="btn btn-ghost btn-sm" id="android-server-btn" type="button">更换服务器</button>
            </div>
          </div>
        </section>

        <section class="settings-section">
          <div class="section-head"><span class="section-title">${icon('lock', 16)} 已配对设备</span></div>
          <div class="card" id="devices-card"><div class="list-loading"><span class="spinner"></span>读取中…</div></div>
          <button class="btn btn-ghost btn-danger-text btn-block" id="logout-btn" type="button">解除本机配对</button>
        </section>

        <section class="settings-section">
          <div class="section-head"><span class="section-title">${icon('bell', 16)} 完成通知</span></div>
          <div class="card" id="native-notify-card" hidden>
            <div class="setting-row">
              <div class="setting-main">
                <div class="setting-title">原生锁屏通知</div>
                <div class="setting-desc" id="native-notify-desc">在后台保持连接，任务完成时弹出系统通知，无需安装其他 App。</div>
              </div>
              <label class="switch"><input type="checkbox" id="native-notify-enabled"><span class="switch-track"></span></label>
            </div>
            <div class="setting-actions">
              <button class="btn btn-primary btn-sm" id="native-notify-permit" type="button" hidden>授予通知权限</button>
              <button class="btn btn-ghost btn-sm" id="native-notify-test" type="button">发送测试通知</button>
            </div>
            <div class="setting-hint" id="native-notify-hint"></div>
          </div>
          <div class="card" id="push-card">
            <div class="setting-row">
              <div class="setting-main">
                <div class="setting-title">浏览器推送（Web Push）</div>
                <div class="setting-desc" id="push-desc">读取中…</div>
              </div>
            </div>
            <div class="setting-actions" id="push-actions">
              <button class="btn btn-primary btn-sm" id="push-enable" type="button">开启浏览器通知</button>
              <button class="btn btn-ghost btn-sm" id="push-disable" type="button" hidden>取消订阅</button>
              <button class="btn btn-ghost btn-sm" id="push-test" type="button">发送测试通知</button>
            </div>
          </div>
          <div class="card" id="ntfy-card">
            <div class="setting-row">
              <div class="setting-main">
                <div class="setting-title">ntfy 推送</div>
                <div class="setting-desc">手机锁屏时的替代通道，可配合 ntfy App（iOS / Android）使用。</div>
              </div>
              <label class="switch"><input type="checkbox" id="ntfy-enabled"><span class="switch-track"></span></label>
            </div>
            <label class="field"><span class="field-label">服务器地址</span><input class="input" id="ntfy-url" type="url" placeholder="https://ntfy.sh" autocomplete="off"></label>
            <label class="field"><span class="field-label">主题（Topic）</span><input class="input" id="ntfy-topic" type="text" placeholder="my-pocketdex" autocomplete="off"></label>
            <label class="field"><span class="field-label">访问令牌（可选）</span><input class="input" id="ntfy-token" type="password" placeholder="未设置" autocomplete="new-password"></label>
            <div class="setting-actions">
              <button class="btn btn-primary btn-sm" id="ntfy-save" type="button">保存 ntfy 设置</button>
              <button class="btn btn-ghost btn-sm" id="ntfy-test" type="button">发送测试通知</button>
            </div>
            <div class="setting-hint" id="ntfy-hint"></div>
          </div>
        </section>

        <section class="settings-section">
          <div class="section-head"><span class="section-title">${icon('sun', 16)} 外观</span></div>
          <div class="theme-segment" id="theme-segment">
            <button type="button" data-theme-pref="system">${icon('auto', 16)}<span>跟随系统</span></button>
            <button type="button" data-theme-pref="light">${icon('sun', 16)}<span>浅色</span></button>
            <button type="button" data-theme-pref="dark">${icon('moon', 16)}<span>深色</span></button>
          </div>
        </section>

        <section class="settings-section">
          <div class="section-head"><span class="section-title">${icon('folder', 16)} 项目目录</span></div>
          <button class="btn btn-ghost btn-block" id="add-project-btn" type="button">${icon('plus', 16)} 添加项目目录</button>
        </section>

        <section class="settings-section about">
          <div class="about-name">PocketDex <span id="about-version"></span></div>
          <div class="about-desc">个人自托管的 Codex 移动端应用 · <a href="https://github.com/Tidezolar/pocketdex" target="_blank" rel="noopener noreferrer">GitHub</a></div>
        </section>
      </main>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  let destroyed = false;
  let pushSubscription = null;
  let meData = null;

  // -- Android app shell (window.PocketDexAndroid injected by MainActivity) ----
  const androidBridge = window.PocketDexAndroid || null;
  const nativeNotifyBridge = (androidBridge && typeof androidBridge.setNativeNotificationsEnabled === 'function')
    ? androidBridge : null;
  if (androidBridge) {
    $('#android-section').hidden = false;
    try {
      const appVersion = typeof androidBridge.getVersion === 'function' ? androidBridge.getVersion() : '';
      if (appVersion) $('#android-version').textContent = `v${appVersion}`;
    } catch { /* ignore */ }
    $('#android-server-btn').addEventListener('click', () => {
      try { androidBridge.openServerSettings(); } catch { toast('无法打开服务器设置', 'error'); }
    });
    if (nativeNotifyBridge) {
      $('#native-notify-card').hidden = false;
      $('#push-card').hidden = true;
      $('#ntfy-card').hidden = true;
    } else {
      $('#native-notify-card').hidden = true;
    }
  }

  // -- native Android notifications -------------------------------------
  function refreshNativeNotifyUI() {
    if (!nativeNotifyBridge) return;
    let enabled = false;
    let permitted = false;
    try {
      enabled = !!nativeNotifyBridge.getNativeNotificationsEnabled();
      permitted = !!nativeNotifyBridge.areNativeNotificationsPermitted();
    } catch { /* ignore */ }
    $('#native-notify-enabled').checked = enabled;
    $('#native-notify-test').disabled = !enabled;
    $('#native-notify-test').hidden = !permitted;
    $('#native-notify-permit').hidden = permitted;
    const hint = $('#native-notify-hint');
    if (!enabled) {
      hint.textContent = '已关闭。开启后通知栏会出现一条常驻后台通知，这是 Android 保持后台连接所必需的。';
    } else if (!permitted) {
      hint.textContent = '尚未允许系统通知权限。点击「授予通知权限」或在系统设置中允许 PocketDex 发送通知，锁屏时才能弹出提醒。';
    } else {
      hint.textContent = '已开启。任务完成、失败或中断时会弹出系统通知，点击可直接进入对应对话。若锁屏后长时间收不到，请在系统设置中允许 PocketDex 后台运行。';
    }
  }
  if (nativeNotifyBridge) {
    $('#native-notify-enabled').addEventListener('change', (event) => {
      try {
        nativeNotifyBridge.setNativeNotificationsEnabled(!!event.target.checked);
      } catch {
        toast('设置失败，请重试', 'error');
      }
      setTimeout(refreshNativeNotifyUI, 250);
    });
    $('#native-notify-permit').addEventListener('click', () => {
      try {
        nativeNotifyBridge.requestNativeNotificationPermission();
      } catch {
        toast('无法申请通知权限', 'error');
      }
      setTimeout(refreshNativeNotifyUI, 600);
    });
    $('#native-notify-test').addEventListener('click', () => {
      try {
        if (!nativeNotifyBridge.getNativeNotificationsEnabled()) {
          toast('请先开启原生锁屏通知', 'info');
          return;
        }
        if (!nativeNotifyBridge.areNativeNotificationsPermitted()) {
          nativeNotifyBridge.requestNativeNotificationPermission();
          toast('请先允许系统通知权限', 'info');
          return;
        }
        const ok = !!nativeNotifyBridge.testNativeNotification();
        toast(ok ? '测试通知已发送，请查看通知栏或锁屏' : '发送失败，请在系统设置中允许通知', ok ? 'success' : 'error', 3200);
      } catch {
        toast('测试通知发送失败', 'error');
      }
    });
    window.addEventListener('pocketdex:notify-permission', refreshNativeNotifyUI);
    window.addEventListener('pocketdex:visible', refreshNativeNotifyUI);
    refreshNativeNotifyUI();
  }

  // -- theme -----------------------------------------------------------
  function paintThemeSegment() {
    const current = getThemePref();
    root.querySelectorAll('[data-theme-pref]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.themePref === current);
    });
  }
  $('#theme-segment').addEventListener('click', (event) => {
    const btn = event.target.closest('[data-theme-pref]');
    if (!btn) return;
    setThemePref(btn.dataset.themePref);
    paintThemeSegment();
  });
  paintThemeSegment();

  // -- server ----------------------------------------------------------
  async function loadServer() {
    const card = $('#server-card');
    try {
      const data = await api.me();
      if (destroyed) return;
      meData = data;
      const connected = !!(data.app_server && data.app_server.connected);
      const lastError = (data.app_server && data.app_server.last_error) || '';
      $('#about-version').textContent = `v${(data.server && data.server.version) || ''}`;
      card.innerHTML = `
        <div class="kv-row"><span class="kv-key">服务器</span><span class="kv-val">${esc((data.server && data.server.name) || location.host)}</span></div>
        <div class="kv-row"><span class="kv-key">访问地址</span><span class="kv-val"><code>${esc(location.origin)}</code></span></div>
        <div class="kv-row"><span class="kv-key">Codex app-server</span><span class="kv-val"><span class="status-inline ${connected ? 'ok' : 'bad'}"><span class="conn-dot"></span>${connected ? '已连接' : '未连接'}</span></span></div>
        ${!connected && lastError ? `<div class="kv-row"><span class="kv-key">错误</span><span class="kv-val kv-error">${esc(lastError)}</span></div>` : ''}
        <div class="setting-actions"><button class="btn btn-ghost btn-sm" id="server-refresh" type="button">${icon('refresh', 14)} 刷新状态</button></div>`;
      const refresh = card.querySelector('#server-refresh');
      if (refresh) refresh.addEventListener('click', () => {
        loadServer().finally(() => { if (!destroyed) loadPushState(); });
        loadNotifications();
      });
    } catch (error) {
      if (destroyed) return;
      card.innerHTML = `<div class="empty-mini">${esc(error.message || '读取失败')}</div>`;
    }
  }

  // -- devices ---------------------------------------------------------
  async function loadDevices() {
    const card = $('#devices-card');
    try {
      const data = await api.devices();
      if (destroyed) return;
      const devices = data.devices || [];
      if (!devices.length) { card.innerHTML = '<div class="empty-mini">暂无已配对设备</div>'; return; }
      card.innerHTML = devices.map((device) => `
        <div class="device-row">
          <div class="device-main">
            <div class="device-name">${esc(device.name || '设备')}${device.current ? '<span class="badge">本机</span>' : ''}</div>
            <div class="device-meta">${device.last_seen_at ? `最近活跃：${timeAgo(device.last_seen_at)}` : '尚未使用'}${device.created_at ? ` · 配对于 ${timeAgo(device.created_at)}` : ''}</div>
          </div>
          ${device.current ? '' : `<button class="btn btn-ghost btn-sm btn-danger-text" type="button" data-revoke="${esc(device.id)}" data-name="${esc(device.name || '设备')}">撤销</button>`}
        </div>`).join('');
    } catch (error) {
      if (destroyed) return;
      card.innerHTML = `<div class="empty-mini">${esc(error.message || '读取失败')}</div>`;
    }
  }
  $('#devices-card').addEventListener('click', async (event) => {
    const btn = event.target.closest('[data-revoke]');
    if (!btn) return;
    const ok = await confirmSheet({
      title: '撤销设备',
      message: `撤销「${btn.dataset.name}」后，该设备需要重新配对才能访问。`,
      confirmText: '撤销',
      danger: true,
    });
    if (!ok) return;
    try {
      await api.revokeDevice(btn.dataset.revoke);
      toast('已撤销该设备', 'success');
      loadDevices();
    } catch (error) { toast(error.message, 'error'); }
  });

  $('#logout-btn').addEventListener('click', async () => {
    const ok = await confirmSheet({
      title: '解除本机配对',
      message: '解除后本设备需要重新输入配对码才能连接。',
      confirmText: '解除配对',
      danger: true,
    });
    if (!ok) return;
    try { await api.logout(); } catch { /* ignore */ }
    clearSession();
    if (ctx.onSessionChange) ctx.onSessionChange();
    navigate('/pair', { replace: true });
  });

  // -- push ------------------------------------------------------------
  async function loadPushState() {
    const desc = $('#push-desc');
    const enableBtn = $('#push-enable');
    const disableBtn = $('#push-disable');
    const supportedBrowser = pushSupported();
    const serverSupported = !meData || !meData.features || meData.features.webpush !== false;
    const webpushInfo = (meData && meData.notifications && meData.notifications.webpush) || {};
    pushSubscription = await currentPushSubscription();
    if (destroyed) return;
    if (androidBridge) {
      desc.textContent = nativeNotifyBridge
        ? 'Android 应用请使用上方的原生锁屏通知，无需浏览器 Web Push。'
        : '当前 Android 客户端版本较旧，不支持原生通知。请更新 PocketDex APK；临时仍可使用下方 ntfy 推送。';
      enableBtn.hidden = true; disableBtn.hidden = true;
      return;
    }
    if (!serverSupported) {
      desc.textContent = '服务器未安装 cryptography，Web Push 不可用。';
      enableBtn.hidden = true; disableBtn.hidden = true;
      return;
    }
    if (!supportedBrowser) {
      desc.textContent = '当前浏览器不支持 Web Push。iPhone/iPad 请先“添加到主屏幕”，从主屏幕打开后再开启（iOS 16.4+）；且需要 HTTPS 访问。';
      enableBtn.hidden = true; disableBtn.hidden = true;
      return;
    }
    if (!window.isSecureContext) {
      desc.textContent = '当前不是安全上下文（需 HTTPS 或 localhost），浏览器不会允许订阅推送。';
      enableBtn.hidden = true; disableBtn.hidden = true;
      return;
    }
    if (pushSubscription) {
      desc.textContent = `已在本浏览器订阅。服务器当前共有 ${webpushInfo.subscriptions || 0} 个订阅。`;
      enableBtn.hidden = true; disableBtn.hidden = false;
    } else {
      desc.textContent = `未在本浏览器订阅。服务器当前共有 ${webpushInfo.subscriptions || 0} 个订阅。`;
      enableBtn.hidden = false; disableBtn.hidden = true;
    }
  }

  $('#push-enable').addEventListener('click', async () => {
    const btn = $('#push-enable');
    btn.disabled = true;
    try {
      await enableWebPush();
      toast('已开启浏览器通知', 'success');
      await loadPushState();
    } catch (error) {
      toast(error.message || '开启失败', 'error');
    } finally { btn.disabled = false; }
  });
  $('#push-disable').addEventListener('click', async () => {
    const btn = $('#push-disable');
    btn.disabled = true;
    try {
      await disableWebPush();
      toast('已取消浏览器通知订阅', 'success');
      await loadPushState();
    } catch (error) {
      toast(error.message || '操作失败', 'error');
    } finally { btn.disabled = false; }
  });
  $('#push-test').addEventListener('click', () => sendTest());
  $('#ntfy-test').addEventListener('click', () => sendTest());

  async function sendTest() {
    const hint = $('#ntfy-hint');
    try {
      const res = await api.testNotification();
      const results = res.results || {};
      const summary = `ntfy: ${results.ntfy || '-'} · webpush: ${results.webpush || '-'}`;
      hint.textContent = `测试结果 — ${summary}`;
      const anyOk = results.ntfy === 'ok' || results.webpush === 'ok';
      toast(anyOk ? `测试通知已发送（${summary}）` : `没有通道发送成功（${summary}）`, anyOk ? 'success' : 'info', 3600);
    } catch (error) {
      toast(error.message || '发送失败', 'error');
    }
  }

  // -- ntfy form -------------------------------------------------------
  function fillNtfyForm() {
    const ntfy = (meData && meData.notifications && meData.notifications.ntfy) || {};
    $('#ntfy-enabled').checked = !!ntfy.enabled;
    $('#ntfy-url').value = ntfy.url || '';
    $('#ntfy-topic').value = ntfy.topic || '';
    const tokenInput = $('#ntfy-token');
    tokenInput.value = '';
    tokenInput.placeholder = ntfy.has_token ? '已保存（留空保持不变）' : '未设置';
    $('#ntfy-hint').textContent = meData && meData.notifications && meData.notifications.public_url
      ? `通知点击链接：${meData.notifications.public_url}/#/chat?id=…` : '';
  }

  async function loadNotifications() {
    try {
      const status = await api.notificationStatus();
      if (destroyed) return;
      if (meData) meData.notifications = status;
      else meData = { notifications: status };
      fillNtfyForm();
    } catch (error) {
      if (destroyed) return;
      $('#push-desc').textContent = `读取通知状态失败：${error.message || ''}`;
    }
  }

  $('#ntfy-save').addEventListener('click', async () => {
    const btn = $('#ntfy-save');
    btn.disabled = true;
    try {
      const payload = {
        enabled: $('#ntfy-enabled').checked,
        url: $('#ntfy-url').value.trim(),
        topic: $('#ntfy-topic').value.trim(),
      };
      const token = $('#ntfy-token').value.trim();
      const hasToken = meData && meData.notifications && meData.notifications.ntfy && meData.notifications.ntfy.has_token;
      if (token || !hasToken) payload.token = token;
      const status = await api.notificationSettings({ ntfy: payload });
      if (meData) meData.notifications = status;
      fillNtfyForm();
      toast('已保存 ntfy 设置', 'success');
    } catch (error) {
      toast(error.message || '保存失败', 'error');
    } finally { btn.disabled = false; }
  });

  // -- projects --------------------------------------------------------
  function openAddProject() {
    openDirPicker({
      title: '添加项目目录',
      onSelected: async (path) => {
        await api.addProject(path);
        toast('已添加项目', 'success');
      },
    });
  }
  $('#add-project-btn').addEventListener('click', openAddProject);

  $('#btn-back').addEventListener('click', () => {
    if (params.from === 'chat' || (history.length > 1 && document.referrer)) navigate('/', { replace: false });
    else navigate('/', { replace: true });
  });

  loadServer().finally(() => { if (!destroyed) loadPushState(); });
  loadDevices();
  loadNotifications();
  if (params.add === '1') setTimeout(openAddProject, 250);

  return {
    unmount() {
      destroyed = true;
      if (nativeNotifyBridge) {
        window.removeEventListener('pocketdex:notify-permission', refreshNativeNotifyUI);
        window.removeEventListener('pocketdex:visible', refreshNativeNotifyUI);
      }
    },
  };
}