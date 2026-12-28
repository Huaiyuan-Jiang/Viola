/* 看片页（项目里的二级页面）：项目里的视频在软件里放，放到哪一刻按一下记一条，写一句话；记过的条目看得见、能改、能删，点一下跳回那一刻；
   最后一次发给Viola：一段普通的话，里面是哪个文件、每一条的时间、写的那句、那一帧的图（都用 @「相对项目的路径」，AI 在项目文件夹里打得开）。
   帧是正在放的这个 <video> 停在那一刻画到 canvas 上存成 jpg，不起进程、不弹窗口。存读都走主进程 review.cjs，记录在项目文件夹的「看片记录」里。
   一条可以记成一段（定起点、定终点，终点在起点之后）；可以挑另一个视频前后对着看（中间一条线，鼠标、触摸、键盘都能拖）；
   发出去时可以勾「只重看我记的这几处」，话的第一行写【只重看这几处】。
   页面上的字一律用 textContent 写。 */
(function (root) {
  'use strict';
  var MAX_SIDE = 1920, LIMIT = 15800;   // 一段话最多多长：核心收 16000 字，留一点余量
  function ms(t) { return Math.max(0, Math.round((Number(t) || 0) * 1000)); }
  // 时间写成 分:秒.毫秒，过了一小时是 时:分:秒.毫秒
  function fmt(t) {
    var n = ms(t), h = Math.floor(n / 3600000), m = Math.floor(n / 60000) % 60, s = (n % 60000) / 1000;
    var tail = String(m).padStart(2, '0') + ':' + s.toFixed(3).padStart(6, '0');
    return h ? h + ':' + tail : tail;
  }
  // 记下的时间要写成整毫秒，又要照着它取帧还是图上这一帧：四舍五入可能落到上一帧末尾或下一帧开头（帧起点不是整毫秒时）。
  // 所以按这个顺序试三个整毫秒（四舍五入、往下、往上），look(c) 跳到 c 看画面是不是取下的那一帧，用第一个对上的；
  // 都对不上（极少见）就跳回 t、用 t。
  async function exact(t, look) {
    var a = [Math.round(t * 1000), Math.floor(t * 1000), Math.ceil(t * 1000)];
    for (var i = 0; i < a.length; i++) if (a.indexOf(a[i]) === i && await look(a[i] / 1000)) return a[i] / 1000;
    await look(t); return t;
  }
  // 一段时间（起点到终点）写成 00m12.400s–00m18.900s；过了一小时是 1h02m03.200s。单个时间点还是上面的 fmt。
  function stamp(t) {
    var n = ms(t), h = Math.floor(n / 3600000), m = Math.floor(n / 60000) % 60, s = (n % 60000) / 1000;
    return (h ? h + 'h' : '') + String(m).padStart(2, '0') + 'm' + s.toFixed(3).padStart(6, '0') + 's';
  }
  // 这一条是不是一段：终点是数、而且在起点之后（核心也是这个规矩）
  function ranged(n) { return !!n && typeof n.end_t === 'number' && isFinite(n.end_t) && n.end_t > n.t; }
  function span(n) { return ranged(n) ? stamp(n.t) + '–' + stamp(n.end_t) : fmt(n.t); }
  function secs(t) { return (ms(t) / 1000).toFixed(3); }
  var ONLY = '【只重看这几处】';
  // 发出去的那段话：普通的话，团队照常收。时间从视频开头算，到毫秒。
  function line(n, i) {
    var when = ranged(n) ? span(n) + '（第 ' + secs(n.t) + '–' + secs(n.end_t) + ' 秒）' : fmt(n.t) + '（第 ' + secs(n.t) + ' 秒）';
    return [(i + 1) + '. ' + when + n.text + (n.old ? '（记在旧的那一版上，视频后来换过）' : '') + (n.sent && n.edited_at ? '（这条之前发过，后来改了说法，以这次为准）' : ''),
      '   ' + (ranged(n) ? '起点那一帧：' : '那一帧：') + (n.frame ? '@「' + n.frame + '」' : '（图找不到了）')].concat(boxLine(n)).join('\n');
  }
  // 画面上框出的一处：x,y,宽,高 按视频原尺寸的像素、从左上角量，AI 拿去就能用；没框的条目一个字不多
  function goodBox(n) {
    var b = n && n.box, z = n && n.size, ok = function (x, lo) { return Number.isInteger(x) && x >= lo && x <= 16384; };
    return Array.isArray(b) && b.length === 4 && Array.isArray(z) && z.length === 2 && ok(z[0], 1) && ok(z[1], 1) && ok(b[0], 0) && ok(b[1], 0) && ok(b[2], 2) && ok(b[3], 2) && b[0] + b[2] <= z[0] && b[1] + b[3] <= z[1];
  }
  function boxLine(n) {
    if (!goodBox(n)) return [];
    return ['   画面上指的一处：框 ' + n.box.join(',') + '（x,y,宽,高，按视频原尺寸 ' + n.size[0] + '×' + n.size[1] + ' 的像素，从左上角量起）' + (n.frame ? '，图上红框圈着的就是这一处' : '') + '。'];
  }
  // changed_only：只重看记下的这几处。写在话的第一行，Viola一眼看到；其余的不用重看
  function message(video, notes, missing, changedOnly) {
    var head = changedOnly ? [ONLY + '请只重看下面记的这几处，其余部分不用重看。', ''] : [];
    return head.concat(['我在软件里看了 @「' + video + '」，记了 ' + notes.length + ' 处：' + (missing ? '（这个视频现在已经不在项目里了，下面的图是当时那一帧）' : ''), ''])
      .concat(notes.map(line), ['', '时间都从视频开头算；' + (notes.some(ranged) ? '写成一段的，改动就在起点到终点之间；' : '') + tail(notes)]).join('\n');
  }
  // 结尾那句只说真的：图都在才说每条的图就是那一刻；有找不到的照实说
  function tail(notes) {
    var lost = notes.filter(function (n) { return !n.frame; }).length;
    return !lost ? '每条的图就是那一刻的画面。' : lost === notes.length ? '这几条当时存的图都已经不在项目里了。'
      : '写着「图找不到了」的那几条，当时存的图已经不在项目里了；其余每条的图就是那一刻的画面。';
  }
  // 一段话装得下的前几条（核心一句话有上限）；一条都装不下时也发这一条，让核心照实说
  // 先按每条那几行的长度累加估个上界（光这几行就超了，整段话肯定超），再在上界以内二分：话的长度随条数只增不减。
  // 两千条、每条两千字也只拼十来次，不再从最多一条条往下减。
  function fit(video, notes, missing, changedOnly) {
    var n = notes.length, k = 0, sum = 0;
    while (k < n && sum <= LIMIT) { sum += line(notes[k], k).length + 1; k++; }
    var lo = 1, hi = sum > LIMIT ? Math.max(1, k - 1) : n;
    while (lo < hi) {
      var mid = (lo + hi + 1) >> 1;
      if (message(video, notes.slice(0, mid), missing, changedOnly).length <= LIMIT) lo = mid; else hi = mid - 1;
    }
    return notes.slice(0, lo);
  }
  // 先放现在这一版上记的（按时间），再放旧的那一版上的
  function ordered(notes) {
    return notes.slice().sort(function (a, b) { return (a.old ? 1 : 0) - (b.old ? 1 : 0) || a.t - b.t; });
  }
  function size(n) { return n < 1048576 ? Math.max(1, Math.round(n / 1024)) + ' KB' : (n / 1048576).toFixed(1) + ' MB'; }
  var composing = function (e) { return e.isComposing || e.keyCode === 229; };   // 输入法正在组字：Esc、回车归输入法

  // 前后对比：左边是现在打开的这一版（前），右边是挑来对比的那一版（后），中间一条线拖到哪里，哪边就多露一点
  function clampSplit(p) { p = Number(p); if (!isFinite(p)) p = 50; return Math.min(100, Math.max(0, Math.round(p * 10) / 10)); }
  // 分界线上按键：左右（上下）挪 2%，按着 Shift 或 PageUp/PageDown 挪 10%，Home/End 到头；不是这几个键回 null
  function nudge(key, p, shift) {
    var step = shift ? 10 : 2;
    if (key === 'ArrowLeft' || key === 'ArrowDown') return clampSplit(p - step);
    if (key === 'ArrowRight' || key === 'ArrowUp') return clampSplit(p + step);
    if (key === 'PageDown') return clampSplit(p - 10);
    if (key === 'PageUp') return clampSplit(p + 10);
    if (key === 'Home') return 0;
    if (key === 'End') return 100;
    return null;
  }
  var cmp = {on: false, clips: [], rel: '', token: 0, split: 50, drag: false};   // 对比：开没开、能挑的视频、挑了哪个、分界线在百分之几
  var range = null;                                                              // 定起点、定终点：{t0, t1}，t1 没定时是 null
  var changedOnly = false;                                                       // 「只重看我记的这几处」勾没勾（换视频、换项目收起）
  // 记一条写了一半就换了视频或项目：那一条（帧、时间、框、写的字）按「项目 + 视频」先收着，再点开这个视频时原样摆回来
  var parked = {}, PARK_MOST = 20;

  var api = null, box = null, opt = {}, cur = null, busy = false, pending = null, editing = null, typing = null, undo = null, error = '';
  var openSeq = 0;   // 点开请求的序号：每次 open()、forget() 加一，打开的结果回来时序号对不上就丢掉
  var gen = 0;   // 打开代次：每换一次视频（或换项目作废）加一，取帧、存条目回来时代次对不上就丢掉结果
  function violaName() { var n = opt && typeof opt.viola === 'function' ? opt.viola() : ''; return typeof n === 'string' && n.trim() ? n.trim() : 'Viola'; }
  var $ = function (sel) { return box.querySelector(sel); };
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, onclick, title) { var b = el('button', cls, text); b.type = 'button'; if (onclick) b.onclick = onclick; if (title) b.title = title; return b; }
  function icon(name) { var s = el('span', 'ic'); s.setAttribute('aria-hidden', 'true'); s.dataset.icon = name; if (root.ICONS && root.ICONS[name]) s.innerHTML = root.ICONS[name]; return s; }
  function mediaUrl(rel) { var M = root.CreatorMedia; return M ? M.url('f', rel, cur && cur.folder) : ''; }   // 带这个视频所在项目的记号（media-url.js）

  function build() {
    box.replaceChildren();
    var hd = el('div', 'rv-hd');
    // 返回箭头的 svg 挂上 i：填文字色（base.css 的 svg.i），深色下不再是看不见的黑箭头
    var backIc = icon('chevron_left_20_regular'), backSvg = backIc.querySelector('svg'); if (backSvg) backSvg.classList.add('i');
    var back = button('btn sm rv-back', null, function () { opt.back(); }); back.append(backIc, el('span', null, '回到对话'));
    var title = el('div', 'rv-title'); title.append(el('h1', 'rv-name'), el('span', 'rv-path'));
    hd.append(back, title, el('span', 'hd-grow'),
      button('btn sm rv-mention', '在输入框里提到它', function () { if (cur) opt.mention(cur.video); }, '回到对话，把这个视频放进输入框'),
      button('btn sm rv-external', '用其他程序打开', function () { if (cur) api.openFile(cur.video).catch(say); }));

    var screen = el('div', 'rv-screen');
    var v = document.createElement('video'); v.className = 'rv-video'; v.controls = true; v.preload = 'auto'; v.crossOrigin = 'anonymous'; v.playsInline = true;
    v.setAttribute('aria-label', '视频');
    v.addEventListener('timeupdate', now); v.addEventListener('seeked', now); v.addEventListener('loadedmetadata', function () { now(); state(); });
    v.addEventListener('error', function () { if (cur && !cur.missing) { cur.cant = true; draw(); } });
    // 放着时差 0.12 秒以内不拉它（免得抖）；停下、拖到某一刻时一定对齐到同一刻，定帧比对才准
    ['play', 'timeupdate', 'ratechange'].forEach(function (k) { v.addEventListener(k, function () { syncB(); }); });
    ['pause', 'seeked'].forEach(function (k) { v.addEventListener(k, function () { syncB(true); }); });
    ['play', 'pause'].forEach(function (k) { v.addEventListener(k, cmpUi); });
    v.addEventListener('play', function () { hideOld(); if (boxOn) boxing(false); if (!pending) drawBox(null); });
    // 记一条的框开着时离开取下的那一帧：框的状态退出；画面上已经框好的那一块只在取下的那一帧上摆出来（框指的是存下的那张图）
    v.addEventListener('seeking', function () { if (boxOn && pending && Math.abs(v.currentTime - pending.t) > 0.001) boxing(false); });
    v.addEventListener('seeked', function () { if (pending && pending.box && !boxOn) drawBox(Math.abs(v.currentTime - pending.t) <= 0.001 ? pending.box : null); });
    // 旧的那一版上那一帧盖在视频上：盖板上自带「回到视频」，视频一放、换视频、再点开都收起
    var old = el('div', 'rv-oldview hidden'); old.append(el('img'), el('div', 'rv-oldnote'), button('btn sm rv-oldback', '回到视频', function () { hideOld(); v.focus(); }));
    // 对比用的第二个视频叠在第一个上面，只出声音以外的画面：静音、没有自带的控制条，跟着第一个放、停、跳
    var vb = document.createElement('video'); vb.className = 'rv-video-b hidden'; vb.muted = true; vb.preload = 'auto'; vb.crossOrigin = 'anonymous'; vb.playsInline = true; vb.tabIndex = -1;
    vb.setAttribute('aria-hidden', 'true');
    vb.addEventListener('loadedmetadata', function () { syncB(true); });
    vb.addEventListener('error', function () { if (cmp.rel) { say('对比的这个视频放不了，换一个试试。'); cmp.rel = ''; showB(false); } });
    var split = el('div', 'rv-split hidden'); split.tabIndex = 0; split.setAttribute('role', 'slider'); split.setAttribute('aria-orientation', 'horizontal');
    split.setAttribute('aria-label', '前后对比的分界线'); split.setAttribute('aria-valuemin', '0'); split.setAttribute('aria-valuemax', '100'); split.title = '拖动，或用左右方向键：线左边是前，右边是后';
    split.append(el('span', 'rv-split-grip'));
    split.addEventListener('keydown', function (e) {
      var p = nudge(e.key, cmp.split, e.shiftKey); if (p == null) return;
      e.preventDefault(); e.stopPropagation(); setSplit(p);
    });
    var tagA = el('span', 'rv-split-tag rv-split-a hidden', '前'), tagB = el('span', 'rv-split-tag rv-split-b hidden', '后');
    // 在画面上按下去拖：分界线跟着手走（鼠标、触摸、笔都一样）
    var dragTo = function (x) { var r = screen.getBoundingClientRect(); if (r && r.width) setSplit((x - r.left) / r.width * 100); };
    screen.addEventListener('pointerdown', function (e) {
      if (!cmp.rel || e.button > 0) return;
      cmp.drag = true; try { screen.setPointerCapture(e.pointerId); } catch (x) { /* 抓不住指针：拖不出画面外，照样能拖 */ }
      dragTo(e.clientX); if (e.preventDefault) e.preventDefault(); split.focus();
    });
    screen.addEventListener('pointermove', function (e) { if (cmp.drag) dragTo(e.clientX); });
    var stopDrag = function (e) { if (!cmp.drag) return; cmp.drag = false; try { screen.releasePointerCapture(e.pointerId); } catch (x) { /* 没抓住就没得放 */ } };
    screen.addEventListener('pointerup', stopDrag); screen.addEventListener('pointercancel', stopDrag);
    // 在画面上框出一处：rv-boxer 只在「在画面上框出来」以后盖在画面上收拖动；rv-boxrect 是框出来的那一块
    var boxer = el('div', 'rv-boxer hidden'); boxer.tabIndex = -1; boxer.setAttribute('aria-label', '在画面上拖一个框');
    boxer.addEventListener('pointerdown', boxDown); boxer.addEventListener('pointermove', boxMove); boxer.addEventListener('pointerup', boxUp); boxer.addEventListener('pointercancel', boxUp);
    boxer.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); boxing(false); } });
    screen.append(v, vb, old, el('div', 'rv-cant hidden'), split, tagA, tagB, el('div', 'rv-boxrect hidden'), boxer);
    if (root.ResizeObserver) new root.ResizeObserver(function () { drawBox(shown); }).observe(screen);   // 画面大小变了：框按新的大小重摆
    var mk = button('btn accent rv-mark', null, mark, '在这一刻记一条（回车）'); mk.append(el('span', 'rv-dot'), el('span', 'rv-mark-t', '在这一刻记一条'));
    var rs = button('btn sm rv-rstart', '定起点', setStart, '把现在这一刻当作要改的这一段的起点'), re = button('btn sm rv-rend', '定终点', setEnd, '把现在这一刻当作这一段的终点，要在起点之后');
    var rc = button('rv-tool rv-rclear hidden', '取消这一段', clearRange, '不记成一段了');
    var cb = button('btn sm rv-cmpbtn', '对比版本', toggleCmp, '拿项目里另一个视频和它前后对着看'); cb.setAttribute('aria-pressed', 'false');
    var bar = el('div', 'rv-bar'); bar.append(mk, rs, re, rc, el('span', 'rv-range hidden'), cb, el('span', 'rv-key', '按回车'), el('span', 'hd-grow'), el('span', 'rv-now'));
    var cmpBar = el('div', 'rv-cmp hidden'); cmpBar.setAttribute('role', 'group'); cmpBar.setAttribute('aria-label', '前后对比');
    var pick = el('select', 'rv-cmp-pick'); pick.setAttribute('aria-label', '拿哪一个视频来对比'); pick.onchange = function () { choose(pick.value); };
    var seek = el('input', 'rv-cmp-seek'); seek.type = 'range'; seek.min = '0'; seek.max = '1000'; seek.step = '1'; seek.value = '0'; seek.setAttribute('aria-label', '两个视频一起拖到哪一刻');
    seek.oninput = function () { var m = $('.rv-video'); if (m && isFinite(m.duration)) m.currentTime = Number(seek.value) / 1000 * m.duration; };
    cmpBar.append(el('span', 'rv-cmp-l', '前：现在这一版　后：'), pick, button('btn sm rv-cmp-play', '放', function () { var m = $('.rv-video'); if (m.paused) m.play().catch(function () {}); else m.pause(); }),
      seek, el('span', 'rv-cmp-time'), el('span', 'rv-cmp-pct'), button('btn sm rv-cmp-off', '退出对比', closeCmp));
    var form = el('form', 'rv-write hidden'); form.setAttribute('aria-label', '这一刻要改什么');
    var shot = el('img', 'rv-shot'); shot.alt = '';
    var input = el('input', 'rv-input'); input.type = 'text'; input.maxLength = 2000; input.autocomplete = 'off'; input.placeholder = '这一刻要改什么，写一句就行'; input.setAttribute('aria-label', '这一刻要改什么');
    var ok = el('button', 'btn accent sm', '记下'); ok.type = 'submit';
    var mid = el('div', 'rv-write-mid'); mid.append(el('span', 'rv-at'), input, el('div', 'rv-boxline'));
    form.append(shot, mid, ok, button('btn sm', '不记了', drop));
    form.onsubmit = function (e) { e.preventDefault(); keep(); };
    input.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !composing(e)) { e.preventDefault(); drop(); } });
    var err = el('div', 'rv-err hidden'); err.setAttribute('role', 'alert');
    var stage = el('div', 'rv-stage'); stage.append(screen, bar, cmpBar, form, err);

    var side = el('aside', 'rv-side'); side.setAttribute('aria-label', '记下的条目');
    var sh = el('div', 'side-h rv-side-h'); sh.append(el('span', null, '记下的'), el('span', 'rv-count'));
    var list = el('div', 'rv-list'); list.setAttribute('role', 'list');
    var send = el('div', 'rv-send'), note = el('div', 'rv-send-note'); note.setAttribute('role', 'status');
    var only = el('label', 'rv-only');   // 悬停的字跟着Viola的名字，在 state() 里写
    var onlyBox = el('input', 'rv-only-box'); onlyBox.type = 'checkbox'; onlyBox.checked = changedOnly;
    onlyBox.onchange = function () { changedOnly = !!onlyBox.checked; state(); };
    only.append(onlyBox, el('span', null, '只重看我记的这几处'));
    send.append(note, only, button('btn accent rv-send-btn', null, sendAll));
    var store = el('div', 'rv-store'); store.append(button('rv-tool rv-tidy', null, tidy));
    side.append(sh, list, send, store, el('div', 'rv-others'));
    var body = el('div', 'rv-body'); body.append(stage, side);
    box.append(hd, body);
    box.addEventListener('keydown', onKey);
  }

  // 页面上的快捷键：在打字的框里不管；回车记一条，空格放或停（焦点在视频上时让视频自己处理空格）。
  function onKey(e) {
    if (!cur || box.classList.contains('hidden')) return;
    var t = e.target, tag = t && t.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable)) return;
    var v = $('.rv-video');
    if (e.key === 'Enter' && (tag !== 'BUTTON' || t.classList.contains('rv-mark')) && tag !== 'A') { e.preventDefault(); mark(); }
    else if (e.key === ' ' && t !== v && tag !== 'BUTTON') { e.preventDefault(); if (v.paused) v.play().catch(function () {}); else v.pause(); }
  }
  function now() { var v = $('.rv-video'); if (v) $('.rv-now').textContent = fmt(v.currentTime) + (isFinite(v.duration) ? ' / ' + fmt(v.duration) : ''); if (cmp.on) cmpUi(); }

  // ---- 定起点、定终点：记成一段，不只是一个点 ----
  function here() { var v = $('.rv-video'); return Math.round((v && v.currentTime || 0) * 1000) / 1000; }
  function drawRange() {
    var r = range, txt = $('.rv-range'), done = !!r && r.t1 != null;
    txt.textContent = !r ? '' : done ? '一段：' + stamp(r.t0) + '–' + stamp(r.t1) : '起点 ' + stamp(r.t0) + '，还没定终点';
    txt.classList.toggle('hidden', !r); $('.rv-rclear').classList.toggle('hidden', !r);
    $('.rv-mark-t').textContent = done ? '把这一段记下来' : '在这一刻记一条';
  }
  function setStart() {
    if (!cur || cur.missing || cur.cant) return;
    var t = here(); range = {t0: t, t1: range && range.t1 != null && range.t1 > t ? range.t1 : null}; say(''); drawRange();
  }
  function setEnd() {
    if (!cur || cur.missing || cur.cant) return;
    if (!range) { say('先定起点，再定终点。'); return; }
    var t = here();
    if (!(t > range.t0)) { say('终点要在起点之后：现在是 ' + stamp(t) + '，起点是 ' + stamp(range.t0) + '。'); return; }
    range.t1 = t; say(''); drawRange();
  }
  function clearRange() { range = null; drawRange(); }

  // ---- 前后对比 ----
  // 第二个视频跟着第一个：放、停、倍速一起，位置差一点点（0.12 秒）以内不动它，免得来回抖。
  // 第二个比第一个短：第一个放过了它的结尾，它停在最后一帧、标上「已到结尾」，不再一直被拉着跳；第一个拖回它的长度以内才接着跟。
  var B_END = 0.05;
  function bLabel() { var t = $('.rv-split-b'); if (t && cmp.rel) t.textContent = '后：' + cmp.rel.slice(cmp.rel.lastIndexOf('/') + 1) + (cmp.bEnded ? '（已到结尾）' : ''); }
  function syncB(force) {
    var v = $('.rv-video'), b = $('.rv-video-b'); if (!cmp.rel || !v || !b) return;
    var end = isFinite(b.duration) && b.duration > 0 ? b.duration : null, past = end != null && (v.currentTime || 0) >= end - B_END;
    if (past) {
      if (!cmp.bEnded) { cmp.bEnded = true; if (!b.paused) b.pause(); try { b.currentTime = Math.max(0, end - 0.001); } catch (e) { /* 停不到最后一帧也照样标结尾 */ } bLabel(); }
      else if (!b.paused) b.pause();
      if (b.playbackRate !== v.playbackRate) b.playbackRate = v.playbackRate;
      return;
    }
    if (cmp.bEnded) { cmp.bEnded = false; bLabel(); force = true; }
    if (force === true || Math.abs((b.currentTime || 0) - (v.currentTime || 0)) > 0.12) { try { b.currentTime = v.currentTime; } catch (e) { /* 还没读到长度：等 loadedmetadata 再对一次 */ } }
    if (b.playbackRate !== v.playbackRate) b.playbackRate = v.playbackRate;
    if (v.paused && !b.paused) b.pause();
    else if (!v.paused && b.paused) { var p = b.play(); if (p && p.catch) p.catch(function () {}); }
  }
  function showB(on) {
    ['.rv-video-b', '.rv-split', '.rv-split-a', '.rv-split-b'].forEach(function (s) { $(s).classList.toggle('hidden', !on); });
    $('.rv-screen').classList.toggle('rv-comparing', !!on);
    cmp.bEnded = false;
    var b = $('.rv-video-b'); if (!on) { b.pause(); b.removeAttribute('src'); b.load(); b.style.clipPath = ''; }
    else bLabel();
  }
  function cmpUi() {
    var v = $('.rv-video'); if (!v) return;
    $('.rv-cmpbtn').setAttribute('aria-pressed', String(cmp.on));
    if (!cmp.on) return;
    $('.rv-cmp-play').textContent = v.paused ? '放' : '停';
    var seek = $('.rv-cmp-seek'); if (isFinite(v.duration) && v.duration > 0 && document.activeElement !== seek) seek.value = String(Math.round(v.currentTime / v.duration * 1000));
    $('.rv-cmp-time').textContent = fmt(v.currentTime) + (isFinite(v.duration) ? ' / ' + fmt(v.duration) : '');
    $('.rv-cmp-pct').textContent = cmp.rel ? '前 ' + Math.round(cmp.split) + '% · 后 ' + Math.round(100 - cmp.split) + '%' : '';
  }
  function setSplit(p) {
    cmp.split = clampSplit(p);
    var b = $('.rv-video-b'), h = $('.rv-split');
    if (b) b.style.clipPath = 'inset(0 0 0 ' + cmp.split + '%)';   // 线右边露出「后」，左边是下面那个「前」
    if (h) { h.style.left = cmp.split + '%'; h.setAttribute('aria-valuenow', String(Math.round(cmp.split))); h.setAttribute('aria-valuetext', '前 ' + Math.round(cmp.split) + '%，后 ' + Math.round(100 - cmp.split) + '%'); }
    cmpUi(); return cmp.split;
  }
  function drawPick() {
    var pick = $('.rv-cmp-pick'); pick.replaceChildren();
    var first = el('option', null, cmp.clips.length ? '选一个视频来对比…' : '项目里没有别的视频可对比'); first.value = ''; pick.append(first);
    cmp.clips.forEach(function (rel) { var o = el('option', null, rel); o.value = rel; pick.append(o); });
    pick.value = cmp.rel; pick.disabled = !cmp.clips.length;
  }
  async function openCmp() {
    if (!cur || cur.missing || cur.cant || cmp.on) return;
    var at = cur, list = [];
    if (boxOn) boxing(false);   // 正在框的时候打开对比：先退出框的状态，对比的分界线照常能拖
    cmp.on = true; cmp.rel = ''; cmp.clips = []; $('.rv-video').controls = false; $('.rv-cmp').classList.remove('hidden'); drawPick(); cmpUi();
    try { var r = await api.review('compare', {folder: at.folder, base_rel: at.video, compare_rel: null}); list = r && Array.isArray(r.clips) ? r.clips : []; }
    catch (e) { say(e); list = (at.others || []).filter(function (x) { return x.exists; }).map(function (x) { return x.video; }); }
    if (cur !== at || !cmp.on) return;
    cmp.clips = list.filter(function (rel) { return rel !== at.video; }); drawPick(); cmpUi();
  }
  function closeCmp() {
    cmp.token++; cmp.drag = false;
    if (!box) { cmp.on = false; cmp.rel = ''; return; }
    var was = cmp.on; cmp.on = false; cmp.rel = ''; showB(false); $('.rv-cmp').classList.add('hidden'); $('.rv-video').controls = true; cmpUi(); drawBoxLine();
    if (was) $('.rv-cmpbtn').focus();
  }
  function toggleCmp() { if (cmp.on) closeCmp(); else openCmp(); }
  async function choose(rel) {
    say('');   // 上一次的错误条（比如列候选没成）换一个视频时先收掉
    var mine = ++cmp.token, at = cur; cmp.rel = ''; showB(false); cmpUi();
    if (!rel || !at) return;
    try {
      var r = await api.review('compare', {folder: at.folder, base_rel: at.video, compare_rel: rel});
      if (mine !== cmp.token || cur !== at || !cmp.on) return;
      if (!r || !r.compare_url) throw Error('这个视频打不开，换一个试试。');
      cmp.rel = rel; var b = $('.rv-video-b'); b.src = r.compare_url; b.load(); showB(true); setSplit(cmp.split); syncB(true);
      if (boxOn) boxing(false); else drawBoxLine();   // 对比着的时候不能框：按钮跟着按不了
    } catch (e) { if (mine === cmp.token) { say(e); drawPick(); } }
  }
  function say(e) { error = e ? (root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, '')) : ''; var b = $('.rv-err'); b.textContent = error; b.classList.toggle('hidden', !error); }

  // 跳到 t，等画面真停在那里
  function seek(v, t) {
    return new Promise(function (ok, bad) {
      function fin(event) {
        clearTimeout(timer); v.removeEventListener('seeked', fin);
        if (event && !v.seeking && v.readyState >= 2 && Math.abs(v.currentTime - t) <= 0.001) ok();
        else bad(Error('没能定位到这一帧，请再试一次。'));
      }
      var timer = setTimeout(fin, 2500); v.addEventListener('seeked', fin);
      try { v.currentTime = t; } catch (e) { fin(); }
    });
  }
  // 画面缩成 32x18 的灰度，用来比两帧是不是同一帧
  function tiny(v) { var c = document.createElement('canvas'); c.width = 32; c.height = 18; var g = c.getContext('2d'); g.drawImage(v, 0, 0, 32, 18); return g.getImageData(0, 0, 32, 18).data; }
  function same(a, b) { var d = 0; for (var i = 0; i < a.length; i += 4) d += Math.abs(a[i] + a[i + 1] + a[i + 2] - b[i] - b[i + 1] - b[i + 2]); return d / (a.length / 4) < 6; }
  function grab(v) {
    var w = v.videoWidth, h = v.videoHeight, k = Math.min(1, MAX_SIDE / Math.max(w, h));
    var c = document.createElement('canvas'); c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
    c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
    return new Promise(function (ok, bad) {
      try { c.toBlob(function (b) { if (!b) return bad(Error('这一帧取不到。')); b.arrayBuffer().then(function (a) { ok({bytes: new Uint8Array(a), url: URL.createObjectURL(b), canvas: c}); }, bad); }, 'image/jpeg', 0.9); }
      catch (e) { bad(Error('这一帧取不到。')); }
    });
  }
  // ---- 在画面上框出一处：只在记一条的框打开时能框；框的是视频原尺寸的像素，不框也照样能记 ----
  var boxDrag = null, boxOn = false, shown = null;   // shown：画面上正摆着的框（视频原尺寸像素），画面大小变了按它重摆
  // 画面里视频实际占的那一块（视频按比例缩进画面框，上下或左右可能留黑边）
  function content(v, r) { var vw = v.videoWidth, vh = v.videoHeight, s = Math.min(r.width / vw, r.height / vh); return {s: s, x: (r.width - vw * s) / 2, y: (r.height - vh * s) / 2, vw: vw, vh: vh}; }
  // 按下去、松开的两个点（相对画面框的像素）换成视频原尺寸里的框 [x, y, 宽, 高]；拖出视频外的部分截掉；太小（不到 4 像素）不算
  function boxOf(a, b, c) {
    var px = function (x, max) { return Math.max(0, Math.min(max, x)); };
    var x0 = px((Math.min(a[0], b[0]) - c.x) / c.s, c.vw), x1 = px((Math.max(a[0], b[0]) - c.x) / c.s, c.vw);
    var y0 = px((Math.min(a[1], b[1]) - c.y) / c.s, c.vh), y1 = px((Math.max(a[1], b[1]) - c.y) / c.s, c.vh);
    var x = Math.floor(x0), y = Math.floor(y0), w = Math.min(c.vw, Math.ceil(x1)) - x, h = Math.min(c.vh, Math.ceil(y1)) - y;
    return w >= 4 && h >= 4 ? [x, y, w, h] : null;
  }
  function drawBox(b) {
    var r = $('.rv-boxrect'), v = $('.rv-video'), sc = $('.rv-screen'), rect = sc && sc.getBoundingClientRect();
    shown = b || null;
    if (!r) return; if (!b || !v || !v.videoWidth || !rect || !rect.width) { r.classList.add('hidden'); return; }
    var c = content(v, rect);
    r.style.left = (c.x + b[0] * c.s) + 'px'; r.style.top = (c.y + b[1] * c.s) + 'px'; r.style.width = (b[2] * c.s) + 'px'; r.style.height = (b[3] * c.s) + 'px'; r.classList.remove('hidden');
  }
  function boxing(on) {
    boxOn = !!on && !!pending && !cmp.rel; boxDrag = null;
    var bx = $('.rv-boxer'), v = $('.rv-video'); bx.classList.toggle('hidden', !boxOn);
    // 框画在取下的那一帧上：中间拖过进度条、点过别的条目的，先停下跳回那一帧再框（存下的图、时间和框才对得上）
    if (boxOn) { v.pause(); if (Math.abs(v.currentTime - pending.t) > 0.001) v.currentTime = pending.t; bx.focus(); } else if (pending) $('.rv-input').focus();
    drawBoxLine();
  }
  function drawBoxLine() {
    var line = $('.rv-boxline'); if (!line) return; line.replaceChildren();
    if (!pending) return;
    if (boxOn) { line.append(el('span', 'rv-boxhint', '在画面上按住拖一个框'), button('rv-tool rv-boxcancel', '取消', function () { boxing(false); })); return; }
    if (pending.box) { line.append(el('span', 'rv-boxok', '已框出画面上的一处'), button('rv-tool rv-rebox', '重框', function () { boxing(true); }), button('rv-tool rv-unbox', '不框了', function () { pending.box = null; pending.size = null; drawBox(null); drawBoxLine(); $('.rv-input').focus(); })); return; }
    var go = button('rv-tool rv-boxbtn', '在画面上框出来', function () { boxing(true); }, cmp.rel ? '先退出对比再框' : '拖一个框，指给Viola看是画面上哪一处（不框也能记）');
    go.disabled = !!cmp.rel; line.append(go);
  }
  function boxPoint(e) { var r = $('.rv-screen').getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
  function boxDown(e) { if (!boxOn || e.button > 0) return; boxDrag = {a: boxPoint(e)}; try { e.currentTarget.setPointerCapture(e.pointerId); } catch (x) { /* 抓不住也照样能拖 */ } if (e.preventDefault) e.preventDefault(); }
  function boxMove(e) {
    if (!boxDrag) return; var v = $('.rv-video'), r = $('.rv-screen').getBoundingClientRect();
    var b = v && v.videoWidth ? boxOf(boxDrag.a, boxPoint(e), content(v, r)) : null; if (b) drawBox(b);
  }
  function boxUp(e) {
    if (!boxDrag) return; var v = $('.rv-video'), r = $('.rv-screen').getBoundingClientRect();
    var b = v && v.videoWidth && pending ? boxOf(boxDrag.a, boxPoint(e), content(v, r)) : null; boxDrag = null;
    try { e.currentTarget.releasePointerCapture(e.pointerId); } catch (x) { /* 没抓住就没得放 */ }
    if (!b) { drawBox(pending && pending.box); return; }   // 只点了一下、没拖开：不算框
    pending.box = b; pending.size = [v.videoWidth, v.videoHeight]; drawBox(b); boxing(false);
  }
  // 存下的那一帧图上画出框（画在框外面一圈，框里的像素不挡）；画不了就照原样存，框的数字照样发
  function outlined(p) {
    return new Promise(function (ok) {
      try {
        var src = p.canvas, c = document.createElement('canvas'); c.width = src.width; c.height = src.height;
        var g = c.getContext('2d'), k = src.width / p.size[0], lw = Math.max(2, Math.round(src.width / 400)), b = p.box;
        g.drawImage(src, 0, 0); g.lineWidth = lw; g.strokeStyle = '#ff2d2d';
        g.strokeRect(b[0] * k - lw / 2, b[1] * k - lw / 2, b[2] * k + lw, b[3] * k + lw);
        c.toBlob(function (bl) { if (!bl) return ok(p.jpeg); bl.arrayBuffer().then(function (a) { ok(new Uint8Array(a)); }, function () { ok(p.jpeg); }); }, 'image/jpeg', 0.9);
      } catch (e) { ok(p.jpeg); }
    });
  }
  async function mark() {
    var v = $('.rv-video');
    if (!cur || cur.cant || cur.missing || busy || pending || !v || v.readyState < 2 || !v.videoWidth) return;
    busy = true; say(''); hideOld();
    // 这一帧属于哪个视频、哪一版、第几次打开：取帧要等几下，等的工夫换了视频（「别的视频上记的」），回来的结果作废
    var at = cur, mine = gen, g = null, stale = function () { return cur !== at || gen !== mine; };
    try {
      // 起点、终点都定了：这一条记成一段，取的是起点那一帧；只定了起点没定终点：还是记现在这一刻
      var whole = range && range.t1 != null ? range : null, playing = !v.paused; v.pause(); await seek(v, whole ? whole.t0 : v.currentTime);
      if (stale()) return;
      g = await grab(v);
      if (stale()) { URL.revokeObjectURL(g.url); return; }
      var ref = tiny(v), t = await exact(v.currentTime, async function (c) { await seek(v, c); return same(tiny(v), ref); });
      if (stale()) { URL.revokeObjectURL(g.url); return; }
      var end = whole && whole.t1 > t ? whole.t1 : null;
      pending = {t: t, end: end, jpeg: g.bytes, url: g.url, canvas: g.canvas, box: null, size: null, playing: playing, folder: at.folder, video: at.video, version: at.version, gen: mine};
      drawBox(null); drawBoxLine();
      var form = $('.rv-write'); form.querySelector('.rv-shot').src = g.url; form.querySelector('.rv-at').textContent = span({t: t, end_t: end});
      var input = form.querySelector('.rv-input'); input.value = ''; form.classList.remove('hidden'); input.focus();
    } catch (e) { if (g && !pending) URL.revokeObjectURL(g.url); if (!stale()) say(e); } finally { busy = false; state(); }
  }
  function shotGone() { pending = null; $('.rv-write').classList.add('hidden'); if (boxOn || boxDrag) boxing(false); drawBox(null); drawBoxLine(); }
  function dropShot() { if (pending && pending.url) URL.revokeObjectURL(pending.url); shotGone(); }
  // 换视频、换项目时：框里写了字的那一条收起来（帧图、时间、框、字都留着），没写字的照旧丢掉。收着的最多 PARK_MOST 条，多了先丢最早的
  function park() {
    var p = pending, text = p ? $('.rv-input').value : '';
    if (!p || !text.trim()) return false;
    var key = p.folder + '\n' + p.video, was = parked[key];
    if (was && was.p.url && was.p.url !== p.url) URL.revokeObjectURL(was.p.url);
    delete parked[key]; parked[key] = {p: p, text: text};
    var keys = Object.keys(parked);
    while (keys.length > PARK_MOST) { var k = keys.shift(); if (parked[k].p.url) URL.revokeObjectURL(parked[k].p.url); delete parked[k]; }
    shotGone(); return true;
  }
  function dropParked() { Object.keys(parked).forEach(function (k) { if (parked[k].p.url) URL.revokeObjectURL(parked[k].p.url); }); parked = {}; }
  // 点开的正是收着半句的那个视频：原样摆回来，视频停到那一刻；视频已经不在项目里了就不摆（记不上去）
  function unpark() {
    var key = cur.folder + '\n' + cur.video, k = parked[key]; if (!k) return false;
    delete parked[key];
    if (cur.missing) { if (k.p.url) URL.revokeObjectURL(k.p.url); return false; }
    pending = k.p; pending.gen = gen; pending.playing = false;
    var form = $('.rv-write'), input = form.querySelector('.rv-input');
    form.querySelector('.rv-shot').src = pending.url; form.querySelector('.rv-at').textContent = span({t: pending.t, end_t: pending.end});
    input.value = k.text; form.classList.remove('hidden');
    var v = $('.rv-video'), go = function () { if (pending === k.p) v.currentTime = pending.t; };
    if (v.readyState >= 1) go(); else v.addEventListener('loadedmetadata', go, {once: true});
    drawBoxLine(); state(); input.focus();
    return true;
  }
  function hideOld() { var o = box && $('.rv-oldview'); if (o) o.classList.add('hidden'); }
  function drop() { var p = pending; dropShot(); state(); if (p && p.playing) $('.rv-video').play().catch(function () {}); else $('.rv-mark').focus(); }
  async function keep() {
    var input = $('.rv-input'), text = input.value.trim();
    if (!pending || busy) return;
    if (!text) { input.focus(); return; }
    var p = pending;
    if (p.gen !== gen || !cur || p.video !== cur.video || p.folder !== cur.folder) { dropShot(); state(); return; }   // 取帧以后换过视频：这一帧不记到别的视频上
    busy = true; state();
    try {
      // 记到取帧时的那个视频、那一版上，并说明这一帧从哪个视频来（主进程核对）
      var args = {folder: p.folder, rel: p.video, t: p.t, text: text, jpeg: p.jpeg, seen: p.version, from: p.video};
      if (p.end != null) args.end_t = p.end;   // 一段：终点在起点之后；单点就不带这一项
      if (p.box) { args.box = p.box.slice(); args.size = p.size.slice(); args.jpeg = await outlined(p); }   // 框了一处：带上框，存下的帧图上画出框
      var r = await api.review('save', args);
      if (p.gen !== gen || !cur || cur.video !== p.video) { if (pending === p) dropShot(); return; }   // 存的工夫换了视频：存好了，但别画到现在这一页上
      take(r); dropShot(); if (p.end != null) clearRange(); say(r.changed ? '这个视频刚被换成了新的一版，这一条记在你正在看的那一版上。点「回到对话」再点开它就是新的一版。' : '');
      draw(r.id);
      if (p.playing) $('.rv-video').play().catch(function () {}); else $('.rv-mark').focus();
    } catch (e) { if (p.gen === gen) say(e); } finally { busy = false; if (cur) state(); }
  }
  // 主进程回来的条目和帧图占用
  function take(r) { cur.notes = r.notes; cur.frameBytes = r.frameBytes; cur.looseFrames = r.looseFrames; cur.looseBytes = r.looseBytes; }
  function act(op, o) { var at = cur; return api.review(op, Object.assign({folder: at.folder, rel: at.video}, o)).then(function (r) { if (cur === at) { take(r); draw(); } return r; }); }

  function jump(n) {
    var v = $('.rv-video'), old = $('.rv-oldview');
    if (n.old) {
      v.pause(); var im = old.querySelector('img'); if (n.frame) im.src = mediaUrl(n.frame); else im.removeAttribute('src'); im.classList.toggle('hidden', !n.frame);
      old.querySelector('.rv-oldnote').textContent = (n.frame ? (cur.missing ? '这是这个视频在 ' : '这是旧的那一版在 ') + fmt(n.t) + ' 的画面。' : fmt(n.t) + ' 那一帧的图已经不在项目里了，只留着时间和那句话。')
        + (cur.missing ? '视频已经不在项目里了。' : '视频后来换过，旧版本身已经不在了。');
      if (!pending) drawBox(null); old.classList.remove('hidden'); return;
    }
    hideOld(); v.pause(); v.currentTime = n.t; v.focus();
    // 记的时候框过：跳回去时把框也摆出来，一放就收；没框的条目把上一条的框收起
    if (!pending) drawBox(goodBox(n) && n.size[0] === v.videoWidth && n.size[1] === v.videoHeight ? n.box : null);
  }
  function row(n) {
    var again = !!(n.sent && n.edited_at);   // 发出去以后又改了字：还没发出去，不写「已发」
    var li = el('div', 'rv-item' + (n.old ? ' rv-old' : '') + (n.sent && !again ? ' rv-sent' : '')); li.setAttribute('role', 'listitem'); li.dataset.id = n.id;
    var go = button('rv-go', null, function () { jump(n); }, n.old ? '看那一刻的画面' : '跳回这一刻');
    var img = n.frame ? el('img', 'rv-thumb') : el('span', 'rv-thumb rv-thumb-none'); if (n.frame) { img.alt = ''; img.loading = 'lazy'; img.src = mediaUrl(n.frame); }
    var words = el('span', 'rv-words'); words.append(el('span', 'rv-t' + (ranged(n) ? ' rv-t-range' : ''), span(n)), el('span', 'rv-text', n.text));
    if (!n.frame) words.append(el('span', 'rv-tag rv-noframe', '图找不到了'));
    if (n.sent) words.append(el('span', 'rv-tag', again ? '改过，还没发' : n.unconfirmed ? '发了，当时没确认收到' : '已发'));
    go.append(img, words); li.append(go);
    if (editing === n.id) {
      var f = el('form', 'rv-edit'), inp = el('input', 'rv-input'); inp.type = 'text'; inp.maxLength = 2000; inp.value = n.text; inp.setAttribute('aria-label', '改这一条');
      f.dataset.id = n.id; var kept = typing && typing.id === n.id ? typing : null; if (kept) inp.value = kept.text;
      var sv = el('button', 'btn accent sm', '改好了'); sv.type = 'submit';
      var stop = function () { editing = null; draw(); };
      inp.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !composing(e)) { e.preventDefault(); stop(); } });
      f.onsubmit = function (e) { e.preventDefault(); var t = inp.value.trim(); if (!t) { inp.focus(); return; }
        act('edit', {id: n.id, text: t}).then(function () { editing = null; say(''); draw(); }, say); };
      // 重画时（删的那条 10 秒后真删了、发出去的回执回来了、视频放不了）接着用打了一半的字和光标，不换回原来的话、不全选
      f.append(inp, sv, button('btn sm', '不改了', stop)); li.append(f);
      if (!kept) setTimeout(function () { inp.focus(); inp.select(); }, 0); else if (kept.focused) { inp.focus(); try { inp.setSelectionRange(kept.s, kept.e); } catch (e) {} }
    } else {
      var tools = el('span', 'rv-tools');
      tools.append(button('rv-tool', '改', function () { editing = n.id; draw(); }, '改这一条写的话'), button('rv-tool', '删', function () { remove(n); }, '删掉这一条（马上可以撤销）'));
      li.append(tools);
    }
    return li;
  }
  // 删：先从列表里拿掉，留一行「撤销」；离开这一页、删下一条或者过 10 秒才真的删。
  function remove(n) { commitUndo(); undo = {note: n, timer: setTimeout(commitUndo, 10000)}; draw(); }
  function commitUndo() {
    var u = undo; if (!u) return Promise.resolve(); undo = null; clearTimeout(u.timer);
    var at = cur;
    return act('remove', {ids: [u.note.id]}).catch(function (e) { if (cur === at) { say(e); draw(); } });
  }
  function tidy() { act('tidy', {}).catch(say); }
  // 要发的：没发过的，和发出去以后又改过字的（edited_at）。改过的那条不用勾什么也算要发的，
  // 标已发时带上 changed_only，主进程 review.sent 才会把它重新标成已发
  function unsent() {
    return cur ? ordered(cur.notes).filter(function (n) { return (!n.sent || !!n.edited_at) && !(undo && undo.note.id === n.id); }) : [];
  }
  function draw(flashId) {
    if (!cur) return;
    var list = $('.rv-list'), was = list.querySelector('.rv-edit'), wi = was && was.querySelector('.rv-input');
    typing = wi && editing != null && was.dataset.id === String(editing) ? {id: editing, text: wi.value, s: wi.selectionStart, e: wi.selectionEnd, focused: document.activeElement === wi} : null;
    list.replaceChildren();
    var shown = ordered(cur.notes).filter(function (n) { return !(undo && undo.note.id === n.id); });
    var fresh = shown.filter(function (n) { return !n.old; }), olds = shown.filter(function (n) { return n.old; });
    if (undo) {
      var u = el('div', 'rv-undo'); u.setAttribute('role', 'status');
      u.append(el('span', null, '删掉了「' + undo.note.text.slice(0, 24) + (undo.note.text.length > 24 ? '…' : '') + '」'), button('btn sm', '撤销', function () { clearTimeout(undo.timer); undo = null; draw(); }));
      list.append(u);
    }
    if (!shown.length && !undo) list.append(el('div', 'rv-empty', cur.missing ? '这个视频已经不在了，在它上面记的条目也都删了。' : cur.cant ? '这个视频放不了，在软件里记不了条目。' : '还没有条目。'));
    fresh.forEach(function (n) { list.append(row(n)); });
    if (olds.length) {
      list.append(el('div', 'rv-group', cur.missing ? '这个视频已经不在了，留着时间、那句话和那一帧的图' : '旧的那一版上记的（视频后来换过，留着时间、那句话和那一帧的图）'));
      olds.forEach(function (n) { list.append(row(n)); });
    }
    $('.rv-count').textContent = shown.length ? shown.length + ' 条' : '';
    if (flashId) { var f = list.querySelector('[data-id="' + flashId + '"]'); if (f) { f.classList.add('flash'); f.scrollIntoView({block: 'nearest'}); setTimeout(function () { f.classList.remove('flash'); }, 1400); } }
    var o = $('.rv-others'); o.replaceChildren();
    if ((cur.others || []).length) {
      o.append(el('div', 'side-h', '别的视频上记的'));
      cur.others.forEach(function (x) {
        var b = button('rv-other', null, function () { switchTo(x.video); }, x.exists ? '换到这个视频' : '视频已经不在了，点开看记过的条目和当时的帧图');
        b.append(el('span', 'rv-other-n', x.video), el('span', 'rv-other-c', (x.count ? x.count + ' 条' : '只剩 ' + x.loose + ' 张图') + (x.exists ? '' : '，视频不在了'))); o.append(b);
      });
    }
    state();
  }
  function state() {
    if (!cur) return;
    var v = $('.rv-video'), all = unsent(), go = fit(cur.video, all, cur.missing, changedOnly), stuck = !!cur.cant || !!cur.missing;
    $('.rv-mark').disabled = stuck || v.readyState < 1 || busy || !!pending;
    $('.rv-rstart').disabled = $('.rv-rend').disabled = $('.rv-cmpbtn').disabled = stuck;
    if (stuck && cmp.on) closeCmp();
    $('.rv-mention').disabled = $('.rv-external').disabled = !!cur.missing;
    var sb = $('.rv-send-btn'); sb.disabled = !all.length || busy || !!pending;
    var viola = violaName();   // 项目里Viola叫什么就写什么（总导演的项目不写「Viola」）
    sb.textContent = !all.length ? '没有要发的' : go.length < all.length ? '先发前 ' + go.length + ' 条给' + viola : '把 ' + all.length + ' 条发给' + viola;
    $('.rv-only').title = '勾上以后，' + viola + '只重看你记下的这几处，别的地方不用再看';
    $('.rv-send-note').textContent = !all.length ? '' : go.length < all.length ? '一共 ' + all.length + ' 条，一段话装不下。这次先发前 ' + go.length + ' 条，剩下的再按一次。' : '';
    var cant = $('.rv-cant'); cant.classList.toggle('hidden', !stuck);
    cant.textContent = cur.missing ? '这个视频已经不在项目里了（改名、挪走或删掉了）。' + (cur.notes.length ? '记过的条目和当时的帧图还在：能看、能删、能发。' : '')
      : cur.cant ? '这个视频在软件里放不了（多半是格式不支持）。点上面的「用其他程序打开」看；记过的条目照样能看、能发。' : '';
    v.classList.toggle('hidden', stuck);
    // 帧图存在项目里，只增不减。存在哪、占多大平时不说；删掉的条目留下的图能清（以前发出去的话里就打不开它们了），这一行要用户动手，留着
    var t = $('.rv-tidy'); t.classList.toggle('hidden', !cur.looseFrames);
    t.textContent = cur.looseFrames ? '清掉删掉的条目留下的 ' + cur.looseFrames + ' 张图（' + size(cur.looseBytes) + '）' : '';
    t.title = '这些图对应的条目已经删了；以前发出去的话里如果指着它们，清掉以后就打不开了';
  }

  async function sendAll() {
    if (!unsent().length || busy) return;
    busy = true; state(); var at = cur, where = {folder: cur.folder, rel: cur.video};   // 发件开始时记下是哪个项目的哪个视频
    try {
      await commitUndo();
      await act('open', {});   // 拼话之前重读一遍：帧图在不在由主进程现查，不用页面打开时记的
      if (cur !== at) return;
      var flag = changedOnly, list = fit(at.video, unsent(), at.missing, flag); if (!list.length) return;
      var again = list.some(function (n) { return !!(n.sent && n.edited_at); });   // 里面有发过又改了字的：主进程要带着 changed_only 才重新标它
      var r = await opt.send(message(at.video, list, at.missing, flag), {changed_only: flag});   // 第二个参数是「只重看这几处」的旗子，写字的人不用管它
      // 回执按发出去那一刻的样子标（字、改字时间）：发送的工夫又改过的那条，主进程不标它，下次还能发
      // 回执写回发件时的那个视频，不看现在页面上开的是哪个：发的工夫换到别的视频，回执也不会落到它上面
      if (r && r.ok) {
        var done = await api.review('sent', {folder: where.folder, rel: where.rel, ids: list.map(function (n) { return {id: n.id, text: n.text, edited_at: n.edited_at || null}; }), unconfirmed: !!r.unconfirmed, changed_only: flag || again});
        if (cur === at && cur.folder === where.folder && cur.video === where.rel) { take(done); draw(); }
      }
      else if (r && r.why && cur === at) say(r.why);
    } catch (e) { if (cur === at) say(e); } finally { busy = false; if (cur) state(); }   // 发的工夫换到别的视频：现在这一页的发送按钮也恢复，不留灰着的
  }
  // 从「别的视频上记的」换过去：记一条的框里写了字还没记下，先不换，免得那几个字丢了
  function switchTo(rel) {
    if (pending && $('.rv-input').value.trim()) { say('刚才那一条还没记下：先按「记下」或「不记了」，再换别的视频。'); $('.rv-input').focus(); return; }
    open(cur.folder, rel).catch(say);
  }

  async function open(folder, rel) {
    if (!api || !folder || !rel) return false;
    var mine = ++openSeq;
    await commitUndo();
    var r;
    try { r = await api.review('open', {folder: folder, rel: rel}); }
    catch (e) { if (mine !== openSeq) return false; throw e; }   // 过期的那次打开没成：不把它的错说在新打开的视频上
    // 等回来的工夫又点开了别的、或者换了项目（forget）：这一次的结果作废，不把看片页切回旧的
    if (mine !== openSeq) return false;
    // 还是同一个视频、文件没换过：接着刚才停的地方，只把条目重读一遍
    if (cur && cur.folder === folder && cur.video === r.video && !r.missing && cur.version && cur.version.size === r.version.size && cur.version.mtime === r.version.mtime) {
      take(r); cur.others = r.others; hideOld(); draw(); opt.show(); return true;
    }
    leave(); if (!park()) dropShot(); editing = null; say(''); closeCmp(); clearRange(); gen++; onlyOff();
    cur = {folder: folder, video: r.video, name: r.name, version: r.version, missing: !!r.missing, others: r.others, cant: false}; take(r);
    $('.rv-name').textContent = r.name; $('.rv-path').textContent = r.video.indexOf('/') >= 0 ? r.video.slice(0, r.video.lastIndexOf('/')) : '';
    hideOld();
    var v = $('.rv-video'); if (r.url) { v.src = r.url; v.load(); } else { v.removeAttribute('src'); v.load(); }
    draw(); now(); opt.show(); if (!unpark()) (r.missing ? $('.rv-back') : $('.rv-mark')).focus();
    return true;
  }
  // 离开看片页：视频停下；删了还没真删的那条照删。
  function leave() { var v = box && $('.rv-video'); if (v && !v.paused) v.pause(); var b = box && $('.rv-video-b'); if (b && !b.paused) b.pause(); commitUndo(); }
  // 换了项目：这一页的东西作废，下次点开重新读
  function forget(folder) { openSeq++; if (cur && cur.folder !== folder) { leave(); if (!park()) dropShot(); closeCmp(); clearRange(); gen++; cur = null; onlyOff(); hideOld(); var v = $('.rv-video'); v.removeAttribute('src'); v.load(); } }
  // 「只重看我记的这几处」只管眼前这个视频这一次发：换视频、换项目就收起
  function onlyOff() { changedOnly = false; var b = box && $('.rv-only-box'); if (b) b.checked = false; }

  function attach(o) {
    api = o.api; box = o.box; opt = o;
    dropParked(); cur = null; busy = false; pending = null; editing = null; undo = null; error = ''; range = null; changedOnly = false; gen++; cmp = {on: false, clips: [], rel: '', token: 0, split: 50, drag: false, bEnded: false};   // 重新挂一页，上一页的状态不带过来
    build();
  }
  root.ReviewUI = {attach: attach, open: open, leave: leave, forget: forget, mark: mark, fmt: fmt, stamp: stamp, span: span, ranged: ranged, exact: exact, message: message, fit: fit, ordered: ordered, LIMIT: LIMIT,
    ONLY: ONLY, boxOf: boxOf, content: content, goodBox: goodBox, boxLine: boxLine, boxing: boxing, clampSplit: clampSplit, nudge: nudge, setSplit: setSplit, setStart: setStart, setEnd: setEnd, clearRange: clearRange, openCompare: openCmp, closeCompare: closeCmp, chooseCompare: choose,
    state: function () { return cur ? {folder: cur.folder, video: cur.video, missing: !!cur.missing, notes: cur.notes.slice(), pending: pending ? Object.assign({t: pending.t, end_t: pending.end == null ? null : pending.end}, pending.box ? {box: pending.box.slice(), size: pending.size.slice()} : {}) : null, boxing: boxOn, cant: !!cur.cant, error: error, undo: !!undo,
      range: range ? {t: range.t0, end_t: range.t1} : null, changedOnly: changedOnly, compare: cmp.on ? {rel: cmp.rel, split: cmp.split, clips: cmp.clips.slice(), ended: !!cmp.bEnded} : null, toSend: unsent().map(function (n) { return n.id; })} : null; }};
})(typeof window === 'undefined' ? globalThis : window);
