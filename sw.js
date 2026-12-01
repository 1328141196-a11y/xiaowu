/* 小屋攻略 Service Worker v2 —— 冷启动秒开
 *  - 导航请求：网络 1.2 秒内没回来就先用缓存壳绘制页面（自带 Loading 遮罩），
 *    网络请求继续在后台跑完并写入缓存，下次启动就是最新版。
 *  - /api/* 完全不拦截、不缓存。
 *  - sw.js / manifest.json 自身不缓存，保证浏览器能检测到更新。
 */
const CACHE_NAME = 'xiaowu-guide-v2';
const NAV_TIMEOUT = 1200;
const SHELL = [
  './',
  './index.html',
  './icon.svg',
  './icon-192.png',
  './icon-512.png',
  './icon-maskable-512.png'
];

self.addEventListener('install', function (e) {
  e.waitUntil(
    caches.open(CACHE_NAME).then(function (c) {
      return Promise.all(SHELL.map(function (u) {
        return c.add(u).catch(function () { return null; });
      }));
    }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (e) {
  e.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k !== CACHE_NAME; })
        .map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (e) {
  const req = e.request;
  if (req.method !== 'GET') return;

  let url;
  try { url = new URL(req.url); } catch (err) { return; }
  if (url.origin !== self.location.origin) return;

  const p = url.pathname;
  if (p.indexOf('/api/') !== -1 || p.endsWith('/sw.js') || p.endsWith('/manifest.json')) return;

  const isDoc = req.mode === 'navigate' || p.endsWith('.html') || p.endsWith('/');
  if (isDoc) {
    const network = fetch(req).then(function (res) {
      if (res && res.ok) {
        const copy = res.clone();
        caches.open(CACHE_NAME).then(function (c) {
          return c.put(req, copy);
        }).catch(function () {});
      }
      return res;
    });
    const keepAlive = network.catch(function () { return null; });
    if (e.waitUntil) {
      try { e.waitUntil(keepAlive); } catch (err) {}
    }
    e.respondWith(
      caches.match(req, { ignoreSearch: true }).then(function (cached) {
        if (!cached) {
          return network.catch(function () {
            return caches.match('./index.html');
          });
        }
        const fastCache = new Promise(function (resolve) {
          setTimeout(function () { resolve(cached); }, NAV_TIMEOUT);
        });
        return Promise.race([network, fastCache])
          .then(function (res) { return res || cached; })
          .catch(function () { return cached; });
      })
    );
    return;
  }

  e.respondWith(
    caches.match(req).then(function (hit) {
      if (hit) return hit;
      return fetch(req).then(function (res) {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(function (c) {
            return c.put(req, copy);
          }).catch(function () {});
        }
        return res;
      });
    })
  );
});
