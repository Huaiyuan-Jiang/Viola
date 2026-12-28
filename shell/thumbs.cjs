// 文件面板的缩略图（主进程这边）。只给项目文件夹里的图片和视频取，取法在 thumb-helper.cjs 那个没有窗口的辅助进程里，主进程不卡。
// 取到的小图只放内存（最多 max 张，旧的先丢），不写进项目文件夹，也不另外写盘；Windows 自己的缩略图缓存会让第二次很快。
// 辅助进程可以先起好（start()），闲 idleMs 没活就让它退出（idleMs 是 Infinity 时一直留着）；窗口关时 close() 按自己起的那个进程结束它。
const {Worker}=require('node:worker_threads');const {EventEmitter}=require('node:events');const net=require('node:net');const fs=require('node:fs');const path=require('node:path');const crypto=require('node:crypto');
const VIDEO=new Set(['mp4','mov','mkv','avi','webm','m4v','wmv','flv','mts','m2ts','ts','mxf','3gp','mpg','mpeg']);
const IMAGE=new Set(['jpg','jpeg','png','gif','webp','bmp','tif','tiff','heic','heif','avif','jfif']);
const ext=name=>{const m=/\.([^./\\]+)$/.exec(String(name||''));return m?m[1].toLowerCase():'';};
const thumbable=name=>VIDEO.has(ext(name))||IMAGE.has(ext(name));

// 起辅助进程放在一个工作线程里：child_process.spawn 在 Windows 上是同步建进程，放在主线程上会卡住它，卡住时窗口收不到鼠标键盘。
// 挪进工作线程以后，等辅助进程起来的那段里主进程偶尔还是会停一下（起 Electron 子进程时比起别的程序明显），
// 所以 main.cjs 在软件启动时就起好它。工作线程只管起进程、报进程号和退出；结束进程由主线程按这个进程号直接结束（只是自己起的这一个）。
const SPAWNER=`const {workerData:w,parentPort}=require('node:worker_threads');const {spawn}=require('node:child_process');
let c=null;try{c=spawn(w.exe,w.args,{stdio:'ignore',windowsHide:true,env:w.env});}catch(e){parentPort.postMessage({error:String(e)});}
if(c){c.on('spawn',()=>parentPort.postMessage({pid:c.pid}));c.on('error',e=>parentPort.postMessage({error:String(e)}));
  c.on('exit',code=>{parentPort.postMessage({exit:code});parentPort.close();});}`;
class Helper extends EventEmitter{
  constructor(exe,args,env){super();this.pid=null;this.exitCode=null;this.worker=new Worker(SPAWNER,{eval:true,workerData:{exe,args,env}});
    this.worker.on('message',m=>{if(m.pid){this.pid=m.pid;this.emit('spawn');if(this.killWanted)this.kill();}else if(m.error){this.exitCode=-1;this.emit('error',Error(m.error));}else if('exit' in m){this.exitCode=m.exit==null?-1:m.exit;this.emit('exit',m.exit);}});
    this.worker.on('error',e=>{if(this.exitCode===null){this.exitCode=-1;this.emit('error',e);}});
    this.worker.unref();}
  kill(){this.killWanted=true;if(this.pid&&this.exitCode===null){try{process.kill(this.pid);}catch{}}}   // 还没报进程号时，报上来就结束
}

// 页面给的相对路径，落到项目文件夹里的真实文件；出了项目、进了隐藏目录、不是文件、不是图片视频，都不给。
function resolveInside(folder,rel){
  if(!folder||typeof rel!=='string'||!rel||rel.length>400||rel.includes('\0'))return null;
  const parts=rel.replace(/\\/g,'/').split('/').filter(p=>p&&p!=='.');
  if(!parts.length||parts.some(p=>p==='..'||p.startsWith('.')))return null;
  if(!thumbable(parts[parts.length-1]))return null;
  let base,real;try{base=fs.realpathSync.native(folder);real=fs.realpathSync.native(path.join(folder,...parts));}catch{return null;}
  const inside=path.relative(base,real);if(!inside||inside.startsWith('..')||path.isAbsolute(inside))return null;
  let st;try{st=fs.statSync(real);}catch{return null;}if(!st.isFile())return null;
  return {file:real,key:crypto.createHash('sha1').update(real+'|'+st.size+'|'+st.mtimeMs).digest('hex').slice(0,32)};
}

// 苹果：不起辅助进程（.app 里再起一份自己，会把整个软件再开一遍），直接在主进程里叫包里的 ffmpeg 抽一张小图，它在别的进程里算，窗口不卡。
// 系统自带的缩略图认不出 mkv、webm，会给一张文件图标，还会把画面拉成方的，所以只在 ffmpeg 读不了的图片（部分 HEIC）上用它兜底。同时最多三个
const mac={now:0,line:[]};
async function macThumb(file,size){
  if(mac.now>=3)await new Promise(ok=>mac.line.push(ok));
  mac.now++;
  try{const video=VIDEO.has(ext(file)),png=await require('./thumb-frame.cjs').frame(file,size,{still:!video});if(png||video)return png;
    let t;const img=await Promise.race([require('electron').nativeImage.createThumbnailFromPath(file,{width:size,height:size}),new Promise(ok=>{t=setTimeout(()=>ok(null),6000);})]).finally(()=>clearTimeout(t));
    return img&&!img.isEmpty()?img.toPNG():null;}
  catch{return null;}
  finally{mac.now--;const next=mac.line.shift();if(next)next();}
}

