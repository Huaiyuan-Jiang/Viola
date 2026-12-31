'use strict';
// 双击 .viola 用小薇打开：登记到当前 Windows 用户名下（HKCU\Software\Classes，不要管理员），取消登记，查现在登记的是谁。
// 登记指到软件自带的 electron.exe，带 --creator-cut-open-file：这个参数老的入口文件（boot.cjs）会直接放行到 main.cjs，
// 所以早就发出去的包收到一次更新以后也能双击。那个进程只把路径交给主窗口、去起启动器（open-project.cjs 的 handOver）。
//
// 只在正式包里登记（formal）：自查、测试、从源码检出的一律不碰注册表。
// 别人的不动：.viola 归了别的软件（用户在「打开方式」里选的、那个软件自己登记的），不抢，取消时也不删。这时只把小薇加进右键的「打开方式」，默认还是那个软件；
// 另一份小薇登记的，打开这一份时换成这一份（双击开的是最后打开过的那一份），取消时只删自己的。
//
// 注册表那一层（registry）能换替身：read(键) 回 {键: {名字: 值}} 或 null（没有这个键），write(一份 .reg 的字)。
// 读写都走 reg.exe 的导出、导入文件：它们是 UTF-16，路径里的中文不会变成问号（reg query 打在屏幕上的字按系统代码页，英文系统上会丢）。
const fs = require('node:fs'), os = require('node:os'), path = require('node:path'), crypto = require('node:crypto');

const EXT = '.viola', PROG = 'Viola.Project', FLAG = '--creator-cut-open-file', NAME = '小薇工程文件', LAUNCHER = '打开小薇.exe';
const CLASSES = 'HKEY_CURRENT_USER\\Software\\Classes', MACHINE = 'HKEY_LOCAL_MACHINE\\Software\\Classes';
const CHOSEN = 'HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\FileExts\\' + EXT + '\\UserChoice';   // 用户在「打开方式」里选过的，只读，从不改
// 带着任何一个就是在测，不是用户在用（和启动器 打开.cs 的 CheckVars 同一批，再加静默起动的）
const CHECK_VARS = ['CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_USER_DATA', 'CREATOR_CHECK_DIR', 'CREATOR_REAL_CHECK', 'CREATOR_SHOT', 'CREATOR_QUIT_AFTER_MS',
  'CREATOR_FAKE_ONLY', 'CREATOR_STATUS_FILE', 'CREATOR_UPDATE_TEST', 'CREATOR_UPDATE_DIR', 'CREATOR_LAUNCHER_QUIET'];

const launcherOf = shell => path.join(shell, '..', '..', LAUNCHER);
// 正式包：Windows 上、shell 在「程序文件…」里、上一层有启动器、用的是包里自带的 Electron、没带自查变量
function formal({shell, exe = process.execPath, env = process.env, platform = process.platform, exists = fs.existsSync}) {
  return platform === 'win32' && !CHECK_VARS.some(k => env[k]) && path.basename(path.dirname(path.resolve(shell))).startsWith('程序文件')
    && same(exe, path.join(shell, 'node_modules', 'electron', 'dist', 'electron.exe')) && exists(launcherOf(shell));
}
const same = (a, b) => path.resolve(String(a)).toLowerCase() === path.resolve(String(b)).toLowerCase();
const command = ({exe, shell}) => '"' + exe + '" "' + shell + '" ' + FLAG + ' "%1"';
// 登记的命令是不是小薇写的：是就回它指着哪个 shell 文件夹
function shellIn(text) { const m = /^"[^"]+" "([^"]+)" --creator-cut-open-file "%1"$/.exec(String(text || '')); return m ? m[1] : null; }

// ── .reg 文件的读和写。值只认字符串，别的类型（hex、dword）原样留着字，不会被当成空的 ──
const quote = s => '"' + String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"';
const unquote = s => s.slice(1, -1).replace(/\\(.)/g, '$1');
function parseReg(text) {
  const out = {}; let at = null;
  for (const line of String(text).replace(/^\uFEFF/, '').replace(/\\\r?\n\s*/g, '').split(/\r?\n/)) {
    const key = /^\[(.+)\]$/.exec(line);
    if (key) { at = out[key[1]] = {}; continue; }
    const v = /^(@|"(?:[^"\\]|\\.)*")=(.*)$/.exec(line);
    if (at && v) at[v[1] === '@' ? '' : unquote(v[1])] = /^"(?:[^"\\]|\\.)*"$/.test(v[2]) ? unquote(v[2]) : v[2];
  }
  return out;
}
// changes：[键, {名字: 值, 名字: null 是删这个值}] 或 [键, null]（连下面的一起删）
function toReg(changes) {
  return 'Windows Registry Editor Version 5.00\r\n\r\n' + changes.map(([key, values]) => values === null ? '[-' + key + ']\r\n'
    : '[' + key + ']\r\n' + Object.entries(values).map(([n, v]) => (n ? quote(n) : '@') + '=' + (v === null ? '-' : quote(v)) + '\r\n').join('')).join('\r\n');
}

