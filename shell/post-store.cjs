// 后期页记在用户自己文件夹里的「你的决定」：你在后期页点的「用这一版」「退回原片」，算不算数只看这里。
// 项目里的 后期/<编号>/你的决定.json 是同样内容的副本，给时间线和 AI 看；项目里的东西 AI 也写得到，所以副本不当凭据。
// 位置：用户文件夹/后期决定/<项目的指纹>/<编号>.json。用户文件夹和核心、后期检查用的是同一个（CREATOR_USER_DIR，没设就是核心的默认位置），
// 项目的指纹和后期检查（plugins/post/checker.py 的 record_path）同一个算法：真实路径，Windows 上统一成反斜杠、不分大小写，取 sha256 的前 16 位。
const fs=require('node:fs');const path=require('node:path');const os=require('node:os');const crypto=require('node:crypto');
const NAME='小薇';   // 和 core/bases/base.py 的 USER_DIR_NAME 一样（tests/post.test.cjs 核对）
const HOME='后期决定',ID=/^\d{3,}(?:_[^\s\\/:*?"<>|.\u0000-\u001f]{1,40})?$/;

function userDir(){return process.env.CREATOR_USER_DIR||path.join(process.env.APPDATA||path.join(os.homedir(),'.config'),NAME);}
function keyOf(folder){
  const real=fs.realpathSync.native(folder),k=process.platform==='win32'?real.replace(/\//g,'\\').toLowerCase():real;
  return crypto.createHash('sha256').update(k,'utf8').digest('hex').slice(0,16);
}
function place(folder,id){if(typeof id!=='string'||!ID.test(id))throw Error('编号不对。');return path.join(userDir(),HOME,keyOf(folder),id+'.json');}
// 没有、读不出、项目文件夹不在了都给 null
function read(folder,id,strict=false){try{
  const row=JSON.parse(fs.readFileSync(place(folder,id),'utf8').replace(/^\uFEFF/,''));
  if(strict&&(!row||typeof row!=='object'||Array.isArray(row)))throw Error('决定记录损坏');
  return row;
}catch(e){if(strict&&e.code!=='ENOENT')throw e;return null;}}
// 先写旁边的临时文件再换名；旁边留一份 项目.txt，人翻这个文件夹时知道是哪个项目
function write(folder,id,data){
  turn++;
  const f=place(folder,id),dir=path.dirname(f);fs.mkdirSync(dir,{recursive:true});
  fs.writeFileSync(path.join(dir,'项目.txt'),fs.realpathSync.native(folder));
  const tmp=f+'.'+process.pid+'.'+crypto.randomBytes(3).toString('hex')+'.tmp';
  try{fs.writeFileSync(tmp,JSON.stringify(data,null,1));fs.renameSync(tmp,f);}catch(e){try{fs.rmSync(tmp,{force:true});}catch{}throw e;}
}
let turn=0;
function drop(folder,id){turn++;fs.rmSync(place(folder,id),{force:true});}
// 这个项目记过的全部：{编号: 记录}
function all(folder){
  let dir;try{dir=path.join(userDir(),HOME,keyOf(folder));}catch{return {};}
  const out={};let names=[];try{names=fs.readdirSync(dir);}catch{return out;}
  for(const n of names){const id=n.replace(/\.json$/,'');if(n===id||!ID.test(id))continue;const d=read(folder,id);if(d)out[id]=d;}
  return out;
}
// ---- 项目换过地方时用的（post-moved.cjs）----
const boxOf=folder=>path.join(userDir(),HOME,keyOf(folder));const NO='编号.txt',LOG='流水.jsonl',WAIT='没确认.json',SPARE='没确认_备份.json';
const put=(f,text)=>{fs.mkdirSync(path.dirname(f),{recursive:true});const tmp=f+'.'+process.pid+'.'+crypto.randomBytes(3).toString('hex')+'.tmp';try{fs.writeFileSync(tmp,text);fs.renameSync(tmp,f);}catch(e){try{fs.rmSync(tmp,{force:true});}catch{}throw e;}};
const text=f=>{try{return fs.readFileSync(f,'utf8');}catch{return '';}};
const parsed=f=>{try{return JSON.parse(text(f));}catch{return null;}};
const realOf=folder=>{try{return fs.realpathSync.native(folder);}catch{return '';}};
const stampNo=()=>Date.now().toString(36)+'-'+crypto.randomBytes(4).toString('hex');
const fresh=()=>crypto.randomBytes(12).toString('hex');
// 这个位置是哪个编号的；有没有过任何一件的记录；记录动过没有
function number(folder){const t=text(path.join(boxOf(folder),NO)).trim();return /^[0-9a-f]{24}$/.test(t)?t:'';}
function setNumber(folder,no){turn++;const b=boxOf(folder);put(path.join(b,NO),no);if(!text(path.join(b,'项目.txt')))put(path.join(b,'项目.txt'),realOf(folder));}
function known(folder){try{return fs.readdirSync(boxOf(folder)).some(n=>n.endsWith('.json')&&ID.test(n.slice(0,-5)));}catch{return false;}}
function stamp(){return userDir()+'|'+turn;}   // 只数这个程序里自己写过几次，不看文件夹的时间：剪辑页自己也往里记别的，不该因此从头再认
// 每个编号上次在哪个位置：换了位置才去翻以前那几处记着的东西
const SEATS='最近在哪.json',seats=()=>{const d=parsed(path.join(userDir(),HOME,SEATS));return d&&typeof d==='object'&&!Array.isArray(d)?d:{};};
function seat(no){return seats()[no]||'';}
function setSeat(no,key){const d=seats();delete d[no];d[no]=key;put(path.join(userDir(),HOME,SEATS),JSON.stringify(Object.fromEntries(Object.entries(d).slice(-2000))));}
// 还没确认的几件。写两份：坏了、丢了一份的，照另一份
// 备份那份还记着是哪份原片的指纹：那一件的文件夹临时不见了（网盘正在同步），出片前那一道照样认得出
const lists=folder=>[WAIT,SPARE].map(n=>parsed(path.join(boxOf(folder),n)));
function pending(folder){const out=new Set();for(const d of lists(folder))for(const x of Array.isArray(d)?d:d&&typeof d==='object'?Object.keys(d):[])if(typeof x==='string'&&ID.test(x))out.add(x);return [...out];}
function pendingFrom(folder){const d=lists(folder)[1];return d&&typeof d==='object'&&!Array.isArray(d)?d:{};}
function setPending(folder,ids,sources={}){const b=boxOf(folder),had=pendingFrom(folder),want=ids.length?[JSON.stringify(ids),JSON.stringify(Object.fromEntries(ids.map(id=>[id,sources[id]||had[id]||''])))]:['',''];
  if([WAIT,SPARE].every((n,i)=>text(path.join(b,n))===want[i]))return;turn++;[WAIT,SPARE].forEach((n,i)=>{const f=path.join(b,n);if(want[i])put(f,want[i]);else fs.rmSync(f,{force:true});});}
// 别的项目占过这个位置：它的记录整个挪到旁边，不删，以后还查得到
function setAside(folder){turn++;fs.renameSync(boxOf(folder),boxOf(folder)+'~'+Date.now().toString(36));}
// 流水：一行一笔 {number, job, no, …}。坏的行跳过。文件没变不重读
let seen={key:'',jobs:new Map(),numbers:new Set()};
function log(){const f=path.join(userDir(),HOME,LOG);let key=f;try{const st=fs.statSync(f);key+='|'+st.size+'|'+st.mtimeMs;}catch{return {jobs:new Map(),numbers:new Set()};}
  if(seen.key===key)return seen;const jobs=new Map(),numbers=new Set();
  for(const l of text(f).split('\n')){let e=null;try{e=JSON.parse(l);}catch{continue;}if(!e||typeof e.job!=='string'||typeof e.state!=='string')continue;if(e.number)numbers.add(e.number);(jobs.get(e.job)||jobs.set(e.job,[]).get(e.job)).push(e);}
  return seen={key,jobs,numbers};}
function addLog(...es){if(!es.length)return;const f=path.join(userDir(),HOME,LOG);fs.mkdirSync(path.dirname(f),{recursive:true});let lead='';   // 几笔一次写完。只看最后一个字：上次写了一半的，另起一行
  try{const h=fs.openSync(f,'r');try{const n=fs.fstatSync(h).size,b=Buffer.alloc(1);if(n&&fs.readSync(h,b,0,1,n-1)&&b[0]!==10)lead='\n';}finally{fs.closeSync(h);}}catch{}
  fs.appendFileSync(f,lead+es.map(e=>JSON.stringify(e)+'\n').join(''));}
// 用户文件夹里的每一个位置：{dir, path 项目在哪, no 编号, ids 有哪几件的记录}。只列名字、读两个小文件，一次三十二个，不占着界面；多了、少了一个位置才重列
let kept={at:'',list:[]};
async function homes(){const top=path.join(userDir(),HOME);let at='';try{at=top+'|'+fs.statSync(top).mtimeMs;}catch{return [];}
  if(kept.at===at)return kept.list;const list=[];let keys=[];try{keys=(await fs.promises.readdir(top,{withFileTypes:true})).filter(d=>d.isDirectory()).map(d=>d.name);}catch{}
  const get=f=>fs.promises.readFile(f,'utf8').then(t=>t.trim(),()=>'');
  for(let i=0;i<keys.length;i+=32)await Promise.all(keys.slice(i,i+32).map(async k=>{const dir=path.join(top,k);let names=[];try{names=await fs.promises.readdir(dir);}catch{return;}
    const ids=names.filter(n=>n.endsWith('.json')&&ID.test(n.slice(0,-5))).map(n=>n.slice(0,-5));if(!ids.length&&!names.includes(NO))return;
    list.push({dir,ids,path:names.includes('项目.txt')?await get(path.join(dir,'项目.txt')):'',no:names.includes(NO)?await get(path.join(dir,NO)):''});}));
  kept={at,list};return list;}
// 搬来的、复制出来的、搬回来的：以前那几个位置上记着的也合过来。原片在哪：这边有的不动，缺的补上；选过「这段用原片」的、成员写过原因的：几份合起来
function carry(folder,from){const read=(dir,n)=>parsed(path.join(dir,n)),here=boxOf(folder),dirs=from.map(h=>h.dir).filter(d=>path.resolve(d)!==path.resolve(here));if(!dirs.length)return;
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b),obj=x=>!!x&&typeof x==='object'&&!Array.isArray(x),join=lists=>{const m=new Map();for(const l of lists)if(Array.isArray(l))for(const x of l)m.set(JSON.stringify(x),x);return [...m.values()];};
  const save=(n,was,now)=>{if(!same(was,now))put(path.join(here,n),JSON.stringify(now));};
  {const n='原片在哪.json',was=read(here,n),now={};for(const d of dirs)if(obj(read(d,n)))for(const [k,v] of Object.entries(read(d,n)))if(!(k in now))now[k]=v;if(Object.keys(now).length)save(n,was,{...now,...(obj(was)?was:{})});}
  {const n='用原片.json',was=read(here,n),all=[was,...dirs.map(d=>read(d,n))];if(all.some(Array.isArray))save(n,was,join(all));}   // 合出来是空的也写：没有这一份，cut/post.cjs 的 rawOk 会当成头一次，把时间线上整集的开关都算成用户选的
  {const n='露着的.json',was=read(here,n),all=[was,...dirs.map(d=>read(d,n))].filter(obj);if(all.length)save(n,was,{shown:join(all.map(x=>x.shown)),said:join(all.map(x=>x.said))});}}
// 换了电脑、查不到原来位置的：先放一份空的「用原片」，时间线上写着整集用原片的就会停下来说，不当成用户选的
function blankRaw(folder){const f=path.join(boxOf(folder),'用原片.json');if(!fs.existsSync(f))put(f,'[]');}
module.exports={blankRaw,stampNo,pendingFrom,seat,setSeat,NAME,HOME,userDir,keyOf,read,write,drop,all,realOf,fresh,number,setNumber,known,stamp,pending,setPending,setAside,log,addLog,homes,carry,_reset:()=>{seen={key:'',jobs:new Map(),numbers:new Set()};kept={at:'',list:[]};}};
