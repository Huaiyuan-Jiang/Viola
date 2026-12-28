'use strict';
// 不是 Windows 时，结束自己起的一个进程和它的子孙（Windows 用 taskkill /T，各处自己写着）。
// 只杀父进程，它起的 ffmpeg、cloudflared、AI 程序会被系统收养，接着占着内存和端口。先照进程表数清子孙再动手：父进程一没，父子关系就断了。
// 只按进程号，不按名字。core/onmac.py 的 kill_tree 是 Python 那一头的同一件事。
const cp = require('node:child_process');

// 子孙的进程号，近的在前；text 是 ps 打出来的「进程号 父进程号」
function under(pid, text) {
  const kids = new Map();
  for (const l of String(text || '').split('\n')) { const m = /^\s*(\d+)\s+(\d+)\s*$/.exec(l); if (m) { const p = Number(m[2]); kids.set(p, [...(kids.get(p) || []), Number(m[1])]); } }
  const out = [], seen = new Set([pid]);
  for (let row = [pid]; row.length;) { const next = []; for (const p of row) for (const k of kids.get(p) || []) if (!seen.has(k)) { seen.add(k); next.push(k); out.push(k); } row = next; }
  return out;
}

function killTree(pid, {signal = 'SIGKILL', kill = process.kill.bind(process), table = () => cp.execFileSync('/bin/ps', ['-axo', 'pid=,ppid='], {encoding: 'utf8', timeout: 5000, stdio: ['ignore', 'pipe', 'ignore']})} = {}) {
  if (!Number.isInteger(pid) || pid <= 1 || pid === process.pid) return [];
  let all = [pid]; try { all = [pid, ...under(pid, table())]; } catch { /* 进程表读不到，至少结束它自己 */ }
  for (const p of all) if (p !== process.pid) try { kill(p, signal); } catch { /* 已经没了 */ }
  return all;
}

module.exports = {killTree, under};
