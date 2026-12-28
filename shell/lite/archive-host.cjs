// 项目归档和删除：左栏的项目「收起来」进归档（什么都不删），归档里能放回，也只有在归档里才能真的删。
// 两套界面用同一份最近项目（main.cjs 的 recents）：收起来就是从最近项目里拿掉、记进用户目录的 archive.json；放回就是加回最近项目。
// 先写 archive.json 再改最近项目，中途断电最多两边都有，下次打开按 archive.json 算（reconcile），不会两边都没有。
//
// 真的删，删什么看项目在磁盘上的样子（kindOf）：
// - 软件建的项目文件夹：删整个文件夹。里面的素材是复制进来的副本，原件在外面，不动。
//   「软件建的」只认新建项目时写进 .creator 的标记（MARK，记着建在哪），而且路径对得上、最外一层的每一样都是 .creator 之后才出现的；
//   判不清的（没有标记的旧项目、挪过或复制过的、标记坏了的）一律当用户的文件夹（宁可少删）。
// - 用户自己的文件夹直接当项目打开的：只删 .creator（对话、记录、成员的活），文件夹和里面的文件全留着。
// - 两种都一样：素材/片源 里接进来的硬链接只去掉项目里的名字，原片的只读属性改回接之前的样子（照 plugins/sources/link.py 的 remove），原片内容不动。
//   只删确实还是原片另一个名字的（同一个文件、不止一个名字），路上每一层都不能是链接或目录联接；别的一概不碰。
// 经得起断电和文件被占着：先在 archive.json 记下要删哪个、挪到哪（step: moving），再把整个文件夹（或 .creator）一次改名挪成「删除中」的名字，
// 改名成了才记 moved、从归档里拿掉，然后才一样样删。改名要么成要么不成（有文件被别的程序开着时不成，什么都没动）；
// 改名以后断电、或有文件删不掉，下次打开（resume）接着删完。所以左栏和归档里不会出现删了一半的项目。
//
// 放满 90 天自动删。软件替用户删东西，所以宁可晚删、不可误删：
// - 从进归档那一刻（at）算；放回就从归档里拿掉，不再计时；再收进来从头算。用户又从「打开文件夹」打开了它（出现在最近项目里），算放回（adopt）。
// - 只有新界面真的把「快到期」画给用户看过（窗口在前台时页面 notice，记下 noticed 和当时是哪种项目），又过了 3 天，才会删。
//   软件很久没开、一开一批都过了 90 天：这时才提醒，3 天后才删；只用旧界面（没有归档入口、提醒不了）的：永远不删。
//   提醒过、能删的时候软件没开着，又过了 2 天以上才开（STALE_MS）：那次提醒作废，重新提醒、再等 3 天，不会一打开就删。
// - 删的路子和手动真删完全一样（remove）：被占着、成员在干活就这次不删，下次再试；文件夹不在了（比如移动硬盘没插）、和提醒时不是同一种了：不删，重新提醒。
// - 系统时间：记一个见过的最晚时间（clock），只往后挪。现在比它早一小时以上（往回拨了）：这一轮不删、所有提醒作废，at 和 clock 都不动
//   （以前这时把 at 改成拨乱的时间，改回来以后刚收的也算几十年）。收进归档时 at 取现在和 clock 里晚的那个。
//   at 只会往后改（改成现在：没记、记坏了的；比现在晚一天以上的），不会往前改，所以时间乱了只会让项目显得更新、晚删。
//   往前拨（拨到明年）：也要先在新界面上提醒、再等 3 天，用户看得到、来得及放回；拨过去又拨回来，clock 停在那个将来，之后自动删一直不动手（宁可不删）。
// - 删和数文件分批做，每批让一下主进程，删大项目时窗口不卡。
// - 删不在 list 里做（打开归档看的时候不删眼前的行），在打开软件后和每小时一次的 sweep 里做；自动删掉的记在 swept，页面说一句后清掉（seen）。
'use strict';
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto');
const safeJson = require('../safe-json.cjs');

const FILE = 'archive.json', HOME = '.creator', BOOK = '外接片源.json', STAGE = '.删除中-', INTO = '素材/片源', MARK = '小薇建的.json';
const SLACK_MS = 2000;                 // 文件系统记的建立时间有误差：比 .creator 早这么一点以内的，照样算之后出现的
const OLD_FOLDER_MS = 10 * 60 * 1000;  // 文件夹本身比 .creator 早这么久以上：不是软件建的（新建项目时文件夹和 .creator 前后脚建）。只能把 whole 降成 records
const WALK_MOST = 20000;               // 删除前数文件最多数这么多，再多只说「超过」
const DAY = 24 * 3600 * 1000, KEEP_DAYS = 90, SOON_DAYS = 7, GRACE_MS = 3 * DAY, STALE_MS = 2 * DAY, BACKWARD_MS = 3600 * 1000, SWEEP_MS = 3600 * 1000;
const BATCH = 200;                     // 删、数文件时每这么多样让一下主进程
const breathe = () => new Promise(r => setImmediate(r));

