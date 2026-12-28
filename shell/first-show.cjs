// 窗口的页面画好第一帧以前不许露出来：没画好就叫出来，用户看到的是一整块底色，没有字也没有按钮，像是坏了。
// 所有「把窗口拿到前面」（再双击一次、托盘、点通知、成员叫出浏览器）都走 raise：没画好时只记下要显示，叫到前面的是「正在打开」的小卡片（loading.cjs，主窗口才有），画好了窗口自己出来。
// 一直画不出来时不能什么反应都没有：过了 late 就用系统自己的提示框问用户（ask，不靠页面，页面卡死也弹得出来）；问的时候页面画好了，提示框自己收掉、窗口照常出来。
// 露出来以后画面又没了（页面进程、显卡进程半路退了，lose）：先只重画页面（redraw），后台的活不停；画不回来就问要不要再恢复一次，还不行才问要不要整个重开。
// 显卡进程没了、Electron 又没发觉（child-process-gone 不来，也不再起一个）时，页面的字早就在了，窗口里却一笔都没画：露出来以前、再双击时、刚露出来那一小段都先问它（gpu）。
// 只有「表上有它、可是已经死了」连着 GONE_MS 才算没了，不露空窗口、弹提示框。表上还没有它、问不到，一律照没问过的走：宁可照常露出来，也不能让本来打得开的打不开。
// 管不到两种：主进程自己卡死（这里的代码一行都不跑）；显卡进程还在，只是停住不画。
// 画好没有看两样：Electron 的 ready-to-show（页面只画了底色它也来，filled 时再等到画面上有字）；没等到时再问页面自己有没有画过东西（有的电脑上窗口好好的，那个事件却没来）。
'use strict';
const POLL_MS = 3000, LOST_MS = 8000, GPU_MS = 15000, SOON_MS = 100;
const EARLY_MS = 15000;   // 过了这么久还没画好，显卡进程又不在（gpu 答 dead 或 none）：它不会自己画出来了，不等满 late，马上问
const GONE_MS = 2000;   // 显卡进程死了，多久没有新的顶上才算没了。量过 291 次自己再起的，最长隔 44 毫秒
const WATCH_MS = 1000, WATCH_N = 20;   // 第一次露出来以后，每秒问一次显卡进程，最多问这么多次（正数着没了的多问两次），以后不再问：用户正做着事时不弹
const STEADY_MS = 60000;   // 画面回来以后稳住这么久，才算过去了：一画好就崩的页面不会一轮一轮自己重画下去
// 页面自己答：还在一帧一帧地画，而且画面上有字。量过：窗口藏着的时候也答得出来，页面卡死时不回话，只有底色的空页答 false
const TEXT = '!!document.body&&document.body.innerText.trim().length>0';
const DRAWN = `new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(()=>ok(${TEXT}))))`;
const FILLED = `new Promise(ok=>{const go=()=>ok(${TEXT});requestAnimationFrame(()=>requestAnimationFrame(go));setTimeout(go,300);})`;   // ready-to-show 已经来过，只等字出来
const AGAIN = `document.hidden?${TEXT}:${DRAWN}`;   // 露出来过的窗口最小化、被盖住时页面不画，只看它还在不在、有没有字
// 提示框有四种，每种的按钮照这个次序；按 Esc、点右上角关掉的（给别的数）都当 wait：late 一直没打开好；lost 露出来以后画面没了，只重画页面；dead 重画了还是没有，只能整个重开；gone 用着用着显卡进程没了，可以等，也可以整个重开
const BUTTONS = {late: ['wait', 'restart', 'quit'], lost: ['redraw', 'quit'], dead: ['restart', 'quit'], gone: ['wait', 'restart', 'quit']};

