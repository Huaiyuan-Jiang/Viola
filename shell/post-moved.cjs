// 项目文件夹改名、挪地方、复制一份、搬回来，或者用了别的项目以前的名字：用户在后期页定过的还算不算数。
// 决定存在用户文件夹里，按项目文件夹的位置分开放（post-store.cjs），因为项目里的东西成员都写得到。位置一变就对不上，所以另外靠三样东西认，不猜：
//   一，项目自己的编号，写在 后期/项目编号.txt，跟着文件夹走，下面还列着哪几件选了「用」，抄件丢了也查得到；用户文件夹里每个位置也记着它是哪个编号的。没定过后期的项目不建。
//   二，流水：用户每定一次，在用户文件夹里记一笔，只加不改。
//   三，项目里的抄件（你的决定.json）说的是这个文件夹最后一次是哪一次决定。它自己不算数，要在流水或别的位置的记录里查得到一模一样的一笔才算。
// 搬家：老位置不在了，编号不变，照抄件说的那一笔。复制：老位置还在，照抄件说的那一笔（复制那一刻的），另发一个编号，以后各走各的。
// 搬回来：编号相同，旧记录和抄件说的那一笔比时间，新的算数。别的项目占过这个名字：编号不同（更新以前定的项目没有编号，也算），那份旧记录挪到一边，不理也不删。
// 拿不准的（抄件没了、坏了、被改写过、查不到，或者记着的和现在的成片对不上而旧的一笔对得上）记成没确认，让用户在窗口里点一次；没确认前由 cut/post-guard.cjs 拦着出片。
'use strict';
const fs=require('node:fs');const path=require('node:path');const inside=require('./inside.cjs');const store=require('./post-store.cjs');
const line=()=>require('./post.cjs');const NUMBER='项目编号.txt',isNo=x=>typeof x==='string'&&/^[0-9a-f]{24}$/.test(x);
const parse=text=>{try{return JSON.parse(String(text).replace(/^\uFEFF/,''));}catch{return null;}};
const small=(folder,rel)=>{try{const r=inside.readCapped(folder,rel,1<<20);return r&&typeof r.text==='string'?r.text:null;}catch{return null;}};
const base=dir=>line().HOME+'/'+dir+'/';
// 两笔是不是同一次。新的每一笔有自己的号；以前的没有号，看时间、用还是退回、三样指纹
const same=(a,b)=>!!a&&!!b&&a.state===b.state&&a.spec_sha256===b.spec_sha256&&a.output_sha256===b.output_sha256&&a.source_sha256===b.source_sha256&&(a.no||b.no?a.no===b.no:a.at===b.at);
const time=e=>e.no?parseInt(e.no,36):Date.parse(e.at)||0;

// 项目自己的编号
const noFile=folder=>(small(folder,line().HOME+'/'+NUMBER)||'').split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
function numberOf(folder){const t=noFile(folder)[0]||'';return isNo(t)?t:'';}
// 编号下面列着的：选了「用」的几件，每行是 编号 空格 它管的是哪份原片的哪几秒（post-guard.cjs 的 where）。整件没了、又换了电脑，也知道哪一段该是处理过的。回 {编号: 那几样}
const about=t=>{const x=parse(t),n=v=>typeof v==='number'&&Number.isFinite(v),str=v=>typeof v==='string'&&v.length<1000;if(!x||typeof x!=='object'||Array.isArray(x))return {};if(x.none===true)return {none:true,...(str(x.spec)?{spec:x.spec}:{})};
  return /^[0-9a-f]{64}$/.test(x.sha||'')&&n(x.from)&&n(x.duration)&&x.duration>0&&n(x.frame)&&x.frame>0?{sha:x.sha,src:str(x.src)?x.src:'',from:x.from,duration:x.duration,frame:x.frame,sound:str(x.sound)?x.sound:'',spec:str(x.spec)?x.spec:'',below:(Array.isArray(x.below)?x.below:[]).filter(y=>line().ID.test(y)).slice(0,64)}:{};};
