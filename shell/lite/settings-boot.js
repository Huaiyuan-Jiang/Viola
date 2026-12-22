// 新界面设置框（lite/settings.html）里第一个跑的脚本：旧界面那套设置代码都读 window.creator，框里没有自己的（预加载只进主页面），
// 借外面新界面页面的那一个（同一个窗口、同一个来处，框是新界面自己开的）。外面给的几个回调（关掉、换深浅色、开项目）在 window.LiteHost 上。
// 后面的脚本加载时就会去拿 window.creator（比如 mcp-settings.js），所以这一段要排在它们前面。
(function () {
  'use strict';
  window.__frameErrs = [];   // 框里脚本报的错（自查读）
  window.addEventListener('error', function (e) { if (window.__frameErrs.length < 20) window.__frameErrs.push(String(e && e.message || e)); });
  var up = null;
  try { up = window.parent !== window ? window.parent : null; } catch (e) { up = null; }
  if (!up) return;
  try { if (up.creator) window.creator = up.creator; } catch (e) { /* 拿不到：设置页照它自己的「读不到」说 */ }
  try { window.LiteHost = up.LiteSettings && up.LiteSettings.hooks ? up.LiteSettings.hooks : null; } catch (e) { window.LiteHost = null; }
})();
