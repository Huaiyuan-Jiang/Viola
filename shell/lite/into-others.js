// 新界面：把小薇也装进用户自己用的别家 AI（第一次打开选好 AI 之后多问一句；设置里那一栏在 ui/others-settings.js，用这里的 panelHTML）。
// 后台是 creator.intoOthers（shell/into-others-ipc.cjs → shell/into_others.py）。lite.js 只在这几处挂钩：mode 函数、connectHTML 函数、选好 AI 时。
// 界面字（下面 WORDS）是定稿，界面文字.js 里有同名键就用那边的。浏览器里是 window.LiteIntoOthers，Node 里 require。
(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make(); else root.LiteIntoOthers = make();
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  var WORDS = {
    'oth.title': '在别的 AI 里用小薇',
    'oth.sub': '勾上后，让那边的 AI 直接改小薇的时间线，不经过小薇的 AI，改完能撤销。',
    'oth.pasteHere': '{name}：点「复制」，粘贴到它的外部工具设置。',
    'oth.removed': '{name}：已卸掉。',
    'oth.works': '{name}：已连上，能用。',
    'oth.notWork': '{name}：没连上。{why}',
    'oth.loadFail': '没读到安装状态，点「再试一次」重新检查。',
    'oth.again': '再试一次',
    'oth.yes': '现在装上',
    'oth.no': '先不用',
    'oth.busy': '正在装上并检查…',
    'oth.ok': '{name}：已装好，在 {name} 里开新对话就能用。',
    'oth.untried': '{name}：已装好，但还没连上。{why}',
    'oth.fail': '{name}：没做成。{why}',
    'oth.go': '进入小薇',
    'oth.row': '在别的 AI 里用小薇',
    'oth.rowSub': '让别的 AI 软件直接改小薇的时间线，不经过小薇的 AI，改完能撤销。',
    'oth.installed': '已装好',
    'oth.install': '装上',
    'oth.uninstall': '卸掉',
    'oth.retry': '试一下',
    'oth.manualSub': '复制后粘贴到 {name} 的外部工具设置。',
    'oth.codebuddyNote': '腾讯云 Coding Plan 套餐规则不支持自动调用，用小薇时建议改用按量付费的 Key。',
    'oth.look': '查找电脑上装了哪些 AI 软件',
    'oth.lookSub': '只查这一次，不会改动它们。',
    'oth.lookBtn': '查找',
    'oth.none': '没找到支持的 AI 软件，可在下面手动复制。',
    'oth.other': '别的 AI 软件',
    'oth.otherSub': '复制后粘贴到它的外部工具设置。',
    'oth.copy': '复制',
    'oth.copied': '已复制。',
    'oth.loading': '正在检查…',
    'oth.stuck': '上次没改完，设置文件现在读不了，小薇没再动它，点「退回原样」可恢复。',
    'oth.unverified': '这里已有「xiaowei」设置，但和安装记录对不上，小薇没动它。要重新装，请先在 {name} 的设置里删掉它，再点「再试一次」。',
    'oth.restore': '退回原样',
    'oth.forget': '我改好了',
    'oth.restored': '{name}：已退回原样。',
    'oth.forgot': '{name}：已记下，不再提醒。'
  };
  // 电脑上认出来、还没装的都列；刚在选 AI 那页选的那一家默认勾上、排最前，其余默认不勾
  function candidates(status, picked) {
    var id = String(picked || '').replace(/^own-/, '').split(':')[0];
    var list = ((status && status.hosts) || []).filter(function (h) { return h.found && !h.installed && !h.unverified && !h.stuck; }).map(function (h) {
      var o = {}; Object.keys(h).forEach(function (k) { o[k] = h[k]; }); o.checked = (h.providers || []).indexOf(id) >= 0; return o;
    });
    return list.filter(function (h) { return h.checked; }).concat(list.filter(function (h) { return !h.checked; }));
  }

  function make(ctx) {
    var C = ctx.C, esc = ctx.esc;
    var TX = ctx.TX || {};
    function t(k, v) { var s = Object.prototype.hasOwnProperty.call(TX, k) ? TX[k] : Object.prototype.hasOwnProperty.call(WORDS, k) ? WORDS[k] : k; return String(s).replace(/\{(\w+)\}/g, function (_, n) { return v && v[n] != null ? v[n] : ''; }); }
    // step：第一次打开多出来的那一步 {loading} 或 {hosts:[…], busy, results}；sheet：设置里那一页的数据
    // found：用户没点头让看电脑上装了哪些 AI 时，点「查找」那一次查到的几家。只有点了才查，之后重读状态（再打开这一栏、装、卸）用记着的，不再查
    var st = {step: null, blind: false, found: null, status: null, busy: '', note: '', snippet: '', results: null};
    function api(op, p) { return C && C.intoOthers ? C.intoOthers(op, p) : Promise.reject(Error('')); }
    function load(look) {
      st.loadErr = '';
      return api('status', look ? {look: true} : {}).then(function (s) {
        st.status = s && s.ok ? s : null;
        if (st.status && look) st.found = st.status.hosts.filter(function (h) { return h.found; }).map(function (h) { return h.id; });
        else if (st.status) { st.blind = st.status.look === false; if (st.blind && st.found) st.status.hosts.forEach(function (h) { h.found = st.found.indexOf(h.id) >= 0; }); }
        if (!st.status) st.loadErr = (s && s.why) || t('oth.loadFail');
      }, function (e) { st.status = null; st.loadErr = String(e && e.message || '') || t('oth.loadFail'); }).then(ctx.paint);
    }

    // 选好 AI、点「用它」接上以后：问过（装上过一家或点过「先不用」）就不再问；这一版的小薇没有入口（ready 不是 true）、或电脑上一家都没认出，就不出这一步
    function afterPick(picked) {
      st.step = {loading: true}; ctx.paint();
      return api('status').then(function (s) {
        var list = s && s.ok && s.ready === true && !s.asked ? candidates(s, picked) : [];
        st.step = list.length ? {hosts: list} : null;
      }, function () { st.step = null; }).then(ctx.paint);
    }
    // 以后打开小薇（第一次打开那步已经过了）：入口能用、还没回答过（没装上过一家、也没点过「先不用」），就再问一次。
    // 先不出「正在看」，查到要问才出这一步，免得每次打开都闪一下
    function laterAsk(picked) {
      if (st.step) return Promise.resolve();
      return api('status').then(function (s) {
        var list = s && s.ok && s.ready === true && !s.asked ? candidates(s, picked) : [];
        if (list.length && !st.step) { st.step = {hosts: list}; ctx.paint(); }
      }, function () {});
    }
    function stepOn() { return !!st.step; }
    function titleOf(id) {
      var all = ((st.status && st.status.hosts) || []).concat((st.step && st.step.hosts) || []);
      return all.filter(function (h) { return h.id === id; }).map(function (h) { return h.title; })[0] || '';
    }
    function resultLine(r) {
      if (!r.title) r.title = titleOf(r.id);
      if (r.op === 'uninstall') return '<div class="keystate ' + (r.ok ? 'ok' : 'bad') + '">' + esc(r.ok ? t('oth.removed', {name: r.title}) : t('oth.fail', {name: r.title, why: r.why || ''})) + '</div>';
      if (r.op === 'restore' || r.op === 'forget') return '<div class="keystate ' + (r.ok ? 'ok' : 'bad') + '">' + esc(r.ok ? t(r.op === 'restore' ? 'oth.restored' : 'oth.forgot', {name: r.title}) : t('oth.fail', {name: r.title, why: r.why || ''})) + '</div>';
      if (r.op === 'try') return '<div class="keystate ' + (r.ok ? 'ok' : 'bad') + '">' + esc(r.ok ? t('oth.works', {name: r.title}) : t('oth.notWork', {name: r.title, why: r.why || ''})) + '</div>';
      if (r.manual) return '<div class="keystate ok">' + esc(t('oth.pasteHere', {name: r.title})) + '</div><div class="row"><button class="btn soft sm" data-act="othcopy" data-v="' + esc(r.id) + '">' + esc(t('oth.copy')) + '</button></div>';
      if (!r.ok) return '<div class="keystate bad">' + esc(t('oth.fail', {name: r.title, why: r.why || ''})) + '</div>';
      if (r.tried && r.tried.ok === false) return '<div class="keystate bad">' + esc(t('oth.untried', {name: r.title, why: r.tried.why || ''})) + '</div>';
      return '<div class="keystate ok">' + esc(t('oth.ok', {name: r.title})) + '</div>';
    }
    function ticks(s) {
      return '<div class="othlist" style="display:flex;flex-direction:column;gap:8px;margin:14px 0">' + s.hosts.map(function (h) {
        return '<label class="othpick"><input type="checkbox" data-act="othtick" data-v="' + esc(h.id) + '"' + (h.checked ? ' checked' : '') + (s.busy || s.results ? ' disabled' : '') + '> ' + esc(h.title) + '</label>';
      }).join('') + '</div>';
    }
    function stepHTML(face) {
      var s = st.step, body;
      if (!s || s.loading) body = '<div class="keystate"><span class="spin"></span>' + esc(t('oth.loading')) + '</div>';
      else if (s.busy) body = '<h1>' + esc(t('oth.title')) + '</h1>' + ticks(s) + '<div class="keystate"><span class="spin"></span>' + esc(t('oth.busy')) + '</div>';
      else if (s.results) body = '<h1>' + esc(t('oth.title')) + '</h1>' + s.results.map(resultLine).join('') + (st.note ? '<div class="keystate ok">' + esc(st.note) + '</div>' : '') + '<div class="row"><button class="btn lime" data-act="othdone" id="oth-go">' + esc(t('oth.go')) + '</button></div>';
      else body = '<h1>' + esc(t('oth.title')) + '</h1><p class="sub">' + esc(t('oth.sub')) + '</p>' + ticks(s) +
        '<div class="row"><button class="btn lime" data-act="othyes" id="oth-yes"' + (s.hosts.some(function (h) { return h.checked; }) ? '' : ' disabled') + '>' + esc(t('oth.yes')) + '</button><button class="btn soft" data-act="othno" id="oth-no">' + esc(t('oth.no')) + '</button></div>';
      return '<div class="centre pickc"><div class="tray pick" id="othStep"><div class="sit">' + (face || '') + '</div>' + body + '</div></div>';
    }
    function sig() { return JSON.stringify([st.step, st.status, st.busy, st.note, st.results, st.loadErr, st.blind, st.found]); }

    // 设置里那一栏
    function hostRow(h) {
      var busy = st.busy === h.id, btns;
      if (busy) btns = '<span class="spin"></span>';
      else if (h.stuck) btns = '<button class="btn soft sm" data-act="othrestore" data-v="' + esc(h.id) + '">' + esc(t('oth.restore')) + '</button><button class="btn quiet sm" data-act="othforget" data-v="' + esc(h.id) + '">' + esc(t('oth.forget')) + '</button>';   // 上次没改完又收拾不了：让用户看得见、自己定
      else if (h.installed) btns = '<span class="small">' + esc(t('oth.installed')) + '</span><button class="btn soft sm" data-act="othtry" data-v="' + esc(h.id) + '">' + esc(t('oth.retry')) + '</button><button class="btn quiet sm" data-act="othoff" data-v="' + esc(h.id) + '">' + esc(t('oth.uninstall')) + '</button>';
      else if (h.unverified) btns = '<button class="btn soft sm" data-act="othreload">' + esc(t('oth.again')) + '</button>';   // 不出「装上」：点了也只会说同名
      else if (h.auto) btns = '<button class="btn lime sm" data-act="othon" data-v="' + esc(h.id) + '">' + esc(t('oth.install')) + '</button>';
      else btns = '<button class="btn soft sm" data-act="othcopy" data-v="' + esc(h.id) + '">' + esc(t('oth.copy')) + '</button>';   // 不能替他写文件的（Trae、CodeBuddy）：复制好，告诉他去哪填
      return '<div class="srow" data-host="' + esc(h.id) + '"><div class="k">' + esc(h.title) + '</div>' + (h.stuck ? '<div class="v keystate bad">' + esc(t('oth.stuck')) + '</div>' : '') + (!h.stuck && h.unverified ? '<div class="v keystate bad">' + esc(t('oth.unverified', {name: h.title})) + '</div>' : '') + (!h.stuck && !h.installed && !h.unverified && !h.auto ? '<div class="v">' + esc(t('oth.manualSub', {name: h.title})) + '</div>' : '') +
        (h.id === 'codebuddy' ? '<div class="v" data-note="codebuddy">' + esc(t('oth.codebuddyNote')) + '</div>' : '') + '<div class="r">' + btns + '</div></div>';
    }
    function panelHTML() {
      var hosts = st.status ? st.status.hosts : null, seen = !st.blind || !!st.found;
      var rows = hosts ? hosts.filter(function (h) { return h.found || h.installed || h.unverified || h.stuck; }) : null;
      var list = !rows && st.loadErr ? '<div class="keystate bad">' + esc(st.loadErr) + '</div><div class="row"><button class="btn soft sm" data-act="othreload">' + esc(t('oth.again')) + '</button></div>'
        : !rows ? '<div class="keystate"><span class="spin"></span>' + esc(t('oth.loading')) + '</div>' : rows.map(hostRow).join('') || (seen ? '<div class="small">' + esc(t('oth.none')) + '</div>' : '');
      // 用户没点头让看电脑上装了哪些 AI：先不找，给一个按钮，点一次查一次
      if (rows && st.blind) list += '<div class="srow" data-host="look"><div class="k">' + esc(t('oth.look')) + '</div><div class="v">' + esc(t('oth.lookSub')) + '</div><div class="r"><button class="btn soft sm" data-act="othlook">' + esc(t('oth.lookBtn')) + '</button></div></div>';
      var res = st.results ? st.results.map(resultLine).join('') : '';
      var other = '<div class="srow"><div class="k">' + esc(t('oth.other')) + '</div><div class="v">' + esc(t('oth.otherSub')) + '</div><div class="r"><button class="btn soft sm" data-act="othcopy">' + esc(t('oth.copy')) + '</button></div></div>' +
        (st.note ? '<div class="keystate ok">' + esc(st.note) + '</div>' : '');
      return list + res + other;
    }

    function run(op, p, id) {
      st.busy = id || ''; st.note = ''; st.results = null; ctx.paint();
      var title = ((st.status && st.status.hosts) || []).filter(function (h) { return h.id === id; }).map(function (h) { return h.title; })[0] || '';
      return api(op, p).then(function (r) { st.results = r && r.results ? r.results.map(function (x) { x.op = op; return x; }) : null; }, function (e) { st.results = [{op: op, ok: false, title: title, why: String(e && e.message || '')}]; })
        .then(function () { st.busy = ''; return load(); });
    }
    var acts = {
      othtick: function (b) {
        var s = st.step; if (!s || !s.hosts || s.busy || s.results) return;
        s.hosts.forEach(function (h) { if (h.id === b.dataset.v) h.checked = !h.checked; }); ctx.paint();
      },
      // 只给勾了的写配置；不能替他写文件的那几家（Trae、CodeBuddy）给「复制 + 去哪粘贴」
      othyes: function () {
        var s = st.step; if (!s || !s.hosts || s.busy) return;
        var on = s.hosts.filter(function (h) { return h.checked; }), auto = on.filter(function (h) { return h.auto; }), manual = on.filter(function (h) { return !h.auto; });
        if (!on.length) return;
        s.busy = true; ctx.paint();
        var done = auto.length ? api('install', {hosts: auto.map(function (h) { return h.id; })}).then(function (r) { return r && r.results ? r.results : []; },
          function (e) { return auto.map(function (h) { return {id: h.id, ok: false, title: h.title, why: String(e && e.message || '')}; }); }) : Promise.resolve([]);   // 只勾了要手动粘贴的：不记成问过
        done.then(function (res) { s.results = res.concat(manual.map(function (h) { return {id: h.id, title: h.title, ok: true, manual: true}; })); s.busy = false; ctx.paint(); });
      },
      othno: function () { st.step = null; ctx.paint(); api('answer', {answer: 'no'}).catch(function () {}); },
      othdone: function () { st.step = null; ctx.paint(); },
      othlook: function () { st.status = null; ctx.paint(); load(true); },
      othreload: function () { load(); },
      othon: function (b) { run('install', {hosts: [b.dataset.v]}, b.dataset.v); },
      othoff: function (b) { run('uninstall', {host: b.dataset.v}, b.dataset.v); },
      othtry: function (b) { run('try', {host: b.dataset.v}, b.dataset.v); },
      othrestore: function (b) { run('restore', {host: b.dataset.v}, b.dataset.v); },
      othforget: function (b) { run('forget', {host: b.dataset.v}, b.dataset.v); },
      othcopy: function (b) {
        api('snippet', b && b.dataset && b.dataset.v ? {host: b.dataset.v} : {}).then(function (s) { if (!s || !s.ok) throw Error(s && s.why || ''); return ctx.copyText(s.json); })
          .then(function () { st.note = t('oth.copied'); }, function (e) { st.note = String(e && e.message || ''); }).then(ctx.paint);
      }
    };
    return {afterPick: afterPick, laterAsk: laterAsk, stepOn: stepOn, stepHTML: stepHTML, panelHTML: panelHTML, t: t, sig: sig, acts: acts, load: load, state: st};
  }
  return {make: make, candidates: candidates, WORDS: WORDS};
});
