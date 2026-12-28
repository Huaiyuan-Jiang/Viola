// 后期页（主进程这边）：项目里 后期/<编号>/ 下的每件后期活，给页面列出来、读它的意图、让软件自己查一遍成片、记下你点的「用这一版」「退回原片」。
// 文件格式：活.json（意图，只读）、成片.mp4、你的决定.json（只有这里写）。检查.json 是 AI 也写得到的文件，
// 这里不读它：页面上的「过没过」只认这个窗口自己起的检查程序在标准输出里给的结果（python -B -m plugins.post.checker 项目 编号 --json）。
// 你的决定算不算数只看用户文件夹里那一份（post-store.cjs）；项目里的 你的决定.json 是写给时间线和 AI 看的副本，这里不读。
// 一个决定只管点的那一刻的成片、活.json、原片：三样的指纹都记下，哪一样后来变了，这个决定就不算了，回到等你定。
// 项目里的每一次读、写、列都经 inside.cjs（项目边界，按真实路径判断）；用户文件夹经 post-store.cjs；这个文件自己不碰磁盘。
const crypto=require('node:crypto');const {spawn}=require('node:child_process');const inside=require('./inside.cjs');const review=require('./review.cjs');const store=require('./post-store.cjs');
const HOME='后期',SPEC='活.json',OUT='成片.mp4',MINE='你的决定.json';
// 编号：三位数字，后面可以有下划线加 AI 起的短名（插件起名时去掉了空白、点和文件名里不许的字）
const ID=/^\d{3,}(?:_[^\s\\/:*?"<>|.\u0000-\u001f]{1,40})?$/;
const WHERE=new Set(['box','full','none']),WHAT=new Set(['去掉','换成','加上','颜色','任意']),SOUND=new Set(['不变','静音','任意','换成']),TIME=new Set(['不变','变速','任意']);
const HEX=/^[0-9a-f]{64}$/i,MAX_SPEC=1<<20,MAX_DECISION=64<<10,MAX_OUT=4<<20;
const str=(v,n)=>typeof v==='string'?v.slice(0,n):'';
const num=v=>typeof v==='number'&&Number.isFinite(v);
const int=(v,lo,hi)=>Number.isInteger(v)&&v>=lo&&v<=hi;

// 读一份 json：没有这个文件给 null，读不出来、太大、不是 json 给 undefined（带 BOM 也认）
function json(folder,rel,max){
  let got;try{got=inside.readCapped(folder,rel,max);}catch{return undefined;}
  if(!got)return null;if(got.big)return undefined;
  try{return JSON.parse(got.text.replace(/^\uFEFF/,''));}catch{return undefined;}
}
// 活.json 只留页面要用的几样，长度都卡住。kind、version 不对，缺原片、范围、意图，当这件活不存在。
function cleanSpec(d,id){
  if(!d||typeof d!=='object'||d.kind!=='creator.post'||d.version!==1)return null;
  const s=d.source,r=d.range,i=d.intent;
  if(!s||typeof s!=='object'||!r||typeof r!=='object'||!i||typeof i!=='object')return null;
  const file=inside.parts(s.file);if(!file)return null;
  // 成片只能在 后期/<编号>/成片.mp4（插件和检查都这么认）：写到别处的，页面、检查和时间线会各看各的文件，当这件活不存在
  const o=inside.parts(d.output);if(!o||o.join('/')!==HOME+'/'+id+'/'+OUT)return null;
  const from=r.first-(num(s.start)?s.start:0);   // 从文件开头数，页面上放原片、说第几秒都用它。帧自己的时间不一定从 0 起：摄像机的 ts 常从 1.4 秒起，mkv 会比 0 早一点
  if(!(num(r.first)&&from>=-.1&&int(r.frames,1,1e6)&&num(r.frame_dur)&&r.frame_dur>0&&r.frame_dur<10))return null;
  if(!WHERE.has(i.where))return null;
  const boxes=Array.isArray(i.boxes)?i.boxes.filter(b=>Array.isArray(b)&&b.length===4&&b.every((x,k)=>int(x,k<2?0:1,1e5))).slice(0,64).map(b=>b.slice()):[];
  if(i.where==='box'&&!boxes.length)return null;
  const snd=i.sound&&typeof i.sound==='object'?i.sound:{},tm=i.time&&typeof i.time==='object'?i.time:{};
  const sound={mode:SOUND.has(snd.mode)?snd.mode:'任意'};if(sound.mode==='换成'){sound.file=str(snd.file,400);sound.at=num(snd.at)&&snd.at>=0?snd.at:0;}
  const time={mode:TIME.has(tm.mode)?tm.mode:'任意'};if(time.mode==='变速'){if(!(num(tm.x)&&tm.x>0&&tm.x<1000))time.mode='任意';else time.x=tm.x;}
  if(typeof s.sha256!=='string'||!HEX.test(s.sha256)||typeof snd.mode!=='string'||!snd.mode.trim()||typeof tm.mode!=='string'||!tm.mode.trim())return null;
  const w=int(s.width,1,1e5)?s.width:0,h=int(s.height,1,1e5)?s.height:0;
  return {id,number:id.split('_')[0],name:str(d.name,40).trim()||id.split('_').slice(1).join('_'),note:str(d.note,600).trim(),
    source:{file:file.join('/'),width:w,height:h,fps:str(s.fps,20),start:num(s.start)?s.start:0,sha256:s.sha256.toLowerCase()},
    range:{first:Math.max(0,Math.round(from*1e6)/1e6),frames:r.frames,frame_dur:r.frame_dur,duration:num(r.duration)?r.duration:r.frames*r.frame_dur},
    intent:{where:i.where,boxes,what:WHAT.has(i.what)?i.what:'任意',sound,time},output:HOME+'/'+id+'/'+OUT};
}
function decisionRedo(decision,outSha,specSha,srcSha,originalSha){
  if(!decision||!outSha)return '';
  if(decision.output_sha256!==outSha)return 'output';
  if(decision.spec_sha256!==specSha)return 'spec';
  return srcSha!==decision.source_sha256||srcSha!==originalSha?'source':'';
}
function cleanDecision(d){
  if(!d||typeof d!=='object'||d.kind!=='creator.post.decision'||d.version!==1||(d.state!=='用'&&d.state!=='退回'))return null;
  if(!HEX.test(d.output_sha256)||!HEX.test(d.spec_sha256)||!HEX.test(d.source_sha256))return null;
  return {state:d.state,output_sha256:d.output_sha256.toLowerCase(),spec_sha256:d.spec_sha256.toLowerCase(),source_sha256:d.source_sha256.toLowerCase(),at:str(d.at,40),checked:d.checked===true,...(typeof d.asked==='string'&&/^[0-9a-f]{16}\|([0-9a-f]{16})?(\|\d{1,9}\??)?$/.test(d.asked)?{asked:d.asked}:{}),...(typeof d.no==='string'&&/^[0-9a-z]{6,12}-[0-9a-f]{8}$/.test(d.no)?{no:d.no}:{})};
}
// 文件的版本：大小、修改时间、改动时间、文件号。只比大小和修改时间不够：同样长的新版把修改时间改回去，指纹就会沿用旧的
const ver=st=>({size:st.size,mtime:st.mtimeMs,ctime:st.ctimeMs,ino:String(st.ino)});
const sameVer=(a,b)=>a.size===b.size&&a.mtime===b.mtime&&a.ctime===b.ctime&&a.ino===b.ino;

// 文件的指纹：版本没变就用上次算的；fresh 是一定重算（点决定的那一刻）。整个文件按块读，不卡主进程。
const shas=new Map();
async function sha(folder,rel,fresh){
  const hit=inside.stat(folder,rel);if(!hit||!hit.st.isFile())return null;
  const v=ver(hit.st),c=shas.get(hit.abs);if(!fresh&&c&&sameVer(c,v))return c.sha;
  const h=crypto.createHash('sha256');
  if(hit.st.size){const r=inside.stream(hit,0,hit.st.size-1).getReader();for(;;){const {done,value}=await r.read();if(done)break;h.update(value);}}
  const out=h.digest('hex'),again=inside.stat(folder,rel);
  // 算的工夫文件又变了：这次的数不记，下次重算
  if(again&&again.abs===hit.abs&&sameVer(ver(again.st),v)){if(shas.size>500)shas.clear();shas.set(hit.abs,{...v,sha:out});}
  return out;
}

// 这一件现在在哪个文件夹：正常就是它的编号。文件夹被改过名的，照活.json 里写的编号找（用户定过的才认，和剪辑页 cut/post.cjs 的 scan 一样）
function where(folder,id){if(inside.stat(folder,HOME+'/'+id+'/'+SPEC))return id;if(!store.read(folder,id))return null;
  for(const d of inside.list(folder,HOME))if(d.dir&&d.name!==id){const s=json(folder,HOME+'/'+d.name+'/'+SPEC,MAX_SPEC);if(s&&s.id===id)return d.name;}
  return null;}
// 成片：正常就是 成片.mp4；同一个文件夹里改过名的，指纹和用户定的那一刻一样就还是它（退回了的也要认，不然改不回来）
function film(folder,dir,decision){return require('./cut/post.cjs').filmOf(folder,HOME+'/'+dir,decision&&{...decision,state:'用'});}
// 一件活现在的样子：意图、原片和成片在不在、能放的地址、你的决定、状态
async function job(folder,id){
  if(typeof id!=='string'||!ID.test(id))return null;
  const dir=where(folder,id);if(!dir)return null;const specRel=HOME+'/'+dir+'/'+SPEC,raw=json(folder,specRel,MAX_SPEC),spec=cleanSpec(raw,id);if(!spec)return null;
  const decision=cleanDecision(store.read(folder,id));spec.output=await film(folder,dir,decision);
  const specSha=await sha(folder,specRel);if(!specSha)return null;
  const src=inside.stat(folder,spec.source.file),out=inside.stat(folder,spec.output);
  const srcOk=!!src&&src.st.isFile()&&review.isVideo(spec.source.file),outOk=!!out&&out.st.isFile();
  const outSha=outOk?await sha(folder,spec.output):null;
  // 定过才算原片的指纹（原片可能几个 GB，版本没变不重算）
  const srcSha=decision&&srcOk?await sha(folder,spec.source.file):null;
  // 定过的决定不算了是因为什么：成片重做了、活.json 改了、原片不在了或换了
  const redo=decisionRedo(decision,outSha,specSha,srcSha,spec.source.sha256);
  const current=!!decision&&!!outSha&&!redo;
  // 状态：还没成片、等你定（没定过，或者定的那一刻以后有东西变了）、用了、退回了
  const state=decision&&decision.state==='退回'&&(!outOk||redo==='source')?'returned':!outOk?'none':current?(decision.state==='用'?'used':'returned'):'waiting';
  // 以前的版本碰到画面停住的录屏这类，有几秒没做进成片（cut/post.cjs 的 short）
  const s0=Number(raw.source.start)||0,s1=Number(raw.source.duration)||0,r=raw.range;
  const lack=outOk&&spec.intent.time.mode==='不变'&&require('./cut/post.cjs').short({...require('./cut/post.cjs').askedOf(raw.source,r),first:r.first,frames:r.frames,fd:r.frame_dur,until:s1>0?s0+s1:null}).left.length>0;
  return {...spec,...(lack?{lack:true}:{}),spec_sha256:specSha,state,redo,chose:decision?decision.state:'',decision:current?decision:null,
    source_url:srcOk?review.mediaUrl(src.rel,src.st,folder):null,source_missing:!srcOk,source_version:srcOk?ver(src.st):null,
    output_url:outOk?review.mediaUrl(out.rel,out.st,folder):null,output_sha256:outSha};
}
async function list(folder){
  await require('./post-moved.cjs').settle(folder);   // 项目换过地方的，先把以前的决定认回来
  const out=[];
  const dirs=inside.list(folder,HOME).filter(d=>d.dir).map(d=>d.name),seen=new Set();
  for(const d of dirs){const s=json(folder,HOME+'/'+d+'/'+SPEC,MAX_SPEC),id=s&&typeof s.id==='string'&&s.id!==d&&!dirs.includes(s.id)?s.id:d;if(!ID.test(id)||seen.has(id)||s&&s.auto===true)continue;seen.add(id);const j=await job(folder,id);if(j)out.push(j);}   // auto：软件把几件码合在一起当素材用的，不用你看
  const undone=await require('./cut/post-undone.cjs').of(folder).catch(()=>({}));   // 遮挡没做成的
  return out.map(j=>undone[j.id]?{...j,undone:undone[j.id]}:j).sort((a,b)=>b.id.localeCompare(a.id, 'zh', {numeric:true}));   // 新的在前
}
// 点到 后期/<编号>/成片.mp4：这件活真有（活.json 好的），给它的编号；别的视频一律不认，照旧进看片页
function claim(folder,rel){
  const p=inside.parts(rel);if(!p||p.length!==3||p[0]!==HOME||p[2]!==OUT||!ID.test(p[1]))return null;
  const raw=json(folder,HOME+'/'+p[1]+'/'+SPEC,MAX_SPEC);
  return raw?.auto!==true&&cleanSpec(raw,p[1])?{id:p[1]}:null;
}

// ---- 软件自己查一遍 ----
// 结果按「哪件活、成片、意图、原片那一版」记在这个窗口里；同样的一版这次会话里不重查。正在查的同一版不起第二个。全窗口一次只查一件（它是重活）。
const verdicts=new Map(),running=new Map();let queue=Promise.resolve();
function keyOf(folder,j){const s=j.source_version;return [folder,j.id,j.output_sha256||'',j.spec_sha256,s?[s.size,s.mtime,s.ctime,s.ino].join(':'):'-'].join('|');}
// 检查程序给的结果只留页面要用的几样；证据图只认这件活文件夹里的图
// 带 state 的几项页面上一项一行直接摆出来：ok 没问题、warn 提醒（不拦着用）、none 没查、bad 没过；notes 是哪几秒怎么了，frame 是跳过去看的那一帧
function seen(x){
  if(!['ok','warn','none','bad'].includes(x.state))return {};
  return {state:x.state,notes:(Array.isArray(x.notes)?x.notes:[]).filter(n=>n&&typeof n.text==='string'&&n.text.trim()).slice(0,8)
    .map(n=>({text:n.text.trim().slice(0,200),frame:Number.isInteger(n.frame)&&n.frame>=0?n.frame:null}))};
}
function cleanVerdict(folder,id,d,code){
  if(!d||typeof d!=='object')return null;
  if(typeof d.error==='string'&&code===2)return {error:str(d.error,400)||'这次没查成。'};
  if(typeof d.passed!=='boolean'||(code===0)!==d.passed||!HEX.test(d.output_sha256))return null;   // 退出码和结论对不上的不认
  const lines=v=>Array.isArray(v)?v.filter(x=>typeof x==='string'&&x.trim()).slice(0,50).map(x=>x.trim().slice(0,600)):[];
  const items=Array.isArray(d.items)?d.items.filter(x=>x&&typeof x==='object'&&typeof x.name==='string').slice(0,30)
    .map(x=>({name:x.name.slice(0,60),passed:x.passed===true,detail:str(x.detail,300),problems:lines(x.problems).slice(0,20),...seen(x)})):[];
  const evidence=[];
  for(const e of Array.isArray(d.evidence)?d.evidence.slice(0,10):[]){
    if(!e||typeof e!=='object'||typeof e.image!=='string')continue;
    const p=inside.parts(HOME+'/'+id+'/'+e.image);if(!p||p[0]!==HOME||p[1]!==id||!review.isPicture(p[p.length-1]))continue;
    const hit=inside.stat(folder,p.join('/'));if(!hit||!hit.st.isFile()||!hit.rel.startsWith(HOME+'/'+id+'/'))continue;
    evidence.push({label:str(e.label,300),url:review.mediaUrl(hit.rel,hit.st,folder)});
  }
  return {passed:d.passed,problems:lines(d.problems),items,evidence,output_sha256:d.output_sha256,spec_sha256:HEX.test(d.spec_sha256)?d.spec_sha256:''};
}
// 起检查程序。cmd 是 [程序, 参数…]（项目文件夹和编号接在后面）；结束只按自己起的那个进程号（连它起的 ffmpeg 一起）。
function runChecker(o,folder,id){
  return new Promise(ok=>{
    let child,out=[],size=0,done=false,timer;
    const end=v=>{if(done)return;done=true;clearTimeout(timer);if(o.ended&&child)o.ended(child.pid);ok(v);};
    if(o.closed)return end({code:-3,text:'',why:'窗口关了'});   // 关窗口以后排着的不再起
    try{child=spawn(o.cmd[0],[...o.cmd.slice(1),folder,id,'--json'],{cwd:o.root,windowsHide:true,stdio:['ignore','pipe','pipe'],
      env:{...process.env,CREATOR_USER_DIR:store.userDir(),PYTHONIOENCODING:'utf-8',PYTHONDONTWRITEBYTECODE:'1'}});}   // 窗口查的也把验收记录写进用户文件夹，和核心起的一样
    catch(e){return end({code:-1,text:'',why:String(e&&e.message||e)});}
    if(o.started)o.started(child.pid);
    child.stdout.on('data',b=>{size+=b.length;if(size<=MAX_OUT)out.push(b);});
    let err='';child.stderr.on('data',b=>{if(err.length<4000)err+=b.toString('utf8');});
    child.on('error',e=>end({code:-1,text:'',why:String(e&&e.message||e)}));
    child.on('close',code=>end({code,text:size>MAX_OUT?'':Buffer.concat(out).toString('utf8'),why:size>MAX_OUT?'输出太长':err.slice(-400)}));
    timer=setTimeout(()=>{o.kill(child.pid);end({code:-2,text:'',why:'超时'});},o.timeoutMs);
  });
}
// 标准输出里最后一行能读出来的 json
function lastJson(text){const ls=String(text||'').split(/\r?\n/).map(x=>x.trim()).filter(Boolean);for(let i=ls.length-1;i>=0;i--){try{return JSON.parse(ls[i]);}catch{}}return null;}
async function check(o,folder,id){
  const j=await job(folder,id);if(!j)throw Error('这件后期活找不到了。');
  if(!j.output_sha256)return {error:'AI 还没做出成片。'};
  const key=keyOf(folder,j);
  if(verdicts.has(key))return verdicts.get(key);
  if(running.has(key))return running.get(key);
  const job_=queue.then(async()=>{
    if(o.stillHere&&!o.stillHere(folder))return {error:'项目已经换了，没有查。'};
    const r=await runChecker(o,folder,id);
    const got=r.code===0||r.code===1||r.code===2?cleanVerdict(folder,id,lastJson(r.text),r.code):null;
    if(!got){if(o.log)o.log('后期检查没跑成',{code:r.code,why:r.why});return {error:r.code===-2?'检查跑了太久没完，先停下了。可以再查一次。':'这次没查成：检查程序出错退出了。'};}
    // 只记查的正是这一版的结论：排队的工夫成片或活.json 换了，检查程序查的是新的；这次的结论照给页面（页面会再查一次），不记在旧的这一版名下
    if(!got.error&&got.output_sha256===j.output_sha256&&got.spec_sha256===j.spec_sha256)verdicts.set(key,got);
    return got;
  });
  running.set(key,job_);queue=job_.catch(()=>{});
  try{return await job_;}finally{running.delete(key);}
}
// 这一版查过的结果（没查过给 null）：页面打开时先用它，不重起检查
async function known(folder,j){
  if(!j||!j.output_sha256)return null;
  return verdicts.get(keyOf(folder,j))||null;
}

// ---- 你的决定 ----
// 带上页面上看到的那一版成片和活.json 的指纹（seen、seenSpec）：点的那一刻重新算一遍，对不上就不记，让你先看新的。checked 是这一版这个窗口查过而且过了。
// 「用这一版」= 时间线预览和导出时这段原片换成这一版成片（时长改了的那种，是素材栏里多一段能拖进去的片子）；「退回原片」= 照原片用，成片留着，随时能改回用。
// 只在成片、活.json、原片都和点的那一刻一样时算数；后期从来不写原片。
function localIso(d){const z=-d.getTimezoneOffset(),p=n=>String(Math.floor(Math.abs(n))).padStart(2,'0');
  return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+'T'+p(d.getHours())+':'+p(d.getMinutes())+':'+p(d.getSeconds())+(z>=0?'+':'-')+p(z/60)+':'+p(z%60);}
// undone 是页面上写着「没做成」的那一次（post-undone.cjs 的 key），没写着就不带：记的时候要分得出，他看着的是不是最后那一次要求的结果
async function decide(folder,id,state,seen,seenSpec,undone){
  if(state!=='用'&&state!=='退回')throw Error('不认识的决定。');
  const j=await job(folder,id);if(!j)throw Error('这件后期活找不到了。');
  // 选过「用」、现在成片或原片不在了：还能退回。用户不要处理过的那一版了，用不着再对一遍文件，三个指纹照上次记的
  const last=state==='退回'?cleanDecision(store.read(folder,id)):null;
  if(last&&last.state==='用'&&(!j.output_sha256||j.redo==='source'))return record(folder,id,{kind:'creator.post.decision',version:1,job:id,...last,state,at:localIso(new Date()),checked:false},undone);
  if(!j.output_sha256)throw Error('还没有成片，没法定。');
  const out=await sha(folder,j.output,true),spec=await sha(folder,HOME+'/'+where(folder,id)+'/'+SPEC,true);
  if(seen!==out||seenSpec!==spec)throw Error('成片或这件活说要改的地方刚刚又换了，先看看新的再定。');
  const src=j.source_missing?null:await sha(folder,j.source.file,true);
  if(!src||src!==j.source.sha256)throw Error('原片不在了，或者和这件活记的不一样了：这件后期对不上原片，要让 AI 重新做。');
  const v=await known(folder,j);
  return record(folder,id,{kind:'creator.post.decision',version:1,job:id,state,output_sha256:out,spec_sha256:spec,source_sha256:src,at:localIso(new Date()),checked:!!(v&&v.passed===true&&v.output_sha256===out)},undone);
}
// asked：点的这一刻，这件活的要求是哪一版。退回以后又跑过一次的，这次退回不算数，照样提醒；点的时候正在重跑、又没做成而页面上还没写着的，也不算那一次的数（cut/post-undone.cjs 的 asked）。
// 用户定了一次。四样都写进去才算：项目和用户文件夹两边的编号、项目里的副本、用户文件夹里算数的那份、流水里的一笔（post-moved.cjs 靠它们认搬过家的项目）。
// 哪一样写不进去就都换回原样，当场说没有记下，两边不各说各的
async function record(folder,id,data,undone){const {asked:_,...rest}=data,asked=await require('./cut/post-undone.cjs').asked(folder,where(folder,id)||id,undone);data=asked?{...rest,asked}:rest;const was=cleanDecision(store.read(folder,id,true));
  if(data.state==='用'&&!(was&&was.state==='用'))require('./cut/post.cjs').rawForget(folder,id);   // 先记这一笔再记「用」：中间断了，旧的整集开关也不会还算着
  keep(folder,id,{...data,no:Date.now().toString(36)+'-'+crypto.randomBytes(4).toString('hex')},true);return job(folder,id);}
function keep(folder,id,data,copy){
  const rel=HOME+'/'+(where(folder,id)||id)+'/'+MINE,prev=copy?inside.readCapped(folder,rel,MAX_DECISION):null,old=store.read(folder,id,true);let step=0;
  if(copy&&prev?.big)throw Error('原来的决定读不出来，这次没有记下。');
  try{const number=require('./post-moved.cjs').ensure(folder);if(copy)inside.write(folder,rel,JSON.stringify(data,null,1));step=1;store.write(folder,id,data);step=2;
    store.addLog({...data,job:id,number});store.setPending(folder,store.pending(folder).filter(x=>x!==id));require('./post-moved.cjs').mark(folder);
    const raw=lastJson(inside.readCapped(folder,HOME+'/'+(where(folder,id)||id)+'/'+SPEC,1<<20)?.text||'');if(data.state==='用'&&raw&&/透明人物层$/.test(String(raw.note||'')))require('./cut/post.cjs').noteLayers(folder,[id]);}
  catch(e){if(step>=1&&copy)try{if(prev&&!prev.big)inside.write(folder,rel,prev.text);else inside.remove(folder,rel);}catch{}
    if(step>=2)try{if(old)store.write(folder,id,old);else store.drop(folder,id);}catch{}
    throw Error('软件自己的文件夹写不进去，这次没有记下。');}
}
// 这个项目里每件活你定了什么（只读用户文件夹里算数的那份，不算指纹）：给时间线用，它自己再核三样指纹
function decisions(folder){const out={};for(const [id,d] of Object.entries(store.all(folder))){const c=cleanDecision(d);if(c)out[id]=c;}return out;}

async function open(folder,id){const j=await job(folder,id);if(!j)throw Error('这件后期活找不到了。');const u=(await require('./cut/post-undone.cjs').of(folder).catch(()=>({})))[id];return {...j,...(u?{undone:u}:{}),verdict:await known(folder,j)};}
// 没做成的一件遮挡，用户点了「不用遮了」（用着上一次遮罩的是「就用上一次的」）：只记在用户文件夹里。seen 是页面上看到的那一次：点的工夫又做成了、又改过的，先看新的
async function drop(folder,id,seen){const j=await open(folder,id);if(!j.undone||j.undone.key!==seen)throw Error('这件活刚刚又动过，先看看现在的再定。');require('./cut/post.cjs').withdraw(folder,seen);return open(folder,id);}

// 结束检查程序和它起的子进程（ffmpeg）：只按自己起的那个进程号
function killTree(pid){if(!pid)return;if(process.platform==='win32')spawn('taskkill',['/PID',String(pid),'/T','/F'],{windowsHide:true,stdio:'ignore'}).on('error',()=>{});else{require('./kill-tree.cjs').killTree(pid);try{process.kill(pid,'SIGKILL');}catch{}}}
// 记着正在跑的检查程序；关窗口时（main.cjs 的 shutDown）结束它们、排着的不再起。原来窗口关了、软件退了，检查程序连同 ffmpeg 还在后台跑，最多跑满 15 分钟
function tracked(o){const live=new Set();o.started=pid=>{if(pid)live.add(pid);};o.ended=pid=>{live.delete(pid);};
  return ()=>{o.closed=true;for(const pid of live)o.kill(pid);live.clear();};}
// 主进程接上：每一步都带页面打开时的项目文件夹，和现在的不一样就不做；写决定一次只做一件
function register({onProject,stillHere,checking,root,python}){
  const kill=killTree;
  // 自查和截图时可以用 CREATOR_POST_CHECKER 换成一个假的检查程序（平时不认这个变量）
  const fake=checking&&process.env.CREATOR_POST_CHECKER;
  const o={root,kill,timeoutMs:15*60000,stillHere,cmd:fake?[python,'-B',fake]:[python,'-B','-m','plugins.post.checker'],log:(...a)=>console.error(...a)};
  const close=tracked(o);
  let writing=Promise.resolve();
  onProject((f,op,a)=>{a=a&&typeof a==='object'?a:{};
    if(a.folder!==f)return Promise.reject(Error('项目已经换了，回到那个项目再看。'));
    if(op==='list')return list(f);
    if(op==='open')return open(f,a.id);
    if(op==='claim')return claim(f,typeof a.rel==='string'?a.rel:'');
    if(op==='check')return check(o,f,a.id);
    if(op==='decide'){const w=writing.then(()=>decide(f,a.id,a.state,a.seen,a.seen_spec,a.undone));writing=w.catch(()=>{});return w;}
    if(op==='drop'){const w=writing.then(()=>drop(f,a.id,a.seen));writing=w.catch(()=>{});return w;}
    return Promise.reject(Error('软件出了问题，这一步没做成：\x1e不认识的操作。'));});
  return {close};
}

module.exports={sha,film,keep,runChecker,tracked,killTree,HOME,SPEC,OUT,MINE,ID,cleanSpec,cleanDecision,decisionRedo,cleanVerdict,lastJson,list,job,open,drop,claim,check,decide,decisions,register,localIso,_reset:()=>{verdicts.clear();running.clear();shas.clear();queue=Promise.resolve();}};
