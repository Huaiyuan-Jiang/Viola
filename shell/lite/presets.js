/* 新界面说话框旁边的「预设」（和旧界面 ui/preset-ui.js 同一个意思）：点开是软件自带的预设清单（主进程 preset-ipc.cjs 读 presets/预设/<编号>/预设.json），
   点一个就照它开工，开工走 lite.js 的说话那条路（lite.say 带上预设编号，主进程认编号、在给 Viola 的话后面加 preset start）。
   清单每次点开都重新读：presets/预设/ 下新加一份 预设.json，下次点开就在，页面不用改。只画名字和那一句说明，参数和规矩由 preset 插件交给 Viola。
   opt：api（creator，用 jobPresets）、t（取字）、button、pop、hint()（这时点一个会怎样）、choose(p)（真开工：lite.js 决定先选素材还是直接发） */
(function (root) {
  'use strict';
  var opt = null, open = false, items = [], ask = 0;
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function buttons() { return Array.prototype.slice.call(opt.pop.querySelectorAll('.pp-item')); }
  function note(text) { var n = opt.pop.querySelector('.pp-note'); if (n) n.textContent = text || ''; }
  function draw() {
    var list = opt.pop.querySelector('.pp-list'); list.replaceChildren();
    items.forEach(function (p) {
      var li = el('li'), b = el('button', 'pp-item'); b.type = 'button'; b.dataset.id = p.id;
      b.append(el('span', 'pp-nm', p.name), el('span', 'pp-ln', p.line));
      b.onclick = function () { close(false); opt.choose(p); };
      li.append(b); list.append(li);
    });
  }
  function load() {
    var mine = ++ask;
    note(opt.t('preset.loading'));
    Promise.resolve().then(function () { return opt.api.jobPresets(); }).then(function (got) {
      if (mine !== ask || !open) return;
      items = (Array.isArray(got) ? got : []).filter(function (p) { return p && typeof p.id === 'string' && typeof p.name === 'string'; });
      draw(); note(items.length ? '' : opt.t('preset.empty'));
      var first = buttons()[0]; if (first) first.focus();
    }, function () { if (mine === ask && open) note(opt.t('preset.readFailed')); });
  }
  function show() {
    open = true;
    var p = opt.pop; p.replaceChildren();
    var hd = el('div', 'pp-hd'); hd.append(el('b', null, opt.t('preset.title')), el('span', null, opt.hint()));
    p.append(hd, el('ul', 'pp-list'), el('p', 'pp-note'));
    p.hidden = false; opt.button.classList.add('on'); opt.button.setAttribute('aria-expanded', 'true');
    if (items.length) draw();   // 上次读到的先画着，读回来再换：点开不闪空
    load();
  }
  function close(back) {
    if (!open) return;
    open = false; ask++; opt.pop.hidden = true; opt.button.classList.remove('on'); opt.button.setAttribute('aria-expanded', 'false');
    if (back) opt.button.focus();
  }
  function attach(o) {
    if (opt || !o || !o.button || !o.pop || !o.api || !o.api.jobPresets) { if (o && o.button) o.button.hidden = true; return; }   // 拿不到清单就不放按钮
    opt = o;
    o.button.onclick = function () { if (open) close(true); else show(); };
    document.addEventListener('mousedown', function (e) { if (open && !o.pop.contains(e.target) && !o.button.contains(e.target)) close(false); }, true);
    document.addEventListener('keydown', function (e) {
      if (!open) return;
      if (e.key === 'Escape') { e.preventDefault(); close(true); return; }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      var bs = buttons(), i = bs.indexOf(document.activeElement); if (!bs.length) return;
      e.preventDefault(); var step = e.key === 'ArrowDown' || e.key === 'ArrowRight' ? 1 : -1;
      bs[i < 0 ? 0 : (i + step + bs.length) % bs.length].focus();
    });
  }
  root.LitePresets = {attach: attach, isOpen: function () { return open; }, close: function () { close(false); }};
})(window);
