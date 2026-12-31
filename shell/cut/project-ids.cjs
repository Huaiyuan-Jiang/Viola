// 小薇工程文件（.viola）几处共用的约定：名字、放在哪、两个编号、导出和收回来的记录。格式说明见 工程文件格式.md。
// 打包（project-pack.cjs）、打开（../open-project.cjs）、收回来（project-take.cjs）都从这里取，不各写一份。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const M=require('./model.js');
const FORMAT='viola-project',VERSION=1,MIN_READER=1,EXT='.viola';
const MANIFEST='工程.json',README='先看这里.txt',TIMELINES='时间线',MEDIA='素材/工程';
const OUT='导出/工程文件';            // 成品放这里；正在做的放它下面的 _在做_<随机>
const SENT='.creator/工程文件';       // 每导出、收回一次记一份 <编号>.json
const CAME='.creator/来自工程文件.json';   // 这个项目是打开别人的工程文件来的
const MAX_DOC=64<<20,MAX_CLIPS=20000;
const UUID=/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i,EPISODE=/^[a-z0-9_-]{8,80}$/i,SHA=/^[0-9a-f]{64}$/;
const newId=()=>crypto.randomUUID();

// 一份时间线的内容指纹：只看剪成什么样，不看改了几版、谁改的、什么时候改的。两份一样，就是导出以后没人动过
function contentKey(doc){const {revision,updated_at,updated_by,changes,last_edit,episode_id,about,source,saved_presets,card_defaults,media,...rest}=M.normalize(M.clone(doc)).doc;
  return crypto.createHash('sha256').update(JSON.stringify(rest)).digest('hex');}

// 包里的素材叫什么：序号加内容指纹，原来的名字一个字不带
const mediaName=(n,sha,ext)=>`${MEDIA}/${String(n).padStart(3,'0')}_${sha.slice(0,12)}.${String(ext).toLowerCase().replace(/^\./,'')}`;

const at=(folder,rel)=>path.join(folder,...rel.split('/'));
function read(file){try{const st=fs.lstatSync(file);if(!st.isFile()||st.size>MAX_DOC)return null;const x=JSON.parse(fs.readFileSync(file,'utf8').replace(/^﻿/,''));return x&&typeof x==='object'&&!Array.isArray(x)?x:null;}catch{return null;}}
function write(file,data){fs.mkdirSync(path.dirname(file),{recursive:true});const tmp=file+'.'+process.pid+'.'+crypto.randomBytes(3).toString('hex')+'.tmp';
  try{fs.writeFileSync(tmp,JSON.stringify(data));fs.renameSync(tmp,file);}catch(e){try{fs.rmSync(tmp,{force:true});}catch{}throw e;}}

// 导出（way:'out'）、收回（way:'in'）的记录：
// {kind:'creator.project-trip', way, episode, export, base, at 毫秒, timeline '时间线/第1集.json', content 当时那份时间线的 contentKey,
//  media:[{file 包里的名字, sha256, size, rel 项目里原来是哪份, at 从它的第几秒起, long 有多长, whole 是不是整条, sound 带没带声音, picture 带没带画面}]}
// 记录只留在自己电脑上，不进工程文件
function record(folder,trip){if(!UUID.test(String(trip&&trip.export)))throw Error('这次导出没有编号。');write(at(folder,SENT+'/'+trip.export+'.json'),{kind:'creator.project-trip',...trip});}
function trips(folder){let names=[];try{names=fs.readdirSync(at(folder,SENT)).filter(n=>/^[0-9a-f-]{36}\.json$/i.test(n)).slice(-5000);}catch{return [];}
  return names.map(n=>read(at(folder,SENT+'/'+n))).filter(x=>x&&x.kind==='creator.project-trip'&&UUID.test(x.export)&&EPISODE.test(x.episode)).sort((a,b)=>(a.at||0)-(b.at||0));}
// 这一集的编号：时间线里写着就用它，没写的看以前导出过没有，都没有就新起一个
function episodeOf(folder,timeline,doc){if(doc&&EPISODE.test(String(doc.episode_id||'')))return doc.episode_id;const last=trips(folder).filter(x=>x.timeline===timeline).pop();return last?last.episode:newId();}

// 这个项目是从哪份工程文件来的：{kind:'creator.project-from', episode, export, name, timeline, at,
//  media:[{file, sha256, size, origin?}], lost:[{what,count}], original '时间线/备份/…json' 对方发来的原样, fields:[{clip, key, value}] 这一版认不出、收起来的}
function came(folder){const x=read(at(folder,CAME));return x&&x.kind==='creator.project-from'&&UUID.test(String(x.export))?x:null;}
function setCame(folder,x){write(at(folder,CAME),{kind:'creator.project-from',...x});}

module.exports={FORMAT,VERSION,MIN_READER,EXT,MANIFEST,README,TIMELINES,MEDIA,OUT,SENT,CAME,MAX_DOC,MAX_CLIPS,UUID,EPISODE,SHA,newId,contentKey,mediaName,record,trips,episodeOf,came,setCame,readJson:read,writeJson:write};
