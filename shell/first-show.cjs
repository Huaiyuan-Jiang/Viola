// 窗口的页面画好第一帧以前不许露出来：没画好就叫出来，用户看到的是一整块底色，没有字也没有按钮，像是坏了。
// 所有「把窗口拿到前面」（再双击一次、托盘、点通知、成员叫出浏览器）都走 raise：没画好时只记下要显示，叫到前面的是「正在打开」的小卡片（loading.cjs，主窗口才有），画好了窗口自己出来。
// 一直画不出来时不能什么反应都没有：过了 late 就用系统自己的提示框问用户（ask，不靠页面，页面卡死也弹得出来）；问的时候页面画好了，提示框自己收掉、窗口照常出来。
// 露出来以后画面又没了（页面进程、显卡进程半路退了，lose）：先只重画页面（redraw），后台的活不停；画不回来就问要不要再恢复一次，还不行才问要不要整个重开。
// 画好没有看两样：Electron 的 ready-to-show（页面只画了底色它也来，filled 时再等到画面上有字）；没等到时再问页面自己有没有画过东西（有的电脑上窗口好好的，那个事件却没来）。
'use strict';
const POLL_MS = 3000, LOST_MS = 8000, GPU_MS = 15000, SOON_MS = 100;
const EARLY_MS = 15000;   // 过了这么久还没画好，显卡进程又不在（noGpu）：它不会自己画出来了，不等满 late，马上问
const STEADY_MS = 60000;   // 画面回来以后稳住这么久，才算过去了：一画好就崩的页面不会一轮一轮自己重画下去
// 页面自己答：还在一帧一帧地画，而且画面上有字。量过：窗口藏着的时候也答得出来，页面卡死时不回话，只有底色的空页答 false
const TEXT = '!!document.body&&document.body.innerText.trim().length>0';
const DRAWN = `new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(${TEXT}))))`;
const FILLED = `new Promise(ok=>{const go=()=>ok(${TEXT});requestAnimationFrame(()=>requestAnimationFrame(go));setTimeout(go,300);})`;   // ready-to-show 已经来过，只等字出来
const AGAIN = `document.hidden?${TEXT}:${DRAWN}`;   // 露出来过的窗口最小化、被盖住时页面不画，只看它还在不在、有没有字
// 提示框有三种，每种的按钮照这个次序；按 Esc、点右上角关掉的（给别的数）都当 wait：late 一直没打开好；lost 露出来以后画面没了，只重画页面；dead 重画了还是没有，只能整个重开
const BUTTONS = {late: ['wait', 'restart', 'quit'], lost: ['redraw', 'quit'], dead: ['restart', 'quit']};

