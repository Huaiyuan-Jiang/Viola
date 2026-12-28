'use strict';
// 热更新的检查和下载（设计见 docs/热更新.md）。不依赖 Electron：网络请求由调用的人交进来（软件里用 Electron 的 net.fetch，测试里用 Node 自带的 fetch）。
// 只做：看来源 → 验签 → 比对磁盘 → 只下载对不上的文件 → 逐个核对 → 放进暂存目录。真正换上在下次启动时由 shell/boot.cjs 做。
// 没有来源、自动更新关着、自查模式时一律不联网。网络出错一律不抛给界面，只记在状态里。
// 开着时不打断人：这里跑在主进程里，读文件、算指纹、解压一律用异步的（交给后台线程），不在主线程上同步读一千多个文件——
// 杀毒软件每开一个脚本文件要扫几十毫秒，同步读一遍能把窗口卡住几十秒。
const fs = require('node:fs'), path = require('node:path'), zlib = require('node:zlib'), crypto = require('node:crypto'), {promisify} = require('node:util');
const fsp = fs.promises, inflate = promisify(zlib.inflate);
const INSTALLED = '更新状态.json';

// 写进待装的文件都先落盘（fsync）再改名：断电后不会留下改了名、内容却是空的文件。ready.json 最后写，它在，前面的就都在盘上了。
// keep：给了就在改名前一刻同步再问一次，答否就不改名（ready.json 用：写的途中点了换回，就不能再出现）
async function durable(file, data, keep = null) {
  const part = file + '.part', fh = await fsp.open(part, 'w');
  try { await fh.writeFile(data); await fh.sync(); } finally { await fh.close(); }
  if (!keep) return fsp.rename(part, file);
  if (!keep()) { fs.rmSync(part, {force: true}); throw Object.assign(Error('rollback-pending'), {code: 'rollback-pending'}); }
  fs.renameSync(part, file);
}
function hashFile(file) {
  return new Promise((ok, no) => { const h = crypto.createHash('sha256'), r = fs.createReadStream(file); r.on('error', no); r.on('data', d => h.update(d)); r.on('end', () => ok(h.digest('hex'))); });
}
async function noLinks(boot, root, rel) {
  let p = root;
  for (const part of rel.split('/')) { p = path.join(p, part); try { if ((await fsp.lstat(p)).isSymbolicLink()) throw boot.fail('bad-package', '是链接'); } catch (e) { if (e.code === 'ENOENT') return; throw e; } }
}
// 和 boot.plan 同一套规矩（按磁盘上的实际指纹比，顺序也一样），只是不卡主线程
async function plan(boot, manifest, root) {
  const files = manifest.files, have = new Array(files.length);
  let next = 0;
  const worker = async () => {
    for (let i; (i = next++) < files.length;) {
      const f = files[i]; await noLinks(boot, root, f.path);
      try { have[i] = await hashFile(boot.abs(root, f.path)); } catch (e) { if (e.code !== 'ENOENT' && e.code !== 'EISDIR') throw e; have[i] = null; }
    }
  };
  await Promise.all([worker(), worker()]);   // 两个一起读就够了，不和用户抢硬盘
  const ops = files.filter((f, i) => have[i] !== f.sha256).map(f => ({kind: 'put', rel: f.path, sha256: f.sha256, size: f.size}));
  for (const rel of Array.isArray(manifest.removed) ? manifest.removed : []) { await noLinks(boot, root, rel); if (await fsp.access(boot.abs(root, rel)).then(() => true, () => false)) ops.push({kind: 'del', rel}); }
  return ops;
}
// 和 boot.readStage 同一套检查（验签、清单、每个要换的文件的指纹和大小、能不能读懂、入口不许改），下好后先查一遍；真换上前 boot 还会再查一遍
async function checkStage(boot, dir, ctx, root) {
  if (!boot.readJson(path.join(dir, 'ready.json'), null)) throw boot.fail('no-stage');
  const latest = boot.parseLatest(await fsp.readFile(path.join(dir, 'latest.json')), await fsp.readFile(path.join(dir, 'latest.sig'), 'utf8'), ctx);
  const manifest = boot.parseManifest(await fsp.readFile(path.join(dir, 'manifest.json')), latest);
  const curMain = boot.readJson(path.join(root, 'shell', 'package.json'), {}).main;
  for (const op of await plan(boot, manifest, root)) {
    if (op.kind !== 'put') continue;
    let b; try { b = await fsp.readFile(path.join(dir, 'blobs', op.sha256)); } catch { throw boot.fail('bad-package', '缺文件'); }
    if (boot.sha256(b) !== op.sha256 || b.length !== op.size) throw boot.fail('bad-package', '文件对不上');
    const why = boot.lightCheck(op.rel, b); if (why) throw boot.fail('bad-package', op.rel + '：' + why);
    if (op.rel.toLowerCase() === 'shell/package.json') { let m; try { m = JSON.parse(b.toString('utf8').replace(/^\uFEFF/, '')).main; } catch {} if (m !== curMain) throw boot.fail('bad-package', '入口不许改'); }
    await new Promise(r => setImmediate(r));   // 每查一个文件让一下，窗口照常响应
  }
}