const BUSY_CODES = new Set(['EBUSY', 'EPERM', 'EACCES', 'ENOTEMPTY', 'EEXIST']);
const keyOf = p => { const r = path.resolve(String(p || '')); return process.platform === 'win32' ? r.toLowerCase() : r; };
const same = (a, b) => keyOf(a) === keyOf(b);

// archive.json：{v, items: [{folder, name, at, record, putting?, noticed?, noticedMode?}], deleting: [{id, folder, name, mode, target, staged, links, step}],
//   swept: [{name, at, mode}]（自动删掉、页面还没说的）, clock（见过的最晚时间）}。写先写临时文件再改名
function store(file, f = fs) {
  const validShape = v => !!v && typeof v === 'object' && !Array.isArray(v)
    && (!('items' in v) || Array.isArray(v.items))
    && (!('deleting' in v) || Array.isArray(v.deleting))
    && (!('swept' in v) || Array.isArray(v.swept));
  function read(strict = false) {
    const got = safeJson.readJson(file, validShape, {f, delays: f === fs ? undefined : []});
    if (strict && got.state === 'unreadable') throw Error(`归档记录（${file}）现在读不到或被其他程序占着，这次没有改，免得丢掉已归档的项目。等几秒再试。`);
    if (strict && got.state === 'corrupt') throw Error(`归档记录（${file}）坏了或格式不对，这次没有改，免得丢掉已归档的项目。请先备份再检查或删除该文件。`);
    const v = got.state === 'ok' ? got.value : null;
    const items = v && Array.isArray(v.items) ? v.items.filter(x => x && typeof x.folder === 'string' && x.folder) : [];
    const deleting = v && Array.isArray(v.deleting) ? v.deleting.filter(x => x && typeof x.folder === 'string' && typeof x.target === 'string' && typeof x.staged === 'string') : [];
    const swept = v && Array.isArray(v.swept) ? v.swept.filter(x => x && typeof x.name === 'string').slice(-20) : [];
    const clock = v && Number.isFinite(v.clock) ? v.clock : null;
    return {v: 1, items, deleting, swept, clock};
  }
  function write(data) {
    safeJson.writeAtomic(file, JSON.stringify(data), f, f === fs ? undefined : []);
  }
  return {read, write, file};
}

function lstat(f, p) { try { return f.lstatSync(p); } catch { return null; } }
// 只有上级目录仍可读且确实没有这个名字，才能算删完。
function existence(f, p) {
  try { f.lstatSync(p); return true; }
  catch (err) {
    if (err.code === 'ENOENT') {
      try { if (!f.readdirSync(path.dirname(p)).some(n => same(path.join(path.dirname(p),n),p))) return false; } catch {}
    }
    return null;
  }
}
function readonly(st) { return (Number(st.mode) & 0o200) === 0; }
// 文件夹的身份：在哪块盘（卷）、盘上第几号目录。收进归档时记下，提醒时、真删前都核对：换了同盘符的另一块盘、原地换成别的文件夹，号就不一样。
// 读不出（不在了、盘不给号）回 ''，当身份不明
function idOf(f, folder) {
  let st; try { st = f.lstatSync(folder, {bigint: true}); } catch { return ''; }
  return st && st.ino ? String(st.dev) + ':' + String(st.ino) : '';
}

// 新建项目时（projects.cjs 的 createProject）写进 .creator 的标记：这个文件夹是软件在这个路径上建的
function markMade(folder, f = fs) {
  f.mkdirSync(path.join(folder, HOME), {recursive: true});
  f.writeFileSync(path.join(folder, HOME, MARK), JSON.stringify({folder: path.resolve(folder)}));
}
function madeHere(folder, f) {
  const m = lstat(f, path.join(folder, HOME, MARK));
  if (!m || !m.isFile()) return false;
  try { const v = JSON.parse(f.readFileSync(path.join(folder, HOME, MARK), 'utf8')); return !!v && typeof v.folder === 'string' && same(v.folder, folder); } catch { return false; }
}

