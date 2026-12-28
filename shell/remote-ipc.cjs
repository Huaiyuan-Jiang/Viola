// 「手机与远控」设置页用的 IPC，通道名都以 creator:remote: 开头。
// 背后是 Python 的 remote 包（python -B -m remote ...）：这里只负责启动或关掉本机的远控服务、转发它的命令行、把结果交给页面。
// 口令、对端电脑的令牌、二维码里的配对链接只在要显示或要提交的那一刻经过这里，不写日志，也不放在命令行参数里（都走标准输入）。
// 接线：main.cjs 里 require('./remote-ipc.cjs').register({ipcMain, app, rootDir, getPython, isClosing})，退出时调 shutdown()；
// preload.cjs 里加一行 remote:(op,...a)=>ipcRenderer.invoke('creator:remote:'+String(op||''),...a)，op 取 PRELOAD_METHODS 里的名字。
// 启动和关闭排成一条队（同一时刻只做一件）；一旦开始退出，新的启动一律拒绝，正在排队或正在等的启动也会尽快放弃。
const fs = require('node:fs');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {killTree} = require('./kill-tree.cjs');   // 不是 Windows 时用
const {withKey} = require('./user_wrote.cjs');

const PREFIX = 'creator:remote:';
const PRELOAD_METHODS = ['status', 'serve-start', 'serve-stop', 'passcode', 'passcode-rotate', 'pair', 'qr', 'tailscale', 'cloudflare',
  'peer-list', 'peer-add', 'peer-remove', 'peer-test', 'rename', 'phone', 'phone-auto'];
const PRELOAD_LINE = "remote:(op,...a)=>ipcRenderer.invoke('creator:remote:'+String(op||''),...a),";
const DEFAULT_PORT = 18443;
const TIMEOUT = {status: 45000, 'peer-add': 40000, 'peer-test': 20000, cloudflare: 90000, tailscale: 60000};
const STOP_WAIT_MS = 8000;      // 请它自己退出之后，最多等这么久
const KILL_WAIT_MS = 3000;      // 强杀之后，最多等这么久确认它真的没了
const EXITING = '软件正在退出，不再启动远控服务。';
// 用户目录里：作者在「用手机看」里打开了「打开小薇就允许手机连」，以后打开软件自动把远控服务开好（{on:true}）。
// 默认关：开着时同一个 Tailscale 账号下的手机一开机就能连进来，要作者自己点开才算。换了文件名，以前测试版点「用手机看」时记下的 remote-phone.json 不算同意
const OPT_IN = 'remote-phone-auto.json';

function fail(text) { throw Error(text); }
function str(v, max = 400) { if (typeof v !== 'string' || !v.trim() || v.length > max) fail('参数不对。'); return v.trim(); }
// 电脑的编号在设置页里叫「简称」，填错时用同一个叫法
function nodeId(v) { if (typeof v !== 'string' || !/^[a-z0-9][a-z0-9-]{0,31}$/.test(v)) fail('简称只能用小写字母、数字和短横线，不超过 32 个字。'); return v; }
function action(v, allowed) { if (!allowed.includes(v)) fail('参数不对。'); return v; }
function port(v) { const n = Number(v); if (!Number.isInteger(n) || n < 1024 || n > 65535) fail('端口不对。'); return n; }
function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, ''); }
const gone = p => !p || p.exitCode !== null || p.signalCode !== null;

// 每个操作：参数检查后回 [命令行参数, 标准输入或 undefined]；--json 和 --state-dir 由 run() 放在最前面
const OPS = {
  status: () => [['status', '--full']],
  passcode: () => [['passcode', '--show']],
  'passcode-rotate': () => [['passcode', '--rotate']],
  pair: base => [['pair-token', ...(base == null ? [] : ['--base-url', str(base, 300)])]],
  qr: text => [['qr', '--text-stdin'], str(text, 400) + '\n'],   // 配对链接带着一次性码，走标准输入，不进子进程的命令行
  tailscale: act => [['tunnel', 'tailscale', action(act, ['start', 'stop', 'status'])]],
  cloudflare: (act, opts) => {
    const a = action(act, ['start', 'stop', 'status']), o = opts && typeof opts === 'object' ? opts : {};
    const args = ['tunnel', 'cloudflare', a];
    if (a !== 'start') return [args];
    args.push('--mode', action(o.mode || 'quick', ['quick', 'named']));
    if (o.hostname) args.push('--hostname', str(o.hostname, 200));
    if (o.tunnelToken) { args.push('--token-stdin'); return [args, str(o.tunnelToken, 2000) + '\n']; }
    return [args];
  },
  'peer-list': () => [['peer', 'list']],
  'peer-add': form => {
    const f = form && typeof form === 'object' ? form : fail('参数不对。');
    const args = ['peer', 'add', '--url', str(f.url, 300), '--token-stdin'];
    if (f.name) args.push('--name', str(f.name, 60));
    if (f.id) args.push('--id', nodeId(f.id));
    return [args, str(f.token, 400) + '\n'];
  },
  rename: name => [['name', '--stdin'], str(name, 60) + '\n'],   // 这台电脑在远控上的名字；走标准输入，以短横线开头的名字也不被当成参数
  'peer-remove': id => [['peer', 'remove', nodeId(id)]],
  'peer-test': id => [['peer', 'test', nodeId(id)]],
};

