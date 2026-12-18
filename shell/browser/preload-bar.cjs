'use strict';
// 浏览器窗口工具栏（bar.html）的 preload：只给两样，按按钮（act）和收工具栏要画的状态（onState）。
const {contextBridge, ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('bar', {
  act: (what, value) => ipcRenderer.invoke('browser-bar:act', String(what || ''), value == null ? null : String(value)),
  onState: fn => { ipcRenderer.on('browser-bar:state', (_, s) => fn(s)); }
});
