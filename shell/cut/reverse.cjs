// 倒放（主进程）：浏览器里没法流畅地倒着放视频，所以给要倒放的那一段素材做一份倒着放的副本，预览和导出都正着放这份副本（同剪映「倒放」时先处理一下）。
// 副本放在项目里 时间线/倒放/，管素材里 from 起 len 秒这一段；时间线文件的 media[素材].reversed 记着它，AI 也看得到。
// 做法：从这一段的结尾往前一小截一小截（约 2 秒）倒过来编码再接起来，内存不会因为段长而涨；声音整段倒过来（最长 20 分钟）。
// 编码先用显卡（NVENC、QSV、AMF，先探哪个能用）；都用不了时自动改用处理器编码 libx264（不再要页面问用户、带 allowCpu），回的结果带 cpu:true；连 libx264 也没有才做不了。进程都经 media.cjs 的 run（工作线程里起、不弹窗口），关窗口时按进程号结束。
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('./../inside.cjs');const media=require('./media.cjs');
const DIR='时间线/倒放',{TIGHT,MAX_REVERSE:MAX_LEN}=require('./model.js');
let encoders=null;
const ffprobe=()=>media.ffprobe();   // 和导出同一个找法（media.cjs）；找不到回 null，info 里说缺 ffprobe
// 用哪种编码：和导出同一套（export.cjs 的 pick）。几份 ffmpeg 挨个试（用户的，再软件自带的），这份 ffmpeg 报的显卡编码都试
// 包括 Windows 自带的 Media Foundation；哪份能用就换成哪份（media.useFfmpeg），都不能用时有 libx264 就用处理器。回 [显卡编码]，cpu 记 libx264 在不在
let cpu=false;
async function probe(){if(encoders)return encoders;const p=await require('./export.cjs').pick(()=>false);cpu=!!(p&&p.ffmpeg&&p.cpu);encoders=p&&p.ffmpeg?p.encoders.slice():[];return encoders;}
// 连处理器编码也没有、做不了倒放时给用户看的原因（页面拼成「倒放没做成：原因」）
const NOENC='这台电脑现在做不了倒放。可以请Viola换成完整版 ffmpeg 后退出软件重开再试，或先取消这段倒放。';
function quality(enc){if(enc==='h264_mf')return ['-hw_encoding','1','-b:v','20M'];if(enc==='h264_videotoolbox')return ['-b:v','20M',...media.VT_FREE];if(enc!=='libx264'&&!/nvenc|qsv|amf/.test(enc))return ['-b:v','20M'];if(/nvenc/.test(enc))return ['-rc','vbr','-cq','18','-b:v','0','-preset','p5'];if(/qsv/.test(enc))return ['-global_quality','18','-preset','slow'];if(/amf/.test(enc))return ['-rc','cqp','-qp_i','18','-qp_p','20'];return ['-crf','17','-preset','medium'];}
// 倒出来每秒放几帧。帧率会变的（录屏、手机）平均下来很低，照平均的做会一卡一卡的，用标称的那个；标称的高得离谱的，往上取一档平常的。隔行的标称正好是平均的两倍，照平均的
function paceOf(avg,top){if(!(top>avg*1.02)||Math.abs(top/avg-2)<.01)return avg;return top<=60.5?top:[24,25,30,50,60].find(x=>x>=avg*.98)||avg;}
async function info(abs){if(!ffprobe())throw Error(require('./export.cjs').NO_FFPROBE.split('【称呼】').join('Viola'));const r=await media.run(['-v','error','-show_entries','stream=codec_type,avg_frame_rate,r_frame_rate:format=duration,format_name','-of','json',abs],{exe:ffprobe()}).promise;
  let j={};try{j=JSON.parse(r.out.toString('utf8'));}catch{}const ss=j.streams||[];const v=ss.find(s=>s.codec_type==='video');const rate=s=>{const m=/^(\d+)\/(\d+)$/.exec(s||'');return m&&+m[2]?+m[1]/+m[2]:0;};
  const avg=v?rate(v.avg_frame_rate)||rate(v.r_frame_rate)||30:0;return {fps:avg,pace:v?paceOf(avg,rate(v.r_frame_rate)):0,audio:ss.some(s=>s.codec_type==='audio'),duration:Number(j.format&&j.format.duration)||0,mpeg:/^mpeg(ts)?$/.test(String(j.format&&j.format.format_name||''))};}
