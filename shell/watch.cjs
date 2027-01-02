const fs=require('node:fs');const path=require('node:path');const {spawn}=require('node:child_process');
function watchWindows(file){
  const stop=file+'.stop';try{fs.rmSync(stop);}catch{}
  const child=spawn(require('./python-bin.cjs').resolvePython(),['-B',path.join(__dirname,'window_watch.py'),file,stop,String(process.pid),'kill'],{stdio:'ignore',windowsHide:true});
  const exited=new Promise(r=>child.on('exit',code=>r(code)));child.unref();
  return {stop:async()=>{child.ref();fs.writeFileSync(stop,'stop');const code=await exited;try{fs.rmSync(stop);}catch{}
    let seen={oursVisible:null};try{seen=JSON.parse(fs.readFileSync(file,'utf8'));}catch{}
    return {ok:code===0&&Array.isArray(seen.oursVisible)&&!seen.oursVisible.length,oursVisible:seen.oursVisible,newConsoles:seen.newConsoles};}};
}
module.exports={watchWindows};
