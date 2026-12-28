// 匿名用量统计：窗口主进程这一头，只管把发生的事记成一行一行（统计/动作/window-….jsonl），折算和发送在 shell/telemetry.py。
// 一行只有时刻、名字和次数，名字只许用 shell/telemetry_names.json 里写死的，不在里面的不记。这里看得到参数和回来的结果，只挑出是哪一种，原文一个字都不留。
// 能不能记看 统计/开关.json（telemetry-ipc.cjs 写），每记一行看一次。记不下来就算了，不影响干活。
'use strict';
const fs = require('node:fs'), path = require('node:path'), {spawn} = require('node:child_process');
const NAMES = require('./telemetry_names.json');
const STEPS = new Set(Object.keys(NAMES.steps)), COUNTS = new Set(Object.entries(NAMES.counts).flatMap(([g, o]) => Object.keys(o).map(n => g + '.' + n)));
const TEN = 600000;

let on = null;   // start 以后才有：{dir, source, version, test, python, spawns, front}
let file = null, bornAt = 0, timer = null, due = 0, child = null, quitting = false;
const seen = new Map(), once = new Set(), stamps = new Set();

const local = url => /^https?:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//.test(String(url || ''));
// 和 telemetry.py 的 offline 同一套：考题、自查、没出包的源码（版本 0.1.0）、换过用户目录的，当统计不存在；指明了本机假服务器的照它的来
function live({env, version, appData, coreDir, checking}) {
  if (env.CREATOR_TELEMETRY === 'off') return false;   // 命令里写了 --telemetry off：它叫起来的出片也不记
  if (local(env.CREATOR_TELEMETRY_ENDPOINT)) return true;
  if (checking || version === '0.1.0' || env.CREATOR_FAKE_ONLY === '1' || ['CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR'].some(k => env[k])) return false;
  const same = p => path.resolve(String(p)).toLowerCase();
  return !!appData && same(coreDir) === same(path.join(appData, '小薇'));
}
function start({app, source = 'window', checking = false, python = null, front = null, env = process.env, coreDir = require('./prefs.cjs').coreDir()}) {
  on = null;
  let version, appData; try { version = require('./package.json').version; appData = app.getPath('appData'); } catch (e) { console.error('匿名用量统计没接上：', e && e.message); return false; }   // appData 是问系统要的，改环境变量改不了它。统计接不上不能挡住开窗口和出片
  on = live({env, version, appData, coreDir, checking}) ? {dir: path.join(coreDir, '统计'), source, version, test: env.CREATOR_TELEMETRY_TEST === '1' ? 1 : 0, python, front, env} : null;
  return !!on;
}

// 现在记不记、发不发：两样都看开关文件，telemetry.py 的 state 是同一套
function state() {
  if (!on) return 'offline';
  for (let i = 0; ; i++) {
    try {
      const s = JSON.parse(fs.readFileSync(path.join(on.dir, '开关.json'), 'utf8').replace(/^\uFEFF/, ''));
      if (!s || s.notice_version !== 3) return 'hold';   // 窗口一打开就先把开关换成这一版的写法；还没换好时不记
      return s.on !== true ? 'off' : s.hold === true ? 'hold' : s.shown === true || fs.existsSync(path.join(on.dir, '无头说过.json')) ? 'on' : 'quiet';
    } catch (e) { if (e.code === 'ENOENT' || i > 2) return 'hold'; }
  }
}
function line(row) {
  const st = state();
  if (st !== 'on' && st !== 'quiet') return false;
  const now = Date.now();
  try {
    if (!file || now - bornAt > 43200000) { file = path.join(on.dir, '动作', `${on.source}-${process.pid}-${now}.jsonl`); bornAt = now; }
    fs.mkdirSync(path.dirname(file), {recursive: true});
    const head = fs.existsSync(file) ? '' : JSON.stringify({app: on.version, test: on.test}) + '\n';
    fs.appendFileSync(file, head + JSON.stringify(row) + '\n', 'utf8');
    return true;
  } catch (e) { console.error('匿名用量统计没记下来：', e && e.code); return false; }
}
// 走到了哪一步：每次打开软件各记一次就够
function step(name) {
  if (!on || !STEPS.has(name) || once.has('step.' + name)) return false;
  if (!line({t: Date.now(), k: 'step', v: name})) return false;
  once.add('step.' + name); flushIn(3000, true); return true;
}
function count(name, n = 1) {
  if (on && on.source === 'window' && COUNTS.has(name) && !name.startsWith('from.')) first('from.window');   // 一直开着没关的，第二天接着用，那天也算自己开的
  if (!on || !COUNTS.has(name) || !line({t: Date.now(), k: 'n', v: name, c: n})) return false;
  if (/^(bad|link-no)\./.test(name)) flushIn(3000, true); else flushIn(60000);
  return true;
}
function first(name) { const k = name + new Date(Date.now() + 28800000).toISOString().slice(0, 10); if (once.has(k)) return false; const ok = count(name); if (ok) once.add(k); return ok; }   // 这次打开软件，一天（北京时间）只记一次
function page(name) { const k = 'page.' + name, t = seen.get(k) || 0, now = Date.now(); seen.set(k, now); return now - t > TEN && count(k); }   // 十分钟里来回切算一次

