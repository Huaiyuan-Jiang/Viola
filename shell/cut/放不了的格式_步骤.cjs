// 播放器放不了的格式会自己转一份小片换上：CREATOR_PREVIEW_SOFT=1 CREATOR_PREVIEW_SRC=<素材文件夹> node cut/预览自查.cjs <输出文件夹> 放不了的格式_步骤.cjs
// CREATOR_PREVIEW_SOFT=1 当成没有显卡解码的电脑（HEVC 只剩声音没有画面）；不设就是照这台电脑原来的样子。素材文件夹里每个视频放上时间线一次：
// 名字带「坏」「不见了」「外链」的要写明为什么放不出，别的都要出画面；真读画布认颜色，不看内部状态。等的时候要看得到正在准备预览。
const fs=require('node:fs'),path=require('node:path');
exports.run=async({win,js,wait,step,shot,say,pause,proj})=>{
  const EP='第1集',from=process.env.CREATOR_PREVIEW_SRC,report=[];
  // 画布取一格小图：平均红绿蓝、最亮减最暗（纯黑、纯色底都是 0 上下）
  const look=()=>js(`(()=>{const s=document.querySelector('.cut-stage canvas'),c=document.createElement('canvas');c.width=64;c.height=36;const g=c.getContext('2d');g.drawImage(s,0,0,64,36);const d=g.getImageData(0,0,64,36).data,m=[0,0,0];let hi=0,lo=255;for(let i=0;i<d.length;i+=4)for(let k=0;k<3;k++){m[k]+=d[i+k]/2304;hi=Math.max(hi,d[i+k]);lo=Math.min(lo,d[i+k]);}return {mean:m.map(Math.round),spread:hi-lo,note:(document.querySelector('.ct-clip .ct-note')||{}).textContent||''};})()`);
  for(const f of fs.readdirSync(from))(f.includes('硬链接')?fs.linkSync:fs.copyFileSync)(path.join(from,f),path.join(proj,'素材',f));   // 名字带「硬链接」的放成硬链接（项目外还有一个名字、没登记过）
  for(const f of fs.readdirSync(from).sort()){
    const doc=JSON.parse(fs.readFileSync(path.join(proj,'时间线',EP+'.json'),'utf8')),ids=doc.tracks.flatMap(t=>(t.clips||[]).map(c=>c.id));
    if(ids.length)await say(['rm',EP,...ids,'--why','换一份素材']);
    // 名字带「双击」的照人的做法从素材栏双击放进去，别的发 cut add
    if(f.includes('双击')){const first=await say(['add',EP,'素材/'+f,'--at','0','--why','让素材栏看到它']);await pause(1500);await say(['rm',EP,(/(c_[0-9a-z]+)/.exec(first[0])||[])[1],'--why','改用双击']);const card=`document.querySelector('.cut-card[data-rel="素材/${f}"]')`;if(!step(f+'：素材栏里有它',await wait('!!'+card,20000)))continue;await js(card+`.dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))`);
      const at=await wait(`CutPage.state().doc.tracks.some(t=>t.clips.some(c=>c.media===${JSON.stringify('素材/'+f)}&&c.duration>3))`,20000);if(!step(f+'：双击放上时间线，长度对',at))continue;}
    else{const r=await say(['add',EP,'素材/'+f,'--at','0','--why','放上 '+f]);if(!step(f+'：放上时间线',r[1]===0,r[0].slice(0,200)))continue;}
    // 名字带「不见了」的放上时间线就从项目里拿走，看到说明以后放回来；带「外链」的换成指到项目外面的符号链接
    const at=path.join(proj,'素材',f),lost=f.includes('不见了')?/找不到/:f.includes('外链')?/不读项目外/:f.includes('坏')?/预览不了/:null;
    if(f.includes('不见了')||f.includes('外链'))fs.unlinkSync(at);if(f.includes('外链'))fs.symlinkSync(path.join(from,f),at,'file');
    // 剪辑页真换上了这一份才往下看：双击以后再发命令，页面会停在「两边都改了」，画面还是上一份的
    if(!step(f+'：剪辑页换上了它',await wait(`(()=>{const c=CutPage.state().doc.tracks.filter(t=>t.kind==='video').flatMap(t=>t.clips);return c.length>0&&c.every(c=>c.media===${JSON.stringify('素材/'+f)});})()`,20000)))continue;
    const t0=Date.now(),seen=new Set();let v=null,done=false;
    while(Date.now()-t0<(f.startsWith('long')?200000:90000)){v=await look();if(v.note&&!seen.has(v.note)){seen.add(v.note);await shot(f+'_'+(seen.size));}
      done=lost?lost.test(v.note):!v.note&&v.spread>120&&v.mean.every(x=>x>60);if(done)break;await pause(150);}
    await pause(300);v=await look();await shot(f);
    const box=path.join(process.env.CREATOR_CHECK_DIR,'electron-profile','cut-proxy'),made=fs.existsSync(box)?fs.readdirSync(box).length:0;   // 一共转过几份小片
    step(f+(lost?'：写明为什么放不出':'：画面出来了'),done,{秒:+((Date.now()-t0)/1000).toFixed(1),角标:[...seen],小片:made,...v});report.push([f,done,[...seen],v]);
    if(f.includes('不见了')){fs.copyFileSync(path.join(from,f),at);const t1=Date.now();do{await pause(300);v=await look();}while(Date.now()-t1<30000&&(v.note||!v.mean.every(x=>x>60)));step(f+'：放回来以后画面自己回来',!v.note&&v.mean.every(x=>x>60),{秒:+((Date.now()-t1)/1000).toFixed(1),...v});}}
  fs.writeFileSync(path.join(process.env.CREATOR_CUT_OUT,'放不了的格式.json'),JSON.stringify(report,null,1));
};
