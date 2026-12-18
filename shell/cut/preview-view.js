// 剪辑页预览的全屏和预览画质：不碰页面的那一半，页面（page.js）、主进程（host.cjs）和单测用同一份。
// 预览画质只决定剪辑页预览画布按多少像素画（原画、1/2、1/4），存在这台电脑的页面设置里，不写进时间线，出片不受影响。
// AI 的 cut preview 命令在 <项目>/.creator/cut/preview-ask.json 留一个请求（带编号和时刻），
// 剪辑页开着时每隔一小会儿把自己现在的样子写进 preview-state.json，顺便取回请求；照做以后在样子里记下做完的编号，命令据此回话。
// 同一条路后来还接了时间线缩放（cut zoom：zoom={file,from,to}）和成套换快捷键（cut shortcuts --use：keys='pr' 等）。
(function(root){
  'use strict';
  const QUALITY={'1':1,'1/2':0.5,'1/4':0.25};
  const ASK_MS=15000;   // 请求多久以前留下的就不做了（命令最多等几秒；页面晚打开不该把早先的请求翻出来做）
  const TICK_MS=500;    // 剪辑页开着时多久交一次样子、取一次请求
  function quality(v){const k=String(v==null?'':v).trim();return Object.prototype.hasOwnProperty.call(QUALITY,k)?k:null;}
  // 预览画布的像素：显示大小 × 屏幕缩放 × 画质，至少 1
  function backing(w,h,dpr,q){const k=(dpr>0?dpr:1)*(QUALITY[quality(q)||'1']);return [Math.max(1,Math.round(w*k)),Math.max(1,Math.round(h*k))];}
  // 取回的请求能不能做：格式对、在 ASK_MS 之内、还没做过（done 是做过的最后一个编号）。回整理好的 {id, full?, quality?, zoom?, keys?} 或 null
  function accept(ask,now,done){
    if(!ask||typeof ask!=='object'||Array.isArray(ask))return null;
    const id=typeof ask.id==='string'&&/^[a-z0-9]{6,32}$/.test(ask.id)?ask.id:null,at=Number(ask.at);
    if(!id||id===done||!Number.isFinite(at)||now-at>ASK_MS||at-now>ASK_MS)return null;
    const out={id};
    if('full' in ask){if(typeof ask.full!=='boolean')return null;out.full=ask.full;}
    if('quality' in ask){const q=quality(ask.quality);if(!q)return null;out.quality=q;}
    if('zoom' in ask){const z=ask.zoom,a=z&&Number(z.from),b=z&&Number(z.to);
      if(!z||typeof z.file!=='string'||!z.file||z.file.length>300||!Number.isFinite(a)||!Number.isFinite(b)||a<0||b-a<1e-3||b>1e6)return null;
      out.zoom={file:z.file,from:a,to:b};}
    if('keys' in ask){if(typeof ask.keys!=='string'||!/^[a-z]{1,20}$/.test(ask.keys))return null;out.keys=ask.keys;}
    if('force' in ask){if(typeof ask.force!=='boolean')return null;out.force=ask.force;}   // 换键位时用户问过了（--yes）：用户自己改过的键也换
    return out;}
  const r3=n=>Math.round((Number(n)||0)*1000)/1000;
  // 时间线看得见的范围；快捷键是哪一套、和默认不一样的键（每项只留短的）
  function zoomState(z){return z&&typeof z==='object'?{from:r3(z.from),to:r3(z.to),pps:r3(z.pps),whole:z.whole===true}:null;}
  function keysState(k){if(!k||typeof k!=='object')return null;const c={};
    for(const [id,v] of Object.entries(k.changed&&typeof k.changed==='object'?k.changed:{}).slice(0,80))if(/^[A-Za-z0-9]{1,20}$/.test(id)&&typeof v==='string')c[id]=v.slice(0,40);
    const own={};for(const [id,v] of Object.entries(k.own&&typeof k.own==='object'?k.own:{}).slice(0,80))
      if(/^[A-Za-z0-9]{1,20}$/.test(id)&&Array.isArray(v)&&v.length===2&&v.every(x=>typeof x==='string'))own[id]=v.map(x=>x.slice(0,40));
    return {preset:typeof k.preset==='string'?k.preset.slice(0,20):'',changed:c,said:typeof k.said==='string'?k.said.slice(0,120):'',
      ...(k.own?{near:typeof k.near==='string'?k.near.slice(0,20):'',own}:{})};}
  // 交给主进程写进 preview-state.json 的样子，只留这几项
  function state(s){s=s&&typeof s==='object'?s:{};const c=Array.isArray(s.canvas)?s.canvas.slice(0,2).map(n=>Math.max(0,Math.round(Number(n)||0))):[0,0];
    return {full:s.full===true,window:s.window===true,quality:quality(s.quality)||'1',canvas:c,shown:Array.isArray(s.shown)?s.shown.slice(0,2).map(n=>Math.max(0,Math.round(Number(n)||0))):[0,0],
      file:typeof s.file==='string'?s.file.slice(0,300):'',done:typeof s.done==='string'?s.done.slice(0,40):'',
      ...(s.zoom?{zoom:zoomState(s.zoom)}:{}),...(s.keys?{keys:keysState(s.keys)}:{})};}   // 没交这两样就不写，和原来一样
  const api={QUALITY,ASK_MS,TICK_MS,quality,backing,accept,state};
  root.CutPreview=api;
  if(typeof module==='object'&&module.exports)module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
