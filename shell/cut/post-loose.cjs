// 时间线上放着的画面，一层层数下去是哪份原片的哪几秒、里面带着哪几件后期。两处用它：
// 1）导出前只提醒、不拦的：这几秒有人要求过遮挡，放出来的画面里却没有带着最后要的那一版（loose）。哪几件还要说、什么时候不说，由 post-undone.cjs 定。
// 2）post-guard.cjs 认从原片另外做出来的新文件（补帧、切片段）：项目里 .creator/来历/ 记着它是哪份素材的哪几秒（book）。
// 项目里没做过后期的，看一眼就回去，别的都不读。
'use strict';
const fs=require('node:fs');const inside=require('../inside.cjs');const path=require('node:path');const post=require('./post.cjs');const M=require('./model.js');const U=require('./post-undone.cjs');const F=require('./post-footage.cjs');
const {hides,specs,HIDES}=U,{quick}=F;
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),pos=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0;
const keyOf=rel=>{const k=post.clean(rel);return k&&post.keyOf(k);};
const FROM=['.creator','来历'];
// 只按这次用到的文件指纹找来历。无法解析的记录也保留文件名，避免把坏记录当作没登记。
function made(folder){
  let dir=folder;
  try{
    for(const part of FROM){dir=path.join(dir,part);if(!fs.lstatSync(dir).isDirectory())return null;}
    return new Set(fs.readdirSync(dir).filter(n=>/^[0-9a-f]{16}\.json$/.test(n)));
  }catch(e){return e.code==='ENOENT'?new Set():null;}
}
function readPieces(folder,name,sha){
  try{
    if(!fs.lstatSync(path.join(folder,...FROM,name)).isFile())return null;
    const text=inside.readCapped(path.join(folder,...FROM),name,1<<20)?.text;
    if(!text||text.includes('\ufffd'))return null;
    const x=JSON.parse(text.replace(/^\uFEFF/,''));
    const span=v=>pos(v)&&v>0;
    if(x.kind==='creator.from'&&x.version===1&&x.sha256===sha&&pos(x.size)&&Array.isArray(x.pieces)&&x.pieces.length&&(x.how!=='并排'||x.pieces.length>=2)&&
      x.pieces.every(p=>obj(p)&&keyOf(p.file)&&typeof p.sha256==='string'&&/^([0-9a-f]{64})?$/.test(p.sha256)&&
        [p.size,p.from,p.at].every(pos)&&span(p.long)&&span(p.speed)&&(!p.whole||p.whole===true&&span(p.seconds))))return x;
  }catch{}
  return null;
}

// 用户点了「用」的几件里，软件自动带着、用户自己还没点过的遮挡：{编号: {up 带着它的是哪一件, spec}}。他看见遮着、点了头，就是也要它：它管的每一秒，出片前都照点过「用」的来看（post-guard.cjs）。
// 只看换进原片里去的那种（防抖、降噪）；改了时长的、单独一层的人物不换原片，用户点它说的不是原片那几秒
function rides(all,decs){const out=new Map();for(const s of all){if(s.away||!s.j.carried||(decs[s.raw.id]||{}).state!=='用'||s.j.time!=='不变'||/透明人物层$/.test(String(s.raw.note||'')))continue;
    for(const no of Object.keys(s.j.carried.took)){const x=all.find(y=>!y.away&&y.raw.id===no);if(x&&!decs[no]&&!x.j.auto&&hides(x.raw)&&!out.has(no))out.set(no,{up:s.raw.id,spec:x.j.specSha});}}
  return out;}

