// 同时干活的项目有个上限：用户常常同时剪好几条片子。每个在干活的项目都有自己的桥接、核心、每位成员一个命令行（真模型时一位几百 MB），
// 再加导出、转写，一多就把电脑拖死。所以叫一个停着的项目开工（ask、tell、resume）之前先看现在有几个项目在干活：
//   - 没到上限、电脑可用内存也够：照常交。
//   - 到了：新界面交的话（带 queue:true）排进队，前面有项目做完就按先来后到自动交出去；页面从快照的 queued 读到排在第几个、能「不等了」。
//     别的入口（旧界面、工作台的任务队列）不排队，照旧页面接得住的样子回 status:'blocked' 和原因：话还在框里，任务队列过一会儿自己再试。
//   - 已经在干活的项目里补一句、答它自己问的话（answer）、让它停下（cancel）都不拦：拦了用户到上限以后什么都解不开。
// 上限按这台电脑的内存和 CPU 定（limitFor），最多 MAX 个；CREATOR_MAX_PARALLEL 能直接指定（自查、想多开的人用）。
// 在干活的算法：项目的桥接说手上有活（busy），或者交话的请求还没回话。计数和放行在同一个排队里做，两句同时发不会都挤过上限。
// 桥接自己到点交的话（interface_bridge.py 的 timer_tick）不经过这里，不受上限管。
'use strict';
// 排着的话给页面看、「不等了」放回说话框的那一句：有 shown（按钮替用户发的长话，比如点预设）就用用户看到的那句，不把给 AI 的那段露出来；
// 点预设时用户写的话太长、没给 shown 的，去掉末尾给 Viola 的那句（lite/lite-host.cjs 加的「照预设开工」）
// 用户看到的那句里没写全的素材（长清单只给看短的那句）接在后面：拿回来再发，素材不会少
const said = q => {
  const f = q.fields || {};
  // 现在的预设把做法单独存在 workflow。正文就是原话和完整素材路径，shown 只适合单行显示。
  if (f.workflow && typeof f.text === 'string') return f.text;
  const s = (f.shown || f.text || '').replace(/\n（照预设开工：先运行 preset start [^\n]*）$/, '');
  const more = f.shown ? (String(f.text || '').match(/@「[^」]+」/g) || []).filter(r => !s.includes(r)) : [];
  return more.length ? s + '\n' + more.join(' ') : s;
};
const os = require('node:os'), fs = require('node:fs'), path = require('node:path');
const {keyOf} = require('./bridges.cjs');

const UNSAVED = '排队记录未能保存，请检查磁盘空间和写入权限。';
const UNCERTAIN = '还不能确认上一句话是否送到。请先查看项目对话，再决定是否重发。';
const problem = r => r && (r.status === 'blocked' || r.status === 'cancelled') ? r.why || '没交出去。'
  : !r || r.submitted === false || !['started', 'handed', 'done'].includes(r.status) ? UNCERTAIN : '';
const START = new Set(['ask', 'tell', 'resume']);
const SENDS = new Set(['ask', 'tell', 'answer', 'resume']);
const GB = 1024 ** 3;
const RESERVE_GB = 4;          // 系统、软件窗口和别的程序留的
const PER_PROJECT_GB = 4;      // 一个项目在干活时最多要用到的（几位成员的命令行、导出和转写）
const CORES_PER_PROJECT = 4;   // 导出、转写吃 CPU
const MAX = 4;
const LOW_FREE_MB = 1500;      // 已经有项目在干活、电脑可用内存又低于这么多：再来的先排着
const BUSY_WAIT_MS = 3000;     // 问一个桥接有没有活，这么久没回话算它有活（宁可多排一会儿，不把电脑拖死）
const DRAIN_MS = 2000;
const UNSURE_MS = 60000;       // 交出去这么久还没有准信：当说不准，交回给用户
const SLOW_START_MS = 240000;  // 交的时候项目停着，后台自己从头起：机器忙时慢，多等这么久

