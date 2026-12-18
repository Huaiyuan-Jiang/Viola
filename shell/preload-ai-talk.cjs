// 「AI 之间的对话」窗口的 preload：只暴露两样，取对话和管窗口。主进程那一侧另写。
const {contextBridge,ipcRenderer}=require('electron');
contextBridge.exposeInMainWorld('aiTalk',{
  snapshot:known=>ipcRenderer.invoke('ai-talk:snapshot',known),
  windowControl:action=>ipcRenderer.invoke('ai-talk:window',action),
  pack:()=>ipcRenderer.invoke('creator:pack')
});