const listed=folder=>Object.fromEntries(noFile(folder).slice(1).map(x=>[x.split(/\s/)[0],x]).filter(([id])=>line().ID.test(id)).map(([id,x])=>[id,about(x.slice(id.length))]));
function setNumber(folder,no,ids=listed(folder)){inside.write(folder,line().HOME+'/'+NUMBER,[no,...Object.keys(ids).sort().map(id=>(id+' '+(Object.keys(ids[id]).length?JSON.stringify(ids[id]):'')).trim())].join('\n'));}
// 定过以后调：把选了「用」的几件重写一遍，只划用户在这台上退回过的；这台不认识的不动。写不进去不要紧，它只是多一样凭据
function mark(folder,texts){try{const no=numberOf(folder);if(!no)return;const had=listed(folder),ids={...had},todo={};
  for(const [id,d] of Object.entries(store.all(folder)))if(d&&d.state==='用'){if(!had[id]||had[id].spec!==d.spec_sha256)todo[id]=d;}else if(d&&d.state==='退回')delete ids[id];
  if(Object.keys(todo).length){const got=require('./cut/post-guard.cjs').where(folder,todo,texts);for(const id of Object.keys(todo))ids[id]=got[id]?about(JSON.stringify(got[id])):had[id]||{};}
  const text=x=>JSON.stringify(Object.entries(x).sort());if(text(ids)!==text(had))setNumber(folder,no,ids);}catch{}}
// 用户点「用」「退回」以前调：两边的编号都要在。写不进去就抛，由后期页当场告诉用户没记下
function ensure(folder){const mine=store.number(folder),its=numberOf(folder),no=its||mine||store.fresh();if(!its)setNumber(folder,no);if(mine!==no)store.setNumber(folder,no);return no;}

// 项目里的每一件：{dir 现在的文件夹, id, raw 活.json, copy 抄件, broken 抄件在但读不出}
function jobsOf(folder,dirs){const out=[];
  for(const dir of dirs){const words=small(folder,base(dir)+line().SPEC),raw=parse(words||''),id=raw&&line().ID.test(dir)&&line().cleanSpec(raw,dir)?dir:raw&&typeof raw.id==='string'&&line().ID.test(raw.id)?raw.id:'';   // 和剪辑页一样：成片写在这个文件夹里的就照文件夹的名字，不然照活.json 里的编号
    const text=small(folder,base(dir)+line().MINE),copy=text==null?null:line().cleanDecision(parse(text));
    if(!id){if(copy&&line().ID.test(dir))out.push({dir,id:dir,raw:{},copy,broken:false});continue;}   // 活.json 坏了，抄件还在：照样算一件
    if(id!==dir&&(dirs.includes(id)||out.some(x=>x.id===id)))continue;
    out.push({dir,id,raw,copy,words,broken:text!=null&&!copy});}
  return out;}