class Thumbs{
  constructor({exe=process.execPath,helper=path.join(__dirname,'thumb-helper.cjs'),flags=[],profile,size=64,max=400,timeoutMs=15000,idleMs=60000}={}){
    Object.assign(this,{exe,flags,helper,profile,size,max,timeoutMs,idleMs});
    this.cache=new Map();this.waiting=new Map();this.inflight=new Map();this.child=null;this.link=null;this.nextId=1;this.idleTimer=null;this.closed=false;this.started=0;
  }
  // 要一张图：给回可以放进 <img> 的地址，取不到就是 null（同一个文件没改过就不再试）。
  // size：要多大（16 到 256，不给就是文件栏用的默认大小）。资源管理器的大窗口要大一点的（256）；不同大小分开记
  async get(folder,rel,size){
    const hit=resolveInside(folder,rel);if(!hit)return null;
    const px=Number.isInteger(size)&&size!==this.size?Math.min(256,Math.max(16,size)):this.size;if(px!==this.size)hit.key=crypto.createHash('sha1').update(hit.key+'|'+px).digest('hex').slice(0,32);
    if(this.cache.has(hit.key)){const v=this.cache.get(hit.key);this.cache.delete(hit.key);this.cache.set(hit.key,v);return v?'creator-thumb://t/'+hit.key:null;}
    if(!this.inflight.has(hit.key))this.inflight.set(hit.key,this.ask(hit.file,px).then(png=>{this.remember(hit.key,png);return png;}).finally(()=>this.inflight.delete(hit.key)));
    return (await this.inflight.get(hit.key))?'creator-thumb://t/'+hit.key:null;
  }
  remember(key,png){this.cache.set(key,png||false);while(this.cache.size>this.max)this.cache.delete(this.cache.keys().next().value);}
  // 协议那边按地址里的名字拿图；只认缓存里有的。
  png(key){const v=/^[0-9a-f]{32}$/.test(key)?this.cache.get(key):null;return v||null;}
  helperPid(){return this.child&&this.child.exitCode===null&&this.child.pid?this.child.pid:null;}
  // 起辅助进程：先开一个只有这次用的命名管道，辅助进程连上来以后请求和回答都走它。
  start(){
    if(this.link)return this.link;
    if(process.platform==='darwin')return this.link=Promise.resolve(null);   // 不用辅助进程，见 macThumb
    const name=String.raw`\\.\pipe\creator-thumb-`+process.pid+'-'+crypto.randomBytes(8).toString('hex');
    const server=net.createServer();let child=null;
    this.link=new Promise((ready,failed)=>{
      server.once('connection',sock=>{server.close();sock.setEncoding('utf8');let buf='';
        sock.on('data',d=>{buf+=d;let i;while((i=buf.indexOf('\n'))>=0){const line=buf.slice(0,i);buf=buf.slice(i+1);let m;try{m=JSON.parse(line);}catch{continue;}
          const w=this.waiting.get(m.id);if(!w)continue;this.waiting.delete(m.id);clearTimeout(w.timer);w.done(m.png?Buffer.from(m.png,'base64'):null);}this.idle();});
        sock.on('error',()=>{});ready(sock);});
      server.on('error',failed);
      server.listen(name,()=>{const env={...process.env,CREATOR_THUMB_PROFILE:this.profile||'',CREATOR_THUMB_PIPE:name};delete env.ELECTRON_RUN_AS_NODE;
        child=new Helper(this.exe,[...this.flags,this.helper],env);this.child=child;this.started++;
        child.on('error',e=>{server.close();failed(e);});
        child.on('exit',()=>{server.close();if(this.child===child){this.child=null;this.link=null;}
          for(const [id,w] of this.waiting){this.waiting.delete(id);clearTimeout(w.timer);w.done(null);}failed(Error('缩略图辅助进程退出了'));});});
    });
    this.link.catch(()=>{});
    return this.link;
  }
  async ask(file,size){
    if(this.closed)return null;
    if(process.platform==='darwin')return macThumb(file,size||this.size);
    clearTimeout(this.idleTimer);this.idleTimer=null;
    let sock;try{sock=await this.start();}catch{return null;}
    const id=this.nextId++;
    return new Promise(done=>{const timer=setTimeout(()=>{if(this.waiting.delete(id))done(null);},this.timeoutMs);
      this.waiting.set(id,{done,timer});sock.write(JSON.stringify({id,file,size:size||this.size})+'\n');});
  }
  // 手上没有活了，过一会儿让它自己退出（断开管道）。
  idle(){if(this.waiting.size||!this.link||!Number.isFinite(this.idleMs))return;clearTimeout(this.idleTimer);const link=this.link;
    this.idleTimer=setTimeout(()=>{if(this.link===link&&!this.waiting.size)link.then(sock=>sock.end(),()=>{});},this.idleMs);}
  // 窗口关时调：只结束自己起的那一个辅助进程（手上有它的句柄），不按名字找。
  close(){this.closed=true;clearTimeout(this.idleTimer);if(process.platform==='darwin')require('./thumb-frame.cjs').stopAll();const child=this.child;this.child=null;this.link=null;
    if(child&&child.exitCode===null){try{child.kill();}catch{}}
    for(const [,w] of this.waiting){clearTimeout(w.timer);w.done(null);}this.waiting.clear();}
}
module.exports={Thumbs,resolveInside,thumbable,ext,VIDEO,IMAGE};
