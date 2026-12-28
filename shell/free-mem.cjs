'use strict';
// 电脑还有多少内存能用（字节）。苹果上 os.freemem 只数完全空着的页，平时就只有一两百兆，照它判断会一直以为内存不够：
// 第二条片子永远排队、剪辑页永远不备。系统拿来缓存文件的、随时能收回的也算能用。别的系统照旧用 os.freemem。
const os = require('node:os');

function freeMem() {
  if (process.platform !== 'darwin') return os.freemem();
  try {
    const m = process.getSystemMemoryInfo(), kb = [m.free, m.fileBacked, m.purgeable].reduce((n, v) => n + (Number(v) > 0 ? Number(v) : 0), 0);
    return Math.max(os.freemem(), Math.min(kb * 1024, os.totalmem()));
  } catch { return os.freemem(); }
}

module.exports = {freeMem};
