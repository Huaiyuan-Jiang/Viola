// 出片前最后看一眼：用户点过「用这一版」的地方，这一集里还有没有露着没处理过的原片。有就不出片，说清是哪一段、为什么、怎么办。
// 不管是哪条路造成的（原片或后期的文件夹改了名、成片不见了、两件撞了……）都在这里拦：看的是真要拿去出片的那一份（model.js 的 flatten 之后），
// 按内容认：哪一截用着的素材和某件后期的原片内容一样、时间又落在处理过的那一段里，就是没换上。
// 用户点了「退回原片」的、在剪辑页选了「这段用原片」的不管；没点过「用」的项目一进来就回去，什么都不读。先比大小，一样大的才算指纹（post.cjs 的 hash 记着，不重读）。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const inside=require('./../inside.cjs');const store=require('../post-store.cjs');const post=require('./post.cjs');const M=require('./model.js');
const say=require('./post-guard-say.js');const L=require('./post-loose.cjs');
const round=x=>Math.round(x*10)/10;

// 项目里每一件后期写的是哪份原片、哪一段。文件夹改过名的也读得出来：编号写在活.json 里
function specs(folder,texts){const out=[];
  for(const d of inside.list(folder,'后期')){if(!d.dir)continue;const got=post.readRaw(folder,'后期/'+d.name,texts&&texts.get(d.name));if(got)out.push({dir:d.name,...got});}
  return out;}
// 点过「用」的一件都没找着：多半是最外面的「后期」整个被改了名（用户在 Windows 里改的）。看看项目最外层别的文件夹里有没有它们
function strayed(folder,ids){const out=[];let tops=[];try{tops=fs.readdirSync(folder,{withFileTypes:true}).filter(d=>d.isDirectory()&&!d.name.startsWith('.')&&d.name!=='后期').map(d=>d.name).slice(0,200);}catch{}
  for(const top of tops)for(const id of ids){const got=inside.find(folder,top+'/'+id+'/活.json')&&post.readRaw(folder,top+'/'+id);if(got&&got.raw.id===id)out.push({dir:id,away:true,raw:got.raw,j:{...got.j,out:'后期/'+id+'/成片.mp4'}});}
  return out;}
// 这件后期管原片的哪一段（从文件开头算的秒数）；不是照原片时间换进去的（改了时长、单独一层的人物）给 null
function target(id,s,all,deep=0,any=false){const {raw,j}=s;   // any：改了时长的、单独一层的人物也算出它用了原片的哪几秒
  if((j.time!=='不变'||/透明人物层$/.test(String(raw.note||'')))&&!any||deep>64)return null;
  const start=Number(raw.source.start);
  // 接在别的成片上做的：一层层找到最底下那件，算出它管的是原片的哪几秒
  if(/^后期\//.test(j.src)){const low=all.find(x=>x.j.out===j.src),t=low&&low!==s&&target(low.raw.id,low,all,deep+1,any);
    if(!t)return null;const from0=t.from0+j.first-(Number.isFinite(start)?start:0),dur0=j.frames*j.fd,end0=from0+dur0,near=1.5*Math.max(j.fd,t.frame||0);
    // 下面那件没做满，这件又从它的开头、一直做到它的结尾：下面该做的几秒，这件也该管。照自己的帧数算会短一截，重做了下面那件，这件遮的地方就没人看了
    const a=from0<=t.from0+near?Math.min(from0,t.from):from0,full=end0>=t.from0+t.dur0-near,b=full?Math.max(end0,t.from+t.duration):end0;
    const own={id,name:String(raw.name||'')||id.slice(4)||id,frame:j.fd,sound:j.sound!=='不变'?j.sound:t.sound,ver:j.specSha.slice(0,16),below:[low.raw.id,...t.below]};
    return {...t,...own,from:a,from0,dur0,duration:b-a,...(t.more?{more:full?t.more.map(x=>({...x,...own,from0,dur0})):undefined}:{})};}
  // 要处理的比做出来的长的（post.cjs 的 short），照要处理的那几秒管。from0、dur0 是真做出来的，接着它做的那件照这个换算
  const at0=Number.isFinite(start)?start:0,from0=j.first-at0,dur0=j.frames*j.fd,{first,last,left}=post.short(j),lack=left.map(x=>x.map(y=>y-at0)),mark=left.length?{key:post.shortKey(id,j.specSha),...(j.skew?{skew:true}:{})}:{};
  const base={id,below:[],name:String(raw.name||'')||id.slice(4)||id,src:j.src,sha:j.srcSha,size:j.srcSize,from:first-at0,from0,dur0,duration:last-first,frame:j.fd,sound:j.sound,long:Number(raw.source.duration)||0,ver:j.specSha.slice(0,16)};
  // 以前做早了的：做出来的那几秒和少做的那几秒不一定挨着，分开管
  if(j.skew)return {...base,from:from0,duration:dur0,...(left.length?{more:lack.map(([a,b])=>({...base,...mark,from:a,duration:b-a,lack:[[a,b]]}))}:{})};
  return {...base,...(left.length?{lack,...mark}:{})};}

