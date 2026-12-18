/* 头像：一律加载 creator-figure.js（选的那套读不出来时主进程换成自带的小薇；自带的也读不出就只写名字和状态、不画头像，不再退回代码画的小人）。
   creator-agent-card 由它定义，先放进页面的格子在组件加载后自己升级，所以不用等。AI 对话窗口用它，和主窗口同一套。 */
(function () {
  'use strict';
  var api = window.aiTalk || window.creator;
  Promise.resolve(api && api.pack ? api.pack() : null).catch(function () { return null; }).then(function (pack) {
    if (pack) window.CREATOR_FIGURE_PACK = pack;
    document.documentElement.dataset.figures = pack ? 'pack' : pack === false ? 'drawn' : 'none';   // false：自查明说不用头像包，照旧画代码小人（见 main.cjs）
    var s = document.createElement('script'); s.src = pack === false ? 'agent-card.js' : 'creator-figure.js'; document.head.append(s);
  });
})();
