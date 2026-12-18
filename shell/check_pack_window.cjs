// 头像包窗口自查。node check_pack_window.cjs 项目文件夹 截图文件夹
// 起一个看不见的窗口（假底座、单独的用户目录），先配上头像包打开项目，量格子、看图加载、看动画开关；再配一个坏的头像包，看退回小人。
// 截图里有头像包的图，所以截图文件夹要放在 <仓库目录> 外面。
const fs=require('node:fs');const path=require('node:path');const {spawn}=require('node:child_process');
const pause=ms=>new Promise(r=>setTimeout(r,ms));

if(require.main===module){
  const [folder,out]=process.argv.slice(2).map(p=>p&&path.resolve(p));
  if(!folder||!out||out.startsWith(path.resolve(__dirname,'..'))){console.error('用法：node check_pack_window.cjs 项目文件夹 截图文件夹（截图文件夹不能在 <仓库目录> 里）');process.exit(2);}
  fs.mkdirSync(out,{recursive:true});
// 盯着这次起的进程树：任何一个窗口被系统报可见就判失败（watch.cjs）。
{const {watchWindows}=require('./watch.cjs');const watcher=watchWindows(path.join(out,'窗口可见性.json'));let watched=false;
  process.on('beforeExit',async()=>{if(watched)return;watched=true;const w=await watcher.stop();
    console.log('这次起的进程里被系统报可见的窗口',w.oursVisible?w.oursVisible.length:'读不到',w.ok?'':JSON.stringify(w.oursVisible).slice(0,600));if(!w.ok)process.exitCode=1;});}
  const pack=require('./pack.cjs').configuredPack([path.join(process.env.LOCALAPPDATA||'','小薇','窗口'),path.join(process.env.APPDATA||'','creator-shell')].find(p=>fs.existsSync(p))||'',{});   // 窗口的数据在哪
  const runs=[['pack',pack],['broken',path.join(out,'没有这个头像包')]];
  const next=i=>{
    if(i>=runs.length)return;
    const [phase,where]=runs[i];
    const dir=path.join(out,'_run_'+phase);fs.mkdirSync(dir,{recursive:true});
    fs.writeFileSync(path.join(dir,'fixtures.json'),JSON.stringify({recents:[{folder}]}));
    const env={...process.env,CREATOR_FAKE_ONLY:'1',CREATOR_SMOKE:'1',CREATOR_CHECK_DIR:dir,CREATOR_WINDOW_CHECK:__filename,CREATOR_PACK_PHASE:phase,
      CREATOR_PACK_OUT:out,CREATOR_PACK_FOLDER:folder,CREATOR_AVATAR_PACK:where||''};delete env.ELECTRON_RUN_AS_NODE;delete env.CREATOR_BASES;
    const child=spawn(require('electron'),['.','--mute-audio'],{cwd:__dirname,env,stdio:'inherit'});   // 不带 windowsHide：它会吞掉第一次显示窗口，自查就看不出窗口会不会露（Electron 是窗口程序，不会弹终端）
    child.on('exit',code=>{console.log('头像包窗口自查',phase,'退出码',code);if(code)process.exitCode=1;next(i+1);});
  };
  next(0);
}

