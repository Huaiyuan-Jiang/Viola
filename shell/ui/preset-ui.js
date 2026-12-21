/* 说话框旁边的「预设」：点开列出软件自带的预设（presets/预设/，由 preset-ipc.cjs 读），点一个就开工。
   说话框里已经 @ 了素材：直接发给 Viola（带队成员），对话里只显示「用预设「名字」开工。素材：…」，Viola 收到的话里多一句让它先跑 preset start。
   还没加素材：把那句开工的话填进说话框，等用户加上素材自己点发送（Viola 照 preset 插件那一行认得「预设「名字」」）。
   只读写说话框里的字，发话走 renderer.js 给的 send（和说话框发话同一条路），不碰磁盘。字都在 preset-copy.js。 */
(function (root) {
  'use strict';
  var REF = /@「([^」\n]{1,400})」/g;
  var opt = null, pop = null, list = null, note = null, cache = null, open = false;
  function C() { return root.PresetCopy; }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function refs(text) { var out = [], m; REF.lastIndex = 0; while ((m = REF.exec(text))) if (out.indexOf(m[1]) < 0) out.push(m[1]); return out; }
  function style() {
    if (document.getElementById('preset-style')) return;
    var s = el('style'); s.id = 'preset-style';
    s.textContent = '.ab-preset{height:34px;flex:none;border:0;border-radius:var(--r-pill);background:transparent;color:var(--t2);font:inherit;font-size:13px;padding:0 10px;cursor:pointer}' +
      '.ab-preset:hover,.ab-preset:focus-visible,.ab-preset.on{background:var(--subtle-hover);color:var(--t1)}' +
      '.preset-pop{position:absolute;left:0;right:0;bottom:calc(100% + 8px);background:var(--card);border:1px solid var(--card-stroke);border-radius:var(--r-xl);box-shadow:var(--sh-flyout);padding:12px;z-index:30;max-height:60vh;overflow:auto}' +
      '.preset-pop h3{margin:0 0 4px;font-size:14px;color:var(--t1)}.preset-pop .preset-hint{margin:0 0 10px;font-size:12px;color:var(--t3)}' +
      '.preset-pop ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(min(220px,100%),1fr));gap:8px}' +
      '.preset-pop button.preset-item{display:block;width:100%;text-align:left;border:1px solid var(--divider);border-radius:var(--r-md);background:transparent;padding:10px 12px;cursor:pointer;font:inherit;color:var(--t1)}' +
      '.preset-pop button.preset-item:hover,.preset-pop button.preset-item:focus-visible{background:var(--subtle-hover);border-color:var(--accent)}' +
      '.preset-pop .preset-name{display:block;font-weight:600;font-size:13px;white-space:normal;overflow-wrap:anywhere}.preset-pop .preset-line{display:block;margin-top:3px;font-size:12px;color:var(--t2);line-height:1.45}' +
      '.preset-pop .preset-note{margin:10px 0 0;font-size:12px;color:var(--t2)}.preset-pop .preset-note:empty{display:none}';
    document.head.append(s);
  }
  function say(text) { if (note) note.textContent = text || ''; }
  function close() { open = false; if (pop) pop.hidden = true; if (opt && opt.button) opt.button.classList.remove('on'); }
  function draw(items) {
    list.replaceChildren();
    if (!items.length) { say(C().empty); return; }
    items.forEach(function (p) {
      var li = el('li'), b = el('button', 'preset-item'); b.type = 'button';
      b.append(el('span', 'preset-name', p.name), el('span', 'preset-line', p.line));
      b.onclick = function () { choose(p); };
      li.append(b); list.append(li);
    });
  }
  function load() {
    if (cache) { draw(cache); return; }
    say(C().loading);
    Promise.resolve().then(function () { return opt.api.jobPresets(); }).then(function (items) {
      cache = Array.isArray(items) ? items : []; say(''); draw(cache);
    }, function () { say(C().readFailed); });
  }
  function fail(why) { open = true; pop.hidden = false; opt.button.classList.add('on'); say(C().notSent(String(why || ''))); }
  function toggle() {
    if (open) { close(); return; }
    open = true; pop.hidden = false; opt.button.classList.add('on'); say(''); load();
  }
  function choose(p) {
    var box = opt.prompt, folder = opt.folder && opt.folder();
    if (!folder) { say(C().noProject); return; }
    var have = refs(box.value);
    if (!have.length) {   // 还没素材：把开工的话放进说话框，素材由用户加
      box.value = C().say(p.name) + C().material + box.value.replace(/^\s+/, '');
      box.dispatchEvent(new Event('input', {bubbles: true}));
      close(); box.focus();
      return;
    }
    var extra = box.value.trim(), shown = C().say(p.name) + C().material + extra;
    var text = shown + '\n（照预设开工：先运行 preset start ' + p.id + ' ' + have.map(function (f) { return /\s/.test(f) ? '"' + f + '"' : f; }).join(' ') + '，照它给的参数和规矩做；我这句话里另外说的排在预设前面。）';
    close();
    // 交给后台的短话压成一行、最多 200 字：桥接不收带换行的短话（interface_bridge.py 的 ask），收不到就把给小薇的整段连 preset start 露在对话里；核心也只留 200 字
    var flat = shown.split(/\s+/).join(' ').trim(); if (flat.length > 200) flat = flat.slice(0, 199) + '…';
    Promise.resolve().then(function () { return opt.send(text, flat); }).then(function (r) {
      if (r && r.ok === false) { fail(r.why); return; }
      if (box.value.trim() === extra) { box.value = ''; box.dispatchEvent(new Event('input', {bubbles: true})); }
    }, function (e) { fail(e && e.message || e); });
  }
  // opt：host 说话框的 form，prompt 说话框，api（jobPresets），folder() 现在打开的项目，send(text, shown) 发给 Viola
  // 整个接入包在 try 里：它在 renderer.js 顶层被调，这里出任何错都不能让后面的页面代码停掉，最多是没有「预设」按钮
  function attach(o) {
    try { build(o); } catch (e) { opt = null; if (root.console) root.console.warn('预设入口没接上', e); }
  }
  function build(o) {
    if (opt || !o || !o.host || !o.prompt || !root.PresetCopy) return;
    opt = o; style();
    var b = el('button', 'ab-preset', C().button); b.type = 'button'; b.title = C().buttonTip; b.setAttribute('aria-label', C().buttonTip); b.setAttribute('aria-haspopup', 'dialog');
    opt.button = b; b.onclick = toggle;
    pop = el('div', 'preset-pop'); pop.hidden = true; pop.setAttribute('role', 'dialog'); pop.setAttribute('aria-label', C().title);
    pop.append(el('h3', null, C().title), el('p', 'preset-hint', C().hint));
    list = el('ul'); note = el('p', 'preset-note'); pop.append(list, note);
    if (getComputedStyle(o.host).position === 'static') o.host.style.position = 'relative';
    var at = o.host.querySelector('#at-file');
    o.host.insertBefore(b, at || o.prompt.nextSibling);
    o.host.append(pop);
    document.addEventListener('keydown', function (e) { if (open && e.key === 'Escape') close(); });
    document.addEventListener('mousedown', function (e) { if (open && !pop.contains(e.target) && e.target !== b) close(); });
  }
  root.PresetUI = {attach: attach, refs: refs};
})(window);
