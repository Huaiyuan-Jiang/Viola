// 设置里的开关和档位：一张表、一个文件、一个变了就通知的口子。别的代码只走这里，不直接读写文件。
// 存在用户目录（Electron 的 userData，自查时是单独的临时目录）的 prefs.json；文件没写、写坏了、值不在表里，一律当默认值。
// 加一项开关：在下面的表里加一行（名字、可选的值、默认值），读它的地方只调这里的读取函数。
//
// 有的档位要改 AI 的做法（rule）：选好以后，把每一项选出来的那句话写进核心的用户目录里的 设置里选的规矩.json（一个字符串数组）。
// 核心每一轮都读它（core/desk/memory.py 的 chosen_rules），放进每位成员的常驻硬规矩卡；卡的内容一变，下一轮就重发给它，哪种底座都一样。
'use strict';
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const {EventEmitter} = require('node:events');
const {vouch} = require('./user_wrote.cjs');
const safeJson = require('./safe-json.cjs');

// 过程中同步进度的详细程度：AI 干活途中向用户说多少。默认 normal 不写任何话，和没有这一项时一模一样。
// 不管哪一档，要用户拿主意的问题、做不下去的情况、最后的回话都照旧（核心的说明和卡里本来就这样要求，这里的话也再说一遍）。
const PROGRESS_RULES = {
  // 途中说的话（say）只进干活记录，对话里看不到；用小工具 tell owner 发的才进对话（core/desk/project.py 的 said：msg 在 chat 层）
  more: '干活途中每做完一步，就用小工具 tell owner 跟用户说一两句进度（用用户的语言）：做到哪了、做成什么样了',
  quiet: '干活途中不报进度，也不用 tell owner 报；做完了再回话。要人拿主意、或者做不下去时，照样马上说'
};

// 加一项：在这里加一行。default 是默认值；values 是能取的值（不在里面的一律当默认）；rule(value) 回要交给每位 AI 的一句话，不用就不写。
const KEYS = {
  // 时间线默认开：这个软件就是做视频的。prefs.json 里只存用户动过的项（恢复默认也是删掉），没动过的老用户跟着开，自己关过的存着 false，照旧关
  timeline: {default: true, values: [true, false]},
  parallelism: {default: 'normal', values: ['low', 'normal', 'high']},
  progress: {default: 'normal', values: ['more', 'normal', 'quiet'], rule: v => PROGRESS_RULES[v] || null},
  // 匿名用量统计（shell/telemetry-ipc.cjs 同步给 Python 那边）：keep 的项「恢复默认」不动，免得悄悄把用户在这一版关掉的统计又打开
  telemetryOn: {default: true, values: [true, false], keep: true},
  telemetryAsked: {default: false, values: [true, false], keep: true},
  // 旧说明没有安装编号。保留旧选择，旧版关闭过的人不再弹窗。
  telemetryConsentV2: {default: null, values: [null, true, false], keep: true},
  telemetrySeen: {default: false, values: [true, false], keep: true},
  // 0.1.36 起的那一版说明框：null 还没出现过，shown 出现过没点，done 点过按钮或在设置里打开过，off 在设置里关掉（以后的更新不许再打开）。上面三项旧的照样一起写，退回旧版也认
  telemetryV3: {default: null, values: [null, 'shown', 'done', 'off'], keep: true},
  // 说明框里点的是哪个按钮：dismiss「不再提醒」、agree「同意」。只存本机，不进统计、不进反馈；两个都是统计开着
  telemetryNoticeButton: {default: null, values: [null, 'dismiss', 'agree'], keep: true},
  // 剪辑页预览用小份副本（可以打开的功能）：默认关，关着时剪辑页和没有这一项时一模一样（shell/cut/host.cjs 的 proxyOn）
  cutProxy: {default: false, values: [true, false]},
  // 双击 .viola（小薇工程文件）用小薇打开：开着时每次打开软件登记到当前 Windows 用户名下，关掉就把自己登记的删掉（shell/file-type.cjs，只有正式包登记）
  openFile: {default: true, values: [true, false]},
  // 新界面打开软件时先到哪：home 首页（能看到所有项目的进度），recent 直接回最近的项目对话。只管新界面打开软件那一下（lite/lite.js），旧界面不看它
  liteStart: {default: 'home', values: ['home', 'recent']}
};

