// 剪辑页的面板排布。
// 只管面板放在哪：素材、播放器、AI 对话、调整（选中片段的属性和成员动态）、时间线五块。面板里面的东西照旧由 page.js 管，这里只整块搬元素。
// 排布是一份小数据（见 PRESETS），存在这台电脑的页面设置里（localStorage，和预览画质一样），读坏了回默认。
//   top / bottom：上半截、下半截从左到右的几栏，每栏 {p:[面板,…], w:占这一排的百分比（不写就是撑满剩下的）, f:[竖着叠时各占几份]}；
//   left / right：从顶到底的一整栏（同样的栏），没有就是 null；
//   float：浮在上面的面板 {面板:{x,y,w,h}}（像素，相对面板区左上角）；hide：收起的面板；
//   join：true 时调整面板不单独占地方，和原来一样出在 AI 对话下面（只有「默认」是这样）。
// 拖面板标题左边的把手换位置：拖到一栏的边上就停靠在那一边（落点先亮出来），拖到面板区左右边缘新开一整栏，拖到别处就浮出来；
// 浮着的小窗靠近边缘和别的小窗时会吸过去。真的系统窗口没做：主窗口不许开新窗口，对话要走主窗口的会话。
(function(root){
  'use strict';
  // 界面上的字都在这里
  const WORDS={
    title:{lib:'素材',view:'播放器',chat:'AI 对话',props:'调整',tl:'时间线'},
    btn:'排布',btnTip:'换一种面板排布，或者恢复默认',
    presets:{
      classic:['默认','对话在右上，选中片段时调整面板显示在对话下面'],
      side:['对话靠右','调整面板在右上，对话单独占最右一栏'],
      below:['对话在下','调整面板在右上，对话放在时间线旁边'],
      float:['对话浮窗','对话变成能拖动的小窗，别的面板照常排'],
      focus:['专心剪','收起对话，调整面板在右上'],
    },
    custom:'自己排的',
    panels:'面板',show:'显示',hide:'收起',reset:'恢复默认排布',
    hint:'拖面板标题左边的把手换位置：拖到边上拼一起，拖到空处变浮窗。',
    grip:'按住拖动换位置，点一下看更多',
    floatOut:'变成浮窗',dockBack:'放回去',collapse:'收起',
    propsEmpty:'在时间线上选中片段或转场，就在这里调。点播放器下面的画面尺寸，可以改草稿参数。',
    dropHere:'放到这里',floatHere:'松手就浮在这里',
  };
  const IDS=['lib','view','chat','props','tl'];
  const HIDEABLE=new Set(['lib','chat','props']);   // 播放器和时间线不收起、不浮出（剪辑页离不开它们，全屏预览也靠播放器停靠着）
  const KEY='viola.cut.layout';
  const col=(p,w)=>w==null?{p}:{p,w};
  const base=()=>({v:1,join:false,top:[col(['lib'],24),col(['view']),col(['props'],24)],bottom:[col(['tl'])],left:null,right:null,float:{},hide:[]});
  const PRESETS={
    classic:()=>({v:1,join:true,top:[col(['lib'],25),col(['view']),col(['chat'],25)],bottom:[col(['tl'])],left:null,right:null,float:{},hide:[]}),
    side:()=>Object.assign(base(),{right:col(['chat'],22)}),
    below:()=>Object.assign(base(),{bottom:[col(['tl']),col(['chat'],28)]}),
    float:()=>Object.assign(base(),{float:{chat:{x:-1,y:-1,w:340,h:440}}}),
    focus:()=>Object.assign(base(),{hide:['chat']}),
  };
  const ORDER=['classic','side','below','float','focus'];
  const clone=x=>JSON.parse(JSON.stringify(x));
  const num=(v,lo,hi)=>{v=Number(v);return Number.isFinite(v)?Math.max(lo,Math.min(hi,v)):null;};

  // ---- 排布数据：整理、找、拿走、放下（不碰页面，单测直接用） ----
  function cols(L){const out=[];for(const z of ['top','bottom'])(L[z]||[]).forEach((c,i)=>out.push({z,i,c}));for(const z of ['left','right'])if(L[z])out.push({z,i:0,c:L[z]});return out;}
  function where(L,id){
    for(const {z,i,c} of cols(L)){const k=c.p.indexOf(id);if(k>=0)return {z,i,k};}
    if(L.float&&L.float[id])return {float:true};
    if((L.hide||[]).includes(id))return {hide:true};
    if(id==='props'&&L.join)return {join:true};
    return null;}
  function prune(L){
    for(const z of ['top','bottom'])L[z]=(L[z]||[]).filter(c=>c.p.length);
    for(const z of ['left','right'])if(L[z]&&!L[z].p.length)L[z]=null;
    for(const c of cols(L).map(x=>x.c))if(c.f&&c.f.length!==c.p.length)delete c.f;
    return L;}
  // 把一块从排布里拿走（不管它在哪）；拿走的是对话而调整面板跟着它（join），调整面板留在对话原来的位置
  function take(L,id){
    if(id==='chat'&&L.join){L.join=false;const w=where(L,'chat');if(w&&w.z){const c=(w.z==='top'||w.z==='bottom')?L[w.z][w.i]:L[w.z];c.p.splice(w.k,1,'props');return prune(L);}L.top.push(col(['props'],24));}
    for(const {c} of cols(L)){const k=c.p.indexOf(id);if(k>=0){c.p.splice(k,1);if(c.f)c.f.splice(k,1);}}
    if(L.float)delete L.float[id];L.hide=(L.hide||[]).filter(x=>x!==id);
    return prune(L);}
  // 放下：to = {z:'top'|'bottom', i, side:'before'|'after'|'above'|'below'} | {z:'left'|'right', side:'new'|'above'|'below', k} | {float:{x,y,w,h}} | {hide:true}
  // to.i、to.k 是拖的时候（还没拿走）算的下标；拿走以后同一排、同一栏里后面的都往前挪一位。
  // 所以先记下落在哪一栏（栏对象）、叠的话挨着哪一块（面板名），拿走以后按这两样找回位置
  function put(L,id,to){
    L=clone(L);
    const row=to.z==='top'||to.z==='bottom',rail=to.z==='left'||to.z==='right',stack=to.side==='above'||to.side==='below';
    const ref=row?(L[to.z]||[])[Math.max(0,Math.min((L[to.z]||[]).length-1,to.i|0))]||null:rail?L[to.z]:null;
    let near=null;
    if(ref&&stack){near=ref.p[Math.max(0,Math.min(ref.p.length-1,to.k|0))];if(near===id)return fix(L);}   // 叠在自己上面、下面：原地不动
    if(row&&!stack&&ref&&ref.p.length===1&&ref.p[0]===id)return fix(L);   // 放在自己单独占的那一栏边上：原地不动
    L=take(L,id);
    const into=c=>{const k=c.p.indexOf(near);c.p.splice(k<0?c.p.length:to.side==='below'?k+1:k,0,id);delete c.f;};
    if(to.hide){if(HIDEABLE.has(id))L.hide.push(id);else return null;}
    else if(to.float){L.float[id]={x:Math.round(to.float.x),y:Math.round(to.float.y),w:Math.round(to.float.w||340),h:Math.round(to.float.h||420)};}
    else if(rail){
      if(!L[to.z]||to.side==='new')L[to.z]=L[to.z]?(L[to.z].p.unshift(id),L[to.z]):col([id],22);
      else into(L[to.z]);}
    else if(row){
      const r=L[to.z];const i=ref?r.indexOf(ref):-1;
      if(stack){if(i>=0)into(r[i]);else r.push(col([id],24));}
      else r.splice(i<0?r.length:to.side==='after'?i+1:i,0,col([id],id==='view'||id==='tl'?null:24));}
    else return null;
    return fix(L);}
  // 读进来的或拖出来的排布：结构不对就回默认；每块只放一处；播放器和时间线一定停靠着；少了的补上
  function fix(L){
    if(!L||typeof L!=='object'||L.v!==1)return PRESETS.classic();
    try{
      const okCol=c=>c&&Array.isArray(c.p)&&c.p.every(x=>IDS.includes(x));
      const out={v:1,join:L.join===true,top:[],bottom:[],left:null,right:null,float:{},hide:[]};const seen=new Set();
      const keep=c=>{if(!okCol(c))return null;const p=c.p.filter(x=>!seen.has(x)&&(seen.add(x),true));if(!p.length)return null;const n={p};const w=num(c.w,8,70);if(w!=null)n.w=w;
        if(Array.isArray(c.f)&&c.f.length===p.length&&c.f.every(v=>Number(v)>0))n.f=c.f.map(Number);return n;};
      for(const z of ['top','bottom'])for(const c of Array.isArray(L[z])?L[z]:[]){const n=keep(c);if(n)out[z].push(n);}
      for(const z of ['left','right'])if(L[z]){const n=keep(L[z]);if(n){if(n.w==null)n.w=22;out[z]=n;}}
      for(const [id,b] of Object.entries(L.float&&typeof L.float==='object'?L.float:{}))if(IDS.includes(id)&&!seen.has(id)&&b&&typeof b==='object'){
        const x=num(b.x,-1,1e5),y=num(b.y,-1,1e5),w=num(b.w,200,4000),h=num(b.h,140,4000);if(x!=null&&y!=null&&w&&h){out.float[id]={x,y,w,h};seen.add(id);}}
      for(const id of Array.isArray(L.hide)?L.hide:[])if(HIDEABLE.has(id)&&!seen.has(id)){out.hide.push(id);seen.add(id);}
      if(out.join&&!(where(out,'chat')||{}).z){out.join=false;}
      if(out.join)take(out,'props');   // 默认那套里调整面板不单独占地方
      const docked=id=>{const w=where(out,id);return !!(w&&w.z);};
      if(!docked('view')||!docked('tl'))return PRESETS.classic();
      for(const id of IDS)if(!where(out,id)){if(id==='props')out.top.push(col(['props'],24));else if(id==='chat')(out.right=out.right||col([],22)).p.push('chat');else if(id==='lib')out.top.unshift(col(['lib'],24));}
      // 一排里至少留一栏撑满（不写宽度的那栏）；时间线那栏、播放器那栏撑满。一排里只有这两栏（播放器拖到时间线旁边）时，前一栏可以记宽度，不然中间那条缝拖了也记不住
      for(const z of ['top','bottom']){const row=out[z];const big=c=>c.p.includes('view')||c.p.includes('tl');const onlyBig=row.every(big);
        for(const c of row)if(big(c)&&!(onlyBig&&c===row[0]))delete c.w;if(row.length&&row.every(c=>c.w!=null))delete row[row.length-1].w;}
      return prune(out);
    }catch{return PRESETS.classic();}}
  function same(a,b){return JSON.stringify(fix(a))===JSON.stringify(fix(b));}
  function named(L){for(const k of ORDER)if(same(L,PRESETS[k]()))return k;return null;}
  // 点面板把手（没拖）出的小菜单里有哪几项：停靠着的能浮出，浮着的能放回去，能收起的能收起；播放器、时间线停靠着时只说怎么拖
  function menuItems(L,id){const w=where(L,id)||{};const items=[];
    if(w.float)items.push({name:WORDS.dockBack,act:'dock'});else if(HIDEABLE.has(id))items.push({name:WORDS.floatOut,act:'float'});
    if(HIDEABLE.has(id))items.push({name:WORDS.collapse,act:'hide'});
    if(!items.length)items.push({head:WORDS.hint});
    return items;}
  function load(store){try{const raw=store&&store.getItem(KEY);if(!raw)return PRESETS.classic();return fix(JSON.parse(raw));}catch{return PRESETS.classic();}}
  function save(store,L){try{store&&store.setItem(KEY,JSON.stringify(L));}catch{}}

  // ---- 页面 ----
  // o: {panels:{lib,view,chat,tl}（chat 是右栏 .cut-side）, sideLow, upper, grip, store?, onChange?}
  function create(o){
    const doc=root.document,store=o.store!==undefined?o.store:(()=>{try{return root.localStorage;}catch{return null;}})();
    const el=(t,c,txt)=>{const e=doc.createElement(t);if(c)e.className=c;if(txt!=null)e.textContent=txt;return e;};
    const btn=(c,txt,title)=>{const b=el('button',c,txt);b.type='button';if(title){b.title=title;b.setAttribute('aria-label',title);}return b;};
    const body=el('div','cut-body'),main=el('div','cut-main'),lowrow=el('div','cut-lowrow'),shelf=el('div','cut-dk-shelf'),tabs=el('div','cut-dk-tabs');
    shelf.hidden=true;tabs.setAttribute('role','toolbar');tabs.setAttribute('aria-label',WORDS.panels);
    const hint=el('div','cut-dk-hint hidden');const ghost=el('div','cut-dk-ghost hidden');
    // 调整面板：分开排时自己一块，有个小标题；没选东西时写一句怎么用
    const props=el('section','cut-props');props.setAttribute('aria-label',WORDS.title.props);
    const propsHd=el('div','cut-props-hd');const propsTitle=el('b','',WORDS.title.props);propsHd.append(propsTitle);
    const propsEmpty=el('div','cut-props-empty',WORDS.propsEmpty);props.append(propsHd,propsEmpty);
    const P={lib:o.panels.lib,view:o.panels.view,chat:o.panels.chat,props,tl:o.panels.tl};
    main.append(o.upper,o.grip,lowrow);body.append(main,hint,ghost,shelf);
    let L=load(store),seen={},dots=new Set(),colEls=[],floats=new Map(),started=false;
    const grips={};
    function grip(id,head,first){if(!head||grips[id])return;const g=btn('cut-dk-grip','',WORDS.title[id]+'：'+WORDS.grip);g.dataset.panel=id;
      g.innerHTML='<svg viewBox="0 0 20 20" aria-hidden="true"><g fill="currentColor"><circle cx="7.5" cy="5" r="1.3"/><circle cx="12.5" cy="5" r="1.3"/><circle cx="7.5" cy="10" r="1.3"/><circle cx="12.5" cy="10" r="1.3"/><circle cx="7.5" cy="15" r="1.3"/><circle cx="12.5" cy="15" r="1.3"/></g></svg>';
      if(first)head.prepend(g);else head.append(g);grips[id]=g;dragFrom(g,id,true);}
    function start(){if(started)return;started=true;
      grip('lib',P.lib.querySelector('.cut-lib-tabs'),true);grip('view',P.view.querySelector('.cut-ph'),true);
      grip('chat',P.chat.querySelector('.cut-chat-hd'),true);grip('props',propsHd,true);
      render();
      // 面板区大小变了（拉窗口、剪辑页从藏着到露出来）：浮着的小窗挪回看得见的地方
      if(root.ResizeObserver)new root.ResizeObserver(clampFloats).observe(body);else root.addEventListener('resize',clampFloats);}
    // ---- 画出来 ----
    function gap(kind,onDrag){const g=el('div',kind==='v'?'cut-gap cut-dk-vs':'cut-dk-hs');g.setAttribute('role','separator');g.setAttribute('aria-orientation',kind==='v'?'vertical':'horizontal');
      g.addEventListener('pointerdown',e=>{if(e.button!==0)return;e.preventDefault();g.setPointerCapture(e.pointerId);const x0=e.clientX,y0=e.clientY;const ctx=onDrag();
        const mv=ev=>ctx.move(ev.clientX-x0,ev.clientY-y0);const up=()=>{g.removeEventListener('pointermove',mv);g.removeEventListener('pointerup',up);g.removeEventListener('pointercancel',up);ctx.done();};
        g.addEventListener('pointermove',mv);g.addEventListener('pointerup',up);g.addEventListener('pointercancel',up);});return g;}
    // 把 parent 的孩子排成 kids：已经在对的位置上的不动，只插进新的、拿走多的。
    // 面板一旦被拔下来再插回去，里面的滚动位置（时间线、素材列表、对话）会归零、输入框失焦，所以只改宽度、来新话这种重画不能动面板
    function sync(parent,kids){const want=new Set(kids);for(const x of [...parent.children])if(!want.has(x))x.remove();
      kids.forEach((k,i)=>{if(parent.children[i]!==k)parent.insertBefore(k,parent.children[i]||null);});}
    let stacks=new Map(),usedStacks=new Set();   // 叠着的几块的外框，按里面是哪几块留着重用
    function colEl(c,z,i){
      let e;if(c.p.length===1)e=P[c.p[0]];else{const key=c.p.join('|');e=stacks.get(key);if(!e){e=el('div','cut-stack');stacks.set(key,e);}usedStacks.add(key);const box=e,kids=[];
        c.p.forEach((id,k)=>{if(k)kids.push(gap('h',()=>stackDrag(c,k,box)));const p=P[id];p.style.flex=(c.f?c.f[k]:1)+' 1 0';p.style.width='auto';kids.push(p);});sync(e,kids);}
      e.style.flex=c.w!=null?'0 0 '+c.w+'%':'1 1 0';e.style.width='auto';e.classList.add('cut-dk-col');colEls.push({el:e,z,i,c});return e;}
    function stackDrag(c,k,box){const kids=[...box.children].filter(x=>!x.classList.contains('cut-dk-hs'));const a=kids[k-1],b=kids[k];const ha=a.getBoundingClientRect().height,hb=b.getBoundingClientRect().height;
      return {move:(dx,dy)=>{const na=Math.max(80,Math.min(ha+hb-80,ha+dy));a.style.flex=na+' 1 0';b.style.flex=(ha+hb-na)+' 1 0';},
        done:()=>{c.f=kids.map(x=>Math.round(x.getBoundingClientRect().height)||1);commit(L,true);}};}
    // 拖栏和栏之间的缝改宽度：拖的时候只改样式（不重画，重画会把正拖着的缝换掉），松手再记下来
    function widthDrag(row,i,rowEl){const a=row[i],b=row[i+1];const total=rowEl.getBoundingClientRect().width||1;const t=a.w!=null||b.w==null?a:b,sign=t===a?1:-1;
      const e=(colEls.find(x=>x.c===t)||{}).el;
      const w0=t.w!=null?t.w:(e?e.getBoundingClientRect().width/total*100:50);   // 两栏都撑满（播放器挨着时间线）：从现在的宽度起拖
      return {move:dx=>{t.w=Math.round(Math.max(10,Math.min(60,w0+sign*dx/total*100))*10)/10;if(e)e.style.flex='0 0 '+t.w+'%';},done:()=>commit(L,true)};}
    function railDrag(z,r){const c=L[z];const total=body.getBoundingClientRect().width||1;const w0=c.w,sign=z==='left'?1:-1;
      return {move:dx=>{c.w=Math.round(Math.max(14,Math.min(45,w0+sign*dx/total*100))*10)/10;r.style.flex='0 0 '+c.w+'%';},done:()=>commit(L,true)};}
    function row(rowEl,cs,z){const kids=[];cs.forEach((c,i)=>{if(i)kids.push(gap('v',()=>widthDrag(cs,i-1,rowEl)));kids.push(colEl(c,z,i));});return kids;}
    function render(quick){
      if(!started)return;colEls=[];usedStacks=new Set();
      // 默认那套：调整面板留在对话那一栏的下半（和原来一模一样）；分开排时搬进自己那一块
      if(L.join){if(o.sideLow.parentNode!==P.chat)P.chat.append(o.sideLow);}else if(o.sideLow.parentNode!==props)props.insertBefore(o.sideLow,propsEmpty);
      body.classList.toggle('cut-dk-split',!L.join);
      sync(o.upper,row(o.upper,L.top,'top'));
      const noTop=!L.top.length;o.upper.classList.toggle('hidden',noTop);o.grip.classList.toggle('hidden',noTop);
      sync(lowrow,row(lowrow,L.bottom,'bottom'));
      for(const z of ['left','right']){let r=body.querySelector(':scope>.cut-rail.'+z);if(!L[z]){if(r)r.remove();continue;}
        if(!r){r=el('div','cut-rail '+z);}const c=colEl(L[z],z,0);c.style.flex='1 1 0';r.style.flex='0 0 '+L[z].w+'%';
        const g=gap('v',()=>railDrag(z,r));sync(r,z==='left'?[c,g]:[g,c]);if(z==='left'){if(r.nextSibling!==main)body.insertBefore(r,main);}else if(main.nextSibling!==r)main.after(r);}
      for(const k of [...stacks.keys()])if(!usedStacks.has(k))stacks.delete(k);
      // 浮着的
      const keepF=new Set(Object.keys(L.float));
      for(const [id,f] of floats)if(!keepF.has(id)){f.remove();if(f._ro)f._ro.disconnect();floats.delete(id);}
      for(const id of keepF){let f=floats.get(id);if(!f){f=floatBox(id);floats.set(id,f);body.append(f);}if(P[id].parentNode!==f)f.append(P[id]);P[id].style.flex='1 1 0';P[id].style.width='auto';place(f,L.float[id]);}
      // 收起的：放进看不见的架子（页面上的东西都还在，只是不占地方），右边留一条小竖签点开
      for(const id of L.hide){P[id].style.flex='';if(P[id].parentNode!==shelf)shelf.append(P[id]);}
      drawTabs();drawLow();if(!quick&&o.onChange)o.onChange(L);}
    function drawTabs(){tabs.replaceChildren();for(const id of L.hide){const b=btn('cut-dk-tab',WORDS.title[id],WORDS.show+WORDS.title[id]);b.dataset.panel=id;if(dots.has(id))b.append(el('i','cut-dk-dot'));b.onclick=()=>show(id);tabs.append(b);}
      if(L.hide.length){if(tabs.parentNode!==body)body.append(tabs);}else tabs.remove();}
    function floatBox(id){const f=el('div','cut-float');f.dataset.panel=id;f.setAttribute('role','dialog');f.setAttribute('aria-label',WORDS.title[id]);
      const hd=el('div','cut-float-hd');const t=el('b','',WORDS.title[id]);const back=btn('cut-float-btn',WORDS.dockBack,WORDS.dockBack);back.onclick=()=>dockBack(id);
      hd.append(t,el('span','cut-grow'),back);if(HIDEABLE.has(id)){const x=btn('cut-float-btn',WORDS.collapse,WORDS.collapse);x.onclick=()=>hide(id);hd.append(x);}
      hd.addEventListener('dblclick',e=>{if(e.target===hd||e.target===t)dockBack(id);});
      dragFrom(hd,id,false);f.append(hd);
      // 右下角拉大小（resize:both），拉完记下来
      // 只记用户拉出来的大小：窗口变小时 place() 临时夹小的那次不记，不然窗口再放大浮窗回不到原来的大小
      let rt=0;f._ro=new ResizeObserver(()=>{clearTimeout(rt);rt=setTimeout(()=>{const b=L.float[id];if(!b||!f.isConnected)return;const w=Math.round(parseFloat(f.style.width)),h=Math.round(parseFloat(f.style.height));
        if(w&&h&&(w!==f._pw||h!==f._ph)&&(w!==b.w||h!==b.h)){b.w=w;b.h=h;commit(L,true);}},250);});f._ro.observe(f);
      return f;}
    function place(f,b){const W=body.clientWidth||800,H=body.clientHeight||500;const w=Math.min(b.w,W-12),h=Math.min(b.h,H-12);
      const x=b.x<0?W-w-14:Math.max(0,Math.min(W-w,b.x)),y=b.y<0?H-h-64:Math.max(0,Math.min(H-h,b.y));
      f.style.left=x+'px';f.style.top=y+'px';f.style.width=w+'px';f.style.height=h+'px';f._pw=Math.round(w);f._ph=Math.round(h);}
    function clampFloats(){for(const [id,f] of floats)if(L.float[id])place(f,L.float[id]);}
    // 选中片段时调整面板里才有东西：分开排时没选就写一句怎么用；标题跟着下面是属性还是成员动态
    function drawLow(){const has=!o.sideLow.classList.contains('hidden')&&o.sideLow.childElementCount>0;propsEmpty.classList.toggle('hidden',has);
      const live=has&&o.sideLow.querySelector(':scope>.cut-live');propsTitle.textContent=live?(o.liveTitle||WORDS.title.props):WORDS.title.props;}
    // ---- 拖 ----
    function dragFrom(handle,id,isGrip){
      handle.addEventListener('pointerdown',e=>{if(e.button!==0)return;if(!isGrip&&e.target.closest('button'))return;e.preventDefault();
        const x0=e.clientX,y0=e.clientY;let on=false,to=null;const fl=floats.get(id);const fx=fl?fl.offsetLeft:0,fy=fl?fl.offsetTop:0;
        handle.setPointerCapture(e.pointerId);
        const mv=ev=>{if(!on&&Math.hypot(ev.clientX-x0,ev.clientY-y0)<5)return;if(!on){on=true;body.classList.add('cut-dk-dragging');ghost.textContent=WORDS.title[id];ghost.classList.remove('hidden');}
          to=target(id,ev.clientX,ev.clientY,fl?{x:fx+ev.clientX-x0,y:fy+ev.clientY-y0}:null);showHint(to,ev);};
        let dropped=false;
        const up=ev=>{handle.removeEventListener('pointermove',mv);handle.removeEventListener('pointerup',up);handle.removeEventListener('pointercancel',cancel);
          hint.classList.add('hidden');ghost.classList.add('hidden');body.classList.remove('cut-dk-dragging');
          if(!on){if(isGrip&&!dropped)menu(handle,id);return;}if(to)move(id,to);};
        const cancel=()=>{to=null;dropped=true;up();};   // 被系统打断（不是点了一下）：不出菜单
        handle.addEventListener('pointermove',mv);handle.addEventListener('pointerup',up);handle.addEventListener('pointercancel',cancel);});
      // 把手是按钮：键盘按回车、空格也出菜单（鼠标点的菜单在上面 pointerup 里出，这里只认键盘触发的 click）
      if(isGrip)handle.addEventListener('click',e=>{if(e.detail===0)menu(handle,id);});}
    // 指针下面是哪儿：一栏的边上 → 停靠在那一边；面板区左右边缘 → 新开一整栏；别处 → 浮在这里（靠近边缘和别的小窗时吸过去）
    function target(id,cx,cy,floatAt){const B=body.getBoundingClientRect();const x=cx-B.left,y=cy-B.top;
      if(cx>=B.left&&cx<=B.right&&cy>=B.top&&cy<=B.bottom){
        const EDGE=28;
        for(const z of ['left','right'])if(!L[z]&&(z==='left'?x<EDGE:x>B.width-EDGE))return {z,side:'new',rect:{x:z==='left'?0:B.width*0.78,y:0,w:B.width*0.22,h:B.height}};
        for(const c of colEls){const r=c.el.getBoundingClientRect();if(cx<r.left||cx>r.right||cy<r.top||cy>r.bottom)continue;
          const alone=c.c.p.length===1&&c.c.p[0]===id;if(alone)break;
          const rx=(cx-r.left)/r.width,ry=(cy-r.top)/r.height;const d={before:rx,after:1-rx,above:ry,below:1-ry};
          let side=Object.keys(d).reduce((a,b)=>d[a]<=d[b]?a:b);if(d[side]>(floatAt?0.12:0.3))break;   // 一栏的中间：不停靠，浮在这里；挪已经浮着的小窗时只有贴着栏边才停靠，别的地方照常挪动、贴边吸附
          const rail=c.z==='left'||c.z==='right';if(rail&&(side==='before'||side==='after'))side=ry<0.5?'above':'below';
          const k=side==='above'||side==='below'?stackIndex(c,cy):0;
          const rr={x:r.left-B.left,y:r.top-B.top,w:r.width,h:r.height};
          const rect=side==='before'?{...rr,w:rr.w/2}:side==='after'?{...rr,x:rr.x+rr.w/2,w:rr.w/2}:side==='above'?{...rr,h:rr.h/2}:{...rr,y:rr.y+rr.h/2,h:rr.h/2};
          return {z:c.z,i:c.i,side,k,rect};}}
      // 浮着：拖的是小窗就跟着挪，拖的是停靠着的面板就放在指针那里（播放器和时间线不浮出，松手不动）
      if(!HIDEABLE.has(id))return null;
      const cur=L.float[id]||{w:340,h:420};let fx=floatAt?floatAt.x:x-40,fy=floatAt?floatAt.y:y-14;
      [fx,fy]=snap(id,fx,fy,cur.w,cur.h,B);
      return {float:{x:fx,y:fy,w:cur.w,h:cur.h},rect:{x:fx,y:fy,w:Math.min(cur.w,B.width),h:Math.min(cur.h,B.height)},floating:true};}
    function stackIndex(c,cy){if(c.c.p.length<2)return 0;const kids=[...c.el.children].filter(x=>!x.classList.contains('cut-dk-hs'));for(let k=0;k<kids.length;k++){const r=kids[k].getBoundingClientRect();if(cy<r.bottom)return k;}return kids.length-1;}
    // 吸附：离面板区边缘、别的小窗边缘 12 像素以内就贴上去
    function snap(id,x,y,w,h,B){const S=12;const xs=[0,B.width],ys=[0,B.height];
      for(const [k,f] of floats)if(k!==id){xs.push(f.offsetLeft,f.offsetLeft+f.offsetWidth);ys.push(f.offsetTop,f.offsetTop+f.offsetHeight);}
      for(const v of xs){if(Math.abs(x-v)<S)x=v;else if(Math.abs(x+w-v)<S)x=v-w;}
      for(const v of ys){if(Math.abs(y-v)<S)y=v;else if(Math.abs(y+h-v)<S)y=v-h;}
      return [Math.max(0,Math.min(B.width-Math.min(w,B.width),x)),Math.max(0,Math.min(B.height-Math.min(h,B.height),y))];}
    function showHint(to,ev){const B=body.getBoundingClientRect();ghost.style.left=(ev.clientX-B.left+14)+'px';ghost.style.top=(ev.clientY-B.top+10)+'px';
      if(!to){hint.classList.add('hidden');return;}const r=to.rect;hint.classList.toggle('float',!!to.floating);hint.textContent=to.floating?WORDS.floatHere:WORDS.dropHere;
      hint.style.left=r.x+'px';hint.style.top=r.y+'px';hint.style.width=r.w+'px';hint.style.height=r.h+'px';hint.classList.remove('hidden');}
    // ---- 动作 ----
    function commit(next,quiet){L=fix(next);save(store,L);render(!!quiet);}
    function move(id,to){const fl=L.float[id];if(to.float&&fl&&!to.z){fl.x=to.float.x;fl.y=to.float.y;save(store,L);place(floats.get(id),fl);return;}
      const n=put(L,id,to);if(n)commit(n);}
    function hide(id){if(!HIDEABLE.has(id))return;const n=put(L,id,{hide:true});if(n)commit(n);}
    // 点开收起的、浮着的放回去：回到它原来停靠的那种位置；对话回最右一栏，调整回右上，素材回最左
    function home(id){if(id==='chat')return L.right?{z:'right',side:'below',k:L.right.p.length}:{z:'right',side:'new'};
      if(id==='props')return {z:'top',i:Math.max(0,L.top.length-1),side:'after'};if(id==='lib')return {z:'top',i:0,side:'before'};
      return {z:'top',i:0,side:'after'};}
    function show(id){dots.delete(id);if(id==='chat'&&o.onShowChat)o.onShowChat();const w=where(L,id);if(w&&!w.hide)return;const n=put(L,id,home(id));if(n)commit(n);}
    function dockBack(id){const n=put(L,id,home(id));if(n)commit(n);}
    function usePreset(k){if(!PRESETS[k])return;commit(PRESETS[k]());}
    // 点把手（没拖）出的小菜单
    let open=null;
    function closeMenu(){if(open){open.remove();open=null;doc.removeEventListener('pointerdown',outside,true);}}
    function outside(e){if(open&&!open.contains(e.target))closeMenu();}
    function popup(anchor,items){closeMenu();const m=el('div','cut-dk-menu');m.setAttribute('role','menu');
      for(const it of items){if(it==='-'){m.append(el('div','cut-dk-sep'));continue;}if(it.head){m.append(el('div','cut-menu-h',it.head));continue;}
        const b=btn('cut-dk-item'+(it.on?' on':''),'');b.setAttribute('role','menuitem');b.append(el('span','cut-menu-name',it.name));if(it.sub)b.append(el('span','cut-menu-sub',it.sub));
        b.onclick=()=>{closeMenu();it.run();};m.append(b);}
      const host=o.menuHost||body;host.append(m);const A=anchor.getBoundingClientRect(),H=host.getBoundingClientRect();
      const left=Math.max(6,Math.min(H.width-m.offsetWidth-6,A.left-H.left));m.style.left=left+'px';m.style.top=(A.bottom-H.top+4)+'px';
      open=m;setTimeout(()=>doc.addEventListener('pointerdown',outside,true));const f=m.querySelector('button');if(f)f.focus();
      m.addEventListener('keydown',e=>{e.stopPropagation();if(e.key==='Escape'){closeMenu();anchor.focus();}});}
    function menu(anchor,id){const run={
        float:()=>{const B=body.getBoundingClientRect(),A=anchor.getBoundingClientRect();move(id,{float:{x:A.left-B.left,y:A.top-B.top,w:340,h:420}});},
        dock:()=>dockBack(id),hide:()=>hide(id)};
      popup(anchor,menuItems(L,id).map(it=>it.act?Object.assign({},it,{run:run[it.act]}):it));}
    // 顶栏「排布」：几套现成的、显示或收起各块、恢复默认
    function layoutMenu(anchor){const now=named(L);const items=[];
      for(const k of ORDER)items.push({name:WORDS.presets[k][0],sub:WORDS.presets[k][1],on:now===k,run:()=>usePreset(k)});
      if(!now)items.unshift({name:WORDS.custom,on:true,run:()=>{}});
      items.push('-',{head:WORDS.panels});
      for(const id of ['lib','chat','props']){const h=L.hide.includes(id);if(id==='props'&&L.join)continue;items.push({name:(h?WORDS.show:WORDS.hide)+WORDS.title[id],run:()=>h?show(id):hide(id)});}
      items.push('-',{name:WORDS.reset,run:()=>usePreset('classic')},{head:WORDS.hint});
      popup(anchor,items);}
    function button(){const b=btn('cut-tb cut-dk-btn','',WORDS.btnTip);b.innerHTML='<svg viewBox="0 0 20 20" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.4"><rect x="3" y="4" width="14" height="12" rx="2"/><path d="M8 4v12M8 10h9"/></g></svg><span>'+WORDS.btn+'</span>';
      b.setAttribute('aria-haspopup','menu');b.onclick=e=>{e.stopPropagation();if(open){closeMenu();return;}layoutMenu(b);};return b;}
    // 收起时来了新话：竖签上亮一个点
    function ping(id,count){if(!(id in seen)){seen[id]=count;return;}if(count>seen[id]&&L.hide.includes(id)&&!dots.has(id)){dots.add(id);drawTabs();}if(!L.hide.includes(id))seen[id]=count;else if(count<seen[id])seen[id]=count;}
    function hidden(id){return L.hide.includes(id);}
    return {body,start,render,show,hide,usePreset,button,ping,hidden,lowChanged:drawLow,closeMenu,state:()=>({layout:clone(L),name:named(L)}),set:x=>commit(x),panels:P,words:WORDS};
  }
  const api={WORDS,PRESETS,ORDER,IDS,KEY,fix,put,take,where,named,same,menuItems,load,save,create};
  root.CutDock=api;
  if(typeof module==='object'&&module.exports)module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
