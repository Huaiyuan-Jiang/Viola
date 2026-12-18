// 现在项目里是在剪片还是在做白模：新界面据此问用户要不要进剪辑页、白模页。纯看文件，不起任何程序。
// 剪辑：项目里 时间线/ 这一层的 .json（一集一个文件）最近被写过；白模：白模/ 这一层的 .json（场景文件）最近被写过。备份、已删除、道具库在子文件夹里，不算。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const KINDS = {cut: '时间线', previs: '白模'};
const WITHIN_MS = 90_000;

function newest(dir, fsx) {
  let best = null;
  let names; try { names = fsx.readdirSync(dir); } catch { return null; }
  for (const n of names) {
    if (!/\.json$/i.test(n) || n.startsWith('.')) continue;
    try { const st = fsx.statSync(path.join(dir, n)); if (st.isFile() && (!best || st.mtimeMs > best.at)) best = {file: n, at: st.mtimeMs}; } catch {}
  }
  return best;
}
// 回最近被写过的那一种：{kind:'cut'|'previs', file, at}，都没有是 null
function kind(folder, {now = Date.now(), within = WITHIN_MS, fs: fsx = fs} = {}) {
  let out = null;
  for (const [k, dir] of Object.entries(KINDS)) {
    const hit = newest(path.join(folder, dir), fsx);
    if (hit && now - hit.at <= within && now >= hit.at - 5000 && (!out || hit.at > out.at)) out = {kind: k, ...hit};
  }
  return out;
}
module.exports = {kind, KINDS, WITHIN_MS};
