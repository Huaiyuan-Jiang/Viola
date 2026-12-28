// 一份画面从头到尾用了哪份素材的哪几秒：照项目里记着的来历，一层层数到最底下。post-undone.cjs、post-loose.cjs 用它。plugins/cut/footage.py 是同一套，两边用同一批场景核（tests/test_mask_told.py）。
// 切片段、补帧看 .creator/来历，导出、存图看 .creator/成片来历。碰到图再按指纹查 .creator/来历/图 里 traced.keep 留下的每一笔。
// 规矩：每一层都要对得上当时用的那一份。对不上、记录坏了、绕了回来、多得数不完的，这一层记成 lost（说不清），不猜，也不悄悄跳过。
'use strict';
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const post=require('./post.cjs');
const MOST=20000,DEEP=64,FILES=5000;   // 一份画面最多数这么多层；真片子到不了
const IMAGE=/\.(png|jpe?g|webp|bmp|gif|tiff?)$/i;
const CLIP=/\.(mp4|mov|m4v|mkv|webm|avi|ts|mts|m2ts|flv|wmv|mpe?g)$/i,SEEN=/\.(mp4|mov|m4v|mkv|webm|avi|ts|mts|m2ts|flv|wmv|mpe?g|png|jpe?g|webp|bmp)$/i,FILM=/^后期\/[^/]+\/(成片\.mp4|人物层\.mov)$/i;
const obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),pos=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0,hex=x=>typeof x==='string'&&/^[0-9a-f]{64}$/.test(x);
const keyOf=rel=>{const k=post.clean(rel);return k&&post.keyOf(k);};
// 很大的素材没有整份的指纹，记的是大小加均匀取的五段各 1 MB：和插件 masked.py 的 _quick 是同一种算法
const quicks=new Map();
function quick(h){const k=[h.abs,h.st.size,h.st.mtimeMs].join('|');if(quicks.has(k))return quicks.get(k);let out='';const one=1<<20,size=h.st.size,sum=crypto.createHash('sha256').update(String(size));let fd=null;
  try{fd=fs.openSync(h.abs,'r');for(let i=0;i<5;i++){const at=Math.floor(Math.max(0,size-one)*i/4),b=Buffer.alloc(Math.min(one,size-at));let n=0;while(n<b.length){const got=fs.readSync(fd,b,n,b.length-n,at+n);if(!got)break;n+=got;}sum.update(b.subarray(0,n));}out=sum.digest('hex');}catch{}finally{if(fd!=null)try{fs.closeSync(fd);}catch{}}
  if(quicks.size>500)quicks.clear();quicks.set(k,out);return out;}
// 写得完整的才认，后记的在前
function whole(x,kind){return obj(x)&&x.kind===kind&&x.version===1&&pos(x.size)&&Array.isArray(x.pieces)&&x.pieces.length&&(x.how!=='并排'||x.pieces.length>=2)&&(kind==='creator.from'?hex(x.sha256):hex(x.quick)&&typeof x.file==='string')&&
  x.pieces.every(p=>obj(p)&&keyOf(p.file)&&p.long>0&&(!p.whole||p.whole===true&&pos(p.seconds)&&p.seconds>0)&&(!('quick' in p)||hex(p.quick))&&[p.size,p.from,p.at,p.long,p.speed].every(pos)&&(kind==='creator.film'||(p.sha256===''||hex(p.sha256))&&p.speed>0));}
function read(folder,part,kind,broken){let dir=folder,names=[];const out=[];
  try{for(const x of ['.creator',part]){dir=path.join(dir,x);if(!fs.lstatSync(dir).isDirectory())return out;}names=fs.readdirSync(dir).filter(n=>/^[0-9a-f]{16}\.json$/.test(n)).sort().slice(0,FILES);}catch{return out;}
  for(const n of names){const id=n.slice(0,16);
    try{const f=path.join(dir,n),st=fs.lstatSync(f);if(st.isFile()&&st.size<=8<<20){const x=JSON.parse(fs.readFileSync(f,'utf8'));
      if(whole(x,kind)&&(kind==='creator.from'?x.sha256:x.quick).slice(0,16)===id){out.push({...x,t:st.mtimeMs});continue;}}}catch{}
    if(broken)broken.add(id);}
  return out.sort((a,b)=>b.t-a.t);}
