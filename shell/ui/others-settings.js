// 设置页「在别的 AI 里用小薇」一栏：装在哪几家、再装、试、卸，不认识的软件复制接法。画法和动作都在 lite/into-others.js（第一次打开那一步用的同一份），
// 这里只把它挂进设置（CreatorSettings.addPanel，新旧界面同一页设置），给它几条样式。数据走 window.creator.intoOthers（shell/into-others-ipc.cjs）。
(function () {
  'use strict';
  var S = window.CreatorSettings, C = window.creator, O = window.LiteIntoOthers;
  if (!S || !S.addPanel || !C || !C.intoOthers || !O) return;
  var el = S.ui.el, box = null;
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]; }); }
  function copyText(s) { return navigator.clipboard.writeText(s); }
  var oth = O.make({C: C, TX: window.LITE_TEXT || {}, esc: esc, copyText: copyText, paint: function () { if (box) box.innerHTML = oth.panelHTML(); }});
  var css = document.createElement('style');
  css.textContent = [
    '.oth-panel{padding:4px 16px;border-radius:var(--r-lg);background:var(--card);border:1px solid var(--card-stroke)}',
    '.oth-panel .srow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 16px;align-items:center;padding:14px 0}.oth-panel .srow+.srow{border-top:1px solid var(--divider)}',
    '.oth-panel .k{font-size:14px;color:var(--t1)}.oth-panel .k:nth-last-child(2){grid-row:1/span 2}.oth-panel .v{grid-column:1;font-size:12.5px;line-height:18px;color:var(--t2)}',
    '.oth-panel .r{grid-column:2;grid-row:1/span 2;display:flex;align-items:center;gap:8px}.oth-panel .small{padding:12px 0;font-size:12.5px;color:var(--t2)}',
    '.oth-panel .keystate{display:flex;align-items:center;gap:8px;padding:10px 0;font-size:13px;color:var(--t2)}.oth-panel .keystate.ok{color:var(--ok)}.oth-panel .keystate.bad{color:var(--crit)}'].join('\n');
  document.head.append(css);
  S.addPanel({id: 'others', title: oth.t('oth.row'), summary: oth.t('oth.rowSub'), group: 'AI', after: 'providers',
    icon: 'M4 6h7a2 2 0 012 2v5M10 3l3 3-3 3M16 14H9a2 2 0 01-2-2V7',
    build: function () {
      if (!box) {
        box = el('div', 'oth-panel');
        box.addEventListener('click', function (e) { var b = e.target.closest('[data-act]'), fn = b && !b.disabled && oth.acts[b.dataset.act]; if (fn) { e.preventDefault(); fn(b); } });
      }
      box.innerHTML = oth.panelHTML(); oth.load();
      return [{title: '', sub: oth.t('oth.rowSub'), node: box}];
    }});
})();
