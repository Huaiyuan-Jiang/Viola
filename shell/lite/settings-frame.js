// 新界面设置框（lite/settings.html）最后跑的脚本：把旧界面那套设置（ui/settings.js 的 CreatorSettings）装进这一页。
// 接法照旧界面 renderer.js 抄（CreatorSettings.attach、TeamUI.Team.attach、CreatorOnboard.attach、CreatorFeedback.attach），
// 只把「旧界面自己的页面」那几处换成新界面的：关设置回新界面、深浅色同时换新界面、引导里开项目由新界面开。
// 外面（lite/settings-host.js）每次打开都调 window.LiteSettingsFrame.open(栏目, 行)，关掉只是藏起这个框，不拆：
// 旧界面那几个文件加载时就向主进程挂了回调（记忆变了、偏好变了），拆了框它们还挂着，开一次多一份。
(function () {
  'use strict';
  var root = window, doc = document, C = root.creator || null, host = root.LiteHost || {};
  var de = doc.documentElement, darkMQ = root.matchMedia ? root.matchMedia('(prefers-color-scheme: dark)') : null;
  function call(name) { var f = host[name]; if (typeof f !== 'function') return undefined; try { return f.apply(null, [].slice.call(arguments, 1)); } catch (e) { return undefined; } }

  // 深浅色：存法、算法和旧界面 renderer.js 里的 themePref、theme 相同，算完叫新界面跟着换（新界面那边也会更新窗口标题栏）
  function themePref() { var v = null; try { v = root.localStorage.getItem('creator-theme'); } catch (e) { v = null; } return v === 'light' || v === 'dark' ? v : 'system'; }
  function theme(value) {
    var pref = value === 'light' || value === 'dark' ? value : 'system';
    try { root.localStorage.setItem('creator-theme', pref); } catch (e) { /* 存不下：这次照样换 */ }
    de.dataset.theme = pref === 'system' ? (darkMQ && darkMQ.matches ? 'dark' : 'light') : pref;
    if (call('theme', pref) === undefined && C && C.windowTheme) C.windowTheme(de.dataset.theme);
  }
  if (darkMQ && darkMQ.addEventListener) darkMQ.addEventListener('change', function () { if (themePref() === 'system') de.dataset.theme = darkMQ.matches ? 'dark' : 'light'; });
  // 头像动不动：旧界面 renderer.js 的 figureMotion() 存的同一个键（creator-figure-motion），这一页没有头像，只存
  function motion() { var v = null; try { v = root.localStorage.getItem('creator-figure-motion'); } catch (e) { v = null; } return v !== 'off'; }
  function setMotion(on) {
    de.classList.toggle('xr-freeze', !on);
    try { root.localStorage.setItem('creator-figure-motion', on ? 'on' : 'off'); } catch (e) { /* 存不下：这次照样 */ }
    call('motion', !!on);
  }
  // 系统通知的三档：和旧界面 renderer.js 的 NOTIFY_MODES 同一份（lite-settings.test.cjs 对着查）
  var NOTIFY_MODES = [['all', '都提醒', '等你回复、做完、没做成、额度用完'], ['ask', '只提醒等你回复的', ''], ['off', '不提醒', '']];
  function noop() {}

  if (!C || !root.CreatorSettings) { root.LiteSettingsFrame = {ready: false, open: function () { return Promise.resolve(false); }}; return; }
  setMotion(motion());
  var S = root.CreatorSettings, T = root.TeamUI;
  // 成员和模型清单（「AI 服务」那一栏的选模型、确认都用它）：这一页没有项目，项目相关的几个回调回空的
  if (T && T.Team && T.Team.attach) T.Team.attach({api: C, seatState: function () { return null; }, seatStates: function () { return []; }, name: function (s) { return s; },
    refresh: noop, back: noop, tidy: function (t) { return t; }, folder: function () { return call('folder') || null; }});
  if (root.CreatorFeedback) root.CreatorFeedback.attach({api: C, current: function () { return {page: 'settings', folder: call('folder') || null, name: null, transcript: null}; }});
  // 接入引导：走完要开项目、回首页时交给新界面；关掉以后重读成员清单（接好了新的一家，「AI 服务」那一栏和新界面现在用的 AI 都要换）
  // 「打开已有文件夹」：由新界面选文件夹、开项目，回 true / false / 抛错（引导等这个结果，开好了才收起）
  if (root.CreatorOnboard) root.CreatorOnboard.attach({
    openExisting: function () { return call('pickFolder'); }, newProject: function () { call('home'); },
    changed: noop, refresh: noop,
    closed: function (_state, verified) { if (T && T.Team) T.Team.load(true, true, {afterVerified: verified}).catch(noop); call('aiChanged'); S.draw(); }});
  // 新手教程就在这一页上放：要去的首页、项目页这一页没有，留在原地讲（找不到要圈的就放到中间、带示例）；看完、跳过都回到设置
  if (root.CreatorTour) root.CreatorTour.attach({page: noop, current: function () { return 'settings'; }, project: function () { return null; }, changed: noop});
  // 消息动效存在主进程，新界面收不到存储变化：这一页每次定下（选了一档、恢复默认）都告诉新界面
  var FX = root.CreatorFx;
  if (FX && typeof FX.setPref === 'function') { var setFx = FX.setPref; FX.setPref = function (v) { var now = setFx(v); call('fx', now); return now; }; }
  S.attach({box: doc.getElementById('settings-page'), api: C, theme: theme, themePref: themePref, motion: motion, setMotion: setMotion,
    notifyModes: function () { return NOTIFY_MODES; }, onNotify: noop, fail: noop, retime: noop,
    page: function () { call('close'); }});   // 设置页右上角的关闭：回新界面
  // 每次打开：和旧界面点左栏「设置」一样从头画（读成员清单、读各栏最新的值）；给了栏目、行就翻到那里（新界面别处说「去设置里…」时用）
  function open(panel, key) {
    if (panel && S.PANELS[panel]) return Promise.resolve(S.show(panel, 'lite')).then(function () { if (key) S.reveal(key); return true; });
    return Promise.resolve(S.open('lite')).then(function () { return true; });
  }
  // 外面收起这一页时：放到一半的新手教程一起收掉（记下看到第几步，不弹提示），不留着遮罩等下次打开
  function hidden() { var tour = root.CreatorTour; if (tour && tour.running()) tour.stop(true, false, true); }
  root.LiteSettingsFrame = {ready: true, open: open, hidden: hidden, themePref: themePref};
  call('ready');
})();
