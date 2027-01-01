'use strict';
// 哪些算「成片做完了」。带队的 AI 一件活正常结束以后问一次：finished(项目, 第几件活, {after, idle})，给出这次交出来的成片。
// 片子常常是组员在前面一件活里出的，带队的最后只说一句，所以往回看到 after（这次开软件第一次看到这个项目的时刻）：带队的话里提到它，或者大家都停下了（idle），就算交出来了。
// 有出片记录的看记录：整片、不是试看、不是只出声音、不是只出一段，而且文件还是那一次出的那一份（编号、大小、修改时间都对得上）。
// 没有出片记录的（AI 自己渲染的）只认它最后那句话点了名交出去的，而且放在交片的地方或者名字写明是成片；小样、单个镜头、处理过的素材都不算。
// 宁可少提一条：没认出来的片子，对话里的卡照样能点「开始审片」。
const inside = require('../inside.cjs'), record = require('./record.cjs');
const fs = require('node:fs');

const FILM = /\.(mp4|mov|m4v|webm|mkv)$/i;
// 这些文件夹里的不是要交的成片：旧版、备份、草稿、素材、每一段的后期、时间线用的副本
const ASIDE = /(^|\/)(旧版|old|archive|备份|剪映草稿|素材|后期|时间线|看片记录|处理过的素材)\//i;
const TRIAL = /(小样|预览|试看|草稿|样片|preview|draft|proxy|[_\-. (（](?:240|360|480)p)/i;
const HANDED = /^(导出|成片|交付|输出|output|export|exports|final)\//i, NAMED = /(成片|完整版|完整片|最终版|定稿|正片|预演|final)/i;
const SLACK = 2000;   // 文件系统和核心记的时间差一点

const base = rel => String(rel).split('/').pop();
const stampOf = abs => { try { const s = fs.statSync(abs, {bigint: true}); return {id: String(s.ino), size: String(s.size), mtime: String(s.mtimeNs)}; } catch { return null; } };
const same = (a, b) => !!a && !!b && ['id', 'size', 'mtime'].every(k => a[k] === b[k]);
const keyOf = f => f.rel.toLowerCase() + '|' + f.size + '|' + f.mtime;
const face = f => f.width && f.height ? (f.height > f.width ? 'tall' : f.height === f.width ? 'square' : 'wide') : '';

// 项目里现在这一份：{rel, size, mtime}；不在了、出了项目都是 null
function now(folder, rel) {
  if (typeof rel !== 'string' || !FILM.test(rel)) return null;
  const hit = inside.stat(folder, rel);
  return hit && hit.st.isFile() && hit.st.size > 0 ? {rel: hit.rel, abs: hit.abs, size: hit.st.size, mtime: Math.round(hit.st.mtimeMs)} : null;
}
function shape(hit, one, extra) {
  const {abs, ...f} = hit, fps = Array.isArray(one && one.fps) && one.fps[1] ? one.fps[0] / one.fps[1] : null;
  return {...f, name: base(f.rel).replace(/\.[^.]+$/, ''), width: one && one.width || null, height: one && one.height || null, fps,
    seconds: fps && one.frames ? Math.round(one.frames / fps * 1000) / 1000 : null, box: null, episode: null, ...extra};
}

// 试看、只出声音、只出一段
const part = ({req, res}) => res.range != null || !!req.ranges || ['draft', 'sound', 'start', 'end'].some(k => req[k] != null && req[k] !== '');
// 一次出片交出来的整片。不是整片给空
function whole(folder, rec) {
  const {req, res} = rec;
  if (res.ok !== true || res.state !== 'done' || part(rec)) return [];
  const without = Array.isArray(req.without) && req.without.length > 0;
  // --also 一次出几个画幅，各算一条；--variants 的无字幕、480p 是跟着主版的，不单独提
  const all = [res, ...(Array.isArray(res.more) ? res.more : []).filter(m => m && m.ok === true && m.state === 'done' && !m.variant)], out = [];
  for (const one of all) {
    const hit = now(folder, one.file);
    if (!hit || ASIDE.test(hit.rel) || !same(one.stamp, stampOf(hit.abs))) continue;   // 出完以后又被换过、改过：不是这一份
    out.push({...shape(hit, one, {box: rec.box, episode: typeof req.file === 'string' ? req.file : null}), without, order: rec.mtime});
  }
  return out;
}

// 时间线里当素材用着的文件：AI 渲染出来塞进时间线的一段，不是成片
function usedBy(folder) {
  const used = new Set();
  for (const d of inside.list(folder, '时间线')) {
    if (!d.file || !/\.json$/i.test(d.name)) continue;
    let doc; try { const got = inside.readCapped(folder, '时间线/' + d.name, 16 * 1024 * 1024); doc = got && !got.big && JSON.parse(got.text); } catch { continue; }
    for (const t of doc && Array.isArray(doc.tracks) ? doc.tracks : []) for (const c of t && Array.isArray(t.clips) ? t.clips : []) if (c && typeof c.media === 'string') used.add(c.media.replace(/\\/g, '/').toLowerCase());
  }
  return used;
}

async function finished(folder, number, {after = null, idle = false} = {}) {
  const job = await record.job(folder, number);
  if (!job || job.v.status !== 'done') return [];
  const started = job.mtime - (Number(job.v.seconds) || 0) * 1000 - SLACK;
  const told = (Array.isArray(job.v.delivered) ? job.v.delivered : []).filter(x => typeof x === 'string').map(x => x.replace(/\\/g, '/'));
  const from = Number.isFinite(after) ? Math.min(after, started) : started;
  const all = (await record.exportsSince(folder, from)).filter(r => r.mtime <= job.mtime + SLACK).flatMap(r => whole(folder, r));
  // 话里点没点它的名：长的名字先找，找到就从话里划掉，免得「海边_无字幕」顺带把「海边」也算上
  const named = new Set(told.map(x => x.toLowerCase())); let said = String(job.v.reply || '').toLowerCase();
  for (const f of [...all].sort((a, b) => b.name.length - a.name.length)) { const s = f.name.toLowerCase(); f.named = s.length > 1 && said.includes(s) || named.has(f.rel.toLowerCase()); if (s.length > 1) said = said.split(s).join(' '); }
  const made = all.filter(f => f.named || idle || f.order >= started);
  const loose = told.map(x => now(folder, x)).filter(Boolean).filter(h => !made.some(f => f.rel === h.rel) && !ASIDE.test(h.rel) && !TRIAL.test(base(h.rel)) && (HANDED.test(h.rel) || NAMED.test(base(h.rel))));
  // 这件活里出过片、可最后交的是另一个（出完又拼了片头片尾）：听它最后那句话的
  if (loose.length && !made.some(f => f.named)) {
    const known = await Promise.all((await record.exportsSince(folder, 0)).map(r => [r.res, ...(Array.isArray(r.res.more) ? r.res.more : [])].map(o => o && String(o.file).toLowerCase())));
    const part = new Set(known.flat()), used = usedBy(folder);   // 出片记录里有、可上面没认成整片的，就是试看或者一小段
    const ok = loose.filter(h => !part.has(h.rel.toLowerCase()) && !used.has(h.rel.toLowerCase()));
    if (ok.length) return ok.slice(0, 1).map(h => shape(h, null));
  }
  // 同一集同一种画幅只留一条：点了名的先要，再要没藏轨道的，再要最后出的
  const best = new Map();
  for (const f of made) {
    const k = f.episode + '|' + face(f), b = best.get(k);
    if (!b || (f.named - b.named || b.without - f.without || f.order - b.order) >= 0) best.set(k, f);
  }
  return [...best.values()].map(({named: _n, without: _w, order: _o, ...f}) => f);
}

// 没记过账的（这一版软件以前做的、别处拿来的）只看名字像不像一条要交的片子：对话里那张卡照样能点「开始审片」，只是不提醒
const fits = rel => { const r = String(rel || '').replace(/\\/g, '/'); return FILM.test(r) && !ASIDE.test(r) && !TRIAL.test(base(r)); };
// 弹出来之前、点进去之前再看一眼：文件还在，而且还是那一份
function still(folder, f) { const h = f && now(folder, f.rel); return !!h && h.size === f.size && h.mtime === f.mtime; }
// 记过的那一版现在在哪：没动就在原处；出新版时旧的会被挪进 导出/旧版/，按大小和修改时间认回来。找不到给 null
function where(folder, f) {
  if (!f || typeof f.rel !== 'string') return null;
  if (still(folder, f)) return f.rel;
  const dir = f.rel.includes('/') ? f.rel.slice(0, f.rel.lastIndexOf('/')) : '', fits = [];
  for (const at of [dir && dir + '/旧版', '导出/旧版'].filter((x, i, a) => x && a.indexOf(x) === i)) for (const d of inside.list(folder, at)) {
    if (!d.file || !FILM.test(d.name)) continue;
    const h = now(folder, at + '/' + d.name);
    if (h && h.size === f.size && h.mtime === f.mtime) fits.push(h.rel);
  }
  const stem = base(f.rel).replace(/\.[^.]+$/, '').toLowerCase();
  return fits.find(r => base(r).toLowerCase().startsWith(stem)) || fits[0] || null;
}

// 导出/ 里这个时刻以后新出来的片子：没记过账的（用户自己在剪辑页导的、做到一半停下的那件活出的）也在里面，小样不算。刚开始写、还是空的也算：不等它写完
async function since(folder, t) {
  const out = []; let n = 0;
  for (const d of inside.list(folder, '导出')) {
    if (!d.file || !fits('导出/' + d.name)) continue; if (++n % 50 === 0) await new Promise(ok => setImmediate(ok));
    const h = inside.stat(folder, '导出/' + d.name), mtime = h ? Math.round(h.st.mtimeMs) : 0; if (mtime > t) out.push({rel: h.rel, size: h.st.size, mtime});
  }
  return out;
}

// 页面顶上的「审片」和审片页里换片用：项目里现在有的成片，新的在前。账上记过的（known，放在哪个文件夹都算），加上交片的那几个文件夹里名字像成片的；
// 出片记录写明是试看、只出了一段的不算
const SHELF = /^(导出|成片|交付|输出|output|export|exports|final)$/i;
async function all(folder, known = []) {
  const parts = new Map(), got = new Map(), add = rel => { const h = now(folder, rel); if (h) got.set(h.rel.toLowerCase(), {rel: h.rel, mtime: h.mtime}); };
  for (const r of (await record.exportsSince(folder, 0)).sort((a, b) => a.mtime - b.mtime)) for (const one of [r.res, ...(Array.isArray(r.res.more) ? r.res.more : [])]) if (one && typeof one.file === 'string') parts.set(one.file.replace(/\\/g, '/').toLowerCase(), part(r));
  let top = []; try { top = fs.readdirSync(folder, {withFileTypes: true}); } catch {}
  for (const d of top) if (d.isDirectory() && SHELF.test(d.name)) for (const x of inside.list(folder, d.name)) { const rel = d.name + '/' + x.name; if (x.file && fits(rel) && !parts.get(rel.toLowerCase())) add(rel); }
  for (const f of known) { const rel = where(folder, f); if (rel && !ASIDE.test(rel)) add(rel); }
  return [...got.values()].sort((a, b) => b.mtime - a.mtime);
}

module.exports = {finished, fits, since, still, where, now, keyOf, face, all};
