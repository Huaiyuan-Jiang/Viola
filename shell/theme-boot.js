// 第一次画之前定下深浅色（ui/base.css 只按 data-theme 取颜色，深色只有一份）：存过的用存的，没存过跟系统。
// 页面自己的 theme()（renderer.js）和 readTheme()（ai-talk.js）之后照常接手；这里不写存储。
(function () { var t = null; try { t = localStorage.getItem('creator-theme'); } catch (e) {}
  if (t !== 'dark' && t !== 'light') t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  document.documentElement.dataset.theme = t; })();
// 配色（ui/palette.js）同样在第一次画之前标好 data-palette；别的窗口在设置里换了配色，这个窗口收到存储变化就跟着换（不用重开）。
// 名单在 ui/palette.js，这里不认名单：认不出的值样式表照默认那套画，palette.js 加载后再换回默认。
(function () { var d = document.documentElement;
  function pal() { var p = null; try { p = localStorage.getItem('creator-palette'); } catch (e) {} d.dataset.palette = /^[a-z][a-z0-9-]{0,31}$/.test(p || '') ? p : 'grade'; }
  pal(); if (window.addEventListener) window.addEventListener('storage', function (e) { if (!e || e.key === null || e.key === 'creator-palette') pal(); }); })();
