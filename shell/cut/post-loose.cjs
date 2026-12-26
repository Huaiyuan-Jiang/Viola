// 时间线上放着的画面，一层层数下去是哪份原片的哪几秒、里面带着哪几件后期。两处用它：
// 1）导出前只提醒、不拦的：打过码、去过水印的那几秒，放出来的画面却没带着，而用户还没点过「用这一版」（loose）。点过的由 post-guard.cjs 停下来，这里不说；退回了的是真不要，也不说。
// 2）post-guard.cjs 认从原片另外做出来的新文件（补帧、切片段）：项目里 .creator/来历/ 记着它是哪份素材的哪几秒。
// 项目里没有遮挡的，看完后期的活.json 就回去，别的都不读。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const inside=require('../inside.cjs');const post=require('./post.cjs');const M=require('./model.js');
const HIDES={'打码':'打过码','去水印':'去过水印','消除':'擦掉过东西','去掉':'去掉过东西'};
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),pos=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0;
// 这一件是不是遮挡：打码、去水印、消除，和自己写脚本声明了「去掉」的。是就回叫什么（和插件 plugins/post/tile_cover.py 的 hides 同一个意思）
function hides(raw){const word=String(raw.note||'').split(' ')[0];return word!=='去掉'&&HIDES[word]?word:obj(raw.intent)&&raw.intent.what==='去掉'?'去掉':'';}
const keyOf=rel=>{const k=post.clean(rel);return k&&post.keyOf(k);};
const FROM=['.creator','来历'];
// 从素材另外做出来的新文件记下的来历。只认写得完整的；很大的素材没记指纹（空的），要比的时候才算
function made(folder){const out=[];let dir=folder,names=[];
  try{for(const part of FROM){dir=path.join(dir,part);if(!fs.lstatSync(dir).isDirectory())return out;}names=fs.readdirSync(dir).filter(n=>/^[0-9a-f]{16}\.json$/.test(n)).slice(0,5000);}catch{return out;}
  for(const n of names){try{const f=path.join(dir,n),st=fs.lstatSync(f);if(!st.isFile()||st.size>1<<20)continue;const x=JSON.parse(fs.readFileSync(f,'utf8'));
    if(x.kind==='creator.from'&&/^[0-9a-f]{64}$/.test(x.sha256)&&pos(x.size)&&Array.isArray(x.pieces)&&x.pieces.every(p=>obj(p)&&typeof p.file==='string'&&/^([0-9a-f]{64})?$/.test(p.sha256)&&[p.size,p.from,p.at,p.long].every(pos)&&p.speed>0))out.push(x);}catch{}}
  return out;}

// 很大的素材没有整份的指纹，记的是大小加均匀取的五段各 1 MB：和插件 masked.py 的 _quick 是同一种算法
const quicks=new Map();
function quick(h){const k=[h.abs,h.st.size,h.st.mtimeMs].join('|');if(quicks.has(k))return quicks.get(k);let out='';const one=1<<20,size=h.st.size,sum=crypto.createHash('sha256').update(String(size));let fd=null;
  try{fd=fs.openSync(h.abs,'r');for(let i=0;i<5;i++){const at=Math.floor(Math.max(0,size-one)*i/4),b=Buffer.alloc(Math.min(one,size-at));let n=0;while(n<b.length){const got=fs.readSync(fd,b,n,b.length-n,at+n);if(!got)break;n+=got;}sum.update(b.subarray(0,n));}out=sum.digest('hex');}catch{}finally{if(fd!=null)try{fs.closeSync(fd);}catch{}}
  if(quicks.size>500)quicks.clear();quicks.set(k,out);return out;}

// 用户点了「用」的几件里，软件自动带着、用户自己还没点过的遮挡：{编号: {up 带着它的是哪一件, spec}}。他看见遮着、点了头，就是也要它：它管的每一秒，出片前都照点过「用」的来看（post-guard.cjs）。
// 只看换进原片里去的那种（防抖、降噪）；改了时长的、单独一层的人物不换原片，用户点它说的不是原片那几秒
function rides(all,decs){const out=new Map();for(const s of all){if(s.away||!s.j.carried||(decs[s.raw.id]||{}).state!=='用'||s.j.time!=='不变'||/透明人物层$/.test(String(s.raw.note||'')))continue;
    for(const no of Object.keys(s.j.carried.took)){const x=all.find(y=>!y.away&&y.raw.id===no);if(x&&!decs[no]&&!x.j.auto&&hides(x.raw)&&!out.has(no))out.set(no,{up:s.raw.id,spec:x.j.specSha});}}
  return out;}

