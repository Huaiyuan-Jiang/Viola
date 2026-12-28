// 白模预演页：项目里的一页，看和改项目 白模/ 里的场景（成员用插件 previs 搭的，或者用户自己搭的）。
// 左边清单，中间三维画面（view.js），右边属性，底下镜头串。每改一步马上存回场景文件；每秒看一眼文件，成员改了就读进来、闪一下改过的东西。
// 存的时候磁盘上那份已经变了（成员同时在改），按 id 三方合并（scene.js 的 merge），两边改到同一项时留用户这次的。
// 撤销只撤用户自己那一步：把那一步前后两份和眼下这份三方合并，成员在这期间做的改动不会被撤掉。
// 页面上的字全部来自 words.js，这里不写给用户看的句子。
(function(root){
  'use strict';
  const M=root.PrevisScene;
  const MAC=root.CreatorMac||null,mod=MAC?MAC.mod:e=>e.ctrlKey;   // 苹果上按 Command（ui/os-mac.js）
  const Wd=()=>root.PrevisWords||{};
  const W=(k,vars)=>{let s=Wd()[k];if(typeof s!=='string')s=k;if(vars)for(const [n,v] of Object.entries(vars))s=s.split('【'+n+'】').join(String(v));return s;};
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const btn=(cls,text,tip)=>{const b=el('button',cls,text);b.type='button';if(tip){b.title=tip;b.setAttribute('aria-label',tip);}return b;};
  const svg=p=>'<svg viewBox="0 0 20 20" aria-hidden="true">'+p+'</svg>';
  const I={
    back:svg('<path d="M12 4.5 6.5 10l5.5 5.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    chev:svg('<path d="M6 8l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    undo:svg('<path d="M7.5 6 4 9.5 7.5 13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M4.5 9.5H12a4 4 0 0 1 0 8H9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    redo:svg('<path d="M12.5 6 16 9.5 12.5 13" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M15.5 9.5H8a4 4 0 0 0 0 8h3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>'),
    select:svg('<path d="M5 3.5 15 10l-4.3 1.1L13 16l-1.8.8-2.3-4.9L5.5 15z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    move:svg('<path d="M10 2.5v15M2.5 10h15M10 2.5 8 4.5M10 2.5l2 2M10 17.5l-2-2M10 17.5l2-2M2.5 10l2-2M2.5 10l2 2M17.5 10l-2-2M17.5 10l-2 2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    rotate:svg('<path d="M15.5 10a5.5 5.5 0 1 1-1.6-3.9" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M14.5 3v3.5H11" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'),
    scale:svg('<rect x="3" y="9" width="8" height="8" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10 3h7v7M17 3l-6 6" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>'),
    persp:svg('<path d="M10 3 3.5 6.5v7L10 17l6.5-3.5v-7zM3.5 6.5 10 10l6.5-3.5M10 10v7" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>'),
    top:svg('<rect x="4" y="4" width="12" height="12" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="10" cy="10" r="1.6" fill="currentColor"/>'),
    front:svg('<rect x="4" y="6" width="12" height="10" rx="1" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M4 6l2.5-2.5h11V13L16 16" fill="none" stroke="currentColor" stroke-width="1.1" opacity=".5"/>'),
    side:svg('<path d="M4 16V7l4-3.5V13zM8 13h8V4H8" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/>'),
    frame:svg('<path d="M3 7V3h4M13 3h4v4M17 13v4h-4M7 17H3v-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="10" cy="10" r="2.2" fill="none" stroke="currentColor" stroke-width="1.4"/>'),
    cam:svg('<rect x="2.5" y="6" width="11" height="8.5" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M13.5 9l4-2.2v6.9l-4-2.2" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/>'),
    play:svg('<path d="M6.5 4.6v10.8a.6.6 0 0 0 .92.5l8.3-5.4a.6.6 0 0 0 0-1L7.42 4.1a.6.6 0 0 0-.92.5z" fill="currentColor"/>'),
    pause:svg('<rect x="5.5" y="4.5" width="3" height="11" rx="1" fill="currentColor"/><rect x="11.5" y="4.5" width="3" height="11" rx="1" fill="currentColor"/>'),
    keys:svg('<rect x="2.5" y="5" width="15" height="10" rx="2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5.5 8h1M9.5 8h1M13.5 8h1M6 12h8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>'),
    plus:svg('<path d="M10 4v12M4 10h12" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>'),
    left:svg('<path d="M12 5 7 10l5 5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'),
    magnet:svg('<path d="M5 4v6a5 5 0 0 0 10 0V4h-3.2v6a1.8 1.8 0 0 1-3.6 0V4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/><path d="M5 7h3.2M11.8 7H15" stroke="currentColor" stroke-width="1.4"/>'),
    sun:svg('<circle cx="10" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M4 16.5h12" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" opacity=".55"/><path d="M10 2.5v1.2M4.5 8H3.3M16.7 8h-1.2M6 4l.8.8M14 4l-.8.8" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/>'),
    right:svg('<path d="M8 5l5 5-5 5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>')};
  // 三维库和画面那层（vendor/three.js 690 KB）第一次打开这一页时才载入，不拖慢软件启动。路径跟着 page.js 自己的位置走
  const BASE=(typeof document!=='undefined'&&document.currentScript&&document.currentScript.src||'').replace(/page\.js(\?.*)?$/,'');
  let libsP=null;
  function libs(){if(root.PrevisView)return Promise.resolve();if(libsP)return libsP;const one=(g,f)=>root[g]?Promise.resolve():new Promise((ok,no)=>{const s=document.createElement('script');s.src=BASE+f;s.onload=ok;s.onerror=()=>no(Error('nolib'));document.head.append(s);});
    libsP=one('THREE','vendor/three.js').then(()=>one('THREE_CONTROLS','vendor/controls.js')).then(()=>one('PrevisView','view.js')).catch(e=>{libsP=null;throw e;});return libsP;}
  let loadersP=null;
  function loaders(){if(root.THREE_LOADERS&&root.THREE_LOADERS.GLTFLoader)return Promise.resolve();if(loadersP)return loadersP;
    loadersP=new Promise((ok,no)=>{const s=document.createElement('script');s.src=BASE+'vendor/loaders.js';s.onload=ok;s.onerror=()=>{loadersP=null;no(Error('nolib'));};document.head.append(s);});return loadersP;}
  // 读一个导入的模型：并成一个几何体，glb 从 Y 朝上换成 Z 朝上，缩到外框 1×1×1（底面中心在原点）；超过 20 万个三角面算太大
  const MAX_TRIS=200000;const modelJobs=new Map(),modelTimes=new Map();
  // glb 一律 Y 朝上；obj 默认 Y 朝上，场景里写了 up:"z" 的照原样（场景格式「导入的模型」）
  function readModel(file,up){const zUp=up==='z'&&/[.]obj$/i.test(file);const key=file+(zUp?'|z':'');if(modelJobs.has(key))return modelJobs.get(key);
    const job=(async()=>{const r=await api('model',{rel:file});if(modelJobs.get(key)!==job)return null;
      modelTimes.set(file,r?r.mtime:null);if(!r)return null;if(r.big)return {big:true};return parseModel(r.bytes,/[.]glb$/i.test(file),zUp);
    })().catch(()=>null).then(m=>{
      if(modelJobs.get(key)!==job){m?.geo?.dispose();return null;}
      if(!m)modelJobs.delete(key);return m;
    });modelJobs.set(key,job);return job;}
  async function refreshModels(){
    const doc=S.doc,files=[...new Set((doc?.objects||[]).filter(x=>x.kind==='model'&&x.file).map(x=>x.file))];
    if(!files.length||!view)return;
    const times=await api('model-times',{files});
    if(doc!==S.doc||!Array.isArray(times))return;
    if(files.some((file,i)=>modelTimes.get(file)!==times[i])){
      clearView();view.setDoc(doc);view.setSelection(S.sel);view.setTime(S.t);if(S.looking)lookNow();
    }
  }
  async function parseModel(bytes,glb,zUp){const T=root.THREE;await loaders();let scene;
      if(glb)scene=await new Promise((ok,no)=>{try{new root.THREE_LOADERS.GLTFLoader().parse(bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength),'',g=>ok(g.scene),no);}catch(e){no(e);}});
      else scene=new root.THREE_LOADERS.OBJLoader().parse(new TextDecoder().decode(bytes));
      scene.updateMatrixWorld(true);const meshes=[];let tris=0;scene.traverse(x=>{if(x.isMesh&&x.geometry&&x.geometry.attributes.position){const g=x.geometry;const n=g.index?g.index.count:g.attributes.position.count;tris+=n/3;meshes.push(x);}});
      if(!meshes.length)return null;if(tris>MAX_TRIS)return {big:true};
      const pos=new Float32Array(Math.round(tris)*9);let k=0;const v=new T.Vector3();const up=zUp?new T.Matrix4():new T.Matrix4().makeRotationX(Math.PI/2);
      for(const x of meshes){const g=x.geometry,P=g.attributes.position,I=g.index;const m=new T.Matrix4().multiplyMatrices(up,x.matrixWorld);const n=I?I.count:P.count;
        for(let i=0;i<n;i++){v.fromBufferAttribute(P,I?I.getX(i):i).applyMatrix4(m);pos[k++]=v.x;pos[k++]=v.y;pos[k++]=v.z;}}
      const geo=new T.BufferGeometry();geo.setAttribute('position',new T.BufferAttribute(pos.subarray(0,k),3));geo.computeBoundingBox();const bb=geo.boundingBox;
      const ext=[bb.max.x-bb.min.x,bb.max.y-bb.min.y,bb.max.z-bb.min.z];if(!ext.every(e=>Number.isFinite(e)))return null;
      geo.translate(-(bb.min.x+bb.max.x)/2,-(bb.min.y+bb.max.y)/2,-bb.min.z);geo.scale(1/Math.max(ext[0],1e-6),1/Math.max(ext[1],1e-6),1/Math.max(ext[2],1e-6));geo.computeVertexNormals();geo.computeBoundingSphere();
      return {geo,natural:ext};}
  // 导入：选的或拖进来的文件，读成字节交给主进程复制进 白模/模型/，读一遍拿到原样大小，放到画面中间
  async function importModel(file){const state=S,name=S.name;if(!S.doc||S.readOnly||!file)return;const fname=String(file.name||'');if(!/\.(obj|glb)$/i.test(fname)){note(W('model_bad',{文件名:fname}));return;}
    if(file.size>20*1024*1024){note(W('model_too_big',{文件名:fname}));return;}
    // 先在页面里读一遍：读不了、面太多就不复制进项目
    let bytes,m;try{bytes=new Uint8Array(await file.arrayBuffer());m=await parseModel(bytes,/\.glb$/i.test(fname));}catch(e){m=null;}
    if(state!==S||S.name!==name){m?.geo?.dispose();return;}
    if(!m||m.big){note(W(m&&m.big?'model_too_big':'model_bad',{文件名:fname}));return;}
    let r;try{r=await api('model-import',{name:fname,bytes});}catch(e){note(W('model_bad',{文件名:fname}));return;}
    if(state!==S||S.name!==name){m.geo.dispose();return;}
    if(!r||r.big){note(W('model_too_big',{文件名:fname}));return;}if(!r.rel){note(W('model_bad',{文件名:fname}));return;}
    modelJobs.set(r.rel,Promise.resolve(m));
    const size=m.natural.map(e=>Math.min(1000,Math.max(0.001,Math.round(e*1000)/1000)));const word=fname.replace(/\.(obj|glb)$/i,'').replace(/[_ ]\d+$/,'').slice(0,40)||W('kind_model');
    const a=M.addObject(S.doc,'model',word,at(),{file:r.rel,size,color:'#9a9a9a'});if(a.id){commit(a.doc,[a.id]);note(W('model_added',{文件名:fname}));}}
  const KINDS_ADD=['person','box','cylinder','sphere','cone','plane','stairs','ramp','arch','torus','halfcyl'];
  const S0=()=>({listOpen:new Set(),folder:null,scenes:[],name:null,doc:null,base:null,baseHash:null,stat:null,readOnly:false,undo:[],redo:[],sel:[],shot:null,mode:'translate',
    t:0,playing:false,looking:false,saving:false,pending:false,failed:false,presets:null,activity:null,lastSeen:null,timer:0,gen:0});
  let S=S0(),o={},R={},view=null,built=false,visible=false;
  const api=(op,x)=>o.api.previs(op,{...(x||{}),folder:S.folder});
  const tsMs=()=>performance.now();
  // ---------- 入口 ----------
  // 入口页给这一页的 section 写的是 class=pv，和看文件的预览浮层（preview.css 的 .pv）撞名：一接上就换成 bm
  function attach(opts){o=opts||{};if(o.host){o.host.classList.remove('pv');o.host.classList.add('bm');}if(o.button){o.button.textContent=W('entry');o.button.title=W('entry_tip');o.button.onclick=()=>open().catch(fail);o.button.classList.remove('hidden');}
    document.addEventListener('keydown',keydown,true);}
  function fail(e){if(o.fail)o.fail(e);else console.error(e);}
  async function open(name){const folder=o.folder&&o.folder();if(!folder)return;try{await libs();}catch(e){}build();if(S.folder!==folder){
      forget(folder);S=drafts.get(folder)||S0();drafts.delete(folder);S.folder=folder;clearView();
      if(S.doc&&view){view.setAspect(M.aspectOf(S.doc.aspect));view.setDoc(S.doc);view.setTime(S.t);view.setSelection(S.sel);}
      if((S.pending||S.failed)&&!S.saving&&!S.gone)queueSave();
    }
    visible=true;if(o.show)o.show();if(view)view.resize();
    if(!S.mine)loadMine().then(drawPresets);
    if(!S.presets)api('presets').then(t=>{S.presets=S.presets||loadPresets(t);drawPresets();drawProps();}).catch(()=>{S.presets=loadPresets(null);});
    await refreshList();const want=name||S.name||(S.scenes[0]&&S.scenes[0].name);if(want&&!(S.doc&&want===S.name))await load(want);else drawAll();schedule();}
  // 等着存的马上存；已经没存上的，页面收起来以后也接着看文件、接着补
  function leave(){visible=false;stopPlay();schedule();flush();}
  // 换了项目：上一个项目的场景不留在画面里
  function clearView(){modelJobs.clear();modelTimes.clear();if(view){view.look(null);view.setSelection([]);view.setDoc(M.emptyScene(''));view.clearModels();}}
  const drafts=new Map();
  const dirty=s=>s.doc&&(s.failed||s.saving||s.pending||s.gone);
  function forget(folder){if(S.folder&&S.folder!==folder){
    stop();clearTimeout(saveTimer);saveTimer=0;
    if(dirty(S)){
      if(S.pending){S.pending=S.saving;S.failed=true;S.why='切换项目时还没写入文件。';}
      S.render=S.result=null;drafts.set(S.folder,S);
    }
    S=S0();clearView();if(built)drawAll();
  }}
  function stop(){clearTimeout(S.timer);S.timer=0;stopPlay();}
  function loadPresets(text){let raw=null;try{raw=text?JSON.parse(text):null;}catch{raw=null;}const out=M.presets(raw);
    if(!out.poses.length)out.poses.push({id:'_stand',name:'站',about:'',joints:{}});return out;}
  // ---------- 读、存、看文件 ----------
  async function refreshList(){try{const l=await api('list');S.scenes=Array.isArray(l)?l:[];}catch(e){S.scenes=[];}drawTop();}
  async function load(name){const state=S,gen=++S.gen;if(!await settle())return;if(state!==S||gen!==S.gen||dirty(S))return;
    let r;try{r=await api('open',{name});}catch(e){fail(e);return;}if(state!==S||gen!==S.gen||dirty(S))return;
    S.name=name;S.result=null;S.undo=[];S.redo=[];S.sel=[];S.shot=null;S.t=0;S.looking=false;S.notice=null;S.failed=false;S.gone=false;
    if(!r||r.gone){S.doc=null;S.notice={k:'open_failed'};}
    else if(r.big){S.doc=null;S.notice={k:'too_big'};}
    else{const p=M.parse(r.text);if(!p.doc){S.doc=null;S.notice={k:'open_failed'};}else{S.doc=p.doc;S.base=p.doc;S.baseHash=r.hash;S.stat={mtime:r.mtime,size:r.size};S.readOnly=!!p.readOnly;if(p.fixed)S.notice={k:'fixed_some',v:{个数:p.fixed}};S.shot=p.doc.shots[0]?p.doc.shots[0].id:null;}}
    if(view){view.look(null);view.setSelection([]);if(S.doc){view.setAspect(M.aspectOf(S.doc.aspect));view.setDoc(S.doc);view.setTime(0);view.frame([]);}else view.setDoc(M.emptyScene(''));}
    drawAll();}
  // 每秒看一眼：文件变了（成员改的）就读进来
  // 没存上的时候，页面收起来了也接着看，好自己补存
  function schedule(){clearTimeout(S.timer);S.timer=0;if(!visible&&!(S.doc&&S.failed))return;S.timer=setTimeout(()=>tick().catch(()=>{}).finally(schedule),1000);}
  async function tick(){if(!S.folder)return;drawActivity();if(!S.name){await refreshList();if(S.scenes.length&&!S.doc)await load(S.scenes[0].name);return;}
    if(visible)await refreshModels();if(!S.name)return;   // 页面收起来以后只补存，不看模型
    const stuck=()=>S.failed&&!S.saving&&!S.pending&&!S.gone;
    if(dirty(S)&&!stuck())return;const seen=S.baseHash,was=S;const st=await api('peek',{name:S.name});if(was!==S||!st||st.gone)return;
    if(stuck())return retry(st);
    if(S.stat&&st.mtime===S.stat.mtime&&st.size===S.stat.size)return;
    const name=S.name;const r=await api('open',{name});if(name!==S.name||dirty(S)||S.baseHash!==seen)return;   // 读的这段时间里自己存过、换了场，这一回不算
    if(!r||!r.text||r.hash===S.baseHash){if(r&&r.text)S.stat={mtime:r.mtime,size:r.size};return;}
    const p=M.parse(r.text);if(!p.doc)return;S.stat={mtime:r.mtime,size:r.size};takeTheirs(p.doc,r.hash,p.readOnly);}
  // 上次没存上：文件一变就马上补存，存的时候会把两边的改动合在一起；没变就隔一会儿再试，越试越慢，最慢半分钟一次
  async function retry(st){const key=st.mtime+'/'+st.size,now=Date.now();if(S.tried===key&&now<S.retryAt)return;
    S.retryWait=S.tried===key?Math.min(30000,S.retryWait*2):2000;S.tried=key;S.retryAt=now+S.retryWait;await save();}
  // 磁盘上来了别人（成员）改过的一份：页面上没有没存的改动就直接换上；有就三方合并
  function mergedWith(base,theirs){
    const m=M.merge(base,S.doc,theirs),r=m.renumber;
    if(r){
      S.sel=S.sel.map(r.ref);S.shot=r.shot(S.shot);
      // 撤销里也要用新编号，否则撤销用户新增的方块会删掉对方新增的小人。
      const docs=new Map(),fix=d=>{if(!docs.has(d))docs.set(d,r.rewrite(d));return docs.get(d);};
      for(const h of [...S.undo,...S.redo]){h.before=fix(h.before);h.after=fix(h.after);}
    }
    return m;
  }
  function takeTheirs(theirs,hash,readOnly){const old=S.doc;const changedIds=M.changed(S.base,theirs);let merged=theirs,clashes=0;
    if(old&&S.base&&!same(old,S.base)){const m=mergedWith(S.base,theirs);merged=m.doc;clashes=m.clashes;}
    aged();S.base=theirs;S.baseHash=hash;S.readOnly=!!readOnly;S.doc=merged;
    const who=theirs.updated_by;S.activity={who:who&&who!=='user'?who:null,n:changedIds.length,at:Date.now(),merged:!!(old&&!same(old,theirs)&&clashes>=0&&merged!==theirs)};
    if(view){view.setAspect(M.aspectOf(merged.aspect));view.setDoc(merged);view.setSelection(S.sel=S.sel.filter(id=>exists(id)));view.flash(changedIds.filter(id=>exists(id)),1600);}
    if(!merged.shots.some(s=>s.id===S.shot))S.shot=merged.shots[0]?merged.shots[0].id:null;
    if(merged!==theirs)queueSave();drawAll();}
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  const exists=id=>!!S.doc&&(S.doc.objects.some(x=>x.id===id)||S.doc.cameras.some(x=>x.id===id));
  let saveTimer=0;
  // 场景改了：做好的小片还在，标成改之前的那一版；没做成的那句收掉
  const aged=()=>{S.result=S.result&&S.result.kind==='film'?{...S.result,old:true}:null;};
  function queueSave(){if(S.readOnly||!S.doc||!S.name||S.gone)return;aged();S.pending=true;clearTimeout(saveTimer);saveTimer=setTimeout(()=>save().catch(()=>{}),250);drawSave();}
  function flush(){if(saveTimer&&S.pending){clearTimeout(saveTimer);saveTimer=0;save().catch(()=>{});}}
  async function save(tries){saveTimer=0;if(S.saving){S.pending=true;return;}if(!S.doc||!S.name||S.readOnly){S.pending=false;return;}
    const state=S,name=S.name,folder=S.folder,sent=S.doc;S.saving=true;S.pending=false;drawSave();
    const out={...S.doc,rev:(S.base?S.base.rev:0)+1,updated_by:'user',updated_at:new Date().toISOString()};const text=M.serialize(out);
    try{const r=await o.api.previs('save',{folder,name,text,base:S.baseHash});state.denied=false;
      if(name!==state.name)return;
      if(!r?.hash||r.conflict)state.why=r?.gone?'找不到原场景文件，可能已改名或移走。':r?.big?'磁盘上的场景文件太大。':'场景文件有变化，没能合并。';
      if(state!==S){
        if(r?.hash&&!r.conflict){
          state.baseHash=r.hash;state.base=M.parse(text).doc;
          if(state.doc===sent&&drafts.get(folder)===state)drafts.delete(folder);
        }else state.failed=true;
        return;
      }
      if(r&&r.conflict){if(r.gone){S.gone=true;S.pending=false;clearTimeout(saveTimer);saveTimer=0;}if(r.text){const p=M.parse(r.text);if(p.doc&&!p.readOnly){const m=mergedWith(S.base||p.doc,p.doc);const changedIds=M.changed(S.base,p.doc);S.base=p.doc;S.baseHash=r.hash;S.doc=m.doc;
            S.activity={who:p.doc.updated_by&&p.doc.updated_by!=='user'?p.doc.updated_by:null,n:changedIds.length,at:Date.now(),merged:true};
            if(view){view.setDoc(S.doc);view.flash(changedIds.filter(exists),1600);}drawAll();if((tries||0)<4){S.saving=false;return await save((tries||0)+1);}}}
        S.failed=true;}
      else if(r&&r.hash){S.baseHash=r.hash;S.base=M.parse(text).doc;S.doc=S.doc===sent?S.base:{...S.doc,rev:out.rev,updated_by:'user',updated_at:out.updated_at};S.stat={mtime:r.mtime,size:r.size};S.failed=false;
        if(!S.scenes.some(x=>x.name===name))refreshList();}else S.failed=true;}
    catch(e){state.failed=true;state.why=e.message||String(e);state.denied=/不让写入/.test(state.why);}   // 这四个字是 host.cjs 的 denied 说的
    finally{state.saving=false;if(state===S){drawSave();if(S.pending&&!saveTimer)queueSave();if(S.failed){if(!S.timer)schedule();}else S.tried=null;}}}
  // ---------- 改动和撤销 ----------
  // 每一步：记下前后两份，换上新的，存
  function commit(next,keepSel){if(!next||next===S.doc||S.readOnly)return;if(M.overLimit(next)){note(W('scene_full'));return;}const before=S.doc;S.undo.push({before,after:next});if(S.undo.length>200)S.undo.shift();S.redo=[];S.doc=next;
    if(keepSel)S.sel=keepSel;S.sel=S.sel.filter(exists);if(!S.doc.shots.some(s=>s.id===S.shot))S.shot=S.doc.shots[0]?S.doc.shots[0].id:null;
    if(view){view.setDoc(S.doc);view.setSelection(S.sel);followLook();if(S.looking)lookNow();}queueSave();drawAll();}
  function undo(){const h=S.undo.pop();if(!h||S.readOnly)return;const m=M.merge(h.after,h.before,S.doc);S.redo.push(h);S.doc=m.doc;after();}
  function redo(){const h=S.redo.pop();if(!h||S.readOnly)return;const m=M.merge(h.before,h.after,S.doc);S.undo.push(h);S.doc=m.doc;after();}
  function after(){S.sel=S.sel.filter(exists);if(!S.doc.shots.some(s=>s.id===S.shot))S.shot=S.doc.shots[0]?S.doc.shots[0].id:null;if(view){view.setDoc(S.doc);view.setSelection(S.sel);if(S.looking)lookNow();}queueSave();drawAll();}
  const find=id=>S.doc&&(S.doc.objects.find(x=>x.id===id)||S.doc.cameras.find(x=>x.id===id));
  const isCam=id=>!!S.doc&&S.doc.cameras.some(c=>c.id===id);
  function followLook(){if(typeof S.looking==='string'&&S.looking.startsWith('cam:')&&S.sel.length===1&&isCam(S.sel[0])&&S.looking!=='cam:'+S.sel[0]){S.looking='cam:'+S.sel[0];lookNow();}}
  function select(ids,additive){S.keySel=null;ids=(ids||[]).filter(exists);if(additive){const set=new Set(S.sel);for(const id of ids){if(set.has(id))set.delete(id);else set.add(id);}S.sel=[...set];}else S.sel=ids;
    if(view)view.setSelection(S.sel);followLook();drawList();drawProps();drawKeys();}
  const at=()=>view?view.target():[0,0,0];
  function addKind(kind){if(!S.doc)return;const r=M.addObject(S.doc,kind,W('kind_'+kind),at());if(r.id)commit(r.doc,[r.id]);}
  function addCamera(){if(!S.doc)return;const st=view?view.eyeState():null;const r=M.addCamera(S.doc,W('kind_camera'),M.cameraInside(S.doc,st));if(r.id)commit(r.doc,[r.id]);}
  function del(){if(!S.sel.length)return;commit(M.remove(S.doc,S.sel).doc,[]);}
  function dup(){if(!S.sel.length)return;const r=M.duplicate(S.doc,S.sel);if(r.ids.length)commit(r.doc,r.ids);}
  function grp(){const ids=S.sel.filter(id=>!isCam(id));if(!ids.length)return;const r=M.group(S.doc,ids,W('kind_group'));if(r.id)commit(r.doc,[r.id]);else if(r.why==='full')note(W('scene_full'));}
  function ungrp(){const g=S.sel.map(find).find(x=>x&&x.kind==='group');if(!g)return;const r=M.ungroup(S.doc,g.id);commit(r.doc,r.ids);}
  function toggle(field){if(!S.sel.length)return;const on=!S.sel.every(id=>{const x=find(id);return x&&x[field];});let d=S.doc;for(const id of S.sel)d=M.setProps(d,id,{[field]:on});commit(d);}
  // 镜头这一刻的样子：拖条落在用这个镜头、又有机位点的那一镜里时按机位点算，不然就是镜头自己
  function camAt(id,t){if(!S.doc||!S.doc.shots.length)return null;const a=M.shotAt(S.doc,t);if(!a||a.shot.camera!==id||!a.shot.keys||a.shot.keys.length<2)return null;return M.cameraAt(S.doc,a.shot,a.local);}
  function edit(d,id,patch){if(isCam(id)){const a=d.shots.length?M.shotAt(d,S.t):null;return a?M.editCamAt(d,id,patch,a.shot.id,a.local):M.setProps(d,id,patch);}return M.editAt(d,id,patch,S.t);}
  function setProp(id,patch){commit(edit(S.doc,id,patch));}
  function transform(changes){
    const next=M.editMany(S.doc,changes);
    if(next){commit(next);return;}
    let d=S.doc;
    for(const {id,...patch} of changes)d=edit(d,id,patch);
    commit(d);
  }
  function ground(){if(!view)return;const ids=S.sel.filter(id=>!isCam(id));const ch=view.groundAll(ids);if(!ch.length)return;transform(ch);}
  function camHere(){const id=S.sel.find(isCam);if(!id||!view)return;const st=view.eyeState();if(S.looking)return;commit(M.setProps(S.doc,id,{pos:st.pos,look_at:st.look_at,lens:st.lens}));}
  // ---------- 镜头 ----------
  const curShot=()=>S.doc&&S.doc.shots.find(s=>s.id===S.shot);
  function lookCamId(){const c=S.sel.find(isCam);if(c)return c;const s=curShot();return s&&s.camera&&isCam(s.camera)?s.camera:null;}
  function lookNow(){if(!view||!S.doc)return;let st=null;
    if(S.playing||S.looking==='shot'){const a=M.shotAt(S.doc,S.t);if(a)st=M.cameraAt(S.doc,a.shot,a.local);}
    else{const id=typeof S.looking==='string'&&S.looking.startsWith('cam:')?S.looking.slice(4):null;const c=id&&S.doc.cameras.find(x=>x.id===id);if(c)st={pos:c.pos,look_at:c.look_at||null,rot:c.look_at?null:c.rot,roll:c.roll||0,lens:c.lens,sensor:c.sensor,camera:c.id};}
    if(!st){S.looking=false;view.look(null);}else view.look(st);drawLooking();}
  function toggleLook(){if(S.looking){S.looking=false;stopPlay();view&&view.look(null);drawLooking();return;}const id=lookCamId();if(!id)return;S.looking='cam:'+id;lookNow();}
  // 正从哪台镜头看出去（从镜头看出去时是那一台；播放跟着镜头串看时是眼下这一镜的那台）；没在看就是 null
  function lookingCam(){if(!S.doc||!S.looking)return null;if(typeof S.looking==='string'&&S.looking.startsWith('cam:')){const id=S.looking.slice(4);return isCam(id)?id:null;}
    if(S.looking==='shot'){const a=M.shotAt(S.doc,S.t);return a&&a.shot&&isCam(a.shot.camera)?a.shot.camera:null;}return null;}
  // 加一镜用哪台镜头：先看选中的镜头，再看正从哪台看出去（选中的是人也照样用它），都没有才照编辑视角新建一台
  function addShot(){if(!S.doc)return;let d=S.doc,cam=S.sel.find(isCam)||lookingCam()||null;
    if(!cam){const r=M.addCamera(d,W('kind_camera'),view?view.eyeState():null);if(!r.id)return;d=r.doc;cam=r.id;}
    const r=M.addShot(d,cam,W('shot_default',{序号:d.shots.length+1}).replace(/ ?\d+$/,''));if(!r.id)return;
    // 名字照 words.js 那句带序号
    const n=M.setShot(r.doc,r.id,{name:W('shot_default',{序号:d.shots.length+1})});S.shot=r.id;commit(n);}
  function delShot(){const s=curShot();if(!s)return;commit(M.removeShot(S.doc,s.id));}
  function shotKey(atEnd){const s=curShot();if(!s||!view)return;const cam=S.doc.cameras.find(c=>c.id===s.camera);if(!cam)return;
    const st={pos:cam.pos,look_at:cam.look_at||null,rot:cam.look_at?null:cam.rot,lens:cam.lens,roll:cam.roll||0};const d=M.setShotKey(S.doc,s.id,atEnd?1:0,st);if(d===S.doc)note(W('scene_full'));else commit(d);}
  // ---------- 播放 ----------
  let playT0=0,playFrom=0,raf=0;
  function play(){if(!S.doc||!S.doc.shots.length)return;if(S.playing){stopPlay();return;}const tot=M.total(S.doc);if(S.t>=tot-1e-3)S.t=0;
    S.playing=true;playT0=tsMs();playFrom=S.t;S.prevLook=S.looking;S.looking='shot';if(view){view.setPlaying(true);}step();drawPlay();}
  function step(){raf=0;if(!S.playing)return;const tot=M.total(S.doc);S.t=Math.min(tot,playFrom+(tsMs()-playT0)/1000);const a=M.shotAt(S.doc,S.t);if(a&&a.shot.id!==S.shot){S.shot=a.shot.id;drawShots();}
    if(view)view.setTime(S.t);lookNow();drawTime();if(S.t>=tot){stopPlay();return;}raf=requestAnimationFrame(step);}
  function stopPlay(){if(!S.playing)return;S.playing=false;if(raf)cancelAnimationFrame(raf);raf=0;if(view){view.setPlaying(false);view.setTime(S.t);}S.looking=S.prevLook||false;if(S.looking)lookNow();else view&&view.look(null);drawPlay();drawLooking();}
  function seekShot(id){const i=S.doc.shots.findIndex(s=>s.id===id);if(i<0)return;S.shot=id;S.t=M.shotStart(S.doc,i);if(view&&!S.playing)view.setTime(S.t);if(S.looking==='shot'||S.looking)lookNowShot();drawShots();drawTime();drawShotProps();drawKeys();}
  function lookNowShot(){if(!S.looking)return;S.looking='shot';lookNow();}
  // ---------- 预设 ----------
  function applyPreset(kind,p){if(!S.doc)return;if(kind==='mine')kind='props';
    if(kind==='shapes'){addKind(p.kind);return;}
    if(kind==='scenes'){const r=M.addObjects(S.doc,(p.scene&&Array.isArray(p.scene.objects))?p.scene.objects:[],at(),p.name);let d=r.doc;
      if(!S.doc.objects.length&&p.scene&&p.scene.world){const w=M.normalize({world:p.scene.world}).doc;if(w)d={...d,world:w.world};}if(r.ids.length||d!==S.doc)commit(d,[]);closePresets();return;}   // 整套布景放进来不选中（一下选中十几件，画面整片变色）
    if(kind==='props'){const r=M.addObjects(S.doc,p.objects,at(),p.name);if(r.ids.length)commit(r.doc,r.ids);closePresets();return;}
    if(kind==='poses'){const ids=S.sel.filter(id=>{const x=find(id);return x&&x.kind==='person';});if(!ids.length)return presetNote('preset_need_person');let d=S.doc;for(const id of ids)d=M.editAt(d,id,{joints:p.joints,pose:p.name},S.t);commit(d);return;}
    if(kind==='rigs'){const cam=S.sel.find(isCam);if(!cam)return presetNote('preset_need_camera');const subs=S.sel.filter(id=>!isCam(id)).map(find).filter(Boolean);
      const st=M.rigState(p,subs[0]||{pos:at(),rot:[0,0,0],kind:'box',size:[1,1,1.75]},subs[1]||null,M.aspectOf(S.doc.aspect));let d=M.setProps(S.doc,cam,{pos:st.pos,look_at:st.look_at,lens:st.lens});
      d={...d,cameras:d.cameras.map(c=>c.id===cam?{...c,preset:p.name}:c)};commit(d);if(S.looking&&String(S.looking).endsWith(cam))lookNow();return;}
    if(kind==='moves'){const s=curShot();if(!s)return presetNote('preset_need_shot');const r=M.applyMove(S.doc,s.id,p);if(r.ok)commit(r.doc);return;}}
  function presetNote(k){if(R.prNote){R.prNote.textContent=W(k);R.prNote.classList.remove('hidden');}}
  // ---------- 新建一场 ----------
  async function newScene(){if(!S.folder)return;const used=new Set(S.scenes.map(x=>x.name));let n=S.scenes.length+1;let def=W('scene_new_default',{序号:n});while(used.has(def)&&n<999)def=W('scene_new_default',{序号:++n});
    const name=await ask(W('scene_new_name'),def,W('scene_new'));if(name==null)return;const nm=name.trim();
    if(!M.nameOk(nm)){note(W('scene_bad_name'));return;}if(used.has(nm)){note(W('scene_exists'));return;}
    if(!await settle())return;const doc=M.emptyScene(nm);const text=M.serialize({...doc,rev:1,updated_by:'user',updated_at:new Date().toISOString()});
    try{const r=await api('save',{name:nm,text,base:null});if(r&&r.conflict){note(W('scene_exists'));return;}}catch(e){fail(e);return;}
    await refreshList();await load(nm);}
  // 页内的小输入框（不用系统的 prompt）
  function ask(question,value,okText,max){return new Promise(resolve=>{const box=el('div','bm-ask');const f=el('form','bm-ask-card');const l=el('label','bm-ask-q',question);const i=el('input','bm-input');i.value=value||'';i.maxLength=max||60;
    const ok=btn('bm-btn bm-primary',okText||W('ok'));ok.type='submit';const no=btn('bm-btn',W('cancel'));const row=el('div','bm-ask-row');row.append(no,ok);l.append(i);f.append(l,row);box.append(f);R.root.append(box);i.focus();i.select();
    const done=v=>{box.remove();resolve(v);};f.onsubmit=e=>{e.preventDefault();done(i.value);};no.onclick=()=>done(null);box.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();done(null);}});});}
  function confirmBox(question,okText){return new Promise(resolve=>{const box=el('div','bm-ask');const f=el('form','bm-ask-card');f.append(el('p','bm-ask-q',question));
    const ok=btn('bm-btn bm-primary bm-danger',okText);ok.type='submit';const no=btn('bm-btn',W('cancel'));const row=el('div','bm-ask-row');row.append(no,ok);f.append(row);box.append(f);R.root.append(box);no.focus();
    const done=v=>{box.remove();resolve(v);};f.onsubmit=e=>{e.preventDefault();done(true);};no.onclick=()=>done(false);box.addEventListener('keydown',e=>{if(e.key==='Escape'){e.stopPropagation();done(false);}});});}
  // ---------- 改名、删除这一场 ----------
  const membersBusy=()=>{const rows=o.seats?(o.seats()||[]):[];const A={starting:1,working:1,checking:1,fixing:1};return Array.isArray(rows)&&rows.some(r=>r&&A[r.code]);};
  // 等手上的存盘做完（改名、删除、出成品之前）
  async function settle(){
    const state=S,name=S.name;
    if(S.gone)return false;
    if(S.failed&&!S.saving&&!saveTimer)queueSave();
    flush();
    for(let i=0;i<60&&state===S&&(S.saving||S.pending||saveTimer);i++)await new Promise(r=>setTimeout(r,100));
    return state===S&&name===S.name&&!S.failed&&!S.saving&&!S.pending&&!saveTimer;
  }
  async function renameScene(){if(!S.name)return;if(membersBusy()){note(W('scene_renamed_busy'));return;}const state=S,to=await ask(W(S.gone?'scene_copy_q':'scene_rename_q'),S.name,W('ok'));if(to==null||state!==S)return;const nm=to.trim();if(nm===S.name)return;
    if(!M.nameOk(nm)){note(W('scene_bad_name'));return;}if(!await settle()){
      if(!S.gone||state!==S||S.saving)return;
      const sent=S.doc,copy={...sent,name:nm,rev:1,updated_by:'user',updated_at:new Date().toISOString()};
      S.saving=true;
      try{
        const r=await api('save',{name:nm,text:M.serialize(copy),base:null});
        if(state!==S)return;
        if(!r||r.conflict||!r.hash){if(built)note(W(r&&r.conflict?'scene_exists':'save_failed'));return;}
        S.name=nm;S.base=copy;S.baseHash=r.hash;S.stat={mtime:r.mtime,size:r.size};S.failed=S.gone=false;
        if(S.doc===sent)S.doc=copy;else{S.doc={...S.doc,name:nm};queueSave();}
        refreshList();
      }catch(e){fail(e);}finally{if(state===S){S.saving=false;drawSave();}}
      return;
    }
    let r;try{r=await api('rename',{name:S.name,to:nm});}catch(e){fail(e);return;}
    if(r&&r.exists){note(W('scene_exists'));return;}await refreshList();await load(nm);}
  async function deleteScene(){if(!S.name)return;if(membersBusy()){note(W('scene_renamed_busy'));return;}if(!await confirmBox(W('scene_delete_q',{场景名:S.name}),W('scene_delete_ok')))return;
    if(!await settle())return;try{await api('delete',{name:S.name});}catch(e){fail(e);return;}S.name=null;S.doc=null;S.base=null;S.baseHash=null;await refreshList();
    if(S.scenes.length)await load(S.scenes[0].name);else{if(view)view.setDoc(M.emptyScene(''));drawAll();}}
  // ---------- 出成品（插件 previs 的 look、film，在这台电脑上算） ----------
  async function render(kind){if(!S.doc||!S.name||S.render)return;if(!S.doc.shots.length){note(W('render_need_shots'));return;}
    if(!await settle()||S.render||!S.baseHash)return;const state=S,name=S.name,folder=S.folder,base=S.baseHash;S.render={kind};S.result=null;drawRender();let r;
    // 出的时候每秒问一次插件报到哪一步了（准备、第几镜、写文件、拼接），有字就显示
    const poll=setInterval(()=>{if(!S.render)return;api('render-status').then(st=>{if(S.render&&st&&st.progress){S.render.progress=st.progress;drawRender();}}).catch(()=>{});},1000);
    try{r=await api('render',{name,kind,base});}catch(e){r={failed:true};}finally{clearInterval(poll);}
    if(state!==S||folder!==S.folder)return;S.render=null;
    // 出的时候用户接着改了，或者换到别的场：做好没做好都照样说，标明是哪一场、是不是改之前的
    const here=name===S.name,tag={name:S.name,of:here?null:name,old:here&&(base!==S.baseHash||S.pending||S.saving||S.failed)};
    if(r&&r.running){if(r.other)S.result={...tag,kind:'other',what:kind};drawRender();return;}
    if(!r||r.failed)S.result={...tag,kind:r&&r.busy?'busy':'failed',what:kind,reason:r&&r.reason||null};else if(r.stopped)S.result={...tag,kind:'stopped'};
    else if(kind==='look'&&r.file){S.result=null;await showSheet(r.file,name,tag.old);}else if(r.file)S.result={...tag,kind:'film',file:r.file};
    drawRender();}
  const REASONS={no_shots:'render_fail_no_shots',tools:'render_fail_tools',encode:'render_fail_encode',write:'render_fail_write'};
  function stopRender(){api('render-stop').catch(()=>{});}
  let sheetUrl=null;
  async function showSheet(rel,name,old){let r;try{r=await api('output',{rel});}catch(e){return;}if(!r||!r.bytes)return;if(sheetUrl)URL.revokeObjectURL(sheetUrl);sheetUrl=URL.createObjectURL(new Blob([r.bytes],{type:r.type}));
    const P=R.sheet;P.replaceChildren();const card=el('div','bm-pr-card bm-sheet-card');const hd=el('div','bm-pr-hd');hd.append(el('h2',null,W('render_look_title',{场景名:name})));const x=btn('bm-btn',W('close'));x.onclick=()=>P.classList.add('hidden');hd.append(x);
    const img=el('img','bm-sheet-img');img.src=sheetUrl;img.alt=W('render_look_title',{场景名:name});const at2=el('p','bm-pr-hint',W('render_look_saved',{位置:rel})+(old?W('render_before_edit'):''));card.append(hd,at2,img);P.append(card);P.classList.remove('hidden');}
  function openFilm(){const f=S.result&&S.result.file;if(!f)return;if(o.openFile)Promise.resolve(o.openFile(f)).catch(fail);else api('open-output',{rel:f}).catch(fail);}
  function revealFilm(){const f=S.result&&S.result.file;if(f)api('reveal',{rel:f}).catch(fail);}
  function drawRender(){if(!built)return;const busy=!!S.render;R.lookOut.disabled=busy||!S.doc;R.filmOut.disabled=busy||!S.doc;R.renderLine.replaceChildren();
    if(busy){const pg=S.render.progress;const PG={prepare:'render_prog_prepare',render:'render_prog_shot',write:'render_prog_write',join:'render_prog_join'};const pk=pg&&S.render.kind==='film'&&PG[pg.phase];   // 这几句说的是预演小片，出总览图时照旧
      const ptxt=pk&&Wd()[pk]?W(pk,{第几:pg.shot||1,总数:pg.total||'?'}):W(S.render.kind==='look'?'render_busy_look':'render_busy_film');R.renderLine.append(el('span',null,ptxt));const s=btn('bm-btn bm-small',W('render_stop'));s.onclick=stopRender;R.renderLine.append(s);}
    const res=S.result&&S.result.name===S.name?S.result:null;
    if(!busy&&res){const line=el('span',res.kind==='film'?null:'bad',res.kind==='film'?W(Wd().render_film_saved_short&&Wd().render_film_to_cut?'render_film_saved_short':'render_film_saved',{位置:res.file}):res.kind==='busy'?W('render_busy_failed'):res.kind==='stopped'?W('render_stopped'):res.kind==='other'&&Wd().render_running_other?W('render_running_other'):res.reason&&REASONS[res.reason]?W(REASONS[res.reason]):res.what==='look'?W('render_failed'):W('render_failed_long'));
      line.textContent=(res.of?W('render_of',{场景名:res.of}):'')+line.textContent+(res.kind==='film'&&res.old?'。'+W('render_before_edit'):'');line.title=line.textContent;R.renderLine.append(line);
      if(res.kind==='film'){const b=btn('bm-btn bm-small',W('render_open'));b.onclick=openFilm;const v=btn('bm-btn bm-small',W('render_reveal'));v.onclick=revealFilm;R.renderLine.append(b,v);}
      const x=btn('bm-btn bm-small',W('close'));x.onclick=()=>{S.result=null;drawRender();};R.renderLine.append(x);}
    R.renderLine.classList.toggle('hidden',!busy&&!res);
    // 出片做好了：存在哪、接到剪辑页的做法放在画面右下角的小卡片上，不用悬停就看得到，点顶栏「关闭」或再出一次才收（原来跟在顶栏那句后面，被截成省略号）
    const toCut=!busy&&res&&res.kind==='film'&&Wd().render_film_saved_short&&Wd().render_film_to_cut;if(!R.filmTip&&toCut){R.filmTip=el('div','bm-notice bm-film-tip hidden');R.filmTip.setAttribute('role','status');R.notice.after(R.filmTip);}
    if(R.filmTip){R.filmTip.classList.toggle('hidden',!toCut);if(toCut)R.filmTip.textContent=W('render_film_saved_short',{位置:res.file})+'\n'+(res.old?W('render_before_edit')+'\n':'')+W('render_film_to_cut');}}   // 顶栏挤的时候位置会被截，卡片上两句都完整写
  // ---------- 这个项目自己的道具库 ----------
  async function loadMine(){const state=S;try{
      const r=await api('mine');if(state!==S||!r||r.big)return null;
      const raw=r.text===null&&r.hash===null?{format:'creator-previs-props',version:1,props:[]}:JSON.parse(r.text);
      return S.mine=library(raw,r.hash);
    }catch(e){return null;}}
  function library(raw,hash){
    if(raw?.format!=='creator-previs-props'||raw.version!==1||!Array.isArray(raw.props))throw Error('道具库读不出来。');
    const props=[];
    for(let i=0;i<raw.props.length;i+=500)props.push(...M.presets({props:raw.props.slice(i,i+500)}).props);
    if(props.length!==raw.props.length)throw Error('道具库读不出来。');
    return {props,raw,hash};
  }
  async function writeMine(change){const state=S;for(let i=0;i<3;i++){
      const previous=await loadMine();if(!previous||S!==state)return false;
      const props=change(previous.raw.props.slice());if(!props)return false;
      const raw={...previous.raw,props},text=JSON.stringify(raw,null,1);
      const r=await api('mine-save',{text,base:previous.hash});if(S!==state)return false;
      if(r&&r.hash){S.mine=library(raw,r.hash);return true;}}
    return false;}
  async function saveProp(){const ids=S.sel.filter(id=>!isCam(id));if(!ids.length)return;const objs=M.extractProp(S.doc,ids);if(!objs)return;
    const name=await ask(W('save_prop_q'),'',W('ok'),40);if(name==null)return;const nm=name.trim().slice(0,40);if(!nm)return;
    let dup=false;const ok=await writeMine(props=>{if(props.some(p=>p.name===nm)){dup=true;return null;}const used=new Set(props.map(p=>p.id));let n=props.length+1;while(used.has('m'+n))n++;props.push({id:'m'+n,name:nm,about:'',objects:objs});return props;});
    note(dup?W('mine_exists'):ok?W('prop_saved',{名字:nm}):W('mine_failed'));drawPresets();}
  // 删了就没有了，撤销也管不到道具库：先问一句。问着的时候换了项目就不删（两个项目的道具编号会一样）
  async function askDropMine(p){const state=S;if(await confirmBox(W('mine_delete_q',{名字:p.name}),W('mine_delete'))&&state===S)await dropMine(p.id);}
  async function dropMine(id){if(!await writeMine(props=>props.filter(p=>p.id!==id)))note(W('mine_failed'));drawPresets();}
  // 一行提示（导入好了、名字不能用这类）：6 秒后自己收起；打开时的读不出、跳过了几样这类留着，直到换一场
  let noteTimer=0;
  // 工具栏「镜头视角」和小键盘 0：按下去找不到能看的镜头时，画面下方说下一步（原来什么反应都没有）
  function lookOrSay(){const was=!!S.looking;toggleLook();if(was||S.looking||!S.doc)return;const k=S.doc.cameras.length?'look_pick_camera':'look_need_camera';if(Wd()[k])note(W(k));}
  function note(text){const n={text};S.notice=n;drawNotice();clearTimeout(noteTimer);noteTimer=setTimeout(()=>{if(S.notice===n){S.notice=null;drawNotice();drawStage();}},6000);}
  // ---------- 画页面 ----------
  function build(){if(built)return;built=true;const h=o.host;h.classList.add('bm');h.replaceChildren();R.root=h;
    // 顶栏
    const top=el('header','bm-top');
    R.back=btn('bm-back','',W('back_tip'));R.back.innerHTML=I.back;R.back.append(el('span',null,W('back')));R.back.onclick=()=>{leave();if(o.back)o.back();};
    R.title=el('h1','bm-title',W('page_title'));
    R.pick=btn('bm-pick','',W('scene_pick_tip'));R.pickName=el('span','bm-pick-name');R.pick.append(R.pickName);R.pick.insertAdjacentHTML('beforeend',I.chev);R.pick.setAttribute('aria-haspopup','menu');R.pick.onclick=()=>toggleMenu();
    R.menu=el('div','bm-menu hidden');R.menu.setAttribute('role','menu');
    R.newBtn=btn('bm-btn',W('scene_new'));R.newBtn.onclick=()=>newScene().catch(fail);
    R.undo=btn('bm-icon','',W('undo_tip'));R.undo.innerHTML=I.undo;R.undo.onclick=undo;
    R.redo=btn('bm-icon','',W('redo_tip'));R.redo.innerHTML=I.redo;R.redo.onclick=redo;
    R.presetsBtn=btn('bm-btn',W('presets'));R.presetsBtn.onclick=()=>openPresets();
    R.lookOut=btn('bm-btn bm-out',W('render_look'),W('render_look_tip'));R.lookOut.onclick=()=>render('look').catch(fail);R.filmOut=btn('bm-btn bm-out bm-primary',W('render_film'),W('render_film_tip'));R.filmOut.onclick=()=>render('film').catch(fail);
    R.renderLine=el('span','bm-render hidden');R.renderLine.setAttribute('aria-live','polite');
    R.grow=el('span','bm-grow');R.act=el('span','bm-act');R.act.setAttribute('aria-live','polite');R.save=el('span','bm-save');
    R.keysBtn=btn('bm-icon','',W('keys_tip'));R.keysBtn.innerHTML=I.keys;R.keysBtn.onclick=()=>toggleKeys();
    const pickWrap=el('div','bm-pickwrap');pickWrap.append(R.pick,R.menu);
    // 和剪辑页同一个顺序：左边是这一场和存没存好，右边是工具，出片在最右
    top.append(R.back,R.title,pickWrap,R.newBtn,R.save,R.act,R.grow,R.renderLine,R.undo,R.redo,R.presetsBtn,R.keysBtn,R.lookOut,R.filmOut);
    // 中间三块
    const main=el('div','bm-main');
    const left=el('aside','bm-left');R.addBtn=btn('bm-btn bm-add','',null);R.addBtn.innerHTML=I.plus;R.addBtn.append(el('span',null,W('add')));R.addBtn.setAttribute('aria-haspopup','menu');R.addBtn.onclick=()=>toggleAdd();
    R.addMenu=el('div','bm-menu bm-addmenu hidden');R.addMenu.setAttribute('role','menu');
    {const b=btn('bm-mi',W('add_camera'));b.setAttribute('role','menuitem');b.dataset.kind='camera';b.onclick=()=>{R.addMenu.classList.add('hidden');addCamera();};R.addMenu.append(b);}   // 搭对话最先要人和镜头
    for(const k of KINDS_ADD){const b=btn('bm-mi',W('add_'+k));b.setAttribute('role','menuitem');b.dataset.kind=k;b.onclick=()=>{R.addMenu.classList.add('hidden');addKind(k);};R.addMenu.append(b);}
    {const b=btn('bm-mi',W('add_light'));b.setAttribute('role','menuitem');b.dataset.kind='light';b.onclick=()=>{R.addMenu.classList.add('hidden');addKind('light');};R.addMenu.append(b);}
    R.modelInput=el('input','hidden');R.modelInput.type='file';R.modelInput.accept='.obj,.glb';R.modelInput.onchange=()=>{const f=R.modelInput.files&&R.modelInput.files[0];R.modelInput.value='';importModel(f).catch(fail);};
    {const b=btn('bm-mi',W('add_model'),W('add_model_tip'));b.setAttribute('role','menuitem');b.dataset.kind='model';b.onclick=()=>{R.addMenu.classList.add('hidden');R.modelInput.click();};R.addMenu.append(b,R.modelInput);}
    const addWrap=el('div','bm-addwrap');addWrap.append(R.addBtn,R.addMenu);R.list=el('div','bm-list');R.list.setAttribute('role','tree');left.append(addWrap,R.list);
    const stage=el('div','bm-stage');R.stage=stage;R.gl=el('div','bm-gl');stage.append(R.gl);
    const tools=el('div','bm-tools');R.tools={};
    for(const [m,icon,tip] of [['select',I.select,'tool_select_tip'],['translate',I.move,'tool_move_tip'],['rotate',I.rotate,'tool_rotate_tip'],['scale',I.scale,'tool_scale_tip']]){const b=btn('bm-tool','',W(tip));b.innerHTML=icon;b.dataset.mode=m;b.onclick=()=>setMode(m);R.tools[m]=b;tools.append(b);}
    R.snapBtn=btn('bm-tool','',W('snap_tip'));R.snapBtn.innerHTML=I.magnet;R.snapBtn.setAttribute('aria-pressed','false');R.snapBtn.onclick=()=>{S.snap=!S.snap;view&&view.setSnap(S.snap);R.snapBtn.classList.toggle('on',S.snap);R.snapBtn.setAttribute('aria-pressed',String(S.snap));};tools.append(R.snapBtn);
    R.shadowBtn=btn('bm-tool','',W('shadow_tip'));R.shadowBtn.innerHTML=I.sun;R.shadowBtn.setAttribute('aria-pressed','false');R.shadowBtn.onclick=()=>{S.shadows=!S.shadows;view&&view.setShadows(S.shadows);R.shadowBtn.classList.toggle('on',S.shadows);R.shadowBtn.setAttribute('aria-pressed',String(S.shadows));};tools.append(R.shadowBtn);
    tools.append(el('span','bm-sep'));
    for(const [v,icon,tip] of [['persp',I.persp,'view_persp_tip'],['top',I.top,'view_top_tip'],['front',I.front,'view_front_tip'],['side',I.side,'view_side_tip']]){const b=btn('bm-tool','',W(tip));b.innerHTML=icon;b.dataset.view=v;b.onclick=()=>{if(S.looking){S.looking=false;stopPlay();view&&view.look(null);drawLooking();}view&&view.setView(v);};tools.append(b);}
    R.frameBtn=btn('bm-tool','',W('view_frame_tip'));R.frameBtn.innerHTML=I.frame;R.frameBtn.onclick=()=>view&&view.frame(S.sel);
    R.lookBtn=btn('bm-tool','',W('view_cam_tip'));R.lookBtn.innerHTML=I.cam;R.lookBtn.onclick=lookOrSay;tools.append(R.frameBtn,R.lookBtn);
    R.hint=el('div','bm-hint',W('nav_hint2'));R.looking=el('div','bm-looking hidden');R.notice=el('div','bm-notice hidden');R.notice.setAttribute('role','status');
    R.empty=el('div','bm-empty bm-first hidden');R.emptyT=el('h2',null,W('empty_title'));R.emptyB=el('p',null,W('empty_body'));const er=el('div','bm-empty-row');
    R.emptyNew=btn('bm-btn bm-primary',W('empty_new'));R.emptyNew.onclick=()=>newScene().catch(fail);R.emptyPre=btn('bm-btn',W('empty_preset'));R.emptyPre.onclick=async()=>{await newScene();if(S.doc)openPresets('scenes');};
    er.append(R.emptyNew,R.emptyPre);R.empty.append(R.emptyT,R.emptyB,er);
    R.nogl=el('div','bm-empty hidden');
    stage.append(tools,R.hint,R.looking,R.notice,R.empty,R.nogl);
    // 把 .obj、.glb 拖进画面就导入；别的文件不接（交给窗口原来的拖放）
    const modelFile=e=>{const f=e.dataTransfer&&e.dataTransfer.files&&e.dataTransfer.files[0];return f&&/\.(obj|glb)$/i.test(f.name)?f:null;};
    stage.addEventListener('dragover',e=>{if(e.dataTransfer&&[...(e.dataTransfer.types||[])].includes(DRAG_TYPE)&&S.doc&&!S.readOnly){e.preventDefault();e.stopPropagation();e.dataTransfer.dropEffect='copy';return;}const it=e.dataTransfer&&[...(e.dataTransfer.items||[])];if(it&&it.some(i=>i.kind==='file')&&S.doc&&!S.readOnly){e.preventDefault();e.stopPropagation();}});
    stage.addEventListener('drop',e=>{if(dragging&&e.dataTransfer&&[...(e.dataTransfer.types||[])].includes(DRAG_TYPE)){e.preventDefault();e.stopPropagation();const g=dragging;dragging=null;dropPreset(g.k,g.p,e.clientX,e.clientY);return;}const f=modelFile(e);if(!f||!S.doc)return;e.preventDefault();e.stopPropagation();importModel(f).catch(fail);});
    const right=el('aside','bm-right');R.props=el('div','bm-props');right.append(R.props);watchDown(R.props);
    main.append(left,stage,right);
    // 底下镜头串
    const foot=el('footer','bm-foot');const fh=el('div','bm-foot-hd');fh.append(el('span','bm-foot-title',W('shots_title')));
    R.play=btn('bm-icon bm-play','',W('play_tip'));R.play.innerHTML=I.play;R.play.onclick=play;R.time=el('span','bm-time');
    R.shotAdd=btn('bm-btn',W('shot_add'));R.shotAdd.onclick=addShot;R.shotDel=btn('bm-btn',W('shot_delete'));R.shotDel.onclick=delShot;
    R.scrub=el("input","bm-scrub");R.scrub.type="range";R.scrub.min="0";R.scrub.step="0.01";R.scrub.title=W("scrub_tip");R.scrub.setAttribute("aria-label",W("scrub_tip"));R.scrub.oninput=()=>seek(Number(R.scrub.value));
    fh.append(R.play,R.time,R.scrub,el('span','bm-grow'),R.shotAdd,R.shotDel);R.strip=el('div','bm-strip');R.shotProps=el('div','bm-shotprops');watchDown(R.shotProps);const fb=el('div','bm-foot-bd');fb.append(R.strip,R.shotProps);
    R.krow=el('div','bm-krow');R.klabel=el('span','bm-klabel');R.ktrack=el('div','bm-ktrack');R.khead=el('span','bm-khead');R.kempty=el('span','bm-kempty');R.kdel=btn('bm-btn bm-small',W('key_delete'));R.kdel.onclick=()=>delKey();
    R.ktrack.append(R.kempty,R.khead);R.krow.append(R.klabel,R.ktrack,R.kdel);R.ktrack.onpointerdown=e=>{if(e.target===R.ktrack||e.target===R.kempty||e.target===R.khead)seek(trackT(e.clientX));};
    foot.append(fh,R.krow,fb);
    R.keys=el('div','bm-keys hidden');R.presets=el('div','bm-drawer hidden');R.presets.setAttribute('role','complementary');
    R.sheet=el('div','bm-presets hidden');R.sheet.setAttribute('role','dialog');
    h.append(top,main,foot,R.keys,R.presets,R.sheet);
    try{view=root.PrevisView.create(R.gl,{camAt,loadModel:readModel,onPick:(id,add)=>{if(S.playing)return;select(id?[id]:[],add);},onJoint:(id,joint,deg)=>commit(M.setJoint(S.doc,id,joint,deg,S.t)),onTransform:transform});}
    catch(e){view=null;R.nogl.append(el('h2',null,W('open_failed')));R.nogl.classList.remove('hidden');}
    // 场次和「添加」两个下拉：点别处就收，不用再点一次原来的按钮
    // 键盘走出去（焦点到了别处）也一样，两个下拉不会同时开着
    const shutMenus=e=>{if(!R.menu.classList.contains('hidden')&&!pickWrap.contains(e.target))R.menu.classList.add('hidden');if(!R.addMenu.classList.contains('hidden')&&!addWrap.contains(e.target))R.addMenu.classList.add('hidden');};
    h.addEventListener('pointerdown',shutMenus,true);h.addEventListener('focusin',shutMenus);
    setMode('translate');}
  function setMode(m){S.mode=m;if(view)view.setMode(m);for(const [k,b] of Object.entries(R.tools||{})){b.classList.toggle('on',k===m);b.setAttribute('aria-pressed',String(k===m));}}
  function toggleMenu(){if(!R.menu.classList.contains('hidden')){R.menu.classList.add('hidden');return;}R.menu.replaceChildren();
    for(const sc of S.scenes){const b=btn('bm-mi'+(sc.name===S.name?' on':''),sc.name);b.setAttribute('role','menuitem');b.onclick=()=>{R.menu.classList.add('hidden');load(sc.name).catch(fail);};R.menu.append(b);}
    const nb=btn('bm-mi bm-mi-new',W('scene_new'));nb.onclick=()=>{R.menu.classList.add('hidden');newScene().catch(fail);};R.menu.append(nb);
    if(S.name&&S.doc){const rn=btn('bm-mi',W(S.gone?'scene_copy':'scene_rename'));rn.onclick=()=>{R.menu.classList.add('hidden');renameScene().catch(fail);};const dl=btn('bm-mi bm-mi-bad',W('scene_delete'));dl.onclick=()=>{R.menu.classList.add('hidden');deleteScene().catch(fail);};R.menu.append(rn,dl);}R.menu.classList.remove('hidden');}
  function toggleAdd(){R.addMenu.classList.toggle('hidden');}
  function drawAll(){if(!built)return;drawKeys();drawTop();drawRender();drawStage();drawList();drawProps();drawShots();drawShotProps();drawTime();drawPlay();drawSave();drawNotice();drawLooking();drawActivity();}
  function drawTop(){if(!built)return;R.pickName.textContent=S.name||W('page_title');R.pick.disabled=!S.scenes.length;R.undo.disabled=!S.undo.length||S.readOnly;R.redo.disabled=!S.redo.length||S.readOnly;R.presetsBtn.disabled=!S.doc||S.readOnly;}
  function drawStage(){const none=!S.doc&&!S.notice;R.empty.classList.toggle('hidden',!(none&&!S.scenes.length));R.addBtn.disabled=!S.doc||S.readOnly;R.shotAdd.disabled=!S.doc||S.readOnly;}
  function drawNotice(){if(!built)return;const n=S.notice;R.notice.classList.toggle('hidden',!n);if(n)R.notice.textContent=n.text||W(n.k,n.v);}
  // 顶栏放不下长句：不让写的只说哪里不对，原因和怎么办放在悬停的提示里
  const saveSaid=()=>!S.doc?{text:'',tip:''}:S.gone?{text:W('scene_gone'),tip:W('scene_gone')}:!S.failed?{text:W(S.saving||S.pending?'saving':'saved'),tip:''}:S.denied?{text:W('save_denied'),tip:S.why+W('save_denied_tip')}:{text:W('save_failed'),tip:W('save_failed')};
  function drawSave(){if(!built)return;const s=saveSaid();R.save.textContent=s.text;R.save.title=s.tip;R.save.classList.toggle('bad',!!S.failed);drawTop();}
  function drawActivity(){if(!built)return;const rows=o.seats?(o.seats()||[]):[];const ACTIVE={starting:1,working:1,checking:1,fixing:1};const busy=Array.isArray(rows)?rows.filter(r=>r&&ACTIVE[r.code]):[];
    const nm=seat=>(o.name&&o.name(seat))||'';let text='';const a=S.activity;
    if(a&&Date.now()-a.at<8000){text=a.merged?W('merged'):a.who&&nm(a.who)?W('member_changed',{称呼:nm(a.who),个数:a.n}):W('member_changed_unknown',{个数:a.n});}
    else if(busy.length&&nm(busy[0].seat))text=W('member_working',{称呼:busy.map(b=>nm(b.seat)).filter(Boolean).join('、')});
    R.act.textContent=text;R.act.classList.toggle('hidden',!text);}
  function drawLooking(){if(!built)return;const on=!!S.looking&&view&&view.looking;R.looking.classList.toggle('hidden',!on);R.lookBtn.classList.toggle('on',!!S.looking);R.lookBtn.setAttribute('aria-pressed',String(!!S.looking));
    if(on){const c=S.doc.cameras.find(x=>x.id===view.looking.camera);R.looking.textContent=W('looking_through',{镜头名:c?c.name:'',焦距:Math.round(view.looking.lens)});}R.hint.classList.toggle('hidden',!!S.looking);}
  // 左栏：物体按组缩进，镜头另一段
  function drawList(){if(!built)return;R.list.replaceChildren();if(!S.doc){return;}
    const kids=new Map();for(const x of S.doc.objects){const p=x.parent&&S.doc.objects.some(y=>y.id===x.parent)?x.parent:null;if(!kids.has(p))kids.set(p,[]);kids.get(p).push(x);}
    const byId=new Map(S.doc.objects.map(o=>[o.id,o]));for(const id of S.sel){for(let p=byId.get(id),n=0;p&&p.parent&&n<40;p=byId.get(p.parent),n++)S.listOpen.add(p.parent);}
    const row=(x,depth,cam)=>{const b=btn('bm-row'+(S.sel.includes(x.id)?' on':'')+(x.hidden?' dim':''),'');
      if(!cam&&kids.has(x.id)){const t=el('span','bm-twist'+(S.listOpen.has(x.id)?' on':''));t.setAttribute('aria-hidden','true');t.onclick=e=>{e.stopPropagation();if(S.listOpen.has(x.id))S.listOpen.delete(x.id);else S.listOpen.add(x.id);drawList();};b.append(t);b.setAttribute('aria-expanded',String(S.listOpen.has(x.id)));}b.setAttribute('role','treeitem');b.setAttribute('aria-selected',String(S.sel.includes(x.id)));b.dataset.id=x.id;b.style.paddingLeft=(8+Math.min(depth,12)*14)+'px';
      const k=el('span','bm-kind bm-k-'+(cam?'camera':(M.KINDS.includes(x.kind)?x.kind:'box')));const n=el('span','bm-row-name',x.name);b.append(k,n);if(x.locked)b.append(el('span','bm-lock'));
      b.onclick=e=>select([x.id],e.shiftKey||mod(e));b.ondblclick=()=>view&&view.frame([x.id]);return b;};
    R.list.append(el('div','bm-list-hd',W('list_objects')));
    // 平铺地走，不递归（层数已在 scene.js 里限到 32）
    const stack=(kids.get(null)||[]).slice().reverse().map(x=>[x,0]);let n=0;while(stack.length&&n<2000){const [x,d]=stack.pop();R.list.append(row(x,d,false));n++;const ch=S.listOpen.has(x.id)&&kids.get(x.id);if(ch)for(let i=ch.length-1;i>=0;i--)stack.push([ch[i],d+1]);}
    R.list.append(el('div','bm-list-hd',W('list_cameras')));for(const c of S.doc.cameras)R.list.append(row(c,0,true));
    const on=R.list.querySelector('.bm-row.on');if(on)on.scrollIntoView({block:'nearest'});
    if(!S.doc.objects.length&&!S.doc.cameras.length)R.list.append(el('p','bm-list-empty',W('list_empty')));}
  // 右栏属性
  // 输入框的 change 在失去焦点时才来，这时用户已经点了下一个框：马上存、马上重画会把那个框换掉，接着打的字就没了。
  // 所以改动等这一下点完再做（later），重画前后照「第几行、行里第几个」把焦点和选中还给新画出来的那个框（keepFocus）
  const later=fn=>setTimeout(fn,0);
  // 记下鼠标在右栏、镜头属性里最后按在哪个框上（第几行、行里第几个），重画时焦点丢了就还给它
  const ctlKey=(P,a)=>{const rows=[...P.querySelectorAll('.bm-prop')];const r=a.closest('.bm-prop');return {row:rows.indexOf(r),idx:r?[...r.querySelectorAll('input,select,textarea')].indexOf(a):-1};};
  let lastDown=null;
  function watchDown(P){P.addEventListener('pointerdown',e=>{const a=e.target&&e.target.closest&&e.target.closest('input,select,textarea');lastDown=a?{P,at:Date.now(),...ctlKey(P,a)}:null;},true);}
  function keepFocus(P,draw){const a=document.activeElement;let key=null,typed=null;
    if(a&&P.contains(a)&&/^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)){key=ctlKey(P,a);if(a.tagName==='INPUT'&&a.dataset.v!=null&&a.value!==a.dataset.v)typed=a.value;}   // 正在打、还没存的字
    else if(lastDown&&lastDown.P===P&&Date.now()-lastDown.at<1500)key=lastDown;
    draw();if(!key||key.row<0||key.idx<0)return;const r2=[...P.querySelectorAll('.bm-prop')][key.row];const b=r2&&[...r2.querySelectorAll('input,select,textarea')][key.idx];
    if(b){b.focus();if(typed!=null&&b.tagName==='INPUT'&&b.value!==typed){b.value=typed;return;}try{if(b.select&&b.tagName==='INPUT')b.select();}catch{}}}
  function numRow(label,vals,on,step,ax){const r=el('div','bm-prop');const lb=el('span','bm-prop-l',label);lb.title=label;r.append(lb);const box=el('div','bm-xyz');
    // 同一行几格共用 cur：连着打「数、Tab、数」时两格的改动都排在重画前面，各存各的旧整行会把前一格盖回去
    const cur=vals.slice();
    vals.forEach((v,i)=>{const inp=el('input','bm-num');inp.type='number';inp.step='any';inp.value=String(Math.round(v*100)/100);inp.dataset.v=inp.value;inp.setAttribute('aria-label',ax?W(ax+'_'+'xyz'[i]):label+' '+'XYZ'[i]);if(ax==='axis')inp.title=W('axis_hint_'+'xyz'[i]);
      inp.onchange=()=>{const n=Number(inp.value);if(inp.value===''||!Number.isFinite(n)){inp.value=String(v);return;}cur[i]=n;later(()=>on(cur.slice()));};box.append(inp);});r.append(box);return r;}
  function oneRow(label,v,on,step,min,max,tip){const r=el('div','bm-prop');const l=el('span','bm-prop-l',label);l.title=tip||label;r.append(l);const inp=el('input','bm-num bm-wide');inp.type='number';inp.step='any';if(min!=null)inp.min=String(min);if(max!=null)inp.max=String(max);
    inp.value=String(Math.round(v*100)/100);inp.dataset.v=inp.value;inp.setAttribute('aria-label',label);inp.onchange=()=>{const n=Number(inp.value);if(Number.isFinite(n))later(()=>on(n));else inp.value=String(v);};r.append(inp);return r;}
  // 小人的关节：选一个关节，三个数是绕三根轴的度数
  let jointNow='arm_r';
  function jointBox(x,now){const box=el('div','bm-prop bm-prop-col bm-sub');const head=btn('bm-sub-t bm-sub-toggle'+(S.jointOpen?' on':''),W('joints_title'));head.setAttribute('aria-expanded',String(!!S.jointOpen));head.onclick=()=>{S.jointOpen=!S.jointOpen;drawProps();};box.append(head);if(!S.jointOpen)return box;   // 默认收起
    const r1=el('div','bm-prop');r1.append(el('span','bm-prop-l',W('joint_pick')));const js=el('select','bm-input');js.setAttribute('aria-label',W('joint_pick'));
    for(const j of M.JOINTS){const op=el('option',null,W('j_'+j));op.value=j;if(j===jointNow)op.selected=true;js.append(op);}js.onchange=()=>{jointNow=js.value;drawProps();};r1.append(js);box.append(r1);
    const cur=((now&&now.joints)||{})[jointNow]||[0,0,0];const r2=numRow(W('joint_angle'),cur,v=>commit(M.setJoint(S.doc,x.id,jointNow,v,S.t)),5);r2.querySelector('.bm-prop-l').title=W('joint_angle_tip');box.append(r2);
    const rs=btn('bm-btn bm-small',W('joint_reset'));rs.disabled=S.readOnly||cur.every(v=>v===0);rs.onclick=()=>commit(M.setJoint(S.doc,x.id,jointNow,[0,0,0],S.t));
    const jv=btn('bm-btn bm-small'+(S.jointView?' on':''),W('joint_in_view'),W('joint_in_view_tip'));jv.setAttribute('aria-pressed',String(!!S.jointView));jv.disabled=S.readOnly;jv.onclick=()=>{S.jointView=!S.jointView;drawProps();};
    const row=el('div','bm-acts');row.append(rs,jv);box.append(row);return box;}
  // 走位：在拖条那一刻记下、删掉这一刻的、全清掉
  function trackBox(x){const box=el('div','bm-prop bm-prop-col bm-sub');box.append(el('span','bm-sub-t',W('track_title')));const n=x.keys?x.keys.length:0;
    box.append(el('span','bm-prop-v',n?W('track_n',{个数:n}):W('track_none')));const row=el('div','bm-acts');
    const add=btn('bm-btn bm-small',W('track_add'),W('track_add_tip'));add.onclick=()=>commit(M.addKey(S.doc,x.id,S.t));
    const del=btn('bm-btn bm-small',W('track_del'));del.disabled=M.keyAt(x,S.t)<0;del.onclick=()=>commit(M.delKey(S.doc,x.id,S.t));
    const clr=btn('bm-btn bm-small',W('track_clear'));clr.disabled=!n;clr.onclick=()=>commit(M.clearKeys(S.doc,x.id,S.t));
    row.append(add,del,clr);if(S.readOnly)for(const b of [add,del,clr])b.disabled=true;box.append(row);return box;}
  function syncJoint(){if(!view)return;const one=S.sel.length===1&&find(S.sel[0]);view.setJointEdit(S.jointView&&one&&one.kind==='person'&&!S.readOnly?{id:one.id,joint:jointNow}:null);}
  // 姿势名给人看时：走路循环的第二帧（cycle 非空）显示成它的 cycle（比如「走b」显示「走」），文件里的名字不改
  function poseLabel(name){const p=S.presets&&S.presets.poses.find(q=>q.name===name);return p&&p.cycle?p.cycle:name;}
  function drawProps(){if(!built)return;keepFocus(R.props,drawProps0);}
  function drawProps0(){syncJoint();const P=R.props;P.replaceChildren();if(!S.doc)return;const items=S.sel.map(find).filter(Boolean);
    if(!items.length){P.append(el('p','bm-props-none',W('props_none')));return;}
    const acts=el('div','bm-acts');const a=(k,fn,dis)=>{const b=btn('bm-btn bm-small',W(k));b.onclick=fn;b.disabled=!!dis||S.readOnly;acts.append(b);return b;};
    if(items.length>1){P.append(el('p','bm-props-many',W('props_many',{个数:items.length})));a('act_duplicate',dup);a('act_delete',del);a('act_group',grp,items.some(x=>isCam(x.id)));if(!items.every(x=>isCam(x.id)))a('act_ground',ground).title=W('act_ground_tip');a('act_hide',()=>toggle('hidden'));a('act_lock',()=>toggle('locked'));if(!items.every(x=>isCam(x.id))){const sp=a('act_save_prop',()=>saveProp().catch(fail));sp.title=W('act_save_prop_tip');}P.append(acts);return;}
    const x=items[0];const cam=isCam(x.id);const now=cam?null:M.objectAt(x,S.t);   // 有走位的东西显示拖条那一刻的样子
    const nr=el('div','bm-prop');nr.append(el('span','bm-prop-l',W('prop_name')));const ni=el('input','bm-input');ni.value=x.name;ni.maxLength=80;ni.onchange=()=>{const v=ni.value;later(()=>setProp(x.id,{name:v}));};ni.setAttribute('aria-label',W('prop_name'));nr.append(ni);P.append(nr);
    P.append(numRow(W('prop_pos'),now?now.pos:cam?(camAt(x.id,S.t)||x).pos:x.pos,v=>setProp(x.id,{pos:v}),0.1,'axis'));
    if(cam){const cn=camAt(x.id,S.t)||x;const rotNow=cn.look_at?M.lookRot([cn.look_at[0]-cn.pos[0],cn.look_at[1]-cn.pos[1],cn.look_at[2]-cn.pos[2]]).map(v=>Math.round(v*10)/10):(cn.rot||[90,0,0]);P.append(numRow(W('prop_rot'),rotNow,v=>setProp(x.id,{rot:v}),5,'rotate'));
      P.append(oneRow(W('prop_lens'),cn.lens,v=>setProp(x.id,{lens:v}),1,4,1200,W('prop_lens_tip')));
      const ch=btn('bm-btn bm-small',W('cam_here'),W('cam_here_tip'));ch.onclick=camHere;ch.disabled=S.readOnly||!!S.looking;P.append(ch);
      if(Wd().frame_two&&S.doc.objects.filter(o=>o.kind==='person').length>=2)P.append(el('p','bm-prop-note',W('frame_two')));}
    else{P.append(numRow(W('prop_rot'),now.rot,v=>setProp(x.id,{rot:v}),5,'rotate'));
      if(x.size)P.append(numRow(W('prop_size'),x.size,v=>setProp(x.id,{size:v})));
      if(x.kind==='stairs')P.append(oneRow(W('prop_steps'),x.steps||5,v=>setProp(x.id,{steps:v}),1,2,100));
      if(x.kind==='arch'){const op=x.opening||[0.9,2.1];const r2=numRow(W('prop_opening'),[op[0],op[1],0],v=>setProp(x.id,{opening:[v[0],v[1]]}));const ins=r2.querySelectorAll('input');ins[2].remove();r2.querySelector('.bm-xyz').style.gridTemplateColumns='repeat(2,1fr)';P.append(r2);}
      if(x.kind==='model'&&x.file){const fr=el('div','bm-prop');fr.append(el('span','bm-prop-l',W('prop_file')),el('span','bm-prop-v bm-file',x.file.split('/').pop()));fr.title=x.file;P.append(fr);}
      if(x.kind==='person'){P.append(oneRow(W('prop_height'),x.height,v=>setProp(x.id,{height:v}),0.05,0.1,10));
        const pr=el('div','bm-prop');pr.append(el('span','bm-prop-l',W('prop_pose')));const sel=el('select','bm-input');const allPoses=(S.presets&&S.presets.poses)||[];const poses=allPoses.filter(p=>!p.cycle);
        const pose=now.pose!=null?now.pose:x.pose;if(pose&&!poses.some(p=>p.name===pose)){const op=el('option',null,poseLabel(pose));op.value='';sel.append(op);}
        for(const p of poses){const op=el('option',null,p.name);op.value=p.id;if(p.name===pose)op.selected=true;sel.append(op);}
        sel.onchange=()=>{const p=poses.find(q=>q.id===sel.value);if(p)commit(M.editAt(S.doc,x.id,{joints:p.joints,pose:p.name},S.t));};sel.setAttribute('aria-label',W('prop_pose'));pr.append(sel);P.append(pr);P.append(jointBox(x,now));}
      if(x.kind==='light'){const L=x.light||{type:'sun',power:1};const tr=el('div','bm-prop');tr.append(el('span','bm-prop-l',W('prop_light_type')));const ts=el('select','bm-input');ts.setAttribute('aria-label',W('prop_light_type'));
        for(const t of ['sun','point','spot']){const op=el('option',null,W('light_'+t));op.value=t;if(t===L.type)op.selected=true;ts.append(op);}ts.onchange=()=>setProp(x.id,{light:{type:ts.value}});tr.append(ts);P.append(tr);
        P.append(oneRow(W('prop_power'),L.power,v=>setProp(x.id,{light:{power:v}}),0.1,0,3));}
      if(x.kind!=='group'){const cr=el('div','bm-prop');cr.append(el('span','bm-prop-l',W('prop_color')));const ci=el('input','bm-color');ci.type='color';ci.value=(x.kind==='light'&&x.light?x.light.color:x.color)||'#c8c8c8';ci.onchange=()=>setProp(x.id,x.kind==='light'?{light:{color:ci.value}}:{color:ci.value});ci.setAttribute('aria-label',W('prop_color'));cr.append(ci);P.append(cr);}}
    if(!cam)P.append(trackBox(x));
    a('act_duplicate',dup);a('act_delete',del);if(!cam)a('act_ground',ground).title=W('act_ground_tip');if(!cam){if(x.kind==='group')a('act_ungroup',ungrp);else a('act_group',grp);}a('act_hide',()=>toggle('hidden'));a('act_lock',()=>toggle('locked'));if(!cam&&(x.kind==='group'||x.kind!=='person')){const sp=a('act_save_prop',()=>saveProp().catch(fail));sp.title=W('act_save_prop_tip');}P.append(acts);
    if(S.readOnly)for(const i of P.querySelectorAll('input,select'))i.disabled=true;}
  // 镜头串：每镜一块，宽窄按时长
  function drawShots(){if(!built)return;R.strip.replaceChildren();R.shotDel.disabled=!curShot()||S.readOnly;if(!S.doc)return;const shots=S.doc.shots;if(!shots.length){R.strip.append(el('p','bm-strip-empty',W('shots_empty')));R.shotDel.disabled=true;return;}
    const tot=M.total(S.doc)||1;R.shotDel.disabled=!curShot()||S.readOnly;
    shots.forEach((s,i)=>{const b=btn('bm-shot'+(s.id===S.shot?' on':''),'');b.dataset.id=s.id;b.style.flexGrow=String(Math.max(0.2,s.duration/tot*10));
      const cam=S.doc.cameras.find(c=>c.id===s.camera);b.append(el('span','bm-shot-name',s.name),el('span','bm-shot-sub',Wd().shot_card_sub?W('shot_card_sub',{镜头名:cam?cam.name:'',秒数:Math.round(s.duration*10)/10}):(cam?cam.name:'')+' · '+(Math.round(s.duration*10)/10)));
      if(s.keys&&s.keys.length>1)b.append(el('span','bm-shot-mv'));b.append(el('span','bm-shot-edge'));b.title=(Wd().shot_start?W('shot_start',{秒数:Math.round(shots.slice(0,i).reduce((a,q)=>a+q.duration,0)*10)/10})+'\n':'')+W('shot_block_tip');stripDrag(b,s);R.strip.append(b);});}
  // 镜头串上拖：按住一块左右拖排顺序；按住右边缘拖改时长（0.1 秒一档）；没怎么动就是点，跳到这一镜
  function stripDrag(b,s){b.onpointerdown=e=>{if(e.button!==0||S.readOnly)return;const rect=b.getBoundingClientRect();const edge=e.target.classList.contains('bm-shot-edge')||e.clientX>rect.right-12;S.lastDrag={edge,x:e.clientX,right:rect.right};const x0=e.clientX;let moved=false,to=null,dur=s.duration;
    const pxPerSec=rect.width/Math.max(0.04,s.duration);e.preventDefault();const sub=b.querySelector('.bm-shot-sub');const blocks=[...R.strip.querySelectorAll('.bm-shot')];
    const move=ev=>{const dx=ev.clientX-x0;S.lastDrag.moves=(S.lastDrag.moves||0)+1;S.lastDrag.dx=dx;if(!moved&&Math.abs(dx)<5)return;moved=true;
      if(edge){dur=Math.max(0.1,Math.min(600,Math.round((s.duration+dx/pxPerSec)*10)/10));sub.textContent=Wd().shot_card_dur?W('shot_card_dur',{秒数:dur.toFixed(1)}):dur.toFixed(1);b.classList.add('resizing');return;}
      b.classList.add('dragging');b.style.transform='translateX('+dx+'px)';to=blocks.filter(x=>x!==b).filter(x=>{const r=x.getBoundingClientRect();return ev.clientX>r.left+r.width/2;}).length;
      blocks.forEach((x,i)=>x.classList.toggle('drop-before',x!==b&&blocks.filter(y=>y!==b).indexOf(x)===to));};
    let done=false;const up=()=>{if(done)return;done=true;S.lastDrag.up={moved,dur};window.removeEventListener('pointermove',move,true);window.removeEventListener('pointerup',up,true);window.removeEventListener('pointercancel',up,true);b.style.transform='';blocks.forEach(x=>x.classList.remove('drop-before','dragging','resizing'));
      if(!moved){seekShot(s.id);return;}if(edge){if(dur!==s.duration)commit(M.setShot(S.doc,s.id,{duration:dur}));else drawShots();return;}
      const i=S.doc.shots.findIndex(x=>x.id===s.id);if(to!=null&&to!==i)commit(M.moveShot(S.doc,s.id,to));else drawShots();};
    window.addEventListener('pointermove',move,true);window.addEventListener('pointerup',up,true);window.addEventListener('pointercancel',up,true);};}
  function drawShotProps(){if(!built)return;keepFocus(R.shotProps,drawShotProps0);}
  function drawShotProps0(){const P=R.shotProps;P.replaceChildren();const s=curShot();if(!s)return;
    const nr=el('div','bm-prop');nr.append(el('span','bm-prop-l',W('prop_name')));const ni=el('input','bm-input');ni.value=s.name;ni.maxLength=80;ni.onchange=()=>commit(M.setShot(S.doc,s.id,{name:ni.value}));nr.append(ni);P.append(nr);
    const cr=el('div','bm-prop');cr.append(el('span','bm-prop-l',W('shot_camera')));const cs=el('select','bm-input');for(const c of S.doc.cameras){const op=el('option',null,c.name);op.value=c.id;if(c.id===s.camera)op.selected=true;cs.append(op);}
    if(!S.doc.cameras.some(c=>c.id===s.camera)){const op=el('option',null,'');op.value='';op.selected=true;cs.prepend(op);}cs.onchange=()=>{if(cs.value)commit(M.setShot(S.doc,s.id,{camera:cs.value}));};cr.append(cs);P.append(cr);
    P.append(oneRow(W('shot_duration'),s.duration,v=>commit(M.setShot(S.doc,s.id,{duration:v})),0.1,0.04,600));
    const mv=el('div','bm-prop bm-prop-col');mv.append(el('span','bm-prop-l',W('shot_move')));const n=s.keys&&s.keys.length>1?s.keys.length:0;
    mv.append(el('span','bm-prop-v',n?W('shot_keys_n',{个数:n})+(s.move?' · '+s.move:''):W('shot_still')));const row=el('div','bm-acts');
    for(const [k,fn] of [['shot_key_here',()=>shotKeyHere(s)],['shot_key_start',()=>shotKey(false)],['shot_key_end',()=>shotKey(true)],['shot_key_clear',()=>commit(M.clearShotKeys(S.doc,s.id))]]){const b=btn('bm-btn bm-small',W(k),k==='shot_key_here'?W('shot_key_here_tip'):null);b.onclick=fn;b.disabled=S.readOnly||(k==='shot_key_clear'&&!n);row.append(b);}
    mv.append(row);P.append(mv);if(S.readOnly)for(const i of P.querySelectorAll('input,select,button'))i.disabled=true;}
  // 拖条的长度：镜头串总长和走位最晚那一刻，取大的，至少 5 秒
  const span=()=>S.doc?Math.max(M.total(S.doc),M.lastKey(S.doc),5):5;
  // ---------- 点轨：选中一个人或东西时画它的走位点；不然画镜头串当前这一镜的机位点 ----------
  // S.keySel={kind:'obj'|'shot', id, t}（t 是这个点自己的时间：走位点是整场秒数，机位点是镜内秒数）
  function keySource(){if(!S.doc)return null;const one=S.sel.length===1?find(S.sel[0]):null;
    if(one&&!isCam(one.id))return {kind:'obj',id:one.id,name:one.name,off:0,keys:(one.keys||[]).map(k=>k.t),lo:0,hi:span()};
    const s=curShot();if(!s)return null;const i=S.doc.shots.findIndex(x=>x.id===s.id);const off=M.shotStart(S.doc,i);return {kind:'shot',id:s.id,name:s.name,off,keys:s.keys&&s.keys.length>1?s.keys.map(k=>k.t):[],lo:off,hi:off+s.duration};}
  const trackT=x=>{const r=R.ktrack.getBoundingClientRect();return Math.max(0,Math.min(1,(x-r.left)/Math.max(1,r.width)))*span();};
  function drawKhead(){if(!R.khead)return;R.khead.style.left=(S.t/span()*100)+'%';}
  function drawKeys(){if(!built||!R.ktrack)return;for(const m of [...R.ktrack.querySelectorAll('.bm-kmark,.bm-kspan')])m.remove();const src=keySource();
    if(S.keySel&&(!src||S.keySel.kind!==src.kind||S.keySel.id!==src.id||!src.keys.some(t=>Math.abs(t-S.keySel.t)<M.KEY_EPS)))S.keySel=null;
    R.krow.classList.toggle('hidden',!S.doc);if(!src){R.klabel.textContent='';R.kempty.textContent='';R.kdel.disabled=true;drawKhead();return;}
    R.klabel.textContent=W(src.kind==='obj'?'track_label_obj':'track_label_shot',{名字:src.name,镜名:src.name});R.klabel.title=R.klabel.textContent;
    R.kempty.textContent=src.keys.length?'':W(src.kind==='obj'?'track_empty_obj':'track_empty_shot');
    if(src.kind==='shot'){const sp=el('span','bm-kspan');sp.style.left=(src.lo/span()*100)+'%';sp.style.width=((src.hi-src.lo)/span()*100)+'%';R.ktrack.prepend(sp);}
    for(const t of src.keys){const m=el('span','bm-kmark'+(S.keySel&&Math.abs(S.keySel.t-t)<M.KEY_EPS?' on':''));m.style.left=((src.off+t)/span()*100)+'%';m.title=W('key_marker_tip');m.setAttribute('role','button');m.setAttribute('aria-label',W('key_marker_tip'));
      m.onpointerdown=e=>keyDrag(e,src,t,m);R.ktrack.append(m);}
    R.kdel.disabled=!S.keySel||S.readOnly;drawKhead();}
  // 拖一个点：左右拖改时间（机位点限在这一镜里），没怎么动就是点它：跳到那一刻、选中这个点
  function keyDrag(e,src,t,m){if(e.button!==0)return;e.preventDefault();e.stopPropagation();const x0=e.clientX;let moved=false,to=src.off+t;
    const move=ev=>{if(!moved&&Math.abs(ev.clientX-x0)<4)return;moved=true;to=Math.max(src.lo,Math.min(src.hi,trackT(ev.clientX)));m.style.left=(to/span()*100)+'%';m.classList.add('drag');};
    const up=()=>{window.removeEventListener('pointermove',move,true);window.removeEventListener('pointerup',up,true);
      if(!moved||S.readOnly){S.keySel={kind:src.kind,id:src.id,t};seek(src.off+t);drawKeys();return;}
      const nt=Math.round((to-src.off)*100)/100;const d=src.kind==='obj'?M.moveKey(S.doc,src.id,t,nt):M.moveShotKey(S.doc,src.id,t,nt);
      if(d!==S.doc){S.keySel={kind:src.kind,id:src.id,t:nt};commit(d);seek(src.off+nt);}else drawKeys();};
    window.addEventListener('pointermove',move,true);window.addEventListener('pointerup',up,true);}
  function delKey(){const k=S.keySel;if(!k||S.readOnly)return;const d=k.kind==='obj'?M.delKey(S.doc,k.id,k.t):M.delShotKey(S.doc,k.id,k.t);S.keySel=null;if(d!==S.doc)commit(d);else drawKeys();}
  // 在拖条这一刻记一个机位点：拖条要在这一镜里，记的是镜头这一刻的样子
  function shotKeyHere(s){const i=S.doc.shots.findIndex(x=>x.id===s.id);const off=M.shotStart(S.doc,i);const local=S.t-off;if(local<-1e-6||local>s.duration+1e-6){note(W('shot_key_outside'));return;}
    const cam=S.doc.cameras.find(c=>c.id===s.camera);if(!cam)return;const st=camAt(cam.id,S.t)||{pos:cam.pos,look_at:cam.look_at||null,rot:cam.look_at?null:cam.rot,lens:cam.lens,roll:cam.roll||0};
    S.keySel={kind:'shot',id:s.id,t:Math.max(0,Math.min(s.duration,local))};commit(M.addShotKeyAt(S.doc,s.id,local,st));}
  function seek(t){if(!S.doc)return;if(S.playing)stopPlay();S.t=Math.max(0,Math.min(span(),t));const a=S.doc.shots.length?M.shotAt(S.doc,S.t):null;if(a&&a.shot.id!==S.shot){S.shot=a.shot.id;drawShots();drawShotProps();}
    if(view)view.setTime(S.t);if(S.looking==='shot')lookNow();drawTime();drawProps();drawKeys();}
  function drawTime(){if(!built)return;drawKhead();const tot=S.doc?M.total(S.doc):0;if(R.scrub){R.scrub.max=String(span());if(document.activeElement!==R.scrub||S.playing)R.scrub.value=String(S.t);R.scrub.disabled=!S.doc;}R.time.textContent=W('time_total',{当前:(Math.round(S.t*10)/10).toFixed(1),总长:tot.toFixed(1)});}
  function drawPlay(){if(!built)return;R.play.innerHTML=S.playing?I.pause:I.play;R.play.disabled=!S.doc||!S.doc.shots.length;R.play.setAttribute('aria-pressed',String(S.playing));}
  // 预设面板
  let prTab='scenes';
  function openPresets(tab){if(!S.doc)return;if(tab)prTab=tab;R.presets.classList.remove('hidden');drawPresets();}
  function closePresets(){R.presets.classList.add('hidden');}
  // 预设库：顶上搜索框（打字只重画下面的列表，框不丢焦点）；不搜时道具按分类一组一组，组能收起展开；搜时所有能拖的一起搜
  let prQ='';const prOpen=new Map();
  function drawPresets(){if(!built||R.presets.classList.contains('hidden'))return;const P=R.presets;P.replaceChildren();const card=el('div','bm-pr-card');
    const hd=el('div','bm-pr-hd');hd.append(el('h2',null,W('presets_title')));const x=btn('bm-btn',W('close'));x.onclick=closePresets;hd.append(x);
    const sr=el('div','bm-pr-search');const si=el('input','bm-input');si.type='search';si.value=prQ;si.placeholder=W('preset_search_ph');si.setAttribute('aria-label',W('preset_search_label'));si.maxLength=40;
    const sc=btn('bm-icon bm-pr-clear','',W('preset_search_clear'));sc.innerHTML='<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 6l8 8M14 6l-8 8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
    si.oninput=()=>{prQ=si.value;sc.classList.toggle('hidden',!prQ);drawPresetList();};sc.onclick=()=>{prQ='';si.value='';sc.classList.add('hidden');drawPresetList();si.focus();};sc.classList.toggle('hidden',!prQ);sr.append(si,sc);R.prSearch=si;
    const tabs=el('div','bm-tabs');tabs.setAttribute('role','tablist');for(const t of ['scenes','shapes','poses','rigs','moves','mine']){const b=btn('bm-tab'+(t===prTab?' on':''),W('tab_'+t));b.setAttribute('role','tab');b.setAttribute('aria-selected',String(t===prTab));b.onclick=()=>{prTab=t;drawPresets();};tabs.append(b);}
    R.prHints=el('div','bm-pr-hints');R.prNote=el('p','bm-pr-note hidden');R.prNote.setAttribute('role','alert');R.prList=el('div','bm-pr-list');R.prTabs=tabs;
    card.append(hd,sr,tabs,R.prHints,R.prNote,R.prList);P.append(card);drawPresetList();}
  function presetRow(k,p){const r=el('div','bm-pr-item');const t=el('div','bm-pr-t');t.append(el('b',null,p.name));if(p.about)t.append(el('span',null,p.about));const ap=btn('bm-btn bm-small',W('preset_apply'));ap.onclick=()=>applyPreset(k,p);r.append(t,ap);
    if(k!=='rigs'&&k!=='moves'){r.draggable=true;r.classList.add('bm-drag');r.ondragstart=e=>{dragging={k,p};e.dataTransfer.setData(DRAG_TYPE,k);e.dataTransfer.effectAllowed='copy';};r.ondragend=()=>{dragging=null;};}
    if(k==='mine'){const dl=btn('bm-btn bm-small',W('mine_delete'));dl.onclick=()=>askDropMine(p).catch(fail);r.append(dl);}return r;}
  // 一组：标题带件数，点一下收起展开（记在 prOpen 里，换分页、重画都不丢）
  function presetGroup(list,key,name,rows,openDefault){const g=el('div','bm-pr-group');const open=prOpen.has(key)?prOpen.get(key):openDefault;const h=btn('bm-pr-gh'+(open?' on':''),'',W('preset_group_toggle'));
    h.setAttribute('aria-expanded',String(open));h.append(el('span','bm-pr-gname',name),el('span','bm-pr-gcount',String(rows.length)));const body=el('div','bm-pr-gbody'+(open?'':' hidden'));for(const r of rows)body.append(r);
    h.onclick=()=>{const now=body.classList.contains('hidden');body.classList.toggle('hidden',!now);h.classList.toggle('on',now);h.setAttribute('aria-expanded',String(now));prOpen.set(key,now);};g.append(h,body);list.append(g);}
  function drawPresetList(){if(!R.prList)return;const list=R.prList,H=R.prHints;list.replaceChildren();H.replaceChildren();const pr=S.presets||{scenes:[],props:[],poses:[],rigs:[],moves:[]};const q=prQ.trim();
    const mine=((S.mine&&S.mine.props)||[]).map(p=>['mine',p]);R.prTabs.classList.toggle('hidden',!!q);
    if(q){// 搜：布景、道具、项目道具、形状、姿势里所有能拖的一起搜，照分类分组列
      const all=[...pr.scenes.map(p=>['scenes',{...p,category:p.category||W('tab_scenes')}]),...pr.props.map(p=>['props',p]),...mine.map(([k,p])=>[k,{...p,category:p.category||W('tab_mine')}]),
        ...shapeItems().map(p=>['shapes',{...p,category:W('tab_shapes')}]),...pr.poses.filter(p=>!p.cycle).map(p=>['poses',{...p,category:W('tab_poses')}])].filter(([,p])=>M.presetMatch(p,q));
      H.append(el('p','bm-pr-hint',all.length?W('preset_search_count',{个数:all.length,关键词:q}):''));if(!all.length){list.append(el('p','bm-pr-none',W('preset_search_none',{关键词:q})));return;}
      const groups=new Map();for(const it of all){const c=it[1].category||W('preset_group_other');if(!groups.has(c))groups.set(c,[]);groups.get(c).push(it);}
      for(const [c,its] of groups)presetGroup(list,'q:'+c,c,its.map(([k,p])=>presetRow(k,p)),true);return;}
    H.append(el('p','bm-pr-hint bm-pr-drag'+(prTab==='rigs'||prTab==='moves'||prTab==='poses'?' hidden':''),W('preset_drag_hint')));
    H.append(el('p','bm-pr-hint',W({scenes:'preset_scene_hint',shapes:'preset_shapes_hint',poses:'preset_pose_drop',rigs:'preset_rig_hint',moves:'preset_move_hint',mine:'mine_hint'}[prTab])));
    if(prTab==='poses')H.append(el('p','bm-pr-hint',W('preset_pose_hint')));
    if(prTab==='scenes'){// 布景一组，道具按分类一组一组（没分类的放最后），默认只展开第一组
      const groups=[];if(pr.scenes.length)groups.push(['scenes:',W('tab_scenes'),pr.scenes.map(p=>presetRow('scenes',p))]);const by=new Map();for(const p of pr.props){const c=p.category||'';if(!by.has(c))by.set(c,[]);by.get(c).push(p);}
      const cats=[...by.keys()].sort((a,b)=>(a==='')-(b===''));for(const c of cats)groups.push(['props:'+c,c||W('preset_group_other'),by.get(c).map(p=>presetRow('props',p))]);
      groups.forEach(([key,name,rows],i)=>presetGroup(list,key,name,rows,i===0));if(!groups.length)list.append(el('p','bm-pr-none',W('preset_none')));return;}
    const items=prTab==='mine'?mine:prTab==='shapes'?shapeItems().map(p=>['shapes',p]):pr[prTab].filter(p=>!p.cycle).map(p=>[prTab,p]);
    for(const [k,p] of items)list.append(presetRow(k,p));if(!items.length)list.append(el('p','bm-pr-none',W(prTab==='mine'?'mine_none':'preset_none')));}

  // 基本形状这一类：就是「添加」菜单里那些形状（小人在姿势那一类里拖）
  function shapeItems(){return KINDS_ADD.filter(k=>k!=='person').map(k=>({id:k,name:W('add_'+k),kind:k}));}
  // 拖进画面：松手的地方是放的位置（落在打到的那个面上，比如桌面；没打到东西就在地上）
  const DRAG_TYPE='application/x-creator-previs';let dragging=null;
  function dropPreset(k,p,cx,cy){if(k==='mine')k='props';if(!S.doc||S.readOnly||!view)return;const at2=view.dropAt(cx,cy);if(!at2)return;const pos=at2.pos;let d=S.doc,ids=[];
    if(k==='shapes'){const r=M.addObject(d,p.kind,W('kind_'+p.kind),pos);d=r.doc;ids=r.id?[r.id]:[];}
    else if(k==='props'){const r=M.addObjects(d,p.objects,pos,p.name);d=r.doc;ids=r.ids;}
    else if(k==='scenes'){const r=M.addObjects(d,(p.scene&&Array.isArray(p.scene.objects))?p.scene.objects:[],pos,p.name);d=r.doc;ids=r.ids;if(!S.doc.objects.length&&p.scene&&p.scene.world){const w=M.normalize({world:p.scene.world}).doc;if(w)d={...d,world:w.world};}}
    else if(k==='poses'){const hit=at2.id&&find(at2.id);if(hit&&hit.kind==='person'){d=M.editAt(d,hit.id,{joints:p.joints,pose:p.name},S.t);ids=[hit.id];}
      else{const r=M.addObject(d,'person',W('kind_person'),pos,{pose:p.name,joints:JSON.parse(JSON.stringify(p.joints||{}))});d=r.doc;ids=r.id?[r.id]:[];}}
    if(d===S.doc)return;const fresh=ids.some(id=>!find(id));if(k==='scenes')ids=[];commit(d,ids);const o=ids[0]&&find(ids[0]);if(o&&fresh)note(W('dropped',{名字:o.name}));}   // 给已有的小人换姿势不说「放好了」
  // 快捷键一览
  const KEYS=[['k_orbit','左键拖'],['k_pan','右键 / 中键拖'],['k_zoom','滚轮'],['k_select','点 / Shift + 点'],['k_move','G'],['k_rotate','R'],['k_scale','S'],['k_dup','Shift + D'],['k_del','Delete / X'],['k_group','Ctrl + G'],['k_ungroup','Ctrl + Shift + G'],
    ['k_undo','Ctrl + Z'],['k_redo','Ctrl + Shift + Z / Ctrl + Y'],['k_frame','F'],['k_views','Num 7 / 1 / 3'],['k_cam','Num 0'],['k_cam_here','Ctrl + Alt + Num 0'],['k_play','Space'],['k_esc','Esc']];
  function toggleKeys(){const K=R.keys;if(!K.classList.contains('hidden')){K.classList.add('hidden');return;}R.menu.classList.add('hidden');R.addMenu.classList.add('hidden');K.replaceChildren();const card=el('div','bm-keys-card');const hd=el('div','bm-pr-hd');hd.append(el('h2',null,W('keys_title')));const x=btn('bm-btn',W('close'));x.onclick=()=>K.classList.add('hidden');hd.append(x);
    const tb=el('div','bm-keys-list');for(const [k,key] of KEYS){tb.append(el('kbd',null,MAC?MAC.say(key).replace(/Num /g,''):key),el('span',null,W(k)));}card.append(hd,tb);K.append(card);K.classList.remove('hidden');}
  // ---------- 键盘 ----------
  function keydown(e){if(!visible||!built||o.host.classList.contains('hidden'))return;const tg=e.target;if(tg&&(tg.tagName==='INPUT'||tg.tagName==='SELECT'||tg.tagName==='TEXTAREA'||tg.isContentEditable))return;
    if(e.key==='Escape'&&(!R.menu.classList.contains('hidden')||!R.addMenu.classList.contains('hidden'))){const b=R.menu.classList.contains('hidden')?R.addBtn:R.pick;R.menu.classList.add('hidden');R.addMenu.classList.add('hidden');b.focus({preventScroll:true});e.preventDefault();return;}
    if([[R.menu,R.pick],[R.addMenu,R.addBtn]].some(([m,b])=>!m.classList.contains('hidden')&&[m,b].some(x=>x&&x.contains(tg))))return;   // 焦点在展开的下拉里：Delete、空格、字母键都不落到底下的场景上
    if(e.key==='Escape'&&!R.presets.classList.contains('hidden')&&!R.root.querySelector('.bm-ask')){closePresets();e.preventDefault();return;}   // 预设库停在边上不挡画面，开着时快捷键照常
    if(!R.keys.classList.contains('hidden')||!R.sheet.classList.contains('hidden')||R.root.querySelector('.bm-ask')){if(e.key==='Escape'){closePresets();R.keys.classList.add('hidden');R.sheet.classList.add('hidden');e.preventDefault();}return;}
    // 苹果键盘的删除键报 Backspace；笔记本没有小键盘，上面一排的 0、1、3、7 当小键盘用
    const k=MAC&&e.key==='Backspace'?'Delete':e.key,c=MAC?String(e.code).replace(/^Digit(?=[0137]$)/,'Numpad'):e.code,ctrl=MAC?mod(e):e.ctrlKey||e.metaKey;let done=true;
    if(ctrl&&!e.shiftKey&&(k==='z'||k==='Z'))undo();
    else if(ctrl&&((e.shiftKey&&(k==='z'||k==='Z'))||k==='y'||k==='Y'))redo();
    else if(ctrl&&e.shiftKey&&(k==='g'||k==='G'))ungrp();
    else if(ctrl&&(k==='g'||k==='G'))grp();
    else if(ctrl&&e.altKey&&c==='Numpad0')camHere();
    else if(ctrl)done=false;
    else if(e.shiftKey&&(k==='d'||k==='D'))dup();
    else if(k==='Delete'&&S.keySel)delKey();
    else if(k==='Delete'||k==='x'||k==='X')del();
    else if(k==='q'||k==='Q')setMode('select');
    else if(k==='g'||k==='G')setMode('translate');
    else if(k==='r'||k==='R')setMode('rotate');
    else if(k==='s'||k==='S')setMode('scale');
    else if(k==='f'||k==='F'||c==='NumpadDecimal')view&&view.frame(S.sel);
    else if(c==='Numpad7'||c==='Numpad1'||c==='Numpad3'){if(S.looking){S.looking=false;stopPlay();view&&view.look(null);drawLooking();}view&&view.setView({Numpad7:'top',Numpad1:'front',Numpad3:'side'}[c]);}
    else if(c==='Numpad0')lookOrSay();
    else if(k===' ')play();
    else if(k==='Escape'){if(S.playing)stopPlay();else if(S.looking)toggleLook();else select([]);}
    else done=false;
    if(done){e.preventDefault();e.stopPropagation();}}
  // ---------- 给入口和自查用 ----------
  function pendingScenes(){
    return [...drafts.values(),S].filter(dirty).map(s=>({
      folder:s.folder,name:s.name,text:M.serialize(s.doc),
      why:s.gone?'找不到原场景文件，可能已改名或移走。':s.saving||s.pending?'保存还没完成。':s.why||'没能写入项目文件夹。'
    }));
  }
  async function prepareQuit(){
    const state=S,active=document.activeElement;
    if(active&&o.host?.contains(active))active.blur();
    if(S.failed&&!S.gone&&!S.saving&&!saveTimer)queueSave();
    await settle();
    return state===S&&!dirty(S)&&!saveTimer&&![...drafts.values()].some(dirty);
  }
  root.PrevisPage={attach,open,leave,forget,prepareQuit,pendingScenes,pause:stopPlay,get visible(){return visible;},
    _test:{state:()=>S,saveSaid,view:()=>view,select,addKind,addCamera,del,dup,grp,ungrp,undo,redo,setProp,play,stopPlay,toggleLook,addShot,shotKey,seekShot,applyPreset,openPresets,tick,flush,commit,setMode,load,newScene,seek,ground,render,renameScene,dropPreset,shapeItems,delKey,shotKeyHere,keyDrag,importModel,readModel,deleteScene,saveProp,loadMine,confirmBox}};
})(window);
