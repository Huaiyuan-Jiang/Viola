// 看片记条（主进程这边）：项目里的视频在软件里放，放到哪一刻记一条，帧图和记录都存进项目文件夹的「看片记录」里。
// 帧是页面里正在放的那个 <video> 画到 canvas 上存成的 jpg（页面传字节过来），这里不起任何进程、不调 ffmpeg、不编码视频。
// 磁盘上的每一次读、写、删、列都经 inside.cjs（项目边界，按真实路径判断）；这个文件自己不碰磁盘。
// 每个视频一个文件夹：看片记录/<文件名>_<真实路径的短指纹>/，里面一份 记录.json 和每条的帧图。同一个文件不管用哪种大小写、斜杠写法打开，都是同一份。
// 每条记下当时文件的大小和修改时间，任何一样变了就算换了新的一版：这些条归到「旧的那一版」，留下的是时间、那句话和那一帧的图。
const crypto=require('node:crypto');const inside=require('./inside.cjs');const media=require('./media-url.js');const {VIDEO}=require('./thumbs.cjs');
const DIR='看片记录',FILE='记录.json',FRAME=/^[0-9a-f]{8}_(\d+h)?\d{2}m\d{2}\.\d{3}s\.jpg$/;
const MAX_JPEG=15*1024*1024,MAX_TEXT=2000,MAX_NOTES=2000,MAX_T=1e6;
const ext=name=>{const m=/\.([^./\\]+)$/.exec(String(name||''));return m?m[1].toLowerCase():'';};
const isVideo=name=>VIDEO.has(ext(name));
// 页面里能直接显示的图（对话里贴的图、话里 @ 到的图）：浏览器自己认得的几种
const PICTURE=new Set(['jpg','jpeg','jfif','png','gif','webp','bmp','avif']);const isPicture=name=>PICTURE.has(ext(name));
const versionOf=st=>({size:st.size,mtime:Math.round(st.mtimeMs)});
const sameVersion=(a,b)=>!!a&&!!b&&a.size===b.size&&a.mtime===b.mtime;
function dirOf(rel){
  const base=rel.split('/').pop().replace(/[<>:"|?*\u0000-\u001f]/g,'_').slice(0,80);
  return DIR+'/'+base+'_'+crypto.createHash('sha1').update(rel.toLowerCase()).digest('hex').slice(0,6);
}
// 帧图的名字带上时间：00m03.200s，过了一小时是 1h02m03.200s。
function stamp(t){
  const ms=Math.max(0,Math.round(t*1000)),h=Math.floor(ms/3600000),m=Math.floor(ms/60000)%60,s=(ms%60000)/1000;
  const mm=String(m).padStart(2,'0')+'m'+s.toFixed(3).padStart(6,'0')+'s';
  return h?h+'h'+mm:mm;
}
// 记录里存的帧图路径只认「这个视频的记录文件夹/规定格式的名字」，别的（带 ..、指到别处）一律当没有。
function frameOf(video,n){const f=n&&typeof n.frame==='string'?n.frame:'',i=f.lastIndexOf('/');return i>0&&f.slice(0,i)===dirOf(video)&&FRAME.test(f.slice(i+1))?f:null;}
// 拿给页面看、发给团队的帧图只从这里出：路径合规定，而且磁盘上真有这个文件；不在了给 null，页面和发出去的话照实说「图找不到了」。
function present(folder,video,n){const f=frameOf(video,n),hit=f&&inside.stat(folder,f);return hit&&hit.st.isFile()?f:null;}

// 视频：在项目里、是视频、存在。给按真实大小写写的相对路径。
function video(folder,rel){const p=inside.parts(rel);if(!p||!isVideo(p[p.length-1]))return null;const hit=inside.stat(folder,p.join('/'));return hit&&hit.st.isFile()?hit:null;}
// 一条记录长什么样才算好的：是一个对象，有编号、时间（数）、写的话（字）；有终点的终点也是数。坏一条就整份当坏的，不改它
function goodNote(n){return !!n&&typeof n==='object'&&!Array.isArray(n)&&typeof n.id==='string'&&!!n.id&&typeof n.t==='number'&&Number.isFinite(n.t)&&typeof n.text==='string'&&(n.end_t==null||typeof n.end_t==='number');}
function goodData(data){return !!data&&typeof data==='object'&&Array.isArray(data.notes)&&data.notes.every(goodNote);}
// 记录文件最大多少：软件自己最多写两千条、每条两千个汉字（约 13 MB），上限留到 32 MB，自己写出来的都读得回来；
// 超过的多半是别处写坏或塞进来的，先看大小就拒，不在主进程里死读一个超大文件
const MAX_RECORD=32*1024*1024;
// 看大小和读用同一个文件描述符（inside.readCapped）：中间被换大也最多读到上限多一个字节
function read(folder,rel){
  const f=dirOf(rel)+'/'+FILE;
  let got;try{got=inside.readCapped(folder,f,MAX_RECORD);}catch(e){throw Error('看片记录读不出来：'+e.message);}
  if(got&&got.big)throw Error('看片记录太大了（超过 32 MB），读不了：'+f+'。这份文件没动，记录先不能改。');
  const raw=got?got.text:null;
  if(raw==null)return {video:rel,notes:[]};
  let data=null;try{data=JSON.parse(raw);}catch{}
  if(!data||!Array.isArray(data.notes))throw Error('看片记录坏了，没法读：'+f+'。这份文件没动，记录先不能改。');
  const broken=data.notes.findIndex(n=>!goodNote(n));
  if(broken>=0)throw Error('看片记录里第 '+(broken+1)+' 条坏了，没法读：'+f+'。这份文件没动，记录先不能改；别的视频的记录不受影响。');
  return {video:rel,notes:data.notes};
}
// 看片的哪一步能写到哪个项目：都只认现在打开的项目；只有回执（sent）还认这次会话里正经打开过的项目，发完顺手换了项目回执也不丢
function mayWrite(op,folder,current,known){return typeof folder==='string'&&!!folder&&(folder===current||op==='sent'&&!!known&&known.has(folder));}
function write(folder,rel,data){inside.write(folder,dirOf(rel)+'/'+FILE,JSON.stringify({video:rel,notes:data.notes},null,1));}
// 帧图占多少：记录文件夹里的 jpg；条目已经删掉、只剩图的那些单算（能清）。
function frames(folder,rel,notes){
  const keep=new Set(notes.map(n=>frameOf(rel,n)).filter(Boolean));let bytes=0,looseBytes=0;const loose=[];
  for(const d of inside.list(folder,dirOf(rel))){if(!d.file||!FRAME.test(d.name))continue;const f=dirOf(rel)+'/'+d.name,st=inside.stat(folder,f);if(!st)continue;
    bytes+=st.st.size;if(!keep.has(f)){loose.push(f);looseBytes+=st.st.size;}}
  return {bytes,loose,looseBytes};
}
// 页面要的样子：每条加 old（记的时候文件不是现在这一版，视频不在了也算）；frame 经 present，不合规定或文件不在了给 null。
function view(folder,rel,data,st){
  const now=st?versionOf(st):null,f=frames(folder,rel,data.notes);
  return {notes:data.notes.map(n=>({...n,frame:present(folder,rel,n),old:!now||!sameVersion(n.version,now)})),frameBytes:f.bytes,looseFrames:f.loose.length,looseBytes:f.looseBytes};
}
// 页面传回来的视频路径：视频还在就用它真实的写法；不在了（改名、挪走、删掉），按写法找它留下的记录。
function which(folder,rel){
  const hit=video(folder,rel);if(hit)return {rel:hit.rel,st:hit.st};
  const p=inside.parts(rel);if(!p||!isVideo(p[p.length-1]))throw Error('这个视频找不到了。');
  return {rel:p.join('/'),st:null};
}
// 框：[x, y, 宽, 高] 都是整数，宽高至少 2，整块在 size（视频原尺寸 [宽, 高]）里面；给 {box,size}，不对给 null
function boxOf(box,size){
  const ok=(x,lo)=>Number.isInteger(x)&&x>=lo&&x<=16384;
  if(!Array.isArray(box)||box.length!==4||!Array.isArray(size)||size.length!==2||!ok(size[0],1)||!ok(size[1],1))return null;
  const [x,y,w,h]=box;if(!ok(x,0)||!ok(y,0)||!ok(w,2)||!ok(h,2)||x+w>size[0]||y+h>size[1])return null;
  return {box:[x,y,w,h],size:[size[0],size[1]]};
}
function cleanText(text){const t=typeof text==='string'?text.replace(/\r\n?/g,'\n').trim():'';if(!t)throw Error('这一条还没写字。');return t.slice(0,MAX_TEXT);}

// 看片记录下面这一个文件夹里的记录。有坏条目的那一份给 null，跳过：不让一份坏记录挡住打开别的视频、列对比候选
function recordIn(folder,d){
  if(!d.dir)return null;let data;try{const got=inside.readCapped(folder,DIR+'/'+d.name+'/'+FILE,MAX_RECORD);if(!got||got.big)return null;data=JSON.parse(got.text);}catch{return null;}
  return goodData(data)&&typeof data.video==='string'&&dirOf(data.video)===DIR+'/'+d.name?data:null;
}
// 每份记录各读一遍，只要字，不看帧图：{video, notes}，每条带 old。读完一份让开一下，记过很多片子的项目也不会把软件卡住（审片的卡和「没交的」用）
async function* each(folder){
  for(const d of inside.list(folder,DIR)){await new Promise(ok=>setImmediate(ok));const data=recordIn(folder,d);if(!data||!data.notes.length)continue;
    const hit=video(folder,data.video),now=hit?versionOf(hit.st):null;yield {video:data.video,notes:data.notes.map(n=>({...n,old:!now||!sameVersion(n.version,now)}))};}
}
// 项目里所有记过条目的视频：给看片页列「别的视频上记的」。视频没了的也列（记录还在，点开照样看、删、发）；条目删光了、只剩图的也列，好进去清掉。
function index(folder){
  const out=[];
  for(const d of inside.list(folder,DIR)){const data=recordIn(folder,d);if(!data)continue;
    const loose=data.notes.length?0:frames(folder,data.video,[]).loose.length;if(!data.notes.length&&!loose)continue;
    out.push({video:data.video,count:data.notes.length,loose,unsent:data.notes.filter(n=>!n.sent).length,exists:!!video(folder,data.video)});}
  return out.sort((a,b)=>a.video.localeCompare(b.video,'zh'));
}
// alone：只要这一条的，不列「别的视频上记的」（那要把每份记录都读一遍）
function open(folder,rel,alone){
  const w=which(folder,rel),data=read(folder,w.rel);
  if(!w.st&&!data.notes.length&&!frames(folder,w.rel,[]).loose.length)throw Error('这个视频找不到了，可能被挪走或删掉了。');
  return {video:w.rel,name:w.rel.split('/').pop(),missing:!w.st,version:w.st?versionOf(w.st):null,url:w.st?mediaUrl(w.rel,w.st,folder):null,
    ...view(folder,w.rel,data,w.st),others:alone===true?[]:index(folder).filter(x=>x.video!==w.rel)};
}
// 记一条：jpeg 是页面画好的那一帧；seen 是页面打开时这个文件的大小和修改时间（帧是从那一版里取的）。
// 存的时候再看一次文件：已经被换成新的一版了，这一条照样记在页面正在放的那一版上，回 changed 让页面照实说。
// gone：审片那边用的，正看着的那一份被收走了也照样记，记在它原来的路径上、写明是 seen 那一版（film-review/host.cjs）。
// bare：也是审片那边用的，图还没取到人就离开了，明说没有图的先记下字和位置，图以后补（picture）；没明说的照旧不记。
function jpegOf(x){if(!(x instanceof Uint8Array)||x.length<4||x.length>MAX_JPEG||x[0]!==0xFF||x[1]!==0xD8)throw Error('这一帧的图没取到。');return x;}
function save(folder,rel,o){
  const had=!!(o&&o.seen&&Number.isFinite(o.seen.size)&&Number.isFinite(o.seen.mtime)),hit=video(folder,rel)||(o&&o.gone===true&&had?which(folder,rel):null);if(!hit)throw Error('这个视频找不到了，可能被挪走或删掉了。');
  // 页面说了这一帧是从哪个视频上取的：和要记到的这个不是同一个，就不记（取帧的工夫换了视频）
  if(o&&o.from!=null&&String(o.from).toLowerCase()!==String(rel).toLowerCase()&&String(o.from).toLowerCase()!==hit.rel.toLowerCase())throw Error('这一帧是在别的视频上取的，没有记到这个视频上。');
  const text=cleanText(o&&o.text),t=Number(o&&o.t);if(!Number.isFinite(t)||t<0||t>MAX_T)throw Error('这一刻的时间不对。');
  // 记一段（有结束时间）：end_t 不写或 null 就是记一刻，和以前一样；写了就必须是数字、比开始晚、不过上限，不对就不记（不悄悄当成没写）。
  const hasEnd=o&&o.end_t!=null,endT=hasEnd?Math.round(o.end_t*1e6)/1e6:null;
  if(hasEnd&&!(Number.isFinite(o.end_t)&&o.end_t>t&&o.end_t<=MAX_T&&endT>Math.round(t*1e6)/1e6))throw Error('这一段的结束时间不对。');
  const jpeg=o&&o.bare===true&&o.jpeg==null?null:jpegOf(o&&o.jpeg);
  const seen=had?{size:o.seen.size,mtime:o.seen.mtime}:versionOf(hit.st);
  // 画面上框出的一处：不带就和以前一样；带了就必须是视频原尺寸里的整数像素框、在画面里，不对就不记（不悄悄丢掉框）
  const boxed=o&&o.box!=null?boxOf(o.box,o.size):null;if(o&&o.box!=null&&!boxed)throw Error('画面上框的那一处不对，没有记。');
  const data=read(folder,hit.rel);if(data.notes.length>=MAX_NOTES)throw Error('这个视频上记的条目太多了，先删掉一些。');
  const id=crypto.randomBytes(4).toString('hex'),frame=jpeg&&dirOf(hit.rel)+'/'+id+'_'+stamp(t)+'.jpg';
  if(frame)inside.write(folder,frame,jpeg);
  data.notes.push({id,t:Math.round(t*1e6)/1e6,...(hasEnd?{end_t:endT}:{}),...(boxed||{}),text,frame,at:new Date().toISOString(),version:seen,sent:null});
  write(folder,hit.rel,data);
  return {...view(folder,hit.rel,data,hit.st),id,changed:!hit.st||!sameVersion(seen,versionOf(hit.st))};
}
// 改、删、标发过、清图：对着记录做，视频不在了也能做。
function change(folder,rel,fn){const w=which(folder,rel),data=read(folder,w.rel);const after=fn(data,w.rel);write(folder,w.rel,data);if(after)after();return view(folder,w.rel,data,w.st);}
// 发出去以后又改了字的条目记下改的时间（edited_at），「只发有变化的」时用它认出来；没发过的条目不用记，它本来就还没发。
function edit(folder,rel,id,text){const t=cleanText(text);return change(folder,rel,data=>{const n=data.notes.find(x=>x.id===id);if(!n)throw Error('这一条已经不在了。');if(n.sent&&n.text!==t)n.edited_at=new Date().toISOString();n.text=t;});}
// 给没有图的那一条补上图；已经有图的不动。
function picture(folder,rel,id,jpeg){const pic=jpegOf(jpeg);return change(folder,rel,(data,v)=>{const n=data.notes.find(x=>x.id===id);if(!n||present(folder,v,n))return;n.frame=dirOf(v)+'/'+id+'_'+stamp(n.t)+'.jpg';inside.write(folder,n.frame,pic);});}
// 删：从记录里拿掉。发出去过的条目，帧图留着（发出去的话里还指着它，「清掉」时才删）；没发过的连帧图一起删。
function remove(folder,rel,ids){
  const want=new Set(Array.isArray(ids)?ids.filter(x=>typeof x==='string'):[]);
  return change(folder,rel,(data,v)=>{const gone=data.notes.filter(n=>want.has(n.id));data.notes=data.notes.filter(n=>!want.has(n.id));
    const keep=new Set(data.notes.map(n=>frameOf(v,n)));
    return ()=>{for(const n of gone){const f=!n.sent&&frameOf(v,n);if(f&&!keep.has(f))inside.remove(folder,f);}};});
}
// 发出去了：这几条记下发的时间。只在核心收下这句话以后调；核心当时还没确认递到（unconfirmed）的也照实记下。
// changedOnly（只发有变化的）：除了还没发过的，发出去以后又改过字的条目（edited_at）也再标一次，发的时间换成这一次；不带它时和以前完全一样。
// ids 里每一项可以是编号，也可以是 {id, text, edited_at}（发出去那一刻页面拼进话里的样子）：带了的话，只有记录里现在还是这个样子才标，
// 发送的工夫又改了字的那条不标（没发过的留着没发，发过又改的 edited_at 留着），下次「仅复查改动段」照样发得出去。
function sent(folder,rel,ids,at,unconfirmed,changedOnly){
  const want=new Map();for(const x of Array.isArray(ids)?ids:[]){if(typeof x==='string')want.set(x,null);else if(x&&typeof x==='object'&&typeof x.id==='string')want.set(x.id,x);}
  const when=typeof at==='string'&&at?at:new Date().toISOString();
  const same=(n,seen)=>!seen||(typeof seen.text!=='string'||seen.text===n.text)&&((seen.edited_at||null)===(n.edited_at||null));
  return change(folder,rel,data=>{for(const n of data.notes){if(!want.has(n.id)||!same(n,want.get(n.id)))continue;
    if(!n.sent||(changedOnly===true&&n.edited_at)){n.sent=when;delete n.edited_at;if(unconfirmed)n.unconfirmed=true;else delete n.unconfirmed;}}});
}
// 排着队还没交出去就拿回来的：这几条改回没发过
function unsent(folder,rel,ids){const want=new Set(ids);return change(folder,rel,data=>{for(const n of data.notes)if(want.has(n.id)){n.sent=null;delete n.unconfirmed;}});}
// 清掉条目已经删掉、只剩下的帧图（以前发出去的话里指着它们的，清掉以后就打不开了，页面上照实说）。
function tidy(folder,rel){return change(folder,rel,(data,v)=>()=>{for(const f of frames(folder,v,data.notes).loose)inside.remove(folder,f);});}

// 并排对比两个视频（基准、对比）：两个都得是项目里真有的视频（路径过 inside.cjs，不许 ..、隐藏目录、项目外、不是视频），各给一个能放的地址。
// clips 是可以换着拿来对比的别的视频：两个视频各自所在文件夹里的视频、看片页记过条的视频，加上调用方另给的（extra，比如项目根目录下的，inside.cjs 不列根目录）；
// 每一个都再过一遍 video()，去掉重复和那两个，最多 CLIPS 个，按名字排。
// 只给基准、对比的那个是空（null、空串）：只要候选清单（看片页点「对比版本」时就是这样问的），compare 和 compare_url 给 null；
// 基准照样要是项目里的视频。没批注过的相邻成片也列得出来（同一个文件夹、根目录那一层）。
const CLIPS=200;
function compare(folder,baseRel,compareRel,extra){
  const need=(rel,who)=>{const hit=video(folder,rel);if(!hit)throw Error(who+'的视频找不到，或者不是项目里的视频。');return hit;};
  const a=need(baseRel,'基准'),b=compareRel==null||compareRel===''?null:need(compareRel,'对比');
  const seen=new Set([a.rel.toLowerCase(),...(b?[b.rel.toLowerCase()]:[])]),clips=[];
  const add=rel=>{if(clips.length>=CLIPS||typeof rel!=='string')return;const hit=video(folder,rel);if(!hit||seen.has(hit.rel.toLowerCase()))return;seen.add(hit.rel.toLowerCase());clips.push(hit.rel);};
  for(const v of b?[a.rel,b.rel]:[a.rel]){const i=v.lastIndexOf('/');if(i<=0)continue;const dir=v.slice(0,i);for(const d of inside.list(folder,dir))if(d.file&&isVideo(d.name))add(dir+'/'+d.name);}
  for(const x of index(folder))if(x.exists)add(x.video);
  for(const r of Array.isArray(extra)?extra.slice(0,CLIPS*2):[])add(r);
  clips.sort((x,y)=>x.localeCompare(y,'zh'));
  return {ok:true,base:a.rel,compare:b?b.rel:null,base_url:mediaUrl(a.rel,a.st,folder),compare_url:b?mediaUrl(b.rel,b.st,folder):null,clips};
}

// 页面放视频、看图都走 creator-media://f/<相对路径>?f=<项目记号>[&v=<修改时间>-<大小>]（media-url.js）：只给项目里的视频和图（帧图、贴进来的图、话里 @ 到的图、检查留下的证据图），支持拖进度条（Range）。
// 记号和现在打开的项目对不上不给（换了项目，旧播放器、旧图读不到另一个项目里同路径的文件）；带了版本的（看片页的视频）文件换了一版也不给，免得一段旧一段新。
const mediaVersion=st=>Math.round(st.mtimeMs)+'-'+st.size;
const mediaUrl=(rel,st,folder)=>media.url('f',rel,folder,mediaVersion(st));
const TYPE={mp4:'video/mp4',m4v:'video/mp4',mov:'video/quicktime',webm:'video/webm',mkv:'video/x-matroska',ogv:'video/ogg',jpg:'image/jpeg',jpeg:'image/jpeg',jfif:'image/jpeg',png:'image/png',gif:'image/gif',webp:'image/webp',bmp:'image/bmp',avif:'image/avif'};
function serve(folder,req){
  let rel='',u=null;try{u=new URL(req.url);rel=u.pathname.slice(1).split('/').map(decodeURIComponent).join('/');}catch{}
  if(!media.mine(u,folder))return new Response('',{status:404});
  const p=inside.parts(rel),name=p?p[p.length-1]:'';
  const ok=p&&(isVideo(name)||isPicture(name));
  // 检查的证据图在 .creator 里（parts 不给点开头的）：只认 inside.evidence 那一种路径，而且得是图
  let hit=!folder?null:ok?inside.stat(folder,p.join('/')):!p&&isPicture(rel.split('/').pop())?inside.evidence(folder,rel):null;
  const v=u.searchParams.get('v'),one=v&&/^(\d+)-(\d+)$/.exec(v);
  // 正放着的这一版刚被新的一版挤进「旧版」：照记号里的时间和大小找回同一份接着给，不断在半截（film-review/films.cjs 的 where）
  if(folder&&ok&&one&&(!hit||v!==mediaVersion(hit.st))){const to=require('./film-review/films.cjs').where(folder,{rel:p.join('/'),size:Number(one[2]),mtime:Number(one[1])});if(to)hit=inside.stat(folder,to);}
  if(!hit||!hit.st.isFile())return new Response('',{status:404});
  if(v&&v!==mediaVersion(hit.st))return new Response('',{status:404});
  const size=hit.st.size,head={'content-type':TYPE[ext(name)]||'application/octet-stream','accept-ranges':'bytes','access-control-allow-origin':'*','cache-control':'no-cache'};
  const m=/^bytes=(\d*)-(\d*)$/.exec(String(req.headers.get('range')||'').trim());
  let start=0,end=size-1,status=200;
  if(m&&(m[1]||m[2])){
    if(m[1]){start=Number(m[1]);end=m[2]?Math.min(Number(m[2]),size-1):size-1;}else{start=Math.max(0,size-Number(m[2]));}
    if(start>end||start>=size)return new Response('',{status:416,headers:{...head,'content-range':'bytes */'+size}});
    status=206;head['content-range']='bytes '+start+'-'+end+'/'+size;
  }
  head['content-length']=String(size?end-start+1:0);
  return new Response(size?inside.stream(hit,start,end):null,{status,headers:head});
}

module.exports={boxOf,mayWrite,DIR,FILE,present,isPicture,open,save,edit,picture,remove,sent,unsent,tidy,index,each,compare,serve,stamp,dirOf,frameOf,isVideo,versionOf,mediaUrl,goodNote,MAX_NOTES,MAX_T,MAX_RECORD};