// 剪辑页每五秒来问一次：后期里的文件夹、抄件、用户那边的记录都没变，半分钟内照上次的回；这里一件都没定过的，没变就不重找
const recent=new Map();
async function settle(folder){
  const dirs=inside.list(folder,line().HOME).filter(x=>x.dir).map(x=>x.name).sort();if(!dirs.length&&!numberOf(folder))return [];
  const seen=d=>['MINE','SPEC'].map(k=>{const h=inside.stat(folder,base(d)+line()[k]);return h?h.st.size+':'+h.st.mtimeMs:'-';}).join();
  const sig=()=>dirs.map(d=>d+'='+seen(d)).join('|')+'|'+store.stamp(folder)+'|'+numberOf(folder),last=recent.get(folder);if(last&&last.sig===sig()&&Date.now()-last.t<(last.none?600000:30000))return last.asked;
  let got;try{got=await look(folder,dirs);}catch{return jobsOf(folder,dirs).filter(j=>j.copy||j.broken).map(shown);}   // 出了岔子一件都不敢认，出片前拦着
  if(got.shaky)return got.asked;   // 没写成的，下次从头再认
  if(recent.size>50)recent.clear();recent.set(folder,{sig:sig(),t:Date.now(),asked:got.asked,none:got.none});return got.asked;
}
// 回 {asked 没确认的, none 一件都没定过, shaky 没写成}
async function look(folder,dirs){
  const jobs=jobsOf(folder,dirs);let its=numberOf(folder),pending=new Set(store.pending(folder)),have=store.known(folder),mine=store.number(folder);
  // 一样都没有：从没定过，或者以前的版本在别处定过而抄件也没了
  const log=store.log(),at0=new Map(),here=j=>{if(!have)return null;if(!at0.has(j.id))at0.set(j.id,line().cleanDecision(store.read(folder,j.id)));return at0.get(j.id);};   // 这一趟里每件只读一次；真要写以前再读一遍新的
  let mode='same';   // 这个位置的旧记录：same 就是这个项目的；match 编号对不上号，可是有一件和抄件说的是同一笔；old 以前的版本留下的，没有编号
  if(have&&!mine)mode='old';
  else if(mine&&its!==mine){   // 编号没有、或者是别的：除非记着的和抄件有一件是同一笔，不然就是换了一个项目，旧记录挪到一边，当头一次见到来认
    if(!(its&&(log.numbers.has(its)||(await store.homes()).some(h=>h.no===its)))&&jobs.some(j=>same(here(j),j.copy)))mode='match';
    else try{store.setAside(folder);have=false;mine='';pending=new Set();}catch{return {asked:jobs.filter(j=>j.copy||j.broken).map(shown),shaky:true};}}   // 挪不开：一件都不敢认
  // 这个位置头一次见到这个项目：是搬来的，还是复制出来的。from 是它原来的位置
  const born=!have&&!pending.size&&!store.number(folder);let from=[],alive=false;
  // 编号在这台电脑上有过流水，可是没有一件和这里对得上：编号是别的项目的，不拿它来认
  if(born&&its&&log.numbers.has(its)&&jobs.length){let own=false;for(const j of jobs){const l=(log.jobs.get(j.id)||[]).filter(e=>e.number===its);if(l.length&&(j.copy&&l.some(e=>same(e,j.copy))||await now(folder,j).then(n=>l.some(e=>e.spec_sha256===n.spec||e.output_sha256===n.film)))){own=true;break;}}if(!own)its='';}
  if(born&&(its||jobs.length)){const homes=await store.homes();
    if(its)from=homes.filter(h=>h.no===its);
    for(const j of jobs){if(from.length)break;const n=j.copy?null:await now(folder,j);if(n&&!(n.spec&&n.film))continue;
      from=(await readAll(homes.filter(h=>h.ids.includes(j.id)),j.id)).filter(x=>j.copy?same(x.d,j.copy):x.d.spec_sha256===n.spec&&x.d.output_sha256===n.film).map(x=>x.h);}
    const at=store.realOf(folder);for(const h of from.slice(0,20))if(h.path&&h.path!==at&&await living(h.path,its,folder,jobs)){alive=true;break;}}
  const ofMine=(id,test)=>!!its&&(log.jobs.get(id)||[]).some(e=>e.number===its&&test(e));
  const back=!born&&!!its&&store.seat(its)!==store.keyOf(folder);   // 这个编号上次不在这里：搬回来的
  const asked=[],takes=[],held=[];let any=have||pending.size>0;
  for(const j of jobs){const l=here(j),c=j.copy;let take=null,unsure=pending.has(j.id);
    // 抄件没了、坏了、写着退回可是查不到这一笔：看流水和旧记录里最后定的是什么
    const lost=async()=>{const e=await trace(folder,j,log,its,alive);return e?e.state==='用':null;};
    if(!unsure){
      if(l&&c&&!same(l,c)){const real=await proven(log,from,j.id,c);
        if(real){const okL=await fits(folder,j,l),okC=await fits(folder,j,c);
          if(mode!=='same'){if(l.state===c.state)take=okC&&!okL?c:null;else if(time(c)!==time(l))unsure=true;}   // 编号对不上、或者没有编号，分不清是搬回来还是占了别人的名字
          else{const [a,b,okA,okB]=time(c)>time(l)?[c,l,okC,okL]:[l,c,okL,okC];if(!okA&&okB)unsure=true;else if(a===c)take=c;}}   // 新的那一笔对不上现在的成片、旧的反而对得上：多半是拿旧备份盖回来的
        else if(l.state==='退回'&&c.state==='用'&&(mode!=='same'?time(c)!==time(l):time(c)>time(l))&&await fits(folder,j,c))unsure=true;}   // 同步过来的：另一台电脑上又选了用。时刻一样、只有「用」「退回」两个字不同的，是抄件被改过，照用户文件夹里的
      else if(l&&!c)unsure=ofMine(j.id,e=>time(e)>time(l)&&!same(e,l));   // 搬回来的，抄件没了：在别的位置又定过别的
      else if(!l){
        if(c){const real=await proven(log,from,j.id,c);
          // 头一次见到：查得到的就照它，除非这个编号后来又定过别的（抄件被改回了更早的一笔）；复制出来的不看，那是原来那份后来定的
          if(real&&born&&c.no&&!its)unsure=true;   // 有软件给的号，项目却没有编号：不是整个复制来的，是单拷了这一件，或者编号丢了
          else if(real&&born){if(alive||!ofMine(j.id,e=>time(e)>time(c)&&!same(e,c)))take=c;else unsure=true;}
          else if(real&&ofMine(j.id,e=>same(e,c)))take=c;
          // 早就在这个位置的项目里后来冒出来的「用」（网盘晚到的、另一台电脑同步来的、从别的项目拷来的），由后面那张底网问
          // 写着退回、又查不到这一笔的：别处查得到最后是「用」才问。用户真退回过的换了电脑，不问
          else unsure=c.state==='用'?born:await lost()===true;}
        else if(j.broken)unsure=true;
        else if(born)unsure=await lost()===true;}
    }
    if(take)takes.push([j,l,take]);if(unsure)asked.push(j);if(l||c||unsure)any=true;
    if((take||l)&&!unsure)held.push([j.id,take||l]);}
  // 最后一张底网：凡是查得到点过「用」、这次却没用上，这里也没有更晚的「退回」的，一律问，不许悄悄放过去。
  // 凭据有三样：流水里这个编号的最后一笔，抄件写着「用」的（成片没下完、又重做过的，对不上也算），编号下面列着的。复制出来的只看复制以前的。用户自己退回过的不问
  const nums=new Set([its,mine].filter(Boolean)),h0=alive&&inside.stat(folder,line().HOME+'/'+NUMBER),cut=h0?h0.st.birthtimeMs:Infinity,names=listed(folder);
  const last=id=>{const e=(log.jobs.get(id)||[]).filter(x=>nums.has(x.number)&&time(x)<=cut).sort((a,b)=>time(b)-time(a))[0];return e?line().cleanDecision(entry(id,e)):null;};
  for(const j of jobs){if(asked.includes(j))continue;const k=takes.findIndex(([x])=>x===j),ref=k>=0?takes[k][2]:here(j);if(ref&&ref.state==='用')continue;const e=last(j.id),c=j.copy,later=t=>!!ref&&time(ref)>=t;
    if(e&&e.state==='用'&&!later(time(e))||c&&c.state==='用'&&!later(time(c))||j.id in names&&!(c&&later(time(c)))){const cur=have?line().cleanDecision(store.read(folder,j.id)):null;if(cur&&cur.state==='用'&&!same(cur,ref))continue;   // 认的这一会儿用户自己刚点了「用」，不再问他
      asked.push(j);any=true;if(k>=0)takes.splice(k,1);const h=held.findIndex(([id])=>id===j.id);if(h>=0)held.splice(h,1);}}
  // 整件都找不到了、或者活.json 坏了的，最后定的是「用」：把这一笔认过来，出片前那一道才说得出少了哪一件
  const lost=[],gone=async id=>{if(!line().ID.test(id)||jobs.some(j=>j.id===id)||lost.some(([x])=>x===id))return;const l=have?line().cleanDecision(store.read(folder,id)):null,all=[last(id),...born?(await readAll(from.filter(h=>h.ids.includes(id)),id)).map(x=>x.d):[]].filter(Boolean).sort((a,b)=>time(b)-time(a)),e=all[0];if(e&&e.state==='用'&&(!l||time(l)<time(e))){lost.push([id,e]);any=true;}};
  for(const id of new Set([...log.jobs.keys(),...from.flatMap(h=>h.ids)]))await gone(id);
  // 列着的、这会儿在项目里找不到的（网盘还没下完）：也进单子
  const away=Object.keys(names).filter(id=>!jobs.some(j=>j.id===id)&&!lost.some(([x])=>x===id)&&!(have&&line().cleanDecision(store.read(folder,id))));if(away.length)any=true;
  if(!any)return {asked:[],none:true};   // 没定过：不建编号，一个文件都不多写
  // 先后有讲究，写到一半断了也不能悄悄放行：没确认的单子最先写，点过「用」的先都算上，认好一件划掉一件；编号最后写。单子写不进去就什么都不写，下次还当头一次
  const wait=new Set([...asked.map(j=>j.id),...takes.filter(([,,e])=>e.state==='用').map(([j])=>j.id)]),list=()=>[...new Set([...wait,...[...pending,...away].filter(id=>!jobs.some(j=>j.id===id))])],want=()=>jobs.filter(j=>wait.has(j.id)).map(j=>({...shown(j),...(here(j)||last(j.id)?{seen:true}:{})}));   // seen：这台电脑上查得到他选过，只是对不上，话要另说
  const srcs={...Object.fromEntries(Object.entries(names).map(([id,x])=>[id,x.sha||''])),...Object.fromEntries(jobs.map(j=>[j.id,sourceOf(j)]))};
  try{store.setPending(folder,list(),srcs);}catch{return {asked:want(),shaky:true};}
  const old=born?from:back?(await store.homes()).filter(h=>h.no===its):[];let shaky=false;const tried=fn=>{try{fn();}catch{shaky=true;}};
  for(const [j,was,take] of takes)try{const cur=line().cleanDecision(store.read(folder,j.id,true));if(was?same(was,cur):!cur)store.write(folder,j.id,entry(j.id,take));wait.delete(j.id);}catch{wait.add(j.id);shaky=true;}   // 认的这一会儿用户自己又定过了，就照他刚定的
  for(const [id,e] of lost)tried(()=>{const cur=store.read(folder,id,true);if(!cur||time(cur)<time(e))store.write(folder,id,entry(id,e));});
  tried(()=>store.setPending(folder,list(),srcs));
  // 以前那几个位置上记着的别的（原片在哪、选过这段用原片、写过原因）也合过来；搬回来的也合
  tried(()=>{store.carry(folder,old);if(born&&!from.length)store.blankRaw(folder);});
  // 更新以前定的，原来那个位置上别的几件都记着管哪几秒、单单没有它：本来就不换原片（单独一层的人物、改了时长的），不用停
  const noted=born&&from.some(h=>{try{return Object.values(parse(fs.readFileSync(path.join(h.dir,'原片在哪.json'),'utf8'))||{}).some(x=>x&&x.sha);}catch{return false;}}),must=lost.filter(([,e])=>e.no||!noted).map(([id])=>id);if(must.length)require('./cut/post.cjs').noteLayers(folder,must,{must:true});
  // 以前的版本定的没记过流水：补一笔，以后复制出去的那份才查得到。复制出来的另发一个编号，别的照旧
  const no=born&&alive?store.fresh():its||mine||store.fresh();
  tried(()=>store.addLog(...held.filter(([id,e])=>!wait.has(id)&&!(log.jobs.get(id)||[]).some(x=>same(x,e))).map(([id,e])=>({...e,job:id,number:no}))));
  tried(()=>{if(numberOf(folder)!==no)setNumber(folder,no);if(store.number(folder)!==no)store.setNumber(folder,no);if(store.seat(no)!==store.keyOf(folder))store.setSeat(no,store.keyOf(folder));});mark(folder,new Map(jobs.filter(j=>j.words!=null).map(j=>[j.dir,j.words])));
  return {asked:want(),shaky};
}
// 这一件处理的是哪份原片；单独一层的人物不换原片，给空的
const sourceOf=j=>/透明人物层$/.test(String(j.raw.note||''))?'':String(j.copy?j.copy.source_sha256:j.raw.source&&j.raw.source.sha256||'');
const shown=j=>({id:j.id,dir:j.dir,source:sourceOf(j),name:String(j.raw.name||'').slice(0,40)||j.id.slice(4)||j.id,file:String(j.raw.source&&j.raw.source.file||'').split('/').pop()});
const entry=(id,e)=>({kind:'creator.post.decision',version:1,job:id,...e});
// 这一笔说的活.json 和成片，和项目里现在的一样不一样。每一件只算一次
function now(folder,j){return j.now||(j.now=(async()=>({spec:await line().sha(folder,base(j.dir)+line().SPEC),film:await line().sha(folder,await line().film(folder,j.dir,j.copy))}))());}
async function fits(folder,j,e){const n=await now(folder,j);return !!n.spec&&!!n.film&&e.spec_sha256===n.spec&&e.output_sha256===n.film;}
// 别的位置的记录：读过的按文件记住，没变就不再读
const kept=new Map();
async function record(f){const st=await fs.promises.stat(f),sig=st.size+':'+st.mtimeMs,had=kept.get(f);if(had&&had.sig===sig)return had.d;
  const d=line().cleanDecision(parse(await fs.promises.readFile(f,'utf8')));if(kept.size>5000)kept.clear();kept.set(f,{sig,d});return d;}
