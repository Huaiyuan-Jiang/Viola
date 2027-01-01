// 时刻中途往回跳过的 ts、mpg：直播断线重连、几段录像直接接在一起，放到第 20 秒，后面的又从第 15 秒记起。
// 预览从头转，把后面的一直往后接；单取一段、打码照文件里写的时刻取。跳回去的那个时刻以后，两边放的不是同一处：打过的码盖错地方，没打码的也会放出预览里躲开的那几秒。
// 所以出片以前看一遍：时间线用到了那以后的，不出。以前建好的码也照它底下那份原片算。只用到那以前的，画面是对的，照常出。
// 和 plugins/*/clock.py 同一个查法
'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const inside=require('../inside.cjs'),media=require('./media.cjs'),store=require('../post-store.cjs');
const HOW='二',BACK=.1,FAR=2**33/90000/2,SLOW=600000;   // FAR：一下往后跳这么多秒（十三个多小时）的，其实也是往回跳：退到比开头还早的地方，ffmpeg 当成录满二十六个半小时绕回 0，读出来就成了隔着一天多。HOW：第几版查法，写在存盘的名字里，换了查法以前的就不认；BACK：往回多少秒算跳，和 ffmpeg 自己往后接的门槛一样；SLOW：一份最多查多久，8 GB 的放在机械盘上要一两分钟；要比 headless.cjs 的 STALL 短
const SAY='没有导出：「{名字}」能正常看，只是文件里记的时间中途往回跳过。导出的画面会和预览对不上，打过的码也可能遮不住。请先跟小薇说「把 {名字} 转成 mp4，换掉时间线上原来的」，打过码的要重新打，再导出。';

// ffprobe 列出来的每个包 [哪条轨, 解码时刻]：跳回去的那个时刻（文件里写的数），没跳过给 null。要看解码时刻，带 B 帧的显示时刻本来就前后跳。只看第一条画面和第一条声音，预览和出片用的是这两条
function back(rows,mine){const top=new Map();let low=null,gap=Infinity,far=false;
  for(const [i,t] of rows){if(!mine.has(i))continue;const was=top.get(i);
    if(was!==undefined&&t>was+10)gap=Math.min(gap,was);
    if(was!==undefined&&(t<was-BACK||t>was+FAR)){const at=Math.min(t,was);low=low===null?at:Math.min(low,at);far=far||t>was;top.set(i,t);}else{if(low!==null&&t<low)low=t;if(was===undefined||t>was)top.set(i,t);}}
  return {low:far?Math.min(low,gap):low,far};}   // 隔着一天多的那一种，预览让 ffmpeg 自己接（media.cjs 的 makeProxy），前面断过 10 秒以上的也接上了：从那里起就对不上
function listed(text){const mine=new Map(),rows=[];
  for(const line of text.split('\n')){const m=/(?:^|,)(packet|stream),(.*)$/.exec(line.trim());if(!m)continue;const [a,b]=m[2].split(',');
    if(m[1]==='packet'){const t=parseFloat(b);if(Number.isFinite(t))rows.push([a,t]);}
    else if((b==='video'||b==='audio')&&!mine.has(b))mine.set(b,a);}
  return {mine,rows};}
function read(text){const {mine,rows}=listed(text);return rows.length?back(rows,new Set(mine.values())):null;}
// 说跳过的，要不要换平常的读法再问一遍。有的编码器每帧只写显示时刻，快的读法拿它当解码时刻，连着三四个 B 帧的看着就像一直在往回跳。
// 那种只有画面在退，每一下不到两秒。声音也退了的、一下退得多的是真跳过，不再问
function doubtful(text){const {mine,rows}=listed(text);if(back(rows,new Set([mine.get('audio')])).low!==null)return false;let was;
  for(const [i,t] of rows)if(i===mine.get('video')){if(was!==undefined&&!(t>was-2&&t<was+FAR))return false;was=t;}
  return true;}
// 开头明明白白是别的格式：mp4、mkv、flv、avi 这些，不用查。认不出来的不算：监控导出的 mpg 前面多一截自己的头，下载断过的 ts 开头空着几千字节，截掉过开头的 mpg，软件都照样能放
function other(abs){const b=Buffer.alloc(2048);let n=0;try{const f=fs.openSync(abs,'r');try{n=fs.readSync(f,b,0,2048,0);}finally{fs.closeSync(f);}}catch{return false;}
  const at=(i,...l)=>l.some(s=>b.toString('latin1',i,i+s.length)===s);
  return n<1024||at(4,'ftyp','moov','mdat','free','skip','wide','pnot')||at(0,'RIFF','RF64')&&at(8,'AVI ','AVIX','WAVE','WEBP')||at(0,'\x1a\x45\xdf\xa3','FLV','\x30\x26\xb2\x75','OggS','fLaC','ID3','\x89PNG','\xff\xd8\xff','GIF8');}

