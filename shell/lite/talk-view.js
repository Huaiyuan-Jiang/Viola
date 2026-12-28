// 新界面对话里一条话怎么给人看（lite.js 用；node 测试 tests/lite-talk-view.test.cjs 直接载入）。
// 1. Markdown：照旧界面同一个画法（../md.js，只建元素、只写 textContent），画好以后取它的 HTML 交给 lite.js 拼进页面。
//    md.js 不生成别的元素和属性，取出来的 HTML 里成员写的字全是转义过的字：脚本、外部图片、软件自己的按钮（data-act）都变不出来。
// 2. 报错：后台给用户的「没有做成（断了）：…」、旧项目历史里的英文报错原文，换成一句人话 + 能做什么，原文收进「看细节」。
//    这里只认出是哪一种（kind），给人看的字由 lite.js 从 界面文字.js 取。
// 3. 正文里本机的绝对路径只留文件名（旧界面同一个办法：../chat.js 的 localLinks），正文里的台词和文件名保留原字，
//    末尾那段「碰过项目文件夹以外的地方」拆出来（chat.js 的 splitOutside），只读了外面的文件不说，改了才说，路径收起来。
(function (root) {
  'use strict';
  var FAIL = /^\s*没有做成[（(]([^）)\n]{1,12})[）)]\s*[：:]?\s*/;
  var GROUP = {'没做完': 'unfinished', '撞额度': 'quota', '额度用完': 'quota', '被拦': 'blocked', '断了': 'broken'};
  // 旧记录里的两种旧说法只按指纹认（FNV-1a，32 位），字本身不写进软件：OWNER 是旧记录里对用户的旧叫法，TITLE 是带队的旧称号
  var OWNER = 2486622496, TITLE = 2652171380;
  function fnv(s) { var x = 2166136261; for (var i = 0; i < s.length; i++) x = Math.imul(x ^ s.charCodeAt(i), 16777619) >>> 0; return x; }
  var STOPPED = {test: function (s) { s = String(s); return /^(?:你|用户)停掉了/.test(s) || (s.slice(2, 5) === '停掉了' && fnv(s.slice(0, 2)) === OWNER); }};
  function swapTitle(s, who) {   // 正文里的带队旧称号（三个字）换成带队现在的名字
    var out = '', i = 0;
    while (i < s.length) {
      if (i + 3 <= s.length && fnv(s.slice(i, i + 3)) === TITLE) { out += who; i += 3; } else { out += s.charAt(i); i += 1; }
    }
    return out;
  }
  var CJK = /[㐀-鿿]/;
  // 一行是程序的报错原文：整行没有中文，并且有报错的样子（XxxError、Traceback、ENOENT 这类错误码、状态码、调用栈的行、JSON 里的 "type":"error"）
  // 大小写要对上：onerror 这种普通字不算（XxxError 的 E 是大写）
  var RAW = /(?:\b|[a-z])(?:Error|Exception)\b|\bTraceback\b|\bE(?:NOENT|ACCES|PERM|BUSY|CONNRESET|CONNREFUSED|TIMEDOUT|NOTFOUND|AI_AGAIN|PIPE|EXIST|ISDIR|NOTDIR|MFILE)\b|\b[Ss]tatus(?: code)?:? ?[45]\d\d\b|\bHTTP\/?[\d.]* [45]\d\d\b|^\s+at \S.*:\d+(?::\d+)?\)?$|^\s*File ".+", line \d+|"type"\s*:\s*"error"|\bexit(?:ed)? (?:code|with code) -?\d+/;
  var KINDS = [
    ['quota', /撞额度|额度用完|额度不够|余额不足|\b429\b|rate[ _-]?limit|quota|usage limit|insufficient[_ ]?(?:balance|quota|credit)/i],
    ['login', /登录失效|订阅过期|没登录|未登录|重新登录|\b401\b|unauthori[sz]ed|invalid[ _-]?(?:api[ _-]?)?key|incorrect api key|authentication|not logged in|log ?in again/i],
    ['network', /网络|连不上|ENOTFOUND|ECONNRESET|ECONNREFUSED|ETIMEDOUT|EAI_AGAIN|socket hang up|fetch failed|network error|getaddrinfo/i]
  ];

  // 旧项目的历史里留着的内部叫法（core/desk/legacy.py 只改了数据里的席位，正文里提到的照旧）：两边不挨着英文字母数字时才换，lead vocal 这种英文不动
  var LEAD = /(^|[^A-Za-z0-9_])lead(?![A-Za-z0-9_])/g;
  function names(text, viola) {
    var who = viola || 'Viola';
    return swapTitle(String(text), who).replace(LEAD, function (m, pre, at, s) {
      var before = s.slice(0, at + pre.length).replace(/[ \t]+$/, ''), after = s.slice(at + m.length).replace(/^[ \t]+/, '');
      var b = before.slice(-1), a = after.charAt(0);
      if (/[A-Za-z]/.test(b) || /[A-Za-z]/.test(a)) return m;   // 前后是英文单词：是英文里的 lead
      return pre + who;
    });
  }
  function chat() { return root.CreatorChat || null; }
  function localLinks(text) { var c = chat(); return c && c.localLinks ? c.localLinks(text) : String(text); }

  // 正文里成段的报错原文（代码块里的不算，那是成员有意给人看的）：拿出来收进细节
  function pullRaw(text) {
    var keep = [], raw = [], fence = null;
    String(text).split('\n').forEach(function (line) {
      var f = /^ {0,3}(```+|~~~+)/.exec(line);
      if (f) { fence = fence ? (line.trim().indexOf(fence) === 0 ? null : fence) : f[1]; keep.push(line); return; }
      if (!fence && line.trim() && !CJK.test(line) && RAW.test(line)) raw.push(line); else keep.push(line);
    });
    return {text: keep.join('\n').replace(/\n{3,}/g, '\n\n').trim(), raw: raw.join('\n')};
  }
  var NO_AI_WHY = /这台电脑上(?:找不到[^。\n]{1,40}的程序|没装[^。\n]{1,40}|没找到[^。\n]{1,40})|(?:^|[：:]\s*)未安装\s*[^\s。\n]{1,30}|(?:^|[：:，,。\s])没找到这个程序/;
  var NO_AI_NOT = /登录失效|订阅过期|没登录|未登录|还没有登录|还没登录|没有用[^\n。]{0,12}登录|查不到登录|额度用完|撞额度|额度不够|余额不足/;
  function isNoAiReply(text, why) {
    var c = chat();
    if (c && typeof c.noAiReply === 'function') return c.noAiReply(text);
    return NO_AI_WHY.test(why) && !NO_AI_NOT.test(why);
  }
  function kindOf(text, group, opts) {
    var why = String(text).replace(FAIL, '');
    if (STOPPED.test(why)) return 'stopped';
    if (GROUP[group] === 'quota') return 'quota';
    for (var i = 0; i < KINDS.length; i++) if (KINDS[i][1].test(text)) return KINDS[i][0];
    if (GROUP[group] === 'blocked' && !(opts && opts.noAi === false) && isNoAiReply(text, why)) return 'noai';
    return GROUP[group] || 'broken';
  }

  // 一条成员的话 → {main 给人看的正文, raw 收起来的原文, outside 项目外的路径（只在改了外面的文件时有）, err 报错的种类}
  function view(text, opts) {
    var src = String(text == null ? '' : text), viola = opts && opts.viola, c = chat();
    var out = c && c.splitOutside ? c.splitOutside(src) : null, body = out ? out.main : src;
    var outside = out && c.outsideSummary ? c.outsideSummary(out) : '';
    outside = outside ? {summary: outside, list: out.raw.slice(out.intro.length)} : null;
    var f = FAIL.exec(body);
    if (f) return {err: kindOf(body, f[1], opts), detail: src.trim(), main: '', raw: '', outside: null};
    var pulled = pullRaw(body);
    // 整条都是报错原文（旧历史里成员直接甩出来的英文报错）：当报错看；本来就没有字（只交回文件、只剩项目外路径）不是报错
    if (pulled.raw && pulled.text && !CJK.test(pulled.text) && !/^\s*Traceback \(most recent call last\):/.test(body))
      pulled = {text: body, raw: ''};
    if (pulled.raw && (!pulled.text || !CJK.test(pulled.text))) return {err: kindOf(body, '', opts), detail: src.trim(), main: '', raw: '', outside: null};
    return {err: null, main: localLinks(pulled.text), raw: pulled.raw, outside: outside, detail: ''};
  }

  // Markdown 画成 HTML 字串：用 md.js 在一个不进页面的 div 里画，再取出来（同一句话画过就记着，不每秒重画）
  var cache = new Map();
  function md(doc, text) {
    var key = String(text == null ? '' : text);
    if (cache.has(key)) return cache.get(key);
    var box = doc.createElement('div');
    if (root.CreatorMd) box.append(root.CreatorMd.render(doc, key)); else box.textContent = key;
    var html = box.innerHTML;
    if (cache.size > 400) cache.clear();
    cache.set(key, html);
    return html;
  }
  // 卡片标题、交接、进度这种一行的地方：只要画出来以后的字，不露记号
  function flat(text) { return root.CreatorMd && root.CreatorMd.plain ? root.CreatorMd.plain(String(text == null ? '' : text)) : String(text == null ? '' : text); }

  var api = {view: view, md: md, flat: flat, names: names, kindOf: kindOf, pullRaw: pullRaw};
  root.LiteTalk = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
