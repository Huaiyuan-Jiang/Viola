// 成员面板：点右边的工牌，在它旁边弹出这一位的模型和思考档，点了马上存（creator.seat set），下一句起就用新的。
// 模型、思考档能选哪些看核心的 bases 清单（BadgeWall.effortOf，和旧界面编辑成员同一套）；换模型会给这一位开新对话（核心 seat set 的规矩），
// 它手上有活时先问要不要停下（和旧界面「停下并保存」同一个 stop）。思考档不打断正在干的这件，下一轮起按新档。
// lite.js 只挂钩：attach 给它取数据的口子，工牌上的 data-act="member" 调 open，每次画工牌调 refresh。
(function () {
  'use strict';
  var X = null, pop = null, cur = {seat: '', anchor: null, other: false, ask: null, busy: '', said: '', bad: false, want: null, chain: null}, sig = '';
  var CHECK = '<svg class="ic" viewBox="0 0 24 24"><path d="M5 12.5l4.2 4.2L19 7"/></svg>';
  var CLOSE = '<svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  var MORE = '<svg class="ic" viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>';

  function t(k, v) { return X.t(k, v); }
  function esc(s) { return X.esc(s); }
  function BW() { return window.BadgeWall; }
  function seatOf(id) { return X.seats().filter(function (s) { return s.seat === id; })[0] || null; }
  function baseOf(name) { var b = X.bases(); for (var i = 0; i < b.length; i++) if (b[i] && b[i].name === name) return b[i]; return null; }
  function modelsOf(b) { return ((b && b.models) || []).map(function (m) { return typeof m === 'string' ? {id: m, title: ''} : {id: String(m.id || m.model || ''), title: String(m.title || m.name || '')}; }).filter(function (m) { return m.id; }); }
  function label(base, model) { return BW() ? BW().formatModelBar(base, model, X.bases()) : {modelLabel: model, baseLabel: base, fullLabel: model}; }
  function word(lv) { return t('effort.' + lv); }
  // 一位成员现在的样子：模型名、思考档（设了的档；没设时这个模型实际跑的档，量过才有）
  function now(s) {
    var e = BW() ? BW().effortOf(X.bases(), s.base, s.model) : {how: 'unknown', levels: [], now: ''};
    var set = e.levels.indexOf(String(s.effort || '')) >= 0 ? String(s.effort) : '';
    return {model: label(s.base, s.model), e: e, set: set, lv: set || e.now || ''};
  }
  // 工牌底下那一行（lite.js 画工牌时用）：text 是整句（悬停提示、读屏用），model 和 lv 分开画，模型名太长只缩模型名，思考档一直看得到
  function line(s) { var n = now(s); return {text: n.lv ? t('mp.badgeLine', {model: n.model.modelLabel, lv: word(n.lv)}) : n.model.modelLabel, model: n.model.modelLabel, lv: n.lv ? word(n.lv) : ''}; }
  function busyNow(s) { var st = X.state(s); return st === 'work' || st === 'peer'; }

  function html(s) {
    var n = now(s), name = s.name || X.nameOf(s.seat), b = baseOf(s.base), mine = modelsOf(b);
    if (!mine.some(function (m) { return m.id === s.model; })) mine.unshift({id: s.model, title: ''});   // 清单里没有它现在用的（清单还没读到、或是自己填的）：照样列出来、打勾
    var others = X.bases().filter(function (x) { return x && x.name !== s.base && x.name !== 'fake' && x.usable !== false && modelsOf(x).length; });
    function row(base, m) {
      var on = base === s.base && m.id === s.model, lb = label(base, m.id).modelLabel, wait = cur.busy === base + '\n' + m.id;
      return '<button class="mp-opt' + (on ? ' on' : '') + '" role="radio" aria-checked="' + on + '" data-act="mpmodel" data-base="' + esc(base) + '" data-model="' + esc(m.id) + '"' + (cur.busy ? ' disabled' : '') + '>' +
        '<span class="mp-ck">' + (on ? CHECK : '') + '</span><span class="mp-nm">' + esc(lb) + '</span>' + (wait ? '<span class="mp-spin" aria-hidden="true"></span>' : '') + '</button>';
    }
    var h = '<div class="mp-hd"><span class="mp-fg"' + (X.face(s.seat) ? ' style="background-image:url(' + esc(X.face(s.seat)) + ')"' : '') + '></span>' +
      '<div class="mp-who"><b>' + esc(name) + '</b><span>' + esc(n.model.baseLabel) + '</span></div>' +
      '<button class="mp-x" data-act="mpclose" aria-label="' + esc(t('mp.close')) + '">' + CLOSE + '</button></div>';
    h += '<div class="mp-sec"><div class="mp-k" id="mpModelK">' + esc(t('mp.model')) + '</div><div class="mp-list" role="radiogroup" aria-labelledby="mpModelK">' + mine.map(function (m) { return row(s.base, m); }).join('') + '</div>';
    if (others.length) {
      h += '<button class="mp-more" data-act="mpother" aria-expanded="' + cur.other + '">' + MORE + '<span>' + esc(t('mp.otherPrograms')) + '</span></button>';
      if (cur.other) h += others.map(function (x) { return '<div class="mp-sub">' + esc(label(x.name, '').baseLabel) + '</div><div class="mp-list" role="radiogroup" aria-label="' + esc(label(x.name, '').baseLabel) + '">' + modelsOf(x).map(function (m) { return row(x.name, m); }).join('') + '</div>'; }).join('');
    }
    h += '<p class="mp-note">' + esc(t('mp.newTalk')) + '</p></div>';
    if (cur.ask) h += '<div class="mp-ask" role="alert"><p>' + esc(t('mp.busy', {name: name})) + '</p><div class="mp-acts"><button class="btn lime sm" data-act="mpstop">' + esc(t('mp.stop')) + '</button><button class="btn soft sm" data-act="mpkeep">' + esc(t('mp.keep')) + '</button></div></div>';
    h += '<div class="mp-sec"><div class="mp-k" id="mpEffK">' + esc(t('member.effort')) + '</div>';
    if (n.e.how === 'flag') {
      h += '<div class="mp-seg" role="radiogroup" aria-labelledby="mpEffK">' + [''].concat(n.e.levels).map(function (lv) {
        var on = (cur.want != null ? cur.want : n.set) === lv, lb = lv ? word(lv) : t('member.effortDefault');   // want：点了、还没回来（或刚存好、快照还没到）的那一档
        return '<button role="radio" aria-checked="' + on + '" class="' + (on ? 'on' : '') + '" data-act="mpeffort" data-effort="' + lv + '"' + (cur.busy ? ' disabled' : '') + (lv ? '' : ' data-tip="' + esc(n.e.now ? t('member.effortDefaultNow', {lv: word(n.e.now)}) : t('member.effortDefault')) + '"') + '>' + esc(lb) + '</button>';
      }).join('') + '</div><p class="mp-note">' + esc(t('member.effortHint')) + '</p>';
    } else h += '<p class="mp-note">' + esc(t(n.e.how === 'own_settings' ? 'member.effortOwn' : n.e.how === 'unverified' ? 'member.effortUnverified' : n.e.how === 'none' ? 'member.effortNone' : 'member.effortLoading', {name: n.model.baseLabel})) + '</p>';
    h += '</div><p class="mp-said' + (cur.bad ? ' bad' : '') + '" role="status" aria-live="polite">' + (cur.said ? (cur.bad ? '' : CHECK) + '<span>' + esc(cur.said) + '</span>' : '') + '</p>';
    return h;
  }

  // 工牌重画以后原来那个元素没了：按成员找回现在的那一张
  function anchor() {
    if (!cur.anchor || !document.body.contains(cur.anchor)) cur.anchor = Array.prototype.filter.call(document.querySelectorAll('#team .badge'), function (b) { return b.dataset.seat === cur.seat; })[0] || null;
    return cur.anchor;
  }
  function place() {
    if (!pop || pop.hidden || !anchor()) return;
    var a = cur.anchor.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight, top = 44, gap = 10;
    var left = a.left - w - gap, y = a.top;
    if (left < 8) { left = Math.max(8, Math.min(innerWidth - w - 8, a.right - w)); y = a.bottom + gap; }   // 左边放不下：放到工牌下面
    pop.style.left = Math.round(left) + 'px';
    pop.style.top = Math.round(Math.max(top, Math.min(innerHeight - h - 8, y))) + 'px';
  }
  function draw() {
    var s = seatOf(cur.seat); if (!s) return close();
    var keep = document.activeElement && pop.contains(document.activeElement) ? document.activeElement : null;
    var key = keep ? (keep.dataset.act || '') + '|' + (keep.dataset.base || '') + '|' + (keep.dataset.model || '') + '|' + (keep.dataset.effort != null ? keep.dataset.effort : '') : '';
    var next = html(s); if (next === sig) return place(); sig = next;
    pop.innerHTML = next; pop.setAttribute('aria-label', t('mp.open', {name: s.name || X.nameOf(s.seat)}));
    if (key) { var again = Array.prototype.filter.call(pop.querySelectorAll('[data-act]'), function (b) { return (b.dataset.act || '') + '|' + (b.dataset.base || '') + '|' + (b.dataset.model || '') + '|' + (b.dataset.effort != null ? b.dataset.effort : '') === key; })[0]; if (again) again.focus(); }
    place();
  }
  function say(text, bad) { cur.said = text || ''; cur.bad = !!bad; draw(); }
  function fresh() {   // 打开时重读一次能选的模型（刚装好、刚登录的也认得出）；读的是核心十分钟内的那份，不起程序
    var C = X.api(); if (!C.bases) return;
    C.bases(false).then(function (r) { if (r && r.ok && Array.isArray(r.bases)) { X.setBases(r.bases); draw(); } }, function () {});
  }
  function open(seat, anchor) {
    if (!X || !seatOf(seat)) return;
    if (pop && !pop.hidden && cur.seat === seat) return close();
    cur = {seat: seat, anchor: anchor, other: false, ask: null, busy: '', said: '', bad: false, want: null, chain: null}; sig = '';
    pop.hidden = false; draw(); fresh();
    var first = pop.querySelector('.mp-opt.on') || pop.querySelector('[data-act]'); if (first) first.focus();
    if (anchor) anchor.setAttribute('aria-expanded', 'true');
  }
  function close(back) {
    if (!pop || pop.hidden) return;
    var a = anchor(); pop.hidden = true; pop.innerHTML = ''; sig = ''; cur.seat = '';
    if (a) { a.setAttribute('aria-expanded', 'false'); if (back && document.body.contains(a)) a.focus(); }
  }
  function send(args, done, failed, who) {   // who：排着队晚一点才发的，发给点的时候那一位
    var C = X.api(), seat = who || cur.seat, f = X.folder(); if (!seat || !C.seat) return;
    return C.seat('set', Object.assign({seat: seat, folder: f}, args)).then(function (r) {
      if (r && r.ok === false) throw new Error(r.why || t('lite.fail'));
      X.changed(); if (cur.seat === seat) done();
    }).then(null, function (e) {
      if (cur.seat !== seat) return; var text = String(e && e.message || e || ''); cur.busy = '';
      if (failed && failed(text)) return;
      say(t('mp.fail', {why: text}), true);
    });
  }
  function pickModel(base, model, stop) {
    var s = seatOf(cur.seat); if (!s || (base === s.base && model === s.model)) return;
    if (!stop && busyNow(s)) { cur.ask = {base: base, model: model}; cur.said = ''; draw(); var b = pop.querySelector('[data-act=mpstop]'); if (b) b.focus(); return; }
    cur.ask = null; cur.busy = base + '\n' + model; say(stop ? t('mp.stopping') : t('mp.saving'));
    send({base: base, model: model, stop: !!stop}, function () { cur.busy = ''; cur.want = null; say(t('mp.savedModel', {model: label(base, model).modelLabel})); },
      function (text) {   // 工牌上还看不出它在干活、核心 seat set 却以 busy 拒了（报错里带「手上有活」）：一样问要不要停下
        if (stop || text.indexOf('手上有活') < 0) return false;
        cur.ask = {base: base, model: model}; cur.said = ''; draw(); return true;
      });
  }
  // 连着点几档：一档一档依次存，和上一次点的比（不和还没刷新的快照比），最后点的那一档就是存下的那一档
  function pickEffort(v) {
    var s = seatOf(cur.seat), st = cur; if (!s || (st.want != null ? st.want : now(s).set) === v) return;
    st.want = v; say(t('mp.saving'));
    st.chain = (st.chain || Promise.resolve()).then(function () {
      return send({effort: v}, function () { if (st.want === v) say(t('mp.savedEffort', {lv: v ? word(v) : t('member.effortDefault')})); },
        function () { if (st.want === v) st.want = null; return false; }, s.seat);   // 没存成：按钮回到存着的那一档，下面报原因
    });
  }

  var ACT = {
    mpclose: function () { close(true); },
    mpother: function () { cur.other = !cur.other; draw(); },
    mpmodel: function (b) { pickModel(b.dataset.base, b.dataset.model, false); },
    mpstop: function () { var a = cur.ask; if (a) pickModel(a.base, a.model, true); },
    mpkeep: function () { cur.ask = null; draw(); },
    mpeffort: function (b) { pickEffort(b.dataset.effort || ''); }
  };
  function attach(ctx) {
    X = ctx;
    pop = document.createElement('div'); pop.className = 'mp'; pop.id = 'memberPop'; pop.setAttribute('role', 'dialog'); pop.hidden = true; document.body.appendChild(pop);
    pop.addEventListener('click', function (e) { var b = e.target.closest('[data-act]'); if (b && ACT[b.dataset.act] && !b.disabled) { e.preventDefault(); e.stopPropagation(); ACT[b.dataset.act](b); } });
    // 点面板和工牌以外的地方就收起；Esc 收起、焦点回工牌
    document.addEventListener('mousedown', function (e) { if (!pop.hidden && !pop.contains(e.target) && !(e.target.closest && e.target.closest('#team .badge'))) close(false); }, true);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !pop.hidden) { e.stopPropagation(); close(true); return; }
      var b = e.target.closest && e.target.closest('#team .badge[data-act=member]');
      if (b && e.target === b && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); open(b.dataset.seat, b); }
    }, true);
    addEventListener('resize', place);
  }
  window.LiteMembers = {attach: attach, open: open, close: function () { close(false); }, refresh: function () { if (pop && !pop.hidden) draw(); }, isOpen: function (seat) { return !!pop && !pop.hidden && (!seat || cur.seat === seat); }, line: line};
})();
