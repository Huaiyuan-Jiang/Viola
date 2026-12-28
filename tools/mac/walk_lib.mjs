// 走一遍用的零件：接上软件的页面（Chromium 的调试口）、发真实的鼠标和键盘事件、截图、记每一步、核对成片、写报告。
// 只用 Node 22 自带的东西（WebSocket、fetch），不装包。路线在 walk.mjs。
// 规矩：点、拖、敲键一律走 Input.*（和用户的手一样要点得到、没被挡住才算），页面里的函数只拿来读状态，不拿来做事。
import { spawn, execFile } from 'node:child_process';
import { AsyncLocalStorage } from 'node:async_hooks';
import fs from 'node:fs';
import path from 'node:path';

export const MAC = process.platform === 'darwin';
export const ALT = 1, CTRL = 2, META = 4, SHIFT = 8;
export const CMD = MAC ? META : CTRL;   // 苹果上是 Command，别处是 Ctrl
export const sleep = ms => new Promise(r => setTimeout(r, ms));

export function run(cmd, args, { ms = 20000, raw = false, env } = {}) {
  return new Promise(ok => execFile(cmd, args, { timeout: ms, killSignal: 'SIGKILL', maxBuffer: 128e6, encoding: raw ? 'buffer' : 'utf8', ...(env ? { env } : {}) },
    (e, out, err) => ok({ ok: !e, out, err: String(err || ''), why: e ? String(e.killed ? '超过 ' + Math.round(ms / 1000) + ' 秒没跑完' : err || e.message).trim().slice(-400) : '' })));
}

// 每一步领一个号。一步过了时限以后，它没做完的那些等待和点击看到号变了就停手，不会跟下一步抢着点
const step = new AsyncLocalStorage();

// 页面里找一个看得见、点得到的东西，回它的位置。被挡着、按不了、没有，都说清楚
const SPOT = `(q=>{
  const seen=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>1&&r.height>1&&s.visibility!=='hidden'&&s.display!=='none';};
  let list=[...document.querySelectorAll(q.sel)];
  if(q.text)list=list.filter(e=>(e.innerText||e.textContent||'').includes(q.text));
  const some=list.length;list=list.filter(seen);
  const e=list[q.nth<0?list.length+q.nth:(q.nth||0)];
  if(!e)return {no:some?'有，但是没显示出来':'页面上没有'};
  if(e.disabled||e.getAttribute('aria-disabled')==='true')return {no:'现在按不了（灰的）'};
  let r=e.getBoundingClientRect();
  if(r.top<0||r.left<0||r.bottom>innerHeight+1||r.right>innerWidth+1){e.scrollIntoView({block:'center',inline:'nearest'});r=e.getBoundingClientRect();}
  const at=()=>[r.left+r.width*(q.fx??0.5),r.top+r.height*(q.fy??0.5)],on=h=>h&&(e===h||e.contains(h)||q.loose&&h.contains(e));
  let [x,y]=at(),hit=document.elementFromPoint(x,y);
  if(!on(hit)){e.scrollIntoView({block:'center',inline:'nearest'});r=e.getBoundingClientRect();[x,y]=at();hit=document.elementFromPoint(x,y);}   // 在能滚的一栏里、滚到了外面：窗口不高时（1024x768）常有，像人一样先滚过来
  if(!on(hit))return {no:'被别的东西挡着：'+(hit?hit.tagName.toLowerCase()+(hit.id?'#'+hit.id:'')+(typeof hit.className==='string'&&hit.className?'.'+hit.className.trim().split(/\\s+/).join('.'):''):'在窗口外面'),cover:true};
  return {x,y,w:r.width,h:r.height,text:(e.innerText||'').trim().slice(0,120)};
})`;
// 自己冒出来、用户会顺手关掉的几样：挡住了要点的东西时先关它
const POPUPS = [
  [{ sel: '#tl-hide' }, '匿名用量统计的说明'],
  [{ sel: '#oth-no' }, '「要不要装进别家 AI」那一问'],
  [{ sel: '.fh-note button', text: '知道了' }, '功能说明小卡'],
];
const KEYS = { Backspace: [8, 'Backspace'], Delete: [46, 'Delete'], Enter: [13, 'Enter', '\r'], Escape: [27, 'Escape'], Tab: [9, 'Tab'], ' ': [32, 'Space', ' '], Home: [36, 'Home'], End: [35, 'End'],
  ArrowLeft: [37, 'ArrowLeft'], ArrowRight: [39, 'ArrowRight'] };
