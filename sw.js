/* 小屋攻略 Service Worker
 * 策略要点：
 *  - 主页(HTML)用 network-first：在线永远拿最新版（重新部署立即生效），离线才回落缓存。
 *    绝不能用 cache-first，否则用户会一直看到旧页面。
 *  - /api/* 完全不拦截、不缓存：AI / 视频抓取是 POST 且结果有时效性。
 *  - 静态资源(图标等)用 cache-first，可离线加载。
 *  - sw.js / manifest.json 自身不缓存，保证浏览器能检测到更新。
 */
const CACHE_NAME = 'xiaowu-guide-v1';
const SHELL = [
  './',
  './index.html',
  './icon.svg',
  './icon-192.png',
  './icon-512.png'
];

self.addEventListener('install', function (e) {
  e.waitUntil(
    caches.open(CACHE_NAME).then(function (c) {
      // 逐个添加，任一失败不影响整体安装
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
  const url = new URL(req.url);

  // 只处理同源 GET
  if (req.method !== 'GET') return;
  if (url.origin !== self.location.origin) return;

  const p = url.pathname;
  // 动态接口与 SW/manifest 自身：直接走网络，绝不缓存
  if (p.indexOf('/api/') !== -1 || p.endsWith('/sw.js') || p.endsWith('/manifest.json')) return;

  // 主页 / 导航请求：network-first
  const isDoc = req.mode === 'navigate' || p.endsWith('.html') || p.endsWith('/');
  if (isDoc) {
    e.respondWith(
      fetch(req).then(function (res) {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(function (c) { c.put(req, copy); });
        }
        return res;
      }).catch(function () {
        return caches.match(req).then(function (hit) {
          return hit || caches.match('./index.html');
        });
      })
    );
    return;
  }

  // 其余静态资源：cache-first
  e.respondWith(
    caches.match(req).then(function (hit) {
      if (hit) return hit;
      return fetch(req).then(function (res) {
        if (res && res.ok) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then(function (c) { c.put(req, copy); });
        }
        return res;
      });
    })
  );
});
