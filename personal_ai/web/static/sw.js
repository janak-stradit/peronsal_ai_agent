/* Personal AI service worker.
   - Pages always come from the network when it is reachable.
   - The last Today page is kept on this device so it opens offline. It is personal, so it is
     deleted on sign-out and whenever the session has ended.
   - Nothing else that is personal is stored: other pages show offline.html instead. */
const SHELL = 'pai-shell-v14', PRIVATE = 'pai-private-v1', TODAY = '/dashboard';
const FILES = ['/static/offline.html', '/static/style.css', '/static/today.css', '/static/app.js', '/static/giant.js', '/static/voice.js',
  '/static/fonts/bricolage-grotesque.woff2', '/static/fonts/figtree.woff2', '/static/icons/icon-192.png',
  ...['rest', 'wave', 'wave2', 'work', 'shy'].map((m) => `/static/giant/${m}.webp`)];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => ![SHELL, PRIVATE].includes(k)).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

async function page(request, url) {
  let response;
  try {
    response = await fetch(request);
  } catch (err) {
    const saved = url.pathname === TODAY || url.pathname === '/' ? await caches.match(TODAY, { cacheName: PRIVATE }) : null;
    if (!saved) return (await caches.match('/static/offline.html')) || Response.error();
    const html = (await saved.text()).replace('<html lang="en">', '<html lang="en" data-offline>');
    return new Response(html, { headers: { 'Content-Type': 'text/html; charset=utf-8' } });
  }
  if (url.pathname === '/login' || (url.pathname === TODAY && response.type === 'opaqueredirect')) {
    await caches.delete(PRIVATE);  // signed out
  } else if (url.pathname === TODAY && !url.search && response.ok) {
    const copy = response.clone();
    const html = await copy.text();
    if (!html.includes('data-running="1"')) {
      const cache = await caches.open(PRIVATE);
      await cache.put(TODAY, new Response(html, { headers: { 'Content-Type': 'text/html; charset=utf-8' } }));
    }
  }
  return response;
}

async function asset(request) {
  try {
    const response = await fetch(request);
    if (response.ok) (await caches.open(SHELL)).put(request, response.clone());
    return response;
  } catch (err) {
    return (await caches.match(request, { cacheName: SHELL })) || Response.error();
  }
}

// A routine finished. The message holds a headline and a page of this app to open.
self.addEventListener('push', (e) => {
  let m = {};
  try { m = e.data.json(); } catch (err) {}
  e.waitUntil(self.registration.showNotification(m.title || 'Something is ready', {
    body: m.body || '', icon: '/static/icons/icon-192.png', data: { url: m.url || '/dashboard' } }));
});
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || '/dashboard', self.location.origin);
  if (url.origin !== self.location.origin) return;
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then((open) => {
    const same = open.find((c) => c.url === url.href);
    return same ? same.focus() : self.clients.openWindow(url.href);
  }));
});

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;
  if (e.request.method === 'POST' && url.pathname === '/logout') { e.waitUntil(caches.delete(PRIVATE)); return; }
  if (e.request.method !== 'GET') return;
  if (e.request.mode === 'navigate') e.respondWith(page(e.request, url));
  else if (url.pathname.startsWith('/static/')) e.respondWith(asset(e.request));
});
