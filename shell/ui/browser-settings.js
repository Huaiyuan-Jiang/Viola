/* 内置浏览器在主窗口里的两个入口：左栏的「浏览器」按钮，设置里的「浏览器」一栏（ui/settings.js 的 PANELS.browser 照 window.CreatorBrowserSettings 画）。
   打开、清除登录都交给主进程（browser/host.cjs 的 browser:op）。字一律用 textContent 写。 */
(function (root) {
  'use strict';
  var doc = root.document;
  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = root.CreatorMac ? root.CreatorMac.say(text) : text; return e; }
  function button(cls, text, on) { var b = el('button', cls, text); b.type = 'button'; b.onclick = on; return b; }
  function message(node, text) { node.textContent = text; node.classList.remove('hidden'); }
  function open(api, feedback) {
    if (api && typeof api.browser === 'function') api.browser('open').then(function () {
      if (feedback) feedback.classList.add('hidden');
    }).catch(function () {
      if (!feedback) {
        feedback = doc.getElementById('browser-error');
        if (!feedback) { feedback = el('div', 'set-desc'); feedback.id = 'browser-error'; nav.after(feedback); }
      }
      message(feedback, '浏览器没打开，请重试。');
    });
  }

  // 设置里的一栏：三节，打开浏览器、登录信息（清除所有登录要先确认一次）、AI 发布前问你
  function build(api) {
    var openError = el('div','set-desc hidden'), trustError = el('div','set-desc hidden');
    var below = el('div', 'set-confirm hidden');
    var done = el('div', 'set-desc hidden', '已清除所有登录');
    var clear = button('btn sm', '清除所有登录', function () { below.classList.remove('hidden'); done.classList.add('hidden'); });
    below.append(el('div', 'set-name', '清除所有登录？'), el('div', 'set-desc', '清除后，在浏览器里登录过的网站都要重新登录'));
    var row = el('div', 'set-ctl');
    row.append(button('btn sm danger', '清除', function () {
      var retry = this; retry.disabled = true;
      api.browser('clear').then(function (r) {
        if (r === true) { below.classList.add('hidden'); message(done, '已清除所有登录'); }
        else message(done, r && r.failed === 'cache' ? '已清除登录，缓存没清完。请重试。' : '未能清除所有登录，请重试。');
      }).catch(function () { message(done, '未能确认是否已清除登录，请重试。'); }).finally(function () { retry.disabled = false; });
    }), button('btn sm', '取消', function () { below.classList.add('hidden'); }));
    below.append(row);
    // 两句照实说做不到的：发布按钮是按字认的，认不全；登录文件在这台电脑上，安全隔离关着时成员自己去读，守门只拦得住常见写法。隔离默认关、开关在「通用」的「安全隔离」、开了以后读不到（tests/test_lowbox.py），拼字符的写法守门拦不住，记在 发布说明 的「已知的限制」
    var note = el('div', '');
    note.append(el('div', 'set-desc', '软件按按钮上的字认发布按钮，叫法认不出的可能拦不住。第一次在新网站上让 AI 发东西，请看着它操作'),
      el('div', 'set-desc', '安全隔离关着时（默认关），AI 能读到这里存的登录，软件只拦得住常见的写法。要让它读不到，到「通用 → 安全隔离」打开'));
    note.style.fontSize = '12px';
    // 「对话里说了发就直接发」：默认关（主进程 browser:op 的 trust-on / trust-off，状态随 status 回来）
    var trust = el('div', 'set-ctl');
    var on = button('btn sm', '开', function () { set(true); }), off = button('btn sm', '关', function () { set(false); });
    function show(v) { on.classList.toggle('sel', v); off.classList.toggle('sel', !v); on.setAttribute('aria-pressed', String(v)); off.setAttribute('aria-pressed', String(!v)); }
    var revision = 0;
    function read() {
      var seq = ++revision;
      return api.browser('status').then(function (s) { if (seq === revision) show(!!(s && s.trust)); })
        .catch(function () { if (seq === revision) message(trustError, '读不到发布设置，请重新打开设置。'); });
    }
    function set(v) {
      revision++; on.disabled = off.disabled = true;
      api.browser(v ? 'trust-on' : 'trust-off').then(function () { show(v); trustError.classList.add('hidden'); })
        .catch(function () { message(trustError, '发布设置没保存，请重试。'); return read(); })
        .finally(function () { on.disabled = off.disabled = false; });
    }
    trust.append(on, off); show(false); read();
    return [
      {title: '内置浏览器', rows: [{key: 'browser-open', name: '浏览器窗口', words: '浏览器 网页 登录 抖音',
        desc: ['在这里登录过的网站，关掉软件再开也不用重登。AI 可以用它帮你打开网页、填表、上传文件', openError], control: button('btn sm', '打开浏览器', function () { open(api,openError); })}]},
      {title: '登录信息', rows: [{key: 'browser-clear', name: '清除所有登录', words: '登录 Cookie 清除 退出 隐私',
        desc: ['登录信息只存在这台电脑上，不交给 AI，也不会随反馈发出去。AI 只看得到网页上的内容，看不到你输的密码', done], control: clear, below: below}]},
      {title: 'AI 发布前问你', sub: 'AI 填好内容后，会停在发布前，等你在浏览器里点「发出去」', rows: [{key: 'browser-trust', name: '对话里说了发就直接发', words: '发布 直接发 确认卡',
        desc: ['默认关。打开后，你在当前对话里说过要发，AI 会直接点发布、不再出卡。软件按字认你说没说要发，可能认错', note, trustError], control: trust}]}];
  }

  root.CreatorBrowserSettings = {summary: '登录过的网站、AI 发布前问你', build: build};
  // 左栏的按钮
  var nav = doc.getElementById('nav-browser');
  if (nav) nav.addEventListener('click', function () { open(root.creator); });
})(typeof window !== 'undefined' ? window : globalThis);
