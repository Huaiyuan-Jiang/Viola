// 导出（页面这一半）：点「导出」弹一个框，选项照剪映导出框里常用的那几样，少而够用：名称、分辨率、帧率、画质、格式。成片存到项目里的「导出」文件夹。
// 导出的是 M.flatten 出来的那一份（和预览放的同一份）；文字由这里用预览画字的同一个函数（CutText.image）画成透明图交给主进程，所以字和预览一模一样。
// 看得到进度，能停；导出时不能改时间线（框是模态的），导完能直接打开成片。
(function(root){
  'use strict';
  const M=root.CutModel,TX=root.CutText;
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const RES=[[480,'480P'],[720,'720P'],[1080,'1080P'],[1440,'2K'],[2160,'4K']];
  const QUALITY=[['small','更省空间'],['standard','推荐'],['high','更清晰']];
  const plain=e=>String(e&&e.message||e||'').replace(/^Error invoking remote method '[^']+': (Error: )?/,'');
  // 成片名里 Windows 不许用的：说清是哪几个字符。换行这类看不见的不在这里说，存的时候自己去掉（export.cjs 的 cleanName）
  const nameText={"bad": "文件名里不能有 {chars}，删掉或换成别的再导出。", "dot": "文件名开头或结尾不能是「.」，删掉再导出。", "kept": "「{name}」是 Windows 留着自己用的名字，换一个再导出。"};
  function nameProblem(given){
    const s=given.trim(),bad=[...new Set(s.match(/[\\/:*?"<>|]/g)||[])];
    if(bad.length)return nameText.bad.split('{chars}').join(bad.join(' '));
    if(/^[.]|[.]$/.test(s))return nameText.dot;
    if(/^(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]) *([.].*)?$/i.test(s))return nameText.kept.split('{name}').join(s);   // 后面带点的也不行：nul.第一版
    return '';
  }
  // 与 export.cjs.rateFor 保持一致。自动档仍由主进程算最终值。
  const rateText={
    "rate": "视频码率",
    "auto": "自动",
    "manual": "手动",
    "unit": "Mbps",
    "range": "请输入 0.5 到 100 Mbps，最多一位小数。",
    "customHint": "画面用你填的码率，画质档位仍控制声音。",
    "estimate": "目标视频码率 【数值】 Mbps"
};
  // 显卡编码器都用不了、自动改用处理器编码时说的话。before：导出前框里的一行；none：连处理器编码也没有、拦视频导出时；
  // during：导出中进度条下面一直显示；done：接在「导出好了」后面，【用时】是这一遍花的时间
  const cpuText={
    "before": "这次用处理器出片，会慢很多，导出时电脑可能会卡。照常导出就行。",
    "none": "这台电脑导不出视频，现在可以只导出声音。要导出视频，请【称呼】换成完整版 ffmpeg，换好后退出软件重开。",
    "during": "现在用处理器出片，慢是正常的。想停可以点「停止导出」。",
    "done": "这次用处理器出片耗时较长，花了【用时】。换到显卡能用的电脑通常会更快。",
    "switched": "导出到一半显卡编码出错了，软件已经自动换了一种，画面从头出了一遍。"
};
  // 显卡用不上时那一句旁边的按钮：让软件重新检测一遍；那一句本身由主进程按原因给（export.cjs 的 ENC_WORDS）
  // 出片前拦下来以后，每一段后面的按钮和点了以后的话（post-guard-say.js 是上面那段话）
  const heldText={confirm:'都照用',back:'换回处理画面',backDone:'这一段已换回处理过的画面，点「重新导出」回到导出框，再点「导出」就行。',
    page:'去后期页看看',raw:'这段用原片',keep:'就这样用',keepAll:'这几处都就这样用',keepAllDone:'记下了，这几处照现在这样用，点「重新导出」回到导出框，再点「导出」就行。',keepDone:'记下了，这一段照现在这样用，点「重新导出」回到导出框，再点「导出」就行。',rawDone:'这一段已改用原画面，点「重新导出」回到导出框，再点「导出」就行。'};
  // 拦下来以后：每一段后面都有能走通的路，选完要再点一次。导成片、导剪辑工程都用这一份。o：ok 这时候还能不能改，setRaw 记下用户选的，confirm 是「都照用」（带上话里说了照旧用原片的那几段），done 改好了说一句，第二个数是还剩几段没选，openPost 去后期页
  function heldRows(box,list,o){box.replaceChildren();box.classList.remove('hidden');const many=list.length>1,seen=new Set(),alike=new Map();let left=0;   // alike：点一次就都算问过的几行
    for(const x of list){const key=[x.clip,(x.ids||[x.id]).join(),...(x.accept?[x.from,x.to,JSON.stringify(x.accept)]:[])].join('|');if(seen.has(key))continue;seen.add(key);
      const row=el('div','cut-ex-why');row.append(el('span','',x.said||(many?`${x.from} 秒「${x.file}」`:'')));
      const add=(text,fn)=>{const b=el('button','cut-ex-again',text);b.type='button';b.onclick=fn;row.append(b);};
      // 只改拦下来的这一段，别处不动。撞在一起的、接着做的几件一起改，只改一件另一件还是用不上；记好了才说改好
      const change=async(on,said,films=[])=>{if(!o.ok())return;for(const b of row.querySelectorAll('button'))b.disabled=true;
        if(!await o.setRaw([x.clip],x.ids||[x.id],on,...(films.length?[films]:[]))){for(const b of row.querySelectorAll('button'))b.disabled=false;return;}o.done(said,--left);};left++;
      if(x.kind==='moved'&&o.confirm)add(heldText.confirm,()=>{for(const b of box.querySelectorAll('button'))b.disabled=true;for(const r of box.children)for(const b of r.querySelectorAll('button'))b.disabled=true;return o.confirm(list.flatMap(y=>y.raw||[]));});
      else if(x.kind==='off')add(heldText.back,()=>change(false,heldText.backDone));
      else if(x.page&&o.openPost)add(heldText.page,()=>o.openPost(x.id));
      if(x.accept&&o.keep)add(heldText.keep,async()=>{if(!o.ok())return;for(const b of row.querySelectorAll('button'))b.disabled=true;try{await o.keep(x.accept);}catch(e){for(const b of row.querySelectorAll('button'))b.disabled=false;o.done(plain(e),left);return;}
        const rows=alike.get(JSON.stringify(x.accept));for(const r of rows)for(const b of r.querySelectorAll('button'))b.disabled=true;left-=rows.length;o.done(heldText.keepDone,left);});
      // films：这几份成片的记号（post-guard.cjs）。同一个片段的几行只留一个按钮，记号都带上
      else add(heldText.raw,()=>change(true,heldText.rawDone,list.filter(y=>y.clip===x.clip&&(y.ids||[y.id]).join()===(x.ids||[x.id]).join()).flatMap(y=>y.films||[])));
      if(x.accept){const k=JSON.stringify(x.accept);alike.set(k,[...(alike.get(k)||[]),row]);}box.append(row);}
    // 列着的好几处都看过了：一次点完，记的还是每一处写着的那几秒
    if(o.keep&&alike.size>1){const row=el('div','cut-ex-why'),b=el('button','cut-ex-again',heldText.keepAll),rows=[...alike.values()].flat(),lock=on=>{for(const r of [...rows,row])for(const x of r.querySelectorAll('button'))x.disabled=on;};b.type='button';row.append(b);box.append(row);
      b.onclick=async()=>{if(!o.ok())return;lock(true);try{await o.keep(list.flatMap(x=>x.accept||[]));}catch(e){lock(false);o.done(plain(e),left);return;}left-=rows.length;o.done(heldText.keepAllDone,left);};}}
  // 打开导出框就问一次：打过码、去过水印的几秒这次没带着、用户又没点过「用这一版」的，说一声，不拦（post-loose.cjs）
  async function tellLoose(ctx,box,ask){const rows=await Promise.resolve(ctx.api.cut('post-loose',{folder:ctx.folder,...ask})).catch(()=>[]);if(!Array.isArray(rows)||!rows.length||!box.isConnected)return;
    box.textContent='导出之前提醒你：'+rows.join('\n').split(' 【称呼】 ').join(' '+((ctx.viola&&ctx.viola())||'Viola')+' ');box.classList.remove('hidden');}
  // 成片、剪辑工程导出好了再问一次：同一集以前导出的几份还在、里面没带着后来做的遮挡的，接着说一声（plugins/cut/earlier.py）。问不成就不说，不算没导成；查的时候框已经关了的，交给剪辑页说（ctx.later）
  async function tellEarlier(ctx,box,files){const rows=await Promise.resolve(ctx.api.cut('post-earlier',{folder:ctx.folder,files})).catch(()=>[]);if(!Array.isArray(rows)||!rows.length)return;
    if(!box.isConnected){if(ctx.later)ctx.later(rows);return;}
    box.textContent=[box.textContent,...rows].filter(Boolean).join('\n');box.classList.remove('hidden');}
  const retryText={"button": "检测显卡", "checking": "正在检测显卡，请稍等。"};
  const took=s=>{s=Math.max(1,Math.round(Number(s)||0));return s<60?s+' 秒':Math.floor(s/60)+' 分'+(s%60?' '+(s%60)+' 秒':'');};
  function estimateRate(w,h,fps,quality){
    const px=w*h, hd=1280*720, full=1920*1080, uhd=3840*2160;
    const base=px<=hd ? 5*px/hd : px<=full ? 5+3*(px-hd)/(full-hd)
      : px<=uhd ? 8+27*(px-full)/(uhd-full) : 35*px/uhd;
    return Math.max(0.5,Math.round(base*(fps>40?1.5:1)*({high:1.3,standard:1,small:.5}[quality]||1)*10)/10);
  }
  let visible=null;
  const jobs=new Map();
  // 成片的宽高：short 是短边像素，长边按画布比例，都取偶数（主进程照同一个算法）
  function outSize(W,H,short){if(!short)return [W-W%2,H-H%2];if(W>=H)return [Math.round(short*W/H/2)*2,short-short%2];return [short-short%2,Math.round(short*H/W/2)*2];}
  // 文字画成透明图：一条一条画，每画 20 条让一下界面
  async function textImages(flat,OW,OH,onStep,opts){
    flat=M.exportTexts(flat,opts);
    const out=[];const all=[];for(const t of flat.tracks)if(t.kind==='text'&&!t.hidden)for(const c of t.clips)if(c.text&&!c.hidden)all.push(c);
    for(let i=0;i<all.length;i++){const c=all[i];const r=TX.image(c,OW,OH,flat);const blob=await new Promise(ok=>r.canvas.toBlob(ok,'image/png'));
      out.push({id:c.id,png:new Uint8Array(await blob.arrayBuffer()),scale:r.scale});if(i%20===19){onStep(i+1,all.length);await new Promise(ok=>setTimeout(ok,0));}}
    return out;}
  // 只保留本次窗口里的选择。每个画幅交给同一个 export-start，和 headless.one 一样。
  function exportChoices(ctx,row,refresh){
    const end=M.duration(ctx.doc),marked=ctx.reviewIn!=null||ctx.reviewOut!=null;
    const seconds=x=>String(Math.round(x*1e6)/1e6);
    const initial=[ctx.reviewIn??0,ctx.reviewOut??end];
    let range=marked?'marks':'all',sound='',level='',fill='blur';
    const extra=new Set();
    function group(label,cls){
      const box=el('div','cut-ex-options '+cls);
      box.setAttribute('role','group');box.setAttribute('aria-label',label);
      return {box,line:row(label,box)};
    }
    function buttons(group,items,set){
      const bar=el('div','cut-seg');group.box.append(bar);
      const list=items.map(([v,label])=>{
        const b=el('button','',label);b.type='button';bar.append(b);
        b.onclick=()=>{set(v);refresh();};
        return [v,b];
      });
      return (on,disabled=()=>false)=>{
        for(const [v,b] of list){
          b.disabled=disabled(v);b.classList.toggle('on',on(v));b.setAttribute('aria-pressed',String(on(v)));
        }
      };
    }
    function field(group,title,value){
      const label=el('label','',title),input=el('input');
      input.type='text';input.inputMode='decimal';input.value=value;input.maxLength=20;
      input.setAttribute('aria-label',title);input.oninput=refresh;
      label.append(input);group.box.append(label);return input;
    }
    const kind=group('导出内容','cut-ex-kind');
    const types=buttons(kind,[['','视频'],['wav','只导出声音 WAV'],['mp3','只导出声音 MP3']],v=>{
      sound=v;if(v)extra.clear();
    });
    const span=group('导出范围','cut-ex-range');
    const ranges=buttons(span,[['all','整条时间线'],...(marked?[['marks',ctx.reviewIn==null?'片头到出点':ctx.reviewOut==null?'入点到片尾':'入点到出点']]:[]),['custom','自定义']],v=>range=v);
    const times=group('时间','cut-ex-times');
    const start=field(times,'开始（秒）',seconds(initial[0])),stop=field(times,'结束（秒）',seconds(initial[1]));
    const loud=group('设置目标响度','cut-ex-loud');
    const levels=buttons(loud,[['','保持原样'],[-16,'-16 LUFS'],[-14,'-14 LUFS'],['custom','自定义']],v=>level=v);
    const how=el('div','cut-rate-info','整条声音一起调大或调小，各处音量比例不变，只压住超过上限的瞬间。');loud.box.append(how);
    const target=group('响度','cut-ex-target'),lu=field(target,'LUFS','-14.8');
    const variants=group('有字幕版另出','cut-ex-variants'),selected=new Set();
    const choices=buttons(variants,[['无字幕','无字幕'],['预览480','预览480']],
      v=>selected.has(v)?selected.delete(v):selected.add(v));
    const more=group('导出多种画幅','cut-ex-more');
    const frames=buttons(more,[['1080x1920','竖屏 9:16'],['1080x1080','方形 1:1'],['1920x1080','横屏 16:9']],
      v=>extra.has(v)?extra.delete(v):extra.add(v));
    const fit=group('画面适配','cut-ex-fill');
    const fills=buttons(fit,[['blur','模糊填充'],['crop','居中裁满']],v=>fill=v);
    function parse(s){
      const v=s.trim();
      if(v.split(':').slice(1).some(x=>Number(x)>=60))return NaN;
      return /^(?:\d+:){0,2}\d+(?:\.\d+)?$/.test(v)?v.split(':').reduce((a,x)=>a*60+Number(x),0):NaN;
    }
    function read(w,h,p){
      const opts={},versions=[];
      let problem='';
      types(v=>v===sound);ranges(v=>v===range);levels(v=>v===level);
      const same=v=>v===w+'x'+h;
      extra.delete(w+'x'+h);frames(v=>extra.has(v),same);fills(v=>v===fill);
      times.line.hidden=range!=='custom';target.line.hidden=level!=='custom';how.hidden=level==='';
      more.line.hidden=!!sound;fit.line.hidden=!extra.size;
      variants.line.hidden=!!sound||range!=='all';
      choices(v=>selected.has(v));
      if(!variants.line.hidden&&selected.size){
        opts.variants=['有字幕',...selected];
        if(extra.size)problem='请取消其他画幅，再一起导出字幕版和预览。';
        if(!ctx.doc.tracks.some(t=>t.kind==='text'&&!t.hidden&&String(t.name).includes('字幕')&&
          t.clips.some(c=>!c.hidden&&String(c.text||'').trim())))
          problem='无字幕版需要先有字幕轨，当前没有。请在「字幕」轨添加字幕。';
      }
      if(sound)opts.sound=sound;
      if(range!=='all'){
        const [a,b]=range==='marks'?initial:[parse(start.value),parse(stop.value)];
        if(!(a>=0&&a<end-1e-6&&b>a&&b<=end+1e-6))problem='请输入时间线内的起止时间，结束要晚于开始。可填秒数或分:秒。';
        else Object.assign(opts,{from:a,to:Math.min(end,b)});
      }
      for(const input of [start,stop])input.setAttribute('aria-invalid',String(!!problem));
      if(level!==''){
        const n=level==='custom'?Number(lu.value):level;
        if(!(n>=-30&&n<=-5)||level==='custom'&&!/^-\d+(\.\d+)?$/.test(lu.value.trim()))
          problem='目标响度要在 -30 到 -5 LUFS 之间。';
        else opts.loudness=n;
      }
      lu.setAttribute('aria-invalid',String(level==='custom'&&opts.loudness==null));
      if(!sound&&Math.max(w,h)>4096)problem='成片最长的一边不能超过 4096 像素，请选小一点的分辨率。';
      if(!sound&&p?.busy)problem='硬件编码器正忙，请稍后再试。';
      // 显卡编码都用不了时照常导出（引擎自动用处理器编码）；连处理器编码 libx264 也没有才拦视频导出
      if(!sound&&p?.cpuOnly&&p.cpu===false)problem=cpuText.none.split('【称呼】').join((ctx.viola&&ctx.viola())||'Viola');
      if(sound==='mp3'&&p?.mp3===false)problem='这台电脑不能导出 MP3，请改用 WAV。';
      if(level!==''&&p?.loud===false)problem='没开始导出，因为这台电脑的导出工具不支持调整响度。可以选「保持原样」直接导出，或换成完整版导出工具后再试。';
      for(const key of extra){
        const [width,height]=key.split('x').map(Number);
        versions.push({width,height,fill});
      }
      const interval=opts.to!=null?seconds(opts.from)+' 至 '+seconds(opts.to)+' 秒':'全片';
      const desc=sound?(sound==='wav'?'WAV，48 kHz，16 位双声道':'MP3，48 kHz，双声道'):
        w+' × '+h+(extra.size?'，另导出 '+[...extra].join('、'):'');
      return {opts,versions,problem,desc:desc+(opts.variants?'，'+opts.variants.join('、'):''),interval};
    }
    return {read,audio:()=>sound};
  }
  function open(ctx){
    const previous=jobs.get(ctx.folder);
    if(previous&&(!previous.over||previous.dialog.open)){const dialog=previous.dialog;if(!dialog.isConnected)ctx.host.append(dialog);if(!dialog.open)dialog.showModal();visible=previous;return;}
    let doc=ctx.doc;const W=doc.canvas.width,H=doc.canvas.height,short=Math.min(W,H);
    const st={name:String(doc.name||'成片').slice(0,60),height:(RES.find(r=>r[0]===short)||[1080])[0],fps:doc.canvas.fps,quality:'standard',format:'mp4'};
    const d=el('dialog','cut-dialog cut-ex');d.setAttribute('aria-label','导出');d.append(el('h2','','导出'));
    const form=el('div','cut-ex-form');d.append(form);
    const row=(label,node)=>{const r=el('div','cut-ex-row');const l=el('span','',label);r.append(l,node);form.append(r);return r;};
    const name=el('input');name.type='text';name.value=st.name;name.maxLength=60;name.setAttribute('aria-label','成片名称');name.addEventListener('keydown',e=>e.stopPropagation());name.oninput=()=>{st.name=name.value;sum();};
    row('名称',name);
    const videoRows=[];
    const seg=(label,items,key)=>{const box=el('div','cut-seg');box.setAttribute('role','radiogroup');box.setAttribute('aria-label',label);
      const draw=()=>{box.replaceChildren();for(const [v,t] of items){const b=el('button',st[key]===v?'on':'',t);b.type='button';b.setAttribute('role','radio');b.setAttribute('aria-checked',String(st[key]===v));b.onclick=()=>{st[key]=v;draw();sum();};box.append(b);}};draw();videoRows.push(row(label,box));};
    seg('分辨率',RES,'height');seg('帧率',[24,25,30,50,60].includes(doc.canvas.fps)?[[24,'24'],[25,'25'],[30,'30'],[50,'50'],[60,'60']]:[[doc.canvas.fps,(Math.round(doc.canvas.fps*1000)/1000)+'（这一集）'],[24,'24'],[25,'25'],[30,'30'],[50,'50'],[60,'60']],'fps');seg('画质',QUALITY,'quality');seg('格式',[['mp4','MP4'],['mov','MOV']],'format');
    const rates=el('div','cut-rate'), modes=el('div','cut-seg'), field=el('label','cut-rate-field');
    const number=el('input'), info=el('div','cut-rate-info');
    const auto=el('button','on',rateText.auto), manual=el('button','',rateText.manual);
    for(const b of [auto,manual]) b.type='button';
    modes.append(auto,manual);
    number.type='text';number.inputMode='decimal';number.autocomplete='off';
    number.setAttribute('aria-label',rateText.rate);number.setAttribute('aria-describedby','cut-rate-info');
    info.id='cut-rate-info';info.setAttribute('role','status');
    field.append(number,el('span','',rateText.unit));rates.append(modes,field,info);
    const rateRow=row(rateText.rate,rates);
    form.insertBefore(rateRow,rateRow.previousElementSibling);
    let custom=false,edited=false;
    auto.onclick=()=>{custom=false;sum();};
    manual.onclick=()=>{custom=true;sum();number.focus();number.select();};
    number.oninput=()=>{edited=true;sum();};
    function drawRate(w,h){
      const target=estimateRate(w,h,st.fps,st.quality);
      if(!edited)number.value=String(Math.min(100,target));
      auto.classList.toggle('on',!custom);manual.classList.toggle('on',custom);
      auto.setAttribute('aria-pressed',String(!custom));manual.setAttribute('aria-pressed',String(custom));
      field.hidden=!custom;
      const raw=number.value.trim(), value=Number(raw);
      const invalid=custom&&(!/^(?:\d+|\d*\.\d)$/.test(raw)||value<.5||value>100);
      number.setAttribute('aria-invalid',String(invalid));
      info.classList.toggle('bad',invalid);
      info.textContent=invalid?rateText.range:custom?rateText.customHint:rateText.estimate.replace('【数值】',String(target));
      return invalid;
    }
    const choices=exportChoices(ctx,row,sum);
    let probe=null;
    const summary=el('div','cut-ex-sum');form.append(summary);
    const cpuNote=el('div','cut-ex-cpu hidden');cpuNote.setAttribute('role','note');form.append(cpuNote);
    // 为什么显卡用不上、怎么办，加「再试一次」：点了清掉试过的重新试（要装软件自带的 ffmpeg 时先装），回来照新结果重画
    const why=el('div','cut-ex-why hidden'),whyText=el('span'),again=el('button','cut-ex-again',retryText.button);again.type='button';why.append(whyText,again);form.append(why);
    let checking=false,waitInstall=null;
    again.onclick=async()=>{if(checking||job.started)return;checking=true;again.disabled=true;whyText.textContent=retryText.checking;
      try{const p=await ctx.api.cut('export-retry',{folder:ctx.folder});if(d.isConnected&&!job.started)probe=p;}catch(e){if(d.isConnected&&!job.started)probe={error:plain(e)};}
      checking=false;again.disabled=false;if(d.isConnected&&!job.started)sum();};
    const warn=el('div','cut-ex-warn hidden');form.append(warn);
    const loose=el('div','cut-ex-warn hidden');loose.setAttribute('role','note');loose.style.whiteSpace='pre-line';d.append(loose);
    const prog=el('div','cut-ex-prog hidden');const bar=el('div','cut-ex-bar');const fill=el('i');bar.append(fill);const state=el('div','cut-ex-state');state.setAttribute('role','status');
    const during=el('div','cut-ex-during hidden'),heldBox=el('div','hidden');prog.append(bar,state,during,heldBox);d.append(prog);
    const foot=el('div','cut-ex-foot');const cancel=el('button','cut-ex-cancel','取消');cancel.type='button';const go=el('button','cut-ex-go','导出');go.type='button';foot.append(cancel,go);d.append(foot);
    function sum(){
      const [w,h]=outSize(W,H,st.height),audio=choices.audio();
      const choice=choices.read(w,h,probe);
      for(const line of [...videoRows,rateRow])line.hidden=!!audio;
      loose.hidden=!!audio;   // 只导声音的，不说画面
      const quality=videoRows[2];
      quality.hidden=audio==='wav';
      quality.children[0].textContent=audio==='mp3'?'音质':'画质';
      const duration=choice.opts.to!=null?choice.opts.to-choice.opts.from:M.duration(doc);
      summary.textContent=choice.desc+(audio?'':'，'+st.fps+' 帧/秒')+'，'+choice.interval+'，时长 '+Number(duration.toFixed(3))+' 秒。存到项目里的「导出」文件夹。';
      let problem=choice.problem;
      problem=nameProblem(st.name)||problem;
      // ffmpeg 在、配套的 ffprobe 哪里都找不到：读不了素材，视频和声音都导不出来，打开就说清缺什么
      if(probe&&probe.ffmpeg&&probe.ffprobe===false)problem=String(probe.noProbe||'').split('【称呼】').join((ctx.viola&&ctx.viola())||'Viola');
      if(probe&&!probe.ffmpeg){
        const viola=(ctx.viola&&ctx.viola())||'Viola';
        problem=probe.error?'导出用不了：'+probe.error:'这台电脑上还没装导出要用的 ffmpeg，这里导不出来。可以跟'+viola+'说一声，让它帮你装上 ffmpeg，装好以后退出软件再打开就能导出。';
      }
      warn.textContent=problem;warn.classList.toggle('hidden',!problem);warn.setAttribute('role','alert');
      const cpu=!audio&&!!probe&&!!probe.ffmpeg&&!!probe.cpuOnly&&probe.cpu!==false;   // 这次会用处理器编码：导出前就说
      cpuNote.textContent=cpu?cpuText.before:'';cpuNote.classList.toggle('hidden',!cpu);
      const say=!audio&&!!probe&&!!probe.say&&(probe.cpuOnly||probe.reason==='installing')?probe.say:'';
      if(!checking){whyText.textContent=say;again.disabled=probe&&probe.reason==='installing';}why.classList.toggle('hidden',!say&&!checking);
      if(probe&&probe.reason==='installing'&&!waitInstall)waitInstall=setTimeout(()=>{waitInstall=null;if(!d.isConnected||job.started)return;
        ctx.api.cut('export-probe',{folder:ctx.folder}).then(p=>{if(d.isConnected&&!job.started){probe=p;sum();}},()=>{});},3000);
      go.disabled=(!audio&&drawRate(w,h))||!!problem||!st.name.trim()||!M.duration(doc);
      return choice;
    }
    sum();
    ctx.api.cut('export-probe',{folder:ctx.folder}).then(p=>p,e=>({error:plain(e)})).then(p=>{
      if(!d.isConnected||job.started)return;
      probe=p;sum();
    });
    cancel.onclick=()=>{if(job&&!job.over){stop();return;}d.close();};
    d.addEventListener('cancel',e=>{if(job&&!job.over)e.preventDefault();});
    d.addEventListener('close',()=>{if(d.open)return;d.remove();if(visible===job)visible=null;if(jobs.get(ctx.folder)===job&&job.over)jobs.delete(ctx.folder);});
    d.addEventListener('keydown',e=>e.stopPropagation());
    go.onclick=async()=>{if(!ctx.hasProject()||!job.over)return;
      if(!go.dataset.open){job.choice=sum();if(go.disabled)return;}
      if(job&&job.over&&job.file&&go.dataset.open){if(root.PreviewUI){d.close();root.PreviewUI.open(job.file,{stay:true});return;}ctx.api.openFile&&ctx.api.openFile(job.file).catch(e=>{state.textContent='打不开：'+plain(e);});return;}   // 在软件里放（资源管理器的预览，放不了的格式会先转），不跳到系统的播放器
      Object.assign(job,{over:false,id:null,stopped:false,started:true,files:[],cpu:false,seconds:0,quiet:''});during.classList.add('hidden');form.classList.add('hidden');warn.classList.add('hidden');prog.classList.remove('hidden');go.disabled=true;cancel.textContent='停止导出';state.classList.remove('bad');fill.style.width='0%';
      try{state.textContent='正在存最后的改动…';await ctx.flush();
        if(!ctx.isCurrent()||ctx.current()!==doc)throw Error('已经离开这一集了');
        let flat=M.flatten(doc,{posts:ctx.posts(),mediaDur:ctx.mediaDur});
        const {opts,versions}=job.choice;
        const fps=opts.sound?flat.canvas.fps:st.fps;
        const lo=Math.round((opts.from||0)*fps)/fps,hi=opts.to==null?Infinity:Math.max(lo+1/fps,Math.round(opts.to*fps)/fps);
        const pending=new Set();
        const lost=()=>{pending.clear();for(const t of flat.tracks)for(const c of t.clips)if(c.pending_reverse&&c.start<hi&&M.end(c)>lo&&
          (!opts.sound&&t.kind==='video'&&!t.hidden||!t.muted&&(c.volume>0||c.keys?.volume?.length)))pending.add(c.pending_id||c.id);
          return pending.size>0;};
        // 缺倒放的副本（上次磁盘满了这类没做成的）：点导出就再做一次。还是没做成的，不拿以前那份悄悄顶上，照出片前那一道停下来，由用户选
        if(lost()&&ctx.remake){if(job.stopped)throw Error('停了');state.textContent='正在做倒放…';
          // 等它的时候点了「停止导出」就不等了，还没做完的留在后台做完，下次用得上；等的时候时间线被改动过（成员在剪），不当成你刚才核对过的，停下来
          const seen=d=>JSON.stringify({...d,media:0,changes:0,revision:0,updated_at:0,updated_by:0}),was=seen(doc),next=await Promise.race([ctx.remake(pending),new Promise(ok=>{job.halt=ok;})]);job.halt=null;
          if(job.stopped)throw Error('停了');if(!ctx.isCurrent())throw Error('已经离开这一集了');if(seen(next)!==was){ctx.doc=next;throw Error('时间线已改动，请重新核对导出范围。');}doc=ctx.doc=next;flat=M.flatten(doc,{posts:ctx.posts(),mediaDur:ctx.mediaDur});
          const why=lost()&&ctx.reverseWhy();if(why){const first=[...why.values()][0],raw=M.rawInstead(doc,ctx.posts(),w=>(why.get(M.needKey(w))||first).split('。')[0],pending);if(!raw)throw Error('倒放没做成：'+first);flat=M.flatten(raw,{posts:ctx.posts(),mediaDur:ctx.mediaDur});}}
        if(lost())throw Error('倒放的片段还在做，做好了再导出');
        const base={name:st.name.trim(),quality:st.quality,...opts};
        if(!opts.sound)Object.assign(base,{height:st.height,fps:st.fps,format:st.format},custom?{bitrate:Number(number.value.trim())}:{});
        const queue=[base,...versions.map(frame=>({...base,frame,name:base.name+'_'+frame.width+'x'+frame.height}))];
        function checkCurrent(){
          if(job.stopped||!ctx.isCurrent())throw Error('已经离开这一集了');
          if(ctx.current()!==doc)throw Error('时间线已改动，请重新核对导出范围。');
        }
        job.next=async()=>{
          job.id=null;job.file=null;job.early=null;
          try{
            checkCurrent();
            const opts=queue.shift(),f=opts.frame;
            const [w,h]=f?[f.width,f.height]:outSize(W,H,st.height);
            job.prefix=versions.length?'第 '+(job.files.length+1)+' / '+(versions.length+1)+' 版，':'';
            fill.style.width='0%';state.textContent=job.prefix+(opts.sound?'正在准备音频…':'正在准备文字…');
            const texts=opts.sound?[]:await textImages(flat,w,h,(i,n)=>{
              if(job.stopped)throw Error('停了');
              state.textContent=job.prefix+'正在准备文字 '+i+' / '+n;fill.style.width=Math.round(4*i/n)+'%';
            },opts);
            checkCurrent();
            job.starting=true;
            const r=await ctx.api.cut('export-start',{folder:ctx.folder,doc:flat,opts,texts});
            job.starting=false;job.id=r.id;job.file=r.file;
            if(r.cpu){job.cpu=true;during.textContent=cpuText.during;during.classList.remove('hidden');}   // 处理器编码：导出中一直说着
            state.textContent=job.prefix+'正在导出「'+r.file+'」…';
            if(job.stopped)ctx.api.cut('export-stop',{folder:ctx.folder,id:job.id}).catch(()=>{});
            if(job.early)job.event(...job.early);
          }catch(e){finish(job.stopped?'stopped':'failed',plain(e));
            // 出片前那一道拦下来的（post-guard.cjs）：问清是哪几段，在每一段后面给能走的路
            if(!job.stopped&&[heldText.raw,heldText.keep,heldText.keepAll].some(x=>plain(e).includes('「'+x+'」'))){const held=await ctx.api.cut('post-left',{folder:ctx.folder,doc:flat,opts:{sound:opts.sound,from:opts.from,to:opts.to}}).catch(()=>null);
              if(held&&held.list&&job.over&&d.open)drawHeld(held.list);}}
        };
        await job.next();
      }catch(e){finish(job.stopped?'stopped':'failed',plain(e));}};
    const drawHeld=list=>heldRows(heldBox,list,{keep:less=>ctx.api.cut('post-short',{folder:ctx.folder,less}),setRaw:ctx.setRaw,ok:()=>(ctx.current()===doc||ctx.current()===ctx.doc)&&ctx.isCurrent(),done:said=>{ctx.doc=ctx.current();state.classList.remove('bad');state.textContent=said;},
      confirm:ctx.confirmMoved&&(async segs=>{const r=await ctx.confirmMoved(segs).catch(e=>({text:plain(e),bad:true}));state.classList.toggle('bad',!!r.bad);state.textContent=r.text;ctx.doc=ctx.current();}),
      openPost:ctx.openPost&&(id=>{d.close();ctx.openPost(id);})});
    function stop(){if(!job||job.over)return;job.stopped=true;cancel.disabled=true;state.textContent='正在停…';if(job.halt)job.halt();if(job.id||job.starting)ctx.api.cut('export-stop',{folder:ctx.folder,id:job.id||''}).catch(()=>{});}
    function finish(kind,why){if(!job)return;job.over=true;job.next=null;job.early=null;
      const saved=job.files.length?' 已存到项目里：'+job.files.join('、')+'。':'';
      cancel.disabled=false;cancel.textContent='关闭';go.disabled=false;
      during.classList.add('hidden');if(job.files.length&&!job.choice.opts.sound)tellEarlier(ctx,loose,job.files);
      if(kind==='done'){fill.style.width='100%';job.file=job.files[0];state.textContent='导出好了：'+job.files.join('、')+(job.switched?' '+cpuText.switched:'')+(job.cpu?' '+cpuText.done.split('【用时】').join(took(job.seconds)):'')+(job.quiet?' '+job.quiet:'');go.textContent=job.choice.opts.sound?'打开音频':job.files.length>1?'打开主版本':'打开成片';go.dataset.open='1';go.disabled=!ctx.api.openFile;if(ctx.hasProject())ctx.toast('导出好了：'+job.file);}
      else if(kind==='stopped'){state.textContent='已停止导出。'+saved;go.textContent='重新导出';delete go.dataset.open;job.file=null;
        go.onclick=()=>{d.close();open(ctx);};}
      else{state.classList.add('bad');state.textContent='没导出来：'+(why||'不知道哪里出了错').split('【称呼】').join((ctx.viola&&ctx.viola())||'Viola')+saved;go.textContent='重新导出';delete go.dataset.open;go.onclick=()=>{d.close();open(ctx);};}}
    const job={dialog:d,over:true};jobs.set(ctx.folder,job);visible=job;
    // 主进程发来的进度
    job.event=(type,data)=>{if(!data||job.over)return;
      if(!job.id&&data.stage==='check'){if(job.starting&&!job.stopped)state.textContent=job.prefix+'正在核对素材…';return;}   // 很大的 ts 要查一会儿（clock.cjs）
      if(!job.id){if(job.starting)job.early=[type,data];return;}
      if(data.id!==job.id)return;
      if(type==='export-progress'){const p=Number.isFinite(data.percent)&&Math.round(data.percent)>0?Math.min(99,Math.round(data.percent)):null;
        if(p==null){fill.style.width='0%';state.textContent=root.CutLive?.w('exportBusy')||'正在导出';return;}
        fill.style.width=p+'%';const progressFps=job.choice.opts.sound?doc.canvas.fps:st.fps;
        state.textContent=job.prefix+(data.stage==='mux'?'正在合成':'正在导出')+'「'+(job.file||'')+'」… '+p+'%'+(data.total?'（'+M.timecode((data.done||0)/progressFps,progressFps).slice(0,8)+' / '+M.timecode(data.total/progressFps,progressFps).slice(0,8)+'）':'');}
      else if(type==='export-done'){
        if(data.cpu)job.cpu=true;if(data.switched)job.switched=true;if(Number.isFinite(data.seconds))job.seconds+=data.seconds;
        const l=data.loudness,gap=l&&Number.isFinite(l.got)?l.to-l.got:0;
        if(gap>0.5)job.quiet='声音没达到你选的 '+l.to+' LUFS，实际是 '+l.got.toFixed(1)+' LUFS，还差 '+gap.toFixed(1)+'。再调大会把响的地方压扁，所以停在这里。';
        job.files.push(data.file||job.file,...(data.more||[]).map(v=>v.file));
        if(job.files.length<=job.choice.versions.length){
          if(!job.stopped)return job.next();
          finish('stopped');
        }else finish('done');
      }else if(type==='export-stopped')finish('stopped');else if(type==='export-failed')finish('failed',data.why);
      if(job.over&&!d.isConnected&&jobs.get(ctx.folder)===job)jobs.delete(ctx.folder);};
    ctx.host.append(d);d.showModal();name.focus();name.select();
    tellLoose(ctx,loose,{doc:M.flatten(doc,{posts:ctx.posts(),mediaDur:ctx.mediaDur})});
  }
  function event(type,data,folder){jobs.get(folder)?.event(type,data);}
  let transfer=null;
  function handoff(ctx){
    if(transfer?.dialog.open)return;
    const {folder,file,hash,name}=ctx;
    const d=el('dialog','cut-dialog cut-ex');
    d.setAttribute('aria-label','导出剪辑工程');
    d.addEventListener('keydown',e=>e.stopPropagation());
    const info=el('div','cut-ex-state','当前项目路径：'+folder+'，集：'+name+(file?'。文件路径：'+file:''));
    const formats=el('div','cut-seg');
    let only=null,busy=false;
    for(const [value,label] of [[null,'两种都选'],['otio','OTIO'],['fcpxml','FCPXML']]){
      const b=el('button','',label);b.type='button';formats.append(b);
      b.onclick=()=>{only=value;for(const item of formats.children){
        item.classList.toggle('on',item===b);item.setAttribute('aria-pressed',String(item===b));
      }};
      if(value===null)b.onclick();
    }
    const note=el('div','cut-ex-warn','工程文件只引用素材和你在后期页处理好的画面，换到其他电脑打开需要重新链接。文字会单独导出为 SRT 字幕文件，不保留样式。以下内容不会保留：定格、变速、倒放、转场、关键帧、裁剪、蒙版、镜像、位置、缩放、旋转、透明度、调色、淡入淡出、纯色片段和分组。OTIO 只会在附加信息里记录音量，导入其他软件后请核对音量。');
    const status=el('div','cut-ex-state');
    status.setAttribute('role','status');status.style.userSelect='text';
    const foot=el('div','cut-ex-foot'),cancel=el('button','cut-ex-cancel','取消'),go=el('button','cut-ex-go','生成工程');
    cancel.type=go.type='button';foot.append(cancel,go);
    const heldBox=el('div','hidden');
    const loose=el('div','cut-ex-warn hidden');loose.setAttribute('role','note');loose.style.whiteSpace='pre-line';
    d.append(el('h2','','导出剪辑工程'),info,el('p','cut-ex-sum','选择工程格式，每次都会在「导出/剪辑软件工程」里新建文件夹。'),formats,note,loose,status,foot,heldBox);
    function check(){
      try{return ctx.current()?ctx.blocked():'项目或集已变化，请重新选择。';}
      catch{return '暂时核对不了保存状态，请确认已保存后再生成。';}
    }
    function finish(message){
      busy=false;status.textContent=message;go.hidden=true;cancel.disabled=false;cancel.textContent='关闭';
      for(const b of formats.children)b.disabled=true;
    }
    cancel.onclick=()=>{if(!busy)d.close();};
    d.addEventListener('cancel',e=>{if(busy)e.preventDefault();});
    d.addEventListener('close',()=>{if(transfer?.dialog===d)transfer=null;d.remove();});
    go.onclick=async()=>{
      if(!d.open||busy||go.hidden)return;
      const why=check();if(why)return finish(why);
      busy=true;cancel.disabled=go.disabled=true;
      for(const b of formats.children)b.disabled=true;
      status.textContent='正在生成剪辑工程';
      try{
        const r=await ctx.api.cut('handoff',{folder,file,hash,only});
        if(d.open)finish('已存到'+r.folder+'，包含文件：'+r.files.join('、')+'。'+r.notes);
        void tellEarlier(ctx,loose,r.files.map(f=>r.folder+'/'+f));   // 工程已经写好、话也说了：查旧的那几份要整份读素材，慢慢查，不等它
      }catch(e){const said=plain(e).split('\x1e')[0];if(!d.open)return;finish('生成失败：'+said.split('【称呼】').join((ctx.viola&&ctx.viola())||'Viola'));
        // 后期页处理过的画面换不上：和导出成片一样，在每一段后面给能走的路。改好要等时间线存好，重新打开这个框
        if(!ctx.setRaw||![heldText.raw,heldText.keep,heldText.keepAll].some(x=>said.includes('「'+x+'」')))return;
        const held=await ctx.api.cut('post-left',{folder,file,hash}).catch(()=>null);
        if(held&&held.list&&held.list.length&&d.open)heldRows(heldBox,held.list,{keep:less=>ctx.api.cut('post-short',{folder:ctx.folder,less}),setRaw:ctx.setRaw,ok:()=>ctx.here(),confirm:ctx.confirmMoved&&(async segs=>{const r=await ctx.confirmMoved(segs).catch(e=>({text:plain(e),bad:true}));status.textContent=r.text;if(!r.bad&&d.open){d.close();ctx.again(r.text);}}),openPost:ctx.openPost&&(id=>{d.close();ctx.openPost(id);}),
          done:async(said,more)=>{status.textContent=said.replace('点「重新导出」回到导出框，再点「导出」就行','再点一次「生成工程」就行');if(more)return;await ctx.flush();if(!d.open)return;d.close();ctx.again(status.textContent);}});}
    };
    const why=check();if(why)finish(why);else if(ctx.said)status.textContent=ctx.said;
    transfer={folder,dialog:d};ctx.host.append(d);d.showModal();cancel.focus();
    tellLoose(ctx,loose,{folder,file,hash});
  }
  function leave(folder){
    if(transfer?.folder===folder&&transfer.dialog.open)transfer.dialog.close();
    const job=jobs.get(folder);if(job?.dialog.open)job.dialog.close();if(visible===job)visible=null;}
  // 验收用
  function state(){const job=visible;return job?{over:!!job.over,id:job.id||null,file:job.file||null,text:job.dialog&&job.dialog.querySelector('.cut-ex-state')?job.dialog.querySelector('.cut-ex-state').textContent:''}:null;}
  root.CutExport={open,handoff,event,leave,state,outSize,cpuText,retryText,heldText};
})(window);
