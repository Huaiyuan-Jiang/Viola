'use strict';
// 交给小薇的那段话，和它回话里「第几条改了没有」怎么认。话是普通的话，走平常说话那条路，核心不用改。
// 每条都给准：片子里的起止秒和帧号、现在这份时间线上的起止秒、用到哪几个片段、素材的第几秒到第几秒、圈的像素、那一帧的图。
const P = require('./places.cjs');

const LIMIT = 12000;   // 一次话的长短；放不下的先发前面的，剩下的留在单子上
const secs = t => (Math.round(t * 1000) / 1000).toFixed(3);
const fits = v => Number.isFinite(v);
const ranged = n => fits(n.end_t) && n.end_t > n.t;
const short = s => String(s).replace(/\s+/g, ' ').slice(0, 200);
const two = v => String(Math.round(v * 100) / 100);

function piece(p) {
  const at = secs(p.from) + ' 到 ' + secs(p.to) + ' 秒';
  if (p.text != null) return '字幕「' + p.text.replace(/\s+/g, ' ').slice(0, 60) + '」（片段 ' + p.id + '，' + at + '）';
  if (!p.media) return (p.adjust ? '调色片段 ' : '纯色片段 ') + p.id + '（' + at + '）';
  const how = [p.freeze ? '定格' : '', p.reverse ? '倒放' : '', p.speed && p.speed !== 1 && !p.freeze ? two(p.speed) + ' 倍速' : ''].filter(Boolean).join('，');
  return (p.kind === 'audio' ? '声音' : p.main ? '主画面' : '上层画面') + '片段 ' + p.id + (p.shot ? '「' + p.shot + '」' : '') + '，时间线 ' + at + '，素材 @「' + p.media + '」' +
    (p.freeze ? '第 ' + secs(p.src) + ' 秒' : '第 ' + secs(p.src) + ' 到 ' + secs(p.src_to) + ' 秒') + (how ? '（' + how + '）' : '');
}
// note：看片记录里的一条。film：{fps, doc 出这一版时的时间线, now 现在的时间线, episode, changed 现在这份和出片时不一样了}
function item(note, i, film) {
  // 不知道一秒几帧的（没有出片记录、页面也没量出来）就只给秒，不编帧号
  const fps = film.fps || 0, long = ranged(note), f = t => P.frameOf(t, fps), end = long ? note.end_t : null, L = [];
  L.push('第 ' + (i + 1) + ' 条：' + note.text);
  if (note.re) L.push('- 这是接着上一轮那条说的。那条的意见是「' + short(note.re.text) + '」' + (note.re.why ? '，你回的是「' + short(note.re.why) + '」' : '') + '。');
  L.push('- 片子里的位置：' + (long ? secs(note.t) + ' 到 ' + secs(end) + ' 秒' + (fps ? '，第 ' + f(note.t) + ' 帧到第 ' + (f(end) - 1) + ' 帧' : '') + '，共 ' + two(end - note.t) + ' 秒。说的是这一整段。' : secs(note.t) + ' 秒' + (fps ? '，第 ' + f(note.t) + ' 帧' : '') + '。说的是这一刻。'));
  if (film.doc) {
    let doc = film.doc, a = note.t, b = end;
    if (film.changed && film.now) {
      const m = P.moved(film.doc, film.now, a, b, fps);
      if (m.cut === 'all') L.push('- 出片以后时间线又改过，这' + (long ? '一段' : '一刻') + '现在的时间线里已经没有了，原来的位置在 ' + secs(m.t) + ' 秒。下面是出这一版时用到的片段。');
      else { doc = film.now; a = m.t; b = m.end_t; L.push('- 出片以后时间线又改过，现在在时间线的 ' + secs(a) + (b ? ' 到 ' + secs(b) : '') + ' 秒' + (m.cut === 'part' ? '，有一部分已经剪掉了。' : '。')); }
    }
    const all = P.pieces(doc, a, b, fps), some = all.slice(0, 8);
    if (some.length) L.push('- 时间线上是' + (film.episode ? '（@「' + film.episode + '」）' : '') + '：');
    for (const p of some) L.push('  · ' + piece(p) + '。');
    if (all.length > some.length) L.push('  · 还有 ' + (all.length - some.length) + ' 个片段也在这' + (long ? '一段里' : '一刻') + '。');
  }
  if (Array.isArray(note.box) && Array.isArray(note.size)) {
    const [x, y, w, h] = note.box, at = fits(note.box_t) ? note.box_t : note.t;
    L.push('- 画面上圈的一处：左上角 ' + x + ',' + y + '，宽 ' + w + '，高 ' + h + '（像素，整个画面 ' + note.size[0] + '×' + note.size[1] + '）。是在' + (fps ? '第 ' + f(at) + ' 帧' : ' ' + secs(at) + ' 秒') + '上圈的' + (long ? '，这一段里人和东西会动，圈不跟着动，整段里都是指圈着的这个东西。' : '。'));
  }
  if (note.frame) L.push('- 那一帧的图' + (note.box ? '（圈画在上面）' : '') + '：@「' + note.frame + '」');
  return L.join('\n');
}
function message(film, notes, ref) {
  return ['我看完了 @「' + film.rel + '」，有 ' + notes.length + ' 处要改：', ...(film.replaced ? ['我看的是这个名字上一次出的那一份，现在同名的已经换成新的了。下面的时间照我看的那一份算。'] : []), '', notes.map((n, i) => item(n, i, film)).join('\n\n'), '',
    '时间从片子开头算' + (film.fps ? '，一秒 ' + two(film.fps) + ' 帧，帧号从 0 数' : '') + '。只改这几处，别的地方不要动。改完出一版新的整片。',
    '最后回我的时候，每一条单独写一行，照这个样子写，条数和编号要对上：',
    '第 1 条：改了。怎么改的，一句话。', '第 2 条：没改。为什么没改，一句话。',
    '只改了一部分的写「没改」，说清还差什么。没做成的不要写改了。' + (ref ? '（审片单 ' + ref + '）' : '')].join('\n');
}
// 一次装得下前几条
function fit(film, notes, ref) {
  let n = notes.length;
  while (n > 1 && message(film, notes.slice(0, n), ref).length > LIMIT) n--;
  return notes.slice(0, n);
}

