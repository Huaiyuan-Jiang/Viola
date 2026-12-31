// 小薇工程文件（.viola）的外壳：写出去、看一眼、解开，和核里面那份时间线。格式见 工程文件格式.md，共用的名字在 project-ids.cjs。
// 骨子里是 zip，但只写、只认一种写法：不压缩、不加密、没有备注和附加记录，从头到尾一条紧挨一条，到 4 GB 或 65535 条时用 zip64。
// 不压缩，解开的总量就不会超过文件本身；一条紧挨一条，就没有地方重叠、没有地方藏东西。认不准的一律不打开。
// 出错都带 message（能直接给用户看）、code（给程序认）、detail（到底哪里不对，只进日志和考题）。
// 不碰 Electron，node 能直接测。checkDoc、putBack 是同步的，别的都回 Promise。
'use strict';
const fs=require('node:fs');const fsp=fs.promises;const path=require('node:path');const crypto=require('node:crypto');const {crc32}=require('node:zlib');
const M=require('./model.js');const FX=require('./fx.js');const G=require('./grade.js');const P=require('./project-ids.cjs');
const {kindOf}=require('./media.cjs');const {badName}=require('../files/ops.cjs');

// ---- 用户看得到的字都在这两张表里 ----
const SAY={
  NOT_OURS:'这不是小薇工程文件，没有打开。',
  NEWER:'这个小薇工程文件是更新的小薇做的，没有打开。请先更新小薇再试。',
  BROKEN:'这个小薇工程文件不完整，可能没有传完，没有打开。请对方重新发一份。',
  UNSAFE:'这个小薇工程文件里有不安全的内容，没有打开。',
  REPACKED:'这个小薇工程文件被别的软件重新打包过，没有打开。请对方把原来的那一份发给你。',
  TIMELINE:'这个小薇工程文件里的时间线读不出来，没有打开。请对方重新导出一次。',
  STOPPED:'已经停下了。',
  CHANGED:'刚才有文件变了，请再试一次。',
  EXISTS:'这个位置已经有同名文件，没有替换它。请换个位置或改个名字再试。',
  FULL:'要放进去的文件夹不是空的，没有往里放文件。请换一个空文件夹再试。',
  REFUSE:'有一份素材或它的文件名放不进小薇工程文件，没有导出。请检查文件名有没有特殊符号，或改短后再试。',
  CHECK:'生成的小薇工程文件核对不上，已经删掉。可能是硬盘有问题，请换个位置再导出。',
  SPACE:'硬盘空间不够，请腾出一些空间再试一次。',
  MISSING:'要用的文件找不到了，可能被改名、挪走或删掉了。请找回后再试。',
  BUSY:'有文件正被别的程序占用，请先关掉那个程序再试一次。',
  IO:'读写文件时出错了，请再试一次。'};
// 少了的东西叫什么。片段里的一项按名字查，查不到的按片段是画面、声音还是文字说
const WORD=new Map(Object.entries({transition:'转场',effects:'特效',blend:'混合模式',mask:'蒙版',keys:'关键帧',crop:'裁剪',solid:'纯色片段',adjust:'调节片段',blur:'模糊',text:'文字',
  speed:'变速',speed_curve:'变速',reverse:'变速',freeze:'变速',in:'变速',volume:'声音效果',pitch:'声音效果',keep_pitch:'声音效果',label:'颜色标签',group:'组合',shot:'镜名'}));
const KIND_WORD={video:'画面效果',audio:'声音效果',text:'文字样式'};
const CLIP='片段',TRACK='轨道',TRACK_SET='轨道设置',FILTER='滤镜',FILL='画布背景',CANVAS='画布设置',MARK='标记',EPISODE='整集设置';

class Bad extends Error{constructor(code,detail,say){super(SAY[say||code]);this.code=code;this.detail=detail||'';}}
const fail=(code,detail,say)=>{throw new Bad(code,detail,say);};
// 系统报的错（英文、带路径）换成一句能给用户看的
function plainError(e){if(e instanceof Bad)return e;const c=e&&e.code,code=c==='ENOSPC'?'SPACE':c==='ENOENT'?'MISSING':['EACCES','EPERM','EBUSY'].includes(c)?'BUSY':'IO';
  return Object.assign(new Bad(code,String(e&&e.message||e)),{cause:e});}
const stopIf=signal=>{if(signal&&signal.aborted)fail('STOPPED');};

// ---- zip 的几种记录 ----
const LOCAL=0x04034b50,CENTRAL=0x02014b50,END=0x06054b50,END64=0x06064b50,FIND64=0x07064b50;
const U16=0xffff,U32=0xffffffff,UTF8=0x0800;
const MAX_ENTRIES=100000,MAX_DIR=64<<20,MAX_MANIFEST=32<<20,MAX_README=1<<20,MAX_CUBE=128<<20;
const CHUNK=1<<20,HEAD=16384;
const localSize=e=>30+Buffer.byteLength(e.name)+(e.size>=U32?20:0);
// 每一条前面的那一段
function local(e){const n=Buffer.from(e.name),big=e.size>=U32,b=Buffer.alloc(localSize(e));
  b.writeUInt32LE(LOCAL,0);b.writeUInt16LE(big?45:20,4);b.writeUInt16LE(UTF8,6);b.writeUInt16LE(e.time,10);b.writeUInt16LE(e.date,12);b.writeUInt32LE(e.crc,14);
  b.writeUInt32LE(big?U32:e.size,18);b.writeUInt32LE(big?U32:e.size,22);b.writeUInt16LE(n.length,26);b.writeUInt16LE(big?20:0,28);n.copy(b,30);
  if(big){const o=30+n.length;b.writeUInt16LE(1,o);b.writeUInt16LE(16,o+2);b.writeBigUInt64LE(BigInt(e.size),o+4);b.writeBigUInt64LE(BigInt(e.size),o+12);}
  return b;}
// 结尾总目录里的一条。放不下的数写满 F，真的数写在后面的 zip64 附加段里：两个大小、起点，用到哪个写哪个
function central(e){const n=Buffer.from(e.name),big=e.size>=U32,far=e.offset>=U32,extra=(big?16:0)+(far?8:0),b=Buffer.alloc(46+n.length+(extra?extra+4:0));
  b.writeUInt32LE(CENTRAL,0);b.writeUInt16LE(extra?45:20,4);b.writeUInt16LE(extra?45:20,6);b.writeUInt16LE(UTF8,8);b.writeUInt16LE(e.time,12);b.writeUInt16LE(e.date,14);b.writeUInt32LE(e.crc,16);
  b.writeUInt32LE(big?U32:e.size,20);b.writeUInt32LE(big?U32:e.size,24);b.writeUInt16LE(n.length,28);b.writeUInt16LE(extra?extra+4:0,30);b.writeUInt32LE(far?U32:e.offset,42);n.copy(b,46);
  if(extra){let o=46+n.length;b.writeUInt16LE(1,o);b.writeUInt16LE(extra,o+2);o+=4;for(const v of [...(big?[e.size,e.size]:[]),...(far?[e.offset]:[])]){b.writeBigUInt64LE(BigInt(v),o);o+=8;}}
  return b;}
