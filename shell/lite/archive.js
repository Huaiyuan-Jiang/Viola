// 新界面的项目归档：左栏每个项目悬停时右上角一个小「收起」按钮，点了进归档（不删）；左下角一条很淡的线加小加号，点开是归档里的项目，
// 能放回、能删。删之前先问，写清删什么、不删什么（主进程 archive-host.cjs 按项目在磁盘上的样子算好给过来）。
// 和 lite.js 分开放，lite.js 只多挂一个 window.LiteShelf（取字、现在是哪个项目、离开这个项目、重读左栏）。字都是 arch.* 键，在 界面文字.js 里。
'use strict';
(function () {
  var C = window.creator, L = C && C.lite, S = window.LiteShelf;
  if (!L || !L.archive || !S) return;
  function $(id) { return document.getElementById(id); }
  function t(k, v) { return S.t(k, v); }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); }
  function why(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']*': /, '').replace(/^(\w*Error: )+/, ''); }
  function size(b) { b = +b || 0; return b >= 1073741824 ? (b / 1073741824).toFixed(1) + ' GB' : b >= 1048576 ? Math.max(1, Math.round(b / 1048576)) + ' MB' : Math.max(1, Math.round(b / 1024)) + ' KB'; }
  var BOX = '<svg class="ic" viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="4.5" rx="1.2"/><path d="M5.5 9v9.5a1 1 0 0 0 1 1h11a1 1 0 0 0 1-1V9M10 13h4"/></svg>';
  var items = [], popOpen = false, ask = null, toastT = null;

  // ── 左栏每个项目上的「收起」：左栏重画（innerHTML）以后再挂一次 ──
  var list = $('projList');
  function decorate() {
    Array.prototype.forEach.call(list.querySelectorAll('.rp-item[data-proj]'), function (p) {
      if (p.querySelector('.arch-put')) return;
      var b = document.createElement('span'); b.className = 'arch-put'; b.setAttribute('role', 'button'); b.setAttribute('aria-label', t('put'));
      b.dataset.tip = t('putTip'); b.innerHTML = BOX; p.appendChild(b);
    });
  }
  new MutationObserver(decorate).observe(list, {childList: true}); decorate();
  // 抢在 lite.js 的「点项目就打开」前面：点的是小按钮就只收起来
  list.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('.arch-put'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    var p = b.closest('[data-proj]'); if (p) put(p.dataset.proj, (p.querySelector('.rp-lb') || {}).textContent || '');
  }, true);

  // 收的正是眼前这个项目：先离开它（停掉对它的轮询，主进程收的时候会关掉它的桥接），收不成（成员在干活）再回到它
  function put(folder, name) {
    var leaving = S.folder() === folder;
    if (leaving) S.leave();
    new Promise(function (ok) { setTimeout(ok, leaving ? 300 : 0); }).then(function () { return L.archive('put', folder); }).then(function (r) {
      if (r && r.busy) { toast(t('busy')); if (leaving) S.open(folder); return; }
      return S.reload().then(function () { readList(); toast(t('putDone', {name: name}), function () { back(folder, name); }); });
    }, function (e) { toast(t('fail') + why(e)); if (leaving) S.open(folder); });
  }
  function back(folder, name) {
    return L.archive('back', folder).then(function () { return S.reload(); }).then(function () { return readList().then(function () { toast(t('backDone', {name: name})); }); }, function (e) { toast(t('fail') + why(e)); readList(); });
  }

  // ── 左下角的入口：一条很淡的线加一个小加号 ──
  var shelf = document.createElement('button'); shelf.type = 'button'; shelf.className = 'arch-shelf'; shelf.id = 'archShelf';
  shelf.setAttribute('aria-label', t('title')); shelf.innerHTML = '<span class="ln"></span><span class="pl"><svg viewBox="0 0 10 10"><path d="M5 1.5v7M1.5 5h7"/></svg></span>';
  $('rail').appendChild(shelf);
  var pop = document.createElement('div'); pop.className = 'arch-pop'; pop.id = 'archPop'; pop.hidden = true; pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', t('title'));
  document.body.appendChild(pop);
  shelf.onclick = function (e) { e.stopPropagation(); popOpen = !popOpen; paintPop(); if (popOpen) readList(); };
  document.addEventListener('click', function (e) { if (popOpen && !pop.contains(e.target) && !shelf.contains(e.target) && !(ask && $('archAsk') && $('archAsk').contains(e.target))) { popOpen = false; paintPop(); } });
  document.addEventListener('keydown', function (e) { if (e.key !== 'Escape') return; if (ask) { if (!ask.busy) { ask = null; paintAsk(); } } else if (popOpen) { popOpen = false; paintPop(); } });

  // 放满 90 天自动删：每行写还剩几天；最后 7 天写「几天后自动删除」（红），入口上一个小点；每天最多冒一句。
  // 主进程只有在新界面真画出过「快到期」以后（notice），再过 3 天才删；删掉的下次读的时候说一句（swept → seen）。
  // 窗口看不见、不在前台（最小化、收进托盘、在别的软件后面）时不冒、不记 notice、不清 swept，等窗口回到前台再读一次
  var swept = [], WARN = 'creator-archive-warned', told = {}, day = '';   // told：这次打开软件已经告诉过主进程、没记上的（比如已经不是项目了），不反复去问
  function seeing() { return document.visibilityState === 'visible' && document.hasFocus(); }
  function soon() { return items.filter(function (i) { return i.soon; }); }
  // 「今天」按主进程的钟算（list 给的 day），和它算剩几天用的是同一个钟
  function warnedToday() { try { return !!day && localStorage.getItem(WARN) === day; } catch (e) { return false; } }
  function markWarned() { try { localStorage.setItem(WARN, day); } catch (e) { /* 存不下：明天以前可能多说一次 */ } }
  // 告诉主进程用户看到了哪几个快到期的：只在窗口看得见、在前台时，一个一个说（弹层留在后台时轮询重画，不能算看到）
  function noticed() {
    if (!seeing()) return Promise.resolve();
    var now = soon().filter(function (i) { return !i.noticed && !told[i.folder]; });
    now.forEach(function (i) { told[i.folder] = 1; });
    return Promise.all(now.map(function (i) { return L.archive('notice', i.folder).catch(function () { return null; }); })).then(function (rs) {
      var r = rs.filter(function (x) { return x && Array.isArray(x.items); }).pop(); if (r) { items = r.items; paintPop(); }
    });
  }
  var unfinished = [];
  function readList() {
    return L.archive('list').then(function (r) {
      unfinished = (r && r.unfinished) || [];
      items = r && Array.isArray(r.items) ? r.items : []; swept = r && Array.isArray(r.swept) ? r.swept : []; day = r && r.day != null ? String(r.day) : '';
      items.forEach(function (i) { if (i.noticed) delete told[i.folder]; });   // 记上了的不用再管；主进程以后把提醒作废了，还能再提醒
      paintPop();
      if (!seeing()) return;
      if (swept.length) { toast(t('sweptDone', {names: swept.map(function (x) { return '「' + x.name + '」'; }).join('')})); L.archive('seen').catch(function () {}); swept = []; }
      else if (soon().length && !popOpen && !warnedToday()) {
        var n = soon(), d = Math.min.apply(null, n.map(function (i) { return i.days; }));
        toast(d > 0 ? t('soonToast', {n: n.length, d: d}) : t('soonToday', {n: n.length}), function () { popOpen = true; paintPop(); }, t('look'));
        markWarned(); noticed();
      }
    }, function () {});
  }
  function left(i) {
    if (i.protected) return '<span class="due">' + esc(t('protected')) + '</span>';
    if (i.gone) return '<span class="gone">' + esc(t('gone')) + '</span>';
    return i.soon ? '<span class="due">' + esc(i.days > 0 ? t('autoIn', {d: i.days}) : t('autoToday')) + '</span>' : '<span class="days">' + esc(t('daysLeft', {d: i.days})) + '</span>';
  }
  function paintPop() {
    shelf.dataset.tip = t('shelfTip', {n: items.length}); shelf.classList.toggle('on', popOpen); shelf.classList.toggle('has', items.length > 0); shelf.classList.toggle('soon', soon().length > 0);
    pop.hidden = !popOpen; if (!popOpen) { if (tst) placeToast(); return; }
    var r = $('rail').getBoundingClientRect(); pop.style.left = (r.right + 8) + 'px';
    pop.innerHTML = '<div class="hd"><b>' + esc(t('title')) + '</b><span>' + esc(items.length ? String(items.length) : '') + '</span></div>' +
      '<p class="rule">' + esc(t('rule')) + '</p>' +
      (unfinished.length ? '<p class="rule">' + esc(t('unfinished',{paths:unfinished.join('、')})) + '</p>' : '') +
      (items.length ? '<div class="rows">' + items.map(function (i) {
        return '<div class="row" data-folder="' + esc(i.folder) + '"><div class="nm"><b>' + esc(i.name) + '</b>' + left(i) + '</div>' +
          '<button class="btn soft sm" data-arch="back"' + (i.gone ? ' disabled' : '') + '>' + esc(t('back')) + '</button><button class="btn quiet sm del" data-arch="del">' + esc(t('del')) + '</button></div>';
      }).join('') + '</div>' : '<p class="empty">' + esc(t('empty')) + '</p>');
    if (tst) placeToast();
    // 打开的归档里画出了快到期的：告诉主进程用户看到了（还没记的才记，从这一刻起 3 天后才会删）
    if (soon().some(function (i) { return !i.noticed && !told[i.folder]; })) noticed();
  }
  pop.addEventListener('click', function (e) {
    var b = e.target.closest('[data-arch]'); if (!b || b.disabled) return;
    var row = b.closest('[data-folder]'), f = row.dataset.folder, item = items.filter(function (i) { return i.folder === f; })[0] || {name: ''};
    if (b.dataset.arch === 'back') back(f, item.name);
    else { ask = {folder: f, name: item.name, plan: null, note: '', busy: false}; paintAsk(); plan(f); }
  });
  function plan(f) { L.archive('plan', f).then(function (p) { if (ask && ask.folder === f) { ask.plan = p; paintAsk(); } }, function (err) { if (ask && ask.folder === f) { ask.note = t('fail') + why(err); paintAsk(); } }); }

  // ── 删之前问一次：删什么、不删什么 ──
  var scrim = document.createElement('div'); scrim.className = 'scrim arch-scrim'; scrim.id = 'archAsk'; document.body.appendChild(scrim);
  function li(s) { return '<li>' + esc(s) + '</li>'; }
  function paintAsk() {
    scrim.classList.toggle('show', !!ask); if (!ask) { scrim.innerHTML = ''; return; }
    // 先一句说这是哪一种项目（删的范围不一样），再列删什么、留什么，最后说能不能找回、断电了怎么办
    var p = ask.plan, will = [], keep = [], lead = '', warn = [];
    if (p && (p.mode === 'whole')) {
      lead = t('kindWhole'); warn = [t('noUndo'), t('resume')];
      will.push(t('wholeFolder', {path: p.folder}));
      will.push(t(p.more ? 'wholeMore' : 'wholeIn', {files: p.files, size: size(p.bytes)}));
      if (p.exports) will.push(t('exports', {n: p.exports}));
      keep.push(t('keepOrig'));
      if (p.linked) keep.push(t('keepLinks', {n: p.linked}));
    } else if (p && p.mode === 'records') {
      lead = t(p.unsure ? 'kindUnsure' : 'kindRecords'); warn = [t('noUndoRecords'), t('resume')];   // 认不出是不是小薇建的（没标记的旧项目等）：照实说认不出
      will.push(t('records'));
      keep.push(t('keepFolder', {path: p.folder})); keep.push(t('keepOrig'));
      if (p.linked) keep.push(t('keepLinks', {n: p.linked}));
    }
    var gone = p && (p.mode === 'gone' || p.mode === 'notProject');
    scrim.innerHTML = '<div class="sheet arch-ask" role="dialog" aria-modal="true" aria-label="' + esc(t('delTitle', {name: ask.name})) + '">' +
      '<div class="hd"><h2>' + esc(t('delTitle', {name: ask.name})) + '</h2></div>' +
      (!p ? '<p class="wait">' + esc(ask.note || t('reading')) + '</p>' : gone ? '<p>' + esc(t('goneTip')) + '</p>' :
        '<p class="lead">' + esc(lead) + '</p>' +
        '<div class="part will"><h3>' + esc(t('delWill')) + '</h3><ul>' + will.map(li).join('') + '</ul></div>' +
        '<div class="part keep"><h3>' + esc(t('delKeep')) + '</h3><ul>' + keep.map(li).join('') + '</ul></div>' +
        '<div class="warn">' + warn.map(function (w) { return '<p>' + esc(w) + '</p>'; }).join('') + '</div>') +
      (p && ask.note ? '<p class="note">' + esc(ask.note) + '</p>' : '') +
      '<div class="acts"><button class="btn soft sm" data-ask="no">' + esc(t('cancel')) + '</button>' +
      '<button class="btn sm danger" data-ask="go"' + (!p || ask.busy ? ' disabled' : '') + '>' + esc(ask.busy ? t('working') : gone ? t('drop') : t('go')) + '</button></div></div>';
  }
  scrim.addEventListener('click', function (e) {
    if (!ask) return;
    if (e.target === scrim) { if (!ask.busy) { ask = null; paintAsk(); } return; }
    var b = e.target.closest('[data-ask]'); if (!b || b.disabled) return;
    if (b.dataset.ask === 'no') { if (!ask.busy) { ask = null; paintAsk(); } return; }
    var a = ask; a.busy = true; a.note = ''; paintAsk();
    L.archive('remove', a.folder, a.plan && a.plan.mode, a.plan && a.plan.id || '').then(function (r) {
      a.busy = false;
      // 确认屏开着时文件夹变了，删的范围和上面写的不一样了：没删，重新算一遍给用户看
      if (r && r.changed) { a.plan = null; a.note = t('changed'); paintAsk(); plan(a.folder); return; }
      if (r && r.protected) { a.note = t('protected'); paintAsk(); return; }
      if (r && r.locked) { a.note = t('locked'); paintAsk(); return; }
      if (r && r.busy) { a.note = t('delBusy'); paintAsk(); return; }
      if (r && r.ok) S.forget(a.folder);
      ask = null; paintAsk(); readList().then(function () { toast(r && r.mode !== 'whole' && r.mode !== 'records' ? t('goneDone', {name: a.name}) : r && r.left ? t('left', {name: a.name, n: r.left}) : t('deleted', {name: a.name})); });
    }, function (err) { a.busy = false; a.note = t('fail') + why(err); paintAsk(); });
  });

  // ── 左下角冒一句（收起来以后能撤销） ──
  var tst = document.createElement('div'); tst.className = 'arch-toast'; tst.id = 'archToast'; tst.setAttribute('role', 'status'); document.body.appendChild(tst);
  // 归档弹层开着时冒在它上面，不压着（弹层后打开的也挪上去）
  function placeToast() { tst.style.bottom = popOpen ? (innerHeight - pop.getBoundingClientRect().top + 8) + 'px' : ''; tst.style.left = popOpen ? pop.style.left : ''; }
  function toast(text, undo, label) {
    clearTimeout(toastT);
    tst.innerHTML = '<span>' + esc(text) + '</span>' + (undo ? '<button class="u">' + esc(label || t('undo')) + '</button>' : '');
    tst.classList.add('show'); placeToast();
    var u = tst.querySelector('.u'); if (u) u.onclick = function () { tst.classList.remove('show'); undo(); };
    toastT = setTimeout(function () { tst.classList.remove('show'); }, undo ? 8000 : 5000);
  }

  readList();
  setInterval(readList, 30 * 60 * 1000);   // 开着好几天也能看到快到期、自动删掉了
  window.addEventListener('focus', readList); document.addEventListener('visibilitychange', function () { if (seeing()) readList(); });
  // 自查用（?check=1 时才有）：读归档弹层和确认屏现在写着什么
  if (/[?&]check=1(&|$)/.test(location.search)) window.liteArchiveDebug = {
    items: function () { return items.slice(); },
    pop: function () { return popOpen ? Array.prototype.map.call(pop.querySelectorAll('.row'), function (r) { return r.dataset.folder; }) : null; },
    ask: function () { return ask ? {folder: ask.folder, mode: ask.plan && ask.plan.mode, will: Array.prototype.map.call(scrim.querySelectorAll('.will li'), function (n) { return n.textContent; }), keep: Array.prototype.map.call(scrim.querySelectorAll('.keep li'), function (n) { return n.textContent; }), lead: (scrim.querySelector('.arch-ask .lead') || {}).textContent || '', warn: Array.prototype.map.call(scrim.querySelectorAll('.arch-ask .warn p'), function (n) { return n.textContent; }), note: ask.note} : null; },
    toast: function () { return tst.classList.contains('show') ? tst.textContent : ''; },
    rows: function () { return Array.prototype.map.call(pop.querySelectorAll('.row'), function (r) { return [r.dataset.folder, (r.querySelector('.nm span') || {}).textContent || '', (r.querySelector('.nm span') || {}).className || '']; }); },
    soonDot: function () { return shelf.classList.contains('soon'); },
    reload: readList
  };
})();
