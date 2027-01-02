// 设置页。摆法：左边一列栏目（上面搜索，栏目分组），右边是选中的栏目，
// 顶上「设置 / 栏目名」和「恢复默认」、关闭；内容分节，每节一张卡片，一行一项：左边名字和一句说明，右边是控件。代码自己写的。
// 每一项都是真的：改了马上起作用、存下来、重开还在。还没有的功能不摆。
// 各项存在哪：
// - 窗口本机存储：creator-theme（深浅色 'system' | 'light' | 'dark'，theme-boot.js 第一次画之前就读）、creator-palette（配色，ui/palette.js，同样第一次画之前就读）、creator-figure-motion（头像动不动）、
//   creator-view（界面大小、对话宽度、时间格式）。
// - 用户目录：notify.json（系统通知，notify-host.cjs）、local.json 的 dissolveEffects 和 avatarPack（settings.cjs）、shell-settings.json 的 projectsDir（main.cjs）。
// - 核心：新建项目时会有谁（defaults，team-ui.js 的 TeamUI.Settings.defaults，选模型面板和确认也用那边的）。
(function (root) {
  'use strict';
  var doc = root.document;

  // ── 界面大小、对话宽度、时间格式：页面自己的，一打开就照存的放好 ──
  var VIEW_KEY = 'creator-view';
  var VIEW = {size: '100', width: 'normal', clock: '24'};
  var CHOICES = {size: ['90', '100', '110', '125'], width: ['normal', 'wide', 'full'], clock: ['24', '12']};
  function readView() {
    var v = null; try { v = JSON.parse(root.localStorage.getItem(VIEW_KEY) || 'null'); } catch (e) { v = null; }
    var out = {}; Object.keys(VIEW).forEach(function (k) { out[k] = v && CHOICES[k].indexOf(v[k]) >= 0 ? v[k] : VIEW[k]; });
    return out;
  }
  function applyView(v) {
    try { if (root.creator && root.creator.zoom) root.creator.zoom(Number(v.size) / 100); } catch (e) { /* 缩放不了就保持原样 */ }
    if (v.width === 'normal') doc.documentElement.removeAttribute('data-chat-w'); else doc.documentElement.setAttribute('data-chat-w', v.width);
    if (root.CreatorChat && root.CreatorChat.setClock) root.CreatorChat.setClock(v.clock);
  }
  function setView(k, val) {
    var v = readView(); if (CHOICES[k].indexOf(val) < 0) return;
    v[k] = val; try { root.localStorage.setItem(VIEW_KEY, JSON.stringify(v)); } catch (e) { /* 存不下：这次照样起作用 */ }
    applyView(v);
    if (k === 'clock' && H.retime) H.retime();
  }
  applyView(readView());

  // ── 小工具 ──
  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, on) { var b = el('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }
  // 主进程回来的话：去掉 Electron 加的前缀；带记号（\x1e）的只要记号前面那句人话，后面的原文不摆
  function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0]; }
  // 能摆给人看的原因：有汉字、不像程序报错（英文报错名、Traceback、本机路径）。不像的回空串，调用的地方换一句普通话
  var PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\//;
  function reason(e) { var s = plain(e).trim(); return s && /[\u4e00-\u9fff]/.test(s) && !PROGRAM.test(s) ? s : ''; }
  var ICON = {   // 20 像素线条图标，和 ui/icons.js 一个画法
    general: 'M4 6h12M4 14h12M7.5 4v4M12.5 12v4',
    appearance: 'M10 3.2a6.8 6.8 0 1 0 0 13.6c1 0 1.4-.8 1-1.6-.5-1 .2-2 1.3-2h1.7a2.8 2.8 0 0 0 2.8-2.8C16.8 6.2 13.8 3.2 10 3.2zM6.6 9.2h.01M8.4 6.4h.01M11.8 6.4h.01',
    chat: 'M4 5.2c0-.9.7-1.6 1.6-1.6h8.8c.9 0 1.6.7 1.6 1.6v6.4c0 .9-.7 1.6-1.6 1.6H9l-3.4 2.8v-2.8h0A1.6 1.6 0 0 1 4 11.6z',
    providers: 'M6.4 7.2h7.2c.9 0 1.6.7 1.6 1.6v5c0 .9-.7 1.6-1.6 1.6H6.4c-.9 0-1.6-.7-1.6-1.6v-5c0-.9.7-1.6 1.6-1.6zM10 7.2V4.6M8 11h.01M12 11h.01M2.8 10.4v2M17.2 10.4v2',
    threads: 'M7 6h9M7 10h9M7 14h9M4 6h.01M4 10h.01M4 14h.01',
    browser: 'M10 3.2a6.8 6.8 0 1 0 0 13.6 6.8 6.8 0 0 0 0-13.6zM3.4 10h13.2M10 3.2c1.8 1.9 2.7 4.2 2.7 6.8s-.9 4.9-2.7 6.8c-1.8-1.9-2.7-4.2-2.7-6.8s.9-4.9 2.7-6.8z',
    devices: 'M7 2.8h6c.8 0 1.4.6 1.4 1.4v11.6c0 .8-.6 1.4-1.4 1.4H7c-.8 0-1.4-.6-1.4-1.4V4.2c0-.8.6-1.4 1.4-1.4zM9.2 14.6h1.6',
    scheduled: 'M10 3.2a6.8 6.8 0 1 0 0 13.6 6.8 6.8 0 0 0 0-13.6zM10 6.4V10l2.4 1.6',
    projects: 'M3.2 6c0-.9.7-1.6 1.6-1.6h3.1l1.6 1.8h5.7c.9 0 1.6.7 1.6 1.6v6.4c0 .9-.7 1.6-1.6 1.6H4.8c-.9 0-1.6-.7-1.6-1.6z',
    labs: 'M8 3.2h4M8.6 3.2v4.6L4.4 14.6c-.6 1 .1 2.2 1.2 2.2h8.8c1.1 0 1.8-1.2 1.2-2.2L11.4 7.8V3.2M6.4 11.6h7.2',
    about: 'M10 3.2a6.8 6.8 0 1 0 0 13.6 6.8 6.8 0 0 0 0-13.6zM10 9.2v4.2M10 6.6h.01',
    archive: 'M3.6 4.4h12.8v3H3.6zM4.8 7.4v7.2c0 .7.5 1.2 1.2 1.2h8c.7 0 1.2-.5 1.2-1.2V7.4M8.4 10.4h3.2',
    search: 'M8.8 3.6a5.2 5.2 0 1 0 0 10.4 5.2 5.2 0 0 0 0-10.4zM12.6 12.6l3.8 3.8',
    close: 'M5.2 5.2l9.6 9.6M14.8 5.2l-9.6 9.6',
    reset: 'M4.4 8.2A5.8 5.8 0 1 1 4.6 12M4.2 4.4v3.8H8'};
  function icon(name) {
    var s = doc.createElementNS('http://www.w3.org/2000/svg', 'svg'); s.setAttribute('viewBox', '0 0 20 20'); s.setAttribute('width', '20'); s.setAttribute('height', '20');
    s.setAttribute('aria-hidden', 'true'); s.setAttribute('class', 'set-ic');
    var p = doc.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', ICON[name]); p.setAttribute('fill', 'none'); p.setAttribute('stroke', 'currentColor');
    p.setAttribute('stroke-width', '1.3'); p.setAttribute('stroke-linecap', 'round'); p.setAttribute('stroke-linejoin', 'round'); s.append(p); return s;
  }

  // 几个里选一个（一组按钮，样子沿用 .st-seg / .st-opt）；左右方向键在组里挪
  function seg(name, items, current, onPick) {
    var g = el('div', 'st-seg'); g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-label', name);
    items.forEach(function (it, i) {
      var on = it[0] === current, b = button('st-opt' + (on ? ' sel' : ''), it[1], function () { if (b.getAttribute('aria-checked') !== 'true') onPick(it[0]); });
      b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(on)); b.tabIndex = on || (current == null && i === 0) ? 0 : -1;
      b.dataset.value = it[0];
      b.onkeydown = function (ev) {
        var d = ev.key === 'ArrowRight' || ev.key === 'ArrowDown' ? 1 : ev.key === 'ArrowLeft' || ev.key === 'ArrowUp' ? -1 : 0; if (!d) return;
        ev.preventDefault(); var all = g.querySelectorAll('.st-opt'), next = all[(i + d + all.length) % all.length]; next.focus(); next.click();
      };
      g.append(b);
    });
    return g;
  }
  // 一行：{key, name, desc, control, below, words}。desc 可以是几句（数组），below 是放在这一行下面整行宽的东西（比如一张小列表）
  function rowEl(r) {
    var row = el('div', 'set-row'); row.dataset.key = r.key || '';
    var mid = el('div', 'set-mid'); mid.append(el('div', 'set-name', r.name));
    [].concat(r.desc || []).forEach(function (d) { if (d) mid.append(typeof d === 'string' ? el('div', 'set-desc', d) : d); });
    row.append(mid);
    if (r.control) { var c = el('div', 'set-ctl'); [].concat(r.control).forEach(function (x) { if (x) c.append(x); }); row.append(c); }
    if (r.below) { var wrap = el('div', 'set-below'); wrap.append(r.below); row.append(wrap); row.classList.add('has-below'); }
    return row;
  }

  // ── 栏目：固定的十二个栏目。build 返回几节：{title, rows: [行]}；节也可以是现成的元素（{title, node}） ──
  var H = {};          // renderer.js 接上的：api、theme、themePref、motion、setMotion、notifyModes、retime、page（fail 设置页不再用，见 rowSay）
  var S = {panel: 'general', query: '', back: 'home', confirm: false, note: '', token: 0, rowNote: null};
  // 一项改了、选了、没存下：结果写在那一行里（按钮旁边看得见），不写在页面最上面，也不走项目对话那条出错条。
  // 下一次重画时摆出来一次；那一行不在了就退回页面顶上，并回到顶上让人看得见
  function rowSay(key, text, warn) { S.rowNote = {key: key, text: text, warn: !!warn, panel: S.query.trim() ? null : S.panel}; }
  function rowFail(key, e, lead) { var w = reason(e); rowSay(key, (lead || '没存下来') + (w ? '：' + w : '，再试一次。'), true); }

  async function general() {
    var api = H.api, ns = null; try { ns = await api.notify(); } catch (e) { ns = null; }
    var modes = H.notifyModes ? H.notifyModes() : [['all', '都提醒'], ['ask', '只提醒等你回复的'], ['off', '不提醒']];
    var tried = el('div', 'set-desc set-said hidden');
    var test = button('btn sm', '试发一条', async function () {
      try { var st = await api.notify('test'); tried.textContent = st && st.problem && st.problem.kind === 'unsupported' ? '这台电脑的系统不支持通知，发不出去。' : '已经交给系统发了一条。没看到的话，看看 Windows 的通知设置。'; }
      catch (e) { tried.textContent = '没发出去：' + plain(e); }
      tried.classList.remove('hidden');
    });
    if (!ns || ns.mode === 'off') test.disabled = true;
    var view = readView(), now = new Date(), clk = function (f) { var h = now.getHours(), m = String(now.getMinutes()).padStart(2, '0'); return f === '12' ? (h < 12 ? '上午 ' : '下午 ') + (h % 12 || 12) + ':' + m : String(h).padStart(2, '0') + ':' + m; };
    var out = [
      {title: '通知', rows: [
        {key: 'notify', name: '系统通知', words: '提醒 弹窗 通知中心',
          desc: ['AI 需要你的时候弹 Windows 通知。你正在看的项目不提醒。',
            ns && ns.problem && ns.problem.kind === 'unsupported' ? el('div', 'set-desc set-warn', '这台电脑的系统不支持通知，提醒发不出去。') : null,
            ns && ns.problem && ns.problem.kind === 'failed' ? el('div', 'set-desc set-warn', '最近一条提醒没发出去：系统没让本软件发。可以在 Windows 设置的「通知」里打开本软件的通知。') : null],
          control: ns ? seg('系统通知', modes.map(function (m) { return [m[0], m[1]]; }), ns.mode, async function (v) {
            try { var st = await api.notify('mode', v); if (H.onNotify) H.onNotify(st); } catch (e) { rowFail('notify', e); } draw(); }) : el('span', 'set-desc', '读不到')},
        {key: 'notify-test', name: '试一下', desc: ['发一条试试，看这台电脑收不收得到。', tried], control: test}]},
      {title: '显示', rows: [
        {key: 'clock', name: '时间格式', words: '24 小时 12 小时 上午 下午 时间',
          desc: '对话里每条消息上面的时间。',
          control: seg('时间格式', [['24', '24 小时（' + clk('24') + '）'], ['12', '12 小时（' + clk('12') + '）']], view.clock, function (v) { setView('clock', v); draw(); })}]}];
    // 打开软件时先到哪（prefs.cjs 的 liteStart，新界面打开那一下照它走）：新旧界面的设置一样，这一行两边都有
    var start = await pref('liteStart');
    if (start !== null) out[1].rows.push({key: 'lite-start', name: '打开软件时', words: '打开 启动 首页 最近的项目 新界面',
      desc: '先到首页看进度，还是直接回最近的项目，只对新界面有效。',
      control: seg('打开软件时', [['home', '首页'], ['recent', '最近的项目']], start === 'recent' ? 'recent' : 'home', function (v) { setPref('liteStart', v); })});
    var hs = helpSection(); if (hs) out.unshift(hs);
    var tr = await transcribeSection(); if (tr) out.push(tr);
    var iso = await isolationSection(); if (iso) out.push(iso);
    var up = await profileSection(); if (up) out.push(up);
    if (root.CreatorFeedback) {
      try { var fb = await root.CreatorFeedback.settingsSection(legacy); out.push({title: fb.dataset.title, sub: fb.dataset.sub, node: fb}); } catch (e) { /* 读不到就不画这一节 */ }
    }
    return out;
  }
  // 本机路径只给短的写法：用户目录下的写成「label/最后一两层」，别处的只留最后两层；完整路径交给悬停提示
  function shortPath(p, label) {
    var s = String(p || '').trim(); if (!s) return '';
    var parts = s.split(/[\\/]+/).filter(Boolean), tail = parts.slice(-2).join('/');
    if (/^[A-Za-z]:[\\/]+(Users|Documents and Settings)[\\/]/i.test(s) || /^\/(home|Users)\//.test(s)) return (label || '用户目录') + '/' + (parts.length > 1 ? parts[parts.length - 1] : tail);
    return parts.length > 2 ? '…/' + tail : parts.join('/');
  }
  // ── 转写：带时间 或 只要文字。只说转写程序选没选，不显示路径、也碰不到密钥（偏好存在 user_data/local.json，由主进程存） ──
  // 软件不自带转写（plugins/material/hear.py）：没选程序时照实说，并告诉用户不装也有别的办法（文字稿放进项目、把字发给 AI）。
  // 不给「打开配置文件夹」：那是软件自己的插件文件夹，里面是程序文件，普通用户进去只会更糊涂。
  // 等「谁能直接听」最多 0.3 秒（读过一次以后是现成的，不拖慢「通用」这一栏）：读出来了回名字（可能是空的）；还在读回 null，读出来以后还在「通用」这一栏就再画一遍。
  // 清单读不了（或者页面上没有 team-ui.js）当成没人能听，照旧黄字
  function hearersSoon() {
    var T = root.TeamUI && root.TeamUI.Settings;
    if (!T || !T.hearers) return Promise.resolve([]);
    var asked = T.hearers().catch(function () { return []; }), late = false;
    if (typeof root.setTimeout !== 'function') return asked;
    asked.then(function () { if (late && S.panel === 'general' && !S.query.trim()) draw(); });
    return Promise.race([asked, new Promise(function (done) { root.setTimeout(function () { late = true; done(null); }, 300); })]);
  }
  function pill(on, text) { return el('span', 'set-pill ' + (on ? 'on' : 'off'), text); }
  var TRACKS = [['timed', '带时间（做字幕用）'], ['text', '只要文字']];
  // 本地转写工具（可选，装在软件自己的程序文件夹里）
  var ASRW = {name: '本地转写工具', on: '装好了', off: '没装', descOn: '已经装好，没选自己的转写程序时，转写会用它。', descOff: '在这台电脑上转写，录音不上传，不花钱，要下载约 240 兆。',
    get: '下载安装', again: '重新安装', useLocal: '当前用本地转写工具，转写在这台电脑上做，录音不上传，不花钱，也不占套餐额度。如果需要 AI 直接听录音，软件会摆一张听音卡，要你本人点「只发这一次」，录音才会发到网上给临时叫来的听写帮手（软件会要求它只听卡上写的那几段，但管不住它真的只读那几段）。想换别的，可以另选转写程序。',
    useService: function (t, metered) { return metered ? '当前用 ' + t + ' 转写，录音会发给 ' + t + '，按录音时长另外收费（每小时 0.78 元，限时 0.39 元）。本地转写工具装好后就不再发出去，改在这台电脑上转。' : '当前用 ' + t + ' 转写，录音会离开这台电脑，上传给 ' + t + '，费用计入你的 ' + t + ' 套餐额度。装上本地转写工具后就不再上传，改在这台电脑上转。'; },
    useOwn: '当前用你自己选的转写程序。它会不会把录音传到网上，软件管不了。',
    useEars: '现在没有可用的转写方式。这台电脑上有能听录音的联网 AI：需要听录音时，软件会摆一张听音卡，要你本人点「只发这一次」，录音才会发到网上给临时叫来的听写帮手（软件会要求它只听卡上写的那几段，但管不住它真的只读那几段），会多等一会儿，花它那边的额度。在场的成员不自己打开录音，在对话里说「可以」不算。装上本地转写工具就改在这台电脑上转，更快，录音也不上传。',
    useNone: '当前没有可用的转写方式，录音转不成文字。你可以装本地转写工具、选自己的转写程序，也可以把文字稿放进项目，或在对话里把要加的字直接发给 AI。'};
  // 本机转写这一行：没装时一个装上的按钮，装的时候换成进度（进度走引导那边的 CreatorOnboard.asr，和引导最后一屏是同一份），没装上给重新下载
  function localRow(loc) {
    var Onb = root.CreatorOnboard, can = !!(Onb && Onb.asr), job = can ? Onb.asr.job() : null, done = loc.installed === true;
    var ctl = [pill(done, done ? ASRW.on : ASRW.off)], desc = [done ? ASRW.descOn : ASRW.descOff];
    if (!done && can) {
      if (job && Onb.asr.running(job)) {
        var pct = Onb.asr.percent(job), line = el('div', 'set-desc', Onb.asr.line(job)), tk = el('div', 'ob-track' + (pct == null ? ' busy' : '')), fill = el('i', 'ob-fill');
        if (pct != null) fill.style.width = pct + '%';
        line.dataset.asrLine = '1'; tk.dataset.asrTrack = '1'; tk.setAttribute('role', 'progressbar'); tk.setAttribute('aria-label', ASRW.name + ' ' + Onb.asr.line(job));
        if (pct != null) tk.setAttribute('aria-valuenow', String(pct));
        tk.append(fill); desc.push(line, tk);
      } else {
        var failed = job && job.stage === 'failed';
        if (failed) desc.push(el('div', 'set-desc set-warn', Onb.asr.line(job)));
        // 这台电脑装不了（ARM 处理器，后台回 code unsupported）：只说那一句，不给重新安装
        if (!(failed && job.code === 'unsupported')) {
          var go = button('btn sm', failed ? ASRW.again : ASRW.get, function () { Onb.asr.start(); draw(); });
          go.setAttribute('aria-label', (failed ? ASRW.again : ASRW.get) + '：' + ASRW.name); ctl.push(go);
        }
      }
    }
    return {key: 'transcribe-local', name: ASRW.name, words: '本机转写 转写 听写 字幕 录音 离线 下载 安装 ' + ASRW.name, desc: desc, control: ctl};
  }
  // 装的时候进度走得快：只改进度那两处，别整页重画；装好了、没装上、开始了再整页重画一次
  var asrWatch = null;
  function watchAsr() {
    var Onb = root.CreatorOnboard;
    if (asrWatch || !Onb || !Onb.asr) return;
    asrWatch = Onb.asr.onChange(function (kind) {
      if (!showing('general')) return;
      var line = doc.querySelector('[data-asr-line="1"]'), tk = doc.querySelector('[data-asr-track="1"]'), job = Onb.asr.job();
      if (kind === 'progress' && line && tk && job) {
        var pct = Onb.asr.percent(job), fill = tk.querySelector('.ob-fill');
        line.textContent = Onb.asr.line(job);
        if (pct != null && fill) { fill.style.width = pct + '%'; tk.classList.remove('busy'); tk.setAttribute('aria-valuenow', String(pct)); }
        return;
      }
      draw();
    });
  }
  async function transcribeSection() {
    var api = H.api, tr = null;
    watchAsr();
    try { tr = await api.settings('transcribe-get'); } catch (e) { tr = null; }
    var bad = !tr || tr.ok === false || (tr.mode !== 'timed' && tr.mode !== 'text');
    var set = {timed: !bad && tr.timed_cmd_set === true, text: !bad && tr.text_cmd_set === true};
    var rows = [{key: 'transcribe', name: '转写成什么样', words: '转写 字幕 听写 时间轴 时间 文字 录音 讲话',
      desc: bad ? ['读不到现在的设置。'] : ['带时间：每句话带着起止时间，做字幕、对口型用得上。', '只要文字：不带时间，适合整理文稿。'],
      control: bad ? null : seg('转写成什么样', TRACKS, tr.mode, async function (v) {
        try { var r = await api.settings('transcribe-set', {mode: v}); if (r && r.ok === false) throw Error(r.why || '没存下'); } catch (e) { rowFail('transcribe', e); } draw(); })}];
    if (!bad) {
      var name = TRACKS.filter(function (x) { return x[0] === tr.mode; })[0][1];
      // 没选转写程序时这台电脑上有没有能直接听声音的 AI（team-ui.js 的 hearers）：有的话不说「转不成文字」，照实说你同意了才听、录音会发给它、慢一些、花哪边的额度；
      // 不会的话照旧黄字。清单一时读不出来（第一次打开要几秒）先不下结论，读出来再画一遍（黄字说转不成，AI 却请了听写帮手听出来了）
      // 软件自己能转写（存了 MiniMax 套餐 Key、没接自己的转写程序时，素材插件把录音发给 MiniMax；transcribe-get 回 service）：不挂黄字，说清录音发给谁、花哪份额度
      // tr.sources：这一种现在实际用哪一条（own 自己的程序、local 本机转写、service MiniMax 套餐、none 都没有；main 的 transcribeInfo 按插件 hear.py 同样的顺序算）
      var src = tr.sources ? tr.sources[tr.mode] || 'none' : tr.service ? 'service' : 'none', useLocal = src === 'local';
      var svc = src === 'service' && !set[tr.mode] && tr.service && typeof tr.service.title === 'string' ? tr.service.title : '';
      var ears = set[tr.mode] || svc || useLocal ? [] : await hearersSoon();
      var words = '转写 程序 选择 清除 听写 录音 字幕 文字稿 听写帮手 本地转写工具 离线 上传 云端';
      // 现在用哪一条就说哪一条；没有可用的转写方式时挂黄字；听写成员清单还没读出来（ears 为 null）先不下结论
      var how = useLocal ? [ASRW.useLocal] : svc ? [ASRW.useService(svc, !!(tr.service && tr.service.metered))] : set[tr.mode] ? [ASRW.useOwn] :
        ears && ears.length ? [ASRW.useEars] : ears === null ? [] : [el('div', 'set-desc set-warn', ASRW.useNone)];
      if (tr.recording) {
        if (svc && tr.recording[svc] !== true) how = [tr.recording[svc] === false ? '不会把声音发给 ' + svc + '。你可以安装本地转写工具。' : '第一次发给 ' + svc + ' 之前会先问你。'];
        ['DeepSeek', 'MiniMax'].forEach(function (vendor) {
          var value = tr.recording[vendor], key = 'transcribe-' + vendor;
          var change = button('btn sm', '更改', async function () {
            try { var r = await api.settings('transcribe-recording', vendor); if (!r || !r.ok) throw Error(r && r.why || '没能保存转写设置，请重试。'); }
            catch (e) { rowFail(key, e); }
            draw();
          });
          change.setAttribute('aria-label', '更改发给 ' + vendor + ' 的权限');
          rows.push({key: key, name: '发给 ' + vendor + ' 转写', words: words + ' ' + vendor,
            desc: ['这台电脑上所有项目共用这个选择。'], control: [pill(value === true, value === true ? '允许发送声音' : value === false ? '不发' : '尚未决定'), change]});
        });
      }
      rows.push({key: 'transcribe-bridge', name: '转写程序', words: words, desc: how});
      if (tr.local) rows.push(localRow(tr.local));   // 主进程回了本机转写的情况才摆这一行
      var HINT = {timed: '做字幕、对口型用这一种。', text: '整理文稿、做总结用这一种。'};
      TRACKS.forEach(function (t) {
        var ctl = [pill(set[t[0]], set[t[0]] ? '已选好' : '没选')];
        var pick = button('btn sm', set[t[0]] ? '换一个…' : '选择程序…', function () { trAct('transcribe-pick', t[0]); });
        pick.setAttribute('aria-label', (set[t[0]] ? '换一个' : '选择') + '「' + t[1] + '」用的转写程序'); ctl.push(pick);
        if (set[t[0]]) { var clr = button('side-link', '清除', function () { trAct('transcribe-clear', t[0]); }); clr.setAttribute('aria-label', '清除「' + t[1] + '」用的转写程序'); ctl.push(clr); }
        rows.push({key: 'transcribe-' + t[0], name: t[1], words: words + ' ' + t[1], desc: [HINT[t[0]]], control: ctl});
      });
    }
    return {title: '转写', sub: '把录音和视频里的讲话变成文字。', rows: rows};
  }
  // 安全隔离（core/bases/lowbox.py）。开着/关着各是什么后果就写在这一行旁边；打开前再确认一次，因为打开以后部分 AI 成员起不来
  var ISO = {title: '安全隔离', sub: '让 AI 成员碰不到你的设置、密钥和发布账号，由 Windows 系统自己挡。',
    on: '开着：系统直接挡住 AI 碰你的设置、密钥和发布账号。现在只有 Claude Code 的成员能用，它要另外登录（软件里没有登录入口）；{stops}起不来。',
    off: '关着：AI 能读到这台电脑上你的账号能读的文件，不限于当前项目。设置和密钥软件会先拦下、每轮核对，能挡住不小心，挡不住存心绕过。',
    ask: '打开以后，{stops}的成员会起不来，Claude Code 也要另外登录，软件里没有登录入口。想用它们，回到这里关掉就行。确定打开吗？',
    openedNote: '已经打开，重开软件后生效。', closedNote: '已经关掉，马上生效。正在干活的成员写不了文件的话，让它再做一次。'};
  var ISO_LINUX = {
    sub: '让 AI 成员碰不到你的设置、密钥和发布账号，由 Linux Bubblewrap（bwrap）命名空间沙箱挡住。',
    on: '开着：由 Linux bwrap 沙箱直接挡住 AI 碰你的设置、密钥、SSH 凭据和项目外文件。当前可用：{works}（隔离里使用独立配置目录，需要单独登录）；{stops}暂不支持隔离。',
    off: '关着：AI 能读到这台电脑上当前用户能读的文件，不限于当前项目。设置和密钥软件会先拦下、每轮核对，能挡住不小心，挡不住存心绕过。',
    ask: '打开以后，AI 成员会在 Linux bwrap 命名空间沙箱与独立配置目录里运行（当前支持：{works}，需要单独登录；{stops}暂不可用）。想切回原样，随时回到这里关掉就行。确定打开吗？',
    openedNote: '已经打开，重开软件后生效。', closedNote: '已经关掉，马上生效。'
  };
  var ISO_MACOS = {
    sub: '让 AI 成员碰不到你的设置、密钥和发布账号，由 macOS Seatbelt（sandbox-exec）沙箱挡住。',
    on: '开着：由 macOS Seatbelt 沙箱直接挡住 AI 碰你的设置、密钥、SSH 凭据和写入项目外文件。当前可用：{works}（隔离里使用独立配置目录，需要单独登录）；{stops}暂不支持隔离。',
    off: '关着：AI 能读到这台电脑上当前用户能读的文件，不限于当前项目。设置和密钥软件会先拦下、每轮核对，能挡住不小心，挡不住存心绕过。',
    ask: '打开以后，AI 成员会在 macOS Seatbelt（sandbox-exec）沙箱与独立配置目录里运行（当前支持：{works}，需要单独登录；{stops}暂不可用）。想切回原样，随时回到这里关掉就行。确定打开吗？',
    openedNote: '已经打开，重开软件后生效。', closedNote: '已经关掉，马上生效。'
  };
  async function isolationSection() {
    var api = H.api, st = null;
    try { st = await api.settings('isolation-get'); } catch (e) { st = null; }
    if (st && (st.supported === false || (st.supported === undefined && st.windows === false))) return null;
    var backend = st && st.backend;
    var copy = backend === 'bwrap' ? ISO_LINUX : backend === 'seatbelt' ? ISO_MACOS : ISO;
    var bad = !st || st.ok === false || !!st.problem;
    var works = bad || !st.works || !st.works.length ? '受支持的 AI' : st.works.join('、');
    var stops = bad || !st.stops || !st.stops.length ? '其他家的 AI' : st.stops.join('、');
    var fill = function (tpl) { return tpl.replace('{works}', works).replace('{stops}', stops); };
    var desc = bad ? [(st && st.error) || '读不到现在的设置。'] : [fill(st.on ? copy.on : copy.off)];
    var ctl = null;
    if (!bad && st.pending && !st.on) {
      desc.push('还有文件夹没还原。请接回硬盘后再试。');
      ctl = [button('btn sm', '重试还原', async function () {
        try { const r = await api.settings('isolation-set', {on:false}); rowSay('isolation', r.ok ? '已还原。' : r.error, !r.ok); }
        catch (e) { rowFail('isolation', e, '还原没完成'); }
        draw();
      })];
    } else if (!bad && S.isoAsk && !st.on) {
      desc = [fill(copy.ask)];
      ctl = [button('btn sm', '先不开', function () { S.isoAsk = false; draw(); }), button('btn sm', '确定打开', async function () {
        S.isoAsk = false;
        try { var r = await api.settings('isolation-set', {on: true}); if (r && r.ok === false) rowSay('isolation', '没打开：' + (r.error || '没存下来。'), true); else rowSay('isolation', copy.openedNote); } catch (e) { rowFail('isolation', e, '没打开'); }
        draw(); })];
    } else if (!bad) {
      ctl = seg('安全隔离', [['on', '开着'], ['off', '关着']], st.on ? 'on' : 'off', async function (v) {
        if (v === 'on') { S.isoAsk = true; draw(); return; }
        try { var r = await api.settings('isolation-set', {on: false}); if (r && r.ok === false) rowSay('isolation', r.error || '还原没完成。', true); else rowSay('isolation', copy.closedNote); } catch (e) { rowFail('isolation', e, '没关掉'); }
        draw(); });
    }
    return {title: ISO.title, sub: copy.sub, rows: [{key: 'isolation', name: '安全隔离', words: '安全 隔离 低完整性 沙箱 bwrap seatbelt sandbox-exec 权限 密钥 隐私 起不来 DeepSeek MiniMax', desc: desc, control: ctl}]};
  }
  // 选、清除：主进程做完只回「配好了没有」，有要交代的才带一句话（不回路径）；取消了、照常存好了都不说（按钮旁边的「已选好」已经变了）
  // 没成的话写在这一种的那一行里；做着的时候再点不理；回来时已经换到别的栏目，这句话不带过去
  async function trAct(op, track) {
    if (S.trBusy) return;
    S.trBusy = true;
    var panel = S.panel, key = 'transcribe-' + track;
    try {
      var r = await H.api.settings(op, {track: track});
      if (S.panel !== panel) return;
      if (!r || r.canceled) return;
      if (r.ok === false) rowSay(key, '没选成：' + (r.error || '没存下来。'), true);
      else if (r.note) rowSay(key, r.note);
    } catch (e) { if (S.panel !== panel) return; rowFail(key, e, '没选成'); } finally { S.trBusy = false; }
    draw();
  }

  // ── AI 记下的偏好（原来叫「跨项目用户偏好待确认」）：Viola在各个项目里发现的、可能对你所有项目都成立的习惯，先放这里等你点头；同意了才写进偏好文件 ──
  function when(v) {
    var t = typeof v === 'number' ? (v < 1e12 ? v * 1000 : v) : Date.parse(v); if (!isFinite(t)) return '';
    var d = new Date(t), p2 = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '年' + (d.getMonth() + 1) + '月' + d.getDate() + '日 ' + p2(d.getHours()) + ':' + p2(d.getMinutes());
  }
  // 记忆（取代「AI 记下的偏好」）：做完视频自动总结的开关、等你确认的卡、已经记住的（改、删）、全部清空。
  // 数据在用户目录（tools/memory_line.py），经 userProfile(op, {memory}) 读写
  var MEM_ASK = null, MEM_DRAFTS = new Map();
  function forgetEdit(ed) { MEM_DRAFTS.delete(ed.key); if (MEM_ASK === ed) MEM_ASK = null; }   // 正在问「删掉这条？」「清空全部记忆？」的那一处：{kind: 'remove'|'clear', text}；正在改的那条：{kind: 'edit', text, draft, topic（用户手选了才有）, clash}
  async function profileSection() {
    var api = H.api, TITLE = '记忆', SUB = '你确认过的习惯，以后所有项目都会照着做。', words = '记忆 记住 习惯 偏好 用户偏好 跨项目 待确认 总结 知识沉淀';
    if (!api || typeof api.userProfile !== 'function') return null;
    var mem = function (op, m) { return api.userProfile(op, {memory: m || {}}).then(function (r) { if (r && r.ok === false) throw Error(r.why || r.error || '没成功'); return r; }); };
    var up = null; try { up = await mem('list'); } catch (e) { up = null; }
    if (!up || !Array.isArray(up.approved)) return {title: TITLE, sub: SUB, rows: [{key: 'memory', name: '读不到', words: words, desc: ['现在读不到记忆，稍后再看。']}]};
    var fail = function (key, e) { var w = reason(e); rowSay(key, '没成功：' + (w ? w.replace(/[。.]$/, '') : '出了点问题') + '，再试一次。', true); };
    var act = async function (key, op, m, ok) { try { await mem(op, m); if (ok) rowSay(key, ok); } catch (e) { fail(key, e); } MEM_ASK = null; if (root.CreatorMemory) root.CreatorMemory.refresh(); draw(); };
    // 和原来记的说法相反（tools/memory_line.py 判的）：一句话加「留这条」「留原来的」，字和确认卡同一份
    var CW = (root.CreatorMemory && root.CreatorMemory.words) || {clash: '和原来记的「{t}」冲突，留哪条？', keepNew: '留这条', keepOld: '留原来的'};
    var clashLine = function (old, keepNew, keepOld) {
      var l = el('div', 'mem-clash'); l.append(el('span', null, String(CW.clash || '').replace('{t}', old)), button('btn sm accent', CW.keepNew, keepNew), button('btn sm', CW.keepOld, keepOld)); return l;
    };
    // 改字：没动类别下拉就不带类别，类别跟着新字走；改完和别的条冲突，先不存，问留哪条
    var editSave = async function (m, ed) {
      var turn = ed.turn = (ed.turn || 0) + 1;
      try {
        var r = await mem('edit', m);
        if (ed.turn !== turn || MEM_DRAFTS.get(ed.key) !== ed || ed.draft !== m.text && ed.draft != null) return;
        if (r && Array.isArray(r.clash) && r.clash.length) { ed.draft = m.text; ed.clash = r.clash; if (MEM_ASK === ed) draw(); return; }
        rowSay('memory-approved', '已改好。');
      } catch (e) { if (MEM_ASK === ed && ed.turn === turn) fail('memory-approved', e); return; }
      forgetEdit(ed); if (root.CreatorMemory) root.CreatorMemory.refresh(); draw();
    };
    var drop = async function (texts) { try { for (var i = 0; i < texts.length; i++) await mem('remove', {old: texts[i]}); rowSay('memory-approved', '已改好。'); } catch (e) { fail('memory-approved', e); } MEM_ASK = null; if (root.CreatorMemory) root.CreatorMemory.refresh(); draw(); };
    var rows = [{key: 'memory', name: '做完视频自动总结', words: words + ' 自动总结 额度',
      desc: '出片或定稿后，小薇会总结这次的习惯，出张卡给你确认。每次会多用一次小薇的额度。',
      control: seg('做完视频自动总结', [['on', '开'], ['off', '关']], up.auto ? 'on' : 'off', function (v) { act('memory', 'auto', {on: v === 'on'}); })}];
    // 等你确认的：卡（和对话里那张同一个样子）、不属于卡的单条
    var cards = Array.isArray(up.cards) ? up.cards : [], single = Array.isArray(up.single) ? up.single : [];
    var wait = el('div', 'mem-wait');
    cards.forEach(function (c) { if (root.CreatorMemory && root.CreatorMemory.cardNode) wait.append(root.CreatorMemory.cardNode(c, function () { draw(); })); });
    single.forEach(function (it) {
      var line = el('div', 'mem-row'), key = 'memory-single-' + String(it.id).replace(/[^\w-]/g, '_'), hit = Array.isArray(it.clash) && it.clash.length;
      line.append(el('span', 'mem-topic', it.topic || '其他'), el('span', 'mem-text', String(it.text || '')));
      if (!hit) line.append(button('btn sm accent', '记住', function () { act('memory-wait', 'approve', {itemId: it.id}, '已记住。'); }),
        button('btn sm', '不记', function () { act('memory-wait', 'reject', {itemId: it.id}); }));
      line.dataset.key = key; wait.append(line);
      if (hit) wait.append(clashLine(it.clash.join('」「'), function () { act('memory-wait', 'approve', {itemId: it.id, replace: true, seen: it.clash}, '已记住。'); }, function () { act('memory-wait', 'reject', {itemId: it.id}); }));
    });
    rows.push({key: 'memory-wait', name: '等你确认的', words: words, desc: cards.length || single.length ? '' : '暂时没有等你确认的。', below: cards.length || single.length ? wait : null});
    // 已经记住的：按类分组，每条改、删
    var approved = up.approved, topics = Array.isArray(up.topics) ? up.topics : ['画幅', '字幕', '声音', '节奏', '交付', '其他'];
    var list = null;
    if (approved.length) {
      list = el('div', 'mem-list');
      topics.forEach(function (t) {
        var mine = approved.filter(function (a) { return a.topic === t; }); if (!mine.length) return;
        list.append(el('div', 'mem-group', t));
        mine.forEach(function (a) {
          var line = el('div', 'mem-row'), ask = MEM_ASK && MEM_ASK.text === a.text && MEM_ASK.itemId === a.id ? MEM_ASK.kind : null;
          var tail = null;
          if (ask === 'edit') {
            var ed = MEM_ASK, input = el('input', 'mem-input'); input.value = ed.draft != null ? ed.draft : a.text; input.maxLength = 200;
            var pick = el('select', 'mem-select'); pick.setAttribute('aria-label', '放在哪一类');
            topics.forEach(function (x) { var o = el('option', null, x); o.value = x; if (x === (ed.topic || t)) o.selected = true; pick.append(o); });
            pick.onchange = function () { ed.topic = pick.value; };
            input.oninput = function () { ed.draft = input.value; ed.clash = null; };
            input.onkeydown = function (ev) { ev.stopPropagation(); if (ev.key === 'Escape') { forgetEdit(ed); draw(); } };
            var save = function (keep) { var m = {old: a.text, text: input.value, itemId: a.id}; if (ed.topic) m.topic = ed.topic; if (keep) { m.keep = keep; m.seen = ed.clash; } editSave(m, ed); };
            line.append(input, pick, button('btn sm accent', '保存', function () { save(); }),
              button('btn sm', '取消', function () { forgetEdit(ed); draw(); }));
            if (ed.clash) tail = clashLine(ed.clash.join('」「'), function () { save('new'); }, function () { forgetEdit(ed); draw(); });
          } else if (ask === 'remove') {
            line.append(el('span', 'mem-text', '删掉这条？以后不再照它做。'), button('btn sm accent', '删掉', function () { act('memory-approved', 'remove', {old: a.text, itemId: a.id}, '已删掉。'); }),
              button('btn sm', '取消', function () { MEM_ASK = null; draw(); }));
          } else {
            if (a.scope) line.append(el('span', 'mem-tag', a.scope + ' · ' + a.kind));
            line.append(el('span', 'mem-text', a.text), button('btn sm', '改', function () { var key = JSON.stringify([a.id,a.text]); MEM_ASK = MEM_DRAFTS.get(key) || {kind: 'edit', key: key, text: a.text, itemId: a.id}; MEM_DRAFTS.set(key,MEM_ASK); draw(); }),
              button('btn sm', '删', function () { MEM_ASK = {kind: 'remove', text: a.text, itemId: a.id}; draw(); }));
            if (Array.isArray(a.clash) && a.clash.length) tail = clashLine(a.clash.join('」「'), function () { drop(a.clash); }, function () { drop([a.text]); });   // 记事本改出来的、老档案里的冲突
          }
          list.append(line); if (tail) list.append(tail);
        });
      });
    }
    rows.push({key: 'memory-approved', name: '已经记住的（' + approved.length + ' 条）', words: words, desc: approved.length ? '' : '还没有记住任何习惯。做完视频后，小薇会问你要记住什么。', below: list});
    var clearing = MEM_ASK && MEM_ASK.kind === 'clear';
    if (approved.length || cards.length || single.length || up.rejected_count) {
      rows.push({key: 'memory-clear', name: '全部清空', words: words + ' 清空 删除',
        desc: clearing ? '清空全部记忆？之前选过不记的也会一起清掉，以后可能会重新问你。' : '',
        control: clearing ? [button('btn sm accent', '清空', function () { act('memory-clear', 'clear', {}, '已清空。'); }), button('btn sm', '取消', function () { MEM_ASK = null; draw(); })]
          : button('btn sm', '全部清空', function () { MEM_ASK = {kind: 'clear'}; draw(); })});
    }
    return {title: TITLE, sub: SUB, rows: rows};
  }
  // feedback-ui.js、team-ui.js 原来自己画「一节」（section(标题, 说明) 返回一个元素再往里放）；这里给它一张卡片，标题由这边画
  function legacy(title, sub) { var c = el('div', 'set-card set-legacy'); c.dataset.title = title; c.dataset.sub = sub || ''; return c; }

  // 配色（ui/palette.js）：几套整套的颜色，点了马上换、存在本机，深浅色各自跟着
  function paletteRow() {
    var P = root.CreatorPalette; if (!P) return null;
    return {key: 'palette', name: '配色', words: '颜色 主色 主题 皮肤 换颜色 ' + P.LIST.map(function (p) { return p.name; }).join(' '),
      desc: '整个软件的颜色。浅色、深色下都用这一套。', control: P.picker(function () { draw(); })};
  }
  async function appearance() {
    var api = H.api, view = readView(), fx = 'system', pack = null;
    try { fx = await api.settings('effects'); } catch (e) { fx = 'system'; }
    try { pack = await api.settings('pack'); } catch (e) { pack = null; }
    var packSaid = el('div', 'set-desc set-said hidden');
    var packRow = {key: 'pack', name: '头像包', words: '头像 形象 图片 小人',
      desc: [pack ? (pack.builtIn ? '用的是软件自带的一套。' : '用的是这个文件夹里的：' + shortPath(pack.where)) : '读不到现在用的是哪一套。'], control: []};
    if (pack) {
      if (pack.restart && !pack.fixed) packRow.desc.push(el('div', 'set-desc set-warn', '换过了，重开软件后换上。'));
      if (pack.error && !pack.restart) packRow.desc.push(el('div', 'set-desc set-warn', (pack.fellBack ? '选的那套用不了，先用自带的：' : '这套用不了，头像先不显示：') + pack.error));
      if (pack.fixed) packRow.desc.push(el('div', 'set-desc', '这次打开时由启动参数指定，这里改了要不带参数重开才算数。'));
      packRow.desc.push(packSaid);
      var pickPack = async function (op) {
        try { var r = await api.settings(op); if (r && r.error) { packSaid.textContent = '没换：这个文件夹不是一套能用的头像包。' + r.error; packSaid.classList.remove('hidden'); return; } if (r) draw(); }
        catch (e) { packSaid.textContent = '没换成：' + plain(e); packSaid.classList.remove('hidden'); }
      };
      packRow.control.push(button('btn sm', '选文件夹…', function () { pickPack('pack-pick'); }));
      if (!pack.builtIn || pack.fellBack) packRow.control.push(button('side-link', '用自带的', function () { pickPack('pack-reset'); }));   // 选的那套读不出、先用着自带的：也能一下改回自带的，那句提醒就不再出
      if (pack.restart && !pack.fixed) packRow.control.push(button('btn sm accent', '现在重开', function () { api.settings('restart').catch(function (e) { rowFail('pack', e, '没重开成'); draw(); }); }));
    }
    return [
      {title: '颜色', rows: [
        {key: 'theme', name: '深浅色', words: '深色 浅色 暗色 夜间 主题 跟随系统',
          desc: '选「跟随系统」时，Windows 换深浅色，软件跟着换。',
          control: seg('深浅色', [['system', '跟随系统'], ['light', '浅色'], ['dark', '深色']], H.themePref(), function (v) { H.theme(v); draw(); })},
        paletteRow()].filter(Boolean)},
      {title: '大小和宽度', rows: [
        {key: 'size', name: '界面大小', words: '字号 字体 缩放 放大 缩小',
          desc: '字、图标和间距一起放大缩小。',
          control: seg('界面大小', CHOICES.size.map(function (s) { return [s, s + '%']; }), view.size, function (v) { setView('size', v); draw(); })},
        {key: 'width', name: '对话宽度', words: '宽屏 大屏幕 铺满',
          desc: '窗口很宽时，消息和输入框最多铺多宽。',
          control: seg('对话宽度', [['normal', '标准'], ['wide', '宽'], ['full', '铺满']], view.width, function (v) { setView('width', v); draw(); })}]},
      {title: '动效', rows: [
        {key: 'effects', name: '消息动效', words: '动画 效果 减少动态效果 打印 散开',
          desc: ['新消息出现、成员加入时的几个小动画。', '「跟随系统」时，Windows 关了动画效果就不放。'],
          control: seg('消息动效', [['system', '跟随系统'], ['on', '一直放'], ['off', '不放']], fx, async function (v) {
            try { var now = await api.settings('effects-set', v); if (root.CreatorFx && root.CreatorFx.setPref) root.CreatorFx.setPref(now); } catch (e) { rowFail('effects', e); } draw(); })},
        {key: 'motion', name: '头像动不动', words: '小人 动画 停住',
          desc: '成员的头像会随着它在做什么变样子。只是样子，不影响处理任务。',
          control: seg('头像动不动', [['on', '会动'], ['off', '停住']], H.motion() ? 'on' : 'off', function (v) { H.setMotion(v === 'on'); draw(); })}]},
      {title: '头像', rows: [packRow]}];
  }

  // ── AI 服务：新建项目时会有谁、这台电脑上接好了哪些、AI 生成花费。数据、选模型面板和确认都用 team-ui.js 那一套（TeamUI.Settings），这里只摆行 ──
  var TEAM_WORDS = '模型 换模型 默认 成员 底座 AI 服务 新建项目 Viola 加成员 加一位 去掉', WHY_WORDS = '底座 模型 AI 服务 接好 连接 能用 用不了 密钥';
  function said(text) { S.note = text; draw(); }
  function more(label, text) { var d = el('details', 'set-more'), s2 = el('summary', null, label); d.append(s2, el('div', 'set-desc', text)); return d; }
  // 软件替用户装的程序在哪、各给谁用、怎么删。列表来自主进程 creator.settings('programs')（代装文件夹下认得的那几个）
  var PW = {title: '自动安装的配套程序', desc: '这些程序是给 AI 成员和软件自己用的工具，不用管理员权限，不会出现在开始菜单，也没有桌面图标。它们只存在软件自己的文件夹里，删除后下次需要时软件会自动再装。', open: '打开所在文件夹',
    empty: '还没安装任何配套程序，需要时软件会自动安装。', del: '需要删除某个程序时，先打开所在文件夹，只删对应的那个程序文件夹，不要删整个软件文件夹。以后需要时软件会自动再装。',
    row: function (program, who) { return program + '，给 ' + who + ' 用'; }, own: function (program) { return program + '，给小薇自己用'; }};
  var PROGRAMS = {opencode: ['OpenCode', '智谱 GLM、自定义订阅'], codebuddy: ['CodeBuddy Code', '腾讯 CodeBuddy'], dsh: ['DeepSeek Harness', 'DeepSeek、智谱 GLM'],
    mcode: ['MiniMax Code', 'MiniMax'], node: ['Node.js', ''], ffmpeg: ['视频处理工具 ffmpeg', ''], asr: ['本地转写工具', '']};
  async function programsSection() {
    var api = H.api; if (!api || typeof api.settings !== 'function') return null;
    var got = null; try { got = await api.settings('programs'); } catch (e) { got = null; }
    if (!got || !Array.isArray(got.programs)) return null;
    var words = '程序 代装 装了 文件夹 删 卸载 开始菜单 小程序', rows = got.programs.filter(function (p) { return PROGRAMS[p.id]; }).map(function (p) {
      var t = PROGRAMS[p.id];
      return {key: 'program-' + rowKey(p.id), name: t[1] ? PW.row(t[0], t[1]) : PW.own(t[0]), words: words, desc: p.mb != null ? ['占 ' + p.mb + ' 兆'] : []};
    });
    if (!rows.length) rows.push({key: 'program-none', name: PW.empty, words: words});
    rows.push({key: 'program-folder', name: PW.open, words: words, desc: [got.where || null, PW.del].filter(Boolean), control: button('btn sm', PW.open, function () { api.settings('programs-folder').catch(function () {}); })});
    return {title: PW.title, sub: PW.desc, rows: rows};
  }
  function rowKey(k) { return String(k).replace(/[^\w-]/g, '_'); }   // 找回焦点要拼选择器，key 里不留引号和空格
  // 「接入引导」这一行：「AI 服务」最上面一行，「通用」的「帮助」里也有一行。后端没接上时没有。
  // 搜「跳过」「新手」「入门」只出「帮助」里那一行（extra），同一件事在搜索结果里不出两遍
  function onboardRow(key, extra) {
    if (!(root.CreatorOnboard && root.CreatorOnboard.available())) return null;
    return {key: key, name: 'AI 接入引导', words: '引导 接入 安装 下载 API Key 服务商 套餐 按量 MiniMax 智谱 DeepSeek CodeBuddy' + (extra || ''),
      desc: '选服务商、下载安装程序、登录或填 API Key，逐家试用并设新项目默认成员。再次打开不影响已保存的 Key。', control: button('btn sm', '开始引导', function () { root.CreatorOnboard.open({from: 'settings'}); })};
  }
  // 让不让软件看电脑上装好的 AI：和引导、新界面选 AI 那一页是同一个回答，在这里随时能改。没答过时是关着的
  async function lookRow() {
    var O = root.CreatorOnboard; if (!(O && O.lookPref && O.setLookPref)) return null;
    var on = false; try { on = await O.lookPref(); } catch (e) { return null; }
    var W = O.WORDS;
    return {key: 'look-ai', name: W.lookSet, words: '电脑 已装 AI 查找 登录 额度 余额 DeepSeek Key 隐私 Claude Codex Antigravity', desc: W.lookSetDesc,
      control: seg(W.lookSet, [['on', '开着'], ['off', '关着']], on ? 'on' : 'off', async function (v) {
        try { await O.setLookPref(v === 'on'); if (root.TeamUI && root.TeamUI.Team) root.TeamUI.Team.load(true, true).catch(function () {}); } catch (e) { rowFail('look-ai', e); }
        draw(); })};
  }
  // 帮助：新手教程（ui/tour.js）和接入引导，「通用」的第一节。打开设置先到「通用」，不用往下翻就看得见；
  // 跳过教程、跳过引导时那句提示说的就是这里。不另开一栏：左栏十二个栏目是定下来的
  function helpSection() {
    var rows = [];
    if (root.CreatorTour) rows.push({key: 'tour', name: '新手教程', words: '教程 引导 新手 入门 怎么用 帮助 功能 跳过 再看 重看',
      desc: '在真实界面上分 7 步讲解常用功能', control: button('btn sm', '开始教程', function () { root.CreatorTour.start({from: 'settings'}); })});
    var guide = onboardRow('onboard-help', ' 新手 入门 跳过 第一次 重新'); if (guide) rows.push(guide);
    return rows.length ? {title: '新手入门', rows: rows} : null;
  }
  // 软件在哪找过电脑上的 AI 程序和 Node.js、ffmpeg（shell/program_finder.py 的记录，引导后端 where），没找到的可以自己指一次（pick）。
  // 字和来源的叫法在 CreatorOnboard.WORDS.found，这里只摆
  async function whereSection() {
    var Onb = root.CreatorOnboard; if (!(Onb && Onb.available && Onb.available() && Onb.where)) return null;
    var W = Onb.WORDS.found, got = null; try { got = await Onb.where(); } catch (e) { got = null; }
    var words = '程序 找 找不到 没认出来 装了 路径 位置 PATH Node.js ffmpeg 指给', rows = [];
    ((got && got.programs) || []).forEach(function (p) {
      var desc = [p.found ? W.whereFound(shortPath(p.path || ''), W.via[p.via] || p.via || '') : W.whereMissing];
      if (p.failed && p.failed.length) desc.push(W.whereBroken(p.failed.length));
      var pick = button('btn sm', W.pickGo, async function () {
        pick.disabled = true; var r = null; try { r = await Onb.pickFor(p.id); } catch (e) { r = null; }
        pick.disabled = false; if (r && r.cancelled) return;
        said(r && r.ok ? W.pickOk(p.title, r.version) : plain(r && r.why) || W.pickFail);
      });
      pick.setAttribute('aria-label', W.pickGo + ' ' + p.title);
      rows.push({key: 'where-' + rowKey(p.id), name: p.title, words: words, desc: desc, control: p.found ? null : pick});
    });
    if (!rows.length) rows.push({key: 'where-none', name: W.whereNone, words: words});
    return {title: W.whereTitle, sub: W.whereSub, rows: rows};
  }
  async function providers() {
    var api = H.api || {}, T = root.TeamUI && root.TeamUI.Settings, out = [];
    // 首次引导（ui/onboard.js）：后端接上了才有这一行，按了从头再走一遍
    var guide = onboardRow('onboard'); if (guide) out.push({title: '分步接入', rows: [guide, await lookRow()].filter(Boolean)});
    var team = null, conn = null;
    try { team = T && T.defaults ? await T.defaults(api, said) : null; } catch (e) { team = null; }
    var rows = [];
    if (team && team.ok) {
      team.members.forEach(function (m) {
        var ctl = [];
        if (m.free) ctl.push(el('span', 'mp-free', '免费'));   // 和选模型面板同一颗绿色徽章，副标题里不再写 [免费]
        if (m.word) ctl.push(el('span', 'mc-chip ' + m.state, m.word));
        if (m.change) { var ch = button('btn sm', '换模型', m.change); ch.setAttribute('aria-label', '给' + m.title + '换模型'); ctl.push(ch); }
        if (m.remove) { var rm = button('side-link', '去掉', m.remove); rm.setAttribute('aria-label', '去掉' + m.title); ctl.push(rm); }
        rows.push({key: 'team-' + rowKey(m.key), name: m.title, words: TEAM_WORDS, desc: [m.caption], control: ctl});
      });
      var acts = [];
      if (team.add) acts.push(button('btn sm', '加成员', team.add));
      if (team.reset) acts.push(button('side-link', '恢复成软件自带的一组', team.reset));
      if (team.editable) rows.push({key: 'team-from', name: team.from === 'user' ? '现在用的是你改过的一组' : '现在用的是软件自带的一组', words: TEAM_WORDS, control: acts});
    } else rows.push({key: 'team-none', name: '读不到', words: TEAM_WORDS, desc: ['读不到新项目默认的一组。']});
    out.push({title: '新建项目时会有谁', sub: '新建的项目一开始就有这几位。只影响以后新建的项目，已经建好的项目不变。', rows: rows});
    out.push({title: '新项目默认的自带工具', sub: '新建的项目里，AI 能用软件自带的哪几样工具。只影响以后新建的项目。', rows: pluginRows(team)});
    try { conn = T && T.connections ? await T.connections() : null; } catch (e) { conn = null; }
    var crow = [];
    if (conn && conn.why) crow.push({key: 'base-why', name: '还列不出来', words: WHY_WORDS, desc: [conn.why]});
    ((conn && conn.bases) || []).forEach(function (b) {
      // 「订阅接入」不是装在电脑上的程序，是在那一栏接好的订阅借 Claude Code 跑：一条都没接好时不列（写着「看不出能不能用」像一个坏掉的程序），
      // 接好了说清是从哪来的
      if (b.name === 'claude_route' && !b.models) return;
      // 「怎么接上」只给用不了的那家（不然看不出能不能用的也接上，刚说找到了又叫去装）
      var desc = b.name === 'claude_route' && b.state !== 'out' ? ['用你在「订阅接入」里接好的订阅' + (b.state === 'ok' ? '。' : '，第一次干活时才知道能不能用。')] :
        b.state === 'ok' ? [] : [b.why, b.state === 'out' && b.fix ? '怎么接上：' + b.fix : null];
      crow.push({key: 'base-' + rowKey(b.name), name: b.title, words: WHY_WORDS, desc: desc, control: el('span', 'mc-chip ' + b.state, b.word)});
    });
    if (!crow.length) crow.push({key: 'base-none', name: '读不到', words: WHY_WORDS, desc: ['读不到这台电脑上的 AI 程序。']});
    out.push({title: '这台电脑上的 AI 程序', sub: '成员用的模型从这些程序里来。', rows: crow});
    var where = await whereSection(); if (where) out.push(where);   // 在哪找过、没找到的自己指
    out.push({title: 'AI 生成花费', rows: [{key: 'gen-cost', name: '花钱之前先问你', words: '花费 花钱 预算 生成 AI 生成',
      desc: ['AI 每次花钱生成之前，会先在对话里问你。', more('了解更多', '它会说清哪家、什么模型、多少钱，你同意了才花。')]}]});
    var made = await programsSection(); if (made) out.push(made);   // 「AI 服务」最下面一节（引导卡上说的就是这里）
    return out;
  }
  // 新项目默认工具：三样软件自带的插件，各一行开 / 关，存法和成员同一套（team-ui.js 的 setPlugins）。全关着（比如老版本留下的空清单）时黄字提醒，并给「全部打开」
  var PLUGIN_WORDS = '插件 工具 自带工具 新项目默认工具 看片 抽帧 读文档 转写 录音 素材 检索 默认 新建项目';
  function pluginRows(team) {
    if (!team || !team.ok || !team.plugins) return [{key: 'plugins-none', name: '读不到', words: PLUGIN_WORDS, desc: ['读不到新项目默认带哪些工具。']}];
    var rows = [];
    if (team.pluginsOff) rows.push({key: 'plugins-off', name: '现在都关着', words: PLUGIN_WORDS,
      desc: [el('div', 'set-desc set-warn', '关掉后新项目里的 AI 用不了内置看片/读文档/转写工具。')],
      control: team.allPlugins ? button('btn sm', '全部打开', function () { team.allPlugins(); }) : null});
    team.plugins.forEach(function (p) {
      var ctl = p.toggle ? seg(p.title, [['on', '开'], ['off', '关']], p.on ? 'on' : 'off', function (v) { p.toggle(v === 'on'); }) : el('span', 'set-desc', p.on ? '开着' : '关着');
      rows.push({key: 'plugin-' + rowKey(p.name), name: p.title, words: PLUGIN_WORDS, desc: [p.about], control: ctl});
    });
    return rows;
  }
  // ── 项目：新项目放在哪（shell-settings.json 的 projectsDir，main.cjs 存）。只写短路径，完整的放在悬停提示里 ──
  // ── 设置里的开关和档位（prefs.cjs）：存在用户目录的 prefs.json ──
  async function pref(key) { var api = H.api || {}; if (typeof api.pref !== 'function') return null; try { return await api.pref(key); } catch (e) { return null; } }
  async function setPref(key, v) { try { await H.api.setPref(key, v); } catch (e) { rowFail(key, e); } draw(); }
  // 对话：AI 干活途中跟你说多少
  var PROGRESS = [['more', '多说进度', '每做完一步，就在对话里告诉你做到哪了、做成什么样了。'], ['normal', '照常', 'AI 自己看情况，在要紧的地方说几句。'],
    ['quiet', '做完再说', '途中不说进度，整件事做完了再告诉你。']];
  // 设置与引导共用同一套字。只读写全局偏好，不修改本项目成员。
  var PARALLEL = {
    "setting": "AI 主动请帮手的意愿",
    "summary": "调整任务能拆分时 AI 主动请帮手的意愿和上限，不是每次都请。选不愿意只是少请，仍可能请人。选超级愿意通常会更快消耗 AI 额度。",
    "low": "不愿意",
    "normal": "正常",
    "high": "超级愿意",
    "lowHint": "适合 AI 额度偏紧时，尽量少请帮手，真需要时仍可能请人分头做。",
    "normalHint": "默认选项，适合 AI 额度够用时，遇到能拆分的任务会按需请帮手分头做。",
    "highHint": "适合 AI 额度宽裕时，遇到能拆分的任务更愿意多请帮手，通常会更快消耗额度。",
    "failed": "没能保存这个档位，请稍后再试。",
    "reset": "AI 请帮手意愿"
  };
  var levels = ['low', 'normal', 'high'], parallelOff, parallelVersion = 0, parallelValue, parallelSaving = false;
  function level(v) { return levels.indexOf(v) < 0 ? 'normal' : v; }
  function updateParallel(value) {
    parallelValue = level(value);
    parallelVersion++;
    var row = H.box && H.box.querySelector('.set-row[data-key="parallelism"]');
    if (!row) return;
    row.querySelectorAll('.st-opt').forEach(function (b) {
      var on = b.dataset.value === parallelValue;
      b.classList.toggle('sel', on);
      b.setAttribute('aria-checked', String(on));
      b.tabIndex = on ? 0 : -1;
    });
    row.querySelector('.set-parallel-error').textContent = '';
  }
  function parallelRow(value) {
    var err = el('div', 'set-desc set-warn set-parallel-error');
    err.setAttribute('role', 'alert');
    var choices = levels.map(function (k) { return [k, PARALLEL[k]]; });
    var group = seg(PARALLEL.setting, choices, level(value), async function (v) {
      if (parallelSaving) return;
      var version = parallelVersion;
      parallelSaving = true;
      group.setAttribute('aria-busy', 'true');
      try {
        await H.api.setPref('parallelism', v);
        // 通知可以先于保存回执到达。旧回执不能把另一窗口选的新值改回去。
        if (version === parallelVersion) updateParallel(v);
      } catch (e) {
        if (version === parallelVersion) err.textContent = PARALLEL.failed;
      } finally {
        parallelSaving = false;
        group.removeAttribute('aria-busy');
      }
    });
    group.querySelectorAll('.st-opt').forEach(function (b) { b.title = PARALLEL[b.dataset.value + 'Hint']; });
    return {key: 'parallelism', name: PARALLEL.setting, desc: [PARALLEL.summary, err], control: group};
  }
  async function chat() {
    var version = parallelVersion;
    var data = await Promise.all([pref('progress'), pref('parallelism')]);
    var now = data[0]; if (now === null) return [];
    var picked = PROGRESS.filter(function (x) { return x[0] === now; })[0] || PROGRESS[1];
    return [{title: 'AI 干活时', rows: [{key: 'progress', name: '途中同步进度', words: '进度 同步 汇报 详细 啰嗦 安静 做完再说 中途 过程',
      desc: [picked[2], '要你拿主意的事、出了问题，哪一档都会马上告诉你。'],
      control: seg('途中同步进度', PROGRESS.map(function (x) { return [x[0], x[1]]; }), picked[0], function (v) { setPref('progress', v); })},
      parallelRow(version === parallelVersion ? data[1] : parallelValue)]}];
  }
  // 项目页上的时间线（剪辑用的页面）：默认开，自己关过的照旧关（默认值在 prefs.cjs）
  async function timelineSection() {
    var on = await pref('timeline'); if (on === null) return null;
    var rows = [{key: 'timeline', name: '时间线', words: '时间线 剪辑 视频 轨道 剪映 草稿',
      desc: '剪视频用。开着时项目里多一个时间线页，能看、能改剪好的片子；关掉只是不显示这一页，什么都不删。',
      control: seg('时间线', [['on', '开'], ['off', '关']], on ? 'on' : 'off', function (v) { setPref('timeline', v === 'on'); })}];
    // 剪辑页预览用小份副本（prefs.cjs 的 cutProxy，默认关）
    var proxy = await pref('cutProxy');
    if (proxy !== null) rows.push({key: 'cut-proxy', name: '预览副本', words: '预览 副本 代理 内存 卡 省内存 清晰 糊 剪辑 播放',
      desc: '在后台给吃资源的视频素材生成 540p 副本，剪辑预览更省内存，画面稍糊。导出成片仍用原素材，默认关。',
      control: seg('预览副本', [['on', '开'], ['off', '关']], proxy ? 'on' : 'off', function (v) { setPref('cutProxy', v === 'on'); })});
    var file = await fileRow(); if (file) rows.push(file);
    var gpu = gpuRow(); if (gpu) rows.push(gpu);
    return {title: '项目页', rows: rows};
  }
  // 双击 .viola 用小薇打开（prefs.cjs 的 openFile，默认开）。只有正式包能登记，从源码打开的不摆这一行。现在归谁要读注册表，慢一点，先画出来再补
  var FILE_TYPE = {name: '双击打开小薇工程文件', about: '双击 .viola 文件，直接用小薇打开。关掉以后，仍然可以在首页点「打开小薇工程」，或在剪辑页的「文件」里打开。',
    copy: '现在双击会用这台电脑上的另一份小薇打开。退出后重新打开这一份，就会换过来。',
    app: '现在 .viola 文件由别的软件打开，小薇没有改动它。想换成小薇，请在文件上点右键，选「打开方式」。',
    unknown: '没能设好，这台电脑可能不让软件改这项设置。仍然可以在首页点「打开小薇工程」，或在剪辑页的「文件」里打开。'};
  async function fileRow() {
    var api = H.api || {}, on = api.projectFile ? await pref('openFile') : null, can = null;
    if (on !== null) try { can = await api.projectFile.type(true); } catch (e) { can = null; }
    if (!can || !can.can) return null;
    var now = el('div', 'set-desc');
    api.projectFile.type().then(function (r) { now.textContent = on && r && FILE_TYPE[r.by] || ''; }, function () {});
    return {key: 'open-file', name: FILE_TYPE.name, words: '双击 打开 工程 文件 viola 关联 打开方式 默认程序 登记', desc: [FILE_TYPE.about, now],
      control: seg(FILE_TYPE.name, [['on', '开'], ['off', '关']], on ? 'on' : 'off', function (v) { setPref('openFile', v === 'on'); })};
  }
  // 导出成片能不能用显卡：打开设置不起 ffmpeg，只读上次检测的结果；点按钮清掉试过的重新检测（用户的 ffmpeg 不带显卡编码、
  // 软件自带的那份没装时先装）。显卡用不上的那句由主进程按原因给（cut/export.cjs 的 ENC_WORDS），和剪辑页导出框同一句（显卡的几个名字是【编码方式】的值）
  var GPU = {name: '显卡导出', ok: '导出成片会用显卡，已选用【编码方式】。', unknown: '还没检测，点「检测显卡」看能不能用。', button: '检测显卡', checking: '正在检测显卡，请稍等。',
    names: {h264_nvenc: 'NVIDIA 显卡', h264_qsv: '英特尔核显', h264_amf: 'AMD 显卡', h264_mf: 'Windows 自带编码', h264_videotoolbox: '苹果显卡'}};
  function gpuRow() {
    var api = H.api || {};
    if (typeof api.encoders !== 'function') return null;
    var desc = el('div', 'set-desc', GPU.unknown), busy = false;
    // 正在装自带的 ffmpeg：每 3 秒再查一次，装好了换上新结果（那一句说装好后会自动再试）
    var watch = function (r) {
      if (r && r.reason === 'installing') setTimeout(function () { if (!desc.isConnected || busy) return; api.encoders('check').then(function (x) { if (!busy) { desc.textContent = say(x); watch(x); } }, function () {}); }, 3000);
    };
    var say = function (r) {
      if (!r) return GPU.unknown;
      if (r.encoder) return GPU.ok.split('【编码方式】').join(GPU.names[r.encoder] || r.encoder);
      return r.say || GPU.unknown;
    };
    var again = button('btn sm', GPU.button, async function () {
      if (busy) return; busy = true; again.disabled = true; desc.textContent = GPU.checking;
      try { var r = await api.encoders('retry'); desc.textContent = say(r); watch(r); } catch (e) { desc.textContent = plain(e) || GPU.unknown; }
      busy = false; again.disabled = false;
    });
    api.encoders('status').then(function (r) { if (!busy) desc.textContent = say(r); }, function () {});
    return {key: 'gpu-export', name: GPU.name, words: '显卡 硬件 编码 加速 导出 出片 慢 处理器 CPU GPU 驱动 ffmpeg', desc: [desc], control: [again]};
  }
  async function projects() {
    var out = await whereProjects(), t = await timelineSection();
    return t ? out.concat([t]) : out;
  }
  async function whereProjects() {
    var api = H.api || {}, dir = null, words = '项目 文件夹 新项目 放在哪 位置 默认 目录';
    if (typeof api.projectsDir !== 'function') return [];
    try { dir = await api.projectsDir('get'); } catch (e) { dir = null; }
    var sub = '首页点「新建项目」时，会在这个文件夹里建一个和项目同名的文件夹。';
    if (!dir || !dir.root) return [{title: '新项目放在哪', sub: sub, rows: [{key: 'projects-dir', name: '读不到', words: words, desc: ['读不到现在放在哪。']}]}];
    var where = el('div', 'set-desc set-path', shortPath(dir.root, '用户目录')); where.title = String(dir.root);
    var oops = el('div', 'set-desc set-warn hidden');
    var pickDir = async function (op) {
      try { var r = await api.projectsDir(op); if (r) draw(); } catch (e) { oops.textContent = '没换成：' + plain(e); oops.classList.remove('hidden'); }
    };
    var ctl = [button('btn sm', '换一个文件夹', function () { pickDir('pick'); })];
    if (dir.custom) ctl.push(button('side-link', '改回默认', function () { pickDir('reset'); }));
    return [{title: '新项目放在哪', sub: sub, rows: [{key: 'projects-dir', name: dir.custom ? '你选的文件夹' : '默认的位置', words: words, desc: [where, oops], control: ctl}]}];
  }

  // 关于：软件版本（和匿名用量统计里的 app_version 是同一个数，取自 shell/package.json）
  async function about() {
    var v = null; try { v = await H.api.settings('version'); } catch (e) { v = null; }
    var out = [{title: '版本', rows: [{key: 'version', name: '小薇', words: '版本 关于 更新', desc: [v && v.version ? '版本 ' + v.version : '读不到版本号。']},
      // 软件自己的许可（代码 AGPL-3.0，角色形象、头像、名字和宣传视频不开源）：一句说清，全文在软件文件夹的 LICENSE，白话版在 许可.md
      {key: 'license', name: '许可', words: '许可 版权 授权 免费 转发 协议 开源 AGPL',
        desc: ['代码按 AGPL-3.0 开放，可以免费使用、修改和转发。角色形象、头像、软件的名字和宣传视频不开源。', '全文在软件文件夹的「LICENSE」里，白话说明在「许可.md」里。']},
      // 界面中文用电脑上装着的 MiSans（ui/base.css），按 MiSans 的授权写明
      {key: 'fonts', name: '字体', words: '字体 MiSans 授权', desc: ['本软件使用了 MiSans 字体。']},
      // 内置动画第一次用时下载的开源组件（shell/anim_engine.py）：Apache-2.0 的声明、GPL-3.0 的全文和对应版本的源码地址都在 shell/anim_licenses
      {key: 'anim-licenses', name: '开源组件', words: '开源 许可 动画 HyperFrames Sculta Apache GPL 源码',
        desc: ['做动画使用了开源工具 HyperFrames（Apache-2.0 协议）和 Sculta（GPL-3.0 协议），会在第一次做动画时自动下载。', '许可全文和源码地址在软件文件夹的「shell/anim_licenses」里，完整清单在「第三方许可.md」里。']}]}];
    // 热更新那一节（ui/update-settings.js）：没加载上、读不出来都当没有
    var more = root.UpdateSettings; if (more && typeof more.sections === 'function') { try { var x = await more.sections(H.api); if (x && x.note) out[0].rows[0].desc.push(x.note); if (x && x.sections) out = out.concat(x.sections); } catch (e) {} }
    return out;
  }
  var PANELS = {
    general: {title: '通用', build: general, summary: '新手入门、记忆、转写、通知、显示、反馈'},
    appearance: {title: '外观', build: appearance, summary: '深浅色、大小、动效、头像'},
    chat: {title: '对话', build: chat, summary: 'AI 干活途中跟你说多少', when: function () { return !!H.api && typeof H.api.pref === 'function'; }},
    // loading：读的时候写什么。这一栏要先问一遍这台电脑上装了哪些 AI 程序，第一次要几秒
    providers: {title: 'AI 服务', build: providers, summary: '新项目有哪几位成员、接好了哪些服务', loading: '正在查这台电脑上装了哪些 AI 程序，第一次打开要等几秒…'},
    threads: {title: '任务', none: true},
    browser: {title: '浏览器', build: function () { return window.CreatorBrowserSettings.build(H.api); }, summary: '登录过的网站、AI 发布前问你', when: function () { return !!window.CreatorBrowserSettings && !!H.api && typeof H.api.browser === 'function'; }},   // 内置浏览器（ui/browser-settings.js）
    devices: {title: '设备', none: true},
    scheduled: {title: '定时任务', none: true},
    projects: {title: '项目', build: projects, summary: '新项目放在哪、时间线、预览副本、双击打开'},
    labs: {title: '实验功能', none: true},
    about: {title: '关于', build: about, summary: '软件版本号'},
    archive: {title: '归档', none: true}};
  var GROUPS = [{title: '', items: ['general', 'appearance', 'chat']}, {title: 'AI', items: ['providers', 'threads', 'browser', 'devices', 'scheduled']},
    {title: '项目', items: ['projects', 'labs']}, {title: '', items: ['about', 'archive']}];
  // none：整栏都是我们还没有的功能（这一版不摆出来）。
  // CreatorSettings.showEmpty 改成 true 就把这几栏也摆出来，点进去照实说还没有（给用户看另一种摆法时用）。
  // 没有内容的栏目（none，或者根本没有 build）不摆：点进去是空的，用户只会更不知道设置里有什么
  function shown(id) { var p = PANELS[id]; return !!p && (api.showEmpty || (!p.none && typeof p.build === 'function' && (!p.when || p.when()))); }

  // ── 别的文件挂一整个栏目进来：addPanel({id, title, summary, icon, group, after, build}) ──
  // build() 回几节，和自带的栏目一样：[{title, sub, rows: [{key, name, desc, control, words}]}]，或者 {title, sub, node}（现成的元素）。
  // icon：20×20 的一条 SVG 路径（d），或一个 SVG 元素；不给就用一个通用的。group：挂进哪一组（组的标题，比如 'AI'、'项目'），
  // after：排在哪个栏目后面；都不给就排在「关于」那一组前面。回 true；名字重了、缺东西就报错，不悄悄盖掉别人的。
  function addPanel(spec) {
    var o = spec || {};
    if (typeof o.id !== 'string' || !/^[a-z][\w-]*$/i.test(o.id)) throw Error('栏目的 id 要是英文字母开头的短名字。');
    if (PANELS[o.id]) throw Error('已经有一个叫 ' + o.id + ' 的栏目了。');
    if (typeof o.title !== 'string' || !o.title.trim()) throw Error('栏目要有标题。');
    if (typeof o.build !== 'function') throw Error('栏目要有 build（回这一栏的几节）。');
    var ic = o.icon;
    if (typeof ic === 'string') { ICON[o.id] = ic; ic = null; } else if (!ic) ICON[o.id] = ICON.general;
    PANELS[o.id] = {title: o.title.trim(), summary: typeof o.summary === 'string' ? o.summary : '', build: o.build, iconEl: ic || null, added: true};
    var g = null, at = -1;
    if (o.after) GROUPS.forEach(function (x) { var i = x.items.indexOf(o.after); if (i >= 0) { g = x; at = i + 1; } });
    if (!g && o.group) g = GROUPS.filter(function (x) { return x.title === o.group; })[0] || null;
    if (!g) { g = GROUPS.filter(function (x) { return x.added; })[0]; if (!g) { g = {title: '', items: [], added: true}; GROUPS.splice(GROUPS.length - 1, 0, g); } }
    g.items.splice(at >= 0 ? at : g.items.length, 0, o.id);
    if (H.box && H.box.querySelector('.set-page')) draw();
    return true;
  }

  function sectionEl(sec) {
    var s = el('section', 'st-sec set-sec'); s.append(el('h2', 'set-h', sec.title));
    if (sec.sub) s.append(el('p', 'set-sub', sec.sub));
    if (sec.node) s.append(sec.node);
    else { var card = el('div', 'set-card'); sec.rows.forEach(function (r) { card.append(rowEl(r)); }); s.append(card); }
    return s;
  }
  function nav() {
    var box = el('nav', 'set-nav'); box.setAttribute('aria-label', '设置的栏目');
    box.onkeydown = function (ev) {   // 焦点在栏目上：上下键走到上一栏、下一栏，回车打开
      var d = ev.key === 'ArrowDown' ? 1 : ev.key === 'ArrowUp' ? -1 : 0, on = d && ev.target.closest && ev.target.closest('.set-tab'); if (!on) return;
      var all = [].slice.call(box.querySelectorAll('.set-tab')), to = all[all.indexOf(on) + d]; ev.preventDefault(); if (to) to.focus();
    };
    var find = el('label', 'set-find'); find.append(icon('search'));
    var q = el('input'); q.type = 'search'; q.placeholder = '搜索设置'; q.value = S.query; q.setAttribute('aria-label', '搜索设置'); q.id = 'set-query';
    // 打字时只换右边，搜索框本身不动（中文输入法拼到一半时不打断，选字以后 compositionend 再搜）
    q.oninput = function (ev) { if (ev.isComposing) return; S.query = q.value; draw(false, true); };
    q.addEventListener('compositionend', function () { S.query = q.value; draw(false, true); });
    q.onkeydown = function (ev) { if (ev.key === 'Escape' && q.value) { ev.preventDefault(); ev.stopPropagation(); q.value = ''; S.query = ''; draw(false, true); } };
    find.append(q); box.append(find);
    GROUPS.forEach(function (g, gi) {
      var items = g.items.filter(shown); if (!items.length) return;
      var grp = el('div', 'set-grp' + (gi === GROUPS.length - 1 ? ' last' : ''));
      if (g.title && items.length > 1) grp.append(el('div', 'set-grp-h', g.title));
      items.forEach(function (id) {
        var p = PANELS[id], on = !S.query && S.panel === id;
        var b = button('set-tab' + (on ? ' sel' : '') + (p.none ? ' empty' : ''), null, function () { S.panel = id; S.query = ''; S.confirm = false; draw(true); });
        var words = el('span', 'set-tab-w'); words.append(el('span', 'set-tab-t', p.title)); if (p.summary) {
          // 按顿号分段，每段不折开：折行只落在顿号后面，节名不会被拆成两行（不然「转写」会折成「转」「写」）
          var sum = el('span', 'set-tab-s'), parts = p.summary.split('、');
          parts.forEach(function (k, i) { sum.append(el('span', 'set-tab-k', k + (i < parts.length - 1 ? '、' : ''))); });
          words.append(sum);
        }
        if (p.summary) b.title = p.summary;   // 一行放不下的那几个字，停一下就看得到全的
        b.append(p.iconEl ? p.iconEl.cloneNode(true) : icon(id), words); b.dataset.panel = id; if (on) b.setAttribute('aria-current', 'page');
        grp.append(b);
      });
      box.append(grp);
    });
    return box;
  }
  function top(where) {
    var bar = el('div', 'set-top');
    var crumb = el('div', 'set-crumb'); crumb.append(el('span', '', '设置'), el('span', 'set-sep', '/'), el('b', '', where)); bar.append(crumb);
    var acts = el('div', 'set-acts');
    var rs = button('set-act', null, function () { S.confirm = !S.confirm; draw(); }); rs.append(icon('reset'), el('span', '', '恢复默认')); rs.setAttribute('aria-expanded', String(S.confirm));
    var cl = button('set-act icon', null, function () { close(); }); cl.append(icon('close')); cl.setAttribute('aria-label', '关闭设置'); cl.title = '关闭设置';
    if (root.CreatorFeatureHelp) acts.append(root.CreatorFeatureHelp.catalogButton());
    acts.append(rs, cl); bar.append(acts);
    return bar;
  }
  var RESET_WHAT = '深浅色、配色、界面大小、对话宽度、时间格式、消息动效、头像动不动、头像包、系统通知、新项目放在哪、干活途中同步进度、' + PARALLEL.reset + '、时间线、预览副本、双击打开小薇工程文件';
  function confirmBar() {
    var b = el('div', 'set-confirm'); b.setAttribute('role', 'alert');
    var t = el('div', 'set-mid'); t.append(el('div', 'set-name', '恢复成刚装好时的样子？'), el('div', 'set-desc', '会改回去的：' + RESET_WHAT + '。'), el('div', 'set-desc', '新项目默认有哪几位成员、匿名用量统计开不开都不变。'));
    var go = button('btn sm danger', '恢复默认', function () { resetAll(); });
    b.append(t, go, button('btn sm', '取消', function () { S.confirm = false; draw(); }));
    return b;
  }
  async function resetAll() {
    var api = H.api, packBefore = null, failed = '';
    try { packBefore = await api.settings('pack'); } catch (e) { packBefore = null; }
    try { await api.settings('reset'); } catch (e) { failed = plain(e); }
    if (typeof api.resetPrefs === 'function') { try { await api.resetPrefs(); } catch (e) { failed = failed || plain(e); } }
    try { root.localStorage.removeItem(VIEW_KEY); } catch (e) { /* 存储用不了：下面照样按默认放 */ }
    applyView(readView()); if (H.retime) H.retime();
    H.theme('system'); H.setMotion(true);
    if (root.CreatorPalette) root.CreatorPalette.set(root.CreatorPalette.DEFAULT);
    if (root.CreatorFx && root.CreatorFx.setPref) root.CreatorFx.setPref('system');
    var packAfter = null; try { packAfter = await api.settings('pack'); } catch (e) { packAfter = null; }
    S.confirm = false;
    S.note = failed ? '有几样没恢复成：' + failed : '已恢复默认。' + (packAfter && packAfter.restart && !(packBefore && packBefore.restart) ? '头像包要重开软件才换回自带的。' : '');
    draw();
  }

  async function panelSections(id) { var p = PANELS[id]; return p.build ? p.build() : []; }
  // 搜索认的是用户在设置页上看得到的字（原来只认小节标题、行的名字和写成字符串的说明，按左栏写的「API Key」「MCP」「导入」去搜反而说没有找到）。
  // seen：一样东西上看得到的字。字符串原样；元素收它里面的字（按钮、选项、表里的标签都算），藏着的（hidden、.hidden）不算，输入框里的提示字算
  function seen(x) {
    if (x == null || x === false) return '';
    if (typeof x === 'string' || typeof x === 'number') return String(x);
    if (Array.isArray(x)) return x.map(seen).join(' ');
    if (typeof x !== 'object') return '';
    if (x.nodeType === 3) return x.nodeValue || '';
    if (x.nodeType === 8 || x.hidden === true || (x.classList && x.classList.contains && x.classList.contains('hidden'))) return '';
    var out = typeof x.placeholder === 'string' ? x.placeholder : '', kids = x.childNodes || (x.children && x.children.length ? x.children : null);
    if (!kids) return out + ' ' + (x.textContent || '');
    for (var i = 0; i < kids.length; i++) out += ' ' + seen(kids[i]);
    return out;
  }
  function has(text, q) { return String(text || '').toLowerCase().indexOf(q) >= 0; }
  function matches(r, q) { return has([r.name, seen(r.desc), r.words || '', seen(r.control), seen(r.below)].join(' '), q); }
  // 搜索时一栏里搜到的几节，加进 body，回搜到几处。搜到的行连同它的按钮、选项一起摆出来，在结果里就能改。
  // 搜到的是栏目名（左栏那一行的大字），或者是左栏那行小字里的词、栏里别处又没有：整栏都摆出来
  function hits(id, secs, q, body) {
    var P = PANELS[id], n = 0, found = [], head = function (sec) { return sec.title ? P.title + ' › ' + sec.title : P.title; };
    var all = function () { return (secs || []).map(function (sec) { return sec.node ? {title: head(sec), sub: sec.sub, node: sec.node} : {title: head(sec), sub: sec.sub, rows: sec.rows || []}; }); };
    (secs || []).forEach(function (sec) {
      var whole = has((sec.title || '') + ' ' + (sec.sub || ''), q);   // 搜到的是这一节的小标题：整节都摆出来
      if (sec.node) { if (whole || has(seen(sec.node), q)) found.push({title: head(sec), sub: sec.sub, node: sec.node}); return; }
      var rows = whole ? sec.rows || [] : (sec.rows || []).filter(function (r) { return matches(r, q); });
      if (rows.length) found.push(whole ? {title: head(sec), sub: sec.sub, rows: rows} : {title: head(sec), rows: rows});
    });
    if (has(P.title, q) || (!found.length && has(P.summary, q))) found = all();
    found.forEach(function (hit) { if (hit.node || hit.rows.length) { body.push(sectionEl(hit)); n += hit.node ? 1 : hit.rows.length; } });
    return n;
  }
  function markNav(box, q) {
    box.querySelectorAll('.set-tab').forEach(function (b) { var on = !q && b.dataset.panel === S.panel; b.classList.toggle('sel', on); if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); });
  }
  // 搜索时各栏读到的几节（栏目 → Promise）：打字只换要找的字，不再把每一栏从后台重读一遍；改了一项、换栏目、关掉搜索都重读
  var searching = null;

  // 画一遍。换栏目时回到顶上；同一栏目里重画（改了一项）保持滚动位置，焦点放回原来那一项。
  // keepNav：搜索时只换右边，左边（含搜索框）原样留着，只改哪一栏标成选中
  // 点了栏目、打了字：左边马上标上；右边要读一会儿（远控、外部工具这几栏要起后台程序）时先写「正在读…」，搜索时哪一栏先读完先摆出来
  async function draw(scrollTop, keepNav) {
    var box = H.box; if (!box) return;
    var token = ++S.token, keep = box.querySelector('.set-main'), y = keep ? keep.scrollTop : 0;
    var focus = doc.activeElement && box.contains(doc.activeElement) ? (doc.activeElement.id || (doc.activeElement.closest('.set-row') || {}).dataset) : null;
    var tabWas = doc.activeElement && box.contains(doc.activeElement) && doc.activeElement.dataset ? doc.activeElement.dataset.panel : null;   // 焦点在左栏哪一栏上：整页重画以后还放回那一栏
    var focusKey = focus && typeof focus === 'object' ? focus.key : null, focusVal = doc.activeElement && doc.activeElement.dataset ? doc.activeElement.dataset.value : null;
    var q = S.query.trim().toLowerCase(), what = q ? 'search' : 'panel:' + S.panel, placed = false;
    var navNow = box.querySelector('.set-page > .set-nav'); if (navNow) markNav(navNow, q);
    function place(main, last) {
      if (token !== S.token) return false;
      main.dataset.what = what;
      if (S.confirm) main.insertBefore(confirmBar(), main.children[1]);
      var cur = box.querySelector('.set-page > .set-main'), oldNav = box.querySelector('.set-page > .set-nav');
      var at = placed ? (cur ? cur.scrollTop : 0) : (scrollTop === true ? 0 : y);
      if (last) {
        if (S.note) { var n = el('p', 'set-note', S.note); n.setAttribute('role', 'status'); main.insertBefore(n, main.children[1]); S.note = ''; }
        var rn = S.rowNote; S.rowNote = null;
        if (rn && (q || !rn.panel || rn.panel === S.panel)) {
          var row = main.querySelector('.set-row[data-key="' + rowKey(rn.key) + '"]'), mid = row && row.querySelector('.set-mid');
          if (mid) { var said = el('div', 'set-desc set-row-note ' + (rn.warn ? 'set-warn' : 'set-said'), rn.text); said.setAttribute('role', rn.warn ? 'alert' : 'status'); mid.append(said); }
          else { var top1 = el('p', 'set-note', rn.text); top1.setAttribute('role', 'status'); main.insertBefore(top1, main.children[1]); at = 0; }
        }
      }
      if ((keepNav || placed) && oldNav && cur) { cur.replaceWith(main); markNav(oldNav, q); }
      else { var page = el('div', 'set-page'); page.append(nav(), main); box.replaceChildren(page);
        var tabNow = tabWas && page.querySelector && page.querySelector('.set-tab[data-panel="' + tabWas + '"]'); if (tabNow && (!doc.activeElement || doc.activeElement === doc.body)) tabNow.focus({preventScroll: true}); }
      placed = true;
      main.scrollTop = at;
      if (!last) return true;
      if (focus === 'set-query') { var qi = doc.getElementById('set-query'); if (qi) { qi.focus(); qi.setSelectionRange(qi.value.length, qi.value.length); } }
      else if (focusKey) { var r = main.querySelector('.set-row[data-key="' + focusKey + '"]'); var t = r && (focusVal && r.querySelector('[data-value="' + focusVal + '"]') || r.querySelector('button,input')); if (t) t.focus(); }
      return true;
    }
    function shell(text) {
      var m = el('main', 'set-main'), title = q ? '搜索「' + S.query.trim() + '」' : PANELS[S.panel].title;
      m.append(top(q ? '搜索' : PANELS[S.panel].title), el('h1', 'set-title', title)); if (text) m.append(el('p', 'set-empty set-loading', text)); return m;
    }
    var slow = keep && keep.dataset.what === what || typeof root.setTimeout !== 'function' ? null : root.setTimeout(function () { if (!placed) place(shell(q ? '正在找…' : PANELS[S.panel].loading || '正在读…'), false); }, 150);
    try {
      if (q) {
        if (!keepNav || !searching) searching = {};
        var ids = [], got = {}, left;
        GROUPS.forEach(function (g) { g.items.forEach(function (id) { if (shown(id)) ids.push(id); }); });
        ids.forEach(function (id) { if (!searching[id]) searching[id] = panelSections(id).then(null, function () { return []; }); });
        left = ids.length;
        var paint = function () {
          var main = shell(''), body = [], n = 0;
          ids.forEach(function (id) { if (got[id]) n += hits(id, got[id], q, body); });
          if (!n && !left) main.append(el('p', 'set-empty', '没有找到。换个说法试试，比如「深色」「通知」「头像」。'));
          body.forEach(function (b) { main.append(b); });
          if (left) main.append(el('p', 'set-empty set-loading', n ? '还在找其他几栏…' : '正在找…'));
          place(main, !left);
        };
        if (!left) paint();
        else await new Promise(function (done) {
          ids.forEach(function (id) {
            searching[id].then(function (secs) { if (token !== S.token) return done(); got[id] = secs || []; left--; paint(); if (!left) done(); });
          });
        });
      } else {
        searching = null;
        var p = PANELS[S.panel], secs;
        try { secs = await panelSections(S.panel); } catch (e) { secs = [{title: p.title, rows: [{key: 'panel-error', name: '这一栏没读出来', desc: ['过一会儿再点一次。']}]}]; }
        if (token !== S.token) return;
        var main2 = shell('');
        secs.forEach(function (sec) { main2.append(sectionEl(sec)); });
        place(main2, true);
      }
    } finally { if (slow && typeof root.clearTimeout === 'function') root.clearTimeout(slow); }
  }
  // 打开设置时顺手把「这台电脑上装了哪些 AI 程序」先读起来（读过就不再读）：点到「AI 服务」时多半已经读好，「通用」里转写那一节也要用
  function open(back) { S.back = back && back !== 'settings' ? back : S.back; S.query = ''; S.confirm = false;
    var team = root.TeamUI && root.TeamUI.Team; if (team && typeof team.load === 'function') Promise.resolve().then(function () { return team.load(); }).catch(function () {});
    return draw(true).then(function (v) { focusFind(); return v; }); }
  // 打开设置就能直接打字找：光标先放在搜索框里。画的这会儿用户已经点了别处（光标在这一页的别的东西上）就不抢
  function focusFind() {
    var q = visible() && doc.getElementById('set-query'), a = doc.activeElement;
    if (q && typeof q.focus === 'function' && (!a || a === doc.body || !H.box.contains(a))) q.focus({preventScroll: true});
  }
  function visible() { return !!H.box && typeof H.box.getClientRects === 'function' && H.box.getClientRects().length > 0; }
  // Esc 收起设置，回到打开它之前的那一页。先收小的：正在搜就清掉搜索，正在问「恢复默认」就收起那一问；弹窗、教程开着，或在别的格子里打字时不管
  function onEsc(ev) {
    if (ev.key !== 'Escape' || ev.defaultPrevented || ev.isComposing || !visible()) return;
    var t = ev.target;
    if (t && t.id !== 'set-query' && typeof t.matches === 'function' && t.matches('input:not([type="checkbox"]):not([type="radio"]), textarea, select, [contenteditable="true"]')) return;
    if (root.CreatorTour && root.CreatorTour.running && root.CreatorTour.running()) return;
    var over = [].slice.call(doc.querySelectorAll('dialog[open], [aria-modal="true"], [role="menu"]')).some(function (n) { return n.getClientRects().length > 0; });
    if (over) return;
    ev.preventDefault();
    if (S.query) { S.query = ''; draw(); return; }
    if (S.confirm) { S.confirm = false; draw(); return; }
    close();
  }
  if (typeof doc.addEventListener === 'function') doc.addEventListener('keydown', onEsc);
  function close() { S.confirm = false; if (H.page) H.page(S.back || 'home'); }
  function attach(o) {
    if (typeof parallelOff === 'function') parallelOff();
    H = o || {};
    parallelOff = H.api && typeof H.api.onPref === 'function' && H.api.onPref(function (key, value) {
      if (key === 'parallelism') updateParallel(value);
    });
  }
  function show(id, back) { if (back && back !== 'settings') S.back = back; S.confirm = false; if (PANELS[id]) { S.panel = id; S.query = ''; } return draw(true); }
  function reveal(key) {
    var r = H.box && H.box.querySelector('.set-row[data-key="' + String(key).replace(/[^\w-]/g, '') + '"]'); if (!r) return false;
    r.scrollIntoView({block: 'center'}); r.classList.add('flash'); setTimeout(function () { r.classList.remove('flash'); }, 1600);
    var f = r.querySelector('.st-opt.sel, button, input'); if (f) f.focus({preventScroll: true}); return true;
  }

  // ui：挂栏目的文件做行时用的同一套小零件（几个里选一个 seg、元素 el、按钮 button），样子和自带的一样
  // showing(id)：设置页现在摆着这一栏（或在搜索，搜索结果里有每一栏）。挂栏目的文件在后台的事做完时先问一句再重画，
  // 免得用户已经换到别的栏目填表，那边一做完把这边整页重画、填了一半的字被清掉
  function showing(id) { return S.query.trim() ? true : S.panel === id; }
  var api = root.CreatorSettings = {PROGRAM_WORDS: PW, attach: attach, draw: draw, open: open, show: show, reveal: reveal, showing: showing, readView: readView, setView: setView, shortPath: shortPath, PANELS: PANELS, GROUPS: GROUPS, showEmpty: false,
    addPanel: addPanel, ui: {el: el, button: button, seg: seg, plain: plain, reason: reason}};
})(window);
