// 时间线读「视频后期」做完的片段（主进程，只读）：项目 后期/ 下每件认得出的活一项，说清哪段要换成修过的、哪段不换、为什么。
// 后期的文件格式见 plugins/post/README.md：用户的决定只认用户文件夹里那份（post.cjs 的 decisions），项目里的「你的决定.json」是副本、AI 也写得到，不认；
// 四条同时成立才换（决定是「用」、成片指纹对、活.json 原样字节的指纹对、原片指纹对）；output 只能是 后期/<编号>/成片.mp4；
// 在上一件成片上接着做的（链条）每一件都要成立，换进去的是最后那件；同一段原片有两件都要用时照实报冲突，都不换，不替用户挑。
// 每一次读都经 inside.cjs（按真实路径还在项目里才读）。sha256 在工作线程里算（原片几个 GB，主线程同时在给界面回话），
// 按「真实路径、大小、修改时间」记住，没变不重算；ffprobe 经 media.cjs 的 run 起（工作线程里起、不弹窗口），结果同样按文件记住。
const {Worker}=require('node:worker_threads');const crypto=require('node:crypto');const path=require('node:path');const fs=require('node:fs');
const inside=require('./../inside.cjs');const media=require('./media.cjs');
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
  return {specSha:crypto.createHash('sha256').update(Buffer.from(text,'utf8')).digest('hex'),src,out,srcSha:s.sha256.toLowerCase(),first:r.first,frames:r.frames,fd:r.frame_dur,fps:fpsOf(s.fps),time:i.time.mode,sound:i.sound.mode};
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

// 给用户看的一句话（不换的时候）
const STATE_WHY={'没定':'还没在后期页选用不用这一版。','退回':'在后期页选了退回原片。','要重新点':'点了用这一版以后成片又重做过，要去后期页重新确认。','原片换了':'原片后来换过，这段后期对不上了，要重新做。','要求改了':'点了用这一版以后，这件活的要求（区间、框或意图）改过，要去后期页重新确认。'};
const SHORT={'没定':'还没选用','退回':'被退回了','要重新点':'成片重做过、要重新确认','原片换了':'对不上原片了','要求改了':'要求改过、要重新确认'};

// 让一下主线程：每件活要按真实路径查好几次（几十件加起来上百毫秒），隔几件让界面的回话先走
const yieldNow=()=>new Promise(r=>setImmediate(r));

async function scan(folder){
  const problems=[],jobs=[];let n=0;let decs={};try{decs=decisions(folder)||{};}catch{decs={};}
  for(const d of inside.list(folder,'后期').filter(x=>x.dir).map(x=>x.name).sort().slice(0,1000)){
    const m=ID.exec(d);if(!m)continue;if(++n%4===0)await yieldNow();const dir='后期/'+d;
    const t=readSmall(folder,dir+'/活.json',1<<20);const j=t==null?null:readJob(t);
    if(!j||j.out!==dir+'/成片.mp4'||!postLine().ID.test(d))continue;
    const raw=json(t);if(raw&&/透明人物层$/.test(String(raw.note||'')))continue;   // 抠像不写 --bg 出的透明人物层：成片.mp4 只是灰底预览，不拿它换原片（人物层由 post 叠到实拍上面）
    const spec=postLine().cleanSpec(raw,d);if(!spec)continue;
    const dd=decs[d];jobs.push({id:d,name:m[2]||m[1],...j,time:spec.intent.time.mode,sound:spec.intent.sound.mode,dec:dd||null,children:[]});
  }
  // 原片（或接着做的那份成片）在项目里找不到：按真实路径不在项目里的也在这里，这件当不存在；用户点过「用」的才说一声。
  // 好几件常用同一份原片，同一次 scan 里同一个路径只查一次
  const outs=new Set(jobs.map(j=>keyOf(j.out))),seen=new Map(),live=[];
  const look=rel=>{const k=keyOf(rel);if(!seen.has(k))seen.set(k,fileAt(folder,rel));return seen.get(k);};
  for(const j of jobs){if(++n%8===0)await yieldNow();j.srcHit=look(j.src);j.outHit=look(j.out);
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
  const pieces=live.map(j=>{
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
    return {id:j.id,name:j.name,media:bottom.src,from,duration,output:j.out,out_from:O?r9(O.vstart-O.start):null,
      frame_dur:j.fd,fps:bottom.fps||j.fps||r9(1/j.fd),time:eff('time'),sound:eff('sound'),state:j.state,
      usable:!why&&kind==='replace',kind,conflict:[],why,ready,chain:c.map(x=>x.id)};
  });
  // 冲突：只在其他都成立、要按原片时间换进去的件之间比；撞了的都不换
  const cand=pieces.filter(p=>p.usable);
  for(const a of cand)for(const b of cand)if(a!==b&&overlap(a,b))a.conflict.push(b.id);
  for(const p of cand)if(p.conflict.length){p.usable=false;p.why=`和 ${p.conflict.join('、')} 改的是同一段原片，只能用一件，去后期页退回其中一件。`;}
  if(noProbe&&pieces.some(p=>p.ready))problems.push('没找到 ffprobe，读不出片子的起始时间，后期做的片段这次先都不换。');
  for(const rel of badProbe)problems.push(`${rel} 读不出起始时间，用到它的后期先不换。`);
  return {pieces,problems};
}

module.exports={decisions,projectKey,userDir,scan,readJob,readDecision,overlap,step,clean,fpsOf,ffprobe};
