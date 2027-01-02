// 打开小薇工程文件（.viola）：看一眼、解成一个新项目、双击进来的一路，和页面频道 creator:project-file 的主进程这一半。
// 外壳怎么读在 cut/project-file.cjs，共用的名字和记录在 cut/project-ids.cjs，登记双击在 file-type.cjs。前半截不碰 Electron，node 能直接测。
//
// ── 页面怎么用（preload 的 creator.projectFile）──
// 页面只拿到一次性的号，不拿 .viola 的路径。每个操作都回一个对象，没成是 {ok:false, code, error}，error 是能直接给用户看的一句话。
//
//   pick()          弹选文件的框。{ok:true, id, file:'第1集.viola'}；用户没选回 {ok:true, id:null}
//   drop(File)      拖进来的那个 File 对象。{ok:true, id, file}
//   inspect(id)     出卡片要用的：{ok:true, id, file, name 集名, duration 秒, canvas:{width,height,fps}, size 文件多大, bytes 解开要多大, free 盘上还剩多少（量不到是 null）,
//                     enough 够不够, where 放在哪（能直接显示）, folder 会叫什么名字, made_by:{app,update}, newer 做它的小薇是不是比这一版新,
//                     lost:[{what,count}] 这一版显示不出来的, before:[{what,count}] 来之前就少了的, dropped:[{what,count}] 指到包外面、去掉了的, fonts:[名字] 这台电脑没有的字体}
//   open(id)        点了「打开」。要先 inspect 过。做的时候发 progress。成了回 {ok:true, name, file:'时间线/…json', folder, cut 进没进剪辑页, notice 没进去时说的一句}；
//                     成了以后主进程自己换到那一集的剪辑页，页面不用管。SPACE、STOPPED、EXPORT、BUSY、PROJECT 这几种没成，号还能接着用；
//                     CHANGED（看过以后文件被换了）要重新 inspect 一次再开；EXPIRED、GONE 要重新选
//   stop(id)        正在解就停下（解到一半的删干净），没在解就是把卡片收起来，不开了。卡片关掉一定要调（inspect 没看成的那张也一样）：双击进来好几个时，这张收了才出下一张。{ok:true, stopped 是不是停了一件}
//   stop(id,{again:true})  点了「先更新」：收起卡片，这份文件记着，更新完重新打开小薇时再出这张卡
//   type(quick)     设置页用：{ok:true, can 能不能登记双击（只有正式包能）, by:'me'|'copy' 另一份小薇|'app' 别的软件|'none'|'unknown'}；quick 是 true 时只问 can
//   onEvent(fn)     主进程推来的，回一个不再收的函数：
//     {type:'file', id, file, more 后面还排着几个}   双击进来一个，照这个号 inspect、出卡片（正摆着别的卡就换成这一张）。没 inspect 以前每隔几秒会再发一次，同一个 id 只出一张
//     {type:'wait', why:'export', count, say}        双击进来了，可是正在导出。只说一句，导完会自己发 file
//     {type:'gone', id}                              这张卡的号收掉了（它那一页被另一页盖住了，文件会在眼前那一页再出一张）：把卡片收起来
//     {type:'progress', id, step:'copy'|'check'|'project', done, total}   copy 是在解，check 是在核素材；project 是在建项目，这一步停不了
// 第一次打开软件、还没接 AI 时也会收到 file：卡片要盖在「接 AI」那一页上面。
// 主进程里别处要用页面选的那份文件（剪辑页收回改好的工程：project-look-back、project-take），拿号来换：这里导出的 pathOf(id)。号过期了、开过了、收起来了回 null。
'use strict';
const fs=require('node:fs');const os=require('node:os');const path=require('node:path');const crypto=require('node:crypto');
const P=require('./cut/project-ids.cjs');
const shellFile=()=>require('./cut/project-file.cjs');

