// 配色：按 ui/palette.js 里每一套的参数算出整套颜色，写成 ui/palettes.css。也给测试用（算法、对比度、状态色分不分得开）。
//   node palette-css.cjs           重写 ui/palettes.css，并打印每一套的对比度和最近的两种颜色
//   node palette-css.cjs --check   只核对：ui/palettes.css 是不是照现在的参数算出来的、每一套过不过下面 problems() 的规矩；不对就退出码 1
// 算法：全部在 OKLCH 里算，每一级只定亮度 L 和彩度 C，色相用这一套自己的。
// 鲸蓝用这套算法算出来和第一版的值一字不差（tests/palette.test.cjs 核对）。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const PAL = require('./ui/palette.js');
const OUT = path.join(__dirname, 'ui', 'palettes.css');

// ── OKLCH ↔ sRGB ──
const lin = c => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
const unlin = c => { c = Math.max(0, Math.min(1, c)); return c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055; };
function rgbOf(hex) { const h = hex.replace('#', ''); return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16)); }
function labOf(hex) {
  const [r, g, b] = rgbOf(hex).map(v => lin(v / 255));
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s, 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s, 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s];
}
function lchOf(hex) { const [L, a, b] = labOf(hex); return [L, Math.hypot(a, b), (Math.atan2(b, a) * 180 / Math.PI + 360) % 360]; }
function linRgb(L, C, H) {
  const a = C * Math.cos(H * Math.PI / 180), b = C * Math.sin(H * Math.PI / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3, s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
  return [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s, -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s];
}
// 超出屏幕能显示的范围较多时只降彩度（亮度、色相不变），不让通道被硬截断以后色相跑掉；只超一点点（不到 0.03）照第一版的算法直接截断，鲸蓝因此和当时一字不差
function hexOf(L, C, H) {
  const inGamut = c => linRgb(L, c, H).every(v => v >= -0.03 && v <= 1.03);
  if (!inGamut(C)) { let lo = 0, hi = C; for (let i = 0; i < 30; i++) { const mid = (lo + hi) / 2; if (inGamut(mid)) lo = mid; else hi = mid; } C = lo; }
  return '#' + linRgb(L, C, H).map(v => Math.round(unlin(v) * 255).toString(16).padStart(2, '0')).join('');
}
function luminance(hex) { const [r, g, b] = rgbOf(hex).map(v => lin(v / 255)); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }
function contrast(a, b) { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }
// 两种颜色差多远：OKLab 里的直线距离（0.02 左右是刚看得出，0.1 以上是一眼就是两种颜色）
function deltaE(a, b) { const p = labOf(a), q = labOf(b); return Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]); }