// ── 发：有新东西时起一次 telemetry.py，它折算好、该发就发，跑完就退 ──
let hurry = false;
function flushIn(ms, soon = false) {
  if (!on || !on.python || quitting) return;
  hurry = hurry || soon;
  const at = Date.now() + ms;
  if (timer && due <= at) return;
  clearTimeout(timer); due = at; timer = setTimeout(flush, ms); if (timer.unref) timer.unref();
}
function args(...more) { return ['-I', '-B', '-X', 'utf8', path.join(__dirname, 'telemetry.py'), 'flush', ...more]; }
function flush() {
  timer = null;
  if (!on || quitting || state() !== 'on') return;   // 说明框还没出现过：只记着，出现时 shown 会再叫
  if (child) return flushIn(2000);
  const soon = hurry; hurry = false; let out = '';
  try { child = spawn(on.python, args(...(soon ? ['soon'] : [])), {env: on.env, windowsHide: true, stdio: ['ignore', 'pipe', 'ignore']}); }
  catch { child = null; return; }
  const me = child, kill = setTimeout(() => { try { me.kill(); } catch {} }, 60000); if (kill.unref) kill.unref();
  me.stdout.on('data', b => { out = (out + b).slice(-2000); });
  const end = () => { clearTimeout(kill); if (child !== me) return; child = null; let r = null; try { r = JSON.parse(out); } catch {} if (r && r.left > 0) flushIn(Math.max(5, Number(r.again) || 60) * 1000); };
  me.on('error', end); me.on('close', end);
}
// 真的要退出了：另起一次最多三秒的，窗口不等它；正在跑的那次让它自己跑完（它可能正拿着账的锁，半路停掉锁就留下了）。更新换文件重启的停掉，也不另起，免得占着程序文件
function close({restarting = false} = {}) {
  if (!on || quitting) return;
  quitting = true; clearTimeout(timer);
  if (restarting) try { if (child) child.kill(); } catch {}
  try { fs.rmSync(path.join(on.dir, OPEN), {force: true}); } catch {}
  if (restarting || !on.python || state() !== 'on' || !file) return;
  try { const c = spawn(on.python, args('soon', 'last'), {env: on.env, windowsHide: true, detached: true, stdio: 'ignore'}); c.on('error', () => {}); c.unref(); } catch {}
}

// ── 打开、没正常关、崩溃 ──
const OPEN = '开着';
function begin() { step('open'); first('from.window'); }   // 以前关掉的人点过说明框以后才走得通，那时再叫一次
function opened() {
  if (!on) return;
  const mark = path.join(on.dir, OPEN), dirty = fs.existsSync(mark);
  try { fs.mkdirSync(on.dir, {recursive: true}); fs.writeFileSync(mark, String(process.pid)); } catch {}
  begin(); if (dirty) count('bad.not-closed');
}
function watch(app) {
  if (!on) return;
  app.on('child-process-gone', (_e, d) => { if (d && d.type === 'GPU' && !['clean-exit', 'killed'].includes(d.reason)) count('bad.gpu-crash'); });
  app.on('render-process-gone', (_e, _w, d) => { if (d && !['clean-exit', 'killed'].includes(d.reason)) count('bad.page-crash'); });
  process.on('uncaughtExceptionMonitor', () => { count('bad.main-crash'); });
}

