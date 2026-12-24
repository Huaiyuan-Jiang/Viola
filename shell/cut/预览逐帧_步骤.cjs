// 剪辑页预览逐帧走时，预览停的那一帧和导出取的那一帧一帧不差：node cut/预览自查.cjs <输出文件夹> 预览逐帧_步骤.cjs
// 素材每一帧画着自己的帧号（16 格黑白块，第 i 格亮就是二进制第 i 位是 1），预览和导出都真读画面认帧号，不拿算出来的时刻自己比自己：
// 预览：照剪辑页逐帧走的做法（暂停、定位到「第 k 格 ÷ 时间线帧率」，和 ← → 一样）一格一格走，等画面定下来，读预览这一格画出来的帧号；
// 导出：照导出的算法（export.cjs 的 plan 出的滤镜图，最后一步换成 rgb24）把这一集解码出来，读每一格的帧号。两边逐格比。
// 几种素材：30、60、29.97 帧每秒的 mp4 和 mkv（mkv 的帧时刻只记到毫秒）；几种放法：变速、倒放、不从第 0 帧起、素材帧率和时间线不一样。
// 另外记每一步 video 元素有没有动：时间线这一格要的素材时刻变了、video 却停在上一步的时刻，就是「预览没动」。
// 环境变量 CREATOR_PREVIEW_FRAME_CASES 只跑其中几种（逗号隔开），一个窗口只给 300 秒，全跑要分几次。结果写 预览逐帧.json。
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),{spawnSync}=require('node:child_process');
const X=require('./export.cjs'),M=require('./model.js'),media=require('./media.cjs');
const W=1280,H=320,BLOCK=80;
const DRAW=`geq=lum='if(bitand(floor(N/pow(2\\,floor(X/${BLOCK})))\\,1)\\,235\\,16)':cb=128:cr=128,format=nv12`;
// 名字、素材（文件名、帧率、mp4 还是 mkv、几秒）、时间线帧率、放法（cut add 的参数）、倒放、几步
const CASES=[
  ['mp4_30',['n30.mp4','30','mp4',3],'30',[]],
  ['mkv_30',['n30.mkv','30','mkv',3],'30',[]],
  ['mp4_60',['n60.mp4','60','mp4',3],'60',[]],
  ['mkv_60',['n60.mkv','60','mkv',3],'60',[]],
  ['mp4_2997',['n2997.mp4','30000/1001','mp4',3],'30000/1001',[]],
  ['mkv_2997',['n2997.mkv','30000/1001','mkv',3],'30000/1001',[]],
  ['两倍速_mkv_30',['n30.mkv','30','mkv',3],'30',['speed=2']],
  ['半速_mp4_30',['n30.mp4','30','mp4',3],'30',['speed=0.5']],
  ['从第10帧起_mkv_30',['n30.mkv','30','mkv',3],'30',['--in','10f']],
  ['从0点5秒起_mp4_2997',['n2997.mp4','30000/1001','mp4',3],'30000/1001',['--in','0.5']],
  ['素材2997_时间线30_mkv',['n2997.mkv','30000/1001','mkv',3],'30',[]],
  ['素材60_时间线30_mp4',['n60.mp4','60','mp4',3],'30',[]],
  ['素材30_时间线60_mkv',['n30.mkv','30','mkv',3],'60',[]],
  ['倒放_mp4_30',['n30.mp4','30','mp4',3],'30',[],true],
  ['十分之一速_mp4_30',['n30.mp4','30','mp4',3],'30',['speed=0.1'],false,32],
  ['mp4_120',['n120.mp4','120','mp4',2],'120',[],false,16],   // 一步不到 10 毫秒（原来停着时差 10 毫秒以内不重新定位，预览不动）
];
const rateOf=r=>{const [a,b]=String(r).split('/').map(Number);return a/(b||1);};