// 真的注册表。读不了（被公司的管理策略关掉了）时抛错，不当成「没有登记」去写
function windowsRegistry({execFile = require('node:child_process').execFile, tmp = os.tmpdir(), env = process.env} = {}) {
  const exe = path.join(env.SystemRoot || env.windir || 'C:\\Windows', 'System32', 'reg.exe');
  const run = args => new Promise(ok => execFile(exe, args, {windowsHide: true, timeout: 15000}, e => ok(!e)));
  const file = () => path.join(tmp, 'viola-' + crypto.randomBytes(8).toString('hex') + '.reg');
  let works = null;
  return {
    async read(key) {
      const f = file();
      try {
        if (await run(['export', key, f, '/y'])) return parseReg(fs.readFileSync(f, 'utf16le'));
        works = works || run(['query', 'HKEY_CURRENT_USER\\Environment']);   // 导不出来：是没有这个键，还是整个不让读
        if (await works) return null;
        works = null; throw Object.assign(Error('这台电脑不让软件读注册表。'), {code: 'NO_REGISTRY'});
      } finally { try { fs.rmSync(f, {force: true}); } catch { /* 系统会清临时文件夹 */ } }
    },
    async write(text) {
      const f = file();
      try { fs.writeFileSync(f, '\uFEFF' + text, {encoding: 'utf16le', flag: 'wx'}); if (!await run(['import', f])) throw Object.assign(Error('没能登记，这台电脑可能不让软件改注册表。'), {code: 'NO_REGISTRY'}); }
      finally { try { fs.rmSync(f, {force: true}); } catch { /* 同上 */ } }
    },
  };
}

// 键名不分大小写
const pickKey = (tree, key) => { const k = tree && Object.keys(tree).find(x => x.toLowerCase() === key.toLowerCase()); return k ? tree[k] : null; };
// 现在双击 .viola 开的是谁：by 是 none（没人登记）、me、copy（另一份小薇）、app（别的软件）。
// complete：自己登记的那几样都在、都对，不用再写。beside：默认值是别的软件的，只登记进「打开方式」。taken：Viola.Project 这个名字被别的软件占着，一个字都不写
async function who({registry, shell, exe = process.execPath}) {
  const [ext, prog, machine, chosen] = [await registry.read(CLASSES + '\\' + EXT), await registry.read(CLASSES + '\\' + PROG), await registry.read(MACHINE + '\\' + EXT), await registry.read(CHOSEN)];
  const at = pickKey(ext, CLASSES + '\\' + EXT) || {}, cmd = (pickKey(prog, CLASSES + '\\' + PROG + '\\shell\\open\\command') || {})[''];
  const owner = shellIn(cmd), mine = !!owner && same(owner, shell), taken = !!cmd && !owner;
  const picked = (pickKey(chosen, CHOSEN) || {}).ProgId, theirs = at[''] || (pickKey(machine, MACHINE + '\\' + EXT) || {})[''], other = id => !!id && id.toLowerCase() !== PROG.toLowerCase();
  const beside = other(picked) || other(theirs), listed = PROG in (pickKey(ext, CLASSES + '\\' + EXT + '\\OpenWithProgids') || {});
  const extra = {ext, prog, mine, taken, beside, complete: cmd === command({exe, shell}) && (beside ? listed : at[''] === PROG)};
  if (other(picked || theirs)) return {by: 'app', name: picked || theirs, ...extra};   // 用户自己选过的最大：选了小薇，默认值写着别的也是小薇开
  if (taken) return {by: 'app', name: PROG, ...extra};   // 名字撞了，可是命令不是小薇写的
  if (!owner) return {by: 'none', ...extra};
  return mine ? {by: 'me', ...extra} : {by: 'copy', shell: owner, ...extra};
}

