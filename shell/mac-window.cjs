'use strict';
// 苹果上窗口、菜单和 Windows 不一样的几样，集中在这一处。别的系统上 frame 是空的，hide 就是原来的 win.hide，其余的不调。
// 页面那一头在 ui/os-mac.css、ui/os-mac.js：看 <html data-os="mac"> 给圆点让出左边，藏掉自己画的三个按钮。
const os = require('node:os');
const MAC = process.platform === 'darwin';
const BAR = 40;                                                      // 页面自己画的标题栏有多高（lite/lite.css、ui/base.css 的 .titlebar）
const DOT = Number(os.release().split('.')[0]) >= 25 ? 14 : 16;      // 三个圆点的外框高：macOS 26 起是 14，以前是 16

// 三个圆点用系统自己的，标题栏的字和按钮照旧由页面画；圆点在页面左上角，上下对着标题栏正中，页面左边让出 78px。拼在每个 frame:false 的窗口参数最后面
const frame = MAC ? {frame: true, titleBarStyle: 'hidden', trafficLightPosition: {x: 14, y: Math.round((BAR - DOT) / 2)}} : {};

// 全屏着直接藏窗口，那块屏会剩一片黑：先退出全屏，退完再藏（回的 Promise 到藏好为止）
function hide(win) {
  if (!MAC || !win.isFullScreen()) return win.hide();
  return new Promise(ok => {
    win.once('closed', ok);
    win.once('leave-full-screen', () => { if (!win.isDestroyed()) win.hide(); ok(); });
    win.setFullScreen(false);
  });
}

// 提示框挂在哪个窗口上：苹果上没有挂窗口的提示框会把整个主进程停住，后面画好了也收不掉。挑第一个看得见的，都看不见就不挂
function sheet(wins) { const w = wins.find(x => x && !x.isDestroyed() && x.isVisible()); return w ? [w] : []; }

// 菜单栏上的图标：18 点一张、36 点一张（高分屏）。苹果上读不了 .ico
function trayIcon(nativeImage) {
  const fs = require('node:fs'), at = n => require('node:path').join(__dirname, 'icon', 'mark-' + n + '.png');
  const img = nativeImage.createFromPath(at(18));
  try { img.addRepresentation({scaleFactor: 2, buffer: fs.readFileSync(at(36))}); } catch { /* 只有小的那张也能用 */ }
  return img;
}

const WORDS = {about: '关于小薇', settings: '设置…', hide: '隐藏小薇', others: '隐藏其他', all: '全部显示', quit: '退出小薇',
  edit: '编辑', undo: '撤销', redo: '重做', cut: '剪切', copy: '拷贝', paste: '粘贴', select: '全选',
  window: '窗口', min: '最小化', zoom: '缩放', full: '进入或退出全屏幕', close: '关闭窗口', main: '打开小薇', front: '前置全部窗口',
  help: '帮助', data: '在访达中显示小薇的数据', folder: '选择文件夹', file: '选择文件'};
// 「设置…」：替用户在眼前这一页上按一次 Command+, ，两套界面都认它（lite.js、renderer.js）；设置已经开着就不动
const SETTINGS_KEY = "window.LiteSettings&&LiteSettings.isOpen()||document.body.dispatchEvent(new KeyboardEvent('keydown',{key:',',code:'Comma',metaKey:true,bubbles:true,cancelable:true}))";
// 苹果上 Command+C、V、X、A、Z 都是经菜单做的，没有「编辑」这一栏就全部失灵。
// 按键先给页面，页面自己做了（preventDefault，比如剪辑页的撤销）菜单就不再做；所以这里只放带 Command 的快捷键（不带 Command 的会抢在页面前面）。
function menu({open, showData, settings}) {
  const W = WORDS, line = {type: 'separator'};
  return [
    {label: '小薇', submenu: [{label: W.about, role: 'about'}, line, ...(settings ? [{label: W.settings, accelerator: 'Command+,', click: settings}, line] : []), {label: W.hide, role: 'hide'}, {label: W.others, role: 'hideOthers'}, {label: W.all, role: 'unhide'}, line, {label: W.quit, role: 'quit'}]},
    {label: W.edit, submenu: [{label: W.undo, role: 'undo'}, {label: W.redo, role: 'redo'}, line, {label: W.cut, role: 'cut'}, {label: W.copy, role: 'copy'}, {label: W.paste, role: 'paste'}, {label: W.select, role: 'selectAll'}]},
    {label: W.window, role: 'window', submenu: [{label: W.min, role: 'minimize'}, {label: W.zoom, role: 'zoom'}, {label: W.full, role: 'togglefullscreen'}, {label: W.close, role: 'close'}, line, {label: W.main, click: open}, {label: W.front, role: 'front'}]},
    {label: W.help, role: 'help', submenu: [{label: W.data, click: showData}]},
  ];
}

