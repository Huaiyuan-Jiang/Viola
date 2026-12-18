// studio 的页面文件。排在 renderer.js 前面：
// studio-guard.js（输入守卫，要先于输入框、草稿和提交的监听装好）在的话当场同步加上；preload 的 creator.studioGuard 是开页面前同步问到的；
// studio.css、studio.js 问主进程到没到（creator:studio-present），到了才加，等页面脚本都跑完（DOMContentLoaded）再加，所以 studio.js 仍在 renderer.js 后面。
// 还没到主线时什么都不加，不留找不到文件的报错（窗口自查会数报错）；index.html 里不写死这两个文件，发布包检查不会把它们当缺文件。
(function (root) {
  'use strict';
  var c = root.creator, doc = root.document;
  if (!c) return;
  if (c.studioGuard === true) doc.write('<script src="studio-guard.js"><\/script>');
  if (typeof c.studioPresent !== 'function') return;
  c.studioPresent().then(function (ok) {
    if (!ok) return;
    var add = function () {
      var css = doc.createElement('link');
      css.rel = 'stylesheet'; css.href = 'studio.css'; doc.head.appendChild(css);
      var js = doc.createElement('script');
      js.src = 'studio.js'; doc.body.appendChild(js);
    };
    if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', add); else add();
  }, function () {});
})(window);