const made=(folder,bad)=>read(folder,'来历','creator.from',bad),shownBefore=(folder,bad)=>read(folder,'成片来历','creator.film',bad);
const LOST={key:'?',pieces:[],exact:false};   // 有记录却核不上的，不能当成没记过的原片

// 新记录写明背景文件、起点和时长。旧的只有一行说明，和 masked.backgrounds 一样读。
function backgrounds(s){
  const more=s.raw.backgrounds??[],rows=[...(s.raw.background?[s.raw.background]:[]),...(Array.isArray(more)?more:[null])];
  if(rows.length)return rows;
  const legacy=String(s.raw.note||'').match(/^(?:智能抠像 |抠像 幕布#\w+ )背景(.+\.\w+)$/i);
  return legacy?[{file:legacy[1],seconds:s.j.frames*s.j.fd}]:[];
}

// 一个项目的来历。一次问话用一本，里面记着这一次算过的，不重复算。all 是项目里每一件后期 [{dir, raw, j}]（post.readRaw 读出来的）
class Book{
  constructor(folder,all){this.folder=folder;this.films=new Map();this.ids=new Map();this.files=new Map();this.fit=new Map();this.like=new Map();this.told=new Map();this.notes=null;
    for(const s of all){if(s.away)continue;this.ids.set(s.raw.id||s.dir,s);for(const at of ['后期/'+s.dir,path.posix.dirname(s.j.out)])for(const n of ['成片.mp4','人物层.mov']){const k=keyOf(at+'/'+n);if(k&&!this.films.has(k))this.films.set(k,s);}}}
  load(){if(this.notes)return;this.badSha=new Set();this.badQuick=new Set();this.notes=made(this.folder,this.badSha);this.shown=shownBefore(this.folder,this.badQuick);
    this.bySha=new Map();this.sizes=new Set();this.byQuick=new Map();this.byName=new Map();this.long=new Set();
    for(const x of this.notes){if(!this.bySha.has(x.sha256))this.bySha.set(x.sha256,x);this.sizes.add(x.size);}
    for(const x of this.shown){if(!this.byQuick.has(x.quick))this.byQuick.set(x.quick,x);this.long.add(x.size);const k=keyOf(x.file);if(k&&!this.byName.has(k))this.byName.set(k,x);}
    this.jobs=[...new Set(this.ids.values())].map(s=>'后期/'+s.dir+'/成片.mp4').sort().map(rel=>[rel,this.file(rel)]).filter(([,h])=>h);}
  file(rel){const k=post.clean(rel);if(!k)return null;if(!this.files.has(k))this.files.set(k,post.fileAt(this.folder,k));return this.files.get(k);}
  async sum(rel){const h=this.file(rel);return h?await post.hash(this.folder,h)||'':'';}
  // 上面记着它用的是 rel 的哪一份，项目里现在放着的还是不是那一份。什么都没记过的（直接问的这一份），在就算
  fits(rel,k){const key=[rel,k.sha||'',k.size||0,k.quick||''].join('|');if(!this.fit.has(key))this.fit.set(key,(async()=>{if(k.sha)return await this.sum(rel)===k.sha;const h=this.file(rel);return !!h&&(!k.size||h.st.size===k.size)&&(!k.quick||quick(h)===k.quick);})());return this.fit.get(key);}
  // 同一张图可能取过多次，拼图里也可能有多帧。只读匹配的记录，普通照片不猜来历。
  async picture(rel,sha){
    if(!IMAGE.test(rel))return null;
    if(!this.pictures){
      this.pictures=new Map();this.traces=new Map();let dir=this.folder;
      try{
        for(const part of ['.creator','来历','图']){dir=path.join(dir,part);if(!fs.lstatSync(dir).isDirectory())return null;}
        for(const name of fs.readdirSync(dir).sort())if(/^[0-9a-f]{16}(-[0-9a-f]{12})?\.json$/.test(name)){
          const prefix=name.slice(0,16);
          if(!this.pictures.has(prefix))this.pictures.set(prefix,[]);
          this.pictures.get(prefix).push(path.join(dir,name));
        }
      }catch{return null;}
    }
    if(!this.pictures.size)return null;
    sha=sha||await this.sum(rel);
    if(this.traces.has(sha))return this.traces.get(sha);
    const pieces=[];
    try{
      for(const file of this.pictures.get(sha.slice(0,16))||[]){
        const st=fs.lstatSync(file);if(!st.isFile()||st.size>(8<<20))return LOST;
        const got=JSON.parse(fs.readFileSync(file,'utf8').replace(/^\uFEFF/,''));
        if(got.kind!=='creator.picture'||got.version!==1||!hex(got.sha256)||!Array.isArray(got.pieces))return LOST;
        if(got.sha256!==sha)continue;
        for(const p of got.pieces){
          if(!obj(p)||typeof p.file!=='string'||!p.file||/^[\\/]|[:\0]|(^|[\\/])\.\.([\\/]|$)/.test(p.file)||
            !pos(p.size)||!(p.sha256===''||hex(p.sha256))||('quick' in p&&p.quick!==''&&!hex(p.quick))||
            !(p.sha256||p.quick)||!(p.from===null||pos(p.from))||'till' in p&&!pos(p.till)||pieces.length>=MOST)return LOST;
          pieces.push(p);
        }
      }
    }catch{return LOST;}
    const got=pieces.length?{key:'p'+sha,pieces,exact:true}:null;
    this.traces.set(sha,got);return got;
  }
  // 照内容认这个文件是哪一笔：{key 哪一笔, pieces 它用了哪几截, exact 秒数准不准}。另存了一份的后期成片也认得。没记过的回 null
  known(rel){this.load();if(!this.told.has(rel))this.told.set(rel,(async()=>{const h=this.file(rel);if(!h)return null;const size=h.st.size;
      if(this.badSha.size&&this.badSha.has((await this.sum(rel)).slice(0,16))||this.badQuick.size&&this.badQuick.has(quick(h).slice(0,16)))return LOST;
      if(this.sizes.has(size)){const x=this.bySha.get(await this.sum(rel));if(x)return {key:'n'+x.sha256,pieces:x.pieces,exact:true};}
      const picture=await this.picture(rel);if(picture)return picture;
      const x=this.long.has(size)&&this.byQuick.get(quick(h));if(x)return {key:'f'+x.quick,pieces:x.pieces,exact:!x.rough};
      for(const [film,f] of this.jobs)if(f.st.size===size&&await this.sum(film)===await this.sum(rel))return {key:'j'+film,pieces:[{file:film,size,from:0,at:0,long:1e9,speed:1}],exact:true};
      return null;})());return this.told.get(rel);}
  // rel 的这一份是用什么做的。没记过的回 null
  async record(rel,k){this.load();const film=x=>({key:'f'+x.quick,pieces:x.pieces,exact:!x.rough}),note=x=>({key:'n'+x.sha256,pieces:x.pieces,exact:true});
    if(k.sha&&this.badSha.has(k.sha.slice(0,16))||k.quick&&this.badQuick.has(k.quick.slice(0,16)))return LOST;
    if(k.sha&&this.bySha.has(k.sha))return note(this.bySha.get(k.sha));
    if(k.sha){const picture=await this.picture(rel,k.sha);if(picture)return picture;}
    if(k.quick&&this.byQuick.has(k.quick)){
      const got=this.byQuick.get(k.quick);
      if(got.rough&&IMAGE.test(rel)&&await this.fits(rel,k)){const picture=await this.picture(rel,k.sha);if(picture)return picture;}
      return film(got);
    }
    const named=SEEN.test(rel)&&this.byName.get(keyOf(rel))||null;
    if(await this.fits(rel,k))return await this.known(rel)||(named?LOST:null);
    return named?LOST:null;}   // 光凭文件名和大小认不出内容
  // rel 的第 lo 到 hi 秒，放在要送出去的那一份里是第 at 秒起、每走一秒走 k 秒（倒着放的是负的）。一层层往下数，每一层一条。end：定格的，那一张画面从 at 一直放到第几秒。
  // 每一条：{rel, sha, size, quick 用的是哪一份, lo, hi 它的第几秒, at, k, end 对着送出去的第几秒, exact 秒数准不准, deep 第几层, chain 上面一路核得上的是哪几件后期,
  // stale 用着的是以前那一份的那几件, last 是不是最底下, lost 说不清是用什么做的, cut 在一份切出来的片段里, head、tail 这一头是不是那份片段自己的头尾, span 秒数不准的，最多落在送出去的哪几秒里}
  async layers(rel,lo=0,hi=Infinity,at=0,k=1,end=null){this.load();const all={out:[],count:0,seen:new Set()};await this.walk(all,rel,{lo,hi,at,k,end},{},{chain:[],stale:[],exact:true,deep:0,way:[],cut:[false,false,false],span:null});return all.out;}
  async walk(all,rel,{lo,hi,at,k,end},known,{chain,stale,exact,deep,way,cut,span}){const id=keyOf(rel)||String(rel),row={rel:post.clean(rel)||rel,sha:known.sha||'',size:known.size||0,quick:known.quick||'',lo,hi,at,k,end,exact,deep,chain,stale,last:true,lost:false,cut:cut[0],head:cut[1],tail:cut[2],span};
    row.aligned=deep===way.length+1&&way.every(key=>key[0]==='n');   // 成片来历里没有各层的位置，穿过成片就不能比坐标
    if(++all.count>MOST||deep>DEEP){if(all.count<=MOST+1||deep>DEEP)all.out.push({...row,lost:true});return;}
    if(!exact){const key=JSON.stringify([id,row.sha,row.size,row.quick,lo.toFixed(3),Math.min(hi,1e9).toFixed(3),chain,stale]);if(all.seen.has(key))return;all.seen.add(key);}   // 秒数说不准的，同样的几秒数一遍就够
    const s=this.films.get(id);if(s||FILM.test(rel)){const no=s&&(s.raw.id||s.dir);
      if(!s||chain.includes(no)||stale.includes(no)){all.out.push({...row,lost:true});return;}   // 那件后期的文件夹没了、记录坏了，或者绕了回来
      if(stale.length||!await this.fits(rel,known))stale=[...stale,no];else chain=[...chain,no];   // 现在的已经不是当时用的那一份：它和它底下的都说不准带没带着
      const start=Number(s.raw.source.start),first=s.j.first-(Number.isFinite(start)?start:0),long=s.j.frames*s.j.fd;
      if(s.j.time!=='不变'){span=spanOf(row);exact=false;lo=0;hi=long;}   // 变过速的，秒数对不上了：整段都算
      await this.walk(all,s.j.src,{lo:first+lo,hi:first+Math.min(hi,long),at,k,end},{sha:s.j.srcSha,size:s.j.srcSize,quick:String(s.raw.source.quick||'')},{chain,stale,exact,deep:deep+1,way,cut,span});
      // 背景可能循环或停在末帧。整段另核，不继承前景的遮挡。
      const marker='b'+no;
      for(const bg of backgrounds(s)){const begin=bg?.start??0;
        if(way.includes(marker)||!keyOf(bg?.file)||keyOf(bg.file)===id||!pos(begin)||!pos(bg.seconds)||!bg.seconds){all.out.push({...row,lost:true});continue;}
        const atRow=all.out.length;
        await this.walk(all,bg.file,{lo:begin,hi:begin+bg.seconds,at,k,end},{sha:bg.sha256,size:bg.size,quick:bg.quick},
          {chain:[],stale,exact:false,deep:deep+1,way:[...way,marker],cut,span:spanOf(row)});
        for(let i=atRow;i<all.out.length;i++)all.out[i].background='抠像背景 '+path.basename(typeof bg.source==='string'&&bg.source||bg.file);
      }
      return;}
    const got=await this.record(rel,known);
    if(!got){all.out.push({...row,lost:deep>0&&!!(row.size||row.sha)&&!row.rel.startsWith('素材/')&&!await this.fits(rel,known)});return;}   // 切出来的那份后来重切过、删掉了，当时那一份又没记过
    if(!got.pieces.length||way.includes(got.key)){all.out.push({...row,lost:true});return;}
    const clip=got.key[0]==='n';if(clip&&!row.sha)row.sha=got.key.slice(1);   // 切出来的片段，同名重切过、大小碰巧一样的也得分得开
    all.out.push({...row,last:false});exact=exact&&got.exact;way=[...way,got.key];if(!got.exact){span=spanOf(row);lo=0;hi=Infinity;}
    if(got.key[0]==='p'){
      // 图片的每一格在整张图显示期间都可见。视频里取到的那一帧按定格查，时刻未知就查整份来源。
      const shown=spanOf(row);
      for(const p of got.pieces){
        const lo=p.from??0,hi=p.from===null?Infinity:Math.max(lo,p.till??lo);
        // till 是点选的时刻，正好在遮挡开头也算碰到了。
        for(const start of hi>lo&&p.from!==null?[lo,hi]:[lo])
          await this.walk(all,p.file,{lo:start,hi,at:shown?shown[0]:at,k:0,end:shown?shown[1]:null},{sha:p.sha256,size:p.size,quick:p.quick||''},
            {chain,stale,exact:!!shown&&exact,deep:deep+1,way,cut,span:shown});
      }
      return;
    }
    if(got.pieces.some((p,i)=>i&&got.pieces[i-1].at+got.pieces[i-1].long>p.at+1e-6))way=[...way,'mix'];
    const full=got.pieces.reduce((v,p)=>Math.max(v,p.at+p.long),0);if(hi-lo<.01&&lo>=full-1e-6)lo=hi=Math.max(0,full-.001);   // 停在最末尾那一刻的，放的是最后那一张
    for(const p of got.pieces){const a=Math.max(lo,p.at);let b=Math.min(hi,p.at+p.long);if(b<=a&&(hi>lo||!(p.at-1e-6<=lo&&lo<p.at+p.long-1e-6)))continue;b=Math.max(a,b);   // 头尾相等的问的是停住的那一刻，落在这一截里就接着往下数
      const from=p.reverse?p.from+p.long*p.speed-(b-p.at)*p.speed:p.from+(a-p.at)*p.speed,on=exact?at+(a-lo)*k:at;   // 用到的那几秒素材从哪儿起；放在第 on 秒起
      const more={chain,stale,exact,deep:deep+1,way,cut:clip?[true,lo<=p.at+1e-4||cut[1],hi>=p.at+p.long-1e-4||cut[2]]:cut,span};
      if(p.whole)await this.walk(all,p.file,{lo:p.from,hi:p.from+p.seconds,at:on,k,end},{sha:p.sha256,size:p.size,quick:p.quick},
        {...more,exact:false,span:exact?spanOf({...row,lo:a,hi:b,at:on}):span});
      else await this.piece(all,{...p,from},on,b-a,k,end,more);}}
  // 一截：素材从第 p.from 秒起，用了 long 秒（上面那份的秒），放在第 on 秒起
  piece(all,p,on,long,k,end,more){const back=!!p.reverse;
    return this.walk(all,p.file,{lo:p.from,hi:p.from+long*p.speed,at:back?on+long*k:on,k:p.speed?(back?-k:k)/p.speed:0,end:!p.speed&&end==null?on+long*k:end},{sha:p.sha256,size:p.size,quick:typeof p.quick==='string'?p.quick:''},more);}
  // 时间线上放着的一截（post-film.cjs 的 pieces），当成最上面一层数
  async shot(p){this.load();const all={out:[],count:0,seen:new Set()};await this.piece(all,{...p,size:0},p.at,p.long,1,null,{chain:[],stale:[],exact:true,deep:0,way:[],cut:[false,false,false],span:null});return all.out;}
  // 自动合在一起的码才照搬，普通重做由 post-undone 逐帧验位置。
  async has(chain){const got=new Set(chain);for(const id of chain){const s=this.ids.get(id);for(const no of s&&s.j.auto?s.j.redo:[]){const was=s.j.took[no],old=this.ids.get(no);
    if(obj(was)&&old&&was.spec===old.j.specSha&&was.out&&was.out===await this.sum('后期/'+old.dir+'/成片.mp4'))got.add(no);}}return got;}
  // 两层是不是同一份素材，两边都可能只记着大小和几段的指纹（很大的素材）。文件找不着了、比不出来的，大小一样就当是（和插件 masked.py 的 _same 一样）
  same(x,y,sure=false){if(x.sha&&y.sha)return x.sha===y.sha;const of=z=>[z.rel,z.sha,z.size,z.quick].join('|'),key=sure+'|'+of(x)+'\n'+of(y);if(!this.like.has(key))this.like.set(key,this.alike(x,y,sure));return this.like.get(key);}
  async alike(x,y,sure){const size=z=>{if(z.size)return z.size;const h=this.file(z.rel);return h?h.st.size:0;},n=size(x);if(!n||n!==size(y))return false;if(!sure&&keyOf(x.rel)===keyOf(y.rel))return true;
    const own=z=>{if(z.sha||z.quick||z.size)return z;const h=this.file(z.rel);return h?{...z,quick:quick(h)}:z;},one=own(x),two=own(y);if(one.quick&&two.quick)return one.quick===two.quick;
    const full=async z=>{if(z.sha)return z.sha;for(const rel of [x.rel,y.rel]){const h=this.file(rel);if(h&&h.st.size===n&&(!z.quick||quick(h)===z.quick))return this.sum(rel);}return '';},a=await full(one),b=await full(two);return a&&b?a===b:!sure;}
}
// 这一层带没带到素材的第 a 到 b 秒，step 是一帧多长：回叠着的 [x0, x1]，没带到回 null。叠着不到半帧的不算。
// 切出来的片段是一帧一帧切的，切到哪一秒，那以前开始的每一帧都在里面：末尾只带进一帧也算露，开头落在一帧中间的那一帧不在里面
function touch(x,a,b,step){
  if(a===b){if(x.hi===x.lo)return Math.abs(x.lo-a)<1e-6?[a,a]:null;return x.lo<=a&&a<x.hi?[a,Math.min(a+step,x.hi)]:null;}   // 要遮的是定格取的那一帧
  const p=Math.max(a,x.lo),q=Math.min(b,x.hi);if(x.hi<=x.lo)return a-.002<=x.lo&&x.lo<b-5e-6?[x.lo,x.lo]:null;   // 停住的那一刻
  const near=!x.cut?.5*step:x.tail&&p>x.lo?.002:x.head&&q<x.hi?.98*step:.5*step;return q-p>Math.min(near,.6*(x.hi-x.lo))?[p,q]:null;}
// 这一层的第 a 到 b 秒，是送出去的那一份的第几秒；说不准的回它最多落在哪几秒里，连这个也说不出的回 null
const place=(x,a=x.lo,b=x.hi)=>!x.exact?x.span||null:(x.end!=null?[x.at,x.end]:[x.at+(a-x.lo)*x.k,x.at+(b-x.lo)*x.k]).sort((p,q)=>p-q);
// 这一层是送出去的那一份的第几秒到第几秒；整份都在里面的、说不准的是 null
function spanOf(x){if(!x.exact)return x.span;const [a,b]=x.k||x.end!=null?place(x):[x.at,x.at];return b<1e8?[a,b]:null;}
module.exports={Book,backgrounds,touch,place,quick,made,shownBefore,CLIP,SEEN};
