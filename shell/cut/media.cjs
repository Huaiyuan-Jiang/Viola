// 时间线页要的素材（主进程）：放视频、音频、图片给页面（creator-cut:// 协议，能拖进度条），取片段上的一串小图、音频波形。
// 只给当前项目文件夹里的文件（inside.cjs 按真实路径判断）。取小图和波形要起 ffmpeg：只解码、不编码视频，进程在工作线程里起（Windows 上建进程会卡主线程），
// 不弹窗口（windowsHide），同一时刻最多两个；窗口关时由原工作线程通过子进程句柄停止。
const {Worker}=require('node:worker_threads');const path=require('node:path');const fs=require('node:fs');
const inside=require('./../inside.cjs');const tags=require('../media-url.js');
const guard=require('../files/guard.cjs');
const VIDEO=new Set(['mp4','mov','mkv','webm','m4v','avi','wmv','flv','ts','mts','m2ts','3gp','mpg','mpeg']);
const AUDIO=new Set(['mp3','wav','m4a','aac','flac','ogg','opus','wma']);
const IMAGE=new Set(['jpg','jpeg','png','gif','webp','bmp','avif','jfif']);
const TYPE={mp4:'video/mp4',m4v:'video/mp4',mov:'video/quicktime',webm:'video/webm',mkv:'video/x-matroska',mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',aac:'audio/aac',flac:'audio/flac',ogg:'audio/ogg',opus:'audio/ogg',
  jpg:'image/jpeg',jpeg:'image/jpeg',jfif:'image/jpeg',png:'image/png',gif:'image/gif',webp:'image/webp',bmp:'image/bmp',avif:'image/avif'};
const ext=n=>{const m=/\.([^./\\]+)$/.exec(String(n||''));return m?m[1].toLowerCase():'';};
const kindOf=n=>{const e=ext(n);return VIDEO.has(e)?'video':AUDIO.has(e)?'audio':IMAGE.has(e)?'image':null;};
// 用哪一份 ffmpeg：平时是 PATH 上找到的第一份（CREATOR_FFMPEG 能指定）。导出试显卡编码时这一份的显卡编码都试不过，就换电脑上别的几份再试；
// 哪份能用显卡编码就 useFfmpeg 换成哪份，这个进程里之后起的 ffmpeg 都用它。
// 不另写找法：有哪几份照统一的找法，onboard-ipc.cjs 的 ffmpegCopies（进程 PATH 从前到后，再找程序那一套在 PATH 以外找到的，软件代装的 programs/ffmpeg
// 永远排最后）。它还没合进来时用下面同样排法的一份（只看 PATH 和代装的那份）
let chosen=null;
// 起程序只用绝对路径：导出、混音这几步用项目里的临时文件夹当当前文件夹，Node 起裸名字时先找当前文件夹，成员往那里放一个
// ffmpeg.exe 就会以窗口的身份、在低完整性之外被起来。裸名字只在 PATH 里写成绝对路径的文件夹中找（跳过 .、相对路径，也就跳过了当前文件夹），找不到回 null
const WIN=process.platform==='win32',MAC=process.platform==='darwin';
const absExe=(name,env=process.env)=>require('../abs-exe.cjs').absExe(name,env,WIN);   // 找法在 shell/abs-exe.cjs，小图辅助进程也用它
// 给子进程的环境：带上 NoDefaultCurrentDirectoryInExePath=1，只在那个子进程自己再起程序时起作用；Node 起程序只看本进程的这个变量，
// 所以挡住「先找当前文件夹」的是上面的 absExe 和 main.cjs 开头那一行
const childEnv=()=>({...process.env,NoDefaultCurrentDirectoryInExePath:'1'});
const ffmpeg=()=>chosen||absExe(process.env.CREATOR_FFMPEG||'ffmpeg')||process.env.CREATOR_FFMPEG||'ffmpeg';
function useFfmpeg(exe){chosen=exe||null;}
const EXE=process.platform==='win32'?'ffmpeg.exe':'ffmpeg',PROBE=process.platform==='win32'?'ffprobe.exe':'ffprobe';
const onboard=()=>require('../onboard-ipc.cjs');
// 软件代装的那份：在才回路径
function ownFfmpeg(env=process.env,name=EXE){const f=path.join(onboard().programsDir(env),'ffmpeg',name);try{return fs.statSync(f).isFile()?f:null;}catch{return null;}}
const isFile=f=>{try{return fs.statSync(f).isFile();}catch{return false;}};
const key=f=>{try{return path.resolve(f).toLowerCase();}catch{return String(f);}};
// ffmpegCopies 的同样排法：PATH 从前到后，代装的那份就算在 PATH 上也排最后，同一个文件只列一次。回 [{path, from}]
function copiesHere(env,name=EXE){const own=ownFfmpeg(env,name),out=[],seen=new Set(own?[key(own)]:[]);
  const pk=Object.keys(env).find(k=>k.toUpperCase()==='PATH')||'PATH';
  for(const d of String(env[pk]||'').split(path.delimiter).filter(Boolean)){const f=path.join(d,name);if(!isFile(f)||seen.has(key(f)))continue;seen.add(key(f));out.push({path:f,from:'path'});}
  if(own)out.push({path:own,from:'own'});
  return out;}
// 要试的几份，回 [{exe, own}]：CREATOR_FFMPEG 指了只认它（再加代装的那份）；不然照 ffmpegCopies 的先后。PATH 上第一份照平时的写法 'ffmpeg'（和平时起进程一样由系统找）
function ffmpegs(env=process.env){
  const own=ownFfmpeg(env);
  if(env.CREATOR_FFMPEG){const set=absExe(env.CREATOR_FFMPEG,env)||env.CREATOR_FFMPEG;return [{exe:set,own:false},...(own&&key(own)!==key(set)?[{exe:own,own:true}]:[])];}
  let list;try{const ob=onboard();list=typeof ob.ffmpegCopies==='function'?ob.ffmpegCopies(env,EXE):copiesHere(env);}catch{list=copiesHere(env);}
  const out=(Array.isArray(list)?list:[]).filter(c=>c&&typeof c.path==='string'&&path.isAbsolute(c.path)).map(c=>({exe:c.path,own:c.from==='own'}));   // 一律绝对路径
  return out.length?out:[{exe:'ffmpeg',own:false}];}
// 读素材用的 ffprobe（导出、倒放、后期都用这一个）：先找正在用的那份 ffmpeg 旁边的，再照同一套找法（ffmpegCopies 传 ffprobe）找电脑上别的几份、
// 软件代装的那份。都没有回 null，不再回一个找不到的名字（原来回 'ffprobe'，起不来时读素材的地方只说素材读不出来，看不出是缺 ffprobe）
function ffprobe(env=process.env){
  const f=ffmpeg();
  if(/[\\/]/.test(f)){const d=path.dirname(f);for(const n of [PROBE,path.basename(f).replace(/ffmpeg/i,'ffprobe')])if(isFile(path.join(d,n)))return path.join(d,n);}
  let list;try{const ob=onboard();list=typeof ob.ffmpegCopies==='function'?ob.ffmpegCopies(env,PROBE):copiesHere(env,PROBE);}catch{list=copiesHere(env,PROBE);}
  const hit=(Array.isArray(list)?list:[]).find(c=>c&&typeof c.path==='string'&&isFile(c.path));
  return hit?hit.path:null;}