// 这个文件夹现在是什么：mode 是 gone（不在了）、notProject（没有 .creator，或 .creator 不是真文件夹）、whole（软件建的，整个删）、records（只删 .creator）。
// records 里再分：看得出是用户的（.creator 之前就有东西、文件夹比 .creator 早很多），和认不出的（unsure：没有标记的旧项目、挪过复制过的、建立时间读不出的）
function kindInfo(folder, {f = fs, slack = SLACK_MS} = {}) {
  const st = lstat(f, folder);
  if (!st) return {mode: 'gone'};
  const hs = lstat(f, path.join(folder, HOME));
  if (!hs || hs.isSymbolicLink() || !hs.isDirectory()) return {mode: 'notProject'};
  if (st.isSymbolicLink() || !st.isDirectory() || path.dirname(path.resolve(folder)) === path.resolve(folder)) return {mode: 'records', unsure: false};
  const marked = madeHere(folder, f), born = hs.birthtimeMs;   // 没有软件建的标记、或标记记的不是这个路径（挪过、复制过）：不整个删
  if (!(born > 0) || !(st.birthtimeMs > 0)) return {mode: 'records', unsure: true};
  if (st.birthtimeMs < born - OLD_FOLDER_MS) return {mode: 'records', unsure: false};
  let names; try { names = f.readdirSync(folder); } catch { return {mode: 'records', unsure: true}; }
  for (const n of names) {
    if (n === HOME || n.startsWith(HOME + STAGE)) continue;
    const e = lstat(f, path.join(folder, n));
    if (!e || !(e.birthtimeMs > 0)) return {mode: 'records', unsure: true};
    if (e.birthtimeMs < born - slack) return {mode: 'records', unsure: false};
  }
  if (marked && nested(folder, f)) return {mode: 'records', unsure: true};   // 里面还有别的项目（用户在项目里又开了一个）：不整个删，免得把它连带删了
  return marked ? {mode: 'whole'} : {mode: 'records', unsure: true};
}
// 文件夹里面（不算最外一层自己的 .creator）有没有别的项目：只看文件夹、不跟链接和目录联接走，最多看 NEST_DEPTH 层、NEST_DIRS 个文件夹；看不完当有（宁可少删）
const NEST_DEPTH = 6, NEST_DIRS = 3000;
function nested(folder, f) {
  const todo = [[folder, 0]]; let seen = 0;
  while (todo.length) {
    const [dir, depth] = todo.pop();
    let list; try { list = f.readdirSync(dir, {withFileTypes: true}); } catch { return true; }
    for (const d of list) {
      if (!d.isDirectory() || d.isSymbolicLink()) continue;
      if (depth === 0 && (d.name === HOME || d.name.startsWith(HOME + STAGE))) continue;
      if (d.name === HOME) return true;
      if (++seen > NEST_DIRS || depth + 1 > NEST_DEPTH) return true;
      todo.push([path.join(dir, d.name), depth + 1]);
    }
  }
  return false;
}
const kindOf = (folder, o) => kindInfo(folder, o).mode;

// 接进来的片源（.creator/外接片源.json 里 how=link 的）：{rel, src, was_readonly}，只要在 素材/片源 下面的
function linksOf(home, f = fs, copies = false) {
  let book; try { book = JSON.parse(f.readFileSync(path.join(home, BOOK), 'utf8')); } catch { return []; }
  const files = book && Array.isArray(book.files) ? book.files : [];
  return files.filter(e => e && (e.how === 'link' || (copies && e.how === 'copy')) && typeof e.rel === 'string' && typeof e.src === 'string')
    .map(e => ({rel: e.rel.replace(/\\/g, '/'), src: e.src, was_readonly: !!e.was_readonly, ...(e.how === 'copy' ? {copy:true,sha:e.sha} : {})}))
    .filter(e => e.rel.startsWith(INTO + '/') && e.rel.split('/').every(x => x && x !== '.' && x !== '..' && !x.includes(':')));
}

// base 下面的 rel：路上每一层（含最后一层）都是真的、不是链接或目录联接。回最后一层的 lstat，不是就回 null
function realUnder(base, rel, f) {
  let p = base, st = null;
  for (const x of rel.split('/')) { p = path.join(p, x); st = lstat(f, p); if (!st || st.isSymbolicLink()) return null; }
  return st;
}

// 删项目里一个硬链接的名字（base 是项目文件夹，或删整个时挪成的「删除中」）。只删确实还是原片另一个名字的：
// 路上不经过链接/联接、是普通文件、和 src 是同一个文件（同盘同编号）、不止一个名字；src 是网络路径（\\服务器\…）的不去碰。
// 别的（换成了用户自己的文件、原片不在了、走到项目外面去的）一概不删，算处理完（回 0），用户的文件夹里就留着。
// 删完把原片的只读改回：还有别的名字连着就留着只读，否则照接之前的样子。删不掉（被占着）回 1
function external(base, link, f) {
  const p = path.join(base, link.rel), a0 = realUnder(base, link.rel, f);
  if (!a0 || !a0.isFile() || /^[\\/]{2}/.test(link.src) || !path.isAbsolute(link.src)) return false;
  try {
    const src = f.realpathSync(link.src), root = f.realpathSync(base);
    if (same(src, root) || keyOf(src).startsWith(keyOf(root) + path.sep)) return false;
    const a = f.lstatSync(p, {bigint:true}), o = f.lstatSync(link.src, {bigint:true});
    return o.isFile() && a.ino !== 0n && o.ino === a.ino && o.dev === a.dev && a.nlink > 1n;
  } catch { return false; }
}

