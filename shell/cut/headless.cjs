// 核心那边的插件出片（plugins/cut 的 cut export）：软件自己的程序带 --creator-cut-export 起来时只走这里（main.cjs 第一件事就分出来）。
// 不开主窗口、不抢「只开一个」的锁，用户开着软件时也能导；Chromium 自己的用户目录放在请求旁边（插件的草稿区里），不碰用户开着的那一份。
// 读项目里的时间线文件，照剪辑页的做法 flatten（后期修好的段、倒放副本都算上），用一个不显示的窗口照剪辑页的画法把字画成透明图，
// 再交给 export.cjs：和用户在剪辑页点导出是同一个导出器、同一套算式。
// 请求和结果都是 JSON 文件，请求的路径在环境变量 CREATOR_CUT_REQUEST 里（路径带中文、空格都不经命令行转一道）；结果文件边做边写进度，做完写结果，然后退出。
'use strict';
const fs=require('node:fs');const path=require('node:path');

// 结果先写旁边的临时文件再换名：插件随时来读，读到的总是一份完整的。Windows 上插件正读着 result.json 的那一下换名会失败，
// 就隔 0.1 秒再换（最后那一下多试几次）；还是没换成，临时文件留着，插件也认它（plugins/cut/main.py 的 final）
const pause=ms=>Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,ms);
let lastProgress=Date.now(),lastSeen='';
function writer(file){return (o,tries=3)=>{const tmp=file+'.'+process.pid+'.tmp';
  const seen=[o.state,o.stage,o.percent,o.done].join('|');if(seen!==lastSeen){lastSeen=seen;lastProgress=Date.now();}   // 进度真的往前走了才算（同一个百分比反复写不算）
  try{fs.writeFileSync(tmp,JSON.stringify({...o,pid:process.pid,at:Date.now()}));}catch{return false;}
  for(let i=0;i<tries;i++){try{fs.renameSync(tmp,file);return true;}catch{pause(100);}}
  return false;};}
let giveUp=null;    // 成片已经放好、正在量的时候有值：叫它就停下正在读成片的，照没量成写结果
let halted=false;   // 要停了：不再起新的一版、新的一趟
const NO_COPY='没能另存一份来量',SWAPPED='量的记录和现在这条成片对不上';
const STALL=15*60*1000;   // 比 clock.cjs 查一份素材最多等的长。这么久进度一点没往前走就当卡死了：停下自己起的 ffmpeg 和倒放，照实写没出成，退出
// 苹果笔记本合上盖子就睡，出片跟着停，醒来钟已经走了几十分钟：那一段不是卡死，不能一醒就把出到一半的片子停掉。
// 每 30 秒看一次的这一下晚了多少，就是睡了多久，从「多久没进度」里扣掉。别的系统照旧
const LOOK=30000,asleep=(now,was,mac=process.platform==='darwin')=>mac&&now-was>2*LOOK?now-was-LOOK:0;

function checkRequest(req,file){
  if(req.variants===undefined&&req.ranges===undefined)return null;
  const guard=require('./export-options.cjs').boundary(req.folder);
  const box=path.dirname(file);
  guard.scratch(file);
  if(!/^[a-f0-9]{8}$/.test(path.basename(box))||path.basename(path.dirname(box))!=='cut'||
     file!==path.join(box,'request.json'))throw Error('未核。请从项目重新导出。');
  for(const [key,name] of Object.entries({doc:'timeline.json',result:'result.json',stop:'stop.txt',profile:'profile'})){
    if(req[key]!==path.join(box,name))throw Error('未核。导出记录路径不符，请重新导出。');
    guard.scratch(req[key],key!=='doc');
  }
  if(fs.existsSync(req.profile))throw Error('未核。请重新导出。');
  return guard;
}

