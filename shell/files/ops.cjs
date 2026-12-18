// 资源管理器右键里要动磁盘的事（主进程）：目前只有改名。在资源管理器中显示、用其他程序打开、复制路径还是 preview.cjs 的 act。
// 改名只在原地改（同一个文件夹里），文件的扩展名不变（.txt 改成 .exe 这种不做）；项目最外层的文件夹软件和成员要按名字找，不给改。
// 原来的和新的都过 guard.cjs：逐层查链接和目录联接，真实路径要在项目里；点开头的名字（.creator 这类）不认。
'use strict';
const fs=require('node:fs');const path=require('node:path');const guard=require('./guard.cjs');

const BAD=/[<>:"/\\|?*\u0000-\u001f]/;
const RESERVED=/^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\.|$)/i;
const ext=n=>{const m=/\.([^./\\]+)$/.exec(String(n||''));return m?m[1].toLowerCase():'';};
// 新名字能不能用：不能用回一句给用户看的话，能用回 null
function badName(name){
  if(typeof name!=='string')return '名字不能是空的。';
  if(!name.trim())return '名字不能是空的。';
  if(name!==name.trim())return '名字前后不能有空格。';
  if(name.length>180)return '名字太长了，请短一点。';
  if(BAD.test(name))return '名字里不能有这些符号：< > : " / \\ | ? *';
  if(name.startsWith('.'))return '名字不能用点开头。';
  if(/[. ]$/.test(name))return '名字最后不能是点或空格。';
  if(RESERVED.test(name))return '这个名字 Windows 不让用，请换一个。';
  return null;
}
function rename(folder,rel,name){
  const hit=guard.resolve(folder,rel);if(!hit)throw Error('这个文件不在了，可能被改名、挪走或删掉了。');
  const dir=hit.st.isDirectory(),parts=hit.rel.split('/');
  if(dir&&parts.length===1)throw Error('项目最外层的文件夹软件要按名字找，不能在这里改名。');
  const why=badName(name);if(why)throw Error(why);
  if(!dir&&ext(name)!==ext(hit.rel))throw Error('扩展名要和原来一样（.'+(ext(hit.rel)||'')+'），只改前面的名字。');
  const old=parts[parts.length-1];if(name===old)return {ok:true,rel:hit.rel,same:true};
  const parentRel=parts.slice(0,-1).join('/');
  // 上一层要是项目里、一路没有链接的真文件夹（最外层就是项目文件夹本身）
  const b=guard.base(folder);if(!b)throw Error('项目文件夹打不开了。');
  const parent=parentRel?guard.resolve(folder,parentRel):{abs:b,st:fs.statSync(b)};
  if(!parent||!parent.st.isDirectory()||path.dirname(hit.abs)!==parent.abs)throw Error('这个文件不在了，可能被改名、挪走或删掉了。');
  const dst=path.join(parent.abs,name);
  // 新名字那里已经有东西（不分大小写；只改大小写的那一个就是它自己）
  let there=null;try{there=fs.lstatSync(dst);}catch{}
  if(there&&!(guard.same(name,old)&&there.ino===hit.st.ino))throw Error('这个文件夹里已经有叫「'+name+'」的了，换个名字。');
  try{fs.renameSync(hit.abs,dst);}
  catch(e){
    if(e&&(e.code==='EBUSY'||e.code==='EPERM'||e.code==='EACCES'))throw Error('改不了：这个'+(dir?'文件夹里有文件':'文件')+'正被别的程序（或者软件里的预览）打开着。关掉以后再试。');
    throw Error('没改成：'+String(e&&e.code||'')+'\x1e'+String(e&&e.message||e).slice(0,300));
  }
  return {ok:true,rel:(parentRel?parentRel+'/':'')+name,dir};
}

// 列一层（资源管理器的大窗口用）：只给这一层的名字、是不是文件夹、大小、修改时间。点开头的不给；链接和目录联接不列、不跟进去，
// 只告诉页面有几个（links），页面照实说一句。一次最多 LIST_MAX 个，多的照实说还有多少（more）。
const LIST_MAX=5000;
const order=new Intl.Collator('en',{numeric:true,sensitivity:'base'});   // 和文件栏一样：英文数字在前，名字里的数按大小排
// 正在写的临时文件不列（预演出片时会闪过一个 0 KB 的视频，容易被当成成片）
const TEMP=/\.(tmp|part|partial|crdownload)$/i,VIDEO=/\.(mp4|m4v|mov|mkv|webm|avi|wmv|flv|ts|mts|m2ts|mxf|mpg|mpeg|3gp)$/i;
async function list(folder,rel){
  const b=guard.base(folder);if(!b)throw Error('项目文件夹打不开了。');
  const hit=rel?guard.resolve(folder,rel):{abs:b,rel:'',st:fs.statSync(b)};
  if(!hit||!hit.st.isDirectory())throw Error('这个文件夹不在了，可能被改名、挪走或删掉了。');
  let ents;try{ents=await fs.promises.readdir(hit.abs,{withFileTypes:true});}catch{throw Error('这个文件夹读不了。');}
  let links=0;const keep=[];
  for(const d of ents){if(d.name.startsWith('.')||TEMP.test(d.name))continue;if(d.isSymbolicLink()){links++;continue;}if(d.isDirectory()||d.isFile())keep.push(d);}
  keep.sort((x,y)=>(y.isDirectory()-x.isDirectory())||order.compare(x.name,y.name));
  const shown=keep.slice(0,LIST_MAX),prefix=hit.rel?hit.rel+'/':'',items=new Array(shown.length);
  // 只拼接 readdir 给出的单层文件名，仍逐个 lstat，最多同时读 64 个。
  const base=hit.abs.endsWith(path.sep)?hit.abs:hit.abs+path.sep;
  if(shown.length)await new Promise(resolve=>{
    let next=0,left=shown.length;
    function readNext(){
      const k=next++,name=shown[k].name;
      fs.lstat(base+name,(err,st)=>{
        if(!err&&!st.isSymbolicLink()&&!(st.isFile()&&st.size===0&&VIDEO.test(name))){
          const dir=st.isDirectory();
          items[k]={name,path:prefix+name,dir,size:dir?null:st.size,mtime:Math.round(st.mtimeMs)};
        }
        if(--left===0)resolve();
        else if(next<shown.length)readNext();
      });
    }
    for(let i=0;i<Math.min(64,shown.length);i++)readNext();
  });
  return {path:hit.rel,items:items.filter(Boolean),total:keep.length,more:Math.max(0,keep.length-LIST_MAX),links};
}

module.exports={rename,badName,list};