function adding({exe, shell, beside}) {
  const p = CLASSES + '\\' + PROG;
  return [[p, {'': NAME, FriendlyTypeName: NAME}], [p + '\\DefaultIcon', {'': path.join(shell, 'icon', 'viola-2.ico')}],
    [p + '\\shell\\open\\command', {'': command({exe, shell})}],
    ...(beside ? [] : [[CLASSES + '\\' + EXT, {'': PROG}]]), [CLASSES + '\\' + EXT + '\\OpenWithProgids', {[PROG]: ''}]];
}
// 只删自己写过的。.viola 下面要是还有别的软件留的东西，只去掉指着小薇的那两处
function removing({ext}) {
  const key = CLASSES + '\\' + EXT, open = key + '\\OpenWithProgids', left = {};
  for (const [k, values] of Object.entries(ext || {})) for (const n of Object.keys(values)) {
    const ours = k.toLowerCase() === key.toLowerCase() && n === '' && values[n].toLowerCase() === PROG.toLowerCase() || k.toLowerCase() === open.toLowerCase() && n.toLowerCase() === PROG.toLowerCase();
    if (!ours) left[k] = true;
  }
  const out = [[CLASSES + '\\' + PROG, null]];
  if (!ext) return out;
  if (!Object.keys(left).length) return [...out, [key, null]];
  if (String((pickKey(ext, key) || {})['']).toLowerCase() === PROG.toLowerCase()) out.push([key, {'': null}]);
  if (pickKey(ext, open)) out.push([open, Object.keys(left).some(k => (k + '\\').toLowerCase().startsWith((open + '\\').toLowerCase())) ? {[PROG]: null} : null]);   // 里面只有小薇那一条的，整个是小薇建的
  return out;
}

// 照设置里的开关对一遍：开着就登记（已经对的不写），关着就把自己登记的删掉。
// 回 {by, changed}；不是正式包回 {by:'skip'}，注册表一个字不读不写
let chain = Promise.resolve();
function sync(o) { const job = chain.then(() => sync1(o)); chain = job.catch(() => {}); return job; }   // 开关连着点，按顺序一次做一件
async function sync1({on, shell, exe = process.execPath, env = process.env, registry, isFormal = formal}) {
  if (!isFormal({shell, exe, env})) return {by: 'skip', changed: false};
  registry = registry || windowsRegistry({env});
  const now = await who({registry, shell, exe});
  if (on) {
    if (now.taken || now.complete) return {by: now.by, name: now.name, changed: false};
    await registry.write(toReg(adding({exe, shell, beside: now.beside})));
  } else {
    if (!now.mine) return {by: now.by, name: now.name, changed: false};   // 归了别的软件，可是小薇自己写的那几处还在：照样收拾掉
    await registry.write(toReg(removing(now)));
  }
  const after = await who({registry, shell, exe});
  if (on ? !after.complete : after.mine) throw Object.assign(Error('没能登记，这台电脑可能不让软件改注册表。'), {code: 'NO_REGISTRY'});
  return {by: after.by, name: after.name, changed: true};
}
// 设置页要的：can 是不是正式包，by 同上。读不了回 by:'unknown'
// quick：只问是不是正式包，不读注册表
async function status({shell, exe = process.execPath, env = process.env, registry, isFormal = formal, quick}) {
  if (!isFormal({shell, exe, env})) return {can: false, by: 'skip'};
  if (quick) return {can: true};
  await chain;
  try { const w = await who({registry: registry || windowsRegistry({env}), shell, exe}); return {can: true, by: w.by}; } catch { return {can: true, by: 'unknown'}; }
}

module.exports = {EXT, PROG, FLAG, LAUNCHER, CLASSES, CHECK_VARS, launcherOf, formal, command, shellIn, parseReg, toReg, windowsRegistry, who, sync, status};
