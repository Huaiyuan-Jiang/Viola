// 浏览器窗口横条上「谁正在干什么」那一句（bar.js 用）。
// 主进程给 op、网站名、成员称呼，wait 还给要等的字；这里照 op 拼成一句，原样给用户看。
// 对外一律叫「小薇」：主助手（没名字、叫小薇或 Viola）不重复写名字，左边的标已经是「小薇」；别的成员写它的称呼。
(function (root) {
  'use strict';
  var DOING = {open: '打开{s}', back: '返回上一页', look: '看{s}页面', shot: '看{s}页面', scroll: '翻看{s}页面', wait: '等{s}页面出现「{t}」', waitEmpty: '等{s}页面出现新内容',
    type: '{s}上填写内容', upload: '往{s}上传文件', click: '{s}上点按钮', key: '{s}上按键盘'};
  var MAX = 12;   // 要等的字最多露这么多个，多了截掉加「…」，右引号留着
  // 要等的字：去掉首尾空白，换行和连着的空白并成一个空格；超过 MAX 个字截成前 MAX 个加「…」
  function waitText(t) {
    var c = Array.from(String(t == null ? '' : t).replace(/\s+/g, ' ').trim());
    return c.length > MAX ? c.slice(0, MAX).join('') + '…' : c.join('');
  }
  function doing(b) {
    var s = b.site || '', pad = /^[\w.:-]+$/.test(s) ? ' ' + s + ' ' : s;   // 主机名两边空一格，中文网站名不空
    var t = b.op === 'wait' ? waitText(b.text) : '';
    var what = b.op === 'wait' && !t ? DOING.waitEmpty : DOING[b.op] || '用浏览器';
    what = s ? what.replace('{s}', pad) : what.replace('{s}页面', '网页').replace('往{s}', '').replace('{s}上', '').replace('{s}', '网页');   // 还没开网页时不写网站
    what = what.replace('{t}', function () { return t; });
    var who = b.who && !/^(小薇|viola)$/i.test(String(b.who).trim()) ? b.who + (/[\w)]$/.test(b.who) ? ' ' : '') : '';
    return (who + '正在' + what).replace(/\s+$/, '');
  }
  var api = {doing: doing, waitText: waitText, MAX: MAX};
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.BarWords = api;
})(typeof window !== 'undefined' ? window : globalThis);
