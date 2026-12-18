// 匿名用量统计的窗口一侧：开关存在 prefs.json（prefs.cjs 的 telemetryOn / telemetrySeen / telemetryAsked），这里同步一份给 Python。
// 上报只认「开关开」和「看过说明」（telemetrySeen）两条；开关.json 里的 asked 写的就是看过说明，telemetry.py 不用改。
// Python 那边（shell/telemetry.py，桥接进程里的后台线程）只认核心用户目录 统计/ 里的文件：
//   开关.json   {on, asked, since}：没看过说明（asked 不是 true）或关着，什么都不组装、不发；since 是最近一次打开的时刻，打开以前排的不发
//   待发.jsonl  一行一条 {"at":毫秒,"line":"<要发的那一行>"}；最近一条.json {line, state: sent|pending|failed, at, why}；计数.json {dropped_privacy}
// 页面经 preload 的 creator.telemetry(op, value) 调过来：status 看状态、seen 记下首次说明看过了（开关不动）、choose(true/false) 设置里改开关（也算答过）、clear 清掉没发的。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const prefs = require('./prefs.cjs');

const FIELDS = ['model', 'input_tokens', 'output_tokens', 'provider', 'cache_read_tokens', 'cache_write_tokens', 'verdict', 'duration_ms', 'app_version', 'os'];
const folder = (dir = prefs.coreDir()) => path.join(dir, '统计');

function readJson(file, fallback) {
  try { const v = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); return v && typeof v === 'object' && !Array.isArray(v) ? v : fallback; }
  catch { return fallback; }
}
function writeAtomic(file, text) {
  fs.mkdirSync(path.dirname(file), {recursive: true});
  const tmp = file + '.' + process.pid + '.tmp';
  fs.writeFileSync(tmp, text, 'utf8'); fs.renameSync(tmp, file);
}
// 和 telemetry.py 的 Lock 同一个锁文件：新建成功才算拿到，30 秒以上的旧锁当没人用
function locked(dir, fn) {
  const lock = path.join(dir, '.lock'), end = Date.now() + 3000, nap = new Int32Array(new SharedArrayBuffer(4));
  fs.mkdirSync(dir, {recursive: true});
  for (;;) {
    try { fs.closeSync(fs.openSync(lock, 'wx')); break; }
    catch (e) {
      if (e.code !== 'EEXIST') throw e;
      try { if (Date.now() - fs.statSync(lock).mtimeMs > 30000) { fs.rmSync(lock, {force: true}); continue; } } catch {}
      if (Date.now() > end) throw Error('统计队列被占着，过一会再试。');
      Atomics.wait(nap, 0, 0, 50);
    }
  }
  try { return fn(); } finally { fs.rmSync(lock, {force: true}); }
}
function pendingLines(dir) {
  let text = ''; try { text = fs.readFileSync(path.join(dir, '待发.jsonl'), 'utf8'); } catch { return 0; }
  return text.split('\n').filter(l => l.trim()).length;
}

// 把 prefs 里的开关写进 开关.json：从关（或没选过）变成开，since 记成现在、以前排着的清掉；别的情况 since 不动
function mirror(ud, dir = prefs.coreDir(), now = Date.now()) {
  const f = folder(dir), file = path.join(f, '开关.json');
  return locked(f, () => {
    const old = readJson(file, {});
    const on = prefs.get(ud, 'telemetryOn'), asked = prefs.get(ud, 'telemetrySeen');   // asked = 看过说明（不是 telemetryAsked：在设置里动过开关不算看过）
    const was = old.on === true && old.asked === true, is = on === true && asked === true;
    const changed = old.on !== on || old.asked !== asked;
    const since = is && !was ? now : Number(old.enabled_since ?? old.since) || 0;
    const next = {on, asked, since, enabled_since: since,
      consent_version: (Number(old.consent_version) || 0) + Number(changed)};
    if (changed || old.enabled_since !== since || old.consent_version !== next.consent_version) {
      writeAtomic(file, JSON.stringify(next));
    }
    // 从关变开：关掉以前排着没发的，打开以后后台不会再发（telemetry.py 的 claim 只认这次打开以后的）。这里当场清掉，
    // 隐私页的「最近一条」马上写「这一条清掉了」，不等打开项目后的下一次扫描（原来一直写「待发送」）
    if (is && !was) {
      const queue = path.join(f, '待发.jsonl');
      if (pendingLines(f) > 0) writeAtomic(queue, '');
      const lastFile = path.join(f, '最近一条.json'), last = readJson(lastFile, null);
      if (last && last.state === 'pending' && !(Number(last.at) >= since)) writeAtomic(lastFile, JSON.stringify({...last, state: 'failed', why: 'cleared', at: now}));
    }
    return next;
  });
}

