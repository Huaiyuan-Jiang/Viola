// 时间线页：一个项目里某一集的剪辑，样子和用法照剪映专业版。左上素材，中间播放器，右上属性（或和Viola说话），下面时间线。
// 数据：打开时向主进程要这一集（时间线文件，或 AI 交的剪映草稿当场读成的时间线）；每改一步马上存回 时间线/<名字>.json，
// 每 1.5 秒看一眼文件和来源草稿有没有被别人（AI）改过。存的时候发现磁盘上那份已经不是自己上次读到的，不盖，问用户要哪份，另一份存进 时间线/备份/。
(function(root){
  'use strict';
  const M=root.CutModel;
  // 实时剪辑（live.js）：入口页还没写它的 <script> 时自己补一个（同源，CSP 允许）；用到它的地方都先看它在不在
  for(const [g,f] of [['CutLive','cut/live.js'],['CutStage','cut/stage.js'],['CutDelivery','cut/delivery.js']])if(!root[g]&&typeof document!=='undefined'&&document.head&&!document.querySelector('script[src="'+f+'"]')){const s=document.createElement('script');s.src=f;document.head.append(s);}
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const btn=(cls,text,title)=>{const b=el('button',cls,text);b.type='button';if(title){b.title=title;b.setAttribute('aria-label',title);}return b;};
  const svg=p=>'<svg viewBox="0 0 20 20" aria-hidden="true">'+p+'</svg>';
  const I={
    ripple:svg('<path d="M8 4v12m4-12v12M2 10h4l-2-2m2 2-2 2m14-2h-4l2-2m-2 2 2 2" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
    dissolve:svg('<g fill="none" stroke="currentColor" stroke-width="1.45" stroke-linejoin="round"><rect x="2" y="4" width="16" height="12" rx="2"/><path d="m3 5 14 10M3 15 17 5"/></g>'),
    search:svg('<circle cx="8.4" cy="8.4" r="5.4" stroke="currentColor" stroke-width="1.65" fill="none"/><path d="m12.5 12.5 4.5 4.5" stroke="currentColor" stroke-width="1.65" stroke-linecap="round"/>'),
    prevFrame:svg('<path d="M4 4v12m11-12L7 10l8 6z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    nextFrame:svg('<path d="M16 4v12M5 4l8 6-8 6z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    back:svg('<path d="M12 4.5 6.5 10l5.5 5.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    play:svg('<path d="M6.5 4.6v10.8a.6.6 0 0 0 .92.5l8.3-5.4a.6.6 0 0 0 0-1L7.42 4.1a.6.6 0 0 0-.92.5z" fill="currentColor"/>'),
    pause:svg('<rect x="5.5" y="4.5" width="3" height="11" rx="1" fill="currentColor"/><rect x="11.5" y="4.5" width="3" height="11" rx="1" fill="currentColor"/>'),
    full:svg('<path d="M4 8V4h4M16 8V4h-4M4 12v4h4M16 12v4h-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    undo:svg('<path d="M7.5 6 4 9.5 7.5 13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 9.5H12a4 4 0 0 1 0 8H9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    redo:svg('<path d="M12.5 6 16 9.5 12.5 13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M15.5 9.5H8a4 4 0 0 0 0 8h3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    split:svg('<path d="M10 3v14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><rect x="3" y="6" width="5" height="8" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.4"/><rect x="12" y="6" width="5" height="8" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.4"/>'),
    del:svg('<path d="M5 6h10M8 6V4.5h4V6M6.5 6l.7 9.5h5.6l.7-9.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'),
    trimL:svg('<path d="M7 3v14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M3 10h2" stroke="currentColor" stroke-width="1.4"/><rect x="9" y="6" width="8" height="8" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.4"/>'),
    trimR:svg('<path d="M13 3v14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M15 10h2" stroke="currentColor" stroke-width="1.4"/><rect x="3" y="6" width="8" height="8" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.4"/>'),
    detach:svg('<rect x="3" y="4" width="14" height="5" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M4 14.5h1.5l1-2 2 4 2-5 1.5 3H16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>'),
    magnet:svg('<path d="M5 4v6a5 5 0 0 0 10 0V4h-3.2v6a1.8 1.8 0 0 1-3.6 0V4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/><path d="M5 7h3.2M11.8 7H15" stroke="currentColor" stroke-width="1.4"/>'),
    snap:svg('<path d="M4 3v14M16 3v14" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/><path d="M7 10h6M10.5 7.5 13 10l-2.5 2.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'),
    zin:svg('<circle cx="9" cy="9" r="5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M13 13l3.5 3.5M7 9h4M9 7v4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    zout:svg('<circle cx="9" cy="9" r="5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M13 13l3.5 3.5M7 9h4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    pulse:svg('<path d="M2.5 10h3l2-5 3 10 2-6 1.5 1h3.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
    chat:svg('<path d="M4.5 4h11A1.5 1.5 0 0 1 17 5.5v7a1.5 1.5 0 0 1-1.5 1.5H10l-3.6 2.6a.4.4 0 0 1-.65-.32V14H4.5A1.5 1.5 0 0 1 3 12.5v-7A1.5 1.5 0 0 1 4.5 4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    keys:svg('<rect x="2.5" y="5" width="15" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5.5 8h1M9.5 8h1M13.5 8h1M6 12h8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    out:svg('<path d="M10 3v9M6.5 6.5 10 3l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 11v4.5A1.5 1.5 0 0 0 5.5 17h9a1.5 1.5 0 0 0 1.5-1.5V11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    chev:svg('<path d="M6 8l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    marker:svg('<path d="M6 3h8v10l-4 4-4-4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    text:svg('<path d="M4 5h12M10 5v11" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    link:svg('<path d="M8.5 11.5 11.5 8.5M7 9.5 5.6 10.9a2.5 2.5 0 0 0 3.5 3.5l1.4-1.4M13 10.5l1.4-1.4a2.5 2.5 0 0 0-3.5-3.5L9.5 7" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    reverse:svg('<path d="M15 6H7.5a3.5 3.5 0 0 0 0 7H14" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M9 3.5 6 6l3 2.5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" transform="translate(-1 0)"/>'),
    freeze:svg('<rect x="3" y="4" width="14" height="12" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8 7.5v5M12 7.5v5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    mirror:svg('<path d="M10 3v14" stroke="currentColor" stroke-width="1.2" stroke-dasharray="2 2"/><path d="M8 5 3 15h5zM12 5l5 10h-5z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    rotate:svg('<path d="M15.5 10a5.5 5.5 0 1 1-1.6-3.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M14.5 3v3.5H11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>')};
  // 与实时剪辑模块一样，从入口页同源加载。键位属于本机，不随项目切换。
  if(!root.CutShortcuts&&typeof document!=='undefined'&&document.head){
    const script=el('script');script.src='cut/shortcuts.js';
    script.onload=refreshKeyHints;
    script.onerror=()=>{if(R.keysBtn)R.keysBtn.title='快捷键加载失败，请重启软件。';};
    document.head.append(script);
  }
  const keyLabel=id=>root.CutShortcuts?.label(id)||'';
  function keyHint(b,id,title=b.title){
    b.dataset.cutKey=id;b.dataset.cutTitle=title;
    const key=keyLabel(id);
    b.title=key?title+'（'+key+'）':title;b.setAttribute('aria-label',b.title);
    return b;
  }
  function refreshKeyHints(){
    if(!S.built)return;
    for(const b of S.host.querySelectorAll('[data-cut-key]'))keyHint(b,b.dataset.cutKey,b.dataset.cutTitle);
    const note=S.host.querySelector('.cut-dissolve-note');
    if(note)note.textContent=dissolveNote();
  }
  function dissolveNote(){
    return '按 '+keyLabel('dissolve')+' 给最近的切点加叠化。选中转场后，可以把它用到同一条轨的其他切点。';
  }
  // 预览画质：这台电脑上记住的，读不到就原画
  const savedPq=(()=>{try{return root.CutPreview&&root.CutPreview.quality(localStorage.getItem('viola.cut.previewQuality'))||'1';}catch{return '1';}})();
  const S={pq:savedPq,full:false,pvWin:false,pvDone:'',api:null,host:null,built:false,visible:false,folder:null,eps:[],ep:null,doc:null,file:null,hash:'',stamp:'',draft:null,hist:new M.History(),sel:[],clip:[],
    gen:0,lastFull:0,magnet:true,snap:true,linked:true,conflict:null,notice:null,liveBase:null,mediaItems:null,mediaDur:new Map(),bad:new Map(),told:{},unread:false,side:'props',talkKey:'',lastPeek:0,posts:[],trans:null,postAt:0,
    lv:{off:null,file:null,cut:[],ev:[],shown:[],key:'',stage:null,hold:false,stopping:new Set(),pushed:false,busy:false,colors:null,colorKey:'',rows:new Map(),stepsDone:0},act:{items:[],keys:new Set(),seats:{},busy:false,first:true}};
  let o={},R={};
  function attach(opts){o=opts;S.api=opts.api;S.host=opts.host;
    // 开关：开了项目页顶上才出现「时间线」按钮；关着时页面上没有它的任何东西
    const apply=S.apply=on=>{S.on=on;if(o.button)o.button.classList.toggle('hidden',!on);if(!on&&S.visible&&o.back)o.back();};
    root.CutFlag.read(S.api).then(apply);root.CutFlag.watch(S.api,apply);
    if(o.button)o.button.onclick=()=>open();
    S.api.onCut&&S.api.onCut((type,data,folder)=>{if(type==='preview-copy')return copyAt(data,folder);if(type==='project-progress')return root.CutProject?.event(data,folder);if(root.CutExport)root.CutExport.event(type,data,folder);});
    document.addEventListener('keydown',keydown,true);
    // 点到选不了字的地方（时间线、按钮）：原来选着的字放掉，接着按 Ctrl+C 复制的就是片段
    S.host?.addEventListener?.('pointerdown',e=>{if(e.button===0&&pickedText()&&root.getComputedStyle?.(e.target).userSelect==='none')root.getSelection().removeAllRanges();},true);
  }
  function build(){if(S.built)return;S.built=true;const h=S.host;h.classList.add('cut');h.replaceChildren();
    // 顶栏
    const top=el('header','cut-top');
    R.back=btn('cut-back','','回到项目对话');R.back.innerHTML=I.back+'<span>返回</span>';R.back.onclick=()=>o.back();
    R.epBtn=btn('cut-ep','','换一集');R.epName=el('span','cut-ep-name');R.epBtn.append(R.epName);R.epBtn.insertAdjacentHTML('beforeend',I.chev);R.epBtn.setAttribute('aria-haspopup','menu');
    R.epMenu=el('div','cut-menu hidden');R.epMenu.setAttribute('role','menu');R.epBtn.onclick=e=>{e.stopPropagation();toggleEpMenu();};
    R.saved=el('span','cut-saved');R.saved.setAttribute('role','status');
    // 自己收起来的提醒留一个小三角在这里，点它再看一遍
    R.barMini=btn('cut-bar-mini hidden','');R.barMini.innerHTML=svg('<path d="M10 3.4 17.6 16.6H2.4Z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M10 8v4m0 2.2v.2" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>');
    R.barMini.onclick=()=>{const b=S.barFold;if(b)say(b.kind,b.text);};
    const mid=el('div','cut-top-mid');mid.append(R.epBtn,R.saved,R.barMini);
    R.keysBtn=btn('cut-tb','','快捷键');R.keysBtn.innerHTML=I.keys+'<span>快捷键</span>';R.keysBtn.onclick=()=>showKeys();
    // 和Viola的对话常驻在右栏上半，顶上不再有开关对话的按钮
    R.exportBtn=btn('cut-export','','导出成片');R.exportBtn.innerHTML=I.out+'<span>导出</span>';R.exportBtn.onclick=()=>openExport();
    // 动态：成员在做什么、为什么，这一集最近几步
    R.liveBtn=btn('cut-tb','',W0('D2'));R.liveBtn.innerHTML=I.pulse+'<span class="cut-live-btn-name"></span><i class="cut-dot live hidden"></i>';R.liveBtn.querySelector('.cut-dot').dataset.motionMask='1';   // 有人在剪的那个点：亮灭本来就是要变的
    R.liveBtn.onclick=toggleLive;
    const right=el('div','cut-top-right');
    // 「导出」旁边的小箭头菜单，每一项下面有一行用途说明
    const outRow=(name,tip)=>{const b=btn('cut-menu-row cut-out-row',name,tip);b.setAttribute('role','menuitem');b.removeAttribute('aria-label');b.dataset.sub=tip;return b;};
    const handoff=outRow('导出剪辑工程','导出 OTIO 或 FCPXML，交给其他剪辑软件继续剪');
    const openHandoff=said=>{
      const {folder,gen,ep,file,hash,doc}=S;
      if(!doc)return toast('还没选集，请先选好要导出的一集。');
      S.player.pause();
      root.CutExport.handoff({host:S.host,api:S.api,folder,file,hash,name:doc.name,said,viola:violaName,setRaw,confirmMoved,flush,again:openHandoff,later:rows=>tellOlder(folder,rows),here:()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.ep===ep,openPost:id=>root.PostUI&&root.PostUI.open(folder,id),
        current:()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&S.doc===doc&&S.file===file&&S.hash===hash,
        blocked:()=>({conflict:'两边同时有改动，请先选定要保留的版本。',cutting:'还有人在剪辑这一集，等对方完成后再生成。',unsaved:'时间线还没保存好，先保存再生成。'})[unsettled()]});
    };
    handoff.onclick=()=>openHandoff('');
    const delivery=outRow('整片自查与审片','查看已有整片自查记录、定位问题并写审片意见，不能在这里发起自查。');
    delivery.onclick=()=>{
      const {folder,gen,ep,file,hash,doc}=S;
      const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&
        S.doc===doc&&S.file===file&&S.hash===hash&&!S.conflict&&!ro()&&!saving()&&!S.liveBase&&
        !R.saved.classList.contains('bad')&&![file,ep?.id].some(k=>k&&localStorage.getItem(stashKey(folder,k)));
      if(!doc||!file||!hash||!current())return toast('请先选好一集，等时间线保存完再检查。');
      if(!root.CutDelivery)return toast('整片自查与审片还没加载好，请稍后再试。');
      S.player.pause();
      root.CutDelivery.open({host:S.host,api:S.api,folder,file,hash,current,plain,
        seek:at=>{S.player.pause();S.player.seek(at);S.tracks.setTime(at,true);focusTl();}});
    };
    const status=outRow('出片记录','查看本项目各版的导出进度和结果');
    status.onclick=async()=>{
      const {folder,gen}=S;
      status.disabled=true;
      const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen;
      try{
        const text=await S.api.cut('cut-status',{folder});
        if(current())showProgress('本项目的出片记录',text,[]);
      }catch{
        if(current())toast('出片状态未核，请重新打开出片记录。');
      }finally{status.disabled=false;}
    };
    const outNames=[handoff,delivery,status].map(b=>b.textContent).join('、');
    R.moreBtn=btn('cut-export cut-export-more','',outNames);R.moreBtn.innerHTML=I.chev;R.moreBtn.setAttribute('aria-haspopup','menu');R.moreBtn.setAttribute('aria-expanded','false');
    R.outMenu=el('div','cut-menu cut-out-menu hidden');R.outMenu.setAttribute('role','menu');R.outMenu.append(handoff,delivery,status);
    R.moreBtn.onclick=e=>{e.stopPropagation();hideTops(R.outMenu);const open=R.outMenu.classList.toggle('hidden');R.moreBtn.setAttribute('aria-expanded',String(!open));if(!open&&e.detail===0)handoff.focus();};
    R.outMenu.addEventListener('click',()=>hideTop(R.outMenu,R.moreBtn));
    const out=el('div','cut-out');out.append(R.exportBtn,R.moreBtn,R.outMenu);
    right.append(R.keysBtn,R.liveBtn,out);
    // 「文件」：打开、导出、收回小薇工程（project-ui.js）
    const file=root.CutProject?.menu(projectCtx,{icon:I.chev,others:()=>hideTops(R.fileMenu),hide:hideTop});if(file){R.fileBtn=file.button;R.fileMenu=file.list;}
    top.append(R.back,...(file?[file.box]:[]),mid,right,R.epMenu);
    // 焦点离开了下拉和它的按钮（一直按 Tab 走出去）：收起来
    h.addEventListener?.('focusin',e=>{for(const [m,b] of topMenus())if(m&&b&&!m.contains(e.target)&&!b.contains(e.target))hideTop(m,b);});
    // 提示条（AI 改了、冲突、素材找不到）
    R.bar=el('div','cut-bar hidden');R.bar.setAttribute('role','status');
    // 有成员在剪这一集时的那一条（只读、谁在剪、让它停下、跟着看）
    R.lock=el('div','cut-lock off');R.lock.setAttribute('role','status');
    // 上半截三栏
    const upper=el('div','cut-upper');
    R.lib=el('section','cut-lib');R.lib.setAttribute('aria-label','素材');
    R.view=el('section','cut-view');R.view.setAttribute('aria-label','播放器');
    R.side=el('section','cut-side');R.sideLow=el('div','cut-side-low hidden');   // 右栏下半：选中片段时的属性，或完整的成员动态
    upper.append(R.lib,el('div','cut-gap'),R.view,el('div','cut-gap'),R.side);
    // 播放器
    R.stage=el('div','cut-stage');R.canvas=el('canvas','cut-canvas');R.stage.append(R.canvas);R.stageNote=el('div','cut-stage-note hidden');R.stage.append(R.stageNote);
    const ctl=el('div','cut-ctl');R.tc=el('span','cut-tc');R.tcAll=el('span','cut-tc all');
    R.play=btn('cut-play','','播放');R.play.innerHTML=I.play;R.play.onclick=()=>S.player&&S.player.toggle();
    const frame=(dir,icon,label)=>{const b=btn('cut-icon cut-frame','',label);
      keyHint(b,dir<0?'prev':'next');b.innerHTML=icon;b.onclick=()=>{if(S.doc)step(dir);focusTl();};return b;};
    const transport=el('div','cut-transport');
    transport.append(frame(-1,I.prevFrame,'上一帧'),R.play,frame(1,I.nextFrame,'下一帧'));
    R.review=btn('cut-review','回看','选择回看范围和播放速度');R.review.onclick=reviewMenu;R.review.setAttribute('aria-haspopup','menu');
    R.full=btn('cut-icon','','全屏预览');R.full.innerHTML=I.full;R.full.onclick=()=>fullscreen();
    // 预览画质：只决定这里的预览按多少像素画，导出的成片不变；记在这台电脑上，不写进时间线
    R.pq=el('select','cut-pq');R.pq.title='预览画质：只影响预览清晰度，不影响导出成片';R.pq.setAttribute('aria-label','预览画质');
    for(const [v,t] of [['1','原画'],['1/2','1/2 画质'],['1/4','1/4 画质']]){const o=document.createElement('option');o.value=v;o.textContent=t;R.pq.append(o);}
    // 选完把焦点还给时间线（和逐帧按钮一样）：不然焦点留在下拉上，空格、Esc 这些快捷键都被当成在下拉里打字
    R.pq.value=S.pq;R.pq.onchange=()=>{setQuality(R.pq.value);focusTl();};
    // 画面尺寸那几个字点了在右栏下半看草稿参数（画布比例、帧率、底色）；属性不再常占右栏，没选片段时从这里进
    R.ratio=btn('cut-ratio','','草稿参数');R.ratio.onclick=()=>{if(S.full)setFull(false);if(S.side==='props'&&S.draftOpen&&!S.sel.length&&!S.trans){S.draftOpen=false;drawSide();return;}S.sel=[];S.trans=null;if(S.tracks)S.tracks.select([]);S.draftOpen=true;setSide('props');drawTools();};
    const tcs=el('div','cut-tcs');tcs.append(R.tc,el('span','cut-sep','/'),R.tcAll);ctl.append(tcs,transport,R.review,el('div','cut-grow'),R.ratio,R.pq,R.full);
    const ph=el('div','cut-ph');R.here=el('span','cut-here');
    R.seekSound=btn('cut-locate hidden',W0('firstSound'));
    R.seekPicture=btn('cut-locate hidden',W0('firstPicture'));
    ph.append(el('span','','播放器'),R.here,R.seekSound,R.seekPicture);
    R.avail=el('div','cut-availability hidden');R.avail.setAttribute('role','status');
    R.availTitle=el('b');R.availHint=el('span');R.availCount=el('span');R.availWork=el('span','cut-current');
    R.avail.append(R.availTitle,R.availHint,R.availCount,R.availWork);
    R.stage.append(R.avail);R.view.append(ph,R.stage,ctl);
    new ResizeObserver(()=>fitCanvas()).observe(R.stage);
    // 下半截：工具条 + 时间线
    const lower=el('section','cut-lower');lower.setAttribute('aria-label','时间线');
    const tools=el('div','cut-tools');tools.setAttribute('role','group');tools.setAttribute('aria-label','时间线工具');
    const tool=(icon,title,fn,cls,label)=>{const b=btn('cut-tool'+(cls?' '+cls:''),'',title);b.innerHTML=icon;
      if(label)b.append(el('span','cut-tool-name',label));
      b.onclick=()=>{fn();if(!document.querySelector('dialog[open]'))focusTl();};tools.append(b);return b;};
    R.tUndo=tool(I.undo,'撤销',undo);R.tRedo=tool(I.redo,'恢复',redo);tools.append(el('i','cut-tsep'));
    R.tSplit=tool(I.split,'分割',split,'','分割');R.tTrimL=tool(I.trimL,'向左裁剪',()=>trim('left'));R.tTrimR=tool(I.trimR,'向右裁剪',()=>trim('right'));R.tDel=tool(I.del,'删除',del);
    R.tRipple=tool(I.ripple,'波纹删除',rippleDelete,'cut-ripple','波纹删除');
    tools.append(el('i','cut-tsep'));R.tFreeze=tool(I.freeze,'定格',freeze);R.tReverse=tool(I.reverse,'倒放',reverse);R.tMirror=tool(I.mirror,'镜像',mirror);R.tRotate=tool(I.rotate,'顺时针转 90°',rotate);R.tDetach=tool(I.detach,'分离音频',detach);R.tMark=tool(I.marker,'添加标记',addMarker);
    tools.append(el('i','cut-tsep'));
    R.tDissolve=tool(I.dissolve,'给最近的切点加叠化',()=>dropTrans('dissolve',T(),null),'cut-dissolve','叠化');
    R.tFind=tool(I.search,'查找和替换字幕',findText,'cut-find-text','查找字幕');
    tools.append(el('div','cut-grow'));
    R.tMagnet=tool(I.magnet,'主轨磁吸',()=>{S.magnet=!S.magnet;drawTools();},'tog');R.tLink=tool(I.link,'联动：主轨挪了，挂在上面的文字和画面跟着挪',()=>{S.linked=!S.linked;drawTools();toast(S.linked?'联动：开':'联动：关');},'tog');R.tSnap=tool(I.snap,'自动吸附',()=>{S.snap=!S.snap;drawTools();},'tog');tools.append(el('i','cut-tsep'));
    R.tZoomOut=tool(I.zout,'时间线缩小',()=>zoom(1/1.4));R.zoom=el('input','cut-zoom');R.zoom.type='range';R.zoom.min='0';R.zoom.max='1000';R.zoom.setAttribute('aria-label','时间线缩放');
    R.zoom.oninput=()=>{const min=S.tracks.minPps(),max=600,v=min*Math.pow(max/min,R.zoom.value/1000);if(S.tracks.userZoom)S.tracks.userZoom(v);else S.tracks.setZoom(v);};tools.append(R.zoom);R.tZoomIn=tool(I.zin,'时间线放大',()=>zoom(1.4));
    for(const [b,id] of [[R.keysBtn,'help'],[R.exportBtn,'export'],[R.play,'play'],[R.full,'full'],
      [R.tUndo,'undo'],[R.tRedo,'redo'],[R.tSplit,'split'],[R.tTrimL,'left'],[R.tTrimR,'right'],
      [R.tDel,'del'],[R.tRipple,'ripple'],[R.tMark,'mark'],[R.tDissolve,'dissolve'],[R.tFind,'find'],
      [R.tMagnet,'magnet'],[R.tSnap,'snap'],[R.tZoomOut,'zoomOut'],[R.tZoomIn,'zoomIn']])keyHint(b,id);
    R.tl=el('div','cut-tl-host');R.marks=el('div','cut-fmarks');R.marks.dataset.motionMask='1';R.ltoast=el('div','cut-toast cut-ltoast');R.ltoast.setAttribute('role','status');lower.append(tools,R.lock,R.tl);R.tl.append(R.ltoast,R.marks);lower.classList.add('cut-lower-live');
    // 拖动改上下两半的高度（同剪映）
    R.grip=el('div','cut-grip');R.grip.setAttribute('role','separator');R.grip.title='拖动改上下大小';
    R.loading=el('div','cut-loading hidden',W0('loadingMembers'));R.loading.setAttribute('role','status');
    // 面板排布（dock.js）：上半截、下半截、左右整栏、浮着的小窗都由它摆；默认那套和原来一样
    R.dock=root.CutDock.create({panels:{lib:R.lib,view:R.view,chat:R.side,tl:lower},sideLow:R.sideLow,upper,grip:R.grip,menuHost:h,
      liveTitle:root.CutLive?root.CutLive.w('D1'):'',onShowChat:()=>{if(R.chatList)R.chatList.scrollTop=R.chatList.scrollHeight;}});
    right.prepend(R.dock.button());
    h.append(top,R.bar,R.dock.body,R.loading);
    for(const k of ['pointerdown','wheel','keydown'])h.addEventListener(k,()=>{S.follow=false;},{capture:true,passive:true});
    R.upper=upper;dragGrip();
    // 各块
    S.player=new root.CutPlayer(R.canvas,{url:playUrl,lutFolder:()=>S.folder,readLut:(rel,stamp)=>S.api.cut('lut',{folder:S.folder,rel,stamp}),warn:msg=>toast(msg,false,true),slack:frameSlack,zero:fileZero,unproxy:rel=>{if(typeof proxies.get(rel)==='string')S.api.cut('proxy',{folder:S.folder,rel,bad:true}).catch(()=>{});asked.delete(rel);proxies.set(rel,false);if(alphas.has(rel))alphaPreview(rel,true,true);if(S.player)S.player.swap(rel);},rescue:rel=>alphaPreview(rel),note:rel=>copyNote(rel,true),joint:rel=>{const c=(alphas.get(rel)||{}).copy;return c&&c.stack?c:null;},mediaDur:rel=>mediaDuration(rel),onTime:t=>{drawTime(t);S.tracks&&S.tracks.setTime(t,S.player&&S.player.playing&&'play');inspectTime();},onState:p=>{if(p&&soundPart)soundPart.stop();if(p&&S.tracks)S.tracks.byHand=false;previewPriority(p);reviewLabel();R.play.innerHTML=p?I.pause:I.play;keyHint(R.play,'play',p?'暂停':'播放');}});
    S.tracks=new root.CutTracks(R.tl,{seek:(t,drag)=>S.player.seek(snapFrame(t),drag),endScrub:()=>S.player.endScrub(),select:ids=>picked(ids),change:(d,label)=>commit(d,label),posts:()=>S.posts,selectTrans:id=>{S.sel=[];S.trans=id;S.tracks.selectTrans(id);setSide('props');drawTools();},
      move:moveSelected,marker:editMarker,visibility:trackVisibility,rename:editTrack,renameHint:W0('trackRenameHint'),
      keyTime:t=>{S.player.pause();S.player.seek(t);},
      keyMove:(id,old,target)=>{if(S.sel.length===1&&S.sel[0]===id)effect('keymove',{old,new:target});},
      context:(x,y,id,t)=>contextMenu(x,y,id,t),dropTrans:(kind,t,trackId)=>dropTrans(kind,t,trackId),
      magnet:()=>S.magnet,snapOn:()=>S.snap,mediaDur:rel=>mediaDuration(rel),strip:(rel,p)=>S.api.cut('strip',Object.assign({folder:S.folder,rel},p)),wave:rel=>S.api.cut('wave',{folder:S.folder,rel}),
      url:mediaUrl,missing:rel=>S.bad.get(rel)||null,note:rel=>copyNote(rel),dropMedia:(item,t,trackId)=>addMedia(item,t,trackId),viewed:viewMoved,zoomed:pps=>{viewMoved();const min=S.tracks.minPps();R.zoom.value=String(Math.round(1000*Math.log(pps/min)/Math.log(600/min)));},
      readonly:()=>ro(),wholeChanged:()=>{if(ro())drawLock();},laid:()=>{drawFilmMarks();refreshPins();}});
    S.tracks.scroll.addEventListener('scroll',refreshPins,{passive:true});
    // 用户自己滚轨道、拖播放头：先不跟着看（锁着时那条上有「跟着看」能再跟上）
    R.addLane=btn('ct-add-lane',W0('trackNew'),W0('trackNewHint'));
    R.addLane.onclick=()=>editTrack();
    S.tracks.corner.append(R.addLane);
    S.tracks.empty.textContent='把左边的素材拖到这里';
    S.inspector=new root.CutInspector(el('div'),{effect,demos,spreadTransition,singleKey,autoCrop,changeCanvas,pause:()=>S.player.pause(),speedRamp,
      speedShapes:()=>S.api.cut('preset',{folder:S.folder,edit:{style:'speedShapes'}}),live:d=>live(d),commit:(d,label)=>commit(d,label),magnet:()=>S.magnet,time:()=>S.player.time,posts:()=>S.posts,setRaw});
    buildLib();buildChat();R.side.append(R.chat,R.sideLow);
    // 谁在剪：顶栏右边「成员动态」那个小按钮（有人在剪时亮点），点开在右栏下半看每位一张卡；顶栏下面不再单占一整行
    if(root.CutLive)buildLivePane();
    R.dock.start();
    drawTools();
    document.addEventListener('click',e=>{for(const [m,b] of topMenus())if(m&&!m.contains(e.target)&&!b.contains(e.target))hideTop(m,b);});
  }
  function focusTl(){S.tracks&&S.tracks.scroll.focus({preventScroll:true});}
  // 素材地址带上项目的记号，主进程只认当前项目的；换项目以后旧地址读不到别的项目的同名文件
  function mediaUrl(rel){const stamp=S.imageVersions?.get(String(rel).toLowerCase());
    return 'creator-cut://m/'+M.folderKey(S.folder||'')+'/'+String(rel).split('/').map(encodeURIComponent).join('/')+(stamp?'?v='+stamp:'');}
  // 播放器的画面元素放哪一份：第一次用到某份视频就问主进程要不要换（host.cjs 的 proxy）。开了「预览用小份副本」给小份的；没开时只有颜色标签没写全的
  // 换一份补全标签的（预览颜色才和导出一样），别的一直放原片。换好以前和换不了的放原片，好了播放器换上（swap）。声音、图片、小图条、量时长照旧用原片；换项目时清掉
  // 每份视频取帧的余量（秒，和导出同一个数，主进程按素材的时间单位和帧率算，见 export.cjs 的 slackOf）：问一次记住，没问到时按 0
  // zeros：文件开头比 0 早多少秒（负数，不早的是 0），播放器拿它对上浏览器的 0 秒
  const slacks=new Map(),zeros=new Map();
  // 没量到（文件还在拷、ffprobe 一时失败）不记成 0，过 5 秒再问
  const frameSlack=rel=>fileFact('frame-slack',slacks,rel,r=>r>=0),fileZero=rel=>fileFact('file-zero',zeros,rel,r=>r<=0);
  function fileFact(op,map,rel,good){if(!rel)return 0;const v=map.get(rel);if(typeof v==='number')return v;
    if((v===undefined||v&&v.until<=Date.now())&&S.folder&&S.api){map.set(rel,null);const folder=S.folder;const later=()=>{if(folder===S.folder)map.set(rel,{until:Date.now()+5000});};
      S.api.cut(op,{folder,rel}).then(r=>{if(folder!==S.folder)return;if(typeof r!=='number'||!good(r))return later();map.set(rel,r);if(S.player)S.player.kick();},later);}
    return 0;}
  const proxies=new Map(),asked=new Map();const PROXY_EXT=/\.(mp4|mov|mkv|webm|m4v|avi|wmv|flv|ts|mts|m2ts|3gp|mpg|mpeg)$/i;
  // 带透明、浏览器放不了的层（叠在实拍上的动画、三维、抠出来的人物）：播放器说放不了就来要一份能合回透明的副本（media.cjs 的 alphaCopy），好了换上。
  // 不带透明、就是这台电脑的播放器认不了的（没有显卡解码时的 HEVC、ProRes）也走这里，转一份普通的小片，做到哪由主进程报（preview-copy）。
  // alphas 里每份记 {copy, at, busy, pct, none}：copy 是副本（没有就是 null，那一层预览里没有，导出照常），at 是上次问的时刻；pct 是普通小片做到百分之几，none 是它转不了
  const alphas=new Map(),ALPHA_AGAIN=10000;
  // bad：播放器说手上这份副本放不出来，叫主进程作废重做（一份只重做一次）；这时正在问的那次不管了
  function alphaPreview(rel,again,bad){const old=alphas.get(rel);if(old&&!bad&&(old.busy||!again&&Date.now()-old.at<ALPHA_AGAIN)||!S.folder||!S.api||!PROXY_EXT.test(rel))return;
    const mine={copy:old&&!bad?old.copy:null,at:Date.now(),busy:true,none:!!(old&&old.none&&!bad),why:old&&old.why||null};alphas.set(rel,mine);const folder=S.folder;
    const slow=setTimeout(()=>{if(mine.busy&&!mine.copy&&mine.pct==null&&folder===S.folder&&S.visible)toast(W0('alphaMaking'));},1500);
    // 读不到的（不见了、是指到外面的链接）隔 5 秒看一眼，放回来了就重新放原片
    const back=()=>setTimeout(()=>{if(folder!==S.folder||alphas.get(rel)!==mine)return;S.api.cut('media-size',{folder,rel}).then(v=>{if(folder!==S.folder||alphas.get(rel)!==mine)return;if(!v)return back();alphas.delete(rel);if(S.player)S.player.swap(rel);if(S.tracks)S.tracks.notes();},back);},5000);
    const got=r=>{clearTimeout(slow);if(folder!==S.folder||alphas.get(rel)!==mine)return;const copy=r&&typeof r.url==='string'?r:null,changed=(copy&&copy.url)!==(mine.copy&&mine.copy.url);
      mine.busy=false;mine.copy=copy;mine.none=!!(r&&r.clear&&r.plain);mine.why=r&&r.why||null;if(changed&&S.player)S.player.swap(rel);if(S.player)S.player.kick();if(S.tracks)S.tracks.notes();if(mine.why)back();
      if(r&&r.clear&&!r.plain&&S.visible&&(!old||bad))toast(root.CutLive?root.CutLive.w('alphaNone',{名字:String(rel).split('/').pop()}):'');};
    S.api.cut('alpha-copy',{folder,rel,bad:bad===true}).then(got,()=>got(null));}
  // 时间线上已经没有的素材，正在转的小片停掉；再放回来（撤销）就重新要
  function dropCopies(d){let gone=false;const used=new Set(d?d.tracks.flatMap(t=>t.clips.map(c=>c.media)).filter(Boolean):[]);for(const [rel,m] of alphas)if(m.busy&&m.pct!=null&&!used.has(rel)){alphas.delete(rel);gone=true;}
    if(gone&&S.api)S.api.cut('preview-keep',{folder:S.folder,rels:[...used]}).catch(()=>{});}
  // 普通小片做到哪：片段角标、播放器中间写出来（big 是播放器那句）
  function copyAt(d,folder){const m=d&&alphas.get(d.rel);if(folder!==S.folder||!m||!m.busy)return;const first=m.pct==null;m.pct=d.percent;m.pace=root.CutLive.pace(m.pace,d.percent,Date.now());if(S.player)S.player.kick();if(first&&S.tracks)S.tracks.notes();}
  function copyNote(rel,big){const m=alphas.get(rel);if(!m||m.copy)return null;return m.busy&&m.pct!=null?big?root.CutLive.w(m.pace&&m.pace.left!=null?m.pace.left<60?'copyMakingSoon':'copyMakingLeft':'copyMakingBig',{几:m.pct,分:m.pace&&m.pace.left!=null?Math.ceil(m.pace.left/60):''}):W0('copyMaking'):m.none?W0((m.why==='gone'?'mediaGone':m.why==='link'?'mediaLink':'copyNone')+(big?'Big':'')):null;}
  function playUrl(rel,kind){const a=kind==='video'&&alphas.get(rel);
    if(a&&a.copy)return a.copy.url;
    if(kind!=='video'||!PROXY_EXT.test(rel))return mediaUrl(rel);const v=proxies.get(rel);if(typeof v==='string')return v;
    if(v===undefined&&S.folder&&S.api){proxies.set(rel,false);const folder=S.folder,mine={};asked.set(rel,mine);
      S.api.cut('proxy',{folder,rel}).then(r=>{if(folder!==S.folder||asked.get(rel)!==mine)return;asked.delete(rel);if(!r||typeof r.url!=='string')return;proxies.set(rel,r.url);if(S.player&&S.player.swap)S.player.swap(rel,true);},()=>{});}
    return mediaUrl(rel);}
  function snapFrame(t){const f=S.doc?S.doc.canvas.fps:30;return Math.round(t*f)/f;}
  function dragGrip(){R.grip.addEventListener('pointerdown',e=>{const y0=e.clientY,h0=R.upper.getBoundingClientRect().height;R.grip.setPointerCapture(e.pointerId);
    const mv=ev=>{const total=S.host.getBoundingClientRect().height;R.upper.style.height=Math.max(220,Math.min(total-200,h0+ev.clientY-y0))+'px';};
    const up=()=>{R.grip.removeEventListener('pointermove',mv);R.grip.removeEventListener('pointerup',up);};R.grip.addEventListener('pointermove',mv);R.grip.addEventListener('pointerup',up);});}
  function fitCanvas(){if(!S.doc||!R.stage)return;const b=R.stage.getBoundingClientRect(),W=S.doc.canvas.width,H=S.doc.canvas.height;if(!b.width||!b.height)return;
    const k=Math.min(b.width/W,b.height/H),w=Math.max(1,Math.floor(W*k)),h=Math.max(1,Math.floor(H*k)),dpr=window.devicePixelRatio||1;
    R.canvas.style.width=w+'px';R.canvas.style.height=h+'px';const [cw,ch]=root.CutPreview?root.CutPreview.backing(w,h,dpr,S.pq):[Math.round(w*dpr),Math.round(h*dpr)];if(R.canvas.width!==cw||R.canvas.height!==ch){R.canvas.width=cw;R.canvas.height=ch;}S.player&&S.player.kick();}
  function drawTime(t){if(!S.doc)return;const s=M.timecode(t,S.doc.canvas.fps);if(s!==S.tcShown){S.tcShown=s;const n=R.tc.firstChild;if(n&&n.nodeType===3&&n===R.tc.lastChild)n.data=s;else R.tc.textContent=s;}
    if(S.previewHeld&&!S.player?.pendingDoc)drawPreview();else drawHere(t);}
  function drawHere(t){
    if(!R.here||!S.doc)return;
    const showing=S.player?.pendingDoc?S.player.src:S.doc;
    if(S.availDoc===showing&&!S.availability.video&&S.availability.text)return;
    if(!ro()){setText(R.here,'');R.here.title='';return;}
    t=S.player?.displayTime?.(t)??t;
    const names=[];
    for(const tr of showing.tracks){
      if(tr.hidden)continue;
      const c=M.clipAt(tr,t);if(!c||c.hidden)continue;
      const label=c.shot||c.text||c.media?.split(/[\\/]/).pop();
      if(label)names.push(label);
    }
    const s=names.join(' · ')||(S.availability?.video?W0('noPicture'):'');if(s!==R.here.textContent){R.here.textContent=s;R.here.title=s;}
  }
  // 首段画面可能比配音晚几分钟才来。只按这一集的时间线提示，不用总时长猜进度。
  function drawPreview(){
    if(!R.avail||!S.doc||!root.CutLive)return;
    // 成员删掉最后一段时，空时间线的提示也要等当前镜头播完。
    S.previewHeld=!!S.player?.pendingDoc;
    if(S.previewHeld){R.avail.classList.add('hidden');drawHere(S.player.time);return;}
    const C=root.CutLive,L=S.lv,watching=ro()||isPreparing();
    if(S.availDoc!==S.doc){S.availDoc=S.doc;S.availability=C.availability(S.doc);}
    const a=S.availability;
    const counts=C.w('clipCounts',{画面:a.video,声音:a.audio,字幕:a.text});
    const first=a.first;
    const jump=(button,pos,show)=>{
      button.classList.toggle('hidden',!show);
      if(show){
        button.title=counts+' · '+M.timecode(pos.at,S.doc.canvas.fps);
        button.onclick=()=>{jumpTo(pos);focusTl();};
      }
    };
    jump(R.seekSound,first.audio,!!first.audio&&(watching||!a.video));
    jump(R.seekPicture,first.video,!!first.video&&(watching||first.video.at>0));
    // 首条声音落在看不见的轨道时只滚一次，之后不抢用户的滚动位置。
    if(watching&&first.audio&&!L.revealed&&S.follow){
      L.revealed=true;S.tracks.reveal(first.audio.at,first.audio.track);
    }
    let title='',hint='';
    if(!a.video){
      if(a.text){title=C.w(a.audio?'soundAndText':'onlyText');hint=C.w(a.audio?'soundAndTextHint':'onlyText');}
      else if(a.audio){title=C.w('soundTitle');hint=C.w('soundHint');}
      else if(a.muted)title=C.w('audioMuted');
      else if(!a.total&&watching){title=C.w('preparingTitle');hint=C.w('preparingHint');}
      else if(!a.total&&L.ended){title=C.w('emptyTitle');hint=C.w('emptyHint');}
    }
    if(title&&a.text){R.here.title=hint;setText(R.here,title);}
    else drawHere(S.player?.time||0);
    // 文字本身也是预览内容，不在它上面盖提示。
    R.avail.classList.toggle('hidden',!title||!!a.text);
    if(!title||a.text)return;
    setText(R.availTitle,title);setText(R.availHint,hint);setText(R.availCount,a.total?counts:'');
    const active=[...L.rows.values()].find(r=>!r.goneAt);
    setText(R.availWork,watching&&active?active.doing.textContent:'');
  }
  function isPreparing(){
    const rows=seatRows()||[];
    return rows.some(s=>s?.job!=null&&s.seat!=='owner'&&
      (S.lv.ev.some(e=>e.seat===s.seat&&root.CutLive.sameJob(e,s)&&e.op==='note')||
       !S.file&&/剪辑|剪片|时间线|剪视频|剪这一集/.test(s.doing||'')));
  }
  // ---- 打开、换集 ----
  async function open(id){
    const folder=o.folder();if(!folder||!S.on)return;build();
    if(S.folder!==folder&&forget(folder)===false)return;
    const visit=S.visit={};S.follow=true;
    S.host.classList.add('cut-opening');R.loading.classList.remove('hidden');
    try{
    o.show();S.visible=true;S.player?.resume?.();S.tracks?.remeasure?.();
    if(R.dropTarget)root.Drop.cutTarget(R.dropTarget);
    pulse(true);fitCanvas();if(!(S.player&&S.player.audio))setTimeout(()=>{const warm=()=>{if(S.player&&!S.player.playing)S.player.warmAudio();rehearse();};if(root.requestIdleCallback)root.requestIdleCallback(warm,{timeout:6000});else warm();},2000);   // 声音通路第一次建要停 450 毫秒：页面打开两秒后趁空闲建好，不占打开那一下，也不留给第一次放
    const original=S.doc,gen=++S.gen, active=()=>visit===S.visit&&S.visible&&S.folder===folder&&o.folder()===folder;
    try{const r=await S.api.cut('episodes',{folder});if(!active()||gen!==S.gen)return;S.eps=episodes(r.items);}
    catch(e){if(!active()||gen!==S.gen)return;S.eps=episodes();say('bad','读不到这个项目里有哪几集：'+plain(e));}
    drawEpMenu();
    // 整页重载过（S.ep 没了）：回到上次看的那一集，不是按文件名排第一的那集
    const kept=readStash(VIEW),last=kept?.folder===folder&&S.eps.find(x=>x.id===kept.id||kept.eid&&x.episode_id===kept.eid);
    const want=id||(S.ep&&S.eps.some(x=>x.id===S.ep.id)&&S.ep.id)||(last||S.eps.find(x=>!x.backup)||S.eps[0]||{}).id;
    if(original!==S.doc||S.liveBase)return;
    if(want)await load(want);
    else{await flush();if(!active()||gen!==S.gen||original!==S.doc||blockedLeave())return;showEmpty();}
    if(!active())return;
    if(S.file&&S.doc)await liveNow();
    if(!active())return;
    loadMedia();drawLivePane();drawChat(true);S.postKey='';loadPosts(true);
    }finally{
      if(S.visit===visit){S.host.classList.remove('cut-opening');R.loading.classList.add('hidden');if(S.visible)S.viewEp=S.ep;}
    }
  }
  // 项目里Viola叫什么就写什么（页里和它说话那一栏也是这个名字）
  const violaName=()=>(o.talk&&o.talk.viola&&o.talk.viola())||'Viola';
  // 入口叫「剪辑」，里面一份叫「一集」
  function beginEpisode(ep,r={}){
    settle();clearTimeout(S.retry);S.ep=ep;ep.episode_id=r.doc?.episode_id||null;S.file=r.file||null;S.hash=r.hash||'';S.stamp=r.stamp;S.draft=r.draft;
    S.hist.clear();S.sel=[];S.trans=null;S.liveBase=null;S.failed=false;S.conflict=null;clearBar();S.askedMoved='';S.askedShort='';
  }
  function blank(name){
    liveReset();beginEpisode({id:null,kind:'new',name});
    S.ep.episode_id=root.crypto?.randomUUID?.()||M.uid('ep')+M.uid();
    setDoc({...M.emptyDoc(name),episode_id:S.ep.episode_id},true);
    R.epName.textContent=name+'（还没存）';drawSaved();return S.ep;
  }
  function showEmpty(){
    blank('第1集');
    say('info cut-empty-tip','这个项目里还没有剪映草稿，也还没剪过哪一集。可以在右上角让'+violaName()+'做一版，或者把左边的素材拖到下面自己剪。',[['新建空的一集',()=>newEmpty()],[W0('tableEntry'),newFromTable]]);
    offerStash([newKey(S.ep)]);filmOnly();}
  // 项目里有做好的成片、却一集时间线都没有（成员直接把片子放进了 导出/）：不给一集空的让人扑空。
  // 说清楚这条成片不是在时间线上剪出来的，给两条路：告诉Viola怎么改（焦点落到右边的对话框、带上成片的名字），或者把成片放进时间线自己改（一步建好一集、把成片放上主轨）
  async function filmOnly(){const folder=S.folder;let items=S.mediaItems;if(!items){try{items=await S.api.cut('media',{folder});}catch{return;}}
    if(folder!==S.folder||S.file||!S.ep||S.ep.kind!=='new'||S.hist.past.length||!Array.isArray(items))return;
    const films=items.filter(i=>i&&i.kind==='video'&&/^(导出|成片)\//.test(String(i.rel||''))).sort((a,b)=>(b.mtime||0)-(a.mtime||0));if(!films.length)return;
    const f=films[0],name=String(f.rel).split('/').pop();
    say('info cut-empty-tip','「'+name+'」是'+violaName()+'直接做好的成片，不是在时间线上剪出来的，这里没有可以改的片段。',[['告诉'+violaName()+'怎么改',()=>tellViola(name)],['把成片放进时间线自己改',()=>filmToTimeline(f)]]);}
  function tellViola(name){clearBar();if(!R.chatInput)return;if(R.dock&&R.dock.hidden('chat'))R.dock.show('chat');const pre='关于成片「'+name+'」：';if(!R.chatInput.value.startsWith(pre))R.chatInput.value=pre+R.chatInput.value;
    if(R.chatInput.focus)R.chatInput.focus();try{R.chatInput.setSelectionRange(R.chatInput.value.length,R.chatInput.value.length);}catch{}if(R.chatSendState)R.chatSendState();}
  async function filmToTimeline(f){const before=S.doc;await flush();if(S.doc!==before||blockedLeave()||S.conflict)return;const stem=String(f.rel).split('/').pop().replace(/\.[^.]+$/,'')||nextName();
    const ep=blank(stem);await addMedia({rel:f.rel,kind:'video'},0,null);if(S.ep!==ep)return;
    // 画布照成片的大小（竖屏成片放进默认的横屏画布会两边黑边）
    const m=S.doc&&S.doc.media[f.rel];if(m&&m.width>0&&m.height>0&&(m.width!==S.doc.canvas.width||m.height!==S.doc.canvas.height)){const d=M.clone(S.doc);d.canvas.width=m.width;d.canvas.height=m.height;commit(d,'画布照成片改成 '+m.width+' × '+m.height);}
    await save();if(S.ep===ep&&S.file)await refreshEps();}
  async function newEmpty(){const before=S.doc;await flush();if(S.doc!==before||blockedLeave()||S.conflict)return;blank(nextName());await save();}
  async function newFromTable(){
    const {folder,ep,doc,visit}=S;
    const current=()=>S.visible&&folder===S.folder&&folder===o.folder()&&ep===S.ep&&doc===S.doc&&visit===S.visit;
    const blocked=()=>S.conflict||S.liveBase||saving()||R.saved.classList.contains('bad')||
      copiesFor(ep,[S.file,ep?.id,newKey(ep)]).length;
    await flush();
    if(!current()||S.host.querySelector('.cut-plan-dialog[open]'))return;
    if(ro())return nudge();
    if(blocked())return toast('时间线还没保存好，先保存再生成。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-track-fx cut-plan-dialog'),title=W0('tableTitle');
    d.setAttribute('aria-label',title);d.append(el('h2','',title),el('p','ci-note',W0('tableHint')));
    const field=(id,tag)=>{
      const row=el('label','cut-track-row'),control=el(tag,'ci-text');
      row.append(el('span','',W0(id)),control);d.append(row);return control;
    };
    const name=field('tableName','input'),pick=field('tableChoose','select'),path=field('tablePath','input');
    name.value=nextName();path.maxLength=512;
    const empty=el('option','',W0('tableChoose'));empty.value='';pick.append(empty);
    const note=el('p','ci-note'),bar=el('div','cut-effect-actions');
    const cancel=btn('ci-btn',W0('tableCancel')),ok=btn('cut-dialog-btn',W0('tableCheck'));
    note.setAttribute('role','status');bar.append(cancel,ok);d.append(note,bar);
    const send=(action,extra={})=>S.api.cut('preset',{folder,edit:{style:'newFromTable',action,...extra}});
    let digest='',busy=false;
    function reset(msg=''){
      digest='';note.textContent=msg;ok.textContent=W0('tableCheck');
      ok.disabled=busy||!name.value.trim()||!path.value.trim();
    }
    name.oninput=()=>reset();
    path.oninput=()=>{pick.value=path.value;reset();};
    pick.onchange=()=>{path.value=pick.value;reset();};
    cancel.onclick=()=>d.close();
    d.addEventListener('cancel',e=>{if(cancel.disabled)e.preventDefault();});
    d.addEventListener('close',()=>d.remove());
    ok.onclick=async()=>{
      if(busy||ok.disabled)return;
      if(!current()||blocked()||ro())return reset(W0('tableChanged'));
      const action=digest?'create':'check';
      busy=true;cancel.disabled=action==='create';ok.disabled=path.disabled=pick.disabled=name.disabled=true;
      note.textContent='…';
      try{
        const r=await send(action,{name:name.value.trim(),rel:path.value.trim(),digest});
        if(!d.open)return;
        if(!current()||blocked()||ro())return reset(W0('tableChanged'));
        if(r?.message||r?.error)return reset(r.message||W0(r.error));
        if(action==='create'&&r?.file){d.close();clearBar();return open(r.file);}
        if(action!=='check'||!r?.digest)return reset(W0('tableChanged'));
        digest=r.digest;ok.textContent=W0('tableCreate');
        note.textContent=r.count+' 段 · '+M.timecode(r.duration,r.canvas.fps)+' · '+r.names.join('、')+(r.count>r.names.length?'…':'');
      }catch(e){reset(plain(e));}
      finally{busy=false;cancel.disabled=path.disabled=pick.disabled=name.disabled=false;
        ok.disabled=!name.value.trim()||!path.value.trim();}
    };
    reset();S.host.append(d);d.showModal();name.select();
    try{
      const r=await send('list');
      if(!d.open||!current())return;
      for(const rel of r?.tables||[]){const item=el('option','',rel);item.value=rel;pick.append(item);}
      if(r?.tables?.length===1&&!path.value&&!busy){pick.value=r.tables[0];pick.onchange();}
    }catch(e){if(d.open&&!busy&&!path.value)reset(plain(e));}
  }
  function nextName(){let i=S.eps.length+1;while(S.eps.some(e=>e.name==='第'+i+'集'))i++;return '第'+i+'集';}
  async function load(id){
    const folder=S.folder,g=++S.gen;
    await flush();if(g!==S.gen||folder!==S.folder||blockedLeave())return;
    const before=S.doc,current=()=>g===S.gen&&folder===S.folder&&before===S.doc&&!blockedLeave();
    const temp=S.eps.find(x=>x.id===id&&x.kind==='new');
    if(temp){
      const ep=blank(temp.name);ep.id=id;ep.episode_id=temp.episode_id||ep.episode_id;
      offerStash([temp.stash||id]);return;
    }
    let r;try{r=await S.api.cut('open',{folder,id});}catch(e){if(current())say('bad','这一集打不开：'+plain(e));return;}
    if(!current())return;
    const prevFile=S.file,sameLive=!!(r.file&&S.lv.file===r.file&&prevFile===r.file);
    let lr=null;
    if(r.file&&!sameLive&&root.CutLive){
      const rows=seatRows(),jobs=rows?Object.fromEntries(rows.filter(s=>s&&s.seat).map(s=>[s.seat,s.job==null?null:s.job])):null;
      try{lr=await S.api.cut('live',{folder,file:r.file,offset:null,jobs});}catch{lr=null;}
      if(!current())return;
    }
    keepView();
    beginEpisode(Object.assign({id,name:r.doc.name,kind:r.file?'file':'draft'},S.eps.find(x=>x.id===id)),r);
    if(!sameLive)liveReset();
    let preCut=[];
    if(r.file&&!sameLive&&lr&&Array.isArray(lr.cutting)){
      const L=S.lv;L.file=r.file;L.off=null;L.ev=(lr.events||[]).slice(-400);
      preCut=lr.cutting.map(c=>Object.assign({},c,{title:titleOf(c.seat,c.title)}));
      const wrows=seatRows()||[];
      L.key=preCut.map(c=>{const sr=wrows.find(s=>s&&s.seat===c.seat);return c.seat+':'+c.job+':'+c.title+':'+(sr&&sr.code)+':'+((sr&&sr.waiting_on)||[]).join(',');}).join('|');
      if(preCut.length){L.cut=preCut;L.hold=true;L.jobs=new Map();L.ends=new Map();L.ended='';for(const c of preCut)if(c.job!=null)L.jobs.set(c.seat,c.job);rememberCutEnds(seatRows());}
    }
    const view=keptView();
    setDoc(r.doc,true,!!view?.pps);S.player.seek(0);if(preCut.length){lockStart();drawLock();}else if(!view?.pps)S.tracks.fit();   // 只在整条一屏时看过的那一集没记下比例，照样要铺
    S.tracks.restore?.(view||{top:0});   // 没记过的那一集从头
    S.viewEp=S.ep;
    R.epName.textContent=S.doc.name;drawSaved();
    const notes=[];if(r.outside&&r.outside.length)notes.push(r.outside.length+' 个素材在项目文件夹外面，播不了，也导不出来。把它们复制进项目文件夹再打开这一集就好');
    if(r.skipped&&r.skipped.length)notes.push('剪映草稿里的'+r.skipped.map(s=>s.what).join('、')+'这里还不支持，没带过来，画面可能和成片有出入');
    // 文件里写错的曲线（成员直接改文件时写错的）：那几处没用上，照实说一句
    if(r.problems&&r.problems.length&&root.CutLive&&root.CutLive.WORDS.H1)notes.push(root.CutLive.w('H1',{处数:r.problems.length,第一处:r.problems[0]}).replace(/[。.]$/,''));
    if(notes.length)say('warn',notes.join('。')+'。');
    if(r.draft&&r.draft.changed&&r.file&&!(S.doc.source&&S.doc.source.ignored===r.draft.fingerprint))draftChanged(r.draft);
    offerStash([r.file,id]);
    makeReversed();
  }
  // 时间线看到哪了，只记最后看的那一集（换一集从头）。记在本机存储：回对话久了整页会重载。viewEp：位置已经摆好、可以记的那一集
  const VIEW='cut-view';
  function keepView(){clearTimeout(S.viewTimer);const v=S.visible&&S.ep&&S.viewEp===S.ep&&S.tracks?.view?.();if(!v)return;
    const old=v.whole?keptView():null;   // 整条一屏时横向和比例是软件定的，留用户原来的
    try{localStorage.setItem(VIEW,JSON.stringify({folder:S.folder,id:S.ep.id,eid:S.ep.episode_id,pps:v.whole?old?.pps:v.pps,left:v.whole?old?.left:v.left,top:v.top}));}catch{}}
  function viewMoved(){clearTimeout(S.viewTimer);S.viewTimer=setTimeout(keepView,150);}
  function keptView(){const v=readStash(VIEW),ep=S.ep;return v&&v.folder===S.folder&&(v.eid&&ep.episode_id?v.eid===ep.episode_id:v.id===ep.id)?v:null;}
  // 每次打开或恢复一集都单独计数。n 是最新一笔，saved 是写进项目或项目备份的进度，local 是临时副本的进度。
  const stashKey=(folder,k)=>'cut-unsaved|'+folder+'|'+k;
  const newKey=ep=>ep?.kind==='new'&&!ep.id&&ep.name?'new|'+ep.name:null;
  const episodeKey=ep=>ep?.episode_id?'episode|'+ep.episode_id:null;
  const copyId=v=>v&&(v.id||v.at);
  const writer=()=>root.crypto?.randomUUID?.()||M.uid('edit')+M.uid();
  function copiesFor(ep,keys){
    const ids=new Set(keys.filter(Boolean).map(k=>stashKey(S.folder,k)));
    if(ep?.episode_id){
      const prefix=stashKey(S.folder,episodeKey(ep));
      try{for(let i=0;i<localStorage.length;i++){
        const k=localStorage.key(i);if(k===prefix||k?.startsWith(prefix+'|'))ids.add(k);
      }}catch{}
    }
    return [...ids].map(k=>({k,v:readStash(k)})).filter(({v})=>v?.doc&&(!S.file||v.doc.episode_id===S.doc.episode_id))
      .sort((a,b)=>b.v.at-a.v.at);
  }
  function readStash(id){try{return JSON.parse(localStorage.getItem(id));}catch{return null;}}
  function beginWrite(){
    const ep=S.ep||(S.ep={kind:'new',name:S.doc.name}),folder=S.folder;
    const w=ep.write||(ep.write={id:writer(),saved:0,local:0,keys:new Set()});
    if(ep.episode_id){S.doc.episode_id=ep.episode_id;w.keys.add(stashKey(folder,episodeKey(ep)+'|'+w.id));}
    else for(const k of [S.file,ep.id,newKey(ep)])if(k)w.keys.add(stashKey(folder,k));
    const n=w.n=S.doc.revision=S.maxRev=Math.max(S.maxRev||0,S.doc.revision||0)+1;
    const doc=w.doc={...S.doc,last_edit:{id:w.id,n}},current=()=>ep===S.ep&&ep.write===w&&n===w.n;
    const text=M.docText(doc);stash(w,text);
    return {folder,ep,w,n,doc,current,text};
  }
  // 先把本次提交的原文放进本机存储，项目盘没回话时页面也可能崩溃。复用即将送去保存的原文。
  function stash(w,text){
    const old=[...w.keys].map(readStash).find(Boolean),previous=copyId(old)===w.id?old.previous:old||undefined;
    try{
      const value=JSON.stringify({at:Date.now(),id:w.id,n:w.n,previous}).slice(0,-1)+',"doc":'+text+'}';
      for(const id of w.keys)localStorage.setItem(id,value);
      w.local=w.n;
    }catch{}
  }
  function unstash(keys,id,n){
    for(const k of keys){const v=readStash(k);if(!v||copyId(v)!==id||v.n>n)continue;
      try{if(v.previous)localStorage.setItem(k,JSON.stringify(v.previous));else localStorage.removeItem(k);}catch{}}
  }
  function written(w,n){
    w.saved=Math.max(w.saved,n);
    if(w.saved>=w.n){
      unstash(w.keys,w.id,w.saved);w.keys.clear();w.doc=null;
      if(w.source){const {k,id,n}=w.source;unstash([k],id,n);w.source=null;}
    }
  }
  function blockedLeave(ask=false){
    if(saving()||S.liveBase)return true;
    const w=S.ep?.write;if(!w||w.n<=Math.max(w.saved,w.local))return false;
    if(ask&&root.confirm('项目保存和临时备份都失败，确定放弃未保存的改动并退出吗？'))return false;
    protectEdit(w);return true;
  }
  async function prepareQuit(ask=true){
    if(S.liveBase&&!ro())commit(S.doc);
    await flush();return !blockedLeave(ask);
  }
  root.addEventListener?.('beforeunload',e=>{if(blockedLeave(true)){e.preventDefault();e.returnValue=false;}});
  function protectEdit(w){
    const {folder,ep}=S,{doc,n}=w,same=()=>ep===S.ep&&w===ep.write&&w.n===n&&w.saved<n;
    const copy=()=>{
      if(!same())return;
      if(S.conflict)return keepMine();
      return track(S.api.cut('backup',{folder,doc,why:'没存上的改动'}).then(b=>{
        written(w,n);if(ep===S.ep&&w.n===n){clearTimeout(S.retry);say('warn','「'+doc.name+'」没存上的改动另存在「'+b.file+'」。');}
      },e=>{if(same())toast(plain(e));}));
    };
    say('bad','项目保存和临时备份都失败，关闭软件会丢失未保存的改动。',[['再试一次',()=>{if(same())return ro()?copy():save();}],['另存一份',copy]]);
  }
  function offerStash(keys,index=0){
    const ep=S.ep,saved=S.doc.last_edit;
    // 各窗口独立编号。只清理同一窗口已经写成的笔数，别的窗口即使编号小也要保留。
    const copies=copiesFor(ep,keys).filter(({k,v})=>{
      if(!S.file||saved?.id!==copyId(v)||!(v.n<=saved.n))return true;
      unstash([k],copyId(v),v.n);return false;
    });
    if(!copies.length)return;
    const {k,v}=copies[index%copies.length],d=M.normalize(v.doc).doc,id=copyId(v),when=new Date(v.at),p=n=>String(n).padStart(2,'0');
    const valid=()=>{const now=readStash(k);return S.ep===ep&&copyId(now)===id&&v.n===now?.n;};
    const discard=()=>unstash([k],id,v.n);
    say('warn','这一集上次有改动没存上（'+(when.getMonth()+1)+'月'+when.getDate()+'日 '+p(when.getHours())+':'+p(when.getMinutes())+'），还记在软件里。',[['恢复这些改动',()=>{
      if(ro())return nudge();if(!valid()||blockedLeave())return;
      clearBar();ep.write={id:writer(),saved:0,local:0,keys:new Set(),source:{k,id,n:v.n}};
      if(sameContent(d,S.doc))return save();commit(d,'恢复了上次没存上的改动',true);   // 那一份当时已经联动过，再拿硬盘上的旧版联动会把刚写的字幕删掉
    }],...(copies.length>1?[['查看下一份（'+(index%copies.length+1)+'/'+copies.length+'）',()=>offerStash(keys,index+1)]]:[]),
    ['不要了',()=>{if(valid()){clearBar();discard();if(ep.kind==='new'){ep.id=null;refreshEps();}offerStash(keys);}}]]);}
  // 每一步已经排队，离开前只认最后一次写成的回执。
  function settle(){const c=S.conflict;
    if(c?.mineFile)toast('「'+S.doc.name+'」两边都改了你还没选，你那一份存在「'+c.mineFile+'」');
  }

  function setDoc(d,reset,keepPlace){if(reset){S.player.pause();S.reviewIn=S.reviewOut=null;if(S.menu)closeMenu();}S.doc=M.keep(d);S.maxRev=Math.max(S.maxRev||0,d&&d.revision||0);dropCopies(d);S.player.setDoc(d);S.tracks.setDoc(d,reset?null:{patch:true});reviewBounds();fitCanvas();R.tcAll.textContent=M.timecode(M.duration(d),d.canvas.fps);
    R.ratio.textContent=d.canvas.width+'×'+d.canvas.height;drawSide();drawTools();if(reset&&!keepPlace)S.tracks.fit();drawPreview();}
  // ---- 改动：live 只换样子；commit 记一步撤销、马上存盘 ----
  function live(d){if(ro()){nudge();return;}if(!S.liveBase)S.liveBase=S.doc;S.doc=M.keep(d);S.player.setDoc(d);S.tracks.setDoc(d,{patch:true});}
  function sameContent(a,b){const k=x=>M.docText(Object.assign({},x,{revision:0,updated_at:'',updated_by:'',changes:[],last_edit:undefined,episode_id:undefined}));return k(a)===k(b);}
  function commit(d,label,alreadyLinked=false){if(ro()){nudge();if(S.liveBase){const b=S.liveBase;S.liveBase=null;setDoc(b);}return;}
    if(!d||d===S.doc&&!S.liveBase)return;const before=S.liveBase||S.doc;S.liveBase=null;
    // 主轨联动：主轨磁吸和联动都开着时，主轨前后挪了，挂在上面的文字、叠加画面、音频跟着挪（同剪映）
    let gone=[];if(!alreadyLinked&&S.magnet&&S.linked){const r=M.link(before,d);if(r.removed){label=(label||'改了时间线')+'，挂在上面的 '+r.removed+' 个片段一起删了';
      gone=before.tracks.flatMap(t=>t.clips.filter(c=>M.find(d,c.id)&&!M.find(r.doc,c.id)).map(clip=>({kind:t.kind,clip})));}d=r.doc;}
    // 真有变化才记一步、存盘：比整份文档（只去掉第几版、谁什么时候改的、改动记录这几项），这一集「用原片」、草稿「先不换」这类不在轨道上的改动也算
    if(sameContent(before,d)){setDoc(d);return;}
    keepRaw(before,d);
    R.view?.querySelector('.cut-toast.back')?.classList.remove('on');   // 又做了一步：上一句旁边的撤销撤的就不是那一步了，收起来
    S.hist.push(before,label);d=stampChange(d,label);setDoc(d);drawChatHint();if(S.conflict)keepMine();else save();fillReversed();
    // 这一步刚把一处转场盖住了（在上面放了一段满屏的画面，或在盖着的地方加转场）：当场说，不等导出来才发现没有转场
    const now=M.coveredSeams(d);if(now.length)seamHidden(M.coveredSeams(before),now);
    tellGone(before,gone);}
  // 删主轨时跟着删掉的（gone，不是用户自己选中的）里，有一条声音从头铺到尾（多半是背景音乐）：当场说删了什么，旁边放撤销
  function tellGone(before,gone){const W=root.CutLive&&root.CutLive.w,m=before.tracks.find(t=>t.main)?.clips||[];
    if(!W||!m.length||!gone.some(({kind,clip})=>kind==='audio'&&clip.start<=m[0].start+.5&&M.end(clip)>=M.end(m[m.length-1])-.5))return;
    const n=[['text',' 条文字'],['video',' 段画面'],['audio',' 段声音']].map(([k,w])=>[gone.filter(x=>x.kind===k).length,w]).filter(x=>x[0]).map(x=>x.join('')).join('、');
    toast(W('goneLinked',{东西:' '+n}),true);}
  // 「这段用原片」：只管点到的那几段。只有用户在窗口里点的才算数，软件另记一份（时间线文件成员也写得到）；记好了再改时间线。films 是拦下来的那几行带着的记号（post-guard.cjs）：同一处有几份不同的成片，记的是看着哪几份点的
  async function setRaw(clips,ids,on,films=[]){const folder=S.folder,ep=S.ep,label=on?'这一段改用原片':'这一段换回修过的';
    if(on){const segs=M.rawSegs(M.useRaw(S.doc,clips,ids,true,S.posts)).filter(x=>clips.includes(x.clip)&&ids.includes(x.id)).map(x=>[x.id,x.from,x.to]);segs.push(...films.flatMap(k=>segs.filter(x=>x[0]===ids[0]).map(x=>[k,x[1],x[2]])));
      try{await S.api.cut('post-raw',{folder,segs});}catch(e){if(folder===S.folder&&ep===S.ep)say('bad',plain(e));return false;}if(folder!==S.folder||ep!==S.ep)return false;S.raw=(S.raw||[]).concat(segs);}
    if(folder!==S.folder||ep!==S.ep||!S.doc)return false;commit(M.useRaw(S.doc,clips,ids,on,S.posts),label);return true;}
  // 选过用原片的那一段，用户自己又拉长、切开、复制了：多出来的几秒也算他选的。成员写的、用户没选过的不会因此变成用户选的
  function keepRaw(before,d){const key=x=>JSON.stringify([x.id,x.from,x.to]),was=new Set(M.rawSegs(before).map(key)),near=x=>(S.raw||[]).some(r=>r===x.id||Array.isArray(r)&&r[0]===x.id&&r[1]<x.to+.05&&r[2]>x.from-.05);
    const segs=M.rawSegs(d).filter(x=>!was.has(key(x))&&near(x)).map(x=>[x.id,x.from,x.to]);if(!segs.length)return;
    const {folder,ep}=S;
    S.api.cut('post-raw',{folder,segs}).then(()=>{
      if(S.folder===folder&&S.ep===ep)S.raw=(S.raw||[]).concat(segs);
    },e=>{if(S.folder===folder&&S.ep===ep)say('bad',plain(e));});}
  // 盖住的那段是 mov、png 这类时先问一句带不带透明，带的、读不出的不算；同一个转场的前后两半合起来看，比改之前多盖住了才说
  async function seamHidden(before,after){const folder=S.folder,ep=S.ep,asked=new Map();
    const clear=rel=>{if(!asked.has(rel))asked.set(rel,S.api.cut('see-through',{folder,rel}).then(v=>v!==false,()=>true));return asked.get(rel);};
    const halves=async list=>{const m=new Map();for(const x of list)if(!x.maybe||!await clear(x.maybe)){const h=m.get(x.seam)||{at:x.at,head:false,tail:false};if(x.part!=='tail')h.head=true;if(x.part!=='head')h.tail=true;m.set(x.seam,h);}return m;};
    const was=await halves(before),now=await halves(after);
    if(folder!==S.folder||ep!==S.ep||!S.doc)return;const still=await halves(M.coveredSeams(S.doc));if(folder!==S.folder||ep!==S.ep)return;   // 问的时候又改过、撤销过：照现在盖着的说
    for(const [seam,h] of now){const o=was.get(seam),l=still.get(seam);if(!l||l.head!==h.head||l.tail!==h.tail||o&&(o.head||!h.head)&&(o.tail||!h.tail))continue;
      return toast(root.CutLive?root.CutLive.w(h.head&&h.tail?'seamCovered':h.head?'seamHeadCovered':'seamTailCovered',{秒:+h.at.toFixed(1)}):'');}}
  // 主进程按提交顺序写同一份备份。只由最后一笔回执更新提示和临时副本。
  function keepMine(){
    const c=S.conflict;if(!c)return Promise.resolve(null);
    const {folder,w,n,doc,current}=beginWrite();
    return c.mineJob=track(S.api.cut('backup',{folder,doc,why:'两边都改了时我的版本',same:c.mineFile||undefined,key:c.backupKey||(c.backupKey=M.uid('backup'))}).then(b=>{
      written(w,n);
      if(current()&&c===S.conflict){c.mineFile=b.file;if(S.failed){S.failed=false;showConflict();}}
      return b;
    },()=>{
      if(current()&&c===S.conflict){
        c.mineFile=null;
        if(w.local<n){S.failed=true;drawSaved('bad');protectEdit(w);}
        else if(S.failed){S.failed=false;showConflict();}
      }
      return null;
    }));
  }
  // 只添顶上几项，轨道原样带过去（文档只换新的、不在原地改）
  function stampChange(d,label){d=Object.assign({},d);d.updated_by='用户';d.updated_at=new Date().toISOString();d.changes=(d.changes||[]).concat([{at:d.updated_at,by:'用户',what:label||'改了时间线'}]).slice(-50);return d;}
  // 改过、撤销、恢复以后，有倒放的片段缺副本就补（换用原片、换回处理过的、拉长都会缺）
  function fillReversed(){if(S.doc&&S.doc.tracks.some(t=>t.clips.some(c=>c.reverse)))makeReversed();}
  function undo(){if(ro())return nudge();const r=S.hist.undo(S.doc);if(!r)return;setDoc(stampChange(r.doc,'撤销：'+r.label));toast('已撤销：'+r.label);save();fillReversed();}
  function redo(){if(ro())return nudge();const r=S.hist.redo(S.doc);if(!r)return;setDoc(stampChange(r.doc,'恢复：'+r.label));toast('已恢复：'+r.label);save();fillReversed();}
  // 第一次改、第一次点开片段总比后面慢一倍：代码还没热、几百个片段的文字还没记过。页面空下来时拿这一集演一遍，演出来的都扔掉：不换时间线、不存盘、不记撤销。
  // 分几小步，每步都等页面真空着；中途开始放、开始改、换了一集就不演了
  function rehearse(){
    const d=S.doc,t=d&&d.tracks.find(x=>x.main&&x.clips.length),idle=root.requestIdleCallback;if(!t||!idle||S.rehearsed===S.ep)return;S.rehearsed=S.ep;
    const c=t.clips[t.clips.length>>1],s=d.tracks.find(x=>x.kind==='text'&&x.clips.length),box=new root.CutInspector(el('div'),S.inspector.o);let cut=d;
    const steps=[()=>{cut=M.split(d,c.start+c.duration/2,[c.id]).doc;},()=>{cut=M.link(d,cut).doc;},()=>{sameContent(d,cut);},()=>{M.flatten(cut,{posts:S.posts,mediaDur:mediaDuration});},
      ()=>{if(typeof CutInstant!=='undefined')CutInstant.answer({style:'removeClips',doc:{tracks:d.tracks,media:d.media},ids:[c.id],magnet:true,linked:true});},()=>{box.show(d,[c.id]);},()=>{if(s)box.show(d,[s.clips[0].id]);}];
    const next=()=>{if(!steps.length||S.doc!==d||!S.visible||S.player.playing)return;try{steps.shift()();}catch{return;}idle(next,{timeout:4000});};
    idle(next,{timeout:4000});
  }
  // ---- 存盘 ----
  // 改一步就马上发一次存（整份），不等上一次回来：主进程按收到的顺序一份份存，所以换集、换项目、关软件前发出去的改动都会存完，不会被后来的事挡掉。
  // 每一集带一个记号（key）：这一集还没有时间线文件时，紧跟着的几次存会进同一个新文件。存不上过 3 秒再试。
  const inflight=new Set();
  function track(job){const done=job.finally(()=>inflight.delete(done));inflight.add(done);return done;}
  function save(extra){
    if(!S.folder||!S.doc||ro())return Promise.resolve();
    if(S.conflict)return keepMine();
    const {folder,ep,w,n,doc,current,text}=beginWrite();
    if(!ep.key||ep.key===ep.id)ep.key=M.uid('e');
    const key=ep.episode_id?ep.episode_id+'|'+ep.key:ep.key;
    drawSaved('saving');
    const job=S.api.cut('save',{folder,file:S.file,key,text,base:S.hash,...(w.source&&S.file?{backupDisk:true}:{}),...extra}).then(r=>{
      if(r.episode_id&&doc.episode_id&&r.episode_id!==doc.episode_id)throw Error('这一集的保存结果不匹配。');
      return r;
    }).then(async r=>{
      if(r.locked){
        if(!current())return;
        if(S.file===r.file)S.lv.file=r.file;S.lv.cut=r.cutting||[];drawLock();
        const b=await S.api.cut('backup',{folder,doc,why:'没存上的改动'}).catch(()=>null);
        if(!current())return;
        if(b)written(w,n);
        if(!b&&w.local<n){drawSaved('bad');S.failed=true;protectEdit(w);return;}
        const x=await S.api.cut('open',{folder,id:r.file}).catch(()=>null);
        if(!current())return;
        if(x){ep.write=null;S.failed=false;S.hash=x.hash;S.stamp=x.stamp;setDoc(x.doc);drawSaved();}
        else drawSaved('bad');
        if(b)say('warn','「'+doc.name+'」没存上的改动另存在「'+b.file+'」。');
        else if(x)offerStash([r.file,ep.id]);
        return;
      }
      if(r.conflict){
        if(current()&&!S.conflict){S.conflict={disk:r.disk,hash:r.hash,stamp:r.stamp};showConflict();keepMine();}
        return;
      }
      if(n<w.saved)return;
      written(w,n);
      if(S.ep!==ep||ep.write!==w)return;
      if(ep.kind!=='file'){
        ep.kind='file';ep.id=ep.file=r.file;ep.episode_id=r.episode_id||ep.episode_id;refreshEps();
        if(R.epName)R.epName.textContent=S.doc.name;
        if(R.bar?.className==='cut-bar info cut-empty-tip')clearBar();
      }
      S.file=r.file;S.hash=r.hash;S.stamp=r.stamp;
      if(current()&&!S.conflict){S.failed=false;clearTimeout(S.retry);drawSaved('ok');if(R.bar?.classList.contains('bad'))clearBar();}
      return r;
    },e=>{
      if(!current()||w.saved>=n)return;
      S.failed=true;drawSaved('bad');
      if(w.local>=n)say('bad','没存上：'+plain(e)+'。改动先记在软件里，过一会儿会再存。');else protectEdit(w);
      clearTimeout(S.retry);S.retry=setTimeout(()=>{if(current()&&w.saved<n&&!S.conflict&&!saving())save(extra);},3000);
    });
    return track(job);
  }
  // 等发出去的存都回来（换集、换项目、验收前用）
  async function flush(){while(inflight.size)await Promise.all([...inflight]);}
  function saving(){return inflight.size>0;}
  // 还没有正式文件的新集也进原来的选集菜单，包括断开项目盘以后重开的情况。
  function episodes(items=[]){
    const prefix=stashKey(S.folder,''),drafts=[],rest=[...(items||[])];
    try{for(let i=0;i<localStorage.length;i++){
      const k=localStorage.key(i);if(!k?.startsWith(prefix))continue;
      const id=k.slice(prefix.length),v=readStash(k);if(!id||!v?.doc)continue;
      const uid=v.doc.episode_id;
      const matches=items.filter(e=>uid?e.episode_id===uid:e.id===id&&e.episode_id===undefined);
      const target=matches.length===1?matches[0]:null;
      const index=target?rest.indexOf(target):-1;
      if(target&&index<0)continue;
      // 原集已经不在或身份不明，作为独立副本打开，只能新建文件。
      const ep=target?rest.splice(index,1)[0]:{id:items.some(e=>e.id===id)?'recover|'+id:id,stash:id,episode_id:uid,name:v.doc.name,kind:'new'};
      drafts.push({...ep,at:v.at});
    }}catch{}
    return drafts.sort((a,b)=>b.at-a.at).concat(rest);
  }
  async function refreshEps(){const folder=S.folder;try{const r=await S.api.cut('episodes',{folder});if(S.folder===folder){S.eps=episodes(r.items);drawEpMenu();}}catch{}}
  function drawSaved(st){if(!R.saved)return;const map={saving:'正在存…',ok:W0('timelineShort')||W0('timelineSaved'),bad:'没存上'};
    R.saved.textContent=st?map[st]:S.file?map.ok:S.doc&&S.doc.source?'AI 交的剪映草稿 · 你一改就另存进「时间线」文件夹，剪映草稿本身不动':'';R.saved.classList.toggle('bad',st==='bad');R.saved.title=R.saved.textContent===map.ok?W0('timelineSaved'):R.saved.textContent;}
  // ---- 别人（AI）改了 ----
  async function peek(){
    if(!S.visible||!S.folder||!S.doc||saving()||S.conflict||S.failed)return;if(Date.now()-S.lastPeek<(ro()?110:1400))return;S.lastPeek=Date.now();
    const folder=S.folder,ep=S.ep,before=S.doc;
    const current=()=>folder===S.folder&&ep===S.ep&&before===S.doc&&!saving()&&!S.conflict&&!S.liveBase&&!S.failed;
    const force=Date.now()-S.lastFull>10000;if(force)S.lastFull=Date.now();   // 每 10 秒不看大小和修改时间，照样比一次内容
    const draft=S.draft&&S.draft.rel;let r;try{r=await S.api.cut('peek',{folder,force,file:S.file,hash:S.hash,stamp:S.stamp,draft,draftStamp:S.draft&&S.draft.stamp,draftFingerprint:S.doc.source?S.doc.source.fingerprint:S.draft&&S.draft.fingerprint});}catch{return;}
    if(!current())return;
    if(r.file?.changed&&ep.episode_id&&r.file.doc&&r.file.doc.episode_id!==ep.episode_id){
      await refreshEps();if(current())await load(S.file);return;
    }
    if(r.file&&r.file.changed){if(r.file.broken){S.stamp=r.file.stamp;say('warn','时间线文件刚被改过，但不是能读的时间线（写坏了或缺东西），这里还是改之前的样子。你再改会先问你留哪份，那一份原样进备份。');return;}
      // 有成员在剪：一声不响换上（光标和亮一下已经说了是谁改的），整段只记一步撤销
      // 成员用 cut 命令改：先登记、写「要改」那一行，再写文件。页面还没锁上就先看到了文件：先读一遍现场记录，认出有人在剪就交给台演，不整份换上
      if(!ro()&&root.CutLive){await liveNow();if(!current())return;}
      if(ro()){if(!S.lv.pushed){S.hist.push(S.doc,'成员剪之前');S.lv.pushed=true;}S.hash=r.file.hash;S.stamp=r.file.stamp;const st=S.lv.hold&&S.lv.stage;if(st)st.disk(r.file.doc);else showDoc(r.file.doc,'peek-ro');return;}
      if(S.editing||S.tracks&&(S.tracks.drag||S.tracks.keyDrag?.isConnected)||S.host?.querySelector?.('dialog.cut-dialog[open]'))return;   // 用户正拖着一段或一颗关键帧，或者松了手还在算、在等他确认：先不换，免得这一下白做；没动就照常换上，动了存盘时会问留哪份
      if(root.__cutTrace)root.__cutTrace.push(['doc','peek-full',Math.round(performance.now()),[],[],S.doc&&S.doc.revision,r.file.doc&&r.file.doc.revision]);
      S.hist.push(S.doc,'别人改之前');S.hash=r.file.hash;S.stamp=r.file.stamp;setDoc(r.file.doc);drawSaved();makeReversed();toast((r.file.doc.updated_by&&r.file.doc.updated_by!=='用户'?r.file.doc.updated_by:'别人')+'改了这一集，已经换上（按 '+keyLabel('undo')+' 能退回去）');}
    else if(r.file&&r.file.stamp)S.stamp=r.file.stamp;
    if(r.file&&r.file.gone){say('warn','这一集的时间线文件被删掉或挪走了。这里的内容还在，你再改一下就会重新存一份。');liveReset();S.file=null;S.hash='';}
    if(r.draft){S.draft=Object.assign({},S.draft,{stamp:r.draft.stamp||S.draft.stamp});if(r.draft.changed){S.draft.fingerprint=r.draft.fingerprint;
      if(!S.file){const imp=await S.api.cut('reimport',{folder,draft}).catch(()=>null);if(imp&&current()&&!S.file){S.hist.push(S.doc,'换新版草稿之前');setDoc(imp.doc);toast('AI 交了新版剪映草稿，已经换上');}}
      else if(!(S.doc.source&&S.doc.source.ignored===r.draft.fingerprint))draftChanged(r.draft);}}
  }
  function draftChanged(d){const edited=(S.doc.changes||[]).some(c=>c.by==='用户');
    say('info','AI 交了新版剪映草稿。'+(edited?'你在这一集上的改动会另存一份备份。':''),[['换成新版',()=>takeDraft(d)],['先不换',()=>{const doc=M.clone(S.doc);doc.source=Object.assign({},doc.source,{ignored:d.fingerprint});commit(doc,'先不换新版草稿');clearBar();}]]);}
  // 换成新版：交给 commit（它记撤销、重画、存盘），不先改 S.doc，不然 commit 以为没变化，什么都不存
  async function takeDraft(){const g=S.gen,before=S.doc,current=()=>g===S.gen&&before===S.doc&&!S.conflict&&!blockedLeave();
    await flush();if(!current())return;clearBar();
    try{await S.api.cut('backup',{folder:S.folder,doc:S.doc,why:'换新版草稿前'});if(!current())return;const imp=await S.api.cut('reimport',{folder:S.folder,draft:S.draft.rel});
      if(!current())return;imp.doc.name=S.doc.name;commit(imp.doc,'换成了 AI 的新版剪映草稿');toast('换好了，之前的另存在「时间线/备份」');}catch(e){if(current())say('bad','没换成：'+plain(e));}}
  // 问留哪份的时候，先收起上一句「已经换上」之类的小提示，免得两句话说的不是一回事
  function showConflict(){const tt=R.view&&R.view.querySelector('.cut-toast');if(tt)tt.classList.remove('on');
    const by=S.conflict&&S.conflict.disk&&S.conflict.disk.updated_by,who=typeof by==='string'&&by.trim()&&by!=='用户'?by.trim().slice(0,40):'';   // 文件里记着是谁存的，不猜
    say('warn',(who?'这一集刚被改过（记录写的是 '+who+'），':'这一集刚被改过，')+'你这边也改了。现在画面上是你这一份。要留哪一份？',[['留我的',()=>resolve('mine')],['用对方的',()=>resolve('theirs')]]);drawSaved('bad');R.saved.textContent='两边都改了，等你选';}
  async function resolve(which){const c=S.conflict;if(!c)return;if(ro())return nudge();
    const {doc,folder,ep}=S,current=()=>c===S.conflict&&doc===S.doc&&!S.liveBase&&!ro();try{
      if(which==='mine'){await c.mineJob;if(!current())return;S.hash=c.hash;S.conflict=null;clearBar();const r=await save({backupDisk:true});if(!r||folder!==S.folder||ep!==S.ep)return;
        if(c.mineFile)S.api.cut('drop-backup',{folder:S.folder,file:c.mineFile}).catch(()=>{});toast(r.backup?'留了你的，别人那份原样存在「'+r.backup+'」':'留了你的');}
      else{const b=await keepMine();if(!current()||blockedLeave())return;if(!b)throw Error('你那一份没存进备份，先不换');S.hist.push(S.doc,'用对方的之前');S.hash=c.hash;S.stamp=c.stamp;S.conflict=null;clearBar();if(c.disk)setDoc(c.disk);drawSaved();toast('换成了别人那份，你的在「'+b.file+'」');}}
    catch(e){say('bad','没弄成：'+plain(e));}}
  // ---- 剪辑动作 ----
  const T=()=>S.player?snapFrame(S.player.time):0;
  // 切一刀不挪任何画面，不用再联动：图片、倒放按素材的秒数对不上，会把后面的字幕全挤到切口
  function split(){if(!S.doc)return;const r=M.split(S.doc,T(),S.sel.length?S.sel:null);if(r.count)commit(r.doc,'分割了'+(r.count>1?' '+r.count+' 个':'')+'片段',true);else toast(S.sel.length?'播放头没压在选中的片段上':'播放头这里没有片段');}
  function voiceTrim(id,side){
    if(!sameIds([id]))return;
    const doc={tracks:S.doc.tracks,media:S.doc.media};
    return timelineEdit({style:'voiceTrim',doc,id,side,at:T()},(snapshot,r)=>{
      if(!sameIds([id])||!r.tracks)return;
      effectDialog('同步裁剪口播、画面和字幕？',r.detail,[],'同步裁剪',()=>{
        if(!ro()&&!S.liveBase&&!S.conflict)commit({...snapshot,tracks:r.tracks},'同步裁剪了口播、画面和字幕',true);
      });
    });
  }
  function trim(side){const ids=S.sel.length?S.sel:pickUnderHead();if(!ids.length)return toast('先选一个片段');let d=S.doc,n=0;for(const id of ids){const r=M.trimTo(d,id,T(),side,{magnet:S.magnet});if(r.changed){d=r.doc;n++;}}
    if(n)commit(d,side==='left'?'向左裁剪':'向右裁剪');else toast('播放头没压在片段上');}
  function pickUnderHead(){const t=T();const main=S.doc.tracks.find(x=>x.main);const c=main&&M.clipAt(main,t);return c?[c.id]:[];}
  function del(){if(S.trans&&!S.sel.length){const id=S.trans;S.trans=null;commit(M.setTransition(S.doc,id,null),'删了转场');S.tracks.selectTrans(null);drawSide();return;}return removeSelected(false);}
  // 剪贴板跟随实际移走的片段。粘贴键先到时，等本次剪切完成，不粘贴上一次的内容。
  let pendingCut=null;
  function removeSelected(cut){
    if(!S.sel.length||!S.doc||ro())return;
    const ids=S.sel.slice(),magnet=S.magnet,linked=magnet&&S.linked;
    const job=cut?{items:null}:null;
    pendingCut=job;
    const result=timelineEdit({style:'removeClips',doc:{tracks:S.doc.tracks,media:S.doc.media},ids,magnet,linked},(doc,r)=>{
      if(!sameIds(ids)||magnet!==S.magnet||linked!==(S.magnet&&S.linked)||pendingCut!==job||!r.items?.length)return;
      if(cut){
        S.clip=r.items.map(i=>({...i,info:i.clip.media&&doc.media?.[i.clip.media]}));
        job.items=S.clip;
      }
      S.sel=[];
      commit({...doc,tracks:r.tracks},(cut?'剪切了 ':'删除了 ')+r.items.length+' 个片段',true);
      if(!cut)tellGone(doc,r.items.filter(i=>!ids.includes(i.clip.id)));
      S.tracks.select([]);drawSide();
    });
    if(!cut)return result;
    job.ready=result.finally(()=>{if(pendingCut===job)pendingCut=null;});
    return job.ready;
  }
  async function rippleDelete(){
    if(ro())return nudge();
    const doc=S.doc,ep=S.ep,ids=S.sel.slice(),f=ids.length===1&&M.find(doc,ids[0]);
    if(!f||f.track.kind==='text')return toast('请选一个画面或声音片段。只删字幕请按 '+keyLabel('del').split(' / ')[0]+'。');
    if(f.track.locked)return toast('请先解锁这条轨道。');
    S.player.pause();
    let r;
    try{r=await S.api.cut('preset',{folder:S.folder,edit:{style:'ripple',cid:f.clip.id,doc:{tracks:doc.tracks,markers:doc.markers,media:doc.media}}});}
    catch(e){if(S.doc===doc)toast('没有删除。'+plain(e));return;}
    if(!S.visible||S.ep!==ep||S.doc!==doc||!sameIds(ids)||S.liveBase)return;
    if(r.message)return toast(r.message);
    const apply=()=>{
      if(ro())return nudge();
      S.sel=[];S.tracks.select([]);S.trans=null;
      commit({...doc,tracks:r.tracks,markers:r.markers},'波纹删除了 '+Number(f.clip.duration.toFixed(3))+' 秒',true);
      S.player.seek(f.clip.start);
    };
    const warnings=[];
    if(r.warning)warnings.push(r.warning);
    if(r.gone)warnings.push('其他轨道还会删掉 '+r.gone+' 个片段。');
    if(r.short)warnings.push('会剪短 '+r.short+' 个跨过切点的片段。');
    if(r.locked)warnings.push(r.locked+' 条锁定的轨道不会移动，可能错位。');
    if(warnings.length)effectDialog('波纹删除并合上空隙？',warnings.join(''),[],'删除并合上',apply);
    else apply();
  }
  function selectionEdit(action){
    if(!S.sel.length)return toast(action==='detach'?'选中有声音的画面片段再分离':'请先选中片段。');
    const ids=S.sel.slice(),doc={tracks:S.doc.tracks,media:S.doc.media};
    return timelineEdit({style:'selection',doc,action,ids},(d,r)=>{
      if(!sameIds(ids))return;
      const label={group:'组合了 '+r.count+' 个片段',ungroup:'取消了组合',detach:'分离了音频'}[action];
      commit({...d,tracks:r.tracks},label,true);
    });
  }
  function detach(){return selectionEdit('detach');}
  // 从发出去到改完（含等用户确认）算一次正在改：这期间 peek 不换上别人的新版
  async function timelineEdit(edit,apply){S.editing=(S.editing||0)+1;try{return await timelineEditNow(edit,apply);}finally{S.editing--;}}
  async function timelineEditNow(edit,apply){
    const doc=S.doc,ep=S.ep,folder=S.folder;
    if(!doc||ro()||S.conflict||S.liveBase)return;
    let r;
    try{r=typeof CutInstant!=='undefined'&&CutInstant.answer(edit)||await S.api.cut('preset',{folder,edit});}   // 删和拖能当场算的不绕后台（instant.js）
    catch{r={message:'选中的片段不支持这个操作，时间线没有改动。'};}
    if(!S.visible||S.doc!==doc||S.ep!==ep||S.folder!==folder||ro()||S.conflict||S.liveBase)return;
    if(r.message)return toast(r.shortSource?W0('replaceShortSource'):r.message);
    if(r.warning&&(edit.style==='removeClips'||edit.style==='swapClip')){
      if(edit.ids&&!sameIds(edit.ids)||edit.id&&!sameIds([edit.id]))return;
      return new Promise(resolve=>{
        const dialog=effectDialog('确认改动口播？',r.warning,[],'确认',()=>{
          if(!ro()&&!S.conflict&&!S.liveBase)apply(doc,r);
        });
        dialog.addEventListener('close',()=>resolve(),{once:true});
      });
    }
    apply(doc,r);
  }
  // 同一份画布上连续点比例和帧率，后一次请求带上前一次还没返回的选择。
  let pendingCanvas=null;
  async function changeCanvas(changes){
    const doc=S.doc,ep=S.ep,folder=S.folder;
    if(!doc||ro())return nudge();
    const old=pendingCanvas;
    const props=old&&old.doc===doc&&old.ep===ep&&old.folder===folder?{...old.props,...changes}:{...changes};
    if('size' in changes)delete props.ratio;
    if('ratio' in changes)delete props.size;
    const pending={doc,ep,folder,props};pendingCanvas=pending;
    try{
      const result=await S.api.cut('preset',{folder,edit:{style:'canvas',canvas:doc.canvas,changes:props}});
      if(pendingCanvas!==pending||S.doc!==doc||S.folder!==folder||S.ep!==ep||!S.visible||ro()||S.liveBase||S.conflict)return;
      if(!result?.canvas)return toast(W0(result?.issue)||result?.message||'画布没有改动。');
      const next=M.clone(doc);next.canvas=result.canvas;
      commit(next,W0('canvasDone')||'画布参数已更新。',true);
    }catch{
      if(pendingCanvas===pending&&S.doc===doc&&S.ep===ep&&S.visible&&S.folder===folder)toast('画布没有改动。');
    }finally{if(pendingCanvas===pending)pendingCanvas=null;}
  }
  async function moveSelected(ids,at,target){
    const doc=S.doc,tracks=S.tracks,magnet=S.magnet;
    try{
      await timelineEdit({style:'moveClips',doc:{tracks:doc.tracks},ids,at,target,magnet,linked:magnet&&S.linked},
        (before,r)=>commit({...before,tracks:r.tracks},ids.length>1?'移动了 '+ids.length+' 个片段':'移动了片段',true));
    }finally{
      if(S.doc===doc&&S.tracks===tracks&&!tracks.drag)tracks.paint(true);
    }
  }
  function editTrack(id){
    const doc=S.doc,ep=S.ep,folder=S.folder,old=id&&doc?.tracks.find(t=>t.id===id);
    if(!doc||ro()||S.conflict||S.liveBase||id&&(!old||old.locked))return;
    S.player.pause();
    const action=old?'rename':'add',title=W0(old?'trackRename':'trackNew');
    const d=el('dialog','cut-dialog cut-track-fx cut-lane-dialog');
    d.setAttribute('aria-label',title);d.append(el('h2','',title));
    const kind=el('select','ci-text'),input=el('input','ci-text'),warn=el('p','ci-note');
    const field=(label,control)=>{const row=el('label','cut-track-row');row.append(el('span','',label),control);d.append(row);};
    if(!old){
      for(const [key,word] of [['video','trackPicture'],['audio','trackAudio'],['text','trackText']]){
        const o=el('option','',W0(word));o.value=key;kind.append(o);
      }
      field(W0('trackType'),kind);
    }
    input.type='text';input.maxLength=40;input.value=old?.name||'';input.placeholder=W0('trackNameHint');
    field(W0('trackName'),input);warn.setAttribute('role','status');warn.setAttribute('aria-live','polite');
    const controls=el('div','cut-effect-actions'),cancel=btn('ci-btn',W0('trackCancel')),ok=btn('cut-dialog-btn',W0(old?'trackSave':'trackCreate'));
    controls.append(cancel,ok);d.append(warn,controls);
    const submit=()=>{
      const name=input.value.trim();
      if(old&&!name){warn.textContent=W0('trackEmpty');input.focus();return;}
      d.close();
      if(!S.visible||doc!==S.doc||ep!==S.ep||folder!==S.folder||old&&old.name===name)return;
      const edit={style:'trackEdit',action,target:old?id:kind.value,title:name,doc:{tracks:doc.tracks}};
      return timelineEdit(edit,(snapshot,{track})=>{
        const tracks=old?snapshot.tracks.map(t=>t.id===id?track:t):[...snapshot.tracks,track];
        commit({...snapshot,tracks},title,true);
        if(!old)S.tracks.reveal(null,track.id);
      });
    };
    input.oninput=()=>{warn.textContent='';};
    input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();submit();}};
    cancel.onclick=()=>d.close();ok.onclick=submit;
    d.addEventListener('close',()=>d.remove());S.host.append(d);d.showModal();
    if(old)input.select();else kind.focus();
  }
  function trackVisibility(t,label){
    return timelineEdit({style:'visibility',track:{kind:t.kind},action:t.hidden?'show':'hide'},
      (doc,r)=>commit(M.setTrack(doc,t.id,r),label,true));
  }
  // 标记一个接一个改：连着点两下时，后一下等前一下改完再按新的标记算，不然前一下一落地，后一下就被当成过期丢掉（关软件前连打两个标记只剩一个）。
  let markerChain=Promise.resolve();
  function changeMarker(action,at,label){
    const title={add:'添加标记',rename:'重命名标记',remove:'删除标记'}[action];
    const run=()=>S.doc?timelineEdit({style:'marker',markers:S.doc.markers,action,at,label},
      (doc,r)=>commit({...doc,markers:r.markers},title,true)):undefined;
    const job=markerChain.then(run,run);
    markerChain=job.catch(()=>{});
    return job;
  }
  function addMarker(){
    if(!S.doc||ro())return;
    const t=T(),m=S.doc.markers.find(x=>Math.abs(x.t-t)<.001);
    return m?editMarker(m):changeMarker('add',t);
  }
  function editMarker(m){
    const doc=S.doc,ep=S.ep;
    if(!doc||ro()||!doc.markers.some(a=>a.t===m.t&&a.label===m.label))return;
    S.player.pause();
    const d=el('dialog','cut-dialog cut-marker-dialog'),input=el('input','ci-text');
    d.setAttribute('aria-label','标记名称');
    input.type='text';input.maxLength=80;input.value=m.label;input.placeholder='未命名';input.setAttribute('aria-label','标记名称');
    const bar=el('div','cut-effect-actions'),ok=btn('cut-dialog-btn','重命名标记'),cancel=btn('ci-btn','取消'),del=btn('ci-btn','删除标记');
    bar.append(del,cancel,ok);d.append(el('h2','','标记名称'),el('p','ci-note',M.timecode(m.t,doc.canvas.fps)),input,bar);
    const submit=action=>{
      d.close();
      if(S.visible&&doc===S.doc&&ep===S.ep&&!ro())changeMarker(action,m.t,action==='rename'?input.value:undefined);
    };
    ok.onclick=()=>submit('rename');del.onclick=()=>submit('remove');cancel.onclick=()=>d.close();
    input.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&e.keyCode!==229){e.preventDefault();submit('rename');}};
    d.addEventListener('close',()=>d.remove());S.host.append(d);d.showModal();input.select();
  }
  function copy(cut){if(!S.sel.length)return;if(cut)return removeSelected(true);pendingCut=null;S.clip=S.sel.map(id=>{const f=M.find(S.doc,id);return f&&{kind:f.track.kind,trackId:f.track.id,clip:M.clone(f.clip),info:f.clip.media&&S.doc.media?.[f.clip.media]};}).filter(Boolean);toast('复制了 '+S.clip.length+' 个片段');}
  // 异步算预设期间可能换集、换选区或有人刚保存。只改发起操作时那一版。
  function selection(){
    const ids=new Set(S.sel),items=[];
    for(const track of S.doc.tracks)for(const clip of track.clips)if(ids.has(clip.id))
      items.push({clip,kind:track.kind,locked:!!track.locked});
    return items;
  }
  function cardEffects(){
    const {folder,gen,visit,ep,doc,file,hash}=S;
    if(ro())return nudge();
    const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.visit===visit&&S.gen===gen&&
      S.ep===ep&&S.doc===doc&&S.file===file&&S.hash===hash&&!S.host.classList.contains('cut-opening')&&
      !ro()&&!S.conflict&&!S.liveBase&&!S.failed&&!saving();
    if(!doc||!file||!hash||!current())return toast('请先存好这一集，处理完保存冲突后再试。');
    if(S.host.querySelector('.cut-cards-dialog[open]'))return;
    S.player.pause();
    const off=Object.keys(doc.card_defaults||{}).length>0;
    const d=el('dialog','cut-dialog cut-cards-dialog'),title='字卡效果';
    const ok=btn('cut-dialog-btn',off?'只撤自动效果':'应用到这一集'),cancel=btn('ci-btn','取消');
    const bar=el('div','cut-effect-actions'),notice=el('p','ci-note');
    notice.setAttribute('aria-live','polite');
    d.setAttribute('aria-label',title);
    d.append(el('h2','',title),el('p','ci-note',off?
      '《'+doc.name+'》已有自动效果。只撤掉没改过的自动缩放和声音片段。手调过的效果会保留。':
      '《'+doc.name+'》的主轨要铺满竖屏口播字卡，口播与画面要等长。手调过位置或缩放的字卡会跳过。'));
    const boxes={};
    for(const [key,text] of Object.entries({motion:'字卡进出时轻微缩放',music:'铺上背景音乐',sfx:'换卡时加提示音'})){
      const row=el('label','cut-group'),box=boxes[key]=el('input');
      box.type='checkbox';box.checked=!off;
      box.onchange=()=>{ok.disabled=!Object.values(boxes).some(b=>b.checked);};
      row.append(box,el('span','',text));if(!off)d.append(row);
    }
    if(!off)d.append(el('p','ci-note','口播以外的声音轨已有片段时，会跳过配乐和提示音。两者都需要字卡自带的声音文件。'));
    bar.append(cancel,ok);d.append(notice,bar);
    let timer,ticket,busy=false;
    const ask=fields=>S.api.cut('preset',{folder,edit:{style:'cardEffects',...fields}});
    const stop=()=>{clearTimeout(timer);if(ticket){ask({ticket,cancel:true}).catch(()=>{});ticket=null;}};
    const fail=text=>{stop();notice.textContent=text;cancel.textContent='关闭';};
    const poll=async()=>{
      if(!d.open||!current()){stop();d.close();return;}
      try{
        const r=await ask(ticket?{ticket}:{file,hash,off,motion:boxes.motion.checked,music:boxes.music.checked,sfx:boxes.sfx.checked});
        ticket=r.ticket;
        if(!d.open||!current()){stop();d.close();return;}
        if(ticket){timer=setTimeout(poll,250);return;}
        if(r.message)return fail(r.message);
        const before=M.normalize(r.before),after=M.normalize(r.after);
        if(!after.doc.card_defaults)return fail('当前版本无法保存自动效果记录，请更新后再试。');
        if(before.dropped.length||after.dropped.length||!sameContent(before.doc,M.normalize(doc).doc))
          return fail('这一集有改动或有片段读不了，请核对后再试。');
        d.close();
        commit(after.doc,off?'撤掉字卡自动效果':'添加字卡效果',true);
        const added=!off&&after.doc.tracks.findLast(t=>t.kind==='audio'&&!doc.tracks.some(old=>old.id===t.id));
        if(added)S.tracks.reveal(T(),added.id);
        focusTl();
      }catch{fail('没能处理字卡效果，请重新打开这一集。');}
    };
    ok.onclick=()=>{
      if(busy||ok.disabled)return;
      busy=true;ok.disabled=true;Object.values(boxes).forEach(b=>{b.disabled=true;});
      notice.textContent=off?'正在核对自动效果。':'正在核对字卡和声音。';
      poll();
    };
    cancel.onclick=()=>d.close();
    d.addEventListener('close',()=>{stop();d.remove();});
    S.host.append(d);d.showModal();cancel.focus();
  }
  function effectDialog(title,description,choices,action,apply){
    const doc=S.doc,ep=S.ep,ids=S.sel.slice(),d=el('dialog','cut-dialog');
    d.setAttribute('aria-label',title);d.append(el('h2','',title),el('p','ci-note',description));
    const checks=[],ok=btn('cut-dialog-btn',action),cancel=btn('ci-btn','取消');
    for(const [group,text] of choices){
      const row=el('label','cut-group'),box=el('input');box.type='checkbox';box.checked=!checks.length;box.value=group;
      box.onchange=()=>{ok.disabled=!checks.some(x=>x.checked);};checks.push(box);row.append(box,el('span','',text));d.append(row);
    }
    const bar=el('div','cut-effect-actions');bar.append(cancel,ok);d.append(bar);
    cancel.onclick=()=>d.close();
    ok.onclick=()=>{d.close();if(!S.visible||S.doc!==doc||S.ep!==ep||!sameIds(ids))return toast('选中的片段变了，请重新选择。');
      apply(checks.filter(x=>x.checked).map(x=>x.value));};
    d.addEventListener('close',()=>d.remove());S.host.append(d);d.showModal();cancel.focus();
    return d;
  }
  function sameIds(ids){return ids.length===S.sel.length&&ids.every((id,i)=>id===S.sel[i]);}
  function findText(){
    if(!S.doc)return;
    const doc=S.doc,ep=S.ep,items=[],selected=new Set(S.sel);
    for(const t of doc.tracks)if(t.kind==='text')for(const clip of t.clips)
      items.push({kind:'text',clip,locked:t.locked,track:t.id});
    if(!items.length)return toast('这条时间线还没有字幕或文字。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-find'),q=el('input','ci-text'),v=el('input','ci-text'),scope=el('input');
    const info=el('p','ci-note'),list=el('div','cut-found'),bar=el('div','cut-effect-actions');
    const close=btn('ci-btn','关闭'),apply=btn('cut-dialog-btn','全部替换');
    d.setAttribute('aria-label','查找和替换字幕');d.append(el('h2','','查找和替换字幕'));
    for(const [box,title] of [[q,'查找文字'],[v,'替换为']]){
      box.placeholder=title;box.setAttribute('aria-label',title);box.maxLength=500;d.append(box);
    }
    scope.type='checkbox';const count=items.filter(x=>selected.has(x.clip.id)).length;
    if(count){const label=el('label','cut-group');label.append(scope,el('span','','只查选中的 '+count+' 条文字'));d.append(label);}
    info.setAttribute('role','status');bar.append(close,apply);d.append(info,list,bar);
    let token=0,timer,rows=[];
    const valid=()=>d.open&&S.visible&&doc===S.doc&&ep===S.ep;
    const enable=()=>{apply.disabled=!rows.length||q.value===v.value||ro()||rows.some(m=>m.locked);};
    async function search(write){
      const mine=++token,query=q.value,edit={style:'find',query,items:scope.checked?items.filter(x=>selected.has(x.clip.id)):items};
      if(write)edit.replacement=v.value;
      apply.disabled=true;
      try{
        const r=await S.api.cut('preset',{folder:S.folder,edit});
        if(mine!==token||!d.open)return;
        if(!valid()){info.textContent='时间线变了，请关闭后重新查找。';return;}
        if(r.message){info.textContent=r.message;enable();return;}
        if(write){
          const map=new Map(r.matches.map(m=>[m.id,m.text])),next=M.clone(doc);
          for(const track of next.tracks)for(const c of track.clips)if(map.has(c.id))c.text=map.get(c.id);
          const label='替换了 '+map.size+' 个片段里的 '+r.count+' 处文字';
          d.close();commit(next,label);toast(label);return;
        }
        rows=r.matches;list.replaceChildren();
        info.textContent='找到 '+rows.length+' 条，共 '+r.count+' 处。'+(rows.some(m=>m.locked)?'有字幕锁定，解锁后再替换。':'');
        for(const m of rows.slice(0,100)){
          const b=btn('cut-sub-row','');b.append(el('span','cut-sub-dir',M.timecode(m.at,doc.canvas.fps)+(m.locked?'　已锁定':'')),el('span','',m.text));
          b.onclick=()=>{if(!valid())return;const f=M.find(doc,m.id);d.close();S.tracks.select([m.id]);picked([m.id]);S.player.seek(m.at);S.tracks.reveal(m.at,f.track.id);};list.append(b);
        }
        if(rows.length>100)list.append(el('p','ci-note','只列前 100 条，替换会改全部匹配的文字。'));
        apply.textContent=rows.length?'替换全部 '+r.count+' 处':'全部替换';enable();
      }catch(e){if(mine===token)info.textContent=plain(e);}
    }
    function schedule(){++token;clearTimeout(timer);rows=[];enable();list.replaceChildren();info.textContent=q.value?'正在查找…':'查找所有文字轨，区分大小写。';
      if(q.value)timer=setTimeout(()=>search(false),120);}
    q.oninput=scope.onchange=schedule;v.oninput=()=>{if(rows.length)++token;enable();};
    close.onclick=()=>d.close();apply.onclick=()=>search(true);
    d.onclose=()=>{clearTimeout(timer);d.remove();};S.host.append(d);d.showModal();schedule();q.focus();
  }
  function attributeGroups(all){
    const groups=[];
    if(all.every(x=>x.kind!=='audio'))groups.push(['transform','位置、大小和旋转'],['opacity','不透明度和渐显渐隐']);
    if(all.every(x=>x.kind==='video'))groups.push(['color','全部调色和滤镜']);
    if(all.every(x=>x.kind!=='text'&&!x.clip.solid&&!x.clip.freeze))groups.push(['sound','音量和淡入淡出']);
    if(all.every(x=>x.kind==='text'))groups.unshift(['text','文字样式']);
    return groups;
  }
  function savedAttributes(){
    if(ro())return nudge();
    if(S.conflict)return toast('请先存好这一集，处理完保存冲突后再试。');
    const {folder,visit,doc,ep}=S,ids=S.sel.slice(),items=selection(),w=root.CutLive.w;
    if(!items.length)return toast('请先选中片段。');
    if(items.some(x=>x.locked))return toast('请先解锁这条轨道。');
    const saved=doc.saved_presets??[],choices=attributeGroups(items),compatible=new Set(choices.map(x=>x[0]));
    const usable=e=>Array.isArray(e?.groups)&&e.groups.length&&e.groups.every(g=>compatible.has(g));
    const names={transform:w('attrMotion'),opacity:w('attrPicture'),color:w('attrColor'),sound:w('attrAudio'),text:w('attrText')};
    const valid=()=>d.open&&S.visible&&folder===S.folder&&visit===S.visit&&ep===S.ep&&doc===S.doc&&sameIds(ids)&&!S.liveBase&&!S.conflict&&!ro();
    const d=el('dialog','cut-dialog cut-attributes'),body=el('div'),info=el('p','ci-note'),bar=el('div','cut-effect-actions');
    const cancel=btn('ci-btn','取消'),ok=btn('cut-dialog-btn',''),switcher=btn('ci-btn',''),del=btn('ci-btn',w('attrDelete'));
    const input=el('input','ci-text'),select=el('select','ci-text'),checks=[];
    input.maxLength=40;input.placeholder=w('attrNameHint');input.setAttribute('aria-label',w('attrName'));
    select.setAttribute('aria-label',w('attrName'));
    for(const e of saved)select.append(el('option','',typeof e?.name==='string'?e.name:''));
    select.selectedIndex=Math.max(0,saved.findIndex(usable));
    const selected=()=>saved[select.selectedIndex];
    let action,busy=false;
    function refresh(){
      const entry=selected();
      if(action==='save'){
        ok.disabled=busy||!input.value.trim()||!checks.some(c=>c.checked);
        info.textContent=w('attrScope');
      }else{
        ok.disabled=busy||!entry||(action==='apply'&&!usable(entry));
        info.textContent=action==='remove'?w('attrDeleteConfirm'):!entry?w('attrEmpty'):
          (Array.isArray(entry.groups)?entry.groups.map(k=>names[k]).join('、'):'')+'。'+
          (usable(entry)?'只替换勾选的属性和关键帧。关键帧按片长缩放，淡入淡出保留原秒数。':'这些片段没有能共用的属性。');
      }
    }
    function show(mode){
      action=mode;
      body.replaceChildren();bar.replaceChildren();checks.length=0;
      if(mode==='save'){
        body.append(input);
        for(const [key,label] of choices){
          const row=el('label','cut-group'),box=el('input');box.type='checkbox';box.value=key;
          box.checked=!checks.length;box.onchange=refresh;checks.push(box);
          row.append(box,el('span','',label));body.append(row);
        }
        if(saved.length){switcher.textContent=w('attrApplyMenu');bar.append(switcher);}
        ok.textContent=w('attrSave');
      }else if(mode==='apply'){
        if(saved.length)body.append(select);
        if(items.length===1){switcher.textContent=w('attrSaveMenu');bar.append(switcher);}
        if(saved.length)bar.append(del);
        ok.textContent=w('attrApply');
      }else{
        body.append(el('strong','',selected().name));ok.textContent=w('attrDelete');
      }
      bar.append(cancel,ok);refresh();
      if(d.open)(mode==='save'?input:mode==='remove'||!saved.length?cancel:select).focus();
    }
    input.oninput=select.onchange=refresh;
    switcher.onclick=()=>show(action==='save'?'apply':'save');
    del.onclick=()=>show('remove');
    cancel.onclick=()=>action==='remove'&&!busy?show('apply'):d.close();
    ok.onclick=async()=>{
      if(busy||ok.disabled||!valid())return;
      const name=action==='save'?input.value.trim():selected()?.name;
      const edit={style:'saved',saved,items,action,name,groups:checks.filter(c=>c.checked).map(c=>c.value)};
      busy=true;for(const c of [ok,switcher,del,select,input,...checks])c.disabled=true;
      try{
        const r=await S.api.cut('preset',{folder,edit});
        if(!valid())return d.close();
        if(r.message){info.textContent=r.message;return;}
        d.close();
        if(r.saved)commit({...doc,saved_presets:r.saved},r.label,true);
        else commitEffects(doc,r);
        focusTl();
      }catch(e){if(d.open)info.textContent=plain(e);}
      finally{busy=false;for(const c of [ok,switcher,del,select,input,...checks])c.disabled=false;}
    };
    d.setAttribute('aria-label',w('attrTitle'));info.setAttribute('role','status');
    d.append(el('h2','',w('attrTitle')),body,info,bar);
    d.addEventListener('close',()=>d.remove());
    S.player.pause();S.host.append(d);d.showModal();
    show(saved.length||items.length!==1?'apply':'save');
  }
  function pasteOptions(sameTrack=false){
    if(ro())return nudge();
    let source,targets;
    if(sameTrack){
      const f=S.sel.length===1&&M.find(S.doc,S.sel[0]);
      if(!f)return toast('先选一个片段，其他片段会用它的样式。');
      if(f.track.locked)return toast('请先解锁这条轨道。');
      const item=clip=>({clip,kind:f.track.kind,locked:false});
      source=item(f.clip);targets=f.track.clips.filter(c=>c.id!==f.clip.id).map(item);
      if(!targets.length)return toast('这条轨上没有其他片段。');
    }else{
      if(S.clip.length!==1)return toast('先选中一个片段，按 '+keyLabel('copy')+' 复制。');
      source=S.clip[0];targets=selection();if(!targets.length)return toast('选中要粘贴到的片段。');
    }
    const groups=attributeGroups([source,...targets]);
    if(!groups.length)return toast('这些片段没有能共用的属性。');
    const text=source.kind==='text'&&sameTrack;
    const title=sameTrack?(text?'统一这条轨的字幕样式':'应用到同轨其他片段'):'粘贴属性';
    const detail=text?'每句的文字和起止时间不变。只勾选文字样式，会保留各句的位置和动画。':'只替换勾选的属性和关键帧。关键帧按片长缩放，淡入淡出保留原秒数。';
    effectDialog(title,detail,groups,(sameTrack?'应用到另外 ':'粘贴到 ')+targets.length+(text?' 条字幕':' 个片段'),
      groups=>effect('paste',{source,groups},targets));
  }
  // 音量检查只定位，不写时间线。拉齐口播需要再确认一次。
  function audioLevels(inspect){
    if(ro())return nudge();
    const doc=S.doc,ep=S.ep,folder=S.folder,ids=S.sel.slice();
    const chosen=new Set(ids.map(id=>M.find(doc,id)?.track.id));
    const tracks=doc.tracks.filter(t=>chosen.has(t.id)&&t.kind!=='text');
    if(!tracks.length)return toast('先选中口播片段。');
    if(!inspect&&tracks.some(t=>t.locked))return toast('选中的轨道里有锁住的，请先解锁。');
    S.player.pause();
    const title=inspect?'检查口播和配乐':'拉齐口播音量',d=el('dialog','cut-dialog'),notice=el('p','ci-note','正在分析说话时的音量…');
    const cancel=btn('ci-btn','取消'),ok=btn('cut-dialog-btn','应用'),bar=el('div','cut-effect-actions');
    const examples=el('div','cut-level-changes');
    ok.disabled=true;bar.append(cancel);if(!inspect)bar.append(ok);notice.setAttribute('aria-live','polite');
    d.setAttribute('aria-label',title);d.append(el('h2','',title),
      el('p','ci-note',(inspect?'口播来自「':'按整轨调整「')+tracks.map(t=>t.name||t.id).join('」「')+
        (inspect?'」。按整轨估算，不计淡入淡出。检查不会改变音量。':'」。音量关键帧会一起调整，保留原来的起伏。')),
      notice,examples,bar);
    const valid=()=>S.visible&&S.folder===folder&&S.doc===doc&&S.ep===ep&&sameIds(ids)&&!S.liveBase&&!ro();
    const ask=fields=>S.api.cut('preset',{folder,edit:{style:inspect?'trackMix':'trackEven',...fields}});
    let ticket,timer,result;
    const stop=()=>{clearTimeout(timer);if(ticket){ask({ticket,cancel:true}).catch(()=>{});ticket=null;}};
    const poll=async()=>{
      if(!d.open||!valid()){stop();d.close();return;}
      let r;
      try{r=await ask(ticket?{ticket}:inspect?{voice:tracks.map(t=>t.id),doc:{tracks:doc.tracks.filter(t=>t.kind!=='text'),media:doc.media}}:{doc:{tracks,media:doc.media}});}
      catch{stop();r={message:'没能读取声音，请检查素材后再试。'};}
      ticket=r.ticket;
      if(!d.open||!valid()){stop();d.close();return;}
      if(ticket){timer=setTimeout(poll,250);return;}
      if(r.message){notice.textContent=r.message;cancel.textContent='关闭';return;}
      if(inspect){
        notice.textContent=r.advice;cancel.textContent='关闭';
        if(r.gap!=null)examples.append(el('strong','',Math.abs(r.gap)<0.05?'说话声和背景声一样响。':
          '说话声比背景声'+(r.gap<0?'低':'高')+' '+Math.abs(r.gap).toFixed(1)+' 分贝。'));
        const meter=(label,value)=>{if(value!=null)examples.append(el('span','',label+'约 '+value.toFixed(1)+' LUFS'));};
        meter('口播',r.voice);meter('说话时的背景声',r.other);meter('停顿时的背景声',r.pause);
        if(r.ranges.length){
          examples.append(el('p','ci-note','这 '+r.ranges.length+' 处可能听不清。点时间回到相应位置。'));
          const list=el('div','cut-level-list');
          for(const part of r.ranges){
            const jump=btn('ci-btn cut-level-jump',M.timecode(part.start,doc.canvas.fps)+' 至 '+M.timecode(part.end,doc.canvas.fps)+
              '　口播最低时'+(part.gap<0?'低':'高')+' '+Math.abs(part.gap).toFixed(1)+' 分贝');
            jump.onclick=()=>{d.close();if(!valid())return toast('时间线有变动，请重新检查。');S.player.seek(snapFrame(part.start));focusTl();};
            list.append(jump);
          }
          examples.append(list);
        }
        return;
      }
      result=r.edits;
      notice.textContent='共 '+r.total+' 段，调整 '+result.length+' 段。'+(r.missing?'有 '+r.missing+' 份素材读不出声音，已跳过。':'其他片段保持原样。');
      for(const e of result.slice(0,5)){
        const row=el('div','cut-level-row');
        row.append(el('span','',M.find(doc,e.id).clip.media.split('/').pop()),el('span','',e.at.toFixed(2)+' 秒'),el('strong','',(e.db>0?'+':'')+e.db.toFixed(1)+' dB'));
        examples.append(row);
      }
      if(result.length>5)examples.append(el('p','ci-note','另外 '+(result.length-5)+' 段也会一起调整。'));
      ok.disabled=false;ok.textContent='调整 '+result.length+' 段';
    };
    ok.onclick=()=>{
      d.close();
      if(!result||!valid())return toast('时间线有变动，请重新分析。');
      const change=new Map(result.map(e=>[e.id,e])),next=M.clone(doc);
      for(const t of next.tracks)for(const c of t.clips){
        const e=change.get(c.id);if(!e||e.track!==t.id)continue;
        c.volume=e.volume;if(e.keys)c.keys={...c.keys,volume:e.keys};
      }
      commit(next,'拉齐了 '+result.length+' 段口播音量',true);toast('音量已调整，可以一次撤销。');
    };
    cancel.onclick=()=>d.close();d.addEventListener('close',()=>{stop();d.remove();});
    d.addEventListener('keydown',e=>e.stopPropagation());S.host.append(d);d.showModal();cancel.focus();poll();
  }
  function trackEffect(style){
    if(ro())return nudge();
    const motion=style==='trackMotion',doc=S.doc,ep=S.ep,ids=S.sel.slice(),track=M.find(doc,ids[0])?.track;
    if(!track||ids.some(id=>M.find(doc,id)?.track!==track))return toast('请在同一条轨上选片段');
    if(track.locked)return toast('这条轨锁住了，请先解锁');
    const title=motion?'整轨推拉':'口播时压低音量',d=el('dialog','cut-dialog cut-track-fx');
    const ok=btn('cut-dialog-btn','应用'),cancel=btn('ci-btn','取消'),summary=el('p','ci-note');
    d.setAttribute('aria-label',title);summary.setAttribute('role','status');ok.disabled=true;
    const target=track.name||track.id;d.append(el('h2','',title),el('p','ci-note',motion?'给「'+target+'」上的图片和定格加动画。':'有人说话的片段里压低「'+target+'」的声音，结束后自动恢复。'));
    const opt={track:track.id},fields=[];
    function field(label,key,value,options,min,max,step){
      const row=el('label','cut-track-row'),f=el(options?'select':'input','ci-text');
      if(options)for(const [v,label] of options){const item=el('option','',label);item.value=v;f.append(item);}
      else{f.type='number';f.min=min;f.max=max;f.step=step;f.required=true;}
      f.value=value;f.name=key;f.setAttribute('aria-label',label);fields.push(f);
      row.append(el('span','',label),f);d.append(row);return f;
    }
    function check(label,key){
      const row=el('label','cut-group'),f=el('input');f.type='checkbox';f.name=key;fields.push(f);
      row.append(f,el('span','',label));d.append(row);
    }
    let mode,keep;
    if(motion){
      mode=field('动画','mode','alternate',[['alternate','慢推慢拉交替'],['push','慢推'],['pull','慢拉'],['pan','左右平移']]);
      field('放大到（%）','zoom',106,null,101,150,1);
      keep=field('固定位置','keep','center',[['center','画面中心'],['top','上边不动'],['bottom','下边不动']]);
      check('视频片段也加动画','every');
    }else{
      const lanes=doc.tracks.filter(t=>t!==track&&t.kind!=='text'&&!t.muted&&t.clips.some(c=>
        !c.hidden&&!c.freeze&&!c.solid&&(c.volume!==0||c.keys?.volume)&&doc.media[c.media]?.has_audio!==false));
      if(!lanes.length)return toast('请先把口播放到另一条有声音的轨上');
      const first=lanes.find(t=>/口播|旁白|解说|配音|人声|voice/i.test(t.name))||lanes[0];
      field('口播在哪条轨','voice',first.id,lanes.map(t=>[t.id,t.name||t.id]));
      field('压低多少分贝','db',16,null,1,60,1);
      field('音量变化用时（秒）','ramp',.4,null,.05,5,.01);
      field('两端各留（秒）','viola',.2,null,0,5,.01);
      field('间隔短于几秒不恢复','hold',.6,null,0,30,.1);
    }
    check(motion?'替换已有的大小和位置关键帧':'替换已有的音量关键帧','replace');
    const bar=el('div','cut-effect-actions');bar.append(cancel,ok);d.append(summary,bar);
    let token=0,timer,preview=null;
    const valid=()=>S.visible&&S.doc===doc&&S.ep===ep&&sameIds(ids)&&!S.liveBase&&!ro();
    function update(){
      const turn=++token;clearTimeout(timer);ok.disabled=true;preview=null;
      if(motion)keep.disabled=mode.value==='pan';
      for(const f of fields){
        if(!f.checkValidity()){summary.textContent='请检查输入的数值。';return;}
        opt[f.name]=f.type==='checkbox'?f.checked:f.type==='number'?Number(f.value):f.value;
      }
      if(motion)opt.zoom/=100;else opt.db*=-1;
      summary.textContent='正在核对片段…';
      timer=setTimeout(async()=>{
        const tracks=doc.tracks.filter(t=>t===track||t.id===opt.voice);
        const edit={style,options:{...opt},doc:{tracks,canvas:doc.canvas,media:doc.media}};
        let r;
        try{r=await S.api.cut('preset',{folder:S.folder,edit});}
        catch{r={message:'这次没算出来，请重新打开再试。'};}
        if(!d.open||token!==turn)return;
        if(!valid()){summary.textContent='时间线有变动，请重新选择。';return;}
        if(r.message){summary.textContent=r.message;return;}
        preview=r;ok.disabled=false;
        summary.textContent='会改 '+r.keys.length+' 个片段。'+(r.skipped?'跳过 '+r.skipped+' 个片段。':'')+(r.overwritten?'其中 '+r.overwritten+' 段会替换关键帧。':'');
      },140);
    }
    ok.onclick=()=>{
      if(!preview||!valid()){d.close();return toast('时间线有变动，请重新选择。');}
      const change=new Map(preview.keys.map(c=>[c.id,c.keys])),next=M.clone(doc);
      for(const c of next.tracks.find(t=>t.id===track.id).clips)if(change.has(c.id))c.keys=change.get(c.id);
      d.close();commit(next,title);toast('已改 '+change.size+' 个片段，可一步撤销');
    };
    cancel.onclick=()=>d.close();d.addEventListener('close',()=>{clearTimeout(timer);d.remove();});
    d.addEventListener('input',update);S.host.append(d);d.showModal();update();
  }
  async function speedRamp(cid,mode,points){
    const doc=S.doc,ep=S.ep,folder=S.folder,ids=S.sel.slice();
    if(!doc||ro()||S.liveBase||S.conflict||!ids.includes(cid))return;
    const hit=M.find(doc,cid);
    if(!hit||hit.track.locked)return;
    S.player.pause();
    const edit={style:'speedRamp',cid,mode,points,doc:{canvas:doc.canvas,tracks:doc.tracks}};
    let result;
    try{result=await S.api.cut('preset',{folder,edit});}
    catch{result={message:'选中的片段不支持曲线变速，时间线保持原样。'};}
    if(!S.visible||S.folder!==folder||S.doc!==doc||S.ep!==ep||!sameIds(ids)||ro()||S.liveBase||S.conflict)return;
    if(result.message)return toast(result.issue==='rampChanged'?root.CutLive.w('rampChanged'):result.message);
    const next=M.clone(doc),target=M.find(next,result.parts[0].id),count=result.replaceCount||1;
    if(!target||target.track.id!==hit.track.id||count>1&&(
        result.parts.length!==count||result.parts.some((part,i)=>target.track.clips[target.index+i]?.id!==part.id)||
        ids.some(id=>!result.parts.some(part=>part.id===id))))return toast(root.CutLive.w('rampChanged'));
    target.track.clips.splice(target.index,count,...result.parts);
    S.sel=result.parts.map(x=>x.id);
    // 各段总时长没变，字幕、标记、其他轨道保持原时间，不做第二次联动。
    commit(next,'曲线变速',true);
    S.tracks.select(S.sel);
  }
  // 从发出去到改完算一次正在改（同 timelineEdit）：移关键帧松手以后要算一下，这期间 peek 不换上别人的新版
  async function effect(...a){S.editing=(S.editing||0)+1;try{return await effectNow(...a);}finally{S.editing--;}}
  async function effectNow(style,extra={},targets=null){
    if(style==='saved')return savedAttributes();
    if(style==='pasteTrack')return pasteOptions(true);
    if(style==='trackEven'||style==='trackMix')return audioLevels(style==='trackMix');
    if(style==='trackMotion'||style==='trackDuck')return trackEffect(style);
    const doc=S.doc,ep=S.ep,ids=S.sel.slice(),jump=style==='next'||style==='prev';
    if(!jump&&ro())return nudge();
    const items=targets||selection();if(!items.length)return toast('请先选中片段。');
    if(jump)S.player.pause();
    const at=style==='curve'?extra.time:S.player.time;
    let r;try{r=await S.api.cut('preset',{folder:S.folder,edit:{...extra,style,items,at}});}
    catch(e){if(S.doc===doc)toast('没有改动。'+plain(e));return;}
    if(!S.visible||S.ep!==ep||S.doc!==doc||!sameIds(ids)||S.liveBase)return;
    if(r.conflict)return effectDialog('替换已有关键帧？',r.message+'其他属性不变。',[],'替换',()=>effect(style,{...extra,replace:true}));
    if(r.message){if(style==='keymove')S.player.seek(extra.old);return toast(r.message);}
    if(jump){if(S.player.time===at){S.player.seek(r.time);S.tracks.setTime(r.time,true);}return;}
    commitEffects(doc,r,style,extra);
  }
  function commitEffects(doc,r,style,extra){
    const byId=new Map(r.clips.map(c=>[c.id,c])),d=M.clone(doc);
    for(const t of d.tracks)t.clips=t.clips.map(c=>byId.get(c.id)||c);
    const label=style==='curve'?extra.label:style==='keymove'?'移动了关键帧':'给 '+r.count+' 个片段应用了「'+r.label+'」';
    commit(d,label);toast(label);
  }
  function paste(){
    const job=pendingCut;
    if(job){
      const {folder,ep,gen}=S;
      return job.ready.then(()=>{
        if(job.items&&job.items===S.clip&&S.folder===folder&&S.ep===ep&&S.gen===gen&&!pendingCut)return paste();
      });
    }
    if(!S.clip.length||!S.doc)return;
    const items=S.clip,ids=S.sel.slice(),magnet=S.magnet;
    const at=S.player.time===S.player.duration?S.player.duration:T();
    const edit={style:'copyClips',doc:{tracks:S.doc.tracks},items,at,magnet,linked:magnet&&S.linked};
    return timelineEdit(edit,(doc,r)=>{
      if(items!==S.clip||!sameIds(ids))return;
      const media={...doc.media};
      for(const {clip,info} of items)if(info&&!Object.hasOwn(media,clip.media))media[clip.media]=M.clone(info);
      S.sel=r.made;
      commit({...doc,media,tracks:r.tracks},'粘贴了 '+r.made.length+' 个片段',true);
      S.tracks.select(r.made);drawSide();
    });
  }
  async function autoCrop(ids){
    const {doc,folder,ep,gen}=S;
    const current=()=>S.visible&&S.gen===gen&&S.folder===folder&&S.doc===doc&&S.ep===ep&&sameIds(ids)&&!ro()&&!S.liveBase&&!S.conflict;
    if(!doc||!ids.length||!current())return;
    S.player.pause();
    await flush();
    if(!current())return;
    const {file,hash}=S,revision=doc.revision,failed=()=>toast(W0('cropAutoFail'));
    if(S.failed||!file||!hash)return failed();
    const valid=()=>current()&&S.file===file&&S.hash===hash&&!saving()&&!S.failed&&S.doc.revision===revision;
    const ask=fields=>S.api.cut('preset',{folder,edit:{style:'autoCrop',...fields}});
    let ticket;
    try{
      while(valid()){
        const r=await ask(ticket?{ticket}:{file,hash,revision,ids});
        ticket=r.ticket;
        if(!valid())return;
        if(ticket){await new Promise(done=>setTimeout(done,180));continue;}
        if(!r.crops)return failed();
        const next=M.clone(doc),edges=['l','r','t','b'];
        let changed=false;
        for(const id of ids){
          const f=M.find(next,id),crop=r.crops[id];
          if(!f||f.track.locked||f.track.kind!=='video'||!crop||!edges.every(k=>Number.isFinite(crop[k])&&crop[k]>=0&&crop[k]<=.47))return failed();
          if(edges.some(k=>crop[k]!==(f.clip.crop?.[k]||0))){f.clip.crop=crop;changed=true;}
        }
        if(!changed)return toast(W0('cropAutoSame'));
        return commit(next,W0('cropAuto'),true);
      }
    }catch{if(valid())failed();}
    finally{if(ticket)ask({ticket,cancel:true}).catch(()=>{});}
  }
  function singleKey(ids,prop,at,remove,label){
    S.player.pause();
    const selected=new Set(ids);
    const tracks=S.doc.tracks.map(t=>({...t,clips:t.clips.filter(c=>selected.has(c.id))})).filter(t=>t.clips.length);
    return timelineEdit({style:'singleKey',doc:{tracks},ids:[...ids],prop,at,remove},(doc,r)=>{
      if(!r.clips?.length)return;
      const incoming=new Map(r.clips.map(c=>[c.id,c])),next=M.clone(doc);
      for(const t of next.tracks)t.clips=t.clips.map(c=>incoming.get(c.id)||c);
      commit(next,label,true);
    });
  }
  // 定格（同剪映）：选中的画面片段（没选就是主轨上播放头压着的那一段）在播放头这一帧停 3 秒
  function freeze(){const ids=(S.sel.length?S.sel:pickUnderHead()).filter(id=>{const f=M.find(S.doc,id);return f&&f.track.kind==='video';});if(!ids.length)return toast('先选一个画面片段');
    const at=T();S.player.pause();
    return timelineEdit({style:'freeze',doc:{tracks:S.doc.tracks},id:ids[0],at,linked:S.magnet&&S.linked},(doc,r)=>{
      commit({...doc,tracks:r.tracks},'定格了一帧',true);
      S.sel=[r.id];S.tracks.select(S.sel);drawSide();
    });
  }
  // 倒放（同剪映）：选中的画面片段倒着放。先给要倒放的那段素材做一份倒着放的副本（主进程 reverse.cjs），做好之前预览停在开头那一帧
  function reverse(){const ids=videoSel().filter(id=>{const c=M.find(S.doc,id).clip;return c.media&&!c.freeze;});if(!ids.length)return toast('先选有素材的画面片段（图片和定格不能倒放）');
    const on=!ids.every(id=>M.find(S.doc,id).clip.reverse);commit(M.setReverse(S.doc,ids,on,{magnet:S.magnet}),on?'倒放':'取消倒放');makeReversed();}
  // 文件里要倒放、还没有副本的段（用户刚点的，或者 AI 在文件里写了 reverse）：一段一段做，做好记进 media[素材].reversed
  // 一份做不成，别的照做；没做成的记下原因（S.reverseWhy），导出时照它说
  async function makeReversed(pending){if(S.reversing||!S.doc||ro())return;const folder=S.folder,ep=S.ep,failed=new Map(),key=w=>M.needKey(w)+w.from+'|'+w.len;S.reverseWhy=null;let needs=M.reverseNeeds(S.doc,S.posts,pending);if(!needs.length)return;S.reversing=true;
    try{while(folder===S.folder&&ep===S.ep){const w=needs.find(x=>!failed.has(key(x)));if(!w)break;R.stageNote.textContent='正在做倒放…';R.stageNote.classList.remove('hidden');
        // 显卡编码都用不了时 reverse.cjs 自己改用处理器做，不再问用户；连处理器编码也没有才做不成，照它的原因说
        let r;try{r=await S.api.cut('reverse',{folder,media:w.media,from:w.from,len:w.len,lim:w.lim});}
        catch(e){failed.set(key(w),[M.needKey(w),plain(e)]);continue;}
        if(folder!==S.folder||ep!==S.ep||ro()||S.conflict||S.liveBase)break;const d=M.clone(S.doc);const m=d.media[w.media]||(d.media[w.media]={kind:'video',width:0,height:0,duration:mediaDuration(w.media),has_audio:true});
        M.keepReversed(m,r,w);S.doc=d;setDoc(d);save();needs=M.reverseNeeds(S.doc,S.posts,pending);
        if(needs.some(x=>key(x)===key(w)))failed.set(key(w),[M.needKey(w),'没查出原因。把「倒放」关了再开试试，还不行就给片段换份素材，或先取消倒放。']);}   // 同一段做过还缺，再做也一样
      if(failed.size&&folder===S.folder&&ep===S.ep){S.reverseWhy=new Map(failed.values());say('bad','倒放没做成：'+[...S.reverseWhy.values()][0]);}}
    finally{S.reversing=false;R.stageNote.classList.add('hidden');}}
  // 替换素材（同剪映「替换片段」）：位置、长短、变速和样子都不变，换成项目里另一个素材，从它开头用起；新素材不够长时不动原来的片段
  function replaceMedia(id,kind){if(!S.mediaItems)return toast('还在找项目里的素材，过一会儿再试');
    const items=S.mediaItems.filter(x=>x.kind!=='subtitle'&&(kind==='audio'?x.kind==='audio':x.kind!=='audio'));if(!items.length)return toast(kind==='audio'?'项目里没有别的音频':'项目里没有别的视频和图片');
    const before=S.doc,folder=S.folder,ep=S.ep;
    const current=()=>S.visible&&S.doc===before&&S.ep===ep&&S.folder===folder&&!ro()&&!S.conflict&&!S.liveBase;
    const d=el('dialog','cut-dialog cut-pick');d.setAttribute('aria-label','替换素材');d.append(el('h2','','换成哪个素材'));const list=el('div','cut-pick-list');
    const search=el('input','ci-text cut-replace-search'),field=el('label','cut-replace-start',W0('replaceStartSeconds'));
    search.type='search';search.placeholder=W0('replaceSearch');search.setAttribute('aria-label',search.placeholder);
    const offset=el('input','ci-num cut-replace-in');offset.type='number';offset.min='0';offset.step='any';offset.value='0';offset.required=true;
    const advice=el('p','ci-note',W0('replaceStartHint'));advice.setAttribute('role','status');
    field.append(offset);d.append(field,advice,search);
    offset.oninput=()=>{advice.textContent=W0('replaceStartHint');offset.removeAttribute('aria-invalid');};
    function choice(it){
      const b=btn('cut-pick-row','');b.append(el('span','cut-pick-name',it.rel.split('/').pop()),el('span','cut-pick-path',it.rel));
      b.onclick=async()=>{
        const start=offset.valueAsNumber;
        if(!offset.validity.valid||!Number.isFinite(start)||start<0||(it.kind==='image'&&start!==0)){
          advice.textContent=W0('replaceStartBad');offset.setAttribute('aria-invalid','true');offset.focus();offset.select();return;
        }
        d.close();
        if(!current())return;
        const f=M.find(before,id);
        if(!f||f.track.locked)return;
        const info=await probe(it.rel,it.kind);
        if(!current())return;
        if(!info||it.kind!=='image'&&!(info.duration>0))return toast('这个文件读不出来');
        const meta={...before.media[it.rel],...info,kind:it.kind};
        const doc={media:{[f.clip.media]:before.media[f.clip.media]},tracks:[{...f.track,clips:[f.clip]}]};
        await timelineEdit({style:'swapClip',doc,id,media:it.rel,info:meta,start},(snapshot,r)=>{
          if(!r.clip||r.clip.id!==id||r.clip.media!==it.rel)return;
          const next=M.clone(snapshot),hit=M.find(next,id);
          next.media[it.rel]=meta;
          hit.track.clips[hit.index]=r.clip;
          S.mediaDur.set(it.rel,info.duration);
          // 换素材不会改变剪点，挂在这一段上的字幕和声音不按新入点重新定位。
          commit(next,'替换了素材「'+it.rel.split('/').pop()+'」',true);
        });
      };
      return b;
    }
    function filter(){
      const q=search.value.trim().toLowerCase().replaceAll('\\','/');
      const hits=items.filter(it=>it.rel.toLowerCase().includes(q));
      list.replaceChildren();
      if(!hits.length){list.append(el('p','ci-note',W0('replaceNone')));return;}
      const more=btn('ci-btn cut-pick-more',W0('replaceMore'));
      let i=0;
      function page(){
        const from=i,end=Math.min(i+100,hits.length);
        more.remove();
        while(i<end)list.append(choice(hits[i++]));
        if(i<hits.length)list.append(more);
        if(from)list.children[from].focus();
      }
      more.onclick=page;page();
    }
    search.oninput=filter;filter();
    const x=btn('cut-ex-cancel','取消');x.onclick=()=>d.close();const foot=el('div','cut-ex-foot');foot.append(x);d.append(list,foot);d.addEventListener('close',()=>d.remove());d.addEventListener('keydown',e=>e.stopPropagation());S.host.append(d);d.showModal();}
  function updateShots(c){
    if(ro())return nudge();
    S.player.pause();
    const doc=S.doc,ep=S.ep,folder=S.folder,ids=S.sel.slice();
    const d=el('dialog','cut-dialog cut-find'),path=el('input','ci-text'),info=el('p','ci-note');
    const apply=btn('cut-dialog-btn','核对镜头'),cancel=btn('ci-btn','取消'),bar=el('div','cut-effect-actions');
    const title='按镜号更新画面';
    d.setAttribute('aria-label',title);
    path.setAttribute('aria-label','新版剪辑表在项目里的位置');
    // 留空时由后台在素材同一文件夹里找最新一版的表，找到后填进来
    path.placeholder='正在找最新一版的剪辑表';
    info.setAttribute('aria-live','polite');
    bar.append(cancel,apply);
    d.append(el('h2','',title),el('p','ci-note','新版剪辑表在项目里的位置'),path,info,bar);
    const valid=()=>d.open&&S.visible&&S.folder===folder&&S.ep===ep&&S.doc===doc&&!S.liveBase&&!ro()&&sameIds(ids);
    let checked=null,version=0;
    const reset=()=>{version++;checked=null;apply.disabled=!path.value.trim();apply.textContent='核对镜头';info.textContent='先核对镜号和时长，确认后才会替换画面。';};
    async function verify(){
      const v=++version;
      apply.disabled=true;info.textContent='正在核对镜号和时长…';
      const tracks=doc.tracks.filter(t=>t.kind==='video').map(({id,kind,locked,clips})=>({id,kind,locked,
        clips:clips.map(({id,media,shot,shot_source,in:inn,duration,speed,freeze})=>({id,media,shot,shot_source,in:inn,duration,speed,freeze}))}));
      const edit={style:'shotRows',rows:path.value.trim(),selected:c.id,doc:{media:doc.media,tracks}};
      let r;
      try{r=await S.api.cut('preset',{folder,edit});}catch{r={message:'没能读取新版剪辑表，请核对文件位置。'};}
      if(!d.open||version!==v)return;
      if(!valid()){d.close();return toast('时间线有变动，请重新选择镜头。');}
      apply.disabled=false;
      path.placeholder='';
      if(r.rows&&!path.value.trim())path.value=r.rows;
      if(r.message){info.textContent=r.message;return;}
      checked=r;
      info.textContent='把「'+r.old.split('/').pop()+'」换成「'+r.media.split('/').pop()+'」，共 '+r.count+' 个镜头、'+r.edits.length+' 段画面。保留剪点、音轨、字幕和其他素材。';
      apply.textContent='更新 '+r.edits.length+' 段画面';
    }
    cancel.onclick=()=>d.close();path.oninput=reset;
    apply.onclick=()=>{
      if(!valid()){d.close();return toast('时间线有变动，请重新选择镜头。');}
      if(!checked)return verify();
      const next=M.clone(doc),changes=new Map(checked.edits.map(e=>[e.id,e]));
      next.media[checked.media]=checked.info;
      for(const t of next.tracks)if(t.kind==='video')for(const clip of t.clips){
        const e=changes.get(clip.id);
        if(e&&e.track===t.id){clip.media=e.media;clip.in=e.in;clip.shot_source=e.shot_source;if(e.shot!==undefined)clip.shot=e.shot;}
      }
      d.close();commit(next,'按镜号更新了 '+checked.edits.length+' 段画面',true);
    };
    d.addEventListener('keydown',e=>{e.stopPropagation();if(e.target===path&&e.key==='Enter'&&!e.isComposing){e.preventDefault();apply.click();}});
    d.addEventListener('close',()=>d.remove());S.host.append(d);d.showModal();cancel.focus();verify();
  }
  function videoSel(){return M.findMany(S.doc,S.sel).filter(f=>f.track.kind==='video').map(f=>f.clip.id);}
  function mirror(){const ids=videoSel();if(!ids.length)return toast('先选画面片段');const f=M.find(S.doc,ids[0]);commit(M.setProps(S.doc,ids,{flip_h:!f.clip.flip_h},{magnet:S.magnet}),'镜像');}
  function rotate(){const ids=videoSel().concat(S.sel.filter(id=>{const f=M.find(S.doc,id);return f&&f.track.kind==='text';}));if(!ids.length)return toast('先选画面或文字片段');
    let d=S.doc;for(const id of ids){const c=M.find(d,id).clip;const v=((Math.round(M.valueAt(c,'rotation',T())/90)*90+90+180)%360+360)%360-180;d=M.setValue(d,[id],'rotation',v,T(),{magnet:S.magnet});}commit(d,'顺时针转 90°');}
  // 转场：素材栏点一下加在播放头最近的那个分割点上（主轨优先），或者拖到时间线上某个分割点附近
  function cutNear(t,trackId){const tracks=trackId?S.doc.tracks.filter(x=>x.id===trackId):S.doc.tracks.filter(x=>x.kind==='video').sort((a,b)=>(b.main?1:0)-(a.main?1:0));let best=null;
    for(const tr of tracks){if(tr.kind!=='video'||tr.locked)continue;for(let i=0;i+1<tr.clips.length;i++){const a=tr.clips[i],b=tr.clips[i+1];const cut=a.start+a.duration;if(Math.abs(b.start-cut)>1e-3)continue;const d=Math.abs(cut-t);if(!best||d<best.d-1e-9)best={d,a,cut};}if(best&&!trackId&&tr.main&&best.d<2)break;}
    return best;}
  async function spreadTransition(id,mode){
    if(ro())return nudge();
    const doc=S.doc,ep=S.ep,f=M.find(doc,id),tr=f?.clip.transition;
    if(!tr||S.trans!==id)return;
    const clear=mode==='clear',valid=()=>S.visible&&S.doc===doc&&S.ep===ep&&S.trans===id&&!S.liveBase&&!ro();
    const {kind,locked,clips}=f.track;
    const track={kind,locked,clips:clips.map(({id,start,duration,hidden,transition})=>({id,start,duration,hidden,transition}))};
    const edit={style:'transitions',track,kind:clear?'none':tr.kind,duration:tr.duration,replace:mode==='replace'};
    let r;
    try{r=await S.api.cut('preset',{folder:S.folder,edit});}
    catch{if(valid())toast('没能核对这条轨的切点，请再试一次。');return;}
    if(!valid())return;
    if(r.message)return toast(r.message);
    const n=r.edits.length,name=f.track.name||'画面轨';
    const prompt=clear?'清除「'+name+'」上的 '+n+' 个转场？':'给「'+name+'」上的 '+n+' 个切点加'+r.label+'？';
    const detail=clear?'片段位置和时长不变。':('时长 '+tr.duration+' 秒。'+(r.replaced?'会替换其中 '+r.replaced+' 个转场。':'已有转场都保留。')+'跳过空隙和隐藏的片段。');
    effectDialog(prompt,detail,[],clear?'清除转场':'应用',()=>{
      if(!valid())return toast('时间线有变动，请重新选择。');
      const changes=new Map(r.edits.map(x=>[x.id,x.value])),next=M.clone(doc);
      for(const clip of next.tracks.find(t=>t.id===f.track.id).clips){
        if(!changes.has(clip.id))continue;
        if(clear)delete clip.transition;else clip.transition=changes.get(clip.id);
      }
      if(clear){S.trans=null;S.tracks.selectTrans(null);}
      const label=clear?'清除了 '+n+' 个转场':'给 '+n+' 个切点加了'+r.label;
      commit(next,label);toast(label+'，可以一步撤销');
    });
  }
  // 一键动画的小预览要的演示片段：cut 插件按同一份预设算一次，记在页面里；到了再重画属性栏
  let demoCache=null,demoAsk=null,demoFail=0;
  function demos(){if(demoCache)return demoCache;if(!demoAsk&&S.api&&S.folder&&Date.now()-demoFail>30000){demoAsk=S.api.cut('preset',{folder:S.folder,edit:{style:'demos'}}).then(r=>{if(r&&r.anim){demoCache=r;if(S.inspector&&S.side==='props')drawSide();}else{demoAsk=null;demoFail=Date.now();}}).catch(()=>{demoAsk=null;demoFail=Date.now();});}return null;}
  // 加特效：同一种已有的换成新的，接在后面，最多 8 个；没选画面片段时加到播放头下主轨（没有就最上面一条画面轨）的那段
  function addEffects(list,label){if(ro())return nudge();let ids=videoSel();
    if(!ids.length){const tracks=S.doc.tracks.filter(t=>t.kind==='video'&&!t.locked&&!t.hidden).sort((a,b)=>(b.main?1:0)-(a.main?1:0));for(const t of tracks){const c=M.clipAt(t,T());if(c){ids=[c.id];break;}}}
    if(!ids.length)return toast('先选中一段画面，或者把播放头放到画面上');
    let d=S.doc;for(const id of ids){const f=M.find(d,id);if(!f||f.track.locked)continue;const kinds=new Set(list.map(e=>e.kind));
      d=M.setProps(d,[id],{effects:(f.clip.effects||[]).filter(e=>!kinds.has(e.kind)).concat(list.map(e=>({...e}))).slice(-8)},{magnet:S.magnet});}
    if(d===S.doc)return toast('选中的片段在锁住的轨上');
    commit(d,'加了特效「'+label+'」');S.trans=null;S.tracks.selectTrans(null);S.sel=ids;S.tracks.select(ids);if(S.inspector)S.inspector.tab.video='特效';setSide('props');toast('加了「'+label+'」，右边「特效」里能改强度、删');}
  function dropTrans(kind,t,trackId){if(ro()){nudge();return;}const hit=cutNear(t,trackId);if(!hit)return toast('转场要放在同一条画面轨上首尾相接的两段之间');
    commit(M.setTransition(S.doc,hit.a.id,kind,hit.a.transition?hit.a.transition.duration:0.5,{magnet:S.magnet}),'加了转场');S.sel=[];S.trans=hit.a.id;S.tracks.selectTrans(hit.a.id);setSide('props');}
  // 播放头动了：属性栏里打了关键帧的属性跟着显示这一刻的值（放着的时候不重画）
  let inspectTimer=0;function inspectTime(){if(S.player&&S.player.playing||!S.inspector||S.side!=='props')return;clearTimeout(inspectTimer);inspectTimer=setTimeout(()=>S.inspector.time(),120);}
  // 右键菜单（同剪映：片段上是复制、剪切、粘贴、删除、分割、定格、分离音频、隐藏片段……；空白处是粘贴）
  function contextMenu(x,y,id,t){closeMenu();const m=el('div','cut-ctx');m.setAttribute('role','menu');const f=id&&M.find(S.doc,id);
    const item=(text,key,fn,off)=>{const b=btn('','');b.setAttribute('role','menuitem');b.append(el('span','',text));if(key)b.append(el('kbd','',key));b.disabled=!!off;b.onclick=()=>{closeMenu();fn();};m.append(b);};
    const hr=()=>m.append(el('hr'));
    if(f){const k=f.track.kind,c=f.clip;
      item('复制',keyLabel('copy'),()=>copy(false));item('剪切',keyLabel('cut'),()=>copy(true));item('粘贴',keyLabel('paste'),paste,!S.clip.length);item('粘贴属性…',keyLabel('attributes'),pasteOptions,S.clip.length!==1);item('删除',keyLabel('del'),del);item('波纹删除',keyLabel('ripple'),rippleDelete,k==='text'||S.sel.length!==1||f.track.locked);hr();
      item(root.CutLive.w('attrMenu')+'…','',savedAttributes,f.track.locked);
      item(k==='text'?'统一这条轨的字幕样式…':'应用到同轨其他片段…','',()=>pasteOptions(true),S.sel.length!==1||f.track.locked||f.track.clips.length<2);
      if(k==='audio'&&S.sel.length===1){
        const off=f.track.locked||!(T()>c.start&&T()<c.start+c.duration);
        item('同步裁剪口播左端…','',()=>voiceTrim(c.id,'left'),off);
        item('同步裁剪口播右端…','',()=>voiceTrim(c.id,'right'),off);
      }
      item('分割',keyLabel('split'),split,!(T()>c.start&&T()<c.start+c.duration));
      if(k==='video'&&!c.solid){item('定格','',freeze);item(c.reverse?'取消倒放':'倒放','',reverse,!!c.freeze);item('分离音频','',detach,(!(c.volume>0)&&!c.keys?.volume?.length)||!!c.freeze);}
      if(k==='video'){item('镜像','',mirror);item('顺时针转 90°','',rotate);}
      hr();if(S.sel.length>1)item('组合',keyLabel('group'),groupSel);if(c.group)item('取消组合',keyLabel('ungroup'),ungroupSel);
      item(c.hidden?'显示片段':'隐藏片段','',()=>commit(M.setProps(S.doc,S.sel,{hidden:!c.hidden},{magnet:S.magnet}),c.hidden?'显示了片段':'隐藏了片段'));
      if(k!=='text'&&!c.solid&&S.sel.length===1)item('替换素材…','',()=>replaceMedia(c.id,k));
      if(k==='video'&&c.media&&(c.shot_source||c.shot)&&S.sel.length===1)item('按镜号更新画面…','',()=>updateShots(c),f.track.locked);
      if(k==='video'&&!c.solid){const ps=S.posts.filter(p=>p.usable&&p.kind==='replace'&&p.media===c.media&&p.from<c.in+c.duration*c.speed&&p.from+p.duration>c.in);
        if(ps.length){const off=new Set([...(S.doc.post_off||[]),...(c.post_off||[])]);const allOff=ps.every(p=>off.has(p.id));hr();
          item(allOff?'这段用修过的':'这段用原片','',()=>setRaw([c.id],ps.map(p=>p.id),!allOff));}}}
    else{item('粘贴',keyLabel('paste'),()=>{S.player.seek(snapFrame(t));paste();},!S.clip.length);item('添加标记',keyLabel('mark'),()=>{S.player.seek(snapFrame(t));addMarker();});}
    S.host.append(m);const r=m.getBoundingClientRect();m.style.left=Math.min(x,innerWidth-r.width-6)+'px';m.style.top=Math.min(y,innerHeight-r.height-6)+'px';
    setTimeout(()=>document.addEventListener('pointerdown',menuAway,true),0);S.menu=m;}
  function menuAway(e){if(S.menu?.classList.contains('cut-review-menu')&&R.review.contains(e.target)){e.preventDefault();return;}if(S.menu&&!S.menu.contains(e.target))closeMenu();}
  function closeMenu(){if(S.menu){S.menu.remove();S.menu=null;}document.removeEventListener('pointerdown',menuAway,true);}
  // 视频后期那边修好的段（post.cjs）：每 5 秒读一次（没变的文件它不重算），变了就重画片段上的标记、重放预览
  async function loadPosts(force){if(!S.folder||!S.visible)return;if(!force&&Date.now()-S.postAt<5000)return;S.postAt=Date.now();const folder=S.folder;
    let r;try{r=await S.api.cut('post',{folder});}catch{return;}if(folder!==S.folder)return;const list=(r&&r.pieces)||[];S.raw=(r&&r.raw)||[];askMoved(folder,r&&r.asked||[]);if(!(r&&r.asked||[]).length)askShort(folder,list,!!(r&&r.gave));
    const key=JSON.stringify(list.map(p=>[p.id,p.media,p.usable,p.state,p.output,p.from,p.duration,p.out_from,p.conflict,p.hold,p.early,p.until,p.asked]));if(key===S.postKey)return;S.postKey=key;S.posts=list;
    S.player.setPosts(list);S.tracks.build();makeReversed();drawSide();if(S.libTab==='media')drawLib();
    const clash=[...new Set(list.filter(p=>p.conflict&&p.conflict.length).map(p=>p.id.slice(0,3)+'「'+(p.name||p.id.slice(4)||p.id)+'」'))];if(clash.length)say('warn','后期页里有几件改的是同一段画面（'+clash.join('、')+'），一次只能放一件，现在先放着原片。请'+violaName()+'把这几处合成一件重做，做好点「用这一版」，旧的会自己让开。');}
  // 项目是搬来的：以前在后期页选过「用这一版」，这台电脑上没有记录（post-moved.cjs）。打开时问一次，一次全确认；没确认的，出片时会再拦下来说
  const movedNames=list=>list.slice(0,5).map(x=>'「'+x.name+'」'+(x.file?'（'+x.file+'）':'')).join('、');
  function askMoved(folder,list){const key=folder+'|'+(S.ep&&S.ep.id);if(!list.length||!S.doc||S.askedMoved===key||S.laterMoved===folder)return;
    if(R.bar&&!R.bar.classList.contains('hidden')&&(R.bar.querySelector('.cut-bar-btn')||R.bar.classList.contains('warn')||R.bar.classList.contains('bad')))return;   // 上面正等用户选别的，或者正说着一句警告（文件写坏了这类），等它过去，下一次再问
    S.askedMoved=key;
    const ids=new Set(list.map(x=>x.id)),segs=S.doc.tracks?M.rawSegs(S.doc).filter(x=>ids.has(x.id)):[],raw=new Set(segs.map(x=>x.clip)).size;   // 说了几段，点的时候就记这几段
    const names=movedNames(list)+(list.length>5?'、……和另外 '+(list.length-5)+' 处':'');
    say('warn',(list.some(x=>x.seen)?'有 '+list.length+' 处画面在后期页处理过：'+names+'。项目里记着的选择和这台电脑上的记录对不上，软件拿不准还要不要用处理好的。':'项目里记着有 '+list.length+' 处画面要用后期页处理好的：'+names+'。这台电脑上查不到你的确认记录，多半是换了电脑或项目挪过地方。')+'点「都照用」可以一次全部确认，没确认前先不能出片。'+(raw?'其中有 '+raw+' 段记着用原片，点了以后仍照旧用原片，不换成处理好的。':''),
      [['都照用',()=>confirmMoved(segs.map(x=>[x.id,x.from,x.to])).then(r=>say(r.bad?'warn':'ok',r.text),e=>say('bad',plain(e)))],['先不确认',()=>{S.laterMoved=folder;clearBar();}]]);}
  // 以前的版本没做满的后期（画面停住的录屏、声音比画面长的手机视频）：打开时问一次，一个按钮请成员重做，或者就这样用。没处理以前出片时照样拦
  async function askShort(folder,list,gave){const at=x=>String(Math.round(x*10)/10),all=new Map(list.filter(p=>p.short&&p.state==='用'&&!p.short_ok).map(p=>[p.id,p]));
    const busy=()=>R.bar&&!R.bar.classList.contains('hidden')&&(R.bar.querySelector('.cut-bar-btn')||R.bar.classList.contains('warn')||R.bar.classList.contains('bad'));
    if(!all.size&&!gave||!S.doc||S.askedShort===folder||S.shortDone===folder||busy())return;S.askedShort=folder;
    const got=await S.api.cut('post-shorts',{folder}).catch(()=>[]);if(folder!==S.folder)return;
    // 没盖满的先问，问完了再说退回旧的露出来的那几处
    const back=got.filter(r=>r.gave),rows=got.filter(r=>!r.gave);if(!rows.length&&back.length){if(busy()){S.askedShort='';return;}return askGave(folder,back,at);}
    const stacked=[...new Map(rows.filter(r=>r.me).map(r=>[r.id,r])).values()],mine=[...new Set(rows.filter(r=>!r.me).map(r=>r.id))].map(id=>all.get(id)).filter(Boolean);if(!mine.length&&!stacked.length)return;if(busy()){S.askedShort='';return;}
    const who=violaName(),n=rows.length,span=p=>p.short.map(([a,b])=>'第 '+at(a)+' 秒到 '+at(b)+' 秒').join('、');
    say('warn','有 '+n+' 处后期处理没盖满：'+rows.slice(0,3).map(r=>r.ep+' 第 '+at(r.from)+' 秒到 '+at(r.to)+' 秒（'+[r.file,...(r.who||[]).map(x=>x[0]+'「'+x[1]+'」')].join('、')+'）').join('、')+(n>3?'、……和另外 '+(n-3)+' 处':'')+'。这几秒放出来是没处理过的原画面，可能露出要遮的内容，发出去之前请先看一眼。'+(mine.some(p=>p.skew)?'这类视频以前的版本算错了时间，整段处理的位置可能提前了，请从头看一遍。':'')+'要补上的话，请让'+who+'另外做一件补上这几秒，做好点「用这一版」。旧的那件要一直留着，不要退回，别的几秒还靠它。如果点「就这样用」，成片里这几秒会看得见没处理过的原画面。',
      [['先放着',()=>{S.shortDone=folder;clearBar();}],
       ['就这样用',()=>{const told=rows.slice(0,3),more=n>told.length;return S.api.cut('post-short',{folder,less:told.flatMap(r=>r.less||[])}).then(()=>{if(folder!==S.folder)return;if(more||back.length)S.askedShort='';else S.shortDone=folder;clearBar();   // 只记说过秒数的那几处，剩下的接着问
         say('ok','记下了，这 '+told.length+' 处照现在这样用，出片时不再拦。');loadPosts(true);},e=>say('bad',plain(e)));}]]);}
  // 用户把旧的退回了，新的没有把它处理的几秒全接过去：打开时就说清哪一集第几秒，不等到出片才停
  function askGave(folder,rows,at){const {me,on}=rows[0],same=rows.filter(r=>r.me[0]===me[0]&&r.on[0]===on[0]),told=same.slice(0,3),more=rows.length>told.length,tag=x=>x[0]+'「'+x[1]+'」';
    say('warn','你退回了 '+tag(me)+'，但 '+tag(on)+'没有把 '+me[0]+' 处理的几秒全接过去：'+told.map(r=>r.ep+' 第 '+at(r.from)+' 秒到 '+at(r.to)+' 秒（'+r.file+'）').join('、')+(same.length>3?'、……和另外 '+(same.length-3)+' 处':'')+'。这几秒放出来是没处理过的原画面。到后期页给 '+me[0]+' 重新点「用这一版」就好；如果真不要它了，也可以点「就这样用」，成片里这几秒就是没处理过的原画面。',
      [['先放着',()=>{S.shortDone=folder;clearBar();}],['就这样用',()=>S.api.cut('post-short',{folder,less:told.flatMap(r=>r.less||[])}).then(()=>{if(folder!==S.folder)return;if(more)S.askedShort='';else S.shortDone=folder;clearBar();say('ok','记下了，这 '+told.length+' 处照现在这样用，出片时不再拦。');loadPosts(true);},e=>say('bad',plain(e)))]]);}
  async function confirmMoved(segs=[]){const folder=S.folder,r=await S.api.cut('post-confirm',{folder,segs});if(folder===S.folder){if(S.askedMoved&&S.askedMoved.startsWith(folder+'|')&&R.bar)clearBar();await loadPosts(true);}
    const text=[r.done.length?'已确认，这 '+r.done.length+' 处都会用处理好的画面。':'',r.left.length?'有 '+r.left.length+' 处和当时选的不一样了，这次没有照用：'+r.left.slice(0,5).map(x=>'「'+x.name+'」').join('、')+'。请到后期页看一遍再点「用这一版」。':''].filter(Boolean).join('');
    return {text,bad:r.left.length>0};}
  function groupSel(){return selectionEdit('group');}
  function ungroupSel(){return selectionEdit('ungroup');}
  function selectAll(){S.sel=S.doc.tracks.filter(t=>!t.locked).flatMap(t=>t.clips.map(c=>c.id));S.tracks.select(S.sel);drawSide();drawTools();}
  function zoom(f){if(S.tracks.userZoom)S.tracks.userZoom(S.tracks.pps*f);else S.tracks.setZoom(S.tracks.pps*f);}
  // 回看范围只在本集停留期间有效，不写进时间线，也不影响导出。
  function reviewLabel(){
    const p=S.player;if(!p||!R.review)return;
    const rate=p.playing?p.rate:1,loop=p.range?.loop;
    R.review.textContent=rate!==1?(rate<0?'倒看 ':'')+Math.abs(rate)+'×':loop?'循环':'回看';
    const marked=S.doc&&(S.reviewIn!=null||S.reviewOut!=null);
    R.review.classList.toggle('active',marked||rate!==1||!!loop);
    const label=marked?'回看 '+M.timecode(S.reviewIn??0,S.doc.canvas.fps)+' 至 '+M.timecode(S.reviewOut??p.duration,S.doc.canvas.fps):'选择回看范围和播放速度';
    R.review.title=label;R.review.setAttribute('aria-label',label);
  }
  function reviewBounds(){
    const end=S.player.pendingDoc?M.duration(S.doc):S.player.duration;
    if(S.reviewIn>=end)S.reviewIn=null;
    if(S.reviewOut>end)S.reviewOut=null;
    if(S.reviewIn==null&&S.reviewOut==null&&!S.tracks.review)return;
    S.tracks.review=S.reviewIn==null&&S.reviewOut==null?null:{start:S.reviewIn,end:S.reviewOut,length:end};
    S.tracks.drawRuler();reviewLabel();
  }
  function clearReview(){
    if(S.player.range)S.player.pause();
    S.reviewIn=S.reviewOut=null;reviewBounds();
  }
  function reviewKey(k){
    closeMenu();
    if(k==='k')return S.player.pause();
    if(!S.player.duration)return toast('先在时间线上放一个片段');
    if(k==='j'||k==='l')return S.player.shuttle(k==='j'?-1:1);
    const t=Math.min(T(),S.player.duration);
    if(k==='i'&&t>=S.player.duration)return toast('入点要在片尾之前');
    if(k==='o'&&t<=0)return toast('出点要在片头之后');
    if(S.player.range)S.player.pause();
    if(k==='i'){S.reviewIn=t;if(S.reviewOut!=null&&t>=S.reviewOut)S.reviewOut=null;}
    else{S.reviewOut=t;if(S.reviewIn!=null&&t<=S.reviewIn)S.reviewIn=null;}
    reviewBounds();toast((k==='i'?'入点 ':'出点 ')+M.timecode(t,S.doc.canvas.fps));
  }
  function playReview(start,end,rate,loop){
    const p=S.player;end=Math.min(end,p.duration);
    if(!(end>start))return toast('请先选一段回看');
    p.pause();p.play(rate,{start,end,loop});
    if(!S.tracks.whole)S.tracks.reveal(p.t0);
  }
  function loopReview(){
    if(S.player.range?.loop)return S.player.pause();
    if(S.reviewIn==null&&S.reviewOut==null&&S.sel.length){
      const clips=M.findMany(S.doc,S.sel).map(f=>f.clip);
      if(clips.length)return playReview(Math.min(...clips.map(c=>c.start)),Math.max(...clips.map(c=>c.start+c.duration)),1,true);
    }
    playReview(S.reviewIn??0,S.reviewOut??S.player.duration,1,true);
  }
  function memberReview(e){
    if((S.doc.revision||0)!==e.playRev||e.playTo>S.player.duration+1e-6||S.liveBase||saving())return toast('时间线有变动，请让成员重新选一段');
    S.reviewIn=e.playFrom;S.reviewOut=Math.min(S.player.duration,e.playTo);reviewBounds();
    playReview(S.reviewIn,S.reviewOut,e.playRate,e.repeat);
  }
  function reviewMenu(){
    if(S.menu?.classList.contains('cut-review-menu'))return closeMenu();
    closeMenu();if(!S.doc)return;
    const m=el('div','cut-ctx cut-review-menu'),p=S.player; m.setAttribute('role','menu');
    const item=(text,shortcut,fn,disabled=false)=>{
      const b=btn('','');b.setAttribute('role','menuitem');b.append(el('span','',text),el('kbd','',shortcut));b.disabled=disabled;
      b.onclick=()=>{closeMenu();R.review.focus();fn();};m.append(b);
    };
    const marked=S.reviewIn!=null||S.reviewOut!=null,tc=t=>t==null?'':M.timecode(t,S.doc.canvas.fps);
    for(const e of S.lv.ev.filter(e=>e.playRate&&e.playRev===(S.doc.revision||0)).slice(-3).reverse()){
      item('成员选的 '+tc(e.playFrom)+' 至 '+tc(e.playTo),(e.repeat?'循环 ':'')+e.playRate+'×',()=>memberReview(e));
    }
    item('设入点 '+tc(S.reviewIn),keyLabel('in'),()=>reviewKey('i'));
    item('设出点 '+tc(S.reviewOut),keyLabel('out'),()=>reviewKey('o'));
    item(p.range?.loop?'停止循环':marked?'循环回看范围':S.sel.length?'循环回看所选片段':'循环回看整集',keyLabel('loop'),loopReview);
    item('清除入点和出点',keyLabel('clear'),clearReview,!marked);m.append(el('hr'));
    item('静音倒看，连按加速',keyLabel('reverse'),()=>reviewKey('j'));item('暂停',keyLabel('pause'),()=>reviewKey('k'));
    item('正放，连按加速',keyLabel('forward'),()=>reviewKey('l'));
    S.host.append(m);const b=R.review.getBoundingClientRect(),r=m.getBoundingClientRect();
    m.style.left=Math.max(6,Math.min(b.left,innerWidth-r.width-6))+'px';m.style.top=Math.max(6,b.top-r.height-4)+'px';
    S.menu=m;document.addEventListener('pointerdown',menuAway,true);
    const items=[...m.querySelectorAll('button:not(:disabled)')];
    m.addEventListener('keydown',e=>{
      const dir=e.key==='ArrowDown'?1:e.key==='ArrowUp'?-1:0;
      if(dir){e.preventDefault();items[(items.indexOf(document.activeElement)+dir+items.length)%items.length].focus();}
      if(e.key==='Tab')closeMenu();
    });
    items[0]?.focus();
  }
  function step(dir){const f=S.doc.canvas.fps;S.player.pause();S.player.seek(Math.round((S.player.time+dir/f)*f)/f);}
  function jumpCut(dir){const t=S.player.time,cs=M.cuts(S.doc);const n=dir>0?cs.find(x=>x>t+1e-3):[...cs].reverse().find(x=>x<t-1e-3);if(n!=null){S.player.pause();S.player.seek(n);}}
  function drawTools(){if(!R.tMagnet)return;R.tMagnet.classList.toggle('on',S.magnet);R.tMagnet.setAttribute('aria-pressed',String(S.magnet));R.tSnap.classList.toggle('on',S.snap);R.tLink.classList.toggle('on',S.linked);R.tLink.setAttribute('aria-pressed',String(S.linked));R.tSnap.setAttribute('aria-pressed',String(S.snap));
    // 每次交还时间线都要恢复编辑按钮。选区、历史和轨道锁仍各自生效。
    const locked=ro()||!S.doc,one=S.doc&&S.sel.length===1&&M.find(S.doc,S.sel[0]);
    if(R.addLane)R.addLane.disabled=locked||!!S.conflict;
    for(const b of [R.tSplit,R.tTrimL,R.tTrimR,R.tFreeze,R.tReverse,R.tRotate,R.tDetach,R.tMark,R.tDissolve,R.tFind])b.disabled=locked;
    R.tUndo.disabled=locked||!S.hist.past.length;R.tRedo.disabled=locked||!S.hist.future.length;
    R.tDel.disabled=locked||(!S.sel.length&&!S.trans);R.tMirror.disabled=locked||!videoSel().length;
    R.tRipple.disabled=locked||!one||one.track.kind==='text'||!!one.track.locked;
  }
  function mediaDuration(rel){const m=S.doc&&S.doc.media[rel];if(m&&m.duration>0)return m.duration;return S.mediaDur.get(rel)||0;}
  // ---- 素材栏 ----
  function buildLib(){
    const tabs=el('div','cut-lib-tabs');R.libBody=el('div','cut-lib-body');
    const TABS=[['media','媒体'],['audio','音频'],['text','文本'],['trans','转场'],['fx','特效']];S.libTab='media';
    for(const [k,t] of TABS){const b=btn('cut-lib-tab'+(k===S.libTab?' on':''),t);b.dataset.k=k;b.onclick=()=>{S.libTab=k;for(const x of tabs.children)x.classList.toggle('on',x.dataset.k===k);drawLib();};tabs.append(b);}
    R.lib.append(tabs);
    if(root.Drop?.cutTarget){
      const add=btn('cut-import','添加素材');
      add.insertAdjacentHTML('afterbegin',svg('<path d="M10 3v14M3 10h14" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'));
      add.onclick=()=>root.Drop.pick();
      const bar=el('div','bring cut-bring hidden');bar.setAttribute('role','status');
      R.dropTarget={page:R.lib,bar,added:rels=>loadMedia(rels)};
      R.lib.append(add,bar);
    }
    R.lib.append(R.libBody);}
  let mediaRequest=0,mediaTimer=0,mediaNext=0,mediaLoading=0,mediaPoll=0;
  const archived=it=>/^(导出|成片)\/旧版\//.test(it.rel);
  function currentFirst(items){return items.filter(it=>!archived(it)).concat(items.filter(archived));}
  function refreshImages(items){
    const before=S.imageVersions||new Map(),next=new Map(),changed=new Set();
    for(const it of items)if(it.kind==='image')next.set(it.rel.toLowerCase(),it.size+'-'+it.mtime);
    for(const rel of before.keys())if(!next.has(rel))changed.add(rel);
    for(const [rel,v] of next)if(before.get(rel)!==v)changed.add(rel);
    S.imageVersions=next;
    if(changed.size){S.player?.refreshImages?.(changed);S.tracks?.refreshImages?.(changed);}
  }
  async function refreshMedia(onlyChanges){
    if(!S.folder||!S.visible||mediaLoading||(onlyChanges&&mediaPoll))return;
    const folder=S.folder,seq=++mediaRequest;
    mediaPoll=seq;
    let result;
    const cached=new Set(Array.from(S.player?.images?.keys()||[],r=>r.toLowerCase()));
    const watchImages=cached.size?S.mediaItems?.filter(it=>it.kind==='image'&&cached.has(it.rel.toLowerCase())):[];
    try{result=await S.api.cut('media',{folder,watchOutputs:true,watchImages,stamp:onlyChanges?S.mediaStamp:null});}
    catch{return;}
    finally{if(mediaPoll===seq)mediaPoll=0;}
    if(seq!==mediaRequest||S.folder!==folder||!S.visible)return;
    const items=Array.isArray(result)?result:result?.items;
    if(!Array.isArray(items))return;
    S.mediaStamp=result.stamp;
    // 保留还在的素材顺序。扫描只返回一份完整清单，也可能整份为空。
    const remaining=new Map(items.map(it=>[it.rel,it])),kept=[];
    let changed=false;
    for(const old of S.mediaItems||[]){
      const item=remaining.get(old.rel);
      if(!item||item.size!==old.size||item.mtime!==old.mtime||item.kind!==old.kind){
        S.mediaDur.delete(old.rel);
        changed=true;
      }
      if(item){kept.push(item);remaining.delete(old.rel);}
    }
    if(!changed&&!remaining.size)return;
    refreshImages(items);
    S.mediaItems=currentFirst([...remaining.values(),...kept]);
    if(!['media','audio','text'].includes(S.libTab))return;
    const top=R.libBody.scrollTop;
    drawLib();R.libBody.scrollTop=top;
  }
  // 成员放进了新的项目文件。沿用主进程的目录边界和媒体清单，不从时间线里直接拼文件路径。
  function timelineMedia(doc){
    if(!R.libBody||!doc||!S.folder||!S.visible)return;
    if(S.mediaDoc===doc)return;
    S.mediaDoc=doc;
    const used=new Set();
    for(const track of doc.tracks)for(const c of track.clips)if(c.media)used.add(c.media.replaceAll('\\','/').toLowerCase());
    if(!used.size)return;
    const missing=new Set(used);
    for(const it of S.mediaItems||[])missing.delete(it.rel.toLowerCase());
    if(!missing.size||mediaTimer)return;
    const folder=S.folder;
    mediaTimer=setTimeout(()=>{
      mediaTimer=0;
      if(!S.visible||S.folder!==folder||!S.doc)return;
      mediaNext=Date.now()+1800;
      return refreshMedia(false);
    },Math.max(180,mediaNext-Date.now()));
  }
  async function loadMedia(added=[]){
    const folder=S.folder,seq=++mediaRequest;
    mediaLoading=seq;
    if(!added.length){S.mediaItems=null;S.mediaStamp=null;drawLib();}
    let result;
    try{result=await S.api.cut('media',{folder,watchOutputs:true});}
    catch(e){if(added.length){if(seq===mediaRequest&&folder===S.folder&&S.visible)toast(plain(e));return;}result=[];}
    finally{if(mediaLoading===seq)mediaLoading=0;}
    if(folder!==S.folder||seq!==mediaRequest)return;
    S.mediaStamp=result.stamp;
    let items=currentFirst(Array.isArray(result)?result:result.items);
    if(added.length){
      const paths=new Set(added.map(s=>s.replaceAll('\\','/').toLowerCase()));
      const recent=it=>paths.has(it.rel.toLowerCase());
      const first=items.filter(recent);
      if(first.length){
        // 新复制的素材优先显示，避免排在素材区的显示上限之后。
        items=first.concat(items.filter(it=>!recent(it)));
        const kind=first.some(it=>it.kind==='image'||it.kind==='video')?'media':first.some(it=>it.kind==='audio')?'audio':'text';
        if(S.libPages)S.libPages[kind]=0;
        R.lib.querySelector('.cut-lib-tab[data-k="'+kind+'"]')?.click();
        R.libBody.scrollTop=0;
      }
    }
    refreshImages(items);S.mediaItems=items;drawLib();S.mediaDoc=null;timelineMedia(S.doc);
  }
  function drawLib(){const b=R.libBody;if(!b)return;b.replaceChildren();if(soundPart&&S.libTab!=='audio')soundPart.stop();
    function page(items,size){
      const count=Math.ceil(items.length/size);
      if(!S.libPages)S.libPages={};
      const index=S.libPages[S.libTab]=Math.min(S.libPages[S.libTab]||0,Math.max(0,count-1));
      if(count>1){
        const row=el('div','ci-btns');
        for(const [label,delta] of [['上一页',-1],['下一页',1]]){
          const change=btn('ci-btn',label);
          change.disabled=index+delta<0||index+delta>=count;
          change.onclick=()=>{S.libPages[S.libTab]=index+delta;drawLib();b.scrollTop=0;};
          row.append(change);
        }
        row.append(el('span','cut-lib-note',(index+1)+' / '+count));b.append(row);
      }
      return items.slice(index*size,(index+1)*size);
    }
    if(S.libTab==='text'){const add=btn('cut-lib-new','','新建文本');add.innerHTML=I.text+'<span>默认文本</span>';add.onclick=()=>addText();b.append(el('div','cut-lib-h','新建文本'),add);
      add.draggable=true;add.addEventListener('dragstart',e=>e.dataTransfer.setData('application/x-cut-media',JSON.stringify({kind:'text'})));
      b.append(el('div','cut-lib-note','点一下加在播放头的位置，或者拖到时间线上。'));
      const find=keyHint(btn('cut-sub-row','查找和替换字幕'),'find','查找和替换字幕');find.onclick=findText;b.append(find);
      const words=btn('cut-sub-row cut-word-entry','用已有转写稿生成字幕');words.onclick=wordDialog;b.append(words);
      const seams=btn('cut-sub-row cut-word-entry','检查口播剪口');seams.onclick=seamDialog;b.append(seams);
      const cards=btn('cut-sub-row cut-cards','字卡效果');cards.onclick=cardEffects;b.append(cards);
      // 导入字幕（同剪映「文本 → 本地字幕」）：项目里的 SRT 和 VTT，点文件直接新建字幕轨
      const subs=(S.mediaItems||[]).filter(x=>x.kind==='subtitle');
      if(subs.length){b.append(el('div','cut-lib-h','导入字幕'));
        for(const it of page(subs,100)){const row=btn('cut-sub-row','',it.rel);row.append(el('span','cut-sub-name',it.rel.split('/').pop()),el('span','cut-sub-dir',it.rel.includes('/')?it.rel.slice(0,it.rel.lastIndexOf('/')):'项目文件夹'));row.onclick=()=>importSrt(it.rel);
          const group=el('div','cut-sub-file'),more=btn('ci-btn cut-sub-more',W0('srtMore'));
          more.onclick=()=>importSrt(it.rel,true);
          group.append(row,more);b.append(group);}
        b.append(el('div','cut-lib-note',W0('srtFileHint')));}
      return;}
    if(S.libTab==='trans'){const FX=root.CutFx,TH=root.CutFxThumb;   // 转场按分类排（fx.js）；每张卡上一个会动的小预览（fx-thumb.js）
      for(const [g,gname] of FX.TRANS_GROUPS){const kinds=M.TRANS.filter(k=>(FX.TRANS_INFO[k]||[])[1]===g);if(!kinds.length)continue;
        b.append(el('div','cut-lib-h',gname));const grid=el('div','cut-grid');
        for(const k of kinds){const t=FX.TRANS_INFO[k][0];const card=btn('cut-trans-card','');card.title=t+'：点一下加在播放头最近的分割点上，或者拖到两段之间';card.draggable=true;card.dataset.trans=k;
          const th=el('div','cut-thumb');th.append(TH?TH.make({trans:k}):el('i','cut-trans-prev '+k));card.append(th,el('div','cut-cname',t));card.onclick=()=>dropTrans(k,T(),null);
          card.addEventListener('dragstart',e=>{e.dataTransfer.setData('application/x-cut-trans',k);e.dataTransfer.effectAllowed='copy';});grid.append(card);}
        b.append(grid);}
      b.append(el('div','cut-lib-note cut-dissolve-note',dissolveNote()));return;}
    if(S.libTab==='fx'){const FX=root.CutFx,TH=root.CutFxThumb;   // 画面特效和特效模板：点一下加到选中的画面片段，没选就加到播放头下主轨的那段
      const card=(name,label,list,tip)=>{const c=btn('cut-trans-card','');c.title=label+'：'+tip;c.dataset.fx=name;const th=el('div','cut-thumb');th.append(TH?TH.make({effects:list}):el('i','cut-trans-prev dissolve'));
        c.append(th,el('div','cut-cname',label));c.onclick=()=>addEffects(list,label);return c;};
      const tip='点击加到选中片段，未选加到当前主轨片段';
      for(const [g,gname] of FX.TPL_GROUPS){const names=Object.keys(FX.TEMPLATES).filter(n=>FX.TEMPLATES[n][1]===g);if(!names.length)continue;
        b.append(el('div','cut-lib-h','模板 · '+gname));const grid=el('div','cut-grid');for(const n of names)grid.append(card(n,FX.TEMPLATES[n][0],FX.tplEffects(n),tip));b.append(grid);}
      for(const [g,gname] of FX.FX_GROUPS){const kinds=Object.keys(FX.FX_INFO).filter(k=>FX.FX_INFO[k][1]===g);if(!kinds.length)continue;
        b.append(el('div','cut-lib-h',gname));const grid=el('div','cut-grid');for(const k of kinds)grid.append(card(k,FX.FX_INFO[k][0],[{kind:k}],tip));b.append(grid);}
      return;}
    if(S.libTab==='audio'){
      const levels=btn('cut-sub-row cut-word-entry','检查分段响度');levels.onclick=mixWindows;b.append(levels);
      const seams=btn('cut-sub-row cut-word-entry','检查口播剪口');seams.onclick=seamDialog;b.append(seams);
    }
    if(S.libTab==='audio'&&soundBox())b.append(soundBox().node);
    if(!S.mediaItems){b.append(el('div','cut-lib-note','正在找项目里的素材…'));return;}
    const fresh=S.libTab==='media'?S.posts.filter(p=>p.kind==='new'&&p.output).map(p=>({rel:p.output,kind:'video',post:p})):[];
    const items=fresh.concat(S.mediaItems.filter(x=>x.kind!=='subtitle'&&(S.libTab==='audio'?x.kind==='audio':x.kind!=='audio')&&!fresh.some(f=>f.rel===x.rel)));
    if(!items.length){if(S.libTab==='audio'&&soundBox())soundBox().welcome();b.append(el('div','cut-lib-note',S.libTab==='audio'?'项目文件夹里没有音频文件。':'项目文件夹里没有视频和图片。'));return;}
    const grid=el('div','cut-grid');
    for(const it of page(items,400)){const card=el('div','cut-card '+it.kind);card.dataset.rel=it.rel;card.dataset.motionMask='1';card.draggable=true;card.tabIndex=0;card.title=it.rel+'\n拖到时间线上，或者双击加到播放头的位置';
      const th=el('div','cut-thumb');if(it.kind==='audio')th.innerHTML=svg('<path d="M8 14.5V5l8-1.5v9.5" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="6.3" cy="14.5" r="1.8" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="14.3" cy="13" r="1.8" fill="none" stroke="currentColor" stroke-width="1.4"/>');
      else thumbInto(th,it.rel);
      if(it.post){th.append(el('span','cut-post-badge','后期'));card.title=(it.post.name||it.post.id)+'：视频后期做好的一段（变了速或时长，不按原片时间换）\n拖到时间线上用';}
      const ms=it.kind!=='image'?el('div','cut-mstrip'):null;   // 素材使用条：从头到尾，用进时间线的段、成员在看在量的那几秒
      card.append(th);if(ms)card.append(ms);
      const name=it.post?(it.post.name||it.post.id):it.rel.split('/').pop();
      const version=/^(.+?)([_-]v\d+\.[^.]+)$/i.exec(name);
      if(version){
        const label=el('div','cut-cname versioned');
        label.append(el('span','',version[1]),el('span','',version[2]));
        card.append(label);
      }else card.append(el('div','cut-cname',name));
      card.addEventListener('dragstart',e=>{e.dataTransfer.setData('application/x-cut-media',JSON.stringify(it));e.dataTransfer.effectAllowed='copy';});
      card.addEventListener('dblclick',()=>addMedia(it,T(),null));card.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();addMedia(it,T(),null);}});
      grid.append(card);}
    b.append(grid);drawWatch();}
  // 自带音效（sounds.js）：只建一次，换栏、刷新素材时搬来搬去，打开没打开、正在听哪个都留着
  let soundPart=null;
  function soundBox(){
    if(soundPart||!root.CutSounds)return soundPart;
    return soundPart=root.CutSounds.make({el,btn,play:I.play,pause:I.pause,toast,blocked:()=>ro()?(nudge(),true):!S.doc,add:addSound,
      call:edit=>S.api.cut('preset',{folder:S.folder,edit:{style:'sounds',...edit}}),
      audio:()=>{S.player.pause();const ctx=S.player.ctxAudio();return ctx&&{ctx,out:S.player.master};}});
  }
  async function addSound(row){
    const g=S.gen,folder=S.folder,ep=S.ep,at=snapFrame(T());let made;   // 放在点的那一刻播放头所在的位置
    try{made=await S.api.cut('preset',{folder,edit:{style:'sounds',action:'take',id:row.id}});}catch(e){return toast(plain(e));}
    if(g!==S.gen||folder!==S.folder||ep!==S.ep||!S.doc)return;if(made.message)return toast(made.message);if(ro())return nudge();
    const r=root.CutSounds.put(M,S.doc,made,at,{magnet:false});if(!r.id)return;
    S.mediaDur.set(made.rel,made.seconds);commit(r.doc,'加了音效「'+made.name+'」');S.sel=[r.id];S.tracks.select(S.sel);S.tracks.reveal(at,r.on);drawSide();   // 轨在下面看不见的，滚过去
    const W=root.CutSounds.WORDS;toast(W.added(made.name,r.track)+(r.low?W.quiet:''));
  }
  function thumbInto(box,rel){if(!S.api.thumb)return;const io=new IntersectionObserver(es=>{if(!es.some(e=>e.isIntersecting))return;io.disconnect();
      Promise.resolve(S.api.thumb(rel)).then(r=>{const u=typeof r==='string'?r:r&&r.url;if(u){const im=el('img');im.src=u;im.alt='';box.append(im);}else box.append(el('span','cut-nothumb','没有预览图'));}).catch(()=>{});});io.observe(box);}   // 坏了的、系统认不出的：不留一个说不清的黑格子
  // 素材的长度和大小：浏览器读一下文件头（不解码整段）
  function probe(rel,kind){return new Promise(ok=>{if(kind==='image'){const im=new Image();im.onload=()=>ok({width:im.naturalWidth,height:im.naturalHeight,duration:0});im.onerror=()=>ok(null);im.src=mediaUrl(rel);return;}
    const v=document.createElement(kind==='audio'?'audio':'video');v.preload='metadata';v.muted=true;let over=false,late=null;const done=r=>{if(over)return;over=true;v.removeAttribute('src');v.load();ok(r);};
    const meta=()=>({width:v.videoWidth||0,height:v.videoHeight||0,duration:Number.isFinite(v.duration)?v.duration:0});
    // 浏览器录的 webm（MediaRecorder）文件头里没有时长，读出来是 Infinity（原来当 0，拖进时间线只有 0.1 秒）：跳到很远处，浏览器把文件过一遍就知道多长了
    v.onloadedmetadata=()=>{if(Number.isFinite(v.duration))return done(meta());late=meta();v.ondurationchange=()=>{if(Number.isFinite(v.duration))done(meta());};try{v.currentTime=1e101;}catch{done(late);}};
    v.onerror=()=>done(late);setTimeout(()=>done(late),15000);v.src=mediaUrl(rel);});}
  async function addMedia(it,t,trackId){if(!S.doc)return;
    if(it.kind==='text')return addText(t,trackId);
    const g=S.gen;let info=await probe(it.rel,it.kind);if(it.kind==='video'&&!(info&&info.width&&info.duration))info=await S.api.cut('media-size',{folder:S.folder,rel:it.rel}).catch(()=>null)||info;if(g!==S.gen||!S.doc)return;if(!info){toast('这个文件读不出来，放不进时间线');return;}
    const d0=M.clone(S.doc);d0.media[it.rel]={kind:it.kind,width:info.width,height:info.height,duration:info.duration,has_audio:true};S.mediaDur.set(it.rel,info.duration);
    const kind=it.kind==='audio'?'audio':'video';const dur=it.kind==='image'?3:Math.max(0.1,info.duration);
    let tid=trackId;const tr=d0.tracks.find(x=>x.id===tid);if(!tr||tr.kind!==kind)tid=null;
    if(kind==='video'&&!tid){const main=d0.tracks.find(x=>x.main);if(main)tid=main.id;}
    const r=M.add(d0,kind,{media:it.rel,start:snapFrame(t),duration:dur,in:0,freeze:it.kind==='image'},tid,{magnet:S.magnet});
    if(r.id){commit(r.doc,'加了素材「'+it.rel.split('/').pop()+'」');S.sel=[r.id];S.tracks.select(S.sel);drawSide();}}
  async function readLevels(dialog,folder,edit){
    const call=fields=>S.api.cut('preset',{folder,edit:{style:edit.style,...fields}});
    let result=await call(edit);
    while(result?.ticket){
      if(!dialog.open||!S.visible||folder!==S.folder||o.folder()!==folder){
        if(folder===S.folder&&o.folder()===folder)await call({ticket:result.ticket,cancel:true});
        return {message:'已停止检查。'};
      }
      await new Promise(resolve=>setTimeout(resolve,200));
      result=await call({ticket:result.ticket});
    }
    return result;
  }
  async function mixWindows(){
    const {doc,folder,gen,ep,file,hash}=S;
    if(!doc||!hash||S.failed||S.conflict||saving()||S.liveBase)return toast('请先保存这一集，再查分段响度。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-find cut-words'),close=btn('ci-btn','关闭');
    const title='检查分段响度',info=el('p','ci-note','正在逐段检查声音…'),rows=el('div','cut-found');
    info.setAttribute('role','status');d.setAttribute('aria-label',title);
    const current=()=>d.open&&S.visible&&folder===S.folder&&o.folder()===folder&&S.gen===gen&&S.ep===ep&&
      S.doc===doc&&file===S.file&&hash===S.hash&&!S.failed&&!S.conflict&&!saving()&&!S.liveBase;
    close.onclick=()=>d.close();d.onclose=()=>d.remove();d.addEventListener('keydown',e=>e.stopPropagation());
    d.append(el('h2','',title),info,rows,close);S.host.append(d);d.showModal();
    let result;
    try{result=await readLevels(d,folder,{style:'mixWindows',file,hash});}
    catch{result={message:'分段响度未核，请检查口播和配乐文件。'};}
    if(!current())return info.textContent='时间线变了，请重新检查。';
    info.textContent=result.message||'点一行回到该段，数值只算到导出前。';
    for(const text of result.rows||[]){
      const at=text.match(/^(\d+(?:\.\d+)?) 到 /);
      if(!at){rows.append(el('p','ci-note',text));continue;}
      const item=btn('cut-sub-row','');
      item.append(el('span','cut-word-text',text));
      item.onclick=()=>{if(current()){d.close();jumpTo({at:Number(at[1])});}};
      rows.append(item);
    }
  }

  function seamDialog(){
    if(ro())return nudge();
    const {doc,ep,folder,file,hash,gen}=S;
    if(!doc||!file||!hash||S.failed||S.conflict||saving()||S.liveBase)return toast('请先保存这一集，再检查剪口。');
    const tracks=doc.tracks.filter(t=>t.kind==='audio'&&!t.muted&&t.clips.some(c=>c.media&&!c.hidden));
    if(!tracks.length)return toast('请先把口播放到声音轨上，并取消静音。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-find cut-words'),revision=doc.revision;
    const title='检查口播剪口',controls=el('div','cut-word-fields'),info=el('p','ci-note');
    const list=el('div','cut-found'),bar=el('div','cut-effect-actions');
    d.setAttribute('aria-label',title);info.setAttribute('role','status');
    d.append(el('h2','',title),el('p','ci-note','点结果可回到剪口。只会移动两侧都安全的分界，其他片段保持原位。'),controls,info,list,bar);
    const field=(label,box)=>{const row=el('label','',label);row.append(box);controls.append(row);return box;};
    const track=field('口播轨',el('select','ci-text'));
    for(const t of tracks){
      const option=el('option','',(t.name||'声音')+'（'+t.id+'）'+(t.locked?' 已锁定':''));
      option.value=t.id;track.append(option);
    }
    track.value=(tracks.find(t=>/口播|解说|旁白|配音|voice/i.test(t.name))||tracks[0]).id;
    function seconds(label,value,min,max,step){
      const box=field(label,el('input','ci-text'));
      Object.assign(box,{type:'number',value,min,max,step});return box;
    }
    const target=seconds('目标停顿（秒，可留空）','',0,10,.001);
    const long=seconds('空白超过几秒要提醒',.5,.05,60,.001);
    const quiet=seconds('低于多少分贝算安静',-45,-90,-15,1);
    const close=btn('ci-btn','关闭'),listen=btn('ci-btn','保存试听'),check=btn('ci-btn','检查');
    const apply=btn('cut-dialog-btn','移到静音处');bar.append(close,check,listen,apply);
    const valid=()=>d.open&&S.visible&&gen===S.gen&&folder===S.folder&&o.folder()===folder&&S.file===file&&
      S.ep===ep&&S.hash===hash&&S.doc===doc&&revision===doc.revision&&!ro()&&!S.conflict&&!S.failed&&!saving()&&!S.liveBase;
    let shown=null;
    function reset(){shown=null;apply.disabled=true;list.replaceChildren();info.textContent='选好口播轨后点检查。';}
    function request(){return {style:'seamCheck',file,revision,hash,track:track.value,target:target.value||null,long:long.value,quiet:quiet.value};}
    async function scan(action){
      if(!valid())return info.textContent='剪辑内容已变，请关闭后重新检查。';
      if([...controls.querySelectorAll('input')].some(i=>!i.reportValidity()))return;
      const edit=request(),prior=shown;
      if(action==='apply'&&!prior)return;
      reset();info.textContent='正在检查原声…';
      for(const item of [check,listen,...controls.querySelectorAll('input,select')])item.disabled=true;
      let data;
      try{data=await readLevels(d,folder,{...edit,listen:action==='listen'});}
      catch{data={message:'未能检查剪口，请核对原录音和轨道。'};}
      if(!d.open)return;
      for(const item of [check,listen,...controls.querySelectorAll('input,select')])item.disabled=false;
      if(!valid()||JSON.stringify(request())!==JSON.stringify(edit))return info.textContent='剪辑内容已变，请重新检查。';
      if(!data?.rows)return info.textContent=data?.message||'没有读到原声。';
      if(action==='apply'){
        if(!data.changes||prior!==JSON.stringify(data.places))return info.textContent='剪口变了，请重新检查。';
        const next=M.clone(doc),voice=next.tracks.find(t=>t.id===data.track&&t.kind==='audio');
        if(!voice||voice.locked)return info.textContent='请先解锁口播轨。';
        for(const c of voice.clips)if(Object.hasOwn(data.places,c.id))[c.start,c.in,c.duration]=data.places[c.id];
        d.close();commit(next,'将口播剪口移到静音处',true);S.tracks?.reveal(T(),voice.id);return;
      }
      info.textContent=data.summary+data.legend+(data.listen?' 试听已存到项目里的「'+data.listen+'」。依次听出点、入点和拼接。':'');
      for(const item of data.rows){
        const b=btn('cut-sub-row','');
        b.append(el('span','cut-sub-dir',M.timecode(item.at,doc.canvas.fps)),el('span','cut-word-text',item.text));
        b.onclick=()=>{if(valid()){d.close();jumpTo({at:item.at,track:data.track});}};list.append(b);
      }
      shown=JSON.stringify(data.places);apply.disabled=!data.changes;
      apply.textContent=data.changes?'移动 '+data.changes+' 处剪口':'没有可移动的剪口';
    }
    close.onclick=()=>d.close();check.onclick=()=>scan('check');listen.onclick=()=>scan('listen');apply.onclick=()=>scan('apply');
    controls.oninput=reset;controls.onchange=reset;reset();d.onclose=()=>d.remove();
    d.addEventListener('keydown',e=>e.stopPropagation());S.host.append(d);d.showModal();
  }

  function wordDialog(){
    if(ro())return nudge();
    const {doc,ep,folder,file,hash,gen}=S;
    if(!doc||!file||!hash||S.failed||S.conflict||saving()||S.liveBase)return toast('请先保存这一集，再生成字幕。');
    const revision=doc.revision,tracks=doc.tracks;
    const audio=tracks.filter(t=>t.kind==='audio'&&t.clips.some(c=>c.media&&!c.hidden));
    const text=tracks.filter(t=>t.kind==='text');
    if(!audio.length)return toast('请先把口播放到声音轨上。');
    if(audio.every(t=>t.locked))return toast('请先解锁口播轨。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-find cut-words'),title='用已有转写稿生成字幕';
    d.setAttribute('aria-label',title);
    d.append(el('h2','',title),el('p','ci-note',W0('subSnapHint')));
    const controls=el('div','cut-word-fields');d.append(controls);
    const name=t=>(t.name||'未命名')+'（'+t.id+'）'+(t.locked?' 已锁定':'');
    function select(label,items){
      const field=el('label','',label),box=el('select','ci-text');
      for(const [key,caption,locked] of items){
        const option=el('option','',caption);option.value=key;option.disabled=!!locked;box.append(option);
      }
      field.append(box);controls.append(field);return box;
    }
    const options=rows=>rows.map(t=>[t.id,name(t),t.locked]);
    const source=select('口播轨',options(audio)),target=select('字幕轨',[['','新建字幕轨'],...options(text)]);
    const available=audio.filter(t=>!t.locked);
    source.value=(available.find(t=>t.clips.some(c=>S.sel.includes(c.id)))||
      available.find(t=>/口播|配音|旁白/.test(t.name))||available[0]).id;
    const lines=select('每条字幕',[['2','最多两行'],['1','一行']]);
    const mode=select('放置方式',[['append','追加字幕'],['replace','替换原有字幕']]);
    const info=el('p','ci-note'),list=el('div','cut-found'),bar=el('div','cut-effect-actions');
    info.setAttribute('role','status');
    function check(caption){
      const row=el('label','cut-group'),box=el('input'),label=el('span','',caption);
      box.type='checkbox';row.append(box,label);d.append(row);return {row,box,label};
    }
    d.append(info,list);
    const adjustment=check(W0('subSnapEnable')),only=check(W0('subSnapOnly'));
    adjustment.box.className='cut-snap-voice';only.box.className='cut-snap-only';
    const notice=el('p','ci-note');d.append(notice);
    const listing=check('同时在项目文件夹保存口播清单，记录留用和删掉的录音段，不是字幕文件'),confirm=check('');
    const cancel=btn('ci-btn','取消'),retry=btn('ci-btn','重新预览'),apply=btn('cut-dialog-btn','添加字幕');
    retry.onclick=()=>preview(false);
    bar.append(cancel,retry,apply);d.append(bar);
    const same=()=>S.visible&&S.gen===gen&&o.folder()===folder&&S.folder===folder&&S.file===file&&S.ep===ep;
    const ready=()=>same()&&!ro()&&!S.conflict&&!S.liveBase&&!S.failed&&!saving();
    const valid=()=>d.open&&ready()&&S.doc===doc&&doc.revision===revision&&S.hash===hash;
    const snapMode=()=>adjustment.box.checked?(only.box.checked?'only':'both'):'off';
    const audioOnly=()=>snapMode()==='only';
    const replacing=()=>!audioOnly()&&mode.value==='replace';
    const chosen=()=>tracks.find(t=>t.id===target.value&&t.kind==='text');
    const request=listing=>({style:'wordPreview',file,hash,revision,track:source.value,to:audioOnly()?'':target.value,
      lines:Number(lines.value),replace:replacing(),listing:!audioOnly()&&listing,snap:snapMode()});
    const call=edit=>S.api.cut('preset',{folder,edit});
    let seq=0,shown=null,busy=false;
    function enable(){apply.disabled=busy||!shown||!valid()||(replacing()&&!confirm.box.checked);}
    function reset(message){
      shown=null;busy=false;apply.disabled=true;list.replaceChildren();info.textContent=message;
      confirm.row.hidden=true;confirm.box.checked=false;
    }
    function show(r){
      const tc=at=>M.timecode(at,doc.canvas.fps);
      info.textContent='共 '+r.clips.length+' 条字幕。'+(r.notes.length?'请核对下列提示。':'未发现剪口问题。')+'点击时间可回到时间线。';
      if(audioOnly())info.textContent='';
      if(r.adjust){
        const {moved,stuck,delta}=r.adjust;
        const w=root.CutLive.w;
        const lines=[w('subSnapCount',{数量:moved}),w(delta>0?'subSnapLonger':delta<0?'subSnapShorter':'subSnapSame',{秒数:Math.abs(delta).toFixed(3)})];
        notice.textContent=lines.join('，')+'。'+W0('subSnapScope')+(stuck.length?W0('subSnapSkipped'):'')+(audioOnly()?'':W0('subSnapUndo'));
      }
      const rows=r.notes.concat(r.clips);
      let offset=0;
      function more(){
        const until=Math.min(rows.length,offset+80);
        for(;offset<until;offset++){
          const item=rows[offset],at=item.at??item.start;
          if(at==null){list.append(el('p','ci-note',item.text));continue;}
          const b=btn('cut-sub-row','');
          b.append(el('span','cut-sub-dir',item.at!=null?'核对剪口  '+tc(at):tc(at)+' 至 '+tc(at+item.duration)),
            el('span','cut-word-text',item.text));
          b.onclick=()=>{if(valid()){d.close();jumpTo({at,track:source.value});}};
          list.append(b);
        }
        if(offset<rows.length){const next=btn('ci-btn','查看更多');next.onclick=()=>{next.remove();more();};list.append(next);}
      }
      more();list.scrollTop=0;
      if(replacing()){
        confirm.label.textContent='确认删除「'+name(chosen())+'」上的全部 '+r.old+' 个文字片段，换成这份字幕。';
        confirm.row.hidden=false;
      }
    }
    const signature=r=>JSON.stringify([request(false),r.old,r.notes,r.adjust,r.clips.map(({id,...clip})=>clip)]);
    async function preview(write){
      if(!valid())return reset('时间线变了，请关闭后重新预览。');
      if(write&&(busy||!shown||replacing()&&!confirm.box.checked))return;
      if(!target.value)mode.value='append';
      only.row.hidden=!adjustment.box.checked;
      mode.disabled=audioOnly()||!target.value;
      target.disabled=lines.disabled=audioOnly();listing.row.hidden=audioOnly();
      notice.hidden=!adjustment.box.checked;
      if(!write)notice.textContent=adjustment.box.checked?W0('subSnapScope'):'';
      apply.textContent=audioOnly()?W0('subSnapOnly'):replacing()?'确认替换整轨':adjustment.box.checked?W0('subSnapBoth'):'添加字幕';
      if(!write)reset('正在读取逐词时间…');
      const mine=++seq,edit=request(write&&listing.box.checked);
      busy=true;enable();
      let r;
      try{r=await call(edit);}catch{r={message:'无法读取本地转写，请重新选择口播轨。'};}
      if(!d.open||mine!==seq)return;
      if(!valid()||JSON.stringify(edit)!==JSON.stringify(request(write&&listing.box.checked)))
        return reset('时间线或选项变了，请重新预览。');
      busy=false;
      if(r.message||(!audioOnly()&&!r.clips?.length)||edit.snap!=='off'&&!r.adjust)
        return reset(r.message||'没有可用的字幕内容。');
      const dest=chosen();
      if(!audio.some(t=>t.id===source.value&&!t.locked)||edit.to&&(!dest||dest.locked||dest.clips.length!==r.old))
        return reset('轨道变了，请重新预览。');
      if(!write){shown=audioOnly()&&!r.adjust.moved?null:signature(r);show(r);enable();return;}
      if(signature(r)!==shown||replacing()&&!confirm.box.checked)
        return reset('转写或确认状态变了，请重新选择口播轨。');
      const next=M.clone(doc);
      if(r.adjust){
        const voice=next.tracks.find(t=>t.id===edit.track&&t.kind==='audio');
        for(const c of voice.clips){
          if(Object.hasOwn(r.adjust.places,c.id))[c.start,c.in,c.duration]=r.adjust.places[c.id];
        }
        if(audioOnly()){
          if(!r.adjust.moved)return;
          d.close();commit(next,W0('subSnapOnlyHistory'),true);S.tracks?.reveal(T(),voice.id);return;
        }
      }
      let track=next.tracks.find(t=>t.id===target.value&&t.kind==='text');
      if(!track){track={id:M.uid('t'),kind:'text',name:'字幕',clips:[],locked:false,muted:false,hidden:false};next.tracks.push(track);}
      const added=M.normalize({tracks:[{kind:'text',clips:r.clips}]}).doc.tracks;
      if(added.length!==1||added[0].clips.length!==r.clips.length)return reset('字幕时间有误，请核对剪口。');
      const combined=(edit.replace?[]:track.clips).concat(added[0].clips).sort((a,b)=>a.start-b.start);
      if(combined.some((c,i)=>i&&c.start<M.end(combined[i-1])-M.EPS))
        return reset('字幕和原有文字重叠，请换轨或选择替换。');
      track.clips=combined;
      const label=r.adjust?.moved?W0('subSnapBothHistory'):(edit.replace?'替换了':'添加了')+r.clips.length+' 条口播字幕';
      d.close();commit(next,label,true);
      S.tracks?.reveal(T(),track.id);
      const saved=S.doc,version=saved.revision;
      await flush();
      if(!ready()||S.doc!==saved||saved===doc||saved.revision!==version||S.hash===hash)return;
      if(!edit.listing)return toast(label);
      let out;
      try{out=await call({style:'wordList',hash:S.hash,revision:version,ticket:r.ticket});}catch{}
      if(ready()&&S.doc===saved&&S.doc.revision===version){
        if(out?.file)say('ok','字幕已保存。清单在项目文件夹的「'+out.file+'」。');
        else say('warn','字幕已保存，清单没能保存。'+(out?.message||'请检查项目文件夹。'));
      }
    }
    controls.onchange=()=>preview(false);confirm.box.onchange=enable;
    adjustment.box.onchange=()=>{if(!adjustment.box.checked)only.box.checked=false;preview(false);};
    only.box.onchange=()=>preview(false);
    listing.box.onchange=()=>{if(busy&&shown)preview(false);};
    apply.onclick=()=>preview(true);cancel.onclick=()=>d.close();
    d.onclose=()=>{seq++;d.remove();};d.addEventListener('keydown',e=>e.stopPropagation());
    S.host.append(d);d.showModal();preview(false);
  }

  async function importSrt(rel,options=false){
    if(ro())return nudge();
    const doc=S.doc,ep=S.ep,folder=S.folder,g=S.gen;
    const current=()=>S.visible&&g===S.gen&&S.doc===doc&&S.ep===ep&&S.folder===folder&&!ro()&&!S.liveBase&&!S.conflict;
    let text;
    try{text=await S.api.cut('srt',{folder,rel});}
    catch(e){if(current())say('bad','字幕没导进来：'+plain(e));return;}
    if(!doc||!current())return;
    const title=rel.split('/').pop(),entry=edit=>S.api.cut('preset',{folder,edit:{
      style:'subtitlePreview',doc:{canvas:doc.canvas,tracks:doc.tracks},text,...edit}});
    const fail='时间线或选项变了，请重新预览。';
    const put=(edit,r)=>{
      if(!current()||!r.clips?.length)return;
      const next=M.clone(doc);
      let dest=next.tracks.find(t=>t.id===r.track);
      if(!edit.track){
        if(dest)return toast(fail);
        dest={id:r.track,kind:'text',name:'字幕',clips:[],locked:false,hidden:false,muted:false,keep_empty:true};
        next.tracks.push(dest);
      }
      if(!dest||dest.kind!=='text'||dest.locked||dest.clips.length!==r.old||edit.track&&edit.track!==r.track)return toast(fail);
      const added=M.normalize({tracks:[{kind:'text',clips:r.clips}]}).doc.tracks;
      if(added.length!==1||added[0].clips.length!==r.clips.length)return toast('字幕时间有误，请核对剪口。');
      dest.clips=(edit.replace?[]:dest.clips).concat(added[0].clips).sort((a,b)=>a.start-b.start);
      if(dest.clips.some((c,i)=>i&&c.start<M.end(dest.clips[i-1])-M.EPS))return toast('字幕和原有文字重叠，请换轨或选择替换。');
      commit(next,'导入了字幕「'+title+'」（'+r.clips.length+' 条）',true);
      S.tracks?.reveal(T(),dest.id);toast('导入了 '+r.clips.length+' 条字幕');
    };
    if(!options){
      const edit={first:1,last:null,offset:0,track:'',replace:false};
      try{
        const r=await entry(edit);
        if(!current())return;
        if(r.message)return say('bad',r.message);
        const latest=await S.api.cut('srt',{folder,rel});
        if(!current())return;
        if(latest!==text)return toast(fail);
        put(edit,r);
      }catch(e){if(current())say('bad','字幕没导进来：'+plain(e));}
      return;
    }
    S.player.pause();
    const d=el('dialog','cut-dialog cut-find cut-words cut-srt'),fields=el('div','cut-word-fields');
    d.setAttribute('aria-label','导入字幕');
    d.append(el('h2','','导入字幕'),el('p','ci-note cut-word-text',title),fields);
    const field=(key,values,initial)=>{
      const label=el('label','',W0(key)),box=el(values?'select':'input','ci-text');
      box.setAttribute('aria-label',W0(key));box.dataset.field=key;
      if(values)for(const [id,caption,locked] of values){
        const opt=el('option','',caption);opt.value=id;opt.disabled=!!locked;box.append(opt);
      }else{
        box.type='number';box.min=key==='srtSeconds'?'0':'1';box.step=key==='srtSeconds'?'any':'1';
        box.value=initial;
      }
      label.append(box);fields.append(label);return box;
    };
    const first=field('srtFirstCue',null,'1'),last=field('srtLastCue',null,'');
    const sign=field('srtShift',[['1',W0('srtLater')],['-1',W0('srtEarlier')]]),shift=field('srtSeconds',null,'0');
    const destinations=doc.tracks.filter(t=>t.kind==='text').map(t=>[t.id,(t.name||'字幕')+'（'+t.id+'）'+(t.locked?' 已锁定':''),t.locked]);
    const target=field('srtTrack',[['',W0('srtNewTrack')],...destinations]);
    const how=field('srtMode',[['append',W0('srtAppendTrack')],['replace',W0('srtReplaceTrack')]]);
    const info=el('p','ci-note'),list=el('div','cut-found'),bar=el('div','cut-effect-actions');
    info.setAttribute('role','status');
    const warning=el('label','cut-group'),confirm=el('input'),caption=el('span');confirm.type='checkbox';
    warning.append(confirm,caption);
    const apply=btn('cut-dialog-btn','添加字幕'),cancel=btn('ci-btn','取消');
    bar.append(cancel,apply);d.append(info,list,warning,bar);
    let seq=0,timer,shown=null;
    const enable=()=>{apply.disabled=!shown||!warning.hidden&&!confirm.checked;};
    const prepare=async mine=>{
      if(!d.open||mine!==seq)return;
      if(!current()){info.textContent=fail;return;}
      if(!first.value||!shift.value||![first,last,shift].every(i=>i.validity.valid)){info.textContent='请核对句子序号和时间。';return;}
      const edit={first:Number(first.value),last:last.value?Number(last.value):null,offset:Number(sign.value)*Number(shift.value),
        track:target.value,replace:!!target.value&&how.value==='replace'};
      let r;
      try{r=await entry(edit);}catch(e){r={message:plain(e)};}
      if(!d.open||mine!==seq)return;
      if(!current()){info.textContent=fail;return;}
      if(r.message||!r.clips?.length){info.textContent=r.message||'这个文件里没读到带时间的字幕';return;}
      if(!last.value)last.value=String(r.total);
      info.textContent=root.CutLive.w('srtRangeCount',{数量:r.count});
      list.scrollTop=0;
      const show=n=>{
        for(const c of r.clips.slice(n,n+60)){
          const item=el('div','cut-sub-row');
          item.append(el('span','cut-sub-dir',M.timecode(c.start,doc.canvas.fps)+' 至 '+M.timecode(M.end(c),doc.canvas.fps)),el('span','cut-word-text',c.text));
          list.append(item);
        }
        if(n+60<r.clips.length){
          const more=btn('ci-btn','显示更多');more.onclick=()=>{more.remove();show(n+60);};list.append(more);
        }
      };
      show(0);
      if(edit.replace&&r.old){
        caption.textContent=root.CutLive.w('srtReplaceConfirm',{数量:r.old});
        warning.hidden=false;
      }
      shown={edit,r};enable();
    };
    const change=()=>{
      clearTimeout(timer);shown=null;list.replaceChildren();confirm.checked=false;warning.hidden=true;
      if(!target.value)how.value='append';
      how.disabled=!target.value;
      apply.textContent=how.value==='replace'?'确认替换整轨':'添加字幕';
      info.textContent='';enable();const mine=++seq;timer=setTimeout(()=>prepare(mine),135);
    };
    fields.oninput=change;confirm.onchange=enable;
    cancel.onclick=()=>d.close();
    apply.onclick=async()=>{
      if(apply.disabled||!shown)return;
      const check=shown;apply.disabled=true;
      let latest;
      try{latest=await S.api.cut('srt',{folder,rel});}catch{}
      if(!d.open||check!==shown)return;
      if(!current()||latest!==text){shown=null;info.textContent=fail;enable();return;}
      if(!warning.hidden&&!confirm.checked)return;
      d.close();put(check.edit,check.r);
    };
    d.onclose=()=>{clearTimeout(timer);seq++;d.remove();};
    d.addEventListener('keydown',e=>e.stopPropagation());
    S.host.append(d);d.showModal();change();
  }
  function addText(t,trackId){if(ro()){nudge();return;}const r=M.add(S.doc,'text',{start:snapFrame(t==null?T():t),duration:3,text:'默认文本',size:8,y:0},trackId||null,{magnet:S.magnet});if(r.id){commit(r.doc,'加了文字');S.sel=[r.id];S.tracks.select(S.sel);setSide('props');drawSide();}}
  // ---- 右边：属性 / 和Viola说话 ----
  function setSide(which){const ae=typeof document!=='undefined'?document.activeElement:null;const had=!!(ae&&R.side&&R.side.contains&&R.side!==ae&&(R.side.contains(ae)||R.sideLow&&R.sideLow.contains(ae)));S.side=which;if(which!=='props')S.draftOpen=false;drawSide();drawChat(true);
    if(had){const to=which==='chat'?R.chatInput:which==='live'?R.liveX:null;if(to&&to.focus)to.focus();}
    if(R.liveBtn){R.liveBtn.classList.toggle('on',which==='live');R.liveBtn.setAttribute('aria-pressed',String(which==='live'));if(root.CutLive){const tip=which==='live'?backTip():root.CutLive.w('D2');R.liveBtn.title=tip;R.liveBtn.setAttribute('aria-label',tip);}}}
  // 成员动态里「收起」回到哪：打开它之前是对话就回对话，不然回属性
  // 顶栏「成员动态」小按钮：开着就收起回到打开前的样子，没开就记下现在是什么再打开
  // 面板分开排、调整那一块（或默认排布里的右栏）被收起时，先把它展开，不然按钮亮了却看不到成员卡和叫停
  function toggleLive(){S.lv.auto=false;if(S.side==='live'){setSide(S.sideBack||'props');return;}S.sideBack=S.side;
    const D=R.dock;if(D&&D.hidden&&D.show){const id=D.state().layout.join?'chat':'props';if(D.hidden(id))D.show(id);}
    setSide('live');}
  function backTip(){const C=root.CutLive;return S.sideBack==='chat'?C.w('D4chat',{称呼:(o.talk&&o.talk.viola())||'Viola'}):C.w('D2open');}
  // 用户在时间线上点选了片段：属性出在右栏下半（对话还在上半）；锁着时不出（改不了）；不选了属性收起
  function picked(ids){S.sel=ids;S.trans=null;if(ids.length&&S.side==='chat'&&!ro())S.side='props';drawSide();drawTools();}
  // 有成员在干活（在剪、手上的活还在跑）
  function membersBusy(){const L=S.lv;return !!(L.hold||L.cut.length||(seatRows()||[]).some(s=>s&&s.seat&&s.seat!=='owner'&&s.job!=null));}
  // 右栏：上半常驻和Viola的对话；下半按 S.side 放东西：'props' 且选中了片段、转场或点了草稿参数时放属性，'live' 放完整的成员动态，别的时候不占地方
  function drawSide(){if(!R.side)return;if(!R.livePane&&root.CutLive)buildLivePane();
    const low=S.side==='live'&&R.livePane?R.livePane:S.side==='props'&&(S.sel.length||S.trans||S.draftOpen)?S.inspector.host:null;
    if(R.sideLow){if(low){if(low.parentNode!==R.sideLow)R.sideLow.replaceChildren(low);R.sideLow.classList.remove('hidden');}else if(!R.sideLow.classList.contains('hidden')){R.sideLow.replaceChildren();R.sideLow.classList.add('hidden');}const was=R.side.classList.contains('has-low');R.side.classList.toggle('has-low',!!low);drawChatHint();if(was!==!!low&&R.chatList)R.chatList.scrollTop=R.chatList.scrollHeight;}   // 对话区高度一变就回到最新一句，不停在最早那句
    if(S.side==='live'&&R.liveX){R.liveX.title=backTip();R.liveX.setAttribute('aria-label',backTip());S.lv.paneKey='';}
    if(low&&low===S.inspector.host)S.inspector.show(S.doc,S.sel,S.trans?{trans:S.trans}:null);
    drawLivePane();if(R.dock)R.dock.lowChanged();}
  function timeLink(at,track){
    const tc=M.timecode(at,S.doc?.canvas?.fps||30);
    const b=btn('cut-locate',W0('viewTime')+' '+tc);
    b.onclick=()=>jumpTo({at,track});return b;
  }
  function chatLatest(){
    if(!R.chatLatest)return;
    const b=R.chatList;R.chatLatest.classList.toggle('hidden',b.scrollHeight-b.scrollTop-b.clientHeight<24);
  }
  function buildChat(){R.chat=el('div','cut-chat');const hd=el('div','cut-chat-hd');R.chatTitle=el('b','','');hd.append(R.chatTitle);
    R.chatLatest=btn('cut-locate hidden',W0('latest'));hd.append(R.chatLatest);
    R.chatLatest.onclick=()=>{R.chatList.scrollTop=R.chatList.scrollHeight;chatLatest();};
    R.chatList=el('div','cut-chat-list');R.chatList.setAttribute('role','log');R.chatList.setAttribute('aria-label','和Viola的对话');
    R.chatForm=el('form','cut-chat-form');R.chatInput=el('textarea','cut-chat-in');R.chatInput.rows=2;R.chatInput.maxLength=16000;R.chatInput.setAttribute('aria-label','跟Viola说');R.chatForm.addEventListener('focusin',()=>{const b=R.chatList;if(b&&b.scrollHeight-b.scrollTop-b.clientHeight<60)requestAnimationFrame(()=>{b.scrollTop=b.scrollHeight;});});
    R.chatAttach=el('label','cut-chat-attach');R.chatAttachBox=el('input');R.chatAttachBox.type='checkbox';R.chatAttach.append(R.chatAttachBox,el('span','','附上我上次说话以后在这里改的'));
    R.chatSend=btn('cut-chat-send','发送');R.chatSend.type='submit';R.chatNote=el('div','cut-chat-note hidden');R.chatNote.setAttribute('role','status');
    const row=el('div','cut-chat-row');row.append(R.chatAttach,R.chatSend);
    R.chatList.addEventListener('scroll',chatLatest,{passive:true});
    R.readHint=el('div','cut-read-hint hidden',W0('readBrief')||W0('readOnly'));
    R.readHint.title=W0('readOnly');
    R.chatForm.append(R.readHint,R.chatInput,row,R.chatNote);
    R.chat.append(hd,R.chatList,R.chatForm);
    const sendState=()=>{R.chatSend.disabled=!!S.sending||!R.chatInput.value.trim();};R.chatInput.addEventListener('input',sendState);R.chatSendState=sendState;sendState();
    R.chatInput.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();R.chatForm.requestSubmit();}});
    R.chatForm.addEventListener('submit',async e=>{e.preventDefault();const text=R.chatInput.value.trim();if(!text)return;const mark=untold().at(-1)?.at,where=toldKey(),full=!ro()&&R.chatAttachBox.checked?text+'\n\n'+changeSummary():text;
      if(S.sending)return;const request=S.sending={};R.chatSend.disabled=true;R.chatNote.classList.add('hidden');const sentIn=S.folder,typed=R.chatInput.value;
      const echo={text:full,n:(o.talk.items()||[]).length};S.echo=(S.echo||[]).concat([echo]);R.chatInput.value='';drawChat(true);
      const current=()=>S.folder===sentIn&&S.sending===request;
      const back=()=>{
        const drafts=S.chatDrafts||(S.chatDrafts=new Map());
        const here=S.folder===sentIn,now=here?R.chatInput.value:drafts.get(sentIn);
        const restored=now?typed+'\n'+now:typed;
        if(!here){drafts.set(sentIn,restored);return;}
        S.echo=(S.echo||[]).filter(x=>x!==echo);R.chatInput.value=restored;sendState();
      };
      // 回来时已经换了项目：不动那个项目的框；框里又打了别的字也不清
      try{const r=await o.talk.send(full);if(r&&r.ok===false)back();if(!current())return;if(r&&r.ok===false){R.chatNote.textContent=r.why||'没发出去。';R.chatNote.classList.remove('hidden');}else{echo.done=true;R.chatNote.classList.add('hidden');if(full!==text){if(mark)S.told[where]=mark;R.chatAttachBox.checked=false;}}}
      catch(err){back();if(!current())return;R.chatNote.textContent='没发出去：'+plain(err);R.chatNote.classList.remove('hidden');}finally{if(current()){S.sending=false;sendState();drawChat(true);}}});}
  // 「附上我的改动」写成一段话：哪一集、存在哪个文件、这次说话之前做过的几步。这段话在对话里算你说的，不带写给 AI 的说明
  // 还没说过的改动：每一集各记「说到哪一刻」。按时刻认，不按第几条（记录只留最近 50 条）；发出去以后才又剪的一刀算没说过
  const toldKey=()=>String(S.ep&&S.ep.id||S.doc&&S.doc.name||'');
  function untold(){const at=(S.told||{})[toldKey()]||'';return (S.doc&&S.doc.changes||[]).filter(c=>c.by==='用户'&&(!at||String(c.at)>at));}
  function changeSummary(){const fresh=untold();
    const counts=new Map();for(const c of fresh)counts.set(c.what,(counts.get(c.what)||0)+1);
    const list=[...counts].map(([w,n])=>n>1?w+'（'+n+' 次）':w).join('、')||'还没改';
    return '（我在剪辑里改了「'+S.doc.name+'」'+(S.file?'，存在 @「'+S.file+'」':'')+'：'+list+'。）';}
  // 用户正在属性栏里打字、拖滑块：不把右栏换走
  function sideBusy(){const ae=typeof document!=='undefined'?document.activeElement:null;return !!(ae&&R.side&&R.side.contains&&R.side!==ae&&(R.side.contains(ae)||R.sideLow&&R.sideLow.contains(ae)));}   // 分开排时属性在调整面板里（R.sideLow 不在 R.side 里了）
  function drawChatHint(){if(!R.chatInput||!o||!o.talk)return;if(R.readHint)R.readHint.classList.toggle('hidden',!ro());if(R.chatAttach){const none=ro()||!untold().length;R.chatAttach.classList.toggle('hidden',none);if(none)R.chatAttachBox.checked=false;}if(R.chatSendState)R.chatSendState();const viola=o.talk.viola()||'Viola';const t=membersBusy()&&root.CutLive?root.CutLive.w('G2',{称呼:viola}):'跟'+viola+'说，比如：把第 3 段字幕改短一点';
    const low=R.side&&R.side.classList.contains('has-low'),show=low?t.split('，比如')[0]:t;   // 下半开着属性时输入框只有一行，后半句放不下，就只留前半句，不切在字中间
    if(R.chatInput.placeholder!==show)R.chatInput.placeholder=show;}
  function drawChat(force){if(!R.chat||!o.talk)return;const viola=o.talk.viola()||'Viola';R.chatTitle.textContent='和'+viola+'说话';
    drawChatHint();
    const items=(o.talk.items()||[]).filter(m=>m&&m.type==='msg'&&root.CreatorChat.toOwner(m)!==false);const recent=items.slice(-40);if(R.dock)R.dock.ping('chat',items.length);
    // 同一条消息也会续写。重开时回到最新，向上翻旧消息时保留阅读位置。
    const key=JSON.stringify([S.file,items.length,recent.map(m=>[m.id,m.seat,m.text,m.time,m.pending])]);
    // 自己刚发的那句：对话里出现了（同一句、发出去以后才有的）就由那一条接替
    {const raw=o.talk.items()||[];S.echo=(S.echo||[]).filter(x=>{const later=raw.slice(x.n).filter(m=>m&&m.seat==='owner');return !(later.some(m=>String(m.text||'').trim()===x.text.trim())||x.done&&later.length);});}
    const range=S.doc?S.doc===S.talkDoc?S.talkRange:M.duration(S.doc):0;
    S.talkDoc=S.doc;
    if(!force&&key===S.talkKey&&range===S.talkRange)return;
    S.talkKey=key;S.talkRange=range;const top=R.chatList.scrollTop;
    const near=R.chatList.scrollHeight-R.chatList.scrollTop-R.chatList.clientHeight<60;const f=document.createDocumentFragment();
    for(const m of recent){const mine=m.seat==='owner';const b=el('div','cut-msg'+(mine?' mine':''));if(!mine)b.append(el('div','cut-msg-who',(m.name||'')+(m.time?'  '+m.time:'')));
      const body=el('div','cut-msg-body');if(!mine&&root.CreatorMd)body.append(root.CreatorMd.render(document,m.text||''));else body.textContent=m.text||'';b.append(body);
      if(!mine&&range&&(!m.episode||m.episode===S.doc.name))
        for(const at of root.CutLive?.moments(m.text,range)||[])b.append(timeLink(at));
      if(m.pending)b.append(el('div','cut-msg-wait','在等你回复'));f.append(b);}
    for(const x of S.echo||[]){const b=el('div','cut-msg mine sending');const body=el('div','cut-msg-body');body.textContent=x.text;b.append(body);f.append(b);}
    if(!items.length&&!(S.echo||[]).length)f.append(el('div','cut-lib-note','还没有消息。这里说的话和项目对话里是同一条。'));
    R.chatList.replaceChildren(f);
    R.chatList.scrollTop=near||force?R.chatList.scrollHeight:top;
    chatLatest();}
  // ---- 分集 ----
  function hideTop(m,b){if(!m||m.classList.contains('hidden'))return;m.classList.add('hidden');b.setAttribute('aria-expanded','false');}
  const topMenus=()=>[[R.epMenu,R.epBtn],[R.outMenu,R.moreBtn],[R.fileMenu,R.fileBtn]];   // 顶栏的三个下拉：换集、导出旁边的、文件。一次只开一个
  function hideTops(keep){for(const [m,b] of topMenus())if(m!==keep)hideTop(m,b);}
  function toggleEpMenu(){hideTops(R.epMenu);const hidden=R.epMenu.classList.contains('hidden');if(hidden){drawEpMenu();refreshEps();}R.epMenu.classList.toggle('hidden',!hidden);R.epBtn.setAttribute('aria-expanded',String(hidden));}
  function drawEpMenu(){const m=R.epMenu,on=m.contains?.(document.activeElement)?document.activeElement:null,was=on&&(on.dataset.ep||on.textContent),open=!!on&&!!m.querySelector('details[open]');   // 后台的清单晚一点到、整个重画：焦点放回原来那一集
    m.replaceChildren();m.append(el('div','cut-menu-h','这个项目里的几集'));
    const main=S.eps.filter(e=>!e.backup),other=S.eps.filter(e=>e.backup);
    const row=e=>{const b=btn('cut-menu-row'+(S.ep&&S.ep.id===e.id?' on':''),'');b.setAttribute('role','menuitem');
      b.append(el('span','cut-menu-name',e.name),el('span','cut-menu-sub',e.kind==='new'?'没存上':e.kind==='file'?(e.duration?M.timecode(e.duration,(e.canvas&&e.canvas.fps)||30).slice(0,8)+' · ':'')+'改过':'AI 交的剪映草稿'));
      b.dataset.ep=e.id;b.title=e.kind==='new'?e.name:e.kind==='file'?e.file:e.draft;b.onclick=()=>{m.classList.add('hidden');if(!S.ep||S.ep.id!==e.id)load(e.id);};return b;};
    for(const e of main)m.append(row(e));
    if(other.length){const d=el('details','cut-menu-more');d.append(el('summary','','其他草稿（看起来是备份） · '+other.length));for(const e of other)d.append(row(e));m.append(d);}
    if(!S.eps.length)m.append(el('div','cut-menu-note','还没有。'));
    const add=btn('cut-menu-add','+ 新建空的一集');add.onclick=()=>{m.classList.add('hidden');newEmpty();};m.append(add);
    const table=btn('cut-menu-add cut-plan-entry',W0('tableEntry'));
    table.onclick=()=>{m.classList.add('hidden');newFromTable();};m.append(table);
    const keep=btn('cut-menu-add cut-keep-version',W0('keepBackup'));
    keep.disabled=!S.doc||(!S.file&&!saving())||ro()||!!S.conflict||!!S.liveBase;
    keep.onclick=()=>{m.classList.add('hidden');R.epBtn.setAttribute('aria-expanded','false');keepVersion();};
    const still=btn('cut-menu-add','按秒看画面');
    still.disabled=keep.disabled;
    still.onclick=()=>{m.classList.add('hidden');R.epBtn.setAttribute('aria-expanded','false');stillDialog();};
    const points=btn('cut-menu-add','检查剪映草稿剪辑点');
    points.disabled=keep.disabled;
    points.onclick=()=>{m.classList.add('hidden');R.epBtn.setAttribute('aria-expanded','false');draftPoints();};
    const replace=btn('cut-menu-add','按表替换整轨');
    replace.disabled=keep.disabled;
    replace.onclick=()=>{m.classList.add('hidden');R.epBtn.setAttribute('aria-expanded','false');replaceRows();};
    m.append(keep,still,points,replace);
    if(open&&other.length)m.querySelector('details').open=true;
    if(was){[...m.querySelectorAll('button,summary')].find(b=>(b.dataset.ep||b.textContent)===was)?.focus();if(!m.contains(document.activeElement))R.epBtn.focus();}}   // 原来那一项没了：焦点回按钮，不掉到底下的时间线上
  async function stillDialog(){
    const {folder,gen,ep,doc}=S;
    S.player.pause();
    await flush();
    const {file,hash}=S;
    const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&S.doc===doc&&
      S.file===file&&S.hash===hash&&!S.failed&&!S.conflict&&!S.liveBase&&!saving();
    if(!current()||!file||!hash||R.saved.classList.contains('bad'))return toast('请先保存这一集。');
    const d=el('dialog','cut-dialog cut-find'),input=el('input','ci-text');
    const label=el('label','','时间线秒数，多个用逗号隔开');
    input.value=String(+S.player.time.toFixed(6));
    label.append(input);
    const mode=el('select','ci-text'),film=el('input','ci-text');
    mode.setAttribute('aria-label','取图方式');
    mode.add(new Option('看画面','still'));mode.add(new Option('核对素材和秒数','peek'));
    film.placeholder='可填项目内成片路径';film.setAttribute('aria-label',film.placeholder);
    mode.add(new Option('并排看改动','review'));
    const since=el('input','ci-text'),page=el('input','ci-text');
    since.placeholder='旧版本号、存档编号或备份名';since.setAttribute('aria-label',since.placeholder);
    since.value=String(Math.max(0,(doc.revision||1)-1));
    page.value='1';page.type='number';page.min='1';page.setAttribute('aria-label','对照页码');
    mode.onchange=()=>{
      film.hidden=mode.value!=='peek';
      label.hidden=mode.value==='review';
      since.hidden=page.hidden=!label.hidden;
    };
    mode.onchange();
    const bar=el('div','cut-effect-actions'),go=btn('cut-dialog-btn','取图'),close=btn('ci-btn','关闭');
    const status=el('p','ci-note'),images=el('div');
    d.style.cssText='width:min(1040px,94vw);max-width:94vw;max-height:94vh;overflow:auto';
    status.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;max-height:18vh;overflow:auto';
    status.setAttribute('role','status');
    images.style.cssText='max-height:52vh;overflow:auto';
    close.onclick=()=>d.close();
    go.onclick=async()=>{
      if(!current())return status.textContent='时间线已变，请重新打开。';
      const fields=[go,mode,input,film,since,page];
      for(const field of fields)field.disabled=true;
      images.replaceChildren();
      status.textContent='正在取图…';
      try{
        const edit={style:'cutStill',file,hash,mode:mode.value,at:input.value};
        if(mode.value==='review'){edit.at=since.value.trim();edit.page=page.value;}
        if(mode.value==='peek'&&film.value.trim())edit.film=film.value.trim();
        const r=await readLevels(d,folder,edit);
        if(!d.open||!current())return status.textContent='时间线已变，请重新打开。';
        status.textContent=r.message;
        for(const {index,start,end} of r.spans||[]){
          if(!Number.isFinite(start)||!Number.isFinite(end)||start<0||start>=end||end>S.player.duration+1e-6)continue;
          const row=el('div','cut-effect-actions');
          const play=btn('cut-dialog-btn','回看第 '+index+' 处'),mark=btn('ci-btn','设为入出点');
          const use=select=>{
            if(!d.open||!current())return status.textContent='时间线已变，请重新打开。';
            d.close();
            if(select){
              S.reviewIn=start;S.reviewOut=Math.min(end,S.player.duration);reviewBounds();S.player.seek(start);
              toast('已选中第 '+index+' 处。点导出可只出这一段。');
            }else playReview(start,end,1,false);
          };
          play.onclick=()=>use(false);mark.onclick=()=>use(true);
          row.append(el('span','ci-note',Number(start.toFixed(6))+' 到 '+Number(end.toFixed(6))+' 秒'),play,mark);images.append(row);
        }
        for(const rel of r.images||[]){
          const url=await imageUrl(rel);
          if(!d.open||!current())return images.replaceChildren();
          if(!url){status.textContent+=' 图太大或读不到，请按路径打开。';continue;}
          const img=el('img');img.src=url;img.alt=rel;img.style.width='100%';images.append(img);
        }
      }catch(e){status.textContent=plain(e);}finally{for(const field of fields)field.disabled=false;}
    };
    bar.append(close,go);
    d.setAttribute('aria-label','按秒看画面');
    d.append(mode,label,film,since,page,bar,status,images);
    d.addEventListener('close',()=>d.remove());
    S.host.append(d);d.showModal();input.focus();
  }
  async function draftPoints(){
    const {folder,gen,ep,doc}=S;
    await flush();
    const {file,hash}=S;
    const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&S.doc===doc&&
      S.file===file&&S.hash===hash&&!S.failed&&!S.conflict&&!S.liveBase&&!saving();
    if(!current()||!file||!hash||R.saved.classList.contains('bad'))return toast('请先保存这一集。');
    const d=el('dialog','cut-dialog cut-find'),title='检查剪映草稿剪辑点';
    const status=el('p','ci-note','正在核对这一集的剪辑点，不改动任何片段。'),close=btn('ci-btn','关闭');
    d.style.cssText='width:min(650px,90vw);max-height:85vh;overflow:auto';
    d.setAttribute('aria-label',title);status.setAttribute('role','status');
    status.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;max-height:56vh;overflow:auto';
    close.onclick=()=>d.close();
    d.addEventListener('close',()=>d.remove());
    d.append(el('strong','',title),status,close);S.host.append(d);d.showModal();
    try{
      const r=await S.api.cut('preset',{folder,edit:{style:'draftPoints',file,hash}});
      if(d.open)status.textContent=current()?r.message:'时间线已变，请重新检查。';
    }catch{if(d.open)status.textContent='剪辑点未核。请重新打开这一集再检查。';}
  }
  async function replaceRows(){
    const {folder,gen,ep,doc}=S;
    if(ro())return nudge();
    await flush();
    const {file,hash}=S;
    const current=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&S.doc===doc&&
      S.file===file&&S.hash===hash&&!S.failed&&!S.conflict&&!S.liveBase&&!saving()&&!ro();
    if(!current()||!doc||!file||!hash||R.saved.classList.contains('bad'))return toast('请先保存这一集。');
    S.player.pause();
    const d=el('dialog','cut-dialog cut-track-fx cut-plan-dialog'),title='按表替换整轨';
    d.style.cssText='max-height:85vh;overflow:auto';
    d.setAttribute('aria-label',title);
    d.append(el('h2','',title),el('p','ci-note','清单每行填素材、入点和时长。有轨号的行按表里的轨号放，没写轨号的按下面的选择放。'));
    const field=(name,tag)=>{
      const row=el('label','cut-track-row'),input=el(tag,'ci-text');
      row.append(el('span','',name),input);d.append(row);return input;
    };
    const pick=field('项目清单','select'),path=field('清单路径','input'),lane=field('默认轨道','select');
    pick.add(new Option('选择 CSV 或 TSV 文件',''));
    path.maxLength=512;path.placeholder='也可以填项目里的路径，如 素材/清单.csv';
    lane.add(new Option('按素材类型选择主画面轨或第一条音轨',''));
    for(const t of doc.tracks)if(t.kind!=='text'&&!t.locked)lane.add(new Option(t.id+' '+t.name,t.id));
    const label=el('label','ci-note'),packed=el('input');
    packed.type='checkbox';label.append(packed,el('span','','忽略表里的摆放时间，按顺序紧接着放'));
    const note=el('p','ci-note'),bar=el('div','cut-effect-actions');
    note.style.cssText='white-space:pre-wrap;overflow-wrap:anywhere;max-height:31vh;overflow:auto';
    note.setAttribute('role','status');
    const cancel=btn('ci-btn','取消'),ok=btn('cut-dialog-btn','核对清单');
    bar.append(cancel,ok);d.append(label,note,bar);
    let busy=false,digest='';
    const update=()=>{
      for(const control of [pick,path,lane,packed])control.disabled=busy;
      ok.disabled=busy||!path.value.trim();
      ok.textContent=busy?'核对中…':digest?'确认替换整轨':'核对清单';
    };
    function reset(text=''){digest='';note.textContent=text;update();}
    pick.onchange=()=>{path.value=pick.value;reset();};
    path.oninput=()=>{pick.value=path.value;reset();};
    lane.onchange=packed.onchange=()=>reset();
    cancel.onclick=()=>d.close();d.onclose=()=>d.remove();
    d.addEventListener('keydown',e=>e.stopPropagation());
    const changed='这一集已变，请重新打开并核对清单。';
    ok.onclick=async()=>{
      if(busy||ok.disabled||!d.open)return;
      if(!current())return reset(changed);
      busy=true;update();
      try{
        const r=await readLevels(d,folder,{style:'replaceRows',file,hash,track:lane.value,rel:path.value.trim(),packed:!!packed.checked,digest});
        if(!d.open)return;
        if(!current())return reset(changed);
        if(r?.message)return reset(r.message);
        if(!digest&&r?.digest&&r.summary){
          digest=r.digest;note.textContent=r.summary+'\n确认后可以一步撤销。';cancel.focus();return;
        }
        if(!digest||r?.digest!==digest||!r.before||!r.after)return reset('清单未核对，请重试。');
        const before=M.normalize(r.before),after=M.normalize(r.after);
        if(before.dropped.length||after.dropped.length||!sameContent(before.doc,M.normalize(doc).doc))return reset(changed);
        d.close();S.sel=[];S.trans=null;S.tracks.select([]);
        commit(after.doc,'按表替换了整轨片段',true);
        focusTl();
      }catch(e){if(d.open)reset(plain(e));}
      finally{busy=false;update();}
    };
    update();S.host.append(d);d.showModal();
    try{
      const r=await S.api.cut('preset',{folder,edit:{style:'newFromTable',action:'list'}});
      if(!d.open||!current())return;
      for(const rel of r?.tables||[])if(/\.(csv|tsv)$/i.test(rel))pick.add(new Option(rel,rel));
      if(!path.value&&!busy)note.textContent='先核对要替换的轨道和片段数，确认后才会改动时间线。';
    }catch(e){if(d.open&&!busy&&!path.value)reset(plain(e));}
  }
  async function keepVersion(){
    const {folder,gen,ep,doc}=S;
    const active=()=>S.visible&&o.folder()===folder&&S.folder===folder&&S.gen===gen&&S.ep===ep&&S.doc===doc;
    await flush();
    if(!active()||ro()||S.conflict)return;
    const {file,hash}=S;
    if(!file||!hash||saving()||S.liveBase||R.saved.classList.contains('bad')||
       [file,ep?.id].some(k=>k&&localStorage.getItem(stashKey(folder,k))))
      return toast('时间线还没保存好，请稍后再试。');
    try{
      const r=await S.api.cut('preset',{folder,edit:{style:'keepVersion',file,hash}});
      if(!active()||S.hash!==hash||S.file!==file||S.conflict)return;
      if(r?.message||!r?.file)return toast(r?.message||W0('failed'));
      toast(W0(r.duplicate?'backupDuplicate':'backupSaved'));
    }catch(e){if(active())toast(plain(e));}
  }
  // ---- 提示 ----
  // 要你选的（两边都改了、恢复没存上的改动）一直在，选了才走，占一整行。不用选的浮在画面上面，过一会儿自己收，不挤动下面的时间线：
  // 办好了、说一声的 6 秒，提醒 12 秒，没办成的 20 秒；鼠标停在上面、窗口不在前面时不算时间。提醒和没办成的收起后在顶栏留一个小三角，点它再看
  const BAR_STAY={ok:6000,info:6000,warn:12000,bad:20000};let barTimer=0;
  function say(kind,text,actions){if(!R.bar)return;clearInterval(barTimer);foldBar(null);const ask=!!(actions&&actions.length);
    R.bar.className='cut-bar '+kind+(ask?'':' brief');R.bar.replaceChildren(el('span','cut-bar-text',text));
    for(const [t,fn] of actions||[]){const b=btn('cut-bar-btn',t);b.onclick=fn;R.bar.append(b);}
    if(ask)return;
    const x=btn('cut-bar-x','×','关掉这条提示');x.onclick=clearBar;R.bar.append(x);
    let left=BAR_STAY[kind]||BAR_STAY.warn;
    barTimer=setInterval(()=>{if(!S.visible||document.hasFocus&&!document.hasFocus()||R.bar.matches(':hover')||R.bar.contains(document.activeElement))return;
      left-=250;if(left>0)return;clearBar();if(kind==='warn'||kind==='bad')foldBar({kind,text});},250);}
  // 导完剪辑工程、框已经关了才查出来的（以前导的几份没遮好）：等提醒条空着时说，不顶掉要用户选的那条。查的时候换了项目的先留着，回到那个项目再说
  function tellOlder(folder,rows){const all=S.older||(S.older=new Map());if(rows)all.set(folder,[...new Set([...(all.get(folder)||[]),...rows])]);
    const now=all.get(S.folder);if(!now||!S.visible||!S.doc||o.folder()!==S.folder||!R.bar.classList.contains('hidden'))return;
    all.delete(S.folder);say('warn',now.join(''));}
  function foldBar(b){S.barFold=b;if(!R.barMini)return;R.barMini.className='cut-bar-mini'+(b?' '+b.kind:' hidden');R.barMini.title=b?b.text:'';if(b)R.barMini.setAttribute('aria-label',b.text);else R.barMini.removeAttribute('aria-label');}
  function clearBar(){clearInterval(barTimer);foldBar(null);if(R.bar){R.bar.className='cut-bar hidden';R.bar.replaceChildren();}}
  // back：旁边放一个「撤销」，撤的是刚做完的这一步。留 10 秒，鼠标停在上面、焦点在按钮上时不收
  let toastTimer=0;function toast(text,back,preview=false){if(!R.view||!preview&&ro())return;let t=R.view.querySelector('.cut-toast');if(!t){t=el('div','cut-toast');t.setAttribute('role','status');R.view.append(t);}t.textContent=text;S.lastToast=text;t.classList.add('on');clearTimeout(toastTimer);t.classList.remove('back');
    if(!back){toastTimer=setTimeout(()=>t.classList.remove('on'),Math.min(7000,Math.max(2600,1200+String(text).length*90)));return;}   // 字多的多留一会儿，读得完
    const step=S.hist.past[S.hist.past.length-1],hide=()=>{if(t.matches(':hover')||t.contains(document.activeElement))toastTimer=setTimeout(hide,1500);else t.classList.remove('on');},b=btn('cut-bar-btn','撤销');
    b.onmousedown=e=>e.preventDefault();b.onclick=()=>{t.classList.remove('on');if(S.hist.past[S.hist.past.length-1]===step)undo();};t.append(b);t.classList.add('back');toastTimer=setTimeout(hide,10000);}
  function plain(e){return String(e&&e.message||e||'').replace(/^Error invoking remote method '[^']+': (Error: )?/,'');}
  function showKeys(){
    if(document.querySelector('dialog[open]'))return;
    if(!root.CutShortcuts)return toast('快捷键还没加载好，稍后再试。');
    closeMenu();
    root.CutShortcuts.show(S.host,el,btn,()=>{refreshKeyHints();previewTick();});   // 保存了马上交一次样子：AI 看到的不是半秒前的
  }
  // 全屏预览：整个播放器（预览加底下那排播放、画质、退出按钮）铺满窗口，再请主进程把窗口设成全屏（自查模式里主进程只记一笔、窗口不动）；Esc 或再点一下退出。
  // 不用元素全屏（requestFullscreen）：AI 发命令时没有用户手势会被拒，看不见的自查窗口里调它会让窗口露出来
  function fullscreen(){return setFull(!S.full);}
  async function setFull(on){on=!!on;if(!R.stage)return;S.full=on;R.view.classList.toggle('cut-full',on);document.body?.classList?.toggle('cut-fullscreen',on);R.full.title=on?'退出全屏（Esc）':'全屏预览';R.full.setAttribute('aria-pressed',String(on));fitCanvas();
    let w=false;if(S.folder&&S.api)try{w=!!(await S.api.cut('preview-full',{folder:S.folder,on})).window;}catch{}
    if(S.full===on)S.pvWin=on&&w;}
  function setQuality(q){q=root.CutPreview&&root.CutPreview.quality(q);if(!q)return;S.pq=q;if(R.pq)R.pq.value=q;try{localStorage.setItem('viola.cut.previewQuality',q);}catch{}fitCanvas();}
  // AI 的 cut preview 命令：剪辑页开着时每半秒把现在的样子交给主进程（写进 .creator/cut/preview-state.json），顺便取回命令留的请求，照做以后记下编号
  // 同一条路也带时间线看得见的范围（cut zoom）和快捷键是哪一套（cut shortcuts --use）
  function previewState(){const c=R.canvas,K=root.CutShortcuts;return {full:S.full,window:S.pvWin,quality:S.pq,canvas:c?[c.width,c.height]:[0,0],shown:c?[parseInt(c.style.width)||0,parseInt(c.style.height)||0]:[0,0],file:S.file||'',done:S.pvDone,
    zoom:S.tracks&&S.tracks.viewRange?S.tracks.viewRange():null,keys:K&&K.status?{...K.status(),said:S.keysSaid||''}:null};}
  let pvBusy=false;
  async function previewTick(){if(pvBusy||!S.visible||!S.folder||!S.api||!root.CutPreview)return;pvBusy=true;const folder=S.folder;
    try{const r=await S.api.cut('preview',{folder,state:previewState()});if(folder!==S.folder||!S.visible)return;
      const a=root.CutPreview.accept(r&&r.ask,Date.now(),S.pvDone);if(!a)return;
      if('quality' in a)setQuality(a.quality);if('full' in a&&a.full!==S.full)await setFull(a.full);
      // 只缩正在看的那一集（不是这一集命令会照实说）。AI 刚加长了这一集紧接着缩：页面还是旧长度，先把磁盘上的新版读进来再缩
      if('zoom' in a&&a.zoom.file===S.file&&S.tracks&&S.tracks.showRange){if(S.doc&&M.duration(S.doc)<a.zoom.to-1e-3){S.lastPeek=0;await peek();}
        if(folder!==S.folder||!S.visible)return;S.tracks.showRange(a.zoom.from,a.zoom.to);}
      // 用户自己改过键、AI 没说问过（force）：这里照现在的样子再拦一次，命令那边看的样子可能是旧的
      if('keys' in a&&root.CutShortcuts&&root.CutShortcuts.use){const K=root.CutShortcuts;
        S.keysSaid=!a.force&&K.status().preset==='custom'?'用户自己改过快捷键，没换。':K.use(a.keys);refreshKeyHints();}
      S.pvDone=a.id;await S.api.cut('preview',{folder,state:previewState()});}
    catch{}finally{pvBusy=false;}}
  function openExport(){if(!S.doc)return;if(!M.duration(S.doc))return toast('时间线上还没有东西');S.player.pause();
    const folder=S.folder,gen=S.gen;
    root.CutExport.open({reviewIn:S.reviewIn,reviewOut:S.reviewOut,host:S.host,api:S.api,folder,doc:S.doc,viola:violaName,hasProject:()=>S.visible&&o.folder()===folder,isCurrent:()=>S.visible&&o.folder()===folder&&S.gen===gen,current:()=>S.doc,flush,posts:()=>S.posts,reverseWhy:()=>S.reversing?null:S.reverseWhy,remake:async pending=>{await makeReversed(pending);await flush();return S.doc;},mediaDur:rel=>mediaDuration(rel),toast,
      setRaw,confirmMoved,openPost:id=>root.PostUI&&root.PostUI.open(folder,id)});}
  // 这一集现在为什么还不能拿文件去导工程：两边都改了、有人在剪、还没存好。能拿时回空的
  function unsettled(){if(S.conflict)return 'conflict';if(ro())return 'cutting';
    return saving()||S.liveBase||!S.file||!S.hash||R.saved.classList.contains('bad')||[S.file,S.ep?.id].some(k=>k&&localStorage.getItem(stashKey(S.folder,k)))?'unsaved':'';}
  // 「文件」菜单里几件事要用的（project-ui.js），点的时候现取
  function projectCtx(){const {folder}=S,here=()=>S.visible&&o.folder()===folder&&S.folder===folder;S.player.pause();
    return {host:S.host,api:S.api,folder,from:R.fileBtn,toast,here,empty:()=>!S.doc||!M.duration(S.doc),show:id=>open(id),openPost:id=>root.PostUI&&root.PostUI.open(folder,id),
      seek:t=>{S.player.pause();S.player.seek(snapFrame(t));S.tracks.setTime(t,true);focusTl();},
      // 改过的先等它存好；AI 交的草稿还没有时间线文件，这时存一份。还动不了的回 why
      ready:async()=>{await flush();if(!here()||!S.doc)return {};if(!S.file&&!ro())await save();return {file:S.file,hash:S.hash,why:unsettled()};}};}
  // ---- 快捷键（只在时间线页开着、没在打字时） ----
  const keyActions={
    split,left:()=>trim('left'),right:()=>trim('right'),del,ripple:rippleDelete,
    dissolve:()=>dropTrans('dissolve',T(),null),attributes:pasteOptions,find:findText,
    prevKey:()=>effect('prev'),nextKey:()=>effect('next'),
    play:()=>S.player.toggle(),reverse:()=>reviewKey('j'),pause:()=>reviewKey('k'),forward:()=>reviewKey('l'),
    in:()=>reviewKey('i'),out:()=>reviewKey('o'),loop:loopReview,clear:clearReview,
    prev:()=>step(-1),next:()=>step(1),back5:()=>step(-5),ahead5:()=>step(5),
    prevCut:()=>jumpCut(-1),nextCut:()=>jumpCut(1),
    start:()=>{S.player.pause();S.player.seek(0);},end:()=>{S.player.pause();S.player.seek(M.duration(S.doc));},
    full:fullscreen,undo,redo,copy:()=>copy(false),cut:()=>copy(true),paste,all:selectAll,group:groupSel,ungroup:ungroupSel,
    snap:()=>{S.snap=!S.snap;drawTools();toast(S.snap?'自动吸附：开':'自动吸附：关');},
    magnet:()=>{S.magnet=!S.magnet;drawTools();toast(S.magnet?'主轨磁吸：开':'主轨磁吸：关');},
    mark:addMarker,zoomIn:()=>zoom(1.4),zoomOut:()=>zoom(1/1.4),
    fit:()=>{if(ro()&&S.tracks.setWhole){S.tracks.setWhole(true);drawLock();}else S.tracks.fit();},
    export:openExport,help:showKeys
  };
  const editingKeys=new Set(['split','left','right','del','ripple','dissolve','attributes','find','undo','redo',
    'cut','paste','group','ungroup','mark']);
  const repeatKeys=new Set(['prevKey','nextKey','prev','next','back5','ahead5','prevCut','nextCut','zoomIn','zoomOut']);
  function typing(e){
    return (e.composedPath?.()||[e.target]).some(t=>t&&(t.isContentEditable||
      ['INPUT','TEXTAREA','SELECT'].includes(t.tagName)||t.matches?.('[role="textbox"],[role="searchbox"],[role="combobox"],[role="slider"]')));
  }
  // 预演窗口关闭后仍在页面中。只有实际显示的模态框才接管键盘。
  function modalVisible(){
    if(document.querySelector('dialog[open]'))return true;
    for(const d of document.querySelectorAll?.('[role="dialog"][aria-modal="true"]:not([hidden])')||[]){
      if(d.checkVisibility?d.checkVisibility({visibilityProperty:true}):d.getClientRects().length>0)return true;
    }
    return false;
  }
  // 页面上选着字（和 Viola 说话里的话、报错说明）时，Ctrl+C 是复制字，不当成复制片段
  const pickedText=()=>{const s=root.getSelection?.();return !!s&&!s.isCollapsed&&String(s)!=='';};
  function keydown(e){
    const keys=root.CutShortcuts;
    // 用 Tab 走到画质下拉上时，Esc 也要能退出全屏（下拉收着时它自己不用 Esc）
    if(e.key==='Escape'&&S.full&&R.pq&&e.target===R.pq&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&!e.defaultPrevented){setFull(false);e.preventDefault();e.stopPropagation();return;}
    if(!S.visible||!S.doc||!keys||S.host?.classList?.contains?.('cut-opening')||e.defaultPrevented||keys.composing(e)||typing(e)||modalVisible())return;
    const k=e.key,sh=e.shiftKey;
    // 顶栏的下拉（换集、导出旁边的、文件）开着：上下键在里面走，Esc 收起、焦点回按钮，别的键不当成剪辑的快捷键
    const drop=topMenus().find(([m])=>m&&!m.classList.contains('hidden'));
    if(drop&&(e.ctrlKey||e.metaKey||e.altKey)&&drop.some(x=>x.contains?.(e.target)))return;   // 焦点在菜单里：带 Ctrl 的也不落到底下的片段上
    if(drop&&!e.ctrlKey&&!e.metaKey&&!e.altKey){const [m,b]=drop;
      if(k==='Escape'){hideTop(m,b);b.focus();e.preventDefault();e.stopPropagation();return;}
      if(k==='ArrowDown'||k==='ArrowUp'){const it=[...m.querySelectorAll('button:not(:disabled),summary')].filter(x=>x.getClientRects().length),i=it.indexOf(document.activeElement),to=k==='ArrowDown'?i+1:i<0?it.length-1:i-1+it.length;
        if(it.length)it[to%it.length].focus();e.preventDefault();e.stopPropagation();return;}
      if(k==='Tab'||k==='Enter'||k===' ')return;
      if(m.contains(e.target)||b.contains(e.target))return;   // 焦点在菜单里：Delete、字母键都不落到底下选中的片段上
    }
    if((k===' '||k==='Enter')&&topMenus().some(([,b])=>b&&b===e.target))return;   // 走到带下拉的按钮上按空格、回车是打开它
    const inMenu=!!S.menu?.contains?.(e.target);   // 焦点在右键菜单、回看菜单里：删除这些改片子的键不落到底下选中的片段上
    if(S.menu?.classList.contains('cut-review-menu')){
      if(k==='Escape'){closeMenu();R.review.focus();e.preventDefault();e.stopPropagation();return;}
      if(['ArrowUp','ArrowDown','Tab','Enter'].includes(k)||k===' '&&!sh)return;
      if(inMenu&&editingKeys.has(keys.lookup(e)))return;
      closeMenu();
    }else if(inMenu&&k!=='Escape')return;
    if(k==='Escape'&&S.full&&!S.menu&&!e.ctrlKey&&!e.metaKey&&!e.altKey){setFull(false);e.preventDefault();e.stopPropagation();return;}
    if(k==='Escape'&&!e.ctrlKey&&!e.metaKey&&!e.altKey){
      if(S.menu)closeMenu();
      else if(S.sel.length){S.sel=[];S.tracks.select([]);drawSide();}
      else return;
      e.preventDefault();e.stopPropagation();return;
    }
    if((e.ctrlKey||e.metaKey)&&!e.shiftKey&&!e.altKey&&String(k).toLowerCase()==='c'&&pickedText())return;
    const id=keys.lookup(e);
    if(!id)return;
    e.preventDefault();e.stopPropagation();
    if(e.repeat&&!repeatKeys.has(id))return;
    if(ro()&&editingKeys.has(id))return nudge();
    keyActions[id]();
  }
  // ---- 实时剪辑：成员用 cut 命令改这一集时，把每一步演出来（stage.js），这期间只能看（live.js）----
  // 现场记录每 300 毫秒读一次新加的几行；谁在剪由主进程按 busy.json 和这里交过去的各位手上的活（核心状态里的 job）算。
  // 锁着的这段时间（S.lv.hold）页面上显示的那一版（S.doc）可以比磁盘慢几秒：磁盘上读到的每一版交给台（stage），由它一步步演到和磁盘一致；
  // 成员都收工、剩下的演完、显示的和磁盘一样了，才解锁。
  const ro=()=>!!(S.file&&(S.lv.cut.length||S.lv.hold));
  // 核心状态里每位成员一行（seat、code、job）。入口接好时由 o.seats 给；没接时读项目页的那份（只认同一个项目的）
  function seatRows(){if(o.seats){const v=o.seats();return Array.isArray(v)?v:null;}
    const snap=root.creatorPage&&root.creatorPage.getSnapshot&&root.creatorPage.getSnapshot();return snap&&snap.folder===S.folder&&Array.isArray(snap.seatStates)?snap.seatStates:null;}
  // 称呼用用户看到的那个（Viola、审片员、临时成员的名字）；没有就用命令写的
  const knownTitle=new Map();
  function titleOf(seat,fallback){const t=titleOf0(seat,fallback);if(t&&t!==seat){knownTitle.set(seat,t);return t;}return knownTitle.get(seat)||t;}
  function titleOf0(seat,fallback){if(o.name){const n=o.name(seat);if(n)return n;}const snap=root.creatorPage&&root.creatorPage.getSnapshot&&root.creatorPage.getSnapshot();
    const n=snap&&snap.folder===S.folder&&snap.names&&snap.names[seat];return (typeof n==='string'&&n)||(seat==='viola'?violaName():fallback||seat);}
  // 颜色和成员墙上同一套：整排成员一起取色（BadgeWall.seatColors），不在墙上的按名字取
  function colorOf(seat){const B=root.BadgeWall;if(!B)return '#5b84e8';const rows=(seatRows()||[]).filter(s=>s&&s.seat&&s.seat!=='owner');const key=rows.map(s=>s.seat).join('|');
    if(key!==S.lv.colorKey){S.lv.colorKey=key;S.lv.colors=rows.length&&B.seatColors?B.seatColors(rows,root.CREATOR_FIGURE_PACK):{};}
    const c=S.lv.colors&&S.lv.colors[seat]||B.pickSeatColor&&B.pickSeatColor(seat,root.CREATOR_FIGURE_PACK);return c&&c.ring||'#5b84e8';}
  const roUi=()=>!!(S.host?.classList?.contains?.('cut-ro')||S.inspector?.host?.inert);
  const lockBarShown=()=>!!(R.lock?.classList?.contains?.('cut-lock')&&!R.lock.classList.contains('off'));
  function resetTracksLive(forceEmpty){
    if(S.tracks?.whole&&S.tracks.setWhole)S.tracks.setWhole(false);
    if(S.tracks?.empty&&(forceEmpty||S.tracks.empty.dataset?.motionMask==='1')){
      S.tracks.empty.textContent='把左边的素材拖到这里';
      if(S.tracks.empty.dataset)delete S.tracks.empty.dataset.motionMask;
    }
  }
  function liveReset(){const A=S.act;A.items=[];A.keys=new Set();A.seats={};A.first=true;const L=S.lv;const was=!!(L.cut.length||L.hold||roUi()||lockBarShown());clearTimeout(L.looseT);L.looseT=0;L.off=null;L.file=null;L.cut=[];L.ev=[];L.shown=[];L.key='';L.stopping.clear();L.pushed=false;L.hold=false;L.loose=0;L.autoed=false;
    clearTimeout(mediaTimer);mediaTimer=0;mediaNext=0;S.mediaDoc=null;
    L.revealed=false;L.ended='';L.jobs=new Map();L.ends=new Map();L.gone=null;S.availDoc=null;S.talkDoc=null;
    if(L.stage)L.stage.reset();if(was)resetTracksLive(false);if(was)drawLock(false);resetPane();}
  // 台：页面里只有一个，第一次用到时建（光标层挂在整页上，能从素材栏走到时间线）
  function stage(){const L=S.lv;if(L.stage||!root.CutStage||!root.CutStage.Stage||!S.host||!S.tracks)return L.stage||null;
    L.stage=new root.CutStage.Stage(S.host,{shown:()=>S.doc,point,perform,played,idle:()=>stageIdle(),poke:()=>{S.lastPeek=0;}});return L.stage;}
  // 这一条要不要演：在剪的成员的，或者这一轮活还在跑的成员说的一声
  // 在剪的几位此刻是不是都在等回话、没人在改时间线：回 {seat,title,on:'peer'|'owner'|'unknown',who} 或 null
  function waitState(){const rows=seatRows()||[];const list=S.lv.cut;if(!list.length)return null;let first=null;
    for(const c of list){const r=rows.find(s=>s&&s.seat===c.seat);if(!r||r.code!=='waiting')return null;if(!first)first={c,r};}
    const on=(first.r.waiting_on||[]).filter(Boolean);const peers=on.filter(x=>x!=='owner'&&x!=='desk');
    return {seat:first.c.seat,title:first.c.title,on:on.includes('owner')?'owner':peers.length?'peer':'unknown',who:peers.map(s=>titleOf(s)).join(root.CutLive?root.CutLive.WORDS.A1sep:'、')};}
  function waitWords(kind){const LW=root.CutLive,w=waitState();if(!LW||!w)return null;const id=kind+'_'+w.on;if(!LW.WORDS[id])return null;return LW.w(id,{称呼:w.title,在等谁:w.who});}
  // 这一位手上的活还在跑（只是在找素材、看、等）：光标留着
  function feedsLater(seat){const r=(seatRows()||[]).find(s=>s&&s.seat===seat);return !!(r&&r.job!=null);}
  function feeds(e){const L=S.lv;if(L.cut.some(c=>c.seat===e.seat&&(e.job==null||root.CutLive.sameJob(c,e))))return true;if(e.op!=='note'&&!e.act)return false;const r=(seatRows()||[]).find(s=>s&&s.seat===e.seat);return !!(r&&r.job!=null&&e.job!=null&&String(r.job)===String(e.job));}
  async function liveNow(){const L=S.lv;for(let i=0;i<20&&L.busy;i++)await pause(25);if(!L.busy)await liveTick(true);}
  const LOOSE_MS=6000;
  function rememberCutEnds(rows){
    const L=S.lv,snap=root.creatorPage?.getSnapshot?.();
    if(snap&&snap.folder!==S.folder)return null;
    root.CutLive.rememberEnds(L.jobs,rows,snap?.events,L.ends);
    return rows;
  }
  async function liveTick(quiet){const L=S.lv;if(!root.CutLive||!S.visible||!S.folder||L.busy)return;
    if(!S.file){if(L.file||L.cut.length||L.hold||roUi())liveReset();drawLivePane();return;}
    if(L.file!==S.file){liveReset();L.file=S.file;}
    const folder=S.folder,file=S.file,rows=seatRows();const jobs=rows?Object.fromEntries(rows.filter(s=>s&&s.seat).map(s=>[s.seat,s.job==null?null:s.job])):null;
    L.busy=true;let r;try{r=await S.api.cut('live',{folder,file,offset:L.off,jobs});}catch{return;}finally{L.busy=false;}
    if(!S.visible||folder!==S.folder||file!==S.file||L.file!==file)return;
    if(r.first||r.reset){
      L.ev=[];
      if(r.reset)L.stage?.reset();
      if(L.hold&&S.doc)L.stage?.disk(S.doc);
    }
    L.off=r.offset;L.ev=L.ev.concat(r.events||[]).slice(-400);
    const cut=(r.cutting||[]).map(c=>Object.assign({},c,{title:titleOf(c.seat,c.title)}));const wrows=rows||[];const key=cut.map(c=>{const r=wrows.find(s=>s&&s.seat===c.seat);return c.seat+':'+c.job+':'+c.title+':'+(r&&r.code)+':'+((r&&r.waiting_on)||[]).join(',');}).join('|');
    // 两次轮询之间就写完的改动也会临时上锁。不能把上一轮的结束状态沿用到这次。
    const looseEvents=r.first||r.reset?[]:(r.events||[]).filter(e=>e.phase==='done'&&e.rev!=null&&e.op!=='note'&&
      e.seat!=='owner'&&e.job!=null&&!cut.some(c=>c.seat===e.seat)&&
      !wrows.some(c=>c.seat===e.seat&&c.job!=null&&!root.CutLive.sameJob(c,e)));
    if(looseEvents.length)L.loose=Date.now();
    if(cut.length||looseEvents.length){
      if(!L.hold){L.jobs=new Map();L.ends=new Map();L.ended='';}
      for(const e of looseEvents)if(e.job!=null&&e.seat!=='owner')L.jobs.set(e.seat,e.job);
      for(const c of cut)if(c.job!=null)L.jobs.set(c.seat,c.job);
    }
    if(L.hold||cut.length||looseEvents.length)rememberCutEnds(rows);
    if(!cut.length&&!L.hold&&r.first&&L.ev.length){
      const last=L.ev.findLast(e=>e.job!=null&&e.seat!=='owner'&&e.op!=='note');
      if(last){
        L.jobs=new Map([[last.seat,last.job]]);
        rememberCutEnds(wrows);
        if(L.ends.has(last.seat))L.ended=root.CutLive.outcome(L.jobs,wrows,L.ends);
      }
    }
    L.cut=cut;const st=stage();
    if(!L.hold&&(cut.length||looseEvents.length))lockStart();
    if(key!==L.key||ro()!==roUi()){L.key=key;drawLock();}
    if((r.first||r.reset)&&cut.length&&st?.cur.pin&&root.CutStage?.recentLandings){
      for(const {e,list} of root.CutStage.recentLandings(r.events||[],cut,S.doc,Date.now()/1000))pinChanges(e,list);
    }
    if(!r.first&&!r.reset)for(const e of r.events||[])if(feeds(e)||looseEvents.includes(e)){if(st&&L.hold)st.push(e);else{e.shownAt=Date.now()/1000;L.shown.push(e);}}
    if(L.hold){if(st)st.finish(!cut.length);else if(!cut.length)stageIdle();}
    if(st)for(const seat of st.cur.seats())if(!cut.some(c=>c.seat===seat)&&!(st.q.get(seat)||[]).length&&!st.running.has(seat)&&!feedsLater(seat))st.cur.remove(seat);
    drawLivePane();if(L.hold&&!quiet)peek();}
  // 锁上：整条时间线收进一屏，右栏换成成员动态，台从磁盘上这一版开始演
  function lockStart(){const L=S.lv,st=stage();L.hold=true;pulseKick();L.shown=L.shown||[];if(st){st.reset();st.disk(S.doc);}
    if(S.tracks&&S.tracks.setWhole)S.tracks.setWhole(true);if(S.tracks&&S.tracks.empty){S.tracks.empty.textContent=root.CutLive.w('F1');S.tracks.empty.dataset.motionMask='1';}}
  // 台演完了：成员都收工了才解锁；显示的那一版换成磁盘上那一版本身（轨道名、标记这些不在片段里的也对上）
  function stageIdle(){const L=S.lv;if(!L.hold||L.cut.length)return;const st=L.stage;if(st&&st.busy())return;
    const left=LOOSE_MS-(Date.now()-(L.loose||0));if(left>0){clearTimeout(L.looseT);L.looseT=setTimeout(()=>{if(L.stage)L.stage.later();else stageIdle();},left+50);return;}
    if(st&&st.target&&S.doc!==st.target){showDoc(st.target,'idle');}
    L.hold=false;resetTracksLive(true);if(st){st.snaps?.clear();st.latest?.clear();for(const seat of st.cur.seats())st.cur.remove(seat);}drawLock(true);}
  // 显示的那一版换成 d：轨道只动变了的片段，播放器不跳，总时长跟着变
  function showDoc(d,why){if(S.failed||S.conflict||blockedLeave())return;if(root.__cutTrace&&root.CutStage&&S.doc){const df=root.CutStage.diffDocs(S.doc,d);root.__cutTrace.push(['doc',why||'?',Math.round(performance.now()),df.filter(x=>x.type==='add').map(x=>x.id),df.filter(x=>x.type!=='add').map(x=>x.id),S.doc.revision,d.revision,S.lv.stage&&S.lv.stage.target&&S.lv.stage.target.revision]);}S.doc=d;S.maxRev=Math.max(S.maxRev||0,d&&d.revision||0);S.tracks.setDoc(d,{patch:true});dropCopies(d);S.player.setDoc(d,true);reviewBounds();const all=M.timecode(M.duration(d),d.canvas.fps);if(R.tcAll.textContent!==all)R.tcAll.textContent=all;
    if(S.tracks.whole&&S.tracks.keepWhole)S.tracks.keepWhole();drawTools();timelineMedia(d);drawPreview();}
  // 所有坐标都由当前时间线或明确被查看的素材给出。没有秒数时不能把光标安在零秒。
  function point(p){
    if(p.e?.act){
      const e=p.e;
      if(e.kind!=='look'||!e.target)return null;
      if(!isFilm(e.target))return cardOf(e.target);
      if(!e.ats?.length||!stemOf(S.file)||!e.target.includes(stemOf(S.file)))return null;
    }
    const T=S.tracks;
    if(!T?.pointAt||!S.host||!Number.isFinite(p.at)||p.at<0)return null;
    if(p.track&&T.rowEls&&!T.rowEls.has(p.track))return null;
    const q=T.pointAt(p.track,p.at);
    if(!q)return null;
    const b=S.host.getBoundingClientRect(),v=T.scroll?.getBoundingClientRect?.();
    if(v&&(q.x<v.left||q.x>v.right||q.y<v.top||q.y>v.bottom))return null;
    if(T.corner&&q.x<T.corner.getBoundingClientRect().right-.5)return null;
    if(p.track&&T.rulerBox&&q.y<T.rulerBox.getBoundingClientRect().bottom)return null;
    return {x:q.x-b.left,y:q.y-b.top,exact:true};
  }
  function refreshPins(){
    const L=S.lv;
    if(!L.stage?.cur.m?.size||L.pinFrame||!S.visible)return;
    L.pinFrame=requestAnimationFrame(()=>{
      L.pinFrame=0;
      if(!S.visible)return;
      L.stage?.cur.reflow(point);
      if(S.tracks?.zoomAnim)refreshPins();
    });
  }
  function pinChanges(e,list){
    const cur=S.lv.stage?.cur;
    if(!S.visible||!cur||!list?.length)return;
    const clips=list.filter(ch=>ch.after&&S.tracks?.nodeOf?.(ch.id));
    const main=root.CutStage.mainChange(clips,e);
    if(!main)return;
    const c=cur.ensure(e.seat,colorOf(e.seat),titleOf(e.seat,e.title));
    cur.label(e.seat,'',c.title,KIND_ICON.cut);
    for(const ch of clips)cur.mark(e.seat,ch.id,S.tracks.nodeOf(ch.id));
    cur.pin(e.seat,{clip:main.id,track:main.track,at:main.after.start});
    refreshPins();
  }
  // 只有成员真在查看这个素材、而且它在可见区时才有位置。
  function cardOf(rel){if(!rel||!R.libBody)return null;const card=[...R.libBody.querySelectorAll('.cut-card')].find(c=>c.dataset.rel===rel);if(!card)return null;
    const r=card.getBoundingClientRect(),v=R.libBody.getBoundingClientRect();if(r.bottom<v.top+8||r.top>v.bottom-8||!r.width)return null;const b=S.host.getBoundingClientRect();return {x:r.left-b.left+r.width*0.5,y:r.top-b.top+r.height*0.42,rect:r};}
  // 一步开演：光标换上这一步的说法，右栏那一行换字
  // 光标只给真在改这一集时间线的成员（原来审片员只是在看试看片，时间线上也冒出它的光标）：此刻登记在剪的，或者这一回锁上以来改过这一集、还是同一轮活的。只看片、等回话、写标题的成员不画光标，成员动态里照旧有它一行、刻度尺上照旧有它看的那几秒
  function editing(e){const L=S.lv;if(L.cut.some(c=>c.seat===e.seat))return true;const j=L.hold&&L.jobs?L.jobs.get(e.seat):null;return j!=null&&e.job!=null&&String(j)===String(e.job);}
  function played(e,phase){const L=S.lv,st=L.stage;if(phase!=='start')return;
    const located=e.phase==='done'&&e.act&&e.kind==='look'&&editing(e)&&point({e,at:e.at});
    if(st&&e.seat&&located){const c=st.cur.ensure(e.seat,colorOf(e.seat),titleOf(e.seat,e.title));
      const stopping=L.stopping.has(e.seat);const LW=root.CutLive;const full=stopping?c.title+' · '+LW.w('C3'):LW.w('C2',{称呼:c.title,在做的事:e.what||''})+(e.why?'\n'+LW.w('C2why',{原因:e.why}):'');st.cur.label(e.seat,'',full,KIND_ICON[kindOf(e)]||'');}
    // 下一条记录到来时替换这位成员上一次的意图，保留已完成的步骤。
    const previous=L.shown.findLastIndex(x=>x.seat===e.seat&&x.phase==='aim');
    if(previous>=0)L.shown.splice(previous,1);
    e.shownAt=Date.now()/1000;L.shown.push(e);
    while(L.shown.length>400){
      const removed=L.shown.shift();
      if(removed.phase!=='aim'&&L.stepsDone>0)L.stepsDone--;
    }
    drawLivePane();}
  const pause=ms=>new Promise(r=>setTimeout(r,ms));
  // 光标按实际剪点移动，片段只按核实过的变更更新。
  async function perform(seat,e,plan,speed,cur){const T=S.tracks,C=root.CutStage,delta=plan.delta,ref=plan.ref||S.doc;
    // 只新建轨道时没有片段位置，不放光标。
    if(!delta.length&&e&&ref?.revision===e.rev&&e.op==='track'&&e.track&&ref&&ref.tracks&&ref.tracks.some(t=>t.id===e.track)&&!(S.doc.tracks||[]).some(t=>t.id===e.track)&&C.addTracks){showDoc(C.addTracks(S.doc,[e.track],ref),'perform:track');return;}
    if(!T||!delta.length){
      if(e&&plan.marks?.length)pinChanges(e,plan.marks.filter(ch=>plan.fresh(ch)&&
        (S.doc.tracks||[]).some(t=>t.id===ch.track&&t.clips.some(c=>c.id===ch.id&&c.start===ch.after?.start&&c.duration===ch.after?.duration))));
      return;
    }
    const kindOfTrack=id=>{const t=(ref.tracks||[]).find(x=>x.id===id)||(S.doc.tracks||[]).find(x=>x.id===id);return t?t.kind:'video';};
    const main=C.mainChange(delta,e);let kind=plan.quiet||!seat?'quiet':C.kindOf(main,e&&e.op,kindOfTrack(main.track));
    // 切开：一处变短（起点不动）加一处新的从它尾巴开始
    let split=null;if(kind==='split'||kind==='trim'||kind==='drop'){const left=delta.find(c=>c.type==='change'&&Math.abs(c.before.start-c.after.start)<1e-3&&c.after.duration<c.before.duration-1e-3);
      const right=left&&delta.find(c=>c.type==='add'&&c.track===left.track&&Math.abs(c.after.start-(left.after.start+left.after.duration))<1e-3);if(left&&right){split={left,right};kind='split';}}
    if(kind==='split'&&!split)kind='touch';
    const sp=Math.max(1,speed);
    if(seat&&cur.ensure){
      const c=cur.ensure(seat,colorOf(seat),titleOf(seat,e.title));
      cur.label(seat,'',c.title,KIND_ICON.cut);
    }
    // 1 光标过去
    if(seat){if(kind==='drop'||kind==='type'){
        await cur.travel(seat,point({track:main.track,at:main.after.start,seat}),sp);}
      else if(kind==='split'){await cur.travel(seat,point({track:split.left.track,at:split.right.after.start,seat}),sp);}
      else if(kind==='trim'){const b=main.before,right=Math.abs(b.start-main.after.start)<1e-3;await cur.travel(seat,point({track:main.track,at:right?b.start+b.duration:b.start,seat}),sp);}
      else if(kind==='move'){const b=main.before;await cur.travel(seat,point({track:main.fromTrack||main.track,at:b.start,seat}),sp);}
      else{const x=main.after||main.before;await cur.travel(seat,point({track:main.track,at:x.start,seat}),sp);}}
    // 另一位的更新可能在移动中先到。同一片段绝不退回更早的状态。
    if(plan.fresh){
      const keep=delta.filter(plan.fresh);
      if(keep.length!==delta.length)return keep.length?perform(seat,e,{...plan,delta:keep},speed,cur):undefined;
    }
    for(const ch of delta){
      cur.unmark?.(ch.id);
      for(const c of cur.m?.values()||[])if(c.seat!==seat&&c.anchor?.clip===ch.id)cur.remove(c.seat);
    }
    // 2 改之前记下：挪的片段原来在哪、要删的片段留个影子
    const rects=new Map(),ghosts=[];for(const ch of delta){if(ch.type==='change'&&T.clipRect){const r=T.clipRect(ch.id);if(r)rects.set(ch.id,r);}if(ch.type==='remove'&&T.ghost){const g=T.ghost(ch.id);if(g)ghosts.push(g);}}
    // 3 换上
    showDoc(C.applyDelta(S.doc,delta,ref),'perform:'+kind);
    if(seat)for(const ch of delta)if(ch.after)cur.mark?.(seat,ch.id,T.nodeOf?.(ch.id));
    // 4 演：主的那一处用它自己的动作，其余（后面跟着挪的、顺带的）安静地滑过去、淡入淡出
    const jobs=[];const an=(f,...a)=>{if(typeof T[f]==='function')jobs.push(Promise.resolve(T[f](...a)).catch(()=>{}));};
    for(const g of ghosts)an('animOut',g,{speed:sp});
    for(const ch of delta){if(split&&(ch===split.left||ch===split.right))continue;if(ch.type==='remove')continue;
      let k=ch===main&&kind!=='quiet'?kind:ch.type==='add'?'fade':(rects.has(ch.id)&&C.kindOf(ch,null,kindOfTrack(ch.track))!=='touch'?'move':kind==='quiet'?'fade-touch':'touch');
      if(k==='drop')an('animIn',ch.id,'drop',{speed:sp});else if(k==='type')an('animIn',ch.id,'type',{speed:sp});else if(k==='fade')an('animIn',ch.id,'fade',{speed:sp});
      else if(k==='trim'){an('animTrim',ch.id,ch.before,{speed:sp});if(seat){const b=ch.before,a=ch.after,right=Math.abs(b.start-a.start)<1e-3;jobs.push(cur.travel(seat,point({track:ch.track,at:right?a.start+a.duration:a.start,seat}),sp,null,380/sp));}}
      else if(k==='move'){an('animMove',ch.id,rects.get(ch.id),{speed:sp});if(seat&&ch===main){const a=ch.after;jobs.push(cur.travel(seat,point({track:ch.track,at:a.start,seat}),sp,null,400/sp));}}
      else if(k==='touch')an('animTouch',ch.id,{speed:sp});}
    if(split)an('animSplit',split.left.id,split.right.id,split.right.after.start,{speed:sp});
    await Promise.all(jobs);
    if(seat&&e){
      const current=delta.filter(ch=>!plan.fresh||plan.fresh(ch));
      if(current.length)pinChanges(e,current);
      if(current.length&&current.every(ch=>ch.type==='remove'))cur.remove?.(seat);
    }}
  // 停：按下就说正在让谁停下，光标写「收尾中」；都停住以后说「已停下」
  function stopSeats(seats,b){if(b)b.disabled=true;for(const s of seats)S.lv.stopping.add(s);const stq=S.lv.stage;if(stq)for(const s of seats){const q=stq.q.get(s);if(q)q.length=0;}drawLock();drawLivePane();
    const st=S.lv.stage;if(st)for(const s of seats){const c=st.cur.get(s);if(c)st.cur.label(s,'',c.title+' · '+root.CutLive.w('C3'));}
    for(const seat of seats){const who=titleOf(seat);if(o.stop)o.stop(seat,who);else if(root.TeamUI&&root.TeamUI.Stop&&root.TeamUI.Stop.run)root.TeamUI.Stop.run(seat,who);}}
  // 锁着时那一条（盖在时间线工具条那一行上）；解开时就在这一条上说一句，过一会儿淡掉
  let unlockTimer=0;
  function showUnlockResult(result){
    const msg=W0(result==='done'?'A4done':result==='stopped'?'A4stopped':result);
    S.lastToast=msg;
    R.lock.replaceChildren(el('span','cut-lock-text',msg));
  }
  function drawLock(was){if(!R.lock)return;const L=S.lv;const list=S.file?L.cut:[];const W=root.CutLive&&(list.length?root.CutLive.lockWords(list):ro()?{tail:'',stops:[]}:null);
    if(!!W!==S.host.classList.contains('cut-ro'))S.tracks?.readOnlyChanged?.();
    S.host.classList.toggle('cut-ro',!!W);if(S.inspector)S.inspector.host.inert=!!W;drawTools();
    // 锁上时属性改不了，右栏下半的属性收起来（对话常驻在上半）；解开时不自己打开，用户点片段再出来
    if(W&&!L.autoed&&R.side){L.autoed=true;if(S.side==='props')setSide('chat');}if(!W&&!membersBusy())L.autoed=false;drawChatHint();
    if(!W){clearTimeout(unlockTimer);if(!was||!S.visible){R.lock.className='cut-lock off';return;}
      L.stopping.clear();L.pushed=false;
      const rows=rememberCutEnds(seatRows());
      L.ended=root.CutLive.outcome(L.jobs,rows,L.ends)||'unknown';
      R.lock.className='cut-lock done';showUnlockResult(L.ended);unlockTimer=setTimeout(()=>{R.lock.className='cut-lock off';},2600);drawLivePane();return;}
    clearTimeout(unlockTimer);R.lock.className='cut-lock';const who=el('span','cut-lock-text');
    const LW=root.CutLive;const stopping=list.filter(c=>L.stopping.has(c.seat));
    if(!list.length)who.append(LW.w('A3'));
    else if(stopping.length){const nm=stopping.map(c=>c.title).join(LW.WORDS.A1sep);who.append(stopping.length<list.length?LW.w('A2',{称呼:nm}):list.length>1?LW.w('A2all'):LW.w('A2last',{称呼:nm}));}   // 叫停了一部分、别人还在剪时不说「显示完就能改」
    else if(waitWords('A1wait'))who.append(waitWords('A1wait'));   // 都在等回话、没人在改时间线
    else{// 平常那句：【几位的称呼】那一处换成带成员色小圆点的称呼
      const parts=W.template.split('【几位的称呼】');who.append(LW.w('',{})||'',parts[0].replace(/【人数】/g,list.length));
      list.slice(0,3).forEach((c,i)=>{if(i)who.append(LW.WORDS.A1sep);const d=el('i','cut-lock-dot');d.style.setProperty('--c',colorOf(c.seat));who.append(d,el('b','',c.title));});
      who.append((parts[1]||'').replace(/【人数】/g,list.length));}
    R.lock.replaceChildren(who,el('span','cut-grow'));
    // 看整条：整条都在一屏里时按不了；用户自己放大以后按一下回到整条
    const whole=!!(S.tracks&&S.tracks.whole);const f=btn('cut-lock-btn whole',root.CutLive.w('A5'),root.CutLive.w(whole?'A5tipOff':'A5tip'));f.disabled=whole;f.classList.toggle('gone',whole);f.onclick=()=>{if(S.tracks&&S.tracks.setWhole)S.tracks.setWhole(true);drawLock();};R.lock.append(f);
    for(const [label,seats] of W.stops){const all=seats.every(s=>L.stopping.has(s));const b=btn('cut-lock-btn stop',label);b.disabled=all;b.title=W.stopTip||'';b.onclick=()=>stopSeats(seats,b);R.lock.append(b);}}
  // ---- 成员动态：右栏里每位成员一行（位置固定、行高固定，只换字），下面是演过的几步（新的一条平稳加在最上面） ----
  const QUIET_S=20;   // 多久没新动作就退回软件那句状态（和项目页对话里那行同一个来源）
  function buildLivePane(){R.livePane=el('div','cut-live');const hd=el('div','cut-chat-hd');R.liveTitle=el('b','',root.CutLive.w('D1'));R.liveTag=el('span','cut-live-tag hidden');R.liveTitle.append(R.liveTag);const ic=el('span','cut-live-hd-ic');ic.innerHTML=I.pulse;ic.setAttribute('aria-hidden','true');R.liveTitle.prepend(ic);hd.append(R.liveTitle);const x=btn('cut-chat-x','×',root.CutLive.w('D4'));R.liveX=x;x.onclick=()=>{S.lv.auto=false;setSide(S.sideBack||'props');};hd.append(x);
    // 谁在剪：每位成员一张卡（称呼、在做什么、为什么、叫停），放在成员动态最上面；从顶栏「成员动态」那个小按钮打开
    const C=root.CutLive;R.who=el('section','cut-who');R.who.setAttribute('aria-label',C.w('G3'));
    R.liveWho=el('div','cut-live-who');R.liveNone=el('div','cut-lib-note',C.w('D7'));R.liveWho.append(R.liveNone);
    R.who.append(R.liveWho);R.liveStepsH=el('div','cut-live-h hidden',root.CutLive.w('D9'));
    R.liveSteps=el('div','cut-live-steps');R.liveSteps.setAttribute('role','list');R.liveSteps.setAttribute('aria-label',root.CutLive.w('D_ariaSteps'));R.liveStepsNone=el('div','cut-lib-note',root.CutLive.w('D9none'));R.liveSteps.append(R.liveStepsNone);
    R.liveEyesH=el('div','cut-live-h',root.CutLive.w('D8'));R.liveEyesWho=el('span','cut-live-eyes-who');R.liveEyesH.append(R.liveEyesWho);R.liveEyes=el('div','cut-live-eyes');R.liveEyes.dataset.motionMask='1';R.liveEyesNone=el('div','cut-lib-note',root.CutLive.w('D8none'));R.liveEyes.append(R.liveEyesNone);
    const body=el('div','cut-live-body');body.append(R.who,R.liveEyesH,R.liveEyes,R.liveStepsH,R.liveSteps);R.livePane.append(hd,body);   // 标题条不跟着滚，滚的只是下面这块
    S.lv.rows=new Map();S.lv.stepsDone=0;}
  function resetPane(){if(!R.livePane)return;for(const r of (S.lv.rows||new Map()).values())r.row.remove();S.lv.rows=new Map();S.lv.stepsDone=0;for(const n of [...R.liveSteps.querySelectorAll('.cut-live-step')])n.remove();R.liveNone.classList.remove('hidden');R.liveStepsNone.classList.remove('hidden');R.liveStepsH.classList.add('hidden');showWho(false);}
  // 软件已有的那句状态：项目页对话里那行用的同一个函数（CreatorChat.seatLine），拿不到就不说
  function statusLine(seat){const row=(seatRows()||[]).find(s=>s&&s.seat===seat);if(!row)return '';const C=root.CreatorChat;try{const s=row.code==='working'&&row.doing&&C?.plainDoing?C.plainDoing(row.doing,1600):
      C?.seatLine?C.seatLine(row):String(row.doing||row.line||'');return root.CutLive?root.CutLive.publicLine(s):s;}catch{return '';}}
  const setText=(n,t)=>{if(n.textContent!==t)n.textContent=t;};
  function W0(id){return root.CutLive?root.CutLive.w(id):'';}
  // 谁在剪那一条一直占同样的高度（页面不跳）：有成员那一行时是各位的卡，一行都没有时写「现在没有成员在剪这一集」
  function showWho(on){if(!R.who||R.who.classList.contains('on')===on)return;R.who.classList.toggle('on',on);}
  function showProgress(name,detail,positions){
    const d=el('dialog','cut-progress-detail'),x=btn('cut-dialog-btn',W0('D8close'));
    d.setAttribute('aria-label',name);x.onclick=()=>d.close();
    d.append(el('b','',name),el('p','',detail));
    for(const t of positions)d.append(timeLink(t));
    d.append(x);d.addEventListener('close',()=>d.remove());
    d.addEventListener('click',ev=>{if(ev.target.classList.contains('cut-locate'))d.close();});
    S.host.append(d);d.showModal();x.focus();
  }
  function lastShown(seat){let t=0;for(const e of S.lv.shown)if(e.seat===seat)t=Math.max(t,e.shownAt||0);return t;}
  function drawLivePane(){if(R.liveBtn&&root.CutLive){const n=R.liveBtn.querySelector('.cut-live-btn-name');if(n&&!n.textContent){n.textContent=W0('D1');R.liveBtn.title=W0('D2');R.liveBtn.setAttribute('aria-label',W0('D2'));}}
    if(!R.livePane||!root.CutLive)return;const C=root.CutLive,L=S.lv,now=Date.now()/1000;
    timelineMedia(S.doc);
    // 行：第一次出现的成员加在最后，之后位置不变；收工的留到解锁
    const want=L.cut.map(c=>({seat:c.seat,title:c.title,job:c.job}));
    for(const e of L.shown)if(!want.some(c=>c.seat===e.seat)&&(feeds(e)||L.hold&&L.jobs?.get(e.seat)===e.job))
      want.push({seat:e.seat,title:titleOf(e.seat,e.title),job:e.job});
    const seats=seatRows();
    const preparing=isPreparing();
    for(const s of seats||[]){
      if(!s?.seat||s.seat==='owner'||s.job==null||want.some(c=>c.seat===s.seat))continue;
      if(preparing&&(s.seat==='viola'||C.latest(L.ev,s.seat,s.job))||
         C.sameJob(S.act.seats[s.seat],s)&&S.act.seats[s.seat].kind==='export')
        want.push({seat:s.seat,title:titleOf(s.seat,s.title),job:s.job});
    }
    for(const c of want){
      const old=L.rows.get(c.seat);
      if(old&&(old.closing||String(old.job)!==String(c.job))){old.row.remove();L.rows.delete(c.seat);}
      if(L.cut.some(x=>x.seat===c.seat)||C.sameJob(seats?.find(s=>s.seat===c.seat),c))L.gone?.delete(c.seat);
    }
    for(const c of want)if(!L.rows.has(c.seat)&&!(L.gone&&L.gone.get(c.seat)>=lastShown(c.seat))){const row=el('div','cut-live-row');row.setAttribute('role','group');row.setAttribute('aria-label',root.CutLive.w('D_ariaRow',{称呼:c.title}));row.style.setProperty('--c',colorOf(c.seat));const top=el('div','cut-live-top');const name=el('b','cut-live-name'),ago=el('span','cut-live-ago');
      const sb=btn('cut-live-stop',root.CutLive.w('D5a'),root.CutLive.w('D5atip',{称呼:c.title}));sb.onclick=()=>stopSeats([c.seat],sb);top.append(el('i','cut-live-dot'),name,ago,sb);
      const what=el('div','cut-live-what');const kind=el('i','cut-live-kind'),doing=btn('cut-live-doing',''),why=el('span','cut-live-why');
      const locate=btn('cut-locate hidden','');what.append(kind,doing,why,locate);const bar=el('i','cut-live-bar');row.append(top,what,bar);R.liveWho.append(row);if(L.rows.size&&S.visible&&root.CutStage&&!root.CutStage.reduced()&&row.animate)row.animate([{opacity:0,transform:'translateY(-6px)'},{opacity:1,transform:'none'}],{duration:240,easing:'cubic-bezier(.2,.7,.3,1)'});L.rows.set(c.seat,{row,name,ago,kind,doing,why,what,bar,sb,locate,title:c.title,job:c.job,began:now});}
    if(!L.hold&&!L.cut.length&&L.ended==='unknown'){
      L.ended=C.outcome(L.jobs,rememberCutEnds(seats),L.ends)||'unknown';
      // 回执晚到时只更正仍在显示的解锁提示，不重新弹出，也不覆盖用户后来的操作。
      if(L.ended!=='unknown'&&R.lock?.classList.contains('done')&&S.lastToast===W0('unknown'))showUnlockResult(L.ended);
    }
    const end=L.ended&&!L.hold?C.w(L.ended):'';
    setText(R.liveNone,end||C.w(seats==null?'loadingMembers':'D7'));
    R.liveNone.classList.toggle('hidden',L.rows.size>0);if(R.liveBtn)R.liveBtn.querySelector('.cut-dot').classList.toggle('hidden',!L.cut.length);showWho(L.rows.size>0);drawChatHint();
    for(const [seat,r] of L.rows){const cutting=L.cut.some(c=>c.seat===seat);const st=L.stage;const done=!cutting&&!C.sameJob(seats?.find(s=>s?.seat===seat),r)&&!(st&&(st.q?.get(seat)?.length||st.running?.has(seat)));
      if(done){if(!r.goneAt)r.goneAt=now;r.row.classList.remove('aiming');r.row.classList.add('stale');const result=C.outcome(new Map([[seat,r.job]]),seats,L.ends);
        setText(r.ago,C.w(result==='unknown'?'D5d':result));setText(r.doing,'');r.doing.disabled=true;r.locate.classList.add('hidden');setText(r.why,'');if(r.kindKey!==''){r.kindKey='';r.kind.innerHTML='';}r.bar.classList.remove('on');r.sb.classList.add('gone');
        if(now-r.goneAt>4&&!r.closing){r.closing=true;(L.gone||(L.gone=new Map())).set(seat,now);const fin=()=>{if(L.rows.get(seat)!==r)return;r.row.remove();L.rows.delete(seat);R.liveNone.classList.toggle('hidden',L.rows.size>0);showWho(L.rows.size>0);};
          if(root.CutStage&&!root.CutStage.reduced()&&r.row.animate)r.row.animate([{opacity:1},{opacity:0}],{duration:240,easing:'cubic-bezier(.4,0,.2,1)',fill:'forwards'}).finished.then(fin,fin);else fin();}
        continue;}
      r.goneAt=0;r.doing.disabled=false;
      const last=C.latest(L.shown,seat,r.job);
      const act=S.act.seats[seat];
      const current=C.sameJob(act,r)?act:null;
      const direct=C.latest(L.ev,seat,r.job);
      let e=last;
      if(!e&&direct)e=direct;
      if(current&&current.kind!=='cut'&&(!e||current.t>e.t||current.kind==='export'&&current.t===e.t))
        e={...current,act:true,phase:'done',ats:current.at};
      const elapsed=Math.max(0,now-(e?.shownAt||e?.t||r.began));
      const stopping=L.stopping.has(seat),exporting=e?.kind==='export';
      const progress=exporting?C.percent(e.progress):null;
      const fresh=!!e&&(elapsed<QUIET_S||exporting);
      r.row.classList.toggle('stale',!fresh&&!stopping);
      r.row.classList.toggle('aiming',fresh&&!stopping&&e.phase==='aim');
      setText(r.name,r.title);setText(r.ago,stopping?C.w('D5e'):C.ago(elapsed));
      const k=fresh?kindOf(e):'other';if(r.kindKey!==k){r.kindKey=k;r.kind.innerHTML=KIND_ICON[k]||'';r.kind.title=C.w('D5g_'+k);}
      r.bar.style.transform='scaleX('+(progress==null?0:progress/100).toFixed(3)+')';r.bar.classList.toggle('on',progress!=null);
      const line=e?C.publicLine(C.stepText(e)):'';
      const info=statusLine(seat),reason=C.publicLine(e?.why);
      const reported=!!line&&['say','note'].includes(e?.kind||e?.op);
      let doing=fresh||reported?line:'';
      if(exporting)doing=e.progress===1?C.w('exportReady')||line:
        progress==null?C.w('exportBusy'):C.w('D5f',{在做的事:line||C.w('D5g_export'),百分比:progress});
      doing=doing||info||line||C.w('D5c');
      const step=L.ev.findLast(x=>x.stepLabel&&x.seat===seat&&C.sameJob(x,r));
      if(step&&!exporting)doing=step.stepLabel+' · '+doing;
      const why=elapsed>=60&&progress==null&&e?.progress!==1?C.w('longWait'):fresh?reason:'';
      setText(r.doing,doing);setText(r.why,why);
      r.what.title=[doing,why].filter(Boolean).join('\n');
      const detail=[doing,why,reason,info,line].filter((v,i,a)=>v&&a.indexOf(v)===i).join('\n');
      const times=e?.kind==='look'?(isFilm(e.target)?(e.ats||[]).filter(t=>Number.isFinite(t)&&t>=0&&t<M.duration(S.doc)):[]):
        e?.hasTime&&S.doc&&e.at<M.duration(S.doc)?[e.at]:C.moments(doing+' '+reason,S.doc?M.duration(S.doc):0);
      r.doing.title=detail;r.doing.onclick=()=>showProgress(r.title,detail,times);
      r.locate.classList.toggle('hidden',!times.length);
      if(times.length){setText(r.locate,C.w('viewTime')+' '+M.timecode(times[0],S.doc.canvas.fps));r.locate.onclick=()=>jumpTo({at:times[0]});}
      r.sb.classList.toggle('gone',!cutting||stopping||L.cut.length===1);}
    if(R.liveTag){const tag=L.cut.length||L.hold?'':end;setText(R.liveTag,tag);R.liveTag.classList.toggle('hidden',!tag);}
    drawPreview();
    // 演过的几步：新的一条加在最上面，下面的平稳往下让（150 毫秒），最多留 40 条
    const list=L.shown.filter(e=>e.phase!=='aim');const fps=S.doc?S.doc.canvas.fps:30;
    for(let i=L.stepsDone;i<list.length;i++){const e=list[i];const b=btn('cut-live-step'+(e.phase==='fail'?' fail':'')+(e.op==='note'?' note':''),'');b.setAttribute('role','listitem');b.style.setProperty('--c',colorOf(e.seat));
      const line=el('div','cut-live-sline');const sk=el('i','cut-live-kind');sk.innerHTML=KIND_ICON[kindOf(e)]||'';line.append(el('i','cut-live-dot'),el('span','cut-live-sname',titleOf(e.seat,e.title)),sk,el('span','cut-live-swhat',C.stepText(e)),el('span','cut-live-tc'+(!e.track&&!e.hasTime&&!(e.at>0)?' gone':''),M.timecode(e.at,fps).slice(3,8)));b.append(line);
      if(e.why)b.append(el('div','cut-live-why',e.why));
      if((!e.act||isFilm(e.target))&&(e.track||e.at>0||e.playRate||e.hasTime||e.ats?.length)){b.title=C.w('D9tip',{几分几秒:M.timecode(e.at,fps).slice(3,8)});b.onclick=()=>jumpTo(e);}else{b.disabled=true;b.classList.add('nopos');}R.liveSteps.prepend(b);
      if(S.visible&&S.side==='live'&&!(root.CutStage&&root.CutStage.reduced&&root.CutStage.reduced())&&b.animate){const h=b.getBoundingClientRect().height;if(h)b.animate([{height:'0px',opacity:0},{height:h+'px',opacity:1}],{duration:150,easing:'ease-out'});}}
    L.stepsDone=list.length;const items=R.liveSteps.querySelectorAll('.cut-live-step');for(let i=40;i<items.length;i++)items[i].remove();
    R.liveStepsNone.classList.toggle('hidden',list.length>0);R.liveStepsH.classList.toggle('hidden',!list.length);}
  // 点一步：播放器跳到那一秒；用户自己放大过时轨道滚到那里
  function jumpTo(e){if(!S.tracks||!S.player)return;if(e.playRate)return memberReview(e);S.tracks.reveal(e.at,e.track);S.player.pause();S.player.seek(snapFrame(e.at));}
  // 锁着时想改：在时间线上方说一句为什么（不闪那一条）
  let nudgeAt=0;function nudge(){if(!root.CutLive)return;const W=S.lv.cut.length&&root.CutLive.lockWords(S.lv.cut);if(Date.now()-nudgeAt>1200){nudgeAt=Date.now();ltoast(W?(waitWords('B1wait')||W.nudge):root.CutLive.w('B2'));}}
  // 时间线上方的小提示（只在用户自己动手时说）
  let ltoastTimer=0;function ltoast(text){S.lastToast=text;if(!R.ltoast)return;R.ltoast.textContent=text;R.ltoast.classList.add('on');clearTimeout(ltoastTimer);ltoastTimer=setTimeout(()=>R.ltoast.classList.remove('on'),2500);}
  // 下面这几个定时器只在剪辑页开着时转（pulse）：页面没开时每次都是进门就走，白白每秒叫醒渲染进程十几次
  // 几个定时活合成一个定时器，按谁先到点叫醒：原来五个 setInterval 各走各的，空闲时每秒叫醒渲染进程十五六次。
  // 没人在剪（没锁、成员手上没活）时按 idle 毫秒走（一秒一次，几样一起做）；when 不成立的那一样不排。锁上时 pulseKick 马上按快的重排
  const pulses=[];let pulseId=0;function every(ms,fn,idle,when){pulses.push({ms,fn,idle:idle||ms,when,at:0});}
  function pulseNext(run){clearTimeout(pulseId);pulseId=0;if(!S.visible)return;const busy=membersBusy(),now=Date.now();let next=Infinity;
    for(const p of pulses){if(p.when&&!p.when())continue;const ms=busy?p.ms:p.idle;if(run&&now-p.at>=ms-10){p.at=now;try{p.fn();}catch(e){console.error(e);}}next=Math.min(next,p.at+ms);}
    if(next<Infinity)pulseId=setTimeout(()=>pulseNext(true),Math.max(10,next-Date.now()));}
  // 进页面：各样都从现在起算，第一次在一个间隔以后（和原来 setInterval 一样）
  function pulse(on){clearTimeout(pulseId);pulseId=0;if(!on)return;const now=Date.now();for(const p of pulses)p.at=now;pulseNext(false);}
  function pulseKick(){if(S.visible)pulseNext(false);}
  function previewPriority(playing){
    if(S.folder&&S.api)S.api.cut('preview-playing',{folder:S.folder,playing}).catch(()=>{});
  }
  every(2000,()=>previewPriority(true),2000,()=>!!S.player?.playing);
  every(300,()=>{liveTick();},1000);
  every(root.CutPreview?root.CutPreview.TICK_MS:500,()=>{previewTick();},root.CutPreview?root.CutPreview.TICK_MS:500);
  // 锁着时磁盘上的每一版都要读到（台按版本号算每一步改了什么），读得勤一点；没变时只看大小和修改时间
  every(120,()=>{if(S.visible&&S.lv.hold)peek();},120,()=>S.lv.hold);
  every(5000,()=>{if(S.visible)drawLivePane();});
  every(3000,()=>{if(S.visible&&S.mediaItems)refreshMedia(true);if(S.visible&&S.player?.luts)root.CutGrade?.refreshLuts(S.player);});
  // ---- 把成员做的事画出来：找素材、看画面、听、量……（数据是主进程的 activity，activity.cjs 合成的「谁在干什么」）----
  // 每 1.5 秒问一次；新的一件事排进那位成员的动作队里演（光标去素材栏那个素材上停一下），右栏那一行换字，素材格子上一圈它的颜色和一句短话，
  // 素材格子底下一条从头到尾的素材条（用进时间线的段、成员在看在量的那几秒），右栏「正在看」一排它抽出来的图，看成片某几秒时刻度尺上那几秒有它的颜色。
  const WATCH=new Set(['find','look','listen','measure','read']);
  const ki=p=>svg(p);
  const KIND_ICON={
    find:ki('<circle cx="9" cy="9" r="4.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M12.4 12.4 16 16" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    look:ki('<path d="M2.5 10s2.7-5 7.5-5 7.5 5 7.5 5-2.7 5-7.5 5-7.5-5-7.5-5z" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="10" cy="10" r="2.2" fill="currentColor"/>'),
    listen:ki('<path d="M4 12v-1.5a6 6 0 0 1 12 0V12" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="3" y="11.5" width="3.2" height="5" rx="1.2" fill="currentColor"/><rect x="13.8" y="11.5" width="3.2" height="5" rx="1.2" fill="currentColor"/>'),
    measure:ki('<rect x="2.5" y="7" width="15" height="6" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M6 7v2.6M9 7v3.4M12 7v2.6M15 7v3.4" stroke="currentColor" stroke-width="1.3"/>'),
    read:ki('<path d="M5 3.5h7l3 3v10H5z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M7.5 9.5h5M7.5 12.5h5" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>'),
    cut:ki('<circle cx="6" cy="14" r="2.3" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="14" cy="14" r="2.3" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M7.6 12.3 14.5 3.5M12.4 12.3 5.5 3.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    note:ki('<path d="M5.5 17V3.5M5.5 4h9l-2 3.25 2 3.25h-9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>'),
    note_old:ki('<path d="M4.5 4h11A1.5 1.5 0 0 1 17 5.5v6a1.5 1.5 0 0 1-1.5 1.5H10l-3.5 3v-3h-2A1.5 1.5 0 0 1 3 11.5v-6A1.5 1.5 0 0 1 4.5 4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    export:ki('<path d="M10 3v9M6.5 6.5 10 3l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 11v4.5A1.5 1.5 0 0 0 5.5 17h9a1.5 1.5 0 0 0 1.5-1.5V11" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    ask:ki('<circle cx="7" cy="7.5" r="2.5" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="13.5" cy="8.5" r="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M2.5 16c.6-2.6 2.3-4 4.5-4s3.9 1.4 4.5 4M11.5 15c.4-1.8 1.4-2.8 2.9-2.8 1.5 0 2.6 1 3.1 2.8" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    say:ki('<path d="M4.5 4h11A1.5 1.5 0 0 1 17 5.5v6a1.5 1.5 0 0 1-1.5 1.5H10l-3.5 3v-3h-2A1.5 1.5 0 0 1 3 11.5v-6A1.5 1.5 0 0 1 4.5 4z" fill="currentColor" opacity=".85"/>'),
    other:ki('<circle cx="5" cy="10" r="1.5" fill="currentColor"/><circle cx="10" cy="10" r="1.5" fill="currentColor"/><circle cx="15" cy="10" r="1.5" fill="currentColor"/>')};
  const kindOf=e=>e.kind||(e.op==='note'?'note':e.op==='export'?'export':'cut');
  const stemOf=file=>String(file||'').split('/').pop().replace(/\.json$/i,'');
  // 这个文件是不是这一集导出的成片：不是时间线里用的素材，是视频，名字里带这一集，或者在 导出/、成片/ 下面
  function isFilm(rel){if(!rel||!S.doc||S.doc.media&&S.doc.media[rel])return false;return /\.(mp4|mov|mkv|webm|m4v)$/i.test(rel)&&(rel.includes(stemOf(S.file))||/^(导出|成片)\//.test(rel));}
  // 页面停在「还没开始剪」的空白一集、用户也没动过时：成员刚建出一集，马上换到那一集（建集前成员常要先听、看、量好几分钟）
  let epCheckAt=0;async function newEpisode(){if(!S.visible||!S.folder||S.file||!S.ep||S.ep.kind!=='new'||S.ep.id||S.ep.write||S.hist.past.length||Date.now()-epCheckAt<2000)return;epCheckAt=Date.now();
    const folder=S.folder;let r;try{r=await S.api.cut('episodes',{folder});}catch{return;}if(folder!==S.folder||S.file||S.ep?.id||S.ep?.write||S.hist.past.length)return;const ep=(r.items||[]).find(x=>x.kind==='file'&&!x.backup);if(ep){S.eps=episodes(r.items);drawEpMenu();await load(ep.id);}}
  async function actTick(){const A=S.act;newEpisode();if(!S.visible||!S.folder||A.busy)return;const rows=seatRows();if(!rows)return;
    const jobs=rows.filter(s=>s&&s.seat&&s.job!=null&&s.seat!=='owner').map(s=>({seat:s.seat,job:s.job}));if(!jobs.length){A.seats={};drawLivePane();return;}
    const folder=S.folder,file=S.file;A.busy=true;let r;try{r=await S.api.cut('activity',{folder,episode:stemOf(file),jobs,limit:120});}catch{return;}finally{A.busy=false;}
    if(folder!==S.folder||file!==S.file||!r)return;const L=S.lv,st=S.file&&L.hold&&L.stage;
    const active=seatRows();
    if(!active)return;
    const valid=it=>root.CutLive.sameJob(active.find(s=>s?.seat===it.seat),it);
    for(const it of r.items||[]){
      if(!valid(it))continue;
      const key=it.t+'|'+it.seat+'|'+it.job+'|'+it.kind+'|'+it.what;
      if(A.keys.has(key)){
        if(it.kind==='export'||it.kind==='look'){
          const match=e=>e.seat===it.seat&&e.kind===it.kind&&e.t===it.t&&root.CutLive.sameJob(e,it);
          for(const x of [A.items.findLast(match),L.shown.findLast(match)])if(x){
            x.progress=it.progress??null;
            if(it.images?.length)x.images=it.images.slice(0,6);
          }
        }
        continue;
      }
      A.keys.add(key);
      if(it.kind==='cut')continue;   // 改时间线的那几步现场记录里已经有了，由它演
      const e={t:it.t,seat:it.seat,title:titleOf(it.seat,it.title),job:it.job,phase:'done',op:it.kind==='note'?'note':'act',act:true,kind:it.kind,what:root.CutLive.publicLine(it.what)||root.CutLive.w('D5g_'+it.kind)||'',why:root.CutLive.publicLine(it.why),
        target:it.target||null,at:Array.isArray(it.at)&&it.at.length?it.at[0]:null,ats:Array.isArray(it.at)?it.at.slice(0,24):[],images:Array.isArray(it.images)?it.images.slice(0,6):[],progress:typeof it.progress==='number'?it.progress:null,track:null,rev:null};
      A.items.push(e);if(A.items.length>300)A.items.splice(0,A.items.length-300);
      if(A.first)continue;   // 打开时已经在的那些只记下，不演
      // 只跟随当前集的明确看片时间。已经拖动、播放或切走的用户自己决定落点。
      if(e.kind==='look'&&e.ats.length&&S.follow&&L.hold&&!S.player.playing&&S.tracks.whole&&isFilm(e.target)
        &&stemOf(S.file)&&e.target.includes(stemOf(S.file))&&Date.now()/1000-e.t<20&&e.at>=0&&e.at<M.duration(S.doc)){
        jumpTo(e);
      }
      const stg=st||stage();if(stg){stg.push(e);if(!L.hold&&!L.autoed&&R.side){L.autoed=true;if(S.side==='props'&&!S.sel.length&&!S.trans&&!sideBusy())setSide('chat');}}else{e.shownAt=Date.now()/1000;L.shown.push(e);}}
    A.first=false;if(A.keys.size>3000)A.keys=new Set([...A.keys].slice(-1500));A.seats=r.seats||{};drawWatch();drawLivePane();}
  // 素材格子：谁在看它（一圈颜色、一句短话），底下的素材条（用进时间线的段、成员在看在量的那几秒）
  function drawWatch(){if(!R.libBody)return;const A=S.act,now=Date.now()/1000;const cards=R.libBody.querySelectorAll('.cut-card[data-rel]');if(!cards.length)return;
    const on=new Map();for(const [seat,it] of Object.entries(A.seats||{})){if(!it||!it.target||!WATCH.has(it.kind)||now-it.t>20)continue;if(!on.has(it.target))on.set(it.target,{seat,kind:it.kind});}
    for(const card of cards){const rel=card.dataset.rel;const w=on.get(rel);const key=w?w.seat+w.kind:'';
      if(card.dataset.watch!==key){card.dataset.watch=key;card.classList.toggle('watched',!!w);let tag=card.querySelector('.cut-watch');
        if(w){card.style.setProperty('--ring',colorOf(w.seat));
          if(tag)tag.remove();}
        else if(tag)tag.remove();}
      const strip=card.querySelector('.cut-mstrip');if(strip)drawStrip(strip,rel,now);}}
  function drawStrip(strip,rel,now){const dur=mediaDuration(rel);if(!(dur>0))return;const used=[];
    for(const t of (S.doc&&S.doc.tracks)||[])for(const c of t.clips)if(c.media===rel){const a=Math.max(0,c.in||0),b=Math.min(dur,a+c.duration*(c.speed||1));if(b>a)used.push([a/dur,b/dur]);}
    const looks=[];for(const e of S.act.items)if(e.target===rel&&now-e.t<90&&e.ats.length)for(const s of e.ats)if(s>=0&&s<=dur)looks.push([s/dur,e.seat,e.t]);
    const key=used.map(u=>u[0].toFixed(3)+'-'+u[1].toFixed(3)).join(',')+'|'+looks.map(l=>l[0].toFixed(3)+l[1]).join(',');if(strip.dataset.key===key)return;strip.dataset.key=key;
    const f=document.createDocumentFragment();for(const [a,b] of used){const u=el('i','cut-mused');u.style.left=(a*100).toFixed(2)+'%';u.style.width=Math.max(0.6,(b-a)*100).toFixed(2)+'%';f.append(u);}
    for(const [p,seat] of looks){const k=el('i','cut-mlook');k.style.left=(p*100).toFixed(2)+'%';k.style.setProperty('--c',colorOf(seat));f.append(k);}
    strip.replaceChildren(f);strip.title=used.length?root.CutLive.w('E2tipUsed',{段数:used.length}):root.CutLive.w('E2tipNone');}
  // 右栏「正在看」：最近一次看画面抽出来的图，一排小图，点了看大图
  const imgCache=new Map();
  // 页面的内容安全策略不让 <img> 用 data: 地址（不然那一格是裂图），换成 blob: 地址
  function blobUrl(u){if(!u||!/^data:/.test(u))return '';try{const i=u.indexOf(',');const type=u.slice(5,u.indexOf(';'));const bin=atob(u.slice(i+1));const a=new Uint8Array(bin.length);for(let k=0;k<bin.length;k++)a[k]=bin.charCodeAt(k);return URL.createObjectURL(new Blob([a],{type}));}catch{return '';}}
  // 成员看过的画面：记最近 IMG_MAX 张（按项目和路径分开记），挤出去的那张把它占的 blob 放掉（原来记 120 张、挤出去也不放，blob 一直留在内存里）
  const IMG_MAX=30;async function imageUrl(rel){const key=S.folder+'|'+rel;if(imgCache.has(key))return imgCache.get(key);const p=S.api.cut('image',{folder:S.folder,rel}).then(r=>blobUrl(r&&r.url),()=>'');imgCache.set(key,p);if(imgCache.size>IMG_MAX){const k=imgCache.keys().next().value,old=imgCache.get(k);imgCache.delete(k);old.then(u=>{if(u)URL.revokeObjectURL(u);});}return p;}
  function drawEyes(){if(!R.liveEyes)return;const now=Date.now()/1000;const e=[...S.act.items].reverse().find(x=>x.images&&x.images.length&&now-x.t<180);const key=e?e.t+e.seat:'';if(R.liveEyes.dataset.key===key)return;R.liveEyes.dataset.key=key;
    if(!e){for(const n of [...R.liveEyes.querySelectorAll('.cut-eye')])n.remove();R.liveEyesWho.textContent='';R.liveEyesNone.classList.remove('hidden');return;}
    let first=true;const swap=()=>{if(!first)return;first=false;for(const n of [...R.liveEyes.querySelectorAll('.cut-eye')])n.remove();R.liveEyes.style.setProperty('--c',colorOf(e.seat));R.liveEyesWho.textContent=root.CutLive.w('D8who',{称呼:titleOf(e.seat,e.title),素材名:e.target?String(e.target).split('/').pop():''});R.liveEyesNone.classList.add('hidden');};
    for(const rel of e.images)imageUrl(rel).then(u=>{if(!u||R.liveEyes.dataset.key!==key)return;const im=new Image();im.alt='';im.onload=()=>{if(R.liveEyes.dataset.key!==key)return;const b=btn('cut-eye','',root.CutLive.w('D8tip',{称呼:titleOf(e.seat,e.title)}));b.append(im);b.onclick=()=>bigImage(rel,e);swap();R.liveEyes.append(b);
      if(root.CutStage&&!root.CutStage.reduced()&&b.animate)b.animate([{opacity:0},{opacity:1}],{duration:150});};im.src=u;});}
  function bigImage(rel,e){const d=el('dialog','cut-dialog cut-bigeye');d.setAttribute('aria-label',root.CutLive.w('D8aria',{称呼:titleOf(e.seat,e.title)}));d.append(el('h2','',root.CutLive.w('D8dlg',{称呼:titleOf(e.seat,e.title),在做的事:e.what||''})));const im=el('img');im.alt='';d.append(im);imageUrl(rel).then(u=>{if(u)im.src=u;});
    const x=btn('cut-dialog-btn',root.CutLive.w('D8close'));x.onclick=()=>d.close();d.append(x);d.addEventListener('close',()=>d.remove());d.addEventListener('keydown',ev=>ev.stopPropagation());S.host.append(d);d.showModal();}
  // 看成片某几秒：刻度尺上那几秒有它颜色的小标记，过 12 秒淡掉
  function drawFilmMarks(){if(!R.marks||!S.tracks||!S.tracks.pointAt)return;const now=Date.now()/1000;const want=[];
    for(const e of S.act.items)if(e.kind==='look'&&isFilm(e.target)&&now-e.t<12)for(const s of e.ats)want.push({key:e.t+e.seat+s,seat:e.seat,at:s});
    const keep=new Set(want.map(w=>w.key));for(const n of [...R.marks.children])if(!keep.has(n.dataset.key)){if(root.CutStage&&!root.CutStage.reduced()&&n.animate)n.animate([{opacity:1},{opacity:0}],{duration:200}).finished.then(()=>n.remove(),()=>n.remove());else n.remove();}
    if(!want.length)return;
    const box=R.marks.getBoundingClientRect();for(const w of want){let n=[...R.marks.children].find(x=>x.dataset.key===w.key);
      if(!n){n=el('i','cut-fmark');n.dataset.key=w.key;n.style.setProperty('--c',colorOf(w.seat));n.title=root.CutLive.w('F2',{称呼:titleOf(w.seat)});R.marks.append(n);if(root.CutStage&&!root.CutStage.reduced()&&n.animate)n.animate([{opacity:0},{opacity:1}],{duration:150});}
      const p=S.tracks.pointAt(null,w.at);if(p)n.style.transform='translateX('+(p.x-box.left).toFixed(1)+'px)';}}
  if(root.CreatorBeat)root.CreatorBeat.every(1500,()=>{actTick();});else setInterval(()=>{actTick();},1500);   // 走同一个心跳（beat.js），按 2 秒一次
  every(500,()=>{if(!S.visible)return;drawFilmMarks();if(S.side==='live')drawEyes();},1000);
  // 别的页面（对话里那行状态、成片卡）调这里：打开某一集；有成员在剪时整条时间线一屏看完，不滚、不跳播放器
  async function watch(id){await open(id);return state();}
  // 页面在后台每秒叫一次（看 AI 改没改、对话有没有新的）
  every(500,()=>{if(!S.visible)return;peek();drawChat();loadPosts();tellOlder();},1000);
  function leave(next){
    if(!S.visible)return;
    const visit=S.visit,request=S.leaving={};
    if(blockedLeave()){
      prepareQuit(false).then(ok=>{
        if(ok&&S.visible&&S.visit===visit&&S.leaving===request)(next||leave)();
      });
      return false;
    }
    if(S.full)setFull(false);keepView();S.viewEp=null;if(soundPart)soundPart.stop();S.host?.querySelector?.('dialog.cut-words[open]')?.close();S.visible=false;S.follow=false;S.lv.stage?.reset?.();S.lv.off=null;if(R.dropTarget)root.Drop.cutTarget(null);pulse(false);if(root.CutExport)root.CutExport.leave(S.folder);root.CutProject?.leave(S.folder);if(S.player){if(S.player.release)S.player.release();else S.player.pause();}}
  // 换了项目：清掉上一个项目的一切。复制下的片段也清掉：素材路径是按项目算的，贴进别的项目会指到那里同名的另一个文件
  function forget(folder){if(S.folder===folder)return;if(blockedLeave())return false;if(root.CutExport)root.CutExport.leave(S.folder);root.CutProject?.leave(S.folder);settle();S.gen++;clearTimeout(S.retry);if(S.player&&S.player.reset)S.player.reset();if(S.tracks&&S.tracks.reset)S.tracks.reset();
    if(R.chatInput){
      const drafts=S.chatDrafts||(S.chatDrafts=new Map());
      if(S.folder&&R.chatInput.value)drafts.set(S.folder,R.chatInput.value);
      R.chatInput.value=drafts.get(folder)||'';drafts.delete(folder);
      R.chatAttachBox.checked=false;R.chatNote.classList.add('hidden');}proxies.clear();asked.clear();alphas.clear();slacks.clear();zeros.clear();S.folder=folder;S.failed=false;S.eps=[];S.ep=null;S.doc=null;S.file=null;S.hash='';S.draft=null;S.hist.clear();S.sel=[];S.clip=[];pendingCut=null;S.conflict=null;S.libPages=null;S.mediaItems=null;S.imageVersions=null;S.mediaDur.clear();S.bad.clear();S.posts=[];S.postKey='';S.postAt=0;S.liveBase=null;S.talkKey='';S.unread=false;S.told={};S.echo=[];S.sending=false;if(R.chatSendState)R.chatSendState();liveReset();if(S.player)S.player.setDoc(M.emptyDoc(''));clearBar();}
  // 验收用：页面里的状态
  function state(){return {visible:S.visible,on:!!S.on,ep:S.ep&&{id:S.ep.id,name:S.ep.name,kind:S.ep.kind},file:S.file,hash:S.hash,eps:S.eps.map(e=>({id:e.id,name:e.name,kind:e.kind,backup:!!e.backup})),
    doc:S.doc,sel:S.sel.slice(),time:S.player?S.player.time:0,playing:!!(S.player&&S.player.playing),conflict:!!S.conflict,bar:R.bar&&!R.bar.classList.contains('hidden')?R.bar.textContent:'',saved:R.saved?R.saved.textContent:'',
    preview:previewState(),undo:S.hist.past.length,side:S.side,toast:S.lastToast||'',posts:S.posts.map(p=>({id:p.id,usable:!!p.usable,kind:p.kind,state:p.state,media:p.media,from:p.from,duration:p.duration,why:p.why||''})),trans:S.trans,saving:saving(),missing:S.player?[...S.player.missing]:[],settled:!!(S.player&&S.player.settled()),
    live:{locked:ro(),hold:!!S.lv.hold,whole:!!(S.tracks&&S.tracks.whole),cutting:S.lv.cut.map(c=>({seat:c.seat,title:c.title,job:c.job})),lock:R.lock&&!R.lock.classList.contains('off')&&!R.lock.classList.contains('hidden')?R.lock.textContent:'',
      queued:S.lv.stage&&S.lv.stage.queued?S.lv.stage.queued():0,lag:S.lv.stage&&S.lv.stage.lagS?S.lv.stage.lagS():0,shown:S.lv.shown.length,cursors:S.lv.stage&&S.lv.stage.cur.m?[...S.lv.stage.cur.m.values()].map(c=>({seat:c.seat,x:c.x,y:c.y,label:c.plate.textContent})):[]}};}
  // 入口那边接上核心状态：seats() 回 seatStates（每行 seat、code、job），name(seat) 回用户看到的称呼，stop(seat, 称呼) 让它停下。不接时读项目页的那份
  function connect(x){for(const k of ['seats','name','stop'])if(x&&typeof x[k]==='function')o[k]=x[k];if(x&&x.talk&&typeof x.talk.send==='function')o.talk=x.talk;S.lv.colorKey='';}   // talk：自查截图用的假对话，不发给真的成员
  root.CutPage={_inner:()=>({S,R,buildChat}),attach,open,watch,connect,leave,forget,flush,prepareQuit,state,pause:()=>{if(S.player)S.player.pause();},
    // 验收和截图用的几个动作（和按钮、快捷键走的是同一个函数）
    act:{changeCanvas,toggleLive,takeDraft,importSrt,showEmpty,filmOnly,tellViola,filmToTimeline,libTab:k=>{const b=R.lib&&R.lib.querySelector('.cut-lib-tab[data-k="'+k+'"]');if(b)b.click();else{S.libTab=k;drawLib();}},flag:on=>S.apply&&S.apply(on),reverse,groupSel,ungroupSel,freeze,split,trim,del,undo,redo,copy,paste,selectAll,detach,addMarker,addText,addMedia,load,setSide,save,flush,peek:()=>{S.lastPeek=0;return peek();},resolve,liveTick,jumpTo,perform,picked,stageIdle,actTick,stage:()=>S.lv.stage,
      select:ids=>{S.sel=ids;S.tracks.select(ids);drawSide();drawTools();},seek:t=>S.player.seek(t),play:()=>S.player.play(),pause:()=>S.player.pause(),commit,
      frame:(t,w,h)=>{const c=document.createElement('canvas');c.width=w;c.height=h;S.player.draw(t,c.getContext('2d'),{w,h});return c;}}};
})(window);
