// 导剪映草稿、Final Cut 和达芬奇的交换文件、PR 工程之前，把用户在后期页选过「用这一版」的那几段换成处理好的画面。
// 换哪几段和预览、导出是同一处算的（model.js 的 useMended、useReversed），换不换得上、拦下来说什么也是出片前那一道（post-guard.cjs）。
// 三个插件（draftout、nleout、deliver）各有一份一样的 mended.py，起软件自己的程序带 --creator-cut-mended 来问，照回来的时间线写文件；没选过「用」的项目不来问。
// 导出来的文件夹会发给别人，所以没处理过的原片也不能跟着进去：
//   处理过的那份素材，别处还用着没处理的几秒的，只截用到的那几秒，截出来的里面没有处理过的那几秒；声音轨上用着它的，只留声音。
//   整段去了水印、中间一截又接着打了码的，去水印的成片里那一截还没打码，也只截用到的那几秒。
//   定格：换成一张图。倒放：换成倒好的副本，也只截用到的。PR 工程和交换文件都在片段上写速度，素材保留原速。
//   做好的小片放在 时间线/处理过的素材/导工程用/。哪一样做不成就整个不导，不拿原片顶。
// 请求和结果都是 JSON 文件，请求的路径在环境变量 CREATOR_CUT_MENDED 里：{folder, doc, ep 哪一集, to: jianying|nle|pr|board, why 成员写的原因, window 用户自己在窗口里点的, result}。
// 结果：{ok, changed, doc, swapped 换了几段, raw 用户自己选了用原片的, kept 照成员写的原因用原片的, bare 处理过的那几份素材：指纹、多大、在哪、哪几秒, good 成员写的像不像一句原因, seams 处理好的画面真从哪份素材的第几秒换到第几秒，帧时刻只记到毫秒的片源再带上取帧早了多少秒} 或 {held, why} 或 {cut 小片做不成的原因} 或 {error}。
// to 是 board 的只回 look：分镜表每一行的小图用哪张图。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('../inside.cjs');const M=require('./model.js');const post=require('./post.cjs');const G=require('./post-guard.cjs');const media=require('./media.cjs');
const exporter=()=>require('./export.cjs'),reverse=()=>require('./reverse.cjs');
const DIR='时间线/处理过的素材/导工程用',r6=x=>Math.round(x*1e6)/1e6;

// 出片前那一道照样过。藏起来、静音的也看：工程里都带着，那边一点就露出来（分镜表不画藏起来的，seen）。倒放的不用真有副本，只借它算是素材的哪几秒
function shown(doc,posts,seen){const d=M.clone(doc),lend=(rel,of)=>{const m=d.media[rel]||(d.media[rel]={});m.reversed=[...(of?m.reversed||[]:[]),{from:0,len:1e6,lent:true,file:'倒/'+(of||'')+'/'+rel,...(of?{of}:{})}];};
  for(const t of d.tracks){if(!seen)t.hidden=t.muted=false;for(const c of t.clips){if(!seen)delete c.hidden;if(c.reverse&&c.media&&!(d.media[c.media]&&d.media[c.media].lent)){lend(c.media);d.media[c.media].lent=true;}}}
  for(const p of posts)if(p.usable&&p.version)lend(p.output,p.version);
  return M.flatten(d,{posts,trimReverse:!seen,mediaDur:rel=>d.media[rel]&&d.media[rel].duration||0});}

