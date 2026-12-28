'use strict';
// 苹果和 Windows 不一样的环境，集中在这一处补齐（mac-boot.cjs 最先调；从检出里直接起时 main.cjs 也调，做两遍结果一样）。
// Windows 版由启动器（launcher/打开.cs）把自带的 Python 交给 Electron，苹果的 .app 是系统直接起的，没有那个启动器：
// 1. 用户目录：别处都按 %LOCALAPPDATA%、%APPDATA% 拼路径，这里把两个变量指到用户的「资源库」，那些代码一行不用改。
//    两个分开放：两边都有一个「接入」文件夹，合到一处会混。core/onmac.py 的 folders 是同一个规矩（不经窗口起的命令行用）
// 2. 包里自带的 Python、ffmpeg 排在 PATH 最前，软件起的子进程、干活的 AI 敲的 python 都用它
// 3. 从访达或程序坞打开的程序，拿到的 PATH 只有 /usr/bin:/bin:/usr/sbin:/sbin。用户在终端里能用的程序（claude、codex、node）补在后面：
//    先是常见的几个文件夹，再问一次他的登录 shell。问要等几百毫秒，结果记下来，下次先用记的，后台再问一遍更新
// 4. .app 里不能写东西（签名会坏）：Python 的编译缓存放到用户的「缓存」
// 只改软件自己的进程，不改系统设置。路径一律按 macOS 的写法拼（path.posix），测试在 Windows 上跑也一样
const fs = require('node:fs'), path = require('node:path').posix, os = require('node:os');

const USER_BINS = ['/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin'];
const homeBins = home => ['.local/bin', '.claude/local', '.npm-global/bin', '.bun/bin', '.volta/bin', '.opencode/bin', '.cargo/bin', 'bin'].map(d => path.join(home, d));
const MARK = '__XIAOWEI_PATH__';

function is(file, kind) {
  try { const s = fs.statSync(file); return kind === 'dir' ? s.isDirectory() : s.isFile(); } catch { return false; }
}

// 用户登录 shell 里的 PATH。交互加登录两样都要：Homebrew 写在 .zprofile，nvm 这类写在 .zshrc。读不出来回 []
function parseShellPath(text) {
  const m = String(text || '').split(MARK);
  return m.length >= 3 ? m[1].split(':').map(s => s.trim()).filter(d => d.startsWith('/')) : [];
}
// 三段分开给 printf：记号贴着 $PATH 写，shell 会把后面的下划线也当成变量名，读出来是空的；写成 ${PATH} 有的 shell（fish）不认
function shellArgs(env) {
  const sh = /^\/[\w./-]+$/.test(env.SHELL || '') ? env.SHELL : '/bin/zsh';
  return [sh, ['-ilc', `printf '%s%s%s' '${MARK}' "$PATH" '${MARK}'`], {encoding: 'utf8', timeout: 4000, killSignal: 'SIGKILL', stdio: ['ignore', 'pipe', 'ignore'], env: {...env, TERM: 'dumb'}}];
}
function shellPath(env, cache) {
  const cp = require('node:child_process');
  const save = dirs => { if (dirs.length) try { fs.mkdirSync(path.dirname(cache), {recursive: true}); fs.writeFileSync(cache, JSON.stringify(dirs)); } catch { /* 记不下来下次再问 */ } return dirs; };
  let known = null;
  try { known = JSON.parse(fs.readFileSync(cache, 'utf8')); } catch { /* 第一次 */ }
  if (Array.isArray(known) && known.length && known.every(d => typeof d === 'string')) {
    try { const [sh, args, opt] = shellArgs(env); cp.execFile(sh, args, {...opt, stdio: undefined}, (e, out) => { save(parseShellPath(out)); }).unref(); } catch { /* 下次再问 */ }
    return known;
  }
  try { const [sh, args, opt] = shellArgs(env); return save(parseShellPath(cp.spawnSync(sh, args, opt).stdout)); } catch { return []; }
}

function prepare(env, root, home = os.homedir(), exists = is, ask = shellPath) {
  const support = path.join(home, 'Library', 'Application Support');
  if (!env.APPDATA) env.APPDATA = support;
  if (!env.LOCALAPPDATA) env.LOCALAPPDATA = path.join(support, '小薇', '本机');
  if (!env.LANG && !env.LC_ALL) env.LANG = 'zh_CN.UTF-8';   // 从访达打开时没有，命令行程序会把中文当乱码
  if (!env.PYTHONPYCACHEPREFIX) env.PYTHONPYCACHEPREFIX = path.join(home, 'Library', 'Caches', '小薇', 'pycache');
  const runtime = path.join(root, 'runtime'), python = path.join(runtime, 'python', 'bin', 'python3'), bin = path.join(runtime, 'bin');
  const front = [];
  if ((!env.CREATOR_PYTHON || env.CREATOR_PYTHON === python) && exists(python, 'file')) { env.CREATOR_PYTHON = python; front.push(path.dirname(python)); }
  if (exists(bin, 'dir')) front.push(bin);
  const have = String(env.PATH || '').split(':').filter(Boolean).filter(d => !front.includes(d));
  const asked = env.CREATOR_MAC_PATH_DONE === '1' ? [] : ask(env, path.join(env.LOCALAPPDATA, '小薇', 'path.json'));
  const tail = [...new Set([...asked, ...USER_BINS, ...homeBins(home)])].filter(d => !have.includes(d) && !front.includes(d));
  env.PATH = [...front, ...have, ...tail].join(':');
  env.CREATOR_MAC_PATH_DONE = '1';   // 出片这类子进程继承了 PATH，不再问
  return {python: env.CREATOR_PYTHON || null, path: env.PATH};
}

module.exports = {prepare, parseShellPath, shellArgs, USER_BINS, homeBins, MARK};