// win 可以先不给，建好了再 attach：从软件一起来就开始算时间，建窗口以前卡住了也问得到用户。
// quiet：自查时窗口一律不露出来，也不问。auto：画好了自己显示（主窗口、AI 之间的对话）；不给就等有人叫。card：{front(), away(), back(), close()}，没画好时顶着的小卡片，提示框弹着时收起来。
// ask(signal, kind)：弹提示框，kind 是 BUTTONS 里那三种，，回 {response}；不给的话，过了 late 照旧显示。page()：用户眼前是哪一页（剪辑页盖在首页上面时是剪辑页），不给就是窗口自己那一页。filled：主窗口等到有字才露出来。redraw(auto)：重画页面，auto 是自己重画的，不是用户点的。restart(kind)：整个重开。isClosing：正在退出就别再问。
function firstShow(win, {quiet = false, auto = false, late = 60000, again = late, ask = null, redraw = null, card = null, page = null, noGpu = null, filled = false, restart = () => {}, quit = () => {}, isClosing = () => false, log = console.error} = {}) {
  let painted = false, lost = false, isLate = false, wanted = auto ? 'show' : null, box = null, reopen = false, busy = false, tried = false, asked = false, timer = null, poll = null, calm = null, early = null, done;
  const ready = new Promise(ok => { done = ok; });
  const gone = () => !!win && win.isDestroyed();
  const off = () => quiet || gone() || isClosing();
  function reveal(how) {
    if (quiet || !win || gone()) return;
    if (how === 'inactive') { win.showInactive(); return; }
    if (win.isMinimized()) win.restore();
    win.show(); if (how === 'front') win.focus();
  }
  const seen = () => page && page() || win.webContents;
  function stop() { clearTimeout(timer); clearInterval(poll); clearTimeout(calm); clearInterval(early); timer = poll = calm = early = null; }
  function dropCard() { if (card) { card.close(); card = null; } }
  function watch() { if (!poll) { poll = setInterval(look, POLL_MS); if (poll.unref) poll.unref(); } }
  function paint() {
    if (painted) return;
    painted = true; lost = false; stop();
    if (tried || asked) { calm = setTimeout(() => { tried = asked = false; }, STEADY_MS); if (calm.unref) calm.unref(); }
    if (box) box.abort();
    if (wanted && !isClosing()) reveal(wanted);
    wanted = null; dropCard();   // 窗口先出来，小卡片再收，中间不空
    done();
  }
  function look(how = lost ? AGAIN : DRAWN) {
    if (painted || !win || gone()) return Promise.resolve(false);
    let t;
    const reply = Promise.resolve().then(() => seen().executeJavaScript(how)).catch(() => false);   // 页面卡死时一直不回话
    return Promise.race([reply, new Promise(ok => { t = setTimeout(() => ok(false), 1500); })]).then(yes => { clearTimeout(t); if (yes === true && !gone()) { paint(); return true; } return false; });
  }
  async function arrive() {   // ready-to-show 来了
    if (!filled) return paint();
    for (const end = Date.now() + 10000; !painted && !gone() && Date.now() < end;) { if (await look(FILLED)) return; await new Promise(ok => setTimeout(ok, SOON_MS)); }
    if (!painted && !gone()) watch();
  }
  async function tooLong(asap) {   // asap：提示框刚收掉要重新弹，不先问页面（页面卡死时要等 1.5 秒，屏幕上什么都没有）
    if (painted || busy || off()) return;
    busy = true; isLate = true; clearTimeout(timer); clearInterval(early);
    const kind = !lost ? 'late' : asked ? 'dead' : 'lost'; let answer = null;
    try {
      if (asap !== true && await look() || painted || off()) return;
      if (!ask) { if (wanted) reveal(wanted); wanted = null; return; }   // 已经露出来了，画好时不再显示一遍（用户可能已经关掉）
      watch();
      if (lost && !wanted && !win.isVisible()) return;   // 窗口收在托盘里，用户没在看：等他叫出来再问（raise 会记下 wanted）
      box = new AbortController(); const reply = ask(box.signal, kind); if (card) card.away(); answer = await reply;
    } catch (e) { log('没画好时的提示框没弹出来：', e); }
    finally { box = null; busy = false; }
    if (!ask || painted || off() || !answer && lost) return;
    if (reopen) { reopen = false; return tooLong(true); }
    const pick = answer && BUTTONS[kind][answer.response] || 'wait';
    if (pick === 'quit') { stop(); dropCard(); return quit(); }
    if (card) card.back();   // 接着等、重新打开：屏幕上不能空着
    if (pick === 'restart') { stop(); return restart(kind); }
    if (pick === 'redraw') asked = true;
    if (redraw && win && (pick === 'redraw' || kind === 'late' && win.webContents.isCrashed())) redraw(false);
    timer = setTimeout(tooLong, pick === 'redraw' ? LOST_MS : again);
  }
  function raise(how = 'front') {
    if (quiet || gone()) return;
    if (painted) return reveal(how);
    const open = lost && win.isVisible();
    if (isLate && !ask) return reveal(how);
    if (open) reveal(how);   // 已经在屏幕上，画面回来时不再抢一次
    else if (how === 'front' || !wanted) wanted = how;
    if (box) { reopen = true; box.abort(); return; }   // 提示框可能被别的窗口盖住了：收掉再弹一次，就到前面来
    if (how === 'front' && card) card.front();
    if (isLate) tooLong();
  }
  // crashed：是页面进程没了（一定要重画）；不然是显卡进程没了，它多半自己回得来，页面还在，不去动它
  function lose(crashed) {
    if (off() || !win) return;
    if (painted) { painted = false; lost = true; isLate = false; wanted = null; stop(); timer = setTimeout(tooLong, crashed ? LOST_MS : GPU_MS); watch(); }
    if (!crashed || !redraw) return;
    if (!tried) { tried = true; redraw(true); }   // 只自己重画一次
    else if (lost) tooLong();   // 重画了又崩：不再试，马上问用户
  }
  function attach(w) {
    win = w;
    win.on('ready-to-show', arrive);
    win.once('closed', () => { stop(); dropCard(); });
    if (redraw) win.webContents.on('render-process-gone', (_e, d) => { if ((!d || d.reason !== 'clean-exit') && seen() === win.webContents) lose(true); });   // 盖在下面的那一页没了，用户看不见：回到那一页时再重新加载（lite-host.cjs 的 uncover）
  }
  if (win) attach(win);
  if (!quiet) timer = setTimeout(tooLong, late);
  if (!quiet && noGpu) { let n = 0, ms = 0; early = setInterval(() => { ms += POLL_MS; n = noGpu() ? n + 1 : 0; if (ms >= EARLY_MS && n >= 3) tooLong(); }, POLL_MS); if (early.unref) early.unref(); }   // 连着三次都不在才算：刚没了、正在重新起的不算
  return {raise, attach, lose, ready, painted: () => painted, stuck: () => isLate && !painted || !!win && !gone() && win.webContents.isCrashed()};
}

module.exports = {firstShow, BUTTONS};
