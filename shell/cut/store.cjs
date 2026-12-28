// 时间线在磁盘上的那一半（主进程）：找项目里有哪几集、打开、存、看有没有被别人（AI）改过。
// 每一次读写都经 inside.cjs（只在项目文件夹里，按真实路径判断）。项目根目录这一层 inside.list 列不了（它不收空路径），这里单独列，只列不读。
// 一集是什么：项目里 时间线/ 下的时间线文件；或者项目里一份还没存成时间线文件的明文剪映草稿（AI 交的剪辑）。
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('./../inside.cjs');const M=require('./model.js');const J=require('./jianying.cjs');
const DIR='时间线',BACKUP=DIR+'/备份';
const MAX_DOC=64*1024*1024;
const SKIP=new Set(['node_modules','__pycache__','$RECYCLE.BIN','System Volume Information']);
// 看起来是备份的草稿（名字里有这些字）收进「其他草稿」，不和正片混在一起
const BACKUPISH=/备份|修补前|before|bak|_old|旧版|删前|删除前/i;
const sha=b=>crypto.createHash('sha1').update(b).digest('hex');
const stamp=st=>st?st.size+':'+Math.round(st.mtimeMs):'';
function base(folder){try{return fs.realpathSync.native(folder);}catch{return null;}}
function listRoot(folder){const b=base(folder);if(!b)return [];try{return fs.readdirSync(b,{withFileTypes:true}).map(d=>({name:d.name,dir:d.isDirectory(),file:d.isFile()}));}catch{return [];}}
const ls=(folder,rel)=>rel?inside.list(folder,rel):listRoot(folder);
// 名字自然排序：第2集排在第10集前面
const natural=(a,b)=>a.localeCompare(b,'zh-CN',{numeric:true,sensitivity:'base'});
// 走一遍项目找草稿和时间线文件：最多 6 层、4000 个文件夹，点开头的和常见的大缓存文件夹不进
function scan(folder,o){
  const maxDepth=(o&&o.depth)||6,maxDirs=(o&&o.dirs)||4000;const drafts=[],files=[];let dirs=0;const queue=[['',0]];
  while(queue.length&&dirs<maxDirs){const [rel,depth]=queue.shift();dirs++;const items=ls(folder,rel);
    const names=new Set(items.filter(i=>i.file).map(i=>i.name));
    if(names.has('draft_content.json')&&(names.has('draft_meta_info.json')||/(^|\/)Timelines\/[^/]+$/.test(rel)))drafts.push(rel);
    if(rel===DIR)for(const i of items)if(i.file&&/\.json$/i.test(i.name))files.push(DIR+'/'+i.name);
    if(depth>=maxDepth)continue;
    for(const i of items)if(i.dir&&!i.name.startsWith('.')&&!SKIP.has(i.name)&&!(rel===DIR&&i.name==='备份')&&!(process.platform==='darwin'&&!rel&&i.name==='原片备份'))queue.push([rel?rel+'/'+i.name:i.name,depth+1]);}
  return {drafts,files,truncated:queue.length>0};
}
// 一份 JSON 是不是时间线：格式标记对、有轨道数组。{}、半份、别的 JSON 都不算（不会被当成一份空时间线）
function isTimeline(raw){return !!raw&&typeof raw==='object'&&!Array.isArray(raw)&&raw.format===M.FORMAT&&Array.isArray(raw.tracks);}
function readJson(folder,rel){const r=inside.readCapped(folder,rel,MAX_DOC);if(!r)return null;if(r.big)throw Error('文件太大，读不了：'+rel);return JSON.parse(r.text.replace(/^﻿/,''));}
function fileState(folder,rel){const s=inside.stat(folder,rel);return s&&s.st.isFile()?s:null;}
function hashOf(folder,rel){const r=inside.readCapped(folder,rel,MAX_DOC);return r&&r.text!=null?sha(r.text):'';}
// 草稿的名字：草稿文件夹名；多时间线草稿（Timelines/<编号>）用上一层的名字加时间线自己的名字
function draftName(folder,rel){const p=rel.split('/');
  if(p.length>=2&&p[p.length-2]==='Timelines'){const top=p.slice(0,-2).join('/');let label='';
    try{const pj=readJson(folder,top+'/Timelines/project.json');const t=(pj&&Array.isArray(pj.timelines)?pj.timelines:[]).find(x=>x&&x.id===p[p.length-1]);label=t&&typeof t.name==='string'?t.name:'';}catch{}
    return (p[p.length-3]||'草稿')+(label?' · '+label:'');}
  return p[p.length-1]||'草稿';}
