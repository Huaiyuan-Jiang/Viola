/* 审片在新界面对话里的那一头：成片卡上添「开始审片」和定没定，交出去那条长话画成单子，点了提醒把人带进来，审片页（page.js）和小弹窗（cards.js）也从这里开。
   lite.js 只叫五样：attach（开场接上）、dress（对话画完一遍，把卡补齐）、asked（用户的一句话是不是审片交出去的）、leave（换项目以前收起审片页）、goto（页面准备好了，看有没有要带人去的）。
   都从主进程问（creator.film，../film-review/install.cjs），问到以前卡照原来的样子，不等。 */
(function (root) {
  'use strict';
  var F = root.FilmCards, W = root.FilmWords, o = null, R = null, pops = null, dirty = 0, dead = {};
  var state = {}, sheets = {}, asking = {};   // 按项目记：每条片子卡上写什么、交出去过哪几轮、正在问的
  var SHORT = RegExp('^' + W.a12.replace(/【[^】]*】/, '[0-9]+') + '$');   // 交出去那条在对话里的短话：「这几处改一下」
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); };
  var call = function (op, x) { return o.api.film(op, x); }, keyOf = function (f) { return String(f || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase(); };
  var same = function (a, b) { return !!a && !!b && keyOf(a) === keyOf(b); };

  // ── 审片页 ──
  // 片子在审片页里的名字带着是哪个项目的（「项目\n片子」）：换项目的当口还没存完的那一条，照样存回它自己的项目
  var name = function (folder, rel) { return folder + '\n' + rel; }, of = function (n) { var i = n.indexOf('\n'); return {folder: n.slice(0, i), rel: n.slice(i + 1)}; };
  // 收起来的「别的片子上没交的」是哪几条：记在这台电脑上。存不了就只在这次开着的时候算数
  var ASIDE = 'viola-review-aside', shut = null, aside = {
    get: function () { if (!shut) { try { shut = JSON.parse(localStorage.getItem(ASIDE)); } catch (e) {} if (!Array.isArray(shut)) shut = []; } return shut; },
    set: function (x) { shut = x.slice(-5000); try { localStorage.setItem(ASIDE, JSON.stringify(shut)); } catch (e) {} }
  };
  function page() {
    if (R) return R;
    var at = null, ask = function (op, n, more) { var x = of(n); return call(op, Object.assign({folder: x.folder, rel: x.rel}, more)); };
    R = root.FilmReview({root: document.body, under: o.under, text: W, player: root.FilmPlayer, why: o.why, aside: aside,
      url: function (rel) { return root.CreatorMedia.url('f', rel, at); },
      api: {
        films: function (n) { var f = of(n).folder; return call('list', {folder: f}).then(function (l) { return l.films.map(function (x) { return {id: name(f, x.rel), rel: x.rel, drafts: x.drafts}; }); }); },
        open: function (n, x) { var f = at = of(n).folder; return ask('open', n, {was: x && x.was, left: (x && x.left || []).filter(function (y) { return of(y.rel).folder === f; }).map(function (y) { return Object.assign({}, y, {rel: of(y.rel).rel}); })}).then(function (p) { p.video = name(f, p.video); (p.lost || []).forEach(function (y) { y.rel = name(f, y.rel); }); return p; }); },
        save: function (n, note) { return ask('save', n, {note: Object.assign({}, note, {from: note.from ? of(note.from).rel : null})}); },
        edit: function (n, id, text) { return ask('edit', n, {id: id, text: text}); }, picture: function (n, id, jpeg) { return ask('picture', n, {id: id, jpeg: jpeg}); }, remove: function (n, ids) { return ask('remove', n, {ids: ids}); },
        send: function (n, ids, fps, was, seen) { return ask('send', n, {ids: ids, fps: fps, was: was, seen: seen}); }, settle: function (n, on, was) { return ask('settle', n, {on: on, was: was}); }
      },
      closed: function () { again(); if (pops) pops.look(); }, sent: function () { o.sent(); }, missed: function (n, t) { if (same(of(n).folder, o.folder())) o.show(t); }, settled: function (got) { if (got && !got.told) o.show(W.e10); o.sent(); }});
    return R;
  }
  function open(rel) { var f = o.folder(); return f ? page().open(name(f, rel)).catch(function (e) { o.show(o.why(e)); again(); }) : Promise.resolve(); }
  // 页面顶上的「审片」。一条成片都没有就说一句
  var looking = false;
  function review() {
    var f = o && o.folder(); if (!f || looking) return; looking = true;
    call('list', {folder: f}).then(function (l) { looking = false; if (!same(f, o.folder())) return; if (!l.at) return o.show(W.a15, true); o.clear(); return open(l.at); }, function (e) { looking = false; o.show(o.why(e)); });
  }
  function leave() { if (!R) return; if (R.isOpen()) R.close(); R.cancel(); }
  // 换项目了。不在的这段时间里可能又出了片子：回来先不摆截图，问到了再说
  function gone() { Object.keys(sheets).forEach(function (k) { sheets[k].old = sheets[k].shut = true; }); leave(); }
  // 用户自己导的片子没有人来说一声：对话里还摆着截图的时候，一秒看一眼，变过就再问一次
  var eye = false;
  function watch() {
    var f = o.folder(), s = f && sheets[keyOf(f)]; if (eye || !s || !s.list.some(function (r) { return !r.past; })) return; eye = true;
    call('out', {folder: f}).then(function (x) { eye = false; if (x === s.out) return; s.out = x; s.old = true; if (same(f, o.folder())) o.repaint(); }, function () { eye = false; });
  }

  // ── 对话里的卡 ──
  var cardsIn = function () { return Array.prototype.slice.call((o.col() || document.createElement('i')).querySelectorAll('.card.result[data-film]')); };
  function need(folder, rels) {
    var k = keyOf(folder); if (asking[k] || !rels.length) return; asking[k] = true; var mine = dirty;
    call('cards', {folder: folder, rels: rels.slice(-60)}).then(function (list) {
      var s = state[k] = state[k] || {}; list.forEach(function (x) { s[x.rel] = x; x.at = mine; }); asking[k] = false; dead[k] = 0; dress();
      // 刚做完的那条，账还没记上：过一会儿再问
      if (list.some(function (x) { return x.film && !x.known; }) && (dress.tries = (dress.tries || 0) + 1) < 6) setTimeout(again, 2000);
    }, function () { asking[k] = false; dead[k] = (dead[k] || 0) + 1; if (dead[k] < 4) setTimeout(dress, 3000); });
  }
  function again() { dirty++; dress(); }
  function dress() {
    var f = o && o.folder(); if (!f) return;
    var all = cardsIn(), s = state[keyOf(f)] || {}, last = {}, ask = [];
    all.forEach(function (n) { var x = s[n.dataset.film]; if (!x || x.at !== dirty) { if (ask.indexOf(n.dataset.film) < 0) ask.push(n.dataset.film); } if (x && x.film) last[x.key] = n; });
    var settled = {}; Array.prototype.forEach.call((o.col() || document.createElement('i')).querySelectorAll('.fr-final'), function (n) { settled[n.dataset.final] = n; });
    all.forEach(function (n) {
      var x = s[n.dataset.film], info = n.querySelector('.rinfo'), fn = info && info.querySelector('.fn'); if (!fn) return;
      var newest = !!x && x.film && !x.past && last[x.key] === n, c = x && x.film ? F.card(newest ? x : Object.assign({}, x, {final: x.final && last[x.key] !== n && last[x.key].dataset.film !== n.dataset.film, round: null, drafts: 0}), newest, W) : null;
      var key = JSON.stringify([c, !!settled[n.dataset.film]]); if (n._film === key && (!c || info.querySelector('.fr-go'))) return; n._film = key;
      info.querySelectorAll('.fr-tag, .fr-sub, .fr-go').forEach(function (b) { b.remove(); }); if (!c) return;
      if (c.tag) fn.insertAdjacentHTML('beforeend', '<span class="fr-tag">' + esc(c.tag) + '</span>');
      if (c.sub || c.undo && !settled[n.dataset.film]) fn.insertAdjacentHTML('afterend', '<div class="fr-sub">' + esc(c.sub) + (c.undo && !settled[n.dataset.film] ? '<button type="button" class="fr-undo" data-film-undo="' + esc(n.dataset.film) + '">' + esc(c.undo) + '</button>' : '') + '</div>');
      info.insertAdjacentHTML('beforeend', '<button type="button" class="btn ' + (c.lit ? 'lime' : 'soft') + ' sm fr-go" data-film-open="' + esc(n.dataset.film) + '">' + esc(c.go) + '</button>');
    });
    // 「定稿了」那一句后面的「还要再改」：只留在现在还算数的那一句上
    Array.prototype.forEach.call((o.col() || document.createElement('i')).querySelectorAll('.fr-final'), function (n) {
      var rel = n.dataset.final, x = s[rel], on = settled[rel] === n && !!x && x.final, b = n.querySelector('.fr-undo'); if (!x && ask.indexOf(rel) < 0) ask.push(rel);
      if (on && !b) n.insertAdjacentHTML('beforeend', '<button type="button" class="fr-undo" data-film-undo="' + esc(rel) + '">' + esc(W.d23) + '</button>'); else if (!on && b) b.remove();
    });
    need(f, ask);
  }
  // 用户的一句话：审片交出去的那条画成单子，说定下来的那句写成一行小字；都不是回空，照原来画
  function asked(e) {
    var t = String(e.text || ''), f = o && o.folder(), m; if (!f) return '';
    if (e.msg && SHORT.test(t)) {
      var k = keyOf(f), s = sheets[k] = sheets[k] || {list: [], tried: {}, n: 0}, r = s.list.filter(function (x) { return x.msg === e.msg; })[0];
      // 账里还没有这一句：去要一次。要不到（账丢了、是用户自己打的这几个字）就照原来那样画成一句话。账变过（s.old）也重要一次：可能又出了片子
      if (s.old || !r && !s.tried[e.msg]) {
        s.tried[e.msg] = 1; s.old = false; var n = ++s.n;
        call('rounds', {folder: f}).then(function (list) { if (n !== s.n) return; s.list = list; s.shut = false; if (list.some(function (x) { return x.msg === e.msg; })) o.repaint(); }, function () { if (n === s.n) s.old = s.shut = true; });
      }
      // 不在这个项目里的时候账变过、还没问到有没有新出的片子：先不摆截图，免得一回来闪一下
      if (r && s.shut) r = Object.assign({}, r, {past: true});
      return r ? '<div class="me"><div class="b">' + F.asked(r, r.said, W, function (rel) { return root.CreatorMedia.url('f', rel, f); }) + '</div></div>' : '';
    }
    m = /^我看完了，这一版没问题，就定它了：@「([^」]+)」。/.exec(t);
    return m ? '<div class="sysline fr-final" data-final="' + esc(m[1]) + '">' + esc(F.fill(W.d22, m[1].split('/').pop().replace(/\.[^.]+$/, ''))) + ' </div>' : '';
  }

  // 定稿、不定稿只是告诉小薇一声，不是新交代的活：对话里算「这件活从哪句开始」时跳过，不然刚定完稿又冒出一句「开始剪了」
  function noted(e) { return /^(我看完了，这一版没问题，就定它了：|刚才说定下来的 )@「[^」]+」/.test(String(e.text || '')); }

  // ── 人在哪、带人过去 ──
  // 主进程要叫人以前问一声：开着哪个项目、审着哪条、哪几张成片卡这会儿看得见；停在对话最底下时新的卡会自己露出来，也算看得见
  function seeing() {
    if (!o) return null; var f = o.folder(), sc = o.scroll(), r = R && R.reviewing(), out = {folder: f, reviewing: r || null, cards: [], end: false};
    if (!f || document.hidden || R && (R.isOpen() || R.covered()) || !o.chatting()) return out;
    var box = sc.getBoundingClientRect(); out.end = sc.scrollHeight - sc.scrollTop - sc.clientHeight < 160;
    cardsIn().forEach(function (n) { var b = n.getBoundingClientRect(); if (Math.min(b.bottom, box.bottom) - Math.max(b.top, box.top) > 60) out.cards.push(n.dataset.film); });
    return out;
  }
  // 反馈要拍窗口了（shot.cjs）：单子上的截图、审片页右栏的小图这会儿在哪。只量，页面上什么都不动。still：等眼前这一帧画完再量。
  // 审片页、设置盖在对话上面、又不透的时候，底下的单子拍不进去，不量
  function covers(still) {
    var measure = function () {
      var lid = [R && R.el, document.getElementById('setFrame')].some(function (e) { return !!e && e.getClientRects().length > 0 && root.getComputedStyle(e).opacity === '1'; });
      var four = function (e) { var r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }, all = [0, 0, root.innerWidth, root.innerHeight];
      return {w: root.innerWidth, h: root.innerHeight, boxes: Array.prototype.map.call(document.body.querySelectorAll(lid ? '.fr-it img' : '.fr-it img, .fr-asked img'), function (e) {
        var box = e.closest('.fr-list') || o && o.scroll(); return {at: four(e), within: box && box.contains(e) ? four(box) : all};
      })};
    };
    return still ? new Promise(function (ok) { root.requestAnimationFrame(function () { root.requestAnimationFrame(ok); }); setTimeout(ok, 200); }).then(measure) : measure();
  }
  // 点了系统通知、点了小弹窗：去那个项目，直接进那条片子
  async function goto() {
    var to = await call('aim'); if (!to) return;
    if (!(R && R.isOpen() && same(to.folder, o.folder()))) leave(); o.clear();
    // 换项目、读片子要一会儿：先把审片页盖上，写着是哪条片子，不让人看着对话页闪过去。没等到就按了「回到对话」，就停在那个项目的对话里
    var P = page(); P.cover(to.rel.split('/').pop().replace(/\.[^.]+$/, ''));
    try { if (!same(to.folder, o.folder())) await o.go(to.folder); if ((P.covered() || P.isOpen()) && same(to.folder, o.folder())) await open(to.rel); } finally { P.uncover(); }
  }

  root.FilmChat = {
    attach: function (x) {
      if (!x.api.film) return; o = x;
      pops = F.pop({root: document.body, text: W, cover: function (p) { return p.cover; }, open: function (p) { call('go', {folder: p.folder, rel: p.films[0].rel}); },
        api: {showing: function (b) { return call('pops', b); }, hold: function (id, on) { return call('hold', {id: id, on: on}); }, done: function (id) { return call('done', {id: id}); }}});
      o.api.onFilm(function (m) { if (m.pops) pops.look(); if (m.folder) { var k = sheets[keyOf(m.folder)]; if (k) { k.tried = {}; k.old = true; if (!same(m.folder, o.folder())) k.shut = true; } if (same(m.folder, o.folder())) { again(); o.repaint(); if (R && R.isOpen()) R.changed(); } } });
      o.api.onGoto(function (t) { if (!t || !t.folder) return; if (t.film) return goto(); leave(); o.clear(); if (!same(t.folder, o.folder())) o.go(t.folder); });
      if (root.setInterval) root.setInterval(watch, 1000);
      // 从剪辑页、别的软件回来：用户可能刚自己导了一条，旧单上的截图要不要收也再问一次
      window.addEventListener('focus', function () { pops.look(); var k = o.folder() && sheets[keyOf(o.folder())]; if (k && k.list.length) { k.old = true; o.repaint(); } });
      document.addEventListener('click', function (e) {
        var b = e.target.closest && e.target.closest('[data-film-open], [data-film-undo], [data-film-pic]'); if (!b) return;
        if (b.dataset.filmPic) { var on = !b.querySelector('img'); b.innerHTML = on ? F.pic.apply(null, JSON.parse(b.dataset.filmPic)) : esc(W.e22); b.classList.toggle('on', on); b.setAttribute('aria-label', on ? W.e20 : W.e22); return; }
        if (b.dataset.filmOpen) return void open(b.dataset.filmOpen);
        b.disabled = true; call('settle', {folder: o.folder(), rel: b.dataset.filmUndo, on: false}).then(function () { again(); o.sent(); }, function (x) { b.disabled = false; o.show(o.why(x)); });
      });
      // 审片页盖在设置上面：按 Ctrl+, 先收起它，再照常打开设置
      window.addEventListener('keydown', function (e) { if ((e.ctrlKey || e.metaKey) && e.key === ',') leave(); }, true);
    },
    dress: dress, asked: asked, noted: noted, leave: gone, goto: goto, seeing: seeing, covers: covers, open: open, review: review, page: function () { return R; }, pops: function () { return pops; }
  };
})(window);
