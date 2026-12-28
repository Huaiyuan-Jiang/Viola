// 时间线读「视频后期」做完的片段（主进程，只读）：项目 后期/ 下每件认得出的活一项，说清哪段要换成修过的、哪段不换、为什么。
// 后期的文件格式见 plugins/post/README.md：用户的决定只认用户文件夹里那份（post.cjs 的 decisions），项目里的「你的决定.json」是副本、AI 也写得到，不认；
// 四条同时成立才换（决定是「用」、成片指纹对、活.json 原样字节的指纹对、原片指纹对）；output 只能是 后期/<编号>/成片.mp4；
// 在上一件成片上接着做的（链条）每一件都要成立，换进去的是最后那件；同一段原片有两件都要用时照实报冲突，都不换，不替用户挑。
// 原片被挪走、改了名：按内容把它认回来（见下面 locate）；认不回来的，出片前由 post-guard.cjs 拦下。
// 每一次读都经 inside.cjs（按真实路径还在项目里才读）。sha256 在工作线程里算（原片几个 GB，主线程同时在给界面回话），
// 按「真实路径、大小、修改时间」记住，没变不重算；ffprobe 经 media.cjs 的 run 起（工作线程里起、不弹窗口），结果同样按文件记住。
const {Worker}=require('node:worker_threads');const crypto=require('node:crypto');const path=require('node:path');const fs=require('node:fs');
const inside=require('./../inside.cjs');const media=require('./media.cjs');const {isVideo}=require('./../review.cjs');
const ID=/^(\d{3,})(?:_(.+))?$/;const SAME='不变';
// 秒数只抹掉浮点尾巴，不按微秒四舍五入：ffmpeg 输入 -ss 落在「时间不早于它的第一帧」，按微秒比，多出 1 微秒就晚一帧；
// 它读秒数只认到微秒、后面截掉，所以多给几位是安全的
const r9=x=>Math.round(x*1e9)/1e9;
const obj=v=>!!v&&typeof v==='object'&&!Array.isArray(v);const num=v=>typeof v==='number'&&Number.isFinite(v);
const hex=v=>typeof v==='string'&&/^[0-9a-f]{64}$/i.test(v);const word=v=>typeof v==='string'&&!!v.trim();

// 记录里写的路径：只认相对项目文件夹的写法。绝对路径、盘符、..、点开头的段一律不认（不认就当这件活不存在）。
function clean(rel){if(typeof rel!=='string'||/^[\\/]/.test(rel)||rel.includes(':'))return null;const p=inside.parts(rel);return p?p.join('/'):null;}
const keyOf=rel=>rel.toLowerCase();
// 读 JSON：可能带 BOM（utf-8-sig），坏了给 null
function json(text){try{return JSON.parse(String(text).replace(/^\uFEFF/,''));}catch{return null;}}
function fpsOf(v){if(num(v)&&v>0)return v;const m=/^\s*(\d+(?:\.\d+)?)\s*(?:\/\s*(\d+(?:\.\d+)?))?\s*$/.exec(String(v||''));if(!m)return null;const f=Number(m[1])/(m[2]?Number(m[2]):1);return Number.isFinite(f)&&f>0?f:null;}
// 要处理的是哪几秒，按帧自己的时间；没记的给 null。以前的版本碰到不从 0 起的文件（摄像机的 ts 常从 1.4 秒起），把从头数的秒直接当成帧的时间，多半整段做早了，
// 后面少了一截；也可能当时自己把那一截加上了，本来就对，分不清。没有 from_head 的，照做早了的换回来，skew 记着：重做以后，旧的多遮的那一截还留着（scan 的 yields），现在遮着的一秒不丢。没写起止、照文件头尾填的一定对，不动。和 checker.py 的 asked_of 同一套
function askedOf(s,r){const q=r.asked,start=num(s.start)?s.start:0,long=num(s.duration)?s.duration:0;if(!Array.isArray(q)||q.length!==2||!q.every(num))return {asked:null};
  if(start<=.1||r.from_head)return {asked:q};const at=[Math.abs(q[0]-start)<=.002?q[0]:q[0]+start,long&&q[1]>=start+long-.02?q[1]:q[1]+start];return {asked:at,skew:at[0]!==q[0]||at[1]!==q[1]};}
// 活.json：缺字段、version 不是 1、kind 不对、路径写到项目外，都给 null（当这件活不存在）
function readJob(text){
  const j=json(text);if(!obj(j)||j.kind!=='creator.post'||j.version!==1)return null;
  const s=j.source,r=j.range,i=j.intent;if(!obj(s)||!obj(r)||!obj(i)||!obj(i.time)||!obj(i.sound))return null;
  const src=clean(s.file),out=clean(j.output);
  if(!src||!out||!hex(s.sha256)||!num(r.first)||!Number.isInteger(r.frames)||r.frames<=0||!num(r.frame_dur)||r.frame_dur<=0||!word(i.time.mode)||!word(i.sound.mode))return null;
  return {specSha:crypto.createHash('sha256').update(Buffer.from(text,'utf8')).digest('hex'),src,out,srcSha:s.sha256.toLowerCase(),srcSize:num(s.size)&&s.size>0?s.size:null,first:r.first,frames:r.frames,fill:num(r.fill),fd:r.frame_dur,fps:fpsOf(s.fps),time:i.time.mode,sound:i.sound.mode,redo:(Array.isArray(j.redo)?j.redo:[j.redo]).filter(word).slice(0,64),took:obj(j.took)?j.took:{},auto:j.auto===true,carried:obj(j.carried)&&obj(j.carried.took)?{base:String(j.carried.base||''),took:j.carried.took}:null,made:Date.parse(j.created),boxes:(Array.isArray(i.boxes)?i.boxes:[]).filter(b=>Array.isArray(b)&&b.length===4&&b.every(num)),
    tip:freezeTip(j),...askedOf(s,r),until:num(s.start)&&num(s.duration)&&s.duration>0?s.start+s.duration:null};   // asked 要处理的是哪几秒，until 原片到第几秒为止
}
// 一份决定认得出才算：kind、version 对，state 是「用」或「退回」，三个指纹都是 64 位十六进制（和 post.cjs 的 cleanDecision 一样）
function readDecision(j){
  if(typeof j==='string')j=json(j);if(!obj(j)||j.kind!=='creator.post.decision'||j.version!==1||(j.state!=='用'&&j.state!=='退回'))return null;
  if(!hex(j.output_sha256)||!hex(j.spec_sha256)||!hex(j.source_sha256))return null;
  return {state:j.state,outSha:j.output_sha256.toLowerCase(),specSha:j.spec_sha256.toLowerCase(),srcSha:j.source_sha256.toLowerCase()};
}
// 用户的决定只经后期页的储存接口读取。
function postLine(){return require('../post.cjs');}
const {keyOf:projectKey,userDir}=require('../post-store.cjs');
function decisions(folder){return postLine().decisions(folder);}
// 两段在同一份原片上撞了：重叠超过半帧才算（首尾正好接上不算）
function overlap(a,b){return a.media.toLowerCase()===b.media.toLowerCase()&&Math.min(a.from+a.duration,b.from+b.duration)-Math.max(a.from,b.from)>Math.min(a.frame_dur,b.frame_dur)/2;}
// 链条往下找一层：成片第 k 帧对应上一件的第 k 帧。first 是这一件的第一帧在上一件成片里的显示时间，vstart 是上一件成片第一帧的显示时间。
// 给出在上一件里从第几帧开始；不在上一件成片的帧范围里给 null
function step(first,frames,vstart,prev){const k=Math.round((first-vstart)/prev.fd);return k>=0&&k+frames<=prev.frames?k:null;}

// ffprobe 和 ffmpeg 在同一个文件夹，文件名把 ffmpeg 换成 ffprobe；那里没有就用 PATH 上的
function ffprobe(){return media.ffprobe();}   // 和导出同一个找法（media.cjs）；找不到回 null，media.run 不起程序、回没找到，这里记成 missing
// 同一时刻最多 n 个，其余排队
function limiter(n){let active=0;const waiting=[];return fn=>new Promise((ok,bad)=>{const go=()=>{active++;fn().then(ok,bad).finally(()=>{active--;const x=waiting.shift();if(x)x();});};if(active<n)go();else waiting.push(go);});}
const probeQ=limiter(2),hashQ=limiter(2);const probes=new Map(),hashes=new Map(),busy=new Map();const MAX=4000;
const keep=(m,k,v)=>{if(m.size>=MAX&&!m.has(k))m.delete(m.keys().next().value);m.set(k,v);return v;};
const stamp=hit=>hit.abs+'|'+hit.st.size+'|'+hit.st.mtimeMs;
// 片子的起始时间：start 是整个文件的起点（ffmpeg 输入 -ss、浏览器 currentTime 的 0 秒就是它；ffprobe 给不出时当 0，和 ffmpeg 一样），
// vstart 是第一帧画面的显示时间。没找到 ffprobe 给 {missing}，读不出给 {bad}；没找到不记住（装上以后下次能读）
// exact：帧距固定、一帧正好是整数个时间单位的（平常的 mp4、mov），帧的时刻和「第一帧加几个帧长」分毫不差；slack 是导出取帧的余量（export.cjs 的 slackOf）
function probe(hit){const k=stamp(hit);if(probes.has(k))return Promise.resolve(probes.get(k));if(busy.has('p'+k))return busy.get('p'+k);
  const p=probeQ(()=>media.run(['-v','error','-show_entries','format=start_time,duration:stream=codec_type,start_time,time_base,r_frame_rate,avg_frame_rate','-of','json',hit.abs],{exe:ffprobe(),max:1e6}).promise)
    .then(r=>{const j=r.code===0?json(r.out.toString('utf8')):null;if(!obj(j))return {bad:true};
      const f=obj(j.format)?j.format:{},v=(Array.isArray(j.streams)?j.streams:[]).find(s=>obj(s)&&s.codec_type==='video');
      const start=Number.isFinite(Number(f.start_time))?Number(f.start_time):0,dur=Number(f.duration);
      const slack=v?require('./export.cjs').slackOf(v.time_base,v.r_frame_rate):0,tick=(m=>m?m[1]/m[2]:1)(/^(\d+)\/(\d+)$/.exec(String(v&&v.time_base||''))),rate=fpsOf(v&&v.r_frame_rate);
      return keep(probes,k,{slack,exact:!!rate&&v.r_frame_rate===v.avg_frame_rate&&!slack&&tick*rate<=.5,start,video:!!v,vstart:v&&Number.isFinite(Number(v.start_time))?Number(v.start_time):start,duration:Number.isFinite(dur)?dur:null});},
      e=>e&&e.code==='NOFFMPEG'?{missing:true}:{bad:true}).finally(()=>busy.delete('p'+k));
  busy.set('p'+k,p);return p;}
