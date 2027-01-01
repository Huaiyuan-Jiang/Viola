'use strict';
// 审片在主进程这一头：带队的活一结束就认成片、记账、对上它的回话、排好提醒；页面要看、要交、要定稿也走这里。
// 不直接碰 Electron 和核心：怎么说话（ask、tell，没说成就抛错，明说没收的带着 refused）、晚一点才有的准信怎么问（later，还没有回 null，没收的抛错）、怎么起 ffmpeg（run）、窗口在不在前面（where）、怎么弹系统通知（notify，弹不了回 false）、怎么告诉页面（changed）都由外面给，单元测试直接加载。
const fs = require('node:fs'), path = require('node:path'), inside = require('../inside.cjs'), review = require('../review.cjs');
const films = require('./films.cjs'), record = require('./record.cjs'), book = require('./book.cjs'), talk = require('./talk.cjs'), P = require('./places.cjs'), compare = require('./compare.cjs'), {place, reminders, title} = require('./remind.cjs'), W = require('./words.js');

const PATIENCE = 60000, EVERY = 500, slip = id => '（审片单 ' + id + '）', nap = ms => new Promise(ok => setTimeout(ok, ms));

module.exports = function filmReview({ask, tell, later = async () => null, run = null, where, notify, changed, now = Date.now, patience = PATIENCE}) {
  const pops = reminders({still: films.still, now}), asked = new Map(), line = new Map(), flying = new Set(), looked = new Map();
  // 同一个项目的事一件一件来：两件活差不多同时结束、正记账时又点了定稿，都不撞
  const queue = (folder, fn) => { const next = (line.get(folder) || Promise.resolve()).then(fn); line.set(folder, next.catch(() => {})); return next; };

  // 第一次看到这个项目：只记下现在几点，以前做好的不再叫；以后都从这一刻往后认，叫过没有看账（book.made），
  // 不跟着往后挪：组员早出好、带队晚一步才提到的那一集也不会漏
  // last：带队最近做完的是第几件。上次关软件前交出去的意见，它做完了、这边还没来得及对上：补记一次，只出卡不叫人
  function begin(folder, last = null) {
    if (asked.has(folder)) return Promise.resolve(null);
    asked.set(folder, now());
    let owed = false; try { const d = book.read(folder); owed = last != null && (d.unsure.length > 0 || d.rounds.some(r => !r.answers)); } catch {}
    return owed ? ended({folder, job: last, idle: true, quiet: true}) : Promise.resolve(null);
  }

  // 带队的一件活正常结束了。idle：这个项目里没有人在干活了。quiet：补记账（软件没开着时做好的），只出卡不叫人
  function ended({folder, project, job, idle = false, quiet = false}) {
    return queue(folder, async () => {
      await caught(folder); const after = asked.has(folder) ? asked.get(folder) : null;
      const list = await films.finished(folder, job, {after, idle}), rec = await record.job(folder, job);
      // 交片被软件退回去重交过的：最后那回常常只说补了什么，逐条的回话在前面那回里。后说的算
      const reply = rec && (rec.v.rounds > 1 ? [...await record.turns(folder, job), rec.v.reply].join('\n\n') : rec.v.reply);
      const fresh = book.made(folder, list, job), rounds = book.answered(folder, reply, fresh, rec && rec.mtime - (Number(rec.v.seconds) || 0) * 1000, await told(folder, job));
      if (!fresh.length && !rounds.length) return null;
      if (rounds.length) changed(folder);   // 比新旧两版要一会儿：新的一版已经在对话里了，旧单上的截图先收起来
      // 它说改了的，比过新旧两版再标；比完才叫人，角上写的「改了几条」和点进去看到的是一回事
      const marks = []; for (const r of rounds) { const got = await weigh(folder, r); marks.push(...got); try { book.checked(folder, r.id, got); } catch {} }
      const item = {folder, project, job, films: fresh, round: rounds.length ? {id: rounds[rounds.length - 1].id, ...tally(marks)} : null};
      changed(folder);
      if (quiet || !fresh.length) return {...item, how: 'none'};
      let how = place(item, await where(item));
      if (how === 'system' && notify(item) === false) how = 'pop';   // 系统通知关着、弹不了：等人回来，在软件里说
      if (how === 'pop') { pops.add(item); changed(null); }
      return {...item, how};
    });
  }

  // 这件活接下的是哪几轮意见：哪句话交到了哪件活手上，核心自己记着，话里写着审片单编号。不看片子像不像，也不猜
  async function told(folder, job) {
    let owed = false; try { owed = book.read(folder).rounds.some(r => !r.answers); } catch {}
    const said = new Map(), out = new Set(); if (!owed) return out;
    for (const line of (await log(folder)).split('\n')) {
      if (!line.includes('（审片单 ') && !line.includes('"msg.got"')) continue;
      try { const e = JSON.parse(line); if (e.kind === 'msg' && e.sender === 'owner') said.set(e.id, [...String(e.text).matchAll(/（审片单 ([0-9a-f]{8})）/g)].map(m => m[1])); else if (e.kind === 'msg.got' && e.job === job && e.via !== 'stop') for (const id of said.get(e.id) || []) out.add(id); } catch {}
    }
    return out;
  }
  const events = folder => path.join(folder, '.creator', 'events.jsonl'), log = folder => fs.promises.readFile(events(folder), 'utf8').catch(() => '');
  const tally = marks => Object.fromEntries(['yes', 'same', 'no', 'claimed', 'unsaid'].map(k => [k, marks.filter(m => m.mark === k).length]));
  async function weigh(folder, round) {
    const side = async (f, rel) => { const hit = f && rel && films.now(folder, rel); return hit ? {abs: hit.abs, fps: f.fps, seconds: f.seconds, width: f.width, height: f.height, doc: f.box ? await record.timeline(folder, f.box) : null} : null; };
    let seen = null;
    // 比的时候出了岔子也照样提醒，那几条写「没比成」
    try { if (round.next && run) { const old = await side(round.film, films.where(folder, round.film)), cur = await side(round.next, round.next.rel); if (old && cur) seen = await compare.check({run}, round.notes, old, cur, round.answers.map(a => a.did === true)); } } catch {}
    return round.answers.map((a, i) => { const s = seen && seen[i]; return {...compare.mark(round.notes[i], a, s, !!round.next), ...(s ? {seen: s} : {})}; });
  }

  // 出片时的时间线和现在的：片段一样不一样只比轨道，改个名字、换个版本号不算改过
  async function lines(folder, film) {
    const doc = film.box ? await record.timeline(folder, film.box) : null;
    let cur = null;
    if (doc && film.episode) try { const got = inside.readCapped(folder, film.episode, 64 * 1024 * 1024); cur = got && !got.big ? JSON.parse(got.text) : null; } catch {}
    if (!cur || !Array.isArray(cur.tracks)) cur = null;
    return {doc, now: cur, changed: !!cur && JSON.stringify(cur.tracks) !== JSON.stringify(doc.tracks)};
  }
  // was 是页面打开时看的那一份（大小、修改时间）：同名的已经换成新的、旧的挪走了，认的还是用户看的那一份
  const sameVer = (a, b) => !!a && !!b && a.size === b.size && a.mtime === b.mtime;
  function known(folder, rel, fps, was = null) {
    const f = films.now(folder, rel), old = was && Number.isFinite(was.size) && Number.isFinite(was.mtime) && !sameVer(f, was) ? {rel, size: was.size, mtime: was.mtime} : null;
    if (!f && !(old && films.where(folder, old))) throw Error('这条片子找不到了，可能被挪走或删掉了。');
    const {abs, ...cur} = old || f, got = book.read(folder).films.find(x => book.sameFilm(x, cur));
    return got ? {...got, fps: got.fps || fps || null} : {...cur, name: rel.split('/').pop().replace(/\.[^.]+$/, ''), box: null, episode: null, fps: fps || null};
  }

  // 记了还没交，记的那一版又已经不在原处了的（被新的一版挤进「旧版」、同名的盖掉了、自己挪走删掉了）：从它自己那儿再也点不进来，这个项目里打开哪条片子都给出来，不让写过的字没了去处。
  // near 是对得上的、就是这条片子的上一版；认不准的也照给，写明是在哪条片子上记的（name），是不是眼下这一条让用户自己定。
  // 原来的记录一个字不动；放到这一版上以后（save 的 carry）记一笔，不再给第二次
  async function strays(folder, d) {
    const out = []; for await (const x of review.each(folder)) for (const n of x.notes) if (astray(d, n)) out.push({...n, from: x.video}); return out.sort((a, b) => a.from.localeCompare(b.from, 'zh'));
  }
  const astray = (d, n) => !n.sent && n.old && !Object.hasOwn(d.carried, n.id);
  const nameOf = rel => rel.split('/').pop().replace(/\.[^.]+$/, '');
  const wasOn = (d, n) => { const f = {rel: n.from, ...n.version}; return d.films.find(x => book.sameFilm(x, f)) || {...f, box: null, episode: null}; };
  // 那一版上的一处，在眼下这一版的哪里，跟着画面走。sure 是 false：没有出片记录、或者那个画面已经剪掉了，拿不准该放哪，页面照实说
  function follow(old, doc, n, fps) {
    const to = (t, end) => old && doc ? P.moved(old, doc, t, end, fps) : {t, end_t: end == null ? null : end, cut: 'all'}, at = to(n.t, n.end_t);
    return {t: at.t, end_t: at.end_t == null ? null : at.end_t, box_t: to(n.box_t == null ? n.t : n.box_t, null).t, ...(at.cut === 'all' ? {sure: false} : {})};
  }
  async function brought(folder, film, doc) {
    const d = book.read(folder), docs = new Map(), out = [];
    for (const n of book.whole(d, await strays(folder, d)).sort((a, b) => a.t - b.t)) {
      if (n.from === film.rel && sameVer(n.version, film)) continue;   // 就是正看着的这一份上记的，在单子上
      const was = wasOn(d, n); if (was.box && !docs.has(was.box)) docs.set(was.box, await record.timeline(folder, was.box));
      const {box_t, ...at} = follow(docs.get(was.box), doc, n, was.fps || film.fps); out.push({id: n.id, from: n.from, name: nameOf(n.from), near: book.kin(was, film), text: n.text, ...at, ...(n.box ? {box: n.box, size: n.size, box_t} : {})});
    }
    return out;
  }

  // 打开一条片子：能放的地址、记过的意见、上一轮的结果。账坏了照样能看片、提意见，broken 里写着为什么接不上前面几轮。
  // was 是页面正看着的那一份：它已经被换掉、收进「旧版」了，给的还是它的账，newer 写明新的一版出来了。
  // left 是写了一半没按回车、留在页面里的那几句是在哪几份片子上写的、说的是哪一刻：哪一份已经不在原处了，在 lost 里说，页面好把那半句拿出来，放到跟着画面挪过的地方
  async function open(folder, rel, {was = null, left = []} = {}) {
    await caught(folder); const cur = was && films.now(folder, rel), at_now = was && films.where(folder, {rel, ...was}), newer = !!was && !sameVer(cur, was) && !!(cur || at_now); let page;
    try { page = review.open(folder, rel, true); } catch (e) { if (!at_now) throw e; page = {video: rel, name: rel.split('/').pop(), missing: true, version: null, url: null, notes: []}; }
    let at = {last: null, waiting: null, final: null, film: null}, broken = null, film = null;
    try { film = known(folder, page.video, null, was); pops.seen(folder, film); at = book.of(folder, film); } catch (e) { broken = String(e.message || e); }
    const doc = film ? await record.timeline(folder, film.box) : null; let old = null;
    if (at.last && at.last.next && at.last.film.now) {
      const [a, b] = [await record.timeline(folder, at.last.film.box), doc], docs = new Map([[at.last.film.box, a]]); for (const {on} of at.last.notes) if (on.box && !docs.has(on.box)) docs.set(on.box, await record.timeline(folder, on.box));
      // 改完以后每条现在在新片子的哪里；没有出片记录的照原来的时间放，不装作对上了
      old = {url: review.open(folder, at.last.film.now, true).url, fps: at.last.film.fps, seconds: at.last.film.seconds, cuts: P.cuts(a), matched: !!(a && b), at: at.last.notes.map(n => docs.get(n.on.box) && b ? P.moved(docs.get(n.on.box), b, n.t, n.end_t, n.on.fps) : {t: n.t, end_t: n.end_t, cut: null})};
    }
    if (film && !film.fps && !was) film.fps = await rate(film, films.now(folder, page.video).abs);
    let stray = []; if (film && !broken) try { stray = await brought(folder, film, doc); } catch {}
    return {...page, notes: more(folder, page.notes), behind: stray, film, cuts: P.cuts(doc), last: at.last, waiting: at.waiting, final: at.final, old, broken, newer, missed: missed(folder, page.notes), lost: await gone(folder, film, doc, left)};
  }
  async function gone(folder, film, doc, left) {
    let d = {films: []}; try { d = book.read(folder); } catch {} const out = [];
    for (const x of left) {
      if (sameVer(films.now(folder, x.rel), x)) continue; const was = wasOn(d, {from: x.rel, version: {size: x.size, mtime: x.mtime}});
      out.push({rel: x.rel, from: x.rel, name: nameOf(x.rel), near: !!film && book.kin(was, film), ...(Number.isFinite(x.t) ? follow(was.box ? await record.timeline(folder, was.box) : null, doc, x, was.fps || film && film.fps) : {})});
    }
    return out;
  }
  // 没有出片记录的（自己渲染的、别处拿来的）一秒几帧问一下 ffmpeg；问不出来就空着，交出去的话里只写秒、不编帧号
  const rates = new Map();
  async function rate(film, abs) {
    const k = films.keyOf(film); if (rates.has(k) || !run) return rates.get(k) || null;
    let fps = null; try { const L = []; await run(['-hide_banner', '-nostdin', '-i', abs], {mode: 'lines', onLine: l => { if (L.length < 200) L.push(l); }}).promise; const m = /Video: .*?([\d.]+) fps/.exec(L.join('\n')); if (m) fps = [23.976, 29.97, 59.94, 119.88].includes(+m[1]) || m[1] === '23.98' ? Math.round(+m[1]) * 1000 / 1001 : +m[1]; } catch {}
    if (fps > 0) rates.set(k, fps); return fps > 0 ? fps : null;
  }
  // 对话里每张成片卡写什么：还有几条没交、改了几条、定没定。film 是 false 的（小样、素材、文件没了）照原来的样子，不加按钮；key 一样的是同一条片子的几版，past 是后来又出过新的一版
  // 每份记录、那份账都只读一遍，做完一张卡让开一下：记过很多片子的老项目也不卡
  async function cards(folder, rels) {
    let d = null; try { d = book.read(folder); } catch {}
    const own = new Map(), loose = [], out = [];
    for await (const x of review.each(folder)) { own.set(x.video.toLowerCase(), x.notes.filter(n => !n.sent && !n.old).length); if (d) for (const n of x.notes) if (astray(d, n)) loose.push(wasOn(d, {...n, from: x.video})); }
    for (const rel of rels.slice(0, 60)) {
      await new Promise(ok => setImmediate(ok)); const f = films.now(folder, rel); if (!f) { out.push({rel, film: false, gone: true}); continue; }
      const at = d && book.of(folder, f, d), g = at && at.film, it = g || {...f, box: null, episode: null}, drafts = d ? (own.get(f.rel.toLowerCase()) || 0) + loose.filter(x => book.kin(x, it)).length : 0;
      out.push({rel, film: !!g || films.fits(rel), known: !!g, key: title(rel), past: !!d && d.rounds.some(r => r.next && book.sameFilm(r.film, f) && !book.sameFilm(r.next, f)), drafts, final: !!(at && at.final), waiting: !!(at && at.waiting), round: at && at.last && at.last.marks ? tally(at.last.marks) : null, ...(g ? {name: g.name, width: g.width, height: g.height, seconds: g.seconds} : {})});
    }
    return out;
  }
  // 项目里的成片和各有几条没交。at 是点页面顶上的「审片」该进哪一条：有没交的意见，进那一条（和对话里那张卡的「接着审片」一个算法：同一条片子只认最新那一版），不然进最新那条
  async function list(folder) {
    let known = []; try { known = book.read(folder).films; } catch {}
    const found = await films.all(folder, known), seen = new Set(), out = []; let at = null;
    for (const x of await cards(folder, found.map(f => f.rel))) {
      if (x.gone) continue; const newest = !seen.has(x.key); seen.add(x.key);
      if (!at && newest && x.drafts) at = x.rel; out.push({rel: x.rel, drafts: newest ? x.drafts : 0});
    }
    return {films: out, at: at || (out.length ? out[0].rel : null)};
  }
  // 交出去的那几轮：对话里那一句照编号找到自己那一轮，画成单子。
  // 页面拿到的只有给用户看的短的那句，核心也不回编号；整段话和它是第几号，都在核心自己的记录里，照里头写的审片单找
  const heard = new Map();
  // past：那时的截图已经是旧画面了（book.stale），单子上不直接摆着
  async function rounds(folder) {
    await caught(folder); let d; try { d = book.read(folder); } catch { return []; }
    const list = d.rounds, past = book.stale(list, list.some(r => !r.next) ? [...d.films, ...await films.since(folder, 0)] : [], f => !films.still(folder, f));
    const key = r => folder + '|' + r.id;
    if (list.some(r => !heard.has(key(r)))) {
      const text = await log(folder);
      for (const line of text.split('\n')) {
        const m = line.includes('（审片单 ') && /（审片单 ([0-9a-f]{8})）/.exec(line); if (!m || heard.has(folder + '|' + m[1])) continue;
        try { const e = JSON.parse(line); if (e.kind === 'msg' && e.sender === 'owner') heard.set(folder + '|' + m[1], {msg: e.id, said: e.text}); } catch {}
      }
    }
    const got = list.map(r => ({id: r.id, msg: null, said: '', ...heard.get(key(r)), film: r.film.name, notes: r.notes, past: past(r)}));
    held.set(folder, list.filter((r, i) => !got[i].past).map(r => r.film)); return got;
  }
  // 又出片子没有：用户自己导的没有人来说一声，对话里还摆着截图时隔一会儿问一次，和上次回的不一样再去问 rounds。只看「导出」里多没多、少没少，和摆着截图的那几份还在不在原处
  const held = new Map();
  function out(folder) { const at = inside.stat(folder, '导出'); return [at ? at.st.mtimeMs : 0, inside.list(folder, '导出').length, ...(held.get(folder) || []).map(f => films.still(folder, f))].join('|'); }
  const more = (folder, notes) => { try { return book.whole(book.read(folder), notes); } catch { return notes; } };   // 账坏了：意见照样在，只少那两样
  // 记一条：正看着的那一份已经被收走了也记得下（gone）。o 和 review.cjs 的 save 一样，多收 box_t（圈是在第几秒画的）、re（接着上次哪条说的）和 carry（这一条是上一版没交的哪一条放过来的）。图没取到就离开了的带着 bare，先记下字和位置，再进来补图（picture）
  // 记、改、删都不排队：读了马上写，中间插不进别的事。排在比新旧两版的后面，用户已经写了、改了，去新的一版上看到、带走的还是以前的样子
  async function save(folder, rel, o) {
    const from = o.carry; if (from && Object.hasOwn(book.read(folder).carried, from)) { const was = review.open(folder, rel, true); return {...was, notes: more(folder, was.notes)}; }
    const got = review.save(folder, rel, {...o, gone: true}); try { book.keep(folder, got.id, {box_t: o.box && Number.isFinite(o.box_t) ? o.box_t : null, re: o.re}); } catch {}
    // 放过来了却没记上账：下次还会再给一遍，就成了两条，所以这一条先收回，照没放成说
    if (from) try { book.carry(folder, from, got.id); } catch (e) { review.remove(folder, rel, [got.id]); throw e; }
    return {...got, notes: more(folder, got.notes)};
  }
  // 改字，id 是改在了哪一条上。已经交出去的那一条不动它：小薇手上是交的时候那句，后来改的另记一条没交的，时间、圈、那一帧的图都照原来的，下次再交。同一条再改，改的还是另记的那一条
  async function edit(folder, rel, id, text) {
    const all = more(folder, review.open(folder, rel, true).notes), n = all.find(x => x.id === id), next = n && n.sent && all.find(x => x.re_do === id && !x.sent);
    if (!n || !n.sent || next || n.text === String(text).trim()) { const got = review.edit(folder, rel, next ? next.id : id, text); return {...got, id: next ? next.id : id, notes: more(folder, got.notes)}; }
    const pic = n.frame && inside.find(folder, n.frame), got = review.save(folder, rel, {t: n.t, end_t: n.end_t, box: n.box, size: n.size, text, jpeg: pic ? fs.readFileSync(pic.abs) : null, bare: !pic, gone: true, seen: n.version});
    try { book.redo(folder, id, got.id); } catch {} changed(folder); return {...got, notes: more(folder, got.notes)};   // 账没记上：这一条照样在，只是认不出是从哪条改来的
  }
  const picture = async (folder, rel, id, jpeg) => { const got = review.picture(folder, rel, id, jpeg); return {...got, notes: more(folder, got.notes)}; };
  const remove = async (folder, rel, ids) => { const got = review.remove(folder, rel, ids); return {...got, notes: more(folder, got.notes)}; };
  // 话真送到了才算交过：核心自己的记录里有这张审片单，才是到了。回话说收下了不算，项目停着的时候交，回话来得比后台起稳还早，没起稳就退了的那句谁也没看到。
  // 等不到、出了错、说不准：一律当没送到，意见留在单子上，能再交；明说没收的不看记录。排着队的先算数，到点没交成的再放回来（fell）
  async function hand(folder, id, text, n) {
    let size = -1, here = false, over = false, bell;   // 记录没变过就不重读
    const there = async () => { const s = await fs.promises.stat(events(folder)).then(x => x.size, () => 0); if (s !== size) { size = s; here = (await log(folder)).includes(slip(id)); } return here; };
    try {
      let got = await ask(folder, text, n); if (got && got.status === 'queued') return got;
      const up = new Promise(ok => { bell = setTimeout(() => { over = true; ok(null); }, patience); });   // 按钟数：问准信的那一下卡住了，到点也不再等
      while (!await there()) {
        if (over) throw Error(W.e25);
        await nap(EVERY); if (got && got.run) got = await Promise.race([later(folder, got.run), up]) || got;
      }
      return got;
    } catch (e) { if (!e.refused && await there()) return null; throw e; } finally { clearTimeout(bell); }
  }
  // 这一轮算数了，几条都标上交过：字和交的时候一样的才标，交的工夫又改过的留着没交。on 是 false：没送到，标回没交过
  async function mark(folder, r, on = true) {
    const rel = r.film.rel, said = new Map(r.notes.map(n => [n.id, n.text])), put = (at, ids) => { if (ids.length) if (on) review.sent(folder, at, ids, new Date(now()).toISOString()); else review.unsent(folder, at, ids); };
    put(rel, on ? review.open(folder, rel, true).notes.filter(n => said.get(n.id) === n.text).map(n => n.id) : [...said.keys()]);
    // 交的工夫已经放到新的一版上了：那边的那一条跟着标，不让用户再交一遍
    const d = book.read(folder), to = new Map(r.notes.flatMap(n => book.copies(d, n.id).map(id => [id, n.text]))); if (to.size) for await (const x of review.each(folder)) put(x.video, x.notes.filter(n => to.get(n.id) === n.text && !!n.sent !== on).map(n => n.id));
  }
  async function arrive(folder, round, text) {
    let r = round; try { r = book.arrived(folder, round.id, text); } catch {}   // 账没写成，单子上也照样标：话已经到了小薇那里，不能说成没发出去
    if (r) try { await mark(folder, r); } catch {} return !!r;
  }
  // 当时说不准的那几轮，后来在核心的记录里看到了：补记成交过。记录没变过就不重读
  async function caught(folder) {
    let d; try { d = book.read(folder); } catch { return; } if (!d.unsure.length) return;
    const size = await fs.promises.stat(events(folder)).then(s => s.size, () => 0), key = [size, ...d.unsure.map(r => r.id)].join('|'); if (looked.get(folder) === key) return; looked.set(folder, key);
    const text = size ? await log(folder) : ''; let got = false; for (const r of d.unsure) if (text.includes(slip(r.id))) got = await arrive(folder, r) || got; if (got) changed(folder);
  }
  // 单子上还没交的几条，最近一次是为什么没送到；正在交的那几条不算，更早那次没送到也先不提。软件关得早、没等到准信的，照说不准说
  function missed(folder, notes) {
    let d; try { d = book.read(folder); } catch { return null; } const left = new Set(notes.filter(n => !n.sent).flatMap(n => [n.id, ...book.roots(d, n.id)])); for (const r of d.unsure) if (flying.has(r.id)) for (const n of r.notes) left.delete(n.id);
    const r = d.unsure.filter(r => r.notes.some(n => left.has(n.id))).pop(); return r ? r.why == null ? W.e25 : r.why : null;
  }
  // 交给小薇改：先记账再说话，话没说出去就把那一轮拿掉，意见还在单子上
  // 同一条意见小薇只收到一份：交过的不再交，不管是又点了一次，还是换了一版来交。排着等的工夫又放到新的一版上的，从那边交；删掉的，不交
  // 前一次还说不准送没送到的，不自己再交一份：先让用户看一眼对话里有没有，他看过那句话再点的才交。told 是点的时候已经写给他看过的；还在路上的、点了以后才变成说不准的，他都没看过。seen 是 false：这一页还没写过
  function send(folder, rel, ids, fps, was = null, seen = true) {
    let before = {}, told = []; try { const d = book.read(folder); before = d.carried; if (seen) told = d.unsure.filter(r => !flying.has(r.id)).map(r => r.id); } catch {}
    return queue(folder, async () => {
      await caught(folder); const film = known(folder, rel, fps, was), want = new Set(ids); if (!want.size) throw Error('还没有要交的意见。');
      const d = book.read(folder), all = more(folder, review.open(folder, rel, true).notes).filter(n => want.has(n.id) && (n.version ? sameVer(n.version, film) : !n.old)), had = all.filter(n => n.sent || book.given(d, n));
      const notes = all.filter(n => !had.includes(n) && (Object.hasOwn(before, n.id) || !Object.hasOwn(d.carried, n.id))).sort((a, b) => a.t - b.t), late = had.filter(n => !n.sent).map(n => n.id);
      if (late.length) { review.sent(folder, rel, late, new Date(now()).toISOString()); changed(folder); }
      if (!notes.length) return {round: null, sent: 0, had: had.length, left: 0};
      if (d.unsure.some(r => !r.never && !told.includes(r.id) && notes.some(n => book.among(d, n, r)))) throw Error(W.e25);
      const at = films.where(folder, film), full = {...film, rel: at || film.rel, replaced: !at, ...await lines(folder, film)}, list = talk.fit(full, notes, 'xxxxxxxx'), round = book.ask(folder, film, list, false);
      let got; flying.add(round.id);
      try { got = await hand(folder, round.id, talk.message(full, list, round.id), list.length); }
      catch (e) { try { if (e.refused) book.drop(folder, round.id); else book.doubt(folder, round.id, e.message); } catch {} throw e; } finally { flying.delete(round.id); }
      const q = got && got.queued && got.queued.texts; await arrive(folder, round, q && q.length ? q[q.length - 1] : null); changed(folder);
      // redo：等着的工夫又改了字的有几条，改过的还在单子上没交
      let redo = 0; try { const left = more(folder, review.open(folder, rel, true).notes).filter(x => !x.sent); redo = list.filter(n => left.some(x => x.id === n.id && x.text !== n.text || x.re_do === n.id)).length; } catch {}
      return {round: round.id, sent: list.length, left: notes.length - list.length, redo};
    });
  }
  // 排着队的那几句各是哪一轮的，认不出的给 null。那是给用户看的短的那句，交的时候排着的是哪一句已经记下了：整句一模一样才算；两句一模一样的，后排的是后交的那一轮
  function whose(folder, texts) {
    let wait = []; try { const d = book.read(folder); wait = [...d.rounds, ...d.unsure].filter(r => !r.answers && r.queued).sort((a, b) => Date.parse(a.at) - Date.parse(b.at)); } catch {}
    return [...texts].reverse().map(t => { const r = wait.filter(x => x.queued === t).pop() || null; wait = wait.filter(x => x !== r); return r; }).reverse();
  }
  // 排着队的话到点没交成：里头有审片单的，意见马上放回单子上，不等用户点「不等了」。那一句和没交成的原因，对话里照样写着；它是哪一轮的还记着，到时候不往说话框里塞
  async function fell(folder, texts, why) {
    if (!whose(folder, texts).some(r => r && r.why == null)) return; const text = await log(folder); let got = false;
    for (const r of whose(folder, texts)) if (r && r.why == null && !text.includes(slip(r.id))) try { await mark(folder, r, false); book.doubt(folder, r.id, why, why !== W.e25); got = true; } catch {}
    if (got) changed(folder);
  }
  // 排着队的话被拿回来了（点了「不等了」，或者没交成）：里头有审片单的，意见放回那条片子的单子上，不往说话框里塞。回剩下的那几句，用户自己另写的话照样还给说话框。
  // 已经放回去过的不再放，不然中间又交成了的会变回没交；核心的记录里有的是真送到了，那一轮照旧算数
  function back(folder, texts) {
    return queue(folder, async () => {
      const list = texts || [], mine = whose(folder, list), text = mine.some(Boolean) ? await log(folder) : '';
      const rest = []; for (const [i, t] of list.entries()) { const r = mine[i]; try { if (!r) rest.push(t); else if (r.why != null) book.drop(folder, r.id); else if (!text.includes(slip(r.id))) { await mark(folder, r, false); book.drop(folder, r.id); } } catch { rest.push(t); } }
      if (rest.length !== list.length) changed(folder);
      return rest;
    });
  }
  // 没问题了：先记下定的是哪一份，再告诉小薇一声（不叫它开工，下次干活先看到）。告诉不成也算定了，told 照实给
  // 正看着的那一份已经被同名的新片子换掉了：不替用户定一份没看过的，回 swapped，页面打开新的给用户看
  function settle(folder, rel, on = true, was = null) {
    return queue(folder, async () => {
      const film = known(folder, rel); let told = true;
      if (on && was && !sameVer(film, was)) return {final: false, swapped: true, told: false};
      if (on) book.settle(folder, film); else book.unsettle(folder, film);
      try { await tell(folder, on ? '我看完了，这一版没问题，就定它了：@「' + film.rel + '」。以后说的成片就是这一版。' : '刚才说定下来的 @「' + film.rel + '」先不算定稿，我还要再看看。'); } catch { told = false; }
      changed(folder);
      return {final: on, told};
    });
  }
  return {begin, ended, open, cards, list, rounds, out, save, edit, picture, remove, send, settle, back, fell, showing: o => pops.showing(o), hold: pops.hold, done: pops.done, gone: pops.gone};
};