const FILE = 'prefs.json', RULES_FILE = '设置里选的规矩.json', PARALLEL_FILE = 'parallelism.json';
const events = new EventEmitter();

function known(key) { if (!Object.hasOwn(KEYS, key)) throw Error('设置里没有这一项。'); return KEYS[key]; }
function readAll(ud, strict = false, quarantine = false) {
  const file = path.join(ud, FILE);
  const got = safeJson.readJson(file, safeJson.isPlainObject, {quarantine});
  if (got.state === 'ok') return got.value;
  if (got.state === 'missing') return {};
  if (got.state === 'corrupt') {
    if (quarantine) return {};
    if (strict) throw Error(`软件设置文件（${file}）坏了，这次没有改。你可以修好它，或点「恢复默认」重新生成。`);
    return {};
  }
  if (strict) throw Error(`软件设置文件（${file}）现在读不到或被其他程序占着，这次没有改。等几秒再试。`);
  return {};
}
function pick(key, raw) { const k = known(key); return k.values.some(x => x === raw) ? raw : k.default; }
function get(ud, key) { return pick(key, readAll(ud)[key]); }
function all(ud) { return valuesOf(readAll(ud)); }
function valuesOf(raw) { const out = {}; for (const key of Object.keys(KEYS)) out[key] = pick(key, raw[key]); return out; }

