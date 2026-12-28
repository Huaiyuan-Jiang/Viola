'use strict';
// 项目只提供数字和选项。已采用的版本不从项目加载，也不调用模型或外部程序。
const fs=require('node:fs/promises'), path=require('node:path');
const {randomUUID,createHash}=require('node:crypto');
const hash=s=>createHash('sha256').update(s).digest('hex');
const presets={
  standard:{name:'standard'},
  clean:{name:'clean',width:740,gap:14,radius:8},
  roomy:{name:'roomy',width:980,gap:22,radius:18}
};
const bounds={width:[680,1040],gap:[6,24],radius:[4,20]};
const record=x=>x!==null&&typeof x==='object'&&!Array.isArray(x);
function valid(x){
  if(!record(x)||typeof x.name!=='string'||!Object.hasOwn(presets,x.name))return false;
  return Object.keys(x).every(k=>k==='name'||Object.hasOwn(bounds,k)&&
    Number.isInteger(x[k])&&x[k]>=bounds[k][0]&&x[k]<=bounds[k][1]);
}
const fresh=()=>({schema:1,rev:'factory',current:'factory',items:[],dismissed:[]});
const uuid=()=>randomUUID().replaceAll('-','');
const id=x=>typeof x==='string'&&/^[0-9a-f]{32}$/.test(x);
function checked(data){
  if(!record(data)||data.schema!==1||!id(data.rev)||!Array.isArray(data.items)||data.items.length>20||
    !Array.isArray(data.dismissed)||data.dismissed.length>20||!data.dismissed.every(x=>typeof x==='string'&&/^[a-f0-9]{64}$/.test(x)))return null;
  const seen=new Set(['factory']),items=[];
  for(const row of data.items){
    if(!record(row)||!id(row.id)||seen.has(row.id)||!seen.has(row.parent)||!valid(row.style)||
      !Number.isSafeInteger(row.time)||row.time<=0||row.time>8640000000000000)return null;
    seen.add(row.id);items.push({id:row.id,parent:row.parent,time:row.time,style:row.style});
  }
  return seen.has(data.current)?{...fresh(),items,current:data.current,rev:data.rev,dismissed:data.dismissed}:null;
}
async function read(file,limit){
  const st=await fs.lstat(file);
  if(!st.isFile()||st.nlink!==1||st.size>limit||await fs.realpath(file)!==file)return null;
  const handle=await fs.open(file,'r');
  try{
    const now=await handle.stat();
    // 打开时文件正好被换掉：这一次不算读到，不能当成内容坏了
    if(now.ino!==st.ino||now.dev!==st.dev||now.nlink!==1||!now.isFile())throw Object.assign(Error('文件刚被换掉'),{code:'EBUSY'});
    const buf=Buffer.alloc(limit+1);
    const {bytesRead}=await handle.read(buf,0,buf.length,0);
    return bytesRead<=limit?JSON.parse(buf.toString('utf8',0,bytesRead)):null;
  } finally {await handle.close();}
}
async function proposal(folder){
  if(!folder)return null;
  try{
    const item=await read(path.join(folder,'.creator','studio','appearance.json'),1024);
    if(!record(item)||!id(item.id))return null;
    const {id:nonce,...style}=item;
    if(!valid(style))return null;
    return {id:hash(JSON.stringify([folder,nonce,style])),style:{...presets[style.name],...style}};
  }catch{return null;}
}
function create(userData){
  const file=path.resolve(userData,'studio-appearance.json');
  // 没有记录、内容坏了：当成没设过，读的时候不动文件，用户确认换外观时才盖掉。
  // 暂时读不到（被占用、没有权限、正在被换）：抛出去停下，不能当成没设过，不然会盖掉好的记录。
  const state=async()=>{
    try{return checked(await read(file,16384))||fresh();}
    catch(e){if(e.code==='ENOENT'||e instanceof SyntaxError)return fresh();throw e;}
  };
  const describe=(s,p)=>({ok:true,rev:s.rev,current:s.current,items:s.items,
    style:s.items.find(x=>x.id===s.current)?.style||presets.standard,
    presets,proposal:p&&!s.dismissed.includes(p.id)?p:null});
  let tail=Promise.resolve();
  async function perform(folder,o,here){
    const s=await state(), candidate=await proposal(folder);
    if(!here())return {ok:false,code:'stale'};
    const view=describe(s,candidate);
    if(o.action==='read')return view;
    if(o.rev!==s.rev)return {ok:false,code:'stale'};
    if(o.proposal!==undefined && (!view.proposal||o.proposal!==view.proposal.id))return {ok:false,code:'stale'};
    if(o.action==='dismiss'){
      if(!o.proposal)return {ok:false};
    }else if(o.action==='undo'){
      const row=s.items.find(x=>x.id===s.current);
      if(!row)return {ok:false};
      s.current=row.parent;
    }else if(o.action==='apply'||o.action==='reset'){
      const style=o.action==='reset'?presets.standard:o.proposal?view.proposal.style:
        o.version?s.items.find(x=>x.id===o.version)?.style:
        typeof o.name==='string'&&Object.hasOwn(presets,o.name)?presets[o.name]:null;
      if(!style)return {ok:false};
      const next={id:uuid(),parent:s.current,time:Date.now(),style};
      s.items.push(next);s.current=next.id;
      if(s.items.length>20){
        const old=s.items.shift();
        for(const x of s.items)if(x.parent===old.id)x.parent='factory';
      }
    }else return {ok:false};
    if(o.proposal)s.dismissed=[o.proposal,...s.dismissed].slice(0,20);
    s.rev=uuid();
    // 一次原子替换。写入失败或用户在操作中切换项目时，已经采用的版本保持不变。
    const tmp=file+'.'+s.rev+'.tmp';
    if(await fs.realpath(path.dirname(file))!==path.dirname(file))return {ok:false};
    try{
      await fs.writeFile(tmp,JSON.stringify(s),{flag:'wx',mode:0o600});
      if((await state()).rev!==o.rev||!here())return {ok:false,code:'stale'};
      await fs.rename(tmp,file);
    } finally {await fs.unlink(tmp).catch(()=>{});}
    return describe(s,candidate);
  }
  return {request(folder,o,here=()=>true){
    const run=()=>perform(folder,o,here).catch(()=>({ok:false}));
    tail=tail.then(run,run);
    return tail;
  }};
}
module.exports={create};