// ---- 用户看得到的字都在这里 ----
const SAY={
  GONE:'找不到这个小薇工程文件了，可能被挪走、改名或删掉了。请确认位置后点「重新选」。',
  KIND:'这不是小薇工程文件。小薇工程文件的名字以 .viola 结尾。',
  CHANGED:'这个小薇工程文件刚才变过，没有打开。请重新打开看一眼。',
  EXPIRED:'刚才那次选择已经失效，没有打开。请点「重新选」再试一次。',
  SPACE:'空间不够，解开要 {need}，这个盘只剩 {free}。请先腾出一些空间，或者在「设置」的「项目」里换一个放项目的位置。',
  LONG:'放项目的位置层数太深或名字太长，没有打开。请在「设置」的「项目」里换一个简短一点的位置。',
  ROOT:'放项目的文件夹用不了，没有打开。请在「设置」的「项目」里换一个位置再试。',
  UNSAFE:'这个小薇工程文件里有不安全的内容，没有打开。',
  UNREAD:'这个小薇工程文件里有一份素材读不出来，没有打开。请对方重新导出一次。',
  SLOW:'核对素材等了太久，没有打开。可能是电脑太忙，请先关掉几个别的程序，再点一次「打开」。',
  STOPPED:'已经停下了。',
  BUSY:'正在打开另一个小薇工程文件，等它打开后再试。',
  EXPORT:'正在导出，等导完再打开。',
  WAIT:'正在导出，导完就会打开刚才双击的小薇工程文件。',
  NOT_IN:'项目已经建好了，但没能进剪辑页。在左边点一下这个项目就能打开。',
  FAIL:'没能打开，请再试一次。',
  NO_LAUNCHER:'找不到启动程序「打开小薇」，可能被挪走或删掉了。请先手动打开一次小薇，再双击这个小薇工程文件。'};
const PICK={title:'打开小薇工程',filter:'小薇工程文件',all:'所有文件'};
const PLAIN_NAME='小薇工程',ORIGINAL='对方发来的';

const err=(code,say)=>Object.assign(Error(say||SAY[code]||SAY.FAIL),{code});
const sizeText=n=>n>=1<<30?(n/(1<<30)).toFixed(1)+' GB':Math.max(1,Math.ceil(n/(1<<20)))+' MB';
const freeOf=dir=>{for(let d=path.resolve(dir);;d=path.dirname(d)){try{const s=fs.statfsSync(d);return Number(s.bavail)*Number(s.bsize);}catch{if(path.dirname(d)===d)return null;}}};   // 放项目的文件夹还没建时量它上一层
const nap=ms=>new Promise(r=>setTimeout(r,ms));
// 几处少了的东西合起来数
function add(...lists){const n=new Map();for(const l of lists)for(const x of l||[])n.set(x.what,(n.get(x.what)||0)+x.count);return [...n].map(([what,count])=>({what,count}));}

// ---- 看一眼 ----
function version(root=path.join(__dirname,'..')){const read=f=>{try{return JSON.parse(fs.readFileSync(f,'utf8').replace(/^﻿/,''));}catch{return {};}};
  return {app:String(read(path.join(__dirname,'package.json')).version||''),update:Number(read(path.join(root,'更新状态.json')).seq)||0};}
// 做它的小薇比这一版新：先比版本号，一样再比更新序号
function newerThan(a,b){const x=String(a&&a.app||'').split('.').map(Number),y=String(b.app||'').split('.').map(Number);
  for(let i=0;i<Math.max(x.length,y.length);i++){const d=(x[i]||0)-(y[i]||0);if(d)return d>0;}return (Number(a&&a.update)||0)>(b.update||0);}
async function read(file,F){const info=await F.inspect(file).catch(e=>{throw e.code==='MISSING'?err('GONE'):e;}),m=info.manifest;
  const raw=await F.readEntry(file,info.entries.find(e=>e.name===m.timeline),P.MAX_DOC);
  return {info,m,...F.checkDoc(raw,m.media)};}
const fontsOf=doc=>[...new Set(doc.tracks.filter(t=>t.kind==='text').flatMap(t=>t.clips.map(c=>c.font)).filter(Boolean))];
async function look(file,{F=shellFile(),missing=missingFonts,mine=version()}={}){const got=await read(file,F),{m}=got;
  return {name:m.name,duration:m.duration,canvas:m.canvas,bytes:got.info.total,made_by:m.made_by,lost:got.lost,before:m.lost,dropped:got.missing,fonts:await missing(fontsOf(got.doc).slice(0,100)),newer:newerThan(m.made_by,mine),stamp:got.info.stamp};}

// ---- 这台电脑缺哪几个字体 ----
// 直接读字体文件夹里每个字体自己写的家族名，中文名、英文名都在里面（「微软雅黑」和 Microsoft YaHei 是同一个文件写的两个名字）。
// 注册表里只写着其中一种叫法，照它查会把装着的说成没有，所以不用它。只读每个文件的开头和名字表，几百个字体一两秒，读过的记着
const FONT_DIRS=(env=process.env)=>process.platform==='win32'
  ?[path.join(env.SystemRoot||env.windir||'C:\\Windows','Fonts'),...(env.LOCALAPPDATA?[path.join(env.LOCALAPPDATA,'Microsoft','Windows','Fonts')]:[])]
  :process.platform==='darwin'
    ?['/System/Library/Fonts','/System/Library/Fonts/Supplemental','/Library/Fonts',path.join(os.homedir(),'Library','Fonts')]
    :['/usr/share/fonts','/usr/local/share/fonts',path.join(os.homedir(),'.local','share','fonts')];
