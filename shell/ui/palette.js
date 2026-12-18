// 配色：几套整套的颜色，每套深色、浅色各一份。用户在设置 › 外观 › 配色里挑。
// - 名单和每套的算法参数在这里（LIST）。颜色本身在 ui/palettes.css，由 palette-css.cjs 按这些参数在 OKLCH 里算出来（node palette-css.cjs 重写）。
//   页面只认 <html data-palette="…">：选哪套就标哪套，样式表里那一套的变量盖上去，所有用公共颜色变量的地方一起换。
// - 选的是哪一套存在窗口本机存储 creator-palette（和深浅色 creator-theme 同一处，都要在第一次画之前读到）。
//   theme-boot.js 第一次画之前照它标好 data-palette，别的窗口（AI 之间的对话）收到存储变化也由 theme-boot.js 跟着换。
// - 加一套：在 LIST 末尾加一行（id、name、参数），跑 node palette-css.cjs，再跑 node --test tests/palette.test.cjs。
(function (root) {
  'use strict';
  var KEY = 'creator-palette', DEFAULT = 'grade';  // 默认是「调色灰」（颜色取自达芬奇官方界面截图）；要换默认只改这一个词，再改 theme-boot.js 里同一个词、remote/web 的颜色、tests 里的默认名
  // 每套：id（英文小写，写进 data-palette 和存储）、name（界面上的名字）、
  //   neutral {h 色相, c 彩度倍数}：底色、面、线、字带的那一点颜色；accent {h, c}：主色（发送、选中、链接、你说的话）；
  //   busy、quota：「在干活」「额度用完」两个状态用的色相，每套都挑离主色和红、黄、绿三个状态色远的地方（tests/palette.test.cjs 量着）；
  //   tune：个别几级的亮度、彩度要和通用算法不一样时写在这里（{light: {名字: [L, C]}, dark: {...}}）。
  // 气质和核心色的来历写在每行上面，改之前先读。
  var LIST = [
    // 调色灰（照达芬奇的颜色）：深色的底、面板、卡片、控件、文字各档都是 Blackmagic 官网 DaVinci Resolve 界面截图上取的像素值
    // 照原样写死在 palette-css.cjs 的 FIXED.grade 里（带着它本来那一点偏蓝）；达芬奇没有浅色界面，浅色是这一套自己按同样的冷灰推的。
    // 紫（主色）和黄绿（深色 --spark）沿用小薇，只放在发送键、选中、状态点、播放头这些小面积上，大面积底色全是灰。
    {id: 'grade', name: '调色灰', sameAccent: ['viola'], neutral: {h: 275, c: 0.45}, accent: {h: 303, c: 1.15}, busy: 212, quota: 262,
      tune: {light: {mine: [0.90, 0.06], accentSoft: [0.955, 0.018], accentSoft2: [0.915, 0.034]},
        dark: {accent: [0.75, 0.15], accentHover: [0.79, 0.14], accentPress: [0.70, 0.155], accentText: [0.79, 0.14], onAccent: [0.2, 0.03], onBusy: [0.2, 0], onQuota: [0.2, 0], accentLine: [0.48, 0.07], mine: [0.34, 0.045], quota: [0.75, 0.15], quotaText: [0.75, 0.15]}}},
    // 小薇（看板娘 Viola）：主色是她紫色后发和眼睛的紫（取样 #a675d1，OKLCH 色相 303），中性色带一点同样的紫，不用她头发的灰。
    // 深色另有一个点缀色 --spark：她额前那一缕黄绿 #DBFD5C，只放在发送键、时间线播放头和选中片段这几处，不带状态含义；浅色里黄绿在白底上看不见，点缀色就是主色。
    // 和原来的暮紫（色相 318）太像，分不开，所以小薇替掉暮紫；存过暮紫的人认不出这个名字，自动换成默认的小薇。
    {id: 'viola', name: '小薇紫', neutral: {h: 303, c: 1.15}, accent: {h: 303, c: 1.15}, busy: 212, quota: 262,
      tune: {light: {mine: [0.90, 0.075]},
        dark: {accent: [0.75, 0.15], accentHover: [0.79, 0.14], accentPress: [0.70, 0.155], accentText: [0.79, 0.14], onAccent: [0.2, 0.05], mine: [0.34, 0.095], quota: [0.75, 0.15], quotaText: [0.75, 0.15]}}},
    // 沉着、凉，深水。核心色是两个鲸鱼头像头发的中间色 #4a5d9d（OKLCH 色相 270），整套中性色都带一点这种蓝。样子原样不动，不再是默认。
    {id: 'whale', name: '鲸蓝', neutral: {h: 269.76, c: 1}, accent: {h: 269.76, c: 1}, busy: 212, quota: 330},
    // 清爽、明亮。浅色是带一点暖的米白底配深青，深色是不带色的中性灰配浅青；主色浅色 #007784、深色 #5fb4be（OKLCH 色相约 207，
    // 当初特意放在 Radix 的 teal 和 cyan 之间，离「做完了」的绿远一点；深色主色往蓝挪了 4 度成 #61b3c2，肉眼看不出，和绿再拉开一点）。这一套的值大多照原样写死在 palette-css.cjs 的 FIXED 里。
    {id: 'teal', name: '青绿', neutral: {h: 207, c: 1}, accent: {h: 207, c: 0.62}, busy: 266, quota: 330},
    // 不带颜色，只有深浅，颜色全留给头像和状态。中性色带极淡的暖（色相 75，彩度很低），主色就是近黑（浅色）、近白（深色）。
    {id: 'graphite', name: '石墨', neutral: {h: 75, c: 0.25}, accent: {h: 75, c: 0.1}, busy: 212, quota: 330,
      tune: {light: {accent: [0.29, 0.01], accentHover: [0.36, 0.01], accentPress: [0.22, 0.01], accentText: [0.32, 0.01], accentSoft: [0.935, 0.004], accentSoft2: [0.895, 0.005], accentLine: [0.72, 0.008], mine: [0.915, 0.006]},
        dark: {accent: [0.93, 0.006], accentHover: [0.97, 0.004], accentPress: [0.86, 0.006], accentText: [0.93, 0.006], onAccent: [0.2, 0.006], accentSoft: [0.31, 0.005], accentSoft2: [0.36, 0.006], accentLine: [0.5, 0.006], mine: [0.33, 0.006]}}}
  ];
  function known(id) { for (var i = 0; i < LIST.length; i++) if (LIST[i].id === id) return true; return false; }
  function store() { try { return root.localStorage || null; } catch (e) { return null; } }
  // 现在用的是哪一套：页面上正标着的那套（看到的就是它；存不进去时也照它，设置里勾的和画面不会对不上）；
  // 还没标（node 里、页面刚开）就读存的；没存过、读不到、这一套后来删了，一律用默认
  function get() {
    var d = root.document && root.document.documentElement, now = d && d.dataset ? d.dataset.palette : null;
    if (known(now)) return now;
    var s = store(), v = null; try { v = s && s.getItem(KEY); } catch (e) { v = null; } return known(v) ? v : DEFAULT;
  }
  function apply(id) { var d = root.document && root.document.documentElement; if (d) d.dataset.palette = known(id) ? id : DEFAULT; return known(id) ? id : DEFAULT; }
  // 换一套：存下来（存不下这次照样换），马上标到 <html> 上，样式表里的变量跟着换，不用重开
  function set(id) { id = known(id) ? id : DEFAULT; var s = store(); try { if (s) s.setItem(KEY, id); } catch (e) { /* 存不下：这次照样换 */ } apply(id); return id; }

  // 设置页用的选择器：每套一个小样（那一套自己的底、别人的气泡、你说的话、主色圆点）加名字，几个里选一个，左右方向键在组里挪。
  // 小样上标 data-palette，palettes.css 让那一块就地用那一套的颜色，所以小样永远和真换上去的一样，不另写一份色值。
  function picker(onPick) {
    var doc = root.document, cur = get();
    var g = doc.createElement('div'); g.className = 'pal-pick'; g.setAttribute('role', 'radiogroup'); g.setAttribute('aria-label', '配色');
    LIST.forEach(function (p, i) {
      var on = p.id === cur, b = doc.createElement('button');
      b.type = 'button'; b.className = 'pal-opt' + (on ? ' sel' : ''); b.dataset.value = p.id;
      b.setAttribute('role', 'radio'); b.setAttribute('aria-checked', String(on)); b.setAttribute('aria-label', p.name); b.tabIndex = on ? 0 : -1;
      var sw = doc.createElement('span'); sw.className = 'pal-sw'; sw.dataset.palette = p.id; sw.setAttribute('aria-hidden', 'true');
      ['pal-b1', 'pal-b2', 'pal-dot'].forEach(function (c) { var x = doc.createElement('i'); x.className = c; sw.append(x); });
      var nm = doc.createElement('span'); nm.className = 'pal-nm'; nm.textContent = p.name;
      b.append(sw, nm);
      b.onclick = function () { if (p.id !== get()) { set(p.id); if (onPick) onPick(p.id); } };
      b.onkeydown = function (ev) {
        var d = ev.key === 'ArrowRight' || ev.key === 'ArrowDown' ? 1 : ev.key === 'ArrowLeft' || ev.key === 'ArrowUp' ? -1 : 0; if (!d) return;
        ev.preventDefault(); var all = g.querySelectorAll('.pal-opt'), next = all[(i + d + all.length) % all.length]; next.focus(); next.click();
      };
      g.append(b);
    });
    return g;
  }

  var api = {KEY: KEY, DEFAULT: DEFAULT, LIST: LIST, known: known, get: get, set: set, apply: apply, picker: picker};
  root.CreatorPalette = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  // 页面里：照存的那一套标好（theme-boot.js 已经标过一次；这里再按名单核一遍，删掉了的那套换回默认）
  if (root.document && root.document.documentElement) apply(get());
})(typeof window !== 'undefined' ? window : globalThis);
