'use strict';
// 审片接进软件的主进程这一头：把 host.cjs 要的那几样（怎么说话、怎么起 ffmpeg、窗口在不在前面、怎么弹通知）接到真东西上，再开一条 creator:film 给页面。
// 规矩和算法都在 host.cjs 和它下面几个文件里，这里只接线。main.cjs 那边三处：装上（install）、通知那头问一声（notify-host.cjs 的 film）、点了通知带过去（go）。
// 用旧界面的人没有审片页：照样记账（换到新界面接得上），不另外叫，通知还是原来那句。
const films = require('./films.cjs'), hostOf = require('./host.cjs'), W = require('./words.js'), C = require('./cards.js'), {UNCERTAIN} = require('../parallel.cjs');

const PROJECT = new Set(['open', 'save', 'edit', 'picture', 'remove', 'send', 'settle', 'cards', 'list', 'rounds', 'out']);   // 跟项目有关的：页面写明是哪个项目，只认开着的
const LOOK_MS = 700, POKE_MS = 1500;

// deps：ipcMain、isTrusted、project(文件夹) 认开着的项目（不开着就抛错）、bridge、win()、front() 眼前那一页、lite() 新界面主进程那一半、
// notice(一件) 弹系统通知（关着、弹不了回 false）、poke(文件夹) 马上再看一眼这个项目、thumb(文件夹, 片子) 小图地址、run 起 ffmpeg
module.exports.install = function (deps) {
  const {ipcMain, isTrusted, project, bridge, win, front, lite, notice, poke, thumb, run} = deps;
  const covers = new Map(), poked = new Map();
  let aim = null;

  const alive = () => { const w = win(); return w && !w.isDestroyed() ? w : null; };
  const ahead = () => { const w = alive(); return !!w && w.isVisible() && !w.isMinimized() && w.isFocused(); };
  const inLite = () => { const l = lite(); return !!l && l.inLite; };   // 新界面，或者从它那里进的剪辑页、白模页
  const send = m => { const w = alive(); if (!w) return; for (const p of new Set([w.webContents, front()])) if (p && !p.isDestroyed()) p.send('creator:film-event', m); };

  // 人这会儿在哪：问眼前那一页（film-review/chat.js 的 seeing）。剪辑页没有这一问，算在别处；页面忙、没答上来也算在别处，宁可多叫一声
  async function where(item) {
    if (!ahead()) return {front: false};
    const none = {front: true, folder: null, card: false, reviewing: null}, p = front(); let timer = 0;
    const got = await Promise.race([p.executeJavaScript('window.FilmChat&&FilmChat.seeing?FilmChat.seeing():null').catch(() => null), new Promise(ok => { timer = setTimeout(ok, LOOK_MS, null); })]).finally(() => clearTimeout(timer));
    if (!got || typeof got !== 'object') return none;
    return {front: true, folder: got.folder || null, reviewing: got.reviewing || null, card: got.end === true || Array.isArray(got.cards) && item.films.some(f => got.cards.includes(f.rel))};
  }
  // 话没交出去（项目停着、人数到上限、核心没收、核心出错、说不清送到没有）都当没说成，意见留在单子上。哪几种算没送到，和说话框一样（lite/lite-host.cjs 的 doSay）。
  // 明说没收的带上 refused；说不准的 host.cjs 再去核心的记录里认一次
  function landed(r) {
    if (r && ['crashed', 'unconfirmed'].includes(r.status)) throw Error(W.e25);
    if (r && (r.submitted === false || ['blocked', 'cancelled'].includes(r.status))) throw Object.assign(Error(r.why || ''), {refused: true}); return r;
  }
  const say = async (method, fields) => { const r = landed(await bridge.call(method, fields)); require('../tally.cjs').say(r); return r; };   // 审片单交出去的意见也是跟小薇说话
  const gone = folder => { const e = bridge.pool.entry(folder); return !e || e.transport.dead; };   // 这个项目的后台死了，或者已经收走了
  // 先说「还没确认」、或者后台刚起来就回了话的那一句，后来收没收（interface_bridge.py 的 sends，按 run 认）：还没有准信回 null。手上没活、又没有这一句的，是后台换过一个，等不到了；后台没了（gone）也一样。一时没答上来的接着等
  async function later(folder, run) {
    const b = await bridge.call('busy', {folder, runs: [run]}).catch(() => null), r = b && b.sends && b.sends[run]; if (r && r.status === 'pending') return null;
    return r ? landed(r) : (b ? b.busy === false : gone(folder)) ? landed({status: 'unconfirmed'}) : null;
  }
  // 排着队的到点没交成（parallel.cjs 的 failed）：页面来问以前，先把审片的那几条放回单子上
  async function fallen(folder) { const q = bridge.pool.gate && bridge.pool.gate.of(folder), f = q && q.failed; if (f && f.texts && f.texts.length) await h.fell(folder, f.texts, f.why === UNCERTAIN ? W.e25 : f.why); }
  const said = item => { const n = item.round; return {title: C.title(item, W), body: n && C.tally(n, W) || W.a2}; };
  const h = hostOf({run, where, later,
    ask: (folder, text, n) => say('ask', {text, to: 'viola', folder, queue: true, shown: C.fill(W.a12, n)}),
    tell: (folder, text) => say('tell', {text, to: 'viola', folder}),
    notify: item => notice({...said(item), folder: item.folder, project: item.project, job: item.job, film: item.films[0].rel}),
    changed: folder => { if (folder) covers.clear(); send(folder ? {folder} : {pops: true}); }});

  // 通知那头每看到带队做完一件就问一声：出了成片回 true（已经用自己的那句叫过了，或者人就在看着那张卡），别的回 false，照原来那句说
  async function ended(e, idle) {
    const shown = inLite(), got = await h.ended({folder: e.folder, project: e.project, job: e.job, idle, quiet: !shown});
    return shown && !!got && got.films.length > 0;
  }
  // 带到那条片子去：从剪辑页点的先收起剪辑页。页面准备好了自己来取（aim），刚重新加载的那一页也取得到
  function go(to) {
    const l = lite(), mine = aim = {folder: to.folder, rel: to.film}, stay = () => { if (aim === mine) aim = null; };
    if (l && l.current !== 'lite') Promise.resolve(l.switchTo('lite')).then(r => { if (r && r.ok === false) stay(); }, stay);   // 那一页有没存好的东西、不让走：不去了，也不留到下次
    const w = alive(); if (w && l && l.current === 'lite') w.webContents.send('creator:goto', {folder: to.folder, film: to.film});
  }
  // 该摆的小弹窗：只给眼前那一页，窗口不在前面时先不摆（不然没看见就过了时候）
  async function pops(sender, o) {
    if (sender !== front() || !ahead() || !inLite()) return [];
    const list = h.showing({busy: o.busy === true});
    for (const x of list) {
      const f = x.films[0], k = x.folder + '|' + films.keyOf(f);
      if (!covers.has(k)) covers.set(k, Promise.resolve(thumb(x.folder, f.rel)).catch(() => null));
      x.cover = await Promise.race([covers.get(k), new Promise(ok => setTimeout(ok, 500, null))]);
    }
    return list;
  }
  // 卡上有还没记过账的片子：多半是刚做完，马上看一眼，不等那几秒一轮的
  function hurry(folder, cards) {
    if (cards.every(c => c.known || !c.film) || Date.now() - (poked.get(folder) || 0) < POKE_MS) return;
    poked.set(folder, Date.now()); Promise.resolve(poke(folder)).catch(() => {});
  }
  // 交出去还没回话的那一轮，写「还在改」以前看一眼真有没有人在干、在不在排队：停掉了、没做成的不这么写
  async function open(folder, rel, more) {
    const page = await h.open(folder, rel, more);
    if (page.waiting) { const s = await bridge.call('state', {folder}).catch(() => null), st = s && (s.project || s.state && s.state.project); if (st && st.code !== 'working' && !(bridge.pool.gate && bridge.pool.gate.of(folder) && bridge.pool.gate.of(folder).position)) page.waiting = null; }
    return page;
  }

  ipcMain.handle('creator:film', async (e, op, o) => {
    if (!isTrusted(e)) throw Error('不认识的来路。');
    o = o && typeof o === 'object' ? o : {};
    if (PROJECT.has(op)) {
      const f = project(o.folder), rel = typeof o.rel === 'string' ? o.rel : '';
      if (['open', 'cards', 'list', 'rounds', 'send'].includes(op)) await fallen(f);
      const ver = x => x && typeof x === 'object' && Number.isFinite(x.size) && Number.isFinite(x.mtime) ? {size: x.size, mtime: x.mtime} : null;
      if (op === 'open') return open(f, rel, {was: ver(o.was), left: (Array.isArray(o.left) ? o.left : []).slice(0, 100).filter(x => ver(x) && typeof x.rel === 'string').map(x => ({rel: x.rel, ...ver(x), ...Object.fromEntries(['t', 'end_t', 'box_t'].filter(k => Number.isFinite(x[k]) && x[k] >= 0).map(k => [k, x[k]]))}))});
      const bytes = x => x instanceof Uint8Array ? x : x instanceof ArrayBuffer ? new Uint8Array(x) : null;
      if (op === 'save') { const n = o.note && typeof o.note === 'object' ? o.note : {}, r = n.re && typeof n.re === 'object' ? n.re : null;
        return h.save(f, rel, {t: n.t, end_t: n.end_t, text: n.text, jpeg: bytes(n.jpeg), bare: n.bare === true, seen: n.seen, from: typeof n.from === 'string' ? n.from : null,
          box: n.box, size: n.size, box_t: n.box_t, re: r && typeof r.round === 'string' && Number.isInteger(r.n) ? {round: r.round, n: r.n} : null, carry: typeof n.carry === 'string' && /^[0-9a-f]{8}$/.test(n.carry) ? n.carry : null}); }
      if (op === 'edit') return h.edit(f, rel, String(o.id || ''), o.text);
      if (op === 'picture') return h.picture(f, rel, String(o.id || ''), bytes(o.jpeg));
      if (op === 'remove') return h.remove(f, rel, o.ids);
      const was = o.was && typeof o.was === 'object' ? {size: o.was.size, mtime: o.was.mtime} : null;   // 页面打开时看的是哪一份
      if (op === 'send') return h.send(f, rel, Array.isArray(o.ids) ? o.ids : [], Number(o.fps) > 0 ? Number(o.fps) : null, was, o.seen !== false);
      if (op === 'settle') return h.settle(f, rel, o.on !== false, was);
      if (op === 'rounds') return h.rounds(f);
      if (op === 'list') return h.list(f);
      if (op === 'out') return h.out(f);
      const list = await h.cards(f, (Array.isArray(o.rels) ? o.rels : []).filter(x => typeof x === 'string'));
      hurry(f, list); return list;
    }
    if (op === 'pops') return pops(e.sender, o);
    if (op === 'hold') return h.hold(o.id, o.on === true);
    if (op === 'done') return h.done(o.id);
    if (op === 'go') { if (typeof o.folder === 'string' && typeof o.rel === 'string') go({folder: o.folder, film: o.rel}); return; }
    if (op === 'aim') { const a = aim; aim = null; return a; }
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
  return {begin: (folder, state) => { const v = (state.seats || []).find(s => s.viola); return h.begin(folder, v && v.last && v.last.code === 'done' ? v.last.job : null); }, ended, go, gone: h.gone, back: h.back};
};