// 没做成时给用户看的原因（页面拼成「倒放没做成：原因」）：ffmpeg 的英文原话常带本机的完整路径，不给用户看，按原话和系统错误代号认出是哪一种，换成白话
const WHY={src:'【素材】读不完整，可能坏了或格式不支持。换一份，或用别的软件转一遍再放进来。这段如果打过码或去过水印，换上新文件后需要重新处理一遍。',ro:'项目文件夹是只读的，或者没有写入权限。取消只读，或把项目挪到能写的文件夹。',
  busy:'别的软件占着文件，常见是网盘同步或杀毒软件。等一下或退出它，把「倒放」关了再开。',full:'磁盘满了，倒放需要和这段素材差不多的空间。腾出空间后，把「倒放」关了再开。',
  gpu:'显卡处理画面出错了。退出游戏、录屏等占显卡的软件再试，不行就重启电脑。',other:'没查出原因。把「倒放」关了再开试试，还不行就给片段换份素材，或先取消倒放。'};
function explain(e,rel){if(!e||typeof e!=='object')return e;let k=null;
  if(e.ff!=null){const t=String(e.ff);k=/No space left|ENOSPC/i.test(t)?'full':/Permission denied|Read-only file system|Access is denied/i.test(t)?'ro':/nvenc|_qsv|_amf|videotoolbox|OpenEncodeSession|No capable devices|CUDA|hwaccel|hardware|encoder/i.test(t)?'gpu'
    :/Invalid data|moov atom|corrupt|decod|Invalid NAL|End of file|could not find|Header missing|Error opening input|non-existing PPS|missing picture/i.test(t)?'src':'other';}
  else if(e.code==='ENOSPC')k='full';else if(e.code==='EBUSY')k='busy';else if(e.code==='EACCES'||e.code==='EROFS')k='ro';else if(e.code==='EPERM')k=e.step==='rename'?'busy':'ro';
  else if(e.code&&e.code!=='NOENC'&&/^E[A-Z]+$/.test(String(e.code)))k='other';
  if(!k)return e;return Object.assign(Error(WHY[k].split('【素材】').join(rel)),{code:'REVERSE_'+k.toUpperCase(),why:k});}
let chain=Promise.resolve();const jobs=new Set();
// 做一份副本：回 {file, from, len}（file 是项目里的相对路径）。同一段已经做过（文件在）直接回
function make(folder,o){const job=chain.then(()=>run(folder,o));chain=job.catch(()=>{});return job;}
async function run(folder,o){try{return await run0(folder,o);}catch(e){throw explain(e,String(o&&o.media||''));}}
// 卡着头尾读 [s, e)：和出成片同一种读法（export.cjs 的 readAt），只收这个范围里的帧，补成一格一帧、正好够数，再倒过来。开头落在两帧中间的，前面那一帧没越过 lim 才用。
// 画面停住不动的（录屏、停在片尾）：这一刻放着的是老早以前的那一帧，后面一帧半里也没有新的，就从那一帧取，和正着放、出成片一样（它的时刻收到 0：后面再没有新帧的，停在 0 以前 fps 一帧都不出；只有这一帧的，结尾也收到了 0，先补一帧，不然还是一帧都不出）；不然一帧都读不到，或者拿后面的画面顶
async function reader(folder,rel){const X=require('./export.cjs'),m=await X.mediaInfo(folder,rel);if(!m)throw Error('读不出这个视频：'+rel);const lost=!!(m.early&&!m.early.v&&((await X.baseProbe()).cli||{}).lost),{fps,pace}=await info(m.abs),q=Math.min(.003,.25/fps);
  const M=require('./mended-out.cjs'),{zero,read}=await M.packets(m.abs);
  const held=async s=>{const far=s+1.5/fps,near=(await read(Math.max(0,s-1),far)).map(x=>Number(x.pts_time)-zero);if(near.some(x=>Math.abs(x-s)<=.002||x>s&&x<=far))return null;
    const now=await M.frameAt(folder,rel,s);return now&&now.at<s?now.at:null;};
  return async(s,e,lim)=>{const still=await held(s),n=Math.max(1,Math.round((e-s)*pace));
    if(still!=null){const ss=Math.max(0,still-q),{args,head}=await X.readAt(m,ss,e-ss+1,lost);
      return [...args,'-vf',`${head}select='gte(t,0)*lt(t,${(e-ss-q).toFixed(6)})',setpts='max(PTS-${(s-ss+.0012).toFixed(6)}/TB,0)',tpad=stop_mode=clone:stop=1,fps=${pace}:start_time=0:round=up,tpad=stop_mode=clone:stop=-1,trim=end_frame=${n},setpts=PTS-STARTPTS,reverse,format=yuv420p`];}
    const ss=Math.max(0,s-q),{args,head}=await X.readAt(m,ss,e-ss+1,lost),a=Math.max(-1e6,(lim[0]>0?lim[0]:-1e6)-ss-q),b=e-ss-q;
    return [...args,'-vf',`${head}select='gte(t,${a.toFixed(6)})*lt(t,${b.toFixed(6)})',fps=${pace}:start_time=0,tpad=stop_mode=clone:stop_duration=3,trim=end_frame=${n},setpts=PTS-STARTPTS,reverse,format=yuv420p`];};}