// 用户自己选了用原片的那几段：回话里要写明。ids 是他选的哪几件（kept 里也有）：名字会一样，别的件不能跟着算他选过
function chosen(flat,doc,posts,selected,kept){const out=[],whole=new Set(doc.post_off||[]);
  for(const c of G.parts(flat,{}))for(const p of posts){if(p.kind!=='replace'||p.media!==c.media||!c.off.includes(p.id)&&!whole.has(p.id)||p.state!=='用')continue;
    const at=p.from==null?[c.start,c.end]:G.bare(c,{from:p.from,duration:p.duration,frame:p.frame_dur});if(!at)continue;
    // 这一次按成员的原因放行的，不再把同一处说成用户自己选的。
    const {from,to}=G.shownAs({from:at[0],to:at[1]});
    if(kept.some(x=>x.media===c.media&&x.ids.includes(p.id)&&x.from<=from&&x.to>=to&&(!x.clip||x.clip===c.id)))continue;
    out.push({from,to,file:c.media.split('/').pop(),ids:[p.id],...(selected?{clip:c.id}:{})});}
  const once=new Map();for(const x of out){const k=[x.from,x.to,x.file,x.clip].join('|'),y=once.get(k);if(!y)once.set(k,x);else if(!y.ids.includes(x.ids[0]))y.ids.push(x.ids[0]);}return [...once.values()].sort((a,b)=>a.from-b.from);}

// 小片做不成：原因说给成员听，不带本机路径
const cut=why=>Object.assign(Error(why),{code:'CUT'});
const run=args=>media.run(['-hide_banner','-nostdin','-loglevel','error','-y',...args]).promise;
// 软件现在是哪一版（取不到回空的）
const edition=()=>{try{return String(JSON.parse(fs.readFileSync(path.join(__dirname,'..','package.json'),'utf8')).version||'');}catch{return '';}};
// 做一份小文件：同一份素材、同一段、这一版软件做过就直接用。别的版本做的不用：截头尾的办法改过，旧的那份可能多带着一格没处理过的画面。旧的留着，已经导出去的工程可能还指着它
async function made(folder,rel,what,ext,args,check){const hit=inside.stat(folder,rel);if(!hit)throw Error('素材不见了：'+rel);
  const key=crypto.createHash('sha1').update([hit.rel,hit.st.size,hit.st.mtimeMs,what,edition()].join('|')).digest('hex').slice(0,10);
  const base=/^后期\//.test(rel)?rel.split('/')[1]:path.posix.basename(rel).replace(/\.[^.]+$/,''),to=DIR+'/'+base.replace(/^\.+|[<>:"/\\|?*\u0000-\u001f]/g,'_').slice(0,40)+'_'+key+ext;
  if(inside.stat(folder,to))return to;
  const out=inside.target(folder,to);fs.mkdirSync(path.dirname(out),{recursive:true});const tmp=inside.target(folder,DIR+'/_在做_'+crypto.randomBytes(4).toString('hex')+ext);
  try{const r=await run([...args(hit.abs),tmp]);if(r.code!==0||!fs.existsSync(tmp)||!fs.statSync(tmp).size)throw Object.assign(cut(String(r.last||'').replace(/[A-Za-z]:[\\/]\S*|\\\\\S*/g,'').trim().slice(0,160)||'ffmpeg 没有做完'),{ff:String(r.last||''),exitCode:r.code});if(check)await check(tmp);fs.renameSync(tmp,out);}finally{try{fs.rmSync(tmp,{force:true});}catch{}}
  return to;}
// 这一刻放着的是哪一帧：不晚于它的最后一帧（和出片一样，差 2 毫秒以内算到了），只在 [lo, hi) 里挑，lo 以后才有第一帧的取第一帧。
// 照文件里每一帧真的时刻找，不拿平均帧率算：手机拍的帧率是变的。回 {at 它的时刻, half 离旁边那一帧的一半}，找不着给 null
async function frameAt(folder,rel,t,lo=-Infinity,hi=Infinity){const hit=inside.stat(folder,rel);if(!hit)throw Error('素材不见了：'+rel);
  const {zero,read}=await packets(hit.abs);
  for(const back of [1,10,1e6]){   // 从前面最近的关键帧读起；隔很久才有一帧的，再往前找
    const list=(await read(Math.max(0,t-back),t)).filter(x=>!/D/.test(x.flags||'')).map(x=>Number(x.pts_time)-zero).filter(Number.isFinite).sort((a,b)=>a-b),ok=list.filter(x=>x>lo-.002&&x<hi-.002),f=ok.filter(x=>x<=t+.002).pop()??ok[0];
    if(f===undefined||f>t+.002&&back<1e6&&t-back>0)continue;
    const gap=Math.min(...list.filter(x=>Math.abs(x-f)>1e-6).map(x=>Math.abs(x-f)));return {at:f,half:Math.min(.004,gap/2)};}
  return null;}