const readAll=async(homes,id)=>{const out=[];for(let i=0;i<homes.length;i+=32)out.push(...await Promise.all(homes.slice(i,i+32).map(h=>record(path.join(h.dir,id+'.json')).then(d=>({h,d}),()=>null))));return out.filter(x=>x&&x.d);};
async function others(folder,id){return readAll((await store.homes()).filter(h=>h.ids.includes(id)),id);}
// 抄件说的这一笔，用户真定过没有：流水里查，再看它原来的位置，都没有才去翻别的位置（以前的版本没有流水）
async function proven(log,from,id,c){if((log.jobs.get(id)||[]).some(e=>same(e,c)))return true;const hit=list=>list.some(x=>same(x.d,c));
  return hit(await readAll(from.filter(h=>h.ids.includes(id)),id))||!c.no&&hit(await others(null,id));}
// 原来那个文件夹还在不在、是不是还是这个项目。连不上的网络盘会卡二十多秒：不占主线程，等半秒没有回音就按副本处理
const soon=p=>new Promise(ok=>{const t=setTimeout(()=>ok(null),500);p.then(v=>{clearTimeout(t);ok(v);},()=>{clearTimeout(t);ok(null);});});
// 有编号的比编号；没有编号的，那边得有一件的活.json 和这里一字不差才算：原来的名字上可能又新建了别的项目
async function living(place,its,folder,jobs){const st=await soon(fs.promises.stat(place).catch(async e=>{
    if(e.code!=='ENOENT')return null;
    // 拔掉盘也可能报不存在。能列出上一级而且确实没有这个名字，才认作搬走。
    const names=await fs.promises.readdir(path.dirname(place));
    return names.some(n=>n.toLowerCase()===path.basename(place).toLowerCase())?null:false;
  }));
  if(st===null)return true;
  if(!st||!st.isDirectory())return false;
  const t=await soon(fs.promises.readFile(path.join(place,line().HOME,NUMBER),'utf8').catch(e=>e.code==='ENOENT'?'':null));
  if(t===null)return true;
  const no=t?t.trim().split(/\r?\n/)[0].trim():'';if(its||isNo(no))return !!its&&no===its;
  for(const j of jobs.slice(0,20)){const mine=small(folder,base(j.dir)+line().SPEC);if(mine&&await soon(fs.promises.readFile(path.join(place,line().HOME,j.dir,line().SPEC),'utf8'))===mine)return true;}return false;}
