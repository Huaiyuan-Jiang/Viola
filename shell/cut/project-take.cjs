// 对方改好发回来的小薇工程文件，收成这一集的新版本（接口和格式见 工程文件格式.md）。
// 认两个编号：episode 是哪一集，base 是从这边哪一次导出改来的。
//   导出以后这边没动过：换成对方那一版，原来那一版原样存进 时间线/备份/。
//   两边都改过，或者说不准有没有动过：对方那一份另放一集，两份都留，不替人挑。
//   认不出、分不清是哪一集：不收，一个字节不写。
// 素材：是这边发出去的那一段，换回自己手里原来那一份，只在当初发出去的那几秒里换；别的放进 素材/工程/，内容一样的不重复放。
// 包里的清单、编号、秒数都是别人写的，一样都不信：指纹自己重新算，秒数和自己当时的记录对，路径自己重新起。
// 先把素材放好，最后一下才写时间线：中途停下、盘满、出错，时间线不动，只删自己放进去的。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('../inside.cjs');const M=require('./model.js');const I=require('./project-ids.cjs');const store=require('./store.cjs');const media=require('./media.cjs');
const F=()=>require('./project-file.cjs'),X=()=>require('./export.cjs'),O=()=>require('../open-project.cjs');
const DOING='_正在收回_',EPS=.002,SPARE=64<<20,r6=x=>Math.round(x*1e6)/1e6;
// 用户看得到的字都在这里
const SAY={
  other:'这份小薇工程文件不是从这个项目导出去的，没有收进来，时间线没有动。想看它，可以点「打开小薇工程」，它会变成一个新项目。',
  unsure:(n,names)=>`这个项目里有 ${n} 集用了同一个编号（${names}），分不清是从哪一集导出去的，没有收进来，时间线没有动。请先把复制出来的那几份移出「时间线」文件夹，再收一次。`,
  busy:who=>`「${who}」正在剪这一集，暂时没有收进来，时间线没有动。等做完再收一次。`,
  space:(need,free)=>`硬盘空间不够，没有收进来，时间线没有动。需要 ${need}，还剩 ${free}，请腾出一些空间再收一次。`,
  full:'项目所在的硬盘满了，没有收进来，时间线没有动。请腾出一些空间再收一次。',
  locked:'时间线文件正被别的程序占用，没有收进来，时间线没有动。请先关掉那个程序，或过一会儿再收一次。',
  io:'读写文件时出错了，没有收进来，时间线没有动。请再收一次。',
  stopped:'已经停下，时间线没有动。',
  broken:'这份小薇工程文件里的时间线读不出来，没有收进来，时间线没有动。请对方重新导出一次。',
  linked:'项目里的「.creator」或「时间线」文件夹不是普通文件夹，指向了项目外面的位置，没有收进来，时间线没有动。请换成普通文件夹后再试。',
  unread:'这份小薇工程文件里有一份素材读不出来，没有收进来，时间线没有动。请对方重新导出一次。',
  slow:'核对素材等了太久，没有收进来，时间线没有动。可能是电脑太忙，请先关掉几个别的程序，再收一次。',
  unsafe:'这份小薇工程文件里有不安全的内容，没有收进来，时间线没有动。',
  by:'对方',version:'收回对方改好的一版',beside:'收回对方改好的一版，另放一集：导出以后两边都改过',tag:'对方改的',backup:'收回对方那版以前',raw:'对方发来的原样',
};
const fail=(code,text,more)=>Object.assign(Error(text),{code,...more});
const mb=n=>n>=1<<30?(n/(1<<30)).toFixed(1)+' GB':Math.max(1,Math.ceil(n/(1<<20)))+' MB';
const stem=rel=>path.posix.basename(rel).replace(/\.json$/i,'');
const same=(a,b)=>String(a).toLowerCase()===String(b).toLowerCase();
const num=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
const list=v=>(Array.isArray(v)?v:[]).filter(x=>x&&typeof x==='object');
const counts=v=>list(v).filter(x=>typeof x.what==='string'&&x.what).slice(0,50).map(x=>({what:x.what.slice(0,60),count:Math.max(1,Math.floor(num(x.count,1)))}));