// 不换原片的：改了时长的、单独一层的人物
const apart=s=>s.j.time!=='不变'||/透明人物层$/.test(String(s.raw.note||''));
// 自己不换原片，或者接在不换原片的那件上做的
const none=(s,all,deep=0)=>{if(apart(s))return true;const low=deep<64&&/^后期\//.test(s.j.src)&&all.find(x=>x.j.out===s.j.src);return !!low&&low!==s&&none(low,all,deep+1);};
// 点了「用」的这几件（{编号: 用户那次决定}）管的是哪份原片的哪几秒：写在项目编号下面跟着项目走（post-moved.cjs）。算不出来的不给。texts 是刚读过的活.json（{文件夹: 原文}），有就不再读一遍
function where(folder,decs,texts){const all=specs(folder,texts),kept=post.remembered(folder),out={};
  for(const [id,d] of Object.entries(decs)){const s=all.find(x=>x.dir===id&&x.raw.id===id)||all.find(x=>x.raw.id===id),fit=s&&s.j.specSha===d.spec_sha256,k=kept[id];
    const t=k&&!k.layer&&k.spec===d.spec_sha256?k:fit?none(s,all)?{none:true}:target(id,s,all):k&&k.layer?{none:true}:null;if(t)out[id]=t.none?{none:true,spec:d.spec_sha256}:{sha:t.sha,src:t.src,from:t.from,duration:t.duration,frame:t.frame,sound:t.sound,spec:d.spec_sha256,below:t.below||[]};}
  return out;}

// 真要拿去出片的每一截，用的是素材的哪几秒：倒放的换算回原来的素材
function parts(doc,opts){const back=new Map();
  for(const [rel,m] of Object.entries(doc.media||{}))for(const r of m&&m.reversed||[])back.set(r.file,{rel,...r});
  const out=[],audio=opts.sound==='wav'||opts.sound==='mp3';
  for(const [lane,t] of (doc.tracks||[]).entries()){if(!t||t.kind==='text')continue;const silent=t.kind==='audio'||audio||t.hidden;
    if(t.muted&&(t.kind==='audio'||t.hidden))continue;
    for(const c of t.clips||[]){if(!c||c.hidden||c.solid||!c.media)continue;
      const speed=c.speed>0?c.speed:1,r=back.get(c.media),lo=c.in,hi=c.freeze?c.in:c.in+c.duration*speed;
      out.push({id:String(c.id).split('~')[0],lane,media:r?r.rel:c.media,start:c.start,end:c.start+c.duration,freeze:!!c.freeze,speed,silent,reverse:!!r,tight:!!(r&&(r.tight||r.lent)),why:c.rev_why||'',swapped:c.rev_raw||[],post:c.post||'',off:c.post_off||[],span:c.raw_span||[r?r.from+r.len-hi:lo,r?r.from+r.len-lo:hi],
        lo:r?r.from+r.len-hi:lo,hi:r?r.from+r.len-lo:hi});}}
  return out;}
// 这一截里露着的是时间线上的哪几秒；没碰到处理过的那一段给 null
// 一次点头只管一处的那几秒：只导一小段时，点过的也是截出来的那几秒，照它问。when 是 [时间线从, 到, 素材从, 到]
function within(when,p,opts){const a=Math.max(when[0],Number.isFinite(opts.from)?opts.from:0),b=Math.min(when[1],Number.isFinite(opts.to)?opts.to:Infinity);if(b-a<=1e-3)return when;
  const k=(when[3]-when[2])/(when[1]-when[0]),l=(a-when[0])*k,r=(b-when[1])*k;return p.reverse?[a,b,when[2]-r,when[3]-l]:[a,b,when[2]+l,when[3]+r];}
function bare(p,t){const E=t.frame/2;let a=p.start,b=p.end,s0=p.lo,s1=p.hi;   // 回 [时间线从, 到, 素材从, 到]
  if(p.freeze){if(p.lo<t.from-.002||p.lo>=t.from+t.duration-5e-6)return null;}
  else{s0=Math.max(p.lo,t.from);s1=Math.min(p.hi,t.from+t.duration);if(s1-s0<=E)return null;
    [a,b]=p.reverse?[p.start+(p.hi-s1)/p.speed,p.start+(p.hi-s0)/p.speed]:[p.start+(s0-p.lo)/p.speed,p.start+(s1-p.lo)/p.speed];}
  return b-a>1e-3?[a,b,s0,s1]:null;}

// 倒放用着以前那种副本（不是按新做法卡着头尾做的）：片段没压着处理过的那几秒，里面也可能带着。旧的倒法一截一截读，画面停着不动的录屏能多读出好几秒，
// 离多远都说不准，所以不看离多远，整段都算
function edge(p,hits,lost){if(!p.tight)hits.push({p,when:[p.start,p.end,p.lo,p.hi],...(lost?{lost}:{})});}
async function bareAll(folder,doc,opts){
  // 项目搬来以后用户还没确认的（post-moved.cjs），也当成选过「用」来看
  const moved=require('../post-moved.cjs'),known=await moved.settle(folder),chose=new Set(known.filter(x=>x.seen).map(x=>x.id)),list=[...known,...moved.absent(folder,new Set(known.map(x=>x.id)))],asked=new Set(list.map(x=>x.id)),decs0=post.decisions(folder);
  let chosen=[...Object.entries(decs0).filter(([id,d])=>d.state==='用'&&!asked.has(id)),...list.map(x=>[x.id,{state:'用',...(x.source?{source_sha256:x.source}:{})}])];
  for(const id of new Set(moved.strays(folder)))if(!decs0[id]&&!asked.has(id))chosen.push([id,{state:'用'}]);   // 最外面的「后期」改了名，又整个搬了家；后来又有了新的「后期」也算
  if(!chosen.length)return [];
  const off=new Set(doc.post_off||[]),mayRaw=post.rawOk(folder),used=chosen;
  // 用户自己在窗口里选了这一段用原片的，不拦
  // 照片段自己原来的头尾核，转场多带出来的那一点跟着它走；只看碰到处理过的那几秒，一点没碰到的（只有转场碰到了）看整段
  const inLack=(t,when)=>!!t.lack&&t.lack.some(([a,b])=>when[2]>=a-.002&&when[3]<=b+.002);
  // 键里带着少的那一处是哪一份（用户那次点头的成片）、放着的是哪一件哪一份：哪边换了内容，以前点过的都不算。以前的版本没记少的是哪一份：它从没换过内容的才认
  const ver=id=>String((decs0[id]||{}).output_sha256||'').slice(0,16),less=(id,q)=>['少一处',id,q.id,String(q.version||''),ver(id)].join('|'),stay=id=>!post.logOf(folder,id,decs0[id]).some(e=>e.output_sha256&&String(e.output_sha256).slice(0,16)!==ver(id));
  const passed=(id,q,when)=>M.rawAllowed(mayRaw,less(id,q),when[2],when[3])||stay(id)&&M.rawAllowed(mayRaw,['少一处',id,q.id,String(q.version||'')].join('|'),when[2],when[3]);
  // 点过「就这样用」以后，放着的那件又往上接了、重做了：以前看过的那一件和它底下的，现在这一件都接过去了，露的还是同样那几处，不再问；差一件没接过去就照旧问。
  // 点头的时候放的就是原片的，现在换成哪一件都不会更少
  const carried=(id,on,when)=>{const own=pieces&&pieces.find(x=>x.id===on.id&&x.chain),has=new Set(own?own.chain.flatMap(no=>[no,...(took[no]||[])]):[]);if(!own)return false;
    return mayRaw.some(x=>{if(!Array.isArray(x))return false;const [head,no,was,v0,mine]=String(x[0]).split('|');if(head!=='少一处'||no!==id||was==='退'||was==='原'||!has.has(was)||!(mine?mine===ver(id):stay(id))||!M.rawAllowed(mayRaw,x[0],when[2],when[3]))return false;
      return carriedOver(was,v0,has);});};
  const carriedOver=(was,v0,has)=>{const u=plan(was);return !!u&&!!ver(was)&&ver(was)===v0&&has.has(was)&&u.below.every(y=>has.has(y));};
  const agreed=(id,ver,when,on)=>passed(id,on||{id:'原',version:ver},when)||!!on&&(passed(id,{id:'原',version:ver},when)||carried(id,on,when));
  // 记下来的只有话里点了名的那几件。这一件已经有别的选用着的替了它（写明重做的）、放着原片时它垫在说过的那件底下，说过那一件就不再单独问它；那一件以后退回了、换了内容，它就要重新问
  // 垫着的只沿它自己那一串往下，每一层都核：现在点过头的还是不是当时接的那一份。底下那件后来重跑过、又点过用的，是没说过的一份，要问
  const under=x=>{const got=[];for(let s=all.find(y=>y.raw.id===x),n=0;s&&n<64&&/^后期\//.test(s.j.src);n++){const low=all.find(y=>y.j.out===s.j.src),d=low&&decs0[low.raw.id];if(!low||d&&String(d.output_sha256).toLowerCase()!==s.j.srcSha)break;got.push(low.raw.id);s=low;}return got;};
  const heir=(z,raw)=>{const got=new Set(),add=x=>{for(const y of took[x]||[])if(y!==z&&!got.has(y)){got.add(y);add(y);}};add(z);if(raw)for(const y of under(z)){got.add(y);add(y);}return got;};
  const allowed=(p,id,t,when,on)=>{if(agreed(id,t.ver,when,on))return true;if(used.some(([z])=>z!==id&&heir(z,!on).has(id)&&agreed(z,(plan(z)||{}).ver,when,on)))return true;   // 放着的那件里少了这一处，用户说过就这样用
    if(when&&inLack(t,when)&&M.rawAllowed(mayRaw,t.key,when[2],when[3]))return true;   // 没做满的那几秒，用户说过就这样用
    if(p.swapped.includes(id))return false;   // 副本没做成、软件自己改成用原片的，不算用户选的，以前选过的记录也不认
    if(!off.has(id)&&!p.off.includes(id))return false;const [a,b]=p.span,s0=Math.max(a,t.from),s1=Math.min(b,t.from+t.duration);return M.rawAllowed(mayRaw,id,...(s1>s0?[s0,s1]:[a,b]));};
  const all=specs(folder),miss=used.map(([id])=>id).filter(id=>!all.some(x=>x.raw.id===id||x.dir===id));if(miss.length)all.push(...strayed(folder,miss));
  for(const [no,{up,spec}] of L.rides(all,decs0))if(!asked.has(no)&&!asked.has(up))used.push([no,{state:'用',ride:up,spec_sha256:spec}]);   // 用户点了上面那件、软件自动带着的码：他没单独点过，也照点过的来看。不替他换上，停下来请他点
  const kept0=post.remembered(folder),kept=Object.fromEntries(Object.entries(kept0).filter(([,x])=>x&&x.sha)),clips=parts(doc,opts),found=[],past=post.history(folder);let pieces=null,took={},parts0={};
  // 编号下面列着的，用户文件夹里没有的照它
  const names=moved.listed(folder),noted=id=>kept[id]||(names[id]&&names[id].sha?{...names[id],id,name:id.slice(4)||id}:null);
  // 原片写的其实是另一件的成片（接着做的）：照流水一层层找到最底下那份原片
  const films=new Map(),through=sha=>{if(!films.size){films.set('',null);for(const [id,l] of [...store.log().jobs,...Object.entries(decs0).map(([id,d])=>[id,[d]])])for(const e of l)if(e.output_sha256)films.set(e.output_sha256,{id,sha:e.source_sha256});}
    const below=[];for(let f=films.get(sha);f&&f.sha&&below.length<64&&!below.includes(f.id);f=films.get(sha)){below.push(f.id);sha=f.sha;}return {sha,below};};
  const plans=new Map(),plan=no=>{if(!plans.has(no)){const s=all.find(x=>x.dir===no&&x.raw.id===no)||all.find(x=>x.raw.id===no);plans.set(no,s&&target(no,s,all)||null);}return plans.get(no);};
  // 时间线那一段的素材本身就是某一件后期的成片（成员照回话 cut swap、cut add 放的）：照那一件的来历，换算回原片的哪几秒。改了时长的没法一帧对一帧，那一段整个算
  const films0=new Map(),film0=rel=>{const k=post.clean(rel)&&post.keyOf(post.clean(rel));if(!k||!/^后期\//.test(k))return null;if(!films0.has(k)){const s=all.find(x=>!x.away&&(post.keyOf(x.j.out)===k||post.keyOf(path.posix.dirname(x.j.out)+'/人物层.mov')===k)),layer=/人物层\.mov$/.test(k),u=s&&target(s.raw.id,s,all,0,true);
      films0.set(k,u?{id:s.raw.id,u,layer,rough:[s,...u.below.map(no=>all.find(x=>x.raw.id===no))].some(x=>x&&x.j.time!=='不变'),line:[s.raw.id,...u.below]}:null);}return films0.get(k);};
  // 从原片另外做出来的新文件（补帧、切片段）：照项目里记的来历，一层层数下去
  const from=L.book(folder,all,decs0),newFilm=new Map(),layers=async p=>{const k=p.media+'|'+p.lo+'|'+p.hi;if(!newFilm.has(k))newFilm.set(k,(await from.layers(p.media,p.lo,Math.max(p.hi,p.lo+.001))).filter(x=>x.made));return newFilm.get(k);};
  const done=new Set();for(const t of doc.tracks||[])for(const c of t&&t.clips||[])if(c&&c.post&&!c.hidden)done.add(c.post);
  const seen=new Map(),at=rel=>{const k=post.clean(rel);if(!k)return null;if(!seen.has(k))seen.set(k,post.fileAt(folder,k));return seen.get(k);};
  const scan=async()=>{if(!pieces){const got=await post.scan(folder);pieces=got.pieces;took=got.took||{};parts0=got.parts||{};}return pieces;},same=(a,b)=>!!post.clean(a)&&post.keyOf(post.clean(a))===post.keyOf(post.clean(b)||'');
  // 这一串后期里说是带着 id 那一处，可它当时没做满、又是软件合到底里去的：底里只有它真做出来的那几秒，缺的几秒照样露着。回缺的那几秒，不缺回空的
  const holes=(chain,id,t)=>{const got=t.lack&&post.patched(chain,id,took,parts0);if(!got)return [];
    return got.reduce((l,[x,y])=>l.flatMap(([a,b])=>[[a,Math.min(b,x)],[Math.max(a,y),b]].filter(([p,q])=>q-p>t.frame/2)),t.lack);};
  const track=async src=>post.trail(src,(await past.eps()).flatMap(e=>e.moves).sort((a,b)=>a.at<b.at?-1:a.at>b.at?1:0));   // 照改动记录，它挪过以后可能在哪几处
  // 内容一样的两份素材被软件改过名、名字对调过：这一段现在的素材叫的是 t 那份原来的名字，其实是另一份。只有一步一步全对得上才算，差一样就照旧当成少了：
  // 用户点头以后才改的名，每一笔都有改之前的备份；照记录推，t 那份现在在别的名字上，扫出来的也是那一处，而且它做好的画面正用着；
  // 用着这份素材的每一集里，这个片段在每一份备份里用的都不是当时 t 那份，照记录推到现在正好是它现在的名字（撤回去的、后来另换的对不上，不算）
  const swapped=async(p,rel,t,id,dec,s)=>{if(!done.has(id)||!s||s.j.specSha!==dec.spec_sha256||t.below.length)return false;const key=m=>{const k=post.clean(m);return k?post.keyOf(k):'';},here=key(rel),eps=await past.eps();
    const since=Math.min(...[dec,...post.logOf(folder,id,dec).filter(e=>e.state==='用'&&e.spec_sha256===dec.spec_sha256)].map(e=>Date.parse(e.at)));if(!Number.isFinite(since))return false;
    const moves=[];for(const m of eps.flatMap(e=>e.logs).sort((a,b)=>a.at<b.at?-1:a.at>b.at?1:0)){const last=moves[moves.length-1];if(last&&last.from===m.from&&last.to===m.to)last.ats.push(m.at);else moves.push({...m,ats:[m.at]});}   // 一次改名每一集各记一笔，并成一笔
    if(!moves.length||moves.some(m=>!m.from||(m.from+m.to).includes(' → ')||!(Date.parse(m.at)>since)))return false;
    // 每一份备份里的记录都正好是这一集的头几笔；每一笔都有改之前的那一份，没有的只能是同一秒里又改了一次、被下一份盖掉的
    const full=e=>e.before.every(b=>b.moves.length<e.logs.length&&b.moves.every((m,i)=>m.at===e.logs[i].at&&m.from===e.logs[i].from&&m.to===e.logs[i].to))&&
      e.logs.every((m,i)=>{const b=e.before.filter(b=>b.moves.length>=i).sort((a,b)=>a.moves.length-b.moves.length)[0];return !!b&&(b.moves.length===i||Date.parse(m.at)>=b.stamp);});
    if(!eps.every(full))return false;
    const go=(k,list)=>list.reduce((k,m)=>k===key(m.from)?key(m.to):k.startsWith(key(m.from)+'/')?key(m.to)+k.slice(key(m.from).length):k,k);
    const home=go(key(t.src),moves);if(home===here||!pieces.some(x=>x.id===id&&x.usable&&!x.guess&&key(x.media)===home))return false;
    const mine=eps.filter(e=>e.now.some(([c,m])=>c===p.id&&key(m)===here));
    return mine.length>0&&mine.every(e=>e.before.length>0&&e.before.every(b=>{const n=moves.findIndex(m=>m.ats.includes(e.logs[b.moves.length].at)),was=b.clips.filter(([c])=>c===p.id).map(([,m])=>key(m)),its=go(key(t.src),moves.slice(0,n));
      return was.length>0&&was.every(k=>k!==its&&go(k,moves.slice(n))===here);}));};
  // 素材已经不在了，按内容认不了：时间线上写的就是它，或者照改动记录它挪过、改过名
  const wasIt=async(rel,clip,t)=>same(rel,t.src)||!!t.src&&((await track(t.src)).some(x=>same(x,rel))||(await past.eps()).some(e=>e.was.some(l=>l.some(([c,m])=>c===clip&&same(m,t.src)))));
  for(const [id,d] of used){
    const s=all.find(x=>x.dir===id&&x.raw.id===id)||all.find(x=>x.raw.id===id&&x.j.specSha===d.spec_sha256)||null,now=(s&&target(id,s,all))||(!s||/^后期\//.test(s.j.src)&&!none(s,all)?noted(id):null);
    // 选用以后要求又改过的：用户点头的是当时那几秒，现在的和当时的都要看。当时是哪几秒查不到，就按这份素材整份看
    const stale=!!s&&!!d.spec_sha256&&s.j.specSha!==d.spec_sha256,was=kept[id]&&(!kept[id].spec||kept[id].spec===d.spec_sha256)?kept[id]:null;
    const moved=was&&now&&(was.sha!==now.sha||Math.abs(was.from-(now.from0??now.from))>now.frame/2||Math.abs(was.duration-(now.dur0??now.duration))>now.frame/2);
    const low=now||was||(!/^后期\//.test(s?s.j.src:'后期/')?{id,name:String(s.raw.name||'')||id.slice(4)||id,src:s.j.src,sha:s.j.srcSha,size:s.j.srcSize,frame:s.j.fd,sound:s.j.sound,below:[]}:null);
    const ts=[now,...(now&&now.more||[]),...(stale&&!was&&low?[{...low,...(d.source_sha256&&!/^后期\//.test(s.j.src)&&d.source_sha256!==low.sha?{sha:d.source_sha256,size:null}:{}),from:0,duration:1e6}]:was&&(stale||moved)?[was]:[])].filter(Boolean);
    // 找不出它管的是哪几秒（整件都没了，它底下那件没了）：知道是哪一份素材的，那份整份看；连哪一份都不知道的，这一集没处理过的每一段都算，停下来说，不能当没事。本来就不换原片的不看
    // 更新以前就在这个位置用着、后来整件删掉的，别的几件都记着、单单没有它：是单独一层的人物或者改了时长的，照以前的版本放行。搬来的、问着的、新版里点的不算
    const never=s?none(s,all)||!!names[id]&&names[id].none&&names[id].spec===s.j.specSha:kept0[id]&&kept0[id].layer||names[id]&&names[id].none||!asked.has(id)&&!d.no&&!kept0[id]&&Object.keys(kept).length>0;
    if(!ts.length&&!never){const r=through(s?s.j.srcSha:d.source_sha256||''),got=!!r.sha&&(!s||r.below.length>0);
      ts.push({id,name:s&&String(s.raw.name||'')||id.slice(4)||id,src:'',sha:got?r.sha:'',size:null,frame:1/30,sound:got?'':'不变',below:r.below,from:0,duration:1e6,any:!got});}
    const mask=!s||[s,...((plan(s.raw.id)||{}).below||[]).map(no=>all.find(x=>x.raw.id===no))].some(x=>x&&L.hides(x.raw));   // 是不是遮挡。人物层、另外做的新文件只替遮挡看：调色这类不带着也不会露出什么
    let home=false;for(const t of ts){
    const mine=clips.filter(p=>(!p.post||t.any&&p.post!==id)&&!(p.silent&&t.sound==='不变'));let hits=[];
    for(const p of mine){const h=at(p.media);if(t.any){const when=h&&bare(p,t);if(when)hits.push({p,when,own:true});continue;}
      // 倒放的放的是以前做的副本，原来那份素材没了也照样出得来：按内容认不了，就照它在哪儿、第几秒认
      if(!h&&p.reverse&&await wasIt(p.media,p.id,t)){const when=bare(p,t);if(when)hits.push({p,when,lost:true});else edge(p,hits,true);}
      // 素材还在，可处理好的成片这次用不上（没了、撞了、要重新点）：做副本时没有卡着头尾，和上面一样算
      if(!h||t.size&&h.st.size!==t.size)continue;const when=bare(p,t);if((when||p.reverse&&!p.tight)&&await post.hash(folder,h)===t.sha){if(when)hits.push({p,when});else edge(p,hits);}}
    // 倒放的副本没做成、改用以前那份的。素材改过名又认回来的，名字和后期里写的不一样，也算
    for(const p of mine)if(p.swapped.includes(id)&&!hits.some(x=>x.p===p))edge(p,hits);
    // 放着的是处理好的画面，可做它的那一串里没有这一件，也不是写明重做它的：用户点过「用」的这一处没遮上。接着做的那件没了、它下面那件又顶上来的，重做了下面那件、上面这件没跟着重做的，都是
    if(!t.any)for(const p of clips.filter(p=>p.post&&p.post!==id&&!(p.silent&&t.sound==='不变'))){const u=plan(p.post);if(u&&(u.sha!==t.sha||u.below.includes(id)||p.hi+u.from0<t.from-.3||p.lo+u.from0>t.from+t.duration+.3))continue;   // 不是同一份素材、不是这几秒的，不用细看
      const q=(await scan()).find(x=>x.id===p.post&&x.usable&&x.out_from!=null);if(!q)continue;const gap=holes(q.chain,id,t);if((q.chain.includes(id)||(q.yields||[]).includes(id))&&!gap.length)continue;
      const at0=q.from-q.out_from,moved={...p,media:q.media,lo:p.lo+at0,hi:p.hi+at0},whens=(gap.length?gap.map(([a,b])=>({...t,from:a,duration:b-a})):[t]).map(x=>bare(moved,x)).filter(Boolean),h=whens.length&&at(q.media);
      // 内容一样的另一份素材上放着的，是用户自己放的，不算
      if(!h||!same(q.media,t.src)&&!pieces.some(x=>x.id===id&&!x.guess&&same(x.media,q.media))&&!(await track(t.src)).some(m=>same(m,q.media))||t.size&&h.st.size!==t.size||await post.hash(folder,h)!==t.sha||await swapped(p,q.media,t,id,d,s))continue;for(const when of whens)hits.push({p:moved,when,own:true,over:true,...((t.below||[]).includes(q.id)?{low:q}:{on:q})});}
    if(!t.any)for(const p of clips.filter(p=>!p.post&&!(p.silent&&t.sound==='不变'))){const f=film0(p.media);if(!f||f.layer&&!mask||f.id===id||f.u.sha!==t.sha)continue;await scan();
      // 拿它接着做的、里面合着它的：得是现在这一份。它重跑过、用户又点了「用」的，早先做的里面还是旧的那份，要停下来说
      const old=f.line.some(no=>no===id||(all.find(x=>x.raw.id===no&&x.j.auto)||{j:{redo:[]}}).j.redo.includes(id));const line=old&&!mask?f.line:await from.intact(f.id),gap=holes(line,id,t);if(line.some(no=>no===id||(took[no]||[]).includes(id))&&!gap.length)continue;
      const moved={...p,media:f.u.src,lo:p.lo+f.u.from0,hi:p.hi+f.u.from0},whens=(gap.length?gap.map(([a,b])=>({...t,from:a,duration:b-a})):[t]).map(t=>{const x0=Math.max(t.from,f.u.from0),x1=Math.min(t.from+t.duration,f.u.from0+f.u.dur0);return f.rough?x1-x0>t.frame/2?[p.start,p.end,x0,x1]:null:bare(moved,t);}).filter(Boolean);
      if(!whens.length||!same(f.u.src,t.src)&&!(await track(t.src)).some(m=>same(m,f.u.src)))continue;
      // 记的是用户看过的这一份成片（带指纹，重做过就再问），也只记话里说过的那几秒；剪成几十截的，窗口里有一个按钮能全算上
      const film=at(p.media);for(const when of whens)hits.push({p:moved,when,own:true,over:true,direct:true,...(old&&!gap.length?{old}:{}),on:{id:f.id,version:'放'+String(film?await post.hash(folder,film)||'':'').slice(0,16),yields:[]}});}
    // 从原片另外做出来的新文件，和在它上面又做的后期（换上去的、直接放着的都看）
    if(!t.any&&mask)for(const p of clips.filter(p=>!(p.silent&&t.sound==='不变')))for(const x of await layers(p)){if(!await from.same(x,t))continue;const in1=(await from.has(x.chain)).has(id);if(in1&&t.lack)await scan();const gap=in1?holes(x.chain,id,t):[];if(in1&&!gap.length)continue;
      for(const [g0,g1] of gap.length?gap:[[t.from,t.from+t.duration]]){const lap=L.touch(x,g0,g1,t.frame);if(!lap)continue;const [x0,x1]=lap;
      const film=at(p.media),[a,b]=L.when(p,x,x0,x1);hits.push({p:{...p,media:t.src||p.media},when:[a,b,x0,x1],own:true,over:true,direct:true,made:x.made.split('/').pop(),...(x.on.length?{top:x.on[0]}:{}),...(x.stale.includes(id)?{old:true}:{}),on:{id:'新做的',version:'放'+String(film?await post.hash(folder,film)||'':'').slice(0,16),yields:[]}});}}
    // 同样内容的不止一份：这一集里打过码的那份好好地换上了，旁边另一份没处理过的是用户自己放的，不拦；换不上的时候只说原来那份。认不出哪份是原来的就都说
    // 从原来那份做的慢放、人物层，放着里面少了这一处的成片（over），都不算「原来那份好好地在这一集里」：用户给它点了「就这样用」，旁边另一份照旧要问
    // 只点了上面那件、底下的码跟着算同意的（d.ride）：原来那份还在老地方、内容也没变，才敢说旁边这份是用户自己放的。改过名、挪过地方、原处换成了别的文件、比不出内容的，认不出哪份是原来的，照旧停
    const stays=async()=>{const h=at(t.src);return !!h&&!!t.sha&&(!t.size||h.st.size===t.size)&&await post.hash(folder,h)===t.sha;};
    if(hits.some(x=>!same(x.p.media,t.src))){const own=[t.src,...(await scan()).filter(x=>x.id===id&&x.usable&&!x.guess).map(x=>x.media),...await track(t.src)],near=hits.filter(x=>!x.over&&own.some(m=>same(m,x.p.media)));near.forEach(x=>{x.own=true;});
      if(near.length||done.has(id)||d.ride&&done.has(d.ride)&&await stays())hits=[...near,...hits.filter(x=>x.over)];else for(const x of hits)if(!x.own)x.twin=true;}
    else hits.forEach(x=>{x.own=true;});
    home=home||hits.some(x=>!x.twin&&!x.over);
    if(s){   // 内容对不上的：原处那份换过、改过，或者挪走以后又重新压过。软件认得出它就是那份素材时也算露着
      const ps=(await scan()).filter(x=>x.id===id),lost=stale||asked.has(id)||ps.every(x=>x.guess||x.state==='原片换了');   // 要求也改过的，状态先说要求，看不出原片换没换，照名字再认一遍
      if(lost&&mine.length){const eps=await past.eps(),been=await track(t.src);
        for(const p of mine){const when=bare(p,t);if(!when||!at(p.media)||hits.some(x=>x.p===p))continue;const h=at(p.media);if((!t.size||h.st.size===t.size)&&await post.hash(folder,h)===t.sha)continue;let it=been.some(x=>same(x,p.media));
          if(!it&&t.long&&eps.some(e=>e.was.some(l=>l.some(([c,m])=>c===p.id&&same(m,t.src))))){const q=await post.probe(at(p.media));it=!!q.duration&&Math.abs(q.duration-t.long)<.12;}
          if(it)hits.push({p,when,changed:true});}}}
    if(hits.length)await scan();hits=hits.filter(x=>!allowed(x.p,id,t,within(x.when,x.p,opts),x.on||x.low));   // 用户自己选了这一段用原片的，到这里才去掉：先要靠它认出哪份是原来那份
    if(hits.some(x=>x.changed))hits=hits.filter(x=>x.changed||x.own);   // 找着了换过、改过的那一份，旁边内容一样的就不用说了
    if(hits.length)found.push({id,t,s,hits,stale});}
    // 两段里有一段落在原来那份素材上，另一段只碰到旁边内容一样的另一份：另一份是用户自己放的，不说
    if(home)for(let i=found.length-1;i>=0;i--)if(found[i].id===id&&!(found[i].hits=found[i].hits.filter(x=>!x.twin)).length)found.splice(i,1);
  }
  // 新的一件只补了旧的缺的那几秒（写明是重做它的），后来用户把旧的退回了：旧的遮着的那几秒放出来是原画面。用户多半以为新的已经整件替了它，停一次说清；新的那件做出来以前就退回的，是真不要，不说
  const gave=[];for(const [id] of used){const x=all.find(y=>y.raw.id===id);if(!x||asked.has(id))continue;const line=[x,...((plan(id)||{}).below||[]).map(no=>all.find(y=>y.raw.id===no))].filter(Boolean);
    for(const z of line)if(z.raw.auto!==true)for(const no of z.j.redo){const d=decs0[no],s=all.find(y=>y.raw.id===no),t=d&&d.state==='退回'&&!asked.has(no)&&!off.has(no)&&s&&target(no,s,all);if(!t||Date.parse(d.at)<Date.parse(z.raw.created))continue;
      // 只看它做出来的、又是用户要的那几秒；以前算错时间的（skew）分不清要的是哪几秒，做出来的都算
      const x0=s.j.skew?t.from0:Math.max(t.from0,t.from),x1=s.j.skew?t.from0+t.dur0:Math.min(t.from0+t.dur0,t.from+t.duration);if(!(x1>x0))continue;
      const own={...t,from:x0,duration:x1-x0};for(const p of clips){if(p.post||p.silent&&t.sound==='不变')continue;const when=bare(p,own),h=when&&at(p.media);if(!h||t.size&&h.st.size!==t.size||!same(p.media,t.src)&&!(await track(t.src)).some(m=>same(m,p.media))||await post.hash(folder,h)!==t.sha)continue;
        const key=['少一处',no,'退',String(d.at||'')].join('|'),now=within(when,p,opts);if(M.rawAllowed(mayRaw,key,now[2],now[3])||allowed(p,no,own,now))continue;gave.push({id:no,s,t,p,when,on:id,key});}}}
  if(!found.length&&!gave.length)return [];
  await scan();const decs=Object.fromEntries(used),nameOf=id=>{const x=all.find(y=>y.dir===id);return x&&String(x.raw.name||'')||id.slice(4)||id;},out=[];
  for(const {id,t,s,hits,stale} of found){const ps=pieces.filter(p=>p.id===id),p=ps.find(x=>!x.usable)||ps[0],above=[...new Set(pieces.filter(q=>q.id!==id&&q.chain.includes(id)).map(q=>nameOf(q.id)))];
    const other=p&&/^和 (.+?) 改的是同一段/.exec(p.why||''),low=p&&/^它是接着 (?:后期\/)?(\S+?)(?:\/成片\.mp4)? 做的/.exec(p.why||'');
    // 它自动带着的码后来重做过，素材（带着码的那份）就跟着变了：不是用户的原片动过，说清是哪一件
    const turned=[];if(s&&s.j.carried&&p&&p.state==='原片换了')for(const [no,was] of Object.entries(s.j.carried.took)){const x=all.find(y=>y.raw.id===no),h=x&&!x.away&&at('后期/'+x.dir+'/成片.mp4');if(!x||!x.j.auto&&(!h||x.j.specSha!==was.spec||await post.hash(folder,h)!==was.out))turned.push(no);}
    const why=!s||s.away?{kind:'gone',dir:id}:asked.has(id)?{kind:'moved',...(chose.has(id)?{seen:true}:{})}:!post.fileAt(folder,await post.filmOf(folder,'后期/'+s.dir,decs[id]))?{kind:'film',dir:s.dir}
      :decs[id].ride?{kind:'rest',me:[id.slice(0,3),nameOf(id)],on:[decs[id].ride.slice(0,3),nameOf(decs[id].ride)]}
      :stale?{kind:'again'}:!p&&/^后期\//.test(s.j.src)?{kind:'below',names:[[s.j.src.split('/')[1].slice(0,3),nameOf(s.j.src.split('/')[1])]]}:!p?{kind:'other'}:p.drift?{kind:'drift',no:id.slice(0,3),names:p.drift.map(x=>[x.slice(0,3),nameOf(x)]),...(p.back?{back:p.back.map(x=>[x.slice(0,3),nameOf(x)])}:{})}:p.wait?{kind:'wait',names:p.wait.map(x=>[x.slice(0,3),nameOf(x)])}:turned.length?{kind:'drift',no:id.slice(0,3),names:turned.map(x=>[x.slice(0,3),nameOf(x)])}:p.state==='原片换了'?{kind:'changed'}:p.state==='要重新点'||p.state==='要求改了'?{kind:'again'}
      :other?{kind:'clash',ids:[id,...other[1].split('、')].sort(),names:[id,...other[1].split('、')].sort().map(x=>[x.slice(0,3),nameOf(x)])}:low?{kind:'below',names:[[low[1].slice(0,3),nameOf(low[1])]]}:above.length&&!p.usable?{kind:'above',others:above}:/读不/.test(p.why||'')?{kind:'busy'}:{kind:'other'};
    const tag=x=>[x.slice(0,3),nameOf(x)],pair=why.kind==='clash'?why.ids.map(x=>pieces.find(y=>y.id===x&&y.conflict.length)).filter(Boolean):[],old=pair.find(x=>x.after);
    // 撞的两件里，一件是把另一件底下的重做了：少的是叠在上面的那一处
    const over2=pair.find(x=>pair.some(y=>y!==x&&(x.yields||[]).some(z=>y.chain.includes(z)))),lost2=over2&&pair.find(y=>y!==over2&&over2.yields.some(z=>y.chain.includes(z)));
    // 合成一件时要盖住素材的哪几秒
    const whole=pair.length>1?[Math.min(...pair.map(x=>x.from)),Math.max(...pair.map(x=>x.from+x.duration))]:null;
    // 叠着做的：最底下那件当时没做满、还没重做，上面这件就对不上
    const root=(t.below||[]).at(-1),low0=root&&used.some(([u])=>u===root)&&all.find(x=>x.raw.id===root),under=low0&&post.short(low0.j).left.length&&!used.some(([u])=>u!==root&&(took[u]||[]).includes(root))?root:'';
    for(const {p:c,when,changed:edited,lost,on,low:air,direct,made,top,old:past1,twin} of hits){const part=t.lack&&ps.some(x=>x.usable)&&t.lack.some(([a,b])=>when[2]>=a-.002&&when[3]<=b+.002);
      const why1=on&&!['moved','busy','again'].includes(why.kind)?{kind:made?'made':direct?'direct':'covered',...(made?{film:made}:{}),...(top?{top:tag(top)}:{}),...(past1?{old:true}:{}),me:tag(id),on:tag(on.id),redone:!!(on.yields||[]).length,accept:[less(id,on)],gone:!s||s.away}
        :under&&['other','below','above'].includes(why.kind)?{kind:'stacked',me:tag(id),on:tag(under),...(part?{accept:[t.key]}:{accept:[...new Set([id,under])].filter(x=>!air||x!==air.id).map(x=>less(x,air||{id:'原',version:x===id?t.ver:(plan(x)||{}).ver}))})}
        :lost2?{kind:'covered',ids:why.ids,me:tag(lost2.id),on:tag(over2.id),redone:true}:old?{kind:'left',ids:why.ids,me:tag(old.id),on:tag(why.ids.find(x=>x!==old.id)),whole}:whole?{...why,whole}:why;const row={id,base:t.sha,shown:on&&!direct?on.id:'',seen:on||air?(on||air).id+':'+String((on||air).version||''):'',clip:c.id,back:c.reverse,media:c.media,page:!!s&&!s.away&&s.dir===id,from:when[0],to:when[1],src:[when[2],when[3]],file:c.media.split('/').pop(),job:t.name,...(lost?{kind:'lost'}:c.swapped.includes(id)?{kind:'reversed',note:c.why}:edited&&!stale&&!asked.has(id)?{kind:'changed'}:part&&!on&&!under?{kind:'short',accept:[t.key],...(t.skew?{skew:true}:{})}:!on&&(off.has(id)||c.off.includes(id))&&ps.some(x=>x.usable)?{kind:'off'}:twin&&ps.some(x=>x.usable)?{kind:'twin',others:[t.src.split('/').pop()]}:why1)};
      if(row.kind==='moved'&&(off.has(id)||c.off.includes(id)))row.raw=[[id,...c.span]];out.push(row);}}   // raw：时间线上写着用原片的，话里要说照旧，点了「都照用」就记这几段
  for(const x of gave)out.push({id:x.id,clip:x.p.id,back:x.p.reverse,media:x.p.media,page:x.s.dir===x.id,from:x.when[0],to:x.when[1],src:[x.when[2],x.when[3]],file:x.p.media.split('/').pop(),job:x.t.name,kind:'gave',me:[x.id.slice(0,3),nameOf(x.id)],on:[x.on.slice(0,3),nameOf(x.on)],accept:[x.key]});
  // 接着做的几件同一段都换不上：只说最上面那件，点「这段用原片」时几件一起改
  const lower=new Map([...gave.map(x=>[x.id,[]]),...found.map(f=>[f.id,[...new Set([...(f.t.below||[]),...(f.s&&f.s.j.carried?Object.keys(f.s.j.carried.took):[]),...(took[f.id]||[]).filter(x=>(decs[x]||{}).ride)])]])]),on=(a,b)=>a.clip===b.clip&&b.from>=a.from-.05&&b.to<=a.to+.05;
  for(const x of out){const under=lower.get(x.id).filter(id=>used.some(([u])=>u===id));if(under.length)x.ids=[...new Set([...(x.ids||[x.id]),...under])];}
  const rows=out.filter(b=>{const a=out.find(a=>a!==b&&lower.get(a.id).includes(b.id)&&on(a,b));if(a&&b.raw)a.raw=[...(a.raw||[]),...b.raw];return !a;});
  // 同一件、同一个片段上挨着或者叠着的（当时的那几秒和现在的那几秒）并成一段说
  rows.sort((a,b)=>a.from-b.from||a.to-b.to);for(let i=0;i<rows.length;i++)for(let k=i+1;k<rows.length;k++){const a=rows[i],b=rows[k];if(a.id===b.id&&a.clip===b.clip&&a.kind===b.kind&&a.seen===b.seen&&JSON.stringify(a.accept)===JSON.stringify(b.accept)&&b.from<=a.to+1e-3){a.to=Math.max(a.to,b.to);a.src=[Math.min(a.src[0],b.src[0]),Math.max(a.src[1],b.src[1])];rows.splice(k--,1);}}
  const once=new Map();for(const x of rows.sort((a,b)=>a.from-b.from||a.to-b.to)){const k=[x.from.toFixed(3),x.to.toFixed(3),x.file,x.kind==='covered'||x.kind==='direct'||x.kind==='made'?x.me[0]+'<'+(x.film||x.on[0]):x.ids?x.ids.join():x.id,...x.src.map(s=>s.toFixed(2))].join('|');if(!once.has(k))once.set(k,x);}   // 撞在一起的两件合成一行，别的各是各的（名字一样也是两件）
  const rows0=[...once.values()];
  // 这几秒（素材从 a 到 b）用户选用的有哪几处，从哪一份成片接着做起，还差哪几件（只算这次说到的 ids，点过就这样用的不再叫人做）。被别的选用的一件接过去了的不算，它遮的地方在那一件里
  rows0.plan=(base,a,b,shown,film,ids)=>{const span=id=>plan(id),near=used.map(([id])=>id).filter(id=>{const t=span(id);return t&&t.sha===base&&Math.min(b,t.from+t.duration)-Math.max(a,t.from)>.02;}),live=near.filter(x=>!near.some(z=>z!==x&&(took[z]||[]).includes(x)));
    const all0=x=>{const t=span(x),line=[x,...t.below];return line.flatMap(no=>[no,...(took[no]||[])]).filter(no=>{const u=no!==x&&!line.includes(no)&&span(no);return !u||!holes(line,no,u).some(([p,q])=>Math.min(q,b)-Math.max(p,a)>.02);});},whole=x=>[x,...span(x).below].every(no=>{const t=span(no);return t&&!(t.lack||[]).some(([p,q])=>Math.min(q,b)-Math.max(p,a)>.02)&&used.some(([u])=>u===no)&&!pieces.some(y=>y.id===no&&y.state!=='用');})&&span(x).from0<=a+.05&&span(x).from0+span(x).dur0>=b-.05;
    const start=shown||live.filter(whole).sort((x,y)=>all0(y).filter(z=>live.includes(z)).length-all0(x).filter(z=>live.includes(z)).length||y.localeCompare(x))[0]||'',done=new Set(start?all0(start):[]);
    const rest=live.filter(x=>!done.has(x)&&ids.includes(x)).sort((x,y)=>span(x).below.length-span(y).below.length||x.localeCompare(y)),name=x=>[x.slice(0,3),nameOf(x)],ends=(start?rest.concat(start):rest).map(span);
    return {start:start?name(start):null,rest:rest.map(name),whole:ends.length?[Math.max(0,Math.min(...ends.map(t=>t.from))),Math.max(...ends.map(t=>t.from+t.duration))]:null,
      // 点了「就这样用」记下的，就是话里点了名的这几件，一件不多。covers：要并进来的几件，是不是都点了名，或者由点了名的接过去了
      named:[...(start&&!shown?[start]:[]),...rest],only:rest,accept:[...(start&&!shown?[start]:[]),...rest].map(x=>less(x,film||{id:'原',version:(span(x)||{}).ver})),
      covers:list=>{const said=[...(start?[start]:[]),...rest];return list.every(x=>said.some(z=>z===x||heir(z,!film).has(x)));}};};
  rows0.plan.less=less;
  // 成员写过原因以后，放着的那件又往上接、重做了：看过的那一件和它底下的都接过去了，还算看过
  rows0.carry=(was,now)=>{const [w,v]=was.split(':'),own=pieces.find(x=>x.id===now.split(':')[0]&&x.chain);return !!own&&carriedOver(w,v,new Set(own.chain.flatMap(no=>[no,...(took[no]||[])])));};
  return rows0;
}
// 同一个片段、同样几秒，叠着的好几处都说换不上：合成一处，一次说清还差哪几件、按什么次序一口气做完，不然用户照着做一件又冒出一件。守的一样没少：哪一处都还停着
const STACK=new Set(['stacked','covered','clash','left','other','below','above']);
function gather(rows,plan){const out=[],left=[...rows];while(left.length){const x=left.shift();if(!STACK.has(x.kind)||!plan||!x.base){out.push(x);continue;}
    const same=left.filter(y=>STACK.has(y.kind)&&y.clip===x.clip&&y.base===x.base&&Math.abs(y.src[0]-x.src[0])<.05&&Math.abs(y.src[1]-x.src[1])<.05);if(!same.length&&(!['stacked','covered'].includes(x.kind)||(x.ids||[]).length<2)){out.push(x);continue;}
    // 底下放着的是哪一份：shown 是话里说「现在放的」那一件，film 是记的时候写上的
    const all=[x,...same],shown=(all.find(y=>y.shown)||{}).shown||'',at=x.seen.indexOf(':'),film=x.seen?{id:x.seen.slice(0,at),version:x.seen.slice(at+1)}:null,ids=[...new Set(all.flatMap(y=>y.ids||[y.id]))],way=plan(x.base,x.src[0],x.src[1],shown,film,ids);
    // 说不全的不并：放着的不是同一份、有一件没点到名，各说各的，各点各的，多问一次不要紧
    const pair=x.kind==='stacked'&&way.rest.length===2&&!way.start;
    if(way.rest.length<2||!same.length&&pair||all.some(y=>y.seen!==x.seen)||!way.covers(ids)){out.push(x);continue;}
    for(const y of same)left.splice(left.indexOf(y),1);
    const id=way.only[way.only.length-1],last=all.find(y=>y.id===id)||x;out.push({...last,id,job:way.rest[way.rest.length-1][1],from:x.from,to:x.to,src:x.src,ids:way.named,kind:'pile',...(shown?{air:true}:{}),start:way.start,rest:way.rest,whole:way.whole,accept:way.accept.map(k=>[k,...x.src])});}
  // 合好的那一处，旁边还有只说到其中几件的：里面那几秒已经说全了的，不再另说一遍；紧挨着的（底下那件做到一半的，前后放着的不是同一份），连起来一次说清。记的时候各段还记各段当时放着的那一份
  for(let i=0;i<out.length;i++){const p=out[i];if(p.kind!=='pile'&&p.kind!=='stacked')continue;
    for(let j=0;j<out.length;j++){const r=out[j],near=x=>x>-1e-3&&x<=1e-3,twice=p.kind==='stacked';if(j===i||twice&&(r.kind!=='stacked'||r.id!==p.id||r.on[0]!==p.on[0])||!STACK.has(r.kind)&&r.kind!=='pile'||r.clip!==p.clip||r.base!==p.base||r.back!==p.back||!(r.ids||[r.id]).every(x=>p.ids.includes(x)))continue;
      if(!twice&&r.seen===p.seen&&r.from>=p.from-1e-3&&r.to<=p.to+1e-3){out.splice(j,1);if(j<i)i--;j--;continue;}
      if(p.start||r.start||r.shown||p.shown||!r.accept||!near(r.from-p.to)&&!near(p.from-r.to))continue;
      const at=r.seen.indexOf(':'),film=r.seen?{id:r.seen.slice(0,at),version:r.seen.slice(at+1)}:null,add=film&&!twice?(r.ids||[r.id]).filter(x=>x!==film.id).map(x=>[plan.less(x,film),...r.src]):r.accept;
      Object.assign(p,{from:Math.min(p.from,r.from),to:Math.max(p.to,r.to),src:[Math.min(p.src[0],r.src[0]),Math.max(p.src[1],r.src[1])],accept:[...p.accept,...add],seen:[...new Set([p.seen,r.seen])].filter(Boolean).join('+')});out.splice(j,1);if(j<i)i--;j=-1;}}
  return out;}
// 回这一次要出的几秒里露着的（只导一段时，opts.from、opts.to 之外的不算；要先照整集认完再截，不然同样内容的两份会认混）
// 清单要传到窗口里去，上面不能挂函数。窗口上面那段话只说头几处，后面的在按钮那一行里说清（said）：没念过的不给点
const unmet=async(folder,doc,opts)=>(await look(folder,doc,opts)).rows.map((x,i)=>i>=say.MOST&&x.accept?{...x,said:say.line(x)}:x);
async function look(folder,doc,opts={}){const a=Number.isFinite(opts.from)?opts.from:0,b=Number.isFinite(opts.to)?opts.to:Infinity;
  const cut=x=>{const from=Math.max(x.from,a),to=Math.min(x.to,b),long=x.to-x.from,k=(x.src[1]-x.src[0])/long,[l,r]=[(from-x.from)*k,(x.to-to)*k];   // 素材的那几秒也跟着截，原因只管说过的
    return {...x,from,to,src:x.back?[x.src[0]+r,x.src[1]-l]:[x.src[0]+l,x.src[1]-r]};};
  const got=await bareAll(folder,doc,opts);
  return {rows:gather(got.map(cut).filter(x=>x.to-x.from>1e-3).map(x=>x.accept?{...x,accept:x.accept.map(k=>Array.isArray(k)?k:[k,...x.src])}:x),got.plan).map(({base,shown,seen,...x})=>shownAs(seen?{...x,seen}:x)),carry:got.carry||(()=>false)};}
// 舍到 0.1 秒只为了显示，拦不拦照没舍过的算；舍完两头一样的（只露了两三帧），起点往前、终点往后各取一格
function shownAs(x){const from=round(x.from),to=round(x.to);return {...x,...(to>from?{from,to}:{from:Math.floor(x.from*10+1e-6)/10,to:Math.ceil(x.to*10-1e-6)/10})};}
// 以前没做满、用户还没说过就这样用的，在哪几集里露着：[{ep, id, from, to, file}]。项目里一处都没有的，只看后期那边扫出来的，不读时间线
async function shorts(folder){const {pieces,gave}=await post.scan(folder);if(!gave&&!pieces.some(p=>p.state==='用'&&p.short&&!p.short_ok))return [];const out=[];
  for(const x of inside.list(folder,'时间线')){if(!x.file||!/\.json$/i.test(x.name))continue;let d=null;try{const r=inside.readCapped(folder,'时间线/'+x.name,64<<20);d=JSON.parse(String(r&&r.text||'').replace(/^\uFEFF/,''));}catch{}if(!d||d.format!==M.FORMAT||!Array.isArray(d.tracks))continue;
    const doc=M.normalize(d).doc;if(!doc)continue;for(const r of await unmet(folder,M.flatten(doc,{posts:pieces,mediaDur:rel=>doc.media[rel]&&doc.media[rel].duration||0}),{}))if(r.kind==='short'||r.kind==='stacked'||r.kind==='pile'||r.kind==='gave')out.push({ep:x.name.replace(/\.json$/i,''),id:r.id,from:r.from,to:r.to,file:r.file,less:r.accept||[],...(r.kind==='stacked'?{me:r.me,on:r.on,who:[r.on,r.me]}:r.kind==='pile'?{me:r.rest[0],on:r.start||r.rest[0],who:[...(r.start&&!r.air?[r.start]:[]),...r.rest]}:r.kind==='gave'?{gave:true,me:r.me,on:r.on}:{})});}
  return out;}
// 出片、导工程前都过这里。没有露着的回空的。
// 窗口里用户自己点的（window）：有露着的就停在那里，由用户在窗口里选。
// 成员替用户出的（member：{ep 哪一集, why 它写的原因, trial 试看片或者只导一段}）：先退给成员一次，说清第几秒、为什么、怎么办；它看过、写一句原因就照出，回 [{from, to, file, job, why}]。
// 软件也会认错，所以只提醒、不拦死。原因只管退过的那几处：按哪一集、哪件后期、素材自己的第几秒认，片段挪了、剪短了还是同一处；多露出来的、别处的再退一次。
// 用户后来又点过一次「用这一版」的，以前写的原因不再管（键里带着用户那次决定的指纹）；试看时写的原因只管试看，不带到正式成片。
async function check(folder,doc,opts){opts=opts||{};const {rows:left,carry}=await look(folder,doc,opts);if(!left.length)return [];
  const ep=String(opts.member&&opts.member.ep||''),held=(rows,more)=>Object.assign(Error((ep?ep+'：':'')+say(rows,!opts.window)+(more||'')),{code:'HELD',rows});if(opts.window||!opts.member)throw held(left);
  const why=String(opts.member.why||'').replace(/\s+/g,' ').trim(),trial=opts.member.trial?'试看|':'',decs=post.decisions(folder),book=readBook(folder);
  const mark=x=>crypto.createHash('sha256').update((x.ids||[x.id]).map(id=>{const d=decs[id]||{};return [id,d.spec_sha256,d.output_sha256,d.at].join();}).join('|')).digest('hex').slice(0,16),key=x=>ep+'|'+x.id+'|'+mark(x)+(x.seen?'|'+x.seen:'');   // seen：说原因的时候放着的是哪一件哪一份
  // 同一处的记号：现在这一份的，和看过以后又往上接、重做了还算看过的
  const keys=(list,x,pre='')=>{const head=pre+ep+'|'+x.id+'|'+mark(x)+'|';return [pre+key(x),...(x.seen?[...new Set(list.map(y=>y[0]))].filter(k=>k.startsWith(head)&&k!==pre+key(x)&&carry(k.slice(head.length),x.seen)):[])];};
  const has=(list,x,pre='')=>keys(list,x,pre).some(k=>M.rawAllowed(list,k,x.src[0],x.src[1])),put=(list,x,pre,...more)=>list.push([pre+key(x),x.src[0],x.src[1],...more]),told=x=>has(book.said,x)||!!trial&&has(book.said,x,trial);
  let open=left.filter(x=>!told(x));const good=sentence(why),yes=good?open.filter(x=>has(book.shown,x)):[];
  for(const x of yes)put(book.said,x,trial,why.slice(0,300),new Date().toISOString());open=open.filter(x=>!yes.includes(x));for(const x of open)if(!has(book.shown,x))put(book.shown,x,'');
  const kept=!yes.length&&!open.length||writeBook(folder,book);
  if(open.length&&!(good&&!kept))throw held(open,why&&!good?'\n'+say.WHY_AGAIN:'');   // 记不下来（用户文件夹写不进去）就认这一次写的，不让它来回退
  const reason=x=>{let r=why;const mine=[...keys(book.said,x),...(trial?keys(book.said,x,trial):[])];for(const s of book.said)if(mine.includes(s[0])&&s[1]<x.src[1]+.05&&s[2]>x.src[0]-.05&&s[3])r=s[3];return r;};
  return left.map(x=>({from:x.from,to:x.to,file:x.file,job:x.job,why:reason(x),...(opts.src?{media:x.media,src:x.src}:{})}));}
// 像不像一句原因：空的、太短的、只说「继续」「没问题」的不算
function sentence(t){const bare=t.replace(/[\s\p{P}\p{S}]/gu,'');return bare.length>=3&&!/^(?:请|就|先|看过|看了|不用管|知道了|这|那|要|按|直接|可以|强制|确认|已|我|都|再|了|的|吧|这样|继续|照出|照旧|导出|出片|没问题|没有问题|没毛病|跳过|忽略|通过|放行|同意|好的?|ok|yes|go|force|skip)+$/i.test(bare);}
const bookFile=folder=>path.join(post.userDir(),'后期决定',post.projectKey(folder),'露着的.json');
function readBook(folder){let d=null;try{d=JSON.parse(fs.readFileSync(bookFile(folder),'utf8'));}catch{}const ok=l=>(Array.isArray(l)?l:[]).filter(x=>Array.isArray(x)&&typeof x[0]==='string'&&Number.isFinite(x[1])&&Number.isFinite(x[2]));return {shown:ok(d&&d.shown),said:ok(d&&d.said)};}
function writeBook(folder,book){const f=bookFile(folder),tmp=f+'.'+process.pid+'.tmp';try{fs.mkdirSync(path.dirname(f),{recursive:true});fs.writeFileSync(tmp,JSON.stringify({shown:book.shown.slice(-2000),said:book.said.slice(-2000)}));fs.renameSync(tmp,f);return true;}catch{return false;}}
// 出好了：记一行，交片时软件照它对用户说（plugins/cut/raw_kept.py）。what：film 成片，sound 只有声音的；导工程的由 mended.py 记，写的是 jianying、nle、pr、board；file 是在项目里的哪个文件，ep 是哪一集，part 是只导了一段。
// 这一次没有露着的也记（rows 空），不然后来修好了、同名再出一次，还会拿上一次的去说。从来没露过的项目不写
function note(folder,what,file,rows,ep,part){try{const f=path.join(path.dirname(bookFile(folder)),'用了没处理过的.jsonl');if(!rows.length&&!fs.existsSync(f))return;fs.mkdirSync(path.dirname(f),{recursive:true});fs.appendFileSync(f,JSON.stringify({at:Date.now()/1000,what,file,ep:String(ep||''),...(part?{part:true}:{}),rows})+'\n');}catch{}}
module.exports={shorts,where,note,sentence,check,unmet,parts,bare,shownAs};