// 读第 a 到 b 秒这一段的包（从文件开头数）。包照解码的次序排，不照时刻排：读到第一个晚过止点的就停，画面停住前的几帧、一秒没几帧的会漏。
// 解码时间到了 b 才算读全，不到就往后多读；照写着的片长已经读过片尾的，一直读到底就完。止点一定写上：空着的话，ffprobe 有的时候随便在哪里就停了，也不报错。每一遍读到的都留着
async function packets(abs){const ask=async args=>{const r=await media.run(['-v','error',...args,'-of','json',abs],{exe:media.ffprobe()}).promise;try{return JSON.parse(r.out.toString('utf8'));}catch{return {};}};
  const film=(await ask(['-show_entries','format=start_time,duration'])).format||{},zero=Number(film.start_time)||0,end=Number(film.duration)||Infinity;
  return {zero,read:async(a,b)=>{const all=new Map();for(let more=1,whole=false;;more*=8){const got=(await ask(['-select_streams','v:0','-read_intervals',`${a+zero}%${whole?999999:b+more+zero}`,'-show_entries','packet=pts_time,dts_time,flags'])).packets||[];
    let done=-Infinity;for(const x of got){all.set(x.pts_time+'|'+x.dts_time,x);const d=Number(x.dts_time);if(Number.isFinite(d)&&d-zero>done)done=d-zero;}
    if(whole||more>4000||done>=b||got.length&&done===-Infinity)return [...all.values()];whole=end<=b+more;}}};}
// 没处理过的这一截，紧挨着它的处理过的那几秒：取帧不能越过去
const fence=(list,a,b)=>[Math.max(-Infinity,...list.map(x=>x[1]).filter(y=>y<=a+.001)),Math.min(Infinity,...list.map(x=>x[0]).filter(x=>x>=b-.001))];
// 这一刻起怎么读：和出成片同一处（export.cjs 的 readAt、soundIn）。摄像机拍的 ts、mts 直接 -ss 会跳到下一个完整帧，落到处理过的那几秒里
async function reader(folder,rel){const m=await about(folder,rel);if(!m.abs)throw cut('读不了这份片源（'+rel.split('/').pop()+'）');const X=exporter(),lost=async k=>!!(m.early&&!m.early[k]&&((await X.baseProbe()).cli||{}).lost);
  return {m,see:async(s0,len)=>X.readAt(m,s0,len,await lost('v')),hear:async(s0,len)=>X.soundIn(m,s0,len,await lost('a'))};}
// 取这一刻的那一张：时刻对得上的才要，对不上就当没做成，不拿旁边那张顶
async function still(folder,c,near,wide){const name=c.media.split('/').pop(),hit=await frameAt(folder,c.media,c.in,...(c.lim||fence(near||[],c.in,c.in+.002)));if(!hit)throw cut('这一刻读不出画面（'+name+'）');
  const s0=Math.max(0,hit.at-.5),{args,head}=await (await reader(folder,c.media)).see(s0,1.5),t=hit.at-s0;
  return made(folder,c.media,'图|'+hit.at.toFixed(4)+'|'+(wide||''),'.png',()=>[...args,'-an','-sn','-dn','-vf',`${head}select='between(t,${(t-hit.half).toFixed(6)},${(t+hit.half).toFixed(6)})'`+(wide?`,scale='min(${wide},iw)':-2`:''),'-frames:v','1','-update','1']);}
const infos=new Map();async function about(folder,rel){const hit=inside.stat(folder,rel),key=hit?[hit.abs,hit.st.size,hit.st.mtimeMs].join('|'):'';if(!hit)throw Error('素材不见了：'+rel);
  if(!infos.has(key)){if(infos.size>500)infos.clear();infos.set(key,await exporter().mediaInfo(folder,rel).catch(()=>null)||{});}const m=infos.get(key);
  if(!m.fps){const p=await media.run(['-v','error','-select_streams','v:0','-show_entries','stream=avg_frame_rate','-of','csv=p=0',hit.abs],{exe:media.ffprobe()}).promise,x=/(\d+)\/(\d+)/.exec(p.out.toString('utf8'));m.fps=x&&+x[2]?x[1]/x[2]:0;}return m;}
