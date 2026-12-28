'use strict';
// 没拖进「应用程序」就直接打开时，先提醒一句（main.cjs 在开窗口以前调，只在苹果上）。两种情形：
// 1. 在 dmg 的窗口里双击：位置是 /Volumes/小薇/…，推出安装包就没了
// 2. 在「下载」里双击：系统把它放到一个只读的临时位置跑（…/AppTranslocation/…），每次的位置都不一样，记下来的路径下一次就失效，所以从这种地方打开时也不改别家 AI 的接入入口
// 装在移动硬盘上也是 /Volumes/…，那里写得进去，不问。
const fs = require('node:fs'), os = require('node:os');

const WORDS = {message: '先把小薇拖进「应用程序」再打开',
  detail: '你现在是从安装包或「下载」里直接打开的，小薇在临时位置运行，有些功能会出问题，下次也可能打不开。请先退出，把小薇拖进「应用程序」，再从那里打开。',
  buttons: ['退出', '先这样用']};

function canWrite(dir) { try { fs.accessSync(dir, fs.constants.W_OK); return true; } catch { return false; } }
// exe：…/小薇.app/Contents/MacOS/小薇
function misplaced(exe, writable = canWrite) {
  if (exe.includes('/AppTranslocation/')) return true;
  const at = /^(\/Volumes\/.*?)\/[^/]+\.app\//.exec(exe);
  return !!at && !writable(at[1]);
}

// 系统放到临时位置跑的，本来在哪：系统把原来那个 .app 挂到临时位置，/sbin/mount 里有一行「原来的位置 on 临时位置 (nullfs, …)」。查不到回空
function mounts() { try { return require('node:child_process').execFileSync('/sbin/mount', {encoding: 'utf8', timeout: 3000, env: {...process.env, LC_ALL: 'en_US.UTF-8'}}); } catch { return ''; } }
function origin(exe, list = mounts()) {
  const id = (/\/AppTranslocation\/([^/]+)\//.exec(exe) || [])[1];
  const line = id && list.split('\n').find(l => l.includes('/AppTranslocation/' + id + ' (')), at = line ? line.search(/ on \/(?:private\/)?var\//) : -1;
  return at > 0 ? line.slice(0, at) : '';
}
// 已经在「应用程序」里了（不是用访达拖进去的，系统照样会放到临时位置跑）：用户没做错什么，不提醒
const installed = (where, home = os.homedir()) => where.startsWith('/Applications/') || where.startsWith(home + '/Applications/');

// 回 true 接着打开，false 用户要退出。这时一个窗口都没有，等他选完再往下走正好，所以用会停住主进程的那一种
function ask({app, dialog, Menu, exe = process.execPath, writable, list}) {
  if (!misplaced(exe, writable) || installed(origin(exe, list))) return true;
  // 正经的菜单要等后面才装，这时屏幕顶上还是英文的 File、Edit：先摆一个只有「小薇」的
  if (Menu) { const {WORDS: W} = require('./mac-window.cjs'); Menu.setApplicationMenu(Menu.buildFromTemplate([{label: '小薇', submenu: [{label: W.quit, role: 'quit'}]}])); }
  try { app.focus({steal: true}); } catch { /* 没到前面也照样弹 */ }
  return dialog.showMessageBoxSync({type: 'info', ...WORDS, defaultId: 0, cancelId: 0}) === 1;
}

module.exports = {misplaced, origin, installed, ask, WORDS};