// 苹果的选文件窗口没有标题栏，写在 title 里的字看不见，要写在 message 里；都没写的至少说清是选文件夹还是选文件
function nameDialogs(dialog) {
  const ask = dialog.showOpenDialog.bind(dialog);
  dialog.showOpenDialog = (...a) => {
    const o = a.at(-1), dir = o && (o.properties || []).includes('openDirectory');
    if (o && Array.isArray(o.properties) && !o.message) a[a.length - 1] = {...o, message: o.title || (dir ? WORDS.folder : WORDS.file)};
    return ask(...a);
  };
}

// 全屏时没有圆点，页面左上角不用让位。页面自己猜不准（窗口拉得和屏幕一样高不等于全屏，带刘海的屏幕上全屏又比屏幕矮），进出全屏、页面画好时由这里告诉它
function watchFull(app) {
  const tell = wc => { const w = !wc.isDestroyed() && wc.getOwnerBrowserWindow?.(); if (w && !w.isDestroyed()) wc.executeJavaScript('window.CreatorMac&&CreatorMac.full(' + w.isFullScreen() + ')').catch(() => {}); };
  const mine = wc => /^file:/.test(wc.isDestroyed() ? '' : wc.getURL());
  app.on('web-contents-created', (_e, wc) => wc.on('dom-ready', () => { if (mine(wc)) tell(wc); }));
  app.on('browser-window-created', (_e, w) => { for (const k of ['enter-full-screen', 'leave-full-screen']) w.on(k, () => require('electron').webContents.getAllWebContents().filter(mine).forEach(tell)); });
}

// ── 退出前的问话，用系统的提示框（页面里画的有时候看不到）。回 true 是用户选了退出 ──
const ASK = {title: '退出小薇？', stop: '停下并退出', stay: '不退出',
  work: '还有 AI 在干活。现在退出，它们会停下。', unsure: '暂时查不到有没有 AI 在干活。现在退出，正在做的活会停下。', export: '正在导出影片。现在退出，导出会中断。', copy: '还有文件正在往项目里复制。现在退出，复制会停下。',
  stuck: '小薇的画面没有反应', stuckMore: '再等等也许会好。现在退出，刚改的几下可能没存上。', quit: '退出', wait: '再等等'};
const box = async (dialog, win, o) => (await dialog.showMessageBox(...sheet([win]), {type: 'warning', defaultId: 1, cancelId: 1, noLink: true, ...o})).response === 0;
const quitAsk = (dialog, win, w) => box(dialog, win, {message: ASK.title, detail: w.exporting ? ASK.export : w.copying !== null && w.copying !== undefined && !(w.folders || []).length ? ASK.copy : w.unsure ? ASK.unsure : ASK.work, buttons: [ASK.stop, ASK.stay]});
const stuckAsk = (dialog, win) => box(dialog, win, {message: ASK.stuck, detail: ASK.stuckMore, buttons: [ASK.quit, ASK.wait]});
// 页面 5 秒答不上一句最简单的话，就当它卡死了：不然退出前等它回话会一直等下去
async function stuck(pages, ms = 5000) {
  for (const p of pages) {
    if (!p || p.isDestroyed() || p.isCrashed() || !p.getURL()) continue;
    let timer; const ok = await Promise.race([p.executeJavaScript('1').then(() => true, () => true), new Promise(r => { timer = setTimeout(() => r(false), ms); })]); clearTimeout(timer);
    if (!ok) return true;
  }
  return false;
}
// 红点只是把窗口收起来，正在放的片子先停住，不然看不见了还在出声
function hush(p) { if (p && !p.isDestroyed()) p.executeJavaScript("(()=>{for(const m of document.querySelectorAll('video,audio'))m.pause();if(window.CutPage)CutPage.pause();})()").catch(() => {}); }

module.exports = {MAC, BAR, frame, hide, sheet, trayIcon, menu, SETTINGS_KEY, nameDialogs, watchFull, quitAsk, stuckAsk, stuck, hush, ASK, WORDS};
