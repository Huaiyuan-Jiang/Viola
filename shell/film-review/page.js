/* 审片页：盖在对话上的一层。大画面放片子，停下写一句、圈一块、选一段，攒好一次交给小薇；改完回到同一处，每条标改了没有，能和上一版对着看。
   只管画和点。存东西、交出去、比新旧都在主进程（host.cjs），这里经 opt.api 叫：open、save、edit、picture、remove、send、settle。
   放片子的那一层是 opt.player（film-player.js 的 <video>）；自查时换成画出来的片子，这里一行不用改。
   里头一律用第几帧算，记下去的时候才换成秒；一段是 [a, b]，b 那一帧算在里面。字全在 words.js，按编号取，【】里依次换成数；时间怎么写、改了几条怎么说和对话里的卡用同一份（cards.js，先加载）。 */
(function (root) {
  'use strict';
  var clamp = function (v, a, b) { return Math.max(a, Math.min(b, v)); };
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); };
  var ICON = {play: '<path d="M7 5l12 7-12 7z"/>', pause: '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>', left: '<path d="M15 5l-7 7 7 7"/>',
    loop: '<path d="M5 11V9a3 3 0 0 1 3-3h10M15 3l3 3-3 3M19 13v2a3 3 0 0 1-3 3H6M9 21l-3-3 3-3"/>'};
  Object.keys(ICON).forEach(function (k) { ICON[k] = '<svg class="fr-ic" viewBox="0 0 24 24" aria-hidden="true">' + ICON[k] + '</svg>'; });
  // 每种结果：标记用哪句、什么颜色
  var MARK = {yes: ['d2', 'var(--fr-ok)'], no: ['d3', 'var(--fr-no)'], same: ['d4', 'var(--fr-warn)'], claimed: ['d11', 'var(--fr-t2)'], unsaid: ['d13', 'var(--fr-t2)']};
  // 标记下面多说的那句（compare.cjs 的 say）
  var SAY = {same: 'd5', box: 'd6', tiny: 'd7', still: 'd8', sound: 'd9', picture: 'd10', unchecked: 'd12', unsaid: 'd14', nofilm: 'd24'};
  var SHOT = 1920, STRIP = 54, HANDLE = 7;   // 存下的那张图最长边；进度条画面多高；离镜头换的地方几个像素以内吸过去

  root.FilmReview = function (opt) {
    var W = opt.text, api = opt.api, say = root.FilmCards.say, S = null, V = {}, seq = 0, turn = 0, hand = Promise.resolve(), wrote = 0, from = null, left = {}, half = {}, veil = false, shelf = [], aside = opt.aside || {get: function () { return shelf; }, set: function (x) { shelf = x; }};
    var T = function (k) { var a = [].slice.call(arguments, 1); return root.FilmCards.fill.apply(null, [W[k]].concat(a)); };

    var box = document.createElement('section'); box.className = 'fr hide'; box.tabIndex = -1; box.setAttribute('aria-label', T('b32'));
    box.innerHTML = '<header class="fr-head"><button class="fr-back" data-do="back">' + ICON.left + esc(T('b1')) + '</button><b class="fr-name"></b><select class="fr-pick hide" aria-label="' + esc(T('b36')) + '"></select><span class="fr-sub"></span></header>' +
      '<div class="fr-left"><div class="fr-stage"><div class="fr-which hide" role="group"></div><div class="fr-pic"><div class="fr-new"></div><div class="fr-old hide"></div><div class="fr-ring hide"></div>' +
      '<span class="fr-side hide" style="left:10px"></span><span class="fr-side hide" style="right:10px"></span><div class="fr-wipe hide"><i></i></div><div class="fr-big">' + ICON.play + '</div></div></div>' +
      '<div><div class="fr-bar"><button class="fr-pp" data-do="pp"></button><span class="fr-tm"></span><span class="fr-no"></span><span class="fr-sp"></span><span class="fr-loop"></span><button class="fr-mk fr-all hide" data-do="all">' + esc(T('b15')) + '</button><button class="fr-mk fr-from" data-do="mark"></button></div>' +
      '<div class="fr-strip"><div class="fr-ruler"></div><div class="fr-th"><canvas></canvas><div class="fr-dim"></div><div class="fr-dim"></div></div><div class="fr-sel hide"><span class="fr-lb"></span><span class="fr-hd a" tabindex="0" role="slider" aria-label="' + esc(T('b30')) + '"></span><span class="fr-hd b" tabindex="0" role="slider" aria-label="' + esc(T('b31')) + '"></span></div><div class="fr-pins"></div><div class="fr-line"><i></i></div></div></div>' +
      '<div><div class="fr-write"><span class="fr-chip"></span><input class="fr-text" autocomplete="off" maxlength="2000"><button class="fr-btn soft sm" data-do="keep">' + esc(T('b10')) + '</button></div><div class="fr-hint" role="status"></div></div></div>' +
      '<aside class="fr-right"><div class="fr-top"><b></b><span></span></div><div class="fr-list"></div><div class="fr-end"><div class="fr-how"></div><button class="fr-btn lime fr-main"></button></div></aside>';
    opt.root.appendChild(box);
    var $ = function (s) { return box.querySelector(s); }, $$ = function (s) { return Array.prototype.slice.call(box.querySelectorAll(s)); };
    var pic = $('.fr-pic'), ringEl = $('.fr-ring'), strip = $('.fr-strip'), th = $('.fr-th'), selEl = $('.fr-sel'), text = $('.fr-text'), dims = $$('.fr-dim'), side = $$('.fr-side');
    $('.fr-which').innerHTML = T('d1').split('／').map(function (w, i) { return '<button data-do="view" data-k="' + ['old', 'new', 'both'][i] + '">' + esc(w.trim()) + '</button>'; }).join('');
    side[0].textContent = T('d1').split('／')[0].trim(); side[1].textContent = T('d1').split('／')[1].trim();
    var pick = $('.fr-pick');
    // 这个项目里有两条以上成片：片名换成下拉，能换着看
    function others() {
      if (!api.films) return; var rel = S.rel, me = seq;
      api.films(rel).then(function (list) {
        if (me !== seq || !S) return; if (!list.some(function (x) { return x.id === rel; })) list.unshift({id: rel, rel: S.page.video, drafts: 0});
        var short = function (x) { return x.rel.split('/').pop().replace(/\.[^.]+$/, ''); };
        pick.innerHTML = list.map(function (x) {
          var twice = list.filter(function (y) { return short(y) === short(x); }).length > 1;
          return '<option value="' + esc(x.id) + '">' + esc((twice ? x.rel : short(x)) + (x.drafts ? '（' + T('a10', x.drafts) + '）' : '')) + '</option>';
        }).join(''); pick.value = rel; named(list.length > 1);
      }, function () {});
    }
    function named(many) { pick.classList.toggle('hide', !many); $('.fr-name').classList.toggle('hide', !!many); }
    pick.addEventListener('change', function () {
      var to = pick.value; pick.blur(); if (!S || to === S.rel) return;
      open(to).catch(function (e) { if (!S) return; pick.value = S.rel; S.tip = String(opt.why && opt.why(e) || e.message); hint(); });
    });
    text.placeholder = T('b7'); text.setAttribute('aria-label', T('b7')); $('.fr-from').title = T('b33'); $('.fr-back').title = T('b34'); $('.fr-new').title = T('c12'); th.title = T('c13');

    // ── 时间：全页四舍五入到 0.1 秒，长短照写着的两头相减，不会一处写 8.8 一处写 8.9 ──
    var fps = function () { return V.new.fps; }, tenth = function (f, v) { return Math.round(f / (v || shown()).fps * 10); };
    function clock(f, v) { return say(tenth(f, v)); }
    function lasts(R, v) { return ((tenth(R.b + 1, v) - tenth(R.a, v)) / 10).toFixed(1); }
    function when(n, v) { return n.b == null ? T('b8', clock(n.a, v)) : T('b9', clock(n.a, v), clock(n.b + 1, v)); }
    function span(n, v) { return n.b == null ? clock(n.a, v) : T('b9', clock(n.a, v), clock(n.b + 1, v)).replace(/^\S+\s+/, ''); }

    // ── 哪一版、哪一条 ──
    function shown() { return S.look && S.look.did && S.view === 'old' && V.old ? V.old : V.new; }
    // 一条意见在这一版里是第几帧到第几帧；只记了一刻的，前后各带一秒
    function whereIs(n, v) { return n.did && v === V.new ? n.now : n; }
    function lookRange(v) {
      if (!S.look) return null; var p = whereIs(S.look, v), one = p.b == null, pad = Math.round(v.fps);
      return {a: clamp(one ? p.a - pad : p.a, 0, v.len - 1), b: clamp(one ? p.a + pad - 1 : p.b, 0, v.len - 1)};
    }
    function lookFrame(v) { return frameOf(S.look, v); }
    function frameOf(n, v) { var p = whereIs(n, v), f = n.box ? p.a + Math.round((n.box.f - n.a) * (n.did && v === V.new ? v.fps / (V.old_fps || v.fps) : 1)) : p.a; return clamp(f, 0, v.len - 1); }
    function range() { return S.marking != null ? null : S.sel || (S.look ? lookRange(shown()) : null); }
    function pair() { return S.look && S.look.did && V.old && S.look.st !== 'no' && S.look.st !== 'unsaid'; }
    // 两版这一段一样长、也不是整段没了，才能左右对着看
    function even() { var a = pair() && lookRange(V.old), b = a && lookRange(V.new); return !!a && S.look.now.cut !== 'all' && Math.abs((a.b - a.a) / V.old.fps - (b.b - b.a) / V.new.fps) < 0.02; }
    // 这一版的第 f 帧，另一版里对着的是哪一帧
    function across(f, from, to) { var A = lookRange(from), B = lookRange(to); return clamp(B.a + Math.round((f - A.a) / from.fps * to.fps), B.a, B.b); }
    function moment() { return !S.sel && !!S.look && S.look.b == null; }

    // ── 打开、关上 ──
    // 还不知道片子在不在、项目也还没开好，先盖上：只有片名和「回到对话」
    function cover(name) { if (S) return; veil = true; named(false); box.classList.add('wait'); $('.fr-name').textContent = name; $('.fr-sub').textContent = ''; box.classList.remove('hide'); }
    function uncover() { if (veil && !S) box.classList.add('hide'); veil = false; }
    async function open(rel) {
      var mine = ++turn; stash(); await flush(); if (mine !== turn) return; var me = ++seq, count = wrote, page = await api.open(rel, {left: halves(rel)}); if (me !== seq) return;
      if (page.missing || !page.url) throw Error(T('e2'));
      drop(); V.old_fps = null; if (!S) from = document.activeElement;
      S = {rel: page.video, page: page, pos: 0, playing: false, view: 'new', wipe: 0.5, sel: null, box: null, pin: null, marking: null, re: null, look: null, tip: '', gone: null, dead: {}, edit: null, seen: false, draft: [], round: null};
      // 片子还没读出来的那一会儿，只写它自己的片名，上一条片子的画面和意见先盖住，不闪一下
      box.classList.add('wait'); named(false); $('.fr-name').textContent = page.film ? page.film.name : page.name; $('.fr-sub').textContent = '';
      box.classList.remove('hide'); text.value = ''; if (opt.under) opt.under.inert = true; box.focus({preventScroll: true});
      // 先收在手里，确认还是这一次打开的才换上：读到一半用户已经换了一条的，读好了就关掉，不顶掉正看着的那条
      var made; try { made = await film(page.url, page.film, page.cuts, '.fr-new'); } catch (e) { if (me === seq) { close(); throw e; } return; }
      if (me !== seq) { putAway(made); return; }
      V.new = made;
      if (page.old && page.last) { V.old_fps = page.old.fps || fps(); try { made = await film(page.old.url, page.old, page.old.cuts, '.fr-old'); } catch (e) { made = null; } if (me !== seq) { if (made) putAway(made); return; } V.old = made; }
      take(page); box.classList.remove('wait'); others(); size(); if (S.round) see(S.round.notes[0], true); else paint(); faces(); mend();
      var w = left[S.rel]; if (w) {
        stop(); S.look = null; S.view = 'new';
        // 同名的已经换成新的一版：字照样在，停在同一秒；圈是照原来那一版的画面画的，不带过来
        if (same(w.v, page.version)) put(w); else { text.value = w.text; var a = frameAt(w.t), b = w.end_t == null ? a : clamp(frameAt(w.end_t) - 1, a, V.new.len - 1); S.pos = a; if (b - a > 1) S.sel = {a: a, b: b}; else S.pin = a; } paint();
      }
      var h = half[S.rel]; if (h && find(h.id)) { delete half[S.rel]; S.edit = h.id; S.words = h; list(); }
      if (page.broken || page.missed != null) { S.tip = page.broken ? T('e4') : sad(page.missed); S.warned = !page.broken; hint(); } hands(); if (count !== wrote) changed();   // 打开的工夫别的片子上那一句才存完：没交的几条再看一眼
    }
    // 换项目了：点了「开始审片」、页面还没出来的那一次不要了，不然随后会盖到另一个项目上
    function cancel() { turn++; if (!S) seq++; }
    async function film(url, f, cuts, where) {
      var p = opt.player(url), got; $(where).appendChild(p.el);
      try { got = await p.ready(f && f.fps, f && f.seconds); } catch (e) { p.end(); throw Error(T('e2')); }
      var quit, shut = new Promise(function (ok, bad) { quit = function () { bad(Error('关了')); }; }), v = {quit: quit, p: p, url: url, fps: got.fps, w: got.w, h: got.h, len: Math.max(1, Math.round(got.seconds * got.fps)), line: Promise.resolve()}; shut.catch(function () {});
      // 取某一帧画出来（进度条的小图、存下的那张）：另开一个看不见的，排着队来，不动正看着的画面。
      // 页面关了就不等了：那个看不见的跟着关掉，它再也不会说「打开好了」，等着它的那一句会一直存不下去
      v.pick = function (n, draw) {
        var one = v.line.then(async function () { if (v.off) throw Error('关了'); if (!v.g) { v.g = opt.player(url); v.g_ok = v.g.ready(v.fps, got.seconds); } try { await v.g_ok; } catch (e) { if (v.g) v.g.end(); v.g = null; throw e; } await v.g.seek(n); if (v.off) throw Error('关了'); return draw(v.g); });
        v.line = one.catch(function () {}); return Promise.race([one, shut]);
      };
      v.cuts = (cuts || []).map(function (t) { return Math.round(t * v.fps); }).filter(function (x) { return x > 0 && x < v.len; });
      p.on(function (n) { if (S && S.playing && shown() === v) moved(n); }, function () { if (S && S.playing && shown() === v) moved(v.len - 1, true); });
      return v;
    }
    // 主进程给的意见换成帧。圈的那一刻没单独记的，算这一条的开头
    function note(n, v, did) {
      var r = function (t) { return Math.max(0, Math.floor(t * v + 0.05)); }, a = r(n.t), b = n.end_t == null ? null : Math.max(a, r(n.end_t) - 1);
      return {id: n.id, a: a, b: b, text: n.text, did: !!did, box: Array.isArray(n.box) ? {r: n.box, f: n.box_t == null ? a : r(n.box_t), size: n.size} : null, pic: n.frame ? opt.url(n.frame) : ''};
    }
    function take(page) {
      // 正在改、改过了还没存下的那一条，别的几条交成了它也不走：框里是新的字，还没交（given 是它原来那句已经交了）
      var e = dirty(), mine = e ? e.id : half[S.rel] && half[S.rel].id; S.page = page; S.waiting = page.waiting; S.final = !!page.final;
      S.draft = page.notes.filter(function (n) { return (!n.sent || n.id === mine) && !S.dead[n.id] && (n.version && page.version ? same(n.version, page.version) : !n.old); }).map(function (n) { var x = note(n, fps()); x.given = !!n.sent; return x; }).sort(function (x, y) { return x.a - y.a; });
      var L = page.last; S.round = L && L.answers ? {id: L.id, notes: L.notes.map(function (n, i) {
        var o = note(n, V.old_fps || L.film.fps || fps(), true), at = page.old && page.old.at[i] || {t: n.t, end_t: n.end_t}, m = L.marks && L.marks[i], g = L.answers[i] || {};
        o.now = note({t: at.t, end_t: at.end_t}, fps()); o.now.cut = at.cut || null; o.n = n.n || i + 1; o.round = n.round || L.id;
        o.st = m ? m.mark : g.did === false ? 'no' : g.did ? 'claimed' : 'unsaid'; o.say = m ? m.say : null; o.still = m && m.seen && m.seen.still; o.why = g.why || ''; return o;
      })} : null;
    }
    function same(a, b) { return a.size === b.size && a.mtime === b.mtime; }   // 是不是同一份：同名的片子会被新出的换掉，记下的意见跟着打开时看的那一份
    function putAway(v) { v.off = true; v.quit(); v.p.end(); if (v.g) v.g.end(); }
    function drop() { ['new', 'old'].forEach(function (k) { if (V[k]) putAway(V[k]); V[k] = null; }); if (S) { clearTimeout(S.turn); clearTimeout(S.later); } }
    // 还没存完的几样，关了页面、换了片子也接着存
    function doing(p) { var done = function () {}; hand = Promise.all([hand, p.then(done, done)]); return p; }
    // 框里打了一半的、选好的那一段：回对话再进来还在。只留在这次开着的软件里。
    // 改到一半没按回车的那一条先替用户存下，没存成就留着，再打开还在框里
    function stash() { if (!S || !V.new) return; var rel = S.rel, e = dirty(); if (e) { half[rel] = e; doing(api.edit(rel, e.id, e.v.trim())).then(function () { if (half[rel] === e) delete half[rel]; }, function () {}); } var w = typing(); if (w.text.trim()) left[S.rel] = w; else delete left[S.rel]; }
    // 框里正写着的这一句、说的是哪一处。按了回车还没存完的那句排在前面
    function typing() { var w = S.saving; return w ? Object.assign({}, w, {text: w.text + text.value}) : {v: S.page.version, t: (S.sel ? S.sel.a : S.pin == null ? S.pos : S.pin) / fps(), end_t: S.sel ? (S.sel.b + 1) / fps() : null, text: text.value, pos: S.pos, sel: S.sel, box: S.box, box_t: S.box ? S.box.f / fps() : null, size: [V.new.w, V.new.h], pin: S.pin, re: S.re}; }
    function put(w) { ['pos', 'sel', 'box', 'pin', 're'].forEach(function (k) { S[k] = w[k]; }); text.value = w.text; }
    // 别的片子上写了一半的那几句：是在哪一份上写的、说的是哪一刻。开这一条时顺便问一声，哪一份已经不在原处了（那边再也点不进去，这半句要在这里拿出来）
    function halves(rel) { return Object.keys(left).filter(function (k) { return k !== rel; }).map(function (k) { var w = left[k]; return {rel: k, size: w.v.size, mtime: w.v.mtime, t: w.t, end_t: w.end_t, box_t: w.box_t}; }); }
    function frameAt(t) { return clamp(Math.floor(t * V.new.fps + 0.05), 0, V.new.len - 1); }
    function close() { stash(); flush(); seq++; drop(); S = null; veil = false; box.classList.add('hide'); if (opt.under) opt.under.inert = false; if (from && from.isConnected) from.focus({preventScroll: true}); from = null; if (opt.closed) opt.closed(); }

    function clear() { S.sel = null; S.box = null; S.pin = null; S.marking = null; S.re = null; S.lost = false; }
    // 不再看着上一轮那条了：正停在旧的那一版上，就换到这一版的同一处
    function away() { if (!S.look) return; if (S.view !== 'new') stop(); if (shown() !== V.new) S.pos = S.pos === lookFrame(V.old) ? lookFrame(V.new) : across(S.pos, V.old, V.new); S.look = null; S.view = 'new'; }
    // 正看着上一轮的某一条、也停在那一处：这时写话就是接着它说
    function onto() { var n = S.look; if (!n || !n.did || S.marking != null) return null; var R = lookRange(shown()); return S.pos >= R.a && S.pos <= R.b ? n : null; }
    function again(n, here) {
      stop(); if (here) away(); clear(); if (!here) { S.look = n; S.view = 'new'; S.pos = lookFrame(V.new); S.look = null; } S.re = {round: n.round, n: n.n};
      if (n.now.b != null && n.now.cut !== 'all' && n.now.b - n.now.a > 1) { S.sel = {a: n.now.a, b: n.now.b}; S.pos = clamp(S.pos, n.now.a, n.now.b); } else S.pin = S.pos; S.tip = ''; paint(); text.focus({preventScroll: true});
    }
    function stop() { S.playing = false; clearTimeout(S.turn); S.turn = 0; V.new.p.pause(); if (V.old) V.old.p.pause(); }
    // 停下来就能直接打字：光标没在别的钮、把手上时放进写字框，输入法也接得上
    function hands() { var a = document.activeElement; if (!a || a === document.body || a === box) text.focus({preventScroll: true}); }
    function see(n, first) {
      stop(); clear(); n.looked = true; S.look = n; S.view = 'new'; S.tip = ''; S.wipe = n.box ? clamp((n.box.r[0] + n.box.r[2] / 2) / V.new.w, 0.08, 0.92) : 0.5; S.pos = lookFrame(shown());
      if (!first && n.did && (n.st === 'yes' || n.st === 'claimed') && !n.box) { S.pos = lookRange(shown()).a; paint(); go(); } else paint(); hands();
    }
    function view(k) { var was = S.playing, a = shown(), f = S.pos, on = f === lookFrame(a); stop(); S.view = k; var b = shown(); if (a !== b) S.pos = on ? lookFrame(b) : across(f, a, b); paint(); if (was) go(); }

    // ── 放 ──
    function roll() { clearTimeout(S.turn); S.turn = 0; shown().p.play(S.pos, false); if (S.view === 'both' && V.old) V.old.p.play(across(S.pos, V.new, V.old), true); }
    function go() { var R = range(), v = shown(); if (R && (S.pos < R.a || S.pos >= R.b)) S.pos = R.a; if (!R && S.pos >= v.len - 1) S.pos = 0; S.playing = true; roll(); bar(); ring(); }
    function toggle() { if (S.playing) { stop(); place(); bar(); ring(); hands(); } else go(); }
    function moved(n, end) {
      var R = range(), v = shown(); if (S.turn && !end) return; S.pos = clamp(n, 0, v.len - 1);
      if (R && (n >= R.b || end)) {   // 只放这一段：到了最后一帧就往回跳，跳的工夫画面还停在这一帧，外面的一帧不露
        S.pos = R.b; head(); clearTimeout(S.turn); S.turn = setTimeout(function () { S.turn = 0; if (!S || !S.playing) return; var r = range(); if (r) S.pos = r.a; roll(); head(); }, end || n > R.b ? 0 : 200 / v.fps); return;
      }
      if (end) { stop(); if (v === V.new && !S.seen) { S.seen = true; list(); } if (S.marking != null) { grow(); mark(); return; } bar(); hands(); }
      else if (S.view === 'both' && V.old) V.old.p.near(across(S.pos, V.new, V.old));
      if (S.marking != null) grow(); head();
    }
    function step(d) { stop(); var R = S.marking == null && S.sel || null; S.pos = clamp(S.pos + d, R ? R.a : 0, R ? R.b : shown().len - 1); if (S.marking != null) grow(); paint(); hands(); }
    function place() { if (S.playing) return; shown().p.seek(S.pos); if (S.view === 'both' && V.old) V.old.p.seek(across(S.pos, V.new, V.old)); }

    // ── 画面：点一下放、停；按住拖就是圈 ──
    function size() {
      if (!S || !V.new) return; var st = $('.fr-stage').getBoundingClientRect(), k = Math.min((st.width - 4) / V.new.w, (st.height - 4) / V.new.h);
      if (k > 0) { pic.style.width = Math.floor(V.new.w * k) + 'px'; pic.style.height = Math.floor(V.new.h * k) + 'px'; } S.key = ''; paint();
    }
    function screen() {
      var both = S.view === 'both' && !!V.old, old = shown() === V.old; $('.fr-old').classList.toggle('hide', !both && !old); $('.fr-old').style.clipPath = both ? 'inset(0 ' + (100 - S.wipe * 100) + '% 0 0)' : ''; $('.fr-wipe').classList.toggle('hide', !both); $('.fr-wipe').style.left = S.wipe * 100 + '%'; side.forEach(function (x) { x.classList.toggle('hide', !both); });
    }
    function ring() {
      var n = S.look, b = S.drag && S.drag.r ? S.drag.r : S.box && S.box.f === S.pos ? S.box.r : n && n.box && !S.playing && S.pos === lookFrame(shown()) ? n.box.r : null; ringEl.classList.toggle('hide', !b); if (!b) return;
      var k = pic.clientWidth / V.new.w; ringEl.style.left = b[0] * k - 3 + 'px'; ringEl.style.top = b[1] * k - 3 + 'px'; ringEl.style.width = b[2] * k + 6 + 'px'; ringEl.style.height = b[3] * k + 6 + 'px';
    }
    function at(e) { var r = pic.getBoundingClientRect(); return [clamp((e.clientX - r.left) / r.width, 0, 1) * V.new.w, clamp((e.clientY - r.top) / r.height, 0, 1) * V.new.h]; }
    pic.addEventListener('pointerdown', function (e) { if (!V.new || e.button || e.target.closest('.fr-wipe')) return; pic.setPointerCapture(e.pointerId); S.drag = {p: at(e), x: e.clientX, y: e.clientY}; e.preventDefault(); });
    pic.addEventListener('pointermove', function (e) {
      var d = S && S.drag; if (!d || !d.on && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 6) return;
      if (!d.on) { d.on = true; stop(); away(); place(); bar(); screen(); }
      var q = at(e), x = Math.floor(Math.min(d.p[0], q[0])), y = Math.floor(Math.min(d.p[1], q[1])); d.r = [x, y, Math.min(V.new.w, Math.ceil(Math.max(d.p[0], q[0]))) - x, Math.min(V.new.h, Math.ceil(Math.max(d.p[1], q[1]))) - y]; ring();
    });
    pic.addEventListener('pointerup', function () {
      var d = S && S.drag; if (!d) return; S.drag = null; if (!d.on) { toggle(); return; }
      if (d.r && d.r[2] > 12 && d.r[3] > 12) { S.box = {r: d.r, f: S.pos}; S.lost = false; if (!S.sel) S.pin = S.pos; S.tip = T(S.sel ? 'c9' : 'c8'); (function (b) { shot(b.f, b.r, 240).then(function (g) { b.pic = g.url; if (S && S.box === b) chip(); }, function () {}); })(S.box); text.focus({preventScroll: true}); } paint();
    });
    pic.addEventListener('pointercancel', function () { if (S) { S.drag = null; paint(); } });
    var wipe = $('.fr-wipe'); wipe.addEventListener('pointerdown', function (e) { this.setPointerCapture(e.pointerId); S.wiping = true; e.stopPropagation(); e.preventDefault(); });
    wipe.addEventListener('pointermove', function (e) { if (S && S.wiping) { var r = pic.getBoundingClientRect(); S.wipe = clamp((e.clientX - r.left) / r.width, 0.02, 0.98); screen(); } });
    ['pointerup', 'pointercancel'].forEach(function (k) { wipe.addEventListener(k, function (e) { if (S) S.wiping = false; e.stopPropagation(); }); });

    // ── 选一段：拖、两头再调、放着按一下记开头再按一下记结尾、点两下选整个镜头 ──
    function grow() { S.sel = {a: Math.min(S.marking, S.pos), b: Math.max(S.marking, S.pos)}; selbox(); chip(); }
    function mark() {
      if (S.marking == null) { away(); S.box = null; S.pin = null; S.marking = S.pos; S.tip = T('c6', clock(S.pos)); grow(); paint(true); return; }
      var s = S.sel; S.marking = null; stop(); if (s.b - s.a < 2) { S.sel = null; S.tip = T('c7'); paint(); return; } picked();
    }
    function picked() { stop(); lost(); S.pos = S.box ? S.box.f : S.sel.a; S.tip = T(S.lost ? 'c10' : 'c5'); S.lost = false; paint(); text.focus({preventScroll: true}); }
    function fx(e) { var r = th.getBoundingClientRect(); return clamp(Math.floor((e.clientX - r.left) / r.width * shown().len), 0, shown().len - 1); }
    function snap(f, end) { var v = shown(), w = th.clientWidth / v.len, best = f, near = HANDLE; [0, v.len].concat(v.cuts).forEach(function (c) { var edge = end ? c - 1 : c, d = Math.abs(edge - f) * w; if (edge >= 0 && edge < v.len && d < near) { near = d; best = edge; } }); return best; }
    function seek(f) { if (S.sel && (f < S.sel.a || f > S.sel.b)) { S.lost = !!S.box; S.sel = null; S.box = null; S.tip = ''; } if (S.look) { stop(); away(); f = Math.min(f, V.new.len - 1); } S.pos = f; if (S.marking != null) grow(); if (S.playing) roll(); paint(); }
    strip.addEventListener('pointerdown', function (e) {
      if (!V.new || e.button) return; var pin = e.target.closest('.fr-pin'); if (pin) { var n = find(pin.dataset.id); if (n) see(n); return; }
      strip.setPointerCapture(e.pointerId); var hd = e.target.closest('.fr-hd'), f = fx(e), was = S.marking != null && S.playing; if (!was) stop();
      S.sd = {k: hd ? (hd.classList.contains('a') ? 'a' : 'b') : e.target.closest('.fr-ruler') || e.target.closest('.fr-line') ? 'seek' : 'sel', f: f, x: e.clientX}; if (hd) hd.focus(); else e.preventDefault(); if (S.sd.k === 'seek') seek(f);
    });
    strip.addEventListener('pointermove', function (e) {
      var d = S && S.sd; if (!d) return; var f = fx(e); if (d.k === 'seek') return seek(f);
      if (d.k === 'a') { S.sel.a = clamp(snap(f), 0, S.sel.b - 2); S.pos = S.sel.a; } else if (d.k === 'b') { S.sel.b = Math.max(snap(f, true), S.sel.a + 2); S.pos = S.sel.b; }
      else { if (!d.on && Math.abs(e.clientX - d.x) < 5) return; if (!d.on) { d.on = true; away(); S.marking = null; } var a = snap(Math.min(d.f, f)), b = Math.max(snap(Math.max(d.f, f), true), a + 2); S.sel = {a: Math.min(a, V.new.len - 3), b: Math.min(b, V.new.len - 1)}; S.pos = f >= d.f ? S.sel.b : S.sel.a; }
      place(); ring(); head(); selbox(); chip(); bar();
    });
    // 圈的那一刻不在选好的这一段里：圈拿掉，说一声。拖的工夫先不拿，松手才算
    function lost() { if (S.box && S.sel && (S.box.f < S.sel.a || S.box.f > S.sel.b)) { S.box = null; S.lost = true; } }
    function let_go() { var d = S && S.sd; if (!d) return; S.sd = null; if (d.k === 'sel' && !d.on) return seek(d.f); if (d.k === 'sel') return picked(); if (d.k !== 'seek') { S.pos = S.sel[d.k]; lost(); if (S.lost) S.tip = T('c10'); S.lost = false; paint(); } }
    strip.addEventListener('pointerup', let_go); strip.addEventListener('pointercancel', let_go);
    strip.addEventListener('dblclick', function (e) { if (!V.new || !e.target.closest('.fr-th')) return; var f = fx(e), v; away(); v = V.new; var c = [0].concat(v.cuts, [v.len]), i = 0; while (i < c.length - 2 && c[i + 1] <= f) i++; S.sel = {a: c[i], b: c[i + 1] - 1}; if (S.sel.b - S.sel.a < 2) S.sel = null; else picked(); });
    strip.addEventListener('keydown', function (e) {
      var h = e.target.closest('.fr-hd'); if (!h || !S.sel || e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return; e.preventDefault(); e.stopPropagation(); stop(); var d = (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 10 : 1), k = h.classList.contains('a') ? 'a' : 'b';
      S.sel[k] = k === 'a' ? clamp(S.sel.a + d, 0, S.sel.b - 2) : clamp(S.sel.b + d, S.sel.a + 2, V.new.len - 1); S.pos = S.sel[k]; lost(); if (S.lost) S.tip = T('c10'); S.lost = false; paint();
    });

    // ── 画 ──
    function thumbs() {
      var v = shown(), w = th.clientWidth, key = (v === V.old ? 'old' : 'new') + w; if (!w || S.key === key) return; S.key = key; var c = th.querySelector('canvas'), d = Math.min(2, root.devicePixelRatio || 1), x = c.getContext('2d'); c.width = w * d; c.height = STRIP * d; x.scale(d, d); x.fillStyle = '#16171a'; x.fillRect(0, 0, w, STRIP);
      var line = function () { x.fillStyle = 'rgba(12,12,16,.85)'; v.cuts.forEach(function (k) { x.fillRect(k / v.len * w - 1, 0, 2, STRIP); }); }, n = Math.max(1, Math.round(w / Math.max(34, STRIP * v.w / v.h))), cell = w / n; line();
      // 一格一格取，换了版、改了窗口大小、关了页面就停
      (async function () { for (var i = 0; i < n; i++) { if (!S || S.key !== key || v.off) return; await v.pick(Math.floor((i + 0.5) / n * v.len), function (p) { if (!S || S.key !== key) return; var k = Math.max(cell / v.w, STRIP / v.h), sw = cell / k, sh = STRIP / k; p.draw(x, (v.w - sw) / 2, (v.h - sh) / 2, sw, sh, i * cell, 0, cell + 1, STRIP); line(); }); } })().catch(function () {});
      var out = '', sec = v.len / v.fps, by = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800].filter(function (b) { return b / sec * w >= 64; })[0] || 3600; for (var s = 0; s < sec - by * 0.3; s += by) out += '<span style="left:' + s / sec * 100 + '%">' + say(s * 10).replace(/\.0$/, '') + '</span>'; $('.fr-ruler').innerHTML = out;
    }
    function head() { var v = shown(); $('.fr-line').style.left = S.pos / v.len * 100 + '%'; $('.fr-tm').textContent = clock(S.pos) + ' / ' + clock(v.len); $('.fr-no').textContent = T('b20', S.pos); if (!S.sel && S.pin == null && !S.look) chip(); }
    function selbox() {
      var v = shown(), n = S.look, R = S.sel || (n && (n.b != null || n.did) ? lookRange(v) : null); [selEl].concat(dims).forEach(function (x) { x.classList.toggle('hide', !R); }); if (!R) return;
      var a = R.a / v.len * 100, b = (R.b + 1) / v.len * 100; selEl.style.left = a + '%'; selEl.style.width = b - a + '%'; dims[0].style.cssText = 'left:0;width:' + a + '%'; dims[1].style.cssText = 'left:' + b + '%;right:0'; selEl.classList.toggle('look', !S.sel); selEl.style.setProperty('--sc', S.sel || !n.did ? 'var(--fr-spark)' : MARK[n.st][1]);
      $('.fr-lb').textContent = clock(R.a) + ' ' + T('b21') + ' ' + clock(R.b + 1) + '，' + lasts(R, v) + ' ' + T('b22'); $$('.fr-hd').forEach(function (h, i) { h.setAttribute('aria-valuenow', i ? R.b : R.a); h.setAttribute('aria-valuetext', clock(i ? R.b + 1 : R.a)); });
    }
    function pins() {
      var v = shown(), out = '', put = function (n, col) { var p = whereIs(n, v), b = p.b == null ? p.a : p.b; out += '<button class="fr-pin" data-id="' + esc(n.id) + '" aria-label="' + esc(n.text) + '" title="' + esc(n.text) + '" style="--pc:' + col + ';left:' + p.a / v.len * 100 + '%;width:' + (b - p.a) / v.len * 100 + '%"></button>'; };
      if (S.round) S.round.notes.forEach(function (n) { put(n, MARK[n.st][1]); }); if (v === V.new) S.draft.forEach(function (n) { put(n, 'var(--fr-spark)'); }); $('.fr-pins').innerHTML = out;
    }
    function bar() {
      var pp = $('.fr-pp'), R = range(); pp.innerHTML = S.playing ? ICON.pause : ICON.play; pp.setAttribute('aria-label', T(S.playing ? 'b24' : 'b23')); $('.fr-big').classList.toggle('hide', S.playing || S.pos > 0 || !!S.box || !!S.look || !!S.drag); $('.fr-from').textContent = T(S.marking == null ? 'b11' : 'b12'); $('.fr-from').classList.toggle('on', S.marking != null);
      $('.fr-loop').innerHTML = R ? ICON.loop + esc(T(moment() ? 'b14' : 'b13')) : ''; $('.fr-all').classList.toggle('hide', !R); var on = pair(), ok = even(); $('.fr-which').classList.toggle('hide', !on); if (on) $$('.fr-which button').forEach(function (b) { b.setAttribute('aria-pressed', String(b.dataset.k === S.view)); if (b.dataset.k === 'both') b.classList.toggle('hide', !ok); });
    }
    function chip() {
      var on = !S.sel && !S.re && onto(), n = S.sel || on && {a: on.now.b == null ? S.pos : on.now.a, b: on.now.b} || {a: S.pin == null ? S.pos : S.pin, b: null}; $('.fr-chip').innerHTML = (S.box && S.box.pic ? '<img src="' + S.box.pic + '" alt=""' + root.FilmCards.zoom(S.box.r, [V.new.w, V.new.h]) + '>' : '') + '<span>' + esc(S.re || on ? T('d21') + '　' + span(n, V.new) : when(n, V.new)) + '</span>' + (S.sel || S.box || S.pin != null || S.re || on ? '<button class="fr-x" data-do="unpick" aria-label="' + esc(T('b25')) + '">' + ICON.x + '</button>' : '');
    }
    function hint() {
      var n = S.look, t = S.tip;
      if (!t && n && n.did) t = n.st === 'no' || n.st === 'unsaid' ? T(n.st === 'no' ? 'd16' : 'd14') : !V.old ? S.page.last && S.page.last.next ? T('d19') : '' : even() ? T(S.view === 'both' ? 'd29' : moment() ? 'd26' : 'd17') : T('d18', lasts(lookRange(V.old), V.old) + ' ' + T('b22'), n.now.cut === 'all' ? '0 ' + T('b22') : lasts(lookRange(V.new), V.new) + ' ' + T('b22'));
      if (!t && S.page.newer) t = T('e12');
      if (!t) t = S.waiting && !S.draft.length ? T('e7', S.waiting.notes.length) : S.draft.length ? T('c2') : T('c1');
      $('.fr-hint').innerHTML = esc(t) + (S.gone ? ' <button data-do="undel">' + esc(T('c14')) + '</button>' : '');
    }
    function tally() { var c = {}; S.round.notes.forEach(function (n) { c[n.st] = (c[n.st] || 0) + 1; }); return root.FilmCards.tally(c, W); }
    // 上一轮那几条的小图取这一版同一处的画面，不用上一版的截图：要求打码、去掉的东西，改好以后不再从单子上露出来
    function thumb(n) { var u = n.did ? n.now_pic : n.pic; return u ? '<img src="' + esc(u) + '" alt="" loading="lazy"' + (n.box ? root.FilmCards.zoom(n.box.r, n.box.size) : '') + '>' : '<span class="fr-noimg"></span>'; }
    // 一时取不到的先空着，过一会儿自己再取：隔 1 秒、2 秒、4 秒，最多隔半分钟
    async function faces() {
      if (S.facing) return; clearTimeout(S.later); S.facing = true; var me = seq, tried = {}, bad = false, n, g, next = function (x) { return !x.now_pic && !tried[x.id]; };
      while ((n = S.round && S.round.notes.filter(next)[0])) {
        tried[n.id] = 1; try { g = await shot(frameOf(n, V.new), n.box && fit(n.box), 480); } catch (e) { if (me !== seq) return; bad = true; continue; } if (me !== seq) return;
        n = find(n.id) || n; n.now_pic = g.url;   // 取的工夫账变过：单子已经换了一份
        $$('.fr-it').forEach(function (x) { if (x.dataset.id === n.id && x.firstElementChild) x.firstElementChild.outerHTML = thumb(n); });
      }
      S.facing = false; if (bad) { S.gap = Math.min(30, (S.gap || 0.5) * 2); S.later = setTimeout(faces, S.gap * 1000); }
    }
    // 图没取到就离开了的那几条，再进来时在后面补上。一时取不到的先空着，字和位置都在，下次进来、账一变再取
    async function mend() {
      if (S.mending) return; S.mending = true; var me = seq, tried = {}, n, g, next = function (x) { return !x.pic && !tried[x.id]; };
      while ((n = S.draft.filter(next)[0])) {
        tried[n.id] = 1; try { g = await shot(n.box ? n.box.f : n.a, n.box && n.box.r, SHOT); if (me !== seq) return; g = await api.picture(S.rel, n.id, g.jpeg); } catch (e) { if (me !== seq) return; continue; } if (me !== seq) return; refresh(g); list();
      }
      S.mending = false;
    }
    // 圈的那一块换到这一版的画面大小上
    function fit(b) { var v = V.new, z = b.size || [v.w, v.h], x = v.w / z[0], y = v.h / z[1], X = clamp(Math.round(b.r[0] * x), 0, v.w - 2), Y = clamp(Math.round(b.r[1] * y), 0, v.h - 2); return [X, Y, clamp(Math.round(b.r[2] * x), 2, v.w - X), clamp(Math.round(b.r[3] * y), 2, v.h - Y)]; }
    // 以前的片子上记了还没交、从那边又点不进来的：写着原话，点一下放到这一版上。认不准是不是这条片子的，一条片子一框，写明在哪条上记的，用户自己定；用不着的能一起收起来，只留一行写着还有几条
    function pending() {
      return (S.page.behind || []).concat((S.page.lost || []).filter(function (x) { return left[x.rel]; }).map(function (x) { var w = left[x.rel], at = x.t == null ? w : x; return {half: x.rel, from: x.from, name: x.name, near: x.near, text: w.text.trim(), t: at.t, end_t: at.end_t, sure: at.sure, box: w.box && w.box.r, size: w.size, box_t: at.box_t}; }));
    }
    function unsent(from) { return pending().filter(function (n) { return from ? !n.near && n.from === from : n.near; }); }
    // 收起来的是哪几条，记在这台电脑上（opt.aside）：下次打开还收着；又多出没见过的，就再摊开给用户看一眼
    function far() { return pending().filter(function (n) { return !n.near; }); }
    function tag(n) { return n.id || n.half + '\n' + n.text; }
    function folded(L) { var shut = aside.get(); return L.length > 0 && L.every(function (n) { return shut.indexOf(tag(n)) >= 0; }); }
    function fold() { var L = far(), shut = folded(L), mine = L.map(tag), rest = aside.get().filter(function (x) { return mine.indexOf(x) < 0; }); aside.set(shut ? rest : rest.concat(mine)); list(); var b = $('[data-do=fold]'); if (b) b.focus(); }
    function strays() {
      var from = ['']; pending().forEach(function (n) { if (!n.near && from.indexOf(n.from) < 0) from.push(n.from); });
      var L = far(), shut = folded(L), row = L.length ? '<div class="fr-far"><b>' + esc(T('e19', L.length)) + '</b><button data-do="fold" aria-expanded="' + !shut + '">' + esc(T(shut ? 'e21' : 'e20')) + '</button>' + (shut ? '' : '<i>' + esc(T('e17')) + '</i>') + '</div>' : '';
      return from.map(function (f, i) {
        var L = unsent(f), top = i === 1 ? row : ''; if (!L.length || f && shut) return top; return top + '<div class="fr-behind"><b>' + esc(f ? T('e16', L[0].name, L.length) : T('e13', L.length)) + '</b>' + L.map(function (n) { return '<p>' + esc(n.text) + '</p>'; }).join('') + '<button class="fr-btn soft sm" data-do="carry" data-from="' + esc(f) + '"' + (S.busy ? ' disabled' : '') + '>' + esc(T('e14')) + '</button></div>';
      }).join('');
    }
    function item(n) {
      var on = S.look === n, img = thumb(n), t = esc(span(n.did ? n.now : n, V.new)); if (S.edit === n.id) return '<div class="fr-it">' + img + '<div class="fr-t">' + t + '</div><input class="fr-edit" maxlength="2000" data-id="' + esc(n.id) + '" value="' + esc(S.words && S.words.id === n.id ? S.words.v : n.text) + '" aria-label="' + esc(T('c15')) + '"></div>';
      var h = '<div class="fr-it' + (on ? ' on' : '') + '" role="button" tabindex="0" data-do="see" data-id="' + esc(n.id) + '">' + img + '<div class="fr-t">' + (n.did ? '<span class="fr-st" style="color:' + MARK[n.st][1] + '">' + esc(T(MARK[n.st][0])) + '</span>　' : '') + t + '</div><div class="fr-w">' + esc(n.text) + '</div>'; if (!n.did) return h + '<div class="fr-tools"><button data-do="edit" data-id="' + esc(n.id) + '">' + esc(T('c15')) + '</button><button data-do="del" data-id="' + esc(n.id) + '">' + esc(T('c16')) + '</button></div></div>';
      // 软件比出来的写在前面，小薇自己的话接在后面，分得清谁说的
      var s = n.say && SAY[n.say] ? n.say === 'still' ? n.still ? T('d8', clock(Math.round(n.still[0] * fps()), V.new), clock(Math.round(n.still[1] * fps()), V.new)) : '' : T(SAY[n.say]) : '', why = n.why ? s ? T('d25', n.why) : n.why : '';
      return h + '<div class="fr-why">' + (s ? '<b>' + esc(s) + '</b>' : '') + (s && why ? '<br>' : '') + esc(why) + '<button data-do="again" data-id="' + esc(n.id) + '">' + esc(T('d15')) + '</button></div></div>';
    }
    // 「没问题了」什么时候亮：有上一轮的，每条都改好了、也都点开看过；没有上一轮的，从头到尾放完过。平时是灰的，照样能点
    function ready() { return S.round ? S.round.notes.every(function (n) { return n.looked && n.st === 'yes'; }) : S.seen; }
    var GUIDE = ['<rect x="12" y="20" width="50" height="12" rx="6" fill="var(--fr-sunk)"/><rect x="18" y="22.5" width="2" height="7" fill="var(--fr-spark)"/><path d="M24 26h22" stroke="var(--fr-t3)" stroke-width="2.4" stroke-linecap="round"/>', '<path d="M8 40l14-16 11 11 9-8 24 17" fill="none" stroke="var(--fr-sunk)" stroke-width="3"/><rect x="38" y="9" width="24" height="18" rx="5" fill="none" stroke="var(--fr-spark)" stroke-width="2.6"/>', '<rect x="8" y="18" width="58" height="15" rx="4" fill="var(--fr-sunk)"/><rect x="24" y="16" width="26" height="19" rx="4" fill="none" stroke="var(--fr-spark)" stroke-width="2.6"/>'];
    // 正在改的那个框里现在写着什么。右栏整段重画以前先看一眼，画完照样写回去、光标也放回去
    function words() { var e = S.edit && $('.fr-edit'); if (e && e.dataset.id === S.edit) S.words = {id: S.edit, v: e.value, a: e.selectionStart, b: e.selectionEnd, on: document.activeElement === e}; else if (S.words && S.words.id !== S.edit) S.words = null; return S.words || null; }
    // 真改过才算（框里装不下换行，只差换行的不算，不替用户动他原来分的行）
    function dirty() { var e = words(), n = e && find(e.id), v = n && e.v.trim(); return v && v !== n.text.replace(/[\r\n]/g, '').trim() ? e : null; }
    function list() {
      words(); var r = S.round, d = S.draft, h = '', L = $('.fr-list'), m = $('.fr-main'); $('.fr-top b').textContent = T(r ? 'b3' : 'b2'); $('.fr-top span').textContent = r && !d.length ? tally() : d.length ? T('b26', d.length) : '';
      if (r) h += r.notes.map(item).join('') + (d.length ? '<div class="fr-grp">' + esc(T('d20')) + '</div>' : ''); h += d.map(item).join(''); if (!r && !d.length) h = '<div class="fr-empty">' + GUIDE.map(function (g, i) { return '<div><svg viewBox="0 0 74 50" aria-hidden="true"><rect x="1" y="1" width="72" height="48" rx="9" fill="var(--fr-ctl)"/>' + g + '</svg><span>' + esc(T(['b4', 'b5', 'b6'][i])) + '</span></div>'; }).join('') + '</div>';
      L.innerHTML = strays() + h; var on = L.querySelector('.fr-it.on'); if (on && S.shownIt !== S.look) { S.shownIt = S.look; on.scrollIntoView({block: 'nearest'}); } faded();
      $('.fr-how').textContent = d.length || S.final ? '' : T('b19'); m.textContent = d.length ? T('b16', d.length) : T(S.final ? 'b18' : 'b17'); m.dataset.do = d.length ? 'send' : 'final'; m.disabled = !!S.busy; typed(); if (S.edit) { var e = $('.fr-edit'), w = S.words; if (e && !w) { e.focus(); e.select(); } else if (e && w.on) { e.focus(); e.setSelectionRange(w.a, w.b); } }
    }
    function faded() { var l = $('.fr-list'); l.classList.toggle('fr-more', l.scrollTop > 4); }
    function paint(still) { if (!S || !V.new) return; $('.fr-name').textContent = S.page.film ? S.page.film.name : S.page.name; $('.fr-sub').textContent = T(V.new.h > V.new.w ? 'b28' : V.new.h === V.new.w ? 'b29' : 'b27') + '，' + (tenth(V.new.len, V.new) / 10).toFixed(1) + ' ' + T('b22'); bar(); screen(); if (!still) place(); ring(); thumbs(); head(); selbox(); pins(); chip(); hint(); list(); }

    // ── 记、改、删、交、定 ──
    var find = function (id) { return S.draft.concat(S.round ? S.round.notes : []).filter(function (n) { return n.id === id; })[0]; };
    // 把第 f 帧取成一张图，圈了就画上圈
    async function shot(f, r, max) {
      var v = V.new, k = Math.min(1, max / Math.max(v.w, v.h)), c = document.createElement('canvas'), x = c.getContext('2d'); c.width = Math.max(1, Math.round(v.w * k)); c.height = Math.max(1, Math.round(v.h * k)); await v.pick(f, function (p) { p.draw(x, 0, 0, v.w, v.h, 0, 0, c.width, c.height); });
      if (r) { var w = Math.max(2, Math.max(c.width, c.height) / 220), X = Math.max(w, r[0] * k), Y = Math.max(w, r[1] * k), X2 = Math.min(c.width - w, (r[0] + r[2]) * k), Y2 = Math.min(c.height - w, (r[1] + r[3]) * k); [[w * 2, 'rgba(14,14,18,.75)'], [w, '#dbfd5c']].forEach(function (p) { x.lineWidth = p[0]; x.strokeStyle = p[1]; x.strokeRect(X, Y, X2 - X, Y2 - Y); }); }
      if (max <= 480) return {url: c.toDataURL('image/jpeg', 0.86)}; var b = await new Promise(function (ok, bad) { c.toBlob(function (y) { if (y) ok(y); else bad(Error(T('e1'))); }, 'image/jpeg', 0.9); }); return {jpeg: new Uint8Array(await b.arrayBuffer())};
    }
    function keep() { return S.busy ? Promise.resolve() : doing(jot()); }
    async function jot() {
      if (S.marking != null) { mark(); if (!S.sel) return; } var t = text.value.trim(), v = V.new; if (!t) { S.tip = T('c4'); hint(); text.focus(); return; }
      var ok = false, me = seq, rel = S.rel, page = S.page, n = {a: S.sel ? S.sel.a : S.pin == null ? S.pos : S.pin, b: S.sel ? S.sel.b : null, box: S.box, re: S.re}, back = S.sel ? S.sel.a : S.pos, w = typing(); stop(); wait();
      // 这一句先从框里挪走，框马上空出来：存的工夫接着打的是下一句，存完不跟着清掉。没存成就放回来，排在新打的前面
      S.saving = w; text.value = ''; clear(); away(); S.pos = clamp(back, 0, v.len - 1); paint();
      try {
        var o = {t: n.a / v.fps, end_t: n.b == null ? null : (n.b + 1) / v.fps, text: t, re: n.re, from: page.video, seen: page.version}; if (n.box) { o.box = n.box.r; o.size = [v.w, v.h]; o.box_t = n.box.f / v.fps; }
        // 图还没取到就离开了：字和位置先存下，软件关了也在；图等再进来补
        try { o.jpeg = (await shot(n.box ? n.box.f : n.a, n.box && n.box.r, SHOT)).jpeg; } catch (x) { if (me === seq) throw x; o.bare = true; }
        var got = await api.save(rel, o); if (me !== seq) { kept(rel, w.text); return; } S.saving = null; free(); refresh(got); S.tip = T('c3'); ok = true;
      } catch (e) { if (me !== seq) return; w = typing(); S.saving = null; free(); stop(); S.marking = null; put(w); S.tip = T('e1'); }
      paint(); var a = document.activeElement; if (!a || !a.classList.contains('fr-edit')) text.focus({preventScroll: true}); return ok;
    }
    async function carry(from) {
      if (S.busy || !unsent(from).length) return; stop(); wait(); list(); var me = seq, rel = S.rel, page = S.page, v = V.new, got = null, bad = false, loose = 0, bare = 0, at = frameAt, L;
      // 刚在那边写的、改的还没存完：等存完再照存下的带。不然带走一条，那边存完又冒出一条
      await hand; if (me !== seq) return; try { var now = await api.open(rel, {was: page.version, left: halves(rel)}); if (me !== seq) return; refresh(now); } catch (e) { if (me !== seq) return; } L = unsent(from);
      for (var i = 0; i < L.length; i++) {
        var n = L[i], a = at(n.t), b = n.end_t == null ? null : clamp(Math.floor(n.end_t * v.fps + 0.05) - 1, a, v.len - 1), r = n.box && n.size[0] > n.size[1] === v.w > v.h ? fit({r: n.box, size: n.size}) : null, f = r ? clamp(at(n.box_t), a, b == null ? a : b) : a;
        try {
          var g = await shot(f, r, SHOT), o = {t: a / v.fps, end_t: b == null ? null : (b + 1) / v.fps, text: n.text, jpeg: g.jpeg, from: page.video, seen: page.version, carry: n.id || null}; if (r) { o.box = r; o.size = [v.w, v.h]; o.box_t = f / v.fps; }
          var one = await api.save(rel, o); if (me !== seq) return; got = one; if (n.sure === false) loose++; if (n.box && !r) bare++; if (n.half) delete left[n.half]; else page.behind = page.behind.filter(function (x) { return x.id !== n.id; });
        } catch (e) { if (me !== seq) return; bad = true; }
      }
      free(); if (got) refresh(got); S.tip = !L.length ? '' : bad ? T('e1') : (loose ? T('e23', loose) : T('e15')) + (bare ? T('e24', bare) : ''); paint();
    }
    // 存的工夫换了片子、关了页面：那一条存回它自己的片子了，替它留着的那句字就不要了，后面接着打的留着；又开回同一条的，单子补上，开着别的，没交的几条也补上
    function kept(rel, t) {
      var w = left[rel], rest = function (x) { return x.slice(0, t.length) === t ? x.slice(t.length) : x; }; if (w && !rest(w.text).trim()) delete left[rel]; else if (w) w.text = rest(w.text);
      wrote++; if (S && S.rel === rel && V.new && text.value && rest(text.value) !== text.value) { text.value = rest(text.value); clear(); away(); if (text.value) S.pin = S.pos; paint(); } changed();
    }
    function refresh(got) {
      var last = S.round, look = S.look; ['notes', 'waiting', 'final', 'behind', 'lost', 'newer'].forEach(function (k) { if (k in got) S.page[k] = got[k]; });
      // 打开的时候两版还没比完：比完了，这几条最后标的是什么跟着换。还是那一轮才换，别的等下次打开
      if (got.last && S.page.last && got.last.id === S.page.last.id) S.page.last = got.last; take(S.page); if (last && S.round) S.round.notes.forEach(function (n, i) { n.looked = last.notes[i] && last.notes[i].looked; n.now_pic = last.notes[i] && last.notes[i].id === n.id ? last.notes[i].now_pic : null; if (look && look.did && look.id === n.id) S.look = n; }); if (S.look && !S.look.did) S.look = find(S.look.id) || null;
    }
    // 删：先从单子上拿掉，能撤销；下一次动手、交出去、关页面时才真删。已经点了交、还在等的，马上真删，不然跟着交出去了
    function flush() { var g = S && S.gone; if (!g) return Promise.resolve(); S.gone = null; return doing(api.remove(S.rel, [g.id])).then(function () {}, function () {}); }
    // 正存着：说一声。平常一眨眼就好，赶上小薇刚做完、软件在比新旧两版时要等一阵
    function wait() { S.busy = true; S.tip = T('e18'); hint(); }
    // 忙完了：忙着的时候别处改过账，补看一眼
    function free() { S.busy = S.sending = false; if (S.stale) { S.stale = false; setTimeout(changed, 0); } }
    // 没送到怎么说：说不准的只写那一句，别的写没交出去，后面接着原因
    function sad(why) { return why.indexOf(T('e25')) >= 0 ? T('e25') : T('e3') + why; }
    // 不改了、改完了：框收起来。原来那句已经交出去的，跟着从单子上拿掉
    function shut() { S.edit = null; S.draft = S.draft.filter(function (n) { return !n.given; }); }
    async function send() {
      if (S.busy || !await done()) return; if (typed() && !await keep()) return; if (!S.draft.length) { S.tip = ''; paint(); return; } wait(); S.sending = true; list(); var me = seq, rel = S.rel, page = S.page, ids = S.draft.map(function (n) { return n.id; }); await flush();
      try { var got = await api.send(rel, ids, page.film && page.film.fps || null, page.version, !!S.warned); if (me !== seq) return; free();
        // 一次放不下的，剩下的还在；等着的工夫都删光了，就没有要交的；等着的工夫又改过的，改过的还没交：都留在这一页。再读一遍没读出来的，照样回对话，没存完的那几个字关的时候存
        var more = got && (got.redo || dirty()), p = got && (got.left || more || got.sent === 0 && !got.had) ? await api.open(rel, {was: page.version}).catch(function () { return null; }) : null; if (me !== seq) return;
        if (p) { refresh({notes: p.notes}); S.tip = got.left ? T('e8', got.sent, got.left) : more ? T('e26') : ''; paint(); return; } close(); if (opt.sent) opt.sent(got); }
      catch (e) {
        // 没等到结果就回对话了：在对话里说一声；又开着这一条的，写在这一页上
        // warned：这一页上写给用户看过了，他再点就是看过对话才点的（host.cjs 的 send）
        var t = sad(opt.why && opt.why(e) || ''); if (me === seq) { free(); S.tip = t; S.warned = true; paint(); } else if (!S) { if (opt.missed) opt.missed(rel, t); } else if (S.rel === rel && V.new && !S.busy) { S.tip = t; S.warned = true; hint(); }
      }
    }
    async function final() {
      if (S.busy) return; if (typed()) return keep(); if (S.final) return close(); wait(); list(); var me = seq, rel = S.rel, page = S.page; await flush(); try { var got = await api.settle(rel, true, page.version); if (me !== seq) return; free(); if (got && got.swapped) { await open(S.rel); if (S) { S.tip = T('e11'); hint(); } return; } close(); if (opt.settled) opt.settled(got); } catch (e) { if (me !== seq) return; free(); S.tip = T(S.page.newer ? 'e12' : 'e9'); paint(); }
    }

    // ── 点、按键 ──
    box.addEventListener('click', function (e) {
      var b = e.target.closest('[data-do]'); if (b && !S && veil && b.dataset.do === 'back') return uncover(); if (!b || !S) return; var k = b.dataset.do, n = b.dataset.id && find(b.dataset.id); if (k === 'back') return close(); if (!V.new) return;
      if (k === 'pp') toggle(); else if (k === 'mark') mark(); else if (k === 'send') send(); else if (k === 'final') final(); else if (k === 'keep') keep(); else if (k === 'carry') carry(b.dataset.from || ''); else if (k === 'fold') fold(); else if (k === 'view') view(b.dataset.k);
      else if (k === 'all') { stop(); clear(); away(); S.tip = ''; paint(); } else if (k === 'unpick') { if (!S.sel && !S.box && !S.re && S.pin == null) { stop(); away(); } clear(); S.tip = ''; paint(); }
      else if (k === 'see' || k === 'edit') { var id = b.dataset.id, to = function () { if (k === 'see') { n = find(id); if (n) see(n); else list(); } else { S.edit = id; list(); } }; if (dirty()) done().then(function (ok) { if (ok) to(); }); else { shut(); to(); } }
      else if (k === 'del' && n) { flush(); S.gone = n; S.dead[n.id] = 1; S.draft.splice(S.draft.indexOf(n), 1); if (S.look === n) S.look = null; S.tip = T('c11'); if (S.sending) flush(); paint(); } else if (k === 'undel' && S.gone) { delete S.dead[S.gone.id]; S.draft.push(S.gone); S.draft.sort(function (x, y) { return x.a - y.a; }); S.gone = null; S.tip = ''; paint(); }
      else if (k === 'again' && n) again(n);
      // 用鼠标点的：光标还给写字框，接着按空格就是放，不会又点一次刚才那个钮
      if (e.detail && S) { var a = document.activeElement; if (a && a.tagName === 'BUTTON' && box.contains(a)) a.blur(); hands(); }
    });
    text.addEventListener('input', function (e) {
      if (!V.new) return; if (!e.isComposing && /^[ \u3000]+$/.test(text.value)) { text.value = ''; toggle(); return; }   // 空格被输入法先接走了：框里没字，还是放、停
      var n = text.value && S.pin == null && !S.sel && onto(); if (n) again(n, true); else if (text.value && S.pin == null && !S.sel) { if (S.look) { stop(); away(); S.pin = S.pos; paint(); } S.pin = S.pos; } if (text.value && S.playing && S.marking == null) { stop(); place(); bar(); } if (!text.value && !S.box && !S.re) S.pin = null; chip(); typed();
    });
    // 框里有字：亮的是「记下」，不是右下角那个；字没记下就点了右下角，先替用户记下
    function typed() { var on = !!text.value.trim(); $('.fr-write').classList.toggle('has', on); $('.fr-main').className = 'fr-btn fr-main ' + (on || !S.draft.length && (S.final || !ready()) ? 'soft' : 'lime'); return on; }
    // 改完一条：按回车、去看别的、改别的、交出去以前都先存下。没存成就留在框里，回 false，后面的事先不做；存的工夫又接着打了字的，接着存
    async function done() {
      var e = dirty(), me = seq, was = S.busy, tip = S.tip, got, ok = false; if (!e) { shut(); return true; } wait();
      try { got = await api.edit(S.rel, e.id, e.v.trim()); ok = true; } catch (x) {} if (me !== seq) return false; if (!was) free(); if (S.tip === T('e18')) S.tip = tip; hint();
      if (!ok) { S.tip = T('e1'); hint(); return false; }
      // 原来那句已经交出去了，改过的另记了一条：框跟着换到那一条上，存的工夫接着打的字也归它
      if (got && got.id !== e.id && S.edit === e.id) { var x = $('.fr-edit'); if (x) x.dataset.id = got.id; e = Object.assign({}, e, {id: got.id}); S.words = Object.assign({}, S.words, {id: got.id}); S.edit = got.id; }
      if (got) refresh(got); if (words() && S.words.v !== e.v) return done(); shut(); return true;
    }
    function key(e) {
      if (!S || e.isComposing || e.keyCode === 229 || e.ctrlKey || e.altKey || e.metaKey) return; var g = e.target, k = e.key, own = box.contains(g); if (!own && g !== document.body) return; if (!V.new) { if (k === 'Escape') close(); return; }
      var eat = function () { e.preventDefault(); e.stopPropagation(); }; if (g.classList && g.classList.contains('fr-edit')) { if (k === 'Enter') { eat(); done().then(function (ok) { if (ok) paint(); }); } else if (k === 'Escape') { eat(); shut(); paint(); } return; }
      if (g === text && text.value) { if (k === 'Enter') { eat(); keep(); } else if (k === 'Escape') { eat(); text.value = ''; if (!S.box && !S.re) S.pin = null; chip(); } return; }
      if (g.tagName === 'BUTTON' && (k === 'Enter' || k === ' ') && !g.closest('.fr-strip')) return; if (g.dataset && g.dataset.do === 'see' && k === 'Enter') { eat(); g.click(); return; }
      if (k === ' ') { eat(); toggle(); } else if ((k === 'ArrowLeft' || k === 'ArrowRight') && !(g.closest && g.closest('.fr-hd') && S.sel)) { eat(); step((k === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 10 : 1)); }
      else if (k === 'Enter') { eat(); if (g === text) keep(); else { stop(); place(); bar(); text.focus({preventScroll: true}); } } else if (k === 'Escape') { eat(); if (S.sel || S.box || S.re || S.marking != null || S.look) { stop(); clear(); away(); S.tip = ''; paint(); } } else if (k.length === 1 && g !== text) text.focus({preventScroll: true});
    }
    root.addEventListener('keydown', key, true); $('.fr-list').addEventListener('scroll', faded); if (root.ResizeObserver) new root.ResizeObserver(size).observe($('.fr-stage'));
    // 同一条片子的账变了（小薇改完、别处记了一条）：正开着的这一页跟着更新，不跳走。看着的这一份被换掉、收走了也接着看它的，说一声新的一版出来了
    async function changed() { if (!S || !V.new) return; if (S.busy) { S.stale = true; return; } var me = seq, had = S.page.newer, p; try { p = await api.open(S.rel, {was: S.page.version, left: halves(S.rel)}); } catch (e) { return; } if (me !== seq || !S || S.busy) return; refresh(p); if (S.draft.some(function (n) { return n.given; })) S.tip = T('e26'); if (p.newer && !had) S.tip = T('e12'); hint(); list(); pins(); selbox(); faces(); mend(); }
    return {open: open, close: close, cancel: cancel, cover: cover, uncover: uncover, covered: function () { return veil; }, changed: changed, isOpen: function () { return !!S; }, reviewing: function () { return S && S.page.film ? {rel: S.page.film.rel, size: S.page.film.size, mtime: S.page.film.mtime} : null; }, el: box, _: {S: function () { return S; }, V: V, see: see, view: view, paint: paint, picked: picked}};
  };
})(typeof window === 'undefined' ? globalThis : window);
