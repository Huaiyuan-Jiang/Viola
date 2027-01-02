'use strict';
// 软件自己的两个文件夹（%APPDATA% 和 %LOCALAPPDATA% 下）原来用旧产品名，新版第一次打开时搬到「小薇」：设置、登录、默认团队、代装的程序都跟着走，用户不用动手。
// 窗口最先起，所以在这里搬；核心和无头引擎单独起时由 core/old_folders.py 搬（同样的规矩，tests 两边各测一遍）。
// 新文件夹已经有了：只把新的里没有的搬进去，新的里有的一律不覆盖；搬不动的（老版本还开着、文件被占着）留在原处，下次打开再搬。
// 搬过去的 JSON 里写着旧文件夹路径的，改指新文件夹。软件别处都不认旧名字。
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const OLD = '创作者Interface', NEW = '小薇';
const BIG = 20 * 1024 * 1024;
const RELEASED = path.join(__dirname, '..', '版本.txt');   // 打发布包时写的，只有发布包里有。从源码跑（检出、导出的副本、打包、各功能线）：这台电脑上装着的旧版还在用旧文件夹，不搬

// Python 的 json.dumps 把中文写成 \u 转义，这样写的路径也要认
const esc = s => JSON.stringify(s).slice(1, -1).replace(/[\u0080-\uffff]/g, c => '\\u' + c.charCodeAt(0).toString(16).padStart(4, '0'));

function spellings(oldDir, newDir) {
  const out = new Map();
  for (const [a, b] of [[oldDir, newDir], [oldDir.replace(/\\/g, '/'), newDir.replace(/\\/g, '/')]]) {
    out.set(a, b); out.set(a.replace(/\\/g, '\\\\'), b.replace(/\\/g, '\\\\')); out.set(esc(a), esc(b));
  }
  return [...out].filter(([a]) => a);
}

function repoint(root, pairs) {
  const spell = pairs.flatMap(([o, n]) => spellings(o, n));
  const walk = dir => {
    let items; try { items = fs.readdirSync(dir, {withFileTypes: true}); } catch (e) { return; }
    for (const it of items) {
      const p = path.join(dir, it.name);
      if (it.isSymbolicLink()) continue;
      if (it.isDirectory()) { if (it.name !== 'node_modules') walk(p); continue; }
      if (!/\.jsonl?$/i.test(it.name)) continue;
      try {
        if (fs.statSync(p).size > BIG) continue;
        const text = fs.readFileSync(p, 'utf8');
        let next = text; for (const [a, b] of spell) next = next.split(a).join(b);
        if (next !== text) { fs.writeFileSync(p + '.moving', next, 'utf8'); fs.renameSync(p + '.moving', p); }
      } catch (e) { try { fs.rmSync(p + '.moving', {force: true}); } catch (_) { /* 留着也无害 */ } }
    }
  };
  walk(root);
}

function merge(oldDir, newDir) {
  for (const it of fs.readdirSync(oldDir, {withFileTypes: true})) {
    const from = path.join(oldDir, it.name), to = path.join(newDir, it.name);
    let there = null; try { there = fs.lstatSync(to); } catch (e) { /* 新的里没有 */ }
    if (there) { if (it.isDirectory() && there.isDirectory()) merge(from, to); continue; }
    try { fs.renameSync(from, to); } catch (e) { /* 被占着：下次再搬 */ }
  }
  try { fs.rmdirSync(oldDir); } catch (e) { /* 还剩搬不动的 */ }
}

function move(base) {
  if (!base) return null;
  const oldDir = path.join(base, OLD), newDir = path.join(base, NEW);
  let st; try { st = fs.lstatSync(oldDir); } catch (e) { return null; }
  if (!st.isDirectory()) return null;
  if (!fs.existsSync(newDir)) {
    try { fs.renameSync(oldDir, newDir); } catch (e) { fs.mkdirSync(newDir, {recursive: true}); merge(oldDir, newDir); }
  } else if (fs.lstatSync(newDir).isDirectory()) merge(oldDir, newDir);
  else return null;
  return [oldDir, newDir];
}

// 外面给了单独的用户目录（测试、自查）就不碰真的那份
// 跑测试时（CREATOR_KEEP_OLD_FOLDERS、CREATOR_FAKE_ONLY）这台电脑上真的文件夹一律不动
function folders(env = process.env) {
  if (env.CREATOR_KEEP_OLD_FOLDERS || env.CREATOR_FAKE_ONLY) return false;
  if (!fs.existsSync(RELEASED) && !env.CREATOR_MOVE_OLD_FOLDERS) return false;
  const moved = [];
  if (!env.CREATOR_USER_DIR) moved.push(move(env.APPDATA || (process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support') : (env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config')))));
  if (!env.CREATOR_PROGRAMS_DIR && !env.CREATOR_USER_DATA) {
    const localBase = env.LOCALAPPDATA || (process.platform === 'win32' ? path.join(os.homedir(), 'AppData', 'Local')
      : process.platform === 'darwin' ? path.join(os.homedir(), 'Library', 'Application Support')
      : (env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share')));
    moved.push(move(localBase));
  }
  const done = moved.filter(Boolean);
  for (const [, newDir] of done) repoint(newDir, done);   // 一个文件夹里的设置可能写着另一个的路径（%LOCALAPPDATA% 下代装的程序）
  return done.length > 0;
}

module.exports = {folders, move, OLD, NEW};
