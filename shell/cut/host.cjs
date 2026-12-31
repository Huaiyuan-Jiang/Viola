// 时间线页的主进程入口：main.cjs 只调一次 register()。页面经 window.creator.cut(操作, 参数) 调到这里。
// 每个操作都带页面当时的项目文件夹，和现在打开的不一样就不做（不会存到别的项目里去）。存盘一次只做一件，不会两次写撞在一起。
const fs=require('node:fs');const path=require('node:path');const store=require('./store.cjs');const media=require('./media.cjs');const inside=require('./../inside.cjs');
// 导出（export.cjs）和读后期成品（post.cjs）用到才加载；文件不在当没装，文件在但写坏了照实报错
const load=name=>{try{return require(name);}catch(e){if(e&&e.code==='MODULE_NOT_FOUND'&&String(e.message).includes(name.slice(2)))return null;throw e;}};
let exporter=null;
const guard=require('../files/guard.cjs');const {plain}=require('../ipc-errors.cjs');
// 成片写入和旧版归档都可以不改时间线。平时只看这几个目录，变了才重列项目素材。
function outputStamp(folder){
  return JSON.stringify(['导出','导出/旧版','成片','成片/旧版'].map(rel=>{
    const st=guard.resolve(folder,rel)?.st;
    return st?.isDirectory()?[st.ino,st.mtimeMs,st.ctimeMs]:null;
  }));
}
// 页面放的素材：项目里真有的文件。有两个名字的（硬链接，剪映草稿、接进来的片源常这样）也认：放片（media.cjs 的 serve）和整条导出本来就读它，这几处不认只会让预览对不准；
// 中间哪一层是链接、指到项目外面的，guard.resolve 照旧不认
const readable=(f,rel)=>{const hit=guard.resolve(f,rel);return !!hit&&hit.st.isFile();};
// 放不出来的是不是根本读不到：文件不在了回 gone，在、却是指到项目外面的链接回 link，读得到回 null
function unread(f,rel){if(media.stampOf(f,rel))return null;const p=inside.parts(rel);if(!p)return 'link';let at=f;for(const seg of p){at=path.join(at,seg);let st;try{st=fs.lstatSync(at);}catch{return 'gone';}if(st.isSymbolicLink())return fs.existsSync(at)?'link':'gone';}return 'link';}
// 设置里「预览用小份副本」开没开（prefs.cjs 的 cutProxy）。不在 Electron 里跑（测试）时当关着
function proxyOn(){try{const {app}=require('electron');return !!(app&&app.getPath)&&require('../prefs.cjs').get(app.getPath('userData'),'cutProxy')===true;}catch{return false;}}
function register({onProject,protocol,showing,checking,preset,handoff,earlier,review,cutStatus,writeTimeline,fullScreen}){
  protocol.handle('creator-cut',req=>media.serve(showing(),req));
  // 小图条、波形存盘放用户目录的 cut-cache，小份副本放 cut-proxy（media.cjs）；不在 Electron 里跑（测试）时没有这个目录，就只放内存、不转副本
  try{const {app}=require('electron');if(app&&app.getPath)media.setCacheDir(app.getPath('userData'));}catch{}
  let chain=Promise.resolve(),lastProject=null;
  const backups=new Map();
  const serial=fn=>{const job=chain.then(fn);chain=job.catch(()=>{});return job;};
  const lsAny=(f,rel)=>rel?inside.list(f,rel):require('node:fs').readdirSync(require('node:fs').realpathSync.native(f),{withFileTypes:true}).map(d=>({name:d.name,dir:d.isDirectory(),file:d.isFile()}));
  // 导出小薇工程文件（project-pack.cjs）：project-plan 先看一眼，project-pack 做，project-stop 停。一次只做一件；换了项目、关窗口就停下，做到一半的它自己收走。
  // 没做成的不抛，回 {error, code, rows}：抛过去页面只收得到一句话
  // 收回改好的工程（project-take.cjs）：project-look-back 先看是哪一集，project-take 收。页面只给一次性的号，路径在 open-project.cjs 那里换
  let packer=null,looking=null,taking=null,ended=null;
  const endProject=()=>{if(looking)looking.abort();if(taking)taking.ctl.abort();return ended=Promise.all([packer&&packer.stop(),taking&&taking.over]).then(l=>l.some(Boolean),()=>false);};
  // 系统和程序自己报的错（英文、带本机路径）不给用户看，换成能看懂的一句，原话只进日志；软件自己说的话照原样
  const unmade=x=>{if(!(x&&x.name==='Error'&&plain(x)===x)){console.error('工程文件：',x);x=require('./project-file.cjs').plainError(x);}
    return {error:x.message,code:x.code||'',...(x.rows?{rows:x.rows}:{})};};
  async function takeBack(f,op,o,e){const T=load('./project-take.cjs'),opener=load('../open-project.cjs');if(!T||!opener)throw Error('收回小薇工程还没装好。');await ended;
    const file=opener.pathOf(String(o.id||''));if(!file)return {error:'刚才选的文件已经过期了，请重新选一次。',code:'EXPIRED'};if(taking)return {error:'上一份还在收，等它做完再来。',code:'BUSY'};
    if(op==='project-look-back')return T.look(f,file).catch(unmade);
    let done;const mine=taking={ctl:new AbortController(),over:new Promise(ok=>{done=ok;})};
    try{return await T.take(f,file,{signal:mine.ctl.signal,onProgress:(p,all)=>{if(!e.sender.isDestroyed())e.sender.send('creator:cut-event','project-progress',p&&typeof p==='object'?p:{done:p,total:all},f);}});}
    catch(x){return unmade(x);}finally{taking=null;done(true);}}
  async function project(f,op,o,e){packer=packer||load('./project-pack.cjs');if(!packer)throw Error('导出小薇工程还没装好。');await ended;
    if(!/^[a-f0-9]{40}$/.test(String(o.hash)))throw Error('请先存好这一集，再导出。');
    const opts={file:String(o.file||''),hash:String(o.hash),mode:o.mode==='whole'?'whole':'used',margin:o.margin===0?0:3,hidden:o.hidden===true,silent:o.silent===true,window:true};
    try{if(op==='project-pack')return await packer.pack(f,{...opts,onProgress:p=>{if(!e.sender.isDestroyed())e.sender.send('creator:cut-event','project-progress',p,f);}});
      if(looking)looking.abort();const mine=looking=new AbortController();try{return await packer.plan(f,{...opts,signal:mine.signal});}finally{if(looking===mine)looking=null;}}
    catch(x){return {...unmade(x),...(packer.busy()?{running:true}:{})};}}   // running：前一次导出还在做
  onProject(async(f,op,o,e)=>{
    o=o&&typeof o==='object'?o:{};
    if(o.folder!==f)throw Error('项目已经换了，回到那个项目再看时间线。');
    if(f!==lastProject){lastProject=f;media.keepProxies(f);endProject();}   // 换了项目：上一个项目还在转的预览小片、还在做的工程文件停掉
    if(checking&&process.env.CREATOR_CUT_NO_FFMPEG==='1'){
      if(op==='export-probe')return {ffmpeg:false,encoders:[],encoder:null,cpuOnly:false,cpu:false};
      if(op==='reverse'||op.startsWith('export'))throw Error('这次自查不调用 ffmpeg。');
    }
    if(op==='cut-status'){
      if(showing()!==f)throw Error('项目已切换。');
      const text=await cutStatus(f);
      if(showing()!==f)throw Error('项目已切换。');
      return text;
    }
    if(op==='handoff')return serial(()=>{
      if(showing()!==f)throw Error('项目或集已变化，请重新选择。');
      const {file,hash,only}=o;
      if(typeof file!=='string'||!/^时间线\/[^\\/:*?"<>|\x00-\x1f]+\.json$/i.test(file)||
         typeof hash!=='string'||!/^[a-f0-9]{40}$/.test(hash)||![null,'otio','fcpxml'].includes(only))
        throw Error('请选好已保存的一集和支持的工程格式。');
      return handoff(f,file,hash,only);
    });
    if(op==='preset'&&['wordPreview','wordList','newFromTable','keepVersion','seamCheck','mixWindows','cutStill','draftPoints','replaceRows'].includes(o.edit?.style))return serial(async()=>{
      if(showing()!==f)throw Error('项目已经换了，请重新预览。');
      const result=await preset(f,o.edit);
      if(showing()!==f)throw Error('项目已经换了，请重新预览。');
      return result;
    });
    if(op==='preset')return preset(f,o.edit);
    if(op==='episodes')return store.episodes(f);
    // 打开别人的工程文件来的项目：软件更新以后，当时认不出、收起来的几样这时放回去（open-project.cjs）
    if(op==='open')return serial(async()=>{const id=String(o.id||''),got=await store.open(f,id,writeTimeline);
      return writeTimeline?require('../open-project.cjs').openedAfterUpdate(f,got,{write:writeTimeline,reopen:()=>store.open(f,id)}):got;});
    if(op==='save')return serial(()=>{const doc=typeof o.text==='string'?JSON.parse(o.text):o.doc;require('../tally.cjs').edits(doc);return store.save(f,{file:o.file,doc,base:o.base,key:typeof o.key==='string'?o.key.slice(0,300):'',backupDisk:o.backupDisk===true},writeTimeline);});
    if(op==='backup')return serial(()=>{
      const key=typeof o.key==='string'&&o.key.length<=100?f+'\0'+o.key:null;
      const saved=store.backup(f,o.doc,typeof o.why==='string'?o.why.slice(0,20):'',(key&&backups.get(key))||(typeof o.same==='string'?o.same:null));
      if(key){if(backups.size>=1000&&!backups.has(key))backups.delete(backups.keys().next().value);backups.set(key,saved.file);}
      return saved;});
    if(op==='drop-backup')return serial(()=>store.dropBackup(f,String(o.file||'')));
    if(op==='peek')return store.peek(f,o);
    // 实时剪辑：现场记录和谁在剪（live.js）；顺带记下页面看到的各位成员手上的活，存盘时拿来判断有没有人在剪
    if(op==='live')return store.live(f,o);
    // 剪辑页预览：页面交来现在的样子、取回 AI 留的请求（preview-state.cjs）；全屏时让主进程把窗口也设成全屏
    if(op==='preview')return require('./preview-state.cjs').exchange(f,o.state);
    if(op==='preview-full')return {window:!!(fullScreen&&fullScreen(o.on===true))};
    // 成员在干什么（activity.cjs 合成）：页面交来各位手上的活和这一集的名字；没装好时当没有
    if(op==='activity'){const A=load('./activity.cjs');if(!A)return {seats:{},items:[]};return A.read(f,{jobs:Array.isArray(o.jobs)?o.jobs.slice(0,32):[],episode:typeof o.episode==='string'?o.episode.slice(0,200):'',limit:Math.min(300,Number(o.limit)||120)});}
    // 成员抽出来正在看的图：只给项目里的图片（.creator 下的也行，按真实路径判断在项目里），最大 4 MB，回成 data 地址
    if(op==='image')return store.image(f,String(o.rel||''));
    if(op==='proof'){
      const P=load('./proof.cjs');
      const data=P&&review&&await review(f,{action:'card',film:o.film});
      return data?P.clean(data,data.stopped===true):null;
    }
    if(op==='delivery-review')return serial(()=>{
      if(showing()!==f||!['list','read','save','watch'].includes(o.action))throw Error('请重新选择项目和成片。');
      const {action,file,hash,job,film,token,verdict,must,suggest,confirm,replace}=o;
      return review(f,{action,file,hash,job,film,token,verdict,must,suggest,confirm,replace});
    });
    if(op==='reimport')return store.importDraft(f,String(o.draft||''));
    if(op==='media'){
      if(o.watchOutputs!==true)return media.list(f,lsAny);
      const stamp=outputStamp(f);
      // 图片在原处被改写时，成片目录的修改时间不变。只查预览正在用的几张。
      const changed=Array.isArray(o.watchImages)&&o.watchImages.slice(0,32).some(it=>{
        if(typeof it?.rel!=='string'||media.kindOf(it.rel)!=='image'||!inside.parts(it.rel))return false;
        const st=guard.resolve(f,it.rel)?.st;
        return !st||it.size!==st.size||it.mtime!==Math.round(st.mtimeMs);
      });
      return {stamp,items:o.stamp===stamp&&!changed?null:media.list(f,lsAny)};
    }
    // 导入字幕：只读项目里的 .srt 或 .vtt 文件，最多 4 MB
    if(op==='lut'){
      const rel=o.rel;
      if(typeof rel!=='string'||!/\.cube$/i.test(rel)||!inside.parts(rel))throw Error('请选择项目里的 .cube 调色表。');
      const hit=inside.stat(f,rel);
      if(!hit?.st.isFile())throw Error('项目里找不到这份调色表。');
      const {ino,size,mtimeMs,ctimeMs}=hit.st,stamp=[ino,size,mtimeMs,ctimeMs].join(':');
      if(stamp===o.stamp)return null;
      const cube=require('./grade-export.cjs').loadLuts(f,{tracks:[{clips:[{lut:rel}]}]}).get(rel);
      return {stamp,cube};
    }
    if(op==='srt')return media.readSubtitle(f,o.rel);
    if(op==='preview-playing'){
      if(showing()!==f||typeof o.playing!=='boolean')return false;
      media.preview(o.playing);return true;
    }
    if(op==='strip')return media.strip(f,String(o.rel||''),o);
    // 预览停着时取帧的余量（秒）：和导出同一个数（export.cjs 的 slackOf，按素材的时间单位和帧率算）
    // 只认视频；自查设了 CREATOR_CUT_NO_FFMPEG 不起 ffprobe；和字幕文件同一道关（guard）：项目里只有一个名字的普通文件或登记过的引用素材。量不到回 null，页面过一会儿再问
    // file-zero：文件开头比 0 早多少秒（负数，不早的是 0），同一道关
    if(op==='frame-slack'||op==='file-zero'){if(process.env.CREATOR_CUT_NO_FFMPEG==='1')return 0;const rel=String(o.rel||'');if(media.kindOf(rel)!=='video')return 0;
      if(!readable(f,rel))return 0;
      exporter=exporter||load('./export.cjs');if(!exporter)return 0;const m=await exporter.mediaInfo(f,rel).catch(()=>null);return !m?null:op==='file-zero'?Math.min(0,m.start||0):m.slack>0?m.slack:0;}
    // 播放器第一次用到某份视频就来问要不要换一份放：开了小份副本（设置里的 cutProxy，默认关）给小份的；没开时只有颜色标签没写全的才换，别的回 null 放原片
    if(op==='proxy'){const rel=String(o.rel||'');if(o.bad===true)return media.dropCopy(f,rel);const at=media.stampOf(f,rel),small=proxyOn()?await media.proxy(f,rel):null;if(small||process.env.CREATOR_CUT_NO_FFMPEG==='1'||!readable(f,rel))return small;
      exporter=exporter||load('./export.cjs');const m=exporter&&await exporter.mediaInfo(f,rel).catch(()=>null);return m&&m.retag?media.tagCopy(f,rel,m.retag,at):null;}   // 颜色标签没写全的：换一份补全标签的，预览颜色才和导出一样
    // 带透明、浏览器放不了的视频（叠在实拍上的动画、三维、抠出来的人物）：转一份播放器能合回透明的副本，不看上面那个设置
    // 这份素材挡不挡得住下面的画面（盖住转场的提醒用）：mov、png 这类有的带透明有的不带，看像素格式；读不出回 null
    if(op==='see-through'){const rel=String(o.rel||'');if(!readable(f,rel))return null;exporter=exporter||load('./export.cjs');
      const m=exporter&&await exporter.mediaInfo(f,rel).catch(()=>null);return m?!!m.alpha||/^(yuva|rgba|bgra|argb|abgr|gbrap|ya|pal8)/.test(m.pix||''):null;}
    // 不是带透明的（回 null），就是这台电脑的播放器认不了这种编码：转一份普通的小片，做到哪报给页面
    if(op==='alpha-copy'){const rel=String(o.rel||''),bad=o.bad===true,lost=unread(f,rel);if(lost)return {clear:true,plain:true,why:lost};let last=-1;return await media.alphaCopy(f,rel,bad)||media.mustProxy(f,rel,bad,p=>{if(p!==last&&!e.sender.isDestroyed())e.sender.send('creator:cut-event','preview-copy',{rel,percent:last=p},f);});}
    if(op==='preview-keep'){if(Array.isArray(o.rels))media.keepProxies(f,o.rels.map(String));return true;}   // 时间线上还用着这些，别的不接着转
    // 页面读不出大小、长度的视频（播放器认不了的编码、只有它放不了的声音），拿 ffprobe 量的
    if(op==='media-size'){const rel=String(o.rel||'');if(!readable(f,rel))return null;exporter=exporter||load('./export.cjs');const m=exporter&&await exporter.mediaInfo(f,rel).catch(()=>null);return m&&m.duration>0?{width:Math.round(m.dw),height:Math.round(m.dh),duration:m.duration}:null;}
    if(op==='wave'){const w=await media.wave(f,String(o.rel||''));return w?{rate:w.rate,peaks:w.peaks}:null;}
    // 视频后期修好的段（post.cjs，只读 后期/ 下的东西）。没装好时当没有
    // 倒放副本（reverse.cjs）：做好回相对路径；一次只做一份
    if(op==='reverse'){const r=load('./reverse.cjs');if(!r)throw Error('倒放还没装好。');return r.make(f,{media:String(o.media||''),from:o.from,len:o.len,lim:o.lim});}
    // 出片前那一道（post-guard.cjs）拦下来以后，窗口来问是哪几段；post-raw 是用户在窗口里选了「这段用原片」
    if(op==='post-left')return {list:o.file?await load('./mended-out.cjs').left(f,String(o.file),String(o.hash)):await load('./post-guard.cjs').unmet(f,o.doc,{...o.opts,exporting:true})};   // 带 file 的是导剪辑工程
    if(op==='post-loose'){if(o.file)return load('./mended-out.cjs').loose(f,String(o.file),String(o.hash));const L=load('./post-loose.cjs');return L?L.tell(f,o.doc,o.opts||{}):[];}   // 导出前只提醒的那几句（遮过的几秒没带着、又没点过「用」）
    if(op==='post-earlier')return earlier&&load('./post-undone.cjs').worked(f)?earlier(f,(Array.isArray(o.files)?o.files:[]).slice(0,20).map(String)):[];   // 导出好了：同一集以前出的还在、没遮好的，说是哪几份（plugins/cut/earlier.py）
    if(op==='post-confirm')return load('../post-moved.cjs').confirm(f,Array.isArray(o.segs)?o.segs:[]);   // 项目搬来以后，用户点了「都照用」；segs 是话里说了照旧用原片的那几段
    if(op==='post-shorts')return load('./post-guard.cjs').shorts(f);   // 以前没做满的，在哪几集里露着
    if(op==='post-short'){const less=(Array.isArray(o.less)?o.less:[]).filter(x=>Array.isArray(x)&&/^(少一处|没做满)\|/.test(String(x[0])));return load('./post.cjs').rawKeep(f,less);}   // 用户点了「就这样用」：只记话里说过的那几秒
    if(op==='post-raw'){load('./post.cjs').rawKeep(f,Array.isArray(o.segs)?o.segs.slice(0,500):[]);return true;}
    if(op==='post'){const post=load('./post.cjs');return post?post.scan(f):{pieces:[],problems:[]};}
    if(op==='project-stop')return endProject();
    if(op==='project-plan'||op==='project-pack')return project(f,op,o,e);
    if(op==='project-look-back'||op==='project-take')return takeBack(f,op,o,e);
    if(op.startsWith('export')){exporter=exporter||load('./export.cjs');if(!exporter)throw Error('导出还没装好。');return exporter.handle(op,o,{folder:f,editor:true,send:(type,data)=>{if(!e.sender.isDestroyed())e.sender.send('creator:cut-event',type,data,f);},serial});}
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
  return {exporting:()=>!!exporter?.current?.()||!!packer?.busy()||!!taking,close(){
    const packed=endProject();media.killAll();const stopped=exporter?.stopAll?.();
    const r=load('./reverse.cjs');if(r)r.stopAll();
    return Promise.all([chain,stopped,packed]);
  }};
}
module.exports={register,SCHEME:{scheme:'creator-cut',privileges:{standard:true,secure:true,stream:true,corsEnabled:true}}};
