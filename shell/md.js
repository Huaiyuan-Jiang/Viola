// AI 答复里常见的 Markdown 记号，在对话气泡里显示成样子，不把记号本身露给用户（项目对话和「AI 之间的对话」窗口共用）。
// 只建元素、只用 textContent 写字，不拼 HTML、不生成按钮，答复里的内容变不成能执行的东西。http、https 的 [字](网址) 在有 creator.openLink 的窗口里能点（见下面 webLink），点了由主进程交系统浏览器开。
// 做了的：**粗体**、__粗体__、*斜体*、_斜体_、~~删除线~~、`行内代码`、``` 代码块 ```、# 标题、- * + 开头的列表（显示成「•」）、> 引用、单独一行的 --- 分隔线、[字](网址) 显示成「字（网址）」。
// 简单表格（有竖线的一行，下一行是 |---|---| 分隔行）画成表，宽的表在气泡里自己横着滚；格子里照常画行内记号，反引号里的竖线和 \| 不切。
// 没做的：图片、HTML 标签、脚注、任务框、数字列表（「1. 」原样就看得懂）、跨行的强调、引用里套列表，这些原样显示。
// 为了不弄坏正常文字：下划线前后挨着字（中英文、数字）、点或反斜杠的不算（a_b_c.mp4、镜头_01_A.mov、__init__.py 原样，所以「这是__重点__」也不加粗，模型加粗多用 **）；网址里带括号的链接原样；单个星号前后挨着英文数字的不算（a*b*c 原样），夹着的字以标点或空格开头结尾的也不算（*.txt、*.md 原样）；
// 记号紧挨斜杠的不算（media/**/*.mp4 原样）；@「路径」整个先拿出来，里面的星号、下划线不参与，原样交给 leaf 画成引用。行内代码和代码块里的字原样显示。
(function (root) {
  'use strict';
  var REF = /@「[^」\n]{1,400}」/g;
  var MAX_SPAN = 3000;
  var ALNUM = /[A-Za-z0-9]/, WORD = /[\p{L}\p{N}]/u, SPACE = /\s/, PUNCT = /[\s!-\/:-@\[-`{-~、。，．：；？！…·「」『』（）《》〈〉【】“”‘’—–-]/;
  function render(doc, text, leaf) {
    leaf = leaf || function (t) { return doc.createTextNode(t); };
    var refs = [];
    // 引用先换成占位（私用区的字，正常文字里不会有），画字时再换回去。名字里带」的引用（「片段」第一段.mp4）照文件栏认的整段拿出来（files-panel.js 的 refsIn），
    // 不在第一个 」 就断开；没有文件栏的窗口（AI 之间的对话）照旧到第一个 」
    var src = String(text).replace(/[\uE000\uE001]/g, ''), cut = root.FilesPanel && typeof root.FilesPanel.refsIn === 'function' ? root.FilesPanel.refsIn(src) : null;
    if (Array.isArray(cut)) { var kept = '', from = 0; cut.forEach(function (r) { refs.push(src.slice(r.at, r.end)); kept += src.slice(from, r.at) + '\uE000' + (refs.length - 1) + '\uE001'; from = r.end; }); src = kept + src.slice(from); }
    else src = src.replace(REF, function (m) { refs.push(m); return '\uE000' + (refs.length - 1) + '\uE001'; });
    function restore(t) { return t.replace(/\uE000(\d+)\uE001/g, function (_, i) { return refs[+i]; }); }
    function el(tag, cls) { var n = doc.createElement(tag); if (cls) n.className = cls; return n; }
    function text_(t) { return leaf(restore(t)); }

    // 行内：在 s 里从左往右找最早能配上的一对记号
    function inline(s, out) {
      var i = 0, plain = '';
      function flush() { if (plain) { out.append(text_(plain)); plain = ''; } }
      while (i < s.length) {
        var c = s[i], hit = null;
        if (c === '`') hit = code(s, i);
        else if (c === '*' || c === '_' || c === '~') hit = emph(s, i);
        else if (c === '[') hit = link(s, i);
        if (hit) { flush(); out.append(hit.node); i = hit.end; }
        else if (c === '`') { var r = i; while (s[r] === '`') r++; plain += s.slice(i, r); i = r; }   // 配不上的一串反引号整串原样，不拆开再配
        else { plain += c; i++; }
      }
      flush();
      return out;
    }
    function code(s, i) {
      var n = 1; while (s[i + n] === '`') n++;
      // 结尾必须是一串一样长的反引号（一个配一个，三个配三个），长短不同的一串整串跳过
      for (var j = i + n; j < s.length; ) {
        if (s[j] === '\n') return null;   // 行内代码不跨行，免得隔几行的两个散落反引号把中间整段变成代码
        if (s[j] !== '`') { j++; continue; }
        var m = j; while (s[m] === '`') m++;
        if (m - j === n) break;
        j = m;
      }
      if (j >= s.length || j === i + n) return null;
      var inner = s.slice(i + n, j); if (/^ .*\S.* $/.test(inner)) inner = inner.slice(1, -1);
      var node = el('code', 'md-c'); node.textContent = restore(inner); node.md = restore(s.slice(i, j + n)); return {node: node, end: j + n};
    }
    function emph(s, i) {
      var c = s[i], two = s[i + 1] === c, n = two ? 2 : 1;
      if (c === '~' && !two) return null;
      var mark = s.substr(i, n), prev = s[i - 1] || '', next = s[i + n] || '';
      if (!next || SPACE.test(next) || next === '/' || prev === '/' || prev === c) return null;
      if (c === '_' ? WORD.test(prev) : !two && ALNUM.test(prev)) return null;   // a_b、镜头_01、a*b 不算开头
      if (c === '_' && (prev === '.' || prev === '\\')) return null;
      for (var j = s.indexOf(mark, i + n); j >= 0; j = s.indexOf(mark, j + 1)) {
        if (j - i > MAX_SPAN) return null;   // 一对记号隔得太远不当一对：一大段里满是配不上的星号时，每个都往后找到底，整段要算十几秒（页面卡住）
        var before = s[j - 1], after = s[j + n] || '';
        if (j === i + n || SPACE.test(before) || before === '/' || after === '/' || after === c || before === c && !two) continue;
        if (c === '_' ? WORD.test(after) : !two && ALNUM.test(after)) continue;   // a_b_c、镜头_01_ 的第二个下划线不算结尾
        if (c === '_' && (after === '.' || after === '\\')) continue;     // __init__.py 原样
        var inner = s.slice(i + n, j);
        if (inner.indexOf('\n') >= 0) return null;
        if (!two && c === '*' && (PUNCT.test(inner[0]) || PUNCT.test(inner[inner.length - 1]))) continue;   // *.txt、*.md 不算
        var node = el(c === '~' ? 's' : two ? 'strong' : 'em', 'md-e'); node.md = mark;   // 记下用的是哪种记号（测试拿它拼回原文）
        inline(inner, node); return {node: node, end: j + n};
      }
      return null;
    }
    function link(s, i) {
      var m = /^\[([^\]\n]{1,200})\]\(([^()\s]{1,400})\)/.exec(s.slice(i));
      if (!m) return null;
      var node = el('span', 'md-a'); node.md = restore(m[0]); inline(m[1], node);
      var url = el('span', 'md-u'); url.textContent = '（' + restore(m[2]) + '）'; node.append(url);
      var href = s[i - 1] === '!' ? null : webLink(restore(m[2]));   // ![图](网址) 是图：不去取，也不当链接点
      if (href && opener() && node.setAttribute) {   // plain() 用的小替身没有属性，也不需要能点
        node.className = 'md-a md-go'; node.setAttribute('data-href', href); node.setAttribute('role', 'link'); node.setAttribute('tabindex', '0'); node.title = href; }
      return {node: node, end: i + m[0].length};
    }

    // 成块的：代码块、标题、列表、引用、分隔线；其余照原样一行一行，空行留着
    var lines = src.split('\n'), frag = doc.createDocumentFragment(), para = [];
    var SEP = /^ *(?:\| *)?:?-{3,}:? *(\| *:?-{3,}:? *)+(?:\| *)?$|^ *\| *:?-{3,}:? *\| *$/;   // 两串空格不挨着写（原来的「 *\|? *」）：一行十万个空格原来要算好几秒
    // 一行切成格子：反引号里的竖线和「\|」不切；两头的竖线不算一格
    function cells(row) {
      var out = [], cur = '', code = false, t = row.trim();
      if (t[0] === '|') t = t.slice(1);
      if (t[t.length - 1] === '|' && t[t.length - 2] !== '\\') t = t.slice(0, -1);
      for (var i = 0; i < t.length; i++) {
        var c = t[i];
        if (c === '`') code = !code;
        if (c === '|' && !code && t[i - 1] !== '\\') { out.push(cur.trim()); cur = ''; } else cur += c;
      }
      out.push(cur.trim()); return out;
    }
    function flushPara() {
      while (para.length && !para[para.length - 1].trim()) para.pop();
      while (para.length && !para[0].trim()) para.shift();
      if (para.length) { var p = el('div', 'md-p'); inline(para.join('\n'), p); frag.append(p); }
      para = [];
    }
    for (var k = 0; k < lines.length; k++) {
      var line = lines[k], m;
      if ((m = /^ {0,3}(```+|~~~+)\s*([\w+#.-]*)\s*$/.exec(line))) {
        var fence = m[1], body = [], end = k + 1;
        while (end < lines.length && lines[end].trim().indexOf(fence) !== 0) body.push(lines[end++]);
        if (end < lines.length) { flushPara(); var pre = el('pre', 'md-pre'), cd = el('code'); cd.textContent = restore(body.join('\n')); pre.append(cd); frag.append(pre); k = end; continue; }
      }
      // 表格：有竖线的一行，下一行是「|---|---|」这样的分隔行，才算；之后连着的有竖线的行都是表里的行。格子里照常画行内记号。
      if (line.indexOf('|') >= 0 && k + 1 < lines.length && SEP.test(lines[k + 1]) && cells(line).length >= 2) {
        flushPara(); var wrap = el('div', 'md-tw'), table = el('table', 'md-t'), row = el('tr');
        cells(line).forEach(function (c) { row.append(inline(c, el('th'))); }); table.append(row);
        for (k += 2; k < lines.length && lines[k].indexOf('|') >= 0 && lines[k].trim(); k++) {
          row = el('tr'); cells(lines[k]).forEach(function (c) { row.append(inline(c, el('td'))); }); table.append(row);
        }
        k--; wrap.append(table); frag.append(wrap); continue;
      }
      if ((m = /^ {0,3}(#{1,6}) +(.+?)(?: +#+)? *$/.exec(line))) { flushPara(); frag.append(inline(m[2], el('div', 'md-h md-h' + m[1].length))); continue; }
      if (/^ {0,3}([-*_])( *\1){2,} *$/.test(line)) { flushPara(); frag.append(el('hr', 'md-hr')); continue; }
      if ((m = /^( *)[-*+] +(\S.*)$/.exec(line))) {
        flushPara(); var li = el('div', 'md-li'); li.style.paddingLeft = (1.2 + Math.min(m[1].length, 8) / 2 * 1.2) + 'em';
        var dot = el('span', 'md-dot'); dot.textContent = '•'; li.append(dot); inline(m[2], li); frag.append(li); continue;
      }
      if ((m = /^ {0,3}> ?(.*)$/.exec(line))) { flushPara(); frag.append(inline(m[1], el('div', 'md-q'))); continue; }
      para.push(line);
    }
    flushPara();
    return frag;
  }
  // 能点的链接：只认 http、https 的网址（不带用户名密码），画出来的字后面照旧写着真网址，点了交给主进程（creator.openLink，open-link.cjs 再查一遍、交系统浏览器开）。
  // 没有 openLink 的窗口（AI 之间的对话、测试）照旧只是字。javascript:、file:、data: 这些永远只是字。
  function webLink(raw) { var s = String(raw || '').trim(); return /^https?:\/\/[^\s\/@?#]+(?:[\/?#][^\s]*)?$/i.test(s) && s.length <= 2048 ? s : null; }
  function opener() { return root.creator && typeof root.creator.openLink === 'function' ? root.creator.openLink : null; }
  // 整个页面只挂一次：点或回车到 md.js 画的链接上才管，别的元素（软件自己的按钮）不碰
  if (root.document && root.document.addEventListener && !root.__creatorMdLinks) {
    root.__creatorMdLinks = true;
    var go = function (e) {
      var t = e.target && e.target.closest ? e.target.closest('.md-go[data-href]') : null, open = opener();
      if (!t || !open || e.type === 'keydown' && e.key !== 'Enter') return;
      e.preventDefault(); e.stopPropagation();
      var warn = function (text) { if (root.errorNote) root.errorNote(Error(text)); else t.title = text; };
      Promise.resolve().then(function () { return open(t.getAttribute('data-href')); }).then(function (r) {
        if (r && r.ok === false) warn('这个网址不能从软件里打开。');
      }, function () { warn('打不开系统浏览器，请检查默认浏览器设置。'); });
    };
    root.document.addEventListener('click', go, true); root.document.addEventListener('keydown', go, true);
  }
  // 只要画出来以后的字（引用一句话时用，不露记号）：用一个不碰页面的小替身画一遍，成块的之间空一格
  function plain(text) {
    function node(tag) { return {tag: tag, kids: [], className: '', style: {}, append: function () { for (var i = 0; i < arguments.length; i++) { var k = arguments[i]; if (k.tag === '#frag') this.kids.push.apply(this.kids, k.kids); else this.kids.push(k); } },
      set textContent(v) { this.kids = [{tag: '#text', text: String(v)}]; } }; }
    var mini = {createElement: node, createTextNode: function (t) { return {tag: '#text', text: t}; }, createDocumentFragment: function () { return node('#frag'); }};
    function txt(n) { return n.tag === '#text' ? n.text : n.kids.map(txt).join('') + (/^(div|pre|tr|th|td)$/.test(n.tag) ? ' ' : ''); }
    return txt(render(mini, text)).replace(/ +$/, '');
  }
  var api = {
    render: render, plain: plain,
    renderWithUi4a: function (doc, text, options) {
      if (!root.Ui4aClient) return render(doc, text, options.textWithRefs);
      return root.Ui4aClient.renderMarkdownWithUi4a(doc, text, {
        ...options, renderMarkdown: function (part) { return render(doc, part, options.textWithRefs); }
      });
    }
  };
  root.CreatorMd = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
