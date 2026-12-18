'use strict';
// 记忆文件一变就告诉页面：小薇总结完写下确认卡、用户在设置里点了记住，都写在核心用户目录的 待确认偏好.json、用户偏好.md。
// 页面（memory-card.js）收到 creator:memory-changed 马上读一次卡，对话里的卡和左栏「设置」上的数字跟着变，不用换项目。
// 只用 fs.watch 看这一个文件夹，不轮询；一阵写入（写临时文件再换名）合成一次通知。看不了（系统不支持、文件夹删了）就不看，页面照旧在换项目、重画时读。
const fs = require('node:fs');

const FILES = new Set(['待确认偏好.json', '用户偏好.md']);
const SETTLE_MS = 200;

function watch({ dir, send, fsImpl = fs, settle = SETTLE_MS }) {
  let timer = null, watcher = null;
  const fire = () => { timer = null; try { send(); } catch { /* 窗口关了 */ } };
  try {
    fsImpl.mkdirSync(dir, { recursive: true });   // 新装的软件还没有这个文件夹；核心以后也写在这里
    watcher = fsImpl.watch(dir, { persistent: false }, (_type, name) => {
      if (name && !FILES.has(String(name))) return;   // 锁文件、别的设置文件不管；拿不到文件名时当作可能是它
      if (!timer) timer = setTimeout(fire, settle);
    });
    if (watcher && watcher.on) watcher.on('error', () => { try { watcher.close(); } catch { /* 已经关了 */ } watcher = null; });
  } catch { watcher = null; }
  return {
    watching: () => !!watcher,
    close() { if (timer) clearTimeout(timer); timer = null; try { if (watcher) watcher.close(); } catch { /* 已经关了 */ } watcher = null; },
  };
}

function register({ dir, win }) {
  return watch({ dir, send: () => { const w = win(); if (w && !w.isDestroyed()) w.webContents.send('creator:memory-changed'); } });
}

module.exports = { register, watch, FILES };
