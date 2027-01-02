// 白模预演页的主进程入口：main.cjs 只调一次 register()。页面经 window.creator.previs(操作, 参数) 调到这里。
// 只读写项目文件夹里 白模/ 这一层的 .json（场景文件，格式见 plugins/previs/场景格式.md），外加只读插件自带的预设库。
// 每个操作都带页面当时的项目文件夹，和现在打开的不一样就不做。存盘一次只做一件；存之前比对磁盘上那份是不是页面上次读到的，不是就不盖，把磁盘那份交回页面去合并。
const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const inside=require('../inside.cjs');
const DIR='白模';const MAX=4*1024*1024;const PRESET_MAX=2*1024*1024;
// 场景名就是文件名：不许空、不许太长、不许文件名里不能有的符号、不许点开头、前后不许有空格
const nameOk=n=>typeof n==='string'&&n.length>0&&n.length<=60&&!/[\\/:*?"<>|\x00-\x1f]/.test(n)&&!n.startsWith('.')&&n.trim()===n&&!/[. ]$/.test(n)
  &&!/^(con|prn|aux|nul|com\d|lpt\d)$/i.test(n);
const rel=n=>DIR+'/'+n+'.json';
const hash=t=>crypto.createHash('sha1').update(t,'utf8').digest('hex');
// 预设库：插件 previs 自带的那份。打成单个程序时插件文件夹和 shell 并排
const PRESETS=[path.join(__dirname,'..','..','plugins','previs','presets.json')];
function presets(){for(const f of PRESETS){let fd;try{fd=fs.openSync(f,'r');}catch{continue;}
  try{const st=fs.fstatSync(fd);if(!st.isFile()||st.size>PRESET_MAX)return null;const b=Buffer.alloc(st.size);fs.readSync(fd,b,0,st.size,0);return b.toString('utf8');}catch{return null;}finally{fs.closeSync(fd);}}
  return null;}
function list(f){const out=[];for(const d of inside.list(f,DIR)){if(!d.file||!/\.json$/i.test(d.name))continue;const name=d.name.slice(0,-5);if(!nameOk(name))continue;
  const st=inside.stat(f,rel(name));if(!st)continue;out.push({name,size:st.st.size,mtime:st.st.mtimeMs});if(out.length>=500)break;}
  return out.sort((a,b)=>b.mtime-a.mtime);}
function open(f,name){if(!nameOk(name))throw Error('这一场的名字不对。');const r=inside.readCapped(f,rel(name),MAX);if(!r)return {gone:true};if(r.big)return {big:true};
  const st=inside.stat(f,rel(name));return {text:r.text,hash:hash(r.text),mtime:st?st.st.mtimeMs:0,size:st?st.st.size:0};}
// 页面每秒来看一眼：只给大小和改动时间，变了页面再来 open
function peek(f,name){if(!nameOk(name))return null;const st=inside.stat(f,rel(name));return st?{mtime:st.st.mtimeMs,size:st.st.size}:{gone:true};}
// 与插件的 editing 共用规则。一次改名放入整把锁，别让别人看见刚建的空目录。
function release(lock,marker){
  const st=fs.lstatSync(lock);
  if(!st.isDirectory()||st.isSymbolicLink())return;
  if(marker)fs.unlinkSync(path.join(lock,marker));
  fs.rmdirSync(lock);
}
function recover(lock){
  try{
    const dir=fs.lstatSync(lock);
    if(!dir.isDirectory()||dir.isSymbolicLink())return;
    const names=fs.readdirSync(lock);
    if(!names.length)return release(lock);
    if(names.length!==1)return;
    const match=/^owner-([1-9][0-9]{0,9})-[0-9a-f]{32}$/.exec(names[0]);
    if(!match||Number(match[1])>0xffffffff)return;
    const st=fs.lstatSync(path.join(lock,names[0]));
    if(!st.isFile()||st.isSymbolicLink()||st.size)return;
    try{process.kill(Number(match[1]),0);}
    catch(e){if(e.code==='ESRCH')release(lock,names[0]);}
  }catch{} // 没查清、别人已经收走，或文件仍被占用，都不强删。
}
// 只重试本进程上次没删掉的那枚标记。下一位写入者的标记不可能相同。
const unfinished=new Map();
// 对方刚放手、正要读或正在换文件的那一瞬间，Windows 也回「不允许」。先等一小会儿再试
const BUSY=new Set(['EPERM','EACCES','EBUSY']),PAUSES=[10,30,60,100];
const nap=ms=>Atomics.wait(new Int32Array(new SharedArrayBuffer(4)),0,0,ms);
const readOnly=file=>{try{fs.accessSync(file,fs.constants.W_OK);return false;}catch(e){return e.code!=='ENOENT';}};
// 再等也不会好的：文件夹或文件不让写。和「有人正在保存」分开说
const NOT_ALLOWED=new Set(['EPERM','EACCES','EROFS']);
const denied=(what,file)=>Object.assign(Error((file?what+'的文件不让写入，没有存上。':'项目的文件夹不让写入，'+what+'没有存上。')+'可能设成了只读，或者这个电脑账户没有权限。'),{code:'EPERM'});
const cannotOpen=file=>{try{fs.closeSync(fs.openSync(file,'r+'));return false;}catch(e){return NOT_ALLOWED.has(e.code);}};
function withLock(file,what,write){
  const dir=path.dirname(file),lock=file+'.saving';
  let stage;
  try{fs.mkdirSync(dir,{recursive:true});stage=fs.mkdtempSync(path.join(dir,'.saving-'));}
  catch(e){throw NOT_ALLOWED.has(e.code)?denied(what):e;}
  const marker='owner-'+process.pid+'-'+crypto.randomBytes(16).toString('hex');
  const busy=()=>Error('有人正在保存'+what+'，请稍后重试。');
  let acquired=false;
  try{
    fs.writeFileSync(path.join(stage,marker),'',{flag:'wx'});
    for(let held=0,missed=0;;){
      try{fs.renameSync(stage,lock);acquired=true;break;}
      catch(e){
        if(!fs.existsSync(lock)){
          if(!BUSY.has(e.code))throw e;
          if(missed>=PAUSES.length){   // 换个别的名字也不行，就不是撞上了，是这个文件夹能建不能改
            try{fs.renameSync(stage,stage+'x');stage+='x';}catch(x){if(NOT_ALLOWED.has(x.code))throw denied(what);}
            throw busy();
          }
          nap(PAUSES[missed++]);continue;
        }
        if(held++)throw busy();
        const previous=unfinished.get(lock);
        if(previous)try{release(lock,previous);}catch{}
        recover(lock);
      }
    }
    unfinished.delete(lock);
    for(let i=0;;i++)try{return write();}catch(e){
      if(!BUSY.has(e.code))throw e;
      if(readOnly(file))throw denied(what,true);
      if(i>=PAUSES.length)throw cannotOpen(file)?denied(what,true):busy();
      nap(PAUSES[i]);
    }
  }finally{
    try{release(acquired?lock:stage,marker);}
    catch{if(acquired)unfinished.set(lock,marker);}
  }
}
// 存：text 是整份场景；base 是页面上次读到（或存下）的那份的 hash，新建时是 null。磁盘上那份已经变了就不写，把它交回去
function save(f,o){const name=String(o.name||'');if(!nameOk(name))throw Error('这一场的名字不对。');
  const text=typeof o.text==='string'?o.text:'';if(!text||Buffer.byteLength(text)>MAX)throw Error('这一场太大了，没有存。');
  let doc;try{doc=JSON.parse(text);}catch{throw Error('软件出了问题，这一步没做成：\x1e存的内容坏了。');}
  if(!doc||typeof doc!=='object'||Array.isArray(doc)||doc.format!=='creator-previs')throw Error('软件出了问题，这一步没做成：\x1e存的内容不是场景。');
  return withLock(inside.target(f,rel(name)),'这个场景',()=>saveLocked(f,name,o,text));}
function saveLocked(f,name,o,text){
  const cur=inside.readCapped(f,rel(name),MAX);
  if(cur&&cur.big)return {conflict:true,big:true};
  if(cur&&o.base!==hash(cur.text))return {conflict:true,text:cur.text,hash:hash(cur.text)};
  if(!cur&&o.base)return {conflict:true,gone:true};
  inside.write(f,rel(name),text);
  let st;try{st=inside.stat(f,rel(name));}catch{} // 文件已经换好，时间戳可以等下次再读。
  return {hash:hash(text),mtime:st?st.st.mtimeMs:0,size:st?st.st.size:0};}
// ---- 改名、删除（删除是挪进 白模/已删除/，能找回来） ----
function rename(f,name,to){if(!nameOk(name)||!nameOk(to))throw Error('这一场的名字不对。');if(name===to)return {ok:true};
  const src=inside.find(f,rel(name));if(!src)return {gone:true};if(inside.find(f,rel(to)))return {exists:true};
  const dst=inside.target(f,rel(to));fs.renameSync(src.abs,dst);return {ok:true};}
function remove(f,name){if(!nameOk(name))throw Error('这一场的名字不对。');const src=inside.find(f,rel(name));if(!src)return {gone:true};
  const d=new Date(),pad=n=>String(n).padStart(2,'0');const stamp=d.getFullYear()+pad(d.getMonth()+1)+pad(d.getDate())+'_'+pad(d.getHours())+pad(d.getMinutes())+pad(d.getSeconds());
  const to=inside.target(f,DIR+'/已删除/'+name+'_'+stamp+'.json');fs.mkdirSync(path.dirname(to),{recursive:true});
  const real=inside.find(f,DIR+'/已删除');if(!real)throw Error('这个路径不在项目文件夹里，没有读写它。');fs.renameSync(src.abs,path.join(real.abs,path.basename(to)));return {ok:true};}
// ---- 这个项目自己的道具库：白模/道具库/道具库.json（子文件夹里，不会被当成一场） ----
const MINE=DIR+'/道具库/道具库.json';
function mine(f){const r=inside.readCapped(f,MINE,MAX);if(!r)return {text:null,hash:null};if(r.big)return {big:true};return {text:r.text,hash:hash(r.text)};}
function mineSave(f,o){const text=typeof o.text==='string'?o.text:'';if(!text||Buffer.byteLength(text)>MAX)throw Error('道具库太大了，没有存。');
  let doc;try{doc=JSON.parse(text);}catch{throw Error('软件出了问题，这一步没做成：\x1e存的内容坏了。');}if(!doc||doc.format!=='creator-previs-props')throw Error('软件出了问题，这一步没做成：\x1e存的内容不是道具库。');
  return withLock(inside.target(f,MINE),'道具库',()=>mineSaveLocked(f,o,text));}
function mineSaveLocked(f,o,text){
  const cur=inside.readCapped(f,MINE,MAX);if(cur&&cur.big)return {conflict:true};if(cur&&o.base!==hash(cur.text))return {conflict:true,text:cur.text,hash:hash(cur.text)};if(!cur&&o.base)return {conflict:true,text:null,hash:null};
  inside.write(f,MINE,text);return {hash:hash(text)};}
// ---- 出成品：调插件 previs 的 look（联系表）和 film（预演小片），在这台电脑上算，不联网 ----
// 起一个 Python 只做这一件：照核心给成员跑插件的同一条路（core/for_model/kit.py 的 run_plugin），以用户的身份（seat=user）。插件自己只读写项目里面
const ROOT=path.join(__dirname,'..','..');
// 插件出成品时用 emit 报阶段（progress，phase 是 prepare、render、write、join、done、failed、stopped、running，shot 从 1 起，total 是镜数）：每条一行 JSON，最后一行是结果
const RUNNER='import sys,json\nsys.path.insert(0,sys.argv[1])\nfrom core.for_model.kit import run_plugin\ndef emit(kind,**kw):\n    try:\n        sys.stdout.write(json.dumps({"emit":kind,**kw},ensure_ascii=True,default=str)+"\\n");sys.stdout.flush()\n    except Exception:\n        pass\nout,code=run_plugin("previs",[sys.argv[2],sys.argv[3]],{"work":sys.argv[4],"seat":"user","emit":emit})\nsys.stdout.write(json.dumps({"code":code,"text":str(out)[-4000:]},ensure_ascii=True))\n';
const OUTDIR=name=>DIR+'/出图/'+name;
function films(f,name){return inside.list(f,OUTDIR(name)).filter(d=>d.file&&/^预演_v\d+\.mp4$/.test(d.name)).map(d=>d.name);}
function stamp(f,r){const s=inside.stat(f,r);return s?s.st.mtimeMs:0;}
function render(f,name,kind,job,python){if(!nameOk(name))throw Error('这一场的名字不对。');if(kind!=='look'&&kind!=='film')throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  const {spawn}=require('node:child_process');const before=new Set(kind==='film'?films(f,name):[]);const sheetBefore=stamp(f,OUTDIR(name)+'/联系表.png');
  const once=()=>new Promise((resolve,reject)=>{const env={...process.env,PYTHONIOENCODING:'utf-8',PYTHONDONTWRITEBYTECODE:'1'};
    const child=spawn(python,['-B','-c',RUNNER,ROOT,kind,name,f],{cwd:ROOT,env,windowsHide:true,stdio:['ignore','pipe','pipe']});job.child=child;let out='',err='';
    const timer=setTimeout(()=>{try{child.kill();}catch{}},150000);
    // 一行一行读：进度行更新 job.progress，带 code 的那一行是结果，单独留着（不从截过的整段里找，进度多了也不会把结果截掉）
    let buf='',result=null;child.stdout.on('data',d=>{if(out.length<4000)out+=d;buf+=d;let i;while((i=buf.indexOf('\n'))>=0){const line=buf.slice(0,i);buf=buf.slice(i+1);take(line);}if(buf.length>200000)buf='';});
    const take=line=>{let m=null;try{m=JSON.parse(line);}catch{}if(!m||typeof m!=='object')return;
      if(m.emit==='progress'){const ph=String(m.phase||'').slice(0,20);job.progress={phase:ph,shot:Number.isInteger(m.shot)?m.shot:0,total:Number.isInteger(m.total)?m.total:0};}else if(Number.isInteger(m.code))result=m;};
    child.stderr.on('data',d=>{if(err.length<20000)err+=d;});
    child.on('error',e=>{clearTimeout(timer);reject(e);});
    child.on('close',()=>{clearTimeout(timer);job.child=null;if(buf)take(buf);if(job.stopped)return resolve({stopped:true});
      if(!result){const e=Error('出成品没成。');e.detail='没收到结果：'+(err||out).slice(-2000);return reject(e);}resolve(result);});});
  // 只跑一遍（75 是这次超时退出、可以续做，交给用户再点；返回 0 却没有新文件也算没做成）
  return (async()=>{const r=await once();if(r.stopped)return {stopped:true};if(r.code===74)return {running:true,other:true};   // 74：同一场另有一件在出，不再发起
    if(r.code!==0){const e=Error('出成品没成。');e.detail=r.text;e.code=r.code;e.busy=r.code===75||/^\[忙\]|很忙/.test(String(r.text||''));throw e;}
    if(kind==='look'){const t=stamp(f,OUTDIR(name)+'/联系表.png');if(t&&t!==sheetBefore)return {file:OUTDIR(name)+'/联系表.png'};throw Object.assign(Error('出成品没成。'),{detail:r.text});}
    const fresh=films(f,name).filter(n=>!before.has(n));if(fresh.length)return {file:OUTDIR(name)+'/'+fresh.sort((a,b)=>Number(b.match(/\d+/)[0])-Number(a.match(/\d+/)[0]))[0]};
    throw Object.assign(Error('出成品没成。'),{detail:'返回成功但没有新的小片：'+String(r.text||'').slice(-500)});})();}
// 出好的图交给页面看：只给 白模/出图/<一层>/ 下的 png、jpg，最大 12 MB
const OUTFILE=/^白模\/出图\/[^/\\]{1,80}\/[^/\\]{1,120}\.(png|jpg|jpeg|mp4)$/i;
function output(f,r){if(typeof r!=='string'||!OUTFILE.test(r)||!/\.(png|jpe?g)$/i.test(r)||!inside.parts(r))throw Error('这个路径不在项目文件夹里，没有读写它。');
  const hit=inside.find(f,r);if(!hit)return null;const st=fs.statSync(hit.abs);if(st.size>12*1024*1024)return {big:true};return {bytes:new Uint8Array(fs.readFileSync(hit.abs)),type:/png$/i.test(r)?'image/png':'image/jpeg'};}
// ---- 导入的模型：只放 白模/模型/ 这一层的 .obj、.glb，最大 20 MB ----
const MODEL_MAX=20*1024*1024;const MODEL_RE=/^白模\/模型\/(?!\.)[^/\\\x00-\x1f]{1,120}\.(obj|glb)$/i;
function model(f,r){if(typeof r!=='string'||!MODEL_RE.test(r)||!inside.parts(r))throw Error('这个路径不在项目文件夹里，没有读写它。');const hit=inside.find(f,r);if(!hit)return null;
  const st=fs.statSync(hit.abs);if(!st.isFile())return null;if(st.size>MODEL_MAX)return {big:true,mtime:st.mtimeMs};return {bytes:new Uint8Array(fs.readFileSync(hit.abs)),mtime:st.mtimeMs};}
// 用户选的或拖进来的模型文件（页面读好字节交过来）：复制进 白模/模型/，名字只留文件名、去掉不能用的符号，重名接 _2、_3
function modelImport(f,o){const raw=String(o.name||'').split(/[\\/]/).pop();const m=/^(.*)\.(obj|glb)$/i.exec(raw);if(!m)return {bad:true};
  const base=m[1].replace(/[\\/:*?"<>|\x00-\x1f]/g,'').replace(/^[.\s]+|[.\s]+$/g,'').slice(0,100)||'model';const ext=m[2].toLowerCase();
  const bytes=o.bytes instanceof Uint8Array?o.bytes:null;if(!bytes||!bytes.length)return {bad:true};if(bytes.length>MODEL_MAX)return {big:true};
  let name=base+'.'+ext;for(let i=2;inside.find(f,DIR+'/模型/'+name)&&i<1000;i++)name=base+'_'+i+'.'+ext;
  const r=DIR+'/模型/'+name;if(!MODEL_RE.test(r))return {bad:true};inside.write(f,r,Buffer.from(bytes.buffer,bytes.byteOffset,bytes.length));return {rel:r};}
// 插件 previs 以用户身份跑时的返回码：页面按原因说一句话，底层的错只进日志
const FAIL_REASON={65:'no_shots',69:'tools',70:'encode',73:'write'};
function register({onProject,python,openPath,reveal}){
  let chain=Promise.resolve();const serial=fn=>{const job=chain.then(fn);chain=job.catch(()=>{});return job;};
  const jobs=new Map();   // 项目文件夹 → 正在出的那一件（一个项目同时只出一件）
  onProject(async(f,op,o)=>{
    o=o&&typeof o==='object'?o:{};
    if(o.folder!==f)throw Error('项目已经换了，回到那个项目再看白模。');
    if(op==='list')return list(f);
    if(op==='open')return open(f,String(o.name||''));
    if(op==='peek')return peek(f,String(o.name||''));
    if(op==='save')return serial(()=>save(f,o));
    if(op==='presets')return presets();
    if(op==='rename')return serial(()=>rename(f,String(o.name||''),String(o.to||'')));
    if(op==='delete')return serial(()=>remove(f,String(o.name||'')));
    if(op==='mine')return mine(f);
    if(op==='mine-save')return serial(()=>mineSave(f,o));
    if(op==='render'){if(o.base&&open(f,o.name).hash!==o.base)return {failed:true};if(jobs.has(f))return {running:true};const job={child:null,stopped:false};jobs.set(f,job);
      try{return await render(f,String(o.name||''),String(o.kind||''),job,python||require('../python-bin.cjs').resolvePython());}
      catch(e){console.error('白模出成品没成：',e&&e.detail||e);return {failed:true,busy:!!(e&&e.busy),reason:e&&FAIL_REASON[e.code]||null};}finally{jobs.delete(f);}}
    // 在系统的文件夹窗口里把做好的图或小片选中给用户看（只认 白模/出图/ 下的）
    if(op==='reveal'){const r=String(o.rel||'');if(!OUTFILE.test(r)||!inside.parts(r))throw Error('这个路径不在项目文件夹里，没有读写它。');const hit=inside.find(f,r);if(!hit)return {gone:true};
      if(reveal)reveal(hit.abs);else require('electron').shell.showItemInFolder(hit.abs);return {ok:true};}
    if(op==='render-status'){const job=jobs.get(f);return job?{running:true,progress:job.progress||null}:{running:false};}
    if(op==='render-stop'){const job=jobs.get(f);if(job){job.stopped=true;if(job.child)try{job.child.kill();}catch{}}return {ok:true};}
    if(op==='output')return output(f,String(o.rel||''));
    if(op==='model-times'&&Array.isArray(o.files))return o.files.slice(0,2000).map(r=>{
      if(typeof r!=='string'||!MODEL_RE.test(r)||!inside.parts(r))return null;
      return inside.stat(f,r)?.st.mtimeMs??null;
    });
    if(op==='model')return model(f,String(o.rel||''));
    if(op==='model-import')return serial(()=>modelImport(f,o));
    if(op==='open-output'){const r=String(o.rel||'');if(!OUTFILE.test(r)||!inside.parts(r))throw Error('这个路径不在项目文件夹里，没有读写它。');const hit=inside.find(f,r);if(!hit)return {gone:true};
      const opener=openPath||(p=>{const {shell}=require('electron');return shell.openPath(p);});const err=await opener(hit.abs);if(err)throw Error(String(err));return {ok:true};}
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
  return {close(){for(const job of jobs.values()){job.stopped=true;if(job.child)try{job.child.kill();}catch{}}}};
}
module.exports={register,nameOk,hash,DIR,MAX,_test:{list,open,peek,save,presets,PRESETS,rename,remove,mine,mineSave,render,output,films,model,modelImport,MODEL_MAX}};
