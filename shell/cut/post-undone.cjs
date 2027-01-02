// 项目里要求过的每一件遮挡（打码、去水印、消除），最后那一次怎么样了，和它是不是在一份画面里。只看留在项目里的东西，不另外做标记。
// 规矩只有一条：这几秒有人要求过遮挡，就要说。只有两种情况不说：
// 1. 这一份画面里确实带着那处码：一层层数下去，每一层都对得上当时用的那一份（post-footage.cjs）。别处做成了、项目里另有一份做成了，都不算。
// 2. 用户看着最后那一次要求的结果，自己点了「不用遮了」或「退回」。点过以后又跑过一次的，哪怕 做.py 一个字没改，也不算（tagOf）。
// 说不清的一律说：来历查不到、活.json 坏了、文件夹没了、草稿区没跟着拷走。
// 导出、导工程、导出框经 post-loose.cjs 用它；plugins/cut/unmade.py 是同一条规矩，给只送文件的那些命令用，tests/test_mask_told.py 拿同一批场景两边对着核。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const inside=require('../inside.cjs');const post=require('./post.cjs');const F=require('./post-footage.cjs');
const WANT={'打码':'要打码','去水印':'要去水印','消除':'要擦掉东西','去掉':'要去掉东西'},HIDES={'打码':'打过码','去水印':'去过水印','消除':'擦掉过东西','去掉':'去掉过东西'};
const NONE='不用遮了',OLD='就用上一次的';   // 后期页上的按钮（post-ui.js）
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),keyOf=rel=>post.keyOf(post.clean(rel)||'');
// 这一件是不是遮挡：打码、去水印、消除，和自己写脚本声明了「去掉」的。是就回叫什么（和插件 plugins/post/tile_cover.py 的 hides 同一个意思）
function hides(raw){const word=String(raw.note||'').split(' ')[0];return word!=='去掉'&&HIDES[word]?word:obj(raw.intent)&&raw.intent.what==='去掉'?'去掉':'';}
const digest=f=>{try{return crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');}catch{return '';}};
const draft=(folder,...more)=>path.join(folder,'.creator','scratch','后期',...more),note=(folder,dir,name)=>{try{return JSON.parse(fs.readFileSync(draft(folder,dir,name),'utf8').replace(/^﻿/,''));}catch{return null;}};
const key=(id,tag)=>'没做成|'+id+'|'+tag;
const scriptAt=(folder,dir)=>[path.join(folder,'后期',dir,'做.py'),draft(folder,dir,'做.py')].find(f=>{try{return fs.statSync(f).isFile();}catch{return false;}});
// 最近一次开跑的记录（工具包 job.py 的 _begin 记的）：{n 第几次, at 什么时候, pid, end 成、断，空的是没有下文}。没记过的（以前的版本）回 null
const runOf=(folder,dir)=>{const x=note(folder,dir,'开跑.json');return obj(x)&&Number.isInteger(x.n)&&x.n>0?x:null;};
// 正在跑：没有下文，那个进程还在，记录这一分多钟里动过（跑着的时候每 20 秒碰一下）
const going=(folder,dir)=>{const x=runOf(folder,dir);if(!x||x.end)return false;try{process.kill(x.pid,0);}catch(e){if(e.code!=='EPERM')return false;}try{return Date.now()-fs.statSync(draft(folder,dir,'开跑.json')).mtimeMs<90000;}catch{return false;}};
// 这一刻的要求是哪一版：遮哪份素材的哪几秒、框在哪（活.json），怎么做（做.py），第几次跑（没有下文的多一个问号，后来有了下文就是另一版）。
// 哪一样变了都是新的一版：用户点的「不用遮了」「退回」，后来那件写明的重做（over），只对那一版算数。插件 masked.py 的 _tag 是同一套
const tagOf=(folder,s)=>{const f=scriptAt(folder,s.dir),run=runOf(folder,s.dir);let code=f?digest(f):'';
  if(run&&run.stamp)code=crypto.createHash('sha256').update(code+'|'+run.stamp).digest('hex');   // 计数丢了再从头数，也不会认成同一次
  return s.j.specSha.slice(0,16)+'|'+code.slice(0,16)+(run?'|'+run.n+(run.end?'':'?'):'');};

// 最后那一次要求做成了没有：成片就是照现在的 活.json、做.py，最后那一次跑出来的，是 true；不是，false；记录不在了、对不上，说不清，null。unmade.py 的 _made 是同一套
function madeOf(folder,s,film,d,covers){const f=scriptAt(folder,s.dir),run=runOf(folder,s.dir);if(!film)return d&&d.state==='用'&&covers?null:false;   // 点过「用」、成片又不见了
  const rec=note(folder,s.dir,'脚本.json');if(obj(rec)&&rec.film===film.sha)return run&&run.end!=='成'?false:!f?null:rec.script===digest(f)&&(rec.spec==null||rec.spec===s.j.specSha);
  const at=film.st.mtimeMs;if(run)return run.end==='成'||at>Number(run.at)*1000+2000?null:false;   // 跑过、没做成；做成了、放着的又不是做出来的那一份
  if(!f)return null;if(d&&at>Date.parse(d.at)+2000)return true;   // 以前的版本没记是照哪一份做的，只好比时间；成片比用户点头还晚的，是同步、解压弄乱了时间
  return fs.statSync(f).mtimeMs<=at+1000;}
// 用户的决定说的是不是最后那一次要求。以前的版本没记点的时候是哪一次：活.json 没变、做.py 在那以后没动过、也没再跑过，就算
function coversOf(folder,s,d,tag){if(d.asked)return d.asked===tag;const f=scriptAt(folder,s.dir),run=runOf(folder,s.dir),at=Date.parse(d.at)+2000;
  return d.spec_sha256.toLowerCase()===s.j.specSha&&(!f||fs.statSync(f).mtimeMs<=at)&&(!run||Number(run.at)*1000<=at);}
// 编码成功后才查露脸和跟丢。成片和活都得对得上，只取遮挡检查这一项（unmade.py 的 _coverage）。
function coverage(folder,s,sha){
  const saved=note(folder,s.dir,'遮挡检查.json'),same=(out,spec)=>out===sha&&spec===s.j.specSha;
  const label=s.raw.ask?.face?'人脸遮挡':'遮挡';
  const line=x=>x.trim()?'软件当时检查整版'+label+'的结果是「'+x.trim().replace(/\s+/g,' ').slice(0,500)+'」。':'';
  if(Array.isArray(saved?.version)&&saved.version.length===2&&same(...saved.version)&&typeof saved.problem==='string')return line(saved.problem);
  if(s.raw.needs_coverage)for(const root of [folder,path.join(folder,'.creator','scratch')]){
    try{const raw=inside.readCapped(root,'后期/'+s.dir+'/检查.json',1<<20);
      if(!raw)continue;
      const report=JSON.parse(raw.text.replace(/^\uFEFF/,''));if(!same(report.output_sha256,report.spec_sha256))continue;
      const item=report.items.find(x=>x?.name==='遮挡检查'&&x.passed===false&&typeof x.detail==='string');if(item)return line(item.detail);
    }catch{}
  }
  return '';
}
// 用户还没点过头的这一份，软件有没有查过（post-recheck.cjs，unmade.py 的 _unchecked）
const UNCHECKED='现在这一版还没检查完，说不准有没有遮住。';
async function jobOf(folder,b,s,decs,gone){const id=s.raw.id||s.dir,rel='后期/'+s.dir+'/成片.mp4',h=b.file(rel),film=h?{st:h.st,sha:await b.sum(rel)}:null,tag=tagOf(folder,s),k=key(id,tag);if(film&&!film.sha)throw Error('读不了');
  const d=decs[id]&&(!film||decs[id].output_sha256.toLowerCase()===film.sha)?decs[id]:null,state=d?d.state:'',covers=!!d&&coversOf(folder,s,d,tag);   // 后来又重做过的，那次点的不是现在这一份
  let made=madeOf(folder,s,film,d,covers);if(made===null&&film&&state==='用'&&covers&&d.asked)made=true;   // 记录不在了，可用户是看着现在这一份点的「用」
  const unmade=made===false,dropped=unmade&&gone.has(k),stale=unmade&&!!film&&state!=='退回',back=state==='退回'&&covers,born=Date.parse(s.raw.created);
  // 「就用上一次的」：不再要新的，可上一次的还是要带着
  const result=film&&!state?require('./post-recheck.cjs').checked(folder,s.dir,film.sha):'';
  const look=film&&(!unmade||dropped&&stale)&&!(state==='用'&&covers),shown=look?coverage(folder,s,film.sha):'',pending=look&&!shown&&result==='unchecked',problem=shown||(result==='poor'?'现在这一版没通过检查。':pending?UNCHECKED:'');
  // 用户未确认时，成片缺失或检查尚未通过都要停下。
  const closed=dropped&&!stale||back,doubt=closed||state==='用'?'':!film?'absent':result==='unchecked'?'unsure':result,ran=runOf(folder,s.dir);
  return {s,id,doubt,asked:Math.max(born||0,Number(ran&&ran.at)*1000||0),name:String(s.raw.name||'')||id.slice(4)||id,kind:hides(s.raw),tag,key:k,made:dropped&&stale?true:made,problem,pending,unmade,dropped,stale,used:state==='用',closed,born:Number.isFinite(born)?born:0,long:s.j.frames*s.j.fd,step:s.j.fd};}

// ---- 哪一件遮的就是另一件要遮的那一处 ----
const textOf=(folder,s)=>{const f=scriptAt(folder,s.dir);try{return f?fs.readFileSync(f,'utf8').replace(/\r\n/g,'\n'):'';}catch{return '';}};
// 以前的版本给人脸打码，还没认完脸就停了的：只写了整幅画面，说不出是谁
const vague=s=>!s.raw.ask&&s.j.boxes.length===1&&s.j.boxes[0][0]===0&&s.j.boxes[0][1]===0&&s.j.boxes[0][2]>=Number(s.raw.source.width)&&s.j.boxes[0][3]>=Number(s.raw.source.height);
// 每个框一串，每帧一格。位置缺了一截，不能据此认定整段都遮住了。
const rect=r=>Array.isArray(r)&&r.length===4&&r.every(v=>Number.isFinite(v)&&v>=0)&&r[2]>0&&r[3]>0;
function placesOf(folder,m){if(m.places===undefined)m.places=(()=>{const s=m.s,text=textOf(folder,s),hit=/^RECTS = json\.loads\('([^']*)'\)/m.exec(text);
    if(hit||/^RECTS\s*=/m.test(text)){try{const got=JSON.parse(hit[1]);return Array.isArray(got)&&got.length&&got.every(one=>Array.isArray(one)&&one.length===s.j.frames&&one.every(r=>r===null||rect(r)))?got:null;}catch{return null;}}
    const boxes=text&&s.raw.intent.where==='box'&&!s.raw.ask&&!vague(s)?s.raw.intent.boxes:null;
    return Array.isArray(boxes)&&boxes.length&&boxes.every(rect)?boxes.map(b=>Array(s.j.frames).fill(b)):null;})();return m.places;}
// z 就是接着 m 现在这份成片做的：画面里本来就带着 m，位置不用再比，回 m 的那几秒。哪一件最后那次没做成、检查没过，或者 m 后来又换过成片的，都不算。unmade.py 的 _on_top 是同一套。
async function onTop(b,z,m){const j=z.s.j,from=z.s.raw.source,start=Number(from.start),at=j.first-(Number.isFinite(start)?start:0);
  if([z,m].some(x=>x.made!==true||x.problem)||j.time!=='不变'||keyOf(j.src)!==keyOf('后期/'+m.s.dir+'/成片.mp4')||!await b.fits(j.src,{sha:j.srcSha,size:j.srcSize,quick:String(from.quick||'')}))return [];
  return [[{lo:0,hi:m.long,at:0,k:1},{lo:at,hi:at+z.long}]];}
// 只回核过的同一画面、同一位置的重叠段。合成片里用过同一份原片，不能说明位置也一样。unmade.py 的 _holds 是同一套。
async function holds(folder,b,z,m,own){const A=m.s.raw.ask||{},B=z.s.raw.ask||{},one=m.s.raw.source,two=z.s.raw.source;
  if(z.kind!==m.kind||['width','height'].some(k=>!one[k]||one[k]!==two[k]))return [];
  const top=await onTop(b,z,m);if(top.length)return top;
  const pairs=[],aligned=x=>x.aligned&&x.exact&&x.k&&!x.lost;
  for(const x of (await own(m)).filter(aligned))for(const y of (await own(z)).filter(aligned))
    if(Math.min(x.hi,y.hi)>Math.max(x.lo,y.lo)&&await b.same(x,y,true))pairs.push([x,y]);
  if(!pairs.length)return [];
  const now=placesOf(folder,z),old=placesOf(folder,m);
  if(!old){const everyone=B.face&&(B.who==='all'||!B.who&&!(B.boxes&&B.boxes.length));
    return A.face&&!(A.boxes&&A.boxes.length)&&everyone?pairs:[];}
  if(!now)return [];
  let seen=false;
  for(let k=0;k<m.s.j.frames;k++)for(const [x,y] of pairs){
    const v=x.lo+(k*m.step-x.at)/x.k;if(v<Math.max(x.lo,y.lo)-1e-6||v>=Math.min(x.hi,y.hi)-1e-6)continue;
    const i=Math.trunc((y.at+(v-y.lo)*y.k)/z.step+.5);if(i<0||i>=z.s.j.frames)return [];
    const boxes=now.map(line=>line[i]).filter(Boolean);
    for(const line of old){if(!line[k])continue;seen=true;const [left,top,w,h]=line[k];
      if(!boxes.some(([a,b,c,d])=>a<=left&&b<=top&&a+c>=left+w&&b+d>=top+h))return [];}}
  return seen?pairs:[];}

// ---- 还要说的是哪几件、哪几秒 ----
// 这个项目做没做过后期。没做过的，看一眼就回去
const worked=folder=>[path.join(folder,'后期'),draft(folder)].some(d=>{try{return fs.statSync(d).isDirectory();}catch{return false;}});
const specs=folder=>{const out=[];for(const d of inside.list(folder,'后期')){const got=d.dir&&post.readRaw(folder,'后期/'+d.name);if(got)out.push({dir:d.name,...got});}return out;};
// 记录读不出来的后期：遮没遮、遮的是哪几秒都不知道。文件夹被删了的，草稿区里还留着跑过的记录；那里写着它不是遮挡的（降噪、防抖这些）不算
function broken(folder,all){const out=[],have=new Set(all.map(s=>s.dir)),dirs=d=>{try{return fs.readdirSync(d,{withFileTypes:true}).filter(x=>x.isDirectory()).map(x=>x.name);}catch{return [];}},there=f=>{try{return fs.statSync(f).isFile();}catch{return false;}};
  const ran=new Set(dirs(draft(folder)).filter(no=>there(draft(folder,no,'开跑.json'))||there(draft(folder,no,'脚本.json'))));
  for(const no of [...new Set([...ran,...dirs(path.join(folder,'后期'))])].sort()){if(have.has(no)||!/^\d{3,}(_.+)?$/.test(no))continue;const run=runOf(folder,no);if(run&&'note' in run&&!hides({note:run.note,intent:{what:run.what}}))continue;
    if(ran.has(no)||there(path.join(folder,'后期',no,'成片.mp4'))||scriptAt(folder,no))out.push(no);}
  return out;}
const minus=(spans,[a,b],near)=>spans.flatMap(([x,y])=>[[x,Math.min(y,a)],[Math.max(x,b),y]].filter(([p,q])=>q-p>near)),sort=l=>l.sort((p,q)=>p-q);
// 项目里每一件要求过、用户没有了结的遮挡：{wants 一件一条, bad 记录读不出来的后期}。all 是项目里每一件后期（specs），b 是 post-footage.cjs 的 Book。每一条：
// {id, name, kind, key, made 最后那一次做成了没有（false 没做成、null 说不清）, unmade 没做成, stale 放着的是上一次的成片, used 用户点过「用」, was 它要重做的是哪几件, by 哪几件的画面里也带着这一处, off 后期页那个按钮叫什么,
// step 一帧多长, base 打在哪份素材上, spans 那份素材的哪几秒, all 从那份素材一直到原片每一层的 {base, spans}, blind 数不到原片}。码打在切好的片段上的，片段后来同名重切、另切一段、改放原片，照原片的那几秒认。
// 写明重做的也要核位置。只让后来那件接替确实盖住的那几秒。dropped：连用户点过「不用遮了」的也给（后期页用）。unmade.py 的 asks 是同一套
async function asks(folder,all,decs,b,dropped){const bad=broken(folder,all),gone=new Set(post.withdrawn(folder)),every=new Map(),wants=[];
  for(const s of all.filter(s=>!s.away).sort((x,y)=>x.dir<y.dir?-1:1))if(s.raw.auto!==true&&hides(s.raw))try{const m=await jobOf(folder,b,s,decs,gone);if(!every.has(m.id))every.set(m.id,m);}catch{bad.push(s.dir);}
  const lows=new Map(),own=m=>{if(!lows.has(m))lows.set(m,b.layers('后期/'+m.s.dir+'/成片.mp4',0,m.long));return lows.get(m);};
  // z 写明重做 no 的时候，no 的要求就是现在这一版：后来又要过一次的，z 说的不是那一次。以前的版本没记，比 活.json、做.py 和时间
  const sameAsk=(z,m)=>{const over=z.s.raw.over;if(obj(over)&&over[m.id])return over[m.id]===m.tag;const was=z.s.j.took[m.id]||{},f=scriptAt(folder,m.s.dir),run=runOf(folder,m.s.dir),then=fs.statSync(path.join(folder,'后期',z.s.dir,'活.json')).mtimeMs;
    return (was.spec==null||was.spec===m.s.j.specSha)&&(!f||fs.statSync(f).mtimeMs<=then)&&(!run||Number(run.at)*1000<=then);};
  // 它写明重做的，一件件往下。now：只算那以后没再要过的
  const down=(m,now)=>{const got=new Set(),add=x=>{for(const no of x.s.j.redo){const y=every.get(no);if(got.has(no)||no===x.id||now&&y&&!sameAsk(x,y))continue;got.add(no);if(y)add(y);}};add(m);return got;};
  for(const m of every.values()){if(m.closed&&!(dropped&&m.dropped))continue;
    try{const mine=await own(m),was=[...down(m,false)],by=new Set();let left=[[0,m.long]];   // left：还要说的几秒，照它自己做出来该是第几秒算
      for(const z of every.values()){if(z===m||was.includes(z.id))continue;const told=down(z,true).has(m.id),covered=z.made===true&&!z.problem;if(!told&&!covered)continue;
        const pairs=await holds(folder,b,z,m,own);if(pairs.length&&covered)by.add(z.id);
        if(!(told&&!(z.closed&&m.used)||!z.closed&&(z.born>m.born||z.born===m.born&&z.id>m.id)))continue;
        for(const [x,y] of pairs){
          const [p,q]=sort([Math.max(x.lo,y.lo),Math.min(x.hi,y.hi)].map(v=>x.at+(v-x.lo)*x.k));left=minus(left,[p,q],1e-6);}}
      const layers=mine.map(x=>{const known=x.exact&&x.k,[u,v]=known?sort([x.at,x.at+(x.hi-x.lo)*x.k]):[0,Infinity],cut=left.map(([p,q])=>[Math.max(p,u),Math.min(q,v)]).filter(([p,q])=>q>p);
        return {base:x,spans:!cut.length?[]:known?cut.map(t=>sort(t.map(v=>x.lo+(v-x.at)/x.k))):[[x.lo,x.hi]]};}).filter(x=>x.spans.length);
      if(layers.length)wants.push({id:m.id,doubt:m.doubt,asked:m.asked,name:m.name,kind:m.kind,key:m.key,made:m.made,problem:m.problem,unmade:m.unmade,dropped:m.dropped,stale:m.stale,used:m.used,was,by,off:m.stale||was.some(no=>(every.get(no)||{}).used)?OLD:NONE,step:m.step,dir:m.s.dir,
        base:mine[0],spans:layers[0].base===mine[0]?layers[0].spans:[],all:layers,blind:layers.some(x=>x.base.lost)});
    }catch{bad.push(m.s.dir);}}
  return {wants,bad};}
// 最后那一次没做成的那几件
const undone=async(folder,all,decs)=>(await asks(folder,all,decs,new F.Book(folder,all))).wants.filter(m=>m.made===false);
// 这一层的画面里带没带着 m：带着最后要的那一版，回 null；不是的回 [怎么样, 带着的是哪几件以前的]。have 是 Book 的 has 给的。unmade.py 的 _shows 是同一套
function shows(m,x,have){if(x.chain.some(no=>m.by.has(no)))return null;
  if(m.problem)return [have.has(m.id)?'coverage':'without',[]];
  if(have.has(m.id))return m.made?null:[m.made===false?'old':'unsure',[m.id]];
  if(x.stale.includes(m.id))return [m.made===false?'old':m.made?'older':'unsure',[m.id]];
  const old=m.was.filter(no=>have.has(no)||x.stale.includes(no));return [m.made===false?old.length?'old':'bare':old.length?'older':'left',old];}

// ---- 后期页 ----
// {编号: {key, kind, stale, off, dropped 用户点过了}}。没做成的一件都没有，就是空的。正在跑的不列：还没有结果
async function of(folder){if(!worked(folder))return {};const all=specs(folder);if(!all.some(s=>hides(s.raw)))return {};
  return Object.fromEntries((await asks(folder,all,post.decisions(folder),new F.Book(folder,all),true)).wants.filter(m=>m.unmade&&!going(folder,m.dir)).map(m=>[m.id,{key:m.key,kind:m.kind,stale:m.stale,off:m.off,...(m.dropped?{dropped:true}:{})}]));}
// 用户点「用」「退回」的这一刻，看着的是不是最后那一次要求的结果：是就回那一版（记在决定里），不是的回一个和哪一版都对不上的。
// seen 是页面上写着「没做成」的那一次（key），没写着就是空的。正在跑的、没做成而页面还没说的，他看着的都不是最后那一次
async function asked(folder,dir,seen){const all=specs(folder),s=all.find(x=>x.dir===dir);if(!s)return '';const tag=tagOf(folder,s),none=s.j.specSha.slice(0,16)+'||0';if(going(folder,dir))return none;
  const m=await jobOf(folder,new F.Book(folder,all),s,post.decisions(folder),new Set()).catch(()=>null);return !m||m.unmade&&seen!==m.key?none:tag;}

// ---- 一段一句 ----
const LOOK='发出去之前，请自己从头看一遍。',TELL='交片时把这句照实告诉用户，不要替软件说没有问题。';
// r.how：bare 没做成、完全没遮；old 没做成、用着上一次的（r.old 是哪几件）；unsure 带着的是不是最后那一版，查不出来；lost 这一截查不到是用什么做的；blind 认不出这一件要遮的是哪几秒；bad 那件后期的记录读不出来。
// 做好了、这一份里没带着的（left、older）在 post-loose.cjs 的 line。member：说给成员听
function line(r,member){const at=`第 ${r.from} 秒到 ${r.to} 秒的「${r.file}」`;
  if(r.how==='lost'){const jobs=r.jobs.slice(0,3).map(([x,m,k])=>`${x}「${m}」${WANT[k]}`).join('、')+(r.jobs.length>3?`等 ${r.jobs.length} 件`:''),none=r.jobs.every(x=>x[3]===false);
    return `${at}查不到是用哪几段素材做的，软件看不出里面有没有要遮的画面。这个项目里 ${jobs}${none?`，最近一次${r.jobs.length>1?'都':''}没有做成`:''}。${LOOK}`+(member?`${TELL}看过确实露着，就用遮好的画面把这一段重新做一遍再出。`:'');}
  if(r.how==='bad')return `这一集里有没有要遮的画面，软件看不全：后期里「${r.id}」的记录读不出来，不知道它要处理的是哪几秒。${LOOK}`+(member?TELL:'');
  const [no,n,kind]=r.jobs[0];
  if(r.problem)return at+(r.how==='coverage'?'用的是':'没有带上')+'这版遮挡（'+no+'「'+n+'」）。'+r.problem+LOOK+(member?TELL:'');
  if(r.how==='blind')return `这一集里有没有要遮的画面，软件看不出来：${no}「${n}」${WANT[kind]}，它是接着别的画面做的，那一份找不到了，认不出是哪几秒。${LOOK}`+(member?TELL:'');
  if(r.how==='unsure')return `${at}${WANT[kind]}（${no}「${n}」），里面带着的是不是最后要的那一版，软件查不出来。${LOOK}`+(member?TELL:'')+`看过没有问题，${member?'请用户':'就'}到后期页给它${r.used?'先点「改成退回原片」，再点「改成用这一版」':'点「用这一版」'}，以后不再提醒。`;
  const own=r.old.some(([x])=>x===no),head=r.old.length?`${at}${WANT[kind]}（${no}「${n}」），${own?'改过以后没有重新做成':'重做的这一次没有做成'}，这几秒用的是上一次的遮罩${own?'':`（${r.old.map(([x,m])=>`${x}「${m}」`).join('、')}）`}，后来要改的地方没有改到。`
    :`${at}${WANT[kind]}（${no}「${n}」），可是没有做成，这次导出的画面里完全没有遮，要遮的东西会露出来。`,off=r.off;
  return head+(member?`交片时照实告诉用户。${own?`要改到，就把 ${no} 的 做.py 重新运行成，再做一次 post check`:`${r.old.length?'要改到':'要遮着'}，就照原来的要求把它重新做成，命令里加上 --redo ${no}`}，换上以后再导出。用户${r.old.length?'觉得上一次的就行':'不要遮了'}，要他自己到后期页给它点「${off}」，你转述的不算。`
    :`${r.old.length?'要改到':'要遮着'}，就请 【称呼】 把它重新做一次；${r.old.length?'上一次的就行':'不用遮了'}，就到后期页给它点「${off}」，以后不再提醒。`);}
module.exports={of,asked,undone,asks,jobOf,holds,shows,line,key,going,tagOf,worked,broken,specs,hides,runOf,NONE,WANT,HIDES};
