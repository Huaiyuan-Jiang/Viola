/* 新界面首页的四个模式（lite.js 首页大字上下两块）：
   上面 #hmTop：混合、智能剪辑、动画、生成四个模式（一组页签，记住上次选的），下面一句这个模式干什么；
   下面 #hmBelow：这个模式的一组预设卡（带封面），鼠标停住或键盘移到卡上出详细说明（做成什么样、要准备什么、大概多久）；
   生成模式一家生成平台都没接时，卡片上面一张接入卡（LibTV、即梦、先不接；接好后只剩一句，自己收，以后不再摆）；首页停 20 秒没动作，卡片轻轻动一下、下面淡淡出一句提示。
   卡号对应软件自带的做法。填入的话可以改，卡号另传，清空输入或离开首页就取消。
   点卡：带预设编号的走说话框旁「预设」同一条路；要素材的先选素材，选好连同那句话一起交给 Viola；要用户补一句的（话以冒号结尾）填进说话框；
   两样都要的，话填进说话框，用户补完按回车时先选素材（lite.js 的 submit 问 takeFiles），选好连同那句话一起发；
   有几种样子可挑的（picks），先开一个弹层：第一项是让小薇看着定，后面每种一张会动的样片，挑好再选素材。
   从首页发出去的话都带上当前模式（lite-host.cjs 单独传模式和预设编号，新建的项目按模式开插件）。
   成员在对话里问「接生成服务」（问话末尾带 GEN 标记）时，窗口把那张问话换成同一张接入卡，点了接好以后替用户答复。 */
