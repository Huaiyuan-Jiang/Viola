// 新界面的设置：点左栏「设置」（或 Ctrl+,），左栏右边整块换成旧界面那一页设置，不切到旧界面。
// 设置页本身在 lite/settings.html（一个同来处的框，里面是旧界面的 ui/settings.js 和挂栏目的那些文件，原样不改），这里只管外面：
// 第一次打开时建框、之后藏起来留着（框里的文件向主进程挂了回调，拆了再建会越挂越多）；点左栏别处、小房子就收起；关掉以后告诉新界面重读要跟着变的东西。
// 用法：LiteSettings.bind({theme, folder, openFolder, home, aiChanged, closed, label}) 一次；LiteSettings.open(栏目, 行) 打开，栏目、行都可以不给。
(function (root) {
  'use strict';
  var doc = root.document, B = {}, frame = null, ready = null, readyDone = null, shown = false, gen = 0;
  function call(name, a) { if (typeof B[name] === 'function') { try { return B[name](a); } catch (e) { return undefined; } } return undefined; }
  // 框里的设置页调这些（lite/settings-frame.js 的 call）
  var hooks = {
    ready: function () { if (readyDone) readyDone(true); },
    close: function () { close(); },
    theme: function (pref) { call('theme', pref); return true; },
    motion: function (on) { call('motion', on); return true; },
    folder: function () { return call('folder') || null; },
    openFolder: function (f) { close(); call('openFolder', f); },
    home: function () { close(); call('home'); },
    aiChanged: function () { call('aiChanged'); }};
  function make() {
    if (frame) return ready;
    var main = doc.getElementById('main');
    frame = doc.createElement('iframe');
    frame.id = 'setFrame'; frame.className = 'set-frame'; frame.hidden = true;
    if (B.label) { frame.title = B.label; frame.setAttribute('aria-label', B.label); }
    ready = new Promise(function (done) {
      readyDone = done;
      // 框里的脚本出了错、没说「好了」：加载完再等两秒就照它现在的样子用（open 会看框里有没有设置页）
      frame.addEventListener('load', function () { setTimeout(function () { done(false); }, 2000); });
    });
    frame.src = 'settings.html';
    (main || doc.body).appendChild(frame);
    return ready;
  }
  function inner() { try { return frame && frame.contentWindow && frame.contentWindow.LiteSettingsFrame; } catch (e) { return null; } }
  function open(panel, key) {
    var my = ++gen;
    shown = true; mark();
    return make().then(function () {
      if (my !== gen || !shown) return false;
      var f = inner();
      if (!f || !f.ready) { shown = false; mark(); call('failed'); return false; }
      frame.hidden = false;
      try { frame.focus(); } catch (e) { /* 拿不到焦点也照样看得见 */ }
      return f.open(panel || null, key || null);
    });
  }
  function close() {
    if (!shown) return;
    shown = false; gen++; mark();
    if (frame) frame.hidden = true;
    // 焦点还留在藏起来的框里时，复制、快捷键都落在框上（对话里选的字复制不出来）：交回打开它的齿轮
    var g = doc.getElementById('gearBtn'); if (g) g.focus({preventScroll: true}); else window.focus();
    call('closed');
  }
  function mark() { var g = doc.getElementById('gearBtn'); if (g) { g.classList.toggle('sel', shown); if (shown) g.setAttribute('aria-current', 'page'); else g.removeAttribute('aria-current'); } }
  // 设置开着时点左栏别的（小房子、项目、新建）或标题栏上的小房子：先收起设置，那一下照常起作用
  doc.addEventListener('click', function (e) {
    if (!shown || !e.target || !e.target.closest) return;
    var hit = e.target.closest('#rail button, #homeBtn');
    if (hit && hit.id !== 'gearBtn') close();
  }, true);
  root.LiteSettings = {bind: function (o) { B = o || {}; }, open: open, close: close, isOpen: function () { return shown; }, hooks: hooks};
})(window);
