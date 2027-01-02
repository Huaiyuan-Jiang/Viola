'use strict';
// 第一次打开时的引导：页面经 preload 的 creator.onboard(op, payload) 调到这里，
// 后台的下载进度、登录好了、网断了又通了经 creator:onboard-event 推回发起的那个窗口。
// 认程序、试 Key、存 Key、配团队都交给 Python（shell/onboard_host.py，每个请求起一次，和 routes-ipc 一个写法）；
// 下载安装一个程序起一个 shell/onboard_install.py，一次只装一个，其余排队。
// 安全：只认主窗口；只放行约定里那几个操作；参数只收约定里的字段；Key 只经标准输入交给 Python，不进日志、事件、报错；
// 打开网址只开后端清单里的 https 地址，页面传来的网址一概不用。
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {withKey} = require('./user_wrote.cjs');
const { resolvePython } = require('./python-bin.cjs');
const https = require('node:https');

const OPS = ['status', 'mark', 'look', 'scan', 'install', 'cancel-install', 'key', 'home-key', 'login', 'open', 'check', 'apply', 'own-key', 'pick', 'where', 'probe', 'try-free', 'custom'];
const FIELDS = {
  'home-key': ['key'], status: [], mark: ['state'], look: ['look'], scan: ['look', 'also', 'all'], install: ['program', 'look'], 'cancel-install': ['program'],
  key: ['provider', 'billing', 'key', 'unverified'], login: ['program'], open: ['provider', 'billing', 'program'],
  check: ['provider', 'billing'], apply: ['providers', 'billings', 'route'], 'own-key': ['program', 'model'], pick: ['program'], where: [], probe: ['program'], 'try-free': ['model'],
  custom: ['base_url', 'key', 'model'],   // 新界面「其他」：自己填的接口地址、API Key、模型名，交 Python 试通了才存（Key 只经标准输入）
};
const INSTALLABLE = { opencode: 'OpenCode', codebuddy: 'CodeBuddy Code', dsh: 'DeepSeek Harness', mcode: 'MiniMax Code', ffmpeg: '视频处理工具 ffmpeg', asr: '本地转写工具' };
const LOGIN = { mcode: ['minimaxi.com', 'minimax.cn', 'minimax.chat', 'minimaxi.chat'] };
const ID = /^[a-z][a-z0-9-]{0,31}$/;
const FAIL = '这一步没做成，再试一次。';
const WAITS = { look: 20_000, scan: 90_000, find: 60_000, key: 60_000, check: 60_000, apply: 90_000, url: 20_000, 'own-key': 30_000, remember: 40_000, where: 20_000, probe: 90_000, 'try-free': 150_000, custom: 120_000 };
const RECORD = '找程序记录.json';   // shell/program_finder.py 的 RECORD：上一遍认程序时找到什么、在哪找过
const STATE_FILE = 'onboard.json';
const APP = '小薇';   // 和 core/bases/base.py 的 USER_DIR_NAME、shell/onboard_programs.py 的 APP 同一个名字

