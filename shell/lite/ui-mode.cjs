// 用哪一套界面：旧界面 classic（shell/index.html 那一套，原样不动）、新界面 lite（本文件夹）、第一次打开时的选择页 choose。
// 记在用户目录（Electron 的 userData）的 ui-mode.json：{ui:'classic'|'lite', by:'user'|'upgrade'|'fallback', failed:连续没加载成功的次数}。
// 没写、写坏了、值不对：当没选过。不碰核心用户目录，不碰旧界面的任何文件。
'use strict';
const fs = require('node:fs'), path = require('node:path');

const FILE = 'ui-mode.json', LOG = 'ui-fallback.log', UIS = ['classic', 'lite'];
// 新界面连续没加载成功这么多次，就当作用户没法用它，改回旧界面并记住
const MAX_FAILED = 2;
// 以前用过旧界面的痕迹，看内容不看文件在不在：软件一起来、页面还没出来，就会先写一个空的 recent.json（最近项目是空的），全新用户目录里它也在。
// 最近项目有一个、设置里存过东西、窗口设置存过东西（旧界面一开就存深浅色）、引导走完或跳过过，才算用过旧界面。升级上来的老用户有其中任何一个，就不弹选择页
const USED = ['recent.json', 'prefs.json', 'shell-settings.json', 'onboard.json'];

function read(ud) {
  let v = null;
  try { v = JSON.parse(fs.readFileSync(path.join(ud, FILE), 'utf8').replace(/^\uFEFF/, '')); } catch { v = null; }
  if (!v || typeof v !== 'object' || Array.isArray(v) || !UIS.includes(v.ui)) return {ui: null, by: null, failed: 0};
  return {ui: v.ui, by: typeof v.by === 'string' ? v.by : 'user', failed: Number.isInteger(v.failed) && v.failed > 0 ? v.failed : 0};
}
function write(ud, ui, by = 'user', failed = 0) {
  if (!UIS.includes(ui)) throw Error('没有这套界面。');
  fs.mkdirSync(ud, {recursive: true});
  const file = path.join(ud, FILE), tmp = file + '.' + process.pid + '.tmp';
  try { fs.writeFileSync(tmp, JSON.stringify({ui, by, failed}), 'utf8'); fs.renameSync(tmp, file); }
  catch (e) { try { fs.rmSync(tmp, {force: true}); } catch {} throw e; }
}
function json(ud, name) { try { return JSON.parse(fs.readFileSync(path.join(ud, name), 'utf8').replace(/^﻿/, '')); } catch { return null; } }
function usedBefore(ud) {
  const recent = json(ud, 'recent.json');
  if (Array.isArray(recent) ? recent.length : recent && typeof recent === 'object' && recent.folder) return true;
  for (const name of ['prefs.json', 'shell-settings.json']) { const v = json(ud, name); if (v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).some(k => !k.startsWith('telemetry'))) return true; }   // 统计说明框（ui/telemetry-notice.js）比选界面先出，它记的那几项不算用过
  const onboard = json(ud, 'onboard.json');
  return !!onboard && (onboard.state === 'skipped' || onboard.state === 'done');
}

// 这次启动开哪一页。env.CREATOR_UI（classic、lite、choose）优先，自查和排查用。
// 自查、截图、启动器检查（checking）没指定时一律旧界面：现有的那些检查都是照旧界面写的，不弹选择页。
// CREATOR_UI=auto：自查里也走真实的判断（不当作 checking），用来验证第一次打开真的弹选择页。
function decide({ud, env = process.env, checking = false}) {
  const forced = env.CREATOR_UI;
  if (forced === 'classic' || forced === 'lite' || forced === 'choose') return forced;
  if (forced === 'auto') checking = false;
  if (checking) return 'classic';
  const m = read(ud);
  if (m.ui === 'lite' && m.failed >= MAX_FAILED) { try { write(ud, 'classic', 'fallback'); } catch {} return 'classic'; }
  if (m.ui) return m.ui;
  if (usedBefore(ud)) { try { write(ud, 'classic', 'upgrade'); } catch {} return 'classic'; }
  return 'choose';
}

// 新界面没加载成功：记一笔（只留最后 200 行），连续失败次数加一。写不了也不报错，不能让回退本身出问题。
function recordFallback(ud, why, now = new Date()) {
  try {
    const m = read(ud);
    if (m.ui === 'lite') write(ud, 'lite', m.by, m.failed + 1);   // 还没选过的人（选择页坏了）不替他记成选了新界面
    const file = path.join(ud, LOG);
    let old = ''; try { old = fs.readFileSync(file, 'utf8'); } catch {}
    const line = now.toISOString() + ' 新界面没能用，这次回到旧界面：' + String(why || '').replace(/\s+/g, ' ').slice(0, 300);
    fs.writeFileSync(file, old.split('\n').filter(Boolean).slice(-199).concat(line).join('\n') + '\n', 'utf8');
  } catch {}
}
// 新界面画好了：清掉连续失败的次数
function recordReady(ud) { try { const m = read(ud); if (m.ui === 'lite' && m.failed) write(ud, 'lite', m.by, 0); } catch {} }

// 核心要知道用户此刻在哪套界面（core/desk/job.py 的 interface()）：「新活先摆几种做法」只给新界面的 Viola，旧界面的说明和以前一样。
// 写在核心用户目录的 界面.json（只有用户能改的文件，成员改了一轮结束会被改回）：先留窗口的回执再写（user_wrote.cjs），内容没变不写。
// 从新界面跳进旧界面的剪辑页、白模页（lite-host 的 jump）还算新界面：用户点「回到对话」就回来了。写不成不报错：核心读到的是上一次的，没有就当旧界面。
const CORE_FILE = '界面.json';
function tellCore(dir, ui) {
  const file = path.join(dir, CORE_FILE), text = JSON.stringify({ui: ui === 'lite' ? 'lite' : 'classic'});
  try { if (fs.readFileSync(file, 'utf8') === text) return false; } catch {}
  const tmp = file + '.' + process.pid + '.tmp';
  try { fs.mkdirSync(dir, {recursive: true}); require('../user_wrote.cjs').vouch(dir, file, text); fs.writeFileSync(tmp, text, 'utf8'); fs.renameSync(tmp, file); return true; }
  catch { try { fs.rmSync(tmp, {force: true}); } catch {} return false; }
}

module.exports = {FILE, LOG, UIS, MAX_FAILED, USED, CORE_FILE, read, write, usedBefore, decide, recordFallback, recordReady, tellCore};