// 文件最后一截：总目录有几条、从哪开始、多长
function ending(count,at,size){const big=count>=U16||at>=U32||size>=U32,b=Buffer.alloc(big?98:22),o=big?76:0;
  if(big){b.writeUInt32LE(END64,0);b.writeBigUInt64LE(44n,4);b.writeUInt16LE(45,12);b.writeUInt16LE(45,14);for(const [v,p] of [[count,24],[count,32],[size,40],[at,48]])b.writeBigUInt64LE(BigInt(v),p);
    b.writeUInt32LE(FIND64,56);b.writeBigUInt64LE(BigInt(at+size),64);b.writeUInt32LE(1,72);}
  b.writeUInt32LE(END,o);b.writeUInt16LE(Math.min(count,U16),o+8);b.writeUInt16LE(Math.min(count,U16),o+10);b.writeUInt32LE(Math.min(size,U32),o+12);b.writeUInt32LE(Math.min(at,U32),o+16);
  return b;}

// ---- 读 ----
async function readAt(h,at,len){const b=Buffer.alloc(len);let n=0;while(n<len){const r=await h.read(b,n,len-n,at+n);if(!r.bytesRead)fail('BROKEN','读到头了');n+=r.bytesRead;}return b;}
async function openFile(file){const h=await fsp.open(file,'r');try{const st=await h.stat({bigint:true});if(!st.isFile())fail('NOT_OURS','不是文件');return {h,size:Number(st.size),stamp:stampOf(st)};}catch(e){await h.close();throw e;}}
const stampOf=st=>[st.size,st.mtimeNs,st.ino].join('|');
// 别人写的 JSON，没解析以前先顺着字节数一遍：套了几层、一个数组几项、一个字符串几个字节、一共几个值。哪样超了当场停，不等整份解析完。
// 这些在主进程里一口气跑完，跑多久整个软件就停多久，所以都有上限；真的工程文件离这些数很远：
// 两万段（MAX_CLIPS）每段二十五项是五十万个值，二十万个关键帧是六十万个；十万字节是三万多个汉字；十万项是素材最多能有几份（MAX_ENTRIES）
const MOST={values:15e5,list:1e5,text:1e5,deep:64};
function weigh(b,say){const items=[0];let values=0,from=-1;const over=what=>fail('UNSAFE',what,say);
  for(let i=0;i<b.length;i++){const c=b[i];
    if(from>=0){if(i-from>MOST.text)over('有一段字太长');if(c===92)i++;else if(c===34)from=-1;}
    else if(c===34)from=i;
    else if(c===44){if(++values>MOST.values)over('东西太多');if(++items[items.length-1]>=MOST.list)over('一列里的东西太多');}
    else if(c===91||c===123){if(items.push(0)>MOST.deep)over('套得太深');}
    else if(c===93||c===125)items.pop();}
  return b;}
const parse=(b,say)=>{weigh(b,say);try{return JSON.parse(b.toString('utf8').replace(/^\ufeff/,''));}catch{return fail('BROKEN','JSON 读不出来',say);}};
// 第一条：工程.json。先只看它，外壳以后换了写法，旧的也认得出是自己的、说得出要更新
async function firstEntry(h,size){const name=Buffer.from(P.MANIFEST),n=30+name.length;if(size<n)fail('NOT_OURS','太小');
  const b=await readAt(h,0,n);if(b.readUInt32LE(0)!==LOCAL||b.readUInt16LE(26)!==name.length||!b.subarray(30).equals(name))fail('NOT_OURS','第一条不是 '+P.MANIFEST);
  if(b.readUInt16LE(8)||b.readUInt16LE(6)!==UTF8)fail('UNSAFE',b.readUInt16LE(6)&1?'加密的':'压缩过的','REPACKED');
  const len=b.readUInt32LE(22);if(len>MAX_MANIFEST)fail('UNSAFE','工程.json 太大');if(n+b.readUInt16LE(28)+len>size)fail('BROKEN','工程.json 不全');
  const data=await readAt(h,n+b.readUInt16LE(28),len);if(crc32(data)!==b.readUInt32LE(14))fail('BROKEN','工程.json 的 CRC 不对');
  const m=parse(data);if(!m||m.format!==P.FORMAT)fail('NOT_OURS','工程.json 的 format 不对');
  if(!whole(m.min_reader)||m.min_reader<1)fail('BROKEN','清单 min_reader');if(m.min_reader>P.VERSION)fail('NEWER','min_reader '+m.min_reader);
  return m;}
// 结尾的总目录：读成 [{name,size,crc,offset,at 内容从哪开始,…}]
async function directory(h,size){const tail=await readAt(h,Math.max(0,size-98),Math.min(98,size)),o=tail.length-22;
  if(o<0||tail.readUInt32LE(o)!==END)fail('BROKEN','结尾不在');
  let count=tail.readUInt16LE(o+10),len=tail.readUInt32LE(o+12),at=tail.readUInt32LE(o+16);
  if((count===U16||len===U32||at===U32)&&tail.length===98&&tail.readUInt32LE(0)===END64)[count,len,at]=[32,40,48].map(p=>Number(tail.readBigUInt64LE(p)));
  if(count>MAX_ENTRIES||len>MAX_DIR||count*46>len)fail('UNSAFE','条数不对');
  if(!(at+len<size))fail('BROKEN','结尾写的和文件对不上');
  const end=ending(count,at,len);if(at+len+end.length!==size||!end.equals(tail.subarray(tail.length-end.length)))fail('BROKEN','结尾写的和文件对不上');
  const dir=await readAt(h,at,len),out=[];let p=0;
  for(let i=0;i<count;i++){if(p+46>len||dir.readUInt32LE(p)!==CENTRAL)fail('BROKEN','目录断了');
    const n=dir.readUInt16LE(p+28),x=dir.readUInt16LE(p+30),q=p+46+n+x+dir.readUInt16LE(p+32);if(q>len)fail('BROKEN','目录断了');
    if(dir.readUInt16LE(p+8)&1)fail('UNSAFE','加密的','REPACKED');
    if(dir.readUInt16LE(p+10))fail('UNSAFE','压缩过的','REPACKED');
    let packed=dir.readUInt32LE(p+20),full=dir.readUInt32LE(p+24),offset=dir.readUInt32LE(p+42);const more=[];for(let k=p+46+n+4;k+8<=p+46+n+x;k+=8)more.push(Number(dir.readBigUInt64LE(k)));
    if(full===U32&&more.length)full=more.shift();if(packed===U32&&more.length)packed=more.shift();if(offset===U32&&more.length)offset=more.shift();
    if(packed!==full)fail('BROKEN','大小对不上');
    let name;try{name=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(dir.subarray(p+46,p+46+n));}catch{fail('UNSAFE','文件名不是 UTF-8');}
    const e={name,size:full,crc:dir.readUInt32LE(p+16),offset,at:0,time:dir.readUInt16LE(p+12),date:dir.readUInt16LE(p+14)};
    // 再照自己的写法写一遍，一个字节都要一样：备注、附加记录、别的标记，凡是我们不写的都不认
    if(!Number.isSafeInteger(full)||!Number.isSafeInteger(offset)||!central(e).equals(dir.subarray(p,q)))fail('UNSAFE','目录里有多余的东西');
    out.push(e);p=q;}
  if(p!==len)fail('UNSAFE','目录里有多余的东西');
  let next=0;for(const e of out){if(e.offset<next)fail('UNSAFE','条目重叠');if(e.offset>next)fail('UNSAFE','条目中间夹着东西');
    e.at=e.offset+localSize(e);next=e.at+e.size;if(next>at)fail('UNSAFE','条目超出范围');}
  if(next!==at)fail('UNSAFE','条目中间夹着东西');
  return out;}

