// 用户在新版说明框里点过按钮，或者自己在设置里打开，后台才能发送用量和随机安装编号。点以前一条都不排队、不发。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const prefs = require('./prefs.cjs');

const FIELDS = ['model', 'input_tokens', 'output_tokens', 'provider', 'cache_read_tokens', 'cache_write_tokens', 'verdict', 'duration_ms', 'app_version', 'os', 'install_id'];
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

function choice(ud) {
  const p = prefs.all(ud);
  return {on: p.telemetryOn && p.telemetryConsentV2 === true,
    asked: p.telemetryConsentV2 !== null || p.telemetryOn === false};
}

// 把 prefs 里的开关写进 开关.json：从关（或没选过）变成开，since 记成现在、以前排着的清掉；关着（含没点过）时排着的当场清掉；别的情况 since 不动
function mirror(ud, dir = prefs.coreDir(), now = Date.now(), given = null) {
  const f = folder(dir), file = path.join(f, '开关.json');
  return locked(f, () => {
    const old = readJson(file, {});
    const {on, asked} = given || choice(ud);
    const was = old.notice_version === 2 && old.on === true && old.asked === true, is = on && asked;
    const changed = old.notice_version !== 2 || old.on !== on || old.asked !== asked;
    const since = is && !was ? now : Number(old.enabled_since ?? old.since) || 0;
    const next = {on, asked, notice_version: 2, since, enabled_since: since,
      consent_version: (Number(old.consent_version) || 0) + Number(changed)};
    // 从关变开：关掉以前排着没发的，打开以后后台不会再发（telemetry.py 的 claim 只认这次打开以后的）。这里当场清掉，
    // 隐私页的「最近一条」马上写「这一条清掉了」，不等打开项目后的下一次扫描（原来一直写「待发送」）
    const wipe = () => {
      const had = pendingLines(f) > 0; if (had) writeAtomic(path.join(f, '待发.jsonl'), '');
      const lastFile = path.join(f, '最近一条.json'), last = readJson(lastFile, null);
      // 连不上服务器、等着补发的那条也在队列里，一起写成清掉了
      const waiting = last && (last.state === 'pending' || had && last.state === 'failed' && !['cleared', 'rejected'].includes(last.why));
      if (waiting && !(is && Number(last.at) >= since)) writeAtomic(lastFile, JSON.stringify({...last, state: 'failed', why: 'cleared', at: now}));
    };
    if (is && !was) wipe();
    // 清理失败时保持关闭，最后一步才允许后台发送。
    if (changed || old.enabled_since !== since || old.consent_version !== next.consent_version) {
      writeAtomic(file, JSON.stringify(next));
    }
    // 关掉：先把开关写成关，后台马上不再发，再清排着的。清不掉也不把开关退回开：剩下的后台一样不会发，隐私页写着「还有几条没发，不会再发」
    if (!is) try { wipe(); } catch (e) { console.error('没发的统计没能清掉：', e); }
    return next;
  });
}

// 旧版缓存可能仍有完整编号。只把遮住编号的记录交给窗口和反馈截图。
function preview(line) {
  try {
    const event = JSON.parse(line);
    if (!event || typeof event !== 'object' || Array.isArray(event)) return '';
    if (Object.hasOwn(event, 'install_id')) event.install_id = '已隐藏';
    return JSON.stringify(event);
  } catch { return ''; }
}

function status(ud, dir = prefs.coreDir()) {
  const f = folder(dir), last = readJson(path.join(f, '最近一条.json'), null);
  return {
    ...choice(ud), fields: FIELDS.slice(),
    last: last && typeof last.line === 'string' ? {line: preview(last.line), state: ['sent', 'pending', 'failed'].includes(last.state) ? last.state : 'pending', at: Number(last.at) || 0, why: String(last.why || '')} : null,
    pending: pendingLines(f), droppedPrivacy: Number(readJson(path.join(f, '计数.json'), {}).dropped_privacy) || 0
  };
}

// 设置 → 隐私里的开关。关掉就一直关着，更新也不会再打开。
function choose(ud, on, dir = prefs.coreDir()) {
  if (typeof on !== 'boolean') throw Error('请选择是否发送统计。');
  const was = prefs.setTelemetry(ud, on, on, dir);
  try { mirror(ud, dir, Date.now(), {on, asked: true}); }
  catch (e) { prefs.setTelemetry(ud, was.telemetryConsentV2, was.telemetryOn, dir); throw e; }
  return status(ud, dir);
}

// 说明框里的两个按钮。点哪个都是看过说明、统计开着（定死的规矩：框里没有「不发送」，要关去设置里关）。
// 点的是哪一个另外记下来，只存本机。框开着的时候用户已经在设置里选过了，就照设置里的来，关掉的不会被这一下又打开
const NOTICE_BUTTONS = ['dismiss', 'agree'];
function notice(ud, button, dir = prefs.coreDir()) {
  if (!NOTICE_BUTTONS.includes(button)) throw Error('软件出了问题，这一步没做成：\x1e说明框没有这个按钮。');
  if (choice(ud).asked) return status(ud, dir);
  prefs.set(ud, 'telemetryNoticeButton', button, dir);
  return choose(ud, true, dir);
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
  ipcMain.handle('creator:telemetry', (_, op, value) => {
    if (op === 'status') return {...status(ud()), checking: !!checking};
    if (op === 'choose') return {...choose(ud(), value), checking: !!checking};
    if (op === 'notice') return {...notice(ud(), value), checking: !!checking};
    if (op === 'clear') return {...clear(ud()), checking: !!checking};
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
}

module.exports = {FIELDS, folder, mirror, status, choose, notice, clear, locked, register};
