// 反馈（默认发出去）：窗口里按「反馈」写一两句，软件把修的人要的东西一起存成一个文件夹，先存在本机，再交出去。
// 交给谁看用户目录里的 反馈设置.json：没写就交给随包的上传脚本（tools/send_feedback.py，发给做软件的人，收件地址在 tools/feedback.json）；
// 写了 {"mode":"local"} 只存本机；写了 command 就交给那条命令。测试模式下收件地址不是本机就不起脚本（blocked）。
// 回执只回状态和代码，不回给用户看的句子（那些在页面上按 state、code 取字）：存下了（写完读回来对得上）、发到了（退出码 0）、
// 没发出去（退出码不是 0）、不知道发没发出去（等满了时限还没完，结束它）、太大留本机（kept）。没发出去、不知道、拦下的都留着，以后「补发」。
// 脚本和命令自己说的话（why）只记进 本机记录.json 给修的人看。
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const cp = require('node:child_process');

const DIR = '反馈';
const SETTINGS = '反馈设置.json';
const RECORD = '本机记录.json';      // 软件自己写：建的时间、每次交出去的结果；有 sent 就是发到了，有 kept 就是太大不发了
const WORDS = '说明.txt';             // 用户的原话，只放原话
const SHOT = '截图.png';
const MAX_WORDS = 4000;
const TIMEOUT = {min: 10, max: 600, def: 150};
const PKG = path.join(__dirname, '..');                       // 包目录：shell 的上一层，随包脚本在它的 tools/ 里
const SENDER = ['tools', 'send_feedback.py'], SENDER_CONFIG = ['tools', 'feedback.json'];
const AUTO_TIMEOUT = 90;                                       // 脚本自己等服务器 60 秒，这边多等一点
const AUTO_RETRY_DELAYS = [2 * 60 * 1000, 10 * 60 * 1000, 30 * 60 * 1000];   // 自动重试间隔：2 分钟、10 分钟、30 分钟，最多 3 次
const STARTUP_RETRY_DELAY = 60 * 1000;                                        // 软件启动后有可自动重试的旧反馈，1 分钟后试一次
const MAX_AUTO_TRIES = 3;                                                     // 每条反馈最多自动重试 3 次（跨重启也算数），不刷服务器
const MAX_AUTO_PER_ROUND = 5;                                                 // 每轮自动补发最多处理 5 条，避免集中刷服务器
const RATE_LIMIT_PAUSE_MS = 6 * 60 * 60 * 1000;                               // 触发当天上限（429）后暂停自动重试，不再打扰服务器
const AUTO_RETRY_REASONS = new Set(['offline', 'cut', 'timeout', 'server']);  // noreply、cert、rate_limited 等不自动重试
const CHECK_ENV = ['CREATOR_FAKE_ONLY', 'CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR'];
const LOCAL_HOSTS = ['localhost', '127.0.0.1', '[::1]'];

function root(userData) { return path.join(userData, DIR); }
function settingsPath(userData) { return path.join(userData, SETTINGS); }

// 测试模式：这几个环境变量有一个在（main.cjs 另外把启动器自查的单独用户目录也算上）
function checking(env = process.env) { return CHECK_ENV.some(k => !!env[k]); }
// 收件地址：和随包脚本同样的先后，环境变量 CREATOR_FEEDBACK_ENDPOINT，再 tools/feedback.json；都没有是空的
function endpointOf({pkg = PKG, env = process.env, f = fs} = {}) {
  const e = typeof env.CREATOR_FEEDBACK_ENDPOINT === 'string' ? env.CREATOR_FEEDBACK_ENDPOINT.trim() : '';
  if (e) return e;
  try {
    const v = JSON.parse(f.readFileSync(path.join(pkg, ...SENDER_CONFIG), 'utf8').replace(/^﻿/, ''));
    if (v && typeof v.endpoint === 'string' && v.endpoint.trim()) return v.endpoint.trim();
    // 线上域名只写在 tools/service.json 的 base 里（统计和反馈共用，换域名只改那一个地方），这里接上 feedback.json 里的 path
    if (v && typeof v.path === 'string' && v.path) {
      const s = JSON.parse(f.readFileSync(path.join(pkg, 'tools', 'service.json'), 'utf8').replace(/^﻿/, ''));
      if (s && typeof s.base === 'string' && s.base.trim()) return s.base.trim().replace(/\/+$/, '') + v.path;
    }
  } catch (err) { /* 读不到就是没有地址 */ }
  return '';
}
function isLocal(url) {
  let u; try { u = new URL(String(url || '')); } catch (e) { return false; }
  return (u.protocol === 'http:' || u.protocol === 'https:') && !u.username && !u.password && LOCAL_HOSTS.includes(u.hostname);
}
// 没写设置时的投法：随包脚本，{folder} 换成这条反馈的文件夹
function auto(file, {pkg = PKG, env = process.env, f = fs, checking: chk} = {}) {
  const endpoint = endpointOf({pkg, env, f});
  const inCheck = chk === undefined ? checking(env) : !!chk;
  const command = [require('./python-bin.cjs').resolvePython(env), '-B', path.join(pkg, ...SENDER), '{folder}'];
  if (endpoint) command.push('--endpoint', endpoint);   // 脚本用的就是这里查过本机不本机的那个地址
  return {mode: 'auto', file, name: '', command, timeout: AUTO_TIMEOUT, blocked: inCheck && !isLocal(endpoint)};
}

// 发反馈认主进程记着的那一份设置。
const mine = new Map();   // 设置文件 → 记着的原文，没有这个文件是 null
function diskText(file, f) { try { return f.readFileSync(file, 'utf8'); } catch (e) { if (e.code === 'ENOENT') return null; throw e; } }
function sends(raw) {
  if (raw === null) return true;
  let v; try { v = JSON.parse(raw.replace(/^﻿/, '')); } catch (e) { return false; }
  return !!v && v.mode !== 'local' && Array.isArray(v.command);
}
function remember(userData, f = fs) { const file = settingsPath(userData); try { mine.set(file, diskText(file, f)); } catch (e) { /* 下次 refresh 再记 */ } }
// 问 working() 的前后各读一遍，一样才记
async function refresh(userData, working, f = fs) {
  const file = settingsPath(userData);
  try { const before = diskText(file, f); if (!await working() && diskText(file, f) === before) mine.set(file, before); } catch (e) { /* 读不到、问不到：照记着的 */ }
}
function takeFromDisk() { for (const file of mine.keys()) try { mine.set(file, diskText(file, fs)); } catch (e) { /* 照原来记着的 */ } }

