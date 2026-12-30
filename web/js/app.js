// PocketDex PWA entry: hash router, shared event socket, theme and auth bootstrap.

import { getToken, clearSession, setUnauthorizedHandler, syncTokenToAndroid } from './api.js';
import { EventSocket } from './ws.js';
import { initTheme } from './theme.js';
import { parseRoute, navigate } from './router.js';
import { registerServiceWorker } from './push.js';
import { toast } from './ui.js';
import { HomePage } from './pages/home.js';
import { ProjectPage } from './pages/project.js';
import { ChatPage } from './pages/chat.js';
import { FilesPage, FilePage } from './pages/files.js';
import { SettingsPage } from './pages/settings.js';
import { PairPage } from './pages/pair.js';

const appRoot = document.getElementById('app');
let socket = null;
let currentPage = null;

function dropSocket() {
  if (socket) {
    try { socket.close(); } catch { /* ignore */ }
    socket = null;
  }
}

function ensureSocket() {
  if (!getToken()) { dropSocket(); return null; }
  if (!socket) {
    socket = new EventSocket();
    socket.connect();
  }
  return socket;
}

function onSessionChange() {
  dropSocket();
  syncTokenToAndroid(getToken());
  if (getToken()) ensureSocket();
}

setUnauthorizedHandler(() => {
  clearSession();
  dropSocket();
  toast('登录已失效，请重新配对', 'error');
  navigate('/pair', { replace: true });
});

function createContext() {
  return { socket: ensureSocket(), navigate, onSessionChange };
}

const routes = {
  '': HomePage,
  project: ProjectPage,
  chat: ChatPage,
  new: ChatPage,
  files: FilesPage,
  file: FilePage,
  settings: SettingsPage,
  pair: PairPage,
};

function renderRoute() {
  const route = parseRoute();
  const authed = !!getToken();
  if (route.path === 'pair' && authed) { navigate('/', { replace: true }); return; }
  if (route.path !== 'pair' && !authed) { navigate('/pair', { replace: true }); return; }
  const Page = routes[route.path] || HomePage;

  if (currentPage && typeof currentPage.unmount === 'function') {
    try { currentPage.unmount(); } catch (error) { console.warn(error); }
  }
  currentPage = null;
  appRoot.innerHTML = '';
  const root = document.createElement('div');
  root.className = 'page-host';
  appRoot.appendChild(root);

  try {
    const ctx = createContext();
    currentPage = Page({ root, params: route.params, ctx }) || {};
  } catch (error) {
    console.error('page render failed', error);
    root.innerHTML = `<div class="empty-state"><div class="empty-title">页面出错</div><div class="empty-sub">${String((error && error.message) || error)}</div></div>`;
  }
}

function setupServiceWorkerUpdates() {
  if (!('serviceWorker' in navigator)) return;
  const hadController = !!navigator.serviceWorker.controller;
  let handled = false;
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (!hadController || handled) return;
    handled = true;
    const route = parseRoute();
    if (route.path === 'chat' || route.path === 'new') {
      // 正在对话时避免刷新丢掉输入；提示用户下次打开生效。
      toast('应用已更新，重新打开后生效', 'info', 4000);
      return;
    }
    window.location.reload();
  });
}

function boot() {
  initTheme();
  syncTokenToAndroid(getToken());
  setupServiceWorkerUpdates();
  registerServiceWorker();
  window.addEventListener('hashchange', renderRoute);
  window.addEventListener('pocketdex:visible', () => { if (socket) socket.kick(); });
  window.addEventListener('pocketdex:online', () => { if (socket) socket.kick(); });
  if (!location.hash || location.hash === '#' || location.hash === '#/') {
    if (!location.hash) location.replace('#/');
  }
  renderRoute();
  ensureSocket();
}

boot();