// 头一次在这个位置见到，抄件又没了：以前定过没有。搬来的看这个编号的流水，或者指纹对得上的旧记录；复制出来的只看复制以前定的，复制以后原来那份再定的不算这一份的
async function trace(folder,j,log,its,alive){let list=its?(log.jobs.get(j.id)||[]).filter(e=>e.number===its):[];
  if(!list.length&&its&&log.numbers.has(its))return null;   // 这个编号在这台电脑上记过流水：这一件没有，就是没定过，不拿内容一样的别的项目来认
  if(!list.length)for(const x of await others(folder,j.id))if(await fits(folder,j,x.d))list.push(x.d);
  if(!list.length)for(const e of log.jobs.get(j.id)||[])if(await fits(folder,j,e))list.push(e);
  if(alive){const h=inside.stat(folder,base(j.dir)+line().SPEC),at=h?h.st.birthtimeMs:0;list=list.filter(e=>time(e)<=at);}
  return list.sort((a,b)=>time(b)-time(a))[0]||null;}

// 原片还在原处的话，得还是做的时候那一份；挪走了的不在这里管，出片时按内容去找
async function original(folder,j){const s=j.raw.source||{};const h=inside.stat(folder,String(s.file||''));return !h||await line().sha(folder,String(s.file))===s.sha256;}
// 用户在窗口里点了「都照用」：以前真选过的那一笔和现在的活.json、成片对得上才记，对不上的回给页面说。told 是话里说了照旧用原片的那几段 [[编号, 素材从, 到]]
async function confirm(folder,told=[]){const done=[],left=[];const log=store.log();
  for(const x of await settle(folder)){const j=jobsOf(folder,inside.list(folder,line().HOME).filter(d=>d.dir).map(d=>d.name)).find(y=>y.id===x.id);if(!j)continue;
    const all=[j.copy,...(log.jobs.get(x.id)||[]).slice().reverse(),...(await others(folder,x.id)).map(y=>y.d)].filter(e=>e&&e.state==='用');let e=null;for(const y of all)if(await fits(folder,j,y)&&await original(folder,j)){e=y;break;}
    // 这个项目自己的一笔都查不到（抄件丢了，只有编号下面列着）、可是要求、成片、原片都在，原片也对得上：用户看着话点的，就当他这次点了「用」
    const its=numberOf(folder),was=listed(folder)[x.id],here=line().cleanDecision(store.read(folder,x.id)),own=j.copy||here||its&&(log.jobs.get(x.id)||[]).some(y=>y.number===its);
    if(!e&&!own&&j.raw.source&&(!was||!was.sha||was.below.length||was.sha===j.raw.source.sha256)&&await original(folder,j)){const n=await now(folder,j);if(n.spec&&n.film&&inside.stat(folder,String(j.raw.source.file||'')))e={state:'用',output_sha256:n.film,spec_sha256:n.spec,source_sha256:j.raw.source.sha256,at:line().localIso(new Date()),checked:false,no:store.stampNo()};}
    if(!e){left.push(x);continue;}
    line().keep(folder,x.id,entry(x.id,e),!same(e,j.copy));done.push(x);}
  // 说过照旧用原片的那几段一起记下，不用再问一次。没说过的（别的集里的）不记，到那一集再停下来说
  const P=require('./cut/post.cjs'),ok=told.filter(x=>Array.isArray(x)&&done.some(y=>y.id===x[0])&&Number.isFinite(x[1])&&Number.isFinite(x[2]));if(ok.length)P.rawOk(folder,ok);if(done.length)P.noteLayers(folder,done.map(x=>x.id),{must:true});
  mark(folder);recent.delete(folder);return {done,left};}
