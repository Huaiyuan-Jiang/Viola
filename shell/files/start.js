/* 空项目的第一屏（对话还没开始时中间那一块）：看项目里已经有什么素材，照着说下一步、给能直接用的例子。
   照项目里已有的素材说话：不一律叫人先加素材，例子也不一律说视频。
   分两种：
   还没有素材：照旧一句话、一个「添加素材」、两句例子；
   有了：写清加了几段录音、几份文稿、几个视频、几张图，在哪个文件夹，「再加素材」变成次要的按钮，例子换成照这些素材能说的话。
   素材从资源管理器的列一层（creator.files('list')，只列项目里、不跟链接）数：最上一层和往下两层，点开头的不算。
   开着这一屏时每 2 秒看一眼（只在看得见时），加进来的素材马上反映出来。 */
(function (root) {
  'use strict';
  var api = null, opt = {}, host = null, at = null, sig = '', busy = false, beat = false, lastAt = 0;
  var EX = {
    none: ['帮我剪一个 30 秒左右的精华', '给这个视频加上字幕'],
    video: ['帮我剪一个 30 秒左右的精华', '给这个视频加上字幕', '做一个适合发抖音的竖屏版'],
    audioText: ['用这段录音和文稿做一条带字幕的竖屏视频', '把录音里说错、重复的地方剪掉，配上字幕'],
    audio: ['把这段录音做成带字幕的竖屏视频', '把录音里说错、重复的地方剪掉'],
    imageText: ['用这些图和这份文稿做一条配音解说视频', '照文稿给这些图排好顺序，配上字幕'],
    text: ['照这份文稿做一条配音解说视频', '先把这份文稿改成好念的口播稿'],
    image: ['用这些图做一条配音解说视频', '把这些图排成一条带字幕的竖屏视频']
  };
  var TIP = '录音、视频、图片、文稿、字幕都能加，可以一次选好几份，也可以直接拖进这个窗口';
  var DOC = {txt: 1, md: 1, doc: 1, docx: 1, pdf: 1, srt: 1, ass: 1, vtt: 1, lrc: 1, rtf: 1};
  var SKIP = {'时间线': 1, '导出': 1, '交付': 1, '后期': 1, '白模': 1, 'node_modules': 1};   // 软件和成员做出来的东西，不算用户加的素材
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function kindOf(name) {
    var m = /\.([^./\\]+)$/.exec(name || ''), e = m ? m[1].toLowerCase() : '';
    if (DOC[e]) return 'text';
    var k = root.FilesPanel && root.FilesPanel.kindOf ? root.FilesPanel.kindOf({name: name}) : 'file';
    if (k === 'file' && root.FilesPlay) k = root.FilesPlay.kindOf(name) || 'file';
    return k === 'video' || k === 'audio' || k === 'image' ? k : null;
  }
  function examples(c) {
    if (c.video) return EX.video;
    if (c.audio && c.text) return EX.audioText;
    if (c.audio) return EX.audio;
    if (c.image && c.text) return EX.imageText;
    if (c.text) return EX.text;
    if (c.image) return EX.image;
    return EX.none;
  }
  // 数项目里的素材：最上一层和往下两层，最多看 40 个文件夹
  async function scan(folder) {
    var c = {video: 0, audio: 0, image: 0, text: 0}, where = {}, queue = [['', 0]], looked = 0;
    while (queue.length && looked < 40) {
      var q = queue.shift(), r; looked++;
      try { r = await api.files('list', {folder: folder, rel: q[0], auto: true}); } catch (e) { continue; }
      (r.items || []).forEach(function (it) {
        if (it.dir) { if (q[1] < 2 && !SKIP[it.name] && !(root.CreatorMac && !q[0] && it.name === '原片备份')) queue.push([it.path, q[1] + 1]); return; }
        var k = kindOf(it.name); if (!k) return;
        c[k]++; var top = it.path.indexOf('/') > 0 ? it.path.split('/')[0] : ''; where[top] = (where[top] || 0) + 1;
      });
    }
    return {count: c, where: Object.keys(where).sort(function (a, b) { return where[b] - where[a]; })};
  }
  function words(c) {
    var out = [];
    if (c.audio) out.push(c.audio + ' 段录音');
    if (c.video) out.push(c.video + ' 个视频');
    if (c.text) out.push(c.text + ' 份文稿');
    if (c.image) out.push(c.image + ' 张图');
    return out.join('、');
  }
  function chips(list) {
    var ex = el('div', 'start-ex');
    list.forEach(function (t) {
      var b = el('button', 'start-chip', t); b.type = 'button';
      b.onclick = function () { if (opt.put) opt.put(t); };
      ex.append(b);
    });
    return ex;
  }
  function paint(found) {
    var c = found && found.count, has = c && (c.video || c.audio || c.image || c.text);   // 数过了、一样素材都没有，照还没加素材画（不写「再加素材」）
    var add = el('button', has ? 'btn' : 'btn accent', has ? '再加素材' : '添加素材'); add.type = 'button'; add.id = 'start-add';
    add.onclick = function () { if (opt.pick) opt.pick(); };
    if (!has) { host.replaceChildren(el('div', 'start-h', '在下面说想怎么做。还没放素材的话，先点「添加素材」'), add, el('div', 'start-tip', TIP), chips(EX.none)); return; }
    var place = found.where.filter(Boolean).slice(0, 2).map(function (w) { return '「' + w + '」'; }).join('、');
    host.replaceChildren(
      el('div', 'start-h', '已经加了 ' + words(c) + '。在下面写想做成什么样，发给Viola'),
      el('div', 'start-tip start-where', place ? '都在右边「文件」里的' + place + '，点一下能在软件里看' : '都在右边「文件」里，点一下能在软件里看'),
      chips(examples(c)), add);
  }
  async function refresh() {
    if (!host || busy || !api || !api.files) return;
    var f = opt.folder ? opt.folder() : null; if (!f || f !== at) return;
    if (Date.now() - lastAt < 1500) return;   // 页面一秒重画好几次时不跟着数
    busy = true; lastAt = Date.now();
    try {
      var found = await scan(f);
      if (f !== at || !host.isConnected) return;
      var s = JSON.stringify(found);
      if (s !== sig) { sig = s; paint(found); }
    } finally { busy = false; }
  }
  // renderer.js 的 drawStart 交过来：先照「还没有素材」画，再去数；换了项目重数
  function draw(box, o) {
    host = box; opt = o || opt; api = opt.api || api;
    var f = opt.folder ? opt.folder() : null;
    if (f !== at || !box.firstChild) { at = f; sig = ''; lastAt = 0; paint(null); }
    refresh();
    if (!beat) {
      beat = true;
      var every = typeof CreatorBeat !== 'undefined' ? function (ms, fn) { return CreatorBeat.every(ms, fn); } : function (ms, fn) { return setInterval(fn, ms); };
      every(2000, function () { if (host && host.isConnected && !host.classList.contains('hidden') && document.visibilityState !== 'hidden') refresh(); });
    }
  }
  root.FilesStart = {draw: draw, examples: examples, words: words, TIP: TIP, _scan: scan};
})(typeof window === 'undefined' ? globalThis : window);
