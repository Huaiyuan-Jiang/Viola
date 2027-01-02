// 设置页要主进程做的事（ui/settings.js 经 preload 的 settings() 调过来）：
// 用户目录 local.json 里的 dissolveEffects（动效）和 avatarPack（头像包），原来只能手改文件，现在设置页能改；还有「恢复默认」和「现在重开」。
// 写 local.json 一律读出来只改这一项再写回，别的键原样留着；文件读不通（写坏了、不是一个对象）就不写，免得把别人手写的东西盖掉。
// 读的规矩照旧在 pack.cjs（configuredPack、configuredEffects），这里写进去的东西重开以后由它们读。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const {readPack, effectivePack, configuredEffects, BUILT_IN} = require('./pack.cjs');
const {resolvePython} = require('./python-bin.cjs');

const EFFECTS = ['system', 'on', 'off'];
const localFile = ud => path.join(ud, 'local.json');

function readLocal(ud) {
  let raw;
  try { raw = fs.readFileSync(localFile(ud), 'utf8'); } catch (e) { if (e.code === 'ENOENT') return {}; throw e; }
  let v; try { v = JSON.parse(raw); } catch { v = null; }
  if (!v || typeof v !== 'object' || Array.isArray(v)) throw Error('软件存设置的文件坏了，这一项没改。');
  return v;
}
// 先写到旁边的临时文件再换名，写到一半断电也不会留下半个文件
function changeLocal(ud, change) {
  const v = readLocal(ud); change(v);
  fs.mkdirSync(ud, {recursive: true});
  const tmp = localFile(ud) + '.tmp'; fs.writeFileSync(tmp, JSON.stringify(v, null, 2)); fs.renameSync(tmp, localFile(ud));
}

function setEffects(ud, v) {
  if (!EFFECTS.includes(v)) throw Error('没有这一档。');
  changeLocal(ud, o => { o.dissolveEffects = v; });
  return configuredEffects(ud);
}

// 头像包：重开以后用的是哪个（pack.cjs 的 effectivePack，和 main.cjs 一样算：老用户记着的旧包换成自带的）、这次打开用上的是哪个（换了要重开才换上）。
// 原来比的是 local.json 里记的那个，被换成自带的以后两边永远对不上，一直说要重开。env：自查时 CREATOR_AVATAR_PACK 盖过设置。
// 这次打开实际用上的照 running.used 说（选的那套读不出来时 main.cjs 换成了自带的小薇）；设置里刚换过、重开才换上的，说换的那套和「重开后换上」。
// 读不出来换成自带的：用户在设置里亲手选的（avatarPackPicked）才提一句没读成（fellBack）；旧版留在 local.json 里、文件夹已经没了的那种不提，就是自带的。
// 要不要重开，比的是重开以后用哪套（next）和眼前实际用着哪套（now）。只是这次换成了自带的（next 还是打开时那套）不算；
// 这次在设置里动过（running.changed：选了、用自带的、恢复默认）就照实比：换回自带的不用重开，修好原来那套再选上要重开。
function packInfo(ud, running, env = process.env) {
  const next = effectivePack(ud, env) || null, start = running.where || null, now = running.used !== undefined ? running.used || null : start;
  const restart = next !== now && (!!running.changed || next !== start), where = restart ? next : now, swapped = !!now && now !== start;
  let picked = false; try { picked = !!start && readLocal(ud).avatarPackPicked === start; } catch {}
  const quiet = swapped && !picked;
  return {where: where === BUILT_IN ? null : where, builtIn: where === BUILT_IN, running: now === BUILT_IN ? null : now,
    runningOk: !!running.ok, error: quiet ? null : running.error || null, fellBack: swapped && picked, restart, fixed: env.CREATOR_AVATAR_PACK !== undefined};
}
// 选了一个文件夹：先照头像包的规矩读一遍，读得通才记下；读不通不改，把原因带回去
function choosePack(ud, folder, r = readPack(folder)) {
  if (r.error) return {error: r.error};
  changeLocal(ud, o => { o.avatarPack = folder; o.avatarPackPicked = folder; });   // 亲手选的：带队不叫小薇也照用（pack.cjs 的 effectivePack）
  return {ok: true};
}
function resetPack(ud) { changeLocal(ud, o => { delete o.avatarPack; delete o.avatarPackPicked; }); }

