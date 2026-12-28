'use strict';
// 窗口自己的数据放在哪：Electron 原来按 package.json 的包名放在 %APPDATA% 下的老目录，和软件别的东西（%APPDATA%\小薇、
// %LOCALAPPDATA%\小薇）名字对不上，用户照「删掉小薇」清理会漏掉它，删掉的项目还挂在左栏。现在放在 %LOCALAPPDATA%\小薇\窗口。
// 老位置在、新位置还没有时整个搬过来；搬不动（比如老版本还开着，文件被占着）就照旧用老位置，下次打开再搬。
// core/gate/facts.py 的 shell_dirs、remote/auth.py 的 state_dir 认同样的两处。
const fs = require('node:fs'), path = require('node:path');

// Mac 上没有 LOCALAPPDATA：用 ~/Library/Application Support（和 Electron 自己放 creator-shell 的地方同一层），core/gate/facts.py、remote/auth.py 认同一处
function place(old, localAppData, platform = process.platform, home = require('node:os').homedir()) {
  if (!localAppData && platform === 'darwin') localAppData = path.join(home, 'Library', 'Application Support');
  if (!localAppData) return old;
  const mine = path.join(localAppData, '小薇', '窗口');
  // 苹果上包名就叫小薇时，Electron 默认的位置是新位置外面那一层（~/Library/Application Support/小薇，核心的设置也在里面），不是老数据：不搬，直接用新位置
  if (platform === 'darwin' && !path.relative(old, mine).startsWith('..')) return mine;
  if (!fs.existsSync(mine) && fs.existsSync(old)) {
    try { fs.mkdirSync(path.dirname(mine), {recursive: true}); fs.renameSync(old, mine); } catch (e) { /* 搬不动：下面照旧用老位置 */ }
  }
  return fs.existsSync(mine) || !fs.existsSync(old) ? mine : old;
}

module.exports = {place};
