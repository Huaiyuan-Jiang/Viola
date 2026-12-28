// 资源管理器右键里要动磁盘的事（主进程）：目前只有改名。在资源管理器中显示、用其他程序打开、复制路径还是 preview.cjs 的 act。
// 改名只在原地改（同一个文件夹里），文件的扩展名不变（.txt 改成 .exe 这种不做）；项目最外层的文件夹软件和成员要按名字找，不给改。
// 原来的和新的都过 guard.cjs：逐层查链接和目录联接，真实路径要在项目里；点开头的名字（.creator 这类）不认。
'use strict';
const fs=require('node:fs');const path=require('node:path');const guard=require('./guard.cjs');

const BAD=/[<>:"/\\|?*\u0000-\u001f]/;
const RESERVED=/^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\.|$)/i;
// 原片文件夹（和 core/gate/originals.py 的 ROOTS 一样）：成员这一轮干活期间，软件占着里面的原片不让删改，这时改名会失败
const ORIG=new Set(['素材','加进来的素材','拖进来的文件']);
const HELD_FILE='暂时改不了名：小薇正在用这个文件（比如正在加载预览，或 AI 成员在干活时先保护着原片），等这一步做完再试就好；急着改的话，可以先停下正在干活的 AI 成员。要是过一会儿还改不了，可能是别的程序正开着它，关掉后再试。';
const HELD_DIR='暂时改不了名：小薇正在用这个文件夹里的文件（比如正在加载预览，或 AI 成员在干活时先保护着原片），等这一步做完再试就好；急着改的话，可以先停下正在干活的 AI 成员。要是过一会儿还改不了，可能是别的程序正开着里面的文件，关掉后再试。';
// 苹果上别的程序开着文件不挡改名，改不了只剩两种：在访达里锁定了，或者没有写入权限
const MAC_HELD='改不了名：文件被锁定了，或者你没有修改权限。在访达里选中它，按 Command（⌘）+ I 打开简介，看看「已锁定」是不是勾上了，再看最下面的「共享与权限」。';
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
function back(folder,rel,parts,dir,name){
  if(!dir)return parts.length===3&&name==='成片.mp4';
  if(parts.length!==2)return false;const spec=guard.resolve(folder,rel+'/活.json');
  try{return !!spec&&JSON.parse(fs.readFileSync(spec.abs,'utf8').replace(/^\uFEFF/,'')).id===name;}catch{return false;}
}
function rename(folder,rel,name){
  const hit=guard.resolve(folder,rel);if(!hit)throw Error('这个文件不在了，可能被改名、挪走或删掉了。');
  const dir=hit.st.isDirectory(),parts=hit.rel.split('/');
  if(dir&&parts.length===1)throw Error('项目最外层的文件夹软件要按名字找，不能在这里改名。');
  // 后期里的名字：用户的决定、出片换段都按它找，改了打过码的那一段就换回原片。只许改回原来的（文件夹改回记录里的编号，成片改回 成片.mp4）
  if(parts[0]==='后期'&&!back(folder,hit.rel,parts,dir,name))throw Error('「后期」里的名字不能改，改了以后处理好的画面（打码、去水印这类）会对应不上，出片会被拦下来。');
  const why=badName(name);if(why)throw Error(why);
  if(!dir&&ext(name)!==ext(hit.rel))throw Error('扩展名要和原来一样（.'+(ext(hit.rel)||'')+'），只改前面的名字。');
  const old=parts[parts.length-1];if(name===old)return {ok:true,rel:hit.rel,same:true};
  if(guard.hasReference(folder,hit.rel))throw Error('这里有引用的片源，改名后会找不到，不能在这里改名。');
  const parentRel=parts.slice(0,-1).join('/');
  // 上一层要是项目里、一路没有链接的真文件夹（最外层就是项目文件夹本身）
  const b=guard.base(folder);if(!b)throw Error('项目文件夹打不开了。');
  const parent=parentRel?guard.resolve(folder,parentRel):{abs:b,st:fs.statSync(b)};
  if(!parent||!parent.st.isDirectory()||path.dirname(hit.abs)!==parent.abs)throw Error('这个文件不在了，可能被改名、挪走或删掉了。');
  const dst=path.join(parent.abs,name);
  // 新名字那里已经有东西（不分大小写；只改大小写的那一个就是它自己）
  const taken=()=>Error('这个文件夹里已经有叫「'+name+'」的了，换个名字。');
  let there=null;try{there=fs.lstatSync(dst);}catch(e){if(e.code!=='ENOENT')throw taken();}
  if(there&&!(guard.same(name,old)&&there.ino===hit.st.ino))throw taken();
  try{
    if(process.platform==='win32'){
      // Windows 上 os.rename 不允许替换目标。Node 的 rename 默认会覆盖，先查名字也挡不住并发写入。
      const code='import os,sys\ntry: os.rename(sys.argv[1],sys.argv[2])\nexcept OSError as e: print(e.errno);sys.exit(1)';
      const r=require('node:child_process').spawnSync(process.env.CREATOR_PYTHON||'python',['-I','-S','-B','-c',code,hit.abs,dst],{windowsHide:true,encoding:'utf8',timeout:15000});
      if(r.status!==0)throw Object.assign(Error(),{code:Number(r.stdout)===17?'EEXIST':'EACCES'});
    }else if(dir||there)fs.renameSync(hit.abs,dst);
    else{
      let linked=true;
      // 移动硬盘（exFAT）、网络盘不支持硬链接：上面刚看过新名字空着，直接改名
      try{fs.linkSync(hit.abs,dst);}catch(e){if(process.platform!=='darwin'||!['ENOTSUP','EOPNOTSUPP','EPERM','ENOSYS','EINVAL'].includes(e.code))throw e;linked=false;}
      if(linked)fs.unlinkSync(hit.abs);else fs.renameSync(hit.abs,dst);
    }
  }
  catch(e){
    if(e.code==='EEXIST')throw taken();
    if(e&&(e.code==='EBUSY'||e.code==='EPERM'||e.code==='EACCES'))throw Error(process.platform==='darwin'?MAC_HELD:ORIG.has(parts[0])?(dir?HELD_DIR:HELD_FILE):'改不了：这个'+(dir?'文件夹里有文件':'文件')+'正被别的程序（或者软件里的预览）打开着。关掉以后再试。');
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
