// 在软件里看项目里的文件（主进程这边）：认类型、读文字、核对对话里写到的路径、在资源管理器中显示、用默认应用打开、复制路径、放图和音视频。
// 项目边界照 inside.cjs（见 README「隐私和安全」）：只认项目文件夹里的东西，按真实路径判断；项目外的路径不读、不查、不打开，
// 对话里写到的项目外路径只算「项目外」，连在不在都不去看。每一步都带页面当时的项目文件夹，和现在的不一样就不做。
const fs=require('node:fs');const path=require('node:path');const inside=require('./inside.cjs');const links=require('./file-links.js');const media=require('./media-url.js');

// 哪种文件在软件里怎么看。图和音视频交给页面里的 <img>、<video>、<audio>（Chromium 自己解码，认不了的照实说放不了）；
// 文字读出来交给页面；别的类型照实说看不了。扩展名不在表里的，读开头一小段：不像二进制、能按 UTF-8 读通就当文字。
const KINDS={image:'jpg jpeg jfif png gif webp bmp avif svg ico',video:'mp4 m4v webm mov mkv ogv ts',audio:'mp3 wav m4a aac flac ogg oga opus weba',markdown:'md markdown mdown',
  text:'txt text srt vtt ass ssa lrc sbv json jsonl json5 csv tsv log xml yaml yml toml ini cfg conf edl fcpxml html htm css js cjs mjs py sh bat ps1 cmd sql rtf tex bib env properties gitignore'};