// 处理过的那一段，头尾是原片哪两帧交接的时候。活.json 只记第一帧的时刻和帧数；mkv、webm 的帧时刻存成整毫秒，拿「第一帧加几个帧长」当结尾，会比下一帧真正开始早大半毫秒，
// 接过去放的还是处理过的最后一帧，没遮的就露出来了。所以去片子里读那两帧自己的时刻。预览和导出都是早 slack 就算到了这一帧，这里照样减掉。
// at 是几个时刻（从文件开头数），每个回「那一帧从第几秒起放出来」；附近没有帧（片尾）、没读到的给 null，照原来的算。
// back 是各自最多往前认多少：一秒三百来帧往上的，最后做好的那一张离结尾也不到 2.4 毫秒，对到它上面，它自己就没人遮了
const seams=new Map();
async function seamsOf(hit,P,at,back=[]){if(P.exact)return at.map(()=>null);const key=stamp(hit)+'|'+at.map(r9).join(',')+'|'+back.map(r9).join(',');if(seams.has(key))return seams.get(key);
  let got=at.map(()=>null);
  for(const far of [.5,30]){const need=at.filter((x,i)=>got[i]==null);
    const r=await probeQ(()=>media.run(['-v','error','-select_streams','v:0','-read_intervals',need.map(x=>(Math.max(0,x-far)+P.start).toFixed(6)+'%'+(x+1+P.start).toFixed(6)).join(','),'-show_entries','packet=pts_time','-of','csv=p=0',hit.abs],{exe:ffprobe(),max:2e7}).promise).catch(()=>null);
    if(!r||r.code!==0)return got;
    const pts=r.out.toString('utf8').split(/[\s,]+/).filter(Boolean).map(Number).filter(Number.isFinite);
    got=got.map((v,i)=>{if(v!=null)return v;const x=at[i]+P.start,n=pts.reduce((a,b)=>b>=x-(back[i]??1)&&Math.abs(b-x)<Math.abs(a-x)?b:a,Infinity);return Math.abs(n-x)<=2.4e-3?r9(n-P.slack-P.start):null;});
    if(got.every(v=>v!=null))break;}
  return keep(seams,key,got);}
// 工作线程算 sha256：在线程里再经 inside 看一次路径再读，读完再看一次大小和修改时间，中途变了就不记住
const HASHER=`const {workerData:w,parentPort}=require('node:worker_threads');const crypto=require('node:crypto');const inside=require(w.inside);
(async()=>{const a=inside.stat(w.folder,w.rel);if(!a||!a.st.isFile())return parentPort.postMessage({sha:null});
const h=crypto.createHash('sha256');for await(const b of inside.stream(a,0,Infinity))h.update(b);
const z=inside.stat(w.folder,w.rel);parentPort.postMessage({sha:h.digest('hex'),abs:a.abs,size:a.st.size,mtimeMs:a.st.mtimeMs,
  ctimeMs:a.st.ctimeMs,ino:String(a.st.ino),same:!!z&&z.abs===a.abs&&z.st.size===a.st.size&&z.st.mtimeMs===a.st.mtimeMs&&z.st.ctimeMs===a.st.ctimeMs});})().catch(e=>parentPort.postMessage({sha:null,error:String(e&&e.message||e)}));`;
const INSIDE=path.join(__dirname,'..','inside.cjs');
function hash(folder,hit){const c=hashes.get(hit.abs);if(c&&c.size===hit.st.size&&c.mtimeMs===hit.st.mtimeMs&&c.ctimeMs===hit.st.ctimeMs&&c.ino===String(hit.st.ino))return Promise.resolve(c.sha);
  const k='h'+stamp(hit);if(busy.has(k))return busy.get(k);
  const p=hashQ(()=>new Promise(ok=>{let done=false;const w=new Worker(HASHER,{eval:true,workerData:{inside:INSIDE,folder,rel:hit.rel}});
      w.on('message',m=>{done=true;if(m.sha&&m.same)keep(hashes,m.abs,{size:m.size,mtimeMs:m.mtimeMs,ctimeMs:m.ctimeMs,ino:m.ino,sha:m.sha});ok(m.sha||null);});
      w.on('error',()=>{if(!done){done=true;ok(null);}});w.on('exit',()=>{if(!done){done=true;ok(null);}});}))
    .finally(()=>busy.delete(k));
  busy.set(k,p);return p;}
function fileAt(folder,rel){try{const h=inside.stat(folder,rel);return h&&h.st.isFile()?h:null;}catch{return null;}}
function readSmall(folder,rel,max){try{const r=inside.readCapped(folder,rel,max);return r&&typeof r.text==='string'?r.text:null;}catch{return null;}}

// ---- 做好的最后一张画面，在素材里放到什么时候 ----
// 手机视频、录屏的帧间隔不匀：拿「每秒几帧」推，码收早了，下一帧还没来，放着的还是上一张没遮的。所以去素材里读下一帧真正出来的那一刻。
// 不看两个帧率一样就当它匀：晚来一帧、后面又赶上的，两个数照样一样。asks 是 [{t 最后做好的那一帧的时刻, near 差多少以内算到了}]，时刻都从文件开头数。
// 每个回下一帧从第几秒起放出来（预览和导出都早 slack 就算到了，这里照样减掉），后面再没有帧的给 Infinity，读不出来的给 null。读过的记着
const nexts=new Map();
async function nextFrames(hit,P,asks){const key=a=>stamp(hit)+'|'+r9(a.t)+'|'+r9(a.near),got=asks.map(a=>nexts.get(key(a)));
  // 一次读几个窗口：跳到 from 前面最近的关键帧读起，读到晚过 to 的那一包停
  const read=async wins=>{const r=await probeQ(()=>media.run(['-v','error','-select_streams','v:0','-read_intervals',wins.map(([a,b])=>(Math.max(0,a)+P.start).toFixed(6)+'%'+(b+P.start).toFixed(6)).join(','),'-show_entries','packet=pts_time,dts_time,flags','-of','json',hit.abs],{exe:ffprobe(),max:5e7}).promise).catch(()=>null),j=r&&r.code===0?json(r.out.toString('utf8')):null;
    return obj(j)&&Array.isArray(j.packets)?j.packets.filter(x=>!/D/.test(x.flags||'')).map(x=>Number(x.pts_time??x.dts_time)-P.start).filter(Number.isFinite).sort((a,b)=>a-b):null;};
  // 那一刻放着的是哪一帧，再往后数一帧。to 以后的不算数：排在后面的包里可能还有该先放的
  const look=(list,a,to)=>{const now=list.filter(x=>x<=a.t+a.near).pop(),then=now===undefined?undefined:list.find(x=>x>now+1e-6&&x<to);return [now,then];};
  const left=asks.map((a,i)=>i).filter(i=>got[i]===undefined);
  if(left.length){const list=await read(left.map(i=>[asks[i].t-1,asks[i].t+1]));if(!list)return got.map(x=>x===undefined?null:x);
    for(const i of left){const a=asks[i],[now,then]=look(list,a,a.t+1);if(then!==undefined&&now>=a.t-1)got[i]=then;}}
  // 停得久的：那一帧、下一帧不在这前后一秒里，单独往外找
  for(const i of left.filter(i=>got[i]===undefined)){const a=asks[i];let back=1,ahead=8;got[i]=null;
    for(let n=0;n<8;n++){const to=a.t+ahead,list=await read([[a.t-back,to]]);if(!list)break;const [now,then]=look(list,a,to);
      if(now===undefined){if(back>a.t)break;back*=30;continue;}if(then!==undefined){got[i]=then;break;}
      if(P.duration!=null?to>P.duration+1:ahead>1e6){got[i]=Infinity;break;}ahead*=30;}}
  return got.map((x,i)=>x==null?null:keep(nexts,key(asks[i]),x)).map(x=>Number.isFinite(x)?r9(x-(P.slack||0)):x);}