// all 是项目里每一件后期 [{dir, raw, j}]（post.readRaw 读出来的），decs 是用户对每一件的决定
function book(folder,all,decs={}){
  const films=new Map(),ids=new Map();let notes=null;
  for(const s of all){if(s.away)continue;ids.set(s.raw.id||s.dir,s);for(const at of ['后期/'+s.dir,path.posix.dirname(s.j.out)])for(const n of ['成片.mp4','人物层.mov']){const k=keyOf(at+'/'+n);if(k&&!films.has(k))films.set(k,s);}}
  const file=rel=>{const k=post.clean(rel);return k?post.fileAt(folder,k):null;},sum=async rel=>{const h=file(rel);return h?post.hash(folder,h):null;};
  const from=async(rel,sha)=>{notes=notes||made(folder);if(!notes.length)return [];if(!sha){const h=file(rel);if(!h||!notes.some(x=>x.size===h.st.size))return [];sha=await post.hash(folder,h);}return (notes.find(x=>x.sha256===sha)||{pieces:[]}).pieces;};
  // 上面那件记着它用的是哪一份（known），现在放着的还是不是它。码重跑过以后，早先拿它做的里面还是旧的那份。读不出、没记指纹的一律不算
  const still=async(rel,known)=>{if(known.sha)return known.sha===await sum(rel);if(!known.size)return true;const h=file(rel);return !!h&&!!known.quick&&h.st.size===known.size&&quick(h)===known.quick;};
  // 这一件的画面里真带着的是哪几件：一层层往下数，数到对不上的那一层为止
  async function intact(id){const got=[];for(let s=ids.get(id);s&&!got.includes(s.raw.id||s.dir);){got.push(s.raw.id||s.dir);const low=films.get(keyOf(s.j.src));if(!low||!await still(s.j.src,{sha:s.j.srcSha}))break;s=low;}return got;}
  // rel 的第 lo 到 hi 秒（从文件开头数）是哪份素材的哪几秒。中间每一层新做的文件也各列一条：码可能就打在那一层上。
  // 每一条：{rel, sha 还没算过是空的, size, lo, hi, chain 一路上是哪几件后期, stale 也接在下面、可用的是重做以前的那一份, exact 秒数对不对得上（变过速的对不上，整段都算）, m 对着最上面那份的哪几秒,
  // made 隔着哪一份另外做出来的新文件, on 那份新文件上面还做了哪几件, head、tail 这一头是不是新文件自己的头尾}
  async function layers(rel,lo,hi,known={},chain=[],exact=true,m=[lo,hi],way={stale:[],made:'',on:[],head:false,tail:false},deep=0,out=[]){
    if(deep>64)return out;const s=films.get(keyOf(rel)),id=s&&(s.raw.id||s.dir);
    if(s&&!chain.includes(id)&&!way.stale.includes(id)){const start=Number(s.raw.source.start),at=s.j.first-(Number.isFinite(start)?start:0),ok=!way.stale.length&&await still(rel,known);
      if(s.j.time!=='不变'){lo=0;hi=s.j.frames*s.j.fd;exact=false;}
      return layers(s.j.src,lo+at,hi+at,{sha:s.j.srcSha,size:s.j.srcSize},ok?[...chain,id]:chain,exact,m,ok?way:{...way,stale:[...way.stale,id]},deep+1,out);}
    out.push({rel,sha:known.sha||'',size:known.size||0,quick:known.quick||'',lo,hi,chain,exact,m,...way});
    for(const p of await from(rel,known.sha)){const end=p.at+p.long,a=Math.max(lo,p.at),b=Math.min(hi,end),on=x=>m[0]+(x-lo)/(hi-lo)*(m[1]-m[0]);
      if(b>a)await layers(p.file,p.from+(a-p.at)*p.speed,p.from+(b-p.at)*p.speed,{sha:p.sha256,size:p.size,quick:typeof p.quick==='string'?p.quick:''},chain,exact,exact?[on(a),on(b)]:m,
        {stale:way.stale,made:way.made||rel,on:way.made?way.on:[...chain,...way.stale],head:lo<=p.at+1e-4||way.head,tail:hi>=end-1e-4||way.tail},deep+1,out);}
    return out;}
  // 画面里带着哪几件：一路上的每一件，和它们写明重做的（post --redo）。旧的那件后来又改过、又重跑过的，说不准遮的还是不是同一处，不算
  async function has(chain){const got=new Set(chain);for(const id of chain){const s=ids.get(id);for(const no of s?s.j.redo:[]){const was=s.j.took[no],old=ids.get(no);
    if(obj(was)&&old&&was.spec===old.j.specSha&&was.out&&was.out===await sum('后期/'+old.dir+'/成片.mp4'))got.add(no);}}return got;}
  // 这一条是不是 base 那一份素材：指纹一样。没有整份指纹的（很大的素材），先比大小，一样大才找出文件来算；改过名的照另一份写的地方找。
  // 文件都不在了、比不出来的，大小一样就当是同一份：多问一句不要紧，不能当没事
  async function same(x,base){if(x.sha)return x.sha===base.sha;if(!x.size){const h=file(x.rel);if(!h||base.size&&h.st.size!==base.size)return false;x.sha=await post.hash(folder,h)||'';return x.sha===base.sha;}   // 直接问的这一份，现在放着的就是它
    if(base.size&&x.size!==base.size)return false;
    for(const rel of new Set([x.rel,base.rel||base.src||''])){const h=file(rel);if(!h||h.st.size!==x.size||x.quick&&quick(h)!==x.quick)continue;x.sha=await post.hash(folder,h)||'';if(x.sha)return x.sha===base.sha;}
    return !!base.size;}
  return {layers,has,same,sum,intact};}
