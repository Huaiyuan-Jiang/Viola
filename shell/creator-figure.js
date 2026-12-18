/* 工位大头照版 AI 状态格。可以整块替换 shell 的 agent-card.js（这个文件自带画法，不用再加载 xiaoren.js）。
   由构建脚本生成，别手改。
   约定：只收 name、state 两个字符串，不读文件、不发请求、不推算状态；state 原文只用 textContent 写进格子。
   头像包由页面在加载本文件之前给出（页面自己从本机配置读，组件不读文件）：
     window.CREATOR_FIGURE_PACK = { base: '头像包文件夹的地址，不带结尾斜杠', manifest: 头像包里 manifest.json 的内容 };
   没给头像包时只写名字和状态文字，不画头像（页面应改加载旧的 agent-card.js + xiaoren.js）。
   页面用 CSS 变量告诉它怎么画，不加新的输入：
     --xr-size  边长，像素，默认 28；44 以下按消息旁的小头像画（只认人，等你的那位带角标）。
     --xr-still 写 1 就完全不动。
   动不动：默认动，不看系统的「少动画」；html 有 xr-freeze 类时全部停住；看不见的格子暂停。
   身份：页面设 window.XR_SEATS = 项目全部席位名（按顺序）。manifest.assign 里点名的席位用指定角色；其余席位按顺序轮着用 manifest.rotate 里的角色（没写 rotate 就都用 assign["*"]）；
   没点名的几位按席位顺序轮流取 manifest.palette 里的颜色，点名的那位不上色。 */
