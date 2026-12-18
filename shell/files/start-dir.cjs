// 「添加素材」那个系统选文件框第一次从哪打开。
// 上次加过素材就从上次那个文件夹开（main.cjs 的 mediaStart 先看这个）；从没加过时，在桌面、下载、视频、文档、音乐、图片里挑最近放进去素材的那一个：
// 只看每个文件夹最外面那一层（不往里翻），每个最多看 300 项，挑里面最新的录音、视频、图、文稿的修改时间最近的那个文件夹；都没有就用「视频」。
// 只读文件名和修改时间，不读文件内容，不碰别的地方。
'use strict';
const fs=require('node:fs');const path=require('node:path');

function newestMedia(dir,exts,limit){
  let best=0,n=0,d=null;
  try{d=fs.opendirSync(dir);}catch{return 0;}
  try{
    for(let e=d.readSync();e&&n<limit;e=d.readSync()){
      n++;if(!e.isFile()||e.name.startsWith('.'))continue;
      const x=path.extname(e.name).slice(1).toLowerCase();if(!exts.has(x))continue;
      try{const t=fs.statSync(path.join(dir,e.name)).mtimeMs;if(t>best)best=t;}catch{}
    }
  }finally{try{d.closeSync();}catch{}}
  return best;
}
// dirs：候选文件夹（按先后，时间一样时前面的赢）；exts：扩展名（不带点）；回挑中的那个，都没有素材就回 fallback
function pick(dirs,exts,fallback,limit=300){
  const set=new Set((exts||[]).map(x=>String(x).toLowerCase()));let best=null,bt=0;
  for(const d of dirs||[]){if(!d)continue;const t=newestMedia(d,set,limit);if(t>bt){bt=t;best=d;}}
  return best||fallback;
}
module.exports={pick,newestMedia};