// 核心的用户目录：和 core/bases/base.py 的 user_dir 同一个算法（tests/test_progress.py 拿 Python 算出来的对一遍）
function coreDir(env = process.env) {
  if (env.CREATOR_USER_DIR) return env.CREATOR_USER_DIR;
  const base = env.APPDATA || (process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config')));
  return path.join(base, '小薇');
}
function rulesOf(values) { return Object.keys(KEYS).map(key => KEYS[key].rule ? KEYS[key].rule(values[key]) : null).filter(Boolean); }
// 先写旁边的临时文件再换名：写到一半断电，核心读到的也是完整的旧文件或新文件（核心读不通会停工并说清，见 base.py 的 user_file）
function writeAtomic(file, text) { safeJson.writeAtomic(file, text); }
// 先更新核心需要的文件，最后写窗口设置。任何一步失败，就按相反顺序还原先前写过的文件。
// 并行档位是调度参数，不向每位成员的常驻规矩卡添加文字。
function writeBoth(ud, dir, raw, keys, syncOnly = false) {
  const values = valuesOf(raw), changed = [];
  function sync(name, value) {
    const file = path.join(dir, name), text = JSON.stringify(value, null, 1);
    let old = null;
    try { old = fs.readFileSync(file, 'utf8'); } catch (e) { if (e.code !== 'ENOENT') throw e; }
    if (text === old) return;
    vouch(dir, file, text);   // 先留回执再写：成员干活时改的也算用户的，写完到留回执之间赶上一轮结束也不被改回
    writeAtomic(file, text);
    changed.push({file, old});
  }
  try {
    if (keys.some(k => KEYS[k].rule)) sync(RULES_FILE, rulesOf(values));
    if (keys.includes('parallelism')) sync(PARALLEL_FILE, {parallelism: values.parallelism});
    if (!syncOnly) writeAtomic(path.join(ud, FILE), JSON.stringify(raw, null, 2));
  } catch (e) {
    for (const {file, old} of changed.reverse()) {
      try { vouch(dir, file, old); if (old === null) fs.rmSync(file, {force: true}); else writeAtomic(file, old); } catch {}
    }
    throw e;
  }
  return values;
}
// 自查（smoke、单独用户目录）时核心用的用户目录：外面带进来的只认在这次自查自己的文件夹里的，别处的（比如真的核心用户目录）换成 fallback
function checkCoreDir(given, own, fallback) {
  const inside = (dir, top) => { const r = path.relative(path.resolve(top), path.resolve(dir)); return r === '' || (!!r && !r.startsWith('..') && !path.isAbsolute(r)); };
  return given && own.some(top => top && inside(given, top)) ? given : fallback;
}
// 核心那份和现在的设置对不上才写（启动时调一次：换过核心用户目录、或者文件被删了，都能补上）
function syncRules(ud, dir = coreDir()) {
  return rulesOf(writeBoth(ud, dir, readAll(ud, true), Object.keys(KEYS), true));
}
// 只在保存成功后通知各窗口。
function set(ud, key, value, dir = coreDir()) {
  const k = known(key);
  if (!k.values.some(x => x === value)) throw Error('这一项没有这个选项。');
  const next = {...readAll(ud, true), [key]: value};
  writeBoth(ud, dir, next, [key]);
  events.emit('change', key, value);
  return value;
}
// 同一次写入同步旧开关，回退版本后仍尊重用户的选择。
function setTelemetry(ud, consent, on, dir = coreDir(), v3 = undefined) {
  if (!KEYS.telemetryConsentV2.values.some(x => x === consent)) throw Error('这一项没有这个选项。');
  if (!KEYS.telemetryOn.values.some(x => x === on)) throw Error('这一项没有这个选项。');
  const prev = readAll(ud, true);
  if (v3 !== undefined && !KEYS.telemetryV3.values.some(x => x === v3)) throw Error('这一项没有这个选项。');
  const next = {...prev, telemetryConsentV2: consent, telemetryOn: on, ...(v3 === undefined ? {} : {telemetryV3: v3})};
  writeBoth(ud, dir, next, ['telemetryConsentV2', 'telemetryOn']);
  events.emit('change', 'telemetryConsentV2', consent);
  return {
    telemetryConsentV2: pick('telemetryConsentV2', prev.telemetryConsentV2),
    telemetryOn: pick('telemetryOn', prev.telemetryOn),
    telemetryV3: pick('telemetryV3', prev.telemetryV3)
  };
}

// 恢复默认：表里每一项都回默认（设置页的「恢复默认」调），一项一项发变了的通知；标了 keep 的（统计开关）保持原样
function reset(ud, dir = coreDir()) {
  const raw = readAll(ud, true, true), before = valuesOf(raw), keys = Object.keys(KEYS).filter(key => !KEYS[key].keep);
  for (const key of keys) delete raw[key];
  const after = writeBoth(ud, dir, raw, keys);
  for (const key of keys) if (before[key] !== KEYS[key].default) events.emit('change', key, KEYS[key].default);
  return after;
}

// main.cjs 一行接上：页面经 preload 的 pref / setPref 调过来；变了告诉所有窗口（creator:pref-changed）
function register({ipcMain, app, BrowserWindow}) {
  const ud = () => app.getPath('userData');
  try { syncRules(ud()); } catch (e) { console.error('设置里选的规矩没能交给核心：', e); }
  ipcMain.handle('creator:pref', (_, op, key, value) => {
    if (op === 'get') return get(ud(), String(key || ''));
    if (op === 'all') return all(ud());
    if (op === 'set' && String(key).startsWith('telemetry')) throw Error('请在隐私设置里选择。');
    if (op === 'set') return set(ud(), String(key || ''), value);
    if (op === 'reset') return reset(ud());
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
  events.on('change', (key, value) => {
    for (const w of BrowserWindow.getAllWindows()) if (!w.isDestroyed()) { w.webContents.send('creator:pref-changed', key, value);
      for (const v of w.contentView ? w.contentView.children : []) if (v.webContents && v.webContents !== w.webContents && !v.webContents.isDestroyed()) v.webContents.send('creator:pref-changed', key, value); }   // 备在后面的那一页（second-page.cjs）也要知道
  });
}

module.exports = {KEYS, PROGRESS_RULES, FILE, RULES_FILE, events, get, all, set, setTelemetry, reset, syncRules, coreDir, checkCoreDir, rulesOf, register};