(function (root) {
  'use strict';
  var MODES = ['mix', 'cut', 'anim', 'gen'];
  var GEN = /（接生成服务）\s*$/;
  // files：先选素材；type：填进说话框让用户补一句（或改里面的秒数）；两样都有：先补话、回车时再选素材；preset：走软件自带的预设；picks：先挑样式，第一项 auto 是让小薇定
  var CARDS = {
    mix: [{id: 'film', preset: 'film'}, {id: 'beat', files: true}, {id: 'illustrate', files: true, type: true}],
    cut: [{id: 'keyword', files: true, type: true}, {id: 'bilingual', files: true}, {id: 'title', files: true, type: true}, {id: 'points', files: true, type: true}, {id: 'chart', files: true, type: true}, {id: 'cover', files: true, type: true}],
    anim: [{id: 'oldfilm', files: true, type: true}, {id: 'flash', files: true}, {id: 'slowmo', files: true, type: true}, {id: 'sticker', files: true}, {id: 'freeze', files: true, type: true}, {id: 'tile', files: true, picks: ['auto', 'lock', 'whip', 'kaleido', 'dive']}],
    gen: [{id: 'storyboard', type: true}, {id: 'prompt', type: true}, {id: 'character', type: true}, {id: 'imageprompt', type: true, files: true}, {id: 'aigen', type: true}]
  };
  var ICON = {
    mix: '<circle cx="9" cy="12" r="5.5"/><circle cx="15" cy="12" r="5.5"/>',
    cut: '<circle cx="6" cy="6" r="2.6"/><circle cx="6" cy="18" r="2.6"/><path d="M8.2 7.6L20 18M8.2 16.4L20 6"/>',
    anim: '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
    gen: '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/><path d="M18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>'
  };
  var IDLE_MS = 20000, KEY = 'lite-home-mode', IDLE_KEY = 'lite-home-idle-done', DONE_MS = 2500, LINKED_KEY = 'lite-home-gen-linked';
  var focusAssumed = false;   // 只给自查用：看不见的自查窗口永远没有焦点
  var opt = null, cur = 'mix', idle = {timer: null, shown: false, done: false}, ready = null, later = false, linking = {}, said = '', justDone = '', doneTimer = null, linked = false, detailFor = null, hoverTimer = null;
  var pending = null, lastFill = '', wantFiles = '', lastFocus = null, picking = null, pickAt = 0;   // 上一张卡填进说话框的话；等着选素材的那句话；最后停在哪个模式页签或卡上（大字那块重画后放回去）；开着的样式弹层；弹层上一次开或关的时刻

  function t(k, v) { return opt.t(k, v); }
  function esc(s) { return opt.esc(s); }
  function $(id) { return document.getElementById(id); }
  // 停着的提示这次打开出过（或用户点过卡）就记在 sessionStorage：去剪辑页再回来首页会重载，不再出第二次；关了软件再开才清
  function load() { try { var v = localStorage.getItem(KEY); if (MODES.indexOf(v) >= 0) cur = v; } catch (e) {} try { if (sessionStorage.getItem(IDLE_KEY)) idle.done = true; } catch (e) {} try { if (localStorage.getItem(LINKED_KEY)) linked = true; } catch (e) {} }
  function idleOver() { idle.done = true; try { sessionStorage.setItem(IDLE_KEY, '1'); } catch (e) {} }
  function save() { try { localStorage.setItem(KEY, cur); } catch (e) {} }
  function cardOf(id) { var hit = null; MODES.forEach(function (m) { CARDS[m].forEach(function (c) { if (c.id === id) hit = c; }); }); return hit; }
  function say(c, style) { return style && style !== 'auto' ? t('home.card.' + c.id + '.sayStyle', {style: t('home.pick.' + c.id + '.' + style + '.name')}) : t('home.card.' + c.id + '.say'); }
  function goKey(c) { return c.picks ? 'home.card.' + c.id + '.go' : c.type && c.files ? 'home.detail.goTypePick' : c.type ? 'home.detail.goType' : c.preset || c.files ? 'home.detail.goPick' : 'home.detail.go'; }

  // ── 上面：四个模式 ──
  function topHTML() {
    return '<div class="hm-modes" role="tablist" aria-label="' + esc(t('home.modes.label')) + '">' + MODES.map(function (m) {
      var on = m === cur;
      return '<button type="button" role="tab" class="hm-tab' + (on ? ' on' : '') + '" id="hm-tab-' + m + '" data-hm-mode="' + m + '" aria-selected="' + on + '" aria-controls="hm-panel" tabindex="' + (on ? 0 : -1) + '">' +
        '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">' + ICON[m] + '</svg><span>' + esc(t('home.mode.' + m + '.name')) + '</span></button>';
    }).join('') + '</div><p class="hm-line" id="hm-line">' + esc(t('home.mode.' + cur + '.line')) + '</p>';
  }
  // ── 下面：接入卡（只在生成模式、一家都没接、这次没点过「先不接」时）+ 这一组预设卡 + 停着时的那句提示 ──
  // 新卡用随界面一起加载的矢量图标。已有的封面仍从 covers 读取。
  var ART = {
    illustrate: '<rect x="57" y="22" width="72" height="50" rx="6" fill="#fefbf8"/><path d="M70 59V46M83 59V40M96 59V50M109 59V34" stroke="#7861b1" stroke-width="7"/><circle cx="45" cy="45" r="15" fill="#efae72"/><path d="M21 79Q45 38 69 79Z" fill="#474369"/>',
    character: '<rect x="28" y="24" width="44" height="53" rx="5" fill="#d0aa71" transform="rotate(-12 50 50)"/><rect x="88" y="24" width="44" height="53" rx="5" fill="#7394a6" transform="rotate(12 110 50)"/><rect x="53" y="15" width="54" height="70" rx="6" fill="#fffaf3"/><circle cx="80" cy="42" r="13" fill="#c47959"/><path d="M63 72Q80 38 97 72Z" fill="#354f61"/>',
    imageprompt: '<rect x="25" y="22" width="90" height="56" rx="6" fill="#78a1ac"/><circle cx="53" cy="40" r="9" fill="#ffe09e"/><path d="M26 70L61 52L72 60L95 38L115 62V77H26Z" fill="#375766"/><path d="M75 56H137M123 42L137 56L123 70" fill="none" stroke="#fff9ec" stroke-width="5"/>',
    aigen: '<rect x="27" y="21" width="94" height="60" rx="8" fill="#304b61"/><path d="M65 36L91 51L65 66Z" fill="#f6f8e9"/><path d="M116 8Q118 26 136 28Q118 30 116 48Q114 30 96 28Q114 26 116 8Z" fill="#efa85b"/>'
  };
  function artwork(c) {
    if (ART[c.id]) return '<svg viewBox="0 0 160 100" width="100%" height="100%" aria-hidden="true">' + ART[c.id] + '</svg>';
    return '<img src="covers/' + c.id + '.jpg" alt="" loading="lazy" decoding="async" draggable="false">';
  }
  function cardHTML(c) {
    var nm = t('home.card.' + c.id + '.name'), desc = 'hm-d-' + c.id;
    return '<li><button type="button" class="hm-card" data-hm-card="' + c.id + '" aria-describedby="' + desc + '">' +
      '<span class="hm-cv hm-cv-' + cur + '">' + artwork(c) + '</span>' +
      '<span class="hm-nm">' + esc(nm) + '</span>' +
      '<span class="hm-sr" id="' + desc + '">' + esc(t('home.detail.what') + '：' + t('home.card.' + c.id + '.what') + '。' + t('home.detail.need') + '：' + t('home.card.' + c.id + '.need') + '。' + t('home.detail.time') + '：' + t('home.card.' + c.id + '.time') + '。' + t(goKey(c))) + '</span></button></li>';
  }
  function belowHTML() {
    return '<section class="hm-panel" id="hm-panel" role="tabpanel" aria-labelledby="hm-tab-' + cur + '">' +
      '<div class="hm-connect" id="hm-connect" hidden></div>' +
      '<ul class="hm-grid hm-n' + CARDS[cur].length + '" id="hm-grid" aria-label="' + esc(t('home.cards.label', {mode: t('home.mode.' + cur + '.name')})) + '">' + CARDS[cur].map(cardHTML).join('') + '</ul>' +
      '<p class="hm-idle" id="hm-idle" aria-live="polite"></p></section>';
  }
  // 接入卡：home 是首页那张（「先不接」只是这次不再摆）；q 是对话里成员问的那张（点了答复问题）
  function connectInner(q) {
    var busy = Object.keys(linking).length > 0;
    function b(id, cls, label) { return '<button type="button" class="btn ' + cls + ' sm" data-hm-link="' + id + '"' + (q ? ' data-q="' + esc(String(q.id)) + '"' : '') + (busy && id !== 'later' ? ' disabled' : '') + '>' + esc(label) + '</button>'; }
    return '<div class="hm-ctext">' + (q ? '' : '<b>' + esc(t('home.gen.title')) + '</b>') + '<span>' + esc(t('home.gen.sub')) + '</span><span class="hm-cnote">' + esc(t('home.gen.subJimeng')) + '</span></div>' +
      '<div class="hm-cacts">' + b('libtv', 'soft', t('home.gen.libtv')) + b('jimeng', 'soft', t('home.gen.jimeng')) + b('later', 'quiet', t('home.gen.later')) + '</div>' +
      '<p class="hm-csaid" role="status">' + esc(said) + '</p>';
  }
  function paintConnect() {
    var box = $('hm-connect'); if (!box) return;
    // 在这张卡上试连成功过就不再摆：清单写「已登录」可能晚一步，以试连为准
    var show = cur === 'gen' && (!!justDone || !later && !linked && !!ready && !ready.any);
    // 首次查询时先留出提示的位置，避免鼠标正要点卡片时，提示突然挤下来。
    box.style.visibility = show && !justDone && ready.waiting ? 'hidden' : '';
    box.hidden = !show;
    if (show) box.innerHTML = justDone ? '<p class="hm-csaid" role="status">' + esc(justDone) + '</p>' : connectInner(null);
  }
  function clearDone() { if (!justDone) return; justDone = said = ''; clearTimeout(doneTimer); paintConnect(); }
  function checkReady() {
    // 外部工具里 LibTV、即梦装好并登录了，有一家就算接了（gen 认的是这条路，命令行不算）；问不到就不摆卡（不吓人）
    var mcp = opt.api && opt.api.mcp; if (!mcp) { ready = null; paintConnect(); return; }
    if (!ready) { ready = {waiting: true}; paintConnect(); }
    Promise.resolve().then(function () { return mcp.call('catalog'); }).then(function (r) {
      var names = ((r && r.catalog) || []).filter(function (e) { return (e.id === 'libtv' || e.id === 'jimeng') && e.installed && e.logged_in; }).map(function (e) { return e.id; });
      ready = {any: names.length > 0, names: names}; paintConnect();
    }, function () { ready = null; paintConnect(); });
  }
  // 点了接哪家：装上、在浏览器登录、登录后试连一次。对话里那张卡的答复只交给点的时候开着的那个项目（登录要一两分钟，中途换了项目就不替用户答，回去再点一次就行）
  function connect(id, q) {
    if (id === 'later') {
      if (q) { if (opt.reply) opt.reply(q, t('home.gen.later.said'), t('home.gen.later')); }
      else { later = true; said = ''; paintConnect(); }
      return;
    }
    if (linking[id]) return;
    var mcp = opt.api && opt.api.mcp, f = opt.folder ? opt.folder() : null, name = t('home.gen.' + id).replace(/^接\s*/, '');
    linking[id] = true; clearDone(); said = t('home.gen.login', {name: name}); paintConnect(); if (opt.repaint) opt.repaint();
    Promise.resolve().then(function () {
      if (!mcp) throw Error('');
      return mcp.call('catalog');
    }).then(function (cat) {
      var e = ((cat && cat.catalog) || []).filter(function (x) { return x.id === id; })[0];
      if (!e) throw Error(t('home.gen.fail.missing'));
      var step = e.installed ? Promise.resolve({ok: true}) : mcp.call('install-preset', {id: id});
      return step.then(function (r) { if (!r || !r.ok) throw Error(r && (r.error || r.why) || ''); return e.logged_in ? mcp.call('probe', e.name || id).then(function (p) { return {ok: true, probe: p}; }) : mcp.call('oauth-login', e.name || id); });   // 登录过的也试连一次：上回登录了没连通，这回不能直接说接上了
    }).then(function (r) {
      if (!r || !r.ok) throw Error(r && (r.error || r.why) || '');
      if (r.probe && !r.probe.ok) throw Error(r.probe.why || r.probe.error || '');   // 登录了但连不通，不说接好了
    }).then(function () {
      delete linking[id]; said = justDone = t('home.gen.done', {name: name}); linked = true;
      try { localStorage.setItem(LINKED_KEY, '1'); } catch (e) {}
      clearTimeout(doneTimer); doneTimer = setTimeout(clearDone, DONE_MS); paintConnect();
      if (q && opt.reply && (!opt.folder || opt.folder() === f)) opt.reply(q, t('home.gen.done.said', {name: name}), t('home.gen.' + id));
      if (opt.repaint) opt.repaint();
    }, function (e) {
      var why = String(e && e.message || '');
      delete linking[id]; said = why ? t('home.gen.fail', {why: why}) : t('home.gen.fail.none'); paintConnect(); if (opt.repaint) opt.repaint();
    });
  }

  // ── 详细说明：鼠标停 0.35 秒或键盘移到卡上就出，贴在卡上方（放不下放下方）；读屏读的是卡里那段同样的字 ──
  function detailHTML(c) {
    function row(k) { return '<dt>' + esc(t('home.detail.' + k)) + '</dt><dd>' + esc(t('home.card.' + c.id + '.' + k)) + '</dd>'; }
    return '<b>' + esc(t('home.card.' + c.id + '.name')) + '</b><dl>' + row('what') + row('need') + row('time') + '</dl><p>' + esc(t(goKey(c))) + '</p>';
  }
  function showDetail(btn) {
    var c = cardOf(btn.dataset.hmCard), d = $('hm-detail'); if (!c || !d) return;
    detailFor = btn; d.innerHTML = detailHTML(c); d.hidden = false;
    var r = btn.getBoundingClientRect(), w = d.offsetWidth, h = d.offsetHeight, gap = 10;
    // 先放卡下面（不挡上面的模式和大字），下面放不下（会压到说话框）再放上面
    var dock = document.getElementById('dock'), floor = dock ? dock.getBoundingClientRect().top : innerHeight;
    var x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), innerWidth - w - 8), y = r.bottom + gap;
    if (y + h > floor - 4) y = Math.max(48, r.top - h - gap);
    d.style.left = Math.round(x) + 'px'; d.style.top = Math.round(y) + 'px';
  }
  function hideDetail() { clearTimeout(hoverTimer); detailFor = null; var d = $('hm-detail'); if (d) d.hidden = true; }

  // ── 停着的轻提示：首页、窗口在前台、说话框空着、没开着弹层，20 秒里没打字没点没滚动就出一次；一动就收；这次打开只出一次 ──
  function quiet() {
    if (!opt.home() || document.hidden || !(focusAssumed || document.hasFocus())) return false;
    var say = $('say'); if (say && say.value.trim()) return false;
    return ![].some.call(document.querySelectorAll('[aria-modal="true"], dialog[open], .pp-pop:not([hidden]), .fb-panel'), function (n) { return n.getClientRects().length > 0; });
  }
  function arm() {
    clearTimeout(idle.timer);
    if (idle.done || !opt || !opt.home()) return;
    idle.timer = setTimeout(function () { if (quiet()) nudge(); else arm(); }, IDLE_MS);
  }
  function nudge() {
    var g = $('hm-grid'), p = $('hm-idle'); if (!g || !p) return;
    idle.shown = true; idleOver();
    p.textContent = t('home.idle'); p.classList.add('on'); g.classList.add('hm-wave');
  }
  function unnudge() {
    var g = $('hm-grid'), p = $('hm-idle');
    if (idle.shown) { idle.shown = false; if (p) { p.classList.remove('on'); p.textContent = ''; } }
    if (g) g.classList.remove('hm-wave');
  }
  function acted() { if (idle.shown) unnudge(); arm(); }

  // 封面还没放进来或读不出：藏起坏图标，只留这个模式的底色
  function wireCovers() { [].forEach.call(document.querySelectorAll('.hm-cv img:not([data-w])'), function (img) { img.dataset.w = '1'; img.addEventListener('error', function () { img.classList.add('gone'); }); if (img.complete && !img.naturalWidth) img.classList.add('gone'); }); }
  function pick(m, focus) {
    if (MODES.indexOf(m) < 0) return;
    var changed = m !== cur; cur = m; save(); hideDetail(); if (changed) clearDone();
    if (changed) { clearChoice(true); var top = $('hmTop'), below = $('hmBelow'); if (top) top.innerHTML = topHTML(); if (below) below.innerHTML = belowHTML(); paintConnect(); wireCovers(); }
    if (m === 'gen' && changed) checkReady();
    if (focus) { var tab = $('hm-tab-' + m); if (tab) tab.focus(); }
    if (opt.modeChanged) opt.modeChanged(m);
  }
  // ── 先挑样式的弹层：第一项让小薇看着定（开的时候焦点就在它上面），后面每种一张会动的样片。Esc、点外面、右上角的叉都是收起，不选就什么也不做 ──
  function pickHTML(c) {
    function key(s, k) { return 'home.pick.' + c.id + '.' + s + '.' + k; }
    function words(s) { return '<span class="hm-pn">' + esc(t(key(s, 'name'))) + '</span><span class="hm-pl">' + esc(t(key(s, 'line'))) + '</span>'; }
    function film(s) {   // 系统设了「减少动画」的用不会动的那张
      var at = 'covers/' + c.id + '-' + s;
      return '<span class="hm-pv"><picture><source media="(prefers-reduced-motion: reduce)" srcset="' + at + '.jpg"><img src="' + at + '.webp" alt="" decoding="async" draggable="false"></picture></span>';
    }
    return '<div class="hm-pbox" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="hm-pt" aria-describedby="hm-ps">' +
      '<div class="hm-phd"><b id="hm-pt">' + esc(t('home.pick.' + c.id + '.title')) + '</b><button type="button" class="hm-px" data-hm-pickx aria-label="' + esc(t('home.pick.' + c.id + '.close')) + '"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>' +
      '<p class="hm-ps" id="hm-ps">' + esc(t('home.pick.' + c.id + '.sub')) + '</p>' +
      '<button type="button" class="hm-pi hm-pauto" data-hm-pick="' + c.picks[0] + '"><svg class="ic" viewBox="0 0 24 24" aria-hidden="true">' + ICON.gen + '</svg><span class="hm-pw">' + words(c.picks[0]) + '</span></button>' +
      '<ul class="hm-plist">' + c.picks.slice(1).map(function (s) { return '<li><button type="button" class="hm-pi" data-hm-pick="' + s + '">' + film(s) + words(s) + '</button></li>'; }).join('') + '</ul>' +
      '<p class="hm-pmore">' + esc(t('home.pick.' + c.id + '.more')) + '</p></div>';
  }
  function openPick(c) {
    if (!document.createElement || !document.body || !document.body.appendChild) return false;
    closePick();
    var box = document.createElement('div'), from = document.activeElement;
    box.className = 'hm-pick'; box.id = 'hm-pick'; box.innerHTML = pickHTML(c); document.body.appendChild(box);
    picking = {card: c, box: box, from: from}; pickAt = Date.now();
    box.addEventListener('mousedown', function (e) { if (e.target === box) closePick(true); });
    box.addEventListener('keydown', function (e) {
      if (e.repeat && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); return; }   // 在卡片上按住回车不放：不能接着替用户挑
      var all = [].slice.call(box.querySelectorAll('button')), i = all.indexOf(document.activeElement);
      if (e.key === 'Tab') { e.preventDefault(); all[(Math.max(i, e.shiftKey ? 0 : -1) + (e.shiftKey ? all.length - 1 : 1)) % all.length].focus(); return; }   // 焦点不跑到弹层底下去
      var items = all.filter(function (b) { return b.dataset.hmPick; }), k = items.indexOf(document.activeElement), n = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[e.key];
      if (n && k >= 0) { e.preventDefault(); items[(k + n + items.length) % items.length].focus(); }
    });
    var first = box.querySelector('[data-hm-pick]'); if (first) first.focus({preventScroll: true});
    return true;
  }
  function closePick(back) {
    if (!picking) return;
    var p = picking; picking = null; pickAt = Date.now(); p.box.remove();
    if (!back) return;
    var card = p.from && p.from.isConnected ? p.from : document.querySelector('[data-hm-card="' + p.card.id + '"]');   // 弹层开着时首页重画过：原来那张卡换了一个
    if (card && card.focus) card.focus({preventScroll: true});
  }
  // 双击的第二下：弹层刚开半秒内点的都不算，刚关那一下也不漏到底下的卡片上。只管人点的；挑好以后软件自己去点选文件的框，不能拦
  function early(e) { if (!e.isTrusted) return false; var gone = Math.abs(Date.now() - pickAt); return gone < (picking ? 500 : 250) || e.detail > 1 && gone < 1000; }
  function picked(style) { var c = picking && picking.card; if (!c || c.picks.indexOf(style) < 0) return; closePick(); start(c, style); }
  function start(c, style) {
    hideDetail(); unnudge(); idleOver(); clearTimeout(idle.timer);
    if (c.picks && !style && openPick(c)) return;
    var previous = lastFill;
    clearChoice(true);
    if (c.preset) {
      pending = {id: c.id, name: t('home.card.' + c.id + '.name')};
      lastFill = '';
      return opt.preset(c.preset);
    }
    var s = say(c, style);
    opt.fill(s, previous); lastFill = s;
    pending = {id: c.id, name: t('home.card.' + c.id + '.name')};
    if (c.type && c.files) wantFiles = s;   // 先补话，按回车时再选素材
    else if (!c.type) opt.pickFiles();   // 不用补的先选素材，选好连同这句话一起交出去（取消了话还留在说话框里）
  }
  function clearChoice(removeTemplate) {
    var box = $('say');
    if (removeTemplate && pending && lastFill && box) {
      if (box.value === lastFill) box.value = '';
      else if (box.value.endsWith('\n' + lastFill)) box.value = box.value.slice(0, -lastFill.length - 1);
    }
    pending = null; wantFiles = '';
  }
  function choose(id) {
    var card = cardOf(id);
    if (!card || card.preset) return false;
    start(card);
    return true;
  }
  function choice() { return pending; }
  // lite.js 的 submit 问：这次回车要不要先选素材。只问一次（取消了再按回车就只发话）；用户改了秒数照样要，把说话框清空了就不要了
  function takeFiles() {
    var w = wantFiles, box = $('say'); wantFiles = '';
    return !!w && !!box && !!box.value.trim();
  }

  // 首页画出来以后由 lite.js 调：两个空槽位里没东西就画上（最近项目变了 lite.js 会重画大字那块，槽位跟着空了）
  function mount() {
    if (!opt) return;
    var top = $('hmTop'), below = $('hmBelow');
    var lost = document.activeElement === document.body || !document.activeElement;
    if (top && !top.firstChild) top.innerHTML = topHTML();
    if (below && !below.firstChild) {
      below.innerHTML = belowHTML(); paintConnect(); if (cur === 'gen' && !ready) checkReady();
      if (idle.shown) { var p = $('hm-idle'); if (p) { p.textContent = t('home.idle'); p.classList.add('on'); } }   // 提示出着时大字那块被重画：留着那句
    }
    if (lost && lastFocus) { var back = document.querySelector(lastFocus); if (back) back.focus(); }   // 重画前键盘停在模式或卡上：放回原处
    wireCovers();
    if (!$('hm-detail')) { var d = document.createElement('div'); d.id = 'hm-detail'; d.className = 'hm-detail'; d.hidden = true; d.setAttribute('aria-hidden', 'true'); document.body.appendChild(d); }
    if (!idle.timer && !idle.done) arm();
  }
  function home(on) { if (!on) { clearChoice(); closePick(); hideDetail(); clearTimeout(idle.timer); idle.timer = null; unnudge(); } else if (!idle.done && !idle.timer) arm(); }

  function attach(o) {
    if (opt || !o) return;
    opt = o; load();
    ['mousedown', 'click'].forEach(function (ev) { document.addEventListener(ev, function (e) { if (early(e)) { e.preventDefault(); e.stopPropagation(); } }, true); });
    document.addEventListener('keydown', function (e) { if (picking && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closePick(true); } }, true);   // 焦点在哪儿都收得掉
    document.addEventListener('click', function (e) {
      if (justDone && !(e.target.closest && e.target.closest('#hm-connect'))) clearDone();   // 用 click 不用按下：按下就收，下面的卡会上移，这一下就点空了
      var m = e.target.closest && e.target.closest('[data-hm-mode]'); if (m) { pick(m.dataset.hmMode); return; }
      if (picking) {
        var s = e.target.closest && e.target.closest('[data-hm-pick]'); if (s) { picked(s.dataset.hmPick); return; }
        if (e.target.closest && e.target.closest('[data-hm-pickx]')) { closePick(true); return; }
      }
      var c = e.target.closest && e.target.closest('[data-hm-card]'); if (c) { var card = cardOf(c.dataset.hmCard); if (card) start(card); return; }
      var l = e.target.closest && e.target.closest('[data-hm-link]'); if (l) connect(l.dataset.hmLink, l.dataset.q != null && opt.qOf ? opt.qOf(l.dataset.q) : null);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && detailFor) { hideDetail(); return; }
      var tab = e.target.closest && e.target.closest('.hm-tab'); if (!tab) return;
      var i = MODES.indexOf(tab.dataset.hmMode), n = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? MODES.length - 1 : null;
      if (n == null) return; e.preventDefault(); pick(MODES[(n + MODES.length) % MODES.length], true);
    });
    document.addEventListener('mouseover', function (e) {
      var c = e.target.closest && e.target.closest('.hm-card'); if (!c || c === detailFor) return;
      clearTimeout(hoverTimer); hoverTimer = setTimeout(function () { if (c.matches(':hover')) showDetail(c); }, 350); acted();
    });
    document.addEventListener('mouseout', function (e) { var c = e.target.closest && e.target.closest('.hm-card'); if (c && !c.contains(e.relatedTarget)) { clearTimeout(hoverTimer); if (detailFor === c && document.activeElement !== c) hideDetail(); } });
    document.addEventListener('focusin', function (e) {
      var tab = e.target.closest && e.target.closest('[data-hm-mode],[data-hm-card]');
      lastFocus = tab ? (tab.dataset.hmMode ? '[data-hm-mode="' + tab.dataset.hmMode + '"]' : '[data-hm-card="' + tab.dataset.hmCard + '"]') : null;
    });
    document.addEventListener('focusin', function (e) { var c = e.target.closest && e.target.closest('.hm-card'); if (c && c.matches(':focus-visible')) showDetail(c); else if (detailFor && !c) hideDetail(); });
    document.addEventListener('focusout', function (e) { if (detailFor && e.target === detailFor) hideDetail(); });
    ['keydown', 'pointerdown', 'wheel', 'input'].forEach(function (ev) { document.addEventListener(ev, acted, true); });
    document.addEventListener('beforeinput', function (e) {
      var box = e.target;
      if (pending && box && box.id === 'say' && box.selectionStart === 0 && box.selectionEnd === box.value.length) clearChoice();
    });
    document.addEventListener('input', function (e) { if (e.target && e.target.id === 'say' && !e.target.value.trim()) clearChoice(); });
    document.addEventListener('visibilitychange', function () { if (!document.hidden) arm(); });
    window.addEventListener('focus', function () { arm(); if (cur === 'gen' && opt.home()) checkReady(); });   // 在设置里接好了回来，卡跟着收
    window.addEventListener('resize', hideDetail);
    if (/[?&]check=1(&|$)/.test(location.search)) root.LiteHome.debug = {
      modes: function () { return MODES.slice(); }, pick: pick, mode: function () { return cur; },
      hover: function (i) { var cs = document.querySelectorAll('.hm-card'); if (i < 0 || !cs[i]) hideDetail(); else showDetail(cs[i]); },
      idleNow: function () { idle.done = false; nudge(); }, idleShown: function () { return idle.shown; }, idleDone: function () { return idle.done; },
      reset: function () { try { sessionStorage.removeItem(IDLE_KEY); } catch (e) {} unnudge(); idle.done = false; idle.shown = false; clearTimeout(idle.timer); idle.timer = null; later = false; arm(); },
      setReady: function (r) { ready = r; paintConnect(); }, assumeFocus: function (on) { focusAssumed = !!on; }, count: function (m) { return CARDS[m].length; }
    };
  }
  // 对话里成员问「接生成服务」：认得出就画成接入卡，认不出回 null（照普通问话画）
  function questionCard(q, busy) {
    if (!opt || !q || !GEN.test(String(q.text || ''))) return null;
    return '<div class="card soft hm-connect hm-inchat" data-kind="gen-connect"><div class="q">' + esc(String(q.text).replace(GEN, '').trim()) + '</div>' + (busy ? '' : connectInner(q)) + '</div>';
  }

  root.LiteHome = {attach: attach, mount: mount, home: home, mode: function () { return cur; }, takeFiles: takeFiles, choice: choice, choose: choose, clearChoice: clearChoice, modes: MODES, cards: CARDS, questionCard: questionCard, GEN: GEN};
})(window);
