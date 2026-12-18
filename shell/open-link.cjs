'use strict';
// 对话里成员写的链接（md.js 画成能点的那种）点了以后怎么开：只在主进程这里定，页面说什么都不算数。
// 只开 http、https 的网址，交给系统的默认浏览器开，不在软件自己的窗口里打开；带用户名密码的、指向本机和局域网地址的、太长的一律不开。
// 成员的话和旧项目的历史记录都不可信：javascript:、file:、data:、软件自己的 creator-* 协议这些点了什么都不发生。
const MAX = 2048;
const PRIVATE = [/^localhost$/i, /\.localhost$/i, /^127\./, /^10\./, /^192\.168\./, /^172\.(1[6-9]|2\d|3[01])\./, /^169\.254\./, /^0\./, /^\[?::1?\]?$/, /^\[?f[cd][0-9a-f]{2}:/i, /^\[?fe80:/i];

function safeUrl(raw) {
  if (typeof raw !== 'string') return null;
  const s = raw.trim();
  if (!s || s.length > MAX || /[\s\u0000-\u001f\u007f]/.test(s) || !/^https?:\/\//i.test(s)) return null;
  let u;
  try { u = new URL(s); } catch (e) { return null; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
  if (u.username || u.password || !u.hostname) return null;
  const host = u.hostname.toLowerCase();
  if (PRIVATE.some(re => re.test(host)) || /^\d+$/.test(host)) return null;   // 纯数字的主机名（http://2130706433/）浏览器会当成本机地址
  return u.href;
}

function register({ipcMain, isTrusted, openExternal}) {
  ipcMain.handle('creator:open-link', async (event, raw) => {
    if (isTrusted && !isTrusted(event)) return {ok: false};
    const url = safeUrl(raw);
    if (!url) return {ok: false};
    await openExternal(url);
    return {ok: true};
  });
}

module.exports = {safeUrl, register, MAX};
