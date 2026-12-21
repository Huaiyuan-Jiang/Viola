// 新项目默认的一组，给页面的那份（main.cjs 的 creator:default-project；设置页「新建项目时会有谁」、改默认一组时重读的都是它）。
// 核心有 defaults 就照它（核心建新项目用的就是它）；核心没有这条命令（桥接回 null）才读软件自带的 默认项目.json（核心那时也只用这份）。
// 读的时候出错（电脑忙、后台没及时回）照实说，不换成自带那组：换了，设置页把自带那组当成用户的，改默认一组时拿它改完存回去，用户自己存的那组就被盖掉。
// 回了东西却不是一组的样子（没有 viola），同样照实说，不换。
'use strict';
const fs = require('node:fs');
const {STOPPED, STARTING} = require('./transport.cjs');

const UNREAD = '这次没读到你存的新项目默认那组，电脑可能有点忙，稍后再试。';

async function read(call, bundled) {
  let d;
  try { d = await call('defaults'); }
  catch (e) {
    const m = String(e && e.message || e);
    if (m.startsWith(STOPPED) || m.startsWith(STARTING)) throw e;   // 后台停了、还在启动：那两句自己说清了，还带着「点刷新」
    throw Error(UNREAD + '\x1e' + m);
  }
  if (d === null || d === undefined) return JSON.parse(fs.readFileSync(bundled, 'utf8'));
  if (!d || typeof d !== 'object' || !d.viola) throw Error(UNREAD + '\x1e核心回的不是一组成员');
  return d;
}

module.exports = {UNREAD, read};
