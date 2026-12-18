'use strict';
// 起程序只用绝对路径：Node 起裸名字时先找当前文件夹，剪辑页导出用项目里的临时文件夹当当前文件夹，成员往那里放一个 ffmpeg.exe
// 就会在低完整性之外被起。裸名字只在 PATH 里写成绝对路径的文件夹中找（跳过 .、相对路径，也就跳过了当前文件夹），带斜杠的相对路径一律不认，找不到回 null。
// 只用 Node 自带的模块：剪辑页（cut/media.cjs）和小图辅助进程（thumb-frame.cjs）都用它。
const fs = require('node:fs');
const path = require('node:path');

function absExe(name, env = process.env, win = process.platform === 'win32') {
  if (!name || typeof name !== 'string') return null;
  const names = n => (win && !/\.exe$/i.test(n) ? [n + '.exe', n] : [n]);
  const isFile = f => { try { return fs.statSync(f).isFile(); } catch { return false; } };
  if (path.isAbsolute(name)) return names(name).find(isFile) || null;
  if (/[\\/]/.test(name)) return null;
  const key = Object.keys(env).find(k => k.toUpperCase() === 'PATH') || 'PATH';
  for (const d of String(env[key] || '').split(path.delimiter).map(x => x.trim().replace(/^"|"$/g, '')).filter(x => x && path.isAbsolute(x)))
    for (const n of win && !/\.exe$/i.test(name) ? [name + '.exe'] : [name]) { const f = path.join(d, n); if (isFile(f)) return f; }
  return null;
}

module.exports = {absExe};
