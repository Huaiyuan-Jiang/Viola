// 资源管理器里点开的视频、音频、图片，软件里直接放不了的，先转一份能放的（主进程这边）。
// 先用 ffprobe 看清楚是什么：软件里的播放器（Chromium）能放的照旧直接放原文件（preview.cjs 给地址）；
// 只是外壳不对（.avi、.flv、.ts 里装的是 8 位 H.264）的，换个外壳（不重新编码，几秒钟）；
// 画面编码放不了的（HEVC 在没有硬件解码的电脑上、ProRes、10 位 H.264、WMV、MPEG-2……）用显卡编码器转成 1080p 以内的 H.264：
// N 卡先走 cuda（解码、缩小、h264_nvenc 全在显卡上），不行走 d3d11va 解码加显卡编码；核显 h264_qsv、A 卡 h264_amf。
// 显卡编码器都编不成就退回处理器编码（没有独立显卡的电脑也要出得了片），画质档和码率上限照 N 卡那一档；转成的告诉页面是处理器转的（cpu）。
// 声音放不了的（wma、aiff、amr、ALAC……）转成 AAC；图（tif、heic、psd）解一帧存成 png。
// 转出来的放窗口用户目录的 files-play，不写进项目文件夹；按真实路径、大小、修改时间认，同一份只转一次；总共超过 4 GB 删最久没用的。
// 读哪个文件只经 guard.cjs（逐层查链接和目录联接），地址 creator-media://x/<项目记号>/<名字> 只给当前项目转出来的那几份。
// 一次只转一份；页面关了预览就停（stop），按自己起的进程号结束。进程在工作线程里起，借 shell/cut/media.cjs 的 run（窗口关时它的 killAll 一起结束）。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const guard=require('./guard.cjs');const tags=require('../media-url.js');const inside=require('../inside.cjs');
const cutMedia=require('../cut/media.cjs');

const list=s=>new Set(s.split(' '));
const VIDEO_EXT=list('mp4 m4v mov mkv webm ogv ts avi wmv flv mts m2ts mxf 3gp 3g2 mpg mpeg m2v vob f4v asf rm rmvb divx dv');
const AUDIO_EXT=list('mp3 wav m4a aac flac ogg oga opus weba wma aif aiff aifc amr ape ac3 eac3 dts mka m4b caf au');
const IMAGE_EXT=list('tif tiff heic heif psd tga');   // 别的图（jpg、png、webp……）播放器自己就能显示，不经这里
// 播放器能直接放的：外壳、画面编码、声音编码
const DIRECT_BOX=list('mp4 m4v mov webm');
const TRY_BOX=list('mkv');                            // 能不能放看这台电脑上的播放器，先试，放不了再换外壳
const DIRECT_AUDIO_BOX=list('mp3 wav m4a aac flac ogg oga opus weba');
const AUDIO_OK=list('aac mp3 opus vorbis flac pcm_s16le pcm_s24le pcm_s32le pcm_f32le pcm_u8');
const PIX_8=list('yuv420p yuvj420p');
// N 卡显卡解码（cuda）认得的画面编码；ProRes、未压缩的 AVI、WMV 这些显卡解不了，不先走 cuda 那一路白试一次（试播 ProRes 先试 cuda 失败再走 plain，多起一次 ffmpeg）
const CUDA_DEC=list('h264 hevc vp8 vp9 mpeg1video mpeg2video mpeg4 vc1 mjpeg');
const ext=n=>{const m=/\.([^./\\]+)$/.exec(String(n||''));return m?m[1].toLowerCase():'';};
function kindOfExt(e){return VIDEO_EXT.has(e)?'video':AUDIO_EXT.has(e)?'audio':IMAGE_EXT.has(e)?'image':null;}