// 软件自己代装的程序放在哪：和 shell/onboard_programs.py 的 programs_dir 同一个算法（shell/tests 两边对过）
function programsDir(env = process.env) {
  if (env.CREATOR_PROGRAMS_DIR) return env.CREATOR_PROGRAMS_DIR;
  const os = require('node:os');
  let base = env.LOCALAPPDATA;
  if (!base) {
    base = process.platform === 'win32' ? path.join(os.homedir(), 'AppData', 'Local')
      : process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support')
      : (env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share'));
  }
  return path.join(base, APP, 'programs');
}
const PATH_DIRS = ['opencode', 'codebuddy', 'dsh', 'mcode', 'ffmpeg'];
// 启动时调一次：把代装的几个文件夹追加在这个进程 PATH 的最后（只改软件自己的进程，不改用户的 PATH）。
// 桥接、核心、底座都从这里继承，shutil.which 就能找到；用户自己装的排在前面，先用用户自己的。
// 核心的用户目录（core/bases/base.py 的 user_dir、shell/program_finder.py 的 user_dir 同一个算法）：找程序的两份记录放这里，成员改不了
function coreUserDir(env = process.env) {
  if (env.CREATOR_USER_DIR) return env.CREATOR_USER_DIR;
  const os = require('node:os');
  const base = env.APPDATA || (process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config')));
  return path.join(base, APP);
}
// 上一遍认程序时在别处找到的 AI 程序所在的文件夹（npm、Scoop、开始菜单的快捷方式指向的……，program_finder.record 的 dirs）：
// 排在软件代装的那几个后面，不顶掉软件自带的。ffmpeg、Node.js 这些工具不在里面。只收绝对路径、还在的文件夹，读不出来就没有
// 在项目文件夹里面（往上哪一层有 .creator/project.json）：成员能写的地方，不进软件的 PATH
function inProject(dir) {
  let at = path.resolve(dir);
  for (let i = 0; i < 64; i++) {
    try { if (fs.statSync(path.join(at, '.creator', 'project.json')).isFile()) return true; } catch {}
    const up = path.dirname(at); if (up === at) return false; at = up;
  }
  return false;
}
// 带窗口的桌面软件（PE 头的子系统是 GUI）或者读不了的 .exe（商店应用的别名）：core/bases/base.py 的 windowed 同一个算法，只读文件头，不起它
function windowed(file) {
  let fd = null;
  try { if (!fs.statSync(file).isFile()) return false; } catch { return false; }
  try {
    fd = fs.openSync(file, 'r');
    const head = Buffer.alloc(64);
    if (fs.readSync(fd, head, 0, 64, 0) < 64 || head[0] !== 0x4d || head[1] !== 0x5a) return false;
    const at = head.readUInt32LE(0x3c); if (at > (1 << 20)) return false;
    const pe = Buffer.alloc(94);
    if (fs.readSync(fd, pe, 0, 94, at) < 94 || pe.toString('latin1', 0, 4) !== 'PE\0\0') return false;
    return pe.readUInt16LE(24 + 68) === 2;
  } catch { return true; } finally { if (fd !== null) try { fs.closeSync(fd); } catch {} }
}
// 文件夹里有和 AI 程序同名的桌面软件：不进软件的 PATH（program_finder.has_windowed 同一个算法）
const AI_NAMES = ['agy', 'cbc', 'claude', 'codebuddy', 'codex', 'dsh', 'mcode', 'opencode'];
function hasWindowed(dir) { return process.platform === 'win32' && AI_NAMES.some(n => windowed(path.join(dir, n + '.exe'))); }
function foundDirs(env = process.env) {
  try {
    const r = JSON.parse(fs.readFileSync(path.join(coreUserDir(env), RECORD), 'utf8').replace(/^\uFEFF/, ''));
    const isDir = d => { try { return fs.statSync(d).isDirectory(); } catch { return false; } };   // 删掉了的、被改成文件的不加
    return Array.isArray(r && r.dirs) ? r.dirs.filter(d => typeof d === 'string' && path.isAbsolute(d) && isDir(d) && !inProject(d) && !hasWindowed(d)) : [];
  } catch { return []; }
}
// 启动时、每次认完程序、装好一个以后调：代装的文件夹、再是别处找到的 AI 程序的文件夹，追加在 PATH 最后，已经有的不重复加（shell/onboard_programs.py 的 path_dirs 同一个算法）
function extendPath(env = process.env) {
  const root = programsDir(env), key = Object.keys(env).find(k => k.toUpperCase() === 'PATH') || 'PATH';
  const have = String(env[key] || '').split(path.delimiter).filter(Boolean);
  const seen = new Set(have.map(p => path.resolve(p).toLowerCase()));
  const add = [];
  for (const p of [...PATH_DIRS.map(d => path.join(root, d)), ...foundDirs(env)]) {
    const k = path.resolve(p).toLowerCase();
    if (!seen.has(k)) { seen.add(k); add.push(p); }
  }
  env[key] = [...have, ...add].join(path.delimiter);
  return add;
}

// 这台电脑上所有找得到的 ffmpeg，给导出挨个试显卡编码用：先照进程 PATH 从前到后（用户自己的 PATH、再是软件代装的文件夹；
// 别处找到的 AI 程序文件夹排在最后，里面不会有 ffmpeg），再是找程序那一套在 PATH 以外找到的那一份（核心用户目录 找程序记录.json 里 ffmpeg 那一行）
// 软件代装的 programs/ffmpeg 那一份永远排最后。回 [{path, from: 'path' | 'found' | 'own'}]，同一个文件只列一次，只看文件在不在，不起它
function ffmpegCopies(env = process.env, name = process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg') {
  const key = Object.keys(env).find(k => k.toUpperCase() === 'PATH') || 'PATH';
  const own = path.join(programsDir(env), 'ffmpeg', name), seen = new Set(), out = [];
  const isFile = p => { try { return fs.statSync(p).isFile(); } catch { return false; } };
  const add = (p, from) => { const k = path.resolve(p).toLowerCase(); if (seen.has(k) || !isFile(p)) return; seen.add(k); out.push({ path: p, from }); };
  seen.add(path.resolve(own).toLowerCase());   // 自带的那份最后单独加
  for (const dir of String(env[key] || '').split(path.delimiter).filter(Boolean)) add(path.join(dir.replace(/^"|"$/g, ''), name), 'path');
  try {
    const r = JSON.parse(fs.readFileSync(path.join(coreUserDir(env), RECORD), 'utf8').replace(/^\uFEFF/, ''));
    const stem = name.replace(/\.exe$/i, ''), row = r && r.programs && r.programs[stem];
    if (row && typeof row.path === 'string' && path.isAbsolute(row.path) && (process.platform !== 'win32' || /\.exe$/i.test(row.path))) add(row.path, 'found');
  } catch { /* 没有记录就不列这一份 */ }
  if (isFile(own)) out.push({ path: own, from: 'own' });
  return out;
}

// 用户答没答过「看不看电脑上已装的 AI」：true、false，没答过、写坏了的是 null，再问一次；再答之前核心都当不同意（core/bases/consent.py 的 answer）。记在核心用户目录（shell/onboard_programs.py 的 remember_look 写），两套界面同一份
const LOOKED = '看已装的AI.json';
// 0.1.17 和以前的版本没问就写过 {"look": true}（没有 asked）：不算答过，只说一声 unasked，旧界面里真答过「看」的由 ui/onboard.js 认
function readLook(env = process.env) {
  try {
    const v = JSON.parse(fs.readFileSync(path.join(coreUserDir(env), LOOKED), 'utf8').replace(/^\uFEFF/, ''));
    if (!v || typeof v !== 'object') return null;
    if (v.look === true) return v.asked === 1 ? true : Object.keys(v).length === 1 ? 'unasked' : null;
    return v.look === false ? false : null;
  } catch { return null; }
}
// 起「查额度」那个进程的环境：只带它用得着的几个（plugins/usage/env.json），别家的 Key 一开始就不进那个进程，值都不取；DeepSeek 那一把也只说有没有
// （CREATOR_ENV_KEY），那个进程核过让读、又真用得着时才回 need-key，再起一次才带上（allow，见 shell/usage_host.py）
const ENV_KEY = 'DEEPSEEK_API_KEY';
function usageEnv(allow = false, env = process.env) {
  const keep = new Set(require('../plugins/usage/env.json').keep), out = {}; let has = false;
  for (const k of Object.keys(env)) {
    const name = k.toUpperCase();
    if (name === ENV_KEY) { has = true; if (allow) out[k] = env[k]; } else if (keep.has(name)) out[k] = env[k];
  }
  return Object.assign(out, { PYTHONIOENCODING: 'utf-8', PYTHONDONTWRITEBYTECODE: '1', CREATOR_ENV_KEY: has && !allow ? '1' : '' });
}
function readState(userData) {
  try {
    const v = JSON.parse(fs.readFileSync(path.join(userData, STATE_FILE), 'utf8').replace(/^﻿/, ''));
    return ['new', 'skipped', 'done'].includes(v && v.state) ? v.state : 'new';
  } catch { return 'new'; }
}
function writeState(userData, state) {
  fs.mkdirSync(userData, { recursive: true });
  const file = path.join(userData, STATE_FILE), tmp = file + '.' + process.pid + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify({ state }), 'utf8');
  fs.renameSync(tmp, file);
}

// 会写核心用户目录里只有用户能改的文件的请求（默认一组、程序位置、找程序记录、允许的线路）：带窗口回执的钥匙，和 onboard_host.py 的 WRITES 一致
const KEYED_OPS = ['home-key', 'look', 'apply', 'remember', 'own-key', 'scan', 'find', 'probe'];
// 起一次 shell/onboard_host.py：请求从标准输入进（Key 在里面，不上命令行），回一行 JSON
function pythonRequest(root, python, op, payload, wait) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-B', '-m', 'shell.onboard_host'], {   // apply 写默认一组（只有用户能改）：带窗口回执的钥匙（见 user_wrote.cjs）
      cwd: root, env: (KEYED_OPS.includes(op) ? withKey : e => e)({ ...process.env, PYTHONIOENCODING: 'utf-8' }), windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
    });
    let output = '', over = false;
    const end = (fn, v) => { if (over) return; over = true; clearTimeout(timer); fn(v); };
    const timer = setTimeout(() => { try { child.kill(); } catch {} end(reject, Error(FAIL)); }, wait);
    child.on('error', () => end(reject, Error(FAIL)));
    child.stdin.on('error', () => {});
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => { output += chunk; if (output.length > 2_000_000) { try { child.kill(); } catch {} end(reject, Error(FAIL)); } });
    child.on('close', code => {
      if (code !== 0) return end(reject, Error(FAIL));
      try {
        const r = JSON.parse(output);
        if (r.ok === true) return end(resolve, r.value);
        return end(reject, Error(typeof r.error === 'string' && /[一-鿿]/.test(r.error) ? r.error : FAIL));
      } catch { return end(reject, Error(FAIL)); }
    });
    child.stdin.end(JSON.stringify({ op, payload }), 'utf8');
  });
}

