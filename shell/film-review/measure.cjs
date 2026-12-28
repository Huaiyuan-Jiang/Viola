'use strict';
// 两小段画面、两小段声音差多少。只算数，不起程序。量的是「人看不看得出、听不听得出」，不是逐点一样不一样：
// 同一条片子重编一遍，码率一挪，每个点都会差一点，可一小格一小格的平均几乎不动；真改过的地方，那几格会明显挪开。
const CELL = 4;                         // 缩小以后的画面，每 4×4 个点算一格（1080p 里大约 20 个点见方）
const FAINT = 3, CLEAR = 8;             // 一格的亮度或颜色挪了多少（0 到 255）：3 以下当是重编带来的，8 以上一眼看得出
const HOP = 0.1, RATE = 16000, FFT = 1024, EDGES = [60, 150, 300, 600, 1200, 2400, 4800, 7600], FLOOR = -58;   // 声音每 0.1 秒看一眼，七个频段；比 -58 分贝还轻的当没有
const HEAR_FAINT = 1.2, HEAR_CLEAR = 3;   // 分贝

// 一帧 yuv420p（w、h 是 8 的倍数）：每格的亮度、两个色差的平均，和这一格里亮度起伏多大（看糊了没有、清楚了没有）
function cells(buf, w, h) {
  const cw = w / CELL, ch = h / CELL, n = cw * ch, y = new Float32Array(n), u = new Float32Array(n), v = new Float32Array(n), d = new Float32Array(n), U = w * h, V = U + U / 4, half = w / 2;
  for (let r = 0, i = 0; r < ch; r++) for (let c = 0; c < cw; c++, i++) {
    let s = 0, q = 0;
    for (let a = 0; a < CELL; a++) { const at = (r * CELL + a) * w + c * CELL; for (let b = 0; b < CELL; b++) { const x = buf[at + b]; s += x; q += x * x; } }
    const m = s / 16; y[i] = m; d[i] = Math.sqrt(Math.max(0, q / 16 - m * m));
    const p = r * 2 * half + c * 2; u[i] = (buf[U + p] + buf[U + p + 1] + buf[U + p + half] + buf[U + p + half + 1]) / 4; v[i] = (buf[V + p] + buf[V + p + 1] + buf[V + p + half] + buf[V + p + half + 1]) / 4;
  }
  return {y, u, v, d, n};
}
// 两帧差多少：faint、clear 是挪过那两道线的格子占几成，mean 是全画面平均挪了多少
function apart(a, b) {
  let faint = 0, clear = 0, sum = 0;
  for (let i = 0; i < a.n; i++) {
    const s = Math.abs(a.d[i] - b.d[i]), top = Math.max(a.d[i], b.d[i]);
    const e = Math.max(Math.abs(a.y[i] - b.y[i]), 1.2 * Math.abs(a.u[i] - b.u[i]), 1.2 * Math.abs(a.v[i] - b.v[i]), s > 5 && s > 0.4 * top ? s : 0);
    sum += e; if (e >= FAINT) faint++; if (e >= CLEAR) clear++;
  }
  return {faint: faint / a.n, clear: clear / a.n, mean: sum / a.n};
}
// 0 看不出区别，1 变了一点，2 看得出。最少要有三格一起变，单独一格跳一下不算。
// 线是拿十张风景照量的：同一张图压两遍（质量差得比真出片大得多），浅的到过一成的十分之一，明显的一格都没有；抹掉 60×60 的一小块、换一个字，明显的都在 0.0015 以上
function level(m, n) {
  const few = Math.max(3 / n, 0.0006);
  return m.clear >= few || m.mean >= 4 ? 2 : m.faint >= Math.max(few, 0.015) ? 1 : 0;
}
// 一串帧对一串帧：news[i] 是能和 olds[i] 对的几帧（前一帧、这一帧、后一帧），取差得最少的，免得差一帧就当成变了
function frames(olds, news) { return olds.map((o, i) => { let best = 2; for (const x of news[i] || []) if (x) { best = Math.min(best, level(apart(o, x), o.n)); if (!best) break; } return best; }); }