// ---- 认是哪一集 ----
function readOne(folder,rel){const r=inside.readCapped(folder,rel,I.MAX_DOC);if(!r||r.text==null)return null;let raw;try{raw=JSON.parse(r.text.replace(/^﻿/,''));}catch{return null;}
  if(!store.isTimeline(raw))return null;const doc=M.normalize(raw).doc;return {file:rel,text:r.text,doc,id:doc.episode_id||'',key:I.contentKey(raw)};}
function episodes(folder){return inside.list(folder,I.TIMELINES).filter(i=>i.file&&/\.json$/i.test(i.name)).map(i=>readOne(folder,I.TIMELINES+'/'+i.name)).filter(Boolean);}

// 回 {match, at 这边是哪一集, base 从哪一次导出改来的, again 已经收过、之后又没动过}
function where(folder,m){
  if(!I.EPISODE.test(String(m.episode))||!I.UUID.test(String(m.export)))return {match:'other',why:SAY.other};
  const trips=I.trips(folder),find=id=>I.UUID.test(String(id))&&trips.find(t=>same(t.export,id))||null;
  const seen=find(m.export),base=seen||find(m.base);   // 自己导出去的那一份原样拿回来、同一份收第二次：就照那一次认
  const ids=new Set([m.episode,...(base?[base.episode]:[])]);   // 对方接着「另放的那一集」改的，集的编号是新起的，从哪一次导出改来的照样对得上
  const all=episodes(folder),mine=all.filter(e=>ids.has(e.id));
  let at=base&&all.find(e=>same(e.file,base.timeline))||null;
  if(at&&at.id&&!ids.has(at.id)&&at.key!==base.content)at=null;   // 这个文件名底下后来换成了别的一集
  if(!at){if(mine.length>1)return {match:'other',unsure:true,why:SAY.unsure(mine.length,mine.map(e=>stem(e.file)).join('、'))};at=mine[0]||null;}
  if(!at&&!base)return {match:'other',why:SAY.other};
  // 对方连着发来两版，两版都是照同一次导出改的：上一版收进来以后这边没再动过，也算没改过
  const last=trips.filter(t=>t.way==='in'&&at&&same(t.timeline,at.file)).pop();
  const still=!!at&&!!base&&(at.key===base.content||!!last&&at.key===last.content&&I.UUID.test(String(last.base))&&same(last.base,base.export));
  return {match:still?'same':'both',at,base,trips,again:still&&!!seen&&!(seen.lost&&seen.lost.length)};}

// 只读清单和时间线，不解素材
async function open(file){const info=await F().inspect(file),m=info.manifest||{},e=info.entries.find(x=>x.name===m.timeline);if(!e)throw fail('BROKEN',SAY.broken);
  // 原文整个交给 checkDoc：先数有多少东西再解析，自己先解析一遍就白数了
  const raw=await F().readEntry(file,e,I.MAX_DOC);let got;try{got=F().checkDoc(raw,list(m.media));}catch(x){if(x&&/^(BROKEN|UNSAFE)$/.test(x.code))throw fail('BROKEN',SAY.broken);throw x;}
  return {info,m,raw,doc:got.doc,lost:counts(got.lost),missing:counts(got.missing)};}
const named=got=>String(got.m.name||got.doc.name||'').slice(0,80);
async function look(folder,file){const got=await open(file),w=where(folder,got.m);
  return {match:w.match,timeline:w.at?w.at.file:null,name:named(got),lost:got.lost,before:counts(got.m.lost),...(got.missing.length?{missing:got.missing}:{}),...(w.again?{again:true}:{}),...(w.why?{why:w.why}:{}),...(w.unsure?{unsure:true}:{})};}