const ffmpeg=()=>cutMedia.ffmpeg();
// ffprobe 和 ffmpeg 放在一起（软件自己装的、或者电脑上本来有的）；单独指定了就用指定的
function ffprobe(){
  if(process.env.CREATOR_FFPROBE)return process.env.CREATOR_FFPROBE;
  const f=ffmpeg();return /ffmpeg(\.exe)?$/i.test(f)&&/[\\/]/.test(f)?f.replace(/ffmpeg(\.exe)?$/i,(m,x)=>'ffprobe'+(x||'')):'ffprobe';
}
const noFfmpeg=()=>process.env.CREATOR_CUT_NO_FFMPEG==='1'||process.env.CREATOR_FILES_NO_FFMPEG==='1';

// ---- 看清楚是什么 ----
const probes=new Map();const PROBE_MAX=500;
const idOf=hit=>[hit.abs,hit.st.size,hit.st.mtimeMs,hit.st.ino].join('|');
async function probe(hit,viewer){
  const id=idOf(hit);if(probes.has(id))return probes.get(id);
  const job=cutMedia.run(['-v','error','-print_format','json','-show_streams','-show_format','-i',hit.abs],{exe:ffprobe(),max:4e6});
  const timer=setTimeout(()=>job.kill(),20000);   // 网络盘上卡住的：20 秒还没看完就不看了
  if(viewer)viewer.probe=job;
  let r;try{r=await job.promise;}catch(e){if(e&&e.code==='NOFFMPEG')return {noTool:true};return null;}
  finally{clearTimeout(timer);if(viewer)viewer.probe=null;}
  if(viewer?.cancelled)return null;
  let data=null;try{data=JSON.parse(r.out.toString('utf8'));}catch{}
  if(!data||!Array.isArray(data.streams))return null;
  if(probes.size>=PROBE_MAX)probes.delete(probes.keys().next().value);
  probes.set(id,data);return data;
}
function streams(data){
  const all=data&&Array.isArray(data.streams)?data.streams:[];
  const v=all.find(s=>s&&s.codec_type==='video'&&!(s.disposition&&s.disposition.attached_pic));
  const a=all.find(s=>s&&s.codec_type==='audio');
  return {v,a};
}
function rotation(v){
  if(!v)return 0;const sd=Array.isArray(v.side_data_list)?v.side_data_list:[];
  for(const x of sd)if(x&&x.rotation!=null&&isFinite(Number(x.rotation)))return Number(x.rotation);
  const t=v.tags&&v.tags.rotate;return t!=null&&isFinite(Number(t))?Number(t):0;
}
const durationOf=data=>{const d=Number(data&&data.format&&data.format.duration);return isFinite(d)&&d>0?d:0;};

// 怎么放：direct（直接放原文件）、try（先直接放，放不了再转，页面那边认）、remux（换外壳）、video（显卡转码）、audio（转声音）、image（解一帧）
function decide(e,data,force){
  const kind=kindOfExt(e);if(!kind)return {how:'none'};
  if(kind==='image')return {how:'image',kind:'image'};
  const {v,a}=streams(data);
  const aOk=!a||AUDIO_OK.has(String(a.codec_name||''));
  if(!v){
    if(!a)return {how:'none',why:'empty'};
    if(!force&&aOk&&(DIRECT_AUDIO_BOX.has(e)||DIRECT_BOX.has(e)||e==='webm'))return {how:'direct',kind:'audio'};
    return {how:'audio',kind:'audio'};
  }
  const codec=String(v.codec_name||''),pix=String(v.pix_fmt||'');
  const vOk=(codec==='h264'&&PIX_8.has(pix))||codec==='vp8'||codec==='vp9'||codec==='av1';
  if(!force&&aOk&&vOk&&DIRECT_BOX.has(e))return {how:'direct',kind:'video'};
  if(!force&&aOk&&(vOk||codec==='hevc')&&(DIRECT_BOX.has(e)||TRY_BOX.has(e)))return {how:'try',kind:'video'};
  // 外壳不对、画面本身能放：换外壳（声音不能放的顺手转成 AAC）。webm 系的编码装进 mp4 也能放
  if(vOk&&(codec==='h264'||codec==='av1'||codec==='vp9'))return {how:'remux',kind:'video',copyAudio:!!a&&String(a.codec_name)==='aac'};
  return {how:'video',kind:'video'};
}

