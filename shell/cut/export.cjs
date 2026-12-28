// 时间线导出（主进程）：把页面交来的时间线（已经 flatten 过）渲成一份成片，放进项目的 导出/ 里。说明见 导出说明.md。
// 做法：成片按帧切成一段段（每段同时打开的素材有上限，内存有上限），每段起一个 ffmpeg，在 RGB 里把各层合成好、用显卡编码成一小段；
// 声音另外按段混成 wav；最后各段首尾相接（画面不重新编码）、声音编码成 AAC，合进一个文件。
// 每一帧画什么、摆在哪、多透明、多大声，全照 model.js 的 layout、valueAt、alphaAt、gainAt、sourceTime 算，和预览是同一套。
// 进程都经 media.cjs 的 run 在工作线程里起（不卡主进程、不弹窗口），停止只结束自己起的进程号；临时文件放在项目 导出/ 里点开头的文件夹，成功、失败、停止都删掉。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const os=require('node:os');
const M=require('./model.js');const BLUR_K=require('./fx.js').BLUR_K;const GX=require('./grade-export.cjs'),GR=require('./grade.js');const media=require('./media.cjs');const inside=require('./../inside.cjs');

// 显卡编码器的先后。不再只试这几种：这份 ffmpeg 的 -encoders 里报的别的 h264_ 硬件编码也试，排在后面；
// h264_mf 是 Windows 自带的 Media Foundation（老显卡、别家显卡常常只有它能用），只认硬件的那一路（-hw_encoding 1），不让它悄悄用处理器
const CANDIDATES=['h264_nvenc','h264_qsv','h264_amf','h264_videotoolbox','h264_mf'];
// 这几种要先在显卡上备好画面才编得了，照导出这条路（处理器上的 yuv420p 画面）试不出来，不列；libopenh264 是处理器编码
const NOT_HW=new Set(['h264_vaapi','h264_v4l2m2m','h264_omx','h264_vulkan','h264_d3d12va','libopenh264']);
// 一段里最多同时打开几个素材（其中视频最多几个，视频解码最占内存）、一段最长几秒；声音一段最多几个素材、最长几秒
// videos 按 1080p 算：一段里同时解码的视频，像素加起来不超过 8 个 1080p（原来不分大小一律最多 8 个，640×360 的口播精剪几百段也是 8 个一段、
// 一段起一个 ffmpeg；小素材解码占的内存小得多，按像素算以后同样的内存能放更多，段数少了）
const LIMIT={inputs:32,videos:8,chunkSec:300,audioInputs:32,audioSec:600,side:4096,inspectMs:10*60*1000,readStallMs:8*60*1000,quitMs:20000,copyStallMs:60*1000,spareBytes:2**30};
// inspectMs 起是成片放好以后量它用的：一趟最长多少时间、多久没往前走就停、停了以后等它退多久、抄副本多久没往前走就停、抄完盘上至少还要剩多少
const HD=1920*1080;
// 一个视频层占几个 1080p：按素材解出来的像素算，最少算 1/8 个
const videoWeight=m=>m&&m.pw>0&&m.ph>0?Math.max(1/8,m.pw*m.ph/HD):1;
// 手机拍的 HDR（HLG、PQ）先转成普通画面再合成，和给 AI 的说明里「渲染、导出视频」那条同一串写法；只转颜色矩阵会发灰发淡
// 素材的传输特性、原色、矩阵、范围由这里写明（只标了传输特性的手机片，原色按 BT.2020、矩阵按 bt2020nc 算），不靠 zscale 自己从帧上读
const hdrChain=h=>`zscale=tin=${h.t}:pin=${h.p}:min=${h.m}:rin=${h.r}:t=linear:p=${h.p}:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv444p16le`;
// 响度目标（只有带 loudness 的导出才做，现在是核心那边的插件出片默认 -16）：整条声音量一遍，只加一个固定的分贝数，各处的音量比例不变。
// 不用 loudnorm 去拉：起伏大、峰值高时它会自己改成一边放一边调，把调好的比例推乱，只在日志里写一句。它这里只用来量。
// tp：限幅从这里起压（编完再量，超了往下挪）；peak：成片编完以后真峰值不许过 -1，ffmpeg 只报一位小数，-1.0 可能是 -0.96，所以要到 -1.1；尖峰：顶过压线不到 0.06 秒的随便压；0.06 到 0.12 秒的（一个响的字、一声笑）最多压 dip 分贝，说话的字头差不多都是这种，一点不许压的话普通口播离目标会差三四个 LU；连着更久的是内容，不许压，整条少加一点；tries：最多编几遍
const LOUD={tp:-1.5,peak:-1.1,short:3,long:6,dip:2,level:6,spots:12,deep:6,tries:8,min:-30,max:-5};
// TEPS：素材帧的时刻比要的时刻晚不到 2 微秒也算「不晚于」（浏览器按微秒算时间，这里各步的取整误差不到 1 微秒）。
// 按素材的秒、至少 TEPS：快放时是 TEPS×变速（和原来一样），慢放时不缩到 2 微秒以下（0.1 倍时只剩 0.2 微秒，盖不住片段入点存到微秒的取整）。
// 剪辑页预览（player.js 的 aim）停着时定位用同一个算法，两边停的帧一样
const SR=48000,EPS=M.EPS,TEPS=2e-6;
// SLACK：素材自己的时刻精度带来的余量，按素材的秒算（变速时除以速度换成时间线的秒）。帧时刻按容器的时间单位存，四舍五入以后最多比算出来的晚半个单位：
// mkv、webm、flv 的单位是 1 毫秒（OBS 录屏、手机片子转成的 mkv），30、60 帧每秒大约三帧一个往上取整、晚到半毫秒，
// 只容差 TEPS 时从第 0 帧整段放的片子（入点不垫 2 毫秒）这些帧都取成了前一帧。mp4 的单位通常是几十微秒以下，余量几乎是 0；量不到时间单位的按 0。
// 只给帧时刻真会被取整的：一帧的长度正好是整数个单位的（mov 的 1/600 放 30 帧每秒、mp4 的 1/15360）帧时刻本来就准，不给；
// 单位比 2 毫秒粗的（AVI 这类按一帧算单位的）也不给，免得画布和素材帧率不同时取到还没开始的下一帧。见 slackOf。
// 定格也加：正放定格（cut freeze、剪辑页定格）的入点没垫 2 毫秒，不加就比旁边播着的那段早一帧。倒放定格写在下一帧开头前 1 毫秒（ops.py、model.js），
// 加了半毫秒还剩 0.498 毫秒；常见帧率（23.976 到 240）帧时刻往下取整最多 0.4917 毫秒（119.88 帧每秒），够用。
const SLACK=m=>{const v=m&&+m.slack;return v>0?v:0;};
// 帧距固定、每秒至少两张的 mp4、mov（ffprobe 报的两个帧率一样）。有的录屏固定几秒才一张，两个帧率也一样，不算。认不出的都不算
function steadyOf(format,rate,average){const fr=/^(\d+)\/(\d+)$/.exec(String(rate||''));return /\bmp4\b/.test(String(format||''))&&rate===average&&!!fr&&+fr[2]>0&&fr[1]/fr[2]>=2;}
// 素材画面的时间单位（ffprobe 的 time_base）和帧率（r_frame_rate）→ 余量（秒）
function slackOf(timeBase,frameRate){const tb=/^(\d+)\/(\d+)$/.exec(String(timeBase||'')),fr=/^(\d+)\/(\d+)$/.exec(String(frameRate||''));
  if(!tb||!(+tb[1]>0&&+tb[2]>0))return 0;const tick=tb[1]/tb[2];if(!(tick<=2e-3))return 0;
  if(fr&&+fr[1]>0&&+fr[2]>0&&(BigInt(fr[2])*BigInt(tb[2]))%(BigInt(fr[1])*BigInt(tb[1]))===0n)return 0;   // 一帧 = 整数个单位：帧时刻不取整
  return tick/2;}
// 三档画质：画面码率见下面的 rateFor（固定码率），这里只剩声音的码率还按档取
const QUAL={high:{cq:19,qsv:20,qp:20,crf:18,ab:'256k'},standard:{cq:23,qsv:24,qp:24,crf:22,ab:'192k'},small:{cq:28,qsv:29,qp:29,crf:27,ab:'128k'}};
const STOP=Symbol('stop');
// 试显卡编码等了 TRY_MS 还没结果（机器太忙）时给用户看的话（剪辑页导出框；AI 出片时插件另外告诉 AI 怎么做）
const BUSY='显卡编码测试没有及时返回，这次没开始导出。请稍后再试。';

const num=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
// 数字写进命令：定点小数、去掉多余的 0（不会出现 1e-7 这种写法）
const fx=(v,d)=>{let s=Number(v).toFixed(d==null?6:d);if(s.includes('.'))s=s.replace(/0+$/,'').replace(/\.$/,'');return s==='-0'?'0':s;};
const {rational,trackSlots}=M;
const even=v=>Math.max(2,2*Math.round(v/2));

// 成片大小：short 是短边像素（1080 就是横版 1920×1080、竖版 1080×1920），长边按画布比例算；宽高都取偶数。不给就用画布原尺寸
function outSize(cv,short){const W0=cv.width,H0=cv.height;short=Math.round(num(short,0));
  if(!(short>0))return {width:even(W0),height:even(H0)};
  return W0>=H0?{width:even(W0*short/H0),height:even(short)}:{width:even(short),height:even(H0*short/W0)};}