// all 是项目里每一件后期 [{dir, raw, j}]（post.readRaw 读出来的），decs 是用户对每一件的决定
function book(folder,all,decs={}){
  const films=new Map(),ids=new Map();let notes;
  for(const s of all){if(s.away)continue;ids.set(s.raw.id||s.dir,s);for(const at of ['后期/'+s.dir,path.posix.dirname(s.j.out)])for(const n of ['成片.mp4','人物层.mov']){const k=keyOf(at+'/'+n);if(k&&!films.has(k))films.set(k,s);}}
  const file=rel=>{const k=post.clean(rel);return k?post.fileAt(folder,k):null;},sum=async rel=>{const h=file(rel);return h?post.hash(folder,h):null;};
  const cache=new Map();
  const from=async(rel,known,out)=>{
    if(notes===undefined)notes=made(folder);
    if(notes?.size===0)return [];
    const hit=known.sha?null:file(rel);
    if(!known.sha&&!hit)return [];
    const sha=known.sha||await post.hash(folder,hit),name=sha&&sha.slice(0,16)+'.json';
    if(name&&notes&&!notes.has(name))return [];
    if(!cache.has(sha))cache.set(sha,name&&notes&&readPieces(folder,name,sha));
    const note=cache.get(sha),size=hit?.st.size??known.size;
    if(note&&(!size||note.size===size))return note.pieces;
    (out.problems??=[]).push([path.basename(rel)+' 的来历读不全，请核对合成时用的素材和时长',sha]);
    return [];
  };
  // 上面那件记着它用的是哪一份（known），现在放着的还是不是它。码重跑过以后，早先拿它做的里面还是旧的那份。读不出、没记指纹的一律不算
  const still=async(rel,known)=>{if(known.sha)return known.sha===await sum(rel);if(!known.size)return true;const h=file(rel);return !!h&&!!known.quick&&h.st.size===known.size&&quick(h)===known.quick;};
  // 这一件的画面里真带着的是哪几件：一层层往下数，数到对不上的那一层为止
  async function intact(id){const got=[];for(let s=ids.get(id);s&&!got.includes(s.raw.id||s.dir);){got.push(s.raw.id||s.dir);const low=films.get(keyOf(s.j.src));if(!low||!await still(s.j.src,{sha:s.j.srcSha}))break;s=low;}return got;}
  // rel 的第 lo 到 hi 秒（从文件开头数）是哪份素材的哪几秒。中间每一层新做的文件也各列一条：码可能就打在那一层上。
  // 每一条：{rel, sha 还没算过是空的, size, lo, hi, chain 一路上是哪几件后期, stale 也接在下面、可用的是重做以前的那一份, exact 秒数对不对得上（变过速的对不上，整段都算）, m 对着最上面那份的哪几秒,
  // made 隔着哪一份另外做出来的新文件, on 那份新文件上面还做了哪几件, head、tail 这一头是不是新文件自己的头尾}
  async function layers(rel,lo,hi,known={},chain=[],exact=true,m=[lo,hi],way={stale:[],made:'',on:[],head:false,tail:false},deep=0,out=[]){
    if(out.length>20000||deep>64){(out.problems??=[]).push(['画面的来历层数太多，没能核对完整',rel]);return out;}const s=films.get(keyOf(rel)),id=s&&(s.raw.id||s.dir);
    if(s&&!chain.includes(id)&&!way.stale.includes(id)){const start=Number(s.raw.source.start),at=s.j.first-(Number.isFinite(start)?start:0),ok=!way.stale.length&&await still(rel,known);
      if(s.j.time!=='不变'){lo=0;hi=s.j.frames*s.j.fd;exact=false;}
      await layers(s.j.src,lo+at,hi+at,{sha:s.j.srcSha,size:s.j.srcSize},ok?[...chain,id]:chain,exact,m,ok?way:{...way,stale:[...way.stale,id]},deep+1,out);
      // 背景可以循环或停在末帧。整段核对，前景的遮挡不能算到背景上。
      for(const bg of F.backgrounds(s)){
        const first=bg?.start??0;
        if(!keyOf(bg?.file)||keyOf(bg.file)===keyOf(rel)||way.backgrounds?.includes(id)||!pos(first)||!pos(bg.seconds)||!bg.seconds){
          (out.problems??=[]).push([id+' 的背景文件或时间读不出',s.j.specSha]);
          continue;
        }
        const label='抠像背景 '+path.basename(typeof bg.source==='string'&&bg.source||bg.file);
        await layers(bg.file,first,first+bg.seconds,{sha:bg.sha256},[],false,m,
          {...way,made:label,on:[id],background:bg,backgrounds:[...(way.backgrounds||[]),id]},deep+1,out);
      }
      return out;}
    out.push({rel,sha:known.sha||'',size:known.size||0,quick:known.quick||'',lo,hi,chain,exact,m,...way});
    const key=keyOf(rel)+'|'+(known.sha||known.quick||'');
    if(way.been?.includes(key)){(out.problems??=[]).push(['画面的来历层数太多，没能核对完整',rel]);return out;}
    way={...way,been:[...(way.been||[]),key]};
    const pieces=await from(rel,known,out);
    const multi=way.multi||pieces.length>1;
    for(const p of pieces){const end=p.at+p.long,a=Math.max(lo,p.at),b=Math.min(hi,end),on=x=>m[0]+(x-lo)/(hi-lo)*(m[1]-m[0]);
      if(b>a&&p.whole===true)await layers(p.file,p.from,p.from+p.seconds,{sha:p.sha256,size:p.size,quick:p.quick},
        chain,false,m,{...way,multi:true,made:way.made||rel,on:way.made?way.on:[...chain,...way.stale]},deep+1,out);
      else if(b>a)await layers(p.file,p.from+(a-p.at)*p.speed,p.from+(b-p.at)*p.speed,{sha:p.sha256,size:p.size,quick:typeof p.quick==='string'?p.quick:''},chain,exact,exact?[on(a),on(b)]:m,
        {...way,multi,made:way.made||rel,on:way.made?way.on:[...chain,...way.stale],head:lo<=p.at+1e-4||way.head,tail:hi>=end-1e-4||way.tail},deep+1,out);}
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

// 时间线上看得见的每一截，用的是哪份素材的哪几秒：[{file, from, at 时间线第几秒, long, speed, reverse}]。被上面的画面整个盖住的几秒不算，只看这一次要导出的那几秒
function shots(doc,opts={}){const G=require('./post-guard.cjs'),top=hidden(doc),lo=Number.isFinite(opts.from)?opts.from:0,hi=Number.isFinite(opts.to)?opts.to:Infinity,out=[];
  for(const p of G.parts(doc,opts)){if(p.silent)continue;for(const [a,b] of minus([[Math.max(p.start,lo),Math.min(p.end,hi)]].filter(([x,y])=>y-x>1e-3),top.filter(o=>o.lane>p.lane).map(o=>[o.a,o.b]))){
      const speed=p.freeze?0:p.speed;out.push({file:p.media,from:p.freeze?p.lo:p.reverse?p.hi-(b-p.start)*speed:p.lo+(a-p.start)*speed,at:a,long:b-a,speed,...(p.off.length?{off:p.off,span:p.span}:{}),...(p.reverse?{reverse:true}:{})});}}
  return out;}
// 回 [{from, to, file, how 怎么样（post-undone.cjs 的 line 上面写着有哪几种）, jobs:[[编号, 名字, 叫什么]], raw 放的就是原片}]，按时间先后；说不出是哪几秒的（blind、bad）在最后，没有 from、to。只看画面
async function loose(folder,doc,opts={}){if(opts.sound==='wav'||opts.sound==='mp3'||!U.worked(folder))return [];
  await require('./post-recheck.cjs').renew(folder);   // 遮挡重新做过、还没查的，先补查
  const all=specs(folder);if(!all.some(s=>hides(s.raw)&&s.raw.auto!==true)&&!U.broken(folder,all).length)return [];
  const moved=await require('../post-moved.cjs').settle(folder).catch(()=>[]),decs=post.decisions(folder),b=new F.Book(folder,all),{wants,bad}=await U.asks(folder,all,decs,b);if(!wants.length&&!bad.length)return [];
  const name=no=>{const s=all.find(x=>x.raw.id===no);return s&&String(s.raw.name||'')||no.slice(4)||no;},base=rel=>rel.split('/').pop(),job=m=>[m.id.slice(0,3),m.name,m.kind],carried=new Map(),dark=new Set();let rows=[];
  // 用户自己在窗口里给这一段选了用原片的（post-guard.cjs 认的是同一份记录）
  const ok=post.rawOk(folder),rawed=(p,id)=>!!p.off&&p.off.includes(id)&&M.rawAllowed(ok,id,...p.span);
  // 带着这一处的那份画面，是用户在最后一次要求它以后看过、点了「用」的
  const nodded=async(x,m)=>{for(const no of x.chain){const d=decs[no],s=no!==m.id&&d&&d.state==='用'&&Date.parse(d.at)>=m.asked&&all.find(y=>!y.away&&(y.raw.id||y.dir)===no);if(s&&await b.sum('后期/'+s.dir+'/成片.mp4')===String(d.output_sha256).toLowerCase())return true;}return false;};
  const known=async x=>{for(const m of wants)for(const low of m.all)if(await b.same(x,low.base))return true;return false;};
  for(const p of shots(doc,opts)){const put=(span,r)=>{const [s,e]=span||[p.at,p.at+p.long],from=Math.max(s,p.at),to=Math.min(e,p.at+p.long);if(to-from>1e-3)rows.push({from,to,media:p.file,raw:false,...r});};
    const found=await b.shot(p),plain=new Map(),raw=async m=>{if(!plain.has(m))plain.set(m,!m.used&&m.base.exact&&found[0].deep===0&&await b.same(found[0],m.base));return plain.get(m);};   // raw：时间线上直接放着它要处理的那份素材，点一下「用这一版」就会换上
    for(const x of found){const k=x.chain.join('|');if(!carried.has(k))carried.set(k,await b.has(x.chain));const off=wants.map(m=>[m,U.shows(m,x,carried.get(k))]).filter(([,how])=>how);if(!off.length)continue;
      for(const [m,[how,old]] of off){if(m.blind&&x.last)dark.add(m);const nod=(m.doubt||m.problem)&&(rawed(p,m.id)||await nodded(x,m)),more={...(m.doubt?{doubt:[m.id,m.doubt]}:{}),...(nod?{nod:true}:{})};
        for(const low of m.all){const hits=low.spans.map(([u,v])=>F.touch(x,u,v,m.step)).filter(Boolean);if(!hits.length||!await b.same(x,low.base))continue;
          const seen=m.problem?{file:x.background||base(p.file),problem:m.problem,key:how+'|'+m.id}
            :how==='left'||how==='older'?{file:x.background||base(p.file),raw:how==='left'&&!x.background&&await raw(m),old:how==='older',key:how}
            :{file:x.background||base(/^后期\//.test(p.file)?m.base.rel:p.file),off:m.off,used:m.used,old:old.map(no=>[no.slice(0,3),name(no)]),key:how+'|'+m.id+'|'+old.join(),...(how==='unsure'?{}:{undone:m.id+'|'+old.join()})};
          for(const on of hits)put(F.place(x,...on),{id:m.id,how,...seen,...more,key:seen.key+(nod?'|看过':''),jobs:[job(m)]});}}
      // 说不清是用什么做的：记过的那一份对不上了、坏了；或者从来没记过（以前的版本导出的、别的软件做的）。没记过的只看软件自己出片、交活的地方，用户自己的素材不说；内容就是哪一件遮挡用的那份素材的，上面已经说准了
      if(x.lost||x.last&&F.CLIP.test(x.rel)&&/^(导出|交付)\//.test(x.rel)&&!await known(x))put(F.place(x),{id:'',how:'lost',file:/^后期\//.test(x.rel)?x.rel.split('/')[1]:base(x.rel),undone:'查不到|'+x.rel,key:'查不到|'+x.rel,lost:true,old:[],jobs:off.map(([m])=>[...job(m),m.made])});}}
  // 用户点过「用」、这一次没换上的，post-guard.cjs 已经停下来说了：同样几秒不说两遍
  const mine=new Set([...Object.entries(decs).filter(([,d])=>d.state==='用').map(([id])=>id),...rides(all,decs).keys(),...moved.map(x=>x.id)]),G=require('./post-guard.cjs');
  if(rows.some(r=>mine.has(r.id)&&['left','older','unsure'].includes(r.how))){const held=await G.unmet(folder,doc,opts).catch(()=>[]);rows=rows.filter(r=>!['left','older','unsure'].includes(r.how)||!held.some(h=>(h.id===r.id||(h.ids||[]).includes(r.id))&&h.from<=r.from+.1&&h.to>=r.to-.1));}
  // 用户在窗口里给这一件选了「这段用原片」，导工程的回话已经写明是哪几秒（opts.said）：不再说第二遍。第二遍劝他点「退回原片」，点了整件都不遮了
  if(opts.said)rows=rows.filter(r=>r.how!=='left'||!opts.said.some(h=>h.ids.includes(r.id)&&h.file===base(r.media)&&h.from<=r.from+.1&&h.to>=r.to-.1));
  // 同样几秒的并成一句，接着的连起来
  const out=[],alike=(a,c)=>a.media===c.media&&a.raw===c.raw&&a.key===c.key,add=(a,c)=>{for(const j of c.jobs)if(!a.jobs.some(y=>y[0]===j[0]))a.jobs.push(j);};
  for(const r of rows.sort((a,c)=>a.from-c.from||a.to-c.to)){const hit=out.find(a=>alike(a,r)&&Math.abs(a.from-r.from)<.05&&Math.abs(a.to-r.to)<.05);if(hit)add(hit,r);else out.push(r);}
  for(let i=0;i<out.length;i++)for(let k=i+1;k<out.length;k++){const a=out[i],c=out[k];if(alike(a,c)&&a.jobs.map(j=>j[0]).join()===c.jobs.map(j=>j[0]).join()&&c.from<=a.to+.05){a.to=Math.max(a.to,c.to);out.splice(k--,1);}}
  const named=new Set(rows.filter(r=>r.lost).flatMap(r=>r.jobs.map(j=>j[0])));
  return [...out.map(({media,id,key,...r})=>G.shownAs(r)),...[...dark].filter(m=>!named.has(m.id.slice(0,3))).map(m=>({id:m.id,how:'blind',jobs:[job(m)]})),...bad.filter(no=>!rows.some(r=>r.lost&&r.key.startsWith('查不到|后期/'+no+'/'))).map(no=>({id:no,how:'bad',jobs:[]}))];}
const MOST=3,LOST='打过码、去过水印的那几秒这次有没有都带上，软件没能核对成。发出去之前请先看一遍。';
// 一段一句。member：说给替用户出片的成员听；不带的是窗口里直接对用户说（「【称呼】」由窗口换成用户给成员起的名字）
function line(r,member){if(r.how!=='left'&&r.how!=='older')return U.line(r,member);const names=r.jobs.map(([no,n])=>`${no}「${n}」`).join('、'),it=r.jobs.length>1?'它们':'它',what=[...new Set(r.jobs.map(j=>HIDES[j[2]]))].join('、');
  const head=r.old?`第 ${r.from} 秒到 ${r.to} 秒的「${r.file}」${what}，可里面带着的是 ${names} 重做以前的那一份，后来改过的没有带上。`:`第 ${r.from} 秒到 ${r.to} 秒的「${r.file}」${what}（${names}），这次导出的画面里没有带着，遮住的东西会露出来。`;
  if(member)return head+(r.raw?`交片时照实告诉用户：要带上，就到后期页给${it}点「用这一版」再导出；不要这个处理了，就在后期页给${it}点「退回原片」，以后不再提醒。`:`要带上，就拿处理过的那份 成片.mp4 当素材重新做这一段，换到时间线上再导出。用户不要这个处理了，就请用户在后期页给${it}点「退回原片」，以后不再提醒。交片时照实告诉用户。`);
  return head+(r.raw?`要带上，就到后期页给${it}点「用这一版」再导出；`:'要带上，就请 【称呼】 拿处理过的那一份重新做这一段；')+`不要这个处理了，就在后期页给${it}点「退回原片」，以后不再提醒。`;}
function say(rows,member){const list=member?rows:rows.slice(0,MOST);return [...list.map(r=>line(r,member)),...(rows.length>list.length?[`另外还有 ${rows.length-list.length} 段也是这样，到后期页看一遍。`]:[])];}
// 出片、导工程时用：核不成不影响导出，照实说一句
const tell=(folder,doc,opts,member)=>loose(folder,doc,opts).then(rows=>say(rows,member),()=>[LOST]);
module.exports={specs,hidden,minus,shots,hides,book,rides,touch,quick,when,loose,say,line,tell,LOST};