// 这一截（layers 给的一条）带没带到素材的第 from 到 to 秒，fd 是一帧多长：回叠着的 [x0, x1]，没带到回 null。
// 另外做出来的新文件是一帧一帧切的，切到哪一秒，那以前开始的每一帧都在里面：末尾只带进一帧也算露；开头落在一帧中间的，那一帧不在里面
function touch(x,from,to,fd){const x0=Math.max(x.lo,from),x1=Math.min(x.hi,to),near=!x.made?.5*fd:x.tail&&x0>x.lo?.002:x.head&&x1<x.hi?.98*fd:.5*fd;return x1-x0>Math.min(near,.6*(x.hi-x.lo))?[x0,x1]:null;}

function specs(folder){const out=[];for(const d of inside.list(folder,'后期')){const got=d.dir&&post.readRaw(folder,'后期/'+d.name);if(got)out.push({dir:d.name,...got});}return out;}
// 这一截露着的 [x0, x1]（那份素材的秒）是时间线上的哪几秒。p 是 post-guard.cjs 的 parts 给的一截
function when(p,x,x0,x1){if(p.freeze||!x.exact)return [p.start,p.end];
  const on=v=>x.m[0]+(v-x.lo)/(x.hi-x.lo)*(x.m[1]-x.m[0]),a=on(x0),b=on(x1);
  return p.reverse?[p.start+(p.hi-b)/p.speed,p.start+(p.hi-a)/p.speed]:[p.start+(a-p.lo)/p.speed,p.start+(b-p.lo)/p.speed];}
