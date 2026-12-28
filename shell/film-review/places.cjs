'use strict';
// 片子里的一刻、一段，对到时间线和素材上：
// - pieces：这一段里用到的是时间线上哪几个片段，每段对应素材的第几秒到第几秒。变速、倒放、定格和剪辑页放片子是同一套算法（model.js 的 sourceTime，只是不减它为了取帧减掉的那一毫秒）；
// - moved：时间线改过以后，原来那一刻、那一段现在在哪。认的是「同一份素材的同一刻」，不照原来的秒数硬跳。
// 片子里的时间就是出这一版时的时间线时间（整片从 0 开始出）。一段都是 [开头, 结尾)，结尾那一帧不算在里面。
const M = require('../cut/model.js');

const r3 = v => Math.round(v * 1000) / 1000, end = c => c.start + c.duration;
// 第 t 秒是第几帧：那一刻屏幕上的那一帧。记的时间只到毫秒，差一点到整帧的算到整帧
const frameOf = (t, fps) => Math.max(0, Math.floor(t * fps + 0.05));
const rated = (doc, fps) => fps > 0 ? fps : doc && doc.canvas && doc.canvas.fps > 0 ? doc.canvas.fps : 30;
const isClip = c => c && typeof c === 'object' && Number.isFinite(c.start) && Number.isFinite(c.duration) && c.duration > 0 && !c.hidden;
const full = c => ({in: 0, speed: 1, ...c, ...(Number.isFinite(c.speed) && c.speed > 0 ? {} : {speed: 1}), ...(Number.isFinite(c.in) ? {} : {in: 0})});

function rows(doc) {
  const out = [];
  for (const [i, tr] of (doc && Array.isArray(doc.tracks) ? doc.tracks : []).entries()) {
    if (!tr || tr.hidden || !Array.isArray(tr.clips) || tr.kind === 'audio' && tr.muted) continue;
    for (const c of tr.clips) if (isClip(c)) out.push({track: tr, order: tr.main ? -1 : i, clip: full(c)});
  }
  return out;
}
// 片段在时间线第 t 秒放的是素材第几秒；图片、定格一直是同一处
const src = (c, t) => c.freeze ? c.in : c.reverse ? c.in + (end(c) - t) * c.speed : c.in + (t - c.start) * c.speed;

// 一段（b 不给就是一刻）里有哪些片段。主轨在最前，其余照轨道的先后；字幕给字，画面和声音给素材的起止秒
function pieces(doc, a, b, fps) {
  const f = rated(doc, fps), half = 0.25 / f, out = [];
  a = frameOf(a, f) / f; const stop = b > a ? b : a + 1 / f;
  for (const {track, order, clip: c} of rows(doc)) {
    const from = Math.max(a, c.start), to = Math.min(stop, end(c));
    if (to - from <= half) continue;   // 只沾到边上不到半帧的不算
    const one = {id: c.id || null, track: track.id || null, kind: track.kind, main: track.main === true, order, from: r3(from), to: r3(to)};
    if (typeof c.shot === 'string' && c.shot) one.shot = c.shot;
    if (typeof c.text === 'string') one.text = c.text;
    else if (c.solid) one.solid = c.solid; else if (c.adjust) one.adjust = true;
    if (typeof c.media === 'string') {
      one.media = c.media;
      const x = src(c, from), y = c.freeze ? x : src(c, to);
      one.src = r3(Math.min(x, y)); one.src_to = r3(Math.max(x, y)); one.speed = c.speed;
      if (c.reverse) one.reverse = true; if (c.freeze) one.freeze = true;
    }
    out.push(one);
  }
  return out.sort((x, y) => x.order - y.order || x.from - y.from).map(({order: _o, ...p}) => p);
}

