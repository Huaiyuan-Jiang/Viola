// 匿名用量统计的说明框：旧界面（index.html）、新界面（lite/index.html）和第一次选界面那一页（lite/choose.html）用的是这同一份。
// 下面几条是定好的规矩，别顺手改，telemetry-notice.test.cjs 守着：
// 打开软件就出，排在新手引导前面。只有「不再提醒」（大，主按钮）和「同意」（小）两个按钮，点哪个统计都开着，点过不再弹；框里没有关掉统计的按钮，也不放链接，只写清去设置的哪一页哪一项关。
// 出现在屏幕上那一刻告诉后台（shown），从那以后才发；没点就关了软件，下次再弹。以前自己关掉过统计的人，头一句照实说「重新打开了」，他们要等点过按钮才记、才发（telemetry-ipc.cjs）。
// 字都从后台来（telemetry_names.json 的 text），和 README、文档、代码真发的是同一份。
(function (root) {
  'use strict';
  var doc = root.document, settled = null, failed = 0;
  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function call(op, value) { return root.creator && typeof root.creator.telemetry === 'function' ? Promise.resolve().then(function () { return root.creator.telemetry(op, value); }) : Promise.resolve(null); }
  // 说明从标题栏下沿开始盖：标题栏只留最小化、最大化、关窗口能点，不点按钮也能关软件；后面的界面点不到、Tab 跳不过去、也抢不走光标。回一个还原的函数
  function freeze(host) {
    var held = [];
    (function walk(box) {
      [].forEach.call(box.children, function (n) {
        if (n === host || n.inert || (n.matches && n.matches('.titlebar [data-window], script, style, link'))) return;
        if (n.querySelector && n.querySelector('.titlebar, [data-window]')) return walk(n);
        n.inert = true; held.push(n);
      });
    })(doc.body);
    return function () { held.forEach(function (n) { n.inert = false; }); };
  }
  function ask(st) {
    if (doc.getElementById('tl-ask')) return Promise.resolve(null);
    var W = st.words;
    return new Promise(function (done) {
      var host = el('div', 'tl-ask'), box = el('div', 'tl-box'), list = el('ul', 'tl-list'), act = el('div', 'tl-act'), said = el('p', 'tl-said');
      host.id = 'tl-ask';
      box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-labelledby', 'tl-ask-title'); said.setAttribute('role', 'alert');
      var title = el('h2', 'tl-title', W.title); title.id = 'tl-ask-title'; title.tabIndex = -1;
      W.sent.forEach(function (s) { list.append(el('li', '', s)); });
      var agree = el('button', 'tl-agree', W.agree), hide = el('button', 'tl-hide', W.hide); agree.type = hide.type = 'button'; agree.id = 'tl-agree'; hide.id = 'tl-hide';
      agree.onclick = function () { pick('agree', agree); }; hide.onclick = function () { pick('dismiss', hide); };
      act.append(agree, hide);
      box.append(title, el('p', st.hold ? 'tl-lead tl-again' : 'tl-lead', st.hold ? W.leadAgain : W.lead), el('p', 'tl-sub', W.sentTitle), list, el('p', 'tl-p', W.never), el('p', 'tl-p tl-off', W.off), el('p', 'tl-p tl-both', W.both), act, said);
      host.append(box);
      function keys(ev) {
        if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); return; }
        if (ev.key !== 'Tab') return;
        ev.preventDefault(); ev.stopPropagation();
        (doc.activeElement === (ev.shiftKey ? hide : agree) ? (ev.shiftKey ? agree : hide) : (ev.shiftKey ? hide : agree)).focus();
      }
      function pick(which, from) {
        hide.disabled = agree.disabled = true; said.textContent = '';
        function close(r) { doc.removeEventListener('keydown', keys, true); host.remove(); thaw(); done(r); }
        // 再点一次还是存不下（设置文件坏了、盘满了）：收起来让人先用软件，下次打开再弹
        call('notice', which).then(close, function () { if (++failed > 1) return close(null); said.textContent = W.fail; hide.disabled = agree.disabled = false; from.focus(); });
      }
      var top = doc.querySelector('.titlebar'); if (top) host.style.top = Math.round(top.getBoundingClientRect().bottom) + 'px';
      doc.addEventListener('keydown', keys, true); doc.body.append(host); var thaw = freeze(host); title.focus();
      // 真的画出来、窗口也看得见了才算出现过：先等两帧，窗口还收着就等它露出来
      var seen = function () { if (doc.hidden) return doc.addEventListener('visibilitychange', seen, {once: true}); root.requestAnimationFrame(function () { root.requestAnimationFrame(function () { if (host.isConnected) call('shown').catch(function () {}); }); }); };
      seen();
    });
  }
  // 打开软件时问一次后台要不要弹。引导（ui/onboard.js）等这个回来再出：不用弹的马上回，弹了的等点过按钮
  function check() {
    return settled || (settled = call('status').then(function (st) { return !st || st.asked || st.checking || !st.words || !doc.body ? null : ask(st); }, function () { return null; }));
  }
  root.CreatorNotice = {ask: ask, check: check};
  if (/[?&]behind(?:[=&]|$)/.test(root.location && root.location.search || '')) { settled = Promise.resolve(null); return; }   // 备在新界面后面的那一页（second-page.cjs）：前面那一页已经弹了
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', check); else check();
})(window);