const near=(a,b)=>Math.abs(a-b)<1e-9;
// 只截用到的那几秒，照这个速度出（剪映、PR 和交换文件自己带速度，s 传 1）。前后各能多带 before、after 秒给转场用。
// 头尾照每一帧的时刻卡，只留 [起, 止) 里的：紧挨着的处理过的那几秒，一帧也不会进来。入点在两帧中间的，开头放的是前面那一帧，和出成片一样；它要是处理过的就不带
// 最后一帧多停一会儿，那边按整帧取整多要一帧也不黑
async function clip(folder,c,s,sound,fps,before=0,after=0,spans){const L=c.duration*c.speed+before+after,lo=c.in-before,{m,see,hear}=await reader(folder,c.media),src=m.fps||fps,q=Math.min(.003,.25/src),long=L/s;
  const what=['截',r6(lo),r6(L),s,s===1||c.keep_pitch!==false,sound?'声':near(s,1)?src:fps].join('|'),ear=m.hasAudio?await hear(lo,L):null,tempo=ear?[...ear.head,'atrim=end='+L.toFixed(6)]:[];let k=s;
  if(!near(s,1)){if(c.keep_pitch===false)tempo.push('aresample=48000','asetrate='+Math.round(48000*s),'aresample=48000');else{while(k>2){tempo.push('atempo=2');k/=2;}while(k<.5){tempo.push('atempo=0.5');k/=.5;}tempo.push('atempo='+k.toFixed(6));}}
  tempo.push('apad=pad_dur=0.2');const end=['-t',(long+(sound?.1:2/fps)).toFixed(6)];
  if(sound)return made(folder,c.media,what,'.m4a',()=>[...ear.args,'-map','0:a:0','-vn','-af',tempo.join(','),...end,'-c:a','aac','-b:a','192k']);
  // 接缝前剩下的不足一帧时，照入点去找会直接跳到没遮的那一帧。像定格一样取入点正在放的安全帧。
  // 只把读画面的位置往前挪。声音仍从 lo 起取 L 秒，时间线上的起止也不动。
  const [floor,ceiling]=fence(spans||[],lo,lo+L),short=L<1/src&&ceiling<=lo+L+.001;
  const hit=short?await frameAt(folder,c.media,lo,floor,Math.min(ceiling,lo+L)):null;
  // fence 只管两侧。没换上的上一件可能盖住入点，不能把它的末帧复制出来。
  if(short&&(!hit||spans.some(([a,b])=>hit.at>=a-1e-6&&hit.at<b)))throw cut('处理过的那几秒前面还剩不到一帧没处理的画面，找不到紧挨着、不用处理的原画面来填。请把处理范围往前多盖一点，或者把这一段开头往后挪一点。');
  const encs=await reverse().probe(),gone=[];let enc=encs[0]||(reverse().cpu()?'libx264':'');if(!enc)throw cut(reverse().NOENC);
  const ss=Math.max(0,hit?hit.at-.5:lo-q),eye=await see(ss,L+1);
  const a=hit?hit.at-ss-hit.half:Math.max(-1e6,floor-ss-q),b=hit?hit.at-ss+hit.half:lo+L-q-ss;
  const pts=hit?`trim=end_frame=1,setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration=${(long+2/fps+2/src).toFixed(6)}`:`setpts=PTS/${s}`;
  for(;;)try{return await made(folder,c.media,hit?what+'|帧'+r6(hit.at):what,'.mp4',()=>[...eye.args,...(ear?ear.args:[]),'-map','0:v:0',...(ear?['-map','1:a:0','-af',tempo.join(','),'-c:a','aac','-b:a','192k']:['-an']),
    '-vf',`${eye.head}select='gte(t,${a.toFixed(6)})*lt(t,${b.toFixed(6)})',${pts},fps=${near(s,1)?src:fps}:start_time=0,tpad=stop_mode=clone:stop_duration=0.2,format=yuv420p`,'-c:v',enc,...reverse().quality(enc),'-g','15','-bf','0',...end,'-movflags','+faststart'],shown1);}
  catch(e){if(!exporter().broke(enc,e))throw e;gone.push(enc);enc=await exporter().following(gone);if(!enc)throw e;}}   // 编到一半编码器自己断了：换下一种，这一小片从头做
