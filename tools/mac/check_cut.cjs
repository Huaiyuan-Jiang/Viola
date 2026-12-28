'use strict';
// 在真的苹果电脑上过一遍剪辑页主进程：造几份小素材，走小图条、波形、代理、透明层、倒放、导出、停止、改名，逐样报过没过。
// 用法（用软件自己的程序当 Node 跑，不开窗口）：
//   ELECTRON_RUN_AS_NODE=1 小薇.app/Contents/MacOS/<主程序> tools/mac/check_cut.cjs 小薇.app/Contents/Resources/app [放成片的文件夹]
// 画字要窗口，这里不查。退出码 0 全过，1 有没过，2 不是苹果电脑。只写自己建的临时文件夹；给了第二个参数，成片抄一份过去好拿出来看
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),{spawnSync}=require('node:child_process');
if(process.platform!=='darwin'){console.log('只在苹果电脑上跑');process.exit(2);}
const ROOT=path.resolve(process.argv[2]||path.join(__dirname,'..','..')),KEEP=process.argv[3]&&path.resolve(process.argv[3]);
process.env.PATH=[path.join(ROOT,'runtime','bin'),process.env.PATH].join(':');
const from=f=>require(path.join(ROOT,'shell',f));
const media=from('cut/media.cjs'),X=from('cut/export.cjs'),reverse=from('cut/reverse.cjs'),M=from('cut/model.js'),ops=from('files/ops.cjs'),play=from('files/play.cjs');
const box=fs.realpathSync.native(fs.mkdtempSync(path.join(os.tmpdir(),'check-cut-'))),dir=path.join(box,'项目 é'),src=path.join(dir,'素材');fs.mkdirSync(src,{recursive:true});
process.env.CREATOR_CUT_ENC_CACHE=path.join(box,'enc.json');media.setCacheDir(path.join(box,'cache'));play.setCacheDir(path.join(box,'cache'));
const ff=(...a)=>{const r=spawnSync(media.ffmpeg(),['-hide_banner','-nostdin','-v','error','-y',...a],{maxBuffer:1<<26});if(r.status!==0)throw Error(String(r.stderr).trim().split('\n').slice(-2).join(' '));return r;};
const probe=(f,...a)=>String(spawnSync(media.ffprobe(),['-v','error',...a,'-of','csv=p=0',f]).stdout).trim();
const frames=f=>Number(probe(f,'-select_streams','v:0','-count_packets','-show_entries','stream=nb_read_packets').split(',')[0]);
const ok=(v,why)=>{if(!v)throw Error(why);};
let bad=0;
async function step(name,fn){const t=Date.now();let say='';try{say=await fn()||'';console.log(`过    ${name}  ${say}  ${((Date.now()-t)/1000).toFixed(1)} 秒`);}catch(e){bad++;console.log(`没过  ${name}  ${String(e&&e.stack||e).slice(0,600)}`);}}

const bars=(s,r,d)=>['-f','lavfi','-i',`testsrc2=s=${s}:r=${r}:d=${d}`],beep=d=>['-f','lavfi','-i',`sine=f=440:d=${d}`];
const doc=(clips,canvas,audio,text)=>M.flatten(M.normalize({format:M.FORMAT,name:'片',canvas,tracks:[{id:'v',kind:'video',main:true,clips},...(audio?[{id:'a',kind:'audio',clips:audio}]:[]),...(text?[{id:'t',kind:'text',name:'字幕',clips:text}]:[])],media:{}}).doc,{posts:[],mediaDur:()=>6});
const send=(d,opts,during,texts=[])=>new Promise((yes,no)=>{let id=null;X.handle('export-start',{doc:d,opts,texts},{folder:dir,editor:true,send:(type,v)=>{if(type==='export-progress'){if(during&&id)during(id,v);return;}yes([type,v]);}}).then(r=>{id=r.id;},no);});
async function film(d,opts,want){const [type,v]=await send(d,{name:'成片',height:1080,fps:30,quality:'standard',format:'mp4',...opts});
  ok(type==='export-done',type+'：'+v.why+' '+v.detail);const f=path.join(dir,v.file),n=frames(f);ok(n===want,`应该 ${want} 帧，实际 ${n} 帧`);
  const color=probe(f,'-select_streams','v:0','-show_entries','stream=codec_name,color_space,color_primaries,color_transfer');ok((color.match(/bt709/g)||[]).length===3,'颜色标签不对：'+color);
  if(KEEP){fs.mkdirSync(KEEP,{recursive:true});fs.copyFileSync(f,path.join(KEEP,(opts.name||'成片')+'_'+path.basename(f)));}
  return `${v.encoder}  ${(fs.statSync(f).size*8/1e6/(n/30)).toFixed(1)} Mbps  ${color}${v.decoder?'  解码 '+v.decoder:''}`;}