const ALWAYS=new Set(['serif','sans-serif','monospace','cursive','fantasy','system-ui']);
const fold=s=>String(s).normalize('NFKC').trim().toLowerCase();
async function familyNames(file){const out=[];let h;
  try{h=await fs.promises.open(file,'r');const at=async(pos,len)=>{const b=Buffer.alloc(len),r=await h.read(b,0,len,pos);return b.subarray(0,r.bytesRead);};
    const top=await at(0,4096),tables=new Set();
    const faces=top.toString('latin1',0,4)==='ttcf'?Array.from({length:Math.min(64,top.readUInt32BE(8))},(_,i)=>top.readUInt32BE(12+i*4)):[0];
    for(const face of faces){const d=face+4096<=top.length?top.subarray(face):face?await at(face,2048):top,n=Math.min(64,d.readUInt16BE(4));   // 每个字体的目录：有哪几张表、各在哪
      for(let i=0;i<n&&12+i*16+16<=d.length;i++)if(d.toString('latin1',12+i*16,16+i*16)==='name')tables.add(d.readUInt32BE(12+i*16+8)+':'+Math.min(1<<18,d.readUInt32BE(12+i*16+12)));}
    for(const t of tables){const b=await at(...t.split(':').map(Number)),count=b.readUInt16BE(2),text=b.readUInt16BE(4);
      for(let i=0;i<count&&6+i*12+12<=b.length;i++){const o=6+i*12,platform=b.readUInt16BE(o),id=b.readUInt16BE(o+6);if(![1,16,21].includes(id)||platform===1&&b.readUInt16BE(o+2))continue;   // 1、16、21 是家族名
        const s=b.subarray(text+b.readUInt16BE(o+10),text+b.readUInt16BE(o+10)+b.readUInt16BE(o+8));out.push(platform===1?s.toString('latin1'):Buffer.from(s.subarray(0,s.length&~1)).swap16().toString('utf16le'));}}
  }catch{/* 坏的、正被占着的字体跳过 */}finally{if(h)await h.close().catch(()=>{});}
  return out;}
const known=new Map();   // 字体文件夹 → {at 文件夹的修改时间, names}
async function namesIn(dir){let st;try{st=await fs.promises.stat(dir);}catch{return new Set();}
  const had=known.get(dir);if(had&&had.at===st.mtimeMs)return had.names;
  const names=(async()=>{const files=(await fs.promises.readdir(dir)).filter(n=>/\.(ttf|otf|ttc|otc)$/i.test(n)),all=new Set();let i=0;
    await Promise.all(Array.from({length:12},async()=>{while(i<files.length)for(const n of await familyNames(path.join(dir,files[i++])))all.add(fold(n));}));return all;})();
  known.set(dir,{at:st.mtimeMs,names});names.catch(()=>known.delete(dir));return names;}
// 查不出来（文件夹读不了、三秒没读完）回空的：宁可不提醒，不乱说缺字体，也不让卡片等着。没读完的接着读，下一次就有
async function missingFonts(names,{dirs=FONT_DIRS(),wait=3000}={}){const ask=names.filter(n=>!ALWAYS.has(fold(n)));if(!ask.length)return [];let timer;
  try{return await Promise.race([Promise.all(dirs.map(namesIn)).then(all=>all.some(s=>s.size)?ask.filter(n=>!all.some(s=>s.has(fold(n)))):[]),new Promise(ok=>{timer=setTimeout(()=>ok([]),wait);})]);}
  catch{return [];}finally{clearTimeout(timer);}}

// ---- 解开时用的临时文件夹：先记账再建，做完、删掉了才划掉。软件半路被关掉的，下次只清账上有的 ----
const TEMP='_正在打开_',IS_TEMP=/^_正在打开_[0-9a-f]{12}$/;
const using=new Set();
const book=ledger=>{const x=ledger&&P.readJson(ledger);return x&&Array.isArray(x.dirs)?x.dirs.filter(d=>typeof d==='string'&&path.isAbsolute(d)&&IS_TEMP.test(path.basename(d))):[];};
const keep=(ledger,change)=>{if(ledger)try{P.writeJson(ledger,{dirs:change(book(ledger)).slice(-200)});}catch{/* 记不上只是以后少清一个 */}};
const lstat=p=>{try{return fs.lstatSync(p);}catch{return null;}};
async function clear(dir){const st=lstat(dir);if(st&&st.isDirectory()&&!st.isSymbolicLink())await fs.promises.rm(dir,{recursive:true,force:true,maxRetries:5,retryDelay:200}).catch(()=>{});return !lstat(dir);}
async function sweep(ledger){for(const dir of book(ledger))if(!using.has(dir)&&await clear(dir)&&lstat(path.dirname(dir)))keep(ledger,l=>l.filter(d=>d!==dir));}   // 盘没插着的先留着账