// 按进程树强杀：Windows 用 taskkill /T /F（连它的子进程，比如 cloudflared 一起收掉），别的系统照进程表连它的子孙一起 SIGKILL（kill-tree.cjs）
function defaultKillTree(proc) {
  return new Promise(resolve => {
    if (process.platform === 'win32' && proc.pid) {
      let done = false;
      const end = () => { if (!done) { done = true; resolve(); } };
      try {
        const k = spawn('taskkill', ['/pid', String(proc.pid), '/T', '/F'], {windowsHide: true, stdio: 'ignore'});
        k.on('error', () => { try { proc.kill(); } catch { /* 已经结束 */ } end(); });
        k.on('close', end);
      } catch { try { proc.kill(); } catch { /* 已经结束 */ } end(); }
    } else { killTree(proc.pid); try { proc.kill('SIGKILL'); } catch { /* 已经结束 */ } resolve(); }
  });
}

function create({app, rootDir, getPython, env, isClosing, spawnFn = spawn, killTree = defaultKillTree, stopWaitMs = STOP_WAIT_MS, killWaitMs = KILL_WAIT_MS, fsMod = fs} = {}) {
  let child = null, closing = false, tail = Promise.resolve(), phoneJob = null;
  const refused = () => closing || (typeof isClosing === 'function' && !!isClosing());
  // 启动和关闭排成一条队，同一时刻只做一件；前一件出错不挡后一件
  const serial = fn => { const job = tail.then(fn); tail = job.then(() => {}, () => {}); return job; };
  const python = () => (typeof getPython === 'function' && getPython()) || process.env.CREATOR_PYTHON || 'python';
  const root = () => rootDir || path.join(__dirname, '..');
  const stateDir = () => { try { return app && typeof app.getPath === 'function' ? app.getPath('userData') : null; } catch { return null; } };
  const baseEnv = () => ({...process.env, ...(env || {}), PYTHONIOENCODING: 'utf-8', PYTHONDONTWRITEBYTECODE: '1'});
  const front = () => ['-B', '-m', 'remote', '--json', ...(stateDir() ? ['--state-dir', stateDir()] : [])];

  // 跑一条命令行，回它打印的那行 JSON；超时就结束它
  function run(args, input, timeout = 30000) {
    return new Promise((resolve, reject) => {
      const p = spawnFn(python(), [...front(), ...args], {cwd: root(), windowsHide: true, env: baseEnv()});
      let out = '', err = '', timedOut = false;
      const timer = setTimeout(() => { timedOut = true; p.kill(); }, timeout);
      p.stdout.on('data', d => { out += d; });
      p.stderr.on('data', d => { err += d; });
      p.on('error', () => { clearTimeout(timer); reject(Error('起不了远控要用的程序，重开软件再试。')); });
      p.on('close', () => {
        clearTimeout(timer);
        if (timedOut) return reject(Error('远控服务响应超时，再试一次。'));
        const line = out.trim().split(/\r?\n/).filter(Boolean).pop();
        // 程序报错的最后一行多是英文和本机路径，不交给页面
        try { resolve(JSON.parse(line)); } catch { reject(Error(err.trim() ? '远控出错了，再试一次。' : '远控没有回应，再试一次。')); }
      });
      p.stdin.on('error', () => {});
      p.stdin.end(input === undefined ? '' : input);
    });
  }

  const exec = (op, ...args) => { const [a, input] = OPS[op](...args); return run(a, input, TIMEOUT[op]); };

  async function status() {
    const got = await exec('status');
    return {...got, ownChild: !!(child && child.exitCode === null), serving: !!got.running};
  }

  const waitExit = (proc, ms) => new Promise(resolve => {
    if (gone(proc)) return resolve(true);
    const t = setTimeout(() => { proc.removeListener('exit', onExit); resolve(false); }, ms);
    const onExit = () => { clearTimeout(t); resolve(true); };
    proc.once('exit', onExit);
  });

  // 让我们自己起的那个服务进程退出：先请它自己收尾（它会关掉 cloudflared），在时限内没退出，再按进程树强杀并确认
  async function terminate(mine) {
    let stopped = false;
    try { const r = await run(['stop'], undefined, 8000); stopped = !!r.ok; } catch { /* 没在运行，或不是这个窗口起的 */ }
    if (mine && !gone(mine) && !(await waitExit(mine, stopWaitMs))) {
      try { await killTree(mine); } catch { /* 已经结束 */ }
      await waitExit(mine, killWaitMs);
    }
    return stopped;
  }

  async function startNow(opts) {
    if (refused()) fail(EXITING);
    const now = await run(['status']);
    if (now.running && !(child && child.exitCode === null) && relayEnv().CREATOR_WINDOW_RELAY) {
      // 在跑的那个不是这个窗口起的（上次软件没正常关、留下来的）：它不认识这个窗口，手机的话交不过来，会和窗口抢项目锁。先请它退出，再起自己的
      await terminate(null);
      for (let end = Date.now() + 8000; (await run(['status'])).running;) {
        if (Date.now() > end) throw Error('上次留下的远控服务关不掉，重开电脑再试。');
        await new Promise(r => setTimeout(r, 300));
      }
    } else if (now.running) return status();
    if (child && child.exitCode === null) return status();
    if (refused()) fail(EXITING);
    const wanted = opts && opts.port != null ? port(opts.port) : DEFAULT_PORT;
    child = spawnFn(python(), [...front(), 'serve', '--port', String(wanted)], {cwd: root(), windowsHide: true, stdio: 'ignore', env: withKey({...baseEnv(), ...relayEnv()}, true)});   // 它起的台子要认得窗口留下的回执：用户在窗口里改的设置，不当成别的程序改的放回去
    const mine = child;
    mine.on('exit', () => { if (child === mine) child = null; });
    mine.on('error', () => { if (child === mine) child = null; });
    const end = Date.now() + 20000;
    for (;;) {
      await new Promise(r => setTimeout(r, 300));
      if (refused()) { await terminate(mine); if (child === mine) child = null; fail(EXITING); }
      if (!child) throw Error('远控服务没起来，端口 ' + wanted + ' 可能被占用了。');
      const s = await run(['status']);
      if (s.running) return status();
      if (Date.now() > end) throw Error('远控服务启动超时。');
    }
  }

  async function stopNow() {
    const mine = child;
    const stopped = await terminate(mine);
    if (child === mine) child = null;
    return {...await status(), stopped};
  }

  function startServe(opts) {
    if (refused()) return Promise.reject(Error(EXITING));
    return serial(() => startNow(opts));
  }
  const stopServe = () => serial(stopNow);

  const optInFile = () => stateDir() && path.join(stateDir(), OPT_IN);
  function optedIn() { try { return JSON.parse(fsMod.readFileSync(optInFile(), 'utf8')).on === true; } catch { return false; } }
  // 「打开小薇就允许手机连」开关：不带参数是读，带 true / false 是改；只管以后打开软件时开不开，这次开着的服务不动
  function phoneAuto(args) {
    if (!args.length) return {ok: true, on: optedIn()};
    if (typeof args[0] !== 'boolean') fail('参数不对。');
    const f = optInFile(); if (!f) fail('这一步没做成，再点一次。');
    if (args[0]) fsMod.writeFileSync(f, JSON.stringify({on: true})); else fsMod.rmSync(f, {force: true});
    return {ok: true, on: optedIn()};
  }

  // 「用手机看」一键：远控服务、口令、Tailscale 通道缺哪样开哪样，都好了就出配对二维码。回 {state, …}：
  //   ready（url、qr、expiresAt）/ missing 没装 Tailscale / login 没登录 / stopped 没开或没联网 / serve 通道开不起来（link：Tailscale 给的去开 HTTPS 的页面）/ unread 读不到状态
  // 不认识的失败只带原文最后一行（detail），页面折起来放；口令已有就不换（换了别的手机会被登出）
  async function phone(renew) {
    if (refused()) fail(EXITING);
    let s = await status();
    if (renew && (!s.running || !s.authEnabled || !s.tailscale?.running)) return {state:'stopped'};
    if (!s.running) s = await startNow();
    if (!s.authEnabled) {
      const made = await exec('passcode-rotate');
      if (!made.ok || !made.passcode) fail(made.error || '无法确认口令已保存，请稍后再试。');
    }
    let ts = s.tailscale || {};
    if (!ts.running) {
      if (ts.reason === 'serve') return {state:'serve', detail: ts.error || ''};
      if (ts.reason === 'missing' || ts.installed === false) return {state: 'missing'};
      if (ts.reason === 'login' || ts.reason === 'stopped' || ts.reason === 'unread') return {state: ts.reason, detail: ts.error || ''};
      const got = await exec('tailscale', 'start');
      if (!got.ok || !got.tailscale || !got.tailscale.running) return {state: 'serve', detail: got.error || (got.tailscale && got.tailscale.error) || '', link: got.link || ''};
      ts = got.tailscale;
    }
    if (!ts.url) return {state:'serve', detail: ts.error || ''};
    const pair = await handle('pair', [ts.url]);
    if (!pair.ok || !pair.url) fail('二维码没生成成，再点一次。');
    return {state: 'ready', url: ts.url, qr: pair.qr, svg: pair.svg || '', expiresAt: pair.expiresAt || null, nodeName: s.nodeName || s.nodeId || ''};
  }

  // 打开软件时：作者打开了「打开小薇就允许手机连」的，悄悄把远控服务开好（Tailscale 通道的设置在 Tailscale 里一直留着，服务起来手机就能连）；自查窗口不开
  function autoStart() { if (!optedIn()) return Promise.resolve(false); return startServe().then(() => true, e => { console.error(e); return false; }); }

  async function handle(op, args) {
    if (op === 'status') return status();
    // 用户的关停排在正在准备的连接之后，旧任务不能在关停后又开启。续期只检查状态和换码。
    if (op === 'phone' && args?.[0] === 'renew') return serial(() => phone(true));
    if (op === 'phone') return phoneJob || (phoneJob = serial(() => phone(false)).finally(() => { phoneJob = null; }));
    if (op === 'tailscale' && args[0] === 'stop') return serial(() => exec(op, ...args));
    if (op === 'phone-auto') return phoneAuto(args);
    if (op === 'serve-start') return startServe(args[0]);
    if (op === 'serve-stop') return stopServe();
    if (op === 'pair') {
      const got = await exec('pair', args[0]);
      if (!got.ok || !got.url) return got;
      const code = await exec('qr', got.url);
      return {...got, svg: code.svg, qr: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(code.svg || '')};
    }
    if (op === 'qr') {
      const got = await exec('qr', args[0]);
      return {...got, qr: 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(got.svg || '')};
    }
    if (!OPS[op]) fail('软件出了问题，这一步没做成。');
    return exec(op, ...args);
  }

  // 关软件时：先挡住新的启动，等排着的启动和关闭做完（启动会自己放弃），再要求服务退出（它会收掉 cloudflared），
  // 有界等待它退出；等不到就按进程树强杀，直到确认我们自己起的那个进程没有留下
  async function shutdown() {
    closing = true;
    try { await tail; } catch { /* 忽略 */ }
    await serial(async () => {
      const mine = child;
      if (!mine) return;
      await terminate(mine);
      child = null;
    });
  }

  return {run, handle, shutdown, get child() { return child; }, get closing() { return closing; }, status, startServe, stopServe, autoStart, optedIn};
}

let current = null;
// 窗口转交（window-relay.cjs）的地址和口令：只放进起服务进程（serve）的那一份环境，别的命令行用不到它。main.cjs 开好转交以后交进来
let relayEnv = () => ({});
function serveEnv(fn) { relayEnv = typeof fn === 'function' ? () => { try { return fn() || {}; } catch { return {}; } } : () => ({}); }

function register({ipcMain, app, rootDir, getPython, isTrusted, env, isClosing, checking}) {
  current = create({app, rootDir, getPython, env, isClosing});
  if (!checking) setTimeout(() => { current.autoStart(); }, 4000);   // 窗口先出来，再在后台开远控
  const trusted = event => { if (isTrusted && !isTrusted(event)) fail('这个窗口不能操作远控。'); };
  for (const op of PRELOAD_METHODS) {
    ipcMain.handle(PREFIX + op, (event, ...args) => { trusted(event); return current.handle(op, args); });
  }
  return current;
}

async function shutdown() { if (current) await current.shutdown(); }

module.exports = {register, shutdown, create, serveEnv, PRELOAD_METHODS, PRELOAD_LINE, PREFIX, OPS, plain};