// 工作线程：起一个进程，按 mode 收输出。buffer：整份 stdout；peaks：s16le 单声道 8000Hz，每 160 个样本取最大值（每秒 50 个点）；lines：stderr 一行行发回去（导出看进度用）
const RUNNER=`const {workerData:w,parentPort}=require('node:worker_threads');const {spawn}=require('node:child_process');
let c;try{c=spawn(w.exe,w.args,{windowsHide:true,stdio:[w.stdin?'pipe':'ignore','pipe','pipe'],cwd:w.cwd||undefined,env:w.env});}catch(e){parentPort.postMessage({error:String(e)});}
if(c){
// 主线程只发停止请求。用 spawn 返回的对象，进程退出到管道关闭之间也不重用号码。
// hard（苹果）：普通的停止信号 ffmpeg 会先把片子收尾写完才退，大文件要好几秒，读网络盘卡住时干脆不退。这里要的是马上停，半份反正都删，和 Windows 上一样直接结束
const stop=message=>{if(message==="stop"&&c.exitCode===null&&c.signalCode===null&&!c.killed)w.hard?c.kill('SIGKILL'):c.kill();};
parentPort.once('message',stop);
parentPort.unref();
c.on('spawn',()=>parentPort.postMessage({pid:c.pid}));c.on('error',e=>parentPort.postMessage({error:String(e)}));
const out=[];let size=0,tail='',peaks=[],acc=0,cnt=0,carry=null;
c.stdout.on('data',b=>{
  if(w.mode==='peaks'){if(carry){b=Buffer.concat([carry,b]);carry=null;}const n=b.length>>1;if(b.length&1)carry=b.subarray(b.length-1);
    for(let i=0;i<n;i++){const v=Math.abs(b.readInt16LE(i*2));if(v>acc)acc=v;if(++cnt===160){peaks.push(Math.min(255,Math.round(Math.sqrt(acc/32768)*255)));acc=0;cnt=0;}}}
  else if(size<(w.max||64e6)){out.push(b);size+=b.length;}});
c.stderr.on('data',b=>{const s=tail+b.toString('utf8');const parts=s.split(/\\r|\\n/);tail=parts.pop();if(w.mode==='lines'){for(const l of parts)if(l)parentPort.postMessage({line:l});}else if(parts.length)parentPort.postMessage({last:parts.filter(Boolean).slice(-3).join('\\n')});});
c.on('close',code=>{parentPort.off('message',stop);if(cnt)peaks.push(Math.min(255,Math.round(Math.sqrt(acc/32768)*255)));parentPort.postMessage({done:true,code,out:w.mode==='peaks'?Buffer.from(peaks):Buffer.concat(out,size),tail});});}`;
const running=new Set();
// 苹果：窗口被盖住、最小化时系统会把整个软件放慢（App Nap），久不碰电脑还会睡着，导出、转码会停在半路。有 ffmpeg 在跑就跟系统说一声别停，都做完过几秒收回。
// 不在 Electron 里跑（测试）、软件还没准备好时不管
let held=null,holding=0;
function keepAwake(work){let app,blocker;try{({app,powerSaveBlocker:blocker}=require('electron'));}catch{}
  if(!app||!blocker||!app.isReady())return;
  holding++;if(held===null)held=blocker.start('prevent-app-suspension');
  const done=()=>{setTimeout(()=>{if(--holding===0){blocker.stop(held);held=null;}},5000).unref();};work.then(done,done);}
// 苹果：软件被强制结束时 ffmpeg 不会跟着没（它不理会管子断了），接着占处理器、往临时文件里写到编完。旁边守一个 sh，它的标准输入接在软件手里：
// 软件没了那一头就断，它把这个 ffmpeg 结束掉；平常做完先给它一个回车，它什么都不停就退。只守跑过两秒的，取小图、读信息这类一眨眼的不用
function guardOf(pid){let c=null;const late=setTimeout(()=>{try{c=require('node:child_process').spawn('/bin/sh',['-c','read x||kill -9 '+Number(pid)],{stdio:['pipe','ignore','ignore'],detached:true});
    c.on('error',()=>{});c.stdin.on('error',()=>{});c.stdin.unref?.();c.unref();}catch{c=null;}},2000);late.unref?.();
  return ()=>{clearTimeout(late);if(c)try{c.stdin.end('\n');}catch{}c=null;};}
// 苹果的显卡解码从中间读起时，遇到不是从头完整的那种关键帧会整帧解不出来：ffmpeg 只报一句错、丢掉那一帧，退出码照样是 0。结果里记 lost，要画面准的地方看到就用处理器重解
const LOST=/hardware accelerator failed to decode|vt decoder cb/i;
// 进程号只用于记录。停止请求可在进程号回传前排队，重复点击只发一次。
function run(args,o){o=o||{};let killed=false,lost=false,worker;
  const job={kill(){if(killed||!running.has(job))return;killed=true;worker.postMessage('stop');}};
  // 起哪个程序：给了 exe 就只认它（给了空的不拿 ffmpeg 顶上），没给是 ffmpeg；都要找成绝对路径，找不到不起，回「没找到」（code NOFFMPEG）
  const exe=absExe('exe' in o?o.exe:ffmpeg());
  if(!exe){job.promise=Promise.reject(Object.assign(Error('没找到 ffmpeg。'),{code:'NOFFMPEG'}));return job;}
  job.promise=new Promise((ok,bad)=>{let last='';
    worker=new Worker(RUNNER,{eval:true,workerData:{exe,args,mode:o.mode||'buffer',max:o.max,cwd:o.cwd,env:childEnv(),hard:MAC}});
    running.add(job);
    worker.on('message',m=>{if(MAC&&LOST.test(m.line||m.last||m.tail||''))lost=true;
      if(m.pid){if(MAC){const free=guardOf(m.pid);job.promise.then(free,free);}if(o.onPid)o.onPid(m.pid);}
      else if(m.line!=null){last=m.line;if(o.onLine)o.onLine(m.line);}else if(m.last)last=m.last;
      else if(m.error){running.delete(job);bad(Object.assign(Error(/ENOENT/.test(m.error)?'没找到 ffmpeg。':m.error),{code:/ENOENT/.test(m.error)?'NOFFMPEG':'SPAWN'}));}
      else if(m.done){running.delete(job);ok({code:m.code,out:Buffer.from(m.out),last:m.tail||last,killed,...(lost?{lost}:{})});}});
    worker.on('error',e=>{running.delete(job);bad(e);});});
  if(MAC)keepAwake(job.promise);
  return job;}
