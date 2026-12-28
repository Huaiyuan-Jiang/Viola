'use strict';
// 审片的账：交出来过哪些成片、哪几条意见是一起交给小薇的、它每条回了什么、改出来的是哪一版、哪一版点了「没问题了」。
// 每条意见本身还存在 看片记录/<片名>_…/记录.json（review.cjs），这里记编号、交出去那一刻的样子，和那边没地方放的两样（extra：选了一段时圈是在哪一刻画的，是接着上次哪条说的；re_do 是交出去以后又改了字、另记下的这一条，原来是哪一条），carried 是上一版没交的哪一条放到了新的一版上、在那边是哪一条，unsure 是说不准送没送到、或者明说没送到的几轮（不算交过，意见还在单子上，why 是为什么，never 是明说没送到的）；存在 看片记录/审片.json。
// 读写都经 inside.cjs。这份坏了、太大：原样留着不动，页面照常能看片、提意见，只是接不上前面几轮，照实说。
const crypto = require('node:crypto');
const inside = require('../inside.cjs'), films = require('./films.cjs'), talk = require('./talk.cjs'), {title} = require('./remind.cjs');

const FILE = '看片记录/审片.json', FORMAT = 'viola-film-review', MAX = 16 * 1024 * 1024, KEEP = 300, EXTRA = 2000;
const BROKEN = '审片记录坏了，没法接着写：' + FILE + '。这份文件没动。';
const id = () => crypto.randomBytes(4).toString('hex');
const pick = f => ({rel: f.rel, size: f.size, mtime: f.mtime, name: f.name, box: f.box || null, episode: f.episode || null, width: f.width || null, height: f.height || null, fps: f.fps || null, seconds: f.seconds || null});
const sameFilm = (a, b) => !!a && !!b && films.keyOf(a) === films.keyOf(b);
const okFilm = f => !!f && typeof f.rel === 'string' && Number.isFinite(f.size) && Number.isFinite(f.mtime);

const okRound = r => !!r && typeof r.id === 'string' && okFilm(r.film) && Array.isArray(r.notes);
const table = x => x && typeof x === 'object' && !Array.isArray(x) ? x : {};
function read(folder) {
  const got = inside.readCapped(folder, FILE, MAX);
  if (!got) return {films: [], rounds: [], finals: [], extra: {}, carried: {}, unsure: []};
  let d = null; try { d = got.big ? null : JSON.parse(got.text); } catch {}
  if (!d || d.format !== FORMAT || !['films', 'rounds', 'finals'].every(k => Array.isArray(d[k])) || !d.films.every(okFilm) || !d.finals.every(okFilm) || !d.rounds.every(okRound)) throw Error(BROKEN);
  return {films: d.films, rounds: d.rounds, finals: d.finals, extra: table(d.extra), carried: table(d.carried), unsure: Array.isArray(d.unsure) ? d.unsure.filter(okRound) : []};
}
const last = x => Object.fromEntries(Object.entries(x).slice(-EXTRA));
function write(folder, d) {
  inside.write(folder, FILE, JSON.stringify({format: FORMAT, version: 1, films: d.films.slice(-KEEP), rounds: d.rounds.slice(-KEEP), finals: d.finals.slice(-KEEP), extra: last(d.extra), carried: last(d.carried), unsure: d.unsure.slice(-50)}, null, 1));
}
function change(folder, fn) { const d = read(folder), out = fn(d); write(folder, d); return out; }

// 记下这件活交出来的成片，只还给没记过的那几条（提醒只为它们出）。
function made(folder, list, job) {
  const d = read(folder), fresh = list.filter(f => !d.films.some(x => sameFilm(x, f)));
  if (fresh.length) { d.films.push(...fresh.map(f => ({...pick(f), job, at: new Date().toISOString()}))); write(folder, d); }
  return fresh;
}
// 一条意见另外带着的：box_t 圈是在第几秒画的；re 接着上次哪条说的 {round, n}，存下那条的话和它当时回的
function keep(folder, note, {box_t, re}) {
  if (box_t == null && !re) return;
  change(folder, d => {
    const r = re && d.rounds.find(x => x.id === re.round), i = r ? re.n - 1 : -1, from = r && r.notes[i];
    d.extra[note] = {...(box_t == null ? {} : {box_t}), ...(from ? {re: {text: from.text, why: r.answers && r.answers[i] && r.answers[i].why || ''}} : {})};
  });
}
// 上一版没交的那一条放到新的一版上了：原来带着的（接着哪条说的）跟过去，以后不再当成没人管的
function carry(folder, from, to) { change(folder, d => { const x = d.extra[from]; if (x && x.re) d.extra[to] = {...d.extra[to], re: x.re}; d.carried[from] = to; }); }
// 交出去以后又改了字，改过的另记了一条：带着的那几样照原来的，再记下是从哪一条改来的
function redo(folder, from, to) { change(folder, d => { d.extra[to] = {...d.extra[from], re_do: from}; }); }
// 一条意见放到新的一版上就换了编号：copies 是它后来放到了哪几条上，roots 是它从哪几条一路放过来的
const copies = (d, id) => { const out = []; for (let x = d.carried[id]; x && !out.includes(x); x = d.carried[x]) out.push(x); return out; };
const roots = (d, id) => { const out = []; for (let at = [id]; at.length;) { at = Object.keys(d.carried).filter(k => at.includes(d.carried[k]) && !out.includes(k)); out.push(...at); } return out; };
// 这一条已经交过了：不管当时是从哪一版交的，话一样就算。交过以后改了字、又改回原来那句的也算
const among = (d, n, r) => { const same = new Set([n.id, d.extra[n.id] && d.extra[n.id].re_do, ...roots(d, n.id), ...copies(d, n.id)]); return r.notes.some(m => same.has(m.id) && m.text === n.text); };
const given = (d, n) => d.rounds.some(r => among(d, n, r));
const whole = (d, notes) => notes.map(n => ({...n, ...(Object.hasOwn(d.extra, n.id) ? d.extra[n.id] : {})}));

