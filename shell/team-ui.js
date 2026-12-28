/* 这一页管的几件事：
   - Waiting：发了话、AI 还没开口的这段时间算谁在等、谁正在开工（sent，这个窗口自己记下的「刚发了一句」，不靠核心的状态）。
     对话要像微信、飞书群聊，等回话就是那一位的头像加三个跳的点（renderer.js 的 drawTyping 照 dots() 画），
     对话里不出现「开始干活了，还没说话，已经等了几秒」这种句子。这一行在说话框上面，只在要用户知道的时候出来：
     正在停、没停住、停下了、开工时软件出错、按了停以后又发话、它没在干活也没回你。停的按钮在说话框上面那排（drawStops）。
   - Stop：让谁停下（等回话那一行和说话框上面的停的按钮都走这里）：按了马上说「正在停」，停没停住照实说。
   - NewProject：首页「新建项目」：起名字、看得到建在哪（默认放哪在设置里换）。项目名字现在就是文件夹名（核心还没有单独的项目名）。
   - Team：成员栏「加一位」、每位旁边直接点模型就能换、点开一位能去掉它。能选的模型只从软件后台读（creator.bases），
     不写死任何一家；加一位、去掉一位、换模型只交给软件后台（creator.seat）。
   - Settings：设置页（ui/settings.js 画）「AI 服务」那一栏的新建项目时会有谁、这台电脑上接好了哪些：这里给数据，换模型、加一位、去掉用这里的选模型面板和确认。
   所有字用 textContent 写，不拼 HTML。 */