// ── 通用算法：每一级 [L, C]。g1 到 g12 是中性色（底、面、线、字），accent 那几级是主色，mine 是你说的话的气泡，busy、quota 是两个状态色 ──
// busy、quota 各有几级：本身（标、小圈、圆点）；-text 当字用（浅色里压深一点才看得清）；-deep 画在白底上的记号（头像右上角的小泡不论深浅色都是白的，
// 所以两种深浅都用浅色那一级）；on- 是这个颜色当底时上面的记号和字；-soft 是淡底（计划里的小标签、圆点外面那一圈），-line 是描边
const NEUTRAL = ['g1', 'g2', 'g3', 'g4', 'g5', 'g6', 'g7', 'g8', 'g9', 'g10', 'g11', 'g12', 'mica', 'layer', 't2', 't3'];
const ACCENT = ['accent', 'accentHover', 'accentPress', 'accentText', 'onAccent', 'accentSoft', 'accentSoft2', 'accentLine', 'mine'];
const BUSY_TEXT = [0.47, 0.115], QUOTA_TEXT = [0.47, 0.15];
const RECIPE = {
  light: {
    g1: [0.995, 0.002], g2: [0.982, 0.005], g3: [0.962, 0.008], g4: [0.94, 0.01], g5: [0.915, 0.012], g6: [0.885, 0.014],
    g7: [0.84, 0.016], g8: [0.76, 0.018], g9: [0.62, 0.02], g10: [0.545, 0.02], g11: [0.47, 0.022], g12: [0.24, 0.025],
    mica: [0.965, 0.008], layer: [0.985, 0.004], t2: [0.40, 0.022],
    accent: [0.50, 0.145], accentHover: [0.46, 0.14], accentPress: [0.42, 0.13], accentText: [0.46, 0.14], onAccent: [1, 0],
    accentSoft: [0.95, 0.028], accentSoft2: [0.91, 0.045], accentLine: [0.78, 0.08], mine: [0.925, 0.042],
    busy: [0.56, 0.15], busyText: BUSY_TEXT, busyDeep: BUSY_TEXT, onBusy: [1, 0], busySoft: [0.95, 0.03], busyLine: [0.80, 0.08],
    quota: [0.55, 0.17], quotaText: QUOTA_TEXT, quotaDeep: QUOTA_TEXT, onQuota: [1, 0], quotaSoft: [0.95, 0.03]},
  dark: {
    g1: [0.165, 0.016], g2: [0.195, 0.017], g3: [0.228, 0.018], g4: [0.262, 0.019], g5: [0.295, 0.02], g6: [0.335, 0.021],
    g7: [0.385, 0.021], g8: [0.47, 0.02], g9: [0.56, 0.019], g10: [0.66, 0.017], g11: [0.82, 0.012], g12: [0.95, 0.006], t3: [0.70, 0.015],
    accent: [0.76, 0.105], accentHover: [0.80, 0.095], accentPress: [0.70, 0.11], accentText: [0.80, 0.095], onAccent: [0.20, 0.05],
    accentSoft: [0.30, 0.055], accentSoft2: [0.35, 0.068], accentLine: [0.48, 0.085], mine: [0.35, 0.075],
    busy: [0.76, 0.115], busyText: [0.76, 0.115], busyDeep: BUSY_TEXT, onBusy: [0.2, 0.03], busySoft: [0.30, 0.05], busyLine: [0.48, 0.08],
    quota: [0.75, 0.13], quotaText: [0.75, 0.13], quotaDeep: QUOTA_TEXT, onQuota: [0.2, 0.03], quotaSoft: [0.30, 0.055]}};

