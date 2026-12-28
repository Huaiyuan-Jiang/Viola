/* 在软件里看文件（页面这边）：点文件打开的预览层、文件的右键菜单、对话里把 AI 写到的路径变成能点的链接。
   数据都走 creator.preview（主进程 preview.cjs）：只看当前项目文件夹里的文件；项目外的路径不变成链接、不去碰。
   预览层盖在窗口标题栏下面整片地方，Esc、点空白处、点「关掉」都关，关了焦点回到点开它的那一处。
   Markdown 用 md.js 画（只建元素、只写 textContent，不执行脚本、不生成网址链接），里面写到的项目里的图在本机显示，网上的图不去取。 */
(function (root) {
  'use strict';
  var api = null, opt = {}, layer = null, card = null, head = null, body = null, cur = null, from = null, seq = 0, openedAt = 0;
  var menuEl = null, menuFrom = null, toastEl = null, toastTimer = 0;
  var hook = {};   // 资源管理器挂上的（use）：play、more
  var TIP = '\n点一下在软件里看，右键有更多操作';
  var TEXT_KINDS = {markdown: 1, text: 1};

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function folder() { return opt.folder ? opt.folder() : null; }
  // 到 1000 KB 就写成 MB（不写「1024 KB」这种）
  function size(n) { return n == null ? '' : n < 1024 ? n + ' B' : n < 1000 * 1024 ? Math.round(n / 1024) + ' KB' : n < 1073741824 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1073741824).toFixed(1) + ' GB'; }
  function clock(sec) { if (!isFinite(sec)) return ''; var s = Math.round(sec), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : String(m)) + ':' + String(s % 60).padStart(2, '0'); }
  function when(ms) {
    if (!ms) return ''; var d = new Date(ms), now = new Date(), hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
    if (d.toDateString() === now.toDateString()) return '今天 ' + hm;
    return (d.getFullYear() === now.getFullYear() ? '' : d.getFullYear() + '-') + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0') + ' ' + hm;
  }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e); }
  function kindOfName(rel) { return root.FilesPanel && root.FilesPanel.kindOf ? root.FilesPanel.kindOf({name: rel}) : 'file'; }
  function nameOf(rel) { return String(rel).split('/').pop(); }
  function dirOf(rel) { var i = String(rel).lastIndexOf('/'); return i < 0 ? '' : rel.slice(0, i); }

  // 图标：文件类型用文件栏那一套（files-panel.js），动作的几个是线条图标，颜色跟着字走
  var I = {
    open: '<svg viewBox="0 0 20 20" class="line"><path d="M11 3.5h5.5V9M16.5 3.5 9.5 10.5M8.5 4.5H5A1.5 1.5 0 0 0 3.5 6v9A1.5 1.5 0 0 0 5 16.5h9a1.5 1.5 0 0 0 1.5-1.5v-3.5"/></svg>',
    folder: '<svg viewBox="0 0 20 20" class="line"><path d="M2.5 6A1.5 1.5 0 0 1 4 4.5h3.4c.4 0 .78.16 1.06.44L9.9 6.4h6.1A1.5 1.5 0 0 1 17.5 7.9V14a1.5 1.5 0 0 1-1.5 1.5H4A1.5 1.5 0 0 1 2.5 14z"/><path d="M2.5 8.5h15"/></svg>',
    copy: '<svg viewBox="0 0 20 20" class="line"><rect x="6.5" y="6.5" width="10" height="10" rx="2"/><path d="M13.5 4.5v-.5a1.5 1.5 0 0 0-1.5-1.5H5A1.5 1.5 0 0 0 3.5 4v7A1.5 1.5 0 0 0 5 12.5h.5"/></svg>',
    at: '<svg viewBox="0 0 20 20" class="line"><circle cx="10" cy="10" r="3"/><path d="M13 7v4a2.2 2.2 0 0 0 4.4 0V10a7.4 7.4 0 1 0-3 6"/></svg>',
    review: '<svg viewBox="0 0 20 20" class="line"><rect x="2.5" y="4.5" width="15" height="11" rx="2"/><path d="M8.5 8v4l3.5-2z"/><path d="M5 15.5v1.5M15 15.5v1.5"/></svg>',
    about: '<svg viewBox="0 0 20 20" class="line"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v5M10 6.2v.3"/></svg>',
    close: '<svg viewBox="0 0 20 20" class="line"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>',
    none: '<svg viewBox="0 0 20 20" class="line"><path d="M6 2.5h4.6c.27 0 .52.1.7.3l3.9 3.9c.2.18.3.43.3.7V16a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 16V4A1.5 1.5 0 0 1 6 2.5z"/><path d="M10.5 2.5V6c0 .55.45 1 1 1h4"/><path d="M7.5 13.5l5-5"/></svg>'
  };
  function kindIcon(kind) { var k = kind === 'markdown' ? 'text' : kind === 'none' ? 'file' : kind; return root.FilesPanel && root.FilesPanel.icon ? root.FilesPanel.icon(k) : I.none; }
  function btn(label, icon, cls, fn) {
    var b = el('button', 'btn sm ' + (cls || '')); b.type = 'button';
    if (icon) { var s = el('span', 'pv-bi'); s.setAttribute('aria-hidden', 'true'); s.innerHTML = icon; b.append(s); }
    b.append(el('span', 'pv-bl', label)); b.onclick = fn; if (/\bpv-(open|reveal)\b/.test(cls || '')) { b.title = label; b.setAttribute('aria-label', label); } return b;
  }

  // ---- 交给系统的三件事（主进程做；自查时只记一笔不真叫系统） ----
  async function act(op, rel, at) {
    var f = at || folder(); if (!api || !f || !rel) return;
    try { await api.preview(op, {folder: f, rel: rel}); } catch (e) { toast(plain(e)); }
  }
  // 没做成才说一句（做成了不用说：资源管理器、别的程序自己会出来，复制路径也照惯例不说）
  function toast(words) {
    if (!toastEl) { toastEl = el('div', 'pv-toast hidden'); toastEl.setAttribute('role', 'alert'); document.body.append(toastEl); }
    toastEl.textContent = words; toastEl.classList.remove('hidden'); clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.add('hidden'); }, 5000);
  }

  // ---- 右键菜单：文件栏的每个文件和文件夹、对话里的每个文件链接都是这一份 ----
  // 一打开就会运行的类型（程序、安装包、脚本、快捷方式……）不给「用默认应用打开」：和 preview.cjs 的 NO_OPEN_LIST 是同一份字（单测核对），主进程也拦
  var NO_OPEN = {}; 'ade adp ahk app appcontent-ms appinstaller application appref-ms appx appxbundle asp au3 bas bash bat cer chm cjs cmd com cpl crt csh der deskthemepack diagcab diagpkg docm dotm exe fxp gadget hlp hta img inf ins iqy iso isp its jar jnlp js jse ksh library-ms lnk mad maf mag mam maq mar mas mat mau mav maw mcf mda mdb mde mdt mdw mdz mjs msc msh msh1 msh1xml msh2 msh2xml mshxml msi msix msixbundle msp mst msu ops pcd php pif pl plg potm pptm prf prg ps1 ps1xml ps2 ps2xml psc1 psc2 psd1 psm1 pst py pyc pyo pyw pyz pyzw rb rdp reg scf scr sct search-ms searchconnector-ms settingcontent-ms sh shb shs slk theme themepack tmp url vb vbe vbp vbs vhd vhdx vsmacros vsw website ws wsc wsf wsh xbap xlam xll xlsm xltm'.split(' ').forEach(function (x) { NO_OPEN[x] = 1; });
  function noOpen(rel) { var m = /\.([^./\\]+)$/.exec(String(rel || '').replace(/[. ]+$/, '')); return !!(m && NO_OPEN[m[1].toLowerCase()]); }
  var RUNS = '这类文件一打开就会运行，软件不替你打开。可以打开所在文件夹找到它。';
  // 边看边记是软件自己起的名字：悬停时说清点了做什么、记下的给谁
  var REVIEW_TIP = '按时间点记下要改的地方，记完一起发给Viola';
  // 看片页认的视频（和文件栏同一份清单，.avi、.ts 这类软件里放不了的也算，看片页自己会说放不了、给别的播放器）；
  // 已经知道是文字的（.ts 也可能是 TypeScript 源码）不算
  function canReview(rel, kind) { return kindOfName(rel) === 'video' && !TEXT_KINDS[kind]; }
  function menuItems(rel, o, at) {
    var dir = !!o.dir, items = [], here = function (fn) { return function () { if (folder() === at) fn(); }; };   // 菜单开着时换了项目：什么也不做
    if (!dir && opt.claim && /^后期[\\/][^\\/]+[\\/]成片\.mp4$/.test(rel)) items.push(['在软件里预览', I.open, here(function () { open(rel, {folder: at, forcePreview: true}); })]);
    if (!dir && canReview(rel, o.kind) && opt.review) items.push(['边看边记', I.review, here(function () { close(); opt.review(rel, 0); }), REVIEW_TIP]);
    if (opt.mention) items.push(['在输入框里提到它', I.at, here(function () { close(); opt.mention(rel); })]);
    if (hook.more) hook.more(items, rel, o, at, here);   // 资源管理器加的几项（files/play-ui.js：加到时间线、改名）
    if (items.length) items.push('-');
    items.push([dir ? '打开这个文件夹' : '打开所在文件夹', I.folder, function () { act(dir ? 'open' : 'reveal', rel, at); }]);
    if (!dir && !noOpen(rel)) items.push(['用其他程序打开', I.open, function () { act('open', rel, at); }]);
    if (!dir) items.push(['复制路径', I.copy, function () { act('copy', rel, at); }]);
    return items;
  }
  // o.folder：这个文件是哪个项目的（旧预览、换项目前画的链接带着）；和现在的项目不一样就不出菜单，不拿去对新项目里同路径的文件
  function menu(e, rel, o) {
    o = o || {}; if (e && e.preventDefault) e.preventDefault(); var at = o.folder || folder(); if (!rel || !at || at !== folder()) return;
    if (!menuEl) {
      menuEl = el('div', 'ctx hidden'); menuEl.setAttribute('role', 'menu');
      menuEl.addEventListener('keydown', function (ev) {
        var its = Array.from(menuEl.querySelectorAll('.ctx-i')), at = its.indexOf(document.activeElement);
        if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') { ev.preventDefault(); its[(at + (ev.key === 'ArrowDown' ? 1 : its.length - 1)) % its.length].focus(); }
        else if (ev.key === 'Home' || ev.key === 'End') { ev.preventDefault(); its[ev.key === 'Home' ? 0 : its.length - 1].focus(); }
        else if (ev.key === 'Escape' || ev.key === 'Tab') { ev.preventDefault(); ev.stopPropagation(); hideMenu(true); }
      });
      document.addEventListener('mousedown', function (ev) { if (menuEl && !menuEl.classList.contains('hidden') && !menuEl.contains(ev.target)) hideMenu(false); }, true);
      window.addEventListener('blur', function () { hideMenu(false); }); window.addEventListener('resize', function () { hideMenu(false); });
      document.addEventListener('scroll', function () { hideMenu(false); }, true);
      document.body.append(menuEl);
    }
    if (menuFrom && menuFrom.classList) menuFrom.classList.remove('ctx-for');
    menuFrom = o.from || (e && e.target) || null;
    if (menuFrom && menuFrom.classList) menuFrom.classList.add('ctx-for');
    menuEl.replaceChildren(); menuEl.dataset.ref = rel; menuEl.setAttribute('aria-label', nameOf(rel));
    menuItems(rel, o, at).forEach(function (it) {
      if (it === '-') { var sep = el('div', 'ctx-sep'); sep.setAttribute('role', 'separator'); menuEl.append(sep); return; }
      var b = el('button', 'ctx-i'); b.type = 'button'; b.setAttribute('role', 'menuitem'); b.tabIndex = -1;
      var ic = el('span', 'ctx-ic'); ic.setAttribute('aria-hidden', 'true'); ic.innerHTML = it[1]; b.append(ic, el('span', 'ctx-l', it[0]));
      if (it[3]) b.title = it[3];
      b.onclick = function () { hideMenu(false); it[2](); }; menuEl.append(b);
    });
    // 位置：鼠标在哪就在哪；键盘打开的（菜单键、Shift+F10，没有鼠标位置）贴着那一处；放不下往回挪
    var x = e && e.clientX, y = e && e.clientY;
    if (!x && !y && menuFrom && menuFrom.getBoundingClientRect) { var r = menuFrom.getBoundingClientRect(); x = r.left + 8; y = r.bottom; }
    menuEl.classList.remove('hidden'); menuEl.style.left = '0px'; menuEl.style.top = '0px';
    var w = menuEl.offsetWidth, h = menuEl.offsetHeight, W = window.innerWidth, H = window.innerHeight;
    menuEl.style.left = Math.max(4, Math.min(x || 0, W - w - 4)) + 'px'; menuEl.style.top = Math.max(4, (y || 0) + h > H - 4 ? (y || 0) - h : (y || 0)) + 'px';
    var first = menuEl.querySelector('.ctx-i'); if (first) first.focus();
  }
  function hideMenu(back) { if (!menuEl || menuEl.classList.contains('hidden')) return; menuEl.classList.add('hidden'); if (menuFrom && menuFrom.classList) menuFrom.classList.remove('ctx-for'); if (back && menuFrom && menuFrom.isConnected && menuFrom.focus) menuFrom.focus(); menuFrom = null; }

  // ---- 预览层 ----
  function build() {
    if (layer) return;
    layer = el('div', 'pv hidden'); layer.setAttribute('role', 'dialog'); layer.setAttribute('aria-modal', 'true');
    card = el('div', 'pv-card'); head = el('div', 'pv-hd'); body = el('div', 'pv-body');
    card.append(head, body); layer.append(card);
    // 点在拿不到焦点的地方（图、说明里的字、空白）：焦点放回这张卡片上，Esc 和 Tab 照样在预览里管用（不然焦点落到页面上，Esc 关不掉）
    card.tabIndex = -1;
    card.addEventListener('click', function (e) {
      var t = e.target; if (t && t.closest && t.closest('button,a,video,audio,input,textarea,select,[tabindex]:not([tabindex="-1"])')) return;
      if (!card.contains(document.activeElement)) card.focus({preventScroll: true});
    });
    head.addEventListener('contextmenu', headMenu);   // 头上的名字右键也是这个文件的菜单
    // 点空白处关；刚打开的那一下不算（双击文件时第二下落在这层上，不该马上关掉）
    layer.addEventListener('click', function (e) { if (e.target === layer && Date.now() - openedAt > 450) close(); });
    layer.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); return; }
      if (e.key === 'Tab') {   // 焦点在这层里转，不跑到下面的页面去
        var f = Array.from(card.querySelectorAll('button,[href],video,audio,[tabindex]:not([tabindex="-1"])')).filter(function (x) { return x.getClientRects().length && !x.disabled; });
        if (!f.length) return; var i = f.indexOf(document.activeElement);
        if (e.shiftKey && i <= 0) { e.preventDefault(); f[f.length - 1].focus(); } else if (!e.shiftKey && i === f.length - 1) { e.preventDefault(); f[0].focus(); }
      }
    });
    document.body.append(layer);
    // 换了项目、离开了项目页（托盘点通知跳走这类）：这层跟着关
    // 一秒以上的定时活走同一个心跳（beat.js）：每秒看一次该不该关
    var beat = (typeof CreatorBeat !== 'undefined' ? function (ms, fn) { return CreatorBeat.every(ms, fn); } : function (ms, fn) { return setInterval(fn, ms); });
    beat(1000, function () { if (cur && !layer.classList.contains('hidden') && (folder() !== cur.folder || (opt.visible && !opt.visible() && !cur.stay))) close(); });
    beat(TTL, recheck);
  }
  // 每 TTL 一次：还在页面上的那几块里，窗口没藏起来、在屏幕上看得见的，重新核对一遍（只问过期了的）；不在页面上的不再记着
  function recheck() {
    watched.forEach(function (box) { if (!box.isConnected) watched.delete(box); });
    if (!api || document.visibilityState === 'hidden' || (opt.visible && !opt.visible() && !isOpen())) return;
    var H = root.innerHeight || 0;
    watched.forEach(function (box) {
      var r = box.getBoundingClientRect(); if (!box.getClientRects().length || r.bottom < 0 || (H && r.top > H)) return;
      scan(box, box._pvWatch.hints, box._pvWatch.o);
    });
  }
  function place() { var t = document.querySelector('.titlebar'); layer.style.top = (t ? Math.round(t.getBoundingClientRect().bottom) : 0) + 'px'; }

  async function open(rel, o) {
    o = o || {}; var f = folder(); if (!api || !f || !rel) return false;
    if (o.folder && o.folder !== f) { forget(); return false; }   // 点的是别的项目的东西：不开现在这个项目里同路径的文件
    if (opt.claim && !o.forcePreview && /^后期[\\/][^\\/]+[\\/]成片\.mp4$/.test(rel)) {
      if (await opt.claim(f, rel).catch(function () { return false; })) { close(); return true; }
      if (folder() !== f) return false;
    }
    build(); hideMenu(false);
    var mine = ++seq; if (!cur || layer.classList.contains('hidden')) from = o.from || document.activeElement;
    stopMedia(); cur = {folder: f, rel: rel, info: null, stay: !!o.stay};   // stay：别的页上点开的（剪辑页导出好了「打开成片」），不因为不在项目页就关
    place(); layer.classList.remove('hidden'); openedAt = Date.now();
    drawHead({rel: rel, name: nameOf(rel), kind: kindOfName(rel)}, true); body.className = 'pv-body'; body.replaceChildren();
    var slow = setTimeout(function () { if (mine === seq && !cur.info) body.replaceChildren(el('div', 'pv-wait', '正在读…')); }, 400);
    var info;
    try { info = await api.preview('info', {folder: f, rel: rel}); } catch (e) { info = {error: plain(e)}; }
    clearTimeout(slow);
    if (mine !== seq || layer.classList.contains('hidden')) return false;
    if (folder() !== f) { close(); return false; }
    cur.info = info; if (info.rel) cur.rel = info.rel;
    layer.setAttribute('aria-label', '预览：' + (info.name || nameOf(rel)));
    drawHead(info, false);
    await drawBody(info, mine);
    return true;
  }
  function close() {
    if (!layer || layer.classList.contains('hidden')) return;
    seq++; hideMenu(false); stopMedia(); layer.classList.add('hidden'); body.replaceChildren(); cur = null;
    if (from && from.isConnected && from.focus) from.focus(); from = null;
  }
  // 换了项目（renderer.js 换项目时叫）：预览和菜单马上关，不等每 800 毫秒那次检查
  function forget() { hideMenu(false); close(); }
  function stopMedia() {
    // 先让播放器放开文件，再告诉后台这份不看了：后台那时才好清掉超出上限的旧文件
    if (body) body.querySelectorAll('video,audio').forEach(function (m) { try { m.pause(); m.removeAttribute('src'); m.load(); } catch (e) {} });
    if (cur && cur.stopPreview) { cur.stopPreview(); cur.stopPreview = null; }
  }
  function isOpen() { return !!layer && !layer.classList.contains('hidden'); }

  // 头上：类型图标、名字、在哪个文件夹 · 多大 · 什么时候改的（音视频再加长短、图再加大小）；右边是这个文件能做的事
  function drawHead(info, loading) {
    var rel = info.rel || '', kind = info.kind || kindOfName(rel);
    var ic = el('span', 'pv-ic'); ic.setAttribute('aria-hidden', 'true'); ic.innerHTML = kindIcon(info.missing ? 'file' : kind);
    var title = el('div', 'pv-title'), name = el('b', 'pv-name', info.name || nameOf(rel)); name.title = rel;
    var meta = el('span', 'pv-meta'); meta.textContent = loading || info.missing || info.error ? dirOf(rel) : [dirOf(rel), size(info.size), info.mtime ? '修改于 ' + when(info.mtime) : ''].filter(Boolean).join(' · ');
    title.append(name, meta);
    var acts = el('div', 'pv-acts');
    if (!loading && !info.missing && !info.error) {
      if (canReview(rel, kind) && opt.review) { var rv = btn('边看边记', I.review, 'accent', function () { if (!same()) return close(); var v = body.querySelector('video'), t = v ? v.currentTime || 0 : 0, r = cur.rel; close(); opt.review(r, t); }); rv.title = REVIEW_TIP; acts.append(rv); }
      if (opt.mention) acts.append(btn('在输入框里提到它', I.at, '', function () { if (!same()) return close(); var r = cur.rel; close(); opt.mention(r); }));
      var sys = el('div', 'pv-sys');
      if (!info.noOpen) sys.append(btn('用其他程序打开', I.open, 'pv-open', function () { act('open', cur.rel, cur.folder); }));
      sys.append(btn('打开所在文件夹', I.folder, 'pv-reveal', function () { act('reveal', cur.rel, cur.folder); }));
      acts.append(sys);
      // 来历（素材插件记的：生成模型、提示词、参考素材……）：有才出这个按钮，点了关掉预览、右边栏换成来历卡
      if (opt.lineage) lineageButton(cur.rel, acts, sys);
    }
    var x = btn('关掉', I.close, 'subtle icon pv-x', close); x.title = '关掉（Esc）'; x.setAttribute('aria-label', '关掉');
    acts.append(x);
    head.replaceChildren(ic, title, acts);
    if (!loading) x.focus();
  }
  function same() { return !!cur && folder() === cur.folder; }
  function headMenu(e) { if (cur && cur.info && !cur.info.missing && !cur.info.error && e.target.closest && e.target.closest('.pv-title,.pv-ic')) menu(e, cur.rel, {kind: cur.info.kind, folder: cur.folder}); }
  function lineageButton(rel, acts, before) {
    var at = seq; Promise.resolve(opt.lineage.has(rel)).then(function (yes) {
      if (!yes || at !== seq || !cur || cur.rel !== rel) return;
      var b = btn('来历', I.about, 'pv-about', function () { if (!same()) return close(); var r = cur.rel; close(); opt.lineage.show(r); }); b.title = '这个文件是怎么来的'; acts.insertBefore(b, before);
    }, function () {});
  }
  // 看不了、放不了、不在了：原地说清楚，给能走的路（头上那两个按钮这时收起来，同一件事只出现一处）
  // again：再加一个「再试一次」（放不了的那几种）
  function note(kind, title, words, ways, again) {
    body.className = 'pv-body pv-k-note'; var sys = head.querySelector('.pv-sys'); if (sys) sys.classList.toggle('hidden', !!ways);
    var box = el('div', 'pv-note'), ic = el('span', 'pv-note-ic'); ic.setAttribute('aria-hidden', 'true'); ic.innerHTML = kind === 'none' ? I.none : kindIcon(kind);
    box.append(ic, el('div', 'pv-note-t', title)); if (words) box.append(el('div', 'pv-note-w', words));
    if (ways || again) {
      var row = el('div', 'pv-note-acts'), shut = cur.info && cur.info.noOpen;
      if (again) row.append(again);
      if (ways && !shut) row.append(btn('用其他程序打开', I.open, 'accent', function () { act('open', cur.rel, cur.folder); }));
      if (ways) row.append(btn('打开所在文件夹', I.folder, shut ? 'accent' : '', function () { act('reveal', cur.rel, cur.folder); }));
      box.append(row);
    }
    body.replaceChildren(box);
  }
  // 放不了：AI 还在写的视频（文件尾巴上的索引还没写完，或者写着写着又换了一版，地址对不上）也会走到这里，原来一律说「文件坏了」。
  // 先看这个文件是不是还在变：和打开时比大小、修改时间变了，或者等一会儿再看还在变，或者修改时间就在刚才，都说「可能还在生成」，给「再试一次」；
  // 看不出来的也不说坏了，给「再试一次」和用其他程序打开。文件已经不在了照实说。
  var GROW_MS = 1500, FRESH_MS = 20000;
  async function cant(kind, mine) {
    var what = kind === 'video' ? '这个视频' : kind === 'audio' ? '这段音频' : '这张图', f = cur.folder, rel = cur.rel, was = cur.info;
    var look = function () { return api.preview('info', {folder: f, rel: rel}).catch(function () { return null; }); };
    var moved = function (a, b) { return !!(a && b && !b.missing && (a.size !== b.size || a.mtime !== b.mtime)); };
    var now = await look(); if (mine !== seq) return;
    if (now && now.missing) return note('none', '这个文件不在了', '可能被改名、挪走或删掉了。', false);
    var growing = moved(was, now);
    if (!growing && now) {
      await new Promise(function (ok) { setTimeout(ok, GROW_MS); }); if (mine !== seq) return;
      var then = await look(); if (mine !== seq) return;
      growing = moved(now, then); if (then && !then.missing) now = then;
    }
    var again = btn('再试一次', null, '', function () { if (folder() === f) open(rel, {folder: f}); else close(); });
    if (growing || (now && now.mtime && Date.now() - now.mtime < FRESH_MS)) { again.classList.add('accent'); return note(kind, what + '可能还在生成', '过一会儿再试一次。', false, again); }
    note(kind, what + '在软件里' + (kind === 'image' ? '显示不了' : '放不了'), '可能还没生成完，也可能软件放不了这种格式。过一会儿再试一次，或者用其他程序打开。', true, again);
  }
  // 直接放放不了（这台电脑的播放器不认这种编码）：交给 files/play-ui.js 转一份再放，只转这一次；转出来的还放不了才说放不了
  function again(info, mine) { if (!hook.play || info.converted || info.force || !hook.play.wants(info)) return false; stopMedia(); drawBody(Object.assign({}, info, {force: true, url: info.url}), mine); return true; }
  function addMeta(t) { var m = head.querySelector('.pv-meta'); if (m && t) m.textContent += ' · ' + t; }

  async function drawBody(info, mine) {
    if (info.error) return note('none', '没打开', info.error, false);
    if (info.missing) return note('none', '这个文件不在了', '可能被改名、挪走或删掉了。', false);
    if (info.dir) return note('dir', '这是一个文件夹', '', false);
    if (info.shortcut) return note('none', '这是一个快捷方式', '它指着的东西可能在项目文件夹外面，软件不替你打开。', true);
    var k = info.kind;
    // 软件里直接放不了的视频、音频、图（files/play-ui.js）：先问怎么放，要转就在这里等它转好，交回能放的地址
    if (hook.play && !info.converted && hook.play.wants(info)) {
      var got = await hook.play.prepare(info, {folder: cur.folder, rel: cur.rel, force: !!info.force, body: body, note: note,
        onClose: function (stop) { if (mine === seq && cur) cur.stopPreview = stop; },
        alive: function () { return mine === seq && same(); }});
      if (mine !== seq || got === false) return;
      if (got) { info = Object.assign({}, info, got); k = info.kind; var hic = head.querySelector('.pv-ic'); if (hic && got.kind) hic.innerHTML = kindIcon(k); }   // 转出来的放得了：头上的图标跟着换成视频、音频、图（原来 .avi、.wma 一直是普通文件的图标）
    }
    if (k === 'image') {
      body.className = 'pv-body pv-k-image'; var stage = el('div', 'pv-stage'), im = el('img', 'pv-img'); im.alt = info.name; im.decoding = 'async'; im.draggable = false;
      im.onload = function () { if (im.naturalWidth) addMeta(im.naturalWidth + '×' + im.naturalHeight); };
      im.onerror = function () { if (mine === seq) { if (!again(info, mine)) cant('image', mine); } };
      // 大图先放进框里看全，点一下看原大小（能拖着滚），再点回来
      im.onclick = function () { if (im.naturalWidth > stage.clientWidth || im.naturalHeight > stage.clientHeight || stage.classList.contains('full')) stage.classList.toggle('full'); };
      im.src = info.url; stage.append(im); body.replaceChildren(stage); return;
    }
    if (k === 'video' || k === 'audio') {
      body.className = 'pv-body pv-k-' + k; var m = el(k, 'pv-' + k); m.controls = true; m.autoplay = true; m.preload = 'metadata';
      m.onloadedmetadata = function () { if (k === 'video' && info.tryOnly && !m.videoWidth && again(info, mine)) return; addMeta([k === 'video' && m.videoWidth ? m.videoWidth + '×' + m.videoHeight : '', clock(m.duration)].filter(Boolean).join(' · ')); };
      m.onerror = function () { if (mine === seq) { if (!again(info, mine)) cant(k, mine); } };
      // 开始放（自动放、点了播放）：对话里的播放器、看片页这些别处正在放的停下，不两路一起出声
      m.addEventListener('play', function () { if (opt.onPlay) opt.onPlay(); document.querySelectorAll('video,audio').forEach(function (x) { if (x !== m && !x.paused) x.pause(); }); });
      m.src = info.url; if (info.onMedia) info.onMedia(m);   // 资源管理器先放开头一段时，跟着等整条、转好换上（files/play-ui.js 的 follow）
      if (k === 'audio') { var a = el('div', 'pv-audio-card'), ic = el('span', 'pv-audio-ic'); ic.setAttribute('aria-hidden', 'true'); ic.innerHTML = kindIcon('audio'); a.append(ic, el('div', 'pv-audio-name', info.name), m); body.replaceChildren(a); }
      else body.replaceChildren(m);
      return;
    }
    if (TEXT_KINDS[k]) {
      var r; try { r = await api.preview('text', {folder: cur.folder, rel: cur.rel}); } catch (e) { r = {error: plain(e)}; }
      if (mine !== seq) return;
      if (!same()) return close();
      if (r.error) return note('none', '没读出来', r.error, true);
      if (r.missing) return note('none', '这个文件不在了', '可能被改名、挪走或删掉了。', false);
      if (r.binary) return note('none', '这个文件不是文字，在软件里看不了', info.noOpen ? RUNS : '可以用其他程序打开。', true);
      return drawText(k, r, mine);
    }
    note('none', (info.ext ? '「.' + info.ext + '」文件' : '这种文件') + '在软件里看不了', info.noOpen ? RUNS : '可以用其他程序打开它。', true);
  }
  // 文字：Markdown 画成文稿，别的按原文等宽显示，避免解析 JSON 时把长编号取整；只读了开头的照实说
  var MD_MAX = 400000, MD_PART = 20000;
  function drawText(kind, r, mine) {
    // Windows 上存的文件多是 \r\n 换行：先统一成 \n，不然 Markdown 的标题、列表认不出（行尾多一个 \r）
    body.className = 'pv-body pv-k-text'; var box = el('div', 'pv-scroll'), t = r.text.replace(/\r\n?/g, '\n');
    if (r.truncated) box.append(el('div', 'pv-cut', '文件有 ' + size(r.size) + '，这里只显示开头 ' + size(r.shown) + '。' + (cur.info && cur.info.noOpen ? '' : '看全文请用其他程序打开。')));
    if (kind === 'markdown' && t.length <= MD_MAX && root.CreatorMd) {
      var doc = el('div', 'pv-doc'), base = dirOf(cur.rel), f = cur.folder; box.append(doc); body.replaceChildren(box);
      return drawMd(doc, t, mine).then(function (done) { if (done) return links(doc, null, {base: base}).then(function () { if (mine === seq) pictures(doc, f); }); });
    }
    var pre = el('pre', 'pv-pre'); pre.textContent = t; box.append(pre); body.replaceChildren(box);
  }
  // 按空行切成几块（代码块里的空行不切），一块一块画；画到一半关掉、换了文件就停
  function mdParts(t) {
    var out = [], buf = [], n = 0, fence = false;
    t.split('\n').forEach(function (line) {
      if (/^ {0,3}(```|~~~)/.test(line)) fence = !fence;
      buf.push(line); n += line.length + 1;
      if (!fence && !line.trim() && n > 2000) { out.push(buf.join('\n')); buf = []; n = 0; }
    });
    if (buf.length) out.push(buf.join('\n'));
    return out;
  }
  async function drawMd(doc, t, mine) {
    var parts = mdParts(t);
    for (var i = 0; i < parts.length; i++) {
      if (mine !== seq) return false;
      if (parts[i].length > MD_PART) { var raw = el('pre', 'pv-pre pv-md-raw'); raw.textContent = parts[i]; doc.append(raw); }
      else doc.append(root.CreatorMd.render(document, parts[i]));
      if (i % 4 === 3) await new Promise(function (ok) { setTimeout(ok, 0); });
    }
    return mine === seq;
  }
  // Markdown 里的图（![说明](图/封面.png)）：写的是项目里真有的图，就在原地显示（经 creator-media，只给项目里的文件）；网上的图不取，原样留着那行字
  // 地址带项目记号和认路径时拿到的这一版（media-url.js）：换了项目、图后来换了一版，旧地址不给；显示不出来就放回原来那几个字（链接照常能点）
  function picture(a, f, alt, back) {
    var rel = a.dataset.ref, im = el('img', 'pv-md-img'); im.alt = alt || rel; im.loading = 'lazy';
    im.onerror = function () { if (im.parentNode) back(im); };
    im.src = root.CreatorMedia.url('p', rel, f, a.dataset.v);
    im.dataset.ref = rel; im.tabIndex = 0; im.setAttribute('role', 'link'); im.title = rel + TIP;
    return im;
  }
  function pictures(doc, f) {
    if (!root.CreatorMedia) return;
    // md.js 认出来的 ![说明](图.png)：整条链接换成图
    doc.querySelectorAll('.md-a.flink, .md-a .flink').forEach(function (a) {
      var link = a.classList.contains('md-a') ? a : a.closest('.md-a'), prev = link && link.previousSibling;
      if (prev && prev.nodeType === 1 && prev.classList.contains('fl-run')) prev = prev.lastChild;   // 前面那段字里也有路径、已经包成链接了：「!」在它最后
      if (!link || a.dataset.kind !== 'image' || !a.dataset.v || !prev || prev.nodeType !== 3 || !/!$/.test(prev.nodeValue)) return;
      var im = picture(a, f, link.firstChild && link.firstChild.nodeType === 3 ? link.firstChild.nodeValue : '', function () { im.replaceWith(link); prev.nodeValue += '!'; });
      prev.nodeValue = prev.nodeValue.slice(0, -1); link.replaceWith(im);
    });
    // md.js 不认的两种标准写法（没有说明字的 ![](图.png)、尖括号里带空格的 ![说明](<图/封 面.png>)）：认路径时路径成了链接，前后的字还在，一起换成图
    doc.querySelectorAll('.fl-run .flink').forEach(function (a) {
      var prev = a.previousSibling, next = a.nextSibling, m = prev && prev.nodeType === 3 && /!\[([^\]\n]{0,200})\]\((<?)$/.exec(prev.nodeValue), close = m && (m[2] ? '>)' : ')');
      if (!m || a.dataset.kind !== 'image' || !a.dataset.v || !next || next.nodeType !== 3 || next.nodeValue.indexOf(close) !== 0) return;
      var im = picture(a, f, m[1], function () { im.replaceWith(a); prev.nodeValue += m[0]; next.nodeValue = close + next.nodeValue; });
      prev.nodeValue = prev.nodeValue.slice(0, -m[0].length); next.nodeValue = next.nodeValue.slice(close.length); a.replaceWith(im);
    });
  }

  // ---- 对话里的文件链接 ----
  // 一句话画出来以后，把它的字交给主进程认：认出来的项目里的文件包成链接（.flink）。认过的记一会儿（同一句重画时马上包上，不闪），
  // 过了 TTL 再问一次（AI 说的文件可能后来才写出来）。不认的地方：已经是小块的 @「…」、代码块、按钮。
  // 对话不重画时也每 TTL 核对一次还在页面上、看得见的那几句（recheck）：后来写出来的文件变成链接，删掉的不再带链接。
  var TTL = 15000, cache = new Map(), queue = [], flushing = null, watched = new Set();
  var SKIP = '.fref,.flink,.fl-run,.mf,pre,button,a,.mref,.at,.pv-cut';
  function textNodes(box) {
    var out = [], w = document.createTreeWalker(box, NodeFilter.SHOW_TEXT, {acceptNode: function (n) { var p = n.parentElement; return p && !p.closest(SKIP) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT; }});
    for (var n = w.nextNode(); n; n = w.nextNode()) out.push(n);
    return out;
  }
  function links(box, hints, o) {
    if (box && box.classList && box.classList.contains('mt')) box.querySelectorAll('.fref').forEach(function (chip) {
      if (chip.childNodes.length === 1 && chip.firstChild.nodeType === 3 && longFile.test(chip.textContent)) {
        var text = chip.textContent; chip.replaceChildren(); appendFileText(chip, text);
      }
    });
    if (box && api) { box._pvWatch = {hints: hints, o: o}; watched.add(box); }
    return scan(box, hints, o);
  }
  function scan(box, hints, o) {
    var f = folder(); if (!api || !f || !box || !root.FileLinks) return Promise.resolve();
    var base = o && o.base || '', hk = Array.isArray(hints) ? hints.join('\n') : '', now = Date.now(), mine = [];
    textNodes(box).forEach(function (node) {
      var t = node.nodeValue; if (!t || t.length > 20000 || !root.FileLinks.maybe(t)) return;
      var key = f + '\0' + base + '\0' + hk + '\0' + t, c = cache.get(key), item = {text: t, hints: Array.isArray(hints) ? hints : [], base: base};
      var run = c ? apply(node, c.res, f, key, item) : null;
      if (!c || now - c.at > TTL) { var job = {node: node, run: run, key: key, folder: f, item: item, old: c ? c.res : null}; queue.push(job); mine.push(job); }
    });
    // 已经包好的那几段：过了 TTL 也再问一次
    box.querySelectorAll('.fl-run').forEach(function (run) {
      if (!run._key || run._key.indexOf(f + '\0') !== 0) return;
      var c = cache.get(run._key); if (c && now - c.at <= TTL) return;
      var job = {node: null, run: run, key: run._key, folder: f, item: run._item, old: run._res}; queue.push(job); mine.push(job);
    });
    if (!mine.length) return Promise.resolve();
    if (!flushing) flushing = Promise.resolve().then(flush).finally(function () { flushing = null; });
    return flushing;
  }
  async function flush() {
    while (queue.length) {
      var batch = queue.splice(0, 50), f = batch[0].folder, same = batch.filter(function (j) { return j.folder === f; }), rest = batch.filter(function (j) { return j.folder !== f; });
      queue.unshift.apply(queue, rest);
      var keys = [], items = [], at = {};
      same.forEach(function (j) { if (!(j.key in at)) { at[j.key] = items.length; keys.push(j.key); items.push(j.item); } });
      var got = null; try { got = await api.preview('resolve', {folder: f, items: items}); } catch (e) { got = null; }
      if (!Array.isArray(got) || folder() !== f) continue;   // 问不到、换了项目：这一批不包，下次画的时候再问
      // 这次问到的直接用（不回头从缓存里读：缓存满了清理时，刚放进去的可能已经被清掉）；更新的键删了再放，排到最后，清理先清最久没问过的
      var now = Date.now(), fresh = {};
      keys.forEach(function (k, i) { fresh[k] = Array.isArray(got[i]) ? got[i] : []; cache.delete(k); cache.set(k, {at: now, res: fresh[k]}); });
      if (cache.size > 3000) cache = new Map(Array.from(cache).slice(-1500));
      same.forEach(function (j) {
        var res = fresh[j.key];
        if (j.old && JSON.stringify(j.old) === JSON.stringify(res)) return;   // 照旧画上的那份没变
        if (j.run && j.run.isConnected && j.run._md) {
          var a = j.run, u = a._md;
          if (res.length === 1) {
            mark(a, res[0], f); u.textContent = '（' + res[0].rel + '）'; a._res = res;
          } else {
            a.classList.remove('flink'); a.classList.remove('fl-run');
            delete a.dataset.ref; delete a.dataset.kind; delete a.dataset.v;
            a.removeAttribute('role'); a.removeAttribute('tabindex'); a.removeAttribute('title');
            u.textContent = a._text; delete a._md; delete a._key;
          }
          return;
        }
        if (j.run && j.run.isConnected) { if (res.length || j.run._keepSuffix) { fill(j.run, j.run._text, res, f); j.run._res = res; } else j.run.replaceWith(document.createTextNode(j.run._text)); }
        else if (j.node && j.node.isConnected && j.node.nodeValue === j.item.text) apply(j.node, res, f, j.key, j.item);
      });
    }
  }
  // 一段字认出来的文件：整段换成一个 .fl-run，里面是字和链接；回一个 .fl-run，结果变了用 fill 重画（带说明的路径单独更新）
  function mark(a, m, f) { a._pvFolder = f; a.classList.add('flink'); a.dataset.ref = m.rel; a.dataset.kind = m.kind || 'file'; if (m.v) a.dataset.v = m.v; a.setAttribute('role', 'link'); a.tabIndex = 0; a.title = m.rel + TIP; }
  // 连续英文文件名比整行更长时，浏览器会在 mp 和 4 之间断开。
  // 只把尾部几位和后缀排成一块。保留原文、路径以及下次识别所需的完整文本。
  var longFile = /[A-Za-z0-9_-]{6}([A-Za-z0-9_-]{2}\.[A-Za-z][A-Za-z0-9]{0,7})(?![A-Za-z0-9\\/])/;
  function appendFileText(parent, text) {
    var end = 0;
    for (var match of text.matchAll(new RegExp(longFile.source, 'g'))) {
      var next = match.index + match[0].length;
      parent.append(document.createTextNode(text.slice(end, next - match[1].length)), el('span', 'fl-suffix', match[1]));
      end = next;
    }
    if (end < text.length) parent.append(document.createTextNode(text.slice(end)));
  }
  function fill(run, text, res, f) {
    var at = 0; run.replaceChildren();
    function add(parent, part) {
      if (run._keepSuffix) appendFileText(parent, part);
      else parent.append(document.createTextNode(part));
    }
    res.forEach(function (m) {
      if (!(m.s >= at && m.e <= text.length && m.e > m.s)) return;
      if (m.s > at) add(run, text.slice(at, m.s));
      var a = el('span', ''); add(a, text.slice(m.s, m.e)); mark(a, m, f); run.append(a); at = m.e;
    });
    if (at < text.length) add(run, text.slice(at));
  }
  function apply(node, res, f, key, item) {
    if (!res || !node.parentNode) return null;
    var text = node.nodeValue, u = node.parentElement, m = res[0];
    var keepSuffix = longFile.test(text) && u && !!u.closest('.mt');
    if (!res.length && !keepSuffix) return null;
    // Markdown 链接 [字](路径)：括号里那段整个就是这个路径时，整条链接（连同前面的字）都是能点的；括号里写成它在项目里的位置（不留 ../ 这类写法）
    if (res.length === 1 && u && u.classList.contains('md-u') && u.childNodes.length === 1 && text === '（' + text.slice(m.s, m.e) + '）' && u.parentElement && u.parentElement.classList.contains('md-a')) {
      var a = u.parentElement;
      mark(a, m, f); a.classList.add('fl-run');
      a._md = u; a._text = text; a._key = key; a._item = item; a._res = res;
      node.nodeValue = '（' + m.rel + '）';
      if (keepSuffix) { u.replaceChildren(); appendFileText(u, node.nodeValue); }
      return a;
    }
    var run = el('span', 'fl-run'); run._keepSuffix = keepSuffix; run._text = text; run._key = key; run._item = item; run._res = res; fill(run, text, res, f); node.parentNode.replaceChild(run, node); return run;
  }
  // 对话那一块：点链接、@ 小块、「改动了几个文件」里的文件就在软件里看；右键（还有菜单键、Shift+F10）出菜单。图和对话里的播放器右键也出这份菜单。
  var CLICK = '.flink,.fref:not(.bad),.mf[data-ref],.pv-md-img', CTX = CLICK + ',.fref-img,.fref-player';
  function refOf(t) { return t.dataset.ref || (t.classList.contains('fref-img') ? t.alt : ''); }
  function ownerOf(box, t) { return t._pvFolder || (box === body ? (cur ? cur.folder : '\0') : null); }
  function bind(box) {
    if (!box || box._pvBound) return; box._pvBound = true;
    box.addEventListener('click', function (e) { var t = e.target.closest && e.target.closest(CLICK); if (!t || !box.contains(t)) return; e.preventDefault(); open(refOf(t), {from: t, folder: ownerOf(box, t)}); });
    box.addEventListener('contextmenu', function (e) { var t = e.target.closest && e.target.closest(CTX); if (!t || !box.contains(t) || !refOf(t)) return; menu(e, refOf(t), {from: t, kind: t.dataset.kind, folder: ownerOf(box, t)}); });
    box.addEventListener('keydown', function (e) {
      var t = e.target.closest && e.target.closest(CTX); if (!t || t !== e.target || !refOf(t)) return;
      if ((e.key === 'Enter' || e.key === ' ') && t.matches(CLICK)) { e.preventDefault(); open(refOf(t), {from: t, folder: ownerOf(box, t)}); }
      else if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) { e.preventDefault(); menu({clientX: 0, clientY: 0}, refOf(t), {from: t, kind: t.dataset.kind, folder: ownerOf(box, t)}); }
    });
  }

  // renderer.js 挂上：api、当前项目、在说话框里提到它、边看边记、来历；对话那一块、干活记录那一块交给 bind。文件栏（files-panel.js）点文件改走这里，来历卡也交给这里认路径。
  function attach(o) {
    api = o.api; opt = o || {};
    if (o.chat) bind(o.chat);
    if (o.log) bind(o.log);
    build(); bind(body);   // 预览里的 Markdown 文稿写到的文件也能点、能右键
    if (root.FilesPanel && root.FilesPanel.usePreview) root.FilesPanel.usePreview({open: function (rel, fromEl) { return open(rel, {from: fromEl, folder: fromEl && fromEl._pvFolder}); }, menu: menu, links: function (box) { bind(box); return links(box); }});
  }
  // 资源管理器（files/play-ui.js）挂上：play 管放不了的格式，more 往右键菜单里加几项
  function use(o) { if (o && o.play) hook.play = o.play; if (o && o.more) hook.more = o.more; }
  root.PreviewUI = {attach: attach, use: use, open: open, close: close, forget: forget, menu: menu, links: links, isOpen: isOpen, state: function () { return cur ? {rel: cur.rel, kind: cur.info && cur.info.kind, missing: !!(cur.info && cur.info.missing)} : null; }, noOpen: noOpen, TIP: TIP};
})(typeof window === 'undefined' ? globalThis : window);
