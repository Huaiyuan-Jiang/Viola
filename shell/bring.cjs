// 把文件拖进对话（主进程用，不依赖 Electron，tests/bring.test.cjs 守着）。
// 项目文件夹里的文件：话里直接写 @「相对路径」。项目外的文件：核心会告诉 AI「不在项目文件夹里，不要去读」（core/desk/desk.py 的 NOW），
// 所以要先复制一份进项目里的 FOLDER 文件夹，复制前页面一定先问（写清复制到哪、多大、盘上还剩多少），用户点了才复制。
// 复制先写到同一文件夹里一个点开头的临时名字，写完才改成正式名字：停下、断电都不会留下半截的「正式」文件；停下时临时文件删掉。
// 同名的已经在那里、大小和修改时间都一样，就当是同一份，不再复制；不一样就另起「名字 (2).扩展名」。复制后的文件保留原来的修改时间。
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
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
      if (m.bytesRead !== Math.min(N, size - i) || m.bytesRead !== n.bytesRead || p.compare(q, 0, n.bytesRead, 0, m.bytesRead)) return false;
      read(m.bytesRead);
    }
    return true;
  } catch (e) { if (e && e.name === 'AbortError') throw e; return false; }   // 读不出来就当不是同一份：另放一份，不拿别人的顶
  finally { for (const h of [x, y]) if (h) await h.close().catch(() => {}); }
}

function checkSource(f) {
  const s = fs.statSync(f.from, {bigint: true});
  if (['dev', 'ino', 'size', 'mtimeNs', 'ctimeNs'].some(k => s[k] !== f.stat[k])) throw Error('复制时原文件变了，请等它写完后再添加。');
}

// 同目录硬链接只会新建。移动盘不支持硬链接时用 Windows 的不覆盖改名。
async function publish(tmp, dest) {
  try { fs.linkSync(tmp, dest); }
  catch (e) {
    // 苹果上改名会盖掉同名的，移动硬盘（exFAT）又没有硬链接：先看有没有同名的，有就报错由上面另起名字，没有才改名。不再整份复制一遍：大素材要等两倍时间，中途退出还会留下半截
    if (process.platform === 'darwin' && ['ENOTSUP', 'EOPNOTSUPP', 'ENOSYS', 'EPERM', 'EINVAL', 'UNKNOWN'].includes(e.code)) {
      try { fs.lstatSync(dest); } catch (x) { if (x.code !== 'ENOENT') throw x; fs.renameSync(tmp, dest); return; }
      throw Object.assign(Error('已经有同名的'), {code: 'EEXIST'});
    }
    if (process.platform !== 'win32' || !['ENOTSUP', 'ENOSYS', 'EPERM', 'EINVAL', 'UNKNOWN'].includes(e.code)) throw e;
    const move = 'import os,sys\ntry: os.rename(*sys.argv[1:])\nexcept FileExistsError: sys.exit(17)';
    try { await require('node:util').promisify(require('node:child_process').execFile)(process.env.CREATOR_PYTHON || 'python',
      ['-I', '-S', '-B', '-c', move, tmp, dest], {windowsHide: true, timeout: 15000}); }
    catch (err) { if (err.code === 17) err.code = 'EEXIST'; throw err; }
    return;
  }
  try { fs.unlinkSync(tmp); } catch {}   // 正式文件已经就位
}

async function target(dir, name, size, mtimeMs, from, how) {
  const ext = path.extname(name), stem = name.slice(0, name.length - ext.length);
  for (let i = 1; i < 10000; i++) {
    const n = i === 1 ? name : `${stem} (${i})${ext}`, p = path.join(dir, n);
    let st; try { st = fs.lstatSync(p); } catch (e) { if (e.code !== 'ENOENT') throw e; return {name: n, file: p, reused: false}; }
    if (st.isFile() && st.size === size && Math.abs(st.mtimeMs - mtimeMs) < 2000 && await sameBytes(from, p, size, how)) return {name: n, file: p, reused: true};
  }
  throw Error('「' + path.basename(dir) + '」里同名的文件太多了。');
}

// 只清理本机同一来源、进程确实已退出的副本。老名字、权限不足和进程号复用都保留。
function clearParts(folder, dir, prefix) {
  try {
    fenced(folder, dir);
    for (const file of fs.readdirSync(dir, {withFileTypes: true})) {
      if (!file.isFile() || !file.name.startsWith(prefix)) continue;
      const part = /^(\d+)-[0-9a-f-]{36}\.复制中$/.exec(file.name.slice(prefix.length));
      if (!part) continue;
      try { process.kill(Number(part[1]), 0); }
      catch (e) { if (e.code === 'ESRCH') fs.unlinkSync(path.join(dir, file.name)); }
    }
  } catch {}   // 正式文件已经复制成功
}