const HELD = [[CTRL, 'Control', 'ControlLeft', 17], [ALT, 'Alt', 'AltLeft', 18], [SHIFT, 'Shift', 'ShiftLeft', 16], [META, 'Meta', 'MetaLeft', 91]];

export class Page {
  constructor(app, target) { this.app = app; this.id = target.id; this.url = target.url; this.n = 0; this.wait = new Map(); this.dead = false; this.focused = false; }
  async open(url) {
    const ws = this.ws = new WebSocket(url);
    await new Promise((ok, no) => { const late = setTimeout(() => no(Error('接页面超过 8 秒')), 8000); ws.onopen = () => { clearTimeout(late); ok(); }; ws.onerror = () => { clearTimeout(late); no(Error('接不上页面')); }; });
    ws.onmessage = m => { try { this.got(JSON.parse(m.data)); } catch { /* 不认识的消息不管 */ } };
    ws.onclose = () => { this.dead = true; for (const w of this.wait.values()) w.no(Error('页面没了')); this.wait.clear(); };
    for (const d of ['Runtime', 'Log', 'Page']) await this.call(d + '.enable').catch(() => {});
    return this;
  }
  close() { this.dead = true; try { this.ws.close(); } catch { /* 已经关了 */ } }
  got(d) {
    if (d.id) { const w = this.wait.get(d.id); this.wait.delete(d.id); if (w) d.error ? w.no(Error(d.error.message)) : w.ok(d.result); return; }
    const p = d.params || {};
    if (d.method === 'Runtime.exceptionThrown') this.app.event('页面脚本出错', p.exceptionDetails?.exception?.description || p.exceptionDetails?.text, this.url);
    else if (d.method === 'Runtime.consoleAPICalled' && p.type === 'error') this.app.event('控制台报错', (p.args || []).map(a => a.value ?? a.description ?? '').join(' '), this.url);
    else if (d.method === 'Log.entryAdded' && p.entry?.level === 'error') this.app.event('控制台报错', p.entry.text + (p.entry.url ? ' ' + p.entry.url : ''), this.url);
    else if (d.method === 'Page.frameNavigated' && !p.frame?.parentId) this.url = p.frame.url;
    else if (d.method === 'Inspector.targetCrashed') this.app.event('页面崩了', this.url, this.url);
  }
  call(method, params = {}, ms = 15000) {
    const mine = step.getStore();
    if (mine && mine.id !== this.app.epoch) return Promise.reject(Error('这一步过了时限，不再动手'));
    if (this.dead) return Promise.reject(Error('页面没了'));
    return new Promise((ok, no) => {
      const id = ++this.n, late = setTimeout(() => { this.wait.delete(id); no(Error(method + ' 超过 ' + Math.round(ms / 1000) + ' 秒没回')); }, ms);
      this.wait.set(id, { ok: v => { clearTimeout(late); ok(v); }, no: e => { clearTimeout(late); no(e); } });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  // 放到前面用的那一页：让它当自己有焦点（自动任务的机器上窗口不一定抢得到系统焦点），输入框失去焦点才存这类才照常
  async front() { if (!this.focused) { this.focused = true; await this.call('Emulation.setFocusEmulationEnabled', { enabled: true }).catch(() => {}); } return this; }
  async eval(js, ms = 8000) {
    const r = await this.call('Runtime.evaluate', { expression: js, returnByValue: true, awaitPromise: true }, ms);
    if (r.exceptionDetails) throw Error('读页面时出错：' + String(r.exceptionDetails.exception?.description || r.exceptionDetails.text).slice(0, 300));
    return r.result.value;
  }
  async until(js, ms, what) {
    const end = Date.now() + ms; let last = '';
    for (;;) {
      try { const v = await this.eval(js, 8000); if (v) return v; last = ''; }
      catch (e) { last = e.message; if (this.dead || /不再动手/.test(last)) throw e; }
      if (Date.now() > end) throw Error('等了 ' + Math.round(ms / 1000) + ' 秒没等到' + what + (last ? '（' + last + '）' : ''));
      await sleep(150);
    }
  }
  spot(q) { return this.eval(SPOT + '(' + JSON.stringify(typeof q === 'string' ? { sel: q } : q) + ')').catch(e => ({ no: e.message })); }
  sees(q) { return this.spot(q).then(p => !p.no); }
  async tidy() {
    for (const [q, say] of POPUPS) { const p = await this.spot(q); if (p.no) continue; await this.tap(p.x, p.y); this.app.notes.push('顺手关掉了' + say + '。'); await sleep(500); return true; }
    return false;
  }
  // 等它出现、不再动、没被挡住，再点。点不成就说为什么
  async click(q, o = {}) {
    const want = typeof q === 'string' ? { sel: q } : q, end = Date.now() + (o.ms ?? 10000); let was = null, last = '';
    for (;;) {
      const p = await this.spot(want);
      if (!p.no) { if (was && Math.abs(was.x - p.x) < 1 && Math.abs(was.y - p.y) < 1) { await this.tap(p.x, p.y, o); return p; } was = p; await sleep(90); continue; }
      was = null; last = p.no; if (/不再动手|页面没了/.test(last)) throw Error(last);
      if (p.cover) await this.tidy();
      if (Date.now() > end) throw Error('没点到「' + (o.name || want.sel) + '」：' + last);
      await sleep(200);
    }
  }
  mouse(type, x, y, more = {}) { return this.call('Input.dispatchMouseEvent', { type, x, y, button: 'none', buttons: 0, pointerType: 'mouse', ...more }); }
  async tap(x, y, { count = 1, modifiers = 0 } = {}) {
    await this.mouse('mouseMoved', x, y, { modifiers }); await sleep(50);
    for (let i = 1; i <= count; i++) {
      await this.mouse('mousePressed', x, y, { button: 'left', buttons: 1, clickCount: i, modifiers }); await sleep(35);
      await this.mouse('mouseReleased', x, y, { button: 'left', buttons: 0, clickCount: i, modifiers }); await sleep(45);
    }
  }
  async key(key, modifiers = 0, commands) {
    const letter = /^[a-z]$/i.test(key), [vk, code, text] = KEYS[key] || [key.toUpperCase().charCodeAt(0), 'Key' + key.toUpperCase(), key];
    const hot = modifiers & (CTRL | META | ALT);
    // 苹果上按着 Command 时，带 Shift 的字母浏览器报的还是小写
    const name = letter ? ((modifiers & SHIFT) && !(modifiers & META) ? key.toUpperCase() : key.toLowerCase()) : key;
    let now = 0; const held = HELD.filter(h => modifiers & h[0]);
    for (const [bit, k, c, v] of held) { now |= bit; await this.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', key: k, code: c, windowsVirtualKeyCode: v, modifiers: now }); }
    const base = { key: name, code, windowsVirtualKeyCode: vk, modifiers }, typed = text && !hot ? (letter ? name : text) : '';
    await this.call('Input.dispatchKeyEvent', { type: typed ? 'keyDown' : 'rawKeyDown', ...base, ...(typed ? { text: typed, unmodifiedText: typed } : {}), ...(commands ? { commands } : {}) });
    await sleep(30); await this.call('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
    for (const [bit, k, c, v] of held.reverse()) { now &= ~bit; await this.call('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code: c, windowsVirtualKeyCode: v, modifiers: now }); }
    await sleep(60);
  }
  // 点进输入框、全选、打字（像输入法上屏那样一次进来）
  async fill(q, text, o) {
    await this.click(q, o); await this.key('a', CMD, MAC ? ['selectAll'] : undefined);
    await this.call('Input.insertText', { text }); await sleep(120);
    const got = await this.eval('document.activeElement&&document.activeElement.value');
    if (got !== text) throw Error('字没打对，框里现在是「' + String(got).slice(0, 60) + '」');
  }
  // 从访达拖文件进来
  async drop(files, q) {
    const p = await this.spot({ loose: true, ...(typeof q === 'string' ? { sel: q } : q) }); if (p.no) throw Error('没有能放文件的地方：' + p.no);
    const data = { items: [], files, dragOperationsMask: 1 };
    for (const type of ['dragEnter', 'dragOver', 'dragOver', 'drop']) { await this.call('Input.dispatchDragEvent', { type, x: p.x, y: p.y, data }); await sleep(220); }
  }
  async shot(file) {
    const r = await this.call('Page.captureScreenshot', { format: 'jpeg', quality: 84 }, 12000);
    fs.writeFileSync(file, Buffer.from(r.data, 'base64')); return true;
  }
}

// ---- 软件本身：起、接页面、关 ----
export class App {
  // cmd、args：怎么起；bundle：苹果上的 小薇.app；mark：认自己起的进程用的那段路径；log：主进程日志写到哪
  constructor({ cmd, args, env, port, log, bundle, mark }) {
    Object.assign(this, { cmd, args, env, port, log, bundle, mark });
    this.epoch = 0; this.pages = new Map(); this.events = []; this.notes = []; this.child = null; this.pid = 0; this.now = null; this.ran = '';
  }
  event(kind, text, url) { this.events.push({ at: Date.now(), kind, text: String(text || '').slice(0, 500), page: String(url || '').split('/').slice(-2).join('/').split('?')[0] }); }
  all() { return ['--remote-debugging-port=' + this.port, '--remote-allow-origins=*', ...this.args]; }
  // via 'open'：照用户双击那样交给系统开；'direct'：直接起里面的主程序（日志、环境变量都拿得准）
  async launch(via = 'direct', env = {}) {
    for (const p of this.pages.values()) p.close(); this.pages.clear(); this.child = null; this.pid = 0; this.now = null; this.ran = via;
    const all = { ...this.env, ...env }; fs.appendFileSync(this.log, '\n===== ' + new Date().toISOString() + ' 起软件（' + via + '）\n');
    if (via === 'open') {
      this.log = this.log.replace(/(_系统打开)?\.log$/, '_系统打开.log'); fs.appendFileSync(this.log, '');   // 日志另放一份：open 会从头写这个文件
      const more = Object.entries(env).flatMap(([k, v]) => ['--env', k + '=' + v]);
      const r = await run('/usr/bin/open', ['-n', '--stdout', this.log, '--stderr', this.log, ...more, this.bundle, '--args', ...this.all()], { ms: 30000 });
      if (!r.ok) throw Error('系统没能打开它：' + r.why);
      return;
    }
    const fd = fs.openSync(this.log, 'a');
    const c = this.child = spawn(this.cmd, this.all(), { env: all, stdio: ['ignore', fd, fd], detached: true });
    fs.closeSync(fd); this.pid = c.pid || 0; c.gone = null;
    c.on('exit', (code, signal) => { c.gone = { code, signal }; }); c.on('error', e => { c.gone = { code: -1, signal: e.message }; });
  }
  alive() {
    if (this.child) return !this.child.gone;
    if (!this.pid) return true;   // 交给系统开的：调试口还没通，先当它在起
    try { process.kill(this.pid, 0); return true; } catch { return false; }
  }
  async refresh() {
    let list; try { list = await (await fetch('http://127.0.0.1:' + this.port + '/json/list', { signal: AbortSignal.timeout(2500) })).json(); } catch { return; }
    if (!this.pid) { const r = await run('lsof', ['-nP', '-iTCP:' + this.port, '-sTCP:LISTEN', '-t'], { ms: 5000 }); this.pid = Number(String(r.out).trim().split('\n')[0]) || 0; }
    const ids = new Set(list.map(t => t.id));
    for (const [id, p] of this.pages) if (p.dead || !ids.has(id)) { p.close(); this.pages.delete(id); }
    for (const t of list) {
      const have = this.pages.get(t.id); if (have) { have.url = t.url; continue; }
      // 只接软件自己的页面：主窗口、备在后面的剪辑页。「正在打开」的小卡片、出片用的隐藏页不碰
      if (!t.webSocketDebuggerUrl || !/^file:.*\/(index|choose)\.html/.test(t.url)) continue;
      const p = new Page(this, t); try { await p.open(t.webSocketDebuggerUrl); this.pages.set(t.id, p); } catch { p.close(); }
    }
  }
  // 等到有一页满足条件，把它当成眼前这一页
  async find(js, ms, what) {
    const end = Date.now() + ms, mine = step.getStore();
    for (;;) {
      if (mine && mine.id !== this.epoch) throw Error('这一步过了时限，不再动手');
      if (!this.alive()) throw Error('软件自己退出了' + (this.child?.gone ? '（退出码 ' + this.child.gone.code + (this.child.gone.signal ? '，' + this.child.gone.signal : '') + '）' : ''));
      await this.refresh();
      for (const p of this.pages.values()) if (await p.eval('(()=>{try{return !!(' + js + ')}catch(e){return false}})()', 4000).catch(() => false)) { this.now = p; return p.front(); }
      if (Date.now() > end) throw Error('等了 ' + Math.round(ms / 1000) + ' 秒没等到' + what);
      await sleep(250);
    }
  }
  async gone(ms) {
    const end = Date.now() + ms;
    while (Date.now() < end) {
      if (this.child || this.pid) { if (!this.alive()) return true; }
      else if (!await fetch('http://127.0.0.1:' + this.port + '/json/version', { signal: AbortSignal.timeout(2000) }).then(() => true, () => false)) return true;   // 没查到是哪个进程：看调试口还在不在
      await sleep(200);
    }
    return false;
  }
  // 自己起的进程还剩哪几个（关掉以后该一个不剩）
  async left() {
    // 苹果的 ps 在没有中文环境时把「小薇」写成一串转义，所以给它 UTF-8，再认一次包里固定的那一截
    const r = await run('ps', ['-axo', 'pid=,ppid=,command='], { ms: 8000, env: { ...process.env, LC_ALL: 'en_US.UTF-8' } });
    return String(r.out).split('\n').filter(l => (l.includes(this.mark) || !!this.bundle && /\.app\/Contents\/Resources\/app\/(runtime|shell)\//.test(l)) && !/walk\.mjs|make_clip|\/bin\/(ba|z)?sh /.test(l)).map(l => l.trim().slice(0, 220));
  }
  // 收尾：真没关掉就强制关，只关自己起的
  async end() {
    for (const p of this.pages.values()) p.close(); this.pages.clear();
    const pid = this.pid; if (!pid || !this.alive()) return;
    try { process.kill(pid, 'SIGTERM'); } catch { /* 已经没了 */ }
    if (await this.gone(8000)) return;
    try { process.kill(this.child ? -pid : pid, 'SIGKILL'); } catch { try { process.kill(pid, 'SIGKILL'); } catch { /* 已经没了 */ } }
  }
}

// ---- 一步一步记 ----
export class Walk {
  constructor({ out, app, minutes, info, ffmpeg }) { Object.assign(this, { out, app, info, ffmpeg }); this.steps = []; this.can = new Set(); this.more = {}; this.began = Date.now(); this.deadline = this.began + minutes * 60000; this.over = false; }
  log(...a) { console.log(new Date().toISOString().slice(11, 19), ...a); }
  async screen(file) {   // 整屏：主窗口有没有真的露出来、有没有系统弹的框，只有它看得见
    const f = path.join(this.out, file);
    if (MAC) { const r = await run('/usr/sbin/screencapture', ['-x', '-t', 'jpg', f], { ms: 10000 }); if (!r.ok) return null; }
    else if (process.env.DISPLAY) { const r = await run(this.ffmpeg, ['-v', 'error', '-y', '-f', 'x11grab', '-i', process.env.DISPLAY, '-frames:v', '1', '-q:v', '4', f], { ms: 10000 }); if (!r.ok) return null; }
    return fs.existsSync(f) ? file : null;
  }
  async snap(name) { const f = name + '.jpg'; try { await this.app.now.shot(path.join(this.out, f)); return f; } catch { return null; } }
  // extra：附加的一步，没成不算整趟没过。need：前面哪几步得先走通。goOn：没成也让后面接着走（步骤里自己设 rec.goOn）
  async step(id, title, fn, { ms = 45000, need = [], extra = false } = {}) {
    const rec = { id, title, ok: false, state: 'skip', extra, say: '', detail: {}, notes: [], errors: [], shots: {}, seconds: 0 };
    this.steps.push(rec); const no = String(this.steps.length).padStart(2, '0');
    const miss = need.find(n => !this.can.has(n)), room = this.deadline - Date.now();
    if (miss || room < 9000) {
      rec.say = miss ? '前面「' + (this.steps.find(s => s.id === miss)?.title || miss) + '」没走通，这一步没法走。' : '给这一趟的时间用完了，没走到这一步。';
      this.log('没走', title, rec.say); this.write(); return rec;
    }
    const t0 = Date.now(), ev = this.app.events.length, note = this.app.notes.length, size = this.logSize(), logFile = this.app.log, mine = ++this.app.epoch, limit = Math.min(ms, room - 6000); let late;
    try {
      const r = await Promise.race([step.run({ id: mine }, () => fn(rec.detail, rec)), new Promise((_, no) => { late = setTimeout(() => no(Error('超过 ' + Math.round(limit / 1000) + ' 秒没走完')), limit); })]);
      rec.say = (typeof r === 'string' ? r : r?.say) || ''; rec.ok = r?.ok !== false;
    } catch (e) { rec.say = '没走通：' + String(e && e.message || e).slice(0, 400); if (!(e instanceof Error) || !/[一-龥]/.test(e.message)) rec.detail.stack = String(e && e.stack || e).slice(0, 600); }
    clearTimeout(late); this.app.epoch++;
    rec.state = rec.ok ? 'ok' : 'bad'; rec.seconds = Math.round((Date.now() - t0) / 100) / 10;
    if (rec.ok || rec.goOn) this.can.add(id);
    if (this.app.now && !this.app.now.dead) rec.shots.page = await this.snap(no + '_' + id + '_窗口');
    rec.shots.screen = await this.screen(no + '_' + id + '_整屏.jpg');
    rec.notes = this.app.notes.slice(note);
    rec.errors = this.app.events.slice(ev).map(e => e.kind + '：' + e.text + (e.page ? '（' + e.page + '）' : ''));
    const lines = this.logSince(this.app.log === logFile ? size : 0); rec.main = lines.filter(l => /error|exception|traceback|失败|没起来|没开起来|出错|不能/i.test(l)).slice(-8); if (!rec.ok) rec.mainTail = lines.slice(-12);
    this.log(rec.ok ? '走通' : rec.extra ? '附加的没成' : '没走通', title, rec.seconds + ' 秒', rec.say, rec.errors.length ? '页面报错 ' + rec.errors.length + ' 条' : '');
    this.write(); return rec;
  }
  logSize() { try { return fs.statSync(this.app.log).size; } catch { return 0; } }
  logSince(at) { try { return fs.readFileSync(this.app.log).subarray(at).toString('utf8').split('\n').map(l => l.trim().slice(0, 300)).filter(Boolean); } catch { return []; } }
  result() {
    const must = this.steps.filter(s => !s.extra), bad = must.filter(s => !s.ok);
    return { ok: this.over && must.length > 0 && !bad.length, finished: this.over, passed: must.length - bad.length, total: must.length, failed: bad.map(s => s.title), seconds: Math.round((Date.now() - this.began) / 1000), info: this.info, ...this.more, steps: this.steps };
  }
  // 每走完一步就写一次：半路被掐掉，走过的也都在
  write() { const r = this.result(); fs.writeFileSync(path.join(this.out, 'result.json'), JSON.stringify(r, null, 1)); fs.writeFileSync(path.join(this.out, 'index.html'), page(r)); return r; }
}

// ---- 核对成片：都用另外的程序（ffprobe、ffmpeg）读文件，不信软件自己说的 ----
export class Probe {
  constructor(ffmpeg, ffprobe) { this.ffmpeg = ffmpeg; this.ffprobe = ffprobe; }
  async info(file) {
    const r = await run(this.ffprobe, ['-v', 'error', '-show_format', '-show_streams', '-of', 'json', file]); if (!r.ok) throw Error('ffprobe 读不了这个文件：' + r.why);
    const d = JSON.parse(r.out), v = d.streams.find(s => s.codec_type === 'video'), a = d.streams.find(s => s.codec_type === 'audio'), [n, m] = String(v?.avg_frame_rate || '0/1').split('/');
    return { seconds: Number(d.format.duration), bytes: Number(d.format.size), video: v && { codec: v.codec_name, width: v.width, height: v.height, fps: Math.round(n / (m || 1) * 1000) / 1000, seconds: Number(v.duration) || null, encoder: v.tags?.encoder || '', matrix: v.color_space || '没标' },
      audio: a && { codec: a.codec_name, rate: Number(a.sample_rate), channels: a.channels, seconds: Number(a.duration) || null } };
  }
  // 某一刻某一块画面的亮度和颜色（YUV，不经颜色矩阵，两边标没标都比得了）。box 是 [x, y, 宽, 高]
  async pixels(file, at, box, w, h) {
    const r = await run(this.ffmpeg, ['-v', 'error', '-ss', at.toFixed(4), '-i', file, '-frames:v', '1', '-vf', 'crop=' + [box[2], box[3], box[0], box[1]].join(':') + ',scale=' + w + ':' + h + ':flags=area,format=yuv444p', '-f', 'rawvideo', '-'], { raw: true, ms: 25000 });
    if (!r.ok || r.out.length !== w * h * 3) throw Error('抽不出 ' + at.toFixed(2) + ' 秒那一帧：' + r.why); return r.out;
  }
  async patch(file, at, box = [60, 60, 160, 160]) {   // 左上角方块的平均颜色 [Y, U, V]
    const b = await this.pixels(file, at, box, 8, 8); return [0, 1, 2].map(p => Math.round(b.subarray(p * 64, p * 64 + 64).reduce((n, x) => n + x, 0) / 64));
  }
  async loud(file) {
    const r = await run(this.ffmpeg, ['-hide_banner', '-nostats', '-i', file, '-map', '0:a:0', '-af', 'volumedetect', '-f', 'null', '-'], { ms: 30000 });
    const get = k => { const m = new RegExp(k + ': (-?[\\d.]+|-inf) dB').exec(r.err); return m ? (m[1] === '-inf' ? -99 : Number(m[1])) : null; };
    return { mean: get('mean_volume'), max: get('max_volume'), why: r.ok ? '' : r.why };
  }
  // 左边原片、右边成片，拼成一张给人看
  pair(src, a, film, b, to) { return run(this.ffmpeg, ['-v', 'error', '-y', '-ss', a.toFixed(4), '-i', src, '-ss', b.toFixed(4), '-i', film, '-filter_complex', '[0:v]scale=640:360[a];[1:v]scale=640:360[b];[a][b]hstack', '-frames:v', '1', '-q:v', '3', to], { ms: 25000 }); }
}
export const far = (a, b) => Math.max(...a.map((x, i) => Math.abs(x - b[i])));

// ---- 一页看完的报告 ----
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => '&#' + c.charCodeAt(0) + ';');
function page(r) {
  const how = s => s.state === 'ok' ? ['ok', '走通了'] : s.state === 'skip' ? ['skip', '没走到'] : s.extra ? ['skip', '附加项没成'] : ['bad', '没走通'];
  const head = r.ok ? '整条路走通了' : r.finished ? r.total + ' 步里走通了 ' + r.passed + ' 步' : '还没走完，已经走通 ' + r.passed + ' 步';
  const film = r.film;
  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>小薇苹果版走一遍</title><style>
:root{color-scheme:light dark;--bg:#f6f6f8;--card:#fff;--ink:#1d1d22;--sub:#66666f;--line:#e2e2e8;--ok:#1f8a4c;--bad:#c62f3b;--skip:#8a7a2c}
@media(prefers-color-scheme:dark){:root{--bg:#17171a;--card:#212126;--ink:#eee;--sub:#a5a5ae;--line:#33333a;--ok:#5fce8c;--bad:#ff7d86;--skip:#d9c263}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:1180px;margin:0 auto;padding:32px 20px 60px}h1{font-size:26px;margin:0 0 6px}p{margin:6px 0}.sub{color:var(--sub)}
.film{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:20px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin:22px 0}.film video,.film img{width:100%;border-radius:6px;display:block}.film img{margin-bottom:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:18px}article{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
article a img{width:100%;display:block;aspect-ratio:4/3;object-fit:contain;background:#0001}.t{padding:12px 14px 14px}h2{font-size:16px;margin:0 0 4px;display:flex;justify-content:space-between;gap:10px}
.ok{color:var(--ok)}.bad{color:var(--bad)}.skip{color:var(--skip)}h2 span{font-weight:500;font-size:14px;white-space:nowrap}details{margin-top:8px;color:var(--sub);font-size:13px}pre{white-space:pre-wrap;word-break:break-all;margin:6px 0 0}
@media(max-width:760px){.film{grid-template-columns:1fr}}</style></head><body><main>
<h1 class="${r.ok ? 'ok' : r.finished ? 'bad' : 'skip'}">${esc(head)}</h1>
<p class="sub">${esc([r.info.machine, r.info.version, '一共用了 ' + r.seconds + ' 秒', r.info.at].filter(Boolean).join('，'))}。鼠标、键盘和拖文件都是发给真窗口的，成片用 ffprobe 和 ffmpeg 另外核对。</p>
${r.info.honest?.length ? '<p class="sub">' + r.info.honest.map(esc).join('') + '</p>' : ''}
${film ? `<section class="film"><video controls muted preload="metadata" src="${esc(film.copy)}"></video><div><p>${esc(film.say)}</p>${(film.pairs || []).map(f => `<img src="${esc(f)}" alt="">`).join('')}<p class="sub">每张图左边是原片，右边是导出的成片，时间对着剪辑页上的位置。</p></div></section>` : ''}
<div class="grid">${r.steps.map((s, i) => { const [c, w] = how(s), pic = s.shots.page || s.shots.screen;
    const more = [...s.notes, ...s.errors, ...(s.main || []).map(l => '主进程：' + l), ...(s.mainTail || []).map(l => '日志：' + l)], extra = Object.keys(s.detail).length ? JSON.stringify(s.detail, null, 1) : '';
    return `<article>${pic ? `<a href="${esc(pic)}"><img loading="lazy" src="${esc(pic)}" alt=""></a>` : ''}<div class="t"><h2>${i + 1}. ${esc(s.title)}<span class="${c}">${w}</span></h2><p>${esc(s.say)}</p>${s.shots.screen && s.shots.page ? `<a class="sub" href="${esc(s.shots.screen)}">看整个屏幕</a>` : ''}${more.length || extra ? `<details><summary>细节${s.errors.length ? '（页面报错 ' + s.errors.length + ' 条）' : ''}</summary><pre>${esc([...more, extra].filter(Boolean).join('\n'))}</pre></details>` : ''}</div></article>`; }).join('')}</div>
</main></body></html>`;
}
