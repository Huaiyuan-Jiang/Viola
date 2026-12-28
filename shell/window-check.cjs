const fs=require('node:fs');const path=require('node:path');const assert=require('node:assert/strict');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const FIGURES=`(()=>{const info=c=>{const x=c.querySelector('.xr');return {seat:c.getAttribute('name'),cls:x?x.className:'',still:!!x&&x.classList.contains('xr-still'),
  badge:!!c.querySelector('.xr-badge'),w:x?Math.round(x.getBoundingClientRect().width):0,anim:x?['.xr-all','.xr-bd','.xr-eyes'].map(q=>x.querySelector(q)).filter(Boolean).map(e=>getComputedStyle(e).animationName).filter(n=>n!=='none').join(' ')||'none':'',
  seatColor:x?x.style.getPropertyValue('--seat'):'',pending:!!c.closest('.msg.pending'),visible:c.getClientRects().length>0};};
  return {msgs:[...document.querySelectorAll('#messages creator-agent-card')].map(info),mem:[...document.querySelectorAll('#members .bw-card[data-seat]')].map(c=>({seat:c.dataset.seat,cls:c.className,title:(c.querySelector('.bw-title')||{}).textContent||'',dot:(c.querySelector('.bw-dot')||{}).title||'',ring:c.style.getPropertyValue('--bw-ring')})),
    you:[...document.querySelectorAll('.xs-you')].filter(e=>e.getClientRects().length).length};})()`;