// 认得出类型但这台电脑上的软件里看不了（文件栏里也认得是视频、图片、音频、文档），说「看不了」时不再去读开头
const KNOWN_NONE='avi wmv flv mts m2ts mxf 3gp mpg mpeg tif tiff heic heif psd raw cr2 nef arw dng wma aif aiff amr doc docx xls xlsx ppt pptx pdf key pages numbers zip rar 7z gz tar exe dll msi iso dmg prproj aep drp lnk url';
const KIND_OF={};for(const [k,v] of Object.entries(KINDS))for(const e of v.split(' '))KIND_OF[e]=k;for(const e of KNOWN_NONE.split(' '))KIND_OF[e]='none';
const TYPE={jpg:'image/jpeg',jpeg:'image/jpeg',jfif:'image/jpeg',png:'image/png',gif:'image/gif',webp:'image/webp',bmp:'image/bmp',avif:'image/avif',svg:'image/svg+xml',ico:'image/x-icon',
  mp4:'video/mp4',m4v:'video/mp4',webm:'video/webm',mov:'video/quicktime',mkv:'video/x-matroska',ogv:'video/ogg',ts:'video/mp2t',
  mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',aac:'audio/aac',flac:'audio/flac',ogg:'audio/ogg',oga:'audio/ogg',opus:'audio/ogg',weba:'audio/webm'};
const ext=name=>{const m=/\.([^./\\]+)$/.exec(String(name||''));return m?m[1].toLowerCase():'';};
function kindOf(name){return KIND_OF[ext(name)]||'';}
// 文字最多读多少：再大的只读开头这么多，页面上照实说只显示了开头。读用异步，不卡主进程。
const TEXT_MAX=1024*1024,SNIFF=8192;

function hitOf(folder,rel){const h=inside.stat(folder,rel);return h&&(h.st.isFile()||h.st.isDirectory())?h:null;}
// 项目记号：media-url.js 按项目文件夹的写法算（页面算出来的一样）
const tokenOf=folder=>media.key(folder);
// 这一版：修改时间（不取整）、大小、文件号（同一个盘上每个文件一个号）。导出、另存再改名盖过去的新文件，就算大小和修改时间凑巧一样，文件号也不一样
const versionOf=st=>st.mtimeMs+'-'+st.size+'-'+st.ino;
const mediaUrl=(rel,st,folder)=>media.url('p',rel,folder,versionOf(st));
// 快捷方式（.lnk、.url）交给系统打开，打开的是它指着的东西，可能在项目外：不替你打开，只在资源管理器里显示它
const SHORTCUT=new Set(['lnk','url']);
// 交给系统一打开就会运行的类型（程序、安装包、脚本、快捷方式、控制面板项、注册表文件、远程桌面连接……）：程序跑起来能碰用户的所有文件，
// 项目边界管不住它，所以一律不替你打开，只在资源管理器里显示。名单照 Windows 附件管理器的高风险类型，加上常见脚本解释器认的扩展名。
// 页面 preview-ui.js 有同一份字（菜单、预览头上不出这个按钮），单测核对两边一样。
const NO_OPEN_LIST='ade adp ahk app appcontent-ms appinstaller application appref-ms appx appxbundle asp au3 bas bash bat cer chm cjs cmd com cpl crt csh der deskthemepack diagcab diagpkg docm dotm exe fxp gadget hlp hta img inf ins iqy iso isp its jar jnlp js jse ksh library-ms lnk mad maf mag mam maq mar mas mat mau mav maw mcf mda mdb mde mdt mdw mdz mjs msc msh msh1 msh1xml msh2 msh2xml mshxml msi msix msixbundle msp mst msu ops pcd php pif pl plg potm pptm prf prg ps1 ps1xml ps2 ps2xml psc1 psc2 psd1 psm1 pst py pyc pyo pyw pyz pyzw rb rdp reg scf scr sct search-ms searchconnector-ms settingcontent-ms sh shb shs slk theme themepack tmp url vb vbe vbp vbs vhd vhdx vsmacros vsw website ws wsc wsf wsh xbap xlam xll xlsm xltm';
const NO_OPEN=new Set(NO_OPEN_LIST.split(' '));
// 苹果上另有一批一打开就会运行、会装东西的；.app 这类其实是文件夹，也不能替用户打开。没有后缀又带执行权限的文件，系统会在「终端」里跑它
const MAC=process.platform==='darwin';
if(MAC)for(const k of 'command tool terminal workflow action scpt scptd applescript dmg pkg mpkg webloc fileloc inetloc mobileconfig prefpane kext plugin saver sh zsh fish'.split(' '))NO_OPEN.add(k);
// Windows 认名字时不管结尾的点和空格（「a.exe.」照样是程序），比之前先去掉
const noOpen=name=>NO_OPEN.has(ext(String(name||'').replace(/[. ]+$/,'')));

// 读开头一段（同一个打开的文件里看大小和读，读到上限就停）
async function head(abs,max){
  const fh=await fs.promises.open(abs,'r');
  try{const st=await fh.stat();const n=Math.min(st.size,max),buf=Buffer.alloc(n);let off=0;
    while(off<n){const {bytesRead}=await fh.read(buf,off,n-off,off);if(!bytesRead)break;off+=bytesRead;}
    return {buf:buf.subarray(0,off),size:st.size};}
  finally{await fh.close();}
}
// 字节变成字：有 BOM 照 BOM；没有先按 UTF-8（读到一半截断的最后一个字不算错），读不通再按 GB18030（老的中文记事本存的）或 Big5（台湾的旧字幕常见）。有 \0 的当二进制。
function decode(buf,cut){
  if(buf[0]===0xEF&&buf[1]===0xBB&&buf[2]===0xBF)return {text:new TextDecoder('utf-8').decode(buf.subarray(3),{stream:cut}),encoding:'UTF-8'};
  if(buf[0]===0xFF&&buf[1]===0xFE)return {text:new TextDecoder('utf-16le').decode(buf.subarray(2),{stream:cut}),encoding:'UTF-16'};
  if(buf[0]===0xFE&&buf[1]===0xFF)return {text:new TextDecoder('utf-16be').decode(buf.subarray(2),{stream:cut}),encoding:'UTF-16'};
  if(buf.subarray(0,SNIFF).includes(0))return null;
  try{return {text:new TextDecoder('utf-8',{fatal:true}).decode(buf,{stream:cut}),encoding:'UTF-8'};}catch(e){}
  let gb=null,big5=null;
  try{gb={text:new TextDecoder('gb18030',{fatal:true}).decode(buf,{stream:cut}),encoding:'GB18030'};}catch(e){}
  try{big5={text:new TextDecoder('big5',{fatal:true}).decode(buf,{stream:cut}),encoding:'Big5'};}catch(e){}
  if(gb&&big5)return looksBig5(buf)?big5:gb;   // 两种都读得通（Big5 的字大多也是合法的 GB18030，读出来是乱的）：看字节像哪一种
  return gb||big5;
}
// Big5 和 GB18030 都是一个字两个字节。只有 Big5 常见的：第二个字节在 0x40-0x7E（GB2312 的字从不这样，GBK 里只是少见的扩展字），
// 第一个字节在 0xA4-0xAF（Big5 的常用字；GB 里是假名、希腊字母、制表符和自定义区）。只有 GB 常见的：第一个字节在 0xC7-0xF7（GB2312 的字；Big5 里是不常用的字），
// 和 GB 的中文标点（0xA1-0xA3 带 0xA1 以上的第二个字节）。两边各数一数，Big5 的多才按 Big5（原来 Big5 的字幕一律当 GB18030，满屏乱码）。
function looksBig5(buf){
  let big5=0,gb=0;const n=Math.min(buf.length,TEXT_MAX);
  for(let i=0;i<n;){const a=buf[i];if(a<0x80){i++;continue;}const b=buf[i+1];if(b===undefined)break;
    if(b>=0x30&&b<=0x39){i+=4;continue;}   // GB18030 的四字节字
    if(b>=0x40&&b<=0x7E)big5++;else if(b>=0xA1){if(a>=0xA4&&a<=0xAF)big5++;else if((a>=0xC7&&a<=0xF7)||(a>=0xA1&&a<=0xA3))gb++;}
    i+=2;}
  return big5>gb;
}

// 一个文件的样子：名字、在哪个文件夹、多大、什么时候改的、在软件里怎么看（kind），能放的给放的地址。
async function info(folder,rel){
  const hit=hitOf(folder,rel);if(!hit)return {missing:true,rel:String(rel||'')};
  const name=hit.rel.split('/').pop(),out={rel:hit.rel,name,dir:hit.st.isDirectory(),size:hit.st.size,mtime:Math.round(hit.st.mtimeMs),ext:ext(name)};
  if(SHORTCUT.has(out.ext))out.shortcut=true;
  if(!out.dir&&noOpen(name))out.noOpen=true;
  if(out.dir)return out;
  let kind=kindOf(name);
  // .ts 有两种：相机、录屏导出的 MPEG-TS 视频（文件栏、看片页都认作视频），和 TypeScript 源码。看开头：每 188 字节一个 0x47 同步字节的是视频，读得通的字是文字
  if(out.ext==='ts'){try{const h=await head(hit.abs,SNIFF),b=h.buf;kind=b.length&&b[0]===0x47&&(b.length<=188||b[188]===0x47)?'video':b.length&&decode(b,h.size>b.length)?'text':'none';}catch(e){kind='none';}}
  if(!kind){try{const h=await head(hit.abs,SNIFF);kind=h.buf.length&&decode(h.buf,h.size>h.buf.length)?'text':'none';}catch(e){kind='none';}}
  out.kind=kind;if(kind==='image'||kind==='video'||kind==='audio')out.url=mediaUrl(hit.rel,hit.st,folder);
  return out;
}
// 文字类的内容：最多 TEXT_MAX 字节，截断的在最后一个换行处断开。读不通（二进制、编码认不出）照实说。
async function text(folder,rel){
  const hit=hitOf(folder,rel);if(!hit||!hit.st.isFile())return {missing:true};
  const h=await head(hit.abs,TEXT_MAX),cut=h.size>h.buf.length,d=decode(h.buf,cut);
  if(!d)return {binary:true,size:h.size};
  let t=d.text;if(cut){const nl=t.lastIndexOf('\n');if(nl>t.length/2)t=t.slice(0,nl);}
  const shown=cut&&d.text.length?Math.round(h.buf.length*t.length/d.text.length):h.size;
  return {text:t,truncated:cut,size:h.size,shown,encoding:d.encoding};
}

// 对话里写到的路径：项目文件夹最上一层（和 base 那一层）有哪些名字，短时间内记着，同一批话不用每句都列一次。
const listings=new Map();
function namesIn(folder,dir){
  const key=folder+'\0'+dir,now=Date.now(),had=listings.get(key);if(had&&now-had.at<3000)return had.names;
  let names=new Set();
  try{const real=dir?(inside.find(folder,dir)||{}).abs:fs.realpathSync.native(folder);if(real)names=new Set(fs.readdirSync(real).filter(n=>!n.startsWith('.')).map(n=>n.toLowerCase()));}catch(e){}
  if(listings.size>200)listings.clear();listings.set(key,{at:now,names});return names;
}
// 盘符开头的路径在不在项目里：只比写法（项目文件夹本身和它的真实路径两种），不碰项目外的磁盘
function absRel(folder,p){
  let real=null;try{real=fs.realpathSync.native(folder);}catch(e){}
  const full=path.resolve(p);
  for(const base of [folder,real].filter(Boolean)){const r=path.relative(base,full);if(r&&!r.startsWith('..')&&!path.isAbsolute(r))return {rel:r.split(path.sep).join('/')};if(!r)return null;}
  // 苹果的盘默认不分大小写，带重音的名字还有两种存法：AI 把文件夹名的大小写写错了，照样是项目里的
  if(process.platform==='darwin'){const same=s=>s.normalize('NFC').toLowerCase(),at=full.split('/');
    for(const base of [folder,real].filter(Boolean)){const b=path.resolve(base).split('/');if(at.length>b.length&&b.every((x,i)=>same(x)===same(at[i])))return {rel:at.slice(b.length).join('/')};}}
  return {outside:true};
}
// 一批话（每句可带这件活改过的文件 hints、这句话所在文件的文件夹 base）：每句认出来的项目里的文件 [{s,e,rel,kind}]，图和音视频再带这一版 v（文稿里的图拿它拼地址）
const RESOLVE_ITEMS=400,RESOLVE_CHARS=20000,FILE_LOOKS=3000,SLICE_MS=8;
// 认一句话的那个函数（同一批共用查过的结果和查磁盘的次数上限）
function resolver(folder){
  let looks=0;const memo=new Map(),stats=new Map();
  const file=rel=>{if(memo.has(rel))return memo.get(rel);if(++looks>FILE_LOOKS)return null;const h=inside.stat(folder,rel);const v=h&&h.st.isFile()?h.rel:null;memo.set(rel,v);if(v)stats.set(v,h.st);return v;};
  return it=>{
    const t=typeof it==='string'?it:it&&typeof it.text==='string'?it.text:'';if(!t||!links.maybe(t))return [];
    const base=it&&typeof it.base==='string'&&inside.parts(it.base)?inside.parts(it.base).join('/'):'';
    const env={top:(n,dir)=>namesIn(folder,dir||'').has(String(n).toLowerCase()),file,abs:p=>absRel(folder,p)};
    return links.find(t.slice(0,RESOLVE_CHARS),env,{hints:it&&Array.isArray(it.hints)?it.hints.filter(h=>typeof h==='string'):[],base}).filter(m=>m.rel).map(m=>{const kind=kindOf(m.rel)||'file',st=stats.get(m.rel);
      return (kind==='image'||kind==='video'||kind==='audio')&&st?{s:m.s,e:m.e,rel:m.rel,kind,v:versionOf(st)}:{s:m.s,e:m.e,rel:m.rel,kind};});
  };
}
// 一批很长时每 SLICE_MS 毫秒让一下主进程：窗口操作、放视频的读请求不用排队等这一整批认完
async function resolve(folder,items){
  const one=resolver(folder),out=[];let mark=Date.now();
  for(const it of Array.isArray(items)?items.slice(0,RESOLVE_ITEMS):[]){out.push(one(it));if(Date.now()-mark>=SLICE_MS){await new Promise(r=>setImmediate(r));mark=Date.now();}}
  return out;
}

// creator-media://p/<相对路径>：预览用的图、视频、音频。只给当前项目里的这几类文件，支持拖进度条（Range）。不是这个地址的交回给看片的那一条（review.cjs）。
function serve(folder,req){
  let u;try{u=new URL(req.url);}catch(e){return null;}
  if(u.host!=='p')return null;
  if(!media.mine(u,folder))return new Response('',{status:404});   // 别的项目的地址（换了项目以后还在读的播放器）
  let rel='';try{rel=u.pathname.slice(1).split('/').map(decodeURIComponent).join('/');}catch(e){return new Response('',{status:404});}
  const k=kindOf(rel);if(!folder||!(k==='image'||k==='video'||k==='audio'))return new Response('',{status:404});
  const hit=inside.stat(folder,rel);if(!hit||!hit.st.isFile())return new Response('',{status:404});
  const v=u.searchParams.get('v');if(!v||v!==versionOf(hit.st))return new Response('',{status:404});   // 一律要带这一版；文件换了一版旧地址不接着给，免得一段旧一段新、文稿里没滚到的图显示成新换的
  const size=hit.st.size,head={'content-type':TYPE[ext(rel)]||'application/octet-stream','accept-ranges':'bytes','cache-control':'no-cache','x-content-type-options':'nosniff'};
  // SVG 只在 <img> 里显示（不执行里面的脚本）；万一被当成页面打开，也不许跑脚本、不许取别的东西
  if(ext(rel)==='svg')head['content-security-policy']="default-src 'none'; style-src 'unsafe-inline'";
  const m=/^bytes=(\d*)-(\d*)$/.exec(String(req.headers.get('range')||'').trim());let start=0,end=size-1,status=200;
  if(m&&(m[1]||m[2])){if(m[1]){start=Number(m[1]);end=m[2]?Math.min(Number(m[2]),size-1):size-1;}else start=Math.max(0,size-Number(m[2]));
    if(start>end||start>=size)return new Response('',{status:416,headers:{...head,'content-range':'bytes */'+size}});status=206;head['content-range']='bytes '+start+'-'+end+'/'+size;}
  head['content-length']=String(size?end-start+1:0);
  return new Response(size?inside.stream(hit,start,end):null,{status,headers:head});
}

// 两个系统打开入口都检查请求的名字和真实路径，目录仍可在资源管理器中打开。
function assertCanOpen(hit,rel){
  if(hit.st.isDirectory()&&!(MAC&&noOpen(hit.rel)))return;
  if(MAC&&hit.st.isFile()&&!ext(hit.rel)&&hit.st.mode&0o111)throw Error('这类文件一打开就会运行，软件不替你打开。可以打开所在文件夹找到它。');
  if([hit.rel,hit.abs,rel].some(p=>SHORTCUT.has(ext(p))))throw Error('这是快捷方式，指着的东西可能在项目文件夹外面，软件不替你打开。可以打开所在文件夹找到它。');
  if([hit.rel,hit.abs,rel].some(noOpen))throw Error('这类文件一打开就会运行，软件不替你打开。可以打开所在文件夹找到它。');
}
function defaultPath(folder,rel){
  const hit=hitOf(folder,rel);if(!hit)throw Error('这个文件不在了。');
  assertCanOpen(hit,rel);
  return hit.abs;
}

// 交给系统做的三件事：在资源管理器中显示（选中它）、用默认应用打开、复制完整路径。文件夹「显示」就是在资源管理器里打开它。
// 自查模式下不真的叫系统（会弹出看得见的窗口、会盖掉用户的剪贴板），只记一笔（blocked 返回 true），回 {blocked:true} 和本来要交给系统的路径。
async function act(op,folder,rel,{shell,clipboard,blocked}){
  const hit=hitOf(folder,rel);if(!hit)throw Error('这个文件不在了，可能被改名、挪走或删掉了。');
  const dir=hit.st.isDirectory();
  if(op==='open')assertCanOpen(hit,rel);
  if(blocked(op==='copy'?'clipboard:preview':op==='reveal'&&!dir?'showItemInFolder:preview':'openPath:preview'))return {ok:true,blocked:true,path:hit.abs};
  if(op==='copy'){clipboard.writeText(hit.abs);return {ok:true};}
  if(op==='reveal'&&(!dir||MAC&&noOpen(hit.rel))){shell.showItemInFolder(hit.abs);return {ok:true};}
  const error=await shell.openPath(hit.abs);if(error)throw Error('打不开：'+error);return {ok:true};
}

// 主进程先按 onProject 解析页面带来的项目，再和文件原属的项目核对。
function register(onProject,{shell,clipboard,blocked}){
  onProject(async(folder,op,o)=>{o=o&&typeof o==='object'?o:{};
    if(!folder||o.folder!==folder)throw Error('项目已经换了，回到那个项目再看。');
    const rel=typeof o.rel==='string'?o.rel:'';
    if(op==='info')return info(folder,rel);
    if(op==='text')return text(folder,rel);
    if(op==='resolve')return resolve(folder,o.items);
    if(op==='reveal'||op==='open'||op==='copy')return act(op,folder,rel,{shell,clipboard,blocked});
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');});
}

module.exports={defaultPath,register,serve,info,text,resolve,resolver,act,kindOf,decode,absRel,tokenOf,versionOf,TEXT_MAX,KINDS,NO_OPEN_LIST};