// —— 声音 ——
const WIN = Float64Array.from({length: FFT}, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / FFT));
function fft(re, im) {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) { let b = n >> 1; for (; j & b; b >>= 1) j ^= b; j ^= b; if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; } }
  for (let len = 2; len <= n; len <<= 1) {
    const a = -2 * Math.PI / len, wr = Math.cos(a), wi = Math.sin(a);
    for (let i = 0; i < n; i += len) for (let k = 0, cr = 1, ci = 0; k < len / 2; k++) {
      const p = i + k, q = p + len / 2, xr = re[q] * cr - im[q] * ci, xi = re[q] * ci + im[q] * cr;
      re[q] = re[p] - xr; im[q] = im[p] - xi; re[p] += xr; im[p] += xi; const t = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = t;
    }
  }
}
const db = p => p > 0 ? Math.max(-90, 10 * Math.log10(p)) : -90;
// 每 0.1 秒：整体多响和七个频段各多响。from 是从第几个采样点开始
function heard(pcm, from, count) {
  const out = [], hop = Math.round(HOP * RATE);
  for (let k = 0; k < count; k++) {
    const band = new Float64Array(EDGES.length - 1); let all = 0;
    for (const at of [from + k * hop, from + k * hop + hop - FFT]) {
      const re = new Float64Array(FFT), im = new Float64Array(FFT);
      for (let i = 0; i < FFT; i++) { const x = at + i >= 0 && at + i < pcm.length ? pcm[at + i] / 32768 : 0; re[i] = x * WIN[i]; }
      fft(re, im);
      for (let i = 1; i < FFT / 2; i++) { const f = i * RATE / FFT, p = (re[i] * re[i] + im[i] * im[i]) * 2 / (FFT * FFT * 0.375) / 2; all += p; for (let b = 0; b < band.length; b++) if (f >= EDGES[b] && f < EDGES[b + 1]) { band[b] += p; break; } }
    }
    out.push({all: db(all), band: Array.from(band, db)});
  }
  return out;
}
// 每 0.1 秒差多少分贝：整体的，和差得最多的那个频段（频段要差得多一倍才算，压缩本来就会动它）。
// 比这一段最响的地方轻三十分贝以上的，人耳被盖住了，压缩也动得最多，不拿它说事
function differ(a, b) {
  const floor = Math.max(FLOOR, Math.max(...a.map(x => x.all), ...b.map(x => x ? x.all : -90)) - 30);
  return a.map((x, i) => {
    const z = b[i], lift = v => Math.max(v, floor);
    if (!z) return 0;
    let e = Math.abs(lift(x.all) - lift(z.all));
    x.band.forEach((v, k) => { e = Math.max(e, Math.abs(lift(v) - lift(z.band[k])) / 2); });
    return e;
  });
}
// 两段采样（Int16Array，新的前后各多带 pad 个点）：每 0.1 秒一个 0、1、2。整段一起前后挪半帧到一帧，取最贴的那次
function sounds(old, now, pad, count) {
  const a = heard(old, 0, count); let best = null;
  for (const s of [0, -pad, pad, -pad >> 1, pad >> 1]) { const d = differ(a, heard(now, pad + s, count)), sum = d.reduce((x, y) => x + Math.min(y, 6), 0); if (!best || sum < best.sum - 1e-9) best = {sum, d}; }
  const d = best.d, soft = d.filter(e => e >= HEAR_FAINT).length >= count / 2;
  // 听得出：连着两格（0.2 秒）都差得多，只跳一格的多半是起音正好跨在格子边上。差得不多的，要有一半以上都差才算「变了一点」
  return d.map((e, i) => e >= HEAR_CLEAR && (count < 3 || d[i - 1] >= HEAR_CLEAR || d[i + 1] >= HEAR_CLEAR) ? 2 : soft && e >= HEAR_FAINT ? 1 : 0);
}

module.exports = {cells, apart, level, frames, sounds, heard, CELL, HOP, RATE};