// 清整夹和续删共用。接入目录里任何无法证明确有外部原件的文件都留下，包括清单损坏的情况。
async function safeSources(base, links, f, remove = false) {
  const copies = [];
  const known = new Map(links.map(l => [keyOf(path.join(base,l.rel)), l]));
  function visit(dir) {
    for (const n of f.readdirSync(dir)) {
      const p = path.join(dir,n), st = f.lstatSync(p);
      if (st.isSymbolicLink()) continue;
      if (st.isDirectory()) { if (!visit(p)) return false; }
      else {
        const link = known.get(keyOf(p));
        if (!link) return false;
        if (link.copy) {
          if (!link.sha || !st.isFile() || /^[\\/]{2}/.test(link.src)) return false;
          copies.push([link.rel,link.src,link.sha]);
        } else if (!external(base,link,f)) return false;
      }
    }
    return true;
  }
  try {
    let p = base;
    for (const part of INTO.split('/')) {
      if (!f.readdirSync(p).some(n => same(path.join(p,n),path.join(p,part)))) return true;
      p = path.join(p,part);
      const st = f.lstatSync(p);
      if (st.isSymbolicLink()) return true;
      if (!st.isDirectory()) return false;
    }
    if (!visit(p)) return false;
    if (!copies.length) return true;
    const id = idOf(f,base);
    if (!id) return false;
    const ok = await new Promise(resolve => {
      const child = require('node:child_process').execFile(process.env.CREATOR_PYTHON || 'python',
        ['-X','utf8','-B','-m','shell.archive_copies'], {cwd:path.join(__dirname,'..','..'), windowsHide:true},
        error => resolve(!error));
      child.stdin.on('error', () => resolve(false));
      child.stdin.end(JSON.stringify({base,rows:copies,remove}));
    });
    return ok && idOf(f,base) === id;
  } catch { return false; }
}

function unlinkOne(base, link, f = fs) {
  if (!external(base, link, f)) return 0;
  const p = path.join(base, link.rel), a = lstat(f, p);
  if (!a) return 1;
  const ro = readonly(a);
  try { if (ro) f.chmodSync(p, 0o666); f.unlinkSync(p); }
  catch { if (ro) { try { f.chmodSync(p, 0o444); } catch {} } return 1; }
  try { const n = f.statSync(link.src); f.chmodSync(link.src, n.nlink > 1 || link.was_readonly ? 0o444 : 0o666); } catch {}
  return 0;
}

// 一样样删，不跟着链接和目录联接走（删的是链接本身），只读的先去掉只读；每 BATCH 样让一下主进程。回删不掉的个数
async function removeTree(p, f = fs, protect = false) {
  let n = 0;
  async function one(q) {
    if (++n % BATCH === 0) await breathe();
    const st = lstat(f, q);
    if (!st) return existence(f,q) === false ? 0 : 1;
    if (st.isSymbolicLink()) { try { f.unlinkSync(q); return 0; } catch { try { f.rmdirSync(q); return 0; } catch { return 1; } } }
    if (st.isDirectory()) {
      let left = 0, names = [];
      try { names = f.readdirSync(q); } catch { return 1; }
      for (const x of names) left += await one(path.join(q, x));
      if (!left) { try { f.rmdirSync(q); } catch { left++; } }
      return left;
    }
    if (protect && keyOf(q).startsWith(keyOf(path.join(p, INTO)) + path.sep)) return 1;
    try { if (readonly(st)) f.chmodSync(q, 0o666); f.unlinkSync(q); return 0; } catch { return 1; }
  }
  return one(p);
}

// 数一数要删的：文件个数、大小、导出的成片几个（最多数 WALK_MOST 个），每 BATCH 个让一下主进程
async function count(folder, f = fs) {
  let files = 0, bytes = 0, exports = 0, more = false;
  const todo = [[folder, '']];
  while (todo.length && !more) {
    const [dir, rel] = todo.pop();
    let list = []; try { list = f.readdirSync(dir, {withFileTypes: true}); } catch { continue; }
    for (const d of list) {
      const p = path.join(dir, d.name), r = rel ? rel + '/' + d.name : d.name;
      if (d.isSymbolicLink()) continue;
      if (d.isDirectory()) { todo.push([p, r]); continue; }
      files++; if (r.startsWith('导出/')) exports++;
      try { bytes += f.statSync(p).size; } catch {}
      if (files >= WALK_MOST) { more = true; break; }
      if (files % BATCH === 0) await breathe();
    }
  }
  return {files, bytes, exports, more};
}