// 读设置：{mode:'auto', command, timeout, blocked} 没写；{mode:'local'} 写了只存本机；{mode:'command', name, command, timeout} 自己写了命令；
// {mode:'bad', why} 写坏了（照样只存在本机）。o 给测试用：pkg 包目录、env 环境变量、checking 是不是测试模式
function readSettings(userData, f = fs, o = {}, selected) {
  let raw;
  const file = settingsPath(userData);
  try { raw = diskText(file, f); } catch (e) { return {mode: 'bad', file, temporary: true}; }
  if (mine.has(file) && sends(raw)) raw = mine.get(file);
  if (raw === null) {
    if (selected && selected.mode === 'auto') return selected;
    return auto(file, Object.assign({f}, o));
  }
  let v; try { v = JSON.parse(raw.replace(/^﻿/, '')); } catch (e) { return {mode: 'bad', file, why: '反馈设置.json 不是能读的格式。'}; }
  if (v && typeof v === 'object' && v.mode === 'local') keepLocal(userData, f);
  if (v && typeof v === 'object' && v.mode === 'local') return {mode: 'local', file};
  const cmd = v && v.command;
  if (!Array.isArray(cmd) || !cmd.length || !cmd.every(x => typeof x === 'string' && x.length && x.length < 1000))
    return {mode: 'bad', file, why: '反馈设置.json 里的 command 要写成一串字符串，例如 ["python", "投反馈.py", "{folder}"]。'};
  if (!cmd.includes('{folder}')) return {mode: 'bad', file, why: '反馈设置.json 里的 command 要有一项是 {folder}，软件在那里填反馈文件夹的路径。'};
  const name = typeof v.name === 'string' && v.name.trim() ? v.name.trim().slice(0, 40) : '设置里写的那条命令';
  const t = Number(v.timeout); const timeout = Number.isFinite(t) ? Math.min(TIMEOUT.max, Math.max(TIMEOUT.min, t)) : TIMEOUT.def;
  // meaning：给退出码配一句给用户看的话，例如 {"3": "还没人收：接手的人还没登记。"}；投法自己说的原话照样记进 本机记录.json 给修的人看
  const meaning = {};
  if (v.meaning && typeof v.meaning === 'object') for (const [k, t] of Object.entries(v.meaning)) if (/^\d{1,3}$/.test(k) && typeof t === 'string' && t.trim()) meaning[k] = t.trim().slice(0, 200);
  return {mode: 'command', file, name, command: cmd, timeout, meaning};
}
// 只比较去向，不把命令或地址交给页面。设置有变时不能借用打开面板时的确认。
function destination(s) {
  if (!s || !['auto','command'].includes(s.mode) || !Array.isArray(s.command) || !s.command.length) return null;
  const target = s.mode === 'auto' ? s.command.at(-1) : s.command;
  if (target === '{folder}' && !s.blocked) return null;
  return require('node:crypto').createHash('sha256').update(JSON.stringify([s.mode,s.name,target])).digest('hex');
}
// 用户点发送时按哪份设置办。打开面板和点发送之间设置真改了，就只存本机。
// 其中一头一时读不到不算改：打开时读不到的，面板已经说了「读到了就照设置办」；发送时读不到的，先把当时同意的去向记下，以后可以补发。
// 两头都没读到的记 asSettings：还没定发给谁，以后读到只存本机就只留本机（keepLocal），不然由用户看过去向再点（unsure 的 unread）。
function submission(draft, id, current) {
  if (!draft || !id || draft.id !== id) return {mode:'local'};
  if (current && current.temporary) {
    const consent = draft.unreadable ? {asSettings:true} : draft.target ? {mode:draft.mode, target:draft.target} : null;
    return consent ? Object.assign({}, current, {consent}) : {mode:'local'};
  }
  return destination(current) && (draft.unreadable || draft.target === destination(current)) ? current : {mode:'local'};
}
// 每份启动前只核对现在还准不准发。缺文件沿用已选的内置发件口，不能把别的读错当作默认设置。
// 不准发时回原因：settings_unreadable 是这一刻读不到（以后可以补发），settings_changed 是真改了
function notAllowed(folder, settings, f) {
  const current = readSettings(path.dirname(path.dirname(folder)), f, {}, settings);
  if (current.temporary) return 'settings_unreadable';
  return current.mode === settings.mode && current.name === settings.name &&
    JSON.stringify(current.command) === JSON.stringify(settings.command) ? '' : 'settings_changed';
}
// 给页面的那几样：不带命令和收件地址
function view(s) { s = s || {}; return {mode: s.mode, name: s.name || '', why: s.why || '', file: s.file, blocked: s.blocked === true, ...(s.temporary ? {unreadable: true} : {})}; }

function stamp(d) {
  const p = n => String(n).padStart(2, '0');
  return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '-' + p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
}
function readJson(file, f = fs) { try { return JSON.parse(f.readFileSync(file, 'utf8')); } catch (e) { return null; } }
function writeJson(file, v, f = fs) { const tmp = file + '.tmp'; f.writeFileSync(tmp, JSON.stringify(v, null, 2)); f.renameSync(tmp, file); }

// 存：parts 里每一样是一个附件（名字 → 字符串或 Buffer）。返回 {folder, id, files}；写完逐个读回来比，对不上就抛（不说「存下了」）
// 存下的反馈里「没带上的.json」的内容：带不上的写原因（页面给的 why），用户自己去掉的写「你去掉了」；都带上了回 null，不写这个文件
function notIncluded(include, why) {
  const out = {}, inc = include && typeof include === 'object' ? include : {}, w = why && typeof why === 'object' ? why : {};
  for (const k of Object.keys(w)) if (typeof w[k] === 'string' && w[k]) out[k] = w[k];
  for (const k of ['project', 'members', 'events', 'errors', 'shot']) if (inc[k] === false && !out[k]) out[k] = '你去掉了';
  return Object.keys(out).length ? out : null;
}

