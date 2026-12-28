// 几个项目同时开着。
// 一个后台桥接（bridge.py）一次只管一个项目文件夹，有活在做时不能换（interface_bridge.py 的 select）。所以每个打开的项目各用一个桥接：
// 切到 B 时 A 的桥接留着，A 里的 AI 接着干（它的核心进程归 A 的桥接收尾），切回 A 时用的还是那一个。
// 另有一个不选项目的桥接（general），办和项目无关的事（读最近项目的状态、能用哪些模型、新项目默认一组……）。
// 不在眼前、手上也没活的项目，桥接过一会儿就关掉（reap），省内存、放开项目锁；再切回去时开一个新的，照样从核心读回原样。
// main.cjs 只拿到下面的 proxy，用法和原来一个 Transport 一样：proxy.call(方法, 字段)。
'use strict';
const path = require('node:path');
const fs = require('node:fs');

// 只和项目无关、哪个桥接办都一样的：交给 general，不经过当前项目（当前项目的桥接正忙着交话时，这些不用排在后面）
const GENERAL = new Set(['recentStates', 'planPeek', 'recentsSummary', 'bases', 'caps', 'defaults', 'defaultsSet', 'defaultsReset', 'presets', 'userProfile', 'goalCard', 'mode']);
const IDLE_CLOSE_MS = 20000;   // 不在眼前、手上没活这么久，就关掉它的桥接（原来 60 秒，改成 20 秒：每个项目的桥接连它的读状态进程约 35 MB，切回来再起一个要半秒上下）
const SPARE_CLOSE_MS = 5 * 60000;   // 先备好的那个后台这么久没用上就关掉
const GONE = '这个项目已经不在开着的项目里了，回到那个项目再试一次。';

const keyOf = folder => { const p = path.resolve(String(folder || '')); return process.platform === 'win32' ? p.toLowerCase() : process.platform === 'darwin' ? p.normalize('NFC') : p; };   // 苹果：老格式的盘把 é、が 拆开存，真实路径和页面给的写法不一样，不收成一种会当成两个项目，第二次就打不开
// 打开、选中时按真实路径找桥接：同一个项目经目录联接、别的写法再开一次，用的还是开着的那一个。原来按页面给的写法找，找不到就另起一个，
// 真桥接认真实路径、项目锁在头一个桥接手里，回「另一个窗口正在使用这个项目」。读不到真实路径（不在了）照原写法，桥接自己会说找不到
const realKey = folder => { try { return keyOf(fs.realpathSync.native(String(folder || ''))); } catch { return keyOf(folder); } };