exports.run=async({win,exposeAttempts=[]})=>{
  const out=process.env.CREATOR_PACK_OUT,phase=process.env.CREATOR_PACK_PHASE;
  const js=code=>win.webContents.executeJavaScript(code,true);
  win.setContentSize(1280,860);
  for(let i=0;i<100&&!(await js('window.pageReady===true'));i++)await pause(100);
  await js(`creatorPage.openRecent(${JSON.stringify(process.env.CREATOR_PACK_FOLDER)})`);
  await pause(2500);
  const read=`(()=>{const slot=q=>[...document.querySelectorAll(q+' .figure-slot')].filter(s=>s.getClientRects().length).map(s=>{const r=s.getBoundingClientRect();return Math.round(r.width)+'x'+Math.round(r.height);});
    const urls=[...new Set([...document.querySelectorAll('creator-agent-card .L')].map(e=>{const b=getComputedStyle(e).backgroundImage;return b.startsWith('url(')?b.slice(4,-1).split('"').join(''):'';}).filter(Boolean))];
    const probe=document.getElementById('pack-probe');
    return {figures:document.documentElement.dataset.figures,members:slot('#members'),msgs:slot('#messages'),
      images:urls.length,urls,
      drawn:document.querySelectorAll('creator-agent-card .xr').length,
      running:document.getAnimations().filter(a=>a.playState==='running'&&a.effect&&a.effect.target&&a.effect.target.closest&&a.effect.target.closest('creator-agent-card')).length,
      probeRunning:probe?probe.getAnimations({subtree:true}).filter(a=>a.playState==='running').length:null};})()`;
  // 每张用到的图真去取一次，看取不取得到（取不到的图在格子里就是空白）
  const loads=urls=>js(`Promise.all(${JSON.stringify(urls)}.map(u=>new Promise(r=>{const i=new Image();i.onload=()=>r(i.naturalWidth>0);i.onerror=()=>r(false);i.src=u;}))).then(x=>x.filter(v=>!v).length)`);
  // 真项目的拷贝里没人在干活，另放一个「在写文件」的 48 格子，看会不会动、关了动画停不停
  await js(`(()=>{const s=document.createElement('span');s.className='figure-slot';s.id='pack-probe';s.style.cssText='position:fixed;left:8px;bottom:8px;--xr-size:48;width:48px;height:48px';
    const c=document.createElement('creator-agent-card');c.setAttribute('name','viola');c.setAttribute('state','working:write');s.append(c);document.querySelector('.members')?.append(s);})()`);await pause(800);
  const result={phase};
  // 停在半路、能接着做的项目：提示行里只有一个「接着做」按钮；设了 CREATOR_PACK_CLICK_RESUME 就点它，看它真的接着做完。
  result.resume=await js(`[...document.querySelectorAll('button')].filter(b=>b.getClientRects().length&&/接着做/.test(b.textContent)).map(b=>({text:b.textContent,inNotice:!!b.closest('#notice')}))`);
  result.motionOn=await js(read);result.missingImages=await loads(result.motionOn.urls);
  result.badUrl=await loads(['creator-pack://pack/../manifest.json','creator-pack://pack/g/没有.webp']);
  // 隐藏窗口要先抓一次让它重画，第二次才是新的画面（和 window-check 的 shot 一样）
  // 测动画用的那个格子不是软件里的东西，截图时藏起来
  const capture=async(w=win)=>{await w.webContents.executeJavaScript("document.getElementById('pack-probe')?.style.setProperty('visibility','hidden')");
    await w.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});w.webContents.invalidate();await pause(400);const png=(await w.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true})).toPNG();
    await w.webContents.executeJavaScript("document.getElementById('pack-probe')?.style.removeProperty('visibility')");return png;};
  for(const theme of ['light','dark']){await js(`creatorPage.theme(${JSON.stringify(theme)})`);await pause(600);
    fs.writeFileSync(path.join(out,`头像包_${phase}_${theme}.png`),await capture());}
  await js(`document.getElementById('figure-motion').click()`);await pause(500);
  result.motionOff=await js(read);
  await js(`document.getElementById('figure-motion').click()`);await pause(300);
  if(phase==='pack'){
    // 打开第一位 AI 的详情，看 96 的大图
    const viola=await js(`creatorPage.getSnapshot().seats[0]`);
    await js(`creatorPage.openLog(${JSON.stringify(viola)})`);await pause(1200);
    result.big=await js(`[...document.querySelectorAll('#log-face .figure-slot')].map(s=>Math.round(s.getBoundingClientRect().width))`);
    result.bigImages=await js(`[...document.querySelectorAll('#log-face creator-agent-card .L')].map(e=>getComputedStyle(e).backgroundImage).filter(b=>b.includes('creator-pack')).length`);
    fs.writeFileSync(path.join(out,`头像包_${phase}_详情.png`),await capture());
    // AI 对话窗口：和主窗口同一套头像
    if(await js(`!document.getElementById('ai-toggle').classList.contains('hidden')`)){
      const {BrowserWindow}=require('electron');await js(`document.getElementById('ai-toggle').click()`);
      let talk=null;for(let i=0;i<100&&!talk;i++){talk=BrowserWindow.getAllWindows().find(w=>w!==win);if(!talk)await pause(100);}
      talk.setContentSize(760,820);await pause(2500);
      result.talk=await talk.webContents.executeJavaScript(`({figures:document.documentElement.dataset.figures,packImages:[...document.querySelectorAll('creator-agent-card .L')].filter(e=>getComputedStyle(e).backgroundImage.includes('creator-pack')).length})`);
      fs.writeFileSync(path.join(out,`头像包_${phase}_AI对话窗口.png`),await capture(talk));
    }
  }
  if(phase==='pack'&&process.env.CREATOR_PACK_CLICK_RESUME==='1'){
    const before=await js(`creatorPage.getSnapshot().eventTotal`);
    await js(`document.querySelector('#notice .resume').click()`);
    for(let i=0;i<300;i++){const s=await js(`(()=>{const s=creatorPage.getSnapshot();return {n:s.eventTotal,code:s.seatStates[0].code,last:s.seatStates[0].last&&s.seatStates[0].last.code}})()`);if(s.n>before&&s.code==='idle'&&s.last==='done'){result.resumed=s;break;}await pause(200);}
    result.afterResume=await js(`[...document.querySelectorAll('#messages .msg')].slice(-2).map(m=>m.innerText)`);
    result.resumeGone=await js(`[...document.querySelectorAll('button')].filter(b=>b.getClientRects().length&&/接着做/.test(b.textContent)).length===0`);
    fs.writeFileSync(path.join(out,`头像包_${phase}_接着做以后.png`),await capture());
  }
  const resumeOk=process.env.CREATOR_PACK_CLICK_RESUME!=='1'||phase!=='pack'||(result.resume.length===1&&result.resume[0].inNotice&&!!result.resumed&&result.resumeGone);
  let ok=resumeOk&&(phase==='pack'
    ? result.motionOn.figures==='pack'&&result.motionOn.images>0&&result.missingImages===0&&result.badUrl===2&&result.motionOn.probeRunning>0&&result.motionOff.probeRunning===0&&result.motionOff.running===0&&String(result.big)==='96'&&result.bigImages>0&&(!result.talk||(result.talk.figures==='pack'&&result.talk.packImages>0))
    : result.motionOn.figures==='none'&&result.motionOn.images===0&&result.motionOn.drawn===0);   // 自查点名的包读不出：不画头像，也不退回代码画的小人（main.cjs）
  result.exposeAttempts=exposeAttempts.slice();if(exposeAttempts.length)ok=false;   // 自查模式里不许有代码想显示窗口
  result.passed=ok;
  fs.writeFileSync(path.join(out,`头像包_${phase}_结果.json`),JSON.stringify(result,null,2));
  console.log(JSON.stringify(result));
  if(!ok)throw Error('头像包窗口自查没过：'+phase);
};
