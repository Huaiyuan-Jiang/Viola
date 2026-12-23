// 出片前最后看一眼：用户点过「用这一版」的地方，这一集里还有没有露着没处理过的原片。有就不出片，说清是哪一段、为什么、怎么办。
// 不管是哪条路造成的（原片或后期的文件夹改了名、成片不见了、两件撞了……）都在这里拦：看的是真要拿去出片的那一份（model.js 的 flatten 之后），
// 按内容认：哪一截用着的素材和某件后期的原片内容一样、时间又落在处理过的那一段里，就是没换上。
// 用户点了「退回原片」的、在剪辑页选了「这段用原片」的不管；没点过「用」的项目一进来就回去，什么都不读。先比大小，一样大的才算指纹（post.cjs 的 hash 记着，不重读）。
'use strict';
const fs=require('node:fs');const inside=require('./../inside.cjs');const post=require('./post.cjs');const M=require('./model.js');
const say=require('./post-guard-say.js');
const round=x=>Math.round(x*10)/10;

// 项目里每一件后期写的是哪份原片、哪一段。文件夹改过名的也读得出来：编号写在活.json 里
function specs(folder){const out=[];
  for(const d of inside.list(folder,'后期')){if(!d.dir)continue;const got=post.readRaw(folder,'后期/'+d.name);if(got)out.push({dir:d.name,...got});}
  return out;}
// 点过「用」的一件都没找着：多半是最外面的「后期」整个被改了名（用户在 Windows 里改的）。看看项目最外层别的文件夹里有没有它们
function strayed(folder,ids){const out=[];let tops=[];try{tops=fs.readdirSync(folder,{withFileTypes:true}).filter(d=>d.isDirectory()&&!d.name.startsWith('.')&&d.name!=='后期').map(d=>d.name).slice(0,200);}catch{}
  for(const top of tops)for(const id of ids){const got=inside.find(folder,top+'/'+id+'/活.json')&&post.readRaw(folder,top+'/'+id);if(got&&got.raw.id===id)out.push({dir:id,away:true,...got});}
  return out;}
// 这件后期管原片的哪一段（从文件开头算的秒数）；不是照原片时间换进去的（改了时长、单独一层的人物）给 null
function target(id,s,all,deep=0){const {raw,j}=s;
  if(j.time!=='不变'||/透明人物层$/.test(String(raw.note||''))||deep>64)return null;
  const start=Number(raw.source.start);
  // 接在别的成片上做的：一层层找到最底下那件，算出它管的是原片的哪几秒
  if(/^后期\//.test(j.src)){const low=all.find(x=>x.j.out===j.src),t=low&&low!==s&&target(low.raw.id,low,all,deep+1);
    return t?{...t,id,name:String(raw.name||'')||id.slice(4)||id,from:t.from+j.first-(Number.isFinite(start)?start:0),duration:j.frames*j.fd,frame:j.fd,sound:j.sound!=='不变'?j.sound:t.sound,below:[low.raw.id,...t.below]}:null;}
  return {id,below:[],name:String(raw.name||'')||id.slice(4)||id,src:j.src,sha:j.srcSha,size:j.srcSize,from:j.first-(Number.isFinite(start)?start:0),duration:j.frames*j.fd,frame:j.fd,sound:j.sound,long:Number(raw.source.duration)||0};}

// 真要拿去出片的每一截，用的是素材的哪几秒：倒放的换算回原来的素材
function parts(doc,opts){const back=new Map();
  for(const [rel,m] of Object.entries(doc.media||{}))for(const r of m&&m.reversed||[])back.set(r.file,{rel,...r});
  const out=[],audio=opts.sound==='wav'||opts.sound==='mp3';
  for(const t of doc.tracks||[]){if(!t||t.kind==='text')continue;const silent=t.kind==='audio'||audio||t.hidden;
    if(t.muted&&(t.kind==='audio'||t.hidden))continue;
    for(const c of t.clips||[]){if(!c||c.hidden||c.solid||!c.media)continue;
      const speed=c.speed>0?c.speed:1,r=back.get(c.media),lo=c.in,hi=c.freeze?c.in:c.in+c.duration*speed;
      out.push({id:String(c.id).split('~')[0],media:r?r.rel:c.media,start:c.start,end:c.start+c.duration,freeze:!!c.freeze,speed,silent,reverse:!!r,post:c.post||'',off:c.post_off||[],span:c.raw_span||[r?r.from+r.len-hi:lo,r?r.from+r.len-lo:hi],
        lo:r?r.from+r.len-hi:lo,hi:r?r.from+r.len-lo:hi});}}
  return out;}
