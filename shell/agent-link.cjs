// 别的 AI 软件（Claude Code、Codex 等）指挥小薇时，窗口这头做的两件事（另一头是 headless/agent_host.py、headless/mcp.py）：
// 1. 每次打开把固定入口指向这一份小薇（headless/link.py write_pointer）：别家配置里那条命令换版本、换文件夹都不用改。只在用户装过（入口文件夹在）时做。
// 2. 别的 AI 建的、接着做的项目（核心用户文件夹 接入/来源/ 里一个项目一个小文件）并进左栏和首页的最近项目，带上「来自哪家」（from）。
//    并过的记在 接入已并.json：用户从最近项目里去掉的，那家 AI 没再动它就不再加回来。
'use strict';
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const crypto = require('node:crypto');
const {spawn, execFile} = require('node:child_process');
const {keyOf} = require('./post-store.cjs');   // 和 headless/link.py 认项目的办法一样
const {resolvePython} = require('./python-bin.cjs');

const SEEN_FILE = '接入已并.json';
const key = f => path.resolve(String(f)).toLowerCase();
const coreUserDir = () => process.env.CREATOR_USER_DIR || path.join(process.env.APPDATA || (process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config'))), '小薇');   // core/bases/base.py user_dir
const entryDir = () => {
  if (process.env.CREATOR_LINK_DIR) return process.env.CREATOR_LINK_DIR;
  if (process.env.LOCALAPPDATA) return path.join(process.env.LOCALAPPDATA, '小薇', '接入');
  if (process.platform === 'win32') return null;
  const base = process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share'));
  return path.join(base, '小薇', '接入');
};   // headless/link.py entry_dir

function writeAtomic(file, text) {
  const temp = file + '.' + process.pid + '.tmp';
  fs.writeFileSync(temp, text, {mode: 0o600});
  fs.renameSync(temp, file);
}

// 1。checking：检查、截图时为真（不碰真的入口文件夹）
function start({checking = false, python = () => resolvePython(), root = path.join(__dirname, '..')}) {
  const dir = entryDir();
  if (dir && (!checking || process.env.CREATOR_LINK_DIR) && fs.existsSync(path.join(dir, '指向.txt'))) {
    // 打开 15 秒后在后台做，不挡窗口起来；Python 那头没变就不写
    setTimeout(() => {
      try {
        const p = spawn(python(), ['-X', 'utf8', '-B', '-m', 'headless', 'mcp-entry', '--from', 'other'], {cwd: root, windowsHide: true, stdio: 'ignore', detached: false});
        p.on('error', () => {}); p.unref();
      } catch {}
    }, 15000).unref();
  }
}

// 2。recents：main.cjs 的最近项目（新的在前）。回新的数组；没变就回原来那一个。
let cache = {stamp: null, rows: []};
const registerDir = () => path.join(coreUserDir(), '接入', '来源');   // headless/link.py register_dir

function outside(dir = registerDir()) {
  let stamp;
  try { stamp = fs.statSync(dir).mtimeMs; } catch { return []; }
  if (cache.stamp === stamp && cache.dir === dir) return cache.rows;
  const rows = [];
  try {
    for (const name of fs.readdirSync(dir)) {
      if (!/^[0-9a-f]{16}\.json$/.test(name)) continue;
      try { const got = JSON.parse(fs.readFileSync(path.join(dir, name), 'utf8')); if (got && typeof got.folder === 'string' && typeof got.at === 'number') rows.push(got); } catch {}
    }
  } catch { return []; }
  rows.sort((a, b) => b.at - a.at);
  cache = {stamp, dir, rows};
  return rows;
}

// 只查新登记且还没见过的项目，在后台查：盘掉线时问一句可能要等很久，最多占两个文件请求。
// 结果按文件夹记，那家 AI 又写了登记也接着用。不再等它的（已经在列表里、登记里没有了）每看一眼去掉一次。
const checks = new Map(), waiting = new Set();
let checking = 0;
function checkNext() {
  while (checking < 2 && waiting.size) {
    const job = waiting.values().next().value;
    waiting.delete(job);
    checking++;
    check(job);
  }
}
async function check(job) {
  try { job.ready = (await fs.promises.stat(job.folder)).isDirectory(); }
  catch { job.ready = false; }
  finally {
    job.busy = false;
    job.until = Date.now() + job.delay;
    job.delay = Math.min(60000, job.delay * 2);
    checking--;
    checkNext();
  }
}
function reachable(id, row) {
  if (!checks.has(id)) checks.set(id, {folder: row.folder});
  const job = checks.get(id);
  if (job.ready || job.busy) return !!job.ready;
  if (row.at !== job.at) Object.assign(job, {at: row.at, delay: 8000, until: 0});   // 那家又动了它：上次没查到的马上再查
  if (Date.now() >= job.until) {
    job.busy = true;
    waiting.add(job);
    checkNext();
  }
  return false;
}

function merge(recents, {userData, dir, background = false} = {}) {
  const rows = outside(dir);
  if (!rows.length) return recents;
  const seenFile = userData ? path.join(userData, SEEN_FILE) : null;
  let seen = {};
  try { if (seenFile) seen = JSON.parse(fs.readFileSync(seenFile, 'utf8')) || {}; } catch { seen = {}; }
  // made：那家 AI 建的项目标「来自」；用户在窗口里建、那家接着做过的不说「来自」（headless/link.py register）
  const label = r => ({source: String(r.source || 'other'), label: String(r.label || '别的 AI'), made: r.made === true});
  let changed = false, seenChanged = false;
  const byKey = new Map();
  for (const r of rows) if (!byKey.has(key(r.folder))) byKey.set(key(r.folder), r);   // 新的在前：同一个文件夹只认最新那条
  const moved = [];
  let out = recents.map((p, i) => {
    const r = p && p.folder && byKey.get(key(p.folder));
    if (!r) return p;
    const touched = r.at > (Number(seen[key(r.folder)]) || 0);
    if (touched) { seen[key(r.folder)] = r.at; seenChanged = true; }   // 已经在列表里的也记上：用户去掉以后不再加回来
    const from = label(r);
    const now = p.from && p.from.source === from.source && p.from.label === from.label && p.from.made === from.made ? p : {...p, from};
    if (now !== p) changed = true;
    if (touched && i > 0) { moved.push(now); changed = true; return null; }   // 那家 AI 刚接着做了：挪到前面，首页看得到
    return now;
  }).filter(p => p !== null);
  const have = new Set(out.map(p => p && p.folder && key(p.folder)));
  const fresh = [];
  if (background) for (const [k, job] of checks) {
    if (have.has(k) || !(byKey.get(k)?.at > (Number(seen[k]) || 0))) { checks.delete(k); waiting.delete(job); }
  }
  for (const r of rows) {
    const k = key(r.folder);
    if (have.has(k) || !(r.at > (Number(seen[k]) || 0))) continue;
    if (background) {
      if (byKey.get(k) !== r || !reachable(k, r)) continue;
    } else {
      try { if (!fs.statSync(r.folder).isDirectory()) continue; } catch { continue; }
    }
    // outside：窗口还没打开过它（main.cjs startBoot 不自动开它；窗口打开时 remember 换成不带这个的一条）
    fresh.push({folder: r.folder, name: typeof r.name === 'string' && r.name ? r.name : path.basename(r.folder), from: label(r), outside: true});
    seen[k] = r.at; seenChanged = true;
  }
  // 放在第一个后面，不放最前：窗口一打开就开最前面那个（main.cjs startBoot），放最前会把别的 AI 正在做的项目从后台抢过来
  const up = [...fresh, ...moved];
  if (up.length) { out = [...out.slice(0, 1), ...up, ...out.slice(1)]; changed = true; }
  if (seenChanged && seenFile) { try { fs.mkdirSync(userData, {recursive: true}); writeAtomic(seenFile, JSON.stringify(seen)); } catch {} }
  return changed ? out : recents;
}

// 首页那一行的「停下」：停的是按下去那一刻写着的那几件（活的编号）。按下去马上在这里记一笔，不等 Python 起来；正要换到窗口里接着做的，看到这一笔就不接。
// 真去停、一直看到停住的是 headless/outside_stop.py，一次按一个进程，几个项目互不排队。最多等 60 秒（它的 WAIT），到了还没停住就照实回 stopped:false
function stop(folder, jobs, {python = () => resolvePython(), root = path.join(__dirname, '..')} = {}) {
  const at = Date.now() / 1000;
  try {
    const dir = path.join(registerDir(), keyOf(folder) + '.marks');
    fs.mkdirSync(dir, {recursive: true});
    writeAtomic(path.join(dir, `${String(BigInt(Date.now()) * 1000000n).padStart(20, '0')}-${process.pid}-${crypto.randomBytes(3).toString('hex')}.json`), JSON.stringify({at, kind: 'stop', by: 'user', jobs}));
  } catch {}   // 写不了：outside_stop.py 自己再记一次
  return new Promise((ok, bad) => execFile(python(), ['-X', 'utf8', '-B', '-m', 'headless.outside_stop', folder, jobs.join(','), String(at)],
    {cwd: root, windowsHide: true, timeout: 100000, encoding: 'utf8'}, (error, out) => {
      let r = null; try { r = JSON.parse(out); } catch {}
      if (r && typeof r.stopped === 'boolean') ok(r); else bad(Error('没能停下，再按一次试试。'));
    }));
}

module.exports = {start, merge, stop, SEEN_FILE, registerDir, entryDir, _reset: () => { cache = {stamp: null, rows: []}; }};