// 几件处理过的，各自最后那张画面在素材里停到第几秒；停得不比做好的那几秒久、读不出来的给 0。换画面（scan）和出片前那一道（post-guard.cjs）都问这里。
// list 是 [{end 做到素材第几秒, fd 帧长, hide 是不是遮挡, hold 片尾那一小截已经顶上了}]。不是遮挡的（加字、调色）停得久了不跟着拉长，照用户要的那一刻收
async function lasting(hit,P,list){
  // 最后做好的是哪一帧，照插件挑帧时的宽窄认（main.py 的 lay_out、工具包的 _select）：一帧对一帧的差不过百分之二帧；补过帧的、时刻按毫秒存的，差 1.2 毫秒以内
  const got=await nextFrames(hit,P,list.map(x=>({t:r9(x.end-x.fd),near:Math.max(1.2e-3,.0201*x.fd)})));
  return list.map((x,i)=>{const to=got[i]===Infinity?x.hold?0:P.duration||0:got[i]||0;return to>x.end+2e-6&&(x.hide||to<=x.end+.1)?r9(to):0;});}

// ---- 原片被挪走、改了名：按内容认回来 ----
// 活.json 写的是做的时候原片在哪，用户点「用」时又记下了它的指纹，改不得。所以原处没有了（或者换成了别的文件），就去时间线用到的素材和 素材/ 里找：
// 先比大小，一样大的才算指纹，算过的 hash 记着；指纹和记录的一样才认。内容一样的不止一份时，看时间线的旧备份和改动记录：同一个片段原来用的就是这份原片，现在用的那份准是它；
// 原来就和它并排放着的另一份准不是。分不出来的都算是（guess）：宁可多换一段，不能把打过码的露出来。
const uses=new Map();
// 一份时间线里哪个片段用了哪份素材（clips：[[片段编号, 素材]]），软件替它挪过哪些素材（moves：plugins/assets/manage.py 写进 changes 的那两种句子）。文件没变就不重读
function usesOf(folder,rel){const h=fileAt(folder,rel);if(!h)return {clips:[],moves:[]};const v=stamp(h)+'|'+h.st.ctimeMs,c=uses.get(h.abs);if(c&&c.v===v)return c;
  const d=json(readSmall(folder,rel,64<<20)),clips=[],moves=[];
  for(const t of obj(d)&&Array.isArray(d.tracks)?d.tracks:[])for(const x of obj(t)&&Array.isArray(t.clips)?t.clips:[])if(obj(x)&&word(x.media))clips.push([String(x.id),x.media]);
  for(const x of obj(d)&&Array.isArray(d.changes)?d.changes:[])if(obj(x)&&x.by==='素材管理'&&word(x.what)){
    const g=/^素材挪进分组 (.+)$/.exec(x.what),r=/^素材改名 (.+) → (.+)$/.exec(x.what);if(g||r)moves.push({at:String(x.at||''),from:r?r[1]:null,to:g?g[1]:r[2]});}
  return keep(uses,h.abs,{v,clips,moves});}
// 照改动记录往下推：这份素材挪过以后可能在哪几处（归组那句只写了分组，没写是哪几份，所以原来的位置也留着）
function trail(src,moves){const out=[src];
  for(const m of moves)for(const p of [...out]){const to=!m.from?m.to+'/'+path.posix.basename(p):keyOf(p)===keyOf(m.from)?m.to:keyOf(p).startsWith(keyOf(m.from)+'/')?m.to+p.slice(m.from.length):null;
    if(to&&!out.includes(to)&&out.length<200)out.push(to);}
  return out;}
// 每一集现在用了哪些素材（now），和它以前的每一份备份用的（was）；before 是软件每次改名、归组以前存的那一份，stamp 是哪一秒存的（同一秒里改两次，后一份盖掉前一份），logs 是这一集改过名的每一笔，照先后排；moved：软件替这个项目挪过素材没有。用到才读，读过的这一次不再读
function history(folder){const files=dir=>inside.list(folder,dir).filter(x=>x.file&&/\.json$/i.test(x.name)).map(x=>x.name),old=files('时间线/备份');let eps=null;
  return {moved:old.some(b=>b.includes('_素材改名前_')),async eps(){if(eps)return eps;const out=[];
    for(const n of files('时间线')){const name=n.slice(0,-5),was=[],before=[],logs=new Map();const log=l=>{for(const m of l)logs.set(m.at+'|'+m.from+'|'+m.to,m);};
      for(const b of [...old].sort())if(b.startsWith(name+'_')){await yieldNow();const u=usesOf(folder,'时间线/备份/'+b);was.push(u.clips);log(u.moves);const t=b.startsWith(name+'_素材改名前_')&&/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)\.json$/i.exec(b.slice(name.length+7));if(t)before.push({...u,stamp:+new Date(t[1],t[2]-1,t[3],t[4],t[5],t[6])});}
      const now=usesOf(folder,'时间线/'+n);log(now.moves);out.push({name,now:now.clips,moves:now.moves,was,before,logs:[...logs.values()].sort((a,b)=>a.at<b.at?-1:a.at>b.at?1:0)});}
    return eps=out;}};}
// 素材/ 里的每一个视频（和找时间线一样，最多 6 层、4000 个文件夹）
async function footage(folder){const out=[],queue=[['素材',0]];let n=0;
  while(queue.length&&n<4000){const [dir,deep]=queue.shift();if(++n%8===0)await yieldNow();
    for(const x of inside.list(folder,dir)){if(x.name.startsWith('.'))continue;const rel=dir+'/'+x.name;if(x.dir){if(deep<6)queue.push([rel,deep+1]);}else if(x.file&&isVideo(x.name))out.push(rel);}}
  return out;}
