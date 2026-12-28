process.env.PYTHONNOUSERSITE='1';   // 软件起的 Python（桥接、核心、外部工具设置）都不读用户自己的 Python 包目录，成员放进去的 .pth 进不来
const {app,BrowserWindow,ipcMain,dialog,shell,protocol,Notification,Tray,Menu,nativeImage}=require('electron');
// 软件起的所有子进程（ffmpeg、Python、底座、插件出片……）都继承这一条：裸名字不再先找当前文件夹（导出用项目里的临时文件夹当当前文件夹，
// 成员放一个 ffmpeg.exe 就会被起）。Windows、Node（libuv）和 Python 的 shutil.which 都认它。放在最前面，插件出片那条路也带上
process.env.NoDefaultCurrentDirectoryInExePath='1';
// 核心那边的插件出片（plugins/cut 的 cut export）：软件自己的程序带 --creator-cut-export 起来时只做这一件事，不开窗口、不抢下面「只开一个」的锁，
// 用户开着软件时也能导（见 cut/headless.cjs）。放在最前面，后面的一样都不做
if(process.argv.includes('--creator-cut-still')){
  if(process.env.CREATOR_STILL_DIR===process.cwd())require('./cut/still.cjs').start();
  else app.exit(2);
  return;
}
if(process.argv.includes('--creator-cut-export')){require('./cut/headless.cjs').start();return;}
// 导剪映草稿、别的剪辑软件的工程以前，换上处理好的画面（cut/mended-out.cjs）：只算时间线，不开窗口
if(process.argv.includes('--creator-cut-mended')){require('./quiet.cjs').quiet(app,{always:true});app.setPath('userData',require('node:path').join(require('node:path').dirname(String(process.env.CREATOR_CUT_MENDED||'.')),'profile'));require('./cut/mended-out.cjs').start().then(code=>app.exit(code),()=>app.exit(1));return;}
const {readPack,packAsset,configuredPack,effectivePack,configuredEffects,BUILT_IN}=require('./pack.cjs');const live=require('./live.cjs');const {Thumbs}=require('./thumbs.cjs');
const preview=require('./preview.cjs');const filesPlay=require('./files/play.cjs');   // 资源管理器：放不了的格式转一份再放（files/）
const ui4a=require('./ui4a-host.cjs');
const fs=require('node:fs');const path=require('node:path');
// 最近项目的文件夹不在了（和 interface_bridge.py 的 GONE_FOLDER 同一句，页面认它开头，见 renderer.js 的 FOLDER_GONE）
const GONE_FOLDER='找不到这个文件夹了，可能被改名、挪走或删掉了。';
const {Transport,ARGS,redact}=require('./transport.cjs');const {Bridges,proxy,GONE,keyOf}=require('./bridges.cjs');const bring=require('./bring.cjs');const review=require('./review.cjs');const paste=require('./paste.cjs');
// 只在自查、截图、启动器检查、带 --mute-audio 或 CREATOR_MUTE=1 起时静音（开关加上每个网页静音，见 quiet.cjs）；用户平时用要有声音，看片页放视频要听得见口播。
// 首次开窗前向 Chromium 请求高性能适配器。只有核显时仍用可用设备，尊重显式的省电和软件渲染选项。
if(process.platform==='win32'&&process.env.CREATOR_SMOKE!=='1'&&
   !['disable-gpu','use-angle','force_low_power_gpu','force-low-power-gpu','force-high-performance-gpu'].some(s=>app.commandLine.hasSwitch(s))){
  app.commandLine.appendSwitch('force-high-performance-gpu');
}
// 剪辑页备在新界面后面（second-page.cjs），两页要各用各的进程：Chromium 会把同一个来处的两页塞进一个渲染进程，剪辑时两边互相卡
app.commandLine.appendSwitch('disable-features','ProcessPerSiteUpToMainFrameThreshold');
const muted=require('./quiet.cjs').quiet(app);
// 头像包的图从本机别的文件夹来，只经这个协议给页面，而且只给清单里列的那些图，别的本机路径一概不给。
// 文件面板的缩略图也只经协议给（creator-thumb://t/名字），只给 thumbs.cjs 内存里已经取好的那几张。
protocol.registerSchemesAsPrivileged([{scheme:'creator-pack',privileges:{standard:true,secure:true}},{scheme:'creator-thumb',privileges:{standard:true,secure:true}},
  // 看片页放项目里的视频、看帧图（review.cjs）：要能拖进度条（stream），要能把画面画到 canvas 上存帧（corsEnabled，回的头里带允许）
  {scheme:'creator-media',privileges:{standard:true,secure:true,stream:true,corsEnabled:true}},
  require('./cut/host.cjs').SCHEME, ui4a.SCHEME, require('./lite/widgets-host.cjs').SCHEME]);   // 小组件框（lite/widgets-host.cjs）   // 时间线页放素材（cut/host.cjs）
// 读头像包（pack.cjs 的 readPack 要把 150 多张图整份读一遍核对）：暖的时候也要 1 秒多，冷的时候好几秒，原来在主进程里同步读，窗口跟着晚出来。
// 放到另一个线程里读，主进程接着建窗口；页面要头像、协议给图都等它读完再答。另一个线程起不来、半路退了，就照原来在主进程里读。
function readPackOff(where){
  if(!where)return Promise.resolve({});
  return new Promise(ok=>{let done=false;const give=v=>{if(!done){done=true;ok(v);}},here=()=>{if(!done)give(readPack(where));};
    try{const w=new (require('node:worker_threads').Worker)("const {parentPort,workerData}=require('node:worker_threads');parentPort.postMessage(require(workerData.mod).readPack(workerData.where));",
      {eval:true,workerData:{mod:path.join(__dirname,'pack.cjs'),where}});
      w.once('message',give);w.once('error',here);w.once('exit',here);}
    catch{here();}});
}
function servePack(){
  const where=effectivePack(app.getPath('userData'));const running={where,used:where,ok:false,error:null};
  const errFile=path.join(app.getPath('userData'),'avatar-pack-error.txt');
  // 选的那套读不出来：换软件自带的小薇（used 记实际用上的那套，设置页照它写）；自带的也读不出，页面就不画头像。
  // 自查用环境变量 CREATOR_AVATAR_PACK 点名的包读不出就照实读不出，不换（自查要量的就是那一包）
  const ready=readPackOff(where).then(loaded=>!loaded.error||!where||where===BUILT_IN||process.env.CREATOR_AVATAR_PACK!==undefined?loaded
    :readPackOff(BUILT_IN).then(own=>{if(!own.manifest)return loaded;running.used=BUILT_IN;return Object.assign(own,{firstError:loaded.error});})).then(loaded=>{
    const err=loaded.firstError||loaded.error;
    try{if(err){fs.mkdirSync(app.getPath('userData'),{recursive:true});fs.writeFileSync(errFile,new Date().toISOString()+' '+where+'\n'+err+'\n');}else fs.rmSync(errFile,{force:true});}catch(e){console.error(e);}
    running.ok=!!loaded.manifest;running.error=err||null;
    // 手机远控（remote/server.py 的 avatar_root）照这一份给手机头像，和桌面用的是同一套，不另外判断
    try{fs.mkdirSync(app.getPath('userData'),{recursive:true});fs.writeFileSync(path.join(app.getPath('userData'),'avatar-pack-used.json'),JSON.stringify({where:running.ok?running.used:null,ok:running.ok}));}catch(e){console.error(e);}
    return loaded;});
  Object.defineProperty(running,'ready',{value:ready});   // 设置页、启动检查要「读上没有」时先等它（不进 JSON）
  protocol.handle('creator-pack',async req=>{
    const loaded=await ready;
    let rel='';try{rel=decodeURIComponent(new URL(req.url).pathname.slice(1));}catch{}
    const file=loaded.files&&Object.hasOwn(loaded.files,rel)?loaded.files[rel]:null;
    // 给图前再核一次（读包以后换成了链接、或路径上某一层指到包外，一律 404），再从核过的那个打开的文件里直接读字节（有上限、不收空文件），
    // 不按路径交出去重开；响应头照文件头认出的类型写
    const asset=file&&loaded.root?packAsset(loaded.root,file):null;
    return asset?new Response(asset.bytes,{headers:{'content-type':asset.type}}):new Response('',{status:404});
  });
  // 没有头像包回 null：页面不画头像（不退回代码画的小人）。只有自查明说不用头像包（smoke.cjs 设 CREATOR_AVATAR_PACK 为空）时回 false，
  // 页面照旧加载代码画的小人，给窗口检查（window-check.cjs）量动画；用户那边走不到这条。
  ipcMain.handle('creator:pack',async()=>{const loaded=await ready;return loaded.manifest?{base:'creator-pack://pack',manifest:loaded.manifest}:process.env.CREATOR_AVATAR_PACK===''?false:null;});
  ipcMain.handle('creator:effects',()=>configuredEffects(app.getPath('userData')));
  return running;
}
const smoke=process.env.CREATOR_SMOKE==='1';
// 自查截图默认按 100% 画；CREATOR_SCALE（只认 1、1.25、1.5、1.75、2）让开始几屏自查（lite/开始几屏自查.cjs）模拟高分屏的缩放
if(smoke)app.commandLine.appendSwitch('force-device-scale-factor',/^(1|1\.25|1\.5|1\.75|2)$/.test(process.env.CREATOR_SCALE||'')?process.env.CREATOR_SCALE:'1');
if(smoke)app.setPath('userData',path.join(process.env.CREATOR_CHECK_DIR,'electron-profile'));
// 启动器自查（launcher_check.py）用：单独的用户目录、开完截一张图、过一会儿自己按关闭按钮那条路关掉。平时不设。
const check={userData:process.env.CREATOR_USER_DATA,shot:process.env.CREATOR_SHOT,quitAfter:Number(process.env.CREATOR_QUIT_AFTER_MS)||0,status:process.env.CREATOR_STATUS_FILE};
if(!smoke&&check.userData)app.setPath('userData',check.userData);
// 平时窗口自己的数据放在 %LOCALAPPDATA%\小薇\窗口，老版本的窗口数据目录搬过来（见 userdata.cjs）。
// 要在下面「只开一个」的锁之前：锁也在这个文件夹里
// 旧产品名下的两个文件夹第一次打开时搬到新名字（old-folders.cjs），要在下面定 userData 之前
if(!smoke&&!check.userData)require('./old-folders.cjs').folders(process.env);
if(!smoke&&!check.userData)app.setPath('userData',require('./userdata.cjs').place(app.getPath('userData'),process.env.LOCALAPPDATA));
// 先用老版本的窗口数据目录迁移设置，再设置窗口的名称。Windows 通过同标识的开始菜单快捷方式识别通知。
// 激活标识必须与发布包一致，否则 Electron 默认每次启动都会生成一个新值。
if(process.platform==='win32'){
  const name='小薇';
  app.setName(name);
  app.setToastActivatorCLSID('{1269316D-9245-4F4F-943F-FEE3024E04AE}');
  app.setAppUserModelId(name);
}
// macOS：.app 里没有 Windows 那个启动器，包里自带的 Python 和 ffmpeg 在这里接上（见 mac-runtime.cjs）。Windows 不走这一行
if(process.platform==='darwin')require('./mac-runtime.cjs').prepare(process.env,path.join(__dirname,'..'));
if(process.platform==='darwin')app.setName('小薇');   // 菜单、钥匙串、通知里都是这个名字，不是包名
// 核心自己的用户目录（用户自己的新项目默认一组存在那里，核心认 CREATOR_USER_DIR）：窗口用了单独的用户目录（自查、截图、CREATOR_USER_DATA）时，
// 核心的也放进这个用户目录里的「核心」，两样都不碰真的 %APPDATA%；外面已经指定了 CREATOR_USER_DIR 就照外面的。平时（没指定单独的用户目录）照核心自己的默认。
// 自查时外面带进来的 CREATOR_USER_DIR 只认这次自查自己的文件夹里的（smoke 的 CREATOR_CHECK_DIR、单独的用户目录），别处的（比如真的核心用户目录）一律换掉（prefs.cjs 的 checkCoreDir）
if(smoke||check.userData)process.env.CREATOR_USER_DIR=require('./prefs.cjs').checkCoreDir(process.env.CREATOR_USER_DIR,[process.env.CREATOR_CHECK_DIR,app.getPath('userData')],path.join(app.getPath('userData'),'核心'));
// 第一次打开时的引导代装的程序（onboard-ipc.cjs）：几个文件夹追加在这个进程 PATH 的最后，桥接、核心、底座都继承，装好马上认得；用户自己装的排在前面。只改软件自己的进程，不改用户的 PATH
require('./onboard-ipc.cjs').extendPath(process.env);
// 软件自己的程序（[程序, 应用文件夹]，打成单个程序时只有程序）：桥接、核心、插件都继承，plugins/cut 照它起隐藏窗口出片
process.env.CREATOR_CUT_APP=JSON.stringify(app.isPackaged?[process.execPath]:[process.execPath,app.getAppPath()]);
// 真底座自查（check_home_real.cjs）用：窗口不显示、不节流，跑完 CREATOR_REAL_CHECK 指的脚本就关。必须同时给单独的用户目录才生效，平时不设。
const hiddenCheck=!smoke&&process.env.CREATOR_HIDDEN==='1'&&!!check.userData;
const {firstShow}=require('./first-show.cjs');
let opened=null;   // 主窗口什么时候能露出来（first-show.cjs）；拿到前面一律叫它的 raise
// 多久还没画好就问用户。新界面 15 秒没画好会自己换回旧界面（lite-host.cjs），要留够换过去再画一遍的时间
const LATE_MS=60000;
// 几种提示框（first-show.cjs 的 BUTTONS，按钮次序要一样）。cancelId：按 Esc、点右上角都只是先收掉，过一会儿还没好再问，不会退出或重开
const ASK_BOX={
  late:{message:'小薇还没打开好',detail:'电脑忙的时候会慢一点，可以先点「再等一会儿」。一直没出来，就点「重新打开」。',buttons:['再等一会儿','重新打开','退出'],cancelId:0},
  lost:{message:'小薇的画面不见了',detail:'点「恢复画面」只是把窗口重新显示出来，正在做的事不会停。',buttons:['恢复画面','退出'],cancelId:2},
  dead:{message:'小薇的画面还是出不来',detail:'这次只能把小薇整个关掉重开，正在做的事会停下来。想继续用请点「重新打开」。',buttons:['重新打开','退出'],cancelId:2}};
