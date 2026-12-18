// 贴图（主进程这边）：说话框里粘贴的图（截图、网页上复制的图这类没有文件的）存进项目的 FOLDER 文件夹，回相对路径，页面把 @「路径」放进说话框。
// 只认图本身的开头几个字节（png、jpg、gif、webp），不看页面报的类型；写盘经 inside.cjs（项目边界、先写临时文件再换名）。
// 从资源管理器复制的文件不走这里：它们有路径，页面按拖进来的老路处理（drop.js、bring.cjs）。
const inside=require('./inside.cjs');
const FOLDER='贴进来的图',MAX=30*1024*1024;
const KINDS=[['png',[0x89,0x50,0x4E,0x47,0x0D,0x0A,0x1A,0x0A]],['jpg',[0xFF,0xD8,0xFF]],['gif',[0x47,0x49,0x46,0x38]]];
function kindOf(b){
  for(const [k,sig] of KINDS)if(sig.every((x,i)=>b[i]===x))return k;
  const s=i=>String.fromCharCode(...b.subarray(i,i+4));
  return b.length>12&&s(0)==='RIFF'&&s(8)==='WEBP'?'webp':null;
}
// 名字：贴图_年月日_时分秒，同一秒里贴第二张起加 _2、_3。
function name(now,k,n){const p=x=>String(x).padStart(2,'0');
  return '贴图_'+now.getFullYear()+p(now.getMonth()+1)+p(now.getDate())+'_'+p(now.getHours())+p(now.getMinutes())+p(now.getSeconds())+(n>1?'_'+n:'')+'.'+k;}
function save(folder,bytes,now=new Date()){
  const b=bytes instanceof Uint8Array?bytes:null;
  if(!b||!b.length)throw Error('剪贴板里的图没读到，再复制一次试试。');
  if(b.length>MAX)throw Error('这张图超过 30 MB，没存。');
  const k=kindOf(b);if(!k)throw Error('这张图的格式软件认不出（只收 png、jpg、gif、webp），没存。');
  for(let n=1;n<1000;n++){const rel=FOLDER+'/'+name(now,k,n);if(inside.stat(folder,rel))continue;inside.write(folder,rel,b);return {rel,size:b.length};}
  throw Error('同一秒里贴了太多张，没存。');
}
module.exports={save,kindOf,FOLDER,MAX};
