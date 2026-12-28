/* 资源管理器的页面这一头（二）：大窗口。右边栏「文件」那一块地方小，这里盖在项目页上，一层一层点进文件夹，图和视频带小图。
   数据走 creator.files('list')（主进程 files/ops.cjs：只列这一层，点开头的、链接和目录联接都不列），小图走 creator.thumb（和文件栏同一份）。
   点文件在软件里看（preview-ui.js 的预览层盖在这上面），右键是同一份菜单（在资源管理器中显示、复制路径、加到时间线、改名……）。
   换了项目、离开项目页就关；开着时每 3 秒看一眼这一层变没变，变了重画（滚到哪还在哪）。 */
(function (root) {
  'use strict';
  var api = null, opt = {}, layer = null, card = null, crumbs = null, grid = null, info = null, search = null, chips = null, upBtn = null;
  var at = '', atFolder = null, listing = null, kindFilter = 'all', seq = 0, from = null;
  var thumbs = new Map(), wanted = [], pumping = -1, round = 0, seen = null;   // round：换一层就加一，新的一层另起一轮要小图，不等上一层没回来的那一张
  var KINDS = [['all', '全部'], ['dir', '文件夹'], ['video', '视频'], ['image', '图片'], ['audio', '声音'], ['text', '文字']];

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function folder() { return opt.folder ? opt.folder() : null; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).split('\x1e')[0]; }
  function size(n) { return n == null ? '' : n < 1024 ? n + ' B' : n < 1000 * 1024 ? Math.round(n / 1024) + ' KB' : n < 1073741824 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1073741824).toFixed(1) + ' GB'; }
  function when(ms, today, year) {
    if (!ms) return ''; var d = new Date(ms), hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (d.toDateString() === today) return '今天 ' + hm;
    return (d.getFullYear() === year ? '' : d.getFullYear() + '-') + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0') + ' ' + hm;
  }
  // 类型：文件栏那一套（files-panel.js 的 kindOf），它不认、转了能放的（avi、wmv、tif……）按 files/play-ui.js 认
  function kindOf(it) {
    if (it.dir) return 'dir';
    var k = root.FilesPanel && root.FilesPanel.kindOf ? root.FilesPanel.kindOf(it) : 'file';
    if (k === 'file' && root.FilesPlay) k = root.FilesPlay.kindOf(it.name) || 'file';
    return k;
  }
  function icon(kind) { return root.FilesPanel && root.FilesPanel.icon ? root.FilesPanel.icon(kind) : ''; }
  var I = {
    up: '<svg viewBox="0 0 20 20" class="line"><path d="M10 15.5v-11M5.5 9 10 4.5 14.5 9"/></svg>',
    folder: '<svg viewBox="0 0 20 20" class="line"><path d="M2.5 6A1.5 1.5 0 0 1 4 4.5h3.4c.4 0 .78.16 1.06.44L9.9 6.4h6.1A1.5 1.5 0 0 1 17.5 7.9V14a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 14z"/><path d="M2.5 8.5h15"/></svg>',
    close: '<svg viewBox="0 0 20 20" class="line"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>',
    big: '<svg viewBox="0 0 20 20" class="line"><path d="M11.5 3.5h5v5M16.5 3.5l-5.5 5.5M8.5 16.5h-5v-5M3.5 16.5 9 11"/></svg>'
  };
  function btn(label, svg, cls, fn) {
    var b = el('button', 'btn sm ' + (cls || '')); b.type = 'button';
    if (svg) { var s = el('span', 'fx-bi'); s.setAttribute('aria-hidden', 'true'); s.innerHTML = svg; b.append(s); }
    b.append(el('span', 'fx-bl', label)); b.onclick = fn; b.title = label; return b;
  }

  function build() {
    if (layer) return;
    layer = el('div', 'fx hidden'); layer.setAttribute('role', 'dialog'); layer.setAttribute('aria-modal', 'true'); layer.setAttribute('aria-label', '资源管理器');
    card = el('div', 'fx-card'); card.tabIndex = -1;
    var hd = el('div', 'fx-hd'), ic = el('span', 'fx-ic'); ic.setAttribute('aria-hidden', 'true'); ic.innerHTML = icon('dir');
    crumbs = el('nav', 'fx-crumbs'); crumbs.setAttribute('aria-label', '在哪个文件夹');
    upBtn = btn('上一层', I.up, 'subtle', function () { if (at) go(parentOf(at)); });
    var where = '在系统的资源管理器里打开', reveal = btn(root.CreatorMac ? root.CreatorMac.say(where) : where, I.folder, '', function () { var f = folder(); if (!f) return; if (at) api.preview('open', {folder: f, rel: at}).catch(fail); else api.openFolder().catch(fail); });
    reveal.classList.add('fx-reveal');
    var x = btn('关掉', I.close, 'subtle icon fx-x', close); x.title = '关掉（Esc）'; x.setAttribute('aria-label', '关掉');
    hd.append(ic, crumbs, upBtn, reveal, x);
    var tools = el('div', 'fx-tools'); chips = el('div', 'fx-chips'); chips.setAttribute('role', 'group'); chips.setAttribute('aria-label', '只看哪一类');
    KINDS.forEach(function (k) { var c = el('button', 'fx-chip', k[1]); c.type = 'button'; c.dataset.k = k[0]; c.setAttribute('aria-pressed', k[0] === kindFilter ? 'true' : 'false'); c.onclick = function () { kindFilter = k[0]; draw(true); }; chips.append(c); });
    search = el('input', 'fx-search'); search.type = 'search'; search.placeholder = '在这一层里找名字'; search.setAttribute('aria-label', '在这一层里找名字');
    search.addEventListener('input', function () { draw(true); });
    info = el('div', 'fx-info'); info.setAttribute('aria-live', 'polite');
    tools.append(chips, search, info);
    grid = el('div', 'fx-grid'); grid.setAttribute('role', 'list');
    card.append(hd, tools, grid); layer.append(card);
    layer.addEventListener('click', function (e) { if (e.target === layer) close(); });
    layer.addEventListener('keydown', function (e) {
      if (root.PreviewUI && root.PreviewUI.isOpen && root.PreviewUI.isOpen()) return;
      if (e.key === 'Escape') { e.preventDefault(); close(); }
      else if (e.key === 'Backspace' && e.target !== search && at) { e.preventDefault(); go(parentOf(at)); }
    });
    document.body.append(layer);
    var beat = typeof CreatorBeat !== 'undefined' ? function (ms, fn) { return CreatorBeat.every(ms, fn); } : function (ms, fn) { return setInterval(fn, ms); };
    beat(1000, function () { if (isOpen() && (folder() !== atFolder || (opt.visible && !opt.visible()))) close(); });
    beat(3000, function () { if (isOpen() && document.visibilityState !== 'hidden') load(at, true); });
    if (typeof IntersectionObserver === 'function') seen = new IntersectionObserver(function (es) { es.forEach(function (en) { if (en.isIntersecting) { seen.unobserve(en.target); want(en.target); } }); }, {root: grid, rootMargin: '200px'});
  }
  function fail(e) { info.textContent = plain(e); }
  function place() { var t = document.querySelector('.titlebar'); layer.style.top = (t ? Math.round(t.getBoundingClientRect().bottom) : 0) + 'px'; }
  function parentOf(rel) { var i = rel.lastIndexOf('/'); return i < 0 ? '' : rel.slice(0, i); }
  function isOpen() { return !!layer && !layer.classList.contains('hidden'); }

  function open(rel) {
    var f = folder(); if (!api || !f) return; build();
    if (!isOpen()) from = document.activeElement;
    if (atFolder !== f) { thumbs = new Map(); at = ''; }
    atFolder = f; place(); layer.classList.remove('hidden'); card.focus({preventScroll: true});
    go(typeof rel === 'string' ? rel : at);
  }
  function close() {
    if (!isOpen()) return; seq++; layer.classList.add('hidden'); if (seen) seen.disconnect(); grid.replaceChildren(); listing = null; wanted = [];
    if (from && from.isConnected && from.focus) from.focus(); from = null;
  }
  function go(rel) { round++; at = rel || ''; search.value = ''; listing = null; grid.scrollTop = 0; drawCrumbs(); load(at, false); }
  function drawCrumbs() {
    crumbs.replaceChildren(); var parts = at ? at.split('/') : [], name = String(atFolder || '').split(/[\\/]/).filter(Boolean).pop() || '项目';
    var add = function (label, rel, last) {
      var b = el('button', 'fx-crumb' + (last ? ' cur' : ''), label); b.type = 'button'; if (last) b.setAttribute('aria-current', 'location');
      b.onclick = function () { if (!last) go(rel); }; crumbs.append(b);
      if (!last) { var s = el('span', 'fx-sep', '›'); s.setAttribute('aria-hidden', 'true'); crumbs.append(s); }
    };
    add(name, '', !parts.length); parts.forEach(function (p, i) { add(p, parts.slice(0, i + 1).join('/'), i === parts.length - 1); });
    upBtn.disabled = !at;
  }
  async function load(rel, quiet) {
    var f = folder(), r;
    if (quiet && load.reading && load.reading.seq === seq && load.reading.folder === f && load.reading.rel === rel) return;
    var mine = ++seq; load.reading = {seq: mine, folder: f, rel: rel};
    if (!quiet) { if (seen) seen.disconnect(); grid.replaceChildren(); info.textContent = '正在读…'; }
    try { r = await api.files('list', {folder: f, rel: rel}); }
    catch (e) {
      if (mine !== seq || !isOpen()) return;
      if (quiet) return;   // 隔一会儿看一眼时读不了（正在被改名、挪走）：等下一次
      if (rel) { info.textContent = plain(e); return go(parentOf(rel)); }
      grid.replaceChildren(); info.textContent = plain(e); return;
    }
    finally { if (mine === seq) load.reading = null; }
    if (mine !== seq || !isOpen() || folder() !== f || rel !== at) return;
    var sig = r.items.map(function (it) { return it.name + '|' + it.size + '|' + it.mtime; }).join('\n') + '|' + r.more + '|' + r.links;
    if (quiet && listing && listing.sig === sig) return;
    listing = {items: r.items, more: r.more, links: r.links, sig: sig};
    draw(false);
  }
  function draw(reset) {
    if (!listing) return;
    var q = search.value.trim().toLowerCase(), top = grid.scrollTop;
    chips.querySelectorAll('.fx-chip').forEach(function (c) { c.setAttribute('aria-pressed', c.dataset.k === kindFilter ? 'true' : 'false'); });
    // 只复用本次目录读取中仍显示的格子。换目录、文件变化或跨天时重新生成。
    var now = new Date(), today = now.toDateString(), year = now.getFullYear();
    var old = listing.today === today ? listing.tiles : null, tiles = new Map(), list = [];
    var icons = new Map(), times = new Map();
    listing.items.forEach(function (it) {
      if (q && it.name.toLowerCase().indexOf(q) < 0) return;
      var t = old && old.get(it), kind = t ? t.dataset.kind : kindOf(it);
      if (kindFilter !== 'all' && kind !== kindFilter) return;
      if (!t) {
        if (!it.dir && !times.has(it.mtime)) times.set(it.mtime, when(it.mtime, today, year));
        t = tile(it, kind, times.get(it.mtime), icons);
      }
      tiles.set(it, t);
      list.push(t);
    });
    // 同一份列表的顺序固定，留下的格子数相同且全部已存在时不必重新挂载。
    if (!old || !list.length || old.size !== list.length || list.some(function (t, i) { return grid.children[i] !== t; })) {
      if (seen) seen.disconnect();
      wanted = [];
      grid.replaceChildren(...list);
      list.forEach(function (t) {
        if (!t._it || t.querySelector('img')) return;
        if (seen) seen.observe(t); else want(t);
      });
    }
    listing.today = today;
    listing.tiles = tiles;
    var words = [];
    words.push(list.length === listing.items.length ? listing.items.length + ' 项' : '显示 ' + list.length + ' 项，共 ' + listing.items.length + ' 项');
    if (listing.more) words.push('这一层东西太多，只列了前 ' + listing.items.length + ' 项，还有 ' + listing.more + ' 项没列');
    if (listing.links) words.push('有 ' + listing.links + ' 个链接指着别处，软件不跟进去，没列出来');
    info.textContent = words.join('。');
    if (!list.length) { var empty = el('div', 'fx-empty', listing.items.length ? '这一层没有这一类的东西' : '这个文件夹是空的'); grid.append(empty); }
    grid.scrollTop = reset ? 0 : top;
  }
  function tile(it, kind, stamp, icons) {
    var t = el('button', 'fx-tile k-' + kind); t.type = 'button'; t.setAttribute('role', 'listitem'); t.dataset.ref = it.path; t.dataset.kind = kind; t._pvFolder = atFolder;
    var template = icons.get(kind), th;
    if (template) th = template.cloneNode(true);
    else {
      th = el('span', 'fx-th'); th.setAttribute('aria-hidden', 'true'); th.dataset.kind = kind; th.innerHTML = icon(kind);
      if (th.cloneNode) icons.set(kind, th);
    }
    var nm = el('span', 'fx-nm', it.name), sub = el('span', 'fx-sub', it.dir ? '文件夹' : [size(it.size), stamp].filter(Boolean).join(' · '));
    t.title = it.name + (it.dir ? '\n点一下进这个文件夹，右键有更多操作' : '\n点一下在软件里看，右键有更多操作');
    t.append(th, nm, sub);
    var f = atFolder;
    t.onclick = function () { if (folder() !== f) return close(); if (it.dir) go(it.path); else if (root.PreviewUI) root.PreviewUI.open(it.path, {from: t, folder: f}); };
    t.oncontextmenu = function (e) { e.preventDefault(); if (folder() === f && root.PreviewUI) root.PreviewUI.menu(e, it.path, {dir: !!it.dir, kind: kind, from: t, folder: f}); };
    t.onkeydown = function (e) { if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) { e.preventDefault(); if (root.PreviewUI) root.PreviewUI.menu({clientX: 0, clientY: 0}, it.path, {dir: !!it.dir, kind: kind, from: t, folder: f}); } };
    if ((kind === 'video' || kind === 'image') && api.thumb) t._it = it;
    return t;
  }
  // 小图：滚到眼前的才要，一次要一张；同一个文件没改过不再要
  function want(t) {
    var it = t._it, key = atFolder + '|' + it.path + '|' + it.size + '|' + it.mtime, got = thumbs.get(key);
    if (typeof got === 'string') return show(t, got, key);
    wanted.push([t, it, key]); pump();
  }
  function near(t) { var g = grid.getBoundingClientRect(), r = t.getBoundingClientRect(); return r.bottom > g.top - 200 && r.top < g.bottom + 200; }
  function show(t, url, key) {
    var th = t.querySelector('.fx-th'), img = el('img'), mine = round;
    img.alt = ''; img.decoding = 'async'; img.draggable = false;
    img.onload = function () { t._retried = false; th.classList.add('has-thumb'); };
    img.onerror = function () {
      img.remove(); th.classList.remove('has-thumb');
      if (thumbs.get(key) === url) thumbs.delete(key);
      if (!t._retried && t.isConnected && mine === round) { t._retried = true; want(t); }
    };
    img.src = url; th.replaceChildren(img);
  }
  // 一轮一次只要一张。换了一层（round 变了）这一轮就收手，新的一层马上另起一轮（不然上一层有一张小图取得慢，
  // 进了下一层也一张都不要）；慢的那张回来照样记着，下次不再要
  async function pump() {
    var mine = round; if (pumping === mine) return; pumping = mine;
    try {
      while (wanted.length && mine === round) {
        var w = wanted.shift(), t = w[0], key = w[2], f = atFolder; if (!t.isConnected) continue;
        if (thumbs.has(key)) { show(t, thumbs.get(key), key); continue; }
        // 排着队的时候已经滚过去了（几百个视频一路往下滚）：先不要，等它再回到眼前（重新看着它）
        if (seen && !near(t)) { seen.observe(t); continue; }
        var url = null; try { url = await api.thumb(w[1].path, 256); } catch (e) {}   // 格子比文件栏的大，要 256 的
        if (f !== atFolder) break;
        if (!url) continue;
        thumbs.set(key, url);
        if (thumbs.size > 400) thumbs.delete(thumbs.keys().next().value);
        if (t.isConnected) show(t, url, key);
      }
    } finally { if (pumping === mine) pumping = -1; }
  }
  // 右边栏「文件」那一行加一个「大窗口」按钮
  function addButton() {
    var title = document.querySelector('.files-title'); if (!title || title.querySelector('.fx-open')) return;
    var b = el('button', 'side-link fx-open'); b.type = 'button'; b.title = '在大窗口里看项目里的文件'; b.setAttribute('aria-label', '在大窗口里看项目里的文件');
    var s = el('span', 'fx-bi'); s.setAttribute('aria-hidden', 'true'); s.innerHTML = I.big; b.append(s, el('span', null, '大窗口'));
    b.onclick = function () { open(''); }; title.append(b);
  }
  // 改名以后：这一层马上重列
  function refresh() { if (isOpen()) load(at, true); }

  // 右边「文件」的提示（还没有文件、正在读……）挪到标题下面、列表上面，和第一项在同一个位置
  function moveNote() { var n = document.getElementById('file-note'), f = document.getElementById('files'); if (n && f && f.parentNode && n.nextElementSibling !== f) f.parentNode.insertBefore(n, f); }
  function attach(o) { api = o.api; opt = o || {}; addButton(); moveNote(); }
  root.FilesExplorer = {attach: attach, open: open, close: close, isOpen: isOpen, refresh: refresh, state: function () { return {open: isOpen(), at: at, items: listing ? listing.items.length : 0, filter: kindFilter}; }};
})(typeof window === 'undefined' ? globalThis : window);
