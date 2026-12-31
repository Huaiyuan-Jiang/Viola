/* 把文件拖进对话（项目页）。主进程那半在 bring.cjs，main.cjs 的 creator:dropped / creator:bring 接过去。
   项目文件夹里的文件：直接在说话框里写 @「相对路径」，和点文件栏一样。
   项目外的文件：AI 读不到（核心会告诉它不要读项目外的文件），说话框上面出一条，写清复制到哪、多大、盘上还剩多少，用户点了才复制；
   复制时显示进度、能停下；复制完才把 @「拖进来的文件/…」放进说话框，并留一句复制到了哪里，发出去或点叉才收起。
   首页不接拖放（拖到首页不出任何东西）。不按扩展名挑文件：什么文件都一样处理。只有小薇工程文件（.viola）例外：拖到哪一页都出打开它的那张卡（open-project-ui.js），不当素材。
   说话框上面那一条跟着项目走：换项目时 renderer 叫 Drop.forget(新项目)，没开始复制的问话、别的提示都收起；
   正在复制的那一次照样复制完，但「正在复制…」只挂在它那个项目上，回到那个项目再接着显示；发送键只看眼前这个项目的复制和存图。 */
(function (root) {
  'use strict';
  var api, bar, insert, isProject, folderNow, saving = new Map(), chain = Promise.resolve(), changed = function () {};
  var MAX_PASTE = 30 * 1024 * 1024, MAX_IMGS = 10, SAVE_SAY_MS = 1000;   // 和 paste.cjs 的 MAX 一样，主进程那边还会再查一次
  // copying：正在复制的那一次 {project, last（最近一次进度）, stopped}。主进程一次只复制一批（main.cjs 的 bringing），别的项目这时拖进来照实说等一等。
  // later：复制、存图没成时人在别的项目，要说的话先记着，回到那个项目再说（成功了照旧不说）。
  // barIs：上面那一条现在是什么（'copy' 复制进度、'save' 正在存图），进度只往复制那一条上写，存好图只收存图那一条。
  var copying = null, later = null, barIs = null;
  // 两页共用一次文件选择、一次确认和同一个复制任务。去向在操作开始时确定。
  var projectBar, destination = null, request = 0;
  function acceptsFiles() { return !!destination || isProject(); }
  function cutTarget(next) {
    if (!projectBar || destination === next) return;
    ++request;
    // 切页后旧的确认不能再批准主进程里下一批文件。
    if (barIs === 'copy' || barIs === 'ask') hide();
    if (destination) destination.page.classList.remove('dropping');
    destination = next;
    bar = next ? next.bar : projectBar;
    if (copying && copying.project === folderNow()) drawCopying();
  }
  var ELSEWHERE = '另一个项目还在复制文件，复制完再加进来。';

  // 存好、复制好的文件放进说话框：说话框只有一个，几个项目共用。回来时用户已经换了项目，就不放进现在这个项目的框，文件留在原来那个项目里。
  // 这种情况不另说（贴图那一路也不说）。在存的时候发送键是灰的（busy），所以不会出现「话先发了、图后到」。
  function land(project, rels, target) {
    if (!rels.length || folderNow() !== project) return;
    if (!target) rels.forEach(function (rel) { if (folderNow() === project) insert(rel, {tail: true}); });   // 放在最后单独一行（files-panel.js 的 insert，和资源管理器一样）
    if (destination && folderNow() === project) destination.added(rels);
  }
  // 只算眼前这个项目的复制和存图：别的项目在复制时，这个项目的发送键不灰（renderer.js 的发送键看 Drop.busy()）
  function isBusy() { var f = folderNow(); return !!(copying && copying.project === f) || (saving.get(f) || 0) > 0; }

  function size(n) {
    if (n == null) return '';
    var u = ['B', 'KB', 'MB', 'GB', 'TB'], i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i === 0 ? n : n < 10 ? n.toFixed(1) : Math.round(n)) + ' ' + u[i];
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(text, cls, onclick) { var b = el('button', 'btn sm' + (cls ? ' ' + cls : ''), text); b.type = 'button'; b.onclick = onclick; return b; }
  // failed：上面挂着的是贴图没存成的那条。后面一批存好了不收它（不然用户看不到前一批没进去，只带后一批的图发出去），点 × 才收
  var failed = false;
  function hide() { failed = false; barIs = null; bar.replaceChildren(); bar.classList.add('hidden'); bar.classList.remove('bad'); }
  function show(lines, buttons, bad) {
    barIs = null; bar.replaceChildren();
    var words = el('div', 'bring-words'); lines.filter(Boolean).forEach(function (t) { words.append(el('div', '', t)); });
    bar.append(words);
    if (buttons && buttons.length) { var row = el('div', 'bring-acts'); buttons.forEach(function (b) { row.append(b); }); bar.append(row); }
    bar.classList.toggle('bad', !!bad); bar.classList.remove('hidden');
  }
  function closer() { var b = button('×', 'subtle bring-x', hide); b.setAttribute('aria-label', '关掉这条'); return b; }
  function names(list) { return list.slice(0, 3).map(function (i) { return i.name; }).join('、') + (list.length > 3 ? ' 等 ' + list.length + ' 个' : ''); }
  // 做完时人还在这个项目：当场说（没要说的就收起复制进度那一条）；去了别的项目：要说的记着，回来再说
  function tell(project, lines, bad) {
    if (folderNow() === project) { if (lines) { show(lines, [closer()], bad); if (bad) failed = true; } else if (barIs === 'copy') hide(); return; }
    if (lines) later = {project: project, lines: lines, bad: bad};
  }

  async function handle(paths, picked) {
    if (isBusy() || !acceptsFiles()) return;
    if (copying) { show([ELSEWHERE], [closer()]); return; }   // 别的项目在复制：主进程一次只复制一批，照实说，不悄悄没反应
    var r, project = folderNow(), target = destination, token = ++request;
    if (barIs === 'ask') hide();
    try { r = await api.dropped(paths); } catch (e) { if (token === request && folderNow() === project) show([plain(e)], [closer()], true); return; }
    if (token !== request || folderNow() !== project) return;
    var items = r.items || [];
    land(project, items.filter(function (i) { return i.inside; }).map(function (i) { return i.rel; }), target);
    if (folderNow() !== project) return;   // 换了项目：上面那一条换项目时已经收起，不去动新项目的
    var files = items.filter(function (i) { return !i.inside && !i.missing && !i.dir; });
    var dirs = items.filter(function (i) { return !i.inside && i.dir; });
    // 一次超过上限：说清没收几个、是哪几个、怎么补（点「添加视频」那条路原来一个字不说）
    var left = r.skipped ? (Array.isArray(paths) ? paths : []).slice(r.limit).map(function (p) { return String(p).split(/[\\/]/).pop(); }) : [];
    var more = r.skipped ? '一次最多收 ' + r.limit + ' 个，另外 ' + r.skipped + ' 个没收' + (left.length ? '（' + left.slice(0, 3).join('、') + (left.length > 3 ? ' 等' : '') + '）' : '') + '。'
                         + (picked ? '再点「添加素材」选上它们。' : '请分几次拖进来。') : '';
    var missing = items.filter(function (i) { return i.missing; });
    if (missing.length) more = missing.length + ' 个文件没读到：' + names(missing) + '。' + more;
    var dirLine = !dirs.length ? '' : (dirs.length === 1 ? '「' + dirs[0].name + '」是文件夹，没法整个放进来。打开它，' : names(dirs) + ' 是文件夹，没法整个放进来。打开文件夹，') + '全选里面的文件再拖进来。';
    if (!files.length) { if (dirLine || more) show([dirLine, more], [closer()]); else hide(); return; }
    var total = files.reduce(function (n, i) { return n + i.size; }, 0);
    var one = files.length === 1;
    var head = (one ? files[0].name : '这 ' + files.length + ' 个文件') + ' 在项目文件夹外面，AI 只看得到项目文件夹里的文件。';
    var room = r.free == null || r.free > total;
    var ask = room ? '复制一份到项目里的「' + r.folder + '」文件夹？' + (one ? '它有 ' : '一共 ') + size(total) + (r.free == null ? '' : '，' + r.drive + '还剩 ' + size(r.free)) + '。原文件不动。'
                   : '复制一份要 ' + size(total) + '，' + r.drive + '只剩 ' + size(r.free) + '，放不下。';
    if (picked && room) { copy(project, more); return; }   // 点「添加视频」自己选的：就是要放进来，不再问一遍；有没收的，复制完再说
    var go = button('复制进来', 'accent', function () { if (token === request && folderNow() === project && !copying) copy(project, more, target); });
    go.disabled = !room;
    show([head, ask, dirLine, more], [go, button('不复制', '', hide)]); barIs = 'ask';
  }

  async function copy(project, after, target = destination) {
    var job = copying = {project: project, last: null, stopped: false};
    changed(); drawCopying();
    var off = api.onBringProgress(function (p) { job.last = p; if (folderNow() === job.project && barIs === 'copy') progress(p); });
    try {
      // 复制好了、已经有了没再复制、你按了停：都不另说，说话框里已经出现了 @文件
      var got = await api.bring();
      land(project, got.copied.map(function (c) { return c.rel; }), target);
      tell(project, after ? [after] : null, false);
    } catch (e) { tell(project, [plain(e), after], true); }
    finally { off(); if (copying === job) copying = null; changed(); }
  }
  // 复制进度那一条：开始复制时画，换回这个项目时再画（带上最近一次进度）
  function drawCopying() {
    var job = copying; if (!job) return;
    var stop = button('停下', '', function () { stop.disabled = true; job.stopped = true; api.bringStop(); });
    stop.disabled = job.stopped;
    show(['正在复制…'], [stop]); barIs = 'copy'; job.warned = false;
    if (job.last) progress(job.last);
  }
  function progress(p) {
    var words = bar.querySelector('.bring-words'); if (!words || !words.firstChild) return;
    words.firstChild.textContent = '正在复制' + (p.count > 1 ? ' ' + p.index + '/' + p.count : '') + '：' + p.name + '，' + size(p.done) + ' / ' + size(p.total);
  }
  // 换项目（renderer.js 换项目时叫，参数是新项目）：没开始复制的问话、别的提示收起；新项目正在复制就接着显示进度，有没说的话就说
  function forget(next) {
    ++request;
    failed = false;
    if (copying && copying.project === next) { drawCopying(); return; }
    if (later && later.project === next) { var l = later; later = null; show(l.lines, [closer()], l.bad); failed = !!l.bad; return; }
    hide();
  }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']*': /, '').replace(/^(Error: )+/, ''); }

  // 贴图：说话框里粘贴。从资源管理器复制的文件有路径，按拖进来的处理；截图、网页上复制的图这类没有文件的，存进项目再提到它。
  // 剪贴板里没有文件时（只有文字）什么都不管，照常粘贴。一次最多收 10 张，多出来的照实说。
  // 上一次还在存时又贴：排在后面接着存，不吞掉（文件对象当场拿下来）；存的时候发送键是灰的。
  function pasted(e) {
    var files = e.clipboardData ? Array.prototype.slice.call(e.clipboardData.files || []) : [];
    if (!files.length || !isProject()) return chain;
    if (root.ProjectOpen && root.ProjectOpen.drop(files)) { e.preventDefault(); return chain; }
    var paths = api.pathsOf(files);
    if (paths.length) {
      e.preventDefault();
      if (barIs === 'copy' && copying && copying.project === folderNow()) {
        if (!copying.warned) { bar.append(el('div', 'bring-words', '上一批还在复制，这次没贴进来。')); copying.warned = true; }
      } else if (isBusy()) show(['上一批还在复制，这次没贴进来。'], [closer()], true); else handle(paths);
      return chain;
    }
    var all = files.filter(function (f) { return /^image\//.test(f.type); });
    if (!all.length) return chain;
    e.preventDefault();
    var imgs = all.slice(0, MAX_IMGS), over = all.length - imgs.length, project = folderNow();
    // 存图超过 1 秒才说「正在存图…」：平时一下就存好，慢了才要知道发送键为什么是灰的
    // 记在贴的那个项目上：换了项目，新项目的发送键不跟着灰，「正在保存图片…」也不挂到新项目上
    var count = function (d) { var n = (saving.get(project) || 0) + d; if (n > 0) saving.set(project, n); else saving.delete(project); changed(); };
    count(1); var slowSave = setTimeout(function () { if (saving.get(project) && !failed && folderNow() === project && barIs !== 'copy') { show(['正在保存图片…'], []); barIs = 'save'; } }, SAVE_SAY_MS);
    chain = chain.then(function () { return save(imgs, over, project); }).then(function () { clearTimeout(slowSave); count(-1); }, function () { clearTimeout(slowSave); count(-1); });
    return chain;
  }
  async function save(imgs, over, project) {
    var got = [], more = over > 0 ? '一次最多贴 ' + MAX_IMGS + ' 张，另外 ' + over + ' 张没存。' : '';
    try {
      for (var i = 0; i < imgs.length; i++) {
        if (imgs[i].size > MAX_PASTE) throw Error('这张图超过 30 MB，没存。');   // 先看大小，不把整张读进来
        var r = await api.paste(project, new Uint8Array(await imgs[i].arrayBuffer())); got.push(r.rel);
      }
      // 存好了不另说；一次贴太多、有几张没收才说
      land(project, got);
      if (more) tell(project, [more], true); else if (!failed && folderNow() === project && barIs !== 'copy') hide();
    } catch (err) {
      land(project, got);
      tell(project, [(got.length ? '已保存 ' + got.length + ' 张，其余保存失败：' : '') + plain(err), more], true);
    }
  }

  function hasFiles(e) { return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') >= 0; }
  function attach(o) {
    api = o.api; projectBar = bar = o.bar; destination = null; insert = o.insert; isProject = o.isProject; folderNow = o.folder || function () { return null; }; changed = o.changed || function () {};
    var depth = 0, page = o.page;
    function leave() { depth = 0; page.classList.remove('dropping'); if (destination) destination.page.classList.remove('dropping'); }
    window.addEventListener('dragenter', function (e) { if (!hasFiles(e)) return; e.preventDefault(); if (acceptsFiles() && !isBusy() && ++depth === 1) (destination ? destination.page : page).classList.add('dropping'); });
    window.addEventListener('dragleave', function (e) { if (!hasFiles(e)) return; if (--depth <= 0) leave(); });
    window.addEventListener('dragover', function (e) { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = acceptsFiles() && !isBusy() || root.ProjectOpen && root.ProjectOpen.maybe(e) ? 'copy' : 'none'; });
    window.addEventListener('drop', function (e) {
      if (!hasFiles(e)) return; e.preventDefault(); leave();
      if (root.ProjectOpen && root.ProjectOpen.drop(e.dataTransfer.files)) return;
      if (!acceptsFiles() || isBusy()) return;
      var dropped = Array.prototype.slice.call(e.dataTransfer.files), paths = api.pathsOf(dropped);
      if (dropped.length && !paths.length) { show(['拖进来的不是电脑上的文件，没法交给 AI。'], [closer()]); return; }   // 比如从网页拖的图
      handle(paths);
    });
    if (o.form) o.form.addEventListener('paste', pasted);
    if (o.form) o.form.addEventListener('submit', function () { if (!isBusy() && !bar.querySelector('.accent')) hide(); });
  }

  // 「添加视频」：系统的选文件窗口，选好的复制进项目，放进说话框
  async function pick() {
    if (isBusy() || !acceptsFiles() || !api.pickMedia) return;
    if (copying) { show([ELSEWHERE], [closer()]); return; }   // 别的项目在复制：选了也复制不了，不弹选文件窗口
    var project = folderNow(), paths, token = request; try { paths = await api.pickMedia(); } catch (e) { if (token === request && folderNow() === project) show([plain(e)], [closer()], true); return; }
    if (token !== request || folderNow() !== project) return;   // 选文件窗口开着时换了项目：不往新项目里放
    if (paths && paths.length) return handle(paths, true);
  }
  root.Drop = {cutTarget: cutTarget, pick: pick, attach: attach, handle: handle, pasted: pasted, size: size, busy: isBusy, forget: forget};
})(typeof window !== 'undefined' ? window : globalThis);
