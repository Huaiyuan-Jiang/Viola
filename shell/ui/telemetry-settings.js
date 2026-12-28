// 设置 → 隐私：匿名用量统计的开关、会发哪些内容、最近发出去的一条。说明框在 ui/telemetry-notice.js。
// 字都从后台来（shell/telemetry_names.json 的 text），和说明框、README、文档、代码真发的是同一份。
(function (root) {
  'use strict';
  var doc = root.document;
  var SHIELD = 'M10 3.2l5.6 2v4.4c0 3.6-2.4 6.1-5.6 7.6-3.2-1.5-5.6-4-5.6-7.6V5.2zM7.6 10l1.7 1.7 3.2-3.4';

  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0]; }
  function api() { return root.creator && typeof root.creator.telemetry === 'function' ? root.creator : null; }
  async function status() { var a = api(); if (!a) return null; try { return await a.telemetry('status'); } catch (e) { return null; } }
  function clock(ms) { var d = new Date(ms); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); }
  function code(line) { var p = el('pre', 'tl-code'); p.textContent = line; p.dataset.auditSkip = 'telemetry-line'; return p; }

  // 一句很快消失的提示（屏幕阅读器也念）：改了开关
  var toastTimer = null;
  function toast(text) {
    var t = doc.getElementById('tl-toast');
    if (!t) { t = el('div', 'tl-toast'); t.id = 'tl-toast'; t.setAttribute('role', 'status'); t.setAttribute('aria-live', 'polite'); doc.body.append(t); }
    t.textContent = text; t.classList.add('on');
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.classList.remove('on'); }, 2400);
    return t;
  }
  function badge(W, last) {
    if (!last) return null;
    var b = el('span', 'tl-badge ' + last.state, last.state === 'sent' ? W.sentAt.replace('{at}', clock(last.at)) : W.pending); b.dataset.state = last.state; return b;
  }
  function lastWords(W, st) {
    var l = st.last;
    return !l ? W.none : l.state !== 'failed' ? null : l.why === 'private' ? W.private : l.why === 'rejected' ? W.rejected : st.on ? W.network : null;
  }
  function whatFold(W) {
    var d = el('details', 'mp-fold tl-what'), list = el('ul', 'tl-items');
    W.sent.forEach(function (s) { list.append(el('li', '', s)); });
    d.append(el('summary', '', W.what), el('p', 'tl-line', W.sentTitle), list, el('p', 'tl-line', W.never));
    return d;
  }
  async function build() {
    var st = await status(), redraw = function () { if (root.CreatorSettings) root.CreatorSettings.draw(); };
    if (!st || !st.words) return [{title: '匿名用量统计', rows: [{key: 'telemetry', name: '发送匿名用量统计', desc: '读不到统计的设置。'}]}];
    var W = st.words, seg = root.CreatorSettings.ui.seg;
    var rows = [{key: 'telemetry', name: '发送匿名用量统计', words: '隐私 统计 匿名 用量 发送 数据',
      desc: [W.setting, st.hold ? W.hold : null],
      control: seg('发送匿名用量统计', [['on', '开'], ['off', '关']], st.on ? 'on' : 'off', async function (v) {
        try { await api().telemetry('choose', v === 'on'); toast(v === 'on' ? W.turnedOn : W.turnedOff); }
        catch (e) { toast('没改成：' + plain(e)); }
        redraw();
      }), below: whatFold(W)},
    {key: 'telemetry-last', name: W.last, words: '最近 JSON 记录', desc: lastWords(W, st), control: badge(W, st.last), below: st.last && st.last.line ? code(st.last.line) : null}];
    return [{title: '匿名用量统计', rows: rows}];
  }

  root.CreatorTelemetry = {build: build, toast: toast};
  if (root.CreatorSettings && root.CreatorSettings.addPanel) {
    root.CreatorSettings.addPanel({id: 'privacy', title: '隐私', summary: '匿名用量统计', icon: SHIELD, group: '', after: 'chat', build: build});
  }
})(window);
