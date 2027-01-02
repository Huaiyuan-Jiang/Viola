// 小薇工程文件（.viola）里「不许带」的那几秒，和装箱前最后的查账。格式和几块怎么接见 工程文件格式.md。
// 后期里打码、去水印、消除、去掉的，用户没点「退回原片」，它管的那几秒原片一帧都不许进工程文件，点没点过「用这一版」都一样。这份文件会发给别人，和自己出片不同：出片只提醒的，这里也算。
//   bans(folder)   每一件遮挡管的是哪份素材（按内容认，改名、另存一份都是它）的哪几秒。用户点过「用」的调色、防抖这类也算，换上去的规矩和出片一样。
//   within(…)      一份素材的这几秒里碰到了哪几处，回它自己的第几秒到第几秒。倒放的副本、后期的成片、从素材另外做出来的新文件（.creator/来历/）、从片子里取的图、清理过的录音，一层层数下去；
//                  渲染好的一整段（复合片段、以前导出的成片）看不见每一帧，照里面那一集重新算一遍，算不出来的不放。
//   audit(…)       装箱前逐个对：重新把每个小片打开，照它里面真有的每一帧算，不听截的那一边说截得对不对。对上一处、多出一个文件，整个不出。
// 读不出来、说不准的一律往「不许带」那边算：停下来说清楚，不猜。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('../inside.cjs');const M=require('./model.js');const media=require('./media.cjs');const post=require('./post.cjs');const clean=require('./project-clean.cjs');const L=require('./post-loose.cjs');
const guard=()=>require('./post-guard.cjs'),shown=(...a)=>require('./mended-out.cjs').shown(...a);
const line=()=>require('../post.cjs'),moved=()=>require('../post-moved.cjs'),store=()=>require('../post-store.cjs'),undone=()=>require('./post-undone.cjs'),footage=()=>require('./post-footage.cjs');
const HOME='后期',FAR=1e6,LAYER=/透明人物层$/,JOB=/^\d{3,}(_|$)/;
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),num=x=>typeof x==='number'&&Number.isFinite(x),round=x=>Math.round(x*10)/10;
const keyOf=rel=>{const k=post.clean(rel);return k?post.keyOf(k):'';};
const nameOf=raw=>String(raw.name||'')||String(raw.id||'').split('_').slice(1).join('_')||String(raw.id||'');
// 用户看得到的字
const SAY={
  held:'这一集里有打过码、去过水印的画面没有处理好，小薇工程文件没有导出。请先处理好再导出。',
  leak:(n,a,b)=>`「${n}」的第 ${a} 秒到 ${b} 秒是没处理过的画面，小薇工程文件没有导出，也没有留下文件。请再导出一次，还不行就反馈给我们。`,
  stranger:n=>`小薇工程文件里多出一个说不清来历的文件（${n}），没有导出。请再导出一次，还不行就反馈给我们。`,
  unread:n=>`后期里的「${n}」读不出来，小薇不知道它遮过哪几秒，小薇工程文件没有导出。请成员把它修好；不要它了，就把这个文件夹移出项目，再导出一次。`,
};
const held=(message,rows)=>Object.assign(Error(message),{code:'HELD',rows:rows||[]});

// ---- 后期里的每一件 ----
// 回 {all, unread 有记录却读不出来的}。最外面的「后期」给改了名的也翻得到（away）
const roots=folder=>{try{return fs.readdirSync(folder,{withFileTypes:true}).map(d=>({name:d.name,dir:d.isDirectory(),file:d.isFile()}));}catch{return [];}};
async function jobsOf(folder,decs,open){
  const all=[],unread=[];
  if(fs.existsSync(path.join(folder,HOME))&&!inside.find(folder,HOME))unread.push(HOME);   // 指到项目外面去的
  for(const d of inside.list(folder,HOME)){if(d.file)continue;if(!d.dir){unread.push(HOME+'/'+d.name);continue;}
    const at=HOME+'/'+d.name,got=post.readRaw(folder,at);if(got){all.push({dir:d.name,at,...got});continue;}
    const film=post.fileAt(folder,at+'/成片.mp4'),said=decs[d.name];if(!film&&!inside.stat(folder,at+'/活.json'))continue;
    if(said&&said.state==='退回'&&!open.has(d.name)&&(!film||await post.hash(folder,film)===said.output_sha256))continue;
    unread.push(at);}
  // 改了名、挪进别的文件夹里的：往下翻四层
  let tops=[''];for(let deep=0,n=0;deep<4&&tops.length;deep++){const next=[];for(const top of tops)for(const d of top?inside.list(folder,top):roots(folder)){if(!d.dir||d.name.startsWith('.')||!top&&d.name===HOME||++n>5000)continue;const at=top?top+'/'+d.name:d.name;
      if(!JOB.test(d.name)){next.push(at);continue;}const got=post.readRaw(folder,at);if(!got){next.push(at);continue;}
      if(!all.some(x=>x.raw.id===got.raw.id&&x.j.specSha===got.j.specSha))all.push({dir:d.name,at,away:true,...got});}
    tops=next;}
  return {all,unread};}

// 成片还在不在、是不是用户点过的那一份。state：没定、用、退回、again 点过以后又变了、none 还没做出来、moved 搬来以后还没确认
async function known(folder,s,decs,open){
  s.id=s.raw.id||s.dir;s.name=nameOf({...s.raw,id:s.id});s.no=s.id.split('_')[0];s.dec=decs[s.id]||decs[s.dir]||null;const asked=open.has(s.id)||open.has(s.dir);
  s.film=await post.filmOf(folder,s.at,s.dec&&{...s.dec,state:'用'});const hit=post.fileAt(folder,s.film);s.filmHit=hit;s.filmSha=hit?await post.hash(folder,hit)||'':'';
  const word=L.hides(s.raw);s.kind=word;s.layer=LAYER.test(String(s.raw.note||''));s.hide=!!word&&!s.layer;s.auto=s.raw.auto===true;s.used=asked||!!s.dec&&s.dec.state==='用';
  const d=s.dec,fits=!!d&&!!s.filmSha&&d.output_sha256===s.filmSha;
  s.state=asked?'moved':!hit?'none':!d?'没定':fits&&(d.state==='退回'||d.spec_sha256===s.j.specSha&&d.source_sha256===s.j.srcSha)?d.state:'again';
  // 不算的只有这一种：点了「退回」，点的就是现在这一份成片，或者成片已经没了。退回以后又重跑过的照样算
  s.back=!asked&&!!d&&d.state==='退回'&&(!hit||fits);
  // 以前的活没记素材从第几秒起：量一下；量不出来的，整份素材都算
  if(!num(s.raw.source.start)){const h=post.fileAt(folder,post.clean(s.j.src)||''),p=h&&await post.probe(h);if(p&&!p.missing&&!p.bad)s.raw.source.start=p.start;else s.blind=true;}
  s.zero=num(s.raw.source.start)?s.raw.source.start:0;s.long=s.j.frames*s.j.fd;return s;}

