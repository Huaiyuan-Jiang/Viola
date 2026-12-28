/* 对话里 AI 写到的文件路径，认成项目里能点开的文件（纯函数，不碰磁盘；主进程 preview.cjs 拿真的磁盘核对，测试拿假的）。
   AI 平常写路径的样子：相对的（出片/粗剪_v2.mp4）、绝对的（盘符开头）、代码样式（`素材/镜头 01.mov`）、Markdown 链接（[看这个](出片/a.mp4)）、
   紧贴着中文写（已保存为出片/粗剪_v2.mp4，请查看）、带空格和括号（素材/镜头 (1).mov）。
   做法：先找「.扩展名」结尾的地方（扩展名以字母开头，1 到 8 个字母数字），往前看出几种可能的开头，每一种拼成一个候选，
   交给 env 核对，取最长的、项目里真有的那个文件。不存在的、项目外的、隐藏目录里的都不算，所以「Node.js」「e.g.」这类普通的字不会被认成文件。
   项目外的路径（盘符开头但不在项目文件夹里、带 ..、~/ 开头）只标出来是项目外的，不去碰磁盘。
   env：top(名字) 项目文件夹最上一层有没有这个名字；file(相对路径) 是项目里的文件就给按真实大小写写的相对路径，不是给 null；
        abs(绝对路径) 在项目里给 {rel}，不在给 {outside:true}；hints 这一句话所在那件活改过的文件（相对路径），只写了文件名的从这里找唯一一个。 */
