// 头像包自查：node check_pack.cjs 头像包文件夹。和软件开页面时做的是同一套核对（pack.cjs）。
const {readPack}=require('./pack.cjs');
const folder=process.argv[2];
if(!folder){console.error('用法：node check_pack.cjs 头像包文件夹');process.exit(2);}
const r=readPack(folder);
if(r.error){console.error('头像包不能用：'+r.error);process.exit(1);}
console.log(`头像包能用：${Object.keys(r.manifest.characters).length} 位角色，${Object.keys(r.files).length} 张图，分配 ${JSON.stringify(r.manifest.assign)}`);
