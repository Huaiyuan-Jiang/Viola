// 系统通知的那一头：隔几秒看一眼最近几个项目，有该叫你的事就弹一条（几件一起来合成一条），点了回到那个项目、那个问题。
// 自查模式（smoke、hiddenCheck、check.userData）下绝不弹：用的通知类换成只记账的替身，它要是被调用就记进 exposeAttempts（验收要求那本账是空的），
// 本来会弹什么记在 wouldShow 里给检查看。设置存在用户目录的 notify.json，只存三档里的哪一档。
// icon：通知里那张图（软件图标 icon/viola.ico 的路径）。通知头上的名字和小图标由开始菜单里的「小薇」快捷方式定（launcher/打开.cs 的 StartMenu），
// 这张图是通知正文旁边那一张，没有快捷方式（从源码起）时也看得出是小薇（通知上的名字和图标要是小薇，不是 Electron）。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const N = require('./notify.cjs');
// 一件事来了先不弹，等 6 秒；这期间又来新的就再等 6 秒，最多从第一件起等 15 秒。首页 5 秒查一次，前后两次查到的也能合成一条。
const MERGE_MS = 6000, MERGE_MAX_MS = 15000;

// refresh：让主进程把最近几个项目重查一遍（查完它会调 observe）。viewing：窗口在前面、正开着哪个项目，不在前面就是 null。
module.exports = function notifyHost({Notification, checking, silent = false, icon = null, exposeAttempts, userData, refresh, viewing, raise, navigate}) {
  // 自查模式下的替身：谁 new 了它、调了 show，都只记一笔，不碰系统。
  class Recorder { static isSupported() { return true; } constructor(o) { this.o = o; } on() { return this; } show() { exposeAttempts.push({window: 'notification', call: 'show', at: Date.now(), title: this.o && this.o.title}); } }
  const Toast = checking ? Recorder : Notification;
  const file = path.join(userData, 'notify.json'), wouldShow = [], alive = new Set();
  let mode = 'all', seen = {}, pending = [], timer = null, firstAt = 0, busy = false, problem = null, sentAt = 0, pretend;   // pretend：只在自查时用，假装窗口在前面、正看着哪个项目
  try { const saved = JSON.parse(fs.readFileSync(file, 'utf8')); if (N.MODES.includes(saved.mode)) mode = saved.mode; } catch {}
  function setMode(next) {
    if (!N.MODES.includes(next)) throw Error('没有这一档。');
    mode = next; fs.mkdirSync(userData, {recursive: true}); fs.writeFileSync(file, JSON.stringify({mode}));
    if (mode === 'off') { pending = []; clearTimeout(timer); timer = null; }
    return status();
  }
  function deliver(n) {
    if (checking) { wouldShow.push(Object.assign({at: Date.now()}, n, icon ? {icon} : {})); return; }
    if (!Toast.isSupported()) { problem = {kind: 'unsupported', at: Date.now()}; return; }
    const t = new Toast(Object.assign({title: n.title, body: n.body}, icon ? {icon} : {}, silent ? {silent: true} : {}));   // 静音起的（隐身桌面、CREATOR_MUTE=1）不响系统提示音
    alive.add(t);   // 留着引用，不然点了它系统找不到是谁
    t.on('click', () => { alive.delete(t); raise(); navigate(n.target); });
    t.on('close', () => alive.delete(t));
    t.on('failed', (_e, error) => { alive.delete(t); problem = {kind: 'failed', error: String(error || ''), at: Date.now()}; });
    t.on('show', () => { problem = null; sentAt = Date.now(); });
    t.show();
  }
  function flush() { clearTimeout(timer); timer = null; const n = N.compose(pending); pending = []; if (n) deliver(n); }
  // 每次拿到最近几个项目的 state 都过一遍（首页刷新和定时重查都会进来）。
  function observe(rows) {
    const got = N.look(seen, rows); seen = got.seen;
    const take = N.pick(got.events, {mode, viewing: checking && pretend !== undefined ? pretend : viewing()});
    if (!take.length) return;
    if (!pending.length) firstAt = Date.now();
    pending.push(...take); clearTimeout(timer);
    timer = setTimeout(flush, Math.max(0, Math.min(MERGE_MS, firstAt + MERGE_MAX_MS - Date.now())));
  }
  async function tick() {
    if (mode === 'off' || busy) return;
    busy = true; try { await refresh(); } catch {} finally { busy = false; }
  }
  function test() {
    deliver({title: '试发一条：小薇的通知', body: 'AI 等你回复、活做完或停下的时候，会像这样提醒你。点它会回到软件。', target: null});
    return status();
  }
  // 软件自己要说的一句（关窗口收进托盘时那句）：通知关了就不说
  function say(n) { if (mode !== 'off') deliver(n); }
  function status() { return {mode, supported: checking ? true : Toast.isSupported(), problem, sentAt}; }
  return {observe, tick, setMode, test, say, status, wouldShow, flush, get pending() { return pending.length; }, get toastClass() { return Toast; }, pretend(folder) { if (checking) pretend = folder; }, get mode() { return mode; }};
};