// 单子里还没确认、这会儿在项目里又找不到的几件：[{id, source 原片的指纹}]
function absent(folder,there){const from=store.pendingFrom(folder);return store.pending(folder).filter(id=>!there.has(id)).map(id=>({id,source:typeof from[id]==='string'?from[id]:''}));}
// 最外面的「后期」被改了名（里面有软件写的抄件）：给出片前那一道用，把里面选过「用」的列出来。现在的「后期」里也有这一件、也定过的，照现在的，不列
const OURS=new Set(['素材','时间线','导出','交付','字体','配音','音乐']);   // 软件自己的文件夹，不会是「后期」改的名，不用翻
function strays(folder,away=[]){const out=[];let tops=[];try{tops=fs.readdirSync(folder,{withFileTypes:true}).filter(d=>d.isDirectory()&&!d.name.startsWith('.')&&d.name!==line().HOME&&!OURS.has(d.name)).map(d=>d.name).slice(0,200);}catch{}
  for(const top of tops){
    for(const d of inside.list(folder,top))if(d.dir){
      const raw=parse(small(folder,top+'/'+d.name+'/'+line().MINE)||''),c=line().cleanDecision(raw);
      const id=line().ID.test(raw?.job)?raw.job:d.name;if(!line().ID.test(id))continue;
      // 没有决定的副本只供核对同号成片，不当作点过「用」。
      if(c?.state==='用'||!c&&inside.find(folder,top+'/'+d.name+'/成片.mp4'))away.push({top,dir:d.name,id});
      if(c?.state==='用'&&small(folder,base(id)+line().MINE)==null)out.push(id);}}
  return out;}
module.exports={listed,strays,absent,settle,confirm,ensure,mark,numberOf,_reset:()=>{recent.clear();kept.clear();store._reset();}};
