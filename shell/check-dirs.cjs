// 窗口检查每跑一次在 自查/local 下留一个 v2-<毫秒>（几千个文件）。开跑前只留最新的 keep 个，加上这次的一共 keep+1 个；
// 只认「v2-数字」这种文件夹，按数字比新旧，别的东西不碰（以前只建不删）。
const fs=require('node:fs');const path=require('node:path');
function keepNewest(local,keep){
  let names=[];try{names=fs.readdirSync(local,{withFileTypes:true}).filter(d=>d.isDirectory()&&/^v2-\d+$/.test(d.name)).map(d=>d.name);}catch{return [];}
  const old=names.sort((a,b)=>Number(b.slice(3))-Number(a.slice(3))).slice(keep);
  for(const name of old){try{fs.rmSync(path.join(local,name),{recursive:true,force:true,maxRetries:3});}catch{}}
  return old;
}
module.exports={keepNewest};
