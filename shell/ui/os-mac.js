// 只在苹果电脑上用的一层：快捷键认 Command、界面上的按键写法和系统说法换成苹果的、触控板右键、给左上角三个圆点让位置。
// 页面由 theme-boot.js 在苹果上才加载它（window.CreatorMac），Windows 上没有这个对象，用的地方一律写「有就用，没有就照原样」。
// 主进程也能用：require('./ui/os-mac.js').words(文字)，在 Windows 上原样返回。
(function (root) {
  'use strict';

  // ── 按键 ──
  const mod = e => !!e.metaKey;   // Windows 上按 Ctrl 的地方，苹果上按 Command
  // 按住 Option 时 e.key 是「√」「≈」这类字符，认不出按的是哪个键，改看键的位置
  const PLAIN = {Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']', Backslash: '\\', Semicolon: ';', Quote: "'", Comma: ',', Period: '.', Slash: '/'};
  function plainKey(code) { const m = /^(?:Key([A-Z])|Digit(\d))$/.exec(code || ''); return m ? m[1] || m[2] : PLAIN[code] || ''; }

  const SYM = {Backspace: '⌫', Delete: '⌦', Enter: '↩', '左方向键': '←', '右方向键': '→', '上方向键': '↑', '下方向键': '↓', '左': '←', '右': '→', '上': '↑', '下': '↓', '空格键': '空格'};
  const COMBO = /((?:(?:Ctrl|Alt|Shift)\s?\+\s?)+)(Backspace|Delete|Enter|Num \d|小键盘\d|空格键|空格|[左右上下]方向键|[左右上下](?![一-鿿])|F\d{1,2}|[A-Za-z0-9](?![A-Za-z0-9])|[^\sA-Za-z0-9])/g;
  const CJK = /[一-鿿]/;
  // 一段话里的组合键：Ctrl+Shift+Z 写成 ⇧⌘Z，按住 Ctrl 写成 按住 ⌘
  function keys(s) {
    if (typeof s !== 'string' || !/Ctrl|Alt|Shift/.test(s)) return s;
    return s.replace(COMBO, (_, mods, key) => {
      const k = SYM[key] || key;
      return (mods.includes('Alt') ? '⌥' : '') + (mods.includes('Shift') ? '⇧' : '') + (mods.includes('Ctrl') ? '⌘' : '') + (CJK.test(k) || k.length > 3 ? ' ' : '') + k;
    }).replace(/\bCtrl\b/g, '⌘').replace(/\bAlt\b/g, '⌥');
  }
  // 单独一个键（快捷键表里的一格）：删除键、方向键也换成记号
  const key = s => SYM[s] || keys(s);

  // ── 说法：Windows 的叫法换成苹果的，从上往下换，长的在前。只用在软件自己写的话上，不碰对话、字幕和文件名 ──
  const SAY = [
    // 整句替换的放最前面，左边是设置、引导里的原句；原句改了字、对不上时，后面短的那几条照样把 Windows 的叫法换掉
    ['最近一条提醒没发出去：系统没让本软件发。可以在 Windows 设置的「通知」里打开本软件的通知。', '最近一条提醒没发出去，系统没让小薇发通知。打开「系统设置」，点「通知」，把「小薇」的通知打开。'],
    ['Windows 换深浅色，软件跟着换', '系统换深浅色，小薇跟着换'],
    ['「跟随系统」时，Windows 关了动画效果就不放。', '选「跟随系统」时，系统打开了「减弱动态效果」就不播放动效。'],
    ['这些程序是给 AI 成员和软件自己用的工具，不用管理员权限，不会出现在开始菜单，也没有桌面图标。它们只存在软件自己的文件夹里，删除后下次需要时软件会自动再装。', '这些程序是给 AI 成员和小薇自己用的工具，不用管理员权限，不会出现在「应用程序」和程序坞里。它们只存在小薇自己的文件夹里，删掉后下次需要时小薇会自动再装。'],
    ['这些程序帮 AI 成员干活或给软件自己用，由软件调用，只装在软件自己的文件夹里，不会出现在开始菜单。', '这些程序帮 AI 成员干活或给小薇自己用，由小薇调用，只装在小薇自己的文件夹里，不会出现在「应用程序」。'],
    ['可在微软商店装新版 ChatGPT 应用并登录，或去官网单独装 Codex。装好回来点「好了，再看一眼」。', '可以去 OpenAI 官网装新版 ChatGPT 应用并登录，或者去官网单独装 Codex。装好后回来点「好了，再看一眼」。'],
    ['装在别处，可以手动选程序文件（{program}.exe、{program}.cmd 或 {program}.bat）。', '如果装在别处，可以手动选程序文件（{program}）。'],
    ['在系统的资源管理器里打开', '在访达中打开'],
    ['在文件夹里显示', '在访达中显示'],
    ['在资源管理器', '在访达'], ['资源管理器', '访达'],
    ['不会出现在开始菜单，也没有桌面图标', '不会出现在「应用程序」和程序坞里'],
    ['开始菜单里的快捷方式', '「应用程序」文件夹'], ['开始菜单', '「应用程序」'],
    ['系统托盘', '菜单栏'], ['托盘', '菜单栏'], ['任务栏', '程序坞'], ['回收站', '废纸篓'],
    ['可在微软商店装新版 ChatGPT 应用并登录', '可去 OpenAI 官网装新版 ChatGPT 应用并登录'], ['去微软商店装 ChatGPT 应用', '去官网装 ChatGPT 应用'], ['微软商店', 'App Store'],
    ['npm、winget', 'npm、Homebrew'],
    ['{program}.exe、{program}.cmd 或 {program}.bat', '{program}'],
    ['看看 Windows 的通知设置', '打开「系统设置」，点「通知」看看'], ['可以在 Windows 设置的「通知」', '可以在「系统设置」的「通知」'], ['Windows 设置的「通知」', '「系统设置」的「通知」'], ['弹 Windows 通知', '弹系统通知'],
    ['Windows 换深浅色', '系统换深浅色'], ['Windows 关了动画效果', '系统打开了「减弱动态效果」'], ['由 Windows 系统自己挡', '由系统自己挡'],
    ['这一版还没有设置更新地址，暂时不会检查更新。', '苹果版还不会自动更新，有新版请重新下载安装。'], ['这版收不到更新', '苹果版要手动更新'],
    ['系统或杀毒软件拦截了安装，请检查拦截记录。', '安装没成功，可能是文件夹写不进去、程序没跑起来，或被系统拦了。可以打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点；没有就退出小薇重新打开再试，还不行就把这句话发给我们，或先不用这个功能。'],
    ['被系统或杀毒软件', '被系统'], ['被杀毒软件或者系统', '被系统'], ['被杀毒软件或系统', '被系统'], ['系统或杀毒软件', '系统'], ['可能被杀毒软件拦下了', '可能被系统拦下了'], ['请先到杀毒软件里放行', '也可能是文件夹写不进去或程序没跑起来；可以打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点，没有就退出小薇重新打开'],
    ['屏幕右下角时间旁边的小图标里', '屏幕顶上菜单栏的小图标里'], ['点屏幕右下角的 Tailscale 图标', '点屏幕顶上菜单栏里的 Tailscale 图标'],
    ['安全隔离关着时（默认关），AI 能读到这里存的登录，软件只拦得住常见的写法。要让它读不到，到「通用 → 安全隔离」打开', 'AI 能读到这里存的登录信息，小薇只拦得住常见的写法。'],
    ['C 盘', '系统盘'],
    ['右键或中键拖平移，滚轮缩放', '右键拖或按住 ⌘ 拖平移，两指上下滑缩放'], ['右键 / 中键拖', '右键拖 / 按住 ⌘ 拖'],
    ['新版本下好后，下次打开自动换上。更新不会打断你，也不影响你的项目和设置。', '重新安装不影响你的项目和设置。'],
    ['全文在软件文件夹的「LICENSE」里，白话说明在「许可.md」里。', '全文是「LICENSE」，白话说明是「许可.md」。在「应用程序」里右键点小薇，选「显示包内容」，它们在 Contents/Resources/app 里。'],
    ['许可全文和源码地址在软件文件夹的「shell/anim_licenses」里，完整清单在「第三方许可.md」里。', '许可全文和源码地址在同一个文件夹的「shell/anim_licenses」里，完整清单在「第三方许可.md」里。']
  ];
  function say(s) {
    if (typeof s !== 'string' || !s) return s;
    for (const [a, b] of SAY) if (s.includes(a)) s = s.split(a).join(b);
    return keys(s.replace(/\bff(mpeg|probe)\.exe\b/g, 'ff$1')).replace(/小键盘 ?(\d)/g, '数字键 $1');   // 笔记本没有小键盘，上面一排的数字也认（previs/page.js）
  }
  // 一整张文字表（里面可以再套表、数组、带参数的句子）换一遍，回新表
  function all(t) {
    if (typeof t === 'string') return say(t);
    if (typeof t === 'function') return function () { return all(t.apply(this, arguments)); };
    if (Array.isArray(t)) return t.map(all);
    if (t && Object.getPrototypeOf(t) === Object.prototype) return Object.fromEntries(Object.entries(t).map(([k, v]) => [k, all(v)]));
    return t;
  }

  // ── 本机路径：Windows 是盘符开头，苹果从用户文件夹、外接硬盘这些位置开头。写到本机文件的链接只留名字，单独的完整路径只留最后的文件名（同 chat.js 的 localLinks） ──
  const ROOT = '\\/(?:Users|Volumes|private|tmp|var|Applications|Library|opt|usr)\\/', NO = '\\s<>"\'`|*?()（）\\]\\[，。、；：\\/';
  const LOCAL_LINK = new RegExp('\\[([^\\[\\]\\n]+)\\]\\(<?(?:file:\\/\\/)?' + ROOT + '(?:[^)\\n\\]]|\\](?!\\())*?>?\\)', 'g');
  const LOCAL_PATH = new RegExp('(?<![A-Za-z0-9.:\\/~])(?:file:\\/\\/)?' + ROOT + '(?:[^' + NO + ']*\\/)*([^' + NO + ']+)', 'g');
  const localPaths = s => String(s).replace(LOCAL_LINK, '$1').replace(LOCAL_PATH, '$1');

  // 设置里写「现在放在哪」用的短写法：个人文件夹里的照访达的叫法（影片/小薇项目），移动硬盘从盘名写起，太深的省掉中间
  const PLACE = {Desktop: '桌面', Documents: '文稿', Downloads: '下载', Movies: '影片', Music: '音乐', Pictures: '图片', Applications: '应用程序'};
  function where(p) {
    const all = String(p || '').split('/').filter(Boolean), home = all[0] === 'Users' && all.length > 1, out = all.slice(home ? 2 : all[0] === 'Volumes' ? 1 : 0);
    const known = Object.prototype.hasOwnProperty.call(PLACE, out[0]) && (home || out[0] === 'Applications');
    if (known) out[0] = PLACE[out[0]]; else if (home) out.unshift('个人文件夹');
    return out.length > 4 ? [out[0], '…', ...out.slice(-2)].join('/') : out.join('/');
  }

  // ── 苹果上做不了的：编号 → 说明。设置里同一个编号（data-key）的那一行自动收起控件、换成这句；别处用 cannot(编号) 拿这句 ──
  const CANNOT = {
    isolation: '安全隔离只有 Windows 版有，苹果版还没有。'
  };
  const cannot = id => Object.prototype.hasOwnProperty.call(CANNOT, id) ? CANNOT[id] : '';

  // 剪辑页「字体」下拉里列的：系统自带的几种
  const FONTS = [['', '系统默认'], ['PingFang SC', '苹方'], ['Hiragino Sans GB', '冬青黑体'], ['Heiti SC', '黑体'], ['Songti SC', '宋体']];

  const api = {mod, plainKey, keys, key, say, all, localPaths, where, cannot, CANNOT, FONTS};
  if (typeof module !== 'undefined' && module.exports) module.exports = Object.assign({words: typeof process !== 'undefined' && process.platform === 'darwin' ? say : s => s}, api);
  if (!root || !root.document) return;
  root.CreatorMac = api;
  const doc = root.document;

  // 整张的文字表（lite/界面文字.js、previs/words.js 是生成的，不能改）：挂上来的时候换一遍
  for (const name of ['LITE_TEXT', 'PrevisWords']) Object.defineProperty(root, name, {configurable: true, enumerable: true, get: () => undefined,
    set(v) { Object.defineProperty(root, name, {configurable: true, enumerable: true, writable: true, value: all(v)}); }});
  // 写在 html 里的提示（设置（Ctrl+,））
  doc.addEventListener('DOMContentLoaded', () => { for (const a of ['title', 'aria-label']) for (const n of doc.querySelectorAll('[' + a + '*="Ctrl"]')) n.setAttribute(a, keys(n.getAttribute(a))); });

  // 触控板右键就是 Ctrl+点，系统给的还是左键：先改成右键，页面上「不是左键就不管」的地方自然让开，菜单照常由 contextmenu 弹
  let right = false;
  const asRight = e => { try { Object.defineProperty(e, 'button', {configurable: true, value: 2}); } catch (x) { /* 改不了就照原样 */ } };
  for (const t of ['pointerdown', 'mousedown']) root.addEventListener(t, e => { right = e.button === 0 && e.ctrlKey; if (right) asRight(e); }, true);
  for (const t of ['pointerup', 'mouseup']) root.addEventListener(t, e => { if (right && e.button === 0) asRight(e); }, true);
  root.addEventListener('click', e => { if (right && e.ctrlKey && e.detail > 0) { e.preventDefault(); e.stopImmediatePropagation(); } }, true);

  // 左上角三个圆点占的宽度：圆点不跟界面缩放，折成页面里的像素（放大时少让、缩小时多让）；窗口铺满全屏时没有圆点，不让
  let told = null;   // 主进程说的（mac-window.cjs 的 watchFull）；还没说过就按窗口大小先猜
  function lights() {
    // 界面大小（90% 到 125%）从屏幕倍数里算：苹果的屏幕只有 1 倍和 2 倍。拿窗口宽除页面宽不准，拖窗口那一下两个数不是同时变的，标题栏的字会左右错几个点
    const w = root.innerWidth, o = root.outerWidth, d = root.devicePixelRatio, zoom = d > 0 ? d / (d >= 1.5 ? 2 : 1) : w > 0 && o > 0 ? Math.min(2, Math.max(.5, o / w)) : 1;
    const full = told ?? !!(root.screen && root.outerHeight >= root.screen.height && !(root.screenY > 0));
    doc.documentElement.style.setProperty('--os-lights', full ? '14px' : Math.round(78 / zoom) + 'px');
  }
  api.full = v => { told = !!v; lights(); };
  lights(); root.addEventListener('resize', lights); doc.addEventListener('DOMContentLoaded', lights);
})(typeof window === 'undefined' ? null : window);
