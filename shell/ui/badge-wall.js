/* 工牌墙：项目里每位成员一张挂绳工牌，点工牌就 @ 它，齿轮里改称呼、分工、只读、底座和模型。
   只画传进来的席位（主控 + 用户自己加的成员），不预设岗位；最后一张是虚线「加成员」。
   头像只用大头照头像包（window.CREATOR_FIGURE_PACK + window.CreatorFigure），没有头像包时写首字。
   不读文件、不发请求：所有动作都交给 mount 时给的回调。所有文字用 textContent 写；
   只有固定的 SVG 小图标和 CreatorFigure.FIG.av 拼好的头像（它自己转义）走 innerHTML。
   浏览器里挂在 window.BadgeWall，Node 单测用 require 拿同一份。 */
(function (root) {
  'use strict';

  /* ---------------- 底座和模型的显示名 ---------------- */
  var BASE_LABEL = {
    claude: 'Claude Code', codex: 'Codex', antigravity: 'Antigravity', gemini: 'Gemini CLI',
    dsh: 'DeepSeek', opencode: 'OpenCode', fake: '演示程序'
  };
  var ACRONYM = {gpt: 'GPT', glm: 'GLM', llm: 'LLM', ai: 'AI', vl: 'VL', oss: 'OSS', xl: 'XL', api: 'API'};
  var BRAND = {deepseek: 'DeepSeek', minimax: 'MiniMax', qwen: 'Qwen', gemini: 'Gemini', claude: 'Claude', grok: 'Grok', llama: 'Llama', mistral: 'Mistral'};
  var FREE_TAG = /\s*[\[（(]免费[\]）)]\s*$/;
  // 清单里的「名字」其实是程序标识（带斜杠、没空格、有连字符）：当成标识换成好读的名字
  function looksLikeId(t) { t = String(t || '').trim(); return !!t && !/\s/.test(t) && (/\//.test(t) || /-/.test(t) && /^[\w.:\-\[\]]+$/.test(t)); }
  function titleOfModel(title, id) { var t = String(title || '').replace(FREE_TAG, '').trim(); return !t ? prettyModelId(id) : looksLikeId(t) ? prettyModelId(t) : t; }

  function cap(w) { return w ? w.charAt(0).toUpperCase() + w.slice(1) : w; }
  function prettyWord(w) {
    var low = String(w).toLowerCase();
    if (ACRONYM[low]) return ACRONYM[low];
    if (BRAND[low]) return BRAND[low];
    if (/^o\d/.test(low)) return low;                        // o3、o4-mini 这类照原样小写
    if (/^v\d/.test(low)) return 'V' + low.slice(1);         // v4.1 → V4.1
    if (/^[a-z]\d/.test(low)) return low.toUpperCase();      // k3 → K3
    return cap(low);
  }
  function prettyModelId(id) {
    var s = String(id || '').trim();
    if (!s) return '';
    if (/^[a-z]:[\\/]|\\|^\//i.test(s)) return '';                      // 本机文件路径（假成员的模型是个脚本文件）不是给人看的名字，写成「默认模型」
    var long = /\[1m\]$/i.test(s);
    s = s.replace(/\[[^\]]*\]$/, '');
    s = s.slice(s.lastIndexOf('/') + 1);                     // opencode/xxx 只看最后一段
    s = s.replace(/\.(json|ya?ml)$/i, '').replace(/-free$/i, '');
    var m = /^(?:claude-)?(opus|sonnet|haiku|fable)[-_ ]?(\d+)(?:[-.](\d{1,2}))?(?:-\d{8})?$/i.exec(s);
    if (m) return cap(m[1].toLowerCase()) + ' ' + m[2] + (m[3] ? '.' + m[3] : '') + (long ? ' 1M' : '');
    m = /^claude-(\d+)(?:-(\d))?-(opus|sonnet|haiku)/i.exec(s);
    if (m) return cap(m[3].toLowerCase()) + ' ' + m[1] + (m[2] ? '.' + m[2] : '');
    if (/^[a-z][\w.]*$/i.test(s) && s.indexOf('-') < 0 && !/\d/.test(s)) return prettyWord(s);
    var parts = s.split(/[-_\s]+/).filter(Boolean);
    if (!parts.length) return s;
    var first = parts[0].toLowerCase();
    var words = parts.map(prettyWord);
    // GPT、GLM 这类缩写开头的照官方写法用连字符：GPT-6.2-Astra、GLM-5.4；其余用空格：Gemini 4 Neon
    return ACRONYM[first] ? words.join('-') : words.join(' ');
  }
  function findBase(bases, name) {
    if (!Array.isArray(bases)) return null;
    for (var i = 0; i < bases.length; i++) if (bases[i] && bases[i].name === name) return bases[i];
    return null;
  }
  // 这家现在用不了：核心 bases --json 只给 usable、why，没有 state；两种写法都认
  function isOut(b) { return !!b && (b.state === 'out' || b.usable === false); }
  function modelsOf(b) {
    return ((b && b.models) || []).map(function (m) {
      return typeof m === 'string' ? {id: m, title: ''} : {id: String(m.id || m.model || ''), title: String(m.title || m.name || '')};
    }).filter(function (m) { return m.id; });
  }
  // 思考档：核心 bases --json 每家报 effort_how（flag 能按成员调；own_settings 只能在它自己的设置里调；
  // none 软件调不了），能调的模型带 efforts（这个模型认的档，从低到高）和 effort_now（不设时实际跑的档，量过才有）；thinks：false 是它本来就不会思考。thinking_by 是没选档时谁让它思考，核心照真送出去的判（core/bases/base.py），不带是没确认。
  // 思考不给关：没有「不思考」这一项，以前存着的 off 不在清单里，当没选过，走默认。
  // 返回 how：flag 给选择；on 在思考、没有档可选；unverified 没确认这个模型思考没有、有哪几档；cannot 这个模型不会思考；own_settings、none 照实说；unknown 清单还没这项（旧清单、还在查），不摆也不说；vendor、route、program 不是小薇打开的，by 是该说的两句。
  var EFFORT_WORD = {low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高'};
  var THINKING_BY = {   // [摆出来的短句, 鼠标停上去看的长说明]，新旧界面同一份
    vendor: ['厂商默认打开思考，小薇没替你设档', '这条线路的思考由厂商默认打开，小薇没有替你设档。'],
    route: ['小薇没替你开思考，去中转或厂商看', '小薇没替你打开思考。请去中转或厂商那边看这个型号怎么开，或改用 DeepSeek 官方、智谱按量的 Key。'],
    program: ['小薇没替你开思考，去程序设置里开', '小薇没替你打开思考。请去那个程序自己的设置里开；如果卡片上有档位可选，直接选「高」。']
  };
  // 中转（thinking_by 是 asked，又有档位）：小薇只说得上请求了哪一档，中转照没照做看不到，不写成「现在是高」。
  // 字已定稿，新旧界面都用这一份。lv 是工牌上那个档，now 是下拉里「默认」那一项，tip 是停上去的说明
  var ASKED = {lv: '请求{lv}', now: '默认（请求{lv}，看中转）', tip: '软件会向中转请求打开思考，档位是{lv}，中转照不照做软件看不出来。'};
  function effortSaid(info, kind, word, plain) { return info.asked ? info.asked[kind].replace('{lv}', word) : plain; }   // plain：不是中转时照旧写什么
  function effortOf(bases, base, model) {
    var b = findBase(bases, base), m = null;
    ((b && b.models) || []).forEach(function (x) { if (x && typeof x === 'object' && String(x.id || x.model || '') === String(model || '')) m = x; });
    var levels = (m && Array.isArray(m.efforts) ? m.efforts : []).filter(function (e) { return typeof e === 'string' && EFFORT_WORD[e]; });
    var how = b && typeof b.effort_how === 'string' ? b.effort_how : '';
    var who = (m || b || {}).thinking_by, by = THINKING_BY.hasOwnProperty(who) ? THINKING_BY[who] : null;
    var asked = levels.length > 0 && who === 'asked';
    var out = {how: m && m.thinks === false ? 'cannot' : levels.length ? 'flag' : by ? who : who === 'us' ? 'on' : how === 'flag' ? 'unverified' : how === 'own_settings' || how === 'none' ? how : 'unknown',
      by: by, levels: levels, now: m && EFFORT_WORD[m.effort_now] ? m.effort_now : ''};
    if (asked) out.asked = ASKED;
    return out;
  }
  function formatModelBar(base, model, bases) {
    var b = String(base || '').trim(), id = String(model || '').trim();
    var entry = findBase(bases, b), hit = null;
    modelsOf(entry).forEach(function (m) { if (m.id === id) hit = m; });
    var free = FREE_TAG.test(hit ? hit.title : '');   // 只认 [免费]（后台只在真跑通过一句时加），不看编号 -free 结尾
    var modelLabel = hit && hit.title ? titleOfModel(hit.title, id) : prettyModelId(id);
    if (!modelLabel) modelLabel = '默认模型';
    var baseLabel = BASE_LABEL[b.toLowerCase()] || (entry && entry.title) || (b ? cap(b) : '未选 AI 程序');
    return {modelLabel: modelLabel, baseLabel: baseLabel, fullLabel: modelLabel + ' · ' + baseLabel, free: free};
  }

  /* ---------------- 颜色：按席位稳定取头像包 palette ---------------- */
  // 头像包 manifest.json 里的同一份 8 色，头像包没加载时兜底用，挂绳照样有颜色
  var DEFAULT_PALETTE = [
    {tile: 'var(--accent-soft)', ring: '#5b84e8'}, {tile: '#dcefe4', ring: '#3fae74'}, {tile: '#fde6d3', ring: '#e8904a'},
    {tile: '#ece1fa', ring: '#9a6bd8'}, {tile: '#fbefc2', ring: '#d9ad1c'}, {tile: 'var(--accent-soft-2)', ring: '#2ea3ad'},
    {tile: '#fadde3', ring: '#d85c7b'}, {tile: '#e4e7ec', ring: '#6b7590'}
  ];
  function paletteOf(pack) {
    var p = Array.isArray(pack) ? pack : pack && pack.manifest ? pack.manifest.palette : pack && pack.palette;
    p = (p || []).filter(function (c) { return c && /^#[0-9a-f]{3,8}$/i.test(String(c.tile || '')) && /^#[0-9a-f]{3,8}$/i.test(String(c.ring || '')); });
    return p.length ? p : DEFAULT_PALETTE;
  }
  function hash(s) {                                          // FNV-1a，同一个名字每次、每台机器都落在同一格
    var h = 0x811c9dc5, str = String(s == null ? '' : s);
    for (var i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return h >>> 0;
  }
  // taken：同一面墙上已经用掉的格子；给了就从自己那格往后找第一个空的，8 位以内不撞色。不给就只看名字。
  function pickSeatColor(name, pack, taken) {
    var pal = paletteOf(pack), i = hash(name) % pal.length;
    if (Array.isArray(taken) && taken.length < pal.length) while (taken.indexOf(i) >= 0) i = (i + 1) % pal.length;
    var c = pal[i];
    return {tile: c.tile, ring: c.ring, strap: c.ring, barBg: c.tile, index: i};
  }
  // 一整排席位一起取色（主控在前，其余照给的顺序）：前面的人颜色不受后加的人影响，加人、删最后一位都不会让别人换色
  function seatColors(seats, pack) {
    var out = {}, used = [], pal = paletteOf(pack);
    orderSeats(seats).forEach(function (s) {
      var id = idOf(s);
      if (out[id]) return;
      if (used.length >= pal.length) used = [];
      var c = pickSeatColor(id, pack, used); used.push(c.index); out[id] = c;
    });
    return out;
  }

  /* ---------------- 席位字段和状态 ---------------- */
  function idOf(seat) { return String(seat && (seat.seat || seat.name || seat.id) || ''); }
  function isViola(seat) { return !!seat && (seat.viola === true || idOf(seat) === 'viola'); }
  function orderSeats(seats) {
    var list = (seats || []).filter(function (s) { return s && idOf(s); });
    return list.filter(isViola).concat(list.filter(function (s) { return !isViola(s); }));
  }
  function titleOf(seat) {
    var t = String(seat && seat.title || '').trim();
    return t || (isViola(seat) ? 'Viola' : idOf(seat));
  }
  var STATUS = {idle: '空闲', think: '准备中', work: '在干活', wait: '等你回复', peer: '等同伴', done: '做完', stuck: '没做完', quiet: '很久没动静'};
  var ACT = {read: 'read', write: 'write', look: 'look', run: 'cmd', tool: 'cmd', say: 'say', quiet: 'quiet', '': 'cmd'};
  var END = {done: 'done', unfinished: 'unfin', quota: 'quota', blocked: 'blocked', broken: 'broken'};
  // 核心状态码（working:read、waiting:owner、ended:done……）→ 头像姿态 k + 工牌上的五类状态
  function statusOf(seat) {
    var raw = seat && seat.state != null && seat.state !== '' ? seat.state : seat && seat.code;
    var t = String(raw == null ? '' : raw).trim(), i = t.indexOf(':');
    var code = (i < 0 ? t : t.slice(0, i)).toLowerCase(), sub = i < 0 ? '' : t.slice(i + 1).trim().toLowerCase();
    var k = 'none', group = 'idle';
    if (code === 'thinking' || code === 'starting') { k = 'say'; group = 'think'; }
    else if (code === 'working') { k = ACT.hasOwnProperty(sub) ? ACT[sub] : 'cmd'; group = k === 'quiet' ? 'quiet' : 'work'; }
    else if (code === 'waiting') { k = sub === 'owner' ? 'you' : sub === 'peer' ? 'peer' : 'render'; group = sub === 'owner' ? 'wait' : sub === 'peer' ? 'peer' : 'work'; }
    else if (code === 'checking') { k = 'check'; group = 'work'; }
    else if (code === 'fixing') { k = 'redo'; group = 'work'; }
    else if (code === 'ended' || code === 'done') { k = END[sub] || 'done'; group = k === 'done' ? 'done' : 'stuck'; }
    var label = STATUS[group];
    var F = figure(); if (F && F.FIG.BY[k] && group === 'work') label = k === 'say' ? '工作中' : F.FIG.BY[k].n;
    return {k: k, group: group, label: label, busy: group === 'think' || group === 'work' || group === 'wait' || group === 'peer' || group === 'quiet'};
  }
  function clip(text, n) {
    var t = String(text || '').replace(/\s+/g, ' ').trim(), a = Array.from(t);
    return a.length > n ? a.slice(0, n).join('') + '…' : t;
  }
  function initialOf(seat) { var a = Array.from(titleOf(seat).trim()); return (a[0] || '?').toUpperCase(); }

  /* ---------------- 头像包 ---------------- */
  function packOf(p) { p = p || root.CREATOR_FIGURE_PACK; return p && p.manifest && p.manifest.characters ? p : null; }
  function figure() { var F = root.CreatorFigure; return F && F.FIG && typeof F.FIG.av === 'function' ? F : null; }
  // 没点名的成员轮着用 manifest.rotate 里的角色：按它在名单里的位置（主控在前，其余照给的顺序，点名的不数）取，
  // 同一个成员每次同一张脸，后加的成员排在后面、不让已有的换脸；超过角色数就从头再来。
  function rotationOf(m) {
    var r = m && Array.isArray(m.rotate) ? m.rotate : [];
    return r.filter(function (c) { return m.characters && m.characters[c]; });
  }
  function isNamed(seat, assign) { return assign.hasOwnProperty(idOf(seat)) || (isViola(seat) && !!assign.viola); }
  function faceRank(seat, assign, seats) {
    var id = idOf(seat), seen = {}, rank = 0;
    var list = orderSeats(seats);
    for (var i = 0; i < list.length; i++) {
      var sid = idOf(list[i]);
      if (seen[sid]) continue;
      seen[sid] = 1;
      if (isNamed(list[i], assign)) continue;
      if (sid === id) return rank;
      rank++;
    }
    return hash(id);                                          // 名单里没有它（或没给名单）：按名字落一格，也是固定的
  }
  function characterOf(seat, P, seats) {
    var m = P.manifest, assign = m.assign || {}, id = idOf(seat), rot = rotationOf(m), ch;
    if (assign.hasOwnProperty(id)) ch = assign[id];
    else if (isViola(seat) && assign.viola) ch = assign.viola;
    else ch = rot.length ? rot[faceRank(seat, assign, seats) % rot.length] : assign['*'];
    if (!m.characters[ch]) ch = Object.keys(m.characters)[0];
    return ch;
  }
  function urlFor(P, ch, img, sz) {
    var F = figure();
    return F && F.urlFor ? F.urlFor(P, ch, img, sz) : P.base + '/' + ch + '/' + img + '_' + (sz === 'x' ? 'b' : sz) + '.webp';
  }
  // CreatorFigure 的头像样式只在第一张 creator-agent-card 画出来时才注入。工牌墙可能比状态格先出现，
  // 就借一张看不见的 viola 卡触发一次（viola 在 assign 里点了名，不会挤动状态格按顺序分的颜色）。
  function ensureFigureCss(doc) {
    if (!doc || !doc.getElementById || doc.getElementById('creator-figure-css')) return;
    var ce = root.customElements;
    if (!ce || !ce.get || !ce.get('creator-agent-card') || !doc.body) return;
    try {
      var probe = doc.createElement('creator-agent-card');
      probe.setAttribute('name', 'viola'); probe.setAttribute('aria-hidden', 'true');
      if (probe.style) probe.style.setProperty('display', 'none');
      doc.body.append(probe); probe.remove();
    } catch (e) { /* 注入不了就只是头像不动，工牌照画 */ }
  }
  // 一个头像：有 CreatorFigure 用会动的姿态；只有头像包画一张静止的；都没有写首字
  function avatar(doc, seat, px, opt) {
    opt = opt || {};
    var P = packOf(opt.pack), F = figure(), st = opt.status || statusOf(seat);
    var box = el(doc, 'span', 'bw-av');
    if (P && F) {
      var ch = characterOf(seat, P, opt.seats);
      ensureFigureCss(doc);
      box.classList.add('bw-av--figure');
      box.innerHTML = F.FIG.av(st.k, px, {ch: ch, have: P.manifest.characters[ch].poses || [], url: function (c, img, sz) { return urlFor(P, c, img, sz); },
        still: !!opt.still || st.group === 'idle', nobub: true, label: titleOf(seat)});
    } else if (P) {
      var c2 = characterOf(seat, P, opt.seats), poses = P.manifest.characters[c2].poses || [];
      var img = st.group === 'done' && poses.indexOf('done') >= 0 ? 'done' : st.group === 'wait' && poses.indexOf('you') >= 0 ? 'you' : poses.indexOf('idle') >= 0 ? 'idle' : poses[0] || 'idle';
      var pic = el(doc, 'i', 'bw-av-img');
      pic.style.setProperty('background-image', 'url("' + urlFor(P, c2, img, px >= 80 ? 'b' : px >= 44 ? 'm' : 's').replace(/"/g, '%22') + '")');
      box.classList.add('bw-av--static'); box.append(pic);
    } else {
      box.classList.add('bw-av--initial');
      box.append(el(doc, 'span', 'bw-initial', initialOf(seat)));
    }
    box.setAttribute('role', 'img'); box.setAttribute('aria-label', titleOf(seat) + '：' + st.label);
    return box;
  }

  /* ---------------- DOM 小工具 ---------------- */
  // 底座名后面的括号（「MiniMax Code（用 API Key）」的「（用 API Key）」）包成一块不拆：窄工牌上整块折到第二行，不会只剩「Key）」一截
  function drawBaseLabel(doc, node, label) {
    var m = /^(.*\S)\s*([（(][^（）()]*[）)])$/.exec(label);
    if (!m) { node.textContent = label; return; }
    node.replaceChildren(m[1], el(doc, 'span', 'bw-base-note', m[2]));
  }
  function el(doc, tag, cls, text) { var n = doc.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function button(doc, cls, text, fn) { var b = el(doc, 'button', cls, text); b.type = 'button'; if (fn) b.addEventListener('click', fn); return b; }
  var ICON = {
    gear: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8.6 2.6h2.8l.4 2.1 1.4.8 2-.8 1.4 2.4-1.6 1.4v1.6l1.6 1.4-1.4 2.4-2-.8-1.4.8-.4 2.1H8.6l-.4-2.1-1.4-.8-2 .8-1.4-2.4L5 10.9V9.3L3.4 7.9l1.4-2.4 2 .8 1.4-.8z"/><circle cx="10" cy="10.1" r="2.4"/></svg>',
    plus: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    close: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/></svg>',
    log: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="4" y="3" width="12" height="14" rx="2"/><path d="M7 7.5h6M7 10.5h6M7 13.5h3.5"/></svg>',
    stop: '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="5.5" y="5.5" width="9" height="9" rx="1.8"/></svg>',
    trash: '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M4 6h12M8 6V4.5h4V6M6 6l.7 9.5h6.6L14 6"/></svg>',
    at: '<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="3"/><path d="M13 10v1.3a2.2 2.2 0 0 0 4.4 0V10a7.4 7.4 0 1 0-2.9 5.9"/></svg>'
  };
  function icon(doc, name, cls) { var s = el(doc, 'span', 'bw-ic' + (cls ? ' ' + cls : '')); s.innerHTML = ICON[name]; s.setAttribute('aria-hidden', 'true'); return s; }
  function colorVars(node, c) {
    node.style.setProperty('--bw-ring', c.ring); node.style.setProperty('--bw-tile', c.tile);
  }

  /* ---------------- @ 联想里的一行 ---------------- */
  // seat 一位成员；opts.pack 头像包（默认 window.CREATOR_FIGURE_PACK），opts.bases 底座清单（用来取模型的正式名），
  // opts.seats 全部席位（给了就和工牌墙同一套颜色），opts.color 直接指定颜色，opts.active 当前高亮，opts.doc 文档。返回 <div class="bw-mention" role="option">，接线方自己挂点击。
  function renderMentionItem(seat, opts) {
    opts = opts || {};
    var doc = opts.doc || root.document;
    var id = idOf(seat), bar = formatModelBar(seat.base, seat.model, opts.bases), c = opts.color || (Array.isArray(opts.seats) && seatColors(opts.seats, opts.pack || root.CREATOR_FIGURE_PACK)[id]) || pickSeatColor(id, opts.pack || root.CREATOR_FIGURE_PACK);
    var row = el(doc, 'div', 'bw-mention' + (opts.active ? ' is-active' : ''));
    row.setAttribute('role', 'option'); row.setAttribute('aria-selected', opts.active ? 'true' : 'false');
    row.dataset.seat = id; colorVars(row, c);
    var ph = el(doc, 'span', 'bw-mention-av'); ph.append(avatar(doc, seat, 26, {pack: opts.pack, still: true, seats: opts.seats}));
    var main = el(doc, 'span', 'bw-mention-main');
    var line = el(doc, 'span', 'bw-mention-name');
    line.append(el(doc, 'span', 'bw-mention-at', '@'), el(doc, 'b', 'bw-mention-title', titleOf(seat)));
    if (isViola(seat) && titleOf(seat) !== 'Viola') line.append(el(doc, 'span', 'bw-tag bw-tag--viola', 'Viola'));   // 称呼就是Viola时不再挂一个（和工牌一样）
    if (seat.read_only === true) line.append(el(doc, 'span', 'bw-tag bw-tag--ro', '只读'));
    main.append(line, el(doc, 'span', 'bw-mention-model', bar.fullLabel));
    row.append(ph, main);
    row.title = titleOf(seat) + (seat.about ? '：' + clip(seat.about, 60) : '');
    return row;
  }

  /* ---------------- 工牌墙 ---------------- */
  var PLAIN_STATE = {'跑命令': '在干活', '等命令跑完': '在等结果'};
  var ABOUT_MAX = 80, TITLE_MAX = 16, ABOUT_SHOW = 72, VIOLA_ABOUT = '接你的话，安排大家干活';

  function mount(container, callbacks) {
    if (!container) throw new Error('BadgeWall.mount 要一个容器');
    var cb = callbacks || {};
    var doc = container.ownerDocument || root.document;
    var S = {seats: [], bases: [], pack: null, activeSeat: '', theme: '', colors: {}};
    var cards = {}, dialog = null, timers = [];

    var wall = el(doc, 'section', 'bw-wall');
    wall.setAttribute('aria-label', '项目成员工牌');
    var grid = el(doc, 'div', 'bw-grid');
    grid.setAttribute('role', 'list');
    wall.append(grid);
    container.append(wall);

    function call(name, arg, job) {
      var f = cb[name];
      if (typeof f !== 'function') return Promise.resolve();
      try { return Promise.resolve(f(arg, job)); } catch (e) { return Promise.reject(e); }
    }
    function later(fn, ms) { var t = setTimeout(function () { timers = timers.filter(function (x) { return x !== t; }); fn(); }, ms); timers.push(t); return t; }
    function seatById(id) { for (var i = 0; i < S.seats.length; i++) if (idOf(S.seats[i]) === id) return S.seats[i]; return null; }
    function sorted() { return orderSeats(S.seats); }
    function colorOf(id) { return S.colors[id] || pickSeatColor(id, S.pack || root.CREATOR_FIGURE_PACK); }

    function mention(seat, card) {
      call('onMention', seat);
      card.classList.remove('is-pinged');
      // 先拿一下尺寸，让摆动动画能重新开始
      void card.offsetWidth;
      card.classList.add('is-pinged');
      var toast = card.querySelector('.bw-toast'); if (toast) toast.textContent = '已选 @' + titleOf(seat);
      later(function () { card.classList.remove('is-pinged'); }, 1400);
    }

    // 一张工牌只建一次，之后状态、称呼、模型变了就地改字，头像姿态没变就不动它（动画不从头开始）
    function buildCard(seat) {
      var id = idOf(seat);
      var card = el(doc, 'article', 'bw-card');
      card.setAttribute('role', 'listitem'); card.tabIndex = 0; card.setAttribute('tabindex', '0');
      card.dataset.seat = id;
      var strap = el(doc, 'span', 'bw-strap'); strap.setAttribute('aria-hidden', 'true');
      strap.append(el(doc, 'span', 'bw-ribbon'), el(doc, 'span', 'bw-clip'));
      var body = el(doc, 'div', 'bw-body');
      var more = button(doc, 'bw-more', undefined, function (ev) { ev.stopPropagation(); openEdit(id); });
      more.title = '编辑成员'; more.append(icon(doc, 'gear'));
      var photo = el(doc, 'div', 'bw-photo'), avSlot = el(doc, 'span', 'bw-av-slot'), dot = el(doc, 'span', 'bw-dot');
      var stw = el(doc, 'span', 'bw-st-word'); stw.setAttribute('aria-hidden', 'true');   // 圆点旁边写字（空闲、在干活、等你……），只看颜色分不清
      photo.append(avSlot, dot, stw);
      var name = el(doc, 'div', 'bw-name'), ab = el(doc, 'p', 'bw-about');
      body.append(el(doc, 'span', 'bw-slot'), more, photo, name, ab);
      var foot = el(doc, 'footer', 'bw-bar');
      var mEl = el(doc, 'b', 'bw-model'), bEl = el(doc, 'span', 'bw-base'), lEl = el(doc, 'span', 'bw-lv');
      foot.append(mEl, el(doc, 'span', 'bw-sep', '·'), bEl);
      // 写着模型的这一条点开就能换模型和思考档，不用先进齿轮里的编辑弹窗。页面没接 onQuickModel 时照旧只是一行字
      if (typeof cb.onQuickModel === 'function') {
        foot.append(lEl); foot.classList.add('is-pick'); foot.dataset.seat = id;
        foot.setAttribute('role', 'button'); foot.setAttribute('tabindex', '0'); foot.tabIndex = 0; foot.setAttribute('aria-haspopup', 'dialog');
        foot.addEventListener('click', function (ev) { ev.stopPropagation(); cb.onQuickModel(id, foot); });
        foot.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); ev.stopPropagation(); cb.onQuickModel(id, foot); } });
      }
      var toast = el(doc, 'span', 'bw-toast'); toast.setAttribute('aria-live', 'polite');
      card.append(strap, body, foot, toast);
      card.addEventListener('click', function () { mention(seatById(id) || seat, card); });
      card.addEventListener('keydown', function (ev) {
        if (ev.target !== card) return;
        if (ev.key === 'F2' || (ev.key === 'Enter' && ev.shiftKey)) { if (ev.preventDefault) ev.preventDefault(); openEdit(id); }
        else if (ev.key === 'Enter' || ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); mention(seatById(id) || seat, card); }
      });
      card.addEventListener('contextmenu', function (ev) { if (ev.preventDefault) ev.preventDefault(); openEdit(id); });
      return {el: card, more: more, avSlot: avSlot, dot: dot, stw: stw, name: name, about: ab, model: mEl, base: bEl, lv: lEl, foot: foot, key: '', avKey: ''};
    }
    function patchCard(view, seat) {
      var id = idOf(seat), st = statusOf(seat), c = colorOf(id);
      var bar = formatModelBar(seat.base, seat.model, S.bases), title = titleOf(seat), about = String(seat.about || '').trim();
      var doing = st.busy ? String(seat.doing || '').trim() : '';
      var eff = effortOf(S.bases, seat.base, seat.model), lv = eff.levels.indexOf(String(seat.effort || '')) >= 0 ? String(seat.effort) : eff.now;
      var key = JSON.stringify([title, about, doing, seat.read_only === true, isViola(seat), bar.fullLabel, lv, !!eff.asked, st.group, st.label, seat.line || '', S.activeSeat === id, c.index]);
      var P0 = packOf(S.pack), avKey = [st.k, c.index, P0 ? 1 : 0, figure() ? 1 : 0, title, P0 ? characterOf(seat, P0, S.seatList) : ''].join('|');
      if (view.avKey !== avKey) { view.avSlot.replaceChildren(avatar(doc, seat, 96, {pack: S.pack, status: st, seats: S.seatList})); view.avKey = avKey; }
      if (view.key === key) return;
      view.key = key;
      var card = view.el;
      card.className = 'bw-card bw-st-' + st.group + (isViola(seat) ? ' is-viola' : '') + (seat.read_only === true ? ' is-ro' : '') +
        (S.activeSeat && S.activeSeat === id ? ' is-active' : '') + (card.classList.contains('is-pinged') ? ' is-pinged' : '');
      colorVars(card, c);
      card.setAttribute('aria-label', title + '，' + st.label + '，' + bar.fullLabel + (seat.read_only === true ? '，只读' : '') + '，可 @ 它');
      view.more.setAttribute('aria-label', '编辑' + title);
      view.dot.className = 'bw-dot bw-dot--' + st.group;
      if (view.stw) { view.stw.className = 'bw-st-word bw-st-word--' + st.group; view.stw.textContent = PLAIN_STATE[st.label] || st.label; }   // 头像下那个字给创作者看，「跑命令」这类讲程序的说法换成大白话
      view.dot.title = doing ? st.label + '：' + doing : seat.line ? st.label + '：' + clip(seat.line, 40) : st.label;
      var nameKids = [el(doc, 'b', 'bw-title', title)];
      if (isViola(seat) && title !== 'Viola') nameKids.push(el(doc, 'span', 'bw-tag bw-tag--viola', 'Viola'));
      if (seat.read_only === true) { var ro = el(doc, 'span', 'bw-tag bw-tag--ro', '只读'); ro.title = '让它只看不改。Antigravity 真的只能看项目文件；别家改了，会停下它并告诉你，运行命令、看项目外文件不事先拦。'; nameKids.push(ro); }
      view.name.replaceChildren.apply(view.name, nameKids);
      view.about.className = 'bw-about' + (about || isViola(seat) ? '' : ' is-empty');
      view.about.textContent = about ? clip(about, ABOUT_SHOW) : isViola(seat) ? VIOLA_ABOUT : '未写分工';
      view.about.title = about;
      view.model.textContent = bar.modelLabel.replace(/ · /g, '\u00a0· '); drawBaseLabel(doc, view.base, bar.baseLabel); view.foot.title = bar.fullLabel;
      view.lv.textContent = '思考档' + (lv ? '：' + effortSaid(eff, 'lv', EFFORT_WORD[lv], EFFORT_WORD[lv]) : '');
      view.lv.title = lv ? effortSaid(eff, 'tip', EFFORT_WORD[lv], '') : '';
      if (typeof cb.onQuickModel === 'function') view.foot.setAttribute('aria-label', title + '，' + bar.fullLabel + '，' + view.lv.textContent);
    }

    function buildAddCard() {
      var card = el(doc, 'article', 'bw-card bw-add');
      card.setAttribute('role', 'listitem'); card.setAttribute('tabindex', '0'); card.tabIndex = 0; card.dataset.add = '1';
      card.setAttribute('aria-label', '加成员');
      var strap = el(doc, 'span', 'bw-strap'); strap.setAttribute('aria-hidden', 'true');
      strap.append(el(doc, 'span', 'bw-ribbon'), el(doc, 'span', 'bw-clip'));
      var body = el(doc, 'div', 'bw-body');
      var ph = el(doc, 'div', 'bw-photo bw-photo--add'); ph.append(icon(doc, 'plus', 'bw-ic--plus'));
      body.append(el(doc, 'span', 'bw-slot'), ph, el(doc, 'div', 'bw-name', '加成员'), el(doc, 'p', 'bw-about', '选 AI 程序和模型'));
      card.append(strap, body);
      card.addEventListener('click', function () { openCreate(); });
      card.addEventListener('keydown', function (ev) { if (ev.key === 'Enter' || ev.key === ' ') { if (ev.preventDefault) ev.preventDefault(); openCreate(); } });
      return card;
    }

    function render() {
      var list = sorted(), next = {}, els = [];
      S.colors = seatColors(list, S.pack || root.CREATOR_FIGURE_PACK); S.seatList = list;
      list.forEach(function (seat) {
        var id = idOf(seat), view = cards[id] || buildCard(seat);
        patchCard(view, seat);
        next[id] = view; els.push(view.el);
      });
      next.__add = cards.__add || {el: buildAddCard()};
      cards = next;
      els.push(cards.__add.el);
      // 顺序没变就不动 DOM：整排重插会让所有头像动画从头开始
      var same = grid.children.length === els.length && els.every(function (n, i) { return grid.children[i] === n; });
      if (!same) grid.replaceChildren.apply(grid, els);
      wall.classList.toggle('is-few', list.length < 3);
    }

    /* ---------- 弹窗：编辑工牌 / 新建工牌 ---------- */
    function closeDialog() {
      if (!dialog) return;
      var d = dialog; dialog = null;
      if (d.mask.remove) d.mask.remove();
      if (d.keyHost && d.keyHost.removeEventListener) d.keyHost.removeEventListener('keydown', d.onKey);
      if (d.back && d.back.focus) { try { d.back.focus(); } catch (e) { /* 原来的焦点已经不在了 */ } }
    }

    function field(labelText, control, hint) {
      var f = el(doc, 'label', 'bw-field');
      f.append(el(doc, 'span', 'bw-label', labelText), control);
      if (hint) f.append(hint);
      return f;
    }

    // 底座：一排小胶囊；模型：跟着底座换的下拉。返回 {node, value(), setBase()}
    function basePicker(curBase, curModel) {
      var wrap = el(doc, 'div', 'bw-pick');
      var chips = el(doc, 'div', 'bw-chips'); chips.setAttribute('role', 'radiogroup'); chips.setAttribute('aria-label', 'AI 程序');
      var sel = el(doc, 'select', 'bw-select bw-model-select'); sel.setAttribute('aria-label', '模型');
      var note = el(doc, 'p', 'bw-pick-note');
      var state = {base: curBase || '', model: curModel || ''}, bases = [];
      // 加成员时默认选第一家能用、列出了模型的（防止默认选到电脑未装的程序，点加入只报「要选一个模型」）
      function firstUsable(list) {
        return (list.filter(function (b) { return !isOut(b) && modelsOf(b).length; })[0] || list.filter(function (b) { return !isOut(b); })[0] || list[0] || {}).name || '';
      }
      function readBases() {
        bases = (S.bases || []).filter(function (b) { return b && b.name; });
        if (state.base && !findBase(bases, state.base)) bases = bases.concat([{name: state.base, title: '', models: state.model ? [{id: state.model}] : []}]);
        if (!state.base) state.base = firstUsable(bases);
      }
      readBases();
      function drawModels() {
        var b = findBase(bases, state.base), ms = modelsOf(b);
        if (state.model && ms.every(function (m) { return m.id !== state.model; }) && b && b.name === curBase) ms = [{id: state.model, title: ''}].concat(ms);
        var opts = ms.map(function (m) {
          var o = el(doc, 'option', '', titleOfModel(m.title, m.id) + (FREE_TAG.test(m.title) ? '（免费）' : ''));
          o.value = m.id; return o;
        });
        if (!ms.length) { var o0 = el(doc, 'option', '', !b ? '先选 AI 程序' : isOut(b) ? '现在用不了' : '还没列出模型'); o0.value = ''; opts = [o0]; }
        sel.replaceChildren.apply(sel, opts);
        if (!ms.some(function (m) { return m.id === state.model; })) state.model = ms.length ? ms[0].id : '';
        sel.value = state.model;
        sel.disabled = !b || !ms.length;
        // 用不了的那家：只说为什么（核心的 why），不摆「在终端里运行…」那种修法
        var why = b && (isOut(b) ? labelOf(b) + ' 现在用不了：' + (b.why || '这台电脑上还用不了它。') : !ms.length ? labelOf(b) + ' 还没列出能用的模型，先换一个。' : '');
        note.textContent = why || '';
        note.classList.toggle('is-on', !!why);
      }
      function drawChips() {
        chips.replaceChildren.apply(chips, bases.map(function (b) {
          var on = b.name === state.base, label = BASE_LABEL[String(b.name).toLowerCase()] || b.title || b.name;
          var chip = button(doc, 'bw-chip' + (on ? ' is-on' : '') + (isOut(b) ? ' is-out' : ''), label, function () { setBase(b.name); });
          chip.dataset.base = b.name; chip.setAttribute('role', 'radio'); chip.setAttribute('aria-checked', on ? 'true' : 'false');
          if (b.why) chip.title = b.why;
          return chip;
        }));
        // 还在查（头一次打开要等十几秒，原来这时就写「还读不到」，看着像电脑上一个都没有）：说在查
        if (!bases.length) chips.append(el(doc, 'span', 'bw-empty-note', S.basesLoading ? '正在查电脑上装的 AI 程序，请稍等。' : '还读不到可选的 AI 程序'));
      }
      function labelOf(b) { return BASE_LABEL[String(b.name).toLowerCase()] || b.title || b.name; }
      var changed = function () {};
      function setBase(name) { if (state.base === name) return; state.base = name; state.model = ''; drawChips(); drawModels(); changed(); }
      sel.addEventListener('change', function () { state.model = sel.value; changed(); });
      drawChips(); drawModels();
      wrap.append(chips, sel, note);
      return {node: wrap, value: function () { state.model = sel.value != null && sel.value !== '' ? sel.value : state.model; return {base: state.base, model: state.model}; }, setBase: setBase,
        hasModels: function () { return modelsOf(findBase(bases, state.base)).length > 0; },
        // 选中的这家用不了时的一句（交出去之前拦下，不等桥接报「要选一个模型」）
        outWhy: function () { var b = findBase(bases, state.base); return b && isOut(b) ? labelOf(b) + ' 现在用不了，换一个 AI 程序。' : ''; },
        // 清单晚到：同一个弹窗里重画胶囊和模型，写的称呼、分工不动
        refresh: function () { readBases(); drawChips(); drawModels(); changed(); },
        onChange: function (f) { changed = f; }};
    }

    // 思考档那一行：跟着上面选的程序和模型换。value()：用户在这一行选过时是选的档（空串 = 默认），没碰过、调不了或还不知道时是 null（核心不动存着的；换了模型核心自己清掉）
    function effortRow(picker, cur) {
      var wrap = el(doc, 'div', 'bw-field bw-effort');
      var sel = el(doc, 'select', 'bw-select bw-effort-select'); sel.setAttribute('aria-label', '思考档');
      var note = el(doc, 'p', 'bw-effort-note'), hint = el(doc, 'p', 'bw-effort-hint', '档越高，想得越深、回得越慢，也越花钱或费额度。下一轮起生效。');
      var orig = String(cur || ''), val = orig, info = {how: 'unknown', levels: []}, first = null, touched = false;
      function draw() {
        var pm = picker.value(), b = findBase(S.bases, pm.base), name = b ? BASE_LABEL[String(b.name).toLowerCase()] || b.title || b.name : '';
        info = effortOf(S.bases, pm.base, pm.model);
        var key = pm.base + '\n' + pm.model; if (first === null) first = key;
        if (!touched) val = key === first ? orig : '';   // 换了程序或模型：从默认开始，不把上一个的档带过去；清单晚到时存着的档不丢
        if (info.how === 'flag' && info.levels.indexOf(val) < 0) val = '';
        var opts = [el(doc, 'option', '', info.now ? effortSaid(info, 'now', EFFORT_WORD[info.now], '默认（现在：' + EFFORT_WORD[info.now] + '）') : '默认（用 ' + name + ' 自己的设置）')];
        opts[0].value = '';
        info.levels.forEach(function (e) { var o = el(doc, 'option', '', EFFORT_WORD[e]); o.value = e; opts.push(o); });
        sel.replaceChildren.apply(sel, opts); sel.value = val;
        var can = info.how === 'flag', by = can && val ? null : info.by;   // 选了档就是小薇送的，不说没替他开
        sel.title = val || info.now ? effortSaid(info, 'tip', EFFORT_WORD[val || info.now], '') : '';
        note.title = by ? by[1] : '';
        note.textContent = by ? by[0] : info.how === 'own_settings' ? name + ' 只能在自己的设置里改思考档，小薇不能按成员单独调。'
          : info.how === 'on' ? '这个模型思考一直开着，只是不分档。'
          : info.how === 'unverified' ? '小薇没关这个模型的思考，但确认不了它开没开、有几档。'
          : info.how === 'cannot' ? formatModelBar(pm.base, pm.model, S.bases).modelLabel + ' 本来就不支持思考，照样能干活。'
          : info.how === 'none' ? name + ' 不支持在小薇里调档，思考开没开、开多少都照它自己的设置。' : '';
        wrap.classList.toggle('hidden', info.how === 'unknown');
        sel.classList.toggle('hidden', !can); hint.classList.toggle('hidden', !can); note.classList.toggle('hidden', !note.textContent);
      }
      sel.addEventListener('change', function () { val = sel.value; touched = true; draw(); });
      wrap.append(el(doc, 'span', 'bw-label', '思考档'), sel, note, hint);
      draw();
      return {node: wrap, sel: sel, redraw: draw, value: function () { return info.how === 'flag' && touched ? val : null; }};
    }

    function roSwitch(on) {
      var row = el(doc, 'div', 'bw-switch-row');
      var sw = button(doc, 'bw-switch' + (on ? ' is-on' : ''));
      sw.setAttribute('role', 'switch'); sw.setAttribute('aria-checked', on ? 'true' : 'false'); sw.setAttribute('aria-label', '只读');
      sw.append(el(doc, 'span', 'bw-switch-knob'));
      var txt = el(doc, 'div', 'bw-switch-text');
      txt.append(el(doc, 'b', '', '只读'), el(doc, 'span', '', '让它只看不改。Antigravity 真的只能看项目文件；别家改了，会停下它并告诉你，运行命令、看项目外文件不事先拦。'));
      var val = !!on;
      function set(v) { val = !!v; sw.classList.toggle('is-on', val); sw.setAttribute('aria-checked', val ? 'true' : 'false'); }
      sw.addEventListener('click', function () { set(!val); });
      row.append(txt, sw);
      return {node: row, sw: sw, value: function () { return val; }, set: set};
    }

    function openDialog(mode, seat) {
      closeDialog();
      var isEdit = mode === 'edit', id = isEdit ? idOf(seat) : '';
      var c = isEdit ? colorOf(id) : {ring: '#6b7590', tile: '#e4e7ec'};
      var host = doc.body || container;
      var mask = el(doc, 'div', 'bw-mask');
      if (S.theme) mask.setAttribute('data-theme', S.theme);
      var box = el(doc, 'div', 'bw-dialog' + (isEdit ? ' bw-dialog--edit' : ' bw-dialog--create'));
      box.setAttribute('role', 'dialog'); box.setAttribute('aria-modal', 'true');
      box.setAttribute('aria-label', isEdit ? '编辑' + titleOf(seat) : '加成员');
      colorVars(box, c);

      var head = el(doc, 'header', 'bw-dlg-head');
      var hav = el(doc, 'span', 'bw-dlg-av');
      if (isEdit) hav.append(avatar(doc, seat, 44, {pack: S.pack, still: true, seats: S.seatList}));
      else hav.append(icon(doc, 'plus', 'bw-ic--plus'));
      var ht = el(doc, 'div', 'bw-dlg-titles');
      ht.append(el(doc, 'b', 'bw-dlg-title', isEdit ? '编辑成员' : '加成员'));
      if (isEdit && isViola(seat)) ht.append(el(doc, 'span', 'bw-dlg-sub', 'Viola'));
      var x = button(doc, 'bw-x', undefined, closeDialog); x.setAttribute('aria-label', '关闭'); x.append(icon(doc, 'close'));
      head.append(hav, ht, x);

      var form = el(doc, 'div', 'bw-form');
      var tIn = el(doc, 'input', 'bw-input bw-in-title'); tIn.type = 'text'; tIn.setAttribute('maxlength', String(TITLE_MAX));
      tIn.setAttribute('placeholder', isEdit ? titleOf(seat) : '比如：剪辑、审稿、调研');
      tIn.value = isEdit ? String(seat.title || '') : '';
      var aIn = el(doc, 'textarea', 'bw-input bw-in-about'); aIn.setAttribute('rows', '2'); aIn.setAttribute('maxlength', String(ABOUT_MAX));
      aIn.setAttribute('placeholder', '写清负责什么、交出什么');
      aIn.value = isEdit ? String(seat.about || '') : '';
      var count = el(doc, 'span', 'bw-count');
      function recount() { count.textContent = Array.from(String(aIn.value || '')).length + ' / ' + ABOUT_MAX; }
      aIn.addEventListener('input', recount); recount();
      var picker = basePicker(isEdit ? seat.base : '', isEdit ? seat.model : '');   // 加成员：basePicker 自己挑第一家能用的
      var ro = roSwitch(isEdit ? seat.read_only === true : false);
      var effort = effortRow(picker, isEdit ? seat.effort : '');
      var err = el(doc, 'p', 'bw-err'); err.setAttribute('role', 'alert');

      form.append(field('称呼', tIn), field('分工', aIn, count));
      var pf = el(doc, 'div', 'bw-field'); pf.append(el(doc, 'span', 'bw-label', 'AI 程序与模型'), picker.node);
      form.append(pf, effort.node, ro.node, err);

      var actions = null;
      if (isEdit) {
        actions = el(doc, 'div', 'bw-dlg-actions');
        var st = statusOf(seat);
        var logB = button(doc, 'bw-act bw-act--log', undefined, function () { call('onOpenLog', id); closeDialog(); });
        logB.append(icon(doc, 'log'), el(doc, 'span', '', '看干活记录'));
        var stopB = button(doc, 'bw-act bw-act--stop', undefined, function () { call('onStopSeat', id); closeDialog(); });
        stopB.append(icon(doc, 'stop'), el(doc, 'span', '', '让' + titleOf(seat) + '停下'));   // 和说话框上方「让谁停下」同一个叫法
        stopB.disabled = !st.busy; if (!st.busy) stopB.title = '它现在没在干活';
        actions.append(logB, stopB);
        if (!isViola(seat)) {
          var armed = false, removeJob;
          var rmLabel = el(doc, 'span', '', '移除成员');
          var rmB = button(doc, 'bw-act bw-act--danger bw-act--remove', undefined, function () {
            var job = seatById(id)?.job;
            if (!armed || job !== removeJob) { armed = true; removeJob = job; rmB.classList.add('is-armed'); rmLabel.textContent = job == null ? '确认移除成员' : '停下并移除成员'; later(function () { if (armed) { armed = false; rmB.classList.remove('is-armed'); rmLabel.textContent = '移除成员'; } }, 4000); return; }
            busy(true);
            call('onRemoveSeat', id, removeJob).then(function () { if (dialog && dialog.mask === mask) closeDialog(); }, function (e) { busy(false); showErr(e); });
          });
          rmB.append(icon(doc, 'trash'), rmLabel);
          actions.append(rmB);
        }
      }

      var foot = el(doc, 'footer', 'bw-dlg-foot');
      var cancel = button(doc, 'bw-btn bw-btn--ghost', '取消', closeDialog);
      var ok = button(doc, 'bw-btn bw-btn--accent bw-save', isEdit ? '保存' : '加入项目', submit);
      // 它手上的活正在跑时，换程序、换模型或开关只读要先停下它（原来不说一声就停了，对话里冒出「你停掉了」）
      var stopNote = el(doc, 'p', 'bw-stop-note hidden');
      function moving() {
        if (!isEdit) return false;
        var g = statusOf(seat).group, running = (g === 'work' || g === 'think' || g === 'quiet') && seat.job !== null && seat.job !== undefined;
        var pm = picker.value();
        return running && (pm.base !== seat.base || pm.model !== seat.model || ro.value() !== (seat.read_only === true));
      }
      var shownJob;
      function restate() {
        var m = moving();
        shownJob = m ? seat.job : null;
        stopNote.textContent = m ? titleOf(seat) + '正在干活：保存会先让它停下手上这件，做到一半的东西留在文件夹里，再按新的设置接着用。' : '';
        stopNote.classList.toggle('hidden', !m);
        if (!sending) ok.textContent = isEdit ? (m ? '停下并保存' : '保存') : '加入项目';
      }
      picker.onChange(function () { effort.redraw(); restate(); }); ro.sw.addEventListener('click', restate);
      form.append(stopNote);
      foot.append(cancel, ok);

      box.append(head, form);
      if (actions) box.append(actions);
      box.append(foot);
      mask.append(box);
      mask.addEventListener('mousedown', function (ev) { if (ev.target === mask) closeDialog(); });
      host.append(mask);

      function showErr(e) { err.textContent = typeof e === 'string' ? e : (e && (e.why || e.message)) || '没保存成，再试一次'; err.classList.add('is-on'); }
      function busy(on) { ok.disabled = on; box.classList.toggle('is-busy', on); }
      function validate() {
        var title = String(tIn.value || '').trim(), about = String(aIn.value || '').trim(), pm = picker.value();
        if (!isEdit && !title) return {why: '先给它起个称呼', focus: tIn};
        if (Array.from(title).length > TITLE_MAX) return {why: '称呼最多 ' + TITLE_MAX + ' 个字', focus: tIn};
        var clash = S.seats.filter(function (s) { return idOf(s) !== id && title && titleOf(s) === title; })[0];
        if (clash) return {why: '已经有叫「' + title + '」的成员了，换个称呼', focus: tIn};
        if (Array.from(about).length > ABOUT_MAX) return {why: '分工最多 ' + ABOUT_MAX + ' 个字', focus: aIn};
        if (!pm.base) return {why: '选一个 AI 程序', focus: null};
        var unchanged = isEdit && pm.base === seat.base && pm.model === seat.model;   // 只改称呼、分工：原来那家现在怎样都照存
        if (!unchanged && picker.outWhy()) return {why: picker.outWhy(), focus: null};
        if (!unchanged && !picker.hasModels()) return {why: '这个 AI 程序还没列出能用的模型，换一个。', focus: null};
        if (picker.hasModels() && !pm.model) return {why: '选一个模型', focus: null};
        return {title: title, about: about, base: pm.base, model: pm.model};
      }
      var sending = false;
      function submit() {
        if (sending) return;
        var v = validate();
        if (v.why) { showErr(v.why); if (v.focus && v.focus.focus) v.focus.focus(); return; }
        err.textContent = ''; err.classList.remove('is-on');
        var payload = {base: v.base, model: v.model, title: v.title, trade: isEdit ? String(seat.trade || '') : '', about: v.about, read_only: ro.value()};
        if (effort.value() !== null) payload.effort = effort.value();   // 思考档：调不了的不带，核心存着的不动
        if (isEdit) payload = Object.assign({seat: id}, payload);
        var current = isEdit && seatById(id);
        if (current) seat = current;
        var stopping = moving();
        if (stopping && shownJob !== seat.job) { restate(); return; }
        if (stopping) payload.stop_job = seat.job;
        sending = true; busy(true); if (stopping) ok.textContent = '正在停下…';
        call(isEdit ? 'onUpdateSeat' : 'onAddSeat', payload).then(function (r) {
          if (r && r.ok === false) { busy(false); showErr(r.why || '没保存成，再试一次'); return; }
          if (dialog && dialog.mask === mask) closeDialog();
        }, function (e) { busy(false); showErr(e); }).then(function () { sending = false; restate(); }, function () { sending = false; restate(); });
      }
      function onKey(ev) {
        if (ev.key === 'Escape') { if (ev.preventDefault) ev.preventDefault(); closeDialog(); }
        else if (ev.key === 'Enter' && !ev.isComposing && (ev.ctrlKey || ev.metaKey || ev.target === tIn)) { if (ev.preventDefault) ev.preventDefault(); submit(); }   // the one way in for the keyboard
      }
      box.addEventListener('keydown', onKey);
      dialog = {mask: mask, box: box, mode: mode, seat: id, back: doc.activeElement, submit: submit,
        fields: {title: tIn, about: aIn, readOnly: ro, picker: picker, effort: effort, error: err, save: ok}};
      if (tIn.focus) tIn.focus();
      call('onDialogOpen', mode);   // 页面借这一下重查一次能用的 AI 程序（刚装好、刚登录的也认得出）
      return dialog;
    }

    function openEdit(seatName) {
      var seat = seatById(String(seatName || ''));
      if (!seat) return null;
      return openDialog('edit', seat);
    }
    function openCreate() { return openDialog('create', null); }

    function update(next) {
      next = next || {};
      if (Array.isArray(next.seats)) S.seats = next.seats.slice();
      var loading = next.basesLoading !== undefined && !!next.basesLoading !== !!S.basesLoading;
      if (next.basesLoading !== undefined) S.basesLoading = !!next.basesLoading;
      if (Array.isArray(next.bases)) { var fresh = JSON.stringify(next.bases) !== JSON.stringify(S.bases); S.bases = next.bases.slice(); if ((fresh || loading) && dialog && dialog.fields.picker.refresh) dialog.fields.picker.refresh(); }
      else if (loading && dialog && dialog.fields.picker.refresh) dialog.fields.picker.refresh();
      if (next.pack !== undefined) S.pack = next.pack;
      if (next.activeSeat !== undefined) S.activeSeat = String(next.activeSeat || '');
      if (next.theme !== undefined) {
        S.theme = next.theme === 'dark' || next.theme === 'light' ? next.theme : '';
        if (S.theme) wall.setAttribute('data-theme', S.theme); else if (wall.removeAttribute) wall.removeAttribute('data-theme');
        if (dialog) { if (S.theme) dialog.mask.setAttribute('data-theme', S.theme); else if (dialog.mask.removeAttribute) dialog.mask.removeAttribute('data-theme'); }
      }
      render();
      return api;
    }
    function destroy() {
      closeDialog();
      timers.forEach(clearTimeout); timers = [];
      if (wall.remove) wall.remove();
      cards = {};
    }

    var api = {update: update, openEdit: openEdit, openCreate: openCreate, destroy: destroy, close: closeDialog,
      // 给测试和接线方看的：当前弹窗（没有就是 null）和墙本身
      get dialog() { return dialog; }, el: wall};
    render();
    return api;
  }

  var BadgeWall = {
    mount: mount,
    formatModelBar: formatModelBar, titleOfModel: titleOfModel, effortOf: effortOf, effortSaid: effortSaid, EFFORT_WORD: EFFORT_WORD,
    pickSeatColor: pickSeatColor,
    seatColors: seatColors,
    characterOf: characterOf,
    renderMentionItem: renderMentionItem,
    renderMentionRow: renderMentionItem,
    statusOf: statusOf,
    _prettyModelId: prettyModelId,
    BASE_LABEL: BASE_LABEL
  };
  root.BadgeWall = BadgeWall;
  if (typeof module === 'object' && module.exports) module.exports = BadgeWall;
})(typeof window !== 'undefined' ? window : globalThis);