// 有哪几集。时间线文件在前（用户和 AI 一起改的那份），没存成文件的草稿在后；同一份草稿内容（明文备份、多时间线的根那份）只列一次。
const summaries=new Map();
function episodeInfo(folder,rel){
  const hit=fileState(folder,rel);
  if(!hit)return null;
  const {dev,ino,size,mtimeMs,ctimeMs}=hit.st,key=folder+'\0'+rel;
  const version=[dev,ino,size,mtimeMs,ctimeMs].join(':');
  const cached=summaries.get(key);
  if(cached?.version===version)return cached.info;
  const d=readJson(folder,rel);
  if(!d||d.format!==M.FORMAT)return null;
  const n=M.normalize(d).doc;
  const info={id:rel,kind:'file',file:rel,episode_id:n.episode_id||'',name:n.name||path.basename(rel,'.json'),draft:n.source?n.source.draft:null,
    duration:M.duration(n),canvas:n.canvas,updated_at:n.updated_at,updated_by:n.updated_by};
  if(summaries.size>=1000)summaries.delete(summaries.keys().next().value);
  summaries.set(key,{version,info});return info;
}
function episodes(folder){
  const {drafts,files,truncated}=scan(folder);const out=[],linked=new Set();
  for(const rel of files.sort(natural)){
    let info;try{info=episodeInfo(folder,rel);}catch{continue;}
    if(!info)continue;
    if(info.draft)linked.add(info.draft);
    out.push(structuredClone(info));
  }
  // 已经被时间线文件接走的草稿：它的内容指纹先记下，内容相同的备份也不再单列
  const seen=new Set([...linked].map(rel=>hashSafe(folder,rel)).filter(Boolean));
  for(const dir of drafts.sort((a,b)=>a.length-b.length||natural(a,b))){const rel=dir?dir+'/draft_content.json':'draft_content.json';
    if(linked.has(rel))continue;const h=hashSafe(folder,rel);if(!h||seen.has(h))continue;seen.add(h);
    out.push({id:rel,kind:'draft',file:null,name:draftName(folder,dir),draft:rel,backup:BACKUPISH.test(dir)});}
  return {items:out,truncated};
}
// 内容指纹按「文件夹|路径|大小:修改时间」记住，文件没变就不再整份读一遍
const hashes=new Map();
function hashSafe(folder,rel){try{const st=fileState(folder,rel);if(!st)return '';const k=folder+'|'+rel+'|'+stamp(st.st);if(hashes.has(k))return hashes.get(k);const h=hashOf(folder,rel);if(hashes.size>500)hashes.clear();hashes.set(k,h);return h;}catch{return '';}}
// 项目里的绝对路径换成相对路径（大小写按磁盘上的真实写法）；不在项目里回 null
function relOf(folder){const b=base(folder);return abs=>{if(!b)return null;let real;try{real=fs.realpathSync.native(abs);}catch{return null;}
  const r=path.relative(b,real);if(!r||r.startsWith('..')||path.isAbsolute(r))return null;const rel=r.split(path.sep).join('/');return inside.parts(rel)?rel:null;};}