// 照原样写死的值（青绿那一套尽量还原：中性色、主色几级都是原来那一版的值；原来没有的「你说的话」用当时的气泡色，即原来的 accent-soft）
// 只有一处不照原样：深色按住主色按钮时的底原来是 #4ea2ac，按住时半透明的字只有 3.96，改成和主色一样亮的 #6fb1ba（4.54），从悬停那一级往下按还看得出变了
// 小薇：深色的点缀色是她额前那一缕黄绿（人设取样 #DBFD5C），上面的记号用近黑的黄；浅色窗口底铺一层很淡的紫和粉的光（她的后发和外套袖条），内容区不铺
const FIXED = {
  grade: {
    // 调色灰深色：g1 到 g12、文字、选中底都是 DaVinci Resolve 官网界面截图上取的值；标「补」的档官方截图上没有，按它的阶梯补
    dark: {'--g1': '#181818', '--g2': '#212226', '--g3': '#26272b', '--g4': '#2a2b30', '--g5': '#323337', '--g6': '#3a3a3c', '--g7': '#47484b', '--g8': '#5a5b5f',
      '--g9': '#6f6f71', '--g10': '#8c8d91', '--g11': '#a7a7a9', '--g12': '#e5e5e5', '--ink': '229,229,229', '--t3': '#9a9b9f',
      '--flyout': 'rgba(38,39,43,.97)', '--accent-soft': '#33383e', '--accent-soft-2': '#3a3a3c', '--spark': '#dbfd5c', '--spark-hover': '#e6ff85', '--on-spark': '#1d1a0a'},
    light: {}},
  viola: {
    light: {'--mica-tint': 'radial-gradient(110% 80% at 0% 0%, #ece1fb 0%, rgba(236,225,251,0) 60%), radial-gradient(90% 70% at 100% 100%, #f8e4ef 0%, rgba(248,228,239,0) 55%), linear-gradient(var(--mica), var(--mica))'},
    dark: {'--spark': '#dbfd5c', '--spark-hover': '#e6ff85', '--on-spark': '#1d1a0a'}},
  teal: {
    light: {'--g1': '#fdfdfc', '--g2': '#f9f9f8', '--g3': '#f1f0ef', '--g4': '#e9e8e6', '--g5': '#e2e1de', '--g6': '#dad9d6', '--g7': '#cfceca', '--g8': '#bcbbb5',
      '--g9': '#8d8d86', '--g10': '#82827c', '--g11': '#63635e', '--g12': '#21201c', '--ink': '46,38,24', '--mica': '#f3efe9',
      '--mica-tint': 'radial-gradient(100% 75% at 0% 0%, #d8f1f2 0%, rgba(216,241,242,0) 55%), radial-gradient(90% 80% at 100% 100%, #fbe9c6 0%, rgba(251,233,198,0) 58%), linear-gradient(#f3efe9, #f3efe9)',
      '--layer': '#faf7f3', '--card-2': '#f7f4ef', '--ctl-hover': '#faf7f3', '--ctl-press': '#f3efe9', '--t2': '#4a4944',
      '--accent': '#007784', '--accent-hover': '#026a76', '--accent-press': '#015e68', '--accent-text': '#00616c', '--accent-soft': '#d8f5f7', '--accent-soft-2': '#bfedf1', '--accent-line': '#81ccd3',
      '--flyout': 'rgba(253,253,252,.92)', '--wave': '#007784', '--wave-dim': 'rgba(0,119,132,.32)', '--clip-a': '#007784', '--bubble-mine': '#d8f5f7'},
    dark: {'--g1': '#111111', '--g2': '#161616', '--g3': '#1e1e1e', '--g4': '#262626', '--g5': '#2e2e2e', '--g6': '#383838', '--g7': '#444443', '--g8': '#5c5c5a',
      '--g9': '#72716e', '--g10': '#868581', '--g11': '#b8b7b2', '--g12': '#e8e7e3', '--ink': '232,231,227', '--t3': '#9b9a95',
      '--accent': '#61b3c2', '--accent-hover': '#74c0c9', '--accent-press': '#6fb1ba', '--on-accent': '#0a1b1d', '--accent-text': '#7fc6ce', '--accent-soft': '#15292b', '--accent-soft-2': '#1a3538', '--accent-line': '#2f5d62',
      '--flyout': 'rgba(36,36,36,.97)', '--wave': '#4ea2ac', '--wave-dim': 'rgba(78,162,172,.32)', '--clip-a': '#61b3c2', '--bubble-mine': '#15292b'}}};

// 一套配色管的变量（两种深浅都写，名字、个数完全一样）。别的颜色变量（红黄绿三个状态色、阴影、身份色）在 ui/base.css，所有配色共用。
const VARS = ['--g1', '--g2', '--g3', '--g4', '--g5', '--g6', '--g7', '--g8', '--g9', '--g10', '--g11', '--g12', '--ink', '--mica', '--mica-tint', '--layer',
  '--card', '--card-2', '--card-solid', '--ctl', '--ctl-hover', '--ctl-press', '--t2', '--t3',
  '--accent', '--accent-hover', '--accent-press', '--on-accent', '--accent-text', '--accent-soft', '--accent-soft-2', '--accent-line',
  '--flyout', '--wave', '--wave-dim', '--clip-a', '--bubble-mine', '--busy', '--busy-text', '--busy-deep', '--on-busy', '--busy-soft', '--busy-line',
  '--quota', '--quota-text', '--quota-deep', '--on-quota', '--quota-soft', '--spark', '--spark-hover', '--on-spark'];