// deps：userData()、recents {get, set}、busy(folder)（成员在干活、正在复制进这个项目）、release(folder)（关掉这个项目的桥接，放开项目锁）、
// madeFolders（可选）、fs（测试造错用）、slack（测试用）、log
function create(deps) {
  const f = deps.fs || fs, log = deps.log || (() => {});
  const now = () => { const n = Number(deps.now ? deps.now() : Date.now()); return Number.isFinite(n) ? n : Date.now(); };
  const book = () => store(path.join(deps.userData(), FILE), f);
  let queue = Promise.resolve();
  const serial = fn => { const p = queue.then(fn, fn); queue = p.catch(() => {}); return p; };

  // 归档里的项目又出现在左栏（最近项目）里：还记着 putting 的是上次收的时候断电了，把收起做完（从最近项目里拿掉）；
  // 没记着的是用户后来又打开了它（「打开文件夹」），算放回：从归档里拿掉，不再计时。回改了几处
  function adopt(s) {
    const rail = deps.recents.get(), inRail = i => rail.some(r => same(r.folder, i.folder));
    const half = s.items.filter(i => i.putting && inRail(i)), back = s.items.filter(i => !i.putting && inRail(i));
    if (half.length) deps.recents.set(rail.filter(r => !half.some(i => same(i.folder, r.folder))));
    let n = half.length + back.length;
    if (back.length) s.items = s.items.filter(i => !back.includes(i));
    for (const i of s.items) if (i.putting) { delete i.putting; n++; }
    return n;
  }
  function reconcile() {
    const s = book().read(true), n = adopt(s);
    if (n) book().write(s);
    return n;
  }

  const dueOf = i => i.at + KEEP_DAYS * DAY;
  const soonOf = (i, t) => dueOf(i) - t <= SOON_DAYS * DAY;
  // 最早什么时候会自动删：放满 90 天，而且提醒过以后又过了 3 天（还没提醒的，按现在提醒算）
  const whenOf = (i, t) => Math.max(dueOf(i), (Number.isFinite(i.noticed) ? i.noticed : t) + GRACE_MS);
  // 系统时间：见过的最晚时间（clock）只往后挪。现在比它早一小时以上（往回拨了）：ok=false，这一轮不删、提醒都作废，at 和 clock 都不动。
  // at 只往后改：没记、记坏了的改成现在（往回拨着时改成 clock）；比现在晚一天以上的（往前拨着时收进来的）改成现在。
  // 提醒过、能删的时候过了 2 天还没删（软件关着）：作废，重新提醒
  function tick(s) {
    const t = now(), ok = !(Number.isFinite(s.clock) && t < s.clock - BACKWARD_MS);
    const forget = i => { i.noticed = null; i.noticedMode = null; };
    if (ok) s.clock = Math.max(s.clock || 0, t);
    const late = Math.max(t, s.clock || t);
    for (const i of s.items) {
      if (!ok) forget(i);
      if (!Number.isFinite(i.at)) { i.at = late; forget(i); }
      else if (ok && i.at > t + DAY) { i.at = t; forget(i); }
      if (Number.isFinite(i.noticed) && t > Math.max(dueOf(i), i.noticed + GRACE_MS) + STALE_MS) forget(i);
    }
    return {t, ok};
  }

  function list() {
    const s = book().read(true), n = adopt(s), {t, ok} = tick(s);
    book().write(s);   // 记下见过的时间（和 adopt、改过的 at）
    return {items: s.items.map(i => {
      const gone = !lstat(f, i.folder), days = Math.min(KEEP_DAYS, Math.max(0, Math.ceil((whenOf(i, t) - t) / DAY)));
      return {folder: i.folder, protected:!!i.protected, name: i.name || path.basename(i.folder), at: i.at, gone, days, soon: !gone && soonOf(i, t), noticed: Number.isFinite(i.noticed)};
    }), deleting: s.deleting.length, unfinished:s.deleting.map(x => x.staged), swept: s.swept.map(x => ({name: x.name, at: x.at})), adopted: n, day: Math.floor((ok ? t : s.clock) / DAY)};
  }

  // 页面把这一个项目的「快到期」画给了在前台的用户看（左下角冒的那句、或打开的归档里那一行）：快到期、还没记的，记下现在和这是哪种项目。
  // 只记页面说的那一个（以前一次记全部）；文件夹不在的、和收进来时不是同一个文件夹（换了盘）的、收进来时没记身份的不记
  function notice(folder) {
    const s = book().read(true), {t, ok} = tick(s);
    if (ok) for (const i of s.items) {
      if (typeof folder !== 'string' || !same(i.folder, folder)) continue;
      if (Number.isFinite(i.noticed) || !soonOf(i, t) || !i.id || idOf(f, i.folder) !== i.id) continue;
      const mode = kindOf(i.folder, {f, slack: deps.slack});
      if (mode === 'whole' || mode === 'records') { i.noticed = t; i.noticedMode = mode; }
    }
    book().write(s);
    return list();
  }
  function seen() { const s = book().read(true); s.swept = []; book().write(s); return {ok: true}; }

  // 到期的自动删：放满 90 天、提醒过又过了 3 天、不在左栏、还是提醒时那一种。删法就是手动真删那一条（remove）
  async function sweep() {
    const s = book().read(true); adopt(s); const {t, ok} = tick(s); book().write(s);
    if (!ok) return {deleted: [], skipped: 'clock'};
    const deleted = [];
    for (const i of s.items) {
      if (!Number.isFinite(i.noticed) || t < dueOf(i) || t < i.noticed + GRACE_MS) continue;
      if (deps.recents.get().some(r => same(r.folder, i.folder))) continue;
      const mode = kindOf(i.folder, {f, slack: deps.slack});
      if (mode !== i.noticedMode || !i.id || idOf(f, i.folder) !== i.id) {   // 不在了（移动硬盘没插）、和提醒时不是同一种了、不是收进来的那个文件夹了（换了同盘符的盘）：不删，重新提醒
        const u = book().read(true), m = u.items.find(x => same(x.folder, i.folder)); if (m) { m.noticed = null; m.noticedMode = null; book().write(u); }
        continue;
      }
      let r; try { r = await remove(i.folder, mode, i.id); } catch (e) { log('archive sweep', String(e && e.message || e)); continue; }
      if (!r || !r.ok || r.left) continue;   // 被占着、成员在干活：下次再试
      const u = book().read(true); u.swept = [...u.swept, {name: i.name || path.basename(i.folder), at: t, mode}].slice(-20); book().write(u);
      deleted.push(i.folder);
    }
    return {deleted};
  }

  async function put(folder) {
    if (typeof folder !== 'string' || !folder) throw Error('先选一个项目。');
    const record = deps.recents.get().find(r => same(r.folder, folder));
    if (!record) throw Error('这个项目不在左边的列表里了。');
    if (await deps.busy(record.folder)) return {ok: false, busy: true};
    const s = book().read(true), {t} = tick(s);
    // 先记进归档（带 putting），再改最近项目，再去掉 putting：中途断电，下次打开 adopt 认得出是收到一半。
    // 时间往回拨着的时候收进来：按见过的最晚时间记（不让它显得更旧）
    const item = {folder: record.folder, name: record.name || path.basename(record.folder), at: Math.max(t, s.clock || t), id: idOf(f, record.folder), record, putting: true};
    s.items = [item, ...s.items.filter(i => !same(i.folder, record.folder))];
    book().write(s);
    deps.recents.set(deps.recents.get().filter(r => !same(r.folder, record.folder)));
    const done = book().read(true), mine = done.items.find(i => same(i.folder, record.folder)); if (mine) { delete mine.putting; book().write(done); }
    try { await deps.release(record.folder); } catch (e) { log('archive release', String(e && e.message || e)); }
    return {ok: true};
  }

  function back(folder) {
    const s = book().read(true), item = s.items.find(i => same(i.folder, folder));
    if (!item) throw Error('归档里没有这个项目了。');
    if (!lstat(f, item.folder)) throw Error('这个项目的文件夹找不到了，可能被改名、挪走或删掉了。挪回原来的地方再放回。');
    const record = item.record && typeof item.record === 'object' ? {...item.record, folder: item.folder} : {folder: item.folder, name: item.name};
    deps.recents.set([record, ...deps.recents.get().filter(r => !same(r.folder, item.folder))]);
    s.items = s.items.filter(i => i !== item);
    book().write(s);   // 先加回左栏再从归档拿掉：中途断电，下次打开 adopt 看它在左栏、没记 putting，照样算放回，不接着计时
    return {ok: true, folder: item.folder};
  }

  // 删之前给页面看的：删整个文件夹还是只删记录、多少文件、几个成片、几个接进来的片源
  async function plan(folder) {
    const s = book().read(), item = s.items.find(i => same(i.folder, folder));
    if (!item) throw Error('只能删归档里的项目，先把它收进归档。');
    const {mode, unsure} = kindInfo(item.folder, {f, slack: deps.slack});
    const out = {folder: item.folder, name: item.name || path.basename(item.folder), mode, unsure: !!unsure, id: idOf(f, item.folder), linked: 0, files: 0, bytes: 0, exports: 0, more: false};
    if (mode === 'whole' || mode === 'records') out.linked = linksOf(path.join(item.folder, HOME), f).length;
    if (mode === 'whole') Object.assign(out, await count(item.folder, f));
    return out;
  }

  // 改名挪走以后的那一半：去掉片源链接（一口气做完，不让出去）、一样样删；全删完了才把这一条从 archive.json 里拿掉，删不完的下次接着删
  async function finish(entry) {
    let left = 0;
    if (entry.targetId && idOf(f,entry.staged) !== entry.targetId && existence(f,entry.staged) !== false) return 1;
    const base = entry.mode === 'whole' ? entry.staged : entry.folder;
    if (entry.mode === 'whole' && !await safeSources(base, entry.links || [], f, true)) return 1;
    for (const l of entry.links || []) if (!l.copy) left += unlinkOne(base, l, f);
    if (entry.mode === 'records') {   // 用户的文件夹里：片源链接删掉以后空了的文件夹往上删，只删 素材/片源 里面的（片源本身和 素材 不删；不是空的、是链接或联接的不删）
      const into = path.join(entry.folder, INTO), inside = d => { const r = path.relative(into, d); return !!r && !r.startsWith('..') && !path.isAbsolute(r); };
      const dirs = [...new Set((entry.links || []).map(l => path.dirname(l.rel)))].sort((a, b) => b.length - a.length);
      for (const rel of dirs) {
        for (let d = path.join(entry.folder, rel); inside(d); d = path.dirname(d)) {
          const st = realUnder(entry.folder, path.relative(entry.folder, d).replace(/\\/g, '/'), f);
          if (!st || !st.isDirectory()) break;
          try { f.rmdirSync(d); } catch { break; }
        }
      }
    }
    // 链接暂时删不掉，先留下改名后的目录和清单。否则下次只看见空位，会漏掉这一步。
    if (!left) left = await removeTree(entry.staged, f, entry.mode === 'whole');
    const s = book().read(true);
    if (!left) s.deleting = s.deleting.filter(x => x.id !== entry.id);
    else { const e = s.deleting.find(x => x.id === entry.id); if (e) e.left = left; }
    book().write(s);
    if (!left && deps.madeFolders) { try { deps.madeFolders.delete(entry.folder); } catch {} }
    forget(entry.folder);
    return left;
  }

  // want：确认屏上给用户看的是哪种（whole / records）。现在算出来不是那一种（确认屏开着时文件夹变了）：不删，让页面重新给确认
  // 收进归档时排着、没交出去的话（parallel.cjs 记成没交成的）：项目删了就一起清掉，同一个路径以后再打开不会冒出来
  function forget(folder) { if (deps.forget) { try { deps.forget(folder); } catch (e) { log('archive forget', String(e && e.message || e)); } } }
  // 苹果上，留的底（core/gate/originals.py 的 KEPT）里还有文件的，整个挪进项目里看得见的「原片备份」。挪不动就抛错，后面不删
  function rescue(folder) {
    const kept = path.join(folder, HOME, '原片留底'), any = d => f.readdirSync(d, {withFileTypes: true}).some(e => e.isDirectory() ? any(path.join(d, e.name)) : true);
    let some = false;
    try { some = any(kept); } catch (e) { if (!e || e.code !== 'ENOENT') throw Error('没能删：里面还有软件替你留着的原片，读不出来。什么都没动。'); }
    if (!some) return;
    const to = path.join(folder, '原片备份', '上次没关好_' + new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19).replace('T', '_').replace(/:/g, '-'));
    try {
      f.mkdirSync(path.dirname(to), {recursive: true}); f.renameSync(kept, to);
      if (process.platform === 'darwin') require('node:child_process').execFileSync('/usr/bin/chflags', ['-R', 'nouchg', to], {timeout: 30000});   // 底是锁着的，解开用户才动得了
    } catch (e) { throw Error('没能删：里面还有软件替你留着的原片，没能挪出来（' + String(e && e.message || e) + '）。别的什么都没动。'); }
  }
  // want：确认屏上给用户看的是哪种；wantId：确认屏算的时候那个文件夹的身份（自动删带收进来时记的）。
  // 现在算出来不一样（确认屏开着时文件夹变了、换了同盘符的另一块盘）：不删，让页面重新给确认。收进来时记过身份的，和现在不一样也不删
  async function remove(folder, want, wantId) {
    const s = book().read(true), item = s.items.find(i => same(i.folder, folder));
    if (!item) throw Error('只能删归档里的项目，先把它收进归档。');
    if (deps.mac === undefined ? process.platform === 'darwin' : deps.mac) {   // 上次没关好、还没放回去的原片的底在软件的文件夹里，删记录会一起删掉：先挪到外面
      if (await deps.busy(item.folder)) return {ok: false, busy: true};
      rescue(item.folder);
    }
    const mode = kindOf(item.folder, {f, slack: deps.slack});
    if (want !== undefined && want !== mode) return {ok: false, changed: true, mode};   // 页面一定带上；自动删带提醒时那一种
    if (mode === 'gone' || mode === 'notProject') {   // 文件夹不在了、或者已经不是项目了：盘上什么都不动，只从归档里去掉
      s.items = s.items.filter(i => i !== item); book().write(s); forget(item.folder);
      return {ok: true, left: 0, mode};
    }
    const cur = idOf(f, item.folder);
    if ((wantId !== undefined && wantId !== cur) || (item.id && item.id !== cur)) return {ok: false, changed: true, mode};
    if (await deps.busy(item.folder)) return {ok: false, busy: true};
    await deps.release(item.folder);
    const id = crypto.randomBytes(6).toString('hex');
    const target = mode === 'whole' ? item.folder : path.join(item.folder, HOME);
    const staged = mode === 'whole' ? path.join(path.dirname(item.folder), '.' + path.basename(item.folder) + STAGE + id) : path.join(item.folder, HOME + STAGE + id);
    const links = linksOf(path.join(item.folder, HOME), f, mode === 'whole');
    if (mode === 'whole' && !await safeSources(item.folder, links, f)) {
      item.protected = true;
      book().write(s);
      return {ok:false, protected:true};
    }
    const targetId = idOf(f,target), parentId = idOf(f,path.dirname(target));
    if (!targetId || !parentId || !cur || idOf(f,item.folder) !== cur) return {ok:false,changed:true,mode};
    const entry = {id, targetId, parentId, folder: item.folder, name: item.name, mode, target, staged, links, step: 'moving', at: Date.now()};
    s.deleting.push(entry); book().write(s);
    try { f.renameSync(target, staged); }
    catch (e) {
      const t = book().read(true); t.deleting = t.deleting.filter(x => x.id !== id); book().write(t);
      if (e && BUSY_CODES.has(e.code)) return {ok: false, locked: true};
      throw Error('没能删：' + String(e && e.message || e) + ' 什么都没动。');
    }
    const t = book().read(true), mine = t.deleting.find(x => x.id === id);
    if (mine) mine.step = 'moved';
    t.items = t.items.filter(i => !same(i.folder, item.folder));
    book().write(t);
    return {ok: true, left: await finish({...entry, step: 'moved'}), mode};
  }

  // 上次删到一半（断电、有文件被占着）：改名还没成的，当没删（项目还在归档里）；改名成了的，接着删完
  async function resume() {
    const s = book().read(true);
    if (!s.deleting.length) return {resumed: 0, left: 0};
    let resumed = 0, left = 0;
    for (const e of s.deleting) {
      // 旧记录只有路径。原盘、同名文件夹或其父目录已经换过都无法分辨，只列给用户。
      if (!e.targetId || !e.parentId) { left++; continue; }
      const moved = existence(f,e.staged);
      if (moved === null || idOf(f,path.dirname(e.staged)) !== e.parentId ||
          (moved && idOf(f,e.staged) !== e.targetId)) { left++; continue; }
      if (e.step !== 'moved') {
        const there = existence(f,e.target);
        if (there === null || moved === there) { left++; continue; }
        const t = book().read(true);
        if (moved && !there) { const m = t.deleting.find(x => x.id === e.id); if (m) m.step = 'moved'; t.items = t.items.filter(i => !same(i.folder, e.folder)); book().write(t); }
        else { t.deleting = t.deleting.filter(x => x.id !== e.id); book().write(t); continue; }
      }
      if (moved === false) {
        const b = book().read(true);
        b.deleting = b.deleting.filter(x => x.id !== e.id);
        book().write(b);
        continue;
      }
      resumed++; left += await finish({...e, step: 'moved'});
    }
    return {resumed, left};
  }

  return {
    reconcile, resume: () => serial(resume), list: () => serial(async () => { await resume(); return list(); }),
    notice: folder => serial(() => notice(folder)), seen: () => serial(seen), sweep: () => serial(sweep),
    put: folder => serial(() => put(folder)), back: folder => serial(() => back(folder)),
    plan: folder => serial(() => plan(folder)), remove: (folder, want, wantId) => serial(() => remove(folder, want, wantId)), book,
  };
}

