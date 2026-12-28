// 匿名用量统计的开关。规矩 2026-12-27 重新定过，telemetry-notice.test.cjs 守着：
// 默认开着。新装的、更新上来没选过的、点过旧说明框的，说明框（ui/telemetry-notice.js）出现在屏幕上以前只在本机记，出现以后就可以发，不用等点按钮。
// 以前自己在设置里关掉过的，这一版也重新打开，但是要等他点过说明框的按钮才记、才发（hold）；他再在设置里关一次，就一直关着，以后的更新不许再动它。
// 说明框的两个按钮点哪个都是开着，点过不再弹；没点就关了软件的，下次再弹。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const prefs = require('./prefs.cjs'), tally = require('./tally.cjs');
const WORDS = require('./telemetry_names.json').text;

const folder = (dir = prefs.coreDir()) => path.join(dir, '统计');

function readJson(file, fallback) {
  try { const v = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')); return v && typeof v === 'object' && !Array.isArray(v) ? v : fallback; }
  catch { return fallback; }
}
function writeAtomic(file, text) {
  fs.mkdirSync(path.dirname(file), {recursive: true});
  const tmp = file + '.' + process.pid + '.tmp', nap = new Int32Array(new SharedArrayBuffer(4));
  fs.writeFileSync(tmp, text, 'utf8');
  for (let i = 0; ; i++) try { fs.renameSync(tmp, file); return; } catch (e) { if (i > 20 || !['EPERM', 'EACCES', 'EBUSY'].includes(e.code)) throw e; Atomics.wait(nap, 0, 0, 20); }   // telemetry.py 正读着的那一下换不了名，等一等
}
// 和 telemetry.py 的 Lock 同一个锁文件：新建成功才算拿到，30 秒以上的旧锁当没人用
function locked(dir, fn) {
  const lock = path.join(dir, '.lock'), end = Date.now() + 3000, nap = new Int32Array(new SharedArrayBuffer(4));
  fs.mkdirSync(dir, {recursive: true});
  for (;;) {
    try { fs.closeSync(fs.openSync(lock, 'wx')); break; }
    catch (e) {
      if (!['EEXIST', 'EPERM', 'EACCES'].includes(e.code)) throw e;
      try { if (Date.now() - fs.statSync(lock).mtimeMs > 30000) { fs.rmSync(lock, {force: true}); continue; } } catch {}
      if (Date.now() > end) throw Error('统计的账被占着，过一会再试。');
      Atomics.wait(nap, 0, 0, 50);
    }
  }
  try { return fn(); } finally { fs.rmSync(lock, {force: true, maxRetries: 10, retryDelay: 20}); }
}

// prefs 里存的几样合起来是哪一种。telemetryV3：null 说明框还没出现过，shown 出现过没点，done 点过按钮或在设置里打开过，off 在这一版以后的设置里关掉。
// 旧版的两项（telemetryOn、telemetryConsentV2）照样一起写：退回旧版也认得他关过；点过以后又在旧版里关掉的，回来照样算关
// prefs 坏了、读不到、被删了，telemetryV3 就是空的：这时认 开关.json 里上次记下的那一种，关过的不能因为设置文件坏了又打开
function choice(ud, dir = prefs.coreDir()) {
  const p = prefs.all(ud), wasOff = p.telemetryOn === false || p.telemetryConsentV2 === false, had = p.telemetryV3 === null ? readJson(path.join(folder(dir), '开关.json'), null) : null;
  if (had && had.notice_version === 3 && (had.on !== true || had.asked === true)) return {on: had.on === true, asked: true, shown: true, hold: false};
  if (had && had.notice_version === 3) return {on: true, asked: false, shown: had.shown === true, hold: had.hold === true || wasOff};
  if (p.telemetryV3 === 'off' || p.telemetryV3 === 'done' && wasOff) return {on: false, asked: true, shown: true, hold: false};
  if (p.telemetryV3 === 'done') return {on: true, asked: true, shown: true, hold: false};
  return {on: true, asked: false, shown: p.telemetryV3 === 'shown', hold: wasOff};
}

// 攒在本机还没发的，当场清掉。老版本攒的（包括无头那份）也在这里清
const OLD = ['待发.jsonl', '计数.json', path.join('无头', '待发.jsonl'), path.join('无头', '计数.json'), path.join('无头', '最近一条.json')];
function wipe(f, all) {
  let list = []; if (all) try { list = fs.readdirSync(path.join(f, '动作')); } catch {}
  for (const n of [...list.filter(n => n.endsWith('.jsonl')).map(n => path.join('动作', n)), ...OLD, ...(all ? ['每日.json', '最近一条.json'] : [])]) fs.rmSync(path.join(f, n), {force: true, maxRetries: 5, retryDelay: 20});
}
// 把 prefs 的选择写进 开关.json 给 telemetry.py 和 tally.cjs 看。从不能记变成能记，since 记成现在，以前的一律不算
function mirror(ud, dir = prefs.coreDir(), now = Date.now()) {
  const f = folder(dir), file = path.join(f, '开关.json');
  return locked(f, () => {
    const had = readJson(file, null), old = had && had.notice_version === 3 ? had : null, {on, asked, shown, hold} = choice(ud, dir);
    const may = on && !hold, could = !!old && old.on === true && old.hold !== true;
    const fresh = old ? old.fresh : Number(!had && !fs.existsSync(path.join(f, '安装', '编号')));   // 这台电脑头一次见到小薇的统计：以前哪一版都没开过
    const next = {notice_version: 3, on, asked, shown, hold, since: may && !could ? now : Number(old && old.since) || 0, fresh};
    if (JSON.stringify(old) !== JSON.stringify(next)) writeAtomic(file, JSON.stringify(next));   // 先写开关再清：清不掉也不会再发
    if (!may) wipe(f, true); else if (!old) { wipe(f, false); if (had) fs.rmSync(path.join(f, '最近一条.json'), {force: true}); }   // 老版本攒的那种格式不再发
    return next;
  });
}

// 本机留的那一条里编号已经遮住；读到带编号的旧格式也再遮一次
function preview(line) {
  try {
    const event = JSON.parse(line);
    if (!event || typeof event !== 'object' || Array.isArray(event)) return '';
    for (const k of ['id', 'install_id']) if (Object.hasOwn(event, k)) event[k] = '已隐藏';
    return JSON.stringify(event);
  } catch { return ''; }
}
function status(ud, dir = prefs.coreDir()) {
  const last = readJson(path.join(folder(dir), '最近一条.json'), null);
  return {...choice(ud, dir), words: WORDS, last: last && {line: typeof last.line === 'string' ? preview(last.line) : '', state: ['sent', 'pending', 'failed'].includes(last.state) ? last.state : 'pending', at: Number(last.at) || 0, why: String(last.why || '')}};
}
function save(ud, v3, on, dir) {
  const was = prefs.setTelemetry(ud, on, on, dir, v3);
  try { mirror(ud, dir); } catch (e) { prefs.setTelemetry(ud, was.telemetryConsentV2, was.telemetryOn, dir, was.telemetryV3); throw e; }
}
// 设置 → 隐私里的开关。关掉就一直关着
function choose(ud, on, dir = prefs.coreDir()) {
  if (typeof on !== 'boolean') throw Error('请选择是否发送统计。');
  save(ud, on ? 'done' : 'off', on, dir);
  return status(ud, dir);
}
// 说明框真的画在屏幕上了：从这一刻起可以发（以前关掉过的除外）
function shown(ud, dir = prefs.coreDir()) {
  if (prefs.get(ud, 'telemetryV3') === null) { prefs.set(ud, 'telemetryV3', 'shown', dir); mirror(ud, dir); }
  return status(ud, dir);
}
// 说明框里的两个按钮。点哪个都是开着，点的是哪一个只记在本机
const NOTICE_BUTTONS = ['dismiss', 'agree'];
function notice(ud, button, dir = prefs.coreDir()) {
  if (!NOTICE_BUTTONS.includes(button)) throw Error('软件出了问题，这一步没做成：\x1e说明框没有这个按钮。');
  if (choice(ud, dir).asked) return status(ud, dir);
  prefs.set(ud, 'telemetryNoticeButton', button, dir);
  return choose(ud, true, dir);
}

// main.cjs 一行接上；checking（自查、隐藏窗口）时当作说明框已经点过，页面不自动弹
function register({ipcMain, app, BrowserWindow = null, checking = false}) {
  const ud = () => app.getPath('userData');
  try { mirror(ud()); } catch (e) { console.error('统计开关没能同步：', e); }
  const out = st => ({...st, checking: !!checking});
  const out_of_sight = e => { try { const w = BrowserWindow && e && e.sender && BrowserWindow.fromWebContents(e.sender); return w && !w.isVisible() ? w : null; } catch { return null; } };
  const seen = () => { const st = shown(ud()); tally.flushIn(300, true); return out(st); };
  ipcMain.handle('creator:telemetry', (e, op, value) => {
    if (op === 'status') return out(status(ud()));
    if (op === 'shown') {   // 窗口还收着时页面自己看不出来（没露过面的窗口 document.hidden 也是 false）：等它真的露出来才算
      const w = out_of_sight(e); if (!w) return seen();
      w.once('show', () => { try { seen(); } catch (x) { console.error('统计开关没能同步：', x); } }); return out(status(ud()));
    }
    if (op === 'choose') { const st = choose(ud(), value); if (value) { tally.begin(); tally.flushIn(1000, true); } return out(st); }
    if (op === 'notice') { const st = notice(ud(), value); tally.begin(); tally.step('notice'); return out(st); }
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
}

module.exports = {folder, choice, mirror, status, shown, choose, notice, locked, register};