const BACKOFF_AFTER = 3, BACKOFF_MS = 3600e3, FREE_EXTRA = 200 << 20;
const OLD_BEFORE = 12;   // 从这个更新序号（0.1.12）以前的版本换上来时留的备份，确认新版能用后就删（见 tidy）

function validBase(base, allowLocal) {
  if (typeof base !== 'string') return null;
  const b = base.trim().replace(/\/+$/, '');
  if (/^https:\/\/[^\s/]+(\/[^\s]*)?$/.test(b)) return b;
  return allowLocal && /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?(\/[^\s]*)?$/.test(b) ? b : null;
}

function createUpdater({appRoot, dir, boot, ctx, fetch, env = process.env, now = Date.now, quiet = false, timeouts = {}, minFree = FREE_EXTRA, free = null, oldBefore = OLD_BEFORE}) {
  const T = {latest: 8000, manifest: 15000, blob: 120000, ...timeouts};
  const allowLocal = env.CREATOR_UPDATE_TEST === '1';
  let running = null, progress = null;
  const fail = boot.fail;
  const st = () => boot.readState(dir), save = s => boot.saveState(dir, s);
  const settingsFile = path.join(dir || '', '设置.json');
  function preferences(explicit = false) {
    const {readJson,isPlainObject}=require('../safe-json.cjs');
    const got=readJson(settingsFile,isPlainObject,{delays:[]});
    if (got.state==='missing') return {auto:true};
    if (explicit && got.state==='ok') return got.value;
    if (explicit && got.state==='corrupt') {
      // 留下原件，再原子替换。不能先把文件移走，中断后缺文件会默认开启。
      fs.copyFileSync(settingsFile, settingsFile + '.bad-' + crypto.randomUUID(), fs.constants.COPYFILE_EXCL);
      return {};
    }
    return got.state==='ok' && typeof got.value.auto==='boolean' ? got.value : null;
  }
  const auto = () => preferences()?.auto === true;

  function sources() {
    const out = [], seen = new Set();
    const add = list => { for (const x of Array.isArray(list) ? list : []) { const base = validBase(x && x.base, allowLocal); if (base && !seen.has(base)) { seen.add(base); out.push({name: String(x.name || '').slice(0, 40), base}); } } };
    add(boot.readJson(path.join(appRoot, '更新源.json'), {}).sources);
    add(boot.readJson(path.join(dir, '来源.json'), {}).sources);
    add(st().sources_seen);
    return out;
  }

  async function get(url, {timeoutMs, max}) {
    const ac = new AbortController(), timer = setTimeout(() => ac.abort(), timeoutMs);
    try {
      let res;
      try { res = await fetch(url, {signal: ac.signal, cache: 'no-store'}); } catch (e) { throw fail(ac.signal.aborted ? 'timeout' : 'offline', 'connect'); }
      if (!res.ok) throw fail('offline', 'http ' + res.status);
      const len = Number(res.headers.get('content-length')) || 0;
      const encoded = !!res.headers.get('content-encoding');   // 来源压缩传输时 content-length 是压缩后的：不拿它比大小，下面按读出来的字节数卡上限
      if (!encoded && len > max) throw fail('bad-package', 'too big');
      const chunks = []; let total = 0;
      try {
        const reader = res.body.getReader();
        for (;;) { const {done, value} = await reader.read(); if (done) break; total += value.length; if (total > max) { ac.abort(); throw fail('bad-package', 'too big'); } chunks.push(Buffer.from(value)); }
      } catch (e) { throw e.code ? e : fail(ac.signal.aborted ? 'timeout' : 'offline', 'cut'); }
      if (len && total !== len && !encoded) throw fail('offline', 'truncated');   // 来源压缩传输时 content-length 是压缩后的，和读出来的不一样
      return Buffer.concat(chunks);
    } finally { clearTimeout(timer); }
  }

  const stageRoot = () => path.join(dir, '待装');
  function staged() {
    const installed = boot.installedSeq(appRoot), bad = st().bad || [];
    if (st().pending_rollback) return null;   // 点了换回：重开时只换回，检查途中下好的不算
    try {
      for (const n of fs.readdirSync(stageRoot()).filter(x => /^\d+$/.test(x)).map(Number).sort((a, b) => b - a)) {
        const d = path.join(stageRoot(), String(n)), ready = boot.readJson(path.join(d, 'ready.json'), null);
        if (ready && n > installed && !bad.includes(n)) { const l = boot.readJson(path.join(d, 'latest.json'), {}); return {seq: n, version: String(l.version || ready.version || ''), notes: String(l.notes || '')}; }
      }
    } catch {}
    return null;
  }
  // 换回去会是哪个版本：备份里有旧的 package.json 就读它，没有说明这次更新没动过它
  function rollbackTo() { const s = st(), f = s.backup && path.join(dir, '备份', s.backup, 'files', 'shell', 'package.json'); return String((f && boot.readJson(f, {}).version) || boot.appVersion(appRoot)); }
  // 备份和状态按 Windows 用户放一份，不分程序文件夹：只有备份正是「换成现在这一版」那次留的，才能换回。
  // 用户把新的完整包解压到别的文件夹再打开，那份备份属于旧文件夹，不能拿来盖新文件夹（新文件夹里的序号对不上）。
  // 完整包出厂就带着序号（发包工具写的 更新状态.json，和对应的更新同号），序号可能正好和旧文件夹换上的一样，
  // 所以还要认这个文件是不是那次换文件时写的：boot 换完写下 from 和 applied_at，备份文件夹就叫「from-applied_at」；出厂写的没有 applied_at。
  function canRollback() {
    const s = st(); if (s.pending_rollback) return false;
    const f = s.backup && path.join(dir, '备份', s.backup, 'journal.json'), j = f && boot.readJson(f, null), inst = boot.readJson(path.join(appRoot, INSTALLED), {});
    // 新入口（有 boot.mine）只肯照本文件夹的日志换回：文件夹搬走或换了地方以后，备份算原来那个文件夹的，这里不给换回（给了也换不成）
    return !!(j && j.status === 'done' && Number.isInteger(j.seq) && j.seq === boot.installedSeq(appRoot) && inst.applied_at && s.backup === inst.from + '-' + inst.applied_at
      && (typeof boot.mine !== 'function' || boot.mine(j, appRoot)));
  }

  function status() {
    const s = st(), srcs = quiet || !dir ? [] : sources(), ready = staged(), ev = s.event, last = s.last_result;
    const pref=preferences();
    const base = {version: boot.appVersion(appRoot), updatedAt: boot.readJson(path.join(appRoot, '更新状态.json'), {}).applied_at || 0, hasSource: srcs.length > 0, auto: pref?.auto===true, autoUnreadable:!pref, canRollback: canRollback(), rollbackTo: canRollback() ? rollbackTo() : '', lastCheck: s.last_check || 0};
    if (running && !s.pending_rollback) return {...base, state: progress ? 'downloading' : 'checking', ...(progress || {})};
    if (ready) return {...base, state: 'ready', version2: ready.version, notes: ready.notes};
    if (ev && !(ev.code === 'updated' && now() - ev.at > 864e5)) return {...base, state: ev.code, version2: ev.version || '', at: ev.at};
    if (!srcs.length) return {...base, state: 'no-source'};
    if (last && ['needs-full', 'offline', 'bad-package', 'disk', 'latest'].includes(last.code)) return {...base, state: last.code, version2: last.version || ''};
    return {...base, state: s.last_check ? 'latest' : (base.auto ? 'unchecked' : 'off-unchecked')};
  }

  async function oneSource(src, latestOnly) {
    const [lb, ls] = await Promise.all([get(src.base + '/latest.json', {timeoutMs: T.latest, max: 64 << 10}), get(src.base + '/latest.sig', {timeoutMs: T.latest, max: 1024})]);
    return {src, latest: boot.parseLatest(lb, ls.toString('utf8'), ctx), latestBytes: lb, sigText: ls.toString('utf8')};
  }
  function blame(s, src, ok, code) {
    const b = (s.backoff = s.backoff || {}), e = b[src.base] = b[src.base] || {fails: 0, until: 0};
    if (ok) { e.fails = 0; e.until = 0; } else { e.fails++; if (e.fails >= BACKOFF_AFTER) e.until = now() + BACKOFF_MS; }
    s.source_errors = {...(s.source_errors || {}), [src.base]: ok ? undefined : code};
  }

  // 点了「换回上一个版本」：这次检查马上停，不再下新版
  const halt = () => { if (st().pending_rollback) throw fail('rollback-pending'); };
  async function download(order, pick, latestBytes, sigText) {
    const {latest} = pick; let manifestBytes = null, manifest = null, badSeen = false, lastErr = null;
    const stage = path.join(stageRoot(), String(latest.seq));
    // 这一版已经下好、验过（ready.json 在，签过名的 latest.json 和这次取到的一字不差）：不重下、不动 ready.json。
    // 不然 6 小时一次的检查或点「检查更新」会先删掉 ready.json 再重新核对一遍，这期间关掉软件，下次打开就不换了。
    try { if (fs.existsSync(path.join(stage, 'ready.json')) && fs.readFileSync(path.join(stage, 'latest.json')).equals(Buffer.from(latestBytes))) return; } catch {}
    for (const src of order) {
      try { manifestBytes = await get(src.base + '/' + latest.manifest, {timeoutMs: T.manifest, max: 4 << 20}); manifest = boot.parseManifest(manifestBytes, latest); break; }
      catch (e) { lastErr = e; if (e.code === 'bad-package') badSeen = true; if (e.code === 'needs-full') throw e; }
    }
    if (!manifest) throw badSeen ? fail('bad-package') : lastErr || fail('offline');
    halt(); const ops = await plan(boot, manifest, appRoot), puts = ops.filter(o => o.kind === 'put'); halt();
    const need = puts.reduce((n, o) => n + o.size, 0), space = d => free ? free(d) : (() => { try { const f = fs.statfsSync(d); return f.bavail * f.bsize; } catch { return Infinity; } })();
    const freeBytes = Math.min(space(dir), space(appRoot));   // 暂存的盘和程序文件夹所在的盘（便携安装时不在一起）都要够
    if (freeBytes < need * 2 + minFree) throw fail('disk');
    fs.rmSync(path.join(stage, 'ready.json'), {force: true}); fs.mkdirSync(path.join(stage, 'blobs'), {recursive: true});
    for (const [n, b] of [['latest.json', latestBytes], ['latest.sig', sigText], ['manifest.json', manifestBytes]]) await durable(path.join(stage, n), b);
    const byHash = new Map(manifest.files.map(f => [f.sha256, f])), want = [...new Set(puts.map(o => o.sha256))];
    progress = {done: 0, total: want.length, version2: latest.version};
    for (const sha of want) {
      halt(); const dest = path.join(stage, 'blobs', sha);
      try { if (await hashFile(dest) === sha) { progress.done++; continue; } } catch {}
      const f = byHash.get(sha); let got = null, err = null, bad = false;
      for (const src of order) {
        try {
          const z = await get(src.base + '/b/' + sha + '.z', {timeoutMs: T.blob, max: f.zsize});
          let raw; try { raw = await inflate(z, {maxOutputLength: f.size + 1}); } catch { throw fail('bad-package', 'zlib'); }
          if (z.length !== f.zsize || raw.length !== f.size || boot.sha256(raw) !== sha) throw fail('bad-package', 'blob');
          got = raw; break;
        } catch (e) { err = e; if (e.code === 'bad-package') bad = true; }
      }
      if (!got) throw bad ? fail('bad-package') : err || fail('offline');
      await durable(dest, got); progress.done++;
    }
    for (const n of fs.readdirSync(path.join(stage, 'blobs'))) if (n.endsWith('.part')) fs.rmSync(path.join(stage, 'blobs', n), {force: true});
    await durable(path.join(stage, 'ready.json'), JSON.stringify({seq: latest.seq, version: latest.version, staged_at: now()}), () => !st().pending_rollback);
    try { await checkStage(boot, stage, ctx, appRoot); } catch (e) { fs.rmSync(stage, {recursive: true, force: true}); throw e; }
    // 新的一版下好验过了，才丢更早的待装：新的下到一半被关，上一版下好的还在，下次打开照样换上
    for (const n of fs.readdirSync(stageRoot())) if (n !== String(latest.seq)) fs.rmSync(path.join(stageRoot(), n), {recursive: true, force: true});
  }

  async function doCheck(manual) {
    const s0 = st(), srcs = sources(), installed = boot.installedSeq(appRoot);
    let result = {code: 'latest'}, picked = null, anyBad = false, anyOk = false;
    const tried = [];
    for (const src of srcs) {
      const bo = (st().backoff || {})[src.base];
      if (!manual && bo && bo.until > now()) continue;
      try {
        const got = await oneSource(src); anyOk = true; const s = st(); blame(s, src, true); save(s);
        const fresh = got.latest.seq >= installed && !(st().bad || []).includes(got.latest.seq) && !boot.versionLess(got.latest.version, boot.appVersion(appRoot));
        const seen = (got.latest.sources || []).map(x => ({name: x && x.name, base: validBase(x && x.base, allowLocal)})).filter(x => x.base);
        if (fresh && seen.length) { const t = st(); t.sources_seen = seen; save(t); }   // 旧的、已标坏的签名文件不能改记住的来源
        if (fresh && got.latest.seq > installed) { picked = got; break; }
      } catch (e) { if (e.code === 'bad-package') anyBad = true; const s = st(); blame(s, src, false, e.code); save(s); tried.push(e.code); }
    }
    if (picked && st().pending_rollback) picked = null;
    if (picked) {
      if (picked.latest.base_level_min > ctx.baseLevel) result = {code: 'needs-full', version: picked.latest.version, seq: picked.latest.seq};
      else {
        const order = [picked.src, ...srcs.filter(x => x.base !== picked.src.base)];
        try { await download(order, picked, picked.latestBytes, picked.sigText); result = {code: 'ready', version: picked.latest.version, seq: picked.latest.seq, notes: String(picked.latest.notes || '')}; }
        catch (e) { result = {code: ['needs-full', 'bad-package', 'disk'].includes(e.code) ? e.code : 'offline', version: picked.latest.version, seq: picked.latest.seq}; }
      }
    } else if (!anyOk) result = {code: anyBad ? 'bad-package' : 'offline'};
    if (st().pending_rollback) { result = {code: 'rollback-pending'}; try { fs.rmSync(stageRoot(), {recursive: true, force: true}); } catch {} }   // 下了一半的不留；ready.json 不会再写
    const s = st(); s.last_check = now(); s.last_result = result;
    // 用户自己点「检查更新」才清掉上次的提示；后台自动检查不清，免得「没能正常打开」「没有权限」这类话开着一分钟就没了、用户看不到。
    // 文件新旧混着的记录，检查更新也不能清掉。
    if (manual && s.event && s.event.code !== 'broken-files' && !s.pending_rollback) delete s.event;   // 检查途中点了换回：那句提示留着
    save(s); return result;
  }

  async function check(manual = false) {
    if (quiet || !dir) return {code: 'disabled'};
    await tidy().catch(() => {});   // 开着时确认了新版能用：下一次检查（打开 1 分钟后）就收拾，不用等下次打开
    if (!sources().length) return {code: 'no-source'};
    if (!manual && !auto()) return {code: 'auto-off'};
    if (st().pending_rollback) return {code: 'rollback-pending'};   // 点了「换回上一个版本」、还没重开：不再下新版，也不清那句提示
    if (running) return running;
    progress = null;
    running = doCheck(manual).catch(e => ({code: 'offline'})).finally(() => { running = null; progress = null; });
    return running;
  }
  // 每次打开、boot 收拾完以后调一次。上次换文件换到一半被打断（断电、强制关机、进程被杀）：boot 下次启动时退回原来的文件，
  // 同时把那一版记成「不再自动装」，设置里说「上次的更新没能正常打开」。可那一版根本没跑起来过，不是它的错：
  // 换文件的日志里还没走到最后一步（写 更新状态.json）就说明是被打断的，不是新版坏了。去掉记号、不留提示，之后照常重新下，下次打开再换。
  // 新版真的坏了（开不起来、没确认）的退回，日志一定走完了最后一步，照旧记为不再装。
  // 同一版被打断两次以上（比如每次换到一半都没权限、退回也退不干净）就不再放回来，免得一遍遍下载、换文件。
  // 换文件时某个文件被别的程序占着（杀毒软件正在扫、用户用编辑器开着）：boot 当场退回，也把这一版记成不再装，设置里说「没有权限……挪文件夹」。
  // 多半是一时的，同样放回来重试，次数和上面合在一起算；真没权限（比如放在 Program Files 里）重试两次还不行，第三次才留着那句话。
  function afterStart() {
    if (quiet || !dir) return false;
    const s = st(), ev = s.event, j = s.backup && boot.readJson(path.join(dir, '备份', s.backup, 'journal.json'), null);
    let seq = null;
    if (ev && ev.code === 'rolled-back' && j && j.status === 'rolled-back' && Number.isInteger(j.seq) && Array.isArray(j.ops) && !j.ops.some(o => o && o.rel === INSTALLED)) seq = j.seq;
    else if (ev && ev.code === 'no-permission' && Number.isInteger(ev.seq)) seq = ev.seq;
    if (seq === null || !(s.bad || []).includes(seq)) return false;
    const tries = {...(s.interrupted || {})}; tries[seq] = (tries[seq] || 0) + 1; s.interrupted = tries;
    if (j && j.seq === seq && j.status === 'rolled-back') { j.status = 'interrupted'; boot.writeJson(path.join(dir, '备份', s.backup, 'journal.json'), j); }
    if (tries[seq] > 2) { save(s); return false; }
    s.bad = s.bad.filter(n => n !== seq); delete s.event; save(s); return true;
  }
  // 收拾更新目录（打开时、每次检查前跑一下，很快）：
  // 1. 待装里序号不比已装的大、或记为不再装的：再也换不上了，删掉。
  // 2. 换上 0.1.12 以前的版本时留下的备份（里面是旧版的文件），在新版确认能用（boot 清掉 trial）以后删掉：
  //    换完确认了的、换上后开不起来退回了的、换到一半被打断退回了的，都删；是这个文件夹换成现在这一版时留的，连同清单删文件后空下来的文件夹一起删。
  //    备份可能是别的文件夹留的（干净的完整包解到新文件夹，更新目录按 Windows 用户共用），那就只删备份，不动这个文件夹里的东西。
  //    确认之前一概不动：开不起来自动退回、设置里换回都靠它。换到一半、退到一半的（boot 下次打开还要拿它退）也不动。
  //    0.1.12 起换上时留的备份照旧留着，设置里还能换回上一个版本。
  // 3. 备份文件夹里不是当前那份的（上次删到一半被关掉、换到一半没写进状态的）：没人用得上，删掉。
  // 打开时（不等它）和开着时每次检查前各跑一次，同一时间只跑一份；删文件走后台线程，不卡窗口。要不要删在动手前同步定好、先把状态里的备份记号去掉，
  // 这期间点「换回上一个版本」也不会拿到删了一半的备份。
  let tidying = null;
  function tidy() {
    if (quiet || !dir) return Promise.resolve(false);
    if (!tidying) tidying = tidyNow().finally(() => { tidying = null; });
    return tidying;
  }
  async function tidyNow() {
    const s = st(), installed = boot.installedSeq(appRoot), gone = [], broot = path.join(dir, '备份');
    let names = []; try { names = fs.readdirSync(stageRoot()); } catch {}
    for (const n of names) if (/^\d+$/.test(n) && (Number(n) <= installed || (s.bad || []).includes(Number(n)))) gone.push(path.join(stageRoot(), n));
    let ops = [];
    if (!s.trial && !s.pending_rollback) {
      const j = s.backup && boot.readJson(path.join(broot, s.backup, 'journal.json'), null);
      if (j && Number.isInteger(j.from) && j.from < oldBefore && ['done', 'rolled-back', 'interrupted'].includes(j.status)) {
        if (canRollback() && Array.isArray(j.ops)) ops = j.ops;   // 这个文件夹换成现在这一版时留的
        delete s.backup; save(s);
      }
      let subs = []; try { subs = fs.readdirSync(broot); } catch {}
      for (const d of subs) if (d !== s.backup) gone.push(path.join(broot, d));
    }
    for (const op of ops) {   // 清单删掉的文件：备份里有、程序文件夹里没了。它们所在的文件夹空了就一路往上删，不出程序文件夹；先删这些再删备份
      let rel; try { rel = boot.safeRel(op && op.rel); } catch { continue; }
      if (!op.had || await fsp.lstat(boot.abs(appRoot, rel)).then(() => true, () => false)) continue;
      for (let parts = rel.split('/').slice(0, -1); parts.length; parts.pop()) {
        const d = boot.abs(appRoot, parts.join('/'));
        try { if (!(await fsp.lstat(d)).isDirectory()) break; await fsp.rmdir(d); } catch { break; }   // 只删真的空文件夹，链接不碰
      }
    }
    for (const d of gone) await fsp.rm(d, {recursive: true, force: true}).catch(() => {});
    return gone.length > 0;
  }
  function setAuto(v) { const pref=preferences(true); if(pref) boot.writeJson(settingsFile, {...pref, auto:v===true}); return status(); }
  function rollbackNow() {
    if (!canRollback()) throw Error('现在没有可以换回的版本。');
    // boot.cjs 冻结着：重开时换回以后，待装里有 ready.json 的照样装上。所以先删掉每个 ready.json，删不掉就不算换回
    let names = []; try { names = fs.readdirSync(stageRoot()); } catch {}
    try { for (const n of names) fs.rmSync(path.join(stageRoot(), n, 'ready.json'), {force: true}); }
    catch { throw Error('有文件正被别的程序占着，这次没能换回。过一会儿再试。'); }
    // 软件开着时不覆盖文件（新旧代码混着跑）：记下来，下次启动时 boot.cjs 在什么都没加载前换回去
    const s = st(); s.pending_rollback = true; s.event = {code: 'rolled-back-manual', version: rollbackTo(), at: now()}; save(s);
    try { fs.rmSync(stageRoot(), {recursive: true, force: true}); } catch {}   // 剩下的文件占着删不掉不要紧：没有 ready.json 就不会被装上
    return status();
  }
  return {status, check, setAuto, rollbackNow, sources, auto, afterStart, tidy};
}
module.exports = {createUpdater, validBase, plan, checkStage};
