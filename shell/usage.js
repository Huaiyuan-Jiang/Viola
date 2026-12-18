// 额度页（左边「额度」入口点进去）：把 plugins.usage status 的输出画成「每家还剩多少、什么时候恢复」的进度条列表。
// 只认输出的结构（accounts[].status/source/observed_at/windows[].unit/used_percent/remaining_percent/remaining/limit/reset_at），不认死哪几家：
// 新加的家、按余额或积分算的窗口、不认识的窗口名、没给恢复时间的，都照样画；读不到的写读不到，不画成 0 也不画成满。插件给的 reason 不给人看。
// 哪几家算「你的项目在用的」只看这位用户自己的项目和默认项目里每位成员用的模型，不写死任何一家，也不按谁的账号、套餐、习惯来。
// 所有字用 textContent 写，不拼 HTML。
(function (root) {
  'use strict';
  // 给人看的家名。插件只给代号，没给名字，这张表是页面自己配的（列为要插件给的）；不在表里的家只好显示代号。
  var NAMES = {'kimi-code': 'Kimi', minimax: 'MiniMax', 'volc-ark': '火山 Coding Plan', 'volc-agent': '火山 Agent Plan', codex: 'Codex（GPT）', cursor: 'Cursor',
    'deepseek-official': 'DeepSeek', workbuddy: 'WorkBuddy', 'xiaomi-mimo': '小米 MiMo', 'xiaomi-mimo-plan': '小米 MiMo 套餐', claude: 'Claude 订阅',
    'anthropic-api': 'Claude API', gemini: 'Gemini', qwen: '通义千问', zhipu: '智谱'};
  // 用自己的登录、花自己那份额度，软件却查不到额度的程序（插件不列它们：它们不给别的软件查）。项目里有成员用它（包括临时请来的帮手）时，
  // 照样列在「你的项目在用的」里，写读不到和去哪里看（听写帮手花的是 Antigravity 的额度，额度页上却没有它）。
  // 不在表里的程序（dsh、opencode 这种替别家跑或走免费线路的，测试用的假程序）对不上哪家就不列。表里的程序插件哪天列出来了，就用插件的那张
  var OWN = {antigravity: 'Antigravity', gemini: 'Gemini CLI'};
  // 每格多长：插件只给格子的代号，这张表按各家接口的叫法翻（session、5h 是 5 小时，weekly 每周，monthly 每月），同样列为要插件给的。
  // 插件给了这一格多少分钟（minutes）的，这张表认不出时照分钟叫。Claude Code 报的格子叫 five_hour、seven_day（原来没认出来，两格叫「本期 1」「本期 2」）。
  var SPAN = {limit_5h: '5 小时', '5h': '5 小时', session: '5 小时', afpfivehour: '5 小时', five_hour: '5 小时', limit_7d: '每周', weekly: '每周', afpweekly: '每周',
    seven_day: '每周', seven_day_opus: 'Opus 每周', seven_day_sonnet: 'Sonnet 每周',
    limit_month_total: '每月', monthly: '每月', afpmonthly: '每月', daily: '每天', afpdaily: '每天', balance: '余额'};
  var UNITS = {cny: '元', rmb: '元', yuan: '元', usd: '美元', credits: '积分', credit: '积分', points: '积分', tokens: 'token', token: 'token'};
  function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }
  // 恢复时间（秒）：超出日期能表示的范围就当没给，原来写成「115719942 天后恢复（NaN-NaN NaN:NaN）」
  function moment(v) { v = num(v); return v != null && !isNaN(new Date(v * 1000).getTime()) ? v : null; }
  // 认不出这一格多久一轮：有恢复时间的叫「本期」，没有的（一次给的总量、积分包）叫「总量」。
  // generic 记着这是软件起的名字（models.js 说额度用完时不提它），别处只认这个标记，不认这几个字
  function byMinutes(m) {
    if (!(typeof m === 'number' && m > 0 && Math.floor(m) === m)) return '';
    return m === 10080 ? '每周' : m === 1440 ? '每天' : m % 10080 === 0 ? m / 10080 + ' 周' : m % 1440 === 0 ? m / 1440 + ' 天' : m % 60 === 0 ? m / 60 + ' 小时' : m + ' 分钟';
  }
  function spanName(id, i, n, resets, minutes) {
    var key = String(id || '').toLowerCase(), tail = key.split(':').pop(), base = resets ? '本期' : '总量', known = SPAN[key] || SPAN[tail] || byMinutes(minutes);
    return {name: known || (n > 1 ? base + ' ' + (i + 1) : base), generic: !known};
  }
  function plain(v) { return Math.abs(v) >= 100 ? Math.round(v).toLocaleString('zh-CN') : String(Math.round(v * 100) / 100); }
  function when(t, now) {
    var s = t - now; if (s <= 0) return '应该已经恢复了';
    var d = new Date(t * 1000), p = function (x) { return (x < 10 ? '0' : '') + x; };
    var at = (d.getMonth() + 1) + '-' + d.getDate() + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
    var rel = s < 3600 ? Math.max(1, Math.round(s / 60)) + ' 分钟后' : s < 86400 ? Math.round(s / 3600) + ' 小时后' : Math.round(s / 86400) + ' 天后';
    return rel + '恢复（' + at + '）';
  }
  function soon(t, now) { var s = t - now; return s <= 0 ? '' : (s < 3600 ? Math.max(1, Math.round(s / 60)) + ' 分钟后' : s < 86400 ? Math.round(s / 3600) + ' 小时后' : Math.round(s / 86400) + ' 天后') + '恢复'; }
  // 快用完的线：按显示出来的整数比，剩 10% 及以下标黄，5% 及以下标红；不到 1% 仍单算「用完」（插件派活的保留线，models.js 认它）
  function toneOf(shown, raw) { return raw < 1 ? 'out' : shown <= 5 ? 'red' : shown <= 10 ? 'warn' : 'ok'; }
  var RANK = {out: 3, red: 2, warn: 1, ok: 0, unknown: -1};
  // bare：只要「N 分钟前」那一截（上次记录那一行用），不靠事后删字
  function ago(t, now, bare) { var s = now - t, q = bare ? '' : '查的'; return s < 90 ? (bare ? '刚才' : '刚查的') : s < 3600 ? Math.round(s / 60) + ' 分钟前' + q : s < 86400 ? Math.round(s / 3600) + ' 小时前' + q : Math.round(s / 86400) + ' 天前' + q; }

  // 一个窗口 → {name, left（0 到 1，null 是读不到）, text, tone, reset}
  function slot(w, i, n, now) {
    var sn = spanName(w.id, i, n, !!(w.reset_at && moment(w.reset_at.unix)), w.minutes);
    var out = {name: sn.name, generic: sn.generic, left: null, text: '读不到', tone: 'unknown', reset: '', noReset: false, soon: '', passed: false};
    var rp = num(w.remaining_percent), up = num(w.used_percent), rem = num(w.remaining), lim = num(w.limit);
    if (w.unit === 'percent' || rp != null || up != null) {
      if (rp == null && up != null) rp = 100 - up;
      if (rp != null) {
        rp = Math.max(0, Math.min(100, rp)); out.left = rp / 100;
        // 往下取整，不把剩的说多；不到 1% 单说（插件派活时把不到 1% 当作用完，见 plugins/usage/service.py 的保留线）
        out.text = rp <= 0 ? '剩 0%' : rp < 1 ? '剩不到 1%' : '剩 ' + Math.floor(rp) + '%';
        out.tone = toneOf(rp <= 0 ? 0 : Math.floor(rp), rp);
      }
    } else if (rem != null) {
      var u = UNITS[String(w.unit || '').toLowerCase()] || '';
      out.text = '剩 ' + plain(rem) + (u ? ' ' + u : '') + (lim != null ? '（共 ' + plain(lim) + '）' : '');
      out.left = lim ? Math.max(0, Math.min(1, rem / lim)) : null;
      // 只有余额、没有总量的，看不出快不快用完，只在用光时标
      out.tone = rem <= 0 ? 'out' : out.left != null ? toneOf(Math.floor(out.left * 100), out.left * 100) : 'ok';
    }
    var r = w.reset_at ? moment(w.reset_at.unix) : null;
    // 一点没用过、也没给恢复时间的（火山的 5 小时常这样）不写这一行；用过了却没给的，照实写没给
    // 余额、积分这种不按时间恢复的、或者一点没用过的，没给恢复时间就不写；按时间算的用过了却没给，照实写没给
    if (r != null && out.tone !== 'unknown') { out.soon = soon(r, now); out.passed = r <= now; }
    out.reset = out.tone === 'unknown' || out.left === 1 ? '' : r != null ? when(r, now) : out.left === 1 || (w.unit !== 'percent' && rp == null) ? '' : '没给恢复时间';
    out.noReset = !!out.reset && r == null;   // 用过了却没给恢复时间：这一行不写，悬停里照实写（只认这个标记，不认字）
    // 过了恢复时间：上次记的数已经不是现在的数，多半已经恢复，不写那个数、不画条、不算紧（「每月 剩 4%」旁边又写「应该已经恢复了」）。
    // 满格的（一点没用过）照旧写剩 100%，不说恢复（满的还说恢复会让人疑惑）。recovered 是标记，别处只认它，不认字
    if (out.passed && out.left !== 1) { out.left = null; out.text = '过了恢复时间，应该已经恢复了'; out.tone = 'ok'; out.reset = ''; out.noReset = false; out.recovered = true; }
    return out;
  }

  // 整份输出 → 每家一项，最紧的排最前，读不到的排最后
  function view(data, now) {
    var list = ((data && data.accounts) || []).map(function (a) {
      var ws = (a.windows || []), slots = ws.map(function (w, i) { return slot(w, i, ws.length, now); });
      // 有数就画；不是这次刚查到的（插件说 stale，或者读的是存下的记录）就写清是多久以前的
      var known = a.status !== 'unknown' && slots.some(function (s) { return s.left != null || s.tone !== 'unknown'; });
      var old = a.status !== 'known' || (a.source != null && a.source !== 'readonly_api');   // 只有这次联网只读查到的才算新的；快照、缓存都算存下的记录
      var seen = a.observed_at && num(a.observed_at.unix);
      var least = slots.reduce(function (m, s) { return s.left != null && (m == null || s.left < m) ? s.left : m; }, null);
      // 最紧的一格放大写，其余的一行小字带过
      var main = null; slots.forEach(function (s) { if (s.tone !== 'unknown' && (!main || (s.left != null && (main.left == null || s.left < main.left)))) main = s; });
      var hot = slots.filter(function (s) { return !s.passed && RANK[s.tone] > 0; }).sort(function (x, y) { return RANK[y.tone] - RANK[x.tone] || (x.left == null ? 2 : x.left) - (y.left == null ? 2 : y.left); })[0];
      if (hot) main = hot;
      // later：插件说还没有记录、等它干过活就有（appears_after，Claude、Codex 都只在干活时顺带记额度），页面说什么时候会有，不写读不到
      return {provider: a.provider, models: a.models || [], name: NAMES[a.provider] || a.provider, known: known, later: !known && a.appears_after === 'work', slots: known ? slots : [],
        main: known ? main : null, rest: known ? slots.filter(function (s) { return s !== main; }) : [],
        old: known && old, seen: known && seen != null ? (old ? '上次记录，' + ago(seen, now, true) : ago(seen, now)) : known && old ? '上次记录，时间不详' : '',
        // 整家的颜色看最紧的一格；恢复时间已经过了的旧记录不算紧（多半已经恢复，只是没再查）
        least: least, tone: !known ? 'unknown' : slots.reduce(function (t, s) { return s.passed || s.tone === 'unknown' || RANK[s.tone] <= RANK[t] ? t : s.tone; }, 'ok')};
    });
    list.sort(function (a, b) { return (a.known ? 0 : 1) - (b.known ? 0 : 1) || (a.least == null ? 2 : a.least) - (b.least == null ? 2 : b.least); });
    return list;
  }

  // 某位成员吃哪几家的额度：先看插件有没有把这个模型列在某家下面；没有就按模型名的前缀（minimax/…、kimi-code/…）、和程序同名的家猜；
  // 再没有就找名字是「程序名-…」的家（kimi → kimi-code）。这一族里只有一家读得到数就是它；
  // 几家都读得到，分不出这台电脑登的是哪份，都算用到的，宁可多列在上面也不藏进「不提醒」。
  // 核心和插件都没直接给「这位成员吃哪家的额度」，这是猜的，列为要核心或插件给的。
  function accountsFor(seat, accounts) {
    if (!seat || !accounts) return [];
    var model = String(seat.model || ''), base = String(seat.base || ''), prefix = model.indexOf('/') > 0 ? model.split('/')[0] : '';
    var hit = accounts.filter(function (a) { return a.models.indexOf(model) >= 0; })[0];
    if (hit) return [hit];
    var keys = [prefix, base].filter(Boolean);
    for (var i = 0; i < keys.length; i++) for (var j = 0; j < accounts.length; j++) if (accounts[j].provider === keys[i]) return [accounts[j]];
    // 这一族都算：有一家读不到不等于没在用，不能只留读得到的那家
    return base ? accounts.filter(function (a) { return String(a.provider).indexOf(base + '-') === 0; }) : [];
  }
  function accountFor(seat, accounts) { return accountsFor(seat, accounts)[0] || null; }

  // 这位用户项目里用到的家：默认项目和最近项目里每位成员对得上的那几家；对不上哪家、程序又在 OWN 里的，记那个程序（页面另列一张读不到的）
  function usedBy(list, seats) {
    var hit = {};
    (seats || []).forEach(function (s) {
      var group = accountsFor(s, list), base = String((s && s.base) || '');
      group.forEach(function (a) { hit[a.provider] = true; });
      if (!group.length && Object.prototype.hasOwnProperty.call(OWN, base)) hit[base] = true;
    });
    return hit;
  }
  // 要提醒的：只算项目里用到、读得到、快用完的
  function tight(list, used) { return list.filter(function (a) { return a.known && used[a.provider] && RANK[a.tone] > 0; }); }
  // 入口上的提醒：一位成员对得上好几家（分不出这台电脑登的是哪份）时，只有那几家都读得到、都快用完才算；读不到的那家可能正是在用的，不拿另一家吓人
  function sureTight(list, seats) {
    var hit = {};
    (seats || []).forEach(function (s) {
      var group = accountsFor(s, list);
      if (group.length && group.every(function (a) { return a.known && RANK[a.tone] > 0; })) group.forEach(function (a) { hit[a.provider] = a; });
    });
    return list.filter(function (a) { return hit[a.provider]; });
  }
  // 算用到的几家用哪份成员：现在打开的这个项目按它现在的成员（刚换的模型马上算），别的项目和新项目按打开软件时采的那份
  // 正开着的项目用它现在的成员（刚换的模型、刚加的一位马上算）；来过又走了的临时帮手（helper）不在现在的成员里，照样留着（听写帮手走了，额度页不列 Antigravity）
  function seatsNow(collected, folder, current) {
    return (collected || []).filter(function (s) { return !folder || s.folder !== folder || s.helper === true; }).concat(current || []);
  }

  function el(doc, tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  var LABEL = {out: '用完了', red: '快用完', warn: '不多了'};   // 黄和红的字也不一样，不只靠颜色分

  // 一格：名字｜条（剩下的占全长多少，0 到 100% 同一把尺）｜剩多少｜快用完的标记｜什么时候恢复
  function meter(doc, s, alert) {
    var tone = alert ? s.tone : 'plain', r = el(doc, 'div', 'um-win ' + tone);
    r.append(el(doc, 'span', 'um-span', s.name));
    var cell = el(doc, 'span', 'um-cell');
    if (s.recovered) cell.append(el(doc, 'span', 'um-note', s.text));   // 这句写在条的位置，数字那格空着：没有现在的数
    else if (s.left != null) {
      var b = el(doc, 'span', 'um-bar'), f = el(doc, 'span', 'um-fill');
      f.style.width = (s.left > 0 ? Math.max(1.5, s.left * 100) : 0) + '%'; b.append(f);
      b.setAttribute && (b.setAttribute('role', 'meter'), b.setAttribute('aria-valuemin', '0'), b.setAttribute('aria-valuemax', '100'), b.setAttribute('aria-valuenow', String(Math.round(s.left * 100))), b.setAttribute('aria-label', s.name + s.text));
      cell.append(b);
    } else if (s.tone !== 'unknown') cell.append(el(doc, 'span', 'um-note', '只知道剩多少，不知道总共多少'));
    r.append(cell, el(doc, 'span', 'um-left', s.recovered ? '' : s.text));
    var mark = el(doc, 'span', 'um-mark');
    if (alert && LABEL[s.tone] && !s.passed) { mark.className += ' ' + s.tone; mark.append(el(doc, 'span', 'um-ic', s.tone === 'out' ? '■' : '▲'), el(doc, 'span', '', LABEL[s.tone])); }
    r.append(mark, el(doc, 'span', 'um-reset', s.noReset ? '' : s.reset));   // 满格（剩 100%）没有要恢复的；过了恢复时间的那句已经写在条的位置，这里不再写
    r.title = s.name + (s.recovered ? '：' : '') + s.text + (s.left != null ? '，已用 ' + Math.round((1 - s.left) * 100) + '%' : '') + (s.reset ? '，' + s.reset : '');   // s.reset 为空（满格、过了恢复时间）时什么都不加
    return r;
  }
  function block(doc, a, alert) {
    var b = el(doc, 'div', 'um-acct'), hd = el(doc, 'div', 'um-hd');
    hd.append(el(doc, 'b', 'um-name', a.name));
    if (a.old) hd.append(el(doc, 'span', 'um-old', a.seen));
    b.append(hd);
    if (!a.known) {   // 只占名字那一行，不留空的一格；知道为什么读不到、去哪里看的，下面写一句
      if (a.later) { b.append(el(doc, 'div', 'um-note um-why', '还没有数，成员用它干过一次活以后就有了。')); return b; }   // 新用户第一次打开原来只看到「读不到」
      // 「读不到」像出错。软件本来就查不到的那几家（OWN）写「查不到额度」，下面说为什么、去哪看
      hd.append(el(doc, 'span', 'um-left none', a.own ? '查不到额度' : '读不到'));
      if (a.own) b.append(el(doc, 'div', 'um-note um-why', a.name + ' 不给别的软件看它的额度，要看还剩多少，请在 ' + a.name + ' 里看。'));
      return b;
    }
    a.slots.filter(function (s) { return s.tone !== 'unknown'; }).forEach(function (s) { b.append(meter(doc, s, alert)); });
    return b;
  }

  // 整页：上面一行查于几点和「重新查」；项目里用到的几家（快用完的标黄标红）；电脑上还读得到的其他几家（只列着，不提醒）。
  // 第一次查的时候「正在查…」只写在按钮上，左上角空着，不一行写两遍
  function page(doc, list, opt) {
    var box = el(doc, 'div', 'um-page'), top = el(doc, 'div', 'um-top');
    top.append(el(doc, 'span', 'um-at', opt.busy && !opt.checked && !opt.refresh ? '正在查…' : opt.checked || ''));
    if (opt.refresh) { var again = el(doc, 'button', 'um-again', opt.busy ? '正在查…' : '重新查'); again.type = 'button'; again.disabled = !!opt.busy; again.onclick = function () { opt.refresh(); }; top.append(again); }
    box.append(top);
    if (opt.error && !list.length) { box.append(el(doc, 'p', 'um-empty', '这次查额度出错了，点「重新查」再试。')); return box; }
    var used = opt.used || {}, mine = list.filter(function (a) { return used[a.provider]; }), others = list.filter(function (a) { return !used[a.provider] && a.known; });
    // 成员在用、插件没列的 OWN 里的程序：排在读得到的几家后面，各占一张读不到的
    Object.keys(used).forEach(function (k) {
      if (used[k] && Object.prototype.hasOwnProperty.call(OWN, k) && !list.some(function (a) { return a.provider === k; }))
        mine.push({provider: k, name: OWN[k], models: [], known: false, own: true, slots: [], main: null, rest: [], old: false, seen: '', least: null, tone: 'unknown'});
    });
    if (!mine.length && !others.length) {
      if (!opt.busy) box.append(el(doc, 'p', 'um-empty', '还没有读到任何一家的额度。'));   // 插件总把它会查的几家都列出来，分不清没配和读不到，所以不写「查了几家」
      return box;
    }
    var s1 = el(doc, 'section', 'um-sec');
    s1.append(el(doc, 'h2', 'um-sh', '你的项目在用的'));
    if (mine.length) mine.forEach(function (a) { s1.append(block(doc, a, true)); });
    else s1.append(el(doc, 'p', 'um-empty', '你的项目在用的模型，这里都查不到额度。'));
    box.append(s1);
    if (others.length) {
      var s2 = el(doc, 'section', 'um-sec others');
      s2.append(el(doc, 'h2', 'um-sh', '其他几家（快用完时不提醒）'));
      others.forEach(function (a) { s2.append(block(doc, a, false)); });
      box.append(s2);
    }
    return box;
  }

  var api = {view: view, slot: slot, accountFor: accountFor, accountsFor: accountsFor, usedBy: usedBy, tight: tight, sureTight: sureTight, seatsNow: seatsNow, page: page, name: function (p) { return NAMES[p] || p; }};
  root.CreatorUsage = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