// 转写方式：只记一个偏好 transcribeMode，'timed'（要时间戳，字幕和口播精剪用）或 'text'（只要文字，转文稿和总结用），默认 timed。
// 绝不在这里存任何密钥、口令或命令的内容。「配好了没有」照素材插件找转写命令的顺序（plugins/material/hear.py 的 _source）只看有没有，不读内容、不回内容：
//   timed：环境变量 CREATOR_TRANSCRIBE_TIMED_CMD，插件文件夹里的 转写命令_带时间.json，再退到通用的环境变量 CREATOR_TRANSCRIBE_CMD、插件文件夹里的 转写命令.json；
//   text ：环境变量 CREATOR_TRANSCRIBE_TEXT_CMD，插件文件夹里的 转写命令_纯文字.json，同样再退到通用的。
// 本机自带的离线转写不算「配好了外部命令」。
const TRANSCRIBE = ['timed', 'text'];
const MATERIAL_DIR = path.join(__dirname, '..', 'plugins', 'material');
const CMD_OF = {timed: ['CREATOR_TRANSCRIBE_TIMED_CMD', '转写命令_带时间.json'], text: ['CREATOR_TRANSCRIBE_TEXT_CMD', '转写命令_纯文字.json']};
// 和插件找命令的规矩一模一样（hear.py 的 _source）：按顺序第一个写了东西的来源说了算，它写坏了不往下找，这一条就是没配好（坏 JSON 不能亮「已配置」）。
// 写得对 = 一个非空的 JSON 数组，每一项都是字符串，有一项里带 {input}、有一项里带 {output}。文件按 UTF-8 读，记事本存的 BOM 去掉。只判断对不对，内容不回给页面。
function goodCmd(raw) {
  let v; try { v = JSON.parse(raw); } catch { return false; }
  return Array.isArray(v) && v.length > 0 && v.every(a => typeof a === 'string') && v.some(a => a.includes('{input}')) && v.some(a => a.includes('{output}'));
}
function cmdSet(track, env, dir) {
  const fromEnv = name => String(env[name] || '').trim() || null;
  // 和 hear._from_file 一样：文件不在才往下找；在但读不了、不是 UTF-8，这一处就定了（hear 会报错），不退到下一处去亮绿灯
  const fromFile = file => { let raw; try { raw = fs.readFileSync(path.join(dir, file)); } catch (e) { return e && e.code === 'ENOENT' ? null : '\0坏'; }
    const text = raw.toString('utf8'); if (text.includes('�')) return '\0坏'; return text.replace(/^﻿/, '').trim() || null; };
  for (const look of [() => fromEnv(CMD_OF[track][0]), () => fromFile(CMD_OF[track][1]), () => fromEnv('CREATOR_TRANSCRIBE_CMD'), () => fromFile('转写命令.json')]) {
    const raw = look(); if (raw) return goodCmd(raw);
  }
  return null;   // 哪里都没写（和写坏了的 false 分开：写坏了插件照实报错，不退到软件自己的转写服务）
}
// 软件自己的转写服务：用户没接转写命令、软件里存着 MiniMax 套餐 Key 时，素材插件把录音发给 MiniMax 转成文字（hear.py 的 _service）。
// 判断和插件同一处：跑 tools/transcribe_key.py 的 --has，只看退出码（0 才算有），Key 不进这个进程。插件文件夹里没有 minimax_asr.json、
// 软件文件夹里没有 tools/transcribe_key.py 时这条路不存在。回 {title, timed, text}：timed、text 说这一条轨道是不是交给它。
// 先 MiniMax 套餐，再 DeepSeek（官方 Key，按录音时长另外收费，metered）：和 hear.py 的顺序一样。
const SERVICES = [['minimax', 'minimax_asr.json', 'MiniMax', false], ['deepseek', 'deepseek_asr.json', 'DeepSeek', true]];
function serviceOf(env, dir) {
  const root = path.resolve(dir, '..', '..');
  if (!fs.existsSync(path.join(root, 'tools', 'transcribe_key.py'))) return null;
  for (const [vendor, file, title, metered] of SERVICES) {
    if (!fs.existsSync(path.join(dir, file))) continue;
    try {
      const r = require('node:child_process').spawnSync(resolvePython({...process.env, ...env}), ['-B', '-m', 'tools.transcribe_key', vendor, '--has'],
        {cwd: root, env: {...process.env, ...env}, windowsHide: true, timeout: 8000, stdio: 'ignore'});
      if (r.status === 0) return {title, metered};
    } catch { /* 这一家问不了就问下一家 */ }
  }
  return null;
}
// 本机转写：素材插件没配转写命令时先用它（hear.py：自己的命令、本机转写、MiniMax 套餐）。要的文件和 plugins/material/local_asr.py 的 FILES 同一份
// （shell/tests/test_onboard_install.py 对过），软件代装在 programs/asr（shell/onboard_install.py），CREATOR_LOCAL_ASR_DIR 可以换地方。文件齐了才算装好。
const LOCAL_ASR_FILES = process.platform === 'win32'
  ? ['sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'c-api.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx']
  : process.platform === 'darwin'
    ? ['libsherpa-onnx-c-api.dylib', 'libonnxruntime.dylib', 'c-api.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx']
    : ['libsherpa-onnx-c-api.so', 'libonnxruntime.so', 'c-api.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx'];
function localOn(env = process.env) {
  const dir = env.CREATOR_LOCAL_ASR_DIR || path.join(require('./onboard-ipc.cjs').programsDir(env), 'asr');
  return LOCAL_ASR_FILES.every(f => { try { return fs.statSync(path.join(dir, ...f.split('/'))).isFile(); } catch { return false; } });
}
// 每一种（timed、text）现在实际用哪一条：own 用户自己的命令，broken 写了命令但写坏了（插件照实报错，不退到别的），local 本机转写，service MiniMax 套餐，none 都没有
function transcribeInfo(ud, env = process.env, dir = MATERIAL_DIR) {
  let v = {}; try { v = readLocal(ud); } catch { v = {}; }
  const timed = cmdSet('timed', env, dir), text = cmdSet('text', env, dir);
  const info = {ok: true, mode: TRANSCRIBE.includes(v.transcribeMode) ? v.transcribeMode : 'timed', timed_cmd_set: timed === true, text_cmd_set: text === true};
  const local = (timed === null || text === null) && fs.existsSync(path.join(dir, 'local_asr.py')) && localOn(env);
  const service = (timed === null || text === null) && !local && serviceOf(env, dir);
  info.local = {installed: localOn(env)};
  if (local) info.local.timed = timed === null, info.local.text = text === null;
  if (service) info.service = {title: service.title, timed: timed === null, text: text === null, ...(service.metered ? {metered: true} : {})};
  const pick = c => c === true ? 'own' : c === false ? 'broken' : local ? 'local' : service ? 'service' : 'none';
  info.sources = {timed: pick(timed), text: pick(text)};
  return info;
}
// 在设置页里直接选转写程序：选一个现成的配置文件（.json）或程序（.py、.exe、.bat、.cmd），软件替用户写好这条轨道的
// 转写命令_带时间.json / 转写命令_纯文字.json。写之前照插件的规矩查一遍（goodCmd，并且和 hear.py 的 PAYGO 一样拒绝按量付费的参数）；
// 查不过不写、旧的原样留着。选中的路径和文件内容一律不回给页面，报错也只用固定的中文说法（系统报错里常带着路径）。
const PAYGO = /^-{0,2}pay-?go\b|[-_]paygo\b|按量/i;   // 和 plugins/material/hear.py 的 PAYGO 同一条
const BRIDGE_OF = {timed: 'asr_bridge_timed.py', text: 'asr_bridge_text.py'};
const PICK_KINDS = process.platform === 'win32' ? ['.json', '.py', '.exe', '.bat', '.cmd'] : ['.json', '.py', '.sh', ''];
const OPENCODE_URL = 'https://opencode.ai/';   // 首页引导卡「安装 OpenCode」打开的官网
function appVersion() { try { return String(JSON.parse(fs.readFileSync(path.join(__dirname, 'package.json'), 'utf8')).version || ''); } catch { return ''; } }
function trackOf(value) {
  const track = value && typeof value === 'object' ? value.track : value;
  if (!TRANSCRIBE.includes(track)) throw Error('没有这一条轨道。');
  return track;
}
// .py 认两种写法：收 --out 参数的外部转写脚本走插件自带的桥接脚本；其余当成「输入 输出」两个参数的脚本
function outStyle(text) { return /["']--out["']/.test(text.replace(/#[^\n]*/g, '')); }   // 注释里写着的 --out 不算
function commandFor(track, file, dir) {
  const ext = path.extname(file).toLowerCase();
  const isNativeExec = process.platform === 'win32' ? ext === '.exe' : ext === '';
  if (!PICK_KINDS.includes(ext)) return {error: process.platform === 'win32' ? '只能选转写程序（.exe、.bat、.cmd、.py），或者写好的 .json 转写设置。' : '只能选可执行转写程序（无扩展名、.sh、.py），或者写好的 .json 转写设置。'};
  if (process.platform !== 'win32' && ext === '') {
    try { fs.accessSync(file, fs.constants.X_OK); } catch { return {error: '这个文件没有可执行权限，请选一个可运行的转写程序。'}; }
  }
  let raw;
  try { raw = fs.readFileSync(file); } catch { return {error: '这个文件读不了，换一个试试。'}; }
  if (raw.length === 0 || (!isNativeExec && !raw.toString('utf8').replace(/^﻿/, '').trim())) return {error: '这个文件是空的，请选一个能运行的转写程序。'};
  if (ext === '.json') {
    const text = raw.toString('utf8');
    if (text.includes('�')) return {error: '这个 .json 文件不是 UTF-8 编码，另存成 UTF-8 再选。'};
    const body = text.replace(/^﻿/, '').trim();
    if (!goodCmd(body)) return {error: '这个文件不是能用的转写程序，原来的设置没动。'};   // 写法细节（JSON 数组、带 {input} {output}）不摆给用户，见上面 goodCmd
    const argv = JSON.parse(body);
    if (argv.some(a => PAYGO.test(a))) return {error: '这个 .json 文件里带着按量付费的参数，软件不用它，原来的设置没动。'};
    return {argv};
  }
  let argv;
  const py = process.platform === 'win32' ? 'python' : resolvePython();
  if (ext === '.py') argv = outStyle(raw.toString('utf8')) ? [py, '-B', path.join(dir, BRIDGE_OF[track]), '--script', file, '{input}', '{output}'] : [py, '-B', file, '{input}', '{output}'];
  else argv = [file, '{input}', '{output}'];
  if (argv.some(a => PAYGO.test(a))) return {error: '这个程序的名字或位置里带着按量付费的字样，软件不用它。'};
  return {argv};
}
function writeCmd(dir, track, argv) {
  const file = path.join(dir, CMD_OF[track][1]), tmp = file + '.tmp';
  fs.mkdirSync(dir, {recursive: true});
  try { fs.writeFileSync(tmp, JSON.stringify(argv, null, 1), 'utf8'); fs.renameSync(tmp, file); } catch (e) { fs.rmSync(tmp, {force: true}); throw e; }
}
// 选好一个文件以后：查、写、回「配好了没有」。env 里这条轨道的环境变量优先，写了也盖不过它，照实说一句
function pickTranscribe(ud, value, file, env = process.env, dir = MATERIAL_DIR) {
  const track = trackOf(value), made = commandFor(track, file, dir);
  if (made.error) return {ok: false, error: made.error};
  try { writeCmd(dir, track, made.argv); } catch { return {ok: false, error: '没存下来，原来的设置没动。'}; }
  const info = transcribeInfo(ud, env, dir);
  // 照常存好了不带话（页面上「已选好」已经说明了）；只有和用户预想的不一样时才说一句
  return String(env[CMD_OF[track][0]] || '').trim() ? {...info, note: '存好了，但这一条现在由系统环境变量配置，环境变量优先。'} : info;
}
function clearTranscribe(ud, value, env = process.env, dir = MATERIAL_DIR) {
  const track = trackOf(value);
  try { fs.rmSync(path.join(dir, CMD_OF[track][1]), {force: true}); } catch { return {ok: false, error: '没清掉，过一会儿再试一次。'}; }
  const info = transcribeInfo(ud, env, dir), fromEnv = String(env[CMD_OF[track][0]] || env.CREATOR_TRANSCRIBE_CMD || '').trim();
  if (fromEnv) return {...info, note: '这一条由系统环境变量配置，需要到系统环境变量里移除。'};
  if (info[track + '_cmd_set']) return {...info, note: '这一条还在用通用的转写设置（转写命令.json）。'};
  return info;
}

// 只要用户选的那一档（打开软件时交给桥接）：只读 local.json，不查转写服务。
// transcribeInfo 为了「配好了没有」会同步起 Python（serviceOf，每家最多 8 秒）；放在打开软件的路上，冷的时候主进程卡十几秒、窗口出不来。
function transcribeMode(ud) {
  let v = {}; try { v = readLocal(ud); } catch { v = {}; }
  return TRANSCRIBE.includes(v.transcribeMode) ? v.transcribeMode : 'timed';
}

function setTranscribe(ud, value) {
  const mode = value && typeof value === 'object' ? value.mode : value;
  if (!TRANSCRIBE.includes(mode)) throw Error('没有这一档。');
  changeLocal(ud, o => { o.transcribeMode = mode; });
  return {ok: true, mode};
}

// 恢复默认里由主进程管的那几样：动效、头像包、系统通知、新项目放在哪。窗口本机存储里的几样由页面自己清。
function resetDevice(ud, {notifier, resetProjectsDir}) {
  const done = [];
  changeLocal(ud, o => { delete o.dissolveEffects; delete o.avatarPack; delete o.avatarPackPicked; }); done.push('effects', 'pack');
  notifier.setMode('all'); done.push('notify');
  resetProjectsDir(); done.push('projectsDir');
  return done;
}

// main.cjs 里一行接上：running 是这次打开时 servePack() 的结果
// onTranscribe(mode)：存好以后马上交给桥接（main.cjs 的 pushTranscribe），之后起的核心、插件进程带 CREATOR_TRANSCRIBE_MODE，不用重开
// materialDir：转写命令的设置文件放在哪（素材插件文件夹）；测试给一个临时文件夹，真的 plugins/material 不碰
// 安全隔离（core/bases/lowbox.py）：开关、状态都交给它自己的命令行，这里只起一次、读它回的 json；起不来、超时都照实回一句，不当成「关着」
function isolation(what, {root, env = process.env, python = resolvePython({...process.env, ...env}), run = require('node:child_process').spawnSync} = {}) {
  const r = run(python, ['-B', '-m', 'core.bases.lowbox', what, ...(what === 'status' ? ['--json'] : [])],
    {cwd: root, env: {...process.env, ...env, CREATOR_USER_DIR: require('./prefs.cjs').coreDir({...process.env, ...env}), PYTHONIOENCODING: 'utf-8'}, windowsHide: true, timeout: what === 'status' ? 20000 : 120000, encoding: 'utf8'});
  if (r.error || r.status !== 0 && what === 'status') return {ok: false, error: '读不到安全隔离现在开着还是关着。'};
  if (what === 'status') { try { return JSON.parse(String(r.stdout).trim().split('\n').pop()); } catch { return {ok: false, error: '读不到安全隔离现在开着还是关着。'}; } }
  if (r.status !== 0 && what === 'off') return {ok:false,error:'还原没完成。请核对安全隔离状态，接回硬盘后重试。'};
  if (r.status !== 0) return {ok: false, error: '没' + (what === 'on' ? '打开' : '关掉') + '：' + String(r.stdout || r.stderr || '').trim().split('\n').slice(-2).join(' ').slice(0, 200)};
  const out = isolation('status', {root, env, python, run});
  return what === 'on' ? {...out, restart: true} : out;
}

// 录音里的声音能不能发给网上的转写服务。第一次要发时由软件在对话里问（core/desk/standing.py），这里随时能改；两处记的是同一份：
// 用户文件夹的 答复/只问一次/。转写每送一片以前都读它（plugins/material/consent.py），改成不发马上停。只有主进程的原生对话框能改。
const RECORDING = {DeepSeek: 'material.send_deepseek', MiniMax: 'material.send_minimax'};
// 这几份文件成员的命令也写得到，所以每份答案都带签名，软件只认签得对的，别的几秒内改回原样。签法和 core/desk/standing.py 一致，钥匙没有就造一把。
function recordingChoice(dir, dialog, win, f = fs) {
  const names = Object.keys(RECORDING), pending = new Map(), {writeAtomic} = require('./safe-json.cjs'), crypto = require('node:crypto');
  const at = key => path.join(dir, '答复', '只问一次', key + '.json'), file = name => at(RECORDING[name]), signedBy = at('answers.send_key');
  const load = p => { try { return JSON.parse(f.readFileSync(p, 'utf8').replace(/^\uFEFF/, '')) || {}; } catch (e) { if (e.code && e.code !== 'ENOENT') throw e; return {}; } };
  function signer(make) {   // {key, last}：钥匙，和每一件最近一次是什么时候答的（以前的答案原样放回来不算）
    const by = load(signedBy);
    if (/^[0-9a-f]{64}$/.test(by.key) && by.last && typeof by.last === 'object') return by;
    if (!make) return {key: '', last: {}};
    writeAtomic(signedBy, JSON.stringify({key: crypto.randomBytes(32).toString('hex'), last: {}}), f);
    return signer(false);
  }
  const last = (by, name) => { const t = by.last[RECORDING[name]]; return /^\d{1,19}$/.test(t) ? BigInt(t) : 0n; };
  const mac = (by, name, answer, t) => crypto.createHmac('sha256', by.key).update(['creator-answer-1', RECORDING[name], answer, t].join('\n')).digest('hex');
  function get(name) {   // 用户本人最近答的那一次；没有、签得不对、读不出来是 null
    try {
      const v = load(file(name)), by = signer(false);
      return by.key && /^(yes|no)$/.test(v.answer) && /^\d+$/.test(v.t) && BigInt(v.t) >= last(by, name) && v.mac === mac(by, name, v.answer, v.t) ? v.answer === 'yes' : null;
    } catch { return null; }
  }
  function keep(name, yes) {
    let text = null;
    try {
      const by = signer(true), now = BigInt(Date.now()) * 1000000n, was = last(by, name), t = String(now > was + 1n ? now : was + 2n), answer = yes ? 'yes' : 'no';
      text = JSON.stringify({answer, t, mac: mac(by, name, answer, t)});
      writeAtomic(file(name), text, f);
      try { writeAtomic(signedBy, JSON.stringify({...by, last: {...by.last, [RECORDING[name]]: t}}), f); } catch {}   // 答案先写，它后写：反过来的话，别的项目会把还没换掉的那份当成别人写的
      return;
    } catch {}
    if (yes) throw Error('「允许发送」没能存下来，还照原来的办。看看磁盘是不是满了，再试一次。');
    // 「不发」存不进去也不能留着原来的「允许」：换不上就直接盖掉，再不行就拿掉，拿掉以后要发会重新问
    for (const way of [() => text && f.writeFileSync(file(name), text), () => f.rmSync(file(name))]) {
      try { way(); } catch {}
      if (get(name) === false) return;
    }
    throw Error(get(name) === true ? '「不发」没能存下来，现在还是「允许发送」，声音仍然可能发给 ' + name + '。请先停下正在转写的活，看看磁盘是不是满了，再改一次。'
      : '「不发」没能存下来，原来的「允许发送」已经作废：声音不会发出去，下次要发以前会再问你。');
  }
  async function choose(name) {
    const fee = name === 'DeepSeek' ? '按录音时长另外收费，扣你的 DeepSeek 余额。' : '用的是你的 MiniMax 套餐额度。';
    const {response} = await dialog.showMessageBox(win(), {
      type:'question', message:'允许把声音发给 ' + name + ' 转写吗？',
      detail:'允许后，小薇会把录音和视频里的声音发给 ' + name + ' 转成文字，' + fee + '这台电脑上所有项目以后都照办，随时能在「设置 → 通用」里改。改成不发，正在转的马上停；不发也可以装本地转写工具，声音不离开这台电脑。',
      buttons:['不发', '允许发送', '暂不决定'], defaultId:2, cancelId:2
    });
    if (response === 0 || response === 1) keep(name, response === 1);
  }
  function change(name) {
    if (!names.includes(name)) throw Error('未知的转写服务。');
    if (!pending.has(name)) pending.set(name, choose(name).finally(() => pending.delete(name)));
    return pending.get(name);
  }
  return {read: () => Object.fromEntries(names.map(n => [n, get(n)])), change};
}

function register({ipcMain, app, dialog, win, recording, front, blockedInCheck, running, readPackOff = readPack, notifier, resetProjectsDir, onTranscribe, materialDir = MATERIAL_DIR, shell = null, appRoot = path.join(__dirname, '..')}) {
  let packChoice = 0;
  const ud = () => app.getPath('userData');
  ipcMain.handle('creator:settings', async (_, op, value) => {
    if (op === 'effects') return configuredEffects(ud());
    if (op === 'effects-set') return setEffects(ud(), value);
    if (op === 'transcribe-get') {
      const info = transcribeInfo(ud(), process.env, materialDir);
      if (recording) info.recording = recording.read();
      return info;
    }
    if (op === 'transcribe-recording' && recording && _.sender === front() && !blockedInCheck(op)) {
      try { await recording.change(value); } catch (e) { return {ok: false, why: e.message}; }
      return {ok: true};
    }
    if (op === 'transcribe-pick') {
      trackOf(value);
      if (blockedInCheck('showOpenDialog:transcribe')) return {ok: true, canceled: true};
      const filters = process.platform === 'win32'
        ? [{name: '转写程序', extensions: PICK_KINDS.map(x => x.slice(1))}]
        : [{name: '所有文件', extensions: ['*']}, {name: '脚本与配置', extensions: ['json', 'py', 'sh']}];
      const picked = await dialog.showOpenDialog(win(), {title: '选择转写程序', properties: ['openFile'], filters});
      if (picked.canceled || !picked.filePaths || !picked.filePaths[0]) return {ok: true, canceled: true};
      return pickTranscribe(ud(), value, picked.filePaths[0], process.env, materialDir);
    }
    if (op === 'transcribe-clear') {
      trackOf(value);
      if (blockedInCheck('clear:transcribe')) return {ok: true, canceled: true};
      return clearTranscribe(ud(), value, process.env, materialDir);
    }
    // 原来的「打开配置文件夹」（transcribe-open-dir）不要了：它打开的是软件自己的插件源码文件夹，普通用户进去用不上
    if (op === 'transcribe-set') { const r = setTranscribe(ud(), value); if (typeof onTranscribe === 'function') await onTranscribe(r.mode); return r; }
    if (op === 'isolation-get') return isolation('status', {root: appRoot});
    if (op === 'isolation-set') { if (blockedInCheck('isolation:' + (value && value.on))) return {ok: true, canceled: true}; return isolation(value && value.on === true ? 'on' : 'off', {root: appRoot}); }
    if (op === 'pack' || op === 'pack-pick' || op === 'pack-reset') await running.ready;   // 打开时头像包在另一个线程里读（main.cjs 的 servePack），读完才知道读上没有
    if (op === 'pack') return packInfo(ud(), running);
    if (op === 'pack-pick') {
      if (blockedInCheck('showOpenDialog:avatar-pack')) return null;
      const picked = await dialog.showOpenDialog(win(), {properties: ['openDirectory']});
      if (picked.canceled) return null;
      const choice = ++packChoice, folder = picked.filePaths[0];
      const checked = await readPackOff(folder);
      if (choice !== packChoice) return null;
      const r = choosePack(ud(), folder, checked);
      if (!r.error) running.changed = true;
      return r.error ? {error: r.error} : packInfo(ud(), running);
    }
    if (op === 'pack-reset') { packChoice++; resetPack(ud()); running.changed = true; return packInfo(ud(), running); }
    if (op === 'reset') { packChoice++; const done = resetDevice(ud(), {notifier, resetProjectsDir}); running.changed = true; return done; }
    if (op === 'restart') { if (blockedInCheck('relaunch')) return false; app.relaunch(); app.quit(); return true; }
    // 设置页「关于」里的软件版本（shell/package.json）
    if (op === 'version') return {version: appVersion()};
    // 首页引导卡的「安装 OpenCode」：只开这一个固定的官网地址，不接页面给的网址
    if (op === 'install-opencode') { if (blockedInCheck('openExternal:opencode')) return false; await (shell || require('electron').shell).openExternal(OPENCODE_URL); return true; }
    // 软件替用户装的程序（shell/onboard_install.py 放在 programs 下，一个程序一个文件夹）。只回文件夹名和占多大，不回完整路径
    if (op === 'programs') return programsInfo(require('./onboard-ipc.cjs').programsDir(process.env));
    if (op === 'programs-folder') {
      if (blockedInCheck('openPath:programs')) return false;
      const dir = require('./onboard-ipc.cjs').programsDir(process.env);
      fs.mkdirSync(dir, {recursive: true});
      return (await require('electron').shell.openPath(dir)) === '';
    }
    if (op === 'folder') { if (blockedInCheck('openPath:userData')) return false; return (await require('electron').shell.openPath(ud())) === ''; }
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
}

// 代装文件夹里的程序：只认已知的那几个名字（.staging、.partial、logs 这些软件自己的不列），各占多大（兆，数不完就不写）
const PROGRAM_DIRS = ['opencode', 'codebuddy', 'dsh', 'mcode', 'node', 'ffmpeg', 'asr'];
function programsInfo(dir, f = fs) {
  const size = p => { let n = 0, left = 20000; const walk = d => { for (const e of f.readdirSync(d, {withFileTypes: true})) { if (--left < 0) throw Error('多'); const q = path.join(d, e.name); if (e.isDirectory()) walk(q); else n += f.statSync(q).size; } }; try { walk(p); return Math.round(n / 1048576); } catch (e) { return null; } };
  let names = [];
  try { names = f.readdirSync(dir, {withFileTypes: true}).filter(e => e.isDirectory() && PROGRAM_DIRS.includes(e.name)).map(e => e.name); } catch (e) { names = []; }
  // where：装在哪（这些装了吗、装在哪）。只回带环境变量的写法，不回带用户名的完整路径；改过位置（CREATOR_PROGRAMS_DIR，测试用）时不回
  const where = process.env.CREATOR_PROGRAMS_DIR ? '' : (process.platform === 'win32' ? '%LOCALAPPDATA%\\小薇\\programs' : (process.platform === 'darwin' ? '~/Library/Application Support/小薇/programs' : (process.env.XDG_DATA_HOME ? '$XDG_DATA_HOME/小薇/programs' : '~/.local/share/小薇/programs')));
  return {programs: PROGRAM_DIRS.filter(n => names.includes(n)).map(id => ({id, mb: size(path.join(dir, id))})), where};
}
module.exports = {recordingChoice, transcribeMode, isolation, programsInfo, PROGRAM_DIRS, LOCAL_ASR_FILES, localOn, register, readLocal, setEffects, packInfo, choosePack, resetPack, resetDevice, transcribeInfo, setTranscribe, cmdSet, pickTranscribe, clearTranscribe, EFFECTS, TRANSCRIBE};
