'use strict';
// 只有主进程能把用户看到的项目编号解析成文件夹。每次投递都指定收件桥接，不切换前台。
const {createHash}=require('node:crypto');
const {createProject}=require('./projects.cjs');
const {sensitive}=require('./studio-guard.js'), tally=require('./tally.cjs');   // tally：这里直接叫桥接，不经过它听的那些请求，做成了自己记
const fail=(code='invalid')=>({ok:false,code});
const valid=(s,max=4000)=>typeof s==='string' && !!s.trim() && s.length<=max && !s.includes('\0') && !sensitive(s);
const digest=x=>createHash('sha256').update(JSON.stringify(x)).digest('hex');
const opened=(bridge,folder)=>{
  const e=bridge.pool.entry(folder);
  return e && !e.transport.dead;
};
const local=new Set(['lanes','lane','start','speak','collect','stop','clients','clientSave','bind','jobs','flowDraft','flowSave','flowRun','flowRemove']);
const globalActions=new Set(['manager','create','dispatch','inbox','resolve','search','flows']);

function createDesk({service,bridge,recents,run,closing,notifier,projectsDir,remember,checking=false}) {
  const picking=new Set(), editing=new Set(), made=new Set();
  const py=async(folder,action,fields={})=>{
    const result=await run(folder,'desk',{...fields,action});
    if (!result?.ok) throw Error();
    return result;
  };
  const recent=()=>recents().filter(r=>r.folder && !r.missing).map(({folder,name,state})=>({
    folder,name,state:state && {project:{code:state.project?.code},seats:state.seats?.map(s=>({code:s.code})),
                                 for_owner:state.for_owner?.map(q=>({id:q.id}))}
  }));
  const check=async(folder,id)=>{
    if (closing() || (await py(folder,'identify')).id!==id) throw Error();
  };
  async function ensure(folder,id) {
    if (id) await check(folder,id);
    if (closing()) throw Error();
    if (!opened(bridge,folder)) {
      const r=await bridge.call('select',{folder,rawEvents:false});
      if (r?.folder!==folder) throw Error();
    }
    if (id) await check(folder,id);
  }
  async function manager(folder) {
    const {projects,clients}=await py(folder,'manager',{recents:recent()});
    const {projects:states}=await service.board();
    for (const row of projects) {
      const r=states.find(p=>p.folder===row.folder);
      row.open=!!opened(bridge,row.folder);
      row.queued=r?.queued || 0;
      if (row.open) {
        try {
          const st=await bridge.call('state',{folder:row.folder});
          if (st) {
            row.code=st.project.code;
            row.questions=st.for_owner?.length||0;
            row.active=st.seats.filter(s=>!['idle','waiting'].includes(s.code)).length;
          }
        } catch { row.code='unknown'; }
      }
    }
    return {ok:true,projects,clients};
  }
  async function create(o) {
    if (!valid(o.name,60) || !projectsDir || !remember) return fail();
    if (o.client && !(await py(null,'manager',{recents:recent()})).clients.some(c=>c.id===o.client)) return fail();
    const built=await createProject({name:o.name,root:projectsDir(),made,
      select:folder=>bridge.call('select',{folder,rawEvents:false}),
      setup:(name,folder)=>bridge.call('setup',{folder,name}),
      open:async folder=>{
        const snap=await bridge.call('snapshot',{folder,legacy:false});
        if (!snap || snap.folder!==folder) throw Error();
        return snap;
      }});
    if (!built.value) return fail('create');
    const snap=built.value; tally.started();
    remember(snap);
    if (o.client) await py(snap.folder,'bind',{id:o.client});
    const {projects}=await manager(null);
    const project=projects.find(p=>p.folder===snap.folder);
    return project ? {ok:true,project,setupFailed:!!snap.setupError} : fail('create');
  }
  async function dispatch(folder,o) {
    if (!valid(o.text) || !['task','tell'].includes(o.mode)) return fail();
    const projects=(await py(folder,'manager',{recents:recent()})).projects;
    const p=projects.find(x=>x.id===o.target);
    if (!p) return fail('stale');
    await ensure(p.folder,p.id);
    if (o.mode==='task') {
      return service.action(p.folder,'enqueue',{text:o.text,to:'viola'});
    }
    const result=await bridge.call('tell',{folder:p.folder,text:o.text,to:'viola'}); tally.say(result);
    return receipt(result);
  }
  function receipt(result) {
    if (result?.submitted && ['started','handed'].includes(result.status)) return {ok:true,status:result.status};
    return {...fail(['blocked','cancelled'].includes(result?.status)?'rejected':'uncertain'),status:result?.status,run:result?.run};
  }
  async function send(folder,text,question) {
    if (!valid(text,16000)) return fail();
    if (question!==undefined) {
      const st=await bridge.call('state',{folder});
      const q=st?.for_owner?.find(q=>q.id===question.id && q.sender===question.sender && q.text===question.text);
      if (!q) return fail('stale');
      const result=await bridge.call('answer',{folder,question:q.id,to:q.sender,text}); tally.answer(result);
      return receipt(result);
    }
    const result=await bridge.call('ask',{folder,to:'viola',text}); tally.say(result);
    return receipt(result);
  }
  async function start(folder,o) {
    const {tasks,inputs}=o;
    if (!Array.isArray(tasks) || !tasks.length || tasks.length>3 || tasks.some(t=>!valid(t?.name,60)||!valid(t.text)) ||
        new Set(tasks.map(t=>t.name.trim().toLowerCase())).size!==tasks.length) return fail();
    const expected=(await py(folder,'identify')).id;
    const {fingerprint}=await py(folder,'plan',{expected,tasks,inputs});
    const lanes=await Promise.all(tasks.map(async task=>{
      let row={name:task.name,text:task.text,questions:0,collected:[],status:'failed',last:''};
      try {
        const l=await py(folder,'prepare',{task,inputs,expected,fingerprint});
        row.id=l.id;
        row.status='uncertain';
        await ensure(l.folder,l.identity);
        await check(folder,expected);
        const sent=await send(l.folder,l.text);
        if (sent.ok) row.status='working';
      } catch { /* 每份草稿单独保留。交付不明的那份由人核实，不重发。 */ }
      return row;
    }));
    return {ok:lanes.some(r=>!!r.id),lanes};
  }
  async function refreshLane(r) {
    if (opened(bridge,r.folder) && (await bridge.call('busy',{folder:r.folder})).busy && !r.questions.length)
      r.lane.status='working';
    return r.lane;
  }
  async function laneAction(folder,o) {
    const {action,id}=o;
    if (action==='lanes') {
      const {rows}=await py(folder,'lanes');
      return {ok:true,lanes:await Promise.all(rows.map(refreshLane))};
    }
    const address=await py(folder,action==='lane'?'lane':'address',{id});
    const lane=await refreshLane(address);
    const target=address.folder;
    if (action==='lane') return {ok:true,lane,files:address.files,messages:address.messages,questions:address.questions};
    if (editing.has(id)) return fail('busy');
    editing.add(id);
    try {
      if (action==='collect') {
        if (lane.status!=='done') return fail('busy');
        return await py(folder,'collect',{id,files:o.files});
      }
      await ensure(target,address.identity);
      if (action==='stop') {
        await bridge.call('cancel',{folder:target,seat:''}); tally.count('act.stop');
        return {ok:true};
      }
      const q=o.question===undefined?undefined:address.questions.find(q=>q.id===o.question);
      if (o.question!==undefined && !q) return fail('stale');
      return await send(target,o.text,q);
    } finally { editing.delete(id); }
  }
  async function inbox(interactive=true) {
    const {projects,items}=await py(null,'pending',{recents:recent(),interactive});
    const map=new Map(projects.map(p=>[p.id,p]));
    for (const p of projects) {
      try {
        const listing=await service.action(p.folder,'list');
        for (const q of listing.requests)
          items.push({target:p.id,project:p.name,kind:'proposal',sender:'viola',text:q.text,dir:q.dir,
            proposal:q.kind,ref:q.id,detail:{action:q.kind,text:q.text,dir:q.dir}});
        for (const q of listing.queue) if (q.status==='retry')
          items.push({target:p.id,project:p.name,kind:'retry',sender:q.to,text:q.text,ref:q.id});
      } catch { /* 某个项目当前不可读，其他项目仍可处理。 */ }
    }
    for (const item of items) {
      if (item.kind==='request' && item.detail.action==='dispatch')
        item.detail={...item.detail,targetName:map.get(item.detail.target)?.name||''};
      item.id=digest(item);
    }
    return {ok:true,items,projects};
  }
  async function resolve(o) {
    if (typeof o.id!=='string' || picking.has(o.id) || typeof o.yes!=='boolean') return fail('stale');
    picking.add(o.id);
    try {
      const {items,projects}=await inbox();
      const item=items.find(i=>i.id===o.id);
      if (!item) return fail('stale');
      const p=projects.find(r=>r.id===item.target);
      if (!p) return fail('stale');
      const folder=p.folder;
      await check(folder,p.id);
      if (item.kind==='request') {
        const preview={...item.detail};
        if (preview.action==='dispatch') delete preview.targetName;
        if (preview.action==='search') delete preview.hits;
        const {detail,receipt}=await py(folder,'claim',{marker:item.marker,expected:p.id,preview});
        let state='uncertain';
        try {
          if (!o.yes) {state='done';return {ok:true};}
          if (detail.action==='dispatch' && !item.detail.targetName) {state='retry';return fail('stale');}
          const result=detail.action==='search' ?
            await py(folder,'share',{expected:p.id,text:detail.text,hits:item.detail.hits}) :
            await perform(folder,{...detail,fromRequest:true});
          if (result?.ok) state='done';
          else if (['full','busy','stale','invalid','rejected'].includes(result?.code)) state='retry';   // rejected：对方明说没收
          return result;
        } finally {
          if (receipt) await py(folder,'finishClaim',{expected:p.id,receipt,state}).catch(()=>{});
        }
      }
      if (item.kind==='proposal') {
        if (o.yes && item.proposal!=='key') await ensure(folder,p.id);
        const result=await service.action(folder,'decide',{id:item.ref,yes:o.yes});
        const owner=projects.find(x=>x.id===p.parent);
        return {...result,folder:owner?.folder||folder,openKey:o.yes && item.proposal==='key'};
      }
      if (item.kind==='retry') {
        if (o.yes) await ensure(folder,p.id);
        return await service.action(folder,o.yes?'retry':'remove',{id:item.ref});
      }
      if (item.kind==='laneQuestion') {
        if (!o.yes || !valid(o.text,16000)) return fail();
        const parent=projects.find(x=>x.id===p.parent);
        if (!parent) return fail('stale');
        await check(parent.folder,parent.id);
        await ensure(folder,p.id);
        return await send(folder,o.text,{id:item.question,sender:item.sender,text:item.text});
      }
      await ensure(folder,p.id);
      if (item.kind==='timer') return await bridge.call('timers',{folder,op:o.yes?'approve':'reject',
        timerId:item.timer,version:item.version});
      if (item.kind==='question' && o.yes)
        return await send(folder,o.text,{id:item.question,sender:item.sender,text:item.text});
      return fail();
    } finally { picking.delete(o.id); }
  }
  async function perform(folder,o) {
    switch (o.action) {
      case 'clientSave':
        if(o.id&&!o.version)return fail('stale');
        return py(folder,o.action,o);
      case 'manager': return manager(folder);
      case 'inbox': return {ok:true,items:(await inbox()).items};
      case 'resolve': return resolve(o);
      case 'create': return create(o);
      case 'dispatch': return dispatch(folder,o);
      case 'start': return start(folder,o);
      case 'lane': case 'lanes': case 'speak': case 'collect': case 'stop': return laneAction(folder,o);
      case 'search': return py(folder,'search',{recents:recent(),text:o.text,target:o.target,client:o.client});
      case 'flowRun': {
        const flow=await py(folder,'flowRun',o);
        await ensure(folder);
        return service.action(folder,'enqueue',{text:flow.text,to:'viola'});
      }
      default: return py(folder,o.action,o);
    }
  }
  async function request(folder,o) {
    if (closing() || !o || (!globalActions.has(o.action) && !(folder && local.has(o.action)))) return fail();
    try {
      // 任何外部请求都不能自称是已批准的提议，也不能更换最近项目列表。
      return await perform(folder,{...o,fromRequest:false,expected:undefined});
    } catch { return fail('unavailable'); }
  }
  let previous=null, lastCounts='', busy=false;
  async function poll() {
    if (busy || closing() || checking || !recents().length) return;
    busy=true;
    try {
      const {items}=await inbox(false);
      const counts={};
      for (const item of items) counts[item.kind]=(counts[item.kind]||0)+1;
      const totals=JSON.stringify(counts);
      if (totals!==lastCounts) {
        await py(null,'counts',{counts});
        lastCounts=totals;
      }
      // 普通项目提问已由原通知处理。这里只提醒新增的草稿问题、定时、提议或待核实项。
      const extra=items.filter(i=>i.kind!=='question');
      const fresh=previous && extra.some(i=>!previous.has(i.id));
      previous=new Set(extra.map(i=>i.id));
      if (fresh && notifier && notifier.mode!=='off' && !closing()) {
        notifier.say({...inboxMessage,target:{studioInbox:true}});
      }
    } finally { busy=false; }
  }
  return {request,poll};
}

const inboxMessage={title:'你有待办需要处理',body:'打开待办箱查看'};
module.exports={createDesk};
