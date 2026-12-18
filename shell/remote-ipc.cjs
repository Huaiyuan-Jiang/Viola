// 「手机与远控」设置页用的 IPC，通道名都以 creator:remote: 开头。
// 背后是 Python 的 remote 包（python -B -m remote ...）：这里只负责启动或关掉本机的远控服务、转发它的命令行、把结果交给页面。
// 口令、对端电脑的令牌、二维码里的配对链接只在要显示或要提交的那一刻经过这里，不写日志，也不放在命令行参数里（都走标准输入）。
// 接线：main.cjs 里 require('./remote-ipc.cjs').register({ipcMain, app, rootDir, getPython, isClosing})，退出时调 shutdown()；
// preload.cjs 里加一行 remote:(op,...a)=>ipcRenderer.invoke('creator:remote:'+String(op||''),...a)，op 取 PRELOAD_METHODS 里的名字。
// 启动和关闭排成一条队（同一时刻只做一件）；一旦开始退出，新的启动一律拒绝，正在排队或正在等的启动也会尽快放弃。
const path = require('node:path');
const {spawn} = require('node:child_process');

const PREFIX = 'creator:remote:';
const PRELOAD_METHODS = ['status', 'serve-start', 'serve-stop', 'passcode', 'passcode-rotate', 'pair', 'qr', 'tailscale', 'cloudflare',
  'peer-list', 'peer-add', 'peer-remove', 'peer-test', 'rename'];
const PRELOAD_LINE = "remote:(op,...a)=>ipcRenderer.invoke('creator:remote:'+String(op||''),...a),";
const DEFAULT_PORT = 18443;
const TIMEOUT = {status: 45000, 'peer-add': 40000, 'peer-test': 20000, cloudflare: 90000, tailscale: 60000};
const STOP_WAIT_MS = 8000;      // 请它自己退出之后，最多等这么久
const KILL_WAIT_MS = 3000;      // 强杀之后，最多等这么久确认它真的没了
const EXITING = '软件正在退出，不再启动远控服务。';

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

// 按进程树强杀：Windows 用 taskkill /T /F（连它的子进程，比如 cloudflared 一起收掉），别的系统直接 SIGKILL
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
    } else { try { proc.kill('SIGKILL'); } catch { /* 已经结束 */ } resolve(); }
  });
}

function create({app, rootDir, getPython, env, isClosing, spawnFn = spawn, killTree = defaultKillTree, stopWaitMs = STOP_WAIT_MS, killWaitMs = KILL_WAIT_MS} = {}) {
  let child = null, closing = false, tail = Promise.resolve();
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
    if (now.running) return status();
    if (child && child.exitCode === null) return status();
    if (refused()) fail(EXITING);
    const wanted = opts && opts.port != null ? port(opts.port) : DEFAULT_PORT;
    child = spawnFn(python(), [...front(), 'serve', '--port', String(wanted)], {cwd: root(), windowsHide: true, stdio: 'ignore', env: baseEnv()});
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

  async function handle(op, args) {
    if (op === 'status') return status();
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

  return {run, handle, shutdown, get child() { return child; }, get closing() { return closing; }, status, startServe, stopServe};
}

let current = null;

function register({ipcMain, app, rootDir, getPython, isTrusted, env, isClosing}) {
  current = create({app, rootDir, getPython, env, isClosing});
  const trusted = event => { if (isTrusted && !isTrusted(event)) fail('这个窗口不能操作远控。'); };
  for (const op of PRELOAD_METHODS) {
    ipcMain.handle(PREFIX + op, (event, ...args) => { trusted(event); return current.handle(op, args); });
  }
  return current;
}

async function shutdown() { if (current) await current.shutdown(); }

module.exports = {register, shutdown, create, PRELOAD_METHODS, PRELOAD_LINE, PREFIX, OPS, plain};
