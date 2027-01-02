// 导出小薇工程文件（.viola）：把一集剪辑和它用到的素材装进一个文件，发给别人双击就能接着剪。格式、几块怎么接见 工程文件格式.md。
// 用户手上的时间线一个字不动，改的都是要写出去的那一份：
//   1. 藏起来的、静音的默认不带；这一集选过「用原片」的也换成处理好的，照实说。
//   2. 露着打码、去水印、消除那几秒的，有处理好的成片就换上（没点过「用这一版」的也换，记在 forced）；几件各做各的、谁也不带着谁，不猜，停下来说。
//   3. 每份素材只截用到的几秒，前后各多留 3 秒；多留的碰到「不许带」的（project-bans.cjs）就缩短，中间隔着就断开。
//   4. 装箱前查账（project-bans.cjs 的 audit），对上一处就整个不出。
// 截的时候保留每一帧原来的时刻，不重排帧率，截完逐帧和原片对；对不上的，没有「不许带」的整条带并点名，有的就停下。
// 不碰 Electron，node 能直接跑：软件自己的程序带 --creator-cut-project 起来，和 node project-pack.cjs，走的都是 start()，请求在环境变量 CREATOR_CUT_PROJECT 指的 JSON 里。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('../inside.cjs');const M=require('./model.js');const media=require('./media.cjs');const post=require('./post.cjs');const L=require('./post-loose.cjs');const G=require('./post-guard.cjs'),GS=require('./post-guard-say.js');
const O=require('./mended-out.cjs');const P=require('./project-ids.cjs');const B=require('./project-bans.cjs');const C=require('./project-clean.cjs');const R=require('./post-recheck.cjs');
const exporter=()=>require('./export.cjs'),reverse=()=>require('./reverse.cjs'),box=()=>require('./project-file.cjs'),clock=()=>require('./clock.cjs');
const load=name=>{try{return require(name);}catch(e){if(e&&e.code==='MODULE_NOT_FOUND'&&String(e.message).includes(path.basename(name)))return null;throw e;}};
const r6=x=>Math.round(x*1e6)/1e6,r9=x=>Math.round(x*1e9)/1e9,sec=x=>String(Math.round(x*10)/10),fx=x=>Number(x).toFixed(6),base=rel=>String(rel).split('/').pop(),mine=t=>t.kind!=='text';
const MARGIN=3,AWAY=.1,DOING='_在做_',LEAD=1,LEAD_TS=12;   // AWAY：多留的那几秒离「不许带」的至少这么远，用到的不受它管
// ---- 用户看得到的字 ----
const HIDES={'打码':'打过码','去水印':'去过水印','消除':'擦掉过东西','去掉':'去掉过东西'};
const SAY={
  changed:'这一集刚才又改过，小薇工程文件没有导出。请再导出一次。',missing:'找不到这一集的时间线，小薇工程文件没有导出。请先保存一下再导出。',busy:'上一个小薇工程文件还在导出，等它导完再试。',stopped:'已经停下，没有留下文件。',empty:'这一集是空的，没有可以导出的内容。',
  space:(need,free)=>`硬盘空间不够，小薇工程文件没有导出。大约需要 ${need}，还剩 ${free}，请腾出一些空间再导出一次。`,full:'硬盘满了，小薇工程文件没有导出。请腾出一些空间再导出一次。',
  read:n=>`「${n}」读不出来，小薇工程文件没有导出。请换一份素材，或者重新转一遍格式再试。`,
  cut:n=>`「${n}」里有不能带出去的几秒，小薇没能把用到的部分准确截出来，小薇工程文件没有导出。请把这份素材重新转一遍格式（比如转成 mp4）再试。`,
  whole:'有几份素材只能整条带，会多带出没用到的几秒，小薇工程文件没有导出。请写一句为什么可以带，再导出一次。',wholeUser:'带整条素材只能由用户自己在导出框里选。',
  head:(r,b)=>`第 ${sec(r.from)} 秒到 ${sec(r.to)} 秒的「${r.file}」${b.length?[...new Set(b.map(x=>HIDES[x.kind]||'处理过'))].join('、')+`（${b.map(x=>`${x.no}「${x.name}」`).join('、')}）`:''}`,
  clash:n=>`，这几处分别做在各自的画面上，用哪一件都会露出另外几处。请成员拿其中一件的成片接着做另外几件；不要的那件，到后期页点「退回原片」。`,
  lack:'，可是当时没有做满，这几秒没处理到。请成员照原来的要求重做一次，再到后期页点「用这一版」。',
  made:n=>`，「${n}」是从它另外做出来的，里面没有带上这一处处理。请成员拿处理好的画面重新做一份「${n}」，换到时间线上。`,
  vague:n=>`，「${n}」的来历记录读不出来，没法确认里面有没有混进没处理过的原片。请成员拿处理好的画面重新做一份「${n}」，换到时间线上。`,
  old:'，里面带着的是重做以前的那一份。请成员拿现在的成片把它重新做一次，换到时间线上。',
  gone:d=>`，可是这件后期处理已经不在项目里了。请把「${d}」放回「后期」文件夹，或者请成员重新做一次。`,away:'，可是「后期」文件夹改过名或挪过地方。请把它改回原名或放回原处，再导出一次。',
  none:'，可是成片不见了。把「成片.mp4」放回去或者请成员重做；不要这个处理了，就在后期页点「退回原片」。',
  begun:d=>`，可是一直没有做出成片。请成员把它做完；不要了，就把「后期/${d}」移出项目。`,
  again:'，可是后来又重做过、改过。到后期页看一遍，点「用这一版」；不要了就点「退回原片」。',
  poor:'，可是做好的那一份没通过检查，小薇不确定有没有遮住，不能替你决定。请到后期页看一遍，觉得遮好了就点「用这一版」再导出；不要了就点「退回原片」。',
  unchecked:'，不过现在这一版小薇还没检查完，不确定有没有遮住，不能替你决定。请到后期页看一遍，觉得遮好了就点「用这一版」再导出；不想用就点「退回原片」。',
  moved:'，可是项目搬过地方，还没有确认要不要照用。请先回剪辑页点「导出」，按提示点「都照用」，再来点「导出小薇工程」。',
  time:'，做好的那一份改了时长，小薇没法自动换上。请成员把做好的那一份放到时间线上；不要了就在后期页点「退回原片」。',
  other:'，放着的还是没处理过的画面。请成员把处理好的画面换到时间线上，或者重新做一次；不要这个处理了，就在后期页点「退回原片」。',
  huge:'这一集的片段、关键帧或者特效太多，小薇工程文件装不下，没有导出。请分成几集，再一集一集导出。',
  film:'，可是这一处是做在以前导出的视频上的，时间线里用的还是没处理过的素材，直接发出去会露给对方。请成员照同样的要求，在这份素材上再做一次，再导出小薇工程。',
  murky:'是小薇以前自动生成的文件，没法确认里面有没有混进没处理过的原片。请换成原来的素材，再导出一次。',
  baked:'是合成好的一整段，里面有打过码、去过水印的几秒，看不出合成时有没有遮住。请先到后期页对那几处点「用这一版」，再请成员重新生成这一段。',late:'是合成好的一整段，里面那一集后来又改过。请成员重新生成这一段，再导出一次。',
  lost:'已经不在项目里了，可能被改名、挪走或删掉了。放回原处，或者从时间线上去掉，再导出一次。',
  guard:'，还需要确认。请到后期页看一遍，点「用这一版」；不要了就点「退回原片」。',
  why:{hdr:'这种画面的明暗色彩特殊，截取后颜色会变',deep:'这种画面的色彩精度高，截取后颜色会变',alpha:'带透明部分的画面，截取后透明会丢失',field:'这种画面截取后会出现横纹',stamp:'画面时间对不准，截取后会错位'},
  wholeRow:r=>`「${r.name}」只能整条带（${r.why}）${r.extra.length?`，多带出第 ${r.extra.map(([a,b])=>sec(a)+' 到 '+sec(b)).join('、')} 秒`:''}${r.voice?'，静音的原声也在里面':''}。`,
  mended:n=>`有 ${n} 段放的是处理好的画面，没处理过的原片不在文件里。`,
  forced:r=>`第 ${sec(r.from)} 秒到 ${sec(r.to)} 秒换成了 ${r.job}处理好的画面，它在后期页还没有点过「用这一版」。`,
  raw:(a,b)=>`第 ${sec(a)} 秒到 ${sec(b)} 秒你选过用原片，小薇工程文件里放的还是处理好的画面。真要带原片，请先到后期页点「退回原片」。`,
  hidden:n=>`藏起来的 ${n} 段没有带。`,silent:n=>`静音的 ${n} 段没有带原声。`,compounds:n=>`有 ${n} 个复合片段变成了一整段，对方拆不开。`,
  margin:'每个剪口前后各多留了最多 3 秒方便对方微调，这几秒对方看得到。',places:n=>`${n.map(x=>`「${x}」`).join('')}里带着拍摄地点，对方查得到。`,tags:n=>`${n.map(x=>`「${x}」`).join('')}里可能藏着标题、作者、备注这些信息，小薇没能去掉，对方查得到。`,
  strange:n=>`${n.map(x=>`「${x}」`).join('')}已经放进小薇工程文件，里面有没有用到打码前的画面，小薇看不出来，发出去之前请先看一遍。`,
  covers:(what,at)=>`${what}盖住或改过的画面，对方挪开就能看到底下：${at}。`,
  kinds:{over:'贴纸和叠在上面的图',solid:'纯色块',crop:'裁剪',blur:'画面模糊',fx:'模糊特效',mask:'蒙版',under:'上层画面'},single:'这一集只有一整条视频，对方打开以后改不了字幕、换不了镜头。',size:n=>`文件有 ${n}，聊天软件可能发不出去，请用网盘发。`,
  readme:(name,credits)=>['这是一个小薇工程文件，里面是一集能接着剪的剪辑：《'+name+'》。','','怎么打开：','1. 小薇只有 Windows 版，在电脑上装好才能打开。还没装的话，找给你发文件的人要安装包或者下载地址，对方就在用小薇。','2. 双击这个 .viola 文件，或者把它拖进小薇的窗口。它会变成一个新项目，直接进入剪辑页。',
    '3. 双击没反应：打开小薇，在首页点「打开小薇工程」。还不行，把文件名结尾的 .viola 改成 .zip，解压以后在小薇里用「打开文件夹」打开。','','如果打不开，或者提示文件太新：先更新小薇，再打开。',...(credits.length?['','音效署名：',...credits]:[]),''].join('\r\n'),
};
const fail=(code,text,more)=>Object.assign(Error(text),{code,...more});
const mb=n=>n>=1<<30?(n/(1<<30)).toFixed(1)+' GB':Math.max(1,Math.ceil(n/(1<<20)))+' MB';
const plainly=x=>x.split(' 【称呼】 ').join('成员');   // 导出视频那边的几句，叫法和这里的统一
const stopIf=signal=>{if(signal&&signal.aborted)throw fail('STOPPED',SAY.stopped);};