// 苹果上每起一次软件的程序，程序坞里都会多跳出一个图标，还可能把用户正在用的窗口抢到后面。后台出片、画字的这几个只在后面干活，不进程序坞
function behind(app){if(process.platform==='darwin')try{app.setActivationPolicy('accessory');}catch{}}
function start(){
  const {app,BrowserWindow}=require('electron');
  behind(app);
  let req=null;try{req=JSON.parse(fs.readFileSync(process.env.CREATOR_CUT_REQUEST||'','utf8').replace(/^﻿/,''));}catch(e){process.stderr.write('读不了出片请求：'+(e&&e.message)+'\n');app.exit(2);return;}
  let guard;
  try{guard=checkRequest(req,process.env.CREATOR_CUT_REQUEST);}catch{app.exit(2);return;}
  const record=writer(String(req.result||path.join(path.dirname(process.env.CREATOR_CUT_REQUEST),'result.json')));
  const write=(...args)=>{
    if(guard)try{guard.scratch(req.result,true);guard.scratch(req.result+'.'+process.pid+'.tmp',true);}catch{return false;}
    return record(...args);
  };
  app.setPath('userData',String(req.profile||path.join(path.dirname(process.env.CREATOR_CUT_REQUEST),'profile')));
  require('../quiet.cjs').quiet(app,{always:true});
  require('../tally.cjs').start({app,source:'export'});   // 匿名用量统计：AI 导出在这个进程里，成没成记一笔（tally.cjs），由桥接或窗口发
  app.on('window-all-closed',()=>{});   // 画字的窗口关了不等于做完了
  write({state:'starting'});
  let ending=false;
  const end=(r,code)=>{if(ending)return;ending=true;halted=true;require('../tally.cjs').unmade(r);const X=require('./export.cjs');const stops=[X.stopAll(),require('./reverse.cjs').stopAll(),X.stopReads(true)].map(p=>Promise.resolve(p).catch(()=>{}));
    // 最多等 LIMIT.quitMs（20 秒，比插件等它收拾的 GRACE 短）。起过的 ffmpeg 没全退就不写「已停止」：插件那边看不到停好的结果，会照进程的样子说没核实，它还会把这棵进程树结束掉
    Promise.race([Promise.all(stops).then(x=>x[2]!==false),new Promise(ok=>setTimeout(()=>ok(false),X.LIMIT.quitMs))]).then(quit=>{X.dropCopies();if(quit||r.state!=='stopped')write(r,50);app.exit(code);});};
  let looked=Date.now();
  const watch=setInterval(()=>{const now=Date.now();lastProgress+=asleep(now,looked);looked=now;if(Date.now()-lastProgress>STALL){
    if(giveUp){giveUp();lastProgress=Date.now();return;}   // 成片已经在了，不能再判成没出成
    clearInterval(watch);end({state:'failed',ok:false,why:'出片卡住了，15 分钟一点进展都没有，停下了，没有导出完。'},1);}},LOOK);
  // 插件要停这次出片时先在请求旁边放一个 stop 文件：这边自己停掉 ffmpeg、删掉 导出/ 里的临时文件夹、写结果再退出；插件等不到才强行结束（plugins/cut/main.py 的 stop）
  const stopFile=req.stop?String(req.stop):'';
  const asked=setInterval(()=>{if(stopFile&&fs.existsSync(stopFile)){clearInterval(asked);clearInterval(watch);end({state:'stopped',ok:false,why:'出片被停下了。'},1);}},300);
  app.whenReady().then(()=>run(req,write,BrowserWindow)).then(r=>{clearInterval(watch);clearInterval(asked);if(ending)return;ending=true;require('../tally.cjs').unmade(r);write(r,50);app.exit(r.ok?0:1);},
    e=>{clearInterval(watch);clearInterval(asked);end({state:'failed',ok:false,why:guard?'未核。'+String(e?.message||'请检查本次导出记录。'):'出片的程序自己出了错，没有导出完。',detail:String(e&&e.stack||e).slice(0,1500)},1);});
}

// 文字画成透明图：和剪辑页导出（export-ui.js 的 textImages）同一个画法、同样挑哪些字
// 时间线上没有要画的字（文字轨都没有看得见的字）就不开窗口：省一个画字的进程
const M=require('./model.js');
const hasTexts=flat=>flat.tracks.some(t=>t.kind==='text'&&!t.hidden&&t.clips.some(c=>c.text&&!c.hidden));
// 画幅只收 2 到 16384 的整数：它要拼进给画字窗口执行的那一句，不是数就不画
const checkedSize=(W,H)=>{const w=Number(W),h=Number(H);
  if(!Number.isInteger(w)||!Number.isInteger(h)||w<2||h<2||w>16384||h>16384)throw Error('画幅不对（'+String(W).slice(0,20)+'×'+String(H).slice(0,20)+'），没有画字。');
  return [w,h];};
