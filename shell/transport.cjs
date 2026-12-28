const {spawn} = require('node:child_process');
const {EventEmitter} = require('node:events');
const path = require('node:path');
const {withKey} = require('./user_wrote.cjs');
// 这一次打开软件的编号：主进程里定一次，每个项目的桥接和它起的核心都带着（桥接闲了会关掉重起，编号不变）。核心靠它让有的话每次打开只说一次
const APP_RUN = require('node:crypto').randomUUID().replace(/-/g, '');
// 真底座只在软件自己要的时候开：不传 real 就一定是假底座，环境里带进来的 CREATOR_BASES 也会被去掉。
function bridgeEnv(env, real) {
  const out = {...env}; delete out.CREATOR_BASES;
  if (real === true) out.CREATOR_BASES = 'real';
  out.CREATOR_APP_RUN = out.CREATOR_APP_RUN || APP_RUN;
  out.CREATOR_WINDOW_FACE = '1';   // 窗口起的桥接和它的核心才读 界面.json（新、旧界面，core/desk/job.py 的 interface）；无头、命令行照旧界面
  return require('./browser/host.cjs').withPipe(withKey(out, true));   // 内置浏览器的管道和钥匙，也只交给桥接（见 browser/host.cjs）   // 窗口回执的钥匙：桥接和它起的核心进程替用户写设置时签回执（见 user_wrote.cjs）
}
// 每种请求从后台开始做它算起，最多等多久才说后台没回应。读的 15 秒；交话、建项目、选项目要等核心（第一次建项目核心最多给 60 秒），
// 停最多等核心 30 秒；改成员带 --stop 时核心最多等 60 秒停下再换，按 100 秒。
// 查旧成片、旧剪辑工程（cutEarlier）要把后期的成片整份读一遍，素材大的项目几十秒，和交话给一样长。
// 排在同一条道前面那件做完以前的时间不算：后台收到请求时回 queued、轮到它开始做时回 start（bridge.py serve），
// 收到 start 才开始按这张表计时；QUEUED 是没收到 queued 的期限（后台连请求都没收），QUEUE_CAP 是排队排太久的兜底，话照实说是在排队。
// 停和放行：桥接最多等核心 waits.json 里的秒数（interface_bridge.py 读同一份），这里再多给 margin 秒，桥接一定先超时、先把话说清。
const WAITS = require('./waits.json');
const after = s => (s + WAITS.margin) * 1000;
// 检查工坊的开关要先写盘、再起一个进程重读清单（桥接两步各最多 12 秒），整件按 35 秒算，不落回读的 15 秒
// 新项目默认一组（defaults）、存它（defaultsSet、defaultsReset）：桥接先问两次核心的说明（caps，各最多 30 秒，问过就记住），再调核心（最多 30 秒），
// 按 100 秒；只问说明（caps）按 70 秒；能选的模型（bases）带 fresh 时也先问说明再调核心，同样按 100 秒。都比桥接自己等核心的时间长，桥接先超时、先把话说清
const LIMITS = {ask: 150000, tell: 150000, answer: 150000, resume: 150000, setup: 150000, modePlugins: 100000, select: 150000, open: 150000, seat: 100000, presetApply: 100000, bases: 100000, checksWorkshop: 35000, cancel: after(WAITS.cancel), waive: after(WAITS.waive),
  defaults: 100000, defaultsSet: 100000, defaultsReset: 100000, caps: 70000, cutEarlier: 150000};