// 缓存照常读。原片播放期间不再起后台解码，已经启动的工作收完这一趟。
// 页面每两秒续一次。页面意外退出时，最多六秒就能继续。
let idle,resume,expiry,generation=0;
function preview(on){
  if(expiry)clearTimeout(expiry);
  if(on){
    if(!idle)idle=new Promise(resolve=>{resume=resolve;});
    expiry=setTimeout(()=>preview(false),6000);
    expiry.unref?.();
  }else if(idle){
    idle=expiry=null;resume();resume=null;
  }
}
function background(folder,rel,hit,wait=true){   // wait=false：正在放的时候也做（不做就看不见的）
  const ticket=generation;
  return async fn=>{
    while(wait&&idle&&ticket===generation)await idle;
    if(ticket!==generation||!unchanged(folder,rel,hit))
      return {killed:true,code:-1,out:Buffer.alloc(0)};
    return fn();
  };
}
// 这份素材还是不是 hit 那时的样子：做副本要几秒到几分钟，中途同路径换了文件，做好的副本就不能当它的给页面
const unchanged=(folder,rel,hit)=>{const now=media(folder,rel);return !!now&&now.abs===hit.abs&&now.st.size===hit.st.size&&now.st.mtimeMs===hit.st.mtimeMs;};
const stampOf=(folder,rel)=>{const now=media(folder,rel);return now?now.st.size+'|'+now.st.mtimeMs:'';};
// 三分钟还没做完就停，不堵着后面的
async function timed(args){const j=run(args,{max:1e6}),late=setTimeout(()=>j.kill(),180000);try{return await j.promise;}finally{clearTimeout(late);}}
function killAll(){generation++;preview(false);for(const j of running)j.kill();}
// 同一时刻最多两个取图、取波形的进程，其余排队
let active=0;const waiting=[];
function queued(fn){return new Promise((ok,bad)=>{const go=()=>{active++;fn().then(ok,bad).finally(()=>{active--;const n=waiting.shift();if(n)n();});};if(active<2)go();else waiting.push(go);});}
const cache=new Map();const CACHE_MAX=400;
function remember(k,v){if(cache.size>=CACHE_MAX)cache.delete(cache.keys().next().value);cache.set(k,v);return v;}
function media(folder,rel){const p=inside.parts(rel);if(!p||!kindOf(p[p.length-1]))return null;const hit=inside.stat(folder,p.join('/'));return hit&&hit.st.isFile()?hit:null;}
// 片段上的一串小图：从 from 秒到 to 秒，大约每 every 秒一张，排成一行拼成一张 jpg。只解关键帧（快），给页面一个 creator-cut://strip/ 地址
// 自查时设了 CREATOR_CUT_NO_FFMPEG=1 就不起 ffmpeg，不取小图和波形（ffmpeg 起不了或会被别的程序冻住的电脑上用）
const noFfmpeg=()=>process.env.CREATOR_CUT_NO_FFMPEG==='1';
const stripKey=(tag,key)=>'strip|'+tag+'|'+key;
// ts、mpg 的小图、预览副本：以前中间断过十几秒的，后面的画面被 ffmpeg 往前接了，和导出对不上。那样做出来的不再认，名字里多记一笔，更新以后各重做一次
const byClock=abs=>/^(ts|mts|m2ts|mpg|mpeg)$/.test(ext(abs))?['gap']:[];
// 是不是 AV1：只用处理器解（缘由见 export.cjs 的 HW_CODECS），以前用显卡取坏的小图也不再认。直接看文件里写的编码，不起 ffmpeg，现成的小图照样马上出：
// mkv、webm 写在文件开头；mp4、mov 写在 moov 开头，moov 常在文件末尾，一节节跳过去。看不出来的当不是。一份文件看一次，记着，读出错的不记
// 内容还在网盘上没下到本机的，读一下可能要等很久：不在主线程上读，同时最多读两份，2 秒没读回来这一次就当不是，读回来再记住
// 苹果：ProRes 交给系统解码，没有专门硬件的电脑上 ffmpeg 会一直等，不报错也不退，小图条和预览小片就永远停在「正在准备」。处理器解它很轻，也归进来
const SOFT=MAC?/av01|V_AV1|ap(?:c[nhso]|4[hx])/:/av01|V_AV1/;
const av1Files=new Map(),reads=[Promise.resolve(),Promise.resolve()];let turn=0;
function isAv1(hit){const k=[hit.abs,hit.st.size,hit.st.mtimeMs].join('|');
  if(!av1Files.has(k)){if(av1Files.size>=CACHE_MAX)av1Files.delete(av1Files.keys().next().value);const n=turn++%2,p=reads[n]=reads[n].then(()=>readAv1(hit));av1Files.set(k,p);p.then(v=>{if(v===null)av1Files.delete(k);});}
  return new Promise(ok=>{const t=setTimeout(ok,2000);av1Files.get(k).then(v=>{clearTimeout(t);ok(v);});});}
async function readAv1(hit){let fd;try{fd=await fs.promises.open(hit.abs,'r');const b=Buffer.alloc(65536),look=async at=>SOFT.test(b.latin1Slice(0,(await fd.read(b,0,b.length,at)).bytesRead));
    if(await look(0))return true;
    for(let at=0,n=0;n<200&&at+16<=hit.st.size;n++){await fd.read(b,0,16,at);const small=b.readUInt32BE(0),size=small===1?Number(b.readBigUInt64BE(8)):small;
      if(b.latin1Slice(4,8)==='moov')return await look(at);if(size<8)return false;at+=size;}
    return false;
  }catch{return null;}finally{if(fd)fd.close().catch(()=>{});}}
async function strip(folder,rel,o){if(noFfmpeg())return Promise.resolve(null);const hit=media(folder,rel);if(!hit||kindOf(hit.abs)!=='video')return Promise.resolve(null);
  const start=background(folder,rel,hit),av1=await isAv1(hit);
  const h=Math.max(24,Math.min(120,Math.round(o&&o.h||48))),every=Math.max(0.5,Number(o&&o.every)||2),from=Math.max(0,Number(o&&o.from)||0),to=Math.max(from+0.1,Number(o&&o.to)||from+60);
  const count=Math.max(1,Math.min(240,Math.ceil((to-from)/every)));
  const key='s'+require('node:crypto').createHash('sha1').update([hit.abs,hit.st.size,hit.st.mtimeMs,h,every,from,to,...(av1?['av1-cpu']:[]),...byClock(hit.abs)].join('|')).digest('hex').slice(0,16);
  const tag=tags.key(folder),cached=stripKey(tag,key);
  const result={url:'creator-cut://strip/'+tag+'/'+key,count,every:(to-from)/count};
  if(cache.has(cached))return Promise.resolve(result);
  const disk=diskGet(key+'.jpg');if(disk&&disk.length){remember(cached,disk);return Promise.resolve(result);}
  // 长素材只解关键帧（快）；关键帧稀，最后一张以后用最后一帧补满（tpad），不然一行小图后面是黑的
  const keyOnly=to-from>90?['-skip_frame','nokey']:[];
  // -threads 2：解码线程不限时内存占得多（同时两条再翻一倍），限成 2 个，速度差不多、内存小得多
  // 解码交给显卡（hwDec）：出的图逐字节一样，60 秒 HEVC 的一条 CPU 时间约少六分之五；显卡解不了时 ffmpeg 自己退回 CPU，起都起不来就去掉再试一次
  const go=hw=>run(['-hide_banner','-nostdin','-loglevel','error','-threads','2',...hw,...keyOnly,'-dts_delta_threshold','1000000','-ss',String(from),'-t',String(to-from),'-i',hit.abs,
    '-vf','tpad=stop_mode=clone:stop_duration='+(to-from).toFixed(3)+',fps='+(count/(to-from))+',scale=-2:'+h+',tile='+count+'x1','-frames:v','1','-q:v','6','-f','image2pipe','-c:v','mjpeg','-'],{max:16e6}).promise;
  const ok=r=>r.code===0&&r.out.length>0;
  return queued(async()=>{const hw=av1?[]:hwDec();const r=await start(()=>go(hw));if(ok(r)&&!r.lost||!hw.length||r.killed)return r;const again=await start(()=>go([]));if(ok(again)&&!r.lost)hwOff=true;return again;})
    .then(r=>ok(r)?(remember(cached,r.out),diskPut(key+'.jpg',r.out),result):null);}