// 照导出的算法把这一集解码出来，读每一格的帧号（和 plugins/cut/test_ops.py 的 NODE_RENDER 同一个做法）
async function exportFrames(folder,file,dir){
  const doc=M.normalize(JSON.parse(fs.readFileSync(path.join(folder,file),'utf8'))).doc;const info={};
  for(const t of doc.tracks)for(const c of t.clips)if(c.media&&!info[c.media])info[c.media]=await X.mediaInfo(folder,c.media);
  const flat=M.flatten(doc,{posts:[],mediaDur:rel=>info[rel]?info[rel].duration:0});
  // 倒放的片段换成了倒放副本：副本也要量（和导出一样读得到）
  for(const t of flat.tracks)for(const c of t.clips)if(c.media&&!info[c.media])info[c.media]=await X.mediaInfo(folder,c.media);
  const missing=flat.tracks.flatMap(t=>t.clips).filter(c=>c.media&&!info[c.media]).map(c=>c.media);
  if(missing.length)throw Error('导出这一边读不到素材：'+missing.join('、')+'；片段：'+JSON.stringify(flat.tracks.flatMap(t=>t.clips).map(c=>({media:c.media,in:c.in,freeze:c.freeze,pending:c.pending_reverse}))).slice(0,400));const pl=X.plan(flat,{},info,{});const out=[];fs.mkdirSync(dir,{recursive:true});
  for(const v of pl.video){
    fs.writeFileSync(path.join(dir,v.name+'.txt'),v.script.replace(/,split=2\[vout\]\[bdin\];\n\[bdin\][^\n]*\[bd\]/,'[vout]').replace(/scale=out_color_matrix=bt709:out_range=tv,format=\w+\[vout\]/,'format=rgb24[vout]'));
    const cut=v.args.indexOf('-map');const args=[...v.args.slice(0,cut).filter((a,i,arr)=>a!=='-progress'&&arr[i-1]!=='-progress'&&a!=='-nostats'),'-map','[vout]','-frames:v',String(v.frames),'-f','rawvideo','-pix_fmt','rgb24','-'];
    const r=await media.run(args,{cwd:dir,max:pl.width*pl.height*3*v.frames+16}).promise;if(r.code!==0)throw Error('导出解码没成：'+String(r.last));
    const F=pl.width*pl.height*3,k=pl.width/W;
    if(!(r.out.length>=F*v.frames))throw Error(`导出解码只出了 ${Math.floor(r.out.length/F)} 帧，应该 ${v.frames} 帧`);
    for(let j=0;j<v.frames;j++){let n=0;for(let b=0;b<16;b++)if(r.out[j*F+(Math.round(H/2*k)*pl.width+Math.round((b*BLOCK+BLOCK/2)*k))*3]>128)n|=1<<b;out.push(n);}}
  return out;}