// 这一刻画面上最该认的那个片段：主轨先，再是上面的画面轨
function anchor(doc, t, kind = 'video') {
  const at = rows(doc).filter(r => r.track.kind === kind && !r.clip.adjust && t >= r.clip.start - M.EPS && t < end(r.clip) - M.EPS);
  return at.sort((x, y) => x.order - y.order)[0] || null;
}
// 旧时间线第 t 秒的画面，在新时间线的第几秒（at），原来的一秒现在占几秒（k）。没了给 null
function same(oldDoc, newDoc, t, fps, kind = 'video') {
  const from = anchor(oldDoc, t, kind);
  if (!from) return null;
  const c = from.clip, inside = t - c.start, half = 0.5 / rated(newDoc, fps), fits = [];
  for (const {track, clip: n} of rows(newDoc)) {
    if (track.kind !== kind || (n.media || null) !== (c.media || null) || !c.media && n.id !== c.id) continue;
    let at;
    if (!c.media || c.freeze || n.freeze) {   // 图片、纯色、定格：画面不走，按进到片段里多久对
      if (!!c.freeze !== !!n.freeze || c.media && Math.abs(c.in - n.in) > half || inside > n.duration + half) continue;
      at = n.start + Math.min(inside, Math.max(0, n.duration - 2 * half));
    } else {
      const s = src(c, t);
      at = n.reverse ? end(n) - (s - n.in) / n.speed : n.start + (s - n.in) / n.speed;
      if (at < n.start - half || at > end(n) - half) continue;
      at = Math.max(n.start, at);
    }
    fits.push({at, k: c.media && !c.freeze && !n.freeze ? c.speed / n.speed : 1, near: (n.id === c.id ? 0 : 1e6) + Math.abs(at - t)});
  }
  return fits.length ? fits.sort((x, y) => x.near - y.near)[0] : null;
}
// 旧的一刻或一段，在新时间线里的位置：{t, end_t, cut}。cut：all 是整段都剪掉了（t 是它原来所在的接口），part 是剪掉了一部分，null 是都在
function moved(oldDoc, newDoc, a, b, fps) {
  const f = rated(oldDoc, fps), g = rated(newDoc, 0), total = M.duration({tracks: rows(newDoc).map(r => ({clips: [r.clip]}))});
  const snap = t => Math.min(Math.max(0, Math.round(t * g) / g), Math.max(0, total - 1 / g));
  // 本来就没有画面片段的地方（黑着屏只有旁白）不是剪掉了：跟着前后最近的画面走，前后都没有就跟着那里的声音，再没有就还在原来那一秒
  const sides = new Map(), side = (t, d) => {
    const from = [...new Set(rows(oldDoc).filter(r => r.track.kind === 'video' && !r.clip.adjust).map(r => d < 0 ? end(r.clip) - 0.5 / f : r.clip.start))].filter(x => d < 0 ? x < t : x > t).sort((x, y) => d < 0 ? y - x : x - y)[0];
    if (from === undefined) return null; const k = d + '|' + from; if (!sides.has(k)) sides.set(k, same(oldDoc, newDoc, from, g)); const x = sides.get(k); return x && {at: x.at + (t - from), k: 1, near: 0};
  };
  const at = t => anchor(oldDoc, t) ? same(oldDoc, newDoc, t, g) : side(t, -1) || side(t, 1) || same(oldDoc, newDoc, t, g, 'audio') || {at: t, k: 1, near: 0};
  const seam = () => {   // 前面最近还在的一帧的下一帧；前面都没了就看后面
    const step = Math.max(1 / f, 0.1), last = M.duration({tracks: rows(oldDoc).map(r => ({clips: [r.clip]}))});
    for (let t = a - 1 / f; t >= 0; t -= step) { const x = at(t); if (x) return snap(x.at + 1 / g); }
    for (let t = b > a ? b : a + 1 / f; t < last; t += step) { const x = at(t); if (x) return snap(x.at); }
    return snap(a);
  };
  if (!(b > a)) { const x = at(frameOf(a, f) / f); return x ? {t: r6(snap(x.at)), end_t: null, cut: null} : {t: r6(seam()), end_t: null, cut: 'all'}; }
  const first = frameOf(a, f), n = Math.max(1, frameOf(b, f) - first), step = Math.max(1, Math.ceil(n / 600)), hits = [];
  let lost = 0;
  for (let i = 0; i < n; i += step) { const x = at((first + i) / f); if (x) hits.push(x); else lost++; }
  if (step > 1) { const x = at((first + n - 1) / f); if (x) hits.push(x); }   // 抽着看的时候，最后一帧一定看
  if (!hits.length) return {t: r6(seam()), end_t: null, cut: 'all'};
  // 中间插进了很长的别的东西、或者拆开挪到两头：只取还连着的最大那一块，不把不相干的圈进来
  hits.sort((x, y) => x.at - y.at);
  const gap = Math.max(1, (b - a) * 0.5); let best = [hits[0], hits[0], 1], run = best;
  for (let i = 1; i < hits.length; i++) { run = hits[i].at - run[1].at > gap ? [hits[i], hits[i], 1] : [run[0], hits[i], run[2] + 1]; if (run[2] > best[2]) best = run; }
  const from = snap(best[0].at), to = Math.min(total, Math.round((best[1].at + best[1].k / f) * g) / g);
  return {t: r6(from), end_t: r6(Math.max(to, from + 1 / g)), cut: lost ? 'part' : null};
}
// 旧的一段里，连着、一样快、只是整体挪了位置的那几截：[{from 旧的第几帧, frames, to 新的第几秒}]，长的在前。画面上圈的那一处要照同一刻的画面比，用它
function runs(oldDoc, newDoc, a, b, fps) {
  const f = rated(oldDoc, fps), g = rated(newDoc, 0), first = frameOf(a, f), n = Math.max(1, b > a ? frameOf(b, f) - first : 1), out = [];
  let cur = null;
  for (let i = 0; i < n && i < 20000; i++) {
    const x = same(oldDoc, newDoc, (first + i) / f, g), ok = x && Math.abs(x.k - 1) < 1e-6;
    if (ok && cur && Math.abs(x.at - cur.to - cur.frames / f) < 0.5 / f) cur.frames++;
    else if (ok) out.push(cur = {from: first + i, frames: 1, to: x.at}); else cur = null;
  }
  return out.sort((x, y) => y.frames - x.frames);
}
const r6 = v => Math.round(v * 1e6) / 1e6;
// 主轨上镜头换的那几处（秒）：进度条上画线、拖选时吸过去用
function cuts(doc) {
  const at = new Set(); for (const {track, clip: c} of rows(doc)) if (track.main && track.kind === 'video') { at.add(r6(c.start)); at.add(r6(end(c))); }
  return [...at].sort((a, b) => a - b).slice(0, 5000);
}

module.exports = {pieces, moved, runs, cuts, frameOf};
