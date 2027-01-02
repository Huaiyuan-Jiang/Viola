// 要遮的那几件，现在这一份成片软件查过没有。检查.json 说的得正是现在这一份才算；重新运行过、记录没跟着搬过来的，用到以前软件自己补查一遍，不用谁去点。
// 插件 masked.py 的 _checked、_pending 是同一套。自己写的脚本、导出、导工程都从这里问。
'use strict';
const fs=require('node:fs'),path=require('node:path');
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x);
const WAIT=5*60000;   // 一件最多等多久；到了先停下，检查接着跑不了的下次再来
const AGAIN=60000;   // 没查成的只记这么久：同一次操作里不一遍遍地试，下一次照样重查
// 软件对现在这一份（指纹 sha）的检查：'' 过了，'poor' 没过，'unchecked' 没有结果（没查过、说的是以前那一份、读不出来、没写明过没过）
function checked(folder,dir,sha){
  for(const at of ['','.creator/scratch/']){
    let raw;try{raw=fs.readFileSync(path.join(folder,...(at+'后期/'+dir+'/检查.json').split('/')),'utf8');}catch(e){if(e.code==='ENOENT')continue;return 'unchecked';}
    try{const x=JSON.parse(raw.replace(/^\uFEFF/,''));return !obj(x)||!sha||x.output_sha256!==sha?'unchecked':x.passed===true?'':x.passed===false?'poor':'unchecked';}catch{return 'unchecked';}
  }
  return 'unchecked';
}
const tried=new Map();let run=null,line=Promise.resolve();   // tried：这一份正在补查，或者什么时候补查完的
const start=(folder,dir)=>{const P=require('../post.cjs');return P.runChecker({root:path.join(__dirname,'..','..'),cmd:[process.env.CREATOR_PYTHON||'python','-X','utf8','-B','-m','plugins.post.checker'],kill:P.killTree,timeoutMs:WAIT},folder,dir);};
// 把这个项目里用户还没点过头、成片还没有结果的遮挡都补查一遍。回这次补查了几件。again：用户点了导出这一类，刚刚没查成的也重新查
async function renew(folder,{again=false}={}){
  const U=require('./post-undone.cjs'),post=require('./post.cjs');if(!U.worked(folder))return 0;
  const decs=post.decisions(folder);let n=0;
  for(const s of U.specs(folder)){
    if(s.raw.auto===true||!U.hides(s.raw))continue;
    const hit=post.fileAt(folder,'后期/'+s.dir+'/成片.mp4');if(!hit)continue;
    const sha=await post.hash(folder,hit),d=decs[s.raw.id]||decs[s.dir];if(!sha||d&&String(d.output_sha256).toLowerCase()===sha||checked(folder,s.dir,sha)!=='unchecked')continue;
    const key=[folder,s.dir,sha].join('|');
    const was=tried.get(key);
    if(!was||was.end&&(again||Date.now()-was.end>=module.exports.AGAIN)){const now={end:0};now.job=line.then(()=>(run||start)(folder,s.dir)).catch(()=>{}).then(()=>{now.end=Date.now();});line=now.job;tried.set(key,now);n++;}
    await tried.get(key).job;
  }
  return n;
}
module.exports={AGAIN,checked,renew,_run:f=>{run=f;tried.clear();}};
