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
// 活.json：缺字段、version 不是 1、kind 不对、路径写到项目外，都给 null（当这件活不存在）
function readJob(text){
  const j=json(text);if(!obj(j)||j.kind!=='creator.post'||j.version!==1)return null;
  const s=j.source,r=j.range,i=j.intent;if(!obj(s)||!obj(r)||!obj(i)||!obj(i.time)||!obj(i.sound))return null;
  const src=clean(s.file),out=clean(j.output);
  if(!src||!out||!hex(s.sha256)||!num(r.first)||!Number.isInteger(r.frames)||r.frames<=0||!num(r.frame_dur)||r.frame_dur<=0||!word(i.time.mode)||!word(i.sound.mode))return null;
  return {specSha:crypto.createHash('sha256').update(Buffer.from(text,'utf8')).digest('hex'),src,out,srcSha:s.sha256.toLowerCase(),srcSize:num(s.size)&&s.size>0?s.size:null,first:r.first,frames:r.frames,fd:r.frame_dur,fps:fpsOf(s.fps),time:i.time.mode,sound:i.sound.mode};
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
function probe(hit){const k=stamp(hit);if(probes.has(k))return Promise.resolve(probes.get(k));if(busy.has('p'+k))return busy.get('p'+k);
  const p=probeQ(()=>media.run(['-v','error','-show_entries','format=start_time,duration:stream=codec_type,start_time','-of','json',hit.abs],{exe:ffprobe(),max:1e6}).promise)
    .then(r=>{const j=r.code===0?json(r.out.toString('utf8')):null;if(!obj(j))return keep(probes,k,{bad:true});
      const f=obj(j.format)?j.format:{},v=(Array.isArray(j.streams)?j.streams:[]).find(s=>obj(s)&&s.codec_type==='video');
      const start=Number.isFinite(Number(f.start_time))?Number(f.start_time):0,dur=Number(f.duration);
      return keep(probes,k,{start,video:!!v,vstart:v&&Number.isFinite(Number(v.start_time))?Number(v.start_time):start,duration:Number.isFinite(dur)?dur:null});},
      e=>e&&e.code==='NOFFMPEG'?{missing:true}:{bad:true}).finally(()=>busy.delete('p'+k));
  busy.set('p'+k,p);return p;}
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
// 每一集现在用了哪些素材（now），和它以前的每一份备份用的（was）；moved：软件替这个项目挪过素材没有。用到才读，读过的这一次不再读
function history(folder){const files=dir=>inside.list(folder,dir).filter(x=>x.file&&/\.json$/i.test(x.name)).map(x=>x.name),old=files('时间线/备份');let eps=null;
  return {moved:old.some(b=>b.includes('_素材改名前_')),async eps(){if(eps)return eps;const out=[];
    for(const n of files('时间线')){const name=n.slice(0,-5),was=[];for(const b of old)if(b.startsWith(name+'_')){await yieldNow();was.push(usesOf(folder,'时间线/备份/'+b).clips);}
      const now=usesOf(folder,'时间线/'+n);out.push({name,now:now.clips,moves:now.moves,was});}
    return eps=out;}};}
// 素材/ 里的每一个视频（和找时间线一样，最多 6 层、4000 个文件夹）
async function footage(folder){const out=[],queue=[['素材',0]];let n=0;
  while(queue.length&&n<4000){const [dir,deep]=queue.shift();if(++n%8===0)await yieldNow();
    for(const x of inside.list(folder,dir)){if(x.name.startsWith('.'))continue;const rel=dir+'/'+x.name;if(x.dir){if(deep<6)queue.push([rel,deep+1]);}else if(x.file&&isVideo(x.name))out.push(rel);}}
  return out;}
// 给每件点了「用」的活找原片：j.at 是原片现在的位置（可能不止一处），j.guess 是其中拿不准的，j.gone 是原处那份已经不是它了
async function locate(folder,jobs,look,past){
  for(const j of jobs){j.at=[j.src];j.guess=[];}
  // 原处写的是连到项目外面去的链接：东西还在，只是不归这个项目，照旧当没有，不去找
  const mine=jobs.filter(j=>j.dec&&j.dec.state==='用'&&!/^后期\//.test(j.src)&&(look(j.src)||!fs.existsSync(path.join(folder,j.src))));let all=null;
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

// 读一件的活.json：{raw 原样的内容, j readJob 认出来的}；读不出、认不出给 null
function readRaw(folder,dir){const t=readSmall(folder,dir+'/活.json',1<<20),j=t==null?null:readJob(t);return j?{raw:json(t),j}:null;}
// 点了「用」的每一件管原片的哪一段，另记一份在用户文件夹里（和用户的决定放一起）：整件从项目里没了，出片前也知道哪一段该是处理过的
const NOTE='原片在哪.json';
function noteFile(folder){return path.join(userDir(),'后期决定',projectKey(folder),NOTE);}
function remembered(folder){try{const d=json(fs.readFileSync(noteFile(folder),'utf8'));return obj(d)?d:{};}catch{return {};}}
function remember(folder,jobs,times){
  try{const was=remembered(folder),now={...was};
    // 接着别的成片做的：自己的要求没变、下面哪一件的要求和记着的不一样了、又不是每一件都选用着，就留着旧的。那是用户点头时的那几秒
    const lows=j=>Object.fromEntries(j.chain.slice(0,-1).map(x=>[x.id,x.specSha])),keepOld=j=>{const o=was[j.id];return !!o&&o.spec===j.specSha&&j.chain.length>1&&!j.chain.every(x=>x.state==='用')&&JSON.stringify(o.lows)!==JSON.stringify(lows(j));};
    for(const j of jobs)if(times.has(j.id)&&!/^后期\//.test(j.chain[0].src)&&!keepOld(j))now[j.id]={id:j.id,name:j.name,src:j.chain[0].src,sha:j.chain[0].srcSha,size:j.chain[0].srcSize,from:times.get(j.id),duration:r9(j.frames*j.fd),frame:j.fd,sound:j.sound,spec:j.specSha,lows:lows(j),below:j.chain.slice(0,-1).map(x=>x.id).reverse()};
    const text=JSON.stringify(now);if(text!==JSON.stringify(was)){const f=noteFile(folder),tmp=f+'.'+process.pid+'.tmp';fs.writeFileSync(tmp,text);fs.renameSync(tmp,f);}}catch{}}

// 单独一层的人物也记一笔：它不换原片，以后整件都没了，出片前那一道不用拿它去拦。as 给 {must:true} 的是搬来的、用户刚确认的：整件没了、说不出它管哪几秒，也要停下来说
function noteLayers(folder,ids,as={layer:true}){try{const was=remembered(folder),now={...was};for(const id of ids)if(!now[id]||now[id].must&&as.layer)now[id]={id,...as};if(JSON.stringify(now)!==JSON.stringify(was)){const f=noteFile(folder),tmp=f+'.'+process.pid+'.tmp';fs.mkdirSync(path.dirname(f),{recursive:true});fs.writeFileSync(tmp,JSON.stringify(now));fs.renameSync(tmp,f);}}catch{}}
// 这件的成片：正常就是 成片.mp4；它不见了、用户又点过「用」，看看同一个文件夹里是不是给改了名（指纹要和点「用」时的一样）
async function filmOf(folder,dir,dec){const rel=dir+'/成片.mp4';if(!dec||dec.state!=='用'||fileAt(folder,rel))return rel;
  for(const x of inside.list(folder,dir))if(x.file&&isVideo(x.name)&&!x.name.startsWith('.')){const h=fileAt(folder,dir+'/'+x.name);if(h&&await hash(folder,h)===dec.output_sha256)return dir+'/'+x.name;}
  return rel;}
// 用户在窗口里选过「这段用原片」的是哪几件（剪辑页，只管时间线）：另记在用户文件夹里。时间线文件成员也写得到，光写在那里不算用户选的。
// 头一次没有这份记录（以前的版本选的，那时是整集一个开关）：时间线上写着的整集开关算。一段一段写的不算：成员也写得到，搬家时用户选过的由 post-moved.cjs 带过来
function rawFile(folder){return path.join(userDir(),'后期决定',projectKey(folder),'用原片.json');}
// 一条是编号（以前的整集开关，整件都算），或者 [编号, 素材第几秒, 到第几秒]（只算那几秒）
const rawOne=x=>word(x)||Array.isArray(x)&&x.length===3&&word(x[0])&&num(x[1])&&num(x[2]);
function rawOk(folder,add){let ids=null;try{const d=json(fs.readFileSync(rawFile(folder),'utf8'));if(Array.isArray(d))ids=d.filter(rawOne);}catch{}
  const first=!ids;if(first)ids=inside.list(folder,'时间线').filter(x=>x.file&&/\.json$/i.test(x.name)).flatMap(x=>{const d=json(readSmall(folder,'时间线/'+x.name,64<<20));return obj(d)&&Array.isArray(d.post_off)?d.post_off.filter(word):[];});
  const key=JSON.stringify,had=new Set(ids.map(key)),all=[...ids,...(add||[]).filter(rawOne).filter(x=>!had.has(key(x))&&had.add(key(x)))].slice(-5000);
  if(first||all.length!==ids.length)try{const f=rawFile(folder),tmp=f+'.'+process.pid+'.tmp';fs.mkdirSync(path.dirname(f),{recursive:true});fs.writeFileSync(tmp,JSON.stringify(all));fs.renameSync(tmp,f);}catch{}
  return all;}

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
    const dd=decs[d];jobs.push({id:d,name:m[2]||m[1],film:await filmOf(folder,dir,dd),...j,time:spec.intent.time.mode,sound:spec.intent.sound.mode,dec:dd||null,children:[]});
  }
  // 原片（或接着做的那份成片）在项目里找不到：按真实路径不在项目里的也在这里，这件当不存在；用户点过「用」的才说一声。
  // 好几件常用同一份原片，同一次 scan 里同一个路径只查一次
  const outs=new Set(jobs.map(j=>keyOf(j.out))),seen=new Map(),live=[];
  const look=rel=>{const k=keyOf(rel);if(!seen.has(k))seen.set(k,fileAt(folder,rel));return seen.get(k);};
  await locate(folder,jobs,look,history(folder));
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
  for(const j of live){if(j.dec){want(sha,j.srcHit,h=>hash(folder,h));want(sha,j.outHit,h=>hash(folder,h));}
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
  let noProbe=false;const badProbe=new Set();
  // 读起始时间的结果：没找到 ffprobe 记一下（最后说一次），读不出的记下是哪个文件（只在真要用时才说）
  const timeOf=(hit,rel,bad)=>{const q=hit?pr.get(hit.abs):null;if(q&&q.missing)noProbe=true;if(q&&!q.missing&&(q.bad||!q.video))bad.push(rel);return q&&!q.missing&&!q.bad&&q.video?q:null;};
  const pieces=live.flatMap(j=>{
    const c=j.chain,bottom=c[0],bad=[],P=timeOf(bottom.srcHit,bottom.src,bad),O=timeOf(j.outHit,j.out,bad);
    const eff=f=>{for(let i=c.length-1;i>=0;i--)if(c[i][f]!==SAME)return c[i][f];return SAME;};
    const kind=c.every(x=>x.time===SAME)?'replace':'new';
    // 往下一层层换算到原片里的时间：t 是这一段第一帧在原片里的显示时间（带原片的起始偏移），减去原片的起点就是从文件开头算的秒数
    // 成片第 k 帧对应上一件第 k 帧，所以只有上一件时间「不变」才能接着往下换算；换算不下去时停在能算到的那一层（变速那件在原片里的位置）
    let t=bottom.first,span=bottom.frames*bottom.fd,timing=!!P,range=true;
    for(let i=1;i<c.length&&timing;i++){const prev=c[i-1];if(prev.time!==SAME)break;const Q=timeOf(prev.outHit,prev.out,bad);
      if(!Q){timing=false;break;}const k=step(c[i].first,c[i].frames,Q.vstart,prev);if(k==null){range=false;break;}t+=k*prev.fd;span=c[i].frames*c[i].fd;}
    const from=timing?r9(t-P.start):null,duration=r9(span);
    if(timing&&range&&(from<-bottom.fd/2||(P.duration!=null&&from+duration>P.duration+bottom.fd/2)))range=false;
    // ready：这一件和它下面每一件都点了用、三条都成立、链条没断、后面没人接着做。变速、任意的件 ready 了就是能放进素材栏的新素材
    const lower=c.slice(0,-1).find(x=>!x.ok),ready=j.ok&&!lower&&!j.broken&&!j.children.length;
    if(ready&&(!timing||!O))for(const r of bad)badProbe.add(r);
    let why='';
    if(j.state!=='用')why=j.state==='原片换了'&&j.parent?`它接着做的 ${j.parent.id} 的成片后来又改过，对不上了，要重新做。`:STATE_WHY[j.state];
    else if(!j.outHit)why='成片文件不见了。';
    else if(j.unread)why='读不了这件用到的文件，没法确认它有没有改过。';
    else if(j.broken)why=`它是接着 ${j.src} 做的，那一件的记录读不出来，或者它的原片找不到了。`;
    else if(lower)why=`它是接着 ${lower.id} 做的，那一件${lower.outHit?SHORT[lower.state]||'读不了文件':'的成片不见了'}，整条照原片用。`;
    else if(j.children.length)why=`后面还有 ${j.children.map(x=>x.id).join('、')} 接着它做，换不换看最后那件。`;
    else if(kind==='new')why='这一段改了时长，不能按原片的时间一对一换，要用就从素材栏拖进去。';
    else if(!timing||!O)why='读不出片子的起始时间，对不准帧，先不换。';
    else if(!range)why='记的时间段超出了它用的那段片子，对不上。';
    if(j.state==='用'&&!j.outHit)problems.push(`${j.id}：成片文件不见了，这件后期先不换。`);
    if(j.state==='用'&&j.unread)problems.push(`${j.id}：读不了它用到的文件，这件后期先不换。`);
    const one={id:j.id,name:j.name,media:bottom.src,from,duration,output:j.film,version:(sha.get(j.outHit&&j.outHit.abs)||'').slice(0,16),out_from:O?r9(O.vstart-O.start):null,
      frame_dur:j.fd,fps:bottom.fps||j.fps||r9(1/j.fd),time:eff('time'),sound:eff('sound'),state:j.state,
      usable:!why&&kind==='replace',kind,conflict:[],why,ready,chain:c.map(x=>x.id)};
    // 原片认回来的，按它现在的每一处各给一份；原处换成了别的文件的，原处那份照旧说原片换了。不按时间换进去的（素材栏的新素材）只要一份
    if(kind!=='replace')return [one];
    const list=bottom.at.map(m=>({...one,conflict:[],media:m,...(bottom.guess.includes(m)?{guess:true}:{})}));
    if(bottom.gone)list.push({...one,conflict:[],media:bottom.src,state:'原片换了',usable:false,ready:false,why:STATE_WHY['原片换了']});
    return list;
  });
  // 冲突：只在其他都成立、要按原片时间换进去的件之间比；撞了的都不换
  // 拿不准的那几份撞了，不能都不换（那就露出来了）：准的留下；都拿不准时留文件名和原片一样的，再不然留后做的
  const like=p=>jobs.some(j=>p.chain[0]===j.id&&path.posix.basename(j.src).toLowerCase()===path.posix.basename(p.media).toLowerCase());
  const rank=p=>[p.guess?0:1,like(p)?1:0],before=(a,b)=>{const x=rank(a),y=rank(b);return y[0]-x[0]||y[1]-x[1]||b.id.localeCompare(a.id);};
  const taken=[];for(const p of pieces.filter(p=>p.usable).sort(before)){const hit=p.guess&&taken.filter(q=>overlap(p,q));
    if(hit&&hit.length){p.usable=false;p.why=`和 ${hit.map(q=>q.id).join('、')} 改的是同一段原片，只能用一件，去后期页退回其中一件。`;}else taken.push(p);}
  const raw=Object.keys(decs).length?rawOk(folder):[];
  if(layers.length)noteLayers(folder,layers);
  remember(folder,live,new Map(pieces.filter(p=>p.state==='用'&&p.kind==='replace'&&p.from!=null).map(p=>[p.id,p.from])));
  const cand=pieces.filter(p=>p.usable);
  for(const a of cand)for(const b of cand)if(a.id!==b.id&&!b.guess&&overlap(a,b))a.conflict.push(b.id);
  for(const p of cand)if(p.conflict.length){p.usable=false;p.why=`和 ${p.conflict.join('、')} 改的是同一段原片，只能用一件，去后期页退回其中一件。`;}
  if(noProbe&&pieces.some(p=>p.ready))problems.push('没找到 ffprobe，读不出片子的起始时间，后期做的片段这次先都不换。');
  for(const rel of badProbe)problems.push(`${rel} 读不出起始时间，用到它的后期先不换。`);
  return {pieces,problems,raw,...(asked.length?{asked}:{})};
}

module.exports={noteLayers,rawOk,filmOf,fileAt,keyOf,hash,probe,history,trail,readRaw,remembered,decisions,projectKey,userDir,scan,readJob,readDecision,overlap,step,clean,fpsOf,ffprobe};
