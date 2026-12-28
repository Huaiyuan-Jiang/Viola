/* 反馈（右下角常驻）：窗口最前面右下角一个圆按钮（index.html 的 #feedback-fab），任何一页都点得到。
   点开：先让主进程拍下窗口（这时面板还没画，拍不进去），再读下各位成员的状态和最近的事，然后在按钮上方画一块贴着右下角的面板。
   面板不加遮罩，窗口别处照样能点。写一两句，看得到截图（能去掉、能放回来）和会一起带上的东西（每样能去掉），按「发送」。
   没写 反馈设置.json 的默认发给做软件的人（主进程交给随包的投递脚本，auto）；写了只存本机（local）、写了自己的命令（command）的照设置走。
   回执只说真的：按主进程回的 state 和 code 说一句，再说存在哪；没发到的（failed、unknown、blocked）留着，auto 和 command 能「补发」，
   只存本机的（local、bad）本来就不往外发，不摆「还有几条没发到」和点了没用的「补发」。主进程回的 why（脚本自己说的话）不给用户看。
   再按一次按钮、按 ×、焦点在面板里按 Esc 都是收起：写了一半的字留着，下次打开还在；点「不发了」才扔掉。
   用户看得见的字全在下面的 TEXT 表里（键 → 字），代码和测试都按键取字；改字时整张换。 */