exports.run=async({win,js,wait,step,shot,say,pause,proj})=>{
  const out=process.env.CREATOR_CUT_OUT,EP='第1集',STEPS=12;
  const want=(process.env.CREATOR_PREVIEW_FRAME_CASES||'').split(',').map(s=>s.trim()).filter(Boolean);
  const made={},report=[];
  for(const [name,[file,rate,kind,secs],tlRate,addArgs,reverse,steps] of CASES){
    if(want.length&&!want.includes(name))continue;
    const abs=path.join(proj,'素材',file),rel='素材/'+file;
    if(!made[file]){let ok=false;
      for(const enc of ['h264_nvenc','h264_qsv']){const r=spawnSync('ffmpeg',['-hide_banner','-loglevel','error','-y','-f','lavfi','-i',`color=c=black:s=${W}x${H}:r=${rate}:d=${secs}`,'-vf',DRAW,'-c:v',enc,'-g','30','-an','-f',kind==='mkv'?'matroska':'mp4',abs],{windowsHide:true});
        if(r.status===0&&fs.existsSync(abs)&&fs.statSync(abs).size>1000){ok=true;break;}}
      made[file]=ok;}
    if(!step(name+'：做好素材',made[file]))continue;
    // 主轨换成这一段，画布照时间线帧率
    const doc=JSON.parse(fs.readFileSync(path.join(proj,'时间线',EP+'.json'),'utf8'));
    const ids=doc.tracks.flatMap(t=>(t.clips||[]).map(c=>c.id));
    if(ids.length)await say(['rm',EP,...ids,'--why','换一种放法']);
    const cv=await say(['canvas',EP,'--size',`${W}x${H}`,'--fps',tlRate,'--why','画布']);
    const r=await say(['add',EP,rel,'--at','0',...addArgs,'--why','放法：'+name]);
    if(!step(name+'：放上时间线',cv[1]===0&&r[1]===0,[cv[0].slice(0,120),r[0].slice(0,200)]))continue;
    const cid=(/(c_[0-9a-z]+)/.exec(r[0])||[])[1];
    const shown=await wait(`(()=>{const d=CutPage.state().doc;return !!d&&d.canvas.width===${W}&&d.tracks.some(t=>t.clips.some(c=>c.id===${JSON.stringify(cid)}))})()`,20000);
    if(!step(name+'：剪辑页换上了这一集',shown))continue;
    if(reverse){
      await js(`CutPage.act.select([${JSON.stringify(cid)}]);CutPage.act.reverse()`);
      const rev=await wait(`(()=>{const d=CutPage.state().doc;const c=d&&d.tracks.flatMap(t=>t.clips).find(c=>c.id===${JSON.stringify(cid)});const m=d&&d.media[${JSON.stringify(rel)}];return !!c&&c.reverse&&!!m&&!!m.reversed;})()`,60000);
      await js('CutPage.act.flush&&CutPage.act.flush()');await pause(1500);
      if(!step(name+'：倒放副本做好了',rev))continue;}
    await pause(1500);
    // 导出这一边
    let exp=null;try{exp=await exportFrames(proj,path.join('时间线',EP+'.json'),path.join(out,'导出解码',name));}catch(e){step(name+'：导出解码',false,String(e&&e.message||e).slice(0,300));continue;}
    const fps=rateOf(tlRate);
    // 预览这一边：照逐帧走定位，等播放器和 video 都定下来，读两次一样才算；video 的时刻和上一步一样就再多等，分出「慢」和「没动」
    const probe=`(()=>{const P=CutPage._inner().S.player;const tr=P.doc.tracks.find(t=>t.kind==='video');const cl=tr&&tr.clips.find(c=>c.start<=P.time+1e-6&&P.time<c.start+c.duration-1e-6);const v=cl&&P.pool.get(cl.id);
      const busy=P.waiting()||[...P.pool.values()].some(p=>p.kind==='video'&&(p.el.seeking||p.el.readyState<2))||P.dirty;
      const c=CutPage.act.frame(P.time,${W},${H});const x=c.getContext('2d',{willReadFrequently:true});let n=0;
      for(let b=0;b<16;b++){const d=x.getImageData(b*${BLOCK}+${BLOCK/2},${H/2},1,1).data;if(d[0]>128)n|=1<<b;}
      return {n,busy,ct:v?v.el.currentTime:null};})()`;
    const look=async()=>{for(let i=0;i<60;i++){const a=await js(probe);if(!a.busy){await pause(250);const b=await js(probe);if(!b.busy&&a.n===b.n&&a.ct===b.ct)return b;}await pause(100);}return await js(probe);};
    const rows=[];let lastCt=null;
    const at=async(k,dir)=>{await js(`CutPage.act.seek(${k}/${fps})`);await pause(150);let s=await look();let late=false;
      // 要的时刻变了、video 却还在上一步的时刻：再等最多 3 秒，看是慢还是真没动
      if(lastCt!=null&&s.ct===lastCt&&k>0){for(let i=0;i<30;i++){await pause(100);if((await js(probe)).ct!==lastCt)break;}s=await look();late=s.ct!==lastCt;}   // 最多再等 3 秒（轻读），动了再定下来读一次
      const moved=s.ct!=null&&!(lastCt!=null&&s.ct===lastCt);lastCt=s.ct;   // 找不到 video 也算没动
      rows.push({k,dir,preview:s.n,export:exp[k],currentTime:s.ct,moved,late,busy:s.busy});return s;};
    // 导出这一边先核一下：读出来的帧号不能全一样（解码坏了会全是 0）；原速、同帧率、从第 0 帧起的，第 k 格就是第 k 帧
    const n=steps||STEPS;
    const plain=!addArgs.length&&!reverse&&tlRate===rate;
    const expOk=new Set(exp.slice(0,n)).size>1&&(!plain||exp.slice(0,n).every((f,k)=>f===k));
    if(!step(name+'：导出解码读出的帧号对得上',expOk,exp.slice(0,n)))continue;
    for(let k=0;k<n&&k<exp.length;k++){await at(k,'往前');if(k<4)await shot(`${name}_第${k}格`);}
    for(let k=n-2;k>=n-4&&k>=0;k--)await at(k,'往回');
    // 等不到定下来的那一步也算没过
    const diff=rows.filter(x=>x.preview!==x.export||x.busy),still=rows.filter(x=>!x.moved);
    report.push({name,rows});
    step(`${name}：逐帧 ${rows.length} 步，预览和导出帧号不一样的 ${diff.length} 步`,diff.length===0,diff.slice(0,8).map(x=>[x.dir,x.k,'预览',x.preview,'导出',x.export,x.currentTime]));
    step(`${name}：预览每一步都动了（没动的 ${still.length} 步）`,still.length===0,still.slice(0,6).map(x=>[x.dir,x.k,x.currentTime]));
  }
  fs.writeFileSync(path.join(out,'预览逐帧.json'),JSON.stringify(report,null,1));
};
