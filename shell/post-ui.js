/* 后期页（项目里的二级页面）：AI 做完一件后期活（项目里的 后期/<编号>/），你在这里看修前（原片那一段）和修后（成片）、
   放大看改动的那块、一帧一帧看，看 AI 说它要改什么、后期检查查下来过没过，然后点「用这一版」或「退回原片」。
   入口：项目页上面「检查」旁边的「后期」（项目里有后期活才出现，有等你定的带黄色提示点）；对话、文件栏里点到后期活的 成片.mp4 也进这里。
   数据都走主进程 post.cjs（creator.post）：过没过只认这个窗口自己起的检查，不读 AI 也写得到的 检查.json。
   画面是两个看不见的 <video>（原片、成片）停在同一帧，画到一张 canvas 上：滑动对比、并排、只看一边、放大、标出改动处都在这一张上画。
   页面上的字一律用 textContent 写。 */
(function (root) {
  'use strict';
  var CHANGED = 24;            // 一个像素算「改过」：任一颜色通道差超过这么多（和软件检查同一个数，编码噪声远小于它）
  var MAX_ZOOM = 16;
  var POLL_MS = 4000;

  // ---- 纯函数（测试直接调） ----
  function secs(t) { return (Math.round((Number(t) || 0) * 1000) / 1000).toFixed(3); }
  function short(t) { return (Math.round((Number(t) || 0) * 100) / 100).toFixed(2); }
  var WHAT = {'去掉': '去掉东西', '换成': '换成别的', '加上': '加上东西', '颜色': '调颜色', '任意': '怎么改都行'};
  // 意图写成三句大白话：画面、声音、时长
  function words(intent) {
    var i = intent || {}, n = (i.boxes || []).length, what = WHAT[i.what] || WHAT['任意'];
    var picture = i.where === 'box' ? (n > 1 ? '只改 ' + n + ' 个虚线框里，' : '只改虚线框里，') + what
      : i.where === 'full' ? (i.what === '颜色' ? '整个画面只调颜色，东西的位置不动' : '整个画面都可能变')
      : i.where === 'none' ? '不动' : '没说';
    var s = i.sound || {}, sound = s.mode === '不变' ? '不变' : s.mode === '静音' ? '静音' : s.mode === '换成' ? '换成 ' + (s.file || '另一段声音') + (s.at ? '（从第 ' + short(s.at) + ' 秒起）' : '') : '会变';
    var tm = i.time || {}, time = tm.mode === '不变' ? '不变' : tm.mode === '变速' ? '变速 ' + tm.x + ' 倍' : '会变';
    return {picture: picture, sound: sound, time: time};
  }
  // 列表里每件活的小标签
  function tag(job) {
    if (job && job.undone && !job.undone.dropped) return {text: '还没做成', cls: 'wait'};
    if (!job || job.state === 'none') return {text: '还没成片', cls: ''};
    if (job.state === 'used') return job.lack ? {text: '用了，没做满', cls: 'wait'} : {text: '用了', cls: 'ok'};
    if (job.state === 'returned') return {text: '退回了', cls: ''};
    return {text: job.redo === 'source' ? '原片换了' : job.redo === 'spec' ? 'AI 说要改的变了，等你定' : job.redo ? '重做了，等你定' : job.lack ? '没做满，等你定' : '等你定', cls: 'wait'};
  }
  // 定过的决定为什么不算了（主进程给的 redo）：一句话
  var REDO = {output: '成片重做过，请重新选', spec: 'AI 说要改的变了，请重新选', source: '原片不在了或换过，这件后期对不上原片，要让 AI 重新做'};
  // 成片和原片能不能一帧对一帧比：尺寸一样，长短不比这件活记的短半帧以上（短了的话后面那些帧会拿片尾那一帧来比）。不行给一句原因，行给 ''
  function misfit(job, w, h, dur) {
    var r = job.range, s = job.source;
    if (s.width && s.height && w && h && (w !== s.width || h !== s.height)) return '成片的尺寸（' + w + '×' + h + '）和原片（' + s.width + '×' + s.height + '）不一样';
    if (dur > 0 && dur < r.frames * r.frame_dur - r.frame_dur / 2) return '成片只有 ' + short(dur) + ' 秒，比这件活记的 ' + short(r.frames * r.frame_dur) + ' 秒短';
    return '';
  }
  function title(job) { return job ? (job.name ? job.name : '后期 ' + job.number) : ''; }
  // 后期检查的一句话里指到的帧和地方：「第 12 帧」「(410, 190) 到 (430, 200)」。读不出就是 null，那一条照样显示，只是没有「看这一帧」。
  function refs(line) {
    var s = String(line || ''), f = /第\s*(\d{1,7})\s*帧/.exec(s), r = /\(\s*(\d{1,6})\s*,\s*(\d{1,6})\s*\)\s*到\s*\(\s*(\d{1,6})\s*,\s*(\d{1,6})\s*\)/.exec(s);
    var region = r ? [Math.min(+r[1], +r[3]), Math.min(+r[2], +r[4]), Math.max(+r[1], +r[3]), Math.max(+r[2], +r[4])] : null;
    return {frame: f ? Number(f[1]) : null, region: region};
  }
  // 后期检查的话里帧号从 0 数（plugins/post/checker.py），页面上给人看的从 1 数：画面下面那一行写 k + 1，检查的话里的「第 k 帧」也加一再摆出来；
  // 「看这一帧」跳的还是检查说的那一帧（refs 读的是原话，从 0 数）
  function shownFrames(line) { return String(line || '').replace(/第\s*(\d{1,7})\s*帧/g, function (m, k) { return '第 ' + (Number(k) + 1) + ' 帧'; }); }
  // 第 k 帧（从 0 数，和后期检查说的一样）在成片、原片里各是第几秒。取帧时跳到这一帧的正中，不落在帧和帧的交界上。
  function outTime(job, k) { return (k + 0.5) * job.range.frame_dur; }
  function srcTime(job, k) { return job.range.first + (k + 0.5) * job.range.frame_dur; }
  function frameAt(job, t, isSource) { var d = job.range.frame_dur, k = Math.floor(((isSource ? t - job.range.first : t) + 1e-6) / d); return Math.max(0, Math.min(job.range.frames - 1, k)); }
  function clamp(x, lo, hi) { return Math.max(lo, Math.min(hi, x)); }
  // 一块画布（宽 w 高 h）里放一帧画面（vw×vh）：铺得下的那个比例再乘放大倍数；中心点在画面坐标里
  function scaleOf(w, h, vw, vh, zoom) { return Math.min(w / vw, h / vh) * zoom; }
  // 中心点别跑出画面：放大以后最多挪到画面边上
  function center(cx, cy, w, h, vw, vh, zoom) {
    var s = scaleOf(w, h, vw, vh, zoom), hw = w / s / 2, hh = h / s / 2;
    return [hw >= vw / 2 ? vw / 2 : clamp(cx, hw, vw - hw), hh >= vh / 2 ? vh / 2 : clamp(cy, hh, vh - hh)];
  }
  // 画布上的一点换成画面坐标（原尺寸的像素）
  function toVideo(px, py, pane, view, vw, vh) {
    var s = scaleOf(pane.w, pane.h, vw, vh, view.zoom);
    return [view.cx + (px - pane.x - pane.w / 2) / s, view.cy + (py - pane.y - pane.h / 2) / s];
  }
  // 看某一块（region 是 x,y,宽,高）：放大到这块连周围（room 倍大小）正好铺满，最少 least 倍
  function look(region, w, h, vw, vh, least, room) {
    var rw = Math.max(8, region[2]) * (room || 3), rh = Math.max(8, region[3]) * (room || 3);
    var z = clamp(Math.min(w / rw, h / rh) / Math.min(w / vw, h / vh), least || 1, MAX_ZOOM);
    return {zoom: z, cx: region[0] + region[2] / 2, cy: region[1] + region[3] / 2};
  }
  // 几个框合成一块
  function union(boxes) {
    if (!boxes || !boxes.length) return null;
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    boxes.forEach(function (b) { x0 = Math.min(x0, b[0]); y0 = Math.min(y0, b[1]); x1 = Math.max(x1, b[0] + b[2]); y1 = Math.max(y1, b[1] + b[3]); });
    return [x0, y0, x1 - x0, y1 - y0];
  }
  // 两帧哪些像素不一样：out 里不一样的标成粉色半透明，其余透明；回不一样的个数
  var diffRGBA = [255, 0, 170, 190];
  function diffMask(a, b, out, threshold) {
    var n = 0, t = threshold == null ? CHANGED : threshold;
    for (var i = 0; i < a.length; i += 4) {
      var d = Math.max(Math.abs(a[i] - b[i]), Math.abs(a[i + 1] - b[i + 1]), Math.abs(a[i + 2] - b[i + 2]));
      if (d > t) { out[i] = diffRGBA[0]; out[i + 1] = diffRGBA[1]; out[i + 2] = diffRGBA[2]; out[i + 3] = diffRGBA[3]; n++; } else out[i + 3] = 0;
    }
    return n;
  }
  // 查的一项。带 state 的（ok 没问题、warn 提醒、none 没查、bad 没过）直接一项一行摆出来，notes 是底下哪几秒怎么了
  function cleanItem(x) {
    var it = {name: x.name.slice(0, 60), passed: x.passed === true, detail: typeof x.detail === 'string' ? x.detail.slice(0, 300) : ''};
    if (['ok', 'warn', 'none', 'bad'].indexOf(x.state) < 0) return it;
    it.state = x.state;
    it.notes = (Array.isArray(x.notes) ? x.notes : []).filter(function (n) { return n && typeof n.text === 'string'; }).slice(0, 8)
      .map(function (n) { return {text: n.text.slice(0, 200), frame: Number.isInteger(n.frame) && n.frame >= 0 ? n.frame : null}; });
    return it;
  }
  // 检查结果里能用的几样（主进程已经洗过一遍，这里再按页面要的卡一次长度）
  function cleanVerdict(v) {
    if (!v || typeof v !== 'object') return null;
    if (typeof v.error === 'string') return {error: v.error.slice(0, 400)};
    if (typeof v.passed !== 'boolean') return null;
    var lines = function (x) { return Array.isArray(x) ? x.filter(function (s) { return typeof s === 'string'; }).slice(0, 50).map(function (s) { return s.slice(0, 600); }) : []; };
    return {passed: v.passed, spec_sha256: typeof v.spec_sha256 === 'string' ? v.spec_sha256 : '', output_sha256: typeof v.output_sha256 === 'string' ? v.output_sha256 : '', problems: lines(v.problems),
      items: Array.isArray(v.items) ? v.items.filter(function (x) { return x && typeof x.name === 'string'; }).slice(0, 30).map(cleanItem) : [],
      evidence: Array.isArray(v.evidence) ? v.evidence.filter(function (e) { return e && typeof e.url === 'string' && /^creator-media:\/\/f\//.test(e.url); }).slice(0, 10).map(function (e) { return {label: typeof e.label === 'string' ? e.label.slice(0, 300) : '', url: e.url}; }) : []};
  }

  // ---- 页面 ----
  var api = null, host = null, opt = {}, entryBtn = null;
  var folder = null, jobs = [], cur = null, verdict = null, rechecked = '', confirmUse = false, confirmDrop = false, deciding = false, error = '', polling = false, gen = 0;
  var view = null, A = null, B = null, canvas = null, mask = null, maskKey = '', seekTok = 0, raf = 0;
  // 滑动对比的分界线默认放在 AI 说要改的那一块正中：一打开就看得到这块修前、修后各半；没有框的放正中
  function firstSplit(j) { var u = j && union(j.intent.boxes); return u && j.source.width ? clamp((u[0] + u[2] / 2) / j.source.width * 100, 10, 90) : 50; }
  function freshView(j) { return {mode: j && j.source_missing ? 'after' : j && !j.output_url ? 'before' : 'wipe', split: firstSplit(j), zoom: 1, cx: j ? j.source.width / 2 : 0, cy: j ? j.source.height / 2 : 0, diff: false, k: 0, mark: null, playing: false, drag: null}; }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, onclick, tip) { var b = el('button', cls, text); b.type = 'button'; if (onclick) b.onclick = onclick; if (tip) b.title = tip; return b; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ''); }
  function $(s) { return host && host.querySelector(s); }
  function onPage() { return !!host && !host.classList.contains('hidden'); }
  function vw() { return cur && cur.source.width || (B && B.videoWidth) || (A && A.videoWidth) || 1; }
  function vh() { return cur && cur.source.height || (B && B.videoHeight) || (A && A.videoHeight) || 1; }
  function sameFrames() { return !!cur && cur.intent.time.mode === '不变' && !cur.misfit; }
  function say(e) { error = e ? plain(e) : ''; var b = $('.pp-err'); if (b) { b.textContent = error; b.classList.toggle('hidden', !error); } }

  // 项目页上面的「后期」：有后期活才出现，有等你定的带黄色提示点
  function drawEntry() {
    if (!entryBtn) return;
    var waiting = jobs.some(function (j) { return j.state === 'waiting'; });
    entryBtn.classList.toggle('hidden', !jobs.length);
    var dot = entryBtn.querySelector('.ck-dot'); if (dot) dot.classList.toggle('hidden', !waiting);
    entryBtn.title = waiting ? '有后期活等你看' : '看这个项目的后期活';
  }
  function tick() {
    if (!api || polling) return;
    var f = opt.folder && opt.folder(), pg = opt.page && opt.page();
    if (!f || (pg !== 'project' && pg !== 'post')) return;
    if (typeof document !== 'undefined' && document.hidden === true) return;   // 窗口最小化或在后面看不见时不读：空闲时不白起主进程读盘
    polling = true;
    api.post('list', {folder: f}).then(function (l) {
      if (opt.folder() !== f || !Array.isArray(l)) return;
      folder = f; jobs = l; drawEntry();
      if (onPage() && cur) sync();
    }, function () { /* 读不到这一次就算了，下一次再读 */ }).then(function () { polling = false; });
  }
  // 列表回来了：这件活的成片换了（AI 重做了）就重新打开它；决定变了就重画那一块
  function sync() {
    var j = jobs.filter(function (x) { return x.id === cur.id; })[0];
    drawJobs();
    if (!j) { cur.gone = true; drawDecide(); say('这件后期活不在了。'); return; }
    if (j.output_sha256 !== cur.output_sha256 || j.spec_sha256 !== cur.spec_sha256 || j.output_url !== cur.output_url || j.source_url !== cur.source_url) { load(j.id, true).catch(say); return; }
    if (j.state !== cur.state || j.redo !== cur.redo) { cur.state = j.state; cur.redo = j.redo; cur.decision = j.decision; drawDecide(); }
  }

  async function open(f, id) {
    if (!api || !f) return false;
    folder = f; var mine = ++gen;
    var l = await api.post('list', {folder: f});
    if (mine !== gen) return false;
    jobs = Array.isArray(l) ? l : []; drawEntry();
    var pick = jobs.filter(function (j) { return j.id === id; })[0];
    if (id && !pick) return false;
    if (!pick) pick = jobs.filter(function (j) { return j.state === 'waiting'; })[0] || jobs[0];
    opt.show();
    if (!pick) { cur = null; drawEmpty(); return true; }
    try { await load(pick.id, false, mine); }
    catch (e) { if (mine !== gen) return false; drawFail(f, pick.id, e); }
    return true;
  }
  // 点到 后期/<编号>/成片.mp4：这件活真有就打开它（回 true）；不是后期活的成片回 false，照旧进看片页
  async function claim(f, rel) {
    if (!api || !f || typeof rel !== 'string' || !/^后期[\\/][^\\/]+[\\/]成片\.mp4$/.test(rel)) return false;
    var at = gen;
    var hit = null; try { hit = await api.post('claim', {folder: f, rel: rel}); } catch (e) { return false; }
    if (at !== gen || opt.folder() !== f || !hit || !hit.id) return false;
    return open(f, hit.id);
  }
  async function load(id, keep, mine) {
    var token = mine || ++gen; if (!mine) gen = token;
    var r = await api.post('open', {folder: folder, id: id});
    if (token !== gen) return;
    var same = keep && cur && cur.id === r.id;
    stop(); cur = r; confirmUse = false; confirmDrop = false; error = '';
    if (!same) view = freshView(r); else { view.mark = null; view.playing = false; if (r.source_missing) view.mode = 'after'; else if (!r.output_url) view.mode = 'before'; }
    verdict = cleanVerdict(r.verdict); rechecked = '';
    build();
    if (cur.output_sha256 && (!verdict || !verdict.error && !verdictFor(cur))) runCheck();
  }
  // 软件查一遍这一版成片（主进程起检查程序）；查的工夫成片又换了，再查一次新的
  async function runCheck() {
    var at = cur; if (!at || !at.output_sha256) return;
    verdict = {running: true}; drawVerdict(); drawDecide();
    var v; try { v = cleanVerdict(await api.post('check', {folder: folder, id: at.id})); } catch (e) { v = {error: plain(e)}; }
    if (cur !== at) return;
    if (v && v.output_sha256 && v.spec_sha256 !== at.spec_sha256) {
      verdict = {error: '制作要求变了，请重新检查。'}; drawVerdict(); drawDecide(); tick(); return;
    }
    if (v && v.output_sha256 && v.output_sha256 !== at.output_sha256 && rechecked !== at.output_sha256) { rechecked = at.output_sha256; return runCheck(); }
    verdict = v || {error: '这次没查成。'};
    drawVerdict(); drawDecide();
  }
  function verdictFor(j) { return verdict && !verdict.running && !verdict.error && verdict.output_sha256 === (j && j.output_sha256) && verdict.spec_sha256 === j.spec_sha256 ? verdict : null; }

  async function decide(state, sure) {
    // 成片没了的只能退回（选过「用」才有得退），别的都要有成片才能定
    if (!cur || deciding || (!cur.output_sha256 || cur.gone) && !(state === '退回' && cur.chose === '用')) return;
    var v = verdictFor(cur);
    if (state === '用' && !sure && !(v && v.passed)) { confirmUse = true; drawDecide(); return; }
    var at = cur, f = folder; deciding = true; confirmUse = false; say(''); drawDecide();
    try {
      var j = await api.post('decide', Object.assign({folder: f, id: at.id, state: state, seen: at.output_sha256, seen_spec: at.spec_sha256}, at.undone ? {undone: at.undone.key} : {}));
      // 回执回来时项目已经换了：这是上一个项目的，不往现在的清单里合（两个项目可能都有 001）
      if (folder !== f || (opt.folder && opt.folder() !== f)) return;
      if (cur === at && j && j.id === at.id) { cur.state = j.state; cur.redo = j.redo; cur.decision = j.decision; cur.chose = j.chose; }
      jobs = jobs.map(function (x) { return x.id === at.id && j ? Object.assign({}, x, {state: j.state, redo: j.redo, decision: j.decision}) : x; });
    } catch (e) { if (cur === at) { say(e); tick(); } }
    finally { deciding = false; if (cur) { drawDecide(); drawJobs(); } drawEntry(); }
  }

  // 没做成的遮挡，用户说不用遮了、就用上一次的：点一下再确认一次，以后导出不再提醒
  async function drop(sure) {
    if (!cur || !cur.undone || cur.undone.dropped || deciding) return;
    if (!sure) { confirmDrop = true; drawDecide(); return; }
    var at = cur, f = folder; deciding = true; confirmDrop = false; say(''); drawDecide();
    try {
      var j = await api.post('drop', {folder: f, id: at.id, seen: at.undone.key});
      if (folder !== f || (opt.folder && opt.folder() !== f)) return;
      if (cur === at && j && j.id === at.id) cur.undone = j.undone;
      jobs = jobs.map(function (x) { return x.id === at.id && j ? Object.assign({}, x, {undone: j.undone}) : x; });
    } catch (e) { if (cur === at) say(e); }
    finally { deciding = false; if (cur === at) { drawDecide(); drawJobs(); drawVerdict(); } drawEntry(); }
  }

  // ---- 画页面 ----
  function drawEmpty() {
    host.replaceChildren();
    var page = el('div', 'pp-page'), hd = el('div', 'pp-hd');
    hd.append(button('btn sm pp-back', '回到对话', function () { opt.back(); }), el('h2', 'pp-name', '后期'));
    page.append(hd, el('div', 'pp-empty', '这个项目还没有后期活。'));
    host.append(page);
  }
  // 打开这件活出错（活.json 正在被改、后台刚重启）：页面上照实说，留着「回到对话」和「再试一次」，不是整片空白
  function drawFail(f, id, e) {
    stop(); pauseFree(); cur = null; verdict = null; A = B = canvas = null;
    host.replaceChildren();
    var page = el('div', 'pp-page'), hd = el('div', 'pp-hd'), body = el('div', 'pp-empty pp-fail');
    hd.append(button('btn sm pp-back', '回到对话', function () { opt.back(); }), el('h2', 'pp-name', '后期'));
    body.setAttribute('role', 'alert');
    body.append(el('div', null, '这件后期活这次没打开：' + plain(e)), button('btn sm pp-retry', '再试一次', function () { open(f, id).catch(function (x) { if (opt.fail) opt.fail(x); }); }));
    page.append(hd, body); host.append(page);
    var back = $('.pp-back'); if (back) back.focus();
  }
  function build() {
    host.replaceChildren(); A = B = canvas = null; mask = null; maskKey = '';
    var page = el('div', 'pp-page'), hd = el('div', 'pp-hd');
    var back = button('btn sm pp-back', '回到对话', function () { opt.back(); });
    var t = el('div', 'pp-title'); t.append(el('h2', 'pp-name', title(cur)), el('span', 'pp-num', cur.name ? '后期 ' + cur.number : ''));
    hd.append(back, t, el('span', 'hd-grow'), button('btn sm pp-mention', '在输入框里提到它', function () { if (cur) opt.mention(cur.output); }, '回到对话，把这件活的成片放进输入框'), el('div', 'pp-decide'));
    var err = el('div', 'pp-err hidden'); err.setAttribute('role', 'alert');
    var body = el('div', 'pp-body' + (jobs.length > 1 ? ' with-jobs' : ''));
    if (jobs.length > 1) { var nav = el('nav', 'pp-card pp-jobs'); nav.setAttribute('aria-label', '后期活'); body.append(nav); }
    body.append(sameFrames() ? stage() : freeStage(), side());
    page.append(hd, err, body); host.append(page);
    page.addEventListener('keydown', onKey);
    drawJobs(); drawDecide(); drawVerdict(); drawIntent(); say(error);
    if (sameFrames()) { drawControls(); seekK(view.k); }
    (canvas || back).focus();   // 焦点放进这一页：左右键一帧一帧看、空格放
  }
  function drawJobs() {
    var nav = $('.pp-jobs'), body = $('.pp-body');
    if (!body) return;
    var multi = jobs.length > 1 || !!(cur && jobs.length && jobs[0].id !== cur.id);
    body.classList.toggle('with-jobs', multi);
    if (!multi) { if (nav) nav.remove(); return; }
    if (!nav) { nav = el('nav', 'pp-card pp-jobs'); nav.setAttribute('aria-label', '后期活'); body.prepend(nav); }
    nav.replaceChildren(el('div', 'pp-h', '后期活'));
    jobs.forEach(function (j) {
      // 打开另一件出错：错写在这一页上，原来那件照旧显示
      var tg = tag(j), b = button('pp-job' + (cur && j.id === cur.id ? ' sel' : ''), null, function () { if (!cur || j.id !== cur.id) load(j.id).catch(say); });
      if (cur && j.id === cur.id) b.setAttribute('aria-current', 'true');
      b.append(el('span', 'pp-job-n', (j.name && jobs.filter(function (k) { return title(k) === title(j); }).length > 1 ? j.number + ' ' : '') + title(j)), el('span', 'pp-tag ' + tg.cls, tg.text)); nav.append(b);
    });
  }
  // 右上角：用这一版、退回原片；定过的写定了什么，旁边一个改主意的按钮
  function drawDecide() {
    var box = $('.pp-decide'); if (!box || !cur) return; box.replaceChildren();
    var noOut = !cur.output_sha256 || cur.gone, checking = !!(verdict && verdict.running), v = verdictFor(cur);
    var un = cur.undone;
    if (confirmDrop && un && !un.dropped) {
      box.append(el('span', 'pp-ask', un.off === '不用遮了' ? '这几秒就这样露着，以后导出也不再提醒？' : '不再重做，就用上一次的遮罩，以后导出也不再提醒？'),
        button('btn sm accent pp-drop-sure', un.off, function () { drop(true); }), button('btn sm pp-not', '取消', function () { confirmDrop = false; drawDecide(); }));
      return;
    }
    if (un) {
      if (un.dropped) box.append(el('span', 'pp-chosen', '已选「' + un.off + '」，导出不再提醒'));
      else { box.append(el('span', 'pp-redo', un.stale ? '改过以后还没重新做成' : '这一件还没有做成')); var dr = button('btn sm pp-drop', un.off, function () { drop(); }, '点了以后，导出时不再提醒这一件'); dr.disabled = deciding; box.append(dr); }
      if (noOut) return;
    }
    if (confirmUse) {
      box.append(el('span', 'pp-ask', v ? '后期检查没通过，还是用这一版？' : '后期检查没查成，还是用这一版？'),
        button('btn sm accent pp-sure', '还是用', function () { decide('用', true); }), button('btn sm pp-not', '取消', function () { confirmUse = false; drawDecide(); }));
      return;
    }
    if (cur.state === 'used' || cur.state === 'returned') {
      var used = cur.state === 'used';
      box.append(el('span', 'pp-chosen ' + (used ? 'ok' : ''), used ? '已选用这一版' : '已退回，照原片用'),
        button('btn sm pp-change', used ? '改成退回原片' : '改成用这一版', function () { decide(used ? '退回' : '用'); }, used ? '不用这一版，剪辑照原片用' : '剪辑时这一段换成修后的样子'));
      box.querySelector('.pp-change').disabled = deciding || (!used && checking);
      return;
    }
    if (cur.redo && !noOut) box.append(el('span', 'pp-redo', REDO[cur.redo] || REDO.output));
    var no = button('btn sm pp-return', '退回原片', function () { decide('退回'); }, '不用这一版，剪辑照原片用；原片从来没被改过');
    var yes = button('btn sm accent pp-use', '用这一版', function () { decide('用'); }, checking ? '检查完才能选' : '剪辑时这一段换成修后的样子；原片不会被改');
    no.disabled = noOut && cur.chose !== '用' || deciding; yes.disabled = noOut || deciding || checking;
    box.append(no, yes);
  }
  function side() {
    var s = el('aside', 'pp-side'); s.setAttribute('aria-label', '这件活');
    var v = el('section', 'pp-card pp-verdict'); v.setAttribute('aria-label', '后期检查');
    var i = el('section', 'pp-card pp-intent'); i.setAttribute('aria-label', 'AI 说要改的');
    s.append(v, i); return s;
  }
  function drawVerdict() {
    var box = $('.pp-verdict'); if (!box || !cur) return; box.replaceChildren();
    var hd = el('div', 'pp-card-h'); hd.append(el('h3', null, '后期检查')); box.append(hd);
    if (!cur.output_sha256) { box.append(el('div', 'pp-note', 'AI 还没做出成片。')); return; }
    if (!verdict || verdict.running) { hd.append(el('span', 'pp-tag', '正在检查')); return; }
    if (verdict.error) {
      hd.append(el('span', 'pp-tag warn', '没查成'));
      box.append(el('div', 'pp-note', verdict.error), button('btn sm pp-again', '再查一次', function () { runCheck(); }));
      return;
    }
    var v = verdictFor(cur); if (!v) { hd.append(el('span', 'pp-tag', '正在检查')); return; }
    var seen = v.items.filter(function (it) { return it.state; }), rest = v.items.filter(function (it) { return !it.state && it.name !== '请你看一眼'; });
    var warned = v.passed && seen.some(function (it) { return it.state === 'warn'; });   // 只提醒：照样能用，用的时候不多问
    hd.append(el('span', 'pp-tag ' + (warned ? 'warn' : v.passed ? 'ok' : 'bad'), warned ? '通过，有提醒' : v.passed ? '通过' : '没通过'));
    if (!v.passed) {
      var ol = el('ol', 'pp-problems');
      v.problems.forEach(function (p) {
        var li = el('li'), r = refs(p); li.append(el('span', 'pp-p', shownFrames(p)));
        if (r.frame != null && sameFrames() && r.frame < cur.range.frames) li.append(button('btn sm pp-goto', '看这一帧', function () { goTo(r); }, '跳到这一帧' + (r.region ? '，放大那一带' : '')));
        ol.append(li);
      });
      box.append(ol);
    }
    v.items.forEach(function (it) { if (it.name === '请你看一眼') box.append(el('div', 'pp-note', '请你看一眼成片：' + it.detail)); });   // 软件认不准的，不收在「查了哪些」里
    if (seen.length) {
      var ul = el('ul', 'pp-seen');
      seen.forEach(function (it) {
        var li = el('li', 'pp-line'), body = el('div'), mark = el('span', 'pp-mark ' + it.state, {ok: '✓', warn: '!', none: '–', bad: '✗'}[it.state]);
        mark.setAttribute('role', 'img'); mark.setAttribute('aria-label', {ok: '没问题', warn: '提醒', none: '没查', bad: '没过'}[it.state]);
        body.append(el('b', null, it.name), el('div', 'pp-said-line', it.detail));
        it.notes.forEach(function (n) {
          var one = el('div', 'pp-said-line', n.text); body.append(one);
          if (n.frame != null && sameFrames() && n.frame < cur.range.frames) one.append(button('btn sm pp-goto', '看这一帧', function () { goTo({frame: n.frame, region: null}); }, '跳到这一帧'));
        });
        li.append(mark, body); ul.append(li);
      });
      box.append(ul);
    }
    if (rest.length) {
      var d = el('details', 'pp-items'), sm = el('summary', null, (seen.length ? '还查了哪些（' : '查了哪些（') + rest.length + ' 项）'); d.append(sm);
      rest.forEach(function (it) { var row = el('div', 'pp-item'); row.append(el('span', 'pp-mark ' + (it.passed ? 'ok' : 'bad'), it.passed ? '✓' : '✗'), el('b', null, it.name), el('span', null, it.detail)); d.append(row); });
      box.append(d);
    }
    v.evidence.forEach(function (e) {
      var fig = el('figure', 'pp-ev'), img = el('img'); img.alt = e.label || '检查的对比图'; img.src = e.url; img.tabIndex = 0;
      var big = function () { img.classList.toggle('big'); };
      img.onclick = big; img.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ' || (ev.key === 'Escape' && img.classList.contains('big'))) { ev.preventDefault(); ev.stopPropagation(); big(); } });
      fig.append(img); if (e.label) fig.append(el('figcaption', null, e.label)); box.append(fig);
    });
  }
  function drawIntent() {
    var box = $('.pp-intent'); if (!box || !cur) return; box.replaceChildren();
    var w = words(cur.intent), dl = el('dl', 'pp-said');
    [['画面', w.picture], ['声音', w.sound], ['时长', w.time]].forEach(function (x) { dl.append(el('dt', null, x[0]), el('dd', null, x[1])); });
    var hd = el('div', 'pp-card-h'); hd.append(el('h3', null, 'AI 说要改的'));
    box.append(hd, dl);
    if (cur.note) box.append(el('p', 'pp-note-ai', cur.note));
    var r = cur.range;
    box.append(el('div', 'pp-src', '原片：' + cur.source.file + '，从第 ' + short(r.first) + ' 秒起，' + r.frames + ' 帧（' + short(r.duration) + ' 秒）' + (cur.source_missing ? '。原片找不到了。' : '')));
  }

  // ---- 修前修后：画面 ----
  function video(cls, url) {
    var v = document.createElement('video'); v.className = 'pp-v ' + cls; v.crossOrigin = 'anonymous'; v.preload = 'auto'; v.muted = true; v.playsInline = true; v.tabIndex = -1;
    v.setAttribute('aria-hidden', 'true');
    v.addEventListener('error', function () { if (cur) { cur[cls === 'pp-a' ? 'cantA' : 'cantB'] = true; drawScreenNote(); } });
    if (url) { v.src = url; v.load(); }
    return v;
  }
  function stage() {
    var st = el('div', 'pp-stage'), screen = el('div', 'pp-screen');
    A = cur.source_url ? video('pp-a', cur.source_url) : null; B = cur.output_url ? video('pp-b', cur.output_url) : null;
    canvas = el('canvas', 'pp-canvas'); canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', '修前修后对比的画面'); canvas.tabIndex = 0;
    var split = el('div', 'pp-split'); split.tabIndex = 0; split.setAttribute('role', 'slider'); split.setAttribute('aria-label', '修前修后的分界线');
    split.setAttribute('aria-valuemin', '0'); split.setAttribute('aria-valuemax', '100'); split.title = '拖动，或用左右方向键：线左边是修前，右边是修后'; split.append(el('span', 'pp-grip'));
    split.addEventListener('keydown', function (e) {
      var step = e.shiftKey ? 10 : 2, p = e.key === 'ArrowLeft' || e.key === 'ArrowDown' ? view.split - step : e.key === 'ArrowRight' || e.key === 'ArrowUp' ? view.split + step : e.key === 'Home' ? 0 : e.key === 'End' ? 100 : null;
      if (p == null) return; e.preventDefault(); e.stopPropagation(); view.split = clamp(p, 0, 100); paint();
    });
    screen.append.apply(screen, [A, B].filter(Boolean).concat([canvas, split, el('span', 'pp-lab pp-lab-a'), el('span', 'pp-lab pp-lab-b'), el('div', 'pp-scr-note hidden')]));
    pointer(screen, split);
    [A, B].forEach(function (v) { if (v) v.addEventListener('loadeddata', function () { if (!view.playing) seekK(view.k); }); });
    if (B) B.addEventListener('ended', function () { stop(true); });
    // 成片的尺寸、长短对不上原片：不硬做一帧对一帧的对比，换成各放各的
    if (B) B.addEventListener('loadedmetadata', function () {
      var why = cur && B && misfit(cur, B.videoWidth, B.videoHeight, B.duration);
      if (why) { stop(); cur.misfit = why; build(); }
    });
    if (root.ResizeObserver) new root.ResizeObserver(function () { paint(); }).observe(screen);
    var bar = el('div', 'pp-bar pp-transport'), bar2 = el('div', 'pp-bar pp-viewbar');
    var scrub = el('input', 'pp-scrub'); scrub.type = 'range'; scrub.min = '0'; scrub.max = String(cur.range.frames - 1); scrub.step = '1'; scrub.value = '0'; scrub.setAttribute('aria-label', '拖到第几帧');
    scrub.oninput = function () { if (view.playing) stop(); seekK(Number(scrub.value)); };
    bar.append(button('btn sm pp-prev', '‹', function () { step(-1); }, '上一帧（←）'), button('btn sm pp-play', '放', togglePlay, '放这一段（空格）'), button('btn sm pp-next', '›', function () { step(1); }, '下一帧（→）'),
      el('span', 'pp-frame'), scrub);
    bar.querySelector('.pp-prev').setAttribute('aria-label', '上一帧'); bar.querySelector('.pp-next').setAttribute('aria-label', '下一帧');
    var seg = el('div', 'pp-seg'); seg.setAttribute('role', 'radiogroup'); seg.setAttribute('aria-label', '怎么看');
    [['before', '修前'], ['after', '修后'], ['wipe', '滑动对比'], ['side', '并排']].forEach(function (m) {
      var b = button('pp-seg-b', m[1], function () { if (view.mode !== m[0]) { view.mode = m[0]; drawControls(); paint(); } }); b.dataset.mode = m[0]; b.setAttribute('role', 'radio'); seg.append(b);
    });
    var diff = button('btn sm pp-diff', '标出改动处', function () { view.diff = !view.diff; drawControls(); refreshMask(); }, '把修前修后不一样的像素标成粉色');
    var zoom = el('div', 'pp-zoom'); zoom.setAttribute('role', 'group'); zoom.setAttribute('aria-label', '放大');
    var out = button('btn sm pp-zout', '−', function () { zoomBy(1 / 1.5); }, '缩小'), inn = button('btn sm pp-zin', '+', function () { zoomBy(1.5); }, '放大（也可以在画面上滚轮）');
    out.setAttribute('aria-label', '缩小'); inn.setAttribute('aria-label', '放大');
    zoom.append(out, el('span', 'pp-zl'), inn, button('btn sm pp-zbox', '看框里', function () { var u = union(cur.intent.boxes); if (u) { var ps = panes()[0]; setLook(look(u, ps.w, ps.h, vw(), vh(), 1, 1.6)); } }, '放大到 AI 说要改的那一块'),
      button('btn sm pp-zall', '看全图', function () { setLook({zoom: 1, cx: vw() / 2, cy: vh() / 2}); }));
    var legend = el('span', 'pp-legend hidden', '粉色是修前修后不一样的像素');
    legend.style.setProperty('--pp-mask', 'rgba(' + diffRGBA.slice(0, 3).join(',') + ',' + diffRGBA[3] / 255 + ')');
    bar2.append(seg, diff, legend, el('span', 'hd-grow'), zoom);
    st.append(screen, bar, bar2); return st;
  }
  // 时长变了（变速、任意）：修前修后没法一帧对一帧比，左右各放各的
  function freeStage() {
    var st = el('div', 'pp-stage pp-free'), row = el('div', 'pp-free-row');
    [['修前', cur.source_url, true], ['修后', cur.output_url, false]].forEach(function (x) {
      var cell = el('div', 'pp-free-cell'); cell.append(el('div', 'pp-free-l', x[0]));
      if (x[1]) { var v = document.createElement('video'); v.className = 'pp-free-v'; v.controls = true; v.preload = 'metadata'; v.src = x[1];
        if (x[2]) v.addEventListener('loadedmetadata', function () { try { v.currentTime = cur.range.first; } catch (e) { /* 跳不过去就从头放 */ } }, {once: true});
        cell.append(v); }
      else cell.append(el('div', 'pp-free-none', x[2] ? '原片找不到了。' : 'AI 还没做出成片。'));
      row.append(cell);
    });
    st.append(el('div', 'pp-note', cur.misfit ? cur.misfit + '，没法一帧对一帧比，修前修后各放各的。' : '这件活改了时长，修前修后各放各的。'), row); return st;
  }
  function cw() { return canvas ? canvas.width : 1; }
  function ch() { return canvas ? canvas.height : 1; }
  function drawControls() {
    if (!canvas) return;
    host.querySelectorAll('.pp-seg-b').forEach(function (b) {
      var m = b.dataset.mode, on = view.mode === m, ok = m === 'before' ? !!A : m === 'after' ? !!B : !!A && !!B;
      b.classList.toggle('on', on); b.setAttribute('aria-checked', String(on)); b.disabled = !ok;
    });
    var d = $('.pp-diff'); d.setAttribute('aria-pressed', String(view.diff)); d.disabled = !A || !B; d.classList.toggle('on', view.diff);
    $('.pp-legend').classList.toggle('hidden', !view.diff || d.disabled);
    $('.pp-zbox').classList.toggle('hidden', !(cur.intent.boxes || []).length);
    $('.pp-zall').classList.toggle('hidden', view.zoom <= 1.001);
    $('.pp-zl').textContent = (Math.round(view.zoom * 10) / 10) + '×';
    $('.pp-zout').disabled = view.zoom <= 1.001; $('.pp-zin').disabled = view.zoom >= MAX_ZOOM - 0.001;
    $('.pp-play').textContent = view.playing ? '停' : '放';
    $('.pp-frame').textContent = '第 ' + (view.k + 1) + ' 帧 · 共 ' + cur.range.frames + ' 帧 · 原片 ' + secs(srcTime(cur, view.k) - cur.range.frame_dur / 2) + ' 秒';
    var sc = $('.pp-scrub'); if (sc && document.activeElement !== sc) sc.value = String(view.k);
    $('.pp-prev').disabled = view.k <= 0; $('.pp-next').disabled = view.k >= cur.range.frames - 1;
    drawScreenNote();
  }
  function drawScreenNote() {
    var n = $('.pp-scr-note'); if (!n || !cur) return;
    var t = cur.cantA && cur.cantB ? '原片和成片在软件里都放不了。' : cur.cantB ? '成片在软件里放不了。' : cur.cantA ? '原片在软件里放不了。' : cur.source_missing ? '原片找不到了（改名、挪走或删掉了），只能看修后。' : !cur.output_url ? '还没有成片，这里先放原片这一段。' : '';
    n.textContent = t; n.classList.toggle('hidden', !t);
  }
  // 两块画面在画布上的位置：并排时左右各一半，别的时候整块
  function panes() {
    var w = cw(), h = ch();
    if (view.mode === 'side') { var g = Math.round(w * 0.006); return [{v: A, x: 0, y: 0, w: w / 2 - g, h: h, lab: 'a'}, {v: B, x: w / 2 + g, y: 0, w: w / 2 - g, h: h, lab: 'b'}]; }
    if (view.mode === 'before') return [{v: A, x: 0, y: 0, w: w, h: h, lab: 'a'}];
    if (view.mode === 'after') return [{v: B, x: 0, y: 0, w: w, h: h, lab: 'b'}];
    return [{v: A, x: 0, y: 0, w: w, h: h, lab: 'a'}, {v: B, x: 0, y: 0, w: w, h: h, lab: 'b', clip: view.split / 100}];
  }
  function paint() {
    if (!canvas || !cur) return;
    var r = canvas.getBoundingClientRect ? canvas.getBoundingClientRect() : {width: 0, height: 0}, dpr = root.devicePixelRatio || 1;
    var w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    var g = canvas.getContext && canvas.getContext('2d'); if (!g) return;
    var p0 = panes()[0], c = center(view.cx, view.cy, p0.w, p0.h, vw(), vh(), view.zoom); view.cx = c[0]; view.cy = c[1];
    g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = '#000'; g.fillRect(0, 0, w, h);
    panes().forEach(function (p) {
      var s = scaleOf(p.w, p.h, vw(), vh(), view.zoom);
      g.save(); g.beginPath();
      if (p.clip != null) g.rect(p.x + p.w * p.clip, p.y, p.w * (1 - p.clip), p.h); else g.rect(p.x, p.y, p.w, p.h);
      g.clip(); g.translate(p.x + p.w / 2, p.y + p.h / 2); g.scale(s, s); g.translate(-view.cx, -view.cy);
      g.imageSmoothingEnabled = s < 2;   // 放大到 2 倍以上按像素画，残留的那几个点看得清
      if (p.v && p.v.readyState >= 2) { try { g.drawImage(p.v, 0, 0, vw(), vh()); } catch (e) { /* 还没解出这一帧：下一次再画 */ } }
      if (view.diff && mask && p.lab === 'b') g.drawImage(mask, 0, 0, vw(), vh());
      var lw = 1.5 * dpr / s;
      // AI 说要改的框：画在框外面一圈（框里的像素不挡），深浅两层，亮底暗底都看得见
      (cur.intent.boxes || []).forEach(function (b) {
        g.setLineDash([]); g.lineWidth = 2 * lw; g.strokeStyle = 'rgba(0,0,0,.55)'; g.strokeRect(b[0] - lw, b[1] - lw, b[2] + 2 * lw, b[3] + 2 * lw);
        g.setLineDash([6 * dpr / s, 4 * dpr / s]); g.lineWidth = lw; g.strokeStyle = 'rgba(255,255,255,.95)'; g.strokeRect(b[0] - lw, b[1] - lw, b[2] + 2 * lw, b[3] + 2 * lw);
      });
      if (view.mark) { var m = view.mark; g.setLineDash([]); g.lineWidth = 2 * lw; g.strokeStyle = '#ff3b30'; g.strokeRect(m[0] - 2 * lw, m[1] - 2 * lw, m[2] - m[0] + 4 * lw, m[3] - m[1] + 4 * lw); }
      g.restore();
    });
    // 标签、分界线跟着模式摆
    var la = $('.pp-lab-a'), lb = $('.pp-lab-b'), sp = $('.pp-split'); if (!la || !lb || !sp) return;
    la.textContent = '修前'; lb.textContent = '修后';
    la.classList.toggle('hidden', view.mode === 'after'); lb.classList.toggle('hidden', view.mode === 'before');
    lb.classList.toggle('right', view.mode === 'wipe'); lb.style.left = view.mode === 'side' ? 'calc(50% + 10px)' : '';
    sp.classList.toggle('hidden', view.mode !== 'wipe'); sp.style.left = view.split + '%';
    sp.setAttribute('aria-valuenow', String(Math.round(view.split))); sp.setAttribute('aria-valuetext', '修前 ' + Math.round(view.split) + '%，修后 ' + Math.round(100 - view.split) + '%');
  }
  // 标出改动处：按原尺寸比这一帧的修前修后（太大的画面先缩到长边 2048 再比）
  function refreshMask() {
    if (!view.diff || !A || !B || view.playing || A.readyState < 2 || B.readyState < 2) { paint(); return; }
    var key = view.k + '|' + cur.output_sha256; if (key === maskKey && mask) { paint(); return; }
    var k = Math.min(1, 2048 / Math.max(vw(), vh())), w = Math.max(1, Math.round(vw() * k)), h = Math.max(1, Math.round(vh() * k));
    var ca = document.createElement('canvas'), cb = document.createElement('canvas'); ca.width = cb.width = w; ca.height = cb.height = h;
    try {
      var ga = ca.getContext('2d', {willReadFrequently: true}), gb = cb.getContext('2d', {willReadFrequently: true});
      ga.drawImage(A, 0, 0, w, h); gb.drawImage(B, 0, 0, w, h);
      var da = ga.getImageData(0, 0, w, h), db = gb.getImageData(0, 0, w, h), out = ga.createImageData(w, h);
      diffMask(da.data, db.data, out.data); ga.putImageData(out, 0, 0); mask = ca; maskKey = key;
    } catch (e) { mask = null; maskKey = ''; }
    paint();
  }
  // 跳到第 k 帧：两个视频都跳好了再画（等「跳好了」，不靠等时间）；跳好了给 true，等了 3 秒还没跳好、跳不了给 false
  function seekOne(v, t) {
    return new Promise(function (ok) {
      if (!v) return ok(true);
      var done = false, fin = function (good) { if (!done) { done = true; clearTimeout(timer); v.removeEventListener('seeked', yes); ok(good); } }, yes = function () { fin(true); };
      var timer = setTimeout(function () { fin(false); }, 3000); v.addEventListener('seeked', yes);
      try { v.currentTime = t; } catch (e) { fin(false); }
    });
  }
  async function seekK(k) {
    if (!cur || !canvas) return;
    k = clamp(Math.round(k), 0, cur.range.frames - 1); view.k = k; drawControls();
    var mine = ++seekTok, at = cur;
    var got = await Promise.all([seekOne(A, srcTime(at, k)), seekOne(B, outTime(at, k))]);
    if (mine !== seekTok || cur !== at) return;
    // 有一边没跳到这一帧：不拿停在别处的那一帧去标粉色
    if (!got[0] || !got[1]) { mask = null; maskKey = ''; paint(); return; }
    mask = view.diff ? mask : null; refreshMask();
  }
  function step(d) { if (view.playing) stop(); seekK(view.k + d); }
  function goTo(r) {
    if (view.playing) stop();
    // 改成并排：修前修后各一半、都对着那一处（滑动对比的分界线会正好挡在放大的那一处上）
    if (A && B && !cur.cantA && !cur.cantB) view.mode = 'side'; else if (view.mode === 'before') view.mode = 'wipe';
    var ps = panes()[0];
    if (r.region) { view.mark = r.region; setLook(look([r.region[0], r.region[1], r.region[2] - r.region[0], r.region[3] - r.region[1]], ps.w, ps.h, vw(), vh(), 2), true); }
    else view.mark = null;
    seekK(r.frame); drawControls();
  }
  function setLook(l, quiet) { view.zoom = clamp(l.zoom, 1, MAX_ZOOM); view.cx = l.cx; view.cy = l.cy; if (!quiet) { drawControls(); paint(); } }
  function paneAt(px) { var ps = panes(); return view.mode === 'side' && px != null && px < cw() / 2 ? ps[0] : ps[ps.length - 1]; }
  // 放大缩小；滚轮时手指下面那一点不动
  function zoomBy(f, px, py) {
    var z = clamp(view.zoom * f, 1, MAX_ZOOM); if (z === view.zoom) return;
    if (px != null) {
      var pane = paneAt(px), at = toVideo(px, py, pane, view, vw(), vh()), s1 = scaleOf(pane.w, pane.h, vw(), vh(), z);
      view.cx = at[0] - (px - pane.x - pane.w / 2) / s1; view.cy = at[1] - (py - pane.y - pane.h / 2) / s1;
    }
    view.zoom = z; drawControls(); paint();
  }
  // 画面上的手势：拖分界线；放大了以后拖画面挪；没放大时在滑动对比里按哪儿线就到哪儿；滚轮放大缩小
  function pointer(screen, split) {
    var dpr = function () { return root.devicePixelRatio || 1; };
    var local = function (e) { var r = canvas.getBoundingClientRect(); return [(e.clientX - r.left) * dpr(), (e.clientY - r.top) * dpr(), r]; };
    screen.addEventListener('pointerdown', function (e) {
      if (e.button > 0) return;
      var onSplit = e.target === split || (split.contains && split.contains(e.target)), p = local(e);
      if (view.mode === 'wipe' && (onSplit || view.zoom <= 1.001)) { view.drag = {kind: 'split'}; view.split = clamp((e.clientX - p[2].left) / p[2].width * 100, 0, 100); paint(); split.focus(); }
      else if (view.zoom > 1.001) view.drag = {kind: 'pan', x: p[0], y: p[1], cx: view.cx, cy: view.cy};
      else return;
      try { screen.setPointerCapture(e.pointerId); } catch (x) { /* 抓不住指针也照样能拖 */ }
      if (e.preventDefault) e.preventDefault();
    });
    screen.addEventListener('pointermove', function (e) {
      var d = view.drag; if (!d) return; var p = local(e);
      if (d.kind === 'split') view.split = clamp((e.clientX - p[2].left) / p[2].width * 100, 0, 100);
      else { var pane = panes()[panes().length - 1], s = scaleOf(pane.w, pane.h, vw(), vh(), view.zoom); view.cx = d.cx - (p[0] - d.x) / s; view.cy = d.cy - (p[1] - d.y) / s; }
      paint();
    });
    var end = function (e) { if (!view.drag) return; view.drag = null; try { screen.releasePointerCapture(e.pointerId); } catch (x) { /* 没抓住就没得放 */ } };
    screen.addEventListener('pointerup', end); screen.addEventListener('pointercancel', end);
    screen.addEventListener('wheel', function (e) { if (!cur) return; e.preventDefault(); var p = local(e);
      if (root.CreatorMac) return zoomBy(Math.min(1.25, Math.max(.8, Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .002)))), p[0], p[1]);   // 苹果触控板一滑来几十下小的，照滑了多少放，不一下一格
      zoomBy(e.deltaY < 0 ? 1.25 : 1 / 1.25, p[0], p[1]); }, {passive: false});
  }
  // 放这一段：成片出声，原片静音跟着；放完停在最后一帧，两边对齐到同一帧
  function togglePlay() { if (view.playing) stop(); else play(); }
  function play() {
    var lead = B || A, other = lead === B ? A : null; if (!lead || !cur) return;
    if (view.k >= cur.range.frames - 1) { view.k = 0; }
    view.playing = true; mask = null; drawControls();
    lead.currentTime = lead === B ? outTime(cur, view.k) : srcTime(cur, view.k);
    lead.muted = false; var p = lead.play(); if (p && p.catch) p.catch(function () { stop(); });
    if (other) { other.muted = true; other.currentTime = srcTime(cur, view.k); var q = other.play(); if (q && q.catch) q.catch(function () {}); }
    var endT = lead === B ? cur.range.frames * cur.range.frame_dur : cur.range.first + cur.range.frames * cur.range.frame_dur;
    var loop = function () {
      if (!view.playing || !cur) return;
      var t = lead.currentTime;
      if (t >= endT - 1e-3 || lead.ended) { stop(true); return; }
      if (other) { var want = cur.range.first + t; if (Math.abs(other.currentTime - want) > 0.08) other.currentTime = want; }
      view.k = frameAt(cur, t, lead === A); var f = $('.pp-frame'); if (f) drawControls();
      paint(); raf = root.requestAnimationFrame(loop);
    };
    raf = root.requestAnimationFrame(loop);
  }
  function stop(atEnd) {
    if (raf && root.cancelAnimationFrame) root.cancelAnimationFrame(raf); raf = 0;
    var was = view && view.playing; if (view) view.playing = false;
    [A, B].forEach(function (v) { if (v && !v.paused) v.pause(); if (v) v.muted = true; });
    if (was && cur && canvas) { var lead = B || A; seekK(atEnd ? cur.range.frames - 1 : frameAt(cur, lead.currentTime, lead === A)); }
  }
  // 快捷键：左右一帧，空格放或停；在打字的框、拖分界线、拖帧数条时不管
  function onKey(e) {
    var t = e.target, tg = t && t.tagName;
    if (tg === 'INPUT' || tg === 'TEXTAREA' || tg === 'SELECT' || (t && t.isContentEditable) || !sameFrames() || !canvas) return;
    if (t && t.classList && t.classList.contains('pp-split')) return;
    if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
    else if (e.key === ' ' && tg !== 'BUTTON') { e.preventDefault(); togglePlay(); }
    else if (e.key === 'Escape') { var big = host.querySelector('.pp-ev img.big'); if (big) { e.preventDefault(); big.classList.remove('big'); } }
  }

  // 改了时长的活是「各放各的」两个带控制条的播放器，不在 A、B 里：离开这一页时一起停，不在对话页后面一直出声
  function pauseFree() { if (host) Array.prototype.forEach.call(host.querySelectorAll('.pp-free-v'), function (v) { if (!v.paused) v.pause(); }); }
  function leave() { stop(); pauseFree(); }
  // 换了项目：这一页的东西作废，入口按新项目重算
  function forget(f) { gen++; stop(); pauseFree(); cur = null; verdict = null; jobs = []; folder = f || null; A = B = canvas = null; if (host) host.replaceChildren(); drawEntry(); tick(); }
  function attach(o) {
    if (view) stop();   // 重新挂一页：上一页的状态不带过来
    gen++; seekTok++; cur = null; verdict = null; jobs = []; folder = null; A = B = canvas = null; confirmUse = deciding = polling = false; error = '';
    api = o.api; host = o.host; opt = o; entryBtn = o.entry || null;
    if (entryBtn) entryBtn.onclick = function () { var f = opt.folder(); if (f) open(f).catch(function (e) { opt.fail(e); }); };
    if (o.poll !== false) { if (root.CreatorBeat) root.CreatorBeat.every(POLL_MS, tick); else root.setInterval(tick, POLL_MS); }   // 一秒以上的定时活走同一个心跳（beat.js）
    tick();
  }
  root.PostUI = {attach: attach, open: open, claim: claim, leave: leave, forget: forget, tick: tick, words: words, tag: tag, misfit: misfit, title: title, refs: refs, shownFrames: shownFrames, outTime: outTime, srcTime: srcTime, frameAt: frameAt,
    scaleOf: scaleOf, center: center, toVideo: toVideo, look: look, union: union, diffMask: diffMask, cleanVerdict: cleanVerdict, CHANGED: CHANGED,
    step: step, seek: seekK, setMode: function (m) { view.mode = m; drawControls(); paint(); }, zoom: function (l) { setLook(l); }, goTo: goTo, decide: decide, play: play, stop: stop,
    state: function () { return cur ? {id: cur.id, state: cur.state, redo: !!cur.redo, verdict: verdict ? (verdict.running ? 'running' : verdict.error ? 'error' : verdict.passed ? 'passed' : 'failed') : null,
      view: view ? {mode: view.mode, zoom: view.zoom, k: view.k, diff: view.diff, split: view.split, playing: view.playing, mark: view.mark} : null, confirm: confirmUse, error: error, jobs: jobs.map(function (j) { return j.id; })} : {jobs: jobs.map(function (j) { return j.id; })}; }};
})(typeof window === 'undefined' ? globalThis : window);
