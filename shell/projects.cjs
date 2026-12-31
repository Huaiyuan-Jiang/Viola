// 新建项目：项目名字就是文件夹名。Windows 不让用的写法在这里拦下，说清怎么改；默认名字「新项目 N」挑没用过的。
const fs=require('node:fs');const path=require('node:path');
function suggestName(root){let n=1;while(fs.existsSync(path.join(root,'新项目 '+n)))n++;return '新项目 '+n;}
// 新建项目框「会建在」的写法：在「文档」里的写成「文档\小薇项目」（资源管理器左边就叫这个名字），不摆带 Windows 账户名的完整路径（一整串路径对用户没用）；
// 用户自己选的别处照写完整路径，他认得。p 是 path 模块（测试传 path.win32），name 是「文档」在这个系统上的叫法
function shownRoot(root,docs,p=path,name=process.platform==='darwin'?'文稿':'文档'){if(!docs)return root;const rel=p.relative(docs,root);if(rel.startsWith('..')||p.isAbsolute(rel))return root;return rel?name+p.sep+rel:name;}
// 新项目默认放在哪：「文档」被同步盘接管时（OneDrive 把「文档」挪进 C:\\Users\\<名字>\\OneDrive\\文档 很常见，也有 Dropbox、坚果云、
// 百度网盘这类），每个项目连素材带成片都往云上同步，免费空间很快满，同步还会在成员写文件时占着文件。这时默认改放用户文件夹下的「小薇项目」，
// 不同步的「文档」照旧。设置里自己选过的位置不受影响（main.cjs 的 projectsDir 先看 shell-settings.json）。p 是 path 模块（测试传 path.win32）
const SYNC_NAMES=/^(onedrive( - .+)?|dropbox|坚果云.*|nutstore.*|我的坚果云|百度网盘.*|baidunetdisk.*|baidu ?netdisk.*|icloud ?drive|google ?drive|我的云端硬盘)$/i;
function synced(dir,env=process.env,p=path){const d=String(dir||'');if(!d)return false;
  const inside=(root,x)=>{if(!root)return false;const r=p.relative(p.resolve(root),p.resolve(x));return r===''||(!r.startsWith('..')&&!p.isAbsolute(r));};
  if(['OneDrive','OneDriveConsumer','OneDriveCommercial'].some(k=>inside(env&&env[k],d)))return true;
  return p.resolve(d).split(/[\\/]+/).some(part=>SYNC_NAMES.test(part));}
// 文件夹名（改名小薇）：新用户叫「小薇项目」；以前的版本已经在同一处建过旧名字的文件夹、还没有「小薇项目」时接着用老的，
// 不搬、不改名（项目里有素材和成片，成员可能正开着文件；左栏记的是完整路径，老项目照样打得开）。exists 测试时换成假的
const ROOT_NAME='小薇项目',OLD_ROOT_NAME='创作者项目';
function defaultRoot(docs,home,env=process.env,p=path,exists=fs.existsSync){const parent=home&&(!docs||synced(docs,env,p))?home:docs;   // 要不到「文档」（docs 空）时也放用户文件夹
  const fresh=p.join(parent,ROOT_NAME),old=p.join(parent,OLD_ROOT_NAME);let keepOld=false;try{keepOld=!exists(fresh)&&exists(old);}catch(e){keepOld=false;}
  return keepOld?old:fresh;}
