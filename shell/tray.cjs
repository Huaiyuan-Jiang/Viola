// 关窗口不丢活：按关闭时还有 AI 在干活，窗口收进右下角托盘，活接着跑，通知照发；托盘图标点一下打开，菜单里能真退出。
// 自查模式（smoke、hiddenCheck、check.userData）下不碰系统托盘：放进去、拿出来只记在 record 里给检查看。
'use strict';
const WORDS = {tip: '小薇：AI 在后台干活', open: '打开小薇', quit: '退出'};

module.exports = function trayHost({Tray, Menu, checking, icon, open, quit}) {
  const record = [];
  let tray = null;
  // icon() 给托盘图标的图（NativeImage，可以是 Promise）。空图在托盘里是一个看不见的空格，宁可报错也不放
  async function show() {
    record.push({call: 'show', at: Date.now()});
    if (checking || tray) return;
    const img = await icon();
    if (!img || img.isEmpty()) throw Error('托盘图标读不到。');
    if (tray) return;
    tray = new Tray(img);   // 留着引用：被回收了图标会自己消失
    tray.setToolTip(WORDS.tip);
    tray.setContextMenu(Menu.buildFromTemplate([{label: WORDS.open, click: open}, {type: 'separator'}, {label: WORDS.quit, click: quit}]));
    if (process.platform !== 'darwin') tray.on('click', open);   // 苹果上点一下就是弹菜单，菜单第一项是「打开小薇」
  }
  function hide() {
    if (record.length && record[record.length - 1].call === 'show') record.push({call: 'hide', at: Date.now()});
    if (tray) { tray.destroy(); tray = null; }
  }
  return {show, hide, record, WORDS, get shown() { return checking ? record.length > 0 && record[record.length - 1].call === 'show' : !!tray; }};
};