// 它管自己那份素材的哪几秒（从文件开头数）：真做出来的，和该做、没做满的
function spans(s){if(s.blind)return [{a:0,b:FAR,part:'made'}];const a=s.j.first-s.zero,g=post.short(s.j);
  return [{a,b:a+s.long,part:'made'},...g.left.map(([x,y])=>({a:x-s.zero,b:y-s.zero,part:'lack'}))];}

// folder 里「不许带」的那张表。o.doc 是要写出去的那份时间线（认倒放副本用）
async function bans(folder,o={}){
  let asked=null;try{asked=await moved().settle(folder);}catch{}
  const decs={...post.decisions(folder)},open=new Set((asked||[]).map(x=>x.id));
  if(!asked)for(const id of Object.keys(decs))if(decs[id].state==='退回')delete decs[id];   // 项目搬过家没认成：哪一次退回都不敢认
  const {all,unread}=await jobsOf(folder,decs,open);for(const s of all)await known(folder,s,decs,open);
  // 了结的是不是最后那一次要求，和出片前的提醒同一套（post-undone.cjs）：没做成的那件，用户点过「不用遮了」的不算；退回以后又要求过、又跑过一次的，那次退回不作数；
  // 最后那一次没做成、成片还是上一次的，用户又没点过「就用上一次的」，当成后来又改过的，不替他换上。露脸、跟丢那一项没过的记着 poor
  const gone=new Set(post.withdrawn(folder)),pages=new (footage().Book)(folder,all);
  for(const s of all)if(s.hide&&!s.auto&&!s.away&&s.state!=='moved')try{const m=s.ask=await undone().jobOf(folder,pages,s,decs,gone);if(m.problem&&!m.pending)s.poor=true;s.unsure=!!m.pending;if(m.dropped&&!m.stale)s.back=true;else if(s.back&&!m.closed){s.back=false;if(s.state==='退回')s.state='again';}else if(s.state==='没定'&&m.unmade&&m.stale&&!m.dropped)s.state='again';}catch{s.back=false;}
  // 写明重做的、照同样的要求又做了一次的，也要一帧帧核过框真的盖住了前一处（post-undone.cjs 的 holds）：重做时框挪开了、改小了，前一处在它的画面里照样露着。核不出来的不算盖住
  const lays=new Map(),own=m=>{if(!lays.has(m))lays.set(m,pages.layers('后期/'+m.s.dir+'/成片.mp4',0,m.long));return lays.get(m);},byId=new Map();for(const s of all)if(s.ask&&!byId.has(s.id))byId.set(s.id,s);
  const redid=s=>{const got=new Set(),add=x=>{for(const no of x.j.redo){const y=byId.get(no);if(y&&y!==s&&!got.has(y)){got.add(y);add(y);}}};add(s);return got;};
  for(const s of byId.values()){s.over=new Set();const was=redid(s);for(const y of byId.values())if(y!==s&&(was.has(y)||y.state==='none'&&!y.dec&&alike(y,s)))try{if((await undone().holds(folder,pages,s.ask,y.ask,own)).length)s.over.add(y.id);}catch{}}
  const here=all.filter(s=>!s.away),book=L.book(folder,all,decs),jobs=new Map(),films=new Map(),sizes=new Set();
  for(const s of all)if(!jobs.has(s.id)||jobs.get(s.id).away)jobs.set(s.id,s);
  for(const s of here)if(s.filmSha){if(!films.has(s.filmSha))films.set(s.filmSha,s);sizes.add(s.filmHit.st.size);}
  const got=here.length?await post.scan(folder):{},rows=[],any=[];
  const B={folder,rows,any,unread,here,jobs,films,sizes,book,decs,took:got.took||{},pieces:(got.pieces||[]).filter(p=>p.usable&&p.kind==='replace'),doc:o.doc||null,turned:null,cooked:new Map(),cooking:new Set(),washed:null,kept:null,shelf:null,told:null};
  const put=(s,r,x)=>rows.push({...(x.film?{film:true}:{}),id:s.id,no:s.no,name:s.name,kind:s.kind,hide:s.hide,sound:s.sound,fd:s.fd,part:r.part,from:Math.max(0,x.lo),to:x.hi,exact:x.exact,base:{rel:x.rel||'',sha:x.sha||'',size:x.size||0,quick:x.quick||''}});
  const lowOf=s=>/^后期\//i.test(s.j.src)?here.find(x=>x!==s&&keyOf(HOME+'/'+x.dir+'/成片.mp4')===keyOf(s.j.src))||null:null;
  // 选用过的调色、防抖这类没做满、用户说过就这样用的：那几秒是他自己要的原片
  const okRaw=here.length&&Object.keys(decs).length?post.rawOk(folder):[],told=(s,r)=>!s.hide&&okRaw.some(x=>Array.isArray(x)&&x[0]===post.shortKey(s.id,s.j.specSha)&&x[1]<=r.a+1e-6&&x[2]>=r.b-1e-6);
  const kept=post.remembered(folder),names=moved().listed(folder);
  const chosen=new Map(Object.entries(decs).filter(([,d])=>d.state==='用'));for(const x of [...(asked||[]),...moved().absent(folder,open)])chosen.set(x.id,{state:'用',source_sha256:x.source||''});
  for(const id of moved().strays(folder))if(!decs[id]&&!chosen.has(id))chosen.set(id,{state:'用'});
  // 用户点头那时候管的是哪几秒：用户文件夹里记着的，和跟着项目走的那一份
  const past=(id,d)=>[kept[id],names[id]].find(k=>k&&k.sha&&(!k.spec||!d.spec_sha256||k.spec===d.spec_sha256))||null;
  // 照流水一层层找到最底下那份原片
  const root=sha=>{const by=new Map();for(const [id,l] of [...store().log().jobs,...Object.entries(decs).map(([id,d])=>[id,[d]])])for(const e of l)if(e.output_sha256)by.set(e.output_sha256,e.source_sha256);let n=0;while(by.has(sha)&&n++<64)sha=by.get(sha);return n?sha:'';};
  // 打在导出的成片、倒放副本上的：那几秒放的是哪份素材的第几秒，也算。后来照同样的要求在那份素材上另做了一件的，由那一件管
  const again=(s,y)=>all.some(z=>z!==s&&z.hide&&!z.auto&&!z.back&&!z.away&&Number(z.no)>Number(s.no)&&ask(z)===ask(s)&&(y?keyOf(z.j.src)===keyOf(y.rel)&&(y.loose||z.j.first-z.zero<=y.lo+3*s.j.fd&&z.j.first-z.zero+z.long>=y.hi-3*s.j.fd):YOURS(z.j.src)&&!RENDERED.test(z.j.src)));
  const deeper=async(s,r,x,n=0)=>{const low=n<8?await under(B,x.rel,x.lo,x.hi,s.j.sound!=='不变'):null;if(!low)return;if(low==='说不清'){if(!again(s))any.push({id:s.id,no:s.no,name:s.name,sound:s.sound,film:true});return;}
    for(const y of low){if(again(s,y))continue;const h=post.fileAt(folder,post.clean(y.rel)||'');for(const z of await book.layers(y.rel,y.lo,y.hi,h?{size:h.st.size,quick:L.quick(h)}:{})){if(again(s,{...z,loose:y.loose}))continue;put(s,r,{...z,exact:false,film:true});await deeper(s,r,z,n+1);}}};
  for(const s of all){s.fd=s.j.fd;s.sound=s.j.sound!=='不变';}
  for(const s of all){if(s.auto||s.layer||s.back||!s.hide&&!(s.used&&s.j.time==='不变'))continue;
    const lay=async(up,list)=>{for(const r of list){if(told(s,r))continue;const got=await book.layers(up.j.src,r.a,r.b,{sha:up.j.srcSha,size:up.j.srcSize});
      // 它遮的那份画面是从哪儿来的读不出来：再往下是哪份原片不知道，哪一份都不敢放
      if(s.hide&&got.problems&&got.problems.length)any.push({id:s.id,no:s.no,name:s.name,sound:s.sound});
      for(const x of got){put(s,r,x);if(s.hide)await deeper(s,r,x);
      // 接在一件已经找不到的后期上做的：它底下是哪份原片，查得到就整份算，查不到就哪一份都不敢放
      if(/^后期\//i.test(x.rel)&&!past(s.id,s.dec||{})){const sha=root(x.sha);if(sha)put(s,r,{lo:0,hi:FAR,sha,exact:false});else if(s.hide)any.push({id:s.id,no:s.no,name:s.name,sound:s.sound});}}}};
    await lay(s,spans(s));
    // 下面那件没做满，这件又从它的开头一直做到结尾：下面该做的几秒，这件也该管
    for(let up=s,low=lowOf(s),n=0;low&&n<64;up=low,low=lowOf(low),n++){const a=up.j.first-up.zero,near=1.5*Math.max(up.j.fd,low.j.fd);if(a>near||a+up.long<low.long-near)break;await lay(low,spans(low).filter(r=>r.part==='lack'));}}
  // 用户点过「用」的：整件删掉了、后来改过要求的，点头那时候的几秒也算
  const some=Object.values(kept).some(x=>x&&x.sha);
  for(const [id,d] of chosen){const s=jobs.get(id)||all.find(x=>x.dir===id);if(s&&(s.back||s.layer))continue;const k=past(id,d),one=s||{id,no:id.split('_')[0],name:id.split('_').slice(1).join('_')||id,kind:'',hide:true,fd:1/30,sound:true,gone:true};
    if(!s){if(kept[id]&&kept[id].layer||names[id]&&names[id].none||!open.has(id)&&!d.no&&!kept[id]&&some)continue;jobs.set(id,one);}   // 单独一层的人物、改了时长的，本来就不换原片
    if(k)put({...one,fd:k.frame>0?k.frame:one.fd,sound:k.sound!=='不变'},{part:'made'},{lo:k.from,hi:k.from+k.duration,rel:k.src,sha:k.sha,size:k.size,exact:true});
    else if(!s||d.spec_sha256&&d.spec_sha256!==s.j.specSha&&s.j.time==='不变'){const sha=d.source_sha256?root(d.source_sha256)||d.source_sha256:'';
      if(sha)put(one,{part:'made'},{lo:0,hi:FAR,sha,exact:false});else any.push({id,no:one.no,name:one.name,sound:true});}}
  return B;}

// ---- 一份素材的这几秒，一层层数下去 ----
// 倒放的副本是哪份素材的哪几秒：时间线的素材表里记着，别的集做的也认
function turnedOf(B){if(B.turned)return B.turned;const out=new Map(),add=d=>{for(const [rel,m] of Object.entries(obj(d)&&obj(d.media)?d.media:{}))for(const r of Array.isArray(m&&m.reversed)?m.reversed:[])if(r&&typeof r.file==='string'&&num(r.from)&&num(r.len)&&!out.has(keyOf(r.file)))out.set(keyOf(r.file),{rel,...r});};
  add(B.doc);for(const x of inside.list(B.folder,'时间线'))if(x.file&&/\.json$/i.test(x.name))try{add(JSON.parse(inside.readCapped(B.folder,'时间线/'+x.name,64<<20).text.replace(/^﻿/,'')));}catch{}
  return B.turned=out;}
// 后期文件夹里不是成片的那些（对比图、中间文件）：里面可能就是没处理过的
function stray(B,rel){const p=rel.split('/');
  if(p[0].toLowerCase()!==HOME||p.length<3||/^人物层\./.test(p[p.length-1])||B.here.some(s=>keyOf(s.film)===keyOf(rel))||p.length===3&&/^成片\.mp4$/i.test(p[2]))return null;
  return B.rows.find(b=>b.hide&&(B.jobs.get(b.id)||{}).dir===p[1])||null;}
// 导出、存图、别的命令拿素材做出新文件时记的那一笔（.creator/成片来历，post-film.cjs 和插件 unmade.py），按内容认，改了名、挪了地方都是它。
// 回那一笔；记录坏了、指纹读不出来，说不清是不是它的回「坏」；没记过的回 null
function told(B,h){if(!B.told){const bad=new Set(),by=new Map();for(const x of footage().shownBefore(B.folder,bad))(by.get(x.size)||by.set(x.size,[]).get(x.size)).push(x);B.told={bad,by};}
  const {bad,by}=B.told,list=by.get(h.st.size)||[];if(!list.length&&!bad.size)return null;const mark=L.quick(h);return mark?list.find(x=>x.quick===mark)||(bad.has(mark.slice(0,16))?'坏':null):'坏';}
// 那一笔里写着的一份，现在放着的还是不是它。用户的素材只记了大小
const still=(f,p)=>!!f&&f.st.size===p.size&&(!p.quick||L.quick(f)===p.quick);
async function trace(B,rel,lo,hi,deep=0,way=[]){const key=keyOf(rel);if(deep>16||!key)return [{rel,lo,hi,chain:[],stale:[],exact:false,m:[lo,hi],made:'',sha:'',size:0,lost:true}];
  const into=(x,sub)=>{const on=v=>x.m[0]+(x.hi>x.lo?(v-x.lo)/(x.hi-x.lo):0)*(x.m[1]-x.m[0]);return sub.map(y=>({...y,chain:[...x.chain,...y.chain],stale:[...x.stale,...y.stale],exact:x.exact&&y.exact,made:x.made||y.made,m:[on(y.m[0]),on(y.m[1])]}));};
  const r=turnedOf(B).get(key);
  if(r){const end=r.from+r.len,film=B.here.find(s=>s.filmSha&&keyOf(s.film)===keyOf(r.rel)),old=!!r.of&&!!film&&!film.filmSha.startsWith(r.of),sure=r.tight===M.TIGHT&&!old;   // 以前那种副本头尾没卡过，可能多带出好几秒：整份素材都算
    const sub=await trace(B,r.rel,sure?Math.max(0,end-hi):0,sure?end-Math.max(0,lo):FAR,deep+1,way);return sub.map(y=>sure?{...y,m:[end-y.m[0],end-y.m[1]]}:{...y,exact:false,m:[lo,hi],...(old?{stale:[...y.stale,...y.chain],chain:[]}:{})});}
  const own=B.here.find(s=>keyOf(HOME+'/'+s.dir+'/成片.mp4')===key),out=[];let end=hi;
  // 成片只有这么长，后面没有画面。真比记着的长出一截的，那一截不是这一件做的，看不出是什么
  if(own&&own.j.time==='不变'){const p=own.filmHit&&await post.probe(own.filmHit),real=p&&p.duration!=null?p.duration:own.long,a=Math.max(lo,own.long+Math.max(.1,2.5*own.j.fd)),b=Math.min(hi,real);
    end=Math.min(hi,Math.max(lo+.001,own.long));if(b>a)out.push({rel,lo:a,hi:b,chain:[],stale:[],exact:false,m:[a,b],made:'',sha:'',size:0,lost:true});}
  const rows=await B.book.layers(rel,lo,end);
  // 来历记录、抠像的背景读不出来：说不清里面是哪份素材，当成都碰到了，停下来说
  if(rows.problems&&rows.problems.length)out.push({rel,lo,hi:end,chain:[],stale:[],exact:false,m:[lo,end],made:'',sha:'',size:0,lost:true,vague:true});
  for(const x of rows){out.push(x);
    // 别的命令拿几份素材做出来的新文件，只记了用过哪几份、不知道是哪几秒：每一份从头到尾都算
    const put=post.fileAt(B.folder,post.clean(x.rel)||''),was=put&&(!x.size||x.size===put.st.size)?told(B,put):null,blank={rel:x.rel,lo:x.lo,hi:x.hi,chain:[],stale:[],exact:false,m:x.m,made:x.made||x.rel,sha:'',size:0,lost:true,vague:true};
    if(was==='坏')out.push(blank);else if(was&&was.rough){if(way.includes(was.quick)){out.push(blank);continue;}
      for(const p of was.pieces){const f=post.fileAt(B.folder,post.clean(p.file)||''),more=[...way,was.quick],sub=still(f,p)?await trace(B,p.file,0,FAR,deep+1,more):await B.book.layers(p.file,0,FAR,{size:p.size,quick:p.quick||''});
        if(sub.problems&&sub.problems.length)out.push(blank);out.push(...sub.map(y=>({...y,chain:[...x.chain,...y.chain],stale:[...x.stale,...y.stale],exact:false,made:x.made||x.rel,m:x.m})));}}
    // 成片改了名、另存了一份：按内容认出来，照那一件接着往下数
    const h=B.films.size?put:null,size=x.size||(h?h.st.size:0);if(!size||!B.sizes.has(size))continue;const sha=x.sha||(h?await post.hash(B.folder,h):''),s=sha&&B.films.get(sha);
    if(!s||x.chain.includes(s.id)||x.stale.includes(s.id)||keyOf(HOME+'/'+s.dir+'/成片.mp4')===keyOf(x.rel))continue;
    out.push(...into({...x,hi:Math.min(x.hi,Math.max(x.lo+.001,s.long)),m:x.hi>s.long?[x.m[0],x.m[0]+(Math.max(x.lo+.001,s.long)-x.lo)/(x.hi-x.lo)*(x.m[1]-x.m[0])]:x.m},await trace(B,HOME+'/'+s.dir+'/成片.mp4',x.lo,x.hi,deep+1,way)));}
  return out;}

// 这一层是不是那份素材。读不出指纹的（正被占着）、大小又一样的，当成是
// 原来那个位置上的，哪怕内容和打码时对不上了也当成是：别的软件往里写了个标签，指纹就变了，画面还是那些。软件自己反复重做的那几处（后期、时间线）不这样认
const YOURS=rel=>!/^(后期|时间线|\.creator)\//i.test(rel);
async function same(B,x,base){if(base.rel&&YOURS(base.rel)&&keyOf(x.rel)===keyOf(base.rel))return true;if(x.sha&&base.sha)return x.sha===base.sha;const h=post.fileAt(B.folder,post.clean(x.rel)||''),here=!!base.rel&&keyOf(x.rel)===keyOf(base.rel);
  if(!base.sha){if(here)return true;const size=x.size||(h?h.st.size:0);if(base.size&&size&&size!==base.size)return false;   // 很大的素材只记了大小和取样指纹
    const mark=x.quick||(h&&base.quick&&(!x.sha||await post.hash(B.folder,h)===x.sha)?L.quick(h):'');return base.quick&&mark?mark===base.quick:!!base.size;}
  if(x.size)return B.book.same(x,{...base,src:base.rel});if(!h)return here;
  if(base.size&&h.st.size!==base.size)return false;const sha=await post.hash(B.folder,h);if(!sha)return true;x.sha=sha;return sha===base.sha;}
// 新的一件写明重做了旧的那件，旧的还得是当时那一份；旧的后来又改过、又重跑过，说不准遮的还是不是同一处，不算。
// 遮挡还要核过位置（over，上面 bans 里算的）。核过位置、自己又是好好做成了的，隔着几次重做也算。软件自己合的底、旧的那件已经不在项目里的，没有位置可比，照写明的算
function redone(B,z,no){const s=B.jobs.get(z),old=B.jobs.get(no),was=s&&s.j&&s.j.took[no];if(!s||!s.j)return false;
  const said=s.j.redo.includes(no)&&(obj(was)&&!!old&&!!old.j&&was.spec===old.j.specSha&&!!was.out&&was.out===old.filmSha||!!B.decs[no]&&(B.took[z]||[]).includes(no));
  if(s.auto||!old||!old.j||!old.hide)return said;
  return !!s.over&&s.over.has(no)&&(said||s.ask.made===true&&!s.poor&&!s.unsure);}
const ask=s=>{const i=obj(s.raw.intent)?{...s.raw.intent}:{};delete i.boxes;return JSON.stringify([String(s.raw.note||''),i]);};
const alike=(a,b)=>ask(a)===ask(b)&&a.j.srcSha===b.j.srcSha&&b.j.first<=a.j.first+a.j.fd/2&&b.j.first+b.long>=a.j.first+a.long-a.j.fd/2;
// 画面里（一路上是 chain 这几件）带没带着这一处
function carries(B,chain,b){const mine=B.jobs.get(b.id);
  // 带着的那一份软件没查成、查出没遮好，用户又没点过头的，不算带着；用户点过「用」的那一件里带着它的照算
  if(chain.includes(b.id))return !(mine&&mine.state==='没定'&&(mine.poor||mine.unsure))||chain.some(z=>z!==b.id&&(B.jobs.get(z)||{}).state==='用');
  for(const z of chain){const s=B.jobs.get(z);if(!s||!s.j)continue;
    // 软件把几件码合成的底，只贴了各件真做出来的那几帧：没做满的几秒，底里照样露着
    if(redone(B,z,b.id)&&(!s.auto||b.part==='made'))return true;
    // 从来没做出成片的那件：后来照同样的要求、同样的几秒另做了一件，每一帧的框都盖住了它的，就是它。要求不一样的不算：跟着人走的码，框写的是走过的整个范围，盖住了不等于遮住了
    if(mine&&mine.state==='none'&&!mine.dec&&s.over&&s.over.has(b.id)&&alike(mine,s))return true;}
  return false;}

// ---- 从片子里取的图 ----
// 封面、取图、标注、拼图做好时记过一笔（.creator/来历/图/，按图的内容找，plugins/look/traced.py 的 keep）：用了哪份素材的第几秒，整张都算那一刻的画面。
// 没记过的：软件取图时起的名字、放在封面和成片那几处的、拿别的图片视频垫底画的，看不出里面是什么（murky）；用户自己放进来的图不管
const PICS=['.creator','来历','图'],TAKEN=/(^|\/)(look_[0-9a-f]{12}|witness-[^/]+)\/|(^|\/)(frame_\d+_\d+|raw_tile_|sheet_\d+|gallery_\d+|overview_\d+|compose_[0-9a-f]{12}|挑段总览_|字幕条_|示波器_|全貌_)[^/]*$/,EDGE=.04;
const DRAWN=/^gfx (card|chart|chapters|credit|style)\b(?!.*\.(png|jpe?g|webp|bmp|gif|tiff?|mp4|mov|mkv|webm)\b)/is;
function picNotes(folder,sha){const out=[];let dir=folder;try{for(const part of PICS){dir=path.join(dir,part);if(!fs.lstatSync(dir).isDirectory())return [null];}}catch(e){return e.code==='ENOENT'?out:[null];}
  for(const n of fs.readdirSync(dir)){if(!n.startsWith(sha.slice(0,16))||!/^[0-9a-f]{16}(-[0-9a-f]{12})?\.json$/.test(n))continue;let x=null;try{x=JSON.parse(inside.readCapped(dir,n,1<<20).text.replace(/^\uFEFF/,''));}catch{}
    const good=obj(x)&&x.kind==='creator.picture'&&x.version===1&&typeof x.sha256==='string'&&Array.isArray(x.pieces)&&x.pieces.every(p=>obj(p)&&typeof p.file==='string'&&!!p.file&&typeof p.sha256==='string'&&num(p.size)&&(p.from===null||num(p.from)&&p.from>=0)&&(p.till===undefined||num(p.till)));
    if(!good)out.push(null);else if(x.sha256===sha)out.push(x.pieces);}
  return out;}
function drawn(folder,rel){if(TAKEN.test(rel)||/^(封面|导出|成片|交付|归档)\//.test(rel))return false;if(!/^时间线\/处理过的素材\//.test(rel))return true;let rows=[];
  try{rows=inside.readCapped(folder,'时间线/处理过的素材/图形来源.jsonl',64<<20).text.split(/\r?\n/).filter(l=>l.includes(rel)).map(l=>JSON.parse(l)).filter(x=>x&&x['文件']===rel);}catch{}
  return rows.every(x=>DRAWN.test(String(x['命令']||'')));}
async function pictured(B,rel,known,lo,hi,way=[]){const h=post.fileAt(B.folder,post.clean(rel)||''),sha=known||(h?await post.hash(B.folder,h):''),lost={rel,lo,hi,chain:[],stale:[],exact:false,m:[lo,hi],made:rel,sha:'',size:0,lost:true,vague:true};
  if(!sha||way.length>32)return [lost];const notes=picNotes(B.folder,sha),out=[],now0=h&&(!known||await post.hash(B.folder,h)===sha)?told(B,h):null;
  if(now0)notes.push(now0==='坏'?null:now0.pieces.map(p=>({file:p.file,sha256:'',size:p.size,quick:p.quick||'',from:now0.rough?null:p.from,till:p.from+p.long*p.speed})));
  if(!notes.length)return drawn(B.folder,rel)?out:[{...lost,vague:false,murky:true}];
  for(const pieces of notes){if(!pieces){out.push(lost);continue;}if(pieces.some(p=>p.sha256===sha||way.includes(p.sha256)))continue;   // 绕回自己的那一笔等于没说
    for(const p of pieces){if(media.kindOf(p.file)==='image'){if(!p.sha256&&!still(post.fileAt(B.folder,post.clean(p.file)||''),p)){out.push(lost);continue;}out.push(...(await pictured(B,p.file,p.sha256,lo,hi,[...way,sha])).map(y=>({...y,made:rel})));continue;}
      // 取图那一刻和遮挡的边上差不到一帧的，也算碰到
      const a=p.from===null?0:Math.max(0,p.from-EDGE),b=p.from===null?FAR:Math.max(p.from,p.till||0)+EDGE,f=post.fileAt(B.folder,post.clean(p.file)||''),now=p.sha256?!!f&&f.st.size===p.size&&await post.hash(B.folder,f)===p.sha256:still(f,p);
      const rows=now?await trace(B,p.file,a,b):await B.book.layers(p.file,a,b,{sha:p.sha256,size:p.size,quick:typeof p.quick==='string'?p.quick:''});
      if(rows.problems&&rows.problems.length)out.push(lost);out.push(...rows.map(y=>({...y,exact:false,m:[lo,hi],made:rel})));}}
  return out;}

// ---- 清理过的录音 ----
// 降噪、调响度出的那份（plugins/audiofix/main.py 的 remember）只在自己的账里记着由哪份来：按内容找，一样长的秒数对得上
function washed(B){if(B.washed)return B.washed;const out=new Map();try{for(const l of inside.readCapped(path.join(B.folder,'.creator','scratch','audiofix'),'来源.jsonl',64<<20).text.split(/\r?\n/)){let x=null;try{x=JSON.parse(l);}catch{}if(obj(x)&&typeof x.print==='string'&&typeof x.src==='string')out.set(x.print,x);}}catch{}return B.washed=out;}
function printOf(h){const one=1<<20,sum=crypto.createHash('sha1').update(String(h.st.size));let fd=null;try{fd=fs.openSync(h.abs,'r');const take=(at,n)=>{const b=Buffer.alloc(n);let k=0;while(k<n){const got=fs.readSync(fd,b,k,n-k,at+k);if(!got)break;k+=got;}sum.update(b.subarray(0,k));};
    take(0,Math.min(one,h.st.size));if(h.st.size>2*one)take(h.st.size-one,one);return sum.digest('hex');}catch{return '';}finally{if(fd!=null)try{fs.closeSync(fd);}catch{}}}
const near=(B,rel)=>/^\.creator\//.test(rel)?post.fileAt(path.join(B.folder,'.creator'),rel.slice(9)):post.fileAt(B.folder,post.clean(rel)||'');   // 处理到一半的那份可能还在草稿区
async function heard(B,rel,lo,hi,deep=0){const book=washed(B),h=book.size?near(B,rel):null,x=h&&book.get(printOf(h));if(!x)return [];const out=[],f=near(B,x.src),draft=/^\.creator\//.test(x.src);
  if(deep>8||!f||x.source_print&&printOf(f)!==x.source_print||draft&&!book.has(printOf(f)))return [{rel,lo,hi,chain:[],stale:[],exact:false,m:[lo,hi],made:rel,sha:'',size:0,lost:true}];   // 原来那份不在了、换过了：说不清
  const sure=num(x.src_s)&&num(x.out_s)&&Math.abs(x.src_s-x.out_s)<.05,[a,b]=sure?[lo,hi]:[0,FAR],on=y=>({...y,made:rel,exact:y.exact&&sure,m:sure?y.m:[lo,hi]});
  if(!draft)for(const y of await trace(B,x.src,a,b))out.push(on(y));for(const y of await heard(B,x.src,a,b,deep+1))out.push(on(y));return out;}

// ---- 渲染好的一整段 ----
// 复合片段、以前导出的成片、导给别的软件截的小片：里面是渲染出来的，看不见每一帧。照里面那一集的时间线重新算一遍，处理好的画面当时是不是都换上了。
// 查不到是哪一集的、那一集后来又存过的、当时写原因照出过没处理的，都说不准，不放。项目里没有遮挡的不查
const RENDERED=/^(导出|成片|交付|归档)\/|^时间线\/处理过的素材\/复合\//i,HALF=/^时间线\/(倒放|处理过的素材\/(导工程用|剪映用))\/|^素材\/补帧\//i;
const noted=async(B,rel)=>{const h=post.fileAt(B.folder,post.clean(rel)||''),sha=h&&await post.hash(B.folder,h);return !!sha&&fs.existsSync(path.join(B.folder,'.creator','来历',sha.slice(0,16)+'.json'));};
// 导出以后又拖回素材里、改了名的也是渲染好的一整段：内容和导出、交付那几处的某一份一样；那一份删了的，大小和导出过的某一份一个字节不差。回它原来叫什么，不是的回空。
// 软件也会照原样抄用户的素材（剪映草稿、交付的素材包）：后来才抄的、同一个文件的两个名字，不算
function shelf(B){if(B.shelf)return B.shelf;const now=new Map(),past=new Map(),todo=['导出','成片','交付','时间线/处理过的素材/复合'];let n=0;
  while(todo.length){const top=todo.pop(),list=inside.list(B.folder,top);if(list.some(d=>d.file&&d.name==='draft_meta_info.json'))continue;
    for(const d of list){const rel=top+'/'+d.name;if(++n>20000)break;if(d.dir)todo.push(rel);else if(d.file&&media.kindOf(rel)&&media.kindOf(rel)!=='image'){const h=post.fileAt(B.folder,rel);if(h)(now.get(h.st.size)||now.set(h.st.size,[]).get(h.st.size)).push({rel,h});}}}
  const box=path.join(B.folder,'.creator','scratch','cut');for(const d of roots(box))if(d.dir)try{const x=JSON.parse(inside.readCapped(box,d.name+'/result.json',16<<20).text);for(const y of [x,...(Array.isArray(x.more)?x.more:[])])if(obj(y)&&obj(y.stamp)&&Number(y.stamp.size)>0)past.set(Number(y.stamp.size),{file:String(y.file||''),dir:d.name,from:obj(x.range)&&num(x.range.from)?x.range.from:0});}catch{}
  return B.shelf={now,past};}
async function rendered(B,rel){if(RENDERED.test(rel))return rel;const h=post.fileAt(B.folder,post.clean(rel)||'');if(!h)return '';const {now,past}=shelf(B);
  for(const o of now.get(h.st.size)||[]){if(o.h.st.ino===h.st.ino&&o.h.st.dev===h.st.dev||o.h.st.birthtimeMs>h.st.birthtimeMs)continue;if(await post.hash(B.folder,o.h)===await post.hash(B.folder,h))return o.rel;}
  if(past.has(h.st.size))return past.get(h.st.size).file||'导出/'+path.posix.basename(rel);
  const was=told(B,h);return was==='坏'?'导出/'+path.posix.basename(rel):was&&!was.rough?was.file:'';}
// 做它的时候时间线是什么样。成员导出时存了一份（.creator/scratch/cut/<编号>/timeline.json），照那一份；没存的照那一集现在的，那以后又存过的对不准（late）。
// 回 {doc, name 哪一集, done 什么时候做好的, from 它的第 0 秒是时间线第几秒, sure 秒数对不对得上}，查不到是哪一集的回 null
async function played(B,rel,was){const folder=B.folder,h=post.fileAt(folder,post.clean(rel)||'');if(!h)return null;const first=was===rel?h:post.fileAt(folder,was),done=Math.min(h.st.mtimeMs,first?first.st.mtimeMs:Infinity),old=shelf(B).past.get(h.st.size),
    read=(dir,file)=>{try{const d=JSON.parse(inside.readCapped(dir,file,64<<20).text.replace(/^\uFEFF/,''));return d&&d.format===M.FORMAT&&Array.isArray(d.tracks)?M.normalize(d).doc:null;}catch{return null;}};
  if(old){const dir=path.join(folder,'.creator','scratch','cut',old.dir),doc=read(dir,'timeline.json');let name='';try{name=path.posix.basename(String(JSON.parse(inside.readCapped(dir,'request.json',16<<20).text).file||''),'.json');}catch{}if(doc)return {doc,name,done,from:old.from,sure:true,late:false};}
  const name=insideOf(B,rel)||episodeOf(folder,was),at=name&&inside.stat(folder,'时间线/'+name+'.json'),doc=at&&read(folder,'时间线/'+name+'.json');if(!doc)return null;
  const p=await post.probe(h);return {doc,name,done,from:0,sure:!!p&&p.duration!=null&&Math.abs(p.duration-M.duration(doc))<.2,late:at.st.mtimeMs>done+2000};}
// 导出的成片、倒放的副本，它的第 a 到 b 秒放的是哪份素材的第几秒：[{rel, lo, hi, loose 说不出是第几秒、整份都算}]。
// 不是这一种的回 null；导出过、可是查不到是哪一集的回「说不清」。被上面的画面整个盖住的不算
async function under(B,rel,a,b,sound){if(media.kindOf(rel)==='image'||/^后期\//i.test(rel))return null;const r=turnedOf(B).get(keyOf(rel));
  if(r){const end=r.from+r.len,sure=r.tight===M.TIGHT;return [{rel:r.rel,lo:sure?Math.max(0,end-b):0,hi:sure?end-a:FAR,...(sure?{}:{loose:true})}];}
  const was=await rendered(B,rel);if(!was||await noted(B,rel))return null;const p=await played(B,rel,was);if(!p)return was===rel&&!/^导出\//.test(rel)?null:'说不清';
  const doc=shown(p.doc,B.pieces,true),top=L.hidden(doc),fd=1/(doc.canvas.fps||30),out=[],loose=!p.sure||p.late;
  for(const c of guard().parts(doc,{})){if(c.silent&&!sound)continue;if(loose){if(!out.some(y=>y.rel===c.media))out.push({rel:c.media,lo:0,hi:FAR,loose:true});continue;}
    const s=Math.max(a+p.from,c.start),e=Math.min(b+p.from,c.end),k=c.speed*1;if(e-s<=1e-3)continue;
    for(const [x,y] of c.silent||sound?[[s,e]]:L.minus([[s,e]],top.filter(o=>o.lane>c.lane).map(o=>[o.a,o.b]))){const [lo,hi]=c.freeze?[c.lo,c.lo+.001]:c.reverse?[c.hi-(y-c.start)*k-fd*k,c.hi-(x-c.start)*k+fd*k]:[c.lo+(x-c.start)*k-fd*k,c.lo+(y-c.start)*k+fd*k];
      out.push({rel:c.media,lo:Math.max(0,lo),hi});}}
  return out;}
// 动画、生成的画面里用没用到打码以前的，没有记录就看不出来：不拦，导出时说一声
async function strange(B,rel){if(!/^(动画|生成)\//i.test(rel)||!B.any.length&&!B.rows.some(b=>b.hide))return false;const h=post.fileAt(B.folder,post.clean(rel)||'');if(!h||fs.existsSync(h.abs+'.json'))return false;
  const sha=await post.hash(B.folder,h);return !(media.kindOf(rel)==='image'?!!sha&&picNotes(B.folder,sha).length:await noted(B,rel));}
// 回 null 没有要说的，不然回 {ban, say 说哪一句：murky 说不清来历、baked 当时没遮上、late 里面那一集后来又存过}
async function cooked(B,x,eye){const rel=x.rel;if(media.kindOf(rel)==='image')return null;const ban=(eye?B.any:B.any.filter(a=>a.sound))[0]||B.rows.find(b=>b.hide&&(eye||b.sound));if(!ban)return null;const half=HALF.test(rel),was=half?'':await rendered(B,rel);if(!half&&!was)return null;
  const no={ban:{part:'made',...ban,hide:true},say:'murky'};if(await noted(B,rel)||half&&turnedOf(B).has(keyOf(rel)))return null;if(half)return no;
  const key=[keyOf(rel),eye?'':'声',x.chain.join(),x.lo.toFixed(3),x.hi.toFixed(3)].join('\n');if(B.cooked.has(key))return B.cooked.get(key);if(B.cooking.has(keyOf(rel)))return no;   // 一层套一层又绕回自己的：说不清
  B.cooking.add(keyOf(rel));try{const got=await baked(B,x,was,eye,no);B.cooked.set(key,got);return got;}finally{B.cooking.delete(keyOf(rel));}}
async function baked(B,x,was,eye,no){const folder=B.folder,p=await played(B,x.rel,was);if(!p)return no;const say=(ban,word)=>({ban,say:word||'baked'}),done=p.done;if(p.late)return say(no.ban,'late');if(rawOnce(B,was,p.name,done))return say(no.ban);
  // 和出片走同一条路：点过「用」的换上，转场往外多取的也算。换不上的，下面数得出来。只看用到的那几秒，前后各放宽一秒
  const doc=p.doc,fill=M.fillOf(doc.canvas),[a,b]=p.sure?[x.lo+p.from-1,x.hi+p.from+1]:[-FAR,FAR],pics=guard().parts(shown(doc,B.pieces,true),{}).filter(c=>c.end>a&&c.start<b).map(c=>({media:c.media,from:c.lo,to:Math.max(c.hi,c.lo+.001),eye:eye&&!c.silent,post:c.post}));if(fill&&fill.media)pics.push({media:fill.media,from:0,to:FAR,eye});
  for(const c of pics){if(!c.eye&&!B.rows.some(b=>b.hide&&b.sound)&&!B.any.some(a=>a.sound))continue;
    // x.chain：在这条成片上又做过的那几件，已经在画面里了
    const h=(await within(folder,B,c.media,c.from,c.to,{picture:c.eye})).find(h=>h.ban.hide&&(h.murky||!x.chain.includes(h.ban.id)));if(h)return say(h.ban,h.murky);
    // 里面用着的每一件，渲染的时候就得是现在这个样子：那以后又重做过、才点「用」的，渲染时放的是别的
    const ids=new Set((await trace(B,c.media,c.from,c.to)).flatMap(y=>y.chain));if(c.post)ids.add(c.post);
    for(const id of ids){const s=B.jobs.get(id),row=B.rows.find(b=>b.id===id&&b.hide);if(!s||!s.hide&&!s.auto)continue;if(!s.filmHit||!(s.filmHit.st.mtimeMs<=done)||id===c.post&&!(s.dec&&Date.parse(s.dec.at)<=done))return say(row||no.ban);}}
  return null;}
// 里面是哪一集：复合片段自己写着，没写的照文件名认
function insideOf(B,rel){const key=keyOf(rel);for(const t of obj(B.doc)&&Array.isArray(B.doc.tracks)?B.doc.tracks:[])for(const c of Array.isArray(t&&t.clips)?t.clips:[])if(c&&typeof c.compound==='string'&&typeof c.media==='string'&&keyOf(c.media)===key&&inside.stat(B.folder,'时间线/'+c.compound+'.json'))return c.compound;return episodeOf(B.folder,rel);}
// 渲染以前最后一次出这一集，是不是写了原因、照出了没处理的画面（post-guard.cjs 的 note）
function rawOnce(B,rel,name,done){if(!B.kept){B.kept=[];try{for(const l of fs.readFileSync(path.join(post.userDir(),'后期决定',post.projectKey(B.folder),'用了没处理过的.jsonl'),'utf8').split(/\r?\n/)){let x=null;try{x=JSON.parse(l);}catch{}if(obj(x)&&Array.isArray(x.rows)&&num(x.at))B.kept.push(x);}}catch{}}
  const mine=B.kept.filter(x=>x.at*1000<=done+60000&&(typeof x.file==='string'&&keyOf(x.file)===keyOf(rel)||!!name&&x.ep===name)),last=mine[mine.length-1];return !!last&&last.rows.length>0;}

// 这份素材的 from 到 to 秒碰到了哪几处。want.picture 为 false 时只看声音（消音、变声的那几秒，声音也不许带）。
// 回 [{from, to 它自己的第几秒, ban, x 是数到哪一层碰到的, murky 说不清里面有什么：murky、baked、late}]，对不上秒数的整段都算
async function within(folder,B,rel,from,to,want={}){const out=[];if(!B.rows.length&&!B.any.length)return out;const eye=want.picture!==false&&media.kindOf(rel)!=='audio',hi=Math.max(to,from+.001),hides=B.any.length>0||B.rows.some(b=>b.hide);
  const odd=eye&&stray(B,rel);if(odd)out.push({from,to:hi,ban:odd,murky:'murky'});
  const xs=await trace(B,rel,from,hi);if(eye&&hides)for(const x of [...xs])if(!x.lost&&media.kindOf(x.rel)==='image')xs.push(...(await pictured(B,x.rel,x.sha,from,hi)));
  if(B.rows.some(b=>b.sound)||B.any.some(a=>a.sound))for(const x of [...xs])if(!x.lost&&media.kindOf(x.rel)!=='image')xs.push(...(await heard(B,x.rel,x.lo,x.hi)).map(y=>({...y,exact:y.exact&&x.exact,m:x.exact&&y.exact?y.m.map(v=>x.m[0]+(v-x.lo)/(x.hi-x.lo)*(x.m[1]-x.m[0])):[from,hi],voice:true})));
  const seen=new Set();for(const x of xs)if(!x.lost&&!seen.has(x.rel)){const bad=await cooked(B,x,eye&&!x.voice);if(bad){seen.add(x.rel);out.push({from,to:hi,ban:bad.ban,murky:bad.say});}}
  for(const x of xs){const see=eye&&!x.voice;if(x.murky){const ban=B.rows.find(b=>b.hide)||B.any.map(a=>({...a,hide:true,part:'made'}))[0];if(ban)out.push({from,to:hi,ban,x,murky:'murky'});continue;}
    for(const a of B.any)if((see||a.sound)&&!x.chain.includes(a.id))out.push({from,to:hi,ban:{...a,hide:true,part:'made'},x});
    for(const b of B.rows){if(!see&&!b.sound)continue;if(!b.hide&&(x.made||/(^|\/)人物层\.[^/]+$/.test(rel)))continue;   // 调色这类不带着，不会露出什么：另外做出来的新文件不看
      const lap=x.lost||L.touch(x,b.from,b.to,b.fd);if(!lap||!x.lost&&!await same(B,x,b.base)||carries(B,x.chain,b))continue;if(x.lost){const [p,q]=[Math.max(from,Math.min(...x.m)),Math.min(hi,Math.max(...x.m))];if(q>p)out.push({from:p,to:q,ban:b,x});continue;}
      if(!x.exact){out.push({from,to:hi,ban:b,x});continue;}const on=v=>x.m[0]+(v-x.lo)/(x.hi-x.lo)*(x.m[1]-x.m[0]),p=on(lap[0]),q=on(lap[1]);out.push({from:Math.max(from,Math.min(p,q)),to:Math.min(hi,Math.max(p,q)),ban:b,x});}}
  return out.sort((a,b)=>a.from-b.from||a.to-b.to);}

// 导出的成片是哪一集的：名字去掉后面的编号，有同名的一集才算
function episodeOf(folder,rel){const stem=path.posix.basename(rel).replace(/\.[^.]+$/,'');for(const n of [stem,stem.replace(/[_ (（-]*\d+[)）]?$/,''),stem.replace(/_.*$/,'')])if(n&&inside.stat(folder,'时间线/'+n+'.json'))return n;return '';}

// ---- 查账 ----
// 一个视频文件里真有什么：{times 每一帧的时刻, picture, sound, long, veiled 里面还有放不出来的画面：封面图、第二路镜头，剪短时只藏起来、没有真删掉的几帧}。读不出给 null
async function inBox(abs){const r=await media.run(['-v','error','-show_entries','packet=stream_index,pts_time,flags:stream=index,codec_type,duration,nb_frames:format=duration','-of','json',abs],{exe:media.ffprobe(),max:512e6}).promise;
  let j=null;try{j=JSON.parse(r.out.toString('utf8'));}catch{}if(r.code!==0||!j||!Array.isArray(j.streams))return null;const v=j.streams.find(s=>s.codec_type==='video'),a=j.streams.find(s=>s.codec_type==='audio');
  const all=v?(j.packets||[]).filter(p=>p.stream_index===v.index):[],shown=all.filter(p=>!/D/.test(p.flags||''));
  return {picture:!!v,sound:!!a,long:Math.max(0,...j.streams.map(s=>Number(s.duration)||0)),times:shown.map(p=>Number(p.pts_time)),veiled:j.streams.filter(s=>s.codec_type==='video').length>1||all.length>shown.length||Number(v&&v.nb_frames)>all.length};}
const veiled=async abs=>{const box=await inBox(abs);return !box||box.veiled;};
// 账里每一笔：{file 包里的名字, abs 要装进去的是哪个文件, rel 出自哪份素材, from, to 它的第几秒到第几秒, picture, sound, whole 是不是整条, clean 去掉了看不见的字的图}；names 给了就再对一遍要装的名字，一个不能多。
// 截的那一边算错了起止、滤镜没卡住、多带了一帧，都在这里拦下：秒数照小片里真有的帧重新算，不用账上写的「到第几秒」
async function audit(folder,B,ledger,names){
  if(B.unread.length)throw held(SAY.unread(B.unread[0].split('/').pop()));
  const seen=new Set(ledger.map(r=>r&&r.file));if(seen.size!==ledger.length)throw held(SAY.stranger('同名的两份'));if(names)for(const n of names)if(!seen.has(n))throw held(SAY.stranger(n));
  const bad=(r,a,b)=>held(SAY.leak(String(r.rel).split('/').pop(),round(a),round(b)),[{file:r.file,rel:r.rel,from:round(a),to:round(b)}]);
  for(const r of ledger){const own=typeof r.rel==='string'&&post.fileAt(folder,post.clean(r.rel)||''),kind=own?media.kindOf(r.rel):null;if(!own||typeof r.abs!=='string'||!fs.existsSync(r.abs))throw held(SAY.stranger(r.file));
    if(/\.cube$/i.test(r.rel)&&/\.cube$/i.test(r.file))continue;if(!kind)throw held(SAY.stranger(r.file));
    if(r.clean){const pure=kind==='image'&&clean.image(fs.readFileSync(own.abs));if(!pure||!pure.equals(fs.readFileSync(r.abs)))throw held(SAY.stranger(r.file));const [hit]=await within(folder,B,r.rel,0,FAR,{picture:true});if(hit)throw bad(r,hit.from,hit.to);continue;}   // 去掉看不见的字的图：别的一个字节不许变
    if(r.whole){if(path.resolve(r.abs)!==path.resolve(own.abs))throw held(SAY.stranger(r.file));   // 整条带的：素材从头到尾，画面、声音都算
      const [hit]=await within(folder,B,r.rel,0,FAR,{picture:kind!=='audio',sound:true});if(hit)throw bad(r,hit.from,Math.min(hit.to,FAR));
      if(kind==='video'&&(await trace(B,r.rel,0,.1)).some(x=>x.chain.length)&&await veiled(r.abs))throw held(SAY.stranger(r.file));continue;}   // 处理好的成片里还藏着放不出来的画面，不能原样带
    if(path.resolve(r.abs)===path.resolve(own.abs)||!num(r.from)||!num(r.to)||r.to<=r.from)throw held(SAY.stranger(r.file));
    const box=await inBox(r.abs);if(!box||box.veiled||box.picture!==!!r.picture||box.sound&&!r.sound||box.picture&&(!box.times.length||!box.times.every(Number.isFinite))||box.long>r.to-r.from+1)throw held(SAY.stranger(r.file));
    if(box.picture){const at=box.times.map(t=>r.from+t).sort((a,b)=>a-b),hits=await within(folder,B,r.rel,Math.max(0,at[0]-1),at[at.length-1]+1,{picture:true,sound:!!r.sound});
      for(const h of hits){const eps=Math.min(.002,(h.ban.fd||.04)/4),t=at.find(t=>t>=h.from-eps&&t<h.to-eps);if(t!==undefined)throw bad(r,t,Math.min(h.to,at[at.length-1]));}}
    if(box.sound)for(const h of await within(folder,B,r.rel,Math.max(0,r.from),r.to,{picture:false,sound:true}))if(Math.min(h.to,r.to)-Math.max(h.from,r.from)>.02)throw bad(r,h.from,h.to);}
  return true;}

module.exports={bans,within,audit,carries,trace,veiled,strange,told,held,SAY,FAR};