// 装附件：截图以外的每一份文字附件都先脱敏再存。逐个字符串过 redact（本机用户目录换成 ~、别处的 Users\某人 换成 <用户>、
// 常见密钥格式抹掉），再抹掉邮箱；在转成 JSON 之前做：转完反斜杠成了两个，用户目录就对不上了。
// 用户去掉了「项目」时，「没带上的.json」里读不到的原因只写「这会儿读不到。」，不带程序报错原文：原文常带着项目文件夹的路径和名字。
const EMAIL = /(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}/g;
function scrub(v, redact) {
  if (typeof v === 'string') return redact(v).replace(EMAIL, '<邮箱>');
  if (Array.isArray(v)) return v.map(x => scrub(x, redact));
  if (v && typeof v === 'object') { const o = {}; for (const [k, x] of Object.entries(v)) o[k] = scrub(x, redact); return o; }
  return v;
}
// 发出去之前再过一遍：transport.cjs 的 redact 只认用户目录、Users\某人 和几种常见密钥，这里补上
// 1. 路径：这一次的项目文件夹换成 <项目文件夹>（项目里面的相对路径留着）；别的绝对路径（盘符加文件夹、用户目录、~ 开头、网络共享、/home 和 /Users）只留最后一级的名字，前面换成 <路径>；操作系统的用户名换成 <用户>
// 2. 密钥：JWT、私钥块、飞书的 cli_ oc_ ou_ 编号、HuggingFace hf_、Tavily tvly-、xAI xai-、ElevenLabs sk_、请求头 Cookie 和 Authorization、网址里的 key token sig 参数
// 页面「附带内容」里点开看到的全文就是过完这一遍的样子（preview 和 pack 走同一条路）。
const reEsc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const SECRETS = [
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)/g, '<密钥已抹掉>'],
  [/\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}/g, '<密钥已抹掉>'],
  [/\b(?:cli|oc|ou|on|om|cc)_[A-Za-z0-9]{10,}/g, '<编号已抹掉>'],
  [/\b(?:hf_[A-Za-z0-9]{20,}|tvly-[A-Za-z0-9_-]{16,}|xai-[A-Za-z0-9]{20,}|sk_[A-Za-z0-9]{24,}|glpat-[A-Za-z0-9_-]{16,}|npm_[A-Za-z0-9]{30,})/g, '<密钥已抹掉>'],
  [/\b((?:Set-)?Cookie|Authorization|Proxy-Authorization|X-Api-Key)(\s*:\s*)[^\r\n]+/gi, '$1$2<已抹掉>'],
  [/([?&](?:api[_-]?key|key|token|access_token|secret|sig|signature|auth|password)=)[^&\s"'<>]+/gi, '$1<已抹掉>']
];
const lastName = p => { const s = String(p).split(/[\\/]+/).filter(Boolean); return s.length ? s[s.length - 1] : ''; };
function pathOf(m) {
  const tail = (m.match(/[.,;:)\]}、，。！？]+$/) || [''])[0], body = tail ? m.slice(0, -tail.length) : m, name = lastName(body);
  return '<路径>' + (name && !/^<[^>]*>$/.test(name) ? '/' + name : '') + tail;
}
// 路径里有空格（X:\文件夹 A\文件 B\a.mp4）：先整体认引号里的路径；没引号时，空格后面这一行里还有斜杠（这一段是文件夹名），
// 或者后面几个词里有带扩展名的（这一段是文件名），就当路径的一部分，不然遇空格就断，后半截原样留下
const SP = String.raw`(?:[^"'<>|*?\r\n\\/]{0,200}[\\/]|(?:[^\s"'<>|*?\\/]+ ){0,3}[^\s"'<>|*?\\/]*\.[A-Za-z0-9]{2,5}(?![A-Za-z0-9]))`;
const BODY = String.raw`(?:<用户>|[^\s"'<>|*?\r\n]|[ ](?=${SP}))*`;
const QUOTED = [/(["'])((?:[A-Za-z]:[\\/]|\\\\[^\s"'<>|*?\\/]+\\)[^"'\r\n]*)\1/g, /([「“])((?:[A-Za-z]:[\\/]|\\\\[^\s"'<>|*?\\/]+\\)[^」”\r\n]*)([」”])/g];
const PATHS = [new RegExp(String.raw`\b[A-Za-z]:[\\/]` + BODY, 'g'), new RegExp(String.raw`\\\\[^\s"'<>|*?\\/]+\\` + BODY, 'g'), /~[\\/](?:<用户>|[^\s"'<>|*?\r\n])*/g, /\/(?:Users|home)\/(?:<用户>|[^\s"'<>|*?\r\n])*/g];
function makeRedact(base, {folder = '', user = ''} = {}) {
  const dirs = [];
  if (typeof folder === 'string' && folder.trim().length > 3) {
    const f = folder.trim().replace(/[\\/]+$/, ''), back = f.replace(/\//g, '\\');
    for (const v of new Set([f, back, f.replace(/\\/g, '/'), back.replace(/\\/g, '\\\\')])) dirs.push(new RegExp(reEsc(v), 'gi'));
  }
  const who = typeof user === 'string' && user.length >= 4 ? new RegExp('(?<![A-Za-z0-9])' + reEsc(user) + '(?![A-Za-z0-9])', 'gi') : null;
  return function (text) {
    let s = String(text == null ? '' : text);
    for (const d of dirs) s = s.replace(d, '<项目文件夹>');
    s = base(s);
    for (const [re, to] of SECRETS) s = s.replace(re, to);
    s = s.replace(QUOTED[0], (m, q, body) => q + pathOf(body) + q).replace(QUOTED[1], (m, q, body, e) => q + pathOf(body) + e);
    for (const re of PATHS) s = s.replace(re, pathOf);
    if (who) s = s.replace(who, '<用户>');
    return s;
  };
}
function systemUser() { try { return os.userInfo().username || ''; } catch (e) { return ''; } }
const TRANSCRIPT = "项目完整对话.txt";
const ASR_PROBE = '本地转写试转记录.txt';
const FINDER = '找程序记录.json';   // shell/program_finder.py 认程序时找到什么、在哪找过：用户说「我明明装了」时能看出为什么没认到
// 找程序记录（主进程读，交给 pack；记录在核心的用户目录）：回 {text, why}。没有记录 text 是空的；超过 max（和 tools/send_feedback.py 的上限一样）时
// 不截半截（JSON 会坏），先去掉缩进，还超就只留没找到或起不来的那几个程序（trimmed 写明），再超就不带，why 写一句为什么，进「没带上的」
const FINDER_TOO_BIG = '找程序记录超过 64 KB，没带上。';
function finderLog(folder, f = fs, max = 64 * 1024) {
  let s = '';
  try { s = f.readFileSync(path.join(folder, FINDER), 'utf8'); } catch (e) { return {text: '', why: ''}; }
  if (Buffer.byteLength(s) <= max) return {text: s, why: ''};
  let data = null;
  try { data = JSON.parse(s.replace(/^\uFEFF/, '')); } catch (e) { return {text: '', why: FINDER_TOO_BIG}; }
  const flat = JSON.stringify(data);
  if (Buffer.byteLength(flat) <= max) return {text: flat, why: ''};
  const rows = data && data.programs && typeof data.programs === 'object' ? data.programs : {}, keep = {};
  for (const [k, v] of Object.entries(rows)) if (v && typeof v === 'object' && (!v.path || (Array.isArray(v.failed) && v.failed.length))) keep[k] = v;
  const small = JSON.stringify({programs: keep, dirs: Array.isArray(data.dirs) ? data.dirs : [], trimmed: '太长，只留了没找到或起不来的程序'});
  return Buffer.byteLength(small) <= max ? {text: small, why: ''} : {text: '', why: FINDER_TOO_BIG};
}
// 试转记录的最后一截（主进程读，交给 pack）：没有就是空字符串
function asrProbeLog(programsDir, f = fs, max = 16 * 1024) {
  try { const s = f.readFileSync(path.join(programsDir, 'logs', 'asr-probe.log'), 'utf8'); return s.length > max ? s.slice(s.indexOf('\n', s.length - max) + 1) : s; } catch (e) { return ''; }
}
function pack({include, context, version, shot, redact: base}) {
  const inc = include && typeof include === 'object' ? include : {}, c = context && typeof context === 'object' ? context : {};
  const folder = (c.project && c.project.folder) || c.folder || '';
  const redact = makeRedact(base || (x => String(x)), {folder, user: systemUser()});
  const j = v => JSON.stringify(scrub(v, redact), null, 2), parts = {'版本.json': JSON.stringify(scrub(version, redact), null, 2)};
  if (inc.project && c.project) parts['项目.json'] = j(c.project);
  if (inc.members && c.members) parts['成员当时的状态.json'] = j(c.members);
  if (inc.events && c.events && c.events.length) parts['最近发生的事.json'] = j({一共: c.eventsTotal, 最后几条: c.events});
  // 找程序记录：主进程给的是 finderLog 的 {text, why}（老的写法是一串字）；太长没带上时原因进「没带上的」
  const fin = typeof c.finder === 'string' ? {text: c.finder, why: ''} : (c.finder && typeof c.finder === 'object' ? c.finder : {text: '', why: ''});
  // 完整对话单独征得同意，先按原字符串脱敏，再写纯文本，既不截 400 字也不附带原始事件。
  if (inc.transcript === true && typeof c.transcript === 'string' && c.transcript.trim()) {
    parts[TRANSCRIPT] = scrub(c.transcript, redact);
  }
  const finder = inc.errors && typeof fin.text === 'string' && fin.text.trim() ? scrub(fin.text,redact) : '';
  const oversized = Buffer.byteLength(finder) > 64 * 1024;
  const no = notIncluded(inc, Object.assign({}, c.why && typeof c.why === 'object' ? c.why : {}, inc.errors && (fin.why || oversized) ? {找程序记录: fin.why || FINDER_TOO_BIG} : {}));
  if (no && inc.project === false) for (const k of Object.keys(no)) if (no[k] !== '你去掉了' && no[k] !== FINDER_TOO_BIG) no[k] = '这会儿读不到。';
  if (no) parts['没带上的.json'] = j(no);
  if (inc.errors && c.errors) parts['最近的报错.json'] = j(c.errors);
  // 本地转写工具的试转记录（shell/onboard_install.py 的 probe_log）：只有程序输出和转出来的字，跟着「最近的报错」走，同样先脱敏
  if (inc.errors && typeof c.asrProbe === 'string' && c.asrProbe.trim()) parts[ASR_PROBE] = redact(c.asrProbe);
  // 找程序记录：跟着「最近的报错」走，路径和用户名先脱敏（和别的附件同一个 redact）
  if (finder && !oversized) parts[FINDER] = finder;
  if (inc.shot && shot) parts[SHOT] = shot;
  return parts;
}

// 点开「附带内容」看的全文：和 pack 同一条路，每一样都给（用户去不去掉都能先看），截图不在里面。回 {文件名: 文字}
function preview({context, version, redact, include}) {
  const c = context && typeof context === 'object' ? context : {};
  const parts = pack({include: include || {project: true, members: true, events: true, errors: true, transcript: true, shot: false}, context: c, version, shot: null, redact});
  const out = {};
  for (const [name, body] of Object.entries(parts)) if (typeof body === 'string') out[name] = body;
  return out;
}

function save({userData, words, settings, parts = {}, now = new Date(), f = fs, rand = () => Math.random().toString(16).slice(2, 6)}) {
  const text = typeof words === 'string' ? words.trim() : '';
  if (!text) throw Error('写一两句哪里不对再发。');
  if (text.length > MAX_WORDS) throw Error('写得太长了，' + MAX_WORDS + ' 个字以内。');
  const id = stamp(now) + '-' + rand();
  const folder = path.join(root(userData), id);
  f.mkdirSync(root(userData), {recursive:true});
  f.mkdirSync(folder);   // 同号时绝不复用旧附件或许可
  const files = Object.assign({[WORDS]: text + '\n'}, parts);
  for (const [name, body] of Object.entries(files)) {
    if (body === undefined || body === null) continue;
    if (path.basename(name) !== name || name === RECORD) throw Error('附件名字不对：' + name);
    f.writeFileSync(path.join(folder, name), body);
  }
  for (const [name, body] of Object.entries(files)) {
    if (body === undefined || body === null) continue;
    const back = f.readFileSync(path.join(folder, name));
    if (!back.equals(Buffer.isBuffer(body) ? body : Buffer.from(String(body), 'utf8'))) throw Error('反馈没存好：' + name + ' 写进去和读出来不一样。');
  }
  const target = destination(settings);
  const consent = target ? {mode:settings.mode, target} : settings && settings.temporary && settings.consent || null;
  // marks：这一版起发件前先放标记，没标记又没结果就是还没交出去。没有这一样的旧记录分不出来，按「不确定寄没寄到」算
  writeJson(path.join(folder, RECORD), {id, at:now.toISOString(), sent:null, tries:[], marks:1, consent, ...(!consent ? {kept:'local'} : {})}, f);
  return {folder, id, files: Object.keys(files).filter(n => files[n] !== undefined && files[n] !== null)};
}

// 命令打出来的话里挑一句记进 本机记录.json 给修的人看：最后一行 JSON 的 message，没有就第一行字
function said(out) {
  const lines = String(out || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    if (lines[i][0] !== '{') continue;
    try { const j = JSON.parse(lines[i]); if (j && typeof j.message === 'string' && j.message.trim()) return j.message.trim().slice(0, 300); } catch (e) { /* 不是 JSON */ }
  }
  return lines.length ? lines[0].slice(0, 300) : '';
}

// 投法最后一行 JSON 里给机器读的几样（随包脚本的约定）：id 服务端回的编号、shot_dropped 自动去掉了截图、reason 为什么。
// 用户自己写的命令多半没有这几样，就都是空的
function reply(out) {
  const lines = String(out || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    if (lines[i][0] !== '{') continue;
    let j; try { j = JSON.parse(lines[i]); } catch (e) { continue; }
    if (!j || typeof j !== 'object' || Array.isArray(j)) continue;
    return {id: typeof j.id === 'string' && /^[\w-]{1,64}$/.test(j.id) ? j.id : null, shotDropped: j.shot_dropped === true,
      reason: typeof j.reason === 'string' ? j.reason.slice(0, 40) : ''};
  }
  return {id: null, shotDropped: false, reason: ''};
}

// 结束这条命令和它起的子进程（都是软件自己起的；Windows 上只 kill 父进程，它起的子命令行还会留着）
function killTree(child) {
  if (process.platform === 'win32' && child.pid) { try { cp.spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], {windowsHide: true}); return; } catch (e) { /* 退回 kill */ } }
  try { child.kill(); } catch (e) { /* 已经结束 */ }
}
// 交出去一次（随包脚本或设置里的命令）。回 {to, state, code, id, shotDropped, tooBig, why, reason?}，state 是
// 'local' 只存本机 | 'blocked' 测试模式不许发 | 'sent' 退出码 0 | 'kept' 去掉截图还超 5 MB | 'failed' 别的退出码或起不来 | 'unknown' 等满时限结束了它。
// 除了 local 每次都记进 本机记录.json；why 是脚本或命令自己说的话，只给修的人看。同一个文件夹同时只跑一次投递，发到过的不再重发
function permitted(rec, settings) {
  const c = rec && rec.consent;
  return !!(c && ['auto','command'].includes(c.mode) && typeof c.target === 'string' && /^[a-f0-9]{64}$/.test(c.target)
    && (!settings || (settings.mode === c.mode && destination(settings) === c.target)));
}
// 写的时候打开和发送都没读到设置、到现在还没定发给谁的
function unread(rec) { return !!(rec && rec.consent && rec.consent.asSettings === true && !rec.sent && !rec.kept && !rec.needsEdit); }
// 读到只存本机的那一刻，这种就只留本机，以后换了设置也不再问。写不进盘的先记在心里，下次再收
function keepLocal(userData, f) {
  let names; try { names = f.readdirSync(root(userData)); } catch (e) { return; }
  for (const d of names.map(n => path.join(root(userData), n))) {
    const {rec} = ledger(d, f);
    if (!unread(rec)) continue;
    rec.kept = 'local';
    try { writeJson(path.join(d, RECORD), rec, f); } catch (e) { known.set(path.resolve(d), rec); }
  }
}
// 文件放在反馈目录旁边，收件命令拿不到它。里面是这一次的编号，结果记下时 本机记录.json 里也写上同一个编号（done）：
// 两边对得上，就是结果记好了、只是标记没删掉；对不上或读不懂表示可能已经交出，不能猜测上次失败。
// 回 {rec, unsure}：unsure 是发到一半就断了、不确定寄没寄到，软件不自己再发，摆给用户决定。正在发的 rec 是 null
function ledger(folder, f) {
  if (inFlight.has(path.resolve(folder))) return {rec: null, unsure: false};
  const marker = folder + '.dispatch', key = path.resolve(folder);
  const release = () => { try { f.unlinkSync(marker); return true; } catch (e) { return e.code === 'ENOENT'; } };
  // 这次开着的时候已经知道结果、只是没能在盘上收拾干净的：照知道的算，顺手再收一次
  if (known.has(key)) {
    const rec = known.get(key);
    try { writeJson(path.join(folder, RECORD), rec, f); if (release()) known.delete(key); } catch { /* 下次再收 */ }
    return {rec, unsure: false};
  }
  const own = readJson(path.join(folder, RECORD), f);
  const open = !!own && !own.sent && !own.kept && !own.needsEdit;
  let raw;
  try { raw = f.readFileSync(marker, 'utf8'); }
  catch (e) { return {rec: own, unsure: open && (e.code !== 'ENOENT' || interrupted(own))}; }
  // 结果替换失败时留下完整记录。读回成功才恢复原文件，读不到或写到一半都保留现场。
  if (raw && own && own.done === raw) { release(); return {rec: own, unsure: false}; }
  let rec = null;
  try { rec = JSON.parse(raw); } catch { /* 空的或写了一半 */ }
  if (!rec || rec.id !== path.basename(folder) || !rec.tries?.length) return {rec: own, unsure: open};
  try { f.renameSync(marker, path.join(folder, RECORD)); } catch { /* 下次再换，结果先照它算 */ }
  return {rec, unsure: false};
}
// 旧版没有标记：自动补发到一半留着 sendingAuto，头一次发到一半的一条结果都没有
function interrupted(rec) { return !!rec.sendingAuto || (!rec.marks && !(rec.tries || []).length); }
// 一条结果都没有、也没写当初同意发给谁：最早的版本只存在本机的，和旧版头一次发到一半断了的，留下的记录一模一样，分不清是哪种
function unclear(rec) { return !rec.consent && !rec.marks && !rec.sendingAuto && !(rec.tries || []).length; }
const inFlight = new Map(), known = new Map();
function deliver(folder, settings, {spawn = cp.spawn, f = fs, now = () => new Date(), kill = killTree, auto: autoTry = false, again = false, shown, retryDelays = AUTO_RETRY_DELAYS} = {}) {
  const mode = settings && settings.mode, to = settings ? settings.name || '' : '', here = destination(settings);
  const shape = r => Object.assign({to, state: r.state, code: r.code === undefined ? null : r.code, id: r.id || null, shotDropped: r.shotDropped === true,
    tooBig: r.state === 'kept', why: r.why || ''}, r.meaning ? {meaning: r.meaning} : {}, r.reason ? {reason: r.reason} : {});
  const what = mode === 'auto' ? '随包的上传脚本' : '设置里的那条命令';
  // 记进 本机记录.json：每次的结果；发到了记编号。不再进补发清单的记 kept：太大不发了（too-big）、只存本机时存下的（local，
  // 以后设置改回默认也不补发：当初说了不发）、随包脚本说服务器不收（退出码 4，rejected：补多少次都一样）
  const key = path.resolve(folder);
  if (inFlight.has(key)) return inFlight.get(key);
  const marker = folder + '.dispatch';
  const mark = String(now().getTime()) + '-' + Math.random().toString(16).slice(2);
  // 标记删不掉（被别的程序占着）就先记在心里，不能让这一份从清单里消失
  const release = () => { try { f.unlinkSync(marker); } catch (e) { if (e.code !== 'ENOENT') known.set(key, Object.assign(existing, {done: mark})); } };
  let reserved = false;
  const seen = ledger(folder, f), unsure = seen.unsure;
  let existing = seen.rec;
  // 不确定寄没寄到的只有用户自己点了「再发一次」（again）才发。旧版的记录里没写当时同意发给谁，用户点了就是同意发给现在的去向；写了的换了去向不发
  // 当时没读到设置的、旧版留下分不清断没断的也要点了才发，而且只发给他点的时候看到的那个去向（shown，页面从 unsure 的 to 拿）
  const allowed = r => permitted(r, settings) || (again && !!r && !!here && (unread(r) || unclear(r) ? shown === undefined || shown === here : unsure && !r.consent));
  if (!existing || existing.kept || existing.needsEdit || (unsure && !again))
    return Promise.resolve(shape({state: 'local', reason: 'not_permitted'}));
  // 设置一时读不到：这一份原样留着，说实情，不当成「只存本机」
  if (settings && settings.temporary) return Promise.resolve(shape({state: 'failed', reason: 'settings_unreadable'}));
  if (mode !== 'command' && mode !== 'auto') return Promise.resolve(shape({state: 'local', why: settings?.why}));
  if (!allowed(existing)) return Promise.resolve(shape({state: 'local', reason: autoTry ? 'skip_auto' : 'not_permitted'}));
  // 现在发不了就什么都不记，它还是「不确定」
  if (unsure && settings.blocked) return Promise.resolve(shape({state: 'blocked'}));
  const note = r => {
    const rec = existing, at = now().toISOString();
    if (reserved) rec.done = mark;
    const t = {at, state: r.state, code: r.code === undefined ? null : r.code, why: r.why || '', mode};
    if (r.id) t.id = r.id;
    if (r.shotDropped) t.shotDropped = true;
    if (r.reason) t.reason = r.reason;
    if (autoTry && reserved) { t.auto = true; rec.autoTries = (Number(rec.autoTries) || 0) + 1; }
    rec.tries = (rec.tries || []).concat([t]).slice(-20);
    delete rec.sendingAuto;
    // 整包发出但没等到回应（noreply）或等满时限强停（unknown）：服务器可能已经收下，永久标成不再自动重发，防重复收
    if (r.state === 'unknown' || r.reason === 'noreply') rec.noAutoRetry = true;
    if (r.state === 'sent') rec.sent = Object.assign({at, to: to || mode, id: r.id || null}, r.shotDropped ? {shotDropped: true} : {});
    if (r.state === 'kept') rec.kept = 'too-big';

    // 单独超限时用户可在当前面板修改后再发。保留被拒原包，不让批量补发夹带已撤下的对话。
    if (mode === 'auto' && r.code === 4 && r.reason === 'conversation_too_large') rec.needsEdit = r.reason;
    else { if (r.state === 'failed' && mode === 'auto' && r.code === 4) rec.kept = 'rejected'; }
    // 按条维护下次自动重试时间：首次/手动失败排第 0 档（2 分钟），第 k 次自动重试失败排第 k 档（10 分钟、30 分钟），满上限或不可重试清掉
    const used = Number(rec.autoTries) || 0;
    if (mode === 'auto' && !rec.sent && !rec.kept && !rec.needsEdit && !rec.noAutoRetry && isAutoRetryableResult(r) && used < MAX_AUTO_TRIES && retryDelays.length) {
      const delay = retryDelays[Math.min(used, retryDelays.length - 1)];
      rec.nextRetryAt = now().getTime() + delay;
    } else {
      delete rec.nextRetryAt;
    }
    try {
      writeJson(path.join(folder, RECORD), rec, f);
      if (reserved) release();
    } catch {
      // 即使结果也写不进去，发件前留下的标记仍能拦住下一次补发。
      if (reserved) known.set(key, rec);
      if (reserved) try { f.writeFileSync(marker, JSON.stringify(rec), {flush: true}); } catch {}
    }
  };
  if (mode === 'auto' && settings.blocked) {
    const r = {state: 'blocked', why: '测试模式下收件地址不是本机，没有起上传脚本。'};
    note(r); return Promise.resolve(shape(r));
  }
  if (existing.sent) return Promise.resolve(shape({state: 'sent', code: 0, id: existing.sent.id || null, shotDropped: existing.sent.shotDropped === true, why: ''}));
  if (autoTry) {
    if (mode !== 'auto' || !canAutoRetry(existing)) {
      return Promise.resolve(shape({state: 'failed', code: null, why: '不符合自动重试条件。', reason: 'skip_auto'}));
    }
  }
  // 所有发件路径共用一把落盘的锁。拿到锁后再读，不能用扫描时的旧记录覆盖上一份结果。
  try { f.writeFileSync(marker, mark, {flag: unsure ? 'w' : 'wx', flush: true}); }
  catch (e) {
    if (!unsure && e.code !== 'EEXIST') release();   // 建了个空的又没写成：还没交出去，不留着它
    return Promise.resolve(shape({state: 'failed', reason: 'record_write_failed'}));
  }
  const latest = readJson(path.join(folder, RECORD), f);
  const no = notAllowed(folder, settings, f);
  if (!latest || latest.sent || latest.kept || latest.needsEdit || (!unsure && interrupted(latest)) || !allowed(latest) ||
      (autoTry && !canAutoRetry(latest)) || no) {
    if (!unsure) release();   // 原来就不确定的，标记留着
    return Promise.resolve(shape(no === 'settings_unreadable' ? {state: 'failed', reason: no} : {state: 'local', reason: 'settings_changed'}));
  }
  existing = latest;
  reserved = true;
  const first = !permitted(existing), old = unclear(existing);
  if (first) existing.consent = {mode, target: here};
  if (unsure) { existing.tries = (existing.tries || []).concat([cutOff(now, old)]); existing.noAutoRetry = true; }
  // 头一次定下发给谁的，先写进盘再交出去：途中关了软件，以后也只认这一个
  if (first) try { writeJson(path.join(folder, RECORD), existing, f); } catch (e) {
    if (!unsure) release();
    return Promise.resolve(shape({state: 'failed', reason: 'record_write_failed'}));
  }
  const args = settings.command.map(x => x === '{folder}' ? folder : x);
  const run = new Promise(resolve => {
    const bufs = [], outs = []; let size = 0, outSize = 0, done = false, child, timer;   // timer 先声明：起不来时 finish 要清它
    const decode = b => { const u = b.toString('utf8'); if (!u.includes('�')) return u; try { return new TextDecoder('gbk').decode(b); } catch (e) { return u; } };
    const finish = r => {
      if (done) return; done = true; clearTimeout(timer);
      note(r);
      const plain = mode === 'command' && r.state === 'failed' && r.code !== undefined && r.code !== null && settings.meaning ? settings.meaning[String(r.code)] : '';
      resolve(shape(Object.assign({}, r, plain ? {meaning: plain} : {})));
    };
    // 退出了：0 是发到了；脚本说测试模式拦下的当 blocked；退出码 4 而且说太大的留本机不再发；别的都是没发出去
    const closed = code => {
      const why = said(decode(Buffer.concat(bufs))), r = reply(decode(Buffer.concat(outs)));
      if (code === 0) return finish({state: 'sent', code, id: r.id, shotDropped: r.shotDropped, why});
      if (r.reason === 'checking') return finish({state: 'blocked', code, why});
      if (mode === 'auto' && code === 4 && r.reason === 'conversation_too_large') return finish({state: 'failed', code, why, reason: r.reason});
      if (code === 4 && r.reason === 'too_big') return finish({state: 'kept', code, why});
      finish({state: 'failed', code, shotDropped: r.shotDropped, why: why || (what + '说没成（退出码 ' + code + '）。'), reason: r.reason});
    };
    try {
      // 命令是 Python 写的也让它按 UTF-8 打字（中文的原因才读得对）；读的时候 UTF-8 读不通再按 GBK 读
      child = spawn(args[0], args.slice(1), {cwd: os.homedir(), windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: Object.assign({}, process.env, {PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1'})});
    } catch (e) { return finish({state: 'failed', why: '起不了' + what + '：' + e.message}); }
    timer = setTimeout(() => {
      kill(child);
      finish({state: 'unknown', why: '等了 ' + settings.timeout + ' 秒，' + what + '还没说发没发出去，软件把它结束了。'});
    }, settings.timeout * 1000);
    const keep = d => { if (size < 64000) { bufs.push(d); size += d.length; } };
    child.stdout && child.stdout.on('data', d => { keep(d); if (outSize < 64000) { outs.push(d); outSize += d.length; } });
    child.stderr && child.stderr.on('data', keep);
    child.on('error', e => finish({state: 'failed', why: '起不了' + what + '：' + e.message}));
    child.on('close', closed);
  }).finally(() => inFlight.delete(key));
  inFlight.set(key, run);
  return run;
}

function cutOff(now, old) { return {at: now().toISOString(), state: 'unknown', code: null, why: old ? '旧版留下的，分不清是只存在本机，还是发到一半软件关了。' : '上次发到一半软件关了，不确定寄没寄到。', reason: 'interrupted'}; }

// 单次结果或一条 本机记录.json 能不能自动重试：只认内置上传脚本（mode=auto）的 offline、cut、timeout、server（排除退出码 3、4）；
// 出现过 noreply / unknown、或上次自动上传中途异常（sendingAuto）的绝不自动重发；每条最多自动重试 MAX_AUTO_TRIES 次；旧记录没有明确许可的都留在本机
function isAutoRetryableResult(r) {
  if (!r || r.state !== 'failed') return false;
  if (r.code === 3 || r.code === 4) return false;
  return AUTO_RETRY_REASONS.has(r.reason) || (r.code === 5 && !r.reason);
}
function canAutoRetry(rec) {
  if (!permitted(rec) || rec.consent.mode !== 'auto' || rec.sent || rec.kept || rec.needsEdit || rec.noAutoRetry || rec.sendingAuto) return false;
  if ((Number(rec.autoTries) || 0) >= MAX_AUTO_TRIES) return false;
  const tries = Array.isArray(rec.tries) ? rec.tries : [];
  if (!tries.length) return false;
  if (tries.some(t => t && (t.state === 'unknown' || t.reason === 'noreply'))) return false;
  const last = tries[tries.length - 1];
  if (!last || last.mode !== 'auto') return false;
  return isAutoRetryableResult(last);
}

// 还没发到的：有 本机记录.json、没有 sent、也没有 kept（太大不发了、只存本机时存下的、服务器说不收的）的文件夹，新的在前
function pending(userData, f = fs, settings) {
  let names; try { names = f.readdirSync(root(userData)); } catch (e) { return []; }
  return names.sort().reverse().map(n => path.join(root(userData), n))
    .filter(d => {
      const {rec: r, unsure} = ledger(d, f);
      if (unsure || !permitted(r, settings) || r.needsEdit) return false;
      return r && !r.sent && !r.kept;
    });
}
// 发到一半断了、不确定寄没寄到的，新的在前：什么时候写的、原话的开头，让用户认得出是哪一份。
// 给了现在的设置就顺带说 elsewhere：当初同意发去的地方和现在的不一样，不能再发，只能留在本机
// 当时没读到设置、还没定发给谁的也摆在这里（why 是 unread），不混进批量补发；旧版留下、分不清断没断的 why 是 old。这两种的 to 是现在的去向，点的时候原样带回来
function unsure(userData, f = fs, settings) {
  let names; try { names = f.readdirSync(root(userData)); } catch (e) { return []; }
  const out = [];
  for (const id of names.sort().reverse()) {
    const d = path.join(root(userData), id), l = ledger(d, f), why = unread(l.rec) ? 'unread' : l.unsure && unclear(l.rec) ? 'old' : '';
    if (!l.unsure && !why) continue;
    let words = ''; try { words = f.readFileSync(path.join(d, WORDS), 'utf8').replace(/\s+/g, ' ').trim(); } catch (e) { /* 原话读不到就只说时间 */ }
    out.push({id, at: l.rec.at || null, words: words.length > 40 ? words.slice(0, 40) + '…' : words,
      ...(why ? {why, to: destination(settings)} : l.rec.consent && destination(settings) && !permitted(l.rec, settings) ? {elsewhere: true} : {})});
  }
  return out;
}
// 用户点了「再发一次」或「不用再发」的那一份：只认现在还没了结的，别的编号不管
function openOne(userData, id, f) {
  const d = [...unsure(userData, f).map(x => path.join(root(userData), x.id)), ...pending(userData, f)].find(x => path.basename(x) === id);
  if (!d) throw Error('这条反馈已经处理过了。');
  return d;
}
async function again(userData, id, settings, opts = {}) { return deliver(openOne(userData, id, opts.f || fs), settings, Object.assign({}, opts, {again: true})); }
function drop(userData, id, {f = fs, now = () => new Date()} = {}) {
  const d = openOne(userData, id, f), {rec, unsure} = ledger(d, f);
  if (unsure) rec.tries = (rec.tries || []).concat([cutOff(now, unclear(rec))]);
  delete rec.sendingAuto; delete rec.nextRetryAt;
  rec.kept = 'user';
  writeJson(path.join(d, RECORD), rec, f);   // 写不进去就抛，页面照实说没记下来
  known.delete(path.resolve(d));
  try { f.unlinkSync(d + '.dispatch'); } catch { /* 没有标记，或者一时删不掉：kept 已经记下了 */ }
}
// 一次扫描同时拿到可自动重试的条目（带 folder、id、rec），避免反复读盘
function scanAuto(userData, f = fs, settings) {
  let names; try { names = f.readdirSync(root(userData)); } catch (e) { return []; }
  const out = [];
  for (const n of names.sort()) {
    const d = path.join(root(userData), n);
    const {rec: r, unsure} = ledger(d, f);
    if (!unsure && canAutoRetry(r) && permitted(r,settings)) out.push({folder: d, id: (r && r.id) || n, rec: r});
  }
  return out;
}
function pendingAuto(userData, f = fs) {
  return scanAuto(userData, f).map(x => x.folder);
}

// 补发：auto 和 command 都能补发；local、bad 不试（tried 0）；测试模式不许发时一条都不起，算 blocked。
// 回 {mode, tried, sent, failed, unknown, blocked, kept, why, pending, codes}，codes 是没发成的各退出码各几条（起不来的记在 "null"）。
// 随包脚本连不上、今天发太多、等满时限、被拦下时后面的不再试（一样会失败，每条还要等）。同一个用户目录同时只补发一轮，再按一次等这一轮的结果
const resending = new Map();
const autoResending = new Map();
function resend(userData, settings, opts = {}) {
  if (resending.has(userData)) return resending.get(userData);
  const run = (async () => {
    const s = settings || {}, f = opts.f || fs;
    const out = {mode: s.mode, tried: 0, sent: 0, failed: 0, unknown: 0, blocked: 0, kept: 0, why: '', codes: {}};
    // 若与正在跑的自动重试重叠：先等它结束，并把这一轮已经试过的文件夹并进结果且跳过，绝不把刚报 noreply/unknown/限流的同一条立刻再发一遍
    const skip = new Set();
    let stopAfterAuto = false;
    if (autoResending.has(userData)) {
      const prev = await autoResending.get(userData).catch(() => null);
      if (prev && prev.tried > 0) {
        out.tried += prev.tried; out.sent += prev.sent; out.failed += prev.failed;
        out.unknown += prev.unknown; out.blocked += prev.blocked; out.kept += prev.kept;
        if (prev.why && !out.why) out.why = prev.why;
        for (const [k, v] of Object.entries(prev.codes || {})) out.codes[k] = (out.codes[k] || 0) + v;
        if (prev.triedFolders) for (const k of prev.triedFolders) skip.add(k);
        if (s.mode === 'auto' && (prev.blocked > 0 || prev.unknown > 0 || (prev.codes && (prev.codes['2'] || prev.codes['3'])))) stopAfterAuto = true;
      }
    }
    if (stopAfterAuto) { out.pending = pending(userData, f).length; return out; }
    const list = pending(userData, f, s).filter(d => !skip.has(path.resolve(d)));
    if (s.temporary) out.reason = 'settings_unreadable';
    if (s.mode === 'auto' && s.blocked) out.blocked = list.length;
    else if (s.mode === 'auto' || s.mode === 'command') for (const d of list) {
      if (inFlight.has(path.resolve(d))) continue;
      const r = await deliver(d, s, opts);
      if (r.reason === 'settings_changed') break;
      if (r.reason === 'settings_unreadable') { out.reason = r.reason; break; }
      out.tried++;
      if (r.state === 'failed') { const k = r.code === null ? 'null' : String(r.code); out.codes[k] = (out.codes[k] || 0) + 1; out.failed++; }
      else if (r.state in out) out[r.state]++;
      if (r.state !== 'sent' && !out.why) out.why = r.why;
      if (s.mode === 'auto' && (r.state === 'unknown' || r.state === 'blocked' || (r.state === 'failed' && (r.code === 2 || r.code === 3)))) break;
    }
    out.pending = pending(userData, f).length;
    return out;
  })().finally(() => resending.delete(userData));
  resending.set(userData, run);
  return run;
}

// 自动补发：只处理 mode=auto 且未拦下时的可自动重试项（offline / cut / timeout / server），按已试次数少→最早到期→较旧优先排序，避免旧条饿死；
// 每轮最多 maxPerRound 条；遇连不上、限流、5xx、写盘失败、超时强停或退出信号立刻停这一轮，不刷服务器。已有手动或自动补发在跑时直接跳过
function resendAuto(userData, settings, opts = {}) {
  const s = settings || {}, f = opts.f || fs, now = opts.now || (() => new Date());
  const shouldStop = typeof opts.shouldStop === 'function' ? opts.shouldStop : () => false;
  const dueOnly = opts.dueOnly === true;
  const maxPerRound = Number.isInteger(opts.maxPerRound) && opts.maxPerRound > 0 ? opts.maxPerRound : MAX_AUTO_PER_ROUND;
  if (resending.has(userData) || autoResending.has(userData)) {
    return Promise.resolve({mode: s.mode, skipped: true, tried: 0, sent: 0, failed: 0, unknown: 0, blocked: 0, kept: 0, why: '', codes: {}, pending: pending(userData, f).length, sentIds: [], exhaustedIds: [], updated: {}, triedFolders: new Set()});
  }
  const run = (async () => {
    const nowMs = now().getTime();
    let items = scanAuto(userData, f, s);
    if (dueOnly) items = items.filter(x => (Number(x.rec.nextRetryAt) || 0) <= nowMs);
    items.sort((a, b) => (Number(a.rec.autoTries) || 0) - (Number(b.rec.autoTries) || 0) || (Number(a.rec.nextRetryAt) || 0) - (Number(b.rec.nextRetryAt) || 0));
    const list = items.slice(0, maxPerRound);
    const out = {mode: s.mode, tried: 0, sent: 0, failed: 0, unknown: 0, blocked: 0, kept: 0, why: '', codes: {}, sentIds: [], exhaustedIds: [], updated: {}, triedFolders: new Set()};
    if (s.mode === 'auto' && s.blocked) out.blocked = list.length;
    else if (s.mode === 'auto') for (const item of list) {
      if (shouldStop()) break;
      const key = path.resolve(item.folder);
      if (inFlight.has(key)) continue;
      out.triedFolders.add(key);
      const r = await deliver(item.folder, s, Object.assign({}, opts, {auto: true, now}));
      if (r.reason === 'settings_changed') { out.skipped = true; break; }
      if (r.reason === 'settings_unreadable') { out.reason = r.reason; break; }
      if (r.reason === 'skip_auto') continue;
      out.tried++;
      if (r.state === 'sent') out.sentIds.push(item.id);
      if (r.state === 'failed') { const k = r.code === null ? 'null' : String(r.code); out.codes[k] = (out.codes[k] || 0) + 1; out.failed++; }
      else if (r.state in out) out[r.state]++;
      if (r.state !== 'sent' && !out.why) out.why = r.why;
      const after = readJson(path.join(item.folder, RECORD), f);
      const exhausted = !!(after && !after.sent && !after.kept && !after.noAutoRetry && !after.sendingAuto && (Number(after.autoTries) || 0) >= MAX_AUTO_TRIES && isAutoRetryableResult(r));
      if (exhausted) out.exhaustedIds.push(item.id);
      out.updated[item.id] = {state: r.state, code: r.code, reason: r.reason || '', exhausted};
      if (r.reason === 'record_write_failed' || r.state === 'unknown' || r.state === 'blocked' || (r.state === 'failed' && (r.code === 2 || r.code === 3 || r.code === 5))) break;
    }
    out.pending = pending(userData, f).length;
    return out;
  })().finally(() => autoResending.delete(userData));
  autoResending.set(userData, run);
  return run;
}

// 自动重试调度器（主进程持有）：按每条反馈各自的 nextRetryAt 调度（2 分钟 → 10 分钟 → 30 分钟，最多 3 次），新增失败不重置旧条等待时间；
// 遇错后整队列冷却一档避免刷服务器，但不会饿死其他待发条；遇 429 暂停自动重试；软件启动时 1 分钟后试一次到期项；退出时 stop() 停表并阻断后续启动
function createAutoRetry({userData, readSettings, deliverOpts = {}, delays = AUTO_RETRY_DELAYS, startupDelay = STARTUP_RETRY_DELAY,
  setTimer = setTimeout, clearTimer = clearTimeout, now = () => new Date(), onResult = null, f = fs, refresh: freshen = async () => {}}) {
  let timer = null, stopped = false, running = false, activeRun = null, cooldownUntil = 0, rateLimitedUntil = 0;
  const ud = () => (typeof userData === 'function' ? userData() : userData);
  const cancel = () => { if (timer !== null) { clearTimer(timer); timer = null; } };
  const activeSettings = () => {
    if (stopped) return null;
    return readSettings();
  };
  const armNext = (minDelayMs = 0, s = activeSettings()) => {
    cancel();
    if (stopped || !s || !delays.length || (!s.temporary && (s.mode !== 'auto' || s.blocked))) return false;
    // 临时读错只安排下次检查。到点后仍须读到当前许可才能发。
    if (s.temporary) minDelayMs = Math.max(minDelayMs, delays[0] || 60000);
    const items = scanAuto(ud(), f, s.temporary ? undefined : s);
    if (!items.length) return false;
    const nowMs = now().getTime();
    let earliest = Infinity;
    for (const it of items) {
      const t = Number(it.rec.nextRetryAt);
      const due = Number.isFinite(t) && t > 0 ? t : (minDelayMs > 0 ? nowMs + minDelayMs : nowMs + delays[0]);
      if (due < earliest) earliest = due;
    }
    const wakeAt = Math.max(nowMs + minDelayMs, cooldownUntil, rateLimitedUntil, earliest);
    const delay = Math.max(0, wakeAt - nowMs);
    timer = setTimer(() => {
      timer = null;
      run();
    }, delay);
    if (timer && typeof timer.unref === 'function') timer.unref();
    return true;
  };
  const later = () => { cooldownUntil = Math.max(cooldownUntil, now().getTime() + (delays[0] || 120000)); armNext(); };
  const run = async () => {
    if (stopped || running) return;
    if (now().getTime() < rateLimitedUntil) { armNext(); return; }
    running = true;
    await freshen();
    running = false;
    const s = activeSettings();
    // temporary：这一次没读到，不等于改了。隔一档再看
    if (s && s.temporary) { later(); return; }
    if (!s || s.mode !== 'auto' || s.blocked) return;
    running = true;
    let out = null;
    try {
      activeRun = resendAuto(ud(), s, Object.assign({f, now, retryDelays: delays, shouldStop: () => stopped, dueOnly: true}, deliverOpts));
      out = await activeRun;
    } finally {
      activeRun = null;
      running = false;
    }
    if (out && typeof onResult === 'function' && (out.tried > 0 || (out.sentIds && out.sentIds.length))) {
      try { onResult({pending: out.pending, sent: out.sent, failed: out.failed, sentIds: out.sentIds, exhaustedIds: out.exhaustedIds, updated: out.updated}); } catch (e) { /* 通知页面失败不影响调度 */ }
    }
    if (stopped || !out) return;
    const nowMs = now().getTime();
    if (out.skipped) {
      cooldownUntil = Math.max(cooldownUntil, nowMs + (delays[0] || 60000));
      armNext();
      return;
    }
    if (out.blocked > 0) return;
    if (out.codes && out.codes['3']) {
      rateLimitedUntil = nowMs + RATE_LIMIT_PAUSE_MS;
      armNext(); return;
    }
    if (out.failed > 0 || out.unknown > 0 || out.reason === 'settings_unreadable') later(); else armNext();
  };
  return {
    startup() {
      if (stopped || timer !== null || running) return false;
      return armNext(startupDelay);
    },
    onSend(r, settings) {
      if (!r || (settings && settings.mode!=='auto')) return;
      if (r.state === 'sent') { rateLimitedUntil = 0; cooldownUntil = 0; if(!running) armNext(0,settings); return; }
      if (r.state === 'failed' && r.code === 3) { rateLimitedUntil = now().getTime() + RATE_LIMIT_PAUSE_MS; if(!running) armNext(0,settings); return; }
      if (isAutoRetryableResult(r) && !running) armNext(0,settings);
    },
    onResend(out) {
      if (!out) return;
      if (out.sent > 0) { rateLimitedUntil = 0; cooldownUntil = 0; }
      if (out.blocked > 0 || (out.codes && out.codes['3'])) {
        if (out.codes && out.codes['3']) rateLimitedUntil = now().getTime() + RATE_LIMIT_PAUSE_MS;
        if(out.blocked > 0) cancel(); else if(!running) armNext();
        return;
      }
      if (!running) armNext();
    },
    stop() { stopped = true; cancel(); return activeRun; },
    active() { return timer !== null || running; }
  };
}

module.exports = {remember, refresh, takeFromDisk, destination, submission,TRANSCRIPT, asrProbeLog, ASR_PROBE, finderLog, FINDER, root, settingsPath, readSettings, view, checking, endpointOf, isLocal, save, deliver, resend, resendAuto, pending, unsure, again, drop, scanAuto, pendingAuto, canAutoRetry, isAutoRetryableResult, createAutoRetry, said, reply, notIncluded, pack, preview, makeRedact,
  RECORD, WORDS, SHOT, MAX_WORDS, AUTO_TIMEOUT, AUTO_RETRY_DELAYS, STARTUP_RETRY_DELAY, MAX_AUTO_TRIES, MAX_AUTO_PER_ROUND, RATE_LIMIT_PAUSE_MS, AUTO_RETRY_REASONS};
