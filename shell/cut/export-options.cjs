// 剪辑页提交同一次导出的选项。成员端的覆盖、草稿目录和处理器授权不能从页面传入。
'use strict';
const fs=require('node:fs'), path=require('node:path');
const inside=require('../inside.cjs');
const files=require('../files/guard.cjs');
const M=require('./model.js');

const fields=new Set(['variants','name','height','fps','quality','format','bitrate','from','to','sound','frame','loudness']);
const between=(x,a,b)=>Number.isFinite(x)&&x>=a&&x<=b;
const reserved=/^(?:con|prn|aux|nul|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³]) *(?:\.|$)/i;
const invalid=s=>!s||/[\\/:*?"<>|\x00-\x1f]|[. ]$/.test(s)||reserved.test(s);
const MAC=process.platform==='darwin';
// 苹果的文件名里可以有问号、引号这些，用户自己的素材叫什么都要认；只有新起的名字照上面那条从严，拷到 Windows 上也打得开
const odd=MAC?s=>!s||/[\\/\x00-\x1f]/.test(s):invalid;
// /tmp、/var、/etc 在苹果上是系统自己的链接，指到 /private 下面：换成真的写法再逐层看
const own=p=>MAC&&typeof p==='string'?p.replace(/^\/(?=(?:tmp|var|etc)\/)/,'/private/'):p;
function options(doc,o){
  if(!o||typeof o!=='object'||Array.isArray(o)||Object.keys(o).some(k=>!fields.has(k)))
    throw Error('这组导出选项不可用。');
  for(const t of doc.tracks)for(const c of t.clips){
    if(c.solid!=null&&(typeof c.solid!=='string'||!/^#[0-9a-f]{6}$/i.test(c.solid)))
      throw Error('纯色片段的颜色无效。');
  }
  const {name,height,fps,quality,format,bitrate,from,to,sound,frame,loudness}=o;
  if(typeof name!=='string'||name.length>80||name.startsWith('.')||invalid(name))
    throw Error('请填写有效的文件名。');
  if(!['small','standard','high'].includes(quality))throw Error('请选择画质。');
  if(sound!==undefined){
    if(!['mp3','wav'].includes(sound)||['format','height','fps','frame','bitrate'].some(k=>k in o))
      throw Error('只导出音频时不能设置画面。');
  }else{
    if(!['mov','mp4'].includes(format)||!between(fps,1,120)||![480,720,1080,1440,2160].includes(height))
      throw Error('请检查视频格式、帧率和分辨率。');
    if(bitrate!==undefined&&(!between(bitrate,.5,100)||!Number.isInteger(bitrate*10)))
      throw Error('请输入 0.5 到 100 Mbps，最多一位小数。');
    if(frame!==undefined&&(!frame||Object.keys(frame).some(k=>!['width','height','fill'].includes(k))||
       !['blur','crop'].includes(frame.fill)||!['1080x1920','1920x1080','1080x1080'].includes(frame.width+'x'+frame.height)||
       !Number.isInteger(frame.width)||!Number.isInteger(frame.height)))throw Error('请选择支持的画幅和填充方式。');
  }
  if(loudness!==undefined&&!between(loudness,-30,-5))throw Error('目标响度要在 -30 到 -5 LUFS 之间。');
  if(from!==undefined||to!==undefined){
    const end=M.duration(doc),a=from??0,b=to??end;
    if(from===null||to===null||!between(a,0,end)||!between(b,0,end)||a>=end-M.EPS||b<=a)
      throw Error('请在时间线内选择一段，结束时间要晚于开始时间。');
  }
  if('variants' in o)variants(o);
  return {...o,allowCpu:false};
}

// 公开路径沿用文件面板的逐层检查。点开头的临时目录只接受导出器自己生成的名字。
function variants(opts){
  const v=opts.variants;
  if(!Array.isArray(v)||v[0]!=='有字幕'||v.length<2||v.length>3||
      !v.every(x=>['有字幕','无字幕','预览480'].includes(x))||new Set(v).size!==v.length||
      opts.sound||opts.draftDir||opts.replace||opts.from!=null||opts.to!=null)
    throw Error('未核。请选择有字幕和无字幕或预览480，导出整条视频，另存为新文件。');
  return v;
}

function boundary(folder,draft){
  folder=own(folder);draft=own(draft);
  const from=b=>MAC?path.resolve(folder):b;   // 算相对路径从哪算起：苹果上磁盘里的名字可能是拆开写的编码，和传进来的不是同一串字，两头要用同一种写法

  function checkedRoot(){
    if(typeof folder!=='string'||!path.isAbsolute(folder))throw Error(inside.OUT);
    const normalized=path.resolve(folder),drive=path.parse(normalized).root;
    if(!files.walk(drive,normalized.slice(drive.length).split(path.sep).filter(Boolean)))throw Error(inside.OUT);
    const real=files.base(normalized);
    if(!real||!files.same(real,normalized))throw Error(inside.OUT);
    return real;
  }
  const base=checkedRoot();
  function root(){
    const real=checkedRoot();
    if(!base||!real||!files.same(base,real))throw Error(inside.OUT);
    return base;
  }
  function source(rel){
    const parts=inside.parts(rel);
    if(!parts||parts.some(odd)||parts.join('/')!==rel.replace(/\\/g,'/'))throw Error(inside.OUT);
    const hit=files.resolve(root(),rel);
    if(!files.plain(root(),hit))throw Error(inside.OUT);   // 硬链接不认，项目登记过的引用素材除外
    return hit;
  }
  function output(){
    if(draft){
      const b=root(),parts=path.relative(from(b),draft).split(path.sep);
      if(parts[0]!=='.creator'||parts[1]!=='scratch'||parts.at(-1)!=='试看'||
         parts.some(x=>!x||x==='..'||x==='.')||!files.walk(b,parts)||
         !files.same(fs.realpathSync.native(draft),draft)||!fs.lstatSync(draft).isDirectory())throw Error(inside.OUT);
      return draft;
    }
    const hit=files.resolve(root(),'导出');
    if(!hit||!hit.st.isDirectory())throw Error(inside.OUT);
    return hit.abs;
  }
  function directory(){
    if(draft)return output();
    const dir=path.join(root(),'导出');
    try{fs.mkdirSync(dir);}catch(e){if(e.code!=='EEXIST')throw e;}
    return output();
  }
  function temp(tmp){
    tmp=own(tmp);
    const name=path.basename(tmp);
    if(!/^\.creator-export-[a-z0-9]{6}$/i.test(name))throw Error(inside.OUT);
    const dir=files.walk(output(),[name]);
    if(!dir||!files.same(tmp,dir)||!files.same(dir,fs.realpathSync.native(dir))||!fs.lstatSync(dir).isDirectory())
      throw Error(inside.OUT);
    return dir;
  }
  function occupied(){
    const key=n=>(MAC?n.normalize('NFC'):n).replace(/[\s.]+$/g,'').replace(/[\s.]+(?=\.[^.]+$)/,'').toUpperCase();
    const taken=new Set(fs.readdirSync(output()).map(key));
    const sub=files.walk(output(),['字幕']);
    if(sub&&fs.lstatSync(sub).isDirectory())
      for(const name of fs.readdirSync(sub))if(/\.srt$/i.test(name))taken.add(key(name));
    return (stem,ext)=>taken.has(key(stem+'.'+ext))||taken.has(key(stem+'.srt'));
  }
  async function publish(tmp,out,stem,ext){
    const busy=occupied();
    const src=files.resolve(temp(tmp),out);
    if(!src||!src.st.isFile()||src.st.nlink!==1)throw Error(inside.OUT);
    // 同一卷上原子占用新名字，成功后移除临时名字。绝不 rename 到别人刚写入的路径。
    for(let k=1;k<=10000;k++){
      const name=stem+(k===1?'':'_'+k),file=name+'.'+ext;
      if(busy(name,ext))continue;
      if(invalid(file))throw Error(inside.OUT);
      const dest=path.join(output(),file);
      try{
        fs.linkSync(src.abs,dest);
      }catch(e){
        if(e.code==='EEXIST')continue;
        if(!['ENOTSUP','EOPNOTSUPP','EPERM','ENOSYS','EXDEV','EINVAL'].includes(e.code))throw e;
        // 部分移动硬盘不支持硬链接。独占复制遇到同名仍然换名，写完后再报告成功。
        const hit=files.resolve(temp(tmp),out);
        if(!hit||!hit.st.isFile()||hit.st.nlink!==1||hit.st.dev!==src.st.dev||hit.st.ino!==src.st.ino||
           !files.same(dest,path.join(output(),file)))throw Error(inside.OUT);
        try{await fs.promises.copyFile(hit.abs,dest,fs.constants.COPYFILE_EXCL);}
        catch(err){
          if(err.code==='EEXIST')continue;
          const reason=err.code==='ENOSPC'?'磁盘空间不足，没能保存成片。':'没能保存新文件，请检查磁盘和文件夹的写入权限。';
          throw Object.assign(Error(reason),{publish:true,cause:err});
        }
        const final=files.resolve(output(),file);
        if(!final||!final.st.isFile()||final.st.nlink!==1||final.st.size!==hit.st.size)throw Error(inside.OUT);
        return file;
      }
      try{fs.unlinkSync(src.abs);}catch{} // runJob 最后还会清理本次临时目录。
      return file;
    }
    throw Error('同名文件太多，请换一个名称。');
  }
  // 所有成片就绪后才占用新名字。失败只撤回本次创建、身份仍相同的文件。
  async function batch(tmp,items,ext,cancelled){
    const pending=items.map(({out,stem})=>{
      const hit=files.resolve(temp(tmp),out);
      if(!hit||!hit.st.isFile()||hit.st.nlink!==1||!hit.st.size||invalid(stem))throw Error(inside.OUT);
      return {hit,out,stem,original:fs.lstatSync(hit.abs,{bigint:true})};
    });
    const made=[],busy=occupied();
    const version=f=>fs.lstatSync(f,{bigint:true});
    const sameVersion=(a,b)=>a&&b&&b.isFile()&&a.dev===b.dev&&a.ino===b.ino&&a.size===b.size&&
      a.mtimeNs===b.mtimeNs&&a.ctimeNs===b.ctimeNs&&a.birthtimeNs===b.birthtimeNs&&a.nlink===b.nlink;
    try{
      for(const {hit,out,stem,original} of pending){
        for(let k=1;;k++){
          if(k>10000)throw Error('同名文件太多，请换一个名称。');
          if(cancelled())throw Error('已停止。');
          const name=stem+(k===1?'':'_'+k),file=name+'.'+ext;
          if(busy(name,ext))continue;
          const dest=path.join(output(),file);
          // 烧进画面的字幕文件在 字幕/ 里和成片同名，那里已有同名的也算占了这个名字
          const taken=[file,name+'.srt',path.join('字幕',name+'.srt')].map(n=>fs.lstatSync(path.join(output(),n),{throwIfNoEntry:false}));
          if(taken.some(st=>st&&(!st.isFile()||st.nlink!==1)))throw Error(inside.OUT);
          if(taken.some(Boolean))continue;
          const src=files.resolve(temp(tmp),out);
          if(!src||src.st.ino!==hit.st.ino||src.st.dev!==hit.st.dev||src.st.nlink!==1||!sameVersion(original,version(src.abs)))throw Error(inside.OUT);
          try{
            fs.linkSync(src.abs,dest);
            const linked=version(dest);
            if(linked.dev!==original.dev||linked.ino!==original.ino||linked.size!==original.size||linked.mtimeNs!==original.mtimeNs)throw Error(inside.OUT);
            made.push({file,st:linked});
          }catch(e){
            if(e.code==='EEXIST')continue;
            if(!['ENOTSUP','EOPNOTSUPP','EPERM','ENOSYS','EXDEV','EINVAL'].includes(e.code))throw e;
            // 移动盘不支持硬链接。先独占目标并记下身份，写到一半失败也只撤回自己的文件。
            let fd;
            try{fd=await fs.promises.open(dest,'wx');}catch(err){if(err.code==='EEXIST')continue;throw err;}
            try{
              const st=await fd.stat();
              const created={file};
              made.push(created);
              try{
                const input=await fs.promises.open(src.abs,'r');
                try{
                  if(!sameVersion(original,await input.stat({bigint:true})))throw Error(inside.OUT);
                  for await(const chunk of input.createReadStream({autoClose:false})){
                    if(cancelled())throw Error('已停止。');
                    await fd.writeFile(chunk);
                  }
                  if(!sameVersion(original,await input.stat({bigint:true})))throw Error(inside.OUT);
                }finally{await input.close();}
                const final=files.resolve(output(),file);
                if(!final||!final.st.isFile()||final.st.nlink!==1||final.st.size!==hit.st.size||
                   final.st.dev!==st.dev||final.st.ino!==st.ino)throw Error(inside.OUT);
              }finally{
                // Windows 关闭写句柄时才更新写入时间。之后的同名覆盖也可能沿用原文件编号。
                const written=await fd.stat({bigint:true});
                await fd.close();
                const saved=version(dest);
                if(!saved.isFile()||saved.nlink!==1n||saved.dev!==written.dev||saved.ino!==written.ino||saved.size!==written.size)throw Error(inside.OUT);
                created.st=saved;
              }
            }finally{if(fd.fd!==-1)await fd.close();}
          }
          break;
        }
      }
      if(cancelled())throw Error('已停止。');
      for(const {file,st} of made)if(!sameVersion(st,version(path.join(output(),file))))throw Error(inside.OUT);
      for(const [i,{hit,original}] of pending.entries()){
        temp(tmp);
        const m=made[i],linked=m.st.nlink===2n;
        if(!sameVersion(linked?m.st:original,version(hit.abs)))throw Error(inside.OUT);
        fs.unlinkSync(hit.abs);
        if(linked){
          const st=version(path.join(output(),m.file));
          if(st.nlink!==1n||st.dev!==m.st.dev||st.ino!==m.st.ino||st.size!==m.st.size||st.mtimeNs!==m.st.mtimeNs)throw Error(inside.OUT);
          m.st=st;
        }
      }
      for(const {file,st} of made)if(!sameVersion(st,version(path.join(output(),file))))throw Error(inside.OUT);
      return made.map(m=>m.file);
    }catch(e){
      for(const {file,st} of made)try{
        const dest=path.join(output(),file);
        if(sameVersion(st,version(dest)))fs.unlinkSync(dest);
      }catch{}
      throw e;
    }
  }
  function scratch(file,missing=false){
    file=own(file);
    const b=root(),parts=path.relative(from(b),file).split(path.sep);
    if(!path.isAbsolute(file)||parts[0]!=='.creator'||parts[1]!=='scratch'||parts.includes('..')||
       !files.walk(b,parts.slice(0,-1)))throw Error(inside.OUT);
    const st=fs.lstatSync(file,{throwIfNoEntry:false});
    if(st?(!st.isFile()||st.nlink!==1||!files.same(fs.realpathSync.native(file),file)):!missing)throw Error(inside.OUT);
    return file;
  }
  return {source,directory,temp,publish,batch,scratch};
}
module.exports={options,boundary,variants,own};
