'use strict';
// 小薇的入口（shell/package.json 的 main 指向它，它再加载 main.cjs）。热更新里更新碰不到的那一小块：验签、换文件、备份、退回、记「开好了没有」。
// 为什么单独放在这里：新版 main.cjs 要是坏了，写在它里面的退回也跟着坏。这个文件和 update-keys.json、package.json 的 main 字段不进更新范围，
// 清单里只要列了它们整份就拒收。改它只能发完整包，所以保持短、不依赖会被更新的模块（下载、界面在 shell/update/，坏了也只是不更新）。
// 设计见 docs/热更新.md。没有待装的更新时，启动路径上只读一个很小的状态文件，不联网。
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto'), vm = require('node:vm');
const APP_ROOT = path.join(__dirname, '..');
const KEYS_FILE = path.join(__dirname, 'update-keys.json');
const FROZEN = ['shell/boot.cjs', 'shell/update-keys.json'];
// 不在更新范围的：第三方运行文件、用户会自己写的、更新自己的记录、二进制
const OUT = [/^runtime\//i, /^shell\/node_modules\//i, /^\.git\//i, /^更新状态\.json$/i, /^plugins\/material\/转写命令[^/]*$/i, /\.local\.json$/i, /(^|\/)__pycache__\//i,
  /\.(pyc|exe|dll|pem|node|so)$/i, /^shell\/boot\.cjs$/i, /^shell\/update-keys\.json$/i];
const ENTRY = 'shell/package.json';   // 这个文件的 main 字段是入口，只许改别的字段，不许删（Windows 不分大小写，一律转小写比）
const RESERVED = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$/i;
const MAX_FILE = 64 << 20, MAX_TOTAL = 200 << 20, STATE_FILE = '状态.json', INSTALLED = '更新状态.json';
const SPKI = Buffer.from('302a300506032b6570032100', 'hex');
const sha256 = buf => crypto.createHash('sha256').update(buf).digest('hex');
const fail = (code, text) => Object.assign(Error(text || code), {code});

// ── 小零件 ──
function readJson(file, fallback) { try { const v = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^﻿/, '')); return v && typeof v === 'object' ? v : fallback; } catch { return fallback; } }
function nap(ms) { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); }
// 落盘：写完 fsync 再关（Windows 开着磁盘写缓存时，不落盘的话断电后可能是 0 字节的文件，改名却已经生效了）
function writeSynced(file, bytes) { const fd = fs.openSync(file, 'w'); try { fs.writeFileSync(fd, bytes); fs.fsyncSync(fd); } finally { fs.closeSync(fd); } }
function syncFile(file) { const fd = fs.openSync(file, 'r+'); try { fs.fsyncSync(fd); } finally { fs.closeSync(fd); } }
// 同一个文件夹里先写临时文件、落盘、再改名覆盖：每个文件要么是旧的要么是新的。被占用（杀毒软件在扫、别的程序开着读）、没权限时短暂重试再报
function replaceFile(dest, bytes, tmp) {
  fs.mkdirSync(path.dirname(dest), {recursive: true});
  for (let i = 0; ; i++) try { writeSynced(tmp, bytes); fs.renameSync(tmp, dest); return; } catch (e) { try { fs.rmSync(tmp, {force: true}); } catch {} if (i >= 2 || !['EBUSY', 'EPERM', 'EACCES'].includes(e.code)) throw e; nap(150 * (i + 1)); }
}
const writeJson = (file, value) => replaceFile(file, JSON.stringify(value, null, 1), file + '.' + process.pid + '.tmp'), putFile = (dest, bytes) => replaceFile(dest, bytes, dest + '.new');
function stateDir(env = process.env) {
  if (env.CREATOR_UPDATE_DIR) return env.CREATOR_UPDATE_DIR;
  if (env.LOCALAPPDATA) return path.join(env.LOCALAPPDATA, '小薇', '更新');
  if (process.platform === 'win32') return null;
  const os = require('node:os');
  const base = process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share'));
  return path.join(base, '小薇', '更新');
}
const readState = dir => readJson(path.join(dir, STATE_FILE), {});
const saveState = (dir, s) => writeJson(path.join(dir, STATE_FILE), s);
const installedSeq = (root = APP_ROOT) => Number(readJson(path.join(root, INSTALLED), {}).seq) || 0;
function appVersion(root = APP_ROOT) { return String(readJson(path.join(root, 'shell', 'package.json'), {}).version || ''); }
// 版本号比大小（只看数字段）：完整包的版本号比来源上的更新高时，旧更新不许把它换回去（序号装完整包后会归零，不能只靠序号）
function versionLess(a, b) {
  const x = String(a).split('.').map(Number), y = String(b).split('.').map(Number);
  for (let i = 0; i < Math.max(x.length, y.length); i++) { const d = (x[i] || 0) - (y[i] || 0); if (d) return d < 0; }
  return false;
}
function codeOf(e) { const c = e && e.code; return c === 'ENOSPC' ? 'disk' : ['EPERM', 'EACCES', 'EROFS'].includes(c) ? 'no-permission' : (typeof c === 'string' && /^[a-z-]+$/.test(c) ? c : 'apply-failed'); }