// 真有画面才算做成：很难定位的片源会截出一条只有声音的
async function shown1(f){const r=await media.run(['-v','error','-select_streams','v:0','-read_intervals','%+#1','-show_entries','packet=size','-of','csv=p=0',f],{exe:media.ffprobe()}).promise;if(!/\d/.test(r.out.toString('utf8')))throw cut('截出来的一段里没有画面，这份片源不好定位，转一遍再试');}

// 处理好的画面真从哪份素材的第几秒换到第几秒。帧时刻只记到毫秒的片源，后面再带一个数：预览和导出都早这么多秒就算到了下一帧，核接缝时要让出来
async function seamsAt(folder,posts){const out=[];
  for(const p of posts)if(p.usable&&p.kind==='replace'&&p.from!=null){const h=post.fileAt(folder,p.media),P=h&&await post.probe(h);out.push([p.media,r6(p.from),r6(p.from+p.duration),...(P&&P.slack>0?[r6(P.slack)]:[])]);}
  return out;}
async function mend(req){
  const folder=String(req.folder||''),raw=req.doc,to=req.to,n=M.normalize(M.clone(raw)).doc,scan=await post.scan(folder),posts=scan.pieces,fps=n.canvas.fps||30;
  const mine=t=>t.kind!=='text',files=n.tracks.filter(mine).flatMap(t=>t.clips.map(c=>c.media));
  const flat=shown(n,posts,to==='board'),sources=[],selected=to==='jianying'?new Map():null;let kept=[];
  if(to!=='board')try{await require('./clock.cjs').check(folder,flat);}catch(e){return {held:true,why:e.message};}   // 时刻往回跳过的 ts、mpg，和出片一样不放行
  try{kept=await G.check(folder,flat,{src:true,sources,scan,media:files,selected,proof:!!selected,...(req.window?{window:true}:{member:{ep:req.ep,why:req.why}})});}catch(e){if(e&&e.code==='HELD')return {held:true,why:e.message};throw e;}
  const picked=chosen(flat,n,posts,selected,kept),told={good:G.sentence(String(req.why||'')),raw:picked,kept:kept.map(({media:_,src:__,...x})=>x),loose:[],seams:await seamsAt(folder,posts)};
  if(selected)for(const row of picked)row.films=Object.fromEntries(row.ids.map(id=>[id,selected.get(id)||[]]));
  told.loose=await require('./post-loose.cjs').tell(folder,flat,{said:picked},!req.window);   // 遮过的几秒没带着、又没点过「用」的：只说一声。用户自己选了用原片的，上面 raw 已经说了是哪几秒
  // 检查已经按文件换好了秒数。截片和清点上次导出的文件都用它给的原表。
  const byFile=new Map();
  for(const row of sources){
    if(!byFile.has(row.src))byFile.set(row.src,[]);
    byFile.get(row.src).push(row);}
  const bare=[...byFile.values()].flat(),spans=new Map();
  // shown：用户点过头的那几秒自己，要截成小片，可不是不许碰的边。拿它当边，慢放切成两截的后一截取不到开头正放着的那一张
  for(const [src,rows] of byFile)spans.set(src,rows.filter(x=>!x.shown).map(x=>[x.from,x.from+x.duration]));
  // 画面停得久的（录屏好几秒才有下一帧），码停在最后一帧，那几秒原来的声音单放一条轨带上。不到 0.1 秒的不带：那边按整帧排，放不下
  const tails=[],d=M.useMended(M.clone(n),posts,tails),extra=M.tailTracks(tails.filter(x=>x.clip.duration>.1));if(to!=='board')d.tracks.push(...extra);
  const watch=c=>!!c.media&&!c.solid&&(c.post||spans.has(c.media));
  if(to==='board')return await board(folder,n,d,spans,told);
  // 倒放的：处理过的几段缺哪份补倒哪份，再换成副本。没处理过的不用原来倒好的那份，它头上可能带着处理过的那一帧：先截出这一截，再拿截好的去倒
  const turned=w=>reverse().make(folder,{media:w.media,from:w.from,len:w.len}).catch(e=>{throw cut(String(e&&e.message||e).slice(0,200));});
  const back={...d,tracks:d.tracks.filter(mine).map(t=>({...t,clips:t.clips.filter(c=>c.reverse&&c.post&&!spans.has(c.media)).map(c=>({...c,hidden:false}))}))};
  for(const w of M.reverseNeeds(back)){const r=await turned(w),m=d.media[w.media]||(d.media[w.media]={kind:'video',width:0,height:0,duration:0,has_audio:true});M.keepReversed(m,r,w);}
  let swapped=0;
  for(const t of d.tracks){if(!mine(t))continue;const next=[];
    for(let i=0;i<t.clips.length;i++){const c=t.clips[i];if(!watch(c)){next.push(c);continue;}
      const was=c.media,loRaw=c.in,film=!!c.post,sound=t.kind==='audio',cuts=spans.get(was);if(film)swapped++;let own=!film||!!cuts;
      try{
      if(sound&&!(await about(folder,was)).hasAudio)continue;   // 没有声音的片子放在声音轨上：本来就不出声，不带
      if(c.freeze&&!sound){c.media=await still(folder,c,spans.get(was));c.in=0;own=false;}
      else{if(c.reverse&&own){const L=c.duration*c.speed;c.media=(await turned({media:await clip(folder,{...c,duration:L,speed:1},1,false,fps,0,0,spans.get(was)),from:0,len:L})).file;c.in=0;delete c.reverse;own=false;}
        if(c.reverse){M.useReversed({media:d.media,tracks:[{kind:t.kind,clips:[c]}]});if(c.pending_reverse)throw cut('倒放的副本没做成（'+was.split('/').pop()+'）');own=true;}
        // 用原因放行的原片仍按旧版先做变速再打包，不能把加速跳过的原画面也交出去。
        if(to==='pr'&&!near(c.speed,1)&&kept.some(x=>x.media===was&&x.src[0]<loRaw+c.duration*c.speed&&x.src[1]>loRaw)){
          c.media=await clip(folder,c,c.speed,sound,fps,0,0,c.media===was?cuts:[]);c.in=0;c.speed=1;delete c.keep_pitch;own=false;}
        if(own){let a=0,b=0;const lo=c.in,hi=c.in+c.duration*c.speed;
          if(to==='jianying'&&!sound&&c.media===was){const prev=t.clips[i-1],info=await about(folder,was);a=prev&&prev.transition&&Math.abs(prev.start+prev.duration-c.start)<2e-3?prev.transition.duration*c.speed:0;b=c.transition?c.transition.duration*c.speed:0;   // 剪映的转场要往外多取一点
            for(const [x,y] of cuts||[]){if(y<=lo+1e-3)a=Math.min(a,Math.max(0,lo-y));else if(x<lo)a=0;if(x>=hi-1e-3)b=Math.min(b,Math.max(0,x-hi));else if(y>hi)b=0;}a=Math.min(a,lo);b=Math.min(b,Math.max(0,(info.duration||hi)-hi));}
          c.media=await clip(folder,c,1,sound,fps,a,b,c.media===was?cuts:[]);c.in=r6(a);}}
      }catch(e){throw cut('「'+was.split('/').pop()+'」在时间线第 '+r6(c.start)+' 秒到第 '+r6(c.start+c.duration)+' 秒的画面没能单独截出来。'+(e&&e.code==='CUT'?e.message:'请检查这份素材能不能打开。'));}
      c.redone=true;next.push(c);}
    t.clips=next;}
  if(d.tracks.some(t=>mine(t)&&t.clips.some(c=>c.media&&spans.has(c.media))))throw Error('还留着没处理过的整条素材');
  // 动过的片段只改动到的那几项，别的照原来文件里那样不动
  const same=c=>!c.post&&!c.redone&&!/~[abp]$/.test(String(c.id)),clean=c=>{const o=M.clone(c);for(const k of ['post','post_of','redone','raw_span','hidden'])if(k!=='hidden'||!o[k])delete o[k];return o;};
  const plain=new Map(n.tracks.flatMap(t=>t.clips.map(c=>[String(c.id),c]))),eq=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const over=(c,x)=>{const o=M.clone(c),was=plain.get(String(c.id))||{},now=clean(x);for(const k of new Set([...Object.keys(was),...Object.keys(now)]))if(!eq(was[k],now[k])){if(k in now)o[k]=now[k];else delete o[k];}return o;};
  const all=d.tracks.filter(mine).flatMap(t=>t.clips);if(all.every(same)&&all.length===n.tracks.filter(mine).reduce((k,t)=>k+t.clips.length,0))return {ok:true,changed:false,swapped:0,...told,bare};
  const count=new Map();for(const t of raw.tracks||[])for(const c of t&&t.clips||[])if(c)count.set(c.id,(count.get(c.id)||0)+1);
  const by=new Map();for(const t of d.tracks)if(!extra.includes(t))for(const c of t.clips){const id=String(c.id).replace(/~[abp].*$/,'');(by.get(id)||by.set(id,[]).get(id)).push(c);}
  const out=M.clone(raw);let whole=false;for(const t of n.tracks)if(mine(t))for(const c of t.clips)if(!by.has(String(c.id)))by.set(String(c.id),[]);
  for(const [id,list] of by)if((!list.length||!list.every(same))&&count.get(id)!==1)whole=true;   // 编号重了、没写编号的对不上号：整份用整理过的
  if(whole)out.tracks=d.tracks.map(t=>({...t,clips:t.clips.map(clean)}));
  else for(const t of out.tracks)if(t&&Array.isArray(t.clips))t.clips=t.clips.flatMap(c=>{const list=c&&by.get(String(c.id));if(!list)return [c];
    return list.length&&list.every(same)?[c]:list.map(x=>over(c,x));});
  if(!whole)out.tracks.push(...extra.filter(t=>t.clips.length).map(t=>({...t,clips:t.clips.map(clean)})));
  if(!out.media||typeof out.media!=='object'||Array.isArray(out.media))out.media={};
  for(const t of out.tracks)for(const c of t&&t.clips||[]){const rel=c&&c.media;if(typeof rel!=='string'||!rel||out.media[rel]&&out.media[rel].duration>0||!all.some(x=>x.media===rel&&!same(x)))continue;
    const m=await exporter().mediaInfo(folder,rel).catch(()=>null),kind=media.kindOf(rel);out.media[rel]={kind,width:Math.round(m&&(m.dw||m.width)||0),height:Math.round(m&&(m.dh||m.height)||0),duration:kind==='image'?0:m&&m.duration||0,has_audio:!!(m&&m.hasAudio)};}
  return {ok:true,changed:true,doc:out,swapped,...told,bare};
}
// 分镜表：一段一行不变，只告诉它这一行的小图用哪张图（在这里取好）。片段没有编号的也有，按开头、素材、入点认
const spot=c=>[c.start.toFixed(3),c.media,(c.in||0).toFixed(3)].join('|');
// 取哪一帧和定格一样；只在这一截自己的头尾之间取，紧挨着的另一截不会取到
async function board(folder,n,d,spans,told){const look={};let swapped=0;
  for(const [i,t] of n.tracks.entries())if(t.kind==='video')for(const c of t.clips){if(!c.media||!spans.has(c.media))continue;const mid=c.start+c.duration/2;
    const list=d.tracks[i].clips.filter(x=>String(x.id).replace(/~[abp].*$/,'')===String(c.id)&&x.start<=mid+1e-6),hit=list.sort((a,b)=>a.start-b.start).pop();if(!hit)continue;
    if(hit.post)swapped++;if(media.kindOf(hit.media)==='image'){look[spot(c)]={media:hit.media,at:0};continue;}
    const L=hit.duration*hit.speed,p=(mid-hit.start)*hit.speed,t0=hit.in+(hit.freeze?0:hit.reverse?L-p:p),b=hit.freeze?hit.in+.002:hit.in+L;
    look[spot(c)]={media:await still(folder,{media:hit.media,in:t0,lim:hit.post&&!spans.has(hit.media)?[-Infinity,hit.freeze?Infinity:b]:fence(spans.get(hit.media)||[],hit.in,b)},null,480),at:0};}
  return {ok:true,changed:false,look,swapped,...told,bare:[]};}