// 上面的画面轨道用不透明的画面把整个画布盖住的那几秒：底下露不露都看不见。带透明的格式、动过位置和透明度的、有转场的，一律当成没盖住
function hidden(doc){const out=[],W=doc.canvas.width,H=doc.canvas.height,num=(x,d)=>Number.isFinite(x)?x:d;
  (doc.tracks||[]).forEach((t,lane)=>{if(!t||t.kind!=='video'||t.hidden)return;for(const c of t.clips||[]){const m=c&&c.media&&(doc.media||{})[c.media];
    if(!c||c.hidden||c.solid||!m||!(m.width>0&&m.height>0)||!/\.(mp4|m4v|jpe?g|bmp)$/i.test(c.media)||c.keys||c.blend||c.transition||M.maskOf(c)||num(c.blur,0)>0||c.alpha_in>0||c.alpha_out>0||num(c.opacity,1)<1||num(c.rotation,0)%360)continue;
    const o=M.layout(c,m.width,m.height,W,H);if(o.cx-o.w/2<=.5&&o.cy-o.h/2<=.5&&o.cx+o.w/2>=W-.5&&o.cy+o.h/2>=H-.5)out.push({lane,a:c.start,b:c.start+c.duration});}});
  return out;}
function minus(spans,cuts){for(const [a,b] of cuts)spans=spans.flatMap(([x,y])=>b<=x||a>=y?[[x,y]]:[[x,Math.min(a,y)],[Math.max(b,x),y]].filter(([p,q])=>q-p>1e-3));return spans;}

// 回 [{from, to, file, jobs:[[编号, 名字, 叫什么]], raw 放的就是原片}]，按时间先后。只看画面，只看这一次要导出的那几秒
async function loose(folder,doc,opts={}){if(opts.sound==='wav'||opts.sound==='mp3')return [];
  const all=specs(folder),mine=all.filter(s=>hides(s.raw)&&s.raw.auto!==true);if(!mine.length)return [];
  const G=require('./post-guard.cjs'),decs=post.decisions(folder),b=book(folder,all,decs),film=s=>'后期/'+s.dir+'/成片.mp4';
  const asked=new Set((await require('../post-moved.cjs').settle(folder).catch(()=>[])).map(x=>x.id)),taken=new Set([...all.filter(s=>(decs[s.raw.id]||{}).state==='用').map(s=>s.raw.id),...rides(all,decs).keys()]);   // 用户点过「用」的，和它自动带着的：由 post-guard.cjs 管
  const over=[];for(const s of all)if(taken.has(s.raw.id)&&!s.away&&s.j.redo.length){const [x]=await b.layers(film(s),0,s.j.frames*s.j.fd);if(x)over.push({x,has:await b.has([s.raw.id])});}   // 写明重做了旧的哪一件：旧的那件只剩它没接过去的几秒要说
  const masks=[];for(const s of mine){const id=s.raw.id,d=decs[id];if(!id||taken.has(id)||asked.has(id))continue;const now=await b.sum(film(s));if(!now||d&&d.state==='退回'&&String(d.output_sha256).toLowerCase()===now)continue;
    const [base]=await b.layers(film(s),0,s.j.frames*s.j.fd);if(base)masks.push({id,name:String(s.raw.name||'')||id.slice(4)||id,kind:hides(s.raw),fd:s.j.fd,base,has:await b.has(base.chain)});}
  if(!masks.length)return [];
  const top=hidden(doc),lo=Number.isFinite(opts.from)?opts.from:0,hi=Number.isFinite(opts.to)?opts.to:Infinity,rows=[],home=new Set();   // home：码做在上面的那一份，这一集里就放着它。只放着从它另外做出来的，不算
  for(const p of G.parts(doc,opts)){if(p.silent)continue;
    for(const x of await b.layers(p.media,p.lo,Math.max(p.hi,p.lo+.001))){const have=await b.has(x.chain);let lost=[];
      for(const m of masks){if(keyOf(x.rel)===keyOf(m.base.rel)&&(p.post||x.rel===p.media))home.add(m.id);const on=!have.has(m.id)&&touch(x,m.base.lo,m.base.hi,m.fd);if(!on||!await b.same(x,m.base))continue;   // 秒数除不尽，叠着不到半帧的不算
        for(const [a,z] of minus([on],over.filter(o=>o.has.has(m.id)&&o.x.sha===m.base.sha).map(o=>[o.x.lo-m.fd/2,o.x.hi+m.fd/2])))lost.push({m,a,b:z});}
      lost=lost.filter(l=>!lost.some(o=>o!==l&&o.m.has.has(l.m.id)&&!l.m.has.has(o.m.id)&&o.a<=l.a+.05&&o.b>=l.b-.05));   // 已经被后来那件带着的，只说后来那件
      for(const l of lost){const [s0,s1]=when(p,x,l.a,l.b);
        for(const [from,to] of minus([[Math.max(s0,lo),Math.min(s1,hi)]].filter(([u,v])=>v-u>1e-3),top.filter(o=>o.lane>p.lane).map(o=>[o.a,o.b])))
          rows.push({id:l.m.id,own:keyOf(x.rel)===keyOf(l.m.base.rel),from,to,file:p.media.split('/').pop(),media:p.media,raw:!x.chain.length&&x.rel===p.media&&l.m.base.exact,old:x.stale.includes(l.m.id),jobs:[[l.m.id.slice(0,3),l.m.name,l.m.kind]]});}}}
  // 同样内容的不止一份：这一集里用着做过码的那份，旁边另一份没处理过的是用户自己放的，不说（和 post-guard.cjs 一样）
  for(let i=rows.length-1;i>=0;i--)if(!rows[i].own&&home.has(rows[i].id))rows.splice(i,1);
  // 同样几秒的并成一句，接着的连起来
  const out=[],alike=(a,c)=>a.media===c.media&&a.raw===c.raw&&a.old===c.old,add=(a,c)=>{for(const j of c.jobs)if(!a.jobs.some(y=>y[0]===j[0]))a.jobs.push(j);};
  for(const r of rows.sort((a,c)=>a.from-c.from||a.to-c.to)){const hit=out.find(a=>alike(a,r)&&Math.abs(a.from-r.from)<.05&&Math.abs(a.to-r.to)<.05);if(hit)add(hit,r);else out.push(r);}
  for(let i=0;i<out.length;i++)for(let k=i+1;k<out.length;k++){const a=out[i],c=out[k];if(alike(a,c)&&a.jobs.map(j=>j[0]).join()===c.jobs.map(j=>j[0]).join()&&c.from<=a.to+.05){a.to=Math.max(a.to,c.to);out.splice(k--,1);}}
  return out.map(({media,id,own,...r})=>G.shownAs(r));}