// 一行一个 JSON 的子进程（安装、登录）
function lines(child, onLine) {
  let buf = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    buf += chunk;
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
      if (!line) continue;
      try { onLine(JSON.parse(line)); } catch { /* 不是 JSON 的一行不管 */ }
    }
  });
}

// 连得上网吗：两处国内常用地址有一处回了就算
function headOnline(wait = 4000) {
  const one = url => new Promise(resolve => {
    const req = https.request(url, { method: 'HEAD', timeout: wait }, res => { res.resume(); resolve(true); });
    req.on('timeout', () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
    req.end();
  });
  return Promise.all(['https://registry.npmmirror.com/', 'https://www.baidu.com/'].map(one)).then(r => r.some(Boolean));
}

// PATH 上找得到这个程序吗（只看文件在不在，不起它）
function onPath(name, env = process.env) {
  const key = Object.keys(env).find(k => k.toUpperCase() === 'PATH') || 'PATH';
  return String(env[key] || '').split(path.delimiter).filter(Boolean).some(dir => {
    try { return fs.statSync(path.join(dir.replace(/^"|"$/g, ''), name)).isFile(); } catch { return false; }
  });
}

function hostAllowed(url, domains) {
  try {
    const u = new URL(url);
    if (u.protocol !== 'https:') return false;
    const host = u.hostname.toLowerCase();
    return domains.some(d => host === d || host.endsWith('.' + d));
  } catch { return false; }
}

function register({ ipcMain, isTrusted, userData, root = path.join(__dirname, '..'), python = resolvePython(),
                    openExternal, checking = false, request = pythonRequest, spawnPython = null, online = headOnline, onInstalled = null,
                    pollMs = 5000, choose = null }) {
  if (!path.isAbsolute(userData) || typeof isTrusted !== 'function') throw Error(FAIL);
  const run = spawnPython || ((args) => spawn(python, ['-B', '-m', ...args], {   // 安装要记下装在哪（只有用户能改的文件）：带窗口回执的钥匙
    cwd: root, env: (args[0] === 'shell.onboard_install' ? withKey : e => e)({ ...process.env, PYTHONIOENCODING: 'utf-8' }), windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
  }));
  const jobs = new Map();          // 程序编号 -> {stage, child, sender}
  const queue = [];                // 排队等装的程序编号
  const failed = new Set();        // 这次打开软件以后装不上的（scan 时交给核心的 pick 找退路）
  const logins = new Map();        // 程序编号 -> 登录子进程
  const finding = new Map();       // 程序编号 -> {cancelled}：开装前正在问 Python 这个程序装没装
  let current = null, pollTimer = null, lastOnline = null, closed = false;

  const send = (sender, event) => { require('./tally.cjs').linking(event); try { if (sender && !sender.isDestroyed()) sender.send('creator:onboard-event', event); } catch {} };
  const installEvent = (program, fields) => ({ type: 'install', program, title: INSTALLABLE[program], ...fields });

  function setOnline(sender, value) {
    if (lastOnline === value) return;
    lastOnline = value;
    send(sender, { type: 'online', online: value });
  }
  // 有因为断网停下的安装时，每隔几秒看一眼网通了没有；通了发 online:true，页面会把停下的重新装
  function watchOnline(sender) {
    if (pollTimer || closed) return;
    pollTimer = setInterval(() => {
      online().then(up => {
        if (!up) return setOnline(sender, false);
        clearInterval(pollTimer); pollTimer = null;
        setOnline(sender, true);
      }).catch(() => {});
    }, pollMs);
    if (pollTimer.unref) pollTimer.unref();
  }

  function next() {
    if (current || closed) return;
    const program = queue.shift();
    if (!program) return;
    const job = jobs.get(program);
    current = program;
    let child;
    try { child = run(['shell.onboard_install', program]); } catch { child = null; }
    if (!child) { finish(program, { stage: 'failed', code: 'unknown', why: '' }); return; }
    job.child = child;
    job.stage = 'download';
    child.stdin.on('error', () => {});
    lines(child, e => {
      if (!e || typeof e.stage !== 'string') return;
      if (e.stage === 'download') send(job.sender, installEvent(program, { stage: 'download', received: Number(e.received) || 0, total: Number(e.total) || null }));
      else if (e.stage === 'install') send(job.sender, installEvent(program, { stage: 'install' }));
      else if (e.stage === 'done' || e.stage === 'failed') job.result = e;
    });
    child.on('error', () => {});
    child.on('close', () => {
      const r = job.result || { stage: 'failed', code: job.cancelled ? 'cancelled' : 'unknown', why: '' };
      finish(program, r.stage === 'done' ? { stage: 'done' } : { stage: 'failed', code: job.cancelled ? 'cancelled' : String(r.code || 'unknown'), why: typeof r.why === 'string' ? r.why : '' });
    });
  }
  function finish(program, fields) {
    const job = jobs.get(program);
    if (current === program) current = null;
    jobs.delete(program);
    if (job && job.again && fields.code === 'cancelled') {   // 叫停以后、还在收拾时用户又选回来：收拾完重新排队装，不报「已经停下了」
      jobs.set(program, { stage: 'queued', sender: job.sender });
      queue.push(program);
      send(job.sender, installEvent(program, { stage: 'queued' }));
      next();
      return;
    }
    if (fields.stage === 'done') { failed.delete(program); if (onInstalled) Promise.resolve().then(() => onInstalled(program)).catch(() => {}); }
    else if (fields.code !== 'cancelled') failed.add(program);
    if (job) {
      if (fields.code === 'offline') { setOnline(job.sender, false); watchOnline(job.sender); }
      send(job.sender, installEvent(program, fields));
    }
    next();
  }

  // look：页面上写明了「先看看电脑里有没有」、用户点了才装的（新界面）
  async function install(sender, program, look) {
    if (!Object.hasOwn(INSTALLABLE, program)) throw Error('软件还不会自己装这个程序，去它的官网下载。');
    const job = jobs.get(program);
    if (job) {   // 同一个程序重复调不另起一份；刚叫停还在收拾的，收拾完接着重装
      job.sender = sender;
      if (job.cancelled) job.again = true;
      return { started: true };
    }
    // 取消查找后立刻重试也要拿到 already 或失败。已安装时没有后续进度事件。
    if (finding.has(program)) { finding.get(program).cancelled = false; return finding.get(program).result; }
    const asking = { cancelled: false };
    finding.set(program, asking);
    asking.result = findAndInstall(sender, program, asking, look);
    return asking.result;
  }

  async function findAndInstall(sender, program, asking, look) {
    let found;
    try { found = await request(root, python, 'find', look ? { program, look: true } : { program }, WAITS.find); } finally { finding.delete(program); }
    if (asking.cancelled) return { started: false };   // 问装没装的这一会儿里用户已经不要了：不装
    if (found && found.installed) {   // 在用户电脑上找到了：不下载；where 是它所在的文件夹（Python 那边把用户目录换成 ~），页面写「在你电脑上找到了」
      failed.delete(program); extendPath(process.env);
      return Object.assign({ ok: true, already: true }, typeof found.where === 'string' && found.where.length <= 400 ? { where: found.where } : {});
    }
    if (checking) throw Error('自查时不下载程序。');
    if (jobs.has(program)) return { started: true };
    jobs.set(program, { stage: 'queued', sender });
    queue.push(program);
    send(sender, installEvent(program, { stage: 'queued' }));
    next();
    return { started: true };
  }
  // 软件自己要用的工具（处理视频的 ffmpeg、ffprobe）：电脑上没有就在后台装，用户不用做什么；进度和结果照样发给窗口。
  // 只看软件进程的 PATH：别处找到的 ffmpeg 不顶掉软件自带的那份，找程序那一套只把它记下来给设置看
  const ffBin = process.platform === 'win32' ? 'ffmpeg.exe' : 'ffmpeg';
  const fpBin = process.platform === 'win32' ? 'ffprobe.exe' : 'ffprobe';
  function ensureTools(sender, find = onPath) {
    if (checking || closed || jobs.has('ffmpeg') || (find(ffBin) && find(fpBin))) return false;
    jobs.set('ffmpeg', { stage: 'queued', sender });
    queue.push('ffmpeg');
    send(sender, installEvent('ffmpeg', { stage: 'queued' }));
    next();
    return true;
  }
  // 不管电脑上有没有别的 ffmpeg，装软件自带的那一份到 programs/ffmpeg（用户那份不带显卡编码时，「检测显卡」要有一份能试的）。
  // 不问 Python 找。回 {queued:true}（排上了，进度照样发 install 事件）、{already:true}（自带的 ffmpeg 和 ffprobe 都在）、{busy:true}（已经在装）、
  // {checking:true}（自查时不下载）
  function installOwnFfmpeg(sender) {
    if (checking) return { checking: true };
    if (jobs.has('ffmpeg')) { jobs.get('ffmpeg').sender = sender; return { busy: true }; }
    const own = path.join(programsDir(), 'ffmpeg');
    if ([ffBin, fpBin].every(n => { try { return fs.statSync(path.join(own, n)).isFile(); } catch { return false; } })) return { already: true };
    if (closed) return { checking: true };
    jobs.set('ffmpeg', { stage: 'queued', sender });
    queue.push('ffmpeg');
    send(sender, installEvent('ffmpeg', { stage: 'queued' }));
    next();
    return { queued: true };
  }
  // 用户自己指程序在哪：系统的选文件窗口（Windows 认 exe/cmd/bat，Linux/macOS 放开无扩展名可执行文件），选了交给 Python 核对、记住；取消了回 {cancelled:true}
  async function pick(sender, program) {
    let chosen = null, win;
    try { win = require('electron').BrowserWindow.fromWebContents(sender) || undefined; } catch { win = undefined; }
    const ask = choose || ((w, o) => require('electron').dialog.showOpenDialog(w, o));
    try {
      const filters = process.platform === 'win32'
        ? [{ name: 'Programs', extensions: ['exe', 'cmd', 'bat'] }]
        : [{ name: 'All Files', extensions: ['*'] }];
      const r = await ask(win, { properties: ['openFile'], filters });
      chosen = r && !r.canceled && Array.isArray(r.filePaths) && typeof r.filePaths[0] === 'string' ? r.filePaths[0] : null;
    } catch { chosen = null; }
    if (!chosen) return { cancelled: true };
    const r = await request(root, python, 'remember', { program, path: chosen }, WAITS.remember);
    if (r && r.ok) extendPath(process.env);
    return r;
  }
  function cancel(program) {
    if (finding.has(program)) { finding.get(program).cancelled = true; return { ok: true }; }   // 还在问装没装：问完就不装了
    const job = jobs.get(program);
    if (!job) return { ok: true };
    job.cancelled = true;
    job.again = false;
    const at = queue.indexOf(program);
    if (at >= 0) { queue.splice(at, 1); finish(program, { stage: 'failed', code: 'cancelled', why: '' }); return { ok: true }; }
    if (job.child) {
      try { job.child.stdin.write('cancel\n'); } catch {}
      const child = job.child;   // 半分钟还没停：按它自己的进程号结束（它和它起的 npm、node 绑在一起，会一起结束）
      const t = setTimeout(() => { if (child.exitCode === null && child.signalCode === null) { try { child.kill(); } catch {} } }, 30_000);
      if (t.unref) t.unref();
    }
    return { ok: true };
  }

  function login(sender, program) {
    if (!Object.hasOwn(LOGIN, program)) throw Error('这个程序没法在这里登录。');
    if (checking) throw Error('自查时不登录。');
    const old = logins.get(program);
    if (old && old.exitCode === null) { try { old.kill(); } catch {} }
    const child = run(['shell.onboard_host', 'login', program]);
    logins.set(program, child);
    child.stdin.on('error', () => {});
    function finish(signedIn) {
      if (logins.get(program) !== child) return;
      logins.delete(program);
      send(sender, { type: 'login', program, signedIn });
    }
    child.on('error', () => finish(false));
    lines(child, e => {
      if (logins.get(program) !== child) return;
      if (e && typeof e.url === 'string' && e.opened !== true && hostAllowed(e.url, LOGIN[program]) && typeof openExternal === 'function') {
        Promise.resolve(openExternal(e.url)).catch(() => {});
      } else if (e && e.done === true) {
        finish(e.signedIn === true);
      }
    });
    child.on('close', () => finish(false));
    return { started: true };
  }

  async function open(payload) {
    const ask = payload.program !== undefined ? { program: payload.program } : { provider: payload.provider, billing: payload.billing };
    const url = await request(root, python, 'url', ask, WAITS.url);
    if (typeof url !== 'string' || !/^https:\/\//.test(url) || typeof openExternal !== 'function') throw Error('打不开这个网页。');
    try { new URL(url); } catch { throw Error('打不开这个网页。'); }
    await openExternal(url);
    return { ok: true };
  }

  let nextHomeModel = null;
  function valid(op, p) {
    if (!p || typeof p !== 'object' || Array.isArray(p)) return false;
    if (Object.keys(p).some(k => !FIELDS[op].includes(k))) return false;
    if (Buffer.byteLength(JSON.stringify(p)) > 8_000) return false;
    for (const k of ['program', 'provider']) if (k in p && !(typeof p[k] === 'string' && ID.test(p[k]))) return false;
    if ('billing' in p && !['plan', 'metered'].includes(p.billing)) return false;
    if (op === 'mark' && !['skipped', 'done'].includes(p.state)) return false;
    if (op === 'scan' && 'look' in p && p.look !== false) return false;
    if (op === 'look' && typeof p.look !== 'boolean') return false;
    if (op === 'install' && 'look' in p && p.look !== true) return false;
    if (op === 'scan' && 'all' in p && p.all !== true) return false;
    if (op === 'scan' && 'also' in p && !(Array.isArray(p.also) && p.also.length <= 4 && p.also.every(x => ['claude', 'codex', 'agy', 'gemini'].includes(x)))) return false;
    if (op === 'home-key' && !(typeof p.key === 'string' && p.key.length > 0 && p.key.length <= 4096)) return false;
    if (op === 'key' && (typeof p.key !== 'string' || p.key.length > 4096 || typeof p.provider !== 'string' || typeof p.billing !== 'string' || ('unverified' in p && typeof p.unverified !== 'boolean'))) return false;
    if (op === 'apply' && !(Array.isArray(p.providers) && p.providers.length && p.providers.length <= 16 && p.providers.every(x => typeof x === 'string' && ID.test(x)))) return false;
    if (op === 'apply' && 'billings' in p && !(p.billings && typeof p.billings === 'object' && !Array.isArray(p.billings) && Object.entries(p.billings).every(([k, v]) => ID.test(k) && ['plan', 'metered'].includes(v)))) return false;
    if (['install', 'cancel-install', 'login', 'own-key', 'pick'].includes(op) && typeof p.program !== 'string') return false;
    if (op === 'own-key' && 'model' in p && !(typeof p.model === 'string' && p.model.length <= 256)) return false;
    if (op === 'check' && typeof p.provider !== 'string') return false;
    if (op === 'apply' && 'route' in p && !(typeof p.route === 'string' && /^[0-9a-f]{32}$/.test(p.route))) return false;
    if (op === 'custom' && !(typeof p.base_url === 'string' && p.base_url.length > 0 && p.base_url.length <= 2048 && typeof p.key === 'string' && p.key.length > 0 && p.key.length <= 4096 &&
      (!('model' in p) || (typeof p.model === 'string' && p.model.length <= 128)))) return false;
    if (op === 'try-free' && 'model' in p && !(typeof p.model === 'string' && p.model.length > 0 && p.model.length <= 120)) return false;
    if (op === 'open' && !(typeof p.program === 'string' || typeof p.provider === 'string')) return false;
    return true;
  }

  ipcMain.handle('creator:onboard', async (event, op, payload) => {
    if (!isTrusted(event)) throw Error('请在软件的主窗口里接入 AI。');
    const p = payload === undefined || payload === null ? {} : payload;
    if (!OPS.includes(op) || !valid(op, p)) throw Error('引导操作有误。');
    if (op === 'apply') nextHomeModel = null;  // An explicit choice supersedes a pending one.
    switch (op) {
      case 'status': { const look = readLook(); return { state: readState(userData), checking: !!checking, look: look === 'unasked' ? null : look, ...(look === 'unasked' ? { unasked: true } : {}) }; }
      case 'mark': try { writeState(userData, p.state); return { ok: true }; } catch { throw Error('没记下来，再试一次。'); }
      case 'look': return request(root, python, 'look', p, WAITS.look);
      case 'scan': {
        // 找不找照用户记下的回答（op look）；also 是用户点了的那几张卡（Claude、ChatGPT、Gemini），只看这几个
        const r = await request(root, python, 'scan', Object.assign({ failed: [...failed] }, p.look === false ? { look: false } : {}, p.also ? { also: p.also } : {}, p.all === true ? { all: true } : {}), WAITS.scan);
        if (r && typeof r.online === 'boolean') lastOnline = r.online;
        extendPath(process.env);   // 认程序时在别处找到的，马上加进软件自己的 PATH，之后起的核心和底座都找得到
        return r;
      }
      case 'install': return install(event.sender, p.program, p.look === true);
      case 'cancel-install': return cancel(p.program);
      case 'home-key': {
        const saved = await request(root, python, op, p, WAITS.key);
        if (saved.ok) nextHomeModel = saved.next || null;
        return {ok: !!saved.ok, code: saved.code, next: !!saved.next};
      }
      case 'key': return request(root, python, 'key', p, WAITS.key);
      case 'login': return login(event.sender, p.program);
      case 'open': return open(p);
      case 'check': return request(root, python, 'check', p, WAITS.check);
      case 'apply': return request(root, python, 'apply', p, WAITS.apply);
      // 用户同意用程序自己设置里配的 API Key：后端记进允许的线路，Key 本身不经过这里
      case 'own-key': return request(root, python, 'own-key', p, WAITS['own-key']);
      // 软件找不到、用户自己指一次程序在哪：路径只从系统的选文件窗口来，页面传不进路径；Python 那边核对名字、起一次查版本才记下
      case 'pick': return pick(event.sender, p.program);
      // 设置里看「在哪找过」：上一遍认程序的记录
      case 'where': return request(root, python, 'where', {}, WAITS.where);
      // 「当场试一下」：已装的程序现在能不能用、差哪一步，只用不花钱的办法；program 不给时查全部找得到的
      case 'probe': return request(root, python, 'probe', p, WAITS.probe);
      // 当场试一下 OpenCode 自带的免费模型：probe 回 fix.kind 为 try-free 时页面调它
      case 'try-free': return request(root, python, 'try-free', p, WAITS['try-free']);
      // 新界面「其他」：试一次（列模型或发一句很短的话），试通了存进订阅库（Key 进凭据库），用 OpenCode 跑
      case 'custom': return request(root, python, 'custom', p, WAITS.custom);
    }
    throw Error('引导操作有误。');
  });

  // 退出软件时：排队的不装了，正在装的叫它停（它自己删掉下了一半的），登录窗口关掉
  function shutdown() {
    closed = true;
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
    queue.length = 0;
    for (const job of jobs.values()) if (job.child) { try { job.child.stdin.write('cancel\n'); job.child.stdin.end(); } catch {} }
    for (const child of logins.values()) { try { child.kill(); } catch {} }
    const waiting = [...jobs.values()].filter(j => j.child && j.child.exitCode === null).map(j => new Promise(resolve => {
      const t = setTimeout(() => { try { j.child.kill(); } catch {} resolve(); }, 8000);
      j.child.once('close', () => { clearTimeout(t); resolve(); });
    }));
    return Promise.all(waiting);
  }

  function takeHomeModel() {
    const model = nextHomeModel;
    nextHomeModel = null;
    return model;
  }
  return { takeHomeModel, shutdown, ensureTools, installOwnFfmpeg, jobs, queue, failed };
}

module.exports = { OPS, FIELDS, INSTALLABLE, KEYED_OPS, register, pythonRequest, programsDir, coreUserDir, extendPath, foundDirs, inProject, windowed, AI_NAMES, ffmpegCopies, RECORD, hostAllowed, onPath, readState, writeState, readLook, usageEnv, STATE_FILE };
