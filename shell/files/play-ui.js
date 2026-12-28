/* 资源管理器的页面这一头（一）：软件里直接放不了的视频、音频、图先转一份再放；右键菜单多两项（加到时间线、改名）。
   转码在主进程（files/play.cjs，只用显卡编码，转好的放窗口用户目录，不写进项目）；这里只问「怎么放」、等它转、把转好的地址交给预览（preview-ui.js 的 use）。
   预览关了、换了文件就叫主进程停下，不在后台白转。 */
(function (root) {
  'use strict';
  var api = null, opt = {};
  var VIDEO = 'mp4 m4v mov mkv webm ogv ts avi wmv flv mts m2ts mxf 3gp 3g2 mpg mpeg m2v vob f4v asf rm rmvb divx dv';
  var AUDIO = 'mp3 wav m4a aac flac ogg oga opus weba wma aif aiff aifc amr ape ac3 eac3 dts mka m4b caf au';
  var IMAGE = 'tif tiff heic heif psd tga';
  var EXT = {}; VIDEO.split(' ').forEach(function (e) { EXT[e] = 'video'; }); AUDIO.split(' ').forEach(function (e) { EXT[e] = 'audio'; }); IMAGE.split(' ').forEach(function (e) { EXT[e] = 'image'; });
  // 剪辑页认的素材（和 shell/cut/media.cjs 的 VIDEO、AUDIO、IMAGE 同一份）
  var CUT = {}; 'mp4 mov mkv webm m4v avi wmv flv ts mts m2ts 3gp mpg mpeg'.split(' ').forEach(function (e) { CUT[e] = 'video'; });
  'mp3 wav m4a aac flac ogg opus wma'.split(' ').forEach(function (e) { CUT[e] = 'audio'; }); 'jpg jpeg png gif webp bmp avif jfif'.split(' ').forEach(function (e) { CUT[e] = 'image'; });
  function extOf(rel) { var m = /\.([^./\\]+)$/.exec(String(rel || '')); return m ? m[1].toLowerCase() : ''; }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).split('\x1e')[0]; }
  function folder() { return opt.folder ? opt.folder() : null; }
  var I = {
    timeline: '<svg viewBox="0 0 20 20" class="line"><rect x="2.5" y="4.5" width="15" height="11" rx="2"/><path d="M2.5 10h15M7.5 4.5v5.5M12.5 10v5.5"/></svg>',
    rename: '<svg viewBox="0 0 20 20" class="line"><path d="M3.5 14.5V16.5h2l8.6-8.6-2-2zM12.9 5.1l2 2 1.1-1.1a1.4 1.4 0 0 0 0-2l0 0a1.4 1.4 0 0 0-2 0z"/></svg>'
  };

  // ---- 放不了的先转 ----
  // 预览（preview-ui.js）点开一个文件时先问这里：是不是这几类
  function wants(info) { return !!info && !info.dir && !info.missing && !info.error && !info.shortcut && !!EXT[info.ext || extOf(info.rel)]; }
  var WHAT = {video: '这个视频', audio: '这段声音', image: '这张图'};
  // 回：{kind, url?, tryOnly?, converted?} 照这个放；null 照预览原来的办法；false 这里已经说清楚了（放不了），预览不用再画
  var serial = 0;
  async function prepare(info, ctx) {
    var r, sent = false;
    ctx.request = Date.now().toString(36) + '-' + (++serial).toString(36);
    ctx.stop = function (key) {
      if (sent) return;
      sent = true;
      api.files('stop', {folder: ctx.folder, key: key, request: ctx.request}).catch(function () {});
    };
    if (ctx.onClose) ctx.onClose(function () { ctx.stop(r && r.key); });
    try { r = await api.files('plan', {folder: ctx.folder, rel: ctx.rel, force: !!ctx.force, again: !!ctx.force, request: ctx.request}); } catch (e) { return ctx.alive() ? null : false; }
    if (!ctx.alive()) { if (r && r.key) ctx.stop(r.key); return false; }
    if (!r || r.how === 'none') {
      if (r && r.why === 'noffmpeg' && !info.url) { ctx.note('none', '这种格式要先转一下才能在软件里放', '软件处理视频的工具还没装好，装好以后就能在这里放。现在可以用其他程序打开。', true); return false; }
      return null;
    }
    if (r.how === 'direct' || r.how === 'try') return info.url ? {kind: r.kind, tryOnly: r.how === 'try'} : null;
    return wait(r, info, ctx);
  }
  // 大概还要多久，说成人话
  function left(sec) { if (!(sec > 0)) return ''; if (sec < 50) return '大约还要 ' + Math.max(5, Math.round(sec / 5) * 5) + ' 秒'; var m = Math.round(sec / 60); return m < 60 ? '大约还要 ' + m + ' 分钟' : '大约还要 ' + (sec / 3600).toFixed(1) + ' 小时'; }
  function clock(sec) { if (!isFinite(sec)) return ''; var s = Math.round(sec), h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : String(m)) + ':' + String(s % 60).padStart(2, '0'); }
  // 等主进程转：在干什么、转到百分之几、大概还要多久、「不转了」。长视频先转好的开头一段一好就先放（follow 接着等整条），不用等整条转完。
  // 中途关了预览（alive 不成立）或者点了「不转了」，叫主进程停下
  // 显卡编码都起不来、改用处理器转的时候（主进程给 cpu: true）多说的一句；还有处理器也转不成时的那句。
  // 字原样给用户看
  var TXT = {
    cpu: '用显卡转换这段视频没成功，已自动改用处理器。等待可能较长，电脑可能暂时变慢。',
    cantConvert: '连处理器也没完成转换，你可以试着用其他程序打开原视频。'
  };
  async function wait(r, info, ctx) {
    var kind = r.kind || EXT[info.ext] || 'video', box = el('div', 'fx-conv'), bar = el('div', 'fx-bar'), fill = el('i'), pct = el('div', 'fx-pct');
    var quick = r.how === 'remux', cancelled = false;
    box.append(el('div', 'fx-conv-t', quick ? '正在准备' + WHAT[kind] : '正在把' + WHAT[kind] + '转成软件能放的样子'),
      el('div', 'fx-conv-w', quick ? '只换一下外壳，画面不动，很快就好。' : '这种格式软件里不能直接放，先用显卡转一份（只在这台电脑上转一次，原文件不动）。' + (kind === 'video' ? '长视频先转开头一分钟，转好就先放。' : '')));
    var cpuNote = el('div', 'fx-conv-cpu'); cpuNote.hidden = true;
    bar.append(fill); box.append(bar, pct, cpuNote);
    bar.setAttribute('role', 'progressbar'); bar.setAttribute('aria-valuemin', '0'); bar.setAttribute('aria-valuemax', '100');
    var stop = el('button', 'btn sm', '不转了'); stop.type = 'button'; stop.title = '停下，不在软件里看了（关掉预览也会停）';
    stop.onclick = function () { cancelled = true; ctx.stop(r.key); };
    var reveal = el('button', 'btn sm', '打开所在文件夹'); reveal.type = 'button';
    reveal.onclick = function () { api.preview('reveal', {folder: ctx.folder, rel: ctx.rel}).catch(function () {}); };
    var row = el('div', 'fx-conv-acts'); row.append(stop, reveal); box.append(row);
    ctx.body.className = 'pv-body pv-k-note'; ctx.body.replaceChildren(box);
    var show = function (s) {
      var n = Math.max(0, Math.min(100, s.pct || 0)); fill.style.width = n + '%'; bar.setAttribute('aria-valuenow', String(n));
      pct.textContent = s.state === 'queued' ? '排着队，前面还有别的在转' : !n ? '正在准备…' : n + '%' + (s.eta ? '，' + left(s.eta) : '');
      if (s.cpu && cpuNote.hidden) { cpuNote.textContent = TXT.cpu; cpuNote.hidden = false; }
    };
    var s = r, restarted = false;
    for (;;) {
      if (cancelled) { ctx.note(kind, '没有转', '这个' + (kind === 'audio' ? '声音' : kind === 'image' ? '图' : '视频') + '没在软件里转，可以用其他程序打开它。', true); return false; }
      if (!ctx.alive()) { ctx.stop(r.key); return false; }
      show(s);
      if (s.state === 'done' && s.url) return {kind: s.kind || kind, url: s.url, converted: true};
      if (s.head && s.head.state === 'done' && s.head.url && s.state !== 'failed') {
        var key = r.key, seconds = s.head.seconds || 60;
        return {kind: 'video', url: s.head.url, converted: true, onMedia: function (m) { follow(m, key, ctx, seconds); }};
      }
      if (s.state === 'failed') {
        ctx.note(kind, WHAT[kind] + '在软件里放不了', s.why === 'gpu' ? TXT.cantConvert : '这个文件读不出来，可能坏了，也可能还没生成完。过一会儿再试，或者用其他程序打开。', true);
        return false;
      }
      if (s.state === 'gone' || s.state === 'stopped') {
        if (restarted) return null; restarted = true;
        try { s = await api.files('plan', {folder: ctx.folder, rel: ctx.rel, force: !!ctx.force, request: ctx.request}); } catch (e) { return null; }
        if (!s || !s.key) return null; r = s; continue;
      }
      await new Promise(function (ok) { setTimeout(ok, 400); });
      if (!ctx.alive() || cancelled) continue;
      try { s = await api.files('state', {folder: ctx.folder, key: r.key}); } catch (e) { s = {state: 'gone'}; }
    }
  }
  // 先放的是开头一段：播放器下面一条字说整条还在转、转到哪、大概多久；整条转好了换上，接着放到的地方。关了预览就停
  function follow(m, key, ctx, seconds) {
    var line = el('div', 'fx-partial'); line.setAttribute('role', 'status');
    var place = function () { if (!line.isConnected && m.parentElement) m.parentElement.insertBefore(line, m.nextSibling); };
    setTimeout(place, 0);
    var say = function (s) {
      var n = Math.max(0, Math.min(99, s.pct || 0)), end = m.ended || (m.duration && m.currentTime >= m.duration - 0.3);
      line.textContent = (end ? '开头这 ' + Math.round(seconds / 60) + ' 分钟放完了，后面还在转' : '先放开头 ' + Math.round(seconds / 60) + ' 分钟，整条还在转') + '（' + n + '%' + (s.eta ? '，' + left(s.eta) : '') + '），转好会自己接上。';
    };
    var tick = async function () {
      if (!ctx.alive()) { ctx.stop(key); return; }
      var s; try { s = await api.files('state', {folder: ctx.folder, key: key}); } catch (e) { s = {state: 'gone'}; }
      if (!ctx.alive()) { ctx.stop(key); return; }
      if (s.state === 'done' && s.url) {
        var t = m.currentTime, playing = !m.paused && !m.ended, meta = document.querySelector('.pv .pv-meta'), old = clock(m.duration);
        m.onloadedmetadata = null;
        m.addEventListener('loadedmetadata', function () {
          if (!ctx.alive()) return;
          try { m.currentTime = Math.min(t, (m.duration || t) - 0.1); } catch (e) {}
          if (meta && old && meta.textContent.slice(-old.length) === old) meta.textContent = meta.textContent.slice(0, -old.length) + clock(m.duration);
          if (playing) m.play().catch(function () {});
        }, {once: true});
        m.src = s.url; line.remove(); return;
      }
      if (s.state === 'failed' || s.state === 'gone' || s.state === 'stopped') { line.textContent = '后面的部分没转成，只能看开头这一段。可以用其他程序打开看整条。'; return; }
      place(); say(s); setTimeout(tick, 1000);
    };
    tick();
  }

  // ---- 右键多两项 ----
  function cutReady() { var C = root.CutPage; try { return !!(C && C.state && C.state().on && C.act && C.act.addMedia); } catch (e) { return false; } }
  function more(items, rel, o, at, here) {
    var add = [];
    if (!o.dir && CUT[extOf(rel)] && cutReady()) add.push(['加到时间线最后', I.timeline, here(function () { toTimeline(rel, CUT[extOf(rel)]); }), '在剪辑页里接在时间线最后面']);
    if (!o.dir || rel.indexOf('/') > 0) add.push(['改名', I.rename, here(function () { renameBox(rel, !!o.dir, at); })]);
    if (!add.length) return;
    var i = items.indexOf('-'); if (i < 0) { items.push.apply(items, add); return; }
    items.splice.apply(items, [i, 0].concat(add));
  }
  async function toTimeline(rel, kind) {
    var C = root.CutPage, f = folder(); if (!C || !f) return;
    if (root.PreviewUI) root.PreviewUI.close(); if (opt.closeExplorer) opt.closeExplorer();
    try {
      await C.open();
      if (folder() !== f) return;
      var st = C.state(); if (!st.doc) return toast('剪辑页里还没有打开的一集，先新建一集再加。');
      var end = root.CutModel && root.CutModel.duration ? root.CutModel.duration(st.doc) : 0;
      await C.act.addMedia({rel: rel, kind: kind}, end, null);
    } catch (e) { toast('没加上：' + plain(e)); }
  }
  var toastEl = null, toastTimer = 0;
  function toast(words) {
    if (!toastEl) { toastEl = el('div', 'pv-toast hidden'); toastEl.setAttribute('role', 'alert'); document.body.append(toastEl); }
    toastEl.textContent = words; toastEl.classList.remove('hidden'); clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.add('hidden'); }, 5000);
  }

  // 改名：一个小框。文件只改扩展名前面的部分（扩展名照写在后面，改不了）；改好了文件栏、大窗口自己会重列
  var boxEl = null;
  function renameBox(rel, dir, at) {
    if (boxEl) boxEl.remove();
    var name = rel.split('/').pop(), e = dir ? '' : extOf(name), stem = e ? name.slice(0, -(e.length + 1)) : name, from = document.activeElement;
    var layer = el('div', 'fx-dlg-layer'), dlg = el('div', 'fx-dlg'); dlg.setAttribute('role', 'dialog'); dlg.setAttribute('aria-modal', 'true'); dlg.setAttribute('aria-label', '改名');
    var input = el('input', 'fx-in'); input.value = stem; input.spellcheck = false; input.setAttribute('aria-label', '新名字');
    var line = el('div', 'fx-dlg-line'); line.append(input); if (e) line.append(el('span', 'fx-ext', '.' + e));
    var err = el('div', 'fx-err'); err.setAttribute('role', 'alert');
    var ok = el('button', 'btn sm accent', '改名'), no = el('button', 'btn sm', '取消'); ok.type = no.type = 'button';
    var acts = el('div', 'fx-dlg-acts'); acts.append(no, ok);
    dlg.append(el('div', 'fx-dlg-t', '给「' + name + '」改名'), line, el('div', 'fx-dlg-w', '对话里、时间线里写着旧名字的地方，改名以后会找不到它。'), err, acts);
    layer.append(dlg); document.body.append(layer); boxEl = layer;
    var shut = function () { layer.remove(); if (boxEl === layer) boxEl = null; if (from && from.isConnected && from.focus) from.focus(); };
    var go = async function () {
      var v = input.value.trim(), full = e ? v + '.' + e : v; if (!v) { err.textContent = '名字不能是空的。'; return; }
      if (folder() !== at) return shut();
      ok.disabled = true;
      if (root.PreviewUI && root.PreviewUI.state && (root.PreviewUI.state() || {}).rel === rel) root.PreviewUI.close();   // 预览开着这个文件时 Windows 不让改
      try { var r = await api.files('rename', {folder: at, rel: rel, name: full}); shut(); if (opt.renamed) opt.renamed(rel, r && r.rel); }
      catch (x) { ok.disabled = false; err.textContent = plain(x); input.focus(); }
    };
    ok.onclick = go; no.onclick = shut;
    layer.addEventListener('mousedown', function (ev) { if (ev.target === layer) shut(); });
    dlg.addEventListener('keydown', function (ev) { if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); shut(); } else if (ev.key === 'Enter' && ev.target === input) { ev.preventDefault(); go(); } });
    input.focus(); input.select();
  }

  // renderer.js 挂上：api、当前项目；把「怎么放」和右键多的几项交给预览
  function attach(o) {
    api = o.api; opt = o || {};
    var P = o.preview || root.PreviewUI; if (P && P.use) P.use({play: {wants: wants, prepare: prepare}, more: more});
  }
  root.FilesPlay = {attach: attach, wants: wants, more: more, kindOf: function (rel) { return EXT[extOf(rel)] || null; }, toTimeline: toTimeline, rename: renameBox, ICONS: I};
})(typeof window === 'undefined' ? globalThis : window);
