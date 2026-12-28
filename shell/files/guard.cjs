// 资源管理器碰项目里的文件，都先过这一道（只看最后的真实路径不够，中间哪一层是链接或目录联接都要拦）。
// 做法：路径写法先过 inside.parts（不许 ..、不许点开头的段、不许空段和 \0）；再从项目文件夹的真实路径开始一段一段往下，
// 每一段都 lstat 看是不是链接（Node 在 Windows 上把目录联接也当链接报），是就不认；走完再取真实路径，要和一段段拼出来的一样（不分大小写），
// 还要在项目文件夹里面。和 inside.cjs 的区别：inside 跟着链接走、只看终点在不在项目里；这里中间有链接就不认，项目里指来指去的链接也不跟。
// 只用来读、改名、交给 ffmpeg 读；返回的 abs 是真实路径，rel 按磁盘上的真实大小写写。
'use strict';
const fs=require('node:fs');const path=require('node:path');const inside=require('../inside.cjs');

// 苹果：同一个名字有合着写和拆开写两种编码（é、が 这类，从别处拷来的文件常是拆开的），磁盘上存哪种都打得开，比名字时先统一成一种
const pathKey=s=>process.platform==='win32'?s.toLowerCase():process.platform==='darwin'?s.normalize('NFC').toLowerCase():s;
const same=(a,b)=>pathKey(a)===pathKey(b);
function base(folder){if(typeof folder!=='string'||!folder)return null;try{return fs.realpathSync.native(folder);}catch{return null;}}
// 一段段往下走：哪一段不在、是链接，都回 null
function walk(b,p){
  let cur=b;
  for(const seg of p){
    cur=path.join(cur,seg);let st;
    try{st=fs.lstatSync(cur);}catch{return null;}
    if(st.isSymbolicLink())return null;
  }
  return cur;
}
// 项目里已经有的文件或文件夹：{abs, rel, st}；不在项目里、中间有链接、不存在都给 null
function resolve(folder,rel){
  const b=base(folder),p=inside.parts(rel);if(!b||!p)return null;
  const joined=walk(b,p);if(!joined)return null;
  let real;try{real=fs.realpathSync.native(joined);}catch{return null;}
  if(!inside.within(b,real)||!same(path.relative(b,real),path.relative(b,joined)))return null;   // 一段段看都不是链接，真实路径却走样了（别的重解析点、短名字）：不认
  let st;try{st=fs.statSync(real);}catch{return null;}
  if(!st.isFile()&&!st.isDirectory())return null;
  return {abs:real,rel:path.relative(b,real).split(path.sep).join('/'),st};
}

// 项目登记过的引用素材：首页「在旁边新建项目并引用素材」和 sources 插件把项目外的素材做成硬链接，放进 素材/片源/
// 每个都记在项目的 .creator/外接片源.json（plugins/sources/link.py）。剪辑页放片、按版本导出这些地方不认硬链接（整条导出和取图收）（硬链接能把项目外的文件带进来），
// 只有这份账里记着的才照常认，而且要三样都对得上：账里这个名字记成 how=link；账里记的原片在项目外面、不在系统或软件的配置文件夹里
// （和 sources 插件接片源时拦的一样，系统临时文件夹不算）；原片现在和项目里这个名字是同一份数据（同一个盘、同一个文件号）。
// 账本身要是项目 .creator 里的普通文件（不是链接、不超过 8 MB），读不出来就当没有登记。
const BOOK_MOST=8*1024*1024;const ROOT_CONFIG=new Set(['windows','program files','program files (x86)','programdata']);
let bookMemo={key:'',files:null};
function book(b){
  try{
    const home=path.join(b,'.creator'),file=path.join(home,'外接片源.json');
    const h=fs.lstatSync(home),st=fs.lstatSync(file);
    if(h.isSymbolicLink()||!h.isDirectory()||st.isSymbolicLink()||!st.isFile()||st.nlink!==1||st.size>BOOK_MOST)return null;
    const key=[file,st.size,st.mtimeMs,st.ino].join('|');
    if(bookMemo.key===key)return bookMemo.files;
    const v=JSON.parse(fs.readFileSync(file,'utf8').replace(/^﻿/,''));
    const files=v&&Array.isArray(v.files)?new Map():null;
    // 只索引登记的名字。重复登记仍取第一条，每次使用时照旧核对原片和当前文件的身份。
    if(files)for(const e of v.files){
      if(!e||e.how!=='link'||typeof e.rel!=='string'||typeof e.src!=='string')continue;
      const name=pathKey(e.rel.replace(/\\/g,'/').replace(/^\/+|\/+$/g,''));
      if(!files.has(name))files.set(name,e.src);
    }
    bookMemo={key,files};
    return files;
  }catch{return null;}
}
function hasReference(folder,rel){
  const b=base(folder),files=b&&book(b);
  if(!files){
    if(rel!=='素材/片源'&&!rel.startsWith('素材/片源/'))return false;
    try{fs.lstatSync(path.join(b,'.creator','外接片源.json'));return true;}
    catch(e){return e.code!=='ENOENT';}
  }
  const want=pathKey(rel);
  return [...files.keys()].some(name=>name===want||name.startsWith(want+'/'));
}
function configFolder(real){
  let tmp=null;try{tmp=fs.realpathSync.native(require('node:os').tmpdir());}catch{}
  if(tmp&&(same(real,tmp)||inside.within(tmp,real)))return false;
  const names=real.split(/[\\/]+/).slice(1).filter(Boolean).map(s=>s.toLowerCase());
  return names.includes('appdata')||(names.length>0&&ROOT_CONFIG.has(names[0]))||names.some(n=>n.startsWith('.')||n.startsWith('$'));
}
function registered(folder,hit){
  if(!hit||!hit.st||!hit.st.isFile()||typeof hit.rel!=='string')return false;
  const b=base(folder);if(!b)return false;
  const files=book(b);if(!files)return false;
  const want=hit.rel.replace(/\\/g,'/');
  const original=files.get(pathKey(want));if(!original||!path.isAbsolute(original))return false;
  try{
    const src=fs.realpathSync.native(original);
    if(same(src,b)||inside.within(b,src)||configFolder(src))return false;
    const a=fs.statSync(hit.abs,{bigint:true}),s=fs.statSync(src,{bigint:true});
    return s.isFile()&&a.isFile()&&a.dev===s.dev&&a.ino===s.ino;
  }catch{return false;}
}
// 放片、导出能认的项目文件：只有一个名字的普通文件，或者上面那种登记过的引用素材
function plain(folder,hit){return !!hit&&!!hit.st&&hit.st.isFile()&&(hit.st.nlink===1||registered(folder,hit));}

module.exports={resolve,base,walk,same,registered,plain,hasReference};
