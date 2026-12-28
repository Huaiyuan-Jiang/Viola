/* 说话框上面一行「这条消息带着」：框里写到的每个文件（@「路径」）单列一块，前面写是录音、视频、图还是文稿，后面一个 ×，
   点了只是从这条消息里去掉那一处，原文件不动（几份文件都以 @ 开头挤在话里，看不出能不能单独去掉一份；
   系统选文件框会藏扩展名，也分不清哪份是录音）。
   只读说话框里的字、只改说话框里的字，不碰磁盘。框里的字变了（打字、点 @ 选文件、加素材放进来）就重画。 */
(function (root) {
  'use strict';
  var prompt = null, row = null, last = null;
  var DOC = {txt: 1, md: 1, doc: 1, docx: 1, pdf: 1, rtf: 1};
  var OWN = {}; 'mp4 mov mkv webm m4v avi wmv flv ts mts m2ts mpg mpeg 3gp mxf'.split(' ').forEach(function (e) { OWN[e] = 'video'; });
  'mp3 wav m4a aac flac ogg opus wma aif aiff amr'.split(' ').forEach(function (e) { OWN[e] = 'audio'; }); 'jpg jpeg png gif webp bmp tif tiff heic avif psd'.split(' ').forEach(function (e) { OWN[e] = 'image'; });
  var SUB = {srt: 1, ass: 1, vtt: 1, lrc: 1};
  var WORD = {video: '视频', audio: '录音', image: '图', text: '文稿', sub: '字幕', dir: '文件夹', file: '文件'};
  var REF = /@「((?:「[^「」\n]*」|[^「」\n]){1,400})」/g;
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function kindOf(rel) {
    var name = String(rel).split('/').pop(), m = /\.([^./\\]+)$/.exec(name), e = m ? m[1].toLowerCase() : '';
    if (!e) return 'dir';
    if (SUB[e]) return 'sub';
    if (DOC[e]) return 'text';
    if (OWN[e]) return OWN[e];
    var k = root.FilesPanel && root.FilesPanel.kindOf ? root.FilesPanel.kindOf({name: name}) : 'file';
    if (k === 'file' && root.FilesPlay) k = root.FilesPlay.kindOf(name) || 'file';
    return WORD[k] ? k : 'file';
  }
  function refs(text) { var out = [], seen = {}, m; REF.lastIndex = 0; while ((m = REF.exec(text))) { if (!seen[m[1]]) { seen[m[1]] = 1; out.push(m[1]); } } return out; }
  // 去掉这一处：@「路径」连同它后面紧跟的一个空格，框里别的字不动
  function drop(rel) {
    var mark = '@「' + rel + '」', v = prompt.value, out = '', i = 0, k;
    while ((k = v.indexOf(mark, i)) >= 0) { out += v.slice(i, k); i = k + mark.length; if (v.charAt(i) === ' ') i++; }
    prompt.value = out + v.slice(i);
    prompt.dispatchEvent(new Event('input', {bubbles: true})); prompt.focus();
  }
  function draw() {
    if (!prompt || !row) return;
    var list = refs(prompt.value), key = list.join('\n'); if (key === last) return; last = key;
    row.classList.toggle('hidden', !list.length); row.replaceChildren();
    if (!list.length) return;
    row.append(el('span', 'at-h', '这条消息带着：'));
    list.forEach(function (rel) {
      var k = kindOf(rel), name = rel.split('/').pop(), chip = el('span', 'at-chip');
      chip.title = rel + '\n点 × 只是从这条消息里去掉，原文件不动';
      var x = el('button', 'at-x', '×'); x.type = 'button'; x.setAttribute('aria-label', '从这条消息里去掉「' + name + '」（原文件不动）');
      x.onclick = function () { drop(rel); };
      chip.append(el('span', 'at-kind', WORD[k]), el('span', 'at-name', name), x); row.append(chip);
    });
  }
  // renderer.js 挂上：说话框和它所在的表单；这一行放在表单上面
  function attach(o) {
    prompt = o && o.prompt; var form = o && o.form; if (!prompt || !form || row) return;
    row = el('div', 'at-row hidden'); row.setAttribute('aria-label', '这条消息带着的文件');
    form.parentNode.insertBefore(row, form);
    prompt.addEventListener('input', draw);
    // 程序往框里放字（加素材、@ 选文件、发出去清空）不一定发 input：每秒对一下
    var every = typeof CreatorBeat !== 'undefined' ? function (ms, fn) { return CreatorBeat.every(ms, fn); } : function (ms, fn) { return setInterval(fn, ms); };
    every(1000, draw); draw();
  }
  root.FilesAttach = {attach: attach, refs: refs, kindOf: kindOf, WORD: WORD};
})(typeof window === 'undefined' ? globalThis : window);
