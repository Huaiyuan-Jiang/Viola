// 成员往网页里放了哪些文件；用户点「发出去」以前，确认卡上说清里面有没有要遮、可是没做成的几秒。
// 哪几秒由 plugins/cut/unmade.py 算：成员那条 upload 命令一跑完就记进用户文件夹的 用了没处理过的.jsonl，这里只照念。
'use strict';
const fs = require('node:fs'), path = require('node:path');

// 文件在哪个项目里：往上找到有「后期」的那一层
function projectOf(file) {
  for (let d = path.dirname(file), n = 0; n < 40; d = path.dirname(d), n++) {
    if (fs.existsSync(path.join(d, '后期')) && path.basename(d) !== '后期') return d;
    if (path.dirname(d) === d) return '';
  }
  return '';
}
// files：[{file, at}]。回要说的几句，没有就是空的
function warn(files) {
  const out = [];
  for (const x of files || []) {
    try {
      const work = projectOf(x.file);
      if (!work) continue;
      const post = require('../cut/post.cjs'), log = path.join(post.userDir(), '后期决定', post.projectKey(work), '用了没处理过的.jsonl'), name = path.basename(x.file);
      for (const l of fs.readFileSync(log, 'utf8').split('\n').slice(-200)) {
        let e = null;
        try { e = JSON.parse(l); } catch (err) { continue; }
        if (e && e.what === 'undone:sent' && Number(e.at) * 1000 >= x.at - 1000 && String(e.file).split('、').includes(name)) for (const s of Array.isArray(e.undone) ? e.undone : []) if (typeof s === 'string' && !out.includes(s)) out.push(s);
      }
    } catch (err) { /* 没有这份记录：没有要说的 */ }
  }
  return out.slice(0, 3).map(s => s.slice(0, 200));
}
module.exports = {warn, projectOf};