const MOST=3,LOST='打过码、去过水印的那几秒这次有没有都带上，软件没能核对成。发出去之前请先看一遍。';
// 一段一句。member：说给替用户出片的成员听；不带的是窗口里直接对用户说（「【称呼】」由窗口换成用户给成员起的名字）
function line(r,member){const names=r.jobs.map(([no,n])=>`${no}「${n}」`).join('、'),it=r.jobs.length>1?'它们':'它',what=[...new Set(r.jobs.map(j=>HIDES[j[2]]))].join('、');
  const head=r.old?`第 ${r.from} 秒到 ${r.to} 秒的「${r.file}」${what}，可里面带着的是 ${names} 重做以前的那一份，后来改过的没有带上。`:`第 ${r.from} 秒到 ${r.to} 秒的「${r.file}」${what}（${names}），这次导出的画面里没有带着，遮住的东西会露出来。`;
  if(member)return head+(r.raw?`交片时照实告诉用户：要带上，就到后期页给${it}点「用这一版」再导出；不要这个处理了，就在后期页给${it}点「退回原片」，以后不再提醒。`:`要带上，就拿处理过的那份 成片.mp4 当素材重新做这一段，换到时间线上再导出。用户不要这个处理了，就请用户在后期页给${it}点「退回原片」，以后不再提醒。交片时照实告诉用户。`);
  return head+(r.raw?`要带上，就到后期页给${it}点「用这一版」再导出；`:'要带上，就请 【称呼】 拿处理过的那一份重新做这一段；')+`不要这个处理了，就在后期页给${it}点「退回原片」，以后不再提醒。`;}
function say(rows,member){const list=member?rows:rows.slice(0,MOST);return [...list.map(r=>line(r,member)),...(rows.length>list.length?[`另外还有 ${rows.length-list.length} 段也是这样，到后期页看一遍。`]:[])];}
// 出片、导工程时用：核不成不影响导出，照实说一句
const tell=(folder,doc,opts,member)=>loose(folder,doc,opts).then(rows=>say(rows,member),()=>[LOST]);
module.exports={hides,book,rides,touch,quick,when,loose,say,line,tell,LOST};
