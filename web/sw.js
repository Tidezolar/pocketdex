/* Podex service worker: app-shell cache + Web Push + notification click. */

const VERSION = 'podex-v0.11.0';
// 0.7 and older did not listen for controllerchange, so after their cached
// shell is replaced we reload open pages explicitly to pick up the new JS.
const LEGACY_SHELL = /^(?:pocketdex|podex)-v0\.(?:[0-7](?:\.|$)|10\.0$)/;
const SHELL = [
  '/',
  '/manifest.webmanifest',
  '/static/css/app.css',
  '/static/vendor/marked.min.js',
  '/static/vendor/purify.min.js',
  '/static/vendor/highlight.min.js',
  '/static/js/app.js',
  '/static/js/api.js',
  '/static/js/ws.js',
  '/static/js/ui.js',
  '/static/js/markdown.js',
  '/static/js/modelpicker.js',
  '/static/js/theme.js',
  '/static/js/router.js',
  '/static/js/push.js',
  '/static/js/dirpicker.js',
  '/static/js/threadlist.js',
  '/static/js/pages/pair.js',
  '/static/js/pages/home.js',
  '/static/js/pages/project.js',
  '/static/js/pages/chat.js',
  '/static/js/pages/files.js',
  '/static/js/pages/settings.js',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png',
  '/static/icons/apple-touch-icon.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(VERSION);
    await Promise.all(SHELL.map((url) => cache.add(new Request(url, { cache: 'reload' })).catch(() => null)));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    const hadLegacyShell = keys.some((key) => LEGACY_SHELL.test(key));
    await Promise.all(keys.filter((key) => key !== VERSION).map((key) => caches.delete(key)));
    await self.clients.claim();
    if (hadLegacyShell) {
      const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      await Promise.all(windows.map(async (client) => {
        try {
          const url = new URL(client.url);
          if (url.origin === self.location.origin && typeof client.navigate === 'function') {
            await client.navigate(client.url);
          }
        } catch (error) { /* best effort */ }
      }));
    }
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;
  if (url.pathname === '/sw.js') return;

  // Navigations: network first, fall back to the cached app shell.
  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        const cache = await caches.open(VERSION);
        cache.put('/', response.clone()).catch(() => {});
        return response;
      } catch (error) {
        const cache = await caches.open(VERSION);
        const cached = await cache.match('/');
        if (cached) return cached;
        throw error;
      }
    })());
    return;
  }

  // Static assets: cache first, fill on miss, revalidate in the background.
  event.respondWith((async () => {
    const cache = await caches.open(VERSION);
    const cached = await cache.match(request);
    if (cached) {
      fetch(request).then((response) => {
        if (response && response.ok) cache.put(request, response.clone()).catch(() => {});
      }).catch(() => {});
      return cached;
    }
    try {
      const response = await fetch(request);
      if (response && response.ok) cache.put(request, response.clone()).catch(() => {});
      return response;
    } catch (error) {
      const fallback = await cache.match('/');
      if (fallback) return fallback;
      throw error;
    }
  })());
});

self.addEventListener('push', (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (error) {
    data = { title: 'Podex', body: event.data ? event.data.text() : '' };
  }
  const title = data.title || 'Podex';
  const options = {
    body: data.body || '',
    icon: data.icon || '/static/icons/icon-192.png',
    badge: '/static/icons/icon-192.png',
    tag: data.tag || undefined,
    renotify: !!data.tag,
    data: { url: data.url || '/#/' },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const rawUrl = (event.notification.data && event.notification.data.url) || '/#/';
  let target;
  try {
    target = new URL(rawUrl, self.location.origin);
  } catch (error) {
    target = new URL('/#/', self.location.origin);
  }
  const isSameOrigin = target.origin === self.location.origin;
  event.waitUntil((async () => {
    if (!isSameOrigin) {
      await self.clients.openWindow(target.href);
      return;
    }
    const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const client = all.find((item) => item.url.startsWith(self.location.origin)) || all[0];
    if (client) {
      await client.focus();
      if (client.url !== target.href) {
        try { await client.navigate(target.href); } catch (error) { /* older browsers */ }
      }
      return;
    }
    await self.clients.openWindow(target.href);
  })());
});