// ---- 转出来的放哪、认哪一份 ----
let dir=null;const DIR_MAX=4*1024**3;
function setCacheDir(userData){dir=userData?path.join(userData,'files-play'):null;}
const OUT_EXT={video:'mp4',remux:'mp4',audio:'m4a',image:'png'};
const TYPE={mp4:'video/mp4',m4a:'audio/mp4',png:'image/png'};
const jobs=new Map();   // 名字 -> {state:'queued'|'running'|'done'|'failed', pct, file, kind, tag, why, job}
const JOB_MAX=500;
let playing=null,overBudget=false;   // 播放器最近取的那份，拖动进度条还会再取
let chain=Promise.resolve(),encoderOk=null;
const MAC=process.platform==='darwin';
const ENCODERS=MAC?['h264_videotoolbox']:['h264_nvenc','h264_qsv','h264_amf'];   // Mac 上只有系统的硬件编码 videotoolbox
function encoders(){const want=process.env.CREATOR_FILES_ENCODER;if(want&&ENCODERS.includes(want))return [want];return encoderOk?[encoderOk,...ENCODERS.filter(x=>x!==encoderOk)]:ENCODERS.slice();}
const sizeOf=f=>{try{return fs.statSync(f).size;}catch{return 0;}};
function cachedJob(key){
  const rec=jobs.get(key);
  if(rec&&rec.state==='done'){
    jobs.delete(key);
    if(!sizeOf(rec.file))return;
    jobs.set(key,rec);   // 再点过的留到后面淘汰
  }
  return rec;
}
function trimJobs(current){
  if(jobs.size<=JOB_MAX)return;
  for(const [key,r] of jobs){
    if(r===current||key===current.headKey||r.file===playing||r.state==='running'||r.state==='queued')continue;
    jobs.delete(key);
    if(jobs.size<=JOB_MAX)break;
  }
}
function prune(current={}){try{const all=fs.readdirSync(dir).filter(n=>/\.(mp4|m4a|png)$/.test(n)).map(n=>{const f=path.join(dir,n);const st=fs.statSync(f);return {f,size:st.size,t:st.mtimeMs};}).sort((a,b)=>a.t-b.t);
  let total=all.reduce((n,x)=>n+x.size,0);
  for(const x of all){
    if(total<=DIR_MAX)break;
    const key=path.parse(x.f).name;
    if(x.f===playing||x.f===current.file||key===current.headKey)continue;
    if(key.endsWith('.part')&&jobs.get(key.slice(0,-5))?.state==='running')continue;
    try{fs.unlinkSync(x.f);total-=x.size;if(jobs.get(key)?.file===x.f)jobs.delete(key);}catch{}
  }
  overBudget=total>DIR_MAX;
}catch{}}