(function (root) {
  'use strict';
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function button(cls, text, fn) { var b = el('button', cls, text); b.type = 'button'; if (fn) b.onclick = fn; return b; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']*': (Error: )?/, ''); }
  // 名字末尾是数字或字母（「助手 1」）时，后面紧跟汉字要隔一个空格
  function sp(name) { name = String(name || ''); return /[0-9A-Za-z]$/.test(name) ? name + ' ' : name; }

  // ── 发了话，AI 还没开口 ──
  // 窗口重开以后没有 sent 了：你最后说的那句话，后面它（你说给谁就是谁）还没回话、也没在问你，也算在等。at 是你那句话的时间（毫秒）。
  // 只看你说给的那一位：别的成员先说了一句，不算它回了。
  function pending(items, events, questions) {
    var mine = -1;
    for (var i = items.length - 1; i >= 0; i--) { if (items[i].type === 'msg' && items[i].seat === 'owner') { mine = i; break; } }
    if (mine < 0 || !items[mine].id) return null;
    var seat = (items[mine].to && items[mine].to.seat) || 'viola';
    if (asking(questions, seat)) return null;
    for (var j = mine + 1; j < items.length; j++) { if (items[j].type === 'msg' && items[j].seat === seat) return null; }
    var ev = (events || []).filter(function (e) { return e.id === items[mine].id; })[0];
    if (!ev || typeof ev.t !== 'number') return null;
    return {seat: seat, at: ev.t * 1000};
  }
  function spoke(items, seat) { return (items || []).filter(function (m) { return m.type === 'msg' && m.seat === seat; }).length; }
  function asking(questions, seat) { return (questions || []).some(function (q) { return !q.sender || q.sender === seat; }); }

  // sent：这个窗口刚发出去的一句（folder、seat、at、ai=发的时候已有几条 AI 的话）；stop：最近一次让谁停下（见 Stop）；
  // quiet：每个项目、每位最近一次停下的时间，比它早的「在等」不再提
  // stops：每一位一份停的记录（项目|席位），不是只记最后按的那一位（连着让两位停，第一位的点又出来、它停没停住也没人说）
  var W = {box: null, hooks: null, sent: null, stops: {}, quiet: {}, starting: null};
  var RANK = {failed: 0, stopping: 1, unsure: 2, done: 3};
  // 这个项目里还要说的停的记录（停下了只留半分钟），最要紧的在前：没停住、正在停、还说不准、停下了；同一种按得晚的在前
  function stopsHere() {
    var h = W.hooks, folder = h && h.folder(), out = [];
    for (var k in W.stops) { var r = W.stops[k]; if (r.folder === folder && !(r.phase === 'done' && Date.now() - r.at > 30000)) out.push(r); }
    return out.sort(function (a, b) { return RANK[a.phase] - RANK[b.phase] || b.at - a.at; });
  }
  function crashedSince(at) {
    var p = W.hooks.process && W.hooks.process();
    return !!p && p.kind === 'shell.end' && p.status === 'crashed' && typeof p.t === 'number' && p.t * 1000 >= at - 1000;
  }
  function line(cls, text, act) {
    var box = W.box, t = box.querySelector('.wl-text');
    if (!t) { box.replaceChildren(el('span', 'wl-dot'), t = el('span', 'wl-text'), el('span', 'wl-act')); }
    box.className = 'wait-line' + (cls ? ' ' + cls : '');
    if (t.textContent !== text) t.textContent = text;
    var a = box.querySelector('.wl-act'), key = act ? act.key : '';
    if (a.dataset.key !== key) { a.dataset.key = key; a.replaceChildren(); if (act) a.append(button('btn sm stop', act.text, act.run)); }
  }
  // 这一行出来时，对话里「还没有消息」收起来（刚发出去、核心还没记下你那句话时两句会打架）
  function shown(on) { W.box.classList.toggle('hidden', !on); var e = document.getElementById('empty'); if (e) e.classList.toggle('wl-on', on); }
  // 每次画完这一行，页面跟着画「在打字」的那几行（同一份判断，状态对得上）
  function drawWaiting() { W.starting = null; drawLine(); if (W.hooks && W.hooks.after) W.hooks.after(); }
  function drawLine() {
    var h = W.hooks; if (!h || !W.box) return;
    if (h.blocked()) { shown(false); return; }
    var folder = h.folder();
    // 核心的回话还没来（stopping）也照按下的时间判：过了 SETTLE 还在干活就是没停住
    stopsHere().forEach(function (x) { if (!x.error && (x.phase === 'unsure' || x.phase === 'failed' || (x.phase === 'stopping' && Date.now() - x.at >= SETTLE))) judge(x); });
    // 停的请求本身报错（机器忙没回话、核心出错）以后，那一位后来自己停了：这条记录作废，「没停下」那行收起，停的按钮回来（原来一直挂着）
    stopsHere().forEach(function (x) { if (!x.error) return; var s = h.seatState(x.seat) || {}; if (!h.active(s.code) && s.code !== 'waiting' && (s.job === null || s.job === undefined)) delete W.stops[x.folder + '|' + x.seat]; });
    // 停的结果优先：没停住、正在停、停下了（停下了只留半分钟）；几位都在停时说最要紧的那一位，其余的点照样不出
    var all = stopsHere(), r = all[0];
    if (r) {
      // 还没停下的每一位都说（几位时各带名字），都停下了才说停下了
      // 只说没停下的：「正在让谁停下」按钮上已经写着「正在停…」，停成了按钮和三个点没了就看得出，这两种不另说
      // 按停后 QUIET 毫秒内这一行什么都不说（正常按停一两秒就停住，不闪「正在停」）；过了还没停住才说正在停，没停住随时说
      var told = all.filter(function (x) { return x.phase === 'failed' || ((x.phase === 'unsure' || x.phase === 'stopping') && Date.now() - x.at >= QUIET); }), failed = told.filter(function (x) { return x.phase === 'failed'; });
      if (!told.length) { shown(false); W.box.replaceChildren(); return; }
      var say = function (x) { var t = x.phase === 'stopping' ? UNSURE : x.text; return told.length > 1 && t.indexOf(x.who) < 0 ? x.who + '：' + t : t; };
      // 只有「没停住」给再按一次（没停住的几位一起再停）；「正在停，还没停下」时核心已经在停了，再按也一样，等它停下这一行会自己变
      var again = failed.length ? {key: 'again:' + failed.map(function (x) { return x.seat; }).join(','), text: '再按一次停下', run: function () { failed.forEach(function (x) { stopSeat(x.seat, x.who); }); }} : null;
      line(failed.length ? 'bad' : '', told.map(say).join(' '), again);
      shown(true); return;
    }
    // 系统提示（灰框）在说某位的活没好好结束：「它没在干活、再说一句」这一行不另说，免得两处说同一件事；停的结果上面已经照说
    if (h.notice && h.notice()) { shown(false); return; }
    var p = null;
    if (W.sent && W.sent.folder === folder) {
      if (spoke(h.items(), W.sent.seat) > W.sent.ai || asking(h.questions(), W.sent.seat)) W.sent = null;   // 它说话了，或者在问你
      else p = W.sent;
    }
    if (!p) { var q = pending(h.items(), h.events(), h.questions()); if (q && q.at > (W.quiet[folder + '|' + q.seat] || 0)) p = q; }
    if (!p) { shown(false); W.box.replaceChildren(); return; }
    var state = h.seatState(p.seat) || {}, who = h.name(p.seat) || 'Viola';
    var working = h.active(state.code), waiting = state.code === 'waiting', holding = state.job !== null && state.job !== undefined;
    // 「叫它开工」「开工前的准备」只在看得到它真在这一步时说：这个窗口刚交出去、还在交（handing），
    // 刚发出 GRACE 毫秒以内（核心的状态还没跟上），交话的那件还在跑（busy，只认这个窗口刚说给它的那句），或者核心说它手上有一件（空闲但 job 有号）。
    // 窗口关掉时桥接会停掉自己起的活，重开以后这些都没有；这时它确实没在干活，照实说，不再说「还在准备」。
    var mineNow = !!W.sent && W.sent.folder === folder && W.sent.seat === p.seat;
    var starting = holding || (mineNow && (Date.now() - W.sent.at < GRACE || (p.handing && h.answering()) || h.busy()));
    if (!working && !waiting && crashedSince(p.at)) {
      line('bad', '叫' + sp(who) + '开工时软件出错停了，这句话可能没交到它手上。再发一次试试。', null);
    } else if (working || waiting || starting) {
      // 在干活、在等别的成员、在开工：对话里是它的头像加三个点，这一行不说话；它在干什么在右边成员那一栏，停的按钮在说话框上面那排
      if (starting && !working && !waiting) W.starting = p.seat;
      shown(false); return;
    } else {
      line('still', sp(who) + '现在没在干活，你最后这句话后面它没有回话。要它接着做，就再说一句。', null);
    }
    shown(true);
  }
  var GRACE = 15000;
  function attachWaiting(o) { W.box = o.box; W.hooks = o; W.stops = {}; var t = root.CreatorBeat ? root.CreatorBeat.every(1000, drawWaiting) : setInterval(drawWaiting, 1000); if (t && t.unref) t.unref(); }   // 有 beat.js 时走同一个心跳   // unref：测试里不拖住进程
  // 刚发出去：从这一刻起就有一句话和停的按钮，不等核心回话
  function sent(seat) { var h = W.hooks; W.sent = {folder: h.folder(), seat: seat, at: Date.now(), ai: spoke(h.items(), seat), handing: true}; delete W.stops[h.folder() + '|' + seat]; drawWaiting(); }
  function clearSent() { W.sent = null; drawWaiting(); }
  // 给「在打字」那几行：刚交话、核心还没跟上的那一位；正在停（或停没停住还说不准）、刚停下的那一位
  function dots() {
    var stopping = W.hooks ? stopsHere().filter(function (r) { return r.phase !== 'failed'; }).map(function (r) { return r.seat; }) : [];
    return {starting: W.starting, stopping: stopping};
  }

  // ── 让谁停下 ──
  // 停没停住看按完以后的状态：它不在干活、也没有在等（seat 状态），而且这句话的开工准备也不在跑了（snapshot.busy），才说「停下了」
  // 核心：准备期间按停，cancel 半秒就回，但开工前和结束时两遍走完文件夹才真停；这时 state 里这一位是「空闲」、job 有号。
  // 所以「空闲但 job 有号」、或者这句话的开工准备还在跑，都算还没停下，照实说「正在停，还没停下」，不说停了。
  // 核心说停了以后，状态要过一会儿才变：按完 SETTLE 毫秒内还在干活，先说「正在停，还没停下」，过了还在干活才说没停住
  var SETTLE = 10000, QUIET = 3000, UNSURE = '正在停，还没停下。不用再按，停下了这里会说。';
  function judge(r) {
    var h = W.hooks; if (h.folder() !== r.folder) return;   // 换到别的项目了：页面手上是那个项目的状态，不拿它判这一位
    var s = h.seatState(r.seat) || {}, working = h.active(s.code) || s.code === 'waiting';
    var holding = !working && s.job !== null && s.job !== undefined;
    // 桥接记着一次补发的停（话交出去了、它还没开工，见 interface_bridge.py 的 later_stop）：它还没开工这段都算还在停；开工了从开工那一刻算 SETTLE
    var later = h.stopLater ? h.stopLater() : null, deferred = later !== null && later !== undefined && (later === '' || later === r.seat);
    var preparing = holding || deferred || (h.busy() && !!W.sent && W.sent.folder === r.folder && W.sent.seat === r.seat);
    if (deferred && (working || holding) && !r.began) r.began = Date.now();
    var since = deferred ? r.began : r.at;
    if (!working && !preparing) {
      r.phase = 'done'; r.text = '停下了。';   // 核心的原话只在没停住、还没停下时附上（停下了还附「正在停」会打架）
      r.at = Date.now(); W.quiet[r.folder + '|' + r.seat] = r.at;
      if (W.sent && W.sent.folder === r.folder && W.sent.seat === r.seat) W.sent = null;
    } else if ((working || holding) && since && Date.now() - since >= SETTLE) { r.phase = 'failed'; r.text = '没停下，' + sp(r.who) + '还在做。'; }   // 核心的原话是给开发看的，不附
    // 还在停：一眼要读到两件事，没停下、不用再按。核心这时的原话（「正在停：Viola」「话已经交出去了…」）不再附上，只在没停住时附
    else { r.phase = 'unsure'; r.text = UNSURE; }   // 在开工前的准备里也是这一句，不讲软件内部过程
  }
  async function stopSeat(seat, who) {
    var h = W.hooks, key = h.folder() + '|' + seat, r = W.stops[key] = {folder: h.folder(), seat: seat, who: who || h.name(seat) || '它', phase: 'stopping', at: Date.now(), text: '', why: ''};
    drawWaiting();
    var answer = null;
    try { answer = await h.api.cancel(seat); } catch (e) { r.error = true; r.phase = 'failed'; r.text = '没停下：' + plain(e); }   // 和第 53 行同一句
    if (W.stops[key] !== r) return;
    // 核心自己出了错（cancel 回 crashed）：不知道停没停住，照实说没停住和核心那句原因，给再按一次；不等 10 秒，也不等刷新
    if (!r.error && answer && answer.status === 'crashed') { r.error = true; r.phase = 'failed'; r.text = '没停下：' + (answer.why ? h.tidy(String(answer.why)) : '软件出了问题。'); }
    if (r.error) { drawWaiting(); return; }
    try { await h.refresh(); } catch (e) { /* 刷新失败时页面上方会说，这里照按完时知道的说 */ }
    if (W.stops[key] !== r) return;
    r.why = answer && answer.why ? h.tidy(String(answer.why)) : ''; judge(r);
    drawWaiting();
  }
  function stopping(seat) { var r = W.stops[W.hooks.folder() + '|' + seat]; return !!r && r.phase === 'stopping'; }
  // 这一位停到哪一步了：stopping、unsure（在停）、failed（没停住）、done 或 ''。说话框上面那排停的按钮照它画（任何时候只有一个停的按钮）
  function phaseOf(seat) { var r = W.hooks && W.stops[W.hooks.folder() + '|' + seat]; return r && !(r.phase === 'done' && Date.now() - r.at > 30000) ? r.phase : ''; }

  // ── 新建项目：起名字，看得到建在哪 ──
  var N = {hooks: null};
  async function openNewProject() {
    var h = N.hooks, info;
    try { info = await h.api.projectsDir('get'); } catch (e) { h.fail(e); return; }
    var mask = el('div', 'mp-mask'), box = el('div', 'mp-sheet np-sheet'), hd = el('div', 'mp-hd');
    var making = false;   // 按了「创建」、还在建（原来这时能点「不建了」，框关了过几秒照样建好、跳进新项目）
    var close = function () { if (making) return; mask.remove(); var b = document.getElementById('new-project-btn'); if (b) b.focus(); };
    mask.onclick = function (ev) { if (ev.target === mask) close(); };
    hd.append(el('b', 'mp-title', '新建项目'), button('mp-x', '×', close)); box.append(hd);
    var body = el('div', 'mp-confirm'), label = el('label', 'np-label', '项目名字'), input = el('input', 'np-input');
    input.id = 'np-name'; input.type = 'text'; input.maxLength = 60; input.value = info.suggest || ''; input.dataset.auditSkip = 'project-name'; input.spellcheck = false;   // 页面自查认这个标记（renderer.js 的 auditPage），不认界面上的字
    label.htmlFor = 'np-name';
    var where = el('p', 'np-where'), at = el('b', '');
    var sep = /\\/.test(info.root) || !/\//.test(info.root) ? '\\' : '/';
    // 「会建在」写主进程给的短写法（在「文档」里的写「文档\小薇项目」，projects.cjs 的 shownRoot），完整路径放在悬停提示里
    var shown = String(info.shown || info.root).replace(/[\\/]+$/, ''), full = info.root.replace(/[\\/]+$/, '');
    var show = function () { var tail = sep + (input.value.trim() || '…'); at.textContent = shown + tail; at.title = full + tail; };
    where.append('会建在 ', at); show();
    // 这一期想放别处（比如素材盘）：「这次换个位置」只改这一次；选了以后多一个勾「以后新建的也放这里」
    var once = null, keep = el('label', 'np-keep hidden'), keepBox = el('input'); keepBox.type = 'checkbox'; keep.append(keepBox, ' 以后新建的也放这里');
    var change = button('np-change', '这次换个位置', async function () {
      var r; try { r = await h.api.projectsDir('pick-once'); } catch (e) { said.textContent = plain(e); said.classList.remove('hidden'); return; }
      if (!r || !r.root) return;
      once = r.root; full = r.root.replace(/[\\/]+$/, ''); shown = String(r.shown || r.root).replace(/[\\/]+$/, ''); sep = /\\/.test(r.root) || !/\//.test(r.root) ? '\\' : '/';
      show(); keep.classList.remove('hidden'); change.textContent = '再换一个位置';
    });
    var place = el('div', 'np-place'); place.append(change, keep);
    var hint = el('p', 'np-hint', '默认放在哪，可以在「设置」里换。'), said = el('p', 'mp-cp np-err hidden');
    said.setAttribute('role', 'alert');
    // 按钮写「创建」：原来写「建好」，读着像已经建好了。出错的话里叫人再按的也是「创建」（projects.cjs 的 kept）
    var act = el('div', 'mp-act'), yes = button('mp-yes', '创建', go);
    var no = button('mp-no', '不建了', close); act.append(no, yes);
    body.append(label, input, where, place, hint, said, act); box.append(body); mask.append(box);
    mask.setAttribute('role', 'dialog'); mask.setAttribute('aria-label', '新建项目'); mask.dataset.auditHost = 'new-project';
    input.oninput = function () { show(); said.classList.add('hidden'); yes.disabled = false; };   // 名字不能用时「创建」先按不了，改了名字再亮
    input.onkeydown = function (ev) { if (ev.key === 'Enter' && !ev.isComposing) { ev.preventDefault(); go(); } };
    mask.onkeydown = function (ev) { if (ev.key === 'Escape') close(); };
    async function go() {
      if (yes.disabled) return;
      yes.disabled = true; input.disabled = true; yes.textContent = '正在建…'; making = true; no.disabled = true;
      // 没成：照实说哪一步没成；名字有问题时「创建」先按不了（改了名字再亮），后面的步骤没成时名字不用改，能直接再按
      var r;
      try { r = await h.api.newProject(input.value, once || undefined, !!(once && keepBox.checked)); } catch (e) { r = {failed: plain(e), retry: true}; }
      making = false; no.disabled = false;
      if (r && r.value) { mask.remove(); await h.opened(r.value); return; }
      input.disabled = false; yes.textContent = '创建'; yes.disabled = !(r && r.retry);
      said.textContent = (r && r.failed) || '没建成，请再试一次。'; said.classList.remove('hidden'); input.focus();
    }
    document.body.append(mask); input.focus(); input.select();
  }

  // ── 成员：加一位、换模型、去掉一位 ──
  var T = {hooks: null, request: 0, bases: null, why: '', asked: null, switched: {}};
  // 软件后台给的底座清单 → 选模型面板用的条目（models.js 的 picker 认的样子）
  // OpenCode 自带的某个模型上次在这台电脑上没试通、后台又没给原因时那一句
  var UNTRIED_FAILED = "上次在这台电脑上没试通。";
  function entries(bases) {
    var out = [];
    (bases || []).forEach(function (b) {
      var state = b.usable === true ? 'ok' : b.usable === false ? 'out' : 'idle';
      // 只说为什么，不接「在终端里运行…」「安装 X 并登录」那种修法；看不出能不能用的也不接（刚说找到了又叫去装）
      var why = b.usable === true ? '' : String(b.why || '');
      (b.models || []).forEach(function (m) {
        // 加速档（底座标了 fast，或名字里带 Highspeed）：面板默认收起，按岗位加人时不挑它
        var isFast = root.CreatorModels.fastOf ? root.CreatorModels.fastOf(m) : Boolean(m && m.fast || /highspeed/i.test(String((m && m.id) || '') + ' ' + String((m && m.title) || '')));
        var fastNote = isFast ? (root.CreatorModels.fastNoteOf ? root.CreatorModels.fastNoteOf(b.name, m.id) : '更快') : '';
        // 名字和工牌上一样写（原来面板和确认框里直接露「opencode/deepseek-v4-flash-free [免费]」这种程序标识，dsh 那组叫「dsh」）
        var BW = root.BadgeWall, label = BW ? BW.titleOfModel(m.title, m.id) : (m.title || m.id), group = (BW && BW.BASE_LABEL[String(b.name).toLowerCase()]) || b.title || b.name;
        // 来源（后台给 b.source；没给按底座名猜：带 _key 或 route 的是你填的 Key，其余是电脑上已有的程序）和「免费」的依据（verified_free：真发过一句、能用且不扣钱）
        // 「免费」只认名字里的 [免费]（后台只在真跑通过一句时加），带了就是试过的
        var free = root.CreatorModels.freeOf ? root.CreatorModels.freeOf(m.title) : /\s*\[免费\]\s*$/.test(String(m.title || ''));
        // 来源：OpenCode 的模型后台给 source（opencode-free 它自带的、opencode-own 用户自己在 OpenCode 里配的线路）；别的照底座名猜
        var source = ['key', 'program', 'bundled'].indexOf(b.source) >= 0 ? b.source : m.source === 'opencode-free' ? 'bundled' : m.source === 'opencode-own' ? 'program'
          : /_key$|route/i.test(String(b.name)) ? 'key' : /^opencode/i.test(String(b.name)) ? 'bundled' : 'program';
        // 这一个模型自己能不能用（OpenCode 的模型每一行带 usable，跟着 tried）：给了就照它（null 是看不出），没给这个字段照这一家的
        var told = m && Object.prototype.hasOwnProperty.call(m, 'usable'), mState = !told ? state : m.usable === true ? 'ok' : m.usable === false ? 'out' : 'idle', mWhy = !told ? why : m.usable === true ? '' : m.usable === false ? (why || UNTRIED_FAILED) : '';
        out.push({key: root.CreatorModels.key(b.name, m.id), name: label, base: b.name, model: m.id, group: group,
          state: mState, why: mWhy, paid: '', paidShort: '', fast: isFast, fastNote: fastNote,
          free: free, freeVerified: free || m.verified_free === true, tried: m.tried === true ? true : m.tried === false ? false : null, source: source, owner: String(b.key_owner || group),
          // 程序是谁装的（software 软件代装、user 用户自己装）、要不要再登录（false 不用、null 还不知道）：选模型列表那一组的小标题和说明照它说
          installedBy: m.installed_by === 'software' || m.installed_by === 'user' ? m.installed_by : '', needsLogin: m.needs_login === false ? false : m.needs_login === true ? true : null});
      });
    });
    return out;
  }
  var LABELS = {ok: ['能用', '这台电脑上接好了'], idle: '看不出能不能用', out: '这台电脑上用不了', word: {ok: '能用', idle: '看不出能不能用', out: '用不了'}};
  // 核心存着一份清单（列模型要起底座自己的命令，每次一两秒）：平时拿存着的；fresh=true 时让核心重查（--fresh）
  async function loadBases(force, fresh, options) {
    if (T.asked && !force) return T.asked;
    // 向导刚确认接通时，旧的零可用结论已失效。平时刷新仍保留上一次结果。
    if (options && options.afterVerified) T.loaded = false;
    var request = ++T.request;
    T.asked = (async function () {
      try {
        var r = await T.hooks.api.bases(fresh === true);
        if (request !== T.request) return T.bases;
        T.bases = r && r.ok ? entries(r.bases) : [];
        T.why = r && r.ok ? '' : (r && r.why) || '还读不到可选的模型。';
        T.raw = r && r.ok ? r.bases : [];
      } catch (e) {
        if (request !== T.request) return T.bases;
        T.bases = []; T.why = plain(e); T.raw = [];
      }
      T.loaded = !!(r && r.ok && Array.isArray(r.bases) && !T.why);
      T.loadedAt = T.loaded ? Date.now() : 0;
      if (request === T.request) Promise.resolve().then(loadedNow);
      return T.bases;
    })();
    return T.asked;
  }
  // 清单重读完告诉还开着的地方（选模型面板）：原来代装的 OpenCode 装好了、列表要等引导关掉才重读，看着像填了 MiniMax 的 Key 才冒出来。
  // 回 false 的（面板已经关了）不再叫
  T.onLoaded = [];
  function loadedNow() { T.onLoaded = T.onLoaded.filter(function (f) { try { return f() !== false; } catch (e) { return false; } }); }
  // 登录过期：某位成员这件活因为 OAuth、登录、认证失败断了，核心存着的清单还写这家「能用」。
  // 页面记下这家（authMemo），选模型面板里这家的模型标成「用不了」并说清怎么办；之后这家有成员把活做完了才放开。记的时候顺手让核心重查一次清单。
  var AUTH = /oauth|登录|log ?in|认证|unauthori[sz]ed|\b401\b|token[^。]{0,16}(过期|失效|expired|invalid)|会话[^。]{0,8}过期/i, AUTH_WHY = '登录过期了，重新登录这个 AI 程序后再用。';
  T.authMemo = {};
  function authCheck() {
    var h = T.hooks, seats = h && typeof h.seatStates === 'function' ? h.seatStates() || [] : [], fresh = false;
    seats.forEach(function (s) {
      var l = s && s.last; if (!s || !s.base || !l) return;
      if (l.code === 'done') { delete T.authMemo[s.base]; return; }
      if (s.code === 'idle' && l.code !== 'quota' && AUTH.test(String(l.why || '') + ' ' + String(l.text || '')) && !T.authMemo[s.base]) { T.authMemo[s.base] = {job: l.job}; fresh = true; }
    });
    if (fresh && T.hooks && T.hooks.api && T.hooks.api.bases) loadBases(true, true);
  }
  function list() {
    authCheck();
    return (T.bases || []).map(function (e) { return T.authMemo[e.base] && e.state !== 'out' ? Object.assign({}, e, {state: 'out', why: AUTH_WHY}) : e; });
  }
  // 底座报的能力（bases --json）：streams 能不能边说边出，steers 中途插的话收不收得到；清单里没有这家、或者没报，就是 undefined，不猜
  function ability(base) { var b = (T.raw || []).filter(function (x) { return x.name === base; })[0]; return {streams: b && typeof b.streams === 'boolean' ? b.streams : undefined, steers: b && typeof b.steers === 'boolean' ? b.steers : undefined}; }
  function find(base, model) { return root.CreatorModels.find(list(), base, model); }
  // 清单里找得到就用清单里的名字；找不到就写这家的名字（清单里有这家时）；都不认得只写「换模型」，
  // 不露模型原文（假成员的模型是一个脚本文件，名字里带席位名；真模型的标识也不是给人看的名字）
  // 写法和工牌上的模型条一样（「DeepSeek V4 Flash · OpenCode」）；清单还没读到时写这家的名字，不写成「换模型」
  function modelName(s) { var BW = root.BadgeWall, e = find(s.base, s.model), b = (T.raw || []).filter(function (x) { return x.name === s.base; })[0];
    var baseLabel = (BW && BW.BASE_LABEL[String(s.base || '').toLowerCase()]) || (b && (b.title || b.name)) || '';
    if (e) return BW ? BW.formatModelBar(s.base, s.model, T.raw || []).fullLabel : e.name;
    return baseLabel; }

  // ── 岗位预设：核心 presets() 给的标准创作者岗位，加一位时摆在选模型面板最上面 ──
  // 桥接还没有这个通道时（老版本）抽屉整个不出，加人照旧从选模型开始
  var P = {roles: null, asked: null};
  function loadPresets(force) {
    if (P.asked && !force) return P.asked;
    P.asked = (async function () {
      try {
        var r = T.hooks.api.presets ? await T.hooks.api.presets() : null;
        P.roles = r && r.ok && Array.isArray(r.roles) && r.roles.length ? r.roles : null;
      } catch (e) { P.roles = null; }
      return P.roles;
    })();
    return P.asked;
  }
  // 没有能用的模型时那一句（不再叫人「先装免费的 OpenCode」）
  var NO_MODEL = "现在还没有能用的模型，请先到首页接入一家 AI 服务。";
  // 一个岗位用哪个模型：优先它推荐的那家；那家里和全体里都先挑试过能用、不扣钱的（freeVerified；名字写着免费、没试过的不算），再挑试过能用的，再挑第一个不是用不了的。
  // 加速档（通常更费额度）不自动挑：只有不是用不了的全是加速档时才拿它兜底
  function presetModel(role) {
    var l = list(), want = role && role.recommended_base;
    var best = function (pool) { return pool.filter(function (e) { return e.free && e.freeVerified; })[0] || pool.filter(function (e) { return e.state === 'ok'; })[0] || pool[0] || null; };
    var from = function (rows) {
      var pool = rows.filter(function (e) { return e.state !== 'out' && (!want || e.base === want); });
      if (!pool.length) pool = rows.filter(function (e) { return e.state !== 'out'; });
      return best(pool);
    };
    return from(l.filter(function (e) { return !e.fast; })) || from(l);
  }
  // 接好了几个底座（零配置上手的横幅用）：usable 是真接好的，ready 说清单读到过没有
  function info() {
    var raw = T.raw || [];
    // 清单读取失败时还不能判断是否需要接入。首页输入框和接入卡都以 ready 为准。
    // idle：装好了、还看不出能不能用的那几个（首页原来把它们算成 0 家可用，又不给试的办法）；演示用的 fake 和订阅那一行不算
    // keyed：用 API Key 接好的那一家（xxx_key 底座，有接好的线路就列得出模型）。后台对它一律回 usable 为 null（「第一次干活时才知道额度够不够」），
    // 首页只认 usable 为真的话，用 Key 接好的那一家能干活，首页也会说「还没有可用的 AI 服务」。所以 Key 接好了就算一家能用，额度够不够干活时再说
    var keyed = function (b) { return b.usable !== true && b.usable !== false && /_key$/.test(String(b.name || '')) && (b.models || []).length > 0; };
    var idleRaw = raw.filter(function (b) { return b.usable !== true && b.usable !== false && !b.unseen && !keyed(b) && b.name !== 'fake' && b.name !== 'claude_route'; });   // unseen：用户没点头让看，装没装都不知道，不算装好了
    var idle = idleRaw.map(function (b) { return String(b.title || b.name); }), idleNames = idleRaw.map(function (b) { return String(b.name || ''); });
    // free：这一家能用的模型全是试过、不扣钱的（只有这种才在首页说可以先用免费的）
    var usableList = raw.filter(function (b) { return b.usable === true || keyed(b); }).map(function (b) { var ms = b.models || []; return {name: b.name, title: String(b.title || b.name), free: ms.length > 0 && ms.every(function (m) { return m && m.verified_free === true; })}; });
    return {total: raw.length, usable: usableList.length, usableList: usableList, idle: idle, idleNames: idleNames, why: T.why || '', ready: !!T.loaded};
  }

  // 弹出来的面板（和选模型同一种样子）：标题、几段话、两个按钮
  function sheet(title, paras, yes, no, warn) {
    var mask = el('div', 'mp-mask'), box = el('div', 'mp-sheet'), hd = el('div', 'mp-hd');
    var close = function () { mask.remove(); };
    mask.onclick = function (ev) { if (ev.target === mask) close(); };
    hd.append(el('b', 'mp-title', title), button('mp-x', '×', close)); box.append(hd);
    var body = el('div', 'mp-confirm' + (warn ? ' warn' : ''));
    paras.forEach(function (p) { body.append(el('p', p.warn ? 'mp-cwarn' : 'mp-cp', p.text || p)); });
    var act = el('div', 'mp-act'), said = el('p', 'mp-cp ts-said hidden');
    act.append(button('mp-no', no, close), button('mp-yes' + (warn ? ' warn' : ''), yes.text, async function (ev) {
      ev.target.disabled = true;
      try { await yes.run(); close(); } catch (e) { ev.target.disabled = false; said.textContent = plain(e); said.classList.remove('hidden'); }
    }));
    body.append(act, said); box.append(body); mask.append(box);
    mask.setAttribute('role', 'dialog'); mask.setAttribute('aria-label', title);
    mask.onkeydown = function (ev) { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); close(); } };   // Esc 等于点「不」的那个按钮
    document.body.append(mask); mask.querySelector('.mp-yes').focus();
    return mask;
  }
  // 选模型：who 给谁选（加一位时是 null），current 现在用的；选中以后进确认，确认时调 apply
  // presets（岗位预设）：加一位时给的标准岗位，面板最上面折成一个抽屉，点一条直接按预设加（presetPick）
  // 面板里的每个抽屉（<details>）：岗位预设按类名认，别的按抽屉标题（「看不出能不能用」「要另外花钱」……）认
  function folds(node, out) {
    out = out || [];
    [].forEach.call((node && node.children) || [], function (c) {
      if (!c || typeof c !== 'object') return;
      if (String(c.tagName).toLowerCase() === 'details') { var g = c.querySelector('.mp-gname'); out.push({node: c, key: c.classList.contains('mp-roles') ? 'roles' : g ? g.textContent : ''}); }
      folds(c, out);
    });
    return out;
  }
  function pick(opt) {
    // showFast：加速档默认收在最下面那一行（还有 N 个加速档），点「显示」才展开；后台重查完重画时保持展开
    // picking：岗位预设正在处理（防连点叠出两个确认框）；backMark：进确认页前焦点在哪一条，点「返回」回列表时摆回去
    var host = el('div', 'mp-host ts-pick'), confirm = null, applying = false, rows = list(), open = [], y = 0, showFast = false, picking = false, backMark = null;
    function say(text) {   // 面板里说一句没做成（选模型和岗位预设共用）
      var s = host.querySelector('.ts-said') || el('p', 'mp-cp ts-said');
      s.textContent = text; s.classList.remove('hidden');
      var c = host.querySelector('.mp-confirm') || host.querySelector('.mp-body');
      if (c) c.append(s);
    }
    // 后台重查回来：清单读到了才换上；重查没成（清单变空）时留着手上那份，不把用户正在看的选项抹掉
    function take() { var l = list(); if (l.length || !rows.length) rows = l; }
    // 键盘焦点：重画会换掉整棵树，焦点在面板里时记下它是哪一个，重画后摆回新树里对应的那个。
    // 模型那一行按模型标识（data-key）认，同名不同标识的两条不会认错；岗位按岗位标识认；别的按钮按「类名 + 字」认，抽屉标题按抽屉认（个数会变）；
    // 认不出就按第几个；全部判空，假页面里没有焦点也照常画
    function focusables(node, out) {
      out = out || [];
      [].forEach.call((node && node.children) || [], function (c) {
        if (!c || typeof c !== 'object') return;
        var tag = String(c.tagName).toLowerCase();
        if ((tag === 'button' || tag === 'summary') && !c.disabled) out.push(c);
        focusables(c, out);
      });
      return out;
    }
    function sigOf(n, view) {
      if (String(n.tagName).toLowerCase() === 'summary') {
        var f = folds(view).filter(function (x) { return x.node.querySelector('summary') === n; })[0];
        return 'summary|' + (f ? f.key : '');
      }
      var d = n.dataset || {};
      if (d.key) return 'model|' + d.key;
      if (d.role) return 'role|' + d.role;
      return 'button|' + n.className + '|' + n.textContent;
    }
    function focusNow() {
      var a = document.activeElement;
      if (!a || a === host || !host.contains || !host.contains(a)) return null;
      var all = focusables(host), i = all.indexOf(a);
      return i < 0 ? null : {sig: sigOf(a, host), i: i};
    }
    function focusBack(mark, view) {
      if (!mark) return;
      var all = focusables(view), hit = all.filter(function (n) { return sigOf(n, view) === mark.sig; })[0] || all[Math.min(mark.i, all.length - 1)];
      if (hit && typeof hit.focus === 'function') hit.focus();
    }
    // 刚点「显示」展开加速档：焦点移到「加速档」那一节第一条能点的，不让它掉回页面最外面
    function focusFast(view) {
      var sec = null;
      (function walk(node) {
        [].forEach.call((node && node.children) || [], function (c) {
          if (sec || !c || typeof c !== 'object') return;
          var sh = c.classList && c.classList.contains('mp-sec') ? c.querySelector('.mp-sh') : null;
          if (sh && /^加速档/.test(sh.textContent)) sec = c; else walk(c);
        });
      })(view);
      var first = sec && [].filter.call(sec.children || [], function (c) { return c && c.classList && c.classList.contains('mp-row') && !c.disabled; })[0];
      if (first && typeof first.focus === 'function') first.focus();
    }
    function draw(toFast) {
      // 后台查完模型清单会重画整个面板：开着的抽屉（岗位预设、看不出能不能用、要另外花钱）重画后还开着，滚到哪还在哪（原来一重画就弹回关上）。
      // 只在列表那一屏记；进确认再返回时照记下的摆回去
      var oldBody = host.querySelector('.mp-body');
      var mark = null;
      if (oldBody) { open = folds(host).filter(function (f) { return f.node.open === true; }).map(function (f) { return f.key; }); y = oldBody.scrollTop || 0; mark = focusNow(); if (confirm) backMark = mark; }
      else if (!confirm && backMark) { mark = backMark; backMark = null; }   // 从确认页「返回」：焦点回到进确认前点的那一条
      var picked = confirm && rows.filter(function (e) { return e.key === confirm; })[0];
      var view = root.CreatorModels.picker(document, rows, {who: opt.who, title: opt.title, labels: LABELS, current: opt.current, confirm: confirm,
        close: function () { host.remove(); }, choose: function (k) { confirm = k; draw(); }, back: function () { confirm = null; draw(); },
        when: picked ? opt.when(picked) : '', yes: opt.yes, no: opt.no, ctitle: opt.ctitle, empty: T.why || '暂时读不到可选的模型。',
        presets: opt.presets || null, showFast: showFast, fastOn: function () { showFast = true; draw(true); },
        // 正在处理一条时再点（连点、同一轮点两下）不理；opt.presetPick 要换成确认框时先调 closePanel 当场关掉这个面板，再挂确认框
        presetPick: opt.presetPick ? async function (role) {
          if (picking) return; picking = true;
          var said = '';
          try { said = await opt.presetPick(role, function () { host.remove(); }); } catch (e) { said = plain(e); }
          finally { picking = false; }
          if (said) say(said); else host.remove();
        } : null,
        apply: async function () {
          var b = host.querySelector('.mp-yes'); if (b) b.disabled = true;
          applying = true;
          try { await opt.apply(picked); applying = false; host.remove(); }
          // 没做成：先照最新的状态重画确认（比如它刚开始干活，按钮换成「先停下再换」），再在里面说为什么
          catch (e) { applying = false; draw(); say(plain(e)); }
        }});
      view.setAttribute('role', 'dialog'); view.setAttribute('aria-label', opt.title || ('给' + sp(opt.who) + '换模型'));
      host.replaceChildren(view);
      folds(view).forEach(function (f) { if (open.indexOf(f.key) >= 0) { f.node.open = true; f.node.setAttribute('open', ''); } });
      var body = view.querySelector('.mp-body'); if (body && y) body.scrollTop = y;
      if (body && toFast === true) focusFast(view); else if (body) focusBack(mark, view);
    }
    // 后台重查完只在用户没在确认、没在提交、面板里没在说没做成时重画：确认那一屏、提交中的按钮和没做成的那句话都不被冲掉（选完返回时会照最新的清单画）
    function refreshed() { take(); if (host.isConnected !== false && confirm === null && !applying && !host.querySelector('.ts-said')) draw(); }
    // 先用手上的清单马上画出来，后台再让核心重查一遍，查完面板还开着就重画（不因为这一两秒卡住）
    draw(); document.body.append(host);
    // Esc 关掉选模型面板（原来只能点叉）；正在换的那几秒不理，确认页按 Esc 回到列表。焦点一直在面板里（打开、重画都放回去），听面板自己的就够
    host.onkeydown = function (ev) {
      if (ev.key !== 'Escape' || applying || picking) return;
      ev.preventDefault(); ev.stopPropagation(); if (confirm !== null) { confirm = null; draw(); } else host.remove();
    };
    loadBases().then(function () { refreshed(); return loadBases(true, true); }).then(refreshed);
    // 面板开着时别处让清单重读（代装完、存好订阅、登录好，见 renderer.js 的 homeFresh）：读完照最新的重画
    T.onLoaded.push(function () { if (host.isConnected === false) return false; refreshed(); });
    return host;
  }
  // 成员操作的面板（换模型、加一位、去掉一位）记着是在哪个项目里开的：换了项目就关掉，不让旧项目的面板改到新项目。
  // 设置页里改「新建项目时会有谁」、退出时问的那一句不归这里管，换项目不关。
  T.dialogs = [];
  function track(node, folder) { if (node) T.dialogs.push({node: node, folder: folder}); return node; }
  function forgetDialogs(folder) {
    T.dialogs = T.dialogs.filter(function (d) {
      if (!d.node || d.node.isConnected === false) return false;   // 已经关掉的不再记
      if (d.folder === folder) return true;
      d.node.remove(); return false;
    });
  }
  // 加人、换模型、去掉做成了不另说一句：对话里有「你加了…」「你去掉了…」，点开这一位看得到用的模型。
  // 核心给的 warning 平时也不说；只有底座要另外花钱时该在那一刻说一次，等核心给出这个字段再接。
  function busyOf(s) { return s && s.job !== null && s.job !== undefined; }
  function waitingOf(s) { return !!busyOf(s) && s.code === 'waiting'; }   // 手上那件在等答复，没在跑
  // 核心还没有加人、去人、换模型的命令时（caps），点这几处照实说还不能用，不弹选模型、不弹确认
  var NOT_YET = '这一版还不能改成员。';
  function caps() { if (!T.capsAsked) T.capsAsked = T.hooks.api.caps ? T.hooks.api.caps().then(function (c) { T.caps = c || {}; return T.caps; }, function () { T.capsAsked = null; T.caps = {}; return T.caps; }) : Promise.resolve(T.caps = {}); return T.capsAsked; }
  async function ready(title) { var c = await caps(); if (c.seat && c.bases) return true; sheet(title, [NOT_YET], {text: '知道了', run: async function () {}}, '关掉'); return false; }
  async function readyRemove(title) { var c = await caps(); if (c.seat) return true; sheet(title, [NOT_YET], {text: '知道了', run: async function () {}}, '关掉'); return false; }
  // 开面板那一刻的项目：确认时带着它交给桥接，桥接核对还是这个项目才改；换了项目面板自己关掉
  function folderNow() { var h = T.hooks; return h && h.folder ? h.folder() || null : null; }
  // 连点两下（习惯双击的人）只开一个面板：问能不能改的那一下还没回来时，第二下不再开
  var opening = false;
  async function once(fn) { if (opening) return; opening = true; try { await fn(); } finally { opening = false; } }
  function changeModel(seat) { return once(function () { return changeModel1(seat); }); }
  function removeSeat(seat) { return once(function () { return removeSeat1(seat); }); }
  async function changeModel1(seat) {
    var h = T.hooks, s = h.seatState(seat), who = h.name(seat), folder = folderNow();
    var stopJob = null;
    if (!(await ready('给' + sp(who) + '换模型'))) return;
    if (folderNow() !== folder) return;
    track(pick({who: who, title: '给' + sp(who) + '换模型', ctitle: function (e) { return '把' + sp(who) + '的模型换成 ' + e.name + '？'; },
      current: s ? root.CreatorModels.key(s.base, s.model) : '',
      when: function (e) {
        var t = '换成 ' + e.name + ' 以后，' + sp(who) + '会开始一段新对话。软件会把它做过的事、没做完的活，和你交代这些活时的原话交给它；之前来回聊天的其余内容它看不到。';
        // Viola：它派出去还没回来的活，核心会交给换过的它
        if (seat === 'viola') t += '它派出去还没回来的活，回来时交给换过的它。';
        // 手上有活也能换：在干活的，核心先让它停下手上这件（最多等一分钟），停住了再换（seat set --stop）；
        // 在等答复的（等你或别的成员，核心不算它在干活）不用停：换了以后，答复来了由新模型接着做这件（真链路实测）
        var now = h.seatState(seat);
        if (waitingOf(now)) return t + '它在等答复：换了以后不用先停下，答复来了由 ' + e.name + ' 接着做这件活。';
        return busyOf(now) ? t + '它手上有活：点「先停下再换」，会先让它停下手上这件，再换成 ' + e.name + '，下一次开工起用新模型。做到一半的东西留在文件夹里。' : t;
      },
      yes: function () {
        var now = h.seatState(seat);
        stopJob = busyOf(now) && !waitingOf(now) ? now.job : null;
        return stopJob != null ? '先停下再换' : '换';
      },
      apply: async function (e) {
        var now = h.seatState(seat), stop = !!busyOf(now) && !waitingOf(now);
        if (stop && (!Number.isSafeInteger(stopJob) || now.job !== stopJob)) throw Error('手上的活变了，请重新确认。');
        // 页面以为它空闲、核心说它手上有活（刚交出去的话正在开工）：先问一次新状态，确认重画以后按钮就是「先停下再换」
        try { await h.api.seat('set', {seat: seat, base: e.base, model: e.model, stop: stop, ...(stop ? {stop_job: stopJob} : {}), folder: folder}); }
        catch (err) { try { await h.refresh(); } catch (x) { /* 刷新没成：照核心那句说 */ } throw err; }
        T.switched[folder + '|' + seat] = true;   // 换过模型：「接着做」不接旧会话，改成替你说一句（renderer.js 的 resumable）
        await h.refresh();
      }}), folder);
  }
  async function addSeat() {
    var h = T.hooks, folder = folderNow();
    if (!(await ready('加一位'))) return;
    var roles = null; try { roles = await loadPresets(); } catch (e) { roles = null; }   // 桥接没有 presets 通道时抽屉不出（老版本）
    if (folderNow() !== folder) return;
    track(pick({who: '新成员', title: '加一位：选它用的模型', current: '', presets: roles,
      ctitle: function (e) { return '加一位用「' + e.name + '」的成员？'; },
      when: function (e) { return '加一位用「' + e.name + '」的成员。加好以后，Viola下次开工时就知道有它，可以找它帮忙。'; },
      yes: function () { return '加'; }, no: '不加了',
      presetPick: async function (role, closePanel) {
        var m = presetModel(role);
        if (!m) return NO_MODEL;
        // 只剩加速档能兜底时不悄悄加：选模型面板当场先关，再换一个黄色的确认问一次
        if (m.fast) {
          if (closePanel) closePanel();
          var label = root.CreatorModels.freeName ? root.CreatorModels.freeName(m.name) : m.name, job = role.title || role.id;
          track(sheet('按「' + job + '」加一位，用「' + label + '」？',
            ['目前没有普通模型可用，这次会选用加速档「' + label + '」：' + (m.fastNote || '更快') + '。'],
            {text: '还是用它加', run: async function () {
              await h.api.presetApply({folder: folder || undefined, role_id: role.id, base: m.base, model: m.model});
              await h.refresh();
            }}, '先不加', true), folder);
          return '';
        }
        await h.api.presetApply({folder: folder || undefined, role_id: role.id, base: m.base, model: m.model});
        await h.refresh();
        return '';
      },
      apply: async function (e) { await h.api.seat('add', {base: e.base, model: e.model, folder: folder}); await h.refresh(); }}), folder);
  }
  async function removeSeat1(seat) {
    var h = T.hooks, s = h.seatState(seat), who = h.name(seat), busy = busyOf(s), stopJob = s && s.job, folder = folderNow();
    if (!(await readyRemove('移除' + who))) return;
    if (folderNow() !== folder) return;
    var paras = ['移除以后，Viola不能再找' + sp(who) + '帮忙。它说过的话和做出来的文件还留在对话和项目文件夹里。'];
    if (busy) paras.push({warn: true, text: sp(who) + '手上有活，移除会先让它停下，做到一半的东西留在文件夹里。'});
    track(sheet('移除' + who + '？', paras, {text: busy ? '先停下再移除' : '移除', run: async function () {
      if (busy && (!Number.isSafeInteger(stopJob) || h.seatState(seat)?.job !== stopJob)) throw Error('手上的活变了，请重新确认。');
      await h.api.seat('remove', {seat: seat, stop: busy, ...(busy ? {stop_job: stopJob} : {}), folder: folder}); h.back(); await h.refresh();
    }}, '不移除', busy), folder);
  }
  // 成员栏每一位名字下面那一小行：它用的模型，点一下就换
  function modelChip(seat) {
    var s = T.hooks.seatState(seat) || {};
    var b = button('m-model', modelName(s) || '换模型', function (ev) { ev.stopPropagation(); changeModel(seat); });
    b.title = '它用的模型，点一下换模型';
    return b;
  }
  function attachTeam(o) { T.hooks = o; T.caps = null; T.capsAsked = null; caps().then(function () { if (o.redraw) o.redraw(); }); }
  // 「加一位」那一格上写不写还不能用：caps 还没问到时当能用（点下去会再问一次）
  function canAdd() { return !T.caps || (T.caps.seat && T.caps.bases) || false; }

  // ── 设置页「AI 服务」那一栏（ui/settings.js 画）：新建项目时会有谁、这台电脑上接好了哪些 ──
  // 选模型面板、确认、存进核心都在这里（和成员栏同一套），设置页只照 defaultsView 给的画行、接按钮。
  // 改好了调设置页给的 done(一句话)：设置页把这句放在顶上并重画；没给 done 时直接让设置页重画。
  var S = {done: null};
  function stateOf(b) { return b.usable === true ? 'ok' : b.usable === false ? 'out' : 'idle'; }
  function finished(text) { if (S.done) S.done(text); else if (root.CreatorSettings) root.CreatorSettings.draw(); }
  // 新建项目时会有谁：核心有 defaults（界面命令第 2 版）时能改，存进核心那份用户自己的一组；没有时只能看。读不到时 ok 为假
  async function defaultsView(api, done) {
    S.done = done || null;
    await loadBases();
    var c = T.hooks ? await caps() : {}, d = null;
    try { d = api && api.defaultProject ? await api.defaultProject() : null; } catch (e) { d = null; }
    if (!d || !d.viola) return {ok: false, editable: false, members: []};
    var editable = !!(c.defaults && d.from && api.defaults);
    var one = function (k, v) {
      var e = find(v.base, v.model);
      return {key: k, title: v.title || (k === 'viola' ? 'Viola' : k), caption: caption(v), state: e ? e.state : '', word: e ? LABELS.word[e.state] : '', free: !!(e && e.free && e.freeVerified),
        change: editable ? function () { editDefault(api, d, k); } : null, remove: editable && k !== 'viola' ? function () { removeDefault(api, d, k); } : null};
    };
    var on = d.plugins || [];
    return {ok: true, editable: editable, from: d.from, members: [one('viola', d.viola)].concat(Object.keys(d.team || {}).map(function (k) { return one(k, d.team[k]); })),
      plugins: BUILT_IN_PLUGINS.map(function (p) { return {name: p[0], title: p[1], about: p[2], on: on.indexOf(p[0]) >= 0, toggle: editable ? function (want) { return setPlugins(api, d, p[0], want); } : null}; }),
      pluginsOff: !BUILT_IN_PLUGINS.some(function (p) { return on.indexOf(p[0]) >= 0; }),
      allPlugins: editable ? function () { return setPlugins(api, d, null, true); } : null,
      add: editable ? function () { addDefault(api, d); } : null,
      reset: editable && d.from === 'user' ? async function () {
        var said; try { await queued(async function () { checked(await api.defaults('reset')); }); said = '恢复好了，以后新建的项目用软件自带的一组。'; } catch (e) { said = '没恢复成：' + plain(e); }
        finished(said);
      } : null};
  }
  // 这台电脑上接好了哪些：每一家的名字、能不能用、为什么、怎么接上（不显示也不让填任何密钥）。
  // 名字和工牌上一样写（设置页「这台电脑上的 AI 程序」里有一条只写「dsh」，没有任何解释）；models 是这家列出了几个模型
  async function connections() {
    await loadBases();
    var BW = root.BadgeWall;
    return {why: T.why || '', bases: (T.raw || []).map(function (b) { var st = stateOf(b); return {name: b.name, title: (BW && BW.BASE_LABEL[String(b.name).toLowerCase()]) || b.title || b.name, state: st, word: LABELS.word[st], why: b.why || '', fix: b.fix || '', models: (b.models || []).length}; })};
  }
  // 没选转写程序时，AI 能请谁直接听录音（和核心 job.hearers 同一个判法：这台电脑上没确认用不了、有能听音频的模型的那几家）。
  // 回好读的名字；清单读不出来回空的（当成没人能听）。设置页「通用」的转写那一节用它说清录音到底转不转得成文字（黄字说转不成，AI 却请了听写帮手）
  async function hearers() {
    await loadBases();
    var BW = root.BadgeWall;
    return (T.raw || []).filter(function (b) {
      return b.name !== 'fake' && b.usable !== false && !b.unseen && (b.hears || (b.models || []).some(function (m) { return m && m.caps && m.caps.audio && m.caps.video; }));
    }).map(function (b) { return (BW && BW.BASE_LABEL[String(b.name).toLowerCase()]) || b.title || b.name; });
  }
  // 设置页那一行写的模型：清单里有就写模型名和线路，只认得线路写线路名，都不认得说认不出，不露模型原文（和成员栏的 modelName 一个规矩）
  function caption(v) {
    // 名字后面的 [免费] 收成设置页那一行的绿色徽章；线路名自己带括号时用「·」隔开，不套两层括号
    var e = find(v.base, v.model);
    if (e) {
      var name = root.CreatorModels.freeName ? root.CreatorModels.freeName(e.name) : String(e.name || '').replace(/\s*\[免费\]\s*$/, '');
      return /[（(]/.test(e.group) ? name + ' · ' + e.group : name + '（' + e.group + '）';
    }
    var b = (T.raw || []).filter(function (x) { return x.name === v.base; })[0];
    return b ? (b.title || b.name) : '软件认不出它用的是哪个模型';
  }
  // 改新项目默认的一组（核心 defaults set）：每次把改好的整组交给核心，核心校验、存好；存好以后设置页重画，说一句（带核心的提醒）
  function copyOf(d) { return JSON.parse(JSON.stringify({viola: d.viola, team: d.team || {}, plugins: d.plugins || []})); }
  // 改动一个接一个做，每次先重新读核心那份最新的再改：画面上的旧快照不会盖掉刚存的（连点两个开关、改着时别处加了一位）。
  // 一次失败照实交给点的那一下，不卡住后面排着的
  var defaultsQueue = Promise.resolve();
  function queued(fn) { var run = defaultsQueue.then(fn); defaultsQueue = run.catch(function () {}); return run; }
  function mutateDefaults(api, transform) {
    return queued(async function () {
      var fresh = await api.defaultProject();
      if (!fresh || !fresh.viola) throw Error('读不到现在的默认一组，请再试一次。');
      var next = copyOf(fresh); transform(next); await saveDefaults(api, next);
    });
  }
  function slotOf(next, k) { var v = k === 'viola' ? next.viola : next.team[k]; if (!v) throw Error('这一位已经不在了，请看一眼现在的一组。'); return v; }
  // 核心回 null、回错误对象都不算存好（核心不认这条命令时桥那边回的就是 null）
  function checked(r) { if (!r || typeof r !== 'object' || r.ok === false || r.error) throw Error((r && (r.error || r.why)) || '没存成，再试一次。'); return r; }
  async function saveDefaults(api, next) {
    var r = checked(await api.defaults('set', next)), w = typeof r.warning === 'string' && r.warning ? r.warning : '';
    finished('存好了，以后新建的项目用这一组。' + (w ? '提醒：' + (T.hooks && T.hooks.tidy ? T.hooks.tidy(w) : w) : ''));
  }
  // 新项目默认带哪些软件自带的工具（插件）：和成员改动同一套（整组交给核心 defaults set、同一句提示）。
  // 只动这三个，别的插件名原样留着；name 为 null 时三个都打开。存不进去照实说，不说存好了。
  var BUILT_IN_PLUGINS = [['look', '看视频画面', '关掉以后 AI 看不到视频画面，也听不出声音大小'], ['material', '读文档与语音转写', '读 Word、PDF、表格、网页，把录音转成文字'],
    ['assets', '素材检索', '找素材、查重复、查提示词和来源']];
  async function setPlugins(api, d, name, want) {
    var names = BUILT_IN_PLUGINS.map(function (p) { return p[0]; });
    try {
      await mutateDefaults(api, function (next) {
        var keep = BUILT_IN_PLUGINS.filter(function (p) { return name === null || p[0] === name ? want : next.plugins.indexOf(p[0]) >= 0; }).map(function (p) { return p[0]; });
        next.plugins = keep.concat(next.plugins.filter(function (n) { return names.indexOf(n) < 0; }));
      });
    } catch (e) { finished('没存成：' + plain(e)); }
  }
  function editDefault(api, d, k) {
    var v = k === 'viola' ? d.viola : d.team[k], who = v.title || (k === 'viola' ? 'Viola' : k);
    return pick({who: who, title: '新项目里的' + sp(who) + '用哪个模型', current: root.CreatorModels.key(v.base, v.model),
      ctitle: function (e) { return '新项目里的' + sp(who) + '改用 ' + e.name + '？'; },
      when: function () { return '只影响以后新建的项目，已经建好的项目不变。'; }, yes: function () { return '改'; },
      apply: function (e) { return mutateDefaults(api, function (next) { var slot = slotOf(next, k); slot.base = e.base; slot.model = e.model; }); }});
  }
  function addDefault(api, d) {
    return pick({who: '新成员', title: '新项目里加一位：选它用的模型', current: '', ctitle: function (e) { return '新项目里加一位用「' + e.name + '」的成员？'; },
      when: function () { return '以后新建的项目里会多这一位。已经建好的项目不变。'; }, yes: function () { return '加'; }, no: '不加了',
      apply: function (e) { return mutateDefaults(api, function (next) { var n = 2; while (next.team['member-' + n]) n++; next.team['member-' + n] = {base: e.base, model: e.model, title: '成员 ' + n}; }); }});
  }
  function removeDefault(api, d, k) {
    var who = d.team[k].title || k;
    return sheet('新项目里去掉' + who + '？', ['以后新建的项目里没有这一位。已经建好的项目不变。'], {text: '去掉', run: function () { return mutateDefaults(api, function (next) { slotOf(next, k); delete next.team[k]; }); }}, '不去掉');
  }

  root.TeamUI = {sp: sp, pending: pending, entries: entries, sheet: sheet,
    Waiting: {attach: attachWaiting, draw: drawWaiting, sent: sent, clear: clearSent, dots: dots},
    Stop: {run: stopSeat, stopping: stopping, phase: phaseOf},
    NewProject: {attach: function (o) { N.hooks = o; }, open: openNewProject},
    Team: {attach: attachTeam, ability: ability, chip: modelChip, change: changeModel, add: addSeat, remove: removeSeat, load: loadBases, name: modelName, canAdd: canAdd, NOT_YET: NOT_YET, info: info, raw: function () { return T.raw || []; }, loadedAt: function () { return T.loadedAt || 0; }, presets: loadPresets, presetModel: presetModel, forget: forgetDialogs,
      switched: function (folder, seat, clear) { var k = folder + '|' + seat, on = !!T.switched[k]; if (clear) delete T.switched[k]; return on; }},
    Settings: {draw: function () { return root.CreatorSettings ? root.CreatorSettings.draw() : null; }, caption: caption, defaults: defaultsView, connections: connections, hearers: hearers}};
})(typeof window === 'undefined' ? globalThis : window);