// ---- 素材换回自己手里那一份 ----
function hash(file,signal){return new Promise((ok,no)=>{const h=crypto.createHash('sha256'),s=fs.createReadStream(file,{highWaterMark:1<<20,signal});s.on('data',b=>h.update(b));s.on('error',no);s.on('end',()=>ok(h.digest('hex')));});}
// 我们自己的记录也核一遍写法：项目文件夹可能是搬来的
const fine=x=>typeof x.file==='string'&&I.SHA.test(String(x.sha256))&&typeof x.rel==='string'&&!!inside.parts(x.rel)&&num(x.at,-1)>=0;
// 这份素材是这边发出去的哪一段：内容一个字节没变的按指纹认；对方截过一次的看它写的 origin，编号、文件名都要和自己的记录对得上。
// 回 {rel, at 它的第 0 秒是原来的第几秒, lo, hi 当初发出去的是原来的哪几秒, …}
function origins(trips,sha,row){const out=[];
  for(const t of [...trips].reverse())for(const x of list(t.media))if(fine(x)&&x.sha256===sha)out.push({t,x,at:x.at});
  const o=row&&row.origin;if(o&&typeof o==='object'&&I.UUID.test(String(o.export))&&num(o.at,-1)>=0)
    for(const t of trips)if(same(t.export,o.export))for(const x of list(t.media))if(fine(x)&&x.file===o.file)out.push({t,x,at:x.at+o.at});
  return out.map(({t,x,at})=>({rel:x.rel,at:r6(at),lo:x.at,hi:x.at+Math.max(0,num(x.long,0)),entry:x,trip:t}));}
// 原来那份还在、导出以后没换过。整条发出去的只看指纹；截出去的看记下的大小和修改时间，没记就看它是不是导出以后才改的
async function intact(folder,o,signal){const hit=inside.stat(folder,o.rel);if(!hit||!hit.st.isFile())return false;const x=o.entry;
  if(x.whole===true)return x.size===hit.st.size&&await hash(hit.abs,signal)===x.sha256;
  const was=x.was&&typeof x.was==='object'?x.was:null;if(was)return was.size===hit.st.size&&Math.abs(num(was.mtime,0)-hit.st.mtimeMs)<2;
  return hit.st.mtimeMs<=num(o.trip.at,0)+EPS;}
// 这一段用到素材的哪几秒：转场在两头各多读半截，也算
function reads(clips,i){const c=clips[i],half=(a,b)=>a&&b&&a.transition&&!a.hidden&&!b.hidden&&Math.abs(b.start-a.start-a.duration)<=1e-3?Math.min(a.transition.duration,a.duration,b.duration)/2:0;
  if(c.freeze)return [c.in,c.in];let a=half(clips[i-1],c)*c.speed,b=half(c,clips[i+1])*c.speed;if(c.reverse)[a,b]=[b,a];return [Math.max(0,c.in-a),c.in+c.duration*c.speed+b];}
const loud=(t,c)=>!t.muted&&!c.hidden&&(c.volume>0||!!(c.keys&&c.keys.volume&&c.keys.volume.some(k=>k[1]>0)));
// 这一段换不换得回去：只落在当初发出去的那几秒里才换。发出去时没带声音、没带画面的，对方那边要是用上了，就照对方听到、看到的来
function fits(t,clips,i,o){const c=clips[i],kind=media.kindOf(o.rel);if(t.kind==='video'&&kind==='audio')return false;if(kind==='image')return true;
  if(t.kind==='video'&&o.entry.picture===false||o.entry.sound===false&&o.heard&&loud(t,c))return false;
  const [a,b]=reads(clips,i);if(o.entry.whole===true)return o.at+a>=o.lo-EPS&&o.at+a<o.hi;   // 整条都发出去过，后面没有别的可露了
  return o.at+a>=o.lo-EPS&&o.at+b<=(c.freeze?o.hi-EPS:o.hi+EPS);}

