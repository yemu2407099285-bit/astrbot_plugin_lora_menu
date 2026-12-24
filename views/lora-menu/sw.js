// 圣翼生图台 PWA service worker —— 只缓存明确列出的公开静态壳，其他一律走网络。
// 绝不缓存 /api/*（尤其图库图片是鉴权私有资源）。
const CACHE = 'seraph-shell-v2';
const SHELL = new Set(['/', '/manifest.json', '/icons/icon-192.png', '/icons/icon-512.png', '/favicon.ico']);

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll([...SHELL])).catch(() => {}));
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const k of await caches.keys()) if (k !== CACHE && k.startsWith('seraph-shell-')) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin !== self.location.origin) return;
  if (!SHELL.has(u.pathname)) return;   // 只有白名单公开静态资源；其余不拦截、不缓存
  event.respondWith(
    fetch(req).then((r) => {
      if (r && r.ok) { const copy = r.clone(); caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {}); }
      return r;
    }).catch(() => caches.match(req))
  );
});
