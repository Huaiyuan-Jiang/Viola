// 剪辑页预览的样子和 AI 留的请求，主进程这一半：<项目>/.creator/cut/preview-state.json 和 preview-ask.json。
// 只在项目里真实的 .creator/cut 文件夹里读写（它指到项目外面就不碰），文件都很小，超过 4 KB 当坏的。
// 页面每半秒来一次，但样子没变时只隔 KEEP 补写一次（命令按「3 秒内写过」判断剪辑页开着），读写都不卡主线程。
const fs=require('node:fs');const fsp=require('node:fs/promises');const path=require('node:path');
const inside=require('../inside.cjs');const V=require('./preview-view.js');
const MAX=4096;
const KEEP=1500;       // 样子没变时多久补写一次；plugins/cut/preview_cmd.py 的 FRESH（3 秒）要比它加上页面半秒一次的间隔还宽
const BOX_MS=10000;    // 项目里 .creator/cut 的真实位置记多久再重新核一次
function box(folder){let b;try{b=fs.realpathSync.native(folder);}catch{return null;}const d=path.join(b,'.creator','cut');
  try{fs.mkdirSync(d,{recursive:true});const real=fs.realpathSync.native(d);return inside.within(b,real)?real:null;}catch{return null;}}
const boxes=new Map(),wrote=new Map();
function boxOf(folder,now){const c=boxes.get(folder);if(c&&c.dir&&now-c.at<BOX_MS)return c.dir;
  const dir=box(folder);if(boxes.size>=50)boxes.clear();boxes.set(folder,{dir,at:now});return dir;}
function read(file){try{const st=fs.lstatSync(file);if(!st.isFile()||st.size>MAX)return null;return JSON.parse(fs.readFileSync(file,'utf8').replace(/^﻿/,''));}catch{return null;}}
async function readLater(file){try{const st=await fsp.lstat(file);if(!st.isFile()||st.size>MAX)return null;return JSON.parse((await fsp.readFile(file,'utf8')).replace(/^﻿/,''));}catch{return null;}}
// 页面交来现在的样子：变了（或隔了 KEEP）才写进 preview-state.json（带时刻），回 AI 留的请求原样（页面自己用 accept 判断做不做）
async function exchange(folder,s,now=Date.now()){const d=boxOf(folder,now);if(!d)return {ask:null};
  const clean=V.state(s),file=path.join(d,'preview-state.json'),body=JSON.stringify(clean),last=wrote.get(file);
  if(!last||last.body!==body||now-last.at>=KEEP){
    if(wrote.size>=50&&!last)wrote.clear();wrote.set(file,{body,at:now});
    const tmp=file+'.'+process.pid+'.tmp';
    try{await fsp.writeFile(tmp,JSON.stringify({at:now,...clean}));await fsp.rename(tmp,file);}
    catch{wrote.delete(file);boxes.delete(folder);try{await fsp.unlink(tmp);}catch{}}}   // 没写成：下次照写，文件夹也重新核
  return {ask:await readLater(path.join(d,'preview-ask.json'))};}
module.exports={exchange,box,read,KEEP};