// ---- 转 ----
// 最后那个数：中间断过十几秒的 ts 照原来的时刻放，不让 ffmpeg 自己把后面的往前接（cut/export.cjs 的 GAP）
const HEAD=['-hide_banner','-nostdin','-loglevel','error','-stats','-stats_period','0.5','-dts_delta_threshold','1000000'];
function encArgs(enc){
  if(enc==='h264_nvenc')return ['-c:v','h264_nvenc','-preset','p4','-rc','vbr','-cq','23','-b:v','0','-maxrate','20M','-bufsize','40M'];
  if(enc==='h264_qsv')return ['-c:v','h264_qsv','-preset','medium','-global_quality','23','-bf','0'];   // 不带 B 帧：有一帧停了很久的录屏，带着会把停住前后那两帧的时刻写错
  if(enc==='h264_amf')return ['-c:v','h264_amf','-quality','balanced','-rc','cqp','-qp_i','22','-qp_p','24'];
  if(enc==='h264_videotoolbox')return ['-c:v','h264_videotoolbox','-b:v','8M',...cutMedia.VT_FREE];   // Mac：只给平均码率，Intel 和苹果芯片都认，缘由见 cut/media.cjs 的 VT_FREE
  return ['-c:v','libx264','-preset','veryfast','-crf','23','-maxrate','20M','-bufsize','40M'];
}
const CPU='libx264';
const TAIL=out=>['-movflags','+faststart','-f','mp4','-y',out];
const AAC=['-c:a','aac','-b:a','160k','-ac','2'];
// 画面多高：不超过 1080，偶数；竖着拍、带旋转标记的按转正以后的高算
function heightOf(v){const w=Number(v&&v.width)||0,h=Number(v&&v.height)||0,r=Math.abs(rotation(v))%180===90;const shown=r?w:h;const t=Math.min(1080,shown||1080);return Math.max(2,t-(t%2));}
// AV1 只用处理器解：不重新编码剪短过的，自带的 ffmpeg 6.1.1 用显卡会解出一片绿或剪掉的画面（见 cut/export.cjs 的 HW_CODECS）。
// 以前转坏的副本不再认：名字里多记一笔
const av1=v=>String(v&&v.codec_name||'')==='av1',made=data=>(data&&av1(streams(data).v)?'|av1-cpu':'')+(/^mpeg(ts)?$/.test(String(data&&data.format&&data.format.format_name||''))?'|gap':'');   // gap：中间断过十几秒的 ts，以前转的那份后面往前接了
function videoArgs(enc,how,abs,out,v,hasAudio,limit){
  const H=heightOf(v),map=['-map','0:v:0',...(hasAudio?['-map','0:a:0']:[]),...(limit>0?['-t',String(limit)]:[])],audio=hasAudio?AAC:['-an'];
  if(how==='cuda')return [...HEAD,'-hwaccel','cuda','-hwaccel_output_format','cuda','-extra_hw_frames','4','-i',abs,...map,'-vf','scale_cuda=-2:'+H+':format=nv12',...encArgs(enc),'-g','50',...audio,...TAIL(out)];
  const hw=enc===CPU||how==='cpu'||av1(v)||MAC&&String(v&&v.codec_name||'')==='prores'?[]:process.platform==='win32'?['-hwaccel','d3d11va']:process.platform==='darwin'?['-hwaccel','videotoolbox']:[];   // 退回处理器时也用处理器解
  return [...HEAD,...hw,'-i',abs,...map,'-vf','scale=-2:'+H+',format=nv12',...encArgs(enc),'-g','50',...audio,...TAIL(out)];
}
function remuxArgs(abs,out,hasAudio,copyAudio){
  return [...HEAD,'-fflags','+genpts','-i',abs,'-map','0:v:0',...(hasAudio?['-map','0:a:0']:[]),'-c:v','copy',...(hasAudio?(copyAudio?['-c:a','copy']:AAC):['-an']),...TAIL(out)];
}
function audioArgs(abs,out){return [...HEAD,'-i',abs,'-map','0:a:0','-vn',...AAC.slice(0,2),'-b:a','192k',...TAIL(out)];}
function imageArgs(abs,out){return ['-hide_banner','-nostdin','-loglevel','error','-i',abs,'-frames:v','1','-vf',"scale='min(4096,iw)':-2",'-f','image2','-c:v','png','-y',out];}
// 苹果自带的看图转换：手机拍的 heic 是一格格拼起来的，自带的 ffmpeg 只解得出其中一格。转成 jpeg（带着拍摄方向，播放器认内容不认扩展名）
const SIPS='/usr/bin/sips';
const sipsArgs=(abs,out)=>['-s','format','jpeg','-s','formatOptions','90',abs,'--out',out];