// 一起交出去的几条。先记账再发话，发不出去就 drop。sure 是 false：还没有准信，先放在 unsure 里，真送到了（arrived）才算一轮
function ask(folder, film, notes, sure = true) {
  const r = {id: id(), film: pick(film), at: new Date().toISOString(), notes: notes.map(n => ({id: n.id, t: n.t, end_t: n.end_t == null ? null : n.end_t, text: n.text, frame: n.frame || null, ...(n.box ? {box: n.box, size: n.size, box_t: n.box_t == null ? n.t : n.box_t} : {})})), answers: null, next: null};
  return change(folder, d => { d[sure ? 'rounds' : 'unsure'].push(r); return r; });
}
// 真送到了，从这一刻起算一轮。前面有项目在忙、排着队的也算，text 是排着的那一句长什么样，拿回来时照整句认（host.cjs 的 whose）。已经算过了的回 null
function arrived(folder, ref, text = null) {
  const d = read(folder), had = d.unsure.find(x => x.id === ref); if (!had) return null;
  const {why, never, queued, ...r} = had; if (text != null) r.queued = String(text);
  d.unsure = d.unsure.filter(x => x !== had); d.rounds = [...d.rounds, r].sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || 0); write(folder, d); return r;
}
// 没送到，或者说不准：不算交过，why 是给用户看的原因，never 是明说没送到
function doubt(folder, ref, why, never = false) { return change(folder, d => { const r = [...d.unsure, ...d.rounds].find(x => x.id === ref && !x.answers); if (!r) return; d.rounds = d.rounds.filter(x => x !== r); d.unsure = [...d.unsure.filter(x => x !== r), {...r, why: String(why || ''), never}]; }); }
function drop(folder, ref) { return change(folder, d => { d.rounds = d.rounds.filter(x => x.id !== ref || x.answers); d.unsure = d.unsure.filter(x => x.id !== ref); }); }

// 同一条片子的另一版：同一份时间线、同一种画幅；有一边没有出片记录的，看去掉版本号以后名字一不一样
const oneFace = (a, b) => !films.face(a) || !films.face(b) || films.face(a) === films.face(b);
const oneLine = (a, b) => a.episode && b.episode ? a.episode === b.episode : title(a.rel) === title(b.rel);
const kin = (a, b) => oneFace(a, b) && oneLine(a, b);

// 带队的一件活结束了，它做的是哪几轮：先看写明了的，回话里有审片单编号，或者这件活接下的就是那一轮（told，核心记着的）；都没有，就看是不是只出了那一条片子的新一版。
// 逐条的回话只算到认准了的那一轮头上（只有这一轮，或者话里只写了它的编号）。改的工夫又补交了一轮、一起做完的，分不清那几条在说谁：每一轮都有结果，写「小薇没说」，不猜。
// 出来的片子对不上那一轮的、一轮都认不出来的，接着等。不靠两条片子像不像去猜。回有了结果的那几轮。
// started 是这件活开工的时刻：交意见以前就开工的，出的片子不是照意见改的，不算；写着编号的、它接下的除外。
function answered(folder, reply, list, started = null, told = new Set()) {
  const d = read(folder), all = list || [], waiting = d.rounds.filter(r => !r.answers), done = [];
  if (!waiting.length) return done;
  const text = String(reply || ''), late = waiting.filter(r => !(Number.isFinite(started) && started + 1000 < Date.parse(r.at))), mine = r => all.find(f => !sameFilm(f, r.film) && kin(f, r.film)) || null;
  const named = waiting.filter(x => text.includes(x.id)), sure = waiting.filter(x => named.includes(x) || told.has(x.id)), pool = sure.length ? sure : late.filter(x => mine(x) && all.every(f => oneLine(f, x.film)));
  const one = named.length === 1 ? named[0] : pool.length === 1 ? pool[0] : null, at = new Date().toISOString();
  for (const r of pool) {
    const got = talk.answers(r === one ? text : '', r.notes.length), spoke = got.some(a => a.did !== null);
    // 没有出片记录、名字也对不上的：话里写了编号、又是头一回见的才算这一轮改出来的
    const next = mine(r) || spoke && named.length && all.find(f => !(f.box && r.film.box) && !sameFilm(f, r.film) && oneFace(f, r.film) && !d.films.some(x => !sameFilm(x, f) && kin(x, f))) || null;
    if (!next && (all.length || !spoke)) continue;   // 没逐条回；或者出了片子却对不上，那几条说不准是在说谁
    r.answers = got; r.next = next ? pick(next) : null; r.done_at = at; done.push(r);
  }
  if (done.length) write(folder, d);
  return done;
}

