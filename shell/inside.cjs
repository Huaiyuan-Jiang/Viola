// 项目边界：看片记条在项目文件夹里的每一次读、写、删、列、放，都只经这里（tests/review.test.cjs 守着 review.cjs 不直接碰磁盘）。
// 一律按真实路径判断：跟过链接（含 Windows 的目录联接）以后还在项目文件夹里才做。要写的文件还不存在时，看它最近一层已经存在的上级；
// 建好上级文件夹以后再看一次（建的时候被人换成链接也拦得住）。路径的写法本身先过一道：不许 ..、不许点开头的段、不许空段和 \0。
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');const {Readable}=require('node:stream');
const OUT='这个路径不在项目文件夹里，没有读写它。';

// 写法这一道：拆成段，点开头的段（隐藏目录，出项目的 .. 也是点开头）、带 \0、太长的都不认。
function parts(rel){
  if(typeof rel!=='string'||!rel||rel.length>400||rel.includes('\0'))return null;
  const p=rel.replace(/\\/g,'/').split('/').filter(x=>x&&x!=='.');
  if(!p.length||p.some(x=>x.startsWith('.')))return null;
  return p;
}
// 真实路径这一道：real 在 base 里面（不等于 base 本身）。
function within(base,real){const r=path.relative(base,real);return !!r&&!r.startsWith('..')&&!path.isAbsolute(r);}
function base(folder){try{return fs.realpathSync.native(folder);}catch{return null;}}
// 已经存在的东西：给真实的绝对路径和按真实大小写写的相对路径；不在项目里、不存在都给 null。
function find(folder,rel){
  const b=base(folder),p=parts(rel);if(!b||!p)return null;
  let real;try{real=fs.realpathSync.native(path.join(b,...p));}catch{return null;}
  return within(b,real)?{abs:real,rel:path.relative(b,real).split(path.sep).join('/')}:null;
}
// 要写的地方：最近一层已经存在的上级按真实路径在项目里，才给出要写的绝对路径。
function target(folder,rel){
  const b=base(folder),p=parts(rel);if(!b||!p)throw Error(OUT);
  for(let k=p.length;k>=0;k--){
    let real;try{real=fs.realpathSync.native(path.join(b,...p.slice(0,k)));}catch{continue;}
    if(k&&!within(b,real))throw Error(OUT);
    if(!k&&real!==b)throw Error(OUT);
    return path.join(real,...p.slice(k));
  }
  throw Error(OUT);
}
function stat(folder,rel){const hit=find(folder,rel);if(!hit)return null;try{const st=fs.statSync(hit.abs);return {...hit,st};}catch{return null;}}
function readText(folder,rel){const hit=find(folder,rel);if(!hit)return null;return fs.readFileSync(hit.abs,'utf8');}
// 定长上限读：同一个文件描述符打开、看大小、最多读到上限多一个字节、关上。先看大小再另开文件读会有空子（中间被换大），
// 这样读不过上限。没有这个文件回 null，超过上限回 {big:true}，不然 {text}。
function readCapped(folder,rel,max){const hit=find(folder,rel);if(!hit)return null;let fd;
  try{fd=fs.openSync(hit.abs,'r');}catch(e){if(e&&e.code==='ENOENT')return null;throw e;}
  try{if(fs.fstatSync(fd).size>max)return {big:true};const parts=[];let total=0;
    for(;;){const b=Buffer.alloc(Math.min(1<<20,max+1-total)),n=fs.readSync(fd,b,0,b.length,null);if(!n)break;parts.push(b.subarray(0,n));total+=n;if(total>max)return {big:true};}
    return {text:Buffer.concat(parts,total).toString('utf8')};}
  finally{fs.closeSync(fd);}}
// 先写到旁边的临时文件再换名，写到一半断电也不会留下半份。
function write(folder,rel,data){
  const abs=target(folder,rel);fs.mkdirSync(path.dirname(abs),{recursive:true});
  const b=base(folder);let dir;try{dir=fs.realpathSync.native(path.dirname(abs));}catch{throw Error(OUT);}
  if(!within(b,dir))throw Error(OUT);
  const tmp=path.join(dir,path.basename(abs)+'.'+process.pid+'.'+crypto.randomBytes(3).toString('hex')+'.tmp');
  // 写坏了、换不了名：临时文件删掉，不留半份在项目里
  try{fs.writeFileSync(tmp,data);fs.renameSync(tmp,path.join(dir,path.basename(abs)));}catch(e){try{fs.rmSync(tmp,{force:true});}catch{}throw e;}
}
function remove(folder,rel){const hit=find(folder,rel);if(!hit)return false;try{if(!fs.statSync(hit.abs).isFile())return false;fs.rmSync(hit.abs);return true;}catch{return false;}}
function list(folder,rel){const hit=find(folder,rel);if(!hit)return [];try{return fs.readdirSync(hit.abs,{withFileTypes:true}).map(d=>({name:d.name,dir:d.isDirectory(),file:d.isFile()}));}catch{return [];}}
// 检查留下的证据图（交付检查页要看）：只认 .creator/jobs/<件>/checks/<一层>/<图> 这一种，按真实路径还在这件活的 checks 里才给。别的点开头的一律不给（parts）。
const EVIDENCE=/^\.creator\/jobs\/\d{1,9}\/checks\/(?!\.)[^/\\\0]{1,120}\/(?!\.)[^/\\\0]{1,200}$/;
function evidence(folder,rel){
  if(typeof rel!=='string'||!EVIDENCE.test(rel))return null;
  const b=base(folder);if(!b)return null;
  const p=rel.split('/'),dir=path.join(b,...p.slice(0,4));
  let real,top;try{real=fs.realpathSync.native(path.join(b,...p));top=fs.realpathSync.native(dir);}catch{return null;}
  if(!within(b,top)||!within(top,real))return null;
  try{const st=fs.statSync(real);return st.isFile()?{abs:real,rel,st}:null;}catch{return null;}
}
function stream(hit,start,end){return Readable.toWeb(fs.createReadStream(hit.abs,{start,end}));}

module.exports={parts,within,find,target,stat,readText,readCapped,write,remove,list,stream,evidence,OUT};
