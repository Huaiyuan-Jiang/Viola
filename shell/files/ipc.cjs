// 资源管理器的口子（主进程）：creator:files，跟项目走（页面用 P 带上当时显示的项目，main.cjs 的 onProject 核对）。
// 操作：plan（这个文件怎么放，要转就开始转）、state（转到哪了）、stop（不看了，停下）、rename（改名）。
// 每一步都带页面当时的项目文件夹，和现在的不一样就不做（和 preview.cjs 一样）。
'use strict';
const play=require('./play.cjs');const ops=require('./ops.cjs');

function register({onProject,userData}){
  play.setCacheDir(userData);
  onProject(async(folder,op,o)=>{o=o&&typeof o==='object'?o:{};
    if(!folder||o.folder!==folder)throw Error('项目已经换了，回到那个项目再看。');
    const rel=typeof o.rel==='string'?o.rel:'';
    if(op==='plan')return play.plan(folder,rel,{force:o.force===true,again:o.again===true});
    if(op==='state')return play.state(folder,o.key);
    if(op==='stop')return play.stop(folder,o.key);
    if(op==='rename')return ops.rename(folder,rel,o.name);
    if(op==='list')return ops.list(folder,rel);
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');});
  return {serve:play.serve,close:play.stopAll};
}

module.exports={register};