const dir=()=>path.join(store.userDir(),'时刻查过');   // 查过的记在用户文件夹里，窗口和后台出片认的是同一份
const known=new Map();
// 回 {from}：从文件开头数第几秒起说不准，没跳过的是 null；far：被读成隔着一天多的那一种；读不成、查太久的整个回 null。同一份文件（真实路径、大小、修改时间）只查一次，更新软件以后也认，查法换了才重查
function jump(hit){const sure=media.loose(hit.abs);if(!sure&&other(hit.abs))return Promise.resolve({from:null});
  const name='k'+crypto.createHash('sha1').update(['时刻'+HOW,hit.abs,hit.st.size,hit.st.mtimeMs].join('|')).digest('hex').slice(0,20)+'.json';
  if(known.has(name))return known.get(name);
  const job=(async()=>{const file=path.join(dir(),name);
    try{const got=JSON.parse(fs.readFileSync(file,'utf8'));if(got&&(got.from===null||Number.isFinite(got.from)))return got.far?{from:got.from,far:true}:{from:got.from};}catch{}
    const ask=async(...more)=>{const run=media.run(['-v','error','-protocol_whitelist','file','-format_whitelist',require('./export.cjs').BOXES,...more,'-of','csv',hit.abs],{exe:media.ffprobe(),max:512e6}),late=setTimeout(()=>run.kill(),SLOW);
      let r=null;try{r=await run.promise;}catch{}finally{clearTimeout(late);}return r&&r.code===0&&!r.killed?r.out.toString('latin1'):null;};
    let got={from:null},low=null;const kind=sure?'mpeg':await ask('-show_entries','format=format_name');if(kind===null)return null;
    if(['mpeg','mpegts'].includes(kind.trim().split(',').pop())){
      // 只要每个包自己写着的时刻：不拆包、不补没写的，快好几倍，也不会被补出来的数骗过去
      const want=['-show_entries','packet=stream_index,dts_time:stream=index,codec_type'],said=await ask('-fflags','noparse+nofillin',...want);low=said===null?null:read(said);
      if(low&&low.low!==null&&doubtful(said)){const again=await ask(...want),plain=again===null?null:read(again);low=plain&&plain.low===null?plain:plain&&low;}   // 两遍都说跳过才算
      got=low&&{from:null};}
    // 跳过的换成从文件开头数的秒数。开头那一刻要另问一次：上面那种读法不算它。问不出来的，从头起就当说不准
    if(low&&low.low!==null){const begin=await ask('-show_entries','format=start_time'),start=begin===null?NaN:parseFloat(begin.trim().split(',').pop());got=begin===null?null:{from:Number.isFinite(start)?Math.max(0,low.low-start):0,...(low.far?{far:true}:{})};}
    if(got)try{fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file+'.part',JSON.stringify(got));fs.renameSync(file+'.part',file);}catch{}
    return got;})();
  known.set(name,job);job.then(got=>{if(!got)known.delete(name);});return job;}

// 要拿去出的这一份（model.js 的 flatten 以后的）用到了说不准的地方就抛出来。处理过的那几段换成了成片，照它是原片的哪几秒算
async function check(folder,doc,opts={}){const G=require('./post-guard.cjs'),post=require('./post.cjs'),film=/^后期\//,want=new Map(),at=(m,hi,masked)=>{const x=want.get(m)||{hi:-1,masked:false};want.set(m,{hi:Math.max(x.hi,hi),masked:x.masked||masked});};
  const used=G.parts(doc,opts).filter(p=>p.end>(opts.from??0)+1e-6&&p.start<(opts.to??Infinity)-1e-6),made=used.some(p=>film.test(p.media));
  const pieces=made?(await post.scan(folder)).pieces||[]:[],all=made?G.specs(folder):[];
  for(const p of used){const [,,lo,hi]=p.freeze?[0,0,p.lo,p.lo+.002]:G.within([p.start,p.end,p.lo,p.hi],p,opts);
    if(!film.test(p.media)){at(p.media,hi,false);continue;}
    const q=pieces.find(q=>q.output===p.media&&q.from!=null&&q.media),s=all.find(x=>x.j.out===p.media),t=!q&&s?G.target(s.raw.id,s,all,0,true):null;
    if(q)at(q.media,q.from+hi-(q.out_from||0),true);else if(t)at(t.src,s.j.time==='不变'?t.from0+hi:t.from+t.duration,true);}
  const bad=[],lost=[],wait=opts.slow&&setTimeout(opts.slow,1000);   // slow：查了一秒还没查完，让窗口说一声；step：查完一份叫一次，后台出片靠它知道还在往前走
  let n=0;try{for(const [rel,x] of want){opts.step?.(n++,want.size);const hit=inside.stat(folder,rel);if(!hit||!hit.st.isFile()||media.kindOf(rel)==='image')continue;
    const got=await jump(hit);if(!got){if(x.masked)lost.push(rel);}else if(got.from!==null&&x.hi>got.from+1e-3)bad.push(rel);}}finally{clearTimeout(wait);}
  const names=l=>l.sort().map(x=>x.split('/').pop()).join('、');
  if(bad.length)throw Object.assign(Error(SAY.split('{名字}').join(names(bad))),{code:'CLOCK',files:bad});
  if(lost.length)throw Error('这些素材在项目外、不存在或读不出来，没有开始导出：'+names(lost));}   // 打过码的，查不成就不放行；没打码的照常
module.exports={jump,check,read,doubtful,SAY,SLOW};
