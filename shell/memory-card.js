// 知识沉淀确认卡：做完视频后小薇总结出要记住的习惯，在对话最底下出一张卡让用户勾。
// 数据在用户目录（tools/memory_line.py），这里经桥接 userProfile(op,{memory:{…}}) 现读现写，项目记录里只有卡号。
// 接入：renderer.js 换项目、每次补读目标卡时调 CreatorMemory.show(项目文件夹)；记忆文件一变（creator.onMemory）马上读；剪辑页导出整片成功（creator.onCut 的 export-done）时请小薇总结。
// 不弹系统窗口、不抢焦点。
(function (root) {
  'use strict';
  var W = {
    title: '要记住这些习惯吗（{p}）',
    foot: '勾上的会记住，以后所有项目都照着做；没勾的不记，也不再提。',
    scopedFoot: '勾选后按标明的范围记住。没有范围标记的个人习惯适用于所有项目。',
    keep: '记住勾上的 {n} 条', none: '都不记', later: '晚点再定', edit: '改', save: '保存', cancel: '取消',
    unfold: '展开', fold: '收起',
    said: '你说过', measured: '来自成片', replaces: '会替换：{t}',
    failed: 'Viola 这次没总结出来，下面只列了成片参数，需要的可以直接勾上。',
    done: '记住了 {n} 条，没记 {m} 条。', toSettings: '去设置里看', close: '关闭提示',
    laterDone: '还有 {n} 条等你确认，之后可以去设置的「记忆」里处理。',
    fail: '没成功：{w}，再试一次。', badge: '有 {n} 条记忆等你确认',
    clash: '和原来记的「{t}」冲突，留哪条？', keepNew: '留这条', keepOld: '留原来的', clashFirst: '有 {n} 条和原来记的冲突，先选留哪条。'
  };
  function f(s, o) { return String(s).replace(/\{(\w)\}/g, function (_, k) { return o[k] == null ? '' : o[k]; }); }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function why(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('')[0].replace(/[。.]$/, '') || '出了点问题'; }
  function api() { return root.creator && typeof root.creator.userProfile === 'function' ? root.creator : null; }
  function call(op, memory) {
    var a = api(); if (!a) return Promise.resolve(null);
    return a.userProfile(op, {memory: memory || {}}).then(function (r) { if (r && r.ok === false) throw Error(r.why || r.error || '没成功'); return r; });
  }
  var NOTE_MS = 8000;
  function later(fn, ms) { return typeof root.setTimeout === 'function' ? root.setTimeout(fn, ms) : 0; }
  function stopTimer(id) { if (id && typeof root.clearTimeout === 'function') root.clearTimeout(id); }
  var state = {folder: null, cards: [], gen: 0, epoch: 0, notes: {}, noteNodes: {}, noteTimers: {}, noteArmed: {}, noteHover: {}, noteFocus: {}, at: 0, page: 'project', opened: null};   // opened：浮着的卡里用户点开的那张（默认收成一行，不挡播放器和时间线）
  function clearNoteTimer(id) { if (state.noteTimers[id]) { stopTimer(state.noteTimers[id]); delete state.noteTimers[id]; } }
  function isNoteHeld(id) { return !!(state.noteHover[id] || state.noteFocus[id]); }
  function forgetNote(id) { clearNoteTimer(id); delete state.noteArmed[id]; delete state.noteHover[id]; delete state.noteFocus[id]; delete state.noteNodes[id]; }
  function dismissNote(id) {
    forgetNote(id);
    if (id in state.notes) { delete state.notes[id]; paint(); }
  }
  // 只有用户看得见（已经起算）、鼠标和焦点都不在上面时才计时
  function scheduleNote(id) {
    clearNoteTimer(id);
    if (!(id in state.notes) || !state.noteArmed[id] || isNoteHeld(id)) return;
    state.noteTimers[id] = later(function () { delete state.noteTimers[id]; dismissNote(id); }, NOTE_MS);
  }
  function setNote(id, text) { forgetNote(id); state.notes[id] = text; }
  function clearAllNotes() {
    Object.keys(state.notes).forEach(forgetNote);
    state.notes = {}; state.epoch++;
  }
  // 功能教程（ui/feature-help.js）是模态对话框，开着时整个页面点不了，提示虽然画着也算看不见
  function helpOpen() { var h = root.CreatorFeatureHelp; return !!(h && typeof h.active === 'function' && h.active()); }
  // 看得见：窗口没藏起来，没被教程挡着，节点在页面上而且有大小（全屏预览把浮层设成 display:none、提示放在没显示的对话页里，都算看不见）
  function shown(n) {
    if (!n || document.hidden || helpOpen() || n.isConnected === false || typeof n.getBoundingClientRect !== 'function') return false;
    var r = n.getBoundingClientRect(); return r.width > 0 && r.height > 0;
  }
  // 悬停和焦点按现在的样子重新认：提示换了地方、刚露出来时收不到 mouseenter/focusin
  function feel(id, n) {
    var act = document.activeElement;
    if (typeof n.matches === 'function' && n.matches(':hover')) state.noteHover[id] = true; else delete state.noteHover[id];
    if (act && n.contains(act)) state.noteFocus[id] = true; else delete state.noteFocus[id];
  }
  // 计时从看得见那一刻起算；还没满时间又看不见了（进了全屏、窗口最小化、教程挡着），等再露出来重新给满时间
  function syncNotes() {
    Object.keys(state.notes).forEach(function (id) {
      var node = state.noteNodes[id] && state.noteNodes[id].node, seen = shown(node);
      if (seen && !state.noteArmed[id]) { state.noteArmed[id] = true; feel(id, node); scheduleNote(id); }
      else if (!seen && state.noteArmed[id]) { clearNoteTimer(id); delete state.noteArmed[id]; delete state.noteHover[id]; delete state.noteFocus[id]; }   // 藏起来的收不到离开事件
    });
  }
  // 剪辑页上浮层收成贴底一行（提示条或收起的卡）时，给剪辑页底下让出浮层那么高，时间线整块在它上面，排满轨道、滚到底也不压最后一条
  function dock() {
    var fl = document.getElementById('memory-float'), cut = document.getElementById('cut-page'), body = document.body, px = 0;
    if (fl && cut && !fl.hidden && (fl.classList.contains('folded') || fl.classList.contains('note-only'))) {
      var a = fl.getBoundingClientRect(), b = cut.getBoundingClientRect();
      if (a.height > 0 && b.height > 0) px = Math.max(0, Math.ceil(b.bottom - a.top + 4));
    }
    if (body && body.style && typeof body.style.setProperty === 'function') body.style.setProperty('--mem-dock', px + 'px');
  }
  // 浮层或对话页那一处露出来、藏起来、变大小（退出全屏、换页、窗口拉宽拉窄文字换行）时重新看一遍
  var seenWatch = typeof root.ResizeObserver === 'function' ? new root.ResizeObserver(function () { syncNotes(); dock(); }) : null;
  if (typeof document.addEventListener === 'function') document.addEventListener('visibilitychange', syncNotes);
  if (typeof root.addEventListener === 'function') root.addEventListener('creator-feature-help', syncNotes);   // 教程开、关时 feature-help.js 发的
  // 把 box 的孩子排成 kids：已经在对的位置上的不动（拔下来再插回去，焦点会丢）
  function place(box, kids) {
    Array.prototype.slice.call(box.children).forEach(function (n) { if (kids.indexOf(n) < 0) n.remove(); });
    kids.forEach(function (k, i) { if (box.children[i] !== k) box.insertBefore(k, box.children[i] || null); });
  }
  // 出片后页面自己跳到剪辑页（也可能在看片、检查等页），对话页看不见，卡就浮在当前页的右下角，用户当下就看得到
  var AWAY = {cut: 1, review: 1, check: 1, post: 1, timer: 1, previs: 1};

  function host() {
    var chat = document.getElementById('chat'); if (!chat) return null;
    var h = document.getElementById('memory-card');
    if (!h) { h = el('div', 'mem-host'); h.id = 'memory-card'; chat.after(h); if (seenWatch) seenWatch.observe(h); }
    return h;
  }
  function floater() {
    var h = document.getElementById('memory-float'), body = document.body || document.documentElement;
    if (!h && body && body.append) { h = el('div', 'mem-float'); h.id = 'memory-float'; h.setAttribute('role', 'status'); body.append(h); if (seenWatch) seenWatch.observe(h); }
    return h;
  }
  function badge(n) {
    var nav = document.getElementById('nav-settings'); if (!nav) return;
    var b = nav.querySelector('.mem-badge');
    if (!n) { if (b) b.remove(); nav.removeAttribute('data-mem-waiting'); return; }
    if (!b) { b = el('span', 'mem-badge'); nav.append(b); }
    b.textContent = String(n); b.setAttribute('aria-label', f(W.badge, {n: n})); b.title = f(W.badge, {n: n});
    nav.setAttribute('data-mem-waiting', String(n));
  }
  function goSettings() {
    var nav = document.getElementById('nav-settings'); if (nav) nav.click();
    setTimeout(function () { try { if (root.CreatorSettings) { root.CreatorSettings.show('general'); root.CreatorSettings.reveal('memory'); } } catch (e) {} }, 60);
  }

  function row(item, pick, edits, drafts, redraw) {
    var r = el('div', 'mem-row'), box = el('input'); box.type = 'checkbox'; box.checked = pick[item.id] === true;
    box.setAttribute('aria-label', item.text); box.onchange = function () { pick[item.id] = box.checked; redraw(); };
    var topic = el('span', 'mem-topic', item.topic || '其他');
    var text = el('span', 'mem-text', edits[item.id] != null ? edits[item.id] : item.text);
    var tags = el('span', 'mem-tags');
    if (item.scope) tags.append(el('span', 'mem-tag', item.scope + ' · ' + (item.kind || '偏好')));
    if (item.said) tags.append(el('span', 'mem-tag said', W.said));
    if (item.measured) tags.append(el('span', 'mem-tag', W.measured));
    if (item.replaces && !clashOf(item)) tags.append(el('span', 'mem-tag', f(W.replaces, {t: item.replaces})));
    var change = el('button', 'btn sm mem-edit', W.edit); change.type = 'button';
    // 改到一半的字记在 drafts 里：卡被重画（记忆文件变了、别的请求回来了）时照样摊开、字不丢
    var editing = function (value, focus) {
      var input = el('input', 'mem-input'); input.value = value; input.maxLength = 200; input.dataset.item = String(item.id);
      input.oncompositionstart = function () { input.composing = true; };
      input.oncompositionend = function () { input.composing = false; drafts[item.id] = input.value; };
      drafts[item.id] = value; input.oninput = function () { drafts[item.id] = input.value; };
      var ok = el('button', 'btn sm accent', W.save), no = el('button', 'btn sm', W.cancel); ok.type = no.type = 'button';
      var wrap = el('span', 'mem-editing'); wrap.append(input, ok, no); text.replaceWith(wrap); change.hidden = true; if (focus) input.focus();
      ok.onclick = function () { var v = input.value.replace(/\s+/g, ' ').trim(); if (input.composing || !v) { input.focus(); return; } delete drafts[item.id]; edits[item.id] = v; if (pick[item.id] !== null) pick[item.id] = true; redraw(); };   // 冲突还没选的，改字不替用户选
      no.onclick = function () { delete drafts[item.id]; redraw(); };
      input.onkeydown = function (e) { e.stopPropagation(); if (e.isComposing || e.keyCode === 229) return; if (e.key === 'Enter') ok.click(); else if (e.key === 'Escape') no.click(); };
    };
    change.onclick = function () { editing(text.textContent, true); };
    r.append(box, topic, text, tags, change);
    if (drafts[item.id] != null) editing(drafts[item.id], false);
    return r;
  }

  // 和原来记的说法相反（tools/memory_line.py 判的）：这条下面一句话加两个按钮。「留这条」= 勾上并删掉原来那条，「留原来的」= 不勾；没选不能记
  function clashOf(item) { return Array.isArray(item.clash) && item.clash.length ? item.clash.join('」「') : null; }
  function clashLine(item, pick, redraw) {
    var line = el('div', 'mem-clash'); line.append(el('span', null, f(W.clash, {t: clashOf(item)})));
    [[true, W.keepNew], [false, W.keepOld]].forEach(function (x) {
      var on = pick[item.id] === x[0], b = el('button', 'btn sm' + (on ? ' accent' : ''), x[1]); b.type = 'button'; b.setAttribute('aria-pressed', String(on));
      b.onclick = function () { pick[item.id] = x[0]; redraw(); }; line.append(b);
    });
    return line;
  }

  function card(c, after, fold) {   // fold：浮着时才有，true 是收成一行、false 是展开，要有个按钮切换
    var pick = c._pick || (c._pick = {}), edits = c._edits || (c._edits = {}), drafts = c._drafts || (c._drafts = {});
    c.items.forEach(function (i) { if (!(i.id in pick)) pick[i.id] = clashOf(i) && !i.measured ? null : !i.measured; });   // null：冲突的还没选
    var box = el('section', 'mem-card'); box.setAttribute('aria-label', f(W.title, {p: c.project || ''}));
    var title = el('h3', 'mem-title', f(W.title, {p: c.project || ''}));
    if (fold == null) box.append(title);
    else {
      var hd = el('div', 'mem-hd'), tog = el('button', 'btn sm', fold ? W.unfold : W.fold); tog.type = 'button';
      tog.setAttribute('aria-expanded', fold ? 'false' : 'true');
      tog.onclick = function () { state.opened = fold ? c.id : null; paint(); };
      hd.append(title, tog); box.append(hd);
    }
    if (c.failed) box.append(el('p', 'mem-sum', W.failed)); else if (c.summary) box.append(el('p', 'mem-sum', c.summary));
    var redraw = function () { var fresh = card(c, after, fold); if (box.parent || box.parentNode) box.replaceWith(fresh); };   // 只重画这一张（对话里、设置里各自那张）
    var list = el('div', 'mem-list'); c.items.forEach(function (i) { list.append(row(i, pick, edits, drafts, redraw)); if (clashOf(i)) list.append(clashLine(i, pick, redraw)); }); box.append(list);
    box.append(el('p', 'mem-foot', c.items.some(function (x) { return x.scope; }) ? W.scopedFoot : W.foot));
    var n = c.items.filter(function (i) { return pick[i.id] === true; }).length;
    var later = el('button', 'btn sm', W.later), keep = el('button', 'btn sm accent', n ? f(W.keep, {n: n}) : W.none), say = el('span', 'mem-say');
    later.type = keep.type = 'button'; if (c.state === 'later') later.hidden = true;   // 设置里已经「晚点再定」的卡
    var acts = el('div', 'mem-acts'); acts.append(say, later, keep); box.append(acts);
    var busy = function (on) { later.disabled = keep.disabled = on; };
    // 请求回来时已经换了工程：不写提示、不重画现在这个工程的卡，只把左栏的数对上
    var landed = function (epoch, text) {
      if (epoch !== state.epoch) { call('cards', {folder: ''}).then(function (r) { badge(r && r.waiting || 0); }).catch(function () {}); return; }
      setNote(c.id, text); refresh();
    };
    keep.onclick = function () {
      var open = c.items.filter(function (i) { return pick[i.id] === null; }).length;
      if (open) { say.textContent = f(W.clashFirst, {n: open}); return; }
      var out = {}, swap = [], seen = {};
      for (var i of c.items) {
        if (pick[i.id] !== true) continue;
        var v = drafts[i.id] != null ? drafts[i.id].replace(/\s+/g, ' ').trim() : edits[i.id];
        var input = box.querySelector('.mem-input[data-item="' + i.id + '"]');
        if (v === '' || (input && input.composing)) { say.textContent = '请先把这条记忆写完。'; if (input) input.focus(); return; }
        out[i.id] = v == null ? null : v;
        if (clashOf(i)) { swap.push(i.id); seen[i.id] = i.clash; }
      }
      var epoch = state.epoch;
      busy(true);
      call('confirm', {card: c.id, keep: out, replace: swap, seen: seen}).then(function (r) {
        landed(epoch, f(W.done, {n: r ? r.kept : 0, m: r ? r.dropped : 0})); if (after) after(r);
      }).catch(function (e) { busy(false); say.textContent = f(W.fail, {w: why(e)}); });
    };
    later.onclick = function () {
      var epoch = state.epoch;
      busy(true);
      call('later', {card: c.id}).then(function (r) { landed(epoch, f(W.laterDone, {n: r ? r.waiting : 0})); if (after) after(r); })
        .catch(function (e) { busy(false); say.textContent = f(W.fail, {w: why(e)}); });
    };
    return box;
  }

  // 同一条提示一直用同一个节点：重画时不换，焦点和悬停留在上面
  function note(id, text) {
    var had = state.noteNodes[id]; if (had && had.text === text) return had.node;
    var line = el('div', 'mem-note'); line.append(el('span', 'mem-note-text', text));
    var go = el('button', 'mem-link', W.toSettings); go.type = 'button'; go.onclick = function () { dismissNote(id); goSettings(); };
    var x = el('button', 'mem-x', '×'); x.type = 'button'; x.setAttribute('aria-label', W.close); x.title = W.close;
    x.onclick = function () { dismissNote(id); };
    line.addEventListener('mouseenter', function () { state.noteHover[id] = true; clearNoteTimer(id); });
    line.addEventListener('mouseleave', function () { delete state.noteHover[id]; scheduleNote(id); });
    // focusin/focusout 只能用 addEventListener（元素上没有 onfocusin 属性）；焦点在两个按钮之间挪不算离开
    line.addEventListener('focusin', function () { state.noteFocus[id] = true; clearNoteTimer(id); });
    line.addEventListener('focusout', function (e) { if (e && e.relatedTarget && line.contains(e.relatedTarget)) return; delete state.noteFocus[id]; scheduleNote(id); });
    line.append(go, x);
    state.noteNodes[id] = {node: line, text: text};
    return line;
  }

  function paint() {
    var h = host(); if (!h) return;
    var open = state.cards.filter(function (c) { return c.state === 'open'; });
    var away = !!AWAY[state.page] && !!state.folder, fl = floater(), now = open[open.length - 1];
    var fold = away && fl && now ? state.opened !== now.id : null;   // 浮在别的页上时默认收成一行；点「展开」才摊开
    // 正在改的那一条：卡重画后把光标放回去
    var act = document.activeElement, typing = act && act.dataset && act.dataset.item != null && (h.contains(act) || fl && fl.contains(act))
      ? {item: act.dataset.item, a: act.selectionStart, b: act.selectionEnd} : null;
    var parts = open.slice(-1).map(function (c) { return card(c, null, fold); });   // 只有最新一张能操作；旧卡没处理的条目已经并进新卡
    var hasCard = parts.length > 0;
    Object.keys(state.notes).forEach(function (id) {
      if (open.some(function (c) { return c.id === id; })) return;
      parts.unshift(note(id, state.notes[id]));
    });
    // 同一张卡只放一处：用户在对话页就放对话底下，在别的项目页就浮在那一页上
    var box = h;
    if (away && fl) {
      place(h, []); h.hidden = true;
      place(fl, parts); fl.hidden = !parts.length;
      fl.classList.toggle('folded', fold === true);
      fl.classList.toggle('note-only', !hasCard && parts.length > 0);
      box = fl;
    } else {
      place(h, parts); h.hidden = !parts.length;
      if (fl) { place(fl, []); fl.hidden = true; fl.classList.remove('folded', 'note-only'); }
    }
    if (typing) {
      var input = Array.prototype.filter.call(box.querySelectorAll('.mem-input'), function (n) { return n.dataset.item === typing.item; })[0];
      if (input) { input.focus(); if (typeof input.setSelectionRange === 'function' && typing.a != null) input.setSelectionRange(typing.a, typing.b); }
    }
    syncNotes(); dock();
  }
  // renderer.js 的 page() 换页时调：离开或回到对话页，卡跟着换地方。换了地方的提示收不到 mouseleave/focusout，悬停和焦点按现在的样子重新认
  function pageChanged(which) {
    state.page = String(which || '');
    paint();
    Object.keys(state.noteNodes).forEach(function (id) {
      feel(id, state.noteNodes[id].node);
      if (isNoteHeld(id)) clearNoteTimer(id); else if (!state.noteTimers[id]) scheduleNote(id);
    });
  }

  function refresh() {
    var folder = state.folder, gen = ++state.gen;
    if (!folder) {   // 首页、设置页：没有卡要画，左栏的数照样跟上
      state.cards = []; paint();
      return call('cards', {folder: ''}).then(function (r) { if (gen === state.gen && !state.folder) badge(r && r.waiting || 0); }).catch(function () {});
    }
    return call('cards', {folder: folder}).then(function (r) {
      if (gen !== state.gen || folder !== state.folder) return;
      var old = {}; state.cards.forEach(function (c) { old[c.id] = c; });
      state.cards = (r && Array.isArray(r.cards) ? r.cards : []).map(function (c) { var o = old[c.id]; if (o) { c._pick = o._pick; c._edits = o._edits; c._drafts = o._drafts; } return c; });
      badge(r && r.waiting || 0); paint();
    }).catch(function () {});
  }

  // renderer.js 每次画项目页都会调（一秒可能好几次）：换了项目马上读，同一个项目 15 秒内不再读；窗口看不见时不读
  function show(folder) {
    var now = Date.now();
    if (folder !== state.folder) { state.folder = folder || null; state.cards = []; clearAllNotes(); state.at = 0; paint(); }
    if (document.hidden || now - (state.at || 0) < 15000) return Promise.resolve();
    state.at = now;
    return refresh();
  }

  // 剪辑页自己导出了整片：请小薇总结（只导一段、试看的不算）
  function onCut(type, data, folder) {
    if (type !== 'export-done' || !data || !folder || data.range && Number(data.range.from) > 0) return;
    var m = {folder: folder}; if (Number.isInteger(data.width)) m.width = data.width; if (Number.isInteger(data.height)) m.height = data.height;
    if (data.loudness && typeof data.loudness.to === 'number') m.loudness = data.loudness.to;
    call('wrap', m).catch(function () {});
  }
  if (root.creator && typeof root.creator.onCut === 'function') root.creator.onCut(onCut);
  // 记忆文件变了（小薇写下了卡、设置里点了记住；main 进程用 fs.watch 看着，见 memory-watch.cjs）：马上读一次，不等页面重画、不受 15 秒限制
  function changed() { state.at = Date.now(); return refresh(); }
  if (root.creator && typeof root.creator.onMemory === 'function') root.creator.onMemory(changed);

  root.CreatorMemory = {pageChanged: pageChanged, show: show, refresh: refresh, cardNode: card, words: W, _onCut: onCut, _changed: changed};
})(typeof window !== 'undefined' ? window : globalThis);
