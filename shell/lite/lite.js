// 新界面：照原型做成软件里真能用的一页。
// 对话、提议卡、进度、交接、提问、成片、记下了什么、右边的团队工牌，全部来自后台的真数据：snapshot（对话层、成员状态、等你回答的问题）、
// 记忆卡（userProfile cards）、后期、发布确认。字只从 界面文字.js（window.LITE_TEXT）按键取，页面里不另写字。
'use strict';
(function () {
  var C = window.creator, L = C && C.lite, TX = window.LITE_TEXT || {};
  var booted = false;
  function crash(why) { (window.__liteErrors = window.__liteErrors || []).push(String(why)); if (!booted) { try { L.fail(String(why)); } catch (e) {} } else show(String(why)); }
  window.addEventListener('error', function (e) { crash(e.message || 'error'); });
  window.addEventListener('unhandledrejection', function (e) { crash(e.reason && e.reason.message || e.reason || 'rejection'); });

  function t(k, v) { var s = Object.prototype.hasOwnProperty.call(TX, k) ? TX[k] : k; return String(s).replace(/\{(\w+)\}/g, function (_, n) { return v && v[n] != null ? v[n] : ''; }); }
  function $(id) { return document.getElementById(id); }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); }
  function why(e) { return String(e && e.message || e || t('lite.fail')); }
  function show(text, ok) { $('err').textContent = text || ''; $('err').classList.toggle('ok', !!ok); if (text) { clearTimeout(show.t); show.t = setTimeout(function () { $('err').textContent = ''; }, 8000); } }
  function clip(s, n) { var a = Array.from(String(s || '').replace(/\s+/g, ' ').trim()); return a.length > n ? a.slice(0, n).join('') + '…' : a.join(''); }
  // 成员之间交代的原话（「请直接听 加进来的素材/….m4a」这类，带文件路径和给同伴的指令）不给用户看：只说这位成员的分工（它自我介绍 about 的第一小句），
  // 带路径、命令的当没有，换成一句不带内容的话。成员那一行「在干什么」也一样：像路径、命令的就不显示，退回「在干活」。
  // 斜杠、反斜杠（Windows 路径「X:\素材\口播」「.creator\scratch」）都算路径；整句里哪里带了都不用，不只看第一小句
  var RAW = /[\/\\`@]|\.creator(?![A-Za-z0-9])|\.[A-Za-z][A-Za-z0-9]{1,4}(?![A-Za-z0-9])|--|\bpython\b|tool\.py|https?:/i;
  function cleanRole(about) { var a = String(about || '').replace(/\s+/g, ' ').trim(), r = a.split(/[。！？；，、,;!?]/)[0].trim(); if (r && typeof window !== 'undefined' && window.LiteTalk) r = window.LiteTalk.flat(r).trim(); return r && !RAW.test(a) ? clip(r, 12) : ''; }
  function safeLine(s, other) { s = String(s || '').trim(); return s && !RAW.test(s) ? s : other; }
  function base(p) { return String(p || '').split(/[\\/]/).pop(); }
  var VIDEO = /\.(mp4|mov|m4v|webm|mkv)$/i, AUDIO = /\.(m4a|mp3|wav|aac|flac|ogg)$/i;
  var QUOTE = /（报价单 (Q[0-9a-f]{10})）/;

  var I = {
    check: '<svg class="ic" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    up: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg>',
    stop: '<svg class="ic" viewBox="0 0 12 12"><rect x="1" y="1" width="10" height="10" rx="2"/></svg>',
    note: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 17.5V6l10-2v11.5"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="15.5" r="2.5"/></svg>',
    file: '<svg class="ic" viewBox="0 0 24 24"><path d="M13.5 3.5H7A1.5 1.5 0 0 0 5.5 5v14A1.5 1.5 0 0 0 7 20.5h10a1.5 1.5 0 0 0 1.5-1.5V8.5zM13.5 3.5v5h5"/></svg>',
    folder: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 7.5A1.5 1.5 0 0 1 4.5 6h4.2l2 2h8.8A1.5 1.5 0 0 1 21 9.5v8A1.5 1.5 0 0 1 19.5 19h-15A1.5 1.5 0 0 1 3 17.5z"/></svg>',
    x: '<svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    open: '<svg class="ic" viewBox="0 0 24 24"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
    lock: '<svg class="ic" viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>',
    arrow: '<svg class="ic" viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    left: '<svg class="ic" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>',
    wave: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/></svg>',
    film: '<svg class="ic" viewBox="0 0 24 24"><rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M10 9.5l5 2.5-5 2.5z"/></svg>',
    copy: '<svg class="ic" viewBox="0 0 24 24"><rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6a1.5 1.5 0 0 0-1.5-1.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5"/></svg>',
    quote: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 17H5.5v-4.5L8 7h2l-2 5h1zM18.5 17H15v-4.5L17.5 7h2l-2 5h1z"/></svg>',
    chev: '<svg class="ic chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 10l5 5 5-5"/></svg>',
    team: '<svg class="ic" viewBox="0 0 24 24"><circle cx="9" cy="8" r="3"/><path d="M3.5 19c.6-3.2 2.8-5 5.5-5s4.9 1.8 5.5 5"/><circle cx="17" cy="9" r="2.4"/><path d="M16 14.2c2.4.2 4 1.8 4.5 4.3"/></svg>'
  };

  // ── 状态 ──
  var folder = null, snap = null, events = [], feed = window.LiteEvents.feed(), lastSig = '', sending = false, pending = null, pendingFiles = 0;
  // 正在交的那一句做到哪了（sendStep：look 看 AI 接好没有、make 建项目、copy 放素材、hand 交给 Viola，后三样照主进程报的）；
  // landing：交出去了、对话里还没出现它的那几句，一直画着，出现了才收；checkHold：还在看 AI 接好没有、话还没交出去，走开就原样放回框里；freeAt：上一句刚交完的时刻
  var sendStep = null, landing = [], checkHold = null, freeAt = 0, SLOW_SAY = 8000;
  var memCards = [], postJobs = [], pubCard = null, pubLogin = null, pubSite = '', recents = [], pills = {}, covers = {}, pack = null, bases = [], onboardState = null;
  var roleSeen = {}, sheet = '', teamOpen = false, quitAsk = null, copyAsk = null, copyProg = null, workHit = null, knDone = {}, choiceSeen = {}, picked = {}, answering = {}, typed = {}, typedBy = {};
  var fakeOnly = false, noAiAsk = null, connectBack = null, connectOpen = false, basesAt = 0, basesWait = null, focusCheckAt = 0, drafts = {}, submitSeq = 0, checkingNoAi = false;
  // job：页面上点了安装或登录、还在等的那一家（{chip, kind: 'install'|'login', program, text}）。转圈只画在那一家的卡下面，换一家照常看、能接着选。
  // 每一家各记各的（键是卡的 id）：wait 这一家点了存 Key、试地址这类几秒的事还在等（{text}，按这一次认），said 这一家最近一次的结果（{text, bad}），
  // warn Key 存好了但没余额那句。scans 在读清单的次数（大于 0 整页转圈），applying 在写默认一组；note 是整页的话（读清单出错、跳过没记上、接好了）
  // look：用户答的「看不看电脑上已装的 AI」（true、false，没答过是 null；status 和旧界面、设置读的是同一份）。没点「帮我找找」之前这一页不找；asking 是正在存这个回答
  // also：没点头的人这次打开以后点过「只看看」的那几家，之后重读清单照样只看它们；改了主意就清掉
  var ai = {look: null, also: [], asking: false, data: null, dataAt: 0, pick: null, scans: 0, scanSeq: 0, scanGot: 0, applying: false, job: null, wait: {}, said: {}, warn: {}, note: '', noteBad: false, had: true, form: {url: '', key: '', model: ''}, models: []};
  // 把小薇也装进别家 AI（into-others.js）：第一次打开选好 AI 后多问的一步；设置里那一栏在 ui/others-settings.js
  var OTH = window.LiteIntoOthers && C && C.intoOthers ? window.LiteIntoOthers.make({C: C, TX: TX, esc: esc, paint: function () { paint(); }, copyText: function (s) { return copyText(s); }}) : null;
  // 检查更新、额度（lite/lite-more.js 画）：upd 更新的状态，quota 额度
  var M = window.LiteMore, upd = {s: null, busy: false, err: null, flash: '', flashT: 0, at: 0};
  var quota = {data: null, err: false, busy: false, at: 0, open: false, def: null};
  var recentsFull = [], startPref = null;   // recentsFull：creator.recents() 原样（带每个项目的状态，给首页小组件）；startPref：设置里「打开软件时」选的
  var quoting = null, lastSaid = null;   // 用户点了「引用」的那一句 {id, name, text}；对话里最后一句成员的话（它的复制、引用一直露着）

  // ── 头像：软件现有的头像包（creator.pack()）和规矩（CreatorFigure.look：Viola 是小薇，其余成员按席位顺序轮着用 manifest.rotate）──
  function seatsList() { return ((snap && snap.state && snap.state.seats) || []).filter(function (s) { return s.seat !== 'owner'; }); }
  function face(seat, img, size) {
    if (!pack || !window.CreatorFigure) return '';
    window.XR_SEATS = seatsList().map(function (s) { return s.seat; });
    if (!window.XR_SEATS.length) window.XR_SEATS = ['viola'];
    var lk = window.CreatorFigure.look(seat || 'viola', pack);
    var poses = (pack.manifest.characters[lk.ch] || {}).poses || [];
    return window.CreatorFigure.urlFor(pack, lk.ch, poses.indexOf(img) >= 0 ? img : 'idle', size || 'm');
  }
  function bg(url) { return url ? ' style="background-image:url(' + esc(url) + ')"' : ''; }
  // 小薇的图都是 <img>（输入框上沿、空状态和选 AI 页的大图、拖文件进来）：头像包没读到就不给 src，包里缺这张（读不出来）就标 data-bad，
  // lite.css 把这两种整张藏起来，不画浏览器那个带白边的空框。图是重画进来的，所以在 document 上接（error、load 不冒泡，走捕获）
  document.addEventListener('error', function (e) { var im = e.target; if (im && im.tagName === 'IMG' && im.closest('.peek, .sit, .drag')) im.dataset.bad = '1'; }, true);
  document.addEventListener('load', function (e) { var im = e.target; if (im && im.tagName === 'IMG' && im.dataset.bad) delete im.dataset.bad; }, true);
  function faceImg(url) { return '<img' + (url ? ' src="' + esc(url) + '"' : '') + ' alt="">'; }
  function nameOf(seat) { var n = snap && snap.names || {}; return seat === 'owner' ? t('lite.you') : n[seat] || (seat === 'viola' ? 'Viola' : seat); }
  // 一位成员现在的样子：核心状态码 → 头像姿态和工牌上的状态（和旧界面工牌同一套：BadgeWall.statusOf、CreatorFigure.FIG）
  function tokenOf(s) {
    var c = String(s.code || '');
    if (c === 'idle') return s.last && ['unfinished', 'quota', 'blocked', 'broken'].indexOf(s.last.code) >= 0 && s.last.status !== 'cancelled' ? 'ended:' + s.last.code : s.last && s.last.code === 'done' ? 'ended:done' : '';
    if (c === 'waiting') { var on = s.waiting_on || []; return 'waiting:' + (on.indexOf('owner') >= 0 ? 'owner' : on.length && on.every(function (x) { return x === 'desk'; }) ? 'desk' : 'peer'); }
    if (c === 'working' || c === 'starting') return c + ':' + String(s.act || '');
    return c;
  }
  var GROUP = {work: 'work', think: 'work', quiet: 'work', wait: 'you', peer: 'peer', done: 'done', stuck: 'stuck', idle: 'idle'};
  function look(s) {
    var st = window.BadgeWall ? window.BadgeWall.statusOf({state: tokenOf(s)}) : {k: 'none', group: 'idle'};
    var by = window.CreatorFigure && window.CreatorFigure.FIG.BY[st.k];
    return {st: GROUP[st.group] || 'idle', img: by ? by.img : 'idle'};
  }

  // ── 对话里的一块块 ──
  function vi(seat, img, inner, cls) { return '<div class="vi ' + (cls || '') + '" data-seat="' + esc(seat) + '"><span class="av"' + bg(face(seat, img)) + '></span><div class="txt">' + inner + '</div></div>'; }
  function para(text) { return '<p>' + esc(text) + '</p>'; }
  // 成员和用户说的话、卡片里的说明：Markdown 画成样子（talk-view.js 经 ../md.js 画，只有转义过的字和 md-* 的元素）；一行的地方只要字、不露记号（flat）
  function mdHTML(text) { return window.LiteTalk.md(document, text); }
  function flat(text) { return window.LiteTalk.flat(text); }
  // 成员的一段话：报错换成一句人话和能做什么，原文收进「看细节」；正文里夹着的报错原文、改了项目外哪些文件也收起来（talk-view.js 的 view）
  var ERR = {stopped: ['err.stopped', 'err.stoppedHint'], quota: ['err.quota', 'err.quotaHint'], login: ['err.login', 'err.loginHint'], network: ['err.network', 'err.networkHint'],
    noai: ['err.noAi', 'err.noAiHint'], blocked: ['err.blocked', 'err.blockedHint'], unfinished: ['err.unfinished', 'err.unfinishedHint'], broken: ['err.broken', 'err.brokenHint']};
  function viewOf(text, seat) { return window.LiteTalk.view(text, {viola: nameOf('viola'), noAi: (!seat || seat === 'viola') && noAiNow()}); }
  function more(label, text) { return '<details class="more"><summary>' + esc(label) + '</summary><pre>' + esc(text) + '</pre></details>'; }
  function saidHTML(v) {
    if (v.err) {
      var w = ERR[v.err] || ERR.broken;
      var fix = v.err === 'noai' ? '<div class="acts2"><button class="btn lime sm" data-act="goconnect">' + esc(t('err.connectAi')) + '</button></div>'
        : v.err === 'quota' || v.err === 'login' ? '<div class="acts2"><button class="btn soft sm" data-act="aisheet">' + esc(t('err.setAi')) + '</button></div>' : '';
      return '<div class="oops" data-kind="error" data-err="' + esc(v.err) + '"><div class="ot">' + esc(t(w[0])) + '</div><div class="oh">' + esc(t(w[1])) + '</div>' + fix + (v.detail ? more(t('err.more'), v.detail) : '') + '</div>';
    }
    return (v.main ? '<div class="said">' + mdHTML(v.main) + '</div>' : '') + (v.raw ? more(t('err.more'), v.raw) : '') + (v.outside ? more(v.outside.summary, v.outside.list) : '');
  }
  // 每句成员的话下面：复制、引用（引用了再说话，引的那一句跟着话一起交给 Viola，见 submit）
  function actsHTML(id) {
    return '<div class="macts' + (id === lastSaid ? ' on' : '') + '"><button class="mact" data-act="copymsg" data-id="' + esc(id) + '">' + I.copy + '<span>' + esc(t('msg.copy')) + '</span></button>' +
      '<button class="mact" data-act="quotemsg" data-id="' + esc(id) + '">' + I.quote + '<span>' + esc(t('msg.quote')) + '</span></button></div>';
  }
  function memberHTML(seat, img, text, id) { var v = viewOf(text, seat); return vi(seat, v.err ? 'err' : img, saidHTML(v) + (v.err || !v.main ? '' : actsHTML(id))); }
  function fileChip(rel) {
    var audio = AUDIO.test(rel);
    return '<div class="filechip"><div class="fthumb plain">' + (audio ? I.wave : I.film) + '</div><div><div class="fn">' + esc(base(rel)) + '</div></div></div>';
  }
  function refsOf(text) { var out = []; String(text || '').replace(/@「([^」]+)」/g, function (_, p) { out.push(p); return ''; }); return out; }
  // 点预设发的话太长、核心没留 shown 时，对话里也不露主进程加在末尾给 Viola 的那句（lite-host.cjs 的 doSay 加的「照预设开工」）
  function unpreset(text) { return String(text || '').replace(/\n（[^\n]*preset start [^\n]*）$/, ''); }
  function plain(text) { return String(text || '').replace(/\s*@「[^」]+」\s*/g, ' ').trim(); }
  function choicesIn(e) {   // 后台把选项写在问话下面「1. 叫法：说明」，并在 for_owner 里给 choices；这里只认后台给过 choices 的那一号
    if (choiceSeen[e.msg]) return choiceSeen[e.msg];
    // 换过页、重开过以后：问话下面那几行「1. …」就是后台照 choices 写上的（desk.py 的 --choice），从最后往前认连续编号的两到四行
    var lines = String(e.text || '').split('\n'), list = [];
    for (var i = lines.length - 1; i >= 0; i--) { var m = /^(\d)\. (.+)$/.exec(lines[i]); if (!m) break; list.unshift({n: +m[1], c: m[2]}); }
    if (list.length < 2 || list.length > 4 || list.some(function (x, j) { return x.n !== j + 1; }) || list.length === lines.length) return null;
    return {id: e.msg, sender: e.seat, text: e.text, confirm: e.confirm, lead: lines.slice(0, lines.length - list.length).join('\n'), choices: list.map(function (x) { return x.c; })};
  }
  function splitChoice(c) { var i = c.search(/(?<!\d)[：:]|[：:](?!\d)/); return i > 0 ? {name: c.slice(0, i).trim(), desc: c.slice(i + 1).trim()} : {name: c, desc: ''}; }
  // chosen：点了的那种叫法；' ' 是没点选项就答了（输入框里直接回的话）或不再等了，选项整组收掉，只留问话
  // 确认卡：只在这几个按钮里选，不是在问怎么剪，哪个都不标「我推荐」、底下不写「都不是？…」；主按钮只给明说不动手的那一项（「留着」），没有就哪个都不突出。
  // 算确认卡的：成员用 ask owner --confirm 问的；照删素材命令给的那句（ASKS，plugins/assets/manage.py 的 ASK 和改字以前那句）问的；有一个按钮是删东西的（dropsFile）。
  // 别的都照旧按问怎么剪画。焦点一概不动：用户可能正接着打字，回车、空格会直接答了卡
  var ASKS = /^要(?:从项目里删掉文件|把这几个文件从项目里删掉)吗/, KEEPS = /^(?:(?:这些|这几[个条]|它们?|全部|暂时|先|都|全|还是|就)*(?:文件|素材|原片|视频)?(?:先|都|全|就)*(?:留着|保留|留下|放着|不删除?|不用删除?|别删除?|不要删除?|不动|别动)(?:这些|这几[个条]|原|全部)?(?:文件|素材|原片|视频|它们?)?(?:[，,]?(?:留着|保留|不删|不动))?[吧了。]?|取消|算了|以后再说|先不处理|留着备用|否|不用了?|不了)[吧了。]?$/;
  var DROP = /删(?!减|节)|清理|清掉|清空|扔|移除|丢掉/, SURE = /^(?:是的?|好的?|可以|确认|确定|行|嗯)[吧了。！!]?$/;
  var OF_FILE = /文件夹?|素材|原片|视频|成片|旧片|旧版|图片|照片|录音|音频|片子|草稿|小样|导出|备份|\.[a-z0-9]{2,4}(?![a-z0-9])/i;
  // 只有明确说的是片内位置、台词或声音，才当作剪辑。时长本身不能区分一份文件和一段画面。
  var OF_CUT = /开头|结尾|开场白?|片头|片尾|中间|口头禅|停顿|嘴瓢|口误|废话|水印|杂音|气口|黑屏|咳嗽|空白|字幕|配乐|音乐|声音|画面|镜头|节奏|重复的?(?:句|话|段|内容|地方)|[这那两几]一?句|[这那]一?段|第\s*\S{1,3}\s*[段句遍]|(?:前|后|第)\s*[\d.一二三四五六七八九十两]+\s*秒|狠/;
  var IN_CUT = /(?:成片|视频|片子|录音|原片|素材)(?:里|中(?!间))的?(?=.+)/g, ON_CUT = /(?:成片|视频|片子)的?(?=开头|结尾|片头|片尾|中间|水印|太长)/g;
  function ofCut(s) {
    var part = String(s).replace(/\s+/g, '').replace(IN_CUT, '\n').replace(ON_CUT, '');   // 空白都去掉了，话里不会再有换行，拿它记住「在片子里面」
    if (OF_FILE.test(part) || /原始|原档/.test(part)) return false;
    return OF_CUT.test(part) || /\n.*(?:一段|一截|一部分)/.test(part);
  }
  // 有删字的按钮先当成删文件，说的是片子里的一截才照旧推荐：认漏了，剪辑的卡只是少一个「我推荐」，不会反过来推荐用户删文件。
  // 先看按钮自己说的是什么，没说清的看标题。标题在问删、按钮只是「是」「确认」的一样
  function dropsFile(name, lead) {
    if (KEEPS.test(name) && !DROP.test(splitChoice(name).desc)) return false;
    if (!DROP.test(name)) return SURE.test(name) && DROP.test(lead) && !ofCut(lead);
    return !ofCut(name) && (OF_FILE.test(name) || !ofCut(lead));
  }
  function propHTML(q, chosen) {
    var asked = String(q.lead || q.text || '');
    var plain = q.confirm === true || ASKS.test(asked) || q.choices.some(function (n) { return dropsFile(n, asked); });
    var list = q.choices.map(splitChoice), main = plain ? list.map(function (c) { return KEEPS.test(c.name); }).indexOf(true) : 0, lead = '<div class="said">' + (q.listen ? esc(q.lead).replace(/\n/g, '<br>') : mdHTML(viewOf(q.lead || q.text).main)) + '</div>';
    if (chosen === ' ') return vi(q.sender, 'idle', lead);
    return vi(q.sender, 'idle', lead + '<div class="card flush"><div class="prop ' + (chosen ? 'chosen' : '') + (plain ? ' plain' : '') + '">' + list.map(function (c, i) {
      return '<button class="popt ' + (i === main ? 'main' : '') + (chosen === i + 1 ? ' picked' : '') + '" data-act="choose" data-q="' + q.id + '" data-i="' + i + '"' + (chosen ? ' disabled' : '') + '>' +
        '<span class="nm">' + esc(flat(c.name)) + (i === 0 && !plain ? '<span class="tag">' + esc(t('prop.kou.tag')) + '</span>' : '') + '</span><span class="ds">' + esc(flat(c.desc)) + '</span><span class="go">' + I.arrow + '</span></button>';
    }).join('') + (chosen || plain ? '' : '<div class="foot small">' + esc(t('prop.foot')) + '</div>') + '</div></div>');
  }
  function questionHTML(q) {
    var gen = window.LiteHome && LiteHome.questionCard(q, !!answering[q.id]);   // 成员问要接哪家生成平台：换成接入卡（home-modes.js）
    if (gen) return vi(q.sender, 'you', gen);
    var m = QUOTE.exec(q.text), busy = !!answering[q.id];
    var acts = m ? '<div class="acts"><button class="btn lime sm" data-act="qyes" data-q="' + q.id + '"' + (busy ? ' disabled' : '') + '>' + esc(t('lite.yes')) + '</button><button class="btn soft sm" data-act="qno" data-q="' + q.id + '"' + (busy ? ' disabled' : '') + '>' + esc(t('lite.no')) + '</button></div>'
      : '<div class="qbox"><input data-qin="' + q.id + '" value="' + esc(typed[q.id] || '') + '"' + (busy ? ' disabled' : '') + ' placeholder="' + esc(t('lite.answerHint')) + '" aria-label="' + esc(t('lite.answer')) + '"><button class="btn soft sm go" data-act="qsend" data-q="' + q.id + '"' + (busy ? ' disabled' : '') + '>' + esc(t('lite.answer')) + '</button></div>';
    var going = snap && snap.project && snap.project.code === 'working';
    return vi(q.sender, 'you', '<div class="card soft" data-kind="question"><div class="q">' + mdHTML(viewOf(q.text).main) + '</div>' + acts + (going && !m ? '<div class="small" style="margin-top:8px">' + esc(t('q.foot')) + '</div>' : '') + '</div>');
  }
  // 交成片那句话常带好几条片子（成片、480p 小样、挪进「旧版」的上一版、剪映草稿里的素材），以前放的是清单最后一条（会放成 旧版/ 里的上一版）。
  // 挑成片：不要旧版、备份、草稿文件夹里的，不要小样；话里点了名的优先；再按文件名里的版本号取最新，一样新取后面那条
  var OLDDIR = /(^|\/)(旧版|old|archive|备份|剪映草稿)\//i, PREVIEW = /(?:^|[/\\_\-. ])(?:[1-6]\d{2}p|preview|小样|预览)(?:[_\-. ](?:v\d+|\d{3,4}p))*\.[a-z0-9]+$/i;
  function pickFilm(vids, text) {
    var fresh = vids.filter(function (f) { return !OLDDIR.test(String(f).replace(/\\/g, '/')); }), ok = fresh.filter(function (f) { return !PREVIEW.test(f); });
    if (!ok.length) return null;
    var named = ok.filter(function (f) { return String(text || '').indexOf(base(f)) >= 0; });
    if (named.length) ok = named;
    function ver(f) { var m = base(f).replace(/\.[^.]+$/, '').match(/v(\d+)(?!.*v\d)/i); return m ? +m[1] : -1; }
    return ok.reduce(function (a, f) { return ver(f) >= ver(a) ? f : a; });
  }
  function coversRequest(e, owner, count) {
    var ids = Array.isArray(e.covers) ? e.covers.slice() : [];
    if (e.re != null) ids.push(e.re);
    if (!owner) return !ids.length;
    return ids.length ? ids.includes(owner.msg) : count === 1 && owner.msg == null && (!owner.to || owner.to === e.seat);
  }
  // 用户新交代的一句：不是回答问题，不是说不等了，也不是审片时说的「就定它了」（film-review/chat.js）
  function newAsk(e) { return e.seat === 'owner' && e.re == null && e.kind !== 'waive' && !(typeof FilmChat !== 'undefined' && FilmChat.noted(e)); }
  function resultHTML(e, rel, preview) {
    var src = window.CreatorMedia.url('f', rel, folder);
    return vi(e.seat, preview ? 'idle' : 'done', saidHTML(viewOf(e.text)) + actsHTML(e.id) + '<div class="card result" data-kind="' + (preview ? 'attachment' : 'result') + '" data-film="' + esc(rel) + '"><div class="player"><video controls preload="metadata" src="' + esc(src) + '"></video></div>' +
      '<div class="rinfo"><div><div class="fn">' + esc(base(rel)) + '</div></div><span class="sp"></span>' +
      '<button class="btn soft sm" data-act="goedit">' + esc(t('res.diy')) + '</button>' +
      '<button class="btn soft sm" data-act="reveal" data-rel="' + esc(rel) + '">' + I.folder + esc(t('res.show')) + '</button></div></div>');
  }
  function handHTML(from, to, what, back) {
    return '<div class="hand"><span class="hf2"' + bg(face(from, back ? 'done' : 'work')) + '></span>' + I.arrow + '<span class="hf2"' + bg(face(to, back ? 'idle' : 'work')) + '></span>' +
      '<span class="tx">' + esc(t(what ? (back ? 'hand.back' : 'hand.to') : (back ? 'hand.backPlain' : 'hand.toPlain'), {from: nameOf(from), to: nameOf(to), what: what})) + '</span></div>';
  }
  function knHTML(card) {
    var done = knDone[card.id] || {};
    return vi('viola', 'idle', '<div class="card kn" data-kind="memory"><div>' + esc(t('kn.lead')) + '</div><ul>' + card.items.map(function (i) {
      var recordText = (i.scope ? i.scope + ' · ' + i.kind : t('kn.personal')) + '。' + flat(i.text);
      if (i.status === 'approved') return '<li>' + I.check + '<span class="w">' + esc(recordText) + '</span><span class="tg">' + esc(t('kn.toldTag')) + '</span></li>';
      var g = done[i.id] && done[i.id].how, old = Array.isArray(i.clash) && i.clash.length ? i.clash.map(flat).join('」「') : null;   // 和原来记的冲突：问留哪条（「记住」= 留这条，删掉原来那条）
      return '<li class="' + (g === 'drop' ? 'dropped' : '') + '">' + (g === 'keep' ? I.check : '<span class="q"></span>') + '<span class="w">' + esc(recordText) + '</span><span class="tg">' + esc(g === 'keep' ? t('kn.kept') : g === 'drop' ? t('kn.dropped') : old ? t('kn.clash', {old: old}) : t(i.measured ? 'kn.measuredTag' : 'kn.guessTag')) + '</span>' +
        (g ? '' : '<span class="acts"><button class="btn soft sm" data-act="knkeep" data-c="' + esc(card.id) + '" data-i="' + i.id + '">' + esc(t(old ? 'kn.keepNew' : 'kn.keep')) + '</button><button class="btn quiet sm" data-act="kndrop" data-c="' + esc(card.id) + '" data-i="' + i.id + '">' + esc(t(old ? 'kn.keepOld' : 'kn.drop')) + '</button></span>') + '</li>';
    }).join('') + '</ul><div class="foot">' + esc(t('kn.foot')) + '</div></div>');
  }
  // Viola 按给它的说明（core/for_model/说明.md「开工先告诉用户分几步」）报的计划：先说这条片子分几步、逐条列出每一步，再说现在开始第 1 步；
  // 之后每做完一步，说这一步做完了、现在做第几步、一共几步。读出步子和现在到第几步；没报、或者条数对不上就当没有。步子里像路径、命令的换成「第 N 步」
  function planOf(texts) {
    var steps = null, now = 0;
    texts.forEach(function (s) {
      s = String(s || '');
      var m = s.match(/分\s*(\d+)\s*步[做走]?[：:]/);
      if (m && +m[1] >= 2 && +m[1] <= 12) {
        var n = +m[1], rest = s.slice(m.index + m[0].length), got = [];
        for (var i = 1; i <= n; i++) {
          var x = rest.match(new RegExp('(?:^|[\\s。；;，,])' + i + '\\s*[.、．)）]\\s*([^。；;\\n]+)'));
          if (!x) break;
          got.push(x[1].trim()); rest = rest.slice(x.index + x[0].length);
        }
        if (got.length === n) { steps = got; now = 1; }
      }
      var c = steps && s.match(/(?:现在|正在|接着)\s*(?:开始|在做|做|进行)?\s*第\s*(\d+)\s*步/);
      if (c && +c[1] <= steps.length) now = Math.max(now, +c[1]);
    });
    return steps && {now: now, steps: steps.map(function (x, i) { return clip(safeLine(x, t('prog.stepNum', {n: i + 1})), 20); })};
  }
  // 进度：核心不给事先排好的步骤和剩余时间（plan.js 开头），这里画 Viola 自己报的分几步，或者真发生了的：Viola 交出去的每一件、谁在做、做完没有
  function progressHTML(steps) {
    var name = (snap.project && snap.project.name) || base(folder);
    var go = workHit && workHit.kind === 'cut' ? '<br><button class="link" data-act="goedit">' + esc(t('work.goEdit')) + '</button>' : '';
    return '<div class="card prog" data-kind="progress"><div class="top"><h3>' + esc(t('prog.title', {name: name})) + '</h3></div><ol class="steps">' + steps.map(function (s) {
      var helper = s.now ? '<div class="more"><div class="helper"><span class="hf"' + bg(face(s.seat, 'work')) + '></span>' + esc(t('prog.helper', {name: nameOf(s.seat), doing: s.doing})) + '</div></div>' : '';
      return '<li class="st ' + (s.done ? 'done' : s.now ? 'now' : '') + '"><span class="mk">' + (s.done ? I.check : '') + '</span><div class="lb">' + esc(s.label) + helper + '</div></li>';
    }).join('') + '</ol><div class="calm">' + esc(t('prog.calm')) + go + '</div></div>';
  }
  // 分工：分工和名字一样（about 写的就是「听写员」）时不用，免得读成「把「听写员」交给了 听写员」。临时帮手做完退场后席位就没了，
  // 记着这个项目里见过的分工，已经交回的交接行、做完的步骤名不会事后变回不带内容的话（换项目时清掉）
  function roleOf(seat) {
    var s = seatsList().filter(function (x) { return x.seat === seat; })[0];
    if (s) { var r = cleanRole(s.about); roleSeen[seat] = r && r !== s.name && r !== nameOf(seat) ? r : ''; }
    return roleSeen[seat] || '';
  }
  function seatDoing(seat) { var s = seatsList().filter(function (x) { return x.seat === seat; })[0]; return safeLine(s && s.doing, t('team.st.work')); }

  function model() {
    var sn = snap || {}, out = [], chat = folder && snap ? events.filter(function (e) { return e.layer === 'chat'; }) : [];
    var answer = {}; chat.forEach(function (e) { if (e.re != null) answer[e.re] = e; });
    lastSaid = null; chat.forEach(function (e) { if (e.audience !== 'team' && e.seat !== 'owner') lastSaid = e.id; });
    var waiting = {}; (sn.for_owner || []).forEach(function (q) { waiting[q.id] = q; if (q.choices) choiceSeen[q.id] = q; });
    var lastOwner = null, requests = 0, resultAt = null, lastT = 0;
    var outside = sn.outside || {};
    chat.forEach(function (e) {
      lastT = Math.max(lastT, e.t || 0);
      var way = outside[e.id];   // 换到窗口里接着做时软件停的那一下不画；那家 AI 自己叫停的不说成用户停的
      if (way && (way.kind === 'moved' || way.kind === 'moving')) return;
      if (way && way.kind === 'user') { out.push({id: e.id, t: e.t, html: vi(e.seat, 'err', saidHTML({err: 'stopped', detail: ''}))}); return; }   // 换手的当口用户在首页按了停：核心记的是软件停的，照用户按的说
      if (way && way.kind === 'stopped') { out.push({id: e.id, t: e.t, html: '<div class="sysline">' + esc(t('out.stopped')) + '</div>'}); return; }
      if (e.audience === 'team') {
        if (e.kind === 'ask' && e.to) out.push({id: e.id, t: e.t, html: handHTML(e.seat, e.to, roleOf(e.to), false)});
        else if (e.kind === 'answer' && e.to) out.push({id: e.id, t: e.t, html: handHTML(e.seat, e.to, roleOf(e.seat), true)});
        return;
      }
      if (e.seat === 'owner') {
        if (newAsk(e)) { lastOwner = e; requests++; resultAt = null; }   // 这件活从这里算起
        var refs = refsOf(e.text), words = plain(unpreset(e.shown || e.text)), from = outside[e.id];   // from：别的 AI 软件交代的，不是用户说的
        var filmed = window.FilmChat && FilmChat.asked(e); if (filmed) { out.push({id: e.id, t: e.t, html: filmed}); return; }   // 审片交出去的那条、定稿那句（film-review/chat.js）
        if (from && from.kind === 'carry') { out.push({id: e.id, t: e.t, html: '<div class="sysline">' + esc(t('out.carry')) + '</div>' + (from.mixed ? '<div class="sysline">' + esc(t('out.mixed')) + '</div>' : '')}); return; }   // mixed：按过停，可用户自己又说了话，分不开，照用户最后说的做
        out.push({id: e.id, t: e.t, html: (from ? '<div class="me src">' + esc(outText('out.said', from.who)) + '</div>' : '') + (words ? '<div class="me"><div class="b">' + mdHTML(words) + '</div></div>' : '') + refs.map(function (r) { return '<div class="me">' + fileChip(r) + '</div>'; }).join('')});
        return;
      }
      if (e.seat === 'desk') { out.push({id: e.id, t: e.t, html: '<div class="sysline">' + esc(plain(e.text)) + '</div>'}); return; }   // 软件自己说的（原片被动过、检查有变化）：居中一行小灰字，不挂在哪位成员名下
      if (e.kind === 'ask' && waiting[e.msg]) return;   // 还在等你的，画在最下面
      var ch = e.kind === 'ask' && choicesIn(e);
      // 不在等你回答的提议卡：点过选项的标出点的那一种（答复就是「就按「叫法」来。」）；确知是提议卡（这次见过后台给的 choices）、
      // 直接打字回的或没答就不等了的，只留问话，不再画能点的选项。光凭问话末尾几行编号猜出来、又对不上哪一种的，
      // 可能是普通问话里的「1. … 2. …」，照原文画成一句话，一行都不藏
      var a = ch && answer[e.msg], said = a ? String(a.text || '').trim() : '';
      var hit = a && ch.choices.findIndex(function (c) { return said === t('lite.pickAnswer', {name:c}).trim() || said === c; }) + 1;
      if (a && !hit) {
        var old = ch.choices.map(function(c){return splitChoice(c).name;});
        var name = old.find(function(n){return said === n || said === t('lite.pickAnswer', {name:n}).trim();});
        if (name && old.indexOf(name) === old.lastIndexOf(name)) hit = old.indexOf(name) + 1;
      }
      if (ch && (picked[e.msg] || hit || choiceSeen[e.msg])) { out.push({id: e.id, t: e.t, html: propHTML(ch, picked[e.msg] || (hit || ' '))}); return; }
      var v0 = !(e.files || []).some(function (f) { return VIDEO.test(f); }) && viewOf(e.text, e.seat);   // 没交回片子、也没有要给人看的（空的、只读了项目外的文件）：不画
      if (v0 && !v0.err && !v0.main && !v0.raw && !v0.outside) return;   // 原来画成「没做成」或只有头像的空行；别的文件成员的话里本来就不画
      var vids = (e.files || []).filter(function (f) { return VIDEO.test(f) && f.charAt(0) !== '.'; });
      var film = pickFilm(vids, e.text);
      if (film && e.kind !== 'ask' && coversRequest(e, lastOwner, requests)) {
        if (lastOwner) { var m = Math.max(1, Math.round((e.t - lastOwner.t) / 60)); out.push({id: 'done:' + e.id, t: e.t - 0.001, html: '<div class="doneline">' + I.check + '<span>' + esc(t('prog.doneIn', {m: m})) + '</span></div>'}); }
        out.push({id: e.id, t: e.t, html: resultHTML(e, film)}); resultAt = e.t; return;
      }
      if (vids.length && e.kind !== 'ask') {
        out.push({id: e.id, t: e.t, html: resultHTML(e, film || vids[0], true)});
        return;
      }
      out.push({id: e.id, t: e.t, html: memberHTML(e.seat, e.kind === 'ask' ? 'you' : 'idle', e.text, e.id)});
    });
    memCards.forEach(function (c) { out.push({id: 'kn:' + c.id, t: (resultAt != null ? resultAt : lastT) + 0.5, html: knHTML(c)}); });
    out.sort(function (a, b) { return a.t - b.t; });
    // 干活中：进度卡放在最下面（等你回答的问题之上）
    if (sn.project && sn.project.code === 'working' && lastOwner) {
      var steps = [];
      chat.forEach(function (e) {
        if (e.audience !== 'team' || e.kind !== 'ask' || e.t < lastOwner.t || !e.to) return;
        var done = !!answer[e.msg]; steps.push({label: roleOf(e.to) || t('prog.stepPlain', {name: nameOf(e.to)}), seat: e.to, done: done, now: !done, doing: seatDoing(e.to)});
      });
      // 同一位成员接了两次活（先听写、后再核一遍），两步的名字一样分不清：第二次起带上「第几次」
      var times = {}; steps.forEach(function (s) { var n = times[s.label] = (times[s.label] || 0) + 1; if (n > 1) s.label = t('prog.stepAgain', {label: s.label, n: n}); });
      var v = seatsList().filter(function (s) { return s.viola; })[0], vs = v ? v.seat : 'viola', vdo = safeLine(v && v.doing, t('peek.work'));
      // Viola 照说明报过「分几步」的，进度卡照它报的步子画，报到「现在做第 N 步」的前面都打勾；这一步下面写谁在做（交出去还没交回的就是那位成员）
      var plan = planOf(chat.filter(function (e) { return e.audience !== 'team' && e.seat === vs && e.t >= lastOwner.t; }).map(function (e) { return e.text; }));
      var busy = steps.filter(function (s) { return !s.done; }).pop();
      if (plan) steps = plan.steps.map(function (label, i) { return {label: label, seat: busy ? busy.seat : vs, done: i + 1 < plan.now, now: i + 1 === plan.now, doing: busy ? busy.doing : vdo}; });
      else if (!steps.length) steps.push({label: t('prog.stepLook'), seat: vs, now: true, doing: vdo});   // 还没报分几步（在看素材、想做法）：说清是第一阶段，不把「在想下一步」当步骤名
      else if (steps.every(function (s) { return s.done; })) steps.push({label: vdo, seat: vs, now: true, doing: vdo});
      out.push({id: 'prog', html: progressHTML(steps)});
    }
    (sn.for_owner || []).forEach(function (q) { out.push({id: 'q:' + q.id, html: q.choices ? propHTML(q, picked[q.id] || (answering[q.id] ? ' ' : '')) : questionHTML(q)}); });
    posts().forEach(function (b) { out.push(b); });
    unmadePosts().forEach(function (b) { out.push(b); });
    if (pubCard) out.push({id: 'pub', html: publishHTML()});
    else if (pubLogin) out.push({id: 'publogin', html: loginHTML()});   // 成员看到的网页要用户登录：一步就能叫出浏览器
    // 同时在剪的项目到了上限：这个项目交代的话排着（主进程 parallel.cjs，快照的 queued）。话照样画在对话里、标「排队中」，下面一句说排第几个、能不等
    var qd = sn.queued;
    if (qd) {
      (qd.texts || []).concat(qd.failed ? qd.failed.texts : []).forEach(function (s, i) {
        var words = plain(s);
        out.push({id: 'queued:' + i, html: (words ? '<div class="me queued"><div class="b">' + mdHTML(words) + '</div></div>' : '') + refsOf(s).map(function (r) { return '<div class="me queued">' + fileChip(r) + '</div>'; }).join('') + '<div class="me queued"><span class="qtag">' + esc(t('queue.tag')) + '</span></div>'});
      });
      var line = qd.failed ? t('queue.failed', {why: qd.failed.why}) : qd.lowMem ? t('queue.lowMem') : t('queue.wait', {running: qd.running, limit: qd.limit, pos: qd.position});
      out.push({id: 'queue', html: vi('viola', 'idle', '<div class="card ask" data-kind="queue"><div class="q">' + esc(line) + '</div><div class="acts"><button class="btn soft sm" data-act="unqueue">' + esc(t('queue.cancel')) + '</button></div></div>')});
    }
    // 成片已经交回这一句交代了，时间线刚被写过是导出成片，不再说「开始剪了」；剪完交回了时间线（没导出）也一样：已经剪完了，不说「开始剪了」
    var delivered = resultAt != null && (!lastOwner || resultAt >= lastOwner.t) || cutDone();
    if (workHit && !delivered && !(sn.project && sn.project.code === 'working')) out.push({id: 'work:' + workHit.kind, html: vi('viola', 'work', para(t(workHit.kind === 'cut' ? 'work.enterEdit' : 'work.enterPrevis')) + '<div class="acts2" style="margin-top:10px"><button class="btn soft sm" data-act="' + (workHit.kind === 'cut' ? 'goedit' : 'gopv') + '">' + esc(t(workHit.kind === 'cut' ? 'work.goEdit' : 'pv.open')) + '</button></div>')});
    if (copyAsk) out.push({id: 'copy', html: vi('viola', 'you', '<div class="card ask"><div class="q">' + esc(t('lite.copyAsk', {size: size(copyAsk.bytes), free: size(copyAsk.free)})) + '</div><div class="acts"><button class="btn lime sm" data-act="copyyes">' + esc(t('lite.copyYes')) + '</button><button class="btn soft sm" data-act="copyno">' + esc(t('lite.copyNo')) + '</button></div></div>')});
    if (copyProg) out.push({id: 'copying', html: vi('viola', 'work', para(t('lite.copying', {i: copyProg.index, n: copyProg.count})) + '<div class="acts2"><button class="btn quiet sm" data-act="copystop">' + esc(t('lite.copyStop')) + '</button></div>')});
    if (quitAsk) out.push({id: 'quit', html: vi('viola', 'you', '<div class="card ask"><div class="q">' + esc(quitAsk.exporting ? t('lite.quitExport') : t('lite.quitText')) + '</div><div class="acts"><button class="btn lime sm" data-act="quitstop">' + esc(t('lite.quitStop')) + '</button><button class="btn soft sm" data-act="quitstay">' + esc(t('lite.quitStay')) + '</button></div></div>')});
    if (noAiAsk) {
      if (noAiAsk.words || (noAiAsk.paths && noAiAsk.paths.length)) out.push({id: 'noai:me', html: (noAiAsk.words ? '<div class="me"><div class="b">' + mdHTML(noAiAsk.words) + '</div></div>' : '') + (noAiAsk.paths || []).map(function (r) { return '<div class="me">' + fileChip(r) + '</div>'; }).join('')});
      out.push({id: 'noai:card', html: vi('viola', 'err', saidHTML({err: 'noai', detail: ''}))});
    }
    // 交出去了、对话里还没出现的几句，和正在交的这一句：话、带的文件、一行在做什么。复制时有自己的一行（带「停止复制」），不再说第二遍
    var flying = landing.filter(function (x) { return x.folder === folder; }).map(function (x) { return {words: x.words, paths: x.paths, to: x.to, step: {k: 'hand'}}; });
    if ((pending || pendingFiles) && !(flight && folder && ownerCount() > flight.n)) flying.push({words: pending, paths: flight ? flight.paths : [], to: flight && flight.to, step: copyProg ? null : sendStep});
    flying.forEach(function (x, i) { out.push({id: 'pending:' + i, html: (x.words ? '<div class="me"><div class="b">' + mdHTML(x.words) + '</div></div>' : '') + x.paths.map(function (p) { return '<div class="me">' + fileChip(p) + '</div>'; }).join('')}); });
    var last = flying.length && flying[flying.length - 1].step;
    if (last) out.push({id: 'sendstep', html: vi('viola', 'work', '<p class="sendstep" role="status" data-step="' + last.k + '"><span class="spin"></span><span>' + esc(t('send.' + last.k, {n: last.n || 0, name: flying[flying.length - 1].to || nameOf('viola')}) + (last.slow ? t('send.slow') : '')) + '</span></p>')});
    return out;
  }
  function size(n) { n = Number(n) || 0; return n >= 1073741824 ? (n / 1073741824).toFixed(1) + ' GB' : Math.max(1, Math.round(n / 1048576)) + ' MB'; }
  function posts() {
    return postJobs.filter(function (j) { return j.state === 'waiting'; }).map(function (j) {
      var version = ' data-folder="' + esc(folder) + '" data-output="' + esc(j.output_sha256 || '') + '" data-spec="' + esc(j.spec_sha256 || '') + (j.undone ? '" data-undone="' + esc(j.undone.key) : '') + '"';
      return {id: 'post:' + j.id, html: vi('viola', 'you', '<div class="card ask"><div class="q">' + esc(t('lite.postTitle')) + '</div><p>' + esc(j.name || '') + '</p><div class="acts"><button class="btn lime sm" data-act="postuse"' + version + ' data-id="' + esc(j.id) + '">' + esc(t('lite.postUse')) + '</button><button class="btn soft sm" data-act="postback"' + version + ' data-id="' + esc(j.id) + '">' + esc(t('lite.postBack')) + '</button></div></div>')};
    });
  }
  // 要遮、可是没做成的：只有用户自己点了「不用遮了」，以后导出才不再提醒
  function unmadePosts() {
    return snap && snap.project && snap.project.code === 'working' ? [] : postJobs.filter(function (j) { return j.undone && !j.undone.dropped; }).map(function (j) {
      return {id: 'unmade:' + j.id, html: vi('viola', 'you', '<div class="card ask"><div class="q">' + esc(t(j.undone.stale ? 'lite.unmadeOld' : 'lite.unmadeTitle')) + '</div><p>' + esc((j.name || j.id) + '，' + t('lite.unmadeHow')) + '</p><div class="acts"><button class="btn soft sm" data-act="postdrop" data-folder="' + esc(folder) + '" data-undone="' + esc(j.undone.key) + '" data-id="' + esc(j.id) + '">' + esc(j.undone.off) + '</button></div></div>')};
    });
  }
  function loginHTML() {
    return vi('viola', 'you', '<div class="card ask" data-kind="login"><div class="q">' + esc(t('pub.login', {site: pubLogin.site})) + '</div><div class="acts"><button class="btn lime sm" data-act="pubopen">' + I.open + esc(t('pub.loginOpen', {site: pubLogin.site})) + '</button></div></div>');
  }
  // 发布确认卡：发到哪个网站、哪个账号（没认出照实说），再列要发的内容
  function publishHTML() {
    var site = pubCard.site || '';
    return vi('viola', 'you', '<div class="card ask" data-kind="publish"><div class="q">' + esc(t('pub.ready', {site: site})) + '</div><dl class="kv"><dt>' + esc(t('pub.siteK')) + '</dt><dd>' + esc(site) + '</dd><dt>' + esc(t('pub.accountK')) + '</dt><dd>' + esc(pubCard.account || t('pub.accountUnknown')) + '</dd>' + (pubCard.summary || []).map(function (x) { return '<dt>' + esc(x.name || '') + '</dt><dd>' + esc(x.value || '') + '</dd>'; }).join('') + '</dl>' +
      (pubCard.warn || []).map(function (x) { return '<p class="warn">' + esc(x) + '</p>'; }).join('') +
      '<div class="acts"><button class="btn lime sm" data-act="pubgo"' + (pubCard.account ? '' : ' disabled') + ' data-card="' + esc(pubCard.id) + '">' + esc(t('pub.go')) + '</button><button class="btn soft sm" data-act="pubpeek">' + I.open + esc(t('pub.peekOpen', {site: site})) + '</button><button class="btn quiet sm" data-act="pubno" data-card="' + esc(pubCard.id) + '">' + esc(t('pub.no')) + '</button></div></div>');
  }

  // ── 画 ──
  var pinUntil = 0, atEnd = true, handAt = 0, openAt = 0;   // openAt：刚打开这段对话的时刻，头一会儿直接停在最底下，不从顶上滑下来
  function toEnd(sc) { if (Date.now() - openAt < 700) sc.scrollTo({top: sc.scrollHeight, behavior: 'instant'}); else sc.scrollTop = sc.scrollHeight; }
  $('scroll').addEventListener('scroll', function () { atEnd = this.scrollHeight - this.scrollTop - this.clientHeight < 160; }, {passive: true});
  // 正看着最新一条时，后来才长高的内容（进度多出一行、成片画面载入）也跟着露出来，不压在输入框后面；窗口缩小、输入框上面多出一条引用也一样。
  // 往回翻着看、或刚自己点开了一块时不动
  function followEnd(col, sc) {
    if (!window.ResizeObserver) return;
    var h = col.offsetHeight, v = sc.clientHeight; atEnd = true;
    col.addEventListener('pointerdown', function () { handAt = Date.now(); });
    var ro = new ResizeObserver(function () {
      if (!col.isConnected) { ro.disconnect(); return; }
      var grew = col.offsetHeight > h && Date.now() - handAt > 800, less = sc.clientHeight < v; h = col.offsetHeight; v = sc.clientHeight;
      if ((grew || less) && atEnd && Date.now() > pinUntil) toEnd(sc);
    });
    ro.observe(col); ro.observe(sc);
  }
  // 提问卡里输入法正拼着字的那个框、它在哪个项目、拼的时候有没有该画没画的
  var ime = null, imeAt = null, imeLate = false;
  // 只差提问卡里打的字，这张卡不算变：算变的话每打一个字，下一次重画就换掉整个框
  function sansTyped(h) { return h.replace(/(<input data-qin="[^"]*") value="[^"]*"/g, '$1'); }
  function paintChat() {
    var body = $('body'), sc = $('scroll');
    // 拼到一半换掉或挪动那个框，输入法就断了，拼音会当成字留在框里：先不画，选好词马上补画
    if (ime && imeAt === folder && ime.isConnected && document.activeElement === ime) { imeLate = true; return; }
    // opening：换到这个项目，整段对话一次画出来。不给每一段放进场动画（长对话几百段一起动），直接停在最底下；
    // 看不见的那些段先只占个位置，画面出来以后趁空一批批排好（settleBlocks），全部排完和一次画完一模一样
    var fresh = body.dataset.mode !== 'chat', opening = fresh && (!body.dataset.mode || body.dataset.mode === 'boot');
    var near = fresh || sc.scrollHeight - sc.scrollTop - sc.clientHeight < 160;
    if (fresh) { body.innerHTML = '<div class="col" id="col"></div>'; body.dataset.mode = 'chat'; if (opening) openAt = Date.now(); followEnd($('col'), sc); }
    var list = model(), edge = opening ? list.length - 14 : -1;
    var col = $('col'), have = {}, keep = {}, prev = null, added = false;
    var ae = document.activeElement, qFocus = ae && ae.dataset && ae.dataset.qin ? {id: ae.dataset.qin, at: ae.selectionStart || 0} : null;   // 正在提问卡里打字
    Array.prototype.forEach.call(col.children, function (n) { have[n.dataset.id] = n; });
    list.forEach(function (b, at) {
      keep[b.id] = true;
      var n = have[b.id];
      if (!n) { n = document.createElement('div'); n.className = 'blk' + (at < edge ? ' later' : '') + (booted && !opening ? ' enter' : ''); n.dataset.id = b.id; n.innerHTML = b.html; n._html = b.html; added = true; if (booted && !opening) n.addEventListener('animationend', function () { n.classList.remove('enter'); }); if (booted && !opening) setTimeout(function () { n.classList.remove('enter'); }, 700); }   // 动画没跑（窗口在后台）也不能一直停在看不见
      else if (n._html !== b.html) { var vid = n.querySelector('video'); if (sansTyped(n._html) === sansTyped(b.html)) n._html = b.html; else if (!(vid && !vid.paused)) { n.innerHTML = b.html; n._html = b.html; } }
      var want = prev ? prev.nextSibling : col.firstChild;
      if (n !== want) col.insertBefore(n, want);
      prev = n;
    });
    Array.prototype.slice.call(col.children).forEach(function (n) { if (!keep[n.dataset.id]) n.remove(); });
    // 同一个人连着说的几句平常话标成一组（.cont）：头像只留第一句；带卡片的（停下、报错、选项、提问、成片）照旧单独一块、带头像
    var lastSeat = ''; Array.prototype.forEach.call(col.children, function (n) { var v = n.firstElementChild, s = v && v.classList.contains('vi') && !v.querySelector('.card, .oops') ? v.dataset.seat : ''; n.classList.toggle('cont', !!s && s === lastSeat); lastSeat = s; });
    // 卡没重画、记着的字却换了（换到别的项目，两边的问题正好同号）：放回框里
    Array.prototype.forEach.call(col.querySelectorAll('[data-qin]'), function (i) { var v = typed[i.dataset.qin] || ''; if (i.value !== v) i.value = v; });
    // 重画或挪了位置会丢焦点：放回去，光标放回原处
    var qi = qFocus && document.querySelector('[data-qin="' + qFocus.id + '"]');
    if (qi && document.activeElement !== qi && !qi.disabled) { qi.focus({preventScroll: true}); try { qi.setSelectionRange(qFocus.at, qFocus.at); } catch (x) {} }
    if (added && opening) { toEnd(sc); requestAnimationFrame(function () { toEnd(sc); }); }
    else if (added && near) requestAnimationFrame(function () { if (Date.now() > pinUntil) sc.scrollTop = sc.scrollHeight; });
    if (edge > 0) settleBlocks(col);
    if (window.FilmChat) FilmChat.dress();   // 成片卡补上「开始审片」、定没定
  }
  // 只占着位置的那些段，从下往上趁空一批批排好；上面的变高变矮，浏览器自己让正看着的地方不动
  function settleBlocks(col) {
    var idle = window.requestIdleCallback || function (f) { return setTimeout(function () { f({timeRemaining: function () { return 8; }}); }, 16); };
    (function next() {
      idle(function (d) {
        if (!col.isConnected) return;
        var left = col.querySelectorAll('.blk.later'), i = left.length; if (!i) return;
        var end = Math.max(0, i - 10); while (i-- > end) { left[i].classList.remove('later'); left[i].style.containIntrinsicSize = ''; }
        next();
      }, {timeout: 400});
    })();
  }
  // 没有项目、或者项目里还没说过话，就是空对话；但要你点头的卡（复制确认、复制进度、退出确认、发布、后期）不等项目，有就进对话画出来
  function chatEmpty() {
    var said = !!(folder && snap) && (events.some(function (e) { return e.layer === 'chat'; }) || (snap.for_owner || []).length > 0 || !!snap.queued);
    return !said && !pending && !pendingFiles && !landing.some(function (x) { return x.folder === folder; }) && !noAiAsk && !copyAsk && !copyProg && !quitAsk && !pubCard && !pubLogin && !posts().length;
  }
  function mode() { return onboardState === 'new' || connectOpen || (OTH && OTH.stepOn()) ? 'connect' : chatEmpty() ? 'empty' : 'chat'; }   // OTH：选好 AI 后多问的那一步（into-others.js）
  // 首页：没有开着的项目、也没有要你点头的卡时就是新界面自己的首页（左上角小房子、左栏「+」都回到这里，不跳旧界面）。说一句就新建一个项目开工
  // started：读完后台、知道要开哪个项目以后才算。在那之前什么都不画，不先闪一下首页再跳进项目（从剪辑页回来时就是这样）
  var started = false;
  function isHome() { return started && !folder && mode() === 'empty'; }
  function paint() {
    var m = mode(), body = $('body'), home = isHome();
    var working = !!(snap && snap.project && snap.project.code === 'working');
    $('stage').classList.toggle('isempty', m === 'empty');
    $('stage').classList.toggle('ishome', home);
    $('main').classList.toggle('home', home);
    $('nav-home').classList.toggle('sel', home);
    $('homeBtn').classList.toggle('on', home);
    $('stage').classList.toggle('working', working);
    $('main').classList.toggle('bare', m === 'connect');
    $('dock').style.display = m === 'connect' ? 'none' : '';
    $('head').style.display = m === 'connect' ? 'none' : '';
    $('headT').textContent = folder ? (snap && snap.project && snap.project.name) || base(folder) : '';
    ['film-go', 'cut-go', 'previs-go'].forEach(function (id) { $(id).disabled = !folder; $(id).classList.toggle('off', !folder); $(id).dataset.tipK = folder ? (id === 'film-go' ? 'work.filmTip' : id === 'cut-go' ? 'work.cutTip' : 'work.previsTip') : 'work.noProj'; });
    $('cut-go').classList.toggle('busy', !!(workHit && workHit.kind === 'cut' && working));
    $('previs-go').classList.toggle('busy', !!(workHit && workHit.kind === 'previs' && working));
    if (m === 'connect') { if (body.dataset.mode !== 'connect' || body._sig !== aiSig()) { var kv = $('keyIn') && $('keyIn').value, kp = body._pick; formKeep(); body.innerHTML = connectHTML(); body._sig = aiSig(); formBack(); body._pick = ai.pick; if (kv && $('keyIn') && kp === ai.pick) $('keyIn').value = kv; } body.dataset.mode = 'connect'; }   // 别家装好、清单刷新时整页重画：还在同一家就把刚贴还没存的 Key 放回去（只在这个页面的内存里）
    else if (m === 'empty' && !started) { if (body.dataset.mode !== 'boot') body.innerHTML = ''; body.dataset.mode = 'boot'; }
    else if (home) {
      // 最近的项目变了只重画中间那块和输入框下面那块，上面的小组件位置不动
      var hk = homeKey();
      if (body.dataset.mode !== 'home') { body.innerHTML = homeHTML(); body._sig = hk; } else if (body._sig !== hk) { $('homeHero').innerHTML = heroHTML(); body._sig = hk; }
      var ft = $('homeFoot'); if (ft && ft._sig !== hk) { ft.innerHTML = footHTML(); ft._sig = hk; ft.hidden = false; }
      body.dataset.mode = 'home';
      if (window.LiteHome) LiteHome.mount();
      paintOut();
    }
    else if (m === 'empty') { if (body.dataset.mode !== 'empty') body.innerHTML = emptyHTML(); body.dataset.mode = 'empty'; }
    else paintChat();
    if (widgets) { widgets.mount(home ? $('homeWidgets') : null); if (home) widgets.push(); }
    if (!home && $('homeFoot') && !$('homeFoot').hidden) { $('homeFoot').hidden = true; $('homeFoot').innerHTML = ''; $('homeFoot')._sig = ''; }
    if (window.LiteHome) LiteHome.home(home || (!folder && (sending || copyAsk)));
    paintRail(); paintTeam(); paintPeek(working); paintSend(working); paintNudge(working); paintQuote(); paintAim(); paintSheet(); paintUpd(); paintQuota();
    $('classicHint').hidden = m === 'connect' || hintSeen();
  }
  // ── 主页：上面留给小组件，中间大字「小薇帮你办」（「小薇」用配色里的紫、带一个绿点），下面是输入框、里面轮播几句能说的话；
  // 旧界面首页上用得着的（最近的项目、打开文件夹）在大字下面。小组件以后加在 #homeWidgets 里 ──
  // 首页小组件（lite/widgets.js，标准在 plugins/widget/标准.md）：放在主页上面 #homeWidgets 那一条，第一个是软件自带的进度看板。
  // 小组件只拿到 recents 里每个项目的状态（开着的项目用最新快照），点了打开项目和左栏点一下走同一条路
  var widgets = window.LiteWidgets && L && L.widgets ? LiteWidgets.make({
    widgets: function () { return L.widgets('list'); }, remove: function (id) { return L.widgets('remove', {id: id}); },
    recents: function () { return recentsFull; }, current: function () { return folder; },
    live: function () { return folder && snap ? {folder: folder, state: snap.state || {}, project: snap.project, for_owner: snap.for_owner} : null; },
    open: function (f) { go(f); },
    fill: function (text) { var ta = $('say'); ta.value = text; ta.dispatchEvent(new Event('input')); ta.focus(); }, t: t
  }) : null;
  function homeKey() { return JSON.stringify([recents.slice(0, 3).map(function (r) { return [r.folder, r.name, r.from, r.made, !!(covers[r.folder] && covers[r.folder].url)]; }), ai.note, ai.applying, !!ai.wait['deepseek:metered'], aiConnected()]); }
  function homeHTML() {
    return '<div class="home"><section class="widgets" id="homeWidgets" aria-label="' + esc(t('home.widgets')) + '"></section><section class="outwork" id="homeOut" role="status" hidden></section><div class="hero' + (window.LiteHome ? ' hm-on' : '') + '" id="homeHero">' + heroHTML() + '</div></div>';
  }
  function heroHTML() { return '<h1><span class="who">' + esc(t('home.titleWho')) + '</span>' + esc(t('home.titleRest')) + '<span class="dot" aria-hidden="true"></span></h1>'; }
  // 输入框下面那一块（index.html 的 #homeFoot，写在输入框后面）：四个模式、这个模式的预设卡（home-modes.js，两块都是空槽位，由 LiteHome.mount() 画）、打开文件夹那一排。
  // 页面里的次序和画面一样，按 Tab 从输入框接着就到它们
  function footHTML() {
    var rec = recents.slice(0, 3).map(function (r) {
      return '<button class="rchip" data-proj="' + esc(r.folder) + '" data-tip="' + esc(r.name) + '">' + tileOf(r) + '<span class="nm">' + esc(r.name) + '</span>' + (r.from ? '<span class="src">' + esc(fromText(r)) + '</span>' : '') + '</button>';
    }).join('');
    return (window.LiteHome ? '<div class="hm-top" id="hmTop"></div><div class="hm-below" id="hmBelow"></div>' : '') +
      '<div class="hacts"><button class="btn soft sm" id="homeOpen" data-act="openfolder" data-tip-k="home.openTip">' + I.folder + esc(t('home.open')) + '</button><button class="btn soft sm" id="homeViola" data-act="openviola" data-tip-k="vp.openTip">' + esc(t('vp.open')) + '</button>' +
      (aiConnected() ? '' : homeKeyButton()) + (rec ? '<span class="rl">' + esc(t('home.recent')) + '</span><div class="recent" id="homeRecent">' + rec + '</div>' : '') + '</div>' +
      (ai.note && !ai.noteBad ? '<div class="note">' + I.check + '<span>' + esc(ai.note) + '</span>' + (ai.note === t('home.key.next') ? '' : '<button class="link" data-act="aisheet">' + esc(t('ai.change')) + '</button>') + '</div>' : '');
  }
  function goHome() { noAiAsk = null; use(null); leaveConnect(); paint(); $('say').focus(); }
  function leaveConnect() { connectOpen = false; connectBack = null; }   // 从接 AI 那一页去了别处：话和素材留在原来那个项目里，接好了也不替用户接着发
  // 选一个文件夹打开：回 true 开好了、false 没选（取消）；开不了就抛错，调用的地方照实说（和旧界面 renderer.js 的 openFolder 同样回法，接入引导里「打开已有文件夹」等它）
  function pickFolder() {
    return C.selectProject().then(function (v) { return v && v.folderChoice ? folderChoice(v.folderChoice) : v; }).then(function (v) {
      if (!v || !v.folder) return false;
      if (v.sourceNotice && v.sourceNotice.notice) show(v.sourceNotice.notice);
      readRecents().then(paint); use(v.folder); return true;
    });
  }
  function openFolder() { pickFolder().catch(function (e) { show(t('lite.fail') + why(e)); }); }
  // 选的文件夹还不是项目：问在它旁边新建项目（引用素材），还是直接把它当项目（旧界面 ui/onboard.js 的 folderChoice 同一件事，答复交给同一个 creator.confirmFolder）
  function folderChoice(c) {
    return new Promise(function (resolve, reject) {
      var d = document.createElement('dialog'); d.className = 'pickdlg';
      d.innerHTML = '<h2>' + esc(t('home.pickTitle')) + '</h2><p class="path"><span>' + esc(t('home.pickPath')) + '</span><bdi>' + esc(c.path) + '</bdi></p>' +
        '<button class="popt main" data-mode="side"><span class="nm">' + esc(t('home.pickSide')) + '</span><span class="ds">' + esc(t('home.pickSideSub')) + '</span><span class="ds"><b>' + esc(t('home.pickWhere')) + '</b> <bdi>' + esc(c.side) + '</bdi></span></button>' +
        '<button class="popt" data-mode="direct"><span class="nm">' + esc(t('home.pickDirect')) + '</span><span class="ds">' + esc(t('home.pickDirectSub')) + '</span></button>' +
        '<div class="acts"><span class="st" role="status"></span><button class="btn soft sm" data-mode="cancel" autofocus>' + esc(t('home.pickCancel')) + '</button></div>';
      var busy = false;
      function finish(m) {
        if (busy) return; busy = true;
        Array.prototype.forEach.call(d.querySelectorAll('button'), function (b) { b.disabled = true; });
        if (m !== 'cancel') d.querySelector('.st').textContent = t('home.opening');
        C.confirmFolder(c.id, m).then(resolve, reject).then(function () { d.close(); d.remove(); });
      }
      d.addEventListener('click', function (e) { var b = e.target.closest('[data-mode]'); if (b) finish(b.dataset.mode); });
      d.oncancel = function (e) { e.preventDefault(); finish('cancel'); };
      // 打开时焦点放在「取消」上：一按回车不会替用户建文件夹
      document.body.appendChild(d); d.showModal(); d.querySelector('[data-mode=cancel]').focus();
    });
  }
  // 主页输入框空着时一直轮播几句能说的话（像有人在打字）；打了字就停，清空又接着播。显示哪句、打到第几个字按钟算（say-loop.js），定时器被放慢也照样换句
  var says = [], sayFrom = Date.now();
  function sayList() { if (!says.length) for (var i = 1; i <= 9; i++) { var k = 'home.say.' + i; if (Object.prototype.hasOwnProperty.call(TX, k) && TX[k]) says.push(TX[k]); } return says; }
  function sayTick() {
    var list = sayList(), ta = $('say');
    if (!isHome() || !list.length || ta.value || !window.LiteSay) return;
    var calm = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches), s = window.LiteSay.at(list, Date.now() - sayFrom, calm);
    if (ta.placeholder !== s) ta.placeholder = s;
  }
  // 换回完整界面：左栏常驻一个按钮；第一次进新界面在它旁边说一句，点「知道了」或点过按钮就不再说（只记在本机这个窗口的存储里，记不住就每次说）
  var HINT = 'lite-classic-hint-seen';
  function hintSeen() { try { return localStorage.getItem(HINT) === '1'; } catch (e) { return false; } }
  function hintDone() { try { localStorage.setItem(HINT, '1'); } catch (e) {} $('classicHint').hidden = true; }
  // 这一句浮在左上角一直不走、压着东西。现在放进标题栏、紧挨在「换回旧界面」右边（字里的「左边」指它），标题栏左边怎么排都跟着这颗按钮；
  // 除了点「知道了」、点「换回旧界面」，在新界面里第一次说话、加素材也算看过了（submit 里）：开始用了说明这一句已经在眼前挂过，再挂着只占地方
  (function () { var b = $('classicBtn'), h = $('classicHint'); if (b && h) b.parentNode.insertBefore(h, b.nextSibling); })();
  function emptyHTML() {
    return '<div class="centre"><div class="tray"><div class="sit">' + faceImg(face('viola', 'idle', 'b')) + '</div><h1>' + esc(t('empty.title')) + '</h1><p class="sub">' + esc(t('empty.sub')) + '</p>' +
      '<div class="acts"><button class="btn lime big" data-act="pickfiles"><svg class="ic" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>' + esc(t('composer.add')) + '</button></div></div>' +
      (ai.note && !ai.noteBad ? '<div class="note">' + I.check + '<span>' + esc(ai.note) + '</span>' + (ai.note === t('home.key.next') ? '' : '<button class="link" data-act="aisheet">' + esc(t('ai.change')) + '</button>') + '</div>' : '') + '</div>';
  }
  // 输入框上沿坐着的 Viola 和她头上的那一句（原型 peekState）：来自 Viola 这一席的真状态
  // 用户最后一句之后，成员交回的话里带着时间线（时间线/ 下的 .json）或视频：这一轮真剪过
  function cutDone() {
    var chat = events.filter(function (e) { return e.layer === 'chat'; }), lastOwner = -1, requests = 0;
    chat.forEach(function (e, i) { if (newAsk(e)) { lastOwner = i; requests++; } });
    return chat.slice(lastOwner + 1).some(function (e) {
      if (e.seat === 'owner' || e.kind === 'ask' || e.audience === 'team' || !coversRequest(e, chat[lastOwner], requests)) return false;
      var paths = (e.files || []).map(function (f) { return String(f).replace(/\\/g, '/'); }).filter(function (f) { return f.charAt(0) !== '.'; });
      return !!pickFilm(paths.filter(function (f) { return VIDEO.test(f); }), e.text) || paths.some(function (f) { return /^时间线\/[^/]+\.json$/i.test(f); });
    });
  }
  function paintPeek(working) {
    var v = seatsList().filter(function (s) { return s.viola; })[0], ps = null;
    if (mode() === 'chat' && v) {
      var lk = look(v);
      // 头上那一句只说真在做、真做了的事（只问答也写「剪好了」）：交了素材才说「正在看素材」；干活时说后台报的在做什么，
      // 后台还没报、时间线正在被写才说「正在剪」，别的时候不说；做完了，这一轮交回的东西里真有时间线或视频才说「剪好了」，只是答话就不说
      if (pending || pendingFiles) ps = {img: 'idle', say: pendingFiles ? t('peek.look') : '', cls: 'work'};
      else if (snap.queued && !working) ps = {img: 'idle', say: t('peek.queue'), cls: 'wait'};
      else if (lk.st === 'stuck') ps = {img: 'err', say: t('peek.stuck'), cls: 'stuck'};
      else if ((snap.for_owner || []).length && !working) ps = {img: 'you', say: t('peek.wait'), cls: 'wait'};
      else if (working) ps = {img: lk.st === 'work' ? 'work' : lk.img, say: v.code !== 'idle' && safeLine(v.doing, '') ? clip(safeLine(v.doing, ''), 18) : workHit && workHit.kind === 'cut' ? t('peek.work') : '', cls: 'work'};
      else if (lk.st === 'done') ps = {img: 'done', say: cutDone() ? t('peek.done') : ''};
      else ps = {img: 'idle', say: ''};
    }
    var peek = $('peek'), bub = $('bubble');
    if (ps) { peek.className = 'peek ' + (ps.cls || ''); var u = face('viola', ps.img); if (u && $('peekImg').getAttribute('src') !== u) $('peekImg').src = u; } else peek.className = 'peek hide';
    $('dock').classList.toggle('haspeek', !!ps);
    if (ps && ps.say) { bub.className = 'say ' + (ps.cls || ''); $('now').textContent = ps.say; } else { bub.className = 'say hide'; $('now').textContent = ''; }
  }
  // 引导用户开口：成员说完、没有等你回答的、输入框空着时，输入框上面放两三句能直接点的话（点了就当用户说的发出去）
  // 出错了给「接着做」；成片交回了给常见的改法和「下一步做什么」；别的时候给「下一步做什么」（让 Viola 给几种做法，用户点就行）
  var NUDGE = {go: ['nudge.go', 'nudge.goSay'], shorter: ['nudge.shorter', 'nudge.shorterSay'], subs: ['nudge.subs', 'nudge.subsSay'], next: ['nudge.next', 'nudge.nextSay']};
  function nudges(working) {
    if (mode() !== 'chat' || !folder || !snap || working || sending || pending || noAiAsk || quoting || $('say').value.trim() || staging().length || (snap.for_owner || []).length || copyAsk || copyProg || quitAsk || pubCard || posts().length) return [];
    var last = null; events.forEach(function (e) { if (e.layer === 'chat' && e.audience !== 'team') last = e; });
    if (!last || last.seat === 'owner') return [];
    var err = viewOf(last.text, last.seat).err;
    if (err === 'noai') return [];
    if (err) return ['go'];
    return (last.files || []).some(function (f) { return VIDEO.test(f) && f.charAt(0) !== '.'; }) ? ['shorter', 'subs', 'next'] : ['next'];
  }
  function paintNudge(working) {
    var html = nudges(working).map(function (k) { return '<button class="nchip" data-act="nudge" data-k="' + k + '">' + esc(t(NUDGE[k][0])) + '</button>'; }).join('');
    if ($('nudge')._html !== html) { $('nudge').innerHTML = html; $('nudge')._html = html; }
  }
  function paintQuote() {
    $('quote').classList.toggle('hide', !quoting || sending && !!flight && flight.quote === quoting);
    $('quote').querySelector('.qx').setAttribute('aria-label', t('quote.cancel'));
    $('quoteT').textContent = quoting ? t('quote.chip', {name: quoting.name, text: quoting.text}) : '';
  }
  // 框里有字、又有问题开着：写清这句话会拿去回答哪一条，还是当普通的话发。认的是 target，和点了发送以后走的是同一个
  function paintAim() {
    var text = $('say').value.trim(), qs = text ? openQs() : [], n = qs.length === 1 && qs[0].listen ? 0 : qs.length, q = target(text), s = q ? t('aim.to', {text: clip(flat(viewOf(q.lead || q.text).main), 80)}) : n ? t(n === 1 ? 'aim.one' : 'aim.many') : '';
    $('aim').classList.toggle('hide', !s); $('aim').classList.toggle('plain', !q);
    $('aim').querySelector('.qx').setAttribute('aria-label', t('aim.cancel'));
    if ($('aimT').textContent !== s) $('aimT').textContent = s;
  }
  function copyText(s) {
    function old() { var ta = document.createElement('textarea'); ta.value = s; ta.setAttribute('readonly', ''); ta.style.cssText = 'position:fixed;left:-9999px;top:0'; document.body.appendChild(ta); ta.select(); var ok = false; try { ok = document.execCommand('copy'); } catch (e) {} ta.remove(); if (!ok) throw Error(t('msg.copyFail')); }
    try { return navigator.clipboard.writeText(s).catch(old); } catch (e) { return Promise.resolve().then(old); }
  }
  function said(id) { return events.filter(function (e) { return String(e.id) === String(id); })[0]; }
  // 发完一句，这颗按钮就换成「停下」：连点的第二、第三下会落在它上面。眼前这个项目自己这句，按下后三秒里、刚交完的 0.8 秒里不当成要停；
  // 别的项目、首页在交的，和这里的成员没关系，不挡
  function stopHeld() { return !!flight && flight.here && Date.now() - (sending ? flight.at : freeAt) < (sending ? 3000 : 800); }
  function paintSend(working) {
    var send = $('send'), has = !!$('say').value.trim() || !!waiting().length; paintStaged();
    if (!isHome() || !sayList().length) { var hint = working ? t('composer.placeholderWork') : t('composer.placeholder'); if ($('say').placeholder !== hint) $('say').placeholder = hint; }
    else sayTick();   // 一进主页就是轮播的话，不先露出对话里那句
    var ending = !!(folder && outStop[folder]) && !has;   // 在首页按了「停下」又点进来：停住以前这里也写着正在停
    var key = ending ? 'ending' : working && !has && !stopHeld() ? 'stop' : has && !sending ? 'go' : 'idle';
    send.disabled = ending || sending && key !== 'stop';   // 上一句还在交：要发新话就灰着，字留在框里；「停下」不管别处在不在交都给
    if (send.dataset.k === key) return; send.dataset.k = key;
    if (ending) { send.className = 'send stop'; send.innerHTML = I.stop + '<span>' + esc(t('mp.stopping')) + '</span>'; send.setAttribute('aria-label', t('mp.stopping')); send.dataset.tipK = 'composer.stopTip'; return; }
    if (key === 'stop') { send.className = 'send stop'; send.innerHTML = I.stop + '<span>' + esc(t('composer.stop')) + '</span>'; send.setAttribute('aria-label', t('composer.stop')); send.dataset.tipK = 'composer.stopTip'; }
    else { send.className = 'send' + (has ? '' : ' idle'); send.innerHTML = I.up; send.setAttribute('aria-label', t('composer.send')); send.dataset.tipK = 'composer.send'; }
  }
  // 项目的小图：项目里第一条带画面的素材（主进程 lite-host 的 cover 挑、取图），没有就留空白。取过的 30 秒内不再问
  function thumbOf(f) {
    var c = covers[f];
    if (L.cover && (!c || !c.busy && Date.now() - c.at > 30000)) {
      covers[f] = {url: c ? c.url : null, at: Date.now(), busy: true};
      L.cover(f).then(function (u) { var old = covers[f].url; covers[f] = {url: typeof u === 'string' ? u : null, at: Date.now()}; if (old !== covers[f].url) paintRail(); },
        function () { covers[f] = {url: null, at: Date.now()}; });
    }
    return c && c.url ? '<img alt="" src="' + esc(c.url) + '">' : '';
  }
  // 项目图块：有画面就是那张小图，没有就是项目名的第一个字（和旧界面左栏一样）
  // 别的 AI 建的标「来自」，用户自己建、别的 AI 接着做过的标「接着做过」（agent-link.cjs）
  function fromText(r) { return t(r.made ? 'home.from' : 'home.carried', {who: r.from}); }
  // 别的 AI 软件叫小薇的成员开了工：名字是那家软件自己报的，没报就不写名字（headless/link.py）
  function outText(key, who, more) { return t(who ? key : key + 'NoName', Object.assign({who: who}, more)); }
  function outNames(r) { return (r && r.out && r.out.names || 'Viola').replace(/([A-Za-z0-9])$/, '$1 '); }   // 英文名字和后面的中文之间留一格
  var outStop = {};   // 首页那一行按了「停下」、还没停住的项目：{folder: 按下去时的那一行}。活换到窗口里的那几秒项目看着是停的，这一行照样留着
  function outRows() { return recents.map(function (r) { return outStop[r.folder] || r; }).filter(function (r) { return r.out; }); }
  function outHTML() {
    return outRows().map(function (r) {
      var line = outText('out.home', r.out.who, {project: r.name, names: outNames(r)}), off = !!outStop[r.folder];
      return '<div class="outrow"><span class="dot work"></span><button class="outgo" data-proj="' + esc(r.folder) + '">' + esc(line) + '</button><button class="btn soft sm" data-act="outstop" data-f="' + esc(r.folder) + '"' + (off ? ' disabled' : '') + '>' + esc(t(off ? 'mp.stopping' : 'composer.stop')) + '</button></div>';
    }).join('');
  }
  function paintOut() { var n = $('homeOut'), h = n ? outHTML() : ''; if (n && n._html !== h) { n.innerHTML = h; n._html = h; n.hidden = !h; } }
  function tileOf(r) { var img = thumbOf(r.folder); return '<span class="rp-tile' + (img ? ' pic' : '') + '">' + (img || esc(Array.from(String(r.name || '').trim())[0] || '·')) + '</span>'; }
  function paintRail() {
    var html = recents.map(function (r) {
      var p = pills[r.folder], dot = p ? '<span class="dot ' + p + '"></span>' : '';
      return '<button class="rp-item' + (r.folder === folder ? ' sel' : '') + '" data-proj="' + esc(r.folder) + '" data-tip="' + esc(r.name + (r.from ? ' · ' + fromText(r) : '') + (p ? '：' + t('rail.tip.' + p) : '')) + '">' +
        tileOf(r) + dot + '<span class="rp-lb">' + esc(r.name) + '</span></button>';
    }).join('');
    if ($('projList')._html !== html) { $('projList').innerHTML = html; $('projList')._html = html; }
    if (isHome() && $('body').dataset.mode === 'home' && $('body')._sig !== homeKey()) paint();   // 主页上的最近项目跟着左栏变
  }
  // 右边的团队工牌：谁在、各自在干什么、手上的活是谁交来的（数据来自 state.seats 和成员之间的对话层）
  function teamModel() {
    var chat = events.filter(function (e) { return e.layer === 'chat' && e.audience === 'team'; }), answered = {};
    chat.forEach(function (e) { if (e.re != null) answered[e.re] = true; });
    return seatsList().map(function (s) {
      var lk = look(s), from = null;
      chat.forEach(function (e) { if (e.kind === 'ask' && e.to === s.seat && !answered[e.msg]) from = {who: e.seat}; });
      var bar = window.BadgeWall ? window.BadgeWall.formatModelBar(s.base, s.model, bases) : {modelLabel: s.model};
      var doing = lk.st === 'idle' ? (s.viola ? t('team.idleViola') : t('team.idle')) : safeLine(s.doing, t('team.st.' + lk.st));
      var line = window.LiteMembers ? window.LiteMembers.line(s) : {text: bar.modelLabel || '', model: bar.modelLabel || '', lv: ''};   // 模型 · 思考档（成员面板 members.js 定的写法）
      return {seat: s.seat, name: s.name || nameOf(s.seat), role: clip(roleOf(s.seat), 8), st: lk.st, img: lk.img, doing: clip(doing, 30), from: from, model: line.text, mdl: line.model, lv: line.lv, can: !!(C.seat && window.LiteMembers)};
    });
  }
  function paintTeam() {
    var el = $('team');
    if (mode() === 'connect') { el.innerHTML = ''; el._key = ''; return; }
    var list = folder && snap ? teamModel() : [], key = JSON.stringify(list) + '|' + teamOpen + '|' + !!pack;
    if (el._key === key) return; el._key = key;
    // 整栏重画：焦点在哪张工牌、哪颗按钮上，画完放回去；展开、收起时那颗按钮没了，落到「收起」或「展开」上
    var had = document.activeElement, inTeam = !!had && had !== el && !!el.contains && el.contains(had), badge = inTeam && had.dataset.seat, act = inTeam && had.dataset.act;
    el.classList.toggle('open', teamOpen);
    el.innerHTML = '<div class="th"><b>' + esc(t('team.title')) + '</b><span>' + esc(t('team.count', {n: list.length})) + '</span><button class="tclose" data-act="teamclose">' + esc(t('team.close')) + '</button></div>' +
      (folder ? '' : '<div class="sub">' + esc(t('team.defaultSub')) + '</div>') +
      '<button class="topen" data-act="teamopen" data-tip-k="team.open" aria-label="' + esc(t('team.open')) + '">' + I.team + '</button>' +
      '<div class="list">' + list.map(function (x) {
        // 整张工牌是一个按钮：点开成员面板换模型、思考档（members.js）；收成一排小人时也一样，悬停提示里带着模型和档
        var open = x.can && window.LiteMembers.isOpen(x.seat), tip = x.name + '：' + t('team.st.' + x.st) + '，' + x.doing + (x.model ? ' · ' + x.model : '');
        return '<div class="badge ' + x.st + '" data-seat="' + esc(x.seat) + '" data-tip="' + esc(tip) + '"' +
          (x.can ? ' data-act="member" role="button" tabindex="0" aria-haspopup="dialog" aria-expanded="' + open + '" aria-label="' + esc(t('mp.open', {name: x.name}) + '，' + x.model) + '"' : '') + '><span class="fg"' + bg(face(x.seat, x.img)) + '></span><span class="sd"></span>' +
          '<div class="nm">' + esc(x.name) + (x.role ? '<span class="role">' + esc(x.role) + '</span>' : '') + '</div><span class="chip ' + x.st + '"><i></i>' + esc(t('team.st.' + x.st)) + '</span>' +
          '<div class="dg">' + esc(x.doing) + '</div>' + (x.from ? '<div class="askedby">' + esc(t('team.fromPlain', {who: nameOf(x.from.who)})) + '</div>' : '') +
          '<div class="md"><span class="mn">' + esc(x.mdl) + '</span>' + (x.lv ? '<span class="lv">' + esc(x.lv) + '</span>' : '') + (x.can ? I.chev : '') + '</div></div>';
      }).join('') + '</div>';
    if (inTeam) { var back = badge ? Array.prototype.filter.call(el.querySelectorAll('.badge'), function (b) { return b.dataset.seat === badge; })[0] : el.querySelector(teamOpen ? '.tclose' : act === 'teamclose' ? '.topen' : '[data-act="' + act + '"]'); if (back) back.focus({preventScroll: true}); }
    if (window.LiteMembers) window.LiteMembers.refresh();
  }

  // ── 选 AI（第一次打开是整页，之后在设置里换）。清单：creator.onboard('scan',{all:true}) 经 LiteAiList 整理；套餐和 API 分两组，每种付费方式一个 ──
  // 三行：电脑上装好、自己配好了的程序（有才画，排最前）、有会员或套餐的、按量付费（最右边是「其他」）
  function chips() {
    var own = [], subs = [], keys = [], more = [];
    ((ai.data && ai.data.items) || []).forEach(function (it) {
      if (it.group === 'harness') own.push({it: it, way: null, id: it.id});
      else if (it.group === 'custom') more.push({it: it, way: null, id: it.id});
      else if (it.ways && it.ways.length) it.ways.forEach(function (w) { (w.kind === 'metered' ? keys : subs).push({it: it, way: w, id: it.id + ':' + w.kind}); });
      else if (it.group !== 'other') subs.push({it: it, way: null, id: it.id});
    });
    keys = keys.concat(more);
    return {own: own, subs: subs, keys: keys, all: own.concat(subs, keys)};
  }
  function current(c) {
    var cur = ai.data && ai.data.current && ai.data.current.viola; if (!cur || !cur.base || !c.it.id) return false;
    if (c.it.group === 'harness') return String(cur.base) === (c.it.id.indexOf('own-') === 0 ? c.it.id.slice(4) : c.it.id);   // 只认同一个底座，别把 opencode_key 当成 OpenCode
    if (c.it.group === 'custom') return (c.it.routes || []).some(function (r) { return String(cur.model || '').indexOf(r.id + '/') === 0; });
    return String(cur.base).toLowerCase().indexOf(c.it.id) >= 0;
  }
  function pickedChip(cs) { return cs.all.filter(function (c) { return c.id === ai.pick; })[0] || cs.all.filter(function (c) { return (c.way || c.it).state === 'ready'; })[0] || cs.keys.filter(function (c) { return c.it.id === 'deepseek'; })[0] || cs.all[0]; }
  function aiSig() { return JSON.stringify([ai.look, ai.asking, ai.data && ai.data.items, ai.pick, ai.scans > 0, ai.scanText, ai.applying, ai.job, ai.wait, ai.said, ai.warn, ai.note, ai.noteBad, ai.whyOpen, ai.models, OTH && OTH.sig()]); }
  // 本机 AI（Claude、ChatGPT、Gemini）没认出来或用不了时那一块：一句为什么（按实际情况）、一个补上的按钮和「再看一眼」、一块收起的「为什么没认出来？」
  // （软件找的是哪个程序、按顺序找过哪些地方、各处的结果、几条常见情况）。数据是 scan 回的 diag（shell/onboard_host.py 的 diag）
  var AI_SOURCES = ['own', 'remembered', 'path', 'login', 'places', 'carried', 'managers', 'registry', 'start-menu', 'bundled'];
  function aiWhy(it) {
    if (it.state === 'unseen') return '<div class="small" style="color:var(--text)">' + esc(t('ai.why.unseen', {name: it.title})) + '</div><div class="row"><button class="btn lime" data-act="ailook">' + esc(t('ai.lookOne', {name: it.title})) + '</button></div>';   // 用户没点头让找：点了只看这一家
    var g = it.diag || {}, prog = g.title || it.title, seen = (g.seen || [])[0], bad = (g.failed || [])[0], st = it.state, fix = it.id;
    var say = st === 'broken' ? t('ai.why.broken', {program: prog, why: bad ? bad.why : ''}) : st === 'signed-out' ? t('ai.why.login', {program: prog, where: t('ai.where.' + fix)})
      : st === 'api-key' ? t('ai.why.apiKey') : st === 'unknown' ? t('ai.why.unknown', {program: prog, where: t('ai.where.' + fix)})
      : seen ? t('ai.why.seen', {app: seen.title, program: prog, name: it.title}) : t('ai.why.none', {program: prog, name: it.title});
    var h = '<div class="small" style="color:var(--text)">' + esc(t('ai.need.' + fix)) + '</div><div class="small" style="color:var(--text)">' + esc(say) + '</div>';
    if (it.action === 'open') h += '<div class="small">' + esc(t('ai.fix.' + fix)) + '</div><div class="row"><button class="btn lime sm" data-act="aigo">' + I.open + esc(t('ai.fixBtn.' + fix)) + '</button><button class="btn soft sm" data-act="ailook">' + esc(t('ai.lookAgain')) + '</button></div>';
    else h += '<div class="row"><button class="btn lime" data-act="ailook">' + esc(t('ai.lookAgain')) + '</button></div>';
    if (!g.looked || (st !== 'missing' && st !== 'broken')) return h;   // 找到了、只是没登录或用的是 Key：不出「为什么没认出来？」
    h += '<div class="more aiwhy"><button class="link" data-act="aiwhy" aria-expanded="' + (ai.whyOpen ? 'true' : 'false') + '">' + esc(t('ai.whyTitle')) + '</button>';
    if (!ai.whyOpen) return h + '</div>';
    var rows = g.looked.filter(function (l) { return AI_SOURCES.indexOf(l.code) >= 0; }).map(function (l) {
      var res = l.hit ? (g.found ? t('ai.res.hit', {where: g.found.where}) : t('ai.res.hitBad')) : t('ai.res.miss');
      return '<li><span class="src">' + esc(t('ai.src.' + l.code)) + '</span>' + (l.at && l.at.length ? '<span class="at">' + esc(l.at.map(function (a) { return a.indexOf('store:') === 0 ? t('ai.atStore', {app: a.slice(6)}) : a; }).join('、')) + '</span>' : '') + '<span class="res' + (l.hit ? ' hit' : '') + '">' + esc(res) + '</span></li>';
    }).join('');
    var fails = (g.failed || []).map(function (f) { return '<li>' + esc(t('ai.res.failed', {where: f.where, why: f.why})) + '</li>'; }).join('');
    var seens = (g.seen || []).map(function (s) { return '<li>' + esc(t('ai.res.seen', {app: s.title, program: prog})) + '</li>'; }).join('');
    return h + '<div class="whybox"><div>' + esc(t('ai.whyLook', {program: g.program || prog})) + '</div><ol class="looked">' + rows + '</ol>' + (fails || seens ? '<ul class="found">' + fails + seens + '</ul>' : '') +
      '<div>' + esc(t('ai.pickHint', {program: g.program || prog})) + '</div><div class="row"><button class="btn soft sm" data-act="aipick">' + esc(t('ai.pickFile')) + '</button></div>' +
      '<div class="faqt">' + esc(t('ai.faq.title')) + '</div><ul class="faq"><li>' + esc(t('ai.faq.1')) + '</li><li>' + esc(t('ai.faq.2')) + '</li><li>' + esc(t('ai.faq.3')) + '</li><li>' + esc(t('ai.faq.4')) + '</li></ul></div></div>';
  }
  // 「其他」：存好的、能用的那几条各一个「用它」；下面一张表（接口地址、API Key、模型名），用 OpenCode 跑、按量付费。Key 只在框里，不进页面的字和状态
  function customHTML(it) {
    var h = '', prog = it.program || {};
    (it.routes || []).forEach(function (r) {
      var label = r.host + (r.model ? ' · ' + r.model : '');
      h += r.usable ? '<div class="row customrow"><span class="small" style="color:var(--text)">' + esc(label) + '</span><button class="btn lime sm" data-act="aiuseroute" data-v="' + esc(r.id) + '">' + esc(t('ai.useNow', {name: r.host})) + '</button></div>'
        : '<div class="row customrow"><span class="small">' + esc(label) + '</span><span class="small">' + esc(r.why || '') + '</span></div>';
    });
    h += '<div class="small" style="color:var(--text)">' + esc(t('ai.custom.intro')) + '</div>' + (prog.installed === false ? '<div class="small">' + esc(ai.look === true ? t('ai.custom.install', {mb: prog.sizeMB || ''}) : t('ai.st.appKeyUnseen', {name: 'OpenCode'})) + '</div>' : '');
    h += '<label class="keybox"><input id="customUrl" type="url" autocomplete="off" spellcheck="false" placeholder="' + esc(t('ai.custom.url')) + '" value="' + esc(ai.form.url) + '"></label>' +
      '<label class="keybox">' + I.lock + '<input id="customKey" type="password" autocomplete="off" spellcheck="false" placeholder="' + esc(t('ai.custom.key')) + '"></label>' +
      '<label class="keybox"><input id="customModel" type="text" autocomplete="off" spellcheck="false" list="customModels" placeholder="' + esc(t('ai.custom.model')) + '" value="' + esc(ai.form.model) + '"></label>' +
      (ai.models && ai.models.length ? '<datalist id="customModels">' + ai.models.map(function (m) { return '<option value="' + esc(m) + '"></option>'; }).join('') + '</datalist>' : '') +
      '<div class="row"><button class="btn lime sm" data-act="aicustom">' + esc(t('ai.custom.save')) + '</button></div>';
    return h;
  }
  // 重画前记下「其他」那张表填了什么（Key 只留在这个页面的内存里），重画后放回去
  function formKeep() {   // 试过一次的 Key 跟着那个地址：地址改了、Key 没重填，就清掉 Key 和列出来的模型，不把它交给另一家
    var had = ai.form.key; ['url', 'model'].forEach(function (k) { var el = $('custom' + k[0].toUpperCase() + k.slice(1)); if (el) ai.form[k] = el.value; }); var key = $('customKey'); if (key) ai.form.key = key.value;
    if (ai.form.keyUrl && ai.form.key !== had) ai.form.keyUrl = '';   // 用户重填了 Key：不再跟着旧地址（重画时再收一遍也不会把它清掉）
    else if (ai.form.keyUrl && ai.form.url.trim() !== ai.form.keyUrl) { ai.form.key = ''; ai.form.keyUrl = ''; ai.models = []; if (key) key.value = ''; }
  }
  function formBack() { var key = $('customKey'); if (key && ai.form.key) key.value = ai.form.key; }
  // 用户还没答过让不让看电脑上装的 AI：先给两个选择，点了才找
  function askHTML() {
    function way(act, cls, name, tip) { return '<div class="askway"><button class="btn ' + cls + '" data-act="' + act + '"' + (ai.asking ? ' disabled' : '') + '>' + esc(t(name)) + '</button><span class="small">' + esc(t(tip)) + '</span></div>'; }
    return '<div class="aiask"><div class="small" style="color:var(--text)">' + esc(t('ai.ask.say')) + '</div><div class="askways">' + way('aifind', 'lime', 'ai.ask.find', 'ai.ask.findTip') + way('aiself', 'soft', 'ai.ask.key', 'ai.ask.keyTip') + '</div>' +
      (ai.note && ai.noteBad ? '<div class="keystate bad" role="alert">' + esc(ai.note) + '</div>' : '') + '</div>';
  }
  function aiAnswer(yes) {
    if (ai.asking) return;
    ai.asking = true; ai.note = ''; ai.noteBad = false; paint();
    return C.onboard('look', {look: yes}).then(function () {
      ai.asking = false; ai.look = yes; ai.also = []; ai.pick = yes ? null : 'deepseek:metered';
      refreshBases(); quotaLoad();   // 成员能选的 AI、额度都照新的回答重查
      return aiScan();
    }, function () { ai.asking = false; ai.note = t('ai.ask.fail'); ai.noteBad = true; paint(); });
  }
  // 接没接过、答没答过，一起从后台读
  function readStatus() { return C.onboard('status').then(function (st) { onboardState = st && st.state; var was = ai.look; ai.look = st && typeof st.look === 'boolean' ? st.look : null; if (was !== ai.look) ai.also = []; }, function () {}); }
  function pickerHTML(ctx) {
    if (ai.look === null && ctx === 'tray') return askHTML();
    return (ai.look === null ? askHTML() : ai.look === false ? '<div class="asklater"><button class="link" data-act="aifind"' + (ai.asking ? ' disabled' : '') + '>' + esc(t('ai.ask.later')) + '</button></div>' : '') + listHTML(ctx);
  }
  function listHTML(ctx) {
    if (!ai.data && !ai.scans && ai.noteBad) return '<div class="keystate bad">' + esc(ai.note) + '</div><div class="row"><button class="btn soft sm" data-act="aiscan">' + esc(t('ai.lookAgain')) + '</button></div>';   // 读清单出错：照实说，给一个再看一眼
    if (!ai.data) return '<div class="keystate"><span class="spin"></span>' + esc(t('lite.aiFinding')) + '</div>';
    var cs = chips(), pick = pickedChip(cs);
    function chip(c) {
      var w = c.way || c.it, name = c.it.group === 'custom' ? t('ai.other') : c.it.title;
      return '<button class="aichip ' + (pick && c.id === pick.id ? 'on' : '') + '" data-act="pickai" data-v="' + esc(c.id) + '"><span class="mono">' + esc(c.it.group === 'custom' ? '+' : Array.from(name)[0]) + '</span>' + esc(name) +
        (w.state === 'ready' ? '<span class="sd ready"></span>' : w.state === 'signed-out' ? '<span class="sd login"></span>' : '') +
        (ctx === 'sheet' && current(c) ? '<span class="rec cur">' + esc(t('ai.current')) + '</span>' : '') + '</button>';   // DeepSeek 后面不写「推荐」
    }
    var d = '';
    if (pick) {
      var w = pick.way || pick.it, nm = pick.it.group === 'custom' ? t('ai.other') : pick.it.title + (pick.way ? ' ' + pick.way.name : ''), act = w.action, kw = ai.warn[pick.id] || '', mine = ai.job && ai.job.chip === pick.id, wait = ai.wait[pick.id];
      d = '<div class="hl"><b>' + esc(nm) + '</b></div>';
      if (pick.it.id === 'codebuddy') d += '<div class="keystate warn">' + esc(t('ai.codebuddyNote')) + '</div>';
      if (mine) d += '<div class="keystate"><span class="spin"></span>' + esc(ai.job.text) + '</div><div class="row"><button class="btn soft sm" data-act="aicancel">' + esc(t(ai.job.kind === 'login' ? 'ai.cancelLogin' : 'ai.cancelInstall')) + '</button></div>';   // 装错了、不想等：停下，回到没装的样子
      else if (ai.applying || wait || ai.scans) d += '<div class="keystate"><span class="spin"></span>' + esc(ai.applying ? t('lite.aiApplying') : wait ? wait.text : ai.scanText) + '</div>';   // 写默认一组时整页等；这一家自己在等的先说这一家的
      else if (pick.it.group === 'custom') d += customHTML(pick.it);   // 「其他」：存好的几条和填地址、Key 的表
      else if (pick.it.group === 'harness' && act === 'use') d += '<div class="small" style="color:var(--text)">' + esc(pick.it.own && pick.it.own.model ? t('ai.own.ready', {name: pick.it.title, model: pick.it.own.model}) : t('ai.st.ready')) + '</div><div class="row"><button class="btn lime" data-act="aigo" id="ai-use">' + esc(t('ai.useNow', {name: pick.it.title})) + '</button></div>';
      else if (act === 'own-key' && pick.it.group === 'harness') d += '<div class="small" style="color:var(--text)">' + esc(t('ai.own.ask', {name: pick.it.title, model: pick.it.own.model})) + '</div><div class="row"><button class="btn lime" data-act="aigo">' + esc(t('ai.own.yes')) + '</button></div>';
      else if (act === 'classic') d += '<div class="small" style="color:var(--text)">' + esc(t('ai.acp.say', {name: pick.it.title})) + '</div><div class="row"><button class="btn soft sm" data-act="acpset">' + esc(t('ai.acp.go')) + '</button></div>';
      else if (act === 'use') d += (kw ? '' : '<div class="small" style="color:var(--text)">' + esc(t('ai.st.ready')) + '</div>') + '<div class="row"><button class="btn lime" data-act="aigo" id="ai-use">' + esc(t('ai.useNow', {name: pick.it.title})) + '</button></div>';
      else if (act === 'key') d += (w.program && w.program.installed ? '<div class="small" style="color:var(--text)">' + esc(t('ai.st.keyHave', {name: w.program.title || pick.it.title})) + '</div>' : '') + '<ol>' + (pick.way && pick.way.kind === 'plan' ? '<li>' + esc(t('ai.p1', {name: pick.it.title})) + '</li><li>' + esc(t('ai.p2')) + '</li>' : '<li>' + esc(t('ai.k1', {name: pick.it.title})) + '</li><li>' + esc(t('ai.k2')) + '</li>') + '<li>' + esc(t('ai.k3')) + '</li></ol>' + (pick.id === 'deepseek:metered' ? '<div class="small">' + esc(t('home.key.cost')) + '</div>' : '') +
        '<div class="row"><button class="btn lime sm" data-act="getkey">' + I.open + esc(t(pick.way && pick.way.kind === 'plan' ? 'ai.getPlanKey' : 'ai.getKey', {name: pick.it.title})) + '</button></div>' +
        '<label class="keybox">' + I.lock + '<input id="keyIn" type="password" autocomplete="off" spellcheck="false" placeholder="' + esc(t('connect.paste')) + '"></label><div class="row"><button class="btn soft sm" data-act="aikey">' + esc(t('lite.keySave')) + '</button></div>';
      else if (act === 'install') {   // 装好以后要登录的（MiniMax 套餐）和要填 Key 的（DeepSeek、MiniMax、智谱…）说法不同；电脑上那份起不来的照实说
        var pn = (w.program && w.program.title) || pick.it.title, viaApp = w.login === 'app', broken = !!(w.program && w.program.why && w.program.why.code === 'broken');
        d += '<div class="small" style="color:var(--text)">' + esc(t(broken ? 'ai.st.fix' : viaApp ? 'ai.st.app' : ai.look === true ? 'ai.st.appKey' : 'ai.st.appKeyUnseen', {name: pn})) + '</div><div class="row"><button class="btn lime" data-act="aigo">' + esc(t(viaApp ? 'ai.install' : 'ai.installKey', {name: pn})) + '</button></div>';
      }
      else if (act === 'login') d += '<div class="row"><button class="btn lime" data-act="aigo">' + esc(t('ai.login', {name: pick.it.title})) + '</button></div>';
      else if (pick.it.group === 'program' && (act === 'open' || act === 'look')) d += aiWhy(pick.it);   // 本机 AI 没认出来、用不了：说清为什么、一步补上、找过哪
      else if (act === 'open') d += '<div class="small" style="color:var(--text)">' + esc(t('ai.st.none', {name: pick.it.title})) + '</div><div class="row"><button class="btn lime sm" data-act="aigo">' + I.open + esc(t('ai.openSite', {name: pick.it.title})) + '</button><button class="btn soft sm" data-act="ailook">' + esc(t('ai.lookAgain')) + '</button></div>';
      else if (act === 'look') d += '<div class="small" style="color:var(--text)">' + esc(t('ai.st.login', {name: pick.it.title})) + '</div><div class="row"><button class="btn lime" data-act="ailook">' + esc(t('ai.lookAgain')) + '</button></div>';
      else if (act === 'own-key') d += '<div class="row"><button class="btn lime" data-act="aigo">' + esc(t('lite.ownKey')) + '</button></div>';
      var said = !mine && !wait && ai.said[pick.id];   // 这一家最近一次的结果（没装上、Key 不对、存好了…）：只画在这一家下面，别家在装、在等都不挡它
      if (said) d += '<div class="keystate ' + (said.bad ? 'bad' : 'ok') + '">' + (said.bad ? '' : I.check) + esc(said.text) + '</div>';
      if (kw) d += '<div class="keystate warn">' + esc(kw) + '</div><div class="row"><button class="btn soft sm" data-act="getkey">' + I.open + esc(t('ai.openSite', {name: pick.it.title})) + '</button></div>';   // Key 存好了但账户没余额、套餐用完：一直留在这一家下面，带去官网
    }
    if (ai.note) d += '<div class="keystate ' + (ai.noteBad ? 'bad' : 'ok') + '">' + (ai.noteBad ? '' : I.check) + esc(ai.note) + '</div>';   // 整页的话，不属于哪一家
    return (cs.own.length ? '<div class="aigroup" data-group="own"><div class="gl">' + esc(t('ai.groupOwn')) + '</div><div class="aichips">' + cs.own.map(chip).join('') + '</div></div>' : '') +
      '<div class="aigroup" data-group="plan"><div class="gl">' + esc(t('ai.groupSub')) + '</div><div class="aichips">' + cs.subs.map(chip).join('') + '</div></div>' +
      '<div class="aigroup" data-group="metered"><div class="gl">' + esc(t('ai.groupKey')) + '</div><div class="aichips">' + cs.keys.map(chip).join('') + '</div></div><div class="aidetail">' + d + '</div>';
  }
  function connectHTML() {
    if (OTH && OTH.stepOn()) return OTH.stepHTML(faceImg(face('viola', 'you', 'b')));
    // 最下面「先跳过」：不接 AI 也能先进去看看（以后在设置里「换一家 AI」接），装着的照常在后台装
    return '<div class="centre pickc"><div class="tray pick"><div class="sit">' + faceImg(face('viola', 'you', 'b')) + '</div><h1>' + esc(t('connect.title')) + '</h1><p class="sub">' + esc(t(ai.look === null ? 'ai.sub' : 'ai.subList')) + '</p>' + (ai.look === null ? '' : homeKeyButton()) + pickerHTML('tray') +
      '<div class="skiprow"><button class="link" data-act="aiskip"' + (ai.applying ? ' disabled' : '') + '>' + esc(t('connect.skip')) + '</button><span class="small">' + esc(t('connect.skipSub')) + '</span></div></div></div>';
  }
  // 再看一眼清单。几次一起在读时，最后点的那次说了算，先回来的旧结果不盖新的；quiet：这一页没在等的事（后台装好的 ffmpeg 这类）引起的，不转圈、不报错
  function aiScan(also, text, quiet) {
    var n = ++ai.scanSeq; if (!quiet) { ai.scans++; ai.scanText = text || t('lite.aiFinding'); paint(); }
    if (also && ai.also.indexOf(also) < 0) ai.also.push(also);
    var ask = {all: true}; if (ai.also.length) ask.also = ai.also.slice();
    return Promise.all([C.onboard('scan', ask), L.aiCurrent(folder)]).then(function (r) { if (n > ai.scanGot) { ai.scanGot = n; ai.data = window.LiteAiList.list(r[0], r[1]); ai.dataAt = Date.now(); lastSig = ''; } }, function (e) { if (!quiet) { ai.note = why(e); ai.noteBad = true; } }).then(function () { if (!quiet) ai.scans--; paint(); });
  }
  // 一家的几秒钟的事（存 Key、试地址）：开始时记下这一次，回来时还是这一次才收起转圈、把结果记在这一家名下
  function opStart(id, text) { var op = ai.wait[id] = {text: text}; delete ai.said[id]; paint(); return op; }
  function opEnd(id, op, text, bad) { if (ai.wait[id] !== op) return false; delete ai.wait[id]; if (text) ai.said[id] = {text: text, bad: !!bad}; return true; }
  function sayAt(id, text, bad) { ai.said[id] = {text: text, bad: !!bad}; paint(); }
  function aiAct(kind, route) {
    var cs = chips(), c = pickedChip(cs); if (!c || ai.applying) return;   // 正在写默认一组：别的点击都不接，免得后写完的盖掉
    var it = c.it, id = c.id, w = route ? {action: 'use'} : c.way || it, prog = (w.program && w.program.id) || (it.program && it.program.id) || it.id;
    function fail(e) { sayAt(id, why(e), true); }
    function stop(j) { if (ai.job === j) ai.job = null; }
    function settle(p) { var j = ai.job; if (j && j.program === p) ai.job = null; return j && j.program === p ? j : null; }   // 这一次点的安装有了结果（按这一次认，不按程序名：叫停后又点同一家，后面那次不被前面的回音清掉）
    ai.note = ''; ai.noteBad = false; delete ai.said[id];
    if (kind === 'look') return aiScan(it.id, t('ai.looking', {name: it.title}));
    if (kind === 'custom') return customSave(c);
    if (it.group === 'harness' && w.action === 'own-key') return C.onboard('own-key', {program: it.id.slice(4), model: (it.own && it.own.model) || ''}).then(function () { return aiScan(); }, function (e) { fail(e); return aiScan(); });   // 只同意页面上写着的那个模型：程序那边换了就不记，再看一眼
    if (kind === 'getkey') return C.onboard('open', {provider: it.id, billing: c.way ? c.way.kind : undefined}).catch(fail);
    if (kind === 'key') {
      var input = $('keyIn'), key = input && input.value.trim(); if (!key) return sayAt(id, t('lite.keyEmpty'), true);
      var op = opStart(id, t('connect.checking'));
      // 存好了但后台还有话（没余额、套餐这阵子用完了）：照后台那句说，黄字，Key 照样算接好、能点「就用」进去
      return C.onboard('key', {provider: it.id, billing: c.way ? c.way.kind : 'metered', key: key}).then(function (r) {
        if (r && r.ok === false) throw Error(r.why || t('ai.bad'));
        if (r && r.why) ai.warn[id] = r.why; else delete ai.warn[id];
        opEnd(id, op, r && r.why ? '' : t('lite.keySaved')); return aiScan().then(function () { if (!(r && r.why)) aiGoOn(id); });
      }).catch(function (e) { if (opEnd(id, op, why(e && e.message ? e : t('ai.bad')), true)) paint(); });
    }
    if (w.action === 'use') {
      ai.applying = true; paint();   // 写默认一组：整页转圈，写完前不接别的「就用」和跳过，免得先点的那家后写完盖掉后点的
      var ask = {providers: [it.id]}; if (c.way) { ask.billings = {}; ask.billings[it.id] = c.way.kind; }
      if (route) ask.route = route;
      var wasConnect = mode() === 'connect', useAt = folder;   // 换的是点「就用」时开着的那个项目；写完以前去了别的项目，不把别的项目也换掉
      return C.onboard('apply', ask).then(function (a) { if (a && a.ok === false) throw Error(a.why || t('lite.fail')); return L.aiUse(useAt); }).then(function (r) {
        return C.onboard('mark', {state: 'done'}).catch(function () {}).then(function () {
          if (OTH && onboardState === 'new' && sheet !== 'ai') OTH.afterPick(it.id);   // 第一次打开：选好以后多问一句要不要把小薇也装进这一家
          ai.applying = false; onboardState = 'done';
          if (r && r.ok === false) { ai.said[id] = {text: t('lite.fail') + (r.error || ''), bad: true}; if (wasConnect) connectOpen = true; } else { connectOpen = false; ai.note = ''; ai.noteBad = false; if (sheet === 'ai') sheet = ''; afterConnect(true); }   // 这个项目没换成（成员正忙）：留在当前接入页或弹层，报错看得见，输入内容不丢
          return aiScan();
        });
      }).catch(function (e) { ai.applying = false; fail(e); });
    }
    // 装：电脑上已经有、起得来的不发安装事件，自己收起转圈再找一遍；问装没装的那一会儿就点了「取消安装」，后台回 started:false，也收起。
    // 另一家还在装（选错了换一家）：先叫那一家停下，同一时间只装页面上点的这一家
    if (w.action === 'install') {
      if (ai.job && ai.job.program !== prog) cancelJob();
      ai.custom = false;   // 这一次不是「其他」在等 OpenCode：装好不接着替「其他」提交表单（两家可能共用 OpenCode）
      var job = ai.job = {chip: id, kind: 'install', program: prog, text: t(w.login === 'app' ? 'ai.installing' : 'ai.installingKey', {name: (w.program && w.program.title) || it.title})}; paint();
      return C.onboard('install', Object.assign({program: prog}, ai.look === true || w.login === 'app' ? {} : {look: true})).then(function (r) { if (r && r.already) { settle(prog); return aiScan(); } if (r && r.started === false) { stop(job); paint(); } }, function (e) { var j = settle(prog); if (j) sayAt(j.chip, why(e), true); });   // 已经有、出错：后台对同一家的几次请求是同一个结果，这一家都收起；叫停了才只收这一次
    }
    if (w.action === 'login') { if (ai.job && ai.job.kind === 'install' && ai.job.program !== prog) cancelJob(); var lj = ai.job = {chip: id, kind: 'login', program: prog, text: t('ai.loggingIn')}; paint(); return C.onboard('login', {program: prog}).catch(function (e) { if (ai.job === lj) { ai.job = null; fail(e); } }); }
    if (w.action === 'open') return C.onboard('open', {program: prog}).catch(fail);
    if (w.action === 'own-key') return C.onboard('own-key', {program: prog}).then(function () { return aiScan(); }, fail);
  }
  // 「其他」点「试一下并保存」：没装 OpenCode 先代装（onboard_install 核对校验值），装好接着试；试通了存好、再看一眼清单，能用就出「用它」
  function customSave(c) {
    formKeep();
    var f = ai.form, id = c.id;
    if (!f.url.trim() || !f.key.trim()) return sayAt(id, t('ai.custom.empty'), true);
    var prog = c.it.program || {};
    if (prog.installed === false) {
      if (ai.job && ai.job.program !== 'opencode') cancelJob();
      ai.form.keyUrl = f.url.trim();   // 第一次点就把 Key 和这个地址绑上：取消安装后改了地址，Key 要重填，不跟到别的地址
      ai.custom = [f.url.trim(), f.key.trim(), f.model.trim()].join('\n');   // 记下点的时候填的：装好以后表还是这样才接着试，改过了要用户再点一次
      var job = ai.job = {chip: id, kind: 'install', program: 'opencode', text: t('ai.custom.installing')}; paint();
      var endJob = function () { if (ai.job !== job) return false; ai.custom = false; ai.job = null; return true; };   // 只收这一次：叫停以后又点了，后来那次不被这次的回音收掉
      var want = ai.custom;
      return C.onboard('install', Object.assign({program: 'opencode'}, ai.look === true ? {} : {look: true})).then(function (r) { if (r && r.already) { if (endJob()) return customGoOn(want); return; } if (r && r.started === false) { endJob(); paint(); } }, function (e) { if (endJob()) sayAt(id, why(e), true); });
    }
    var ask = {base_url: f.url.trim(), key: f.key.trim()}; if (f.model.trim()) ask.model = f.model.trim();   // 先定好交出去的，再重画（重画会再收一遍表）
    ai.form.keyUrl = ask.base_url;   // 这把 Key 交给了这个地址：之后地址改了就不再跟过去（没回、报错也一样）
    var op = opStart(id, t('ai.custom.trying'));
    return C.onboard('custom', ask).then(function (r) {
      if (!r || r.ok !== true) { ai.models = r && Array.isArray(r.models) ? r.models : []; if (opEnd(id, op, (r && r.why) || t('lite.fail'), true)) paint(); return; }
      ['customUrl', 'customKey', 'customModel'].forEach(function (k) { if ($(k)) $(k).value = ''; });   // 存好了：表清空，Key 不留在页面里
      ai.form = {url: '', key: '', model: ''}; ai.models = []; opEnd(id, op, t('ai.custom.saved')); return aiScan();
    }, function (e) { if (opEnd(id, op, why(e), true)) paint(); });
  }
  // OpenCode 装好了：还停在「其他」、表还是点的时候那样，才接着试；改过了、换去别家了，就只是再看一眼清单
  function customGoOn(want) {
    return aiScan().then(function () { var n = pickedChip(chips()); formKeep(); var f = ai.form;
      if (want && [f.url.trim(), f.key.trim(), f.model.trim()].join('\n') === want && n && n.it.group === 'custom' && !(n.it.program && n.it.program.installed === false)) customSave(n); });
  }
  // 第一次接 AI：Key 查过没问题、或者登录好了，就直接用这一家往下走，不用再点一次「就用」。
  // 只在第一次那一页；Key 有话要说（没余额、套餐用完）、页面上已经换去看别家、别的事还在等时都不替用户决定，照旧留着「就用」那颗按钮
  function aiGoOn(id) {
    if (mode() !== 'connect' || ai.applying || ai.job || Object.keys(ai.wait).length) return;
    var c = ai.data && pickedChip(chips()); if (!c || c.id !== id || c.it.group === 'custom' || (c.way || c.it).action !== 'use') return;
    aiAct('use');
  }
  // 叫正在装（或等登录）的那一家停下：安装交后台停（停下载、删掉下了一半的）；登录没有停的操作，页面不再等它，登好了照样会接上
  function cancelJob() {
    var j = ai.job; if (!j) return;
    ai.job = null; if (j.program === 'opencode') ai.custom = false;
    if (j.kind === 'install') C.onboard('cancel-install', {program: j.program}).catch(function () {});
  }
  C.onOnboard(function (e) {
    if (!e) return;
    if (e.type === 'install' && e.stage === 'failed' && e.code === 'cancelled') return paint();   // 用户自己叫停的：页面叫停时已经收起了，不是出错、不画红字；也不动 job（叫停以后又点了同一家，那是新的一次）
    var job = ai.job, mine = !!(job && e.program === job.program);
    // 这一页没在等的程序（第一次打开时后台装的 ffmpeg、叫停以后才装完的那一家）：不动这一页的转圈和提示，装好了只静静地再看一眼清单
    if (e.type === 'install' && !mine && e.program === 'dsh' && document.querySelector('dialog.home-key[open]')) return;
    if (e.type === 'install' && !mine) { if (e.stage === 'done' && !ai.scans) aiScan(null, null, true); return; }   // 用户点的那次还在读：不另读，免得把它找到的盖掉
    if (e.type === 'install' && e.stage === 'done') {
      ai.job = null;
      if (ai.custom) { var want = ai.custom; ai.custom = false; return customGoOn(want); }   // OpenCode 装好了：接着试「其他」刚才填的
      return aiScan();
    }
    if (e.type === 'install' && e.stage === 'failed') { ai.job = null; ai.custom = false; return sayAt(job.chip, e.why || t('lite.fail'), true); }   // 装失败：只记在装的那一家名下，用户可能正在别家存 Key，不动别家
    if (e.type === 'login') {
      var lit = mine && job.kind === 'login' ? job.chip : '';
      if (lit) ai.job = null;
      if (lit && e.signedIn === false) return sayAt(lit, t('ai.loginNot'), true);
      aiScan().then(function () { if (lit) aiGoOn(lit); });
    }   // 登好了（叫停等待以后才登好的也算）：再看一眼；是这一页在等的那家，直接接着用
  });

  // ── 检查更新：走旧界面「关于」里同一个 creator.update（shell/update/ipc.cjs），状态话用那边的 UpdateSettings.text ──
  function sayUpd(s) { return window.UpdateSettings && typeof window.UpdateSettings.text === 'function' ? window.UpdateSettings.text(s) : t('upd.reading'); }
  function updRead() {
    if (!C.update) return Promise.resolve();
    return C.update('status').then(function (s) { upd.at = Date.now(); if (!upd.busy && s && typeof s === 'object') upd.s = s; }, function () { upd.at = Date.now(); });
  }
  function updPoll() {   // 查和下的时候每秒看一次进度（检查本身要等它下完才回来）
    if (!upd.busy) return;
    C.update('status').then(function (s) { if (upd.busy && s && typeof s === 'object') { upd.s = s; paintUpd(); paintSheet(); } }, function () {}).then(function () { setTimeout(updPoll, 1000); });
  }
  // 点「检查更新」只是让后台去查、去下（后台查、后台下，下次打开小薇时换上），不弹窗、不重启；查完的结果在按钮上留几秒
  function updCheck() {
    if (!C.update || upd.busy) return;
    upd.busy = true; upd.err = null; upd.flash = ''; clearTimeout(upd.flashT); paint();
    setTimeout(updPoll, 600);
    C.update('check').then(function (s) { if (s && typeof s === 'object') upd.s = s; }, function (e) { upd.err = e || 'error'; })
      .then(function () {
        upd.busy = false; upd.at = Date.now(); upd.flash = M.updateFlash(upd.s, upd.err);
        upd.flashT = setTimeout(function () { upd.flash = ''; upd.err = null; paintUpd(); paintSheet(); }, 8000);
        paint();
      });
  }
  function paintUpd() {
    var b = $('updBtn');
    if (!C.update || !M) { b.hidden = true; return; }
    var look = M.updateLook(upd.s, upd.busy), label = M.updateButton(look, upd.flash, t), tip = upd.s || upd.err ? M.updateLine(upd, t, sayUpd) : '';
    b.hidden = false; b.disabled = look.busy; b.className = 'tbbtn lm-u ' + look.code + (look.busy ? ' busy' : '') + (upd.flash ? ' ' + upd.flash : '');
    if ($('updTx').textContent !== label) $('updTx').textContent = label;
    if (tip) b.dataset.tip = tip; else delete b.dataset.tip;
    b.setAttribute('aria-label', label + (tip && tip !== label ? '。' + tip : ''));
  }

  // ── 额度：旧界面额度页同一个 creator.usage（插件只读查，最长一分钟），整理用 usage.js。只说这个项目的成员（没有项目时是新项目默认的 Viola）用的那几家 ──
  function quotaSeats() {
    if (folder && snap) return seatsList().filter(function (s) { return s.base; }).map(function (s) { return {seat: s.seat, name: s.name || nameOf(s.seat), base: s.base, model: s.model}; });
    // 新项目默认的 Viola：选 AI、换 AI 以后 aiScan 刚读过的最新（新用户开机时还没选，quotaLoad 那次读到的是空的），没有再用额度那次读的
    var d = ai.data && ai.data.current && ai.data.current.defaults || quota.def; return d && d.base ? [{seat: 'viola', name: nameOf('viola'), base: d.base, model: d.model}] : [];
  }
  function quotaLabel(s) {   // 说那一家或程序的名字（MiniMax、Antigravity），不说模型
    var U = window.CreatorUsage, n = U && U.name(s.base), b = window.BadgeWall && window.BadgeWall.formatModelBar ? window.BadgeWall.formatModelBar(s.base, s.model, bases) : null;
    return n && n !== s.base ? n : b && b.baseLabel || s.base;
  }
  function quotaLoad() {
    if (!C.usage) return;
    if (quota.busy) { quota.again = true; return; }   // 正在查的那次可能是照旧的回答、旧的默认成员查的：回来以后再查一次
    quota.busy = true; paintQuota();
    // 默认一组这次没读到（defaultsError，电脑忙）：留着上次读到的；一次都没读到过又没开项目，就说额度没查到（有「再查一次」），不说「还没选 AI」
    var defBad = false;
    var def = L.aiCurrent ? L.aiCurrent(null).then(function (r) { if (r && r.defaultsError) { defBad = true; return; } quota.def = r && r.defaults || null; }, function () {}) : null;
    Promise.all([C.usage('live').then(function (d) { quota.data = d && Array.isArray(d.accounts) ? d : {accounts: []}; quota.err = false; }, function () { quota.err = true; }), def])
      .then(function () { if (defBad && !quota.def && !folder) quota.err = true; quota.busy = false; quota.at = Date.now(); paint(); if (quota.again) { quota.again = false; quotaLoad(); } });
  }
  function quotaNow() { return M.quota({data: quota.data, err: quota.err, busy: quota.busy}, quotaSeats(), Date.now() / 1000, window.CreatorUsage, quotaLabel); }
  function paintQuota() {
    var b = $('quotaBtn'), pop = $('quotaPop');
    if (!C.usage || !M || !window.CreatorUsage || mode() === 'connect') { b.hidden = true; pop.hidden = true; return; }
    var q = quotaNow(), pill = M.quotaPill(q, t);
    b.hidden = !!pill.hidden; b.className = 'tbbtn lm-q ' + pill.tone; b.setAttribute('aria-expanded', String(quota.open));
    if ($('quotaTx').textContent !== pill.text) $('quotaTx').textContent = pill.text;
    var at = quota.at && quota.data ? new Date(quota.at) : null, hm = at ? clockOf(at) : '';
    var html = quota.open && !pill.hidden ? M.quotaPop(q, t, hm, quota.busy) : '';
    pop.hidden = !html; if (pop._html !== html) { pop.innerHTML = html; pop._html = html; }
  }

  // ── 深浅色、界面大小：存法和旧界面一样（深浅色 creator-theme、界面大小 creator-view 存在窗口本机存储）；设置那一页（框里）改了，这边跟着换 ──
  function store() { try { return window.localStorage; } catch (e) { return null; } }
  var darkMQ = window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null;
  function applyTheme(pref) {   // 照旧界面 renderer.js 的 theme() 写的：存选的那一档，跟随系统时按系统现在的深浅
    pref = pref === 'light' || pref === 'dark' ? pref : 'system';
    try { store().setItem('creator-theme', pref); } catch (e) { /* 存不下：这次照样换 */ }
    var now = pref === 'system' ? (darkMQ && darkMQ.matches ? 'dark' : 'light') : pref;
    document.documentElement.dataset.theme = now; if (C.windowTheme) C.windowTheme(now);
  }
  if (darkMQ && darkMQ.addEventListener) darkMQ.addEventListener('change', function () { if (M.themePref(store()) === 'system') applyTheme('system'); });
  function applySize() { if (C.zoom) try { C.zoom(Number(M.sizeOf(store())) / 100); } catch (e) { /* 缩放不了就保持原样 */ } }

  // 设置里只在旧界面有样子的几项，新界面有对应的地方就照着走（存法和旧界面一样，creator-view 里的对话宽度、时间格式；消息动效问主进程）：
  // 对话宽度管对话那一栏和输入框多宽（data-chat-w，lite-more.css），时间格式管新界面里显示的钟点（额度小卡「几点查的」），消息动效管新消息出现的那一下
  var clock12 = false;
  function applyView() {
    var v = M.readView(store()), w = v.width === 'wide' || v.width === 'full' ? v.width : '';
    if (w) document.documentElement.setAttribute('data-chat-w', w); else document.documentElement.removeAttribute('data-chat-w');
    clock12 = v.clock === '12';
    if (C.effects) C.effects().then(setFx, function () {});
  }
  function setFx(fx) { if (fx === 'on' || fx === 'off') document.documentElement.setAttribute('data-fx', fx); else document.documentElement.removeAttribute('data-fx'); }
  function clockOf(d) {
    var mm = ('0' + d.getMinutes()).slice(-2), h = d.getHours();
    return clock12 ? t(h < 12 ? 'clock.am' : 'clock.pm', {time: (h % 12 || 12) + ':' + mm}) : ('0' + h).slice(-2) + ':' + mm;   // 12 小时制和旧界面 chat.js 一个说法
  }
  // 头像动不动：和旧界面同一个键，关着时整页停住（creator-figure.js 认 html.xr-freeze）
  function applyMotion(on) {
    if (on === undefined) { var v = null; try { v = store().getItem('creator-figure-motion'); } catch (e) { v = null; } on = v !== 'off'; }
    document.documentElement.classList.toggle('xr-freeze', !on);
  }
  // 设置（lite/settings-host.js）：框里是旧界面那页设置。换深浅色、开项目、回首页交给这边做；关掉以后重读跟着设置变的几样
  // 设置开着时：对话和成员栏键盘、鼠标都碰不到（settings-host.js 设 inert），展开的成员栏先收起，不压在设置上面
  function openSettings(panel, key) { sheet = ''; quota.open = false; teamOpen = false; paint(); if (window.LiteSettings) window.LiteSettings.open(panel, key); }
  // 设置里改了对话宽度、时间格式（存在 creator-view）、头像动不动：框和这一页同一个来处，存储一变这边就收到，不等关掉设置（配色由 theme-boot.js 同样收）。
  // 深浅色、消息动效由框里直接告诉这边（下面 bind 的 theme、fx）；恢复默认也走这几条
  window.addEventListener('storage', function (e) {
    if (!e || e.key === null || e.key === 'creator-view') { applyView(); paintQuota(); }
    if (!e || e.key === null || e.key === 'creator-figure-motion') applyMotion();
  });
  // 首次接入页（mode 是 connect）从设置回来：设置里可能已经接好了（比如确认了 ACP 程序），先重读接入状态；还在接入就重看一遍清单（选中的那家不变），看完把焦点交给它
  function backToConnect() {
    readStatus().then(function () {
      if (!connectOpen && mode() !== 'connect') return afterConnect(onboardState === 'done');
      if (ai.look === null) return paint();
      return aiScan().then(function () { var b = document.querySelector('#body .aichip.on') || document.querySelector('#body [data-act=aiscan]') || document.querySelector('#body .aichip'); if (b) b.focus({preventScroll: true}); });
    });
  }
  if (window.LiteSettings) window.LiteSettings.bind({label: t('set.title'),
    theme: function (pref) { applyTheme(pref); }, motion: function (on) { applyMotion(on); }, fx: setFx, folder: function () { return folder; },
    pickFolder: pickFolder,
    home: function () { goHome(); },
    aiChanged: function () { ai.data = null; ai.dataAt = 0; noAiAsk = null; refreshBases(); },
    failed: function () { show(t('lite.fail')); },
    closed: function () {
      applyMotion(); applySize(); applyView(); ai.data = null; readRecents().then(paint);
      // 在「AI 服务」里换了新项目的默认模型：额度小卡说的是默认那一位，换了就重查一次（没换不查，查额度要问各家插件）
      if (L.aiCurrent) L.aiCurrent(null).then(function (r) { var d = r && !r.defaultsError ? r.defaults || null : quota.def; if (JSON.stringify(d) !== JSON.stringify(quota.def || null)) { quota.def = d; quotaLoad(); } }, function () {});
      if (mode() === 'connect') backToConnect(); else { var was = ai.look; readStatus().then(function () { if (was !== ai.look) { quotaLoad(); paint(); } }); }   // 设置里改了让不让看：额度照新的查
    }});
  // ── 「换一家 AI」的弹层（报错卡、选好 AI 以后那句话里点「换」时开）──
  function sheetHTML() {
    if (sheet === 'ai') return '<div class="sheet wide" role="dialog" aria-modal="true" aria-label="' + esc(t('ai.sheetTitle')) + '"><div class="hd">' +
      '<h2>' + esc(t('ai.sheetTitle')) + '</h2><button class="xbtn" data-act="closeset" aria-label="' + esc(t('set.close')) + '">' + I.x + '</button></div><div class="pickin" style="padding-bottom:12px">' + pickerHTML('sheet') + '</div></div>';
    return '';
  }
  function paintSheet() {
    formKeep();   // 先收下框里填的（地址、模型名、Key），再按它拼弹层：重画不清空
    if (sheet !== 'ai' && mode() !== 'connect') ai.form.key = '';   // 「换一家 AI」弹层关了（关闭键、点外面、Esc、回设置）：填了一半的 Key 不留在页面里
    var sc = $('scrim'), html = sheet ? sheetHTML() : '';
    if (sc._html === html) return; sc._html = html;
    // 重画时把填了一半的 Key 放回去，只放回同一家同一种付费方式的框；换了一家就不带过去
    var keyVal = $('keyIn') && $('keyIn').value, was = sc._pick, now = ai.data ? (pickedChip(chips()) || {}).id : null;
    var top = sc._sheet === sheet && sc.querySelector('.sheet') ? sc.querySelector('.sheet').scrollTop : 0;   // 设置里点了一项重画：留在原来翻到的地方，不跳回顶上
    sc.className = 'scrim' + (sheet ? ' show' : ''); sc.innerHTML = html; sc._pick = now; sc._sheet = sheet; formBack();
    if (top && sc.querySelector('.sheet')) sc.querySelector('.sheet').scrollTop = top;
    if (keyVal && $('keyIn') && was === now) $('keyIn').value = keyVal;
  }
  function openSheet(which) {   // 只剩「换一家 AI」（which 是 'ai'）：设置是旧界面那一页，在 lite/settings-host.js
    sheet = which; ai.note = ''; ai.said = {};   // 重新打开：上次各家的结果不留（没余额那句和在等的照旧）
    if (which === 'ai' || !ai.data) aiScan();
    paint();
  }

  // ── 读后台 ──
  function sig() { return [snap && snap.eventTotal, snap && snap.revision, JSON.stringify(snap && snap.state && snap.state.seats || []), JSON.stringify(snap && snap.for_owner || []), JSON.stringify(snap && snap.queued || null), JSON.stringify(memCards), JSON.stringify(postJobs), JSON.stringify(pubCard), JSON.stringify(pubLogin), JSON.stringify(workHit), pending, sendStep && sendStep.k, landing.length, noAiAsk && noAiAsk.words, !!copyAsk, copyProg && copyProg.index, !!quitAsk, quitAsk && quitAsk.exporting, folder, onboardState, connectOpen, noAiNow(), !!pack].join('|'); }
  // 剪辑页、白模页备在后面，露出来时盖在这一页上（主进程 second-page.cjs）：盖住的时候这一页停下，不画、不动、不查后台；回来马上接着用，不重新加载
  var covered = false, readyFor = 0;
  function cover(m) {
    covered = !!m.on; document.documentElement.classList.toggle('covered', covered);
    if (covered) return;
    if (m.error) show(t('lite.jumpFail') + m.error);
    if (m.to === 'home') { if (folder) use(null); } else if (m.folder && m.folder !== folder) use(m.folder);
    slowAt = 0; lastSig = ''; tick(); slow(); $('say').focus({preventScroll: true});
    if (m.to === 'update') openSettings('about');   // 剪辑页里点了「先更新」
  }
  // 在一个项目里停了一会儿：让主进程把剪辑页那一页备好，点「剪辑」就不用等
  function readyCut() { clearTimeout(readyFor); if (!folder || !L.prepareCut) return; var f = folder; readyFor = setTimeout(function () { if (f === folder && !covered && !document.hidden) L.prepareCut(f).catch(function () {}); }, 1500); }
  var ticking = null;
  function tick() {
    if (ticking) return ticking;   // 上一次还没回来（电脑忙）：不叠着再问
    return (ticking = tickOnce().then(function () { ticking = null; }, function () { ticking = null; }));
  }
  var staleKey = '';
  function tickOnce() {
    if (document.hidden || covered || opening) return Promise.resolve();   // 窗口看不见（最小化）、被剪辑页盖住时不轮询；正在开的项目等它开好
    if (!folder) { snap = null; events = []; staleKey = ''; var s0 = sig(); if (s0 !== lastSig) { lastSig = s0; paint(); } return Promise.resolve(); }
    var asked = folder;
    return C.snapshot(false, feed.known()).then(function (s) { if (asked === folder && s) take(s); }, function (e) { show(why(e)); });
  }
  // 后台交来的一份（每秒读的，或者打开项目时一起回来的）收进页面
  function take(s) {
      events = feed.apply(s); snap = Object.assign({}, s, {for_owner: s.for_owner || (s.state && s.state.for_owner) || []});
      if (!snap.project && s.state) snap.project = s.state.project;
      if (!s.stale) staleKey = '';
      else if (s.stale !== staleKey && !/状态暂时没更新/.test(s.stale)) { staleKey = s.stale; show(s.stale); }
      var open = {}; snap.for_owner.forEach(function (q) { open[q.id] = true; });
      Object.keys(answering).forEach(function (id) { if (!open[id]) delete answering[id]; });   // 答过的问题后台已经拿掉了
      checkSends();
      landing = landing.filter(function (x) { return x.folder !== folder || ownerCount() <= x.n && !snap.queued && Date.now() - x.at < 120000; });
      var s1 = sig(); if (s1 !== lastSig) { lastSig = s1; paint(); }
  }
  function readMemory() { var f = folder; return C.userProfile('cards', {memory: {folder: f || ''}}).then(function (r) { if (f === folder) memCards = r && Array.isArray(r.cards) ? r.cards.filter(function (c) { return !c.failed; }) : []; }, function () {}); }
  function readPost() { var f = folder; if (!f) { postJobs = []; return Promise.resolve(); } return C.post('list', {folder: f}).then(function (l) { if (f === folder) postJobs = Array.isArray(l) ? l : (l && l.jobs) || []; }, function () { if (f === folder) postJobs = []; }); }
  var pubKey = 'null';
  function readPublish() { var f = folder; return C.browser('card').then(function (r) { if (folder !== f) return; var key = JSON.stringify(r || null); if (key === pubKey) return; pubKey = key; pubCard = r && r.state === 'ask' ? r : null; pubLogin = r && r.state === 'login' ? r : null; if (pubCard) pubSite = pubCard.site || ''; }, function () {}); }
  function readWork() { var f = folder; if (!f) { workHit = null; return Promise.resolve(); } return L.workKind(f).then(function (r) { if (f === folder) workHit = r || null; }, function () {}); }
  // 左栏每个项目到哪了：主进程的最近项目（creator.recents）本来就带着每个项目的状态（在干活、在等你的都会去读），排着等开工的标 queued，后台断了的标 down。
  // 原来另调 recentsSummary：那条只给前三个项目、回的是 {projects}，这里却按数组读，点一个都画不出来
  function outOf(r) {   // 正在干的活是别的 AI 软件叫的（桥接 recent_states 的 outside）：谁叫的、哪几位在干
    if (!r.outside || !r.project || r.project.code !== 'working') return null;
    var jobs = (r.outside.jobs || []).slice();   // 它叫的那几件：「停下」停的就是这几件，写的也只是在干这几件的人。用户自己叫的不算
    if (!jobs.length) return null;
    return {who: String(r.outside.who || ''), jobs: jobs, names: ((r.state && r.state.seats) || []).filter(function (s) { return s.code !== 'idle' && s.code !== 'waiting' && jobs.indexOf(s.job) >= 0; }).map(function (s) { return s.name; }).join('、')};
  }
  function readRecents() {
    return C.recents().then(function (list) {
      recentsAt = Date.now();
      recentsFull = (Array.isArray(list) ? list : []).filter(function (r) { return r && typeof r === 'object' && r.folder; });
      recents = (Array.isArray(list) ? list : []).map(function (r) { return typeof r === 'string' ? {folder: r, name: base(r)} : {folder: r.folder, name: r.name || base(r.folder), code: r.project && r.project.code, queued: !!r.queued, down: !!r.down || !!r.missing, from: r.from && typeof r.from.label === 'string' ? r.from.label : '', made: !!(r.from && r.from.made === true), out: outOf(r)}; }).filter(function (r) { return r.folder; });
      pills = {}; recents.forEach(function (r) { pills[r.folder] = r.queued ? 'queue' : r.code === 'working' ? 'work' : r.code === 'needs_you' ? 'wait' : r.down || r.code === 'error' ? 'stuck' : ''; });
    }, function () {});
  }
  // 打开软件那一下：左栏先照记在本机的最近项目画出来（主进程直接给，不等后台起来），在干什么还不知道，先不画状态；后台读到以后 readRecents 换上
  var recentsAt = 0;
  function quickRecents() {
    if (typeof C.bootRecents !== 'function') return Promise.resolve();
    return C.bootRecents().then(function (r) {
      var list = r && Array.isArray(r.recents) ? r.recents.filter(function (p) { return p && typeof p === 'object' && p.folder; }) : [];
      if (recentsAt || !list.length) return;
      recents = list.map(function (p) { return {folder: p.folder, name: p.name || base(p.folder), down: !!p.missing}; }); pills = {};
      paint(); paintRail();
    }, function () {});
  }
  var slowAt = 0;
  var slowBusy = false;
  function slow() {
    var now = Date.now(); if (document.hidden || covered || slowBusy || now - slowAt < 4000) return; slowAt = now; slowBusy = true;
    Promise.all([readMemory(), readPost(), readPublish(), readWork(), readRecents()]).then(function () {
      // 首页开着时顺带重读小组件列表：成员 widget put、remove 以后几秒内换上，列表没变不重建
      slowBusy = false; paintRail(); paintOut(); if (widgets && isHome()) { widgets.push(); widgets.refresh(); }
      var s = sig(); if (s !== lastSig) { lastSig = s; paint(); }   // 数据没变就不重画
    });
  }
  // 说话框里没发出去的字也按项目各记各的（drafts，首页记在空名下）；keepSay：刚发完话跟着进新建的那个项目，框里的不动。
  // submitSeq：每换一次项目、每发一次加一，发话、复制的工夫用户走开过没有看它变没变
  // 最近开过的几个项目：离开时把画好的对话原样收起来，再点开马上放回来，后台只补新来的几句，不从头读、从头画
  var shelf = [], opening = null, goes = 0, opened = Promise.resolve();   // opened：正在开的那个项目开好（或开不成）的时候
  function putAway() {
    var c = $('col'), sc = $('scroll'); if (!folder || !snap || !c || $('body').dataset.mode !== 'chat') return;
    var top = sc.scrollTop - 200, end = sc.scrollTop + sc.clientHeight + 200, hs = Array.prototype.map.call(c.children, function (n) { return [n, n.offsetTop, n.offsetHeight]; });
    hs.forEach(function (x) { if (x[1] + x[2] < top || x[1] > end) { x[0].style.containIntrinsicSize = 'auto ' + x[2] + 'px'; x[0].classList.add('later'); } x[0].classList.remove('enter'); });
    shelf = shelf.filter(function (x) { return x.folder !== folder; }); shelf.push({folder: folder, feed: feed, events: events, snap: snap, col: c}); if (shelf.length > 3) shelf.shift();
  }
  // 页面已经换成乙、后台还没开好的那一会儿按了停下、不等了：等乙开好再交（没开好的后台还不认得它的活）。没开成、又换到别的项目去了，就不做
  function onFolder(fn) { if (!opening) return fn(); var f = folder; return opened.then(function () { if (folder !== f || opening) throw Error(t('lite.fail')); return fn(); }); }
  function shelved(f) { return shelf.filter(function (x) { return x.folder === f; })[0] || null; }
  // 点开一个项目：收着的先放出来再叫后台开；没收着的等后台开好，连它一起交回来的那一份直接画。连点几个只认最后一个
  function go(f) {
    var mine = ++goes, was = folder, had = f === folder ? null : shelved(f);
    if (had && L.projectId) had = null;   // 核对身份前不先画旧内容
    if (had) { opening = f; use(f); }
    return opened = C.openRecent(f, had ? had.feed.known() : null).then(function (s) {
      if (mine !== goes) return;
      opening = null;
      if (folder !== (had ? f : was)) return;   // 没等它开好就去了别处：不拉回来，不然接着打的字会进它的框
      if (!had) return use(f, false, s);   // 要核对身份时 use 晚一步才换过去：交回去，审片带人过去要等它换完（film-review/chat.js 的 goto）
      if (s) take(s); slowAt = 0; tick(); slow();
    }, function (err) { if (mine === goes) { opening = null; if (had && folder === f) use(was); } show(why(err)); });
  }
  function use(f, keepSay, first, verified) {
    if (!f && !verified) ++goes;
    if (f && keepSay && !verified) forgetProject(f);
    if (f && !verified && L.projectId) {
      var request = ++goes;
      return L.projectId(f).then(function (id) {
        if (request !== goes) return;
        if (!id) { show(t('lite.changedProject')); return; }
        if (projectIds[f] !== id) {
          if (folder === f) use(null, false, null, true);
          forgetProject(f);
        }
        projectIds[f] = id; saveDrafts();
        return use(f, keepSay, first, true);
      }, function () { show(t('lite.changedProject')); });
    }
    if (connectOpen && f) { leaveConnect(); if (f === folder) paint(); }
    if (f === folder) return;
    if (window.FilmChat) FilmChat.leave();   // 审片页是上一个项目的：先收起来，没存完的存回它自己的项目
    unhold();
    if (!keepSay) drafts[folder || ''] = $('say').value;
    submitSeq++; connectBack = null;
    if (checkingNoAi) { checkingNoAi = false; sending = false; }
    // 换项目：按消息号记的东西（点过哪种做法、正在答、打了一半的答复、记忆卡点过的）都是上一个项目的，消息号每个项目都从 1 数起，全清掉
    if (window.LiteHome && LiteHome.clearChoice) LiteHome.clearChoice();
    putAway(); if (opening && opening !== f) opening = null;
    if (keepSay) shelf = shelf.filter(function (x) { return x.folder !== f; });   // 刚新建的项目：同一个位置以前收着的是另一个，不拿出来
    var back = f && shelved(f); if (back) shelf = shelf.filter(function (x) { return x !== back; });
    folder = f; feed = back ? back.feed : window.LiteEvents.feed(); snap = back ? back.snap : null; events = back ? back.events : []; workHit = null; memCards = []; postJobs = []; pubCard = null; pubLogin = null; pubKey = 'null'; pending = null; pendingFiles = 0; noAiAsk = null; copyAsk = null; copyProg = null; lastSig = '';
    if (flight) flight.here = !!keepSay || flight.from === f;
    if (sending && flight && flight.from === f) { pending = flight.words; pendingFiles = flight.paths.length; }   // 走开又回来，那一句还在交：接着画
    knDone = {}; choiceSeen = {}; picked = {}; answering = {}; typed = typedBy[f || ''] = typedBy[f || ''] || {}; roleSeen = {}; quoting = null;
    if (!keepSay) { $('say').value = drafts[f || ''] || ''; $('say').style.height = ''; }
    else if ($('say').value.trim()) begun[f || ''] = '';   // 框里的字是在别处写起的，不拿来答这个项目里的问题
    // 没开项目（新界面的空对话、主页）也告诉主进程：不然它还当你看着上一个项目，那个项目的系统通知在窗口在前面时就不弹了
    // 页面上换成哪个就马上告诉主进程，不等后台开好：这之后按的停下、看文件都带着现在这个项目，不会落到刚离开的那个上
    C.showing(f || null); C.viewing(f ? 'project' : 'home', f || null);
    $('body').dataset.mode = '';
    if (back) { $('body').replaceChildren(back.col); $('body').dataset.mode = 'chat'; openAt = Date.now(); toEnd($('scroll')); followEnd(back.col, $('scroll')); }
    slowAt = 0; if (first && first.folder === f) take(first); else paint();
    if (back) settleBlocks(back.col);
    tick(); slow(); readyCut();
  }

  // ── 说话、拖文件 ──
  function loadBases(fresh) {
    if (!C.bases) return Promise.resolve();
    if (fresh) { bases = []; basesAt = 0; if (mode() !== 'connect' && sheet !== 'ai') { ai.data = null; ai.dataAt = 0; } }   // 选 AI 那一页开着时留着它的清单：这里只重读成员清单，清掉了没人补，会一直转圈
    var p = C.bases(!!fresh).then(function (r) {
      if (r && r.ok && Array.isArray(r.bases)) { bases = r.bases; basesAt = Date.now(); $('team')._key = ''; lastSig = ''; paint(); }
    }, function () {}).then(function () { if (basesWait === p) basesWait = null; });
    basesWait = p;
    return p;
  }
  function refreshBases() { return loadBases(true); }
  window.addEventListener('focus', function () {
    if (noAiNow() && Date.now() - focusCheckAt > 3000) { focusCheckAt = Date.now(); loadBases(true); }
  });
  function lastOwnerText() {
    for (var i = events.length - 1; i >= 0; i--) {
      var e = events[i];
      if (e && e.layer === 'chat' && e.seat === 'owner') return plain(unpreset(e.shown || e.text));
    }
    return '';
  }
  function isFakeBase() {
    if (fakeOnly) return true;
    var v = folder && snap ? seatsList().filter(function (s) { return s.viola || s.seat === 'viola'; })[0] : null;
    if (v && v.base === 'fake') return true;
    return !!(window.CreatorChat && window.CreatorChat.isFakeBases && window.CreatorChat.isFakeBases(bases));
  }
  // 只有确认一台可用的 AI 都没装（非假底座/离线测试、非已装未登录、非登录状态未查清）才在发话前立刻拦下，不建空项目、不干等
  function noAiNow() {
    if (isFakeBase()) return false;
    var v = folder && snap ? seatsList().filter(function (s) { return s.viola || s.seat === 'viola'; })[0] : null;
    if (ai.data && ai.dataAt >= basesAt) return !!(window.LiteAiList && window.LiteAiList.noAi && window.LiteAiList.noAi(ai.data, v && v.base));
    if (Array.isArray(bases) && bases.length) return !!(window.CreatorChat && window.CreatorChat.noAiBases && window.CreatorChat.noAiBases(bases, v && v.base));
    if (ai.data) return !!(window.LiteAiList && window.LiteAiList.noAi && window.LiteAiList.noAi(ai.data, v && v.base));
    return false;
  }
  function freshNoAi(force) {
    if (!C.bases) return Promise.resolve();
    var p = force ? loadBases(true) : (basesWait || loadBases(false));
    return Promise.race([p, new Promise(function (res) { setTimeout(res, 3000); })]);
  }
  function afterConnect(connected) {
    var cb = connectBack;
    connectBack = null;
    // 接好就接着发的，只能是用户点过发送的那一句：后来改了字、又加了素材、换了引用，或者要回答的那个问题已经没了、已经另外答了，都留在框里等他自己发
    var same = cb && cb.asked === $('say').value.trim() && staging().every(function (x) { return cb.mine.indexOf(x) >= 0; }) && (cb.quote || null) === (quoting || null) && (!cb.oq || !!qOf(cb.oq.id) && !answering[cb.oq.id]);
    if (connected) { noAiAsk = null; ai.had = true; ai.data = null; ai.dataAt = 0; refreshBases(); }
    if (cb && cb.draft && !$('say').value.trim()) {
      putAhead(folder || '', cb.at === folder && cb.oq && cb.oq.id, false);
      $('say').value = cb.draft;
      $('say').dispatchEvent(new Event('input'));
    }
    paint();
    if (connected && same && cb.at === folder && ((cb.paths && cb.paths.length) || cb.preset)) {
      submit(cb.paths, cb.copyYes, cb.preset);
      return;
    }
    if (connected || (cb && cb.draft)) $('say').focus();
  }
  // 输入框里说的话，只有这样才算回答一张问题卡：开始写的时候正好只开着那一张，说话框上面那一行（paintAim）也写着在回答它。
  // 写到一半才弹出来的、同时开着几张的、点了那一行的 × 的，都当普通的话交给 Viola：发布、花钱、把录音发出去也是这种卡，不能拿别的话当成答应
  // begun：框里这句开始写的时候开着的是哪一条（项目 → 消息号，'' 是没有）。清空了、全选换成别的话就重新看；和草稿一起跟着这次打开走
  // aimed：没交成、放回框里的回答，每句答的是哪一条（项目 → [{q, text}]）。框里正好是那一句就还答那一条；那一条已经没了就当一句新话
  var AIM = 'lite-aimed', aimed = {}, BEGUN = 'lite-begun', begun = {};
  try { var aims = JSON.parse(sessionStorage.getItem(AIM) || '{}'); Object.keys(aims).forEach(function (k) { aimed[k] = aims[k].filter(function (a) { return a && typeof a.text === 'string'; }); }); } catch (e) { aimed = {}; }
  function aimOf(text) { return (aimed[folder || ''] || []).filter(function (a) { return a.text === text; }).pop() || null; }
  function aimAt(k, text, q) { text = text.trim(); aimed[k] = (aimed[k] || []).filter(function (a) { return a.text !== text; }).concat({q: q, text: text}); }
  function forget(k) { delete aimed[k]; delete begun[k]; }
  function putAhead(k, q, had) { q = q == null ? '' : String(q); begun[k] = had && begun[k] !== q ? '' : q; }   // 一句话放回框里。had：框里已经有别的字，两句答的不是同一条就哪条都不算
  // 听音卡只认按钮。数有几张卡时仍要算它，否则「可以」会落到旁边的报价单上。
  function openQs() { return (folder && snap && snap.for_owner || []).filter(function (q) { return !answering[q.id]; }); }
  function target(text) { var a = aimOf(text), id = a ? a.q : begun[folder || '']; return text && openQs().filter(function (q) { return !q.listen && String(q.id) === String(id); })[0] || null; }
  // preset：说话框旁「预设」点的那一个（presets.js）。带着它发：对话里是「用预设「名字」开工。」，说话框里写的跟在后面，预设编号单独交给后台
  // 答的是哪一条，每次都照说话框上面那一行此刻写的（target）来，点「复制」、接好 AI 接着发的也一样：别处记着的号不拿来答
  function submit(paths, copyYes, preset) {
    var text = $('say').value.trim(), held = staging(), given = paths || [];
    // 输入框上面放着的素材跟着这句话一起走，点名的那几个接在后面；答应了整份复制的只发当时问过大小的那几个。mine：这次带走的，交出去了才收起
    paths = copyYes ? given.slice() : held.map(function (x) { return x.path; }).concat(given.filter(function (p) { return !held.some(function (x) { return x.path === p; }); }));
    var mine = held.filter(function (x) { return paths.indexOf(x.path) >= 0; });
    if (sending || (!text && !paths.length && !preset)) return;
    if (!folder && !preset && window.LiteHome) {
      var pickedCard = LiteHome.choice && LiteHome.choice();
      if (!paths.length && LiteHome.takeFiles()) { pickFiles(pickedCard); return; }
      preset = pickedCard || null;
    }   // 首页点的卡要素材：补完话按回车先选素材，选好连同这句话一起发（取消了再按回车就只发话）
    // 引用了一句：那一句写在话的前面（Markdown 的引用块），和话一起交给 Viola，她看得到引的是哪一句；对话里也画成引用
    var q = text && quoting, original = text ? $('say').value : '', words = q ? '> ' + t('quote.head', {name: q.name}) + '\n> ' + q.text.replace(/\n/g, '\n> ') + '\n\n' + original : original;
    var stopNoAi = function () {
      hintDone(); show('');
      noAiAsk = {text: text, words: preset ? t('preset.say', {name: preset.name}) + (words ? '\n' + words : '') : words, paths: paths.slice(), preset: preset || null, copyYes: !!copyYes, mine: mine, oq: startOq, quote: quoting};
      paint();
    };
    var startFolder = folder, aim = text && !preset ? aimOf(text) : null, startOq = preset ? null : target(text), startAns = answering, seq = ++submitSeq;
    // 按下去马上收走：框里的字、上面的素材，对话里出这句话和一行在做什么。没交成的走 giveBack、keepText、settle 放回来
    var shownWords = preset ? t('preset.say', {name: preset.name}) + (words ? ' ' + words : '') : words || null;
    var take = function (step) {
      if (!flight || flight.seq !== seq) {
        flight = {seq: seq, at: Date.now(), here: true, to: startOq && startOq.sender ? nameOf(startOq.sender) : '', from: startFolder, words: shownWords, paths: paths, quote: q || null, n: ownerCount() + landing.filter(function (x) { return x.folder === startFolder; }).length};
        if (text) { $('say').value = ''; $('say').style.height = ''; delete begun[folder || '']; }
        mine.forEach(function (x) { x.off = true; });
        setTimeout(paint, 3050);   // 三秒到了还没交完：把「停下」画出来
        setTimeout(function () { if (sending && flight && flight.seq === seq && sendStep && sendStep.k === 'make') { sendStep.slow = true; paint(); } }, SLOW_SAY);
      }
      sending = true; pending = shownWords; pendingFiles = paths.length; sendStep = {k: step, n: paths.length};
    };
    var goSend = function () {
      noAiAsk = null;
      // 有问题在等你回答时这句话就是回答；startOq 是点发送那一刻对准的问题，q 是上面引用的那一句，两样分开
      var oq = startOq, ans = startAns, drop = function () { if (oq) delete ans[oq.id]; };   // 没交成回答：放回去，卡照旧能点
      var origin = startFolder, originMode = !startFolder && window.LiteHome ? LiteHome.mode() : undefined;
      // 没交成、人还在这：原来那句放回框里，等的工夫又写的字留在它后面。引用条还在的不再把引用写一遍
      var giveBack = function (to) { if (text) keepText(to, q && quoting === q ? text : words, origin, text, oq && oq.id); };
      hintDone(); take(origin ? 'hand' : 'make'); if (oq) ans[oq.id] = true; show('');
      sendSeq = seq; mine.forEach(function (x) { x.going = true; }); keepStage(); paint();   // 在路上的不记进 sessionStorage：去剪辑页再回来不会又带一遍；没交成的主进程会还回来
      L.say({projectId:projectIds[startFolder], text: words, paths: paths, folder: startFolder, copy: copyYes ? 'yes' : undefined, answer: oq ? oq.id : undefined, to: oq ? oq.sender : undefined, preset: preset ? preset.id : undefined, mode: originMode}).then(function (r) {
        if (!(r && r.answered)) drop();
        if (r && r.needConfirm && seq !== submitSeq) { keepText(origin, words, origin, text, oq && oq.id); return; }   // 问大小的工夫走开了：不在别的项目里弹这张卡，话和素材都留在原来那边
        if (r && r.needConfirm) { giveBack(origin); copyAsk = {oq: oq, quote: quoting, origin: origin, mode: originMode, originalText: text, mine: mine, paths: paths, preset: preset || null, bytes: r.needConfirm.bytes, free: r.needConfirm.free}; return; }
        var away = seq !== submitSeq, sent = !!r && r.ok !== false && r.asked !== false;
        var stay = !away && !!r && r.ok === false && !!r.error && origin === null && !!preset;   // 首页点的预设没交成：人留在首页，素材也留在首页；别的时候素材都跟着项目走
        if (r && r.created && r.folder) {
          forgetProject(r.folder);
          projectIds[r.folder] = r.projectId;
          saveDrafts();
        }
        settle(mine, r, sent, stay);
        if (sent && r.run) waitFor({run: r.run, folder: r.folder || origin, text: words, files: r.files || [], q: r.answered});
        if (sent && aim && aimed[origin]) aimed[origin] = aimed[origin].filter(function (a) { return a !== aim; });
        if (sent && !away && r.folder && !r.queued) landing.push({folder: r.folder, run: r.run, to: flight.to, words: shownWords, paths: paths, n: r.folder === origin ? flight.n : 0, at: Date.now()});   // 对话里出现它以前一直画着，不闪回空项目
        if (sent && !(origin === folder ? $('say').value : drafts[origin || ''] || '').trim()) delete aimed[origin || ''];   // 框里的字按下去就收走了：现在有的都是等的工夫新写的，留着
        if (away) {   // 建项目、复制的工夫用户点去了别的项目或首页：不把人拽回来；没交出去的话跟着它的素材回原来那个项目
          if (r && r.created) readRecents();
          if (!sent) keepText((r && r.folder) || origin, words, origin, text, oq && oq.id);
          if (r && (r.error || r.copyError)) show(r.error || r.copyError);
          return;
        }
        if (stay) {
          if (r.created) readRecents();
          giveBack(origin); show(r.error); return;
        }
        if (r && r.folder) { if (r.created) readRecents(); if (r.folder !== origin) { delete drafts[origin || '']; delete begun[origin || '']; } use(r.folder, true, null, true); }
        if (!sent) giveBack(folder);
        if (r && r.ok === false && r.error) { show(r.error); return; }
        if (r && r.skipped) show(t('lite.skipped', {n: r.skipped}));
        if (r && r.copyError) show(r.copyError);
        if (!(r && r.asked === false)) { if (window.LiteHome && LiteHome.clearChoice) LiteHome.clearChoice(); if (q && quoting === q) quoting = null; }
      }, function (e) { drop(); show(t('lite.fail') + why(e)); if (seq !== submitSeq) keepText(origin, words, origin, text, oq && oq.id); else giveBack(origin); }).then(function () { sending = false; freeAt = Date.now(); setTimeout(paint, 850); sendStep = null; mine.forEach(function (x) { x.going = x.off = false; }); keepStage(); pending = null; pendingFiles = 0; copyProg = null; tick(); paint(); });
    };
    if (!isFakeBase() && C.bases) {
      var age = Math.max(ai.dataAt, basesAt), stale = age > 0 && Date.now() - age >= 10000;
      var needFresh = age === 0 || !!noAiAsk || (noAiNow() && stale);
      if (!needFresh) {
        if (noAiNow()) { stopNoAi(); return; }
        goSend(); return;
      }
      checkingNoAi = true; take('look'); checkHold = {text: text, mine: mine, q: startOq && startOq.id}; paint();
      freshNoAi(age > 0).then(function () {
        if (seq !== submitSeq || folder !== startFolder) return;   // 问的工夫用户点去了别的项目：话和素材都留在原来那边，不发到换到的项目里
        checkingNoAi = false; sending = false;
        if (noAiNow()) { unhold(); stopNoAi(); return; }
        checkHold = null; goSend();
      });
      return;
    }
    if (noAiNow()) { stopNoAi(); return; }
    goSend();
  }
  // 还在看 AI 接好没有、话没交出去：没接 AI、走开、换页时原样放回框里（等的工夫又写的字留在后面）
  function unhold() {
    var h = checkHold; checkHold = null; if (!h) return;
    pending = null; pendingFiles = 0; sendStep = null; h.mine.forEach(function (x) { x.off = false; });
    if (h.text) { putAhead(folder || '', h.q, !!$('say').value.trim()); $('say').value = h.text + ($('say').value ? '\n' + $('say').value : ''); $('say').dispatchEvent(new Event('input')); }
  }
  function ownerCount() { return events.filter(function (e) { return e.layer === 'chat' && e.seat === 'owner'; }).length; }
  // 加素材、拖进来的文件先放在输入框上面一排，不马上发：说清楚想做什么，再和那句话一起交给 Viola（只要素材、不想说话的，直接点发送）。
  // 按项目各记各的（首页记在空名下）；放在这里只是记着在哪，原文件一个都不动，点 × 就是不带它
  // 记在这次打开的 sessionStorage 里：去剪辑页、旧界面再回来还在，关了软件就清
  var STAGE = 'lite-staged', stageBy = {}, PIC = /\.(png|jpe?g|webp|gif|bmp)$/i;
  try { var was = JSON.parse(sessionStorage.getItem(STAGE) || '{}'); Object.keys(was).forEach(function (k) { stageBy[k] = was[k].filter(function (x) { return x && typeof x.path === 'string'; }).map(function (x) { return {path: x.path, name: fileName(x.path), pic: ''}; }); }); } catch (e) { stageBy = {}; }
  function keepStage() { try { var o = {}; Object.keys(stageBy).forEach(function (k) { var l = stageBy[k].filter(function (x) { return !x.going; }); if (l.length) o[k] = l.map(function (x) { return {path: x.path}; }); }); sessionStorage.setItem(STAGE, JSON.stringify(o)); } catch (e) { /* 记不下：这一页里照样在 */ } }
  function staging() { return stageBy[folder || ''] || []; }
  function waiting() { return staging().filter(function (x) { return !x.off; }); }   // 输入框上面看得见的：正在交的那几个已经收走了
  function fileName(p) { return String(p).replace(/[\\/]+$/, '').split(/[\\/]/).pop(); }
  function stageFiles(list) {   // list：选好的、拖进来的那几个 File；同一个文件加两回只放一个
    if (window.ProjectOpen && window.ProjectOpen.drop(list)) return;   // 小薇工程文件：走打开那张卡，不当素材（../open-project-ui.js）
    var k = folder || '', had = stageBy[k] = stageBy[k] || [], raw = Array.prototype.slice.call(list || []), paths = C.pathsOf(raw), same = paths.length === raw.length;
    paths.forEach(function (p, i) {
      if (had.some(function (x) { return x.path === p; })) return;
      had.push({path: p, name: fileName(p), pic: same && PIC.test(p) ? URL.createObjectURL(raw[i]) : ''});
    });
    if (!paths.length) return; keepStage(); hintDone(); warmUp(); paint(); $('say').focus();
  }
  function unstage(gone) {
    gone.slice().forEach(function (x) { if (x.pic) URL.revokeObjectURL(x.pic); });
    Object.keys(stageBy).forEach(function (k) { stageBy[k] = stageBy[k].filter(function (x) { return gone.indexOf(x) < 0; }); }); keepStage();
  }
  // 发完一次，这次带走的每一个文件都按后台的回执对账（r.files：原来的路径 → 项目里那一份，没放进来的是空的）：
  // 话交出去了、文件也放进去了的才收起；别的留在输入框上面，跟到那个项目名下，已经复制进去的指到项目里那一份，再点一次发送就行
  function settle(list, r, sent, stay) {
    var at = {}; (r && r.files || []).forEach(function (x) { if (x.rel) at[x.path] = x.rel; });
    var left = sent && r.files ? list.filter(function (x) { return !at[x.path]; }) : sent ? [] : list;
    if (sent) unstage(list.filter(function (x) { return left.indexOf(x) < 0; }));
    if (!left.length || !r || !r.folder || stay) return;
    left.forEach(function (x) { if (at[x.path]) x.path = inProject(r.folder, at[x.path]); });
    Object.keys(stageBy).forEach(function (k) { stageBy[k] = stageBy[k].filter(function (x) { return left.indexOf(x) < 0; }); });
    stageBy[r.folder] = left.concat(stageBy[r.folder] || []); keepStage();
  }
  function inProject(f, rel) { return String(f).replace(/[\\/]+$/, '') + '\\' + rel.replace(/\//g, '\\'); }
  // 一句话（words）放回 to 那个项目：正开着它就放进框里，不然记进它的草稿，和那边已经写着的接在一起。from、typed：它原来在哪个项目的框里、那时写的是什么，先从那里拿走
  var awaiting = [], sendSeq = -1, flight = null;   // flight：正在交的那一句，从哪个项目的框里来、写的是什么
  // 核心还没回话的那几句也跟着这次打开走：去了剪辑页、换到旧界面才说没收，回来照样还得回去
  var WAIT = 'lite-awaiting';
  try { awaiting = JSON.parse(sessionStorage.getItem(WAIT) || '[]').filter(function (a) { return a && typeof a.run === 'string' && typeof a.folder === 'string' && typeof a.text === 'string'; }); } catch (e) { awaiting = []; }
  function keepWait() { try { sessionStorage.setItem(WAIT, JSON.stringify(awaiting)); } catch (e) { /* 记不下：这一页里照样在 */ } }
  function waitFor(a) { if (awaiting.some(function (x) { return x.run === a.run; })) return; awaiting = awaiting.concat(a); keepWait(); }
  function keepText(to, words, from, typed, q) {   // q：这句是在答哪一条，放回来以后还认得
    var b = $('say'), k = to || '', at = folder || '', was = from || '';
    if (typed) { if ((drafts[was] || '').trim() === typed) delete drafts[was]; if (at === was && b.value.trim() === typed) { b.value = ''; b.style.height = ''; } }
    var left = !!(at === was ? b.value : drafts[was] || '').trim(); if (typed && !left) { delete begun[was]; if (!words) delete aimed[was]; }
    if (!words) return;
    putAhead(k, q, !!(k === at ? b.value : drafts[k] || '').trim());
    if (q != null) aimAt(k, words, q);
    if (k === at) { b.value = words + (b.value ? '\n' + b.value : ''); b.dispatchEvent(new Event('input')); } else drafts[k] = words + (drafts[k] ? '\n' + drafts[k] : '');
  }
  // 去剪辑页、换到旧界面：框里和各个项目没发出去的字跟着这次打开走，回来还在；正在发的那一句不记（没交成主进程会还回来）
  var DRAFT = 'lite-drafts', projectIds = {};
  try { projectIds = JSON.parse(sessionStorage.getItem('lite-project-ids') || '{}') || {}; } catch {}
  try { var kept = JSON.parse(sessionStorage.getItem(DRAFT) || '{}'); Object.keys(kept).forEach(function (k) { if (typeof kept[k] === 'string') drafts[k] = kept[k]; }); if (drafts['']) $('say').value = drafts['']; } catch (e) { drafts = {}; }
  var since = null; try { since = JSON.parse(sessionStorage.getItem(BEGUN)); } catch (e) { /* 读不出：下面都当普通的话 */ }
  Object.keys(drafts).forEach(function (k) { if (drafts[k].trim()) begun[k] = String(since && since[k] || ''); });
  // 问题卡里打了一半的答复：按项目记着，去别的项目、换页再回来都还在那张卡里；交成了才清
  var TYPED = 'lite-typed';
  try { var half = JSON.parse(sessionStorage.getItem(TYPED) || '{}'); Object.keys(half).forEach(function (k) { if (half[k] && typeof half[k] === 'object') typedBy[k] = half[k]; }); } catch (e) { typedBy = {}; }
  typed = typedBy[folder || ''] = typedBy[folder || ''] || {};
  window.addEventListener('pagehide', function () {
    unhold();
    drafts[folder || ''] = $('say').value;
    Object.keys(aimed).forEach(function (k) { if (!(drafts[k] || '').trim()) delete aimed[k]; });
    saveDrafts();
  });
  function saveDrafts() {
    try { sessionStorage.setItem('lite-project-ids', JSON.stringify(projectIds)); sessionStorage.setItem(AIM, JSON.stringify(aimed)); sessionStorage.setItem(BEGUN, JSON.stringify(begun)); sessionStorage.setItem(DRAFT, JSON.stringify(drafts)); sessionStorage.setItem(TYPED, JSON.stringify(typedBy)); } catch (e) { /* 记不下：这一页里照样在 */ }
  }
  // 后台还回来的（发话的那一页已经走了，或者核心晚一点才说没收）：文件回到那个项目的输入框上面，话回到框里，原因说一句
  function putBack(m) {
    var k = m.folder || '', had = stageBy[k] = stageBy[k] || [];
    (m.files || []).forEach(function (x) { var p = x.rel && k ? inProject(k, x.rel) : x.path; if (!had.some(function (y) { return y.path === p; })) had.push({path: p, name: fileName(p), pic: ''}); });
    if (m.text) keepText(k, m.text, undefined, undefined, m.q);
    keepStage(); if (m.error) show(m.error); else if (m.skipped) show(t('lite.skipped', {n: m.skipped})); paint();
  }
  function checkSends() {   // 快照的 sends：核心晚一点才回的那几句，按 run 认
    var got = snap && snap.sends || {}, took = snap && snap.took || [], before = awaiting.length, received = [];   // took：项目停着时交的、已经进了项目记录的那几句
    awaiting = awaiting.filter(function (a) { var r = a.folder === folder && got[a.run]; if (!r) return a.folder !== folder || !took.includes(a.run); if (r.status === 'pending') return true; received.push(a.run); if (r.submitted === false || ['blocked', 'cancelled', 'crashed', 'unconfirmed'].includes(r.status)) { landing = landing.filter(function (x) { return x.run !== a.run; }); if (a.q != null) { delete answering[a.q]; delete picked[a.q]; } putBack({folder: a.folder, text: a.text, files: a.files, error: r.why, q: a.q}); } return false; });
    if (awaiting.length !== before) {
      keepWait();
      if (C.ackSends) C.ackSends(folder, received).catch(function () {});
    }
  }
  function paintStaged() {
    var box = $('staged'); if (!box) return; var list = waiting(), key = list.map(function (x) { return x.path; }).join('\n') + (sending ? '|s' : '');
    if (box._key === key) return; box._key = key; box.hidden = !list.length;
    box.innerHTML = list.map(function (x, i) {
      return '<span class="sfile" data-tip="' + esc(x.name) + '">' + (x.pic ? '<img src="' + esc(x.pic) + '" alt="">' : '<span class="fi">' + (VIDEO.test(x.path) ? I.film : AUDIO.test(x.path) ? I.note : I.file) + '</span>') + '<span class="nm">' + esc(x.name) + '</span>' +
        '<button class="fx" data-act="unstage" data-i="' + i + '" aria-label="' + esc(t('home.pickCancel') + ' ' + x.name) + '"' + (sending ? ' disabled' : '') + '><svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></span>';
    }).join('');
  }
  // 复制到哪了：done 是已经复制的字节数。只在它自己那个项目里（首页刚发的那一句，就在首页）画，别的项目里不冒出来
  L.onCopyProgress(function (p) {
    if (p && p.missed) { if (p.missed.wait) waitFor(p.missed.wait); putBack(p.missed); return; }
    if (p && p.step) { if (sending && sendStep && sendSeq === flight.seq) { sendStep = {k: p.step, n: p.n || 0, slow: p.step === sendStep.k && sendStep.slow}; paint(); } return; }   // 主进程报的：做到哪一步了
    copyProg = p && p.done < p.total && (folder ? p.folder === folder : sending && !!flight && !flight.from && flight.here) ? p : null; paint();
  });

  // ── 点击 ──
  function qOf(id) { return (snap && snap.for_owner || []).filter(function (q) { return String(q.id) === String(id); })[0]; }
  // 答一句：答复交出去以前按钮灰着；交出去了等后台把这个问题从 for_owner 拿掉（tick 里清 answering）。中途换了项目，回来的结果只动当时那个项目的记录
  function reply(q, text, label, index) {
    var ans = answering, pk = picked, tp = typed, f = folder;
    ans[q.id] = true; if (label) pk[q.id] = label; paint();
    C.answer(q.id, text, f, q.sender, q.listen && index != null ? [q.listen, q.lead, q.choices, index] : undefined).then(function (r) {
      if (r && (r.submitted === false || ['blocked', 'cancelled', 'crashed', 'unconfirmed'].includes(r.status))) throw Error(r.why || '');   // 核心没收：和报错一样，卡放回去
      if (r && (r.status === 'pending' || r.unseen) && r.run) waitFor({run: r.run, folder: f, text: text, files: [], q: q.id});
      if (label || (tp[q.id] || '').trim() === text) delete tp[q.id]; if (f === folder) tick();
    }).catch(function (e) { delete ans[q.id]; delete pk[q.id]; show(t('lite.fail') + why(e)); if (f === folder) paint(); });
  }
  function knPick(cid, iid, how) {
    var card = memCards.filter(function (c) { return String(c.id) === String(cid); })[0]; if (!card) return;
    var item = card.items.find(function (i) { return String(i.id) === String(iid); }); if (!item) return;
    var d = knDone[cid] = knDone[cid] || {};
    // 其余条目还在等用户选时，卡片可能刷新。只确认按下按钮时看过的冲突。
    d[iid] = {how: how, seen: Array.isArray(item.clash) ? item.clash.slice() : []}; paint();
    var open = card.items.filter(function (i) { return i.status !== 'approved' && !d[i.id]; });
    if (open.length) return;
    var keep = {}, swap = [], seen = {};
    card.items.forEach(function (i) {
      var pick = d[i.id], chosen = pick && pick.how === 'keep';
      if (i.status === 'approved' || chosen) keep[i.id] = null;
      if (chosen && pick.seen.length) { swap.push(i.id); seen[i.id] = pick.seen; }
    });
    // 没记成（后台回 ok:false 或报错）：这张卡的选择全放回去，按钮重新出来，可以再点
    C.userProfile('confirm', {memory: {card: card.id, keep: keep, replace: swap, seen: seen}}).then(function (r) {
      if (r && r.ok === false) throw Error(r.why || r.error || '');
      card.items.forEach(function (i) { if (d[i.id] && d[i.id].how === 'keep') i.status = 'approved'; }); paint();
    }).catch(function (e) { if (knDone[cid] === d) delete knDone[cid]; show(t('lite.fail') + why(e)); paint(); });
  }
  // 有一家 AI 能用，首页就不劝填 Key。usable 是 null（看不出）时：填过 Key 的线路、或在小薇里接好过一家，算接着
  function aiConnected() {
    if (!bases.length && !ai.data) return ai.had;   // 清单正在重读：照上一次的，按钮不一闪一闪
    var d = ai.data;
    ai.had = !!(d && (d.saved || (d.usable || []).length)) || bases.some(function (b) {
      if (!b || b.name === 'fake') return false;
      if (b.usable === true || b.unseen === 'saved') return true;
      return b.usable !== false && !b.unseen && (onboardState === 'done' || /_key$/.test(b.name) && (b.models || []).length > 0);
    });
    return ai.had;
  }
  function homeKeyButton() {
    return '<button class="btn soft sm" data-act="homekey"' + (ai.applying || ai.wait['deepseek:metered'] ? ' disabled' : '') + '>' + I.lock + esc(t('home.key.title')) + '</button>';
  }
  var ACT = {
    homekey: function () {
      if (ai.applying || ai.wait['deepseek:metered']) return;
      window.openHomeKey({C: C, t: t, esc: esc, lock: I.lock,
        cancelShared: function () { if (ai.job && ai.job.program === 'dsh') { ai.job = null; paint(); } },
        connected: function (warning, next) {
          onboardState = 'done';
          connectOpen = false;
          ai.pick = 'deepseek:metered';
          ai.warn[ai.pick] = warning;
          delete ai.said[ai.pick];
          ai.note = warning || next;   // 首页只留要用户动手的（没余额）和花哪把 Key 的钱
          ai.noteBad = false;
          ai.data = null;
          ai.dataAt = 0;
          afterConnect(true);
        }
      });
    },
    // 答复里只写叫法，不带说明：允许发送、现在下载、导入这些，收的那头（core/desk/standing.py 和各插件）只认「就按「叫法」来」，手机发的也是这句。几个选项叫法一样时才写整句，不然分不清点的是哪一个
    choose: function (b) { var q = qOf(b.dataset.q), i = +b.dataset.i; if (!q || !q.choices[i]) return; var names = q.choices.map(function (c) { return splitChoice(c).name; }), one = names.indexOf(names[i]) === names.lastIndexOf(names[i]); reply(q, t('lite.pickAnswer', {name: one ? names[i] : q.choices[i]}), i + 1, i); },
    qyes: function (b) { var q = qOf(b.dataset.q); if (q) reply(q, t('lite.yes') + '。' + QUOTE.exec(q.text)[0]); },
    qno: function (b) { var q = qOf(b.dataset.q); if (q) reply(q, t('lite.no') + '。'); },
    qsend: function (b) { var q = qOf(b.dataset.q), i = document.querySelector('[data-qin="' + b.dataset.q + '"]'); if (q && i && i.value.trim()) reply(q, i.value.trim()); },
    knkeep: function (b) { knPick(b.dataset.c, +b.dataset.i, 'keep'); },
    kndrop: function (b) { knPick(b.dataset.c, +b.dataset.i, 'drop'); },
    outstop: function (b) {
      var f = b.dataset.f, r = recents.filter(function (x) { return x.folder === f; })[0]; if (!r || !r.out || outStop[f]) return;
      outStop[f] = r; paintOut();
      C.outsideStop(f, r.out.jobs).then(function (a) { if (a.mixed) show(t('out.mixed')); else if (!a.stopped) show(t('out.stopFail', {names: outNames(r)})); }, function (e) { show(why(e)); })
        .then(readRecents).then(function () { delete outStop[f]; paintOut(); if (folder === f) paint(); });   // 在项目里等着的：说话框右边那个「正在停」也换回来
    },
    unqueue: function () { var f = folder; onFolder(function () { return C.unqueue(); }).then(function (texts) { var back = (texts || []).join('\n'), b = $('say'); if (f !== folder) { if (back) keepText(f, back); return; } if (back) { putAhead(f || '', null, !!b.value.trim()); b.value = back + (b.value ? '\n' + b.value : ''); paintAim(); } tick(); }, function (e) { show(why(e)); }); },
    goedit: function () { if (folder) L.openClassic({page: 'cut', folder: folder}).catch(function (e) { show(t('lite.fail') + why(e)); }); },
    gopv: function () { if (folder) L.openClassic({page: 'previs', folder: folder}).catch(function (e) { show(t('lite.fail') + why(e)); }); },
    // 成片卡的「打开所在文件夹」：交给预览那条「在资源管理器中显示」，打开文件夹并选中这条成片；文件已经不在了只说这一件。
    // 项目路径用后台快照里的写法（和主进程认的项目一致），没有快照时用页面记的
    reveal: function (b) { C.preview('reveal', {folder: (snap && snap.folder) || folder, rel: b.dataset.rel}).catch(function (e) { show(why(e)); }); },
    pickfiles: function () { pickFiles(); },
    unstage: function (b) { var x = waiting()[+b.dataset.i]; if (x && !sending) { unstage([x]); paint(); $('say').focus(); } },
    openfolder: function () { openFolder(); }, openviola: function (b) { window.ProjectOpen.pick(b); },
    teamopen: function () { teamOpen = true; paint(); }, teamclose: function () { teamOpen = false; paint(); },
    member: function (b) { if (window.LiteMembers) window.LiteMembers.open(b.dataset.seat, b); },
    pickai: function (b) { if (b.dataset.v !== 'custom') { ai.form.key = ''; if ($('customKey')) $('customKey').value = ''; } ai.pick = b.dataset.v; ai.note = ''; ai.whyOpen = false; paint(); },   // 换了一家：「其他」里填了一半的 Key 不留
    aigo: function () { aiAct(); }, ailook: function () { aiAct('look'); }, aiwhy: function () { ai.whyOpen = !ai.whyOpen; paint(); },
    aicancel: function () { cancelJob(); ai.note = ''; ai.noteBad = false; paint(); },
    // 先跳过：记成 skipped（下次打开不再拦），进软件；没接 AI 时说话，直接提示并给去接 AI 的入口
    aiskip: function () { if (ai.applying) return; C.onboard('mark', {state: 'skipped'}).then(function () { onboardState = 'skipped'; connectOpen = false; ai.note = ''; ai.noteBad = false; afterConnect(false); }, function (e) { ai.note = why(e); ai.noteBad = true; paint(); }); },
    goconnect: function () {
      var typed = $('say').value.trim();
      connectBack = noAiAsk ? {at: folder, draft: typed || noAiAsk.text || '', paths: (noAiAsk.paths || []).filter(function (p) { return !(noAiAsk.mine || []).some(function (x) { return x.path === p && staging().indexOf(x) < 0; }); }), preset: noAiAsk.preset || null, copyYes: !!noAiAsk.copyYes, asked: noAiAsk.text || '', mine: noAiAsk.mine || [], oq: noAiAsk.oq || null, quote: noAiAsk.quote || null}
        : {at: folder, draft: typed || lastOwnerText() || '', paths: [], preset: null, copyYes: false, asked: null, mine: [], oq: null};
      connectOpen = true; sheet = ''; ai.note = ''; ai.noteBad = false;
      aiScan(); paint();
    },
    aipick: function () {   // 装在别处的（终端里能用的那份）：系统选文件窗口选它，后台核对名字、起得来、不在项目里才记住（program_finder.remember），再只看这一家
      var c = pickedChip(chips()); if (!c) return;
      C.onboard('pick', {program: c.it.id}).then(function (r) { if (!r || r.cancelled) return; if (r.ok === false) return sayAt(c.id, r.why || t('lite.fail'), true); return aiScan(c.it.id); }, function (e) { sayAt(c.id, why(e), true); });   // 没认上的原因记在这一家名下
    }, aifind: function () { aiAnswer(true); }, aiself: function () { aiAnswer(false); },
    aiscan: function () { ai.note = ''; ai.noteBad = false; aiScan(); }, getkey: function () { aiAct('getkey'); }, aikey: function () { aiAct('key'); },
    aicustom: function () { aiAct('custom'); }, aiuseroute: function (b) { aiAct('use', b.dataset.v); },
    aisheet: function () { openSheet('ai'); },
    closeset: function () { sheet = ''; paint(); },
    acpset: function () { sheet = ''; paint(); openSettings('acp'); },   // ACP 程序要确认启动命令：在新界面的设置里「ACP 程序」那一栏确认，不跳旧界面
    postuse: function (b) { postDecide(b.dataset, '用'); }, postback: function (b) { postDecide(b.dataset, '退回'); }, postdrop: function (b) { postDrop(b.dataset); },
    pubgo: function (b) { pubAct('card-send', b.dataset.card); }, pubno: function (b) { pubAct('card-hold', b.dataset.card); }, pubpeek: function () { C.browser('open'); }, pubopen: function () { C.browser('open'); }, loginopen: function () { C.browser('open'); },
    copyyes: function () {
      var a = copyAsk; copyAsk = null;
      if (!a || a.origin !== folder || a.originalText !== $('say').value.trim() || (a.mine || []).some(function (x) { return staging().indexOf(x) < 0; }) || (a.mode && a.mode !== LiteHome.mode()) || (a.quote || null) !== (quoting || null) || (a.oq && (!qOf(a.oq.id) || answering[a.oq.id]))) { show(t('preset.changed')); paint(); return; }
      submit(a.paths, true, a.preset);
    }, copyno: function () { copyAsk = null; paint(); }, copystop: function () { L.cancelCopy(); },
    quitstop: function () { C.quit(); }, quitstay: function () { quitAsk = null; paint(); },
    updcheck: function () { updCheck(); },
    quotaagain: function () { quotaLoad(); },
    copymsg: function (b) { var e = said(b.dataset.id); if (e) copyText(viewOf(e.text).main).then(function () { show(t('msg.copied'), true); }, function (x) { show(why(x)); }); },
    quotemsg: function (b) { var e = said(b.dataset.id); if (!e) return; quoting = {id: e.id, name: nameOf(e.seat), text: clip(flat(viewOf(e.text).main), 200)}; paint(); $('say').focus(); },
    quotex: function () { quoting = null; paint(); $('say').focus(); },
    // 点了 ×：这句不再是回答。等着复制、等着接 AI 的那句也一起放开，后面从哪条路再发出去都是普通的话
    aimx: function () { var k = folder || ''; delete aimed[k]; begun[k] = ''; [copyAsk, noAiAsk, connectBack].forEach(function (x) { if (x) x.oq = null; }); paint(); $('say').focus(); },
    nudge: function (b) { var k = NUDGE[b.dataset.k]; if (!k || sending) return; $('say').value = t(k[1]); submit(); }
  };
  // 交上去的是卡片上写着的那一份、那一次：点的工夫又重做过、又断过一次的，软件认得出你看着的不是它
  function postDecide(card, state) {
    if (card.folder !== folder) return;
    C.post('decide', Object.assign({folder:card.folder, id:card.id, state:state, seen:card.output, seen_spec:card.spec}, card.undone ? {undone:card.undone} : {}))
      .catch(function (e) { show(t('lite.fail') + why(e)); }).then(readPost).then(paint);
  }
  function postDrop(card) {
    if (card.folder !== folder || !card.undone) return;
    C.post('drop', {folder:card.folder, id:card.id, seen:card.undone})
      .catch(function (e) { show(t('lite.fail') + why(e)); }).then(readPost).then(paint);
  }
  function pubAct(name, id) {
    C.browser(name, id).then(function (r) { var s = r && r.state; show(r && r.done === false ? t('lite.pubDone') : s === 'sent' ? t('lite.pubSent') : s === 'unknown' ? t('lite.pubUnknown') : s === 'gone' ? t('lite.pubGone', {site: pubSite}) : s === 'held' ? t('lite.pubHeld') : ''); return readPublish(); }, function (e) { show(name === 'card-send' ? t('lite.pubUnknown') : t('lite.fail') + why(e)); }).then(paint);
  }
  document.addEventListener('click', function (e) {
    // 标题栏额度那张小卡：点到卡和按钮以外的地方就收起
    if (quota.open && !e.target.closest('#quotaPop, #quotaBtn')) { quota.open = false; paintQuota(); }
    // 窄窗口里展开的成员栏盖在对话上：点它外面任何一处就收起，不用去找「收起」
    if (teamOpen && !e.target.closest('#team, #memberPop')) { teamOpen = false; paintTeam(); }
    var b = e.target.closest('[data-act]'), fn = b && (ACT[b.dataset.act] || (OTH && OTH.acts[b.dataset.act])); if (fn && !b.disabled) { e.preventDefault(); fn(b); return; }
    var p = e.target.closest('[data-proj]'); if (p) { go(p.dataset.proj); return; }
    if (e.target === $('scrim')) { sheet = ''; paint(); }
  });
  document.addEventListener('input', function (e) { var q = e.target.dataset && e.target.dataset.qin; if (q) typed[q] = e.target.value; });
  document.addEventListener('compositionstart', function (e) { if (e.target.dataset && e.target.dataset.qin) { ime = e.target; imeAt = folder; } });
  document.addEventListener('compositionend', function (e) { if (e.target !== ime) return; if (imeAt === folder) typed[ime.dataset.qin] = ime.value; ime = null; if (imeLate) { imeLate = false; setTimeout(paint, 0); } });
  // 对话里选中了字，右键给一个「复制」（新界面没有系统的右键菜单）。点它不把选区点没，复制的就是选中的那些字
  var selMenu = $('selMenu'); selMenu.textContent = t('sel.copy');
  function selected() { var s = window.getSelection(), col = $('col'); return s && !s.isCollapsed && col && col.contains(s.anchorNode) ? s.toString() : ''; }
  function selHide() { selMenu.hidden = true; }
  document.addEventListener('contextmenu', function (e) {
    if (!(e.target.closest && e.target.closest('#col')) || !selected().trim()) return selHide();
    e.preventDefault(); selMenu.hidden = false;
    selMenu.style.left = Math.max(4, Math.min(innerWidth - selMenu.offsetWidth - 4, e.clientX)) + 'px'; selMenu.style.top = Math.max(4, Math.min(innerHeight - selMenu.offsetHeight - 4, e.clientY)) + 'px';
  });
  selMenu.addEventListener('mousedown', function (e) { e.preventDefault(); });
  selMenu.onclick = function () { document.execCommand('copy'); selHide(); };
  document.addEventListener('mousedown', function (e) { if (e.target !== selMenu) selHide(); }, true);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') selHide(); });
  window.addEventListener('blur', selHide); $('scroll').addEventListener('scroll', selHide);
  document.addEventListener('keydown', function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key === ',' && !$('gearBtn').closest('.bare')) { e.preventDefault(); openSettings(); return; }   // 和旧界面一样 Ctrl+, 打开设置
    if (e.key === 'Escape' && !e.defaultPrevented && window.LiteSettings && window.LiteSettings.isOpen()) { window.LiteSettings.close(); return; }   // 焦点还在左栏时按 Esc 也收起设置（焦点在设置里由设置自己收）
    if (e.key === 'Escape' && sheet) { sheet = ''; paint(); }
    else if (e.key === 'Escape' && teamOpen) { teamOpen = false; paintTeam(); var tb = document.querySelector('#team .topen'); if (tb) tb.focus({preventScroll: true}); }
    else if (e.key === 'Escape' && quoting && e.target.id === 'say') { quoting = null; paint(); }
    if (e.key === 'Escape' && quota.open) { quota.open = false; paint(); }
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229 && e.target.dataset && e.target.dataset.qin) { var b = document.querySelector('[data-act="qsend"][data-q="' + e.target.dataset.qin + '"]'); if (b) b.click(); }
    if (e.key === 'Enter' && e.target.id === 'keyIn') aiAct('key');
  });
  $('send').onclick = function () { var working = snap && snap.project && snap.project.code === 'working', empty = !$('say').value.trim() && !waiting().length; if (empty && stopHeld()) return;
    if (working && empty) onFolder(function () { return C.cancel(); }).catch(function (e) { show(why(e)); }); else submit(); };
  $('say').addEventListener('beforeinput', function () { var ta = $('say'); if (ta.value && ta.selectionStart === 0 && ta.selectionEnd === ta.value.length) forget(folder || ''); });   // 全选以后打字、粘贴：整句换掉了
  // 说话框跟着字长高。只在后面接着打字时框只会变高：装得下就不动它。每打一个字都先压回一行再量，会把整页对话一起重排两遍
  var fitted = null;
  function fitSay(ta) {
    var v = ta.value, w = ta.clientWidth, h = ta.style.height;
    if (!(fitted && h === fitted.h && w === fitted.w && v.indexOf(fitted.v) === 0 && (h === '160px' || ta.scrollHeight <= ta.clientHeight))) {
      ta.style.height = '42px'; h = Math.min(160, ta.scrollHeight) + 'px'; ta.style.height = h;
    }
    fitted = {v: v, w: w, h: h};
  }
  $('say').addEventListener('input', function () { var ta = $('say'), k = folder || '', qs = openQs(); if (!ta.value.trim()) forget(k); else if (begun[k] === undefined) begun[k] = qs.length === 1 && !qs[0].listen ? String(qs[0].id) : ''; paintAim(); fitSay(ta); if (ta.value.trim()) warmUp(); var w = snap && snap.project && snap.project.code === 'working'; paintSend(w); paintNudge(w); });
  // 首页开始写字、放素材了：多半要新建项目，先让主进程把那个后台起好，省下等它启动的几秒
  var warmed = false;
  function warmUp() { if (warmed || folder || !L.warm) return; warmed = true; L.warm().catch(function () {}); setTimeout(function () { warmed = false; }, 60000); }
  $('say').onkeydown = function (e) { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } };
  // presetPending：点了预设、正在选素材。选好了带着预设发；选文件的框点了取消就什么都不发
  // now：选好就发（点了要素材的预设、首页卡的话已经写好按了回车）；别的都是先放到输入框上面，说完再一起发
  var presetPending = null;
  function pickFiles(p, now) { presetPending = {preset: p || null, now: !!(p || now), folder: folder, mode: !folder && window.LiteHome && LiteHome.mode()}; $('files').click(); }   // 开选文件的框都走这里：不是点预设开的就不带上一回没用掉的预设
  $('addBtn').onclick = function () { pickFiles(); };
  $('files').onchange = function () { var list = Array.prototype.slice.call(this.files || []), p = presetPending; presetPending = null; this.value = ''; if (!list.length) return;
    if (p && (p.folder !== folder || p.mode && p.mode !== LiteHome.mode())) { show(t('preset.changed')); return; }
    stageFiles(list); if (p && p.now) submit([], false, p.preset);   // 选好就发的也先放在输入框上面再发：等你答应复制、没交成、中途走开，选过的都还在
  };
  $('files').addEventListener('cancel', function () { var p = presetPending; presetPending = null; if (p && p.now && window.LiteHome && LiteHome.clearChoice) LiteHome.clearChoice(); });   // 只是加素材时取消：首页点好的那张卡还算数
  // 说话框旁「预设」（presets.js）：在项目里点一个就直接开工，用项目里的素材（没有的话 preset 插件让 Viola 先看 素材/、对不上再问）；
  // 首页说话框空着才先选素材，选好就开工；首页写了话（比如 AI 生成短片只有文字脚本）就直接开工，项目名取这句话。
  // whole（预设.json 写了 whole_project，比如一键整理素材）：照整个项目的素材做，在项目里点了直接发、不带素材；
  // 首页没有项目可整理：说一句，打开「打开文件夹」那个选框，项目开了再点一次（不自动发：选来的文件夹不一定把素材放在 素材/ 里）
  function presetNeedsFiles() { return !folder && !$('say').value.trim() && !staging().length; }
  $('presetPop').setAttribute('aria-label', t('preset.title'));
  if (window.LitePresets) window.LitePresets.attach({api: C, t: t, button: $('presetBtn'), pop: $('presetPop'),
    hint: function () { return t(presetNeedsFiles() ? 'preset.hintPick' : folder ? 'preset.hintChat' : 'preset.hintText'); },
    choose: function (p) { if (sending) return; if (p.whole && !folder) { show(t('preset.wholeHome', {name: p.name})); openFolder(); } else if (presetNeedsFiles()) { if (!(window.LiteHome && LiteHome.choose && LiteHome.choose(p.id))) pickFiles(p); } else submit([], false, p); }});
  else $('presetBtn').hidden = true;
  // 首页四个模式和预设卡（home-modes.js）：带预设编号的卡和说话框旁「预设」走同一条路；话填进说话框、选素材都用这里现成的
  if (window.LiteHome) LiteHome.attach({t: t, esc: esc, api: C, home: isHome, folder: function () { return folder; }, reply: reply, qOf: qOf, repaint: paint,
    // 说话框里有用户自己打的字（不是上一张卡填的）：卡上的话接在后面，不覆盖
    fill: function (s, last) { var ta = $('say'), v = ta.value.replace(/\s+$/, ''); s = v && v !== last ? v + '\n' + s : s; ta.value = s; ta.dispatchEvent(new Event('input')); ta.focus(); try { ta.setSelectionRange(s.length, s.length); } catch (e) {} },
    pickFiles: function () { pickFiles(LiteHome.choice(), true); },
    preset: function (id) {
      var f = folder, activeMode = LiteHome.mode();   // 读预设单子的工夫换了项目：不往换到的项目里发
      Promise.resolve().then(function () { return C.jobPresets(); }).then(function (list) {
        if (f !== folder || activeMode !== LiteHome.mode() || !LiteHome.choice() || LiteHome.choice().id !== id) return;
        var p = (Array.isArray(list) ? list : []).filter(function (x) { return x && x.id === id; })[0];
        if (!p) { LiteHome.clearChoice(); show(t('preset.gone')); } else if (!sending) { if (presetNeedsFiles()) pickFiles(p); else submit([], false, p); }
      }, function (e) { show(why(e)); });
    }});
  $('newBtn').onclick = goHome;
  $('nav-home').onclick = goHome;
  // 左上角小房子：回新界面自己的首页，留在新界面里（不是点了退回旧界面的主页）
  $('homeBtn').onclick = goHome;
  $('homeBtn').setAttribute('aria-label', t('top.homeTip'));
  // 设置：旧界面那一整页设置原样放进新界面（lite/settings-host.js），不切到旧界面
  $('gearBtn').onclick = function () { openSettings(); };
  // 「检查更新」：点了让后台查（见 updCheck）；额度：点开看每家，超过两分钟没查就再查
  $('updBtn').onclick = function () { updCheck(); };
  $('quotaBtn').onclick = function () {
    quota.open = !quota.open;
    if (quota.open && !quota.busy && (!quota.at || Date.now() - quota.at > 120000 || quota.err)) quotaLoad(); else paint();
  };
  $('classicBtn').onclick = function () { hintDone();
    try { if (folder) localStorage.setItem('creator-switch-folder', JSON.stringify({folder: folder, at: Date.now()})); else localStorage.removeItem('creator-switch-folder'); } catch (e) { /* 记不下：旧界面照旧先到首页 */ }   // 正开着一个项目：换过去也接着开它
    L.setUi('classic').catch(function (e) { show(why(e)); }); };
  $('classicHintOk').onclick = hintDone;
  // 反馈：用旧界面那个右下角按钮和面板（feedback-ui.js），发送走同一条 creator.feedback
  if (window.CreatorFeedback) window.CreatorFeedback.attach({api: C, current: function () { return {page: 'lite', folder: folder || null, name: snap && snap.project && snap.project.name || null, transcript: null}; }});
  // 打开小薇工程的那张卡，和旧界面同一份。解好以后主进程自己换到剪辑页，这里只把左栏的项目重读一遍
  if (window.ProjectOpen) window.ProjectOpen.attach({api: C, tell: function (s) { show(s); }, update: function () { openSettings('about'); }, opened: function () { readRecents().then(paint); },
    btn: {main: 'btn lime sm', side: 'btn soft sm'}});
  $('film-go').onclick = function () { if (window.FilmChat) FilmChat.review(); };
  $('cut-go').onclick = function () { ACT.goedit(); };
  $('previs-go').onclick = function () { ACT.gopv(); };
  Array.prototype.forEach.call(document.querySelectorAll('[data-window]'), function (b) { b.onclick = function () { C.windowControl(b.getAttribute('data-window')); }; });
  // 接 AI 那一页没有输入框，拖进来的文件没处放：不收，也不亮那层提示
  document.addEventListener('dragover', function (e) { e.preventDefault(); if (mode() !== 'connect') $('drag').classList.add('show'); });
  document.addEventListener('dragleave', function (e) { if (!e.relatedTarget) $('drag').classList.remove('show'); });
  document.addEventListener('drop', function (e) { e.preventDefault(); $('drag').classList.remove('show'); var list = e.dataTransfer && e.dataTransfer.files ? e.dataTransfer.files : []; if (mode() !== 'connect') stageFiles(list); else if (window.ProjectOpen) window.ProjectOpen.drop(list); });   // 别人发来的工程不接 AI 也能打开
  // 托盘里点退出、还有活在干：设置开着就先收起（不然退出确认被盖在下面），焦点放在「先不退」上，一按回车不会误退
  C.onQuitAsk(function (w) {
    quitAsk = w || {}; if (window.LiteSettings && window.LiteSettings.isOpen()) window.LiteSettings.close();
    paint(); var b = document.querySelector('#col [data-act=quitstay]'); if (b) b.focus({preventScroll: true});
  });
  if (L.onCovered) L.onCovered(cover);
  C.onMemory(function () { readMemory().then(paint); });
  C.onEvent(function (m) { if (m && m.message) show(String(m.message)); });
  // 鼠标停到（或者用键盘走到）一个要等的按钮上：趁还没点下去先备着，点了马上有。只是路过的不算。备好的过一阵没用上会自己放掉，不长期占内存
  var nearT, nearOne = null;
  function hoverRail(ev) {
    var el = ev.target.closest && ev.target.closest('[data-proj],#gearBtn,#cut-go'); if (el === nearOne) return; clearTimeout(nearT); nearOne = el; if (!el) return;
    nearT = setTimeout(function () {
      if (el.dataset.proj) { if (el.dataset.proj !== folder && C.nearProject) C.nearProject(el.dataset.proj); }
      else if (el.id === 'gearBtn') { if (window.LiteSettings && LiteSettings.prepare) LiteSettings.prepare(); }
      else if (folder && !covered && L.prepareCut) L.prepareCut(folder).catch(function () {});
    }, 60);
  }
  document.addEventListener('mouseover', hoverRail); document.addEventListener('focusin', hoverRail);
  // 悬停提示（原型同款）
  var tip = $('tip'), tipT;
  document.addEventListener('mouseover', function (ev) {
    var el = ev.target.closest && ev.target.closest('[data-tip],[data-tip-k]'); clearTimeout(tipT); tip.classList.remove('show'); if (!el) return;
    tipT = setTimeout(function () {
      tip.textContent = el.dataset.tip || t(el.dataset.tipK); var r = el.getBoundingClientRect(), inRail = el.closest('.rail');
      tip.style.left = (inRail ? r.right + 8 : Math.min(innerWidth - 270, Math.max(8, r.left))) + 'px';
      var h = tip.offsetHeight; tip.style.top = (inRail ? r.top + r.height / 2 - 14 : (r.bottom + 18 + h > innerHeight ? r.top - 4 - h : r.bottom + 8)) + 'px';   // 几行就量几行高：下面放不下整条就摆到上面
      tip.classList.add('show');
    }, 600);
  });

  // 项目归档（archive.js）用的口子：取 arch.* 的字、现在是哪个项目、离开它（收起来的正是眼前这个）、重读左栏
  function forgetProject(f) {
    shelf = shelf.filter(function (x) { return x.folder !== f; });
    (stageBy[f] || []).forEach(function (x) { if (x.pic) URL.revokeObjectURL(x.pic); });
    delete projectIds[f]; delete stageBy[f]; delete drafts[f]; delete typedBy[f]; delete aimed[f]; delete begun[f];
    landing = landing.filter(function (x) { return x.folder !== f; });
    awaiting = awaiting.filter(function (x) { return x.folder !== f; });
    keepStage(); keepWait(); saveDrafts();
  }
  window.LiteShelf = {forget:forgetProject, t: function (k, v) { return t('arch.' + k, v); }, folder: function () { return folder; }, leave: function () { use(null); }, open: function (f) { go(f); }, reload: function () { slowAt = 0; return readRecents().then(paintRail); },
    // 左栏改名（rename.js）：标题、左栏、首页马上换上新名字，不等下一轮读后台
    word: function (k) { return t(k); }, nameOf: function (f) { var r = recents.filter(function (x) { return x.folder === f; })[0]; return r ? r.name : base(f); },
    renamed: function (f, name) {
      if (f === folder && snap && snap.project) snap.project = Object.assign({}, snap.project, {name: name});
      return readRecents().then(function () { lastSig = ''; paint(); tick(); });
    }};

  // 成员面板（members.js）取数据的口子：成员、清单、项目、换完以后重读
  if (window.LiteMembers) window.LiteMembers.attach({api: function () { return C; }, t: t, esc: esc, seats: seatsList, nameOf: nameOf, face: function (seat) { return face(seat, 'idle'); },
    folder: function () { return folder; }, bases: function () { return bases; }, setBases: function (b) { bases = b; $('team')._key = ''; paintTeam(); },
    state: function (s) { return look(s).st; }, changed: function () { $('team')._key = ''; lastSig = ''; tick(); }});

  // 审片（../film-review/chat.js）：成片卡上的按钮、审片页、角上的小弹窗、点了提醒带人过去
  if (window.FilmChat) FilmChat.attach({api: C, under: $('main'), folder: function () { return folder; }, col: function () { return $('col'); }, scroll: function () { return $('scroll'); }, show: show, why: why, go: go,
    chatting: function () { return !covered && mode() === 'chat' && !$('main').inert && !$('main').classList.contains('inlib') && !(window.LiteSettings && window.LiteSettings.isOpen()); },
    clear: function () { if (window.LiteSettings && window.LiteSettings.isOpen()) window.LiteSettings.close(); if (sheet) { sheet = ''; paint(); } }, repaint: paint, sent: function () { atEnd = true; tick(); setTimeout(tick, 1200); toEnd($('scroll')); }});

  // ── 开场 ──
  Array.prototype.forEach.call(document.querySelectorAll('[data-t]'), function (n) { n.textContent = t(n.dataset.t); });
  // 左栏的图标和旧界面左栏是同一份（ui/icons.js）
  Array.prototype.forEach.call(document.querySelectorAll('[data-icon]'), function (n) { n.innerHTML = (window.ICONS && window.ICONS[n.dataset.icon]) || ''; });
  $('newBtn').setAttribute('aria-label', t('rail.newTip'));
  // 页面的架子画出来就告诉主进程「画好了」：读后台（bootstrap）在新装的电脑上可能要十几秒，不能拿它算新界面坏了；读不到后台再自己报 fail
  applySize();   // 界面大小和旧界面同一份设置
  applyMotion();   // 头像动不动：旧界面设置里那一项（creator-figure-motion），新界面的头像也照它
  applyView();   // 对话宽度、时间格式、消息动效：同上
  paint(); booted = true; L.ready();
  // 打开软件那一下（主进程说这是这次启动第一次进新界面，launch）照设置走：默认停在首页看各项目的进度，选了「最近的项目」才直接进去；
  // 从剪辑页、白模页回来（lite-host 的 back）：回刚才那个项目，点的是旧界面标题栏里的小房子就回首页；从旧界面切回来（不是 launch）回到原来的项目
  // 读后台没读到（慢电脑上后台忙，首页三张卡的状态超了期限）：页面照样起来，在页面上说一句，左栏照上次记下的样子画、过后再读；
  // 不当成新界面坏了换旧界面（旧界面连的是同一个后台，换过去也一样慢，原来这样每次慢启动都被换成旧界面）。
  // 等后台的这段时间用户已经自己开了项目或说了话（folder 有了）：不再把他带去上次的项目或首页
  // 要去哪儿不用问后台就知道的（停在首页、从剪辑页回到刚才那个项目），不等后台：页面先能用，后台读到什么再补。
  // 只有「打开就进最近的项目」、从旧界面切过来这两种要先等它说是哪个项目
  var bootErr = null, late = null;
  Promise.all([L.ui().then(null, function () { return null; }), C.pref ? C.pref('liteStart').then(null, function () { return null; }) : null, quickRecents()]).then(function (r) {
    var u = r[0] || {}, back = u.back, known = back ? back.to === 'home' || !!back.folder : u.launch === true && r[1] !== 'recent';
    if (back && known) return [null, r[0], r[1]];   // 从剪辑页、白模页回来：后台一直开着，不用再开一遍上次的项目
    var boot = C.bootstrap().then(null, function (e) { bootErr = e; return null; });
    if (known) { late = boot; return [null, r[0], r[1]]; }
    return boot.then(function (b) { return [b, r[0], r[1]]; });
  }).then(function (r) {
    var b = r[0], u = r[1] || {}, back = u.back, f = back && (back.to === 'home' ? null : back.folder || b && b.project && b.project.folder); startPref = r[2]; fakeOnly = !!u.fake;
    if (late) late.then(function () { if (bootErr) show(t('lite.noBackend') + why(bootErr)); });
    if (folder) {}
    else if (back) { if (f) use(f); else C.viewing('home', null); }
    else if (b && b.project && b.project.folder && (u.launch !== true || startPref === 'recent')) use(b.project.folder); else C.viewing('home', null);
    if (bootErr) show(t('lite.noBackend') + why(bootErr));   // 没开项目（停在首页、从旧界面某个项目切过来这边没开）：不再算你看着那个项目
    if (u.jumpError) show(t('lite.jumpFail') + u.jumpError);
    started = true;
    window.liteReady = true;
    paint(); $('say').focus(); if (window.FilmChat) FilmChat.goto(); if (back && back.to === 'update') openSettings('about');   // 从剪辑页点了提醒、这一页是重新加载的：接着带过去
    setInterval(function () { tick(); slow(); }, 1000);
    setInterval(sayTick, 110);
    // 更新：先读一次现在的状态（后台定时检查下好了新版，按钮就亮），之后每分钟再读；额度：打开几秒后查一次，之后每 10 分钟（和旧界面一样）
    updRead().then(paint);
    setInterval(function () { if (covered) return; if (!document.hidden && !upd.busy && Date.now() - upd.at > 60000) updRead().then(paintUpd); if (!document.hidden && quota.at && Date.now() - quota.at > 600000) quotaLoad(); }, 5000);
    setTimeout(quotaLoad, 2500);
    readStatus().then(function () {
      if (onboardState === 'new' && ai.look !== null) aiScan(); else paint();
      // 打开软件那一下、第一次打开那步已经过了：上次没装上（入口没好、全没成）又没点过「先不用」的，入口能用了再问一次（into-others.js）
      if (OTH && onboardState && onboardState !== 'new' && u.launch === true) (L.aiCurrent ? L.aiCurrent(null).then(function (c) { return c && c.defaults && c.defaults.base || ''; }, function () { return ''; }) : Promise.resolve('')).then(OTH.laterAsk);
    });
    C.pack().then(function (p) {
      pack = p && p.manifest && p.manifest.characters ? p : null; window.CREATOR_FIGURE_PACK = pack;
      if (pack) $('dragImg').src = face('viola', 'you', 'b');
      $('body').dataset.mode = ''; lastSig = ''; paint();
    }, function () {});
    loadBases(false);
    readRecents().then(paint);
  }, function (e) { try { L.fail(t('lite.noBackend') + why(e)); } catch (x) {} });

  // 自查用：读页面现在的样子。只在自查窗口里挂（主进程自查时给页面带 ?check=1），正式页面没有
  if (/[?&]check=1(&|$)/.test(location.search)) window.liteDebug = {
    folder: function () { return folder; },
    mode: mode,
    home: isHome,
    lines: function () { return Array.prototype.map.call(document.querySelectorAll('#col .me .b, #col .vi .txt > p, #col .vi .txt > .said, #col .vi .txt > .oops > .ot'), function (n) { return (n.closest('.me') ? t('lite.you') : 'Viola') + '：' + n.textContent; }); },
    cards: function () { return Array.prototype.map.call(document.querySelectorAll('#col [data-kind]'), function (n) { return n.dataset.kind; }).concat(document.querySelector('#col .prop:not(.chosen)') ? ['proposal'] : []); },
    hands: function () { return Array.prototype.map.call(document.querySelectorAll('#col .hand .tx'), function (n) { return n.textContent; }); },
    team: function () { return Array.prototype.map.call(document.querySelectorAll('#team .badge'), function (n) { return {seat: n.dataset.seat, st: n.className.replace('badge', '').trim(), name: n.querySelector('.nm').firstChild.textContent, doing: n.querySelector('.dg').textContent, from: n.querySelector('.askedby') ? n.querySelector('.askedby').textContent : '', fig: n.querySelector('.fg').style.backgroundImage}; }); },
    snap: function () { return snap; }, tick: tick,
    blocks: function () { var sc = $('scroll').getBoundingClientRect(); return Array.prototype.map.call(document.querySelectorAll('#col .blk'), function (n) { var r = n.getBoundingClientRect(); return [n.dataset.id, getComputedStyle(n).opacity, Math.round(r.top - sc.top), Math.round(r.height)]; }); },
    widgets: function () { return widgets ? widgets.shown() : []; },
    widgetsRefresh: function () { return widgets ? widgets.refresh().then(function () { return true; }) : false; },
    quoting: function () { return quoting; },
    clock: function (h, m) { return clockOf(new Date(2000, 0, 1, h, m)); },   // 现在照哪种时间格式说钟点（设置「时间格式」改了马上跟着变）
    stage: function (list) { stageFiles(list); }, staged: function () { return staging().map(function (x) { return x.name; }); },
    drop: function (paths) { submit(paths); }   // 自查不能真拖文件：和拖进窗口走同一条路
  };
})();
