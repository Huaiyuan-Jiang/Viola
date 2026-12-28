'use strict';
// 小薇说「改了」的那几条，软件自己拿新旧两版的同一处比一下，看不出区别就照实标，不标成「改了」。
// 比的是用户放起来看到、听到的：说一刻的比前后各一秒，说一段的比这一段，圈了画面的只比圈的那一块（照同一刻的画面对，前面剪短了也对得上）。
// 起 ffmpeg 的办法由外面给（run，media.cjs 那一个），比不成就说没比成，不当成变了也不当成没变。
const P = require('./places.cjs'), M = require('./measure.cjs');

const SIDE = 384, MOST = 120, AROUND = 1, LONG = 180, PAD = Math.round(0.04 * M.RATE), ONE = 20000;
const CUT = /剪|删|切|短|长|拖|停顿|重复|快|慢|节奏/;   // 说到声音，可要的是剪短、放快的：长短变了就算改了
const SOUND = /声|静音|音乐|配乐|音量|音效|口播|旁白|噪(?![点波])|吵|(?<!影)响|BGM/i;
const num = v => (Math.round(v * 1e6) / 1e6).toFixed(6);
const near = (a, b) => a > 0 && b > 0 && Math.abs(a - b) < 0.01;

// 缩到多大：长边 384；只看一块时一格至少十来个点，免得把压缩的小误差放大。都凑成 8 的倍数
function shrink(w, h, crop) {
  const k = Math.min(1, SIDE / Math.max(w, h), crop ? 0.4 : 1), to = v => Math.max(16, Math.round(v * k / 8) * 8);
  return [to(w), to(h)];
}
const head = ['-hide_banner', '-nostdin', '-loglevel', 'error', '-threads', '2', '-dts_delta_threshold', '1000000'];   // 最后那个数见 cut/export.cjs 的 GAP
// 从第 at 秒那一帧起取 span 帧，每 step 帧里要 keep 帧。fps 不知道、或者两版不一样时按每秒 15 帧取
// 解码先交给显卡（和剪辑页取小图一样），显卡起不来就不带它再来一遍。不用 -hwaccel auto：有的核显上它一起就崩
const CARD = process.platform === 'win32' ? ['-hwaccel', 'd3d11va'] : process.platform === 'darwin' ? ['-hwaccel', 'videotoolbox'] : [];
function pictureArgs(abs, at, span, fps, step, keep, crop, [w, h], card = CARD) {
  const rate = fps || 15, filters = [];
  if (!fps) filters.push('fps=15');
  if (step > keep) filters.push(`select='lt(mod(n,${step}),${keep})'`);
  if (crop) filters.push('crop=' + [crop[2], crop[3], crop[0], crop[1]].join(':'));
  filters.push('scale=' + w + ':' + h + ':flags=area', 'format=yuv420p');
  return [...head, ...card, '-ss', num(Math.max(0, at - 0.5 / rate)), '-t', num((span + 2) / rate), '-i', abs, '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', filters.join(','), '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'yuv420p', 'pipe:1'];
}
const soundArgs = (abs, at, len) => [...head, '-ss', num(at), '-t', num(len), '-i', abs, '-map', '0:a:0', '-vn', '-sn', '-dn', '-ac', '1', '-ar', String(M.RATE), '-f', 's16le', 'pipe:1'];

async function fetch(run, args, by) {
  const left = by - Date.now(); if (left < 200) throw Error('来不及比了');
  const j = run(args, {max: 64e6}), late = setTimeout(() => j.kill(), Math.min(ONE, left));
  try { return await j.promise; } finally { clearTimeout(late); }
}
// 旧的从 a 秒、新的从 b 秒起，各看 len 秒的画面：每一眼 0、1、2，和每两眼隔几秒
async function pictures(ctx, old, now, a, b, len, crop, dims) {
  const {run, by} = ctx;
  const fps = near(old.fps, now.fps) ? old.fps : 0, rate = fps || 15, n = Math.max(1, Math.round(len * rate)), step = Math.max(1, Math.ceil(n / MOST)), size = dims[0] * dims[1] * 1.5, before = b >= 1 / rate - 1e-6 ? 1 : 0;
  const look = async (abs, at, span, keep) => { const go = card => fetch(run, pictureArgs(abs, at, span, fps, step, keep, crop, dims, card), by), bad = x => x.code !== 0 || x.out.length < size; let r = ctx.plain ? await go([]) : await go(CARD); if (bad(r) && !r.killed && !ctx.plain && CARD.length) { r = await go([]); if (!bad(r)) ctx.plain = true; } if (r.killed || r.code !== 0) throw Error(r.last || '画面没读完'); const o = []; for (let i = 0; i + size <= r.out.length; i += size) o.push(M.cells(r.out.subarray(i, i + size), dims[0], dims[1])); return o; };
  const A = await look(old.abs, a, n, 1), B = await look(now.abs, b - before / rate, n + 2, 3);
  // 新的那边每一眼带上前一帧和后一帧。step 不到 3 时全都取了，按第几帧直接找
  const at = i => step > 3 ? [B[i * 3], B[i * 3 + 1], B[i * 3 + 2]] : [B[i * step + before - 1], B[i * step + before], B[i * step + before + 1]];
  const olds = A.slice(0, Math.ceil(n / step)), news = olds.map((_, i) => at(i).filter(Boolean)), k = news.findIndex(x => !x.length);
  if (!olds.length || k === 0) throw Error('取不出画面');
  // 新片子到头了，旧的还有：后面那几眼没有能对的，frames 算成变了（少了一截）
  return {lv: M.frames(olds, news), every: step / rate};
}
async function sound({run, by}, old, now, a, b, len) {
  const take = async (abs, at) => { const r = await fetch(run, soundArgs(abs, Math.max(0, at), len + 0.1 + (at < 0 ? at : 0)), by);
    if (r.code !== 0 && !r.out.length) { if (/matches no streams|does not contain any stream/i.test(r.last || '')) return null; throw Error(r.last || '取不出声音'); }
    if (r.killed || r.code !== 0) throw Error(r.last || '声音没读完');   // 读到一半停下的，剩下那截不能当成变了
    const x = new Int16Array(r.out.length >> 1); for (let i = 0; i < x.length; i++) x[i] = r.out.readInt16LE(i * 2);
    if (at >= 0) return x; const miss = Math.round(-at * M.RATE), y = new Int16Array(miss + x.length); y.set(x, miss); return y; };
  const x = await take(old.abs, a), y = await take(now.abs, b - PAD / M.RATE);
  if (!x || !y) return {lv: [x || y ? 2 : 0], every: len};   // 两边都没有声音是没变；一边有一边没有是变了
  return {lv: M.sounds(x, y, PAD, Math.max(1, Math.floor(len / M.HOP + 1e-6))), every: M.HOP};
}
const most = lv => lv.reduce((a, b) => Math.max(a, b), 0), WORD = ['same', 'tiny', 'changed'];
// 最长的一截没变的：[开头, 结尾]，相对这一段的秒数
function calm({lv, every}, len) {
  let best = null; for (let i = 0; i < lv.length; i++) { if (lv[i]) continue; let j = i; while (j + 1 < lv.length && !lv[j + 1]) j++; if (!best || j - i > best[1] - best[0]) best = [i, j]; i = j; }
  if (!best) return null; const from = best[0] * every, to = Math.min(len, (best[1] + 1) * every);
  return to - from >= Math.max(0.5, len * 0.25) ? [from, to] : null;
}

// 一条意见。old、now：{abs, fps, seconds, width, height, doc 出那一版时的时间线}。回 {state, picture, sound, length, still, elsewhere}
// state：same 看不出区别，tiny 变了一点，changed 变了，unknown 没比成（why 写着为什么）
async function one(ctx, note, old, now) {
  const matched = !!(old.doc && now.doc), long = note.end_t > note.t, fps = old.fps || 30, r = {state: 'unknown', picture: null, sound: null, length: null, still: null, elsewhere: false};
  const box = Array.isArray(note.box) && Array.isArray(note.size) ? note.box : null, dims = shrink(old.width || note.size && note.size[0] || 1920, old.height || note.size && note.size[1] || 1080);
  const m = matched ? P.moved(old.doc, now.doc, note.t, note.end_t, fps) : {t: note.t, end_t: note.end_t, cut: null}, alike = matched || old.seconds && now.seconds && Math.abs(old.seconds - now.seconds) < 0.1;
  if (m.cut === 'all') return {...r, state: 'changed', picture: 'changed', length: long ? [note.end_t - note.t, 0] : null};
  const len = long ? note.end_t - note.t : 0, now_len = long && m.end_t ? m.end_t - m.t : 0, recut = long && (m.cut === 'part' || Math.abs(now_len - len) > 1.5 / fps);
  const before = long ? 0 : Math.min(AROUND, note.t, m.t), fwd = long ? len : AROUND, ends = [old.seconds ? old.seconds - note.t : fwd, now.seconds ? now.seconds - m.t : fwd], span = before + Math.max(1 / fps, Math.min(fwd, ...ends.filter(v => v > 0)));
  // 特别长的一段抽着看：均匀取十二处，每处两秒
  const spots = span <= LONG ? [[0, span]] : Array.from({length: 12}, (_, i) => [i * (span - 2) / 11, 2]);
  const hear = async () => { let lv = []; for (const [at, L] of spots) lv = lv.concat((await sound(ctx, old, now, note.t - before + at, m.t - before + at, L)).lv); return lv; };
  if (box) {
    // 圈的那一块：旧的哪几帧还在、现在在哪，照同一刻的画面一截一截比
    const cw = Math.max(16, box[2] + box[2] % 2), ch = Math.max(16, box[3] + box[3] % 2), even = (v, top) => { const x = Math.max(0, Math.min(v, top)); return x - x % 2; };
    const crop = [even(box[0], note.size[0] - cw), even(box[1], note.size[1] - ch), cw, ch], parts = matched ? P.runs(old.doc, now.doc, note.t, note.end_t, fps).filter((x, i) => i < 6 && (x.frames >= 3 || !long)) : [{from: P.frameOf(note.t, fps), frames: long ? Math.max(1, P.frameOf(note.end_t, fps) - P.frameOf(note.t, fps)) : 1, to: note.t}];
    if (!parts.length) return {...r, why: '快慢变过，对不上同一刻的画面'};
    const size = [crop[2], crop[3]]; let lv = [], main = null;
    for (const p of parts) { const got = await pictures(ctx, old, now, p.from / fps, p.to, p.frames / fps, crop, shrink(size[0], size[1], true)); lv = lv.concat(got.lv); main = main || {got, p}; }
    r.picture = WORD[most(lv)]; r.state = r.picture;
    // 圈着一个人说「把他的声音关掉」：声音也得听，前后几秒整段听，不分圈里圈外
    if (SOUND.test(note.text)) { r.sound = recut ? 'changed' : WORD[most(await hear())]; if (WORD.indexOf(r.sound) > WORD.indexOf(r.state)) r.state = r.sound; }
    if (r.state === 'same') { const p = parts[0], all = await pictures(ctx, old, now, p.from / fps, p.to, p.frames / fps, null, dims); r.elsewhere = most(all.lv) > 0; }
    else if (long) { const c = calm(main.got, main.p.frames / fps); if (c) r.still = c.map(v => main.p.to + v); }
    return alike || r.state === 'same' ? r : {...r, state: 'unknown', still: null, why: '没有出片记录，对不上位置'};
  }
  // 长短变了、中间剪掉或塞进了东西：放起来就不一样了，不用再一帧帧看
  if (recut) return {...r, state: 'changed', picture: 'changed', length: [len, now_len]};
  let pic = [], first = null;
  for (const [at, L] of spots) { const got = await pictures(ctx, old, now, note.t - before + at, m.t - before + at, L, null, dims); pic = pic.concat(got.lv); first = first || got; }
  const snd = await hear();
  r.picture = WORD[most(pic)]; r.sound = WORD[most(snd)]; r.state = WORD[Math.max(most(pic), most(snd))];
  if (long && spots.length === 1 && r.picture !== 'same') { const c = calm(first, span); if (c) r.still = c.map(v => m.t + v); }
  return alike || r.state === 'same' ? r : {...r, state: 'unknown', still: null, why: '没有出片记录，对不上位置'};
}
// 几条一条条来，一共最多 budget 毫秒；出错的、来不及的那条是 unknown，不连累别的
async function check({run, budget = 60000}, notes, old, now, want) {
  const ctx = {run, by: Date.now() + budget}, out = [];
  for (const [i, n] of notes.entries()) {
    if (want && !want[i]) { out.push(null); continue; }
    try { out.push(await one(ctx, n, old, now)); } catch (e) { out.push({state: 'unknown', picture: null, sound: null, length: null, still: null, elsewhere: false, why: String(e && e.message || e).slice(0, 200)}); }
  }
  return out;
}

// 每条最后标什么。mark：yes 改了，same 没变，no 没改，claimed 小薇说改了可没比成，unsaid 没说清；say 是下面要不要多说一句、说哪一句
function mark(note, answer, seen, newer) {
  if (answer.did === false) return {mark: 'no', say: null};
  if (answer.did === null) return {mark: 'unsaid', say: 'unsaid'};
  if (!newer) return {mark: 'same', say: 'nofilm'};   // 说改了，可没有出新的一版
  if (!seen || seen.state === 'unknown') return {mark: 'claimed', say: 'unchecked'};
  if (seen.state === 'same') return {mark: 'same', say: seen.elsewhere ? 'box' : 'same'};
  if (seen.length && seen.length[1] && !seen.sound && SOUND.test(note.text) && !CUT.test(note.text)) return {mark: 'claimed', say: 'unchecked'};   // 要的是关掉、调小声音，只看见长短变了，声音没听过
  if (seen.length) return {mark: 'yes', say: null};
  // 圈了地方的：圈的那一块看得出变了，也算改了；只有声音该变、偏偏没变的才说没变
  if (SOUND.test(note.text) && seen.sound && !(note.box && seen.picture === 'changed')) { if (seen.sound === 'same') return {mark: 'same', say: 'sound'}; return {mark: 'yes', say: seen.sound === 'tiny' ? 'tiny' : null}; }
  if (seen.state === 'tiny') return {mark: 'yes', say: 'tiny'};
  if (seen.picture === 'same') return {mark: 'yes', say: 'picture'};
  return {mark: 'yes', say: seen.still ? 'still' : null};
}

module.exports = {check, mark, SOUND, _pictureArgs: pictureArgs};
