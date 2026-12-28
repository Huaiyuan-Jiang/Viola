// 设置页「手机与远控」一栏：开关本机的远控服务、Tailscale 主通道、Cloudflare 备用公网通道，管口令和扫码配对，列出已联机的电脑。
// 经 CreatorSettings.addPanel 挂进「AI」组、「AI 服务」后面，不改 settings.js；数据走 window.creator.remote(op, ...)（shell/remote-ipc.cjs）。
// 样式在 ui/remote-settings.css，只用公共变量。口令默认遮住，复制、轮换、扫码都是点了才取；二维码由本机的 Python 画，不上网。
(function (root) {
  'use strict';
  var doc = root.document, S = root.CreatorSettings;
  if (!S || !S.addPanel) return;
  var ui = S.ui, el = ui.el, button = ui.button, plain = ui.plain;
  var ICON = 'M7 2.5h6a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 16V4A1.5 1.5 0 0 1 7 2.5zM9 15h2';
  var MASK = '••••••••••••';
  // said：做完一件事说的那句，{row: 哪一行, text}，只在做完后的那一次重画里摆出来；light：只重画、不重读状态（点了马上显示「正在处理…」）
  var V = {status: null, error: '', passcode: null, pair: null, qr: {}, peers: [], tests: {}, busy: {}, said: null, light: false, rotate: false, removing: '', form: {name: '', url: '', token: '', id: ''}, cf: {hostname: '', token: ''}, rename: null};

  function api() { var c = root.creator; return c && typeof c.remote === 'function' ? c.remote : null; }
  async function call(op) {
    var f = api();
    if (!f) throw Error('这个版本没有接上远控。');
    var result = await f.apply(null, arguments);
    if ((op === 'tailscale' || op === 'pair') && (!result || !result.ok)) throw Error(result && result.error || '手机入口已变动，请重新打开手机连接。');
    if ((op === 'passcode' || op === 'passcode-rotate') && (!result || !result.ok || !result.passcode))
      throw Error(result && result.error || '无法确认口令已保存，请稍后再试。');
    return result;
  }
  function redraw() { if (S.draw) S.draw(); }
  // 后台的事做完再重画：人已经换到别的栏目（比如在订阅接入填表）就不重画，免得清掉那边填了一半的字
  function again() { if (!S.showing || S.showing('remote')) redraw(); else V.light = false; }
  function stamp(sec) { var d = new Date(sec * 1000); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); }
  async function copyText(text) {
    var nav = root.navigator;
    if (nav && nav.clipboard && typeof nav.clipboard.writeText === 'function') { await nav.clipboard.writeText(text); return; }
    throw Error('这里不能直接复制，请选中后手动复制。');
  }
  // 点一个按钮：先马上重画一次，这一行写「正在处理…」、按钮灰掉（开通道、开服务要等十几秒到一分钟）；
  // 做完在这一行说一句，出错说原因，然后重画（这次重新读状态）。row 是这一行的 key
  function act(key, work, done, row) {
    return async function () {
      if (V.busy[key]) return;
      V.busy[key] = row || true; V.said = null;
      V.light = true; redraw();
      try { var r = await work(); var t = typeof done === 'function' ? done(r) : (done || ''); if (t) V.said = {row: row, text: t}; }
      catch (e) { V.said = {row: row, text: '没成功：' + plain(e), bad: true}; }
      V.busy[key] = false; again();
    };
  }
  function busyRow(key) { return Object.keys(V.busy).some(function (k) { return V.busy[k] === key; }); }
  function pill(text, cls) { var s = el('span', 'rm-pill ' + (cls || ''), text); return s; }
  function code(text) { var c = el('code', 'rm-code', text); c.dataset.auditSkip = 'remote-secret'; return c; }
  // 旧界面页面的安全策略不认 data: 图片：本机画好的 SVG 二维码换成 blob 地址再放（原来这里的二维码一直是坏图）
  const qrUrls = new Set();
  function releaseQr(url) {
    if (qrUrls.delete(url)) root.URL.revokeObjectURL(url);
  }
  function qrImg(src, label) {
    var i = el('img', 'rm-qr'), m = /^data:image\/svg\+xml;charset=utf-8,(.*)$/.exec(src || '');
    if (m && typeof Blob === 'function' && root.URL && root.URL.createObjectURL) { try { src = root.URL.createObjectURL(new Blob([decodeURIComponent(m[1])], {type: 'image/svg+xml'})); } catch (e) { /* 留原地址 */ } }
    if (src && src.startsWith('blob:')) {
      qrUrls.add(src);
      i.onload=i.onerror=function(){releaseQr(src);};
    }
    i.src = src; i.alt = label; i.setAttribute('alt', label); i.width = 168; i.height = 168; return i; }

  async function refresh() {
    V.error = '';
    try { V.status = await call('status'); } catch (e) { V.status = null; V.error = plain(e); }
    try {
      var got = await call('peer-list');
      if (!got || !got.ok || !Array.isArray(got.peers)) throw Error('读不到电脑列表，请稍后再试。');
      V.peers = got.peers; V.peersError = false;
    } catch (e) { V.peersError = true; }
    var ts = V.status && V.status.tailscale;
    if (ts && ts.running && V.status.running && ts.url && !(V.qr.ts && V.qr.ts.url === ts.url)) {
      try { var q = await call('qr', ts.url); V.qr.ts = {url: ts.url, src: q.qr}; } catch (e) { V.qr.ts = null; }
    } else if (!ts || !ts.running) V.qr.ts = null;
  }

  function sectionNote() {
    return V.error ? {key: 'remote-said', name: '读不到远控的状态', desc: [V.error], words: '远控'} : null;
  }
  // 画好的几节过一遍：在做的那一行写「正在处理…」、按钮灰掉；做完的那句写在它自己那一行，那一行没了就写在最上面；写过一次就收起
  function finish(secs) {
    var said = V.said, placed = false; V.said = null;
    secs.forEach(function (sec) {
      sec.rows.forEach(function (r) {
        if (busyRow(r.key)) {
          r.desc = [].concat(r.desc || [], [el('div', 'set-desc set-said', '正在处理…')]);
          [].concat(r.control || [], r.below || []).forEach(function (x) {
            if (!x) return;
            if (x.tagName === 'BUTTON') x.disabled = true;
            [].slice.call(x.querySelectorAll('button')).forEach(function (b) { b.disabled = true; });
          });
        }
        if (said && said.row === r.key) { r.desc = [].concat(r.desc || [], [el('div', 'set-desc ' + (said.bad ? 'set-warn' : 'set-said'), said.text)]); placed = true; }
      });
    });
    if (said && !placed) secs[0].rows.unshift({key: 'remote-said', name: said.text, words: '远控'});
    return secs;
  }
  function onOff(name, on, handler, disabled) {
    var seg = ui.seg(name, [['on', '开'], ['off', '关']], on ? 'on' : 'off', handler);
    if (disabled) [].slice.call(seg.querySelectorAll('.st-opt')).forEach(function (b) { b.disabled = true; });
    return seg;
  }
  function addressBlock(url, qr, what) {
    var box = el('div', 'rm-addr');
    var line = el('div', 'rm-line'); line.append(code(url));
    line.append(button('btn sm', '复制地址', act('copy-' + what, function () { return copyText(url); }, '地址已复制', 'remote-' + what.toLowerCase())));
    box.append(line);
    if (qr) { var fig = el('figure', 'rm-fig'); fig.append(qrImg(qr, '打开 ' + what + ' 地址的二维码'), el('figcaption', 'rm-cap', '用手机相机扫码打开网页，再输入口令登录。')); box.append(fig); }
    return box;
  }

  function serveSection(st) {
    var running = !!(st && st.running), rows = [], note = sectionNote();
    if (note) rows.push(note);
    var desc = running ? ['电脑名：' + (st.nodeName || st.nodeId) + '。'] : ['当前已关闭。'];
    rows.push({key: 'remote-serve', name: '远控服务', words: '手机 远控 服务 本机 开关', desc: desc,
      control: [running ? pill('运行中', 'ok') : null, onOff('远控服务', running, function (v) {
        if (v === 'off') stopPairing();
        return act('serve', function () { return call(v === 'on' ? 'serve-start' : 'serve-stop'); }, '', 'remote-serve')();
      })]});
    rows.push(nameRow(st));
    return {title: '远控服务', sub: '打开后，手机和其他电脑才能连上这台电脑。', rows: rows};
  }

  // 这台电脑在远控上叫什么：只给登录过的人看，用户在这里改；没改过就是电脑本来的名字
  var NAME = {title: '远控里显示的名字', desc: '你在手机或别的电脑上输口令登录后，会看到这台电脑叫这个名字，没登录的人看不到。不改就用电脑本来的名字。',
    hint: '比如 工作室剪辑机', save: '保存', saved: '已改成「【名字】」', empty: '还没填名字，请写一个再保存。', long: '名字最多 60 个字，请改短再保存。'};
  function nameRow(st) {
    var now = (st && (st.nodeName || st.nodeId)) || '';
    var box = el('input', 'rm-input'); box.type = 'text'; box.placeholder = NAME.hint; box.setAttribute('aria-label', NAME.title);
    box.value = V.rename === null ? now : V.rename;
    box.oninput = function () { V.rename = box.value; };
    var save = button('btn sm', NAME.save, act('rename', async function () {
      var name = (V.rename === null ? now : V.rename).trim();
      if (!name) throw Error(NAME.empty);
      if (name.length > 60) throw Error(NAME.long);
      var r = await call('rename', name);
      if (!r || !r.ok) throw Error((r && r.error) || NAME.empty);
      V.rename = null; return r;
    }, function (r) { return NAME.saved.replace('【名字】', r.nodeName); }, 'remote-name'));
    var f = el('div', 'rm-form'); f.append(box, save);
    return {key: 'remote-name', name: NAME.title, words: '电脑 名字 改名 远控 手机', desc: [NAME.desc], below: f};
  }

  function tailscaleSection(st) {
    var ts = st && st.tailscale, running = !!(st && st.running), on = !!(ts && ts.running), rows = [];
    // 远控服务关着、Tailscale 那边还挂着上次的设置（关软件、关服务都不会收掉它）：地址打不开，不说「已开」、不给地址和二维码，「关」照样点得动
    var stale = on && !running, live = on && running;
    var desc = [];
    if (!ts) desc.push('读不到 Tailscale 的状态。');
    else if (!ts.installed) desc.push('没装 Tailscale。装好并登录后就能开启。');
    else if (stale) desc.push('先打开远控服务，这个地址才能用。');
    else if (ts.error && !on) desc.push(ts.error);
    else desc.push(on ? '已开启。' : '推荐：手机装 Tailscale 并登录同一账号就能连。');
    if (ts && ts.suggestedUrl && !on) desc.push('开启后的地址：' + ts.suggestedUrl);
    if (!running && ts && ts.installed && !on) desc.push('需要先打开远控服务。');
    var can = !!(ts && ts.installed && running);
    rows.push({key: 'remote-tailscale', name: 'Tailscale', words: 'tailscale 内网 通道 手机 二维码', desc: desc,
      control: [live ? pill('已开', 'ok') : null, onOff('Tailscale 通道', on, function (v) {
        if (v === 'off') stopPairing();
        return act('ts', function () { return call('tailscale', v === 'on' ? 'start' : 'stop'); }, '', 'remote-tailscale')();
      }, !can && !on)],
      below: live && ts.url ? addressBlock(ts.url, V.qr.ts && V.qr.ts.src, 'Tailscale') : null});
    return {title: 'Tailscale 主通道', sub: '只在你的 Tailscale 设备之间可见，不经过公网。', rows: rows};
  }

  function cloudflareSection(st) {
    var cf = st && st.cloudflare, running = !!(st && st.running), on = !!(cf && cf.running), authOn = !!(st && st.authEnabled), rows = [];
    var desc = [];
    if (!cf) desc.push('读不到 Cloudflare 的状态。');
    else if (!cf.installed) desc.push('这台电脑没装 Cloudflare 的通道程序（cloudflared），装好后才能开。');
    else if (on) desc.push('已开启，凭口令登录。');
    else if (!authOn) desc.push('还没生成口令，生成口令后才能开。');
    else desc.push('开启后会生成一个临时公网地址。');
    if (cf && cf.error && !on) desc.push(cf.error);
    var can = !!(cf && cf.installed && running && authOn);
    var below = null;
    if (on && cf.url) below = addressBlock(cf.url, null, 'Cloudflare');
    var own = el('details', 'rm-more'); own.append(el('summary', '', '绑定自己的域名'));
    var form = el('div', 'rm-form');
    var host = el('input', 'rm-input'); host.type = 'text'; host.placeholder = '域名，例如 phone.example.com'; host.value = V.cf.hostname; host.setAttribute('aria-label', '域名');
    host.oninput = function () { V.cf.hostname = host.value; };
    var tok = el('input', 'rm-input'); tok.type = 'password'; tok.placeholder = '在 Cloudflare 网站上拿到的通道令牌'; tok.value = V.cf.token; tok.setAttribute('aria-label', '通道令牌');
    tok.oninput = function () { V.cf.token = tok.value; };
    var go = button('btn sm', '用自己的域名开启', act('cf-named', async function () {
      var opts = {mode: 'named', hostname: V.cf.hostname.trim(), tunnelToken: V.cf.token.trim()};
      if (!opts.tunnelToken) throw Error('先填通道令牌。');
      var r = await call('cloudflare', 'start', opts); V.cf.token = ''; return r;
    }, '', 'remote-cloudflare'));
    go.disabled = !can || on;
    form.append(host, tok, go); own.append(form);
    rows.push({key: 'remote-cloudflare', name: 'Cloudflare', words: 'cloudflare 公网 通道 备用 trycloudflare', desc: desc,
      control: [on ? pill('已开', 'ok') : null, onOff('Cloudflare 通道', on, function (v) {
        return act('cf', function () { return call('cloudflare', v === 'on' ? 'start' : 'stop', {mode: 'quick'}); }, '', 'remote-cloudflare')();
      }, !can && !on)],
      below: (function () { var w = el('div', 'rm-stack'); if (below) w.append(below); w.append(own); return w; })()});
    return {title: 'Cloudflare 备用通道', sub: '没装 Tailscale 时可用。网址公开，必须输对口令才能进。', rows: rows};
  }

  function passcodeSection(st) {
    var running = !!(st && st.running), rows = [];
    var shown = el('div', 'rm-line');
    if (st && st.authEnabled === false) {
      shown.append(code('还没生成口令'));
      shown.append(button('btn sm', '生成口令', act('pass-make', async function () { var r = await call('passcode-rotate'); V.passcode = null; stopPairing(); await refresh(); return r; }, '', 'remote-passcode')));
    } else {
      shown.append(code(V.passcode == null ? MASK : V.passcode));
      shown.append(button('btn sm', V.passcode == null ? '显示' : '隐藏', V.passcode == null
        ? act('pass-show', async function () { var r = await call('passcode'); V.passcode = r.passcode; }, '', 'remote-passcode')
        : function () { V.passcode = null; redraw(); }));
      shown.append(button('btn sm', '复制', act('pass-copy', async function () { var r = V.passcode != null ? {passcode: V.passcode} : await call('passcode'); await copyText(r.passcode); }, '口令已复制', 'remote-passcode')));
      var rot = V.rotate
        ? button('btn sm danger', '确认更换', act('pass-rotate', async function () { var was = V.passcode != null; V.passcode = null; stopPairing(); var r = await call('passcode-rotate'); V.rotate = false; V.passcode = was ? r.passcode : null; }, '口令已换，所有手机要重新登录', 'remote-passcode'))
        : button('btn sm', '更换口令', function () { V.rotate = true; redraw(); });
      shown.append(rot);
      if (V.rotate) shown.append(button('btn sm', '取消', function () { V.rotate = false; redraw(); }));
    }
    var base = (st && st.tailscale && st.tailscale.running && st.tailscale.url) || (st && st.cloudflare && st.cloudflare.running && st.cloudflare.url) || '';
    var pairBtn = button('btn sm', '生成配对二维码', act('pair', async function () {
      if (!running) throw Error('先打开远控服务。');
      if (!base) throw Error('先打开 Tailscale 或 Cloudflare 通道，手机才能扫码登录。');
      var r = await call('pair', base); V.pair = {qr: r.qr, url: r.url, expiresAt: r.expiresAt};
    }, '', 'remote-passcode'));
    var below = el('div', 'rm-stack'); below.append(shown);
    var pairLine = el('div', 'rm-line'); pairLine.append(pairBtn); below.append(pairLine);
    if (V.pair) {
      var fig = el('figure', 'rm-fig'); fig.append(qrImg(V.pair.qr, '手机扫码登录的二维码'),
        el('figcaption', 'rm-cap', '手机扫码直接登录，' + (V.pair.expiresAt ? stamp(V.pair.expiresAt) + ' 前有效，' : '') + '仅限一次。'));
      below.append(fig);
    }
    rows.push({key: 'remote-passcode', name: '口令', words: '口令 密码 登录 配对 二维码 扫码 轮换', desc: ['用于手机端和其他电脑登录。'], below: below});
    return {title: '口令与扫码登录', sub: '口令加密保存在本机系统里，不会写进文件。', rows: rows};
  }

  function peersSection() {
    var rows = [];
    V.peers.forEach(function (p) {
      var t = V.tests[p.id], said = t ? (t.online ? '连得上' : (t.error || '连不上')) : '';
      var asking = V.removing === p.id;
      rows.push({key: 'remote-peer-' + p.id, name: p.name === p.id ? p.name : p.name + '（' + p.id + '）', words: '电脑 联机 ' + p.id + ' ' + p.name, desc: [p.url, said ? el('div', 'set-desc ' + (t && t.online ? 'rm-good' : 'set-warn'), said) : null],
        control: [button('btn sm', '测试', act('test-' + p.id, async function () { V.tests[p.id] = await call('peer-test', p.id); }, '', 'remote-peer-' + p.id)),
          asking ? button('btn sm danger', '确认移除', act('rm-' + p.id, async function () { V.removing = ''; var r = await call('peer-remove', p.id); if (!r || !r.ok) throw Error(r && r.error || '没移除这台电脑，请稍后再试。'); delete V.tests[p.id]; }, '', 'remote-peer-' + p.id))
            : button('btn sm', '移除', function () { V.removing = p.id; redraw(); })]});
    });
    if (V.peersError) rows.push({key: 'remote-peers-error', name: '读不到电脑列表，请稍后再试。'});
    else if (!V.peers.length) rows.push({key: 'remote-peers-empty', name: '还没有已连接的其他电脑', desc: ['填入另一台电脑的远控地址和口令即可连接。']});
    var f = el('div', 'rm-form');
    function field(key, ph, type, label) {
      var i = el('input', 'rm-input'); i.type = type || 'text'; i.placeholder = ph; i.value = V.form[key]; i.setAttribute('aria-label', label || ph);
      i.oninput = function () { V.form[key] = i.value; }; return i;
    }
    var add = button('btn sm', '添加电脑', act('peer-add', async function () {
      if (!V.form.url.trim() || !V.form.token.trim()) throw Error('先填对方电脑的地址和口令。');
      var r = await call('peer-add', {name: V.form.name.trim(), url: V.form.url.trim(), token: V.form.token.trim(), id: V.form.id.trim() || undefined});
      if (!r || !r.ok) throw Error((r && r.error) || '没添加成。');
      V.form = {name: '', url: '', token: '', id: ''}; return r;
    }, '', 'remote-peer-add'));
    f.append(field('name', '电脑名字，例如 工作室电脑', 'text', '电脑名字'), field('url', '远控地址，例如 https://pc.xxxx.ts.net:8443', 'text', '远控地址'), field('token', '对方电脑的口令', 'password', '对方电脑的口令'), field('id', '简称（可选，小写字母、数字或短横线）', 'text', '简称'), add);
    rows.push({key: 'remote-peer-add', name: '添加一台电脑', words: '添加 电脑 联机 地址', desc: ['支持 Tailscale 地址或 https:// 公网地址。'], below: f});
    return {title: '已连接的其他电脑', sub: '添加后，可以在手机上切换查看它们的项目。', rows: rows};
  }

  // 最上面「用手机看」：点一下由 ui/phone-link.js 把服务、口令、Tailscale 都开好、出二维码；下面几节是给想自己一项项管的人的。
  // 那一块的节点只建一次，每次重画搬进新的一行里，二维码和到点换新不因为重画重来；页面没加载 phone-link.js 时这里先把它加载上
  var phoneBox = null, phoneRun = null;
  function loadPhone() {
    if (root.CreatorPhone || !doc.head || doc.getElementById('phone-link-js')) return;
    var me = doc.querySelector('script[src$="remote-settings.js"]'), base = me ? me.src.replace(/remote-settings\.js(\?.*)?$/, '') : 'ui/';
    var css = doc.createElement('link'); css.rel = 'stylesheet'; css.href = base + 'phone-link.css'; doc.head.append(css);
    var js = doc.createElement('script'); js.id = 'phone-link-js'; js.src = base + 'phone-link.js'; js.onload = function () { again(); }; doc.head.append(js);
  }
  function stopPairing() {
    if (phoneRun) phoneRun.stop();
    phoneRun=null; phoneBox=null; V.pair=null;
  }
  function phoneSection() {
    loadPhone();
    if (!phoneBox) phoneBox = el('div', 'rm-phone');
    var go = button('btn sm', '开始', function () {
      if (!root.CreatorPhone) return;
      phoneRun = root.CreatorPhone.mount(phoneBox, {api: call, head: false, open: function (u) { return root.creator.openLink(u); }, done: again});
      redraw();
    });
    if (phoneRun) phoneRun.wake();
    return {title: '用手机看', sub: '扫一下，在手机上看片子做到哪、和小薇说话。', rows: [phoneRun
      ? {key: 'remote-phone', name: '', words: '手机 二维码 扫码 用手机看', below: phoneBox}
      : {key: 'remote-phone', name: '用手机看', words: '手机 二维码 扫码 用手机看', desc: ['点「开始」，软件把要开的都开好，出一个二维码。'], control: [go], below: root.CreatorPhone?.autoRow?.(call)}]};
  }

  async function build() {
    if (!api()) return [{title: '手机与远控', rows: [{key: 'remote', name: '手机与远控', desc: '这个版本没有接上远控。'}]}];
    if (V.light) V.light = false; else await refresh();
    var st = V.status;
    qrUrls.forEach(releaseQr);
    return finish([phoneSection(), serveSection(st), tailscaleSection(st), cloudflareSection(st), passcodeSection(st), peersSection()]);
  }

  root.CreatorRemote = {build: build, state: V, ICON: ICON, MASK: MASK};
  root.CreatorSettings.addPanel({id: 'remote', title: '手机与远控', summary: '用手机看项目、连接其他电脑', icon: ICON, group: 'AI', after: 'providers', build: build});
})(window);