const TIME=/time=\s*(\d+):(\d+):(\d+(?:\.\d+)?)/;
async function once(rec,args,duration,exe){
  const j=cutMedia.run(args,{...(exe?{exe}:{}),mode:'lines',max:1e6,onLine:l=>{const m=TIME.exec(l);if(m&&duration>0){const t=Number(m[1])*3600+Number(m[2])*60+Number(m[3]);rec.pct=Math.max(rec.pct,Math.min(99,Math.round(t/duration*100)));}}});
  rec.job=j;let r;try{r=await j.promise;}finally{rec.job=null;}
  return r;
}
async function convert(rec,hit,plan,data){
  fs.mkdirSync(dir,{recursive:true});const tmp=rec.file+'.part'+path.extname(rec.file);
  const {v,a}=streams(data),full=durationOf(data),dur=rec.limit>0&&full>0?Math.min(full,rec.limit):full;rec.started=Date.now();
  const done=()=>{if(sizeOf(tmp)>0){fs.renameSync(tmp,rec.file);prune(rec);return true;}return false;};
  const clean=()=>{try{fs.unlinkSync(tmp);}catch{}};
  const tries=[];
  if(plan.how==='image'){tries.push(()=>imageArgs(hit.abs,tmp));if(MAC)tries[/^hei[cf]$/.test(ext(hit.rel))?'unshift':'push'](Object.assign(()=>sipsArgs(hit.abs,tmp),{exe:SIPS}));}
  else if(plan.how==='audio')tries.push(()=>audioArgs(hit.abs,tmp));
  else{
    if(plan.how==='remux')tries.push(()=>remuxArgs(hit.abs,tmp,!!a,plan.copyAudio));
    const turned=Math.abs(rotation(v))%360>0.5;
    for(const enc of encoders())for(const how of enc==='h264_nvenc'&&!turned&&CUDA_DEC.has(String(v&&v.codec_name||''))?['cuda','plain']:MAC?['plain','cpu']:['plain'])tries.push(Object.assign(()=>videoArgs(enc,how,hit.abs,tmp,v,!!a,rec.limit),{enc}));
    if(!process.env.CREATOR_FILES_ENCODER)tries.push(Object.assign(()=>videoArgs(CPU,'plain',hit.abs,tmp,v,!!a,rec.limit),{enc:CPU}));   // 显卡的都编不成：最后退回处理器
  }
  let last='';
  for(const t of tries){
    if(rec.stopped)return false;
    if(t.enc===CPU)rec.cpu=true;   // 转着的时候页面就知道是处理器在转（会慢些），不用等转完
    rec.pct=0;rec.started=Date.now();const r=await once(rec,t(),dur,t.exe);
    if(r.killed||rec.stopped){clean();return false;}
    if(r.code===0&&!r.lost&&done()){if(t.enc&&t.enc!==CPU)encoderOk=t.enc;return true;}
    last=String(r.last||'').slice(-300);clean();
  }
  rec.why=plan.how==='video'||plan.how==='remux'?'gpu':'decode';rec.detail=last;return false;
}

