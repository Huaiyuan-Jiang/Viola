// 新界面「选哪个 AI」的清单整理：把 creator.onboard('scan', {all:true}) 回的 providers 整理成页面直接能画的一排。
// 浏览器里是 window.LiteAiList，Node 里 require。纯函数，tests/lite-ai-list.test.cjs 守着。
// 每一项：{id, title, group, state, ready, action, program, featured}
//   group：harness 电脑上装好、自己配好了账号或 Key 的程序（OpenCode、DeepSeek Harness、会说 ACP 的程序；页面排最前）、
//          program 本机装的程序（Claude、Codex、AGY…，登录了就能用）、key 填 Key 或在它的程序里登录就能用（DeepSeek、MiniMax…）、
//          custom「其他」（自己填接口地址和 Key，OpenCode 跑）、other 别的
//   own（harness 组）：{model 点头时问的那个模型, models 它配好的模型个数, agreed}；routes（custom）：存好的那几条 {id, name, model, host, usable, why}
//   state：ready 现在就能用；acp-confirm 会说 ACP 的程序认出来了、还没在完整界面确认它的启动命令；missing 没找到这个程序；broken 找到了却起不来；signed-out 装了没登录；api-key 装了但用的是 API Key；unseen 用户选了不让看；need-install 要另装一个程序；need-key 要填 Key；need-own-key 程序里配的有 Key、要点头；unknown 看不出
//   ways：key 组的每一种付费方式各一条（套餐 plan、按量 metered），各有 state、action、program、ready；页面按它画，不把套餐和 API 并成一个「填 Key」
//   action：用户下一步该做什么，对应 creator.onboard 的操作：custom 填「其他」那张表、classic 去完整界面、use 直接用、install 装程序、login 登录、key 填 Key、own-key 点头、look 让软件看一眼这个程序（scan 的 also）、none 没有办法
(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make(); else root.LiteAiList = make();
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  var FEATURED = ['claude', 'codex', 'agy', 'deepseek', 'minimax'];
  var LOCAL = ['claude', 'codex', 'agy', 'gemini'];

  // 后台白名单（onboard-ipc.cjs 的 INSTALLABLE、LOGIN）：不在里面的程序点「装」「登录」一定报错，所以只给「去官网」
  var INSTALLABLE = ['opencode', 'codebuddy', 'dsh', 'mcode'];
  var LOGIN = ['mcode'];
  function has(list, id) { return list.indexOf(id) >= 0; }
  function eff(b, p) { return b && b.login || p.login; }

  // 同一家的每一种付费方式（套餐 plan、按量 API metered）各算一条路，各有自己的状态和下一步，不合并成「填 Key 按量」。
  // 数据来自 presets/onboard.json 经 scan 回来的 billing：[{kind, name, login?, program, ready, keyed, ownKey?, problem?}]
  function wayOf(p, b, only) {
    var prog = b.program || null, pid = prog && prog.id || p.id, login = b.login || p.login;
    var ready = b.ready === true || (b.ready === undefined && only && p.ready === true);
    var w = {kind: b.kind, name: b.name || (b.kind === 'plan' ? '套餐' : '按量付费'), login: login, program: prog, ready: ready, keyed: b.keyed === true, state: 'unknown', action: 'none'};
    if (b.problem) w.problem = b.problem;
    if (ready) { w.state = 'ready'; w.action = 'use'; }
    else if (b.ownKey) { w.state = 'need-own-key'; w.action = 'own-key'; }
    else if (prog && prog.installed === false) { w.state = 'need-install'; w.action = has(INSTALLABLE, pid) ? 'install' : 'open'; }
    else if (login === 'app') { w.state = 'signed-out'; w.action = has(LOGIN, pid) ? 'login' : 'open'; }
    else { w.state = 'need-key'; w.action = 'key'; }
    return w;
  }

  function describe(p) {
    if (p.id.indexOf('own-') === 0 || p.login === 'acp') return harness(p);
    if (p.id === 'custom') return custom(p);
    var bills = Array.isArray(p.billing) ? p.billing.filter(function (b) { return b && typeof b === 'object'; }) : [];
    var group = has(LOCAL, p.id) || p.look ? 'program' : bills.length ? 'key' : 'other';
    var prog = p.program || null;
    var item = {id: p.id, title: p.title || p.id, group: group, ready: p.ready === true, program: prog, billing: bills, state: 'unknown', action: 'none', ways: [], featured: has(FEATURED, p.id)};
    if (group === 'program') {
      if (item.ready) { item.state = 'ready'; item.action = 'use'; return item; }
      // Claude、Codex、AGY 软件不会替用户装、也不开它们的登录窗口：没找到去官网，装了没登录让用户在它自己的程序里登录、回来点「看一眼」
      var look = p.look;
      // diag：软件找的是哪个程序、在哪找过、结果、认出来的同一家桌面软件（onboard_host.diag）；页面「为什么没认出来？」照它画
      if (p.diag && typeof p.diag === 'object') item.diag = p.diag;
      if (look === 'missing') { item.state = 'missing'; item.action = 'open'; }
      else if (look === 'broken') { item.state = 'broken'; item.action = 'open'; }
      else if (look === 'signed-out') { item.state = 'signed-out'; item.action = 'look'; }
      else if (look === 'api-key') { item.state = 'api-key'; item.action = 'look'; }
      else if (look === 'unseen') { item.state = 'unseen'; item.action = 'look'; }
      else { item.state = 'unknown'; item.action = 'look'; }
      return item;
    }
    if (group === 'key') {
      item.ways = bills.map(function (b) { return wayOf(p, b, bills.length === 1); });
      item.ready = item.ways.some(function (w) { return w.ready; }) || (item.ready && !item.ways.length);
      // 整家的状态取第一条能用的路，没有就取第一条路（给只看一眼的地方用；页面画的是每一条路）
      var lead = item.ways.filter(function (w) { return w.ready; })[0] || item.ways[0];
      if (lead) { item.state = lead.state; item.action = lead.action; item.billingKind = lead.kind; }
      return item;
    }
    // 会说 ACP 的程序（接入单）：用之前要用户看一眼启动命令并同意，这一步在旧界面的引导里做
    item.ready = p.ready === true;
    if (item.ready) { item.state = 'ready'; item.action = 'use'; return item; }
    item.state = 'need-key'; item.action = 'none'; item.note = 'acp';
    return item;
  }

  // 装好、自己配好了的程序（排最前那一组）：点过头才算能用；没点头的问一次；会说 ACP 的程序还没确认启动命令的照实说接不上
  function harness(p) {
    var item = {id: p.id, title: p.title || p.id, group: 'harness', ready: p.ready === true, program: p.program || null, billing: [], state: 'unknown', action: 'none', ways: [], featured: false};
    if (p.login === 'acp') item.note = 'acp';
    if (p.own && typeof p.own === 'object') item.own = {model: p.own.model || '', models: p.own.models || 0, agreed: p.own.agreed === true};
    if (item.ready) { item.state = 'ready'; item.action = 'use'; }
    else if (item.note === 'acp') { item.state = 'acp-confirm'; item.action = 'classic'; }
    else if (item.own && item.own.model) { item.state = 'need-own-key'; item.action = 'own-key'; }
    return item;
  }
  // 「其他」：存好的那几条里有一条能用就算能用；页面总是给那张表，能用的那几条各有一个「用它」
  function custom(p) {
    var routes = Array.isArray(p.routes) ? p.routes.filter(function (r) { return r && typeof r.id === 'string'; }) : [];
    var ready = routes.some(function (r) { return r.usable === true; });
    return {id: 'custom', title: p.title || 'custom', group: 'custom', ready: ready, program: p.program || null, billing: [], routes: routes,
      state: ready ? 'ready' : 'need-key', action: 'custom', ways: [], featured: false};
  }

  // 顺序：先 Claude、Codex、AGY、DeepSeek、MiniMax，其余按原来的顺序；能直接用的不提前，用户一眼看全
  function list(scan, current) {
    var rows = scan && Array.isArray(scan.providers) ? scan.providers : [];
    var items = rows.filter(function (p) { return p && typeof p.id === 'string'; }).map(describe);
    items.sort(function (a, b) {
      var x = FEATURED.indexOf(a.id), y = FEATURED.indexOf(b.id);
      if (x < 0) x = 99; if (y < 0) y = 99;
      return x - y;
    });
    // 缺的那几家（核心的清单里没有 DeepSeek、MiniMax 时）不凭空造，只在 missingFeatured 里说出来，设计的人可以提示
    var have = {}; items.forEach(function (i) { have[i.id] = true; });
    return {
      online: scan ? scan.online : null,
      items: items,
      usable: items.filter(function (i) { return i.ready; }),
      missingFeatured: FEATURED.filter(function (id) { return !have[id]; }),
      current: current || null,
      saved: !!(scan && scan.saved)   // 软件里存过他的东西，哪怕认不准接的是哪家：不说「还没接上 AI」
    };
  }
  // 确认电脑上一个可用的 AI 程序都没装：已装未登录、登录状态未查清、自有配置或已有可用一律返回 false
  function noAi(data, seatBase) {
    if (!data || !Array.isArray(data.items) || !data.items.length) return false;
    if (data.saved || Array.isArray(data.usable) && data.usable.length) return false;
    return data.items.every(function (it) {
      if (!it || it.ready) return false;
      if (it.group === 'program') return it.state === 'missing' || it.state === 'unseen' && !(seatBase && seatBase !== 'opencode');   // unseen：用户没点头让看，也没在用；这个项目自己定了用哪家的不拦
      if (it.group === 'key') return Array.isArray(it.ways) && it.ways.length > 0 && it.ways.every(function (w) { return w && !w.ready && w.state === 'need-install' && w.program && w.program.installed === false; });
      if (it.group === 'custom') return !!(it.program && it.program.installed === false) && !(Array.isArray(it.routes) && it.routes.some(function (r) { return r && r.usable; }));
      return false;
    });
  }
  return {FEATURED: FEATURED, describe: describe, list: list, noAi: noAi};
});
