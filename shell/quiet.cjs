'use strict';
// 自查、截图、启动器检查、出片起的 Electron 一律不出声（窗口看不见时，
// 假素材里的测试音照样会从喇叭出来）。两层：Chromium 的 --mute-audio 开关，加上每个网页
// （窗口、隐藏的画字页、预览）一建出来就 setAudioMuted(true)，开关在哪个版本、哪种起法下不灵也不出声。
// 用户平时用要有声音（看片页放视频要听得见口播），所以只在下面这些情况静音；要出声的自查显式设 CREATOR_SOUND=1。
const ASKED=['CREATOR_SMOKE','CREATOR_HIDDEN','CREATOR_SHOT','CREATOR_QUIT_AFTER_MS','CREATOR_CHECK_DIR','CREATOR_REAL_CHECK'];   // 自查、截图、启动器检查才设的

function wanted(env=process.env,argv=process.argv){
  if(env.CREATOR_SOUND==='1')return false;
  return env.CREATOR_MUTE==='1'||argv.includes('--mute-audio')||ASKED.some(k=>env[k]);
}

// always：只给自查用的入口（自己就是 Electron 主进程的自查脚本、出片），不看变量也静音
function quiet(app,{always=false,env=process.env,argv=process.argv}={}){
  if(env.CREATOR_SOUND==='1'||!(always||wanted(env,argv)))return false;
  app.commandLine.appendSwitch('mute-audio');
  app.on('web-contents-created',(e,wc)=>{try{wc.setAudioMuted(true);}catch{}});
  return true;
}

module.exports={quiet,wanted,ASKED};
