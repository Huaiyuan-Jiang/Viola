'use strict';
// 说话框旁「预设」要的清单：读软件自带的 presets/预设/<编号>/预设.json，只交给页面编号、名字、一句话，不交参数和规矩（那些由 preset 插件交给 AI）。
// 只读软件自己的文件，不碰项目和用户目录。
const fs = require('node:fs');
const path = require('node:path');

function list(root) {
  let names = [];
  try { names = fs.readdirSync(root, { withFileTypes: true }).filter(d => d.isDirectory() && !d.name.startsWith('_')).map(d => d.name); } catch { return []; }
  const out = [];
  for (const name of names) {
    try {
      const p = JSON.parse(fs.readFileSync(path.join(root, name, '预设.json'), 'utf8').replace(/^﻿/, ''));
      if (p && !p.retired && typeof p.id === 'string' && typeof p.name === 'string') out.push({ id: p.id, number: Number(p.number) || 99, name: p.name, en: String(p.en || ''), line: String(p.line || ''), whole: p.whole_project === true });   // whole：不用先选素材，点了就照整个项目的素材开工
    } catch { /* 读不出的那一份不列 */ }
  }
  return out.sort((a, b) => a.number - b.number);
}

function register({ ipcMain, root = path.join(__dirname, '..', 'presets', '预设') }) {
  ipcMain.handle('creator:job-presets', () => list(root));
}

module.exports = { register, list };