// ---- 新项目叫什么 ----
const LONGEST=230;   // 和 projects.cjs 的 LONG 一个道理：Windows 老程序认的路径上限是 260，按项目里最长的那个文件算
const UNSEEN=/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]/g;   // 控制字符、换行、看不见的
function cleanName(name){const {projectName}=require('./projects.cjs');
  const s=[...String(name).replace(UNSEEN,'').replace(/[\\/:*?"<>|]/g,'_').replace(/^[.\s]+/,'')];while(s.join('').length>60)s.pop();
  try{return projectName(s.join('').replace(/[.\s]+$/,''));}catch{return PLAIN_NAME;}}
// 重名在后面加数字，不动已有的
function freeName(root,name){for(let n=1;;n++){const one=n>1?name+' '+n:name;if(!lstat(path.join(root,one)))return one;}}

// ---- 解出来的素材量一遍 ----
// 媒体程序读素材只开本机这一个文件，只认这种后缀该有的封装。读不了、半天没回话、认出来的和后缀不是一种，都不收：放进项目，以后取小图、波形每次都会再读它。
// 看哪些照后缀定，不照清单里写的 kind。没装 ffprobe 的不拦：也就没有程序会去读它，外壳还照文件头挡过一遍
const MUX=Object.fromEntries(Object.entries({'mov,mp4,m4a,3gp,3g2,mj2':'mp4 m4v mov 3gp m4a','matroska,webm':'mkv webm',avi:'avi',asf:'wmv wma','flv,live_flv':'flv',mpegts:'ts mts m2ts','mpeg,mpegvideo':'mpg mpeg',
  mp3:'mp3',wav:'wav',aac:'aac',flac:'flac',ogg:'ogg opus'}).flatMap(([mux,list])=>list.split(' ').map(x=>[x,mux])));
const muxOf=file=>MUX[path.extname(file).slice(1).toLowerCase()];
async function measure(dir,media,{signal,onProgress,wait=60000,tools=require('./cut/media.cjs')}={}){
  const exe=process.env.CREATOR_CUT_NO_FFMPEG==='1'?null:tools.ffprobe(),list=exe?media.filter(m=>muxOf(m.file)):[];let i=0,done=0;
  await Promise.all(Array.from({length:3},async()=>{while(i<list.length){if(signal&&signal.aborted)throw err('STOPPED');const m=list[i++],mux=muxOf(m.file);let slow=false;
    const job=tools.run(['-v','error','-protocol_whitelist','file','-format_whitelist',mux,'-show_entries','format=format_name','-of','json',path.join(dir,...m.file.split('/'))],{exe,max:1e5}),stop=()=>job.kill(),late=setTimeout(()=>{slow=true;stop();},wait);
    if(signal)signal.addEventListener('abort',stop);
    try{const r=await job.promise.catch(e=>({none:!!e&&e.code==='NOFFMPEG',last:String(e&&e.message||e)}));if(signal&&signal.aborted)throw err('STOPPED');
      let f='';try{f=JSON.parse(r.out.toString('utf8')).format.format_name;}catch{/* 读不出来 */}
      const code=r.none?'':slow?'SLOW':r.code!==0||!f?/whitelist/i.test(r.last)?'UNSAFE':'UNREAD':f.split(',').some(x=>mux.split(',').includes(x))?'':'UNSAFE';
      if(code)throw Object.assign(err(code),{detail:m.file+'：'+(f||r.last||'没有回话')});}
    catch(e){i=list.length;throw e;}   // 有一份不行就不接着量了
    finally{clearTimeout(late);if(signal)signal.removeEventListener('abort',stop);}
    if(onProgress)onProgress({step:'check',done:++done,total:list.length});}}));}

// 要署名的音效：清单里带来的那几句，写成项目里 素材/音效/署名.txt 的样子（plugins/sfx 也写这份，每行：文件名、制表符、署名），以后再发出去还带得上。是别人写的字：只认清单里真有的文件，一句一行，最长 300 字、最多 200 行
const CREDITS='素材/音效/署名.txt';
function thanks(m){const have=new Set(m.media.map(x=>x.file));   // [[包里的名字, 那一句]]
  return (Array.isArray(m.credits)?m.credits:[]).filter(x=>x&&have.has(x.file)&&typeof x.text==='string').slice(0,5000).map(x=>[x.file,[...x.text.slice(0,2000).replace(UNSEEN,'').trim()].slice(0,300).join('')]).filter(x=>x[1]).slice(0,200);}
const credits=m=>thanks(m).map(([file,text])=>path.posix.basename(file)+'\t'+text+'\n').join('');

// ---- 解成一个新项目 ----
// same 是 look 给的 stamp：看过以后文件换了就不开。ledger 是记临时文件夹的那本账（主进程给）。onProgress({step:'copy'|'check', done, total})
async function open(file,{root,signal,onProgress,same,ledger,F=shellFile(),tools}={}){
  const stopIf=()=>{if(signal&&signal.aborted)throw err('STOPPED');};
  const got=await read(file,F),{info,m,doc}=got;if(same&&same!==info.stamp)throw err('CHANGED');stopIf();
  root=path.resolve(root);let name=cleanName(m.name);const line=path.posix.basename(m.timeline),stem=line.replace(/\.json$/i,''),original=P.TIMELINES+'/备份/'+[...stem].slice(0,60).join('')+'_'+ORIGINAL+'.json';
  const deep=info.entries.reduce((n,e)=>Math.max(n,e.name.length),original.length)+path.join(root,' 99','x').length;while(name.length>8&&deep+name.length>LONGEST)name=name.slice(0,-1).trim();if(deep+name.length>LONGEST)throw err('LONG');
  try{fs.mkdirSync(root,{recursive:true});}catch{throw err('ROOT');}
  const need=info.total+2*info.entries.find(e=>e.name===m.timeline).size+(64<<20),free=freeOf(root);   // 时间线另存一份原样的，再给别的程序留一点
  if(free!==null&&free<need)throw Object.assign(err('SPACE',SAY.SPACE.replace('{need}',sizeText(need)).replace('{free}',sizeText(free))),{need,free});
  const temp=path.join(root,TEMP+crypto.randomBytes(6).toString('hex'));using.add(temp);
  try{
    keep(ledger,l=>[...l,temp]);
    try{fs.mkdirSync(temp);fs.mkdirSync(path.join(temp,path.dirname(P.CAME)));}catch{throw err('ROOT');}   // .creator 要第一个建：比它早两秒以上的东西，归档会当成用户自己原来就有的，删项目时留在盘上
    await F.extract(file,info,temp,{signal,onProgress:(done,total)=>onProgress&&onProgress({step:'copy',done,total})});
    await measure(temp,m.media,{signal,onProgress,...(tools?{tools}:{})});stopIf();
    // 对方的时间线原样存一份，项目里用的是这一版整理过的
    const at=rel=>path.join(temp,...rel.split('/'));
    fs.mkdirSync(path.dirname(at(original)));fs.renameSync(at(m.timeline),at(original));
    doc.episode_id=m.episode;fs.writeFileSync(at(m.timeline),JSON.stringify(doc,null,1),{flag:'wx'});
    P.setCame(temp,{episode:m.episode,export:m.export,name:m.name,timeline:m.timeline,at:Date.now(),media:m.media.map(({file,sha256,size,origin})=>({file,sha256,size,...(origin?{origin}:{})})),
      lost:add(m.lost,got.lost),before:m.lost,original,fields:got.fields});
    const lines=credits(m);if(lines){fs.mkdirSync(path.dirname(at(CREDITS)),{recursive:true});fs.writeFileSync(at(CREDITS),lines,{flag:'wx'});}
    stopIf();
    // 刚写完的文件常被杀毒软件拿着看一眼，这时改不了名，等等再试
    for(let i=0;;i++){const one=freeName(root,name);try{fs.renameSync(temp,path.join(root,one));keep(ledger,l=>l.filter(d=>d!==temp));return {folder:path.join(root,one),file:m.timeline,name:one,episode:m.episode,lost:got.lost,dropped:got.missing};}
      catch(e){if(i>=40||!['EPERM','EACCES','EBUSY','EEXIST','ENOTEMPTY'].includes(e.code))throw err('ROOT');await nap(250);stopIf();}}
  }catch(e){if(await clear(temp))keep(ledger,l=>l.filter(d=>d!==temp));throw e;}
  finally{using.delete(temp);}}

// ---- 更新以后，把以前认不出、收起来的几样放回去 ----
// 回 {doc, back:[{what,count}] 这次放回来的, lost:[{what,count}] 还少着的（连同来之前就少的）, done()}。doc 不改传进来的那一份。
// 调的人把 doc 存进项目以后再调 done()，还收着的那几样（fields）才存回记录：只拿去打包、没存的，项目里还没有，不能划。只管它来的那一集
function giveBack(folder,doc,{F=shellFile()}={}){const c=P.came(folder),mine=c&&doc&&doc.episode_id===c.episode,none={doc,back:[],lost:mine?c.lost||[]:[],done(){}};
  if(!mine||!Array.isArray(c.fields)||!c.fields.length)return none;
  const r=F.putBack(doc,c.fields),lost=add(c.before,r.lost);
  return {doc:r.back.length?r.doc:doc,back:r.back,lost,done(){if(JSON.stringify([r.fields,lost])!==JSON.stringify([c.fields,c.lost]))P.setCame(folder,{...P.came(folder),fields:r.fields,lost});}};}
// 剪辑页打开这一集时（cut/host.cjs）：opened 是 store.open 给的。放回来几样就先存进项目再给页面，opened.back 告诉页面放回了什么；没存上就当这次没放，下次再来
async function openedAfterUpdate(folder,opened,{write,reopen,F}={}){
  try{if(!opened||!opened.file)return opened;const g=giveBack(folder,opened.doc,F?{F}:{});if(!g.back.length){g.done();return opened;}   // 用户自己换过的那几样这时就划掉，不然他以后去掉，旧的又冒出来
    const at=new Date().toISOString(),what='更新以后，把以前显示不出来的放回来了：'+g.back.map(x=>x.count+' 处'+x.what).join('、');
    const doc={...g.doc,revision:(g.doc.revision||0)+1,updated_at:at,updated_by:'小薇',changes:[...(g.doc.changes||[]),{at,by:'小薇',what}].slice(-50)};
    const r=await write(folder,{file:opened.file,text:JSON.stringify(doc,null,1),base:opened.hash});if(!r||!r.saved)return opened;
    g.done();return {...await reopen(),back:g.back};
  }catch(e){console.error('更新以后没放回来：',e);return opened;}}

// ---- 双击：另起的那个进程只做这两件事，然后退出 ----
const WAITING='待打开';
// 一次选几个文件双击，每个文件起一个进程，各写各的一份
function leave(userData,file,extra={}){const at=Date.now(),name=at+'-'+process.pid+'-'+crypto.randomBytes(4).toString('hex')+'.json';P.writeJson(path.join(userData,WAITING,name),{path:file,at,...extra});return name;}
function handOver({argv,userData,shell,flag=require('./file-type.cjs').FLAG,spawn=require('node:child_process').spawn,env=process.env}){
  const file=argv[argv.indexOf(flag)+1];if(typeof file==='string'&&path.isAbsolute(file))leave(userData,path.normalize(file));
  const exe=require('./file-type.cjs').launcherOf(shell);if(!fs.existsSync(exe))return Promise.reject(err('NO_LAUNCHER'));
  // 不带 windowsHide：带了启动器会当成程序在后台起它，主窗口第一次也显示不出来（start.cjs 的说明）
  const clean={...env};delete clean.ELECTRON_RUN_AS_NODE;
  return new Promise((ok,bad)=>{const c=spawn(exe,[],{cwd:path.dirname(exe),env:clean,detached:true,stdio:'ignore',windowsHide:false});c.once('error',bad);c.once('spawn',()=>{c.unref();ok(exe);});});}
// main.cjs 顶上带 --creator-cut-open-file 时调。用户目录的算法和平时开软件那两行一样：老位置还没搬过来的先搬，不然先建出新位置，老的就再也搬不过来了
function start({app,dialog,env=process.env}){
  Promise.resolve().then(()=>{if(!env.CREATOR_USER_DATA)require('./old-folders.cjs').folders(env);
    const udMod=require('./userdata.cjs');
    const userData=env.CREATOR_USER_DATA||udMod.place(app.getPath('userData'),udMod.localDataDir(env));app.setPath('userData',userData);
    return handOver({argv:process.argv,userData,shell:app.getAppPath()});
  }).then(()=>app.exit(0),e=>{console.error(e);dialog.showErrorBox('小薇',e.code==='NO_LAUNCHER'?SAY.NO_LAUNCHER:SAY.FAIL);app.exit(1);});}

// 等着打开的那几份。run 是这一次打开软件的记号：「先更新」留下的（again）这一次不再拿出来，下一次才拿
function waitingBox(userData,run){const dir=path.join(userData,WAITING);
  const list=()=>{let names=[];try{names=fs.readdirSync(dir).filter(n=>/^\d+-\d+-[0-9a-f]{8}\.json$/.test(n));}catch{return [];}
    return names.map(name=>({name,...P.readJson(path.join(dir,name))})).filter(x=>typeof x.path==='string'&&path.isAbsolute(x.path)&&x.run!==run).sort((a,b)=>(a.at||0)-(b.at||0)||(a.name<b.name?-1:1));};
  const take=name=>{try{fs.rmSync(path.join(dir,name),{force:true});}catch{/* 删不掉：下面照年头清 */}};
  // 软件没开起来、隔了很久才又打开的，不再突然冒出来：双击的留一小时，「先更新」的留一天
  const old=(now=Date.now())=>{for(const x of list())if(now-(x.at||0)>(x.run?24:1)*3600e3)take(x.name);};
  return {dir,list,take,old,leave:file=>leave(userData,file,{run})};}

// ---- 主进程这一半 ----
const cards=new Map();   // 号 → {id, path, file, stamp 看过的那一份, from 双击来的在待打开里叫什么, twice 是双击来的, at 什么时候出的卡, page 摆在哪一页, lost 那一页换掉了}
const pathOf=id=>cards.has(id)?cards.get(id).path:null;
// front() 眼前那一页；hold() 现在能不能出卡片：能是空的，'export' 是正在导出，别的字是页面正在换、软件正在关（不出声，等着）；raise() 把窗口拿到前面；
// steps 是新建项目那几步；toCut(folder) 进剪辑页，回 {ok, why}；type 查登记的是谁
function register({ipcMain,isTrusted,dialog,win,front,hold,raise,userData,projectsDir,shownRoot,createProject,steps,made,toCut,type,blocked=()=>false,every=2000,log=console.error,F}){
  const run=crypto.randomUUID(),box=waitingBox(userData,run),ledger=path.join(userData,'正在打开的工程文件.json'),opt=F?{F}:{};
  let asked=null,shown=null,job=null,timer=null,soon=null,told='',closed=false,watcher=null;
  const tell=m=>{const p=front();if(p&&!p.isDestroyed())try{p.send('creator:project-file-event',m);}catch{/* 页面正在换 */}};
  const card=(file,from)=>{const c={id:crypto.randomUUID(),path:file,file:path.basename(file),stamp:null,from:from||null};if(cards.size>=50)cards.delete(cards.keys().next().value);cards.set(c.id,c);return c;};
  const drop=c=>{cards.delete(c.id);if(shown===c)shown=null;if(asked===c)asked=null;};

  // 摆着卡片的那一页不在眼前了（换了界面、重新加载过、崩了）：没有人会来收这张卡，后面双击进来的就一直等着。把它收掉；它自己是双击来的，放回待打开，在眼前这一页再出一次
  const pages=new WeakSet();
  const watch=p=>{if(pages.has(p)||!p.on)return;pages.add(p);for(const k of ['did-navigate','render-process-gone','destroyed'])p.on(k,()=>{if(shown&&shown.page===p)shown.lost=true;poke();});};
  function orphan(){const c=shown;if(!c||job||!c.lost&&c.page===front())return;
    if(!c.lost)try{c.page.send('creator:project-file-event',{type:'gone',id:c.id});}catch{/* 那一页也没了 */}
    drop(c);if(c.twice)leave(userData,c.path);}   // 不用 box.leave：那是「先更新」，这一次软件里不再出

  // 看看有没有双击进来的。页面说「看到了」（inspect）以前不从待打开里拿走：正在换页、正在导出、正在更新、软件被关掉，都不会丢
  function poke(){clearTimeout(timer);timer=null;if(closed)return;orphan();
    const list=box.list();if(!list.length){asked=null;told='';return;}
    timer=setTimeout(poke,every);if(timer.unref)timer.unref();
    // 一张一张来。卡片摆着没动，用户又去双击了另一个（隔了 15 秒以上，不是一次选了几个），就换成新的那个
    const next=asked&&list.find(x=>x.name===asked.from)||(shown?list.find(x=>x.at>shown.at+15000):list[0]);if(job||!next)return;
    const no=hold();
    if(no){if(no==='export'&&told!==no){told=no;raise();tell({type:'wait',why:no,count:list.length,say:SAY.WAIT});}return;}
    told='';if(!asked||asked.from!==next.name){asked=card(next.path,next.name);raise();}
    tell({type:'file',id:asked.id,file:asked.file,more:list.length-1});}

  const find=id=>{const c=cards.get(id);if(!c)throw err('EXPIRED');return c;};
  const ops={
    async pick(){if(blocked('showOpenDialog:project-file'))return {id:null};
      const r=await dialog.showOpenDialog(win(),{title:PICK.title,properties:['openFile'],filters:[{name:PICK.filter,extensions:[P.EXT.slice(1)]},{name:PICK.all,extensions:['*']}]});
      if(r.canceled||!r.filePaths.length)return {id:null};const c=card(r.filePaths[0]);return {id:c.id,file:c.file};},
    drop(e,file){if(typeof file!=='string'||!path.isAbsolute(file))throw err('GONE');const c=card(file);return {id:c.id,file:c.file};},
    async inspect(e,id){const c=find(id);try{if(c.from){box.take(c.from);c.from=null;c.twice=true;}if(asked===c)asked=null;shown=c;c.at=Date.now();c.page=e.sender;c.lost=false;watch(e.sender);
      let st;try{st=await fs.promises.stat(c.path);}catch{throw err('GONE');}   // 断开的网络盘要等很久才回话，在主进程里同步等，窗口就不动了
      if(!st.isFile())throw err('KIND');
      const v=await look(c.path,opt),root=projectsDir(),free=freeOf(root),{stamp,...rest}=v;c.stamp=stamp;
      return {id,file:c.file,size:st.size,free,enough:free===null||free>=v.bytes+(64<<20),where:shownRoot(root),folder:freeName(root,cleanName(v.name)),...rest};
      }catch(x){c.stamp=null;throw x;}},   // 看不成的也占着位置：那句话要等用户看完、收了卡片，才出下一张
    async open(e,id){const c=find(id);if(job)throw err('BUSY');if(!c.stamp)throw err('CHANGED');if(hold()==='export')throw err('EXPORT');
      const mine=job={id,ctl:new AbortController(),step:'copy',stopped:false,ended:null};let end;mine.ended=new Promise(ok=>{end=ok;});let last=0;
      const say=m=>{const now=Date.now();if(m.step===mine.step&&m.done<m.total&&now-last<100)return;last=now;mine.step=m.step;if(!e.sender.isDestroyed())e.sender.send('creator:project-file-event',{type:'progress',id,...m});};
      try{
        // 上一次解好了、可是项目没开起来：接着开那一个，不再解一份
        if(!c.got||!lstat(c.got.folder)){await sweep(ledger);c.got=await open(c.path,{root:projectsDir(),signal:mine.ctl.signal,same:c.stamp,ledger,onProgress:say,...opt});}
        say({step:'project',done:0,total:1});
        const r=await createProject({ready:c.got.folder,made,...steps});if(!r.value)throw err('PROJECT',r.failed);
        drop(c);const land=await toCut(c.got.folder).catch(x=>({ok:false,why:String(x&&x.message||x)}));if(!land.ok)log('没进剪辑页：',land.why);
        return {name:c.got.name,file:c.got.file,folder:r.value.folder,cut:!!land.ok,notice:land.ok?null:SAY.NOT_IN};
      }catch(x){if(x&&x.code==='CHANGED')c.stamp=null;mine.stopped=!!x&&x.code==='STOPPED';throw x;}
      finally{job=null;end();setTimeout(poke,300);}},
    async stop(e,id,o){const c=cards.get(id),now=job;
      if(now&&now.id===id){if(now.step!=='project')now.ctl.abort();else return {stopped:false};await now.ended;return {stopped:now.stopped};}
      if(c){if(o&&o.again===true)box.leave(c.path);drop(c);setTimeout(poke,300);}return {stopped:false};},
    type:(e,quick)=>type(quick===true)};
  ipcMain.handle('creator:project-file',async(e,op,...a)=>{
    if(!isTrusted(e))return {ok:false,code:'EXPIRED',error:SAY.EXPIRED};
    try{if(!Object.hasOwn(ops,op))throw err('FAIL');return {ok:true,...await ops[op](e,...a)};}
    catch(x){const code=x&&typeof x.code==='string'?x.code:'FAIL',mine=x&&(x.detail!==undefined||code==='PROJECT'||Object.hasOwn(SAY,code));if(!mine||x.detail)log('工程文件：',x&&x.detail||x);
      return {ok:false,code:mine?code:'FAIL',error:mine?x.message:SAY.FAIL};}});   // 系统报的英文原话、本机路径不给页面

  box.old();sweep(ledger).catch(()=>{});
  // 启动器还没退、又双击一次的那一下不会发「又双击了」，所以也看着这个文件夹
  try{fs.mkdirSync(box.dir,{recursive:true});watcher=fs.watch(box.dir,{persistent:false},()=>{clearTimeout(soon);soon=setTimeout(poke,200);});watcher.on('error',()=>{watcher=null;});}catch{watcher=null;}
  return {poke,busy:()=>!!job,waiting:()=>box.list().length>0,
    // 关软件：正在解的停下、删干净；没出过卡片的留在待打开里，下次打开接着出
    async close(){closed=true;clearTimeout(timer);clearTimeout(soon);if(watcher)watcher.close();if(job&&job.step!=='project'){job.ctl.abort();await job.ended;}}};}

module.exports={SAY,look,open,giveBack,openedAfterUpdate,sweep,missingFonts,familyNames,measure,thanks,CREDITS,cleanName,newerThan,version,leave,handOver,start,waitingBox,register,pathOf,WAITING,TEMP};