function projectName(v){const s=typeof v==='string'?v.trim():'';
  if(!s)throw Error('给项目起个名字。');if(s.length>60)throw Error('名字太长了，60 个字以内。');
  if(/[\\/:*?"<>|\x00-\x1f]/.test(s))throw Error('名字里不能有 \\ / : * ? " < > | 这几个符号。');
  if(/[. ]$/.test(s))throw Error('名字不能用点或空格结尾。');
  if(/^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$/i.test(s))throw Error('这个名字 Windows 不让用，换一个。');
  return s;}
// 建新项目的几步：哪一步没成都照实说是哪一步、建出来的文件夹在哪；名字不用改，再按「创建」接着来。
// made 记着这个窗口建出来、还没建完的文件夹：再试时只接着用这些，别人的同名文件夹照旧要换名字。
// 步骤：放项目的文件夹 → 建这个项目的文件夹 → 选中它 → 排默认成员（没成不算失败，第一次发话时会再排）→ 打开项目页。
// 回 {value} 或 {failed, retry}：retry=true 时页面上「创建」还能按（名字没问题，是后面的步骤没成）。
const LONG=240;   // Windows 老程序认的路径上限是 260，项目里还要放文件，留出余地
function reason(e){return String(e&&e.message||e).replace(/^Error invoking remote method '[^']*': /,'').replace(/^(Error: )+/,'');}
function diskWhy(e){const c=e&&e.code;return c==='EACCES'||c==='EPERM'?'没有权限在这里建文件夹。':c==='ENOSPC'?'磁盘满了。':c==='ENAMETOOLONG'?'路径太长了。':c==='ENOENT'?'这个位置找不到了（盘拔掉了，或者文件夹被删了）。':reason(e);}
// ready：文件夹是现成的（刚解开的工程文件，open-project.cjs），不用起名字、建文件夹，直接从「选中它」走起
async function createProject({name,root,made,fs:f=fs,select,setup,open,ready}){
  if(ready)return carry({n:path.basename(ready),folder:ready,made,f,select,setup,open,done:'工程文件解开了',again:'再按一次「打开」接着来。'});
  let n;try{n=projectName(name);}catch(e){return {failed:reason(e),retry:false};}
  const folder=path.join(root,n);
  if(folder.length>LONG)return {failed:'放项目的位置加上名字太长了（'+folder.length+' 个字符，最多 '+LONG+'）。名字短一点，或者在「设置」里换一个路径短一点的位置。',retry:false};
  // 接着用：这个窗口建过、还没建完，而且里面除了软件自己的 .creator 什么都没有（取消以后记录还在；过后被放了东西就不算，照旧要换名字）
  const again=made.has(folder)&&f.existsSync(folder)&&(()=>{try{return f.readdirSync(folder).every(n=>n==='.creator');}catch(e){return false;}})();
  if(!again){
    try{f.mkdirSync(root,{recursive:true});}catch(e){return {failed:'没能建放项目的文件夹（'+root+'）：'+diskWhy(e)+' 什么都还没建。可以在「设置」里换一个位置。',retry:true};}
    if(f.existsSync(folder))return {failed:'这里已经有一个叫「'+n+'」的文件夹了，换一个名字。',retry:false};
    try{f.mkdirSync(folder);}catch(e){return {failed:'没能建项目文件夹（'+folder+'）：'+diskWhy(e)+' 什么都还没建。',retry:true};}
    made.add(folder);
  }
  return carry({n,folder,made,f,select,setup,open,done:'文件夹建好了',again:'再按一次「创建」接着来，不用换名字。'});
}
// 文件夹有了以后的几步，两条路都走这里
async function carry({n,folder,made,f,select,setup,open,done,again}){
  // 后面的步骤没成：只说文件夹建好了、项目没打开、再按一次接着来；原因是人话就接上，程序原文（\x1e 后面的）不摆。按钮名和框里的一样（team-ui.js 的新建项目框里叫「创建」）
  const kept=e=>{const t=reason(e),raw=t.indexOf('\x1e');return done+'，但项目没打开。'+(raw<0&&t?'原因：'+t+' ':'')+again;};
  try{await select(folder,n);}catch(e){return {failed:kept(e),retry:true};}   // 名字一起带上：核心建项目时就写好，省掉再起一个进程改名
  let setupError=null;
  try{await setup(n,folder);}catch(e){setupError='项目「'+n+'」建好了，但默认的成员还没排上：'+reason(e)+' 你第一次发话时，软件会再排一次。';}
  let value;try{value=await open(folder);}catch(e){return {failed:kept(e),retry:true};}
  // 记下「这个文件夹是软件在这里建的」：归档里真删时只有带这个标记的才整个删（lite/archive-host.cjs 的 kindOf）。写不上只是以后少删
  try{require('./lite/archive-host.cjs').markMade(folder,f);}catch(e){/* 当用户的文件夹 */}
  made.delete(folder);
  return {value:{...value,setupError}};
}
// 这个窗口建过、还没建完的文件夹，存在用户目录的一个小文件里：后台没回应时红条叫你关掉窗口重开，
// 重开以后用同一个名字再按「创建」也要接着用。有 has、add、delete，和 Set 一样用；读不了、写不了时只放内存，不报错。
function madeStore(file,f=fs){let set;try{const v=JSON.parse(f.readFileSync(file,'utf8'));set=new Set(Array.isArray(v)?v.filter(x=>typeof x==='string'):[]);}catch(e){set=new Set();}
  const save=()=>{try{f.mkdirSync(path.dirname(file),{recursive:true});f.writeFileSync(file,JSON.stringify([...set]));}catch(e){/* 写不了只放内存 */}};
  return {has:x=>set.has(x),add:x=>{set.add(x);save();},delete:x=>{const had=set.delete(x);if(had)save();return had;},get size(){return set.size;}};}
// 系统选完目录只作检查。页面收到的凭据只对应这一次选择，不能另传路径。
function folderPicker({open,select,setup,link,opening}){
  const expired=()=>Error('刚才选的文件夹失效了，请重新选一次。');
  let pending=null;
  function inspect(folder){
    let real,st;
    try{
      real=fs.realpathSync.native(folder);
      st=fs.statSync(real,{bigint:true});
    }catch{throw expired();}
    if(!st.isDirectory())throw expired();
    if(path.dirname(real)===real)throw Error('你选的是整个盘的最外层，没法在旁边新建，请改选里面放素材的文件夹。');
    return {real,dev:st.dev,ino:st.ino};
  }
  function prepare(folder){
    pending=null;
    const source=inspect(folder);
    try{
      if(fs.statSync(path.join(source.real,'.creator','project.json'),{throwIfNoEntry:false})?.isFile())return null;
    }catch{/* 无法确认是已有项目时仍让用户选择，不默认初始化原目录。 */}
    const parent=path.dirname(source.real);
    const stem=path.basename(source.real).slice(0,48).replace(/[\uD800-\uDBFF]$/,'').trim();
    let name;
    try{name=projectName(stem+' 剪辑项目');}catch{name='剪辑项目';}
    let side=path.join(parent,name);
    for(let n=2;fs.existsSync(side);n++)side=path.join(parent,name+' '+n);
    const id=require('node:crypto').randomUUID();
    pending={id,folder,source,side};
    return {id,path:source.real,side};
  }
  async function confirm(id,mode){
    const item=pending;
    if(!item||item.id!==id)throw expired();
    pending=null;
    if(mode==='cancel')return null;
    if(mode!=='direct'&&mode!=='side')throw expired();
    const {source,side}=item,now=inspect(item.folder);
    if(now.real!==source.real||now.dev!==source.dev||now.ino!==source.ino)throw expired();
    if(mode==='direct'){
      opening(source.real);
      return open(source.real);
    }
    // 只在全新的同级目录中建项目。即使同名目录刚被别人建好也不接着用。
    if(fs.existsSync(side))throw expired();
    opening(side);
    const {value}=await createProject({name:path.basename(side),root:path.dirname(side),made:new Set(),select,setup,open});
    if(!value)throw Error('旁边的新项目没建成功，没有改到原文件夹里。请检查旁边能不能新建文件夹，再试一次。');
    let report;
    try{
      const response=await link(side,source.real);
      if(response?.ok)report=response.result;
    }catch{/* 新项目已建好。接入失败不改成复制，也不回到原目录开项目。 */}
    const count=report?.linked?.length||0;
    const partial=report&&['failed','clash','need_copy'].some(k=>report[k]?.length);
    const failed=report?.failed||[],saved=failed.filter(f=>f.saved),other=failed.filter(f=>!f.saved);
    const shown=failed.length<=5?saved.concat(other):saved.slice(0,5);
    const parts=shown.map(f=>f.rel+'：'+f.why);
    if(saved.length>5)parts.push('另有 '+(saved.length-5)+' 个文件已保留，请到项目文件夹核对');
    if(failed.length>5&&other.length)parts.push((saved.length?'其余':'共')+' '+other.length+' 个没接上，例如 '+other[0].rel+'：'+other[0].why);
    const failures=parts.join('；');
    const notice=failures?'旁边的新项目建好了。以下素材未能正常接入。'+failures:!count?'旁边的新项目建好了，但素材没接进来。你可以在项目里重新接入素材。':partial?'有一部分素材没能引用，软件没有替你复制。请核对一下项目里的素材。':'接入成功，已引用【数量】个素材。'.replace('【数量】',String(count));
    return {...value,sourceNotice:{notice,problem:!count||!!partial,linked:count}};
  }
  return {prepare,confirm,clear(){pending=null;}};
}
module.exports={folderPicker,suggestName,shownRoot,projectName,createProject,madeStore,LONG,synced,defaultRoot};
