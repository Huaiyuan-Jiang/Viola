// 新界面的「检查更新」「额度」，和深浅色、界面大小的读法（新界面里也要有热更新按钮、看得到额度；设置本身是旧界面那一页，见 lite/settings-host.js）。
// 这里只把后台回的数据整理成要画的样子、拼成 HTML，不调接口、不存东西；接口和存储都是旧界面现有的那一套，接线在 lite.js。
// 浏览器里是 window.LiteMore，Node 里 require（tests/lite-more.test.cjs 守着）。
// 字一律用调用方给的 t(键, 变量) 取（键在 界面文字.js），这里不写给人看的字；后台、更新源、额度插件、项目记录回来的一切都当不可信，进 HTML 前全部转义。
(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make(); else root.LiteMore = make();
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); }
  function num(v) { return typeof v === 'number' && isFinite(v) ? v : null; }

  // 报错里能直接给人看的那一句：有汉字、不像程序报错（英文报错名、Traceback、本机路径）、不太长。不像的回空串，调用的地方换一句普通话。
  // 和旧界面设置页（ui/settings.js 的 reason）同一把尺
  var PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\/|https?:|<|>/;
  function reason(e) {
    var s = String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0].trim();
    return s && /[一-鿿]/.test(s) && !PROGRAM.test(s) && Array.from(s).length <= 80 ? s : '';
  }

  // ── 更新（creator.update 的 status，见 shell/update/updater.cjs）──
  // 后台查、后台下，下一次打开小薇时换上。新界面点「检查更新」只是让后台去查，不弹窗、不重启、不打断；
  // 结果安静地写在按钮上（全句在悬停提示和设置那一行里）
  // 按钮现在是哪个样子：checking 在查、downloading 在下、ready 下好了等下次打开、idle 平时
  function updateLook(s, busy) {
    var st = s && typeof s === 'object' ? String(s.state || '') : '';
    if (st === 'downloading') return {code: 'downloading', busy: true, done: num(s.done) || 0, total: num(s.total) || 0};
    if (busy || st === 'checking') return {code: 'checking', busy: true};
    if (st === 'ready') return {code: 'ready', busy: false, version: Array.from(String(s.version2 || '')).slice(0, 20).join('')};
    return {code: 'idle', busy: false};
  }
  var BAD = /^(offline|bad-package|disk|no-permission|needs-full|broken-files|apply-failed|rolled-back)$/;
  // 刚查完那一下的结果，按钮上留几秒：latest 已经最新、bad 没查成（出错或后台报了问题）、none 这一版没有更新地址
  function updateFlash(s, err) {
    if (err) return 'bad';
    var st = s && typeof s === 'object' ? String(s.state || '') : '';
    return st === 'latest' ? 'latest' : st === 'no-source' ? 'none' : BAD.test(st) || (st && !/^(ready|downloading|checking|updated|unchecked|off-unchecked|rolled-back-manual)$/.test(st)) ? 'bad' : '';
  }
  function updateButton(look, flash, t) {
    if (look.code === 'downloading') return t('upd.downloading', {done: look.done, total: look.total});
    if (look.code === 'checking') return t('upd.checking');
    if (look.code === 'ready') return t('upd.readyBtn', {v: look.version});
    if (flash === 'latest') return t('upd.latestBtn');
    if (flash === 'bad') return t('upd.failedBtn');
    if (flash === 'none') return t('upd.noSourceBtn');
    return t('upd.check');
  }
  // 一整句人话（悬停提示、设置那一行）：u：{s 后台的状态, busy 在等检查, err 检查没做成时的报错}；say：状态 → 一句人话（和旧界面的 UpdateSettings.text 一样）
  function updateLine(u, t, say) {
    var s = u.s && typeof u.s === 'object' ? u.s : null, look = updateLook(s, u.busy);
    if (u.err) return reason(u.err) ? t('upd.failedWhy', {why: reason(u.err)}) : t('upd.failed');
    // 点了检查、后台还没报进度时，状态还是上一次的（比如「已经是最新版本」），这时照「正在检查」说
    return look.code === 'checking' ? say({state: 'checking'}) : s ? say(s) : t('upd.reading');
  }

  // ── 额度（creator.usage 的输出经 usage.js 的 CreatorUsage.view 整理）──
  // seats：这个项目每位成员用的程序和模型 [{seat, name, base, model}]（没有项目时是新项目默认的 Viola）；U：CreatorUsage；got：{data, err, busy}
  // 每一家一行：known 读到了数、later 还没有数（干过一次活就有）、unknown 这家查过但读不到、own 程序不给别的软件看额度、none 软件查不了这家的额度（按量付费、别家线路）
  var RANK = {out: 3, red: 2, warn: 1, ok: 0, unknown: -1};
  function quota(got, seats, now, U, label) {
    got = got || {};
    var list = got.data && U ? U.view(got.data, now) : [], rows = [], by = {};
    var state = got.data ? 'ready' : got.err ? 'error' : 'loading';
    if (got.data) (seats || []).forEach(function (s) {
      if (!s || !s.base) return;
      var who = String(s.name || s.seat || ''), group = U.accountsFor(s, list);
      if (!group.length) {
        var isOwn = !!U.usedBy(list, [s])[s.base], key = 'p:' + s.base;
        if (by[key]) { if (by[key].who.indexOf(who) < 0) by[key].who.push(who); return; }
        rows.push(by[key] = {kind: isOwn ? 'own' : 'none', name: label ? label(s) : String(s.base), who: [who], tone: 'unknown', slots: []});
        return;
      }
      group.forEach(function (a) {
        var key = 'a:' + a.provider;
        if (by[key]) { if (by[key].who.indexOf(who) < 0) by[key].who.push(who); return; }
        var slots = a.known ? [a.main].concat(a.rest).filter(function (x) { return x && x.tone !== 'unknown'; }) : [];
        rows.push(by[key] = {kind: a.known ? 'known' : a.later ? 'later' : 'unknown', name: a.name, who: [who], tone: a.known ? a.tone : 'unknown', main: a.known ? a.main : null, slots: slots, seen: a.old ? a.seen : ''});
      });
    });
    // 最紧的一家放最前面，标题栏上那个小标说的就是它；读不到的排后面
    rows.sort(function (x, y) { return (x.kind === 'known' ? 0 : 1) - (y.kind === 'known' ? 0 : 1) || RANK[y.tone] - RANK[x.tone] || (x.main && x.main.left != null ? x.main.left : 2) - (y.main && y.main.left != null ? y.main.left : 2); });
    var top = rows[0] && rows[0].kind === 'known' && rows[0].main ? rows[0] : null;
    return {state: state, rows: rows, top: top, stale: !!(got.data && got.err)};
  }
  // 标题栏小标：{text, tone}；hidden：一位成员都没有（还没选 AI）
  function quotaPill(q, t) {
    if (q.state === 'loading') return {text: t('quota.pillLoading'), tone: 'unknown'};
    if (q.state === 'error') return {text: t('quota.pillError'), tone: 'unknown'};
    if (!q.rows.length) return {text: '', tone: 'unknown', hidden: true};
    if (q.top) return {text: q.top.main.recovered ? t('quota.pillOk') : t('quota.pill', {left: q.top.main.text}), tone: q.top.main.recovered ? 'ok' : q.top.tone};
    var r = q.rows[0];
    return {text: r.kind === 'later' ? t('quota.pillLater') : t('quota.pillNone'), tone: 'unknown'};
  }
  function slotHTML(s) {
    var w = s.left != null ? Math.max(0, Math.min(100, Math.round(s.left * 100))) : null;
    return '<div class="lm-win ' + esc(s.tone) + '"><span class="lm-wn">' + esc(s.name) + '</span>' +
      (w != null ? '<span class="lm-bar"><i style="width:' + w + '%"></i></span>' : '<span class="lm-bar none"></span>') +
      '<span class="lm-left">' + esc(s.text) + '</span>' + (s.reset && !s.noReset ? '<span class="lm-reset">' + esc(s.reset) + '</span>' : '') + '</div>';
  }
  // at：上次查完的时间（已经排好的「14:20」），busy：在查
  function quotaPop(q, t, at, busy) {
    var top = '<div class="lm-hd"><b>' + esc(t('quota.title')) + '</b><span>' + esc(busy ? t('quota.checking') : at ? t('quota.at', {time: at}) : '') + '</span>' +
      '<button class="btn quiet sm" data-act="quotaagain"' + (busy ? ' disabled' : '') + '>' + esc(t('quota.again')) + '</button></div>';
    if (q.state === 'loading') return top + '<p class="lm-say">' + esc(t('quota.loading')) + '</p>';
    if (q.state === 'error') return top + '<p class="lm-say bad" data-quota-state="error">' + esc(t('quota.error')) + '</p>';
    if (!q.rows.length) return top + '<p class="lm-say" data-quota-state="empty">' + esc(t('quota.noAi')) + '</p>';
    return top + (q.stale ? '<p class="lm-say bad">' + esc(t('quota.stale')) + '</p>' : '') + q.rows.map(function (r) {
      var head = '<div class="lm-qh"><b>' + esc(r.name) + '</b><span>' + esc(t('quota.who', {names: r.who.join('、')})) + '</span>' + (r.seen ? '<span>' + esc(r.seen) + '</span>' : '') + '</div>';
      var body = r.kind === 'known' ? r.slots.map(slotHTML).join('')
        : '<p class="lm-say">' + esc(r.kind === 'later' ? t('quota.later') : r.kind === 'unknown' ? t('quota.unknown') : r.kind === 'own' ? t('quota.own', {name: r.name}) : t('quota.none', {name: r.name})) + '</p>';
      return '<div class="lm-acct" data-kind="' + esc(r.kind) + '">' + head + body + '</div>';
    }).join('');
  }

  // ── 深浅色、界面大小、对话宽度、时间格式：和旧界面同一份存储（设置那一页改，新界面照着读）──
  var SIZES = ['90', '100', '110', '125'];
  // creator-view：界面大小、对话宽度、时间格式（旧界面 ui/settings.js 的 readView 存的那一份）
  function readView(store) {
    var v = null; try { v = JSON.parse(store && store.getItem('creator-view') || 'null'); } catch (e) { v = null; }
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  }
  function sizeOf(store) { var v = readView(store); return SIZES.indexOf(String(v.size)) >= 0 ? String(v.size) : '100'; }
  function themePref(store) { var v = null; try { v = store && store.getItem('creator-theme'); } catch (e) { v = null; } return v === 'light' || v === 'dark' ? v : 'system'; }

  return {esc: esc, reason: reason, updateLook: updateLook, updateFlash: updateFlash, updateButton: updateButton, updateLine: updateLine, quota: quota, quotaPill: quotaPill, quotaPop: quotaPop,
    SIZES: SIZES, readView: readView, sizeOf: sizeOf, themePref: themePref};
});