// 等一件自己停不下来的事：按了停就不等了
const stopped=signal=>new Promise((_,no)=>{if(!signal)return;const out=()=>no(fail('STOPPED',SAY.stopped));if(signal.aborted)out();else signal.addEventListener('abort',out,{once:true});});
// 起一个 ffmpeg 或 ffprobe。停下时只停自己起的这一个
async function run(args,o={}){stopIf(o.signal);const job=media.run(args,o.exe?{exe:o.exe,max:o.max}:{}),stop=()=>job.kill();if(o.signal)o.signal.addEventListener('abort',stop,{once:true});
  try{const r=await job.promise;stopIf(o.signal);return r;}finally{if(o.signal)o.signal.removeEventListener('abort',stop);}}
const probe=async(args,signal)=>run(['-v','error',...args],{exe:media.ffprobe(),max:512e6,signal});

// ---- 读这一集 ----
async function open(folder,o){const file=String(o.file||'');if(!/^时间线\/[^\\/:*?"<>|\x00-\x1f]+\.json$/i.test(file))throw fail('MISSING',SAY.missing);
  const hit=inside.stat(folder,file),bytes=hit&&hit.st.size<=P.MAX_DOC?await fs.promises.readFile(hit.abs):null;if(!bytes)throw fail('MISSING',SAY.missing);
  if(o.hash&&crypto.createHash('sha1').update(bytes).digest('hex')!==String(o.hash))throw fail('CHANGED',SAY.changed);
  let raw=null;try{raw=JSON.parse(bytes.toString('utf8').replace(/^\uFEFF/,''));}catch{}if(!raw||raw.format!==M.FORMAT||!Array.isArray(raw.tracks))throw fail('MISSING',SAY.missing);
  const opener=load('../open-project.cjs'),back=opener&&opener.giveBack?await opener.giveBack(folder,M.clone(raw)):null;   // 旧版里认不出、收起来的几样，更新以后先放回去
  return {folder,file,name:path.posix.basename(file).replace(/\.json$/i,''),raw,doc:M.normalize(M.clone(back&&back.doc||raw)).doc};}

// ---- 素材 ----
const details=new Map();
async function detail(abs,signal){const st=fs.statSync(abs),key=[abs,st.size,st.mtimeMs].join('|');if(details.has(key))return details.get(key);
  let j={};try{j=JSON.parse((await probe(['-show_streams','-show_format','-show_chapters','-of','json',abs],signal)).out.toString('utf8'));}catch(e){if(e&&e.code==='STOPPED')throw e;}
  const v=(j.streams||[]).find(s=>s.codec_type==='video'&&!(s.disposition&&s.disposition.attached_pic)),f=j.format||{},tags=[f,...(j.streams||[])].flatMap(x=>Object.keys(x.tags||{})),two=x=>/^(\d+)\/(\d+)$/.exec(String(x||''));
  const tb=two(v&&v.time_base),rate=two(v&&v.avg_frame_rate),top=two(v&&v.r_frame_rate),of=m=>m&&+m[1]&&+m[2]?m[1]/m[2]:0;
  const out={index:v?v.index:-1,zero:Number(f.start_time)||0,mpeg:/^mpeg(ts)?$/.test(String(f.format_name||'')),den:tb?+tb[2]:0,fps:of(rate)||of(top)||30,pix:v?String(v.pix_fmt||''):'',codec:v?String(v.codec_name||''):'',field:v?String(v.field_order||''):'',range:v&&(v.color_range==='pc'||/^yuvj/.test(v.pix_fmt||''))?'pc':'tv',
    space:v&&v.color_space,prim:v&&v.color_primaries,trc:v&&v.color_transfer,odd:!!v&&(v.width%2>0||v.height%2>0),place:tags.some(t=>/location|gps/i.test(t))||(j.streams||[]).some(s=>/^(gpmd|camm|djmd)$/.test(s.codec_tag_string)),tagged:C.tagged(j),
    // more：里面还有片子里看不见的画面或声音：封面图、第二路镜头、第二条音轨，和剪短时只藏起来、没有真删掉的几秒（mp4 的编辑列表）。用到了整条也不原样带
    more:(j.streams||[]).filter(s=>s.codec_type==='video').length>1||(j.streams||[]).filter(s=>s.codec_type==='audio').length>1||!!v&&Number(v.nb_frames)>1&&of(rate)>0&&Number(v.duration)>0&&v.nb_frames/of(rate)-Number(v.duration)>.15};
  if(details.size>500)details.clear();details.set(key,out);return out;}
// 图片里有没有写拍摄地点：EXIF 的 GPS 那一项，或者 XMP 里的经纬度
function placed(abs){let b;try{const fd=fs.openSync(abs,'r');try{b=Buffer.alloc(Math.min(1<<20,fs.fstatSync(fd).size));fs.readSync(fd,b,0,b.length,0);}finally{fs.closeSync(fd);}}catch{return false;}
  if(b.includes('GPSLatitude'))return true;let i=b.indexOf('Exif\0\0'),at=i>=0?i+6:-1;if(at<0){i=b.indexOf('eXIf');at=i>=0?i+4:(i=b.indexOf('EXIF'))>=0?i+8:-1;}if(at<0||at+8>b.length)return false;
  const le=b.toString('latin1',at,at+2)==='II',u16=p=>p+2<=b.length?(le?b.readUInt16LE(p):b.readUInt16BE(p)):0,u32=p=>p+4<=b.length?(le?b.readUInt32LE(p):b.readUInt32BE(p)):0,ifd=at+u32(at+4);
  for(let k=0,n=u16(ifd);k<n&&k<500;k++)if(u16(ifd+2+k*12)===0x8825)return u16(at+u32(ifd+2+k*12+8))>1;return false;}
const special=(m,d)=>m.hdr?'hdr':m.alpha||/^(yuva|rgba|bgra|argb|abgr|gbrap|ya\d)/.test(d.pix)?'alpha':/(p|gray|rgb|bgr|x2|gbr)\d*(9|10|12|14|16)(le|be)?$|^p[024]1/.test(d.pix)?'deep':/^(tt|bb|tb|bt)$/.test(d.field)?'field':'';

// ---- 换上处理好的 ----
// 哪几件的成片能顶这份素材（按内容认）的哪几秒。点过「用」的和还没点过的遮挡都算；退回了的、点过以后又变了的、改了时长的不算。时间怎么换算和 post.cjs 的 scan 同一套
// 软件查过这一份成片、过了的才替他换上。没过、还没有检查结果的，用户又没点过「用」：遮没遮住说不准，请他先看一眼（post-recheck.cjs，和 plugins/post/masked.py 的 _checked 同一条）
function failed(folder,s){return s.state==='用'?'':s.poor?'poor':R.checked(folder,s.dir,s.filmSha);}
async function offers(folder,T,rel){const hit=post.fileAt(folder,post.clean(rel)||''),out=[];if(!hit||media.kindOf(rel)!=='video')return out;const sha=await post.hash(folder,hit),S=await post.probe(hit);if(!sha||!S||S.missing||S.bad||!S.video)return out;
  for(const s of T.jobs.values()){if(s.gone||s.away||s.auto||s.layer||!s.filmSha||!(s.state==='用'||s.state==='没定'&&s.hide))continue;
    if(failed(folder,s))continue;const c=[s];while(c[0].j.srcSha!==sha&&c.length<64){const low=T.films.get(c[0].j.srcSha);if(!low||c.includes(low))break;c.unshift(low);}
    if(c[0].j.srcSha!==sha||c.some(x=>x.j.time!=='不变'||x.layer||!['用','没定'].includes(x.state)))continue;
    let t=c[0].j.first,ok=true;for(let i=1;i<c.length;i++){const Q=await post.probe(c[i-1].filmHit),k=Q&&!Q.missing&&!Q.bad&&Q.video?post.step(c[i].j.first,c[i].j.frames,Q.vstart,c[i-1].j):null;if(k==null){ok=false;break;}t+=k*c[i-1].j.fd;}
    const F=await post.probe(s.filmHit),low=c[0].j,from=r9(t-S.start),long=r9(s.long);if(!ok||!F||F.missing||F.bad||!F.video||from<-low.fd/2||S.duration!=null&&from+long>S.duration+low.fd*(low.fill?1.1:.5))continue;
    const reach=x=>!!x.j.asked&&x.j.asked[1]>x.j.first+x.long+1e-3,near=x=>x>1e-6&&x<=.1+1e-6,rest=S.duration>0?r9(S.duration-from-long):0,hold=near(rest)&&(rest<low.fd*.9||reach(c[0])&&(s===c[0]||reach(s)))?rest:0,early=near(from)&&t<S.vstart+low.fd/2?from:0;
    const [root]=await B.trace(T,'后期/'+s.dir+'/成片.mp4',0,s.long);
    // 最后那张画面在素材里停到第几秒（下一帧来得晚的录屏、手机视频），那以前一直盖着；没做满的不算
    const end=r9(from+long),[until]=post.short(s.j).left.length?[0]:await post.lasting(hit,S,[{end,fd:s.j.fd,hide:c.some(x=>x.hide),hold:!!hold}]);
    out.push({id:s.id,s,kind:'replace',usable:true,media:rel,from,duration:long,output:s.filmHit.rel,version:s.filmSha.slice(0,16),out_from:r9(F.vstart-F.start),hold,early,until,asked:s.j.tip>0?r9(end+s.j.tip):0,frame_dur:s.j.fd,sound:[...c].reverse().map(x=>x.j.sound).find(x=>x!=='不变')||'不变',chain:root?root.chain:[s.id]});}
  return out.sort((a,b)=>(b.s.state==='用')-(a.s.state==='用')||b.id.localeCompare(a.id,'zh',{numeric:true}));}
// 一份素材「不许带」的几秒，一小截一小截挑：哪一件的成片盖得住这一截，又把这一截该遮的每一处都带着。没有就空着，后面停下来说
async function choose(folder,T,rel){const hits=await B.within(folder,T,rel,0,B.FAR,{picture:true,sound:true});if(!hits.length)return [];const list=await offers(folder,T,rel),out=[];if(!list.length)return out;
  const lo=p=>p.from-p.early,hi=p=>p.from+p.duration+p.hold,at=[...new Set([...hits.flatMap(h=>[h.from,h.to]),...list.flatMap(p=>[lo(p),hi(p)])].map(r9))].sort((a,b)=>a-b);
  for(let i=0;i+1<at.length;i++){const a=at[i],b=at[i+1],mid=(a+b)/2,need=hits.filter(h=>h.from<=mid&&h.to>mid);if(b-a<1e-6||!need.length)continue;
    const last=out[out.length-1],fit=list.filter(p=>lo(p)<=mid&&hi(p)>mid&&need.every(h=>!h.murky&&B.carries(T,p.chain,h.ban))),p=last&&last.b>a-1e-6&&fit.includes(last.p)?last.p:fit[0];if(!p)continue;
    if(last&&last.p===p&&last.b>a-1e-6)last.b=b;else out.push({p,a,b});}
  return out.filter(x=>x.b-x.a>x.p.frame_dur/2).map(({p,a,b})=>{const from=Math.max(a,p.from),to=Math.min(b,p.from+p.duration),{early,hold,until,asked,s,...o}=p,head=a<=p.from+1e-6,tail=b>=p.from+p.duration-1e-6;
    return {...o,forced:s.state!=='用'?`${s.no}「${s.name}」`:'',from:r9(from),duration:r9(to-from),out_from:r9(p.out_from+from-p.from),...(early&&head?{early}:{}),...(hold&&tail?{hold}:{}),...(until&&tail?{until}:{}),...(asked&&tail?{asked}:{})};}).filter(p=>p.duration>p.frame_dur/2);}

// ---- 要写出去的那一份 ----
const quiet=(t,c)=>!!t.muted||c.volume===0&&!(c.keys&&c.keys.volume&&c.keys.volume.length);
const srcOf=c=>[c.in,c.freeze?c.in+.001:c.in+c.duration*c.speed];
const curveOf=(t,c)=>[t.id,c.group||'',c.speed_curve.count].join('|');
// 藏起来的画面轨照样出声：画面不带，声音单独放一条声音轨
const soundOf=c=>{const o={};for(const k of ['id','start','duration','media','in','speed','volume','keep_pitch','pitch','group','fade_in','fade_out','fade_in_from','fade_out_to','fade_in_curve','fade_out_curve','fade_in_part','fade_out_part','reverse'])if(c[k]!==undefined)o[k]=c[k];if(c.keys&&c.keys.volume)o.keys={volume:c.keys.volume};return o;};

async function ready(folder,o){
  await Promise.race([R.renew(folder,{again:o.again===true}),stopped(o.signal)]);   // 遮挡重新做过、还没查的，先补查
  const one=await open(folder,o),d=one.doc,signal=o.signal,T=await B.bans(folder,{doc:one.raw}),n={mended:0,hidden:0,silent:0,compounds:0},held=[],said=[];stopIf(signal);
  try{box().checkDoc(Buffer.from(JSON.stringify(d)),[]);}catch(e){throw e&&/^(UNSAFE|BROKEN)$/.test(e.code)?fail('HUGE',SAY.huge,{detail:e.detail}):e;}   // 打开时有上限：对方打不开的，导出时就说
  const total=M.duration(d),off=d.post_off,picked=[];d.post_off=[];
  const has=async rel=>{try{return !!(await O.about(folder,rel)).hasAudio;}catch{return false;}},extra=[];
  for(const t of d.tracks){const keep=[];for(const c of t.clips){
      if((c.hidden||t.hidden&&t.kind!=='audio')&&!o.hidden){n.hidden++;if(!c.hidden&&t.kind==='video'&&c.media&&!c.freeze&&!quiet(t,c)&&media.kindOf(c.media)!=='image'&&await has(c.media))extra.push({t,c:soundOf(c)});continue;}
      if(t.kind==='audio'&&(quiet(t,c)&&!o.silent||c.media&&media.kindOf(c.media)==='video'&&!await has(c.media))){n.silent++;continue;}
      if(t.kind==='video'&&c.media&&!c.freeze&&quiet(t,c)&&!o.silent&&media.kindOf(c.media)!=='image'&&await has(c.media))n.silent++;
      if(c.compound)n.compounds++;keep.push(c);}t.clips=keep;}
  for(const {t,c} of extra){let a=d.tracks.find(x=>x.from===t.id);if(!a)d.tracks.push(a={id:M.uid('t'),kind:'audio',name:t.name,muted:false,hidden:false,locked:t.locked,clips:[],from:t.id});a.clips.push(c);}
  d.tracks=d.tracks.filter(t=>t.clips.length||t.main);for(const t of d.tracks)delete t.from;
  // 选过「用原片」的记下来（要说一声），再去掉
  for(const t of d.tracks)for(const c of t.clips){if(c.media)for(const id of new Set([...off,...(c.post_off||[])]))picked.push({id,c:{...c},rel:c.media});delete c.post_off;}
  // 换上处理好的
  const posts=[],rels=[...new Set(d.tracks.filter(mine).flatMap(t=>t.clips.map(c=>c.media).filter(Boolean)))];
  if(T.rows.length||T.any.length)for(const rel of rels)if(media.kindOf(rel)==='video')posts.push(...await choose(folder,T,rel));
  const groups=new Map();for(const t of d.tracks)for(const c of t.clips)if(c.speed_curve)groups.set(c.id,curveOf(t,c));
  // 画面停着的那几秒，原来的声音单放一条轨带上；不到 0.1 秒的、静音的、本来就没声音的不带
  const tails=[],stays=[];M.useMended(d,posts,tails);for(const x of tails)if(x.clip.duration>.1&&(o.silent||!quiet(x.track,x.clip))&&await has(x.clip.media))stays.push(x);d.tracks.push(...M.tailTracks(stays).map(t=>({...t,id:M.uid('t')})));const forcedBy=new Map(posts.filter(p=>p.forced).map(p=>[p.id,p.forced])),forced=[];
  const split=new Set();for(const t of d.tracks)for(const c of t.clips){const id=String(c.id).replace(/~(a|b|p|ph|pq|sh|sq)(?=~|$)/g,'');if(id!==String(c.id)&&groups.has(id))split.add(groups.get(id));if(c.post&&forcedBy.has(c.post))forced.push({from:c.start,to:c.start+c.duration,job:forcedBy.get(c.post)});}
  for(const {id,c,rel} of picked)for(const p of posts){if(p.id!==id||p.media!==rel)continue;const [a,b]=srcOf(c),x=Math.max(a,p.from),y=Math.min(b,p.from+p.duration);if(y-x<=0)continue;const k=v=>c.freeze?c.start:c.reverse?c.start+(b-v)/c.speed:c.start+(v-a)/c.speed;said.push(SAY.raw(Math.min(k(x),k(y)),c.freeze?c.start+c.duration:Math.max(k(x),k(y))));}
  // 换完再看一遍：每一段真要用的那几秒，还碰着就是换不上
  for(const u of T.unread)held.push({from:0,to:total,say:B.SAY.unread(base(u))});
  const rows=[];for(const t of d.tracks)for(const c of mine(t)?t.clips:[]){if(!c.media)continue;const kind=media.kindOf(c.media),row={start:c.start,from:c.start,to:c.start+c.duration,file:base(c.media),clip:c};
    if(!post.fileAt(folder,post.clean(c.media)||'')||!kind){held.push({from:row.from,to:row.to,say:SAY.head(row,[])+SAY.lost});continue;}
    const [a,b]=kind==='image'?[0,B.FAR]:srcOf(c);
    for(const h of await B.within(folder,T,c.media,a,b,{picture:t.kind==='video',sound:t.kind==='audio'||!quiet(t,c)||!!o.silent})){const k=v=>c.reverse?c.start+(b-v)/c.speed:c.start+(v-a)/c.speed,still=c.freeze||kind==='image';
      rows.push({...row,...(still?{}:{from:Math.min(k(h.from),k(h.to)),to:Math.max(k(h.from),k(h.to))}),h});}}
  for(const x of [M.fillOf(d.canvas)&&M.fillOf(d.canvas).media,...d.tracks.flatMap(t=>t.clips.map(c=>c.lut))])if(x&&!post.fileAt(folder,post.clean(x)||''))held.push({from:0,to:total,say:`「${base(x)}」`+SAY.lost});
  const fill=M.fillOf(d.canvas);if(fill&&fill.media)for(const h of await B.within(folder,T,fill.media,0,B.FAR))rows.push({from:0,to:total,file:base(fill.media),h});
  held.push(...tell(T,rows));
  // 时刻中途往回跳过的 ts、mpg（clock.cjs）：用到了那以后的，和出片一样不出。很大的一份要查一会儿，按停马上停
  if(!held.length)try{await Promise.race([clock().check(folder,O.shown(d,posts)),stopped(signal)]);}catch(e){stopIf(signal);throw fail('CLOCK',e.message);}
  // 点过「用」又换不上的：照出片前那一道再看一遍（重新点、撞了、成片没了，和合成进一份画面里的遮挡）
  if(!held.length&&fs.existsSync(path.join(folder,'后期')))try{await G.check(folder,O.shown(d,posts),{window:true,renewed:true});}
    catch(e){if(e&&e.code==='HELD')for(const r of e.rows||[])held.push({...(r.id?{id:r.id}:{}),from:r.from,to:r.to,say:GS.line(r)+(r.kind==='absent'||r.kind==='unsure'?'。'+GS.fix(r)+'。':SAY.guard)});else held.push({from:0,to:total,say:String(e&&e.message||e).replace(/。。/g,'。').slice(0,400)});}
  // 再照导出视频时提醒的那一套数一遍（post-undone.cjs，和上面那张表各算各的）：做好了的遮挡，放出来的画面里没带着，那边只提醒，这里停
  if(!held.length&&(T.here.length||T.unread.length)){const loose=await L.loose(folder,d).catch(()=>null);if(!loose)held.push({from:0,to:total,say:L.LOST.split('。')[0]+'。'});   // 没核成的不放行
    for(const r of loose||[])if(/^(left|older|without)$/.test(r.how)||r.how==='coverage'&&!r.nod)held.push({...(r.id?{id:r.id}:{}),from:r.from,to:r.to,say:plainly(L.line(r,o.window!==true))});}
  stopIf(signal);const good=[];for(const t of d.tracks)for(const c of t.clips)if(c.post||/^后期\//.test(c.media||'')&&!/人物层\.[^/]+$/.test(c.media)){n.mended++;if(!forcedBy.has(c.post))good.push({from:c.start,to:c.start+c.duration});}
  return {...one,doc:d,T,n,held:held.sort((a,b)=>a.from-b.from||a.to-b.to),forced:join(forced,x=>x.job),good:join(good,()=>''),said:[...new Set(said)],split,total,posts};}
// 挨着的、说的是同一样的并成一条
function join(list,key){const out=[];for(const x of [...list].sort((a,b)=>a.from-b.from||a.to-b.to)){const was=out.find(y=>key(y)===key(x)&&x.from<=y.to+.05);if(was)was.to=Math.max(was.to,x.to);else out.push({...x});}return out;}
// 换不上的那几处，一处说一句：哪几秒、是哪一件、怎么办
function tell(T,rows){const out=[],spots=[];
  for(const r of rows){const s=spots.find(x=>x.clip===r.clip&&x.file===r.file&&r.from<x.to-1e-3&&r.to>x.from+1e-3);if(s){s.list.push(r.h);s.from=Math.min(s.from,r.from);s.to=Math.max(s.to,r.to);}else spots.push({...r,list:[r.h]});}
  for(const s of spots){const odd=s.list.find(h=>h.murky);if(odd){out.push({from:s.from,to:s.to,say:SAY.head(s,[])+SAY[odd.murky]});continue;}
    const bans=[...new Map(s.list.map(h=>[h.ban.id,h.ban])).values()],[h]=s.list,j=T.jobs.get(h.ban.id),film=/^后期\//.test(s.clip?s.clip.media:''),x=h.x||{stale:[],made:''};
    const fix=x.vague?SAY.vague(s.file):h.ban.film?SAY.film:x.stale.includes(h.ban.id)?SAY.old:!j||j.gone?SAY.gone(h.ban.id):j.away?SAY.away:j.state==='none'?j.dec?SAY.none:SAY.begun(j.dir):j.state==='moved'?SAY.moved:j.state==='again'?SAY.again:!x.made&&j.state==='没定'&&failed(T.folder,j)?SAY[failed(T.folder,j)]:x.made?SAY.made(s.file):bans.length>1?SAY.clash():h.ban.part==='lack'?SAY.lack:j.j.time!=='不变'?SAY.time:film?SAY.other:SAY.other;
    out.push({id:h.ban.id,from:s.from,to:s.to,say:SAY.head(s,bans)+fix});}
  return join(out,x=>x.say.replace(/^第 [\d.]+ 秒到 [\d.]+ 秒/,''));}

// ---- 每份素材要哪几秒 ----
// sure：素材的时刻中途往回跳过的，跳回去的那一刻起画面对不准，多留的几秒到那儿为止；查不成的，后面不多留
// 一份素材分三样各算各的：av 带声音的画面，v 不带声音的画面，a 只要声音。两截真的碰上才合成一截
async function windows(folder,S,o){const T=S.T,d=S.doc,margin=o.margin===0?0:MARGIN,uses=new Map(),out=[],fps=d.canvas.fps||30;
  for(const t of d.tracks)if(mine(t))t.clips.forEach((c,i)=>{if(!c.media||media.kindOf(c.media)==='image')return;const g=t.kind==='audio'?'a':c.freeze||quiet(t,c)&&!o.silent?'v':'av',[lo,hi]=srcOf(c),near=x=>x&&x.transition?x.transition.duration/2*c.speed+c.speed/fps:0;
    const prev=t.clips[i-1],head=prev&&Math.abs(prev.start+prev.duration-c.start)<2e-3?near(prev):0,tail=c.transition?near(c):0;   // 转场往外多取的那一点
    const k=c.media+'\n'+g;(uses.get(k)||uses.set(k,[]).get(k)).push({c,lo,hi,before:Math.max(margin,c.reverse?tail:head),after:Math.max(margin,c.reverse?head:tail)});});
  const info=new Map();
  for(const [k,list] of uses){const [rel,g0]=k.split('\n');if(!info.has(rel)){let m;try{m=await O.about(folder,rel);}catch{m={};}if(!m.abs)throw fail('READ',SAY.read(base(rel)));const back=await Promise.race([clock().jump(inside.stat(folder,rel)),stopped(o.signal)]);
      info.set(rel,{m,sure:back?back.from??B.FAR:0,d:await detail(m.abs,o.signal),size:fs.statSync(m.abs).size,film:(await B.trace(T,rel,0,.1)).some(y=>y.chain.length),any:(await B.within(folder,T,rel,0,B.FAR,{picture:true,sound:true})).length>0});}
    const {m,d:q,sure}=info.get(rel),g=g0==='av'&&!m.hasAudio?'v':g0,end=m.duration>0?m.duration:B.FAR,mask=T.rows.length||T.any.length?await B.within(folder,T,rel,0,B.FAR,{picture:g!=='a',sound:g!=='v'}):[];
    // 「不许带」的中间空出来的那几段，每一截只能待在一段里面
    const gaps=[];let at=0;for(const h of mask){if(h.from>at)gaps.push([at,h.from]);at=Math.max(at,h.to);}if(at<B.FAR)gaps.push([at,B.FAR]);
    const cut=[];for(const u of list){const lap=([a,b])=>Math.min(b,u.hi)-Math.max(a,u.lo),gap=gaps.filter(x=>lap(x)>0).sort((a,b)=>lap(b)-lap(a))[0];if(!gap)throw B.held(B.SAY.held,[]);
      const [gl,gh]=gap,lo=Math.max(gl,Math.min(u.lo,Math.max(gl?gl+AWAY:0,u.lo-u.before))),hi=Math.max(Math.min(gh,Math.max(u.hi,Math.min(gh<B.FAR?gh-AWAY:B.FAR,u.hi+u.after,sure)),Math.max(end,u.lo+.001)),lo+.001);
      cut.push({rel,g,gl,gh,lo,hi,useLo:Math.max(lo,u.lo),useHi:Math.min(hi,Math.max(u.hi,u.lo)),clips:[u.c]});}
    for(const w of cut.sort((a,b)=>a.lo-b.lo)){const last=out[out.length-1];if(last&&last.rel===rel&&last.g===g&&last.gl===w.gl&&w.lo<=last.hi+1e-6){last.hi=Math.max(last.hi,w.hi);last.useLo=Math.min(last.useLo,w.useLo);last.useHi=Math.max(last.useHi,w.useHi);last.clips.push(...w.clips);}else out.push(w);}}
  // 整条带的：用户选了带整条，或者只能整条带。里面有「不许带」的一律只给截好的
  for(const [rel,x] of info){const list=out.filter(w=>w.rel===rel),film=media.kindOf(rel)==='video',seen=list.some(w=>w.g!=='a');if(x.any||x.film&&film&&(x.d.more||await B.veiled(x.m.abs)))continue;
    const end=x.m.duration||0,full=w=>!x.d.more&&!x.d.tagged&&w.lo<=.001&&w.hi>=end-.001&&(!film||w.g==='av'||w.g==='v'&&!x.m.hasAudio),why=film&&seen?special(x.m,x.d):'';
    if(o.mode!=='whole'&&!why&&!list.some(full))continue;
    const spare=[];let at=0;for(const w of list.filter(w=>w.g!=='a').sort((a,b)=>a.lo-b.lo)){if(w.lo>at+.05)spare.push([at,w.lo]);at=Math.max(at,w.hi);}if(end>at+.05)spare.push([at,end]);
    for(const w of list)out.splice(out.indexOf(w),1);if(!film&&x.d.tagged){out.push({rel,g:'a',gl:0,gh:B.FAR,lo:0,hi:end,useLo:0,useHi:end,clips:list.flatMap(w=>w.clips)});continue;}   // 录音里写着标题、作者的：从头到尾重新存一份
    out.push({rel,g:x.m.hasAudio?'av':'v',lo:0,hi:end,useLo:0,useHi:end,whole:true,clips:list.flatMap(w=>w.clips),...(why&&o.mode!=='whole'?{must:{name:base(rel),bytes:x.size,why:SAY.why[why],extra:spare.map(p=>p.map(r6)),...(x.m.hasAudio&&!list.some(w=>w.g!=='v')?{voice:true}:{})}}:{})});}
  // 不带声音的那一截整个落在带声音的一截里面，就用那一截，不另做一份
  for(const w of [...out]){if(w.whole||w.g==='av')continue;const big=out.find(x=>x!==w&&x.rel===w.rel&&x.g==='av'&&!x.whole&&x.lo<=w.lo&&x.hi>=w.hi);if(big&&(!T.rows.length||big.gl<=w.gl&&big.gh>=w.gh)){big.clips.push(...w.clips);out.splice(out.indexOf(w),1);}}
  return {list:out,info};}
// 图片、调色文件、画布背景图：原样带
function stills(folder,d){const out=new Set();for(const t of d.tracks)for(const c of t.clips){if(c.media&&mine(t)&&media.kindOf(c.media)==='image')out.add(c.media);if(c.lut)out.add(c.lut);}const f=M.fillOf(d.canvas);if(f&&f.media)out.add(f.media);return [...out];}

// ---- 截 ----
// 画面里每一帧的时刻（从文件开头算），a 到 b 秒
async function stamps(abs,q,a,b,signal){const r=await probe(['-select_streams',String(q.index),'-read_intervals',`${fx(Math.max(0,a-1)+q.zero)}%${fx(b+1+q.zero)}`,'-show_entries','packet=pts_time,flags','-of','csv=p=0',abs],signal);
  const all=r.out.toString('utf8').split(/\r?\n/).map(l=>l.split(',')).filter(x=>x[0]&&!/D/.test(x[1]||''));if(all.some(x=>!Number.isFinite(Number(x[0]))))return null;
  const list=all.map(x=>({t:Number(x[0])-q.zero,k:/K/.test(x[1]||'')})),first=list.find(x=>x.k);   // 开头就缺着一截的（摄像机的 ts），第一个完整帧以前的解不出来
  return [...new Set(list.filter(x=>a>1||!first||x.t>=first.t-1e-6).map(x=>x.t))].sort((x,y)=>x-y);}
// 颜色、范围、像素宽高比照原来的样子。没标颜色矩阵的，标上软件自己一直当它是的那一种，转过方向以后不会认错
function paint(m,q){if(m.hdr)return {vf:[exporter().hdrChain(m.hdr),'scale=in_range=tv:out_range=tv','format=yuv420p'],tag:{range:'tv',space:'bt709',prim:'bt709',trc:'bt709'}};
  const known=x=>!!x&&!/unknown|unspecified|reserved/.test(x),rgb=/^(rgb|bgr|gbr|0rgb|0bgr|x2|pal8)/.test(q.pix),even=q.odd?':w=ceil(iw/2)*2:h=ceil(ih/2)*2':'';
  if(rgb)return {vf:[`scale=out_color_matrix=bt709:out_range=tv:flags=bicubic+accurate_rnd+full_chroma_int${even}`,'format=yuv420p'],tag:{range:'tv',space:'bt709',prim:'bt709',trc:'bt709'}};
  const own=known(q.space),family=m.matrix==='bt601'?'smpte170m':'bt709',ok=x=>/^(bt709|smpte170m|smpte240m|iec61966-2-1|linear|bt2020-10|bt2020-12)$/.test(x);
  return {vf:[`scale=in_range=${q.range}:out_range=${q.range}:flags=bicubic+accurate_rnd+full_chroma_int${even}`,'format=yuv420p'],tag:{range:q.range,space:own?q.space:family,prim:own?known(q.prim)?q.prim:'':family,trc:own?ok(q.trc)?q.trc:'':family}};}
// 截一小片：起点对到真正那一帧，只留 [起, 止) 的帧，每一帧还是原来的时刻。回 {abs, at 它的第 0 秒是素材的第几秒, to}；对不上原片的回 null
async function snip(folder,w,x,J){const {m,d:q}=x,signal=J.signal,cli=(await exporter().baseProbe()).cli||{},fine=['-hide_banner','-nostdin','-loglevel','error','-y'],clean=['-map_metadata','-1','-map_chapters','-1'],ok=async args=>{const f=args[args.length-1],r=await run([...fine,...args],{signal});return r.code===0&&fs.existsSync(f)&&fs.statSync(f).size>0;};
  const name=path.join(J.dir,String(++J.count)),reader=await O.reader(folder,w.rel);
  const voice=async(at,long)=>{const r=await reader.hear(at,long);return {in:r.args,af:[...r.head,'atrim=end='+fx(long),'apad=pad_dur=0.1'].join(',')};};
  if(w.g==='a'){const long=w.hi-w.lo,v=await voice(w.lo,long),to=name+'.m4a';if(!await ok([...v.in,'-map','0:a:0','-vn','-sn','-dn','-af',v.af,'-c:a','aac','-b:a','256k',...clean,'-movflags','+faststart',to]))return null;return {abs:to,at:w.lo,to:w.hi};}
  const hit=await O.frameAt(folder,w.rel,w.lo,w.gl||-Infinity,w.gh<B.FAR?w.gh:Infinity),all=hit&&await stamps(m.abs,q,hit.at,w.hi,signal);if(!all||!all.length)return null;
  // 定格放的是不晚于那一刻的最后一帧（差 2 毫秒以内算到了）：正好停在一帧开头、那一帧又是这一截最后一帧的，也得在。紧挨着「不许带」的那几秒，一帧也不往里伸
  const stop=Math.max(-1,...w.clips.filter(c=>c.freeze).map(c=>c.in)),list=all.filter(t=>t>=hit.at-1e-4&&(t<=hit.at+1e-4||t<w.hi-Math.min(.003,.25/q.fps)||t<=stop+.002&&t<w.gh-.002));if(!list.length)return null;
  const next=t=>all.find(y=>y>t+1e-6);   // 多留的最后一帧停着不动、一直停进「不许带」的那几秒里去的，不带
  while(w.gh<B.FAR&&list.length>1&&list[list.length-1]>=w.useHi-1e-6&&!(next(list[list.length-1])<=w.gh+.002))list.pop();
  const first=list[0],last=list[list.length-1],prev=all.filter(t=>t<first-1e-6).pop(),after=next(last),half=(a,b)=>a===undefined||b===undefined?.004:Math.min(.004,Math.abs(b-a)/2);
  const den=q.den>0&&q.den<=1e6?90000%q.den?q.den<10000?q.den*Math.ceil(10000/q.den):q.den:90000:90000,at=first<=w.useLo?first:Math.floor(w.useLo*den)/den,want=list.map((t,i)=>i||first<=w.useLo?t-at:0);
  const alpha=special(m,q)==='alpha',look=alpha?{vf:['format=yuva444p10le'],tag:null}:paint(m,q),encs=alpha?['prores_ks']:[...await reverse().probe(),...(reverse().cpu()?['libx264']:[])];if(!encs.length)throw fail('READ',reverse().NOENC);
  const spare=w.gh<B.FAR&&w.hi+3/q.fps>w.gh?0:2,ext=alpha?'.mov':'.mp4',eye=name+'_画'+ext;   // 最后补两帧停住的，免得取整时黑一下。紧挨着「不许带」的那一头不补，查账才查得死
  const lead=Math.max(0,first-(q.mpeg?LEAD_TS:LEAD)),dec=m.alpha==='vp9'?['-c:v','libvpx-vp9']:m.alpha==='vp8'?['-c:v','libvpx']:[],t=look.tag;
  const vf=n=>[`trim=start=${fx(q.zero+first-half(prev,first))}:end=${fx(q.zero+last+half(last,after))}`,`settb=1/${den}`,`setpts='if(eq(N,0),${Math.round((first<=w.useLo?first-at:0)*den)},round(PTS-(${((q.zero+at)*den).toFixed(3)})))'`,...(n?[`tpad=stop_mode=clone:stop=${n}`]:[]),...look.vf,...(q.field&&/^(tt|bb|tb|bt)$/.test(q.field)?['setfield=prog']:[]),
    ...(t?[`setparams=range=${t.range}:colorspace=${t.space}`+(t.prim?`:color_primaries=${t.prim}`:'')+(t.trc?`:color_trc=${t.trc}`:'')]:[])].join(',');
  // 时刻都用文件里写着的（copyts），跳到哪儿读起都不会认错是哪一帧。先从近处读起；帧数、时刻对不上的，从头读一遍再对
  let good=false;for(const [ss,n,enc] of [[lead,spare,encs[0]],[lead,0,encs[0]],[0,0,encs[0]],[0,0,encs[encs.length-1]]]){
    if(await ok(['-copyts',...(ss>0?['-noaccurate_seek','-ss',fx(ss)]:[]),...dec,'-i',m.abs,'-map','0:'+q.index,'-an','-sn','-dn','-vf',vf(n),...(cli.fps||['-fps_mode','passthrough']),'-enc_time_base','1:'+den,'-video_track_timescale',String(den),'-c:v',enc,
      ...(alpha?['-profile:v','4444','-pix_fmt','yuva444p10le']:[...reverse().quality(enc),'-g','15','-bf','0','-color_range',t.range,'-colorspace',t.space,...(t.prim?['-color_primaries',t.prim]:[]),...(t.trc?['-color_trc',t.trc]:[])]),...clean,'-movflags','+faststart',eye])&&await match(eye,want,n,(after??w.hi+1)-at+3/q.fps,signal)){good=true;break;}}
  if(!good)return null;
  // 声音另读一遍接上去，画面原样抄
  let abs=eye;if(w.g==='av'){const v=await voice(at,w.hi-at);abs=name+ext;if(!await ok(['-i',eye,...v.in,'-map','0:v:0','-map','1:a:0','-c:v','copy','-af',v.af,'-c:a','aac','-b:a','256k','-video_track_timescale',String(den),...clean,'-movflags','+faststart',abs])||!await match(abs,want,2,Infinity,signal))return null;fs.rmSync(eye,{force:true});}
  return {abs,at,to:Math.max(w.hi,last+1e-3)};}
// 核对小片：每一帧的时刻和素材里同一帧相差不到 1 毫秒，结尾允许多出 spare 帧停住的
async function match(abs,want,spare,most,signal){const r=await probe(['-select_streams','v:0','-show_entries','packet=pts_time','-of','csv=p=0',abs],signal),got=r.out.toString('utf8').split(/[\s,]+/).filter(Boolean).map(Number).sort((a,b)=>a-b);
  return got.length>=want.length&&got.length<=want.length+spare&&want.every((t,i)=>Math.abs(got[i]-t)<=.001)&&got.slice(want.length).every(t=>t>want[want.length-1]&&t<=most);}

// 只能整条带、里面又写着标题、作者、地点这类字的：不重新编码，换一次外壳去掉。每一帧的时刻、颜色、大小、声音都和原来一样才用；不一样回 null，原样带、照实说
async function bare(folder,rel,x,J){const {m,d:q}=x,to=path.join(J.dir,String(++J.count)+'_净'+path.extname(m.abs).toLowerCase()),mp4=/\.(mp4|m4v|mov|3gp)$/i.test(to);if(q.index<0||!(m.duration>0))return null;
  const r=await run(['-hide_banner','-nostdin','-loglevel','error','-y','-dts_delta_threshold','1000000','-i',m.abs,'-map','0:'+q.index,'-map','0:a:0?','-c','copy','-sn','-dn','-map_metadata','-1','-map_chapters','-1',...(mp4?['-movflags','+faststart','-write_tmcd','0']:[]),to],{signal:J.signal});if(r.code!==0||!fs.existsSync(to))return null;
  const hit=inside.stat(folder,J.rel+'/'+path.basename(to)),n=hit&&await detail(hit.abs,J.signal);if(!n||n.index<0||n.tagged||['pix','codec','field','range','space','prim','trc'].some(k=>n[k]!==q[k])||await B.veiled(hit.abs))return null;
  let a={};try{a=await O.about(folder,hit.rel);}catch{}if(!!a.hasAudio!==!!m.hasAudio||a.dw!==m.dw||a.dh!==m.dh||a.alpha!==m.alpha||JSON.stringify(a.hdr)!==JSON.stringify(m.hdr)||Math.abs((a.duration||0)-(m.duration||0))>.05)return null;
  const [was,now]=[await stamps(m.abs,q,0,1e6,J.signal),await stamps(hit.abs,n,0,1e6,J.signal)];return was&&now&&was.length===now.length&&was.every((t,i)=>Math.abs(t-now[i])<=.001)?hit:null;}
// 图片、调色文件去掉看不见的字。本来就干净的回原来那份，拆不开的回 null
function plainOne(folder,rel,h,J){if(h.st.size>256<<20)return null;const raw=fs.readFileSync(h.abs),data=/\.cube$/i.test(rel)?C.cube(raw):C.image(raw);if(!data)return null;if(data.equals(raw))return h;
  const name=String(++J.count)+'_净'+path.extname(h.abs).toLowerCase();fs.writeFileSync(path.join(J.dir,name),data);return inside.stat(folder,J.rel+'/'+name);}

// ---- 数出来给人看的 ----
// 对方挪开、关掉就看得见底下的那几处
function covers(d){const out=[],K=SAY.kinds,add=(what,from,to)=>{if(to-from>1e-3)out.push({what,from,to});},pics=d.tracks.filter(t=>t.kind==='video'&&!t.hidden),under=(lane,c)=>pics.slice(0,lane).some(t=>t.clips.some(x=>!x.hidden&&x.start<c.start+c.duration-1e-3&&x.start+x.duration>c.start+1e-3));
  pics.forEach((t,lane)=>{for(const c of t.clips){if(c.hidden||c.adjust)continue;const end=c.start+c.duration;if((c.solid||media.kindOf(c.media)==='image')&&under(lane,c))add(c.solid?K.solid:K.over,c.start,end);if(c.solid)continue;
      if(c.crop)add(K.crop,c.start,end);if(c.mask)add(K.mask,c.start,end);if(c.blur>0||c.keys&&c.keys.blur)add(K.blur,c.start,end);
      for(const e of c.effects||[])if(/^(blur|blur-in|mosaic|pixelate)$/.test(e.kind)){const a=Math.max(c.start,c.start+(e.from||0));add(K.fx,a,e.len?Math.min(end,c.start+(e.from||0)+e.len):end);}}});
  const top=L.hidden(d);d.tracks.forEach((t,lane)=>{if(t.kind==='video'&&!t.hidden)for(const c of t.clips)if(!c.hidden&&!c.adjust)for(const o of top)if(o.lane>lane)add(K.under,Math.max(c.start,o.a),Math.min(c.start+c.duration,o.b));});
  return join(out,x=>x.what).map(x=>({what:x.what,from:r6(x.from),to:r6(x.to)}));}
function single(d){const pics=d.tracks.filter(t=>t.kind==='video').flatMap(t=>t.clips),end=M.duration(d);return pics.length===1&&!!pics[0].media&&media.kindOf(pics[0].media)==='video'&&!pics[0].freeze&&pics[0].start<.05&&pics[0].duration>=end-.05&&!d.tracks.some(t=>t.kind==='text'&&t.clips.some(c=>String(c.text||'').trim()));}
const fontsOf=d=>{const by=new Map();for(const t of d.tracks)if(t.kind==='text')for(const c of t.clips)if(c.font)by.set(c.font,(by.get(c.font)||0)+1);return [...by].map(([name,count])=>({name,count}));};
const lostOf=(folder,file)=>{const came=P.came(folder);return came&&(!came.timeline||came.timeline===file)&&Array.isArray(came.lost)?came.lost.filter(x=>x&&x.what):[];};
async function dims(folder,d){for(const rel of new Set(d.tracks.filter(mine).flatMap(t=>t.clips.map(c=>c.media).filter(Boolean)))){const m=d.media[rel];if(m&&m.width>0&&m.duration>0)continue;let i={};try{i=await O.about(folder,rel);}catch{}d.media[rel]={...(m||{}),kind:media.kindOf(rel)||'video',width:Math.round(i.dw||0),height:Math.round(i.dh||0),duration:i.duration||0,has_audio:!!i.hasAudio};}}
// 哪几份会把拍摄地点带出去：截过的、换过外壳的都去掉了，只剩拆不开的那几种
async function places(folder,S,W){const out=[];for(const w of W.list)if(w.whole&&W.info.get(w.rel).d.place&&!/\.(mp4|m4v|mov|3gp|mkv|webm)$/i.test(w.rel))out.push(base(w.rel));for(const rel of stills(folder,S.doc)){const h=post.fileAt(folder,post.clean(rel)||'');if(h&&!/\.cube$/i.test(rel)&&placed(h.abs)&&(h.st.size>256<<20||!C.image(fs.readFileSync(h.abs))))out.push(base(rel));}return [...new Set(out)];}
// 大约多大：截的按原片每秒多大估
const weigh=(folder,S,W)=>{let bytes=0,seconds=0;for(const w of W.list){const x=W.info.get(w.rel),long=Math.max(0,w.hi-w.lo);seconds+=long;bytes+=w.whole?x.size:w.g==='a'?long*32000:x.m.duration>0?Math.max(x.size/x.m.duration,60000)*long:x.size;}
  for(const rel of stills(folder,S.doc)){const h=post.fileAt(folder,post.clean(rel)||'');if(h)bytes+=h.st.size;}return {bytes:Math.round(bytes),seconds:r6(seconds)};};

const rowsOf=S=>S.held.map(x=>({...(x.id?{id:x.id}:{}),from:r6(x.from),to:r6(x.to),say:x.say}));
// 导出以前先看一眼：多大、几段是处理好的、哪几处换不上
async function plan(folder,o){const S=await ready(folder,o),d=S.doc;await dims(folder,d);const stuck=S.held.length>0,W=stuck?{list:[],info:new Map()}:await windows(folder,S,{...o,mode:'used'}),all=stuck?W:await windows(folder,S,{...o,mode:'whole'}),uniq=l=>[...new Set(l.map(x=>String(x||'').trim()).filter(Boolean))];
  return {name:S.name,single:single(d),used:weigh(folder,S,W),whole:{bytes:weigh(folder,S,all).bytes,places:await places(folder,S,all)},mended:S.n.mended,forced:S.forced.map(x=>({...x,from:r6(x.from),to:r6(x.to)})),held:rowsOf(S),mended_at:S.good.map(x=>({from:r6(x.from),to:r6(x.to)})),covers:covers(d),hidden:S.n.hidden,silent:S.n.silent,compounds:S.n.compounds,
    must_whole:W.list.filter(w=>w.must).map(w=>w.must),places:await places(folder,S,W),fonts:fontsOf(d),words:{episode:S.name,tracks:uniq(d.tracks.map(t=>t.name)),markers:uniq(d.markers.map(m=>m.label)),shots:uniq(d.tracks.flatMap(t=>t.clips.map(c=>c.shot)))},lost:lostOf(folder,S.file)};}

// ---- 装箱 ----
function version(){const read=f=>{try{return JSON.parse(fs.readFileSync(f,'utf8').replace(/^\uFEFF/,''));}catch{return {};}};return {app:String(read(path.join(__dirname,'..','package.json')).version||''),update:Number(read(path.join(__dirname,'..','..','更新状态.json')).seq)||0};}
// 用到的音效里要署名的（素材/音效/署名.txt：文件名、制表符、怎么署）。写进清单，对方打开以后再发出去，署名还在
function signed(folder,list){let text='';try{text=inside.readCapped(folder,'素材/音效/署名.txt',1<<20).text||'';}catch{}const by=new Map(text.split(/\r?\n/).map(l=>l.split('\t')).filter(x=>x.length>1&&x[1].trim()));
  return list.filter(x=>by.has(base(x.rel))).map(x=>({file:x.file,text:by.get(base(x.rel)).trim().slice(0,300)})).slice(0,200);}
function room(folder,need){let free=Infinity;try{const s=fs.statfsSync(folder);free=s.bavail*s.bsize;}catch{}if(free<need+(200<<20))throw fail('SPACE',SAY.space(mb(need+(200<<20)),mb(free)));}
// 上次半路被强关留下的：起它的程序已经不在了才删
function sweep(folder){for(const x of inside.list(folder,P.OUT)){if(!x.dir||!x.name.startsWith(DOING))continue;const dir=path.join(folder,...P.OUT.split('/'),x.name);let pid=0;try{pid=Number(fs.readFileSync(path.join(dir,'owner.txt'),'utf8'))||0;}catch{continue;}
    if(!pid||pid===process.pid)continue;try{process.kill(pid,0);continue;}catch(e){if(e.code==='EPERM')continue;}try{fs.rmSync(dir,{recursive:true,force:true});}catch{}}}

// 要遮、最后那一次却没做成的，用着上一次的、说不清是哪一版的：不拦，和导出视频时说一样的话（post-undone.cjs）
const lateOf=async(folder,d,member)=>L.say((await L.loose(folder,d).catch(()=>[])).filter(r=>['old','unsure','coverage','blind','bad'].includes(r.how)),member).map(plainly);
let busy=null;
async function pack(folder,o={}){if(busy)throw fail('BUSY',SAY.busy);const ctl=new AbortController(),out=()=>ctl.abort();if(o.signal){if(o.signal.aborted)ctl.abort();o.signal.addEventListener('abort',out,{once:true});}
  let done;busy={stop:out,over:new Promise(ok=>{done=ok;})};
  try{return await pack0(folder,{...o,signal:ctl.signal});}catch(e){if(ctl.signal.aborted)throw fail('STOPPED',SAY.stopped);if(e&&e.code==='ENOSPC')throw fail('SPACE',SAY.full);throw e;}
  finally{if(o.signal)o.signal.removeEventListener('abort',out);busy=null;done();}}
// 停下正在做的那一个，等它收拾完
async function stop(){const b=busy;if(!b)return false;b.stop();await b.over;return true;}

async function pack0(folder,o){const mode=o.mode==='whole'?'whole':'used',signal=o.signal,tick=o.onProgress||(()=>{});
  if(mode==='whole'&&o.window!==true)throw fail('WHOLE',SAY.wholeUser,{rows:[]});
  const S=await ready(folder,{...o,again:true}),d=S.doc;if(S.held.length)throw fail('HELD',[B.SAY.held,...S.held.slice(0,3).map(x=>x.say)].join('\n'),{rows:rowsOf(S)});
  if(!d.tracks.some(t=>t.clips.length))throw fail('EMPTY',SAY.empty);
  const late=await lateOf(folder,d,o.window!==true);await dims(folder,d);const notice=covers(d),alone=single(d),W=await windows(folder,S,{...o,mode}),musts=()=>W.list.filter(w=>w.must).map(w=>w.must),asked=()=>{if(musts().length&&o.window!==true&&!G.sentence(String(o.whole_ok||'')))throw fail('WHOLE',[SAY.whole,...musts().map(SAY.wholeRow)].join('\n'),{rows:musts()});};
  asked();const names=[],tags=[],size=weigh(folder,S,W);room(folder,size.bytes*(W.list.some(w=>!w.whole||W.info.get(w.rel).d.tagged)?2.2:1.05));
  sweep(folder);const rel=P.OUT+'/'+DOING+crypto.randomBytes(4).toString('hex'),dir=inside.target(folder,rel);fs.mkdirSync(dir,{recursive:true});const drop=()=>{try{fs.rmSync(dir,{recursive:true,force:true,maxRetries:3,retryDelay:100});}catch{}};process.on('exit',drop);let made='';
  try{fs.writeFileSync(path.join(dir,'owner.txt'),String(process.pid));const J={dir,rel,count:0,signal},ledger=[],media0=[],files=new Map(),cuts=W.list.filter(w=>!w.whole).length;let n=0,at=0;tick({step:'cut',done:0,total:cuts});
    const own=x=>{const h=post.fileAt(folder,post.clean(x)||'');if(!h)throw fail('READ',SAY.read(base(x)));return h;};
    const was=st=>({size:st.size,mtime:st.mtimeMs});   // 收回来的时候靠它认原来那份换过没有
    // 一个文件进包：起名、记账。内容一样的只放一份
    const put=async(hit,row)=>{const sha=await post.hash(folder,hit);stopIf(signal);if(!sha)throw fail('READ',SAY.read(base(row.rel)));const same=files.get(sha);if(same&&same.row.rel===row.rel&&same.row.at===row.at)return same.name;
      // 后缀照里面真正的内容起：写错后缀的（其实是 mkv 却叫 mp4）照原样写进去，外壳不收，对方也未必打得开
      const was0=path.extname(hit.abs).slice(1).toLowerCase(),what=x=>x==='cube'?'cube':media.kindOf('x.'+x),right=await box().guess(hit.abs),ext=right.includes(was0)?was0:right.find(x=>what(x)===what(was0));if(!ext)throw fail('READ',SAY.read(base(row.rel)));
      const name=P.mediaName(++n,sha,ext),kind=what(ext);ledger.push({file:name,abs:hit.abs,rel:row.rel,from:row.at,to:row.to,picture:row.picture,sound:row.sound,whole:row.whole,...(row.clean?{clean:true}:{})});
      media0.push({file:name,sha256:sha,size:hit.st.size,kind,rel:row.rel,at:row.at,long:row.to-row.at,whole:row.whole,picture:row.picture,sound:row.sound,abs:hit.abs,in:hit.rel,was:was(own(row.rel).st)});files.set(sha,{name,row});return name;};
    const curves=new Map();
    for(const w of [...W.list]){stopIf(signal);const x=W.info.get(w.rel);let got=null,name;
      if(!w.whole){got=await snip(folder,w,x,J);if(!got){if(x.any)throw fail('HELD',SAY.cut(base(w.rel)),{rows:[]});
          Object.assign(w,{whole:true,must:{name:base(w.rel),bytes:x.size,why:SAY.why.stamp,extra:[[0,r6(w.lo)],[r6(w.hi),r6(x.m.duration||w.hi)]].filter(([a,b])=>b-a>.05)}});asked();}
        tick({step:'cut',done:++at,total:cuts});}
      if(got){const hit=inside.stat(folder,rel+'/'+path.basename(got.abs));name=await put(hit,{rel:w.rel,at:got.at,to:got.to,picture:w.g!=='a',sound:w.g!=='v',whole:false});}
      else{const pure=x.d.tagged?await bare(folder,w.rel,x,J):null;if(x.d.tagged&&!pure)(x.d.place?names:tags).push(base(w.rel));
        name=await put(pure||own(w.rel),{rel:w.rel,at:0,to:x.m.duration||0,picture:media.kindOf(w.rel)==='video'&&x.d.index>=0,sound:!!x.m.hasAudio,whole:!pure});}
      for(const c of w.clips){if(c.speed_curve){const k=(c.group||'')+'|'+c.speed_curve.count;(curves.get(k)||curves.set(k,new Set()).get(k)).add(name);}c.media=name;if(got)c.in=r6(Math.max(0,c.in-got.at));}}
    const plain=new Map();for(const x of stills(folder,d)){const h=own(x),pure=plainOne(folder,x,h,J);if(!pure)(placed(h.abs)?names:tags).push(base(x));
      plain.set(x,await put(pure||h,{rel:x,at:0,to:0,picture:!/\.cube$/i.test(x),sound:false,whole:!pure||pure===h,clean:!!pure&&pure!==h}));}
    for(const t of d.tracks)for(const c of t.clips){if(plain.has(c.media))c.media=plain.get(c.media);if(c.lut)c.lut=plain.get(c.lut);
      if(c.speed_curve&&(curves.get((c.group||'')+'|'+c.speed_curve.count)||{size:0}).size>1)delete c.speed_curve;}
    for(const t of d.tracks)for(const c of t.clips)if(c.speed_curve&&S.split.has(curveOf(t,c)))delete c.speed_curve;   // 变速组里有一段切开了：整组不再当一条曲线调
    if(d.canvas.fill&&d.canvas.fill.media)d.canvas.fill={...d.canvas.fill,media:plain.get(d.canvas.fill.media)};
    // 时间线：只留对方用得着的。截开的几段各起一个新编号
    const doc=M.normalize({...d,media:{}}).doc,ids=new Set(doc.tracks.flatMap(t=>t.clips.map(c=>String(c.id))));for(const t of doc.tracks)for(const c of t.clips){for(const k of ['shot_source','compound','post_off'])delete c[k];if(String(c.id).includes('~')){const id=String(c.id).split('~')[0];c.id=ids.has(id)?M.uid(t.kind[0]):id;ids.add(c.id);}}
    for(const x of media0){if(x.kind==='cube')continue;let m={};try{m=await O.about(folder,x.in);}catch{}doc.media[x.file]={kind:x.kind,width:Math.round(m.dw||0),height:Math.round(m.dh||0),duration:x.kind==='image'?0:m.duration||0,has_audio:!!m.hasAudio};}
    for(const k of ['changes','updated_by','last_edit','source','post_off','saved_presets','card_defaults'])delete doc[k];
    const came=P.came(folder),fresh=!came||came.timeline&&came.timeline!==S.file?null:came,back=P.trips(folder).filter(t=>t.way==='in'&&t.timeline===S.file).pop(),from=back&&(!fresh||(back.at||0)>(fresh.at||0))?back.export:fresh?fresh.export:null;
    const episode=P.episodeOf(folder,S.file,S.doc),id=P.newId(),timeline=P.TIMELINES+'/'+S.name+'.json',lost=lostOf(folder,S.file);doc.episode_id=episode;doc.updated_at='';
    // 对方发来的素材再发出去：写明是他那一次的哪个文件、从第几秒起，他收回去时换回自己手里没压过的那一份。打开来的项目、收回来的那几份都算
    // 收到以后又在别的软件里改过的不写：写了，他那边会当成没动过，把改的换掉
    const theirs=P.trips(folder).filter(t=>t.way==='in').reverse(),print=async x=>x.whole?x.sha256:await post.hash(folder,own(x.rel)),kept=async(x,y)=>y.whole===false?!!y.was&&y.was.size===x.was.size&&Math.abs((y.was.mtime||0)-x.was.mtime)<2:await print(x)===y.sha256;
    const origin=async x=>{for(const y of came&&came.media||[])if(y&&y.file===x.rel)return await print(x)===y.sha256?{origin:{export:came.export,file:x.rel,at:r6(x.at)}}:{};
      for(const t of theirs)for(const y of Array.isArray(t.media)?t.media:[])if(y&&y.rel===x.rel&&y.at>=0&&x.at>=y.at-1e-6&&x.at<y.at+Math.max(y.long||0,1e-3)&&await kept(x,y))return {origin:{export:t.export,file:y.file,at:r6(Math.max(0,x.at-y.at))}};return {};};
    const listed=[];for(const x of media0)listed.push({file:x.file,sha256:x.sha256,size:x.size,kind:x.kind,...await origin(x)});const thanks=signed(folder,media0);
    const manifest={format:P.FORMAT,version:P.VERSION,min_reader:P.MIN_READER,made_by:version(),episode,export:id,base:from,name:S.name,timeline,canvas:{width:doc.canvas.width,height:doc.canvas.height,fps:doc.canvas.fps},duration:r6(M.duration(doc)),mode,
      media:listed,...(thanks.length?{credits:thanks}:{}),fonts:fontsOf(doc),notes:{...S.n},lost};
    const parts=[{name:P.MANIFEST,data:Buffer.from(JSON.stringify(manifest,null,1))},{name:P.README,data:Buffer.from('\uFEFF'+SAY.readme(S.name,[...new Set(thanks.map(x=>x.text))]))},{name:timeline,data:Buffer.from(JSON.stringify(doc))},...media0.map(x=>({name:x.file,file:x.abs}))];
    // 时间线里指到的、箱子里装的、账上记的，三样要一模一样；再照现在的「不许带」重新算一遍，做的时候用户又点过、又做过的也算
    const known=new Set(media0.map(x=>x.file));for(const t of doc.tracks)for(const c of t.clips)for(const x of [c.media,c.lut])if(x&&!known.has(x))throw B.held(B.SAY.stranger(base(x)));
    const last=await B.bans(folder,{doc:S.raw}),odd=[];for(const x of new Set(media0.map(x=>x.rel)))if(await B.strange(last,x))odd.push(base(x));
    await B.audit(folder,last,ledger,parts.map(x=>x.name).filter(x=>![P.MANIFEST,P.README,timeline].includes(x)));stopIf(signal);
    room(folder,media0.reduce((a,x)=>a+x.size,0));let to=P.OUT+'/'+S.name+P.EXT;for(let i=2;fs.existsSync(inside.target(folder,to));i++)to=P.OUT+'/'+S.name+'_'+i+P.EXT;
    const file=inside.target(folder,to);await box().write(file,parts,{signal,onProgress:(a,b)=>tick({step:'write',done:a,total:b})});made=file;
    const hit=post.fileAt(folder,to),sha=hit&&await post.hash(folder,hit);if(!sha)throw fail('READ',SAY.read(base(to)));
    P.record(folder,{way:'out',episode,export:id,base:from,at:Date.now(),timeline:S.file,content:P.contentKey(S.raw),media:media0.map(x=>({file:x.file,sha256:x.sha256,size:x.size,rel:x.rel,at:r6(x.at),long:r6(x.long),whole:x.whole,sound:x.sound,picture:x.picture,was:x.was}))});made='';
    const c=[...new Set(notice.map(x=>x.what))].map(what=>SAY.covers(what,notice.filter(x=>x.what===what).map(x=>`第 ${sec(x.from)} 秒到 ${sec(x.to)} 秒`).join('、')));
    return {file:to,size:hit.st.size,sha256:sha,manifest,said:[...(alone?[SAY.single]:[]),...(S.n.mended?[SAY.mended(S.n.mended)]:[]),...S.forced.map(SAY.forced),...S.said,...late,...(odd.length?[SAY.strange(odd)]:[]),...c,...(S.n.hidden?[SAY.hidden(S.n.hidden)]:[]),...(S.n.silent&&!o.silent?[SAY.silent(S.n.silent)]:[]),...(S.n.compounds?[SAY.compounds(S.n.compounds)]:[]),
      ...musts().map(SAY.wholeRow),...(names.length?[SAY.places([...new Set(names)])]:[]),...(tags.length?[SAY.tags([...new Set(tags)])]:[]),...(mode==='used'&&o.margin!==0&&cuts?[SAY.margin]:[]),...(hit.st.size>30<<20?[SAY.size(mb(hit.st.size))]:[])]};
  }finally{process.off('exit',drop);drop();if(made)try{fs.rmSync(made,{force:true});}catch{}}}

// ---- 软件自己的程序带 --creator-cut-project 起来，只做一件，不开窗口 ----
// 请求：{op, folder, file, hash, …, result 结果写哪, stop 停的时候放一个文件在这儿}。inspect、take 的 file 是那个 .viola 的完整路径
async function start(){let req=null,r=null;try{req=JSON.parse(fs.readFileSync(process.env.CREATOR_CUT_PROJECT,'utf8').replace(/^\uFEFF/,''));if(!req||typeof req.result!=='string')return 2;}catch{return 2;}
  const {op,folder,result,stop:mark,...o}=req,ctl=new AbortController(),watch=mark?setInterval(()=>{if(fs.existsSync(mark))ctl.abort();},300):null;o.signal=ctl.signal;delete o.window;   // 这一路来的都是成员替人发，不能当成用户自己点的
  try{const dir=String(folder||''),file=String(o.file||'');
    if(op==='plan')r=await plan(dir,o);else if(op==='pack')r=await pack(dir,o);else if(op==='inspect')r=await require('../open-project.cjs').look(file);else if(op==='take')r=await require('./project-take.cjs').take(dir,file,{signal:ctl.signal});else throw fail('OP','不认识的操作。');r={ok:true,...r};}
  catch(e){r={error:String(e&&e.message||e).slice(0,4000),code:e&&e.code||'',...(e&&e.rows?{rows:e.rows}:{})};}finally{if(watch)clearInterval(watch);}
  try{fs.writeFileSync(result+'.tmp',JSON.stringify(r));fs.renameSync(result+'.tmp',result);}catch{return 2;}return 0;}
module.exports={_late:lateOf,plan,pack,stop,start,busy:()=>!!busy,covers,single,SAY,_windows:windows,_ready:ready};
if(require.main===module)start().then(c=>process.exit(c),()=>process.exit(1));