const WORK=/xs-(read|write|cmd|look|listen|render|check|redo)\b/;
exports.run=async({app,win,bridge,thumbs,exposeAttempts=[],notifier=null,mainErrors=null,recentsHook=null})=>{
  const helperAtStart=thumbs.started;
  assert(notifier&&notifier.toastClass!==require('electron').Notification,'自查模式下通知那一头用的是系统通知，会真弹出来');
  assert(Array.isArray(mainErrors),'自查时拿不到主进程的异常记录');
  {const before=mainErrors.length;setTimeout(()=>{throw new Error('自查故意抛的异常');},0);await pause(400);
    const thrown=mainErrors.splice(before).map(e=>e.error);
    assert(thrown.length===1&&thrown[0].includes('自查故意抛的异常'),'主进程没接住的异常应该只记下来：'+JSON.stringify(thrown));
    assert(!exposeAttempts.some(a=>a.window==='dialog'),'自查时调了系统的报错框：'+JSON.stringify(exposeAttempts));}
  const out=path.join(__dirname,'自查');const fixture=JSON.parse(fs.readFileSync(path.join(process.env.CREATOR_CHECK_DIR,'fixtures.json'),'utf8'));
  const js=source=>win.webContents.executeJavaScript(source).catch(e=>{throw Error('页面脚本出错：'+String(source).slice(0,300)+' | '+e.message);});
  const wait=async(source,tries=180)=>{for(let i=0;i<tries;i++){if(await js(source))return;await pause(100);}throw Error('页面条件超时：'+source);};
  const resultFile=path.join(out,'window-result.json');
  const audits={};
  const audit=async name=>{const problems=await js('creatorPage.audit()');audits[name]=problems;let where='';if(problems.length)where='；页面上相关的行：'+JSON.stringify(await js("document.body.innerText.split('\\n').filter(l=>/shell|reviewer/.test(l)).slice(0,8)"));assert.deepEqual(problems,[],name+' 页面自查没过：'+problems.join('；')+where);};
  const memory=async pids=>{const idle=JSON.parse(require('node:child_process').execFileSync(process.env.CREATOR_PYTHON||'python',['-B',path.join(__dirname,'measure.py'),...pids.map(String)],{encoding:'utf8',windowsHide:true}));return {idle,privateMiB:idle.reduce((s,p)=>s+p.privateBytes,0)/2**20};};
  const cpu=async ms=>{app.getAppMetrics();await pause(ms);return Math.round(app.getAppMetrics().reduce((s,p)=>s+p.cpu.percentCPUUsage,0)*10)/10;};
  async function shot(name,theme,page){await js(`creatorPage.theme(${JSON.stringify(theme)});creatorPage.page(${JSON.stringify(page)});`);await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(400);const capture=await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});assert.equal(capture.getSize().width,1280);fs.writeFileSync(path.join(out,name+'.png'),capture.toPNG());await audit(name);}
  await wait('window.pageReady===true');
  await wait('creatorPage.usageState().spawned!==null');const usageNoNet=await js('creatorPage.usageState()');assert.equal(usageNoNet.spawned,false,'自查时起了额度插件');
  async function idleFetch(){
    const sizes=[],waits=[];const orig=bridge.call;
    bridge.call=async function(method,params){const s=performance.now();const r=await orig.call(this,method,params);if(method==='snapshot'){waits.push(performance.now()-s);sizes.push(Buffer.byteLength(JSON.stringify(r)));}return r;};
    try{
      await pause(1500);sizes.length=0;waits.length=0;
      const page=await js(`(async()=>{const out=[];for(let i=0;i<8;i++){await creatorPage.refresh();out.push(window.lastRefresh);await new Promise(r=>setTimeout(r,250));}return {out,events:(creatorPage.getSnapshot().events||[]).length,eventTotal:creatorPage.getSnapshot().eventTotal}})()`);
      const mid=a=>{const s=[...a].sort((x,y)=>x-y);return Math.round(s[Math.floor(s.length/2)]*10)/10;};
      return {events:page.eventTotal??page.events,calls:sizes.length,bytes:mid(sizes),maxBytes:Math.max(...sizes),bridgeMs:mid(waits),pageWaitMs:mid(page.out.map(x=>x.wait)),pageDrawMs:mid(page.out.map(x=>x.draw))};
    }finally{bridge.call=orig;}
  }
  const readyMs=Date.now()-Number(process.env.CREATOR_START_MS);
  assert.equal(await js("document.querySelector('#error').classList.contains('hidden')"),true);
  win.webContents.setZoomFactor(1);
  const systemReducedMotion=await js("matchMedia('(prefers-reduced-motion: reduce)').matches");
  try{win.webContents.debugger.attach('1.3');}catch{}
  await win.webContents.debugger.sendCommand('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
  assert.equal(await js("matchMedia('(prefers-reduced-motion: reduce)').matches"),true);
  if(process.env.CREATOR_CHECK_PHASE==='restore'){
    assert(await js("creatorPage.getSnapshot().events.some(e=>e.text.includes('最后再把镜头说明过一遍'))"));
    assert(await js("creatorPage.getSnapshot().process.status==='stopped' && !creatorPage.getSnapshot().busy"));
    await js("creatorPage.page('project')");
    assert(await js("document.querySelector('#notice').innerText.includes('窗口关闭')"));
    await audit('重开恢复');
    const result=JSON.parse(fs.readFileSync(resultFile,'utf8'));
    assert.deepEqual(exposeAttempts,[],'自查模式里有代码想把窗口显示出来：'+JSON.stringify(exposeAttempts));
    result.restoredAfterWindowRestart=true;result.restoreAudit=audits;result.ownedPids.push(...app.getAppMetrics().map(p=>p.pid),bridge.child.pid);
    fs.writeFileSync(resultFile,JSON.stringify(result,null,2));return;
  }
  if(process.env.CREATOR_CHECK_PHASE==='probe'){
    if(process.env.PROBE_EMPTY==='1')await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents[2].folder)})`);
    await js("creatorPage.page('project')");
    let delivered=0;if(process.env.PROBE_SUB==='1')win.webContents.beginFrameSubscription(false,()=>{delivered++;});
    const r=await js(`(async()=>{const c=document.querySelector('#chat');const d=[];let frames=0;const t0=performance.now();
      for(let i=0;i<30;i++){const s=performance.now();c.scrollTop=(i%3)/2*Math.max(1,c.scrollHeight-c.clientHeight);c.getBoundingClientRect();document.body.offsetHeight;d.push(performance.now()-s);await new Promise(r=>requestAnimationFrame(()=>{frames++;setTimeout(r,16);}));}
      const s=[...d].sort((a,b)=>a-b);return {max:Math.round(s[29]*10)/10,median:Math.round(s[15]*10)/10,slow:d.filter(v=>v>100).length,fps:Math.round(frames/((performance.now()-t0)/1000)),msgs:document.querySelectorAll('#messages .msg').length,figures:document.querySelectorAll('#messages .xr').length};})()`);
    if(process.env.PROBE_SUB==='1')win.webContents.endFrameSubscription();
    const file=path.join(out,'local','probe-runs.json');const all=fs.existsSync(file)?JSON.parse(fs.readFileSync(file,'utf8')):[];
    all.push({sub:process.env.PROBE_SUB==='1',empty:process.env.PROBE_EMPTY==='1',readyMs,...r,delivered});fs.writeFileSync(file,JSON.stringify(all,null,2));return;
  }
  if(process.env.CREATOR_CHECK_PHASE==='avatars'){
    assert(await js('creatorPage.getSnapshot().events.length>=5000'));
    await js("creatorPage.page('project')");
    const seen="(()=>{const v=document.querySelector('#chat').getBoundingClientRect(),slots=[...document.querySelectorAll('#messages button.av[data-seat]')],near=b=>{const r=b.getBoundingClientRect();return r.bottom>v.top&&r.top<v.bottom;};const vis=slots.filter(near);"+
      "return {slots:slots.length,visible:vis.length,visibleFilled:vis.filter(b=>b.querySelector('creator-agent-card')).length,drawn:document.querySelectorAll('#messages creator-agent-card').length,total:document.querySelectorAll('#messages creator-agent-card, #members creator-agent-card').length};})()";
    await wait("(r=>r.visible>0&&r.visibleFilled===r.visible)("+seen+")",60);
    const onScreen=await js(seen);
    assert(onScreen.slots>=40&&onScreen.visibleFilled===onScreen.visible&&onScreen.drawn<onScreen.slots,'消息头像：几十条 AI 消息都有头像格，眼前的都放上，屏幕外的不放：'+JSON.stringify(onScreen));
    assert.equal(await js("document.querySelectorAll('#messages .msg.side').length"),0,'压力项目里 AI 之间的消息也该默认不显示');
    assert(await js("document.querySelector('#members .bw-card[data-seat=reviewer]').classList.contains('bw-st-idle')"),'从没干过活的组员应该是空闲，不挂做完');
    await shot('项目页_几十个头像_浅色','light','project');
    await pause(6000);
    const pids=[...app.getAppMetrics().map(p=>p.pid),bridge.child.pid,Number(process.env.CREATOR_LAUNCHER_PID)];
    const mem=await memory(pids);const idleCpu=await cpu(5000);
    let delivered=0;win.webContents.beginFrameSubscription(false,()=>{delivered++;});await pause(300);
    const scroll=await js(`(async()=>{const c=document.querySelector('#chat');const long=[];const po=new PerformanceObserver(l=>long.push(...l.getEntries().map(e=>e.duration)));try{po.observe({entryTypes:['longtask']});}catch{}
      const d=[];let beats=0,frames=0;const clock=setInterval(()=>beats++,5);const t0=performance.now();
      for(let i=0;i<90;i++){const s=performance.now();c.scrollTop=(i%3)/2*(c.scrollHeight-c.clientHeight);c.getBoundingClientRect();document.body.offsetHeight;d.push(performance.now()-s);await new Promise(r=>requestAnimationFrame(()=>{frames++;setTimeout(r,16);}));}
      clearInterval(clock);po.disconnect();const sorted=[...d].sort((a,b)=>a-b);return {maxMs:Math.max(...d),meanMs:d.reduce((a,b)=>a+b,0)/d.length,p95Ms:sorted[Math.floor(sorted.length*.95)],fps:Math.round(frames/((performance.now()-t0)/1000)),slowest:d.map((v,i)=>[i,Math.round(v*10)/10]).sort((a,b)=>b[1]-a[1]).slice(0,5),beats,longTasks:long.length,longestTaskMs:long.length?Math.max(...long):0};})()`);
    win.webContents.endFrameSubscription();scroll.subscribedFrames=delivered;
    const partial=JSON.parse(fs.readFileSync(resultFile,'utf8'));partial.avatarsScroll=scroll;fs.writeFileSync(resultFile,JSON.stringify(partial,null,2));
    await audit('几十个头像');
    const result=JSON.parse(fs.readFileSync(resultFile,'utf8'));
    result.avatars={readyMs,systemReducedMotion,onScreen,privateMiB:mem.privateMiB,idle:mem.idle,idleCpuPercent:idleCpu,scroll,audit:audits};
    result.ownedPids.push(...app.getAppMetrics().map(p=>p.pid),bridge.child.pid);
    fs.writeFileSync(resultFile,JSON.stringify(result,null,2));
    result.avatars.idleFetch={long:await idleFetch()};
    await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents.find(p=>p.name==='新项目').folder)})`);await wait("creatorPage.getSnapshot().name==='新项目'");
    result.avatars.idleFetch.empty=await idleFetch();
    fs.writeFileSync(resultFile,JSON.stringify(result,null,2));
    assert.deepEqual(exposeAttempts,[],'自查模式里有代码想把窗口显示出来：'+JSON.stringify(exposeAttempts));
    assert(scroll.maxMs<100&&scroll.beats>0,'滚动卡：'+JSON.stringify(scroll));return;
  }
  await pause(8000);
  const pids=[...app.getAppMetrics().map(p=>p.pid),bridge.child.pid,Number(process.env.CREATOR_LAUNCHER_PID)];
  const {idle,privateMiB}=await memory(pids);
  await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents[0].folder)})`);
  await shot('首页_浅色','light','home');await shot('首页_深色','dark','home');
  const home=await js("({text:document.querySelector('#recent-projects').innerText,labels:[...document.querySelectorAll('#recent-projects .ep:not(.empty) .st')].map(e=>e.textContent.trim()),recents:creatorPage.recents().map(p=>[p.pendingOwnerCount,p.project&&p.project.text])})");
  const PILLS=['在干活','等你回复','额度用完','做完','没做完','空闲','读不出来','找不到文件夹'];
  assert(home.recents[0][0]>0&&home.labels[0]==='等你回复'&&home.labels.length===3&&home.labels.every(l=>PILLS.includes(l)),'首页状态不是核心给的：'+JSON.stringify(home));
  await js("creatorPage.page('home')");
  const homeBar=await js(`(()=>{const box=document.querySelector('#home-composer'),r=box.getBoundingClientRect(),c=document.querySelector('.content').getBoundingClientRect(),cards=document.querySelector('#recent-projects').getBoundingClientRect();
    return {shown:box.getClientRects().length>0,bottomGap:Math.round(c.bottom-r.bottom),belowCards:r.top>cards.bottom,height:Math.round(r.height),sameLook:box.classList.contains('askbox')&&getComputedStyle(box).backgroundColor===getComputedStyle(document.querySelector('#composer')).backgroundColor&&!!box.querySelector('.ab-send'),
      target:document.querySelector('#home-target-name').textContent,send:document.querySelector('#home-submit').disabled,editables:[...document.querySelectorAll('input, textarea')].filter(e=>e.getClientRects().length).length};})()`);
  assert(homeBar.shown&&homeBar.bottomGap<60&&homeBar.belowCards&&homeBar.sameLook&&homeBar.target==='镜头练习'&&homeBar.send===true&&homeBar.editables===1,'首页最下面应该有说话框：'+JSON.stringify(homeBar));
  const homePick=await js(`(()=>{document.querySelector('#home-target').click();const items=[...document.querySelectorAll('#home-pick .menu-item')].map(b=>b.innerText.split('\\n')[0]);
    [...document.querySelectorAll('#home-pick .menu-item')].find(b=>b.innerText.startsWith('新项目')).click();const after=document.querySelector('#home-target-name').textContent;
    document.querySelector('#home-target').click();[...document.querySelectorAll('#home-pick .menu-item')].find(b=>b.innerText.startsWith('镜头练习')).click();
    return {items,after,back:document.querySelector('#home-target-name').textContent,closed:document.querySelector('#home-pick').classList.contains('hidden'),page:creatorPage.getSnapshot().name};})()`);
  assert(homePick.items.slice(0,3).join('|')==='镜头练习|新项目|资料笔记'&&homePick.after==='新项目'&&homePick.back==='镜头练习'&&homePick.closed,'首页换项目不对：'+JSON.stringify(homePick));
  await shot('首页_说话框_浅色','light','home');await shot('首页_说话框_深色','dark','home');
  const heldBefore=await js("creatorPage.getSnapshot().eventTotal");
  await js("document.querySelector('#home-prompt').value='   ';document.querySelector('#home-composer').requestSubmit();");await pause(400);
  assert.equal(await js("creatorPage.getSnapshot().eventTotal"),heldBefore,'空话不该发出去');
  await js("(()=>{const p=document.querySelector('#home-prompt');p.value='用近景就行。';p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#home-submit').click();})()");
  await wait("document.querySelector('#project-page:not(.hidden)')&&document.querySelector('#prompt').value==='用近景就行。'",50);await pause(600);
  const held=await js("({events:creatorPage.getSnapshot().eventTotal,note:document.querySelector('#sent-note').innerText,chip:!document.querySelector('#reply-chip').classList.contains('hidden'),homeBox:document.querySelector('#home-prompt').value})");
  assert(held.events===heldBefore&&held.note.includes('在等你回复')&&held.chip&&held.homeBox==='','有人等你回复时首页的话应该放进项目页的框里、不替你发：'+JSON.stringify(held));
  await audit('首页的话放进框里');
  await js("document.querySelector('#prompt').value='';creatorPage.page('home');creatorPage.page('project');");
  assert.equal(await js("document.querySelector('#sent-note').classList.contains('hidden')"),true,'框里的话删掉以后说明应该收起');

  await js("creatorPage.page('project')");
  assert(await js("creatorPage.getSnapshot().for_owner.length>0"));
  assert.equal(await js("document.querySelectorAll('.msg.pending').length"),1);
  assert(await js("document.querySelector('.msg.pending').textContent.includes('开场这段')"));
  assert.equal(await js("document.querySelector('#reply-chip').classList.contains('hidden')"),false);
  assert.equal(await js("[...document.querySelector('#messages').children].every(e=>e.matches('article.msg'))"),true);
  assert.equal(await js("document.querySelector('#messages').textContent.includes('开工了')"),false);
  const waitingFigures=await js(FIGURES);
  const wm=waitingFigures.msgs,wmem=waitingFigures.mem;
  assert(wm.length>=1&&wm.every(f=>f.cls&&f.w===32&&f.cls.includes('xr-sm')),'消息头像不是 32 的小头像版：'+JSON.stringify(wm.map(f=>[f.w,f.cls])));
  assert.deepEqual(wm.filter(f=>f.badge).map(f=>[f.seat,f.pending,f.cls.includes('xs-you'),f.still]),[['viola',true,true,false]],'对话里应该只有问题那条的头像带等你角标并且会动');
  assert(wm.filter(f=>!f.pending).every(f=>f.still&&!f.badge),'别的消息头像应该静止、不带角标');
  assert(wmem.length===2&&wmem.every(f=>/\bbw-st-/.test(f.cls)),'成员栏应该是Viola和审片两张工牌：'+JSON.stringify(wmem));
  {const rv=wmem.find(f=>f.seat==='reviewer');assert(rv&&rv.cls.includes('bw-st-idle')&&!rv.cls.includes('bw-st-done'),'审片答完了：工牌不挂做完，画成空闲：'+JSON.stringify(rv));}
  assert.deepEqual(await js("[...document.querySelectorAll('#members .bw-card[data-seat] .bw-title')].map(e=>e.innerText)"),['Viola','审片']);
  assert.equal(waitingFigures.you,1);
  const viola=wmem.find(f=>f.seat==='viola'),reviewer=wmem.find(f=>f.seat==='reviewer');
  assert(viola.ring&&reviewer.ring&&viola.ring!==reviewer.ring,'每位成员的工牌有自己的颜色：'+JSON.stringify([viola.ring,reviewer.ring]));
  assert(await js("XR.seatIdx('reviewer')>=0 && XR.seatIdx('viola')===-1"),'组员戴配件，Viola不戴');
  const hiddenTalk=await js("({text:document.querySelector('#messages').textContent,toggle:document.querySelector('#ai-toggle').innerText,shown:!document.querySelector('#ai-toggle').classList.contains('hidden'),lines:creatorPage.getSnapshot().events.filter(e=>e.text.includes('跳轴')).length})");
  assert(hiddenTalk.lines>=2&&!hiddenTalk.text.includes('跳轴')&&hiddenTalk.shown&&hiddenTalk.toggle==='AI 之间的对话 · 2 句','AI 之间的消息应该默认不显示：'+JSON.stringify(hiddenTalk));
  await shot('项目页_等你回复_浅色','light','project');await shot('项目页_等你回复_深色','dark','project');
  const reverse=await js(`(()=>{const q=creatorPage.getSnapshot().for_owner[0].text;const result={};
    const box=document.createElement('div');box.style.cssText='position:fixed;left:80px;top:40px;z-index:99;background:#fff';document.body.append(box);
    const extra=document.createElement('input');document.querySelector('.msg.pending .mb').append(extra);result.secondInput=creatorPage.audit();extra.remove();
    box.textContent=q;result.questionTwice=creatorPage.audit();
    box.textContent='viola 在等 owner #1';result.internalWords=creatorPage.audit();
    box.textContent='核心还没提供';result.coreMissing=creatorPage.audit();
    // AI 之间的那条消息本身被画成一个消息框才算露出：照页面的消息键做一个假消息框塞进对话
    const leak=creatorPage.getSnapshot().events.filter(e=>e.text.includes('跳轴')).map(e=>{const b=document.createElement('div');b.className='msg';b._k=e.id||(e.time+'|'+e.seat+'|'+e.text);b.textContent=e.text;return b;});
    document.querySelector('#messages').append(...leak);result.aiTalkLeaked=creatorPage.audit();leak.forEach(b=>b.remove());
    box.textContent='看过了，没有跳轴。';result.aiTalkQuotedElsewhere=creatorPage.audit();
    box.textContent='';const fig=document.createElement('creator-agent-card');fig.setAttribute('name','viola');fig.setAttribute('state','waiting:owner');document.querySelector('#members').append(fig);result.secondWaitingFace=creatorPage.audit();fig.remove();
    box.remove();result.clean=creatorPage.audit();return result;})()`);
  for(const k of ['secondInput','questionTwice','internalWords','coreMissing','aiTalkLeaked','secondWaitingFace'])assert(reverse[k].length>0,'页面里故意改坏（'+k+'）却没查出来');
  assert(!reverse.aiTalkQuotedElsewhere.some(p=>p.includes('AI 之间')),'AI 之间那条话的字出现在别处不该算露出：'+JSON.stringify(reverse.aiTalkQuotedElsewhere));
  assert.deepEqual(reverse.clean,[]);

  const replyFlow=await js(`(()=>{const btn=()=>document.querySelector('.msg.pending .reply'),chip=()=>!document.querySelector('#reply-chip').classList.contains('hidden'),shown=b=>b.getClientRects().length>0;
    const r={chipAtStart:chip(),buttonAtStart:shown(btn())};document.querySelector('#reply-cancel').click();r.chipAfterCancel=chip();r.buttonAfterCancel=shown(btn());
    btn().click();r.chipAfterReply=chip();r.buttonAfterReply=shown(btn());return r;})()`);
  assert.deepEqual(replyFlow,{chipAtStart:true,buttonAtStart:false,chipAfterCancel:false,buttonAfterCancel:true,chipAfterReply:true,buttonAfterReply:false});
  await js("document.querySelector('#prompt').value='用近景。';document.querySelector('#composer').requestSubmit();");
  await wait("creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.some(s=>s.seat==='viola'&&s.code==='working'&&s.line.startsWith('在干活'))");
  await wait("document.querySelector('#members .bw-card.bw-st-work')!==null");
  const workingFigures=await js(FIGURES);
  const violaNow=workingFigures.mem.find(f=>f.seat==='viola');
  assert(violaNow&&violaNow.cls.includes('bw-st-work')&&violaNow.dot.startsWith('在干活'),'Viola的工牌应该画成在干活：'+JSON.stringify(violaNow));
  assert(workingFigures.msgs.every(f=>f.still&&!f.badge),'没人等你时对话里不该有角标');
  await wait("document.querySelector('#typing creator-agent-card[name=viola]')!==null");
  const activeState=await js("document.querySelector('#typing creator-agent-card[name=viola]').getAttribute('state')");
  assert(/^working:(write|read|run|look|tool|say)?$/.test(activeState),'给小人的应该是核心状态码拼的：'+activeState);
  const motion=await js(`(()=>{const parts=sel=>[...document.querySelectorAll(sel)];
    const moving=sel=>parts(sel).some(e=>{const c=getComputedStyle(e);return c.animationName!=='none'&&c.animationPlayState!=='paused';});
    const b=document.querySelector('#figure-motion');const r={reduce:matchMedia('(prefers-reduced-motion: reduce)').matches,label:b.innerText,pressed:b.getAttribute('aria-pressed'),memberMoving:moving('#typing .figure-slot .xr *')};
    b.click();r.offLabel=b.innerText;r.offPressed=b.getAttribute('aria-pressed');r.anyMovingWhenOff=moving('.figure-slot .xr *');let saved=null;try{saved=localStorage.getItem('creator-figure-motion');}catch{}r.saved=saved;
    b.click();r.backMoving=moving('#typing .figure-slot .xr *');try{r.savedBack=localStorage.getItem('creator-figure-motion');}catch{}return r;})()`);
  assert(motion.reduce&&motion.memberMoving&&motion.label==='关掉头像动画'&&motion.pressed==='true','系统要求少动画时小人默认也要动：'+JSON.stringify(motion));
  assert(!motion.anyMovingWhenOff&&motion.offLabel==='打开头像动画'&&motion.offPressed==='false'&&motion.saved==='off','关掉以后小人应该全部停下：'+JSON.stringify(motion));
  assert(motion.backMoving&&motion.savedBack==='on','再打开小人应该接着动：'+JSON.stringify(motion));
  const sameNode=await js(`(async()=>{const c=document.querySelector('#typing creator-agent-card[name=viola]');const x0=c.querySelector('.xr');const r0=creatorPage.getSnapshot().revision;
    for(let i=0;i<40&&creatorPage.getSnapshot().revision===r0;i++)await new Promise(r=>setTimeout(r,100));return {revisionChanged:creatorPage.getSnapshot().revision!==r0,same:c.querySelector('.xr')===x0||!c.isConnected};})()`);
  assert(sameNode.same,'核心刷新后Viola的小人被重画了，动作会从头开始');
  assert.equal(await js("document.querySelectorAll('.msg.pending').length"),0);
  const workingCpu=await cpu(2000);
  await shot('项目页_干活中_浅色','light','project');await shot('项目页_干活中_深色','dark','project');
  await js("creatorPage.theme('light')");
  const rect=await js(`(()=>{const a=document.querySelector('.members');a.style.cssText='position:fixed;right:0;top:0;width:264px;height:330px;transform:scale(2.5);transform-origin:top right;z-index:60;background:var(--layer);box-shadow:0 0 0 1px var(--divider)';
    const r=a.getBoundingClientRect();return {x:Math.max(0,Math.floor(r.x)),y:Math.max(0,Math.floor(r.y)),width:Math.min(1280,Math.ceil(r.width)),height:Math.min(900,Math.ceil(r.height))};})()`);
  await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(500);
  const zoomed=await win.webContents.capturePage(rect,{stayHidden:true,stayAwake:true});fs.writeFileSync(path.join(out,'成员列表_放大.png'),zoomed.toPNG());
  await js("document.querySelector('.members').style.cssText=''");
  const memberLine=await js("document.querySelector('#members .bw-card.bw-st-work').innerText");
  const busySend=await js("({busy:creatorPage.getSnapshot().busy,disabled:document.querySelector('#submit').disabled})");
  assert.deepEqual(busySend,{busy:true,disabled:false},'AI 干活时发送键不该被拦');
  await js("document.querySelector('#prompt').value='开场再加一个空镜。';document.querySelector('#composer').requestSubmit();");
  const busySent=await js(`(async()=>{const r={};for(let i=0;i<30;i++){await new Promise(r=>setTimeout(r,50));const d=document.querySelector('#dock').innerText,n=document.querySelector('#sent-note');
      if(!n.classList.contains('hidden')||/已发给|还没确认|收得到|会看到|已读|打断/.test(d)){r.said=d;break;}}
    r.placeholder=document.querySelector('#prompt').placeholder;r.inChat=document.querySelector('#messages').textContent.includes('开场再加一个空镜');return r;})()`);
  assert(!busySent.said&&busySent.inChat&&!/收得到|会看到/.test(busySent.placeholder),'发出后说话框上面不该再说话：'+JSON.stringify(busySent));
  await audit('干活中发消息');
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle') && creatorPage.getSnapshot().for_owner.length===0",600);
  assert(await js("document.querySelector('#messages').textContent.includes('开场再加一个空镜')"),'干活时发的话应该进了对话');
  assert.equal(await js("document.querySelector('#sent-note').classList.contains('hidden')"),true,'对方停下以后说明应该收起');
  const fakeSend=async(reply,ready)=>{const orig=bridge.call;bridge.call=async function(method,params){if(method==='ask'){bridge.call=orig;return {submitted:true,delivery:{message:'它这一步做完就会看到。',interruptsTurn:false,mayRequireExtraRound:true},...reply};}return orig.call(this,method,params);};
    try{await js("document.querySelector('#prompt').value='片尾加字幕。';document.querySelector('#composer').requestSubmit();");
      try{await wait(ready+"&&!document.querySelector('#submit').disabled",50);}catch(e){throw Error(e.message+' 页面记的说明：'+JSON.stringify(await js('creatorPage.sentNote()')));}
      return await js("({note:document.querySelector('#sent-note').innerText,hidden:document.querySelector('#sent-note').classList.contains('hidden'),bad:document.querySelector('#sent-note').classList.contains('bad'),draft:document.querySelector('#prompt').value,labels:[...document.querySelectorAll('#messages .msg.sending .tm')].map(e=>e.innerText)})");}finally{bridge.call=orig;}};
  const notSent=await fakeSend({status:'blocked',why:'台子正好停了，这句话没有递到，请再发一次。'},"document.querySelector('#sent-note').innerText.includes('没递到')");
  assert(notSent.note.startsWith('没递到')&&notSent.bad&&notSent.draft==='片尾加字幕。'&&!notSent.note.includes('已发'),'核心说没递到，页面不能说已发、话要留在框里：'+JSON.stringify(notSent));
  await audit('没递到');
  const unsureSend=await fakeSend({status:'crashed',why:'台子在办这件事时停了，不知道办成没有。看一下对话再决定要不要再发一次。'},"[...document.querySelectorAll('#messages .msg.sending .tm')].some(e=>e.innerText==='未确认送达')");
  assert(unsureSend.hidden&&unsureSend.draft===''&&!unsureSend.note.includes('没递到'),'crashed 是说不准：不说没递到、话不放回框里：'+JSON.stringify(unsureSend));
  const pendingSend=await fakeSend({status:'pending',why:'还没确认递到。'},"[...document.querySelectorAll('#messages .msg.sending .tm')].some(e=>e.innerText==='发送中')");
  assert(pendingSend.hidden&&pendingSend.labels.includes('发送中')&&pendingSend.draft==='','核心还没回话：说话框上面不说，那条气泡标「发送中」：'+JSON.stringify(pendingSend));
  await pause(1500);assert(await js("[...document.querySelectorAll('#messages .msg.sending .tm')].some(e=>e.innerText==='发送中')&&document.querySelector('#sent-note').classList.contains('hidden')"),'这句话没真的进对话，气泡不能自己摘掉「发送中」');
  await js("document.querySelector('#prompt').value='片尾加字幕。';document.querySelector('#composer').requestSubmit();");
  await wait("document.querySelectorAll('#messages .msg.sending').length===0&&document.querySelector('#sent-note').classList.contains('hidden')&&document.querySelector('#prompt').value===''",200);
  const pendingSettled=await js("creatorPage.sentNote()");assert.equal(pendingSettled,null,'原话进了对话，什么说明都不该留');
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",600);
  await js("creatorPage.page('home')");
  const homeSendBefore=await js("creatorPage.getSnapshot().eventTotal");
  await js("(()=>{const p=document.querySelector('#home-prompt');p.value='首页说一句：把镜头说明再顺一遍。';p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#home-submit').click();})()");
  await wait("document.querySelector('#project-page:not(.hidden)')&&document.querySelector('#messages').textContent.includes('把镜头说明再顺一遍')",100);
  await wait("creatorPage.getSnapshot().seatStates.some(s=>s.seat==='viola'&&(s.code==='working'||s.code==='starting'))",100);
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",600);
  const homeSend=await js(`(()=>{const msgs=[...document.querySelectorAll('#messages .msg')];const i=msgs.findIndex(m=>m.textContent.includes('把镜头说明再顺一遍'));
    return {mine:i>=0&&msgs[i].classList.contains('mine'),reply:msgs.slice(i+1).filter(m=>!m.classList.contains('mine')).map(m=>m.textContent).join('\\n'),events:creatorPage.getSnapshot().eventTotal,homeBox:document.querySelector('#home-prompt').value,prompt:document.querySelector('#prompt').value};})()`);
  assert(homeSend.mine&&homeSend.reply.includes('镜头说明已经写好')&&homeSend.events>homeSendBefore&&homeSend.homeBox===''&&homeSend.prompt==='','首页发的话应该进了项目、Viola回了话：'+JSON.stringify(homeSend));
  const mdReply=await js(`(()=>{const m=[...document.querySelectorAll('#messages .msg:not(.mine)')].filter(m=>m.textContent.includes('镜头说明已经写好')).pop();const t=m&&m.querySelector('.mt');if(!t)return null;
    return {strong:[...t.querySelectorAll('strong')].map(e=>e.textContent),code:[...t.querySelectorAll('code')].map(e=>e.textContent),text:t.textContent,stars:t.textContent.includes('**')||t.textContent.includes(String.fromCharCode(96)),
      tags:[...new Set([...t.querySelectorAll('*')].map(e=>e.tagName))],links:t.querySelectorAll('a,[href],[onclick]').length,
      table:(()=>{const w=t.querySelector('.md-tw'),b=m.querySelector('.bubble').getBoundingClientRect(),c=document.querySelector('#chat').getBoundingClientRect();if(!w)return null;w.scrollIntoView({block:'nearest'});
        return {cells:w.querySelectorAll('td').length,heads:[...w.querySelectorAll('th')].map(e=>e.textContent),scrolls:w.scrollWidth>w.clientWidth,clipped:['auto','scroll'].includes(getComputedStyle(w).overflowX),insideBubble:w.getBoundingClientRect().right<=b.right+1,bubbleInside:b.right<=c.right+1,bubbleWidth:Math.round(b.width),pageOverflow:document.documentElement.scrollWidth>document.documentElement.clientWidth,chatOverflow:document.querySelector('#chat').scrollWidth>document.querySelector('#chat').clientWidth+1};})()};})()`);
  assert(mdReply&&mdReply.strong.includes('镜头说明')&&mdReply.code.includes('镜头说明.txt')&&!mdReply.stars&&mdReply.text.includes('镜头_01_A.mov 和 *.txt 原样')&&mdReply.links===0
    &&mdReply.table&&mdReply.table.cells===8&&mdReply.table.heads.join()==='镜头,A机,B机,C机'&&mdReply.table.clipped&&mdReply.table.insideBubble&&mdReply.table.bubbleInside&&!mdReply.table.pageOverflow&&!mdReply.table.chatOverflow,
    'AI 答复里的 Markdown 要显示成样子、记号不露、文件名原样：'+JSON.stringify(mdReply));
  const rawKept=await js("['owner','desk'].map(seat=>{const n=message({type:'msg',seat,name:'测试',how:'say',text:'**原样** _原样_ '+String.fromCharCode(96)+'代码'+String.fromCharCode(96)+' ~~删~~'},null),t=n.querySelector('.mt')||n.querySelector('.sysline');return {seat,text:t.textContent,styled:t.querySelectorAll('strong,em,s,code').length};})");
  assert(rawKept.every(r=>r.text==='**原样** _原样_ `代码` ~~删~~'&&r.styled===0),'软件和用户的字要原样：'+JSON.stringify(rawKept));
  const mdAudit=await js("creatorPage.audit()");assert(Array.isArray(mdAudit)&&!mdAudit.some(p=>p.includes('出现了')||p.includes('露在默认视图')),'页面自查不该因为 Markdown 记号认不出问题：'+JSON.stringify(mdAudit));
  await shot('首页发话以后_浅色','light','project');
  await wait("document.querySelectorAll('#files .fp-row').length>0",100);
  const before=await js("[...document.querySelectorAll('#files .fp-row')].map(r=>r.dataset.path)");
  const fileRow=await js("(()=>{const r=[...document.querySelectorAll('#files .fp-row')].find(r=>!r.classList.contains('dir')&&r.dataset.kind!=='video');if(!r)return null;document.querySelector('#prompt').value='';r.click();return r.dataset.path;})()");
  assert(fileRow,'资源管理器里应该有文件：'+JSON.stringify(before));
  const pvBtn=label=>`[...document.querySelectorAll('.pv:not(.hidden) .pv-acts button')].find(b=>b.textContent===${JSON.stringify(label)})`;
  await wait(`!!${pvBtn('在输入框里提到它')}`,50);
  assert.equal(await js("document.querySelector('#prompt').value"),'','点文件是在软件里看，不该往说话框里塞');
  await js(`${pvBtn('在输入框里提到它')}.click()`);
  await wait("document.querySelector('#prompt').value!==''",50).catch(()=>{});
  assert.equal(await js("document.querySelector('#prompt').value"),'@「'+fileRow+'」 ','预览上点「在输入框里提到它」应该把 @「路径」放进输入框');
  {const vid=await js("(()=>{const r=[...document.querySelectorAll('#files .fp-row')].find(r=>r.dataset.kind==='video');if(!r)return null;document.querySelector('#prompt').value='';r.click();return r.dataset.path;})()");
    assert(vid,'资源管理器里应该有视频：'+JSON.stringify(before));
    await wait(`!!${pvBtn('边看边记')}`,50);await js(`${pvBtn('边看边记')}.click()`);
    await wait("!document.querySelector('#review-page').classList.contains('hidden')&&!!ReviewUI.state()&&ReviewUI.state().cant",100);
    assert.equal(await js("document.querySelector('#prompt').value"),'','点视频不该往说话框里放东西');
    assert(await js("document.querySelector('#review-page .rv-cant').textContent.includes('放不了')"),'放不了的视频要照实说');
    assert.deepEqual(await js('creatorPage.audit()'),[],'看片页自查没过');
    await js("document.querySelector('#review-page .rv-back').click()");
    await wait("!document.querySelector('#project-page').classList.contains('hidden')",50);}
  const typed=fileRow.split('/').pop().slice(0,2);
  await pause(300);   // 刚从看片页回来，后台还在读文件的来历，找文件要排在它后面；等一下再打，菜单出来的快慢才稳
  await js("(()=>{const p=document.querySelector('#prompt');p.value='看一下 @'+"+JSON.stringify(typed)+";p.setSelectionRange(p.value.length,p.value.length);p.dispatchEvent(new Event('input',{bubbles:true}));})()");
  await wait("document.querySelectorAll('.fp-menu:not(.hidden) .fp-hit').length>0",50).catch(async e=>{
    throw Error(e.message+'：'+JSON.stringify(await js("({value:document.querySelector('#prompt').value,caret:document.querySelector('#prompt').selectionStart,focus:document.activeElement&&(document.activeElement.id||document.activeElement.className),menu:document.querySelector('.fp-menu')&&document.querySelector('.fp-menu').className,menuText:document.querySelector('.fp-menu')&&document.querySelector('.fp-menu').textContent.slice(0,200),page:creatorPage.getSnapshot()&&creatorPage.getSnapshot().folder})")));});
  await js("document.querySelector('#prompt').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}))");
  const picked=await js("document.querySelector('#prompt').value");
  assert(/^看一下 @「[^」]+」 $/.test(picked)&&picked.includes(typed),'打 @ 选中的文件应该放进说话框：'+picked);
  assert.equal(await js("creatorPage.getSnapshot().busy"),false,'按回车选文件不该把话发出去');
  await js("document.querySelector('#prompt').value=''");
  const refMarks=await js("(async()=>{const box=document.createElement('div');box.append(FilesPanel.textWithRefs('看 @「'+"+JSON.stringify(fileRow)+"+'」和 @「没有这个文件.mov」和 @「../外面.txt」'));document.body.append(box);await FilesPanel.mark(box);const r=[...box.querySelectorAll('.fref')].map(c=>[c.dataset.ref,c.dataset.state,c.innerText]);box.remove();return r;})()");
  assert.deepEqual(refMarks.map(r=>r[1]),['ok','missing','outside'],'指的文件在不在要如实标：'+JSON.stringify(refMarks));
  assert(refMarks[1][2].includes('找不到了'),'不在的文件要说出来：'+JSON.stringify(refMarks));
  await js("creatorPage.refresh(true)");await pause(300);
  assert.deepEqual(await js("[...document.querySelectorAll('#files .fp-row')].map(r=>r.dataset.path)"),before,'放进说话框只是指过去，项目里不该多出文件');
  await js("(()=>{const m=document.createElement('div');m.id='ref-live';m.append(FilesPanel.textWithRefs('看 @「'+"+JSON.stringify(fileRow)+"+'」'));document.querySelector('#messages').append(m);})()");
  await js("FilesPanel.mark(document.querySelector('#messages'))");
  assert.equal(await js("document.querySelector('#ref-live .fref').dataset.state"),'ok','文件还在时应该是正常的');
  const projectDir=await js("creatorPage.getSnapshot().folder");const real=path.join(projectDir,...fileRow.split('/')),moved=real+'.改名';
  fs.renameSync(real,moved);
  try{await wait("document.querySelector('#ref-live .fref').dataset.state==='missing'",80);}
  finally{fs.renameSync(moved,real);}
  await wait("document.querySelector('#ref-live .fref').dataset.state==='ok'",80);
  await js("document.querySelector('#ref-live').remove()");
  await js("(()=>{const p=document.querySelector('#prompt');p.value='听一下 @「旁白.wav」 开头那句';p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#composer').requestSubmit();})()");
  try{await wait("document.querySelector('#prompt').value===''",50);}
  catch(e){throw Error('指文件的那句没发出去：'+JSON.stringify(await js("({prompt:document.querySelector('#prompt').value,submitDisabled:document.querySelector('#submit').disabled,error:document.querySelector('#error').classList.contains('hidden')?'':document.querySelector('#error-text').textContent,note:document.querySelector('#sent-note').textContent,busy:creatorPage.getSnapshot().busy,forOwner:creatorPage.getSnapshot().for_owner.length,notice:document.querySelector('#notice').textContent,menuOpen:!document.querySelector('.fp-menu').classList.contains('hidden')})")));}
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",600);
  const savedChip="(()=>{const c=[...document.querySelectorAll('#messages .msg.mine:not(.sending) .fref')].filter(c=>c.dataset.ref==='旁白.wav').pop();return c?{state:c.dataset.state,bad:c.classList.contains('bad'),text:c.textContent,title:c.title}:null;})()";
  await wait("[...document.querySelectorAll('#messages .msg.mine:not(.sending) .fref')].some(c=>c.dataset.ref==='旁白.wav')",100);
  await js("FilesPanel.mark(document.querySelector('#messages'))");
  assert.equal((await js(savedChip)||{}).state,'ok','刚发出去时指的文件应该是正常的：'+JSON.stringify(await js(savedChip)));
  let inPlace=null;const notes=path.join(projectDir,'旁白.wav'),notesBody=fs.readFileSync(notes);
  try{fs.appendFileSync(notes,Buffer.alloc(32));await js("FilesPanel.mark(document.querySelector('#messages'))");inPlace=await js(savedChip);}
  finally{fs.writeFileSync(notes,notesBody);}
  assert(inPlace&&inPlace.state==='edited'&&!inPlace.text.includes('改过')&&inPlace.title.includes('改过')&&!inPlace.bad,'原地改了：小块不挂尾巴、悬停说改过：'+JSON.stringify(inPlace));
  const notesTmp=path.join(projectDir,'旁白.wav.临时');
  fs.writeFileSync(notesTmp,Buffer.concat([notesBody,Buffer.alloc(64)]));fs.renameSync(notesTmp,notes);
  let saved=null;
  try{await js("FilesPanel.mark(document.querySelector('#messages'))");saved=await js(savedChip);}
  finally{fs.writeFileSync(notesTmp,notesBody);fs.renameSync(notesTmp,notes);}
  assert(saved&&saved.state==='rewritten'&&!saved.bad&&!saved.text.includes('重新存过')&&saved.title.includes('重新存过')&&!saved.title.includes('换成另一个'),'编辑器存盘以后不该说换了文件（小块不挂尾巴，悬停说重新存过）：'+JSON.stringify(saved));
  for(const c of [saved,inPlace])assert(!/AI|读到|读的是/.test(c.text)&&c.title.includes('不知道 AI 读的是哪一版'),'小块不该替 AI 说读到了哪一版：'+JSON.stringify(c));
  const walk=dir=>{const out=[];const go=(d,rel)=>{for(const e of fs.readdirSync(d,{withFileTypes:true})){const r=rel?rel+'/'+e.name:e.name;if(r==='.creator')continue;const st=fs.statSync(path.join(d,e.name));out.push(r+(e.isDirectory()?'/':'|'+st.size));if(e.isDirectory())go(path.join(d,e.name),r);}};go(dir,'');return out.sort();};
  const treeBefore=walk(projectDir);
  const kinds=await js("Object.fromEntries([...document.querySelectorAll('#files .fp-row')].map(r=>[r.dataset.path,[r.dataset.kind,!!r.querySelector('.fp-ic svg, .fp-ic img')]]))");
  assert.deepEqual([kinds['封面.png'],kinds['坏视频.mp4'],kinds['旁白.wav'],kinds['镜头说明.txt'],kinds['素材']],[['image',true],['video',true],['audio',true],['text',true],['dir',true]],'文件前面应该有类型图标：'+JSON.stringify(kinds));
  assert(Object.values(kinds).every(k=>k[1]),'每一行都要有图标：'+JSON.stringify(kinds));
  await wait("(()=>{const i=document.querySelector('#files .fp-row[data-path=\"封面.png\"] .fp-ic img');return !!i&&i.complete&&i.naturalWidth>0;})()",150);
  const thumbSafety=await js("Promise.all(['坏视频.mp4','../外面.png','镜头说明.txt','.creator/x.png','素材'].map(p=>creator.thumb(p)))");
  assert.deepEqual(thumbSafety,[null,null,null,null,null],'坏视频、项目外、非图片、隐藏目录、文件夹都不该给缩略图：'+JSON.stringify(thumbSafety));
  assert(await js("!!document.querySelector('#files .fp-row[data-path=\"坏视频.mp4\"] .fp-ic svg')"),'取不到缩略图的视频应该还是图标');
  let asked=0;const origGet=thumbs.get.bind(thumbs);thumbs.get=(f,r)=>{asked++;return origGet(f,r);};
  const helperPid=thumbs.helperPid();
  assert(helperAtStart===1&&thumbs.started===1&&helperPid,'缩略图辅助进程应该在软件启动时就起好、只起一次：'+JSON.stringify({helperAtStart,started:thumbs.started,helperPid}));
  try{const t0=Date.now();await js("document.querySelector('#files .fp-row[data-path=\"素材\"]').click()");await wait("FilesPanel.rows().filter(r=>r.path&&r.path.startsWith('素材/')).length===120",50);
    const expandMs=Date.now()-t0;await pause(2500);
    const manyThumbs={expandMs,asked,drawn:await js("document.querySelectorAll('#files .fp-row').length"),shown:await js("document.querySelectorAll('#files .fp-row[data-path^=\"素材/\"] .fp-ic img').length")};
    assert(manyThumbs.asked>0&&manyThumbs.asked<40&&manyThumbs.shown>0&&manyThumbs.drawn<60,'120 张图只该画、只该要看得见的那些：'+JSON.stringify(manyThumbs));
    thumbs.manyThumbs=manyThumbs;
  }finally{thumbs.get=origGet;}
  const settle="new Promise(r=>setTimeout(r,160))";
  const rootAfter=await js("(async()=>{const h=document.querySelector('#files');h.scrollTop=h.scrollHeight;h.dispatchEvent(new Event('scroll'));await "+settle+";const p=FilesPanel.rows().map(r=>r.path);const v=!!document.querySelector('#files .fp-row[data-path=\"镜头说明.txt\"]');h.scrollTop=0;h.dispatchEvent(new Event('scroll'));await "+settle+";return {listed:p.includes('镜头说明.txt')&&p.includes('封面.png'),visible:v};})()");
  assert(rootAfter.listed&&rootAfter.visible,'展开大文件夹以后根目录的文件要还在、滚到底看得见：'+JSON.stringify(rootAfter));
  await shot('项目页_资源管理器_浅色','light','project');await shot('项目页_资源管理器_深色','dark','project');
  await js("document.querySelector('#files .fp-row[data-path=\"素材\"]').click()");
  assert.deepEqual(walk(projectDir),treeBefore,'缩略图不该往项目文件夹里写任何东西');
  assert(!(await js("document.querySelector('#file-note').textContent")).includes('点文件在软件里看'),'有文件时文件栏下面不再挂那句常驻旁白');
  assert((await js("document.querySelector('#at-file').title")).match(/也可以打 @|输入 @/),'说话框里的 @ 按钮要说可以直接输入 @');
  await js("(()=>{const p=document.querySelector('#prompt');p.value='帮我看看';p.focus();p.setSelectionRange(4,4);document.querySelector('#at-file').dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));document.querySelector('#at-file').click();})()");
  await wait("!document.querySelector('.fp-menu').classList.contains('hidden')",50);
  const atButton={value:await js("document.querySelector('#prompt').value"),focused:await js("document.activeElement===document.querySelector('#prompt')"),label:await js("document.querySelector('#at-file').getAttribute('aria-label')")};
  assert(atButton.value==='帮我看看@'&&atButton.focused,'点说话框里的 @ 按钮要放进一个 @ 并打开找文件的菜单：'+JSON.stringify(atButton));
  await js("(()=>{const p=document.querySelector('#prompt');p.value='';p.dispatchEvent(new Event('input',{bubbles:true}));})()");
  const bigDir=path.join(projectDir,'大文件夹'),longName='第三场_河边_黄昏_长镜头_推轨_备选二_导演版_最终确认版_镜头_1999.txt';
  fs.mkdirSync(bigDir);let bigCheck=null;
  try{
    for(let i=0;i<2499;i++)fs.writeFileSync(path.join(bigDir,'镜头_'+String(i).padStart(4,'0')+'.txt'),'');
    fs.writeFileSync(path.join(bigDir,longName),'');
    await js("creatorPage.refresh(true)");await wait("!!document.querySelector('#files .fp-row[data-path=\"大文件夹\"]')",50);
    const t1=Date.now();await js("document.querySelector('#files .fp-row[data-path=\"大文件夹\"]').click()");
    await wait("FilesPanel.rows().some(r=>r.more==='大文件夹')",80);const bigExpandMs=Date.now()-t1;
    const rowsNow="(()=>{const r=FilesPanel.rows();return {big:r.filter(x=>x.path&&x.path.startsWith('大文件夹/')).length,more:r.find(x=>x.more==='大文件夹')||null,root:r.some(x=>x.path==='镜头说明.txt'),drawn:document.querySelectorAll('#files .fp-row').length};})()";
    const page1=await js(rowsNow);
    assert(page1.big===1000&&page1.more&&page1.more.left===1500&&page1.root&&page1.drawn<60,'大文件夹先列一千项、末尾说还有多少，根目录还在，只画几十行：'+JSON.stringify(page1));
    win.setContentSize(1280,1400);
    await wait("document.querySelector('#files').clientHeight>600",50);
    const tall=await js("new Promise(ok=>{setTimeout(()=>ok({noFrame:true}),3000);requestAnimationFrame(()=>requestAnimationFrame(()=>{const h=document.querySelector('#files'),i=Math.min(FilesPanel.rows().length-1,Math.floor((h.scrollTop+h.clientHeight-15)/30)),r=FilesPanel.rows()[i];ok({i,clientHeight:h.clientHeight,drawn:!!h.querySelector(r.more!==undefined?'.fp-more':'.fp-row[data-path=\"'+CSS.escape(r.path)+'\"]')});}));})");
    win.setContentSize(1280,900);await pause(300);
    assert(!tall.noFrame,'窗口拉高以后 3 秒都没有下一帧，没法核文件栏');assert(tall.drawn&&tall.clientHeight>600,'窗口拉高以后文件栏最下面那行要画出来：'+JSON.stringify(tall));
    await js("(()=>{const p=document.querySelector('#prompt');p.value='帮我看看@镜头_2498';p.focus();p.setSelectionRange(p.value.length,p.value.length);p.dispatchEvent(new Event('input',{bubbles:true}));})()");
    await wait("[...document.querySelectorAll('.fp-menu:not(.hidden) .fp-hit .fp-path')].some(e=>e.textContent==='大文件夹/镜头_2498.txt')",50);
    await js("(()=>{const p=document.querySelector('#prompt');p.value='结果发到 abc@qq.com';p.setSelectionRange(p.value.length,p.value.length);p.dispatchEvent(new Event('input',{bubbles:true}));})()");
    await pause(500);
    assert(await js("document.querySelector('.fp-menu').classList.contains('hidden')"),'打邮箱不该出找文件的菜单');
    await js("(()=>{const p=document.querySelector('#prompt');p.value='';p.dispatchEvent(new Event('input',{bubbles:true}));})()");
    for(let k=0;k<4;k++){
      const left=await js("(async()=>{const r=FilesPanel.rows();const i=r.findIndex(x=>x.more==='大文件夹');if(i<0)return 0;const h=document.querySelector('#files');h.scrollTop=Math.max(0,i*30-60);h.dispatchEvent(new Event('scroll'));for(let n=0;n<40&&!document.querySelector('#files .fp-more[data-more=\"大文件夹\"]');n++)await new Promise(z=>setTimeout(z,25));const b=document.querySelector('#files .fp-more[data-more=\"大文件夹\"]');if(!b)return -1;b.click();return r[i].left;})()");
      assert(left>=0,'「再列」那一行滚到了却没画出来');if(!left)break;
      await wait("!FilesPanel.rows().some(r=>r.more==='大文件夹'&&r.left==="+left+")",80);
    }
    const all=await js(rowsNow);
    assert(all.big===2500&&!all.more&&all.root&&all.drawn<60,'点了「再列」以后两千五百项都在、根目录还在、还是只画几十行：'+JSON.stringify(all));
    const prof=process.env.CREATOR_SWEEP_PROFILE?win.webContents.debugger:null,traced=[];let traceDone=null;
    if(prof){try{prof.attach('1.3');}catch(e){}
      prof.on('message',(e,method,params)=>{if(method==='Tracing.dataCollected')traced.push(...params.value);if(method==='Tracing.tracingComplete'&&traceDone)traceDone();});
      await prof.sendCommand('Tracing.start',{categories:'devtools.timeline,disabled-by-default-devtools.timeline,disabled-by-default-devtools.timeline.invalidationTracking,disabled-by-default-devtools.timeline.stack',transferMode:'ReportEvents'});
      await prof.sendCommand('Profiler.enable');await prof.sendCommand('Profiler.setSamplingInterval',{interval:500});await prof.sendCommand('Profiler.start');}
    const sweep=await js(`(async()=>{const h=document.querySelector('#files'),long=[];const po=new PerformanceObserver(l=>l.getEntries().forEach(e=>long.push(Math.round(e.duration))));po.observe({type:'longtask'});
      const rows=FilesPanel.rows(),steps=60,miss=[];let maxDrawn=0,worst=0;
      for(let s=0;s<=steps;s++){const t=performance.now();h.scrollTop=(h.scrollHeight-h.clientHeight)*s/steps;h.dispatchEvent(new Event('scroll'));await new Promise(r=>setTimeout(r,140));
        const mid=Math.min(rows.length-1,Math.floor((h.scrollTop+h.clientHeight/2)/30)),want=rows[mid];const sel=want.more!==undefined?'.fp-more[data-more="'+CSS.escape(want.more)+'"]':'.fp-row[data-path="'+CSS.escape(want.path)+'"]';
        if(!h.querySelector(sel))miss.push(mid);maxDrawn=Math.max(maxDrawn,h.querySelectorAll('.fp-row').length);}
      await new Promise(r=>setTimeout(r,100));po.disconnect();
      const reach=async p=>{const i=rows.findIndex(r=>r.path===p);h.scrollTop=Math.max(0,i*30-60);h.dispatchEvent(new Event('scroll'));await new Promise(r=>setTimeout(r,160));return h.querySelector('.fp-row[data-path="'+CSS.escape(p)+'"]');};
      const last=!!(await reach('大文件夹/镜头_2498.txt'));const lr=await reach('大文件夹/${longName}');
      const nd=lr&&lr.querySelector('.fp-nd'),n2=lr&&lr.querySelector('.fp-n2'),rr=lr&&lr.getBoundingClientRect(),r2=n2&&n2.getBoundingClientRect(),rd=nd&&nd.getBoundingClientRect();
      const longRow=lr&&{diff:nd?nd.textContent:'',diffWhole:!nd||(rd.width>0&&rd.right<=rr.right+0.5&&nd.scrollWidth<=nd.clientWidth+1),tail:n2&&n2.textContent,tailInside:!!r2&&r2.width>0&&r2.right<=rr.right+0.5&&n2.scrollWidth<=n2.clientWidth+1,title:lr.title.includes('大文件夹/${longName}')};
      h.scrollTop=0;h.dispatchEvent(new Event('scroll'));return {miss,maxDrawn,long,last,longRow,total:rows.length};})()`);
    if(prof){const {profile}=await prof.sendCommand('Profiler.stop');fs.writeFileSync(process.env.CREATOR_SWEEP_PROFILE,JSON.stringify(profile));
      const done=new Promise(ok=>{traceDone=ok;setTimeout(ok,20000);});await prof.sendCommand('Tracing.end');await done;
      fs.writeFileSync(process.env.CREATOR_SWEEP_PROFILE+'.trace.json',JSON.stringify(traced));try{prof.detach();}catch(e){}}
    assert(sweep.miss.length===0&&sweep.maxDrawn<60&&sweep.last,'从头滚到尾每一处都要画出来、只画几十行：'+JSON.stringify(sweep));
    assert(sweep.long.every(d=>d<=50),'滚动大文件夹时主线程不该有超过 50 毫秒的长任务：'+JSON.stringify(sweep.long));
    assert(sweep.longRow&&sweep.longRow.diff==='第三场'&&sweep.longRow.diffWhole&&sweep.longRow.tail==='9.txt'&&sweep.longRow.tailInside&&sweep.longRow.title,'长名字要露出不同的那几个字和结尾、悬停能看全：'+JSON.stringify(sweep.longRow));
    const gripBox=await js("(()=>{const r=document.querySelector('#side-grip').getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2),w:Math.round(document.querySelector('.members').getBoundingClientRect().width)};})()");
    win.webContents.sendInputEvent({type:'mouseDown',x:gripBox.x,y:gripBox.y,button:'left',clickCount:1});
    for(let dx=20;dx<=160;dx+=20){win.webContents.sendInputEvent({type:'mouseMove',x:gripBox.x-dx,y:gripBox.y,button:'left',modifiers:['leftButtonDown']});await pause(90);}
    await pause(300);win.webContents.sendInputEvent({type:'mouseUp',x:gripBox.x-160,y:gripBox.y,button:'left',clickCount:1});
    for(let i=0,prev=-1;i<20;i++){await pause(150);const w=await js("Math.round(document.querySelector('.members').getBoundingClientRect().width)");if(w===prev)break;prev=w;}
    const widened=await js("Math.round(document.querySelector('.members').getBoundingClientRect().width)");
    const wideTail=await js(`(async()=>{const h=document.querySelector('#files'),p=${JSON.stringify('大文件夹/'+longName)},i=FilesPanel.rows().findIndex(r=>r.path===p);h.scrollTop=Math.max(0,i*30-60);h.dispatchEvent(new Event('scroll'));await new Promise(r=>setTimeout(r,160));
      const n2=h.querySelector('.fp-row[data-path="'+CSS.escape(p)+'"] .fp-n2');return n2?{full:n2.scrollWidth<=n2.clientWidth+1,text:n2.textContent}:null;})()`);
    assert(wideTail&&wideTail.full,'右边栏拉宽以后长名字的结尾要整段看得到：'+JSON.stringify(wideTail));
    await js("document.querySelector('#side-grip').dispatchEvent(new MouseEvent('dblclick',{bubbles:true}))");await pause(100);
    const restored=await js("Math.round(document.querySelector('.members').getBoundingClientRect().width)");
    assert(widened>=gripBox.w+120&&restored===gripBox.w,'右边栏应该能拖宽、双击恢复：'+JSON.stringify({before:gripBox.w,widened,restored}));
    bigCheck={bigExpandMs,page1,all,sweep,grip:{before:gripBox.w,widened,restored,wideTail}};
  }finally{
    await js("(()=>{const r=document.querySelector('#files .fp-row[data-path=\"大文件夹\"]');if(r&&r.querySelector('.fp-caret').textContent==='▾')r.click();})()").catch(()=>{});
    fs.rmSync(bigDir,{recursive:true,force:true});await js("creatorPage.refresh(true)");await pause(300);
  }
  thumbs.bigCheck=bigCheck;
  const deepDirs=['分类','第一天','上午','机位A','近景','后厨'],deep=path.join(projectDir,...deepDirs);
  const deepNames=['这是一个特别长的现场采访文稿最终修订版本_1999.txt','这是一个特别长的现场采访文稿最终修订版本_2000.txt','这是一个特别长的现场采访文稿最终修订版本二号机位导演剪辑',
    '这是一个特别长的现场采访文稿A版_最终稿.txt','这是一个特别长的现场采访文稿B版_最终稿.txt',
    '甲方_拍摄_A机位_原始素材_最终版本.mp4','甲方_拍摄_B机位_原始素材_最终版本.mp4','乙方_拍摄_A机位_原始素材_最终版本.mp4','乙方_拍摄_B机位_原始素材_最终版本.mp4',
    '这是一个特别长的现场采访文稿A版_初步稿.txt','这是一个特别长的现场采访文稿B版_初步稿.txt'];
  fs.mkdirSync(deep,{recursive:true});let deepCheck=null;
  await js("document.querySelector('#members .bw-wall').style.display='none'");
  try{
    for(const n of deepNames)fs.writeFileSync(path.join(deep,n),'稿');
    for(let i=0;i<40;i++)fs.writeFileSync(path.join(deep,'镜头_'+String(i).padStart(2,'0')+'.txt'),'x');
    await js("creatorPage.refresh(true)");
    for(let i=0;i<deepDirs.length;i++){const rel=deepDirs.slice(0,i+1).join('/');
      await wait("!!document.querySelector('#files .fp-row[data-path=\""+rel+"\"]')",50);await js("document.querySelector('#files .fp-row[data-path=\""+rel+"\"]').click()");}
    const base=deepDirs.join('/');for(const n of deepNames)await wait("!!document.querySelector('#files .fp-row[data-path=\""+base+'/'+n+"\"]')",50);
    deepCheck=await js(`(()=>{const side=Math.round(document.querySelector('.members').getBoundingClientRect().width),h=document.querySelector('#files');return {side,scrollbar:h.scrollHeight>h.clientHeight+1&&h.offsetWidth>h.clientWidth,room:(()=>{const e=h.querySelector('.fp-row[data-path="'+CSS.escape(${JSON.stringify(base)}+'/'+${JSON.stringify(deepNames[3])})+'"] .fp-name');return e&&Math.round(e.getBoundingClientRect().width);})(),
      // 名字用的字在这里实际多宽（素材盘统计按它估），「…」那段最窄多宽
      glyphs:(()=>{const e=h.querySelector('.fp-name'),nm=h.querySelector('.fp-nm'),cv=document.createElement('canvas').getContext('2d'),cs=getComputedStyle(e);cv.font=cs.fontStyle+' '+cs.fontWeight+' '+cs.fontSize+' '+cs.fontFamily;const w=t=>+(cv.measureText(t).width/t.length).toFixed(2);
        return {upper:w('ABCDEFGHIJKLMNOPQRSTUVWXYZ'),lower:w('abcdefghijklmnopqrstuvwxyz'),digit:w('0123456789'),punct:w('_-.()'),cjk:w('镜头机位文稿最终版本拍摄'),ellipsisMin:nm?(parseFloat(getComputedStyle(nm).minWidth)||+(1.1*parseFloat(getComputedStyle(nm).fontSize)).toFixed(2)):null,font:cv.font};})(),rows:${JSON.stringify(deepNames)}.map(n=>{const r=document.querySelector('#files .fp-row[data-path="'+CSS.escape(${JSON.stringify(base)}+'/'+n)+'"]');if(!r)return null;
      const rr=r.getBoundingClientRect(),n1=r.querySelector('.fp-n1'),nd=r.querySelector('.fp-nd'),n2=r.querySelector('.fp-n2'),sz=r.querySelector('.fp-size');
      const whole=e=>!!e&&e.scrollWidth<=e.clientWidth+1&&e.getBoundingClientRect().right<=rr.right-1&&e.getBoundingClientRect().width>0;
      // 名字切成的每一段：一定整段的（fp-nd、fp-n2）要整段在、不压着前一段；可裁的在开头算没有、在中间算「…」，拼成最坏情况下看得到的样子
      const segs=[...r.querySelectorAll('.fp-name>span')],keep=e=>e.classList.contains('fp-nd')||e.classList.contains('fp-n2');
      const keptWhole=segs.every((e,k)=>!keep(e)||whole(e)&&(!k||e.getBoundingClientRect().left>=segs[k-1].getBoundingClientRect().right-0.5));
      return {indent:parseInt(r.style.paddingLeft),head:n1?Math.round(n1.getBoundingClientRect().width):0,diff:nd?nd.textContent:'',diffWhole:keptWhole,tail:n2&&n2.textContent,
        shown:segs.map((e,k)=>keep(e)?e.textContent:k?'…':'').join(''),
        tailWhole:whole(n2)&&keptWhole,
        sizeVisible:!!sz&&sz.clientWidth>0&&sz.lastChild.offsetTop<sz.clientHeight,title:r.title.includes(${JSON.stringify(base)}+'/'+n)};})};})()`);
    const rows=deepCheck.rows,shown=rows.map(x=>x&&x.shown);
    assert(deepCheck.side>=264&&deepCheck.scrollbar&&rows.every(x=>x&&x.tailWhole&&x.diffWhole&&x.title&&!x.sizeVisible&&x.indent===44)&&new Set(shown).size===rows.length
      &&rows[0].tail==='1999.txt'&&rows[1].tail==='2000.txt'&&rows[2].tail==='二号机位导演剪辑'&&rows[3].diff.startsWith('A')&&rows[4].diff.startsWith('B')&&rows[5].shown==='甲…A机位…本.mp4'&&rows[7].shown==='乙…A机位…本.mp4'&&rows[3].shown==='A版_最…稿.txt'&&rows[9].shown==='A版_初…稿.txt',
      '六层目录里的长文件名，默认宽度下一定整段显示的部分要整段在、整个文件夹两两不同：'+JSON.stringify(deepCheck));
  }finally{
    await js("document.querySelector('#members .bw-wall').style.display=''").catch(()=>{});
    await js("(()=>{const r=document.querySelector('#files .fp-row[data-path=\"分类\"]');if(r&&r.querySelector('.fp-caret').textContent==='▾')r.click();})()").catch(()=>{});
    fs.rmSync(path.join(projectDir,'分类'),{recursive:true,force:true});await js("creatorPage.refresh(true)");await pause(300);
  }
  thumbs.deepCheck=deepCheck;
  const gapDir=path.join(projectDir,'缝'),gapNames=['视频1.mp4','视频1_字幕_v1.mp4','视频1_竖屏_v1.mp4','视频2.mp4','视频3.mp4','视频3_字幕_v1.mp4','视频3_竖屏_v2.mp4'];let gapCheck=null;
  try{fs.mkdirSync(gapDir,{recursive:true});for(const n of gapNames)fs.writeFileSync(path.join(gapDir,n),'x');
    await js("document.querySelector('#members .bw-wall').style.display='none'");
    await js("creatorPage.refresh(true)");await wait("!!document.querySelector('#files .fp-row[data-path=\"缝\"]')",50);await js("document.querySelector('#files .fp-row[data-path=\"缝\"]').click()");
    await wait("FilesPanel.rows().some(r=>r.path==='缝/视频1_字幕_v1.mp4')",50);
    await js("(()=>{const h=document.querySelector('#files'),i=FilesPanel.rows().findIndex(r=>r.path==='缝/视频1_字幕_v1.mp4');h.scrollTop=Math.max(0,i*30-30);h.dispatchEvent(new Event('scroll'));})()");
    await wait("!!document.querySelector('#files .fp-row[data-path=\"缝/视频1_字幕_v1.mp4\"]')",50);await pause(200);
    gapCheck=await js(`(()=>{const r=document.querySelector('#files .fp-row[data-path="缝/视频1_字幕_v1.mp4"]'),name=r.querySelector('.fp-name'),segs=[...name.querySelectorAll(':scope>span')];
      const textW=e=>{const g=document.createRange();g.selectNodeContents(e);return g.getBoundingClientRect().width;},w=e=>e.getBoundingClientRect().width,r1=x=>Math.round(x*10)/10;
      return {segs:segs.map(e=>[e.className,e.textContent,r1(w(e)),r1(textW(e))]),used:r1(w(segs[segs.length-1])+segs[segs.length-1].getBoundingClientRect().left-segs[0].getBoundingClientRect().left),room:r1(w(name)),
        widest:r1(Math.max(...segs.map(e=>w(e)-textW(e))))};})()`);
  }finally{
    await js("document.querySelector('#members .bw-wall').style.display=''").catch(()=>{});
    await js("(()=>{const r=document.querySelector('#files .fp-row[data-path=\"缝\"]');if(r&&r.querySelector('.fp-caret').textContent==='▾')r.click();})()").catch(()=>{});
    fs.rmSync(gapDir,{recursive:true,force:true});await js("creatorPage.refresh(true)");await pause(300);
  }
  assert(gapCheck&&gapCheck.segs.some(s=>s[0]==='fp-nm')&&gapCheck.room>=gapCheck.used&&gapCheck.widest<=0.6,
    '地方够时文件名中间不该有空隙（每段的宽要等于字宽）：'+JSON.stringify(gapCheck));
  thumbs.gapCheck=gapCheck;
  const thumbCheck={kinds,manyThumbs:thumbs.manyThumbs,helperPid,safety:thumbSafety,bigFolder:thumbs.bigCheck,deepNames:thumbs.deepCheck,nameGap:thumbs.gapCheck};
  const sideOverflow=await js("['#side-members','#files'].map(q=>{const e=document.querySelector(q);return e.scrollWidth-e.clientWidth;})");
  assert(sideOverflow.every(d=>d<=0),'右边栏有东西比栏宽，会出横向滚动条：'+JSON.stringify(sideOverflow));
  const toggleFit=await js("(()=>{const t=document.querySelector('#ai-toggle'),n=document.querySelector('#notify-btn');return {w:t.scrollWidth,c:t.clientWidth,text:t.textContent,notifyW:n.scrollWidth,notifyC:n.clientWidth};})()");
  assert(toggleFit.w<=toggleFit.c+1&&toggleFit.notifyW<=toggleFit.notifyC+1,'顶上按钮的字放不下：'+JSON.stringify(toggleFit));
  assert(notifier&&Array.isArray(notifier.wouldShow),'自查时拿不到通知那一头');
  const notifyPanel=await js("(async()=>{document.querySelector('#notify-btn').click();for(let i=0;i<40&&!document.querySelector('#settings-page .set-row[data-key=notify]');i++)await new Promise(r=>setTimeout(r,50));const row=document.querySelector('#settings-page .set-row[data-key=notify]');return {open:!document.querySelector('#settings-page').classList.contains('hidden')&&!!row,modes:row?[...row.querySelectorAll('.st-opt')].map(b=>b.dataset.value):[],flash:!!(row&&row.classList.contains('flash')),pop:!!document.querySelector('#notify-pop')};})()");
  assert(notifyPanel.open&&notifyPanel.modes.join()==='all,ask,off'&&!notifyPanel.pop,'「通知」应该打开设置页的通知那一节：'+JSON.stringify(notifyPanel));
  const tryBefore=notifier.wouldShow.length;
  notifyPanel.tried=await js("(async()=>{document.querySelector('#settings-page .set-row[data-key=notify-test] button').click();await new Promise(r=>setTimeout(r,400));const t=document.querySelector('#settings-page .set-row[data-key=notify-test]').innerText;creatorPage.page('project');return t.includes('交给系统发了一条');})()");
  notifyPanel.trySent=notifier.wouldShow.slice(tryBefore).map(n=>n.title);
  assert(notifyPanel.tried&&notifyPanel.trySent.join()==='试发一条：小薇的通知','点「试发一条」应该只记下本来会弹的那一条：'+JSON.stringify(notifyPanel));
  assert.deepEqual(exposeAttempts,[],'自查模式里通知那一头调了系统（或替身）：'+JSON.stringify(exposeAttempts));
  await js("document.querySelector('#ai-toggle').click()");
  const {BrowserWindow}=require('electron');let talk=null;
  for(let i=0;i<100&&!talk;i++){talk=BrowserWindow.getAllWindows().find(w=>w!==win&&w.getTitle().startsWith('AI 之间的对话'));if(!talk)await pause(100);}
  assert(talk,'点了按钮应该开出「AI 之间的对话」窗口');talk.setContentSize(760,820);
  let talkView=null;
  for(let i=0;i<100;i++){talkView=await talk.webContents.executeJavaScript("({rows:[...document.querySelectorAll('#at-rows > *')].map(r=>r.innerText),title:document.querySelector('#win-title').textContent,h1:document.querySelectorAll('h1').length})");if(talkView.rows.length>=2&&talkView.rows.every(t=>t.trim()))break;await pause(100);}
  assert(talkView.title.startsWith('AI 之间的对话')&&talkView.h1===0,'AI 对话窗口的标题只在标题栏写一次：'+JSON.stringify({title:talkView.title,h1:talkView.h1}));
  const talkText=talkView.rows.join('\n');
  assert(talkText.includes('跳轴')&&talkText.includes('Viola')&&talkText.includes('审片'),'AI 对话窗口应该有Viola和审片之间的话：'+JSON.stringify(talkView));
  const talkMd=await talk.webContents.executeJavaScript("(()=>{const t=[...document.querySelectorAll('#at-rows .mt')].find(e=>e.textContent.includes('有没有跳轴'));return t?{strong:[...t.querySelectorAll('strong')].map(e=>e.textContent),stars:t.textContent.includes('**')}:null;})()");
  assert(talkMd&&talkMd.strong.includes('跳轴')&&!talkMd.stars&&!talkText.includes('**'),'AI 对话窗口里的 Markdown 要显示成样子：'+JSON.stringify(talkMd));
  assert(!['帮我把开场镜头整理一下','开场这段用近景','用近景。'].some(t=>talkText.includes(t))&&!/\b(viola|reviewer|owner|desk)\b/.test(talkText),'AI 对话窗口里不该有说给用户的话或席位名：'+JSON.stringify(talkView));
  let talkFig=null;
  for(let i=0;i<50;i++){talkFig=await talk.webContents.executeJavaScript("({figures:document.documentElement.dataset.figures,drawn:[...document.querySelectorAll('creator-agent-card')].filter(c=>c.children.length).length,cards:document.querySelectorAll('creator-agent-card').length})");if(talkFig.cards&&talkFig.drawn===talkFig.cards)break;await pause(100);}
  assert.equal(talkFig.figures,await js("document.documentElement.dataset.figures"),'AI 对话窗口的头像要和主窗口同一套');
  assert(talkFig.cards>0&&talkFig.drawn===talkFig.cards,'AI 对话窗口的头像没画出来：'+JSON.stringify(talkFig));
  fs.writeFileSync(path.join(out,'AI对话窗口_浅色.png'),(await talk.webContents.capturePage()).toPNG());
  await js("document.querySelector('#ai-toggle').click()");await pause(300);
  assert.equal(BrowserWindow.getAllWindows().filter(w=>w!==win).length,1,'再点一次不该开第二个');
  assert.deepEqual(exposeAttempts,[],'自查模式里有代码想把窗口显示出来：'+JSON.stringify(exposeAttempts));
  assert(!talk.isVisible()&&!win.isVisible(),'自查模式里窗口不该可见');
  talk.show();talk.focus();await pause(300);
  const guardReverse={recorded:exposeAttempts.map(a=>a.call),visible:talk.isVisible()};exposeAttempts.length=0;
  assert(guardReverse.recorded.join()==='show,focus'&&!guardReverse.visible,'反向：直接调 show 应该被拦下并记账：'+JSON.stringify(guardReverse));
  await js("creatorPage.showAi(true)");
  const teamTalk=await js("[...document.querySelectorAll('#messages .msg.side')].map(m=>m.textContent).filter(t=>t.includes('跳轴'))");
  await audit('显示AI之间的消息');await shot('项目页_AI之间的消息_浅色','light','project');
  assert(teamTalk.some(t=>t.includes('Viola')&&t.includes('@审片')),'Viola问组员的消息没显示：'+JSON.stringify(teamTalk));
  assert(teamTalk.some(t=>t.includes('审片')&&t.includes('回复 Viola')&&t.includes('没有跳轴')),'组员回答Viola的消息没显示：'+JSON.stringify(teamTalk));
  await js("creatorPage.showAi(false)");
  assert.equal(await js("document.querySelectorAll('#messages .msg.side').length"),0);
  await js("document.querySelector('#prompt').value='请继续整理镜头说明。';document.querySelector('#composer').requestSubmit();");
  await wait("creatorPage.getSnapshot().seatStates.some(s=>s.seat==='viola'&&s.code==='working')",100);
  await wait("!!document.querySelector('#stops:not(.hidden) .stop[data-seat=\"viola\"]')",50);
  assert.equal(await js("document.querySelector('#stops .stop[data-seat=\"viola\"]').textContent"),'让Viola 停下');
  await js("creatorPage.openLog('viola')");
  assert.equal(await js("[...document.querySelectorAll('button')].filter(b=>b.getClientRects().length&&/停下/.test(b.textContent)).length"),1,'「让它停下」只出现一处');
  await js("creatorPage.closeLog()");await shot('项目页_让它停下_浅色','light','project');
  await js("document.querySelector('#stops .stop[data-seat=\"viola\"]').click()");
  const stopLook=await js(`(async()=>{const r={most:0,said:[],t0:Date.now()};const vis=()=>[...document.querySelectorAll('button')].filter(b=>b.getClientRects().length&&/停下|正在停/.test(b.textContent));
    for(let i=0;i<300;i++){r.most=Math.max(r.most,vis().length);const w=document.getElementById('waiting');if(!w.classList.contains('hidden')&&Date.now()-r.t0<3000)r.said.push(w.textContent);
      const s=creatorPage.getSnapshot().seatStates.find(x=>x.seat==='viola');if(s&&s.code==='idle')break;await new Promise(x=>setTimeout(x,100));}return r;})()`);
  assert(stopLook.most===1&&!stopLook.said.length,'按停以后只该有一个停的按钮、3 秒内不出字：'+JSON.stringify(stopLook));
  await wait("creatorPage.getSnapshot().seatStates.some(s=>s.seat==='viola'&&s.code==='idle'&&s.last&&s.last.code==='unfinished')",300);
  await wait("[...document.querySelectorAll('#messages .msg')].pop()?.textContent.includes('没做完')",50);
  for(let i=0;i<30&&!(await js("((document.querySelector('#chat').innerText.match(/没做完/g)||[]).length)===1"));i++)await pause(100);
  const geo=await js("(()=>{try{const c=document.querySelector('#chat'),m=[...document.querySelectorAll('#messages .msg')],r=c.getBoundingClientRect(),l=m.length?m[m.length-1].getBoundingClientRect():null;return {n:m.length,top:c.scrollTop,h:c.scrollHeight,ch:c.clientHeight,lastTop:l&&Math.round(l.top-r.top),lastBottom:l&&Math.round(l.bottom-r.top)};}catch(e){return {err:String(e)};}})()");
  const cancelled={geo,lastMessage:await js("[...document.querySelectorAll('#messages .msg')].pop().textContent"),noticeHidden:await js("document.querySelector('#notice').classList.contains('hidden')"),
    saidTimes:await js("(document.querySelector('#chat').innerText.match(/没做完/g)||[]).length"),cancelHidden:await js("document.querySelector('#stops').classList.contains('hidden')")};
  assert(cancelled.noticeHidden&&cancelled.saidTimes===1&&cancelled.cancelHidden,'取消以后没做完应该只在对话里说一次、按钮收起：'+JSON.stringify(cancelled));
  await audit('取消以后');await js("creatorPage.closeLog()");
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",300);
  const renamed=await js(`(()=>{const s0=creatorPage.getSnapshot(),old=Chat.people(s0.seats,s0.names).get('viola'),NEW='镜头组长';
    const copy=v=>({...v,events:s0.events.slice()});
    const busy=copy({...s0,seatStates:s0.seatStates.map(x=>x.seat==='viola'?{...x,code:'working'}:x)});creatorPage.redraw(busy);creatorPage.openLog('viola');
    const look=()=>({chat:[...document.querySelectorAll('#messages .mh b')].map(b=>b.textContent),members:[...document.querySelectorAll('#members .bw-card[data-seat] .bw-title')].map(e=>e.textContent),
      stops:[...document.querySelectorAll('#stops button')].map(b=>b.textContent),log:document.querySelector('#log-name').textContent});
    const before=look();creatorPage.redraw(copy({...busy,names:{...(s0.names||{}),viola:NEW}}));const after=look();
    creatorPage.closeLog();creatorPage.redraw(copy(s0));return {old,before,after};})()`);
  {const all=v=>[...v.chat,...v.members,...v.stops,v.log],N='镜头组长',O=renamed.old;
    assert(all(renamed.before).includes(O)&&renamed.before.stops.some(t=>t.includes(O)),'改名前各处应该是原来的名字：'+JSON.stringify(renamed));
    assert(!all(renamed.after).some(t=>t===O||t.includes('让'+O))&&renamed.after.members.includes(N)&&renamed.after.chat.includes(N)&&renamed.after.stops.some(t=>t.includes(N))&&renamed.after.log===N,
      '只改称呼以后各处应该一起换成新名字：'+JSON.stringify(renamed));}
  await js("document.querySelector('#messages button.av[data-seat=viola]').click()");
  const log=await js("({open:!document.querySelector('#side-log').classList.contains('hidden'),name:document.querySelector('#log-name').innerText,rows:document.querySelectorAll('#log-rows .lr').length,text:document.querySelector('#log-rows').innerText})");
  assert(log.open&&log.name==='Viola'&&log.rows>=4&&log.text.includes('写了文件 镜头说明.txt'),'干活记录没打开：'+JSON.stringify(log));
  await shot('项目页_干活记录_浅色','light','project');
  const slotCheck=`(async(loosen,which)=>{const style=document.createElement('style');style.textContent=loosen?'.figure-slot{contain:none!important;width:auto!important;height:auto!important}.figure-slot>*{max-width:none!important;max-height:none!important}':'';document.head.append(style);
    const paint=()=>{const c=document.createElement('canvas');c.width=1600;c.height=1600;const g=c.getContext('2d');g.fillStyle='#f4d9b8';g.fillRect(0,0,1600,1600);g.fillStyle='#ffe4c8';g.strokeStyle='#3a2a1a';g.lineWidth=18;g.beginPath();g.arc(800,760,560,0,7);g.fill();g.stroke();for(let i=0;i<400;i++){g.fillStyle='hsl('+(i*13%360)+' 60% 55%)';g.beginPath();g.arc(37*i%1600,91*i%1600,4+i%23,0,7);g.fill();}return c;};
    const all={'消息旁':['#messages .figure-slot','.msg'],'右边栏':['#log-face .figure-slot','#side-log']};const face={'消息旁':'--face-msg','右边栏':'--face-big'};
    const slots=which.map(where=>[where,...all[where]]).map(([where,sel,row])=>{const slot=document.querySelector(sel);return {where,slot,row:slot.closest(row)};});
    const measure=()=>({chat:document.querySelector('#messages').scrollHeight,list:document.querySelector('#members').scrollHeight,each:slots.map(x=>{const a=x.slot.getBoundingClientRect(),b=x.row.getBoundingClientRect();return [x.where,Math.round(a.width),Math.round(a.height),Math.round(b.top),Math.round(b.height)];})});
    const before=measure();const keep=slots.map(x=>[...x.slot.childNodes]);
    const canvases=slots.map(x=>{const c=paint();x.slot.replaceChildren(c);return c;});await new Promise(r=>requestAnimationFrame(()=>r()));
    const withImage=measure();const drawn=canvases.every(c=>c.getContext('2d').getImageData(800,800,1,1).data[3]===255&&Math.round(c.getBoundingClientRect().width)>0);
    slots.forEach(x=>{const d=document.createElement('div');d.style.cssText='width:400px;height:400px;background:#c99';x.slot.replaceChildren(d);});const withBigElement=measure();
    slots.forEach((x,i)=>x.slot.replaceChildren(...keep[i]));style.remove();return {before,withImage,withBigElement,drawn,sizes:which.map(w=>getComputedStyle(document.documentElement).getPropertyValue(face[w]).trim())};})`;
  const slotSwap=await js(slotCheck+'(false,["右边栏"])');
  assert(slotSwap.drawn,'大图没画出来');assert.deepEqual(slotSwap.withImage,slotSwap.before,'头像格换成大图以后排版变了：'+JSON.stringify(slotSwap));
  assert.deepEqual(slotSwap.withBigElement,slotSwap.before,'头像格换成自己撑大的组件以后排版变了：'+JSON.stringify(slotSwap));
  assert.deepEqual(slotSwap.before.each.map(e=>e[1]),slotSwap.sizes.map(Number),'格子大小应该等于 --face-big');
  const slotLoose=await js(slotCheck+'(true,["右边栏"])');
  assert.notDeepEqual(slotLoose.withBigElement,slotLoose.before,'反向：去掉格子的定死大小，换大组件排版就会变（测试抓得到）');
  await js(`(()=>{const paint=()=>{const c=document.createElement('canvas');c.width=1600;c.height=1600;const g=c.getContext('2d');g.fillStyle='#f4d9b8';g.fillRect(0,0,1600,1600);g.fillStyle='#ffe4c8';g.strokeStyle='#3a2a1a';g.lineWidth=18;g.beginPath();g.arc(800,760,560,0,7);g.fill();g.stroke();for(let i=0;i<400;i++){g.fillStyle='hsl('+(i*13%360)+' 60% 55%)';g.beginPath();g.arc(37*i%1600,91*i%1600,4+i%23,0,7);g.fill();}return c;};
    window.__slotKeep=[...document.querySelectorAll('.figure-slot')].map(s=>{const k=[...s.childNodes];s.replaceChildren(paint());return [s,k];});})()`);
  await pause(300);await shot('头像格_换成大图_浅色','light','project');
  await js("window.__slotKeep.forEach(([s,k])=>s.replaceChildren(...k));delete window.__slotKeep;");
  await js("document.querySelector('#log-back').click()");
  const slotSwap2=await js(slotCheck+'(false,["消息旁"])');
  assert(slotSwap2.drawn,'大图没画出来');assert(slotSwap2.before.each.every(e=>e[1]>0),'消息旁的格子应该看得见：'+JSON.stringify(slotSwap2));
  assert.deepEqual(slotSwap2.withImage,slotSwap2.before,'消息旁的头像格换成大图以后排版变了：'+JSON.stringify(slotSwap2));
  assert.deepEqual(slotSwap2.withBigElement,slotSwap2.before,'消息旁的头像格换成自己撑大的组件以后排版变了：'+JSON.stringify(slotSwap2));
  assert.deepEqual(slotSwap2.before.each.map(e=>e[1]),slotSwap2.sizes.map(Number));
  const slotLoose2=await js(slotCheck+'(true,["消息旁"])');
  assert.notDeepEqual(slotLoose2.withBigElement,slotLoose2.before,'反向：去掉定死大小，消息旁也测得出变化');
  slotSwap.inChatAndList=slotSwap2;
  assert.equal(await js("document.querySelector('#side-log').classList.contains('hidden')"),true);
  await js("creatorPage.showAi(true)");await js("document.querySelector('#messages button.av[data-seat=reviewer]').click()");
  assert.equal(await js("document.querySelector('#log-name').innerText"),'审片');await js("creatorPage.showAi(false)");
  await js("creatorPage.closeLog()");
  await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents[1].folder)})`);
  assert.equal(await js("document.querySelectorAll('#messages .msg').length"),0);
  assert.equal(await js("document.querySelector('#empty').classList.contains('hidden')"),false);
  await shot('项目页_空项目_浅色','light','project');await shot('项目页_空项目_深色','dark','project');

  const dropDir=fixture.recents[1].folder,dropOut=path.join(out,'local','拖放_外面');
  fs.rmSync(dropOut,{recursive:true,force:true});fs.mkdirSync(dropOut,{recursive:true});
  const inFile=path.join(dropDir,'笔记.txt'),outFile=path.join(dropOut,'会议录音.wav');
  fs.writeFileSync(inFile,'项目里的笔记');fs.writeFileSync(outFile,Buffer.alloc(3<<20,7));
  await js("creatorPage.refresh(true)");
  await shot('拖文件_拖之前_浅色','light','project');
  let dropVia='拖放事件';
  try{const at=await js("(()=>{const r=document.querySelector('#composer').getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)};})()");
    const dbg=win.webContents.debugger,mine=!dbg.isAttached();if(mine)dbg.attach('1.3');
    try{const data={items:[],files:[inFile,outFile],dragOperationsMask:1};for(const type of ['dragEnter','dragOver','drop'])await dbg.sendCommand('Input.dispatchDragEvent',{type,x:at.x,y:at.y,data});}
    finally{if(mine)dbg.detach();}
    await wait("!document.querySelector('#bring').classList.contains('hidden')",30);}
  catch(e){dropVia='松手以后（拖放事件没送到：'+String(e.message).slice(0,160)+'）';await js(`document.querySelector('#project-page').classList.remove('dropping');Drop.handle(${JSON.stringify([inFile,outFile])})`);
    await wait("!document.querySelector('#bring').classList.contains('hidden')");}
  const dropAsk=await js("({bar:document.querySelector('#bring').innerText,prompt:document.querySelector('#prompt').value,go:(b=>!!b&&!b.disabled)(document.querySelector('#bring .accent'))})");
  assert(dropAsk.prompt.includes('@「笔记.txt」')&&!dropAsk.prompt.includes('会议录音'),'项目里的文件应该直接放进说话框、项目外的先不放：'+JSON.stringify(dropAsk));
  assert(dropAsk.bar.includes('会议录音.wav 在项目文件夹外面，AI 只看得到项目文件夹里的文件')&&dropAsk.bar.includes('它有 3.0 MB')&&dropAsk.bar.includes('不复制')&&dropAsk.bar.includes('「加进来的素材」')&&dropAsk.bar.includes('3.0 MB')&&/盘还剩 /.test(dropAsk.bar)&&dropAsk.go,'项目外的文件要先问、写清复制到哪和多大：'+JSON.stringify(dropAsk));
  assert(!fs.existsSync(path.join(dropDir,'加进来的素材')),'没点「复制进来」之前不该复制');
  await shot('拖文件_问要不要复制_浅色','light','project');await shot('拖文件_问要不要复制_深色','dark','project');
  await js("document.querySelector('#bring .accent').click()");
  await wait("document.querySelector('#prompt').value.includes('@「加进来的素材/会议录音.wav」')&&document.querySelector('#bring').classList.contains('hidden')",100);
  const dropCopy=path.join(dropDir,'加进来的素材','会议录音.wav');
  assert(fs.existsSync(dropCopy)&&fs.readFileSync(dropCopy).equals(fs.readFileSync(outFile))&&fs.existsSync(outFile),'复制的那份要和原文件一样、原文件还在');
  const dropDone=await js("({hidden:document.querySelector('#bring').classList.contains('hidden'),bar:document.querySelector('#bring').innerText,prompt:document.querySelector('#prompt').value})");
  assert(dropDone.prompt.includes('@「笔记.txt」')&&dropDone.prompt.includes('@「加进来的素材/会议录音.wav」')&&dropDone.hidden&&!/复制好了|说话框里已经提到/.test(dropDone.bar),'复制完要放进说话框、上面不另说：'+JSON.stringify(dropDone));
  await shot('拖文件_复制好了_浅色','light','project');
  await js("(()=>{const p=document.querySelector('#prompt');p.value='看看这两个：'+p.value;p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#composer').requestSubmit();})()");
  await wait("document.querySelector('#prompt').value===''&&document.querySelector('#bring').classList.contains('hidden')",50);
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",300);
  const dropLog=path.join(dropDir,'.creator','events.jsonl');
  for(let i=0;i<600&&!(fs.existsSync(dropLog)&&fs.readFileSync(dropLog,'utf8').includes('看看这两个'));i++)await pause(100);
  await wait("!creatorPage.getSnapshot().busy && creatorPage.getSnapshot().seatStates.every(s=>s.code==='idle')",300);
  const dropMsg=fs.readFileSync(dropLog,'utf8').trim().split('\n').map(l=>JSON.parse(l)).filter(e=>e.kind==='msg'&&e.sender==='owner'&&String(e.text).startsWith('看看这两个')).pop();
  assert(dropMsg&&Object.keys(dropMsg.refs).sort().join('|')==='加进来的素材/会议录音.wav|笔记.txt'&&Object.values(dropMsg.refs).every(Array.isArray),'核心记下的引用应该各一条、都指着项目里真有的文件：'+JSON.stringify(dropMsg));
  const fakeDir=path.join(dropDir,'.creator','shell','fake');
  const toldNow=()=>fs.existsSync(fakeDir)?fs.readdirSync(fakeDir).filter(n=>n.endsWith('.json')).map(n=>JSON.parse(fs.readFileSync(path.join(fakeDir,n),'utf8')).prompts).flat().filter(p=>p.includes('看看这两个')).pop()||'':'';
  let told='';for(let i=0;i<600&&!(told=toldNow());i++)await pause(100);
  assert(told.includes('加进来的素材/会议录音.wav')&&told.includes('笔记.txt')&&!told.includes('不在项目文件夹里'),'AI 收到的话里两个引用都该能读：'+told.slice(-400));
  const dropCheck={via:dropVia,ask:dropAsk.bar,done:dropDone.bar,refs:dropMsg.refs,toldAi:told.slice(told.indexOf('看看这两个'))};
  await shot('拖文件_发出去以后_浅色','light','project');

  const genDir=path.join(dropDir,'生成','20200101');fs.mkdirSync(genDir,{recursive:true});
  const genName='J1a2b3c4d5_1.png',genRel='生成/20200101/'+genName;fs.copyFileSync(path.join(fixture.recents[0].folder,'封面.png'),path.join(genDir,genName));
  fs.writeFileSync(path.join(genDir,genName+'.json'),JSON.stringify({文件:genName,服务:'示例服务',模型:'示例模型-2',提示词:'一只橘猫坐在窗台上，傍晚的光\n镜头慢慢推近',参数:{aspect_ratio:'16:9'},
    参考:[{path:inFile,sha256:'-'},{path:outFile,sha256:'-'},{path:path.join(path.dirname(outFile),'不存在的参考图.png'),sha256:'-'}],花费:{amount:3,unit:'点数',how:'这家的报价',complete:false},
    同意:{by:'用户',said:'同意这一单（报价单 Q1a2b3c4d5）'},对方任务号:['remote-77'],本地任务:'J1a2b3c4d5',来源:{url:'https://example.invalid/a.png'},生成于:'2020-01-01 10:30:00'}));
  fs.writeFileSync(path.join(genDir,'备注.txt'),'不是生成的');fs.writeFileSync(path.join(genDir,'备注.txt.json'),'{"别的":1}');
  await js("creatorPage.refresh(true)");
  for(const dir of ['生成','生成/20200101']){await wait(`!!document.querySelector('.fp-row[data-path=${JSON.stringify(dir)}]')`,50);await js(`document.querySelector('.fp-row[data-path=${JSON.stringify(dir)}]').click()`);}
  await wait(`!!document.querySelector('.fp-row[data-path=${JSON.stringify(genRel)}]')`,50);
  await shot('来历_点之前_浅色','light','project');
  await js(`document.querySelector('#prompt').value='';document.querySelector('.fp-row[data-path=${JSON.stringify(genRel)}]').click()`);
  await wait(`!!${pvBtn('在输入框里提到它')}`,50);await wait(`!!${pvBtn('来历')}`,20).catch(()=>{});
  await js(`(${pvBtn('来历')}||${pvBtn('在输入框里提到它')}).click()`);await pause(400);
  await wait("document.querySelector('#prompt').value!==''||!document.querySelector('#side-about').classList.contains('hidden')",50).catch(()=>{});
  const aboutOff=await js("({prompt:document.querySelector('#prompt').value,about:!document.querySelector('#side-about').classList.contains('hidden'),title:(document.querySelector(`.fp-row[data-path='"+genRel+"']`)||{}).title||''})");
  aboutOff.bridge=await bridge.call('about',{path:genRel});
  if(aboutOff.about){
    aboutOff.promptBeforeMention=aboutOff.prompt;
    await js("document.querySelector('#about-mention').click()");await pause(200);
    aboutOff.prompt=await js("document.querySelector('#prompt').value");
    await js("document.querySelector('#about-back').click()");await pause(100);
  }
  assert(aboutOff.prompt.includes('@「'+genRel+'」')&&(!aboutOff.about||aboutOff.promptBeforeMention==='')&&aboutOff.bridge===null&&!aboutOff.title.includes('怎么生成'),'看来历关掉以后：桥接不读核心记录；点生成的文件要么直接提到说话框，要么开来历卡、按「提到它」再放进去：'+JSON.stringify(aboutOff));
  await js("(()=>{const p=document.querySelector('#prompt');p.value='';p.dispatchEvent(new Event('input',{bubbles:true}));})()");
  const aboutCheck={off:aboutOff};

  const longFolder=fixture.recents[2].folder;
  const loadStart=performance.now();await js(`creatorPage.openRecent(${JSON.stringify(longFolder)})`);const longLoadMs=performance.now()-loadStart;
  assert(await js('creatorPage.getSnapshot().events.length>=5000'));
  const chatNodes=await js("document.querySelectorAll('#messages *').length");
  await audit('压力项目');
  const grab=async name=>{await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(400);const c=await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});fs.writeFileSync(path.join(out,name+'.png'),c.toPNG());};
  // 第一次点开成员干活记录的小卡还摆着：它要占自己的位置，不压住发送、说话框、停的按钮。看完收起来，后面量的是没有小卡的样子
  {for(const [w,h] of [[1280,900],[960,650],[760,620]]){win.setContentSize(w,h);await pause(300);
      const card=await js(`(()=>{const c=document.querySelector('.fh-note');if(!c)return null;const over=['#submit','#prompt','#at-file','#feedback-fab','#stops .stop','#log-back'].filter(q=>{const e=document.querySelector(q);if(!e||!e.getClientRects().length)return false;const r=e.getBoundingClientRect(),t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !t||!(t===e||e.contains(t));});return {size:[innerWidth,innerHeight],feature:c.dataset.feature,over};})()`);
      assert(card&&!card.over.length,'第一次用到时的小卡压住了常用的按钮：'+JSON.stringify(card));}
    win.setContentSize(1280,900);await pause(300);await js("window.CreatorFeatureHelp.cancel()");}
  // 软件的话里让人「点工牌上的齿轮」：窗口窄、工牌也窄时，齿轮正中点到的要是它自己，不是头像
  const gearHit=[];
  for(const w of [960,1024,1100,1200,1280]){win.setContentSize(w,w<1100?650:900);await pause(300);
    gearHit.push(...await js(`[...document.querySelectorAll('#members .bw-card[data-seat] .bw-more')].map(b=>{b.scrollIntoView({block:'nearest'});const r=b.getBoundingClientRect(),t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return {w:innerWidth,seat:b.closest('.bw-card').dataset.seat,ok:!!t&&b.contains(t),top:t?(t.id||String(t.className)||t.tagName):null};})`));}
  assert(gearHit.length>=5&&gearHit.every(x=>x.ok),'工牌上的齿轮，正中被别的东西盖着点不到：'+JSON.stringify(gearHit));
  win.setContentSize(1280,900);await pause(300);
  const errorBar=[];
  const errorProbe=`(()=>{const e=document.querySelector('#error'),er=e.getBoundingClientRect();
    const hit=b=>{const r=b.getBoundingClientRect();if(!r.width||!r.height)return {name:b.id||b.textContent.trim(),ok:false,why:'没画出来'};const t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
      return {name:b.id||b.textContent.trim(),ok:!!t&&(t===b||b.contains(t)),top:t?(t.id||t.className||t.tagName):null};};
    const stops=[...document.querySelectorAll('#project-page .stop')].filter(b=>b.getClientRects().length);
    return {shown:!e.classList.contains('hidden'),inDock:!!e.closest('.dock'),inside:er.top>=0&&er.bottom<=innerHeight&&er.height>0,stops:stops.length,
      waitStop:!!document.querySelector('#stops .stop[data-seat="viola"]'),hits:stops.concat([document.querySelector('#submit'),document.querySelector('#prompt')]).map(hit),
      geo:(()=>{const y=el=>{if(!el)return null;const r=el.getBoundingClientRect();return [Math.round(r.top),Math.round(r.bottom)];},c=document.querySelector('#chat');
        return {chat:y(c),scroll:[Math.round(c.scrollTop),c.scrollHeight,c.clientHeight],wait:y(document.querySelector('#waiting')),stop:y(stops[0]),error:y(e),dock:y(document.querySelector('#dock'))};})()};})()`;
  const longError='后台 15 秒没有回应，请关掉窗口重开。'+'这是一段很长的测试报错，用来看出错条字多的时候会不会压住别的东西。'.repeat(14);
  for(const [kind,folder] of [['长对话',longFolder],['短对话',fixture.recents[1].folder]]){
    if(kind==='短对话')await js(`creatorPage.openRecent(${JSON.stringify(folder)})`);
    for(const [w,h] of [[1280,900],[760,620]]){
      win.setContentSize(w,h);await pause(300);
      await js("TeamUI.Waiting.sent('viola')");await pause(200);
      await js("(()=>{const c=document.querySelector('#chat');c.scrollTop=c.scrollHeight;})()");await pause(200);
      await js(`fail(new Error(${JSON.stringify(longError)}))`);await pause(400);
      const r=await js(errorProbe);r.kind=kind;r.size=[w,h];errorBar.push(r);
      assert(r.shown&&r.inDock&&r.inside&&r.waitStop&&r.stops>=1&&r.hits.every(x=>x.ok),'出错条不能挡住停的按钮、发送键、说话框：'+JSON.stringify(r));
      if(kind==='长对话')await grab('出错条_长对话_'+w+'x'+h);
      await js("document.querySelector('#error-close').click()");
      assert(await js("document.querySelector('#error').classList.contains('hidden')&&!document.querySelector('#submit').disabled"),'点 × 收起出错条，发送键照常能用');
      if(kind==='长对话'&&w===1280){
        const up=await js(`(async()=>{const c=document.querySelector('#chat');c.scrollTop=200;c.dispatchEvent(new Event('scroll'));await new Promise(r=>setTimeout(r,200));
          fail(new Error(${JSON.stringify(longError)}));await new Promise(r=>setTimeout(r,400));const at=c.scrollTop;document.querySelector('#error-close').click();return at;})()`);
        assert(Math.abs(up-200)<60,'翻上去看早先的话时，出错条出来不能把对话拽到底：scrollTop '+up);
        errorBar.push({kind:'翻上去看早先的话',scrollTopAfter:up});
      }
      await js("TeamUI.Waiting.clear()");
    }
  }
  win.setContentSize(1280,900);await pause(300);
  await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents[1].folder)})`);await pause(300);
  const sendFail={asks:0};
  {const orig=bridge.call;bridge.call=async function(method,params){if(method==='ask'||method==='answer'){sendFail.asks++;if(sendFail.asks===1)throw new Error('软件没有及时回应，请关掉窗口重开。');}return orig.call(this,method,params);};
    try{
      await js("document.querySelector('#prompt').value='片尾留两秒黑场。';document.querySelector('#composer').requestSubmit();");
      await wait("!document.querySelector('#error').classList.contains('hidden')",50);
      Object.assign(sendFail,await js("({text:document.querySelector('#error-text').textContent,draft:document.querySelector('#prompt').value,button:document.querySelector('#retry').textContent,buttonShown:!document.querySelector('#retry').classList.contains('hidden')})"));
      await grab('发话没成_话还在框里');
      await js("document.querySelector('#retry').click()");await wait("document.querySelector('#error').classList.contains('hidden')",100);await pause(1500);
      sendFail.afterRetry=await js("({draft:document.querySelector('#prompt').value,error:!document.querySelector('#error').classList.contains('hidden')})");
    }finally{bridge.call=orig;}}
  assert(sendFail.text.includes('这句可能没发出去，还在输入框里')&&sendFail.draft==='片尾留两秒黑场。'&&sendFail.button==='刷新'&&sendFail.buttonShown,'发话没成：'+JSON.stringify(sendFail));
  assert(sendFail.asks===1&&sendFail.afterRetry.draft==='片尾留两秒黑场。','按「刷新」不能替你把话发出去：'+JSON.stringify(sendFail));
  await js("document.querySelector('#prompt').value=''");
  sendFail.other=await js("(()=>{fail(new Error('读不到干活记录。'));const t=document.querySelector('#error-text').textContent;document.querySelector('#error-close').click();return t;})()");
  assert(!sendFail.other.includes('话还在框里'),'不是发话的出错不能说话在框里：'+sendFail.other);
  const leftRail=[];
  {const before=recentsHook.get(),railTop=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'小薇左栏-')),extra=[];
    for(let i=0;extra.length+before.length<12;i++){const f=path.join(railTop,'练习项目'+(i+1));fs.mkdirSync(f);extra.push({folder:f,name:'练习项目'+(i+1)});}
    const railProbe=`(()=>{const hit=sel=>{const e=document.querySelector(sel);if(!e)return {sel,ok:false,why:'没有'};const r=e.getBoundingClientRect();if(!r.width||!r.height)return {sel,ok:false,why:'没画出来'};
      if(r.top<0||r.bottom>innerHeight+0.5)return {sel,ok:false,why:'在窗口外：'+Math.round(r.top)+'到'+Math.round(r.bottom)+'，窗口高 '+innerHeight};
      const t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return {sel,ok:!!t&&(t===e||e.contains(t)),top:t?(t.id||String(t.className)||t.tagName):null};};
      const l=document.querySelector('.rp-list'),here=l&&l.querySelector('.rp-item.here');let hereSeen=false;if(here){const a=l.getBoundingClientRect(),b=here.getBoundingClientRect();hereSeen=b.top>=a.top-1&&b.bottom<=a.bottom+1;}
      return {size:[innerWidth,innerHeight],items:document.querySelectorAll('#rail-projects .rp-item').length,hits:['#prompt','#submit','#feedback-fab','#nav-settings','#nav-home','#rail-add'].map(hit),
        contentBottom:Math.round(document.querySelector('.content').getBoundingClientRect().bottom),railBottom:Math.round(document.querySelector('.rail').getBoundingClientRect().bottom),
        hereSeen,scrolls:!!l&&l.scrollHeight>l.clientHeight+1,fade:!!l&&(l.classList.contains('more-down')||l.classList.contains('more-up'))};})()`;
    try{
      recentsHook.set([...before,...extra]);
      await js("(async()=>{recents=await creator.recents();drawRecents();drawNav();})()");
      await js(`creatorPage.openRecent(${JSON.stringify(fixture.recents[1].folder)})`);await wait(`creatorPage.getSnapshot().folder===${JSON.stringify(fixture.recents[1].folder)}&&document.querySelectorAll('#rail-projects .rp-item').length===12`,100);
      for(const [w,h] of [[1280,860],[1366,728],[960,650],[1600,1000]]){
        win.setContentSize(w,h);await pause(400);
        const r=await js(railProbe);leftRail.push(r);
        assert(r.items===12&&r.hits.every(x=>x.ok)&&r.contentBottom<=r.size[1]&&r.railBottom<=r.size[1]&&r.hereSeen&&(!r.scrolls||r.fade),'左栏 12 个项目时，输入框、发送键、反馈、设置都要在窗口里点得到，项目列表自己滚：'+JSON.stringify(r));
        if(w===1280||w===960)await grab('左栏12个项目_'+w+'x'+h);
      }
      assert(leftRail.some(r=>r.scrolls),'小窗口里 12 个项目放不下，列表要自己滚：'+JSON.stringify(leftRail));
    }finally{recentsHook.set(before);win.setContentSize(1280,900);await pause(300);await js("(async()=>{recents=await creator.recents();drawRecents();drawNav();})()");
      try{fs.rmSync(railTop,{recursive:true,force:true});}catch(e){console.error('左栏那几个临时文件夹没删掉：',e.message);}}}
  const railMenu=[];{await win.webContents.debugger.sendCommand('Emulation.setFocusEmulationEnabled',{enabled:true});
    await js("window.__railErr=[];if(!window.__railErrOn){window.__railErrOn=true;window.addEventListener('error',e=>window.__railErr.push(String(e.message||e)));}creatorPage.page('home');true");
    assert(await js("document.hasFocus()"),'左栏菜单这一段要页面当自己有焦点，不然拿掉菜单时不发 focusout，点不动的错抓不到');
    for(const label of ['新建项目','打开文件夹']){const n=exposeAttempts.length;
      await js("document.querySelector('#rail-add').click()");await wait("!!document.querySelector('#rail-menu')",50);
      const r=await js(`(()=>{const b=[...document.querySelectorAll('#rail-menu .menu-item')].find(x=>x.textContent.trim()===${JSON.stringify(label)});if(!b)return {label:${JSON.stringify(label)},found:false};
        let thrown=null;try{b.click();}catch(e){thrown=String(e&&e.message||e);}return {label:${JSON.stringify(label)},found:true,thrown};})()`);
      await pause(400);
      Object.assign(r,await js("({menuLeft:!!document.querySelector('#rail-menu'),sheet:!!document.querySelector('#np-name'),errors:window.__railErr.slice()})"));
      r.dialog=exposeAttempts.slice(n).some(a=>a.call==='showOpenDialog');railMenu.push(r);
      for(let i=exposeAttempts.length-1;i>=n;i--)if(exposeAttempts[i].call==='showOpenDialog')exposeAttempts.splice(i,1);
      if(r.sheet)await js("document.querySelector('.np-sheet .mp-no').click()");}
    await win.webContents.debugger.sendCommand('Emulation.setFocusEmulationEnabled',{enabled:false});
    assert(railMenu.every(r=>r.found&&!r.thrown&&!r.menuLeft&&!r.errors.length)&&railMenu[0].sheet&&railMenu[1].dialog,'左栏「+」菜单里的「新建项目」「打开文件夹」要点得动、页面不报错：'+JSON.stringify(railMenu));}
  const npTop=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'小薇新项目-')),npRoot=path.join(npTop,'新项目放这里'),envBefore=process.env.CREATOR_PROJECTS_DIR;process.env.CREATOR_PROJECTS_DIR=npRoot;
  const newProject={},at=f=>path.join(npRoot,f),recentsBefore=recentsHook.get();
  const npOpen=async name=>{await js("creatorPage.page('home');TeamUI.NewProject.open()");await wait("!!document.querySelector('#np-name')",50);
    await js(`(()=>{const i=document.querySelector('#np-name');i.value=${JSON.stringify(name)};i.dispatchEvent(new Event('input'));document.querySelector('.np-sheet .mp-yes').click();})()`);};
  const npSaid=()=>js("(()=>{const e=document.querySelector('.np-err');return e&&!e.classList.contains('hidden')?{text:e.textContent,canPress:!document.querySelector('.np-sheet .mp-yes').disabled,name:document.querySelector('#np-name').value}:null;})()");
  const failOnce=(method,when)=>{const orig=bridge.call;let done=false;bridge.call=async function(m,p){if(!done&&m===method&&when(p)){done=true;throw new Error('软件没有及时回应，请关掉窗口重开。');}return orig.call(this,m,p);};return ()=>{bridge.call=orig;};};
  const npErr="!!document.querySelector('.np-err:not(.hidden)')",npIn=f=>`creatorPage.getSnapshot()&&creatorPage.getSnapshot().folder===${JSON.stringify(f)}&&!document.querySelector('.np-sheet')`;
  try{
    let undo=failOnce('select',p=>!!p&&String(p.folder).startsWith(npRoot));
    try{await npOpen('春天');await wait(npErr,100);newProject.select=await npSaid();await grab('建项目没成_选中那一步');}finally{undo();}
    await js("document.querySelector('.np-sheet .mp-yes').click()");await wait(npIn(at('春天')),200);
    undo=failOnce('open',p=>!!p&&p.folder===at('秋天'));
    try{await npOpen('秋天');await wait(npErr,100);newProject.open=await npSaid();await grab('建项目没成_打开项目页那一步');}finally{undo();}
    await js("document.querySelector('.np-sheet .mp-yes').click()");await wait(npIn(at('秋天')),200);
    undo=failOnce('setup',()=>true);
    try{await npOpen('夏天');await wait(npIn(at('夏天')),200);await pause(800);
      newProject.setup=await js("({error:!document.querySelector('#error').classList.contains('hidden'),text:document.querySelector('#error-text').textContent,dock:document.querySelector('#dock').innerText})");await grab('建项目没成_排成员那一步');}finally{undo();}
    await js("creatorPage.page('home');TeamUI.NewProject.open()");await wait("!!document.querySelector('#np-name')",50);
    newProject.audit=await js(`(()=>{const r={open:creatorPage.audit()},m=document.querySelector('[data-audit-host="new-project"]'),label=m.getAttribute('aria-label');
      m.setAttribute('aria-label','起个名字');r.relabeled=creatorPage.audit();m.setAttribute('aria-label',label);
      const a=document.createElement('input');a.type='text';a.dataset.auditSkip='project-name';document.querySelector('#home-page').append(a);r.outside=creatorPage.audit();a.remove();
      const b=document.createElement('input');b.type='text';m.querySelector('.mp-confirm').append(b);r.otherInDialog=creatorPage.audit();b.remove();return r;})()`);
    await js("document.querySelector('.np-sheet .mp-no').click()");
    const blocker=path.join(npTop,'放项目的位置是个文件');fs.writeFileSync(blocker,'x');process.env.CREATOR_PROJECTS_DIR=blocker;
    await npOpen('冬天');await wait(npErr,100);newProject.mkdir=await npSaid();await grab('建项目没成_建文件夹那一步');
    await js("document.querySelector('.np-sheet .mp-no').click()");
  }finally{if(envBefore===undefined)delete process.env.CREATOR_PROJECTS_DIR;else process.env.CREATOR_PROJECTS_DIR=envBefore;recentsHook.set(recentsBefore);}
  await js("(async()=>{recents=await creator.recents();drawRecents();})()");
  assert(newProject.select&&/^文件夹建好了，但项目没打开。/.test(newProject.select.text)&&!newProject.select.text.includes(at('春天'))&&/再按一次「创建」接着来/.test(newProject.select.text)&&newProject.select.canPress&&newProject.select.name==='春天','选中那一步没成：'+JSON.stringify(newProject.select));
  assert(newProject.open&&/^文件夹建好了，但项目没打开。/.test(newProject.open.text)&&!newProject.open.text.includes(at('秋天'))&&newProject.open.canPress,'打开项目页那一步没成：'+JSON.stringify(newProject.open));
  assert(!newProject.setup.error&&!/还没排上|再排一次/.test(newProject.setup.dock),'排成员没成不另说：'+JSON.stringify(newProject.setup));
  assert(newProject.mkdir&&/^没能建放项目的文件夹/.test(newProject.mkdir.text)&&/什么都还没建/.test(newProject.mkdir.text),'建文件夹那一步没成：'+JSON.stringify(newProject.mkdir));
  {const a=newProject.audit;for(const k of ['open','relabeled'])a[k]=a[k].filter(x=>!npRoot.includes(x.slice(x.indexOf('：')+1)));   // 框里写着放项目的文件夹，路径里碰巧有那个词不算
    assert(a.open.length===0&&a.relabeled.length===0,'新建项目框开着时页面自查要干净（改了框上的字也一样）：'+JSON.stringify(a));
    assert(a.outside.some(x=>x.startsWith('能打字的框有 2 个'))&&a.otherInDialog.some(x=>x.startsWith('能打字的框有 2 个')),'框外带同样标记的格子、框里别的文字框都要算：'+JSON.stringify(a));}
  win.setContentSize(1280,900);await pause(300);
  await js(`creatorPage.openRecent(${JSON.stringify(longFolder)})`);await wait('creatorPage.getSnapshot().events.length>=5000',100);
  try{fs.rmSync(npTop,{recursive:true,force:true});}catch(e){console.error('新建项目那几个临时文件夹没删掉：',e.message);}
  const feedbackCheck={},fbUd=app.getPath('userData'),fbSet=path.join(fbUd,'反馈设置.json'),fbRoot=path.join(fbUd,'反馈'),py=process.env.CREATOR_PYTHON||'python';
  try{fs.rmSync(fbSet,{force:true});fs.rmSync(fbRoot,{recursive:true,force:true});}catch(e){}
  let fbMode=201;const fbGot=[],fbAsked=[];
  const fbSrv=require('node:http').createServer((q,r)=>{const b=[];q.on('data',d=>b.push(d));q.on('end',()=>{fbGot.push({mode:fbMode,type:q.headers['content-type'],bytes:Buffer.concat(b).length});
    r.writeHead(fbMode,{'Content-Type':'application/json'});r.end(JSON.stringify(fbMode===201?{id:'fb_20200101_0a1b2c3d4e5f',message:'ok'}:{error:'rate_limited',message:'x'}));});});
  await new Promise(r=>fbSrv.listen(0,'127.0.0.1',r));
  const fbWas=process.env.CREATOR_FEEDBACK_ENDPOINT;process.env.CREATOR_FEEDBACK_ENDPOINT='http://127.0.0.1:'+fbSrv.address().port+'/v1/feedback';
  const fbHost='[data-audit-host="feedback"]',T=k=>'CreatorFeedback.TEXT['+JSON.stringify(k)+']';
  const fbOpen=async()=>{await js("document.querySelector('#feedback-fab').click()");await wait(`!!document.querySelector('${fbHost} .fb-words')`,100);};
  const fbSend=async words=>{await js(`(()=>{const t=document.querySelector('${fbHost} .fb-words');t.value=${JSON.stringify(words)};document.querySelector('${fbHost} .fb-send').click();})()`);
    // 发给开发团队的、交给自己配的命令的先进确认，再按一次才发；只存本机的直接发
    await pause(300);fbAsked.push(await js(`(()=>{const m=document.querySelector('${fbHost}'),b=m&&m.querySelector('.fb-back');if(b)m.querySelector('.fb-send').click();return !!b;})()`));
    await wait(`!!document.querySelector('${fbHost} .fb-said .fb-r1')`,900);return js(`document.querySelector('${fbHost}').innerText`);};
  const fbClose=async()=>{await js(`(()=>{const m=document.querySelector('${fbHost}');if(!m)return;const b=m.querySelector('.fb-done')||m.querySelector('.fb-x');if(b)b.click();})()`);await wait(`!document.querySelector('${fbHost}')`,50);};
  const fbDrop=async()=>{await js(`(()=>{const m=document.querySelector('${fbHost}');if(!m)return;const t=m.querySelector('.fb-words');if(!t){(m.querySelector('.fb-done')||m.querySelector('.fb-x')).click();return;}t.value='x';t.dispatchEvent(new Event('input'));m.querySelector('.fb-no').click();})()`);await wait(`!document.querySelector('${fbHost}')`,50);};
  const fbSetCmd=(code,body,timeout)=>fs.writeFileSync(fbSet,JSON.stringify({name:'修的人',command:[py,'-B','-c',body,'{folder}'],timeout:timeout||20,meaning:{'3':'还没人收：接手的人还没登记。'}}));
  const fbFolders=()=>{try{return fs.readdirSync(fbRoot).sort();}catch(e){return [];}};
  const fbText=await js(`(()=>{const t=CreatorFeedback.TEXT;return {intro:t.intro,whereAuto:t.whereAuto,sent:t.sent,failed3:t.failed3,local:t.local,unknown:t.unknown,setAuto:t.setAuto,setTitle:t.setTitle,setCommand:t.setCommand('修的人'),
    pending1:t.pending(1),pendingShort1:t.pendingShort(1),resent11:t.resent(1,1,0,0),resend:t.resend,shotAlt:t.shotAlt};})()`);
  await js("localStorage.removeItem('creator-feedback-told')");
  await fbOpen();
  feedbackCheck.box=await js(`(()=>{const m=document.querySelector('${fbHost}');return {items:[...m.querySelectorAll('.fb-item')].map(e=>e.innerText.trim()),shot:!!m.querySelector('canvas.fb-shot'),
    text:m.innerText,where:(m.querySelector('.fb-where')||{}).innerText||'',masked:!!document.querySelector('.mp-mask'),fab:document.querySelector('#feedback-fab').getAttribute('aria-expanded'),audit:creatorPage.audit()};})()`);
  await grab('反馈_面板');
  feedbackCheck.sent=await fbSend('测试反馈一');await grab('反馈_发到了');await fbClose();
  {const f=fbFolders();feedbackCheck.sentFiles=f.length===1?fs.readdirSync(path.join(fbRoot,f[0])).sort():f;
    feedbackCheck.sentWords=f.length===1?fs.readFileSync(path.join(fbRoot,f[0],'说明.txt'),'utf8'):'';
    feedbackCheck.sentRecord=f.length===1?JSON.parse(fs.readFileSync(path.join(fbRoot,f[0],'本机记录.json'),'utf8')).sent:null;}
  fbMode=429;await fbOpen();feedbackCheck.failed=await fbSend('测试反馈二');await grab('反馈_今天发满了');
  feedbackCheck.pendingLine=await js(`(document.querySelector('${fbHost} .fb-said .fb-pend')||{}).innerText||''`);
  feedbackCheck.failedResend=await js(`!!document.querySelector('${fbHost} .fb-resend')`);await fbClose();
  fbMode=201;await fbOpen();
  feedbackCheck.headPend=await js(`(()=>{const m=document.querySelector('${fbHost}'),b=m.querySelector('.fb-hd .fb-hpend');return {head:b?b.textContent:'',body:!!m.querySelector('.fb-body .fb-pend, .fb-body .fb-open')};})()`);
  await js(`document.querySelector('${fbHost} .fb-hd .fb-hpend').click()`);
  await wait(`(document.querySelector('${fbHost} .fb-said')||{}).innerText===${T('resent')}(1,1,0,0)`,600);
  feedbackCheck.resent=await js(`document.querySelector('${fbHost} .fb-said').innerText`);await grab('反馈_补发');await fbDrop();
  fs.writeFileSync(fbSet,JSON.stringify({mode:'local'}));
  await fbOpen();feedbackCheck.local=await fbSend('测试反馈三');await grab('反馈_只存本机');await fbClose();
  fbSetCmd(3,"import sys;print('{\"message\":\"还没登记收件人\"}');sys.exit(3)");
  await fbOpen();feedbackCheck.command=await fbSend('测试反馈四');await fbClose();
  fbSetCmd(0,"import time;time.sleep(120)",10);
  await fbOpen();feedbackCheck.hang=await fbSend('卡住试一下');await fbClose();
  const fbSec="[...document.querySelectorAll('#settings-page .st-sec')].find(s=>(s.querySelector('.set-h')||{}).textContent==="+T('setTitle')+")";
  await js("creatorPage.page('settings');TeamUI.Settings.draw()");await wait('!!'+fbSec,100);
  feedbackCheck.settingsCmd=await js(fbSec+'.innerText');
  fs.rmSync(fbSet,{force:true});await js("TeamUI.Settings.draw()");await wait('!!'+fbSec,100);
  feedbackCheck.settings=await js(fbSec+'.innerText');
  await js("creatorPage.page('project')");
  fbSrv.close();if(fbWas===undefined)delete process.env.CREATOR_FEEDBACK_ENDPOINT;else process.env.CREATOR_FEEDBACK_ENDPOINT=fbWas;
  try{fs.rmSync(fbSet,{force:true});fs.rmSync(fbRoot,{recursive:true,force:true});}catch(e){console.error('反馈的临时文件没删掉：',e.message);}
  {const c=feedbackCheck,b=c.box,W=fbText;
    assert.deepEqual(fbAsked,[true,true,false,true,true],'发给开发团队的两次、交给自己命令的两次都要先确认，只存本机的不用：'+JSON.stringify(fbAsked));
    assert(b.audit.length===0,'反馈面板开着时页面自查要干净：'+JSON.stringify(b));
    assert(b.items.length>=5&&b.shot&&!b.masked&&b.fab==='true','面板要列出会带上的东西、看得到截图、不盖遮罩、按钮是开着的样子：'+JSON.stringify(b));
    assert(b.text.includes(W.intro)&&b.where==='','第一次打开要有告知，底栏不写去向（告知里说了）：'+JSON.stringify(b));
    assert(c.sent.includes(W.sent)&&!c.sent.includes(fbRoot)&&!c.sent.includes(W.pending1)&&fbGot.length>=1&&fbGot[0].type==='application/zip','默认发到了的回执：'+c.sent+' '+JSON.stringify(fbGot));
    assert(c.sentWords==='测试反馈一\n'&&['说明.txt','截图.png','版本.json','成员当时的状态.json','最近发生的事.json','本机记录.json'].every(n=>c.sentFiles.includes(n))&&c.sentRecord&&c.sentRecord.id==='fb_20200101_0a1b2c3d4e5f','存下的文件夹和发到的编号：'+JSON.stringify([c.sentFiles,c.sentRecord]));
    assert(c.failed.includes(W.failed3)&&!c.failed.includes('还没登记')&&c.pendingLine===W.pending1&&!c.failedResend,'今天发满了的回执、还有几条没发到、不摆补发：'+c.failed+' | '+c.pendingLine);
    assert(c.headPend.head===W.pendingShort1&&!c.headPend.body,'写反馈时补发只在标题行：'+JSON.stringify(c.headPend));
    assert(c.resent===W.resent11,'补发：'+c.resent);
    assert(c.local.includes(W.local)&&!c.local.includes(W.resend)&&!c.local.includes(fbRoot),'只存本机的回执：'+c.local);
    assert(c.command.includes('还没人收：接手的人还没登记。')&&!c.command.includes('还没登记收件人'),'自己的命令配了一句话的，没发成时用那句：'+c.command);
    assert(c.hang.includes(W.unknown),'命令卡住时的回执：'+c.hang);
    assert(c.settings.includes(W.setAuto)&&c.settingsCmd.includes(W.setCommand),'设置页要说反馈现在去哪：'+c.settings+' | '+c.settingsCmd);}
  const scroll=await js(`(async()=>{creatorPage.openLog('viola');const view=document.querySelector('#log-rows'),w=view.win;const durations=[];let maxNodes=0;let beats=0;const clock=setInterval(()=>beats++,5);
    for(let i=0;i<90;i++){const start=performance.now();view.scrollTop=(i%3)/2*(view.scrollHeight-view.clientHeight);w.render();document.querySelector('#prompt').value='输入响应 '+i;maxNodes=Math.max(maxNodes,view.querySelectorAll('.lr').length);durations.push(performance.now()-start);await new Promise(r=>setTimeout(r,16));}
    clearInterval(clock);document.querySelector('#prompt').value='';
    return {count:w.rows.length,maxNodes,beats,maxRenderMs:Math.max(...durations),meanRenderMs:durations.reduce((a,b)=>a+b,0)/durations.length};})()`);
  await audit('压力项目_干活记录');
  assert(scroll.count>=5000);assert(scroll.maxNodes<40);assert(scroll.maxRenderMs<100);assert(scroll.beats>0);
  const rowCheck=`(async(name,sel,boxSel,size)=>{const st=document.createElement('style');st.textContent=':root{'+name+':'+size+'px}';document.head.append(st);
    const box=document.querySelector(boxSel),tick=()=>new Promise(r=>setTimeout(r,250));if(box.win)box.win.setRows(box.win.rows);
    for(let i=0;i<2;i++){box.scrollTop=box.scrollHeight;box.dispatchEvent(new Event('scroll'));await tick();}
    // 滚动后的补画排在下一帧；不显示的窗口里下一帧可能来得晚（可能超过 0.5 秒），等到画到当前滚动位置为止，最多再等 4 秒
    for(let i=0;i<40&&![...box.querySelectorAll(sel)].some(e=>parseFloat(e.style.top)>=box.scrollTop);i++)await new Promise(r=>setTimeout(r,100));
    const rows=[...box.querySelectorAll(sel)].map(e=>({top:parseFloat(e.style.top),h:Math.round(e.getBoundingClientRect().height)})).sort((a,b)=>a.top-b.top);
    const total=box.win?box.win.rows.length:FilesPanel.rows().length,last=rows.length?rows[rows.length-1].top:null;
    const ok=rows.length>0&&rows.every((r,i)=>r.h===size&&r.top%size===0&&(i===0||r.top-rows[i-1].top===size))&&last===(total-1)*size&&box.scrollHeight>=total*size;
    st.remove();if(box.win)box.win.setRows(box.win.rows);box.dispatchEvent(new Event('scroll'));await tick();return {total,size,drawn:rows.length,last,scrollHeight:box.scrollHeight,ok};})`;
  const logRows=await js(rowCheck+"('--lr-row','.lr','#log-rows',31)");
  assert(logRows.ok&&logRows.total>=5000,'干活记录的行高改了以后滚动坐标要跟着变：'+JSON.stringify(logRows));
  await js("creatorPage.closeLog()");
  await js("document.querySelector('#files .fp-row[data-path=\"输出\"]').click()");await wait("FilesPanel.rows().length>1000",100);
  const fileRows=await js(rowCheck+"('--fp-row','.fp-row','#files',41)");
  await js("document.querySelector('#files').scrollTop=0;document.querySelector('#files').dispatchEvent(new Event('scroll'))");await pause(200);
  await js("document.querySelector('#files .fp-row[data-path=\"输出\"]').click()");await wait("FilesPanel.rows().length<1000",100);
  assert(fileRows.ok&&fileRows.total>1000,'文件栏的行高改了以后滚动坐标要跟着变：'+JSON.stringify(fileRows));
  const otherName=await js("creatorPage.getSnapshot().name");
  await js("creatorPage.page('home')");
  await js(`(()=>{document.querySelector('#home-target').click();[...document.querySelectorAll('#home-pick .menu-item')].find(b=>b.innerText.startsWith('镜头练习')).click();
    const p=document.querySelector('#home-prompt');p.value='最后再把镜头说明过一遍。';p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#home-submit').click();})()`);
  await wait("creatorPage.getSnapshot().name==='镜头练习'&&document.querySelector('#project-page:not(.hidden)')&&document.querySelector('#messages').textContent.includes('最后再把镜头说明过一遍')",100);
  assert.equal(otherName,'资料笔记','发之前开着的应该是另一个项目');
  assert(await js("creatorPage.getSnapshot().events.some(e=>e.text.includes('用近景'))"));
  assert(await js("document.querySelector('#messages').textContent.includes('用近景')"));
  assert.equal(await js("document.querySelector('#home-prompt').value"),'','发出去以后首页的框应该空了');
  await wait('creatorPage.getSnapshot().busy');
  assert.deepEqual(exposeAttempts,[],'自查模式里有代码想把窗口显示出来：'+JSON.stringify(exposeAttempts));
  const state=await bridge.call('snapshot');const ownedPids=[...new Set([...pids.filter(p=>p!==Number(process.env.CREATOR_LAUNCHER_PID)),bridge.child.pid,state.ownedPid,thumbCheck.helperPid,thumbs.helperPid()].filter(Boolean))];
  const result={done:true,leftRail,railMenu,dropCheck,aboutCheck,errorBar,sendFail,newProject,feedbackCheck,renamed,logRows,fileRows,usageNoNet,notifyPanel,wouldNotify:notifier.wouldShow.map(n=>n.title),readyMs,systemReducedMotion,idle,privateMiB,longLoadMs,chatNodes,scroll,ownedPids,activeState,memberLine,busySend,busySent,notSent,pendingSend,motion,slotSwap,cancelled,guardReverse,home,homeBar,homePick,held,homeSend,thumbCheck,workingCpuPercent:workingCpu,sameNode,replyFlow,teamTalk,
    figures:{waiting:waitingFigures,working:workingFigures},memberZoomRect:rect,audits,reverse,historyRestored:true,answerResumed:true,composerSubmitted:true,closingWhileBusy:true};
  fs.writeFileSync(resultFile,JSON.stringify(result,null,2));
};
