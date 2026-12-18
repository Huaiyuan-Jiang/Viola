const fs=require('node:fs');const path=require('node:path');const {spawn}=require('node:child_process');
const pause=ms=>new Promise(r=>setTimeout(r,ms));

if(require.main===module){
  const [out,...folders]=process.argv.slice(2).map(p=>p&&path.resolve(p));
  if(!out||!folders.length||out.startsWith(path.resolve(__dirname,'..'))){console.error('用法：node shoot_view.cjs 截图文件夹 项目文件夹...（截图文件夹不能在 <仓库目录> 里）');process.exit(2);}
  const dir=path.join(out,'_run');fs.mkdirSync(dir,{recursive:true});
{const {watchWindows}=require('./watch.cjs');const watcher=watchWindows(path.join(dir,'窗口可见性.json'));let watched=false;
  process.on('beforeExit',async()=>{if(watched)return;watched=true;const w=await watcher.stop();
    console.log('这次起的进程里被系统报可见的窗口',w.oursVisible?w.oursVisible.length:'读不到',w.ok?'':JSON.stringify(w.oursVisible).slice(0,600));if(!w.ok)process.exitCode=1;});}

  fs.writeFileSync(path.join(dir,'fixtures.json'),JSON.stringify({recents:folders.map(folder=>({folder}))}));
  const pack=require('./pack.cjs').configuredPack([path.join(process.env.LOCALAPPDATA||'','小薇','窗口'),path.join(process.env.APPDATA||'','creator-shell')].find(p=>fs.existsSync(p))||'',{});
  const env={...process.env,CREATOR_FAKE_ONLY:'1',CREATOR_SMOKE:'1',CREATOR_CHECK_DIR:dir,CREATOR_WINDOW_CHECK:__filename,CREATOR_SHOOT_OUT:out,CREATOR_AVATAR_PACK:pack||''};
  delete env.ELECTRON_RUN_AS_NODE;delete env.CREATOR_BASES;
  const child=spawn(require('electron'),['.','--mute-audio'],{cwd:__dirname,env,stdio:'inherit'});
  child.on('exit',code=>{console.log('截图退出码',code);process.exitCode=code||0;});
}

exports.run=async({win,thumbs,exposeAttempts=[]})=>{
  const out=process.env.CREATOR_SHOOT_OUT,open=(process.env.CREATOR_SHOOT_OPEN||'').split(',').filter(Boolean);
  const js=code=>win.webContents.executeJavaScript(code,true);
  for(let i=0;i<100&&!(await js('window.pageReady===true'));i++)await pause(100);
  const capture=async name=>{await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(500);
    fs.writeFileSync(path.join(out,name+'.png'),(await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true})).toPNG());};
  const result={sizes:[]};
  let last=performance.now(),gap=0;const clock=setInterval(()=>{const n=performance.now();gap=Math.max(gap,n-last);last=n;},10);
  const first=JSON.parse(fs.readFileSync(path.join(process.env.CREATOR_CHECK_DIR,'fixtures.json'),'utf8')).recents[0].folder;
  await js(`creatorPage.openRecent(${JSON.stringify(first)})`);await pause(1500);
  await js("creatorPage.page('project')");win.setContentSize(1920,1080);await pause(800);
  const t0=Date.now();gap=0;
  for(const rel of open){await js(`(()=>{const p=${JSON.stringify(rel)};[...document.querySelectorAll('#files .fp-row')].find(r=>r.dataset.path===p)?.click();})()`);await pause(600);}
  const media=`[...document.querySelectorAll('#files .fp-row')].filter(r=>r.dataset.kind==='video'||r.dataset.kind==='image')`;
  let settled=null;
  for(let i=0;i<200;i++){const s=await js(`(()=>{const rows=${media};const vis=rows.filter(r=>{const a=r.getBoundingClientRect(),b=document.querySelector('#files').getBoundingClientRect();return a.bottom>b.top&&a.top<b.bottom;});
    return {media:rows.length,visible:vis.length,thumbs:vis.filter(r=>{const i=r.querySelector('.fp-ic img');return i&&i.complete&&i.naturalWidth>0;}).length,icons:vis.filter(r=>r.querySelector('.fp-ic svg')).length};})()`);
    settled=s;if(s.visible&&s.thumbs+s.icons===s.visible&&thumbs.waiting.size===0&&!thumbs.inflight.size&&i>5)break;await pause(100);}
  result.thumbs={...settled,ms:Date.now()-t0,mainMaxGapMs:Math.round(gap),helperStarted:thumbs.started,rows:await js(`[...document.querySelectorAll('#files .fp-row')].map(r=>[r.dataset.path,r.dataset.kind,!!r.querySelector('.fp-ic img')])`)};
  for(const [w,h] of [[1920,1080],[1280,860]]){
    win.setContentSize(w,h);await pause(600);
    for(const theme of ['dark','light']){
      await js(`creatorPage.theme(${JSON.stringify(theme)});creatorPage.page('home')`);await pause(400);
      const home=await js(`(()=>{const c=document.querySelector('.content').getBoundingClientRect(),h1=document.querySelector('.hi').getBoundingClientRect(),cards=document.querySelector('#recent-projects').getBoundingClientRect(),bar=document.querySelector('#home-composer').getBoundingClientRect();
        return {topGap:Math.round(h1.top-c.top),cardsBottom:Math.round(cards.bottom-c.top),barTop:Math.round(bar.top-c.top),barBottomGap:Math.round(c.bottom-bar.bottom),height:Math.round(c.height),overflowX:document.querySelector('.home-main').scrollWidth-document.querySelector('.home-main').clientWidth};})()`);
      await capture(`首页_${w}_${theme==='dark'?'深色':'浅色'}`);
      if(w===1920&&theme==='dark'){await js("document.querySelector('#home-target').click()");await pause(400);await capture('首页_发到哪个项目_1920_深色');await js("document.querySelector('#home-target').click()");}
      await js("creatorPage.page('project')");await pause(500);
      await capture(`项目页_文件_${w}_${theme==='dark'?'深色':'浅色'}`);
      result.sizes.push({w,h,theme,home});
    }
  }
  win.setContentSize(1920,1080);await js("creatorPage.theme('dark');creatorPage.page('project')");await pause(500);
  const rect=await js("(()=>{const r=document.querySelector('.members').getBoundingClientRect();return {x:Math.floor(r.x),y:Math.floor(r.y),width:Math.ceil(r.width),height:Math.ceil(r.height)};})()");
  await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(500);
  fs.writeFileSync(path.join(out,'文件面板_近看_深色.png'),(await win.webContents.capturePage(rect,{stayHidden:true,stayAwake:true})).toPNG());
  await js("document.querySelector('#files').scrollTop=1e6");
  for(let i=0;i<100&&(thumbs.waiting.size||thumbs.inflight.size||i<8);i++)await pause(100);
  await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(500);
  fs.writeFileSync(path.join(out,'文件面板_近看_滚到底_深色.png'),(await win.webContents.capturePage(rect,{stayHidden:true,stayAwake:true})).toPNG());
  clearInterval(clock);result.mainMaxGapWholeRunMs=Math.round(gap);
  result.exposeAttempts=exposeAttempts.slice();
  fs.writeFileSync(path.join(out,'截图结果.json'),JSON.stringify(result,null,2));
  if(exposeAttempts.length)throw Error('自查模式里有代码想显示窗口：'+JSON.stringify(exposeAttempts));console.log(JSON.stringify(result.thumbs.mainMaxGapMs),JSON.stringify(result.sizes.map(s=>s.home)));
};
