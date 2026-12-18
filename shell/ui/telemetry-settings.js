// 匿名用量统计的页面一侧：新手引导走完（或跳过）以后告知一次，设置里加一栏「隐私」。
// 这个弹窗是告知，不是二选一。只有一个「知道了」，没有「不同意」，也不放跳到设置的链接；不想发在设置里关。
// 点「知道了」只记下看过（telemetry('seen')），开关原样（默认开，设置里关过的照旧关）。没看过说明（status 的 asked 不是 true）之前，后台什么都不组装、不发。
// 一屏只出一个弹层：引导、教程、新建项目、功能说明、更新提示这些弹层开着时不弹，关掉、静下来以后再弹。开关关着的人不弹（说明写的是「会发」），在设置里打开时再弹。
// 开关和状态都经 preload 的 creator.telemetry(op, value)（shell/telemetry-ipc.cjs）；组装、排队、发送在 Python（shell/telemetry.py）。
// 示例和设置页显示的原文，跟真正发出去的是同一种写法：10 个键，按 telemetry.py 的 FIELDS 先后，紧凑 JSON（tests/test_telemetry.py 核对）。
// 「服务器不保存你的 IP」已对过线上统计服务器的代码（不读、不存 IP）。
(function (root) {
  'use strict';
  var doc = root.document;
  var EXAMPLE = '{"model":"deepseek-v4.1-flash","input_tokens":12034,"output_tokens":812,"provider":"opencode","cache_read_tokens":9000,"cache_write_tokens":0,"verdict":"ok","duration_ms":48210,"app_version":"0.1.0","os":"win32"}';
  var WHAT = [['模型名', '比如 glm-5.3；自己起的别名写成 custom'], ['AI 程序名', '比如 opencode'], ['用量', '输入、输出、缓存读写各用了多少（token 数）'],
    ['用时', '这一轮用了多少毫秒'], ['是否成功', '做完、额度用完、被拦这类'], ['软件版本、系统类型', '比如 0.1.0、win32'], ['不发', '对话、提示词、文件、路径、密钥、设备编号、IP']];
  // 说明的字（要讲明点了知道了就开始发）：会报、报什么不报什么（照 telemetry.py 的 FIELDS 十个键写全）、在哪关（只用文字说，不做成链接）
  var TXT = {title: '小薇会发送匿名用量统计', ok: '知道了',
    what: '点「知道了」前什么都不发，点了以后从下一轮开始发。每轮干完，小薇会向自己的统计服务器发一条记录，用来看哪些模型好用、哪里常出错。记录只有这些：模型名、AI 程序名、用量（输入、输出、缓存读写各多少 token）、用时、这一轮做成了没有（做完了、额度用完了、被拦了等）、软件版本、系统类型。',
    not: '不发对话、提示词、文件、文件夹路径、密钥和设备编号。不会发给你用的模型服务商。服务器不保存你的 IP。',
    off: '不想发，打开设置，在「隐私」里关掉「发送匿名用量统计」。',
    sample: '看一条发出去的样子'};
  var SHIELD = 'M10 3.2l5.6 2v4.4c0 3.6-2.4 6.1-5.6 7.6-3.2-1.5-5.6-4-5.6-7.6V5.2zM7.6 10l1.7 1.7 3.2-3.4';

  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function button(cls, text, on) { var b = el('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }
  function plain(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0]; }
  function api() { return root.creator && typeof root.creator.telemetry === 'function' ? root.creator : null; }
  async function status() { var a = api(); if (!a) return null; try { return await a.telemetry('status'); } catch (e) { return null; } }
  function clock(ms) { var d = new Date(ms); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); }
  function code(line) { var p = el('pre', 'tl-code'); p.textContent = line; p.dataset.auditSkip = 'telemetry-line'; return p; }

  // 一句很快消失的提示（屏幕阅读器也念）：设置页里改了开关、清空了待发送
  var toastTimer = null;
  function toast(text) {
    var t = doc.getElementById('tl-toast');
    if (!t) { t = el('div', 'tl-toast'); t.id = 'tl-toast'; t.setAttribute('role', 'status'); t.setAttribute('aria-live', 'polite'); doc.body.append(t); }
    t.textContent = text; t.classList.add('on');
    clearTimeout(toastTimer); toastTimer = setTimeout(function () { t.classList.remove('on'); }, 2400);
    return t;
  }

  // 说明盖住标题栏以下（.tl-host 从标题栏下沿开始）：标题栏只留最小化、最大化、关窗口能点，不点「知道了」也能关软件，下次打开再弹；标题栏别的按钮先点不到
  function bar(on) { [].forEach.call(doc.querySelectorAll ? doc.querySelectorAll('.titlebar button:not([data-window])') : [], function (b) { b.inert = on; }); }
  // 默认焦点在标题。只有「知道了」一个按钮；Esc、点旁边都不关，要点了才算看过
  function ask() {
    var old = doc.getElementById('tl-ask'); if (old) return Promise.resolve(null);
    return new Promise(function (done) {
      var host = el('div', 'mp-host tl-host'); host.id = 'tl-ask';
      var mask = el('div', 'mp-mask'), box = el('div', 'mp-sheet tl-sheet'), hd = el('div', 'mp-hd'), body = el('div', 'mp-confirm tl-body');
      box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-labelledby', 'tl-ask-title');
      var title = el('b', 'mp-title', TXT.title); title.id = 'tl-ask-title'; hd.append(title);
      var fold = el('details', 'mp-fold tl-fold');
      fold.append(el('summary', '', TXT.sample), code(EXAMPLE));
      body.append(el('p', 'mp-cp', TXT.what), el('p', 'mp-cp tl-safe', TXT.not), fold, el('p', 'mp-cp tl-later', TXT.off));
      var said = el('p', 'mp-cp tl-said hidden'); said.setAttribute('role', 'alert');
      var act = el('div', 'mp-act tl-act');
      var ok = button('btn accent tl-ok', TXT.ok, function () { seen(); }); ok.id = 'tl-ok';
      act.append(ok); body.append(said, act);
      box.append(hd, body); mask.append(box); host.append(mask);
      function trap(ev) {
        if (!doc.getElementById('tl-ask')) return;
        if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); return; }
        if (ev.key !== 'Tab') return;
        var f = [].slice.call(box.querySelectorAll('summary, button:not(:disabled)')); if (!f.length) return;
        if (doc.activeElement === title) { ev.preventDefault(); ev.stopPropagation(); f[ev.shiftKey ? f.length - 1 : 0].focus(); return; }
        var i = f.indexOf(doc.activeElement), n = ev.shiftKey ? (i <= 0 ? f.length - 1 : i - 1) : (i < 0 || i === f.length - 1 ? 0 : i + 1);
        ev.preventDefault(); ev.stopPropagation(); f[n].focus();
      }
      async function seen() {
        ok.disabled = true;
        try { await api().telemetry('seen'); }
        catch (e) {
          said.textContent = '没存下来：' + plain(e).replace(/。+$/, '') + '。再点一次。';
          said.classList.remove('hidden'); ok.disabled = false; ok.focus(); return;
        }
        doc.removeEventListener('keydown', trap, true); host.remove(); bar(false); done(true);
      }
      doc.addEventListener('keydown', trap, true);
      title.tabIndex = -1; doc.body.append(host); bar(true); title.focus();
    });
  }
  // 新手引导还没走完：第一次打开（引导状态 new）、引导或七步教程正开着、引导正要自己弹出来。引导走完或跳过以后才说明统计。
  // 没有引导（后端没接、自查）就不等。引导的状态问后台（creator.onboard('status')），开没开着问 ui/onboard.js（CreatorOnboard.busy）
  async function guiding() {
    var O = root.CreatorOnboard, C = root.creator;
    if (!O || !C || typeof C.onboard !== 'function' || (O.available && !O.available())) return false;
    if (O.busy && O.busy()) return true;
    try { var st = await C.onboard('status'); return !!st && !st.checking && st.state === 'new'; } catch (e) { return false; }
  }
  // 别的弹层开着没有：看得见的遮罩（.mp-mask，新建项目、选模型这些）、模态框（aria-modal、<dialog open>、alertdialog，含更新提示、功能说明卡）、引导层。
  // 不等一直挂着的小提示（跳过引导后的「继续接入」、首页教程横条），那些不挡操作，等它们说明就永远出不来
  function covered() {
    var list = doc.querySelectorAll ? doc.querySelectorAll('.mp-mask, [aria-modal="true"], dialog[open], [role="alertdialog"], #ob-layer, .mcp-scrim') : [];
    return [].some.call(list, function (n) { return !(n.closest && n.closest('#tl-ask')) && (!n.getClientRects || n.getClientRects().length > 0); });
  }
  function nap(ms) { return new Promise(function (r) { root.setTimeout(r, ms); }); }
  // 软件一打开（或在设置里把统计打开）就看要不要说明：看过了、开关关着、或者在自查（隐藏窗口、截图）就不弹；
  // 引导没走完、别的弹层开着就每 0.7 秒再看，连着两次都空着（静下来了）才弹，免得刚关掉一个、下一个马上要开的那一下抢进去。自查要看就直接调 ask()
  var waiting = false;
  async function maybeAsk() {
    if (waiting) return null;
    var st = await status(); if (!st || st.asked || st.on === false || st.checking) return null;
    waiting = true;
    try {
      for (var calm = 0; calm < 2;) { await nap(700); calm = (await guiding()) || covered() ? 0 : calm + 1; }
    } finally { waiting = false; }
    st = await status(); if (!st || st.asked || st.on === false) return null;   // 等的时候看过了、或者在设置里关掉了
    return ask();
  }

  // ── 设置 → 隐私 ──
  function badge(last) {
    if (!last) return null;
    // 清掉的（清空待发送、统计关了又开）写「已清掉」，和旁边那句「这一条清掉了，不会再发」说同一件事，不写「没发出去」像是网络出了问题
    var words = last.state === 'sent' ? '已发送 ' + clock(last.at) : last.state === 'pending' ? '待发送' : last.why === 'cleared' ? '已清掉' : '没发出去';
    var b = el('span', 'tl-badge ' + last.state, words); b.dataset.state = last.state; return b;
  }
  function lastWords(st) {
    var l = st.last, out = [];
    if (!l) out.push('还没有记录。');
    else if (l.state === 'failed' && l.why === 'cleared') out.push('这一条清掉了，不会再发。');
    else if (l.state === 'failed' && l.why === 'rejected') out.push('最近一次没发出去：统计服务器没收这一条。');
    else if (l.state === 'failed' && st.on) out.push('最近一次没发出去：连不上统计服务器。有网时会补发。');
    if (st.droppedPrivacy > 0) out.push(el('div', 'set-desc set-warn', '有 ' + st.droppedPrivacy + ' 条因为带着像路径的内容，没有发。'));
    return out;
  }
  function whatFold() {
    var d = el('details', 'mp-fold tl-what'), list = el('dl', 'tl-fields');
    d.append(el('summary', '', '会发哪些内容'));
    WHAT.forEach(function (w) { list.append(el('dt', '', w[0]), el('dd', '', w[1])); });
    d.append(list); return d;
  }
  async function build() {
    var st = await status(), redraw = function () { if (root.CreatorSettings) root.CreatorSettings.draw(); };
    if (!st) return [{title: '匿名用量统计', rows: [{key: 'telemetry', name: '发送匿名用量统计', desc: '读不到统计的设置。'}]}];
    var seg = root.CreatorSettings.ui.seg;
    var rows = [{key: 'telemetry', name: '发送匿名用量统计', words: '隐私 统计 匿名 用量 发送 数据',
      desc: ['打开后，每轮干完向小薇自己的统计服务器发一条：模型名、AI 程序名、用量（输入、输出、缓存读写各多少 token）、用时、这一轮做成了没有（做完了、额度用完了、被拦了等）、软件版本、系统类型。不发对话、提示词、文件、文件夹路径、密钥和设备编号；不会发给你用的模型服务商，服务器不保存 IP。', !st.on && st.pending > 0 ? '还有 ' + st.pending + ' 条没发，不会再发。' : null],
      // 开关照存的值画。开着但还没看过说明的，下一个空当就弹说明（maybeAsk），点了「知道了」才开始发
      control: seg('发送匿名用量统计', [['on', '开'], ['off', '关']], st.on ? 'on' : 'off', async function (v) {
        try { var now = await api().telemetry('choose', v === 'on'); toast(v === 'on' ? '已打开，之后每轮干完发一条' : '已停止发送'); if (now && now.on && !now.asked) maybeAsk(); }
        catch (e) { toast('没改成：' + plain(e)); }
        redraw();
      }), below: whatFold()},
    {key: 'telemetry-last', name: '最近一条', words: '最近 原文 JSON 记录', desc: lastWords(st), control: badge(st.last), below: st.last ? code(st.last.line) : null}];
    if (st.pending > 0) {
      var n = st.pending;
      rows.push({key: 'telemetry-pending', name: '待发送 ' + n + ' 条', words: '待发送 清空 队列',
        control: button('btn sm', '清空待发送', async function () {
          try { await api().telemetry('clear'); toast('已清空 ' + n + ' 条'); } catch (e) { toast('没清成：' + plain(e)); }
          redraw();
        })});
    }
    return [{title: '匿名用量统计', rows: rows}];
  }

  root.CreatorTelemetry = {ask: ask, maybeAsk: maybeAsk, build: build, toast: toast, EXAMPLE: EXAMPLE, WHAT: WHAT, TXT: TXT};
  if (root.CreatorSettings && root.CreatorSettings.addPanel) {
    root.CreatorSettings.addPanel({id: 'privacy', title: '隐私', summary: '匿名用量统计', icon: SHIELD, group: '', after: 'chat', build: build});
  }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', function () { maybeAsk(); });
  else maybeAsk();
})(window);