async function run0(folder,o){
  const rel=String(o&&o.media||'');const hit=inside.stat(folder,rel);if(!hit||!hit.st.isFile()||media.kindOf(rel)!=='video')throw Error('要倒放的素材不在项目里，或者不是视频：'+rel);
  const meta=await info(hit.abs);if(!meta.fps)throw Error('读不出这个视频：'+rel);
  let from=Math.max(0,Number(o.from)||0),len=Math.max(0.04,Number(o.len)||0);if(meta.duration)len=Math.min(len,Math.max(0.04,meta.duration-from));
  // lim：前后紧挨着用户处理过的那几秒，不许读过去（model.js 的 rev_lim）。头尾和帧对齐，倒过来以后每一帧落在哪一刻才算得准，切的时候不带进隔壁那一帧
  const lim=Array.isArray(o.lim)&&o.lim.length===2&&o.lim.every(Number.isFinite)?o.lim:meta.mpeg?[0,1e6]:null,f=meta.pace;   // ts、mpg 不能直接跳过去读（model.js 的 limOf）
  if(lim){const slip=Math.min(.02,.0005*f),end=Math.min(lim[1],Math.ceil((from+len)*f-slip)/f,meta.duration||Infinity);from=Math.max(0,lim[0],Math.floor(from*f+slip)/f);len=Math.max(1e-3,end-from);}   // 夹在两段处理过的中间、不到一帧的，也不许扩到外面去
  else if(meta.duration&&meta.duration-from<1/f)from=Math.max(0,Math.floor(from*f+Math.min(.02,.0005*f))/f-3/f),len=meta.duration-from;   // 从最后一帧中间切开的：这一点里一帧都读不到。往前多读三帧，声音比画面长一点、长度是四舍五入来的也够；切的时候照开头和长度算，不会多放出来
  if(len>MAX_LEN)throw Error('倒放的一段最长 20 分钟。');
  const gap=meta.audio&&media.loose(hit.abs)&&((await media.holes(hit.abs))||[]).length>0;   // 声音中间断过的 ts、mpg：空着的那几秒要补成静音再倒，不然倒出来的声音对不上画面。以前倒好的不再认
  const key=crypto.createHash('sha1').update([hit.rel,hit.st.size,Math.round(hit.st.mtimeMs),from.toFixed(3),len.toFixed(3),...(lim?['卡'+TIGHT,...lim]:[]),...(gap?['补']:[])].join('|')).digest('hex').slice(0,10);
  const name=path.basename(rel).replace(/\.[^.]+$/,'').replace(/[<>:"/\\|?*\u0000-\u001f]/g,'_').slice(0,40)||'素材';
  const outRel=DIR+'/'+name+'_倒放_'+key+'.mp4';if(inside.stat(folder,outRel))return {file:outRel,from,len};
  const encs=await probe();let enc=encs[0]||(cpu?'libx264':null);
  if(!enc)throw Object.assign(Error(NOENC),{code:'NOENC'});
  const tmpRel=DIR+'/_做倒放_'+crypto.randomBytes(4).toString('hex');const tmp=inside.target(folder,tmpRel);try{fs.mkdirSync(tmp,{recursive:true});}catch(e){e.step='mkdir';throw e;}
  const state={kill:null,stopped:false};jobs.add(state);
  const go=async args=>{const j=media.run(args);state.kill=j.kill;const r=await j.promise;state.kill=null;if(state.stopped)throw Error('停了');if(r.code!==0)throw Object.assign(Error('ffmpeg 没做成'),{ff:String(r.last||''),exitCode:r.code});return r;};
  try{
    // 一小截的长度取整帧，截与截之间不重帧、不掉帧
    const step=Math.max(1,Math.round(2*f))/f,n=lim?Math.max(1,Math.ceil((len-.5/f)/step)):Math.ceil(len/step-1e-6),list=[],look=lim?await reader(folder,rel):null;
    // 编到一半编码器自己断了：换下一种，从头一小截重来（一小截一小截要用同一种编码才接得上）
    for(const gone=[];;)try{list.length=0;await cutUp();break;}catch(e){const X=require('./export.cjs');if(state.stopped||!X.broke(enc,e))throw e;gone.push(enc);const next=await X.following(gone);if(!next)throw e;enc=next;}
    async function cutUp(){for(let i=0;i<n;i++){const e=from+len-i*step,s=lim&&i===n-1?from:Math.max(from,e-step);const part=path.join(tmp,'v'+String(i).padStart(5,'0')+'.mp4');
      if(lim)await go(['-hide_banner','-nostdin','-loglevel','error','-y',...await look(s,e,lim),'-an','-c:v',enc,...quality(enc),'-g','15','-bf','0',part]);
      else await go(['-hide_banner','-nostdin','-loglevel','error','-y','-ss',s.toFixed(6),'-t',(e-s).toFixed(6),'-i',hit.abs,'-an','-vf','reverse,format=yuv420p','-r',String(f),'-c:v',enc,...quality(enc),'-g','15','-bf','0',part]);
      // 一帧都没有的，ffmpeg 不报错，只留一个空壳，接起来就剩声音
      if(lim){const got=await media.run(['-v','error','-select_streams','v:0','-read_intervals','%+#1','-show_entries','packet=size','-of','csv=p=0',part],{exe:ffprobe()}).promise;if(!/\d/.test(got.out.toString('utf8')))throw Object.assign(Error('这一小截里没有画面'),{ff:'empty'});}
      list.push("file '"+part.replace(/\\/g,'/').replace(/'/g,"'\\''")+"'");}}
    fs.writeFileSync(path.join(tmp,'list.txt'),list.join('\n'));
    const args=['-hide_banner','-nostdin','-loglevel','error','-y','-f','concat','-safe','0','-i',path.join(tmp,'list.txt')];
    if(meta.audio){const wav=path.join(tmp,'a.wav'),ts=meta.mpeg,cut=ts?0:from>1.2?1:from;   // 早跳 1 秒再截准，不到 1.2 秒的从头读：为什么见 export.cjs 的 LEAD 和 HEAD。ts、mpg 照旧直接跳：从头读会把第一声当成第 0 秒
      await go(['-hide_banner','-nostdin','-loglevel','error','-y','-dts_delta_threshold','1000000',...(ts||from>1.2?['-ss',(from-cut).toFixed(6)]:[]),'-i',hit.abs,'-vn','-af',`atrim=start=${cut.toFixed(6)}:end=${(cut+len).toFixed(6)},${gap?`aresample=async=1:min_hard_comp=1:first_pts=0,apad=whole_dur=${len.toFixed(6)},`:''}asetpts=PTS-STARTPTS,areverse`,'-ac','2','-ar','48000','-c:a','pcm_s16le',wav]);args.push('-i',wav,'-map','0:v:0','-map','1:a:0','-c:a','aac','-b:a','192k');}
    const out=inside.target(folder,outRel);args.push('-c:v','copy','-movflags','+faststart','-t',len.toFixed(6),out+'.part.mp4');await go(args);
    try{fs.renameSync(out+'.part.mp4',out);}catch(e){e.step='rename';throw e;}return {file:outRel,from,len,...(enc==='libx264'?{cpu:true}:{})};}
  finally{jobs.delete(state);try{fs.rmSync(tmp,{recursive:true,force:true});}catch{}try{const out=inside.target(folder,outRel)+'.part.mp4';if(fs.existsSync(out))fs.rmSync(out);}catch{}}}
function stopAll(){for(const j of jobs){j.stopped=true;if(j.kill)j.kill();}}
function _reset(){encoders=null;cpu=false;require('./export.cjs')._reset();}   // 测试用：忘掉探过的编码器
module.exports={paceOf,quality,cpu:()=>cpu,make,probe,stopAll,DIR,explain,WHY,NOENC,_reset};
