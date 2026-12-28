// 主进程交给页面的错：Node 读写磁盘出的错（带 EPERM、EBUSY、ENOENT 这类代号的）原样抛出去时，页面上显示的是英文原文连本机完整路径
// （「EPERM: operation not permitted, open 'C:\…\某人\…'」，路径里有 Windows 账户名）。贴图存不进只读的项目、看片记条写不进被占着的文件、
// 项目文件夹被删了以后拖文件进来，都会这样。这里把 ipcMain.handle 包一层：只换这一种（Node 自己的原文：有错误代号、话以「代号:」开头），
// 换成软件通用的那句，代号和出错的那一步接在记号 \x1e 后面（页面不显示，只进「查看详情」），不带路径。别的错（软件自己说的中文话、停下的 AbortError）照原样。
'use strict';
const SAID = '软件出了问题，这一步没做成：';

function plain(err) {
  if (!err || typeof err !== 'object') return err;
  const code = err.code;
  if (typeof code !== 'string' || !/^E[A-Z0-9_]+$/.test(code)) return err;
  // Node 自己的原文都是「代号: 英文说明, 系统调用 '路径'」开头；路径里常有中文文件夹名，所以不能拿「有没有中文」来认
  if (!String(err.message || '').startsWith(code + ':')) return err;
  const no = require('./mac-allow.cjs').told(err);   // 苹果上用户没允许进「文稿」「桌面」这些地方：说清到哪里打开
  return Error((no || SAID) + '\x1e' + code + (typeof err.syscall === 'string' ? ' ' + err.syscall : ''));
}

// 只包一次；之后再 handle 的频道一样包上（mcp-ipc、settings 这些模块拿到的是同一个 ipcMain）
function wrap(ipcMain) {
  if (!ipcMain || ipcMain.__plainErrors) return ipcMain;
  const handle = ipcMain.handle.bind(ipcMain);
  ipcMain.handle = (channel, fn) => handle(channel, async (...a) => {
    try { return await fn(...a); } catch (err) { throw plain(err); }
  });
  ipcMain.__plainErrors = true;
  return ipcMain;
}

module.exports = {plain, wrap, SAID};
