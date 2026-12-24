// 跨项目总览和当前项目操作。
(function (win) {
  'use strict';
  const api = win.creator, byId = id => document.getElementById(id);
  if (!api?.studio || byId('studio-board')) return;
  const T = {
    "open": "项目操作",
    "key": "填密钥",
    "queue": "稍后发送",
    "board": "项目总览",
    "steer": "不会停掉当前工作。支持的程序在下一步收到，其他程序等这轮结束后收到。",
    "keyHint": "只粘贴服务商密钥。输入时不显示，直接加密存在本机，不会发进对话，也不测试能否使用。",
    "keyBlocked": "聊天里拦到疑似密钥，没有发送，请在密钥卡里重新粘贴。",
    "provider": "服务商与付费方式",
    "keySaved": "已保存到本机，还没验证。",
    "keyFail": "没保存成功，请核对服务商和密钥。",
    "save": "保存密钥",
    "settings": "找不到服务商，可在设置或引导里配置。",
    "close": "关闭",
    "loading": "正在加载",
    "error": "操作没成功，刷新再试。",
    "refresh": "刷新",
    "empty": "还没有内容",
    "approve": "同意",
    "discard": "移除",
    "cancel": "取消",
    "confirm": "确认执行",
    "pending": "待确认",
    "retry": "上次可能没送到，先核对对话再决定要不要重试。",
    "again": "重试",
    "proposed": "这是 AI 提出的，核对后再同意。",
    "queueTab": "待执行任务",
    "queueHint": "项目打开且空闲时，按顺序发给Viola；有问题等你回复时先不发。",
    "needText": "先在输入区写下要做的事。",
    "queued": "已加入待执行列表",
    "next": "等项目空闲",
    "sending": "正在发送",
    "versions": "时间线历史",
    "episode": "分集",
    "current": "当前版本",
    "restore": "恢复版本",
    "restoreHint": "要恢复到这个版本吗？现在的时间线会自动另存一份，不会丢失。",
    "fork": "复制时间线",
    "branchName": "给新时间线起个名字",
    "compare": "对比时间线",
    "diff": "新增【新增】个、删除【删除】个、改动【改动】个片段",
    "summary": "时长【秒】秒，【轨道】条轨道，【片段】个片段",
    "saved": "改动已保存",
    "noHistory": "这集还没有早期存档。",
    "automation": "定时与监测",
    "daily": "每天按本地时间运行一次",
    "watch": "监测项目内文件夹的新增音视频",
    "choose": "选择文件夹",
    "watchHint": "只在软件和项目都开着时监测所选文件夹第一层的新文件。不处理已有文件，稳定后加入待执行列表。",
    "task": "写下要交给 AI 的要求",
    "add": "创建规则",
    "invalid": "只能选项目内的文件夹，不能选内部配置目录。",
    "manage": "管理定时",
    "watching": "监测中",
    "pause": "暂停",
    "resume": "恢复",
    "none": "没有要处理的事",
    "boardHint": "汇总最近的项目，选一个就能进入。",
    "idle": "空闲",
    "who": "成员",
    "step": "进展",
    "waiting": "等你回复",
    "project": "项目",
    "usage": "模型用量",
    "usageHint": "只统计本项目任务里程序报回的 Token 和费用，不代表实际扣款，没报的部分不估算。",
    "unknown": "程序没提供",
    "partial": "有【数量】个任务缺少用量记录。",
    "input": "输入 Token",
    "output": "输出 Token",
    "jobs": "任务数",
    "cost": "上报美元费用",
    "total": "总计",
    "calls": "记录条数",
    "all": "全部",
    "busy": "进行中",
    "filter": "搜索项目名",
    "noMatch": "没有符合条件的项目",
    "currentProject": "当前项目",
    "jump": "进入【项目】",
    "offline": "打不开",
    "members": "【数量】 位成员工作中",
    "notification": "查看系统通知",
    "guardFail": "聊天保护没生效，请不要往对话里粘贴密钥。",
    "dropHint": "要移除这条待执行任务或规则吗？",
    "secret": "密钥",
    "chooseVersion": "对比版本",
    "retryCount": "【数量】个任务待核实送达",
    "pendingCount2": "AI 建议【数量】条待定",
    "scheduled": "【数量】条规则监测中",
    "queueCount": "【数量】个待执行任务",
    "retryFilter": "核实送达",
    "paused": "规则已暂停",
    "problem": "规则运行受阻，请检查文件夹。",
    "saveFirst": "时间线有改动还没保存，先回剪辑页确认后再恢复。",
    "unknownStatus": "状态暂时读不到",
    "completed": "Viola已完成",
    "failed": "上次没完成",
    "quota": "上次额度用完",
    "round": "进行到第【轮】轮",
    "ledger": "项目总账",
    "assignment": "只有修改清单明确只涉及一条时间线的任务，才计入那一集，其余计入项目总账。",
    "cacheRead": "缓存读取（Token）",
    "cacheWrite": "缓存写入（Token）",
    "skipped": "有存档损坏，统计时已跳过。",
    "taskHint": "项目空闲且不用等回复时，再把写好的内容发给Viola。",
    "targeted": "正在单独和成员对话或回答问题，不能排队。",
    "attention": "【数量】个项目有等你回复、待核实送达或待审批的事项",
    "waitingOn": "等【成员】回复",
    "projectTasks": "【项目】的操作",
    "statusLabel": "总览分组筛选",
    "watchFail": "文件监测创建失败，请核对目录和任务内容。",
    "keyMissing": "没加载到密钥保护，现在不能填密钥，建议重启软件。",
    "keyLong": "密钥超过 2560 个字符，不能保存。",
    "guardWait": "正在加载密钥保护，等一会儿再填密钥。",
    "noEpisodes": "还没有可选的时间线。",
    "newName": "另存失败，请检查新名称是否重名。",
    "stale": "恢复失败，建议先刷新，再核对当前时间线。",
    "rules": "文件监测规则",
    "queueMode": "排队任务【数量】条",
    "pendingTask": "【操作】：【内容】"
  };
  const paths = {
    board: 'M4 4h16v16H4zM4 10h16M10 10v10M15 10v5h5',
    queueTab: 'M3 5h18M3 11h10M3 17h6M22 16a5 5 0 1 1-10 0 5 5 0 0 1 10 0M17 13v3l2 1',
    versions: 'M4 6V2M4 6h4M4 6a9 9 0 1 1-1 10M12 7v5l4 2',
    automation: 'M6 2v4M18 2v4M3 9h18M3 5h18v15H3zM8 13h2v3H8zM14 13h2',
    usage: 'M4 20V9h3v11zM11 20V4h3v16zM18 20v-7h3v7z',
    key: 'M14 14a6 6 0 1 0-4-4l-7 7v4h4v-3h3v-2zM16 7h.1',
    refresh: 'M4 11a8 8 0 0 1 14-4l2 2M20 4v5h-5M20 13a8 8 0 0 1-14 4l-2-2M4 20v-5h5',
    close: 'M6 6l12 12M18 6 6 18',
    enter: 'M9 5l7 7-7 7',
    open: 'M3 6h5m4 0h9M3 12h12m4 0h2M3 18h3m4 0h11M8 4v4h4V4zM15 10v4h4v-4zM6 16v4h4v-4z',
    waiting: 'M4 4h16v13h-8l-5 4v-4H4zM12 7v4M12 14h.01',
    busy: 'M2 12h4l3-7 5 14 3-7h5',
    idle: 'M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0M10 9v6M14 9v6',
    notification: 'M4 17h16l-2-4V9a6 6 0 1 0-12 0v4zM10 20q2 3 4 0',
    who: 'M14 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M3 20a7 6 0 0 1 14 0M17 5q5 3 0 6M18 14q3 1 3 5',
    fork: 'M6 3v11q0 4 4 4h10m-4-4 4 4-4 4M6 7h14m-4-4 4 4-4 4',
    add: 'M5 12h14M12 5v14',
    approve: 'M4 12l5 5L20 6',
    pending: 'M5 4h14v16H5zM9 9h6M9 14h3',
    empty: 'M3 7h7l2 2h9v10H3zM5 4h6l2 2h6M9 14h6',
    cut: 'M10 5v14M3 8h4v8H3zM13 8h8v8h-8z',
    previs: 'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10'
  };
  function icon(name) {
    const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('class','su-icon'); svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(ns,'path'); path.setAttribute('d',paths[name]);
    svg.append(path);
    return svg;
  }
  function el(tag, cls='', text) {
    const node = document.createElement(tag);
    node.className=cls;
    if (text!=null) node.textContent=text;
    return node;
  }
  function box(cls,...children) {
    const node=el('div',cls); node.append(...children); return node;
  }
  function btn(label,action,glyph,cls='') {
    const b=el('button','su-btn '+cls);
    b.type='button';
    if (glyph) b.append(icon(glyph));
    if (label) b.append(el('span','',label));
    b.onclick=action;
    return b;
  }
  function named(node,label) { node.setAttribute('aria-label',label); return node; }
  function tool(key,fn) {
    const b=named(btn('',fn,key,'su-tool'),T[key]); b.title=T[key]; return b;
  }
  const format=(pattern,values)=>pattern.replace(/【([^】]+)】/g,(_,k)=>String(values[k]));
  const count=(key,n)=>format(T[key],{数量:n});
  const folder=()=>typeof snapshot!=='undefined' ? snapshot?.folder : null;
  const pageId=()=>typeof currentPage==='string'? currentPage : '';
  const busySwitch=()=>typeof switching!=='undefined' && !!switching;
  const guard=()=>win.CreatorStudioGuard;
  const sensitive=s=>!guard() || guard().sensitive(s);
  function safe(value) {
    const s=typeof value==='string'?value:'';
    return sensitive(s)?'':s;
  }
  function select(label,rows) {
    const node=named(el('select','su-input'),label);
    for (const [v,t] of rows) node.add(new Option(t,v));
    return node;
  }
  function field(title,node) {
    const l=el('label','su-label'); l.append(el('span','',title),node); return l;
  }
  function blank(label) { return box('su-empty',icon('empty'),el('span','',label)); }
  const hint=text=>el('p','su-hint',text);
  const title=text=>el('h3','su-sub',text);

  // 每个弹窗都有自己的项目和页面。旧请求完成时不能覆盖新的选项或清掉另一个项目的输入。
  let active=null, writer=null, desk=null, appearance=null;
  const same=view=>active===view && view.dialog.open && view.folder===folder() &&
    view.page===pageId() && !busySwitch();
  function clearPassword(view) {
    const password=view.dialog.querySelector('input[type=password]');
    if (password) password.value='';
  }
  function close(view=active) {
    if (!view) return;
    win.CreatorFeatureHelp?.cancel(view.dialog);
    clearPassword(view);
    clearTimeout(view.timer);
    if (view.dialog.open) view.dialog.close();
    view.dialog.remove();
    if (view===active) active=null;
  }
  function notice(view,text,bad=false) {
    if (!same(view)) return;
    view.status.textContent=text;
    view.status.classList.toggle('bad',bad);
  }
  async function request(op,data={}) {
    const response=await api.studio(op,data);
    if (!response?.ok) throw Error();
    return response;
  }
  async function write(view,run,finish,error=T.error) {
    if (!same(view)||writer) return;
    writer=view;
    view.dialog.classList.add('su-saving');
    view.body.inert=true;
    view.tabs.inert=true;
    view.refresh.disabled=true;
    notice(view,T.loading);
    try {
      const result=await run();
      if (same(view)) {
        notice(view,'');
        await finish(result);
      }
    } catch {
      notice(view,error,true);
    } finally {
      view.dialog.classList.remove('su-saving');
      view.body.inert=false; view.tabs.inert=false; view.refresh.disabled=false;
      writer=null;
    }
  }
  function confirmRow(anchor,label,action) {
    const row=box('su-confirm',hint(label));
    const cancel=btn(T.cancel,()=>{row.remove();anchor.hidden=false;anchor.focus();});
    const yes=btn(T.confirm,action,null,'primary');
    row.append(cancel,yes);
    anchor.after(row); anchor.hidden=true; cancel.focus();
  }
  function open(tab,options={}) {
    if ((busySwitch()||document.querySelector('.rail')?.inert) && tab!=='key') return;
    close();
    win.CreatorFeatureHelp?.cancel();
    const dialog=el('dialog','su-dialog'),tabs=box('su-tabs'),body=box('su-body');
    const status=el('div','su-notice');status.setAttribute('role','status');
    const heading=el('h2','su-heading');
    const view={dialog,tabs,body,status,heading,folder:folder(),page:pageId(),serial:0};
    active=view;
    const refresh=tool('refresh',()=>render(view,view.tab,view.options));
    view.refresh=refresh;
    const head=box('su-head',heading,refresh,tool('close',()=>close(view)));
    if(win.CreatorFeatureHelp) {
      const help=btn(win.CreatorFeatureCopy.ui.replay,()=>win.CreatorFeatureHelp.replay(view.tab,dialog),null,'su-link su-replay');
      head.insertBefore(help,refresh);
    }
    const content=box('su-main',head,status,body);
    const project=view.folder && ['project','cut','previs','timer','review','post','check'].includes(view.page);
    view.project=!!project;
    if (project || desk && tab!=='key') {
      const name=project?safe(snapshot.name || view.folder.split(/[\\/]/).pop()):T.board;
      const caption=el('strong','su-name',name);caption.title=name;
      tabs.append(caption);
      const extras=desk?['inbox','manager','search']:[];
      const local=project?['queueTab','versions','automation','usage']:[];
      if(desk&&project)local.splice(0,0,'lanes','flows','clients');
      if(desk&&!project)extras.push('flows');
      for (const key of ['board',...extras,...local,'key']) {
        const b=btn(T[key],()=>render(view,key),key,'su-tab');
        b.dataset.panel=key; tabs.append(b);
      }
      if(appearance && (view.page==='project'||view.page==='home')){
        tabs.append(btn(appearance.label,()=>{close(view);appearance.open();},'','su-tab'));
      }
      tabs.append(btn(T.notification,()=>{close(view);byId('notify-btn').click();},'notification','su-tab su-end'));
      dialog.append(tabs);
    } else dialog.classList.add('solo');
    dialog.append(content);
    dialog.addEventListener('cancel',e=>{e.preventDefault();close(view);});
    dialog.addEventListener('keydown',e=>e.stopPropagation());
    dialog.addEventListener('close',()=>close(view),{once:true});
    document.body.append(dialog);dialog.showModal();
    render(view,tab,options);
  }
  async function render(v,tab,options={}) {
    if (!same(v)) return;
    clearPassword(v); clearTimeout(v.timer);
    const token=++v.serial, valid=()=>same(v)&&token===v.serial;
    v.refresh.title=T.refresh;
    const entering=v.tab!==tab;
    if(entering || options.blocked) win.CreatorFeatureHelp?.cancel(v.dialog);
    v.options=options; v.tab=tab;v.dialog.dataset.panel=tab;
    const label=tab==='lanes'&&options.newGroup?desk.D.newDraft:T[tab];
    named(v.dialog,label);v.heading.replaceChildren(icon(tab),el('span','',label));
    for (const b of v.tabs.querySelectorAll('[data-panel]')) b.setAttribute('aria-pressed',String(b.dataset.panel===tab));
    v.body.replaceChildren(hint(T.loading));v.body.scrollTop=0;
    notice(v,options.blocked?T.keyBlocked:options.message||'',!!options.blocked);
    delete options.message;
    // 密钥拦截直接显示安全提示。刷新、看另一份草稿和回到列表都不算进入新功能。
    if(entering && !options.blocked) win.CreatorFeatureHelp?.visit(tab,v.dialog);
    try {
      const panel=desk?.panels[tab]||({board,queueTab,versions,automation,usage,key})[tab];
      const node=await panel(v,valid,options);
      if (!valid()) return;
      v.body.replaceChildren(node);
      const rail=v.body.querySelector('.sd-lane-rail');
      if(rail){
        const selected=rail.querySelector('[aria-pressed="true"]');
        if(selected)rail.scrollLeft=Math.max(0,selected.offsetLeft-rail.offsetLeft-8);
        const stream=v.body.querySelector('.sd-stream');
        if(stream)stream.scrollTop=stream.scrollHeight;
      }
      if (options.focus) v.body.querySelector(options.focus)?.focus();
    } catch {
      if (valid()) v.body.replaceChildren(blank(desk?.panels[tab]?desk.D.readError:T.error));
    }
  }
  async function key(v) {
    const protection=await guardReady;
    if (!protection) return blank(T.keyMissing);
    const list=await protection.providers();
    if (!list.length) return blank(T.settings);
    const provider=select(T.provider,list.map((p,i)=>[i,p.title]));
    const password=named(el('input','su-input'),T.secret);
    password.type='password';password.autocomplete='new-password';password.spellcheck=false;
    password.onpaste=e=>{
      if ((e.clipboardData?.getData('text/plain')||'').length>2560) {
        e.preventDefault();password.value='';save.disabled=true;notice(v,T.keyLong,true);
      }
    };
    for (const name of ['copy','cut','dragstart','drop']) password.addEventListener(name,e=>e.preventDefault());
    const save=btn(T.save,()=>{
      if (!password.value.trim()) return;
      write(v,async()=>{
        try {
          const done=list[provider.selectedIndex].save(password.value);
          password.value='';save.disabled=true;
          if (!(await done)) throw Error();
        } finally { password.value=''; }
      },()=>notice(v,T.keySaved),T.keyFail);
    },'approve','primary');
    save.disabled=true;
    provider.onchange=()=>{password.value='';save.disabled=true;notice(v,'');};
    password.oninput=()=>{
      if (password.value.length>2560) { password.value='';notice(v,T.keyLong,true); }
      save.disabled=!password.value.trim();
    };
    password.onkeydown=e=>{if (e.key==='Enter'&&!e.isComposing) save.click();};
    const art=box('su-key-art',icon('key'),hint(T.keyHint));
    return box('su-key',art,field(T.provider,provider),field(T.secret,password),box('su-actions',save),hint(T.settings));
  }

  function describe(p) {
    const state=p.state||{}, seats=Array.isArray(state.seats)?state.seats:[];
    const asks=Array.isArray(state.for_owner)?state.for_owner:[];
    const working=seats.filter(s=>['working','checking','fixing','starting','waiting'].includes(s.code));
    const waiting=!!(asks.length||p.pendingOwnerCount>0||state.project?.code==='needs_you');
    const busy=state.project?.code==='working'||working.some(s=>s.code!=='waiting');
    const problem=p.missing||p.down||p.error||!p.state;
    const priority=waiting?0:p.retry?1:p.pending?2:busy?3:4;
    // project.last 可能是刚收工的帮手。只有Viola完成才能给整个项目报完成。
    const viola=seats.find(s=>s.viola||s.seat==='viola')?.last;
    const latest=state.project?.last;
    const last=latest?.code==='quota'?latest:viola||(latest?.code==='done'?null:latest);
    const ended=last?.status==='cancelled'?null:({
      done:'completed',quota:'quota',failed:'failed',unfinished:'failed',broken:'failed',blocked:'failed'
    })[last?.code];
    const status=waiting?'waiting':busy?'busy':p.missing?'offline':problem?'unknownStatus':ended||'idle';
    const name=safe(p.name||state.project?.name||p.folder?.split(/[\\/]/).pop())||T.project;
    return {p,name,seats,asks,working,priority,waiting,busy,idle:!problem&&!busy&&!waiting,
      retryFilter:!!p.retry,pending:!!p.pending,status,last};
  }
  function projectRow(item,v) {
    const {p,name,seats,working,asks,status,last}=item;
    const row=btn('',()=>{
      if (!active||!same(active)) return;
      close();
      if (p.folder===folder() && pageId()!=='project' && typeof page==='function') page('project');
      else switchTo(p.folder);
    },null,'su-project');
    row.dataset.state=status;
    row.title=format(T.jump,{项目:name});
    const left=el('span','su-proj-name',name);
    const tag=el('span','su-state',T[status]);
    tag.prepend(icon(paths[status]?status:'idle'));
    const lead=box('su-project-lead',left,tag);
    if (p.folder===folder() && pageId()!=='home') lead.append(el('span','su-current',T.currentProject));
    const stats=box('su-stats');
    for (const [k,n] of [['retryCount',p.retry],['pendingCount2',p.pending],['queueCount',p.queued],['scheduled',p.watching]]) {
      if (n>0) stats.append(el('span','su-stat '+k,count(k,n)));
    }
    const activity=box('su-activity');
    function line(who,step,kind='') {
      const member=el('span','su-who',who), detail=el('span','su-detail',step);
      member.title=who;detail.title=step;
      activity.append(box('su-line '+kind,member,detail));
    }
    for (const q of asks) {
      const seat=seats.find(s=>s.seat===q.sender);
      line(safe(seat?.name)||T.waiting,safe(q.text)||T.waiting,'ask');
    }
    for (const s of working) {
      const names=(s.waiting_on||[]).map(code=>safe(seats.find(x=>x.seat===code)?.name)).filter(Boolean);
      const detail=(names.length?format(T.waitingOn,{成员:names.join('、')}):'')||
        safe(s.doing)||safe(s.line)||safe(s.act)||(s.round>0?format(T.round,{轮:s.round}):T.busy);
      line(safe(s.name)||T.who,detail,'running');
    }
    if (!activity.childElementCount && !item.busy && !item.waiting && last?.status!=='cancelled' && safe(last?.why)) {
      line('',safe(last.why));
    }
    const actions=box('su-project-actions');
    if (item.retryFilter||item.pending||p.queued>0) {
      const jump=named(btn(T.queueTab,()=>enterQueue(p.folder),'queueTab','su-link'),format(T.projectTasks,{项目:name}));
      actions.append(jump);
    }
    if(desk)actions.append(desk.sendTo(v,p));
    const running=working.filter(s=>s.code!=='waiting').length;
    if (running) actions.append(el('span','su-meta',count('members',running)));
    const main=box('su-project-copy',lead,activity);
    if (stats.childElementCount) main.append(stats);
    row.append(main,icon('enter'));
    return box('su-project-row',row,actions);
  }
  let queueTarget=null;
  function enterQueue(path) {
    if (!active||!same(active)) return;
    if (folder()===path && pageId()==='project') return render(active,'queueTab');
    queueTarget={path,tab:'queueTab',until:Date.now()+12000};
    close();
    if (path===folder()) page('project');
    else switchTo(path);
    sync();
  }
  async function board(v,valid) {
    const input=named(el('input','su-input su-search'),T.filter);
    input.type='search';input.placeholder=T.filter;input.value=v.options.query||'';
    const filters=named(box('su-filters'),T.statusLabel), rows=box('su-projects');
    let entries=[], selected=v.options.filter||'all', previous='';
    const keys=['all','waiting','retryFilter','pending','busy','idle'];
    for (const k of keys) {
      const b=btn(T[k],()=>{selected=k;v.options.filter=k;draw();},null,'su-filter');
      b.dataset.filter=k; b.append(el('b')); filters.append(b);
    }
    const toolbar=box('su-filterbar',filters,input);
    function draw() {
      const query=input.value.trim().toLocaleLowerCase();
      const found=entries.filter(e=>e.name.toLocaleLowerCase().includes(query));
      for (const b of filters.children) {
        const k=b.dataset.filter;
        const n=found.filter(e=>k==='all'||e[k]).length;
        b.setAttribute('aria-pressed',String(selected===k));b.lastChild.textContent=n;
        b.hidden=!n&&k!==selected&&['pending','retryFilter'].includes(k);
      }
      const list=found.filter(e=>selected==='all'||e[selected]);
      const focus=rows.contains(document.activeElement)?document.activeElement:null;
      const i=focus?[...rows.children].indexOf(focus.closest('.su-project-row')):-1;
      const prev=rows.children[i]?.dataset.token;
      rows.replaceChildren();
      for (const item of list) {
        const node=projectRow(item,v);
        node.dataset.token=String(item.index);rows.append(node);
      }
      if (!list.length) rows.append(blank(entries.length?T.noMatch:T.empty));
      if (focus) ([...rows.children].find(r=>r.dataset.token===prev)?.querySelector(focus.classList.contains('su-link')?'.su-link':'.su-project')||input).focus({preventScroll:true});
    }
    input.oninput=()=>{v.options.query=input.value;draw();};
    async function update() {
      try {
        const {projects}=await request('board');
        if (!valid()) return;
        const next=projects.map(describe).sort((a,b)=>a.priority-b.priority);
        liveSummary(next);
        const key=JSON.stringify(next.map(e=>[e.name,e.status,e.working.map(s=>[s.name,s.line,s.doing,s.act,s.round,s.waiting_on]),e.asks,e.p.pending,e.p.retry,e.p.queued,e.p.watching,e.last?.why,e.p.folder]));
        if (key!==previous) {
          previous=key;
          entries=next.map(e=>({...e,index:projectToken(e.p.folder)}));
          draw();
        }
        notice(v,'');
      } catch {
        if (!valid()) return;
        notice(v,T.error,true);
        if (!entries.length) rows.replaceChildren(blank(T.error));
      }
      if (valid()) v.timer=setTimeout(update,5000);
    }
    const tokens=new Map();
    function projectToken(path) {
      if (!tokens.has(path)) tokens.set(path,tokens.size);
      return tokens.get(path);
    }
    await update();
    const root=box('su-board',hint(T.boardHint),toolbar,rows);
    if(desk)root.prepend(desk.boardTools(v));
    return root;
  }

  function removeButton(v,id) {
    const b=btn(T.discard,()=>confirmRow(b,T.dropHint,()=>
      write(v,()=>request('remove',{id}),()=>render(v,v.tab,v.options))));
    return b;
  }
  async function queueTab(v) {
    const {requests=[],queue=[],rules=[]}=await request('list');
    const root=box('su-list',hint(T.queueHint));
    if (requests.length) root.append(title(T.pending),hint(T.proposed));
    for (const r of requests) {
      const name={key:T.key,watch:T.watch,queue:T.queueTab}[r.kind];
      if (!name) continue;
      const decide=yes=>write(v,()=>request('decide',{id:r.id,yes}),()=>{
        if (yes && r.kind==='key') return render(v,'key');
        return render(v,yes&&r.kind==='watch'?'automation':'queueTab');
      });
      const approve=btn(T.approve,()=>decide(true),'approve','primary');
      const task=safe(r.text), dir=safe(r.dir);
      approve.disabled=!!((r.text&&!task)||(r.dir&&!dir));
      const row=box('su-record proposal',el('b','',name),el('div','su-copy',task||(!r.text?'':T.unknown)));
      if (dir) row.append(hint(dir));
      row.append(box('su-actions',btn(T.discard,()=>decide(false)),approve));root.append(row);
    }
    if (requests.length&&queue.length) root.append(title(T.queueTab));
    for (const [i,q] of queue.entries()) {
      const line=box('su-record',el('div','su-copy',safe(q.text)||T.unknown));
      const actions=box('su-actions',el('span','su-meta',T[q.status]||T.unknown));
      if (q.status==='retry') actions.append(btn(T.again,()=>write(v,()=>request('retry',{id:q.id}),()=>render(v,'queueTab')),'refresh'));
      if (q.status!=='sending') actions.append(removeButton(v,q.id));
      line.append(actions);root.append(box('su-ordered',el('span','su-index',i+1),line));
    }
    if (!queue.length&&!requests.length) root.append(blank(T.none));
    if (rules.length) root.append(btn(T.automation,()=>render(v,'automation'),'automation'));
    return root;
  }

  async function automation(v,valid,options) {
    const {rules=[]}=await request('list');
    const time=named(el('input','su-input'),T.daily);time.type='time';time.value='09:00';
    const task=named(el('textarea','su-input'),T.task);
    task.rows=3;task.maxLength=4000;task.placeholder=T.task;task.autocomplete='off';
    const path=el('span','su-dir');
    let dir='', watching=!!options.watch;
    const choose=btn(T.choose,()=>write(v,()=>request('choose'),result=>{
      if (result.dir) {dir=result.dir;path.textContent=safe(dir);check();}
    },T.invalid),'empty');
    const daily=btn(T.daily,()=>mode(false)),watch=btn(T.watch,()=>mode(true));
    const picker=box('su-picker',choose,path);
    const manage=()=>{close(v);byId('timer-btn').click();};
    const add=btn(T.add,()=>{
      if (!valid()) return;
      const text=task.value.trim();
      if (sensitive(text)) { task.value='';check();notice(v,T.keyBlocked,true);render(v,'key',{blocked:true});return; }
      write(v,()=>watching?request('watch',{text,dir}):request('daily',{text,time:time.value}),
        ()=>watching?render(v,'automation',{watch:true,message:T.saved}):manage(),watching?T.watchFail:T.error);
    },'add','primary');
    const note=hint(T.watchHint);
    function check() { add.disabled=!task.value.trim()||(watching?!dir:!time.value); }
    function mode(next) {
      watching=next;daily.setAttribute('aria-pressed',String(!next));watch.setAttribute('aria-pressed',String(next));
      picker.hidden=note.hidden=!next;time.hidden=next;check();
    }
    time.oninput=task.oninput=check;mode(watching);
    const root=box('su-list',box('su-mode',daily,watch),time,picker,note,task,
      box('su-actions',btn(T.manage,manage,'automation'),add));
    if (rules.length) root.append(title(T.rules));
    for (const rule of rules) {
      const pause=btn(rule.paused?T.resume:T.pause,()=>write(v,
        ()=>request('pause',{id:rule.id,paused:!rule.paused}),()=>render(v,'automation',{watch:true})));
      root.append(box('su-record',el('strong','su-dir',safe(rule.dir)),el('div','su-copy',safe(rule.text)||T.unknown),
        box('su-actions',el('span','su-meta',rule.problem?T.problem:rule.paused?T.paused:T.watching),pause,removeButton(v,rule.id))));
    }
    return root;
  }

  function summary(s,label) {
    const when=new Date(s.at);
    const meta=[Number.isFinite(+when)?when.toLocaleString('zh-CN',{hour12:false}):'',safe(s.by)].filter(Boolean);
    const node=box('su-summary',el('strong','',label),el('span','su-meta',meta.join(' · ')));
    if (safe(s.what)) node.append(el('div','su-copy',s.what));
    node.append(hint(format(T.summary,{秒:Math.round(s.duration*100)/100,轨道:s.tracks,片段:s.clips})));
    return node;
  }
  const historyCall=(...args)=>request('history',{args});
  async function versions(v,valid,options) {
    const {episodes}=await historyCall('list');
    if (!valid()||!episodes.length) return blank(T.noEpisodes);
    const state=win.CutPage?.state?.();
    const preferred=options.episode||state?.file?.split('/').pop()?.replace(/\.json$/i,'')||state?.ep?.name;
    const name=episodes.includes(preferred)?preferred:episodes[0];
    const result=await historyCall('list',name);
    const {current,versions:old}=result;
    const choices=episodes.map((n,i)=>[i,safe(n)||T.unknown]);
    const pick=select(T.episode,choices);
    pick.value=String(episodes.indexOf(name));
    pick.onchange=()=>render(v,'versions',{episode:episodes[pick.value]});
    const top=box('su-versions-top',field(T.episode,pick));
    const root=box('su-list',top);
    if (episodes.length>1) {
      const target=select(T.chooseVersion,choices.filter(([i])=>episodes[i]!==name));
      const diff=box('su-diff');
      const compare=btn(T.compare,()=>write(v,()=>historyCall('compare',name,episodes[target.value]),r=>{
        diff.replaceChildren(box('su-pair',summary(r.left,safe(r.left.episode)),summary(r.right,safe(r.right.episode))),
          el('strong','',format(T.diff,{新增:r.added,删除:r.removed,改动:r.changed})));
      }));
      target.onchange=()=>diff.replaceChildren();
      top.append(field(T.chooseVersion,target),compare); root.append(diff);
    }
    function restore(id) {
      const cut=win.CutPage?.state?.();
      if (cut?.visible&&(cut.saving||cut.conflict||cut.live?.locked||document.querySelector('.cut-saved.bad'))) {
        notice(v,T.saveFirst,true);return;
      }
      write(v,()=>historyCall('restore',name,id,current.id),async()=>{
        if (cut?.visible) await win.CutPage.act.peek();
        if (valid()) return render(v,'versions',{episode:name,message:T.saved});
      },T.stale);
    }
    function record(s,isCurrent) {
      const line=box('su-record',summary(s,isCurrent?T.current:safe(s.episode)));
      const fork=btn(T.fork,()=>{
        const input=named(el('input','su-input'),T.branchName);input.placeholder=T.branchName;
        input.maxLength=120;
        const apply=btn(T.confirm,()=>{
          const dest=input.value.trim();
          if (!dest||sensitive(dest)) { notice(v,T.error,true);return; }
          write(v,()=>historyCall('fork',name,dest,...(isCurrent?[]:[s.id])),
            r=>render(v,'versions',{episode:r.episode,message:T.saved}),T.newName);
        },null,'primary');
        const cancel=btn(T.cancel,()=>{form.remove();actions.hidden=false;fork.focus();});
        const form=box('su-fork',input,cancel,apply);
        apply.disabled=true;input.oninput=()=>{apply.disabled=!input.value.trim();};
        line.append(form);actions.hidden=true;input.focus();
      },'fork');
      const actions=box('su-actions',fork);
      if (!isCurrent) {
        const back=btn(T.restore,()=>confirmRow(back,T.restoreHint,()=>restore(s.id)),'versions');
        actions.append(back);
      } else line.classList.add('current');
      line.append(actions);root.append(line);
    }
    record(current,true);
    if (result.skipped) root.append(hint(T.skipped));
    if (!old.length&&!result.skipped) root.append(hint(T.noHistory));
    for (const s of old) record(s,false);
    return root;
  }

  async function usage() {
    const data=await request('usage');
    const episodes=data.episodes||[], root=box('su-list',hint(T.usageHint),hint(T.assignment));
    const scope=select(T.episode,[['',T.ledger],...episodes.map((e,i)=>[i,safe(e.episode)||T.unknown])]);
    const content=box('su-ledger');
    root.append(field(T.episode,scope),content);
    const value=n=>Number.isFinite(n)?n.toLocaleString('zh-CN',{maximumFractionDigits:12}):T.unknown;
    function draw() {
      const ledger=scope.value===''?data:episodes[scope.value];
      content.replaceChildren(box('su-metric',el('span','',T.jobs),el('strong','',value(ledger.jobs))));
      if (ledger.missing) content.append(hint(count('partial',ledger.missing)));
      if (!ledger.models.length) content.append(blank(T.empty));
      for (const m of ledger.models) {
        const heading=[safe(m.base),safe(m.model)].filter(Boolean).join(' · ');
        const row=box('su-record',el('strong','su-copy',heading||T.unknown));
        const grid=box('su-metrics');
        for (const [k,n] of [['jobs',m.jobs],['calls',m.records],['input',m.input],['output',m.output],
          ['cacheRead',m.cache_read],['cacheWrite',m.cache_write],['total',m.total],['cost',m.cost]]) {
          grid.append(box('su-metric',el('span','',T[k]),el('b','',value(n))));
        }
        row.append(grid);content.append(row);
      }
    }
    scope.onchange=draw;draw();
    return root;
  }

  // 新窗口尽早加载守卫。插件缺失或尚未就绪时，不把尚未检查的粘贴、拖放或提交交给聊天。
  const guardReady=new Promise(resolve=>{
    if (guard()) { resolve(guard());return; }
    const script=el('script');
    script.src='studio-guard.js';
    script.onload=()=>resolve(guard());script.onerror=()=>resolve(null);
    document.head.append(script);
  });
  win.addEventListener('studio-key-blocked',()=>open('key',{blocked:true}));
  const prompt=byId('prompt'),send=byId('submit'),rail=byId('rail-projects');
  // 标题栏只放仍在工作的成员和实际需要处理的事项，不占用时间线高度。
  const live=box('su-live');
  const activity=btn('',()=>open('board',{filter:'busy'}),'who','su-link');
  activity.append(el('span'));
  const interrupts=['waiting','retryFilter','pending'].map(k=>{
    const b=btn(T[k],()=>open('board',{filter:k}),k==='waiting'?'waiting':k==='pending'?'pending':'refresh','su-link');
    b.append(el('b'));b.dataset.filter=k;
    return b;
  });
  live.append(activity,...interrupts);live.hidden=true;
  document.querySelector('.titlebar .tb-grow')?.after(live);
  // 引导盖着左栏时（inert）标题栏这一格收起来：给外框加个记号，样式照记号来
  const frame=document.querySelector('.app'),side=document.querySelector('.rail');
  if(frame&&side&&win.MutationObserver){
    const mark=()=>frame.classList.toggle('rail-inert',side.hasAttribute('inert'));
    new win.MutationObserver(mark).observe(side,{attributes:true,attributeFilter:['inert']});mark();
  }
  function liveSummary(items) {
    const running=items.reduce((n,e)=>n+e.working.filter(s=>s.code!=='waiting').length,0);
    activity.hidden=!running;
    activity.lastChild.textContent=count('members',running);
    for (const b of interrupts) {
      const n=items.filter(e=>e[b.dataset.filter]).length;
      b.hidden=!n;b.lastChild.textContent=n;
    }
    live.hidden=!running&&interrupts.every(b=>b.hidden);
  }
  const boardEntry=btn(T.board,()=>open('board'),'board','rail-item');
  boardEntry.id='studio-board';boardEntry.lastChild.className='ri-lb';
  const badge=el('span','su-badge'); badge.hidden=true;boardEntry.append(badge);
  byId('nav-home').after(boardEntry);
  const homeEntry=btn(T.board,()=>open('board'),'board','su-link');
  const homeKey=btn(T.key,()=>open('key'),'key','su-link');
  const homeStatus=box('su-home-actions',homeEntry,homeKey);
  document.querySelector('.home .sh')?.append(homeStatus);
  const queue=btn(T.queue,enqueue,'queueTab','su-link su-enqueue');
  queue.id='studio-enqueue';
  const manage=btn(T.queueTab,()=>open('queueTab'),'queueTab','su-link');
  const quick=btn(T.key,()=>open('key'),'key','su-link');
  const more=btn(T.automation,()=>open('automation'),'automation','su-link');
  const versionsEntry=btn(T.versions,()=>open('versions'),'versions','su-link');
  const usageEntry=btn(T.usage,()=>open('usage'),'usage','su-link');
  const announce=el('span','su-announce');announce.setAttribute('role','status');
  const bar=box('su-launch',manage,more,versionsEntry,usageEntry,quick,announce,queue);
  byId('composer').before(bar);
  let sending=false, edits=0, stamp=0, clearMessage;
  function flash(text) {
    clearTimeout(clearMessage);announce.textContent=text;
    clearMessage=setTimeout(()=>{announce.textContent='';},5000);
  }
  function targeted() {
    return (typeof replyTo!=='undefined'&&replyTo!=null)||(typeof talkTo!=='undefined'&&!!talkTo)||
      ['to-chip','reply-chip'].some(id=>byId(id)&&!byId(id).classList.contains('hidden'));
  }
  function cannotQueue() {
    return !guard()||sending||!folder()||pageId()!=='project'||busySwitch()||targeted()||send.disabled;
  }
  async function enqueue() {
    if (cannotQueue()) return;
    const text=prompt.value;
    if (!text.trim()) { flash(T.needText);prompt.focus();return; }
    if (sensitive(text)) {
      prompt.value='';prompt.dispatchEvent(new Event('input',{bubbles:true}));
      open('key',{blocked:true});return;
    }
    const path=folder(), at=edits, generation=stamp;
    const here=()=>path===folder()&&generation===stamp&&pageId()==='project'&&!busySwitch();
    sending=true;queue.disabled=true;
    try {
      await request('enqueue',{text});
      if (!here()) return;
      if (at===edits&&text===prompt.value&&!targeted()) {
        prompt.value='';prompt.dispatchEvent(new Event('input',{bubbles:true}));
      }
      flash(T.queued);refreshBadges();
    } catch {
      if (here()) flash(T.error);
    } finally {
      sending=false;queue.disabled=cannotQueue();
    }
  }
  let lastFolder=folder(),lastPage=pageId(),lastSendTitle='',badgeSeq=0;
  function sync() {
    if (folder()!==lastFolder||pageId()!==lastPage) {
      stamp++;lastFolder=folder();lastPage=pageId();
      appearance?.switchPage();
      announce.textContent='';
      if (active&&!same(active)) close();
      scheduleBadges();
    }
    if (queueTarget && queueTarget.until<Date.now()) queueTarget=null;
    if (queueTarget && !busySwitch() && folder()===queueTarget.path && pageId()==='project') {
      const {tab,options}=queueTarget;
      queueTarget=null;open(tab,options);
    }
    queue.disabled=cannotQueue();
    queue.title=targeted()?T.targeted:T.taskHint;
    const busy=typeof workingRows==='function'&&workingRows().length>0;
    if (busy&&!targeted()) {
      if (send.title!==T.steer) lastSendTitle=send.title;
      send.title=T.steer;
    } else if (send.title===T.steer) send.title=lastSendTitle;
  }
  let badgeTimer;
  function scheduleBadges() {
    clearTimeout(badgeTimer);
    badgeTimer=setTimeout(refreshBadges,300);
  }
  async function refreshBadges() {
    const seq=++badgeSeq;
    if (document.hidden||!guard()) return;
    appearance?.refresh();
    try {
      const {projects}=await request('board');
      if (seq!==badgeSeq) return;
      const items=projects.map(describe);
      liveSummary(items);
      const n=items.filter(e=>e.priority<3).length;
      badge.hidden=!n;badge.textContent=n||'';
      named(boardEntry,n?T.board+' '+count('attention',n):T.board);
      const current=items.find(e=>e.p.folder===folder())?.p;
      const waiting=current?.pending||0, queued=current?.queued||0;
      manage.lastChild.textContent=waiting?count('pendingCount2',waiting):queued?count('queueMode',queued):T.queueTab;
      manage.classList.toggle('attention',!!waiting);
      homeEntry.lastChild.textContent=n?T.board+' '+n:T.board;
    } catch { /* 后台刷新失败不打断输入，打开总览时可以重试。 */ }
  }
  const observe=new MutationObserver(sync);
  for (const node of [byId('to-chip'),byId('reply-chip'),send,...document.querySelectorAll('.stage > section')]) {
    if (node) observe.observe(node,{attributes:true,attributeFilter:['class','disabled']});
  }
  observe.observe(byId('project-name'),{childList:true});
  if (rail) new MutationObserver(()=>{sync();scheduleBadges();}).observe(rail,{childList:true});
  prompt.addEventListener('input',()=>{edits++;sync();});
  document.addEventListener('visibilitychange',scheduleBadges);
  const cut=byId('cut-page');
  function cutEntry() {
    const tools=cut.querySelector('.cut-top-right');
    if (!tools||tools.querySelector('.su-history')) return;
    const b=btn(T.versions,()=>{win.CutPage?.pause();open('versions');},'versions','cut-tb su-history');
    b.title=T.versions;named(b,T.versions);
    tools.prepend(b);
  }
  if (cut) {
    new MutationObserver(cutEntry).observe(cut,{childList:true});
    cutEntry();
  }
  function blockUntilReady(e) {
    const target=e.target;
    if (guard()||!['prompt','home-prompt','home-composer','composer'].includes(target?.id)) return;
    e.preventDefault();e.stopImmediatePropagation();flash(T.guardWait);
  }
  for (const event of ['paste','drop','submit','beforeinput']) win.addEventListener(event,blockUntilReady,true);
  guardReady.then(g=>{
    if (!g) {
      for (const id of ['composer','home-composer']) byId(id)?.before(el('div','su-error',T.guardFail));
      return;
    }
    sync();scheduleBadges();
    if (typeof beatEvery==='function') beatEvery(20000,refreshBadges);
    else setInterval(refreshBadges,20000);
  });
  function goProject(v,path,tab,options={}){
    if(!same(v)||!path)return;
    if(path===folder()&&pageId()==='project'){
      if(tab)return render(v,tab,options);
      return close(v);
    }
    close(v);
    queueTarget=tab?{path,tab,options,until:Date.now()+12000}:null;
    if(path===folder())page('project');
    else switchTo(path);
    sync();
  }
  function mountDesk(){
    if(!win.CreatorStudioDesk||desk)return;
    desk=win.CreatorStudioDesk({T,el,box,btn,named,icon,field,select,hint,blank,title,format,safe,
      sensitive,notice,render,write,confirmRow,goProject,api});
    Object.assign(paths,desk.paths);
    for(const id of Object.keys(desk.panels))T[id]=desk.D[id];
    const start=btn(T.lanes,()=>open('lanes'),'lanes','su-link sd-launch');
    start.id='studio-lanes';bar.prepend(start);
    const inbox=btn(T.inbox,()=>open('inbox'),'inbox','rail-item');
    inbox.id='studio-inbox';inbox.lastChild.className='ri-lb';
    boardEntry.after(inbox);
    homeStatus.prepend(btn(desk.D.create,()=>open('manager',{create:true}),'add','su-link'));
    api.onGoto?.(target=>{
      if(target?.studioInbox!==true)return;
      if(active&&same(active)) {
        if(writer!==active)render(active,'inbox');
      } else open('inbox');
    });
  }
  if(win.CreatorStudioDesk)mountDesk();
  else if(document.head){
    const script=el('script');
    script.src='studio-desk.js';script.onload=mountDesk;
    document.head.append(script);
  }
  if(document.head && typeof win.HTMLDialogElement==='function'){
    const sheet=el('link');sheet.rel='stylesheet';sheet.href='studio-appearance.css';
    const script=el('script');script.src='studio-appearance.js';
    script.onload=()=>{
      appearance=win.CreatorAppearance?.mount({api,bar,homeStatus,el,box,btn,folder,pageId,
        available:()=>!active&&!busySwitch()&&!!guard()});
    };
    document.head.append(sheet,script);
  }
  sync();
})(window);
