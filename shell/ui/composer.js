// 说话框多行（长要求发送前只有一行，前文被推到屏幕外）：项目页 #prompt 和首页 #home-prompt 是 textarea
// 跟着字自己变高（最多 maxRows 行，再多出滚动条）；回车发送，Shift+回车换行；输入法正在拼字时回车只是选字，不发送。
// 别的代码照旧只读写 .value：这里把这一个框的 value 包了一层，程序改了字（放回没递到的话、@ 文件、清空）高度也跟着变。
// 找文件的菜单开着时回车是选那一项（files-panel.js 在捕获阶段先拿走这一下并 stopImmediatePropagation），这里不再发送。
(function (root) {
  'use strict';
  var NATIVE = Object.getOwnPropertyDescriptor(root.HTMLTextAreaElement.prototype, 'value');
  function fit(box, maxRows) {
    var cs = root.getComputedStyle(box), line = parseFloat(cs.lineHeight) || 22;
    var pad = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0), max = Math.round(line * maxRows + pad);
    box.style.height = 'auto';
    var want = Math.min(box.scrollHeight, max);
    box.style.height = Math.max(want, Math.round(line + pad)) + 'px';
    box.style.overflowY = box.scrollHeight > max + 1 ? 'auto' : 'hidden';
    box.classList.toggle('multi', want > line + pad + 2);
  }
  function multiline(box, form, opt) {
    if (!box || box.tagName !== 'TEXTAREA' || box._multiline) return box;
    var maxRows = (opt && opt.maxRows) || 8;
    box._multiline = true;
    Object.defineProperty(box, 'value', {configurable: true, get: function () { return NATIVE.get.call(this); },
      set: function (v) { NATIVE.set.call(this, v); fit(this, maxRows); }});
    box.addEventListener('input', function () { fit(box, maxRows); });
    box.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter' || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey || e.isComposing || e.keyCode === 229 || e.defaultPrevented) return;
      e.preventDefault();
      // 和原来单行框按回车一样：发送键灰着（没项目、上一句还在发、软件出错、图还在存）时回车什么也不做
      var send = form && form.querySelector('button:not([type]), button[type=submit]');
      if (!form || (send && send.disabled)) return;
      if (typeof form.requestSubmit === 'function') form.requestSubmit(); else if (form) form.dispatchEvent(new Event('submit', {cancelable: true, bubbles: true}));
    });
    new root.ResizeObserver(function () { if (box.offsetWidth) fit(box, maxRows); }).observe(box);
    fit(box, maxRows);
    return box;
  }
  root.CreatorComposer = {multiline: multiline, fit: fit};
})(window);