// 给每件点了「用」的活找原片：j.at 是原片现在的位置（可能不止一处），j.guess 是其中拿不准的，j.gone 是原处那份已经不是它了
async function locate(folder,jobs,look,past,rides=new Set()){
  for(const j of jobs){j.at=[j.src];j.guess=[];}
  // 原处写的是连到项目外面去的链接：东西还在，只是不归这个项目，照旧当没有，不去找
  const mine=jobs.filter(j=>(j.dec&&j.dec.state==='用'||rides.has(j.id))&&!/^后期\//.test(j.src)&&(look(j.src)||!fs.existsSync(path.join(folder,j.src))));let all=null;
  await Promise.all(mine.map(async j=>{const home=look(j.src);j.now=home?await hash(folder,home):'';}));
  for(const j of mine){const ok=j.now===j.srcSha;
    if(ok&&!past.moved||j.now==null)continue;   // 还在原处，也没挪过；或者眼下读不了
    const eps=await past.eps(),moves=eps.flatMap(e=>e.moves).sort((a,b)=>a.at<b.at?-1:a.at>b.at?1:0),mark=m=>{const p=clean(m);return p?keyOf(p):'';};
    // 原处还好好的，只认指名道姓的那几句（改名、同一个片段换了位置）：归组那句没写是哪几份，别把同名的另一份当成它
    const track=trail(j.src,ok?moves.filter(m=>m.from):moves),was=new Set(track.map(keyOf)),traced=new Set(track.slice(1)),beside=new Set();
    for(const e of eps){const now=new Map(e.now);for(const list of e.was){if(!list.some(([,m])=>was.has(mark(m))))continue;
      for(const [id,m] of list){const to=now.get(id);if(was.has(mark(m))){if(to&&mark(to)!==keyOf(j.src))traced.add(to);}else{beside.add(mark(m));if(to)beside.add(mark(to));}}}}
    const is=async rel=>{const p=clean(rel),h=p&&look(p);return !!h&&(!j.srcSize||h.st.size===j.srcSize)&&(await hash(folder,h))===j.srcSha;};
    const sure=[];for(const m of traced)if(await is(m))sure.push(m);
    if(ok){if(sure.length){j.at=[...sure,j.src];j.guess=[j.src];}continue;}   // 挪走以后，原来的名字上又有了一份一样的
    const rest=[];for(const m of new Set([...eps.flatMap(e=>e.now.map(x=>x[1])),...(all||(all=await footage(folder)))]))
      if(!sure.includes(m)&&!(sure.length&&beside.has(mark(m)))&&await is(m))rest.push(m);
    if(!sure.length&&!rest.length)continue;
    j.gone=!!j.now&&!sure.length;j.at=[...sure,...rest];j.guess=rest;
  }
}

// 给用户看的一句话（不换的时候）
const STATE_WHY={'没定':'还没在后期页选用不用这一版。','退回':'在后期页选了退回原片。','要重新点':'点了用这一版以后成片又重做过，要去后期页重新确认。','原片换了':'原片后来换过，这段后期对不上了，要重新做。','要求改了':'点了用这一版以后，这件活的要求（区间、框或意图）改过，要去后期页重新确认。'};
const SHORT={'没定':'还没选用','退回':'被退回了','要重新点':'成片重做过、要重新确认','原片换了':'对不上原片了','要求改了':'要求改过、要重新确认'};

// 让一下主线程：每件活要按真实路径查好几次（几十件加起来上百毫秒），隔几件让界面的回话先走
const yieldNow=()=>new Promise(r=>setImmediate(r));

// 读一件的活.json：{raw 原样的内容, j readJob 认出来的}；读不出、认不出给 null。have 是刚读过的原文，有就不再读
function readRaw(folder,dir,have){const t=typeof have==='string'?have:readSmall(folder,dir+'/活.json',1<<20),j=t==null?null:readJob(t);return j?{raw:json(t),j}:null;}
// 点了「用」的每一件管原片的哪一段，另记一份在用户文件夹里（和用户的决定放一起）：整件从项目里没了，出片前也知道哪一段该是处理过的
const NOTE='原片在哪.json';
function noteFile(folder){return path.join(userDir(),'后期决定',projectKey(folder),NOTE);}
function remembered(folder){try{const d=json(fs.readFileSync(noteFile(folder),'utf8'));return obj(d)?d:{};}catch{return {};}}
function remember(folder,jobs,times){
  try{const was=remembered(folder),now={...was};
    // 接着别的成片做的：自己的要求没变、下面哪一件的要求和记着的不一样了、又不是每一件都选用着，就留着旧的。那是用户点头时的那几秒
    const lows=j=>Object.fromEntries(j.chain.slice(0,-1).map(x=>[x.id,x.specSha])),keepOld=j=>{const o=was[j.id];return !!o&&o.spec===j.specSha&&j.chain.length>1&&!j.chain.every(x=>x.state==='用')&&JSON.stringify(o.lows)!==JSON.stringify(lows(j));};
    for(const j of jobs)if(times.has(j.id)&&!/^后期\//.test(j.chain[0].src)&&!keepOld(j))now[j.id]={id:j.id,name:j.name,src:j.chain[0].src,sha:j.chain[0].srcSha,size:j.chain[0].srcSize,from:times.get(j.id),duration:r9(j.frames*j.fd),frame:j.fd,tip:j.tip,sound:j.sound,spec:j.specSha,lows:lows(j),below:j.chain.slice(0,-1).map(x=>x.id).reverse()};
    const text=JSON.stringify(now);if(text!==JSON.stringify(was)){const f=noteFile(folder),tmp=f+'.'+process.pid+'.tmp';fs.writeFileSync(tmp,text);fs.renameSync(tmp,f);}}catch{}}

// 单独一层的人物也记一笔：它不换原片，以后整件都没了，出片前那一道不用拿它去拦。as 给 {must:true} 的是搬来的、用户刚确认的：整件没了、说不出它管哪几秒，也要停下来说
function noteLayers(folder,ids,as={layer:true}){try{const was=remembered(folder),now={...was};for(const id of ids)if(!now[id]||now[id].must&&as.layer)now[id]={id,...as};if(JSON.stringify(now)!==JSON.stringify(was)){const f=noteFile(folder),tmp=f+'.'+process.pid+'.tmp';fs.mkdirSync(path.dirname(f),{recursive:true});fs.writeFileSync(tmp,JSON.stringify(now));fs.renameSync(tmp,f);}}catch{}}
// 这件的成片：正常就是 成片.mp4；它不见了、用户又点过「用」，看看同一个文件夹里是不是给改了名（指纹要和点「用」时的一样）
async function filmOf(folder,dir,dec){const rel=dir+'/成片.mp4';if(!dec||dec.state!=='用'||fileAt(folder,rel))return rel;
  for(const x of inside.list(folder,dir))if(x.file&&isVideo(x.name)&&!x.name.startsWith('.')){const h=fileAt(folder,dir+'/'+x.name);if(h&&await hash(folder,h)===dec.output_sha256)return dir+'/'+x.name;}
  return rel;}
// 用户在窗口里选过「这段用原片」的是哪几件（剪辑页，只管时间线）：另记在用户文件夹里。时间线文件成员也写得到，光写在那里不算用户选的。
// 头一次没有这份记录（以前的版本选的，那时是整集一个开关）：时间线上写着的整集开关，只有那一件是更新以前就点过「用」的才算（那时点的没有软件给的号）；没点过的、更新以后才点的，开关可能是成员先写的，不算。一段一段写的不算：成员也写得到，搬家时用户选过的由 post-moved.cjs 带过来
function rawFile(folder){return path.join(userDir(),'后期决定',projectKey(folder),'用原片.json');}
// 一条是编号（以前的整集开关，整件都算），或者 [编号, 素材第几秒, 到第几秒]（只算那几秒）
const rawOne=x=>word(x)||Array.isArray(x)&&x.length===3&&word(x[0])&&num(x[1])&&num(x[2]);
const RAW_FAIL='这次没有记下，请检查后期决定文件能否读写，再点一次。';
function compactRaw(ids){
  const gone=new Set(ids.filter(x=>Array.isArray(x)&&x[1]===-1&&x[2]===-1).map(x=>x[0]));
  const other=new Map(),groups=new Map();
  for(const x of ids){
    if(typeof x==='string'&&gone.has(x))continue;
    if(typeof x==='string'||x[1]<0||x[2]<x[1])other.set(JSON.stringify(x),x);
    else{
      if(!groups.has(x[0]))groups.set(x[0],[]);
      groups.get(x[0]).push(x);
    }
  }
  const out=[...other.values()];
  for(const spans of groups.values()){
    let prev;
    for(const [id,a,b] of spans.sort((x,y)=>x[1]-y[1])){
      if(prev&&a<=prev[2])prev[2]=Math.max(prev[2],b);
      else out.push(prev=[id,a,b]);
    }
  }
  return out;
}
function rawOk(folder,add,forget){
  const f=rawFile(folder),lock=f+'.lock',writing=!!add?.length;
  let fd;
  const init=!fs.existsSync(f);
  try{
    if(writing||init){
      fs.mkdirSync(path.dirname(f),{recursive:true});
      try{fd=fs.openSync(lock,'wx');}catch(e){
        if(e.code!=='EEXIST'||Date.now()-fs.statSync(lock).mtimeMs<60000)throw e;
        const owner=Number(fs.readFileSync(lock,'utf8'));
        if(owner>0)try{process.kill(owner,0);throw e;}catch(err){if(err.code!=='ESRCH')throw err;}
        fs.unlinkSync(lock);fd=fs.openSync(lock,'wx');
      }
      fs.writeFileSync(fd,String(process.pid));
    }
    let ids=null;
    try{
      const d=json(fs.readFileSync(f,'utf8'));
      if(!Array.isArray(d)||!d.every(rawOne))throw Error(RAW_FAIL);
      ids=d;
    }catch(e){if(e.code!=='ENOENT')throw e;}
    if(!ids){
      const decs=decisions(folder),old=id=>decs[id]?.state==='用'&&!decs[id].no;
      ids=inside.list(folder,'时间线').filter(x=>x.file&&/\.json$/i.test(x.name)).flatMap(x=>{
        const d=json(readSmall(folder,'时间线/'+x.name,64<<20));
        return obj(d)&&Array.isArray(d.post_off)?d.post_off.filter(word).filter(old):[];
      });

    }
    if(writing||init){
      // 同一把锁里确认原来有整集开关才记撤回。首次选用不占区间名额。
      if(forget&&!ids.includes(forget))add=[];
      const had=new Set(ids.map(x=>JSON.stringify(x)));
      let all=ids.concat((add||[]).filter(rawOne).filter(x=>{const key=JSON.stringify(x);return !had.has(key)&&had.add(key);}));
      if(all.length>5000&&all.length>ids.length)all=compactRaw(all);
      if(all.length>Math.max(5000,ids.length))throw Object.assign(Error('已记满 5000 条后期决定，这次没有记下。'),{code:'FULL'});
      const text=JSON.stringify(all);
      if(text!==JSON.stringify(ids)||!fs.existsSync(f)){
        const tmp=f+'.'+crypto.randomBytes(12).toString('hex')+'.tmp';
        const handle=fs.openSync(tmp,'wx');
        try{
          try{fs.writeFileSync(handle,text);}finally{fs.closeSync(handle);}
          if(fs.readFileSync(tmp,'utf8')!==text)throw Error(RAW_FAIL);
          fs.renameSync(tmp,f);
        }finally{try{fs.unlinkSync(tmp);}catch{}}
      }
      if(fs.readFileSync(f,'utf8')!==text)throw Error(RAW_FAIL);
      ids=all;
    }
    const gone=new Set(ids.filter(x=>Array.isArray(x)&&x[1]===-1&&x[2]===-1).map(x=>x[0]));
    return ids.filter(x=>typeof x!=='string'||!gone.has(x));
  }catch(e){
    if(writing)throw e.code==='FULL'?e:Error(RAW_FAIL);
    return [];
  }finally{
    if(fd!=null){fs.closeSync(fd);try{fs.unlinkSync(lock);}catch{}}
  }
}

// 用户刚给这一件点了「用这一版」，点以前写着的整集开关不再算他选的；一段一段选过的不动。
// 不是把那一条删掉，是另记一笔 [编号, -1, -1]：以后搬家、搬回去，几个位置的合到一起（post-store.cjs 的 carry），旧的那一条又回来了也不算
function rawForget(folder,id){rawOk(folder,[[id,-1,-1]],id);}

// 用户点了「就这样用」「这段用原片」：记好了再回读一遍，没真存下来就照实说，不能窗口说记下了、下次又问
function rawKeep(folder,add){const want=(add||[]).filter(rawOne);if(want.length)rawOk(folder,want);return want.length;}

// 要处理的比做出来的长：以前的版本碰到画面停住不动的录屏、丢了几帧的监控、声音比画面长的手机视频，有几秒没做进成片，放出来是没处理过的原片。
// 回 {first, last 要管的那几秒, left 没做到的几段}，按原片自己的时间。挨着片子头尾差 0.1 秒以内的，时间线用处理好的那一帧顶上了（scan 的 hold、early），不算。和 checker.py 的 uncovered 同一套
function short(j){const from=j.first,to=j.first+j.frames*j.fd;if(!j.asked)return {first:from,last:to,want:[from,to],left:[]};
  const a=j.asked[0],b=j.until==null?j.asked[1]:Math.min(j.asked[1],j.until),first=from-a>.1+1e-6||a-from>j.fd*1.02+.002?a:from,last=b-to>(j.until!=null&&j.until-b<=.02?.1+1e-6:j.fd/2+.005)?b:to;
  const want=[first,last];if(j.skew)return {first:Math.min(from,first),last:Math.max(to,last),want,left:last>to?[[Math.max(to,first),last]]:[]};
  return {first,last,want,left:[...(from-first>1e-6?[[first,Math.min(from,last)]]:[]),...(last>to?[[Math.max(to,first),last]]:[])]};}
// 定格只在命令让出来的那一点里补。接着别的成片做的，照换底前的记录算多长，再接到原片上。
// 新单记的是从文件头数的 --to。老打码命令最多让半帧、至多 6 毫秒。自己写脚本的 post new 没有让。
function freezeTip(spec){
  const original=obj(spec.carried?.range)&&obj(spec.carried.source)?spec.carried:spec,r=original.range,s=original.source;
  const fd=r.frame_dur,end=r.first+r.frames*fd,begin=num(s.start)?s.start:0;
  if(!num(end)||!num(fd)||fd<=0)return 0;
  const easy=/^(打码|去水印|消除)( |$)/.test(spec.note||''),asked=askedOf(s,r).asked;
  const to=num(r.requested_end)?begin+r.requested_end:(asked?asked[1]:end)+(easy?Math.min(.006,fd/2):0);
  return r9(Math.max(0,Math.min(.006,fd/2,to-end)));
}
// 用户说「就这样用」的：另记一笔，照那一版的要求认，要求改过、重做过的要再问。只记话里说过的那几秒（出片前那一道、打开时的提示一处一处给），别的集用到别的几秒照样问。搬家时跟着 用原片.json 一起走
const shortKey=(id,spec)=>'没做满|'+id+'|'+String(spec||'').slice(0,16);

// 没做成的遮挡（post-undone.cjs），用户自己在后期页点了「不用遮了」：另记一笔，照那一次的要求（活.json 和 做.py）认，后来改过又没做成的要再说。和 用原片.json 一起，搬家时跟着走
const UNDONE='没做成|';
function withdrawn(folder){let d=null;try{d=json(fs.readFileSync(rawFile(folder),'utf8'));}catch{}return (Array.isArray(d)?d:[]).filter(x=>Array.isArray(x)&&typeof x[0]==='string'&&x[0].startsWith(UNDONE)).map(x=>x[0]);}
const withdraw=(folder,key)=>rawKeep(folder,[[key,0,1]]);

// 流水是几个项目合用的，编号又都从 001 起：只看这个项目的。项目是另外复制出来的，以前那几笔记在原来那个项目名下：有同一次点头（时刻、成片都一样）的，那个项目的也算。d 是用户对这一件的决定
function logOf(folder,id,d){const store=require('../post-store.cjs'),all=store.log().jobs.get(id)||[],mine=new Set([store.number(folder),require('../post-moved.cjs').numberOf(folder)].filter(Boolean)),key=e=>e.at+'|'+e.output_sha256,said=new Set(d&&d.at?[key(d)]:[]);
  for(let n=-1;n!==mine.size+said.size;){n=mine.size+said.size;for(const e of all)if(mine.has(e.number))said.add(key(e));else if(said.has(key(e)))mine.add(e.number);}
  return all.filter(e=>mine.has(e.number));}
// 做.py 写在哪、什么时候改的；码每一帧在哪：跟着走的写在 RECTS 里，别的一直是活.json 里那几个框（和插件 main.py 的 places 一样）
const scriptOf=(folder,id)=>{for(const rel of ['后期/'+id+'/做.py','.creator/scratch/后期/'+id+'/做.py']){const f=path.join(folder,rel);try{const st=fs.statSync(f);if(st.isFile())return {f,at:st.mtimeMs,size:st.size};}catch{}}return null;};
// 这件的脚本和成片对不对得上：{s 脚本, same 成片就是照它做的, again 建好以后又重跑过}。做成片时记过是哪一份脚本的（工具包 job.py 的 脚本.json）比指纹；没记过的比文件时间，再看流水里有没有过别的成片。没有脚本给 null
function scriptState(folder,j,out,d){const s=scriptOf(folder,j.id);if(!s||!j.outHit)return null;let rec=null;try{rec=json(fs.readFileSync(path.join(folder,'.creator/scratch/后期/'+j.id+'/脚本.json'),'utf8'));}catch{}
  if(obj(rec)&&rec.film===out)try{return {s,same:crypto.createHash('sha256').update(fs.readFileSync(s.f)).digest('hex')===rec.script,again:num(rec.runs)&&rec.runs>1};}catch{}
  // 用户点头的就是这一份成片，成片的时间却比点头还晚：是网盘同步、解压弄乱的，时间信不过。改看脚本里写的位置和活.json 里的框对不对得上（做活时框就是照脚本里的位置收的）
  const film=j.outHit.st.mtimeMs,muddled=!!d&&String(d.output_sha256).toLowerCase()===out&&film>Date.parse(d.at)+2000,again=logOf(folder,j.id,d).some(e=>e.output_sha256&&e.output_sha256!==out);
  return {s,same:(muddled?fits(s,j):null)??s.at<=film+1000,again};}
// 脚本里写着的位置，是不是正好就是活.json 里那几个框。给不出的（自己写的脚本，里面没有那几个数）回 null
function fits(s,j){const list=places(s,j);if(!list)return false;const all=list.filter(Array.isArray).flatMap(one=>one.filter(Boolean));
  // 去水印的框写在 delogo 里：活.json 里那份对齐成了双数，差几个像素的算一样
  if(!all.length){let text='';try{text=fs.readFileSync(s.f,'utf8');}catch{return null;}const old=[...text.matchAll(/delogo=x=(\d+):y=(\d+):w=(\d+):h=(\d+)/g)].map(m=>m.slice(1).map(Number));if(!old.length)return null;
    const near=([a,b,c,d],[x,y,w,h])=>Math.max(Math.abs(a-x),Math.abs(b-y),Math.abs(a+c-x-w),Math.abs(b+d-y-h))<=4;return j.boxes.length>0&&j.boxes.every(b=>old.some(o=>near(o,b)))&&old.every(o=>j.boxes.some(b=>near(o,b)));}
  const hull=q=>[Math.min(...q.map(b=>b[0])),Math.min(...q.map(b=>b[1])),Math.max(...q.map(b=>b[0]+b[2])),Math.max(...q.map(b=>b[1]+b[3]))],b=j.boxes.length?hull(j.boxes):null;return !!b&&hull(all).every((x,n)=>Math.abs(x-b[n])<=4);}
const tracks=new Map();
function places(s,j){const k=s.f+'|'+s.size+'|'+s.at;let got=tracks.get(k);if(got===undefined){got=null;try{const text=s.size<64<<20?fs.readFileSync(s.f,'utf8'):'RECTS =',m=/^RECTS = json\.loads\('([^']*)'\)/m.exec(text);if(m||/^RECTS\s*=/m.test(text)){got=m?json(m[1]):false;if(!Array.isArray(got)||!got.every(Array.isArray))got=false;}}catch{got=false;}keep(tracks,k,got);}   // 写着 RECTS 却读不出来的（手改坏了）：不知道遮的是哪儿，给 null
  return Array.isArray(got)?got:got===null?[...j.boxes.map(b=>({length:j.frames,every:b}))]:null;}
const boxAt=(one,k)=>one.every&&!Array.isArray(one)?one.every:one[k]||null;
const insideOf=([x,y,w,h],list)=>w>0&&h>0&&list.some(([a,b,c,d])=>a<=x&&b<=y&&a+c>=x+w&&b+d>=y+h);
// z 每一刻是不是还遮着 a 遮的地方：和插件 main.py 的 same_place 同一套。at 是这一件的第 0 帧在原片里的时间
function hides(folder,z,a,sha,decs){const Z=scriptState(folder,z,z.outHit&&sha.get(z.outHit.abs),decs[z.id]),A=scriptState(folder,a,a.outHit&&sha.get(a.outHit.abs),decs[a.id]);
  // 脚本不在了：看不出来，照建活时核过的算。脚本改过没重跑的，说的不是这份成片：旧的那件改过，说不准它遮的是哪儿，不替；新的那件从没重跑过，建活时核过的还作数，重跑过的看不准，不替
  if(!Z||!A)return true;if(!A.same)return false;if(!Z.same)return !Z.again;const sz=Z.s,sa=A.s;
  const P=places(sz,z),Q=places(sa,a);if(!P||!Q)return false;if(!P.length||!Q.length)return true;const base=j=>j.chain?j.chain.reduce((t,x)=>t+x.first,0):null,t0=base(z),t1=base(a);if(t0==null||t1==null)return true;
  if(P.some(one=>one.length!==z.frames)||Q.some(one=>one.length!==a.frames))return false;
  for(let k=0;k<a.frames;k++){const i=Math.round((t1+k*a.fd-t0)/z.fd);if(i<0||i>=z.frames)continue;
    const now=P.map(one=>boxAt(one,i)).filter(Boolean);
    for(const one of Q){const r=boxAt(one,k);if(r&&!insideOf(r,now))return false;}}
  return true;}
// z 写明重做 no 的，现在还能不能替它：得是当时那一份。旧的后来又改过、又重跑、又点过用的，说不准是不是同一份的，都不替，两件撞着就停下来说。d 是用户对 no 的那次决定
function takes(folder,z,no,a,d,sha,decs){if(!d)return true;const rec=obj(z.took[no])?z.took[no]:null,out=String(d.output_sha256).toLowerCase(),spec=String(d.spec_sha256).toLowerCase();
  if(rec){if(spec!==rec.spec||rec.out&&out!==rec.out)return false;}
  else{   // 0.1.30 建的，没记旧的是哪一份：看建它的时候放着的那份成片是不是用户点过用的那一份
    const made=z.made+1000;if(!Number.isFinite(made))return false;const film=a&&a.outHit;
    if(film&&film.st.mtimeMs<=made){const s=scriptState(folder,a,sha.get(film.abs),d);if(s&&!s.same||sha.get(film.abs)!==out||a.specSha!==spec)return false;}   // 脚本比成片新：改过没重跑，当时比的位置说不准
    else if(!(Date.parse(d.at)<=made)&&!(require('../post-store.cjs').log().jobs.get(no)||[]).some(e=>Date.parse(e.at)<=made&&e.output_sha256===out&&e.spec_sha256===spec))return false;}   // 后来又重跑过：用户点头的是建它以前那一份才算
  // 新的那件后来改过位置又重跑的：旧的还是点过头的那份时，再对一遍遮的地方
  return !a||!a.outHit||sha.get(a.outHit.abs)!==out||hides(folder,z,a,sha,decs);}

async function scan(folder){
  // 项目换过地方的，先把用户以前的决定认回来；认不回来、要用户点一下的在 asked 里
  let asked=[];try{asked=await require('../post-moved.cjs').settle(folder);}catch{}
  const problems=[],jobs=[],layers=[];let n=0;let decs={};try{decs=decisions(folder)||{};}catch{decs={};}
  for(const x of asked)delete decs[x.id];   // 还没确认的，这个位置旧记录里写的也先不认
  const dirs=inside.list(folder,'后期').filter(x=>x.dir).map(x=>x.name).sort().slice(0,1000),there=new Set(dirs),known=new Set();
  for(const name of dirs){
    if(++n%4===0)await yieldNow();const dir='后期/'+name;
    const t=readSmall(folder,dir+'/活.json',1<<20);const j=t==null?null:readJob(t);if(!j)continue;
    // 文件夹被改过名：编号写在活.json 里。用户点过「用」、原来那个名字的文件夹又不在了，就还认它是那一件（三个指纹照样要对得上）
    const raw=json(t),d=raw.id===name||!word(raw.id)||there.has(raw.id)||!decs[raw.id]||decs[raw.id].spec_sha256!==j.specSha?name:raw.id,m=ID.exec(d);
    if(!m||j.out!=='后期/'+d+'/成片.mp4'||!postLine().ID.test(d)||known.has(d))continue;known.add(d);
    if(raw&&/透明人物层$/.test(String(raw.note||''))){if(decs[d]&&decs[d].state==='用')layers.push(d);continue;}   // 抠像不写 --bg 出的透明人物层：成片.mp4 只是灰底预览，不拿它换原片（人物层由 post 叠到实拍上面）
    const spec=postLine().cleanSpec(raw,d);if(!spec)continue;
    const dd=decs[d];jobs.push({id:d,name:m[2]||m[1],film:await filmOf(folder,dir,dd),...j,time:spec.intent.time.mode,sound:spec.intent.sound.mode,hide:!!require('./post-loose.cjs').hides(raw),dec:dd||null,children:[]});
  }
  // 原片（或接着做的那份成片）在项目里找不到：按真实路径不在项目里的也在这里，这件当不存在；用户点过「用」的才说一声。
  // 好几件常用同一份原片，同一次 scan 里同一个路径只查一次
  const outs=new Set(jobs.map(j=>keyOf(j.out))),seen=new Map(),live=[];
  const look=rel=>{const k=keyOf(rel);if(!seen.has(k))seen.set(k,fileAt(folder,rel));return seen.get(k);};
  // 软件自动带着前面的码做的（plugins/post/carry.py）：用户点过「用」的那件底下，软件自己接上去的是哪几件
  const rides=new Set(jobs.flatMap(j=>j.carried&&j.dec&&j.dec.state==='用'?Object.keys(j.carried.took):[]));
  await locate(folder,jobs,look,history(folder),rides);
  // 接着上一件做的：上一件的文件夹或成片改了名，也跟到它现在的位置（内容照样要对得上）
  const beneath=j=>{if(!/^后期\//.test(j.src))return null;const low=jobs.find(x=>x!==j&&keyOf(x.out)===keyOf(j.src));return low?look(low.film):null;};
  for(const j of jobs){if(++n%8===0)await yieldNow();j.srcHit=look(clean(j.at[0]))||beneath(j);j.outHit=look(j.film);
    if(j.srcHit)live.push(j);else if(j.dec&&j.dec.state==='用'&&!outs.has(keyOf(j.src)))problems.push(`${j.id}：原片 ${j.src} 在项目文件夹里找不到了，这件后期先不换。`);}
  const byOut=new Map();for(const j of live)if(!byOut.has(keyOf(j.out)))byOut.set(keyOf(j.out),j);
  for(const j of live){const p=byOut.get(keyOf(j.src));if(p&&p!==j){j.parent=p;p.children.push(j);}else if(p===j||/^后期\//.test(j.src))j.broken=true;}
  // 每件往下顺着找到原片：chain 从最底下那件排到自己；绕成圈的算断了
  for(const j of live){const c=[];let x=j;while(x&&!c.includes(x)&&c.length<64){c.unshift(x);x=x.parent;}if(x)j.broken=true;j.chain=c;}
  // 点了「用」的才算指纹（三条要比的就是它）；每件的成片、每条链最底下的原片都读一下起始时间
  const sha=new Map(),pr=new Map(),work=[];
  const want=(map,hit,fn)=>{if(hit&&!map.has(hit.abs)){map.set(hit.abs,null);work.push(fn(hit).then(v=>map.set(hit.abs,v)));}};
  for(const j of live){if(j.dec||rides.has(j.id)){want(sha,j.srcHit,h=>hash(folder,h));want(sha,j.outHit,h=>hash(folder,h));}
    want(pr,j.outHit,probe);if(!j.chain[0].parent)want(pr,j.chain[0].srcHit,probe);}
  await Promise.all(work);
  // 这一件自己的三条
  for(const j of live){j.unread=false;
    if(!j.dec)j.state='没定';
    else {
      const source=sha.get(j.srcHit.abs),output=j.outHit?sha.get(j.outHit.abs):null;
      const redo=postLine().decisionRedo(j.dec,output,j.specSha,source,j.srcSha);
      if(redo)j.state={source:'原片换了',spec:'要求改了',output:'要重新点'}[redo];
      else j.state=j.dec.state;
      j.unread=source==null||(j.outHit&&output==null);
    }
    j.ok=j.state==='用'&&!j.unread&&!!j.outHit;}
  // 用户点「用」的那件成片里就有软件自动带上的码，看过了，底下那几件一起算同意。只认当时那一份：活.json、成片的指纹都对得上，原片还是那份，没退回，也没有别的一件写明重做它。
  // 对不上的照旧算没同意，整条不换，出片前停下来说。drift 是对不上的那几件，要重做这一件；back 是其中用户退回了的，重新点「用」也行；wait 是带着的就是现在这一份、用户还没点过的，点一下就好，不用重做
  // 被新码接过去的旧件不看：带着的几件里有一件写明重做它，又盖满这一件用到它的那几秒，画面里遮着的是新的那一处，旧的退回、删掉都不影响
  const spanOf=x=>{if(!x||!x.chain||x.chain.slice(0,-1).some(y=>y.time!==SAME))return null;const a=x.chain.reduce((t,y)=>t+y.first,0);return [a,a+x.frames*x.fd];},inside1=(a,b,d)=>!!a&&!!b&&a[0]>=b[0]-d&&a[1]<=b[1]+d;
  const passed=(j,no)=>!j.chain.some(y=>y.id===no)&&Object.keys(j.carried.took).some(id=>{const z=jobs.find(y=>y.id===id);if(!z||id===no||z.auto||!z.chain||!z.redo.includes(no)||z.chain.some(y=>y.id===no))return false;if(j.chain.includes(z))return true;
    const me=spanOf(j),its=spanOf(z),was=spanOf(jobs.find(y=>y.id===no)),d=.6*j.fd;return inside1(me,its,d)||!!me&&!!was&&inside1([Math.max(me[0],was[0]),Math.min(me[1],was[1])],its,d);});
  for(const j of live)if(j.ok&&j.carried){j.drift=[];j.back=[];j.wait=[];for(const no of Object.keys(j.carried.took)){if(passed(j,no))continue;const x=jobs.find(y=>y.id===no),t=j.carried.took[no];
      if(!(x&&obj(t)&&x.outHit&&x.srcHit&&t.spec===x.specSha&&t.out===sha.get(x.outHit.abs)&&sha.get(x.srcHit.abs)===x.srcSha)||jobs.some(z=>z.redo.includes(no)&&!z.auto&&!j.carried.took[z.id]&&z.outHit&&z.dec&&z.dec.state==='用'))j.drift.push(no);   // 另做了一件新的来重做它：用户给新的点了「用」才算换过
      else if(x.state==='退回'){j.drift.push(no);j.back.push(no);}else if(x.dec&&x.state!=='用')j.wait.push(no);}}
  const above=(c,x)=>c.slice(c.indexOf(x)+1).filter(u=>u.drift&&u.carried.took[x.id]),agreed=(c,x)=>x.ok||x.state==='没定'&&above(c,x).some(u=>!u.drift.length&&!u.wait.length);
  let noProbe=false;const badProbe=new Set();
  // 读起始时间的结果：没找到 ffprobe 记一下（最后说一次），读不出的记下是哪个文件（只在真要用时才说）
  const timeOf=(hit,rel,bad)=>{const q=hit?pr.get(hit.abs):null;if(q&&q.missing)noProbe=true;if(q&&!q.missing&&(q.bad||!q.video))bad.push(rel);return q&&!q.missing&&!q.bad&&q.video?q:null;};
  const pieces=live.flatMap(j=>{if(j.auto)return [];   // 软件把几件码合在一起当底用的，不单独换上去
    const c=j.chain,bottom=c[0],bad=[],P=timeOf(bottom.srcHit,bottom.src,bad),O=timeOf(j.outHit,j.out,bad);
    const eff=f=>{for(let i=c.length-1;i>=0;i--)if(c[i][f]!==SAME)return c[i][f];return SAME;};
    const kind=c.every(x=>x.time===SAME)?'replace':'new';
    // 往下一层层换算到原片里的时间：t 是这一段第一帧在原片里的显示时间（带原片的起始偏移），减去原片的起点就是从文件开头算的秒数
    // 成片第 k 帧对应上一件第 k 帧，所以只有上一件时间「不变」才能接着往下换算；换算不下去时停在能算到的那一层（变速那件在原片里的位置）
    let t=bottom.first,span=bottom.frames*bottom.fd,timing=!!P,range=true;
    for(let i=1;i<c.length&&timing;i++){const prev=c[i-1];if(prev.time!==SAME)break;const Q=timeOf(prev.outHit,prev.out,bad);
      if(!Q){timing=false;break;}const k=step(c[i].first,c[i].frames,Q.vstart,prev);if(k==null){range=false;break;}t+=k*prev.fd;span=c[i].frames*c[i].fd;}
    const from=timing?r9(t-P.start):null,duration=r9(span);
    if(timing&&range&&(from<-bottom.fd/2||(P.duration!=null&&from+duration>P.duration+bottom.fd*(bottom.fill?1.1:.5))))range=false;   // 照最后一帧补到片尾的，最多长出不到一帧
    // 做到片尾的：画面放完、声音还有一截，放着的是没处理过的最后一帧；从头做的，画面比声音晚一点才开始，前面放着的是第一帧。新建的活都补齐了，
    // 以前建的差 0.1 秒以内的，用处理好的那一帧顶上（model.js 的 hold、early）；差得多的不顶（会丢声音），出片前停下来请成员重做
    const top=c[c.length-1],reach=x=>!!x.asked&&x.asked[1]>x.first+x.frames*x.fd+1e-3,near=x=>x>1e-6&&x<=.1+1e-6,rest=timing&&range&&P.duration>0?r9(P.duration-from-duration):0;
    const hold=near(rest)&&(rest<bottom.fd*.9||reach(bottom)&&(top===bottom||reach(top)))?rest:0,early=timing&&range&&near(from)&&t<P.vstart+bottom.fd/2?from:0;
    // 自己直接做在原片上的，有没有哪几秒没做满（接着成片做的，看最底下那件）
    const gap=short(j),lack=j===bottom&&timing&&P.start!=null?gap.left.map(([a,b])=>[r9(a-P.start),r9(b-P.start)]):[];
    // ready：这一件和它下面每一件都点了用、三条都成立、链条没断、后面没人接着做。变速、任意的件 ready 了就是能放进素材栏的新素材
    // 接着它做、用户又退回了的那几件不算。接着它做的那件用上了的，它自己只管那件没盖到的几秒
    // 软件自动接着它做的、用户还没点「用」的也不算：用户没让换成那一件，这一件照旧用着
    const kids=j.children.filter(x=>x.state!=='退回'&&(x.ok||!x.carried)),atop=kids.some(x=>x.ok),lower=c.slice(0,-1).find(x=>!agreed(c,x)),stale=lower&&above(c,lower)[0],ready=j.ok&&!lower&&!j.broken&&!kids.length;
    if(ready&&(!timing||!O))for(const r of bad)badProbe.add(r);
    let why='';
    if(j.state!=='用')why=j.state==='原片换了'&&j.parent?`它接着做的 ${j.parent.id} 的成片后来又改过，对不上了，要重新做。`:STATE_WHY[j.state];
    else if(!j.outHit)why='成片文件不见了。';
    else if(j.unread)why='读不了这件用到的文件，没法确认它有没有改过。';
    else if(j.broken)why=`它是接着 ${j.src} 做的，那一件的记录读不出来，或者它的原片找不到了。`;
    else if(stale&&stale.drift.length)why=`它自动带着的 ${stale.drift.join('、')} 后来重做过、换过或者退回了，对不上了，要重做这一件。`;
    else if(stale&&stale.wait.length)why=`它自动带着的 ${stale.wait.join('、')} 后来重做过，新的那一份还没点「用这一版」，要去后期页确认。`;
    else if(lower)why=`它是接着 ${lower.id} 做的，那一件${lower.outHit?SHORT[lower.state]||'读不了文件':'的成片不见了'}，整条照原片用。`;
    else if(kids.length&&(!atop||kind!=='replace'))why=`后面还有 ${kids.map(x=>x.id).join('、')} 接着它做，换不换看最后那件。`;
    else if(kind==='new')why='这一段改了时长，不能按原片的时间一对一换，要用就从素材栏拖进去。';
    else if(!timing||!O)why='读不出片子的起始时间，对不准帧，先不换。';
    else if(!range)why='记的时间段超出了它用的那段片子，对不上。';
    if(j.state==='用'&&!j.outHit)problems.push(`${j.id}：成片文件不见了，这件后期先不换。`);
    if(j.state==='用'&&j.unread)problems.push(`${j.id}：读不了它用到的文件，这件后期先不换。`);
    const one={id:j.id,name:j.name,media:bottom.src,from,duration,output:j.film,version:(sha.get(j.outHit&&j.outHit.abs)||'').slice(0,16),out_from:O?r9(O.vstart-O.start):null,...(hold?{hold}:{}),...(early?{early}:{}),...(from!=null&&j.tip>0?{asked:r9(from+duration+j.tip)}:{}),...(j.redo.length?{redo:j.redo}:{}),...(lack.length?{short:lack,...(j.skew?{skew:true}:{}),short_key:shortKey(j.id,j.specSha),want:gap.want.map(x=>r9(x-P.start))}:{}),
      frame_dur:j.fd,fps:bottom.fps||j.fps||r9(1/j.fd),time:eff('time'),sound:eff('sound'),state:j.state,
      usable:!why&&kind==='replace',kind,conflict:[],why,...(stale&&stale.drift.length?{drift:stale.drift,...(stale.back.length?{back:stale.back}:{})}:stale&&stale.wait.length?{wait:stale.wait}:{}),ready,chain:c.map(x=>x.id)};
    // 原片认回来的，按它现在的每一处各给一份；原处换成了别的文件的，原处那份照旧说原片换了。不按时间换进去的（素材栏的新素材）只要一份
    if(kind!=='replace')return [one];
    const list=bottom.at.map(m=>({...one,conflict:[],media:m,...(bottom.guess.includes(m)?{guess:true}:{})}));
    if(bottom.gone)list.push({...one,conflict:[],media:bottom.src,state:'原片换了',usable:false,ready:false,why:STATE_WHY['原片换了']});
    return list;
  });
  // 头尾对到原片那两帧真正交接的时候。结尾收早了的（原来算的比下一帧晚），still 记着差多少：定格照原来的结尾认，和出片前那一道（post-guard.cjs 的 bare）一致。
  // 开头只往前收、不往后挪：码从画面停住的半中间做起的，第一格是照那张停着的做的，挪到下一帧去，停着的那一点就露出来了
  await Promise.all(pieces.filter(p=>p.usable&&p.from!=null).map(async p=>{const hit=look(p.media),P=hit&&(pr.get(hit.abs)||await probe(hit));if(!P||P.start==null)return;
    const end=r9(p.from+p.duration),[a,z]=await seamsOf(hit,P,[p.from,end],[1,Math.max(0,(p.frame_dur||1)-.0013)]),from=a==null?p.from:Math.max(0,Math.min(a,p.from)),to=z==null?end:z;if(!(to>from))return;
    if(p.early){if(from>1e-6)p.early=from;else delete p.early;}if(p.hold&&to!==end){p.hold=r9(p.hold+end-to);if(!(p.hold>1e-6))delete p.hold;}
    if(to<end&&!p.hold)p.still=r9(end-to);p.from=from;p.duration=r9(to-from);}));
  // 冲突：只在其他都成立、要按原片时间换进去的件之间比；撞了的都不换
  // 拿不准的那几份撞了，不能都不换（那就露出来了）：准的留下；都拿不准时留文件名和原片一样的，再不然留后做的
  const like=p=>jobs.some(j=>p.chain[0]===j.id&&path.posix.basename(j.src).toLowerCase()===path.posix.basename(p.media).toLowerCase());
  const rank=p=>[p.guess?0:1,like(p)?1:0],before=(a,b)=>{const x=rank(a),y=rank(b);return y[0]-x[0]||y[1]-x[1]||b.id.localeCompare(a.id);};
  const taken=[];for(const p of pieces.filter(p=>p.usable).sort(before)){const hit=p.guess&&taken.filter(q=>overlap(p,q));
    if(hit&&hit.length){p.usable=false;p.why=`和 ${hit.map(q=>q.id).join('、')} 改的是同一段原片，一次只能放一件，先都不换。两处都要的，合成一件重做。`;}else taken.push(p);}
  const raw=Object.keys(decs).length?rawOk(folder):[];
  if(layers.length)noteLayers(folder,layers);
  remember(folder,live,new Map(pieces.filter(p=>p.state==='用'&&p.kind==='replace'&&p.from!=null).map(p=>[p.id,p.from])));
  // 两种让位，让掉的那几秒不算撞：接着它做的那件盖住的；写明是重做它的那件盖住的（post --redo，建活时核过是同一样活、同一处，码跟着走的逐帧对过）。
  // 没盖住的那一截照旧用它，少做的几秒没补全的照旧提。yields 记着用上的这一件替了哪几件，隔着一层的（重做的上面又接着做）也算。没写明的不猜：可能遮的是另一张脸，照旧说撞了
  const span=x=>[x.from-(x.early||0),x.from+x.duration+(x.hold||0)],used=pieces.filter(b=>b.usable).map(b=>({id:b.id,media:b.media,chain:b.chain,span:span(b),yields:new Set()}));
  // 每一件写明重做的，哪几件现在还替得了。出片前那一道也照这一份，不另外判
  const took={};for(const z of jobs)if(z.redo.length){const got=[];if(z.outHit&&!sha.has(z.outHit.abs))sha.set(z.outHit.abs,await hash(folder,z.outHit));for(const no of z.redo){const a=jobs.find(x=>x.id===no),d=decs[no];if(a&&d&&a.outHit&&!sha.has(a.outHit.abs))sha.set(a.outHit.abs,await hash(folder,a.outHit));if(takes(folder,z,no,a,d,sha,decs))got.push(no);}took[z.id]=got;}
  // 软件把几件码合在一起的底（auto）只贴了各件真做出来的那几帧：那一件当时没做满的几秒，底里照样露着，不能因为底里写着它就当接过去了。
  // parts 是每份底里，每一件真遮着的是素材的哪几秒：它自己做出来的，加上底里写明重做它的那几件做出来的
  const real=new Map(pieces.filter(p=>p.from!=null).map(p=>[p.id,[p.from,p.from+p.duration]])),parts={};
  for(const z of jobs)if(z.auto&&took[z.id])parts[z.id]=Object.fromEntries(took[z.id].map(no=>[no,[no,...took[z.id].filter(y=>y!==no&&(took[y]||[]).includes(no))].map(y=>real.get(y)).filter(Boolean)]));
  for(const b of used)for(const no of b.chain)for(const x of took[no]||[])if(!b.chain.includes(x))b.yields.add(x);
  for(const b of pieces){const u=b.usable&&used.find(x=>x.id===b.id);if(u&&u.yields.size)b.yields=[...u.yields];}
  const patch=(chain,no)=>patched(chain,no,took,parts);
  const minus=(list,[x,y],far)=>list.flatMap(([a,b])=>[...(Math.min(b,x)-a>far?[[a,Math.min(b,x)]]:[]),...(b-Math.max(a,y)>far?[[Math.max(a,y),b]]:[])]);
  for(let i=pieces.length-1;i>=0;i--){const a=pieces[i],by=a.usable?used.filter(b=>b.id!==a.id&&b.media===a.media&&!a.chain.includes(b.id)&&(b.chain.includes(a.id)||b.yields.has(a.id))):[];if(!by.length)continue;
    const far=a.frame_dur/2,[s0,s1]=span(a);let keep=[[s0,s1]],lack=a.short||[];for(const b of by){keep=minus(keep,b.span,far);const in1=patch(b.chain,a.id);for(const s of in1?in1.map(([x,y])=>[Math.max(x,b.span[0]),Math.min(y,b.span[1])]).filter(([x,y])=>y>x):[b.span])lack=minus(lack,s,far);}
    pieces.splice(i,1,...keep.map(([x,y])=>{const from=Math.max(x,a.from),to=Math.min(y,a.from+a.duration),o={...a,conflict:[],after:by.filter(b=>b.yields.has(a.id)).map(b=>b.id),from:r9(from),duration:r9(to-from),out_from:a.out_from==null?null:r9(a.out_from+from-a.from)};
      if(x>=a.from)delete o.early;if(y<=a.from+a.duration)delete o.hold;if(y<a.from+a.duration-1e-9){delete o.still;delete o.asked;}if(!o.after.length)delete o.after;for(const k of ['short','short_key','want'])if(!lack.length)delete o[k];if(lack.length)o.short=lack;return o;}).filter(o=>o.duration>far));
    if(lack.length&&!pieces.some(x=>x.id===a.id&&x.short))pieces.push({...a,usable:false,short:lack});}   // 做出来的都让出去了，少做的那几秒还得有人提
  const okRaw=pieces.some(p=>p.short)?rawOk(folder):[];for(const p of pieces)if(p.short&&p.short.every(([a,b])=>okRaw.some(x=>Array.isArray(x)&&x[0]===p.short_key&&x[1]<=a+1e-6&&x[2]>=b-1e-6)))p.short_ok=true;
  const cand=pieces.filter(p=>p.usable);
  for(const a of cand)for(const b of cand)if(a.id!==b.id&&!b.guess&&overlap(a,b))a.conflict.push(b.id);
  for(const p of cand)if(p.conflict.length){p.usable=false;p.why=`和 ${p.conflict.join('、')} 改的是同一段原片，一次只能放一件，先都不换。两处都要的，合成一件重做。`;}
  // 最后那张画面停得比做好的那几秒久的，记下停到第几秒（model.js 的 lasts）。少做了几秒的不动，那几秒照旧停下来问
  const cover=new Set(live.filter(j=>j.chain.some(x=>x.hide)).map(j=>j.id)),films=new Map();
  for(const p of pieces)if(p.usable&&p.from!=null&&!p.short){const hit=look(p.media);if(hit)(films.get(hit.abs)||films.set(hit.abs,{hit,list:[]}).get(hit.abs)).list.push(p);}
  await Promise.all([...films.values()].map(async({hit,list})=>{const P=pr.get(hit.abs)||await probe(hit);if(!P||!P.video)return;
    (await lasting(hit,P,list.map(p=>({end:r9(p.from+p.duration+(p.still||0)),fd:p.frame_dur,hide:cover.has(p.id),hold:!!p.hold})))).forEach((to,i)=>{if(to)list[i].until=to;});}));
  if(noProbe&&pieces.some(p=>p.ready))problems.push('没找到 ffprobe，读不出片子的起始时间，后期做的片段这次先都不换。');
  for(const rel of badProbe)problems.push(`${rel} 读不出起始时间，用到它的后期先不换。`);
  // gave：写明重做的那件还用着、旧的退回了，打开时才值得去翻各集时间线看露没露（post-guard.cjs 的 shorts）
  const gave=jobs.some(z=>z.dec&&z.dec.state==='用'&&z.redo.some(no=>decs[no]&&decs[no].state==='退回'));
  return {pieces,problems,raw,took,parts,...(gave?{gave}:{}),...(asked.length?{asked}:{})};
}

// 这一串后期（chain）里带着 no 那一处，是不是全靠软件合的底：是就回底里真遮着它的那几秒，不是（它自己就在这一串里，或者有一件写明重做了它）回 null
function patched(chain,no,took,parts){if(chain.includes(no))return null;const by=chain.filter(z=>(took[z]||[]).includes(no));return by.length&&by.every(z=>parts[z])?by.flatMap(z=>parts[z][no]||[]):null;}
module.exports={lasting,freezeTip,withdrawn,withdraw,patched,logOf,rawKeep,rawForget,askedOf,short,shortKey,noteLayers,rawOk,filmOf,fileAt,keyOf,hash,probe,history,trail,readRaw,remembered,decisions,projectKey,userDir,scan,readJob,readDecision,overlap,step,clean,fpsOf,ffprobe};