ASK_BOX.gone={message:'小薇的画面暂时出不来',detail:'有时过几秒自己会好，先点「再等一会儿」。点「重新打开」会整个关掉重开，正在做的事会停下来。',buttons:ASK_BOX.late.buttons,cancelId:0};   // 用着用着显卡进程没了
// 首页一次都没画出来过，用户点「重新打开」：那一次带上 --disable-gpu，不靠显卡画（显卡驱动有毛病的电脑，照原样重开多少次都一样）。只管那一次：从那一次里再重开（更新、换设置）就不带了
const NO_GPU='--disable-gpu',plainArgs=()=>process.argv.slice(1).filter(a=>a!==NO_GPU);
if(process.argv.includes(NO_GPU)){const again=app.relaunch.bind(app);app.relaunch=o=>again({args:plainArgs(),...o});}
// 只开一个：再双击一次就把已经开着的窗口拿到前面，不再起第二份（两份会抢同一个项目）。
const first=smoke||app.requestSingleInstanceLock();
if(!first)app.quit();
// 这边正在关（停活、关后台要几秒）时又双击了一次：新开的那份拿不到锁自己退了，这边关完也退，用户那一下就没了。这时记下关完再开一份
// （双击好几下只开一份：relaunch 调几次关完就起几份）
let relaunched=false;
let browserHost=null;   // 内置浏览器（browser/host.cjs 的 register 交回的），窗口自查要用它扮用户在浏览器里登录
app.on('second-instance',()=>{if(closing){if(!smoke&&!hiddenCheck&&!relaunched){relaunched=true;app.relaunch();}return;}if(opened)opened.raise();});   // 页面还没画好时不把空窗口叫出来（first-show.cjs）
// 苹果上点程序坞的图标：主窗口收起来了、最小化了就拿出来，和 Windows 上再双击一次一样（正在关的也关完再开一份）。已经看得见的，系统自己会拿到前面
if(process.platform==='darwin')app.on('activate',(_e,seen)=>{if(!closing&&seen&&win&&!win.isDestroyed()&&win.isVisible())return;app.emit('second-instance');});
if(process.platform==='darwin')app.on('open-file',e=>{e.preventDefault();if(opened)opened.raise();});   // 往图标上拖文件：软件不从这里开项目，只把窗口拿出来
let talkWin=null,talkShow=null;
// 自查模式（smoke 或 hiddenCheck）里任何窗口都不许露出来：show、showInactive、focus、restore、maximize、minimize（最小化也会让隐藏窗口出现在任务栏）、moveTop、setFullScreen 一律不执行，只记一笔，
// 验收最后要求这本账是空的。不靠起进程时的 windowsHide（它只吞掉第一次显示，第二次照样露）。
const exposeAttempts=[];
// 自查模式下也不弹系统的窗口（选文件夹对话框、资源管理器、用默认程序打开），只记一笔；资源管理器不在这次起的进程树里，窗口监视看不到它
function blockedInCheck(what){if(!(smoke||hiddenCheck))return false;exposeAttempts.push({window:'system',call:what,at:Date.now()});return true;}
function keepHidden(w,name){if(!(smoke||hiddenCheck))return w;
  for(const m of ['show','showInactive','focus','restore','maximize','minimize','moveTop','flashFrame','setFullScreen'])w[m]=()=>{exposeAttempts.push({window:name,call:m,at:Date.now()});};return w;}
