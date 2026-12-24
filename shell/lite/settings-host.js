// 新界面的设置：点左栏「设置」（或 Ctrl+,），左栏右边整块换成旧界面那一页设置，不切到旧界面。
// 设置页本身在 lite/settings.html（一个同来处的框，里面是旧界面的 ui/settings.js 和挂栏目的那些文件，原样不改），这里只管外面：
// 第一次打开时建框、之后藏起来留着（框里的文件向主进程挂了回调，拆了再建会越挂越多）；点左栏别处、小房子就收起；关掉以后告诉新界面重读要跟着变的东西。
// 设置开着时，背后的对话和成员栏（#stage、#team）设成 inert：键盘、鼠标都碰不到，只剩左栏、标题栏和设置本身；关掉时恢复，焦点交回打开设置的地方。
// 用法：LiteSettings.bind({theme, motion, fx, folder, pickFolder, home, aiChanged, failed, closed, label}) 一次；LiteSettings.open(栏目, 行) 打开，栏目、行都可以不给。
(function (root) {
  'use strict';
  var doc = root.document, B = {}, frame = null, ready = null, readyDone = null, shown = false, gen = 0, opener = null;
  function call(name, a) { if (typeof B[name] === 'function') { try { return B[name](a); } catch (e) { return undefined; } } return undefined; }
  // 框里的设置页调这些（lite/settings-frame.js 的 call）
  var hooks = {
    ready: function () { if (readyDone) readyDone(true); },
    close: function () { close(); },
    theme: function (pref) { call('theme', pref); return true; },
    motion: function (on) { call('motion', on); return true; },
    fx: function (v) { call('fx', v); return true; },   // 消息动效存在主进程，没有存储事件：框里改了直接告诉这边
    folder: function () { return call('folder') || null; },
    // 接入引导里「打开已有文件夹」：和旧界面一样回 true（开好了）/ false（没选）/ 抛错（开不了，引导那页照实说）。开好了才收起设置
    pickFolder: function () {
      if (typeof B.pickFolder !== 'function') return Promise.resolve(false);
      return Promise.resolve().then(function () { return B.pickFolder(); }).then(function (ok) { if (ok) close(); return !!ok; });
    },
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
  function seen(n) { return !!n && n.isConnected && !n.closest('[inert]') && n.getClientRects().length > 0; }
  function open(panel, key) {
    var my = ++gen;
    if (!shown) { var a = doc.activeElement; opener = a && a !== doc.body && a !== frame ? a : null; }
    shown = true; mark();
    return make().then(function () {
      if (my !== gen || !shown) return false;
      var f = inner();
      if (!f || !f.ready) { shown = false; mark(); refocus(); call('failed'); return false; }
      frame.hidden = false;
      try { frame.focus(); } catch (e) { /* 拿不到焦点也照样看得见 */ }
      return f.open(panel || null, key || null);
    });
  }
  function close() {
    if (!shown) return;
    shown = false; gen++; mark();
    var f = inner(); if (f && f.hidden) { try { f.hidden(); } catch (e) { /* 框里收不了尾：下次打开照样从头画 */ } }   // 框里还开着的新手教程一起收掉
    if (frame) frame.hidden = true;
    var to = call('closed');
    // 焦点还留在藏起来的框里时，复制、快捷键都落在框上（对话里选的字复制不出来）：交回打开它的地方；新界面自己要放焦点的（接入页重看清单）回元素
    refocus(to && to.nodeType === 1 ? to : null);
  }
  function refocus(to) {
    var g = doc.getElementById('gearBtn'), n = seen(to) ? to : seen(opener) ? opener : seen(g) ? g : null;
    opener = null;
    if (n) n.focus({preventScroll: true}); else { if (doc.activeElement && doc.activeElement.blur) doc.activeElement.blur(); root.focus(); }
  }
  function mark() {
    var g = doc.getElementById('gearBtn'); if (g) { g.classList.toggle('sel', shown); if (shown) g.setAttribute('aria-current', 'page'); else g.removeAttribute('aria-current'); }
    ['stage', 'team'].forEach(function (id) { var n = doc.getElementById(id); if (n) n.inert = shown; });
    var r = doc.getElementById('rail'); if (r) r.classList.toggle('set-open', shown);   // 左栏只亮「设置」一格（下面盖着的首页、项目不亮）
  }
  // 设置开着时点左栏别的（小房子、项目、新建）或标题栏上的小房子：先收起设置，那一下照常起作用
  doc.addEventListener('click', function (e) {
    if (!shown || !e.target || !e.target.closest) return;
    var hit = e.target.closest('#rail button, #homeBtn');
    if (hit && hit.id !== 'gearBtn') close();
  }, true);
  // prepare：空闲时先把框建好（只加载，不画、不查后台），第一次点开就不用等
  root.LiteSettings = {bind: function (o) { B = o || {}; }, prepare: function () { make(); }, open: open, close: close, isOpen: function () { return shown; }, hooks: hooks};
})(window);
