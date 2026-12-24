// 剪辑页、白模页在旧界面那一页里（index.html）。从新界面进去，原来是整个窗口换成那一页重新加载，回来再把新界面整页加载一遍，来回各要大半秒到一秒多。
// 这里把那一页另放一个视图，备在新界面后面：平时看不见、不画、不查后台；点「剪辑」就露出来，点「回到对话」就藏回去，两边都不重新加载。
// 备不了（内存紧、没加载成、进程没了）就回 false，照原来整页换的办法走（lite/lite-host.cjs），功能一样，只是慢。
'use strict';
const ROOM = 3 * 2 ** 30;   // 空闲内存不到这么多就不备：这一页平时占一百多兆，剪过大项目以后三百兆上下
const KEEP = 120000;   // 藏起来以后留多久：来回看两眼不用重新加载，真不用了就还给系统

class SecondPage {
  // win：主窗口；make()：建一个和主窗口同样设置的视图；load(webContents)：加载那一页；changed(front)：前面换成了哪一页（主进程照它把消息发给谁、放谁的素材）
  constructor({win, make, load, changed = () => {}, log = () => {}, freemem = () => require('node:os').freemem()}) {
    Object.assign(this, {win, make, load, changed, log, freemem});
    this.view = null; this.ready = null; this.shown = false; this.failed = 0;
    this.fit = this.fit.bind(this); this.watch = null;
  }
  // 藏着的时候隔一阵看一眼：留够了时候、或者电脑内存真的紧了，就把这一页让出来，下次要进去再加载。至少藏了一分钟才收，离开时发出去的存盘早就存完了
  spare() { clearInterval(this.watch); let hid = 0; this.watch = setInterval(() => { hid += 60000; if (this.shown || !this.view) { clearInterval(this.watch); this.watch = null; } else if (this.freemem() < ROOM / 2) this.drop(); else if (hid >= KEEP && this.ready) this.rest(); }, 60000); if (this.watch.unref) this.watch.unref(); }
  get page() { const v = this.view; return v && v.webContents && !v.webContents.isDestroyed() ? v.webContents : null; }
  owns(sender) { return !!sender && sender === this.page; }
  // 备好：建视图、加载。回加载好没有；正在备就等那一次
  prepare() {
    if (this.ready) return this.ready;
    if (this.failed >= 2 || this.win.isDestroyed() || this.freemem() < ROOM) return Promise.resolve(false);
    if (this.page) return this.fill(this.view);   // 清空歇着的那一页：进程还在，重新加载和原来整页换一样快
    let view; try { view = this.make(); } catch (e) { this.failed++; this.log('second page', String(e && e.message || e)); return Promise.resolve(false); }
    this.view = view; view.setVisible(false); this.win.contentView.addChildView(view); this.fit();
    if (!this.listening) { this.listening = true; for (const k of ['resize', 'maximize', 'unmaximize', 'restore', 'enter-full-screen', 'leave-full-screen']) this.win.on(k, this.fit); }
    const wc = view.webContents;
    wc.on('render-process-gone', (_e, d) => { if (this.page === wc || this.view === view) { this.log('second page gone', d && d.reason); this.failed++; const was = this.shown; this.drop(); if (was && this.onGone) this.onGone(d && d.reason); } });
    return this.fill(view);
  }
  fill(view) {
    this.ready = Promise.resolve().then(() => this.load(view.webContents)).then(() => { const ok = this.view === view; if (ok && !this.shown) this.spare(); return ok; }, e => { this.log('second page load', String(e && e.message || e)); if (this.view === view) { this.failed++; this.drop(); } return false; });
    return this.ready;
  }
  fit() { const v = this.view; if (!v || this.win.isDestroyed()) return; const [width, height] = this.win.getContentSize(); v.setBounds({x: 0, y: 0, width, height}); }
  show() { const p = this.ready && this.page; if (!p || this.win.isDestroyed()) return false; this.fit(); this.view.setVisible(true); this.shown = true; p.focus(); this.changed(p); return true; }
  // 歇着：页面清空，占的几百兆还回去，只留一个空进程。露着的时候不许歇
  rest() { const p = this.page; if (!p || this.shown) return; this.ready = null; this.resting = Promise.resolve(p.loadURL('about:blank')).catch(() => {}); }
  hide() { if (!this.shown) return; this.shown = false; this.spare(); if (this.view) this.view.setVisible(false); if (!this.win.isDestroyed()) { this.win.webContents.focus(); this.changed(this.win.webContents); } }
  // 不要了：关掉这一页（换了设置要重新加载、退出软件）。下次用到再备
  drop() { clearInterval(this.watch); this.watch = null; const v = this.view, was = this.shown; this.view = null; this.ready = null; this.shown = false; if (!v) return;
    try { if (!this.win.isDestroyed()) this.win.contentView.removeChildView(v); } catch (e) { /* 窗口正在关 */ }
    try { if (v.webContents && !v.webContents.isDestroyed()) v.webContents.close(); } catch (e) { /* 已经没了 */ }
    if (was && !this.win.isDestroyed()) this.changed(this.win.webContents); }
}
module.exports = {SecondPage, ROOM, KEEP};