const rgb = hex => rgbOf(hex).join(',');
const rgba = (hex, a) => 'rgba(' + rgb(hex) + ',' + a + ')';
const STATE_HUE = {busy: 'busy', busyText: 'busy', busyDeep: 'busy', busySoft: 'busy', busyLine: 'busy', quota: 'quota', quotaText: 'quota', quotaDeep: 'quota', quotaSoft: 'quota'};
function levels(p, theme) {
  const spec = Object.assign({}, RECIPE[theme], (p.tune && p.tune[theme]) || {}), c = {};
  for (const [k, [L, C]] of Object.entries(spec)) {
    const H = NEUTRAL.includes(k) ? p.neutral.h : ACCENT.includes(k) ? p.accent.h : STATE_HUE[k] ? p[STATE_HUE[k]] : p.neutral.h;
    const scale = NEUTRAL.includes(k) ? p.neutral.c : ACCENT.includes(k) && !(p.tune && p.tune[theme] && p.tune[theme][k]) ? p.accent.c : 1;
    c[k] = hexOf(L, C * scale, H);
  }
  return c;
}
function block(p, theme) {
  const c = levels(p, theme), v = {};
  for (let i = 1; i <= 12; i++) v['--g' + i] = c['g' + i];
  v['--ink'] = rgb(c.g12); v['--mica-tint'] = 'none';
  if (theme === 'light') Object.assign(v, {'--mica': c.mica, '--layer': c.layer, '--card': '#ffffff', '--card-2': c.g2, '--card-solid': '#ffffff', '--ctl': '#ffffff', '--ctl-hover': c.g2, '--ctl-press': c.g3,
    '--t2': c.t2, '--t3': 'var(--g11)', '--flyout': rgba(c.g1, '.96'), '--wave': c.accent, '--wave-dim': rgba(c.accent, '.32')});
  else Object.assign(v, {'--mica': 'var(--g1)', '--layer': 'var(--g2)', '--card': 'var(--g3)', '--card-2': 'rgba(var(--ink),.03)', '--card-solid': 'var(--g3)', '--ctl': 'var(--g4)', '--ctl-hover': 'var(--g5)', '--ctl-press': 'var(--g3)',
    '--t2': 'var(--g11)', '--t3': c.t3, '--flyout': rgba(c.g3, '.97'), '--wave': c.accentPress, '--wave-dim': rgba(c.accentPress, '.32')});
  Object.assign(v, {'--accent': c.accent, '--accent-hover': c.accentHover, '--accent-press': c.accentPress, '--on-accent': c.onAccent, '--accent-text': c.accentText,
    '--accent-soft': c.accentSoft, '--accent-soft-2': c.accentSoft2, '--accent-line': c.accentLine, '--clip-a': c.accent, '--bubble-mine': c.mine,
    '--busy': c.busy, '--busy-text': c.busyText, '--busy-deep': c.busyDeep, '--on-busy': c.onBusy, '--busy-soft': c.busySoft, '--busy-line': c.busyLine,
    '--quota': c.quota, '--quota-text': c.quotaText, '--quota-deep': c.quotaDeep, '--on-quota': c.onQuota, '--quota-soft': c.quotaSoft});
  Object.assign(v, (FIXED[p.id] || {})[theme] || {});
  // 点缀色（发送键、播放头、选中片段）：没另写就是这一套最后的主色那几级；只有小薇深色换成黄绿（FIXED）
  v['--spark'] ??= v['--accent']; v['--spark-hover'] ??= v['--accent-hover']; v['--on-spark'] ??= v['--on-accent'];
  const out = {}; for (const k of VARS) out[k] = v[k];   // 固定顺序，名字一个不多一个不少
  return out;
}
function build(list = PAL.LIST) { const out = {}; for (const p of list) out[p.id] = {light: block(p, 'light'), dark: block(p, 'dark')}; return out; }

// 选择器：默认那一套也管没标 data-palette（或标了不认识的）的页面；别的每套一份浅色、一份深色。
// 选择器不只认 <html>，任何元素标上 data-palette 都就地换成那一套（设置里的小样就是这样画的）。
function selectors(id, theme, isDefault) {
  if (theme === 'light') return (isDefault ? [':root'] : []).concat(['[data-palette="' + id + '"]']).join(', ');
  return (isDefault ? ['[data-theme="dark"]'] : []).concat(['[data-theme="dark"][data-palette="' + id + '"]', '[data-theme="dark"] [data-palette="' + id + '"]']).join(', ');
}
function css(built = build(), list = PAL.LIST) {
  const lines = ['/* 配色：这个文件由 shell/palette-css.cjs 按 ui/palette.js 里的参数算出来，不要手改（改了 tests/palette.test.cjs 会报）。',
    '   每套一份浅色、一份深色，只管下面这些变量；红黄绿三个状态色、阴影、身份色这些所有配色共用的在 ui/base.css。',
    '   默认那一套（' + PAL.DEFAULT + '）也管没标 data-palette 的页面。任何元素标上 data-palette 都就地换成那一套（设置里的小样）。 */'];
  const order = list.slice().sort((a, b) => (b.id === PAL.DEFAULT) - (a.id === PAL.DEFAULT));   // 默认那套放最前，别的照名单；同样具体的规则后写的赢
  for (const p of order) for (const theme of ['light', 'dark']) {
    lines.push('/* ' + p.name + ' · ' + (theme === 'light' ? '浅色' : '深色') + ' */');
    lines.push(selectors(p.id, theme, p.id === PAL.DEFAULT) + ' {');
    const v = built[p.id][theme], keys = Object.keys(v);
    for (let i = 0; i < keys.length; i += 4) lines.push('  ' + keys.slice(i, i + 4).map(k => k + ': ' + v[k] + ';').join(' '));
    lines.push('}');
  }
  return lines.join('\n') + '\n';
}