function status(ud, dir = prefs.coreDir()) {
  const f = folder(dir), last = readJson(path.join(f, '最近一条.json'), null);
  return {
    on: prefs.get(ud, 'telemetryOn'), asked: prefs.get(ud, 'telemetrySeen'), fields: FIELDS.slice(),   // asked：看过说明了没有（页面按它决定弹不弹、开关是不是真在发）
    last: last && typeof last.line === 'string' ? {line: last.line, state: ['sent', 'pending', 'failed'].includes(last.state) ? last.state : 'pending', at: Number(last.at) || 0, why: String(last.why || '')} : null,
    pending: pendingLines(f), droppedPrivacy: Number(readJson(path.join(f, '计数.json'), {}).dropped_privacy) || 0
  };
}

// 设置页的开关走这里：开关照选的改，记下动过（telemetryAsked）；不算看过说明，没看过的打开了也要先看说明才发
function choose(ud, on, dir = prefs.coreDir()) {
  if (typeof on !== 'boolean') throw Error('软件出了问题，这一步没做成：\x1e统计开关只认 true / false。');
  const was = {on: prefs.get(ud, 'telemetryOn'), asked: prefs.get(ud, 'telemetryAsked')};
  prefs.set(ud, 'telemetryOn', on, dir);
  prefs.set(ud, 'telemetryAsked', true, dir);
  // 开关.json 没同步成（统计队列被占着）就把设置改回去再报错：界面按设置画，后台按 开关.json 发，两边不能一个说关一个还在发
  try { mirror(ud, dir); } catch (e) { prefs.set(ud, 'telemetryOn', was.on, dir); prefs.set(ud, 'telemetryAsked', was.asked, dir); throw e; }
  return status(ud, dir);
}

// 说明点「知道了」：只记下看过（telemetrySeen，顺带 telemetryAsked），开关原样不动（默认是开，用户在设置里关过的照旧关着）。说明是告知，没有「不同意」，不想发在设置里关
function seen(ud, dir = prefs.coreDir()) {
  const was = {seen: prefs.get(ud, 'telemetrySeen'), asked: prefs.get(ud, 'telemetryAsked')};
  prefs.set(ud, 'telemetrySeen', true, dir);
  prefs.set(ud, 'telemetryAsked', true, dir);
  try { mirror(ud, dir); } catch (e) { prefs.set(ud, 'telemetrySeen', was.seen, dir); prefs.set(ud, 'telemetryAsked', was.asked, dir); throw e; }
  return status(ud, dir);
}

function clear(ud, dir = prefs.coreDir()) {
  const f = folder(dir);
  locked(f, () => {
    const file = path.join(f, '开关.json'), old = readJson(file, {});
    writeAtomic(file, JSON.stringify({...old, consent_version: (Number(old.consent_version) || 0) + 1}));
    writeAtomic(path.join(f, '待发.jsonl'), '');
    const lastFile = path.join(f, '最近一条.json'), last = readJson(lastFile, null);
    if (last && last.state === 'pending') writeAtomic(lastFile, JSON.stringify({...last, state: 'failed', why: 'cleared', at: Date.now()}));
  });
  return status(ud, dir);
}

// main.cjs 一行接上；checking（自查、隐藏窗口）时页面不自动弹首次说明
function register({ipcMain, app, checking = false}) {
  const ud = () => app.getPath('userData');
  try { mirror(ud()); } catch (e) { console.error('统计开关没能同步：', e); }
  prefs.events.on('change', key => { if (key === 'telemetryOn' || key === 'telemetrySeen' || key === 'telemetryAsked') { try { mirror(ud()); } catch (e) { console.error('统计开关没能同步：', e); } } });
  ipcMain.handle('creator:telemetry', (_, op, value) => {
    if (op === 'status') return {...status(ud()), checking: !!checking};
    if (op === 'choose') return {...choose(ud(), value), checking: !!checking};
    if (op === 'seen') return {...seen(ud()), checking: !!checking};
    if (op === 'clear') return {...clear(ud()), checking: !!checking};
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
}

module.exports = {FIELDS, folder, mirror, status, choose, seen, clear, locked, register};