// 看一眼要读几万个小头：一次多读一点存着，挨着的几个不用再读
function near(h,size){let buf=Buffer.alloc(0),from=0;return {read:async(b,o,n,p)=>{
  if(p<from||p+n>from+buf.length){if(n>65536)return h.read(b,o,n,p);const w=Buffer.allocUnsafe(Math.max(0,Math.min(65536,size-p))),r=await h.read(w,0,w.length,p);buf=w.subarray(0,r.bytesRead);from=p;}
  return {bytesRead:buf.copy(b,o,p-from,p-from+n)};}};}

// ---- 名字 ----
const extOf=name=>{const m=/\.([^./\\]+)$/.exec(name);return m?m[1].toLowerCase():'';};
const HIDDEN=/[\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]/;   // 看不见的，和会把后面的字倒过来排、让后缀看着像别的的
// 只许这四处，时间线和素材都只有一层
function placeOf(name){if(name===P.MANIFEST)return 'manifest';if(name===P.README)return 'readme';
  const dir=[P.TIMELINES,P.MEDIA].find(d=>name.startsWith(d+'/'));if(!dir)fail('UNSAFE','不该有的位置：'+name);
  const one=name.slice(dir.length+1),why=badName(one);if(why||HIDDEN.test(one))fail('UNSAFE','文件名不行：'+name);
  if(dir===P.TIMELINES){if(extOf(one)!=='json')fail('UNSAFE','后缀不收：'+name);return 'timeline';}
  if(!kindOf(one)&&extOf(one)!=='cube')fail('UNSAFE','后缀不收：'+name);
  if(!/^\d{3,}_[0-9a-f]{12}\.[0-9a-z]+$/.test(one))fail('UNSAFE','素材的名字不是序号加指纹：'+name);return 'media';}   // 照 project-ids.cjs 的 mediaName 写的才认：名字里写不进话，也写不进 ffmpeg 会当成一串图去读的 %d
function checkNames(entries){if(!entries.length||entries[0].name!==P.MANIFEST)fail('NOT_OURS','第一条不是 '+P.MANIFEST);if(entries.length>MAX_ENTRIES)fail('UNSAFE','条数不对');
  const seen=new Set();let lines=0;
  for(const e of entries){const what=placeOf(e.name),key=e.name.toUpperCase().toLowerCase();if(seen.has(key))fail('UNSAFE','撞名：'+e.name);seen.add(key);
    if(what==='timeline')lines++;
    if(e.size>(what==='manifest'?MAX_MANIFEST:what==='readme'?MAX_README:what==='timeline'?P.MAX_DOC:extOf(e.name)==='cube'?MAX_CUBE:Infinity))fail('UNSAFE','太大：'+e.name);}
  if(lines!==1)fail('UNSAFE','时间线要正好一份');}

// ---- 清单：每个数、每个字符串都验类型和长短 ----
const text=(v,max,min=0)=>typeof v==='string'&&v.length>=min&&v.length<=max&&!/[\u0000-\u001f]/.test(v)&&!HIDDEN.test(v);
const whole=(v,max=Number.MAX_SAFE_INTEGER)=>Number.isSafeInteger(v)&&v>=0&&v<=max;
const real=(v,a,b)=>typeof v==='number'&&v>=a&&v<=b;
const obj=v=>!!v&&typeof v==='object'&&!Array.isArray(v);
const listOf=(v,max,ok)=>v===undefined||Array.isArray(v)&&v.length<=max&&v.every(x=>obj(x)&&ok(x));
const mediaName=v=>{try{return text(v,300,1)&&placeOf(v)==='media';}catch{return false;}};
function checkManifest(m,entries){const need=(ok,what)=>{if(!ok)fail('BROKEN','清单 '+what);};
  need(whole(m.version)&&m.version>=1,'version');need(obj(m.made_by)&&text(m.made_by.app,40)&&(m.made_by.update==null||whole(m.made_by.update)),'made_by');
  need(typeof m.episode==='string'&&P.EPISODE.test(m.episode),'episode');need(typeof m.export==='string'&&P.UUID.test(m.export),'export');need(m.base==null||typeof m.base==='string'&&P.UUID.test(m.base),'base');
  need(text(m.name,200,1),'name');need(typeof m.timeline==='string'&&entries.some(e=>e.name===m.timeline&&placeOf(e.name)==='timeline'),'timeline');
  need(obj(m.canvas)&&real(m.canvas.width,16,8192)&&real(m.canvas.height,16,8192)&&real(m.canvas.fps,1,120),'canvas');need(real(m.duration,0,1e7),'duration');need(['used','whole'].includes(m.mode),'mode');
  need(Array.isArray(m.media)&&m.media.length<=MAX_ENTRIES&&m.media.every(obj),'media');
  for(const x of m.media){need(mediaName(x.file),'media.file');need(typeof x.sha256==='string'&&P.SHA.test(x.sha256),'media.sha256');need(whole(x.size),'media.size');
    need(x.file.includes('_'+x.sha256.slice(0,12)+'.'),'media.file 和指纹');need(x.kind===(kindOf(x.file)||'cube'),'media.kind');   // 是画面还是声音照后缀定：写成图片就能躲过打开时的核对
    need(x.origin==null||obj(x.origin)&&typeof x.origin.export==='string'&&P.UUID.test(x.origin.export)&&mediaName(x.origin.file)&&real(x.origin.at,0,1e7),'media.origin');}
  need(listOf(m.fonts,5000,f=>text(f.name,200,1)&&whole(f.count)),'fonts');need(listOf(m.lost,200,x=>text(x.what,40,1)&&whole(x.count)),'lost');
  need(m.notes===undefined||obj(m.notes)&&Object.values(m.notes).length<=50&&Object.values(m.notes).every(v=>whole(v)),'notes');
  // 清单和包里的文件一份对一份
  const files=new Map(entries.filter(e=>placeOf(e.name)==='media').map(e=>[e.name,e]));
  for(const x of m.media){const e=files.get(x.file);if(!e)fail('BROKEN','清单里有、包里没有：'+x.file);if(e.size!==x.size)fail('BROKEN','清单 media.size');files.delete(x.file);}
  if(files.size)fail('UNSAFE','包里有、清单里没有：'+[...files.keys()][0]);
  return {...m,base:m.base||null,fonts:m.fonts||[],notes:m.notes||{},lost:m.lost||[]};}