// 苹果：iPhone 拍的照片是 HEIC，剪辑页、导出、AI 看图都读不了，拖进来会没有动静。用系统自带的 sips 先转成 JPG（颜色收成 sRGB）再放进项目，原片不动。
// 没有 HEIC 回 null；转不成的照原样复制
const HEIC = /\.hei[cf]$/i;
async function photos(sources, signal) {
  if (!sources.some(p => HEIC.test(p))) return null;
  const run = require('node:util').promisify(require('node:child_process').execFile);
  const box = await fs.promises.mkdtemp(path.join(require('node:os').tmpdir(), 'xiaowei-heic-')), from = new Map(), list = [];
  for (const [i, p] of sources.entries()) {
    let to = null;
    if (HEIC.test(p) && !(signal && signal.aborted)) try {
      const dir = path.join(box, String(i)), st = fs.statSync(p); fs.mkdirSync(dir);
      to = path.join(dir, path.basename(p).replace(HEIC, '.jpg'));
      await run('/usr/bin/sips', ['-s', 'format', 'jpeg', '-s', 'formatOptions', '92', '--matchTo', '/System/Library/ColorSync/Profiles/sRGB Profile.icc', p, '--out', to], {timeout: 60000});
      if (!fs.statSync(to).size) throw Error('空的');
      fs.utimesSync(to, st.atime, st.mtime); from.set(to, p);
    } catch { to = null; }
    list.push(to || p);
  }
  return {box, from, list};
}

// 把项目外的文件一个个复制进 FOLDER。onProgress({index, count, name, done, total})；signal 是 AbortSignal，停下时删掉没写完的那个。
// 返回 [{from, rel, reused}]；停下时抛出 name==='AbortError' 的错，已经复制好的照样留着（rel 列在 err.done 里）。
async function copyInto(folder, sources, {onProgress = () => {}, signal, every = 200, plain = false} = {}) {
  const shot = plain || process.platform !== 'darwin' ? null : await photos(sources, signal);
  if (shot) {
    const back = list => (list || []).map(r => ({...r, from: shot.from.get(r.from) || r.from}));
    try { return back(await copyInto(folder, shot.list, {onProgress, signal, every, plain: true})); }
    catch (e) { e.done = back(e.done); throw e; }
    finally { try { fs.rmSync(shot.box, {recursive: true, force: true}); } catch {} }
  }
  const into = folderOf(folder), dir = path.join(folder, into);
  const files = sources.map(p => { const st = fs.statSync(p, {bigint: true}); if (!st.isFile()) throw Error('只能复制文件，「' + path.basename(p) + '」不是文件。'); return {from: p, stat: st, size: Number(st.size), mtimeMs: Number(st.mtimeMs), atime: st.atime, mtime: st.mtime}; });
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
    try { checkSource(f); } catch (e) { e.done = out; throw e; }
    const prefix = '.viola-' + crypto.createHash('sha256').update(require('node:os').hostname() + '\0' + key(f.from)).digest('hex').slice(0, 24) + '-';
    if (t.reused) { clearParts(folder, dir, prefix); done += f.size; out.push({from: f.from, rel: into + '/' + t.name, reused: true}); report(i + 1, t.name, true); continue; }
    const tmp = path.join(dir, prefix + process.pid + '-' + crypto.randomUUID() + '.复制中');
    try {
      await new Promise((ok, bad) => {
        if (signal && signal.aborted) return bad(Object.assign(Error('停下了'), {name: 'AbortError'}));
        const r = fs.createReadStream(f.from, {highWaterMark: 4 << 20}), w = fs.createWriteStream(tmp, {flags: 'wx'});
        // 出错或停下：两头都关掉，等写的那头真关上（Windows 上没关上的文件删不掉）再报。只认头一个原因：停下时正写着一块，写的那头随后还会报一次错，不能盖掉「停下了」
        let why = null;
        const fail = e => { why = why || e; if (signal) signal.removeEventListener('abort', stop); r.destroy(); if (w.closed) bad(why); else { w.once('close', () => bad(why)); w.destroy(); } };
        const stop = () => fail(Object.assign(Error('停下了'), {name: 'AbortError'}));
        if (signal) signal.addEventListener('abort', stop, {once: true});
        r.on('data', b => { done += b.length; report(i + 1, t.name); });
        r.on('error', fail); w.on('error', fail);
        w.on('close', () => { if (signal) signal.removeEventListener('abort', stop); if (w.writableFinished) ok(); });
        r.pipe(w);
      });
      if (done - from !== f.size || fs.statSync(tmp).size !== f.size) throw Error('文件没有复制完整，请等原文件写完后再添加。');
      fs.utimesSync(tmp, f.atime, f.mtime);
      for (let attempts = 0; ; attempts++) {
        if (signal && signal.aborted) throw Object.assign(Error('停下了'), {name: 'AbortError'});
        fenced(folder, dir); checkSource(f);
        try { await publish(tmp, t.file); break; }
        catch (e) {
          if (e.code !== 'EEXIST' || attempts >= 50) throw e;
          t = await target(dir, path.basename(f.from), f.size, f.mtimeMs, f.from, {signal});
          if (t.reused) { checkSource(f); fs.unlinkSync(tmp); break; }
        }
      }
    } catch (e) {
      try { fs.rmSync(tmp, {force: true}); } catch {}
      e.done = out; throw e;
    }
    clearParts(folder, dir, prefix);
    out.push({from: f.from, rel: into + '/' + t.name, reused: t.reused});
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
  const no = require('./mac-allow.cjs').told(err);   // 苹果上用户没允许进「桌面」「下载」这些地方
  if (no) return Error(no);
  if (err && !code && /[一-鿿]/.test(String(err.message || ''))) return err;   // bring.cjs 自己说的中文话（指到项目外、同名太多……）照原样
  return Error('软件出了问题，这一步没做成：\x1e复制拖进来的文件：' + String(code || (err && err.name) || 'Error'));
}

module.exports = {FOLDER, OLD_FOLDER, folderOf, MAX_ITEMS, classify, free, copyInto, told};