// 显卡解码：Windows 用 d3d11va（N 卡、A 卡、核显都有），苹果用 videotoolbox，别的系统照旧 CPU；CREATOR_CUT_HWDEC=0 关掉。这次运行里显卡起不来过一次就不再试
let hwOff=false;
const hwDec=()=>hwOff||process.env.CREATOR_CUT_HWDEC==='0'?[]:process.platform==='win32'?['-hwaccel','d3d11va']:process.platform==='darwin'?['-hwaccel','videotoolbox']:[];
// 是不是 ts、mpg 这一类。看内容认，下载来的常有内容是 ts、名字叫 .mp4 的（和 plugins/material/edges.py 的 loose 一样）
function loose(abs){const b=Buffer.alloc(2048);let n=0;try{const f=fs.openSync(abs,'r');try{n=fs.readSync(f,b,0,2048,0);}finally{fs.closeSync(f);}}catch{}
  if(n<1024)return /\.(ts|mts|m2ts|m2t|mpg|mpeg|vob)$/i.test(abs);
  return b.readUIntBE(0,3)===1||[188,192,204].some(size=>{for(let k=0;k<size;k++)if([0,1,2,3,4].every(i=>b[k+size*i]===0x47))return true;return false;});}
// 声音中间断过的地方：[[解出来的声音的第几秒, 空了几秒]]。声音解成一整串的时候空着的不会自己出来，后面整截都早了。
// 和 plugins/material/edges.py 的 holes 同一个算法。没断过的回空的，问不出来回 null
async function holes(abs){let r;try{r=await run(['-v','error','-select_streams','a:0','-show_entries','packet=pts_time,duration_time','-of','csv=p=0',abs],{exe:ffprobe(),max:256e6}).promise;}catch{return null;}
  if(r.code!==0||r.killed)return null;const found=[];let heard=0,last=null;
  for(const row of r.out.toString('latin1').split('\n')){const [at,long]=row.split(',').map(parseFloat);if(!Number.isFinite(at)||!Number.isFinite(long))continue;
    if(last!==null&&at-last>1)found.push([heard,at-last]);heard+=long;last=at+long;}
  return found;}
// 音频波形：每秒 50 个点（0 到 255），整段素材一份，按文件记住
function wave(folder,rel){if(noFfmpeg())return Promise.resolve(null);const hit=media(folder,rel);if(!hit||kindOf(hit.abs)==='image')return Promise.resolve(null);
  const ts=loose(hit.abs);   // 以前中间断过的 ts、mpg，断开以后的波形早了：那样做出来的不再认，名字里多记一笔，更新以后各重做一次
  const key='w|'+hit.abs+'|'+hit.st.size+'|'+hit.st.mtimeMs+(ts?'|gap':'');if(cache.has(key))return Promise.resolve(cache.get(key));
  const wname='w'+require('node:crypto').createHash('sha1').update(key).digest('hex').slice(0,20)+'.bin',disk=diskGet(wname);if(disk)return Promise.resolve(remember(key,{rate:50,peaks:new Uint8Array(disk)}));
  const start=background(folder,rel,hit);
  return queued(()=>start(async()=>{const empty=ts?await holes(hit.abs):[],r=await run(['-hide_banner','-nostdin','-loglevel','error','-dts_delta_threshold','1000000','-i',hit.abs,'-vn','-ac','1','-ar','8000','-f','s16le','-'],{mode:'peaks'}).promise;
      let more=0;for(const [at,long] of empty||[]){const i=Math.round(at*50)+more,n=Math.round(long*50);r.out=Buffer.concat([r.out.subarray(0,i),Buffer.alloc(n),r.out.subarray(i)]);more+=n;}   // 空着的那几秒补成平的
      r.unsure=!empty;return r;}))   // 没问出断没断过的，这次照画，不存盘，下次再问
    .then(r=>{if(ts)start(()=>require('./clock.cjs').jump(hit)).catch(()=>{});return r;})   // 顺手查一遍时刻有没有往回跳过，记下来，点导出的时候不用等
    .then(r=>r.code===0?(r.unsure||diskPut(wname,r.out),remember(key,{rate:50,peaks:new Uint8Array(r.out)})):(r.out.length?remember(key,{rate:50,peaks:new Uint8Array(r.out)}):null));}
function serve(folder,req){
  let u;try{u=new URL(req.url);}catch{return new Response('',{status:400});}
  if(u.host==='strip'){const [,tag,key]=u.pathname.split('/');const b=folder&&tag===tags.key(folder)&&key&&cache.get(stripKey(tag,key));return b?new Response(b,{headers:{'content-type':'image/jpeg','cache-control':'private, max-age=3600'}}):new Response('',{status:404});}
  // 小份副本：只给这个项目的素材转出来的那几份（地址第一段是项目记号，第二段是 proxy() 记下的名字）
  if(u.host==='p'){const [,tag,key]=u.pathname.split('/');const file=folder&&key&&tag===tags.key(folder)&&proxyOk.get(tag+'/'+key);if(!file)return new Response('',{status:404});
    let st;try{st=fs.statSync(file);}catch{proxyOk.delete(tag+'/'+key);return new Response('',{status:404});}return sendFile(req,{abs:file,st},'video/mp4');}
  if(u.host!=='m'||!folder)return new Response('',{status:404});
  // 地址第一段是项目的记号（model.js 的 folderKey）：不是现在打开的这个项目的，一律不给（换项目以后旧页面的同名素材读不到新项目的文件）
  let rel='',key='';try{const p=u.pathname.slice(1).split('/').map(decodeURIComponent);key=p.shift();rel=p.join('/');}catch{}
  if(key!==tags.key(folder))return new Response('',{status:404});
  const hit=media(folder,rel);if(!hit)return new Response('',{status:404});
  return sendFile(req,hit,TYPE[ext(hit.abs)]||'application/octet-stream');
}
// 按请求里的 Range 给一个文件（能拖进度条）。hit 是 {abs, st}
function sendFile(req,hit,type){
  const size=hit.st.size,head={'content-type':type,'accept-ranges':'bytes','access-control-allow-origin':'*','cache-control':'no-cache'};
  const m=/^bytes=(\d*)-(\d*)$/.exec(String(req.headers.get('range')||'').trim());let start=0,end=size-1,status=200;
  if(m&&(m[1]||m[2])){if(m[1]){start=Number(m[1]);end=m[2]?Math.min(Number(m[2]),size-1):size-1;}else start=Math.max(0,size-Number(m[2]));
    if(start>end||start>=size)return new Response('',{status:416,headers:{...head,'content-range':'bytes */'+size}});status=206;head['content-range']='bytes '+start+'-'+end+'/'+size;}
  head['content-length']=String(size?end-start+1:0);
  return new Response(size?inside.stream(hit,start,end):null,{status,headers:head});
}
function setCacheDir(dir){diskDir=dir?path.join(dir,'cut-cache'):null;proxyDir=dir?path.join(dir,'cut-proxy'):null;}
// 小图条、波形存盘：算过一次就放用户目录的 cut-cache，再开软件、再开这个项目时直接读，不再起 ffmpeg。
// 按真实路径、大小、修改时间和取法认（文件改了就是另一份），总量超过 300 MB 删最久没用的
let diskDir=null,diskWrites=0;const DISK_MAX=300*1024**2;
function diskGet(name){if(!diskDir)return null;const f=path.join(diskDir,name);try{const b=fs.readFileSync(f);const now=new Date();try{fs.utimesSync(f,now,now);}catch{}return b;}catch{return null;}}
function diskPut(name,buf){if(!diskDir||!buf||!buf.length)return;try{fs.mkdirSync(diskDir,{recursive:true});const f=path.join(diskDir,name);fs.writeFileSync(f+'.part',buf);fs.renameSync(f+'.part',f);
  if(diskWrites++%20===0)prune(diskDir,DISK_MAX,/\.(jpg|bin)$/);}catch{}}
