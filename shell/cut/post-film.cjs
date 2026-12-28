// 每出一条成片，记下它从头到尾用了哪份素材的哪几秒：项目里 .creator/成片来历/<成片的指纹>.json。跟着项目走，搬家、关掉再开都在。
// 用处只有一个：以后把这条片子发出去（飞书、网盘、平台……）时，认得出里面有没有要遮、可是没遮好的几秒（plugins/cut/unmade.py）。遮挡是出片以后才想起来要做的，也认得出。
// 也记着是哪一集：同一集以后再出一条，说得出以前出的哪几份里没遮好（plugins/cut/earlier.py）。
// 只记看得见的画面：被上面的画面整个盖住的几秒不记。指纹是大小加均匀取的五段各 1 MB，不把整条片子再读一遍。记不成不影响导出。
'use strict';
const fs=require('node:fs');const path=require('node:path');const post=require('./post.cjs');
const AT=['.creator','成片来历'],KEEP=1000;
const r6=x=>Math.round(x*1e6)/1e6;
// 用户的素材记大小就够；软件做出来的（后期的成片、切的片段）会重做、重切，项目里做过后期的多记一个指纹，分得出放着的是哪一份
function pieces(folder,doc,opts){const L=require('./post-loose.cjs'),from=Number.isFinite(opts.from)?opts.from:0,worked=require('./post-undone.cjs').worked(folder),known=new Map(),of=rel=>{if(!known.has(rel)){const h=post.fileAt(folder,rel);known.set(rel,{size:h?h.st.size:0,...(h&&worked&&!rel.startsWith('素材/')?{quick:L.quick(h)}:{})});}return known.get(rel);};
  return L.shots(doc,opts).map(p=>({file:p.file,...of(p.file),from:r6(p.from),at:r6(p.at-from),long:r6(p.long),speed:r6(p.speed),...(p.reverse?{reverse:true}:{})}));}
// files：这一次出的几条（项目里的相对路径），画面都一样
function keep(folder,doc,opts,files){try{
  if(opts.sound==='wav'||opts.sound==='mp3')return;const list=pieces(folder,doc,opts),dir=path.join(folder,...AT);
  for(const part of [path.join(folder,AT[0]),dir]){try{fs.mkdirSync(part);}catch{}if(!fs.lstatSync(part).isDirectory())return;}   // 指到项目外面去的链接，不往里写
  for(const rel of files){const h=post.fileAt(folder,rel);if(!h)continue;const quick=require('./post-loose.cjs').quick(h);if(!quick)continue;
    const f=path.join(dir,quick.slice(0,16)+'.json'),tmp=f+'.'+process.pid+'.tmp';fs.writeFileSync(tmp,JSON.stringify({kind:'creator.film',version:1,file:rel,size:h.st.size,quick,ep:doc.episode_id||'',name:String(doc.name||''),pieces:list}));fs.renameSync(tmp,f);}
  const old=fs.readdirSync(dir).filter(n=>/^[0-9a-f]{16}\.json$/.test(n));if(old.length>KEEP)for(const {n} of old.map(n=>({n,t:fs.statSync(path.join(dir,n)).mtimeMs})).sort((a,b)=>a.t-b.t).slice(0,old.length-KEEP))fs.unlinkSync(path.join(dir,n));   // 只删自己记的、最早的
}catch{}}
module.exports={keep,pieces};