// ---- 给页面的几件事 ----
function urlOf(folder,key,file){return 'creator-media://x/'+tags.key(folder)+'/'+key+path.extname(file);}
// eta：照已经用的时间和转到的百分比估还要几秒（转到 3% 以后才估，太早估不准）；head：长视频先转好的那一段
// 每份转码记着是哪几个项目要的（项目记号）。别的项目拿着名字来问、来停、来要地址，一律当没有（只按名字认的话，
// 别的项目拿着名字就能问到这个项目的转码文件地址，还能停掉它）
function own(rec,folder){if(!rec)return;if(!rec.owners)rec.owners=new Set();rec.owners.add(tags.key(folder));}
function mine(rec,folder){return !!(rec&&rec.owners&&folder&&rec.owners.has(tags.key(folder)));}
function view(folder,key,rec){
  const out={key,state:rec.state,pct:rec.pct||0,kind:rec.kind,how:rec.how};
  if(rec.state==='done'){
    if(!rec.ready)rec.ready=new Set();
    rec.ready.add(tags.key(folder));
    out.url=urlOf(folder,key,rec.file);
  }
  if(rec.state==='failed'){out.why=rec.why||'gpu';}
  if(rec.cpu)out.cpu=true;   // 显卡编码都起不来，是处理器转的（页面照它说一句会慢些）
  if(rec.state==='running'&&rec.started&&out.pct>=3){const used=(Date.now()-rec.started)/1000;out.eta=Math.round(used*(100-out.pct)/out.pct);}
  if(rec.headKey){const h=cachedJob(rec.headKey);if(h&&mine(h,folder)){const hv=view(folder,rec.headKey,h);hv.seconds=h.limit;out.head=hv;}}
  return out;
}
// 长视频（超过 HEAD_MIN 秒）要整条转码时，先单独转开头 HEAD_SEC 秒，转好就先放这一段，整条转好再换上（接着放到的地方）。
// 一小时的 ProRes 整条转完才放是等不起的；这样点开十来秒就能看开头
const HEAD_SEC=60,HEAD_MIN=120;
// 页面点开一个文件时问：怎么放。force：直接放试过了、放不了（页面那边说的），一律转
async function plan(folder,rel,o){
  o=o||{};const hit=guard.resolve(folder,rel);if(!hit||!hit.st.isFile())return {how:'none',why:'missing'};
  const e=ext(hit.rel),kind=kindOfExt(e);if(!kind)return {how:'none'};
  if(noFfmpeg())return {how:'none',why:'off'};
  let data=null;
  if(kind!=='image'){data=await probe(hit,o.viewer);if(o.viewer?.cancelled)return {how:'none'};if(data&&data.noTool)return {how:'none',why:'noffmpeg'};if(!data)return {how:'none',why:'unreadable'};}
  const p=decide(e,data,o.force===true);
  if(p.how==='none'||p.how==='direct'||p.how==='try')return {how:p.how,kind:p.kind||kind,why:p.why};
  if(!dir)return {how:'none',why:'off'};
  const key=crypto.createHash('sha1').update(idOf(hit)+'|'+p.how+made(data)).digest('hex').slice(0,24),file=path.join(dir,key+'.'+OUT_EXT[p.how]);
  let rec=cachedJob(key);
  if(!rec||(rec.state==='failed'&&o.again)||rec.state==='stopped'){
    rec={state:'queued',pct:0,file,kind:p.kind,how:p.how};jobs.set(key,rec);
    if(sizeOf(file)>0){rec.state='done';rec.pct=100;const now=new Date();try{fs.utimesSync(file,now,now);}catch{}}
    else{
      if(p.how==='video'&&durationOf(data)>HEAD_MIN){
        const hk=crypto.createHash('sha1').update(idOf(hit)+'|head'+HEAD_SEC+made(data)).digest('hex').slice(0,24),hf=path.join(dir,hk+'.mp4');
        let h=cachedJob(hk);
        if(!h||h.state==='failed'||h.state==='stopped'){h={state:'queued',pct:0,file:hf,kind:'video',how:'video',limit:HEAD_SEC};jobs.set(hk,h);
          if(sizeOf(hf)>0){h.state='done';h.pct=100;}
          else{const goHead=async()=>{if(h.stopped||rec.stopped)return;h.state='running';let ok=false;try{ok=await convert(h,hit,p,data);}catch(e){h.detail=String(e&&e.message||e).slice(0,300);}h.state=ok?'done':h.stopped?'stopped':'failed';if(ok)h.pct=100;};chain=chain.then(goHead,goHead);}}
        own(h,folder);rec.headKey=hk;
      }
      const go=async()=>{if(rec.stopped)return;rec.state='running';let ok=false;try{ok=await convert(rec,hit,p,data);}catch(e){rec.detail=String(e&&e.message||e).slice(0,300);}
        rec.state=ok?'done':rec.stopped?'stopped':'failed';if(ok)rec.pct=100;trimJobs(rec);};
      chain=chain.then(go,go);
    }
  }
  own(rec,folder);if(rec.headKey)own(jobs.get(rec.headKey),folder);   // 这个项目要的：记上（同一份原文件只会在一个项目里，guard 只认项目里的路径）
  // 哪几个页面在看：转好了也记着，最后一个关掉时才解除保护、清旧文件
  if(o.viewer){(rec.viewers??=new Set()).add(o.viewer);o.viewer.key=key;}
  else if(rec.state==='queued'||rec.state==='running')rec.untracked=true;
  trimJobs(rec);
  return {how:'convert',...view(folder,key,rec)};
}
// 转到哪了
function state(folder,key){
  if(typeof key!=='string'||!/^[0-9a-f]{24}$/.test(key))return {state:'gone'};
  const rec=cachedJob(key);if(!rec||!mine(rec,folder))return {state:'gone'};   // 不是这个项目要的：当没有
  return view(folder,key,rec);
}
// 页面关了预览：还没转完的停下（排着的不再转，在转的按自己起的进程结束），半份删掉
function stop(folder,key,viewer){
  const rec=typeof key==='string'&&jobs.get(key);if(!mine(rec,folder))return {ok:true};   // 别的项目的不停
  // 同一份转码可以被两个页面共用。迟到的旧请求也不能停掉后来重开的那一份。
  if(viewer){if(!rec.viewers?.delete(viewer))return {ok:true};}
  else rec.untracked=false;
  if(rec.viewers?.size)return {ok:true};
  const h=rec.headKey&&jobs.get(rec.headKey);
  if(playing===rec.file||playing===h?.file)playing=null;
  if(overBudget)prune();
  if(rec.state==='done'||rec.state==='failed'||rec.untracked)return {ok:true};
  if(h&&mine(h,folder)&&(h.state==='queued'||h.state==='running')){h.stopped=true;h.state='stopped';if(h.job)h.job.kill();}
  rec.stopped=true;rec.state='stopped';if(rec.job)rec.job.kill();return {ok:true};
}
function stopAll(){for(const rec of jobs.values())if(rec.state==='queued'||rec.state==='running'){rec.stopped=true;rec.state='stopped';if(rec.job)rec.job.kill();}}

