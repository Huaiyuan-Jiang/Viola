/* 软件自带的检查在页面上叫什么。只有一个来源：checks_templates/<名字>.json 里的 title，核心说检查时也照它（core/desk/rules.py 的 title_of）。
   主进程开软件时读一次，页面经 preload 的 creator.checkNames 拿到（main.cjs 的 creator:check-names）；Node 里跑测试时 check-ui.js 直接调这里。
   读法和 title_of 一样：title 压成一行、最多 60 个字；没写、写空了、不是一段字、文件读不了的，照文件名叫。以后加模板只写模板里的 title。 */
'use strict';
const fs = require('node:fs'), path = require('node:path');
const DIR = path.join(__dirname, '..', 'checks_templates');

function titleOf(spec, name) {
  const t = spec && typeof spec === 'object' ? spec.title : null;
  return typeof t === 'string' && t.trim() ? Array.from(t.split(/\s+/).filter(Boolean).join(' ')).slice(0, 60).join('') : name;
}

// {文件名: 页面上的叫法}，按文件名排好；文件夹读不了就是空的（页面照文件名叫）
function read(dir) {
  const out = {};
  let files = [];
  try { files = fs.readdirSync(dir || DIR).filter(f => f.toLowerCase().endsWith('.json')).sort(); } catch (e) { return out; }
  for (const f of files) {
    const name = f.slice(0, -5);
    if (!name || name === '__proto__') continue;
    let spec = null;
    try { spec = JSON.parse(fs.readFileSync(path.join(dir || DIR, f), 'utf8').replace(/^\uFEFF/, '')); } catch (e) { spec = null; }
    out[name] = titleOf(spec, name);
  }
  return out;
}

module.exports = {read, titleOf, DIR};
