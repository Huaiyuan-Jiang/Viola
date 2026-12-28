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
// film：审片那头（film-review/install.cjs）{begin(文件夹, state), ended(一件事, 没人在干活了)}：带队做完一件先问它，出了成片它自己叫（在软件里，或者从下面的 filmed 过来），这里就不说「已完成」了
module.exports = function notifyHost({Notification, checking, silent = false, icon = null, exposeAttempts, userData, refresh, viewing, raise, navigate, film = null}) {
  // 自查模式下的替身：谁 new 了它、调了 show，都只记一笔，不碰系统。
  class Recorder { static isSupported() { return true; } constructor(o) { this.o = o; } on() { return this; } show() { exposeAttempts.push({window: 'notification', call: 'show', at: Date.now(), title: this.o && this.o.title}); } }
  const Toast = checking ? Recorder : Notification;
  if (process.platform === 'darwin') icon = null;   // 苹果的通知左边自己带软件图标，这张会多画在右边，.ico 也读不了
  const file = path.join(userData, 'notify.json'), wouldShow = [], alive = new Set();
  let mode = 'all', seen = {}, pending = [], timer = null, firstAt = 0, busy = false, problem = null, sentAt = 0, pretend;   // pretend：只在自查时用，假装窗口在前面、正看着哪个项目
  const safe = require('./safe-json.cjs');
  function readMode() {
    const r=safe.readJson(file,v=>v && N.MODES.includes(v.mode),{delays:[]});
    mode=r.state==='missing'?'all':r.state==='ok'?r.value.mode:'off';
    return mode;
  }
  readMode();
  function setMode(next) {
    if (!N.MODES.includes(next)) throw Error('没有这一档。');
    fs.mkdirSync(userData, {recursive: true}); safe.writeAtomic(file,JSON.stringify({mode:next})); mode=next;
    prune();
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
  function allowed(events) {
    return N.pick(events,{mode:readMode(),viewing:checking && pretend!==undefined ? pretend : viewing()});
  }
  // 还排着的只留眼下该弹的：通知关了、正看着那个项目、问题已经答过的都去掉
  function prune() {
    pending = allowed(pending).filter(e => e.kind !== 'ask' || seen[e.folder]?.asks.includes(e.question));
    if (!pending.length) { clearTimeout(timer); timer = null; }
  }
  function flush() { prune(); clearTimeout(timer); timer = null; const n = N.compose(pending); pending = []; if (n) deliver(n); }
  // 每次拿到最近几个项目的 state 都过一遍（首页刷新和定时重查都会进来）。
  function observe(rows) {
    if (film) for (const r of rows || []) if (r && r.folder && r.state && !seen[r.folder]) film.begin(r.folder, r.state);
    const got = N.look(seen, rows); seen = got.seen;
    prune();
    const made = film ? got.events.filter(e => e.kind === 'done') : [];
    hold(allowed(got.events.filter(e => !made.includes(e))));
    for (const e of made) film.ended(e, !seen[e.folder].busy).catch(() => false).then(took => { if (!took) hold(allowed([e])); });
  }
  // 成片做好了那一句：title、body 是审片那头写的，点了直接进那条片子。通知关着、只提醒要回复的、弹不了：回 false，它改在软件里说
  function filmed(e) { if (readMode() !== 'all' || !checking && !Toast.isSupported()) return false; hold([Object.assign({}, e, {kind: 'film'})]); return true; }
  function hold(take) {
    if (!take.length) return;
    if (!pending.length) firstAt = Date.now();
    pending.push(...take); clearTimeout(timer);
    timer = setTimeout(flush, Math.max(0, Math.min(MERGE_MS, firstAt + MERGE_MAX_MS - Date.now())));
  }
  async function tick() {
    if (busy || readMode() === 'off') return;
    busy = true; try { await refresh(); } catch {} finally { busy = false; }
  }
  function test() {
    deliver({title: '试发一条：小薇的通知', body: 'AI 等你回复、活做完或停下的时候，会像这样提醒你。点它会回到软件。', target: null});
    return status();
  }
  // 软件自己要说的一句（关窗口收进托盘时那句）：通知关了就不说
  function say(n) { if (readMode() !== 'off') deliver(n); }
  function status() { return {mode:readMode(), supported: checking ? true : Toast.isSupported(), problem, sentAt}; }
  return {observe, filmed, tick, setMode, test, say, status, wouldShow, flush, get pending() { return pending.length; }, get toastClass() { return Toast; }, pretend(folder) { if (checking) pretend = folder; }, get mode() { return mode; }};
};
