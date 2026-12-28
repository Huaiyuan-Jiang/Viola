// 资源管理器的口子（主进程）：creator:files，跟项目走（页面用 P 带上当时显示的项目，main.cjs 的 onProject 核对）。
// 操作：plan（这个文件怎么放，要转就开始转）、state（转到哪了）、stop（不看了，停下）、rename（改名）。
// 每一步都带页面当时的项目文件夹，和现在的不一样就不做（和 preview.cjs 一样）。
'use strict';
const play=require('./play.cjs');const ops=require('./ops.cjs');

function register({onProject,userData}){
  play.setCacheDir(userData);
  const active=new Map(),watched=new WeakSet();
  function release(sender,request){
    const viewer=active.get(sender);
    if(!viewer||viewer.request!==request)return {ok:true};
    active.delete(sender);
    viewer.cancelled=true;
    if(viewer.probe)viewer.probe.kill();
    return viewer.key?play.stop(viewer.folder,viewer.key,viewer):{ok:true};
  }
  function leave(sender){release(sender,active.get(sender)?.request);}
  function watch(sender,folder,request){
    if(!watched.has(sender)){
      watched.add(sender);
      const drop=()=>leave(sender);
      sender.once('destroyed',drop);
      sender.on('render-process-gone',drop);
      sender.on('did-navigate',drop);
    }
    leave(sender);
    const viewer={folder,request};
    active.set(sender,viewer);
    return viewer;
  }
  onProject(async(folder,op,o,event)=>{o=o&&typeof o==='object'?o:{};
    if(!folder||o.folder!==folder)throw Error('项目已经换了，回到那个项目再看。');
    const rel=typeof o.rel==='string'?o.rel:'';
    if(op==='plan'){
      const sender=event?.sender;
      const viewer=sender&&typeof o.request==='string'&&o.request.length<=64?watch(sender,folder,o.request):null;
      try{return await play.plan(folder,rel,{force:o.force===true,again:o.again===true,viewer});}
      finally{if(viewer&&!viewer.key&&active.get(sender)===viewer)active.delete(sender);}
    }
    if(op==='state')return play.state(folder,o.key);
    if(op==='stop')return event?.sender&&typeof o.request==='string'?release(event.sender,o.request):play.stop(folder,o.key);
    if(op==='rename')return ops.rename(folder,rel,o.name);
    if(op==='list')return ops.list(folder,rel);
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');},release);
  return {serve:play.serve,close(){for(const sender of active.keys())leave(sender);play.stopAll();}};
}

module.exports={register};