// ── 验签和清单检查（下载那一侧和这里共用，是同一份） ──
function loadKeys(file = KEYS_FILE) {
  const j = readJson(file, {}); const keys = [];
  for (const k of Array.isArray(j.keys) ? j.keys : []) {
    try { const raw = Buffer.from(String(k.public), 'base64'); if (k.alg === 'ed25519' && raw.length === 32) keys.push({id: String(k.id), key: crypto.createPublicKey({key: Buffer.concat([SPKI, raw]), format: 'der', type: 'spki'})}); } catch {}
  }
  return {app: String(j.app || ''), baseLevel: Number(j.base_level) || 0, keys};
}
function signedBy(bytes, sigText, keys) {
  let sig; try { sig = Buffer.from(String(sigText).trim(), 'base64'); } catch { return null; }
  if (sig.length !== 64) return null;
  for (const k of keys) { try { if (crypto.verify(null, bytes, k.key, sig)) return k.id; } catch {} }
  return null;
}
// latest.json：签名对得上、是这个软件、序号比已装的大，才信
function parseLatest(bytes, sigText, ctx) {
  if (!signedBy(bytes, sigText, ctx.keys)) throw fail('bad-package', '签名对不上');
  let v; try { v = JSON.parse(bytes.toString('utf8')); } catch { throw fail('bad-package', '读不懂'); }
  if (!v || v.format !== 1 || v.app !== ctx.app || !Number.isInteger(v.seq) || v.seq < 1 || !/^m\/\d+\.json$/.test(v.manifest) || !/^[0-9a-f]{64}$/.test(v.manifest_sha256)
      || !Number.isInteger(v.manifest_size) || v.manifest_size > 4 << 20 || !/^\d+(\.\d+){0,3}$/.test(v.version)) throw fail('bad-package', '内容不对');
  return v;
}
function safeRel(rel) {
  if (typeof rel !== 'string' || !rel || rel.length > 240 || /[\\:\x00-\x1f<>"|?*]/.test(rel) || rel.startsWith('/')) throw fail('bad-package', '路径不对');
  for (const p of rel.split('/')) if (!p || p === '.' || p === '..' || /[. ]$/.test(p) || /~\d/.test(p) || RESERVED.test(p)) throw fail('bad-package', '路径不对');
  return rel;
}
const inScope = rel => !OUT.some(r => r.test(rel));
function parseManifest(bytes, latest) {
  if (sha256(bytes) !== latest.manifest_sha256 || bytes.length !== latest.manifest_size) throw fail('bad-package', '清单对不上');
  let m; try { m = JSON.parse(bytes.toString('utf8')); } catch { throw fail('bad-package', '清单读不懂'); }
  if (!m || m.format !== 1 || m.seq !== latest.seq || m.version !== latest.version || !Array.isArray(m.files)) throw fail('bad-package', '清单内容不对');
  const seen = new Set(); let total = 0;
  const once = rel => { const k = safeRel(rel).toLowerCase(); if (seen.has(k) || !inScope(rel)) throw fail('bad-package', '路径不许'); seen.add(k); };
  for (const f of m.files) {
    once(f.path);
    if (!/^[0-9a-f]{64}$/.test(f.sha256) || !Number.isInteger(f.size) || f.size < 0 || f.size > MAX_FILE) throw fail('bad-package', '文件项不对');
    if (!Number.isInteger(f.zsize) || f.zsize < 0 || f.zsize > MAX_FILE) throw fail('bad-package', '文件项不对');
    total += f.size;
  }
  if (total > MAX_TOTAL) throw fail('needs-full', '太大');
  for (const r of Array.isArray(m.removed) ? m.removed : []) { once(r); if (r.toLowerCase() === ENTRY) throw fail('bad-package', '入口不许删'); }
  return m;
}
// 只编译不运行：清单里的 json、js 在换上之前先看能不能读懂
function lightCheck(rel, bytes) {
  try {
    const text = bytes.toString('utf8').replace(/^﻿/, '');
    if (/\.json$/i.test(rel)) JSON.parse(text);
    else if (/\.c?js$/i.test(rel)) new vm.Script('(function(exports,require,module,__filename,__dirname){' + text + '\n})', {filename: rel});
    return '';
  } catch (e) {
    const why = String(e && e.message || e).split('\n')[0];
    return /\.js$/i.test(rel) && /'export'|'import'|import\.meta|import statement/.test(why) ? '' : why;   // 页面里的 ES 模块文件这里没法只编译，放过
  }
}
const abs = (root, rel) => path.join(root, ...rel.split('/'));
function noLinks(root, rel) {
  let p = root;
  for (const part of rel.split('/')) { p = path.join(p, part); try { if (fs.lstatSync(p).isSymbolicLink()) throw fail('bad-package', '是链接'); } catch (e) { if (e.code === 'ENOENT') return; throw e; } }
}
// 磁盘上哪些文件和清单对不上：按实际指纹比，不信版本号（用户可能手工打过补丁）
function plan(manifest, root = APP_ROOT) {
  const ops = [];
  for (const f of manifest.files) {
    noLinks(root, f.path);
    let have = null; try { have = sha256(fs.readFileSync(abs(root, f.path))); } catch (e) { if (e.code !== 'ENOENT' && e.code !== 'EISDIR') throw e; }
    if (have !== f.sha256) ops.push({kind: 'put', rel: f.path, sha256: f.sha256, size: f.size});
  }
  for (const rel of Array.isArray(manifest.removed) ? manifest.removed : []) { noLinks(root, rel); if (fs.existsSync(abs(root, rel))) ops.push({kind: 'del', rel}); }
  return ops;
}

// ── 暂存目录：latest.json、latest.sig、manifest.json、blobs/<sha256>，最后才有 ready.json ──
function readStage(dir, ctx, root = APP_ROOT) {
  const ready = readJson(path.join(dir, 'ready.json'), null);
  if (!ready) throw fail('no-stage');
  const latest = parseLatest(fs.readFileSync(path.join(dir, 'latest.json')), fs.readFileSync(path.join(dir, 'latest.sig'), 'utf8'), ctx);
  const manifest = parseManifest(fs.readFileSync(path.join(dir, 'manifest.json')), latest);
  const ops = plan(manifest, root), blobs = {};
  const curMain = readJson(path.join(root, 'shell', 'package.json'), {}).main;
  for (const op of ops) {
    if (op.kind !== 'put') continue;
    let b; try { b = fs.readFileSync(path.join(dir, 'blobs', op.sha256)); } catch { throw fail('bad-package', '缺文件'); }
    if (sha256(b) !== op.sha256 || b.length !== op.size) throw fail('bad-package', '文件对不上');
    const why = lightCheck(op.rel, b); if (why) throw fail('bad-package', op.rel + '：' + why);
    if (op.rel.toLowerCase() === ENTRY && readJson0(b).main !== curMain) throw fail('bad-package', '入口不许改');
    blobs[op.sha256] = b;
  }
  return {latest, manifest, ops, blobs};
}
function readJson0(b) { try { return JSON.parse(b.toString('utf8').replace(/^﻿/, '')) || {}; } catch { return {}; } }

// ── 换上、退回 ──
const backupDirOf = (dir, s) => s.backup ? path.join(dir, '备份', s.backup) : null;
// 状态目录（%LOCALAPPDATA%\小薇\更新）按 Windows 用户放一份，所有解压出来的小薇共用。备份日志和「换上后还没确认」都记下是哪个程序文件夹的，
// 退回、记失败之前先核对：别的文件夹留下的（包括以前的入口写的、没记文件夹的）一律不拿来动这个文件夹。
function rootKey(root) { let p = path.resolve(String(root)); try { p = fs.realpathSync.native(p); } catch {} return process.platform === 'win32' ? p.toLowerCase() : p; }
const mine = (rec, root) => !!(rec && typeof rec.root === 'string' && rootKey(rec.root) === rootKey(root));
function restore(dir, s, root = APP_ROOT) {
  const bdir = backupDirOf(dir, s), j = bdir && readJson(path.join(bdir, 'journal.json'), null);
  if (!j || !Array.isArray(j.ops)) throw fail('no-backup');
  if (!mine(j, root)) throw fail('not-mine', '备份是别的程序文件夹的');
  const errs = [];
  for (const op of [...j.ops].reverse()) {   // 倒着退，每一条都试，哪条退不回就记下来、继续退别的
    try {
      const dest = abs(root, safeRel(op.rel));   // 日志在用户能写的目录里：路径不对的不退，免得写到程序文件夹外面
      if (op.had) putFile(dest, fs.readFileSync(path.join(bdir, 'files', ...op.rel.split('/'))));
      else fs.rmSync(dest, {force: true});
    } catch (e) { errs.push(op.rel); }
  }
  j.status = errs.length ? 'rollback-incomplete' : 'rolled-back'; writeJson(path.join(bdir, 'journal.json'), j);
  if (errs.length) throw fail('rollback-incomplete', errs.join(','));
  return j;
}
function rollbackLatest(dir, why, root = APP_ROOT, now = Date.now()) {
  const s = readState(dir), seq = restore(dir, s, root).seq;
  s.bad = [...new Set([...(s.bad || []), seq].filter(Number.isInteger))]; delete s.trial; s.applied = null;
  s.event = {code: why === 'manual' ? 'rolled-back-manual' : 'rolled-back', version: appVersion(root), at: now};
  saveState(dir, s); return s;
}
function apply(dir, ctx, root = APP_ROOT, opt = {}) {
  const now = opt.now || Date.now(), s = readState(dir), stage = path.join(dir, '待装', String(opt.seq));
  const {latest, manifest, ops, blobs} = readStage(stage, ctx, root);
  if (latest.seq <= installedSeq(root) || (s.bad || []).includes(latest.seq) || versionLess(latest.version, appVersion(root))) throw fail('stale');
  if (latest.base_level_min > ctx.baseLevel) throw fail('needs-full');
  const room = (opt.free || (d => { try { const f = fs.statfsSync(d); return f.bavail * f.bsize; } catch { return Infinity; } }))(root);   // 程序所在的盘：新文件加备份，动手前先看够不够
  if (room < ops.reduce((n, o) => n + (o.size || 0), 0) * 2 + (50 << 20)) { s.event = {code: 'disk', seq: latest.seq, at: now}; saveState(dir, s); throw fail('disk'); }
  const prev = s.backup, name = installedSeq(root) + '-' + now, bdir = path.join(dir, '备份', name), jfile = path.join(bdir, 'journal.json');   // 备份名「换之前的序号-时间」，update/updater.cjs 的 canRollback 认它
  const all = [...ops, {kind: 'put', rel: INSTALLED}], journal = {seq: latest.seq, from: installedSeq(root), root: path.resolve(root), status: 'applying', ops: []};
  let pointed = false;
  try {   // 先把要动的文件全部备份、落盘，日志一次写全、落盘，再存备份指针，最后才动程序文件夹：断电时要么还没动，要么日志和备份都在、下次启动照日志退回
    for (const op of all) {
      const dest = abs(root, op.rel), had = fs.existsSync(dest), copy = path.join(bdir, 'files', ...op.rel.split('/'));
      if (had) { fs.mkdirSync(path.dirname(copy), {recursive: true}); fs.copyFileSync(dest, copy); syncFile(copy); }
      journal.ops.push({rel: op.rel, had});
    }
    writeJson(jfile, journal);
    s.backup = name; delete s.event; saveState(dir, s); pointed = true;
    for (const op of all) {
      const dest = abs(root, op.rel); if (opt.hook) opt.hook(op);   // 测试用：模拟换到一半出错或进程被杀
      if (op.kind === 'del') fs.rmSync(dest, {force: true});
      else if (op.rel === INSTALLED) putFile(dest, JSON.stringify({seq: latest.seq, version: latest.version, applied_at: now, from: journal.from}));
      else putFile(dest, blobs[op.sha256]);
    }
    journal.status = 'done'; writeJson(jfile, journal);
  } catch (e) {
    const code = codeOf(e); let back = !pointed;   // 指针还没存：程序文件夹没动过，丢掉这次的备份就行
    if (pointed) try { restore(dir, s, root); back = true; } catch {}   // 退不干净就留着备份，下次启动再退
    Object.assign(s, {backup: back ? prev : s.backup, event: {code, seq: latest.seq, at: now}, bad: code === 'no-permission' ? [...new Set([...(s.bad || []), latest.seq])] : s.bad || []});
    if (back) try { fs.rmSync(bdir, {recursive: true, force: true}); } catch {}   // 上一版的备份还留着，没换成不能把它也丢了
    saveState(dir, s); throw fail(code, e.message);
  }
  s.trial = {seq: latest.seq, fails: 0, root: path.resolve(root)}; s.applied = {seq: latest.seq, version: latest.version, at: now}; s.event = {code: 'updated', version: latest.version, at: now};
  saveState(dir, s); fs.rmSync(stage, {recursive: true, force: true});
  for (const d of fs.readdirSync(path.join(dir, '备份'))) if (d !== name) fs.rmSync(path.join(dir, '备份', d), {recursive: true, force: true});   // 换成功了才丢更早的备份
  return latest;
}

// ── 每次启动：先收拾上次留下的，再看有没有待装的 ──
// 运行中.pid 里的号活着，是不是另一份小薇：每份小薇先开一根自己的命名管道（名字带进程号和状态目录的指纹）再写 运行中.pid；进程没了管道就没了，主线程卡住时还在。
// 没有管道的，是以前的入口开的小薇，或者号被别的程序占了（被强制结束后留下的 运行中.pid、进程号又被重用，以前会一直当另一份开着、一直不换上更新，第 8 次演练碰到过）：
// 程序名和自己一样（electron.exe）照旧当另一份开着，别的程序不算；查不出来的一律当另一份开着。
const PIPES = String.raw`\\.\pipe` + path.win32.sep, claimed = new Map(), pipeName = (dir, pid = process.pid) => 'xiaowei-boot-' + pid + '-' + sha256(rootKey(dir)).slice(0, 12);
function claim(dir) { if (process.platform === 'win32' && !claimed.has(rootKey(dir))) try { const srv = require('node:net').createServer(c => c.destroy()).on('error', () => {}); srv.listen(PIPES + pipeName(dir)); srv.unref(); claimed.set(rootKey(dir), srv); } catch {} }
function imageOf(pid) {   // 进程的程序名；没有这个进程回 ''，查不出来回 null
  try { const m = /^"([^"]+)","(\d+)"/m.exec(require('node:child_process').execFileSync('tasklist', ['/FI', 'PID eq ' + pid, '/FO', 'CSV', '/NH'], {encoding: 'utf8', windowsHide: true, timeout: 8000, stdio: ['ignore', 'pipe', 'ignore']})); return m && Number(m[2]) === pid ? m[1] : ''; } catch { return null; }
}
function liveElsewhere(dir, opt = {}) {
  let pid; try { pid = Number(fs.readFileSync(path.join(dir, '运行中.pid'), 'utf8')); } catch { return false; }
  if (!Number.isInteger(pid) || pid <= 0 || pid === process.pid) return false;
  try { process.kill(pid, 0); } catch (e) { if (e.code !== 'EPERM') return false; }
  if (process.platform !== 'win32') return true;
  try { if (fs.readdirSync(PIPES).includes(pipeName(dir, pid))) return true; } catch { return true; }
  const image = (opt.imageOf || imageOf)(pid); return image === null || image.toLowerCase() === path.basename(process.execPath).toLowerCase();
}
function startup(dir, ctx, root = APP_ROOT, opt = {}) {
  if (!dir) return {busy: true};
  if (liveElsewhere(dir, opt)) return {busy: true};
  fs.mkdirSync(dir, {recursive: true}); claim(dir); fs.writeFileSync(path.join(dir, '运行中.pid'), String(process.pid));
  const out = {trial: false}; let s = readState(dir);
  try {
    const j = s.backup && readJson(path.join(backupDirOf(dir, s), 'journal.json'), null);
    let manual = !!s.pending_rollback;   // 设置里点了「换回上一个版本」：不在软件开着时覆盖文件，等这次启动、什么都还没加载时再换
    if (manual && !mine(j, root)) { delete s.pending_rollback; if ((s.event || {}).code === 'rolled-back-manual') delete s.event; saveState(dir, s); manual = false; }   // 是在别的程序文件夹里点的（或点完把文件夹搬走了）：这里不换，也不再挂着（挂着会一直不检查更新），也不说「已经换回」
    if (mine(j, root) && (manual || j.status === 'applying' || j.status === 'rollback-incomplete')) {   // 这个文件夹上次换到一半、或退到一半没退完：再退一次；别的文件夹的不动
      const redo = j.status === 'applying' ? {seq: j.seq, n: s.redo && s.redo.seq === j.seq ? s.redo.n + 1 : 1} : null;   // 换到一半被打断不是新版的错：只退回、不记成坏的，暂存还在，下面接着重新换；同一版第三次还被打断才记成不再装
      try { if (manual || !redo || redo.n > 2) rollbackLatest(dir, manual ? 'manual' : 'crash', root, opt.now); else { restore(dir, s, root); saveState(dir, Object.assign(s, {redo})); } }   // 退到一半没退完的照旧记成坏的
      catch (e) {   // 还是退不回：文件新旧混着，不再往上换，记下来让设置里说清楚
        const t = readState(dir), seq = j ? j.seq : (t.applied || {}).seq; delete t.pending_rollback;
        t.bad = [...new Set([...(t.bad || []), seq].filter(Number.isInteger))]; t.event = {code: 'broken-files', seq, at: opt.now || Date.now()};
        saveState(dir, t); out.error = 'broken-files'; return out;
      }
      s = readState(dir); delete s.pending_rollback; saveState(dir, s);
    }
    s = readState(dir);
    if (mine(s.trial, root)) {   // 这个文件夹上次换上以后一直没确认「开好了」（别的文件夹的不在这里记失败）
      s.trial.fails = (s.trial.fails || 0) + 1; saveState(dir, s);
      if (s.trial.fails >= 2) { rollbackLatest(dir, 'unconfirmed', root, opt.now); s = readState(dir); }
    }
    const pj = s.backup && readJson(path.join(backupDirOf(dir, s), 'journal.json'), null), there = rec => !!(rec && typeof rec.root === 'string' && fs.existsSync(rec.root)), waitOther = (pj && !mine(pj, root) && ['applying', 'rollback-incomplete'].includes(pj.status) && there(pj)) || (s.trial && !mine(s.trial, root) && there(s.trial));   // 别的程序文件夹换到一半、退到一半没退完，或换上了还没确认：它退回要用的备份和待装都在这里，这次不换（换了会改掉备份指针、删掉它的备份），等它自己收拾好；它的文件夹没了就不等
    const seqs = !waitOther && fs.existsSync(path.join(dir, '待装')) ? fs.readdirSync(path.join(dir, '待装')).filter(n => /^\d+$/.test(n)).map(Number).sort((a, b) => b - a) : [];
    for (const seq of seqs) {
      try { out.applied = apply(dir, ctx, root, {seq, now: opt.now, hook: opt.hook}); break; }
      catch (e) {
        if (e.code === 'no-stage') continue;   // 还没下完的，留给下载那边接着下
        fs.rmSync(path.join(dir, '待装', String(seq)), {recursive: true, force: true});
        if (['stale', 'needs-full'].includes(e.code)) continue;
        out.error = e.code; if (opt.hook) throw e;
        if (e.code === 'bad-package') { const t = readState(dir); t.event = {code: 'bad-package', seq, at: opt.now || Date.now()}; saveState(dir, t); }
      }
    }
  } catch (e) { out.error = e.code || 'failed'; if (opt.hook) throw e; }
  out.trial = mine(readState(dir).trial, root);
  return out;
}

// ── 「开好了」的信号：主窗口载入完成后再活 8 秒。没确认就退出的，下次启动算一次失败，连着两次退回 ──
function watch({app, dir, root = APP_ROOT, confirmMs = Number(process.env.CREATOR_UPDATE_CONFIRM_MS) || 8000, exit = code => app.exit(code), relaunch = () => app.relaunch()}) {
  let done = false;
  const off = () => { process.off('uncaughtExceptionMonitor', broken); process.off('unhandledRejection', broken); };
  const confirm = () => { if (done) return; done = true; off(); const s = readState(dir); delete s.trial; saveState(dir, s); };
  const broken = why => {
    if (done) return; done = true; off();
    try { rollbackLatest(dir, 'broken', root); } catch (e) { console.error('退回没成：', e && e.code); return; }   // 退不回就不重开，免得一直开不起来又一直重开
    try { relaunch(); } finally { exit(0); }
  };
  app.on('browser-window-created', (_, w) => w.webContents.once('did-finish-load', () => {
    process.off('unhandledRejection', broken);   // 窗口开出来以后别处无关的 Promise 拒绝不再算「新版坏了」；没接住的异常照旧算，到确认为止
    const t = setTimeout(confirm, confirmMs); if (t.unref) t.unref();
  }));
  process.on('uncaughtExceptionMonitor', broken); process.on('unhandledRejection', broken);
  return {broken, confirm};
}

const CHECK_ENV = ['CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_USER_DATA', 'CREATOR_CHECK_DIR', 'CREATOR_REAL_CHECK', 'CREATOR_SHOT', 'CREATOR_QUIT_AFTER_MS', 'CREATOR_FAKE_ONLY'];
// 出片子进程（主程序开着）、自查和测试：不换文件、不联网
const quiet = (argv = process.argv, env = process.env) => argv.some(a => a.startsWith('--creator-cut-')) || (env.CREATOR_UPDATE_TEST !== '1' && CHECK_ENV.some(k => env[k]));

function run(electron, opt = {}) {
  const {app} = electron, load = opt.load || (() => require('./main.cjs'));
  if (quiet(opt.argv, opt.env)) return load();
  const dir = opt.dir === undefined ? stateDir() : opt.dir, ctx = opt.ctx || loadKeys(), root = opt.root || APP_ROOT; let watcher = null;
  try {
    const r = startup(dir, ctx, root);
    if (!r.busy && dir && mine(readState(dir).trial, root)) watcher = watch({app, dir, root, ...(opt.watch || {})});
    if (dir) app.on('quit', () => { try { if (fs.readFileSync(path.join(dir, '运行中.pid'), 'utf8') === String(process.pid)) fs.rmSync(path.join(dir, '运行中.pid'), {force: true}); } catch {} });
  } catch (e) { console.error('更新入口：', e && e.code || e); }
  try { require('./update/ipc.cjs').register({electron, dir, ctx, boot: module.exports, ...(opt.ipc || {})}); } catch (e) { console.error('更新没接上：', e && e.message); }
  try { return load(); } catch (e) { if (watcher) return watcher.broken(e); throw e; }
}
Object.assign(module.exports, {APP_ROOT, FROZEN, sha256, loadKeys, signedBy, parseLatest, parseManifest, safeRel, inScope, lightCheck, plan, readStage, apply, startup, watch, rollbackLatest,
  versionLess, stateDir, run, readState, saveState, installedSeq, appVersion, readJson, writeJson, putFile, quiet, codeOf, fail, abs, liveElsewhere, pipeName, claim, mine, imageOf});
const electron = (() => { try { const e = require('electron'); return e && typeof e === 'object' && e.app ? e : null; } catch { return null; } })();
if (electron && process.env.CREATOR_BOOT_NO_RUN !== '1') run(electron);