function importDraft(folder,draftRel,name){
  const st=fileState(folder,draftRel);if(!st)throw Error('这份剪映草稿不在了。');
  const r=inside.readCapped(folder,draftRel,MAX_DOC);if(!r||r.big)throw Error('草稿太大，读不了。');
  let draft;try{draft=JSON.parse(r.text.replace(/^﻿/,''));}catch{throw Error('这份剪映草稿读不出来（剪映打开过的草稿会改成加密格式，要用明文备份）。');}
  const conv=J.convert(draft,path.dirname(st.abs),relOf(folder),name||draftName(folder,path.posix.dirname(draftRel)));
  conv.doc.source={kind:'jianying',draft:draftRel,fingerprint:sha(r.text),imported_at:new Date().toISOString()};
  return {doc:conv.doc,outside:conv.outside,skipped:conv.skipped,fingerprint:sha(r.text),stamp:stamp(st.st)};
}
// 打开一集：时间线文件就读文件（顺带看它的来源草稿后来有没有被 AI 换过）；草稿就当场读成时间线，先不写盘（第一次改才存）
function open(folder,id,writeTimeline){
  if(typeof id!=='string'||!id)throw Error('没说打开哪一集。');
  if(id.startsWith(DIR+'/')){const st=fileState(folder,id);if(!st)throw Error('这一集的时间线文件不在了。');
    const r=inside.readCapped(folder,id,MAX_DOC);if(!r||r.big)throw Error('时间线文件太大，读不了。');
    let raw;try{raw=JSON.parse(r.text.replace(/^﻿/,''));}catch{throw Error('时间线文件写坏了，读不出来（'+id+'）。');}
    if(!isTimeline(raw))throw Error('这个文件不是能读的时间线（少了格式标记或轨道），没有打开（'+id+'）。');
    const n=M.normalize(raw);const doc=n.doc;let draft=null;
    // 只有编辑页打开旧集时才补编号。沿用保存锁和原文指纹，不能用整理后的文档改写旧文件。
    if(writeTimeline&&!doc.episode_id&&!id.startsWith(BACKUP+'/')&&!Object.hasOwn(raw,'episode_id')){
      const uid=crypto.randomUUID(),text=r.text.replace('{','{"episode_id":"'+uid+'",');
      return Promise.resolve().then(()=>writeTimeline(folder,{file:id,text,base:sha(r.text)})).catch(()=>null).then(()=>{
        const fresh=open(folder,id);
        // 只读旧项目仍可编辑，写不进编号时副本独立保留，不靠同名认领。
        if(!fresh.doc.episode_id)fresh.doc.episode_id=uid;
        return fresh;
      });
    }
    if(doc.source){const ds=fileState(folder,doc.source.draft);draft={rel:doc.source.draft,exists:!!ds,stamp:ds?stamp(ds.st):'',changed:false};
      if(ds){const h=hashSafe(folder,doc.source.draft);draft.fingerprint=h;draft.changed=!!h&&h!==doc.source.fingerprint;}}
    return {id,file:id,doc,hash:sha(r.text),stamp:stamp(st.st),draft,dropped:n.dropped.length,problems:n.dropped.filter(s=>/认不出|不对|不是 2、3、5/.test(s)).slice(0,10)};}
  const imp=importDraft(folder,id);
  return {id,file:null,doc:imp.doc,hash:'',stamp:'',draft:{rel:id,exists:true,stamp:imp.stamp,fingerprint:imp.fingerprint,changed:false},outside:imp.outside,skipped:imp.skipped};
}
function safeName(s){const t=String(s||'时间线').replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').replace(/^[.\s]+/,'');return [...t].slice(0,60).join('')||'时间线';}   // 按字切：表情符号这类占两个码元的字不切成两半
function freeName(folder,dir,name){let rel=dir+'/'+safeName(name)+'.json';for(let i=2;fileState(folder,rel);i++)rel=dir+'/'+safeName(name)+'_'+i+'.json';return rel;}
// 存：base 是页面上一次读到或存下的文件指纹。磁盘上的既不是那一份、也不是这里上一次替页面写下的那一份（说明中间 AI 改过），不盖，回 conflict 和磁盘上那份让页面问用户。
// 页面改一步就发一次，不等上一次回来（换项目、关软件前发出去的都排在这里按顺序存完）；所以「磁盘上正是我上次写的」也算没人动过。
// key 是页面那一集的记号：一集还没有时间线文件时，第一次存新建文件，紧跟着的几次存（那时页面还不知道文件名）存进同一个文件，不会一下建出好几个。
const written=new Map(),created=new Map(),mine=new Set(),tried=new Map();
// tried：这个页面这一集「写过的内容指纹」，不管请求回没回来。请求超时报错了、后台事后才写成功，磁盘上就是自己写的那份，重存时不能当成别人改的。
const triedHas=(k,h)=>!!h&&!!tried.get(k)&&tried.get(k).has(h);
function tryMark(k,h){let set=tried.get(k);if(!set)tried.set(k,set=new Set());set.add(h);if(set.size>50)set.delete(set.values().next().value);if(tried.size>2000)tried.clear();}
// 苹果上外接盘一拔，整个 /Volumes/那块盘 就没了（Windows 是盘符没了，照旧）：下面几层各报各的，页面上成了「暂时不清楚原因」，先在这里说清
const AWAY='现在找不到这个项目的文件夹，如果它在外接盘上，请把盘接回来';
function save(folder,o,writeTimeline){
  if(process.platform==='darwin'&&!fs.existsSync(folder))throw Error(AWAY);
  o=o&&typeof o==='object'?o:{};const n=M.normalize(o.doc).doc;
  let rel=typeof o.file==='string'&&o.file?o.file:null;const key=typeof o.key==='string'&&o.key?folder+'|'+o.key:null;
  if(!rel&&key&&created.has(key))rel=created.get(key);
  if(rel&&(!rel.startsWith(DIR+'/')||rel.startsWith(BACKUP+'/')||!/\.json$/i.test(rel)))throw Error('时间线只存在项目的「时间线」文件夹里。');
  // 「磁盘上正是我上次写的」只认同一个页面同一集（key）写的那一份；别的页面拿着同一个旧指纹来存，照样算冲突
  let backed=null,base=null;
  // 有成员在剪这一集：不写（页面上本来就改不了，这里防漏）
  if(rel&&liveStem(rel)){const c=cuttingNow(folder,rel);if(c.length)return {locked:true,cutting:c,file:rel};}
  if(rel){const st=fileState(folder,rel);if(st){const r=inside.readCapped(folder,rel,MAX_DOC),h=r?.text!=null?sha(r.text):'';base=h;
      let prior;try{prior=JSON.parse(r.text.replace(/^﻿/,''));}catch{}
      if(prior?.episode_id&&n.episode_id&&prior.episode_id!==n.episode_id)throw Error('这个文件名已经是另一集了，请另存一份。');
      if(!n.episode_id&&prior?.episode_id)n.episode_id=prior.episode_id;
      if(o.base!==h&&written.get(folder+'|'+rel+'|'+(key||''))!==h&&!triedHas(folder+'|'+rel+'|'+(key||''),h)){let disk=null;try{disk=M.normalize(readJson(folder,rel)).doc;}catch{}return {conflict:true,hash:h,stamp:stamp(st.st),disk,file:rel};}
      // 「留我的」：盖之前先把磁盘上那一份原样（不整理、写坏了也照存）拷进 时间线/备份/
      if(o.backupDisk&&o.base===h){const r=inside.readCapped(folder,rel,MAX_DOC);if(r&&r.text!=null){const t=new Date(),p=v=>String(v).padStart(2,'0');
        backed=freeName(folder,BACKUP,path.posix.basename(rel,'.json')+'_被我盖掉的_'+t.getFullYear()+p(t.getMonth()+1)+p(t.getDate())+'_'+p(t.getHours())+p(t.getMinutes())+p(t.getSeconds()));inside.write(folder,backed,r.text);}}}}
  else rel=freeName(folder,DIR,n.name);
  if(!n.episode_id)n.episode_id=crypto.randomUUID();
  const text=JSON.stringify(n,null,1);
  const tk=folder+'|'+rel+'|'+(key||'');tryMark(tk,sha(text));
  if(!o.file&&key)created.set(key,rel);   // 请求超时了、事后才写成功：重存要进同一个文件，不另建一个
  const saved=()=>{
    if(!o.file&&key)created.set(key,rel);
    const h=sha(text);written.set(folder+'|'+rel+'|'+(key||''),h);
    if(written.size>2000)written.clear();if(created.size>2000)created.clear();
    const st=fileState(folder,rel);return {file:rel,episode_id:n.episode_id,hash:h,stamp:stamp(st&&st.st),revision:n.revision,backup:backed};
  };
  if(writeTimeline){const send=base0=>writeTimeline(folder,{file:rel,text,base:base0,backup:backed}).then(result=>{
    if(result?.conflict){
      // 写的那一刻磁盘上变了：是自己上一次超时的那份事后落盘的（内容指纹是自己写过的），就按新指纹再写一次，不算冲突
      const now=fileState(folder,rel),nh=now?hashOf(folder,rel):'';
      if(!backed&&!retried&&triedHas(tk,nh)&&nh!==base0){retried=true;return send(nh);}
      let disk=null;try{disk=M.normalize(readJson(folder,rel)).doc;}catch{}
      const st=fileState(folder,rel);
      return {conflict:true,hash:st?hashOf(folder,rel):'',stamp:stamp(st&&st.st),disk,file:rel};
    }
    if(result?.message)throw Error(result.message);
    if(!result?.saved)throw saveWhy(folder,rel,{code:result?.code||'EIO'});
    return saved();
  });let retried=false;return send(base);}
  try{inside.write(folder,rel,text);}catch(e){throw saveWhy(folder,rel,e);}
  return saved();
}
// 存不上时的原因（页面拼成「没存上：原因。改动先记在软件里……」）：系统给的英文原话带着本机的完整路径，换成白话，路径只说项目里的。
// Windows 上只读和被别的程序占着都报 EPERM，看文件的只读属性分开。软件自己的白话错误（没有 code，比如不在项目里）原样
const WHY={ro:'「【文件】」被设成只读或所在位置不让改，请取消只读或把项目移到别的文件夹',busy:'「【文件】」正被其他软件占用（如网盘同步、杀毒软件），请先关掉相关软件',
  full:'项目所在的硬盘满了，请先腾出一些空间',other:'暂时不清楚具体原因，如果一直存不上，请把项目复制到别的位置再打开'};
function saveWhy(folder,rel,e){const c=e&&e.code;if(!c)return e;let k='other';
  if(c==='ENOSPC')k='full';else if(c==='EBUSY')k='busy';else if(c==='EACCES'||c==='EROFS')k='ro';
  else if(c==='EPERM'){const st=fileState(folder,rel);k=st&&!(st.st.mode&0o200)?'ro':'busy';}
  return Object.assign(Error(WHY[k].split('【文件】').join(rel)),{code:c,why:k});}
// 另存一份备份（时间线/备份/名字_时间.json），冲突时没被选中的那一份放这里，不丢
function backup(folder,doc,why,same){const n=M.normalize(doc).doc;const t=new Date();const p=v=>String(v).padStart(2,'0');
  const tag=t.getFullYear()+p(t.getMonth()+1)+p(t.getDate())+'_'+p(t.getHours())+p(t.getMinutes())+p(t.getSeconds());
  const rel=typeof same==='string'&&mine.has(folder+'|'+same)?same:freeName(folder,BACKUP,n.name+'_'+(why||'备份')+'_'+tag);inside.write(folder,rel,JSON.stringify(n,null,1));mine.add(folder+'|'+rel);return {file:rel};}
function dropBackup(folder,rel){if(typeof rel!=='string'||!mine.has(folder+'|'+rel))return false;mine.delete(folder+'|'+rel);return inside.remove(folder,rel);}
// 看一眼：时间线文件和来源草稿有没有变。先比大小和修改时间，变了才读内容比指纹
function peek(folder,o){o=o&&typeof o==='object'?o:{};const out={file:null,draft:null};
  if(typeof o.file==='string'&&o.file){const st=fileState(folder,o.file);
    if(!st)out.file={gone:true};
    else if(o.force||stamp(st.st)!==o.stamp){const r=inside.readCapped(folder,o.file,MAX_DOC);const h=r&&r.text!=null?sha(r.text):'';
      if(h&&h!==o.hash){let doc=null;try{const raw=JSON.parse(r.text.replace(/^﻿/,''));if(isTimeline(raw))doc=M.normalize(raw).doc;}catch{}out.file={changed:true,hash:h,stamp:stamp(st.st),doc,broken:!doc};}
      else out.file={changed:false,hash:h,stamp:stamp(st.st)};}}
  if(typeof o.draft==='string'&&o.draft){const st=fileState(folder,o.draft);
    if(!st)out.draft={gone:true};
    else if(o.force||stamp(st.st)!==o.draftStamp){let h='';try{h=o.force?hashOf(folder,o.draft):hashSafe(folder,o.draft);}catch{}out.draft={stamp:stamp(st.st),fingerprint:h,changed:!!h&&h!==o.draftFingerprint};}}
  return out;
}

// ---- 实时剪辑（live.js）：读 .creator/cut/<集名>.live.jsonl 和 <集名>.busy.json，算谁还在剪；有人在剪时存盘拒绝 ----
// .creator 是点开头的文件夹，inside.cjs 不收，这里自己拼路径：集名只取时间线文件名（不带斜杠、不以点开头），真实路径还得在项目里
const L=require('./live.js');
const LIVE_MAX=256*1024;
function liveStem(rel){if(typeof rel!=='string'||!rel.startsWith(DIR+'/')||rel.startsWith(BACKUP+'/')||!/\.json$/i.test(rel))return null;const s=path.posix.basename(rel).replace(/\.json$/i,'');
  return s&&!s.startsWith('.')&&!/[\/:*?"<>|\u0000-\u001f]/.test(s)&&rel===DIR+'/'+s+path.posix.extname(rel)?s:null;}
function liveFile(folder,rel,ext){const b=base(folder),s=liveStem(rel);if(!b||!s)return null;const abs=path.join(b,'.creator','cut',s+ext);
  try{const real=fs.realpathSync.native(abs);return inside.within(b,real)?real:null;}catch{return null;}}
function readBusy(folder,rel){const f=liveFile(folder,rel,'.busy.json');if(!f)return null;try{const st=fs.statSync(f);if(!st.isFile()||st.size>1024*1024)return null;return JSON.parse(fs.readFileSync(f,'utf8').replace(/^\uFEFF/,''));}catch{return null;}}
// 页面最近一次交来的各位成员手上的活（核心状态里的 job），存盘时拿它和 busy.json 再算一遍
const jobsSeen=new Map();
function cleanJobs(j){if(!j||typeof j!=='object'||Array.isArray(j))return null;const out={};for(const [k,v] of Object.entries(j).slice(0,64))out[String(k).slice(0,80)]=v==null?null:typeof v==='number'||typeof v==='string'?v:null;return out;}
function cuttingNow(folder,rel,jobs){const known=jobs!==undefined?jobs:(jobsSeen.has(folder)?jobsSeen.get(folder):null);return L.cutting(readBusy(folder,rel),known,Date.now()/1000);}
// 读现场记录：offset 是上一次读到的字节位置。第一次（offset 不是数）只读最后一截，标 first（页面不放动画）；文件变短了（挪进 .live.1.jsonl）从头读
function live(folder,o){o=o&&typeof o==='object'?o:{};const rel=typeof o.file==='string'?o.file:'';
  if('jobs' in o){const j=cleanJobs(o.jobs);jobsSeen.set(folder,j);if(jobsSeen.size>50)jobsSeen.delete(jobsSeen.keys().next().value);}
  const out={offset:0,events:[],first:false,reset:false,cutting:liveStem(rel)?cuttingNow(folder,rel):[]};
  const f=liveFile(folder,rel,'.live.jsonl');if(!f)return out;let st;try{st=fs.statSync(f);}catch{return out;}if(!st.isFile())return out;
  let from=typeof o.offset==='number'&&o.offset>=0?o.offset:null;
  if(from===null){out.first=true;from=Math.max(0,st.size-64*1024);}else if(from>st.size){out.reset=true;from=0;}
  const len=Math.min(LIVE_MAX,st.size-from);if(len<=0){out.offset=from;return out;}
  const buf=Buffer.alloc(len);const fd=fs.openSync(f,'r');try{fs.readSync(fd,buf,0,len,from);}finally{fs.closeSync(fd);}
  let end=buf.lastIndexOf(10);if(end<0){out.offset=from;return out;}   // 最后一行还没写完：下次再读
  let text=buf.subarray(0,end+1).toString('utf8');if(out.first&&from>0)text=text.slice(text.indexOf('\n')+1);   // 从中间读起的第一行不完整
  out.events=L.parse(text);out.offset=from+end+1;return out;}
// 成员抽出来的图（look.evidence）：常在 .creator/ 下面，inside.cjs 不收点开头的路径，这里自己按真实路径核在项目里
const IMG={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'};
function image(folder,rel){const b=base(folder);if(!b||typeof rel!=='string'||!rel||rel.length>400||rel.includes('\0')||path.isAbsolute(rel))return null;const type=IMG[path.extname(rel).toLowerCase()];if(!type)return null;
  let real;try{real=fs.realpathSync.native(path.join(b,...rel.split('/')));}catch{return null;}if(!inside.within(b,real))return null;
  let st;try{st=fs.statSync(real);}catch{return null;}if(!st.isFile()||st.size>4*1024*1024)return null;return {url:'data:'+type+';base64,'+fs.readFileSync(real).toString('base64')};}
module.exports={image,live,liveStem,cuttingNow,isTimeline,dropBackup,DIR,BACKUP,scan,episodes,open,save,backup,peek,importDraft,relOf,natural,safeName,BACKUPISH};
