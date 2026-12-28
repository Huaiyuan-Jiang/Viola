'use strict';
// 苹果上「桌面」「文稿」「下载」、移动硬盘、网络硬盘和云盘，软件头一次进去时系统会弹框问用户。点了「不允许」，以后不再问，每次都直接回 EPERM（平常的没有权限是 EACCES）。
// 这里认出这一种，说清是谁不让、到哪里打开；不是苹果、不是这几处的回空，照原来的说法。Python 那边是 core/onmac.py 的 not_allowed，两处同一句
const os = require('node:os');const path = require('node:path');
const HOME = [['Desktop', '「桌面」'], ['Documents', '「文稿」'], ['Downloads', '「下载」'], ['Library/Mobile Documents', '「iCloud 云盘」'], ['Library/CloudStorage', '云盘']];

function place(file, home = os.homedir()) {
  const f = String(file || '');
  for (const [dir, name] of HOME) { const top = path.posix.join(home, dir); if (f === top || f.startsWith(top + '/')) return name; }
  return f.startsWith('/Volumes/') ? '移动硬盘或网络硬盘' : '';
}
// err：Node 的磁盘错；file 不给就用错误里带的路径
function told(err, file, {platform = process.platform, home} = {}) {
  if (platform !== 'darwin' || !err || err.code !== 'EPERM') return '';
  const name = place(file || err.path, home) || (err.dest ? place(err.dest, home) : '');
  return name ? '系统没让小薇用' + name + '里的文件。打开「系统设置」，点「隐私与安全性」，再点「文件与文件夹」，把「小薇」下面对应的开关打开，然后退出小薇，重新打开再试。' : '';
}

module.exports = {place, told};
