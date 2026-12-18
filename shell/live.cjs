// 成员正在说的话（核心的界面接口.md「成员正在说的话」）：核心把每位此刻在说的那一段写进项目里的 .creator/live/<席位>.json，
// 每次整份替换。这里只读：文件名要是席位名、里面的 seat 和文件名对得上、字段是该有的样子，太大的不读。
// 不出项目：.creator、live 这两层和每个文件都不能是链接，实际路径也要还在项目里，指到别处的一律不读。
// 不卡主进程：全用异步读；同一个项目同时只读一次，慢盘上读得慢时后来的请求等这一次的结果，不叠起来。
// 读坏的（正在被替换、写到一半）放进 unreadable，页面留着上一次的字；不合规矩的直接不要。纯 Node，单元测试直接加载。
const fs = require('node:fs');
const path = require('node:path');
const fsp = fs.promises;

const NAME = /^[A-Za-z0-9_-]{1,40}\.json$/, STATES = new Set(['speaking', 'done', 'cut']), MAX = 256 * 1024, MAX_FILES = 20;
const int = v => Number.isInteger(v) && v >= 0;
const within = (base, real) => { const r = path.relative(base, real); return !!r && !r.startsWith('..') && !path.isAbsolute(r); };

async function readNow(folder) {
  const out = {entries: {}, unreadable: []};
  let base, dir;
  try {
    base = await fsp.realpath(folder);
    for (const d of [path.join(base, '.creator'), dir = path.join(base, '.creator', 'live')]) { const st = await fsp.lstat(d); if (!st.isDirectory()) return out; }   // lstat 不跟链接：链接（含文件夹联接）不算文件夹
    if (!within(base, await fsp.realpath(dir))) return out;
  } catch { return out; }
  let names;
  try { names = (await fsp.readdir(dir)).filter(n => NAME.test(n)).slice(0, MAX_FILES); } catch { return out; }
  await Promise.all(names.map(async n => {
    const seat = n.slice(0, -5), p = path.join(dir, n);
    let v;
    try {
      const st = await fsp.lstat(p);
      if (!st.isFile() || st.size > MAX) return;   // 同上，链接不算文件
      v = JSON.parse(await fsp.readFile(p, 'utf8'));
    } catch { out.unreadable.push(seat); return; }
    if (!v || v.seat !== seat || typeof v.text !== 'string' || !STATES.has(v.state) || !int(v.part) || !int(v.seq) || !(v.job === null || int(v.job))) return;
    const e = out.entries[seat] = {seat, job: v.job, part: v.part, seq: v.seq, text: v.text, state: v.state, said: int(v.said) ? v.said : null, t: typeof v.t === 'number' ? v.t : null};
    // cut 那一份带原因；cuts 是这件活前面每一段没说完的 {part, said, why}（两次读之间上一段的 cut 被盖掉时，从这里补原因）
    if (v.state === 'cut' && typeof v.why === 'string' && v.why.trim()) e.why = v.why.trim().slice(0, 400);
    const cuts = Array.isArray(v.cuts) ? v.cuts.filter(c => c && int(c.part) && typeof c.why === 'string' && c.why.trim()).slice(-20).map(c => ({part: c.part, said: int(c.said) ? c.said : null, why: c.why.trim().slice(0, 400)})) : [];
    if (cuts.length) e.cuts = cuts;
  }));
  return out;
}
const reading = new Map();
function read(folder) {
  if (!folder) return Promise.resolve({entries: {}, unreadable: []});
  if (!reading.has(folder)) reading.set(folder, readNow(folder).finally(() => reading.delete(folder)));
  return reading.get(folder);
}

module.exports = {read, MAX};