(async()=>{
  await step('造素材',()=>{
    ff(...bars('1920x1080',30,6),...beep(6),'-c:v','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','aac',path.join(src,'横.mp4'));
    // 关键帧不从头完整的那种（open gop）：从中间读起时，显卡解码最容易丢帧
    ff(...bars('1280x720',30,6),'-c:v','libx264','-preset','veryfast','-pix_fmt','yuv420p','-x264-params','open-gop=1:keyint=30:bframes=3',path.join(src,'开放.mp4'));
    ff(...bars('1080x1920',30,6),...beep(6),'-c:v','libx265','-preset','ultrafast','-x265-params','log-level=error','-pix_fmt','yuv420p10le','-tag:v','hvc1','-c:a','aac',path.join(src,'竖.mov'));
    ff('-f','lavfi','-i','color=c=red@0.5:s=640x360:r=30:d=2,format=yuva444p10le','-c:v','prores_ks','-profile:v','4444',path.join(src,'透明.mov'));
    ff(...bars('640x360',1,1),'-frames:v','1',path.join(src,'图?.png'));   // 问号在苹果上是正常的文件名
    ff('-f','lavfi','-i','color=c=white:s=200x60:d=1','-frames:v','1',path.join(box,'字.png'));});
  await step('试编码器',async()=>{const p=await X.probe();ok(p.ffmpeg,'没找到 ffmpeg');return `${p.version.slice(0,30)}  ${p.encoders.join('、')||'只有处理器：'+JSON.stringify(X.diagnosis().试过的)}  HDR ${p.hdr}  libx264 ${p.cpu}`;});
  for(const f of ['横.mp4','开放.mp4','竖.mov'])await step('显卡解码和处理器解的逐字节一样：'+f,()=>{const sum=hw=>{const r=ff(...hw,'-ss','2.51','-t','2','-i',path.join(src,f),'-an','-vf','format=yuv420p10le','-f','md5','-');return [String(r.stdout).trim(),String(r.stderr).trim()];};
    const a=sum(['-hwaccel','videotoolbox']),b=sum([]);ok(a[0]===b[0],'不一样 '+a[1].slice(0,200));return a[1].slice(0,120);});
  await step('小图条',async()=>{const r=await media.strip(dir,'素材/竖.mov',{h:48,every:0.5,from:0,to:6});ok(r&&r.count===12,JSON.stringify(r));});
  await step('波形',async()=>{const r=await media.wave(dir,'素材/横.mp4');ok(r&&r.peaks.length>250,'只有 '+(r&&r.peaks.length));});
  await step('预览小片',async()=>{const r=await media.mustProxy(dir,'素材/竖.mov',false,()=>{});ok(r&&r.url,JSON.stringify(r));});
  await step('透明层副本',async()=>{const r=await media.alphaCopy(dir,'素材/透明.mov');ok(r&&r.url,JSON.stringify(r));});
  await step('倒放',async()=>{const r=await reverse.make(dir,{media:'素材/横.mp4',from:1,len:3});const n=frames(path.join(dir,r.file));ok(n>=89&&n<=91,n+' 帧');return r.cpu?'处理器':'显卡';});
  const cv={width:1920,height:1080,fps:30},c=(id,m,start,duration,at,more)=>({id,media:'素材/'+m,start,duration,in:at,...more});
  const mix=text=>doc([c('a','横.mp4',0,2,1),c('b','开放.mp4',2,2,2.5),c('d','竖.mov',4,1.5,2.2,{scale:1.2}),c('e','图?.png',5.5,1.5,0)],cv,[c('s','横.mp4',0,7,0)],text);
  await step('导出 1080p',()=>film(mix(),{},210));
  await step('导出竖版 4K',()=>film(doc([c('a','竖.mov',0,2,1)],{width:2160,height:3840,fps:30}),{name:'竖4K',height:2160},60));
  await step('导出三版',async()=>{const d=mix([{id:'w',text:'字',start:0,duration:7}]);
    const [type,v]=await send(d,{name:'几版',height:1080,fps:30,quality:'standard',format:'mp4',variants:['有字幕','无字幕','预览480']},null,[{id:'w',png:new Uint8Array(fs.readFileSync(path.join(box,'字.png'))),scale:1}]);ok(type==='export-done',type+'：'+v.why+' '+v.detail);ok((v.more||[]).length===2,'只出了 '+(1+(v.more||[]).length)+' 版');});
  await step('只出声音',async()=>{const [type,v]=await send(mix(),{name:'声',quality:'standard',sound:'mp3'});ok(type==='export-done',type+'：'+v.why+' '+v.detail);});
  await step('中途停下，不留东西',async()=>{let asked=0;const long=doc(Array.from({length:20},(_,i)=>c('l'+i,'竖.mov',i*5,5,0.5)),{width:1920,height:1080,fps:30});
    const [type]=await send(long,{name:'停',height:2160,fps:30,quality:'high',format:'mp4'},(id,v)=>{if(!asked&&v.stage==='video'){asked=Date.now();X.handle('export-stop',{id},{});}});
    ok(type==='export-stopped',type);const took=Date.now()-asked,left=fs.readdirSync(path.join(dir,'导出')).filter(n=>n.startsWith('.creator')||n.startsWith('停'));ok(!left.length,'还留着 '+left);
    const alive=String(spawnSync('/usr/bin/pgrep',['-f',dir]).stdout).trim();ok(!alive,'还有进程 '+alive);return took+' 毫秒';});
  await step('改名',()=>{ok(ops.rename(dir,'素材/透明.mov','改过.mov').rel==='素材/改过.mov','名字不对');ok(fs.existsSync(path.join(src,'改过.mov'))&&!fs.existsSync(path.join(src,'透明.mov')),'磁盘上没改');});
  await step('苹果的看图转换（heic）',async()=>{const h=path.join(src,'照片.heic');const r=spawnSync('/usr/bin/sips',['-s','format','heic',path.join(src,fs.readdirSync(src).find(n=>n.endsWith('.png'))),'--out',h]);if(r.status!==0)return '这台造不出 heic，没查';
    let p=await play.plan(dir,'素材/照片.heic',{});for(let i=0;i<100&&/queued|running/.test(p.state);i++){await new Promise(k=>setTimeout(k,100));p=play.state(dir,p.key);}ok(p.state==='done',JSON.stringify(p));});
  media.killAll();fs.rmSync(box,{recursive:true,force:true});console.log(bad?`有 ${bad} 样没过`:'全过');process.exit(bad?1:0);
})();