// 主进程这一半：creator.lite.archive(op, {folder}) → lite:archive
function install({ipcMain, isTrusted, ...deps}) {
  const a = create(deps);
  try { a.reconcile(); } catch (e) { (deps.log || (() => {}))('archive reconcile', String(e && e.message || e)); }
  const say = what => e => (deps.log || (() => {}))(what, String(e && e.message || e));
  setImmediate(() => { a.resume().catch(say('archive resume')).then(() => a.sweep()).catch(say('archive sweep')); });
  const timer = setInterval(() => { a.sweep().catch(say('archive sweep')); }, SWEEP_MS); if (timer.unref) timer.unref();
  const OPS = {list: () => a.list(), put: o => a.put(o.folder), back: o => a.back(o.folder), plan: o => a.plan(o.folder), remove: o => a.remove(o.folder, String(o.mode || ''), String(o.id || '')),
    notice: o => a.notice(o.folder), seen: () => a.seen()};
  if (deps.checkOps) OPS.sweep = () => a.sweep();   // 只给自查：不用等一小时
  ipcMain.handle('lite:archive', (e, op, o) => {
    if (!isTrusted(e)) throw Error('不认识的来路。');
    if (!Object.hasOwn(OPS, op)) throw Error('不认识的操作。');
    return OPS[op](o && typeof o === 'object' ? o : {});
  });
  return a;
}

module.exports = {create, install, store, kindOf, kindInfo, markMade, linksOf, unlinkOne, removeTree, count, FILE, STAGE, HOME, MARK, DAY, KEEP_DAYS, SOON_DAYS, GRACE_MS, STALE_MS};
