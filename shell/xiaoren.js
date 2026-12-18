/* 干活的小人：三种形象（甲 小屏、乙 团子、丙 一字眼）共用一张状态表和一套动作。
   全部是自己写的 SVG 和 CSS 动画：只动 transform 和 opacity，不动路径、滤镜、遮罩；
   看不见的小人暂停；加了 xr-freeze 时全部停在代表姿势。
   shell 版不跟系统的「少动画」走（小人要一直会动，停不停由软件里的开关管）。
   颜色只走变量：身体 --xr-body，眼睛和屏幕内容 --xr-hole（等于小人所在底色），道具 --xr-prop，状态色用页面已有的 --caution / --crit / --ok。 */
(function () {
  // 旧记录里对用户的旧叫法只按指纹认（FNV-1a，32 位），字本身不写进软件
  function oldOwner(w) { var x = 2166136261; for (var i = 0; i < w.length; i++) x = Math.imul(x ^ w.charCodeAt(i), 16777619) >>> 0; return x === 2486622496; }
  var S = [
    // k, 组, 名字, 一句话（给总览和切换器用）, 眼睛, 身体动作, 道具
    ['read',   '干活', '读文件',   '眼睛一行行扫', 'down',  'breathe', 'read'],
    ['write',  '干活', '写文件',   '笔在走，线在长', 'down',  'breathe', 'write'],
    ['cmd',    '干活', '跑命令',   '光标在闪', 'down',  'breathe', 'cmd'],
    ['look',   '干活', '看画面',   '盯着那一帧', 'focus', 'breathe', 'look'],
    ['listen', '干活', '听声音',   '闭眼歪头听', 'calm',  'tilt',    'listen'],
    ['render', '干活', '渲染',     '等进度转完', 'focus', 'breathe', 'render'],
    ['check',  '过程', '交了在查', '软件在查它交的东西', 'side', 'breathe', 'check'],
    ['redo',   '过程', '被打回重做', '抖一下，接着改', 'squint', 'shake', 'redo'],
    ['quiet',  '过程', '很久没动静', '半睁眼，慢慢晃', 'half', 'sway', 'quiet'],
    ['you',    '等',   '等你',     '看着你，隔一会儿跳一下', 'you', 'hop', 'you'],
    ['peer',   '等',   '等同伴',   '看向旁边，不打扰你', 'side', 'breathe', 'peer'],
    ['done',   '结束', '做完',     '笑一下就停', 'happy', 'bounce', 'done'],
    ['unfin',  '结束', '没做完',   '低头，停住', 'sad', 'slump', 'unfin'],
    ['quota',  '结束', '额度用完',   '没电，瘫住', 'flat', 'drain', 'quota'],
    ['blocked','结束', '被拦',     '往后一仰，停住', 'wide', 'lean', 'blocked'],
    ['broken', '结束', '断了',     '变灰，插头掉了', 'x', 'ghost', 'broken'],
    ['none',   '其他', '还没有状态', '只认人，不说状态', 'open', 'still', 'none']
  ];
  /* 小头像只分几类，角标一眼分开：干活、等你、等同伴、卡住或出事、撞额度、做完（撞额度单分一类，颜色和软件别处的「额度用完」一样，不和出事同一个红） */
  var CAT = { read: 'work', write: 'work', cmd: 'work', look: 'work', listen: 'work', render: 'work', check: 'work', redo: 'work',
    you: 'you', peer: 'peer', quiet: 'stuck', unfin: 'stuck', quota: 'quota', blocked: 'stuck', broken: 'stuck', done: 'done', none: '' };
  var CATN = { work: '在干活', you: '等你', peer: '等同伴', stuck: '卡住了', quota: '额度用完', done: '做完' };
  var STATES = S.map(function (a) { return { k: a[0], g: a[1], n: a[2], d: a[3], eye: a[4], mv: a[5], prop: a[6] }; });
  var BY = {}; STATES.forEach(function (s) { BY[s.k] = s; });
  var LOOP_ENDS = { done: 1, unfin: 1, quota: 1, blocked: 1, broken: 1 };

  /* ---------- 三种身体 ---------- */
  var DIRS = {
    A: { n: '小屏', d: '一块会表情的小屏，干的活直接显示在屏上',
      body: '<rect x="3" y="5" width="42" height="31" rx="8"/>',
      seat: '<rect x="20.5" y="35" width="7" height="4.5" rx="1"/><rect x="13" y="39" width="22" height="4.4" rx="2.2"/>',
      eyes: [[18, 14], [30, 14]], r: 2.6, slot: [8, 20.5, 32, 13], pivot: '50% 87.5%', ey: '29%', top: [24, 5, 21] },
    B: { n: '团子', d: '一团软软的墨，道具放在手边',
      body: '<path d="M2 37.5C2 25.5 9 16.5 17.8 16.5C26.6 16.5 33.6 25.5 33.6 37.5C33.6 40.2 32 42 29.4 42H6.2C3.6 42 2 40.2 2 37.5Z"/>',
      seat: '<rect x="6" y="40.4" width="23.6" height="3.6" rx="1.8"/>',
      eyes: [[13, 28.5], [22.6, 28.5]], r: 2.3, slot: [32.5, 27, 16, 16], pivot: '37% 87.5%', ey: '59%', top: [17.8, 16.5, 12] },
    C: { n: '一字眼', d: '高个子，一条眼缝里的光点表达状态',
      body: '<rect x="7" y="4" width="22" height="38" rx="11"/>',
      seat: '<rect x="7" y="26" width="22" height="5" /><rect x="10" y="41" width="16" height="3.4" rx="1.7"/>',
      visor: [18, 17], slot: [31, 27, 16, 16], pivot: '37.5% 89.6%', ey: '35%', top: [18, 4, 11] }
  };

  /* ---------- 眼睛 ---------- */
  function circ(x, y, rx, ry) { return '<ellipse cx="' + x + '" cy="' + y + '" rx="' + rx + '" ry="' + ry + '"/>'; }
  function arcEye(x, y, w, up, sw) { // up=true 是 ∩（笑），false 是 ∪（垂）
    var dy = up ? -w * 0.55 : w * 0.55;
    return '<path d="M' + (x - w) + ' ' + y + 'Q' + x + ' ' + (y + dy * 2 - (up ? 0 : 0)) + ' ' + (x + w) + ' ' + y + '" fill="none" stroke="var(--xr-hole)" stroke-width="' + sw + '" stroke-linecap="round"/>';
  }
  function eyesRound(D, v) {
    var r = D.r, out = '';
    D.eyes.forEach(function (e, i) {
      var x = e[0], y = e[1];
      switch (v) {
        case 'down': out += circ(x, y + 1.8, r, r * 0.78); break;
        case 'focus': out += circ(x + (D.slot[0] > 20 ? 1.6 : 0), y + 1.6, r * 0.95, r * 0.95); break;
        case 'side': out += circ(x + 2, y, r, r); break;
        case 'you': out += circ(x, y, r * 1.22, r * 1.22); break;
        case 'half': out += circ(x, y + 0.6, r * 1.05, r * 0.42); break;
        case 'squint': out += circ(x, y + 0.4, r * 1.05, r * 0.6); break;
        case 'wide': out += circ(x, y - 0.4, r * 1.3, r * 1.3); break;
        case 'happy': out += arcEye(x, y + 1, r * 1.05, true, 1.7); break;
        case 'calm': out += arcEye(x, y, r * 1.05, false, 1.6); break;
        case 'sad': out += '<ellipse cx="' + x + '" cy="' + (y + 2) + '" rx="' + (r * 1.05) + '" ry="' + (r * 0.5) + '" transform="rotate(' + (i ? 16 : -16) + ' ' + x + ' ' + (y + 2) + ')"/>'; break;
        case 'flat': out += '<rect x="' + (x - r) + '" y="' + (y + 0.6) + '" width="' + (r * 2) + '" height="1.6" rx=".8"/>'; break;
        case 'x': out += '<path d="M' + (x - r * .8) + ' ' + (y - r * .8) + 'L' + (x + r * .8) + ' ' + (y + r * .8) + 'M' + (x + r * .8) + ' ' + (y - r * .8) + 'L' + (x - r * .8) + ' ' + (y + r * .8) + '" stroke="var(--xr-hole)" stroke-width="1.6" stroke-linecap="round" fill="none"/>'; break;
        default: out += circ(x, y, r, r);
      }
    });
    return out;
  }
  function eyesVisor(D, v) {
    var cx = D.visor[0], cy = D.visor[1], w = 15, h = 5.4, px = 0, py = 0, pw = 4, ph = 3.2, vis = '', pup = true;
    switch (v) {
      case 'down': py = 0.9; h = 4.6; break;
      case 'focus': px = 3.6; py = 0.6; break;
      case 'side': px = 4.4; break;
      case 'you': pw = 6; ph = 3.8; h = 6.2; break;
      case 'half': h = 2.4; ph = 1.4; break;
      case 'squint': h = 3.4; ph = 2; pw = 5; break;
      case 'wide': h = 8; ph = 2.6; pw = 3; break;
      case 'happy': return '<path d="M' + (cx - 6) + ' ' + (cy + 1.6) + 'Q' + cx + ' ' + (cy - 4.2) + ' ' + (cx + 6) + ' ' + (cy + 1.6) + '" fill="none" stroke="var(--xr-hole)" stroke-width="2.4" stroke-linecap="round"/>';
      case 'calm': return '<path d="M' + (cx - 6) + ' ' + (cy - 0.6) + 'Q' + cx + ' ' + (cy + 3.2) + ' ' + (cx + 6) + ' ' + (cy - 0.6) + '" fill="none" stroke="var(--xr-hole)" stroke-width="2" stroke-linecap="round"/>';
      case 'sad': return '<path d="M' + (cx - 6) + ' ' + (cy + 3) + 'Q' + cx + ' ' + (cy - 0.4) + ' ' + (cx + 6) + ' ' + (cy + 3) + '" fill="none" stroke="var(--xr-hole)" stroke-width="2" stroke-linecap="round"/>';
      case 'flat': return '<rect x="' + (cx - 6.5) + '" y="' + (cy + 0.4) + '" width="13" height="1.6" rx=".8"/>';
      case 'x': return '<path d="M' + (cx - 5.5) + ' ' + (cy - 2) + 'l3.4 3.4m0-3.4l-3.4 3.4M' + (cx + 2.1) + ' ' + (cy - 2) + 'l3.4 3.4m0-3.4l-3.4 3.4" stroke="var(--xr-hole)" stroke-width="1.5" stroke-linecap="round" fill="none"/>';
    }
    vis = '<rect x="' + (cx - w / 2) + '" y="' + (cy - h / 2) + '" width="' + w + '" height="' + h + '" rx="' + (h / 2) + '"/>';
    if (pup) vis += '<rect class="pupil" x="' + (cx + px - pw / 2) + '" y="' + (cy + py - ph / 2) + '" width="' + pw + '" height="' + ph + '" rx="' + Math.min(pw, ph) / 2 + '" fill="var(--xr-body)"/>';
    return vis;
  }

  /* ---------- 道具（16×16 的小格子里画，甲放在屏幕下半，乙丙放在右下手边） ---------- */
  var L = 'fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"';
  function prop(k, img) {
    switch (k) {
      case 'read': return '<rect x="2.5" y="1.5" width="11" height="13" rx="1.6" ' + L + '/><g class="xr-lines" ' + L + '><path d="M5 5.2h6M5 8h6M5 10.8h4"/></g>';
      case 'write': return '<rect x="1.5" y="2.5" width="10" height="12" rx="1.6" ' + L + '/><path class="xr-ink" d="M3.8 11.2h5" ' + L + '/><g class="xr-pen"><path d="M9.5 10.4L14.6 3.6l1.2 1-5.1 6.8-1.6.6z" fill="currentColor"/></g>';
      case 'cmd': return '<rect x="1" y="2" width="14" height="12" rx="2.2" ' + L + '/><path d="M4 6.2l2.4 1.9L4 10" ' + L + '/><rect class="xr-cur" x="8" y="9.4" width="4" height="1.6" rx=".6" fill="currentColor"/>';
      case 'look':
        return (img ? '<clipPath id="xrc' + (++uid) + '"><rect x="1" y="3" width="14" height="10" rx="1.6"/></clipPath><image href="' + img + '" x="1" y="3" width="14" height="10" preserveAspectRatio="xMidYMid slice" clip-path="url(#xrc' + uid + ')"/>' :
          '<path d="M3 11l3.2-3.6 2.4 2.4 1.6-1.6L13 11" ' + L + '/><circle cx="11" cy="6" r="1.1" fill="currentColor"/>') +
          '<rect x="1" y="3" width="14" height="10" rx="1.6" ' + L + '/>';
      case 'listen': return '<g class="xr-bars" fill="currentColor"><rect x="1.6" y="5.5" width="2" height="5" rx="1"/><rect x="5.3" y="3" width="2" height="10" rx="1"/><rect x="9" y="4.5" width="2" height="7" rx="1"/><rect x="12.7" y="6.2" width="2" height="3.6" rx="1"/></g>';
      case 'render': return '<circle cx="8" cy="8" r="5.8" ' + L + ' opacity=".3"/><g class="xr-spin"><path d="M8 2.2a5.8 5.8 0 0 1 5.8 5.8" ' + L + '/></g>';
      case 'check': return '<rect x="1.5" y="1.5" width="10" height="13" rx="1.6" ' + L + '/><path d="M4 5.5l1 1 2-2M4 10l1 1 2-2" ' + L + '/><g class="xr-mag"><circle cx="11" cy="9.5" r="2.6" ' + L + '/><path d="M12.9 11.4l2 2" ' + L + '/></g>';
      case 'redo': return '<g class="xr-spin-slow"><path d="M13.2 8.4A5.3 5.3 0 1 1 11.6 4.2" ' + L + '/><path d="M12.2 1.6l.2 3.2-3.1.4" ' + L + '/></g>';
      case 'quiet': return '<g fill="currentColor"><circle class="xr-d1" cx="3.5" cy="9" r="1.4"/><circle class="xr-d2" cx="8" cy="9" r="1.4"/><circle class="xr-d3" cx="12.5" cy="9" r="1.4"/></g>';
      case 'you': return '<path d="M3.2 1.5h9.6a2.2 2.2 0 0 1 2.2 2.2v5.6a2.2 2.2 0 0 1-2.2 2.2H7.4L4 14.4v-2.9h-.8A2.2 2.2 0 0 1 1 9.3V3.7a2.2 2.2 0 0 1 2.2-2.2z" fill="var(--caution)"/><path d="M6.4 4.9a1.7 1.7 0 1 1 2.4 1.5c-.6.3-.8.6-.8 1.2" fill="none" stroke="var(--xr-on-caution)" stroke-width="1.5" stroke-linecap="round"/><circle cx="8" cy="9.6" r=".9" fill="var(--xr-on-caution)"/>';
      case 'peer': return '<path d="M3.2 2.5h9.6a2.2 2.2 0 0 1 2.2 2.2v4.6a2.2 2.2 0 0 1-2.2 2.2H7.4L4 14.4v-2.9h-.8A2.2 2.2 0 0 1 1 9.3V4.7a2.2 2.2 0 0 1 2.2-2.2z" ' + L + '/><g fill="currentColor"><circle class="xr-d1" cx="4.9" cy="7" r=".95"/><circle class="xr-d2" cx="8" cy="7" r=".95"/><circle class="xr-d3" cx="11.1" cy="7" r=".95"/></g>';
      case 'done': return '<path d="M2.5 8.6l3.6 3.6L13.8 4.4" fill="none" stroke="var(--ok)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>';
      case 'unfin': return '<circle cx="8" cy="8" r="5.8" ' + L + '/><path d="M8 2.2a5.8 5.8 0 0 0 0 11.6z" fill="currentColor"/>';
      case 'quota': return '<rect x="1" y="4.5" width="12.4" height="7.4" rx="1.8" ' + L + '/><rect x="14.2" y="6.7" width="1.6" height="3" rx=".7" fill="currentColor"/><rect x="2.8" y="6.3" width="1.8" height="3.8" rx=".5" fill="var(--crit)"/>';
      case 'blocked': return '<circle cx="8" cy="8" r="6.2" fill="none" stroke="var(--crit)" stroke-width="1.8"/><path d="M4.4 8h7.2" stroke="var(--crit)" stroke-width="2" stroke-linecap="round"/>';
      case 'broken': return '<path d="M1 12.5h3.2M9.2 4.2l2.4 2.4M7.6 5.8l2.4 2.4" ' + L + '/><path d="M8.6 6.6l3.4 3.4-1.8 1.8a2.4 2.4 0 0 1-3.4 0l0 0a2.4 2.4 0 0 1 0-3.4z" fill="currentColor"/><path d="M6.8 11.6L5 13.2" ' + L + '/>';
    }
    return '';
  }

  /* 甲：屏上的内容。干活的六种画成横条，其余借用道具 */
  function screenStrip(k, img, D) {
    var x = D.slot[0], y = D.slot[1], w = D.slot[2], h = D.slot[3], H = 'stroke="var(--xr-hole)" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"';
    var cy = y + h / 2;
    switch (k) {
      case 'read': return '<clipPath id="xrc' + (++uid) + '"><rect x="' + x + '" y="' + y + '" width="' + w + '" height="' + h + '"/></clipPath><g clip-path="url(#xrc' + uid + ')"><g class="xr-scroll" ' + H + '>' +
        [0, 1, 2, 3, 4, 5].map(function (i) { var yy = y + 2.5 + i * 4, ww = [24, 17, 24, 17, 24, 17][i]; return '<path d="M' + (x + 3) + ' ' + yy + 'h' + ww + '"/>'; }).join('') + '</g></g>';
      case 'write': return '<path d="M' + (x + 3) + ' ' + (cy - 3) + 'h22" ' + H + ' opacity=".55"/><path class="xr-ink" d="M' + (x + 3) + ' ' + (cy + 2.6) + 'h18" ' + H + '/><rect class="xr-caret" x="' + (x + 22.5) + '" y="' + (cy + 0.2) + '" width="1.7" height="4.8" rx=".8" fill="var(--xr-hole)"/>';
      case 'cmd': return '<path d="M' + (x + 3) + ' ' + (cy - 2.6) + 'l2.8 2.6-2.8 2.6" ' + H + '/><path d="M' + (x + 9) + ' ' + cy + 'h10" ' + H + ' opacity=".55"/><rect class="xr-cur" x="' + (x + 21) + '" y="' + (cy + 1.4) + '" width="5" height="1.9" rx=".7" fill="var(--xr-hole)"/>';
      case 'listen': return '<g class="xr-bars" fill="var(--xr-hole)">' + [3, 7, 10, 6, 9, 4, 8, 5].map(function (hh, i) { return '<rect x="' + (x + 3 + i * 3.4) + '" y="' + (cy - hh / 2) + '" width="1.9" height="' + hh + '" rx=".95"/>'; }).join('') + '</g>';
      case 'render': return '<rect x="' + (x + 3) + '" y="' + (cy - 1.5) + '" width="' + (w - 6) + '" height="3" rx="1.5" fill="var(--xr-hole)" opacity=".3"/><rect class="xr-fill" x="' + (x + 3) + '" y="' + (cy - 1.5) + '" width="' + (w - 6) + '" height="3" rx="1.5" fill="var(--xr-hole)"/>';
      case 'look':
        var fx = x + 6, fy = y + 0.8, fw = w - 12, fh = h - 1.6;
        return (img ? '<clipPath id="xrc' + (++uid) + '"><rect x="' + fx + '" y="' + fy + '" width="' + fw + '" height="' + fh + '" rx="1.4"/></clipPath><image href="' + img + '" x="' + fx + '" y="' + fy + '" width="' + fw + '" height="' + fh + '" preserveAspectRatio="xMidYMid slice" clip-path="url(#xrc' + uid + ')"/>' :
          '<rect x="' + fx + '" y="' + fy + '" width="' + fw + '" height="' + fh + '" rx="1.4" fill="var(--xr-hole)" opacity=".85"/><path d="M' + (fx + 2) + ' ' + (fy + fh - 2) + 'l4-4 3 3 2-2 4 3" stroke="var(--xr-body)" stroke-width="1.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>');
    }
    // 其余状态：道具缩到屏中间
    var s = 0.8, px = x + w / 2 - 8 * s, py = y + h / 2 - 8 * s;
    return '<g transform="translate(' + px + ' ' + py + ') scale(' + s + ')" style="color:var(--xr-hole)" stroke-width="1.9">' + prop(k, img).replace(/stroke="currentColor"/g, 'stroke="currentColor" stroke-width="2"') + '</g>';
  }

  function badge(c) {
    if (!c) return '';
    // 在干活、额度用完跟着配色（--busy、--quota，ui/palettes.css）；单独用这个文件、页面没给这两个变量时退回主色和红
    var F = { work: 'var(--busy,var(--accent))', you: 'var(--caution)', peer: 'var(--t3)', stuck: 'var(--crit)', quota: 'var(--quota,var(--crit))', done: 'var(--ok)' }[c];
    var G = { work: 'var(--on-busy,var(--on-accent))', you: 'var(--xr-on-caution)', peer: 'var(--xr-hole)', stuck: 'var(--on-crit)', quota: 'var(--on-quota,var(--on-crit))', done: 'var(--on-ok)' }[c];
    var S = 'fill="none" stroke="' + G + '" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"';
    var g = {
      work: '<path d="M39 34.6a4.4 4.4 0 1 1-4.4 4.4" ' + S + '/>',
      you: '<path d="M36.9 37.2a2.2 2.2 0 1 1 3.1 2c-.7.3-1 .8-1 1.5" ' + S + '/><circle cx="39" cy="43.4" r="1.15" fill="' + G + '"/>',
      peer: '<circle cx="35.4" cy="39" r="1.25" fill="' + G + '"/><circle cx="39" cy="39" r="1.25" fill="' + G + '"/><circle cx="42.6" cy="39" r="1.25" fill="' + G + '"/>',
      stuck: '<path d="M39 34.8v4.6" ' + S + '/><circle cx="39" cy="43" r="1.25" fill="' + G + '"/>',
      quota: '<path d="M39 34.8v4.6" ' + S + '/><circle cx="39" cy="43" r="1.25" fill="' + G + '"/>',
      done: '<path d="M35.2 39.2l2.6 2.6 5-5" ' + S + '/>'
    }[c];
    return '<g class="xr-badge"><circle cx="39" cy="39" r="8.6" fill="' + F + '" stroke="var(--xr-hole)" stroke-width="2.6" paint-order="stroke"/>' + g + '</g>';
  }
  function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
  /* 身份色：名字固定对应一种颜色（同一个名字永远同一种）。Viola 不上色，用身体本色。
     页面如果知道全部席位，可以用 XR.seats(名字数组) 按顺序分，保证不撞色 */
  /* 五种身份色都避开状态色（青是在干活、琥珀是等你、红是出事、绿是做完）；和五种配件组合，25 位以内不重复 */
  var PAL = ['--xr-id1', '--xr-id2', '--xr-id3', '--xr-id4', '--xr-id5'];
  var FIXED = {};
  function slot(name) { // 第几号身份；Viola 是 -1
    if (!name || name === 'viola' || name === '总导演') return -1;
    if (FIXED[name] != null) return FIXED[name];
    var h = 0; for (var i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
    return h % 25;
  }
  function seatColor(name) { var s = slot(name); return s < 0 ? 'var(--xr-body)' : 'var(' + PAL[(s + Math.floor(s / 5)) % 5] + ')'; }
  function seatIdx(name) { var s = slot(name); return s < 0 ? -1 : s % 5; }
  /* 头顶配件：天线、两只耳朵、帽檐、两根触角、发髻。五种轮廓不一样，色弱也分得开 */
  function acc(j, T) {
    var x = T[0], y = T[1], w = T[2];
    switch (j) {
      case 0: return '<rect x="' + (x - 1.1) + '" y="' + (y - 5.5) + '" width="2.2" height="6.5" rx="1.1"/><circle cx="' + x + '" cy="' + (y - 7) + '" r="3"/>';
      case 1: var a = w * 0.52; return '<path d="M' + (x - a - 4.5) + ' ' + (y + 3.2) + 'L' + (x - a - 1.8) + ' ' + (y - 5.6) + 'L' + (x - a + 4.2) + ' ' + (y + 1.6) + 'Z"/><path d="M' + (x + a + 4.5) + ' ' + (y + 3.2) + 'L' + (x + a + 1.8) + ' ' + (y - 5.6) + 'L' + (x + a - 4.2) + ' ' + (y + 1.6) + 'Z"/>';
      case 2: var b = Math.min(w * 0.8, 15); return '<rect x="' + (x - b) + '" y="' + (y - 4.2) + '" width="' + (b * 2) + '" height="5.4" rx="2.7"/><rect x="' + (x - b * 0.45) + '" y="' + (y - 7.6) + '" width="' + (b * 0.9) + '" height="5" rx="2.5"/>';
      case 3: var c = w * 0.36; return '<path d="M' + (x - c) + ' ' + (y + 1) + 'L' + (x - c - 3.8) + ' ' + (y - 5.2) + 'M' + (x + c) + ' ' + (y + 1) + 'L' + (x + c + 3.8) + ' ' + (y - 5.2) + '" stroke="var(--seat)" stroke-width="2.2" stroke-linecap="round"/><circle cx="' + (x - c - 4.2) + '" cy="' + (y - 6) + '" r="2.3"/><circle cx="' + (x + c + 4.2) + '" cy="' + (y - 6) + '" r="2.3"/>';
      case 4: return '<circle cx="' + (x + w * 0.42) + '" cy="' + (y - 1.6) + '" r="4.4"/><circle cx="' + (x + w * 0.42 + 4.2) + '" cy="' + (y - 5.2) + '" r="2"/>';
    }
    return '';
  }
  var NEXT = 0;
  /* seats：按给定顺序重排（页面知道全部席位时用，比如 shell 的 value.seats）。addSeats：只给新名字往后排，已有的不动 */
  function seats(names) { FIXED = {}; NEXT = 0; addSeats(names); }
  function addSeats(names) { names.forEach(function (n) { if (slot(n) >= 0 && FIXED[n] == null) FIXED[n] = (NEXT++) % 25; }); }
  /* 核心给的状态文字（events.summary 的 line）换成小人状态。只认文字，不推算 */
  /* shell 版：fromLine 另外认核心 state 的 line（并入 shell 时加的）。
     核心 events.DOING 的四个固定说法；「在用工具 名字 路径」再按名字和路径认；都认不出的是模型在说话 */
  var DOING = [['在看画面', 'look'], ['在写文件', 'write'], ['在读文件', 'read'], ['在运行命令', 'cmd'], ['在听', 'listen'], ['在渲染', 'render']];
  var TOOLS = [[/image|media|frame|screenshot|\.(png|jpe?g|webp)\b/i, 'look'], [/audio|listen|asr|\.(wav|mp3|m4a|flac)\b/i, 'listen'], [/render|ffmpeg|nvenc|qsv/i, 'render'],
    [/\b(write|edit|replace|patch|save|str_replace)\b/i, 'write'], [/\b(shell|bash|command|run|exec|python|npm|node)\b/i, 'cmd'], [/\b(read|cat|grep|glob|ls|find|open)\b/i, 'read']];
  var WORK = { read: 1, write: 1, cmd: 1, look: 1, listen: 1, render: 1 };
  /* shell 版：页面现在传核心状态码拼成的「码:细分」（见 shell/chat.js 的 stateToken），直接按码画，不解析文字。
     细分认不出的动作按核心约定当 tool 处理。下面的文字解析只留给旧数据和原件的测试。 */
  var ENDS = { done: 'done', unfinished: 'unfin', quota: 'quota', blocked: 'blocked', broken: 'broken' };
  var ACTS = { look: 'look', write: 'write', read: 'read', run: 'cmd', tool: 'cmd' };
  function fromCode(code, sub, prev) {
    if (code === 'idle') return 'none';
    if (code === 'ended') return ENDS[sub] || 'none';
    if (code === 'waiting') return sub === 'owner' ? 'you' : sub === 'desk' ? 'cmd' : 'peer';
    if (code === 'checking') return 'check';
    if (code === 'fixing') return 'redo';
    if (sub === 'quiet') return 'quiet';
    if (sub === '') return WORK[prev] ? prev : 'read';
    if (sub === 'say') return WORK[prev] ? prev : 'write';
    return ACTS[sub] || 'cmd';
  }
  function fromLine(line, prev) {
    line = String(line || '');
    var t = line.match(/^(idle|starting|working|checking|fixing|waiting|ended)(?::([^\s:]*))?$/);
    if (t) return fromCode(t[1], t[2] || '', prev);
    if (!line || line.indexOf('核心还没提供') === 0 || line.indexOf('空闲') === 0) return 'none';
    var ends = [['做完', 'done'], ['没做完', 'unfin'], ['额度用完', 'quota'], ['撞额度', 'quota'], ['被拦', 'blocked'], ['断了', 'broken']];   // 撞额度：旧记录里的说法，照样认
    for (var i = 0; i < ends.length; i++) if (line.indexOf(ends[i][0]) === 0) return ends[i][1];
    if (line.indexOf('在等答复') === 0) {
      var w = line.match(/^在等答复（等 ([^）]*)）/), who = w ? w[1].split(/[、,，\s]+/) : [];
      return who.indexOf('owner') >= 0 || who.indexOf('用户') >= 0 || who.some(oldOwner) ? 'you' : 'peer';
    }
    /* 核心 state 现在给的说法（shell 收到的就是这种）：「在等你的答复」「在等Viola、你的答复」。「你」是核心在屏幕上对用户本人的称呼。
       上面那种旧格式「在等答复（等 ……）」里是核心对模型的叫法：新旧记录的叫法都认 */
    var w2 = line.match(/^在等(.+?)的答复/);
    if (w2) { var who2 = w2[1].split(/[、,，\s]+/); return who2.indexOf('你') >= 0 || who2.indexOf('owner') >= 0 || who2.indexOf('用户') >= 0 || who2.some(oldOwner) ? 'you' : 'peer'; }
    if (line.indexOf('被打回') === 0) return 'redo';
    if (line.indexOf('在检查交付') === 0) return 'check';
    if (line.indexOf('在干活') === 0 || line.indexOf('准备中') === 0) {
      var q = line.match(/已 (\d+) 秒没有新动静$/); if (q && +q[1] >= 300) return 'quiet';
      var m = line.match(/最近：([\s\S]*?)，已 \d+ 秒没有新动静$/), d = m ? m[1] : '';
      /* 核心 state 的说法：「在干活，在写文件 x」，逗号后面就是在做的事，没有轮次和秒数 */
      if (!m && !/第 \d+ 轮/.test(line)) { var c = line.indexOf('，'); d = c > 0 ? line.slice(c + 1) : ''; }
      for (var j = 0; j < DOING.length; j++) if (d.indexOf(DOING[j][0]) === 0) return DOING[j][1];
      if (d.indexOf('在用工具') === 0) { for (var x = 0; x < TOOLS.length; x++) if (TOOLS[x][0].test(d)) return TOOLS[x][1]; return 'cmd'; }
      return WORK[prev] ? prev : (d ? 'write' : 'read');
    }
    return 'none';
  }

  var uid = 0;
  /* 生成一个小人。opts: size（像素）、img（看画面时屏上那一帧）、i（序号，用来错开节奏）、title */
  function svg(dir, k, opts) {
    opts = opts || {};
    var D = DIRS[dir], st = BY[k] || BY.none, size = opts.size || 44, i = opts.i || 0, small = size <= 32;
    k = st.k;
    var eyes = D.visor ? eyesVisor(D, st.eye) : eyesRound(D, st.eye);
    var stage;
    if (dir === 'A') stage = '<g class="xr-prop xr-onscreen">' + screenStrip(st.prop, opts.img, D) + '</g>';
    else stage = '<g class="xr-prop" style="color:var(--xr-prop)" transform="translate(' + D.slot[0] + ' ' + D.slot[1] + ')" stroke-width="1.6">' + prop(st.prop, opts.img) + '</g>';
    if (small) stage = '';
    var delay = -((i * 1.37) % 5).toFixed(2), VB = '<svg class="xr-l" viewBox="0 0 48 48" aria-hidden="true">';
    return '<span data-unit class="xr xr-' + dir + ' xs-' + k + ' xm-' + st.mv + (small ? ' xr-sm' : '') + (opts.still ? ' xr-still' : '') + '" style="width:' + size + 'px;height:' + size + 'px;--xd:' + delay + 's;--xo:' + D.pivot + ';--xe:' + D.ey + ';--seat:' + seatColor(opts.name) + '" role="img" aria-label="' + esc(opts.title || ((opts.name ? opts.name + '：' : '') + st.n)) + '">' +
      '<span class="xr-all"><span class="xr-bd">' + VB + '<g fill="var(--xr-body)">' + D.body + '</g><g fill="var(--seat)">' + D.seat + (seatIdx(opts.name) >= 0 ? acc(seatIdx(opts.name), D.top) : '') + '</g>' + (dir === 'A' ? stage : '') + '</svg>' +
      '<span class="xr-eyes">' + VB + '<g fill="var(--xr-hole)">' + eyes + '</g></svg></span></span>' +
      (dir === 'A' || small ? '' : VB + stage + '</svg>') + '</span>' + (small ? VB + badge(CAT[k]) + '</svg>' : '') + '</span>';
  }

  /* 动作。节奏都在 3 到 6 秒之间、幅度 1 到 3 个单位；每个小人用 --xd 错开起点，几个同时在动也不齐步走。 */
  /* 屏上和手边道具的小动画在 SVG 里面，浏览器每一帧都要重画；改成逐格跳（每秒 3 到 7 格），省一大半，小尺寸下看不出差别 */
  var CSS = [
    ':where(:root){--xr-body:#2a2925;--xr-hole:var(--card,#fff);--xr-prop:var(--t3,#63635e);--xr-on-caution:#fff;--xr-id1:#3b6cb4;--xr-id2:#7a56b8;--xr-id3:#b0488a;--xr-id4:#5f6e7c;--xr-id5:#8c6a4f}',
    '@media (prefers-color-scheme:dark){:where(:root:not([data-theme="light"])){--xr-body:#84837e;--xr-on-caution:#1e1606;--xr-id1:#79a1d8;--xr-id2:#a98bd8;--xr-id3:#d27fb2;--xr-id4:#96a2ad;--xr-id5:#bd9a7e}}',
    ':where(:root[data-theme="dark"]){--xr-body:#84837e;--xr-on-caution:#1e1606;--xr-id1:#79a1d8;--xr-id2:#a98bd8;--xr-id3:#d27fb2;--xr-id4:#96a2ad;--xr-id5:#bd9a7e}',
    '.xr{position:relative;display:block;flex:none}',
    '.xr .xr-all,.xr .xr-bd,.xr .xr-eyes,.xr .xr-l{position:absolute;left:0;top:0;width:100%;height:100%}',
    '.xr svg.xr-l{display:block;overflow:visible}',
    '.xr .xr-lines,.xr .xr-ink,.xr .xr-pen,.xr .xr-caret,.xr .xr-cur,.xr .xr-bars rect,.xr .xr-spin,.xr .xr-spin-slow,.xr .xr-fill,.xr .xr-mag,.xr .xr-scroll,.xr .xr-prop{transform-box:fill-box}',
    '.xr .xr-all,.xr .xr-bd{transform-origin:var(--xo)}',
    '.xr .xr-eyes{transform-origin:50% var(--xe)}',
    /* 眨眼：只有干活、过程、等的状态眨，结束的不眨 */
    '.xr:where(:not(.xs-done,.xs-unfin,.xs-quota,.xs-blocked,.xs-broken,.xs-listen)) .xr-eyes{animation:xr-blink 5.6s var(--xd) infinite}',
    '@keyframes xr-blink{0%,93%,100%{transform:scaleY(1)}96%{transform:scaleY(.12)}}',
    '.xm-breathe .xr-bd{animation:xr-breathe 4.4s ease-in-out var(--xd) infinite}',
    '@keyframes xr-breathe{0%,100%{transform:scale(1,1)}50%{transform:scale(1.012,.976)}}',
    '.xm-tilt .xr-all{animation:xr-tilt 4.8s ease-in-out var(--xd) infinite}',
    '@keyframes xr-tilt{0%,100%{transform:rotate(-5deg)}50%{transform:rotate(3deg)}}',
    '.xm-sway .xr-all{animation:xr-sway 6s ease-in-out var(--xd) infinite}',
    '@keyframes xr-sway{0%,100%{transform:rotate(-2deg)}50%{transform:rotate(2deg)}}',
    '.xm-hop .xr-all{animation:xr-hop 4.2s cubic-bezier(.3,.7,.4,1) infinite}',
    '@keyframes xr-hop{0%,62%,100%{transform:translateY(0)}70%{transform:translateY(-7.1%)}78%{transform:translateY(0)}84%{transform:translateY(-3.3%)}90%{transform:translateY(0)}}',
    '.xm-shake .xr-all{animation:xr-shake .6s ease-out 1}',
    '@keyframes xr-shake{0%,100%{transform:translateX(0)}20%{transform:translateX(-4.2%)}40%{transform:translateX(4.2%)}60%{transform:translateX(-2.5%)}80%{transform:translateX(1.7%)}}',
    '.xm-shake .xr-bd{animation:xr-breathe 4.4s ease-in-out .6s infinite}',
    '.xm-bounce .xr-all{animation:xr-bounce .7s cubic-bezier(.3,.7,.4,1) 1}',
    '@keyframes xr-bounce{0%{transform:translateY(0)}35%{transform:translateY(-6.2%)}70%{transform:translateY(1.2%)}100%{transform:translateY(0)}}',
    '.xm-slump .xr-bd{transform:translateY(2.5%) scale(1.02,.95)}',
    '.xm-drain .xr-bd{transform:scale(1.05,.9)}',
    '.xm-lean .xr-all{transform:rotate(-7deg)}',
    '.xm-ghost .xr-bd{opacity:.38}',
    /* 眼睛跟着活走 */
    '.xs-read .xr-eyes{animation:xr-scan 2.6s ease-in-out var(--xd) infinite}',
    '@keyframes xr-scan{0%,100%{transform:translateX(-3.3%)}45%{transform:translateX(3.3%)}50%{transform:translateX(3.3%) scaleY(.15)}55%{transform:translateX(3.3%)}}',
    '.xs-write .xr-eyes{animation:xr-follow 2.4s ease-in-out var(--xd) infinite}',
    '@keyframes xr-follow{0%,100%{transform:translateX(-2.1%)}70%{transform:translateX(2.5%)}}',
    '.xs-look .xr-eyes{animation:xr-sacc 4.6s steps(1) var(--xd) infinite}',
    '@keyframes xr-sacc{0%{transform:translate(0,0)}30%{transform:translate(1.7%,0.6%)}55%{transform:translate(-1%,0.8%)}80%{transform:translate(0.4%,-0.6%)}}',
    '.xs-peer .xr-eyes{animation:xr-peer 5s ease-in-out var(--xd) infinite}',
    '@keyframes xr-peer{0%,100%{transform:translateX(0)}50%{transform:translateX(2.1%)}}',
    /* 道具 */
    '.xr .xr-lines{animation:xr-fade 2.6s steps(4) var(--xd) infinite}',
    '@keyframes xr-fade{0%,100%{opacity:1}50%{opacity:.55}}',
    '.xr .xr-scroll{animation:xr-scroll 3.2s steps(8) var(--xd) infinite}',
    '@keyframes xr-scroll{from{transform:translateY(0)}to{transform:translateY(-8px)}}',
    '.xr .xr-ink{transform-origin:0 50%;animation:xr-ink 2.4s steps(9) var(--xd) infinite}',
    '@keyframes xr-ink{0%{transform:scaleX(.15)}80%,100%{transform:scaleX(1)}}',
    '.xr .xr-pen{animation:xr-pen 2.4s steps(9) var(--xd) infinite}',
    '@keyframes xr-pen{0%{transform:translateX(-5px)}80%,100%{transform:translateX(0)}}',
    '.xr .xr-caret{animation:xr-caret 2.4s steps(9) var(--xd) infinite}',
    '@keyframes xr-caret{0%{transform:translateX(-15px)}80%,100%{transform:translateX(0)}}',
    '.xr .xr-cur{animation:xr-cur 1.1s steps(1) infinite}',
    '@keyframes xr-cur{0%{opacity:1}50%{opacity:0}}',
    '.xr .xr-bars rect{transform-origin:50% 50%;animation:xr-bar 1.3s steps(5) infinite}',
    '.xr .xr-bars rect:nth-child(2n){animation-delay:-.45s}.xr .xr-bars rect:nth-child(3n){animation-delay:-.9s}',
    '@keyframes xr-bar{0%,100%{transform:scaleY(.45)}50%{transform:scaleY(1)}}',
    '.xr .xr-spin{transform-origin:0 100%;animation:xr-spin 1.8s steps(12) infinite}',
    '@keyframes xr-spin{to{transform:rotate(360deg)}}',
    '.xr .xr-spin-slow{transform-origin:50% 50%;animation:xr-spin 7s steps(24) infinite}',
    '.xr .xr-fill{transform-origin:0 50%;animation:xr-fillk 5s steps(16) var(--xd) infinite}',
    '@keyframes xr-fillk{0%{transform:scaleX(.08)}85%,100%{transform:scaleX(1)}}',
    '.xr .xr-mag{animation:xr-mag 3.4s steps(10) var(--xd) infinite}',
    '@keyframes xr-mag{0%,100%{transform:translate(-2px,-3.4px)}50%{transform:translate(0,0)}}',
    '.xr .xr-d1,.xr .xr-d2,.xr .xr-d3{animation:xr-dot 3.6s steps(6) infinite;opacity:.6}',
    '.xr .xr-d2{animation-delay:.6s}.xr .xr-d3{animation-delay:1.2s}',
    '@keyframes xr-dot{0%,60%,100%{opacity:.3}25%{opacity:.95}}',
    /* 停：看不见的、冻结的。shell 版不跟系统的「少动画」走：小人的动作就是状态，要一直会动；
       要停就在软件里关（页面给 <html> 加 xr-freeze）。 */
    '.xr-off .xr *,.xr-freeze .xr *,.xr.xr-off *{animation-play-state:paused!important}',
    '.xr-freeze .xr *,.xr.xr-still *{animation:none!important}',
    '.xm-still .xr-eyes{animation:none!important}'
  ].join('\n');

  function injectCSS() {
    if (document.getElementById('xr-css')) return;
    var s = document.createElement('style'); s.id = 'xr-css'; s.textContent = CSS; document.head.appendChild(s);
  }
  /* 看不见的小人暂停（滚出视口、被收起） */
  var io = ('IntersectionObserver' in window) ? new IntersectionObserver(function (es) {
    es.forEach(function (e) { e.target.classList.toggle('xr-off', !e.isIntersecting); });
  }) : null;
  function watch(root) {
    injectCSS();
    (root || document).querySelectorAll('.xr').forEach(function (el) { if (io && !el.__xrw) { io.observe(el); el.__xrw = 1; } });
  }

  window.XR = { STATES: STATES, BY: BY, DIRS: DIRS, CAT: CAT, CATN: CATN, svg: svg, watch: watch, css: CSS, ends: LOOP_ENDS, fromLine: fromLine, seatColor: seatColor, seats: seats, addSeats: addSeats, seatIdx: seatIdx };
})();