(function (root) {
  'use strict';
  var EXT = /\.[A-Za-z][A-Za-z0-9]{0,7}(?![A-Za-z0-9\\/])/g;   // 后面紧跟斜杠的是文件夹名（john.smith\、client.co/、.work\），不是扩展名
  // 接在扩展名后面的纯数字分卷（成片.mp4.001、素材.7z.002）：只跟在字母开头的扩展名后面才算，单独的「1.5」「v2.0」不算
  var NUM = /\.\d{1,3}(?![A-Za-z0-9])/y;
  // 往前看时碰到就停：这些字不会出现在一段话里写的路径中间（Windows 不许的、成对的引号书名号、换行、@、全角冒号）
  var HARD = '<>"|?*`「」『』“”‘’《》\t\r\n\f\v：\u0000';
  // 软的：往前看照样走过去，但它后面可以是路径的开头（空格、标点、括号）
  var SOFT = ',，。；;！!？、()（）[]【】=\'+';
  var SPACE = /[ \u00a0\u3000]/;
  var CJK = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]/;
  var SEP = /[\\/]/;
  var MAX_BACK = 300, MAX_GAPS = 6, MAX_GROUPS = 1000, BREAK = /[，。；;！!？、,]/;
  // 网络共享路径的开头：两个斜杠、主机名（字母数字开头）、一个斜杠（JSON 里转义成两个反斜杠的普通路径，后面的斜杠也是两个，不算）
  // 苹果上没有盘符，绝对路径从用户文件夹、外接硬盘这些位置开头，只在苹果上认
  var POSIX = root.CreatorMac || typeof process !== 'undefined' && process.platform === 'darwin' ? /^\/(?:Users|Volumes|private|tmp|var|Applications|Library|opt|usr)\// : null;
  var UNC = /^[\\/]{2}[A-Za-z0-9][\w.$-]*[\\/](?![\\/])/;
  var WEB = /\b[A-Za-z][A-Za-z0-9+.\-]{1,15}:\/\/[^\s<>"「」，。；！？、）】]+|\bwww\.[^\s<>"「」，。；！？、）】]+/gi, REF = /@「(?:「[^「」\n]*」|[^「」\n]){1,400}」/g;

  // 不看的地方：网址（file:// 除外）和 @「…」（那是软件自己画的小块）
  function blocked(text) {
    var out = [], m;
    WEB.lastIndex = 0; while ((m = WEB.exec(text))) { if (!/^file:\/\//i.test(m[0])) out.push([m.index, m.index + m[0].length]); }
    REF.lastIndex = 0; while ((m = REF.exec(text))) out.push([m.index, m.index + m[0].length]);
    return out;
  }
  function inside(ranges, i) { for (var k = 0; k < ranges.length; k++) if (i >= ranges[k][0] && i < ranges[k][1]) return true; return false; }

  // 一处「.扩展名」往前能走到哪、哪几个位置可以是开头。连着的几个扩展名（a.tar.gz、a.mp4.json）算一处，先试最长的结尾。
  function spots(text) {
    text = String(text || '');
    var skip = blocked(text), anchors = [], m;
    EXT.lastIndex = 0;
    while ((m = EXT.exec(text))) {
      if (inside(skip, m.index)) continue;
      var end = m.index + m[0].length; NUM.lastIndex = end; while (NUM.exec(text)) end = NUM.lastIndex;
      anchors.push({dot: m.index, end: end});
    }
    var groups = [];
    for (var a = 0; a < anchors.length && groups.length < MAX_GROUPS; a++) {
      var g = groups[groups.length - 1];
      if (g && g.ends[g.ends.length - 1] === anchors[a].dot) g.ends.push(anchors[a].end);
      else groups.push({dot: anchors[a].dot, ends: [anchors[a].end]});
    }
    return groups.map(function (g) { var r = back(text, g.dot, skip); r.ends = g.ends.slice().reverse().slice(0, 1); return r; });
  }
  function edge(b) { return !b || SPACE.test(b) || SOFT.indexOf(b) >= 0 || HARD.indexOf(b) >= 0 || CJK.test(b); }
  function back(text, dot, skip) {
    // 往前走：空格最多跨 MAX_GAPS 处（一段话里不带引号的路径，空格再多就分不清从哪开头了），过了这些处只再找盘符：
    // 盘符开头的绝对路径常常整段都有空格（项目文件夹在「我的 项目」这种地方），也要整段认出来。
    // 网络共享路径（\\主机\共享、//主机/共享、file://主机/…）和 file:/// 后面不跟盘符的，也当成绝对路径的开头：整段交给 abs 判，在项目外就是项目外，后半截不截出来去对项目里的名字。
    var i = dot - 1, gaps = 0, drive = -1, outside = false, gapStop = -1;
    for (; i >= 0 && dot - i <= MAX_BACK; i--) {
      var c = text[i];
      if (inside(skip, i) || HARD.indexOf(c) >= 0) break;
      if (c === ':') {   // 只有盘符那一个冒号能在路径里：前面一个字母（再前面不是字母数字），后面是斜杠
        if (i >= 1 && /[A-Za-z]/.test(text[i - 1]) && (i < 2 || !/[A-Za-z0-9]/.test(text[i - 2])) && SEP.test(text[i + 1] || '')) drive = i - 1;
        else if (/file$/i.test(text.slice(Math.max(0, i - 4), i)) && !/[A-Za-z0-9]/.test(text[i - 5] || '') && text.slice(i + 1, i + 3) === '//') drive = i - 4;   // file://主机/…、file:///根目录/…
        break;
      }
      if (POSIX && c === '/' && edge(text[i - 1]) && POSIX.test(text.slice(i, i + 16))) { drive = i; break; }
      if (SEP.test(c) && SEP.test(text[i - 1] || '') && edge(text[i - 2]) && UNC.test(text.slice(i - 1, i + 300))) { drive = i - 1; break; }   // \\主机\共享
      if (c === '~' && SEP.test(text[i + 1] || '') && (i === 0 || SPACE.test(text[i - 1]) || SOFT.indexOf(text[i - 1]) >= 0 || HARD.indexOf(text[i - 1]) >= 0)) { if (gapStop < 0) outside = true; break; }   // ~/ 是用户目录
      if (SPACE.test(c)) { if (i + 1 < dot && SPACE.test(text[i + 1])) continue; if (++gaps > MAX_GAPS && gapStop < 0) gapStop = i + 1; }
    }
    var start = gapStop >= 0 ? gapStop : i + 1, starts = [], abs = -1;
    if (outside) return {start: i, abs: -1, starts: [], outside: true};
    if (drive >= 0) {
      abs = drive;
      var f = /file:\/{2,3}$/i.exec(text.slice(Math.max(0, drive - 8), drive));
      if (f) abs = drive - f[0].length;
    }
    // 不是盘符开头的读法：从这些位置开头（空格、标点后面，中文和别的字交界处）；盘符那段读不通时（比如盘符其实在前一句话里）也试这些。
    // 邮箱（someone@出片.mp4）的 @ 后面到下一个空格、标点之间不开头：整串照样试，不把 @ 后面那截认成项目里的文件
    for (var p = start, mail = false; p < dot; p++) {
      var ch = text[p], prev = p > start ? text[p - 1] : '';
      if (prev === '@' && p - 2 >= start && /[A-Za-z0-9._%+\-]/.test(text[p - 2])) mail = true;
      else if (SPACE.test(prev) || SOFT.indexOf(prev) >= 0) mail = false;
      if (SPACE.test(ch) || SEP.test(ch) || ch === ':') continue;   // 不从空格、斜杠开头，也不从斜杠后面截一半
      if (p === start) { starts.push(p); continue; }
      if (mail || SEP.test(prev) || prev === ':') continue;
      if (SPACE.test(prev) || SOFT.indexOf(prev) >= 0) { starts.push(p); continue; }
      if (CJK.test(ch) || CJK.test(prev)) starts.push(p);
    }
    return {start: abs >= 0 ? abs : start, abs: abs, starts: starts};
  }

  // 一个候选写法的几种读法：原样、去掉 file://（file://主机/ 变成 //主机/，file:///根目录 变成 /根目录）、去掉 ./、把 %20 这类解开。
  // 写成 file:// 网址的只按网址解开读（%20 就是空格）；别的先原样（100%.png 这种名字里真有百分号的），再解开
  function variants(c) {
    var url = /^file:/i.test(c), v = c.replace(/^file:\/{2,3}(?=[A-Za-z]:[\\/])/i, '').replace(/^file:\/\/(?=[^\/])/i, '//').replace(/^file:\/\//i, '');
    while (/^\.[\\/]/.test(v)) v = v.slice(2);
    var out = [v];
    if (/%[0-9A-Fa-f]{2}/.test(v)) { try { var d = decodeURIComponent(v); if (d !== v) { if (url) out = [d]; else out.push(d); } } catch (e) {} }
    return out;
  }
  function isAbs(v) { return /^[A-Za-z]:[\\/]/.test(v) || /^[\\/]{2}[^\\/]/.test(v) || /^\/[^\/]/.test(v); }

  // 一个读法核对一次：{rel} 是项目里的文件，{outside:true} 在项目外，null 不是（不存在、隐藏目录、只是普通的字）
  // 这件活改过的文件按文件名（小写）分好：只写了文件名的候选只跟同名的几条比，不把几百条改动记录一条条过
  function hintIndex(hints) {
    var by = Object.create(null);
    for (var k = 0; k < hints.length; k++) { var hl = String(hints[k] || '').toLowerCase(), n = hl.slice(hl.lastIndexOf('/') + 1); if (n) (by[n] = by[n] || []).push(hl); }
    return by;
  }
  function check(v, env, hints, base) {
    if (isAbs(v)) { var a = env.abs(v); if (!a) return null; if (a.outside) return {outside: true}; var real = a.rel && env.file(a.rel); return real ? {rel: real} : null; }
    var segs = v.split(/[\\/]+/).filter(function (x) { return x && x !== '.'; });
    if (!segs.length) return null;
    if (segs.some(function (x) { return x !== '..' && x[0] === '.'; })) return null;   // 隐藏目录（.creator 这类）不打开
    // 写在项目里某个文件里的路径（Markdown 文稿里的图和链接）：只从那个文件所在的文件夹（base）算起，.. 退一层，退出项目就是项目外。
    // 那里没有就是没有，不再到项目根目录找同名的（文稿引用的图搬走了，不显示成另一张同名图）
    if (base) {
      var st = base.split('/'), up = false;
      for (var i = 0; i < segs.length; i++) { if (segs[i] !== '..') { st.push(segs[i]); continue; } up = true; if (!st.length) return {outside: true}; st.pop(); }
      if (!st.length || !(up || env.top(segs[0], base))) return null;
      var b = env.file(st.join('/')); return b ? {rel: b} : null;
    }
    if (segs.some(function (x) { return x === '..'; })) return {outside: true};
    var rel = segs.join('/');
    if (env.top(segs[0])) { var got = env.file(rel); if (got) return {rel: got}; }
    // 只写了文件名、或者从中间一层写起：这件活改过的文件里只有一个对得上，就是它
    var low = rel.toLowerCase(), same = hints[low.slice(low.lastIndexOf('/') + 1)] || [], hits = new Set();
    for (var k = 0; k < same.length; k++) { var hl = same[k]; if (hl === low || hl.slice(-low.length - 1) === '/' + low) hits.add(hl); }
    if (hits.size === 1) { var f = env.file(Array.from(hits)[0]); if (f) return {rel: f}; }
    return null;
  }

  // 一段话里认出来的文件：[{s, e, rel}]（s、e 是在这段话里的位置）；项目外的给 {s, e, outside:true}。前后两处不重叠，各取最长的。
  function find(text, env, opts) {
    text = String(text || ''); var hints = hintIndex(opts && Array.isArray(opts.hints) ? opts.hints.slice(0, 500) : []), base = opts && typeof opts.base === 'string' ? opts.base.replace(/^\/+|\/+$/g, '') : '';
    var out = [], floor = 0, memo = {};
    var look = function (v) { if (!Object.prototype.hasOwnProperty.call(memo, v)) memo[v] = check(v, env, hints, base); return memo[v]; };
    spots(text).forEach(function (sp) {
      if (sp.outside) { if (sp.start >= floor) { out.push({s: sp.start, e: sp.ends[0], outside: true}); floor = sp.ends[0]; } return; }
      var j, k, e, vs, r, absOut = null, absTried = false;
      // 盘符开头的读法先试：在项目里就是它。读不通（项目外、或者项目里没有这个文件）时，短的读法只认和盘符之间隔着一个标点的
      // （「我放在 X:\a 了，出片/a.mp4 也好了」），不从这段绝对路径中间截一截去对项目里的名字（项目外的「…\旧出片\a.mp4」不会认成项目里的「出片/a.mp4」）
      if (sp.abs >= 0 && sp.abs >= floor) {
        absTried = true;
        for (j = 0; j < sp.ends.length && !absOut; j++) {
          e = sp.ends[j]; vs = variants(text.slice(sp.abs, e));
          for (k = 0; k < vs.length; k++) {
            r = look(vs[k]);
            if (r && r.rel) { out.push({s: sp.abs, e: e, rel: r.rel}); floor = e; return; }
            if (r && r.outside) { absOut = {s: sp.abs, e: sp.ends[0], outside: true}; break; }
          }
        }
      }   // 同一段绝对路径的前一截（带点的主机名、文件夹名）不再单独认成一处：后面紧跟斜杠的点不是扩展名（EXT）
      for (var i = 0; i < sp.starts.length; i++) {
        var s = sp.starts[i]; if (s < floor) continue;
        if (absTried && !BREAK.test(text.slice(sp.abs, s))) continue;
        for (j = 0; j < sp.ends.length; j++) {
          e = sp.ends[j]; vs = variants(text.slice(s, e));
          for (k = 0; k < vs.length; k++) {
            r = look(vs[k]);
            if (r && r.rel) { out.push({s: s, e: e, rel: r.rel}); floor = e; return; }
            if (r && r.outside) { out.push({s: s, e: e, outside: true}); floor = e; return; }
          }
        }
      }
      if (absOut) { out.push(absOut); floor = absOut.e; }   // 盘符开头、在项目外，后面也没有认出别的：就是项目外的
    });
    return out;
  }
  // 页面先用它挑：一个「.扩展名」都没有的字不用问主进程
  function maybe(text) { EXT.lastIndex = 0; var r = EXT.test(String(text || '')); EXT.lastIndex = 0; return r; }

  var api = {find: find, spots: spots, maybe: maybe, variants: variants};
  root.FileLinks = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