// creator-media://x/<项目记号>/<名字>.<mp4|m4a|png>：只给当前项目转好的那几份，能拖进度条
function serve(folder,req){
  let u;try{u=new URL(req.url);}catch{return null;}
  if(u.host!=='x')return null;
  const [,tag,name]=u.pathname.split('/');const m=/^([0-9a-f]{24})\.(mp4|m4a|png)$/.exec(name||'');
  const rec=folder&&m&&tag===tags.key(folder)&&jobs.get(m[1]);
  const file=rec&&rec.state==='done'&&rec.ready?.has(tag)&&rec.file;
  if(!file||path.basename(file)!==name)return new Response('',{status:404});
  const size=sizeOf(file);
  if(!size){jobs.delete(m[1]);return new Response('',{status:404});}
  if(playing!==file){playing=file;if(overBudget&&!rec.limit)prune();}   // 播开头时整条可能刚转好，等切到整条再清
  const head={'content-type':TYPE[m[2]],'accept-ranges':'bytes','cache-control':'no-cache','x-content-type-options':'nosniff'};
  const r=/^bytes=(\d*)-(\d*)$/.exec(String(req.headers.get('range')||'').trim());let start=0,end=size-1,status=200;
  if(r&&(r[1]||r[2])){if(r[1]){start=Number(r[1]);end=r[2]?Math.min(Number(r[2]),size-1):size-1;}else start=Math.max(0,size-Number(r[2]));
    if(start>end||start>=size)return new Response('',{status:416,headers:{...head,'content-range':'bytes */'+size}});status=206;head['content-range']='bytes '+start+'-'+end+'/'+size;}
  head['content-length']=String(size?end-start+1:0);
  return new Response(size?inside.stream({abs:file},start,end):null,{status,headers:head});
}

module.exports={HEAD_SEC,HEAD_MIN,view,CUDA_DEC,plan,state,stop,stopAll,serve,setCacheDir,decide,kindOfExt,heightOf,videoArgs,remuxArgs,_jobs:jobs,VIDEO_EXT,AUDIO_EXT,IMAGE_EXT};
