// 模型样张（默认关；renderer.js 里 creatorPage.modelPreview 打开）：每位 AI 用的是哪个模型、怎么换、新项目用哪一组。
// 模型清单现在只有清点文件（清点.json，由环境变量指过来）；核心和插件都还没有列模型的接口。
// 三种状态只看真凭据：试过能用＝清点里软件真跑通过；暂时用不了＝那家额度这次查到剩不到 1%（和额度样张同一条线）；其余都是没试过。
// 要另外花钱的（Claude API，按用量从 API 余额扣，不走订阅）默认收起，选的时候再确认一次；加速档默认不列、不选，选它和选别的一样，旁边一行写代价。
// 所有字用 textContent 写，不拼 HTML。
(function (root) {
  'use strict';
  var PAID = {'anthropic-api': '这条走 Claude API，每用一次都从 API 余额里扣钱，不走你的 Claude 订阅。'};
  // 收起那一行地方小，写短的；确认时写全的
  var PAID_SHORT = {'anthropic-api': '每用一次从 API 余额里扣钱，不走你的 Claude 订阅'};
  // 加速档「通常更费额度」只写核实过的：Kimi Code 官方说高速版额度消耗约 2 到 3 倍。别家没核实就只写「更快」。
  var FAST_COSTS_MORE = {'kimi-code': 1};
  // 加速档：底座自己标了 fast，或者标识、名字里带 Highspeed。清点（model/name）和后台底座清单（id/title）两种写法都认
  function fastOf(m) { return Boolean(m && m.fast) || /highspeed/i.test(String((m && (m.id || m.model)) || '') + ' ' + String((m && (m.title || m.name)) || '')); }
  // 线路名（清点里的 pool）或底座名（后台清单里的 name）都能查：Kimi 两种叫法都算核实过更费额度。
  // 经别的底座转接的 Kimi（比如 dsh 下的 kimi-code/…-highspeed）按模型标识认；只查自己的键，不认 constructor 这类原型上的名字
  function fastNoteOf(poolOrBase, modelId) {
    return (Object.prototype.hasOwnProperty.call(FAST_COSTS_MORE, poolOrBase) || poolOrBase === 'kimi' || /^kimi(?:-code)?\//i.test(String(modelId || ''))) ? '更快，通常更费额度' : '更快';
  }
  function key(base, model) { return String(base || '') + '|' + String(model || ''); }
  // 免费模型：只认底座在模型名后面写的 [免费]，不再看编号是不是 -free 结尾。
  // 不写死哪一家；名字里的 [免费] 收成一颗徽章，不再当名字的一部分。
  var FREE_TAG = /\s*\[免费\]\s*$/;
  function freeOf(name) { return FREE_TAG.test(String(name || '')); }
  function freeName(name) { return String(name || '').replace(FREE_TAG, ''); }
  // 一句话剪短（岗位预设抽屉里岗位说明用）
  function clip(text, n) { var t = String(text || '').replace(/\s+/g, ' ').trim(); return n && t.length > n ? t.slice(0, n) + '…' : t; }
  // 同一家里免费的那个排最前（别处不动）：名单是按家分好段的，段里稳定的把免费挪到前面
  function freeFirst(list) {
    var out = [], run = [];
    // 只把试过能用、不扣钱的（freeVerified）挪到前面；名字写着免费、没试过的不算
    var flush = function () { run.sort(function (a, b) { return (b.free && b.freeVerified ? 1 : 0) - (a.free && a.freeVerified ? 1 : 0); }); out.push.apply(out, run); run = []; };
    (list || []).forEach(function (e) { if (run.length && run[run.length - 1].group !== e.group) flush(); run.push(e); });
    flush();
    return out;
  }

  // 清点的每一条 + 这次查到的额度 → 给人看的一条
  function catalog(inv, usage, nameOf) {
    var accounts = {}; (usage || []).forEach(function (a) { accounts[a.provider] = a; });
    return ((inv && inv.models) || []).map(function (m) {
      var a = accounts[m.quota_provider || m.pool], out = a && a.known && a.main && a.main.tone === 'out';
      var tried = !!(m.software_run && m.software_run.value === true);
      return {key: key(m.base, m.model), name: m.name, base: m.base, model: m.model, pool: m.pool, group: nameOf ? nameOf(m.pool) : m.pool,
        state: out ? 'out' : tried ? 'ok' : 'idle', why: out ? (a.main.generic ? '' : a.main.name) + '额度用完了' + (a.main.reset ? '，' + a.main.reset : '') : '',
        paid: PAID[m.pool] || '', paidShort: PAID_SHORT[m.pool] || PAID[m.pool] || '', fast: fastOf(m), fastNote: fastOf(m) ? fastNoteOf(m.pool, m.model) : '',
        free: freeOf(m.name), freeVerified: freeOf(m.name) || m.verified_free === true};   // 带 [免费] 就是试过的
    });
  }
  var WORD = {ok: '试过能用', idle: '没试过', out: '暂时用不了'};
  // 「这台电脑上用不了」那一组几家原因不一样时收起来的一句（照原样用，不改字）
  var OUT_MANY = '有 {n} 家服务暂时用不了，展开可查看各自原因。';
  // 列表按来源分组写明、「免费」要有依据
  // bundled：程序自带的模型（OpenCode 那一串）。试过能用、不扣钱的才写「试过能用、不要钱」，没试过的只写是哪个程序自带的
  // srcKey、srcProgram、srcFree、freeUntried、opencodeNote、bundledUntried 原样给用户看
  var SRC = {key: function (name) { return "你自己填的 {name} API Key".replace('{name}', name); }, program: function (name) { return "这台电脑已安装并已登录的程序 {name}".replace('{name}', name); },
    bundled: function () { return "已实测能用、确认不收费、不用填 Key"; },
    // 程序自带、没试通过的那一组：说是哪个程序自带的，程序是软件替你装的还是你自己装的（接入那边的 installed_by）。
    bundledUntried: function (name, by) { return ("{name} 自带、还没试通的模型" + (by === 'software' ? "（{name} 是软件替你装的）" : by === 'user' ? "（{name} 是你自己装的）" : '')).split('{name}').join(name); }};
  // 后台说不用再登录（needs_login 为 false）时 OpenCode 那句说明换这一句。
  var OPENCODE_NOTE_NO_LOGIN = "这些是 OpenCode 程序自带的模型，和你填的其他服务商 API Key 无关。不用再登录，能不能用要试过才知道。";
  var FREE_UNTRIED = "能否用、是否收费都未核实", OPENCODE_NOTE = "这些是 OpenCode 程序自带的模型，和你填的其他服务商 API Key 无关，要不要登录、能不能用都要试过才知道。";
  function find(list, base, model) { var k = key(base, model); return list.filter(function (e) { return e.key === k; })[0] || null; }

  function el(doc, tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function button(doc, cls, text, fn) { var b = el(doc, 'button', cls, text); b.type = 'button'; if (fn) b.onclick = fn; return b; }

  // 打开某位 AI 时，名字下面一行：用的模型、状态、换一个
  function seatCard(doc, e, raw, opt) {
    var box = el(doc, 'div', 'mc');
    box.append(el(doc, 'span', 'mc-k', '用的模型'));
    var row = el(doc, 'div', 'mc-row');
    if (e) { row.append(el(doc, 'b', 'mc-name', e.name), el(doc, 'span', 'mc-chip ' + e.state, WORD[e.state])); if (e.why) box.title = e.why; }
    else row.append(el(doc, 'b', 'mc-name mc-wrap', raw ? '这个模型不在软件的清单里' : '读不到'));
    row.append(button(doc, 'mc-change', '换一个', function () { opt.pick && opt.pick(); }));
    box.append(row);
    return box;
  }

  // 选模型的面板：试过能用的摊开；没试过的按哪一家收成几行；暂时用不了的、要另外花钱的收在下面；加速档默认不列
  function picker(doc, list, opt) {
    var mask = el(doc, 'div', 'mp-mask'), sheet = el(doc, 'div', 'mp-sheet');
    mask.onclick = function (ev) { if (ev.target === mask && opt.close) opt.close(); };
    var hd = el(doc, 'div', 'mp-hd'); hd.append(el(doc, 'b', 'mp-title', opt.title || ('给' + opt.who + '换一个模型')), button(doc, 'mp-x', '×', function () { opt.close && opt.close(); }));
    sheet.append(hd);
    var pending = opt.confirm ? list.filter(function (e) { return e.key === opt.confirm; })[0] : null;
    if (pending) { sheet.append(confirmBox(doc, pending, opt)); mask.append(sheet); return mask; }
    var body = el(doc, 'div', 'mp-body');
    // 岗位预设抽屉（加一位时才有）：折着一行，点开列出标准岗位，点一条就按预设加人（模型挑免费的或第一个能用的）
    if (opt.presets && opt.presets.length) {
      var d = el(doc, 'details', 'mp-fold mp-roles'), sum = el(doc, 'summary', '');
      sum.append(el(doc, 'span', 'mp-gname', '常用成员'), el(doc, 'span', 'mp-count', opt.presets.length + ' 个'),
        el(doc, 'span', 'mp-why', '按要做的事加一位'));
      d.append(sum);
      opt.presets.forEach(function (role) {
        var r = button(doc, 'mp-row mp-role', ''); if (role.id != null) r.dataset.role = String(role.id);
        r.append(el(doc, 'b', 'mp-name', String(role.title || role.id || '')));
        if (role.about) r.append(el(doc, 'span', 'mp-role-about', clip(role.about, 46)));
        var hint = [];
        if (role.plugins && role.plugins.length) hint.push('带 ' + role.plugins.length + ' 个插件');
        if (role.rules_preview) hint.push('工种规矩已备好');
        if (hint.length) r.append(el(doc, 'span', 'mp-note', hint.join(' · ')));
        r.title = '把「' + (role.title || role.id) + '」加进这个项目：说明、规矩、插件都按预设配好，模型先用试过能用的';
        r.onclick = function () { return opt.presetPick && opt.presetPick(role); };
        d.append(r);
      });
      body.append(d);
    }
    // labels：分组的说法。清点文件那一套是「试过能用 / 没试过 / 暂时用不了」；软件后台的清单是「能用 / 看不出能不能用 / 用不了」（team-ui.js）
    var L = opt.labels || {ok: ['试过能用', '在这个软件里跑通过'], idle: '没试过', out: '暂时用不了'};
    // 加速档不混进下面几组：默认不列；点了「显示」单独摊开一组，每条标着加速档。免费的那家排最前（freeFirst）
    var shown = freeFirst(list.filter(function (e) { return !e.fast; })), fastRows = opt.showFast ? freeFirst(list.filter(function (e) { return e.fast; })) : [];
    var ok = shown.filter(function (e) { return e.state === 'ok' && !e.paid; }), idle = shown.filter(function (e) { return e.state === 'idle' && !e.paid; });
    var out = shown.filter(function (e) { return e.state === 'out' && !e.paid; }), paid = shown.filter(function (e) { return e.paid; });
    function row(e, withGroup) {
      var r = button(doc, 'mp-row' + (e.key === opt.current ? ' cur' : '') + (e.state === 'out' ? ' off' : '')); r.dataset.key = e.key;   // 模型标识：重画后按它把焦点摆回同一条
      r.append(el(doc, 'span', 'mp-name', freeName(e.name)));
      // 「免费」要有依据：只有真试过、能用且不扣钱（freeVerified）才标；名字写着免费、还没试过的另写一个小标签。老清单（没有 source 的）照旧
      if (e.free && e.freeVerified) r.append(el(doc, 'span', 'mp-free', '免费'));
      else if (e.free || e.source === 'bundled') r.append(el(doc, 'span', 'mp-note mp-free-untried', FREE_UNTRIED));   // 程序自带、没跑通过的：能否用、是否收费都未核实
      if (withGroup) r.append(el(doc, 'span', 'mp-group', e.group));
      if (e.fast) r.append(el(doc, 'span', 'mp-note mp-fast', e.fastNote));
      // 现在用的那条只描边，不再写字：点开这位时旁边已经写着它用的模型
      if (e.state === 'out') r.disabled = true; else r.onclick = function () { opt.choose && opt.choose(e.key); };
      return r;
    }
    function bySource(items) {
      if (!items.some(function (e) { return e.source; })) return items.map(function (e) { return row(e, true); });
      var order = {key: 0, program: 1, bundled: 2}, out = [], last = null;
      items.slice().sort(function (a, b) { return (order[a.source] || 0) - (order[b.source] || 0) || (a.owner < b.owner ? -1 : a.owner > b.owner ? 1 : 0); }).forEach(function (e) {
        var head = e.source === 'bundled' ? (e.free && e.freeVerified ? SRC.bundled() : SRC.bundledUntried(e.group, e.installedBy)) : (SRC[e.source] || SRC.program)(e.source === 'key' ? e.owner : e.group);
        if (head !== last) {
          out.push(el(doc, 'div', 'mp-src', head)); last = head;
          if (e.source === 'bundled' || /^opencode/i.test(String(e.base))) out.push(el(doc, 'div', 'mp-src-note', e.needsLogin === false ? OPENCODE_NOTE_NO_LOGIN : OPENCODE_NOTE));
        }
        out.push(row(e, e.source !== 'key'));
      });
      return out;
    }
    function section(title, note, rows) { var s = el(doc, 'div', 'mp-sec'); var h = el(doc, 'div', 'mp-sh'); h.append(el(doc, 'b', '', title)); if (note) h.append(el(doc, 'span', 'mp-note', note)); s.append(h); rows.forEach(function (r) { s.append(r); }); return s; }
    // 没试过、暂时用不了、要另外花钱：各收成一行，写有几个和为什么；点开才列，按哪一家排
    function fold(title, items, cls, kind) {
      var d = el(doc, 'details', 'mp-fold' + (cls ? ' ' + cls : '')), sum = el(doc, 'summary', '');
      var whys = [], seen = {}; items.forEach(function (e) { var w = e.why ? e.group + ' ' + e.why : e.paidShort || ''; if (w && !seen[w]) { seen[w] = 1; whys.push(w); } });
      sum.append(el(doc, 'span', 'mp-gname', title), el(doc, 'span', 'mp-count', items.length + ' 个'));
      if (kind === 'idle' && !opt.labels) sum.append(el(doc, 'span', 'mp-why', '已配置，还没在这个软件里用过'));
      // 原来超过两条原因一律写「N 家额度用完了」，可原因是「这台电脑上没装 Claude Code」这类也照样这么写。只有每一条都真是额度用完才这么说
      // 原因不一样就写「N 家用不了，点开看每一家为什么」，点开以后每一行下面写它自己的原因
      else if (whys.length) {
        var allQuota = items.every(function (e) { return /额度用完了/.test(e.why || ''); });
        sum.append(el(doc, 'span', 'mp-why', whys.length <= 2 ? whys.join('；') : allQuota ? whys.length + ' 家额度用完了' : OUT_MANY.replace('{n}', whys.length)));
      }
      d.append(sum);
      // 里面有程序自带、没试通的那一串（OpenCode）时，点开先说它们是哪个程序自带的、程序是谁装的、要不要登录
      var own = items.filter(function (e) { return e.source === 'bundled'; })[0];
      if (own) d.append(el(doc, 'div', 'mp-src', SRC.bundledUntried(own.group, own.installedBy)), el(doc, 'div', 'mp-src-note', own.needsLogin === false ? OPENCODE_NOTE_NO_LOGIN : OPENCODE_NOTE));
      items.slice().sort(function (x, y) { return x.group < y.group ? -1 : x.group > y.group ? 1 : 0; }).forEach(function (e) {
        d.append(row(e, true));
        if (kind === 'out' && e.why) d.append(el(doc, 'div', 'mp-row-why', e.why));
      });
      return d;
    }
    // 能用的那一组按来源分小组：你填的某某 Key、电脑上已有的程序、程序自带不用 Key 的
    if (ok.length) body.append(section(L.ok[0], L.ok[1], bySource(ok)));
    if (fastRows.length) body.append(section('加速档', '默认不用', fastRows.map(function (e) { return row(e, true); })));
    var rest = el(doc, 'div', 'mp-sec');
    if (idle.length) rest.append(fold(L.idle, idle, '', 'idle'));
    if (out.length) rest.append(fold(L.out, out, 'off', 'out'));
    if (paid.length) rest.append(fold('要另外花钱', paid, 'paid'));
    if (idle.length || out.length || paid.length) body.append(rest);
    var hidden = list.filter(function (e) { return e.fast; }).length;
    if (hidden && !opt.showFast) {
      var f = el(doc, 'div', 'mp-foot'); f.append(el(doc, 'span', '', '还有 ' + hidden + ' 个加速档，默认不用。'), button(doc, 'mp-link', '显示', function () { opt.fastOn && opt.fastOn(); }));
      body.append(f);
    }
    if (!list.length) body.append(el(doc, 'div', 'mp-note', opt.empty || '暂时读不到可选的模型。'));
    sheet.append(body); mask.append(sheet);
    return mask;
  }

  // 选中以后再确认一次：写清换了会怎样；要花钱的、加速档、没试过的各加一句
  function confirmBox(doc, e, opt) {
    var box = el(doc, 'div', 'mp-confirm' + (e.paid ? ' warn' : ''));
    box.append(el(doc, 'div', 'mp-ctitle', opt.ctitle ? opt.ctitle(e) : '把' + opt.who + '的模型换成 ' + e.name + '？'));
    if (e.paid) box.append(el(doc, 'p', 'mp-cwarn', e.paid));

    if (e.state === 'idle' && !opt.labels) box.append(el(doc, 'p', 'mp-cp', '这个模型还没在这个软件里用过，第一次不一定成功。'));
    box.append(el(doc, 'p', 'mp-cp', opt.when || '从下一件活开始用，手上正在做的那件不换。'));
    var act = el(doc, 'div', 'mp-act');
    // yes：调用的人可以给按钮上的字；给 null 表示现在不能做（confirm 里已经写了为什么），只留返回
    var yes = opt.yes ? opt.yes(e) : (e.paid ? '还是换（要花钱）' : '换');
    act.append(button(doc, 'mp-no', yes === null ? '知道了' : (opt.no || '不换了'), function () { opt.back && opt.back(); }));   // no：返回键上的字，加一位时是「不加了」
    if (yes !== null) act.append(button(doc, 'mp-yes' + (e.paid ? ' warn' : ''), yes, function () { opt.apply && opt.apply(e.key); }));
    box.append(act);
    return box;
  }

  // 还没建的项目：发第一句话之前，告诉用户里面会有谁、各用什么模型，可以先换
  function newProject(doc, seats, list, opt) {
    var box = el(doc, 'div', 'np');
    box.append(el(doc, 'div', 'np-title', '这个项目还没开始'), el(doc, 'div', 'np-sub', '发第一句话就按下面这几位开工，要换模型点「换」。'));
    if (opt.note) box.append(el(doc, 'div', 'np-sub np-note', String(opt.note)));   // 核心 defaults 的 note：这台电脑登录了哪家，新项目就用哪家、花谁的额度（核心原话，不改）
    seats.forEach(function (s) {
      var e = find(list, s.base, s.model), r = el(doc, 'div', 'np-row');
      var face = opt.face ? opt.face(s) : null; if (face) r.append(face);
      var mid = el(doc, 'div', 'np-mid'); mid.append(el(doc, 'b', 'np-who', s.name));
      var line = el(doc, 'div', 'np-line'); line.append(el(doc, 'span', 'np-model', e ? freeName(e.name) : '这个模型不在软件的清单里'));
      if (e && e.free && e.freeVerified) line.append(el(doc, 'span', 'mp-free', '免费'));   // 「免费」要有依据
      if (e) line.append(el(doc, 'span', 'mc-chip ' + e.state, WORD[e.state]));
      mid.append(line); r.append(mid, button(doc, 'mc-change', '换', function () { opt.pick && opt.pick(s.seat); }));
      box.append(r);
    });
    return box;
  }

  var api = {catalog: catalog, find: find, seatCard: seatCard, picker: picker, newProject: newProject, key: key, WORD: WORD, freeOf: freeOf, freeName: freeName, fastOf: fastOf, fastNoteOf: fastNoteOf};
  root.CreatorModels = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
