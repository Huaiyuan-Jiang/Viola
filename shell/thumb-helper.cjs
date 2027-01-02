// 缩略图辅助进程：没有窗口，只做一件事，用 Windows 自带的缩略图（和资源管理器同一份缓存）给图片、视频取一张小图。
// 这个取法在主进程里是同步的，冷启动一个几 GB 的视频要半秒多，会卡住窗口，所以单独放在这里，一次一个。
// Electron 主进程在 Windows 上读不到管道传进来的标准输入，所以连主进程给的命名管道（CREATOR_THUMB_PIPE）：
// 一行一个请求 {id,file,size}，一行一个回答 {id,png}（base64）或 {id,error}。管道断了就退出。
const {app,nativeImage}=require('electron');
const net=require('node:net');const readline=require('node:readline');
// Windows 解不了的视频（10 位的 H.264）用 ffmpeg 抽一帧兜底，见 thumb-frame.cjs
const {frame,stopAll}=require('./thumb-frame.cjs');const {VIDEO,ext}=require('./thumbs.cjs');
// 不关硬件加速：关了 GPU 进程会改走 CPU 软件渲染（WARP）。这里不画东西，和主程序一样用显卡就行。
if(process.env.CREATOR_THUMB_PROFILE)app.setPath('userData',process.env.CREATOR_THUMB_PROFILE);
app.on('window-all-closed',()=>{});
app.whenReady().then(()=>{
  const pipe=process.env.CREATOR_THUMB_PIPE;if(!pipe)return app.exit(2);
  const sock=net.connect(pipe);sock.setEncoding('utf8');
  const queue=[];let busy=false,ended=false;
  const say=obj=>{if(!sock.destroyed)sock.write(JSON.stringify(obj)+'\n');};
  const quitIfDone=()=>{if(ended&&!busy&&!queue.length)app.exit(0);};
  async function next(){
    if(busy)return;const job=queue.shift();if(!job)return;busy=true;
    let img=null,why='empty';
    const isVideo=VIDEO.has(ext(job.file));
    if(process.platform==='win32'||process.platform==='darwin'){
      try{img=await nativeImage.createThumbnailFromPath(job.file,{width:job.size,height:job.size});}catch(e){why=String(e&&e.message||e).slice(0,200);}
    }
    if((!img||img.isEmpty())&&!isVideo&&process.platform!=='win32'){
      try{
        const raw=nativeImage.createFromPath(job.file);
        if(raw&&!raw.isEmpty()){
          const sz=raw.getSize();
          if(sz.width>0&&sz.height>0){
            const scale=Math.min(1,job.size/Math.max(sz.width,sz.height));
            const width=Math.max(1,Math.round(sz.width*scale)),height=Math.max(1,Math.round(sz.height*scale));
            img=scale<1?raw.resize({width,height}):raw;
          }else img=raw;
        }
      }catch(e){why=String(e&&e.message||e).slice(0,200);}
    }
    try{
      if((!img||img.isEmpty())&&(isVideo||process.platform!=='win32')&&!ended){const png=await frame(job.file,job.size);const got=png&&nativeImage.createFromBuffer(png);if(got&&!got.isEmpty())img=got;}
      if(!img||img.isEmpty())say({id:job.id,error:why});else say({id:job.id,png:img.toPNG().toString('base64')});}
    catch(e){say({id:job.id,error:String(e&&e.message||e).slice(0,200)});}
    finally{busy=false;setImmediate(()=>{next();quitIfDone();});}
  }
  readline.createInterface({input:sock}).on('line',line=>{let job;try{job=JSON.parse(line);}catch{return;}
    if(job&&typeof job.file==='string'&&Number.isInteger(job.id)){queue.push({id:job.id,file:job.file,size:Math.min(256,Math.max(16,job.size|0||64))});next();}});
  const end=()=>{ended=true;queue.length=0;stopAll();quitIfDone();};
  sock.on('close',end);sock.on('error',end);
});
