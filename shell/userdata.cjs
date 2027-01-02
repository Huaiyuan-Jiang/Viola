'use strict';
// 窗口自己的数据放在哪：Electron 原来按 package.json 的包名放在 %APPDATA% 下的老目录，和软件别的东西（%APPDATA%\小薇、
// %LOCALAPPDATA%\小薇）名字对不上，用户照「删掉小薇」清理会漏掉它，删掉的项目还挂在左栏。现在放在 %LOCALAPPDATA%\小薇\窗口。
// 老位置在、新位置还没有时整个搬过来；搬不动（比如老版本还开着，文件被占着）就照旧用老位置，下次打开再搬。
// core/gate/facts.py 的 shell_dirs、remote/auth.py 的 state_dir 认同样的两处。
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');

function localDataDir(env = process.env) {
  if (env.LOCALAPPDATA) return env.LOCALAPPDATA;
  if (process.platform === 'win32') return '';
  if (process.platform === 'darwin') return path.join(os.homedir(), 'Library', 'Application Support');
  return env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share');
}

function place(old, localAppData) {
  if (!localAppData) return old;
  const mine = path.join(localAppData, '小薇', '窗口');
  if (!fs.existsSync(mine) && fs.existsSync(old)) {
    try { fs.mkdirSync(path.dirname(mine), {recursive: true}); fs.renameSync(old, mine); } catch (e) { /* 搬不动：下面照旧用老位置 */ }
  }
  return fs.existsSync(mine) || !fs.existsSync(old) ? mine : old;
}

module.exports = {place, localDataDir};
