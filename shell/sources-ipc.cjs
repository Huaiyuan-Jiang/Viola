// 片源文件夹和用户偏好文件夹：窗口这一头的口子。真正做事的是 Python：接片源 plugins/sources/cli.py，偏好文件夹 tools/prefs_folder.py
// 和无头命令、干活的 AI 用的是同一份。这里只起进程、把复制进度转给页面、管「同一时间只接一批」。给用户看的话由页面照回来的数说（不在这里拼句子）。
// 接片源（跟项目走，页面用 P 带上当时显示的项目）：creator:sources，操作 pick（选文件夹）、plan（只看不动）、add（接；copy:true 才复制）、stop、list、remove。
// 偏好文件夹（不跟项目走）：creator:prefs-folder，操作 where、set（folder）、reset、pick（选文件夹）、open（在资源管理器里打开，默认位置还没有就先建）。
const {spawn}=require('node:child_process');const path=require('node:path');const fs=require('node:fs');
const {withKey}=require('./user_wrote.cjs');
const ROOT=path.join(__dirname,'..');
const HIDE={windowsHide:true};

// 起一次 Python，读它一行一个的 JSON：{progress} 交给 onRow，最后一行 {ok,result|error} 是答复。stdin 留着，stop 时写一行 stop。
function call(python,args,{env,onRow,onChild}={}){
  return new Promise((resolve,reject)=>{
    const child=spawn(python,['-B',...args],{cwd:ROOT,env:{...process.env,...(env||{}),PYTHONIOENCODING:'utf-8'},stdio:['pipe','pipe','pipe'],...HIDE});
    if(onChild)onChild(child);
    let out='',err='',last=null;
    const take=line=>{if(!line.trim())return;let row;try{row=JSON.parse(line);}catch{return;}if(row&&row.progress){if(onRow)onRow(row.progress);}else last=row;};
    child.stdout.setEncoding('utf8');child.stdout.on('data',d=>{out+=d;let i;while((i=out.indexOf('\n'))>=0){take(out.slice(0,i));out=out.slice(i+1);}});
    child.stderr.setEncoding('utf8');child.stderr.on('data',d=>{err=(err+d).slice(-4000);});
    child.on('error',reject);
    // 程序原文（多半是英文的调用栈，带本机路径）接在记号 \x1e 后面：页面不显示，只进「查看详情」
    child.on('close',code=>{take(out);if(last)resolve(last);else reject(Error('片源这一步没跑完（退出码 '+code+'）：\x1e'+err.trim().slice(-400)));});
  });
}

function register({ipcMain,isTrusted,onProject,dialog,shell,win,python,userDir,blockedInCheck}){
  const py=python||require('./python-bin.cjs').resolvePython();
  const blocked=what=>typeof blockedInCheck==='function'&&blockedInCheck(what);
  const env=()=>{const d=typeof userDir==='function'?userDir():userDir;return d?{CREATOR_USER_DIR:d}:{};};
  let adding=null;   // 正在接的那一批：{folder, child}；同一时间只接一批

  const cli=(op,folder,o={},extra={})=>call(py,['-m','plugins.sources.cli',op,'--work',folder,
    ...(o.from?['--from',String(o.from)]:[]),...(o.name?['--name',String(o.name)]:[]),...(o.copy===true?['--copy']:[]),...(o.rel?['--rel',String(o.rel)]:[]),
    ...(extra.watch?['--watch-stdin']:[])],{onRow:extra.onRow,onChild:extra.onChild});

  const operate=async(folder,op,o,e)=>{
    o=o&&typeof o==='object'?o:{};
    if(op==='pick'){
      if(blocked('showOpenDialog:sources'))return null;
      const picked=await dialog.showOpenDialog(win(),{properties:['openDirectory']});
      return picked.canceled||!picked.filePaths.length?null:picked.filePaths[0];
    }
    if(op==='plan')return cli('plan',folder,o);
    if(op==='list')return cli('list',folder);
    if(op==='remove'){if(adding)return {ok:false,busy:true};return cli('remove',folder,{rel:o.rel});}
    if(op==='stop'){if(adding&&adding.folder===folder&&adding.child.stdin.writable)adding.child.stdin.write('stop\n');return {ok:true};}
    if(op==='add'){
      if(adding)return {ok:false,busy:true};
      adding={folder,child:null};
      try{
        return await cli('add',folder,o,{watch:true,onChild:c=>{adding.child=c;},
          onRow:p=>{if(e&&e.sender&&!e.sender.isDestroyed())e.sender.send('creator:sources-progress',{folder,...p});}});
      }finally{adding=null;}
    }
    throw Error('不认识的操作。');
  };
  onProject(operate);

  const prefs=(...args)=>call(py,['-m','tools.prefs_folder',...args],{env:args[0]==='where'?env():withKey(env())});   // 换到哪是用户在窗口里定的：改的时候带回执钥匙（user_wrote.cjs）
  ipcMain.handle('creator:prefs-folder',async(e,op,o)=>{
    if(!isTrusted(e))throw Error('不认识的操作。');
    o=o&&typeof o==='object'?o:{};
    if(op==='where')return prefs('where');
    if(op==='reset')return prefs('reset');
    if(op==='set'){if(typeof o.folder!=='string'||!o.folder.trim())return prefs('reset');return prefs('set',o.folder);}
    if(op==='pick'){
      if(blocked('showOpenDialog:prefs-folder'))return null;
      const picked=await dialog.showOpenDialog(win(),{properties:['openDirectory','createDirectory']});
      return picked.canceled||!picked.filePaths.length?null:picked.filePaths[0];
    }
    if(op==='open'){
      const got=await prefs('where');if(!got.ok)return got;
      if(!got.result.exists){if(!got.result.is_default)return {ok:false,missing:true,folder:got.result.folder};fs.mkdirSync(got.result.folder,{recursive:true});}
      if(blocked('openPath:prefs-folder'))return {ok:true,folder:got.result.folder};
      const error=await shell.openPath(got.result.folder);
      return error?{ok:false,error,folder:got.result.folder}:{ok:true,folder:got.result.folder};
    }
    throw Error('不认识的操作。');
  });
  // 关窗口、退出软件时（main.cjs 的 shutDown）：正在接的那一批叫它停下（它删掉复制到一半的那个再退出）。原来没人管，软件退了它还接着复制
  // _adding 只给测试用：真接一批要起 Python，测试把一个假程序当成正在接的那一批
  return {link:(folder,from)=>operate(folder,'add',{from,copy:false}),close(){if(adding&&adding.child&&adding.child.stdin.writable)adding.child.stdin.write('stop\n');},_adding(v){adding=v;}};
}

module.exports={register,call};
