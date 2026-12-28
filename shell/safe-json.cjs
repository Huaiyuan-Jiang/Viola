'use strict';
// 读写窗口侧 JSON 文件的公用小工具：
// - Windows 上遇到杀毒软件/网盘同步短暂占用（EBUSY/EPERM/EACCES）先重试一小会（patiently）；
// - 仍读不到：算「暂时不可读」（unreadable），绝不覆盖原文件；
// - 文件内容已损坏或格式不对（corrupt）：按需先改名备份（.bad-时间）再按空表恢复，并把路径和备份位置告诉用户一次。
const fs = require('node:fs'), path = require('node:path');

const RETRY_CODES = new Set(['EBUSY', 'EPERM', 'EACCES']);
const RETRY_MS = [20, 40, 80, 120, 200, 250, 250, 250];
const sleepBuf = typeof SharedArrayBuffer === 'function' ? new Int32Array(new SharedArrayBuffer(4)) : null;
let tmpSeq = 0;

function pauseSync(ms) {
  if (sleepBuf && typeof Atomics === 'object' && typeof Atomics.wait === 'function') {
    try { Atomics.wait(sleepBuf, 0, 0, ms); return; } catch {}
  }
  const until = Date.now() + ms;
  while (Date.now() < until) { /* fallback */ }
}

function patiently(fn, delays = RETRY_MS) {
  for (let i = 0; ; i++) {
    try { return fn(); } catch (e) {
      if (!e || !RETRY_CODES.has(e.code) || i >= delays.length) throw e;
      pauseSync(delays[i]);
    }
  }
}

function stamp(now = new Date()) {
  const p = n => String(n).padStart(2, '0');
  return `${now.getFullYear()}${p(now.getMonth() + 1)}${p(now.getDate())}-${p(now.getHours())}${p(now.getMinutes())}${p(now.getSeconds())}`;
}

function writeAtomic(file, text, f = fs, delays = RETRY_MS) {
  f.mkdirSync(path.dirname(file), {recursive: true});
  const tmp = `${file}.${process.pid}.${++tmpSeq}.tmp`;
  try {
    f.writeFileSync(tmp, text, 'utf8');
    patiently(() => f.renameSync(tmp, file), delays);
  } catch (e) {
    try { f.rmSync(tmp, {force: true}); } catch {}
    throw e;
  }
}

function backupCorrupt(file, f = fs, delays = RETRY_MS) {
  const base = `${file}.bad-${stamp()}`;
  let dest = base, n = 0;
  while (f.existsSync(dest)) dest = `${base}-${++n}`;
  patiently(() => f.renameSync(file, dest), delays);
  return dest;
}

function readJson(file, check, {quarantine = false, f = fs, delays = RETRY_MS} = {}) {
  let raw;
  try {
    raw = patiently(() => f.readFileSync(file, 'utf8'), delays);
  } catch (e) {
    if (e && e.code === 'ENOENT') return {state: 'missing', value: null};
    return {state: 'unreadable', error: e};
  }
  let value;
  try { value = JSON.parse(raw.replace(/^\uFEFF/, '')); } catch { value = undefined; }
  if (value !== undefined && (!check || check(value))) return {state: 'ok', value};
  if (!quarantine) return {state: 'corrupt', backup: null};
  try {
    const backup = backupCorrupt(file, f, delays);
    return {state: 'corrupt', backup};
  } catch (e) {
    return {state: 'unreadable', error: e};
  }
}

function isPlainObject(v) { return !!v && typeof v === 'object' && !Array.isArray(v); }

function shellSettingsStore(fileFn, {onNotice, f = fs, delays = RETRY_MS} = {}) {
  let notified = '';
  function sayOnce(msg) { if (msg && msg !== notified) { notified = msg; if (onNotice) onNotice(msg); } }
  function read(strict = false) {
    const file = fileFn();
    const got = readJson(file, isPlainObject, {quarantine: true, f, delays});
    if (got.state === 'ok') return got.value;
    if (got.state === 'missing') return {};
    if (got.state === 'corrupt') {
      sayOnce(`窗口设置文件（${file}）已损坏，已备份到 ${got.backup} 并按默认设置恢复，现在可以继续保存。`);
      return {};
    }
    if (strict) throw Error(`窗口设置文件（${file}）现在读不到或被其他程序占着，这次没有改。等几秒再试。`);
    return {};
  }
  function save(v) { writeAtomic(fileFn(), JSON.stringify(v), f, delays); }
  function update(change) { const s = read(true); if (change(s) === false) return; save(s); }
  return {read, save, update};
}

function recentsStore(fileFn, {onNotice, f = fs, delays = RETRY_MS} = {}) {
  let loaded = false, saved = '', notified = '';
  function sayOnce(msg) { if (msg && msg !== notified) { notified = msg; if (onNotice) onNotice(msg); } }
  const isRecents = v => Array.isArray(v) || (isPlainObject(v) && typeof v.folder === 'string');
  function load() {
    const file = fileFn();
    const got = readJson(file, isRecents, {quarantine: true, f, delays});
    if (got.state === 'ok') {
      const list = Array.isArray(got.value) ? got.value : [got.value];
      loaded = true;
      saved = JSON.stringify(list);
      return list;
    }
    if (got.state === 'missing') { loaded = true; saved = ''; return []; }
    if (got.state === 'corrupt') {
      loaded = true; saved = '';
      sayOnce(`最近项目记录（${file}）已损坏，已备份到 ${got.backup} 并重新开始记录。`);
      return [];
    }
    loaded = false;
    return [];
  }
  function save(list, mergeFn) {
    const file = fileFn();
    let target = list;
    if (!loaded) {
      const got = readJson(file, isRecents, {quarantine: true, f, delays});
      if (got.state === 'unreadable') return {saved: false, list: target};
      if (got.state === 'ok') {
        const disk = Array.isArray(got.value) ? got.value : [got.value];
        const seen = new Set(target.map(x => x && x.folder));
        target = mergeFn ? mergeFn(target, disk) : [...target, ...disk.filter(x => x && !seen.has(x.folder))];
      } else if (got.state === 'corrupt') {
        sayOnce(`最近项目记录（${file}）已损坏，已备份到 ${got.backup} 并重新开始记录。`);
      }
    }
    const text = JSON.stringify(target);
    if (text === saved) { loaded = true; return {saved: false, list: target}; }
    try { writeAtomic(file, text, f, delays); }
    catch (e) { sayOnce('最近项目没有保存成功，请稍后再试。'); throw e; }
    loaded = true;
    saved = text;
    return {saved: true, list: target};
  }
  function seed(list) { loaded = true; saved = JSON.stringify(list); return list; }
  return {load, save, seed, isLoaded: () => loaded};
}

module.exports = {RETRY_CODES, patiently, writeAtomic, readJson, isPlainObject, shellSettingsStore, recentsStore};