// 文件名：去掉 Windows 不认的字、开头结尾的点和空格；同名已有加 _2、_3
function cleanName(n){let s=String(n||'').replace(/[\\/:*?"<>|\x00-\x1f]/g,'').replace(/^[\s.]+|[\s.]+$/g,'').slice(0,80).replace(/[\s.]+$/g,'');
  if(!s||/^(con|prn|aux|nul|com\d|lpt\d)$/i.test(s))s='成片';return s;}
function uniqueName(base,ext,exists){let n=base+'.'+ext;for(let k=2;exists(n);k++)n=base+'_'+k+'.'+ext;return n;}

// 选编码器：有显卡编码就按 nvenc、qsv、amf 的顺序用第一个；有显卡编码试了很久没等到结果（机器太忙）时照实说忙，不改用处理器；
// 都试过、都用不了时自动改用处理器编码 libx264（cpu:true），不用用户先同意：没有独立显卡的电脑也要出得了成片。
// 连 libx264 也没有才拒绝（noEncoder）。第二个参数是原来的「用户同意了」，留着不报错，不再起作用
function chooseEncoder(p){
  if(!p||!p.ffmpeg)return {error:'没找到 ffmpeg，导不了成片。'};
  const rank=e=>{const i=CANDIDATES.indexOf(e);return i<0?CANDIDATES.length:i;};
  const hw=(p.encoders||[]).filter(e=>e!=='libx264').sort((a,b)=>rank(a)-rank(b));if(hw.length)return {encoder:hw[0]};
  if(p.busy&&p.busy.length)return {error:BUSY,busy:true};
  if(p.cpu===false)return {error:'这台电脑没有能用的显卡编码，ffmpeg 里也没有处理器编码 libx264，导不了成片。',noEncoder:true};
  return {encoder:'libx264',cpu:true};}
// 画面码率照给 AI 的剪辑规矩那张表（720p 约 5、1080p 约 8、4K 约 35 Mbps），按像素数在两档之间直线插，每秒 40 帧以上多一半：和交付检查「成片大小」
// （checks_templates/成片大小.py 的 usual）同一个算法，免得出的片被它说太大。「更清晰」「推荐」「更省空间」三档各乘 1.3、1、0.5（1.3 留在检查的 1.5 倍以内，
// 连声音和编码的一点出入也不超）。原来按画质档固定质量编码，口播 1080p 只出得了 2.6 Mbps 上下
const USUAL=[[0,0],[1280*720,5],[1920*1080,8],[3840*2160,35]];
// 用户自己写的画面码率（每秒多少兆，opts.bitrate）：给了就照它，不按上面的表算；0.5 到 100 之间，不是数就当没写。
// 三档画质照旧按表乘；显卡编码、退回处理器都用同一个码率
const BITRATE=[0.5,100];
function ownRate(v){const n=num(v,NaN);return n>0?Math.round(clamp(n,BITRATE[0],BITRATE[1])*1e6):null;}
function rateFor(W,H,fr,quality){const px=W*H;let mbps=35*px/(3840*2160);
  for(let k=1;k<USUAL.length;k++){const [p0,r0]=USUAL[k-1],[p1,r1]=USUAL[k];if(px<=p1){mbps=r0+(r1-r0)*(px-p0)/(p1-p0);break;}}
  return Math.max(5e5,Math.round(mbps*(fr.num/fr.den>40?1.5:1)*({high:1.3,standard:1,small:0.5}[quality]||1)*1e6));}
// 各家显卡编码都用固定码率（CBR），这样平稳的画面也真的到这个码率
function encoderArgs(enc,quality,fr,rate){const g=String(Math.max(1,Math.round(fr.num/fr.den*2)));rate=Math.round(num(rate,8e6));const R=String(rate),B=String(2*rate);
  const tags=['-g',g,'-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709','-color_range','tv'];
  if(enc==='h264_nvenc')return ['-c:v',enc,'-preset','p5','-tune','hq','-rc','cbr','-b:v',R,'-maxrate',R,'-bufsize',B,'-profile:v','high',...tags];
  if(enc==='h264_qsv')return ['-c:v',enc,'-preset',quality==='high'?'slow':'medium','-b:v',R,'-maxrate',R,'-bufsize',B,'-look_ahead','0','-profile:v','high',...tags];
  if(enc==='h264_amf')return ['-c:v',enc,'-quality',quality==='high'?'quality':'balanced','-rc','cbr','-b:v',R,'-maxrate',R,'-bufsize',B,'-profile:v','high',...tags];
  if(enc==='h264_videotoolbox')return ['-c:v',enc,'-b:v',R,...media.VT_FREE,'-profile:v','high',...tags];   // 苹果：只给平均码率，不给上限，缘由见 media.cjs 的 VT_FREE
  if(enc==='h264_mf')return ['-c:v',enc,'-hw_encoding','1','-rate_control','cbr','-b:v',R,'-maxrate',R,'-bufsize',B,...tags];
  if(enc!=='libx264')return ['-c:v',enc,'-b:v',R,'-maxrate',R,'-bufsize',B,...tags];   // -encoders 里报的别的硬件编码：只给码率和颜色标记
  return ['-c:v','libx264','-preset',quality==='high'?'slow':'medium','-b:v',R,'-maxrate',R,'-bufsize',B,'-profile:v','high',...tags];}
// --codec hevc 用同一家显卡的 HEVC 编码，码率、颜色标记照 H.264 那一套；加 hvc1 标签，苹果设备和剪映才认得 mp4 里的 HEVC
const HEVC={h264_nvenc:'hevc_nvenc',h264_qsv:'hevc_qsv',h264_amf:'hevc_amf',h264_videotoolbox:'hevc_videotoolbox',h264_mf:'hevc_mf',libx264:'libx265'};
function hevcArgs(args,enc){const h=HEVC[enc];if(!h)throw Object.assign(Error('这台电脑用的编码 '+enc+' 没有对应的 HEVC 编码，导不了 HEVC。去掉 --codec hevc 出 H.264。'),{noEncoder:true});
  const out=args.slice();out[out.indexOf('-c:v')+1]=h;const p=out.indexOf('-profile:v');if(p>=0)out[p+1]='main';const l=out.indexOf('-look_ahead');if(l>=0)out.splice(l,2);
  return [...out,'-tag:v','hvc1'];}
// ffmpeg 版本不同，滤镜脚本和「不增不减帧」的写法不同
function cliFor(major,minor){return {script:major>=7?'-/filter_complex':'-filter_complex_script',fps:major>5||major===5&&minor>=1?['-fps_mode','passthrough']:['-vsync','passthrough'],...(major===6||major===7?{lost:true}:{})};}   // lost：ts 跳完会算错时刻的那几版，见 readIn

// ---- 每一帧露面的是谁 ----
const srcAt=(c,t)=>M.sourceTime(c,t);
// fps 滤镜的 start_time 会把取整的网格对齐到它（按微秒截断）：写成「那一格的时刻往下取整到微秒再加半微秒」，ffmpeg 读进去截断以后正好落在那一微秒上
const gridStart=t=>fx((Math.floor(t*1e6+1e-7)+0.5)/1e6,7);
// 某一刻画面的样子（画布像素）：宽高、中心、转角、镜像。文字照页面画好的那张图：图按 scale/给的 scale 缩放，正中心是锚点
function shapeAt(L,t,W,H){const c=L.clip;
  if(L.kind==='text'){const T=L.text,f=M.valueAt(c,'scale',t)/T.scale;return {w:T.w*f,h:T.h*f,cx:W/2+M.valueAt(c,'x',t)*W/2,cy:H/2-M.valueAt(c,'y',t)*H/2,rot:M.valueAt(c,'rotation',t),fh:false,fv:false};}
  const mw=L.kind==='solid'?W:L.m.dw,mh=L.kind==='solid'?H:L.m.dh;const o=M.layout(c,mw,mh,W,H,t);
  return {w:o.w,h:o.h,cx:o.cx,cy:o.cy,rot:o.rotation,fh:o.flipH,fv:o.flipV};}
const normRot=r=>{let v=((num(r,0)%360)+360)%360;if(v<1e-9||360-v<1e-9)v=0;return v;};
// 素材上用到的那一块（素材像素）：裁剪按 crop 的几成；sub 给了就只取看得见的那一小块（放大很多倍的画面）
function srcRect(c,pw,ph,sub){const k=c.crop||{l:0,t:0,r:0,b:0};const fw=1-k.l-k.r,fh=1-k.t-k.b;
  const lo=sub?Math.floor:Math.round,hi=sub?Math.ceil:Math.round;
  let X0=lo((k.l+(sub?sub.su0:0)*fw)*pw),X1=hi((k.l+(sub?sub.su1:1)*fw)*pw),Y0=lo((k.t+(sub?sub.sv0:0)*fh)*ph),Y1=hi((k.t+(sub?sub.sv1:1)*fh)*ph);
  X0=clamp(X0,0,pw-1);Y0=clamp(Y0,0,ph-1);X1=clamp(X1,X0+1,pw);Y1=clamp(Y1,Y0+1,ph);
  return {x:X0,y:Y0,w:X1-X0,h:Y1-Y0,full:X0===0&&Y0===0&&X1===pw&&Y1===ph,su0:(X0/pw-k.l)/fw,su1:(X1/pw-k.l)/fw,sv0:(Y0/ph-k.t)/fh,sv1:(Y1/ph-k.t)/fh};}
// 画布里看得见画面的哪一块（按画面自己的 0 到 1 算，镜像以后的样子），留两像素余量；整块看不见给 null
function visibleUV(s,W,H){const r=s.rot*Math.PI/180,co=Math.cos(r),si=Math.sin(r);let u0=Infinity,u1=-Infinity,v0=Infinity,v1=-Infinity;
  for(const [X,Y] of [[0,0],[W,0],[0,H],[W,H]]){const dx=X-s.cx,dy=Y-s.cy;const u=(dx*co+dy*si)/s.w+0.5,v=(-dx*si+dy*co)/s.h+0.5;u0=Math.min(u0,u);u1=Math.max(u1,u);v0=Math.min(v0,v);v1=Math.max(v1,v);}
  const mu=2/s.w,mv=2/s.h;u0=Math.max(0,u0-mu);u1=Math.min(1,u1+mu);v0=Math.max(0,v0-mv);v1=Math.min(1,v1+mv);return u1>u0&&v1>v0?{u0,u1,v0,v1}:null;}
// 静止的一层怎么画：素材上取 src 那一块，缩到 w×h，转 rot 度（转完是 bw×bh），左上角贴在画布 (x, y)。看不见给 null。
// 不转的时候左右上下四条边各自取整到最近的像素，离 layout() 算的位置不超过半个像素。
function placeStatic(L,s,W,H){if(!(s.w>=0.5&&s.h>=0.5))return null;const rot=normRot(s.rot);s={...s,rot};
  const pw=L.kind==='text'?L.text.w:L.kind==='solid'?0:L.m.pw,ph=L.kind==='text'?L.text.h:L.kind==='solid'?0:L.m.ph;const c=L.clip;
  let src=L.kind==='solid'?null:srcRect(c,pw,ph,null);
  // 放大很多倍的画面：只取看得见的那一块再缩放，不然一帧就要几个 G 的内存
  if(s.w*s.h>4*W*H){const uv=visibleUV(s,W,H);if(!uv)return null;let {u0,u1,v0,v1}=uv;
    if(src){src=srcRect(c,pw,ph,{su0:s.fh?1-u1:u0,su1:s.fh?1-u0:u1,sv0:s.fv?1-v1:v0,sv1:s.fv?1-v0:v1});
      [u0,u1]=s.fh?[1-src.su1,1-src.su0]:[src.su0,src.su1];[v0,v1]=s.fv?[1-src.sv1,1-src.sv0]:[src.sv0,src.sv1];}
    const r=rot*Math.PI/180,ox=((u0+u1)/2-0.5)*s.w,oy=((v0+v1)/2-0.5)*s.h;
    s={...s,w:(u1-u0)*s.w,h:(v1-v0)*s.h,cx:s.cx+ox*Math.cos(r)-oy*Math.sin(r),cy:s.cy+ox*Math.sin(r)+oy*Math.cos(r)};}
  let w,h,x,y,bw,bh;
  if(!rot){x=Math.round(s.cx-s.w/2);y=Math.round(s.cy-s.h/2);w=Math.round(s.cx+s.w/2)-x;h=Math.round(s.cy+s.h/2)-y;if(w<1||h<1)return null;bw=w;bh=h;}
  else{w=Math.max(1,Math.round(s.w));h=Math.max(1,Math.round(s.h));const r=rot*Math.PI/180;
    bw=Math.ceil(Math.abs(w*Math.cos(r))+Math.abs(h*Math.sin(r))-1e-6);bh=Math.ceil(Math.abs(w*Math.sin(r))+Math.abs(h*Math.cos(r))-1e-6);x=Math.round(s.cx-bw/2);y=Math.round(s.cy-bh/2);}
  if(x>=W||y>=H||x+bw<=0||y+bh<=0)return null;
  return {src,w,h,x,y,rot,bw,bh,fh:s.fh,fv:s.fv};}
// 蒙版：画面片段的 mask={shape:'ellipse'|'rect',x,y,w,h,feather,invert}。x、y 是中心，按裁剪以后、翻转旋转以前的画面算，
// 左上为原点，向右向下 0 到 1；w、h 是占全宽全高的几成（0.01 到 1）。u=|(横向比例−x)×2/w|，v 同理；矩形 r=max(u,v)，椭圆 r=hypot(u,v)。
// feather 为 0 时 r≤1 留下；不为 0 时乘 clip((1−r)/feather,0,1)；invert 用一减它。乘在已有的透明度上。
const maskOf=M.maskOf;
// 这一层（w×h 像素）上每个像素留下几成，写成 geq 的算式（0 到 255）。sub：这一层只是画面横向 su0 到 su1、纵向 sv0 到 sv1 那一块（放大很多倍时只取看得见的）
function maskExpr(m,w,h,sub){const s=sub||{su0:0,su1:1,sv0:0,sv1:1};
  const U=`(${fx(s.su0,9)}+(X+0.5)/${w}*${fx(s.su1-s.su0,9)})`,V=`(${fx(s.sv0,9)}+(Y+0.5)/${h}*${fx(s.sv1-s.sv0,9)})`;
  if(m.angle||m.shape==='linear'||m.shape==='mirror')return maskExprTurned(m,U,V,(w/(s.su1-s.su0))/(h/(s.sv1-s.sv0)));
  const u=`abs((${U}-${fx(m.x,9)})*2/${fx(m.w,9)})`,v=`abs((${V}-${fx(m.y,9)})*2/${fx(m.h,9)})`,r=m.shape==='rect'?`max(${u},${v})`:`hypot(${u},${v})`;
  const keep=m.feather>0?`clip((1-${r})/${fx(m.feather,9)},0,1)`:`lte(${r},1)`;return `255*(${m.invert?`1-${keep}`:keep})`;}
// 转角、线性、镜面（和 model.js 的 maskAlpha 同一套式子）：先按像素比例（画面高为 1）挪到蒙版中心、转回去，再量。ar 是整个画面（裁剪以后）的宽高比
function maskExprTurned(m,U,V,ar){const a=num(m.angle,0)*Math.PI/180,co=fx(Math.cos(a),9),si=fx(Math.sin(a),9);
  const PX=`((${U}-${fx(m.x,9)})*${fx(ar,9)})`,PY=`(${V}-${fx(m.y,9)})`;
  const RX=a?`(${PX}*${co}+${PY}*${si})`:PX,RY=a?`(${PY}*${co}-${PX}*${si})`:PY;let keep;
  if(m.shape==='linear'){const F=m.feather*0.5;keep=F>0?`clip(0.5-${RY}/${fx(F,9)},0,1)`:`lte(${RY},0)`;}
  else{const u=`abs(${RX})*2/${fx(m.w*ar,9)}`,v=`abs(${RY})*2/${fx(m.h,9)}`,r=m.shape==='mirror'?v:m.shape==='rect'?`max(${u},${v})`:`hypot(${u},${v})`;
    keep=m.feather>0?`clip((1-${r})/${fx(m.feather,9)},0,1)`:`lte(${r},1)`;}
  return `255*(${m.invert?`1-${keep}`:keep})`;}
// 把蒙版乘到这一层的透明度上：蒙版只算一帧（geq 逐像素慢，不能每帧算），之后每一帧都用它（blend 的 repeatlast）。tag 让同一张滤镜图里的名字不撞
function maskFilter(m,w,h,sub,tag){const t=`mk${tag}_`;
  return `split[${t}a][${t}b];[${t}a]alphaextract[${t}c];color=c=black:s=${w}x${h},trim=end_frame=1,format=gray,geq=lum='${maskExpr(m,w,h,sub)}'[${t}m];`+
    `[${t}c][${t}m]blend=all_mode=multiply[${t}d];[${t}b][${t}d]alphamerge`;}
// 蒙版打了关键帧（model.js 的 maskAt）：每一帧按那一刻的蒙版算。T 是这一帧在这一段里的秒数，加上 T0 − 片段开头就是片段里的第几秒；
// 打了关键帧的几样照 interpExpr（和预览的 interp 同一套），没打的照 mask 里写的。式子一律写成转角的那一种（转 0 度时和不转的一样）
function maskMoves(c,a,b,tOf){if(!M.maskKeyed(c))return false;const m0=JSON.stringify(M.maskAt(c,tOf(a)));
  for(let i=a+1;i<=b;i++)if(JSON.stringify(M.maskAt(c,tOf(i)))!==m0)return true;return false;}
function maskFilterDyn(c,m,w,h,sub,tag,T0){const t=`mk${tag}_`,s=sub||{su0:0,su1:1,sv0:0,sv1:1},ar=(w/(s.su1-s.su0))/(h/(s.sv1-s.sv0));
  const U=`(T+${fx(T0-c.start,9)})`,f=p=>{const k=c.keys&&c.keys[p];return k&&k.length?`(${interpExpr(k,U,p)})`:fx(num(m[p.slice(5)],0),9);};
  const mx=f('mask.x'),my=f('mask.y'),mw=f('mask.w'),mh=f('mask.h'),mf=f('mask.feather'),an=f('mask.angle');
  const X0=`(${fx(s.su0,9)}+(X+0.5)/${w}*${fx(s.su1-s.su0,9)})`,Y0=`(${fx(s.sv0,9)}+(Y+0.5)/${h}*${fx(s.sv1-s.sv0,9)})`;
  const PX=`((${X0}-${mx})*${fx(ar,9)})`,PY=`(${Y0}-${my})`,co=`cos(${an}*PI/180)`,si=`sin(${an}*PI/180)`;
  const RX=`(${PX}*${co}+${PY}*${si})`,RY=`(${PY}*${co}-${PX}*${si})`;let keep;
  if(m.shape==='linear')keep=`if(gt(${mf},0),clip(0.5-${RY}/(${mf}*0.5),0,1),lte(${RY},0))`;
  else{const u=`abs(${RX})*2/(${mw}*${fx(ar,9)})`,v=`abs(${RY})*2/${mh}`,r=m.shape==='mirror'?v:m.shape==='rect'?`max(${u},${v})`:`hypot(${u},${v})`;
    keep=`if(gt(${mf},0),clip((1-${r})/max(${mf},0.000001),0,1),lte(${r},1))`;}
  return `split[${t}a][${t}b];[${t}a]alphaextract,geq=lum='lum(X,Y)*(${m.invert?`1-${keep}`:keep})'[${t}d];[${t}b][${t}d]alphamerge`;}
// 调节：亮度、对比度按格式说明的算式逐通道算（每步截在 0 到 255），饱和度按 CSS saturate 的矩阵（和浏览器画布的 filter 同一套）
function adjustFilters(c){const b=num(c.brightness,0),k=num(c.contrast,0),s=num(c.saturation,0);const out=[];
  if(b||k){const e=`clip((clip(val*${fx(1+b)},0,255)-127.5)*${fx(1+k)}+127.5,0,255)+0.5`;out.push(`lutrgb=r='${e}':g='${e}':b='${e}'`);}
  if(s){const S=1+s;const m=[0.213+0.787*S,0.715-0.715*S,0.072-0.072*S,0.213-0.213*S,0.715+0.285*S,0.072-0.072*S,0.213-0.213*S,0.715-0.715*S,0.072+0.928*S];
    out.push('colorchannelmixer='+['rr','rg','rb','gr','gg','gb','br','bg','bb'].map((n,i)=>n+'='+fx(m[i],6)).join(':'));}
  return out;}
// 曲线（和 model.js 的 curve、part 同一套式子）写成 ffmpeg 表达式。x 是进度（0 到 1）的表达式
function curveExpr(name,x){
  const h=M.handles(name);
  if(h){
    // 与 model.curve 用同一三次多项式，控制柄都经过数值校验。
    const u='('+x+')';
    return '('+u+'*(3*(1-'+u+')*((1-'+u+')*'+fx(h[0],6)+'+'+u+'*'+fx(h[1],6)+')+'+u+'*'+u+'))';
  }
  switch(name){case 'in':return `pow(${x},3)`;case 'out':return `(1-pow(1-(${x}),3))`;case 'in_out':return `if(lt(${x},0.5),4*pow(${x},3),1-4*pow(1-(${x}),3))`;
  case 'power_up':return `sin(PI*(${x})/2)`;case 'power_down':return `(1-cos(PI*(${x})/2))`;default:return `(${x})`;}}
// 曲线的一截 P(名字, p0, p1, s)：E(p0)、E(p1) 先用 model.js 的 curve 算成常数写进去；linear（或没写）就是 s 本身
function partExpr(name,p0,p1,s){if(!name||name==='linear')return s;p0=p0==null?0:p0;p1=p1==null?1:p1;const e0=M.curve(name,p0),e1=M.curve(name,p1);if(!(e1-e0>1e-12))return s;
  const E=curveExpr(name,p0===0&&p1===1?s:`${fx(p0,9)}+${fx(p1-p0,9)}*(${s})`);return e0===0&&e1===1?E:`((${E})-(${fx(e0,12)}))/${fx(e1-e0,12)}`;}
const LOUDNESS_CURVES=['in','out','in_out'];
// 关键帧插值写成 ffmpeg 表达式（和 model.interp 一样：第一个之前取第一个、最后一个之后取最后一个、中间按这一段的曲线走）。
// 匀速（没写曲线、写 linear）的那一段和以前一字不差。音量（prop 是 volume）的 in、out、in_out 段在分贝上插值（0 按 -60 dB），正好落在下一个关键帧上取它的倍数
const dbOf=v=>20*Math.log10(Math.max(v,0.001));
// 关键帧多（跟踪、循环动画一条属性能有几百个）时一个 if 套一个，ffmpeg 的表达式只收约 100 层，整条导不出来：超过 CHAIN_KEYS 个就按时刻二分着套，层数只有 log2(个数)。
// 不多的照旧一个接一个（和以前一字不差）
const CHAIN_KEYS=24;
function interpExpr(k,U,prop){if(k.length===1)return fx(k[0][1]);
  const segOf=i=>{const [t0,v0,cv,p0,p1]=k[i-1],[t1,v1]=k[i];
    if(!(t1-t0>EPS))return fx(v1);
    if(!cv||cv==='linear')return `${fx(v0)}+(${fx(v1-v0)})*(${U}-(${fx(t0)}))/${fx(t1-t0)}`;
    const P=partExpr(cv,p0,p1,`(${U}-(${fx(t0)}))/${fx(t1-t0)}`);
    if(prop==='volume'&&LOUDNESS_CURVES.includes(cv)){const L0=dbOf(v0),L1=dbOf(v1);return `if(lt(${U},${fx(t1)}),pow(10,(${fx(L0,9)}+(${fx(L1-L0,9)})*(${P}))/20),${fx(v1)})`;}
    return `${fx(v0)}+(${fx(v1-v0)})*(${P})`;};
  const n=k.length;
  if(n<=CHAIN_KEYS){let e=fx(k[n-1][1]);for(let i=n-1;i>=1;i--)e=`if(lte(${U},${fx(k[i][0])}),${segOf(i)},${e})`;
    return `if(lte(${U},${fx(k[0][0])}),${fx(k[0][1])},${e})`;}
  // 第 0 项：不晚于第一个关键帧；第 i 项（1..n-1）：不晚于第 i 个关键帧、落在第 i 段；第 n 项：最后一个关键帧以后。取第一个「不晚于」成立的那一项
  const item=i=>i===0?fx(k[0][1]):i===n?fx(k[n-1][1]):segOf(i);
  const pick=(lo,hi)=>{if(lo===hi)return item(lo);const mid=(lo+hi)>>1;return `if(lte(${U},${fx(k[mid][0])}),${pick(lo,mid)},${pick(mid+1,hi)})`;};
  return pick(0,n);}
const propExpr=(c,p,U)=>{const k=c.keys&&c.keys[p];return k&&k.length?interpExpr(k,U,p):fx(M.valueAt(c,p,c.start));};
// 淡入、淡出的倍数写成表达式（照 model.js 的 rampIn、rampOut）。曲线是 linear、没有那一截时和以前一字不差
function fadeInExpr(c,U){const fi=num(c.fade_in,0),from=num(c.fade_in_from,0),cv=c.fade_in_curve,p0=num(c.fade_in_part,0);
  if(!cv||cv==='linear')return `if(lt(${U},${fx(fi)}),${fx(from)}+${fx(1-from)}*max(0,${U}/${fx(fi)}),1)`;
  return `if(lt(${U},${fx(fi)}),${fx(from)}+${fx(1-from)}*(${partExpr(cv,p0,1,`max(0,${U}/${fx(fi)})`)}),1)`;}
function fadeOutExpr(c,U){const fo=num(c.fade_out,0),to=num(c.fade_out_to,0),cv=c.fade_out_curve,p1=c.fade_out_part==null?1:num(c.fade_out_part,1),D=fx(c.duration);
  if(!cv||cv==='linear')return `if(lt(${D}-${U},${fx(fo)}),${fx(to)}+${fx(1-to)}*max(0,(${D}-${U})/${fx(fo)}),1)`;
  return `if(lt(${D}-${U},${fx(fo)}),1-${fx(1-to)}*(${partExpr(cv,0,p1,`1-max(0,(${D}-${U})/${fx(fo)})`)}),1)`;}
// 位置、大小、转角在这几帧里有没有在变（打了关键帧也可能不变）
function keysMove(c,a,b,tOf){const ps=['x','y','scale','rotation'].filter(p=>c.keys&&c.keys[p]&&c.keys[p].length>1);if(!ps.length)return false;
  const v0=ps.map(p=>M.valueAt(c,p,tOf(a)));for(let i=a+1;i<=b;i++)if(ps.some((p,j)=>Math.abs(M.valueAt(c,p,tOf(i))-v0[j])>1e-9))return true;return false;}

// 快出片只钉住「慢推」：动的属性每一样的关键帧都铺满片段大半（cut motion 的推拉、平移是从头到尾）。推移转场、入场出场这类只占一小截的动，
// 钉在第一帧会停在画外或缩成一点（推的进来那段整段黑），照常逐帧画（不然第 3 秒起会全黑）
function slowPush(c){const ps=['x','y','scale','rotation'].filter(p=>c.keys&&c.keys[p]&&c.keys[p].length>1);if(!ps.length)return false;
  // 慢推每样只有首尾两个关键帧；两头都在画里（位置不出半屏、不缩到 0.9 以下）。中间片段两边都有推移转场、入场加出场的，关键帧也铺满全段，但不止两个
  return ps.every(p=>{const k=c.keys[p];if(k.length!==2||k[1][0]-k[0][0]<0.6*c.duration)return false;
    return k.every(r=>p==='scale'?r[1]>=0.9:p==='rotation'?Math.abs(r[1])<=20:Math.abs(r[1])<=1);});}
// 带透明的 WebM（VP8、VP9，ffprobe 标 alpha_mode=1）：ffmpeg 自带的解码器不读透明那一层，叠上去会是黑底；要指定 libvpx 解码（只解码，不编码）。
// 剪辑页预览（浏览器）本来就认这种透明。ProRes 4444、PNG、QuickTime Animation 这些自带的解码器就带透明，不用指定（出片量过）
const alphaDecoder=m=>m&&m.alpha==='vp9'?['-c:v','libvpx-vp9']:m&&m.alpha==='vp8'?['-c:v','libvpx']:[];
// 显卡解码：常见的 4:2:0 视频交给显卡解（ctx.hwdec，比如 ['-hwaccel','d3d11va']），解完下载回内存，马上 format 成素材原来的像素格式，
// 后面的裁剪、缩放、合成一个字都不改：解出来的像素和处理器解的逐字节一样（HEVC、H.264 的解码是标准定死的），所以成片一帧不变。
// 带透明的、4:2:2 和 4:4:4、显卡不认的编码照旧处理器解。AV1 也用处理器解：不重新编码剪短过的 AV1，软件自带的 ffmpeg 6.1.1 用显卡从开头解，
// 到下一个关键帧之前会是整片绿（cuda），或者是被剪掉的那段画面（d3d11va），处理器解是对的
const HW_CODECS=new Set(['h264','hevc','vp9','mpeg2video','vc1']),HW_PIX=new Set(['yuv420p','yuv420p10le']);
// 10 位以上的 4:2:0、4:2:2（还有 nv12 这类两色交错的）从奇数像素开始裁，ffmpeg 的 crop 会把色度从半个样本处读起，整段变品红、绿色（显卡、处理器解的都一样）：先铺成 4:4:4 再裁
const cropFix=(m,p)=>!(p.x%2)||!m||m.hdr?'':/^yuva?4[12]\dp\d/.test(m.pix)?`format=${m.pix.replace(/4\d\d/,'444')},`:/^(nv|p[024])\d/.test(m.pix)?'format=yuv444p16le,':'';
const hwFor=(m,ctx)=>ctx.hwdec&&ctx.hwdec.length&&m&&!m.alpha&&HW_CODECS.has(m.codec)&&HW_PIX.has(m.pix)?ctx.hwdec:null;
// 从素材第 S0 秒起读 len 秒。画面停住很久的（录屏、手机拍的），停着的那张比 S0 早；只用 -ss 会把它丢掉，后面取格时就拿下一张顶上。
// -noaccurate_seek 把 S0 之前解出来的也留下，长度改由 trim 管（这时 -t 是从更早的完整帧数起，会截早）；end_frame=1 是不管怎样都留下读到的第一张，不出黑（声音先开始、画面晚几秒才有的也靠它）。不多解：本来就要从那个完整帧解起。
// 帧距固定的 mp4、mov（steadyOf）没有这回事，命令照旧。
// 带 B 帧、帧距不固定的 mp4、mov、flv：跳转按解码时刻找完整帧，画面停几秒后紧跟的那个完整帧，解码时刻早好几秒，会直接跳到它、错过停着的那张。
// m.leaps 是先问好的「从这一刻读起，落到哪一张」（leapsOf），用不晚于 S0、落到的也不晚于 S0 的最后一处；一处都没有就从头读。从头读的不写 -ss：flv 上连 -ss 0 都会跳丢，什么都读不到；ts 前面有早得多的字幕时，-ss 0 会丢掉开头两秒画面
// ts、mpg（m.mpeg）跳不准：落在两个完整帧中间，HEVC 到下一个完整帧以前还是坏的。所以再往前 EARLY 秒开始读，多出来的时刻减掉
// 两个完整帧也可能隔得比 EARLY 还远（每秒十来帧的录屏、网课）。这时从 EARLY 秒前读起，头一张解得出的是 S0 以后的那个完整帧，整段都停在它上面；它要是正好在用户打过码的那几秒里，放出来的就是没遮的画面。
// 所以先问好 S0 前面最近的完整帧在哪（wholesOf 问，记在 m.whole 里），比 EARLY 远就从它前面 1 秒读起。还没问过、问不出的从头读：慢一些，画面不会错。readIn 只查记下的，没有的写进 whole.ask，由 aimed 问齐了再算一遍
const EARLY=12;
const wholeAt=(m,S0)=>{if(!m.whole||S0<=EARLY)return S0;const k=fx(S0),at=m.whole.at.get(k);if(at===undefined){m.whole.ask.add(k);return 0;}return at;};
// ts、mpg 跳完，ffmpeg 要拿整个文件最早开始的那一路当开头；那一路没用到，6.0 到 7.1 就算错，要的这一路整个错开（m.early 记着文件从哪一刻开始、画面和第一条声音各晚多少，probeMedia 记的）。
// 所以要的不是最早那一路时（used：'v' 只用画面，'a' 只用第一条声音），从 from 秒读起分两种。
// 'abs'，这一路已经开始了：错得起的那几版（lost）把跳转写成文件里的绝对时刻，算出来就是对的；别的版本照旧写也对。
// 'head'，还没开始：绝对时刻也会算错，跳转还会落到它的第一个完整帧。从头读，不写 -ss，哪一版都是拿这一路的第一刻当 0，只差它晚的那一截（late），在滤镜里补回来。
// 别去把最早那一路也读上：它后面没有数据、或者中间断一大截时，ffmpeg 会一直等它，几段一起取的画面全堆在内存里
const wayIn=(m,used,from)=>{const e=m.early,late=e&&e.late[used];return !e||e[used]?'':late&&from<=late?'head':'abs';};
const seekTo=(m,from,abs)=>abs?['-seek_timestamp','1','-ss',fx(m.early.at+from)]:['-ss',fx(from)];
// 画面中间断了 10 秒以上的 ts、mpg（直播断过、录屏停着不动）：ffmpeg 当成钟跳了，自己把后面的往前接（-dts_delta_threshold 默认 10 秒）。断开那几秒就放成接上以后的画面，那段打过码的会露出来，
// 接上以后的又变成黑的。把这个数放大，就照文件里自己的时刻走，断开当中停在前一帧，和 mp4 一样。钟往回跳的照旧接，不归这个数管。读用户素材的 ffmpeg 命令都要带：漏一处，两边放的就不是同一帧（tests/test_gap_reads.py 逐处查）。
// 带 -copyts 的不用：那样 ffmpeg 本来就不接
const GAP=['-dts_delta_threshold','1000000'];
const readIn=(m,S0,len,lost)=>{if(m.steady)return {args:['-ss',fx(S0),'-t',fx(len),'-i',m.abs],head:''};
  const leap=m.leaps&&m.leaps.filter(([at,on])=>at<=S0&&on<=S0).pop(),want=m.mpeg?Math.max(0,Math.min(S0-EARLY,wholeAt(m,S0))):m.leaps?(leap?leap[0]:0):S0,way=wayIn(m,'v',want);
  const from=way==='head'?0:want,back=S0-(way==='head'?m.early.late.v:from);
  return {args:[...(m.mpeg?GAP:[]),...((m.leaps||m.mpeg)&&!from?[]:['-noaccurate_seek',...seekTo(m,from,way&&lost)]),'-i',m.abs],head:(back?`settb=1/1000000000,setpts=PTS${back>0?'-':'+'}${fx(Math.abs(back))}/TB,`:'')+`trim=end=${fx(len)}:end_frame=1,`};};
// 显卡偶尔会把一帧只解出上半截，剩下的没写进去（亮度 16 上下、两个色度都是 0，看着是一片绿），后面的帧照着它推，一直错到下一个关键帧。
// 这时 ffmpeg 一句错都不报，退出码也是 0（真的出过一条）。所以自己看：显卡解的每一路，用到的每一帧抽 96×54 个点，
// 两个色度都在 8 以下的点超过百分之一就记一行。正常的画面不会有这种点：色度两样都这么低，换成红绿蓝已经超出范围。
// 只看不改，画面还是原来那一路；记录是空的就是没事。认得出的只有「没写进去」这一种：那块要是留着更早的画面，或者坏的是贴着底边不到十行的一条，看不出来
const TORN={low:8,part:0.01};
const tornTap=(k,file)=>`split=2[w${k}a][w${k}b];[w${k}b]scale=w=96:h=54:flags=neighbor,format=yuv444p,geq=lum='if(lt(max(cb(X,Y),cr(X,Y)),${TORN.low}),0,255)':cb=128:cr=128,`+
  `signalstats,metadata=mode=print:key=lavfi.signalstats.YAVG:value=${fx(255*(1-TORN.part),2)}:function=less:file=${file},nullsink;[w${k}a]null`;
// 重做的那一遍用处理器解，用不着看，旁路也拿掉：万一是旁路自己在哪台电脑上跑不起来，也不会连着坏两遍
const noTap=(script,taps)=>taps.reduce((s,x)=>s.replace(x.graph+',',()=>''),script);
const decIn=(m,ctx,k,S0,len)=>{const hw=hwFor(m,ctx),r=readIn(m,S0,len,ctx.lost);return {input:['-threads','2',...(hw||[]),...alphaDecoder(m),...r.args],src:`[${k}:v]`+r.head+(hw?`format=${m.pix},`:'')};};
// 时间线截图（ctx.seen 是个空列表）：这一层解出来的每一帧是素材的第几秒，另抄一份记进文件。放出来的是时刻不晚于 to 的最后一帧，一帧都不够早的是第一帧。still.cjs 照它报实际放的是哪一帧，不照算出来的。画面那一路一个字不改
const seenTap=(ctx,k,id,S0,to)=>{if(!ctx.seen)return '';const file='seen'+k+'.txt';ctx.seen.push({id,file,S0,to});
  return `split=2[u${k}a][u${k}b];[u${k}b]settb=1/1000000000,metadata=mode=add:key=seen:value=1,metadata=mode=print:key=seen:file=${file}:direct=1,nullsink;[u${k}a]null,`;};
const seenAt=(row,text)=>{const all=[...String(text).matchAll(/pts:\s*(-?\d+)/g)].map(x=>x[1]/1e9);if(!all.length)return null;const on=all.filter(t=>t<=row.to+1.5e-9);return row.S0+(on.length?Math.max(...on):Math.min(...all));};
// 换画幅时文字放进安全区：四边各留 5%，放不下就等比缩小，再挪进来（不转的字；转了角度的照原样）
const SAFE=0.05;
function safeBox(s,W,H){if(normRot(s.rot))return s;const k=Math.min(1,(1-2*SAFE)*W/s.w,(1-2*SAFE)*H/s.h),w=s.w*k,h=s.h*k;
  return {...s,w,h,cx:clamp(s.cx,SAFE*W+w/2,(1-SAFE)*W-w/2),cy:clamp(s.cy,SAFE*H+h/2,(1-SAFE)*H-h/2)};}
// 换画幅（插件出片的 --frame、--also）：画面轨先照原画布的样子合成（合成的大小按新画幅定），再放进新画幅：
// blur 是整个原画面等比放进去、空出来的地方用同一画面放大模糊垫底；crop 是居中裁满。文字轨在新画幅上按新的宽高重新摆
function reframeLines(cur,rf,out){const {W,H,Wp,Hp}=rf;
  if(rf.fill==='crop'){const x=Math.max(0,Math.floor((Wp-W)/2)),y=Math.max(0,Math.floor((Hp-H)/2));return [`[${cur}]crop=w=${W}:h=${H}:x=${x}:y=${y}:exact=1[${out}]`];}
  const sw=Math.max(16,2*Math.round(W/16)),sh=Math.max(16,2*Math.round(H/16));
  return [`[${cur}]split=2[${out}f][${out}g]`,
    `[${out}g]scale=w=${sw}:h=${sh}:force_original_aspect_ratio=increase,crop=w=${sw}:h=${sh},boxblur=luma_radius=6:luma_power=2,scale=w=${W}:h=${H}:flags=bicubic,format=gbrp[${out}b]`,
    `[${out}b][${out}f]overlay=x=${Math.floor((W-Wp)/2)}:y=${Math.floor((H-Hp)/2)}:format=gbrp[${out}]`];}
// ---- 一段画面的滤镜图 ----
// 一层的滤镜链：先按时间线取出每一帧该是素材的哪一帧，再裁剪、缩放、调节、镜像、旋转、不透明度，最后叠到下面那层上。
// 视频层每帧一张（时间戳就是段里的第几帧）；图片、纯色、定格、文字只出一张，叠的时候一直重复，用 enable 管它在哪几帧出现。
function layerGraph(L,F0,F1,k,ctx){const {W,H,fr}=ctx;const c=L.clip;const a=Math.max(L.a,F0),b=Math.min(L.b,F1-1),la=a-F0,lb=b-F0,nf=b-a+1;
  const D=fr.den/fr.num,tOf=i=>i*D;
  const al=new Array(nf);let lo=1,hi=0;for(let i=0;i<nf;i++){const v=M.alphaAt(c,tOf(a+i));al[i]=v;if(v<lo)lo=v;if(v>hi)hi=v;}
  if(hi<=0.002)return null;
  // 快出片（ctx.still）：图片层（漫画格）的推拉不逐帧做透视，整段停在这个片段自己第一帧的样子（按片段算，不按这一段算，段的接缝上不会跳）。
  // 字、字幕、视频、纯色的动、淡入淡出都照旧，和带推拉的那一版只差这几层动不动（出片慢的原因：perspective 每帧单线程重算整张坐标表，占画面一半时间）
  // 字没有蒙版。打了关键帧、这几帧里又没在动的（只导一段、截一格），照这一刻的位置算，不拿片段上写的那个旧位置
  const maskDyn=L.kind!=='text'&&maskMoves(c,a,b,tOf),mask=L.kind==='text'?null:maskDyn?maskOf(c):M.maskAt(c,tOf(a));
  const pinned=!!ctx.still&&L.kind==='image'&&slowPush(c);
  const alphaDyn=hi-lo>1e-4,geoDyn=!pinned&&keysMove(c,a,b,tOf),still=L.kind!=='video';
  // 模糊（model.js 的 blur）：每一格的值；一直一样就模糊一次，在变就逐帧发命令改 gblur 的 sigma（同下面的不透明度）
  // sigma、sigmaV 两个一起改：gblur 初始化时把 sigmaV 抄成 sigma，只改 sigma 的话竖直方向一直停在开头的模糊（转场完了整段上下糊）
  const bl=new Array(nf);let bhi=0,blo=Infinity;if(L.kind!=='text'&&L.kind!=='solid')for(let i=0;i<nf;i++){const v=Math.max(0,num(M.valueAt(c,'blur',tOf(a+i)),0));bl[i]=v;if(v>bhi)bhi=v;if(v<blo)blo=v;}
  const blurDyn=bhi>0&&bhi-blo>1e-4;   // 蒙版打了关键帧、这几帧里在变：逐帧算蒙版（图片这类只有一张的先铺成逐帧）
  // 调色：走 grade-export.cjs；图片、定格的调色打了关键帧时先铺满帧再调（gradeLate）
  const gradeOn=L.kind!=='text'&&L.kind!=='solid'&&GR.active(c),gradeLate=gradeOn&&still&&GR.dynamic(c);
  const tone=(w,h)=>gradeOn?GX.chain(c,{w,h,a,b,F0,fr,tag:L.z+'f'+F0,files:ctx.files||new Map(),luts:ctx.luts}):adjustFilters(c);
  let input=null,src='';const T0=F0*D;
  if(L.kind==='video'&&L.group){
    // 同一条轨上一个接一个、同一份素材、往后取的几个片段（口播精剪那种）：只开一次素材、从头往后解一遍，split 给每个片段，
    // 每个片段照下面单个片段的同一串（setpts、fps 取「不晚于」的那一帧、trim）取出自己那几格，再按先后 concat 接起来，再按第几帧重新标时刻（concat 对只有一格的那段算不出长度，N 不会错）。
    // 每一格取的素材帧和一个片段一个解码时一样；concat 按先后拉，不会提前解后面片段的帧、不会攒一堆帧在内存里
    const mem=L.group.map(x=>({c:x.clip,a:Math.max(x.a,F0),b:Math.min(x.b,F1-1)})).filter(x=>x.b>=x.a);
    const S0=Math.max(0,srcAt(mem[0].c,tOf(mem[0].a))-1),sb=srcAt(mem[mem.length-1].c,tOf(mem[mem.length-1].b));
    const d=decIn(L.m,ctx,k,S0,sb-S0+1.5);input=d.input;const g=`g${k}_`;
    src=`${d.src}split=${mem.length}`+mem.map((_,i)=>`[${g}${i}]`).join('')+';'+mem.map((x,i)=>{const K=x.c.start-T0+(S0-x.c.in)/x.c.speed-(TEPS*Math.max(1,x.c.speed)+SLACK(L.m))/x.c.speed;
      return `[${g}${i}]settb=1/1000000000,setpts='(${fx(K,9)}+T/${fx(x.c.speed,9)})/TB',fps=fps=${fr.num}/${fr.den}:start_time=${gridStart(tOf(x.a-F0))}:round=up,trim=end_pts=${x.b-F0+1},setpts=PTS-STARTPTS[${g}c${i}]`;}).join(';')+';'+
      mem.map((_,i)=>`[${g}c${i}]`).join('')+`concat=n=${mem.length}:v=1:a=0,setpts=(N+${la})*${fr.den}/${fr.num}/TB`;}
  else if(L.kind==='video'){
    // 素材第 s 秒的那一帧落到时间线上 c.start + (s − in)/speed；每一格取「时刻不晚于它」的最后一帧（video 元素也是这样），超出素材结尾停在最后一帧
    const sp=c.speed,sa=srcAt(c,tOf(a)),sb=srcAt(c,tOf(b)),dur=L.m.duration>0?L.m.duration:Infinity;
    const S0=Math.max(0,Math.min(sa-1,dur-2)),near=!(sb<dur-1),K=c.start-T0+(S0-c.in)/sp-(TEPS*Math.max(1,sp)+SLACK(L.m))/sp;
    const d=decIn(L.m,ctx,k,S0,sb-S0+1.5);input=d.input;
    src=d.src+seenTap(ctx,k,c.id,S0,-K*sp)+(near?`tpad=stop_mode=clone:stop_duration=${fx(Math.max(0,sb-dur)+2,3)},`:'')+
      `settb=1/1000000000,setpts='(${fx(K,9)}+T/${fx(sp,9)})/TB',fps=fps=${fr.num}/${fr.den}:start_time=${gridStart(tOf(la))}:round=up,trim=end_pts=${lb+1}`;}
  else if(L.kind==='freeze'){const s=c.in,dur=L.m.duration>0?L.m.duration:Infinity,S0=Math.max(0,Math.min(s-1,dur-2)),near=!(s<dur-1);
    const d=decIn(L.m,ctx,k,S0,s-S0+1.5);input=d.input;
    src=d.src+seenTap(ctx,k,c.id,S0,s-S0+TEPS+SLACK(L.m))+(near?`tpad=stop_mode=clone:stop_duration=${fx(Math.max(0,s-dur)+2,3)},`:'')+
      `settb=1/1000000000,setpts='(T-${fx(s-S0+TEPS+SLACK(L.m),9)})/TB',fps=fps=${fr.num}/${fr.den}:start_time=0:round=up,trim=end_frame=1,setpts=0`;}
  else if(L.kind==='image'||L.kind==='text'){input=['-threads','1','-i',L.kind==='text'?L.text.file:L.m.abs];src=`[${k}:v]trim=end_frame=1,settb=${fr.den}/${fr.num},setpts=0`;}
  const parts=[];let x,y,info,ow=0,oh=0;
  let looped=false;const loop=()=>{if(looped)return;looped=true;if(still&&(alphaDyn||geoDyn||maskDyn||gradeLate||blurDyn)&&nf>1)parts.push(`loop=loop=${nf-1}:size=1:start=0,setpts=N+${la}`);else if(still&&(alphaDyn||geoDyn||maskDyn||gradeLate||blurDyn))parts.push(`setpts=${la}`);};
  const putBlur=h=>{if(!(bhi>0))return;const sg=v=>fx(v*BLUR_K*h,3);if(!blurDyn){parts.push(`gblur=sigma=${sg(bhi)}`);return;}if(still)loop();const name='gblur@b'+L.z;const cmds=[];let prev=bl[0];
    for(let j=1;j<nf;j++)if(Math.abs(bl[j]-prev)>1e-4){{const at=fx((la+j-0.5)*D,6),v=sg(bl[j]);cmds.push(`${at} ${name} sigma ${v}`,`${at} ${name} sigmaV ${v}`);}prev=bl[j];}parts.push(`sendcmd=c='${cmds.join(';')}'`,`${name}=sigma=${sg(bl[0])}`);};
  const putMask=(w,h,sub)=>{if(!mask)return;if(maskDyn){if(still)loop();parts.push(maskFilterDyn(c,mask,w,h,sub,L.z,T0));}else parts.push(maskFilter(mask,w,h,sub,L.z));};
  const scaleTo=(p,w,h)=>{const mat=L.m&&L.m.hdr?':in_color_matrix=bt709':L.m&&L.m.matrix?':in_color_matrix='+L.m.matrix:'';
    if(L.kind==='solid'){parts.push(`color=c=0x${c.solid.slice(1)}:s=${w}x${h}:r=${fr.num}/${fr.den},trim=end_frame=1,format=gbrap`);return;}
    parts.push(src);if(ctx.taps&&L.kind!=='image'&&L.kind!=='text'&&hwFor(L.m,ctx)){const file=ctx.taps.name+'.w'+k,graph=tornTap(k,file);ctx.taps.list.push({file,graph});parts.push(graph);}
    if(L.m&&L.m.hdr)parts.push(hdrChain(L.m.hdr));if(!p.full)parts.push(cropFix(L.m,p)+`crop=w=${p.w}:h=${p.h}:x=${p.x}:y=${p.y}:exact=1`);parts.push(`scale=w=${w}:h=${h}:flags=bicubic+accurate_rnd+full_chroma_int${mat}`,'format=gbrap','setsar=1');};
  if(!geoDyn){const p=placeStatic(L,L.kind==='text'&&ctx.safe?safeBox(shapeAt(L,tOf(a),W,H),W,H):shapeAt(L,tOf(pinned?L.a:a),W,H),W,H);if(!p)return null;
    scaleTo(p.src,p.w,p.h);if(L.blur)parts.push(`gblur=sigma=${fx(L.blur*H,3)}`);if(L.kind!=='text'&&!gradeLate)parts.push(...tone(p.w,p.h));putBlur(p.h);putMask(p.w,p.h,p.src);if(p.fh)parts.push('hflip');if(p.fv)parts.push('vflip');
    if(p.rot)parts.push(`rotate=a=${fx(p.rot*Math.PI/180,9)}:ow=${p.bw}:oh=${p.bh}:c=none`);loop();if(gradeLate)parts.push(...tone(p.bw||p.w,p.bh||p.h));x=p.x;y=p.y;ow=p.bw;oh=p.bh;
    info={x:p.x,y:p.y,w:p.w,h:p.h,rot:p.rot,bw:p.bw,bh:p.bh,src:p.src,fh:p.fh,fv:p.fv,...(pinned?{pinned:true}:{}),...(mask?{mask}:{})};}
  else{
    // 关键帧在动：先缩到这几帧里最大那一刻的大小（最多画布的两倍），四周留 2 像素透明边，放进一张比画布大一点的底上，
    // 再用 perspective 按每一帧的位置、大小、转角贴到画布上（表达式照 valueAt 的直线插值，逐帧算）
    let mw=0,mh=0;for(let i=a;i<=b;i++){const s=shapeAt(L,tOf(i),W,H);if(s.w>mw)mw=s.w;if(s.h>mh)mh=s.h;}
    const s0=shapeAt(L,tOf(a),W,H),sc0=M.valueAt(c,'scale',tOf(a));const baseW=s0.w/sc0,baseH=s0.h/sc0;
    const f=Math.min(1,2*W/mw,2*H/mh),Iw=Math.max(1,Math.round(mw*f)),Ih=Math.max(1,Math.round(mh*f));
    const Fw=Math.max(W,Iw+4),Fh=Math.max(H,Ih+4),ox=Math.floor((Fw-W)/2),oy=Math.floor((Fh-H)/2);
    const pw=L.kind==='text'?L.text.w:L.kind==='solid'?0:L.m.pw,ph=L.kind==='text'?L.text.h:L.kind==='solid'?0:L.m.ph;const p=L.kind==='solid'?null:srcRect(c,pw,ph,null);
    scaleTo(p,Iw,Ih);if(L.kind!=='text'&&!gradeLate)parts.push(...tone(Iw,Ih));putBlur(Ih);putMask(Iw,Ih,p);if(s0.fh)parts.push('hflip');if(s0.fv)parts.push('vflip');loop();if(gradeLate)parts.push(...tone(Iw,Ih));
    parts.push(`pad=${Fw}:${Fh}:2:2:color=black@0`);
    // perspective 的 in 从 1 数起（第一帧是 1），所以这一帧在时间线上是第 in − 1 + a 格
    const U=`ld(0)`,pre=`st(0,(in-1+${a})*${fr.den}/${fr.num}-(${fx(c.start,9)}));st(1,${propExpr(c,'scale',U)});st(2,(${propExpr(c,'rotation',U)})*PI/180);st(3,${propExpr(c,'x',U)});st(4,${propExpr(c,'y',U)});`;
    const corner=(u,v)=>{const cu=fx((u-2-Iw/2)*baseW/Iw,6),cv=fx((v-2-Ih/2)*baseH/Ih,6);
      return [`${pre}${fx(W/2+ox,4)}+ld(3)*${fx(W/2,4)}+${cu}*ld(1)*cos(ld(2))-(${cv})*ld(1)*sin(ld(2))`,`${pre}${fx(H/2+oy,4)}-ld(4)*${fx(H/2,4)}+${cu}*ld(1)*sin(ld(2))+(${cv})*ld(1)*cos(ld(2))`];};
    const cs=[corner(0,0),corner(Fw,0),corner(0,Fh),corner(Fw,Fh)];
    parts.push(`perspective=`+cs.map((e,i)=>`x${i}='${e[0]}':y${i}='${e[1]}'`).join(':')+`:sense=destination:eval=frame:interpolation=linear`);
    x=-ox;y=-oy;ow=Fw;oh=Fh;info={x,y,w:Iw,h:Ih,rot:null,dyn:true,src:p,...(mask?{mask}:{})};}
  // 不透明度：一直一样就乘一次；在变就逐帧发命令改（sendcmd 在同一条链上，命令一定在那一帧到之前生效）
  if(alphaDyn){const name='colorchannelmixer@a'+L.z;const cmds=[];let prev=al[0];
    for(let j=1;j<nf;j++)if(Math.abs(al[j]-prev)>1e-4){cmds.push(`${fx((la+j-0.5)*D,6)} ${name} aa ${fx(al[j],4)}`);prev=al[j];}
    parts.push(`sendcmd=c='${cmds.join(';')}'`,`${name}=aa=${fx(al[0],4)}`);}
  else if(hi<0.999)parts.push(`colorchannelmixer=aa=${fx(hi,4)}`);
  return {input,chain:parts.join(','),x,y,ow,oh,blend:L.kind!=='text'&&M.BLENDS.includes(c.blend)?c.blend:null,still:still&&!alphaDyn&&!geoDyn&&!maskDyn&&!gradeLate&&!blurDyn,from:la,to:lb,
    info:{id:c.id,kind:L.kind,input:input?k:null,a,b,alpha:alphaDyn?'dyn':hi,geo:geoDyn?'dyn':'static',...info,
      ...(L.group?{members:L.group.map(x=>({id:x.clip.id,a:Math.max(x.a,F0),b:Math.min(x.b,F1-1)})).filter(x=>x.b>=x.a)}:{})}};}
// 背景填充（model.js 的 fillOf）：垫在所有画面轨下面。image 是一张图铺满整段；blur 是主轨每一段画面放大铺满（多放 8%）再高斯模糊，
// 模糊半径 = amount × 画布高（剪辑页画布的 blur() 也是按这个当标准差），画面本身已经铺满画布、不透明、不动的那段不垫
function fillLayers(doc,tracks,cv,info,fr,N,W,H){const f=cv.fill;if(!f)return [];
  const bare=(c,m)=>{const box=M.cropBox(c,m.dw,m.dh);return {id:'fill_'+c.id,media:c.media,start:c.start,duration:c.duration,in:c.in,speed:c.speed,freeze:c.freeze,crop:c.crop,flip_h:c.flip_h,flip_v:c.flip_v,
    scale:M.fillScale(box.sw,box.sh,W,H,M.FILL_OVER)};};
  if(f.kind==='image'){const m=info[f.media];if(!m||!m.hasVideo)return [];const D=N*fr.den/fr.num;
    return [{z:0,tr:-1,kind:'image',clip:{id:'fill',media:f.media,start:0,duration:D,in:0,speed:1,scale:M.fillScale(m.dw,m.dh,W,H,1)},a:0,b:N-1,m,cost:1,video:0}];}
  const at=(doc.tracks||[]).findIndex(t=>t&&t.kind==='video'&&t.main),i=at>=0?at:tracks.findIndex(t=>t.kind==='video');if(i<0||tracks[i].hidden)return [];
  const out=[];
  for(const {clip:c,a,b} of trackSlots(tracks[i],fr,N)){if(c.solid||c.hidden)continue;const m=info[c.media];if(!m||!m.hasVideo)continue;
    const o=M.layout(c,m.dw,m.dh,W,H);const covers=!c.keys&&!M.maskOf(c)&&!c.blend&&!(num(c.blur,0)>0)&&!(c.alpha_in>0)&&!(c.alpha_out>0)&&num(c.opacity,1)>=1&&!normRot(c.rotation)&&
      o.cx-o.w/2<=0.5&&o.cy-o.h/2<=0.5&&o.cx+o.w/2>=W-0.5&&o.cy+o.h/2>=H-0.5;if(covers)continue;
    const k=m.kind==='image'?'image':c.freeze?'freeze':'video';
    out.push({z:0,tr:-1,kind:k,clip:bare(c,m),a,b,m,blur:f.amount,cost:1,video:k==='video'||k==='freeze'?videoWeight(m):0});}
  return out;}
// 混合模式（model.js 的 BLENDS，算式照 W3C 合成规范，和剪辑页画布一样）：这一层先摆到整块画布上（看不见的地方透明），
// 下面已经合好的画面作 A、这一层作 B 按模式混成一张不透明的，再用这一层的透明度（含蒙版、不透明度）把混好的盖回下面那张上。
// ffmpeg 的 multiply、screen、overlay、hardlight、lighten、darken 和 W3C 的同名式子一样（A 是下面，逐值量过）；ffmpeg 的 burn、dodge 把两路反过来算，
// 和柔光、线性加深一样写成 W3C 的算式
const BLEND_MODE={multiply:'all_mode=multiply',screen:'all_mode=screen',overlay:'all_mode=overlay',hard_light:'all_mode=hardlight',lighten:'all_mode=lighten',darken:'all_mode=darken',
  color_burn:`all_expr='if(gte(A,255),255,if(lte(B,0),0,255-min(255,(255-A)*255/B)))'`,color_dodge:`all_expr='if(lte(A,0),0,if(gte(B,255),255,min(255,A*255/(255-B))))'`,linear_burn:`all_expr='max(0,A+B-255)'`,
  soft_light:`all_expr='if(lte(B,127.5),A-(255-2*B)*A*(255-A)/65025,A+(2*B-255)*(if(lte(A,63.75),((16*A/255-12)*A/255+4)*A,sqrt(A/255)*255)-A)/255)'`};
function blendLines(g,cur,k,W,H,n,overlay){const t=`bl${k}_`;
  const x0=Math.max(0,g.x),y0=Math.max(0,g.y),x1=Math.min(W,g.x+g.ow),y1=Math.min(H,g.y+g.oh);
  const still=g.still?`,loop=loop=${n-1}:size=1,setpts=N`:'';   // 只有一张的（图片、纯色、定格）铺满这一段每一帧，和下面一帧对一帧
  return [`[l${k}]crop=w=${x1-x0}:h=${y1-y0}:x=${x0-g.x}:y=${y0-g.y}:exact=1,pad=${W}:${H}:${x0}:${y0}:color=black@0${still},split=2[${t}c][${t}a]`,
    `[${t}a]alphaextract[${t}m]`,`[${t}c]format=gbrp[${t}r]`,`[${cur}]split=2[${t}d][${t}e]`,
    `[${t}d][${t}r]blend=${BLEND_MODE[g.blend]}[${t}x]`,`[${t}x][${t}m]alphamerge[${t}y]`,`[${t}e][${t}y]${overlay}[b${k+1}]`];}
function videoGraph(F0,F1,layers,ctx){const rf=ctx.reframe,pic=rf?{...ctx,W:rf.Wp,H:rf.Hp}:ctx,txt=rf?{...ctx,safe:true}:ctx;
  const {W,H,fr}=pic;const n=F1-F0,D=fr.den/fr.num;const inputs=[],lines=[],dbg=[];let framed=!rf;
  const files=pic.files=new Map();   // 调色烘出的表，写进临时文件夹（grade-export.cjs）
  lines.push(`color=c=0x${ctx.bg.slice(1)}:s=${W}x${H}:r=${fr.num}/${fr.den},trim=end_frame=${n},format=gbrp[b0]`);let cur='b0',k=0;
  const frame=()=>{if(framed)return;framed=true;lines.push(...reframeLines(cur,rf,'rf'));cur='rf';};
  const branches=ctx.branches;
  let clean=null,captionDrawn=false;
  for(const L of layers){if(L.b<F0||L.a>=F1)continue;if(L.kind==='text')frame();
    if(L.kind==='adjust'){const g=GX.adjust(L,F0,F1,cur,'b'+(k+1),{W,H,fr,files,luts:pic.luts});lines.push(...g);cur='b'+(k+1);k++;continue;}   // 调节片段
const g=layerGraph(L,F0,F1,inputs.length,L.kind==='text'?txt:pic);if(!g)continue;
    if(g.input)inputs.push(g.input);
    if(branches&&L.caption&&String(L.clip.text||'').trim())captionDrawn=true;
    // 前面的画面和标题只合一次。字幕以上仍可能有标题，分给两边叠，保留原层序。
    if(L.caption&&clean===null&&branches?.some(v=>v.kind==='无字幕')){
      lines.push(`[${cur}]split=2[subBase][cleanBase]`);
      cur='subBase';clean='cleanBase';
    }
    const both=clean!==null&&!L.caption;
    lines.push(`${g.chain}${both?',split=2':''}[l${k}]`+(both?'[title'+k+']':''));
    const overlay=`overlay=x=${g.x}:y=${g.y}:format=gbrp:eof_action=${g.still?'repeat':'pass'}:enable='between(t,${fx((g.from-0.5)*D)},${fx((g.to+0.5)*D)})'`;
    if(both){
      lines.push(`[${clean}][title${k}]${overlay}[clean${k}]`);
      clean='clean'+k;
    }
    if(g.blend&&!both)lines.push(...blendLines(g,cur,k,W,H,n,overlay.replace(`x=${g.x}:y=${g.y}`,'x=0:y=0')));
    else lines.push(`[${cur}][l${k}]${overlay}[b${k+1}]`);
    cur='b'+(k+1);k++;dbg.push(g.info);}
  frame();
  if(ctx.rgbStill)return {script:lines.concat('['+cur+']format=rgb24[vout]').join(';\n')+'\n',inputs,layers:dbg,files:[...files]};
  // 有的分段没有字幕，仍从同一画面分出所有请求的版本。
  if(branches){
    const shared=branches.filter(v=>v.kind!=='无字幕'||clean===null);
    if(shared.length>1)lines.push(`[${cur}]split=${shared.length}`+shared.map(v=>'[src'+v.id+']').join(''));
    for(const v of branches){
      const input=v.kind==='无字幕'&&clean!==null?clean:shared.length>1?'src'+v.id:cur;
      const size=v.kind==='预览480'?`w=${v.width}:h=${v.height}:`:'';
      lines.push(`[${input}]scale=${size}out_color_matrix=bt709:out_range=tv,format=${ctx.pix},setsar=1`+
        (v.id===0?',split=2[vout][bdin]':'[vout'+v.id+']'));
    }
  }else lines.push(`[${cur}]scale=out_color_matrix=bt709:out_range=tv,format=${ctx.pix},split=2[vout][bdin]`);
  lines.push(`[bdin]scale=w=160:h=90,format=yuv420p,blackdetect=d=0:pic_th=${MEASURE.picTh}:pix_th=${MEASURE.pixTh},metadata=mode=print:file=${ctx.bdName||'bd.txt'}[bd]`);
  return {script:lines.join(';\n')+'\n',inputs,layers:dbg,captionDrawn,files:[...files]};}

// ---- 一段声音的滤镜图 ----
// 一个片段在这一段里的那一截：从素材 in + (t − start)×speed 秒取，变速不变调（atempo），长度按样本数卡死；
// 淡入淡出、音量照 gainAt（时间按片段里的第几秒算，所以段的边界切在淡入淡出中间也对），再用 adelay 放到段里的位置，各截相加
// 带 B 帧的 flv（m.bflv）：ffmpeg 往前跳时先退 3/23 秒，退到文件开头以前就找不着，会跳到一两秒以后，开头那截声音没了。所以起点在 HEAD 秒以内的不跳，从头读，多读的在滤镜里裁掉
const HEAD=0.2;
// 新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 一包 1024 个样本，最多二十几毫秒）；6.1 不丢，可那一包少了前一包垫着，解出来是坏的。
// 起点正好落在那一包里，开头就空一小截。所以早跳 LEAD 秒，再按样本截到 s0；不到 LEAD 秒的从头读，不写 -ss（连 -ss 0 都会丢）。取整 1 秒：什么采样率都是整数个样本，截出来和直接跳落在同一个样本上
const LEAD=1;
// 画面比声音晚开始的 mkv、ts（m.wait 记着晚多少秒）：跳到画面开始以前的地方，ffmpeg 会落到画面的第一个完整帧，前面那截声音就没了。所以这一段也从头读
// 从素材第 s0 秒起读 len 秒声音（多读半秒，长度由后面的滤镜卡）：{args 输入怎么写, head 最前面的滤镜，出来第 0 秒就是 s0}
function soundIn(m,s0,len,lost){const gap=m.mpeg?GAP:[],way=wayIn(m,'a',s0),whole=way==='head'||!!m.bflv&&s0<HEAD,tail=`aresample=${SR}:async=1:first_pts=0`,e=m.early,late=e&&!e.a&&e.late.a?[`asetpts=PTS+${fx(e.late.a)}/TB`]:[];
  if(whole){const skip=Math.round(s0*SR);return {args:[...gap,'-t',fx(s0+len+0.5),'-i',m.abs],head:[...(way==='head'?late:[]),tail,...(skip?[`atrim=start_sample=${skip}`,'asetpts=PTS-STARTPTS']:[])]};}
  const at=Number(fx(s0)),from=at-LEAD,jump=from>(m.wait?m.wait+HEAD:m.bflv?HEAD:0)?wayIn(m,'a',from):'head',cut=x=>x>0?[`atrim=start=${fx(x)}`,`asetpts=PTS-round(${fx(x)}*SR)`]:[];
  if(jump==='head')return {args:[...gap,'-t',fx(at+len+0.5),'-i',m.abs],head:[...late,...cut(at),tail]};
  return {args:[...gap,...seekTo(m,from,jump&&lost),'-t',fx(LEAD+len+0.5),'-i',m.abs],head:[...cut(LEAD),tail]};}
function audioPiece(it,A0,A1,j,lost){const c=it.clip,pa=Math.max(it.a,A0),pb=Math.min(it.b,A1),L=pb-pa,sp=c.speed;const s0=srcAt(c,pa/SR),srcLen=Math.max(1,Math.round(L*sp));
  const {args:input,head:f}=soundIn(it.m,s0,srcLen/SR,lost);
  if(it.m.channels===1)f.push('pan=stereo|c0=c0|c1=c0');f.push(`aformat=sample_fmts=fltp:sample_rates=${SR}:channel_layouts=stereo`,`atrim=end_sample=${srcLen}`);
  // pitch 升降几个半音（音高乘 q）；keep_pitch=false 时变速连音高一起变，像磁带快放慢放。先 asetrate 改音高和快慢，再 atempo 把快慢拉回要的倍数
  const q=Math.pow(2,num(c.pitch,0)/12),shift=c.keep_pitch===false?sp*q:q;
  if(Math.abs(shift-1)>1e-9)f.push(`asetrate=${Math.round(SR*shift)}`,`aresample=${SR}`);
  const tempo=sp/(Math.abs(shift-1)>1e-9?Math.round(SR*shift)/SR:1);
  if(Math.abs(tempo-1)>1e-9){let r=tempo;while(r<0.5){f.push('atempo=0.5');r/=0.5;}while(r>100){f.push('atempo=100');r/=100;}f.push('atempo='+fx(r,9));}
  f.push(`atrim=end_sample=${L}`,`apad=whole_len=${L}`,`asetpts='(N/SR+${fx(pa/SR-c.start,9)})/TB'`);
  const fi=num(c.fade_in,0),fo=num(c.fade_out,0),keyed=!!(c.keys&&c.keys.volume&&c.keys.volume.length);
  // 淡入淡出比片段还长、或者从中途起步（切开以后的半截，见 model.js 的 piece）：走下面逐段算 gainAt 的那条路，afade 只会从 0 走到 1
  const fiFrom=num(c.fade_in_from,0),foTo=num(c.fade_out_to,0);
  // 淡入淡出带曲线（平滑、等功率交叉）也走逐段算的那条路：afade 的曲线和 model.js 的式子不是同一条
  const curved=[c.fade_in_curve,c.fade_out_curve].some(v=>v&&v!=='linear');
  if(!keyed&&!curved&&fo<=c.duration+EPS&&fi<=c.duration+EPS&&!fiFrom&&!foTo){if(fi>0)f.push(`afade=t=in:st=0:d=${fx(fi)}:curve=tri`);if(fo>0)f.push(`afade=t=out:st=${fx(Math.max(0,c.duration-fo))}:d=${fx(fo)}:curve=tri`);
    const v=num(c.volume,1);if(Math.abs(v-1)>1e-9)f.push(`volume=${fx(v)}`);}
  else{// 音量打了关键帧（或淡出比片段还长、淡入淡出带曲线）：每 64 个样本（约 1.3 毫秒）照 gainAt 的算式算一次
    const U='(t+0.000667)';let e=propExpr(c,'volume',U);if(fi>0)e=`(${e})*${fadeInExpr(c,U)}`;
    if(fo>0)e=`(${e})*${fadeOutExpr(c,U)}`;
    f.push('asetnsamples=n=64:p=0',`volume=eval=frame:volume='${e}'`,'asetnsamples=n=1024:p=0');}
  f.push('asetpts=N/SR/TB',`adelay=delays=${pa-A0}S:all=1`);
  return {input,chain:`[${j}:a${it.m.mpeg?':0':''}]`+f.join(',')};}
function audioGraph(A0,A1,items,lost){const inputs=[],lines=[];
  for(const it of items){if(it.b<=A0||it.a>=A1)continue;const p=audioPiece(it,A0,A1,inputs.length,lost);inputs.push(p.input);lines.push(`${p.chain}[a${inputs.length-1}]`);}
  if(!inputs.length)return null;const n=A1-A0;
  lines.push((inputs.length>1?inputs.map((_,i)=>`[a${i}]`).join('')+`amix=inputs=${inputs.length}:normalize=0:dropout_transition=0:duration=longest,`:'[a0]')+`atrim=end_sample=${n},apad=whole_len=${n}[aout]`);
  return {script:lines.join(';\n')+'\n',inputs};}

// 切段：从 F0 往后，同时打开的素材（视频另有上限）超了就在那个素材开始的地方切开；一段不超过 maxLen。
// 同一帧上叠了超过上限的层才会超（那一段只有一帧也照样要画）
// 只导一段时（start 起、N 止）就从那一段的开头切起
function chunks(items,N,maxIn,maxVid,maxLen,start){const out=[];const sorted=items.filter(i=>i.cost).sort((x,y)=>x.a-y.a);let F0=Math.max(0,start||0);
  while(F0<N){let F1=Math.min(N,F0+maxLen),nIn=0,nVid=0;
    for(const it of sorted){if(it.b<F0)continue;const s=Math.max(it.a,F0);if(s>=F1)break;nIn++;if(it.video)nVid+=it.video===true?1:it.video;if((nIn>maxIn||nVid>maxVid+1e-9)&&s>F0){F1=s;break;}}
    out.push([F0,F1]);F0=F1;}
  return out;}

// 能共用一个解码的：同一条轨上紧挨着（后一个的第一格就是前一个最后一格的下一格）、同一份素材、摆法完全一样、不透明度一直是 1、没有关键帧，
// 后一个从素材里取的时刻不早于前一个取完的地方、中间跳过的不超过 10 秒（跳太远不如重新找），都离素材结尾 1 秒以上，每个至少 2 格（concat 要算段长）
const SAME=['x','y','scale','rotation','opacity','flip_h','flip_v','brightness','contrast','saturation'];
function groupable(L,fr){const c=L.clip,D=fr.den/fr.num,dur=L.m&&L.m.duration>0?L.m.duration:Infinity;
  return L.kind==='video'&&!L.m.alpha&&L.b-L.a>=1&&!c.keys&&!maskOf(c)&&!c.blend&&!(num(c.blur,0)>0)&&!(c.alpha_in>0)&&!(c.alpha_out>0)&&num(c.opacity,1)>=1&&srcAt(c,L.b*D)<dur-1;}   // 带蒙版的一段一段画
// 调色（grade.js 的全部字段：暗角、颗粒、色温、曲线、LUT…）也要一样：一组只按第一段调色，只比亮度、对比度、饱和度会让后一段加的暗角在导出里没了
const LOOK=SAME.concat(GR.FIELDS.filter(k=>!SAME.includes(k)));
function sameLook(p,q){return p.media===q.media&&LOOK.every(k=>JSON.stringify(p[k]==null?null:p[k])===JSON.stringify(q[k]==null?null:q[k]))&&JSON.stringify(p.crop||null)===JSON.stringify(q.crop||null);}
function groupLayers(layers,fr){const D=fr.den/fr.num;
  for(let i=0;i<layers.length;i++){const L=layers[i];if(!groupable(L,fr))continue;const g=[L];
    while(i+1<layers.length){const P=g[g.length-1],Q=layers[i+1];
      if(Q.tr!==P.tr||Q.a!==P.b+1||!groupable(Q,fr)||!sameLook(P.clip,Q.clip))break;
      const end=srcAt(P.clip,(P.b+1)*D),from=srcAt(Q.clip,Q.a*D);if(from<end-1e-6||from-end>10)break;
      g.push(Q);layers.splice(i+1,1);}
    if(g.length>1){L.group=g.map(x=>({clip:x.clip,a:x.a,b:x.b}));L.b=g[g.length-1].b;}}
  layers.forEach((L,i)=>{L.z=i;});}
function spanOf(doc,opts){
  const cv=M.normalize({canvas:doc&&doc.canvas}).doc.canvas;const fr=rational(num(opts.fps,0)>0?opts.fps:cv.fps);
  const tracks=(doc&&Array.isArray(doc.tracks)?doc.tracks:[]).map(prepTrack);
  const D=tracks.reduce((m,t)=>t.clips.reduce((n,c)=>Math.max(n,M.end(c)),m),0);const N=Math.round(D*fr.num/fr.den);
  if(N<1)throw Error('时间线是空的，没有可以导出的东西。');
  // 只导一段（opts.from、opts.to，时间线上的秒；选区预览用）：只出第 Fa 帧到第 Fb 帧（不含）这一段，
  // 每一帧画什么、每个样本多大声和整片导出时同一位置的那一帧、那个样本一样（同一套算式，只是从这一段的开头切起），成片从 0 秒开始
  const part=opts.from!=null||opts.to!=null;let Fa=0,Fb=N;
  if(part){const a=opts.from==null?0:num(opts.from,NaN),b=opts.to==null?D:num(opts.to,NaN);
    if(a===a&&a>=D-EPS)throw Error(`只导一段：开始的 ${fx(a,3)} 秒已经在时间线结尾（${fx(D,3)} 秒）以后了。`);
    if(!(a>=0)||!(b>a))throw Error(`只导一段：开始和结束要是秒数，开始不小于 0、结束大于开始（现在是 ${opts.from} 到 ${opts.to}）。`);
    Fa=Math.min(N-1,Math.round(a*fr.num/fr.den));Fb=Math.min(N,Math.max(Fa+1,Math.round(b*fr.num/fr.den)));}
  const sample=f=>Math.round(f*fr.den/fr.num*SR);
  return {cv,fr,tracks,N,part,Fa,Fb,TS:sample(N),Sa:sample(Fa),Sb:sample(Fb)};
}
const needReverse=c=>c.reverse===true||c.pending_reverse===true;
function checkReverse(c){if(needReverse(c))throw Error('还有倒放的片段没准备好，等倒放副本做好再导出。');}
// ---- 算出要跑的每一条命令（不起进程） ----
// info：素材相对路径 → {abs, kind, pw, ph（解码出来的像素，已按旋转换好）, dw, dh（显示大小）, duration, hasVideo, hasAudio, channels, matrix}
// texts：文字片段 id → {file（临时文件夹里的名字）, w, h, scale}
function plan(doc,opts,info,texts){opts=opts||{};info=info||{};texts=texts||{};
  const {cv,fr,tracks,N,part,Fa,Fb,TS,Sa,Sb}=spanOf(doc,opts);
  const fm=opts.frame&&num(opts.frame.width,0)>0&&num(opts.frame.height,0)>0?opts.frame:null;const {width:W,height:H}=fm?{width:even(fm.width),height:even(fm.height)}:outSize(cv,opts.height);
  // 换画幅：画面先按原画布合成，合成的大小照新画幅定（blur 放得进、crop 盖得满），最长边不超过上限
  let reframe=null;if(fm){const fill=fm.fill==='crop'?'crop':'blur',k=(fill==='crop'?Math.max:Math.min)(W/cv.width,H/cv.height),cap=Math.min(1,LIMIT.side/Math.max(cv.width*k,cv.height*k));
    let Wp=even(cv.width*k*cap),Hp=even(cv.height*k*cap);if(fill==='crop'){Wp=Math.max(Wp,W);Hp=Math.max(Hp,H);}else{Wp=Math.min(Wp,W);Hp=Math.min(Hp,H);}reframe={W,H,Wp,Hp,fill};}
  if(Math.max(W,H)>LIMIT.side&&opts.editorAudio!==true)throw Error(`成片最长的一边不能超过 ${LIMIT.side} 像素（显卡编码的上限），请选小一点的分辨率。`);
  const enc=opts.encoder||CANDIDATES[0],quality=QUAL[opts.quality]?opts.quality:'standard';
  // 只出声音（opts.sound 是 wav 或 mp3，插件出片的 --audio）：不画画面、不用显卡，声音照整片的算法混、照样调响度
  const sound=opts.sound==='wav'||opts.sound==='mp3'?opts.sound:null,fmt=sound||(opts.format==='mov'?'mov':'mp4');
  const cli=opts.cli||cliFor(99,0),ctx={lost:cli.lost,W,H,fr,bg:cv.background,pix:enc==='h264_qsv'?'nv12':'yuv420p',reframe,hwdec:Array.isArray(opts.hwdec)?opts.hwdec:null,still:opts.still===true,luts:opts.luts instanceof Map?opts.luts:null};
  // 画面：画面轨按数组先后从下往上，文字轨在所有画面轨上面；隐藏的轨不画
  const layers=[],skipped=[];
  for(const kind of sound?[]:['video','text'])for(const tr of tracks){if(tr.kind!==kind||tr.hidden)continue;
    for(const {clip:c,a,b} of trackSlots(tr,fr,N)){let k,m=null,text=null;
      if(kind==='text'&&(a>=Fb||b<Fa))continue;
      if(kind==='text'){text=texts[c.id];if(!text){skipped.push(c.id);continue;}k='text';}
      else if(c.solid)k='solid';else if(c.adjust){if(!GR.active(c))continue;k='adjust';}else{m=info[c.media];
        if(b>=Fa&&a<Fb)checkReverse(c);
        if(b>=Fa&&a<Fb&&m?.hasAudio&&!m.hasVideo)throw Error(`画面轨第 ${fx(c.start,3)} 秒的片段 ${c.id} 需要素材 ${c.media} 的画面，但文件只有声音，请换回有画面的素材。`);
        if(!m||!m.hasVideo)continue;k=m.kind==='image'?'image':c.freeze?'freeze':'video';}
      layers.push({caption:k==='text'&&String(doc.tracks[tracks.indexOf(tr)].name).includes('字幕'),z:layers.length,tr:tracks.indexOf(tr),kind:k,clip:c,a,b,m,text,cost:k==='solid'||k==='adjust'?0:1,video:k==='video'||k==='freeze'?videoWeight(m):0});}}
  layers.unshift(...fillLayers(doc,tracks,cv,info,fr,N,W,H));layers.forEach((L,i)=>{L.z=i;});
  groupLayers(layers,fr);
  const rate=ownRate(opts.bitrate)||rateFor(W,H,fr,quality),enco=opts.codec==='hevc'?hevcArgs(encoderArgs(enc,quality,fr,rate),enc):encoderArgs(enc,quality,fr,rate);
  const branches=opts.variants===undefined?null:require('./export-options.cjs').variants(opts).map((kind,id)=>{
    const preview=kind==='预览480';
    const size=preview?outSize({width:W,height:H},480):{width:W,height:H};
    if(Math.max(size.width,size.height)>LIMIT.side||preview&&Math.min(W,H)<480)
      throw Error('未核。请选短边至少 480 且预览长边不超过 4096 的画幅。');
    return {kind,id,...size,rate:preview?rateFor(size.width,size.height,fr,'small'):rate,
      suffix:id?'_'+kind:'',out:'out'+(id||'')+'.'+fmt};
  });
  if(branches){
    if(skipped.length)throw Error('未核。文字没有画好，请检查这些片段再导出。'+names(skipped));
    if(!layers.some(l=>l.caption&&String(l.clip.text||'').trim()&&l.b>=Fa&&l.a<Fb))
      throw Error('未核。无字幕版需要先有字幕轨，当前没有。请在名含「字幕」的文字轨上放入可见字幕。');
    ctx.branches=branches;
  }
  const video=sound?[]:chunks(layers,Fb,LIMIT.inputs,LIMIT.videos,Math.max(1,Math.round(LIMIT.chunkSec*fr.num/fr.den)),Fa).map(([F0,F1],i)=>{
    const name='v'+String(i+1).padStart(4,'0'),taps={name,list:[]},g=videoGraph(F0,F1,layers,{...ctx,bdName:name+'.bd',taps});
    const args=['-hide_banner','-nostdin','-loglevel','error','-progress','pipe:2','-nostats','-y',...g.inputs.flat(),cli.script,name+'.txt',
      '-map','[vout]','-frames:v',String(F1-F0),...cli.fps,...enco,'-an','-sn','-dn',name+'.mp4','-map','[bd]','-frames:v',String(F1-F0),'-f','null','-'];
    for(const v of branches?.slice(1)||[]){
      args.push('-map','[vout'+v.id+']','-frames:v',String(F1-F0),...cli.fps,
        ...encoderArgs(enc,v.kind==='预览480'?'small':quality,fr,v.rate),'-an','-sn','-dn',name+'_'+v.id+'.mp4');
    }
    return {name,...(branches?{captionDrawn:!!g.captionDrawn}:{}),from:F0,frames:F1-F0,inputs:g.inputs.length,videoInputs:g.inputs.filter(x=>x[0]==='-threads'&&x[1]==='2').length,hw:g.inputs.some(x=>x.includes('-hwaccel')),taps:taps.list,script:g.script,args,layers:g.layers,...(g.files.length?{files:g.files}:{})};});
  // 声音：muted 的轨不出声；隐藏的画面轨照样出声（预览就是这样）；定格、图片、纯色没有声音
  if(branches&&!video.some(v=>v.captionDrawn))
    throw Error('未核。没有可见的字幕画面，请检查字幕时长和透明度。');
  const aitems=[];
  for(const tr of tracks){if(tr.kind==='text'||tr.muted)continue;
    for(const c of tr.clips){if(!audible(c,Sa,Sb))continue;
      checkReverse(c);const m=info[c.media];if(!m||!m.hasAudio)continue;
      const pa=Math.max(0,Math.round(c.start*SR)),pb=Math.min(TS,Math.round(M.end(c)*SR));
      if(m.duration>0&&srcAt(c,pa/SR)>=m.duration)continue;aitems.push({clip:c,m,a:pa,b:pb,cost:1});}}
  const audio=chunks(aitems,Sb,LIMIT.audioInputs,Infinity,LIMIT.audioSec*SR,Sa).map(([A0,A1],i)=>{const name='a'+String(i+1).padStart(4,'0'),g=audioGraph(A0,A1,aitems,cli.lost);
    if(!g)return {name,from:A0,samples:A1-A0,silent:true,inputs:0};
    return {name,from:A0,samples:A1-A0,silent:false,inputs:g.inputs.length,script:g.script,
      args:['-hide_banner','-nostdin','-loglevel','error','-y',...g.inputs.flat(),cli.script,name+'.txt','-map','[aout]','-vn','-c:a','pcm_s16le','-ar',String(SR),'-ac','2',name+'.wav']};});
  const out='out.'+fmt,target=num(opts.loudness,NaN);
  if(opts.loudness!=null&&!(target>=LOUD.min&&target<=LOUD.max))throw Error(`响度目标要在 ${LOUD.min} 到 ${LOUD.max} LUFS 之间。`);
  const ln=`loudnorm=I=${fx(target)}:TP=${fx(LOUD.tp)}`;   // 只量不改
  const loud=target===target?{target,file:'loud.'+(sound||'m4a'),measure:['-hide_banner','-nostdin','-nostats','-f','concat','-safe','0','-i','a.ffconcat','-vn','-af',ln+':print_format=json','-f','null','-']}:null;
  const lists={'v.ffconcat':'ffconcat version 1.0\n'+video.map(v=>`file '${v.name}.mp4'\nduration ${fx(v.frames*fr.den/fr.num)}\n`).join(''),
    'a.ffconcat':'ffconcat version 1.0\n'+audio.map(a=>`file '${a.name}.wav'\nduration ${fx(a.samples/SR)}\n`).join('')};
  // 声音怎么进成片：照画质档编 AAC；调过响度的已经编好、量过，原样搬进去（再编一遍峰值又变了）
  const aac=['-c:a','aac','-b:a',(QUAL[quality]).ab,'-ar',String(SR),'-ac','2'],voice=done=>done?['-c:a','copy']:aac;
  const muxWith=(sound,done)=>['-hide_banner','-nostdin','-loglevel','error','-progress','pipe:2','-nostats','-y','-f','concat','-safe','0','-i','v.ffconcat',...sound,
    // 合段时把 BT.709 有限范围再写进码流一次：核显（h264_qsv）编出来的只标了矩阵，没标原色和传输特性，播放器会按自己的猜法显色
    '-map','0:v:0','-map','1:a:0','-c:v','copy','-bsf:v',(opts.codec==='hevc'?'hevc':'h264')+'_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1',...voice(done),'-movflags','+faststart',out],mux=muxWith(['-f','concat','-safe','0','-i','a.ffconcat']);
  if(loud)loud.mux=muxWith(['-i',loud.file],true);
  // 只有一段画面时（几乎都是）：声音先做好，画面那条 ffmpeg 直接把声音一起写进成片，省掉最后合成片的那个进程和整片再读一遍。
  // 画面编码、改颜色标记、声音编 AAC、faststart 都和分开合成时一样。src 是声音从哪读（调过响度的那份或 a.ffconcat），done 是已经编好
  // 主版只编一次 AAC，副版只复制这条音轨和各自已编码的分段。
  let extraMux=null;
  if(branches){
    extraMux=['-hide_banner','-nostdin','-loglevel','error','-y','-i',out];
    for(const v of branches.slice(1)){
      const file='v'+v.id+'.ffconcat';
      lists[file]=lists['v.ffconcat'].replace(/\.mp4'/g,'_'+v.id+".mp4'");
      extraMux.push('-f','concat','-safe','0','-i',file);
    }
    for(const v of branches.slice(1)){
      extraMux.push('-map',v.id+':v:0','-map','0:a:0','-c','copy','-bsf:v',mux[mux.indexOf('-bsf:v')+1],
        '-movflags','+faststart',v.out);
    }
  }
  const one=!branches&&!sound&&video.length===1?video[0]:null;
  const direct=one?(src,done)=>{const a=one.args,i=a.indexOf(cli.script),o=a.indexOf('-map');
    return [...a.slice(0,i),...src,...a.slice(i,o),'-map','[vout]','-map',`${one.inputs}:a:0`,'-frames:v',String(one.frames),...cli.fps,...enco,
      '-bsf:v',(opts.codec==='hevc'?'hevc':'h264')+'_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1',...voice(done),
      '-sn','-dn','-movflags','+faststart',out,'-map','[bd]','-frames:v',String(one.frames),'-f','null','-'];}:null;
  // 只有一段声音时（几乎都是）：混音和下一步要量的并在同一个 ffmpeg 里。混好的声音先变成 16 位（和写进 wav 的是同一批样本，原来下一步就是读回这份 wav 来量），
  // 一路写 wav，一路量：要调响度时量整条的响度和峰值（调完再量，见 setLoudness），不调时直接量静音和整体响度。少起一两个进程，量到的数一样
  const single=audio.length===1&&!audio[0].silent?audio[0]:null;
  const together=single?{script:single.script.replace(/\[aout\]\n$/,'[amix]\n')+`;\n[amix]aformat=sample_fmts=s16,asplit=2[aout][aq];\n[aq]${loud?ln+':print_format=json':LISTEN()}[aqo]\n`,
    args:single.args.map((x,i,a)=>a[i-1]==='-loglevel'?'info':x).concat(['-map','[aqo]','-vn','-f','null','-'])}:null;
  if(together)together.args.splice(together.args.indexOf('-y'),0,'-nostats');
  // 只出声音：wav 是 48 kHz 16 位双声道，mp3 按画质档的码率
  const coded=sound==='wav'?['-c:a','pcm_s16le','-ar',String(SR),'-ac','2']:sound?['-c:a','libmp3lame','-b:a',QUAL[quality].ab,'-ar',String(SR),'-ac','2']:aac;
  const soundWith=(src,done)=>['-hide_banner','-nostdin','-loglevel','error','-y',...src,'-map','0:a:0',...(done?['-c:a','copy']:coded),out];
  if(sound){mux.splice(0,mux.length,...soundWith(['-f','concat','-safe','0','-i','a.ffconcat']));if(loud)loud.mux=soundWith(['-i',loud.file],true);}
  if(loud){loud.apply=how=>['-hide_banner','-nostdin','-loglevel','error','-y','-f','concat','-safe','0','-i','a.ffconcat','-vn','-af',gainFilter(how,Sb-Sa),...coded,loud.file];
    loud.hear=['-hide_banner','-nostdin','-nostats','-i',loud.file,'-vn','-af',LISTEN().replace('ebur128=','ebur128=peak=true:'),'-f','null','-'];
    loud.tops=['-hide_banner','-nostdin','-loglevel','error','-f','concat','-safe','0','-i','a.ffconcat','-vn','-af',PEAKS,'-f','null','-'];}
  const moving=new Set(),pinnedIds=new Set();for(const v of video)for(const l of v.layers){if(l.pinned)pinnedIds.add(l.id);else if(l.kind==='image'&&l.geo==='dyn')moving.add(l.id);}
  const motion={still:opts.still===true,panels:moving.size+pinnedIds.size,pinned:pinnedIds.size};   // panels：动的漫画格有几格；pinned：其中这一版没让它动的
  return {...(branches?{branches,extraMux}:{}),motion,width:W,height:H,fps:fr,frames:Fb-Fa,duration:(Fb-Fa)*fr.den/fr.num,samples:Sb-Sa,encoder:sound?null:enc,sound,quality,format:fmt,rate,video,audio,together,direct,lists,mux,out,skipped,loud,
    range:part?{from:Fa*fr.den/fr.num,to:Fb*fr.den/fr.num,of:N*fr.den/fr.num}:null,frame:reframe?{width:W,height:H,fill:reframe.fill,picture:[reframe.Wp,reframe.Hp],moved:reframed(layers)}:null};}
// 换画幅时没法自动重排、只是跟着原画面一起缩放（或被裁）的：手工摆过位置、大小、裁剪的画面片段；文字里转了角度、位置在动的照原样摆，可能出画面
function reframed(layers){const pics=[],texts=[];for(const L of layers){const c=L.clip;
    if(L.kind==='text'){if(normRot(c.rotation)||c.keys&&['x','y','scale','rotation'].some(p=>c.keys[p]&&c.keys[p].length>1))texts.push(c.id);}
    else if(L.kind!=='solid'&&(Math.abs(num(c.x,0))>1e-6||Math.abs(num(c.y,0))>1e-6||Math.abs(num(c.scale,1)-1)>1e-6||c.crop||c.keys&&['x','y','scale','rotation'].some(p=>c.keys[p]&&c.keys[p].length)))pics.push(c.id);}
  return {pictures:[...new Set(pics)],texts:[...new Set(texts)]};}
// 整条加一个固定的分贝数；顶过 ceil 的尖峰才过限幅：升到 96 kHz 压，两个采样点中间冒出来的峰也看得到。1 毫秒起、50 毫秒放，不跟着内容走，level=0 不许它自己补音量。
// 限幅器往后挪了 95 个点：末尾先垫 95 个，再从开头切掉。长度按样本数卡死，和画面一样长。cut：压完以后再整条降多少
function gainFilter({gain,ceil,limit,cut=0},samples){
  return `volume=${fx(gain,4)}dB:precision=double`+(limit?`,aresample=96000,apad=pad_len=95,alimiter=limit=${fx(10**(ceil/20))}:attack=1:release=50:level=0,atrim=start_sample=95,asetpts=PTS-STARTPTS`:'')
    +(cut?`,volume=${fx(-cut,4)}dB:precision=double`:'')+`,aresample=${SR},atrim=end_sample=${samples},apad=whole_len=${samples}`;}
// 每 0.02 秒的峰值（升到 96 kHz 看）→ 内容顶到多高：连着 n 格都不低于它的最大值。限幅 50 毫秒才放完，所以每一格把前两格的峰也算上，隔得很近的一串峰照连着的算
const PEAKS='aresample=96000,asetnsamples=1920:p=0,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level+RMS_level,ametadata=mode=print:file=tops.txt';
const levels=(text,key)=>Array.from(String(text).matchAll(new RegExp(key+'=(\\S+)','g')),x=>x[1]==='-inf'?-Infinity:Number(x[1]));
const spread=p=>p.map((x,k)=>Math.max(x,p[k-1]??-Infinity,p[k-2]??-Infinity)),lows=(near,n)=>near.map((_,k)=>k>n?Math.min(...near.slice(k-n-1,k+1)):-Infinity);
// 已经限过幅的声音（修音调过响度的 wav）最高处是齐平的（转过 AAC、垫了配乐就抖开了，认不出），不再给那 dip 分贝，免得调一次压一次
const dipOf=p=>{const top=p.reduce((a,x)=>Math.max(a,x),-Infinity);return p.filter(x=>x>top-0.1).length>=LOUD.level?0:LOUD.dip;};
function solid(text){const p=levels(text,'Peak_level'),near=spread(p),top=n=>near.length>n+1?lows(near,n).slice(n+1).reduce((a,x)=>Math.max(a,x),-Infinity):p.reduce((a,x)=>Math.max(a,x),-Infinity);
  return Math.max(top(LOUD.long),top(LOUD.short)-dipOf(p));}
// 到不了 goal 时，哪几处顶住了、各要降几分贝（从 0 起的秒）。降了这几处整条会轻一点，要多加一点，别处又可能顶到，所以算到不再变为止
function spots(text,m,goal,ceil){const peak=levels(text,'Peak_level'),e=levels(text,'RMS_level').map(x=>10**(x/10)),n=peak.length,cut=new Float64Array(n),dip=dipOf(peak);let out=[];
  const loud=10**((m.i-20)/10),sum=()=>e.reduce((a,x,k)=>a+(x>loud?x*10**(-cut[k]/10):0),0),all=sum()||1;
  for(let turn=0;turn<20;turn++){const cap=ceil-(goal-m.i-10*Math.log10(sum()/all)),near=spread(peak.map((x,k)=>x-cut[k])),hot=new Float64Array(n);
    for(const [w,free] of [[LOUD.long,0],[LOUD.short,dip]])lows(near,w).forEach((x,k)=>{if(x>cap+free+0.05)for(let q=k-w-1;q<=k;q++)hot[q]=Math.max(hot[q],near[q]-cap-free);});
    const now=[];for(let k=0;k<n;k++)if(hot[k]||cut[k]){const last=now[now.length-1],db=cut[k]+hot[k];if(last&&k-last.b<=15){last.b=k;last.db=Math.max(last.db,db);}else now.push({a:k,b:k,db});}
    out=now;if(!hot.some(x=>x>0))break;for(const x of now){x.db=Math.ceil(x.db*2)/2;cut.fill(x.db,x.a,x.b+1);}}
  return out.map(x=>({from:Math.max(0,x.a*2-4)/100,to:Math.min(n*2,x.b*2+6)/100,db:Math.ceil(x.db*2)/2}));}   // 两头各放宽 0.04 秒，音量的关键帧要有地方落下去、起来
// 交出去的那张单子：到目标要动的太多，就只求够到交付检查的下限；还是太多，或者要降得很狠（响的地方连成片，越降整条越轻，算到最后几十分贝）就不列，逐处调等于重做音量。base 是只导一段时那一段的开头
function hold(text,m,ceil,base){const low=MEASURE.loud[0]+1;
  const few=l=>l.length<=LOUD.spots&&l.every(x=>x.db<=LOUD.deep);
  let goal=m.to,list=spots(text,m,goal,ceil);if(!few(list)&&goal>low&&m.got<low){goal=low;list=spots(text,m,goal,ceil);}
  return {goal,count:list.length,list:few(list)?list.map(x=>({...x,from:+(x.from+base).toFixed(2),to:+(x.to+base).toFixed(2)})):[]};}
// 这一遍怎么调：目标差多少加多少，但内容不许顶过压线。m：调之前量到的响度 i、真峰值 peak、内容顶到的 flat，要到的 to；ceil 压线，extra 补编码吃掉的，cut 压完以后再整条降的
function gainFor(m,{ceil,extra,cut}){const want=m.to-m.i+extra,gain=Math.min(want,ceil-m.flat);return {ceil,extra,cut,gain,short:gain<want,limit:m.peak+gain>ceil};}
// 编完量到的数 → 下一遍怎么调；回 null 是就用这一遍
function nextGain(m,how,got,n){if(!got||n>=LOUD.tries)return null;
  const over=got.peak-LOUD.peak,early=n<LOUD.tries-3;
  if(over>0)return gainFor(m,early&&how.limit?{...how,ceil:how.ceil-over-0.1}:{...how,cut:how.cut+over+0.1});   // 编码会把峰顶高一点：压线往下挪，挪几回还不行就整条降
  if(early&&!how.limit&&!how.short&&!how.cut&&Math.abs(got.i-m.to)>0.2)return gainFor(m,{...how,extra:how.extra+m.to-got.i});   // 编码会吃掉零点几分贝，没碰上限就补回来
  return null;}
// 片段的数字缺了、写坏了按格式说明的默认值补上（页面交来的是整理过的，这里只防万一）
function prepTrack(t){const kind=['video','audio','text'].includes(t&&t.kind)?t.kind:'video';
  const clips=(Array.isArray(t&&t.clips)?t.clips:[]).filter(c=>c&&typeof c==='object').map(c=>({...c,start:Math.max(0,num(c.start,0)),duration:num(c.duration,0),
    in:Math.max(0,num(c.in,0)),speed:clamp(num(c.speed,1),0.1,10)})).filter(c=>c.duration>EPS);
  return {kind,muted:t.muted===true,hidden:t.hidden===true,clips};}

// ---- 探 ffmpeg 和显卡编码（结果在进程里记住；试成过的编码器另记在磁盘上） ----
// 试编码：用显卡真编 1 帧 256×144 的黑画面，显卡驱动坏了、显卡被关掉（笔记本省电）都试得出来。只编一帧，轻；
// 有的电脑装着给 ffmpeg 排队的程序，会把「lavfi 输入、只出一帧、输出到 null」这种探测直接放过，不会被冻住（原来编 3 帧，算重活，机器忙时被冻住）。
// 试成过的记在磁盘上（按 ffmpeg 的位置和版本记），七天内不再试；真编码时这个编码器出了错，就从记录里去掉，下次重新试。
// 等不到结果（被冻住、整机太忙）不等于没有显卡编码：最多等 TRY_MS，还等不到就照实说忙，不让调用方改用处理器
// （等太短时机器一忙，就会被误判成没有显卡编码）
const TRY_MS=180000,KEEP_MS=7*24*3600*1000;
// 几份 ffmpeg（media.ffmpegs：用户的，再软件代装的）各探一次；tested 按「哪份 ffmpeg|编码器」记试的结果，tries 记为什么没试成，
// 好说清是驱动太旧、这份 ffmpeg 里没有、还是显卡被占着；「再试一次」能清掉重试
const bases=new Map(),tested=new Map(),tries=new Map();
let lastProbe=null,installer=null,installing=false;
function baseProbe(exe=media.ffmpeg(),own=false){if(!bases.has(exe))bases.set(exe,(async()=>{const o={exe};let v;try{v=await media.run(['-hide_banner','-version'],{exe,max:1e6}).promise;}catch{return {ffmpeg:false,exe,own};}
  if(v.code!==0)return {ffmpeg:false,exe,own};const text=v.out.toString('utf8'),m=/version\s+n?(\d+)\.(\d+)/i.exec(text);const major=m?+m[1]:99,minor=m?+m[2]:0;
  let cpu=false,mp3=false,hw=null;try{const e=(await media.run(['-hide_banner','-encoders'],{...o,max:8e6}).promise).out.toString('utf8');cpu=/\blibx264\b/.test(e);mp3=/\blibmp3lame\b/.test(e);
    const names=[...e.matchAll(/^\s*V\S*\s+(h264_\w+)/gm)].map(x=>x[1]).filter(n=>!NOT_HW.has(n));if(/^\s*V\S*\s+libx264\b/m.test(e)||names.length)hw=names;}catch{}
  let hdr=false,loud=false;try{const f=(await media.run(['-hide_banner','-filters'],{...o,max:8e6}).promise).out.toString('utf8');hdr=/\bzscale\b/.test(f)&&/\btonemap\b/.test(f);loud=/\bloudnorm\b/.test(f);}catch{}
  const version=(text.split(/\r?\n/)[0]||'').trim().slice(0,200),id=exe+'|'+version;   // 换了 ffmpeg（位置或版本）就重新试
  return {ffmpeg:true,exe,own,version,major,minor,cpu,mp3,hdr,loud,hw,id,cli:cliFor(major,minor)};})());return bases.get(exe);}
const encCache=()=>process.env.CREATOR_CUT_ENC_CACHE||path.join(os.tmpdir(),'creator-cut','encoders.json');
function readCache(){try{const j=JSON.parse(fs.readFileSync(encCache(),'utf8'));return j&&typeof j==='object'&&!Array.isArray(j)?j:{};}catch{return {};}}
function writeCache(change){try{const f=encCache(),j=change(readCache());fs.mkdirSync(path.dirname(f),{recursive:true});const t=f+'.'+process.pid+'.tmp';fs.writeFileSync(t,JSON.stringify(j));fs.renameSync(t,f);}catch{}}
const fresh=at=>typeof at==='number'&&Date.now()-at>=0&&Date.now()-at<KEEP_MS;
function remember(id,enc){writeCache(j=>{for(const k of Object.keys(j))if(!fresh(j[k]))delete j[k];j[id+'|'+enc]=Date.now();return j;});}
// 真编码时这个编码器出了错：忘掉它试成过（磁盘和进程里都忘），下次导出重新试
function forget(id,enc){tested.delete(id+'|'+enc);writeCache(j=>{delete j[id+'|'+enc];return j;});}
const tryMs=()=>{const v=Number(process.env.CREATOR_CUT_TRY_MS);return v>0?v:TRY_MS;};
// 试编没成时 ffmpeg 说的话认成哪一种：ffmpeg（这份 ffmpeg 里没有它，或者太旧、不认它的参数）、driver（显卡驱动太旧）、nodevice（没有能用它的显卡，
// 或者显卡被关掉）、inuse（显卡被别的程序占着，常见是录屏、游戏，或者编码的路数用满了）、other（认不出）
function whyFailed(text){const t=String(text||'');
  if(/Unknown encoder|Encoder not found|Unrecognized option|Option not found|Invalid encoder/i.test(t))return 'ffmpeg';
  if(/driver does not support|minimum required|required nvidia driver|update (?:your |the )?(?:graphics )?driver|nvenc API version|driver version|runtime version|too old/i.test(t))return 'driver';
  if(/unsupported device|No capable devices|No NVENC capable|no device available/i.test(t))return 'nodevice';
  if(/out of memory|incompatible client key|too many|busy|in use|resource temporarily/i.test(t))return 'inuse';
  if(/Cannot load|cannot load|failed to (?:open|load)|Could not (?:find|create|open)|no hardware|MFX_ERR|internal MFX session|AMF failed|amfrt|nvcuda|not available|not supported|unsupported/i.test(t))return 'nodevice';
  return 'other';}
// 报错原话只留一句、去掉本机路径（进日志和反馈）
const shortWhy=t=>String(t||'').split(/\r?\n/).map(x=>x.trim()).filter(Boolean).slice(-1).join(' ').replace(/[A-Za-z]:[\\/][^\s'"]*/g,'<路径>').replace(/\/(?:Users|home)\/[^\s'"]*/g,'<路径>').slice(0,200);
function note(b,enc,result,why,detail){tries.set(b.exe+'|'+enc,{ffmpeg:b.own?'软件自带':'这台电脑上的',version:b.version||'',encoder:enc,result,...(why?{why}:{}),...(detail?{detail:shortWhy(detail)}:{})});}
// 回 'ok'（能用）、'fail'（试过，用不了）、'busy'（等了 TRY_MS 没等到结果）。试成、试败在进程里记住，等不到的下次再试；「再试一次」（retry）全清掉重试
function tryEncoder(enc,b){const key=b.id+'|'+enc;
  if(fresh(readCache()[key])){note(b,enc,'ok');return Promise.resolve('ok');}
  if(Array.isArray(b.hw)&&!b.hw.includes(enc)){note(b,enc,'fail','ffmpeg','这份 ffmpeg 里没有 '+enc);return Promise.resolve('fail');}   // -encoders 里没有：不起进程
  if(tested.has(key))return tested.get(key);
  // 照出片时的参数真编 1 帧（参数这份 ffmpeg 不认、驱动不认的，这里就试得出来）
  const job=media.run(['-hide_banner','-nostdin','-loglevel','error','-f','lavfi','-i','color=c=black:s=256x144:r=30','-frames:v','1',...encoderArgs(enc,'standard',{num:30,den:1},2e6),'-f','null','-'],{exe:b.exe,max:1e5});
  const p=new Promise(ok=>{const t=setTimeout(()=>{job.kill();ok(['busy']);},tryMs());
    job.promise.then(r=>{clearTimeout(t);ok(r.killed?['busy']:r.code===0?['ok']:['fail',r.last]);},e=>{clearTimeout(t);ok(['fail',String(e&&e.message||e)]);});})
    .then(([v,last])=>{if(v==='ok')remember(b.id,enc);if(v==='busy'&&tested.get(key)===p)tested.delete(key);
      note(b,enc,v,v==='fail'?whyFailed(last):v==='busy'?'inuse':null,v==='fail'?last:null);return v;});
  tested.set(key,p);return p;}
// 这份 ffmpeg 要试哪几种：认得的按 CANDIDATES 的先后，-encoders 里报的别的 h264_ 硬件编码排在后面；CREATOR_CUT_ENCODERS 能限制（写 none 就一种都不试）
function wanted(b){const want=String(process.env.CREATOR_CUT_ENCODERS||'').split(',').map(s=>s.trim()).filter(Boolean);
  const extra=Array.isArray(b&&b.hw)?b.hw.filter(e=>!CANDIDATES.includes(e)).sort():[];
  const here=CANDIDATES.filter(e=>e==='h264_videotoolbox'?process.platform==='darwin':e==='h264_mf'?process.platform==='win32':true);   // 只有那个系统上才有的，别的系统不列
  return [...here,...extra].filter(e=>!want.length||want.includes(e));}
// 几份 ffmpeg 挨个探：一份里有能用的显卡编码就用这份（media.useFfmpeg），后面的不再试；都没有就用第一份读得出来的（带 libx264 的优先）出处理器编码。
// first：开始导出时只要一种，第一种能用就停；导出框和设置要知道为什么，每种都试
async function survey(stopped,first,from=media.ffmpegs()){const all=[];
  for(const c of from){if(stopped&&stopped())break;const b=await baseProbe(c.exe,c.own);if(!b.ffmpeg){all.push({...b,encoders:[],busy:[]});continue;}
    const ok=[],busy=[];
    for(const e of wanted(b)){if(stopped&&stopped())break;const r=await tryEncoder(e,b);if(r==='ok'){ok.push(e);if(first)break;}else if(r==='busy')busy.push(e);}
    all.push({...b,encoders:ok,busy});if(ok.length)break;}
  const use=all.find(r=>r.encoders.length)||all.find(r=>r.busy.length)||all.find(r=>r.ffmpeg&&r.cpu)||all.find(r=>r.ffmpeg);
  if(use){if(use.exe!==media.ffmpeg())media.useFfmpeg(use.exe);}
  const p=use||{ffmpeg:false,encoders:[],busy:[],cpu:false};lastProbe={at:Date.now(),p,all};log();return p;}
// AV1 只用处理器解（见 HW_CODECS）。有的 ffmpeg 里没有处理器解 AV1 的解码器，只剩要显卡才能用的 av1：选中的是这种，又有软件自带的那份，就换自带的；
// 没有自带的在开始前说清楚，不等到合成画面时才报错
const SOFT_AV1=/(?:libdav1d|libaom-av1|libgav1)/;
async function decodesAv1(exe){try{return SOFT_AV1.test((await media.run(['-hide_banner','-decoders'],{exe,max:8e6}).promise).out.toString('utf8'));}catch{return false;}}
async function forAv1(p,rels,stopped){if(!rels.length||!p.ffmpeg||await decodesAv1(p.exe))return p;
  const own=media.ownFfmpeg();if(own&&own!==p.exe&&await decodesAv1(own))return survey(stopped,true,[{exe:own,own:true}]);
  throw Object.assign(Error('导出没有开始。这台电脑上的 ffmpeg 读不了 AV1 视频。可以换一份完整版 ffmpeg，或者先把这几段从时间线上拿掉再导出。AV1 素材：'+names(rels.sort())),{code:'NOAV1'});}
// 显卡用不上的主要原因（导出框和设置里说的那句按它取）：driver 先于 inuse 先于 nodevice；全都是「这份 ffmpeg 里没有」、软件自带的那份又没装，是 ffmpeg；
// 正在装自带的那份是 installing；能用显卡、还没探过、忙（等不到结果）时是空
function reason(){if(installing)return 'installing';if(!lastProbe)return '';const p=lastProbe.p;if(!p.ffmpeg||p.encoders.length||p.busy.length)return '';
  const whys=[...tries.values()].filter(t=>t.result==='fail').map(t=>t.why);
  for(const k of ['driver','inuse','nodevice'])if(whys.includes(k))return k;
  if(whys.length&&whys.every(w=>w==='ffmpeg'))return media.ownFfmpeg()?'other':'ffmpeg';
  return 'other';}
// 给日志、反馈和设置看的检测结果（不带本机路径）
const diagnosisProbe=()=>lastProbe?lastProbe.p:{ffmpeg:false,encoders:[],busy:[],cpu:false};
function diagnosis(){if(!lastProbe)return null;const p=lastProbe.p;
  return {at:new Date(lastProbe.at).toISOString(),用的ffmpeg:p.ffmpeg?(p.own?'软件自带':'这台电脑上的'):'没有',用的编码:p.encoders&&p.encoders[0]||(p.ffmpeg&&p.cpu?'libx264（处理器）':null),
    原因:reason()||null,试过的:[...tries.values()]};}
// 记进日志：放在试成记录旁边（%TEMP%/creator-cut/编码器检测.json，每次探完覆盖），反馈带上的版本信息里也有这一份（main.cjs 的 fbVersion）
const logFile=()=>path.join(path.dirname(encCache()),'编码器检测.json');
function log(){try{const f=logFile();fs.mkdirSync(path.dirname(f),{recursive:true});fs.writeFileSync(f,JSON.stringify(diagnosis(),null,1));}catch{}}
function readLog(){try{const j=JSON.parse(fs.readFileSync(logFile(),'utf8'));return j&&typeof j==='object'?j:null;}catch{return null;}}
// 剪辑页的导出框、设置里那一行：和开始导出一样，第一种能用就停；都不能用时每种都试过，才说得清为什么（原来每种都试，
// 有显卡编码的电脑上也去试 amf、mf，有的电脑上给 ffmpeg 守门的程序会把它们当处理器编码拦掉；也省时间）
const probe=()=>survey(null,true);
// 开始导出时只要一种：按先后，第一种能用的就是它，后面的不再试
const pick=stopped=>survey(stopped,true);
// 「再试一次」：忘掉这个进程里试过的（换了驱动、关了占显卡的程序、装好了软件自带的 ffmpeg 都要重新试）。原因是「这份 ffmpeg 里没有、自带的没装」时，
// 先叫 main.cjs 装软件自带的那份（setInstaller），装完自己再试；回装没装（installing）
function retry(){bases.clear();tested.clear();tries.clear();lastProbe=null;media.useFfmpeg(null);}
function setInstaller(fn){installer=typeof fn==='function'?fn:null;}
// 正在导出时（不管哪个项目）不清：清了会把这次运行选好的那份 ffmpeg 换掉（useFfmpeg），正在导的后几步可能换到不带显卡编码的那份上，只回现在的结果
async function retryNow(){if(cur)return probe();const before=reason();retry();
  if((before==='ffmpeg'||!media.ffprobe())&&installer&&!installing&&!media.ownFfmpeg()){let started=false;try{installing=true;started=!!(await installer(()=>{installing=false;retry();}));}catch{started=false;}
    if(!started)installing=false;}
  return probe();}
function _reset(){retry();installing=false;installer=null;hwOff=tornBefore=readsOff=false;reads.clear();}
// 显卡解码用哪个接口：用 N 卡编码（h264_nvenc）时用 cuda，别的 Windows 电脑用 d3d11va（A 卡、核显也有），苹果用 videotoolbox（编码也是它在干的时候才用：英特尔虚拟机上编码起不来，解码不报错，画面右半边的颜色却是花的），别的系统照旧处理器解；
// CREATOR_CUT_HWDEC=0 关掉，写成下面认得的接口名就用那一个（几块显卡时指定、测试里造「起不来」）。这次运行里显卡解码起不来过一次（那一段已经换处理器解码重做），以后就不再试。
// 量过（2160×1080 HEVC 剪成 30 秒）：画面那条 ffmpeg 处理器解码 23.9 到 29.0 秒，cuda 6.1 到 10.1 秒，d3d11va 8.0 到 13.0 秒，三种逐帧画面和编出来的码流都一样
let hwOff=false,tornBefore=false;const HW_API=['cuda','d3d11va','dxva2','qsv','vaapi','vulkan','videotoolbox'];
const hwDec=enc=>{const e=String(process.env.CREATOR_CUT_HWDEC||'');if(hwOff||e==='0')return null;if(HW_API.includes(e))return ['-hwaccel',e];
  return enc==='h264_nvenc'?['-hwaccel','cuda']:process.platform==='win32'?['-hwaccel','d3d11va']:process.platform==='darwin'&&/_videotoolbox$/.test(enc)?['-hwaccel','videotoolbox']:null;};
const noHw=args=>{const a=[];for(let i=0;i<args.length;i++){if(args[i]==='-hwaccel'){i++;continue;}a.push(args[i]);}return a;};

// ---- 素材 ----
// 找 ffprobe 在 media.cjs；这里留着给 still-film.cjs 和测试用。找不到回 null，不拿裸名字顶上（media.run 拿到空的 exe 不起任何程序）
function ffprobe(){return media.ffprobe();}
// 电脑上的 ffmpeg 旁边没有 ffprobe、别处也找不到：读不了素材，导出当场说缺什么、怎么办，不再说成素材读不出来
// 【称呼】是Viola的称呼：导出框换成用户起的（export-ui.js），这里报错时拿不到，换成「Viola」
const NO_FFPROBE='缺少读取素材的 ffprobe，不是素材坏了。等软件自动装好或退出重开再试，还不行请【称呼】装完整版 ffmpeg。';
const noProbeError=()=>Object.assign(Error(NO_FFPROBE.split('【称呼】').join('Viola')),{code:'NOPROBE'});
const mcache=new Map();
// 从第 0、2、4……秒读起，各落到哪一张完整帧：[[读起的时刻, 那一张的时刻]…]，都按文件开头算。最多问 400 处，片子长就隔得远一点；每处只读一个包，mp4 几个 GB 的也是一两秒，flv 没有索引，要整份读一遍。
// 问到最后一张以后就没有回话，缺的都在末尾，留下问到的。一处都没有的回 undefined，没问成的（出错、按停杀掉）回 null，都照平常那样读。j 是正在导出的那一个，按停时一起杀
async function leapsOf(exe,abs,index,begin,duration,j){if(j&&j.stopped)return null;const step=Math.max(2,Math.ceil(duration/400)),at=Array.from({length:Math.max(1,Math.ceil(duration/step))},(_,i)=>i*step);
  let off;try{const job=media.run(['-v','error','-select_streams',String(index),'-read_intervals',at.map(t=>(t+begin).toFixed(6)+'%+#1').join(','),'-show_entries','packet=pts_time','-of','csv=p=0',abs],{exe,max:1e6});if(j)off=track(j,job);const r=await job.promise;
    if(r.code!==0||r.killed)return null;const on=r.out.toString('utf8').split(/\s+/).filter(Boolean).map(l=>parseFloat(l)-begin);return on.length&&on.length<=at.length&&on.every(Number.isFinite)?on.map((x,i)=>[at[i],x]):undefined;}catch{return null;}finally{if(off)off();}}
// 苹果包里的 ffmpeg 8 解照片时照 EXIF 里的方向转正，ffprobe 报的宽高却是没转的（手机竖着拍的照片都这样），照没转的摆就压扁了：问第一帧要转多少
async function photoTurn(exe,abs){try{const r=await media.run(['-v','error','-select_streams','v:0','-read_intervals','%+#1','-show_entries','frame_side_data=rotation','-of','json',abs],{exe,max:1e6}).promise;
  for(const f of JSON.parse(r.out.toString('utf8')).frames||[])for(const sd of f.side_data_list||[])if(typeof sd.rotation==='number')return sd.rotation;}catch{}return 0;}
// ts、mpg：whole.ask 里那几个时刻，前面最近的完整帧各在哪，记下该从第几秒读起（它的解码时刻再往前 1 秒；ts 跳转认的是解码时刻，帧率低、带 B 帧时比画面的时刻早不少）。
// 先看前面 3 秒，没有再看 13、26、52 秒……每回只读还没读过的那一截，所有时刻一次问完；一直到开头都没有、没问成的记 0，从头读。按停杀掉的不记
async function wholesOf(m,j){const w=m.whole,exe=media.ffprobe(),zero=m.early?m.early.at:0;let left=[...w.ask].map(k=>({k,s:+k,lo:+k}));w.ask.clear();
  for(let back=3;left.length;back=back<13?13:back*2){const spans=[];
    for(const [a,b] of left.map(x=>[Math.max(0,x.s-back),x.lo+(x.lo<x.s?2:.01)]).sort((p,q)=>p[0]-q[0])){const last=spans[spans.length-1];if(last&&a<=last[1]+2)last[1]=Math.max(last[1],b);else spans.push([a,b]);}
    const keys=[];let ok=true;for(let i=0;ok&&i<spans.length;i+=400){if(j&&j.stopped)return;let off;try{
      const job=media.run(['-v','error','-select_streams','v:0','-read_intervals',spans.slice(i,i+400).map(([a,b])=>(a+zero).toFixed(6)+'%'+(b+zero).toFixed(6)).join(','),'-show_entries','packet=pts_time,dts_time,flags','-of','csv=p=0',m.abs],{exe,max:64e6});
      if(j)off=track(j,job);const r=await job.promise;ok=r.code===0&&!r.killed;for(const x of r.out.toString('utf8').matchAll(/^(-?[\d.]+|N\/A),(-?[\d.]+|N\/A),K/gm)){const p=parseFloat(x[1]),d=parseFloat(x[2]),t=(p===p?p:d)-zero;if(t===t)keys.push([t,(d===d?Math.min(d-zero,t):t)-1]);}}
      catch{ok=false;}finally{if(off)off();}}
    if(j&&j.stopped)return;
    keys.sort((a,b)=>a[0]-b[0]);left=left.filter(x=>{let i=0,n=keys.length;while(i<n){const c=(i+n)>>1;if(keys[c][0]<=x.s+.001)i=c+1;else n=c;}const hit=keys[i-1];x.lo=Math.max(0,x.s-back);
      if(hit&&hit[0]>=x.lo-1||!x.lo){w.at.set(x.k,hit?Math.max(0,hit[1]):0);return false;}return true;});
    if(!ok){for(const x of left)w.at.set(x.k,0);return;}}}
// 要起的命令先空算一遍，看这几份素材里的 ts、mpg 各要从哪些时刻读起，问齐了再真算。没有这类素材、都问过的只算一遍。同时最多问 4 份，摄像机一次拍几十份也不会一下起几十个 ffprobe
async function aimed(infos,make,j){const out=make(),todo=[...new Set(infos)].filter(m=>m&&m.whole&&m.whole.ask.size);if(!todo.length)return out;await pool(todo,4,m=>wholesOf(m,j));return make();}
// 单独读一处用这个，不直接叫 readIn
const readAt=(m,S0,len,lost)=>aimed([m],()=>readIn(m,S0,len,lost));
// 读一份素材的大小、长度、有没有声音（按文件的大小和修改时间记住；落点没问成的不记，下次再问）
async function probeMedia(hit,j0){const key=hit.abs+'|'+hit.st.size+'|'+hit.st.mtimeMs;if(mcache.has(key))return mcache.get(key);
  const exe=media.ffprobe();if(!exe)throw noProbeError();
  let r,off,timer;
  try{
    const probe=media.run(['-v','error','-print_format','json','-show_streams','-show_format',hit.abs],{exe,max:8e6});
    if(j0)off=track(j0,probe);
    timer=setTimeout(()=>probe.kill(),60000);
    r=await probe.promise;
    if(r.killed||j0?.stopped)return null;
  }catch(e){if(e&&e.code==='NOFFMPEG')throw noProbeError();return null;}
  finally{clearTimeout(timer);off?.();}
  if(r.code!==0)return null;let j;try{j=JSON.parse(r.out.toString('utf8'));}catch{return null;}
  const ss=Array.isArray(j.streams)?j.streams:[];const v=ss.find(s=>s.codec_type==='video'&&!(s.disposition&&s.disposition.attached_pic));const a=ss.find(s=>s.codec_type==='audio');
  const kind=media.kindOf(hit.abs);let pw=v?+v.width||0:0,ph=v?+v.height||0:0;
  let rot=0;for(const sd of (v&&v.side_data_list)||[])if(typeof sd.rotation==='number')rot=sd.rotation;if(!rot&&v&&v.tags&&v.tags.rotate)rot=+v.tags.rotate||0;
  if(process.platform==='darwin'&&kind==='image'&&v)rot=await photoTurn(exe,hit.abs);
  const sarM=/^(\d+):(\d+)$/.exec(v&&v.sample_aspect_ratio||'');const sar=sarM&&+sarM[1]>0&&+sarM[2]>0?sarM[1]/sarM[2]:1;
  let dw=pw*sar,dh=ph;if(Math.abs(rot)%180===90){[pw,ph]=[ph,pw];[dw,dh]=[dh,dw];}
  const cs=v&&v.color_space||'';const yuv=v&&/^yuv|^nv|^p0/.test(v.pix_fmt||'');
  // 没标颜色矩阵的视频：编码的高 720 以上按 BT.709，以下按 BT.601（Chromium 的软件解码也是这样猜的）
  const matrix=yuv&&(!cs||/unknown|unspecified/.test(cs))?(+v.height>=720?'bt709':'bt601'):null;
  const duration=num(+(j.format&&j.format.duration),0)||num(+(v&&v.duration),0)||num(+(a&&a.duration),0);
  const trc=v&&/^(arib-std-b67|smpte2084)$/.exec(v.color_transfer||'');
  const hdr=trc?{t:trc[1],p:/^(bt2020|bt709)$/.test(v.color_primaries||'')?v.color_primaries:'bt2020',m:/^(bt2020nc|bt2020c|bt709)$/.test(v.color_space||'')?v.color_space:'bt2020nc',r:v.color_range==='pc'?'full':'limited'}:null;
  const steady=!!v&&steadyOf(j.format&&j.format.format_name,v.r_frame_rate,v.avg_frame_rate);
  const slack=v?slackOf(v.time_base,v.r_frame_rate):0;   // 帧时刻取整带来的余量，给 SLACK 用
  const am=v&&v.tags&&Object.keys(v.tags).find(k=>k.toLowerCase()==='alpha_mode');const alpha=am&&String(v.tags[am])==='1'&&/^vp[89]$/.test(v.codec_name||'')?v.codec_name:null;
  // 颜色标签只写了一半的视频（写了范围、矩阵，没写基色、曲线；不少工具导出的就这样）：浏览器整套不认，按「窄范围、高 720 以上 BT.709」猜，
  // 导出照写了的那几项算，预览就比成片对比大、偏色。retag 是预览那份该补成什么（media.cjs 的 tagCopy），不用补是 null
  const known=x=>!!x&&!/unknown|unspecified|reserved/.test(x),full=!!v&&(v.color_range==='pc'||/^yuvj/.test(v.pix_fmt||''));
  const codes={bt709:1,fcc:4,bt470bg:5,smpte170m:6,smpte240m:7,bt2020nc:9},real=v&&known(cs)?cs:v&&+v.height>=720?'bt709':'smpte170m',family=m=>/^(bt470bg|smpte170m)$/.test(m)?'bt601':m;
  const retag=v&&kind==='video'&&!hdr&&/^(h264|hevc)$/.test(v.codec_name||'')&&codes[real]&&!(known(cs)&&known(v.color_primaries)&&known(v.color_transfer))&&
    (full||family(real)!==(+v.height>=720?'bt709':'bt601'))&&Math.abs(num(+(j.format&&j.format.start_time),0))<=.001?{codec:v.codec_name,matrix:codes[real],full}:null;
  const out={alpha,retag,codec:v?String(v.codec_name||''):'',pix:v?String(v.pix_fmt||''):'',abs:hit.abs,kind,pw,ph,dw,dh,duration:kind==='image'?0:duration,hasVideo:!!v&&pw>0&&ph>0,hasAudio:kind!=='image'&&!!a,channels:a?+a.channels||2:0,matrix,hdr,slack,steady,start:num(+(j.format&&j.format.start_time),0),mpeg:/^mpeg(ts)?$/.test(String(j.format&&j.format.format_name||''))};
  // 早多少、晚多少都从 ffmpeg 认的文件开头数起。没有数据的声音量不到采样率，它的开始时刻是假的，不算跟文件一起开始
  if(out.mpeg){const at=parseFloat(j.format&&j.format.start_time),late=x=>x?num(parseFloat(x.start_time)-at,0):0,on=x=>!!x&&!!x.codec_name&&(x.codec_type!=='audio'||+x.sample_rate>0)&&Math.abs(parseFloat(x.start_time)-at)<1e-5;
    if(Number.isFinite(at))out.early={v:on(v),a:on(a),at,late:{v:late(v),a:late(a)}};if(out.hasVideo)out.whole={at:new Map(),ask:new Set()};}
  if(out.hasVideo&&out.hasAudio&&(out.mpeg||/matroska/.test(String(j.format.format_name||'')))){const w=num(parseFloat(v.start_time)-parseFloat(j.format.start_time),0);if(w>.05)out.wait=w;}
  if(kind==='image'&&!out.hasVideo)return null;if(kind!=='image'&&!out.hasVideo&&!out.hasAudio)return null;
  if(kind!=='image'&&out.hasVideo&&!steady&&v.has_b_frames>0){const f=String(j.format.format_name||'');out.bflv=f==='flv';if(/\b(mp4|flv)\b/.test(f))out.leaps=await leapsOf(exe,hit.abs,v.index,num(+j.format.start_time,0),duration,j0);if(out.leaps===null)return out;}
  if(mcache.size>500)mcache.delete(mcache.keys().next().value);mcache.set(key,out);return out;}
// 这一份时间线真正要用到的素材：画出来的、出声的（muted 的轨上的音频、隐藏又不出声的画面不算）
function audible(c,Sa,Sb){
  return !c.hidden&&!c.solid&&(!c.freeze||needReverse(c))&&c.media&&media.kindOf(c.media)!=='image'&&
    (num(c.volume,1)>0||c.keys?.volume?.length)&&Math.max(Sa,Math.round(c.start*SR))<Math.min(Sb,Math.round(M.end(c)*SR));
}
// 用展开过转场和后期替换的时间线。画面按实际占用的帧，声音按样本，隐藏的画面轨仍可出声。
function inputsFor(doc,opts,pending){
  const {cv,fr,tracks,N,Fa,Fb,Sa,Sb}=spanOf(doc,opts),pictures=new Set(),all=new Set(),looks=[];
  const video=opts.sound!=='wav'&&opts.sound!=='mp3';
  if(video&&cv.fill?.kind==='image')pictures.add(cv.fill.media);
  for(const t of tracks){
    if(video&&t.kind==='video'&&!t.hidden)for(const {clip:c,a,b} of trackSlots(t,fr,N)){
      if(b<Fa||a>=Fb)continue;
      if(needReverse(c))pending?.add(c.pending_id||c.id);
      if(c.lut)looks.push(c);
      if(!c.solid&&!c.adjust&&c.media)pictures.add(c.media);
    }
    if(t.kind!=='text'&&!t.muted)for(const c of t.clips)if(audible(c,Sa,Sb)){
      if(needReverse(c))pending?.add(c.pending_id||c.id);
      all.add(c.media);
    }
  }
  return {pictures:[...pictures],all:[...new Set([...pictures,...all])],looks};
}
function usedMedia(doc,seen,opts={},pending){const deps=inputsFor(doc,opts,pending);return seen?deps.pictures:deps.all;}
async function pool(list,n,fn){let i=0;await Promise.all(Array.from({length:Math.min(n,list.length)},async()=>{while(i<list.length)await fn(list[i++]);}));}
const names=list=>list.slice(0,8).join('、')+(list.length>8?` 等 ${list.length} 个`:'');
function pngSize(b){if(!b||b.length<24||b.readUInt32BE(0)!==0x89504e47||b.readUInt32BE(12)!==0x49484452)return null;const w=b.readUInt32BE(16),h=b.readUInt32BE(20);return w>0&&h>0&&w<=16384&&h<=16384?{w,h}:null;}

// ---- 跑起来 ----
let cur=null;// 正在导出的那一个（同一时刻只许一个）
// 试看片（插件出片带 --draft）放在这件活的草稿区：只认项目里 .creator/scratch/ 下面的文件夹（剪辑页不会给这一项），按真实路径核过还在那里面
function draftDirOf(folder,dir){const b=fs.realpathSync.native(folder),box=path.join(b,'.creator','scratch'),want=path.resolve(require('./export-options.cjs').own(String(dir||'')));
  if(!inside.within(box,want))throw Error('试看片只能放在项目的草稿区（.creator/scratch）里。');fs.mkdirSync(want,{recursive:true});
  const real=fs.realpathSync.native(want);if(!inside.within(fs.realpathSync.native(box),real))throw Error(inside.OUT);return real;}
function dirOf(folder,rel){const abs=inside.target(folder,rel);const dir=path.dirname(abs);fs.mkdirSync(dir,{recursive:true});
  const b=fs.realpathSync.native(folder),real=fs.realpathSync.native(dir);if(!inside.within(b,real))throw Error(inside.OUT);return real;}
// 上次没删掉的临时文件夹（软件被强关）：起它的进程已经不在了才删
// 这个进程自己留下的（上一次导出删的时候文件被占着没删掉）：不是正在导出的那一个就删；没有 owner.txt 的（建了文件夹还没写就被关了）放了一小时以上才删。
// 插件那边（plugins/cut/main.py 的 leftovers）在每次出片前、停下以后也照同样的规矩扫一遍，并且认得出进程号已经给了后来的程序
function sweep(dir){let list=[];try{list=fs.readdirSync(dir,{withFileTypes:true});}catch{return;}
  for(const d of list){if(!d.isDirectory()||!d.name.startsWith('.creator-export-'))continue;const p=path.join(dir,d.name);
  let pid=0,known=false;try{const m=/^creator-export pid=(\d+)\b/.exec(fs.readFileSync(path.join(p,'owner.txt'),'utf8'));pid=m?+m[1]:0;known=true;}catch{}
  let gone;
  if(!known){let age=0;try{age=Date.now()-fs.statSync(p).mtimeMs;}catch{}gone=age>3600*1000;}
  else if(!pid)gone=false;
  else if(pid===process.pid)gone=!(cur&&cur.tmp&&path.resolve(cur.tmp)===path.resolve(p));
  else{let alive=false;try{process.kill(pid,0);alive=true;}catch(e){alive=e.code==='EPERM';}gone=!alive;}
  if(gone)try{fs.rmSync(p,{recursive:true,force:true,maxRetries:3,retryDelay:100});}catch{}}}
// 软件被关时（进程退出）正在导出的那一个：临时文件夹同步删一遍（ffmpeg 还占着的删不掉，下次导出前 sweep 再删）
process.on('exit',()=>{dropCopies();const j=cur;if(j&&j.tmp)try{fs.rmSync(j.guard?j.guard.temp(j.tmp):j.tmp,{recursive:true,force:true});}catch{}});
async function start(o,ctx){if(cur)throw Object.assign(Error('上一个还在导出。'),{code:'BUSY'});
  const id='x'+Date.now().toString(36)+crypto.randomBytes(3).toString('hex');let done;const me={id,folder:ctx.folder,stopped:false,run:null,pid:null,finished:new Promise(r=>{done=r;}),stage:'prepare',framesDone:0,cur:0};
  cur=me;let tmp=null;
  try{const folder=ctx.folder,doc=o.doc;if(!doc||!Array.isArray(doc.tracks))throw Error('没收到时间线。');const editor=ctx.editor?require('./export-options.cjs'):null;
    const opts=editor?editor.options(doc,o.opts):o.opts&&typeof o.opts==='object'?o.opts:{};
    const guard=editor?editor.boundary(folder):opts.variants!==undefined||ctx.changed?
      require('./export-options.cjs').boundary(folder,opts.draftDir):null;me.guard=guard;
    // 素材：都要在项目里、读得出来，不然开始前就拒绝（项目外、不存在的不起任何进程）
    if(opts.variants!==undefined){
      require('./export-options.cjs').variants(opts);
      if(!doc.tracks.some(t=>t.kind==='text'&&!t.hidden&&String(t.name).includes('字幕')&&
          t.clips.some(c=>!c.hidden&&String(c.text||'').trim())))
        throw Error('未核。无字幕版需要先有字幕轨，当前没有。请在「字幕」轨添加字幕。');
    }
    const {all:rels,pictures,looks}=inputsFor(doc,opts),info=Object.create(null),bad=[];
    if(guard)for(const rel of rels){
      try{guard.source(rel);}catch{bad.push(rel);}
    }
    if(bad.length)throw Error('这些素材不在项目里、不存在或含有链接，没有开始导出：'+names(bad.sort()));
    await pool(rels,4,async rel=>{if(me.stopped)return;const hit=inside.parts(rel)&&media.kindOf(rel)?(guard?guard.source(rel):inside.stat(folder,rel)):null;const m=hit&&hit.st.isFile()?await probeMedia(hit,me):null;if(m)info[rel]=m;else bad.push(rel);});
    if(me.stopped)throw STOP;
    if(bad.length)throw Error('这些素材在项目外、不存在或读不出来，没有开始导出：'+names(bad.sort()));
    // 用到了时刻往回跳过的 ts、mpg 里说不准的那一截：不出片（clock.cjs）。很大的一份要查一会儿，先让窗口说一声，按停也马上停
    if(!ctx.guarded)await Promise.race([require('./clock.cjs').check(folder,doc,{sound:opts.sound,from:opts.from,to:opts.to,slow:()=>{try{ctx.send('export-progress',{id,stage:'check',percent:0});}catch{}}}),new Promise(r=>{me.wake=r;})]);
    if(me.stopped)throw STOP;
    // 用户点过「用这一版」的地方还露着没处理过的原片：不出片，说清楚（窗口和后台都走这里）
    if(!ctx.guarded)await require('./post-guard.cjs').check(folder,doc,{sound:opts.sound,from:opts.from,to:opts.to,window:!!ctx.editor});   // guarded：headless.cjs 自己已经过了，带着成员写的原因
    if(me.stopped)throw STOP;
    // 试显卡编码可能要等几分钟（机器忙），这期间按停照样马上停
    // 只出声音不编画面，不用试显卡编码
    const sound=opts.sound==='wav'||opts.sound==='mp3';
    const stopped=()=>me.stopped,av1=pictures.filter(rel=>info[rel].codec==='av1'&&info[rel].hasVideo);
    const p=sound?await baseProbe():await Promise.race([pick(stopped).then(p=>forAv1(p,av1,stopped)),new Promise(r=>{me.wake=r;})]);if(me.stopped||!p)throw STOP;
    if(sound&&!p.ffmpeg)throw Error('没找到 ffmpeg，导不了声音。');if(opts.sound==='mp3'&&!p.mp3)throw Error('这台电脑的 ffmpeg 里没有 mp3 编码（libmp3lame），出不了 mp3，可以改出 wav。');
    const ch=sound?{encoder:null}:chooseEncoder(p);if(ch.error)throw Object.assign(Error(ch.error),{noEncoder:!!ch.noEncoder,busy:!!ch.busy,encoders:p.ffmpeg&&!ch.busy?[...p.encoders,...(p.cpu?['libx264']:[])]:undefined});me.ffmpegId=p.id;
    const hdr=pictures.filter(rel=>info[rel].hdr);if(hdr.length&&!p.hdr)throw Error('没开始导出。这台电脑的导出工具转不了 HDR 画面，直接导会发灰。可以找Viola帮忙换完整版导出工具、重启软件，或先从时间线拿掉后再导。HDR 素材：'+names(hdr.sort()));
    if(opts.loudness!=null&&!p.loud)throw Error('没开始导出，因为这台电脑的导出工具不支持调整响度。可以选「保持原样」直接导出，或换成完整版导出工具后再试。');
    const texts=Object.create(null),bufs=[];let n=0;
    for(const t of Array.isArray(o.texts)?o.texts:[]){if(!t||typeof t.id!=='string'||!(t.png instanceof Uint8Array))continue;const b=Buffer.from(t.png.buffer,t.png.byteOffset,t.png.byteLength),d=pngSize(b);if(!d)continue;
      const file='t'+String(++n).padStart(5,'0')+'.png';texts[t.id]={file,w:d.w,h:d.h,scale:num(t.scale,1)>0?t.scale:1};bufs.push([file,b]);}
    const how={...opts,editorAudio:!!guard&&sound,encoder:ch.encoder,cli:p.cli,hwdec:sound?null:hwDec(ch.encoder),luts:GX.loadLuts(folder,{tracks:[{clips:looks}]})};
    const pl=await aimed(Object.values(info),()=>plan(doc,how,info,texts),me);if(me.stopped)throw STOP;
    if(guard)for(const rel of rels)guard.source(rel);
    const baseName=cleanName(opts.name||doc.name),dir=guard?guard.directory():opts.draftDir?draftDirOf(folder,opts.draftDir):dirOf(folder,'导出/'+baseName+'.'+pl.format);if(!guard)sweep(dir);   // 页面只清理自己创建的临时目录。
    const relDir=path.relative(fs.realpathSync.native(folder),dir).split(path.sep).join('/');
    // 强制重出只跳过复用。最后占名字时，普通出片和剪辑页一样保留原件。
    const wanted=baseName+'.'+pl.format,keepRel=new Set((Array.isArray(opts.keep)?opts.keep:[]).map(String));
    const file=pl.branches?wanted:uniqueName(baseName,pl.format,x=>fs.existsSync(path.join(dir,x)));
    me.publisher=guard||require('./export-options.cjs').boundary(folder,opts.draftDir);
    tmp=fs.mkdtempSync(path.join(dir,'.creator-export-'));if(!inside.within(fs.realpathSync.native(folder),fs.realpathSync.native(tmp)))throw Error(inside.OUT);
    if(guard)guard.temp(tmp);
    fs.writeFileSync(path.join(tmp,'owner.txt'),'creator-export pid='+process.pid+' at='+Date.now()+'\n');for(const [f,b] of bufs)fs.writeFileSync(path.join(tmp,f),b);
    if(me.stopped)throw STOP;
    me.filmed=files=>require('./post-film.cjs').keep(folder,doc,{from:opts.from,to:opts.to,sound:opts.sound},files);   // 记下成片从头到尾用了哪份素材的哪几秒
    // 编到一半编码器自己断了：换下一种，画面从头再出（声音已经做好了，不用重来）
    if(!sound)me.swap=async()=>{const gone=[...(me.switched||[]),me.encoder],enc=await following(gone,p);if(!enc||me.stopped)return false;
      const next={...how,encoder:enc,hwdec:hwDec(enc)},again=await aimed(Object.values(info),()=>plan(doc,next,info,texts),me);if(me.stopped)return false;
      for(const k of ['encoder','video','direct','mux','extraMux'])pl[k]=again[k];Object.assign(me,{encoder:enc,switched:gone});return true;};
    Object.assign(me,{tmp,dir,relDir,file,wanted,protectedName:keepRel.has(relDir+'/'+wanted),plan:pl,encoder:ch.encoder,t0:Date.now()});
    if(pl.branches||ctx.changed)me.strict=true;
    runJob(me,ctx).finally(done);
    return {id,file:relDir+'/'+file,width:pl.width,height:pl.height,frames:pl.frames,encoder:ch.encoder,cpu:!!ch.cpu};   // cpu：这一遍是处理器编码（会慢），页面和插件据此说一句
  }catch(e){
    if(o?.opts?.variants!==undefined&&e!==STOP&&e instanceof Error&&!e.message.includes('未核'))e.message='未核。'+e.message;
    if(tmp)try{fs.rmSync(me.guard?me.guard.temp(tmp):tmp,{recursive:true,force:true});}catch{}if(cur===me)cur=null;done();if(e===STOP)throw Object.assign(Error('已经停了。'),{code:'STOPPED'});throw e;}}
function progress(j){const pl=j.plan,total=pl?pl.frames:0,v=j.framesDone+j.cur;const ad=pl&&pl.audio.length?j.audioDone/pl.audio.length:0;
  const pct=j.stage==='audio'?5*ad:j.stage==='loud'?5:j.stage==='video'?5+92*(total?v/total:0):j.stage==='mux'?97+3*clamp(j.muxDone||0,0,1):j.stage==='done'?100:0;
  return {id:j.id,done:j.stage==='audio'?0:Math.min(total,v),total,stage:j.stage,percent:Math.round(clamp(pct,0,100)*10)/10};}
// 起一个 ffmpeg（经 media.run，在临时文件夹里跑）。-progress 的 frame= 记成进度，别的行留最后几行当出错原因
// 起过的 ffmpeg 记进临时文件夹的 ffmpeg.pids：出片的程序被强行结束时它们可能还活着、占着临时文件，插件那边（plugins/cut/main.py 的 leftovers）照这份结束它们再删
// 只给长任务查一次进程创建时间。短任务结束后取消查询，避免每个小片段都启动 Python。
const birthScript=`import ctypes,sys
k=ctypes.windll.kernel32
h=k.OpenProcess(0x1000,False,int(sys.argv[1]))
if h:
 t=[ctypes.c_ulonglong() for _ in range(4)]
 if k.GetProcessTimes(h,*map(ctypes.byref,t)):print(t[0].value)
 k.CloseHandle(h)`;
function notePid(j,pid,live){
  const py=process.env.CREATOR_PYTHON;
  if(process.platform!=='win32'||!py||!path.isAbsolute(py)||!j.tmp)return;
  const seen=Date.now(),tmp=j.tmp,active=()=>live()&&j.tmp===tmp&&j.pid===pid&&!j.stopped;
  const timer=setTimeout(()=>{
    if(!active())return;
    require('node:child_process').execFile(py,['-I','-S','-B','-c',birthScript,String(pid)],
      {windowsHide:true,timeout:3000},(err,out)=>{
        if(err||!active()||!/^\d{18,19}$/.test(out.trim()))return;
        // 父进程收到号码后才启动的同号进程绝不能写进记录。
        if((BigInt(out.trim())-116444736000000000n)/10000n>BigInt(seen))return;
        try{fs.appendFileSync(path.join(tmp,'ffmpeg.pids'),pid+':'+out.trim()+'\n');}catch{}
      });
  },1000);
  timer.unref();
  return timer;
}
function track(j,r){(j.runs||(j.runs=new Set())).add(r);j.run=r;const off=()=>{j.runs.delete(r);if(j.run===r)j.run=null;};return off;}
function checkedRun(j,args,options){
  if(j.strict){
    const tmp=j.guard.temp(j.tmp),home=process.platform==='darwin'?fs.realpathSync.native(j.folder):j.folder;   // 苹果：素材给的是真实路径，/tmp、/var 这类写法要先换成真的才算得出相对路径
    for(const arg of args){
      if(path.isAbsolute(arg))j.guard.source(path.relative(home,arg).split(path.sep).join('/'));
      else if(/^[a-z0-9_]+\.(?:png|wav|m4a|mp3|txt|ffconcat|mp4|mov)$/i.test(arg)){
        const st=fs.lstatSync(path.join(tmp,arg),{throwIfNoEntry:false});
        if(st&&(!st.isFile()||st.nlink!==1))throw Error(inside.OUT);
      }
    }
  }
  let timer,live=true;
  const run=media.run(args,{...options,onPid:pid=>{
    j.pid=pid;timer=notePid(j,pid,()=>live);
  }});
  const done=()=>{live=false;clearTimeout(timer);};
  run.promise.then(done,done);return run;
}
function exec(j,args,onFrame){const tail=[];const r=checkedRun(j,args,{mode:'lines',cwd:j.tmp,max:1e6,
  onLine:l=>{const m=/^frame=(\d+)/.exec(l);if(m){if(onFrame)onFrame(+m[1]);}else if(!/^\w+=/.test(l)){tail.push(l);if(tail.length>12)tail.shift();}}});
  const off=track(j,r);return r.promise.then(x=>{off();if(j.stopped)throw STOP;if(x.code!==0)throw Object.assign(Error('ffmpeg 出错'),{exitCode:x.code,detail:tail.join('\n')||x.last});return x;},
    e=>{off();if(j.stopped)throw STOP;throw e;});}
// 量响度：loudnorm 第一遍把量到的数以 JSON 打在最后几行，收下全部输出（最多 400 行）再取最后那一块
// both：回 {json, lines}（混音顺手量的那条要全部输出，最多 4000 行）
// 静音区间单独收，日志只留结尾给响度和错误提示用。
function silenceLine(state,line){
  const m=/silence_(start|end):\s*(-?[\d.]+)/.exec(line);
  if(!m)return false;
  const at=Math.max(0,+m[2]);
  if(m[1]==='start'){
    if(state.open!=null)state.bad=true;
    state.open=at;
  }else{
    if(state.open==null||at<state.open)state.bad=true;
    else state.spans.push([state.open,at]);
    state.open=null;
  }
  return true;
}
function audioLog(){
  const lines=[],state={spans:[]};lines.silences=state;
  return {lines,onLine:l=>{
    if(silenceLine(state,l))return;
    lines.push(l);if(lines.length>400)lines.shift();
  }};
}
function measure(j,args,both){const {lines,onLine}=audioLog();const r=checkedRun(j,args,{mode:'lines',cwd:j.tmp,max:1e6,onLine});
  const off=track(j,r);return r.promise.then(x=>{off();if(j.stopped)throw STOP;if(x.code!==0)throw Object.assign(Error('ffmpeg 出错'),{detail:lines.slice(-12).join('\n')});
    const text=lines.join('\n'),a=text.lastIndexOf('{'),b=text.lastIndexOf('}');let json=null;try{json=a>=0&&b>a?JSON.parse(text.slice(a,b+1)):null;}catch{}return both?{json,lines}:json;},
    e=>{off();if(j.stopped)throw STOP;throw e;});}
// 出完的声音量静音和整体响度（和画面同时做）
function listen(j,args){const {lines,onLine}=audioLog();const r=checkedRun(j,args,{mode:'lines',cwd:j.tmp,max:1e6,onLine});
  const off=track(j,r);return r.promise.then(x=>{off();if(j.stopped)throw STOP;return x.code===0?lines:null;},e=>{off();if(j.stopped)throw STOP;return null;});}
// 编画面时顺手量黑屏：每一段的 metadata 文件里 lavfi.black_start、black_end 是这一段里的秒（一段开头是 0）；接成整片的秒，段与段接着黑的连起来，只留 0.25 秒以上的
function blackFrom(texts,offs,end){const segs=[];let open=null;
  texts.forEach((t,i)=>{let at=0;for(const l of String(t||'').split(/\r?\n/)){let m=/pts_time:([\d.]+)/.exec(l);if(m){at=+m[1];continue;}
      m=/^lavfi\.black_start=([\d.]+)/.exec(l);if(m){const v=offs[i]+(+m[1]);if(open==null)open=v;continue;}
      m=/^lavfi\.black_end=([\d.]+)/.exec(l);if(m){const v=offs[i]+(+m[1]);if(open!=null)segs.push([open,v]);open=null;}}
    // 这一段结尾还黑着、下一段一开头又是黑的：连起来，不在段的接缝上断开
    if(open!=null&&i+1<texts.length&&!new RegExp('^lavfi\\.black_start=0(\\.0+)?\\s*$','m').test(String(texts[i+1]||'')))segs.push([open,offs[i+1]]),open=null;
    else if(open!=null&&i+1<texts.length)return;});
  if(open!=null)segs.push([open,end]);const r3=v=>Math.round(v*1000)/1000;return segs.filter(([a,b])=>b-a>=MEASURE.blackSec-1e-6).map(([a,b])=>[r3(a),r3(b)]);}
// 整幅黑那几份记录 → 整片的几段。空文件是量过、一段也没有；读不到、半截、起止不成对、先后颠倒、超出这一段的，都回 null，算没量成
function readMarks(names,offs,end){try{const texts=names.map(n=>fs.readFileSync(n+'.bd','utf8'));
  return texts.every((t,i)=>markedRight(t,(i+1<offs.length?offs[i+1]:end)-offs[i]))?blackFrom(texts,offs,end):null;}catch{return null;}}
// 帧头后面总跟着至少一行标记（画面自带的别的标记也算），最后一行总有换行，止总比起晚；只剩帧头、键名缺一截、写了一半的都不算完整
function markedRight(text,length){if(!text)return true;if(!text.endsWith('\n'))return false;let open=false,last=0,head=null;
  for(const l of text.split(/\r?\n/)){if(!l.trim())continue;
    if(/^frame:/.test(l)){if(head===0||!/^frame:\d+\s+pts:\S+\s+pts_time:\S+\s*$/.test(l))return false;head=0;continue;}
    if(head===null||!l.includes('='))return false;head++;if(!/black/i.test(l.split('=')[0]))continue;
    const m=/^lavfi\.black_(start|end)=(\d+(?:\.\d+)?)$/.exec(l);
    if(!m||(m[1]==='start')===open||+m[2]<last||open&&+m[2]<=last||+m[2]>length+0.1)return false;open=!open;last=+m[2];}
  return head!==0&&head!==null;}
async function silence(file,samples){const bytes=samples*4,h=Buffer.alloc(44);h.write('RIFF',0);h.writeUInt32LE(36+bytes,4);h.write('WAVEfmt ',8);h.writeUInt32LE(16,16);h.writeUInt16LE(1,20);h.writeUInt16LE(2,22);
  h.writeUInt32LE(SR,24);h.writeUInt32LE(SR*4,28);h.writeUInt16LE(4,32);h.writeUInt16LE(16,34);h.write('data',36);h.writeUInt32LE(bytes,40);
  const fh=await fs.promises.open(file,'w');try{await fh.write(h);const z=Buffer.alloc(1<<20);for(let left=bytes;left>0;left-=z.length)await fh.write(z,0,Math.min(left,z.length));}finally{await fh.close();}}
// 编到一半是不是编码器自己断的：和后期工具包 postkit/media.py 的 broke 同一套。被人停掉的（没留一句话就退了）、硬盘满、滤镜写错、素材坏，都不算，换一种编码也一样
function broke(enc,e){const text=String(e&&(e.detail??e.ff??e.last)||''),code=e&&(e.exitCode??e.code),name=String(enc||'').replace(/^h264_/,'(?:h264|hevc)_');
  if(!enc||code===0||/No space left|ENOSPC|Permission denied|Access is denied|Read-only file system/i.test(text))return false;
  if(/video encoding failed|Error (?:submitting (?:a )?(?:video )?frame to the encoder|encoding a frame)|OpenEncodeSession|EncodePicture/i.test(text))return true;
  if(/Error (?:writing|muxing|closing file|opening (?:input|output))|filter|before EOF|Error (?:while )?decoding|Invalid NAL|moov atom|not divisible/i.test(text))return false;
  return new RegExp('\\[(?:vost#\\S*/)?'+name+' @ [^\\n]*(?:error|fail|invalid)','i').test(text)||!text.trim()&&(code>=0xC0000000&&code<0xD0000000&&code!==0xC000013A&&code!==0xC0000142||[-4,-6,-7,-8,-11].includes(code));}
// 苹果：试编只编一小张，真出片时系统的编码器还可能不接（画幅太大、竖着的 4K、正被别的软件占着），说法和显卡的不一样，也有不报错、少出几帧的
const balked=(enc,e)=>enc==='h264_videotoolbox'&&(e?.message==='帧数不对'||encoderBroke(e?.detail||e?.message));
// 断了以后换哪一种：同一份 ffmpeg 里挨个试没断过的显卡编码，都不行用处理器；没有别的了回 null
async function following(gone,p=lastProbe&&lastProbe.p){if(!p||!p.ffmpeg)return null;
  for(const e of wanted(p))if(!gone.includes(e)&&await tryEncoder(e,p)==='ok')return e;
  return p.cpu&&!gone.includes('libx264')?'libx264':null;}
const encoderBroke=d=>/nvenc|qsv|amf|videotoolbox|libx264|encoder/i.test(String(d||''))&&/init|open|fail|error/i.test(String(d||''));
function why(e,stage){const d=String(e&&(e.detail||e.message)||'');
  if(/No space left|ENOSPC|not enough space/i.test(d))return '磁盘空间不够，没有导出完。';
  if(encoderBroke(d))return '编码器出错了，没有导出完。可以重启软件，或者换一档画质再试。';
  return {loud:'调整响度时出错了，没有导出。再试一次，还不行就选「保持原样」。',audio:'混声音时出错了，没有导出完。',video:'合成画面时出错了，没有导出完。',mux:'合成成片时出错了，没有导出完。'}[stage]||'导出出错了，没有导出完。';}
// 调响度：编一遍、把编好的那份解开量一遍，真峰值过线就改一改再编。量不到的照用这一遍，数字空着
async function setLoudness(j,pl,m,T){m={...m,to:pl.loud.target,flat:-Infinity};let tops='';
  if(m.peak+m.to-m.i>LOUD.tp-3){try{await exec(j,pl.loud.tops);tops=fs.readFileSync(T('tops.txt'),'utf8');}catch(e){if(e===STOP||j.stopped)throw e;}m.flat=/Peak_level=/.test(tops)?solid(tops):m.peak;}   // 没量出来就一处都不压
  let how=gainFor(m,{ceil:LOUD.tp,extra:0,cut:0}),last=how;
  for(let n=1;how;n++){await exec(j,pl.loud.apply(how));const t0=Date.now(),lines=j.heard=await listen(j,pl.loud.hear)||[];j.heardSec=(Date.now()-t0)/1000;
    const i=parseMeasure(lines,0).loudness,p=lines.map(l=>/^\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS/.exec(l)).filter(Boolean).pop();
    const got=Number.isFinite(i)&&p?{i,peak:p[1]==='-inf'?-Infinity:Number(p[1])}:null;
    j.loud={from:m.i,to:m.to,gain:Math.round((how.gain-how.cut)*10)/10,got:got?got.i:null,peak:got&&Number.isFinite(got.peak)?got.peak:null,limited:how.limit};last=how;
    how=nextGain(m,how,got,n);}
  // 内容顶住了、到不了目标：把要先调低的几处交出去
  if(last.short&&tops)j.loud.spots=hold(tops,{...m,got:j.loud.got??-Infinity},last.ceil-0.3,pl.range?pl.range.from:0);}
async function runJob(j,ctx){const send=(t,d)=>{try{ctx.send(t,d);}catch{}};let pl=j.plan;const T=n=>path.join(j.guard?j.guard.temp(j.tmp):j.tmp,n);let result=null;
  const tick=setInterval(()=>send('export-progress',progress(j)),500);if(tick.unref)tick.unref();send('export-progress',progress(j));
  // 先做声音（混音、调响度、量静音和响度），再做画面（一段段编码、顺手量黑屏）。两边同时做时，限制并发的环境里会冻住其中一个 ffmpeg，
  // 忙的时候反而更慢，没有稳定的好处，所以一先一后；省下的是出完片再整片解码一遍量黑屏、静音的那一步
  const fail=(e,stage)=>{if(e&&e!==STOP&&!e.stage)e.stage=stage;if(e!==STOP&&!j.failed)j.failed=e;throw e;};
  const sound=async()=>{j.audioDone=0;j.stage='audio';let first=null,t0=Date.now();
    // 只有一段声音：混音和量并在一个 ffmpeg 里（plan 的 together）
    if(pl.together){const a=pl.audio[0];if(j.stopped||j.failed)throw STOP;fs.writeFileSync(T(a.name+'.txt'),pl.together.script);first=await measure(j,pl.together.args,true);j.audioDone++;}
    else for(const a of pl.audio){if(j.stopped||j.failed)throw STOP;if(a.silent)await silence(T(a.name+'.wav'),a.samples);else{fs.writeFileSync(T(a.name+'.txt'),a.script);await exec(j,a.args);}j.audioDone++;}
    for(const [n,s] of Object.entries(pl.lists))fs.writeFileSync(T(n),s);
    if(!pl.loud&&first){j.heard=first.lines;j.heardSec=(Date.now()-t0)/1000;return;}
    if(pl.loud){j.stage='loud';const m=first?first.json:await measure(j,pl.loud.measure);
      // 一点声音都没有（量出来是 -inf 或极小）就不调，照原样合进去
      if(m&&Number(m.input_i)>-70){await setLoudness(j,pl,{i:Number(m.input_i),peak:Number(m.input_tp)},T);return;}}
    const src=['-f','concat','-safe','0','-i','a.ffconcat'];t0=Date.now();
    j.heard=await listen(j,['-hide_banner','-nostdin','-nostats',...src,'-vn','-af',LISTEN(),'-f','null','-']);j.heardSec=(Date.now()-t0)/1000;};
  const picture=async()=>{for(;;)try{return await shoot();}catch(e){
    if(e===STOP||j.stopped||!j.swap||!broke(j.encoder,e)&&!balked(j.encoder,e))throw e;
    if(j.ffmpegId)forget(j.ffmpegId,j.encoder);if(!await j.swap())throw e;j.framesDone=0;j.cur=0;}};
  const shoot=async()=>{j.stage='video';
    for(const v of pl.video){if(j.stopped||j.failed)throw STOP;
      fs.writeFileSync(T(v.name+'.txt'),v.script);for(const [f,b] of v.files||[])fs.writeFileSync(T(f),b);let got=-1;const go=args=>exec(j,args,f=>{got=f;j.cur=Math.min(f,v.frames);});
      // 只有一段画面：这一条直接出成片（带上做好的声音），后面不再合成
      const args=pl.direct?pl.direct(j.loud?['-i',pl.loud.file]:['-f','concat','-safe','0','-i','a.ffconcat'],!!j.loud):v.args;
      const torn=()=>v.hw&&v.taps.some(x=>fs.statSync(T(x.file),{throwIfNoEntry:false})?.size>0);
      try{const x=await go(args);if(v.hw&&x.lost||torn())throw Object.assign(Error('显卡解出来的画面缺了一块'),{torn:true});}catch(e){if(e===STOP||j.stopped||!v.hw||pl.branches&&!e.torn||broke(j.encoder,e))throw e;
        // 显卡解码起不来（驱动坏了、显卡被别的程序占满、被关掉），或者解出来的画面缺了一块：这一段换处理器解码重做一遍，编码照旧用显卡；滤镜图里的 format 在处理器解码时什么都不做，
        // 出的画面和显卡解的一样。起不来的，以后这次运行不再试显卡解码；缺一块的可能只是碰巧那一下，下次照旧用显卡（每次都有旁路看着），再缺一次才不试了。结果里 decoder 照实写 cpu
        if(!e.torn||tornBefore)hwOff=true;else tornBefore=true;j.cpuDecoded=true;got=-1;j.cur=0;fs.writeFileSync(T(v.name+'.txt'),noTap(v.script,v.taps));await go(noHw(args));}
      // 每一段的帧数必须一帧不差，差了说明算错了，不能悄悄交一份跑偏的成片
      if(got>=0&&got!==v.frames)throw Object.assign(Error('帧数不对'),{detail:`${v.name} 应为 ${v.frames} 帧，实际 ${got} 帧`});j.framesDone+=v.frames;j.cur=0;}};
  try{await sound().catch(e=>fail(e,j.stage));await picture().catch(e=>fail(e,'video'));
    if(j.stopped)throw STOP;
    if(!pl.direct){j.stage='mux';for(const [n,s] of Object.entries(pl.lists))fs.writeFileSync(T(n),s);
      await exec(j,j.loud?pl.loud.mux:pl.mux,f=>{j.muxDone=f/pl.frames;});
      if(pl.extraMux&&!j.stopped)await exec(j,pl.extraMux);}
    if(j.stopped)throw STOP;
    let file=j.file,replaced=false;
    let more;
    if(pl.branches){
      const stem=path.basename(j.wanted,'.'+pl.format);
      const items=pl.branches.map(v=>({out:v.out,stem:v.id?stem.slice(0,70)+v.suffix:stem}));
      const files=await j.guard.batch(j.tmp,items,pl.format,()=>j.stopped||ctx.cancelled?.());
      file=files[0];
      more=pl.branches.slice(1).map(v=>({state:'done',ok:true,variant:v.kind,file:j.relDir+'/'+files[v.id],stamp:stampOf(path.join(j.dir,files[v.id]),ctx.job),
        width:v.width,height:v.height,frames:pl.frames,fps:[pl.fps.num,pl.fps.den],rate:v.rate,
        seconds:Math.round((Date.now()-j.t0)/100)/10,measured:{error:'未核。黑屏只量了有字幕主版。'}}));
    }else{
      file=await j.publisher.publish(j.tmp,pl.out,path.basename(j.wanted,'.'+pl.format),pl.format);
    }
    j.stage='done';
    const v0=pl.video.length?pl.video[0].from:0,fps=pl.fps.num/pl.fps.den;
    const black=readMarks(pl.video.map(v=>T(v.name)),pl.video.map(v=>(v.from-v0)/fps),pl.duration);   // null 是没量成
    const heard=j.heard?parseMeasure(j.heard,pl.samples/SR):null;
    result=['export-done',{...(more?{variant:'有字幕',more}:{}),id:j.id,file:j.relDir+'/'+file,wanted:j.relDir+'/'+j.wanted,replaced,protectedName:!!j.protectedName,locked:!!j.locked,abs:path.join(j.dir,file),stamp:stampOf(path.join(j.dir,file),ctx.job),raw:heard?{black,silence:heard.loudness==null?null:heard.silence,loudness:heard.loudness,seconds:Math.round((j.heardSec||0)*10)/10}:null,seconds:Math.round((Date.now()-j.t0)/100)/10,encoder:j.encoder,cpu:j.encoder==='libx264',...(j.switched?{switched:j.switched}:{}),motion:pl.motion,frames:pl.frames,width:pl.width,height:pl.height,fps:[pl.fps.num,pl.fps.den],range:pl.range,frame:pl.frame,rate:pl.rate,loudness:j.loud||null,decoder:!pl.video.some(v=>v.hw)?'cpu':j.cpuDecoded?'cpu-after-gpu-failed':'gpu'}];
  }catch(e){result=e===STOP||j.stopped?['export-stopped',{id:j.id}]:['export-failed',{id:j.id,encoder:j.encoder,exitCode:e?.exitCode,why:pl.branches?'未核。多版导出失败，请检查编码器并行能力和磁盘是否支持硬链接，或单独导出主版。':j.guard&&e?.publish?e.message:why(e,e&&e.stage||j.stage),detail:String(e&&(e.detail||e.message)||'').slice(0,2000)}];
    // 编画面时编码器自己出错（驱动坏了、显卡被关掉）：不再信它试成过，下次导出重新试
    if(result[0]==='export-failed'&&(e&&e.stage||j.stage)==='video'&&j.ffmpegId&&encoderBroke(result[1].detail))forget(j.ffmpegId,j.encoder);}
  finally{clearInterval(tick);
    try{await fs.promises.rm(j.guard?j.guard.temp(j.tmp):j.tmp,{recursive:true,force:true,maxRetries:5,retryDelay:200});}catch{}
    if(cur===j)cur=null;if(result[0]==='export-done'&&j.filmed)j.filmed([result[1].file,...(result[1].more||[]).map(v=>v.file)]);if(result[0]==='export-done'&&!ctx.guarded)require('./post-guard.cjs').note(ctx.folder,'film',result[1].file,[]);require('../tally.cjs').exported(...result,{ai:!!ctx.guarded,trial:/^\.creator\//.test(j.relDir||'')});send(...result);}}   // 用户自己在窗口里又出了一次同名的：成员以前那条不再说
function killAll(j){if(j.run&&!j.runs?.has(j.run))j.run.kill();for(const r of j.runs||[])r.kill();}
async function stop(id){const j=cur;if(!j||id&&j.id!==id)return {stopped:false};j.stopped=true;killAll(j);if(j.wake)j.wake();await j.finished;return {stopped:true};}
function stopAll(){const j=cur;if(!j)return Promise.resolve();j.stopped=true;killAll(j);if(j.wake)j.wake();return j.finished;}
// 现在在导出的那一个（测试核进程号、临时文件夹用）
function current(){return cur?{id:cur.id,pid:cur.pid,tmp:cur.tmp||null,stage:cur.stage}:null;}

// 从项目里一份视频取第 t 秒那一帧（时刻不晚于 t 的最后一帧，同 video 元素），缩到 w×h 给出 RGBA。只解码不编码视频（rawvideo）
async function grab(folder,o){const rel=String(o.file||'');const hit=inside.parts(rel)?inside.stat(folder,rel):null;if(!hit||!hit.st.isFile())throw Error('没找到这份视频。');
  const m=await probeMedia(hit);let w=Math.round(num(o.w,0)),h=Math.round(num(o.h,0));if(!(w>0&&h>0)){if(!m||!m.hasVideo)throw Error('这份文件里没有画面。');w=m.pw;h=m.ph;}
  w=clamp(w,1,8192);h=clamp(h,1,8192);const t=Math.max(0,num(o.t,0)),S0=Math.max(0,t-1),from=await readAt(m||{abs:hit.abs},S0,t-S0+1,!!(m&&m.early&&!m.early.v&&((await baseProbe()).cli||{}).lost));
  const vf=from.head+`settb=1/1000000000,setpts='(T-${fx(t-S0+TEPS,9)})/TB',fps=fps=30:start_time=0:round=up,scale=${w}:${h}:flags=bicubic,format=rgba`;
  const r=await media.run(['-hide_banner','-nostdin','-loglevel','error',...from.args,'-an','-sn','-dn',
    '-vf',vf,'-frames:v','1','-f','rawvideo','-c:v','rawvideo','-'],{max:w*h*4+16}).promise;
  if(r.code!==0||r.out.length<w*h*4)throw Error('取不到这一帧。');const b=r.out.subarray(0,w*h*4);return {width:w,height:h,rgba:new Uint8Array(b.buffer,b.byteOffset,b.length)};}

// ---- 出完片自己量黑屏、静音和响度（短的黑屏看片时容易漏） ----
// 只处理声音的 ffmpeg 都带 -vn：给 ffmpeg 排队的程序一般把带 -vn 的算小活，处理器不太忙就放行，不和编画面的重活抢名额
// 一遍 ffmpeg：先带着显卡解码读（-hwaccel auto）。有的核显上它一起就崩，不会自己退回：退出码不是 0 就不带显卡从头再读一遍（readTwice）。画面缩成 160×90 再找黑屏（0.25 秒以上），声音找 -50 dB 以下 1.5 秒以上的静音，再量整体响度
const MEASURE={blackSec:0.25,pixTh:0.10,picTh:0.98,silenceDb:-50,silenceSec:1.5,loud:[-18,-12]};
// 黑的画面上压着字幕、角标、小人时，黑的不到 98%，上面那条量不出来。成片放好以后另外读一遍来量：画面缩成 160×90，接近纯黑（离全黑不到 4%）的点记成 255，别的记成 0，
// 再把画面正中那块放大一份接在下面，等于正中多算两遍（夜景里的人和东西在正中，字幕、角标不在）。每一帧吐一个平均数，83% 以上是黑的算「大部分是黑的」。
// 黑底白字的卡和片尾分不出来，只请人看一眼。它只读成片，和出片、和整幅黑的那一遍都不相干，量不成只说它没量成
const COVERED={middle:'crop=128:42:16:18,scale=160:180:flags=neighbor',picTh:0.83,pixTh:0.04};
// 同一遍里顺带看整幅是不是一个颜色（显卡解码出错时会放出整片纯绿，也可能是紫、灰）：每个点和画面正中那个点比，亮度、两个色度各差几。
// 差得不超过 off 的那几样才打一行：先看整幅（YHIGH 是九成的点亮度差都不超过），再看正中那块。整幅都一样算纯色；上面压着字幕、角标的，正中那块全一样、整幅九成一样也算。
// 正中那个点自己是什么颜色（YMIN、UMIN、VMIN）每一帧都记：又暗又没颜色的是黑，归上面两样说，解码出错的绿亮度也是 0，不能当成黑；和时间线上自己放的颜色差不到 own 的，就是自己放的
const PLAIN={sec:0.5,off:3,grey:20,own:16,mark:{YHIGH:'h',YMAX:'y',UMAX:'u',VMAX:'v'},tint:['YMIN','UMIN','VMIN']};
const tell=(key,most)=>`metadata=mode=print:key=lavfi.signalstats.${key}${most==null?'':`:value=${most+0.5}:function=less`}:file='pipe\\:2':direct=1`;   // direct：一行一行写，两处打的不会搅在一起
const coverArgs=abs=>['-hide_banner','-nostdin','-nostats','-loglevel','error','-hwaccel','auto','-i',abs,'-map','0:v:0','-an','-sn','-dn',
  '-vf',`scale=160:90,format=yuv420p,split=3[k][p][q];[q]crop=2:2:80:38,signalstats,${PLAIN.tint.map(k=>tell(k)).join()},scale=160:90:flags=neighbor[r];[p][r]blend=all_mode=difference,signalstats,${['YHIGH','YMAX','UMAX','VMAX'].map(k=>tell(k,PLAIN.off)).join()},crop=128:42:16:18,signalstats,${['YMAX','UMAX','VMAX'].map(k=>tell(k,PLAIN.off)).join()},nullsink;[k]lutyuv=y='if(lte(val,${Math.floor(16+219*COVERED.pixTh)}),255,0)',split=2[w][m];[m]${COVERED.middle}[c];[w][c]vstack,signalstats,${tell('YAVG')}`,'-f','null','-'];
// 一帧两行：帧头（帧号从 0 起一个不差）和那个平均数。少一帧、多一帧、断在半截、数不对，整份都不算数
// 看颜色的那几行也是帧头加一个数，记在那一帧名下（mark 里的字母，大部分是黑的记 k）。plain 回三样：算纯色的几段，其中整幅真没有别的东西的几段，每一帧正中是什么颜色
function coverRecord(frames){let n=0,head=false,at=0,bad=false;const dark=[],seen=[],tint=[],out=()=>bad||head||n!==frames||!(n>0);
  const plain=i=>{const has=k=>(seen[i]||'').split(k).length-1,least=Math.min(has('y'),has('u'),has('v'));if(!has('h')||!least)return 0;
    const [y,u,v]=tint[i]||[];if(![y,u,v].every(Number.isFinite))throw Error('这一帧没记下颜色');return Math.hypot(u-128,v-128)<=PLAIN.grey&&(has('k')||y<=16+219*MEASURE.pixTh&&least>1)?0:least;};   // 整幅的和正中的各打一遍，两遍都有就是整幅一样
  const runs=(least,fps)=>{const r=[];for(let i=0;i<n;i++){if(plain(i)<least)continue;const last=r.at(-1);if(last&&last[1]===i)last[1]=i+1;else r.push([i,i+1]);}return r.map(([a,b])=>[a/fps,b/fps]);};return {get count(){return n;},
  line(l){if(bad)return;const h=/^frame:(\d+)\s+pts:-?\d+\s+pts_time:[-+\d.e]+\s*$/.exec(l);if(h){at=+h[1];if(head||at>=frames)bad=true;head=true;return;}
    const c=/^lavfi\.signalstats\.([A-Z]+)=(\d+(?:\.\d+)?)\s*$/.exec(l);if(c&&c[1]!=='YAVG'){const m=PLAIN.mark[c[1]],k=PLAIN.tint.indexOf(c[1]);if(!head||!m&&k<0)bad=true;head=false;if(m)seen[at]=(seen[at]||'')+m;else (tint[at]||(tint[at]=[]))[k]=+c[2];return;}
    const v=/^lavfi\.signalstats\.YAVG=(\d+(?:\.\d+)?)\s*$/.exec(l);if(v){if(!head||at!==n||+v[1]>255)bad=true;head=false;n++;const on=+v[1]>=255*COVERED.picTh-1e-3,last=dark.at(-1);
      if(on)seen[at]=(seen[at]||'')+'k';if(on&&last&&last[1]===n-1)last[1]=n;else if(on)dark.push([n-1,n]);return;}
    if(/^frame:|signalstats/.test(l))bad=true;},   // 别的行是 ffmpeg 自己的话，看它的退出码
  segs(fps){return out()?null:dark.map(([a,b])=>[a/fps,b/fps]);},plain(fps){return out()?null:{all:runs(1,fps),bare:runs(2,fps),tint};}};}
// 抄副本的、读副本的 ffmpeg 都登记在这里。停的是真的那个进程，等它退了才算停完；readsOff 以后不再起新的
const reads=new Set();let readsOff=false;
// 这一版是哪个文件：文件编号、大小、修改时间（到纳秒），加上这次出片的任务编号。量之前、量之后、交付检查时都拿它核，对不上就不算量过这一条。写成字：数太大，JSON 的数装不下
const stampFrom=st=>({id:String(st.ino),size:String(st.size),mtime:String(st.mtimeNs)});
function stampOf(abs,job){try{return {...stampFrom(fs.statSync(abs,{bigint:true})),job};}catch{return null;}}
const sameFilm=(a,b)=>!!a&&!!b&&['id','size','mtime'].every(k=>a[k]===b[k]);
// 量的时候不占着成片：Windows 上 ffmpeg 开着一个文件，用户就改不了名、挪不走、删不掉、盖不掉。所以先抄一份独立的副本（硬链接不行，那还是同一个文件），两遍都读副本，量完就删。
// 抄的时候由 node 打开成片，它打开时允许别人同时改名、挪走、删掉。副本放软件自己的临时目录，名字带进程号；哪次没删成（软件被强行关了），下次出片开头补删
const copiesDir=()=>path.join(os.tmpdir(),'creator-cut','measure'),copies=new Set();
function dropCopies(){for(const d of [...copies])try{fs.rmSync(d,{recursive:true,force:true,maxRetries:3,retryDelay:100});copies.delete(d);}catch{}}
function sweepCopies(){let list=[];try{list=fs.readdirSync(copiesDir(),{withFileTypes:true});}catch{return;}
  for(const d of list){const p=path.join(copiesDir(),d.name),m=/^(\d+)-[0-9a-f]{8}$/.exec(d.name);if(!m||!d.isDirectory()||copies.has(p))continue;
    let busy=false;if(+m[1]!==process.pid)try{process.kill(+m[1],0);busy=true;}catch(e){busy=e.code==='EPERM';}
    if(busy)try{busy=Date.now()-fs.statSync(p).mtimeMs<24*3600*1000;}catch{}   // 进程号可能早就给了别的程序，量一次用不了一天
    if(!busy)try{fs.rmSync(p,{recursive:true,force:true,maxRetries:3,retryDelay:100});}catch{}}}
// 回 {abs,drop}。盘不够、抄不成、不是刚才放好的那个文件、抄的中途它变了，都回 null，算没量成
async function copyFilm(abs,stamp){const dir=path.join(copiesDir(),process.pid+'-'+crypto.randomBytes(4).toString('hex')),to=path.join(dir,'film'+path.extname(abs)),off=new AbortController();copies.add(dir);
  const drop=async()=>{try{await fs.promises.rm(dir,{recursive:true,force:true,maxRetries:5,retryDelay:200});copies.delete(dir);}catch{}};
  const got=await timed(beat=>({kill:()=>off.abort(),promise:(async()=>{let from,out;
    try{from=await fs.promises.open(abs,'r');const same=async()=>sameFilm(stamp,stampFrom(await from.stat({bigint:true})));if(!await same())return null;
      await fs.promises.mkdir(dir,{recursive:true});const room=await fs.promises.statfs(dir,{bigint:true});if(room.bavail*room.bsize<BigInt(stamp.size)+BigInt(LIMIT.spareBytes))return null;
      out=await fs.promises.open(to,'wx');const buf=Buffer.allocUnsafe(1<<22);let n=0;
      for(;;){off.signal.throwIfAborted();const {bytesRead}=await from.read(buf,0,buf.length,null);if(!bytesRead)break;
        for(let at=0;at<bytesRead;)at+=(await out.write(buf,at,bytesRead-at,null)).bytesWritten;n+=bytesRead;beat();}
      return String(n)===stamp.size&&await same()?to:null;}
    finally{await from?.close();await out?.close();}})()}),LIMIT.copyStallMs,Infinity).catch(()=>null);
  if(got===to)return {abs:to,drop};await drop();return null;}
const quitted=(all,ms=LIMIT.quitMs)=>{let timer;return Promise.race([Promise.all(all).then(()=>true),new Promise(ok=>{timer=setTimeout(()=>ok(false),ms);})]).finally(()=>clearTimeout(timer));};
const readFilm=(args,onLine,stallMs,allMs)=>timed(beat=>media.run(args,{mode:'lines',max:1e6,onLine:l=>{beat();onLine(l);}}),stallMs,allMs);
function timed(run,stallMs,allMs){if(readsOff)return Promise.resolve({killed:true});
  const t0=Date.now();let last=t0;const job=run(()=>{last=Date.now();});
  const one={kill:()=>job.kill(),gone:job.promise.then(r=>r,error=>({error}))};reads.add(one);one.gone.then(()=>reads.delete(one));
  let timer;const late=new Promise(ok=>{timer=setInterval(()=>{const now=Date.now();if(now-last<=stallMs&&now-t0<=allMs)return;clearInterval(timer);job.kill();quitted([one.gone]).then(()=>ok({late:true}));},Math.max(10,Math.min(5000,stallMs/4,allMs/4)));});
  return Promise.race([one.gone,late]).finally(()=>clearInterval(timer));}
// 带显卡的那一遍自己断了（退出码不是 0），不带显卡从头再读一遍。被叫停的（killed：不带 over 的 stopReads 也算）、等太久停掉的、软件要退了的、没起来的，都不再起；本来就不带显卡的（只听声音）不重来。
// fresh 每一遍叫一次，回这一遍的行往哪儿记，两遍不混。allMs 是两遍一共的
async function readTwice(args,fresh,stallMs,allMs){const t0=Date.now(),r=await readFilm(args,fresh(),stallMs,allMs),left=allMs-(Date.now()-t0);
  if(r.code===0||r.killed||r.late||r.error||readsOff||left<=0||!args.includes('-hwaccel'))return r;return readFilm(noHw(args),fresh(),stallMs,left);}
// 停掉正在抄、正在读的，回「是不是都退了」。over：软件要退了，后面的也不再起
function stopReads(over){if(over)readsOff=true;const all=[...reads];all.forEach(r=>r.kill());return quitted(all.map(r=>r.gone));}
// 读一遍成片（出片时给的是它的副本），回大部分是黑的那几段（成片里的秒）和整幅一个颜色的那几段（plain）；是 null 就是没量成，不往外抛
async function covered(abs,frames,fps,onStep){const t0=Date.now();let rec,segs=null,plain=null;
  const fresh=()=>{const mine=rec=coverRecord(frames);return l=>{mine.line(l);if(onStep)onStep(mine.count);};};
  try{const r=await readTwice(coverArgs(abs),fresh,LIMIT.readStallMs,Infinity);if(r.code===0&&!r.late){segs=rec.segs(fps);plain=rec.plain(fps);}}catch{}
  return {segs,plain,seconds:(Date.now()-t0)/1000};}
const LISTEN=()=>`silencedetect=n=${MEASURE.silenceDb}dB:d=${MEASURE.silenceSec},ebur128=framelog=quiet`;
function measureArgs(abs,sound){if(sound)return ['-hide_banner','-nostdin','-nostats','-i',abs,'-vn','-af',`silencedetect=n=${MEASURE.silenceDb}dB:d=${MEASURE.silenceSec},ebur128=framelog=quiet`,'-f','null','-'];
  return ['-hide_banner','-nostdin','-nostats','-hwaccel','auto','-i',abs,
  '-vf',`scale=160:90,blackdetect=d=${MEASURE.blackSec}:pic_th=${MEASURE.picTh}:pix_th=${MEASURE.pixTh}`,'-af',`silencedetect=n=${MEASURE.silenceDb}dB:d=${MEASURE.silenceSec},ebur128=framelog=quiet`,'-f','null','-'];}
// ffmpeg 打出来的那几行 → {black:[[起,止]], silence:[[起,止]], loudness}（成片里的秒）。静音到结尾没收尾的，止 = 成片长度
function parseMeasure(lines,duration){const black=[],state=lines.silences||{spans:[]};let lufs=null,summary=false;
  for(const l of lines){let m=/black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)/.exec(l);if(m){black.push([+m[1],+m[2]]);continue;}
    if(!lines.silences&&silenceLine(state,l))continue;
    if(/Summary:/.test(l))summary=true;m=/^\s*I:\s*(-?[\d.]+|-inf)\s*LUFS/.exec(l);if(m&&summary)lufs=m[1]==='-inf'?-Infinity:+m[1];}
  const {open,spans,bad}=state,silence=spans.slice();
  if(open!=null&&duration>open+MEASURE.silenceSec-1e-3)silence.push([open,duration]);
  return {black,silence:bad?null:silence,loudness:lufs};}
// 时间线这一刻有没有看得见的画面、有没有声音（flat 过的时间线；和预览同一套 alphaAt、gainAt）。声音轨上有片段就算有（音量压到 0 也算，回话说「有片段但静」）；
// 画面里的原声音量是 0 不算（画面片段关了声音是常事）
function shownAt(doc,t){for(const tr of doc.tracks){if(tr.hidden||tr.kind==='audio')continue;
  for(const c of tr.clips)if(!c.hidden&&c.start<=t+EPS&&t<M.end(c)-EPS&&M.alphaAt(c,t)>0.02&&(tr.kind==='text'?!!c.text:true))return true;}return false;}
function heardAt(doc,t){for(const tr of doc.tracks){if(tr.muted||tr.kind==='text')continue;
  for(const c of tr.clips)if(!c.hidden&&!c.solid&&!c.freeze&&c.media&&c.start<=t+EPS&&t<M.end(c)-EPS&&(tr.kind==='audio'||M.gainAt(c,t)>0.001))return true;}return false;}
// 一段 [a, b)（时间线上的秒）里时间线上是空的那几截：按帧看，最多看 4000 格
function emptyParts(doc,a,b,fps,has){const step=Math.max(1/fps,(b-a)/4000),out=[];let s=null;
  for(let t=a+step/2;t<b;t+=step){const empty=!has(doc,t);if(empty&&s==null)s=t-step/2;if(!empty&&s!=null){out.push([s,t-step/2]);s=null;}}
  if(s!=null)out.push([s,b]);return out.map(([x,y])=>[Math.round(x*1000)/1000,Math.round(y*1000)/1000]);}
// 量到的数对上时间线：每段黑屏、静音标出时间线上是空的（empty 是空的那几截）、还是有内容只是画面黑、声音静（timeline: empty、content、mixed）。
// offset 是成片第 0 秒在时间线上的位置（只导一段时是开头）。problems 是要成员处理或确认的
function judge(raw,doc,offset,fps){const r3=v=>Math.round(v*1000)/1000;const one=(seg,has)=>{const a=seg[0]+offset,b=seg[1]+offset,e=emptyParts(doc,a,b,fps,has);
    const n=e.reduce((s,[x,y])=>s+y-x,0);return {from:r3(a),to:r3(b),timeline:n<=1e-3?'content':n>=b-a-2/fps?'empty':'mixed',empty:e};};
  const black=raw.black&&raw.black.map(s=>one(s,shownAt)),silence=raw.silence&&raw.silence.map(s=>one(s,heardAt));const L=raw.loudness;
  const loud={i:L==null?null:Number.isFinite(L)?r3(L):null,silent:L===-Infinity,ok:Number.isFinite(L)&&L>=MEASURE.loud[0]&&L<=MEASURE.loud[1],range:MEASURE.loud};
  const problems=[...(black||[]).map(x=>({kind:'black',...x})),...(silence||[]).map(x=>({kind:'silence',...x}))];if(!loud.ok)problems.push({kind:'loudness',i:loud.i});
  return {black,silence,loudness:loud,problems};}
// 时间线上自己要的黑：最上面看得见的是确实盖满整幅的深色纯色层（黑底卡；闪黑展开以后也是垫一块纯色），或者画面正在渐隐渐显、几乎看不见。
// 只盖一块、挪开、转过、裁过、带蒙版、带混合模式的纯色层，还有浅色的，都不算，照样请人看一眼。小的画面（角标、小人）跳过不看；画面盖在纯色上面时，黑的是画面自己
function wholeDark(c,t,W,H){const v=[1,3,5].map(i=>parseInt(c.solid.slice(i,i+2),16));if(!(0.2126*v[0]+0.7152*v[1]+0.0722*v[2]<=255*COVERED.pixTh))return false;return fills(c,t,W,H);}
function fills(c,t,W,H){if(c.mask||c.crop||c.blend||c.effects)return false;const o=M.layout(c,W,H,W,H,t);
  return o.rotation%180===0&&o.cx-o.w/2<=0.5&&o.cx+o.w/2>=W-0.5&&o.cy-o.h/2<=0.5&&o.cy+o.h/2>=H-0.5;}
function askedBlack(doc,t){const {width:W,height:H}=doc.canvas,ramp=(c,a)=>[t-0.5,t+0.5].some(x=>Math.abs(M.alphaAt(c,Math.min(M.end(c),Math.max(c.start,x)))-a)>0.02);let fading=false;
  for(let i=doc.tracks.length-1;i>=0;i--)for(const c of doc.tracks[i].clips){if(c.start>t+EPS||t>=M.end(c)-EPS)continue;const a=M.alphaAt(c,t);
    if(c.solid){if(wholeDark(c,t,W,H)&&(a>=0.98||a>0.5&&ramp(c,a)))return true;}
    else if(M.valueAt(c,'scale',t)<0.5)continue;else if(a>=0.15)return false;else if(ramp(c,a))fading=true;}return fading;}
// segs 里去掉 cut，剩下不到 0.25 秒的不要（两边都按先后排好、各自不重叠）
function without(segs,cut){const out=[];let i=0;for(let [a,b] of segs){while(i<cut.length&&cut[i][1]<=a)i++;
  for(let k=i;k<cut.length&&cut[k][0]<b;k++){out.push([a,cut[k][0]]);a=Math.max(a,cut[k][1]);}out.push([a,b]);}return out.filter(([a,b])=>b-a>=MEASURE.blackSec-1e-6);}
// 大部分是黑的那几段（成片里的秒）→ 时间线上的 [{from,to}]：已经报了整幅黑的、时间线上自己要的去掉，剩下的请人看一眼。
// 没量成、算的时候出错都回 null。black 是 judge 或 inspect 给的整幅黑，只读
function mostlyBlack(segs,black,doc,offset,fps){try{if(!Array.isArray(segs))return null;const r3=v=>Math.round(v*1000)/1000;
  const tracks=doc.tracks.filter(t=>!t.hidden&&t.kind==='video').map(t=>t.clips.filter(c=>!c.hidden&&!c.adjust));
  return without(segs.map(([a,b])=>[a+offset,b+offset]),(black||[]).map(x=>[x.from,x.to])).flatMap(([a,b])=>{
    const near={canvas:doc.canvas,tracks:tracks.map(cs=>({clips:cs.filter(c=>c.start<=b+EPS&&M.end(c)>=a-EPS)}))};
    return emptyParts(near,a,b,fps,askedBlack).filter(([x,y])=>y-x>=MEASURE.blackSec-1e-6);}).map(([a,b])=>({from:r3(a),to:r3(b)}));}catch{return null;}}
// 素材带不带透明（带的可能什么也没画，露出底下的颜色）；认不出的当不带
const seeThrough=m=>!!m&&(!!m.alpha||/^(yuva|gbrap|gbraf|rgba|bgra|argb|abgr|ya\d|pal8)/.test(m.pix||''));
const rgbOf=s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16));
// 量到的颜色 [y,u,v] 是不是时间线算出来的那个（成片都是 bt709、窄范围）
function sameTint(got,[r,g,b]){const y=0.2126*r+0.7152*g+0.0722*b,want=[16+219*y/255,128+224*(b-y)/1.8556/255,128+224*(r-y)/1.5748/255];return !!got&&want.every((v,i)=>Math.abs(v-got[i])<=PLAIN.own);}
// 整幅一个颜色、时间线这一刻用不着说：
// 一、最上面盖满整幅的就是自己放的纯色层。二、从画布底色起，把自己放的纯色层照不透明度一层层叠上去（淡入淡出也算得出），量到的正是这个颜色。盖着不透明的画面就算不出，照样说；
// 盖着的是透明素材，当它什么也没画，它要是坏成一片绿，颜色对不上，也照样说。只剩画布底色时，要有字幕才算是自己要的，什么都没有可能是漏了一段。
// 三、画面上还有别的东西（没到 bare），这一刻又没有字幕、角标压在画面上，那是素材自己的样子
function plainFine(doc,t,bare,got,frame,clear){const {width:W,height:H}=doc.canvas;let over=0,words=false,top=false,own=false,under=doc.canvas.fill?null:rgbOf(doc.canvas.background||'#000000');
  for(const tr of doc.tracks)for(const c of tr.clips){if(c.start>t+EPS||t>=M.end(c)-EPS)continue;const a=M.alphaAt(c,t);if(a<=0.02)continue;
    if(tr.kind==='text'){if(c.text)words=true;continue;}over++;
    if(!c.solid){if(a<0.15||M.valueAt(c,'scale',t)<0.5)continue;top=false;if(!clear(c.media)){under=null;own=false;}}
    else if(fills(c,t,W,H)){const v=rgbOf(c.solid),k=M.alphaAt(c,Math.max(c.start,frame));if(a>=0.98){top=own=true;under=v;}else if(under){own=true;under=under.map((x,i)=>x+(v[i]-x)*k);}}}
  return top||!!under&&(own||words)&&sameTint(got,under)||!bare&&over<2&&!words;}
// 整幅一个颜色半秒以上的那几段 → 时间线上的 [{from,to}]，只请人看一眼。没量成回 null
function oneColour(plain,doc,offset,fps,clear=()=>false){try{if(!plain)return null;const r3=v=>Math.round(v*1000)/1000,long=([a,b])=>b-a>=PLAIN.sec-1e-6,[all,bare]=[plain.all,plain.bare].map(s=>s.map(([a,b])=>[a+offset,b+offset]));
  const tracks=doc.tracks.filter(t=>!t.hidden&&t.kind!=='audio').map(t=>({kind:t.kind,clips:t.clips.filter(c=>!c.hidden&&!c.adjust)}));
  return all.filter(long).flatMap(([a,b])=>{
    const near={canvas:doc.canvas,tracks:tracks.map(t=>({kind:t.kind,clips:t.clips.filter(c=>c.start<=b+EPS&&M.end(c)>=a-EPS)}))};
    return emptyParts(near,a,b,fps,(d,t)=>{const i=Math.floor((t-offset)*fps+1e-6);return plainFine(d,t,bare.some(([x,y])=>x<=t&&t<y),plain.tint[i],offset+i/fps,clear);}).filter(long);}).map(([a,b])=>({from:r3(a),to:r3(b)}));}catch{return null;}}
// 退出码是 0 还不够：ffmpeg 收尾那行写着画面走到了最后一帧、声音走到了结尾，才算真量过
function ranThrough(lines,frames,duration){let n=null,t=null;for(const l of lines){let m=/\bframe=\s*(\d+)/.exec(l);if(m)n=+m[1];m=/\btime=(\d+):(\d+):(\d+(?:\.\d+)?)/.exec(l);if(m)t=m[1]*3600+m[2]*60+ +m[3];}
  return {picture:n===frames,sound:t!=null&&t>=duration-0.5};}
async function inspect(abs,doc,offset,duration,fps,sound){const t0=Date.now();let lines;
  const r=await readTwice(measureArgs(abs,sound),()=>{const mine=lines=[];return l=>mine.push(l);},Infinity,LIMIT.inspectMs);if(r.error)throw r.error;
  if(r.late)return {error:'量得太久，没等它量完',seconds:Math.round((Date.now()-t0)/100)/10};
  if(r.code!==0)return {error:'量的时候 ffmpeg 出错了：'+(lines.slice(-3).join(' ')||r.last||'').slice(0,300),seconds:Math.round((Date.now()-t0)/100)/10};
  const raw=parseMeasure(lines,duration),ran=ranThrough(lines,Math.round(duration*fps),duration);
  if(!sound&&!ran.picture)raw.black=null;if(!ran.sound||raw.loudness==null)raw.silence=raw.loudness=null;
  return {...judge(raw,doc,offset||0,fps),seconds:Math.round((Date.now()-t0)/100)/10,how:MEASURE};}

// 显卡用不上时说的那一句（导出框和设置里共用，按 reason 取）
const ENC_WORDS={
  driver:'显卡驱动版本太旧，更新驱动后点「检测显卡」再试。',
  inuse:'显卡正被别的软件占用。关掉录屏、游戏或其他剪辑软件后，点「检测显卡」再试。',
  nodevice:'没检测到可用显卡，可能开了省电模式。插电并换到高性能模式后，点「检测显卡」再试。',
  ffmpeg:'当前导出工具不支持显卡。点「检测显卡」会离线安装约 60 MB 自带工具再试。',
  installing:'正在安装自带工具，装好后会自动再试，不用操作。',
  other:'没查出显卡用不了的原因，可以点「检测显卡」再试一次。'};
function probeReply(p){const busy=!p.encoders.length&&!!(p.busy&&p.busy.length);
  return {ffmpeg:!!p.ffmpeg,loud:!!p.loud,mp3:!!p.mp3,encoders:p.encoders.slice(),encoder:p.encoders[0]||null,cpuOnly:!!p.ffmpeg&&!p.encoders.length&&!busy,busy,cpu:!!p.cpu,
    own:!!p.own,reason:reason(),say:ENC_WORDS[reason()]||'',...(p.ffmpeg&&!media.ffprobe()?{ffprobe:false,noProbe:NO_FFPROBE}:{ffprobe:!!p.ffmpeg})};}
function handle(op,o,ctx){o=o&&typeof o==='object'?o:{};ctx=ctx||{};
  // cpuOnly：都试过、都用不了，只剩处理器编码（导出框据此先说一句这次会用处理器、会慢，照常能导；cpu 是 false 时连处理器编码也没有，才拦视频导出）；busy：有的等了很久没结果（机器忙），这时不算 cpuOnly
  // reason：显卡用不上的原因（导出框照它说一句、给「再试一次」）；export-retry 是那个按钮：清掉试过的重新试，要装软件自带的 ffmpeg 时先装
  if(op==='export-probe'||op==='export-retry')return (op==='export-retry'?retryNow():probe()).then(probeReply);
  if(op==='export-start')return start(o,ctx);
  if(op==='export-stop')return ctx.editor&&cur&&cur.folder!==ctx.folder?{stopped:false}:stop(String(o.id||''));
  if(op==='export-frame')return grab(ctx.folder,o);
  return Promise.reject(Error('不认识的导出操作。'));}

// 项目里一份素材的大小、长度、有没有声音、是不是 HDR（隐藏窗口出片时给 flatten 算长度用）；不在项目里、读不出来回 null
async function mediaInfo(folder,rel){const hit=inside.parts(rel)&&media.kindOf(rel)?inside.stat(folder,rel):null;return hit&&hit.st.isFile()?probeMedia(hit):null;}

module.exports={fillLayers,broke,following,readIn,readAt,aimed,seenAt,soundIn,slackOf,steadyOf,cliFor,baseProbe,_hevcArgsForTest:()=>({qsv:hevcArgs(encoderArgs('h264_qsv','standard',{num:30,den:1},8e6),'h264_qsv'),nvenc:hevcArgs(encoderArgs('h264_nvenc','standard',{num:30,den:1},8e6),'h264_nvenc')}),hevcArgs,NO_FFPROBE,diagnosisProbe,ENC_WORDS,whyFailed,diagnosis,readLog,reason,retry,retryNow,setInstaller,probeReply,wanted,videoGraph,ownRate,BITRATE,maskOf,maskExpr,maskFilter,blackFrom,_draftDirOf:draftDirOf,inspect,judge,parseMeasure,measureArgs,MEASURE,_sweep:sweep,_reset,probe,pick,forget,encoderBroke,TRY_MS,KEEP_MS,BUSY,curveExpr,partExpr,fadeInExpr,fadeOutExpr,rateFor,mediaInfo,gainFilter,gainFor,spots,hold,nextGain,solid,setLoudness,hdrChain,LOUD,handle,stopAll,current,ffprobe,chooseEncoder,plan,rational,outSize,cleanName,uniqueName,trackSlots,placeStatic,shapeAt,slowPush,srcRect,adjustFilters,interpExpr,chunks,usedMedia,encoderArgs,pngSize,CANDIDATES,LIMIT,SR,readMarks,coverArgs,coverRecord,covered,mostlyBlack,oneColour,seeThrough,stopReads,stampOf,sameFilm,copyFilm,dropCopies,sweepCopies,_copiesDir:copiesDir,_forAv1:forAv1};
