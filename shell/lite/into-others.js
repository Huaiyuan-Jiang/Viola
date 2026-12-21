// 新界面：把小薇也装进用户自己用的别家 AI（第一次打开选好 AI 之后多问一句；设置里看装在哪几家、再装、卸、不认识的工具复制接法）。
// 后台是 creator.intoOthers（shell/into-others-ipc.cjs → shell/into_others.py）。lite.js 只在这几处挂钩：mode 函数、connectHTML 函数、选好 AI 时、设置页。
// 界面字先用占位（下面 WORDS），界面文字.js 里有同名键就用那边的。浏览器里是 window.LiteIntoOthers，Node 里 require。
(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make(); else root.LiteIntoOthers = make();
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  var WORDS = {
    'oth.title': '也让这些 AI 能叫小薇剪片？',
    'oth.sub': '勾上的那几家，在那边说一句，小薇就开工。',
    'oth.pasteHere': '{name}：点「复制」，再到它的设置里找到添加外部工具的地方，粘贴进去。',
    'oth.removed': '{name}：卸掉了。',
    'oth.works': '{name}：能用。',
    'oth.notWork': '{name}：没叫通。{why}',
    'oth.loadFail': '没读到装在哪几家。',
    'oth.again': '再看一次',
    'oth.yes': '好',
    'oth.no': '先不用',
    'oth.busy': '正在装，装好试一句…',
    'oth.ok': '{name}：装好了，能用。',
    'oth.untried': '{name}：装好了，但没叫通。{why}',
    'oth.fail': '{name}：没装上。{why}',
    'oth.go': '进小薇',
    'oth.row': '别的 AI 叫小薇',
    'oth.rowSub': '在你用的 AI 软件里也能叫小薇干活。',
    'oth.rowBtn': '管理',
    'oth.sheet': '别的 AI 叫小薇',
    'oth.installed': '装好了',
    'oth.install': '装上',
    'oth.uninstall': '卸掉',
    'oth.retry': '试一句',
    'oth.manualSub': '复制以后，在 {name} 的设置里找到添加外部工具的地方，粘贴进去。',
    'oth.none': '你电脑上没认出能装的 AI 软件。',
    'oth.other': '别的软件',
    'oth.otherSub': '把这段加进它的外部工具设置。',
    'oth.copy': '复制',
    'oth.copied': '复制好了。',
    'oth.loading': '正在看…'
  };
  // 电脑上认出来、还没装的都列；刚在选 AI 那页选的那一家默认勾上、排最前，其余默认不勾
  function candidates(status, picked) {
    var id = String(picked || '').replace(/^own-/, '').split(':')[0];
    var list = ((status && status.hosts) || []).filter(function (h) { return h.found && !h.installed; }).map(function (h) {
      var o = {}; Object.keys(h).forEach(function (k) { o[k] = h[k]; }); o.checked = (h.providers || []).indexOf(id) >= 0; return o;
    });
    return list.filter(function (h) { return h.checked; }).concat(list.filter(function (h) { return !h.checked; }));
  }

  function make(ctx) {
    var C = ctx.C, esc = ctx.esc;
    var TX = ctx.TX || {};
    function t(k, v) { var s = Object.prototype.hasOwnProperty.call(TX, k) ? TX[k] : Object.prototype.hasOwnProperty.call(WORDS, k) ? WORDS[k] : k; return String(s).replace(/\{(\w+)\}/g, function (_, n) { return v && v[n] != null ? v[n] : ''; }); }
    // step：第一次打开多出来的那一步 {loading} 或 {hosts:[…], busy, results}；sheet：设置里那一页的数据
    var st = {step: null, status: null, busy: '', note: '', snippet: '', results: null};
    function api(op, p) { return C && C.intoOthers ? C.intoOthers(op, p) : Promise.reject(Error('')); }
    function load() {
      st.loadErr = '';
      return api('status').then(function (s) { st.status = s && s.ok ? s : null; if (!st.status) st.loadErr = (s && s.why) || t('oth.loadFail'); },
        function (e) { st.status = null; st.loadErr = String(e && e.message || '') || t('oth.loadFail'); }).then(ctx.paint);
    }

    // 选好 AI、点「用它」接上以后：问过（是或否）就不再问；电脑上一家都没认出就不出这一步
    function afterPick(picked) {
      st.step = {loading: true}; ctx.paint();
      return api('status').then(function (s) {
        var list = s && s.ok && !s.asked ? candidates(s, picked) : [];
        st.step = list.length ? {hosts: list} : null;
      }, function () { st.step = null; }).then(ctx.paint);
    }
    function stepOn() { return !!st.step; }
    function resultLine(r) {
      if (r.op === 'uninstall') return '<div class="keystate ' + (r.ok ? 'ok' : 'bad') + '">' + esc(r.ok ? t('oth.removed', {name: r.title}) : t('oth.fail', {name: r.title, why: r.why || ''})) + '</div>';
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
    function sig() { return JSON.stringify([st.step, st.status, st.busy, st.note, st.results, st.loadErr]); }

    // 设置里一行 + 一页
    function rowHTML() {
      return '<div class="srow" id="othRow"><div class="k">' + esc(t('oth.row')) + '</div><div class="v">' + esc(t('oth.rowSub')) + '</div><div class="r"><button class="btn soft sm" data-act="othopen">' + esc(t('oth.rowBtn')) + '</button></div></div>';
    }
    function hostRow(h) {
      var busy = st.busy === h.id, btns;
      if (busy) btns = '<span class="spin"></span>';
      else if (h.installed) btns = '<span class="small">' + esc(t('oth.installed')) + '</span><button class="btn soft sm" data-act="othtry" data-v="' + esc(h.id) + '">' + esc(t('oth.retry')) + '</button><button class="btn quiet sm" data-act="othoff" data-v="' + esc(h.id) + '">' + esc(t('oth.uninstall')) + '</button>';
      else if (h.auto) btns = '<button class="btn lime sm" data-act="othon" data-v="' + esc(h.id) + '">' + esc(t('oth.install')) + '</button>';
      else btns = '<button class="btn soft sm" data-act="othcopy" data-v="' + esc(h.id) + '">' + esc(t('oth.copy')) + '</button>';   // 不能替他写文件的（WorkBuddy 只认它自己界面里加的）：复制好，告诉他去哪填
      return '<div class="srow" data-host="' + esc(h.id) + '"><div class="k">' + esc(h.title) + '</div>' + (!h.installed && !h.auto ? '<div class="v">' + esc(t('oth.manualSub', {name: h.title})) + '</div>' : '') + '<div class="r">' + btns + '</div></div>';
    }
    function sheetHTML(head) {
      var rows = st.status ? st.status.hosts.filter(function (h) { return h.found || h.installed; }) : null;
      var list = !rows && st.loadErr ? '<div class="keystate bad">' + esc(st.loadErr) + '</div><div class="row"><button class="btn soft sm" data-act="othreload">' + esc(t('oth.again')) + '</button></div>'
        : !rows ? '<div class="keystate"><span class="spin"></span>' + esc(t('oth.loading')) + '</div>' : rows.length ? rows.map(hostRow).join('') : '<div class="small">' + esc(t('oth.none')) + '</div>';
      var res = st.results ? st.results.map(resultLine).join('') : '';
      var other = '<div class="srow"><div class="k">' + esc(t('oth.other')) + '</div><div class="v">' + esc(t('oth.otherSub')) + '</div><div class="r"><button class="btn soft sm" data-act="othcopy">' + esc(t('oth.copy')) + '</button></div></div>' +
        (st.note ? '<div class="keystate ok">' + esc(st.note) + '</div>' : '');
      return '<div class="sheet" role="dialog" aria-modal="true" aria-label="' + esc(t('oth.sheet')) + '" id="othSheet">' + head(t('oth.sheet')) + list + res + other + '</div>';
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
      // 只给勾了的写配置；不能替他写文件的那几家（WorkBuddy 这类）给「复制 + 去哪粘贴」
      othyes: function () {
        var s = st.step; if (!s || !s.hosts || s.busy) return;
        var on = s.hosts.filter(function (h) { return h.checked; }), auto = on.filter(function (h) { return h.auto; }), manual = on.filter(function (h) { return !h.auto; });
        if (!on.length) return;
        s.busy = true; ctx.paint();
        var done = auto.length ? api('install', {hosts: auto.map(function (h) { return h.id; })}).then(function (r) { return r && r.results ? r.results : []; },
          function (e) { return auto.map(function (h) { return {id: h.id, ok: false, title: h.title, why: String(e && e.message || '')}; }); }) : api('answer', {answer: 'yes'}).then(function () { return []; }, function () { return []; });
        done.then(function (res) { s.results = res.concat(manual.map(function (h) { return {id: h.id, title: h.title, ok: true, manual: true}; })); s.busy = false; ctx.paint(); });
      },
      othno: function () { st.step = null; ctx.paint(); api('answer', {answer: 'no'}).catch(function () {}); },
      othdone: function () { st.step = null; ctx.paint(); },
      othopen: function () { ctx.openSheet('others'); load(); },
      othreload: function () { load(); },
      othon: function (b) { run('install', {hosts: [b.dataset.v]}, b.dataset.v); },
      othoff: function (b) { run('uninstall', {host: b.dataset.v}, b.dataset.v); },
      othtry: function (b) { run('try', {host: b.dataset.v}, b.dataset.v); },
      othcopy: function (b) {
        api('snippet', b && b.dataset && b.dataset.v ? {host: b.dataset.v} : {}).then(function (s) { if (!s || !s.ok) throw Error(s && s.why || ''); return ctx.copyText(s.json); })
          .then(function () { st.note = t('oth.copied'); }, function (e) { st.note = String(e && e.message || ''); }).then(ctx.paint);
      }
    };
    return {afterPick: afterPick, stepOn: stepOn, stepHTML: stepHTML, rowHTML: rowHTML, sheetHTML: sheetHTML, sig: sig, acts: acts, load: load, state: st};
  }
  return {make: make, candidates: candidates, WORDS: WORDS};
});
