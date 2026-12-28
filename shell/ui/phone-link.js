// 「用手机看」那一块：新界面设置里的弹层、旧界面设置「手机与远控」最上面共用（ui/phone-link.css）。
// 一打开就调 creator.remote('phone')：远控服务、口令、Tailscale 通道缺哪样开哪样（remote-ipc.cjs 的 phone），好了就出配对二维码；
// 卡在哪一步就说哪一步，只给一个下一步。二维码一次性、5 分钟过期：开着的时候每 4 分钟悄悄换一张，装 Tailscale 慢也不会扫到过期的。
(function (root) {
  'use strict';
  var RENEW_MS = 4 * 60 * 1000;
  var DOWNLOAD = 'https://tailscale.com/download';
  var T = {
    title: '用手机看',
    sub: '在手机上看片子做到哪、和小薇说话、看成片。',
    busy: '正在准备，第一次要十几秒…',
    step1: '手机装好 Tailscale，登录和这台电脑同一个账号。',
    step1Link: '去下载',
    step2: '用手机相机扫这个码，就进来了。',
    step3: '进来后点「添加到主屏幕」，以后从桌面打开。',
    autoName: '打开小薇就允许手机连',
    autoNote: '开着时，每次打开小薇，同一个 Tailscale 账号的手机都能直接连进来；关着时，每次用手机前要先点一下「用手机看」。',
    autoFail: '没改成，再点一次。',
    addr: '扫不了码就在手机浏览器打开：',
    copy: '复制',
    copied: '已复制',
    missing: ['这台电脑还没装 Tailscale', '手机连电脑要靠它。电脑和手机都装上、登同一个账号，再回来点「再试一次」。'],
    login: ['Tailscale 还没登录', '点屏幕右下角的 Tailscale 图标登录，再回来点「再试一次」。'],
    stopped: ['Tailscale 没连上', '打开 Tailscale，等它显示已连接，再回来点「再试一次」。'],
    unread: ['查不到 Tailscale 的状态', '重开一下 Tailscale，再回来点「再试一次」。'],
    serveLink: ['还差一步：在 Tailscale 里开启 HTTPS', '点「打开 Tailscale 网页」，在网页里点 Enable，再回来点「再试一次」。'],
    serve: ['手机连接没开起来', '再试一次。还不行就重开一下 Tailscale。'],
    failed: ['没准备好', '再试一次。'],
    download: '下载 Tailscale',
    openTs: '打开 Tailscale 网页',
    retry: '再试一次',
    raw: 'Tailscale 的原话'
  };

  // 二维码用 blob 地址：旧界面页面的安全策略不认 data: 图片（新界面认），blob 两边都认
  function qrSrc(r, old) {
    if (old && old.indexOf('blob:') === 0) try { URL.revokeObjectURL(old); } catch (e) { /* 已经没了 */ }
    if (r.svg && typeof Blob === 'function' && URL.createObjectURL) return URL.createObjectURL(new Blob([r.svg], {type: 'image/svg+xml'}));
    return r.qr;
  }
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = root.CreatorMac ? root.CreatorMac.say(text) : text; return n; }
  function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0]; }

  // 「打开小薇就允许手机连」：默认关（手机能连进来是作者自己点开才算，remote-ipc.cjs 的 phoneAuto），只管以后打开软件时开不开远控服务
  function autoRow(api) {
    var wrap = el('div', 'phn-auto'), lab = el('label', 'phn-auto-row'), sw = el('input'), note = el('p', 'phn-note', T.autoNote);
    sw.type = 'checkbox'; sw.setAttribute('role', 'switch'); sw.checked = false; sw.disabled = true;
    lab.append(sw, el('span', '', T.autoName)); wrap.append(lab, note);
    api('phone-auto').then(function (r) { sw.checked = !!(r && r.on); sw.disabled = false; }, function () { sw.disabled = false; });
    sw.addEventListener('change', function () {
      var want = sw.checked; sw.disabled = true;
      api('phone-auto', want).then(function (r) { sw.checked = !!(r && r.on); sw.disabled = false; note.textContent = T.autoNote; },
        function () { sw.checked = !want; sw.disabled = false; note.textContent = T.autoFail; });
    });
    return wrap;
  }

  function mount(box, opts) {
    var o = opts || {}, api = o.api || function () { return Promise.reject(Error('这个版本没有接上远控。')); };
    var open = o.open || function () {}, timer = null, gone = false, busy = false, readyAt = 0;
    box.classList.add('phn');
    box.textContent = '';
    var body = el('div', 'phn-body');
    if (o.head !== false) { var head = el('div', 'phn-head'); head.append(el('h3', 'phn-title', T.title), el('p', 'phn-sub', T.sub)); box.append(head); }   // 旧界面设置里那一节自己有标题
    box.append(body);

    // 设置页重画时这一块会被暂时摘下再挂回去：回来的结果照样画上；只有到点换新二维码时不在页面上，才先不换（挂回来时 wake 再换）
    function alive() { return !gone; }
    function shown() { return box.isConnected !== false; }
    function release() {
      var img=body.querySelector('.phn-qr img');
      if (img && img.src.startsWith('blob:')) URL.revokeObjectURL(img.src);
    }
    function stop() { gone = true; clearTimeout(timer); release(); body.textContent=''; }
    function button(text, cls, fn) { var b = el('button', 'btn sm ' + (cls || ''), text); b.type = 'button'; b.addEventListener('click', fn); return b; }

    function paintBusy() {
      release();
      body.textContent = '';
      var w = el('div', 'phn-ready is-busy');
      var qr = el('div', 'phn-qr phn-qr-wait'); qr.setAttribute('aria-hidden', 'true');
      var side = el('div', 'phn-side'); side.append(el('p', 'phn-wait', T.busy));
      w.append(qr, side); body.append(w);
    }

    function paintReady(r, fresh) {
      var img = body.querySelector('.phn-qr img');
      if (img && !fresh) { img.src = qrSrc(r, img.src); return; }   // 到点换二维码：只换图，别的不动（不闪、不跳）
      body.textContent = '';
      var w = el('div', 'phn-ready');
      var qr = el('figure', 'phn-qr'), pic = el('img'); pic.alt = '手机扫码连上这台电脑的二维码'; pic.src = qrSrc(r, img && img.src); pic.width = 200; pic.height = 200; qr.append(pic);
      var side = el('div', 'phn-side'), ol = el('ol', 'phn-steps');
      var s1 = el('li', '', T.step1 + ' '), dl = el('a', 'phn-link', T.step1Link); dl.href = DOWNLOAD; dl.addEventListener('click', function (e) { e.preventDefault(); open(DOWNLOAD); }); s1.append(dl);
      ol.append(s1, el('li', '', T.step2), el('li', '', T.step3));
      side.append(ol, autoRow(api));
      if (r.url) {
        var more = el('details', 'phn-more'), sum = el('summary', '', T.addr.replace(/：$/, ''));
        var line = el('div', 'phn-addr'), code = el('code', '', r.url), cp = button(T.copy, 'soft', function () {
          (navigator.clipboard ? navigator.clipboard.writeText(r.url) : Promise.reject()).then(function () { cp.textContent = T.copied; setTimeout(function () { cp.textContent = T.copy; }, 1600); }, function () {});
        });
        line.append(code, cp); more.append(sum, line); side.append(more);
      }
      w.append(qr, side); body.append(w);
    }

    function paintStuck(r) {
      release();
      body.textContent = '';
      var key = r.state === 'serve' && r.link ? 'serveLink' : T[r.state] ? r.state : 'failed', words = T[key];
      var w = el('div', 'phn-stuck'); w.setAttribute('role', 'status');
      w.append(el('p', 'phn-stuck-title', words[0]), el('p', 'phn-stuck-text', r.message || words[1]));
      var row = el('div', 'phn-actions');
      if (key === 'missing') row.append(button(T.download, 'primary', function () { open(DOWNLOAD); }));
      if (key === 'serveLink') row.append(button(T.openTs, 'primary', function () { open(r.link); }));
      row.append(button(T.retry, key === 'missing' || key === 'serveLink' ? 'soft' : 'primary', function () { go(true); }));
      w.append(row);
      if (r.detail) { var d = el('details', 'phn-more'); d.append(el('summary', '', T.raw), el('code', 'phn-raw', r.detail)); w.append(d); }
      body.append(w, autoRow(api));
    }

    function go(fresh) {
      if (busy || !alive()) return;
      busy = true; clearTimeout(timer);
      if (fresh) paintBusy();
      (fresh ? api('phone') : api('phone','renew')).then(function (r) {
        busy = false; if (!alive()) return;
        if (r && r.state === 'ready') { paintReady(r, fresh); readyAt = Date.now(); timer = setTimeout(function () { timer = null; if (shown()) go(false); }, RENEW_MS); }
        else paintStuck(r || {state: 'failed'});
        if (fresh && o.done) o.done(r);   // 这一下可能开了远控服务、Tailscale：让旁边几节照实重读（旧界面设置）
      }, function (e) {
        busy = false; if (!alive()) return;
        paintStuck({state: 'failed', message: plain(e) || T.failed[1]});
        if (fresh && o.done) o.done(null);
      });
    }

    go(true);
    // 页面藏起来再回来（换了栏目、关了弹层又开）：换新的时间过了、或那时候正好不在页面上没换成，就现在换一张
    function wake() { if (!gone && !busy && readyAt && Date.now() - readyAt >= RENEW_MS) go(false); }
    return {stop: stop, retry: function () { go(true); }, wake: wake};
  }

  root.CreatorPhone = {mount: mount, autoRow: autoRow, TEXT: T};
})(typeof window !== 'undefined' ? window : globalThis);
