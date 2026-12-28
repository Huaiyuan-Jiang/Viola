// 新手教程：在真的软件界面上一步步带着看。能指到真东西的（新建项目、首页说话框、项目页的成员和按钮、额度）就把那一块圈出来
// 其余的地方压暗、点不到；这台电脑上还没有项目、那个按钮还没出现时，卡片放到中间，里面一小块同样样子的示例（标着「示例」）。
// 第一次打开软件时由引导（ui/onboard.js）在下载安装的那几分钟里开；设置「通用」第一节「帮助」、首页那一行（还没看完时）能再看。
// 下载安装的进度在标题栏里那颗小药丸上（ui/onboard.js 的 drawPill），教程开着时也看得见，装好了点它回到引导。
(function (root) {
  'use strict';
  const doc = root.document;
  // 看得见：自己和往上每一层都没有 hidden，并且排出了版面（display:none 的没有框）
  const visible = n => { if (!n) return false; for (let x = n; x; x = x.parentElement || x.parent) if (x.classList && x.classList.contains('hidden')) return false; return !n.getClientRects || n.getClientRects().length > 0; };
  const q = sel => doc.querySelector ? doc.querySelector(sel) : null;
  let hooks = {};
  const project = () => { try { const s = hooks.project ? hooks.project() : null; return s && Array.isArray(s.seats) && s.seats.length ? s : null; } catch (e) { return null; } };
  const onProject = () => project() ? 'project' : null;
  // 这台电脑能不能听视频里说的话（教程第二、三、四步的字跟着它）：
  // prog 是接好了转写程序（settings('transcribe-get')，和素材插件 hear.py 找转写命令是同几处），ears 是能直接听音频的 AI（TeamUI.Settings.hearers，和核心 job.hearers 一个判法）。
  // 和设置页「转写」那一节用的同两样，不另写一套；以后本机转写接进素材插件、transcribe-get 跟着说有，这里自己就变成「听得了」。
  // 还没读出来是 null：先不许诺，也不说做不了，读出来再画一遍
  async function hearing() {
    if (hooks.hearing) return hooks.hearing();
    const api = root.creator, TS = root.TeamUI && root.TeamUI.Settings;
    let tr = null, ears = [];
    try { tr = api && typeof api.settings === 'function' ? await api.settings('transcribe-get') : null; } catch (e) { tr = null; }
    try { ears = TS && TS.hearers ? (await TS.hearers()) || [] : []; } catch (e) { ears = []; }
    const prog = !!(tr && tr.ok !== false && (tr.timed_cmd_set === true || tr.text_cmd_set === true));
    // 软件自己能转写（存了 MiniMax 套餐 Key、没接自己的转写程序时，素材插件把录音发给 MiniMax）：transcribe-get 回 service，录音要发给的那家
    const svc = tr && tr.ok !== false && tr.service && (!prog || tr.service.timed || tr.service.text) && typeof tr.service.title === 'string' ? tr.service.title : '';
    // 本地转写工具装好了、这条没接自己的程序（transcribe-get 的 local 带着哪一种归它用）：转写在这台电脑上做，不用叫听写帮手
    const local = !!(tr && tr.ok !== false && !prog && tr.local && (tr.local.timed === true || tr.local.text === true));
    return Object.assign({prog, ears: Array.isArray(ears) ? ears : []}, svc ? {service: svc,...(tr.service.metered?{metered:true}:{})} : {}, local ? {local: true} : {});
  }
  const H = () => (T && T.hear) || null;
  // 检查的叫法从模板里读（check-ui.js 的 nameOf），页面不另抄一份（tests/test_rules.py 守着）
  const checkName = n => (root.CheckUI && root.CheckUI.nameOf ? root.CheckUI.nameOf(n) : n);
  const canHear = () => { const x = H(); return !!x && (x.prog || !!x.service || !!x.local || x.ears.length > 0); };
  // 要请听写帮手来听：没选转写程序、软件自己也转不了、但有能直接听音频的 AI（正文那一句和示例里的听写帮手同一个条件）
  const helper = () => { const x = H(); return !!x && !x.prog && !x.service && !x.local && x.ears.length > 0; };
  // 录音要发到别家时说清：发给谁、花哪份额度（和设置「转写」那一节同一句）
  // 和设置「转写」那一节同一句
  const SENT = name => '需要转写讲话时，音频会离开这台电脑，上传给 ' + name + ' 转写，费用计入你的 ' + name + ' 套餐额度。';
  function upload(info) {
    const own=info.prog?'你选的转写程序可能会上传音频。另一种转写方式会把音频上传给 ':'需要转写讲话时，音频会离开这台电脑，上传给 ';
    if (info.metered) return own+info.service+' 转写，按录音时长另外收费。';
    return info.prog ? own+info.service+'，费用计入套餐额度。' : SENT(info.service);
  }
  const SENT_LOCAL = '做字幕、剪口播时，本地转写工具会在这台电脑上把讲话转成文字，录音不上传，不花钱也不占套餐额度。';   // 本地转写工具装好了、没接自己的程序时第 3 步接的那一句
  // 听不到讲话时第 3 步下面的黄框：一行约 27 字、最多 3 行
  const NO_EARS = 'AI 现在拿不到视频里的讲话，只有字幕、口播这类活做不好。去设置「通用」的「转写」里选本机转写程序，也可以自己准备文字稿，放进项目文件夹或在对话里发给 AI。';

  // 每一步：title、body 是界面上的字；anchor 找要圈出来的真东西（找不到就放示例）；page 是要先去的页。
  // 七步（AF 10 章：首次导览不超过七屏）：原来一上来教说话，说话框却写着「先新建一个项目」，所以第一步先教建项目、放视频；
  // 交付检查和成片卡片是交成片的同一件事，并成一步
  const STEPS = [
    {id: 'project', page: 'home', anchor: () => q('#new-project-btn'), title: '先建一个项目',
      body: '一个项目就是一个文件夹。建好以后，把要剪的视频放进去，或者直接拖进窗口。'},
    {id: 'say', page: 'home', anchor: () => q('#home-composer'), title: '一句话说要什么',
      body: '用平常的话说就行，比如这几句。AI 团队会自己分工去做。',
      // 听不了讲话时不举加字幕的例子（照着说了也做不成）
      examples: () => canHear() ? ['帮我剪一个 30 秒左右的精华', '给这个视频加上字幕', '再做一个适合发抖音的竖屏版'] : ['帮我剪一个 30 秒左右的精华', '再做一个适合发抖音的竖屏版']},
    {id: 'team', page: onProject, anchor: () => project() ? q('.members') : null, title: 'AI 成员',
      body: () => '每个项目默认有两位成员。Viola接你的需求、分配任务并亲自剪辑，剪完后交给审片员检查成片。点成员卡片左上角的齿轮图标，可以更换这位成员用的 AI 服务商或模型。'
        + (!canHear() ? '' : H().service ? upload(H()) : H().prog ? '你已选了本机转写程序，对应转写不再传给 MiniMax，但程序可能把音频发到别家云端。'
          : H().local ? SENT_LOCAL : '需要讲话内容、这台电脑又转不了时，软件会摆一张听音卡问你。要你本人点「只发这一次」，录音才会发到网上给临时叫来的听写帮手（软件会要求它只听卡上写的那几段，但管不住它真的只读那几段）。在场的成员不自己打开录音，在对话里说「可以」不算。'),
      note: () => H() && !canHear() ? NO_EARS : '', sample: 'team'},
    {id: 'aitalk', page: onProject, anchor: () => project() ? q('#ai-toggle') : null, title: 'AI 之间的对话',
      body: '对话区默认只显示你和成员之间的消息，成员彼此的沟通不在这里显示。打开项目页顶上的「AI 之间的对话」，可以在新窗口里查看这些消息。这个按钮要等成员之间说过话才会出现。', sample: 'aitalk'},
    {id: 'deliver', page: onProject, anchor: () => project() ? q('#check-btn') : null, title: '交付成片',
      body: '成片会回到对话里，点开就能播放。修改另存为新版本。新项目默认开启 11 项交付检查，发现问题只提醒，照常交片。你可以在「交付检查」里关闭。旧项目保留原设置。',
      sample: 'deliver'},
    // 不圈关闭键：圈出来像是要你点它（会有人真的去点）
    {id: 'close', page: null, anchor: () => null, title: '关掉也接着干',
      body: '还有 AI 在干活时关掉窗口，软件会缩到屏幕右下角时间旁边的小图标里，活接着干。下次打开这个项目，接着上次的话说。'},
    {id: 'quota', page: null, anchor: () => q('#nav-usage'), title: '各家的额度',
      body: '每家 AI 的套餐还剩多少、账户里还有多少钱，点「额度」看。'}];

  let T = null;   // 正在放的这一次：{at, opts, back, el...}
  function h(tag, cls, text) { const n = doc.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = root.CreatorMac ? root.CreatorMac.say(text) : text; return n; }
  function btn(cls, text, on) { const b = h('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }

  // 看完没看完记在本机（看到最后一步按「看完了」才算）：首页那一行「新手教程」看完就不再出（renderer.js 的 drawTourTip）。
  // 跳过时记下停在第几步：首页那一行写「看到第 N 步」，按「接着看」从那一步放（提示收起以后就只能从头来）
  const SEEN = 'creator-tour', AT = 'creator-tour-at';
  function store() { try { return root.localStorage || null; } catch (e) { return null; } }
  function seen() { const s = store(); try { return !!s && s.getItem(SEEN) === 'seen'; } catch (e) { return false; } }
  function lastAt() { const s = store(); try { const n = s ? Number(s.getItem(AT)) : 0; return n > 0 && n < STEPS.length ? n : 0; } catch (e) { return 0; } }
  function remember(at) { const s = store(); try { if (s) { if (at > 0) s.setItem(AT, String(at)); else s.removeItem(AT); } } catch (e) { /* 记不下就从头放 */ } }
  function markSeen() { const s = store(); try { if (s) { s.setItem(SEEN, 'seen'); s.removeItem(AT); } } catch (e) { /* 记不下就下次再出那一行 */ } }

  // 跳过以后说一声以后在哪能再找到。在左下角，有说话框时贴在它上面、和它左边对齐，不挡操作；
  // 带一个回去的按钮（跳错了点它就回去），十几秒后自己收起，鼠标停在上面或焦点在里面时不收。首页那一行和设置里那一栏一直都在，这里只是当下说一声。
  // 只说以后去哪，不复述「收起来了」（刚按的就是「跳过」，看得见）
  // 跳过以后告诉用户去哪里能再打开
  const HINT = {tour: '以后可以在设置「通用」的「新手入门」里打开新手教程', tourResume: '继续新手教程',
    onboard: '以后随时可以在设置「通用」的「新手入门」打开 AI 接入引导', onboardResume: '继续接入',
    tipOff: '首页新手教程入口已隐藏，在设置「通用」的「新手入门」还能打开', undo: '恢复显示', close: '关闭提示'};
  let hintEl = null, hintTimer = null, HINT_MS = 15000;
  function unhint() { if (hintTimer) { root.clearTimeout(hintTimer); hintTimer = null; } if (hintEl) { hintEl.remove(); hintEl = null; } }
  function hint(text, action) {
    unhint();
    const el = h('div', 'ob-hint'); el.id = 'ob-hint'; el.setAttribute('role', 'status');
    el.append(h('span', 'ob-hint-text', text));
    if (action) el.append(btn('btn sm', action.label, () => { unhint(); action.run(); }));
    const x = btn('ob-hint-x', '×', unhint); x.setAttribute('aria-label', HINT.close); x.title = HINT.close; el.append(x);
    const later = () => { if (hintTimer) root.clearTimeout(hintTimer); hintTimer = root.setTimeout(() => { if (hintEl === el) unhint(); }, HINT_MS); };
    const hold = () => { if (hintTimer) { root.clearTimeout(hintTimer); hintTimer = null; } };
    el.onmouseenter = hold; el.onmouseleave = later; el.onfocusin = hold; el.onfocusout = later;
    if (doc.body) doc.body.append(el);
    // 别盖住说话框和它左边的「选项目」：下面有看得见的说话框（首页、项目页底下那一栏）时贴在它上面
    const dock = Array.from(doc.querySelectorAll ? doc.querySelectorAll('.dock') : []).find(n => n.getClientRects && n.getClientRects().length && n.getBoundingClientRect);
    const vh = root.innerHeight || 0, r = dock ? dock.getBoundingClientRect() : null;
    if (vh && r && r.top > 0 && r.top < vh) { el.style.bottom = Math.max(16, Math.round(vh - r.top + 8)) + 'px'; if (r.left > 0) el.style.left = Math.round(r.left) + 'px'; }
    hintEl = el; later();
    return el;
  }

  // 示例：和项目页上同样的样子，字是这一步要讲的那件事；只是看的，点不了
  const SAMPLES = {
    team() {
      const w = h('div', 'ts-team');
      // 和引导配出来的默认团队一样（默认项目.json：Viola、审片员），用户在自己项目里找得到
      const list = [['Viola', '接你的话，安排大家干活'], ['审片员', '看成片、截图和抽出来的画面，也独立核对别人的结论']];
      if (helper()) list.push(['听写帮手', 'Viola按需叫来，只听讲话，做完退出', true]);   // 没有能直接听音频的 AI 时，示例里不摆听写帮手
      for (const [name, role, temp] of list) {
        const b = h('div', 'ts-badge');
        // 齿轮在卡片左上角，和项目页上的工牌、正文说的一致
        if (!temp) { const g = h('span', 'ts-gear'); g.setAttribute('aria-hidden', 'true'); g.innerHTML = (root.ICONS || {}).settings_20_regular || ''; b.append(g); }
        const face = h('span', 'ts-face', name.slice(0, 1)); face.setAttribute('aria-hidden', 'true');
        const mid = h('span', 'ts-mid'); const nm = h('span', 'ts-name', name); if (temp) nm.append(h('span', 'ts-temp', '临时'));
        mid.append(nm, h('span', 'ts-role', role)); b.append(face, mid);
        w.append(b);
      }
      return w;
    },
    aitalk() {
      const w = h('div', 'ts-talk');
      w.append(h('span', 'ts-toggle', 'AI 之间的对话'));
      const ears = helper();
      const m = h('div', 'ts-bubble'); m.append(h('span', 'ts-who', ears ? 'Viola 对 听写帮手' : 'Viola 对 审片员'), h('span', 'ts-say', ears ? '把开头两分钟的讲话转成文字发我。' : '成片剪好了，帮忙复查一下，重点看开头画面正不正常。'));
      w.append(m); return w;
    },
    deliver() {
      const w = h('div', 'ts-deliver-all');
      const ck = h('div', 'ts-check');
      // 检查的叫法从模板里读（check-ui.js 的 nameOf），页面不另抄一份（tests/test_rules.py 守着）
      for (const [file, ok, note] of [['编码器', true, '已通过'], ['剪映草稿', false, '没通过，AI 处理中']]) {
        const r = h('div', 'ts-ck ' + (ok ? 'ok' : 'warn')); r.append(h('i', 'ts-dot'), h('span', 'ts-ck-name', checkName(file)), h('span', 'ts-ck-st', note)); ck.append(r);
      }
      const card = h('div', 'ts-deliver');
      const hd = h('div', 'ts-dl-hd'); hd.append(h('span', 'ts-dl-tag', '做好了'), h('span', 'ts-dl-name', '旅行vlog_精华_v2.mp4'));
      const v = h('div', 'ts-dl-video'); const play = h('span', 'ts-play'); play.setAttribute('aria-hidden', 'true'); v.append(play, h('span', 'ts-dl-time', '0:31'));
      // 和项目页上真的成片卡一样：只有「做好了」、文件名、播放器
      card.append(hd, v);
      w.append(ck, card); return w;
    }};

  // 教程开着时底下的页面点不到、Tab 走不进去（标题栏照旧能最小化、关窗口）
  function cover(on) { for (const sel of ['.rail', '.content']) { const n = q(sel); if (n) n.inert = !!on; } }
  function mount() {
    const box = h('div', 'tour'); box.id = 'tour';
    box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true'); box.setAttribute('aria-labelledby', 'tour-title');
    const mask = h('div', 'tour-mask'), spot = h('div', 'tour-spot'), card = h('div', 'tour-card');
    box.append(mask, spot, card);
    box.onkeydown = ev => {
      if (ev.key === 'Escape') { stop(true); return; }
      if (ev.key === 'ArrowRight') go(T.at + 1); else if (ev.key === 'ArrowLeft' && T.at > 0) go(T.at - 1);
    };
    (doc.body || doc.documentElement).append(box);
    return {box, mask, spot, card};
  }
  function wantPage(step) { const p = typeof step.page === 'function' ? step.page() : step.page; return p || null; }
  function go(i) {
    if (!T) return;
    if (i >= STEPS.length) { stop(false); return; }
    T.at = Math.max(0, i);
    const step = STEPS[T.at], page = wantPage(step);
    if (page && hooks.page) { try { hooks.page(page); } catch (e) { /* 换不了页就在原地讲 */ } }
    draw();
    // 换了页以后版面要等一拍才定下来，再量一次位置
    if (root.requestAnimationFrame) root.requestAnimationFrame(() => place()); else root.setTimeout(place, 0);
  }
  function anchorOf(step) { let a = null; try { a = step.anchor(); } catch (e) { a = null; } return visible(a) ? a : null; }
  function draw() {
    const step = STEPS[T.at], card = T.el.card, a = anchorOf(step);
    T.anchor = a;
    card.replaceChildren();
    const n = h('div', 'tour-n', (T.at + 1) + ' / ' + STEPS.length);
    const title = h('h2', 'tour-title', step.title); title.id = 'tour-title';
    const val = v => typeof v === 'function' ? v() : v;
    card.append(n, title, h('p', 'tour-body', val(step.body)));
    const note = val(step.note); if (note) card.append(h('p', 'tour-note', note));
    const examples = val(step.examples);
    if (examples) { const ex = h('div', 'tour-ex'); for (const t of examples) ex.append(h('span', 'tour-say', t)); card.append(ex); }
    if (step.sample && !a && SAMPLES[step.sample]) { const s = h('div', 'tour-sample'); s.append(h('div', 'tour-sample-tag', '示例'), SAMPLES[step.sample]()); card.append(s); }
    const acts = h('div', 'tour-acts');
    if (T.at < STEPS.length - 1) acts.append(btn('tour-skip', '跳过教程', () => stop(true)));   // 最后一步没什么可跳过
    acts.append(h('span', 'tour-grow'));
    if (T.at > 0) acts.append(btn('btn', '上一步', () => go(T.at - 1)));
    const next = btn('btn accent', T.at === STEPS.length - 1 ? '看完了' : '下一步', () => go(T.at + 1)); next.id = 'tour-next';
    acts.append(next); card.append(acts);
    T.el.box.classList.toggle('centered', !a);
    T.el.box.dataset.step = step.id;
    if (next.focus) next.focus();
    place();
  }
  // 圈出来的那一块和卡片的位置：左栏里的一格卡片放右边；别的放在圈的下面，放不下放上面，再不行放右边、左边；离窗口边至少 16
  function place() {
    if (!T) return;
    const {spot, card} = T.el, a = T.anchor;
    const W = root.innerWidth || 1280, H = root.innerHeight || 860, pad = 8, gap = 14, edge = 16;
    if (!a || !a.getBoundingClientRect) { spot.style.display = 'none'; card.style.left = ''; card.style.top = ''; return; }
    const r = a.getBoundingClientRect();
    if (!r.width && !r.height) { spot.style.display = 'none'; T.el.box.classList.add('centered'); return; }
    const sr = {left: Math.max(4, r.left - pad), top: Math.max(4, r.top - pad), right: Math.min(W - 4, r.right + pad), bottom: Math.min(H - 4, r.bottom + pad)};
    Object.assign(spot.style, {display: '', left: sr.left + 'px', top: sr.top + 'px', width: (sr.right - sr.left) + 'px', height: (sr.bottom - sr.top) + 'px'});
    const cw = card.offsetWidth || 380, ch = card.offsetHeight || 220;
    const clampX = x => Math.max(edge, Math.min(W - cw - edge, x)), clampY = y => Math.max(edge + 40, Math.min(H - ch - edge, y));
    let x, y;
    if (sr.right < 140 && sr.right + gap + cw <= W - edge) { x = sr.right + gap; y = clampY(sr.top); }
    else if (sr.bottom + gap + ch <= H - edge) { x = clampX(sr.left); y = sr.bottom + gap; }
    else if (sr.top - gap - ch >= edge + 40) { x = clampX(sr.left + (sr.right - sr.left) / 2 - cw / 2); y = sr.top - gap - ch; }
    else if (sr.right + gap + cw <= W - edge) { x = sr.right + gap; y = clampY(sr.top); }
    else { x = Math.max(edge, sr.left - gap - cw); y = clampY(sr.top); }
    card.style.left = Math.round(x) + 'px'; card.style.top = Math.round(y) + 'px';
  }

  function start(opts) {
    if (T) stop(true, true);
    unhint();
    const o = Object.assign({from: 'settings'}, opts || {});
    const at = Math.max(0, Math.min(STEPS.length - 1, Number(o.at) || 0));
    T = {at, opts: o, back: hooks.current ? hooks.current() : null, el: mount(), hear: null};
    T.resize = () => place(); if (root.addEventListener) root.addEventListener('resize', T.resize);
    cover(true);
    go(at);
    // 读出来能不能听讲话以后，正停在跟它有关的那几步就重画一遍
    const me = T;
    Promise.resolve().then(hearing).then(x => { if (T !== me) return; T.hear = x || {prog: false, ears: []}; if (['say', 'team', 'aitalk'].includes(STEPS[T.at].id)) draw(); }).catch(() => {});
    return true;
  }
  // quietHint：当成跳过收起，但不弹「以后去哪看」那条（标题栏提示条上点了回引导时，用户是去接着接 AI，不是不想看）
  function stop(skipped, quiet, quietHint) {
    if (!T) return;
    const t = T; T = null;
    if (t.resize && root.removeEventListener) root.removeEventListener('resize', t.resize);
    t.el.box.remove();
    cover(false);
    if (quiet) return;
    if (!skipped) markSeen(); else remember(t.at);
    if (t.back && hooks.page) { try { hooks.page(t.back); } catch (e) { /* 回不去就留在这一页 */ } }
    if (t.opts.done) t.opts.done(skipped ? 'skipped' : 'seen');
    // 跳过的当下：说以后在哪能再看，「接着看」从跳过的那一步接着放（从引导里开的，由引导自己收起再放：opts.resume）
    if (skipped && !quietHint) {
      const at = t.at, o = t.opts;
      hint(HINT.tour, {label: HINT.tourResume, run: () => { if (o.resume) o.resume(at); else start(Object.assign({}, o, {at})); }});
    }
    if (hooks.changed) { try { hooks.changed(); } catch (e) { /* 首页那一行画不了不碍事 */ } }
  }

  root.CreatorTour = {start, stop, attach: h0 => { hooks = Object.assign({}, hooks, h0 || {}); },
    running: () => !!T, from: () => T ? T.opts.from : null, step: () => T ? STEPS[T.at].id : null, installsChanged: () => {}, place, STEPS, SAMPLES, NO_EARS, SENT, hearing,
    seen, lastAt, hint, unhint, HINT, _test: {hintMs: ms => { HINT_MS = ms; }}};
  if (typeof module !== 'undefined' && module.exports) module.exports = root.CreatorTour;
})(typeof window !== 'undefined' ? window : globalThis);
