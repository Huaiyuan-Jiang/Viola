// 首页小组件的页面一半（window.LiteWidgets）：把主进程给的小组件一个个放进沙盒框（lite/widget-frame.html），推数据、接动作。规矩在 plugins/widget/标准.md。
// 小组件拿到的数据只有它在 widget.json 里写了的那几样，都由这里从页面已有的东西算出来（最近项目的状态，就是左栏用的那份 creator.recents()）；
// 项目只给编号，不给文件夹路径。小组件要做的事（打开一个项目、往输入框里放一句话）只能是 标准.json 里列的、它自己写了的，编号要是这里给过的。
// 进度看板（lite/widgets/progress/）也走这一条路，不特别对待。
(function (root) {
  'use strict';
  var THEME = ['--ground', '--surface', '--surface2', '--sunk', '--text', '--ink2', '--ink3', '--violet', '--violetSoft', '--lime', '--limeInk', '--pink', '--pinkSoft', '--spark', '--accent-text', '--font'];
  var ENDED = {unfinished: 1, blocked: 1, broken: 1};
  var PROJ = ['doing', 'wait', 'quota', 'done', 'failed', 'idle', 'missing'], SEAT = ['working', 'waiting', 'checking', 'fixing', 'starting', 'idle'];
  var WORDS = ['title', 'empty', 'emptySub', 'waiting', 'idleAll'];

  // 一个项目整体现在怎样：doing 在干活、wait 等你、quota 额度用完停着、done 做完、failed 没做完、idle 停着、missing 文件夹不在了
  function projectState(p) {
    if (!p || p.missing) return 'missing';
    var st = p.state || {}, pr = st.project || p.project || {}, last = pr.last || {};
    if (pr.code === 'working') return 'doing';
    if (pr.code === 'needs_you' || (p.for_owner || st.for_owner || []).length) return 'wait';
    if ((st.seats || []).some(function (s) { return s && s.last && (s.last.code === 'quota' || s.last.status === 'quota') && s.code === 'idle'; })) return 'quota';
    if (last.code === 'done') return 'done';
    if (ENDED[last.code] && last.status !== 'cancelled') return 'failed';
    return 'idle';
  }
  // 小组件看到的项目：编号、名字、是不是开着的那个、整体状态和一句话、等你回答几条、每位成员的状态和一句话。没有路径。
  // ids：文件夹 → 编号（这一次打开软件里固定），动作回来时按它找回文件夹
  function projects(recents, opts) {
    opts = opts || {};
    var ids = opts.ids || {}, n = opts.n || {v: 0}, words = opts.words || {}, out = [];
    (recents || []).slice(0, opts.most || 6).forEach(function (r) {
      if (!r || typeof r.folder !== 'string') return;
      var live = opts.live && opts.live.folder === r.folder ? opts.live : null;
      var p = live ? {state: live.state || {}, project: live.project, for_owner: live.for_owner} : r;
      var st = p.state || {}, names = st.names || r.names || {}, pr = st.project || p.project || {};
      if (!ids[r.folder]) ids[r.folder] = 'p' + (++n.v);
      var code = projectState(p);
      out.push({id: ids[r.folder], name: String(r.name || pr.name || ''), open: r.folder === opts.current, state: code, label: (words.st && words.st[code]) || code,
        text: String(pr.text || ''), waiting: (p.for_owner || st.for_owner || []).length,
        members: (st.seats || []).map(function (s) {
          var c = SEAT.indexOf(s.code) >= 0 ? s.code : 'idle';
          return {name: String(names[s.seat] || s.name || s.seat || ''), lead: !!s.viola, state: c, label: (words.seat && words.seat[c]) || c, line: String(s.line || s.text || '')};
        })});
    });
    return out;
  }

  // 小组件要做一件事：只认 标准.json 里有的、它自己写了的；打开项目的编号要是给过它的
  function action(w, name, args, ids) {
    if (!w || w.actions.indexOf(name) < 0) return {ok: false, error: 'not-allowed'};
    args = args && typeof args === 'object' ? args : {};
    if (name === 'open-project') {
      var folder = null;
      Object.keys(ids || {}).forEach(function (f) { if (ids[f] === args.project) folder = f; });
      return folder ? {ok: true, folder: folder} : {ok: false, error: 'no-project'};
    }
    if (name === 'fill-input') {
      var text = typeof args.text === 'string' ? args.text.replace(/[\u0000-\u001f]+/g, ' ').trim() : '';
      return text && Array.from(text).length <= 200 ? {ok: true, text: text} : {ok: false, error: 'bad-text'};
    }
    return {ok: false, error: 'not-allowed'};
  }

  function make(o) {
    // o：widgets()（主进程的 list）、recents()、live()（开着的项目的快照，可无）、current()（开着的项目文件夹）、open(folder)、fill(text)、t(键)、remove(id)、onBad(list)
    var slot = null, frames = {}, list = [], ids = {}, n = {v: 0}, loaded = null, sig = '';
    function words() {
      var w = {st: {}, seat: {}};
      PROJ.forEach(function (k) { w.st[k] = o.t('widget.st.' + k); });
      SEAT.forEach(function (k) { w.seat[k] = o.t('widget.seat.' + k); });
      WORDS.forEach(function (k) { w[k] = o.t('widget.' + k); });
      return w;
    }
    function theme() { var cs = getComputedStyle(document.documentElement), v = {}; THEME.forEach(function (k) { var x = cs.getPropertyValue(k).trim(); if (x) v[k] = x; }); v['--dark'] = document.documentElement.dataset.theme === 'dark' ? '1' : '0'; return v; }
    function dataFor(w) {
      var d = {at: Date.now(), words: words()};
      if (w.data.indexOf('projects') >= 0) d.projects = projects(o.recents(), {ids: ids, n: n, words: d.words, current: o.current(), live: o.live && o.live()});
      return d;
    }
    function sizeOf(box) { var r = box.getBoundingClientRect(); return {w: Math.round(r.width), h: Math.round(r.height), compact: r.height < 120}; }
    function post(f, m) { if (f.el.contentWindow) { m.key = f.key; f.el.contentWindow.postMessage(m, '*'); } }
    function push(force) {
      Object.keys(frames).forEach(function (id) {
        var f = frames[id]; if (!f.ready) return;
        var d = dataFor(f.w), s = JSON.stringify([d.projects, d.words]);
        if (force || s !== f.sent) { f.sent = s; post(f, {t: 'data', data: d}); }
      });
    }
    function key() { var a = new Uint8Array(12); crypto.getRandomValues(a); return Array.prototype.map.call(a, function (x) { return ('0' + x.toString(16)).slice(-2); }).join(''); }
    function build() {
      Object.keys(frames).forEach(function (id) { var f = frames[id]; if (f.box.parentNode) f.box.parentNode.removeChild(f.box); });
      frames = {};
      if (!slot) return;
      slot.textContent = '';
      var strip = document.createElement('div'); strip.className = 'wstrip'; slot.appendChild(strip);
      var mine = list.reduce(function (n, x) { return n + (x.builtin ? 0 : {s: 1, m: 2, l: 3}[x.size] || 1); }, 0);
      list.forEach(function (w) {
        // 软件自带的整条（进度看板）给成员做的小组件让位：一条三格，成员的占了几格，看板就只占剩下的（至少一格），放不下的才横着滚
        var size = w.builtin && w.size === 'l' ? ['l', 'm', 's'][Math.min(2, mine)] : w.size;
        var box = document.createElement('div'); box.className = 'wbox ' + size; box.dataset.widget = w.id; box.title = '';
        var el = document.createElement('iframe'); el.setAttribute('sandbox', 'allow-scripts'); el.setAttribute('aria-label', w.name); el.setAttribute('tabindex', '0');
        el.src = 'creator-widget://frame/frame.html';   // 主进程给的（lite/widgets-host.cjs 的 serve）
        box.appendChild(el);
        if (!w.builtin && o.remove) {
          var x = document.createElement('button'); x.className = 'wx'; x.type = 'button'; x.textContent = '×'; x.setAttribute('aria-label', o.t('widget.remove'));
          x.addEventListener('click', function () {
            if (!x.classList.contains('sure')) { x.classList.add('sure'); x.textContent = o.t('widget.removeSure'); setTimeout(function () { x.classList.remove('sure'); x.textContent = '×'; }, 3000); return; }
            o.remove(w.id).then(refresh, function () {});
          });
          box.appendChild(x);
        }
        strip.appendChild(box);
        var f = frames[w.id] = {w: w, el: el, box: box, key: key(), ready: false, sent: '', acts: []};
        // 第二道：框只该加载一次。再加载一次说明它被换了页（主进程本该拦下），马上拿掉，不再给它数据
        var loads = 0;
        el.addEventListener('load', function () { if (++loads > 1) { f.ready = false; f.box.dataset.error = 'navigated'; if (el.parentNode) el.parentNode.removeChild(el); } });
      });
    }
    window.addEventListener('message', function (e) {
      var f = null; Object.keys(frames).forEach(function (id) { if (frames[id].el.contentWindow === e.source) f = frames[id]; });
      var m = e.data; if (!f || !m || typeof m !== 'object') return;
      if (m.t === 'hello') { f.ready = false; post(f, {t: 'boot', html: f.w.html, css: f.w.css, js: f.w.js, theme: theme(), size: sizeOf(f.box)}); f.ready = true; f.sent = ''; push(); return; }
      if (m.key !== f.key) return;
      if (m.t === 'error') { f.box.dataset.error = String(m.text || '').slice(0, 200); return; }
      if (m.t !== 'act') return;
      var now = Date.now(); f.acts = f.acts.filter(function (t) { return now - t < 2000; });
      var r = f.acts.length >= 5 ? {ok: false, error: 'too-fast'} : action(f.w, String(m.name || ''), m.args, ids);
      f.acts.push(now);
      if (r.ok && r.folder) o.open(r.folder); else if (r.ok && r.text) o.fill(r.text);
      post(f, {t: 'done', id: m.id, ok: r.ok, error: r.error || ''});
    });
    // 换配色、深浅色时小组件跟着变；框大小变了告诉它
    new MutationObserver(function () { Object.keys(frames).forEach(function (id) { if (frames[id].ready) post(frames[id], {t: 'theme', vars: theme()}); }); })
      .observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme', 'data-palette']});
    if (window.ResizeObserver) var ro = new ResizeObserver(function () { Object.keys(frames).forEach(function (id) { var f = frames[id]; if (f.ready) post(f, {t: 'size', size: sizeOf(f.box)}); }); });
    function refresh() {
      loaded = o.widgets().then(function (r) {
        list = (r && r.widgets) || [];
        if (o.onBad) o.onBad((r && r.bad) || []);
        var s = JSON.stringify(list.map(function (w) { return [w.id, w.html, w.css, w.js, w.size, w.data, w.actions]; }));
        if (s !== sig || !slot || !slot.firstChild) { sig = s; build(); if (ro && slot) ro.observe(slot); }
        return list;
      }, function () { list = []; build(); return list; });
      return loaded;
    }
    return {
      // 首页画出来（或重画）以后调：slot 是放小组件的那一格。同一格不重建；换了一格（回到首页、首页整块重画过）先照手上那份放上，
      // 再重读一次列表：成员在项目里 widget put、remove 过，回首页就换成新的，没变就不重建
      mount: function (el) {
        if (!el) { slot = null; return; }
        if (el === slot && slot.firstChild) return;
        slot = el;
        if (loaded) { build(); if (ro) ro.observe(slot); }
        refresh();
      },
      refresh: refresh,
      push: push,
      shown: function () { return Object.keys(frames).map(function (id) { var f = frames[id]; return {id: id, ready: f.ready, error: f.box.dataset.error || '', builtin: !!f.w.builtin}; }); },
      ids: function () { return ids; }
    };
  }

  var api = {make: make, projects: projects, projectState: projectState, action: action, THEME: THEME};
  if (typeof module === 'object' && module.exports) module.exports = api; else root.LiteWidgets = api;
})(typeof window !== 'undefined' ? window : this);
