const fs=require('node:fs');const path=require('node:path');const {spawn,execFileSync}=require('node:child_process');
const pause=ms=>new Promise(r=>setTimeout(r,ms));
const WORDS='这是一次连通测试。只回一句「收到」，不要读文件，不要跑命令，不要找同伴。';

function refuse(why){console.error('不跑：'+why);process.exit(2);}
if(require.main===module){
  const [folder,out]=process.argv.slice(2).map(p=>p&&path.resolve(p));
  if(!folder||!out||out.startsWith(path.resolve(__dirname,'..')))refuse('用法：node check_home_real.cjs 项目文件夹 证据文件夹（证据文件夹不能在 <仓库目录> 里）');
  let project;try{project=JSON.parse(fs.readFileSync(path.join(folder,'.creator','project.json'),'utf8'));}catch{refuse('这个文件夹还不是项目（先用 python -m core project 建一个只有 MiniMax 的）');}
  const seats=Object.entries(project.seats||{});
  if(!seats.length||seats.some(([,s])=>s.base!=='dsh'||!/^minimax\//i.test(String(s.model||''))))refuse('项目里有不是 dsh 上 MiniMax 的席位：'+JSON.stringify(project.seats));
  const python=process.env.CREATOR_PYTHON||'python';
  const usage=execFileSync(python,['-B','-m','plugins.usage','status','--live'],{cwd:path.resolve(__dirname,'..'),encoding:'utf8',windowsHide:true});
  const mm=(JSON.parse(usage.slice(usage.indexOf('{'))).accounts||[]).find(a=>a.provider==='minimax');
  const win5=mm&&(mm.windows||[]).find(w=>/5h/.test(w.id));
  if(!win5||!(win5.used_percent<50))refuse('MiniMax 5 小时窗口用量读不到或已过半：'+JSON.stringify(win5||null));
  fs.mkdirSync(out,{recursive:true});const userData=path.join(out,'用户目录');fs.mkdirSync(userData,{recursive:true});
  fs.writeFileSync(path.join(userData,'recent.json'),JSON.stringify([{folder,name:path.basename(folder)}]));
  const watchFile=path.join(out,'窗口可见性.json'),stop=path.join(out,'_watch_stop');try{fs.rmSync(stop);}catch{}
  const watcher=spawn(python,['-B',path.join(__dirname,'window_watch.py'),watchFile,stop,String(process.pid)],{stdio:'ignore',windowsHide:true});
  const env={...process.env,CREATOR_USER_DATA:userData,CREATOR_HIDDEN:'1',CREATOR_REAL_CHECK:__filename,CREATOR_REAL_OUT:out,CREATOR_MINIMAX_BEFORE:JSON.stringify(win5)};
  for(const k of ['CREATOR_FAKE_ONLY','CREATOR_SMOKE','CREATOR_BASES','ELECTRON_RUN_AS_NODE'])delete env[k];
  setTimeout(()=>{
    const child=spawn(require('electron'),['.','--mute-audio'],{cwd:__dirname,env,stdio:'inherit',windowsHide:true});
    const limit=setTimeout(()=>{console.error('5 分钟没结束，只结束自己起的这个进程',child.pid);child.kill();},300000);
    child.on('exit',code=>{clearTimeout(limit);setTimeout(()=>{fs.writeFileSync(stop,'stop');watcher.on('exit',w=>{
      const seen=JSON.parse(fs.readFileSync(watchFile,'utf8'));
      console.log('软件退出码',code,'；这次起的进程里被系统报可见的窗口',seen.oursVisible.length,'个');
      process.exitCode=code||w?1:0;});},500);});
  },1200);
}

exports.run=async({win,thumbs})=>{
  const out=process.env.CREATOR_REAL_OUT;const js=code=>win.webContents.executeJavaScript(code,true);
  const log=[];const say=(...a)=>{log.push(new Date().toISOString()+' '+a.map(x=>typeof x==='string'?x:JSON.stringify(x)).join(' '));fs.writeFileSync(path.join(out,'log.txt'),log.join('\n'));};
  const wait=async(src,ms)=>{const end=Date.now()+ms;while(Date.now()<end){if(await js(src))return true;await pause(500);}return false;};
  const shot=async name=>{await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true});win.webContents.invalidate();await pause(500);
    fs.writeFileSync(path.join(out,name+'.png'),(await win.webContents.capturePage(undefined,{stayHidden:true,stayAwake:true})).toPNG());};
  win.setContentSize(1600,1000);
  say('窗口显示着吗',win.isVisible(),'MiniMax 5 小时窗口（发话前）',process.env.CREATOR_MINIMAX_BEFORE);
  await wait('window.pageReady===true',30000);
  say('开好了',await js("({project:creatorPage.getSnapshot()&&creatorPage.getSnapshot().name,seats:creatorPage.getSnapshot()&&creatorPage.getSnapshot().seats,error:document.querySelector('#error').classList.contains('hidden')?'':document.querySelector('#error-text').innerText})"));
  await js("creatorPage.page('home')");
  say('首页说话框发到',await js("({target:document.querySelector('#home-target-name').textContent,events:creatorPage.getSnapshot().eventTotal})"));
  await shot('1_首页发话前');
  await js(`(()=>{const p=document.querySelector('#home-prompt');p.value=${JSON.stringify(WORDS)};p.dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#home-submit').click();})()`);
  say('换到项目页、话在对话里',await wait("document.querySelector('#project-page:not(.hidden)')&&document.querySelector('#messages').innerText.includes('这是一次连通测试')",30000));
  const done=await wait(`(()=>{const s=creatorPage.getSnapshot();const msgs=[...document.querySelectorAll('#messages .msg')];const i=msgs.findIndex(m=>m.innerText.includes('这是一次连通测试'));
    return i>=0&&msgs.slice(i+1).some(m=>!m.classList.contains('mine'))&&!s.busy&&s.seatStates.every(x=>x.code==='idle'||x.code==='waiting');})()`,240000);
  const after=await js(`(()=>{const s=creatorPage.getSnapshot();const msgs=[...document.querySelectorAll('#messages .msg')];const i=msgs.findIndex(m=>m.innerText.includes('这是一次连通测试'));
    return {project:s.name,folder:s.folder,seats:s.seats,events:s.eventTotal,page:document.querySelector('#project-page:not(.hidden)')?'project':'home',
      reply:msgs.slice(i+1).filter(m=>!m.classList.contains('mine')).map(m=>m.innerText),last:s.seatStates.map(x=>[x.seat,x.code,x.last&&x.last.code])};})()`);
  after.done=done;say('结果',after);
  await shot('2_项目页显示答复');
  say('窗口显示着吗',win.isVisible());
  if(!done||!after.reply.length)throw Error('Viola没有答完');
};
