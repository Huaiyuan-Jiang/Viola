// 后期页记在用户自己文件夹里的「你的决定」：你在后期页点的「用这一版」「退回原片」，算不算数只看这里。
// 项目里的 后期/<编号>/你的决定.json 是同样内容的副本，给时间线和 AI 看；项目里的东西 AI 也写得到，所以副本不当凭据。
// 位置：用户文件夹/后期决定/<项目的指纹>/<编号>.json。用户文件夹和核心、后期检查用的是同一个（CREATOR_USER_DIR，没设就是核心的默认位置），
// 项目的指纹和后期检查（plugins/post/checker.py 的 record_path）同一个算法：真实路径，Windows 上统一成反斜杠、不分大小写，取 sha256 的前 16 位。
const fs=require('node:fs');const path=require('node:path');const os=require('node:os');const crypto=require('node:crypto');
const NAME='小薇';   // 和 core/bases/base.py 的 USER_DIR_NAME 一样（tests/post.test.cjs 核对）
const HOME='后期决定',ID=/^\d{3}(?:_[^\s\\/:*?"<>|.\u0000-\u001f]{1,40})?$/;

function userDir(){return process.env.CREATOR_USER_DIR||path.join(process.env.APPDATA||path.join(os.homedir(),'.config'),NAME);}
function keyOf(folder){
  const real=fs.realpathSync.native(folder),k=process.platform==='win32'?real.replace(/\//g,'\\').toLowerCase():real;
  return crypto.createHash('sha256').update(k,'utf8').digest('hex').slice(0,16);
}
function place(folder,id){if(typeof id!=='string'||!ID.test(id))throw Error('编号不对。');return path.join(userDir(),HOME,keyOf(folder),id+'.json');}
// 没有、读不出、项目文件夹不在了都给 null
function read(folder,id){try{return JSON.parse(fs.readFileSync(place(folder,id),'utf8').replace(/^\uFEFF/,''));}catch{return null;}}
// 先写旁边的临时文件再换名；旁边留一份 项目.txt，人翻这个文件夹时知道是哪个项目
function write(folder,id,data){
  const f=place(folder,id),dir=path.dirname(f);fs.mkdirSync(dir,{recursive:true});
  fs.writeFileSync(path.join(dir,'项目.txt'),fs.realpathSync.native(folder));
  const tmp=f+'.'+process.pid+'.'+crypto.randomBytes(3).toString('hex')+'.tmp';
  try{fs.writeFileSync(tmp,JSON.stringify(data,null,1));fs.renameSync(tmp,f);}catch(e){try{fs.rmSync(tmp,{force:true});}catch{}throw e;}
}
// 这个项目记过的全部：{编号: 记录}
function all(folder){
  let dir;try{dir=path.join(userDir(),HOME,keyOf(folder));}catch{return {};}
  const out={};let names=[];try{names=fs.readdirSync(dir);}catch{return out;}
  for(const n of names){const id=n.replace(/\.json$/,'');if(n===id||!ID.test(id))continue;const d=read(folder,id);if(d)out[id]=d;}
  return out;
}
module.exports={NAME,userDir,keyOf,read,write,all};
