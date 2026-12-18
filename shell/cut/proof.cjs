// 成片卡上的「审片记录」：读插件 cut 写在出片草稿区的 proof.json（plugins/cut/proof.py，<项目>/.creator/scratch/cut/<编号>/proof.json），
// 按成片的相对路径找最新那一份，只认项目里面的（按真实路径判断，链接到项目外的不读）。只读，不改任何文件。
// 回给页面的只有这几样，字都截短：state、length、findings（软件自己量出来的毛病）、review（审片员的结论：verdict、must、suggest、confirm）。
// review 的样子和交片自查那边约定；没有 review 时页面只列 findings。
'use strict';
const fs=require('node:fs'),path=require('node:path');const inside=require('../inside.cjs');
const MAX=1024*1024,LIST=40,SAY=300;
const num=v=>typeof v==='number'&&Number.isFinite(v)&&v>=0?Math.round(v*10)/10:null;
const say=v=>typeof v==='string'?v.replace(/\s+/g,' ').trim().slice(0,SAY):'';
function item(x,kind){if(!x||typeof x!=='object')return null;const s=say(x.say);if(!s)return null;const at=num(x.at),to=num(x.to);
  return {kind:typeof (x.kind||kind)==='string'?String(x.kind||kind).slice(0,20):'',at,to:at!=null&&to!=null&&to>=at?to:null,say:s,must:x.must===true};}
const items=(a,kind)=>(Array.isArray(a)?a:[]).slice(0,LIST).map(x=>item(x,kind)).filter(Boolean);
function clean(d){const r=d.review&&typeof d.review==='object'?d.review:null;
  return {state:d.state==='listening'?'listening':'done',length:num(d.length),findings:items(d.findings),
    review:r?{verdict:['pass','fix','unsure'].includes(r.verdict)?r.verdict:null,by:typeof r.by==='string'?r.by.slice(0,40):'',must:items(r.must,'must'),suggest:items(r.suggest,'suggest'),confirm:items(r.confirm,'confirm')}:null};}
// film：成片在项目里的相对路径（比如 导出/第一集.mp4）。.creator 是点开头的文件夹，inside.parts 不认，这里自己按真实路径守：
// 草稿区那一层和每份 proof.json 的真实路径都要在项目里面（链接到项目外的不读）
function read(folder,film){
  if(typeof film!=='string'||!film||film.length>400||!inside.parts(film))return null;
  let base,dir;try{base=fs.realpathSync.native(folder);dir=fs.realpathSync.native(path.join(base,'.creator','scratch','cut'));}catch{return null;}
  if(!inside.within(base,dir))return null;
  let names;try{names=fs.readdirSync(dir,{withFileTypes:true}).filter(d=>d.isDirectory()&&d.name.length<=120).map(d=>d.name);}catch{return null;}
  let best=null;
  for(const n of names.slice(-500)){let real,st;try{real=fs.realpathSync.native(path.join(dir,n,'proof.json'));st=fs.statSync(real);}catch{continue;}
    if(!inside.within(base,real)||!st.isFile()||st.size>MAX||(best&&st.mtimeMs<=best.at))continue;
    let d;try{d=JSON.parse(fs.readFileSync(real,'utf8'));}catch{continue;}
    if(d&&typeof d==='object'&&d.film===film)best={at:st.mtimeMs,d};}
  return best?clean(best.d):null;}
module.exports={read,clean};
