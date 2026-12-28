// 协作窗口。只在用户进入相关页面后读取对应项目。
window.CreatorStudioDesk = function studioDesk(ui) {
  'use strict';
  const {T, el, box, btn, named, icon, field, select, hint, blank, title, format, safe,
    sensitive, notice, render, write, confirmRow, goProject, api} = ui;
  const D = {
    "viola": "Viola",
    "owner": "你",
    "system": "系统",
    "helper": "成员",
    "speakTitle": "给副本传话",
    "collectTitle": "收进主项目",
    "previous": "原有资料",
    "incoming": "新版资料",
    "targetName": "操作对象",
    "opening": "正在准备多个并行副本，需要一点时间，不要重复提交。",
    "refreshHint": "刷新就能重新读取成员进展和消息。",
    "taskUncertain": "提交结果还不确定。先检查状态，刷新后再决定要不要重试。",
    "stepLabel": "工作【编号】",
    "duplicate": "并行副本名称重复，换一个。",
    "fileLimit": "每次从一个并行副本最多收 100 个文件。",
    "onlyDone": "只有已完成的并行副本才能收文件。",
    "setupFailed": "项目已创建，但初始化失败。打开检查后再派任务。",
    "truncated": "只显示了部分搜索结果，缩小范围再搜。",
    "noTarget": "这条待办的对象还不明确，不能同意，你可以拒绝。",
    "laneChoice": "并行副本",
    "reuseWarning": "复用流程时，对照当前客户资料检查内容是否合适。",
    "timerSchedule": "定时计划",
    "newDraft": "新建并行副本",
    "uncertainHint": "不确定并行副本有没有收到这项工作，核对消息后再处理。",
    "clearFilter": "清空筛选",
    "allFailed": "所有并行副本都没启动，先检查磁盘空间和项目状态。",
    "shareTitle": "跨项目搜索共享",
    "shareHint": "同意后，只把列出的原文片段共享给【项目】。拒绝后不会共享任何内容。",
    "keyword": "搜索词",
    "source": "来源项目",
    "noShare": "没有匹配的原文片段可共享。",
    "redacted": "原文片段不完整或可能含密钥，已隐藏，不能批准共享。",
    "share": "只共享列出的原文",
    "lanes": "并行副本",
    "startGroup": "新建并行组",
    "parallelHint": "一次可开 1 到 3 个副本，各有独立文件、成员和聊天，互不干扰。",
    "slot": "第【序号】个副本",
    "addSlot": "添加副本",
    "removeSlot": "移除副本",
    "includeInputs": "复制素材和时间线",
    "runBatch": "启动【数量】个副本",
    "fillPairs": "每个副本都要填写名称和要求。",
    "noLanes": "还没有并行副本，可新建一组试不同方向。",
    "preparing": "准备中",
    "working": "工作中",
    "waiting": "待回答",
    "done": "已完成",
    "failed": "失败",
    "idle": "空闲",
    "uncertain": "送达不明",
    "inspect": "查看副本",
    "chat": "聊天",
    "files": "变更文件",
    "noMessages": "还没有消息。",
    "noFiles": "还没有新增或改动的文件。",
    "speak": "补充要求，例如：片头缩短到 5 秒",
    "send": "发送",
    "answer": "回答提问",
    "stop": "停止副本",
    "stopCheck": "确定停止这个副本？正在进行的工作会中断。",
    "collectHint": "选中的文件会另存到主项目成品目录下的新文件夹，原稿会保留。",
    "collect": "收进【数量】个文件",
    "collected": "选中的文件已放进【目录】。",
    "chooseFiles": "勾选要收进主项目的文件。",
    "partialStart": "部分副本没启动成功。请先看各自状态，不要整组重发。",
    "unknownResult": "这次操作结果不明，请先刷新核实状态再决定。",
    "manager": "项目管理",
    "create": "新建项目",
    "projectName": "项目名称",
    "created": "已新建【项目】，当前项目不变。",
    "target": "目标项目",
    "dispatch": "发任务或传话",
    "task": "空闲再启动",
    "tell": "给Viola传话",
    "dispatchHint": "在总览可以把内容发给其他项目的Viola，不用切换项目。任务等空闲时执行，不保证立即送达。",
    "dispatchText": "写下要发给目标项目的任务或传话内容",
    "dispatched": "请求已交给【项目】。",
    "missingTarget": "当前没有可用的目标项目，请先新建一个。",
    "openProject": "打开项目",
    "inbox": "待办箱",
    "caughtUp": "当前没有待办。",
    "question": "项目提问",
    "laneQuestion": "副本提问",
    "timer": "待批定时",
    "proposal": "AI 提议",
    "retry": "待确认重发",
    "request": "成员请求",
    "allow": "同意",
    "reject": "拒绝",
    "remove": "移除",
    "retrySend": "确认重发",
    "retryCheck": "这条内容可能已经送达。请先核对对方是否收到，再确认要不要重发。",
    "reviewHint": "同意前请先核对来源项目和具体内容。",
    "replyBox": "写下你的回答",
    "resolved": "这条待办已处理。",
    "stale": "这条待办的状态已变化，请刷新后再操作。",
    "showAll": "全部类型",
    "flows": "复用流程",
    "jobs": "成功任务",
    "noJobs": "还没有可提炼的成功任务记录。",
    "draft": "生成草稿",
    "flowHint": "从记录提炼可编辑的要求，下次交给当前项目排队，不能保证和上次完全一致。",
    "flowName": "流程名称",
    "flowText": "流程要求",
    "steps": "执行顺序",
    "flowSave": "存为流程",
    "flowRun": "加入队列",
    "extra": "本次附加要求，例如：改用竖屏比例",
    "noFlows": "还没有保存的流程，可从成功任务里提炼。",
    "flowRemove": "删除流程",
    "removeCheck": "确定删除这个流程？删除后不能恢复。",
    "needProject": "请先打开一个项目，再把流程加入队列。",
    "search": "搜索",
    "query": "搜关键词，例如：片头字幕",
    "anyProject": "全部项目",
    "anyClient": "全部客户",
    "searchHint": "只搜索当前可打开的项目，选中结果可回到对应项目。",
    "noHits": "没有找到匹配结果，换个关键词或放宽筛选试试。",
    "hits": "找到【数量】条匹配",
    "clients": "客户资料",
    "client": "客户",
    "noClient": "不关联客户",
    "clientHint": "每位客户单独保存，关联后本项目会读取。修改共用资料会影响该客户的其他关联项目。",
    "newClient": "新增客户",
    "clientName": "客户名称",
    "clientText": "偏好与要求",
    "clientSave": "保存资料",
    "bind": "关联本项目",
    "unbind": "取消关联",
    "bound": "当前项目已关联【客户】。",
    "unbound": "已取消当前项目的客户关联。",
    "noClients": "还没有客户资料，添加后可保存长期偏好和要求。",
    "currentClient": "当前客户",
    "clientEdit": "编辑资料",
    "back": "返回",
    "saved": "已保存",
    "emptyText": "内容不能为空。",
    "sensitive": "检测到疑似密钥，内容未发送。不要在任务、搜索、记忆或流程里填密钥，请改用凭据专用卡。",
    "readError": "读取失败，请刷新。",
    "writeError": "操作没成功，请检查内容后再试。",
    "storage": "每个副本都会复制可带入的普通素材、文本和时间线，副本越多越占磁盘空间。不勾选会从空白开始。",
    "laneTitle": "副本名称",
    "laneTask": "工作要求",
    "received": "已收文件",
    "reviewFiles": "查看选中文件",
    "notReady": "副本正在复制或工作中，暂时不能收文件。",
    "unknownFile": "文件名可能包含密钥，已隐藏，不能选。"
  };

  const paths={
    lanes:'M3 4h5v5H3zM3 15h5v5H3zM16 9h5v6h-5zM8 6h2q2 0 2 2v8q0 2-2 2H8M12 12h4',
    inbox:'M3 12l3-8h12l3 8v7H3zM3 12h5l2 3h4l2-3h5',
    manager:'M3 6h7l2 2h9v12H3zM5 3h7l2 2h5M9 14h6M12 11v6',
    flows:'M6 8a3 3 0 1 1 0-6 3 3 0 1 1 0 6M18 22a3 3 0 1 1 0-6 3 3 0 1 1 0 6M9 5h8a3.5 3.5 0 1 1 0 7H7a3.5 3.5 0 1 0 0 7h8',
    clients:'M4 4h16v16H4zM2 8h3M2 16h3M15 10a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M8 17q4-6 9 0',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6',
    send:'M3 4l18 8-18 8 3-8zM6 12h15',
    files:'M5 3h9l5 5v13H5zM14 3v6h5M8 13h8M8 17h5',
    stop:'M6 6h12v12H6z',back:'M20 12H4m6-6-6 6 6 6'
  };
  const actions=(...nodes)=>box('su-actions',...nodes);
  const meta=s=>el('span','su-meta',s);
  const line=s=>el('div','sd-copy',safe(s));
  const amount=(key,n)=>format(D[key],{数量:n});
  const idKey=(...args)=>JSON.stringify(args);
  const label=s=>safe(s)||T.unknown;
  const speaker=s=>s==='viola'?D.viola:s==='owner'?D.owner:s==='system'?D.system:safe(s)||D.helper;
  const primary=(text,fn,glyph)=>btn(text,fn,glyph,'primary');
  const back=fn=>btn(D.back,fn,'back','su-link');
  function choose(labels,selected,change) {
    const root=box('su-mode');
    for (const key of labels) {
      const b=btn(D[key],()=>change(key),null,'sd-'+key);
      b.setAttribute('aria-pressed',String(key===selected));root.append(b);
    }
    return root;
  }
  function options(label,empty,rows,id) {
    // 选择框只暴露序号。提交时从原始数组取对应的 id，保留类型。
    const node=select(label,[['',empty],...rows.map((r,i)=>[i,safe(r.name)||T.unknown])]);
    const index=rows.findIndex(r=>r.id===id);
    node.value=index<0?'':String(index);
    return node;
  }
  async function call(action,values={}) {
    const r=await api.studio('desk',{action,...values});
    if (!r?.ok) {const e=Error();e.code=action==='start'&&r?.lanes?.length?'allFailed':r?.code;throw e;}
    return r;
  }
  // 所有草稿、选中项与临时确认都只保存在这一扇项目窗口。关窗、切项目后不再复用。
  function state(v) {
    return v.desk ||= {drafts:new Map(),picks:new Map(),slots:[0,1,2],seq:3,copy:true};
  }
  function editor(v,key,placeholder,multi=false,initial='',limit=4000) {
    const drafts=state(v).drafts, node=named(el(multi?'textarea':'input','su-input'),placeholder);
    node.placeholder=placeholder;node.autocomplete='off';node.maxLength=limit;node.spellcheck=false;
    node.value=drafts.get(key)??safe(initial);
    node.oninput=()=>{
      if (sensitive(node.value)) {
        node.value='';drafts.delete(key);notice(v,D.sensitive,true);
      } else drafts.set(key,node.value);
    };
    return node;
  }
  function checked(v,nodes,error=D.emptyText,allowEmpty=false) {
    for (const node of nodes) {
      if (sensitive(node.value)) {node.oninput();node.focus();return false;}
      if (!allowEmpty&&!node.value.trim()) {notice(v,error,true);node.focus();return false;}
    }
    return true;
  }
  function save(v,action,data,finish) {
    return write(v,async()=>{
      if(action==='start'&&data.tasks.length>1)notice(v,D.opening);
      try {return await call(action,data);}
      catch (e) {
        if(e?.code==='allFailed')return {error:D.allFailed};
        if(e?.code==='busy'&&action==='collect')return {error:D.onlyDone};
        if (['stale','changed','gone'].includes(e?.code)) return {error:D.stale};
        if (!e?.code||['uncertain','timeout'].includes(e.code)) return {error:D.taskUncertain};
        return {error:D.writeError};
      }
    },r=>{
      if (r.error) {notice(v,r.error,true);return;}
      return finish(r);
    },D.unknownResult);
  }
  function branchingArt(){
    const ns='http://www.w3.org/2000/svg';
    const svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 248 128');svg.setAttribute('aria-hidden','true');
    svg.setAttribute('class','sd-art');
    function stroke(d,cls){
      const p=document.createElementNS(ns,'path');
      p.setAttribute('d',d);p.setAttribute('class',cls);svg.append(p);
    }
    stroke('M74 64H142 M100 64Q112 64 112 52V32Q112 20 124 20H142 M100 64Q112 64 112 76V96Q112 108 124 108H142','sd-trunk');
    stroke('M14 42h54q6 0 6 6v32q0 6-6 6H14q-6 0-6-6V48q0-6 6-6Z','sd-paper');
    stroke('M36 54l17 10-17 10Z','sd-solid');
    for(const y of [20,64,108]){
      stroke('M149 '+(y-14)+'h86q5 0 5 5v18q0 5-5 5h-86q-5 0-5-5v-18q0-5 5-5Z','sd-paper');
      stroke('M155 '+(y+5)+'v-10h14v10Z M180 '+(y-3)+'h39m-39 7h22','sd-detail');
    }
    stroke('M177 26h15 M177 70h32 M177 114h48','sd-progress');
    return svg;
  }
  function batch(v) {
    const {ui:labels,batch:copy}=window.CreatorFeatureCopy;
    const steps=box('sd-steps');
    for(const [i,key] of ['start','view','take'].entries()){
      const step=box('sd-step',el('b','',String(i+1)),title(copy[key+'Title']),hint(copy[key+'Hint']));
      steps.append(step);
    }
    const s=state(v),cards=box('sd-grid'), root=box('su-list sd-batch',steps,hint(copy.viola),cards);
    function sampleField(label,node,help){
      const wrap=field(label,node);
      node.title=help;
      wrap.querySelector('span').append(el('small','sd-example',labels.example));
      return wrap;
    }
    const add=btn(D.addSlot,()=>{if(s.slots.length<3){s.slots.push(s.seq++);draw();cards.lastChild.querySelector('input').focus();}},'add');
    const check=el('input');check.type='checkbox';check.checked=s.copy;
    check.onchange=()=>{s.copy=check.checked;};
    const source=el('label','sd-check');source.append(check,el('span','',D.includeInputs));
    const run=primary('',()=>{
      const inputs=[...cards.querySelectorAll('input,textarea')];
      if (!checked(v,inputs,D.fillPairs)) return;
      const tasks=[...cards.children].map(card=>({
        name:card.querySelector('input').value.trim(),text:card.querySelector('textarea').value.trim()
      }));
      if(new Set(tasks.map(t=>t.name.toLowerCase())).size!==tasks.length){notice(v,D.duplicate,true);return;}
      save(v,'start',check.checked?{tasks}:{tasks,inputs:[]},r=>{
        const lanes=r.lanes||[];
        const failed=lanes.length!==tasks.length||lanes.some(l=>['failed','uncertain'].includes(l.status));
        for (const i of s.slots) for (const key of ['name','text']) s.drafts.delete(idKey(key,i));
        s.slots=[0,1,2];s.seq=3;
        s.failed=lanes.filter(l=>!l.id);
        return render(v,'lanes',{id:lanes.find(l=>l.id)?.id,message:failed?D.partialStart:''});
      });
    },'lanes');
    run.append(el('span'));
    function draw(){
      cards.replaceChildren();
      for (const [pos,i] of s.slots.entries()){
        const remove=btn('',()=>{
          if(s.slots.length===1)return;
          s.slots.splice(pos,1);s.drafts.delete(idKey('name',i));s.drafts.delete(idKey('text',i));draw();
        },'close','su-tool');
        named(remove,D.removeSlot);remove.title=D.removeSlot;remove.hidden=s.slots.length===1;
        const name=editor(v,idKey('name',i),copy['name'+(pos+1)],false,'',60);
        const text=editor(v,idKey('text',i),copy['task'+(pos+1)],true);
        named(name,D.laneTitle);named(text,D.laneTask);
        cards.append(box('su-record sd-slot',box('sd-split',title(format(D.slot,{序号:pos+1})),remove),
          sampleField(D.laneTitle,name,labels.namePlaceholder),sampleField(D.laneTask,text,labels.taskPlaceholder)));
      }
      run.lastChild.textContent=amount('runBatch',s.slots.length);add.hidden=s.slots.length===3;
    }
    draw();
    root.append(box('sd-source',source,hint(D.storage)),actions(add,btn(T.cancel,()=>render(v,'lanes')),run));
    return root;
  }
  const statusName=l=>['preparing','working','waiting','done','failed','idle','uncertain'].includes(l.status)?D[l.status]:T.unknownStatus;
  const running=l=>['working','waiting','preparing'].includes(l.status);
  function laneCard(l,selected,openLane,b=btn('',openLane,null,'sd-lane')) {
    b.replaceChildren();
    b.setAttribute('aria-pressed',String(selected));b.dataset.status=l.status;
    const name=el('strong','',label(l.name));name.title=name.textContent;
    const tag=el('span','sd-status',statusName(l));
    if (l.questions) tag.append(el('b','',l.questions));
    b.append(box('sd-split',name,tag),el('span','sd-preview',safe(l.last)||safe(l.text)));
    if(l.collected?.length)b.append(meta(D.received));
    named(b,[D.inspect,name.textContent,tag.textContent].join(' '));
    return b;
  }
  async function lanes(v,valid,o) {
    if(o.newGroup) return batch(v);
    v.refresh.title=D.refreshHint;
    const {lanes:rows}=await call('lanes');
    if(!valid())return;
    const launch=primary(D.startGroup,()=>render(v,'lanes',{newGroup:true}),'add');
    const root=box('su-list sd-lanes',box('sd-split',hint(D.parallelHint),launch));
    if(!rows.length) return box('sd-intro',branchingArt(),title(D.noLanes),hint(D.parallelHint),launch);
    if(o.id!=null&&!rows.some(x=>x.id===o.id))return box('su-list',back(()=>render(v,'lanes')),blank(D.stale));
    const l=rows.find(x=>x.id===o.id)||rows[0], id=l.id;
    o.id=id;
    const rail=named(box('sd-lane-rail'),D.laneChoice);
    for(const failed of state(v).failed||[]){
      const card=laneCard(failed,false,null);card.disabled=true;rail.append(card);
    }
    const cards=new Map(), section=o.section||'chat';
    for(const row of rows){
      const b=laneCard(row,row===l,()=>render(v,'lanes',{id:row.id,section}));
      cards.set(row.id,b);rail.append(b);
    }
    root.append(rail);
    let data;
    try {data=await call('lane',{id});}
    catch {root.append(blank(D.readError));return root;}
    if(!valid())return;
    if(data.lane?.id!==id){root.append(blank(D.stale));return root;}
    // 复制和执行期间只轮询轻量的状态列表。选中副本有变化时才重读可能很大的文件清单。
    const detail=box('su-list sd-detail');
    function present(result){
      const lane=result.lane;
      const mode=choose(['chat','files'],section,key=>render(v,'lanes',{id,section:key}));
      mode.lastChild.append(el('b','',result.files.length));
      const top=box('sd-split',title(label(lane.name)),mode);
      if(running(lane)){
        const stop=btn(D.stop,()=>confirmRow(stop,D.stopCheck,()=>save(v,'stop',{id},()=>render(v,'lanes',{id,section}))),'stop','sd-stop');
        top.append(stop);
      }
      const stream=detail.querySelector('.sd-stream');
      const from=stream&&stream.scrollHeight-stream.scrollTop>stream.clientHeight+12?stream.scrollTop:null;
      detail.replaceChildren();
      if(lane.status==='uncertain')detail.append(hint(D.uncertainHint));
      detail.append(top,section==='chat'?chat(v,result):files(v,result));
      const next=detail.querySelector('.sd-stream');
      if(next)next.scrollTop=from??next.scrollHeight;
      laneCard(lane,true,null,cards.get(id));
    }
    root.append(detail);
    present(data);
    const signature=row=>JSON.stringify([row.status,row.questions,row.last,row.collected]);
    let shown=signature(data.lane);
    function editing(){
      const review=detail.querySelector('.sd-review');
      return document.hidden||v.body.inert||detail.querySelector('.su-confirm')||(review&&!review.hidden)||
        document.activeElement?.tagName==='TEXTAREA'&&detail.contains(document.activeElement);
    }
    async function refresh(){
      if(!valid())return;
      let again=true;
      try {
        if(document.hidden||v.body.inert)return;
        const {lanes:recent}=await call('lanes');
        if(!valid()||v.body.inert)return;
        for(const row of recent){
          const card=cards.get(row.id);
          if(card)laneCard(row,row.id===id,null,card);
        }
        const current=recent.find(r=>r.id===id);
        if(!current){detail.replaceChildren(blank(D.stale));again=false;return;}
        if(signature(current)!==shown){
          // 确认、输入和切页优先于后台读回，不能替用户提交、换掉选区或者中断输入法。
          if(editing())return;
          const result=await call('lane',{id});
          if(!valid()||editing()||result.lane?.id!==id)return;
          present(result);
          shown=signature(result.lane);
        }
        again=recent.some(running)||signature(current)!==shown;
      }catch{ /* 一次读取失败保留人正在看的内容。 */ }
      finally{if(again&&valid())v.timer=setTimeout(refresh,5000);}
    }
    if(rows.some(running)||running(data.lane))v.timer=setTimeout(refresh,5000);
    return root;
  }
  function chat(v,{lane,messages,questions}) {
    const id=lane.id, stream=box('sd-stream');
    if(!messages.length)stream.append(hint(D.noMessages));
    for(const m of messages) stream.append(box('sd-message',meta(speaker(m.sender)),line(m.text)));
    const root=box('sd-chat',stream);
    function compose(q) {
      const key=idKey('chat',id,q?.id);
      const text=editor(v,key,q?D.replyBox:D.speak,true);
      const send=primary(q?D.answer:D.send,()=>{
        if(!checked(v,[text]))return;
        const data={id,text:text.value.trim()};
        if(q)data.question=q.id;
        save(v,'speak',data,()=>{
          state(v).drafts.delete(key);
          return render(v,'lanes',{id,focus:'.sd-composer textarea'});
        });
      },'send');
      text.onkeydown=e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)&&!e.isComposing){e.preventDefault();send.click();}};
      return box('sd-composer',text,send);
    }
    for(const q of questions) root.append(box('su-record sd-question',meta(speaker(q.sender)),line(q.text),compose(q)));
    root.append(compose());
    return root;
  }
  function files(v,{lane,files:rows}) {
    const id=lane.id,s=state(v);
    const root=box('su-list sd-files',hint(D.collectHint));
    for(const path of lane.collected||[]) if(safe(path))root.append(meta(format(D.collected,{目录:safe(path)})));
    if(!rows.length){root.append(blank(D.noFiles));return root;}
    const locked=lane.status!=='done';
    const selected=s.picks.get(id)||new Set();s.picks.set(id,selected);
    const token=f=>idKey(f.path,f.version);
    const list=box('sd-file-list'),preview=box('su-record sd-review');
    const chosen=()=>rows.filter(f=>safe(f.path)&&selected.has(token(f)));
    const review=btn(D.reviewFiles,()=>{
      const picked=chosen();
      if(!picked.length||picked.length>100||locked)return;
      const payload=picked.map(({path,version})=>({path,version}));
      const send=primary(amount('collect',picked.length),()=>save(v,'collect',{id,files:payload},r=>{
        selected.clear();
        return render(v,'lanes',{id,section:'files',message:format(D.collected,{目录:label(r.path)})});
      }),'approve');
      const cancel=btn(T.cancel,()=>{preview.hidden=true;list.hidden=false;summary.hidden=false;review.focus();});
      preview.replaceChildren(title(label(lane.name)),...picked.map(f=>line(f.path)),actions(cancel,send));
      list.hidden=true;summary.hidden=true;preview.hidden=false;cancel.focus();
    },'files','primary');
    const total=meta(''),summary=actions(total,review);
    function sync(){const n=chosen().length;total.textContent=n>100?D.fileLimit:amount('collect',n);review.disabled=locked||!n||n>100;}
    for(const f of rows) {
      const check=el('input');check.type='checkbox';check.disabled=locked||!safe(f.path);
      check.checked=!check.disabled&&selected.has(token(f));
      check.onchange=()=>{if(check.checked)selected.add(token(f));else selected.delete(token(f));sync();};
      const row=el('label','sd-check');
      row.append(check,line(safe(f.path)||D.unknownFile));
      if(Number.isFinite(f.size))row.append(meta(new Intl.NumberFormat('zh-CN',{style:'unit',unit:'byte',unitDisplay:'narrow'}).format(f.size)));
      list.append(row);
    }
    sync();preview.hidden=true;
    root.append(hint(locked?D.onlyDone:D.chooseFiles),list,summary,preview);
    return root;
  }

  async function manager(v,valid,o) {
    const {projects,clients=[]}=await call('manager');
    if(!valid())return;
    const section=o.create?'create':'dispatch';
    const root=box('su-list sd-form',choose(['dispatch','create'],section,k=>render(v,'manager',{create:k==='create'})));
    if(o.create){
      const name=editor(v,'project',D.projectName,false,'',60);
      const client=options(D.client,D.noClient,clients,o.client);
      client.onchange=()=>{o.client=clients[client.value]?.id;};
      const submit=primary(D.create,()=>{
        if(!checked(v,[name]))return;
        const data={name:name.value.trim()};
        if(client.value!=='')data.client=clients[client.value].id;
        save(v,'create',data,r=>{
          state(v).drafts.delete('project');
          return render(v,'manager',{target:r.project.id,created:true,
            message:r.setupFailed?D.setupFailed:format(D.created,{项目:label(r.project.name)})});
        });
      },'add');
      root.append(field(D.projectName,name),field(D.client,client),actions(submit));
      return root;
    }
    if(!projects.length){root.append(blank(D.missingTarget));return root;}
    const requested=projects.find(p=>o.target!=null?p.id===o.target:p.folder===o.folder);
    const dest=requested||(!o.target&&!o.folder?projects.find(p=>!p.current)||projects[0]:null);
    const picker=options(D.target,D.target,projects,dest?.id);
    picker.onchange=()=>{
      if(picker.value==='')return;
      render(v,'manager',{target:projects[picker.value].id,mode:o.mode});
    };
    picker.children[0].disabled=true;
    root.append(field(D.target,picker));
    if(!dest){root.append(blank(D.stale));return root;}
    o.target=dest.id;
    const mode=o.mode||'task',key=idKey('dispatch',dest.id,mode);
    const tabs=choose(['task','tell'],mode,mode=>render(v,'manager',{target:dest.id,mode}));
    const body=editor(v,key,D.dispatchText,true);
    const client=clients.find(c=>c.id===dest.client);
    const recipient=box('sd-recipient',icon('manager'),title(label(dest.name)));
    if(client)recipient.append(meta(label(client.name)));
    if(dest.current)recipient.append(meta(T.currentProject));
    const send=primary(D.send,()=>{
      if(!checked(v,[body]))return;
      save(v,'dispatch',{target:dest.id,mode,text:body.value.trim()},()=>{
        state(v).drafts.delete(key);body.value='';
        notice(v,format(D.dispatched,{项目:label(dest.name)}));
      });
    },'send');
    root.append(recipient,tabs,hint(D.dispatchHint),body,
      actions(btn(D.openProject,()=>goProject(v,dest.folder),'enter','su-link'),send));
    return root;
  }
  function shareDetails(row,item) {
    const d=item.detail, hits=d.hits, keyword=d.text||item.text;
    const valid=!!safe(item.project)&&!!safe(keyword)&&Array.isArray(hits)&&hits.length<=10&&
      hits.every(h=>safe(h?.project)&&safe(h.text)&&(!h.sender||safe(h.sender)));
    if(!valid){row.append(hint(D.redacted));return false;}
    row.append(title(D.shareTitle),box('sd-split',meta(D.keyword),line(keyword)));
    if(!hits.length)row.append(hint(D.noShare));
    for(const hit of hits) {
      const origin=box('sd-origin',meta(D.source),title(safe(hit.project)),meta(speaker(hit.sender)));
      row.append(box('sd-excerpt',origin,line(hit.text)));
    }
    row.append(hint(format(D.shareHint,{项目:safe(item.project)})));
    return true;
  }
  function details(row,item) {
    if(item.detail?.action==='search')return shareDetails(row,item);
    const d=item.detail||{};
    const names={start:D.startGroup,collect:D.collectTitle,speak:D.speakTitle,dispatch:D.dispatch,create:D.create,
      clientSave:D.clientSave,flowSave:D.flowSave,flowRun:D.flowRun,watch:T.watch,key:T.key,queue:T.queue};
    const action=Object.hasOwn(names,d.action)?names[d.action]:null;
    const parent=box('sd-proposal');
    let known=!['request','proposal'].includes(item.kind)||!!action;
    function show(value){
      if(!value)return;
      if(!safe(value)){known=false;return;}
      parent.append(line(value));
    }
    if(action)parent.append(title(action));
    if(!safe(item.project))known=false;
    if(d.mode==='task'||d.mode==='tell')parent.append(meta(D[d.mode]));
    if(d.schedule){parent.append(meta(D.timerSchedule));show(d.schedule);}
    const targeted=['speak','collect','dispatch','flowRun'].includes(d.action)||(d.action==='clientSave'&&d.id);
    if(targeted&&!safe(d.targetName))known=false;
    if(d.action==='flowRun'&&!safe(d.flowText))known=false;
    if(d.targetName){parent.append(meta(D.targetName));show(d.targetName);}
    if(d.previous){parent.append(meta(D.previous));show(d.previous);parent.append(meta(D.incoming));}
    for(const str of [d.name,d.flowText,item.dir||d.dir,item.text])show(str);
    if(d.text!==item.text)show(d.text);
    if(d.action==='clientSave'&&d.id&&!safe(d.previous))known=false;
    for(const task of d.tasks||[]) {show(task.name);show(task.text);}
    for(const f of d.files||[])show(f.path);
    if(!known)parent.append(hint(D.noTarget));
    row.append(parent);
    return known;
  }
  async function inbox(v,valid,o) {
    const {items}=await call('inbox');
    if(!valid())return;
    if(!items.length)return blank(D.caughtUp);
    const kinds=['question','laneQuestion','retry','timer','proposal','request'];
    const filters=box('su-filters'),list=box('su-list');
    const groups=['showAll',...kinds.filter(k=>items.some(x=>x.kind===k))];
    const selected=groups.includes(o.kind)?o.kind:'showAll';
    for(const k of groups) {
      const filter=btn(D[k],()=>render(v,'inbox',{kind:k}),null,'su-filter');
      filter.setAttribute('aria-pressed',String(selected===k));
      filter.append(el('b','',items.filter(x=>k==='showAll'||x.kind===k).length));
      filters.append(filter);
    }
    for(const item of items.filter(x=>kinds.includes(x.kind)&&(selected==='showAll'||x.kind===selected))) {
      const {kind,id}=item,key=idKey('inbox',id);
      const row=box('su-record sd-inbox-item',box('sd-split',title(label(item.project)),meta(D[kind])));
      if(item.name||item.sender)row.append(meta([safe(item.name),speaker(item.sender)].filter(Boolean).join(' · ')));
      const known=details(row,item);
      const resolve=(yes,text)=>save(v,'resolve',{id,yes,...(text?{text}:{})},r=>{
        state(v).drafts.delete(key);
        if(r.openKey) return goProject(v,r.folder,'key');
        const partial=r.lanes?.some(l=>l.status==='failed'||l.status==='uncertain');
        return render(v,'inbox',{kind:selected,message:partial?D.partialStart:D.resolved});
      });
      if(kind==='question'||kind==='laneQuestion'){
        const reply=editor(v,key,D.replyBox,true,'',16000);
        const answer=primary(D.answer,()=>{if(checked(v,[reply]))resolve(true,reply.value.trim());},'send');
        answer.disabled=!known;
        row.append(box('sd-composer',reply,answer));
      }else{
        const retry=kind==='retry';
        const share=item.detail?.action==='search';
        const confirm=share?format(D.shareHint,{项目:label(item.project)}):retry?D.retryCheck:D.reviewHint;
        const yes=primary(share?D.share:retry?D.retrySend:D.allow,()=>confirmRow(buttons,confirm,()=>resolve(true)),'approve');
        yes.disabled=!known;
        const buttons=actions(btn(retry?D.remove:D.reject,()=>resolve(false)),yes);
        row.append(buttons);
      }
      list.append(row);
    }
    return box('su-list',filters,list);
  }

  async function flows(v,valid,o) {
    const root=box('su-list',hint(D.flowHint));
    const project=v.project;
    if(o.job!=null) {
      const data=await call('flowDraft',{job:o.job});
      if(!valid())return;
      const key=idKey('flow',o.job);
      const name=editor(v,key+'n',D.flowName,false,data.name,80);
      const text=editor(v,key+'t',D.flowText,true,data.text,8000);
      const steps=el('ol','sd-steps');
      for(const step of data.steps||[])steps.append(el('li','',label(step)));
      const submit=primary(D.flowSave,()=>{
        if(!checked(v,[name,text]))return;
        save(v,'flowSave',{job:data.job,name:name.value.trim(),text:text.value.trim()},()=>{
          state(v).drafts.delete(key+'n');state(v).drafts.delete(key+'t');
          return render(v,'flows',{message:D.saved});
        });
      },'approve');
      root.append(back(()=>render(v,'flows',{jobs:true})),field(D.flowName,name),field(D.flowText,text));
      if(steps.childElementCount)root.append(title(D.steps),steps);
      root.append(actions(submit));return root;
    }
    if(project) root.append(choose(['flows','jobs'],o.jobs?'jobs':'flows',k=>render(v,'flows',{jobs:k==='jobs'})));
    if(o.jobs){
      const {jobs}=await call('jobs');
      if(!jobs.length)root.append(blank(D.noJobs));
      for(const j of jobs)root.append(box('su-record',meta([speaker(j.seat),format(D.stepLabel,{编号:j.job})].join(' · ')),line(j.task),
        actions(btn(D.draft,()=>render(v,'flows',{job:j.job}),'flows'))));
      return root;
    }
    const {flows:rows}=await call('flows');
    if(!rows.length)root.append(blank(D.noFlows));
    if(!project)root.append(hint(D.needProject));
    for(const f of rows){
      const name=label(f.name),row=box('su-record',title(name),line(f.text));
      if(project){
        const key=idKey('extra',f.id),extra=editor(v,key,D.extra);
        const run=primary(D.flowRun,()=>{
          if(!checked(v,[extra],null,true))return;
          save(v,'flowRun',{id:f.id,text:extra.value.trim()},()=>{
            state(v).drafts.delete(key);extra.value='';notice(v,T.queued);
          });
        },'queueTab');
        run.disabled=!safe(f.text);
        const remove=btn(D.flowRemove,()=>confirmRow(remove,D.removeCheck,
          ()=>save(v,'flowRemove',{id:f.id},()=>render(v,'flows'))));
        row.append(hint(D.reuseWarning),extra,actions(remove,run));
      }
      root.append(row);
    }
    return root;
  }

  async function clients(v,valid,o){
    const {client,clients:rows}=await call('clients');
    if(!valid())return;
    const root=box('su-list',hint(D.clientHint));
    if(o.edit){
      const row=rows.find(c=>c.id===o.id);
      if(o.id&&!row)return blank(D.stale);
      const k=idKey('client',o.id),name=editor(v,k+'n',D.clientName,false,row?.name,80);
      const text=editor(v,k+'t',D.clientText,true,row?.text,8000);
      const drafts=state(v).drafts;
      if(row&&!drafts.has(k+'n')&&!drafts.has(k+'t'))drafts.set(k+'version',row.version);
      const version=drafts.get(k+'version');
      const saveClient=primary(D.clientSave,()=>{
        if(!checked(v,[name,text]))return;
        const data={name:name.value.trim(),text:text.value.trim()};
        if(row){data.id=row.id;data.version=version;}
        save(v,'clientSave',data,()=>{
          drafts.delete(k+'n');drafts.delete(k+'t');drafts.delete(k+'version');
          return render(v,'clients',{message:D.saved});
        });
      },'approve');
      if(row&&version!==row.version){
        root.append(hint(D.stale),hint(row.name),hint(row.text));
        const keep=primary(D.newClient,()=>{
          if(!checked(v,[name,text]))return;
          save(v,'clientSave',{name:name.value.trim(),text:text.value.trim()},()=>{
            drafts.delete(k+'n');drafts.delete(k+'t');drafts.delete(k+'version');
            return render(v,'clients',{message:D.saved});
          });
        });
        root.append(back(()=>render(v,'clients')),field(D.clientName,name),field(D.clientText,text),actions(keep));
      }else root.append(back(()=>render(v,'clients')),field(D.clientName,name),field(D.clientText,text),actions(saveClient));
      return root;
    }
    root.append(actions(primary(D.newClient,()=>render(v,'clients',{edit:true}),'add')));
    if(!rows.length)root.append(blank(D.noClients));
    for(const c of [...rows].sort((a,b)=>Number(b.id===client)-Number(a.id===client))){
      const bound=c.id===client;
      const name=label(c.name),head=box('sd-split',title(name));
      if(bound)head.append(meta(D.currentClient));
      const bind=btn(bound?D.unbind:D.bind,()=>save(v,'bind',{id:bound?'':c.id},()=>{
        return render(v,'clients',{message:bound?D.unbound:format(D.bound,{客户:name})});
      }),bound?null:'approve',bound?'':'primary');
      const change=btn(D.clientEdit,()=>render(v,'clients',{edit:true,id:c.id}));
      if(!safe(c.name)||!safe(c.text))bind.disabled=change.disabled=true;
      root.append(box('su-record'+(bound?' current':''),head,line(c.text),actions(change,bind)));
    }
    return root;
  }
  async function search(v,valid,o) {
    const {projects,clients=[]}=await call('manager');
    if(!valid())return;
    if(o.target&&!projects.some(x=>x.id===o.target)||o.client&&!clients.some(x=>x.id===o.client)){
      return box('su-list',hint(D.stale),btn(D.clearFilter,()=>render(v,'search')));
    }
    const project=options(D.target,D.anyProject,projects,o.target);
    const client=options(D.client,D.anyClient,clients,o.client);
    const query=editor(v,'search',D.query,false,'',120);
    query.type='search';
    const results=box('su-list sd-results');
    let seq=0;
    function reset(){
      seq++;results.replaceChildren();notice(v,'');
      o.client=clients[client.value]?.id;o.target=projects[project.value]?.id;
    }
    project.onchange=client.onchange=reset;
    query.addEventListener('input',()=>{
      if(query.value===state(v).drafts.get('search'))reset();
      else {seq++;results.replaceChildren();}
    });
    const submit=primary(D.search,async()=>{
      if(!valid()||!checked(v,[query]))return;
      const serial=++seq;
      const data={text:query.value.trim()};
      if(project.value!=='')data.target=projects[project.value].id;
      if(client.value!=='')data.client=clients[client.value].id;
      results.replaceChildren(hint(T.loading));
      try {
        const {hits,truncated}=await call('search',data);
        if(!valid()||serial!==seq||query.value.trim()!==data.text)return;
        results.replaceChildren(hits.length?meta(amount('hits',hits.length)):blank(D.noHits));
        if(truncated)results.append(hint(D.truncated));
        for(const hit of hits) {
          const row=btn('',()=>goProject(v,hit.folder,hit.lane?'lanes':null,{id:hit.lane}),null,'sd-result');
          row.append(box('sd-split',title(label(hit.project)),meta(speaker(hit.sender)),icon('enter')),line(hit.text));
          results.append(row);
        }
      } catch {if(valid()&&serial===seq)results.replaceChildren(blank(D.readError));}
    },'search');
    query.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing){e.preventDefault();submit.click();}};
    const clear=btn(D.clearFilter,()=>{project.value=client.value='';reset();query.focus();},null,'su-link');
    return box('su-list',hint(D.searchHint),box('sd-query',query,submit),
      box('sd-filter',field(D.target,project),field(D.client,client),clear),results);
  }
  function boardTools(v) {
    return box('sd-board-tools',btn(D.inbox,()=>render(v,'inbox'),'inbox','su-link'),
      btn(D.search,()=>render(v,'search',{focus:'.sd-query input'}),'search','su-link'),
      btn(D.dispatch,()=>render(v,'manager'),'send'),primary(D.create,()=>render(v,'manager',{create:true}),'add'));
  }
  function sendTo(v,p) {
    const b=btn(D.dispatch,()=>render(v,'manager',{folder:p.folder}),'send','su-link sd-dispatch');
    b.disabled=!!(p.missing||p.down||p.error||!p.folder);
    return b;
  }
  return {D,paths,boardTools,sendTo,panels:{lanes,manager,inbox,flows,clients,search}};
};
