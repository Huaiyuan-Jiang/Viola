// 把文件拖进对话（主进程用，不依赖 Electron，tests/bring.test.cjs 守着）。
// 项目文件夹里的文件：话里直接写 @「相对路径」。项目外的文件：核心会告诉 AI「不在项目文件夹里，不要去读」（core/desk/desk.py 的 NOW），
// 所以要先复制一份进项目里的 FOLDER 文件夹，复制前页面一定先问（写清复制到哪、多大、盘上还剩多少），用户点了才复制。
// 复制先写到同一文件夹里一个点开头的临时名字，写完才改成正式名字：停下、断电都不会留下半截的「正式」文件；停下时临时文件删掉。
// 同名的已经在那里、大小和修改时间都一样，就当是同一份，不再复制；不一样就另起「名字 (2).扩展名」。复制后的文件保留原来的修改时间。
const fs = require('node:fs');
const path = require('node:path');
const inside = require('./inside.cjs');

// 点「添加素材」选的和拖进来的都放这里。
// 老项目里已经有「拖进来的文件」、还没有新名字的，接着放老的那个，不分成两处（folderOf）。
const FOLDER = '加进来的素材', OLD_FOLDER = '拖进来的文件';
function folderOf(project) {
  try { if (!fs.existsSync(path.join(project, FOLDER)) && fs.statSync(path.join(project, OLD_FOLDER)).isDirectory()) return OLD_FOLDER; } catch {}
  return FOLDER;
}
const MAX_ITEMS = 50;

function key(p) { return path.resolve(p).replace(/[\\/]+$/, '').toLowerCase(); }   // Windows：不分大小写、两种斜杠一样

// 每个拖进来的路径：在不在项目里（在的话相对路径）、是文件还是文件夹、多大；找不到的单独列出来
function classify(folder, paths) {
  const root = fs.realpathSync.native(folder), rootKey = key(root);
  const items = [];
  for (const raw of (Array.isArray(paths) ? paths : []).slice(0, MAX_ITEMS)) {
    if (typeof raw !== 'string' || !raw || !path.isAbsolute(raw)) continue;
    let real, st;
    try { real = fs.realpathSync.native(raw); st = fs.statSync(real); } catch { items.push({path: raw, name: path.basename(raw), missing: true}); continue; }
    const k = key(real), inside = k === rootKey || k.startsWith(rootKey + path.sep);
    const item = {path: real, name: path.basename(real), dir: st.isDirectory(), size: st.isFile() ? st.size : null, inside};
    if (inside) item.rel = path.relative(root, real).split(path.sep).join('/');
    items.push(item);
  }
  return items;
}

// 项目所在的盘还剩多少字节（读不到给 null）
function free(folder) {
  try { const s = fs.statfsSync(folder); return Number(s.bavail) * Number(s.bsize); } catch { return null; }
}

// FOLDER 真实路径要还在项目文件夹里：它是个指向项目外的目录联接（或链接）时，复制就会写到项目外面去。建好以后、每个文件写之前都再看一次
function fenced(folder, dir) {
  let root, real; const name = path.basename(dir);
  try { root = fs.realpathSync.native(folder); real = fs.realpathSync.native(dir); } catch { throw Error('「' + name + '」读不出来，没有复制。'); }
  if (!inside.within(root, real)) throw Error('「' + name + '」指向项目文件夹外面，没有复制，项目外的文件一个都没动。把它删掉或改回普通文件夹再拖。');
}

// 两个文件是不是同一份：大小和时间一样还不够（两个文件夹里各导出一份同名的，时间也可能一样），从头到尾比一遍，不一样的地方一碰到就停。
// 大文件要读一会儿：read 报读了多少，signal 停得下来
async function sameBytes(a, b, size, {signal, read = () => {}} = {}) {
  let x, y;
  try {
    x = await fs.promises.open(a, 'r'); y = await fs.promises.open(b, 'r');
    const N = 4 << 20, p = Buffer.allocUnsafe(N), q = Buffer.allocUnsafe(N);
    for (let i = 0; i < size; i += N) {
      const [m, n] = await Promise.all([x.read(p, 0, N, i), y.read(q, 0, N, i)]);
      if (signal && signal.aborted) throw Object.assign(Error('停下了'), {name: 'AbortError'});   // 读着的时候点了停下也算，最后一块也一样
      if (m.bytesRead !== n.bytesRead || p.compare(q, 0, n.bytesRead, 0, m.bytesRead)) return false;
      read(m.bytesRead);
    }
    return true;
  } catch (e) { if (e && e.name === 'AbortError') throw e; return false; }   // 读不出来就当不是同一份：另放一份，不拿别人的顶
  finally { for (const h of [x, y]) if (h) await h.close().catch(() => {}); }
}

