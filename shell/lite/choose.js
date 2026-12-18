'use strict';
// 第一次打开时选界面（原型的选择页）。两张卡：简洁界面（新界面）、完整界面（旧界面）。点卡片就选定并进入。
(function () {
  var C = window.creator, TX = window.LITE_TEXT || {};
  function t(k) { return Object.prototype.hasOwnProperty.call(TX, k) ? TX[k] : k; }
  var err = document.getElementById('err');
  Array.prototype.forEach.call(document.querySelectorAll('[data-t]'), function (n) { n.textContent = t(n.dataset.t); });
  Array.prototype.forEach.call(document.querySelectorAll('[data-tip-k]'), function (n) { n.setAttribute('aria-label', t(n.dataset.tipK)); });
  // 两张小示意图（原型 chooseHTML 的图，只用颜色变量画）
  var face = '';
  function pics() {
    document.getElementById('pic-simple').innerHTML = '<svg viewBox="0 0 280 132" preserveAspectRatio="xMidYMid meet"><rect x="0" y="0" width="34" height="132" fill="var(--sunk)"/>' + [14, 40, 66].map(function (y) { return '<rect x="9" y="' + y + '" width="16" height="16" rx="5" fill="var(--surface)"/>'; }).join('') +
      '<rect x="66" y="20" width="120" height="12" rx="6" fill="var(--bubble)"/><rect x="56" y="42" width="168" height="34" rx="8" fill="var(--surface)"/><rect x="64" y="52" width="70" height="14" rx="7" fill="var(--lime)"/><rect x="60" y="100" width="190" height="20" rx="10" fill="var(--surface)"/><circle cx="240" cy="110" r="6" fill="var(--lime)"/>' +
      (face ? '<image href="' + face + '" x="56" y="74" width="30" height="30"/>' : '') + '</svg>';
    document.getElementById('pic-full').innerHTML = '<svg viewBox="0 0 280 132" preserveAspectRatio="xMidYMid meet"><rect width="280" height="132" fill="var(--surface2)"/><rect x="0" y="0" width="34" height="132" fill="var(--sunk)"/>' + [8, 26, 44, 62, 80, 98].map(function (y) { return '<rect x="10" y="' + y + '" width="14" height="12" rx="3" fill="var(--surface)"/>'; }).join('') +
      '<rect x="40" y="6" width="140" height="10" rx="3" fill="var(--sunk)"/>' + [0, 1, 2, 3, 4].map(function (i) { return '<rect x="' + (42 + i * 27) + '" y="22" width="22" height="7" rx="3" fill="var(--surface)"/>'; }).join('') +
      '<rect x="40" y="36" width="140" height="58" rx="4" fill="var(--surface)"/>' + [0, 1, 2].map(function (r) { return '<rect x="40" y="' + (100 + r * 10) + '" width="' + (140 - r * 20) + '" height="7" rx="3" fill="' + ['var(--violet)', 'var(--lime)', 'var(--ink3)'][r] + '" opacity=".6"/>'; }).join('') +
      '<rect x="186" y="6" width="88" height="120" rx="4" fill="var(--surface)"/>' + [0, 1, 2, 3].map(function (i) { return '<rect x="' + (192 + (i % 2) * 40) + '" y="' + (12 + Math.floor(i / 2) * 40) + '" width="36" height="34" rx="4" fill="var(--sunk)"/>'; }).join('') + '</svg>';
  }
  pics();
  // 小薇的头像：软件现有的头像包（creator.pack()），Viola 用 manifest.assign 里给她的角色。没读到头像包就不给 src、缺图就标 data-bad，lite.css 整张藏起来不露空框
  (function (im) { im.addEventListener('error', function () { im.dataset.bad = '1'; }); im.addEventListener('load', function () { delete im.dataset.bad; }); })(document.getElementById('face'));
  C.pack().then(function (p) {
    if (!p || !p.manifest || !p.manifest.characters) return;
    var ch = (p.manifest.assign && p.manifest.assign.viola) || Object.keys(p.manifest.characters)[0];
    face = p.base + '/' + ch + '/idle_m.webp';
    document.getElementById('face').src = p.base + '/' + ch + '/idle_b.webp';
    pics();
  }, function () {});
  function pick(ui) { err.textContent = ''; C.lite.setUi(ui).catch(function (e) { err.textContent = (e && e.message || e); }); }
  document.getElementById('pick-lite').onclick = function () { pick('lite'); };
  document.getElementById('pick-classic').onclick = function () { pick('classic'); };
  Array.prototype.forEach.call(document.querySelectorAll('[data-window]'), function (b) { b.onclick = function () { C.windowControl(b.getAttribute('data-window')); }; });
  document.getElementById('pick-lite').focus();
  window.chooseReady = true;
})();