(function () {
  'use strict';
  /* 工位大头照：状态表、小泡图标、画一个头像的 av()、核心状态码翻成状态的 fromCode()。
   网页和头像包的参考实现都由同一份源码拼出来。
   只动 transform 和 opacity；SVG 小泡里的动画逐格跳；同一个元素上不叠两个 transform 动画（会掉出显卡合成）。 */
var FIG = (function () {
  // k, 名字, 类, 用哪张图, 身体动作, 小泡, 打字, 屏幕光, 眨眼
  var S = [
    ['read', '读文件', 'work', 'work', 'breathe', 'doc', 1, 1, 1],
    ['write', '写文件', 'work', 'work', 'breathe', 'pen', 1, 1, 1],
    ['cmd', '跑命令', 'work', 'work', 'breathe', 'term', 1, 1, 1],
    ['say', '在说话', 'work', 'work', 'breathe', 'say', 1, 1, 1],
    ['look', '看画面', 'work', 'work', 'breathe', 'film', 0, 1, 1],
    ['listen', '听声音', 'work', 'work', 'sway', 'note', 0, 0, 1],
    ['render', '等命令跑完', 'work', 'work', 'breathe', 'prog', 0, 1, 1],
    ['check', '交了在查', 'work', 'peer', 'breathe', 'mag', 0, 0, 0],
    ['redo', '被打回重做', 'work', 'work', 'shake-type', 'redo', 1, 1, 1],
    ['quiet', '很久没动静', 'slack', 'slack', 'sway', 'fish', 0, 0, 0],
    ['you', '等你', 'you', 'you', 'hop', 'ask', 0, 0, 0],
    ['peer', '等同伴', 'peer', 'peer', 'breathe', 'hour', 0, 0, 0],
    ['done', '做完', 'done', 'done', 'bounce', 'ok', 0, 0, 0],
    ['unfin', '没做完', 'stuck', 'err', 'slump', 'half', 0, 0, 0],
    ['quota', '额度用完', 'stuck', 'err', 'drain', 'batt', 0, 0, 0],
    ['blocked', '被拦', 'stuck', 'err', 'lean', 'stop', 0, 0, 0],
    ['broken', '断了', 'stuck', 'errgray', 'ghost', 'plug', 0, 0, 0],
    ['none', '闲着', 'none', 'idle', 'breathe', '', 0, 0, 0]
  ];
  var GN = { work: '在干活', you: '等你', peer: '等同伴', stuck: '卡住了', done: '做完', none: '闲着', slack: '摸鱼' };
  var BY = {};
  S.forEach(function (a) { BY[a[0]] = { k: a[0], n: a[1], c: a[2], img: a[3], mv: a[4], bub: a[5], type: a[6], screen: a[7], blink: a[8] }; });
  var ICON = {
    doc: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8.5 8h7M8.5 12h7M8.5 16h4"/><rect class="f scan" x="7" y="6.4" width="10" height="3.2" rx="1" opacity=".28"/>',
    pen: '<path class="grow" d="M4 18h15"/><path class="pen" d="M12 14.5l6-6 2.2 2.2-6 6H12z"/>',
    term: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M7 10l3 2-3 2"/><path class="cur" d="M12.5 15h4"/>',
    say: '<path d="M4 6.5h16v9H11l-4 3.5v-3.5H4z"/><circle class="f d1" cx="8.5" cy="11" r="1.2"/><circle class="f d2" cx="12" cy="11" r="1.2"/><circle class="f d3" cx="15.5" cy="11" r="1.2"/>',
    film: '<rect x="3.5" y="6" width="17" height="12" rx="2"/><path class="f" d="M10 9.2l5 2.8-5 2.8z"/>',
    note: '<g class="bob"><circle class="f" cx="8" cy="17" r="2.6"/><circle class="f" cx="16" cy="15" r="2.6"/><path d="M10.4 17V6.5l8-2V15"/></g>',
    prog: '<rect x="3" y="9.5" width="18" height="6" rx="3"/><rect class="f bar" x="4.6" y="11.1" width="14.8" height="2.8" rx="1.4"/>',
    mag: '<g class="wig"><circle cx="10.5" cy="10.5" r="5.5"/><path d="M14.6 14.6L19.5 19.5"/></g>',
    redo: '<g class="spin"><path d="M18.5 12a6.5 6.5 0 1 1-2.2-4.9"/><path d="M17 3.8v3.7h-3.7"/></g>',
    fish: '<g class="swim"><path d="M3.5 12c3-4.5 9-5 12.5 0-3.5 5-9.5 4.5-12.5 0z"/><path d="M16 12l4.5-3.5v7z"/><circle class="f" cx="7.5" cy="11.3" r="1.1"/></g>',
    ask: '<g class="pulse"><path d="M9 9.2a3.1 3.1 0 1 1 4.4 2.8c-.9.4-1.4 1-1.4 1.9v.6"/><circle class="f" cx="12" cy="18" r="1.3"/></g>',
    hour: '<g class="flip"><path d="M7 4h10M7 20h10"/><path d="M8 4c0 4.5 8 4 8 8s-8 3.5-8 8M16 4c0 4.5-8 4-8 8s8 3.5 8 8"/></g>',
    ok: '<path class="pop" d="M5 12.5l4.5 4.5L19 7.5"/>',
    half: '<circle cx="12" cy="12" r="8"/><path class="f" d="M12 4a8 8 0 0 1 0 16z"/>',
    batt: '<rect x="3" y="8" width="16" height="8" rx="2"/><path d="M21.2 11v2"/><rect class="f low" x="4.8" y="9.8" width="2.4" height="4.4" rx=".8"/>',
    stop: '<circle cx="12" cy="12" r="8"/><path d="M7.5 12h9" stroke-width="3"/>',
    plug: '<path d="M6 13h5v-3H6a2 2 0 0 0 0 3z"/><path d="M11 10.5H13M11 12.5h2"/><path d="M15 9.5l4 4M19 9.5l-4 4"/>'
  };

  /* 核心状态码翻成上面的状态。认不出的动作码当 tool（跑命令）画；空字符串是还没有状态。 */
  var ACT = { read: 'read', write: 'write', look: 'look', run: 'cmd', tool: 'cmd', say: 'say', quiet: 'quiet', '': 'cmd' };
  var END = { done: 'done', unfinished: 'unfin', quota: 'quota', blocked: 'blocked', broken: 'broken' };
  function fromCode(token) {
    var t = String(token == null ? '' : token).trim();
    if (!t) return 'none';
    var i = t.indexOf(':'), code = i < 0 ? t : t.slice(0, i), sub = i < 0 ? '' : t.slice(i + 1).trim();
    if (code === 'working' || code === 'starting') return ACT.hasOwnProperty(sub) ? ACT[sub] : 'cmd';
    if (code === 'waiting') return sub === 'owner' ? 'you' : sub === 'peer' ? 'peer' : 'render';
    if (code === 'checking') return 'check';
    if (code === 'fixing') return 'redo';
    if (code === 'ended') return END[sub] || 'done';
    return 'none';
  }

  var n = 0;
  function esc(s) { return String(s).replace(/[&<>"']/g, function (c) { return '&#' + c.charCodeAt(0) + ';'; }); }
  /* 画一个头像，返回 HTML。
     k 状态，px 边长。o.ch 角色；o.have 这个角色有哪些图；o.url(ch, img, sz) 给了就用图片地址，不给就用 im-xxx 类（网页里图是内嵌的）；
     o.tile 底色，o.seatc 32 像素时的身份色圈，o.still 静止，o.badge 32 像素的等你角标，o.nobub 不画小泡，o.img 指定用哪张图，o.label 读屏用的称呼。 */
  function av(k, px, o) {
    o = o || {};
    var st = BY[k] || BY.none, ch = o.ch || 'g', have = o.have || [];
    var has = function (x) { return have.indexOf(x) >= 0; };
    var sz = px >= 160 ? 'x' : (px >= 80 ? 'b' : (px >= 44 ? 'm' : 's'));
    var img = o.img || (has(st.img) ? st.img : 'work');
    var d = ((n++ * 0.73) % 3.1).toFixed(2);
    var small = sz === 's';
    var cls = ['av', 'ch-' + ch, 'sz-' + sz, 'st-' + st.k, 'c-' + st.c, 'mv-' + st.mv, o.still ? 'still' : 'anim'];
    var type = st.type && has('work2') && img === 'work', blink = st.blink && has('blink') && img === 'work';
    if (type) cls.push('type');
    if (blink) cls.push('blink');
    if (st.screen) cls.push('screen');
    if (st.k === 'quiet' && img === 'work') cls.push('dim');
    var L = function (extra, im) {
      return o.url ? '<i class="L' + extra + '" style="background-image:url(&quot;' + esc(o.url(ch, im, sz)) + '&quot;)"></i>'
                   : '<i class="L' + extra + ' im-' + im + '"></i>';
    };
    var h = '<span class="' + cls.join(' ') + '" style="--px:' + px + 'px;--d:' + d + 's' + (o.tile ? ';--seat:' + o.tile : '') + '" role="img" aria-label="' + esc((o.label ? o.label + '：' : '') + st.n) + '">';
    h += '<span class="fig"><span class="tap"><span class="body">' + L('', img);
    if (type) h += L(' L1', 'work2');
    if (blink) h += L(' L2', 'blink');
    if (st.screen) h += '<i class="glow"></i>';
    h += '</span>';
    if (type) h += '<i class="kb k1"></i><i class="kb k2"></i>';
    h += '</span></span>';
    if (!small) h += '<span class="ring" style="--rw:' + (sz === 'm' ? 2 : 3) + 'px"></span>';
    if (!small && st.bub && !o.nobub) h += '<span class="bub"><svg viewBox="0 0 24 24">' + ICON[st.bub] + '</svg></span>';
    if (small && o.seatc) h += '<span class="seatring" style="--seat2:' + o.seatc + '"></span>';
    if (small && o.badge) h += '<span class="badge">?</span>';
    return h + '</span>';
  }
  return { S: S, BY: BY, GN: GN, ICON: ICON, av: av, fromCode: fromCode };
})();

  var CSS = "/* 工位大头照的头像样式。网页和头像包的参考实现共用这一份。\n   不跟系统「少动画」走；页面给 html 加 xr-freeze（软件）或 calm（网页）类时全部停住。 */\n.av{--c-work:#2f5bd3;--c-you:#e2782f;--c-peer:#7b7f99;--c-stuck:#d14848;--c-done:#2a9a5f;--tile:#e9ecf4}\n/* ------------ 头像本体 ------------ */\n.av{position:relative;display:inline-block;width:var(--px);height:var(--px);flex:none;vertical-align:middle}\n.av .fig{position:absolute;inset:0;border-radius:30%;overflow:hidden;background:var(--seat,var(--tile))}\n.av .body,.av .tap{position:absolute;inset:0;transform-origin:50% 100%}\n/* 敲键盘的小记号：手边一闪一闪的两道短线，和换手同一个节拍 */\n.av .kb{position:absolute;width:13%;height:13%;opacity:0;pointer-events:none;\n  background:linear-gradient(135deg,transparent 42%,#fff 42%,#fff 58%,transparent 58%) 0 0/50% 50% no-repeat,linear-gradient(90deg,transparent 40%,#fff 40%,#fff 60%,transparent 60%) 100% 0/50% 60% no-repeat;filter:drop-shadow(0 0 1px rgba(30,50,120,.6))}\n.sz-m .kb{display:none}\n.av .k1{left:20%;top:79%} .av .k2{left:51%;top:80%;transform:scaleX(-1)}\n.av .L{position:absolute;inset:0;background-size:cover;background-position:center}\n.av .L1,.av .L2{opacity:0}\n.av .glow{position:absolute;inset:0;pointer-events:none;opacity:0;\n  background:radial-gradient(ellipse 34% 26% at 46% 60%,rgba(160,215,255,.7),rgba(160,215,255,0));mix-blend-mode:screen}\n/* 屏幕光：电脑屏幕朝着她，光打在脸上一闪一闪 */\n/* 状态色圈：只在 48 以上画，2 像素 */\n.av .ring{position:absolute;inset:0;border-radius:30%;box-shadow:inset 0 0 0 var(--rw,2px) var(--cc);opacity:.9;pointer-events:none}\n.c-work{--cc:var(--c-work)} .c-you{--cc:var(--c-you)} .c-peer{--cc:var(--c-peer)} .c-stuck{--cc:var(--c-stuck)} .c-done{--cc:var(--c-done)} .c-none{--cc:transparent}\n/* 右上的小泡：在干什么活 */\n.av .bub{position:absolute;right:-9%;top:-9%;width:min(40%,58px);height:min(40%,58px);border-radius:50%;background:#fff;color:var(--cc);\n  box-shadow:0 1px 3px rgba(20,30,60,.18),0 0 0 1px rgba(20,30,60,.06);display:grid;place-items:center}\n.av .bub svg{width:72%;height:72%;fill:none;stroke:currentColor;stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round;overflow:visible}\n.av .bub svg .f{fill:currentColor;stroke:none}\n.av .bub svg *{transform-box:fill-box}\n/* 消息旁 32 的角标：只给等你 */\n.av .seatring{position:absolute;inset:0;border-radius:30%;box-shadow:inset 0 0 0 2px var(--seat2);pointer-events:none}\n.av .badge{position:absolute;right:-4px;bottom:-4px;width:15px;height:15px;border-radius:50%;background:var(--c-you);color:#fff;\n  font:700 11px/15px system-ui,sans-serif;text-align:center;box-shadow:0 0 0 2px var(--card,#fff)}\n\n/* ------------ 动作：只动 transform 和 opacity ------------ */\n.anim .body{animation:breathe 3.6s ease-in-out infinite var(--d)}\n@keyframes breathe{0%,100%{transform:translateY(0) scale(1)}50%{transform:translateY(-1.2%) scale(1.012)}}\n/* 打字：两帧来回跳，节奏不均，像真的在敲 */\n.anim.type .L1{animation:type 1.5s steps(1,end) infinite var(--d)}\n.anim.type .k1{animation:type 1.5s steps(1,end) infinite var(--d)}\n.anim.type .k2{animation:type2 1.5s steps(1,end) infinite var(--d)}\n@keyframes type2{0%{opacity:1}8%{opacity:0}16%{opacity:1}24%{opacity:0}31%{opacity:1}46%{opacity:0}53%{opacity:1}61%{opacity:0}68%{opacity:0}100%{opacity:0}}\n/* 每敲一下整个人往下压一下，放在单独一层，和呼吸不叠在同一个元素上 */\n.anim.type .tap{animation:tapb 1.5s steps(1,end) infinite var(--d)}\n@keyframes tapb{0%{transform:translateY(0)}8%{transform:translateY(.8%)}16%{transform:translateY(0)}24%{transform:translateY(.8%)}31%{transform:translateY(0)}46%{transform:translateY(.8%)}53%{transform:translateY(0)}61%{transform:translateY(.8%)}68%{transform:translateY(0)}}\n@keyframes type{0%{opacity:0}8%{opacity:1}16%{opacity:0}24%{opacity:1}31%{opacity:0}46%{opacity:1}53%{opacity:0}61%{opacity:1}68%{opacity:0}100%{opacity:0}}\n.anim.blink .L2{animation:blink 5.2s steps(1,end) infinite var(--d)}\n@keyframes blink{0%{opacity:0}93%{opacity:1}96%{opacity:0}100%{opacity:0}}\n.anim.screen .glow{animation:glow 2.4s steps(1,end) infinite var(--d)}\n@keyframes glow{0%{opacity:.25}20%{opacity:.45}35%{opacity:.3}60%{opacity:.5}80%{opacity:.35}100%{opacity:.25}}\n.mv-hop.anim .body{animation:hop 4.2s ease-out infinite var(--d)}\n@keyframes hop{0%,78%,100%{transform:translateY(0)}84%{transform:translateY(-7%)}90%{transform:translateY(0)}94%{transform:translateY(-2.5%)}97%{transform:translateY(0)}}\n.mv-sway.anim .body{animation:sway 4.8s ease-in-out infinite var(--d)}\n@keyframes sway{0%,100%{transform:rotate(-1.6deg)}50%{transform:rotate(1.6deg)}}\n.mv-bounce.anim .body{animation:bounce .9s ease-out 1 var(--d) both}\n@keyframes bounce{0%{transform:translateY(0)}30%{transform:translateY(-9%)}55%{transform:translateY(0)}75%{transform:translateY(-3%)}100%{transform:translateY(0)}}\n.mv-shake.anim .body{animation:shake .5s ease-in-out 1 var(--d) both}\n@keyframes shake{0%,100%{transform:translateX(0)}20%{transform:translateX(-4%)}40%{transform:translateX(4%)}60%{transform:translateX(-2.5%)}80%{transform:translateX(2%)}}\n/* 同一个元素上两个 transform 动画会掉出显卡合成，所以抖放在外框、呼吸留在身体 */\n.mv-shake-type.anim .fig{animation:shake .5s ease-in-out 1 var(--d)}\n.mv-slump .body{transform:translateY(3%) scale(.97)}\n.mv-lean .body{transform:rotate(-5deg) translateX(-2%)}\n.mv-lean.anim .body{animation:lean .6s ease-out 1 var(--d) both}\n@keyframes lean{0%{transform:none}35%{transform:translateX(3%)}100%{transform:rotate(-5deg) translateX(-2%)}}\n.mv-drain .body{opacity:.72}\n.mv-drain.anim .body{animation:drain 1.4s ease-in 1 var(--d) both}\n@keyframes drain{0%{opacity:1;transform:none}100%{opacity:.72;transform:translateY(3%) scale(.97)}}\n.mv-ghost .body{opacity:.75}\n.dim .body{opacity:.82}\n\n/* 小泡里的小动画：SVG 里的动画走主线程，所以一律逐格跳，不做连续补间 */\n.anim .bub .scan{animation:scan 1.8s steps(1,end) infinite var(--d)}\n@keyframes scan{0%{transform:translateY(0)}33%{transform:translateY(4px)}66%{transform:translateY(8px)}}\n.anim .bub .grow{transform-origin:0 50%;animation:grow 2s steps(1,end) infinite var(--d)}\n@keyframes grow{0%{transform:scaleX(.15)}25%{transform:scaleX(.4)}50%{transform:scaleX(.65)}75%{transform:scaleX(1)}}\n.anim .bub .pen{animation:pen 2s steps(1,end) infinite var(--d)}\n@keyframes pen{0%{transform:translateX(-7px)}25%{transform:translateX(-4px)}50%{transform:translateX(-1px)}75%{transform:translateX(2px)}}\n.anim .bub .cur{animation:cur 1s steps(1,end) infinite var(--d)}\n@keyframes cur{0%{opacity:1}50%{opacity:0}}\n.anim .bub .bob{animation:bob 1.2s steps(1,end) infinite var(--d)}\n@keyframes bob{0%{transform:translateY(0)}50%{transform:translateY(-2px)}}\n.anim .bub .bar{transform-origin:0 50%;animation:bar 3.2s steps(1,end) infinite var(--d)}\n@keyframes bar{0%{transform:scaleX(.1)}20%{transform:scaleX(.3)}40%{transform:scaleX(.5)}60%{transform:scaleX(.7)}80%{transform:scaleX(1)}}\n.anim .bub .wig{animation:wig 1.6s steps(1,end) infinite var(--d)}\n@keyframes wig{0%{transform:translate(0,0)}50%{transform:translate(-2px,1px)}}\n.anim .bub .spin{transform-origin:50% 50%;animation:spin 1.6s steps(4,end) infinite var(--d)}\n@keyframes spin{to{transform:rotate(-360deg)}}\n.anim .bub .d1,.anim .bub .d2,.anim .bub .d3{animation:dot 1.8s steps(1,end) infinite var(--d)}\n.anim .bub .d2{animation-delay:calc(var(--d) + .6s)} .anim .bub .d3{animation-delay:calc(var(--d) + 1.2s)}\n@keyframes dot{0%{opacity:1}33%{opacity:.25}}\n.anim .bub .pulse{transform-origin:50% 50%;animation:pulse 4.2s steps(1,end) infinite var(--d)}\n@keyframes pulse{0%{transform:scale(1)}84%{transform:scale(1.25)}92%{transform:scale(1)}}\n.anim .bub .flip{transform-origin:50% 50%;animation:flip 2.4s steps(1,end) infinite var(--d)}\n@keyframes flip{0%{transform:rotate(0)}50%{transform:rotate(180deg)}}\n.anim .bub .low{animation:cur 1.2s steps(1,end) infinite var(--d)}\n.anim .bub .pop{transform-origin:50% 50%;animation:pop .5s ease-out 1 .3s both}\n@keyframes pop{0%{transform:scale(0)}70%{transform:scale(1.2)}100%{transform:scale(1)}}\n\n/* 看不见、或要求少动画：停住 */\n.off *,.still *{animation-play-state:paused!important}\n.still .body,.still .tap,.still .L1,.still .L2,.still .kb{animation:none!important}\n.off .pop,.off.mv-shake-type .fig,.off.mv-bounce .body,.off.mv-shake .body,.off.mv-lean .body,.off.mv-drain .body{animation-play-state:running!important}\n/* 这页用来展示动画，不跟系统的少动画设置走，改用页面右上的开关 */\n.calm .av *,html.xr-freeze .av *{animation:none!important}\n.mo{position:fixed;top:14px;right:14px;z-index:9;font:inherit;font-size:13px;padding:6px 14px;border-radius:999px;border:1px solid var(--line);background:rgba(255,255,255,.92);color:var(--ink);cursor:pointer;box-shadow:0 2px 8px rgba(28,39,71,.08)}\n\n.c-slack{--cc:#d6961a}\n.anim .bub .swim{animation:swim 1.4s steps(1,end) infinite var(--d)}\n@keyframes swim{0%{transform:translateX(-1.5px) rotate(-6deg)}50%{transform:translateX(1.5px) rotate(6deg)}}\n";
  var AGENT_CSS = 'creator-agent-card .agent-figure{display:inline-block;line-height:0;vertical-align:middle}';

  function pack() { var p = window.CREATOR_FIGURE_PACK; return p && p.manifest && p.manifest.characters ? p : null; }
  var warned = false;
  function injectCss() {
    if (document.getElementById('creator-figure-css')) return;
    var s = document.createElement('style'); s.id = 'creator-figure-css'; s.textContent = CSS + '\n' + AGENT_CSS;
    (document.head || document.documentElement).appendChild(s);
  }
  var order = [];
  function seats() {
    if (Array.isArray(window.XR_SEATS)) return window.XR_SEATS;
    return order;
  }
  /* 这位用哪个角色、什么颜色。返回 {ch, tile, seatc} */
  function look(name, P) {
    var m = P.manifest, assign = m.assign || {}, pal = m.palette || [];
    if (!Array.isArray(window.XR_SEATS) && order.indexOf(name) < 0) order.push(name);
    var named = assign.hasOwnProperty(name), ch = named ? assign[name] : assign['*'];
    var others = seats().filter(function (s) { return !assign.hasOwnProperty(s); });
    var i = Math.max(0, others.indexOf(name));
    // 没点名的席位轮着用 manifest.rotate 里的角色：按在名单里的位置取，同一位每次同一张脸，后加的人排在后面不让已有的换脸
    var rot = Array.isArray(m.rotate) ? m.rotate.filter(function (c) { return m.characters[c]; }) : [];
    if (!named && rot.length) ch = rot[i % rot.length];
    if (!m.characters[ch]) ch = Object.keys(m.characters)[0];
    if (named || !pal.length) return { ch: ch, tile: '', seatc: '' };
    var c = pal[i % pal.length];
    return { ch: ch, tile: c.tile, seatc: c.ring };
  }
  function urlFor(P, ch, img, sz) { return P.base + '/' + ch + '/' + img + '_' + (sz === 'x' ? 'b' : sz) + '.webp'; }

  var io = typeof IntersectionObserver === 'function' ? new IntersectionObserver(function (es) {
    es.forEach(function (e) { e.target.classList.toggle('off', !e.isIntersecting); });
  }, { rootMargin: '80px' }) : null;

  class CreatorAgentCard extends HTMLElement {
    static get observedAttributes() { return ['name', 'state']; }
    connectedCallback() { this.draw(); }
    disconnectedCallback() { if (io && this._fig) [].forEach.call(this._fig.querySelectorAll('.av'), function (a) { io.unobserve(a); }); }
    attributeChangedCallback() { if (this.isConnected) this.draw(); }
    draw() {
      var name = this.getAttribute('name') || '', line = this.getAttribute('state') || '';
      var P = pack(), key = 'text', k = FIG.fromCode(line), size = 28, still = false, lk = null;
      if (P) {
        injectCss();
        var cs = getComputedStyle(this);
        size = Math.max(16, Math.min(240, parseFloat(cs.getPropertyValue('--xr-size')) || 28));
        still = cs.getPropertyValue('--xr-still').trim() === '1';
        lk = look(name, P);
        key = [name, k, size, still, lk.ch, lk.tile].join('|');
      } else if (!warned) { warned = true; if (window.console) console.warn('creator-figure：没有 CREATOR_FIGURE_PACK，只写文字'); }
      if (this._key === key && this._st && this._nm) { this._st.textContent = line; return; }
      this._key = key;
      this.className = 'agent';
      this.replaceChildren();
      var row = document.createElement('div'); row.className = 'r1';
      this._nm = document.createElement('b'); this._nm.className = 'agent-name'; this._nm.textContent = name;
      this._st = document.createElement('div'); this._st.className = 'r2 agent-state'; this._st.textContent = line;
      this._fig = null;
      if (P) {
        var fig = document.createElement('span'); fig.className = 'agent-figure';
        var ch = lk.ch;
        // 这段 HTML 由 FIG.av 拼，里面只有固定的图形；名字只进 aria-label，图片地址只进 style，都已转义
        fig.innerHTML = FIG.av(k, size, {
          ch: ch, have: P.manifest.characters[ch].poses || [], url: function (c, img, sz) { return urlFor(P, c, img, sz); },
          tile: lk.tile, seatc: lk.seatc, still: still, badge: size < 44 && k === 'you' && !still, label: name
        });
        row.append(fig); this._fig = fig;
        if (io) [].forEach.call(fig.querySelectorAll('.av'), function (a) { io.observe(a); });
      }
      row.append(this._nm);
      this.append(row, this._st);
    }
  }
  if (!customElements.get('creator-agent-card')) customElements.define('creator-agent-card', CreatorAgentCard);
  window.CreatorFigure = { FIG: FIG, look: look, urlFor: urlFor };
})();
