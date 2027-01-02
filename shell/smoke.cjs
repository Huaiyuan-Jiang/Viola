const {spawn,spawnSync}=require('node:child_process');const fs=require('node:fs');const path=require('node:path');
process.env.electron_config_cache=path.join(__dirname,'node_modules','.electron-cache');
require('./check-dirs.cjs').keepNewest(path.join(__dirname,'自查','local'),2);
const dir=path.join(__dirname,'自查','local','v2-'+Date.now());fs.mkdirSync(dir,{recursive:true});
const harness=path.join(dir,'harness');fs.mkdirSync(path.join(harness,'自查','local'),{recursive:true});
for(const file of ['window-check.cjs','measure.py'])fs.copyFileSync(path.join(__dirname,file),path.join(harness,file));
const resultFile=path.join(harness,'自查','window-result.json');
function copyArtifacts(){
  const copied=spawnSync(require('./python-bin.cjs').resolvePython(),['-B','copy_check_artifacts.py',path.join(harness,'自查'),path.join(__dirname,'自查','桥接窗口')],{cwd:__dirname,stdio:'inherit',windowsHide:true});
  if(copied.status!==0){process.exitCode=1;return false;}return true;
}
{const {watchWindows}=require('./watch.cjs');const watcher=watchWindows(path.join(dir,'窗口可见性.json'));let watched=false;
  process.on('beforeExit',async()=>{if(watched)return;watched=true;const w=await watcher.stop();
    console.log('这次起的进程里被系统报可见的窗口',w.oursVisible?w.oursVisible.length:'读不到',w.ok?'':JSON.stringify(w.oursVisible).slice(0,600));if(!w.ok)process.exitCode=1;});}
const coreUser=path.join(dir,'核心');fs.mkdirSync(coreUser,{recursive:true});fs.writeFileSync(path.join(coreUser,'默认项目.json'),JSON.stringify({viola:{base:'fake',model:'自查.json'},team:{},plugins:[]}));
const fixtures=spawnSync(require('./python-bin.cjs').resolvePython(),['-B','fixtures.py',dir],{cwd:__dirname,stdio:'inherit',windowsHide:true,env:{...process.env,PYTHONIOENCODING:'utf-8',CREATOR_USER_DIR:coreUser}});
if(fixtures.status!==0)process.exit(1);
const env={...process.env,CREATOR_FAKE_ONLY:'1',CREATOR_SMOKE:'1',CREATOR_AVATAR_PACK:'',CREATOR_CHECK_DIR:dir,CREATOR_START_MS:String(Date.now()),CREATOR_LAUNCHER_PID:String(process.pid),CREATOR_WINDOW_CHECK:path.join(harness,'window-check.cjs'),CREATOR_WINDOW_RESULT:resultFile,CREATOR_USER_DIR:coreUser};delete env.ELECTRON_RUN_AS_NODE;
{const f=path.join(dir,'bases.json');fs.writeFileSync(f,JSON.stringify([{name:'fake',title:'演示用的成员',usable:true,why:'',fix:'',models:[{id:'演示模型',title:'演示模型'}],free_model:false,notes:[],checked_at:0}]));env.CREATOR_BASES_FILE=f;}
const avatarsDir=path.join(dir,'avatars');fs.mkdirSync(avatarsDir,{recursive:true});
{const f=JSON.parse(fs.readFileSync(path.join(dir,'fixtures.json'),'utf8'));f.recents=[f.recents[2],f.recents[0],f.recents[1]];fs.writeFileSync(path.join(avatarsDir,'fixtures.json'),JSON.stringify(f));}
const phaseEnv={main:{},restore:{},avatars:{CREATOR_CHECK_DIR:avatarsDir}};
const next={main:'restore',restore:'avatars'};
function launch(phase){
  const child=spawn(require('electron'),['.','--mute-audio'],{cwd:__dirname,env:{...env,...phaseEnv[phase],CREATOR_START_MS:String(Date.now()),CREATOR_CHECK_PHASE:phase},stdio:'inherit'});
  const timeout=setTimeout(()=>{console.error('窗口验收超时，只结束本启动器创建的 PID',child.pid);if(child.exitCode===null){if(process.platform==='win32')spawnSync('taskkill',['/PID',String(child.pid),'/T','/F'],{windowsHide:true});else try{child.kill('SIGKILL');}catch{}}process.exitCode=1;},240000);
  child.on('exit',code=>{clearTimeout(timeout);process.exitCode=code||0;console.log('窗口验证',phase,'退出码',code);if(!copyArtifacts())return;if(code===0){const checked=spawnSync(require('./python-bin.cjs').resolvePython(),['-B','check_pids.py',resultFile],{cwd:__dirname,stdio:'inherit',windowsHide:true});if(checked.status!==0)process.exitCode=1;else if(next[phase])launch(next[phase]);else copyArtifacts();}});
}
launch('main');