(function (root) {
  'use strict';
  // ── 界面上的字：原样给用户看；
  //    带变量的照它写的位置填，【】两边的空格照留 ──
  var TEXT = {
    attachment: "完整对话",
    attach: "附上本项目你和成员的全部已记录对话，共【数量】条",
    privacy: "路径和常见密钥等会遮盖，但对话里仍可能有私人信息，不能保证全部去掉；AI 用内置浏览器看过的网页（比如登录后的后台、私信）也会在里面。发送前请先查看，不想发可以取消勾选。",
    removeHint: "如果不想发任何对话内容，也要去掉最近对话与操作摘要，以及可能含对话的截图。",
    attachFailed: "没读到完整对话，可以不勾选继续发送，也可以重试。",
    fab: "反馈问题或建议",
    title: "反馈",
    close: "收起面板，已写内容和选择会保留，下次打开还在",
    tooLarge: "这份完整对话超过 8 MB，不能附在反馈里，也不会截断发送。你可以取消勾选再发反馈，需要留底时回项目页用「复制完整对话」。",
    intro: "反馈会发给开发团队，由 AI 先分类。默认附带窗口原样截图，以及最近对话和操作的摘要。项目完整对话需要你自己勾选。\n常见密钥和路径只在文字附件里遮盖，截图不遮盖。除版本外，其他附件都能去掉，默认可以先核对再发送。",
    introShort: "会发给开发团队",
    placeholder: "说说哪里不对、不会用，或想要什么功能",
    wordsLabel: "反馈内容",
    shotAlt: "打开反馈时的窗口截图",
    shotRemove: "去掉截图",
    shotRemoved: "这次不带截图",
    shotRestore: "恢复截图",
    shotNone: function (why) { return ("没截到窗口 " + (why || '')).trim(); },
    attachTitle: function (names) { return "附带：" + [].concat(names || []).join('、'); },
    nmVersion: "软件版本",
    nmProject: "当前项目",
    nmMembers: "成员状态",
    nmEvents: "最近对话与操作摘要",
    nmErrors: "最近报错",
    nmShot: "截图",
    attVersion: function (v) { return "软件版本：" + (v || ''); },
    attProject: function (name) { return "当前项目：" + name; },
    attProjectNone: function (why) { return "当前项目：" + why; },
    attMembers: function (n) { return "成员状态：" + n + " 位成员"; },
    attMembersNone: function (why) { return "成员状态：" + why; },
    attEvents: function (n) { return "最近【数量】条对话与操作摘要，每条最多保留前 400 字，不是完整对话。".replace("【数量】",n); },
    attEventsAll: function (n) { return TEXT.attEvents(n); },
    attEventsEmpty: "对话与操作：还没有",
    attEventsNone: function (why) { return "对话与操作：" + why; },
    attErrors: function (n) { return "最近报错：" + n + " 条"; },
    attErrorsNone: "最近报错：没有",
    whyHome: "在首页，还没打开项目",
    whyNoProject: "没有打开的项目",
    whyUnread: "暂时读不到",
    discard: "丢弃这条反馈",
    send: "发送",
    sending: "正在保存并发给开发团队，最多等一分半",
    emptyWords: "先写点内容再发送",
    saveFailed: "没存到本机，可以再试一次",
    saveFailedWhy: function (why) { return "没存到本机：" + why; },
    whereAuto: "会发给开发团队",
    whereLocal: "只存本机，不发出去",
    whereBad: "反馈设置格式不对，只存本机，去设置「通用」查看",
    whereUnreadable: "暂时读不到反馈设置，发不出也会先存本机，以后可补发。",
    whereCommand: function (name) { return "保存后交给命令 " + name; },
    whereBlocked: "测试模式，只存本机，不发给开发团队",
    footShot: "发给开发团队，带窗口截图",
    footNoShot: "发给开发团队，不带窗口截图",
    finderOmitted: "找程序记录超过 64 KB，没带上。",
    sent: "已发给开发团队。",
    commandDone: function(name) { return '命令「' + name + '」已执行完毕。'; },
    sentShotDropped: "已发给开发团队。整条超过 5 MB，发送时去掉了截图，截图还留在本机存下的反馈里。",
    local: "已存到本机，没有发出去。",
    bad: "已存到本机，没有发出去。反馈设置格式不对，可以去设置「通用」查看。",
    blocked: "当前是测试模式，这条已存到本机，没有发出去。",
    kept: "去掉截图后还是超过 5 MB，发不出去。这条已存到本机，以后不会补发。",
    failed2: "暂时没发给开发团队，已存到本机，可以稍后再补发。",
    failedOffline: "暂时连不上服务器，已存到本机，过一会儿会自动重发。",
    failedCut: "发送中途连接断了，已存到本机，过一会儿会自动重发。",
    failedTimeout: "这次发送超时了，已存到本机，过一会儿会自动重发。",
    failedNoreply: "反馈已发出，但没等到服务器确认，可能已经收到。已存到本机，不会自动重发，手动补发可能会重复。",
    failedCert: "没能确认服务器身份，常见于代理或电脑时间不准。已存到本机，不会自动重发，检查后再补发。",
    failed3: "已存到本机。开发团队每天最多收 10 条，今天已经满了，明天打开反馈面板再补发。",
    failed4: "开发团队的服务器没收下这条反馈，也不会再补发。已存到本机，你不用处理。",
    failed5: "开发团队的服务器刚才出错了，已存到本机，过一会儿会自动重发。",
    autoSent: "反馈已自动补发，开发团队收到了。",
    autoExhausted: "自动重发了 3 次还是没发出去，已存到本机，可以稍后手动补发。",
    failedSettings: "暂时读不到反馈设置，这条还没发出去。内容已存到本机，过一会儿可以补发。",
    resendSettings: "暂时读不到反馈设置，没能全部发出。还没发的都在，过一会儿再点补发。",
    failedOther: "这条没发给开发团队，已存到本机，可以再补发。",
    unknown: "等了一分半没结果，发送已停止，不确定开发团队有没有收到。已存到本机，补发的话那边可能收到两份。",
    savedAt: "保存位置：",
    pending: function (n) { return "本机现在共有 " + n + " 条没发出去，包括这一条。"; },
    pendingUncertain: function (n) { return "本机现在共有 " + n + " 条还没确认收到，包括这一条。"; },
    resend: "补发",
    resendN: function (n) { return "补发 " + n + " 条"; },
    pendingShort: function (n) { return "补发 " + n + " 条"; },
    resent: function (tried, sent, failed, unknown) { return '补发 ' + tried + ' 条，发到 ' + sent + ' 条' + (failed ? '，没发成 ' + failed + ' 条' : '') + (unknown ? '，没等到结果 ' + unknown + ' 条' : '') + '。'; },
    resendFailed: "补发时软件出错，过会儿再试。",
    unsureTitle: "上次还没发完小薇就关了，不确定开发团队有没有收到下面的反馈。小薇不会自己再发，要不要再发由你决定。再发的话，那边可能收到两份。",
    unreadTitle: "存下面的反馈时没读到反馈设置，所以还没发出去。要不要发由你决定，发的话按现在的去向发。",
    oldTitle: "下面的反馈是旧版留下的，分不清当初是只存在本机，还是发到一半断了。小薇不会自己发，要不要发由你决定。发的话，可能是第一次发出去，也可能那边收到两份。",
    unsureItem: function (when, words) { return when + (words ? " 写的「" + words + "」" : " 写的反馈"); },
    unsureAgain: "再发一次",
    unsureDrop: "不用再发",
    unsureElsewhere: "发送设置换过了，这条不能发到新的地方，只留在这台电脑上。",
    unsureSending: "正在发给开发团队，最多等一分半",
    unsureDropped: "好，这条不再发了。内容还留在反馈文件夹里。",
    unsureDropFailed: "刚才的操作没存下来，这条还留在这里，过会儿再试。",
    openFolder: "打开反馈文件夹",
    closeAfter: "收起面板",
    setTitle: "反馈",
    setDesc: "窗口右下角随时可以发反馈，软件会一起带上当时的窗口截图和项目状态。",
    setAuto: "当前去向：发给开发团队",
    setLocal: "当前去向：只存本机，不发出去",
    setBad: "反馈设置文件格式不对，目前只存本机，不发出去",
    setCommand: function (name) { return "当前去向：存到本机后交给命令 " + name; },
    setBlocked: "测试模式下只存本机，不发出去",
    setMoreSummary: "高级设置：手动修改反馈配置文件",
    setMoreSummaryBad: "查看出错的反馈配置文件",
    setMoreBody: "在这个文件里可以设为只存本机，或交给自定义命令，文件位置：",
    setUnreadable: "暂时读不到反馈设置。",
    // 发送前看一遍：原样给用户看
    viewOpen: "看全文",
    viewClose: "收起",
    viewAria: function (name) { return "展开" + name + "的全文"; },
    viewAriaClose: function (name) { return "收起" + name + "的全文"; },
    attNote: "路径已换成占位符，密钥已遮掉，每项可看全文。",
    shotOnCap: "这张截图会一起发给开发团队",
    confirmSay: "这些就是要发给开发团队的全部，确认后才发。",
    confirmBtn: "确认发送",
    backBtn: "返回修改",
    directLabel: "以后直接发送，不再先看一遍",
    setDirectName: "直接发送",
    setDirectDesc: "打开时，点反馈面板的「发送」会直接发出去，不再先让你看一遍。关闭时，每次发送前先让你看一遍。",
    previewFail: "全文没读出来，再点「看全文」试试。"
  };
  var TOLD = 'creator-feedback-told', TOLD_V = 'v1';   // 本机记下「按过一次发送」，存的是告知的版本：带走的东西变了就加版本，不是当前版本的都当没看过
  var MAX = 4000, COUNT_FROM = 3600, AUTO_MS = 4000, DOT_MS = 3000;
  // draft：收起时整份留着的那一块面板（写了一半的、发送中的、结果回来时面板收着的回执），下次打开原样挂回去，不重拍窗口、不重读成员和最近的事
  var F = {api: null, current: null, errors: [], draft: null, opening: false, panel: null, activeD: null, hide: null, sending: false, dotTimer: null, unsubAuto: null, unsure: 0};
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  function button(cls, text, on) { var b = el('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }
  function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']*': /, '').replace(/^(Error: )+/, ''); }
  // 是不是程序报错：桥接放了记号的（软件出错，前面那句会叫人去点「反馈」，摆在反馈面板里不对）、没有汉字的、带 [Errno]、本机路径、xxxError 的。
  // 这种在面板里只说「这会儿读不到」，原文照旧写进随反馈带走的 why，不摆给人看。
  var RAW = '\x1e', PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\//;
  function program(e) { var s = plain(e); return s.indexOf(RAW) >= 0 || !/[\u4e00-\u9fff]/.test(s) || PROGRAM.test(s); }
  function store() { try { return root.localStorage || null; } catch (e) { return null; } }
  function told() { var s = store(); try { return !!(s && s.getItem(TOLD) === TOLD_V); } catch (e) { return false; } }
  // 「以后直接发送，不再先看一遍」：全自动上传，默认关；记在这台电脑上，设置「通用」的反馈那一节和确认那一步的勾选框是同一个
  var DIRECT = 'creator-feedback-direct';
  function direct() { var s = store(); try { return !!(s && s.getItem(DIRECT) === '1'); } catch (e) { return false; } }
  function setDirect(on) { var s = store(); try { if (s) { if (on) s.setItem(DIRECT, '1'); else s.removeItem(DIRECT); } } catch (e) { /* 记不下就当没开 */ } }
  function markTold() { var s = store(); try { if (s) s.setItem(TOLD, TOLD_V); } catch (e) { /* 记不下就下次再出告知 */ } }

  // 最近的报错：出错条每出一次记一条（只记字，最多 10 条）
  function watchErrors() {
    var t = document.getElementById('error-text'); if (!t || !root.MutationObserver) return;
    new MutationObserver(function () { var s = t.textContent.trim(); if (s && (!F.errors.length || F.errors[F.errors.length - 1].text !== s)) { F.errors.push({at: new Date().toISOString(), text: s}); F.errors = F.errors.slice(-10); } })
      .observe(t, {childList: true, characterData: true, subtree: true});
  }

  // 按下那一刻带上的现场：项目和文件夹看页面当时开着的那个（current()）；成员读核心状态；
  // 最近的事读核心 timeline 的 events，带最后 30 条和一共几条。带不上的照实写原因：why 随反馈带走（写进「没带上的.json」给修的人看），
  // said 是面板上摆的那句（程序报错只说「这会儿读不到」，写给人看的原因照摆），不给一个看起来正常的空附件。
  async function collect(api, current) {
    var now = (current && current()) || {};
    var ctx = {at: new Date().toISOString(), page: now.page || null, project: null, members: null, events: null, eventsTotal: null, why: {}, said: {}};
    if (!now.folder) {
      var none = now.page === 'home' ? TEXT.whyHome : TEXT.whyNoProject;
      ctx.why = {project: none, members: none, events: none};
      return ctx;
    }
    if (now.transcript && now.transcript.count > 0 && typeof now.transcript.text === 'string') {
      ctx.transcript = now.transcript.text;
      ctx.transcriptCount = now.transcript.count;
    }
    ctx.project = {folder: now.folder, name: now.name || null, page: now.page || null};
    // 在第一次等待前一起发起，预载入会给两次调用带上此刻显示的项目。
    async function timeline() {
      try { return {value:await api.timeline()}; } catch (error) { return {error:error}; }
    }
    var events = timeline();
    try { var st = await api.state(); if (!st || !Array.isArray(st.seats)) throw Error('返回的状态里没有成员列表');
      ctx.members = st.seats.map(function (s) { return {seat: s.seat, name: (st.names || {})[s.seat] || s.seat, base: s.base, model: s.model, code: s.code, job: s.job, line: s.line}; }); }
    catch (e) { ctx.members = null; ctx.why.members = '读不到成员的状态：' + plain(e); ctx.said.members = program(e) ? TEXT.whyUnread : plain(e); }
    try { var result = await events; if (result.error) throw result.error; var tl = result.value; var items = Array.isArray(tl) ? tl : tl && Array.isArray(tl.events) ? tl.events : null;
      if (!items) throw Error('返回的记录里没有事件列表');
      ctx.eventsTotal = items.length;
      ctx.events = items.slice(-30).map(function (m) { return {t: m.t, kind: m.kind, layer: m.layer, seat: m.seat || m.sender, to: m.to, text: String(m.text || '').slice(0, 400)}; });
      if (!items.length) ctx.why.events = '这个项目里还没有发生过事'; }
    catch (e) { ctx.events = null; ctx.eventsTotal = null; ctx.why.events = '读不到最近的事：' + plain(e); ctx.said.events = program(e) ? TEXT.whyUnread : plain(e); }
    return ctx;
  }
  // 按下那一刻：先拍窗口（面板还没画），再带上现场
  async function grab() {
    // 截图前固定项目和已记录对话，用户切项目或成员继续回复都不改变这一份。
    var now = F.current && F.current();
    var errors = F.errors.slice(), collecting = collect(F.api, function () { return now; });
    var prep; try { prep = await F.api.feedback('prepare'); } catch (e) { prep = {failed: plain(e)}; }
    var ctx = await collecting;
    ctx.errors = errors; ctx.prep = prep || {};
    // 本来就没有的照实写（不是用户去掉的）：最近没有报错、没拍到窗口
    if (!ctx.errors.length) ctx.why.errors = '最近没有报错';
    if (!prep || !prep.thumb) ctx.why.shot = '没拍到窗口的样子' + (prep && prep.failed ? '：' + prep.failed : '');
    return ctx;
  }

  function thumb(prep) {
    if (!prep || !prep.thumb) return null;
    var c = el('canvas', 'fb-shot'); c.width = prep.thumb.width; c.height = prep.thumb.height;
    try { var img = new ImageData(new Uint8ClampedArray(prep.thumb.rgba), prep.thumb.width, prep.thumb.height); c.getContext('2d').putImageData(img, 0, 0); } catch (e) { return null; }
    c.setAttribute('role', 'img'); c.setAttribute('aria-label', TEXT.shotAlt);
    return c;
  }
  // 本机路径只写短的：用户目录下的写成「用户数据目录/…最后两层」，截图不带出 Windows 账户名
  function short(p) {
    var s = String(p || '').trim(); if (!s) return '';
    var parts = s.split(/[\\/]+/).filter(Boolean), tail = parts.slice(-2).join('/');
    if (/^[A-Za-z]:[\\/]+(Users|Documents and Settings)[\\/]/i.test(s) || /^\/(home|Users)\//.test(s)) return '用户数据目录/' + tail;
    return parts.length > 2 ? '…/' + tail : parts.join('/');
  }
  function cap(text, full) { var c = el('span', 'st-cap', text); if (full) c.title = full; return c; }
  // 设置读不到（prepare 没成）时按默认的 auto 算：宁可多告知一次
  function modeOf(s) { return s && s.unreadable ? 'auto' : (s && s.mode) || 'bad'; }
  function blockedOf(s) { return modeOf(s) === 'auto' && !!(s && s.blocked); }
  // 底栏「发送」左边那行小字：这条会去哪。默认发给开发团队的：第一次不写（顶上告知说了），按过发送以后按这次带不带截图写 footShot、footNoShot；
  // 只存本机、自己的命令、设置写坏、测试模式各写各的
  function where(prep, first, shot) {
    var s = prep && prep.settings, mode = modeOf(s);
    if (blockedOf(s)) return TEXT.whereBlocked;
    if (s && s.unreadable) return TEXT.whereUnreadable;
    if (mode === 'command') return TEXT.whereCommand(s.name);
    if (mode === 'bad') return TEXT.whereBad;
    if (mode === 'local') return TEXT.whereLocal;
    return first ? '' : shot ? TEXT.footShot : TEXT.footNoShot;
  }
  // 有「没发到」「补发」这回事的：默认发给做软件的人（auto）、设了命令的（command）；只存本机的不算没发到
  function sends(mode) { return mode === 'auto' || mode === 'command'; }
  // 发完那一句按 state、reason 和 code 挑键（主进程回的 why 是脚本自己说的话，只记在本机记录里，不摆）
  var CODES = {'2': 'failed2', '3': 'failed3', '4': 'failed4', '5': 'failed5'};
  var REASONS = {offline: 'failedOffline', cert: 'failedCert', cut: 'failedCut', timeout: 'failedTimeout', noreply: 'failedNoreply', server: 'failed5'};
  function stateKey(r, mode) {
    var s = r && r.state;
    if (s === 'sent' || s === 'blocked' || s === 'kept' || s === 'unknown') return s;
    if (s === 'local') return mode === 'bad' ? 'bad' : 'local';
    if (s === 'failed') {
      if (r.reason === 'settings_unreadable') return 'failedSettings';
      if (mode === 'command') return 'failedOther';
      if (r.reason && REASONS[r.reason]) return REASONS[r.reason];
      return CODES[String(r.code)] || 'failedOther';
    }
    return 'failedOther';
  }
  // 回执第一行：每句话在说的那一刻是真的。设了自己命令的人给退出码配过一句话（meaning）的，没发成时用那句。
  // 不再写「保存位置」：想看存下的点「打开文件夹」
  function receipt(r, mode) {
    r = r || {};
    var k = stateKey(r, mode);
    const line=text=>[text+(r.finderOmitted?TEXT.finderOmitted:'')];
    if (k==='sent' && mode==='command') return line(TEXT.commandDone(r.to));
    // 截图太大自动去掉了再发的：那句本身就从「发到了」说起，顶替 sent，不接在后面
    if (k === 'sent' && r.shotDropped) k = 'sentShotDropped';
    return line(k.indexOf('failed') === 0 && mode === 'command' && r.meaning ? r.meaning : TEXT[k]);
  }
  function resent(r) { r = r || {}; if (r.reason === 'settings_unreadable') return (r.tried ? TEXT.resent(r.tried, r.sent || 0, r.failed || 0, r.unknown || 0) : '') + TEXT.resendSettings; return TEXT.resent(r.tried || 0, r.sent || 0, r.failed || 0, r.unknown || 0); }
  // 回执里摆不摆「补发」：会往外发的、不是测试模式、还有没发到的；今天发满了（退出码 3）那条不摆，当下补发也是被拒
  function canResend(r, mode, blocked) { r = r || {}; return sends(mode) && !blocked && r.state !== 'blocked' && (r.pending || 0) > 0 && !(r.state === 'failed' && String(r.code) === '3'); }

  // 回执第一行前的状态图标（16px）、「附带内容」的折叠箭头：画在页面里，不进 TEXT（不是字）
  var SVG = {
    ok: '<svg viewBox="0 0 16 16" width="16" height="16"><circle cx="8" cy="8" r="6.4" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M5.2 8.2l1.9 1.9 3.7-4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    warn: '<svg viewBox="0 0 16 16" width="16" height="16"><path d="M8 2.2l6.3 11.1H1.7z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/><path d="M8 6.4v3.2" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><circle cx="8" cy="11.4" r=".85" fill="currentColor"/></svg>',
    chev: '<svg viewBox="0 0 16 16" width="16" height="16"><path d="M6 3.5L10.5 8 6 12.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>'
  };
  function icon(cls, name) { var s = el('span', cls); s.setAttribute('aria-hidden', 'true'); s.innerHTML = SVG[name]; return s; }

  // 现在发到哪：设置那一节、当时没读到设置的那几条，用同一句
  function goesNow(s) { var mode = modeOf(s); return blockedOf(s) ? TEXT.setBlocked : s.unreadable ? TEXT.setUnreadable : mode === 'command' ? TEXT.setCommand(s.name) : mode === 'bad' ? TEXT.setBad : mode === 'local' ? TEXT.setLocal : TEXT.setAuto; }

  // 发到一半断了、不确定寄没寄到的（主进程的 unsure）：每条写什么时候写的和原话开头，由用户点「再发一次」或「不用再发」。没有就回 null
  // 当时没读到设置的（why 是 unread）、旧版留下分不清断没断的（old）各另起一段说，每条摆着现在会发给谁，点「补发」只发给摆着的那个
  function when(at) { var d = new Date(at), p = function (n) { return (n < 10 ? '0' : '') + n; }; return isNaN(d) ? '' : d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()); }
  function unsureBox(list, set) {
    list = Array.isArray(list) ? list : [];
    F.unsure = list.length;
    if (!list.length) return null;
    var box = el('div', 'fb-unsure');
    [['', TEXT.unsureTitle], ['unread', TEXT.unreadTitle], ['old', TEXT.oldTitle]].forEach(function (kind) {
      var ones = list.filter(function (one) { return (one.why || '') === kind[0]; });
      if (ones.length) box.append(el('p', '', kind[1]));
      ones.forEach(draw);
    });
    function draw(one) {
      var why = one.why || '', s = set || {}, to = one.to;
      var row = el('div', 'fb-unsure-one'), told = el('p', 'fb-unsure-said'), acts = el('div', 'fb-unsure-acts'); told.setAttribute('role', 'status'); told.setAttribute('tabindex', '-1');
      function lock(on) { if (on && acts.contains(document.activeElement)) told.focus(); [].slice.call(acts.children).forEach(function (b) { b.disabled = on; }); }   // 按钮灰掉前把焦点留在这一条里
      function settled() { acts.remove(); F.unsure = Math.max(0, F.unsure - 1); }
      if (one.elsewhere) told.textContent = TEXT.unsureElsewhere;
      else if (why) told.textContent = goesNow(s);
      if (!one.elsewhere && sends(modeOf(s)) && !blockedOf(s) && (!why || to)) acts.append(button('fb-link fb-again', why ? TEXT.resend : TEXT.unsureAgain, async function () {
        var mode = modeOf(s);
        lock(true); told.textContent = mode === 'command' ? TEXT.whereCommand(s.name) : TEXT.unsureSending;
        var r = null; try { r = await F.api.feedback('again', why ? {id: one.id, to: to} : one.id); } catch (e) { /* 主进程没做成，下面照没成说 */ }
        // 去向在点之前换过了：没有发。还没定发给谁的，换成现在的去向给他看，再点才发；已经定过的、只留本机了的收起按钮
        if (why && (!r || r.state === 'local')) {
          try { s = await F.api.feedback('settings'); } catch (e) { s = {unreadable: true}; }
          var still = (s.unsure || []).filter(function (x) { return x.id === one.id; })[0], off = s.unreadable || !sends(modeOf(s));
          to = still && still.to; told.textContent = off || (r && still) ? goesNow(s) : r ? TEXT.unsureElsewhere : TEXT.resendFailed;
          if (still || s.unreadable || !(r || off)) lock(false); else settled();
          if (!attachedNode(box)) dot('caution');
          return;
        }
        // 和平常发送的回执同一句。断过的那种以后只由用户自己发，不说「过一会儿会自动重发」；没断过的照平常自动重发，这里不再摆按钮
        var k = r ? stateKey(r, mode) : 'resendFailed', retry = ['failedOffline', 'failedCut', 'failedTimeout', 'failed5'].indexOf(k) >= 0;
        told.textContent = retry && why !== 'unread' ? TEXT.failedOther : r ? receipt(r, mode)[0] : TEXT[k];
        if (k === 'sent' || k === 'kept' || k === 'failed4' || (retry && why === 'unread')) settled(); else lock(false);
        if (!attachedNode(box)) dot(k === 'sent' ? 'ok' : 'caution');
      }));
      acts.append(button('fb-link fb-drop', TEXT.unsureDrop, async function () {
        lock(true);
        try { await F.api.feedback('drop', one.id); told.textContent = TEXT.unsureDropped; settled(); }
        catch (e) { told.textContent = TEXT.unsureDropFailed; lock(false); }
      }));
      row.append(el('p', '', TEXT.unsureItem(when(one.at), one.words || '')), acts, told); box.append(row);
    }
    return box;
  }

  // 设置「通用」里那一节底下：还有几条没发到、补发（auto、command 才有；测试时不往外发的不摆点了没用的「补发」）、打开放反馈的文件夹
  function queue(n, noResend) {
    var t = el('div', 'fb-tail');
    if (n > 0) {
      var p = el('p', 'mp-cp fb-pend', TEXT.pending(n)); t.append(p);
      if (!noResend) {
        var again = button('side-link fb-resend', TEXT.resend, async function () {
          again.disabled = true;
          try { var r = await F.api.feedback('resend'); p.textContent = resent(r); again.disabled = !(r && r.pending > 0); }
          catch (e) { p.textContent = TEXT.resendFailed; again.disabled = false; }
        });
        t.append(again);
      }
    }
    t.append(button('side-link fb-open', TEXT.openFolder, openFolder));
    return t;
  }
  function openFolder() { F.api.feedback('open').catch(function () {}); }

  function fab() { return document.getElementById('feedback-fab'); }
  function fabState(on) {
    var b = fab(); if (!b) return;
    b.setAttribute('aria-expanded', on ? 'true' : 'false');
    if (on) b.setAttribute('aria-controls', 'feedback-panel'); else b.removeAttribute('aria-controls');
  }
  // 右下角按钮右上角的小点：结果回来时面板收着，发到了挂 ok（几秒后自己消失）、没发到挂 caution（一直挂着，打开面板才拿掉）；
  // 发成功的回执自己收起时也闪一下 ok
  function dot(kind) {
    if (F.dotTimer) { clearTimeout(F.dotTimer); F.dotTimer = null; }
    var b = fab(); if (!b) return;
    b.classList.remove('dot-ok', 'dot-caution');
    if (!kind) return;
    b.classList.add('dot-' + kind);
    if (kind === 'ok') F.dotTimer = setTimeout(function () { F.dotTimer = null; dot(null); }, DOT_MS);
  }
  function inside(node) { var p = F.panel; return !!(p && node && p.contains(node)); }
  function attachedNode(p) { return !!p && (p.isConnected === undefined ? !!p.parent : p.isConnected); }
  // 面板被别的代码直接从页面上拿掉了（窗口自查收尾时就这样）：当它收起了，按钮回到关着的样子
  function live() {
    var p = F.panel; if (!p) return false;
    if (attachedNode(p)) return true;
    F.panel = null; F.hide = null; fabState(false); return false;
  }

  // 按下以后要先拍窗口、读成员和记录才出面板（电脑忙时一两秒）：这段时间再按不再叠出第二块。
  // 收起时留着整份的（写了一半、发送中、收着时回来的回执），原样挂回去，不再调 prepare
  async function open() {
    if (F.opening || live()) return;
    if (F.draft) { F.draft.show(); return; }
    F.opening = true;
    var ctx; try { ctx = await grab(); } finally { F.opening = false; }
    if (live() || F.draft) return;
    draw(ctx).show();
  }
  function toggle() { if (live() && F.hide) { F.hide(); return Promise.resolve(); } return open(); }

  function draw(ctx) {
    var prep = ctx.prep || {}, set = prep.settings || {}, mode = modeOf(set), blocked = blockedOf(set);
    var firstNow = function () { return mode === 'auto' && !blocked && !told(); };
    var first = firstNow();   // 第一次：顶上告知、「附带内容」展开、底栏不写去向
    var panel = el('div', 'fb-panel'), hd = el('div', 'fb-hd'), body = el('div', 'fb-body'), foot = el('div', 'fb-foot');
    // phase：write 写着、sending 发送中、done 回执
    var D = {panel: panel, phase: 'write'}, auto = null, hover = false, userFocus = false, quiet = false, good = false, doneBtn = null;
    panel.id = 'feedback-panel'; panel.setAttribute('tabindex', '-1');
    panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-modal', 'false'); panel.setAttribute('aria-labelledby', 'feedback-title');
    panel.dataset.auditHost = 'feedback';
    function on() { return F.panel === panel && attachedNode(panel); }
    function remove() {
      stopAuto();
      var had = inside(document.activeElement);
      panel.remove(); if (F.panel === panel) { F.panel = null; F.activeD = null; F.hide = null; fabState(false); }
      var b = fab(); if (had && b && b.focus) b.focus();
    }
    // 收起：写着的、发送中的整份留着（发送中收起的，结果回来就换成回执，不能再发一遍）；回执看过就不留，下次打开重新拍
    // 没写字就收起不留（不然一张旧截图一直挂着，没字时又没有「丢弃」清不掉）
    function close() { F.draft = D.phase === 'done' || (D.phase === 'write' && !words.value.trim()) ? null : D; remove(); }
    function discard() { F.draft = null; remove(); }
    function quietFocus(n) { if (!n || !n.focus) return; quiet = true; try { n.focus(); } finally { quiet = false; } }
    D.show = function () {
      F.draft = null; F.panel = panel; F.activeD = D; F.hide = close; hover = false; userFocus = false;
      document.body.append(panel);   // 挂在 body 最后（按钮后面）：按 Tab 从按钮走进面板
      fabState(true); dot(null);
      if (D.phase === 'write') { typed(); words.focus(); }   // 字可能是别处直接填进去的：放弃、字数照现在的字摆
      else if (D.phase === 'done') { quietFocus(doneBtn); arm(); }
      else quietFocus(panel);
    };

    // 标题行：标题、本机有没发到的时候一个补发的小按钮（结果写在底栏状态行）、收起
    var title = el('b', 'fb-title', TEXT.title); title.id = 'feedback-title';
    var x = button('fb-x', '', close); x.setAttribute('aria-label', TEXT.close); x.setAttribute('title', TEXT.close);
    var g = el('span', '', '×'); g.setAttribute('aria-hidden', 'true'); x.append(g);
    var pendN = sends(mode) && !blocked ? prep.pending || 0 : 0, hpend = null;
    if (pendN > 0) {
      hpend = button('fb-hpend', TEXT.pendingShort(pendN), async function () {
        hpend.disabled = true;
        try {
          var r = await F.api.feedback('resend'); say(resent(r));
          if (r && r.pending > 0) { hpend.textContent = TEXT.pendingShort(r.pending); hpend.disabled = D.phase !== 'write'; }
          else { if (document.activeElement === hpend) x.focus(); hpend.remove(); hpend = null; }
        } catch (e) { say(TEXT.resendFailed); hpend.disabled = D.phase !== 'write'; }
      });
      hd.append(title, hpend, x);
    } else hd.append(title, x);

    if (first) { var intro = el('p', 'fb-intro', TEXT.intro); intro.style.whiteSpace = 'pre-line'; body.append(intro); }
    var lost = unsureBox(prep.unsure, set); if (lost) body.append(lost);
    var words = el('textarea', 'fb-words'), wbox = el('div', 'fb-wbox'), tally = el('span', 'fb-count');
    words.maxLength = MAX; words.rows = 3; words.setAttribute('placeholder', TEXT.placeholder); words.setAttribute('aria-label', TEXT.wordsLabel);
    words.dataset.auditSkip = 'feedback-words';
    wbox.append(words, tally); body.append(wbox);
    // 截图：紧凑的一行，左边缩略图、右边「去掉截图」；去掉以后这一行换成一句加「恢复截图」。没拍到的照实说
    var inc = {transcript: false, project: false, members: false, events: false, errors: false, shot: false};
    var pic = thumb(prep), shotBox = el('div', 'fb-shotrow');
    var shotWhy = prep.failed && !program(prep.failed) ? prep.failed : '';
    function drawShot(focus) {
      if (!pic) { shotBox.className = 'fb-shotrow'; shotBox.replaceChildren(el('p', 'fb-shot-none', TEXT.shotNone(shotWhy))); return; }
      var b;
      if (inc.shot) {
        b = button('fb-link fb-shot-rm', TEXT.shotRemove, function () { inc.shot = false; drawShot(true); });
        shotBox.className = 'fb-shotrow'; shotBox.replaceChildren.apply(shotBox, mode === 'auto' && !blocked ? [pic, el('span', 'fb-shot-on', TEXT.shotOnCap), b] : [pic, b]);
      } else {
        b = button('fb-link fb-shot-back', TEXT.shotRestore, function () { inc.shot = true; drawShot(true); });
        shotBox.className = 'fb-shotrow fb-shot-off'; shotBox.replaceChildren(el('span', 'fb-shot-t', TEXT.shotRemoved), b);
      }
      if (focus) { refreshPreview(); if (b.focus) b.focus(); sumUp(); goWhere(); }   // 按掉的那个按钮没了，焦点挪到换上来的那个；标题和底栏那行跟着变
    }
    inc.shot = !!pic;
    body.append(shotBox);
    // 附带内容：折叠时标题列出会带上的几样；带得上的每样一个勾选框能去掉；带不上的、本来没有的只排一行灰字；软件版本总带着
    var att = el('details', 'fb-att'), sum = el('summary', 'fb-att-h'), sumT = el('span', 'fb-att-t'), list = el('div', 'fb-list');
    sum.append(icon('fb-chev', 'chev'), sumT);
    att.open = first; att.append(sum, list);
    function sumUp() {
      var names = [TEXT.nmVersion];
      if (inc.project) names.push(TEXT.nmProject);
      if (inc.members) names.push(TEXT.nmMembers);
      if (inc.events) names.push(TEXT.nmEvents);
      if (inc.transcript) names.push(TEXT.attachment);
      if (inc.errors) names.push(TEXT.nmErrors);
      if (inc.shot) names.push(TEXT.nmShot);
      sumT.textContent = TEXT.attachTitle(names);
    }
    // 点开看的全文：问主进程要（和真发出去的是同一条处理路径），只问一次，之后每样从里面取
    var previewAsk = null, views = [], revision = 0;
    function refreshPreview() {
      revision++; previewAsk=null; views.forEach(function(v){v.refresh();});
    }
    function previewOf() {
      if (!previewAsk) previewAsk = F.api.feedback('preview', {draft:prep.draft,include:Object.assign({},inc,{transcript:false}),context: {project: ctx.project, members: ctx.members, events: ctx.events, eventsTotal: ctx.eventsTotal,
        errors: errors, at: ctx.at, page: ctx.page, why: ctx.why || {}}}).then(function (r) { return (r && r.files) || {}; });
      return previewAsk;
    }
    // 每一行配一个查看按钮和一块全文：files 是这一样对应的文件名（软件版本那一行还带上「没带上的」那份）
    function withView(row, name, files) {
      var wrap = el('div', 'fb-itemwrap'), full = el('pre', 'fb-full'), b = button('fb-link fb-view', TEXT.viewOpen, function () { flip(); });
      var shown = false, loaded = null;
      full.hidden = true; full.setAttribute('tabindex', '0'); full.dataset.auditSkip = 'feedback-full';
      b.setAttribute('aria-label', TEXT.viewAria(name)); b.setAttribute('aria-expanded', 'false');
      // 取全文：成功了记下，失败了框里写一句、按钮仍叫「看全文」，再点一次就是重取（不是收起）；发送前确认时每一样都要取到了才发
      function load() {
        if (loaded) return loaded;
        full.textContent = '…';
        var rev=revision;
        loaded = previewOf().then(function (all) {
          if(rev!==revision)return false;
          full.textContent = files.filter(function (f) { return all[f] != null; }).map(function (f) { return files.length > 1 ? f + '\n' + all[f] : all[f]; }).join('\n\n');
          return true;
        }).catch(function () { if(rev!==revision)return false; full.textContent = TEXT.previewFail; loaded = null; previewAsk = null; b.textContent = TEXT.viewOpen; return false; });
        return loaded;
      }
      async function flip(want) {
        if (want === undefined && shown && !loaded) want = true;   // 上次没取到：再点是重取
        shown = want === undefined ? !shown : want;
        b.textContent = shown ? TEXT.viewClose : TEXT.viewOpen; b.setAttribute('aria-expanded', shown ? 'true' : 'false');
        b.setAttribute('aria-label', shown ? TEXT.viewAriaClose(name) : TEXT.viewAria(name));
        full.hidden = !shown;
        if (shown) return load();
        return true;
      }
      flip.load = function () { shown = true; full.hidden = false; return load(); };
      flip.refresh=function(){loaded=null;if(shown)load();};
      views.push(flip);
      wrap.append(row, b, full);
      return wrap;
    }
    function item(key, text, name, files) {
      var row = el('label', 'fb-item'), cb = el('input'); cb.type = 'checkbox'; cb.checked = true; inc[key] = true;
      cb.dataset.key = key;
      cb.onchange = function () { inc[key] = cb.checked; refreshPreview(); sumUp(); }; row.append(cb, el('span', '', text)); list.append(withView(row, name, files));
    }
    function none(key, text) { inc[key] = false; var row = el('div', 'fb-item missing', text); row.dataset.key = key; list.append(row); }
    list.append(withView(el('div', 'fb-item fixed', TEXT.attVersion(prep.version && prep.version.version || '')), TEXT.nmVersion, ['版本.json', '没带上的.json']));
    var why = ctx.why || {}, said = ctx.said || {}, errors = ctx.errors || [];
    if (ctx.project) item('project', TEXT.attProject(ctx.project.name || short(ctx.project.folder)), TEXT.nmProject, ['项目.json']); else none('project', TEXT.attProjectNone(why.project));
    if (ctx.members) item('members', TEXT.attMembers(ctx.members.length), TEXT.nmMembers, ['成员当时的状态.json']); else none('members', TEXT.attMembersNone(said.members || why.members));
    var nEv = ctx.events ? ctx.events.length : 0;
    if (nEv) item('events', nEv === ctx.eventsTotal ? TEXT.attEventsAll(nEv) : TEXT.attEvents(nEv, ctx.eventsTotal), TEXT.nmEvents, ['最近发生的事.json']);
    else none('events', ctx.events ? TEXT.attEventsEmpty : TEXT.attEventsNone(said.events || why.events));
    if (errors.length) item('errors', TEXT.attErrors(errors.length), TEXT.nmErrors, ['最近的报错.json','找程序记录.json','本地转写试转记录.txt']); else none('errors', TEXT.attErrorsNone);
    list.insertBefore(el('p', 'fb-attnote', TEXT.attNote), list.firstChild);   // 路径换成了占位符、密钥已遮掉、点开能看全文
    // 完整对话是单独的自选项，不随最近摘要、直接发送或其他附件的展开而读取全文。
    // 勾选时只向主进程请求这一份脱敏预览，预览缺失时禁止带着对话发送。
    var conversation = null;
    if (ctx.transcript) {
      var wrap = el('div','fb-itemwrap fb-transcript'), label = el('label','fb-item'), check = el('input');
      var full = el('pre','fb-full'), hint = el('p','fb-attnote',TEXT.privacy+' '+TEXT.removeHint);
      var view = button('fb-link fb-view',TEXT.viewOpen,function () { reveal(full.hidden || !conversation); });
      check.type='checkbox'; check.dataset.key='transcript'; check.checked=false;
      full.setAttribute('tabindex','0'); full.dataset.auditSkip='feedback-full';
      label.append(check,el('span','',TEXT.attach.replace('【数量】',ctx.transcriptCount)));
      var reveal = function (open) {
        full.hidden=hint.hidden=!open;
        view.textContent=open?TEXT.viewClose:TEXT.viewOpen;
        view.setAttribute('aria-expanded',String(open));
        view.setAttribute('aria-label',open?TEXT.viewAriaClose(TEXT.attachment):TEXT.viewAria(TEXT.attachment));
        if (!open || conversation) return;
        full.textContent='…';
        conversation=Promise.resolve().then(function () {
          return F.api.feedback('preview',{draft:prep.draft,include:{transcript:true},context:{folder:ctx.project.folder,transcript:ctx.transcript}});
        }).then(function (r) {
          var text=r && r.files && r.files["项目完整对话.txt"];
          if (typeof text!=='string' || !text.trim()) throw Error();
          // 收件端按解压后的 UTF-8 字节数检查。只存本机和自行指定的投递方式不受这个限制。
          if (mode==='auto' && !blocked && new Blob([text]).size > 8 * 1024 * 1024) {
            full.textContent=TEXT.tooLarge;
            return false;
          }
          full.textContent=text;
          return true;
        }).catch(function () {
          conversation=null;
          full.textContent=TEXT.attachFailed;
          view.textContent=TEXT.viewOpen;
          return false;
        });
      };
      check.onchange=function () { inc.transcript=check.checked; reveal(check.checked); sumUp(); };
      reveal(false);
      wrap.append(label,view,hint,full);
      body.append(wrap);
    }
    body.append(att);

    // 底栏固定在面板底下，不跟着内容滚。上面一个始终不动的 role=status（状态行、发送中、回执都往里写字，读屏会念），
    // 下面一排是「这条去哪」的小字、「放弃」（有字才摆）、「发送」
    var status = el('div', 'fb-said'), sayKind = ''; status.setAttribute('role', 'status');
    function say(text, kind) { sayKind = text ? kind || 'note' : ''; status.replaceChildren(); if (text) status.append(el('p', '', text)); }
    var act = el('div', 'fb-act'), goes = el('p', 'fb-where');
    function goWhere() { goes.textContent = asking ? '' : where(prep, firstNow(), inc.shot); }   // 确认那一步不写：状态行说了发给谁，三个按钮也占满了这一行
    var no = button('btn fb-no', TEXT.discard, discard);
    var send = button('btn accent fb-send', TEXT.send, go);
    act.append(goes, send); foot.append(status, act);
    panel.append(hd, body, foot);
    // 打字时：有字才摆「放弃」、「先写点内容再发送」那句消失、超过 3600 字在框右下角写已写字数
    function typed() {
      var n = words.value.length, has = !!words.value.trim();
      tally.textContent = n > COUNT_FROM ? n + '/' + MAX : '';
      if (has && !act.contains(no)) act.insertBefore(no, send);
      else if (!has && act.contains(no)) no.remove();
      if (has && sayKind === 'empty') say('');
    }
    words.addEventListener('input', typed);

    // 发送中（最长约一分半）：内容区 inert、「放弃」灰掉、「发送」字不变但灰掉，状态行一个小转圈加「发送中」
    function busy(onNow) {
      D.phase = onNow ? 'sending' : 'write'; F.sending = onNow;
      if (onNow) body.setAttribute('inert', ''); else body.removeAttribute('inert');
      no.disabled = onNow; send.disabled = onNow; if (hpend) hpend.disabled = onNow;
      if (onNow) {
        var p = el('p', 'fb-busy'), sp = el('span', 'fb-spin'); sp.setAttribute('aria-hidden', 'true');
        p.append(sp, el('span', '', mode === 'command' ? TEXT.whereCommand(set.name) : TEXT.sending));   // 交给自己命令的，不说发给开发团队
        status.replaceChildren(p); sayKind = 'sending';
        if (inside(document.activeElement)) quietFocus(panel);
      } else say('');
    }
    // 发送前先看一遍：两种外发方式默认点一次「发送」只进确认：附带内容全展开、每样的全文展开，
    // 「发送」变确认、旁边多「返回修改」，确认了才真发；用户在确认那一步勾了「以后直接发送」或设置里打开了，就一次点击直接发
    var asking = false, back = null, directBox = null;
    function needConfirm() { return sends(mode) && !blocked && !direct(); }
    function enterConfirm() {
      asking = true; goWhere(); att.open = true; views.forEach(function (v) { v(true); });
      say(mode==='command'?TEXT.whereCommand(set.name):TEXT.confirmSay, 'confirm'); send.textContent = TEXT.confirmBtn;
      back = button('btn fb-back', TEXT.backBtn, leaveConfirm); act.insertBefore(back, send);
      directBox = el('label', 'fb-direct'); var dc = el('input'); dc.type = 'checkbox'; dc.checked = direct(); dc.onchange = function () { setDirect(dc.checked); };
      directBox.append(dc, el('span', '', TEXT.directLabel)); foot.insertBefore(directBox, act);
      if (send.focus) send.focus();
    }
    function leaveConfirm() {
      asking = false; goWhere(); say(''); send.textContent = TEXT.send;
      if (back) { back.remove(); back = null; } if (directBox) { directBox.remove(); directBox = null; }
      words.focus();
    }
    var verifying=false;
    async function go() {
      if (D.phase !== 'write') return;
      var text = words.value.trim();
      if (!text) { say(TEXT.emptyWords, 'empty'); words.focus(); return; }
      if (verifying) return;
      if (!asking && needConfirm()) { enterConfirm(); return; }
      if (asking || inc.transcript) {
        // 等待期间仍可取消勾选或返回修改。若附件选择改变，要求用户按最新内容重新确认。
        var withChat=inc.transcript, confirming=asking, seenRevision=revision;
        verifying=true;
        try {
          if (withChat) reveal(true);
          var checks=confirming ? views.map(function (v) { return v.load(); }) : [];
          if (withChat) checks.push(conversation);
          var seen=await Promise.all(checks);
          if (!on() || seenRevision!==revision || D.phase!=='write' || asking!==confirming || inc.transcript!==withChat || words.value.trim()!==text) return;
          if (seen.indexOf(false)>=0) {
            if (withChat && seen[seen.length-1]===false) {
              att.open=true; full.hidden=hint.hidden=false;
              if (check.focus) check.focus();
            } else if (send.focus) send.focus();
            return;
          }
        } finally { verifying=false; }
      }
      if (asking) {
        asking = false; if (back) { back.remove(); back = null; } if (directBox) { directBox.remove(); directBox = null; } send.textContent = TEXT.send; say('');
      }
      if (mode === 'auto' && !blocked) markTold();   // 顶上那段告知看过、按过发送了：以后不再出，底栏写这条带不带截图
      busy(true);
      var r = null, bad = null;
      try {
        r = await F.api.feedback('send', {draft:prep.draft,words: text.slice(0, MAX), include: inc, context: {project: inc.project ? ctx.project : null, folder: ctx.project ? ctx.project.folder : null, members: inc.members ? ctx.members : null,
          transcript: inc.transcript ? ctx.transcript : null,
          events: inc.events ? ctx.events : null, eventsTotal: ctx.eventsTotal, errors: inc.errors ? errors : null, at: ctx.at, page: ctx.page, why: ctx.why || {}}});
      } catch (e) { bad = e; }
      F.sending = false;
      // 没存下（主进程那边出错）：字还在，回到写的样子，可以再按；面板收着的挂提醒点
      if (bad) { busy(false); goWhere(); say(program(bad) ? TEXT.saveFailed : TEXT.saveFailedWhy(plain(bad))); if (!on()) { F.draft = D; dot('caution'); } return; }
      if (mode==='auto' && r && r.reason==='conversation_too_large' && inc.transcript) {
        busy(false); goWhere(); att.open=true; reveal(true);
        conversation=Promise.resolve(false); full.textContent=TEXT.tooLarge;
        if (!on()) { F.draft=D; dot('caution'); }
        else if (check.focus) check.focus();
        return;
      }
      done(r || {});
    }
    // 回执：第一行前一个状态图标（发到了对勾，别的提醒），还有几条没发到写一行（含刚没发成的这条）；底下一排小按钮：补发、打开文件夹、关闭
    var rLine = null, rPend = null, rAgain = null, rLocalId = null, rUncertain = false;
    function done(r) {
      D.phase = 'done'; F.sending = false; good = r.state === 'sent'; userFocus = false;
      rLocalId = r.localId || null;
      rUncertain = r.state === 'unknown' || (r.state === 'failed' && r.reason === 'noreply');
      body.removeAttribute('inert'); body.replaceChildren(); body.hidden = true; panel.classList.add('done');
      if (hpend) { hpend.remove(); hpend = null; }
      var line = el('p', 'fb-r1');
      line.append(icon('fb-ic ' + (good ? 'ok' : 'warn'), good ? 'ok' : 'warn'), el('span', '', receipt(r, mode)[0]));
      rLine = line;
      status.replaceChildren(line); sayKind = 'receipt';
      var n = sends(mode) ? r.pending || 0 : 0, pend = null;
      // 「本机现在共有 N 条没发出去，包括这一条」：只在这一条自己留在补发清单里时摆（没发成、不知道、测试拦下；服务器说不收的不算）
      // noreply 和 unknown 不确定发没发到，改说「还没确认收到」，避免和第一行「可能已经收到」打架
      var mine = r.state === 'unknown' || r.state === 'blocked' || (r.state === 'failed' && !(mode === 'auto' && r.code === 4));
      if (n > 0 && mine) { pend = el('p', 'fb-pend', rUncertain ? TEXT.pendingUncertain(n) : TEXT.pending(n)); status.append(pend); }
      rPend = pend;
      var row = el('div', 'fb-tail');
      rAgain = null;
      if (canResend(r, mode, blocked)) {
        var again = button('btn sm fb-resend', TEXT.resendN(n), async function () {
          again.disabled = true;
          if (!pend) { pend = el('p', 'fb-pend'); rPend = pend; status.append(pend); }
          try {
            var rr = await F.api.feedback('resend'); pend.textContent = resent(rr);
            if (rr && rr.pending > 0) { again.textContent = TEXT.resendN(rr.pending); again.disabled = false; }
            else { if (document.activeElement === again) doneBtn.focus(); again.remove(); rAgain = null; }
          } catch (e) { pend.textContent = TEXT.resendFailed; again.disabled = false; }
        });
        rAgain = again;
        row.append(again);
      }
      doneBtn = button('btn sm fb-done', TEXT.closeAfter, close);
      row.append(button('btn sm fb-open', TEXT.openFolder, openFolder), doneBtn);
      act.replaceWith(row);
      if (on()) { quietFocus(doneBtn); if (good) arm(); }
      else { F.draft = D; dot(good ? 'ok' : 'caution'); }
    }
    // 后台自动重试有结果时同步更新还开着或收在草稿里的面板（避免回执还挂着旧状态或点了「补发 0 条」）
    D.onAuto = function (info) {
      if (!info || mode !== 'auto' || blocked) return;
      var left = typeof info.pending === 'number' ? info.pending : null;
      if (D.phase === 'write' && hpend && left !== null) {
        if (left > 0) hpend.textContent = TEXT.pendingShort(left);
        else { if (document.activeElement === hpend) x.focus(); hpend.remove(); hpend = null; }
        return;
      }
      if (D.phase !== 'done' || !rLine) return;
      var upd = rLocalId && info.updated && info.updated[rLocalId];
      if (upd) {
        if (upd.state === 'sent') {
          good = true; rUncertain = false;
          rLine.replaceChildren(icon('fb-ic ok', 'ok'), el('span', '', TEXT.autoSent));
          if (rPend && left === 0) { rPend.remove(); rPend = null; }
        } else if (upd.exhausted) {
          rLine.replaceChildren(icon('fb-ic warn', 'warn'), el('span', '', TEXT.autoExhausted));
        } else {
          rUncertain = upd.state === 'unknown' || (upd.state === 'failed' && upd.reason === 'noreply');
          rLine.replaceChildren(icon('fb-ic warn', 'warn'), el('span', '', receipt(upd, mode)[0]));
        }
      }
      if (left !== null) {
        if (left > 0) {
          if (rPend) {
            if (good) { rPend.remove(); rPend = null; }
            else rPend.textContent = rUncertain ? TEXT.pendingUncertain(left) : TEXT.pending(left);
          }
          if (rAgain) { rAgain.textContent = TEXT.resendN(left); rAgain.disabled = false; }
        } else {
          if (rPend) { rPend.remove(); rPend = null; }
          if (rAgain) { if (document.activeElement === rAgain && doneBtn) doneBtn.focus(); rAgain.remove(); rAgain = null; }
        }
      }
    };
    // 发成功的回执停 4 秒自己收起（收起时按钮上闪一下 ok）；鼠标停在面板上、用户自己把焦点放进面板时不收，移开以后重新等 4 秒
    function stopAuto() { if (auto) { clearTimeout(auto); auto = null; } }
    function arm() { stopAuto(); if (D.phase === 'done' && good && on()) auto = setTimeout(tick, AUTO_MS); }
    function tick() { auto = null; if (!on() || hover || (userFocus && inside(document.activeElement))) return; close(); dot('ok'); }
    panel.addEventListener('mouseenter', function () { hover = true; });
    panel.addEventListener('mouseleave', function () { hover = false; arm(); });
    panel.addEventListener('focusin', function () { if (!quiet) userFocus = true; });
    panel.addEventListener('focusout', function (ev) { if (!panel.contains(ev && ev.relatedTarget)) { userFocus = false; arm(); } });
    panel.addEventListener('keydown', function (ev) { if (!ev.fbSeen && ev.key === 'Escape' && !ev.isComposing) { if (ev.preventDefault) ev.preventDefault(); close(); } });

    drawShot(false); sumUp(); goWhere(); typed();
    return D;
  }

  // 焦点在面板里时按的键只给面板：剪辑页在 document 上抢先接键盘（空格播放、Delete 删片段……），
  // 在窗口这一层先接住，不让它们传下去（默认动作照旧：打字、空格勾选、回车按按钮）；Esc 收起面板（输入法还在选字时不算）。
  function guard(ev) {
    if (!ev || !inside(ev.target)) return;
    ev.fbSeen = true;
    if (ev.key === 'Escape' && !ev.isComposing && F.hide) { if (ev.preventDefault) ev.preventDefault(); F.hide(); }
    if (ev.stopPropagation) ev.stopPropagation();
  }

  // 设置「通用」里反馈那一节：现在反馈去哪（auto、local、command、bad、测试时不往外发各一行），会补发的再说还有几条没发到。
  // 不摆「反馈放在：」加路径（不好懂），想看存下的反馈点「打开放反馈的文件夹」
  async function settingsSection(section) {
    var sec = section(TEXT.setTitle, TEXT.setDesc);
    var s = null; try { s = await F.api.feedback('settings'); } catch (e) { s = null; }
    if (!s) { sec.append(el('p', 'st-sub', TEXT.setUnreadable)); return sec; }
    var mode = modeOf(s), blocked = blockedOf(s);
    var row = el('div', 'st-row'), mid = el('div', 'st-mid');
    mid.append(el('b', '', goesNow(s)));
    // 改反馈去哪的说明收进折叠项：普通用户用不上；设置写坏了时标题说去哪改，里面带上哪里写得不对（主进程给修的人的原因）
    if (mode !== 'command') {
      var how = el('details', 'st-more');
      how.append(el('summary', '', mode === 'bad' ? TEXT.setMoreSummaryBad : TEXT.setMoreSummary), cap(TEXT.setMoreBody), cap(short(s.file), s.file));
      if (mode === 'bad' && s.why) how.append(cap(s.why));
      mid.append(how);
    }
    row.append(mid); sec.append(row);
    if (sends(mode) && !blocked) {
      var dr = el('div', 'st-row fb-set-direct'), dm = el('div', 'st-mid'), dl = el('label', 'fb-direct'), dc = el('input');
      dc.type = 'checkbox'; dc.checked = direct(); dc.setAttribute('aria-label', TEXT.setDirectName); dc.onchange = function () { setDirect(dc.checked); };
      dl.append(dc, el('b', '', TEXT.setDirectName)); dm.append(dl, cap(TEXT.setDirectDesc)); dr.append(dm); sec.append(dr);
    }
    var lost = unsureBox(s.unsure, s); if (lost) sec.append(lost);
    sec.append(queue(sends(mode) ? s.pending || 0 : 0, blocked));
    return sec;
  }
  function onAutoUpdate(info) {
    if (!info) return;
    if (F.activeD && F.activeD.onAuto) F.activeD.onAuto(info);
    if (F.draft && F.draft !== F.activeD && F.draft.onAuto) F.draft.onAuto(info);
    if (!live() && !F.unsure && typeof info.pending === 'number' && info.pending === 0) {
      var b = fab();
      if (b && b.classList.contains('dot-caution')) dot(info.sent > 0 ? 'ok' : null);
    }
  }
  function attach(o) {
    F.api = o.api; F.current = typeof o.current === 'function' ? o.current : null; watchErrors();
    if (F.unsubAuto) { F.unsubAuto(); F.unsubAuto = null; }
    if (o.api && typeof o.api.onFeedbackAuto === 'function') F.unsubAuto = o.api.onFeedbackAuto(onAutoUpdate);
    var b = fab();
    if (b) {
      b.setAttribute('aria-label', TEXT.fab); b.setAttribute('title', TEXT.fab); b.setAttribute('aria-expanded', 'false');
      b.onclick = function () { toggle().catch(function () {}); };
      // 上次发到一半就关了的：一打开软件就在按钮上挂提醒点，点开面板第一眼看到
      if (o.api) Promise.resolve().then(function () { return o.api.feedback('settings'); }).then(function (s) {
        F.unsure = s && Array.isArray(s.unsure) ? s.unsure.length : 0;
        if (F.unsure && !live()) dot('caution');
      }).catch(function () { /* 读不到就等打开面板再说 */ });
    }
    if (root.addEventListener) root.addEventListener('keydown', guard, true);
  }
  var api = {attach: attach, open: open, toggle: toggle, hide: function () { if (F.hide) F.hide(); }, settingsSection: settingsSection, receipt: receipt, stateKey: stateKey,
    direct: direct, setDirect: setDirect, where: where, resent: resent, canResend: canResend, collect: collect, short: short, program: program, sends: sends, guard: guard};
  // 发送中（按下「发送」到结果回来）：给页面别处和测试看的，只读
  Object.defineProperty(api, 'sending', {enumerable: true, get: function () { return F.sending; }});
  // 改字时可以直接给 CreatorFeedback.TEXT 换一张表
  Object.defineProperty(api, 'TEXT', {enumerable: true, get: function () { return TEXT; }, set: function (v) { if (v && typeof v === 'object') TEXT = v; }});
  root.CreatorFeedback = api;
})(typeof window !== 'undefined' ? window : globalThis);
