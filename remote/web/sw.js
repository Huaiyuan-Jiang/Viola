// 小薇远控的离线壳：只缓存页面外壳（下面 SHELL 里的几个静态文件）。
// /api/ 和 /v1/ 开头的请求（项目数据、事件流、登录凭据）一律不碰：不读缓存、不写缓存，直接交给网络。
const PREFIX = 'creator-remote-';   // 只管带这个前缀的缓存，同一个源上别的缓存不碰
const VERSION = PREFIX + 'shell-v1';
const SHELL = [
  '/',
  '/index.html',
  '/app.css',
  '/app.js',
  '/manifest.webmanifest',
  '/icons/icon-32.png',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
];

function isDynamic(url) {
  return url.pathname.startsWith('/api/') || url.pathname.startsWith('/v1/') || url.pathname === '/api' || url.pathname === '/v1';
}

function isShell(url) {
  return SHELL.includes(url.pathname) || url.pathname.startsWith('/icons/');
}

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith(PREFIX) && k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  // 动态数据、SSE、登录：不缓存，交给浏览器照常走网络
  if (isDynamic(url)) return;
  if (req.headers.get('accept') === 'text/event-stream') return;
  if (!isShell(url)) return;
  // 外壳：先走网络拿最新的，成功就顺手更新缓存；断网时才用缓存
  event.respondWith(
    fetch(req)
      .then((res) => {
        // 电脑上的小薇没开着时，Tailscale 对每个地址都回一个光秃秃的 502/503/504：页面和外壳的脚本、样式都换成缓存里的，
        // 由页面说人话、自己重连（只换页面不换脚本的话，页面是缓存的、脚本却是 502，整页空白）
        if (res && res.status >= 502 && res.status <= 504) return caches.open(VERSION).then((cache) => cache.match(req.mode === 'navigate' ? '/index.html' : req)).then((hit) => hit || res);
        if (res && res.ok && res.type === 'basic') {
          const copy = res.clone();
          caches.open(VERSION).then((cache) => cache.put(url.pathname === '/' ? '/' : req, copy));
        }
        return res;
      })
      // 断网：只查当前版本的缓存；只有页面导航才退回 /index.html，图片、脚本等子资源缺了就是缺了
      .catch(() => caches.open(VERSION).then((cache) => cache.match(req).then((hit) => hit || (req.mode === 'navigate' ? cache.match('/index.html') : undefined)))),
  );
});