async function drawTexts(BrowserWindow,flat,W,H,opts){
  flat=M.exportTexts(flat,opts);
  if(!hasTexts(flat))return [];
  const [w,h]=checkedSize(W,H);
  const win=new BrowserWindow({show:false,width:320,height:240,webPreferences:{sandbox:true,contextIsolation:true,nodeIntegration:false,backgroundThrottling:false}});
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}));   // 画字的页不开新窗口、不跳到别的页
  win.webContents.on('will-navigate',e=>e.preventDefault());win.webContents.on('will-redirect',e=>e.preventDefault());
  const gone=new Promise((_,no)=>{win.webContents.once('render-process-gone',(e,d)=>no(Error('画字的窗口没了（'+(d&&d.reason)+'）')));
    setTimeout(()=>no(Error('画字画了 5 分钟还没画完')),5*60*1000).unref();});
  try{await Promise.race([win.loadFile(path.join(__dirname,'headless.html')),gone]);
    // 苹果：点名的字体这台电脑上没有时，系统按网页的语言挑顶上的字体。剪辑页写的是中文，这一页没写，不补上汉字可能换成日文字形，和预览不一样
    if(process.platform==='darwin')await win.webContents.executeJavaScript("document.documentElement.lang='zh-CN';0");
    const got=await Promise.race([win.webContents.executeJavaScript(`cutTexts(${JSON.stringify(flat)},${w},${h})`),gone]);
    return (Array.isArray(got)?got:[]).map(t=>({id:t.id,png:new Uint8Array(Buffer.from(String(t.png||''),'base64')),scale:t.scale}));}
  finally{if(!win.isDestroyed())win.destroy();}}