// ── 读样式表（测试和核对用）──
// 一条规则里的声明照先后拆成 [属性, 值]：只在括号、引号外面的分号处断开；最后一条没写分号也算（CSS 允许省掉）
function decls(body) {
  const out = []; let cur = '', depth = 0, quote = '';
  for (const ch of body + ';') {
    if (quote) { if (ch === quote) quote = ''; cur += ch; continue; }
    if (ch === '"' || ch === "'") { quote = ch; cur += ch; continue; }
    if (ch === '(') depth++; else if (ch === ')') depth = Math.max(0, depth - 1);
    if (ch === ';' && !depth) { const i = cur.indexOf(':'); if (i > 0) out.push([cur.slice(0, i).trim(), cur.slice(i + 1).trim()]); cur = ''; continue; }
    cur += ch;
  }
  return out;
}
// 每条规则 {sel 选择器, vars {变量: 值}, decls [[属性, 值], ...]}，照样式表里的先后；@media 里面套着的规则也拆出来
function blocks(text) {
  const out = [], clean = text.replace(/\/\*[\s\S]*?\*\//g, '');
  for (const m of clean.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const all = decls(m[2]), vars = {}; for (const [k, v] of all) if (k.startsWith('--')) vars[k] = v;
    out.push({sel: m[1].trim(), vars, decls: all});
  }
  return out;
}
// 把 var(--x) 按同一块（再退到 base 那一块）换成真颜色；rgba、渐变这种不是一种实色的返回 null
function solid(v, own, base) {
  for (let i = 0; i < 5 && v && /^var\(--[\w-]+\)$/.test(v); i++) { const k = v.slice(4, -1); v = own[k] != null ? own[k] : base[k]; }
  return v && /^#[0-9a-f]{6}$/i.test(v) ? v.toLowerCase() : v && /^#[0-9a-f]{3}$/i.test(v) ? '#' + v.slice(1).split('').map(x => x + x).join('').toLowerCase() : null;
}

// ── 规矩：每一套、每种深浅都要过 ──
const LIMIT = {text: 4.5, mark: 3, status: 0.1, accent: 0.1, apart: 0.08, bubble: 0.04};
// 状态：左栏项目图块上的那几个标，和它们用的颜色变量。等你回复、在干活、做完了、没做成、额度用完，互相要分得开，也不能像这一套的主色。
// 软件里别处也是这几个意思、这几个颜色（等你回复是黄，出问题是红，见 tests/palette.test.cjs 的 PLACES）
const STATUS = [['等你回复', '--caution-solid'], ['在干活', '--busy'], ['做完了', '--ok'], ['没做成', '--crit'], ['额度用完', '--quota']];
// 同样五个状态当字用时的颜色（首页项目卡、计划里每一步、成员栏额度那一行）：也要两两分得开、不像主色当字时的颜色
const STATUS_TEXT = [['等你回复', '--caution-text'], ['在干活', '--busy-text'], ['做完了', '--ok'], ['没做成', '--crit'], ['额度用完', '--quota-text']];
// 主色按钮按住时（ui/base.css 的 .btn.accent:active）：底换成 --accent-press，字只留这么多不透明度（tests/palette.test.cjs 核对 base.css 里写的就是这个数）
const PRESS_ALPHA = 0.82;
// 半透明的字叠在底上实际显示的颜色（sRGB 里按不透明度混）
function over(fg, bg, alpha) { const f = rgbOf(fg), g = rgbOf(bg); return '#' + f.map((v, i) => Math.round(alpha * v + (1 - alpha) * g[i]).toString(16).padStart(2, '0')).join(''); }
function problems(built, base, list = PAL.LIST) {
  const out = [];
  for (const p of list) for (const theme of ['light', 'dark']) {
    const own = built[p.id] && built[p.id][theme], b = base[theme], tag = p.name + (theme === 'light' ? '浅色' : '深色');
    if (!own) { out.push(tag + '：没有算出来'); continue; }
    const missing = VARS.filter(k => own[k] == null); if (missing.length) { out.push(tag + ' 少了 ' + missing.join('、')); continue; }
    const c = k => /^#[0-9a-f]{6}$/i.test(k) ? k : solid(own[k] != null ? own[k] : b[k], own, b);   // 也收现成的色值（白底：#ffffff）
    const need = (fg, bg, min, what) => { const x = c(fg), y = c(bg); if (!x || !y) out.push(tag + ' ' + what + '：' + fg + ' 或 ' + bg + ' 不是实色，量不了'); else if (contrast(x, y) < min) out.push(tag + ' ' + what + ' 对比度 ' + contrast(x, y).toFixed(2) + '，不到 ' + min); };
    // 字：正文、次要字、淡字放在内容底、卡片、窗口底上
    for (const bg of ['--layer', '--card', '--mica']) for (const fg of ['--g12', '--t2', '--t3']) need(fg, bg, LIMIT.text, (fg === '--g12' ? '正文' : fg === '--t2' ? '次要字' : '淡字') + '在 ' + bg + ' 上');
    need('--g12', '--bubble-mine', LIMIT.text, '你说的话（气泡里的字）'); need('--g12', '--accent-soft', LIMIT.text, '选中底上的字');
    need('--on-accent', '--accent', LIMIT.text, '主色按钮上的字');
    // 链接、选中的字：浅色用 --accent-text，深色很多处直接用 --accent 当字色
    const accentInk = theme === 'light' ? '--accent-text' : '--accent';
    for (const bg of ['--layer', '--card', '--accent-soft']) need(accentInk, bg, LIMIT.text, '主色当字在 ' + bg + ' 上');
    // 每种配色都以按下时实际叠出的字色检查对比度。
    {
      const fg = c('--on-accent'), bg = c('--accent-press');
      if (fg && bg && contrast(over(fg, bg, PRESS_ALPHA), bg) < LIMIT.text) out.push(tag + ' 按住主色按钮时的字 对比度 ' + contrast(over(fg, bg, PRESS_ALPHA), bg).toFixed(2) + '，不到 ' + LIMIT.text);
    }
    need('--on-spark', '--spark', LIMIT.text, '点缀色（发送键）上的记号'); need('--spark', '--card', LIMIT.mark, '点缀色（播放头、选中片段）在卡片上');
    need('--on-quota', '--quota', LIMIT.text, '「额度用完」标上的字'); need('--busy', '--layer', LIMIT.mark, '「在干活」的小圈'); need('--quota', '--layer', LIMIT.mark, '「额度用完」的标');
    need('--on-busy', '--busy', LIMIT.mark, '「在干活」的底上的记号');
    need('--busy-text', '--busy-soft', LIMIT.text, '「在干活」淡底上的字'); need('--quota-text', '--quota-soft', LIMIT.text, '「额度用完」淡底上的字');
    for (const bg of ['--layer', '--card', '--mica']) { need('--busy-text', bg, LIMIT.text, '「在干活」的字在 ' + bg + ' 上'); need('--quota-text', bg, LIMIT.text, '「额度用完」的字在 ' + bg + ' 上'); }
    need('--busy-deep', '#ffffff', LIMIT.mark, '头像白色小泡里「在干活」的记号'); need('--quota-deep', '#ffffff', LIMIT.mark, '头像白色小泡里「额度用完」的记号');
    // 状态色：两两分得开，每一个都不像主色；当字用的那几个也一样（和主色当字时比）
    for (const [set, acc, what] of [[STATUS, c('--accent'), ''], [STATUS_TEXT, c(accentInk), '（当字用）']]) {
      const sc = set.map(([n, k]) => [n, c(k)]);
      for (let i = 0; i < sc.length; i++) {
        if (!sc[i][1]) { out.push(tag + ' ' + sc[i][0] + what + ' 不是实色'); continue; }
        if (deltaE(sc[i][1], acc) < LIMIT.accent) out.push(tag + ' ' + sc[i][0] + what + '和主色太像（差 ' + deltaE(sc[i][1], acc).toFixed(3) + '）');
        for (let j = i + 1; j < sc.length; j++) if (sc[j][1] && deltaE(sc[i][1], sc[j][1]) < LIMIT.status) out.push(tag + ' ' + sc[i][0] + '和' + sc[j][0] + what + '太像（差 ' + deltaE(sc[i][1], sc[j][1]).toFixed(3) + '）');
      }
    }
  }
  // 几套之间要一眼分得出：主色、你说的话的气泡，两两都不能太像
  for (const theme of ['light', 'dark']) for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) {
    const a = built[list[i].id], z = built[list[j].id]; if (!a || !z) continue;
    if ((list[i].sameAccent || []).includes(list[j].id) || (list[j].sameAccent || []).includes(list[i].id)) continue;   // 调色灰和小薇故意用同一个紫：底色一眼分得开，主色不用再分开
    for (const k of ['--accent', '--bubble-mine']) {
      const x = solid(a[theme][k], a[theme], base[theme]), y = solid(z[theme][k], z[theme], base[theme]);
      if (x && y && deltaE(x, y) < (k === '--accent' ? LIMIT.apart : LIMIT.bubble)) out.push(list[i].name + '和' + list[j].name + '的' + (k === '--accent' ? '主色' : '你说的话的气泡') + (theme === 'light' ? '（浅色）' : '（深色）') + '太像（差 ' + deltaE(x, y).toFixed(3) + '）');
    }
  }
  return out;
}
// base.css 里两份变量块：浅色（:root）和深色（:root[data-theme="dark"]，深色块没写的沿用浅色）
function baseVars(text) {
  const bs = blocks(text), light = Object.assign({}, ...bs.filter(x => x.sel === ':root').map(x => x.vars));
  return {light, dark: Object.assign({}, light, ...bs.filter(x => x.sel === ':root[data-theme="dark"]').map(x => x.vars))};
}