class Bridges {
  // make()：起一个新桥接（Transport）。onMessage(transport, msg, folder)：桥接自己说的话（报错等），folder 是它管的项目（general 是 null）
  constructor({make, onMessage = () => {}, now = () => Date.now()}) {
    this.make = make; this.onMessage = onMessage; this.now = now;
    this.general = this.spawn(null);
    this.byKey = new Map();     // 项目 → {transport, folder, idleSince}
    this.activeKey = null;      // 眼前这个项目
    this.pinned = null;         // 页面最后说它画着的那个项目（show）：和 activeKey 一样不回收
    this.extra = [];            // 每个新桥接起来以后要先办的事（比如转写轨道），见 onNew
    this.ticket = 0;            // 第几次打开项目：连点几个项目时只有最后点的那个算眼前这个
    this.kept = new Map();      // 位置和项目身份 → 回收掉的桥接记着的回执（核心晚一点才回的那几句收没收），再打开时并进快照的 sends
    this.spare = null;          // 备着的那个桥接 {transport, env, at, ready}，见 prepare
    this.closing = new Map();   // 项目 → 正在关的旧桥接（回收时）：再打开这个项目先等它退出、放开项目锁
  }
  spawn(folder) {
    const t = this.make(), who = {folder};
    t.on('message', msg => this.onMessage(t, msg, who.folder));
    t.who = who;
    return t;
  }
  // 备着的一个：不带项目，桥接和它的读状态进程都先起好。第一次打开一个项目原来要当场起两个 Python，大半秒点了没反应；用备着的那个，马上能读。
  // 它占五十多兆内存，只在马上可能用到时备着：刚打开软件那一阵（room 给得高，内存宽裕才备），鼠标已经到了某个项目上，或者用户开始写新项目的第一句话（warm）。hold 毫秒没用上就放掉。
  // 备的时候和现在的环境不一样了（装了新工具、换了设置）也不用它
  // 用户在首页开始写字、放素材（warm）：多半要新建项目，这时一定备、不看内存，五分钟没用上才放掉。只有一个备着的，几处共用
  warm() { return this.prepare({hold: SPARE_CLOSE_MS, room: 0, firm: true}); }
  prepare({hold = 60000, room = 1.5, firm = false} = {}) {
    if (this.spare && !this.spare.transport.dead) { this.spare.until = Math.max(this.spare.until, this.now() + hold); this.spare.firm = this.spare.firm || firm; return this.spare.ready; }
    if (this.stopped || this.freemem() < room * 2 ** 30) return null;
    const t = this.spawn(null), spare = {transport: t, jobs: null, env: JSON.stringify(process.env), until: this.now() + hold, ready: null, firm};
    this.spare = spare;
    spare.jobs = (async () => { for (const job of this.extra) { try { await job(t); } catch (err) { /* 同 open */ } } })();
    spare.ready = spare.jobs.then(() => t.call('warm'));
    spare.ready.catch(() => { if (this.spare !== spare) return; this.spare = null; if (!t.dead) t.close().catch(() => {}); });   // 已经给项目用上的不收
    return spare.ready;
  }
  freemem() { return require('./free-mem.cjs').freeMem(); }
  // 拿一个桥接来管这个项目：有备着的用备着的，没有就当场起。备到一半的也用：它已经起了一阵，比再起一个快，也不用两个一起起、慢的电脑上互相拖
  take(folder) {
    const s = this.spare; this.spare = null;
    if (s && !s.transport.dead && s.env === JSON.stringify(process.env)) { s.transport.who.folder = folder; s.transport.prep = s.jobs; return s.transport; }
    if (s && !s.transport.dead) s.transport.close().catch(() => {});
    return this.spawn(folder);
  }
  // 新桥接先办的事（比如转写轨道）：备着的那个已经在办，等它办完就行。没交上也照样开项目，用的是默认
  async begin(t) {
    if (t.prep) { try { await t.prep; return; } catch (err) { /* 备的时候没办成：照新起的办 */ } }
    for (const job of this.extra) { try { await job(t); } catch (err) { /* 见上 */ } }
  }
  // 备着的到点没人用、或者内存紧了就放掉（reap 每 15 秒叫一次）
  async keepSpare() {
    const s = this.spare; if (!s) return;
    if (s.transport.dead) { this.spare = null; return; }
    if (this.now() >= s.until || !s.firm && this.freemem() < 1.5 * 2 ** 30) { this.spare = null; await s.transport.close().catch(() => {}); }
  }
  get active() { const e = this.activeKey && this.byKey.get(this.activeKey); return e ? e.transport : this.general; }
  entry(folder) { return this.byKey.get(keyOf(folder)) || null; }
  // 打开一个项目：有它的桥接就用，没有就起一个；打开成功才换成眼前这个，打开失败、而且桥接是这次新起的，关掉它
  async open(folder, fields) {
    const key = realKey(folder), ticket = ++this.ticket;
    await this.closing.get(key);
    let e = this.byKey.get(key), fresh = false;
    if (!e || e.transport.dead) {
      if (e) this.byKey.delete(key);
      e = {transport: this.take(folder), folder, idleSince: null}; fresh = true;
      this.byKey.set(key, e);
      await this.begin(e.transport);
    }
    try {
      const r = await e.transport.call('open', {...fields, folder});
      const real = r && r.folder ? keyOf(r.folder) : key;
      if (real !== key) { this.byKey.delete(key); e.folder = r.folder; this.byKey.set(real, e); }
      this.know(e);
      // 先点的晚回来：不把后点的那个换回去（这一个照常开着，闲久了照样回收）
      if (ticket === this.ticket) this.activate(real); else if (real !== this.activeKey) e.idleSince = this.now();
      return r;
    } catch (err) {
      if (fresh) { this.byKey.delete(key); e.transport.close().catch(() => {}); }
      throw err;
    }
  }
  // 在后台打开一个项目（parallel.cjs 交排着的话时）：和 open 一样起它的桥接、打开项目，但不换眼前这个项目、不打断用户正在点的那次打开；
  // 它闲着照样会被回收。已经开着就用开着的。回 entry（{transport, folder}）
  async wake(folder) {
    const key = realKey(folder);
    await this.closing.get(key);
    let e = this.byKey.get(key);
    if (e && !e.transport.dead) return e;
    if (e) this.byKey.delete(key);
    e = {transport: this.take(folder), folder, idleSince: this.now()};
    this.byKey.set(key, e);
    await this.begin(e.transport);
    try {
      const r = await e.transport.call('open', {folder, rawEvents: false, legacy: false});
      const real = r && r.folder ? keyOf(r.folder) : key;
      if (real !== key) { this.byKey.delete(key); e.folder = r.folder; if (this.byKey.has(real) && !this.byKey.get(real).transport.dead) { e.transport.close().catch(() => {}); return this.byKey.get(real); } this.byKey.set(real, e); }
      this.know(e);
      return e;
    } catch (err) {
      if (this.byKey.get(key) === e) this.byKey.delete(key);
      e.transport.close().catch(() => {});
      throw err;
    }
  }
  // 新建项目时先选中（不取快照）：同样每个项目各一个桥接
  async select(folder, fields) {
    const key = realKey(folder);
    await this.closing.get(key);
    let e = this.byKey.get(key);
    if (!e || e.transport.dead) { e = {transport: this.take(folder), folder, idleSince: this.now()}; this.byKey.set(key, e); await this.begin(e.transport); }
    return e.transport.call('select', {...fields, folder});
  }
  // 眼前这个项目（页面画出来的那个，main.cjs 收到页面说换了才调）：原来眼前那个开始算闲着
  show(folder) { const key = keyOf(folder); if (!this.byKey.has(key)) return false; this.activate(key); this.pinned = key; return true; }
  activate(key) {
    if (this.activeKey && this.activeKey !== key) { const old = this.byKey.get(this.activeKey); if (old) old.idleSince = this.now(); }
    this.activeKey = key; this.byKey.get(key).idleSince = null;
  }
  // 一个请求交给谁：和项目无关的给 general；带着 folder 的只给那个项目的桥接（页面按的时候显示的是哪个就是哪个），它不在开着的项目里就不做，不退给眼前这个
  route(method, fields) {
    if (GENERAL.has(method)) return this.general;
    if (fields && typeof fields.folder === 'string') { const e = this.entry(fields.folder); if (!e) throw new Error(GONE); return e.transport; }
    return this.active;
  }
  // main.cjs 的请求都从这里进（自查脚本换掉 proxy.call 就能量到、造错到每一种）：打开、选中项目走上面两个；命名只交给那个项目自己的桥接
  call(method, fields) {
    const folder = fields && fields.folder;
    if (method === 'open' || method === 'select') return this[method](folder, fields);
    if (method === 'setup' && !this.entry(folder)) return Promise.reject(new Error('要起名字的项目还没选中'));
    // 叫一个停着的项目开工：先过同时干活的上限（parallel.cjs，main.cjs 装上 gate；没装时照原来直接交）
    if (this.gate && this.gate.watches(method, fields)) return this.gate.call(method, fields);
    let t; try { t = this.route(method, fields); } catch (err) { return Promise.reject(err); }
    return method === 'snapshot' ? t.call(method, fields).then(v => this.receipts(v)) : t.call(method, fields);
  }
  // 这个桥接管的是哪个项目（parallel.cjs 的 projectId，认不出是 null）：桥接开着时项目换不了，认出来一次就记住，回收那一刻盘不在也不用再查。
  // 同一个位置先后放过几个项目，各记各的回执
  // 位置用真实路径：这次从目录联接开、下次从真实路径开，是同一个项目
  know(e) { if (e.slot == null) { const id = this.gate && this.gate.identify ? this.gate.identify(e.folder) : ''; if (id != null) e.slot = realKey(e.folder) + '|' + id; } return e.slot == null ? null : e.slot; }
  // 快照里的回执：回收掉的那个桥接记着的并进来；排队交出去的那几句也拿它对一遍（parallel.cjs 的 settle）
  receipts(v) {
    if (!v || typeof v.folder !== 'string') return v;
    const e = this.entry(v.folder), old = e && this.kept.get(this.know(e));
    if (e) {
      // 当前进程只保留最近一批记录。它不再报的，也不用继续记着已收编号。
      e.offered = new Set(Object.keys(v.sends || {}));
      if (e.received) for (const id of e.received) if (!e.offered.has(id)) e.received.delete(id);
    }
    if (old) v.sends = {...old, ...v.sends};
    if (this.gate && this.gate.settle) this.gate.settle(v.folder, v.sends);
    if (e && e.received?.size && v.sends) v.sends = Object.fromEntries(Object.entries(v.sends).filter(([id]) => !e.received.has(id)));
    return v;
  }
  // 交给页面不等于页面处理过。只收回它明确确认、且属于这个项目身份的那几项。
  acknowledge(folder, ids) {
    if (!Array.isArray(ids) || !ids.length) return;
    const e = this.entry(folder);
    if (!e) return;
    const slot = this.know(e), old = slot && this.kept.get(slot);
    for (const id of ids) {
      if (typeof id !== 'string') continue;
      if (e.offered?.has(id)) (e.received ??= new Set()).add(id);
      if (old && Object.hasOwn(old, id)) delete old[id];
    }
    if (old && !Object.keys(old).length) this.kept.delete(slot);
  }
  // 不经过上限直接交给那个项目的桥接（parallel.cjs 的 Gate 放行时用）
  direct(method, fields) { let t; try { t = this.route(method, fields); } catch (err) { return Promise.reject(err); } return t.call(method, fields); }
  // 每个桥接都要办的（转写轨道放进每个桥接自己的环境）：现在开着的都办一遍，以后起的新桥接也先办
  async everyone(job) {
    this.extra = this.extra.filter(j => j.kind !== job.kind).concat(job);
    const all = [this.general, ...[...this.byKey.values()].map(e => e.transport), ...(this.spare ? [this.spare.transport] : [])].filter(t => !t.dead);
    return Promise.all(all.map(t => job(t).catch(() => null)));
  }
  list() { return [...this.byKey.values()].map(e => ({folder: e.folder, active: keyOf(e.folder) === this.activeKey, dead: !!e.transport.dead})); }
  transports() { return [this.general, ...[...this.byKey.values()].map(e => e.transport)]; }
  // 有没有哪个项目里还有活在跑（关窗口时问）：每个项目桥接都问；页面刚交出去还没回话的也算
  async busy(sends) {
    const list = [...this.byKey.values()].map(e => e.transport).filter(t => !t.dead);
    if (list.some(t => [...t.pending.values()].some(p => sends.has(p.method)))) return true;
    const answers = await Promise.all(list.map(t => t.call('busy').then(r => !!(r && r.busy), () => !t.dead)));
    return answers.some(Boolean);
  }
  // 还有活的是哪几个项目：算法和 busy 一样，交出去还没回话的、桥接说在忙的、问不到的都算
  async busyFolders(sends) {
    const list = [...this.byKey.values()].filter(e => !e.transport.dead);
    const answers = await Promise.all(list.map(e => [...e.transport.pending.values()].some(p => sends.has(p.method)) ? true
      : e.transport.call('busy').then(r => !!(r && r.busy), () => !e.transport.dead)));
    return list.filter((e, i) => answers[i]).map(e => e.folder);
  }
  // 后台项目里有活在跑的有哪几个（左栏、托盘用）
  async working() {
    const out = [];
    for (const e of this.byKey.values()) {
      if (e.transport.dead || keyOf(e.folder) === this.activeKey) continue;
      try { if ((await e.transport.call('busy')).busy) out.push(e.folder); } catch (err) { /* 问不到不算 */ }
    }
    return out;
  }
  // 关掉不在眼前、手上没活、闲了 IDLE_CLOSE_MS 的项目桥接；还有活的接着留着
  async reap() {
    const closed = []; this.keepSpare().catch(() => {});
    for (const [key, e] of [...this.byKey.entries()]) {
      if (key === this.activeKey || key === this.pinned) continue;
      if (e.transport.dead) { this.byKey.delete(key); continue; }
      let keep = false;   // studio 在排队或盯目录的项目：切到后台也留着它的桥接（宿主那边赋 pool.keepOpen）
      try { keep = typeof this.keepOpen === 'function' && !!this.keepOpen(e.folder); } catch (err) { keep = false; }
      if (!keep && this.gate) keep = this.gate.holds(key);   // 有话在排队等开工的项目（parallel.cjs）：留着，轮到它时交给它
      if (keep) { e.idleSince = null; continue; }
      let busy = true, sends = null;
      try { const r = await e.transport.call('busy'); sends = r.sends; busy = r.busy || [...e.transport.pending.values()].length > 0; } catch (err) { busy = true; }
      if (busy) { e.idleSince = null; continue; }
      if (e.idleSince == null) { e.idleSince = this.now(); continue; }
      if (this.now() - e.idleSince < IDLE_CLOSE_MS) continue;
      if (sends && e.received?.size) sends = Object.fromEntries(Object.entries(sends).filter(([id]) => !e.received.has(id)));
      const slot = sends && Object.keys(sends).length ? this.know(e) : null; if (slot) this.kept.set(slot, {...this.kept.get(slot), ...sends});
      this.byKey.delete(key); closed.push(e.folder);
      const done = e.transport.close().catch(() => {}).finally(() => { if (this.closing.get(key) === done) this.closing.delete(key); });
      this.closing.set(key, done);
      await done;
    }
    return closed;
  }
  // 关掉一个项目的桥接（项目收进归档、要删的时候）：放开项目锁和它开着的文件。不问忙不忙，调的人先问过；眼前这个、页面画着的那个也照关
  async drop(folder) {
    if (this.gate) await this.gate.shelve(folder);   // 排着的话不再交给它（parallel.cjs）：收进归档的项目不会被排队叫醒
    const e = this.entry(folder) || this.byKey.get(realKey(folder));
    if (!e) return false;
    const key = [...this.byKey.entries()].find(([, v]) => v === e)[0];
    this.byKey.delete(key);
    if (this.activeKey === key) this.activeKey = null;
    if (this.pinned === key) this.pinned = null;
    const done = e.transport.close().catch(() => {}).finally(() => { if (this.closing.get(key) === done) this.closing.delete(key); });
    this.closing.set(key, done);
    await done;
    return true;
  }
  async close() {
    this.stopped = true;
    const all = this.transports(); if (this.spare) { all.push(this.spare.transport); this.spare = null; }
    const results = await Promise.allSettled(all.map(t => t.close()));
    const bad = results.find(r => r.status === 'rejected');
    if (bad) throw bad.reason;
  }
}

// 给 main.cjs 的那一个对象：和原来的 Transport 一样用（call、close、pending、dead、child），自查脚本（window-check.cjs）照样能换掉 call 来量和造错
function proxy(pool) {
  const p = {
    pool,
    call: (method, fields) => pool.call(method, fields),
    close: () => pool.close(),
    get pending() { const m = new Map(); let i = 0; for (const t of pool.transports()) for (const v of t.pending.values()) m.set(i++, v); return m; },
    get dead() { return pool.general.dead && [...pool.byKey.values()].every(e => e.transport.dead); },
    get child() { return pool.active.child; },
    pids: () => pool.transports().concat(pool.spare ? [pool.spare.transport] : []).map(t => t.child && t.child.pid).filter(Boolean),
    on: (kind, fn) => pool.general.on(kind, fn)
  };
  return p;
}

module.exports = {Bridges, proxy, GENERAL, IDLE_CLOSE_MS, GONE, keyOf};