function limitFor({totalMem = os.totalmem(), cores = os.cpus().length, env = process.env} = {}) {
  const raw = String(env.CREATOR_MAX_PARALLEL || '').trim();
  if (/^\d{1,2}$/.test(raw) && Number(raw) >= 1) return {limit: Number(raw), by: 'set'};
  const byMem = Math.floor((totalMem / GB - RESERVE_GB) / PER_PROJECT_GB), byCpu = Math.floor(cores / CORES_PER_PROJECT);
  const limit = Math.max(1, Math.min(MAX, byMem, byCpu));
  return {limit, by: limit === MAX && byMem >= MAX && byCpu >= MAX ? 'max' : byMem <= byCpu ? 'memory' : 'cpu', byMem, byCpu};
}

// 给旧界面、任务队列的那句话（status:'blocked' 的 why）
function busyWords(info) {
  return info.lowMem ? '电脑内存快不够了，已经有 ' + info.running + ' 条片子在剪。等一条剪完再发，或者先停掉一条。'
    : '已经有 ' + info.running + ' 条片子在同时剪了，这台电脑最多同时剪 ' + info.limit + ' 条。等一条剪完再发，或者先停掉一条。';
}

// 排着的话存在窗口用户目录的一个小文件里：先写旁边的临时文件、落盘再换名，写到一半断电或软件崩了，读到的也是完整的旧文件或新文件。
// 队空了就删掉文件。读不通的文件改名留着（不删用户的话），当作没有排着的
const QUEUE_FILE = '排着的话.json';
function fileStore(file) {
  return {
    load() {
      let text; try { text = fs.readFileSync(file, 'utf8'); } catch (e) { if (e.code !== 'ENOENT') throw e; return null; }
      try { return JSON.parse(text.replace(/^\uFEFF/, '')); } catch (e) { try { fs.renameSync(file, file + '.读不通'); } catch (err) { throw err; } return null; }
    },
    save(state) {
      if (!state.queue.length && !state.failed.length) { fs.rmSync(file, {force: true}); return; }
      fs.mkdirSync(path.dirname(file), {recursive: true});
      const tmp = file + '.' + process.pid + '.tmp', fd = fs.openSync(tmp, 'w');
      try { fs.writeFileSync(fd, JSON.stringify(state)); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
      fs.renameSync(tmp, file);
    }
  };
}

// 这个文件夹现在是哪个项目：路径一样不等于是同一个项目。排着的话存下来、软件关了以后，用户可能把项目挪走、在原处放了另一个项目或空文件夹。
// 认法：文件夹和它的 .creator 的文件编号，加 .creator 建出来的时间。挪走再放回、复制一份回来都算不是同一个（宁可让用户再发一遍，不交错项目）。
// 没有 .creator（空文件夹、不是项目）、读不到：null，和谁都对不上。苹果的盘号每次开机都可能换，不算进去
function projectId(folder) {
  try {
    const a = fs.statSync(folder, {bigint: true}), c = fs.statSync(path.join(folder, '.creator'), {bigint: true});
    return a.isDirectory() && c.isDirectory() ? [process.platform === 'darwin' ? 0 : a.dev, a.ino, c.ino, c.birthtimeNs].join(':') : null;
  } catch (e) { return null; }
}
const NOT_SAME = '这个文件夹里已经不是排队时的那个项目了（挪走或换过），排着的话没有交出去。';

class Gate {
  // pool：bridges.cjs 的 Bridges（entry、byKey）；send(method, fields)：不经过上限直接交给那个项目的桥接
  // store：排着的话存在哪（fileStore），退出、意外退出再打开还在，照样排着、轮到了照样交。held：先别交（main.cjs 等页面画好再 start）
  // identify：文件夹 → 项目身份（projectId；测试换成假的）
  constructor({pool, send, limit = () => limitFor().limit, freeMem = require('./free-mem.cjs').freeMem, now = () => Date.now(), every = DRAIN_MS, store = null, held = false, identify = projectId}) {
    this.pool = pool; this.send = send; this.limit = limit; this.freeMem = freeMem; this.now = now; this.every = every; this.store = store; this.held = held; this.identify = identify;
    this.queue = [];             // [{key, folder, id, method, fields, at}]（id：排队时的项目身份，交之前核对）
    this.sending = [];           // 从队里拿出来、正在交的那几句：交完（桥接回了话）才从存的文件里去掉，交到一半软件没了，下次还在
    this.inflight = new Map();   // 项目 → 这里放行了、还没回话的交话请求有几件
    this.failed = new Map();     // 项目 → 排着的话到点交出去却没交成 {folder, why, texts, at}（页面说一次，用户再发或不等了就清掉）
    this.unsure = [];            // 到点交出去了、核心还没回话的，或者后台刚起来、话还没进项目记录的那几句 {key, run, q}：结果晚一点在快照的 sends 里（settle）
    this.lock = Promise.resolve();
    this.timer = null; this.draining = false;
    this.restore();
  }
  // 上次存下的读回来：文件坏了、不是这个样子的条目都不认（不报错，软件照常起来）
  restore() {
    let saved = null; try { saved = this.store && this.store.load(); } catch (e) { this.unread = true; return; }
    if (!saved || typeof saved !== 'object') return;
    const ok = q => q && typeof q.folder === 'string' && q.folder && START.has(q.method) && q.fields && typeof q.fields === 'object' && q.fields.folder === q.folder;
    this.queue = (Array.isArray(saved.queue) ? saved.queue : []).filter(ok).map(q => ({key: keyOf(q.folder), folder: q.folder, id: typeof q.id === 'string' ? q.id : null, method: q.method, sending: q.sending === true, fields: q.fields, at: Number(q.at) || this.now()}));
    for (const f of Array.isArray(saved.failed) ? saved.failed : []) if (f && typeof f.folder === 'string' && Array.isArray(f.texts)) this.failed.set(keyOf(f.folder), {folder: f.folder, why: String(f.why || ''), texts: f.texts.map(String), at: Number(f.at) || this.now()});
    for (const q of this.queue.filter(x => x.sending)) this.refused(q, UNCERTAIN, []);
    this.wake();
  }
  // 正在交和等回执的都写上标记。重开时旧进程的回执无法核对，整组留给用户。
  save() {
    if (this.unread) return false;
    if (!this.store) return true;
    const item = q => ({folder: q.folder, id: q.id, method: q.method, fields: q.fields, at: q.at});
    // 旧版会重发 queue 中的每一句。未确认和依赖它的整组只写入旧版也认识的 failed。
    const held = [...this.unsure.map(u => u.q), ...this.sending], keys = new Set(held.map(q => q.key));
    const queue = this.queue.filter(q => !keys.has(q.key)).map(item), failed = new Map(this.failed);
    for (const q of held.concat(this.queue.filter(x => keys.has(x.key)))) {
      const old = failed.get(q.key);
      failed.set(q.key, {folder:q.folder, why:UNCERTAIN, texts:[...(old ? old.texts : []), said(q)], at:q.at});
    }
    try { this.store.save({queue, failed: [...failed.values()]}); return true; } catch (e) { return false; }
  }
  start() { this.held = false; this.wake(); }
  // 项目的桥接开着就按它算；没开着（刚重开软件，读回来的话还没交）按文件夹算，只认队里、没交成的里有的
  keyOf(folder) { const e = this.pool.entry(folder); if (e) return keyOf(e.folder); const k = keyOf(folder); return this.queue.some(q => q.key === k) || this.failed.has(k) ? k : null; }
  watches(method, fields) { return START.has(method) && !!fields && typeof fields.folder === 'string'; }
  // 一件一件来：算在干活的、放行、排队都在这里面，免得两句同时发都看到「还差一个」
  serial(fn) { const p = this.lock.then(fn, fn); this.lock = p.catch(() => {}); return p; }
  sendingNow(entry) {
    if (!entry || entry.transport.dead) return false;
    for (const pending of entry.transport.pending.values()) if (SENDS.has(pending.method)) return true;
    return false;
  }
  // 在干活的项目（key 的集合）：桥接说有活、交话的请求还没回话、这里刚放行的
  async running(unknown = new Set()) {
    const out = new Set(this.inflight.keys());
    const list = [...this.pool.byKey.entries()].filter(([, e]) => !e.transport.dead);
    await Promise.all(list.map(async ([key, e]) => {
      if (out.has(key)) return;
      if (this.sendingNow(e)) { out.add(key); return; }
      let timer; const runs = this.unsure.filter(u => u.key === key).map(u => u.run);
      const busy = await Promise.race([e.transport.call('busy', runs.length ? {runs} : undefined).then(r => { if (r && r.sends) this.settle(e.folder, r.sends); return typeof r?.busy === 'boolean' ? r.busy : null; }, () => e.transport.dead ? false : null), new Promise(ok => { timer = setTimeout(() => ok(null), BUSY_WAIT_MS); })]).finally(() => clearTimeout(timer));
      if (busy !== false) out.add(keyOf(e.folder));
      if (busy === null) unknown.add(keyOf(e.folder));   // 占名额，不能凭它认定是在补话
    }));
    return out;
  }
  full(running) {
    const limit = this.limit(), n = running.size;
    let free = Infinity; try { free = this.freeMem() / 1048576; } catch (e) { free = Infinity; }
    return (this.lastFull = {full: n >= limit || n >= 1 && free < LOW_FREE_MB, lowMem: n < limit && n >= 1 && free < LOW_FREE_MB, running: n, limit});
  }
  forward(key, method, fields) {
    this.inflight.set(key, (this.inflight.get(key) || 0) + 1);
    let p; try { p = Promise.resolve(this.send(method, fields)); } catch (e) { p = Promise.reject(e); }
    return p.finally(() => { const n = (this.inflight.get(key) || 1) - 1; if (n > 0) this.inflight.set(key, n); else this.inflight.delete(key); });
  }
  // Bridges.call 遇到 watches() 的请求交到这里
  call(method, fields) {
    const queueIt = fields.queue === true, clean = {...fields}; delete clean.queue;
    const key = this.keyOf(fields.folder);
    if (!key) return this.send(method, clean);   // 不在开着的项目里：照原来的路走（桥接池会说项目不在了）
    return this.serial(async () => {
      // 没交成的那几句留着等用户拿回去，不因为他又说了别的就清掉；又发的就是那一句，那句才清
      const old = this.failed.get(key), again = said({fields: clean});
      if (old && old.texts.includes(again)) { old.texts = old.texts.filter(x => x !== again); if (!old.texts.length) this.failed.delete(key); this.save(); }
      const queued = this.queue.some(q => q.key === key) || this.sending.some(q => q.key === key) || this.unsure.some(q => q.key === key);
      if (!queued) {
        // 同项目之前的话还在交，已经占了名额。前面有排队的仍先排队，新开工仍要查全。
        if (this.inflight.has(key) || this.sendingNow(this.pool.byKey.get(key))) return {go: true};
        const unknown = new Set(), run = await this.running(unknown);
        if (run.has(key) && !unknown.has(key)) return {go: true};   // 已经在干活的项目里补一句：照常交
        const f = this.full(run);
        if (!f.full) { this.inflight.set(key, (this.inflight.get(key) || 0) + 1); return {go: true, reserved: true}; }   // 先占上位置，出了这一段再交
        if (!queueIt) return {result: {submitted: false, status: 'blocked', why: busyWords(f)}};
      }
      // 排进队（这个项目前面已经有排着的，也跟在后面，按说的先后交）
      if (!queueIt) return {result: {submitted: false, status: 'blocked', why: '这个项目前面还有话在排队，等它交出去再发。'}};
      this.queue.push({key, folder: fields.folder, id: this.identify(fields.folder), method, fields: clean, at: this.now()});
      if (!this.save()) {
        this.queue.pop();
        return {result: {submitted: false, status: 'blocked', why: UNSAVED + '这句话没有排队。'}};
      }
      this.wake();
      const info = this.of(fields.folder);
      return {result: {submitted: true, status: 'queued', queued: info, why: '排上了，前面有项目做完就交出去。'}};
    }).then(d => {
      if (d.result) return d.result;
      if (!d.reserved) return this.forward(key, method, clean);
      // 占位的那一件：交出去以后把占位换成真的「交话没回话」计数
      const p = this.forward(key, method, clean);
      const n = (this.inflight.get(key) || 1) - 1; if (n > 0) this.inflight.set(key, n); else this.inflight.delete(key);
      return p;
    });
  }
  wake() {
    if (this.timer || !(this.queue.length || this.unsure.length)) return;
    this.timer = setInterval(() => { this.drain().catch(() => {}); }, this.every);
    if (this.timer.unref) this.timer.unref();
  }
  // 有位置就把排在最前面的那个项目的话（一句或几句）按先后交出去；第一句让它开工，后面的交给已经在干活的它
  async drain() {
    if (this.draining) return; this.draining = true;
    try {
      for (;;) {
        const pick = await this.serial(async () => {
          if (this.held || !(this.queue.length || this.unsure.length)) return null;
          const unknown = new Set(), running = await this.running(unknown);
          for (const u of this.unsure) if (this.now() - u.since >= UNSURE_MS) this.settle(u.q.folder, {[u.run]: {status: 'unconfirmed'}});
          const first = this.queue.find(q => !this.unsure.some(u => u.key === q.key));
          if (!first || (!running.has(first.key) || unknown.has(first.key)) && this.full(running).full) return null;
          // 打开和交话以前都核一遍还是不是排队时的那个项目：对不上就不打开、不交，话留给用户
          if (this.identify(first.folder) !== first.id || first.id === null) {
            const gone = this.queue.filter(q => q.key === first.key); this.queue = this.queue.filter(q => q.key !== first.key);
            this.fail(first.key, first.folder, NOT_SAME, gone.map(q => said(q)));
            this.save(); return {again: true};
          }
          if (!this.pool.entry(first.folder)) return {wake: first};   // 项目的桥接没开着（重开软件读回来的、被关掉的）：先在后台打开它，不换用户眼前的项目
          const mine = this.queue.filter(q => q.key === first.key); this.queue = this.queue.filter(q => q.key !== first.key);
          this.sending = mine;
          if (!this.save()) {
            this.sending = [];
            this.fail(first.key, first.folder, UNSAVED + '这次没有发送。重开软件后原队列可能继续。', mine.map(said));
            this.save(); return null;
          }
          this.inflight.set(first.key, (this.inflight.get(first.key) || 0) + 1);   // 出了这一段再交：先占上位置
          return {mine};
        });
        if (!pick) break;
        if (pick.again) continue;
        if (pick.wake) {
          const first = pick.wake; let e = null, why = '';
          try { e = this.pool.wake ? await this.pool.wake(first.folder) : null; } catch (err) { why = String(err && err.message || err); }
          await this.serial(async () => {
            if (e && this.pool.entry(e.folder)) {   // 同一个项目换了写法（目录联接）：按开着的那个算，交的时候也交给它
              const k = keyOf(e.folder); for (const q of this.queue) if (q.key === first.key) Object.assign(q, {key: k, folder: e.folder, fields: {...q.fields, folder: e.folder}});
              return;
            }
            const gone = this.queue.filter(q => q.key === first.key); this.queue = this.queue.filter(q => q.key !== first.key);
            if (gone.length) this.fail(first.key, first.folder, '这个项目打不开了，排着的话没有交出去' + (why ? '：' + why : '。'), gone.map(q => said(q)));
            this.save();
          });
          continue;
        }
        const key = pick.mine[0].key;
        try {
          for (const q of pick.mine) {
            let r;
            try { r = await this.forward(q.key, q.method, q.fields); }
            catch (e) { r = {status: 'blocked', why: String(e && e.message || e)}; }
            if (r && r.run && (r.status === 'pending' || r.unseen)) {   // 后面排着的等这一句有了准信再交
              this.unsure.push({key, run: r.run, q, since: this.now() + (r.unseen ? SLOW_START_MS : 0)});
              this.queue.unshift(...this.sending.slice(1));
              break;
            }
            const bad = problem(r);
            if (bad) { this.refused(q, bad, this.sending); break; }
            this.sending = this.sending.slice(1);
            if (!this.save()) {
              this.refused(q, UNSAVED + '上一句已经送到，请核对后续内容。', [q, ...this.sending]);
              break;
            }
          }
        } finally { const n = (this.inflight.get(key) || 1) - 1; if (n > 0) this.inflight.set(key, n); else this.inflight.delete(key); }
        this.sending = []; this.save();
      }
    } finally {
      this.draining = false;
      if (!this.queue.length && !this.unsure.length && this.timer) { clearInterval(this.timer); this.timer = null; }
    }
  }
  // 项目收进归档、要删（Bridges.drop 先调它）：排着的话不再交、不叫醒它，记成没交成的，放回来以后页面照样说、能拿回来
  shelve(folder) {
    return this.serial(async () => {
      const key = this.keyOf(folder); if (!key) return;
      const mine = this.queue.filter(q => q.key === key); if (!mine.length) return;
      this.queue = this.queue.filter(q => q.key !== key);
      this.fail(key, mine[0].folder, '这个项目收进归档了，排着的话没有交出去。', mine.map(q => said(q)));
      this.save();
    });
  }
  // 没交成的记下来：前面还有没拿回去的，接在它后面，不盖掉
  fail(key, folder, why, texts) {
    const old = this.failed.get(key);
    this.failed.set(key, {folder, why, texts: (old ? old.texts : []).concat(texts), at: this.now()});
  }
  refused(q, why, batch) {
    const rest = this.queue.filter(x => x.key === q.key);
    this.queue = this.queue.filter(x => x.key !== q.key);
    this.fail(q.key, q.folder, why, batch.concat(rest).map(said));
  }
  // 每次读到一个项目的快照（bridges.cjs）：到点交出去、当时还没回话的，核心后来说没收，就记成没交成的
  settle(folder, sends) {
    const mine = this.unsure.filter(u => u.key === keyOf(folder) && sends && sends[u.run] && sends[u.run].status !== 'pending'); if (!mine.length) return;
    this.unsure = this.unsure.filter(u => !mine.includes(u));
    for (const u of mine) { const bad = problem(sends[u.run]); if (bad) this.refused(u.q, bad, [u.q]); }
    this.save();
  }
  holds(key) { return this.queue.some(q => q.key === key) || this.unsure.some(q => q.key === key); }
  // 页面要的：这个项目排着几句、排在第几个（按项目算，同一个项目的几句算一个位置）、前面有几个项目
  of(folder) {
    const key = this.keyOf(folder); if (!key) return null;
    const order = []; for (const q of this.queue) if (!order.includes(q.key)) order.push(q.key);
    const at = order.indexOf(key), failed = this.failed.get(key) || null;
    if (at < 0 && !failed) return null;
    const f = this.lastFull || {limit: this.limit(), running: 0, lowMem: false};
    return {position: at + 1, texts: this.queue.filter(q => q.key === key).map(q => said(q)), since: at >= 0 ? this.queue.find(q => q.key === key).at : null,
      limit: this.limit(), running: f.running, lowMem: !!f.lowMem, failed};
  }
  folders() { const seen = new Map(); for (const q of this.queue) if (!seen.has(q.key)) seen.set(q.key, q.folder); return [...seen.values()]; }
  // 「不等了」：把这个项目排着的话拿回来（页面放回说话框）
  drop(folder) {
    const key = this.keyOf(folder); if (!key) return [];
    const before = this.queue, mine = before.filter(q => q.key === key); this.queue = before.filter(q => q.key !== key);
    const failed = this.failed.get(key); this.failed.delete(key);
    if ((mine.length || failed) && !this.save()) {
      this.queue = before;
      if (failed) this.failed.set(key, failed);
      throw Error(UNSAVED + '取消排队没有成功。');
    }
    if (!this.queue.length && !this.unsure.length && this.timer) { clearInterval(this.timer); this.timer = null; }
    return (failed ? failed.texts : []).concat(mine.map(q => said(q)));   // 没交成的是先说的，排前面
  }
  close() { if (this.timer) clearInterval(this.timer); this.timer = null; }
}

module.exports = {limitFor, Gate, fileStore, projectId, NOT_SAME, UNCERTAIN, QUEUE_FILE, busyWords, START, MAX, LOW_FREE_MB, PER_PROJECT_GB, RESERVE_GB, CORES_PER_PROJECT};
