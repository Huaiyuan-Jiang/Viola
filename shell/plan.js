// 计划视图（样张，默认关；renderer.js 里 creatorPage.planPreview 打开）：用户交代的每件事拆成了哪几步、哪几步同时在做、谁在等谁、哪一步在等用户。
// 只用核心已经给的记录算：timeline 的对话层（谁问谁、答的是哪一号、covers）和每件活的开工、结束，state 的席位状态和等用户回答的问题。
// 核心没给的不编：AI 事先列的分步计划、还没开始的后续步骤、「还差几步」都画不出来，所以这里只画已经发生和正在发生的。
// 所有字用 textContent 写，不拼 HTML。引用用户原话的地方加 said 类，页面自查把它当用户自己的话（和对话里用户的气泡一样不算）。
(function (root) {
  'use strict';
  // 每一步的状态：st 是代号，逻辑（颜色、小人、跳转提示、计数）只认它；status 是给人看的字，可以随便改写。
  var WORD = {done: '做完', answered: '你答了', unfinished: '没做完', stopped: '停了', quota: (root.CreatorStatus || require('./status-words.js')).end.quota, blocked: '被拦', broken: '断了', ended: '结束了',
    live: '在干活', doing: '在做', notyet: '还没开工', notreached: '还没到', notback: '还没交回', you: '等你回复', noneed: '不用答了', paused: '停着'};
  var END = {done: 'done', unfinished: 'unfinished', quota: 'quota', blocked: 'blocked', broken: 'broken'};
  function S(st, text) { return {st: st, status: text == null ? WORD[st] : text}; }

  // 用户说的每一句 ask 是一件事；它下面：接活的那位干的活、它问同伴的（同伴再问同伴的也算进来）、它问用户的、最后交回的答复。
  function tasks(events, state, now) {
    events = events || []; state = state || {};
    var names = state.names || {}, seats = {}, waiting = {}, jobs = {}, list = [];
    (state.seats || []).forEach(function (s) { seats[s.seat] = s; });
    (state.for_owner || []).forEach(function (q) { waiting[q.id] = true; });
    events.forEach(function (e) {
      if (e.layer !== 'work' || e.job == null) return;
      if (e.kind === 'start') { jobs[e.job] = {job: e.job, seat: e.seat, start: e.t, end: null, code: null, status: null}; list.push(jobs[e.job]); }
      else if (e.kind === 'end' && jobs[e.job]) { jobs[e.job].end = e.t; jobs[e.job].code = e.code; jobs[e.job].status = e.status; }
    });
    list.sort(function (a, b) { return a.start - b.start; });
    var chat = events.filter(function (e) { return e.layer === 'chat'; });
    function covers(a) { return a.covers && a.covers.length ? a.covers : [a.re]; }
    function answerTo(msg, seat) { return chat.filter(function (a) { return a.kind === 'answer' && a.seat === seat && covers(a).indexOf(msg) >= 0; })[0] || null; }
    function jobAt(seat, t) { var hit = null; list.forEach(function (j) { if (j.seat === seat && j.start <= t + 0.5 && (j.end == null || j.end >= t - 0.5)) hit = j; }); return hit; }
    function jobAfter(seat, t) { for (var i = 0; i < list.length; i++) if (list[i].seat === seat && list[i].start >= t - 0.5) return list[i]; return null; }
    function jobEndingAt(seat, t) { for (var i = 0; i < list.length; i++) if (list[i].seat === seat && list[i].end != null && Math.abs(list[i].end - t) < 1) return list[i]; return null; }
    var out = [], ofJob = {};
    chat.forEach(function (e) {
      if (e.seat !== 'owner' || e.kind !== 'ask') return;
      var ans = answerTo(e.msg, e.to), first = jobAt(e.to, e.t) || jobAfter(e.to, e.t);
      var t = {msg: e.msg, seat: e.to, who: names[e.to] || e.to, start: e.t, text: e.text, answer: ans, endJob: ans ? jobEndingAt(e.to, ans.t) : null, first: first, asks: []};
      out.push(t);
    });
    // 每件活归到哪件事：同一位、在这件事开始之后、结束之前开工的，归最近开始的那件
    list.forEach(function (j) {
      var best = null;
      out.forEach(function (t) { if (t.seat === j.seat && t.start <= j.start + 0.5 && (!t.answer || t.answer.t >= j.start - 0.5)) best = t; });
      if (best) ofJob[j.job] = best;
    });
    // AI 问出去的话：归到问的那位当时在干的活所属的事；问同伴的，同伴接着干的那件活也归进来（它再问别人也就跟着归进来）
    chat.forEach(function (q) {
      if (q.kind !== 'ask' || q.seat === 'owner') return;
      var mine = jobAt(q.seat, q.t), task = mine && ofJob[mine.job];
      if (!task) return;
      var step = {msg: q.msg, t: q.t, from: q.seat, to: q.to, toOwner: q.to === 'owner'};
      if (!step.toOwner) {
        var a = answerTo(q.msg, q.to), job = a ? jobEndingAt(q.to, a.t) : (seats[q.to] && jobs[seats[q.to].job]) || jobAfter(q.to, q.t);
        step.answer = a; step.job = job || null;
        if (job && !ofJob[job.job]) ofJob[job.job] = task;
      } else {
        step.waiting = !!waiting[q.msg];
        step.answer = chat.filter(function (a) { return a.seat === 'owner' && a.kind === 'answer' && covers(a).indexOf(q.msg) >= 0; })[0] || null;
      }
      task.asks.push(step);
    });
    return out.map(function (t) { return shape(t, seats, names, now); });
  }

  // 核心给的席位说法（seat.text）照原样显示，代号按席位状态码定
  function words(job, seat) {
    if (job && job.end != null) return S(job.status === 'cancelled' ? 'stopped' : END[job.code] || 'ended');
    if (seat && seat.code && seat.code !== 'idle') return S(seat.code === 'waiting' ? 'waiting' : 'live', seat.text || WORD.live);
    return S(job ? 'live' : 'notyet');
  }
  var TONE = {done: 'done', answered: 'done', you: 'you', unfinished: 'bad', stopped: 'bad', quota: 'quota', blocked: 'bad', broken: 'bad', notyet: 'idle', notreached: 'idle', notback: 'idle'};
  function tone(st) { return TONE[st] || 'live'; }

  // 一件事画成几列：第 1 列接活；之后每批同时问出去的（3 秒内）一列，同一列里的是同时在做的；最后一列交回给用户（或者接活的那位现在的样子）
  function shape(t, seats, names, now) {
    var cols = [], seat = seats[t.seat], end = t.answer ? t.answer.t : null;
    var firstAsk = t.asks.length ? t.asks[0].t : null;
    cols.push([Object.assign({who: t.seat, name: t.who, what: '接活', short: t.who + ' 接活', from: t.start, to: firstAsk || end || null,
      line: !firstAsk && !end && seat ? seat.line : ''}, firstAsk || end ? S('done') : words(t.first, seat))]);
    var batch = null;
    t.asks.forEach(function (q) {
      var node;
      if (q.toOwner) node = Object.assign({who: 'owner', name: '', what: '回答它的问题', short: '回答问题', from: q.t, to: q.answer ? q.answer.t : null, msg: q.msg}, S(q.waiting ? 'you' : q.answer ? 'answered' : 'noneed'));
      else {
        var s = seats[q.to], w = q.answer ? words(q.job) : words(q.job, s);
        node = Object.assign({who: q.to, name: names[q.to] || q.to, what: (names[q.from] || q.from) + '问的', from: q.job ? q.job.start : q.t, to: q.job && q.job.end != null ? q.job.end : null, line: !q.answer && s && s.code !== 'idle' ? s.line : ''}, w);
      }
      if (batch && q.t - batch.t <= 3 && !q.toOwner && !batch.owner) batch.nodes.push(node);
      else { batch = {t: q.t, owner: q.toOwner, nodes: [node]}; cols.push(batch.nodes); }
    });
    var last;
    if (t.answer) { var got = words(t.endJob); last = Object.assign({who: t.seat, name: t.who, what: '交回给你', short: t.who + ' 交回', from: t.answer.t, to: t.answer.t, files: (t.answer.files || []).length, msg: t.answer.msg}, got.st === 'ended' ? S('done') : got); }
    else if (t.asks.length) {
      var busy = seat && seat.code !== 'idle' && seat.code !== 'waiting';
      last = Object.assign({who: t.seat, name: t.who, what: '收尾交回', short: t.who + ' 收尾', from: null, to: null, line: busy ? seat.line : ''},
        busy ? S('live', seat.text || WORD.live) : S(seat && seat.code === 'waiting' ? 'notreached' : 'notback'));
    }
    if (last) cols.push([last]);
    cols.forEach(function (c) { c.forEach(function (n) { n.tone = tone(n.st); }); });
    var whole = t.answer ? {st: last.st, status: last.status} : S(t.asks.some(function (q) { return q.waiting; }) ? 'you' : seat && seat.code !== 'idle' ? 'doing' : 'paused');
    return {msg: t.msg, title: t.text, seat: t.seat, who: t.who, start: t.start, end: end, status: whole.status, st: whole.st, tone: whole.st === 'paused' ? 'bad' : tone(whole.st), cols: cols, steps: cols.length,
      elapsed: Math.max(0, (end || now) - t.start)};
  }

  // ---- 画 ----
  function dur(s) { s = Math.round(s); return s < 60 ? s + ' 秒' : s < 3600 ? Math.round(s / 60) + ' 分钟' : (s / 3600).toFixed(1).replace(/\.0$/, '') + ' 小时'; }
  function title(text, n) { var t = String(text || '').replace(/@「([^」]+)」/g, '$1').replace(/\s+/g, ' ').trim(); return t.length > n ? t.slice(0, n) + '…' : t; }
  function el(doc, tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  var STATE = {done: 'ended:done', answered: 'ended:done', unfinished: 'ended:unfinished', stopped: 'ended:unfinished', quota: 'ended:quota', blocked: 'ended:blocked', broken: 'ended:broken', you: 'waiting:owner', waiting: 'waiting:peer'};

  function node(doc, n, opt, now) {
    var box = el(doc, 'div', 'pl-node ' + n.tone);
    var face = el(doc, 'span', 'pl-face'); face.append(opt.face(n.who, STATE[n.st] || (n.tone === 'live' ? 'working:say' : ''))); box.append(face);
    var mid = el(doc, 'div', 'pl-mid'), top = el(doc, 'div', 'pl-top');
    if (n.name) top.append(el(doc, 'b', '', n.name), el(doc, 'span', 'pl-what', n.what)); else top.append(el(doc, 'b', '', n.what));
    mid.append(top);
    var sub = el(doc, 'div', 'pl-sub'), chip = el(doc, 'span', 'pl-chip ' + n.tone, n.status); sub.append(chip);
    // 不到 1 秒的不写（「用了 0 秒」没有信息）
    var time = n.from != null && n.to != null ? (n.to - n.from >= 1 ? '用了 ' + dur(n.to - n.from) : '') : n.from != null && n.tone === 'live' ? '已经 ' + dur(now - n.from) : '';
    if (n.files) time = (time ? time + ' · ' : '') + '动了 ' + n.files + ' 个文件';
    if (time) sub.append(el(doc, 'span', 'pl-time', time));
    mid.append(sub);
    if (n.line && n.line !== n.status) mid.append(el(doc, 'div', 'pl-line', n.line));
    box.append(mid);
    if (n.msg && opt.jump) { box.classList.add('can'); box.title = n.st === 'you' ? '跳到它问你的那句，在那里回复' : '跳到对话里的这一句'; box.onclick = function () { opt.jump(n.msg); }; }
    return box;
  }
  function card(doc, t, opt, now) {
    var box = el(doc, 'div', 'pl-card ' + t.tone), hd = el(doc, 'div', 'pl-hd');
    var h = el(doc, 'button', 'pl-title said', title(t.title, 40)); h.type = 'button'; h.title = '跳到对话里你说的这句'; if (opt.jump) h.onclick = function () { opt.jump(t.msg); };
    hd.append(el(doc, 'span', 'pl-dot ' + t.tone), h, el(doc, 'span', 'pl-meta', '走了 ' + t.steps + ' 步' + (t.elapsed >= 1 ? ' · ' + (t.end ? '用了 ' : '已经 ') + dur(t.elapsed) : '')));
    box.append(hd);
    var flow = el(doc, 'div', 'pl-flow');
    t.cols.forEach(function (c, i) {
      if (i) flow.append(el(doc, 'div', 'pl-link' + (c.length > 1 || t.cols[i - 1].length > 1 ? ' fan' : '')));
      var col = el(doc, 'div', 'pl-col'), head = el(doc, 'div', 'pl-step', '第 ' + (i + 1) + ' 步' + (c.length > 1 ? ' · ' + c.length + ' 件同时做' : ''));
      col.append(head); c.forEach(function (n) { col.append(node(doc, n, opt, now)); }); flow.append(col);
    });
    box.append(flow);
    return box;
  }
  function row(doc, t, opt) {
    var r = el(doc, 'button', 'pl-row ' + t.tone); r.type = 'button'; r.title = '跳到对话里你说的这句'; if (opt.jump) r.onclick = function () { opt.jump(t.msg); };
    r.append(el(doc, 'span', 'pl-dot ' + t.tone), el(doc, 'span', 'pl-rt said', title(t.title, 60)));
    var who = el(doc, 'span', 'pl-faces'); var seen = {};
    t.cols.forEach(function (c) { c.forEach(function (n) { if (!seen[n.who] && n.who !== 'owner') { seen[n.who] = 1; who.append(opt.face(n.who, '')); } }); });
    r.append(who, el(doc, 'span', 'pl-chip ' + t.tone, t.status), el(doc, 'span', 'pl-time', t.steps + ' 步' + (t.elapsed >= 1 ? ' · ' + dur(t.elapsed) : '')));
    return r;
  }

  // 项目页最上面：在做的、等你的整件画开；做完的收成一行，点开看最近的几件。整块最高 opt.max 像素、自己滚；可以收起。
  function project(doc, list, opt, now) {
    var live = list.filter(function (t) { return !t.end; }), done = list.filter(function (t) { return t.end; }).reverse();
    var box = el(doc, 'div', 'plan'), hd = el(doc, 'div', 'plan-hd');
    var you = live.filter(function (t) { return t.st === 'you'; }).length;
    var sum = live.length ? (live.length - you ? '在做 ' + (live.length - you) + ' 件' : '') + (you ? (live.length - you ? ' · ' : '') + '等你 ' + you + ' 件' : '') : list.length ? '现在没有在做的事' : '还没交代过事';
    var showDone = opt.doneOpen == null ? !live.length : !!opt.doneOpen;
    var tg = el(doc, 'button', 'plan-toggle'); tg.type = 'button'; tg.setAttribute('aria-expanded', String(!opt.collapsed));
    tg.append(el(doc, 'span', 'plan-chev'), el(doc, 'b', '', '这个项目的事'), el(doc, 'span', 'plan-sum', sum));
    tg.onclick = function () { opt.toggle && opt.toggle(); };
    hd.append(tg); box.append(hd);
    if (opt.collapsed) { box.classList.add('closed'); return box; }
    if (done.length) {
      var db = el(doc, 'button', 'plan-donebtn' + (showDone ? ' on' : ''), '做完的 ' + done.length + ' 件'); db.type = 'button'; db.setAttribute('aria-pressed', String(showDone));
      db.onclick = function () { opt.toggleDone && opt.toggleDone(!showDone); }; hd.append(db);
    }
    if (!live.length && !(done.length && showDone)) return box;   // 没事、或者只有做完的而且收着：只留标题这一行
    var body = el(doc, 'div', 'plan-body'); body.style.maxHeight = (opt.max || 300) + 'px';
    live.forEach(function (t) { body.append(card(doc, t, opt, now)); });
    if (done.length && showDone) {
      var d = el(doc, 'div', 'plan-done');
      done.slice(0, 4).forEach(function (t, i) { d.append(i === 0 && !live.length ? card(doc, t, opt, now) : row(doc, t, opt)); });
      if (done.length > 4) d.append(el(doc, 'div', 'plan-more', '更早的 ' + (done.length - 4) + ' 件在对话里'));
      body.append(d);
    }
    box.append(body);
    return box;
  }

  // ── 目标卡顶条：核心在 .creator/goal.json 里记的五行目标卡，折成项目页顶上一条 ──
  // 折着：一行目标加预计；展开：五行事（目标、交付物、不做、成功标准、预计）。值可能是数组（交付物列了几条），join 成一行。
  function oneLine(v, n) { var t = Array.isArray(v) ? v.join('、') : String(v == null ? '' : v); t = t.replace(/\s+/g, ' ').trim(); return n && t.length > n ? t.slice(0, n) + '…' : t; }
  var GOAL_ROWS = [['goal', '目标'], ['deliverables', '交付物'], ['not_doing', '不做'], ['success', '成功标准'], ['eta', '预计']];
  function goalBar(doc, goal, opt) {
    opt = opt || {};
    var g = goal || {}, collapsed = !!opt.collapsed;
    var box = el(doc, 'div', 'goal' + (collapsed ? ' closed' : ''));
    var hd = el(doc, 'button', 'goal-toggle'); hd.type = 'button'; hd.setAttribute('aria-expanded', String(!collapsed));
    hd.title = collapsed ? '展开这五行事' : '折成一行';
    var sum = oneLine(g.goal, 40) || '这件活要做成什么，Viola开工前会先回一张五行目标卡';
    hd.append(el(doc, 'span', 'plan-chev'), el(doc, 'b', '', '这个项目的目标'));
    // 折着才在头上写一行目标和预计；展开时下面五行里已经有，头上不再重复
    if (collapsed) { hd.append(el(doc, 'span', 'goal-sum', sum)); if (g.eta) hd.append(el(doc, 'span', 'goal-eta', '预计 ' + oneLine(g.eta, 20))); }
    hd.onclick = function () { opt.toggle && opt.toggle(); };
    box.append(hd);
    if (collapsed) return box;
    var body = el(doc, 'div', 'goal-body'), said = 0;
    GOAL_ROWS.forEach(function (r) {
      var text = oneLine(g[r[0]], 0);
      if (!text) return; said++;
      var row = el(doc, 'div', 'goal-row');
      row.append(el(doc, 'span', 'goal-k', r[1]), el(doc, 'span', 'goal-v', Array.isArray(g[r[0]]) ? g[r[0]].join('；') : String(g[r[0]])));
      body.append(row);
    });
    if (!said) body.append(el(doc, 'div', 'goal-row', '目标卡还是空的，Viola开工前会先回一张。'));
    box.append(body);
    return box;
  }

  // 首页：每个最近的项目一行，这个项目现在在做的那件（没有就是最近做完的那件）画成一串小步，点一下进项目
  function home(doc, projects, opt, now) {
    var box = el(doc, 'div', 'plan-home');
    projects.forEach(function (p) {
      var list = p.tasks || [], cur = list.filter(function (t) { return !t.end; }).pop() || list[list.length - 1];
      var r = el(doc, 'button', 'ph-row' + (cur ? ' ' + cur.tone : '')); r.type = 'button'; r.onclick = function () { opt.open && opt.open(p.folder); };
      var left = el(doc, 'div', 'ph-left'); left.append(el(doc, 'b', 'ph-name', p.name));
      var sub = el(doc, 'span', 'ph-sub', cur ? (cur.end ? '最近做完：' : '在做：') : '还没交代过事');
      if (cur) sub.append(el(doc, 'span', 'said', title(cur.title, 34)));
      left.append(sub);
      r.append(left);
      var steps = el(doc, 'div', 'ph-steps');
      if (cur) cur.cols.forEach(function (c, i) {
        if (i) steps.append(el(doc, 'span', 'ph-arrow'));
        var col = el(doc, 'span', 'ph-col');
        c.forEach(function (n) { var s = el(doc, 'span', 'ph-step ' + n.tone); s.append(opt.face(n.who, STATE[n.st] || ''), el(doc, 'span', 'ph-sn', n.short || n.name), el(doc, 'span', 'ph-ss', n.status)); col.append(s); });
        steps.append(col);
      });
      r.append(steps);
      var right = el(doc, 'div', 'ph-right');
      // 整件的状态不再单写一个标签：左边的色条和每一步上的字已经说了，这里只写时间
      if (cur) right.append(el(doc, 'span', 'pl-time', (cur.end ? dur(now - cur.end) + '前做完' : '已经 ' + dur(cur.elapsed))));
      r.append(right);
      box.append(r);
    });
    return box;
  }

  // 目标卡按项目各存一份：换项目时先画这个项目自己的那份（没有就不画），不拿上一个项目的；
  // 每个项目的请求带代次，晚回来的旧请求不盖新的。load(folder) 回 true 表示这次读到的被采用了（页面再画一次）。
  function goalStore(read) {
    var cache = new Map(), asked = new Map(), seqs = new Map();
    return {
      get: function (folder) { var c = cache.get(folder); return c ? c.data : null; },
      set: function (folder, data) { cache.set(folder, {data: data || null}); asked.set(folder, Date.now()); seqs.set(folder, (seqs.get(folder) || 0) + 1); },
      fresh: function (folder, ms) { var t = asked.get(folder); return t != null && Date.now() - t < ms; },
      load: async function (folder) {
        var mine = (seqs.get(folder) || 0) + 1; seqs.set(folder, mine); asked.set(folder, Date.now());
        var data; try { data = await read(folder); } catch (e) { data = null; }
        if (seqs.get(folder) !== mine) return false;
        cache.set(folder, {data: data || null}); return true;
      }
    };
  }

  var api = {tasks: tasks, project: project, home: home, goalBar: goalBar, goalStore: goalStore, dur: dur, WORD: WORD};
  root.CreatorPlan = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