// ---- 写盘 ----
// 和 cut 命令、剪辑页存盘用的是同一把锁（.creator/cut/<集名>.lock，plugins/cut/live.py）：独占着打开，那边就锁不上；那边锁着，这里就打不开
const EXLOCK=0x10000000;
const pause=ms=>new Promise(ok=>setTimeout(ok,ms));
function plain(folder,...seg){let at=folder;for(const s of seg){at=path.join(at,s);let st;try{st=fs.lstatSync(at);}catch{break;}if(st.isSymbolicLink()||!st.isDirectory())throw fail('LINKED',SAY.linked);}return path.join(folder,...seg);}
async function locked(folder,rel,work){const dir=plain(folder,'.creator','cut');fs.mkdirSync(dir,{recursive:true});const file=path.join(dir,stem(rel)+'.lock');let fd=null;
  for(let i=0;fd===null;i++){try{fd=fs.openSync(file,fs.constants.O_RDWR|fs.constants.O_CREAT|(process.platform==='win32'?EXLOCK:0),0o666);}catch(e){if(!/^(EBUSY|EPERM|EACCES)$/.test(e.code)||i>=200)throw e;await pause(50);}}
  try{return await work();}finally{fs.closeSync(fd);}}
// 剪辑页、成员正好在读的那一下换不了名，等一下再试
async function put(folder,rel,text){for(let i=0;;i++){try{return inside.write(folder,rel,text);}catch(e){if(!/^(EBUSY|EPERM|EACCES)$/.test(e&&e.code)||i>=40)throw e;await pause(50);}}}
function free(folder,dir,name){let rel=dir+'/'+store.safeName(name)+'.json';for(let i=2;inside.stat(folder,rel);i++)rel=dir+'/'+store.safeName(name)+'_'+i+'.json';return rel;}
function stamp(t=new Date()){const p=v=>String(v).padStart(2,'0');return t.getFullYear()+p(t.getMonth()+1)+p(t.getDate())+'_'+p(t.getHours())+p(t.getMinutes())+p(t.getSeconds());}
// 正在剪这一集的别的成员。那一轮活已经有结果的不算
function cutting(folder,rel,seat){return store.cuttingNow(folder,rel).filter(c=>c.seat!==seat&&!(Number.isSafeInteger(c.job)&&fs.existsSync(path.join(folder,'.creator','jobs',String(c.job),'result.json'))));}
const calm=(folder,rel,seat)=>{const c=cutting(folder,rel,seat);if(c.length)throw fail('BUSY',SAY.busy(c.map(x=>x.title).join('、')));};
// 上一次被强行结束的，解到一半的文件夹还留着：起它的程序已经不在了才删
function sweep(box){let names=[];try{names=fs.readdirSync(box);}catch{return;}
  for(const n of names){const p=new RegExp('^'+DOING+'(\\d+)_[0-9a-f]{12}$').exec(n);if(!p||+p[1]===process.pid)continue;let on=true;try{process.kill(+p[1],0);}catch(e){on=e.code!=='ESRCH';}if(!on)try{fs.rmSync(path.join(box,n),{recursive:true,force:true});}catch{}}}

// seat：替哪位成员收的，它自己登记过在剪不算别人在剪。成员敲命令时由插件放进环境变量（和 later.py 同一个名字）
// onProgress({done,total})：解了多少字节、一共多少。停下时抛 STOPPED
async function take(folder,file,o={}){
  try{return await take0(folder,file,o);}catch(e){const code=e&&e.code;
    if(o.signal&&o.signal.aborted&&code!=='STOPPED')throw fail('STOPPED',SAY.stopped);
    if(code==='ENOSPC')throw fail('SPACE',SAY.full);if(/^(EBUSY|EPERM|EACCES)$/.test(code))throw fail('BUSY',SAY.locked);
    if(e&&e.syscall)throw fail('IO',SAY.io,{cause:e});throw e;}   // 系统报的错是英文、带路径，不给用户看
}
async function take0(folder,file,{signal,onProgress,seat=process.env.CREATOR_SEAT}){
  const stop=()=>{if(signal&&signal.aborted)throw fail('STOPPED',SAY.stopped);};
  folder=fs.realpathSync.native(folder);plain(folder,I.TIMELINES,'备份');
  const got=await open(file),{m,doc}=got,w=where(folder,m);if(w.match==='other')throw fail('OTHER',w.why,w.unsure?{unsure:true}:{});
  const told={lost:got.lost,before:counts(m.lost),missing:got.missing};
  if(w.again)return {file:w.at.file,backup:null,as:'version',again:true,kept:0,copied:0,gone:[],...told};
  if(w.match==='same')calm(folder,w.at.file,seat);
  const need=got.info.total+SPARE;let left=Infinity;try{const s=fs.statfsSync(folder);left=s.bavail*s.bsize;}catch{}
  if(left<need)throw fail('SPACE',SAY.space(mb(need),mb(left)));
  const box=plain(folder,...I.SENT.split('/'));fs.mkdirSync(box,{recursive:true});sweep(box);
  const tmp=path.join(box,DOING+process.pid+'_'+crypto.randomBytes(6).toString('hex')),mine=[];
  let done=false;
  try{
    fs.mkdirSync(tmp);await F().extract(file,got.info,tmp,{signal,onProgress:onProgress&&((done,total)=>onProgress({done,total}))});stop();
    // 解出来的素材和「打开」同一套核对：读不出来的、封装对不上的，不往项目里放
    try{await O().measure(tmp,list(m.media),{signal});}catch(e){stop();const say={UNREAD:SAY.unread,SLOW:SAY.slow,UNSAFE:SAY.unsafe}[e&&e.code];throw say?fail(e.code,say,{detail:e.detail}):e;}stop();
    const r=await settle(folder,tmp,got,w,{signal,stop,mine,seat});done=true;return {...r,...told};
  }finally{
    if(!done)for(const abs of mine.reverse())try{fs.rmSync(abs,{force:true});}catch{}
    try{fs.rmSync(tmp,{recursive:true,force:true,maxRetries:5});}catch{}
  }
}