// ---- 文件头：里面装的到底是什么，回这种内容能用的后缀；认不出回空的 ----
// media.cjs 那几组后缀，每一种都要在这里按文件头认得出才收；开头 16 KB 里一个控制字符都没有的不收，只有 .cube 本来就是文字。
// 打开时还要再核一遍封装（open-project.cjs 的 measure）。mkv 里带的字体和封面这类附件照收：网上下载的片子里常带着
function mp3Frame(b,o){if(o+4>b.length||b[o]!==0xff||(b[o+1]&0xe0)!==0xe0)return 0;const v=(b[o+1]>>3)&3,rate=b[o+2]>>4,hz=(b[o+2]>>2)&3;if(v===1||((b[o+1]>>1)&3)!==1||!rate||rate===15||hz===3)return 0;
  const kbps=(v===3?[0,32,40,48,56,64,80,96,112,128,160,192,224,256,320]:[0,8,16,24,32,40,48,56,64,80,96,112,128,144,160])[rate];
  return Math.floor((v===3?144:72)*kbps*1000/([44100,48000,32000][hz]/(v===3?1:v===2?2:4)))+((b[o+2]>>1)&1);}
function aacFrame(b,o){if(o+7>b.length||b[o]!==0xff||(b[o+1]&0xf6)!==0xf0||((b[o+2]>>2)&15)>12)return 0;const n=(b[o+3]&3)<<11|b[o+4]<<3|b[o+5]>>5;return n>=7?n:0;}
// 连着两帧都对才算；整份只有一帧的，这一帧正好到结尾
const twoFrames=(frame,b,left)=>{const n=frame(b,0);return n>0&&(n===left||frame(b,n)>0);};
function cubeText(b,all){const s=b.toString('latin1').replace(/^\xef\xbb\xbf/,''),lines=s.split(/\r\n|\n|\r/).map(l=>l.trim());if(!all)lines.pop();
  return !s.includes('\0')&&!/^#EXT/i.test(lines.find(Boolean)||'')&&lines.some(l=>/^LUT_3D_SIZE\s+\d+$/.test(l))&&lines.every(l=>/^(#.*|[A-Z][A-Z0-9_]*(\s.*)?|[-+.\deE]+\s+[-+.\deE]+\s+[-+.\deE]+)?$/.test(l));}
// mp4、mov 这一族是一个接一个的盒子：4 字节写多大，4 字节写叫什么。end 是外面那一层到哪儿为止；最外层的（top）超出文件就不认，里面的照 ffmpeg 那样截到外面那层的尾巴
async function boxAt(read,at,end,top){const b=at+8<=end?await read(at,16):[];if(b.length<8)return null;const n=b.readUInt32BE(0),long=n===1&&b.length===16,size=long?Number(b.readBigUInt64BE(8)):n||end-at,type=b.toString('latin1',4,8);
  return size<(long?16:8)||top&&(at+size>end||!/^[\w\xa9 -]{4}$/.test(type))?null:{type,from:at+(long?16:8),to:Math.min(end,at+size)};}
// 一个盒子一个盒子走到 moov，走不到的放不出来，不收。每一轨的画面都要在这个文件里。
// 一共最多看 5000 个盒子，几十轨的片子也就几百个
async function movie(read,size){let left=5000,tracks=0;const next=(at,end,top)=>left-->0?boxAt(read,at,end,top):null;
  const inside=async o=>{for(let at=o.from,x;(x=await next(at,o.to));at=x.to){if(x.type==='trak')tracks++;if(['trak','mdia','minf','dinf'].includes(x.type)&&!await inside(x))return false;
      if(x.type==='dref')for(let p=x.from+8,e;(e=await next(p,x.to));p=e.to){const d=await read(e.from,Math.min(4096,e.to-e.from));if(!(d[3]&1)&&d.subarray(4).some(Boolean))return false;}}
    return true;};
  for(let at=0,x;(x=await next(at,size,true));at=x.to)if(x.type==='moov')return await inside(x)&&tracks>0&&left>0;
  return false;}
async function sniff(read,size){let at=0,b=await read(0,HEAD);const s=(from,to)=>b.toString('latin1',from,to);
  const cube=async()=>{const long=await read(0,65536);return cubeText(long,long.length===size)?['cube']:[];};
  // ID3 标签后面才是真的内容，跳过去接着认
  let tagged=false;for(let n=0;s(0,3)==='ID3';n++){if(n>8||b.length<10||b.subarray(6,10).some(v=>v&0x80))return [];tagged=true;
    at+=10+(b[6]<<21|b[7]<<14|b[8]<<7|b[9])+(b[5]&0x10?10:0);if(at>=size)return [];b=await read(at,HEAD);}
  if(tagged){const pad=b.findIndex(v=>v!==0);if(pad>0){at+=pad;b=await read(at,HEAD);}}
  if(!b.some(v=>v<9||v>13&&v<32))return tagged?[]:cube();
  if(twoFrames(mp3Frame,b,size-at))return ['mp3'];if(twoFrames(aacFrame,b,size-at))return ['aac'];if(s(0,4)==='fLaC')return ['flac'];
  if(tagged||b.length<12)return [];
  const box=s(4,8),n=b.readUInt32BE(0),hex=b.toString('hex',0,16);
  if(box==='ftyp'){if(n<16||n>HEAD)return [];const brands=[s(8,12)];for(let i=16;i+4<=Math.min(n,b.length);i+=4)brands.push(s(i,i+4));
    if(brands.some(x=>x==='avif'||x==='avis'))return await boxAt(read,n,size,true)?['avif']:[];return !/^(heic|heix|hevc|mif1|msf1)$/.test(brands[0])&&await movie(read,size)?['mp4','m4v','mov','3gp','m4a']:[];}
  if(['moov','mdat','wide','free','skip','pnot'].includes(box))return await movie(read,size)?['mov']:[];   // 老相机、老软件出的 mov 开头没有 ftyp
  if(hex.startsWith('1a45dfa3')){const m=/\x42\x82[^]{1,8}?(webm|matroska)/.exec(s(0,128));return !m?[]:m[1]==='webm'?['webm','mkv']:['mkv'];}
  if(/^(RIFF|RF64|BW64)$/.test(s(0,4))){const what=s(8,12);return what==='WAVE'?['wav']:what==='AVI '?['avi']:what==='WEBP'?['webp']:[];}
  if(hex==='3026b2758e66cf11a6d900aa0062ce6c')return ['wmv','wma'];if(hex.startsWith('464c5601'))return ['flv'];
  if(hex.startsWith('000001ba')||hex.startsWith('000001b3'))return ['mpg','mpeg'];
  if(s(0,4)==='OggS')return s(0,HEAD).includes('OpusHead')?['opus','ogg']:['ogg'];
  // ts 每一包的头四个字节都要像样：0x47 打头，写明带没带内容。192 一包的前面多四个字节是到达时间，有的软件写的是乱的，核不了，靠上面那道「不是文字」
  for(const [step,from] of [[188,0],[192,4],[204,0]]){let k=from,hits=0;while(k+3<b.length&&b[k]===0x47&&b[k+3]&0x30){hits++;k+=step;}if(hits>=5&&k+3>=b.length)return ['ts','mts','m2ts'];}
  if(hex.startsWith('ffd8ff'))return ['jpg','jpeg','jfif'];if(hex.startsWith('89504e470d0a1a0a')&&s(12,16)==='IHDR')return ['png'];if(/^GIF8[79]a/.test(s(0,6)))return ['gif'];
  if(s(0,2)==='BM'&&b.length>18&&[12,40,52,56,64,108,124].includes(b.readUInt32LE(14)))return ['bmp'];
  return cube();}
async function checkHead(name,read,size){const got=await sniff(read,size);if(!got.includes(extOf(name)))fail('UNSAFE','内容和后缀对不上：'+name);}
const reader=(h,at,size)=>(from,len)=>readAt(h,at+from,Math.max(0,Math.min(len,size-from)));
// 打包的人用：这份文件照内容该叫什么后缀，回 ['jpg','jpeg','jfif'] 这样一串，第一个最常用；认不出回 []，这种别往包里放
async function guess(file){let f;try{f=await openFile(file);return await sniff(reader(f.h,0,f.size),f.size);}catch(e){throw plainError(e);}finally{if(f)await f.h.close();}}

// ---- 看一眼 ----
async function look(f,size){const h=near(f,size),raw=await firstEntry(h,size),entries=await directory(h,size);checkNames(entries);const manifest=checkManifest(raw,entries);
  for(const e of entries){const want=local(e),got=await readAt(h,e.offset,want.length);if(!got.equals(want))fail('BROKEN','目录和条目说的不一样：'+e.name);
    if(placeOf(e.name)==='media')await checkHead(e.name,reader(h,e.at,e.size),e.size);}
  return {manifest,entries,total:entries.reduce((n,e)=>n+e.size,0)};}
// 只看目录、清单和每个文件的开头，不读整份：每条内容的 CRC 和指纹在 extract、readEntry 里核。total 是解开以后一共多大
async function inspect(file){let f;try{f=await openFile(file);return {...await look(f.h,f.size),stamp:f.stamp};}catch(e){throw plainError(e);}finally{if(f)await f.h.close();}}
async function readEntry(file,entry,max){let f;try{if(!entry||!whole(entry.size)||!whole(entry.at))fail('BROKEN','没有这一条');if(!(entry.size<=max))fail('UNSAFE','太大：'+entry.name);
    f=await openFile(file);if(entry.at+entry.size>f.size)fail('BROKEN','条目超出范围');const b=await readAt(f.h,entry.at,entry.size);if(crc32(b)!==entry.crc)fail('BROKEN','CRC 不对：'+entry.name);return b;}
  catch(e){throw plainError(e);}finally{if(f)await f.h.close();}}
// 从 h 的 at 起读 size 个字节，一块一块交给 to
async function pump(h,at,size,signal,to){const buf=Buffer.allocUnsafe(Math.min(CHUNK,size)||1);for(let n=0;n<size;){stopIf(signal);const r=await h.read(buf,0,Math.min(CHUNK,size-n),at+n);if(!r.bytesRead)return n;await to(buf.subarray(0,r.bytesRead));n+=r.bytesRead;}return size;}
async function put(h,b,at){let n=0;while(n<b.length)n+=(await h.write(b,n,b.length-n,at+n)).bytesWritten;}

// ---- 解开 ----
// 目标文件夹要是空的（没有就建；先建好的 .creator 不算）。「先看这里.txt」不解出来：那是写给还没装小薇的人看的，对方能在里面写任何话，留在项目里会被成员当成说明去读。整个重新看一遍再解：看和解之间用户可能想了很久，info 只用来认是不是还是那一份。
// 边写边核 CRC 和内容指纹，有一条不对、停下、出错，都把自己放进去的删干净
async function extract(file,info,dir,{signal,onProgress}={}){let f;const made=[];
  try{stopIf(signal);f=await openFile(file);if(!info||info.stamp!==f.stamp)fail('CHANGED','看过以后文件变了');const {manifest,entries,total}=await look(f.h,f.size);
    const st=await fsp.lstat(dir).catch(e=>{if(e.code==='ENOENT')return null;throw e;});
    if(!st){await fsp.mkdir(dir);made.push([dir,true]);}else if(!st.isDirectory()||(await fsp.readdir(dir)).some(n=>n!=='.creator'))fail('FULL');
    for(const one of new Set(entries.flatMap(e=>e.name.split('/').slice(0,-1).map((x,i,a)=>a.slice(0,i+1).join('/'))))){const d=path.join(dir,...one.split('/'));await fsp.mkdir(d);made.push([d,true]);}
    const sha=new Map(manifest.media.map(x=>[x.file,x.sha256]));let done=0;
    for(const e of entries){stopIf(signal);if(e.name===P.README){done+=e.size;if(onProgress)onProgress(done,total);continue;}const to=path.join(dir,...e.name.split('/')),out=await fsp.open(to,'wx');made.push([to,false]);
      try{let crc=0,at=0;const hash=sha.has(e.name)?crypto.createHash('sha256'):null;
        const got=await pump(f.h,e.at,e.size,signal,async b=>{crc=crc32(b,crc);if(hash)hash.update(b);await put(out,b,at);at+=b.length;done+=b.length;if(onProgress)onProgress(done,total);});
        if(got!==e.size)fail('BROKEN','读到头了');if(crc!==e.crc)fail('BROKEN','CRC 不对：'+e.name);if(hash&&hash.digest('hex')!==sha.get(e.name))fail('BROKEN','内容指纹不对：'+e.name);}
      finally{await out.close();}}
    stopIf(signal);return {files:entries.filter(e=>e.name!==P.README).length,bytes:total};}
  catch(e){for(const [p,isDir] of made.reverse())try{if(isDir)await fsp.rmdir(p);else await fsp.rm(p,{force:true,maxRetries:5,retryDelay:100});}catch{}throw plainError(e);}
  finally{if(f)await f.h.close();}}

// ---- 写 ----
const writing=new Set();
const now=()=>{const d=new Date();return {time:d.getHours()<<11|d.getMinutes()<<5|d.getSeconds()>>1,date:Math.max(0,d.getFullYear()-1980)<<9|d.getMonth()+1<<5|d.getDate()};};
// items 是 [{name,data}|{name,file}]，工程.json 不管排第几都写在最前面。动笔以前先照「打开」那一套核名字、清单和文件头：自己写得出来的，自己一定打得开。
// 先写 .part，写完从头读一遍核对，再改成正式名字；已经有同名的不盖。回 {size, sha256 整个文件的指纹, entries 几条}
async function write(out,items,{signal,onProgress}={}){const part=out+'.part',key=path.resolve(part).toLowerCase();let h,mine=false;
  if(writing.has(key))throw new Bad('BUSY','同一个文件正在写');writing.add(key);
  try{stopIf(signal);if(fs.existsSync(out))fail('EXISTS');const stamp=now(),src=new Map();
    const entries=await Promise.all([...items].sort((a,b)=>(b.name===P.MANIFEST)-(a.name===P.MANIFEST)).map(async x=>{const e={name:String(x.name),size:0,crc:0,offset:0,at:0,...stamp};
      if(x.file){const st=await fsp.stat(x.file,{bigint:true});if(!st.isFile())fail('MISSING',x.file);e.size=Number(st.size);src.set(e,{file:x.file,stamp:stampOf(st)});}
      else{const data=Buffer.from(x.data);e.size=data.length;src.set(e,{data});}return e;}));
    // 每次用到都重新打开，和开头那次比：换过、改过、正在变的都认得出
    const using=async(e,fn)=>{const s=src.get(e);if(s.data)return fn({read:async(b,o,n,p)=>({bytesRead:s.data.copy(b,o,p,p+n)})});const f=await openFile(s.file);
      try{if(f.stamp!==s.stamp)fail('CHANGED',s.file);const r=await fn(f.h);if(stampOf(await f.h.stat({bigint:true}))!==s.stamp)fail('CHANGED',s.file);return r;}finally{await f.h.close();}};
    let manifest;try{checkNames(entries);const raw=parse(await using(entries[0],f=>readAt(f,0,entries[0].size)));if(!obj(raw)||raw.format!==P.FORMAT||!whole(raw.min_reader)||raw.min_reader<1)fail('BROKEN','清单 format');
      manifest=checkManifest(raw,entries);for(const e of entries){stopIf(signal);if(placeOf(e.name)==='media')await using(e,f=>checkHead(e.name,reader(f,0,e.size),e.size));}}
    catch(e){throw e instanceof Bad&&['NOT_OURS','UNSAFE','BROKEN'].includes(e.code)?new Bad(e.code,e.detail,'REFUSE'):e;}
    let pos=0;for(const e of entries){e.offset=pos;e.at=pos+localSize(e);pos=e.at+e.size;}
    const dirAt=pos,dirSize=entries.reduce((n,e)=>n+central(e).length,0),size=dirAt+dirSize+ending(entries.length,dirAt,dirSize).length;
    // 写算六成，核算四成；到头了才报满
    let did=0;const step=(n,share)=>{did+=n*share;if(onProgress)onProgress(Math.min(size,Math.floor(did)),size);};
    await fsp.rm(part,{force:true});h=await fsp.open(part,'wx+');mine=true;   // 上次断电留下的 .part 先去掉
    const sha=new Map(manifest.media.map(x=>[x.file,x.sha256]));
    for(const e of entries){await using(e,async from=>{let at=e.at;const hash=sha.has(e.name)?crypto.createHash('sha256'):null;
        const got=await pump(from,0,e.size,signal,async b=>{e.crc=crc32(b,e.crc);if(hash)hash.update(b);await put(h,b,at);at+=b.length;step(b.length,.6);});
        if(got!==e.size||hash&&hash.digest('hex')!==sha.get(e.name))fail('CHANGED',e.name+' 和清单里的指纹、大小对不上');});
      await put(h,local(e),e.offset);}
    await put(h,Buffer.concat([...entries.map(central),ending(entries.length,dirAt,dirSize)]),dirAt);await h.sync();
    for(const [e,s] of src)if(s.file&&stampOf(await fsp.stat(s.file,{bigint:true}))!==s.stamp)fail('CHANGED',e.name);
    const all=crypto.createHash('sha256');try{await look(h,size);let at=0,i=0,crc=0;
      await pump(h,0,size,signal,b=>{all.update(b);const to=at+b.length;
        for(let e;(e=entries[i])&&e.at<=to;i++){const end=e.at+e.size,a=Math.max(at,e.at),z=Math.min(to,end);if(a<z)crc=crc32(b.subarray(a-at,z-at),crc);if(end>to)break;if(crc!==e.crc)fail('BROKEN','写完核对 '+e.name);crc=0;}
        at=to;step(b.length,.4);});if(i<entries.length||at!==size)fail('BROKEN','写完核对');}
    catch(e){if(e.code==='STOPPED')throw e;throw new Bad('BROKEN',e.detail||String(e),'CHECK');}
    await h.close();h=null;stopIf(signal);if(fs.existsSync(out))fail('EXISTS');await fsp.rename(part,out);mine=false;if(onProgress)onProgress(size,size);
    return {size,sha256:all.digest('hex'),entries:entries.length};}
  catch(e){throw plainError(e);}
  finally{if(h)await h.close().catch(()=>{});if(mine)await fsp.rm(part,{force:true,maxRetries:5,retryDelay:100}).catch(()=>{});writing.delete(key);}}

// ---- 里面那份时间线 ----
// 打包时本来就去掉的几样：别人塞回来也不要（有的指到包外面，有的软件原样收、没整理过）
const OFF_DOC=['changes','updated_by','last_edit','source','post_off','saved_presets','card_defaults'],OFF_CLIP=['shot_source','compound','post_off'];
// 整集里软件自己管的几项，不拿来比
const OWN_DOC=new Set([...OFF_DOC,'format','version','about','name','revision','updated_at','episode_id','media','tracks','canvas','markers']);
const MAX_LAYERS=200;   // 一条轨上最多叠几层。normalize 把叠着的挪到新轨上，叠几层就多几条轨，几千条轨页面画不动
const RISKY=new Set(['__proto__','constructor','prototype']);
// 一份时间线最多能有多少关键帧、特效，一个名字最多几个字。软件自己给一条属性最多打两百多个关键帧，照着画面一帧打一个的，60 帧的片子五万个够打近十四分钟；整份二十万个，是正常大片子的好几倍，整理一遍还在一秒以内。
// 一段最多认 8 个特效，多留的给以后的版本。名字和清单里的一样，最长 200 字：会原样显示在页面上
const MOST_KEYS=5e4,ALL_KEYS=2e5,MOST_FX=100,ALL_FX=1e5,MOST_NAME=200;
const ID=/^[^\u0000-\u001f"'\\<>]{1,80}$/;   // 编号会拼进页面找片段用的那一句里，带引号、反斜杠的换一个新的
const own=(o,k)=>Object.hasOwn(o,k)?o[k]:undefined;
const empty=v=>v==null||v===false||v===0||v===''||typeof v==='object'&&!Object.keys(v).length;
// 原文里的 v，在整理过的 n 里是不是都还在。四舍五入、颜色大小写不算变
function kept(v,n){if(typeof v==='number'&&typeof n==='number')return Math.abs(v-n)<=1e-5*Math.max(1,Math.abs(v));
  if(typeof v==='string'&&typeof n==='string')return v===n||/^#[0-9a-f]{6}$/i.test(v)&&v.toLowerCase()===n.toLowerCase();
  if(Array.isArray(v))return Array.isArray(n)&&v.length===n.length&&v.every((x,i)=>kept(x,n[i]));
  if(obj(v))return obj(n)&&Object.keys(v).every(k=>kept(v[k],own(n,k)));return v===n;}
// 原文 raw 比整理过的 n 多了、变了的，一处一处交给 add(哪一项, 原样, 整理后剩下的)。两边都是一组设置就往里再比一层，路径用 / 隔开
function differ(raw,n,add,at='',skip){for(const k of Object.keys(raw)){if(RISKY.has(k)||k.includes('/')||skip&&skip.has(k))continue;const v=raw[k],x=own(n,k);if(v===undefined||kept(v,x))continue;
  if(obj(v)&&obj(x))differ(v,x,add,at+k+'/');else add(at+k,v,x);}}
const wordOf=(kind,key)=>{const top=key.split('/')[0];return kind!=='text'&&(G.FIELDS.includes(top)||['brightness','contrast','saturation'].includes(top))?'调色':/^alpha_/.test(top)?'渐显渐隐':/^fade_/.test(top)&&kind!=='text'?'声音效果':
  ['x','y','scale','rotation','opacity','flip_h','flip_v'].includes(top)?'位置和大小':WORD.get(top)||KIND_WORD[kind];};
const lostEffects=v=>!Array.isArray(v)?1:v.filter((e,i)=>{const c=i<8&&FX.cleanEffects([e]);return !c||!kept(e,c[0]);}).length||1;
// 几处合起来数：[{what,count}]
function tally(fields){const n=new Map();for(const f of fields)if(f.count>0)n.set(f.what,(n.get(f.what)||0)+f.count);return [...n].map(([what,count])=>({what,count}));}
// 整理一遍，比出这一版留不住的。每一处原样收成一项 fields，以后更新了用 putBack 放回去：
//   {clip:'片段编号', key:'transition', value:原样, was:这一版剩下的样子, what:'转场', count:1}   片段里的一项。key 里的 / 是往里一层，比如 keys/mask.x
//   {track:'轨道编号', key, …}                      轨道上的一项
//   {key:'canvas/fill', …}                          整集的一项（没有 clip、没有 track）
//   {track:'轨道编号', key:'clips', value:整段}      整段认不出的片段，从第几秒开始在它自己身上
//   {key:'tracks', value:整条, after:'前一条轨道的编号' 或 null}   整条认不出的轨道，连同里面的片段
// count 是说给用户听时算几处：同一段的同一类只算一处，特效按个数；没写什么内容的（false、0、空的）收着，但是不算少了东西，记 0。lost 就是 fields 按 what 加起来。
// d 会被改（补编号）
function compare(d){const ids=new Set(),cids=new Set(),fields=[];
  // 先把编号补齐、去重，整理前后才对得上哪段是哪段
  const name=(x,seen,p)=>{if(typeof x.id!=='string'||!x.id||seen.has(x.id))x.id=M.uid(p);seen.add(x.id);};
  for(const t of d.tracks)if(obj(t)){name(t,ids,'t');for(const c of Array.isArray(t.clips)?t.clips:[])if(obj(c))name(c,cids,'c');}
  const doc=M.normalize(d).doc,tracks=new Map(doc.tracks.map(t=>[t.id,t])),clips=new Map(doc.tracks.flatMap(t=>t.clips.map(c=>[c.id,c])));let after=null;
  for(const t of d.tracks){if(!obj(t))continue;const nt=tracks.get(t.id);if(!nt){fields.push({key:'tracks',value:t,after,what:TRACK,count:1});after=t.id;continue;}after=t.id;
    differ(t,nt,(key,value,was)=>fields.push({track:t.id,key,value,was,what:TRACK_SET,count:empty(value)?0:1}),'',new Set(['id','clips','main','keep']));
    for(const c of Array.isArray(t.clips)?t.clips:[]){if(!obj(c))continue;const nc=clips.get(c.id);if(!nc){fields.push({track:t.id,key:'clips',value:c,what:CLIP,count:1});continue;}const said=new Set();
      differ(c,nc,(key,value,was)=>{const what=wordOf(t.kind,key),count=empty(value)||said.has(what)?0:key==='effects'?lostEffects(value):1;if(count)said.add(what);fields.push({clip:c.id,key,value,was,what,count});},'',new Set(['id']));}}
  const top=(key,value,was)=>fields.push({key,value,was,what:key.startsWith('canvas/fill')?FILL:key.startsWith('canvas')?CANVAS:key==='markers'?MARK:EPISODE,count:empty(value)?0:1});
  differ(d,doc,top,'',OWN_DOC);if(obj(d.canvas))differ(d.canvas,doc.canvas,top,'canvas/');if(Array.isArray(d.markers)&&!kept(d.markers,doc.markers))top('markers',d.markers,doc.markers);
  return {doc,fields};}
// 同一时刻最多叠了几层
function layers(clips){const from=[],to=[];for(const c of clips)if(obj(c)&&Number.isFinite(c.duration)&&c.duration>0){const s=Math.max(0,Number.isFinite(c.start)?c.start:0);from.push(s);to.push(s+c.duration);}
  from.sort((a,b)=>a-b);to.sort((a,b)=>a-b);let most=0,j=0;for(let i=0;i<from.length;i++){while(to[j]<=from[i]+M.EPS)j++;most=Math.max(most,i-j+1);}return most;}
// raw：时间线原文（对象，或者没解析的 Buffer、文字）。files：包里有哪些素材，清单的 media、inspect 的 entries、一串名字都行。
// 回 {doc 整理好的, lost:[{what,count}] 这一版显示不出来的, fields 收起来的原样, dropped 指到包外面、去掉了几处, missing:[{what,count}] 去掉的是什么（片段、滤镜、画布背景）}
// 同一版自己导、自己开，lost 是空的
function checkDoc(raw,files){try{
    let s=raw;if(obj(raw)&&!Buffer.isBuffer(raw))s=JSON.stringify(raw);if(s==null||Buffer.byteLength(s)>P.MAX_DOC)fail('UNSAFE','时间线太大','TIMELINE');
    const d=parse(Buffer.from(s),'TIMELINE');if(!obj(d)||d.format!==M.FORMAT||!Array.isArray(d.tracks))fail('BROKEN','不是时间线','TIMELINE');
    let count=0;for(const t of d.tracks)count+=obj(t)&&Array.isArray(t.clips)?t.clips.length:0;if(count>P.MAX_CLIPS)fail('UNSAFE','片段太多','TIMELINE');if(d.tracks.length>1000)fail('UNSAFE','轨道太多','TIMELINE');
    if(Array.isArray(d.markers)&&d.markers.length>P.MAX_CLIPS)fail('UNSAFE','标记太多','TIMELINE');
    let keys=0,fx=0;const named=v=>{if(typeof v==='string'&&v.length>MOST_NAME)fail('UNSAFE','名字太长','TIMELINE');},renew=x=>{if(typeof x.id==='string'&&(!ID.test(x.id)||RISKY.has(x.id)))delete x.id;};named(d.name);
    for(const t of d.tracks)if(obj(t)){named(t.name);renew(t);for(const c of Array.isArray(t.clips)?t.clips:[])if(obj(c)){named(c.font);renew(c);
      const k=Object.values(obj(c.keys)?c.keys:{}).reduce((n,a)=>n+(Array.isArray(a)?a.length:0),0),e=Array.isArray(c.effects)?c.effects.length:0;keys+=k;fx+=e;
      if(k>MOST_KEYS||keys>ALL_KEYS)fail('UNSAFE','关键帧太多','TIMELINE');if(e>MOST_FX||fx>ALL_FX)fail('UNSAFE','特效太多','TIMELINE');}}
    const have=new Set([...files].map(x=>typeof x==='string'?x:x.file||x.name).filter(mediaName)),missing=[],gone=what=>{missing.push({what,count:1});};
    for(const k of OFF_DOC)delete d[k];if(obj(d.media))for(const [k,v] of Object.entries(d.media))if(!have.has(k))delete d.media[k];else if(obj(v))delete v.reversed;
    if(obj(d.canvas)&&obj(d.canvas.fill)&&typeof d.canvas.fill.media==='string'&&!(have.has(d.canvas.fill.media)&&kindOf(d.canvas.fill.media)==='image')){delete d.canvas.fill;gone(FILL);}
    for(const t of d.tracks){if(!obj(t)||!Array.isArray(t.clips))continue;if(layers(t.clips)>MAX_LAYERS)fail('UNSAFE','叠得太多','TIMELINE');
      // 字幕、纯色、调节片段没有素材，不算指到包外面
      t.clips=t.clips.filter(c=>{if(!obj(c)||t.kind==='text'||typeof c.media!=='string'||!c.media||have.has(c.media)&&kindOf(c.media))return true;gone(CLIP);return false;});
      for(const c of t.clips)if(obj(c)){for(const k of OFF_CLIP)delete c[k];if(typeof c.lut==='string'&&!(have.has(c.lut)&&extOf(c.lut)==='cube')){delete c.lut;delete c.lut_mix;if(obj(c.keys))delete c.keys.lut_mix;gone(FILTER);}}}
    const {doc,fields}=compare(d);return {doc,lost:tally(fields),fields,dropped:missing.length,missing:tally(missing)};}
  catch(e){if(e instanceof Bad)throw e;throw Object.assign(new Bad('BROKEN',String(e&&e.message||e),'TIMELINE'),{cause:e});}}   // 套了几万层的 JSON 会把栈撑满

// 更新以后，把收起来的放回去。用户后来自己改过的那一处听用户的；那一段已经删掉的先留着，不算少。
// 回 {doc, back:[{what,count}] 这次放回来的, lost:[{what,count}] 还是认不出的, fields 接着收着的}。这一版还是认不出时，doc 和传进来的一样，back 是空的
function putBack(doc,fields){const d=M.clone(doc),copy=v=>JSON.parse(JSON.stringify(v)),wait=[],used=[];
  const tracks=new Map(d.tracks.map(t=>[t.id,t])),clips=new Map(d.tracks.flatMap(t=>t.clips.map(c=>[c.id,c])));
  for(const f of Array.isArray(fields)?fields:[]){if(!obj(f)||typeof f.key!=='string'||f.value===undefined)continue;
    if(f.key==='tracks'&&!f.clip&&!f.track){if(!obj(f.value)||tracks.has(f.value.id))continue;const i=d.tracks.findIndex(t=>t.id===f.after);const t=copy(f.value);d.tracks.splice(f.after==null?0:i<0?d.tracks.length:i+1,0,t);tracks.set(t.id,t);used.push(f);continue;}
    if(f.key==='clips'&&f.track){const t=tracks.get(f.track);if(!t)wait.push(f);else if(obj(f.value)&&!clips.has(f.value.id)){t.clips.push(copy(f.value));clips.set(f.value.id,f.value);used.push(f);}continue;}
    let host=f.clip?clips.get(f.clip):f.track?tracks.get(f.track):d;if(!host){wait.push(f);continue;}
    const way=f.key.split('/'),last=way.pop();if([...way,last].some(k=>RISKY.has(k)))continue;for(const k of way)host=obj(host)?own(host,k):null;if(!obj(host))continue;
    const cur=own(host,last);if(f.was===undefined?empty(cur):kept(f.was,cur)){host[last]=copy(f.value);used.push(f);}
    // 特效后来被改过：改过的照旧，当时认不出的那几个接在后面
    else if(last==='effects'&&Array.isArray(cur)&&Array.isArray(f.value)){const was=Array.isArray(f.was)?f.was:[];const more=f.value.filter(e=>obj(e)&&!was.some(w=>w.kind===e.kind)&&!cur.some(w=>w.kind===e.kind));if(more.length){host.effects=cur.concat(copy(more)).slice(0,8);used.push(f);}}}
  const r=compare(d),left=new Map(tally(r.fields).map(x=>[x.what,x.count])),back=tally(used).map(x=>({what:x.what,count:x.count-(left.get(x.what)||0)})).filter(x=>x.count>0);
  return {doc:r.doc,back,lost:tally(r.fields),fields:[...r.fields,...wait]};}

module.exports={write,inspect,readEntry,extract,checkDoc,putBack,guess,plainError};
