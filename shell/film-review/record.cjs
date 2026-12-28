'use strict';
// 只读项目里 .creator 下面软件自己留的记录（出片记录、每件活的结果）。inside.cjs 不给点开头的路径，这里单开一道更窄的口子：
// 只读 JSON、只认下面两种路径；每一层都不能是链接或目录联接，读出来的东西太大、写坏了都当没有。全用异步读，不卡主进程。
const fs = require('node:fs'), path = require('node:path');
const fsp = fs.promises;

const BOX = /^[0-9a-f]{8}$/, CUT = ['.creator', 'scratch', 'cut'], JOBS = ['.creator', 'jobs'];
const SMALL = 4 * 1024 * 1024, DOC = 64 * 1024 * 1024;   // 时间线的上限和出片那边一样

// 一层一层看：每一层都得是真文件夹。给最里面那层的绝对路径，有一层不对就给 null
async function folderAt(folder, segs) {
  try {
    let at = await fsp.realpath(folder);
    for (const s of segs) { at = path.join(at, s); if (!(await fsp.lstat(at)).isDirectory()) return null; }   // lstat 不跟链接：链接和目录联接都不算文件夹
    return at;
  } catch { return null; }
}
async function json(dir, name, max) {
  let h = null;
  try {
    const p = path.join(dir, name), st = await fsp.lstat(p);
    if (!st.isFile() || st.size > max) return null;
    h = await fsp.open(p, 'r');
    const now = await h.stat();
    if (now.size > max || now.ino !== st.ino && st.ino) return null;   // 看完大小到打开之间被换掉了
    const v = JSON.parse((await h.readFile('utf8')).replace(/^﻿/, ''));
    return v && typeof v === 'object' && !Array.isArray(v) ? {v, mtime: now.mtimeMs} : null;
  } catch { return null; } finally { if (h) await h.close().catch(() => {}); }
}

// 一件活的结果：{v, mtime}
async function job(folder, n) {
  if (!Number.isSafeInteger(n) || n < 1) return null;
  const dir = await folderAt(folder, [...JOBS, String(n)]);
  return dir ? json(dir, 'result.json', SMALL) : null;
}
// 一件活里带队交过几回话（软件核出不对会退回去让它再交一次）：每一回最后说的那段，早的在前。只写过程的那些话不要
async function turns(folder, n) {
  const dir = Number.isSafeInteger(n) && n > 0 ? await folderAt(folder, [...JOBS, String(n)]) : null, out = []; if (!dir) return out;
  let last = null;
  try {
    const p = path.join(dir, 'events.jsonl'), st = await fsp.lstat(p); if (!st.isFile() || st.size > DOC) return out;
    for (const line of (await fsp.readFile(p, 'utf8')).split('\n')) {
      if (!/"kind": ?"(say|turn.end|round.start)"/.test(line)) continue;
      let e; try { e = JSON.parse(line); } catch { continue; }
      if (e.kind === 'say') last = String(e.text || ''); else { if (e.kind === 'turn.end' && last) out.push(last); last = null; }
    }
  } catch {}
  return out;
}
// 某个时刻以后写完的出片记录：[{box, req, res, mtime}]，早的在前。没出完的（没有 result.json）不在里面
async function exportsSince(folder, since) {
  const dir = await folderAt(folder, CUT);
  if (!dir) return [];
  let names; try { names = (await fsp.readdir(dir)).filter(n => BOX.test(n)); } catch { return []; }
  const out = [];
  for (const box of names) {
    try { if ((await fsp.lstat(path.join(dir, box, 'result.json'))).mtimeMs < since) continue; } catch { continue; }
    const one = await exported(folder, box);
    if (one) out.push(one);
  }
  return out.sort((a, b) => a.mtime - b.mtime || (a.box < b.box ? -1 : 1));
}
async function exported(folder, box) {
  if (typeof box !== 'string' || !BOX.test(box)) return null;
  const dir = await folderAt(folder, [...CUT, box]);
  if (!dir) return null;
  const [req, res] = await Promise.all([json(dir, 'request.json', SMALL), json(dir, 'result.json', SMALL)]);
  return req && res ? {box, req: req.v, res: res.v, mtime: res.mtime} : null;
}
// 出这一版时的时间线
async function timeline(folder, box) {
  if (typeof box !== 'string' || !BOX.test(box)) return null;
  const dir = await folderAt(folder, [...CUT, box]), got = dir && await json(dir, 'timeline.json', DOC);
  return got && Array.isArray(got.v.tracks) ? got.v : null;
}

module.exports = {job, turns, exportsSince, exported, timeline};
