// Podex API client: same-origin fetch with device token from localStorage.

const TOKEN_KEY = 'podex.token';
const DEVICE_KEY = 'podex.device';
const LEGACY_TOKEN_KEY = 'pocketdex.token';
const LEGACY_DEVICE_KEY = 'pocketdex.device';

// Carry the existing PocketDex session over after the rename.
try {
  if (!localStorage.getItem(TOKEN_KEY) && localStorage.getItem(LEGACY_TOKEN_KEY)) {
    localStorage.setItem(TOKEN_KEY, localStorage.getItem(LEGACY_TOKEN_KEY));
  }
  if (!localStorage.getItem(DEVICE_KEY) && localStorage.getItem(LEGACY_DEVICE_KEY)) {
    localStorage.setItem(DEVICE_KEY, localStorage.getItem(LEGACY_DEVICE_KEY));
  }
} catch { /* private mode */ }

export class ApiError extends Error {
  constructor(message, status = 0, code = 'error') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

export function getToken() {
  try { return localStorage.getItem(TOKEN_KEY) || ''; } catch { return ''; }
}

export function getDevice() {
  try { return JSON.parse(localStorage.getItem(DEVICE_KEY) || 'null'); } catch { return null; }
}

export function setSession(token, device) {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(DEVICE_KEY, JSON.stringify(device || null));
  syncTokenToAndroid(token);
}

export function clearSession() {
  try {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(DEVICE_KEY);
  } catch { /* ignore */ }
  syncTokenToAndroid('');
}

/** Mirror the device token into the Android shell so its foreground service can use /api/ws. */
export function syncTokenToAndroid(token) {
  try {
    const bridge = window.PodexAndroid || window.PocketDexAndroid || null;
    if (bridge && typeof bridge.setAuthToken === 'function') bridge.setAuthToken(token || '');
  } catch { /* ignore */ }
}

let unauthorizedHandler = null;
export function setUnauthorizedHandler(fn) { unauthorizedHandler = fn; }

async function request(method, path, { body, formData, auth = true, timeout = 30000 } = {}) {
  const headers = {};
  if (auth && getToken()) headers.Authorization = `Bearer ${getToken()}`;
  let payload;
  if (formData) {
    payload = formData;
  } else if (body !== undefined) {
    headers['Content-Type'] = 'application/json';
    payload = JSON.stringify(body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  let response;
  try {
    response = await fetch(path, { method, headers, body: payload, signal: controller.signal, cache: 'no-store' });
  } catch (error) {
    const message = error && error.name === 'AbortError' ? '请求超时，请稍后重试' : '网络连接失败，请检查服务器';
    throw new ApiError(message, 0, 'network');
  } finally {
    clearTimeout(timer);
  }
  const text = await response.text();
  let data = null;
  if (text) { try { data = JSON.parse(text); } catch { data = null; } }
  if (!response.ok) {
    const message = (data && data.error && data.error.message) || `请求失败（${response.status}）`;
    const code = (data && data.error && data.error.code) || 'http_error';
    if (response.status === 401 && auth && unauthorizedHandler) unauthorizedHandler();
    throw new ApiError(message, response.status, code);
  }
  return data;
}

export const api = {
  info: () => request('GET', '/api/info', { auth: false }),
  health: () => request('GET', '/api/health', { auth: false }),
  pair: (code, deviceName) => request('POST', '/api/pair', { body: { code, device_name: deviceName }, auth: false }),
  me: () => request('GET', '/api/me'),
  devices: () => request('GET', '/api/devices'),
  revokeDevice: (id) => request('DELETE', `/api/devices/${encodeURIComponent(id)}`),
  logout: () => request('POST', '/api/logout', { body: {} }),

  projects: () => request('GET', '/api/projects'),
  addProject: (path) => request('POST', '/api/projects', { body: { path } }),
  removeProject: (path) => request('DELETE', '/api/projects', { body: { path } }),
  dirs: (path) => request('GET', `/api/fs/dirs${path ? `?path=${encodeURIComponent(path)}` : ''}`),
  files: (path) => request('GET', `/api/files?path=${encodeURIComponent(path)}`),
  readFile: (path) => request('GET', `/api/files/read?path=${encodeURIComponent(path)}`),
  searchFiles: (cwd, q) => request(
    'GET',
    `/api/files/search?cwd=${encodeURIComponent(cwd)}&q=${encodeURIComponent(q)}`,
    { timeout: 12000 },
  ),
  skills: (cwd, refresh = false) => request(
    'GET',
    `/api/skills?cwd=${encodeURIComponent(cwd)}${refresh ? '&refresh=1' : ''}`,
    { timeout: 20000 },
  ),
  models: (refresh = false) => request('GET', `/api/models${refresh ? '?refresh=1' : ''}`, { timeout: 30000 }),
  account: (refresh = false) => request('GET', `/api/account${refresh ? '?refresh=1' : ''}`, { timeout: 20000 }),

  threads: (cwd) => request('GET', `/api/threads${cwd ? `?cwd=${encodeURIComponent(cwd)}` : ''}`),
  thread: (id) => request('GET', `/api/threads/${encodeURIComponent(id)}`),
  turns: (id, { cursor = null, limit = 8, lite = false } = {}) => {
    const query = new URLSearchParams({ limit: String(limit) });
    if (cursor) query.set('cursor', cursor);
    if (lite) query.set('lite', '1');
    return request('GET', `/api/threads/${encodeURIComponent(id)}/turns?${query.toString()}`);
  },
  item: (id, turnId, itemId) => request(
    'GET',
    `/api/threads/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}?turn_id=${encodeURIComponent(turnId || '')}`,
  ),
  sendMessage: (id, payload) => request('POST', `/api/threads/${encodeURIComponent(id)}/messages`, { body: payload, timeout: 60000 }),
  interrupt: (id) => request('POST', `/api/threads/${encodeURIComponent(id)}/interrupt`, { body: {} }),
  rename: (id, name) => request('POST', `/api/threads/${encodeURIComponent(id)}/rename`, { body: { name } }),
  deleteThread: (id) => request('DELETE', `/api/threads/${encodeURIComponent(id)}`),
  review: (id) => request('POST', `/api/threads/${encodeURIComponent(id)}/review`, { body: {}, timeout: 60000 }),
  compact: (id) => request('POST', `/api/threads/${encodeURIComponent(id)}/compact`, { body: {}, timeout: 60000 }),

  approvals: (threadId) => request('GET', `/api/approvals${threadId ? `?thread_id=${encodeURIComponent(threadId)}` : ''}`),
  resolveApproval: (id, decision) => request('POST', `/api/approvals/${encodeURIComponent(id)}`, { body: { decision } }),

  upload: (file) => {
    const form = new FormData();
    form.append('file', file, file.name || 'file');
    return request('POST', '/api/uploads', { formData: form, timeout: 60000 });
  },

  notificationStatus: () => request('GET', '/api/notifications/status'),
  vapidKey: () => request('GET', '/api/notifications/vapid'),
  notificationSettings: (payload) => request('PUT', '/api/notifications/settings', { body: payload }),
  subscribePush: (subscription) => request('POST', '/api/notifications/subscribe', { body: { subscription } }),
  unsubscribePush: (endpoint) => request('POST', '/api/notifications/unsubscribe', { body: { endpoint } }),
  testNotification: () => request('POST', '/api/notifications/test', { body: {} }),
};