let thumbs=null;
// 自查模式里主进程没接住的异常：不许让 Electron 弹「A JavaScript error occurred in the main process」那个看得见的框，
// 只记进 mainErrors 和日志，验收据此判失败。两道：先接住异常（有了这个监听，Electron 不再走它自己弹框的那一步）；
// 万一还有地方直接调系统的报错框、消息框，也换成只记一笔（记进 exposeAttempts，验收要求那本账是空的）。
const mainErrors=[];
if(smoke||hiddenCheck||check.userData){
  process.on('uncaughtException',e=>{mainErrors.push({error:String(e&&e.stack||e),at:Date.now()});console.error('[自查] 主进程没接住的异常：',e);});
  for(const m of ['showErrorBox','showMessageBox','showMessageBoxSync'])dialog[m]=(...a)=>{exposeAttempts.push({window:'dialog',call:m,at:Date.now(),text:a.filter(x=>typeof x==='string').join(' / ').slice(0,300)});return m==='showMessageBox'?Promise.resolve({response:0,checkboxChecked:false}):0;};
}
// quitting：这次是真退出（托盘里点退出并确认、自查和启动器检查到点关、系统关机注销），关窗口不再收进托盘。tray：托盘那一头（tray.cjs）。
let second=null;   // 备在新界面后面的那一页（second-page.cjs）：剪辑页、白模页
// 现在在前面的那一页：说给页面听的话都发给它，也只放它那个项目的素材
const front=()=>second&&second.shown&&second.page||win.webContents;
let bgDown=new Set(),pageFolder=null,opening=0,win,bridge,closing=false,quitting=false,deciding=false,tray=null,exitCode=0,recents=[],currentFolder=null,knownFolders=new Set(),notifier=null,view={page:'home',folder:null},recentsAt=0;
// 真退出：自查、启动器检查到点关，托盘里确认退出，都走这里；关窗口那一下照样停下自己的活（见 win.on('close')）
function realQuit(){quitting=true;if(win&&!win.isDestroyed())win.close();else app.quit();}
const safeJson=require('./safe-json.cjs');
const recentFile=()=>path.join(app.getPath('userData'),'recent.json');
// 窗口自己的设置（现在只有新项目放在哪）
const settingsFile=()=>path.join(app.getPath('userData'),'shell-settings.json');
const corruptNotices=[];let pageNotified=false;
function queueNotice(message){console.warn('[设置恢复]',message);if(pageNotified&&win&&!win.isDestroyed()){try{front().send('creator:event',{type:'notice',message});return;}catch{}}if(!corruptNotices.includes(message))corruptNotices.push(message);}
function flushNotices(){pageNotified=true;if(!win||win.isDestroyed())return;while(corruptNotices.length){const message=corruptNotices.shift();try{front().send('creator:event',{type:'notice',message});}catch{}}}
const shellStore=safeJson.shellSettingsStore(settingsFile,{onNotice:queueNotice});
function shellSettings(strict=false){return shellStore.read(strict);}
function saveShellSettings(v){shellStore.save(v);}
function updateShellSettings(change){shellStore.update(change);}
// 「文档」在哪：系统要不到时（用户文件夹不全、被策略挡着，自查的假用户目录里也是这样）回 null，新项目照样放用户文件夹下、新建框照样能开，不让 getPath 抛错把框挡掉
const docsDir=()=>{try{return app.getPath('documents');}catch(e){return null;}};
// 新项目放在哪个文件夹下：苹果上用「影片」（剪辑软件都放那里）。「文稿」归系统管着，第一次进去要弹框问用户，点了不允许就建不了项目，开了 iCloud 的还会把素材都传上去
const projectsHome=()=>{if(process.platform!=='darwin')return docsDir();try{return app.getPath('videos');}catch(e){return null;}};
const defaultProjectsDir=()=>process.env.CREATOR_PROJECTS_DIR||require('./projects.cjs').defaultRoot(projectsHome(),app.getPath('home'));   // 「文档」在同步盘里时放用户文件夹下
function resetProjectsDir(){updateShellSettings(s=>{delete s.projectsDir;});}
function projectsDir(){const s=shellSettings().projectsDir;return typeof s==='string'&&path.isAbsolute(s)?s:defaultProjectsDir();}
// 窗口原生底色（还没画出页面那一下看到的颜色）：页面每次定深浅色都告诉主进程（creator:window-theme），记在 shell-settings.json，下次开窗口照它；
// 没记过跟系统。颜色是 ui/palettes.css 默认那套的 --mica（深色 --g1）
const WIN_BG={dark:'#181818',light:'#f3f3f6'};
// 软件图标（小薇头像，紫底）：窗口、任务栏、托盘都用它；启动器 exe 编译时也带上同一个（make_launcher.py）
// viola-2.ico 和 viola.ico 是同一张图。Windows 按路径记住图标，同一个文件名换了内容，任务栏还画旧的；以后再换图，这里的文件名也要跟着换
const APP_ICON=path.join(__dirname,'icon',process.platform==='darwin'?'mark-54.png':'viola-2.ico');   // 苹果上读不了 .ico
// 任务栏上的图标：窗口设了 icon 仍会被按程序标识归组、显示 electron.exe 自带的原子图标。给窗口写上任务栏用的图标和重开命令，任务栏就用小薇的图标
// 重开命令是固定到任务栏以后再点它时起的：发布包里（shell 在「程序文件…」里、上一层有启动器）写启动器，它先把自带的 Python 交给 Electron
// （CREATOR_PYTHON、PATH）；直接起 electron.exe 就没有这些，干净电脑上后台起不来。从源码检出时照旧起 Electron
function relaunchCommand(){const launcher=path.join(__dirname,'..','..','打开小薇.exe');return path.basename(path.join(__dirname,'..')).startsWith('程序文件')&&fs.existsSync(launcher)?`"${launcher}"`:`"${process.execPath}" "${app.getAppPath()}"`;}
function taskbarIcon(w){if(process.platform!=='win32'||!w||!fs.existsSync(APP_ICON))return;try{w.setAppDetails({appId:'小薇',appIconPath:APP_ICON,appIconIndex:0,relaunchCommand:relaunchCommand(),relaunchDisplayName:'小薇'});}catch(e){console.error('taskbar icon',e&&e.message);}}
function winTheme(){const t=shellSettings().windowTheme;return t==='dark'||t==='light'?t:require('electron').nativeTheme.shouldUseDarkColors?'dark':'light';}
const {suggestName,shownRoot,createProject,madeStore}=require('./projects.cjs');const madeFolders=madeStore(path.join(app.getPath('userData'),'made-folders.json'));   // 新建项目：起名字的规矩（tests/projects.test.cjs）
function showing(){const e=pageFolder&&bridge&&bridge.pool.entry(pageFolder);return e?e.folder:null;}
const recentStore=safeJson.recentsStore(recentFile,{onNotice:queueNotice});
function saveRecents(){const r=recentStore.save(recents,(cur,disk)=>Nav.trim([...cur,...disk.filter(d=>d&&!cur.some(c=>c&&c.folder===d.folder))],MAX_RECENTS));recents=r.list;}   // 左栏每几秒查一次，没变就不写盘；暂时读不到时不拿空列表覆盖，解锁后自动合并落盘
function recentFields(value){return {folder:value.folder,name:value.name,latest:value.latest?{group:value.latest.group,status:value.latest.status}:null,state:value.state,names:value.names,project:value.project,for_owner:value.for_owner,pendingOwnerCount:value.pendingOwnerCount};}
// 打开过的项目都留在左栏（首页照旧只摆前三个）。
// 多到 MAX_RECENTS 个才去掉最久没打开、手上没事的（projects-nav.js 的 trim，还在干活、在等你回复的不去掉）。
// 查状态不跟着变多：每次只查最近的 READ_HEAD 个、在干活和等你回复的，其余的轮着查 READ_MORE 个（projects-nav.js 的 toRead）
const MAX_RECENTS=200,READ_HEAD=12,READ_MORE=3,Nav=require('./projects-nav.js'),AgentLink=require('./agent-link.cjs');let readAt=0;
function remember(value){const was=recents.find(p=>p.folder===value.folder);recents=Nav.trim([{...recentFields(value),...(was&&was.from?{from:was.from}:{})},...recents.filter(p=>p.folder!==value.folder)],MAX_RECENTS);try{saveRecents();}catch(e){console.error('保存最近项目失败：',e);}}   // 存不下（C 盘满了）不耽误打开项目。from：别的 AI 建的项目，首页标出来自哪家（agent-link.cjs）
// 左栏用的最近项目：后台桥接停了的那几个标上（只给页面看，不存盘）
// 有话排着等开工的项目（parallel.cjs）也标上 queued，新界面左栏画「排队中」
function withDown(){const q=bridge&&bridge.pool&&bridge.pool.gate?bridge.pool.gate.folders().map(keyOf):[];if(!bgDown.size&&!q.length)return recents;return recents.map(p=>{const d=bgDown.has(p.folder),w=q.includes(keyOf(p.folder));return d||w?{...p,...(d?{down:true}:{}),...(w?{queued:true}:{})}:p;});}
async function refreshRecents(first){
  // 桥接一次最多读三个，打开过的项目多了就分几次读（左栏要看到每个项目现在怎么样）
  // first：只读前面这几个（打开软件时先读首页三张卡要的，见 creator:bootstrap；其余的页面画好后再读全部）
  if(closing||bridge.dead)return recents;   // 正在关窗口：左栏那几秒一次的查询不再去问已经在停的后台
  recents=AgentLink.merge(recents,{userData:app.getPath('userData'),background:true});   // 别的 AI 建的、接着做的项目并进来（agent-link.cjs）
  let folders;if(first>0)folders=recents.slice(0,first).map(p=>p.folder);else{const r=Nav.toRead(recents,READ_HEAD,readAt,READ_MORE);folders=r.folders;readAt=r.at;}
  const states=[];for(let i=0;i<folders.length;i+=3)states.push(...await bridge.call('recentStates',{folders:folders.slice(i,i+3)}));if(!(first>0))recentsAt=Date.now();
  recents=recents.map(p=>Nav.merge(p,states.find(s=>s.folder===p.folder)));
  try{saveRecents();}catch(e){console.error('保存最近项目失败：',e);}
  // 后台项目的桥接停了：只给页面看（左栏标出了问题），不存盘
  // 系统通知只看这次刚查到的（不看存盘里旧的），名字取最近列表里的
  if(notifier)notifier.observe(states.map(s=>({...s,name:(recents.find(p=>p.folder===s.folder)||{}).name})));
  return withDown();
}
// 「AI 之间的对话」窗口：只开一个，再点就拿到前面；数据走桥接的 talk（用主窗口已经取好的历史，不另外调核心）；主窗口关时一起关。
function openTalk(){
  if(talkWin&&!talkWin.isDestroyed()){if(smoke||hiddenCheck)return;if(!talkShow.stuck())return talkShow.raise();talkWin.destroy();}   // 很久都没画出来的那一个扔掉，重开一个
  // 先不显示、底色按深浅色定好，页面画好第一帧（ready-to-show）才显示：深色时不先闪一下白底
  talkWin=new BrowserWindow({width:760,height:820,minWidth:520,minHeight:480,frame:false,show:false,backgroundColor:WIN_BG[winTheme()],icon:APP_ICON,title:'AI 之间的对话',...require('./mac-window.cjs').frame,
    webPreferences:{preload:path.join(__dirname,'preload-ai-talk.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:!smoke&&!hiddenCheck}});
  taskbarIcon(talkWin);
  keepHidden(talkWin,'ai-talk');
  const w=talkWin;talkShow=firstShow(w,{quiet:smoke||hiddenCheck,auto:true,late:15000,ask:()=>new Promise(()=>{})});   // 没画好不露出来；不另外弹提示框，再点一次就重开
  talkWin.webContents.setWindowOpenHandler(()=>({action:'deny'}));talkWin.webContents.on('will-navigate',e=>e.preventDefault());
  w.on('closed',()=>{if(talkWin===w)talkWin=null;});
  return talkWin.loadFile('ai-talk.html');
}
// 苹果：屏幕顶上的菜单（没有「编辑」这一栏，拷贝、粘贴、全选的快捷键全部失灵）、「关于」里的字。苹果版不自动更新（换了文件签名就坏了），
// 更新那个频道照样要有人答，回「没有更新地址」：页面写要重新下载，不摆开关和按钮
function macSetup(){
  const M=require('./mac-window.cjs');let version='';try{version=String(JSON.parse(fs.readFileSync(path.join(__dirname,'package.json'),'utf8')).version||'');}catch{}
  app.setAboutPanelOptions({applicationName:'小薇',applicationVersion:version,version:'',copyright:''});
  M.watchFull(app);M.nameDialogs(dialog);Menu.setApplicationMenu(Menu.buildFromTemplate(M.menu({open:()=>opened&&opened.raise(),
    settings:()=>{if(!opened||!win||win.isDestroyed())return;opened.raise();front().executeJavaScript(M.SETTINGS_KEY).catch(()=>{});},showData:()=>{if(!blockedInCheck('showItemInFolder:data'))shell.showItemInFolder(app.getPath('userData'));}})));
  try{ipcMain.handle('creator:update',()=>({version,updatedAt:0,hasSource:false,auto:false,autoUnreadable:false,canRollback:false,rollbackTo:version,state:'no-source'}));}catch{}   // 从 boot.cjs 进来的（在苹果上跑源码），它自己已经登记了
}
// 选中和第一份快照在桥接里是一件事：快速连开两个项目，打开 A 拿回来的一定是 A 的快照
// 每个项目各用一个桥接（bridges.cjs）：切到别的项目时，这个项目里在干活的 AI 接着干
// 连点几个项目：只有最后点的那个算眼前这个（桥接那边见 Bridges.open 的 ticket，页面那边见 renderer.js 的 opens）
async function open(folder,boot,known){const mine=++opening;const r=await bridge.call('open',{folder,rawEvents:false,legacy:false,...(known?{known}:{})});const value=r&&r.snapshot;if(!value||value.folder!==r.folder)throw Error('打开项目时项目又换了，请再点一次。');bgDown.delete(value.folder);bgDown.delete(folder);if(mine===opening)currentFolder=value.folder;knownFolders.add(value.folder);if(pageFolder&&keyOf(pageFolder)===keyOf(value.folder))bridge.pool.show(value.folder);if(!boot||mine===opening)remember(value);if(bridge.pool&&bridge.pool.gate)value.queued=bridge.pool.gate.of(value.folder);return value;}   // boot：软件一起来时恢复的上次项目；那期间用户已经自己开了别的，不把它挪回最近列表最前面
// 设置页选的转写轨道交给桥接：桥接之后起的核心、插件进程环境里都带 CREATOR_TRANSCRIBE_MODE
// 每个项目各有一个桥接：开着的都交一遍，以后新起的也先交（bridges.cjs 的 everyone）
const TICK_MS=30000;   // 主进程替页面看定时、收尾的间隔
function pushTranscribe(mode){if(mode!=='timed'&&mode!=='text')return Promise.resolve(null);const job=t=>t.call('transcribeMode',{mode});job.kind='transcribe';return bridge.pool.everyone(job).catch(e=>{console.error(e);return null;});}
app.whenReady().then(async()=>{
  if(!first)return;
  if(process.platform==='darwin'&&!smoke&&!hiddenCheck&&!check.userData&&!require('./mac-place.cjs').ask({app,dialog,Menu}))return app.exit(0);   // 没拖进「应用程序」就打开的，先提醒一句
  // 下面所有 ipcMain.handle 出的 Node 磁盘错（EPERM、EBUSY 这类）不把英文原文和本机路径交给页面（ipc-errors.cjs）；要在第一个 handle 之前包上
  require('./ipc-errors.cjs').wrap(ipcMain);
  // 主窗口的页面画好第一帧才露出来；以前屏幕上一直是「正在打开」的小卡片（loading.cjs），再双击叫出来的也是它。
  // 一直画不出来（LATE_MS）就弹系统的提示框，让用户选再等、重开还是退出。从这里就开始算，建窗口以前卡住了也问得到
  const leave=()=>{setTimeout(()=>{if(closing||quitting)app.exit(0);},45000);realQuit();};   // 收尾也卡住时，45 秒后直接退（正常收尾里等一个卡住的后台最多 17 秒）：不然点了没反应，也不会重开
  const isClosing=()=>closing||quitting;
  const died=pid=>{try{process.kill(pid,0);return false;}catch(e){return !!e&&e.code==='ESRCH';}};   // 信号 0 只问不动它。明说没有这个进程才算没了，查不了、没权限都当还活着
  // 卡片和主窗口属于同一次启动，设置暂时被占用时只等一轮。后来新开的窗口仍读最新主题。
  let openingTheme;
  const startupTheme=()=>openingTheme??=winTheme();
  let card=null;if(!smoke&&!hiddenCheck)try{card=require('./loading.cjs').openCard({BrowserWindow,screen:require('electron').screen,light:startupTheme()==='light',background:WIN_BG[startupTheme()],icon:APP_ICON,title:'小薇',dress:taskbarIcon,isClosing});}catch(e){console.error('加载画面没开起来：',e);}   // 开不起来不挡软件打开
  const over=()=>process.platform==='darwin'?require('./mac-window.cjs').sheet([win,card&&card.win]):[];   // 苹果上提示框要挂在一个窗口上（见 mac-window.cjs）
  opened=firstShow(null,{quiet:smoke||hiddenCheck,auto:true,filled:true,late:LATE_MS,card,isClosing,page:()=>front(),
    gpu:()=>{if(process.argv.includes(NO_GPU))return '';const g=app.getAppMetrics().filter(m=>m.type==='GPU');return !g.length?'none':g.some(m=>!died(m.pid))?'alive':'dead';},   // 显卡进程没了、又没有再起的，child-process-gone 不一定报，进程表上也会一直留着它，要再核一下还活没活。带 --disable-gpu 的不靠它画，不问
    ask:(signal,kind)=>blockedInCheck('showMessageBox')?null:dialog.showMessageBox(...over(),{type:'info',title:'小薇',defaultId:0,noLink:true,...ASK_BOX[kind],signal}),quit:leave,
    restart:kind=>{relaunched=true;app.relaunch(kind==='late'?{args:[...plainArgs(),NO_GPU]}:undefined);leave();},
    // 露出来以后页面进程没了：只重画页面，后台的活不停。新界面自己会换回旧界面（lite-host.cjs），不用这里动手
    redraw:auto=>{if(auto&&liteHost&&liteHost.current!=='classic')return;if(liteHost)liteHost.redraw();else win.webContents.reload();}});
  app.on('child-process-gone',(_e,d)=>{if(d&&d.type==='GPU'&&d.reason!=='clean-exit')opened.lose(false);});
  if(process.platform==='darwin')macSetup();
  const pack=servePack();
  const tally=require('./tally.cjs');tally.start({app,checking:smoke||hiddenCheck||!!check.userData,python:process.env.CREATOR_PYTHON||'python',front});tally.listen(ipcMain);   // 匿名用量统计：在各处登记频道以前接上，做完一件事在旁边记一笔（tally.cjs）
  require('./telemetry-ipc.cjs').register({ipcMain,app,BrowserWindow,checking:(smoke||hiddenCheck||!!check.userData)&&process.env.CREATOR_TELEMETRY_SHOW!=='1'});tally.opened();tally.watch(app);   // 统计的开关先对好，再起后台。CREATOR_TELEMETRY_SHOW=1 时自查里也照常弹说明框，只给隐身桌面里走真窗口用
  // 缩略图辅助进程一启动就起，整个会话留着（代价是一直多占约 100 MiB）。第一次要图时才起会让主进程停顿一下，所以一启动就起。
  // 启动时主进程偶尔停约半秒是 Chromium 自己读显示器颜色配置（不带辅助进程也有），不是这里。
  // 辅助进程不画东西，关掉它自己的显卡进程（只在这个辅助进程上关，主窗口照旧用显卡）：它整个从 101 MB 降到 56 MB，取缩略图用的是 Windows 外壳，不走 Chromium 的显卡
  thumbs=new Thumbs({profile:path.join(app.getPath('userData'),'thumb-helper'),idleMs:Infinity,flags:['--disable-gpu','--disable-software-rasterizer']});const helperUp=thumbs.start();
  // 量启动时主进程停在哪（CREATOR_LOOP_PROBE=结果文件，自查用，平时不设）：每 10 毫秒记一次计时器间隔，标出辅助进程连上、窗口建好、页面加载完的时刻，页面加载完 5 秒后写盘。
  const probe=process.env.CREATOR_LOOP_PROBE?{t0:performance.now(),marks:{},gaps:[]}:null;
  if(probe){let last=probe.t0;probe.clock=setInterval(()=>{const n=performance.now();if(n-last>30)probe.gaps.push([Math.round(last-probe.t0),+(n-last).toFixed(1)]);last=n;},10);
    probe.mark=k=>{probe.marks[k]=Math.round(performance.now()-probe.t0);};helperUp.then(()=>probe.mark('helperConnected'),()=>probe.mark('helperFailed'));}
  protocol.handle('creator-thumb',req=>{let key='';try{key=new URL(req.url).pathname.slice(1);}catch{}const png=thumbs.png(key);
    return png?new Response(png,{headers:{'content-type':'image/png','cache-control':'private, max-age=3600'}}):new Response('',{status:404});});
  protocol.handle('creator-media',req=>{const f=showing();return preview.serve(f,req)||filesPlay.serve(f,req)||review.serve(f,req);});
  if(smoke)recents=recentStore.seed(JSON.parse(fs.readFileSync(path.join(process.env.CREATOR_CHECK_DIR,'fixtures.json'),'utf8')).recents);
  else{recents=recentStore.load();}
  // 最近项目的清单在哪，告诉后台（core/bases/consent.py 的 projects）：用户没点头让看电脑上的 AI 时，只照常查他项目里正在用的那几家。要在下面起桥接之前
  process.env.CREATOR_RECENTS=recentFile();
  const settingsMod=require('./settings.cjs');
  const recording=settingsMod.recordingChoice(require('./prefs.cjs').coreDir(),dialog,()=>win);
  recents=AgentLink.merge(recents,{userData:app.getPath('userData'),background:true});   // 别的 AI 建的、接着做的项目并进首页（agent-link.cjs）
  // 后台项目的桥接报的错不打扰眼前的页面：记下来，左栏那个项目标出了问题（bgDown），切回去时重新起一个
  const pool=new Bridges({make:()=>new Transport({real:!smoke}),onMessage:(t,msg,folder)=>{if(msg.type!=='error')return;if(t===pool.general||t===pool.active){if(win&&!win.isDestroyed())front().send('creator:event',msg);}else if(folder&&t.dead){bgDown.add(folder);console.error('后台项目的桥接：',folder,msg.message);}}});
  // 同时干活的项目有个上限（parallel.cjs）：叫停着的项目开工前先看有几个在干活，到了上限新界面的话排队、别的入口回 blocked
  // 排着的话存在窗口用户目录里（退出、崩了再打开还在）；读回来的先不交，等页面画好（下面 liteHost.start 之后）再开始交，用户先看得到它们在排队
  const P=require('./parallel.cjs');pool.gate=new P.Gate({pool,send:(m,f)=>pool.direct(m,f),store:P.fileStore(path.join(app.getPath('userData'),P.QUEUE_FILE)),held:true});
  bridge=proxy(pool);setInterval(()=>{pool.reap().catch(e=>console.error(e));},15000);
  // 别家 AI 软件配置里那条命令（固定入口）每次打开都指向这一份小薇（agent-link.cjs）
  try{AgentLink.start({checking:smoke||hiddenCheck||!!check.userData||process.platform==='darwin'&&require('./mac-place.cjs').misplaced(process.execPath)});}catch(e){console.error('接入入口没刷新：',e);}   // 出错不挡软件打开
  // 手机远控的服务进程由这个窗口起时，手机对项目说的话交给窗口里那个项目的桥接办，不和窗口抢项目锁（window-relay.cjs、remote/handoff.py）
  try{const relay=require('./window-relay.cjs').start({pool,isClosing:()=>closing||quitting});require('./remote-ipc.cjs').serveEnv(relay.serveEnv);}catch(e){console.error('窗口转交没开起来，手机的话由远控服务自己做：',e);}   // 开不起来不挡软件打开
  // 软件一起来就开上次的项目、读首页三张卡（startBoot 在下面）：和建窗口、页面加载同时做，不等页面来要
  let early=startBoot();early.catch(()=>{});
  // 正常打开时窗口不比屏幕能用的地方大（小屏幕上 900 高会伸到任务栏下面去，只有真显示时才看得见，自查一直用固定尺寸）
  const work=(!smoke&&!hiddenCheck)?require('electron').screen.getPrimaryDisplay().workAreaSize:{width:Infinity,height:Infinity};
  win=new BrowserWindow({width:Math.min(1280,work.width),height:Math.min(900,work.height),minWidth:Math.min(960,work.width),minHeight:Math.min(650,work.height),frame:false,show:false,backgroundColor:WIN_BG[startupTheme()],icon:APP_ICON,title:'小薇',...require('./mac-window.cjs').frame,webPreferences:{spellcheck:false,preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true,backgroundThrottling:!smoke&&!hiddenCheck}});
  keepHidden(win,'main');
  taskbarIcon(win);
  opened.attach(win);
  const firstShown=Promise.race([opened.ready,new Promise(ok=>setTimeout(ok,15000))]);
  ipcMain.on('creator:window-theme',(_,t)=>{if(t!=='dark'&&t!=='light')return;try{updateShellSettings(s=>{if(s.windowTheme===t)return false;s.windowTheme=t;});}catch{}
    for(const w of [win,talkWin])if(w&&!w.isDestroyed())w.setBackgroundColor(WIN_BG[t]);});
  // 软件自带的检查在页面上叫什么（check-names.cjs：只认 checks_templates 里的 title，核心也照它）：开窗口前读一次，preload 同步取走，页面一画出来就照它叫
  // studio 的输入守卫（studio-guard.js）：preload 开页面前同步问一次在不在，在的话 studio-loader 在 renderer.js 前面同步加上
  ipcMain.on('creator:studio-guard',e=>{e.returnValue=fs.existsSync(path.join(__dirname,'studio-guard.js'));});
  const checkNames=require('./check-names.cjs').read();ipcMain.on('creator:check-names',e=>{e.returnValue=checkNames;});
  // AI 要你的时候叫你（notify-host.cjs）：窗口不在前面、或者你没在看那个项目时，有人等你回复、活做完、没做成、额度用完就弹系统通知。
  // 首页本来每 5 秒查一次最近项目；不在首页时这里每 10 秒补查一次。自查模式下绝不弹，只记本来会弹什么。
  notifier=require('./notify-host.cjs')({Notification,checking:smoke||hiddenCheck||!!check.userData,silent:muted,icon:fs.existsSync(APP_ICON)?APP_ICON:null,exposeAttempts,userData:app.getPath('userData'),refresh:refreshRecents,
    viewing:()=>win&&!win.isDestroyed()&&win.isVisible()&&win.isFocused()&&!win.isMinimized()&&view.page==='project'?view.folder:null,
    raise:()=>opened.raise(),navigate:target=>{if(target&&target.film)filmHost.go(target);else if(target)front().send('creator:goto',target);},film:{begin:(f,s)=>filmHost.begin(f,s),ended:(e,idle)=>filmHost.ended(e,idle)}});
  // 审片（film-review/install.cjs）：成片做好了怎么叫人、审片页存意见交意见、改完对着看。poke：对话里刚出来的成片，马上再问一次这个项目做完没有，不等首页那几秒一轮
  const filmHost=require('./film-review/install.cjs').install({ipcMain,isTrusted:e=>isTrusted(e),project:f=>inProject(f),bridge,win:()=>win,front,lite:()=>liteHost,notice:n=>notifier.filmed(n),run:(a,o)=>require('./cut/media.cjs').run(a,o),
    thumb:(f,rel)=>thumbs.get(f,rel,256),poke:async f=>{const s=await bridge.call('recentStates',{folders:[f]});if(!closing)notifier.observe(s.map(x=>({...x,name:(recents.find(p=>p.folder===x.folder)||{}).name})));}});
  setInterval(()=>{if(Date.now()-recentsAt>9500)notifier.tick();},10000);
  // 到点的定时事项、收尾跑完的后台命令（interface_bridge.py 的 poll）原来只跟着页面那一读走，页面卡住、崩了，定时也跟着停：
  // 主进程自己每 30 秒让每个开着的项目看一遍（busy 就是先 poll 再答）
  setInterval(()=>{if(!smoke)for(const t of bridge.pool.transports())if(t&&!t.dead&&t!==bridge.pool.general)t.call('busy').catch(()=>{});},TICK_MS);
  // 两页同时在的时候各记各的，只认前面那一页的；前后一换，照换上来的那一页说过的来
  const told={view:new Map(),show:new Map()};
  const pageId=sender=>{
    const id=sender.id;
    if(!told.view.has(id)&&!told.show.has(id))sender.once('destroyed',()=>{told.view.delete(id);told.show.delete(id);});
    return id;
  };
  const seeing=(page,folder)=>{view={page:String(page||''),folder:typeof folder==='string'?folder:null};};
  const paints=folder=>{pageFolder=typeof folder==='string'?folder:null;if(pageFolder)bridge.pool.show(pageFolder);};
  ipcMain.on('creator:viewing',(e,page,folder)=>{told.view.set(pageId(e.sender),[page,folder]);if(e.sender===front())seeing(page,folder);});
  // 页面画出来的是哪个项目（preload 的 showing）：放视频看图、「AI 之间的对话」窗口跟它走；它也算眼前这个，不被回收
  ipcMain.on('creator:showing',(e,folder)=>{told.show.set(pageId(e.sender),folder);if(e.sender===front()){paints(folder);const now=showing();if(now)require('./cut/media.cjs').keepProxies(now);}});   // 换了项目：上一个项目还在转的预览小片停掉
  ipcMain.handle('creator:notify',(_,action,value)=>action==='mode'?notifier.setMode(value):action==='test'?notifier.test():notifier.status());
  // 设置页（ui/settings.js）要主进程做的：动效、头像包、恢复默认、重开（settings.cjs）
  settingsMod.register({recording,front,ipcMain,app,dialog,win:()=>win,blockedInCheck,running:pack,readPackOff,notifier,resetProjectsDir,onTranscribe:pushTranscribe});
  pushTranscribe(settingsMod.transcribeMode(app.getPath('userData')));   // 只读选的那一档：transcribeInfo 会同步起 Python 查转写服务，在这里会把窗口卡住十几秒（settings.cjs）
  // 设置里的开关和档位（prefs.cjs）：时间线开关、AI 干活时说多少
  require('./prefs.cjs').register({ipcMain,app,BrowserWindow});
  const isTrusted=e=>(e.sender===win.webContents||!!second&&second.owns(e.sender))&&e.senderFrame===e.sender.mainFrame;
  browserHost=require('./browser/host.cjs').register({app,ipcMain,BrowserWindow,WebContentsView:require('electron').WebContentsView,session:require('electron').session,Notification,shell,checking:smoke||hiddenCheck||!!check.userData,keepHidden,isTrusted,leaving:()=>process.platform!=='darwin'||closing||quitting});   // 内置浏览器：单独的窗口、记住登录、成员经 plugins/browser 操作，见 browser/host.cjs
  require('./mcp-ipc.cjs').register({ipcMain,isTrusted,openExternal:url=>blockedInCheck('openExternal:mcp')?Promise.resolve():shell.openExternal(url)});   // 外部工具（MCP）设置、OAuth 浏览器登录和打开项目时查别家配置，见 mcp-ipc.cjs
  require('./into-others-ipc.cjs').register({ipcMain,isTrusted});   // 把小薇装进别家 AI（第一次打开那一步、设置页），见 into-others-ipc.cjs
  require('./open-link.cjs').register({ipcMain,isTrusted,openExternal:url=>blockedInCheck('openExternal:link')?Promise.resolve():shell.openExternal(url)});   // 对话里成员写的链接：只开 http、https，交给系统浏览器（open-link.cjs）
  const faceWin=()=>win&&{isDestroyed:()=>win.isDestroyed(),webContents:win.isDestroyed()?null:front()};   // 只用来往页面发话的：发给前面那一页
  require('./put-back-ipc.cjs').register({ipcMain,isTrusted,win:faceWin});   // 成员干活时被改回的设置：对话顶部说一句、一键恢复，见 put-back-ipc.cjs
  require('./preset-ipc.cjs').register({ipcMain});   // 说话框旁「预设」的清单，见 preset-ipc.cjs
  require('./memory-watch.cjs').register({dir:require('./prefs.cjs').coreDir(),win:faceWin});   // 记忆文件一变就让页面读确认卡、左栏数字（不轮询），见 memory-watch.cjs
  require('./skills-ipc.cjs').register({ipcMain,isTrusted,userDir:()=>require('./prefs.cjs').coreDir(),showing});   // 内置技能设置，见 skills-ipc.cjs
  require('./routes-ipc.cjs').register({
    ipcMain, userDir:require('./prefs.cjs').coreDir(), python:process.env.CREATOR_PYTHON||'python',
    isTrusted, openExternal:url=>blockedInCheck('openExternal:routes')?Promise.resolve():shell.openExternal(url),
  });
  require('./acp-ipc.cjs').register({ipcMain,userDir:require('./prefs.cjs').coreDir(),python:process.env.CREATOR_PYTHON||'python',isTrusted,openExternal:url=>blockedInCheck('openExternal:acp')?Promise.resolve():shell.openExternal(url)});   // 会说 ACP 的 AI 程序：看启动命令、确认、填 Key、试一下，见 acp-ipc.cjs
  // 第一次打开时的引导（onboard-ipc.cjs）：认程序、代下载安装、存 Key、配团队。
  // 自查、截图、启动器检查、无头这些启动不自动弹引导、不下载（CREATOR_ONBOARD_SHOW=1 时照常弹，只给隐身桌面里走真窗口用）；装好一个程序让核心重查一次能选的模型
  const onboard=require('./onboard-ipc.cjs').register({ipcMain,isTrusted,userData:app.getPath('userData'),python:process.env.CREATOR_PYTHON||'python',
    checking:process.env.CREATOR_ONBOARD_SHOW!=='1'&&(['CREATOR_SMOKE','CREATOR_HIDDEN','CREATOR_SHOT','CREATOR_QUIT_AFTER_MS','CREATOR_CHECK_DIR','CREATOR_REAL_CHECK','CREATOR_USER_DATA'].some(k=>process.env[k])||process.env.CREATOR_FAKE_ONLY==='1'),
    openExternal:url=>blockedInCheck('openExternal:onboard')?Promise.resolve():shell.openExternal(url),
    onInstalled:()=>bridge&&bridge.call('bases',{fresh:true}).catch(()=>{})});
  // 内置动画（anim-ipc.cjs）：问能不能做动画、下载并核对动画工具（HyperFrames、Sculta、备用浏览器），进度推回窗口；自查时不下载
  const anim=require('./anim-ipc.cjs').register({ipcMain,isTrusted,python:process.env.CREATOR_PYTHON||'python',
    checking:process.env.CREATOR_ANIM_DOWNLOAD!=='1'&&(['CREATOR_SMOKE','CREATOR_HIDDEN','CREATOR_SHOT','CREATOR_QUIT_AFTER_MS','CREATOR_CHECK_DIR','CREATOR_REAL_CHECK','CREATOR_USER_DATA'].some(k=>process.env[k])||process.env.CREATOR_FAKE_ONLY==='1')});
  // 装东西的进度两页都要知道（剪辑页的导出框、新界面的接入页）
  const toPages={isDestroyed:()=>win.isDestroyed(),send:(...a)=>{for(const p of [win.webContents,second&&second.page])if(p&&!p.isDestroyed())p.send(...a);}};
  // 处理视频要的 ffmpeg、ffprobe 电脑上没有：开窗口几秒后在后台装进软件自己的目录（自查时不装），进度照样发给窗口
  {const t=setTimeout(()=>{if(!closing&&!win.isDestroyed())onboard.ensureTools(toPages);},4000);if(t.unref)t.unref();}
  // 导出用的显卡编码：用户自己的 ffmpeg 不带显卡编码、软件自带的那份又没装时，点「再试一次」在后台装自带的那份（电脑上已经有 ffmpeg，
  // 上面那次不会装），装完叫导出再试一遍。设置里那一行（creator:encoders）和剪辑页导出框（export-retry）都走这里
  const cutExport=require('./cut/export.cjs');
  cutExport.setInstaller(done=>{if(closing||win.isDestroyed())return false;
    const own=n=>fs.existsSync(path.join(require('./onboard-ipc.cjs').programsDir(),'ffmpeg',n));
    // 要的是不看电脑上别的 ffmpeg、直接装到 programs/ffmpeg：引导里的 installOwnFfmpeg 正是这个（回 queued、already、busy、checking），
    // 它还没合进来时用 ensureTools，找法只认代装的那份
    if(typeof onboard.installOwnFfmpeg==='function'){const r=onboard.installOwnFfmpeg(toPages)||{};if(!r.queued&&!r.busy)return false;}
    else if(!onboard.ensureTools(toPages,own))return false;
    const poll=setInterval(()=>{if(!onboard.jobs.has('ffmpeg')){clearInterval(poll);done();}},2000);if(poll.unref)poll.unref();return true;});
  // status：上次检测的结果（没检测过是 null，不起 ffmpeg）；check：检测一遍；retry：清掉试过的再检测（要装自带的 ffmpeg 时先装）
  ipcMain.handle('creator:encoders',async(e,op)=>{
    if(!isTrusted(e))return null;
    if(op==='status')return cutExport.diagnosis()?cutExport.probeReply(cutExport.diagnosisProbe()):null;
    if(op==='check'||op==='retry')return cutExport.handle(op==='retry'?'export-retry':'export-probe',{},{});
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');});
  const remote=require('./remote-ipc.cjs');remote.register({ipcMain,app,rootDir:path.join(__dirname,'..'),getPython:()=>process.env.CREATOR_PYTHON||'python',isTrusted,isClosing:()=>closing||quitting,checking:(smoke||hiddenCheck||!!check.userData)&&process.env.CREATOR_REMOTE_AUTO_SHOW!=='1'});   // 手机远控守护进程（设置里的「手机远控」），退出时 shutDown 里一起收掉（一开始退出就不再接受新的启动），见 remote-ipc.cjs
  win.webContents.setWindowOpenHandler(()=>({action:'deny'}));win.webContents.on('will-navigate',e=>e.preventDefault());
  // 打开软件先开上次那个项目。文件夹已经不在了（改名、挪走、删掉）就不开，首页卡片和左栏写着「找不到文件夹」，点它再问要不要从列表里去掉，
  // 不在每次启动时挂一条「项目里的文件都还在，再试一次」。别的原因没开成：照实说是上次那个项目没开成；程序原文接在记号后面，页面不显示
  // 开项目和读首页三张卡要的状态同时做（两个桥接各读各的），不再先开项目、再一个个读完最多 12 个最近项目才画首页。
  // 左栏其余项目的状态由页面画好首页后马上补读（creator:recents），读到以前左栏照上次记下的样子。
  function startBoot(){let project=null,restoreError=null;const last=recents.find(p=>p&&!p.outside);   // 别的 AI 建的、窗口还没开过的不自动开（agent-link.cjs）
    const restore=async()=>{
      if(!last)return;
      const mine=opening;
      try{await fs.promises.access(last.folder);}catch{return;}
      // 查慢盘的工夫，用户可能已经自己开了另一个项目，或从最近项目里移除了它。
      if(mine!==opening||closing||quitting||!recents.some(p=>p.folder===last.folder))return;
      const job=open(last.folder,true),started=opening;
      try{const value=await job;if(started===opening&&!closing&&!quitting)project=value;}
      catch(e){
        if(started!==opening||closing||quitting)return;
        const m=String(e&&e.message||e),raw=m.indexOf('\x1e'),name=last.name||path.basename(last.folder);
        restoreError='上次打开的「'+name+'」这次没打开'+(raw<0?'：'+m:'。点首页上它的卡片再开一次；还不行就退出软件再打开。'+m.slice(raw));
      }
    };
    const restoring=restore();
    const reading=refreshRecents(3);reading.catch(()=>{});   // 先挂上接住：开项目还没完时它就出错，也不算没人接的出错，下面照样等完开项目再报
    return restoring.then(()=>reading).then(()=>({project,restoreError}));}   // 两样都做完再取：开项目记下的那份也在里面
  // 页面第一次要时用软件一起来就开始做的那一份（early），以后（页面重新加载）照原样现做
  ipcMain.handle('creator:bootstrap',async()=>{const job=early||startBoot();early=null;const r=await job;return {recents:withDown(),project:r.project,restoreError:r.restoreError,more:recents.length>3};});
  // 首页先画出来、能点：只要记在本机的最近项目（不等开项目、不读状态），上次的项目在后面接着开（creator:bootstrap），开好了页面再换进来
  ipcMain.handle('creator:boot-recents',()=>({recents:withDown(),more:recents.length>3}));
  ipcMain.handle('creator:recents',()=>refreshRecents());   // 不把 IPC 的事件对象当成 first 传进去：页面要的都是全部
  // 计划视图样张的首页那一版（默认关，页面打开样张时才调）：只给最近列表里的项目
  ipcMain.handle('creator:plan-peek',(_,folders)=>bridge.call('planPeek',{folders:(Array.isArray(folders)?folders:[]).filter(f=>recents.some(p=>p.folder===f)).slice(0,3)}));
  // 额度页：只读查各家额度（shell/usage_host.py 起 plugins.usage status --live，不起模型、不续登录；用户没点头时不读 DeepSeek Harness 的 Key）。不经桥接：桥接一次只办一件事，查额度要等几秒网络。
  // 单独起一个不显示窗口的 Python，最多等 60 秒；同一时刻只查一次（页面也只排一个）。
  // 自查、截图、测试（CREATOR_SMOKE、CREATOR_HIDDEN、启动器自查的单独用户目录）一律不联网：给了 CREATOR_USAGE_FIXTURE 就读那份，没给就当一家都没读到；
  // 只有同时设 CREATOR_USAGE_LIVE=1 才真查。返回里的 spawned 说这次有没有真起插件，窗口验证用它查「自查时没联网」。
  let usageRunning=null;
  ipcMain.handle('creator:usage',(_,mode)=>{
    if((smoke||hiddenCheck||check.userData)&&process.env.CREATOR_USAGE_LIVE!=='1'){
      const f=process.env.CREATOR_USAGE_FIXTURE;const value=f?JSON.parse(fs.readFileSync(f,'utf8')):{kind:'status',accounts:[]};return {...value,spawned:false};}
    if(usageRunning)return usageRunning;
    const {usageEnv}=require('./onboard-ipc.cjs');
    const ask=allow=>new Promise((ok,bad)=>{
      require('node:child_process').execFile(process.env.CREATOR_PYTHON||'python',['-B','-m','shell.usage_host','status','--live',...(mode==='offline'?['--offline']:[])],
        {cwd:path.join(__dirname,'..'),windowsHide:true,timeout:60000,maxBuffer:4e6,encoding:'utf8',env:usageEnv(allow)},
        (error,out)=>{let value=null;try{value=JSON.parse(out);}catch{}if(value&&value.kind==='need-key'&&!allow)ok(ask(true));else if(value&&value.kind==='status'&&Array.isArray(value.accounts))ok({...value,spawned:true});else bad(Error('这次没查到额度。'));});});
    usageRunning=ask(false).finally(()=>{usageRunning=null;});
    return usageRunning;});
  // 额度页算「项目里用到的」几家：最近项目里每位成员用的程序和模型（只读，核心的 state）。
  // 用户用过的都算（原来只看最近 3 个，用过听写帮手的项目被新建的空项目挤出前 3，额度页就不列 Antigravity）：
  // 前 3 个照旧现读；其余的不另外读，用左栏轮着读时存下的那份（refreshRecents 并进 recents 的 state 和 helpers），还没读到过的不算
  ipcMain.handle('creator:usage-seats',async(_,folders)=>{
    const asked=(Array.isArray(folders)?folders:[]).filter(f=>recents.some(p=>p.folder===f)),keep=asked.slice(0,3);if(!keep.length)return [];
    const states=await bridge.call('recentStates',{folders:keep});
    const older=asked.slice(3).map(f=>recents.find(p=>p.folder===f)).filter(p=>p&&(p.state||p.helpers));
    // 来过又走了的临时帮手也算（桥接的 helpers，项目记录里的 seat.spawn）：听写帮手花的是它那一家的额度，走了以后额度页照样要列
    // 帮手那几条标上 helper：额度页拿这个项目现在的成员换掉记下的成员时，它们留着（usage.js 的 seatsNow）
    return [...states,...older].map(r=>({folder:r.folder,seats:[...((r.state&&r.state.seats)||[]).map(x=>({base:x.base,model:x.model})),...(Array.isArray(r.helpers)?r.helpers:[]).map(x=>({base:x.base,model:x.model,helper:true}))]}));});
  // 模型样张（默认关）：模型清单现在只有清点文件，样张用 CREATOR_MODEL_LIST 指过来，没指就说读不到；核心和插件还没有列模型的接口。
  // 新项目默认用哪一组，读核心的 默认项目.json（只读）；额度页也拿它算项目里用到的几家。
  ipcMain.handle('creator:models',()=>{const f=process.env.CREATOR_MODEL_LIST;if(!f)throw Error('模型清单读不到。');return JSON.parse(fs.readFileSync(f,'utf8'));});
  // 新项目默认一组：核心有 defaults 就照它（核心建项目用的就是它），核心没有这条命令才读自带的那份（核心那时也只用这份）；读的时候出错照实说，不悄悄换成自带那组（default-team.cjs）
  const defaultTeam=require('./default-team.cjs');
  ipcMain.handle('creator:default-project',()=>defaultTeam.read(m=>bridge.call(m),path.join(__dirname,'..','默认项目.json')));
  ipcMain.handle('creator:caps',()=>bridge.call('caps'));
  // 改新项目默认的一组：('set', 一组) 交给核心 defaults set；('reset') 恢复成软件自带的
  ipcMain.handle('creator:defaults',(_,op,data)=>op==='reset'?bridge.call('defaultsReset'):op==='set'?bridge.call('defaultsSet',{data:data&&typeof data==='object'?data:null}):Promise.reject(Error('软件出了问题，这一步没做成：\x1e不认识的操作。')));
  const projectSteps={
    select:(folder,name)=>bridge.call('select',{folder,rawEvents:false,name}),
    setup:(name,folder)=>bridge.call('setup',{name,folder}),open
  };
  const picker=require('./projects.cjs').folderPicker({...projectSteps,
    opening:folder=>{if(!win.isDestroyed())front().send('creator:opening',folder);},
    link:(folder,from)=>sourcesHost.link(folder,from)});
  ipcMain.handle('creator:select',async e=>{
    if(!isTrusted(e))return null;
    if(blockedInCheck('showOpenDialog'))return null;picker.clear();const picked=await dialog.showOpenDialog(win,{title:'选择已有项目或放素材的文件夹',message:'选择已有项目或放素材的文件夹',properties:['openDirectory']});   // 守卫和对话框写在同一行（窗口测试按行查）
    if(picked.canceled||!picked.filePaths.length||!isTrusted(e))return null;
    const folderChoice=picker.prepare(picked.filePaths[0]);
    if(folderChoice)return {folderChoice};
    // 已是项目，直接打开：先告诉页面要打开哪个，页面这期间不让话发给眼前的旧项目
    if(!win.isDestroyed())e.sender.send('creator:opening',picked.filePaths[0]);return open(picked.filePaths[0]);});
  ipcMain.handle('creator:confirm-folder',(e,id,mode)=>isTrusted(e)?picker.confirm(id,mode):null);
  ipcMain.handle('creator:open-recent',(_,folder,known)=>{if(!recents.some(p=>p.folder===folder))throw Error('这个项目不在最近的项目里了，点首页的「打开文件夹」再选一次。');
    if(!fs.existsSync(folder))throw Error(GONE_FOLDER);return open(folder,false,known&&typeof known.history==='string'&&Number.isInteger(known.count)?{history:known.history,count:known.count}:null);});
  // 鼠标停到一个还没开着的项目上：多半要点它，先备一个桥接。只认最近清单里的
  ipcMain.on('creator:near-project',(e,folder)=>{if(!isTrusted(e)||closing||smoke||!recents.some(p=>p.folder===folder))return;const has=pool.entry(folder);if(has&&!has.transport.dead)return;Promise.resolve(pool.prepare()).catch(()=>{});});
  // 从最近的项目里去掉一个（文件夹不在了的项目原来去不掉，只能等别的项目把它挤掉）。只改列表，不碰文件夹
  ipcMain.handle('creator:forget-recent',(_,folder)=>{recents=recents.filter(p=>p.folder!==folder);saveRecents();return recents;});
  // 跟项目有关的请求（几个项目可能同时开着）：页面把它当时显示的项目带在参数最后（preload 的 P），这里只交给那个项目，不看主进程现在开着哪个。
  // 切项目的间隙（主进程已经开了 B、页面还显示着 A）里在 A 上按的，交给 A；那个项目已经不在开着的项目里了就不做（不退给眼前这个）。
  const inProject=tag=>{if(typeof tag!=='string')throw Error('先选项目文件夹。');const e=bridge.pool.entry(tag);if(!e)throw Error(GONE);return e.folder;};
  const onProject=(channel,fn)=>ipcMain.handle(channel,(e,...a)=>fn(inProject(a.pop()),...a,e));
  const cutHost=require('./cut/host.cjs').register({onProject:fn=>onProject('creator:cut',fn),protocol,showing,checking:smoke||hiddenCheck,preset:(folder,edit)=>bridge.call('cutPreset',{folder,edit}),
    writeTimeline:(folder,timeline)=>bridge.call('cutWrite',{folder,timeline}),
    cutStatus:folder=>bridge.call('cutStatus',{folder}),
    review:(folder,review)=>bridge.call('cutReview',{folder,review}),
    earlier:(folder,files)=>bridge.call('cutEarlier',{folder,files}),
    handoff:async(folder,file,hash,only)=>bridge.call('cutHandoff',{folder,file,hash,only,...await require('./cut/mended-out.cjs').forWindow(folder,file,hash)}),   // 后期页处理好的画面先换上，换不上的在这里停下
    // 剪辑页预览全屏：把窗口设成全屏或退出，回窗口现在是不是全屏。自查模式里 win.setFullScreen 被换成只记一笔（keepHidden），窗口不会露出来
    fullScreen:on=>{if(!win||win.isDestroyed())return false;win.setFullScreen(!!on);return process.platform==='darwin'?!!on:win.isFullScreen();}});   // 苹果上全屏有动画，这一刻问还是旧的样子
  const filesHost=require('./files/ipc.cjs').register({userData:app.getPath('userData'),
    onProject:(fn,release)=>ipcMain.handle('creator:files',(e,op,o,tag)=>{
      if(!isTrusted(e))throw Error('这个页面不能操作项目文件。');
      // 切项目后只准交还本页刚才发起的预览。项目和任务由主进程记，不用页面传来的路径。
      if(op==='stop'&&typeof o?.request==='string')return release(e.sender,o.request);
      return fn(inProject(tag),op,o,e);
    })});   // 资源管理器（files/ipc.cjs）：怎么放、转码进度、改名、列一层
  // 出联系表、出预演小片用软件自己的 Python；打开小片、打开文件夹在自查和截图时不真弹窗口
  const previsHost=require('./previs/host.cjs').register({onProject:fn=>onProject('creator:previs',fn),python:process.env.CREATOR_PYTHON||'python',
    openPath:p=>blockedInCheck('openPath:previs')?'':shell.openPath(p),reveal:p=>{if(!blockedInCheck('reveal:previs'))shell.showItemInFolder(p);}});   // 白模预演页（previs/host.cjs）：只读写项目 白模/ 这一层的场景文件
  // studio（密钥卡片、排队、看板、哨兵、用量、存档，它自己的 studio-host.cjs、studio.js、studio.css、plugins/studio）：文件不在时什么都不装；
  // 页面那一半由 studio-loader.js 问 creator:studio-present，studio.js 在才加载，不报找不到文件
  // 按算出来的路径 require：发布包检查只把写死相对路径 require 的文件当成必须在包里，这个可有可无
  const studioFile=path.join(__dirname,'studio-host.cjs'),studioHost=fs.existsSync(studioFile)?require(studioFile).install({ipcMain,isTrusted,app,win,bridge,showing,recents:()=>withDown(),
    closing:()=>closing||quitting,checking:smoke||hiddenCheck||!!check.userData,notifier,projectsDir,remember}):null;   // notifier.say 复用系统通知；projectsDir、remember 给后台建的项目进最近项目
  ipcMain.handle('creator:studio-present',e=>isTrusted(e)&&!!studioHost&&fs.existsSync(path.join(__dirname,'studio.js')));
  const sourcesHost=require('./sources-ipc.cjs').register({ipcMain,isTrusted,onProject:fn=>onProject('creator:sources',fn),dialog,shell,win:()=>win,python:process.env.CREATOR_PYTHON||'python',userDir:()=>require('./prefs.cjs').coreDir(),blockedInCheck});   // 片源文件夹接进项目、用户偏好文件夹，见 sources-ipc.cjs
  const ui4aHost=ui4a.register({
    onProject:fn=>onProject('creator:ui4a',fn), protocol, showing, userData:app.getPath('userData'),
    sendEvent:value=>{if(win&&!win.isDestroyed())front().send('creator:ui4a-event',value);},
    notice:message=>{if(win&&!win.isDestroyed())front().send('creator:event',{type:'notice',message});},
  });
  ui4aHost.guard(win.webContents);
  const updateUi4aWatch=e=>{if(isTrusted(e))ui4aHost.watch(view.page==='project'?showing():null);};
  ipcMain.on('creator:viewing',updateUi4aWatch);
  ipcMain.on('creator:showing',updateUi4aWatch);
  // legacy:false：页面只认 events，不要旧格式的整段文字（timeline）和这一次新来的又一份（timelineDelta），长项目头一份快照少传两遍历史
  onProject('creator:snapshot',async(f,force,known)=>{const value=await bridge.call('snapshot',{force:force===true,known:known||null,legacy:false,folder:f});const record=recents.find(p=>p.folder===value.folder);
    // 最近项目只在它的字段真变了才写盘，不每秒写一次。
    if(record){const next=recentFields(value);if(JSON.stringify(next)!==JSON.stringify(recentFields(record))){Object.assign(record,next);try{saveRecents();}catch(e){console.error('保存最近项目失败：',e);}}}
    value.queued=bridge.pool.gate.of(value.folder);return value;});   // 这个项目有话排着等开工：排第几个、排的是哪几句（parallel.cjs 的 of）
  onProject('creator:ack-sends',(f,folder,ids)=>{if(folder===f)bridge.pool.acknowledge(f,ids);});
  onProject('creator:unqueue',f=>filmHost.back(f,bridge.pool.gate.drop(f)));   // 「不等了」：排着的话拿回来，页面放回说话框；审片交出去的那几条放回审片的单子上（film-review/host.cjs）
  // 发话、回答、放行：页面给了发话时显示的项目就交给它（首页发话给的是选好的那个），没给就用页面现在显示的
  const said=(folder,tag)=>inProject(typeof folder==='string'?folder:tag);
  ipcMain.handle('creator:ask',(_,text,to,folder,shown,tag)=>bridge.call('ask',{text,to:to||'viola',folder:said(folder,tag),...(typeof shown==='string'&&shown?{shown}:{})}));
  ipcMain.handle('creator:tell',(_,text,to,tag)=>bridge.call('tell',{text,to:to||'viola',folder:said(null,tag)}));
  onProject('creator:cancel',(f,seat)=>bridge.call('cancel',{seat:seat||'',folder:f}));
  // 首页那一行的「停下」（别的 AI 软件叫的活）：停按下去那一刻写着的那几件（agent-link.cjs stop），项目开没开着都一样
  ipcMain.handle('creator:outside-stop',(_,folder,jobs)=>{const p=recents.find(r=>r.folder===folder);if(!p)throw Error('左栏里没有这个项目了。');
    const ids=(Array.isArray(jobs)?jobs:[]).filter(n=>Number.isSafeInteger(n)&&n>0);if(!ids.length)throw Error('没说停哪一件。');return AgentLink.stop(p.folder,ids);});
  onProject('creator:resume',f=>bridge.call('resume',{folder:f}));
  ipcMain.handle('creator:waive',(_,name,reason,folder,scope,tag)=>bridge.call('waive',{scope,name:typeof name==='string'?name:'',reason:typeof reason==='string'?reason:'',folder:said(folder,tag)}));
  onProject('creator:timeline',(f,after)=>bridge.call('timeline',{after,folder:f}));
  onProject('creator:state',f=>bridge.call('state',{folder:f}));
  ipcMain.handle('creator:answer',(_,question,text,folder,to,tag,pick)=>bridge.call('answer',{question,text,folder:said(folder,tag),to:typeof to==='string'?to:null,...(pick?{listenPick:pick}:{})}));
  onProject('creator:folder',async f=>{if(blockedInCheck('openPath:folder'))return;const error=await shell.openPath(f);if(error)throw Error(error);});
  onProject('creator:list',(f,rel,offset,limit)=>bridge.call('list',{path:typeof rel==='string'?rel:'',offset:Number.isInteger(offset)&&offset>0?offset:0,...(Number.isInteger(limit)&&limit>0?{limit}:{}),folder:f}));   // limit：文件栏重列时一次要几页（桥接最多给 5000 项）
  onProject('creator:thumb',(f,rel,size)=>thumbs.get(f,rel,size));   // size：资源管理器的大窗口要大一点的小图
  onProject('creator:unwatch',(f,rel)=>bridge.call('unwatch',{path:typeof rel==='string'?rel:'',folder:f}));
  onProject('creator:find',(f,query)=>bridge.call('find',{query:String(query||'').slice(0,200),limit:40,folder:f}));
  // 成员正在说的话（边说边出）：只读当前项目的 .creator/live/，带页面当时的项目文件夹，换了项目就给空的
  ipcMain.handle('creator:live',(_,folder)=>{const e=typeof folder==='string'&&bridge.pool.entry(folder);return e?live.read(e.folder):{entries:{},unreadable:[]};});
  onProject('creator:refs',(f,texts)=>bridge.call('refs',{texts:Array.isArray(texts)?texts.slice(0,300):[],folder:f}));
  // 把文件拖进对话（bring.cjs）：先分项目里外。项目外的文件只有页面问过、用户点了「复制进来」才复制，而且只复制上一次拖进来的那几个。
  let dropped=null,bringing=null,bringJob=null;
  // 贴图：带上页面当时的项目文件夹，和现在的不一样就不存（不会存进别的项目里去）
  ipcMain.handle('creator:paste',(_,folder,bytes)=>{const e=typeof folder==='string'&&bridge.pool.entry(folder);if(!e)throw Error('项目已经换了，回到那个项目再贴。');return paste.save(e.folder,bytes instanceof Uint8Array?bytes:bytes instanceof ArrayBuffer?new Uint8Array(bytes):null);});
  onProject('creator:dropped',(f,paths)=>{const items=bring.classify(f,paths);
    dropped={folder:f,files:items.filter(i=>!i.inside&&!i.missing&&!i.dir).map(i=>i.path)};
    const root=path.parse(f).root,drive=/^[A-Za-z]:\\$/.test(root)?root[0].toUpperCase()+' 盘':'这个盘';
    return {items,folder:bring.folderOf(f),free:bring.free(f),drive,skipped:Math.max(0,(Array.isArray(paths)?paths.length:0)-bring.MAX_ITEMS),limit:bring.MAX_ITEMS};});
  // 「添加素材」选文件：从上次加素材的那个文件夹开始（每次都落在「下载」）；软件现在能放的格式都列上（资源管理器会先转）
  const MEDIA_EXT=['mp4','mov','mkv','webm','avi','m4v','wmv','flv','ts','mts','m2ts','mpg','mpeg','3gp','mxf','mp3','wav','m4a','aac','flac','ogg','opus','wma','aif','aiff','amr','png','jpg','jpeg','webp','gif','bmp','tif','tiff','heic','srt','ass','vtt','lrc','md','txt','docx','doc','pdf','xlsx','xls','csv','pptx'];
  // 头一回（没有上次）从用户的「视频」文件夹开始（要加的素材多半在那里）。不用项目文件夹：要加的素材本来就在项目外面
  const isDir=d=>{try{return typeof d==='string'&&path.isAbsolute(d)&&fs.statSync(d).isDirectory();}catch{return false;}};
  // 素材常常不在「视频」里：没有上次时，桌面、下载、视频、文档、音乐、图片里挑最外层最近放进素材的那个（files/start-dir.cjs），都没有才用「视频」
  const mediaStart=()=>{const d=shellSettings().mediaDir;if(isDir(d))return d;if(process.platform==='darwin')return undefined;const at=k=>{try{const v=app.getPath(k);return isDir(v)?v:null;}catch{return null;}};
    return require('./files/start-dir.cjs').pick(['desktop','downloads','videos','documents','music','pictures'].map(at),MEDIA_EXT,at('videos')||undefined);};
  onProject('creator:pick-media',async f=>{if(blockedInCheck('showOpenDialog:media'))return [];const picked=await dialog.showOpenDialog(win,{title:'选择要添加的素材',defaultPath:mediaStart(),properties:['openFile','multiSelections'],filters:[{name:'录音、视频、图片、文稿、字幕',extensions:MEDIA_EXT},{name:'所有文件',extensions:['*']}],message:'选择要添加的素材'});
    if(!picked.canceled&&picked.filePaths.length)try{updateShellSettings(s=>{s.mediaDir=path.dirname(picked.filePaths[0]);});}catch{}
    return picked.canceled?[]:picked.filePaths;});
  onProject('creator:bring',async(f,e)=>{const job=dropped;dropped=null;
    if(bringing)throw Error('上一批还在复制。');if(!job||!job.files.length)throw Error('没有要复制的文件，重新拖一次。');if(job.folder!==f)throw Error('项目换了，重新拖一次。');
    bringing=new AbortController();bringing.folder=job.folder;   // 往哪个项目里复制（托盘里点退出时问用户用）
    try{const total=job.files.reduce((n,f)=>n+fs.statSync(f).size,0),free=bring.free(job.folder);if(free!=null&&total>=free)throw Error('盘上空间不够了，没有复制。');
      const copied=await (bringJob=bring.copyInto(job.folder,job.files,{signal:bringing.signal,onProgress:p=>{if(!e.sender.isDestroyed())e.sender.send('creator:bring-progress',p);}}));return {copied,stopped:false};}
    catch(err){if(err.name==='AbortError')return {copied:err.done||[],stopped:true};
      throw bring.told(err);}   // 找不到、盘满照实说；别的不把 Node 的英文原文和本机路径交给页面（bring.cjs 的 told）
    finally{bringing=bringJob=null;}});
  ipcMain.handle('creator:bring-stop',()=>{if(bringing)bringing.abort();});
  onProject('creator:open-file',async(f,rel)=>{
    // 只开项目里的文件：路径先交给桥接核对（不许出项目、不许进隐藏目录），再用系统默认程序打开。
    const hit=await bridge.call('exists',{path:String(rel||''),folder:f});
    if(!hit.exists)throw Error('这个文件不在了。');
    const abs=preview.defaultPath(f,rel);
    if(blockedInCheck('openPath:file'))return;const error=await shell.openPath(abs);if(error)throw Error(error);});
  // 点一个旁边有来历记录的文件（比如 gen 插件出的图）：读它的来历；记录里的参考文件在项目外的，只在资源管理器里指给你看，不打开、不运行
  // 新建项目（在「文档/小薇项目」下建一个空文件夹，马上按默认一组建好）、能选的模型、加一位/去掉一位/换模型（只交给核心）
  // 新项目放在哪：默认「文档/小薇项目」，设置里可以换（记在用户目录的 shell-settings.json）。项目名字现在就是文件夹名：
  // 核心还没有单独的项目名；有了以后 setup 把名字交给核心，文件夹名照旧用这个名字。
  // 新建项目时「这次换个位置」：pick-once 只开选文件夹的框、不改默认位置；选出来的记在 pickedRoots，建项目时只认这里面的
  const pickedRoots=new Set();
  ipcMain.handle('creator:projects-dir',async(_,op)=>{
    if(op==='pick-once'){if(blockedInCheck('showOpenDialog:projects-dir'))return null;const picked=await dialog.showOpenDialog(win,{properties:['openDirectory','createDirectory'],defaultPath:projectsDir()});if(picked.canceled)return null;
      const root=picked.filePaths[0];pickedRoots.add(root);return {root,shown:shownRoot(root,projectsHome()),custom:true,once:true,suggest:suggestName(root)};}
    if(op==='pick'){if(blockedInCheck('showOpenDialog:projects-dir'))return null;const picked=await dialog.showOpenDialog(win,{properties:['openDirectory','createDirectory'],defaultPath:projectsDir()});if(picked.canceled)return null;updateShellSettings(s=>{s.projectsDir=picked.filePaths[0];});}
    else if(op==='reset')resetProjectsDir();
    else if(op!=='get')throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
    const root=projectsDir();return {root,shown:shownRoot(root,projectsHome()),custom:root!==defaultProjectsDir(),suggest:suggestName(root)};});
  // 建的几步在 projects.cjs 的 createProject（哪一步没成都照实说，tests/projects.test.cjs）；madeFolders 记着这个窗口建了还没建完的文件夹
  // 命名（setup）带上刚选中的那个文件夹，桥接已经换到别的项目就不做
  ipcMain.handle('creator:new-project',(_,name,once,keep)=>{const root=typeof once==='string'&&pickedRoots.has(once)?once:projectsDir();
    if(root===once&&keep===true)updateShellSettings(s=>{s.projectsDir=root;});   // 勾了「以后新建的也放这里」
    return createProject({name,root,made:madeFolders,...projectSteps});});
  // 反馈：prepare 在按下按钮、框还没画时拍窗口，审片单上的截图盖掉（film-review/shot.cjs）；send 存进用户目录的「反馈」，再按用户自己的设置交给外部命令；
  // resend 补发没发到的；open 打开放反馈的文件夹。发到哪只读用户目录里的 反馈设置.json，不读项目文件夹里的任何东西。
  const feedback=require('./feedback.cjs');let fbShot=null;
  const fbVersion=()=>{let pkg={};try{pkg=JSON.parse(fs.readFileSync(path.join(__dirname,'package.json'),'utf8'));}catch(e){}
    let mark=null;try{mark=require('node:crypto').createHash('sha256').update(fs.readFileSync(path.join(__dirname,'..','指纹.txt'))).digest('hex').slice(0,16);}catch(e){}
    // 发布包没有 指纹.txt，就用 版本.txt 里的提交号（前 12 位），修的人才分得清是哪个包
    if(!mark)try{mark=(fs.readFileSync(path.join(__dirname,'..','版本.txt'),'utf8').match(/提交 ([0-9a-f]{12})/)||[])[1]||null;}catch(e){}
    // 必带的版本只留版本号、指纹和平台：不带安装路径，装在个人目录下时路径里有 Windows 账户名
    // 导出时显卡编码试过哪几种、各自为什么没成（cut/export.cjs 记的日志，不带本机路径），修「显卡加速不能用」要看
    let enc=null;try{enc=require('./cut/export.cjs').diagnosis()||require('./cut/export.cjs').readLog();}catch(e){enc=null;}
    return {name:pkg.name||'',version:pkg.version||'',fingerprint:mark,electron:process.versions.electron,os:process.platform+' '+require('node:os').release(),...(enc?{显卡编码检测:enc}:{})};};
  const fbSettings=()=>feedback.view(fbRead(app.getPath('userData')));
  // 没写 反馈设置.json 就交给随包的 tools/send_feedback.py；测试模式（那几个环境变量，加上启动器自查的单独用户目录）下收件地址不是本机就不起它（blocked）
  const fbProbe=()=>feedback.asrProbeLog(require('./onboard-ipc.cjs').programsDir());
  const fbFinder=()=>feedback.finderLog(require('./onboard-ipc.cjs').coreUserDir());   // 认程序时找到什么、在哪找过，也跟着「最近的报错」带   // 本地转写的试转记录，勾了「最近的报错」才带；页面给的同名字段一概不认
  const fbRead=ud=>feedback.readSettings(ud,fs,{checking:feedback.checking(process.env)||smoke||hiddenCheck||!!check.userData});
  const fbRetry=feedback.createAutoRetry({userData:()=>app.getPath('userData'),readSettings:()=>fbRead(app.getPath('userData')),
    onResult:info=>{if(win&&!win.isDestroyed())front().send('creator:feedback-auto',info);}});
  fbRetry.startup();
  ipcMain.handle('creator:feedback',async(_,op,o)=>{
    const ud=app.getPath('userData');
    if(op==='prepare'){let png=null,small=null;
      try{const img=await require('./film-review/shot.cjs')(front(),nativeImage);png=img.toPNG();const w=Math.min(360,img.getSize().width);const t=img.resize({width:w});const sz=t.getSize();
        const bgra=t.toBitmap();for(let i=0;i<bgra.length;i+=4){const b=bgra[i];bgra[i]=bgra[i+2];bgra[i+2]=b;}small={width:sz.width,height:sz.height,rgba:bgra};}catch(e){png=null;small=null;}
      const settings=fbRead(ud);
      fbShot={png,at:Date.now(),id:require('node:crypto').randomUUID(),mode:settings.mode,unreadable:settings.temporary===true,target:feedback.destination(settings),
        version:Object.assign(fbVersion(),{at:new Date().toISOString()}),asrProbe:fbProbe(),finder:fbFinder()};
      return {draft:fbShot.id,settings:feedback.view(settings),version:fbShot.version,thumb:small,pending:feedback.pending(ud).length,unsure:feedback.unsure(ud,undefined,settings),root:feedback.root(ud)};}
    if(op==='send'){o=o&&typeof o==='object'?o:{};const inc=o.include&&typeof o.include==='object'?o.include:{};
      const draft=fbShot&&o.draft===fbShot.id?fbShot:null;
      if(inc.shot&&!draft?.png)throw Error('原截图已失效，请去掉截图或重新打开反馈。');
      const c={...o.context,asrProbe:draft?.asrProbe,finder:draft?.finder};
      // 附件怎么装在 feedback.cjs 的 pack：文字附件都先脱敏，用户去掉了「项目」时没带上的原因不带报错原文
      const parts=feedback.pack({include:inc,context:c,version:draft?.version||fbVersion(),redact,
        shot:draft?.png});
      const settings=feedback.submission(fbShot,o.draft,fbRead(ud));
      const saved=feedback.save({userData:ud,words:o.words,parts,settings});
      const submittedShot=fbShot;
      // 回 state、code、id、shotDropped、tooBig、reason 给页面按状态取字；why 是脚本自己说的话，只给修的人看（feedback.cjs 的 deliver）
      const r=await feedback.deliver(saved.folder,settings);
      fbRetry.onSend(r,settings);
      // 对话被单独拒收时仍在编辑同一份反馈。保留这份草稿的截图，重发时重新检查勾选项。
      // 若用户已打开另一份反馈，不清掉后来拍的截图。
      if(fbShot===submittedShot&&!(inc.transcript===true&&r.reason==='conversation_too_large'))fbShot=null;
      const finderOmitted=!!(inc.errors && !parts[feedback.FINDER] && (c.finder?.why || c.finder?.text?.trim()));
      return Object.assign({finderOmitted,folder:saved.folder,localId:saved.id,files:saved.files,pending:feedback.pending(ud).length},r);}
    // 点开「附带内容」看全文：和 send 里 pack 同一条路（路径、密钥、邮箱处理过的样子），每一样都给，不存盘不发送
    if(op==='preview'){o=o&&typeof o==='object'?o:{};
      if(!fbShot||fbShot.id!==o.draft)throw Error('反馈草稿已更换，请重新打开。');
      const c={...o.context,asrProbe:fbShot.asrProbe,finder:fbShot.finder};
      return {files:feedback.preview({context:c,version:fbShot.version,include:o.include,redact})};}
    // 发到一半断了的那一份：用户点「再发一次」或「不用再发」，软件自己不替他定
    // 还没定发给谁的，页面带回 {id, to}：to 是点的时候摆着的去向，和现在的不一样就不发
    if(op==='again'){const one=o&&typeof o==='object'?o:{id:o},now=fbRead(ud),r=await feedback.again(ud,one.id,now,{shown:one.to||null});fbRetry.onSend(r,now);return r;}
    if(op==='drop')return feedback.drop(ud,o);
    if(op==='resend'){const out=await feedback.resend(ud,fbRead(ud));fbRetry.onResend(out);return out;}
    if(op==='open'){if(blockedInCheck('openPath:feedback'))return;fs.mkdirSync(feedback.root(ud),{recursive:true});const e=await shell.openPath(feedback.root(ud));if(e)throw Error('打不开放反馈的文件夹：'+e);return;}
    if(op==='settings'){const now=fbRead(ud);return Object.assign(feedback.view(now),{root:feedback.root(ud),pending:feedback.pending(ud).length,unsure:feedback.unsure(ud,undefined,now)});}
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');});
  ipcMain.handle('creator:bases',(_,fresh)=>bridge.call('bases',{fresh:fresh===true,folder:showing()}));
  ipcMain.handle('creator:seat',(_,op,o)=>bridge.call('seat',ARGS.seat(op,o)));
  // 看片记条：每次都带上页面打开时的项目文件夹，和现在的不一样就不做（不会记到别的项目里去）；一次只做一件，读写记录不会撞。
  let reviewing=Promise.resolve();
  ipcMain.handle('creator:review',(_,op,o,tag)=>{o=o&&typeof o==='object'?o:{};const here=typeof tag==='string'&&bridge.pool.entry(tag);
    // 发完顺手换了项目：回执（sent）照样写回这次会话里正经打开过的那个项目，别的操作仍只认现在的项目
    const job=reviewing.then(()=>{if(!review.mayWrite(op,o.folder,here?here.folder:null,knownFolders))throw Error('项目已经换了，回到那个项目再记。');
      const f=o.folder,rel=typeof o.rel==='string'?o.rel:'';
      if(op==='open')return review.open(f,rel);
      if(op==='save')return review.save(f,rel,{t:o.t,end_t:o.end_t,text:o.text,jpeg:o.jpeg instanceof Uint8Array?o.jpeg:o.jpeg instanceof ArrayBuffer?new Uint8Array(o.jpeg):null,seen:o.seen,from:typeof o.from==='string'?o.from:null,box:o.box,size:o.size});
      // 并排对比：两个视频过 inside.cjs；项目根目录下的视频 inside.cjs 列不出来，向桥接要根目录那一层补进候选。
      // 只给基准（compare_rel 是 null）就是要候选清单，映射见 transport.cjs 的 ARGS.reviewCompare
      if(op==='compare'){const a=ARGS.reviewCompare(o,rel);return bridge.call('list',{path:'',offset:0,folder:f}).catch(()=>null).then(root=>review.compare(f,a.base,a.compare,
        root&&Array.isArray(root.items)?root.items.filter(i=>!i.dir&&review.isVideo(i.name)).map(i=>i.path):[]));}
      if(op==='edit')return review.edit(f,rel,String(o.id||''),o.text);
      if(op==='remove')return review.remove(f,rel,o.ids);
      if(op==='sent')return review.sent(f,rel,o.ids,o.at,o.unconfirmed===true,o.changed_only===true);
      if(op==='tidy')return review.tidy(f,rel);
      if(op==='index')return review.index(f);
      throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');});
    reviewing=job.catch(()=>{});return job;});
  // 后期页（post.cjs）：列后期活、软件自己查成片、记下你点的用或退回；都带页面打开时的项目文件夹
  const postHost=require('./post.cjs').register({onProject:fn=>onProject('creator:post',fn),stillHere:f=>showing()===f,checking:smoke||hiddenCheck||!!check.userData,root:path.join(__dirname,'..'),python:process.env.CREATOR_PYTHON||'python'});
  // 岗位预设、检查工坊、用户偏好、目标卡、素材来历、最近项目摘要。都带页面当时的项目文件夹，和现在的不一样桥接就不做。
  // presetApply 要等核心加成员，期限在 transport.cjs 的 LIMITS 里（和 seat 一样 100 秒，不落回读的 15 秒）。
  const obj=v=>v&&typeof v==='object'?v:{},str=v=>typeof v==='string'?v:null;
  ipcMain.handle('creator:presets',()=>bridge.call('presets'));
  ipcMain.handle('creator:preset-apply',(_,o)=>{o=obj(o);return bridge.call('presetApply',{folder:str(o.folder),role_id:str(o.role_id),base:str(o.base),model:str(o.model)});});
  // 模板名叫 templateId、偏好编号叫 itemId（叫 id 会盖掉传输层的请求编号），映射在 transport.cjs 的 ARGS
  ipcMain.handle('creator:checks-workshop',(_,op,o)=>bridge.call('checksWorkshop',ARGS.checksWorkshop(op,o)));
  // 定时一页：只认主窗口的主页面发来的（isTrusted），同意、拒绝这类动作不能从别的页面或框架来；映射在 transport.cjs 的 ARGS.timers
  ipcMain.handle('creator:timers',(e,op,o)=>{if(!isTrusted(e))throw Error('软件出了问题，这一步没做成：这个请求不是从软件主页面发来的。');return bridge.call('timers',ARGS.timers(op,o));});
  ipcMain.handle('creator:user-profile',(_,op,o)=>bridge.call('userProfile',ARGS.userProfile(op,o)));
  ipcMain.handle('creator:goal-card',(_,folder)=>{if(typeof folder!=='string'||!(folder===currentFolder||recents.some(p=>p.folder===folder)))throw Error('这个项目不在最近的项目里。');return bridge.call('goalCard',{folder});});
  ipcMain.handle('creator:asset-lineage',(_,o)=>{o=obj(o);return bridge.call('assetLineage',{folder:str(o.folder),rel:str(o.rel)||''});});
  // 不带参数就是整个最近项目列表（首页卡片用）；带了只给列表里有的
  ipcMain.handle('creator:recents-summary',(_,folders)=>bridge.call('recentsSummary',{folders:(Array.isArray(folders)?folders:recents.map(p=>p.folder)).filter(f=>recents.some(p=>p.folder===f)).slice(0,3)}));
  onProject('creator:about',(f,rel)=>bridge.call('about',{path:String(rel||''),folder:f}));
  onProject('creator:reveal-ref',async(f,rel,index)=>{const hit=await bridge.call('refPath',{path:String(rel||''),index:Number.isInteger(index)?index:-1,folder:f});
    if(blockedInCheck('showItemInFolder'))return;shell.showItemInFolder(hit.path);});
  preview.register((fn)=>onProject('creator:preview',fn),{shell,clipboard:require('electron').clipboard,blocked:blockedInCheck});
  onProject('creator:open-ai-talk',()=>{openTalk();});
  ipcMain.handle('ai-talk:snapshot',(_,known)=>{const f=showing();return bridge.call('talk',{known:known&&typeof known==='object'?known:null,...(f?{folder:f}:{})});});
  ipcMain.handle('ai-talk:window',(e,action)=>{const w=BrowserWindow.fromWebContents(e.sender);if(!w||w!==talkWin)return;
    if(action==='minimize')w.minimize();else if(action==='maximize')w.isMaximized()?w.unmaximize():w.maximize();else if(action==='close')w.close();});
  ipcMain.handle('creator:window',(_,action)=>{if(action==='minimize')win.minimize();else if(action==='maximize')win.isMaximized()?win.unmaximize():win.maximize();else if(action==='close')win.close();});
  // 关窗口：还有 AI 在干活就收进托盘，活接着跑；没活、或者这次是真退出，照原来停下自己的活再退出。
  // 停下自己的活（stop，剪辑页答应退出以后才走到）：先把窗口收起来、不再出声，开始算 45 秒，后台一直收不完到点也退（同上面的 leave）。这三样要排在读盘的前面：项目在网络盘上、网断着时，读一次盘会卡很久。
  // 再停拖进来还在复制的文件，让桥接经核心停掉本窗口起的活、关掉后台。
  let liteHost=null;   // 新界面（shell/lite）的主进程一半，在下面 loadFile 前装上；它在复制拖进来的素材时，退出保护也要算上
  // destroy 不触发 beforeunload。先等剪辑页回话，新版界面背后还可能有一页。
  const shutDown=async(restart=false)=>{
    if(deciding||closing||restart&&cutHost.exporting?.())return false;
    deciding=true;
    try{
      const {mayLeave}=require('./second-page.cjs'),pages=[win.webContents,second?.page];
      if(process.platform==='darwin'){const M=require('./mac-window.cjs');if(await M.stuck(pages)){if(!await M.stuckAsk(dialog,win))return false;stop();return true;}
        if(!win.isVisible())for(const page of pages)if(!await mayLeave(page,false)){showWin();break;}}   // 窗口收着时先不带问地试；有要问的，把窗口拿出来再问
      for(const page of pages)if(!await mayLeave(page,true))return false;
      if((restart||!quitting)&&cutHost.exporting?.())return false;   // 等页面回话时也可能开始导出
      // relaunch 一旦安排就撤不回。两个页面都同意退出后，才能为这次更新安排重启。
      if(restart&&!relaunched){app.relaunch();relaunched=true;}
      if(!require('./mac-window.cjs').MAC)win.setEnabled(false);   // 苹果上这一句会在窗口上盖一块空板子，马上就藏起来了，不用
      stop();
      return true;
    }catch(e){console.error(e);return false;}
    finally{deciding=false;if(!closing){quitting=false;showWin();}}
  };
  app.on('creator:restart-for-update',done=>done(shutDown(true)));
  const stop=()=>{closing=true;fbRetry.stop();const onboardDone=onboard.shutdown();tally.close({restarting:relaunched});if(process.platform==='darwin')require('./mac-window.cjs').hide(win);else win.hide();for(const wc of require('electron').webContents.getAllWebContents())wc.setAudioMuted(true);if(!smoke&&!hiddenCheck)setTimeout(()=>app.exit(exitCode),45000);anim.shutdown();bridge.pool.gate.close();if(liteHost)liteHost.abortCopy();const cutDone=cutHost.close();filesHost.close();previsHost.close();postHost.close();sourcesHost.close();const canvasDone=ui4aHost.close();if(tray)tray.hide();if(talkWin&&!talkWin.isDestroyed())talkWin.destroy();thumbs.close();(bringing?(bringing.abort(),bringJob.catch(()=>{})):Promise.resolve()).then(()=>remote.shutdown()).then(()=>onboardDone).catch(e=>console.error(e)).then(()=>cutDone).then(()=>canvasDone).then(()=>bridge.close()).catch(e=>{console.error(e);exitCode=1;}).then(()=>ui4aHost.close()).catch(e=>console.error(e)).finally(()=>{if(second)second.dispose();win.destroy();if(smoke)app.exit(exitCode);else app.quit();});};
  // 还有没有活在跑：问桥接（读的道，不等快照）；页面刚交出去还没回话的话、还在复制的文件也算。后台已经停了算没有；3 秒问不到算有（宁可收进托盘，不把活停掉）。
  const SENDS=new Set(['ask','tell','answer','resume']);
  // 每个项目各一个桥接（bridges.cjs）：哪个项目里还有活都算
  const stillWorking=()=>{if(cutHost.exporting?.())return Promise.resolve(true);if(bridge.dead)return Promise.resolve(false);if(bringing||(liteHost&&liteHost.copyingFolder()!==null)||bridge.pool.gate.queue.length)return Promise.resolve(true);   // 有话排着等开工也算：收进托盘，轮到了照样交
    let timer;return Promise.race([bridge.pool.busy(SENDS),new Promise(ok=>{timer=setTimeout(()=>ok(true),3000);})]).finally(()=>clearTimeout(timer));};
  const toTray=async()=>{if(talkWin&&!talkWin.isDestroyed())talkWin.destroy();win.hide();
    try{await tray.show();}catch(e){console.error(e);if(cutHost.exporting?.())return showWin();quitting=true;return shutDown();}   // 托盘放不上：窗口藏起来就找不回来了，照原来退出
    stillOpen();};
  const stillOpen=()=>{const s=shellSettings();if(!s.trayTold){notifier.say({title:'小薇还开着',body:cutHost.exporting?.()?'还在导出，重新打开软件就能看到进度。':'AI 还在干活，窗口先收起来了。再打开一次软件就能回来。',target:null});try{updateShellSettings(o=>{o.trayTold=true;});}catch{}}};
  win.on('close',e=>{e.preventDefault();if(closing)return;if(quitting)return shutDown();if(deciding)return;deciding=true;
    stillWorking().then(busy=>{deciding=false;if(closing)return;if(busy&&!quitting)toTray();else shutDown();});});
  win.on('show',()=>{if(!tray)return;if(process.platform==='darwin')setImmediate(()=>{if(!closing&&win.isVisible())tray.hide();});else tray.hide();});   // 苹果上菜单栏图标的菜单还没收完，等这一下过去再拆
  // 托盘里点退出：没活就退；还有活先把窗口拿出来，在页面上问一句（停下并退出、不退出），页面答了再经 creator:quit 真退出
  // 问的时候把为什么还不能直接退告诉页面（原来一律说「别的项目里还有 AI 在干活」）：folders 是哪几个项目里还有活，copying 是还有文件在往项目里复制，
  // unsure 是 3 秒没问到（电脑忙），和 stillWorking 同一套算法
  const whatsWorking=()=>{if(bridge.dead)return Promise.resolve(null);const copying=bringing?bringing.folder||'':liteHost?liteHost.copyingFolder():null;
    const queued=bridge.pool.gate.folders();   // 排着等开工的项目也说出来：退出了排着的话就交不出去了
    let timer;return Promise.race([bridge.pool.busyFolders(SENDS).then(folders=>({folders:folders.concat(queued.filter(q=>!folders.some(f=>keyOf(f)===keyOf(q)))),copying,unsure:false})),new Promise(ok=>{timer=setTimeout(()=>ok({folders:[],copying,unsure:true}),3000);})]).finally(()=>clearTimeout(timer));};
  // 苹果上 Command+Q 是平常的退出路，问话画在页面里有几种画面看不到（接 AI 那一页、审片页盖满时、页面卡死），看着像没反应：改用系统的提示框。连按只弹一个
  let quitBox=false;
  const macQuit=async w=>{if(quitBox)return;quitBox=true;
    try{showWin();if(await require('./mac-window.cjs').quitAsk(dialog,win,w))realQuit();}catch(e){console.error(e);}finally{quitBox=false;}};
  const askQuit=()=>whatsWorking().then(w=>{
    if(cutHost.exporting?.())w={folders:[],copying:null,...w,exporting:true};
    if(process.platform==='darwin'&&w&&(w.folders.length||w.copying!==null||w.unsure||w.exporting))return macQuit(w);
    if(!w||!w.folders.length&&w.copying===null&&!w.unsure&&!w.exporting)return realQuit();showWin();front().send('creator:quit-ask',w);
  });
  const showWin=()=>opened.raise();   // 自查时窗口一直不露出来（同 openTalk）
  tray=require('./tray.cjs')({Tray,Menu,checking:smoke||hiddenCheck||!!check.userData,open:showWin,quit:askQuit,
    icon:()=>{if(process.platform==='darwin')return require('./mac-window.cjs').trayIcon(nativeImage);const img=nativeImage.createFromPath(APP_ICON);return img.isEmpty()?app.getFileIcon(process.execPath,{size:'small'}).catch(()=>nativeImage.createEmpty()):img;}});
  ipcMain.handle('creator:quit',()=>{realQuit();});
  // 苹果的习惯：左上角红点、Command+W 只把窗口收起来，软件留在程序坞里，点图标就回来；要退走 Command+Q、菜单或程序坞的「退出」。还有活时菜单栏上也放一个图标，头一回说一声。
  // 上面那个关窗口的处理照样会跑（它先拦下关闭），这里占着 deciding，它就不往下做
  if(process.platform==='darwin'){const away=async()=>{for(const p of [win.webContents,second?.page])require('./mac-window.cjs').hush(p);await require('./mac-window.cjs').hide(win);if(!await stillWorking()||closing||win.isVisible())return;try{await tray.show();}catch(e){console.error(e);}stillOpen();};
    win.prependListener('close',()=>{if(closing||quitting||deciding)return;deciding=true;setImmediate(()=>{deciding=false;});away().catch(e=>console.error(e));});}
  // 苹果会让看不见窗口的软件打盹（计时器变得很慢），电脑没人动也会睡过去：有活在跑时告诉系统别打盹，做完就放开。屏幕照样可以黑
  if(process.platform==='darwin'){const {powerSaveBlocker}=require('electron');let awake=null;
    setInterval(()=>{if(closing)return;stillWorking().then(busy=>{if(busy&&awake===null)awake=powerSaveBlocker.start('prevent-app-suspension');else if(!busy&&awake!==null){powerSaveBlocker.stop(awake);awake=null;}}).catch(()=>{});},TICK_MS);}
  // 苹果上 Command+Q、程序坞里点「退出」、注销都是系统叫软件退：还有活先问一句（和托盘里点退出一样），没活照常收尾。画面没出来、正在退、安排好了重开的不拦。
  // 下面那一行也会听到这一次，先记成了真退出，拦下来以后要改回来
  if(process.platform==='darwin'){let again=false;const re=app.relaunch.bind(app);app.relaunch=o=>{again=true;return re(o);};
    app.on('before-quit',e=>{if(again){again=false;return;}if(closing||quitting||!opened.painted())return;e.preventDefault();Promise.resolve().then(()=>{quitting=false;askQuit();});});}
  win.on('session-end',()=>{quitting=true;});app.on('before-quit',()=>{quitting=true;});win.on('session-end',()=>tally.close({restarting:true}));
  win.on('session-end',()=>{ui4aHost.close().catch(e=>console.error(e));});   // 关机、注销等不到收尾：画布没写完的当场先记下，下次打开补写
  if(probe)probe.mark('windowCreated');
  // 两套界面（shell/lite/）：用户选的是哪套就开哪套，没选过（新用户）先开选择页；新界面坏了自动退回旧界面。旧界面（index.html 那一套）原样不动
  // 剪辑页、白模页那一页备在新界面后面（second-page.cjs）。自查（smoke、hiddenCheck）照原来整页换，那些脚本按一页写的
  if(!smoke&&!hiddenCheck&&process.env.CREATOR_ONE_PAGE!=='1')second=new (require('./second-page.cjs').SecondPage)({win,log:(...a)=>console.error('[界面]',...a),
    make:()=>{const {WebContentsView}=require('electron'),v=new WebContentsView({webPreferences:{spellcheck:false,preload:path.join(__dirname,'preload.cjs'),contextIsolation:true,nodeIntegration:false,sandbox:true}});
      v.setBackgroundColor(WIN_BG[winTheme()]);v.webContents.setWindowOpenHandler(()=>({action:'deny'}));v.webContents.on('will-navigate',e=>e.preventDefault());ui4aHost.guard(v.webContents);return v;},
    load:wc=>wc.loadFile(path.join(__dirname,'index.html'),{query:{behind:'1'}}),
    changed:p=>{if(p.isDestroyed())return;seeing(...(told.view.get(p.id)||['',null]));paints(told.show.get(p.id)||null);}});
  liteHost=require('./lite/lite-host.cjs').install({ipcMain,second:()=>second,win:()=>win,userData:()=>app.getPath('userData'),coreDir:()=>require('./prefs.cjs').coreDir(),checking:smoke||hiddenCheck||!!check.userData,isTrusted,dir:__dirname,
    takeHomeModel:onboard.takeHomeModel,bridge,open,projectSteps,projectsDir,madeFolders,bring,createProject,thumbs,recentHas:f=>recents.some(p=>p.folder===f),isShowing:f=>!!pageFolder&&keyOf(pageFolder)===keyOf(f),recentsHook:{get:()=>recents,set:v=>{recents=v;saveRecents();}},injectSwitch:!(smoke||hiddenCheck||!!check.userData)||!!process.env.CREATOR_UI,log:(...a)=>console.error('[界面]',...a)});
  // 首页小组件（lite/widgets-host.cjs）：读用户文件夹（核心的用户目录）里 小组件/ 的、装载前再查一遍，拦小组件框的导航；要在页面加载前装上
  require('./lite/widgets-host.cjs').install({ipcMain,isTrusted,protocol,win:()=>win,userDir:()=>require('./prefs.cjs').coreDir()});
  try{await liteHost.start();}finally{if(process.env.CREATOR_QUEUE_HOLD!=='1')pool.gate.start();
    if(!smoke){const t=setTimeout(()=>{if(closing)return;Promise.resolve(pool.prepare({hold:120000,room:4})).catch(()=>{});},2500);if(t.unref)t.unref();}}   // 刚打开软件多半马上要点开一个项目：内存宽裕就先备一个桥接，两分钟没用上就放掉（bridges.cjs 的 prepare）   // 排着的话页面画好再交（起不来也照样交）；CREATOR_QUEUE_HOLD=1 只给自查：先看读回来的还在，再由自查自己 start
  flushNotices();
  if(probe){probe.mark('pageLoaded');setTimeout(()=>{clearInterval(probe.clock);try{fs.writeFileSync(process.env.CREATOR_LOOP_PROBE,JSON.stringify({marks:probe.marks,gapsOver30:probe.gaps,max:Math.max(0,...probe.gaps.map(g=>g[1]))}));}catch(e){console.error(e);}},5000);}
  if(!smoke&&check.shot)setTimeout(()=>win.webContents.capturePage().then(img=>fs.writeFileSync(check.shot,img.toPNG())).catch(e=>console.error(e)),3000);
  // 启动器自查要知道：这次用的是哪个用户目录、真底座开没开、头像包读没读上。不开项目，所以不会起模型。
  // 启动可见检查（launcher_check.py）还要知道：主窗口是不是真的显示着、多大、屏幕能用的地方多大
  const shown=()=>({visible:win.isVisible(),minimized:win.isMinimized(),bounds:win.getBounds(),workArea:require('electron').screen.getPrimaryDisplay().workArea});
  if(!smoke&&check.status)Promise.all([bridge.call('mode'),firstShown,pack.ready]).then(([m])=>m).then(m=>fs.writeFileSync(check.status,JSON.stringify({userData:app.getPath('userData'),bridgeReal:m.real,pack,window:shown()})),e=>fs.writeFileSync(check.status,JSON.stringify({error:e.message})));
  if(!smoke&&check.quitAfter)setTimeout(realQuit,check.quitAfter);
  if(hiddenCheck&&process.env.CREATOR_REAL_CHECK){try{await require(process.env.CREATOR_REAL_CHECK).run({app,win,bridge,thumbs,exposeAttempts,mainErrors});if(mainErrors.length)throw Error('自查时主进程有没接住的异常：'+JSON.stringify(mainErrors).slice(0,2000));}catch(e){console.error(e);exitCode=1;}finally{realQuit();}}
  if(smoke){try{await require(process.env.CREATOR_WINDOW_CHECK||'./window-check.cjs').run({app,win,bridge,thumbs,exposeAttempts,browser:browserHost,notifier,mainErrors,tray,askQuit,recentsHook:{get:()=>recents.slice(),set:v=>{recents=v;saveRecents();}}});if(mainErrors.length)throw Error('自查时主进程有没接住的异常：'+JSON.stringify(mainErrors).slice(0,2000));}catch(e){console.error(e);exitCode=1;const out=process.env.CREATOR_WINDOW_RESULT?path.dirname(process.env.CREATOR_WINDOW_RESULT):path.join(__dirname,'自查');fs.writeFileSync(path.join(out,'window-error-'+(process.env.CREATOR_CHECK_PHASE||'main')+'.json'),JSON.stringify({done:false,reason:'窗口验收失败，请看终端。'}));}finally{realQuit();}}
});
app.on('window-all-closed',()=>{if(!smoke)app.quit();});