async function run(req,write,BrowserWindow){
  const store=require('./store.cjs'),exporter=require('./export.cjs');
  const folder=String(req.folder||''),file=String(req.file||'');
  const changed=req.ranges!==undefined;
  const strict=req.variants!==undefined||changed;
  const guard=strict?require('./export-options.cjs').boundary(folder):null;
  const cancelled=()=>!!(req.stop&&fs.existsSync(req.stop));
  if(strict){
    if(req.also?.length||req.without?.length||req.sound||req.replace||changed&&req.variants!==undefined||
       changed!==!!req.draft||!changed&&(req.start!=null||req.end!=null))
      throw Error('未核。请单独使用 --variants 或 --draft --changed。');
    guard.scratch(req.doc);
    if(changed){
      if(req.draft!==path.join(path.dirname(req.doc),'试看')||!Array.isArray(req.ranges)||!req.ranges.length)
        throw Error('未核。缺少改动范围或草稿目录。');
      fs.mkdirSync(req.draft);
    }else require('./export-options.cjs').variants(req);
  }
  // 插件另存的那一份（req.doc）就是出片用的这一版：出片途中别的成员接着改时间线，成片、另存的时间线、字幕文件三样对得上
  // 曲线名、曲线的一截、关键帧个数写错的（model.js 读文件时记进 dropped，和剪辑页打开时报的是同一批）：照实拒绝，不悄悄当成匀速出片
  const wrong=list=>(list||[]).filter(s=>/认不出|不对|不是 2、3、5/.test(s));
  const refuse=list=>Error('时间线里有写错的地方，没有开始出片（写错的曲线不会被悄悄当成匀速）：'+list.slice(0,10).join('；')+(list.length>10?` 等 ${list.length} 处`:'')+'。照 cut format 里关键帧和淡入淡出那几节改好再出片。');
  let doc;try{if(req.doc){const raw=JSON.parse(fs.readFileSync(String(req.doc),'utf8').replace(/^﻿/,''));if(!store.isTimeline(raw))throw Error('这个文件不是能读的时间线（少了格式标记或轨道）。');
      const n=M.normalize(raw),bad=wrong(n.dropped);if(bad.length)throw refuse(bad);doc=n.doc;}
    else{const r=store.open(folder,file);if(r.problems&&r.problems.length)throw refuse(r.problems);doc=r.doc;}}catch(e){return {state:'failed',ok:false,why:String(e&&e.message||e)};}
  // 文件里要倒放、还没有副本的段：照剪辑页做副本（先用显卡编码，都用不了自动改用处理器），记进这一次的内存；剪辑页打开时认得出副本已经在了
  if(guard){
    for(const t of doc.tracks)for(const c of t.clips)if(c.media)guard.source(c.media);
    if(changed){
      let prev=-1;
      for(const pair of req.ranges){
        if(!Array.isArray(pair)||pair.length!==2||!pair.every(Number.isFinite)||pair[0]<0||
           pair[0]<=prev||pair[0]>=pair[1]||pair[1]>M.duration(doc)+M.EPS||
           pair[0]===0&&pair[1]>=M.duration(doc)-M.EPS)throw Error('未核。改动区间不对，请手动选择试看范围。');
        prev=pair[1];
      }
    }
  }
  exporter.sweepCopies();   // 以前哪次没删掉的副本
  let posts=[];try{posts=((await require('./post.cjs').scan(folder))||{}).pieces||[];}
  catch(e){if(strict)throw Error('未核。后期记录读取失败，请检查后期目录。');}
  const spans=changed?req.ranges:[[req.start,req.end]];
  const selected=pending=>{const preview=M.flatten(doc,{posts}),rels=new Set();
    for(const [from,to] of spans)for(const rel of exporter.usedMedia(preview,false,{from,to,sound:req.sound,fps:req.fps},pending))rels.add(rel);
    return rels;};
  const pending=new Set();
  let rels=selected(pending);
  const needs=pending.size?M.reverseNeeds(doc,posts,pending):[];
  if(strict&&needs.length)throw Error('未核。请先在剪辑页做好倒放副本，再导出。');
  if(needs.length){const reverse=require('./reverse.cjs'),failed=new Map();let i=0,none=false;
    for(const w of needs){write({state:'reverse',done:i++,total:needs.length});let r;
      try{r=await reverse.make(folder,{media:w.media,from:w.from,len:w.len,lim:w.lim});}
      catch(e){failed.set(M.needKey(w),String(e&&e.message||e));none=none||e?.code==='NOENC';continue;}   // 一份做不成，别的照做
      const m=doc.media[w.media]||(doc.media[w.media]={kind:'video',width:0,height:0,duration:0,has_audio:true});
      M.keepReversed(m,r,w);}
    // 没做成的：以前倒好的一份不能悄悄顶上，交给出片前那一道，先退给成员一次，它写了原因才用原片照出。以前那份也没有的，出不了
    if(failed.size){const first=[...failed.values()][0],raw=M.rawInstead(doc,posts,w=>(failed.get(M.needKey(w))||first).split('。')[0],pending);
      if(!raw)return {state:'failed',ok:false,why:'倒放副本没做成：'+first,noEncoder:none};doc=raw;}
    rels=selected();}
  const dur={},clear=new Set();   // clear：带透明的素材
  for(const rel of rels){if(guard)guard.source(rel);
    const m=await exporter.mediaInfo(folder,rel).catch(()=>null);dur[rel]=m?m.duration:0;if(exporter.seeThrough(m))clear.add(rel);}
  const flat=M.flatten(doc,{posts,mediaDur:rel=>dur[rel]||0});
  const sound=req.sound==='wav'||req.sound==='mp3'?req.sound:undefined;   // 只出声音（--audio）：不画字
  // 出一版：frame 是换画幅（插件的 --frame、--also，{width, height, fill}），字照那一版的画幅画
  const G=require('./post-guard.cjs');
  const ep=path.basename(file,'.json');
  const one=(frame,name,span)=>new Promise(async resolve=>{let rawKept=[],loose=[];   // rawKept：照成员写的原因用了没处理过的画面的那几处
    const stopped=()=>resolve({state:'stopped',ok:false,why:'出片被停下了。'});if(halted)return stopped();
    const size=frame?{width:frame.width,height:frame.height}:exporter.outSize(flat.canvas,req.height||undefined);
    const opts={...(req.variants!==undefined?{variants:req.variants}:{}),sound,frame:frame||undefined,name:String(name||req.name||doc.name||'成片'),height:req.height||undefined,fps:req.fps||undefined,quality:req.quality||'standard',format:req.format==='mov'?'mov':'mp4',
      allowCpu:req.allowCpu===true,loudness:typeof req.loudness==='number'?req.loudness:undefined,
      from:typeof req.start==="number"?req.start:undefined,to:typeof req.end==="number"?req.end:undefined,   // 只导一段（审片、预览用）
      still:req.still===true,bitrate:typeof req.bitrate==='number'?req.bitrate:undefined,codec:req.codec==='hevc'?'hevc':undefined,   // cut export --bitrate：画面每秒多少兆   // 快出片：漫画格不推拉（试看片默认；要快出成片时也用）
      draftDir:req.draft?String(req.draft):undefined,replace:req.replace===true,keep:Array.isArray(req.keep)?req.keep:[]};   // --replace；交给过用户的不盖   // 试看片放进草稿区（--draft）
    if(span)[opts.from,opts.to]=span;
    write({state:'texts'});let texts,encoder=null;   // encoder：引擎选定的编码器，写进进度，插件据此说「这一遍是处理器在出」
    try{texts=sound?[]:await drawTexts(BrowserWindow,flat,size.width,size.height,opts);}catch(e){resolve({state:'failed',ok:false,why:'画字没画成：'+String(e&&e.message||e)});return;}
    const send=(type,d)=>{if(type==='export-progress')write({state:'running',stage:d.stage,percent:d.percent,...(encoder?{encoder}:{})});
      else if(type==='export-done'){
        // 出完片自己量黑屏、静音、整体响度，对上时间线；量不成不影响成片，照实记下。要另外读的，读的是成片的副本（copyFilm），不占着成片
        write({state:'measuring'});const off=d.range?d.range.from:0,fps=d.fps?d.fps[0]/d.fps[1]:30,dur=d.frames/fps;const {abs,...rest}=d;
        // 量的数出片时已经顺手量好（d.raw，黑屏在编画面时量、静音和响度和画面同时量）；没有时才另外解码一遍成片来量
        const {raw,...out}=rest;const t1=Date.now();
        // 从这里起成片已经在了：量得怎么样都交。量不完就停下那个 ffmpeg、等它退，照没量成写
        const orLate=(work,lost)=>Promise.race([work,new Promise(ok=>{giveUp=()=>{giveUp=null;exporter.stopReads().then(()=>ok(lost));};})]);
        const lost=why=>({error:why,mostly_black:null,one_colour:null});
        const look=async()=>{
          const copy=raw&&sound?null:await orLate(exporter.copyFilm(abs,d.stamp),null);
          try{
            const got=raw?Promise.resolve().then(()=>({...exporter.judge(raw,flat,off,fps),during:raw.seconds,how:exporter.MEASURE}))
              :copy?exporter.inspect(copy.abs,flat,off,dur,fps,!!sound):Promise.resolve({error:NO_COPY});
            const measured=await orLate(got.catch(e=>({error:String(e&&e.message||e).slice(0,300)})),{error:'量得太久，没等它量完'}),took=()=>Math.round((Date.now()-t1)/100)/10;
            if(sound)return {...measured,seconds:took()};
            // 大部分是黑的（mostly_black）：另外读一遍来量，另外放；null 是没量成，它坏了不碰 measured 里别的。整幅一个颜色的（one_colour）借的是同一遍
            let beat=0;write({state:'measuring',done:0,total:d.frames});
            const step=n=>{if(Date.now()-beat>5000){beat=Date.now();write({state:'measuring',done:n,total:d.frames});}};
            const {segs,plain}=copy?await orLate(exporter.covered(copy.abs,d.frames,fps,step),{segs:null}):{segs:null};
            return {...measured,seconds:took(),mostly_black:exporter.mostlyBlack(segs,measured.black,flat,off,fps),one_colour:exporter.oneColour(plain,flat,off,fps,rel=>clear.has(rel))};
          }finally{if(copy)await copy.drop();}};
        // 量完再核一次：还在那里的得是刚放好的那个文件，不然量的不是它，不算数。format：2 是分两遍量、每版带 stamp 的写法，以前的记录没有它
        look().catch(e=>lost(String(e&&e.message||e).slice(0,300))).finally(()=>{giveUp=null;})
          .then(m=>exporter.sameFilm(d.stamp,exporter.stampOf(abs))?m:lost(SWAPPED)).then(measured=>{if(halted)return stopped();if(!req.draft)for(const x of [out,...(out.more||[])])G.note(folder,sound?'sound':'film',String(x.file||''),rawKept.map(x=>({...x,from:Math.round((x.from-off)*10)/10,to:Math.round((x.to-off)*10)/10})),ep,opts.from!=null||opts.to!=null);return resolve({state:'done',ok:true,...out,...(rawKept.length?{rawKept}:{}),...(loose.length?{loose}:{}),measured:{format:2,...measured}});});}
      else if(type==='export-failed')resolve({state:'failed',ok:false,why:d.why,detail:d.detail,encoder:d.encoder,exitCode:d.exitCode});
      else if(type==='export-stopped')resolve({state:'stopped',ok:false,why:'出片被停下了。'});};
    if(halted||strict&&cancelled())return stopped();
    // 出片前那一道（post-guard.cjs）：成员出的先退一次，它写了原因（--keep-raw）就照出，用了没处理过的是哪几秒记进结果
    // 再前面一道（clock.cjs）：用到了时刻往回跳过的 ts、mpg 里说不准的那一截，不出，写原因也不放行
    try{await require('./clock.cjs').check(folder,flat,{sound,from:opts.from,to:opts.to,step:(done,total)=>write({state:'texts',done,total})});rawKept=await G.check(folder,flat,{sound,from:opts.from,to:opts.to,member:{ep,why:req.keepRaw,trial:!!req.draft||opts.from!=null||opts.to!=null}});}
    catch(e){return resolve({state:'failed',ok:false,why:String(e&&e.message||e),held:e?.code==='HELD'});}
    // 遮过的几秒这次没带着、用户又没点过「用」的：只说一声，照出
    loose=await require('./post-loose.cjs').tell(folder,flat,{sound,from:opts.from,to:opts.to},true);
    if(halted)return stopped();
    exporter.handle('export-start',{doc:flat,opts,texts},{folder,send,changed,cancelled,guarded:true,job:path.basename(path.dirname(String(req.result||'')))}).then(r=>{encoder=r&&r.encoder||null;})
      .catch(e=>resolve({state:'failed',ok:false,why:String(e&&e.message||e),noEncoder:!!(e&&e.noEncoder),noProbe:e?.code==='NOPROBE',noAv1:e?.code==='NOAV1',held:e?.code==='HELD',busy:!!(e&&e.busy),encoders:e?.encoders}));});
  if(changed){
    const drafts=[];
    for(const span of req.ranges){
      const r=await one(req.frame||null,req.name.slice(0,60)+'_'+(drafts.length+1),span);
      if(!r.ok)return r;
      drafts.push(r);
    }
    return {...drafts[0],more:drafts.slice(1)};
  }
  const main=await one(req.frame||null,req.name);
  // 一条命令出几版（--also）：第一版出成了再一版版出，各版的结果放进 more
  if(main.ok&&Array.isArray(req.also)&&req.also.length){main.more=[];for(const v of req.also){const r=await one(v.frame||null,v.name);main.more.push(r);if(r.state==='stopped')break;}}
  if(req.variants&&main.ok&&[main,...(main.more||[])].map(v=>v.variant).join()!==req.variants.join())
    return {state:'failed',ok:false,why:'未核。版本不齐，请检查导出器是否已更新。'};
  return main;
}

module.exports={start,run,writer,checkedSize,drawTexts,behind,asleep};
