// 没有项目时用户说第一句话，软件自己建项目要起的名字。纯函数，tests/lite-project-name.test.cjs 守着。
// 规矩：取第一句话里第一个像样的分句，最多 16 个字；没有话只有文件，用第一个文件的名字；都没有用「新项目 N」。
// 名字过 projects.cjs 的 projectName 的检查（Windows 不让用的写法）；同名的文件夹加数字。
'use strict';
const path = require('node:path');
const {projectName, suggestName, LONG} = require('../projects.cjs');

const MAX = 16;
const GREET = /^(你好|您好|嗨|哈喽|哈啰|在吗|在不在|hi|hello|hey|喂|请问|麻烦|帮我|请)[啊呀吗呢吧！!。，,\s]*$/i;
// 去掉 @「路径」、网址、Windows 不让用的符号
function clean(s) {
  return String(s || '').replace(/@「[^」]*」/g, ' ').replace(/https?:\/\/\S+/gi, ' ')
    .replace(/[\/:*?"<>|\x00-\x1f]/g, ' ').replace(/\s+/g, ' ').trim();
}
function cut(s) {
  const chars = Array.from(s);
  return (chars.length > MAX ? chars.slice(0, MAX).join('') : s).replace(/[. ，,、；;：]+$/, '').trim();
}
function fromText(text) {
  const bare = String(text || '').replace(/@「[^」]*」/g, '\n').replace(/https?:\/\/\S+/gi, '\n');   // 路径和网址里有点和斜杠，先去掉再按标点分
  for (const part of bare.split(/[，。！？!?,.;；\n\r]+/)) {
    const c = clean(part);
    if (Array.from(c).length >= 3 && !GREET.test(c)) return cut(c);
  }
  return '';
}
function fromFile(paths) {
  for (const p of Array.isArray(paths) ? paths : []) {
    if (typeof p !== 'string' || !p) continue;
    const stem = clean(path.basename(p, path.extname(p)));
    if (Array.from(stem).length >= 2) return cut(stem);
  }
  return '';
}
function valid(name) { try { return projectName(name); } catch { return ''; } }

// exists(名字) 说这个名字在放项目的文件夹里有没有被占
function nameFor({text, paths, root, exists}) {
  const base = valid(fromText(text) || fromFile(paths));
  const taken = exists || (() => false);
  const fits = n => path.join(root, n).length <= LONG;
  if (base) {
    for (let i = 1; i < 100; i++) {
      const n = i === 1 ? base : base + ' ' + i;
      if (fits(n) && !taken(n) && valid(n)) return n;
    }
  }
  let n = 1; while (taken('新项目 ' + n)) n++;
  return '新项目 ' + n;
}
module.exports = {MAX, fromText, fromFile, nameFor, suggestName};