// win 可以先不给，建好了再 attach：从软件一起来就开始算时间，建窗口以前卡住了也问得到用户。
// quiet：自查时窗口一律不露出来，也不问。auto：画好了自己显示（主窗口、AI 之间的对话）；不给就等有人叫。card：{front(), away(), back(), close()}，没画好时顶着的小卡片，提示框弹着时收起来。
// ask(signal, kind)：弹提示框，kind 是 BUTTONS 里那四种，回 {response}；不给的话，过了 late 照旧显示。page()：用户眼前是哪一页（剪辑页盖在首页上面时是剪辑页），不给就是窗口自己那一页。filled：主窗口等到有字才露出来。redraw(auto)：重画页面，auto 是自己重画的，不是用户点的。gpu()：主窗口的显卡进程怎么样，回 alive、dead（表上有、都死了）、none（表上没有），别的算问不到。restart(kind)：整个重开。isClosing：正在退出就别再问。
function firstShow(win, {quiet = false, auto = false, late = 60000, again = late, ask = null, redraw = null, card = null, page = null, gpu = null, filled = false, restart = () => {}, quit = () => {}, isClosing = () => false, log = console.error} = {}) {
  let painted = false, lost = false, isLate = false, wanted = auto ? 'show' : null, box = null, reopen = false, busy = false, tried = false, asked = false, timer = null, poll = null, calm = null, early = null, guard = null, asking = null, drew = false, bare = false, call = null, done;   // drew：露出来以后见过画面；bare：露出来以后显卡进程没了；call：空窗口露着（也可能被挡着）时用户又叫过它，还在等，画好了要到前面来；后来点了等、把它最小化了，就不算在等了（rest）；asking：叫的时候正在等显卡进程，how 是怎么叫的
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
  function rest() { call = null; if ((lost || bare) && wanted) wanted = 'inactive'; if (asking) asking.how = null; }   // 他去做别的事了：画面回来时不抢到前面。从托盘里叫过的照样露出来，只是不抢焦点；最小化着的不动
  function stop() { clearTimeout(timer); clearInterval(poll); clearTimeout(calm); clearInterval(early); timer = poll = calm = early = null; }
  function dropCard() { if (card) { card.close(); card = null; } }
  function watch() { if (!poll) { poll = setInterval(look, POLL_MS); if (poll.unref) poll.unref(); } }
  function gpuNow() { try { return gpu ? gpu() : ''; } catch { return ''; } }
  async function gpuOk() {   // 死了的等它再起，最多 GONE_MS；平常问一次就过，不等。到了时限正要弹框的、已经弹过框的只问一次：每 3 秒还会再来问
    let now = quiet ? '' : gpuNow();   // 自查时窗口反正不露，不拦
    if (now !== 'dead' || isLate) return now !== 'dead';
    for (let ms = 0; ms < GONE_MS && (now === 'dead' || now === 'none') && !off(); ms += SOON_MS) { await new Promise(ok => setTimeout(ok, SOON_MS)); now = gpuNow(); }
    return now !== 'dead';
  }
  // 算画好了以后才发现显卡进程没了：问要不要整个重开，重开的那一次不靠显卡画。用户见过画面的，可能有事正在做，用 gone 那种（写明正在做的事会停下来）；一露出来就是空的，照「一直没打开好」问
  function broken(how = null) {
    if (!painted || off()) return;
    painted = lost = false; bare = true; if (win.isVisible()) call = how; else wanted = how; stop(); tooLong(true);
  }
  function guardStart() {   // 一共就数这么多下：中间画面又没了、正在等它回来的也算在里面，回来了接着看
    if (guard || drew || !gpu || quiet) return;
    let n = 0, bad = 0;
    guard = setInterval(() => {
      if (off()) return clearInterval(guard);
      const dead = painted && win.isVisible() && gpuNow() === 'dead';   // 收进托盘的不弹，叫出来时 raise 会再问
      if (painted && !dead) drew = true;
      bad = dead ? bad + 1 : 0;
      if (bad * WATCH_MS > GONE_MS) { bad = 0; broken(); }
      if (++n >= WATCH_N && !bad) clearInterval(guard);
    }, WATCH_MS);
    if (guard.unref) guard.unref();
  }
  function paint() {
    if (painted) return;
    if (lost || bare) drew = true;   // 画面丢过又回来了
    painted = true; lost = bare = isLate = false; stop();
    if (tried || asked) { calm = setTimeout(() => { tried = asked = false; }, STEADY_MS); if (calm.unref) calm.unref(); }
    if (box) box.abort();
    const how = wanted || call && win && win.isVisible() && call;   // 叫过以后又收进托盘的，不再冒出来
    if (how && !isClosing() && !(how === 'inactive' && win && win.isMinimized())) reveal(how);   // showInactive 会把最小化的窗口还原
    wanted = call = null; dropCard();   // 窗口先出来，小卡片再收，中间不空
    guardStart();
    done();
  }
  function look(how = lost || bare ? AGAIN : DRAWN) {
    if (painted || !win || gone()) return Promise.resolve(false);
    let t;
    const reply = Promise.resolve().then(() => seen().executeJavaScript(how)).catch(() => false);   // 页面卡死时一直不回话
    return Promise.race([reply, new Promise(ok => { t = setTimeout(() => ok(false), 1500); })]).then(async yes => { clearTimeout(t); if (yes !== true || gone()) return false; if (!await gpuOk()) return 'gone'; if (gone()) return false; paint(); return true; });
  }
  async function arrive() {   // ready-to-show 来了
    if (!filled) return paint();
    for (const end = Date.now() + 10000; !painted && !gone() && Date.now() < end;) { const got = await look(FILLED); if (got === 'gone') return tooLong(true); if (got) return; await new Promise(ok => setTimeout(ok, SOON_MS)); }
    if (!painted && !gone()) watch();
  }
  async function tooLong(asap) {   // asap：提示框刚收掉要重新弹，不先问页面（页面卡死时要等 1.5 秒，屏幕上什么都没有）
    if (painted || busy || off()) return;
    busy = true; isLate = true; clearTimeout(timer); clearInterval(early);
    const kind = bare && drew ? 'gone' : !lost ? 'late' : asked ? 'dead' : 'lost'; let answer = null;
    try {
      if (asap !== true && await look() === true || painted || off()) return;
      if (!ask) { if (wanted) reveal(wanted); wanted = null; return; }   // 已经露出来了，画好时不再显示一遍（用户可能已经关掉）
      watch();
      if ((lost || bare) && !wanted && !win.isVisible()) return;   // 窗口收在托盘里，用户没在看：等他叫出来再问（raise 会记下 wanted）
      box = new AbortController(); const reply = ask(box.signal, kind); if (card) card.away(); answer = await reply;
    } catch (e) { log('没画好时的提示框没弹出来：', e); }
    finally { box = null; busy = false; }
    if (!ask || painted || off() || !answer && (lost || bare)) return;
    if (reopen) { reopen = false; return tooLong(true); }
    const pick = answer && BUTTONS[kind][answer.response] || 'wait';
    if (pick === 'quit') { stop(); dropCard(); return quit(); }
    if (pick === 'wait') rest();
    if (card) card.back();   // 接着等、重新打开：屏幕上不能空着
    if (pick === 'restart') { stop(); return restart(bare ? 'late' : kind); }
    if (pick === 'redraw') asked = true;
    if (redraw && win && (pick === 'redraw' || (kind === 'late' || kind === 'gone') && seen() === win.webContents && win.webContents.isCrashed())) redraw(false);   // 剪辑页盖在上面时点了等，不动下面那一页：重画会把用户带出剪辑页
    timer = setTimeout(tooLong, pick === 'redraw' ? LOST_MS : again);
  }
  function raise(how = 'front') {
    if (quiet || gone()) return;
    if (painted) {
      if (gpuNow() !== 'dead') return reveal(how);
      if (!asking) { asking = {how}; gpuOk().then(ok => { how = asking.how; asking = null; if (off()) return; if (!how) { if (!ok) broken('inactive'); } else if (!painted && bare && win.isVisible()) call = how; else if (!painted) raise(how); else if (ok) reveal(how); else broken(how); }); } else asking.how = asking.how || how;   // 等的时候画面又算没了（显卡进程的退出这时才报到）：用户要看窗口这件事不能丢。看守已经弹了框的（bare）只记下，不收掉重弹
      return;
    }
    const open = lost && win.isVisible(), blank = bare && win.isVisible();
    if (isLate && !ask) return reveal(how);
    if (open) reveal(how);   // 已经在屏幕上，画面回来时不再抢一次
    else if (blank) call = how;   // 空窗口已经在屏幕上：先不动它，提示框会到前面来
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
    win.on('minimize', rest);   // 叫过以后自己收起来的，不再弹回来。最小化着的窗口 isVisible 答看不见，叫它时记在 wanted
    if (redraw) win.webContents.on('render-process-gone', (_e, d) => { if ((!d || d.reason !== 'clean-exit') && seen() === win.webContents) lose(true); });   // 盖在下面的那一页没了，用户看不见：回到那一页时再重新加载（lite-host.cjs 的 uncover）
  }
  if (win) attach(win);
  if (!quiet) timer = setTimeout(tooLong, late);
  if (!quiet && gpu) { let n = 0, ms = 0; early = setInterval(() => { ms += POLL_MS; n = ['dead', 'none'].includes(gpuNow()) ? n + 1 : 0; if (ms >= EARLY_MS && n >= 3) tooLong(); }, POLL_MS); if (early.unref) early.unref(); }   // 连着三次都不在才算：刚没了、正在重新起的不算
  return {raise, attach, lose, ready, painted: () => painted, stuck: () => isLate && !painted || !!win && !gone() && win.webContents.isCrashed()};
}

module.exports = {firstShow, BUTTONS};
