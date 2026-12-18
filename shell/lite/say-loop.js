// 主页输入框空着时轮播的几句话。
// 按钟算、不按次数数：每句占 SLOT 毫秒，开头像有人在打字一个字一个字出来，打完停着；窗口在后台、定时器被放慢时照样换句，不会停在一句上。
// 任何时候都至少有一个字，不出空的提示。动画少的设置（calm）下整句换。页面和测试都用这一份（tests/lite-say-loop.test.cjs）。
(function (root) {
  'use strict';
  var SLOT = 2400, TYPE = 45;
  function at(list, ms, calm) {
    list = (list || []).filter(function (s) { return typeof s === 'string' && s; });
    if (!list.length) return '';
    ms = Math.max(0, Math.floor(ms || 0));
    var full = Array.from(list[Math.floor(ms / SLOT) % list.length]);
    if (calm) return full.join('');
    return full.slice(0, Math.min(full.length, 1 + Math.floor((ms % SLOT) / TYPE))).join('');
  }
  var api = {at: at, SLOT: SLOT, TYPE: TYPE};
  root.LiteSay = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