async function settle(folder,tmp,got,w,{signal,stop,mine,seat}){
  const {m,doc}=got,rows=new Map(list(m.media).map(x=>[x.file,x])),files=new Map(),gone=new Set();
  const used=new Set();for(const t of doc.tracks)for(const c of t.clips)for(const k of ['media','lut'])if(c[k])used.add(c[k]);const fill=doc.canvas.fill;if(fill&&fill.media)used.add(fill.media);
  const luts=new Set(w.at?w.at.doc.tracks.flatMap(t=>t.clips.map(c=>c.lut).filter(x=>x&&inside.parts(x))):[]);
  const checked=new Map(),ok=o=>{const k=[o.rel,o.trip.export,o.entry.file].join('|');if(!checked.has(k))checked.set(k,intact(folder,o,signal));return checked.get(k);};
  for(const name of used){stop();const hit=inside.stat(tmp,name);if(!hit||!hit.st.isFile())throw fail('BROKEN',SAY.broken);
    const it={name,abs:hit.abs,size:hit.st.size,sha:await hash(hit.abs,signal),from:null,rel:null,need:false,back:false},from=origins(w.trips||[],it.sha,rows.get(name));
    for(const o of from)if(await ok(o)){const st=(inside.stat(folder,o.rel)||{}).st;it.from={...o,was:st?{size:st.size,mtime:st.mtimeMs}:undefined};break;}else gone.add(o.rel);
    if(!it.from&&/\.cube$/i.test(name))for(const rel of luts){const h=inside.stat(folder,rel);if(h&&h.st.size===it.size&&await hash(h.abs,signal)===it.sha){it.from={rel,at:0,lo:0,hi:0,entry:{whole:true}};break;}}
    if(it.from){gone.delete(it.from.rel);if(it.from.entry.sound===false&&media.kindOf(it.from.rel)!=='image'){const i=await X().mediaInfo(folder,it.from.rel).catch(()=>null);it.from.heard=!i||!!i.hasAudio;}}
    files.set(name,it);}
  const flat=it=>!!it.from&&(media.kindOf(it.from.rel)==='image'||/\.cube$/i.test(it.from.rel));   // 图、.cube 没有第几秒，认出来就是整份
  // 先定每一段用哪一份，用得上对方那份的才往项目里放
  const plan=[];for(const t of doc.tracks)t.clips.forEach((c,i)=>{if(c.media){const it=files.get(c.media),back=!!it.from&&fits(t,t.clips,i,it.from);plan.push([c,it,back]);it[back?'back':'need']=true;}if(c.lut){const it=files.get(c.lut);it[flat(it)?'back':'need']=true;}});
  if(fill&&fill.media){const it=files.get(fill.media);it[flat(it)?'back':'need']=true;}
  let copied=0;const table={},measure=async(at,rel,was)=>{const kind=media.kindOf(rel),i=await X().mediaInfo(at,rel).catch(()=>null);
    return i?{kind,width:Math.round(i.dw||i.width||0),height:Math.round(i.dh||i.height||0),duration:kind==='image'?0:i.duration||0,has_audio:!!i.hasAudio}:{...(was||{width:0,height:0,duration:0,has_audio:true}),kind};};
  const have=inside.list(folder,I.MEDIA).filter(i=>i.file).map(i=>i.name);let serial=Math.max(0,...have.map(n=>+(/^(\d{1,9})_/.exec(n)||[])[1]||0));
  for(const it of files.values()){if(!it.need)continue;stop();const ext=path.extname(it.name),kind=media.kindOf(it.name);
    if(kind)it.info=await measure(tmp,it.name,doc.media[it.name]);
    for(const n of have)if(!it.rel&&n.includes('_'+it.sha.slice(0,12)+'.')){const h=inside.stat(folder,I.MEDIA+'/'+n);if(h&&h.st.size===it.size&&same(path.extname(n),ext)&&await hash(h.abs,signal)===it.sha)it.rel=I.MEDIA+'/'+n;}
    if(!it.rel){do it.rel=I.mediaName(++serial,it.sha,ext);while(inside.stat(folder,it.rel));const to=inside.target(folder,it.rel);fs.mkdirSync(path.dirname(to),{recursive:true});
      mine.push(to);try{fs.renameSync(it.abs,to);}catch(e){if(e.code!=='EXDEV')throw e;fs.copyFileSync(it.abs,to,fs.constants.COPYFILE_EXCL);}copied++;}
    if(kind)table[it.rel]=it.info;}
  const swap=it=>flat(it)?it.from.rel:it.rel;
  for(const [c,it,back] of plan){if(back){c.media=it.from.rel;if(media.kindOf(c.media)!=='image')c.in=r6(it.from.at+c.in);}else c.media=it.rel;}
  for(const t of doc.tracks)for(const c of t.clips)if(c.lut)c.lut=swap(files.get(c.lut));
  if(fill&&fill.media)fill.media=swap(files.get(fill.media));
  for(const it of files.values())if(it.back&&media.kindOf(it.from.rel)&&!table[it.from.rel])table[it.from.rel]=await measure(folder,it.from.rel,doc.media[it.name]);
  const media_=[...files.values()].map(it=>{const x=it.from&&!it.need?it.from.entry:null;return x?{file:it.name,sha256:it.sha,size:it.size,rel:it.from.rel,at:it.from.at,long:r6(Math.max(0,Math.min(it.from.hi-it.from.at,num((doc.media[it.name]||{}).duration,0)||it.from.hi-it.from.at))),whole:false,sound:x.sound,picture:x.picture,was:it.from.was}
    :{file:it.name,sha256:it.sha,size:it.size,rel:it.rel,at:0,long:it.info?it.info.duration:0,whole:true,sound:it.info?it.info.has_audio:false,picture:!!it.info&&it.info.kind!=='audio'};});
  const counted={kept:[...files.values()].filter(i=>i.back).length,copied,gone:[...gone]};stop();

  // 写出去的那一份。工程文件里去掉的几样（选了用原片的、存的预设、镜名从哪来、倒好的副本），照这边现在这一版补回来
  const build=(cur,name,id,rev,what)=>{const d=M.clone(doc),at=new Date().toISOString(),was=new Map();d.media=M.clone(table);
    if(cur)for(const t of cur.tracks)for(const c of t.clips)was.set(c.id,c);
    for(const t of d.tracks)for(const c of t.clips){const o=was.get(c.id);if(o&&o.media===c.media)for(const k of ['shot_source','compound','post_off'])if(o[k]&&!c[k])c[k]=M.clone(o[k]);}
    if(cur){for(const k of ['saved_presets','card_defaults'])if(cur[k])d[k]=M.clone(cur[k]);d.post_off=cur.post_off.slice();for(const [rel,x] of Object.entries(cur.media))if(d.media[rel])d.media[rel]=M.clone(x);}
    d.name=name;d.episode_id=id;d.revision=rev;d.updated_at=at;d.updated_by=SAY.by;delete d.last_edit;d.source=null;d.changes=[...(cur?cur.changes:[]),{at,by:SAY.by,what}].slice(-50);return d;};
  const save=async(rel,d,as,backup)=>{const text=JSON.stringify(M.normalize(d).doc,null,1);
    if(Buffer.byteLength(text)>I.MAX_DOC)throw fail('BROKEN',SAY.broken);
    // 这一版认不全的，对方发来的原样也留一份：更新以后把同一个文件再收一次就全了
    if(got.lost.length){const keep=free(folder,store.BACKUP,stem(rel)+'_'+SAY.raw+'_'+stamp());mine.push(inside.target(folder,keep));await put(folder,keep,got.raw.toString('utf8').replace(/^\uFEFF/,''));}
    const rec=path.join(folder,...I.SENT.split('/'),m.export+'.json'),old=fs.existsSync(rec)?fs.readFileSync(rec):null;
    // 自己导出去的那一份又拿回来的，原来那条导出记录不盖
    if(!old||w.base&&w.base.way==='in'){if(!old)mine.push(rec);I.record(folder,{way:'in',episode:d.episode_id,export:m.export,base:I.UUID.test(String(m.base))?m.base:null,at:Date.now(),timeline:rel,content:I.contentKey(d),media:media_,...(got.lost.length?{lost:got.lost}:{})});}
    if(as==='beside')mine.push(inside.target(folder,rel));
    try{stop();await put(folder,rel,text);}catch(e){if(old)try{fs.writeFileSync(rec,old);}catch{}throw e;}
    return {file:rel,backup,as,...counted};};

  // 对方带来的音效要署名的：记进这边的署名表，以后再发出去还带得上
  const sign=r=>{try{const rel=O().CREDITS,rows=O().thanks(m).map(([f,text])=>{const it=files.get(f);return it&&it.need&&it.rel?path.posix.basename(it.rel)+'\t'+text:'';}).filter(Boolean),old=rows.length?inside.readCapped(folder,rel,1<<20):null;
    if(rows.length&&!(old&&old.big)){const was=old&&old.text||'',have=new Set(was.split(/\r?\n/)),more=rows.filter(x=>!have.has(x));if(more.length){fs.mkdirSync(path.dirname(inside.target(folder,rel)),{recursive:true});inside.write(folder,rel,was+(was&&!was.endsWith('\n')?'\n':'')+more.join('\n')+'\n');}}}catch{/* 署名没记上不影响收回 */}return r;};
  if(w.match==='same'){
    const r=await locked(folder,w.at.file,async()=>{const now=readOne(folder,w.at.file);if(!now||now.key!==w.at.key)return null;   // 放素材的这一会儿，这边又动过：当两边都改过
      calm(folder,w.at.file,seat);const backup=free(folder,store.BACKUP,stem(w.at.file)+'_'+SAY.backup+'_'+stamp());mine.push(inside.target(folder,backup));await put(folder,backup,now.text);
      const d=build(now.doc,String(doc.name||now.doc.name),now.id||m.episode,now.doc.revision+1,SAY.version);d.source=now.doc.source;const ids=new Set(d.tracks.flatMap(t=>t.clips.map(c=>c.id)));
      const left=now.doc.tracks.reduce((n,t)=>n+t.clips.filter(c=>!ids.has(c.id)&&(c.hidden||t.hidden||t.kind==='audio'&&!loud(t,c))).length,0);return {...await save(w.at.file,d,'version',backup),left};});
    if(r)return sign(r);}
  const cur=w.at&&readOne(folder,w.at.file),label=(cur?stem(w.at.file):named(got))+'_'+SAY.tag,rel=free(folder,I.TIMELINES,label);
  return sign(await locked(folder,rel,()=>save(rel,build(cur&&cur.doc,stem(rel),I.newId(),1,SAY.beside),'beside',null)));
}
module.exports={look,take,SAY,DOING,_origins:origins,_reads:reads,_where:where};
