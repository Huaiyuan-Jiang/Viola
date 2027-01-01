const {contextBridge,ipcRenderer,webUtils,webFrame}=require('electron');
// 主进程抛出来的错，Electron 会在前面加「Error invoking remote method '频道名': Error: 」。页面上不能露出这串程序原文，
// 所以所有请求都经 inv：出错时只留后面那句人话，再交给页面。
const clean=m=>String(m==null?'':m).replace(/^Error invoking remote method '[^']*': /,'').replace(/^(\w*Error: )+/,'');
const inv=(...a)=>ipcRenderer.invoke(...a).catch(e=>{const x=Error(clean(e&&e.message||e));if(e&&e.name&&e.name!=='Error')x.name=e.name;throw x;});
// 页面现在画出来的是哪个项目（renderer.js 换项目时调 showing）。跟项目有关的请求都经 P 把它带在参数最后，主进程照它交给那个项目（main.cjs 的 onProject），
// 不看主进程那边现在开着哪个：切项目的间隙里在 A 上按的停下、打开文件、看文件，交给 A，不落到 B 上。
let shown=null;const P=(channel,...args)=>inv(channel,...args,shown);
contextBridge.exposeInMainWorld('creator',{
  showing:folder=>{const f=typeof folder==='string'?folder:null;if(f===shown)return;shown=f;ipcRenderer.send('creator:showing',f);},
  bootstrap:()=>inv('creator:bootstrap'),
  browser:(op,id)=>inv('browser:op',String(op||''),id,shown),   // 内置浏览器：open 打开窗口、clear 清除所有登录（browser/host.cjs）
  bootRecents:()=>inv('creator:boot-recents'),   // 首页先画：只拿记在本机的最近项目，不等上次的项目开完
  // 软件自带的检查在页面上的叫法 {文件名: 叫法}（main.cjs 的 creator:check-names，来源是 checks_templates 里的 title）：check-ui.js 载入时就要用，所以同步取一次
  studioGuard:(()=>{try{return ipcRenderer.sendSync('creator:studio-guard')===true;}catch(e){return false;}})(),   // studio-guard.js 在不在（同步，页面脚本跑之前就知道）
  checkNames:(()=>{try{const v=ipcRenderer.sendSync('creator:check-names');return v&&typeof v==='object'?v:{};}catch(e){return {};}})(),
  pack:()=>inv('creator:pack'),
  openLink:url=>inv('creator:open-link',String(url==null?'':url).slice(0,4096)),   // 对话里能点的链接：主进程只开 http、https（open-link.cjs），开不了回 {ok:false}
  effects:()=>inv('creator:effects'),
  // 设置页：settings('effects'|'effects-set'|'transcribe-get'|'transcribe-set'|'transcribe-pick'|'transcribe-clear'|'pack'|'pack-pick'|'pack-reset'|'reset'|'restart'|'folder', 值)，见 settings.cjs；zoom(倍数) 整个窗口放大缩小
  settings:(op,value)=>inv('creator:settings',String(op||''),value),
  update:(op,value)=>inv('creator:update',String(op||''),value),   // 热更新（shell/update/ipc.cjs）：status、check、auto、rollback、restart
  // 设置里的开关和档位（prefs.cjs）：pref('timeline') 读、setPref('timeline',true) 改、onPref((key,value)=>…) 收变化，返回的函数调一下就不再收。
  pref:key=>inv('creator:pref','get',String(key||'')),
  prefs:()=>inv('creator:pref','all'),
  setPref:(key,value)=>inv('creator:pref','set',String(key||''),value),
  resetPrefs:()=>inv('creator:pref','reset'),
  // 匿名用量统计（telemetry-ipc.cjs）：telemetry('status') 看开关、界面字和最近一条（编号已隐藏）；telemetry('shown') 说明框画出来了；telemetry('notice','dismiss'|'agree') 说明框里点了哪个按钮（都是开着）；telemetry('choose',true|false) 设置里的开关
  // 手机远控守护进程（remote-ipc.cjs）：remote('status'|'serve-start'|…)
  remote: (op, ...a) => inv('creator:remote:' + String(op || ''), ...a),
  telemetry:(op,value)=>inv('creator:telemetry',String(op||''),value),
  onPref:listener=>{const handler=(_,key,value)=>listener(key,value);ipcRenderer.on('creator:pref-changed',handler);return()=>ipcRenderer.removeListener('creator:pref-changed',handler);},
  putBack:{call:(op,...a)=>inv('creator:putback:'+String(op||''),...a),onChanged:l=>{const h=()=>l();ipcRenderer.on('creator:putback:changed',h);return()=>ipcRenderer.removeListener('creator:putback:changed',h);}},   // 被改回的设置，见 put-back-ipc.cjs
  mcp:{call:(op,...a)=>inv('creator:mcp:'+String(op||''),...a),onForeign:l=>{const h=(_,folder,r)=>l(folder,r);ipcRenderer.on('creator:mcp:foreign',h);return()=>ipcRenderer.removeListener('creator:mcp:foreign',h);}},   // 外部工具（MCP），见 mcp-ipc.cjs
  skills:{call:(op,payload)=>inv('creator:skills:'+String(op||''),payload)},   // 内置技能，见 skills-ipc.cjs
  intoOthers:(op,payload)=>inv('creator:into-others',String(op||''),payload&&typeof payload==='object'?{hosts:payload.hosts,host:payload.host,answer:payload.answer,look:payload.look===true}:{}),   // 把小薇装进别家 AI，见 into-others-ipc.cjs
  // 窗口原生底色跟页面的深浅色（main.cjs 的 creator:window-theme）：下次开窗口、页面还没画出来时也不闪白底
  windowTheme:t=>ipcRenderer.send('creator:window-theme',t==='dark'?'dark':'light'),
  routes:(op,payload)=>{
    if(!['list','presets','validate','save','set-key','clear-key','remove','key-page','probe','try'].includes(op))return Promise.reject(Error('订阅操作有误。'));
    return inv('creator:routes:'+op,payload);
  },
  acp:(op,payload)=>{   // 会说 ACP 的 AI 程序，见 acp-ipc.cjs
    if(!['list','save','remove','confirm','revoke','set-secret','clear-secret','try','homepage'].includes(op))return Promise.reject(Error('接入操作有误。'));
    return inv('creator:acp:'+op,payload);
  },
  // 第一次打开时的引导（onboard-ipc.cjs）：onboard(op,payload) 只放行约定里那几个操作；
  // onOnboard 收后台推来的下载进度、登录好了、网断了又通了，返回的函数调一下就不再收
  onboard:(op,payload)=>{
    if(!['status','mark','look','scan','install','cancel-install','key','home-key','login','open','check','apply','own-key','pick','where','probe','try-free','custom'].includes(op))return Promise.reject(Error('引导操作有误。'));
    return inv('creator:onboard',op,payload);
  },
  onOnboard:listener=>{const handler=(_,e)=>listener(e);ipcRenderer.on('creator:onboard-event',handler);return()=>ipcRenderer.removeListener('creator:onboard-event',handler);},
  // 内置动画（anim-ipc.cjs）：anim('status') 能不能做动画、缺什么要下多大；anim('prepare',{only}) 下载并核对动画工具；anim('cancel-prepare') 停下。
  // onAnim 收下载进度和结果，返回的函数调一下就不再收
  anim:(op,payload)=>{
    if(!['status','prepare','cancel-prepare'].includes(op))return Promise.reject(Error('内置动画操作有误。'));
    return inv('creator:anim',op,payload);
  },
  onAnim:listener=>{const handler=(_,e)=>listener(e);ipcRenderer.on('creator:anim-event',handler);return()=>ipcRenderer.removeListener('creator:anim-event',handler);},
  ui4a:(op,options)=>P('creator:ui4a',op,options),
  onUi4a:fn=>{
    const listener=(_event,value)=>fn(value);
    ipcRenderer.on('creator:ui4a-event',listener);
    return ()=>ipcRenderer.removeListener('creator:ui4a-event',listener);
  },
  zoom:f=>{const n=Number(f);if(n>=0.5&&n<=2)webFrame.setZoomFactor(n);return webFrame.getZoomFactor();},
  // 两套界面（shell/lite/lite-host.cjs）：ui() 现在是哪套、setUi('classic'|'lite') 换、ready() 新界面画好了、fail(原因) 新界面自己坏了（会退回旧界面）、
  // say({text,paths,folder}) 说一句话或拖进文件：没有项目就自己建一个再交给 Viola；answer/to：这句是回答那个项目里等着的哪号问题、谁问的
  lite:{ui:()=>inv('lite:ui'),setUi:(ui,to)=>inv('lite:set-ui',String(ui||''),['home','update'].includes(to)?to:undefined),ready:()=>inv('lite:ready'),fail:why=>inv('lite:fail',String(why||'')),projectId:folder=>inv('lite:project-id',folder),say:o=>inv('lite:say',o&&typeof o==='object'?{projectId:o.projectId,text:o.text,paths:o.paths,folder:o.folder,copy:o.copy,answer:o.answer,to:o.to,preset:o.preset,mode:o.mode}:{}),
    cancelCopy:()=>inv('lite:cancel-copy'),warm:()=>inv('lite:warm'),onCopyProgress:fn=>{const h=(_,p)=>fn(p);ipcRenderer.on('lite:copy-progress',h);return()=>ipcRenderer.removeListener('lite:copy-progress',h);},
    prepareCut:folder=>inv('lite:prepare',{folder}),onCovered:fn=>{ipcRenderer.on('lite:covered',(_,m)=>fn(m&&typeof m==='object'?m:{}));},   // 剪辑页那一页备好（second-page.cjs）；被它盖住、露出来
    openClassic:o=>inv('lite:open-classic',o&&typeof o==='object'?{page:o.page,folder:o.folder}:{}),workKind:folder=>inv('lite:work-kind',{folder}),cover:folder=>inv('lite:cover',{folder}),
    aiUse:folder=>inv('lite:ai-use',{folder}),aiCurrent:folder=>inv('lite:ai-current',{folder}),
    widgets:(op,o)=>inv('lite:widgets',String(op||''),o&&typeof o==='object'?{id:o.id}:{}),   // 首页小组件：list、remove（lite/widgets-host.cjs）
    archive:(op,folder,mode,id)=>inv('lite:archive',String(op||''),{folder:typeof folder==='string'?folder:'',mode:typeof mode==='string'?mode:'',id:typeof id==='string'?id:''})},
  openAiTalk:()=>P('creator:open-ai-talk'),
  list:(rel,offset,limit)=>P('creator:list',rel,offset,limit),
  unwatch:rel=>P('creator:unwatch',rel),
  thumb:(rel,size)=>P('creator:thumb',rel,Number.isInteger(size)?size:undefined),
  find:query=>P('creator:find',query),
  refs:texts=>P('creator:refs',texts),
  live:folder=>inv('creator:live',folder),
  // 把文件拖进对话：拖进来的 File 换成本机路径（Electron 不再给 File.path），交给主进程分项目里外、复制项目外的
  pathsOf:files=>(Array.isArray(files)?files:[]).map(f=>{try{return webUtils.getPathForFile(f);}catch{return '';}}).filter(Boolean),
  dropped:paths=>P('creator:dropped',paths),
  pickMedia:()=>P('creator:pick-media'),   // 「添加视频」：选文件窗口，返回选中的路径（没选是 []），再走 dropped 那一路
  // 贴图：说话框里粘贴的没有文件的图，字节交给主进程存进项目（paste.cjs）
  paste:(folder,bytes)=>inv('creator:paste',folder,bytes),
  bring:()=>P('creator:bring'),
  bringStop:()=>inv('creator:bring-stop'),
  onBringProgress:listener=>{const handler=(_,p)=>listener(p);ipcRenderer.on('creator:bring-progress',handler);return()=>ipcRenderer.removeListener('creator:bring-progress',handler);},
  // 小薇工程文件（open-project.cjs 开头写着每个操作收什么、回什么）。拖进来的 File 在这里换成路径交给主进程，页面只拿到一次性的号
  projectFile:{pick:()=>inv('creator:project-file','pick'),drop:file=>{let p='';try{p=webUtils.getPathForFile(file);}catch{}return inv('creator:project-file','drop',p);},
    inspect:id=>inv('creator:project-file','inspect',String(id||'')),open:id=>inv('creator:project-file','open',String(id||'')),
    stop:(id,o)=>inv('creator:project-file','stop',String(id||''),{again:!!o&&o.again===true}),type:quick=>inv('creator:project-file','type',quick===true),
    onEvent:listener=>{const handler=(_,m)=>listener(m);ipcRenderer.on('creator:project-file-event',handler);return()=>ipcRenderer.removeListener('creator:project-file-event',handler);}},
  // 片源文件夹接进项目（sources-ipc.cjs）：sources('pick'|'plan'|'add'|'stop'|'list'|'remove',{from,name,copy,rel})；add 的复制进度经 onSourcesProgress
  sources:(op,o)=>P('creator:sources',String(op||''),o&&typeof o==='object'?o:{}),
  onSourcesProgress:listener=>{const handler=(_,p)=>listener(p);ipcRenderer.on('creator:sources-progress',handler);return()=>ipcRenderer.removeListener('creator:sources-progress',handler);},
  // 用户偏好文件夹：prefsFolder('where'|'set'|'reset'|'pick'|'open',{folder})
  prefsFolder:(op,o)=>inv('creator:prefs-folder',String(op||''),o&&typeof o==='object'?o:{}),
  openFile:rel=>P('creator:open-file',rel),
  about:rel=>P('creator:about',rel),
  // o.folder 是文件原属的项目，P 另带着页面当前显示的项目。
  preview:(op,o)=>P('creator:preview',String(op||''),o),
  files:(op,o)=>P('creator:files',String(op||''),o),   // 资源管理器：plan、state、stop、rename、list（files/ipc.cjs）
  // 看片记条：review('open'|'save'|'edit'|'remove'|'sent'|'tidy'|'index'|'compare',{folder,rel,...})，见 review.cjs
  // save 可带 end_t（记一段）；sent 可带 changed_only（只发有变化的）；compare 用 {folder,base_rel,compare_rel}
  post:(op,o)=>P('creator:post',String(op||''),o),
  cut:(op,o)=>P('creator:cut',String(op||''),o),
  previs:(op,o)=>P('creator:previs',String(op||''),o),   // 白模预演页，见 previs/host.cjs
  studio:(op,o)=>P('creator:studio',op,o),studioPresent:()=>P('creator:studio-present'),   // studio，见 studio-host.cjs；studio-loader.js 先问在不在
  onCut:listener=>{const handler=(_,type,data,folder)=>listener(type,data,folder);ipcRenderer.on('creator:cut-event',handler);return()=>ipcRenderer.removeListener('creator:cut-event',handler);},
  onMemory:listener=>{const handler=()=>listener();ipcRenderer.on('creator:memory-changed',handler);return()=>ipcRenderer.removeListener('creator:memory-changed',handler);},   // 记忆文件变了（memory-watch.cjs）
  review:(op,o)=>P('creator:review',String(op||''),o),
  // 岗位预设、检查工坊、用户偏好、目标卡、素材来历、最近项目摘要
  presets:()=>inv('creator:presets'),
  jobPresets:()=>inv('creator:job-presets'),   // 说话框旁「预设」的清单（presets/预设/），见 preset-ipc.cjs
  presetApply:o=>inv('creator:preset-apply',o),
  checksWorkshop:(op,o)=>inv('creator:checks-workshop',String(op||''),o),
  timers:(op,o)=>inv('creator:timers',String(op||''),o),   // 定时一页：timers('list'|'approve'|'reject'|'pause'|'resume'|'remove',{folder,id,version})
  userProfile:(op,o)=>inv('creator:user-profile',String(op||''),o),
  goalCard:folder=>inv('creator:goal-card',folder),
  assetLineage:o=>inv('creator:asset-lineage',o),
  recentsSummary:folders=>inv('creator:recents-summary',folders),
  newProject:(name,once,keep)=>inv('creator:new-project',typeof name==='string'?name:'',typeof once==='string'?once:undefined,keep===true),   // once：这一次换的位置（projectsDir('pick-once') 选的），keep：以后都放这里
  projectsDir:op=>inv('creator:projects-dir',String(op||'get')),
  encoders:op=>inv('creator:encoders',String(op||'status')),   // 导出能不能用显卡编码：status、check、retry（设置里那一行）
  bases:fresh=>inv('creator:bases',fresh===true),
  // 反馈：feedback('prepare') 按下那一刻拍窗口；('send',{words,include,context}) 存下再交给设置里的命令；('resend') 补发；('again',编号或 {id,to})、('drop',编号) 发到一半断了、还没定发给谁的那一份再发一次、不用再发；('open') 打开放反馈的文件夹；('settings') 发到哪
  feedback:(op,o)=>inv('creator:feedback',String(op||''),o),
  onFeedbackAuto:listener=>{const handler=(_,info)=>listener(info&&typeof info==='object'?info:null);ipcRenderer.on('creator:feedback-auto',handler);return()=>ipcRenderer.removeListener('creator:feedback-auto',handler);},
  seat:(op,o)=>inv('creator:seat',op,o),
  // 核心有哪些新命令：{seat, bases, defaults, rename}，没有的界面上写还不能用
  caps:()=>inv('creator:caps'),
  defaults:(op,data)=>inv('creator:defaults',String(op||''),data),
  revealRef:(rel,index)=>P('creator:reveal-ref',rel,index),
  recents:()=>inv('creator:recents'),
  planPeek:folders=>inv('creator:plan-peek',folders),
  models:()=>inv('creator:models'),
  defaultProject:()=>inv('creator:default-project'),
  usage:mode=>inv('creator:usage',mode==='offline'?'offline':'live'),
  usageSeats:folders=>inv('creator:usage-seats',folders),
  selectProject:()=>inv('creator:select'),
  confirmFolder:(id,mode)=>inv('creator:confirm-folder',id,mode),
  nearProject:folder=>ipcRenderer.send('creator:near-project',String(folder||'')),   // 鼠标停到一个项目上了（main.cjs 备桥接）
  openRecent:(folder,known)=>inv('creator:open-recent',folder,known&&typeof known==='object'?{history:known.history,count:known.count}:undefined),   // known：页面手上已经有的对话（同 snapshot），后台只给新来的
  forgetRecent:folder=>inv('creator:forget-recent',folder),
  renameProject:(folder,name)=>inv('creator:rename-project',folder,String(name||'')),
  snapshot:(force,known)=>P('creator:snapshot',force,known),
  ackSends:(folder,ids)=>P('creator:ack-sends',folder,ids),
  // more.shown：对话里只显示这一句短话，AI 照样收到整段（按钮替用户发的长请求用）；第四个参数不是这样的对象就当没有
  ask:(text,to,folder,more)=>P('creator:ask',text,to,folder,more&&typeof more==='object'&&typeof more.shown==='string'?more.shown:''),
  tell:(text,to)=>P('creator:tell',text,to),
  cancel:seat=>P('creator:cancel',seat),
  outsideStop:(folder,jobs)=>inv('creator:outside-stop',String(folder||''),jobs),
  resume:()=>P('creator:resume'),
  unqueue:()=>P('creator:unqueue'),   // 排着等开工的话不等了，拿回来（parallel.cjs）
  waive:(name,reason,folder,scope)=>P('creator:waive',name,reason,folder,scope),
  timeline:after=>P('creator:timeline',after),
  state:()=>P('creator:state'),
  answer:(question,text,folder,to,pick)=>pick?inv('creator:answer',question,text,folder,to,shown,pick):P('creator:answer',question,text,folder,to),
  openFolder:()=>P('creator:folder'),
  windowControl:action=>inv('creator:window',action),
  // 关窗口不丢活：托盘里点退出、还有 AI 在干活时主进程叫页面问一句（onQuitAsk），答了停下并退出就调 quit()
  quit:()=>inv('creator:quit'),
  // 「打开文件夹」选好了、还在打开：主进程先说要打开哪个（页面这期间发送键灰着，见 renderer.js 的 opening）
  onOpening:listener=>{const handler=(_,folder)=>listener(typeof folder==='string'?folder:'');ipcRenderer.on('creator:opening',handler);return()=>ipcRenderer.removeListener('creator:opening',handler);},
  onQuitAsk:listener=>{const handler=(_,why)=>listener(why&&typeof why==='object'?why:null);ipcRenderer.on('creator:quit-ask',handler);return()=>ipcRenderer.removeListener('creator:quit-ask',handler);},
  // 系统通知：notify() 查现在哪一档、上次有没有发出去；notify('mode','all'|'ask'|'off') 换档；notify('test') 试发一条。
  notify:(action,value)=>inv('creator:notify',action||'status',value),
  viewing:(page,folder)=>ipcRenderer.send('creator:viewing',page,folder),
  film:(op,o)=>inv('creator:film',String(op||''),o&&typeof o==='object'?o:{}),onFilm:fn=>{const h=(_,m)=>fn(m&&typeof m==='object'?m:{});ipcRenderer.on('creator:film-event',h);return()=>ipcRenderer.removeListener('creator:film-event',h);},   // 审片（film-review/install.cjs）：要哪个项目都写在 o.folder 里
  onGoto:listener=>{const handler=(_,target)=>listener(target);ipcRenderer.on('creator:goto',handler);return()=>ipcRenderer.removeListener('creator:goto',handler);},
  onEvent:listener=>{const handler=(_,message)=>listener(message);ipcRenderer.on('creator:event',handler);return()=>ipcRenderer.removeListener('creator:event',handler);}
});