async function start(){let req=null,r=null;
  if(process.platform==='darwin')try{require('./headless.cjs').behind(require('electron').app);}catch{}
  try{req=JSON.parse(fs.readFileSync(process.env.CREATOR_CUT_MENDED,'utf8'));}catch{return 2;}
  try{r=await mend(req);}catch(e){r=e&&e.code==='CUT'?{cut:e.message}:{error:String(e&&e.message||e).slice(0,400)};}
  try{fs.writeFileSync(req.result+'.tmp',JSON.stringify(r));fs.renameSync(req.result+'.tmp',req.result);}catch{return 2;}
  return 0;}
// 窗口里的「导出剪辑工程」：主进程自己算，换好的那一份跟着指纹一起交给 cut_handoff.py。换不上的停在那里，由用户在窗口里选；left 给出是哪几段
async function saved(folder,file,hash){const hit=inside.stat(folder,file),raw=hit&&hit.st.size<=64<<20?await fs.promises.readFile(hit.abs):null;
  if(!raw||crypto.createHash('sha1').update(raw).digest('hex')!==hash)return null;try{return JSON.parse(raw.toString('utf8').replace(/^\uFEFF/,''));}catch{return null;}}
// 选过「用这一版」没有：真是选过、像是选过（刚搬来还没认过的，看编号和抄件）给 true；做过后期、哪儿都没写着选过的给 null，也去核一遍，核不成就当没选过
const used=folder=>Object.values(post.decisions(folder)).some(d=>d.state==='用')||!!inside.stat(folder,'后期/项目编号.txt')||require('../post-moved.cjs').strays(folder).length>0
  ||(l=>l.some(d=>inside.stat(folder,'后期/'+d.name+'/你的决定.json'))||(l.some(d=>inside.stat(folder,'后期/'+d.name+'/活.json'))?null:false))(inside.list(folder,'后期').filter(d=>d.dir));
