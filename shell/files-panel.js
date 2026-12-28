/* 项目页右边的资源管理器、说话框里打 @ 找文件、发出去的话里指的文件现在还在不在。
   指过去，不复制：放进话里的是 @「相对项目文件夹的路径」，AI 在项目文件夹里按这个路径读原文件。
   数据全走桥接（list、find、refs），这里不读文件；文件夹变没变看快照的 tree（展开过的文件夹的修改时间）。 */
(function (root) {
  'use strict';
  var api = null, host = null, note = null, prompt = null, menu = null, about = null, openVideo = null, recut = null;
  var seatNames = null;   // seatNames()：{席位: 名字}，来历卡上「#3（口播精剪）」用
  var members = null, pickMember = null;   // members()：能 @ 的成员 [{seat, name, plain}]；pickMember(席位)：选了一位，这句只对它说。plain（Viola）：不 @ 也是给它的，选了只当普通的提到
  var folder = null, folderNow = null, open = new Map(), expanded = new Set(['']);
  // 在软件里看文件（preview-ui.js 挂上 usePreview）：有它时点文件就在软件里看，右键出菜单（提到说话框、边看边记、资源管理器、默认应用）；没挂上照旧
  var preview = null, fileMenu = null, linkify = null, TIP = '\n点一下在软件里看，右键有更多操作';
  function usePreview(o) { preview = o && typeof o.open === 'function' ? o.open : null; fileMenu = o && typeof o.menu === 'function' ? o.menu : null; linkify = o && typeof o.links === 'function' ? o.links : null; if (host && space) { clearRows(); draw(); } }

  // 每行前面一个小方块：看得出是文件夹、视频、图片、音频、文字还是别的。图片和视频滚到眼前时再去要缩略图（主进程的 thumbs.cjs，
  // 在没有窗口的辅助进程里取，不写进项目文件夹；只给画出来的行要），取不到就一直是图标，同一个文件没改过不再要。图标单色，不做彩色方块。
  var EXT = {
    video: 'mp4 mov mkv avi webm m4v wmv flv mts m2ts ts mxf 3gp mpg mpeg',
    image: 'jpg jpeg png gif webp bmp tif tiff heic heif avif jfif svg psd',
    audio: 'mp3 wav m4a aac flac ogg opus wma aif aiff',
    text: 'txt md srt ass vtt lrc json csv doc docx pdf rtf xml yaml yml'
  };
  var KIND_OF = {};
  Object.keys(EXT).forEach(function (k) { EXT[k].split(' ').forEach(function (e) { KIND_OF[e] = k; }); });
  var THUMB = {video: 1, image: 1};
  var WORD = {dir: '文件夹', video: '视频', image: '图片', audio: '音频', text: '文字', file: '文件'};
  function kindOf(it) { if (it.dir) return 'dir'; var m = /\.([^.\/]+)$/.exec(it.name || it.path || ''); return (m && KIND_OF[m[1].toLowerCase()]) || 'file'; }
  // 文件夹、文字用界面原有的 Fluent 图标；视频、音频取同一套 Fluent 图标（MIT）；图片和普通文件是自己画的线条图标。
  var SVG = {
    video: '<svg viewBox="0 0 20 20"><path d="M8.77 7.08A.5.5 0 0 0 8 7.5v5.15a.5.5 0 0 0 .78.42l4-2.65a.5.5 0 0 0-.01-.84zM4.5 3A2.5 2.5 0 0 0 2 5.5v9A2.5 2.5 0 0 0 4.5 17h11a2.5 2.5 0 0 0 2.5-2.5v-9A2.5 2.5 0 0 0 15.5 3zM3 5.5C3 4.67 3.67 4 4.5 4h11c.83 0 1.5.67 1.5 1.5v9c0 .83-.67 1.5-1.5 1.5h-11A1.5 1.5 0 0 1 3 14.5z"/></svg>',
    audio: '<svg viewBox="0 0 20 20"><path d="M14.7 2.23a1 1 0 0 1 1.3.95V13.5a2.5 2.5 0 1 1-1-2V6.18L8 8.37v7.13a2.5 2.5 0 1 1-1-2V5.37a1 1 0 0 1 .7-.96zM8 7.32l7-2.19V3.18L8 5.37zM5.5 14a1.5 1.5 0 1 0 0 3 1.5 1.5 0 0 0 0-3m6.5-.5a1.5 1.5 0 1 0 3 0 1.5 1.5 0 0 0-3 0"/></svg>',
    image: '<svg viewBox="0 0 20 20" class="line"><rect x="3.5" y="4.5" width="13" height="11" rx="2"/><circle cx="12.75" cy="8.25" r="1.25"/><path d="M3.8 13.7l3.5-3.5a1 1 0 0 1 1.4 0l4.8 4.8M11.4 12.6l1.1-1.1a1 1 0 0 1 1.4 0l2.4 2.4"/></svg>',
    file: '<svg viewBox="0 0 20 20" class="line"><path d="M6 2.5h4.6c.27 0 .52.1.7.3l3.9 3.9c.2.18.3.43.3.7V16a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 16V4A1.5 1.5 0 0 1 6 2.5z"/><path d="M10.5 2.5V6c0 .55.45 1 1 1h4"/></svg>'
  };
  function iconSvg(kind) {
    var I = root.ICONS || {};
    return kind === 'dir' ? (I.folder_20_regular || SVG.file) : kind === 'text' ? (I.document_text_20_regular || SVG.file) : SVG[kind] || SVG.file;
  }
  var thumbs = new Map(), retried = new Set(), wanted = [], pumping = false;
  function thumbKey(it) { return it.path + '|' + it.size + '|' + it.mtime; }
  function showThumb(slot, url, key, it) {
    var img = document.createElement('img'); img.alt = ''; img.decoding = 'async'; img.draggable = false;
    img.onload = function () { slot.classList.add('has-thumb'); };
    img.onerror = function () {
      img.remove(); slot.classList.remove('has-thumb'); slot.innerHTML = iconSvg(slot.dataset.kind);
      // 主进程那边的小图被挤掉了（只留最近几百张）：再要一次；还不行就一直用图标。
      if (!retried.has(key)) { retried.add(key); thumbs.delete(key); want(slot, it); } else thumbs.set(key, false);
    };
    img.src = url; slot.replaceChildren(img);
  }
  function want(slot, it) {
    var key = thumbKey(it), got = thumbs.get(key);
    if (typeof got === 'string') return showThumb(slot, got, key, it);
    if (got === false || got === 'wait') return;
    thumbs.set(key, 'wait'); wanted.push([slot, it, key]); Promise.resolve().then(pump);   // 等这一轮画完、行已经放进页面再开始要
  }
  // 一次只要一张，按滚到眼前的先后；切了项目就丢掉没要完的。
  async function pump() {
    if (pumping) return; pumping = true;
    try {
      while (wanted.length) {
        var job = wanted.shift(), at = folder, url = null;
        if (!job[0].isConnected && !(host && host.querySelector('.fp-ic[data-key="' + CSS.escape(job[2]) + '"]'))) { thumbs.delete(job[2]); continue; }
        try { url = await api.thumb(job[1].path); } catch (e) { url = null; }
        if (at !== folder) continue;
        thumbs.set(job[2], url || false);
        var live = job[0].isConnected ? job[0] : host && host.querySelector('.fp-ic[data-key="' + CSS.escape(job[2]) + '"]');
        if (url && live) showThumb(live, url, job[2], job[1]);
      }
    } finally { pumping = false; }
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function size(n) { return n == null ? '' : n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(0) + ' KB' : n < 1073741824 ? (n / 1048576).toFixed(1) + ' MB' : (n / 1073741824).toFixed(1) + ' GB'; }

  // 一页一页地列：桥接每页一千项，整个文件夹先排好序。重列时把原来列到的条数都拿回来，不缩回第一页。
  // 等桥接回话的时候换了项目，或者同一个文件夹后来又列了一次：这批过期了，不要，返回 null
  var listed = new Map();   // 项目加文件夹 -> 最近一次列表请求的序号
  // 下一页从哪接：桥接给了扫到哪（next_offset，跳过读不了的条目也往前走）就用它；老桥接没有这一项退回已拿到的条数
  function nextOf(r, from) { var n = r && r.next_offset; return typeof n === 'number' && isFinite(n) && n > from ? n : from + (r && r.items ? r.items.length : 0); }
  // 重列一个文件夹时按原来看到的页数一次要齐（每页 PAGE 项，一次最多 PAGES 页，和桥接的上限一样）：原来一页一问，每问一次桥接就把整个文件夹列一遍、排一遍序，
  // AI 往展开着的大文件夹里写文件时每秒要列好几遍。要到的项和一页一页要的一样多。
  var PAGE = 1000, PAGES = 5;
  async function load(rel, keep) {
    var at = folder, key = folder + '|' + rel, mine = (listed.get(key) || 0) + 1, items = [], r = null, off = 0, was, stamp, retries = 0;
    listed.set(key, mine);
    do { was = off; r = await api.list(rel, off, Math.min(PAGES, Math.max(1, Math.ceil(((keep || 1) - items.length) / PAGE))) * PAGE);
      if (off && r.stamp !== stamp) {
        if (++retries > 2 || listed.get(key) !== mine) return null;
        items = []; off = 0; was = -1; continue;
      }
      stamp = r.stamp; items = items.concat(r.items); off = nextOf(r, off);
    } while (!off && was === -1 || items.length < (keep || 1) && r.more > 0 && off > was);
    if (at !== folder || listed.get(key) !== mine) return null;
    var got = {path: r.path, items: items, next: off, total: r.total != null ? r.total : items.length + (r.more || 0), stamp: r.stamp};
    open.set(got.path, got); return got;
  }
  // 在途的「再显示」按「项目|文件夹|从哪接」记一次：同一页重画后再点，接着等那一次，不重复发请求、不双份追加
  // 键里还带着第几次切项目（epoch）：A 项目的一页还在路上时切到 B 再切回 A，回来的 A 是新的一轮，不接着等上一轮那次
  var paging = new Map(), epoch = 0;
  function loadMore(rel) {
    var cur = open.get(rel); if (!cur) return Promise.resolve();
    var from = cur.next != null ? cur.next : cur.items.length, key = epoch + '|' + folder + '|' + rel + '|' + from;
    if (!paging.has(key)) { var p = more(rel, cur, from, epoch).finally(function () { if (paging.get(key) === p) paging.delete(key); }); paging.set(key, p); }
    return paging.get(key);
  }
  async function more(rel, cur, from, atEpoch) {
    var at = folder, r = await api.list(rel, from);
    if (atEpoch !== epoch || at !== folder || open.get(rel) !== cur || (cur.next != null ? cur.next : cur.items.length) !== from) return;   // 切过项目，或别处已经接过这一页
    if (cur.stamp !== r.stamp || (cur.total != null && r.total != null && cur.total !== r.total)) {
      if (await load(rel, cur.items.length + r.items.length)) draw();
      return;
    }
    cur.items = cur.items.concat(r.items); cur.next = nextOf(r, from); cur.total = r.total; cur.stamp = r.stamp; draw();
  }

  // ---- 来历卡：点开一个文件，如果它带着来历（生成模型、提示词、参考素材、审片意见、入选状态……），右边栏换成这张卡 ----
  // 数据走桥接 creator.assetLineage({folder, rel})，没有来历、桥接没有这一项、读失败，都什么也不换：点文件照旧是在说话框里提到它。
  // 画在 index.html 里现成的 #side-about（#about-hd 标题、#about-rows 内容）；画出来时右边栏的文件列表先收起，「文件」返回键收起这张卡。
  var lineAsked = 0, lineRel = '', lineOpen = false, lineBound = false, lineGuard = null;
  function dom(id) { return typeof document !== 'undefined' && document.getElementById ? document.getElementById(id) : null; }
  function textOf(x) {
    if (x == null) return '';
    if (typeof x === 'string') return x.trim();
    if (typeof x === 'number' || typeof x === 'boolean') return String(x);
    return typeof x === 'object' ? String(x.text || x.name || x.rel || x.path || x.label || x.note || '').trim() : '';
  }
  function listOf(v) { return Array.isArray(v) ? v : v == null || v === '' ? [] : [v]; }
  function clock(t) { var n = Math.max(0, Math.round((Number(t) || 0) * 1000)), m = Math.floor(n / 60000), s = (n % 60000) / 1000; return String(m).padStart(2, '0') + ':' + s.toFixed(3).padStart(6, '0'); }
  // 审片意见：看片页记的条目（有时间的写在前面，是一段的写起点–终点），或者一句话
  function reviewText(x) {
    if (x && typeof x === 'object' && typeof x.t === 'number') return clock(x.t) + (typeof x.end_t === 'number' && x.end_t > x.t ? '–' + clock(x.end_t) : '') + ' ' + textOf(x.text || x.note);
    return textOf(x);
  }
  // 记录文件：素材插件给的是 {文件名: 内容}，只列真有的文件名；空对象当没有，不写字面上的「有」
  function sidecarNames(v) {
    if (typeof v === 'string') return v.trim() ? [v.trim()] : [];
    if (Array.isArray(v)) return v.map(textOf).filter(Boolean);
    return v && typeof v === 'object' ? Object.keys(v).filter(function (k) { return k.trim(); }) : [];
  }
  // 哪几件活改过它：插件给的是 [{job, seat, model, status}]，写成「#3（口播精剪）」；老样子的一句话照写
  function jobText(j, names) {
    if (j && typeof j === 'object' && (j.job != null || j.seat)) {
      var seat = typeof j.seat === 'string' ? j.seat : '', who = seat && names && names[seat] ? names[seat] : seat;
      return (j.job != null ? '#' + String(j.job) : '') + (who ? '（' + who + '）' : '');
    }
    return textOf(j);
  }
  function hasLineage(r) {
    return !!r && r.ok !== false && r.exists !== false && !!(textOf(r.model) || textOf(r.prompt) || listOf(r.refs).length || listOf(r.reviews).length || r.picked === true || r.picked === false ||
      listOf(r.notes).length || listOf(r.jobs).length || sidecarNames(r.sidecar).length);
  }
  function lrow(dl, label, value) { dl.append(el('dt', null, label)); var dd = el('dd'); if (typeof value === 'string') dd.textContent = value; else dd.append(value); dl.append(dd); }
  function bullets(items, cls) { var ul = el('ul', cls); items.forEach(function (t) { var li = el('li', 'fa-ref'); li.append(el('span', 'fa-ref-name', t)); ul.append(li); }); return ul; }
  function drawLineage(rel, r) {
    var head = dom('about-hd'), rows = dom('about-rows'); if (!head || !rows) return false;
    head.replaceChildren(el('b', 'mn', rel.slice(rel.lastIndexOf('/') + 1)), el('span', 'mstate', '这个文件的来历'));
    var dl = el('dl', 'fa-rows fa-lineage'), refs = listOf(r.refs).map(textOf).filter(Boolean), reviews = listOf(r.reviews).map(reviewText).filter(Boolean);
    lrow(dl, '生成模型', textOf(r.model) || '记录里没写');
    lrow(dl, '提示词', el('div', 'fa-prompt', textOf(r.prompt) || '记录里没写'));
    lrow(dl, '参考素材', refs.length ? bullets(refs, 'fa-refs') : '没有');
    lrow(dl, '审片意见', reviews.length ? bullets(reviews, 'fa-refs fa-reviews') : '还没有');
    var state = r.picked === true ? ['on', '已入选'] : r.picked === false ? ['off', '未入选'] : ['none', '未标记'];   // 入选状态：真、假、没标过
    var pill = el('span', 'fa-pill ' + state[0], state[1]); pill.dataset.picked = String(r.picked === true ? true : r.picked === false ? false : null); lrow(dl, '入选状态', pill);
    var names = typeof seatNames === 'function' ? seatNames() || {} : {};
    var notes = listOf(r.notes).map(textOf).filter(Boolean), jobs = listOf(r.jobs).map(function (j) { return jobText(j, names); }).filter(Boolean), side = sidecarNames(r.sidecar);
    if (notes.length) lrow(dl, '备注', el('div', 'fa-prompt', notes.join('\n')));
    if (jobs.length) lrow(dl, '任务号', jobs.join('、'));
    if (side.length) lrow(dl, '记录文件', side.join('、'));
    rows.replaceChildren(dl); if (linkify) linkify(dl);   // 参考素材、提示词里写到的项目里的文件也能点（preview-ui.js）
    return true;
  }
  function openLineage(rel) {
    var a = dom('side-about'), m = dom('side-members'); if (!a) return;
    lineRel = rel; lineOpen = true; a.classList.remove('hidden'); if (m) m.classList.add('hidden');
    // renderer 每次重画成员栏都会按自己的状态摆文件列表；这张卡开着时盯着它，列表被摆出来就再收起
    if (m && !lineGuard && typeof MutationObserver === 'function') { lineGuard = new MutationObserver(function () { if (lineOpen && !m.classList.contains('hidden')) m.classList.add('hidden'); }); lineGuard.observe(m, {attributes: true, attributeFilter: ['class']}); }
    if (!lineBound) {
      var back = dom('about-back'), men = dom('about-mention'), opn = dom('about-open'); if (!back) return;
      lineBound = true;   // 用 addEventListener 加：gen-ui.js 自己的 onclick 在没有它的来历开着时什么也不做，两边互不抢
      back.addEventListener('click', closeLineage);
      if (men) men.addEventListener('click', function () { if (lineOpen) { var r = lineRel; closeLineage(); insert(r); } });
      if (opn) opn.addEventListener('click', function () { if (lineOpen && api && api.openFile) api.openFile(lineRel).catch(function () {}); });
    }
  }
  function closeLineage() {
    lineAsked++; if (!lineOpen) return; lineOpen = false;
    if (lineGuard) { lineGuard.disconnect(); lineGuard = null; }
    var a = dom('side-about'), m = dom('side-members'), log = dom('side-log'); if (a) a.classList.add('hidden');
    if (m && !(log && !log.classList.contains('hidden'))) m.classList.remove('hidden');
  }
  async function showLineage(rel) {
    var mine = ++lineAsked, at = folder;
    if (!api || typeof api.assetLineage !== 'function' || !at || !rel) return false;
    var r = null; try { r = await api.assetLineage({folder: at, rel: rel}); } catch (e) { r = null; }
    if (mine !== lineAsked || at !== folder) return null;   // 已经点了别的、换了项目：这次的不算（null 和「没有来历」分开）
    if (!hasLineage(r) || !drawLineage(rel, r)) return false;
    openLineage(rel); return true;
  }
  // 点一个文件：有来历就打开来历卡，卡上有「在说话框里提到它」，不再同时往说话框里塞 @「…」；确定没有来历才放进说话框
  function lookup(rel) { showLineage(rel).then(function (shown) { if (shown === false) insert(rel); }, function () { insert(rel); }); }

  // 话里怎么指一个文件：@「相对路径」。名字里带」的（比如「訪談」第一段.mp4）也这样写：核心读到第一个之后在项目里找得到东西的 」（见下面 refsIn）。
  // 只有路径超过 400 个字、或者带换行的，@「…」装不下，照原样写路径，AI 照路径读得到。
  function refText(path) { return /\n/.test(path) || path.length > 400 ? path : '@「' + path + '」'; }
  // 一句话里的 @「…」各指哪个文件：[{at, end, path}]。和核心 core/desk/desk.py 的 pointed() 同一条规则：@「 后面 400 个字以内、同一行里，
  // 取到第一个之后在项目里找得到东西的 」；都找不到取到第一个 」。找不找得到由桥接说（refs 回的就是它这样认出来的路径，mark 记进 cuts）；
  // 还没问到时先取「」配得上对的那一个（「訪談」第一段.mp4 这种名字多半如此），问到以后不一样，mark 把那几个小块标成 fref-stale，叫外面重画。
  var cuts = new Map(), cutsFolder = null;   // 一句话 → 桥接认出来的那几个路径（Set）；换项目清掉
  function cutsNow() { var f = shownFolder(); if (f !== cutsFolder) { cuts = new Map(); cutsFolder = f; } return cuts; }
  function refsIn(text) {
    text = String(text == null ? '' : text);
    var out = [], at = 0, known = cutsNow().get(text) || null, i;
    while ((i = text.indexOf('@「', at)) >= 0) {
      var start = i + 2, span = text.slice(start, start + 401).split('\n')[0], first = '', hit = '', opens = 0, shut = 0;
      // 一遍走完：每个「」」前面那一段就是一个候选，边走边数「「」「」」，配平的（或桥接认过的）第一个就是；都不是就用最短的那个。
      // 原来每个候选都切一遍、再各数一遍括号，满是「@「a」」」」」」的长回话（十万字）要一秒多
      for (var k = 0; k < span.length && !hit; k++) {
        var ch = span[k];
        if (k > 0 && ch === '」') { var p = span.slice(0, k); if (!first) first = p; if (known ? known.has(p) : opens === shut) hit = p; }
        if (ch === '「') opens++; else if (ch === '」') shut++;
      }
      var path = hit || first;
      if (path) out.push({at: i, end: start + path.length + 1, path: path});
      at = start + path.length;
    }
    return out;
  }
  // o.tail：加素材、拖进来的文件放在框的最后单独一行，光标留在人写的话那里（@「加进来的素材/…」排在最前面
  // 真正的要求从第一行中间才开始）。最后一行已经全是 @「…」就接在那一行后面。框是空的就先空出第一行给人写。
  var REFS_LINE = /^(@「(?:「[^「」\n]*」|[^「」\n])+」 ?)+$/;
  function insert(path, o) {
    if (o && o.tail) {
      var t = prompt.value.replace(/\s+$/, ''), lines = t.split('\n'), lastLine = lines[lines.length - 1], tok = refText(path);
      if (t.indexOf(tok) >= 0) return;   // 已经在框里了，不重复写
      var caret = prompt.selectionStart == null ? 0 : Math.min(prompt.selectionStart, t.length);
      if (!t) { prompt.value = '\n' + tok; caret = 0; }
      else if (REFS_LINE.test(lastLine)) { if (lines.length === 1) { prompt.value = '\n' + t + ' ' + tok; caret = 0; } else prompt.value = t + ' ' + tok; }
      else { prompt.value = t + '\n' + tok; caret = Math.min(caret, t.length); }
      prompt.focus(); prompt.setSelectionRange(caret, caret);
      prompt.dispatchEvent(new Event('input', {bubbles: true}));
      return;
    }
    // 放进说话框光标处；前后补空格，不和别的字粘在一起
    var v = prompt.value, a = prompt.selectionStart == null ? v.length : prompt.selectionStart, b = prompt.selectionEnd == null ? a : prompt.selectionEnd;
    var token = refText(path);
    var before = v.slice(0, a), after = v.slice(b);
    if (before && !/\s$/.test(before)) token = ' ' + token;
    token += after.startsWith(' ') ? '' : ' ';
    prompt.value = before + token + after;
    var at = (before + token).length; prompt.focus(); prompt.setSelectionRange(at, at);
    prompt.dispatchEvent(new Event('input', {bubbles: true}));
  }

  // 文件列表只画看得见的那几行（每行一样高），行再多也不卡；根目录的东西始终在列表里，往下滚就到。
  // 大文件夹末尾有一行「再列下一批」，每一个文件都够得着；打 @ 搜也能直接找到没列出来的文件。
  // 一行多高只在 style.css 的 --fp-row 定一处：样式的行高和这里算的滚动坐标用同一个数，每次画都现读
  var ROW = 30, rows = [], shown = new Map(), space = null, scheduled = false;
  function rowHeight() { var v = host && typeof getComputedStyle === 'function' ? parseFloat(getComputedStyle(host).getPropertyValue('--fp-row')) : NaN; return v > 0 ? v : 30; }
  // 点开头的文件和文件夹（.creator 里是软件和 AI 的中间文件）不给人看；最外层的视频排最前，自己的素材和成片不被别的挤出视野
  // 正在写的临时文件也不列：
  // 0 字节的视频（还没写进东西，放不了），和 .tmp、.part、.partial、.crdownload 结尾的
  var TEMP = /\.(tmp|part|partial|crdownload)$/i;
  function writing(it) { return !it.dir && (TEMP.test(it.name) || (it.size === 0 && kindOf(it) === 'video')); }
  function visible(listing, top) {
    var list = listing.items.filter(function (it) { return it.name.charAt(0) !== '.' && !writing(it); });
    if (!top) return list;
    var vids = list.filter(function (it) { return !it.dir && kindOf(it) === 'video'; });
    return vids.concat(list.filter(function (it) { return it.dir || kindOf(it) !== 'video'; }));
  }
  function flatten() {
    var out = [];
    (function walk(rel, depth) {
      var listing = open.get(rel); if (!listing) return;
      var list = visible(listing, depth === 0);
      for (var i = 0; i < list.length; i++) {
        var it = list[i]; out.push({it: it, depth: depth, label: labelsOf(listing).get(it.name)});
        if (it.dir && expanded.has(it.path)) walk(it.path, depth + 1);
      }
      // 还剩多少按扫到哪算（跳过的坏条目不算「还有」），老桥接没有游标时按拿到的条数算
      var left = listing.total - (listing.next != null ? listing.next : listing.items.length);
      if (left > 0) out.push({more: rel, depth: depth, left: left});
      // 点开的文件夹里一个能看的都没有：写一行「空的」（不然三角变了方向、下面什么都没有，看着像是没列出来；
      // 系统里多出来的 .片段 这类点开头的是软件自己用的，这里不列，照实说一句）
      else if (depth > 0 && !list.length) out.push({empty: rel, depth: depth, hidden: listing.items.length});
    })('', 0);
    return out;
  }
  // 同一个文件夹里有没有「名字.json」：有的话这个文件可能带着来历记录（gen 插件出的东西就这样记），点它先看来历
  function namesOf(listing) { if (listing.namesFor !== listing.items) { listing.names = new Set(listing.items.map(function (x) { return x.name; })); listing.namesFor = listing.items; } return listing.names; }
  function hasRecord(it) { var i = it.path.lastIndexOf('/'), listing = open.get(i < 0 ? '' : it.path.slice(0, i)); return !!(about && listing && namesOf(listing).has(it.name + '.json')); }
  // 每层缩进 8 像素，第 5 层以后不再加，深处的长名字也留得下地方
  function indent(depth) { return 4 + Math.min(depth, 5) * 8; }
  // 长名字怎么省略。一个名字切成几段，每段要么「一定整段显示」，要么「放不下时可以裁」；地方够时整个名字原样显示。
  // 同一个文件夹里没有别的名字和它最后 8 个字相同：开头（可裁）+ 最后 8 个字（整段）。
  // 有：开头（可裁）+ 它和最像的那个名字第一处不同的地方起 3 个字（整段）+ 中间（可裁，裁了显示「…」）+ 最后 5 个字（整段）。
  // 例如「…文稿A版_最终稿.txt」「…文稿B版_最终稿.txt」放不下时显示成「这是…A版_…稿.txt」「这是…B版_…稿.txt」。
  // 英文数字连成一串的（版本号、镜头号），从这一串的开头起，「v12」「v13」不会只露出「2」「3」。
  // 整个文件夹里最坏情况下看到的碰巧一样的几个（比如「甲方_A机位」「乙方_A机位」，各自最像的是「甲方_B机位」「乙方_B机位」；或者最后 8 个字不同、最后 5 个字相同的），把它们彼此第一处不同的那个字（英文数字连成一串的就是这一串到那个字）也整段显示，直到不一样；只多留这一点，深处默认宽度也放得下。
  var TAIL = 8, WIN = 3, END = 5;
  function common(a, b) { var n = 0, m = Math.min(a.length, b.length); while (n < m && a[n] === b[n]) n++; return n; }
  function back(n, d) { var b = d; while (b > 0 && d - b < 3 && /[A-Za-z0-9]/.test(n[b - 1]) && /[A-Za-z0-9]/.test(n[d] || '')) b--; return b; }
  // 按「一定整段显示」的区间把名字切成段：[[字, 是否一定整段], …]
  function cut(n, keep) {
    var marks = new Array(n.length + 1).fill(false), out = [];
    keep.forEach(function (r) { for (var k = Math.max(0, r[0]); k < Math.min(n.length, r[1]); k++) marks[k] = true; });
    for (var k = 0; k < n.length; k++) { if (out.length && out[out.length - 1][1] === marks[k]) out[out.length - 1][0] += n[k]; else out.push([n[k], marks[k]]); }
    return out;
  }
  // 最坏情况下看得到的：一定整段的段原样，可裁的段在开头算没有、在中间算「…」
  function shownOf(segs) { return segs.map(function (g, k) { return g[1] ? g[0] : k ? '…' : ''; }).join(''); }
  function labelsOf(listing) {
    if (listing.labels && listing.labelsFor === listing.items) return listing.labels;
    var byTail = new Map(), keep = new Map(), labels = new Map();
    listing.items.forEach(function (it) { if (it.name.length > TAIL) { var k = it.name.slice(-TAIL); if (!byTail.has(k)) byTail.set(k, []); byTail.get(k).push(it.name); } });
    byTail.forEach(function (names) {
      // 和哪个名字最像：排好序以后只看前后两个（和所有名字比的最长相同开头，一定出现在相邻的两个之间），几千个也不卡
      var sorted = names.slice().sort();
      sorted.forEach(function (n, k) {
        var d = Math.max(k ? common(n, sorted[k - 1]) : 0, k + 1 < sorted.length ? common(n, sorted[k + 1]) : 0), b = back(n, d);
        keep.set(n, names.length < 2 || b >= n.length - TAIL ? [[n.length - TAIL, n.length]] : [[b, Math.min(b + WIN, n.length - END)], [n.length - END, n.length]]);
      });
    });
    // 整个文件夹一起比：任意两个名字最坏情况下看到的都要不同（最后 8 个字不同的也比，短名字原样显示，也算进去）
    for (var round = 0; round < 60; round++) {
      var seen = new Map();
      listing.items.forEach(function (it) { var n = it.name, key = n;
        if (keep.has(n)) { var segs = cut(n, keep.get(n)); labels.set(n, segs); key = shownOf(segs); }
        if (!seen.has(key)) seen.set(key, []); seen.get(key).push(n); });
      var clashes = []; seen.forEach(function (ns) { if (ns.length > 1) clashes.push(ns); });
      if (!clashes.length) break;
      clashes.forEach(function (ns) {
        // 和碰巧一样的每一个名字第一处不同在哪：排好序后，和第 j 个的相同开头 = 两者之间相邻两个相同开头的最小值，不用两两比字
        // 往两边走时最小值只在变小的地方变，先记下每一格往左、往右第一个更小的在哪，直接跳过去
        var srt = ns.slice().sort(), lcp = [], left = [], right = [], st = [], k, j;
        for (k = 1; k < srt.length; k++) lcp.push(common(srt[k - 1], srt[k]));
        for (k = 0; k < lcp.length; k++) { while (st.length && lcp[st[st.length - 1]] >= lcp[k]) st.pop(); left[k] = st.length ? st[st.length - 1] : -1; st.push(k); }
        for (st = [], k = lcp.length - 1; k >= 0; k--) { while (st.length && lcp[st[st.length - 1]] >= lcp[k]) st.pop(); right[k] = st.length ? st[st.length - 1] : lcp.length; st.push(k); }
        srt.forEach(function (n, k) {
          if (!keep.has(n)) return;
          var ranges = keep.get(n), grew = false, ds = new Set(), j;
          for (j = k - 1; j >= 0; j = left[j]) ds.add(lcp[j]);
          for (j = k; j < lcp.length; j = right[j]) ds.add(lcp[j]);
          ds.forEach(function (d) { var b = back(n, d), r = [b, Math.min(n.length, d + 1)];
            if (!ranges.some(function (x) { return x[0] <= r[0] && x[1] >= r[1]; })) { ranges.push(r); grew = true; } });
          if (!grew) keep.set(n, [[0, n.length]]);   // 再也分不开就整个名字一定整段显示
        });
      });
    }
    listing.labels = labels; listing.labelsFor = listing.items; return labels;
  }
  function nameNode(name, label) {
    var box = el('span', 'fp-name');
    if (!label) { box.append(el('span', 'fp-n1', name)); return box; }
    var last = -1; label.forEach(function (g, k) { if (g[1]) last = k; });
    label.forEach(function (g, k) { box.append(el('span', g[1] ? (k === last ? 'fp-n2' : 'fp-nd') : (k ? 'fp-nm' : 'fp-n1'), g[0])); });
    return box;
  }
  // 空文件夹那一行、工程文件悬停的字
  var EMPTY = {none: '文件夹里还没有文件', onlyHidden: '没有可展示的文件，这里不列出软件内部文件'};
  var PROJ_TIP = '\n保存项目进度的工程文件，不是成片视频';
  function makeRow(r) {
    if (r.empty !== undefined) {
      var z = el('div', 'fp-row fp-empty', r.hidden ? EMPTY.onlyHidden : EMPTY.none);
      z.style.paddingLeft = (indent(r.depth) + 44) + 'px'; z.dataset.empty = r.empty;
      return z;
    }
    if (r.more !== undefined) {
      var b = el('button', 'fp-row fp-more', '再显示 ' + Math.min(r.left, 1000) + ' 项（还有 ' + r.left + ' 项）');
      b.type = 'button'; b.style.paddingLeft = (indent(r.depth) + 44) + 'px'; b.dataset.more = r.more;
      // 这一页没接上（出错、切过项目作废了）而按钮还在页面上：放开它，能再点
      var again = function () { if (b.isConnected !== false) b.disabled = false; };
      b.onclick = function () { b.disabled = true; loadMore(r.more).then(again, again); };
      return b;
    }
    var it = r.it, kind = kindOf(it);
    // .json 是软件和 AI 记的工程文件（时间线、场景、出片记录），不是能放的成片：颜色淡一些，悬停说一句
    var proj = !it.dir && /\.json$/i.test(it.name);
    var row = el('button', 'fp-row' + (it.dir ? ' dir' : '') + (proj ? ' fp-proj' : ''));
    row.type = 'button'; row.style.paddingLeft = indent(r.depth) + 'px'; row.dataset.path = it.path; row.dataset.kind = kind;
    var caret = el('span', 'fp-caret', it.dir ? (expanded.has(it.path) ? '▾' : '▸') : ''); if (it.dir) row._caret = caret;
    var slot = el('span', 'fp-ic'); slot.dataset.kind = kind; slot.setAttribute('aria-hidden', 'true'); slot.innerHTML = iconSvg(kind);
    row.append(caret, slot, nameNode(it.name, r.label));
    // 大小放在最后，地方不够时最先让出来：放不下就整个换到看不见的第二行，不会只露半截数字
    if (!it.dir) { var sz = el('span', 'fp-size', '\u200b'); sz.append(el('span', null, size(it.size))); row.append(sz); }
    var record = !it.dir && hasRecord(it);
    var watch = kind === 'video' && openVideo;
    if (it.dir) row.removeAttribute('title'); else row.title = it.path + (proj ? PROJ_TIP : '') + (preview ? TIP : watch ? '\n点一下在软件里放，边看边记；双击用其他程序打开' : record ? '\n点一下看它是怎么生成的，双击打开' : '\n点一下在输入框里提到它，双击打开');
    row.setAttribute('aria-label', WORD[kind] + ' ' + it.name + (it.dir ? '' : ' ' + size(it.size)));
    if (THUMB[kind]) { slot.dataset.key = thumbKey(it); want(slot, it); }   // 画出来的行才去要缩略图
    // 这一行是哪个项目的：点的时候项目已经换了（行还没来得及清），什么也不做，不拿旧行去打开、提到新项目里同名的文件
    var owner = folder, here = function (fn) { return function () { if (owner === folder && owner === shownFolder()) fn(); }; };
    if (fileMenu) row.oncontextmenu = function (e) { e.preventDefault(); if (owner === folder && owner === shownFolder()) fileMenu(e, it.path, {dir: !!it.dir, kind: kind, from: row, folder: owner}); };
    if (it.dir) row.onclick = here(function () { toggle(it.path); });
    else if (preview) row.onclick = here(function () { preview(it.path, row); });   // 双击不再另开别的程序：第二下落在预览层上，预览照常开着；别的程序在右键和预览里
    else if (watch) { row.onclick = here(function () { openVideo(it.path); }); row.ondblclick = here(function () { api.openFile(it.path).catch(function () {}); }); }
    else { row.onclick = here(function () { if (!record) { lookup(it.path); return; } about(it.path).then(function (shown) { if (!shown && owner === folder) lookup(it.path); }, function () { if (owner === folder) lookup(it.path); }); }); row.ondblclick = here(function () { api.openFile(it.path).catch(function () {}); }); }
    return row;
  }
  // 一行画出来时的样子（名字、大小、修改时间、省略法、带不带来历）：和上次一样就留着原来那一行，不换新的：
  // AI 写文件时根目录的指纹每秒都变，每次把看得见的行全换成新的，点击会落空，键盘焦点和右键高亮也会丢
  function rowSig(r) { if (r.more !== undefined) return ''; if (r.empty !== undefined) return 'e' + (r.hidden ? 1 : 0); var it = r.it; return [it.name, it.size, it.mtime, it.dir ? 1 : 0, JSON.stringify(r.label || null), !it.dir && hasRecord(it) ? 1 : 0].join('|'); }
  function render() {
    scheduled = false; if (!space) return;
    ROW = rowHeight(); space.style.height = rows.length * ROW + 'px';
    var top = host.scrollTop, h = host.clientHeight || 400;
    var start = Math.max(0, Math.floor(top / ROW) - 8), end = Math.min(rows.length, Math.ceil((top + h) / ROW) + 8), keep = new Map();
    for (var i = start; i < end; i++) {
      var r = rows[i], key = r.more !== undefined ? 'm|' + r.more + '|' + r.left : r.empty !== undefined ? 'e|' + r.empty : 'f|' + r.it.path + '|' + r.depth, sig = rowSig(r);
      var e = shown.get(key); if (e && e._sig !== sig) { e.remove(); e = null; }
      if (!e) { e = makeRow(r); e._sig = sig; space.append(e); }
      // 文件夹展开、收起：只换前面的小箭头，那一行留着（用键盘展开时焦点不丢）
      if (e._caret && r.it) e._caret.textContent = expanded.has(r.it.path) ? '▾' : '▸';
      e.style.top = i * ROW + 'px'; keep.set(key, e);
    }
    shown.forEach(function (e, k) { if (!keep.has(k)) e.remove(); });
    shown = keep;
  }
  // 换了项目、点文件的方式变了（挂上预览）：看得见的行全部重画，不留旧项目的行
  function clearRows() { shown.forEach(function (e) { e.remove(); }); shown = new Map(); }
  // 滚动时下一帧再画；窗口不显示时浏览器可能不给帧，100 毫秒后照样画
  function schedule() { if (!scheduled) { scheduled = true; requestAnimationFrame(render); setTimeout(function () { if (scheduled) render(); }, 100); } }
  function draw() {
    if (!host) return;
    rows = flatten();
    if (!space) { space = el('div', 'fp-space'); host.replaceChildren(space); host.addEventListener('scroll', schedule, {passive: true}); if (typeof ResizeObserver === 'function') new ResizeObserver(function () { render(); }).observe(host); }   // 栏变高（窗口拉大、成员变少）也补画：浏览器量出新高度的那一刻就当场画，不再等下一帧（不显示的窗口里下一帧可能来得晚，拉高后一时空着）
    render();   // 数据变了：只换变了的那几行（render 按每行的样子比），没变的原样留着
    var top = open.get('');
    // 有文件时不再常驻一句「点文件在软件里看」（点文件能看是常识，拖进窗口在空项目第一屏已经说过）
    note.textContent = !top ? '' : !visible(top, true).length ? '还没有文件。' : preview ? '' : (openVideo ? '点文件就在输入框里提到它，点视频在软件里放。' : '点文件就在输入框里提到它。');
  }

  async function toggle(rel) {
    if (expanded.has(rel)) { expanded.delete(rel); if (AUTO_OPEN.indexOf(rel) >= 0) userClosed.add(folder + '|' + rel); api.unwatch(rel).catch(function () {}); draw(); return; }
    try { if (!(await load(rel))) return; expanded.add(rel); } catch (e) { open.delete(rel); }
    draw();
  }

  // 加进来的素材（bring.cjs 的 FOLDER，老项目是「拖进来的文件」）：第一次在最上一层看到它就替用户展开一次，看得到刚加的是哪几份。
  // 每个项目只展开一次，用户自己收起来以后不再打开
  // 只有用户自己收起来的不再替他打开；换个项目再回来照样展开（原来一次会话只展开一次，切回来就收着了）
  var AUTO_OPEN = ['加进来的素材', '拖进来的文件'], userClosed = new Set();
  async function autoOpen() {
    var top = open.get(''), at = folder; if (!top) return;
    for (var i = 0; i < AUTO_OPEN.length; i++) {
      var n = AUTO_OPEN[i], key = at + '|' + n;
      if (userClosed.has(key) || expanded.has(n) || !top.items.some(function (it) { return it.dir && it.name === n; })) continue;
      try { if (await load(n) && at === folder) { expanded.add(n); draw(); } } catch (e) {}
    }
  }
  async function update(snapshot) {
    if (!api || !snapshot) return;
    if (snapshot.folder !== folder) {
      folder = snapshot.folder; epoch++; paging.clear(); hide(); closeLineage(); played = new Map(); close(); open = new Map(); expanded = new Set(['']); wanted = []; thumbs = new Map(); retried = new Set(); clearRows(); if (host) host.scrollTop = 0;
      // 等新项目的根目录回来之前，先把上一个项目的行当场清掉：不留着能点的旧行去碰新项目里同名的文件
      draw(); if (note) note.textContent = '正在读这个项目的文件…';
      try { await load(''); } catch (e) { if (snapshot.folder === folder && note) note.textContent = '文件列表暂时读不到，稍后会自动重试。'; return; } draw(); autoOpen(); return;   // 过期的那次 load 不动 open（见 load 里的判断），这里照常重画也只画现在这个项目的
    }
    var tree = snapshot.tree || {}, changed = false, stale = false;
    for (var rel of Array.from(expanded)) {
      var cur = open.get(rel), stamp = tree[rel];
      if (stamp === undefined) continue;
      if (stamp === null) { if (rel) { expanded.delete(rel); open.delete(rel); changed = true; } continue; }
      if (!cur || cur.stamp !== stamp) {
        var at = folder, tried = (listed.get(at + '|' + rel) || 0) + 1;   // 这次 load 用的序号
        // 没列成：还是这个项目、也没有更新的一次列表时才收起它，旧项目晚到的错不动新项目里同名文件夹的展开
        try { await load(rel, cur ? cur.items.length : 0); } catch (e) { if (at === folder && listed.get(at + '|' + rel) === tried) { if (rel) { expanded.delete(rel); open.delete(rel); } else stale = true; } }
        changed = true;
      }
      if (snapshot.folder !== folder) return;
    }
    if (changed) { draw(); mark(document.getElementById('messages')); autoOpen(); }
    if (stale && note) note.textContent = '文件列表暂时读不到，稍后会自动重试。';
  }
  // 文件在没展开的文件夹里被改名、删掉时 tree 不会变，所以对话里有指文件的话时，每 5 秒再核对一次。
  (typeof CreatorBeat !== 'undefined' ? function (ms, fn) { return CreatorBeat.every(ms, fn); } : function (ms, fn) { return setInterval(fn, ms); })(5000, function () {   // 一秒以上的定时活走同一个心跳（beat.js）
    var box = typeof document !== 'undefined' && document.getElementById('messages');
    if (api && box && !document.hidden && box.querySelector('.fref')) mark(box);
  });

  // 话里的 @「路径」画成一个小块；之后 mark 去问桥接它指的文件还在不在。小块下面：页面能显示的图直接放这张图（点一下看大图）；
  // 浏览器放得了的视频放一个播放器，在对话里直接放（滚到眼前才去读）。文件不在了、放不了，就收起，小块照旧。
  var SHOWN = /\.(jpe?g|jfif|png|gif|webp|bmp|avif)$/i, PLAYS = /\.(mp4|m4v|webm|mov|mkv|ogv)$/i;
  // 带现在这个项目的记号（media-url.js）。项目用 renderer 给的（换项目时对话先于文件栏重画，文件栏自己记的项目那时还是旧的）
  function shownFolder() { return folderNow ? folderNow() : folder; }
  function mediaUrl(rel) { var M = root.CreatorMedia; return M ? M.url('f', rel, shownFolder()) : ''; }
  function picture(rel) {
    var im = el('img', 'fref-img'); im.alt = rel; im._pvFolder = shownFolder(); im.loading = 'lazy'; im.src = mediaUrl(rel); im.onerror = function () { cant(im, '这张图'); };
    im.tabIndex = 0; im.setAttribute('role', 'button'); im.title = '点一下看大图';
    im.onclick = function () { view(rel, im); }; im.onkeydown = function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); view(rel, im); } };
    return im;
  }
  // 图、视频读不出来：收起来，原地说一句放不了，给「用其他程序打开」；mark 不再把它放出来（原来只是悄悄收起）。
  // 先问一下文件还在不在（成片卡的视频后来被挪走时原来也说「打不开」，按钮点了没反应）：不在了就照实说，不给打不开的按钮；
  // 对话里前面有 @ 小块的，小块自己会挂「找不到了」，这里不再说第二遍。按钮没打开（比如刚被删掉）照实说为什么。
  function cant(node, what) {
    if (node._broken) return; node._broken = true; node.classList.add('hidden');
    var rel = node.dataset.ref || node.alt, at = node._pvFolder, image = what === '这张图';
    var tip = el('span', 'fref-cant'), words = el('span', null, what + (image ? '在软件里显示不了。' : '在软件里放不了。')); tip.append(words);
    // 软件里放不了的格式（资源管理器 files/play-ui.js 挂上了预览）：先给「在软件里转一下再放」，打开预览，它会转一份能放的
    if (preview && !image) { var pv = el('button', 'btn sm', '在软件里转一下再放'); pv.type = 'button'; pv.onclick = function () { if (at === shownFolder()) preview(rel, pv); }; tip.append(pv); }
    if (api && api.openFile) {
      var b = el('button', 'btn sm', '用其他程序打开'); b.type = 'button';
      b.onclick = function () { if (at === shownFolder()) api.openFile(rel).catch(function (e) { words.textContent = plainOf(e); b.remove(); }); };
      tip.append(b);
    }
    if (node.parentElement) node.parentElement.insertBefore ? node.parentElement.insertBefore(tip, node.nextSibling) : node.parentElement.append(tip);
    node._tip = tip;
    if (!api || typeof api.preview !== 'function' || !at) return;
    api.preview('info', {folder: at, rel: rel}).then(function (info) {
      if (!info || !info.missing || at !== shownFolder()) return;
      var chip = node.previousElementSibling;
      if (chip && chip.classList && chip.classList.contains('fref')) { tip.remove(); return; }
      tip.replaceChildren(el('span', null, '找不到' + what + '了，可能被改名、挪走或删掉了。'));
    }, function () {});
  }
  function plainOf(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e); }
  // 对话每来一句话就整个重画：放过的（在放、或停在半路）播放器原样搬到新画的那一句里，不从头来；换项目时清掉。
  // 认的是「哪一句话里第几次提到这个路径」，不只认路径（两句都提到同一个视频，重画时在放的那个被前一句拿走）。
  var played = new Map();
  var nearby = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver(function (es) { es.forEach(function (e) { if (e.isIntersecting) { nearby.unobserve(e.target); e.target.src = e.target.dataset.src; } }); }, {rootMargin: '300px'}) : null;
  function player(rel, key) {
    key = key || rel;
    var old = played.get(key);
    if (old && old._pvFolder === shownFolder() && !old._taken && (!old.paused || old.currentTime > 0)) { old._taken = true; Promise.resolve().then(function () { old._taken = false; }); return old; }
    var v = el('video', 'fref-player'); v.controls = true; v.preload = 'metadata'; v.playsInline = true; v.dataset.src = mediaUrl(rel); v.dataset.ref = rel; v._pvFolder = shownFolder();
    v.setAttribute('aria-label', '在对话里放 ' + rel); v.onerror = function () { cant(v, '这个视频'); };
    v.addEventListener('play', function () { played.set(key, v); document.querySelectorAll('video.fref-player').forEach(function (o) { if (o !== v && !o.paused) o.pause(); }); });
    if (nearby) nearby.observe(v); else v.src = v.dataset.src;
    return v;
  }
  // 看大图：页面里一层，不开新窗口。Esc、点空白处、点「关掉」都关；关了焦点回到那张小图。
  var viewer = null, viewFrom = null;
  function view(rel, from) {
    if (preview) return preview(rel, from);   // 对话里的小图点开：和点文件一样进预览
    viewFrom = from || null;
    if (!viewer) {
      viewer = el('div', 'viewer hidden'); viewer.setAttribute('role', 'dialog'); viewer.setAttribute('aria-modal', 'true');
      var bar = el('div', 'viewer-bar'), name = el('span', 'viewer-name'), grow = el('span', 'hd-grow');
      var say = el('button', 'btn sm', '在输入框里提到它'); say.type = 'button'; say.onclick = function () { var r = viewer.dataset.ref; close(); insert(r); };
      var ext = el('button', 'btn sm', '用其他程序打开'); ext.type = 'button'; ext.onclick = function () { if (api && api.openFile) api.openFile(viewer.dataset.ref).catch(function () {}); };
      var x = el('button', 'btn sm viewer-x', '关掉'); x.type = 'button'; x.onclick = close;
      bar.append(name, grow, say, ext, x);
      var pic = el('img', 'viewer-img'); pic.alt = '';
      viewer.append(bar, pic);
      viewer.addEventListener('click', function (e) { if (e.target === viewer) close(); });
      viewer.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); close(); } });
      document.body.append(viewer);
    }
    viewer.dataset.ref = rel; viewer.setAttribute('aria-label', '大图：' + rel);
    viewer.querySelector('.viewer-name').textContent = rel; viewer.querySelector('.viewer-img').src = mediaUrl(rel);
    viewer.classList.remove('hidden'); viewer.querySelector('.viewer-x').focus();
  }
  function close() { if (!viewer || viewer.classList.contains('hidden')) return; viewer.classList.add('hidden'); viewer.querySelector('.viewer-img').removeAttribute('src'); if (viewFrom && viewFrom.isConnected) viewFrom.focus(); viewFrom = null; }
  function textWithRefs(text, message) {
    text = String(text == null ? '' : text);
    var f = document.createDocumentFragment(), last = 0, seen = {}, refs = refsIn(text), names = {};
    // 小块上只写文件名，全路径在悬停提示里（两份文件都写全路径就占一行半）；同一句里有两份同名的才写全路径，分得清
    refs.forEach(function (r) { var n = r.path.split('/').pop(); names[n] = names[n] && names[n] !== r.path ? true : names[n] || r.path; });
    refs.forEach(function (r) {
      var p = r.path, base = p.split('/').pop();
      if (r.at > last) f.append(document.createTextNode(text.slice(last, r.at)));
      var chip = el('span', 'fref', names[base] === true ? p : base); chip.dataset.ref = p; chip._pvFolder = shownFolder(); chip.dataset.text = text;
      if (message && Number.isFinite(message.at)) chip._sent = {text:message.text,at:message.at,key:JSON.stringify([message.at,message.text])};
      chip.title = '指向项目里的 ' + p;
      if (preview) { chip.setAttribute('role', 'link'); chip.tabIndex = 0; chip.title = p + TIP; }
      else if (openVideo && kindOf({name: p}) === 'video') { chip.classList.add('fref-video'); chip.setAttribute('role', 'button'); chip.tabIndex = 0; chip.title = '点一下在软件里放，边看边记'; }
      f.append(chip); if (SHOWN.test(p)) f.append(picture(p)); else if (PLAYS.test(p)) { seen[p] = (seen[p] || 0) + 1; f.append(player(p, p + '\u0000' + seen[p] + '\u0000' + text)); } last = r.end;
    });
    if (last < text.length) f.append(document.createTextNode(text.slice(last)));
    return f;
  }

  // 只说磁盘上发生了什么（比的是「发这句话时」和「现在」）。AI 什么时候读的、读到哪一版，窗口没有记录，一个字也不说；
  // 那是核心在交到 AI 手里时比的，AI 在回话里提。
  var SAY = {missing: '找不到了：改名、挪走或删掉了', absent: '发这句话时项目里就没有这个文件', replaced: '同名的已经换成另一个文件，不是发这句话时的那个', outside: '这个路径不在项目文件夹里', edited: '发这句话以后，这个文件改过', rewritten: '发这句话以后，这里重新存过'};
  var NOT_KNOWN = '。软件不知道 AI 读的是哪一版';
  var REFS_PER_CALL = 300;
  async function mark(box) {
    if (!api || !box) return;
    var chips = Array.from(box.querySelectorAll('.fref')), asked = shownFolder();
    var requests = new Map(chips.map(c=>[c._sent ? c._sent.key : c.dataset.text, c._sent || c.dataset.text]));
    var texts = Array.from(requests.values());
    if (!texts.length) return;
    var states = {};
    // 桥接一次只核对 300 句（interface_bridge.py 的 refs）：多的分几次问，一句都不漏；问不到、没答的那句不动它，不当成「还在」
    for (var i = 0; i < texts.length; i += REFS_PER_CALL) {
      try { var got = await api.refs(texts.slice(i, i + REFS_PER_CALL)); for (var t in got) states[t] = got[t]; } catch (e) { return; }
    }
    // 名字里带」的：桥接认出来的路径和这里画的不一样（还没问到时猜错了），记下桥接的，把这几个小块标成 fref-stale，叫外面重画（renderer.js 的 drawChat 重建带它的消息）。
    // 同一句话只为同一份答案重画一次，不会来回画
    var stale = false, cache = cutsNow();
    texts.forEach(function (request) {
      var t = typeof request === 'string' ? request : request.text;
      var known = states[typeof request === 'string' ? t : request.key]; if (!known || asked !== shownFolder()) return;   // 等回话的工夫换了项目：这次的不记
      var want = Object.keys(known).sort(), mine = chips.filter(function (c) { return c.dataset.text === t; });
      if (!mine.length) return;
      var drawn = Array.from(new Set(mine.map(function (c) { return c.dataset.ref; }))).sort();
      if (!want.length || want.join('\n') === drawn.join('\n')) return;
      var had = cache.get(t); if (had && had.key === want.join('\n')) return;
      var set = new Set(want); set.key = want.join('\n'); cache.set(t, set);
      mine.forEach(function (c) { c.classList.add('fref-stale'); }); stale = true;
    });
    if (stale && recut) recut();
    chips.forEach(function (c) {
      var known = states[c._sent ? c._sent.key : c.dataset.text]; if (!known || !(c.dataset.ref in known)) return;
      var s = known[c.dataset.ref];
      c.classList.toggle('bad', s !== 'ok' && s !== 'edited' && s !== 'rewritten');
      var im = c.nextElementSibling; if (im && !im._broken && (im.classList.contains('fref-img') || im.classList.contains('fref-player'))) im.classList.toggle('hidden', c.classList.contains('bad')); c.classList.toggle('edited', s === 'edited' || s === 'rewritten'); c.dataset.state = s;
      if (preview) { if (c.classList.contains('bad')) { c.tabIndex = -1; c.removeAttribute('role'); } else { c.tabIndex = 0; c.setAttribute('role', 'link'); } }
      c.title = s === 'ok' ? preview ? c.dataset.ref + TIP : (c.classList.contains('fref-video') ? '点一下在软件里放，边看边记' : '指向项目里的 ' + c.dataset.ref) : c.dataset.ref + '：' + SAY[s] + (s === 'edited' || s === 'rewritten' ? NOT_KNOWN : '');
      var tail = c.querySelector('.fref-why');
      // 改过、重新存过不挂尾巴：AI 改文件是干活的正常结果，几乎每个都会挂；悬停里照旧写
      if (s === 'ok' || s === 'edited' || s === 'rewritten') { if (tail) tail.remove(); }
      else { if (!tail) { tail = el('span', 'fref-why'); c.append(tail); } tail.textContent = '（' + SAY[s] + '）'; }
    });
  }

  // 说话框里打 @：成员（名字里带这几个字的，本机就有，不用等）和项目里的文件一个单子；选文件放进去，选成员这句只对它说
  // asked 是第几次问：已经发出去的搜索没法取消，晚回来时输入变了、菜单关了或换了项目，这个结果一律不要
  var timer = 0, hits = [], pick = 0, query = null, asked = 0;
  // 光标前面是不是正在打的 @搜索词。@ 前面是开头、空白、中文、标点都算（中文打字不加空格：「帮我看看@镜头」）；
  // 紧挨着英文字母、数字或 . _ % + - 时不算，那是邮箱、name@xx 这类。
  var AT = /(^|[^A-Za-z0-9._%+\-])@([^\s@「」]{0,40})$/;
  function atQuery(text, caret) {
    var m = AT.exec(String(text).slice(0, caret));
    return m ? {text: m[2], start: caret - m[2].length - 1, end: caret} : null;
  }
  function caretQuery() {
    var a = prompt.selectionStart; if (a == null || a !== prompt.selectionEnd) return null;
    return atQuery(prompt.value, a);
  }
  function hide() { asked++; if (menu) menu.classList.add('hidden'); hits = []; query = null; }
  function show() {
    menu.replaceChildren();
    var who = hits.filter(function (h) { return h.member; }).length;
    if (!hits.length) { menu.append(el('div', 'fp-none', query && query.text ? '未找到包含「' + query.text + '」的' + (members ? '成员或文件' : '文件') : '输入关键词搜索' + (members ? '成员或文件' : '项目文件') + '…')); }
    // 有成员时分两段，各有个小标题：成员一行是头像字和「只对它说」，文件一行是文件名和路径，一眼分得清
    hits.forEach(function (h, i) {
      if (who && (i === 0 || i === who)) menu.append(el('div', 'fp-group', i === 0 ? '成员' : '文件'));
      var b = el('button', 'fp-hit' + (h.member ? ' fp-member' : '') + (i === pick ? ' on' : '')); b.type = 'button';
      // 同名的成员带上它在成员栏里排第几位，不然两行一模一样
      if (h.member) { b.append(el('span', 'fp-name', h.name + (h.hint ? '（' + h.hint + '）' : ''))); if (!h.plain) b.append(el('span', 'fp-path', '仅发给它')); }
      else { b.append(el('span', 'fp-name', h.name + (h.dir ? '/' : ''))); if (h.path !== h.name) b.append(el('span', 'fp-path', h.path)); }
      b.onmousedown = function (e) { e.preventDefault(); choose(i); };
      menu.append(b);
    });
    menu.classList.remove('hidden');
  }
  function whoMatch(text) {
    if (!members) return [];
    var t = String(text || '').toLowerCase(), list = []; try { list = members() || []; } catch (e) {}
    return list.filter(function (m) { return String(m.name || '').toLowerCase().indexOf(t) >= 0; }).map(function (m) { return {member: true, seat: m.seat, name: m.name, plain: !!m.plain, hint: m.hint || ''}; });
  }
  function choose(i) {
    var h = hits[i], q = query; if (!h || !q) return hide();
    // 单子是照之前打的字列的，之后又打了字、新结果还没回来：不拿旧的那一行，先照现在的字重列成员，文件等搜索回来
    var now = caretQuery();
    if (!now || now.text !== q.text || now.start !== q.start) { if (!now) return hide(); query = now; hits = whoMatch(now.text); pick = 0; show(); return; }
    var v = prompt.value;
    if (h.member && h.plain) {   // 选了Viola：框里放「@Viola 」这几个字，不挂标签，这句照常给它；之前选的「只对某位说」收起
      var said = '@' + h.name + ' '; prompt.value = v.slice(0, q.start) + said + v.slice(q.end); prompt.setSelectionRange(q.start + said.length, q.start + said.length); hide();
      pickMember(null); prompt.dispatchEvent(new Event('input', {bubbles: true})); return;
    }
    if (h.member) {   // 选了成员：框里打的 @… 拿掉，上面挂「只对它说」
      prompt.value = v.slice(0, q.start) + v.slice(q.end).replace(/^ /, ''); prompt.setSelectionRange(q.start, q.start); hide();
      pickMember(h.seat); prompt.dispatchEvent(new Event('input', {bubbles: true})); return;
    }
    var token = refText(h.path) + ' ';
    prompt.value = v.slice(0, q.start) + token + v.slice(q.end);
    var at = q.start + token.length; prompt.setSelectionRange(at, at); hide();
    prompt.dispatchEvent(new Event('input', {bubbles: true}));
  }
  function onInput() {
    var q = caretQuery(); clearTimeout(timer);
    if (!q) return hide();
    var mine = ++asked, at = folder;
    timer = setTimeout(async function () {
      var r = null; try { r = await api.find(q.text); } catch (e) {}
      var now = caretQuery();
      if (mine !== asked || at !== folder || !now || now.text !== q.text || now.start !== q.start) return;
      var who = whoMatch(q.text);
      if (!r && !who.length) return hide();   // 文件没找成也照样列成员
      query = q; hits = who.concat((r && r.items || []).slice(0, 8)); pick = 0; show();
    }, 120);
  }
  function onKey(e) {
    if (e.isComposing || e.keyCode === 229 || e.shiftKey || e.ctrlKey || e.altKey || e.metaKey) return;
    if (!menu || menu.classList.contains('hidden') || !hits.length) { if (e.key === 'Escape') hide(); return; }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); pick = (pick + (e.key === 'ArrowDown' ? 1 : hits.length - 1)) % hits.length; show(); }
    else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); e.stopImmediatePropagation(); choose(pick); }
    else if (e.key === 'Escape') { e.preventDefault(); hide(); }
  }

  function attach(o) {
    api = o.api; host = o.host; note = o.note; prompt = o.prompt; folderNow = typeof o.folder === 'function' ? o.folder : null; about = typeof o.about === 'function' ? o.about : null; openVideo = typeof o.openVideo === 'function' ? o.openVideo : null;   // openVideo(路径)：点视频进看片页   // about(路径) 显示了来历就回 true
    recut = typeof o.recut === 'function' ? o.recut : null;   // recut()：对话里有小块要照桥接说的重画
    members = typeof o.members === 'function' && typeof o.pickMember === 'function' ? o.members : null; pickMember = members ? o.pickMember : null;
    seatNames = typeof o.names === 'function' ? o.names : null;
    menu = el('div', 'fp-menu hidden'); menu.setAttribute('role', 'listbox'); menu.setAttribute('aria-label', members ? '成员和项目文件' : '项目文件');
    (o.menuHost || prompt.parentElement).append(menu);
    prompt.addEventListener('input', onInput); prompt.addEventListener('keydown', onKey, true);
    prompt.addEventListener('blur', function () { setTimeout(hide, 150); });
    // 说话框里的 @ 按钮：放一个 @ 进去并打开找文件的菜单，第一次用的人也看得到可以这样指文件
    if (o.atButton && members) { o.atButton.title = '指定成员或引用项目文件（输入 @ 也可快速选择）'; o.atButton.setAttribute('aria-label', '选择成员或项目文件'); }
    if (o.atButton) o.atButton.addEventListener('mousedown', function (e) { e.preventDefault(); });   // 不抢说话框的焦点，菜单不会被失焦收起
    if (o.atButton) o.atButton.addEventListener('click', function () {
      var v = prompt.value, a = prompt.selectionStart == null ? v.length : prompt.selectionStart, b = prompt.selectionEnd == null ? a : prompt.selectionEnd;
      var before = v.slice(0, a), token = /[A-Za-z0-9._%+\-]$/.test(before) ? ' @' : '@';
      prompt.value = before + token + v.slice(b); prompt.focus(); prompt.setSelectionRange(a + token.length, a + token.length);
      prompt.dispatchEvent(new Event('input', {bubbles: true}));
    });
  }

  // 离开对话（去首页、看片页、设置）时，对话里在放的视频停下
  function pauseAll() { document.querySelectorAll('video.fref-player').forEach(function (v) { if (!v.paused) v.pause(); }); }
  root.FilesPanel = {player: player, visible: visible, usePreview: usePreview, icon: iconSvg, hasLineage: hasLineage, attach: attach, update: update, textWithRefs: textWithRefs, refsIn: refsIn, refText: refText, mark: mark, insert: insert, view: view, close: close, pauseAll: pauseAll, kindOf: kindOf, atQuery: atQuery, lineage: function (rel) { return showLineage(rel).then(function (v) { return v === true; }); }, closeLineage: closeLineage,
    labels: function (names) { return labelsOf({items: names.map(function (n) { return {name: n}; })}); },
    rows: function () { return rows.map(function (r) { return r.more !== undefined ? {more: r.more, left: r.left} : r.empty !== undefined ? {empty: r.empty} : {path: r.it.path, kind: kindOf(r.it), depth: r.depth}; }); }};
})(typeof window === 'undefined' ? globalThis : window);