// 新旧两版比过以后，每条最后标什么（compare.cjs 的 mark）
function checked(folder, ref, marks) { return change(folder, d => { const r = d.rounds.find(x => x.id === ref); if (r) r.marks = marks; return r || null; }); }

// 交出去的哪几轮，那时的截图已经是旧画面了，对话里不能直接摆着：要求打码的脸，改好以后不能还露着。宁可多收一张
// all 是项目里的成片：记过账的，加上 导出/ 里别的，早先出的也在里面。gone(片子) 是那一份已经不在原处了，被新的一版收走、换掉的就是这样
function stale(rounds, all, gone) {
  // 同一份记过账的和 导出/ 里看到的只算一条：记过账的在前，知道是哪条时间线出的
  const seen = new Set(); all = all.filter(f => { const k = films.keyOf(f); return !seen.has(k) && !!seen.add(k); });
  const known = [...all, ...rounds.map(r => r.film)], names = new Map(known.map(f => [f, title(f.rel)])), first = new Map(), lone = new Map();
  const near = (a, b) => oneFace(a, b) && (names.get(a) === names.get(b) || !!a.episode && a.episode === b.episode);
  for (const r of rounds) { const k = films.keyOf(r.film), t = Date.parse(r.at); if (!(first.get(k) <= t)) first.set(k, t); }
  // 前面没有出过同一条的，说不准是谁的新一版：片名、时间线可能都换了
  const alone = f => { if (!lone.has(f)) lone.set(f, !known.some(g => g.mtime < f.mtime && near(f, g))); return lone.get(f); };
  // 交出去以后又出过别的成片，不认是不是同一条都算。交出去以前就出了的：是这一条的新一版；或者在这一版上早先交过一轮，那以后出的、又说不准是谁的
  return r => !!r.next || gone(r.film) || all.some(f => !sameFilm(f, r.film) && (f.mtime > Date.parse(r.at) || f.mtime > r.film.mtime && near(f, r.film) || f.mtime > first.get(films.keyOf(r.film)) && alone(f)));
}

// 「没问题了」：定的就是这一份文件。反悔就拿掉。
function settle(folder, film) { return change(folder, d => { d.finals = d.finals.filter(f => !sameFilm(f, film)); d.finals.push({...pick(film), at: new Date().toISOString()}); return d.finals[d.finals.length - 1]; }); }
function unsettle(folder, film) { return change(folder, d => { d.finals = d.finals.filter(f => !sameFilm(f, film)); }); }

// 改出这一版的那一轮；一件活里一起做完好几轮的，几轮的意见接在一起，每条写明是哪一轮的第几条、在哪一版上提的。逐条回了话的那一轮的片子拿来对着看
function lately(d, film) {
  const hits = d.rounds.filter(r => r.answers && sameFilm(r.next || r.film, film)), top = hits[hits.length - 1]; if (!top) return null;
  const rs = hits.filter(r => r.done_at === top.done_at), main = rs.find(r => r.answers.some(a => a.did !== null)) || top;
  return {...main, notes: rs.flatMap(r => r.notes.map((n, i) => ({...n, round: r.id, n: i + 1, on: {box: r.film.box, fps: r.film.fps}}))), answers: rs.flatMap(r => r.answers), marks: rs.some(r => r.marks) ? rs.flatMap(r => r.marks || r.notes.map(() => ({mark: 'unsaid'}))) : undefined};
}
// 一条片子审到哪了：last 是改出这一版的那一轮（有它就能和上一版对着看）；提过、回了话、可是没出新片子的那一轮也算，每条的结果照样写在这一版上。waiting 是交出去还没改完的那一轮，final 是定没定
// d 给了就是只要账（画卡用）：不去找旧的那一版现在在哪
function of(folder, film, d = null) {
  const brief = !!d; d = d || read(folder); const last = lately(d, film), waiting = d.rounds.find(r => !r.answers && sameFilm(r.film, film)) || null;
  return {last: last && {...last, film: {...last.film, now: brief ? null : films.where(folder, last.film)}}, waiting, final: d.finals.find(f => sameFilm(f, film)) || null,
    film: d.films.find(f => sameFilm(f, film)) || null};
}

module.exports = {FILE, read, made, keep, carry, redo, roots, copies, among, given, kin, whole, ask, arrived, doubt, drop, answered, checked, stale, settle, unsettle, of, sameFilm};