function prune(dir,max,re){try{const all=fs.readdirSync(dir).filter(n=>re.test(n)).map(n=>{const f=path.join(dir,n);const st=fs.statSync(f);return {f,size:st.size,t:st.mtimeMs};}).sort((a,b)=>a.t-b.t);
  let total=all.reduce((n,x)=>n+x.size,0);all.pop();for(const x of all){if(total<=max)break;try{fs.unlinkSync(x.f);total-=x.size;}catch{}}}catch{}}
// ---- 预览用的小份副本（代理片，设置里的 cutProxy，默认关，要用时在设置里打开）----
// HEVC、AV1 这类和大于 1080p 的视频，剪辑页播放器放一份 540p 的 H.264：显卡进程、渲染进程里每个解码器小很多。导出、取帧、量时长、小图条、波形照旧用原片。
// 只用显卡编码（N 卡全程在显卡上：cuda 解码、缩小、h264_nvenc；别的显卡 d3d11va 解码，h264_qsv 或 h264_amf 编码），都转不了就照旧放原片，不用处理器编码。
// 起点不是 0 的片源不转（换成副本以后时间会差开头那一截）。一次只转一份，放用户目录的 cut-proxy，按真实路径、大小、修改时间认；总量超过 2 GB 删最久没用的。
let proxyDir=null,proxyChain=Promise.resolve(),proxyEnc,proxyFails=0;const proxyJobs=new Map(),proxyOk=new Map();const PROXY_MAX=2*1024**3;
const PROXY_ENCODERS=MAC?['h264_videotoolbox']:['h264_nvenc','h264_qsv','h264_amf'];   // Mac 上只有系统的硬件编码 videotoolbox，别的几家不白试
// videotoolbox 只给平均码率：-maxrate 是按每秒的数据量卡死，系统嫌超了可以丢帧，ffmpeg 对丢掉的帧一声不吭，别家也报过大码率时卡住；-bufsize 它不看。
// -qmin、-qmax 写成 -1 是不管：ffmpeg 6.1 会把通用的默认值 2 到 31 当真，码率就不听话了
const VT_FREE=['-qmin','-1','-qmax','-1'];
const capFor=(enc,max,buf)=>enc==='h264_videotoolbox'?VT_FREE:['-maxrate',max,'-bufsize',buf];
function proxyArgs(enc,how,abs,out){const tail=['-map','0:v:0','-map','0:a:0?','-g','15','-bf','0','-b:v','1500k',...capFor(enc,'3000k','3000k'),'-c:a','aac','-b:a','128k','-ac','2','-movflags','+faststart','-f','mp4','-y',out];
  const head=['-hide_banner','-nostdin','-loglevel','error','-dts_delta_threshold','1000000'];   // 最后那个数：中间断过十几秒的 ts 照原来的时刻转，和导出对得上（export.cjs 的 GAP）
  // 一个线程、少留几帧（-extra_hw_frames、-surfaces、不往前看）：峰值内存小一截，CPU 时间也不多花
  if(how==='cuda')return [...head,'-threads','1','-hwaccel','cuda','-hwaccel_output_format','cuda','-extra_hw_frames','2','-i',abs,'-filter_threads','1','-vf','scale_cuda=-2:540:format=nv12',
    '-c:v',enc,'-preset','p1','-rc-lookahead','0','-surfaces','4','-delay','0',...tail];
  return [...head,...(how==='cpu'?[]:hwDec()),'-i',abs,'-vf','scale=-2:540,format=nv12','-c:v',enc,...(enc==='libx264'?['-preset','ultrafast']:[]),...tail];}