// —— 回话 ——
const NUM = {一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10};
function number(s) {
  if (/^\d+$/.test(s)) return Number(s);
  if (s.length === 1 && NUM[s]) return NUM[s];
  const m = /^([一二三四五六七八九])?十([一二三四五六七八九])?$/.exec(s);
  return m ? (m[1] ? NUM[m[1]] : 1) * 10 + (m[2] ? NUM[m[2]] : 0) : null;
}
const HEAD = /^第?\s*(\d{1,3}|[一二三四五六七八九十]{1,3})\s*(条|处|点|项|[.、．)）:：])\s*[:：,，.、]?\s*/;
const NOT = /^(没有?改|没有?能|没有?做|没动|未改|未能|未处理|未修改|没修|没处理|无法|改不了|不改|暂时?不|做不到|做不了|部分|只改了|改了一部分|改了一半|还没)/;
const YES = /^(已经?|都|全部|全)?(改了|改好|改完|改成|改掉|修改|修好|修了|修复|处理|去掉|去除|删掉|删了|剪短|剪掉|调整|调好|替换|换成|换掉|换了|做了|完成|解决|补上|补了|加上|加了|挪|搞定)|^已经?(按|改|修|去|删|剪|调|换|补|加|挪)/;
// 说了改，同一句里又说没成、只改了一半的：算没说清，不替它记成改了。第一个逗号前面说的多半是这一条的结果，认得宽一点
const FAIL = /失败|没有?(?:做|改|换|弄|剪|修|处理|替换)?成(?![为片])|[改修理复剪短调整换去除删加补做弄挪掉动]不了|[去删擦改修]不掉|(?:改|做|处理|完成)了(?:一半|一部分|部分)|(?:半段|部分|剩下的?|其余的?)[^，,。；;]{0,6}没/, FAIL1 = /没有?找到|还没|只(?:改|做|处理)了/;
const failed = s => FAIL.test(s.split('。')[0]) || FAIL1.test(s.split(/[，,。；;：:]/)[0]);
const strip = s => s.replace(/[*`#>]+|(?<![^\s（(「])_+(?=\S)|(?<=\S)_+(?![^\s，。、：；）)」])/g, '').replace(/^\s*(?:[-•·]\s*)?/, '').replace(/[✅❌✔✖☑️⚠]/gu, '').trim();
// 逐条回完以后的收尾话（新片子叫什么、放在哪），不是最后那条的原因
const CLOSING = /^[（(]?(新版|新的一版|新片|成片|整片|出了|已?导出|以上|都改完|都好了|审片单)|(导出|旧版)\/|\.(mp4|mov|m4v|webm|mkv)(?![a-z])|[_-]v\d+(?!\d)/i;
// 回话里每条写了什么：[{n, did: true|false|null, why}]。认不出是改了还是没改的 did 给 null，照实说「没说清」，不替它猜。
function answers(text, count) {
  const got = new Map(); let cur = null;
  for (const raw of String(text || '').replace(/\r\n?/g, '\n').split('\n')) {
    let row = strip(raw);
    if (!row) { cur = null; continue; }
    if (/^\|.*\|$/.test(row)) row = row.slice(1, -1).split('|').map(strip).filter(Boolean).map((c, i) => i === 0 && number(c.replace(/[第条\s]/g, '')) ? '第' + c.replace(/[第条\s]/g, '') + '条' : c).join('：').replace('条：', '条：');
    const m = HEAD.exec(row), n = m && number(m[1]);
    if (cur && !m && CLOSING.test(row)) { cur = null; continue; }
    if (!n || n > count) { if (cur && !m) cur.why += (cur.why ? ' ' : '') + row; continue; }
    const rest = row.slice(m[0].length).trim(), said = verdict(rest);
    cur = {n, did: said.did, why: said.why};
    // 同一条说了两回：后说的算；后一回没说清的不顶掉前面说清的
    if (!got.has(n) || cur.did !== null || got.get(n).did === null) got.set(n, cur);
  }
  return Array.from({length: count}, (_, i) => got.get(i + 1) || {n: i + 1, did: null, why: ''});
}
function verdict(rest) {
  // 有的会先抄一遍意见再说改了没有，看冒号、逗号、破折号后面那半句
  const tries = [rest, ...[...rest.matchAll(/[：:，,。；;]|——|—|->|→/g)].slice(0, 4).map(m => rest.slice(m.index + m[0].length).trim())];
  for (const t of tries) {
    const s = t.replace(/^[（(【\[「]/, ''), no = NOT.exec(s), yes = !no && YES.exec(s);
    if (!no && !yes) continue;
    if (yes && failed(s)) break;
    const why = s.replace(no ? /^(没有?改|未改|没有?做|不改|没动)(完)?[)）】\]」]?\s*[。.，,：:；;、]?\s*/ : /^(已经?改|(?:已经?|都|全部|全)?(?:改了|改好了?|改完了?|修好了?|修复了?|完成了?|解决了?|搞定了?|处理了?|做了))[)）】\]」]?\s*[。.，,：:；;、]\s*/, '').trim();
    return {did: !no, why};
  }
  return {did: null, why: rest};
}

module.exports = {message, item, fit, answers, LIMIT};
