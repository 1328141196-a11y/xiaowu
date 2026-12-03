/* 小屋攻略 Service Worker v3 —— 联网永远显示最新版
 *  - 导航请求：直接走网络（Render 原生等待页已可接受），成功后写入缓存
 *  - 断网时才回退缓存，保证离线可看
 *  - /api/*、sw.js、manifest.json 不拦截、不缓存
 *  - 升级激活时删除旧缓存，并自动刷新已打开的旧页面一次
 */
const CACHE_NAME = 'xiaowu-guide-v3';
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
    })
    .then(function () { return self.clients.claim(); })
    .then(function () {
      return self.clients.matchAll({ type: 'window', includeUncontrolled: false })
        .then(function (list) {
          return Promise.all(list.map(function (cl) {
            try {
              if (cl.url.indexOf('swv=3') >= 0) return null;
              var u = new URL(cl.url);
              u.searchParams.set('swv', '3');
              return cl.navigate(u.href).catch(function () { return null; });
            } catch (err) { return null; }
          }));
        });
    })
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
    e.respondWith(
      fetch(req).then(function (res) {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(function (c) {
            return c.put(req, copy);
          }).catch(function () {});
        }
        return res;
      }).catch(function () {
        return caches.match(req, { ignoreSearch: true })
          .then(function (hit) { return hit || caches.match('./index.html'); });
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