// ── 手动剪：每存一次盘，把这次新添的「用户改了什么」归成几种 ──
const CUTS = [['add', /^加了素材|^替换了素材/], ['undo', /^(撤销|恢复)：/], ['split', /^分割/], ['delete', /删|剪切|撤掉/], ['speed', /变速/], ['reverse', /倒放/], ['transition', /转场/], ['sound', /音效|配乐|淡入|淡出/], ['volume', /音量|响度|静音|口播剪口/], ['mask', /蒙版|抠/],
  ['grade', /调节|调色|滤镜|亮度|对比|饱和/], ['effect', /特效|动画|效果|关键帧|曲线/], ['text', /文字|字幕|字体|字卡|对齐|字号/], ['trim', /裁剪|拉长|缩短|时长|同步裁/], ['move', /移动|挪|粘贴/], ['picture', /位置|大小|镜像|转 90|画布|混合模式|不透明|缩放|定格/]];
const cutName = label => { const s = String(label || '').replace(/「[^」]*」/g, ''); return (CUTS.find(([, rx]) => rx.test(s)) || ['other'])[0]; };   // 引号里是用户的字和文件名，先去掉，只认前后那几个字
const startedAt = new Date().toISOString();
function edits(doc) {
  if (!on || !doc || !Array.isArray(doc.changes)) return;
  const got = {};
  for (const c of doc.changes) {
    if (!c || c.by !== '用户' || typeof c.at !== 'string' || c.at < startedAt || stamps.has(c.at + c.what)) continue;
    stamps.add(c.at + c.what); const n = 'cut.' + cutName(c.what); got[n] = (got[n] || 0) + 1;
  }
  if (stamps.size > 4000) for (const s of [...stamps].slice(0, 2000)) stamps.delete(s);
  for (const [n, c] of Object.entries(got)) count(n, c);
}

// ── 导出（cut/export.cjs 每导完一次交一次；AI 导出在另一个进程里，那边自己 start）──
function why(text) {
  const t = String(text || '');
  return /No space left|ENOSPC|not enough space|空间不够/i.test(t) ? 'disk' : /out of memory|Cannot allocate|ENOMEM|内存/i.test(t) ? 'memory' : /EBUSY|EPERM|EACCES|Permission denied|占着|占用/i.test(t) ? 'locked'
    : /编码器出错|nvenc|qsv|amf|hevc_|h264_/i.test(t) ? 'encoder' : /没有找到 ?ffmpeg|找不到 ?ffmpeg|NOPROBE|ENOENT.*ffmpeg/i.test(t) ? 'no-ffmpeg' : 'other';
}
let told = false;   // 这个进程里出片的结果记过了没有
function exported(type, data, {ai = false, trial = false} = {}) {
  told = true;
  if (type === 'export-done') { count(trial ? 'export.trial' : ai ? 'export.ai' : 'export.hand'); if (!trial) step('export'); }
  else if (type === 'export-stopped') count('export.stopped');
  else if (type === 'export-failed') count('bad.export-' + why([data && data.why, data && data.detail].join('\n')));
}

// AI 出片（cut/headless.cjs）还没轮到导出器就没成的：时间线写错、检查没放行、没有编码器。导出器自己报过的不再记
function unmade(r) { if (told || !r || r.state !== 'failed') return; told = true; count('bad.export-' + (r.held ? 'held' : r.noProbe ? 'no-ffmpeg' : r.noEncoder ? 'encoder' : why([r.why, r.detail].join('\n')))); }