// 这一截里露着的是时间线上的哪几秒；没碰到处理过的那一段给 null
function bare(p,t){const E=t.frame/2;let a=p.start,b=p.end;
  if(p.freeze){if(p.lo<t.from-.002||p.lo>=t.from+t.duration-.002)return null;}
  else{const s0=Math.max(p.lo,t.from),s1=Math.min(p.hi,t.from+t.duration);if(s1-s0<=E)return null;
    [a,b]=p.reverse?[p.start+(p.hi-s1)/p.speed,p.start+(p.hi-s0)/p.speed]:[p.start+(s0-p.lo)/p.speed,p.start+(s1-p.lo)/p.speed];}
  return b-a>1e-3?[a,b]:null;}

async function bareAll(folder,doc,opts){
  const chosen=Object.entries(post.decisions(folder)).filter(([,d])=>d.state==='用');if(!chosen.length)return [];
  const off=new Set(doc.post_off||[]),mayRaw=post.rawOk(folder),used=chosen;
  // 用户自己在窗口里选了这一段用原片的，不拦
  // 照片段自己原来的头尾核，转场多带出来的那一点跟着它走；只看碰到处理过的那几秒，一点没碰到的（只有转场碰到了）看整段
  const allowed=(p,id,t)=>{if(!off.has(id)&&!p.off.includes(id))return false;const [a,b]=p.span,s0=Math.max(a,t.from),s1=Math.min(b,t.from+t.duration);return M.rawAllowed(mayRaw,id,...(s1>s0?[s0,s1]:[a,b]));};
  let all=specs(folder);if(!all.length)all=strayed(folder,used.map(([id])=>id));
  const kept=post.remembered(folder),clips=parts(doc,opts),found=[],past=post.history(folder);let pieces=null;
  const done=new Set();for(const t of doc.tracks||[])for(const c of t&&t.clips||[])if(c&&c.post&&!c.hidden)done.add(c.post);
  const seen=new Map(),at=rel=>{const k=post.clean(rel);if(!k)return null;if(!seen.has(k))seen.set(k,post.fileAt(folder,k));return seen.get(k);};
  const scan=async()=>pieces||(pieces=(await post.scan(folder)).pieces),same=(a,b)=>!!post.clean(a)&&post.keyOf(post.clean(a))===post.keyOf(post.clean(b)||'');
  const track=async src=>post.trail(src,(await past.eps()).flatMap(e=>e.moves).sort((a,b)=>a.at<b.at?-1:a.at>b.at?1:0));   // 照改动记录，它挪过以后可能在哪几处
  for(const [id,d] of used){
    const s=all.find(x=>x.dir===id&&x.raw.id===id)||all.find(x=>x.raw.id===id&&x.j.specSha===d.spec_sha256)||null,t=(s&&target(id,s,all))||(!s||/^后期\//.test(s.j.src)?kept[id]:null);if(!t)continue;
    const mine=clips.filter(p=>!p.post&&!(p.silent&&t.sound==='不变'));let hits=[];
    for(const p of mine){const h=at(p.media);if(!h||t.size&&h.st.size!==t.size)continue;const when=bare(p,t);if(when&&await post.hash(folder,h)===t.sha)hits.push({p,when});}
    // 接着做的那件没了，它下面那件又顶了上来：画面处理过，可少了后面这一道，也算没换上
    if((t.below||[]).length&&!done.has(id))for(const p of clips.filter(p=>t.below.includes(p.post)&&!(p.silent&&t.sound==='不变'))){const q=(await scan()).find(x=>x.id===p.post&&x.out_from!=null);if(!q)continue;
      const at0=q.from-q.out_from,moved={...p,media:q.media,lo:p.lo+at0,hi:p.hi+at0},when=bare(moved,t);if(when)hits.push({p:moved,when,own:true,over:true});}
    // 同样内容的不止一份：这一集里打过码的那份好好地换上了，旁边另一份没处理过的是用户自己放的，不拦；换不上的时候只说原来那份。认不出哪份是原来的就都说
    if(hits.some(x=>!same(x.p.media,t.src))){const own=[t.src,...(await scan()).filter(x=>x.id===id&&x.usable&&!x.guess).map(x=>x.media),...await track(t.src)],near=hits.filter(x=>own.some(m=>same(m,x.p.media)));near.forEach(x=>{x.own=true;});
      if(near.length||done.has(id))hits=[...near,...hits.filter(x=>x.over)];}
    else hits.forEach(x=>{x.own=true;});
    const twin=hits.length>0&&!hits.some(x=>x.own);
    if(s){   // 内容对不上的：原处那份换过、改过，或者挪走以后又重新压过。软件认得出它就是那份素材时也算露着
      const ps=(await scan()).filter(x=>x.id===id),lost=ps.every(x=>x.guess||x.state==='原片换了');
      if(lost&&mine.length){const eps=await past.eps(),been=await track(t.src);
        for(const p of mine){const when=bare(p,t);if(!when||!at(p.media)||hits.some(x=>x.p===p))continue;const h=at(p.media);if((!t.size||h.st.size===t.size)&&await post.hash(folder,h)===t.sha)continue;let it=been.some(x=>same(x,p.media));
          if(!it&&t.long&&eps.some(e=>e.was.some(l=>l.some(([c,m])=>c===p.id&&same(m,t.src))))){const q=await post.probe(at(p.media));it=!!q.duration&&Math.abs(q.duration-t.long)<.12;}
          if(it)hits.push({p,when,changed:true});}}}
    hits=hits.filter(x=>!allowed(x.p,id,t));   // 用户自己选了这一段用原片的，到这里才去掉：先要靠它认出哪份是原来那份
    if(hits.some(x=>x.changed))hits=hits.filter(x=>x.changed||x.own);   // 找着了换过、改过的那一份，旁边内容一样的就不用说了
    if(hits.length)found.push({id,t,s,hits,twin});
  }
  if(!found.length)return [];
  await scan();const decs=Object.fromEntries(used),nameOf=id=>{const x=all.find(y=>y.dir===id);return x&&String(x.raw.name||'')||id.slice(4)||id;},out=[];
  for(const {id,t,s,hits,twin} of found){const ps=pieces.filter(p=>p.id===id),p=ps.find(x=>!x.usable)||ps[0],above=[...new Set(pieces.filter(q=>q.id!==id&&q.chain.includes(id)).map(q=>nameOf(q.id)))];
    const other=p&&/^和 (.+?) 改的是同一段/.exec(p.why||''),low=p&&/^它是接着 (?:后期\/)?(\S+?)(?:\/成片\.mp4)? 做的/.exec(p.why||'');
    const why=!s||s.away?{kind:'gone',dir:id}:!post.fileAt(folder,await post.filmOf(folder,'后期/'+s.dir,decs[id]))?{kind:'film',dir:s.dir}
      :!p&&/^后期\//.test(s.j.src)?{kind:'below',names:[[s.j.src.split('/')[1].slice(0,3),nameOf(s.j.src.split('/')[1])]]}:!p?{kind:'other'}:p.state==='原片换了'?{kind:'changed'}:p.state==='要重新点'||p.state==='要求改了'?{kind:'again'}
      :other?{kind:'clash',ids:[id,...other[1].split('、')].sort(),names:[id,...other[1].split('、')].sort().map(x=>[x.slice(0,3),nameOf(x)])}:low?{kind:'below',names:[[low[1].slice(0,3),nameOf(low[1])]]}:above.length&&!p.usable?{kind:'above',others:above}:/读不/.test(p.why||'')?{kind:'busy'}:{kind:'other'};
    for(const {p:c,when,changed:edited} of hits)out.push({id,clip:c.id,page:!!s&&!s.away&&s.dir===id,from:round(when[0]),to:round(when[1]),file:c.media.split('/').pop(),job:t.name,...(edited?{kind:'changed'}:(off.has(id)||c.off.includes(id))&&ps.some(x=>x.usable)?{kind:'off'}:twin&&ps.some(x=>x.usable)?{kind:'twin',others:[t.src.split('/').pop()]}:why)});}
  // 接着做的几件同一段都换不上：只说最上面那件，点「这段用原片」时几件一起改
  const lower=new Map(found.map(f=>[f.id,f.t.below||[]])),on=(a,b)=>a.clip===b.clip&&b.from>=a.from-.05&&b.to<=a.to+.05;
  for(const x of out){const under=lower.get(x.id).filter(id=>used.some(([u])=>u===id));if(under.length)x.ids=[...new Set([...(x.ids||[x.id]),...under])];}
  const rows=out.filter(b=>!out.some(a=>a!==b&&lower.get(a.id).includes(b.id)&&on(a,b)));
  const once=new Map();for(const x of rows.sort((a,b)=>a.from-b.from||a.to-b.to)){const k=[x.from,x.to,x.file,x.ids?x.ids.join():x.id].join('|');if(!once.has(k))once.set(k,x);}   // 撞在一起的两件合成一行，别的各是各的（名字一样也是两件）
  return [...once.values()];
}
// 回这一次要出的几秒里露着的（只导一段时，opts.from、opts.to 之外的不算；要先照整集认完再截，不然同样内容的两份会认混）
async function unmet(folder,doc,opts={}){const a=Number.isFinite(opts.from)?opts.from:0,b=Number.isFinite(opts.to)?opts.to:Infinity;
  return (await bareAll(folder,doc,opts)).map(x=>({...x,from:Math.max(x.from,round(a)),to:Math.min(x.to,round(b))})).filter(x=>x.to-x.from>.01);}
// 有露着的就拦下（抛出来的话给用户看）；没有就什么都不做
async function check(folder,doc,opts){const left=await unmet(folder,doc,opts||{});if(left.length)throw Object.assign(Error(say(left,!(opts&&opts.window))),{code:'HELD'});}
module.exports={check,unmet,parts,bare};