// 高 720 以上又没标颜色矩阵（或 BT.709 只标了一半）的，浏览器照 BT.709 读；缩成 540p 以后它会改照 BT.601 猜，颜色就变了：把 BT.709 写进副本
const plainTag=info=>{const v=/Stream #[^\n]*?Video: ([^\n]*?), (\d{2,5})x(\d{2,5})/.exec(info);return v&&Number(v[3])>=720&&!/bt709|bt470bg|smpte170m|bt2020|fcc|smpte240m|smpte2084|arib-std-b67/.test(v[1].replace(/bt709\/\S*unknown\S*/,''))?['-bsf:v','h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1']:[];};
// 先后试哪几种解码。AV1 只用处理器解（缘由见 export.cjs 的 HW_CODECS），编码照旧用显卡
const proxyWays=(enc,info)=>/Stream #[^\n]*?Video: av1\b/i.test(info)||MAC&&/Stream #[^\n]*?Video: prores\b/i.test(info)?['cpu']:enc==='h264_nvenc'&&!turned(info)?['cuda','plain']:['plain'];
// 要不要转：不是 H.264（或比 1080p 大）、起点是 0
// must：播放器说原片没有画面。不管什么编码、多大都转；起点不是 0 的也转（原片反正放不了，副本从头算起，和导出对得上）
function wantProxy(info,must){const v=/Stream #[^\n]*?Video: (\w+)[^\n]*?, (\d{2,5})x(\d{2,5})/.exec(info);if(!v)return false;const s=/start: (-?[\d.]+)/.exec(info);if(!must&&s&&Math.abs(Number(s[1]))>0.001)return false;
  if(alphaOf(info)||/alpha_mode\s*:\s*1/i.test(info))return false;   // 带透明的：副本是不透明的，换上去会把下面的画面盖成黑的
  if(must)return true;
  return v[1].toLowerCase()!=='h264'||Number(v[2])*Number(v[3])>1920*1088;}
// 带透明、浏览器又放不了的视频（ProRes 4444、QuickTime Animation 这类；VP8、VP9 的透明浏览器自己认）：回 {w, h, matrix}，别的回 null。
// matrix 是没标颜色矩阵时照哪一种读，和导出同一个算法（export.cjs 的 mediaInfo）
function alphaOf(info){const v=/Stream #[^\n]*?Video: (\w+)[^\n]*?, ((?:yuva|rgba|bgra|argb|abgr|gbrap|ya)\w*)(\([^)]*\))?[^\n]*?, (\d{2,5})x(\d{2,5})/.exec(info);
  if(!v||/^(vp8|vp9)$/i.test(v[1]))return null;const flip=turnBy(info)%180===90,w=Number(v[flip?5:4]),h=Number(v[flip?4:5]);
  return {w,h,matrix:/^yuva/.test(v[2])&&!/bt709|bt470bg|smpte170m|bt2020|fcc|smpte240m/.test(v[3]||'')?(Number(v[5])>=720?'bt709':'bt601'):null};}
// 手机竖拍的片子带旋转标记（displaymatrix: rotation of -90.00 degrees，旧版 ffmpeg 写 rotate : 90）：cuda 那一路 ffmpeg 转不了 cuda 帧、却把标记抹掉，
// 副本横倒；这种只走 plain（d3d11va 解码、scale 在处理器里，ffmpeg 照标记转正）
function turnBy(info){const m=/rotation of (-?[\d.]+) degrees/.exec(info)||/rotate\s*:\s*(-?[\d.]+)/.exec(info);return m?Math.round(Math.abs(Number(m[1])))%360:0;}
const turned=info=>turnBy(info)>0;
function probeInfo(abs){const lines=[];return module.exports.run(['-hide_banner','-nostdin','-i',abs],{mode:'lines',onLine:l=>{if(lines.length<300)lines.push(l);}}).promise.then(()=>lines.join('\n'),()=>'');}
const sizeOf=f=>{try{return fs.statSync(f).size;}catch{return 0;}};
// must 给了就是上面那种非转不可的（mustProxy 记这件活的 {say, stopped, run}）：显卡编不了用处理器编（libx264）；显卡解码设备建不起来的电脑（虚拟机、远程、只有基本显示驱动）
// ffmpeg 会直接退出、不会自己改用处理器，所以每种编码器最后都再用处理器解一遍。转了一截才坏的只再试一次，不拿长片一遍遍从头转
async function makeProxy(abs,file,start,same,must,given){const info=given||await start(()=>probeInfo(abs));if(typeof info!=='string'||!wantProxy(info,!!must))return false;fs.mkdirSync(proxyDir,{recursive:true});const tmp=file+(must?'.now':'')+'.part';
  const d=/Duration: (\d+):(\d+):([\d.]+)/.exec(info),total=d?d[1]*3600+d[2]*60+ +d[3]:0;let late=0,got=0;
  // 断线重连后时刻退到比开头还早的 ts，会被读成隔着一天多（clock.cjs 的 FAR）：照文件的时刻转要转半个多小时，后面排着的也都等着。这一种让 ffmpeg 自己接上，几秒就好；说不准的那一截本来就不让打码、不让出片
  const skip=total>47000&&(await start(()=>require('./clock.cjs').jump({abs,st:fs.statSync(abs)})))?.far;if(must)must.say(0,total);
  const onLine=l=>{const m=/^out_time_us=(\d+)/.exec(l);if(m&&total)must.say(got=Math.min(99,Math.floor(m[1]/1e4/total)));};
  for(const enc of must?[...new Set([proxyEnc,...PROXY_ENCODERS,'libx264'].filter(Boolean))]:proxyEnc?[proxyEnc]:PROXY_ENCODERS)for(const how of [...new Set([...proxyWays(enc,info),...(must||MAC?['cpu']:[])])]){
    if(must&&must.stopped)return null;got=0;const all=proxyArgs(enc,how,abs,tmp),g=all.indexOf('-dts_delta_threshold'),a=skip&&g>=0?all.toSpliced(g,2):all,args=[...(must?['-progress','pipe:2','-nostats']:[]),...a.slice(0,-2),...plainTag(info),...a.slice(-2)];
    const r=await start(()=>{const j=module.exports.run(args,must?{mode:'lines',onLine,max:1e6}:{max:1e6});if(must){must.run=j;if(must.stopped)j.kill();}return j.promise;});
    if(r.code===0&&!r.lost&&sizeOf(tmp)>0&&same()){fs.renameSync(tmp,file);if(enc!=='libx264')proxyEnc=enc;prune(proxyDir,PROXY_MAX,/\.mp4$/);return true;}
    try{fs.unlinkSync(tmp);}catch{}if(r.killed||!same())return null;if(r.lost)got=0;if(got>=5&&++late>=2)return false;}
  if(must)return false;
  if(!proxyEnc&&++proxyFails>=2)proxyEnc=null;   // 两份片子换遍显卡编码器都转不成：这次运行不再转（不用处理器编码）
  return false;}
// 副本叫什么：哪一份素材（路径、大小、改动时间）、哪一种。p 是小份的，末两项是转法：以前用显卡解 AV1 转坏的、没写颜色标签的那几份不再认；c 是只补颜色标签的
const copyName=(kind,hit)=>kind+require('node:crypto').createHash('sha1').update([hit.abs,hit.st.size,hit.st.mtimeMs,...(kind==='p'?['av1-cpu','bt709']:[]),...byClock(hit.abs)].join('|')).digest('hex').slice(0,20);
// 回 {url}（转好了），或 null（不用转、转不了，放原片）。同一份片子同时只转一次
function proxy(folder,rel){if(noFfmpeg()||!proxyDir||proxyEnc===null)return Promise.resolve(null);const hit=media(folder,rel);if(!hit||kindOf(hit.abs)!=='video')return Promise.resolve(null);
  const key=copyName('p',hit),file=path.join(proxyDir,key+'.mp4'),tag=tags.key(folder);
  const done=()=>{proxyOk.set(tag+'/'+key,file);const now=new Date();try{fs.utimesSync(file,now,now);}catch{}return {url:'creator-cut://p/'+tag+'/'+key};};
  const same=()=>unchanged(folder,rel,hit);
  if(sizeOf(file)>0)return Promise.resolve(done());
  if(proxyJobs.has(key))return proxyJobs.get(key).then(ok=>ok&&same()?done():null);
  const start=background(folder,rel,hit);
  const job=proxyChain.then(()=>makeProxy(hit.abs,file,start,same)).catch(()=>false);proxyChain=job;proxyJobs.set(key,job);job.finally(()=>proxyJobs.delete(key));
  return job.then(ok=>ok&&same()?done():null);}
// 播放器说原片没有画面（没有显卡解码的电脑上，HEVC 只剩声音；ProRes 哪台都放不了）：不看设置，马上做一份，正在放也做。单独排一条队，不挡带透明的副本。
// 回 {url}；转不了回 {clear:true, plain:true}（同一份不再试，免得长片一遍遍重转）；本来就没有画面的（只有声音、封面图）、素材换了、停了回 null。
// bad：做好的那份也放不出来，重做一次（被清掉、文件已经不在的不算做坏）。say(p, 总秒数) 报百分之几，排队时先报 0
const mustNo=new Set(),mustAgain=new Set(),mustJobs=new Map();let mustChain=Promise.resolve();
async function mustProxy(folder,rel,bad,say){if(noFfmpeg()||!proxyDir)return null;const hit=media(folder,rel);if(!hit||kindOf(hit.abs)!=='video')return null;
  const key=copyName('p',hit),file=path.join(proxyDir,key+'.mp4'),tag=tags.key(folder),same=()=>unchanged(folder,rel,hit);
  if(bad&&sizeOf(file)>0&&!mustJobs.has(key)){if(mustAgain.has(key))mustNo.add(key);else{mustAgain.add(key);try{fs.unlinkSync(file);}catch{}}}
  if(mustNo.has(key))return {clear:true,plain:true};
  if(!sizeOf(file)){let j=mustJobs.get(key);if(j&&j.stopped)j=null;   // 停掉的那件要等前面的做完才收尾：又要用了就另开一件，不接它
    if(!j){const start=background(folder,rel,hit,false),says=new Set(),own=j={folder,rel,says,pct:-1,total:0,stopped:false,run:null,say(p,total){own.pct=p;if(total)own.total=total;for(const f of says)f(p,own.total);}};mustJobs.set(key,j);
      own.done=(async()=>{const info=await start(()=>probeInfo(hit.abs));if(typeof info!=='string'||own.stopped)return null;if(!info)return false;if(!info.split('\n').some(l=>/Stream #.*Video: /.test(l)&&!/attached pic/.test(l)))return null;if(!wantProxy(info,true))return false;
        own.say(0);const mine=mustChain.then(()=>own.stopped?null:makeProxy(hit.abs,file,start,same,own,info));mustChain=mine.catch(()=>{});return mine;})().catch(()=>false).finally(()=>{if(mustJobs.get(key)===own)mustJobs.delete(key);});}
    if(say){j.says.add(say);if(j.pct>=0)say(j.pct,j.total);}
    const ok=await j.done;if(!same()||ok===null)return null;if(!ok){mustNo.add(key);return {clear:true,plain:true};}}
  proxyOk.set(tag+'/'+key,file);const now=new Date();try{fs.utimesSync(file,now,now);}catch{}return {url:'creator-cut://p/'+tag+'/'+key+(mustAgain.has(key)?'?again':'')};}
// 时间线上还用着哪些（rels 不给就是这个项目的都留）：别的项目的、已经删掉的不接着转，在排队的也不转了
function keepProxies(folder,rels){for(const j of mustJobs.values())if(j.folder!==folder||rels&&!rels.includes(j.rel)){j.stopped=true;if(j.run)j.run.kill();}}
// 颜色标签只写了一半的视频（export.cjs 的 mediaInfo 判的 retag）：画面一个字节不动，只把码流里的颜色标签补全，浏览器才照导出那样解。
// 几秒就好；800 MB 以上的不做（盘上要多一份一样大的）。回 {url} 或 null（放原片）。at 是量标签那时的 stampOf：量完以后换过文件的，标签不是它的，不做
let tagChain=Promise.resolve();
async function tagCopy(folder,rel,tag,at){if(noFfmpeg()||!proxyDir||!tag)return null;const hit=media(folder,rel);if(!hit||kindOf(hit.abs)!=='video'||hit.st.size>800*1024**2||at!==undefined&&at!==stampOf(folder,rel))return null;
  const key=copyName('c',hit),file=path.join(proxyDir,key+'.mp4'),mark=tags.key(folder)+'/'+key;
  const done=()=>{proxyOk.set(mark,file);const now=new Date();try{fs.utimesSync(file,now,now);}catch{}return {url:'creator-cut://p/'+mark};};
  if(sizeOf(file)>0)return done();
  if(!proxyJobs.has(key)){const start=background(folder,rel,hit,false),job=tagChain.then(async()=>{fs.mkdirSync(proxyDir,{recursive:true});const tmp=file+'.part';
      for(const sound of ['copy','aac']){const r=await start(()=>timed(['-hide_banner','-nostdin','-loglevel','error','-dts_delta_threshold','1000000','-i',hit.abs,'-map','0:v:0','-map','0:a:0?','-c:v','copy','-c:a',sound,
          '-bsf:v',`${tag.codec}_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=${tag.matrix}:video_full_range_flag=${tag.full?1:0}`,
          ...(tag.codec==='hevc'?['-tag:v','hvc1']:[]),'-movflags','+faststart-write_colr','-f','mp4','-y',tmp]));
        if(r.code===0&&sizeOf(tmp)>0&&unchanged(folder,rel,hit)){fs.renameSync(tmp,file);prune(proxyDir,PROXY_MAX,/\.mp4$/);return true;}
        try{fs.unlinkSync(tmp);}catch{}if(r.killed)return false;}
      return false;}).catch(()=>false);tagChain=job;proxyJobs.set(key,job);job.finally(()=>proxyJobs.delete(key));}
  return await proxyJobs.get(key)&&unchanged(folder,rel,hit)?done():null;}
// 页面说换上的那份（小份的、补标签的）放不出来：删掉，下次再做；这次先放原片
function dropCopy(folder,rel){const hit=media(folder,rel);if(!hit||!proxyDir)return null;
  for(const kind of ['p','c']){const key=copyName(kind,hit);proxyOk.delete(tags.key(folder)+'/'+key);try{fs.unlinkSync(path.join(proxyDir,key+'.mp4'));}catch{}}return null;}
// ---- 透明层的预览副本 ----
// 叠在实拍上的透明层（anim 叠加层、抠出来的人物，都是 ProRes 4444）浏览器解不了，剪辑页里整层看不见，导出却有。
// 转一份 H.264 给播放器：一帧拆成并排两半，一半是乘过透明度的颜色，一半是透明那一层（白是不透明），player.js 画的时候合回去。
// 先用显卡编码，都用不了才用处理器（和导出一样，没有显卡编码的电脑也要看得见；叠加层只有几秒到几十秒）。和小份副本同一个文件夹、同一套清理；
// 不看「预览用小份副本」开没开，不转就看不见。横的上下摆、竖的左右摆，免得超出编码器的宽高。
function alphaSize(a){const k=Math.min(1,1920/Math.max(a.w,a.h),1088/Math.min(a.w,a.h)),even=n=>Math.max(2,Math.round(n*k/2)*2);return {w:even(a.w),h:even(a.h),stack:a.w>=a.h?'v':'h'};}
function alphaArgs(enc,a,abs,out){const s=alphaSize(a);
  return ['-hide_banner','-nostdin','-loglevel','error','-threads','2','-i',abs,'-filter_complex',
    `[0:v:0]scale=${s.w}:${s.h}:flags=bicubic${a.matrix?':in_color_matrix='+a.matrix:''},format=gbrap,premultiply=inplace=1,split[a][b];[a]format=gbrp[c];[b]alphaextract,format=gbrp[d];`+
    `[c][d]${s.stack==='v'?'vstack':'hstack'}=shortest=1,setsar=1,scale=out_color_matrix=bt709:out_range=tv,format=nv12[v]`,
    '-map','[v]','-map','0:a:0?','-c:v',enc,...(enc==='libx264'?['-preset','ultrafast']:[]),'-g','12','-bf','0','-b:v','12M',...capFor(enc,'24M','24M'),'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-color_range','tv',
    '-c:a','aac','-b:a','128k','-ac','2','-movflags','+faststart','-f','mp4','-y',out];}
async function makeAlpha(abs,file,a,start,same){fs.mkdirSync(proxyDir,{recursive:true});const tmp=file+'.part';
  for(const enc of [...new Set([proxyEnc,...PROXY_ENCODERS,'libx264'].filter(Boolean))]){const r=await start(()=>timed(alphaArgs(enc,a,abs,tmp)));
    if(r.code===0&&sizeOf(tmp)>0&&same()){fs.renameSync(tmp,file);if(enc!=='libx264')proxyEnc=enc;prune(proxyDir,PROXY_MAX,/\.mp4$/);return true;}
    try{fs.unlinkSync(tmp);}catch{}if(r.killed||!same())return false;}
  return false;}
// 回 {url, stack, w, h}（w、h 是原片的宽高，摆位置照它算）；带透明却转不了回 {clear:true}；不是带透明的、读不出来的回 null
const alphaInfo=new Map(),alphaRedone=new Set(),alphaFile=new Map();let alphaChain=Promise.resolve();   // 单独排队：小份副本那条队在放的时候会停下来等
async function alphaCopy(folder,rel,bad=false){if(noFfmpeg()||!proxyDir)return null;const hit=media(folder,rel);if(!hit||kindOf(hit.abs)!=='video')return null;
  const key='a'+require('node:crypto').createHash('sha1').update([hit.abs,hit.st.size,hit.st.mtimeMs].join('|')).digest('hex').slice(0,20),first=path.join(proxyDir,key+'.mp4'),again=path.join(proxyDir,key+'_2.mp4'),tag=tags.key(folder);
  if(bad&&!proxyJobs.has(key)&&alphaRedone.has(key))return {clear:true};
  const start=background(folder,rel,hit,false),same=()=>unchanged(folder,rel,hit),file=()=>alphaFile.get(key)||(sizeOf(again)>0?again:first);
  if(proxyJobs.has(key))await proxyJobs.get(key);
  if(!alphaInfo.has(key)){const info=await start(()=>probeInfo(hit.abs));if(typeof info!=='string'||!info)return null;const s=/start: (-?[\d.]+)/.exec(info);
    if(alphaInfo.size>200)alphaInfo.clear();const a=alphaOf(info);alphaInfo.set(key,a&&s&&Math.abs(Number(s[1]))>0.001?{late:true}:a);}
  const a=alphaInfo.get(key);if(!a)return null;if(a.late)return {clear:true};   // 起点不是 0：换成副本时间会错开，不转
  // 重做过的换个地址和文件名：浏览器照地址记着读过的内容，地址不变还会拿坏的那份；坏的那份正被占着删不掉时也不会又拿到它
  const done=()=>{const at=file();proxyOk.set(tag+'/'+key,at);const now=new Date();try{fs.utimesSync(at,now,now);}catch{}return {url:'creator-cut://p/'+tag+'/'+key+(at===again?'?again':''),stack:alphaSize(a).stack,w:a.w,h:a.h};};
  if(bad&&!proxyJobs.has(key)){const was=file();alphaRedone.add(key);alphaFile.set(key,was===again?first:again);proxyOk.delete(tag+'/'+key);for(const f of [was,file()])try{fs.unlinkSync(f);}catch{}}   // 页面说这份副本放不出来：删掉重做一次
  if(sizeOf(file())>0)return done();
  if(!proxyJobs.has(key)){const job=alphaChain.then(()=>makeAlpha(hit.abs,file(),a,start,same)).catch(()=>false);alphaChain=job;proxyJobs.set(key,job);job.finally(()=>proxyJobs.delete(key));}
  if(!await proxyJobs.get(key))return same()?{clear:true}:null;return same()?done():null;}   // 做的时候换了文件：这份不是它的，页面过一会儿照新的再问
// 素材面板：项目里的视频、音频、图片（最多 6 层、2000 个），点开头的文件夹和 时间线/ 不进
function subtitleFile(folder,rel){
  if(typeof rel!=='string'||!/\.(srt|vtt)$/i.test(rel))return null;
  const hit=guard.resolve(folder,rel);
  return guard.plain(folder,hit)?hit:null;   // 只有一个名字的普通文件，或者项目登记过的引用素材
}
function readSubtitle(folder,rel){
  const hit=subtitleFile(folder,rel);
  if(!hit)throw Error('只能导入项目里的 SRT 或 VTT 字幕文件。');
  const fd=fs.openSync(hit.abs,fs.constants.O_RDONLY|(fs.constants.O_NOFOLLOW||0));
  try{
    const before=fs.fstatSync(fd);
    if(!before.isFile()||(before.nlink!==1&&!guard.registered(folder,hit))||before.dev!==hit.st.dev||before.ino!==hit.st.ino)throw Error(inside.OUT);
    if(before.size>4*1024*1024)throw Error('字幕文件太大（超过 4 MB）。');
    const raw=Buffer.alloc(before.size);
    for(let pos=0;pos<raw.length;){
      const n=fs.readSync(fd,raw,pos,raw.length-pos,pos);
      if(!n)throw Error('这个字幕文件不在了。');
      pos+=n;
    }
    const after=subtitleFile(folder,rel)?.st;
    if(!after||['dev','ino','size','mtimeMs','ctimeMs'].some(k=>before[k]!==after[k]))throw Error(inside.OUT);
    try{return new TextDecoder('utf-8',{fatal:true}).decode(raw);}
    catch{return new TextDecoder('gbk').decode(raw);}
  }finally{fs.closeSync(fd);}
}
function list(folder,ls){
  const out=[];
  // 生成的字卡、垫乐和换卡声也能再用。只进入这个子目录，不枚举时间线的存档和检查结果。
  const queue=[['时间线/处理过的素材',2],['',0]];
  let dirs=0;
  while(queue.length&&out.length<2000&&dirs<3000){
    const [rel,depth]=queue.shift();
    if(rel&&!guard.resolve(folder,rel)?.st.isDirectory())continue;
    dirs++;
    for(const i of ls(folder,rel)){
      if(i.name.startsWith('.'))continue;
      const r=rel?rel+'/'+i.name:i.name;
      if(i.dir){
        if(depth<6&&r!=='时间线'&&i.name!=='node_modules'&&!(MAC&&r==='原片备份'))queue.push([r,depth+1]);
        continue;
      }
      const kind=kindOf(i.name)||(/\.(srt|vtt)$/i.test(i.name)?'subtitle':null);
      if(!kind)continue;
      const hit=guard.resolve(folder,r);
      if(!guard.plain(folder,hit))continue;   // 硬链接不列，项目登记过的引用素材除外（引用素材建的项目媒体栏原来是空的）
      out.push({rel:r,kind,size:hit.st.size,mtime:Math.round(hit.st.mtimeMs)});
      if(out.length>=2000)break;
    }
  }
  return out;
}
const url=(folder,rel)=>'creator-cut://m/'+tags.key(folder)+'/'+String(rel).split('/').map(encodeURIComponent).join('/');
module.exports={VT_FREE,absExe,childEnv,ffprobe,ffmpegs,useFfmpeg,ownFfmpeg,run,killAll,preview,strip,holes,loose,wave,proxy,_wantProxy:wantProxy,_turned:turned,_proxyWays:proxyWays,_proxyArgs:proxyArgs,alphaCopy,mustProxy,keepProxies,_plainTag:plainTag,tagCopy,stampOf,dropCopy,_copyName:copyName,_alphaOf:alphaOf,_alphaSize:alphaSize,setCacheDir,serve,list,readSubtitle,kindOf,url,ffmpeg,VIDEO,AUDIO,IMAGE};