async function forWindow(folder,file,hash){const sure=used(folder);if(sure===false)return {};const doc=await saved(folder,file,hash);if(!doc)return {};   // 读不对的，cut_handoff.py 自己会说
  let r;try{r=await mend({folder,doc,to:'nle',window:true});}catch(e){if(e&&e.code==='CUT')throw Error(NOT_CUT.replace('{原因}',e.message.replace(/[。.]+$/,'')));if(!sure)return {};throw e;}
  if(r.held)throw Error(r.why);return {swap:r};}
const NOT_CUT='后期页处理过的几段没能做成剪辑工程里能用的画面文件：{原因}。先不导，免得露出没处理过的原画面。';
async function left(folder,file,hash){const doc=await saved(folder,file,hash);if(!doc)return [];const {pieces}=await post.scan(folder);return G.unmet(folder,shown(M.normalize(doc).doc,pieces),{exporting:true});}
// 打开「导出剪辑工程」时只提醒的那几句：遮过的几秒没带着、又没点过「用」
async function loose(folder,file,hash){const doc=await saved(folder,file,hash);if(!doc)return [];const {pieces}=await post.scan(folder);return require('./post-loose.cjs').tell(folder,shown(M.normalize(doc).doc,pieces),{});}
module.exports={frameAt,packets,mend,start,forWindow,left,loose,DIR};
if(require.main===module)start().then(c=>process.exit(c));
