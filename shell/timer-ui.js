/* 定时一页（项目里的二级页面，和交付检查页、后期页同一个层级）：这个项目里到点自己做的事有哪些、做什么、几点做、下一次、上一次的结果；
   Viola提的事项在这里同意或拒绝，生效的可以暂停、恢复、删掉。
   入口：项目页顶上的「定时」按钮（index.html 的 timer-btn），项目里有定时事项才出现，有等你同意的带红点。
   数据和动作都走桥接 creator.timers(op, {folder, id, version})（interface_bridge.py 的 timers，shell/timer_panel.py）：读只拿结构化的字段，
   同意、拒绝、暂停、恢复、删掉一律经 timer 插件自己的命令和闸门，以用户自己的身份；这里不另开路。动作带着页面上看到的那一版（version），
   事项在这以后变了就不做，页面重读。
   页面上用户看得见的字全在 timer-words.js；这个文件只管把变量填进模板、摆位置。
   页面上的字一律用 textContent 写：事项里的话、命令、结果原文都是别人写的，不当 HTML。 */
(function (root) {
  'use strict';
  var POLL_MS = 10000;
  var MAX_ITEMS = 20, MAX_RUNS = 10;

  function words() {
    if (root.CreatorTimerWords) return root.CreatorTimerWords;
    try { return typeof require === 'function' ? require('./timer-words.js') : {}; } catch (e) { return {}; }
  }
  // 填模板：【变量】换成值；没给的变量留空，不把方括号露给用户
  function fill(tpl, vars) {
    return String(tpl == null ? '' : tpl).replace(/【([^】]+)】/g, function (m, k) { return vars && vars[k] != null ? String(vars[k]) : ''; });
  }
  function T(key, vars) { var W = words(); return fill(W[key], vars); }

  function str(v, n) { return typeof v === 'string' ? v.slice(0, n) : ''; }
  function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }

  // ---- 时刻：事项自己写了时区的按它那个时区，没写的按这台电脑的钟 ----
  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function stamp(epoch, tzMinutes, withYear) {
    if (num(epoch) === null || Math.abs(epoch) > 8.64e12) return '';   // 大到日期放不下的（Date 会变成 NaN）当没有，不把 NaN 摆给用户
    var d = new Date(epoch * 1000), y, mo, da, h, mi;
    if (tzMinutes !== null && tzMinutes !== undefined) {
      var s = new Date(epoch * 1000 + tzMinutes * 60000);
      y = s.getUTCFullYear(); mo = s.getUTCMonth() + 1; da = s.getUTCDate(); h = s.getUTCHours(); mi = s.getUTCMinutes();
    } else { y = d.getFullYear(); mo = d.getMonth() + 1; da = d.getDate(); h = d.getHours(); mi = d.getMinutes(); }
    return (withYear ? y + '-' : '') + pad(mo) + '-' + pad(da) + ' ' + pad(h) + ':' + pad(mi);
  }

  // ---- 桥接给的一项，只留页面用的几样 ----
  var KINDS = {say: 1, cmd: 1}, STATUS = {pending: 1, active: 1, paused: 1, done: 1};
  var SOURCES = {self: 1, viola_pending: 1, viola_approved: 1, viola_pref: 1};
  function cleanItem(x) {
    if (!x || typeof x !== 'object') return null;
    var id = str(x.id, 12); if (!id) return null;
    if (x.broken === true) return {id: id, broken: true, version: str(x.version, 40)};
    if (!KINDS[x.kind] || !STATUS[x.status] || !x.sched || typeof x.sched !== 'object') return {id: id, broken: true, version: str(x.version, 40)};
    var s = x.sched, tz = Number.isInteger(s.tz) ? s.tz : null;
    var sched = {type: s.type === 'every' || s.type === 'once' ? s.type : 'daily', hh: num(s.hh), mm: num(s.mm), secs: num(s.secs), at: num(s.at), tz: tz, tzLabel: str(s.tzLabel, 20)};
    var l = x.last && typeof x.last === 'object' && num(x.last.t) !== null ? {t: x.last.t, event: str(x.last.event, 20), why: str(x.last.why, 1500), missed: num(x.last.missed) || 0, catchUp: x.last.catchUp === true} : null;
    return {id: id, broken: false, name: str(x.name, 40).trim(), kind: x.kind, status: x.status, source: SOURCES[x.source] ? x.source : 'self', sched: sched,
      text: str(x.text, 2000), command: str(x.command, 2000), nextDue: num(x.nextDue), missed: x.missed === 'skip' ? 'skip' : 'catch', grace: num(x.grace), version: str(x.version, 40),
      pastOnce: x.pastOnce === true, last: l};
  }
  function cleanRun(r) {
    if (!r || typeof r !== 'object' || num(r.t) === null) return null;
    return {t: r.t, id: str(r.id, 12), event: str(r.event, 20), why: str(r.why, 1500), missed: num(r.missed) || 0, catchUp: r.catchUp === true};
  }
  function cleanView(v) {
    if (!v || typeof v !== 'object' || v.ok === false) return null;
    return {stored: v.stored !== false, items: (Array.isArray(v.items) ? v.items : []).map(cleanItem).filter(Boolean).slice(0, MAX_ITEMS),
      runs: (Array.isArray(v.runs) ? v.runs : []).map(cleanRun).filter(Boolean).slice(0, MAX_RUNS)};
  }

  // ---- 一项的名字、几点做、下一次、上一次 ----
  function nameOf(item) { return item.name || T('unnamed', {'编号': item.id}); }
  function idTag(item) { return item.name ? T('idTag', {'编号': item.id}) : ''; }
  function whenText(item) {
    var s = item.sched, out;
    if (s.type === 'once') out = T('whenOnce', {'时刻': stamp(s.at !== null && s.at !== undefined ? s.at : item.nextDue, s.tz, true)});   // 做完的事项没有下一次了，钟点取规则里记的那一刻
    else if (s.type === 'every') {
      var secs = s.secs || 0, d = secs % 86400 === 0, h = secs % 3600 === 0;
      out = d ? T('whenEveryDay', {'数': secs / 86400}) : h ? T('whenEveryHour', {'数': secs / 3600}) : T('whenEveryMin', {'数': Math.round(secs / 60)});
    } else out = T('whenDaily', {'钟点': pad(s.hh || 0) + ':' + pad(s.mm || 0)});
    if (s.type === 'every' && item.status === 'pending' && s.at != null) out += T('firstAt', {'时刻': stamp(s.at, s.tz, true)});
    return out + (s.tzLabel ? T('tzSuffix', {'时区': s.tzLabel}) : '');
  }
  function nextText(item) {
    if (item.status === 'active' && item.nextDue !== null) return T('nextAt', {'时刻': stamp(item.nextDue, item.sched.tz, true)});
    return T(item.status === 'pending' ? 'nextNonePending' : item.status === 'paused' ? 'nextNonePaused' : 'nextNoneDone');
  }
  // 一次做的结果：event 加错过几次、为什么跳过、是不是补做。short：「最近做过的记录」里用的短说法，别的地方用长说法
  function skipOff(why, item) { return /错过不补/.test(why || '') || (!why && !!item && item.missed === 'skip'); }
  function resultText(event, missed, why, item, viola, short, catchUp) {
    var vars = {'次数': missed, 'Viola称呼': viola}, k = short ? 'rec' : 'res', out;
    if (event === 'started') out = T(k + 'Started', vars);
    else if (event === 'sent') out = T(k + 'Sent', vars);
    else if (event === 'done') out = T(k + 'Done', vars);
    else if (event === 'waiting') out = T(k + 'Waiting', vars);
    else if (event === 'skipped') out = T(k + (skipOff(why, item) ? 'SkipOff' : 'SkipOld'), vars);
    else out = T(k + 'Failed', vars);
    return out + (catchUp ? T('catchUp', vars) : '');
  }
  function lastText(item, viola) {
    if (!item.last) return T('lastNever');
    var l = item.last;
    return T('lastAt', {'时刻': stamp(l.t, null, false), '结果': resultText(l.event, l.missed, l.why, item, viola, false, l.catchUp)});
  }
  // 命令跑完回的原文（「退出码 N。」那一句是软件拼的，去掉，只留工具自己回的字）；一句话那种交话成功没有原文
  function detailOf(item) {
    if (!item.last || item.last.event === 'skipped' || item.last.event === 'started' || item.last.event === 'sent' || (item.kind !== 'cmd' && item.last.event !== 'failed')) return '';
    return item.last.why.replace(/^退出码\s*-?\d+。?/, '').trim();
  }
  function sourceText(item, viola) { return T('by_' + item.source, {'Viola称呼': viola}); }
  function missText(item) {
    return item.missed === 'skip' ? T('missSkip') : T('missCatch', {'小时数': item.grace === null ? '' : Math.round(item.grace * 10) / 10});
  }
  function statusText(item) {
    if (item.status === 'done' && (!item.last || item.last.event !== 'done'))
      return T(({waiting:'resWaiting',failed:'resFailed',sent:'stSent',skipped:'stSkipped'})[item.last && item.last.event] || 'stUnknown');
    return T({pending: 'stPending', active: 'stActive', paused: 'stPaused', done: 'stDone'}[item.status]); }

  // 哪几个按钮：按状态
  var BUTTONS = {pending: ['approve', 'reject'], active: ['pause', 'remove'], paused: ['resume', 'remove'], done: ['remove']};
  function buttonsOf(item) { return item.broken ? ['remove'] : (BUTTONS[item.status] || []).slice(); }

  // ---- 页面 ----
  var host = null, opt = null, api = null, entryBtn = null, state = null, seq = 0, timer = null, drawn = '';
  function fresh(folder) { return {folder: folder, data: null, loading: false, error: '', note: '', busy: {}, confirm: null, epoch: ++seq, failed: false}; }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  function button(cls, text, fn, tip) { var b = el('button', cls, text); b.type = 'button'; b.onclick = fn; if (tip) b.title = tip; return b; }
  function viola() { return opt && opt.viola ? str(opt.viola(), 40) : ''; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ''); }

  function call(op, fields) { return Promise.resolve().then(function () { return api.timers(op, fields); }); }
  function load(folder, quiet) {
    if (!api || typeof api.timers !== 'function' || !folder) return Promise.resolve();
    if (!state || state.folder !== folder) state = fresh(folder);
    var s = state, mine = ++seq; s.listGen = mine;
    if (!quiet) { s.loading = true; draw(); }
    return call('list', {folder: folder}).then(function (r) {
      if (state !== s || s.listGen !== mine) return;
      s.loading = false; var v = cleanView(r);
      if (v) { s.data = v; s.failed = false; } else if (!s.data) s.failed = true;
      drawEntry(); draw();
    }, function () { if (state !== s || s.listGen !== mine) return; s.loading = false; if (!s.data) s.failed = true; drawEntry(); draw(); });
  }
  function tick() {
    var f = opt && opt.folder(); if (!f) return;
    var p = opt.page ? opt.page() : 'project';
    if (p !== 'project' && p !== 'timer') return;   // 别的页面开着时不读
    if (typeof document !== 'undefined' && document.hidden === true) return;   // 窗口最小化或在后面看不见时不读：空闲时不白起后台读
    return load(f, true);
  }

  // 做一件：approve、reject、pause、resume、remove。成了换上桥接带回的清单
  function act(op, item) {
    var s = state; if (!s || s.busy[item.id] || !api) return;
    s.busy[item.id] = true; s.error = ''; s.note = ''; s.confirm = null; s.listGen = ++seq; draw();   // 动作发出去以前发出的读，回来的是动作之前的样子，不再用
    var vars = {'名字': nameOf(item), 'Viola称呼': viola()};
    call(op, {folder: s.folder, id: item.id, version: item.version}).then(function (r) {
      if (state !== s) return;
      delete s.busy[item.id];
      var v = r && cleanView(r.view);
      if (v) { s.data = v; s.failed = false; s.listGen = ++seq; }
      if (r && r.ok === true) {
        vars['时刻'] = r.nextDue ? stamp(r.nextDue, item.sched ? item.sched.tz : null, true) : '';
        s.note = T({approve: 'okApprove', reject: 'okReject', pause: 'okPause', resume: 'okResume', remove: 'okRemove'}[op], vars);
      } else if (r && (r.code === 'changed' || r.code === 'gone')) s.error = T('errChanged', vars);
      else if (r && r.code === 'other_project') s.error = T('errOther', vars);
      else if (r && r.code === 'past') s.error = T(op === 'approve' ? 'approvePast' : 'resumePast', vars);
      else s.error = T('errFail', {'动作': T({approve: 'actApprove', reject: 'actReject', pause: 'actPause', resume: 'actResume', remove: 'actRemove'}[op])}) + (r && r.why ? str(r.why, 600) : '');
      drawEntry(); draw();
    }, function (e) {
      if (state !== s) return;
      delete s.busy[item.id];
      s.error = T('errFail', {'动作': T({approve: 'actApprove', reject: 'actReject', pause: 'actPause', resume: 'actResume', remove: 'actRemove'}[op])}) + plain(e);
      draw();
    });
  }

  var LABELS = {approve: 'btnApprove', reject: 'btnReject', pause: 'btnPause', resume: 'btnResume', remove: 'btnRemove'};
  var TIPS = {approve: 'tipApprove', reject: 'tipReject', pause: 'tipPause', resume: 'tipResume', remove: 'tipRemove'};

  function fact(label, value) {
    var row = el('div', 'tm-fact'); row.append(el('dt', 'tm-k', label), el('dd', 'tm-v', value)); return row;
  }
  function card(item, viola) {
    var s = state, c = el('article', 'tm-card ' + (item.broken ? 'broken' : item.status)); c.dataset.id = item.id;
    if (item.broken) {
      c.append(el('div', 'tm-broken', T('broken', {'编号': item.id})));
    } else {
      var top = el('div', 'tm-top'), tag = el('span', 'tm-tag ' + item.status, statusText(item));
      var tip = T({pending: 'tipPending', active: 'tipActive', paused: 'tipPaused', done: 'tipDone'}[item.status]); if (tip) tag.title = tip;
      var tg = idTag(item);
      top.append(el('h3', 'tm-name', nameOf(item)), tg ? el('span', 'tm-id', tg) : '', tag); c.append(top);
      var what = el('div', 'tm-what');
      what.append(el('div', 'tm-k', T(item.kind === 'say' ? 'whatSay' : 'whatCmd')));
      what.append(item.kind === 'say' ? el('p', 'tm-text', item.text) : el('code', 'tm-cmd', item.command));
      c.append(what);
      var facts = el('dl', 'tm-facts');
      facts.append(fact(T('whenLabel'), whenText(item)), fact(T('nextLabel'), nextText(item)), fact(T('lastLabel'), lastText(item, viola)));
      var extra = detailOf(item);
      if (extra) {
        var d = el('details', 'tm-detail'); d.append(el('summary', '', T('detailLabel')), el('pre', 'tm-pre', extra)); facts.append(d);
      }
      var miss = fact(T('missLabel'), missText(item)), mtip = T('missTip'); if (mtip) miss.title = mtip;
      facts.append(fact(T('byLabel'), sourceText(item, viola)), miss);
      c.append(facts);
    }
    var acts = el('div', 'tm-acts');
    if (s.confirm && s.confirm.id === item.id && s.confirm.version === item.version) {
      acts.append(el('span', 'tm-ask', T('rmAsk', {'名字': item.broken ? item.id : nameOf(item)})));
      acts.append(button('btn sm tm-danger', T('rmYes'), function () { act('remove', item); }), button('btn sm', T('rmNo'), function () { s.confirm = null; draw(); }));
    } else {
      if (!item.broken && item.status === 'pending') acts.append(el('p', 'tm-hint', T((item.kind === 'cmd' ? 'approveHintCmd' : 'approveHint') + (item.sched.type === 'once' ? 'Once' : ''), {'Viola称呼': viola})));
      var row = el('div', 'tm-btns');
      buttonsOf(item).forEach(function (op) {
        var b = button('btn sm' + (op === 'approve' ? ' accent' : ''), T(LABELS[op]), function () { if (op === 'remove') { s.confirm = {id:item.id,version:item.version}; draw(); } else act(op, item); }, T(TIPS[op], {'Viola称呼': viola}));
        if (s.busy[item.id]) b.disabled = true; row.append(b);
      });
      acts.append(row);
    }
    c.append(acts);
    return c;
  }
  function recordRow(r, names) {
    var item = names[r.id], who = item ? nameOf(item) : r.id;
    var result = resultText(r.event, r.missed, r.why, item, viola(), true, r.catchUp);
    return el('li', 'tm-rec', T('recRow', {'时刻': stamp(r.t, null, false), '名字': who, '结果': result}));
  }
  function section(title, note, items, viola, cls) {
    if (!items.length) return null;
    var sec = el('section', 'tm-sec ' + (cls || '')); if (title) sec.append(el('h3', 'tm-sec-h', title)); if (note) sec.append(el('p', 'tm-sec-note', note));
    var list = el('div', 'tm-list'); items.forEach(function (i) { list.append(card(i, viola)); }); sec.append(list); return sec;
  }
  function draw() {
    if (!host || !state) return;
    if (state.confirm && !state.data?.items.some(i=>i.id===state.confirm.id && i.version===state.confirm.version)) state.confirm=null;
    var sig = JSON.stringify([state.data, state.error, state.note, state.confirm, state.busy, state.failed, viola()]);
    if (sig === drawn && host.children.length) return;   // 十秒一读，读回来没变就不重画：按着的键、选中的字、展开的详情都不被冲掉
    drawn = sig;
    host.setAttribute('aria-label', T('pageTitle'));
    var s = state, page = el('div', 'tm-page'), hd = el('div', 'tm-hd'), who = viola();
    var back = button('btn sm tm-back', T('backLabel'), function () { opt.back(); }); back.setAttribute('aria-label', T('backLabel'));
    hd.append(back, el('h2', '', T('pageTitle'))); page.append(hd, el('p', 'tm-intro', T('intro')));
    if (s.note) { var n = el('div', 'tm-note', s.note); n.setAttribute('role', 'status'); page.append(n); }
    if (s.error) { var e = el('div', 'tm-err', s.error); e.setAttribute('role', 'alert'); page.append(e); }
    if (s.failed && !s.data) {
      var f = el('div', 'tm-err'); f.setAttribute('role', 'alert'); f.append(el('span', '', T('loadFail')), button('btn sm', T('refreshLabel'), function () { load(s.folder); })); page.append(f);
    } else if (s.data) {
      var items = s.data.items, byId = {}; items.forEach(function (i) { byId[i.id] = i; });
      if (!items.length) page.append(el('div', 'tm-empty', T('empty', {'Viola称呼': who})));
      var pend = items.filter(function (i) { return !i.broken && i.status === 'pending'; }), live = items.filter(function (i) { return !i.broken && i.status === 'active'; });
      var rest = items.filter(function (i) { return i.broken || i.status === 'paused' || i.status === 'done'; });
      [section(T('secPending'), T('secPendingNote'), pend, who, 'pending'), section(T('secActive'), '', live, who, 'active'), section(T('secOther'), '', rest, who, 'other')].forEach(function (x) { if (x) page.append(x); });
      var rec = el('section', 'tm-sec tm-recs'); rec.append(el('h3', 'tm-sec-h', T('recTitle')));
      if (!s.data.runs.length) rec.append(el('div', 'tm-note', T('recEmpty')));
      else { var ul = el('ul', 'tm-rec-list'); s.data.runs.forEach(function (r) { ul.append(recordRow(r, byId)); }); rec.append(ul); }
      page.append(rec);
    }
    // 没点开的详情、滚动位置别被重画冲掉
    var open = {}; host.querySelectorAll('.tm-card').forEach(function (c) { var d = c.querySelector('details'); if (d && d.open) open[c.dataset.id] = true; });
    var scroller = host, top = scroller.scrollTop;
    host.replaceChildren(page);
    host.querySelectorAll('.tm-card').forEach(function (c) { if (open[c.dataset.id]) { var d = c.querySelector('details'); if (d) d.open = true; } });
    scroller.scrollTop = top;
  }
  function pendingCount() { return state && state.data ? state.data.items.filter(function (i) { return !i.broken && i.status === 'pending'; }).length : 0; }
  function drawEntry() {
    if (!entryBtn) return;
    var n = state && state.data ? state.data.items.length : 0, p = pendingCount();
    entryBtn.classList.toggle('hidden', !n);
    var label = entryBtn.querySelector('.tm-btn-label'); if (label) label.textContent = T('entryLabel');
    var dot = entryBtn.querySelector('.ck-dot'); if (dot) dot.classList.toggle('hidden', !p);
    entryBtn.title = p ? T('entryTipPending', {'条数': p}) : T('entryTipPlain');
  }

  function open() {
    var f = opt.folder(); if (!f) return;
    if (!state || state.folder !== f) state = fresh(f);
    state.note = ''; state.error = ''; state.confirm = null;
    opt.show(); draw(); load(f, !!state.data);
  }
  function forget(f) { state = f ? fresh(f) : null; drawn = ''; if (host) host.replaceChildren(); drawEntry(); if (f) load(f, true); }
  function attach(o) {
    opt = o; api = o.api; host = o.host; entryBtn = o.entry || null; state = null;
    if (entryBtn) entryBtn.onclick = function () { open(); };
    if (timer) { if (root.CreatorBeat) root.CreatorBeat.stop(timer); else root.clearInterval(timer); timer = null; }
    if (o.poll !== false) timer = root.CreatorBeat ? root.CreatorBeat.every(POLL_MS, tick) : root.setInterval(tick, POLL_MS);
    tick();
  }
  var KEYS = ['entryLabel', 'entryTipPlain', 'entryTipPending', 'pageTitle', 'backLabel', 'intro', 'empty', 'loadFail', 'refreshLabel', 'unnamed',
    'stPending', 'stActive', 'stPaused', 'stDone', 'stSent', 'stSkipped', 'stUnknown', 'whatSay', 'whatCmd', 'whenLabel', 'whenDaily', 'whenEveryMin', 'whenEveryHour', 'whenEveryDay', 'firstAt', 'whenOnce', 'tzSuffix',
    'nextLabel', 'nextAt', 'nextNonePending', 'nextNonePaused', 'nextNoneDone', 'lastLabel', 'lastNever', 'lastAt', 'resStarted', 'resSent', 'resDone', 'resWaiting', 'resFailed',
    'resSkipOff', 'resSkipOld', 'catchUp', 'detailLabel', 'byLabel', 'by_self', 'by_viola_approved', 'by_viola_pending', 'by_viola_pref', 'missLabel', 'missCatch', 'missSkip',
    'btnApprove', 'btnReject', 'approveHint', 'approveHintCmd', 'approveHintOnce', 'approveHintCmdOnce', 'idTag', 'secPending', 'secPendingNote', 'secActive', 'secOther', 'missTip',
    'tipPending', 'tipActive', 'tipPaused', 'tipDone', 'tipApprove', 'tipReject', 'tipPause', 'tipResume', 'tipRemove', 'recStarted', 'recSent', 'recDone', 'recWaiting', 'recFailed', 'recSkipOff', 'recSkipOld', 'btnPause', 'btnResume', 'btnRemove', 'resumePast', 'approvePast', 'rmAsk', 'rmYes', 'rmNo',
    'okApprove', 'okReject', 'okPause', 'okResume', 'okRemove', 'errChanged', 'errOther', 'errFail', 'actApprove', 'actReject', 'actPause', 'actResume', 'actRemove', 'broken',
    'recTitle', 'recEmpty', 'recRow'];
  root.TimerUI = {attach: attach, open: open, forget: forget, tick: tick, load: load, draw: draw, fill: fill, stamp: stamp, cleanView: cleanView, cleanItem: cleanItem,
    whenText: whenText, resultText: resultText, nameOf: nameOf, idTag: idTag, nextText: nextText, lastText: lastText, detailOf: detailOf, sourceText: sourceText, missText: missText, buttonsOf: buttonsOf, KEYS: KEYS,
    state: function () { return state ? {folder: state.folder, loading: state.loading, error: state.error, note: state.note, confirm: state.confirm, items: state.data ? state.data.items.map(function (i) { return {id: i.id, status: i.status, broken: i.broken}; }) : null} : null; }};
  if (typeof module !== 'undefined') module.exports = root.TimerUI;
})(typeof window === 'undefined' ? globalThis : window);
