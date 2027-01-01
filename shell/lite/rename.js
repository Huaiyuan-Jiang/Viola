// 左栏项目改名：在项目上点右键（或键盘的菜单键）出「改名」。只改小薇里显示的名字，磁盘上的文件夹不动；清空就回到文件夹名。
// 名字存进项目设置（主进程 creator:rename-project → 后台 interface_bridge.py 的 rename），首页、标题、通知读的都是它。
'use strict';
(function () {
  var C = window.creator, S = window.LiteShelf;
  if (!C || !C.renameProject || !S) return;
  var list = document.getElementById('projList'), menu = document.createElement('button'), from = null;
  function t(k) { return S.word(k); }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); }
  function why(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']*': /, '').replace(/^(\w*Error: )+/, ''); }
  menu.type = 'button'; menu.className = 'selmenu'; menu.id = 'projMenu'; menu.hidden = true; menu.textContent = t('rename.menu'); document.body.appendChild(menu);
  function hide() { menu.hidden = true; }

  list.addEventListener('contextmenu', function (e) {
    var item = e.target.closest && e.target.closest('[data-proj]'); if (!item) return;
    e.preventDefault(); from = item.dataset.proj; menu.hidden = false;
    var r = item.getBoundingClientRect(), x = e.clientX || r.right, y = e.clientY || r.top;   // 键盘叫出来的没有坐标
    menu.style.left = Math.max(4, Math.min(innerWidth - menu.offsetWidth - 4, x)) + 'px'; menu.style.top = Math.max(4, Math.min(innerHeight - menu.offsetHeight - 4, y)) + 'px';
    menu.focus({preventScroll: true});
  });
  document.addEventListener('mousedown', function (e) { if (e.target !== menu) hide(); }, true);
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') hide(); });
  window.addEventListener('blur', hide); list.addEventListener('scroll', hide);
  menu.onclick = function () { hide(); ask(from); };

  function ask(folder) {
    var now = S.nameOf(folder), own = String(folder).split(/[\\/]/).filter(Boolean).pop() || '';
    var d = document.createElement('dialog'), busy = false; d.className = 'pickdlg rendlg';
    d.innerHTML = '<form novalidate><h2>' + esc(t('rename.title')) + '</h2><input class="rn-in" maxlength="60" autocomplete="off" spellcheck="false" aria-label="' + esc(t('rename.title')) + '" value="' + esc(now) + '" placeholder="' + esc(own) + '">' +
      '<p class="path">' + esc(t('rename.hint')) + '</p><div class="acts"><span class="st" role="status"></span><button type="button" class="btn soft sm" data-rn="no">' + esc(t('home.pickCancel')) + '</button><button type="submit" class="btn lime sm">' + esc(t('rename.ok')) + '</button></div></form>';
    var input = d.querySelector('input'), buttons = d.querySelectorAll('button');
    function shut() { d.close(); d.remove(); }
    function lock(on) { busy = on; Array.prototype.forEach.call(buttons, function (b) { b.disabled = on; }); input.readOnly = on; }
    d.querySelector('[data-rn=no]').onclick = shut;
    d.oncancel = function (e) { e.preventDefault(); if (!busy) shut(); };
    d.querySelector('form').onsubmit = function (e) {
      e.preventDefault(); if (busy) return; var name = input.value.trim(); if (name === now) return shut();
      lock(true); d.querySelector('.st').textContent = '';
      C.renameProject(folder, name).then(function (r) { shut(); return S.renamed(folder, r.name); }, function (x) { lock(false); d.querySelector('.st').textContent = why(x); });
    };
    document.body.appendChild(d); d.showModal(); input.focus(); input.select();
  }
})();