// ── 页面叫主进程做的事 ──
const LINK = new Set(Object.keys(NAMES.counts['link-no']));
const install = code => 'install-' + (/disk|space/.test(code) ? 'disk' : /net|offline|download|timeout/.test(code) ? 'net' : code === 'cancelled' ? 'cancelled' : 'other');
// untried：要试一次才知道，不是没接上。页面连不上时自己会再试两次：同一家同一个原因两分钟里只记一次
const lately = new Map(), AGAIN_MS = 120_000;
function refused(r, p) {
  if (!r || r.ok !== false || r.code === 'untried') return;
  const code = LINK.has(r.code) ? r.code : 'other', key = String(p && (p.provider || p.id || p.program) || '') + '|' + code, last = lately.get(key);
  lately.set(key, Date.now()); if (last && Date.now() - last < AGAIN_MS) return;
  count('link-no.' + code);
}
const TRY = ['install', 'key', 'home-key', 'login', 'own-key', 'custom', 'try-free', 'apply', 'pick'];
// 接 AI 那边推给页面的结果（onboard-ipc.cjs 的 send）
function linking(e) {
  if (e && e.type === 'install' && e.stage === 'failed' && !['ffmpeg', 'asr'].includes(e.program)) count('link-no.' + install(String(e.code || '')));
  if (e && e.type === 'login') e.signedIn === true ? step('ai-ok') : count('link-no.login');
}
function onboard([op, p], r) {
  if (op === 'mark' && p && p.state === 'skipped') count('act.ob-skip');
  if (op === 'look') step('ob-look');
  if (TRY.includes(op)) { step('ob-look'); step('ob-try'); }
  if (op === 'scan' && r && Array.isArray(r.providers)) {
    for (const x of r.programs || []) first('found.' + (x && x.id));   // 真找到的程序
    for (const v of r.providers) {
      const id = String(v && v.id || '').replace(/^own-/, '');
      if (id !== 'custom' && !(v.billing && v.billing.length) && (v.installed || v.program && v.program.installed)) first('found.' + id);   // 有付费方式的是一家服务，它靠的程序装着不等于装了它
      if (v.ready) { first('on.' + id); step('ai-ok'); }
    }
  }
  if (['key', 'home-key', 'check', 'own-key', 'custom', 'try-free', 'apply'].includes(op)) refused(r, p);
  if (op === 'home-key' && r && r.ok) { step('ai-ok'); first('on.deepseek'); }   // 新界面首页填 DeepSeek 的 Key：存成就接上了，不再走 scan、apply
  if (op === 'apply' && r && r.ok !== false) { step('ai-ok'); for (const id of p && p.providers || []) first('on.' + String(id).replace(/^own-/, '')); }
}
const media = n => { if (n) { step('media'); count('act.media'); } };
const unsent = r => !!r && (r.submitted === false && !['pending', 'noted'].includes(r.status) || ['blocked', 'cancelled', 'crashed', 'unconfirmed'].includes(r.status));   // 没交出去的不算；核心还没回话、对方闲着先记下的算
const say = r => { if (unsent(r)) return; step('say'); count('act.say'); };
const answer = r => { if (!unsent(r)) count('act.answer'); };
const started = () => { step('project'); count('act.project'); };
// 把放素材的文件夹直接当项目：里面已经有素材，也算放进了素材。只看有没有，名字不记
const footage = dir => { try { return fs.readdirSync(dir).some(n => /\.(mp4|mov|mkv|avi|webm|m4v|mts|m2ts|mxf|mp3|wav|m4a|aac|flac|jpe?g|png|webp|heic|gif)$/i.test(n)); } catch { return false; } };
const HEAR = {
  'creator:onboard': onboard,
  'lite:say': (_, r) => {
    if (!r) return;
    if (r.created) started();
    media(r.brought);   // 这次真复制进来几个；只是提到项目里已有的不算
    if (r.answered) count('act.answer'); else if (r.asked) say();   // 用了哪个预设由 telemetry.py 看这件活记的 预设.json
  },
  'creator:ask': (_, r) => say(r), 'creator:tell': (_, r) => say(r), 'creator:answer': (_, r) => answer(r), 'creator:cancel': (_, r) => { if (!(r && r.status) || ['stopped', 'stopping'].includes(r.status)) count('act.stop'); },
  'creator:new-project': (_, r) => { if (r && r.value) started(); }, 'creator:select': (_, r) => { if (r && !r.folderChoice) step('project'); },   // folderChoice：选的还不是项目，正问用户在哪建
  'creator:confirm-folder': (_, r) => { if (!r) return; started(); if (r.sourceNotice) media(r.sourceNotice.linked); else if (footage(r.folder)) step('media'); },
  'creator:bring': (_, r) => media(r && r.copied && r.copied.length), 'creator:paste': (_, r) => media(r), 'creator:sources': ([op], r) => media(op === 'add' && r && (r.result ? [r.result.linked, r.result.copied].flat().filter(Boolean).length : r.ok !== false)),
  'creator:routes:save': (_, r) => { step('ob-look'); step('ob-try'); if (r && r.usable !== false) { step('ai-ok'); first('on.custom'); } },   // 自己填的别家：试通了才存得下
  'creator:acp:try': ([p]) => { step('ob-look'); step('ob-try'); step('ai-ok'); first('on.' + String(p && p.id || '')); },
  'creator:feedback': ([op]) => { if (op === 'send') count('act.feedback'); },
  'lite:open-classic': ([o]) => { if (o && (o.page === 'cut' || o.page === 'previs')) page(o.page); },
  'creator:cut': ([op], _r, e) => { if (op === 'open' && on.front && e && e.sender === on.front()) page('cut'); },
  'creator:previs': ([op], _r, e) => { if (op === 'open' && on.front && e && e.sender === on.front()) page('previs'); },
  'creator:film': ([op]) => { if (op === 'open') page('film'); }, 'creator:files': ([op, o]) => { if (op === 'list' && !(o && o.auto)) page('files'); }, 'browser:op': ([op]) => { if (op === 'open') page('browser'); },
  'lite:archive': ([op]) => { if (op === 'put' || op === 'back') page('archive'); }, 'creator:timers': ([op]) => { if (op !== 'list') page('timers'); }, 'creator:checks-workshop': ([op]) => { if (op !== 'list') page('checks'); },
  'creator:remote:phone': () => page('remote'), 'creator:remote:serve-start': () => page('remote'), 'creator:into-others': ([op]) => { if (op === 'install' || op === 'try') page('into-others'); }, 'creator:open-ai-talk': () => page('ai-talk'),
  'creator:skills:install': () => page('skills'), 'creator:mcp:install-preset': () => page('tools'), 'creator:mcp:save': () => page('tools'), 'creator:mcp:import': () => page('tools'), 'creator:user-profile': ([op]) => { if (op === 'confirm') page('memory'); }
};
// 导出没开始就被拦下、出错的：导出器还没起，runJob 那边不会报
const FAIL = {
  'creator:cut': ([op], e) => {
    if (op !== 'export-start' || e && e.code === 'BUSY') return;   // 上一个还在导，这次没起
    const x = String(e && e.message || '');
    if (e && e.code === 'STOPPED') count('export.stopped');
    else count('bad.export-' + (e && e.code === 'HELD' ? 'held' : /^这些素材/.test(x) ? 'other' : /ffmpeg/i.test(x) ? 'no-ffmpeg' : e && e.noEncoder ? 'encoder' : why(x)));   // 「这些素材…」后面跟的是文件名，不拿来认
  },
  'creator:acp:try': () => count('link-no.other')
};
// main.cjs 在别的文件登记之前调一次：之后每个频道照旧做事、照旧回话，做完了在旁边记一笔
function listen(ipcMain) {
  const real = ipcMain.handle.bind(ipcMain);
  ipcMain.handle = (channel, fn) => {
    const hear = HEAR[channel], fail = FAIL[channel];
    if (!on || !hear) return real(channel, fn);
    return real(channel, async (e, ...a) => {
      let r;
      try { r = await fn(e, ...a); } catch (x) { if (fail) try { fail(a, x); } catch {} throw x; }
      try { hear(a, r, e); } catch (x) { console.error('匿名用量统计：', x && x.message); }
      return r;
    });
  };
}
module.exports = {start, live, state, step, count, say, answer, started, unmade, page, opened, begin, watch, edits, cutName, exported, linking, listen, flushIn, close, HEAR, STEPS, COUNTS};
