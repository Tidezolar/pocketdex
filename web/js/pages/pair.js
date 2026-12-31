// Device pairing page: one-time code + device name -> device token.

import { api, setSession, getToken } from '../api.js';
import { esc, guessDeviceName, icon } from '../ui.js';
import { navigate } from '../router.js';

export function PairPage({ root, params, ctx }) {
  if (getToken()) {
    navigate('/', { replace: true });
    return { unmount() {} };
  }
  const initialCode = (params.code || '').toUpperCase();
  let savedName = '';
  try { savedName = localStorage.getItem('podex.deviceName') || localStorage.getItem('pocketdex.deviceName') || ''; } catch { /* ignore */ }
  if (!savedName) savedName = guessDeviceName();

  root.innerHTML = `
    <div class="page pair-page">
      <main class="pair-main">
        <div class="pair-hero">
          <img class="pair-logo" src="/static/icons/icon-192.png" alt="Podex">
          <h1>Podex</h1>
          <p class="pair-tagline">在你自己的服务器上，用手机使用 Codex</p>
        </div>
        <form class="pair-card" id="pair-form" novalidate>
          <div class="pair-server">
            <span class="conn-dot" id="server-dot"></span>
            <span id="server-label">${esc(location.host)}</span>
          </div>
          <label class="field">
            <span class="field-label">配对码</span>
            <input class="input input-code" id="pair-code" name="code" inputmode="text" autocapitalize="characters" autocomplete="off" autocorrect="off" spellcheck="false" maxlength="16" placeholder="8 位配对码" value="${esc(initialCode)}" required>
          </label>
          <label class="field">
            <span class="field-label">设备名称</span>
            <input class="input" id="pair-name" maxlength="40" placeholder="例如：我的 iPhone" value="${esc(savedName)}" required>
          </label>
          <div class="form-error" id="pair-error" hidden></div>
          <button class="btn btn-primary btn-block" id="pair-submit" type="submit">配对并连接</button>
          <p class="pair-help">在服务器上运行 <code>python -m podex pair</code> 生成一次性配对码（10 分钟内有效）。</p>
        </form>
      </main>
    </div>`;

  const $ = (sel) => root.querySelector(sel);
  const form = $('#pair-form');
  const codeInput = $('#pair-code');
  const nameInput = $('#pair-name');
  const errorEl = $('#pair-error');
  const submitBtn = $('#pair-submit');
  const serverDot = $('#server-dot');
  const serverLabel = $('#server-label');

  api.info().then((info) => {
    if (info && info.app) {
      serverDot.classList.add('ok');
      serverLabel.textContent = `${info.server_name || location.host} · v${info.version || ''}`;
    }
  }).catch(() => {
    serverDot.classList.add('bad');
    serverLabel.textContent = `${location.host} · 服务器未响应`;
  });

  function showError(message) {
    errorEl.textContent = message;
    errorEl.hidden = false;
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    errorEl.hidden = true;
    const code = codeInput.value.replace(/\s+/g, '').toUpperCase();
    const deviceName = nameInput.value.trim();
    if (!code) { showError('请输入配对码'); codeInput.focus(); return; }
    if (!deviceName) { showError('请输入设备名称'); nameInput.focus(); return; }
    submitBtn.disabled = true;
    submitBtn.textContent = '配对中…';
    try {
      const res = await api.pair(code, deviceName);
      const device = res.device || { id: '', name: deviceName };
      setSession(res.token, { id: device.id, name: device.name || deviceName });
      try { localStorage.setItem('podex.deviceName', deviceName); } catch { /* ignore */ }
      if (ctx.onSessionChange) ctx.onSessionChange();
      navigate('/', { replace: true });
    } catch (error) {
      showError(error.message || '配对失败');
      submitBtn.disabled = false;
      submitBtn.textContent = '配对并连接';
    }
  });

  return { unmount() {} };
}