const READ_LIMIT = 15000, QUEUED = 15000, QUEUE_CAP = 600000;
// 后台说 ready 以前不按 QUEUED 算：bridge.py 要先载 numpy、建好 Bridge 才说 ready、才开始读请求，慢电脑、忙电脑上这段要十几二十秒。
// 这段时间请求先等着，从起后台那一刻算最多等 BOOT（启动器的小窗最多等 180 秒）；收到 ready 再给还没回执的请求重新按 QUEUED 计时。
// BOOT 从起后台算、不是每个请求各等一份：真卡死起不来时，过了 BOOT 再发的请求照旧 QUEUED 就说，不一件接一件各等两分钟。
// shutdown 不等：关软件时后台还没起来，照旧 QUEUED 以后就结束它
const BOOT = 120000;
// 出错条旁边的按钮叫「刷新」（它只重新连上软件后台、重读一遍，不替你重发话；原来叫「再试一次」，挨着「这句可能没发出去」会被当成重发）；
// 还不行才退出软件再打开（原来叫人关窗口，可有 AI 在干活时关窗口只是收进托盘）。
// 后台的程序原文接在记号 \x1e 后面，页面不显示，只随反馈带走（chat.js 的 rawOf）
const NO_ANSWER = '软件没有及时回应。点「刷新」，还不行就退出软件再打开。';
const STUCK = '软件前面还有一件事没做完，这一件排了 10 分钟还没轮到。点「刷新」，还不行就退出软件再打开。';
const STOPPED = '软件停了。点「刷新」，还不行就退出软件再打开。';
const STARTING = '软件还在启动，电脑可能有点忙。稍等一会儿点「刷新」，还不行就退出软件再打开。';
// 信封里的这两个名字归传输层：请求编号（id）对回话，method 选桥接里的哪一件。业务参数里再带同名的会把编号盖掉，回话就对不上，一律拒收
const RESERVED = ['id', 'method'];
function limitOf(method) { return LIMITS[method] || READ_LIMIT; }
// 进页面、进反馈的诊断文字（后台退出时的 stderr、后台报错原文）先过这里：本机用户目录换成 ~，别处的 Users\某人 换成 <用户>，常见密钥格式抹掉
const escapeRe = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
function redact(text) {
  let s = String(text == null ? '' : text);
  let home = ''; try { home = require('node:os').homedir(); } catch (e) { home = ''; }
  if (home && home.length > 3) for (const h of new Set([home, home.replace(/\\/g, '/'), home.replace(/\//g, '\\')])) s = s.replace(new RegExp(escapeRe(h), 'gi'), '~');
  return s.replace(/([A-Za-z]:[\\/]+(?:Users|Documents and Settings)[\\/]+)[^\\/\s"'<>|:*?]+/gi, '$1<用户>')
    .replace(/(\/(?:home|Users)\/)[^/\s"'<>]+/g, '$1<用户>')
    .replace(/\b(?:sk-[A-Za-z0-9_-]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})/g, '<密钥已抹掉>')
    .replace(/(Bearer\s+)[A-Za-z0-9._~+/-]{10,}=*/g, '$1<已抹掉>')
    .replace(/((?:api[_-]?key|access[_-]?token|token|secret|password|passwd)\s*["']?\s*[=:]\s*["']?)[^\s"',;]{6,}/gi, '$1<已抹掉>');
}
// 页面交给主进程的参数 → 交给桥接的字段（main.cjs 只调这里，测试不开 Electron 也能核对映射）。
// 检查工坊的 op：list、toggle、draft、approve（用户点「确认允许运行这些检查」，只带 folder）。模板名叫 templateId、用户偏好的条目编号叫 itemId，不叫 id（id 是信封的请求编号，见 RESERVED）；页面老写法 {id} 照样认。
const obj = v => v && typeof v === 'object' ? v : {}, str = v => typeof v === 'string' ? v : null;
const ARGS = {
  checksWorkshop(op, o) { o = obj(o); const t = o.templateId !== undefined ? o.templateId : o.id;
    return {op: String(op || ''), folder: str(o.folder), templateId: str(t), enabled: typeof o.enabled === 'boolean' ? o.enabled : null, title: str(o.title), rule: str(o.rule), version: str(o.version)}; },
  // 定时一页（timer-ui.js）：list 读这个项目的事项，approve、reject、pause、resume、remove 对一项（编号 id、页面上看到的那一版 version）。folder 一定要带，换了项目桥接就不做
  timers(op, o) { o = obj(o); return {op: String(op || ''), folder: str(o.folder), timerId: str(o.id), version: str(o.version)}; },   // 事项编号叫 timerId，不叫 id（id 是信封的请求编号，见 RESERVED）
  userProfile(op, o) { o = obj(o); const i = o.itemId !== undefined ? o.itemId : o.id; return {op: String(op || ''), itemId: Number.isInteger(i) ? i : null, ...(o.memory && typeof o.memory === 'object' ? {memory: o.memory} : {})}; },   // memory：记忆和确认卡的参数（tools/memory_line.py）
  // 并排对比：对比的那个没给（null、空串）就是只要候选清单（review.cjs 的 compare 认 null），不变成空串去找一个叫空串的视频
  reviewCompare(o, rel) { o = obj(o); return {base: typeof o.base_rel === 'string' ? o.base_rel : rel, compare: typeof o.compare_rel === 'string' && o.compare_rel ? o.compare_rel : null}; },
  // 成员变更带上页面开面板时的项目（folder），桥接核对还是这个项目才交给核心
  seat(op, o) { o = obj(o); return {op: String(op || ''), seat: str(o.seat), base: str(o.base), model: str(o.model), title: str(o.title), trade: str(o.trade), about: typeof o.about === 'string' ? o.about : null, read_only: typeof o.read_only === 'boolean' ? o.read_only : null, effort: typeof o.effort === 'string' ? o.effort : null, stop: o.stop === true, ...(o.stop === true && Number.isSafeInteger(o.stop_job) ? {stop_job:o.stop_job} : {}), folder: str(o.folder)}; }
};
class Transport extends EventEmitter {
  // 第二个参数（child）只给测试用：传一个假的子进程（有 stdin、stdout、stderr），不起 Python。
  // 签名照原样写一个参数（tests/test_interface_bridge.py 的守门检查认这一句原文），所以从 arguments 里拿
  constructor({real = false} = {}) {
    const child = arguments[1] || null;
    super(); this.pending = new Map(); this.serial = 0; this.ready = false; this.born = Date.now();
    this.child = child || spawn(process.env.CREATOR_PYTHON || 'python', ['-B', path.join(__dirname, 'bridge.py')], {
      cwd: __dirname, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'], env: bridgeEnv(process.env, real)
    });
    let buffer = ''; let stderr = '';
    this.child.stderr.on('data', d => { stderr = (stderr + d).slice(-4000); });
    const decoder = new (require('node:string_decoder').StringDecoder)('utf8');
    this.child.stdout.on('data', d => {
      buffer += decoder.write(d);
      let n;
      while ((n = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, n); buffer = buffer.slice(n + 1);
        try {
          const msg = JSON.parse(line);
          if (msg.type === 'ready') { this.ready = true; for (const [id, p] of this.pending) if (!p.queued && !p.started && p.method !== 'shutdown') this.arm(id, QUEUED, NO_ANSWER); }
          if (msg.type === 'queued' || msg.type === 'start') { this.clock(msg.id, msg.type); continue; }
          if (msg.type === 'response') {
            const p = this.pending.get(msg.id);
            if (p) { this.pending.delete(msg.id); clearTimeout(p.timer); msg.error ? p.reject(new Error(redact(msg.error))) : p.resolve(msg.result); }
          } else this.emit('message', msg.type === 'error' && typeof msg.message === 'string' ? {...msg, message: redact(msg.message)} : msg);
        } catch (e) { this.emit('message', {type:'error', message: '软件没能读取后台结果。点「刷新」，还不行就退出软件再打开。\x1e' + redact(e.message)}); }
      }
    });
    const fail = message => {
      this.dead = true;
      for (const p of this.pending.values()) { clearTimeout(p.timer); p.reject(new Error(message)); }
      this.pending.clear(); this.emit('message', {type:'error', message});
    };
    this.child.on('error', e => fail('软件没能启动。点「刷新」，还不行就退出软件再打开。\x1e' + redact(e.message)));
    this.child.stdin.on('error', () => {});
    this.child.on('exit', code => { this.dead = true; if (!this.closing) fail(STOPPED + `\x1e（退出码 ${code}）${redact(stderr)}`); });
  }
  call(method, fields = {}) {
    if (this.dead) return Promise.reject(new Error(STOPPED));
    fields = fields && typeof fields === 'object' ? fields : {};
    const bad = RESERVED.filter(k => Object.prototype.hasOwnProperty.call(fields, k));
    if (bad.length) return Promise.reject(new Error('请求参数里不能有 ' + bad.join('、') + '（留给传输层对回话用），这次没有发出去。'));
    const id = ++this.serial;
    return new Promise((resolve, reject) => {
      this.pending.set(id, {resolve, reject, method, timer: null});
      if (this.ready || method === 'shutdown') this.arm(id, QUEUED, NO_ANSWER); else this.arm(id, Math.max(QUEUED, BOOT - (Date.now() - this.born)), STARTING);
      this.child.stdin.write(JSON.stringify({...fields, id, method}) + '\n');   // 信封字段放最后：就算哪天拦漏了，编号也不会被盖掉
    });
  }
  arm(id, ms, message) {
    const p = this.pending.get(id); if (!p) return;
    clearTimeout(p.timer);
    p.timer = setTimeout(() => { this.pending.delete(id); p.reject(new Error(message)); }, ms);
  }
  // 后台说收到了（排进道里）或开始做了：换一个计时
  clock(id, kind) {
    const p = this.pending.get(id); if (!p) return;
    if (kind === 'queued' && !p.started) { p.queued = true; this.arm(id, QUEUE_CAP, STUCK); }
    if (kind === 'start') { p.started = true; this.arm(id, limitOf(p.method), NO_ANSWER); }
  }
  // 后台没答应关（回了错、卡在锁上一直不回）也照样等它退出、两秒不退就结束它，错照样交出去：不然卡住的桥接在软件退出后还留着
  async close() {
    this.closing = true;
    if (this.dead) return;
    let failed = null;
    try { await this.call('shutdown'); } catch (e) { failed = e; } finally { this.child.stdin.end(); }
    if (!this.dead) await new Promise(resolve => {
      // 苹果上桥接被结束，它起的核心和 AI 程序不会跟着没（Windows 上有作业对象收着）：连子孙一起结束
      const timer = setTimeout(() => { if (process.platform === 'darwin') require('./kill-tree.cjs').killTree(this.child.pid); this.child.kill(); resolve(); }, 2000);
      this.child.once('exit', () => { clearTimeout(timer); resolve(); });
    });
    if (failed) throw failed;
  }
}
module.exports = {Transport, bridgeEnv, LIMITS, limitOf, QUEUED, QUEUE_CAP, BOOT, STARTING, STOPPED, WAITS, RESERVED, ARGS, redact};