module.exports = {VARS, RECIPE, FIXED, STATUS, STATUS_TEXT, LIMIT, PRESS_ALPHA, build, css, blocks, decls, baseVars, solid, problems, levels, hexOf, lchOf, rgbOf, contrast, deltaE, over, OUT};

if (require.main === module) {
  const want = css(), base = baseVars(fs.readFileSync(path.join(__dirname, 'ui', 'base.css'), 'utf8')), built = build();
  const bad = problems(built, base);
  if (process.argv.includes('--check')) {
    const have = fs.existsSync(OUT) ? fs.readFileSync(OUT, 'utf8').replace(/\r\n/g, '\n') : '';
    if (have !== want) bad.unshift('ui/palettes.css 不是照现在的参数算出来的：跑 node palette-css.cjs 重写');
  } else fs.writeFileSync(OUT, want);
  for (const p of PAL.LIST) for (const theme of ['light', 'dark']) {
    const v = built[p.id][theme], b = base[theme], c = k => solid(v[k] != null ? v[k] : b[k], v, b);
    const ds = STATUS.map(([n, k]) => [n, deltaE(c(k), c('--accent'))]).sort((x, y) => x[1] - y[1])[0];
    console.log(p.name, theme === 'light' ? '浅色' : '深色', '主色', c('--accent'), '气泡', c('--bubble-mine'), '在干活', c('--busy'), '额度', c('--quota'),
      '| 淡字/卡片', contrast(c('--t3'), c('--card')).toFixed(2), '按钮字', contrast(c('--on-accent'), c('--accent')).toFixed(2),
      '按住', contrast(over(c('--on-accent'), c('--accent-press'), PRESS_ALPHA), c('--accent-press')).toFixed(2), '| 离主色最近的状态', ds[0], ds[1].toFixed(3));
  }
  if (bad.length) { console.log('\n不过的：\n' + bad.join('\n')); process.exitCode = 1; } else console.log('\n每一套都过了。');
}