async function target(dir, name, size, mtimeMs, from, how) {
  const ext = path.extname(name), stem = name.slice(0, name.length - ext.length);
  for (let i = 1; i < 10000; i++) {
    const n = i === 1 ? name : `${stem} (${i})${ext}`, p = path.join(dir, n);
    let st; try { st = fs.statSync(p); } catch { return {name: n, file: p, reused: false}; }
    if (st.isFile() && st.size === size && Math.abs(st.mtimeMs - mtimeMs) < 2000 && await sameBytes(from, p, size, how)) return {name: n, file: p, reused: true};
  }
  throw Error('「' + path.basename(dir) + '」里同名的文件太多了。');
}

// 把项目外的文件一个个复制进 FOLDER。onProgress({index, count, name, done, total})；signal 是 AbortSignal，停下时删掉没写完的那个。
// 返回 [{from, rel, reused}]；停下时抛出 name==='AbortError' 的错，已经复制好的照样留着（rel 列在 err.done 里）。
async function copyInto(folder, sources, {onProgress = () => {}, signal, every = 200} = {}) {
  const into = folderOf(folder), dir = path.join(folder, into);
  const files = sources.map(p => { const st = fs.statSync(p); if (!st.isFile()) throw Error('只能复制文件，「' + path.basename(p) + '」不是文件。'); return {from: p, size: st.size, mtimeMs: st.mtimeMs, atime: st.atime, mtime: st.mtime}; });
  const total = files.reduce((n, f) => n + f.size, 0);
  fs.mkdirSync(dir, {recursive: true}); fenced(folder, dir);
  const out = []; let done = 0, last = 0;
  const report = (index, name, force) => { const now = Date.now(); if (force || now - last >= every) { last = now; onProgress({index, count: files.length, name, done, total}); } };
  for (let i = 0; i < files.length; i++) {
    fenced(folder, dir);
    const f = files[i], from = done; let t;
    try { t = await target(dir, path.basename(f.from), f.size, f.mtimeMs, f.from, {signal, read: n => { done = Math.min(from + f.size, done + n); report(i + 1, path.basename(f.from)); }}); }
    catch (e) { e.done = out; throw e; }
    done = from;
    if (t.reused) { done += f.size; out.push({from: f.from, rel: into + '/' + t.name, reused: true}); report(i + 1, t.name, true); continue; }
    const tmp = path.join(dir, '.' + t.name + '.复制中');
    try { fs.rmSync(tmp, {force: true}); } catch {}   // 上次没删掉的半截（比如复制时软件被强行结束）先删掉
    try {
      await new Promise((ok, bad) => {
        if (signal && signal.aborted) return bad(Object.assign(Error('停下了'), {name: 'AbortError'}));
        const r = fs.createReadStream(f.from, {highWaterMark: 4 << 20}), w = fs.createWriteStream(tmp, {flags: 'wx'});
        // 出错或停下：两头都关掉，等写的那头真关上（Windows 上没关上的文件删不掉）再报
        const fail = e => { if (signal) signal.removeEventListener('abort', stop); r.destroy(); if (w.closed) bad(e); else { w.once('close', () => bad(e)); w.destroy(); } };
        const stop = () => fail(Object.assign(Error('停下了'), {name: 'AbortError'}));
        if (signal) signal.addEventListener('abort', stop, {once: true});
        r.on('data', b => { done += b.length; report(i + 1, t.name); });
        r.on('error', fail); w.on('error', fail);
        w.on('finish', () => { if (signal) signal.removeEventListener('abort', stop); ok(); });
        r.pipe(w);
      });
      fs.utimesSync(tmp, f.atime, f.mtime);
      fs.renameSync(tmp, t.file);
    } catch (e) {
      try { fs.rmSync(tmp, {force: true}); } catch {}
      e.done = out; throw e;
    }
    out.push({from: f.from, rel: into + '/' + t.name, reused: false});
    report(i + 1, t.name, true);
  }
  return out;
}

// 复制没做成时给页面的那句话（main.cjs 的 creator:bring 用）：找不到、盘满照实说；别的（源文件被别的程序占着、没有权限、名字太长……）
// 原来把 Node 的英文原文连本机完整路径直接交给页面，现在只给软件通用的那句，错误代号接在记号 \x1e 后面（页面不显示，只进「查看详情」），不带路径
function told(err) {
  const code = err && err.code;
  if (code === 'ENOENT') return Error('有文件找不到了（是不是拔掉了盘或挪走了），没复制完的那个已经删掉。');
  if (code === 'ENOSPC') return Error('盘满了，没复制完的那个已经删掉。');
  if (err && !code && /[一-鿿]/.test(String(err.message || ''))) return err;   // bring.cjs 自己说的中文话（指到项目外、同名太多……）照原样
  return Error('软件出了问题，这一步没做成：\x1e复制拖进来的文件：' + String(code || (err && err.name) || 'Error'));
}

module.exports = {FOLDER, OLD_FOLDER, folderOf, MAX_ITEMS, classify, free, copyInto, told};
