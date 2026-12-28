// 「正在打开」的小卡片：主窗口的页面画好以前一直在屏幕上转，没画好时再双击，叫到前面的也是它（first-show.cjs 的 card）。
// 样子、大小、位置、字都和启动器那个小窗（launcher/打开.cs 的 Splash）一样：启动器看到软件的第一个窗口就关，前后两个接得上，看不出换了一个。改了一边要改另一边。
// 单独一个很小的页面（loading.html，没有脚本），转圈不靠主进程和首页，那两边忙着时照样转。它自己也是画好了才露出来。
'use strict';
const path = require('node:path');
const MAC = process.platform === 'darwin';   // 苹果没有启动器那个小窗要接，窗口都是圆角、用系统的字
const W = 380, H = 132, AWAY_MS = 200, LATER_MS = 20000;   // 过了 LATER_MS 换成第二句，从软件进程起来那一刻算（启动器也是）

function openCard({BrowserWindow, screen, light, background, icon, title, dress = () => {}, isClosing = () => false}) {
  const area = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;   // 启动器那个小窗摆在鼠标所在那块屏的正中
  const win = new BrowserWindow({width: W, height: H, x: Math.round(area.x + (area.width - W) / 2), y: Math.round(area.y + (area.height - H) / 2),
    frame: false, thickFrame: false, roundedCorners: MAC, resizable: false, minimizable: false, maximizable: false, fullscreenable: false, show: false, backgroundColor: background, icon, title,
    webPreferences: {contextIsolation: true, nodeIntegration: false, sandbox: true, javascript: false, spellcheck: false, backgroundThrottling: false}});
  // 热更新的入口（boot.cjs 的 watch、update/ipc.cjs 的 quickClose）在 browser-window-created 时给每个窗口挂 did-finish-load，头一个载入完的就当成新版开好了。
  // 小卡片载入完不算：算了的话，首页出不来的新版也会被记成开好了，永远退不回上一版。用户电脑上的 boot.cjs 可能是老的，只能在这一边改。
  // 那个事件在 new 的时候就同步发完了，Electron 自己不在 did-finish-load 上挂东西（44.10 上量过），所以这里去掉的只有它们挂的；要赶在 loadFile 前面
  win.webContents.removeAllListeners('did-finish-load');
  let up = false, over = false, hidden = false, t = null;
  const show = () => { if (up && !hidden && !win.isDestroyed()) win.show(); };
  dress(win);
  win.once('ready-to-show', () => { up = true; show(); });
  win.on('close', e => { if (!over && !isClosing()) e.preventDefault(); });   // 按 Alt+F4 关不掉：关了它，没画好时屏幕上就什么都没有了
  win.on('page-title-updated', e => e.preventDefault());
  win.webContents.setWindowOpenHandler(() => ({action: 'deny'})); win.webContents.on('will-navigate', e => e.preventDefault());
  const left = Math.max(0, LATER_MS - (Date.now() - (process.getCreationTime() || Date.now())));
  win.webContents.once('dom-ready', () => { win.webContents.insertCSS(`:root{--later:${left}ms!important}` + (MAC ? 'body{border:0!important;font-family:-apple-system,"PingFang SC",sans-serif!important}' : '')).catch(() => {}); });
  win.loadFile(path.join(__dirname, 'loading.html'), {hash: light ? 'light' : 'dark'}).catch(() => {});
  return {
    win,
    front() { if (!up || hidden || win.isDestroyed()) return; win.show(); win.focus(); },
    // 提示框弹着时收起来：两个都摆在屏幕正中，点一下小卡片它就盖住提示框的按钮。等提示框到了前面再藏，不然中间会空一下，前台也会让给别的软件
    away() { if (hidden || MAC) return; hidden = true; t = setTimeout(() => { if (!win.isDestroyed()) win.hide(); }, AWAY_MS); },
    back() { if (!hidden) return; hidden = false; clearTimeout(t); show(); },
    close() { over = true; clearTimeout(t); if (!win.isDestroyed()) win.destroy(); },
  };
}

module.exports = {openCard};
