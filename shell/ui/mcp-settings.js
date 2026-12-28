// 设置页「外部工具」一栏（就是别的软件里说的 MCP），和项目对话顶部「这个项目带着别的软件的工具配置」横幅。
// 经 CreatorSettings.addPanel 挂进「AI」组、「AI 服务」后面，不改 settings.js；数据走 window.creator.mcp（shell/mcp-ipc.cjs）。
// 颜色只用 ui/palettes.css、ui/base.css 的变量。
(function () {
  var S = window.CreatorSettings, api = window.creator && window.creator.mcp;
  if (!S || !S.addPanel || !api) return;
  var ui = S.ui, el = ui.el, button = ui.button, plain = ui.plain;
  // 能用外部工具的 AI 程序：有的直接读、有的经软件转一手，用哪家 AI 的成员都能用，对用户都一样。原来每个工具下面有个「哪些 AI 程序能用」，
  // 点开是同一串程序名，不好懂，去掉了
  // 「从其他软件导入」框里写从哪来：扫出来的来源叫 dsh，给人看写 DeepSeek，和 AI 服务页、工牌上一个叫法
  function sourceName(n) { return n === 'dsh' ? 'DeepSeek' : n; }
  var SECRETISH = /KEY|TOKEN|SECRET|AUTH|COOKIE|PASSWORD|PASSWD|CREDENTIAL/i;
  var notes = Object.create(null), details = Object.create(null), shown = Object.create(null);
  // 两组开关的叫法：每个工具右边那个管所有没单独改过的项目（项目没单独改过就照它，不只是新项目），下面那一节只管现在打开的项目。
  // 叫「默认」，管什么由上面那句说
  var DEFAULT_LABEL = '默认';

  function call(op) { return api.call.apply(null, arguments); }
  function looksSecret(key, value) {
    value = String(value || '');
    if (SECRETISH.test(key) && value) return true;
    if (/^(sk-|Bearer\s|ghp_|gho_|xox[bap]-|AIza)/i.test(value)) return true;
    return /^[A-Za-z0-9_\-+/=.]{24,}$/.test(value) && !/[\\/:]/.test(value) && /\d/.test(value) && /[A-Za-z]/.test(value);
  }
  // 用户目录（盘符下 Users 里以用户名命名的那一层，正反斜杠、大小写都算；home 下的也算）换成 <用户目录>，不露 Windows 用户名。后台已经抹过，这里再兜一次（旧版本存下的结果）
  var WIN_HOME = /[A-Za-z]:(?:\\\\|[\\/])+Users(?:\\\\|[\\/])+(?:[^\\/\s'"`:<>|]+(?: [^\\/\s'"`:<>|]+)*(?=[\\/'"`]|$)|[^\\/\s'"`:<>|]+)/gim;
  var NIX_HOME = /(?<![\w.])\/(?:Users|home)\/[^\/\s'"`:]+/g;
  function tidy(s) { return String(s || '').replace(WIN_HOME, '<用户目录>').replace(NIX_HOME, '<用户目录>'); }
  function said(r) {   // 一次连通测试的结果 → 按钮旁边那句（大白话）
    if (!r) return '';
    return r.ok ? '能用' : tidy(r.why || r.error || '连不上。');
  }
  function detailOf(r) {   // 没连上时程序的原话，收在「查看详情」里；和红字一模一样就不另给
    var d = r && !r.ok ? tidy(r.detail).trim() : '';
    return d && d !== said(r).trim() ? d : '';
  }
  function detailButton(told, more, r) {
    var d = detailOf(r); if (!d) return;
    told.append(document.createTextNode(' '), button('btn sm link', '查看详情', function () { more.textContent = ''; more.append(el('pre', 'mcp-pre', d)); }));
  }

  // ── 样式：只用公共变量 ──
  var css = document.createElement('style');
  css.textContent = [
    '.mcp-acts{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 12px 2px}',
    '.mcp-catalog{margin:0 0 14px}.mcp-catalog h3{margin:0 0 8px 2px;font-size:14px}.mcp-catalog .mcp-note{margin:-4px 0 8px 2px}',
    '.mcp-mine{margin:0 0 14px}.mcp-mine h3{margin:0 0 4px 2px;font-size:14px}.mcp-mine .mcp-note{margin:0 0 8px 2px}',
    '.mcp-row .set-name{display:flex;align-items:center;gap:6px;flex-wrap:wrap}',
    '.mcp-row .set-ctl{display:flex;align-items:center;gap:6px;flex-wrap:wrap}',
    '.mcp-lab{font-size:12.5px;color:var(--t2)}',
    '.mcp-said{font-size:12.5px;line-height:18px;color:var(--t2)}.mcp-said.bad{color:var(--crit)}.mcp-said.good{color:var(--ok)}',
    '.mcp-pre{white-space:pre-wrap;max-height:160px;overflow:auto;margin:6px 0 0;padding:8px 10px;border-radius:var(--r-md);background:var(--card-2);color:var(--t2);font-size:12px;user-select:text}',
    '.mcp-scrim{position:fixed;inset:0;z-index:60;display:flex;align-items:center;justify-content:center;background:rgba(var(--ink),.28)}',
    '.mcp-dlg{width:min(560px,calc(100vw - 48px));max-height:calc(100vh - 64px);overflow:auto;padding:22px 24px 18px;border-radius:var(--r-xl);background:var(--card-solid);',
    'border:1px solid var(--flyout-stroke);box-shadow:var(--sh-dialog);color:var(--t1)}',
    '.mcp-dlg h3{margin:0 0 14px;font-size:17px;line-height:24px;font-weight:600}',
    '.mcp-dlg p{margin:0 0 12px;font-size:13px;line-height:20px;color:var(--t2)}',
    '.mcp-foot{display:flex;justify-content:flex-end;align-items:center;gap:8px;margin-top:18px;flex-wrap:wrap}.mcp-foot .mcp-said{margin-right:auto}',
    '.mcp-pick{display:flex;align-items:center;gap:10px;padding:9px 4px;border-top:1px solid var(--divider);font-size:13.5px}.mcp-pick:first-of-type{border-top:0}',
    '.mcp-pick small{color:var(--t3);font-size:12.5px}',
    '.mcp-f{display:grid;grid-template-columns:84px minmax(0,1fr);gap:10px 12px;align-items:center;margin-bottom:8px}',
    '.mcp-f label{font-size:13px;color:var(--t2)}',
    '.mcp-in{height:32px;padding:0 10px;border-radius:var(--r-ctl);border:1px solid var(--ctl-stroke);background:var(--ctl);color:var(--t1);font-size:13px;min-width:0;width:100%;box-sizing:border-box}',
    '.mcp-in:focus{outline:0;border-color:var(--accent);box-shadow:0 0 0 1px var(--accent)}',
    '.mcp-kv{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr) auto;gap:6px;align-items:center;margin-bottom:6px}',
    '.mcp-kv label{display:flex;align-items:center;gap:4px;font-size:12.5px;color:var(--t2);white-space:nowrap}',
    '.mcp-hint{font-size:12px;color:var(--t3);margin:2px 0 4px}.mcp-hint.mcp-lead{margin:-4px 0 10px}',
    '.mcp-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:70;padding:9px 16px;border-radius:var(--r-md);background:var(--flyout);',
    'border:1px solid var(--flyout-stroke);box-shadow:var(--sh-flyout);font-size:13px;color:var(--t1)}',
    '.mcp-banner{display:flex;align-items:center;gap:12px;margin:8px auto 0;max-width:820px;padding:8px 12px;border-radius:var(--r-md);background:var(--caution-bg);',
    'border:1px solid var(--caution-stroke);color:var(--caution-text);font-size:13px}.mcp-banner span{flex:1}'].join('\n');
  document.head.append(css);

  var toastTimer = null;
  function toast(text) {
    var old = document.querySelector('.mcp-toast'); if (old) old.remove();
    var t = el('div', 'mcp-toast', text); t.setAttribute('role', 'status'); document.body.append(t);
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.remove(); }, Math.max(3200, String(text).length * 120));   // 说清为什么没做成的几句长，留够读完的工夫
  }
  function dialog(title, body, foot) {   // 一个居中的小窗：Esc 和点外面都等于取消
    var scrim = el('div', 'mcp-scrim'), box = el('div', 'mcp-dlg'); box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true');
    box.append(el('h3', '', title)); [].concat(body).forEach(function (x) { if (x) box.append(x); });
    var f = el('div', 'mcp-foot'); [].concat(foot).forEach(function (x) { if (x) f.append(x); }); box.append(f);
    scrim.append(box); document.body.append(scrim);
    var closed = false;
    function close() { closed = true; scrim.remove(); document.removeEventListener('keydown', esc, true); }
    function esc(ev) { if (ev.key === 'Escape') { ev.stopPropagation(); close(); } }
    document.addEventListener('keydown', esc, true);
    scrim.onclick = function (ev) { if (ev.target === scrim) close(); };
    var first = box.querySelector('input,button.accent'); if (first) setTimeout(function () { first.focus(); }, 0);
    return {box: box, close: close, closed: () => closed};
  }
  function redraw() { S.draw(); }
  // 后台的事（测试、登录、导入）做完再重画：人已经换到别的栏目（比如在订阅接入填表）就不重画，免得把那边填了一半的字清掉
  function after() { if (!S.showing || S.showing('mcp')) S.draw(); }

  // ── 这一栏 ──
  async function build() {
    var st, recommended;
    try {
      [st, recommended] = await Promise.all([call('status'), call('catalog').catch(function () { return null; })]);
    } catch (e) { return [{title: '', node: el('div', 'set-desc', '读不到外部工具的设置：' + plain(e))}]; }
    var top = el('div');
    var acts = el('div', 'mcp-acts');
    acts.append(button('btn sm', '从其他软件导入', importDialog), button('btn sm', '添加外部工具', function () { editDialog(null); }));
    top.append(acts);
    if (recommended && recommended.catalog && recommended.catalog.length) top.append(catalogCard(recommended.catalog));
    // 列着常用工具时不另写「还没接入外部工具。」：那几个都带「接入」按钮，下面再写一句读着像它们都用不了
    var listed = !!(recommended && recommended.catalog && recommended.catalog.length);
    // 一个都没接入时没有能开关的，项目那一节不摆：原来上下各写一句「还没接入外部工具。」
    var here = st.servers.length ? await call('current').catch(function () { return null; }) : null;
    var proj = here ? await projectSection(here, st) : null;
    if (st.servers.length) {
      // 已接入的那几个也有小标题，下面一句说清每个工具右边的开关管什么、只改一个项目去哪改
      var mine = el('section', 'mcp-mine'), card = el('div', 'set-card');
      // 「默认」是每个工具右边那个开关，句子里写明
      mine.append(el('h3', '', '已接入的外部工具'), el('div', 'set-desc mcp-note', '每个工具右边的「' + DEFAULT_LABEL + '」开关，管所有没单独改过的项目' +
        (proj ? '。' : '；想单独改某个项目，先打开那个项目再来这里。')), card);
      st.servers.forEach(function (t) { card.append(toolRow(t)); }); top.append(mine);
    }
    else if (!listed) top.append(el('div', 'set-desc', '还没接入外部工具。'));
    // 页面上只在这一句提一次「MCP」（别的软件、教程里都这么叫，照着找得到），标题和每一条不再带（满屏都是 MCP 反而难懂）
    // 「别的软件」举两个例子，说清是电脑上的软件还是网站；MCP 只说是教程里的叫法
    var out = [{title: '', sub: '让项目里的 AI 用上别的软件和网站的本事，比如读 Figma 里的设计稿、连接配音工具。教程里管这类工具叫 MCP。', node: top}];
    if (proj) out.push(proj);
    return out;
  }

  // 目录里的名字给人看时去掉结尾的「MCP」：「LibTV 官方 MCP」写「LibTV（官方）」，「Blender 3D MCP」写「Blender 3D」。目录原文不改（别处还用它认）
  function toolTitle(title) { var t = String(title || '').trim(); return /\s*官方\s*MCP$/i.test(t) ? t.replace(/\s*官方\s*MCP$/i, '（官方）') : t.replace(/\s*MCP$/i, '') || t; }
  // 登录哪个网站的账号：目录名字去掉结尾的「官方 MCP」「MCP」，「LibTV 官方 MCP」写「LibTV」
  function siteName(t) { return String(t.title || '').trim().replace(/\s*(官方\s*)?MCP$/i, '') || t.name; }
  var pendingLogins = Object.create(null);
  var locate = '';
  // 按钮一律写「接入」：原来要登录的写「登录并接入」、别的写「接入」，看不出区别。
  // 要登录的在说明下面写一句按了会怎样；要填东西、要装程序的，按了弹框写要准备什么，照旧
  function catalogCard(entries) {
    var section = el('section', 'mcp-catalog'), card = el('div', 'set-card');
    // 要登录的在那一行说按了会打开浏览器；别的（要填 Key、要先装程序）按了先弹框说要准备什么，在小标题下面说一次，不每行重复
    var oauthOnly = entries.every(function (t) { return t.installed || t.auth === 'oauth'; });
    section.append(el('h3', '', '常用外部工具'));
    if (!oauthOnly) section.append(el('div', 'set-desc mcp-note', '要填 Key 或先装程序的，点「接入」后会先告诉你要准备什么。'));
    section.append(card);
    entries.forEach(function (t, index) {
      var row = el('div', 'set-row mcp-row'), mid = el('div', 'set-mid'), name = el('div', 'set-name'), ctl = el('div', 'set-ctl');
      name.append(el('span', '', toolTitle(t.title)));
      if (t.installed) name.append(el('span', 'chip ok', '已接入'));
      mid.append(name, el('div', 'set-desc', t.summary));
      if (!t.installed && t.auth === 'oauth') mid.append(el('div', 'set-desc', '点「接入」会打开浏览器，登录你的 ' + siteName(t) + ' 账号。'));
      if (t.installed) {
        ctl.append(button('btn sm subtle', '查看', function () { locate = t.name; redraw(); }));
      } else if (t.auth === 'oauth') {
        var login = button(index === 0 ? 'btn sm accent' : 'btn sm', '接入', function () { oauthLogin(t, true); });
        login.disabled = !!pendingLogins[t.name];
        ctl.append(login);
      } else {
        ctl.append(button('btn sm', '接入', function () { presetDialog(t); }));
      }
      row.append(mid, ctl); card.append(row);
    });
    return section;
  }

  function resultNote(r) {
    return {text: said(r), ok: !!r.ok, hidden: r.hidden, oauth_required: !!r.oauth_required};
  }

  async function oauthLogin(t, install) {
    var name = t.name;
    if (pendingLogins[name]) return;
    pendingLogins[name] = true;
    delete details[name];
    redraw();
    try {
      if (install) {
        var added = await call('install-preset', {id: t.id});
        if (!added.ok) throw Error(added.error);
      }
      notes[name] = {text: '请在浏览器里完成登录。'};
      after();
      var result = await call('oauth-login', name);
      if (!result.ok) throw Error(result.error || result.why);
      notes[name] = resultNote(result.probe || {why: '已登录，还没测连通。'});
      if (detailOf(result.probe)) details[name] = detailOf(result.probe);
      toast(notes[name].text);
    } catch (e) {
      notes[name] = {ok: false, text: plain(e), oauth_required: !t.logged_in};
      toast(notes[name].text);
    } finally {
      delete pendingLogins[name];
      after();
    }
  }

  async function oauthLogout(name) {
    try {
      var result = await call('oauth-logout', name);
      if (!result.ok) throw Error(result.error);
      delete notes[name]; delete details[name];
    } catch (e) { toast(plain(e)); }
    after();
  }

  // 第一次用要先下载的（npx、uvx 起的）：「正在连接…」过了这么久还没回话，多半在下载，改说在下载
  var FETCH_HINT_MS = 12000;
  var SAY_FETCHING = '正在首次下载工具，最多等 5 分钟，完成后会自动连接，不用再点。';
  function fetchingHint(on, told) {
    if (!on) return function () {};
    var timer = setTimeout(function () { if (told.textContent === '正在连接…') told.textContent = SAY_FETCHING; }, FETCH_HINT_MS);
    return function () { clearTimeout(timer); };
  }
  function mirrorNote(t) {   // 用了哪个下载源（国内镜像），接入后在「编辑」里能改
    var hosts = Object.keys(t.mirrors || {}).map(function (k) { var m = /^https?:\/\/([^\/:?#]+)/i.exec(String(t.mirrors[k])); return m ? m[1] : ''; })
      .filter(function (h, i, all) { return h && all.indexOf(h) === i; });
    return hosts.length ? el('p', 'mcp-mirror', '首次使用会先下载工具，默认用国内下载源 ' + hosts.join('、') + '，接入后可以在「编辑」里修改。') : null;
  }
  // 要先装好的 Node.js、uv：弹框一打开就查，有就写有和版本，没有就说去哪装
  function needsBlock(t, box) {
    async function look() {
      box.textContent = ''; box.append(el('span', 'mcp-said', '正在电脑上检查需要的程序…'));
      var r;
      try { r = (await call('needs', t.id)).needs; } catch (e) { r = null; }
      show(r);
    }
    function show(r) {
      box.textContent = '';
      if (!r) return;
      if (r.ok) { box.append(el('span', 'mcp-said good', '已找到 ' + r.title + (r.version ? ' ' + r.version : '') + '，可以直接用。')); return; }
      box.append(el('span', 'mcp-said bad', r.why), document.createTextNode(' '),
        button('btn sm link', '去官网下载 ' + r.title, function () { call('open-page', r.program).catch(function (e) { toast(plain(e)); }); }),
        button('btn sm link', '重新检查', look));
    }
    box.show = show;
    if (t.type === 'stdio') look();
    return box;
  }

  // 接入常用工具：说清用之前要准备什么，不摆命令行
  function presetDialog(t) {
    var fields = t.env_fields || [], inputs = {}, body = el('div');
    if (t.needs) body.append(el('p', '', '用之前要准备好：' + String(t.needs).replace(/[。.]$/, '') + '。'));
    var have = needsBlock(t, el('p', 'mcp-needs'));
    body.append(have);
    var mirror = mirrorNote(t);
    if (mirror) body.append(mirror);
    fields.forEach(function (field) {
      var label = el('label', 'mcp-f'), input = el('input', 'mcp-in');
      input.type = field.secret ? 'password' : 'text';
      input.required = !!field.required;
      input.value = field.default || '';
      inputs[field.key] = input;
      label.append(el('span', '', field.label), input); body.append(label);
    });
    var more = el('div'); body.append(more);
    var told = el('span', 'mcp-said'), go = button('btn accent', '测试并保存', async function () {
      var values = {}, env = [];
      for (var field of fields) {
        var input = inputs[field.key];
        if (!input.reportValidity() || (field.required && !input.value.trim())) {
          told.textContent = '先填 ' + field.label + '。'; return;
        }
        values[field.key] = input.value;
        env.push({key: field.key, value: input.value, secret: !!field.secret});
      }
      Object.keys(t.mirrors || {}).forEach(function (k) { env.push({key: k, value: String(t.mirrors[k]), secret: false}); });
      go.disabled = true;
      told.className = 'mcp-said'; told.textContent = '正在连接…'; more.textContent = '';
      var stop = fetchingHint(t.fetches, told);
      try {
        var result = await call('probe-new', {type: t.type, command: t.command, args: (t.args || []).join(' '), env: env, timeout_s: t.timeout_s, preset: t.id});
        stop();
        if (d.closed()) return;
        if (fields.some(f => inputs[f.key].value !== values[f.key])) {
          told.textContent = '内容已改，请重新测试。'; return;
        }
        if (result.needs && have.show) have.show(result.needs);
        if (!result.ok) { told.className = 'mcp-said bad'; told.textContent = said(result); detailButton(told, more, result); return; }
        var saved = await call('install-preset', {id: t.id, values: values});
        if (!saved.ok) throw Error(saved.error);
        notes[saved.name] = resultNote(result);
        d.close(); after(); reopenDialog(t, saved);
      } catch (e) { told.className = 'mcp-said bad'; told.textContent = plain(e); }
      finally { stop(); go.disabled = false; }
    });
    var d = dialog(toolTitle(t.title), body, [told, button('btn', '取消', function () { d.close(); }), go]);
  }

  function chips(t) {
    var out = [], p = t.probe, note = notes[t.name];
    var state = note && note.ok !== undefined ? note : p;
    var s = !t.default_on && !state ? ['已关', 'outline'] : waiting(t) ? [SAY_UNTRIED, 'caution'] : !state ? ['没测过', 'outline'] : state.ok ? ['能用', 'ok'] : ['连不上', 'crit'];
    var c = el('span', 'chip ' + s[1], s[0]);
    // 这个工具里有功能被软件关掉时，放在这个状态的悬停提示里（不摆在列表里，
    // 平时用不着知道：那几项本来就不列给 AI）。没关掉的不加提示
    var hidden = (note && note.hidden) || (p && p.hidden);
    if (hidden) c.title = '这个工具里有 ' + hidden + ' 项功能会另开 AI 或定时自己运行，软件不让 AI 用；别的功能照常能用。';
    out.push(c);
    if (t.oauth || (state && state.oauth_required)) {
      var logged = t.logged_in && !(state && state.oauth_required);
      out.push(el('span', 'chip ' + (logged ? 'ok' : 'caution'), logged ? '已登录' : '需登录'));
    }
    if (t.writes_outside) out.push(el('span', 'chip caution', '写项目外'));
    if (t.calls_models) out.push(el('span', 'chip caution', '会调别的 AI'));
    return out;
  }

  // npx、uvx 起的、还没在这里试通过的（多半是从别的软件导入的）：第一次用要先下载，AI 用不到它，试通以后才挂给 AI
  var SAY_UNTRIED = '还没试通', SAY_UNTRIED_WHY = '首次使用要先下载，点「现在试一下」试通后 AI 就能用。', TRY_NOW = '现在试一下';
  function waiting(t) { var n = notes[t.name]; return !!(t.fetches && t.ready === false && !(n && n.ok)); }

  function toolRow(t) {
    var row = el('div', 'set-row mcp-row'); row.dataset.key = 'mcp-' + t.name;
    // 接入的常用工具用目录里的名字（去掉结尾的 MCP，见 toolTitle），别的用它自己的名字
    var mid = el('div', 'set-mid'), name = el('div', 'set-name'); name.append(el('span', '', t.title ? toolTitle(t.title) : t.name)); chips(t).forEach(function (c) { name.append(c); });
    mid.append(name, el('div', 'set-desc', t.summary));
    var n = notes[t.name];
    // 测过能用时名字旁边已经写着「能用」，下面不再另起一行写同一个词（一个标签一行绿字会重复）；没连上的红字、在连接、登录的话照旧写
    if (n && n.text) { if (!(n.ok && n.text === said({ok: true}))) mid.append(el('div', 'mcp-said' + (n.ok ? ' good' : n.ok === false ? ' bad' : ''), n.text)); }
    else if (t.probe && !t.probe.ok) mid.append(el('div', 'mcp-said bad', said(t.probe)));
    if (waiting(t) && !(n && n.text)) mid.append(el('div', 'set-desc', SAY_UNTRIED_WHY));
    row.append(mid);
    var ctl = el('div', 'set-ctl');
    ctl.append(el('span', 'mcp-lab', DEFAULT_LABEL), ui.seg(DEFAULT_LABEL, [['on', '开'], ['off', '关']], t.default_on ? 'on' : 'off', function (v) {
      call('default', t.name, v === 'on').then(function (r) { if (r && r.ok === false) toast(r.error); redraw(); }, function (e) { toast(plain(e)); });
    }));
    ctl.append(waiting(t) ? button('btn sm accent', TRY_NOW, function () { test(t.name, true); }) : button('btn sm subtle', '测试', function () { test(t.name, t.fetches); }),
      button('btn sm subtle', '编辑', function () { editDialog(t); }),
      button('btn sm subtle', '删除', function () { removeDialog(t); }));
    if (t.oauth || (n && n.oauth_required) || (t.probe && t.probe.oauth_required)) {
      var login = button('btn sm', t.logged_in ? '重新登录' : '登录',
        function () { oauthLogin(t, false); });
      login.disabled = !!pendingLogins[t.name];
      ctl.append(login);
      if (t.logged_in) {
        var logout = button('btn sm subtle', '退出登录', function () { oauthLogout(t.name); });
        logout.disabled = !!pendingLogins[t.name];
        ctl.append(logout);
      }
    }
    row.append(ctl);
    // 没连上时的程序原文（英文报错、本机路径）收起来，点「查看详情」才出，和编辑框里一样
    if (details[t.name]) {
      var below = el('div');
      if (shown[t.name]) below.append(el('pre', 'mcp-pre', details[t.name]));
      else below.append(button('btn sm link', '查看详情', function () { shown[t.name] = true; redraw(); }));
      var w = el('div', 'set-below'); w.append(below); row.append(w); row.classList.add('has-below');
    }
    if (locate === t.name) {
      locate = '';
      row.tabIndex = -1;
      setTimeout(function () { row.focus({preventScroll: true}); row.scrollIntoView({block: 'nearest'}); }, 0);
    }
    return row;
  }

  async function test(name, fetches, batch) {
    notes[name] = {text: '正在连接…'}; delete details[name]; delete shown[name]; if (!batch) redraw();
    var timer = fetches ? setTimeout(function () { if (notes[name] && notes[name].text === '正在连接…') { notes[name] = {text: SAY_FETCHING}; after(); } }, FETCH_HINT_MS) : null;
    try { var r = await call('probe', name); notes[name] = resultNote(r); if (detailOf(r)) details[name] = detailOf(r); }
    catch (e) { notes[name] = {text: plain(e), ok: false}; }
    finally { if (timer) clearTimeout(timer); }
    if (!batch) after();
    return notes[name];
  }

  async function importDialog() {
    var found;
    try { found = await call('scan'); } catch (e) { toast(plain(e)); return; }
    if (found.ok === false) { toast(found.error); return; }
    var fresh = found.found.filter(function (f) { return !f.saved; });
    if (!fresh.length) {
      var d0 = dialog('导入这台电脑上已配好的外部工具？', [el('p', '', '这台电脑上没找到其他软件配好的外部工具。')],
        [button('btn', '取消', function () { d0.close(); }), button('btn accent', '添加外部工具', function () { d0.close(); editDialog(null); })]);
      return;
    }
    var list = el('div', 'mcp-list'), boxes = [];
    fresh.forEach(function (f) {
      var row = el('label', 'mcp-pick'), cb = el('input'); cb.type = 'checkbox'; cb.checked = true; cb.value = f.revision ? f.name + ':' + f.revision : f.name; boxes.push(cb);
      // 带密钥的写明会连同密钥一起导入（写清会带上密钥，不用含糊的说法），密钥怎么存由框底下那句说
      var words = el('span'); words.append(el('span', '', f.name + '  '), el('small', '', '来自 ' + f.from.map(sourceName).join('、') + (f.secrets ? '，连同它的 ' + f.secrets + ' 个密钥一起导入' : '')));
      row.append(cb, words); list.append(row);
    });
    var go = button('btn accent', '', null), d;
    function count() { var n = boxes.filter(function (b) { return b.checked; }).length; go.textContent = '导入 ' + n + ' 个'; go.disabled = !n; return n; }
    boxes.forEach(function (b) { b.onchange = count; }); count();
    go.onclick = async function () {
      var names = boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; });
      go.disabled = true;
      var before = await call('status').catch(function () { return {strict: false}; }), done;
      if (d.closed()) return;
      try { done = await call('import', names); } catch (e) { toast(plain(e)); d.close(); return; }
      d.close();
      if (done.ok === false) { toast(done.error); return; }
      // 导入的马上试一次：npx、uvx 的这一试就把第一次要下载的下完（最多等 5 分钟），试通才挂给 AI
      var results = [], queue = done.names.slice();
      async function next() {
        while (queue.length) {
          var name = queue.shift();
          results.push(await test(name, (done.fetches || []).includes(name), true));
        }
      }
      var workers = Array.from({length: Math.min(queue.length, 3)}, next);
      after();
      await Promise.all(workers);
      after();
      toast('已导入 ' + done.imported + ' 个，' + results.filter(function (r) { return r && r.ok; }).length + ' 个能用');
      if (done.strict && !before.strict) setTimeout(function () { toast('以后成员只用这里接好的外部工具，不再用别的软件里配的。'); }, 3400);
    };
    // 只读取、密钥怎么存那句放在列表上面：在列表底下像最后一条的一部分，勾之前就该看到
    d = dialog('导入这台电脑上已配好的外部工具？', [el('p', 'mcp-hint mcp-lead', '只读取，不改那些软件的设置。密钥加密保存在本机系统里，不会写进项目文件夹。'), list],
      [button('btn', '不导入', function () { d.close(); }), go]);
  }

  function kvRows(title, rows) {   // 环境变量 / 请求头：键、值、「是密钥」
    var wrap = el('div'), list = el('div');
    function add(r) {
      var line = el('div', 'mcp-kv'), k = el('input', 'mcp-in'), v = el('input', 'mcp-in'), lab = el('label'), cb = el('input');
      k.placeholder = '键'; v.placeholder = r && r.secret ? '已存，留空则不改' : '值'; k.value = r ? r.key : ''; v.value = r ? r.value : '';
      cb.type = 'checkbox'; cb.checked = !!(r && r.secret); v.type = cb.checked ? 'password' : 'text';
      cb.onchange = function () { v.type = cb.checked ? 'password' : 'text'; };
      v.oninput = k.oninput = function () { if (!cb.checked && looksSecret(k.value, v.value)) { cb.checked = true; v.type = 'password'; } };
      lab.append(cb, document.createTextNode('是密钥')); line.append(k, v, lab); line.read = function () { return {key: k.value.trim(), value: v.value, secret: cb.checked}; };
      list.append(line);
    }
    (rows || []).forEach(add);
    var f = el('div', 'mcp-f'); f.append(el('label', '', title), button('btn sm subtle', '加一行', function () { add(null); }));
    wrap.append(f, list); wrap.read = function () { return [].map.call(list.children, function (x) { return x.read(); }).filter(function (r) { return r.key; }); };
    return wrap;
  }

  // 除了 Key 还有别的变了，以前的放行和开关就不算数：存好当场说清变的是哪几处（saved.changed，后台比出来的）、哪几个项目里它现在关着、去哪打开
  function reopenDialog(t, saved) {
    var names = saved.reopen || [], more = names.length > 8;
    if (!names.length && !saved.reopen_unknown) return;
    var title = t && t.title ? toolTitle(t.title) : saved.name;
    var d = dialog('「' + title + '」要在项目里重新打开', [
      el('p', '', '它的' + ((saved.changed || []).join('、') || '设置') + '变了，以前的放行不再算数。' + (names.length
        ? '这' + (names.length > 1 ? '几' : '一') + '个项目里它现在关着：' + names.slice(0, 8).map(function (n) { return '「' + n + '」'; }).join('、') + (more ? '等 ' + names.length + ' 个' : '') + '。'
        : '软件这会儿读不到各个项目的开关记录，列不出是哪几个。')),
      el('p', '', '要接着用，先打开那个项目，再到「设置 → 外部工具」最下面把它打开。')],
      [button('btn accent', '知道了', function () { d.close(); })]);
  }

  function editDialog(t) {
    var e = t ? t.edit : {}, kind = t ? (t.type === 'stdio' ? 'stdio' : t.type) : 'stdio';
    var name = el('input', 'mcp-in'); name.placeholder = 'bilibili'; name.value = t ? t.name : '';
    var command = el('input', 'mcp-in'); command.placeholder = 'python'; command.value = e.command || '';
    var args = el('input', 'mcp-in'); args.placeholder = '-m bilibili_mcp'; args.value = e.args || '';
    var url = el('input', 'mcp-in'); url.placeholder = 'https://example.com/mcp'; url.value = e.url || '';
    var env = kvRows('环境变量', e.env), heads = kvRows('请求头', e.headers);
    var local = el('div'), web = el('div'), segBox = el('div');
    function field(label, input) { var f = el('div', 'mcp-f'); f.append(el('label', '', label), input); return f; }
    local.append(field('命令', command), field('参数', args), env);
    web.append(field('网址', url), heads);
    function show() {
      local.hidden = kind !== 'stdio'; web.hidden = kind === 'stdio'; segBox.textContent = '';
      segBox.append(ui.seg('连接方式', [['stdio', '本机程序'], ['http', '网址']], kind === 'stdio' ? 'stdio' : 'http', function (v) { kind = v === 'stdio' ? 'stdio' : (t && t.type === 'sse' ? 'sse' : 'http'); show(); }));
    }
    show();
    var told = el('span', 'mcp-said'), more = el('div'), go = button('btn accent', '测试并保存', null), d;
    function form() { return {name: name.value.trim(), old: t ? t.name : '', type: kind, command: command.value, args: args.value, url: url.value, env: env.read(), headers: heads.read(), timeout_s: t ? t.timeout_s : undefined}; }
    go.onclick = async function () {
      told.className = 'mcp-said'; told.textContent = '正在连接…'; more.textContent = ''; go.disabled = true;
      try {
        var tested = form();
        var r = await call('probe-new', tested);
        if (d.closed()) return;
        if (JSON.stringify(tested) !== JSON.stringify(form())) {
          told.textContent = '内容已改，请重新测试。'; return;
        }
        if (!r.ok && !(t && t.oauth && r.oauth_required)) {
          told.className = 'mcp-said bad'; told.textContent = said(r); detailButton(told, more, r);
          return;
        }
        var saved = await call('save', tested);
        if (saved.ok === false) { told.className = 'mcp-said bad'; told.textContent = saved.error; return; }
        notes[saved.name] = resultNote(r);
        d.close(); redraw(); reopenDialog(t, saved);
      } catch (err) { told.className = 'mcp-said bad'; told.textContent = plain(err); }
      finally { go.disabled = false; }
    };
    d = dialog(t ? '编辑外部工具' : '添加外部工具', [t ? null : el('p', 'mcp-hint', '照这个工具的说明填。'), field('名称', name), field('连接方式', segBox), local, web,
      el('p', 'mcp-hint', '值像密钥时自动勾上，勾上的加密保存在本机系统里。'), more], [told, button('btn', '取消', function () { d.close(); }), go]);
  }

  function removeDialog(t) {
    var d = dialog('删除 ' + (t.title ? toolTitle(t.title) : t.name) + '？', [el('p', '', '它的密钥也会从本机系统里一起删掉。')],
      [button('btn', '取消', function () { d.close(); }), button('btn accent', '删除', async function () {
        try {
          var result = await call('remove', t.name);
          if (result.ok === false) { d.close(); toast(result.error); redraw(); return; }   // 重画一遍：工具可能已经移除了，没成的只是后面收尾
        } catch (e) { d.close(); toast(plain(e)); redraw(); return; }
        d.close(); delete notes[t.name]; redraw();
      })]);
  }

  // 只管现在打开的这一个项目的开关：标题写项目名，说明写清只管它（原来标题「这个项目用的外部工具」、下面一行项目名，
  // 和上面每个工具右边的开关分不清各管什么）。读不到项目、项目里一个都没有的，这一节不摆（没有能开关的）
  async function projectSection(folder, st) {
    var short = String(folder).split(/[\\/]/).filter(Boolean).pop() || folder;
    var info = await call('project', folder).catch(function () { return null; });
    if (!info || !info.project || !info.servers || !info.servers.length) return null;
    // 说明里说现在跟不跟着默认（不然看不出这里的「开」是自己选的还是跟着默认，「改过一次就不再跟着」又让人犹豫）
    var sub = info.own ? '只管这一个项目。这个项目单独改过，不跟着上面的「' + DEFAULT_LABEL + '」。'
      : '只管这一个项目。现在跟着上面的「' + DEFAULT_LABEL + '」；在这里改过一次，就不再跟着。';
    return {title: '「' + short + '」这个项目', sub: sub, short: short, rows: info.servers.map(function (s) {
      return {key: 'mcp-project-' + s.name, name: s.name, words: '外部工具 项目 开关', control: ui.seg('「' + short + '」里用不用 ' + s.name, [['on', '开'], ['off', '关']], s.on ? 'on' : 'off', function (v) { flip(folder, s, v === 'on'); })};
    })};
  }

  async function flip(folder, s, on) {
    function ask(title, words) {
      var d = dialog(title, [el('p', '', words)], [button('btn', '不允许', function () { d.close(); }), button('btn accent', '允许这个项目用', async function () {
        d.close();
        try {
          var done = await call('approve', folder, s.name);
          if (done.again) { ask('没能打开「' + s.name + '」', done.error); return; }   // 放行记录坏了，软件换好了新的：说清楚，就在这个小窗里再点一次
          if (done.ok !== false) done = await call('project-set', folder, s.name, true);
          if (done.ok === false && done.error) {   // 没成的原因留在小窗里等人看完
            var why = dialog('没能打开「' + s.name + '」', [el('p', '', done.error)], [button('btn accent', '知道了', function () { why.close(); })]);
          }
        } catch (e) { toast(plain(e)); }
        redraw();
      })]);
    }
    try {
      var r = await call('project-set', folder, s.name, on);
      if (r.ask) {
        ask('让 AI 用 ' + s.name + '？', s.writes_outside ? '它会写项目文件夹以外的位置。软件只能记下它写了什么，拦不住。' : '它会调用别的 AI，用的是那边的额度，软件看不到过程。');
        return;
      }
      if (r.ok === false) toast(r.error);
    } catch (e) { toast(plain(e)); }
    redraw();
  }

  S.addPanel({id: 'mcp', title: '外部工具', summary: '导入、添加、测试外部工具', group: 'AI', after: 'providers',
    icon: 'M7.2 3.6v3.2M12.8 3.6v3.2M5.6 6.8h8.8v2.8a4.4 4.4 0 0 1-8.8 0zM10 14v2.4', build: build});

  // ── 项目对话顶部：项目带着别家的外部工具配置 ──
  // 每次切项目主进程都起一次检查，回来的先后不定：回来时先问一句现在摆的是不是这个项目，不是就不挂
  var dismissed = {};
  if (api.onForeign) api.onForeign(async function (folder, r) {
    var now = await call('current').catch(function () { return folder; });
    if (now !== folder) return;
    var old = document.querySelector('.mcp-banner'); if (old) old.remove();
    var page = document.getElementById('project-page');
    if (!page || !r || !r.found || !r.found.length || dismissed[folder]) return;
    var bar = el('div', 'mcp-banner'); bar.setAttribute('role', 'status');
    bar.append(el('span', '', r.text), button('btn sm', '知道了', function () { dismissed[folder] = true; bar.remove(); }));
    page.prepend(bar);
  });
})();
