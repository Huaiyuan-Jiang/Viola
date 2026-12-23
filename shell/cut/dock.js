// 剪辑页的面板排布。
// 只管面板放在哪：素材、播放器、AI 对话、调整（选中片段的属性和成员动态）、时间线五块。面板里面的东西照旧由 page.js 管，这里只整块搬元素。
// 排布是一份小数据（见 PRESETS），存在这台电脑的页面设置里（localStorage，和预览画质一样），读坏了回默认。
//   top / bottom：上半截、下半截从左到右的几栏，每栏 {p:[面板,…], w:占这一排的百分比（不写就是撑满剩下的）, f:[竖着叠时各占几份]}；
//   left / right：从顶到底的一整栏（同样的栏），没有就是 null；
//   float：浮在上面的面板 {面板:{x,y,w,h}}（像素，相对面板区左上角）；hide：收起的面板；
//   join：true 时调整面板不单独占地方，和原来一样出在 AI 对话下面（只有「默认」是这样）。
// 拖面板标题左边的把手换位置：拖到一栏的边上就停靠在那一边（落点先亮出来），拖到面板区左右边缘新开一整栏，拖到中间叠成组，拖到顶栏浮出；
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
    hint:'拖面板标题左边的把手换位置：拖到中间叠成一组，拖到边上并排，拖到顶栏变成浮窗。',
    grip:'按住拖动换位置，点一下看更多',
    floatOut:'变成浮窗',dockBack:'放回去',collapse:'收起',
    propsEmpty:'在时间线上选中片段或转场，就在这里调。点播放器下面的画面尺寸，可以改草稿参数。',
    dropHere:'放在这边',floatHere:'松手变成浮窗，浮在这里',
    merge:'松手叠成一组',cancel:'松手放回原处',strip:'拖到这条上松手，变成浮窗',blocked:'播放器、时间线不能变成浮窗',
    library:'素材库',more:'更多',whole:'按住拖动整组，点一下看更多',narrow:'窗口窄，先叠在一起；拉宽会自己分开',
    toRight:'拆出来，放在右边',below:'拆出来，放在下面',separate:'拆开这一组',allFloat:'整组变成浮窗',solo:'单独变成浮窗',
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
  // 保留原来的栏、宽度和浮窗坐标。多块共用一格时，栏里只记代表面板，
  // groups 记录按钮顺序和当前页。重排按钮不改代表，移出代表时才换一个。
  const group=(L,key)=>L.groups?.[key]||{ids:[key],active:key};
  const leader=(L,id)=>Object.keys(L.groups||{}).find(k=>L.groups[k].ids.includes(id))||id;
  const members=(L,id)=>group(L,leader(L,id)).ids;
  const canFloat=ids=>ids.every(id=>HIDEABLE.has(id));
  const big=(L,c)=>c.p.some(key=>!canFloat(group(L,key).ids));
  function record(L,key,ids,active){
    if(ids.length>1)(L.groups??={})[key]={ids,active:ids.includes(active)?active:ids[0]};
    else if(L.groups)delete L.groups[key];
  }
  function where(L,id){
    const key=leader(L,id);
    for(const {z,i,c} of cols(L)){const k=c.p.indexOf(key);if(k>=0)return {z,i,k};}
    if(L.float?.[key])return {float:true};
    if(L.hide.includes(id))return {hide:true};
    if(id==='props'&&L.join)return {join:true};
    return null;
  }
  function prune(L){
    for(const z of ['top','bottom'])L[z]=L[z].filter(c=>c.p.length);
    for(const z of ['left','right'])if(L[z]&&!L[z].p.length)L[z]=null;
    for(const {c} of cols(L))if(c.f&&c.f.length!==c.p.length)delete c.f;
    return L;
  }
  function take(L,id){
    if(L.join&&(id==='chat'||id==='props')){
      L.join=false;
      if(id==='props')return L;
      for(const {c} of cols(L))if(c.p.includes(id))c.p[c.p.indexOf(id)]='props';
      return L;
    }
    const key=leader(L,id),g=group(L,key),rest=g.ids.filter(x=>x!==id);
    const next=rest.includes(key)?key:rest[0];
    if(L.groups)delete L.groups[key];
    if(next)record(L,next,rest,g.active===id?rest[Math.min(g.ids.indexOf(id),rest.length-1)]:g.active);
    for(const {c} of cols(L)){
      const k=c.p.indexOf(key);if(k<0)continue;
      if(next)c.p[k]=next;
      else{c.p.splice(k,1);c.f?.splice(k,1);}
    }
    if(L.float[key]){
      const box=L.float[key];delete L.float[key];
      if(next)L.float[next]=box;
    }
    L.hide=L.hide.filter(x=>x!==id);
    if(L.restore)delete L.restore[id];
    return prune(L);
  }
  function splitJoin(L){
    if(!L.join)return;
    L.join=false;
    const c=cols(L).find(x=>x.c.p.includes('chat')).c;
    c.p.splice(c.p.indexOf('chat')+1,0,'props');delete c.f;
  }
  // 落点按拿走之前的面板定位，避免同栏移动时下标改变。
  function put(layout,source,to,active){
    const L=clone(layout),ids=Array.isArray(source)?source:[source],id=ids[0];
    if(!id||to.hide&&ids.length!==1||ids.some(x=>!IDS.includes(x))||((to.hide||to.float)&&!canFloat(ids)))return null;
    const old=group(L,leader(L,id));
    active=ids.includes(active)?active:ids.includes(old.active)?old.active:id;
    const row=['top','bottom'].includes(to.z),rail=['left','right'].includes(to.z);
    const vertical=['above','below'].includes(to.side);
    const ref=row?L[to.z][Math.max(0,Math.min(L[to.z].length-1,to.i|0))]:rail?L[to.z]:null;
    const anchor=to.anchor||ref?.p[Math.min(ref.p.length-1,to.k|0)];
    const dest=anchor&&group(L,leader(L,anchor));
    const near=dest?.ids.find(x=>!ids.includes(x));
    if(to.side==='center'){
      if(!near||!where(L,near)||where(L,near).hide)return layout;
      if(where(L,near)?.float&&!canFloat(ids))return null;
      if(near==='chat'||near==='props')splitJoin(L);
    }else if(ref&&!near&&(vertical||row&&ref.p.length===1))return layout;
    for(const x of ids)take(L,x);
    if(to.side==='center'){
      const key=leader(L,near),list=members(L,key).slice();
      const index=to.index==null?list.length:dest.ids.slice(0,to.index).filter(x=>!ids.includes(x)).length;
      list.splice(index,0,...ids);record(L,key,list,active);
    }else if(to.hide){
      L.hide.push(id);
      const prior=Object.values(L.restore||{}).find(order=>old.ids.every(x=>order.includes(x)));
      if(old.ids.length>1||prior)(L.restore??={})[id]=prior||old.ids;
    }else{
      record(L,id,ids,active);
      if(to.float)L.float[id]={...to.float};
      else if(vertical&&ref&&near){
        const k=ref.p.indexOf(leader(L,near));
        ref.p.splice(k+(to.side==='below'?1:0),0,id);delete ref.f;
      }else if(rail){
        if(!L[to.z])L[to.z]=col([id],22);
        else{L[to.z].p.unshift(id);delete L[to.z].f;}
      }else if(row){
        const r=L[to.z],i=r.indexOf(ref);
        r.splice(i<0?r.length:i+(to.side==='after'?1:0),0,col([id],canFloat(ids)?24:null));
      }else return null;
    }
    return fix(L);
  }
  function restoreTarget(L,id){
    const order=L.restore?.[id];
    const anchor=order?.find(x=>x!==id&&!L.hide.includes(x)&&!where(L,x)?.join);
    if(!anchor)return null;
    const list=members(L,anchor),next=order.slice(order.indexOf(id)+1).find(x=>list.includes(x));
    return {anchor,side:'center',index:next?list.indexOf(next):list.length};
  }
  function fix(L){
    if(!L||L.v!==1)return PRESETS.classic();
    try{
      const out={v:1,join:L.join===true,top:[],bottom:[],left:null,right:null,float:{},hide:[]},seen=new Set();
      function keep(key,floating=false){
        if(!IDS.includes(key)||seen.has(key)||floating&&!HIDEABLE.has(key))return false;
        const g=L.groups?.[key];
        const ids=Array.isArray(g?.ids)&&g.ids.includes(key)?
          [...new Set(g.ids.filter(x=>IDS.includes(x)&&!seen.has(x)&&(!floating||HIDEABLE.has(x))))]:[key];
        ids.forEach(x=>seen.add(x));record(out,key,ids,g?.active);return true;
      }
      function column(c){
        if(!Array.isArray(c?.p))return null;
        const p=c.p.filter(x=>keep(x));if(!p.length)return null;
        const n={p},w=num(c.w,8,70);if(w!=null)n.w=w;
        if(Array.isArray(c.f)&&c.f.length===p.length&&c.f.every(v=>Number.isFinite(+v)&&+v>0))n.f=c.f.map(Number);
        return n;
      }
      for(const z of ['top','bottom'])for(const c of L[z]||[]){const n=column(c);if(n)out[z].push(n);}
      for(const z of ['left','right'])if(L[z]){const n=column(L[z]);if(n){n.w??=22;out[z]=n;}}
      if(!seen.has('view')||!seen.has('tl'))return PRESETS.classic();
      for(const [key,b] of Object.entries(L.float||{})){
        const x=num(b?.x,-1,1e5),y=num(b?.y,-1,1e5),w=num(b?.w,200,4000),h=num(b?.h,140,4000);
        if(x!=null&&y!=null&&w&&h&&keep(key,true))out.float[key]={x,y,w,h};
      }
      for(const id of L.hide||[])if(HIDEABLE.has(id)&&!seen.has(id)){
        out.hide.push(id);seen.add(id);
        const order=L.restore?.[id];
        if(Array.isArray(order)&&order.includes(id)&&order.every(x=>IDS.includes(x)))(out.restore??={})[id]=[...new Set(order)];
      }
      out.join=out.join&&!!where(out,'chat')?.z&&members(out,'chat').length===1&&!seen.has('props');
      if(!seen.has('props')&&!out.join)out.top.push(col(['props'],24));
      if(!seen.has('chat'))(out.right??=col([],22)).p.push('chat');
      if(!seen.has('lib'))out.top.unshift(col(['lib'],24));
      for(const z of ['top','bottom']){
        const row=out[z],onlyBig=row.every(c=>big(out,c));
        for(const c of row)if(big(out,c)&&!(onlyBig&&c===row[0]))delete c.w;
        if(row.length&&row.every(c=>c.w!=null))delete row[row.length-1].w;
      }
      return prune(out);
    }catch{return PRESETS.classic();}
  }
  // 只折叠辅助栏。临时组合只用于显示，拖入新面板时才写回。
  function fold(layout,width,choices={}){
    let L=layout;
    const temporary=new Set();
    if(width>0)for(const z of ['top','bottom']){
      while(L[z].length){
        const row=[L.left,...L[z],L.right].filter(Boolean);
        const need=row.reduce((n,c)=>n+(big(L,c)?360:240)+6,L.hide.length?40:6);
        if(need<=width)break;
        const small=row.filter(c=>!big(L,c)&&!(L.join&&c.p.includes('chat')));
        if(small.length<2)break;
        const src=small.at(-1),dst=small.at(-2),anchor=dst.p.at(-1);
        const ids=src.p.flatMap(key=>group(L,key).ids);
        const next=put(L,ids,{anchor,side:'center'},group(L,src.p[0]).active);
        if(!next||next===L)break;
        L=next;temporary.add(anchor);
        const g=group(L,anchor),choice=choices[g.ids.join('|')];
        if(g.ids.includes(choice))g.active=choice;
      }
    }
    return {layout:L,temporary};
  }
  function same(a,b){return JSON.stringify(fix(a))===JSON.stringify(fix(b));}
  function named(L){for(const k of ORDER)if(same(L,PRESETS[k]()))return k;return null;}
  // 点面板把手（没拖）出的小菜单里有哪几项：停靠着的能浮出，浮着的能放回去，能收起的能收起；播放器、时间线停靠着时只说怎么拖
  function menuItems(L,id){const w=where(L,id)||{};const items=[];
    if(w.float)items.push({name:WORDS.dockBack,act:'dock'});else if(HIDEABLE.has(id))items.push({name:WORDS.floatOut,act:'float'});
    if(HIDEABLE.has(id))items.push({name:WORDS.collapse,act:'hide'});
    if(!items.length)items.push({head:WORDS.hint});
    return items;}
  // 旧版只认识单块面板，分开保存，退回旧版时仍能打开原来的排布。
  const GROUP_KEY=KEY+'.groups';
  function load(store){
    for(const key of [GROUP_KEY,KEY])try{
      const raw=store?.getItem(key);
      if(raw){
        const L=fix(JSON.parse(raw));
        if(key===KEY||L.groups||L.restore)return L;
      }
    }catch{}
    return PRESETS.classic();
  }
  function save(store,L){
    try{
      if(L.groups||L.restore)store?.setItem(GROUP_KEY,JSON.stringify(L));
      else{
        store?.setItem(KEY,JSON.stringify(L));
        store?.removeItem?.(GROUP_KEY);
      }
    }catch{}
  }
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
      if(first)head.prepend(g);else head.append(g);grips[id]=g;dragFrom(g,id,'grip');
      if(id!=='lib'&&id!=='tl')dragFrom(head,id,'title');}
    function start(){if(started)return;started=true;
      grip('lib',P.lib.querySelector('.cut-lib-tabs'),true);grip('view',P.view.querySelector('.cut-ph'),true);
      grip('chat',P.chat.querySelector('.cut-chat-hd'),true);grip('props',propsHd,true);
      grip('tl',P.tl.querySelector('.cut-tools'),true);
      for(const id of IDS)if(!P[id].id)P[id].id='cut-panel-'+id;
      render();
      // 面板区大小变了（拉窗口、剪辑页从藏着到露出来）：浮着的小窗挪回看得见的地方
      if(root.ResizeObserver)new root.ResizeObserver(resize).observe(body);else root.addEventListener('resize',resize);}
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
      let e;if(c.p.length===1)e=cell(c.p[0],{z,i,k:0});else{const key=c.p.join('|');e=stacks.get(key);if(!e){e=el('div','cut-stack');stacks.set(key,e);}usedStacks.add(key);const box=e,kids=[];
        c.p.forEach((id,k)=>{if(k)kids.push(gap('h',()=>stackDrag(c,k,box)));const p=cell(id,{z,i,k});p.style.flex=(c.f?c.f[k]:1)+' 1 0';p.style.width='auto';kids.push(p);});sync(e,kids);}
      e.style.flex=c.w!=null?'0 0 '+c.w+'%':'1 1 0';e.style.width='auto';e.classList.add('cut-dk-col');colEls.push({el:e,z,i,c});return e;}
    function stackDrag(c,k,box){const kids=[...box.children].filter(x=>!x.classList.contains('cut-dk-hs'));const a=kids[k-1],b=kids[k];const ha=a.getBoundingClientRect().height,hb=b.getBoundingClientRect().height;
      const original=cols(L).find(x=>x.c.p.includes(c.p[0])).c;return {move:(dx,dy)=>{const na=Math.max(80,Math.min(ha+hb-80,ha+dy));a.style.flex=na+' 1 0';b.style.flex=(ha+hb-na)+' 1 0';},
        done:()=>{original.f=kids.map(x=>Math.round(x.getBoundingClientRect().height)||1);commit(L,true);}};}
    // 拖栏和栏之间的缝改宽度：拖的时候只改样式（不重画，重画会把正拖着的缝换掉），松手再记下来
    function widthDrag(row,i,rowEl){const a=row[i],b=row[i+1];const total=rowEl.getBoundingClientRect().width||1;const t=a.w!=null||b.w==null?a:b,sign=t===a?1:-1;
      const e=(colEls.find(x=>x.c===t)||{}).el;
      const w0=t.w!=null?t.w:(e?e.getBoundingClientRect().width/total*100:50);   // 两栏都撑满（播放器挨着时间线）：从现在的宽度起拖
      return {move:dx=>{t.w=Math.round(Math.max(10,Math.min(60,w0+sign*dx/total*100))*10)/10;if(e)e.style.flex='0 0 '+t.w+'%';},done:()=>{cols(L).find(x=>x.c.p.includes(t.p[0])).c.w=t.w;commit(L,true);}};}
    function railDrag(z,r){const c=L[z];const total=body.getBoundingClientRect().width||1;const w0=c.w,sign=z==='left'?1:-1;
      return {move:dx=>{c.w=Math.round(Math.max(14,Math.min(45,w0+sign*dx/total*100))*10)/10;r.style.flex='0 0 '+c.w+'%';},done:()=>commit(L,true)};}
    function row(rowEl,cs,z){const kids=[];cs.forEach((c,i)=>{if(i)kids.push(gap('v',()=>widthDrag(cs,i-1,rowEl)));kids.push(colEl(c,z,i));});return kids;}
    let shown=L,temporary=new Set(),choices={},boxes=new Map(),places=[],usedBoxes;
    const label=id=>id==='lib'?WORDS.library:WORDS.title[id];
    const top=o.top,strip=el('div','cut-dk-strip hidden');
    if(top)top.append(strip);
    function fitButtons(bar){
      const more=bar.querySelector('.cut-dk-more'),buttons=[...bar.querySelectorAll('.cut-dk-page')];
      const off=buttons.filter(b=>!b.classList.contains('on'));
      for(const b of off)b.hidden=false;
      more.hidden=true;
      if(!bar.clientWidth)return;
      const active=bar.querySelector('.on');
      const head=bar.parentNode;
      const controls=[...head.children].filter(x=>x!==bar&&!x.hidden).reduce((n,x)=>n+x.offsetWidth+4,0);
      const available=head.clientWidth-controls-active.offsetWidth-16;
      if(available<off.length*47){
        more.hidden=false;
        const count=Math.max(0,Math.floor((available-more.offsetWidth-4)/47));
        for(const b of off.slice(count))b.hidden=true;
      }
      more.classList.toggle('ping',off.some(b=>b.hidden&&dots.has(b.dataset.panel)));
    }
    function paintDots(){
      drawTabs();
      for(const {bar} of boxes.values()){
        for(const b of bar.querySelectorAll('.cut-dk-page'))b.classList.toggle('ping',dots.has(b.dataset.panel));
        fitButtons(bar);
      }
    }
    function makeBar(box,key,g,floating){
      const head=el('div','cut-dk-head'),bar=el('div','cut-dk-pages');
      bar.setAttribute('role','tablist');bar.setAttribute('aria-label',WORDS.panels);
      const grip=btn('cut-dk-grip cut-dk-whole','',WORDS.whole);
      grip.innerHTML=grips.view.innerHTML;
      dragFrom(grip,key,'whole');head.append(grip,bar);
      for(const id of g.ids){
        const b=btn('cut-dk-page',label(id),label(id));
        b.dataset.panel=id;b.setAttribute('role','tab');b.setAttribute('aria-controls',P[id].id);
        dragFrom(b,id,'tab');
        b.oncontextmenu=e=>{e.preventDefault();tabMenu(b,id);};
        b.onkeydown=e=>{
          if(e.key==='ContextMenu'||e.shiftKey&&e.key==='F10'){e.preventDefault();tabMenu(b,id);return;}
          const i=g.ids.indexOf(id),n=g.ids.length;
          const next={ArrowLeft:(i+n-1)%n,ArrowRight:(i+1)%n,Home:0,End:n-1}[e.key];
          if(next!=null){e.preventDefault();activate(g.ids[next],true);}
        };
        bar.append(b);
      }
      const more=btn('cut-dk-more',WORDS.more,WORDS.more);
      more.setAttribute('aria-haspopup','menu');
      more.onclick=()=>popup(more,[...bar.querySelectorAll('.cut-dk-page')].filter(b=>b.hidden).map(b=>{
        const id=b.dataset.panel;return {name:label(id),run:()=>activate(id,true)};
      }));
      bar.append(more);
      const tmp=el('span','cut-dk-narrow','⇥');tmp.title=WORDS.narrow;head.append(tmp);
      if(floating){
        const back=btn('cut-float-btn',WORDS.dockBack,WORDS.dockBack);
        back.onclick=()=>dockBack(key,true);head.append(back);dragFrom(head,key,'title');
      }
      box.prepend(head);
      const ro=new root.ResizeObserver(()=>fitButtons(bar));ro.observe(head);
      return {box,bar,tmp,ro};
    }
    function cell(key,loc){
      const g=group(shown,key),floating=!!loc.float;
      let element=P[key],bar=null;
      dots.delete(g.active);
      if(g.ids.length>1){
        const token=[key,floating,...g.ids].join('|');
        let entry=boxes.get(token);
        if(!entry){
          entry=makeBar(el('div','cut-dk-group'),key,g,floating);
          boxes.set(token,entry);
        }
        usedBoxes.add(token);element=entry.box;bar=entry.bar;
        entry.tmp.hidden=!temporary.has(key);
        for(const id of g.ids){
          const p=P[id],active=g.active===id;
          const b=bar.querySelector('[data-panel="'+id+'"]');
          b.tabIndex=active?0:-1;b.setAttribute('aria-selected',String(active));
          b.classList.toggle('on',active);b.classList.toggle('ping',dots.has(id));
          p.classList.toggle('cut-dk-behind',!active);p.inert=!active;
          p.style.flex='1 1 0';p.style.width='auto';
          if(p.parentNode!==element)element.append(p);
        }
      }
      places.push({...loc,key,element,bar});
      return element;
    }
    function activate(id,focus=false){
      const key=leader(shown,id),g=group(shown,key);
      if(g.ids.length<2)return;
      if(g.active!==id){
        if(temporary.has(key))choices[g.ids.join('|')]=id;
        else{group(L,key).active=id;save(store,L);}
        render(true);
      }
      if(focus)body.querySelector('.cut-dk-page[data-panel="'+id+'"]')?.focus({preventScroll:true});
    }
    function hidden(id){
      return L.hide.includes(id)||group(shown,leader(shown,id)).active!==id;
    }
    function resize(){
      const next=fold(L,body.clientWidth,choices);
      if(!dragging&&body.clientWidth&&JSON.stringify(next.layout)!==JSON.stringify(shown))render(true);
      clampFloats();
    }
    function render(quick){
      if(!started)return;
      const before=['view','tl'].map(id=>P[id].classList.contains('cut-dk-behind'));
      const saved=[];
      for(const sc of body.querySelectorAll?.('.ct-scroll,.cut-chat-list,.cut-lib-body,.cut-side-low')||[]){
        if(sc.scrollTop||sc.scrollLeft)saved.push([sc,sc.scrollLeft,sc.scrollTop]);
      }
      ({layout:shown,temporary}=fold(L,body.clientWidth,choices));
      colEls=[];places=[];usedStacks=new Set();usedBoxes=new Set();
      for(const id of IDS){
        const p=P[id];p.classList.remove('cut-dk-col');
        if(members(shown,id).length===1){p.classList.remove('cut-dk-behind');p.inert=false;}
      }
      if(shown.join){if(o.sideLow.parentNode!==P.chat)P.chat.append(o.sideLow);}
      else if(o.sideLow.parentNode!==props)props.insertBefore(o.sideLow,propsEmpty);
      body.classList.toggle('cut-dk-split',!shown.join);
      const noTop=!shown.top.length,noBottom=!shown.bottom.length;
      o.upper.classList.toggle('hidden',noTop);lowrow.classList.toggle('hidden',noBottom);
      o.grip.classList.toggle('hidden',noTop||noBottom);
      main.classList.toggle('cut-dk-single',noBottom);
      main.classList.toggle('hidden',noTop&&noBottom);
      sync(o.upper,row(o.upper,shown.top,'top'));sync(lowrow,row(lowrow,shown.bottom,'bottom'));
      for(const z of ['left','right']){
        let r=body.querySelector(':scope>.cut-rail.'+z);
        if(!shown[z]){r?.remove();continue;}
        if(!r)r=el('div','cut-rail '+z);
        const c=colEl(shown[z],z,0);c.style.flex='1 1 0';
        const fills=noTop&&noBottom&&(z==='right'||!shown.right);
        r.style.flex=fills?'1 1 0':'0 0 '+shown[z].w+'%';
        const g=gap('v',()=>railDrag(z,r));sync(r,fills?[c]:z==='left'?[c,g]:[g,c]);
        if(z==='left'){if(r.nextSibling!==main)body.insertBefore(r,main);}
        else if(main.nextSibling!==r)main.after(r);
      }
      for(const k of stacks.keys())if(!usedStacks.has(k))stacks.delete(k);
      for(const [id,f] of floats)if(!shown.float[id]){f.remove();f._ro.disconnect();floats.delete(id);}
      for(const [id,b] of Object.entries(shown.float)){
        let f=floats.get(id);if(!f){f=floatBox(id);floats.set(id,f);body.append(f);}
        const p=cell(id,{float:true});
        f.firstElementChild.hidden=p!==P[id];
        if(p.parentNode!==f)f.append(p);p.style.flex='1 1 0';p.style.width='auto';place(f,b);
      }
      for(const [token,entry] of boxes){
        if(!usedBoxes.has(token)){entry.ro.disconnect();entry.box.remove();boxes.delete(token);}
        else fitButtons(entry.bar);
      }
      for(const id of L.hide){P[id].style.flex='';if(P[id].parentNode!==shelf)shelf.append(P[id]);}
      for(const [sc,x,y] of saved){if(sc.scrollLeft!==x)sc.scrollLeft=x;if(sc.scrollTop!==y)sc.scrollTop=y;}
      drawTabs();drawLow();
      ['view','tl'].forEach((id,i)=>{if(before[i]!==hidden(id))o.visibility?.(id,!hidden(id));});
      if(!quick&&o.onChange)o.onChange(L);
    }
    function drawTabs(){tabs.replaceChildren();for(const id of L.hide){const b=btn('cut-dk-tab',WORDS.title[id],WORDS.show+WORDS.title[id]);b.dataset.panel=id;if(dots.has(id))b.append(el('i','cut-dk-dot'));b.onclick=()=>show(id);tabs.append(b);}
      if(L.hide.length){if(tabs.parentNode!==body)body.append(tabs);}else tabs.remove();}
    function floatBox(id){const f=el('div','cut-float');f.dataset.panel=id;f.setAttribute('role','dialog');f.setAttribute('aria-label',WORDS.title[id]);
      const hd=el('div','cut-float-hd');const t=el('b','',WORDS.title[id]);const back=btn('cut-float-btn',WORDS.dockBack,WORDS.dockBack);back.onclick=()=>dockBack(id);
      hd.append(t,el('span','cut-grow'),back);if(HIDEABLE.has(id)){const x=btn('cut-float-btn',WORDS.collapse,WORDS.collapse);x.onclick=()=>hide(id);hd.append(x);}
      hd.addEventListener('dblclick',e=>{if(e.target===hd||e.target===t)dockBack(id);});
      dragFrom(hd,id,'title');f.append(hd);
      // 右下角拉大小（resize:both），拉完记下来
      // 只记用户拉出来的大小：窗口变小时 place() 临时夹小的那次不记，不然窗口再放大浮窗回不到原来的大小
      let rt=0;f._ro=new ResizeObserver(()=>{clearTimeout(rt);rt=setTimeout(()=>{const b=L.float[id];if(!b||!f.isConnected)return;const w=Math.round(parseFloat(f.style.width)),h=Math.round(parseFloat(f.style.height));
        if(w&&h&&(w!==f._pw||h!==f._ph)&&(w!==b.w||h!==b.h)){b.w=w;b.h=h;commit(L,true);}},250);});f._ro.observe(f);
      return f;}
    function place(f,b){const W=body.clientWidth||800,H=body.clientHeight||500;const w=Math.min(b.w,W-12),h=Math.min(b.h,H-12);
      const x=b.x<0?Math.max(0,W-w-14):Math.max(0,Math.min(W-w,b.x)),y=b.y<0?Math.max(0,H-h-64):Math.max(0,Math.min(H-h,b.y));
      f.style.left=x+'px';f.style.top=y+'px';f.style.width=w+'px';f.style.height=h+'px';f._pw=Math.round(w);f._ph=Math.round(h);}
    function clampFloats(){for(const [id,f] of floats)if(L.float[id])place(f,L.float[id]);}
    // 选中片段时调整面板里才有东西：分开排时没选就写一句怎么用；标题跟着下面是属性还是成员动态
    function drawLow(){const has=!o.sideLow.classList.contains('hidden')&&o.sideLow.childElementCount>0;propsEmpty.classList.toggle('hidden',has);
      const live=has&&o.sideLow.querySelector(':scope>.cut-live');propsTitle.textContent=live?(o.liveTitle||WORDS.title.props):WORDS.title.props;}
    let dragging=false;
    function dragFrom(handle,id,kind){
      const click=keyboard=>kind==='tab'?activate(id,keyboard):kind==='whole'?wholeMenu(handle,id):kind==='grip'?menu(handle,id):null;
      handle.addEventListener('pointerdown',e=>{
        if(e.button!==0||kind==='title'&&e.target.closest('button'))return;
        e.preventDefault();e.stopPropagation();closeMenu();
        const key=leader(shown,id),g=group(shown,key);
        const ids=kind==='tab'?[id]:g.ids,active=kind==='tab'?id:g.active;
        const fl=kind==='tab'?null:floats.get(key);
        const x=e.clientX,y=e.clientY,fx=fl?.offsetLeft,fy=fl?.offsetTop;
        const name=ids.map(label).join(' · ');
        let on=false,to=null;
        handle.setPointerCapture(e.pointerId);
        const movePointer=ev=>{
          if(!on&&Math.hypot(ev.clientX-x,ev.clientY-y)<5)return;
          if(!on){
            dragging=on=true;body.classList.add('cut-dk-dragging');
            handle.classList.add('cut-dk-held');ghost.classList.remove('hidden');
            if(!fl){
              strip.classList.remove('hidden');strip.classList.toggle('blocked',!canFloat(ids));
              strip.textContent=canFloat(ids)?WORDS.strip:WORDS.blocked;
            }
          }
          to=target(ids,ev.clientX,ev.clientY,fl);
          if(fl){
            const B=body.getBoundingClientRect();
            const [left,top]=snap(key,fx+ev.clientX-x,fy+ev.clientY-y,fl.offsetWidth,fl.offsetHeight,B);
            fl.style.left=left+'px';fl.style.top=top+'px';
            if(!to)to={relocate:{x:left,y:top}};
          }
          showHint(to,ev,ids,name);
        };
        const escape=ev=>{if(ev.key==='Escape'){ev.preventDefault();ev.stopImmediatePropagation();cancel();}};
        const finish=cancelled=>{
          handle.removeEventListener('pointermove',movePointer);handle.removeEventListener('pointerup',up);
          handle.removeEventListener('lostpointercapture',cancel);handle.removeEventListener('pointercancel',cancel);
          root.removeEventListener('keydown',escape,true);root.removeEventListener('blur',cancel);
          if(handle.hasPointerCapture(e.pointerId))handle.releasePointerCapture(e.pointerId);
          dragging=false;hint.classList.add('hidden');ghost.classList.add('hidden');
          strip.classList.add('hidden');strip.classList.remove('over');
          handle.classList.remove('cut-dk-held');body.classList.remove('cut-dk-dragging');
          if(!cancelled){
            if(!on){if(kind==='tab')doc.activeElement?.blur?.();click(false);}
            else if(to?.relocate&&L.float[key]){Object.assign(L.float[key],to.relocate);save(store,L);}
            else if(to)move(ids,to,active);
          }
          if(on)resize();
        };
        const cancel=()=>finish(true),up=()=>finish(false);
        handle.addEventListener('pointermove',movePointer);handle.addEventListener('pointerup',up);
        handle.addEventListener('pointercancel',cancel);handle.addEventListener('lostpointercapture',cancel);
        root.addEventListener('keydown',escape,true);root.addEventListener('blur',cancel);
      });
      if(kind!=='title')handle.addEventListener('click',e=>{if(e.detail===0)click(true);});
    }
    function target(ids,cx,cy,fl){
      const B=body.getBoundingClientRect(),x=cx-B.left,y=cy-B.top;
      const inside=r=>cx>=r.left&&cx<=r.right&&cy>=r.top&&cy<=r.bottom;
      if(!fl&&top&&inside(top.getBoundingClientRect())){
        if(!canFloat(ids))return null;
        const w=Math.min(340,B.width-12),h=Math.min(420,B.height-12);
        const [left,above]=snap(null,x-w/2,16,w,h,B);
        const rect={x:left,y:above,w,h};return {float:rect,rect};
      }
      if(!inside(B))return null;
      const items=[...places].reverse();
      const hit=items.find(p=>p.float&&floats.get(p.key)!==fl&&inside(floats.get(p.key).getBoundingClientRect()));
      const p=hit||items.find(p=>!p.float&&inside(p.element.getBoundingClientRect()));
      const inBar=p?.bar&&inside(p.bar.parentNode.getBoundingClientRect());
      if(!hit&&!fl&&!inBar)for(const z of ['left','right']){
        if(!shown[z]&&(z==='left'?x<24:x>B.width-24))
          return {z,side:'new',rect:{x:z==='left'?0:B.width*.78,y:0,w:B.width*.22,h:B.height}};
      }
      if(!p||fl&&!inBar||p.float&&!canFloat(ids))return null;
      const g=group(shown,p.key),anchor=g.ids.find(id=>!ids.includes(id));
      if(!anchor)return null;
      const r=(p.float?floats.get(p.key):p.element).getBoundingClientRect();
      const rx=(cx-r.left)/r.width,ry=(cy-r.top)/r.height;
      const distances={before:rx,after:1-rx,above:ry,below:1-ry};
      let side=Object.keys(distances).reduce((a,b)=>distances[a]<=distances[b]?a:b);
      const rect={x:r.left-B.left,y:r.top-B.top,w:r.width,h:r.height};
      if(inBar||p.float||distances[side]>.2){
        if(!inBar&&g.ids.some(id=>ids.includes(id)))return null;
        const to={anchor,side:'center',rect};
        if(inBar){
          let end=p.bar.getBoundingClientRect().left;
          to.index=g.ids.length;
          for(const b of p.bar.querySelectorAll('.cut-dk-page:not([hidden])')){
            const a=b.getBoundingClientRect();
            if(cx<a.left+a.width/2){to.index=g.ids.indexOf(b.dataset.panel);end=a.left;break;}
            end=a.right;
          }
          to.line=end-r.left;
        }
        return to;
      }
      if(p.z==='left'||p.z==='right')side=ry<.5?'above':'below';
      if(side==='before'||side==='after'){
        const c=colEls.find(c=>c.z===p.z&&c.i===p.i).el.getBoundingClientRect();
        rect.y=c.top-B.top;rect.h=c.height;rect.w/=2;if(side==='after')rect.x+=rect.w;
      }else{
        rect.h/=2;if(side==='below')rect.y+=rect.h;
      }
      return {anchor,side,z:p.z,i:p.i,k:p.k,rect};
    }
    // 吸附：离面板区边缘、别的小窗边缘 12 像素以内就贴上去
    function snap(id,x,y,w,h,B){const S=12;const xs=[0,B.width],ys=[0,B.height];
      for(const [k,f] of floats)if(k!==id){xs.push(f.offsetLeft,f.offsetLeft+f.offsetWidth);ys.push(f.offsetTop,f.offsetTop+f.offsetHeight);}
      for(const v of xs){if(Math.abs(x-v)<S)x=v;else if(Math.abs(x+w-v)<S)x=v-w;}
      for(const v of ys){if(Math.abs(y-v)<S)y=v;else if(Math.abs(y+h-v)<S)y=v-h;}
      return [Math.max(0,Math.min(B.width-Math.min(w,B.width),x)),Math.max(0,Math.min(B.height-Math.min(h,B.height),y))];}
    function showHint(to,ev,ids,name){
      const B=body.getBoundingClientRect();
      strip.classList.toggle('over',!!to?.float);
      ghost.textContent=name;
      if(!to)ghost.append(el('small','',WORDS.cancel));
      ghost.style.left=Math.min(B.width-ghost.offsetWidth-4,ev.clientX-B.left+14)+'px';
      ghost.style.top=Math.max(0,Math.min(B.height-ghost.offsetHeight-4,ev.clientY-B.top+10))+'px';
      ghost.classList.toggle('hidden',!!to?.relocate);if(!to?.rect){hint.classList.add('hidden');return;}
      const r=to.rect;hint.classList.toggle('float',!!to.float);
      hint.replaceChildren();
      if(to.side==='center'){
        const preview=el('div','cut-dk-preview'),g=members(shown,to.anchor);
        const list=g.filter(x=>!ids.includes(x));
        const index=to.index==null?list.length:g.slice(0,to.index).filter(x=>!ids.includes(x)).length;
        list.splice(index,0,...ids);
        for(const id of list)preview.append(el('span',ids.includes(id)?'incoming':'',label(id)));
        hint.append(preview);
        if(to.line!=null){const line=el('i','cut-dk-line');line.style.left=(to.line-3)+'px';hint.append(line);}
      }
      hint.append(el('span','cut-dk-tip',to.float?WORDS.floatHere:to.side==='center'?WORDS.merge:WORDS.dropHere));
      hint.style.left=r.x+'px';hint.style.top=r.y+'px';hint.style.width=r.w+'px';hint.style.height=r.h+'px';hint.classList.remove('hidden');
    }
    function commit(next,quiet){L=fix(next);save(store,L);render(!!quiet);}
    function move(ids,to,active){
      // 只在往临时组中放入面板或搬整组时，才接受临时组合。
      const accept=to.side==='center'&&temporary.has(leader(shown,to.anchor))||
        Array.isArray(ids)&&ids.length>1&&temporary.has(leader(shown,ids[0]));
      const base=accept?shown:L;
      if(to.anchor&&to.side!=='center')to={...to,...where(base,to.anchor)};
      const n=put(base,ids,to,active);if(n)commit(n);
    }
    function hide(id){if(HIDEABLE.has(id))move(id,{hide:true});}
    function home(id){
      if(id==='chat')return L.right?{z:'right',side:'below',k:L.right.p.length}:{z:'right',side:'new'};
      if(id==='props')return {z:'top',i:Math.max(0,L.top.length-1),side:'after'};
      return {z:'top',i:0,side:'before'};
    }
    function show(id){
      if(L.hide.includes(id))commit(put(L,id,restoreTarget(L,id)||home(id)));
      activate(id);
      if(id==='chat')o.onShowChat?.();
    }
    function dockBack(id,whole=false){move(whole?members(L,id):id,home(id));}
    function usePreset(k){if(!PRESETS[k])return;choices={};commit(PRESETS[k]());}
    function floatAt(anchor){
      const B=body.getBoundingClientRect(),A=anchor.getBoundingClientRect();
      return {float:{x:Math.max(0,A.left-B.left),y:Math.max(0,A.top-B.top),w:340,h:420}};
    }
    function tabMenu(b,id){
      const anchor=members(shown,id).find(x=>x!==id),w=where(shown,id);
      const split=side=>{
        if(w.float)return dockBack(id);
        if(w.z==='right'&&side==='after')return move(id,{z:'top',i:L.top.length,side:'after'});
        if(w.z==='left'&&side==='after')return move(id,{z:'top',i:0,side:'before'});
        move(id,{anchor,side,...w});
      };
      const items=w.float?[{name:WORDS.dockBack,run:()=>dockBack(id)}]:[
        {name:WORDS.toRight,run:()=>split('after')},{name:WORDS.below,run:()=>split('below')}];
      if(HIDEABLE.has(id))items.push({name:WORDS.solo,run:()=>move(id,floatAt(b))},{name:WORDS.collapse,run:()=>hide(id)});
      popup(b,items);
    }
    function wholeMenu(b,key){
      const g=group(shown,key),items=[];
      if(shown.float[key])items.push({name:WORDS.dockBack,run:()=>dockBack(key,true)});
      else if(canFloat(g.ids))items.push({name:WORDS.allFloat,run:()=>move(g.ids,floatAt(b),g.active)});
      items.push({name:WORDS.separate,run:()=>{
        let next=shown;
        for(const id of g.ids.slice(1).reverse()){
          const w=where(next,g.ids[0]);
          next=put(next,id,w.float?home(id):{...w,side:'below'});
        }
        commit(next);
      }});
      popup(b,items);
    }
    // 点把手（没拖）出的小菜单
    let open=null;
    function closeMenu(){if(open){open.remove();open=null;doc.removeEventListener('pointerdown',outside,true);}}
    function outside(e){if(open&&!open.contains(e.target))closeMenu();}
    function popup(anchor,items){closeMenu();const m=el('div','cut-dk-menu');m.setAttribute('role','menu');
      for(const it of items){if(it==='-'){m.append(el('div','cut-dk-sep'));continue;}if(it.head){m.append(el('div','cut-menu-h',it.head));continue;}
        const b=btn('cut-dk-item'+(it.on?' on':''),'');b.setAttribute('role','menuitem');b.append(el('span','cut-menu-name',it.name));if(it.sub)b.append(el('span','cut-menu-sub',it.sub));
        b.onclick=()=>{closeMenu();it.run();};m.append(b);}
      const host=o.menuHost||body;host.append(m);const A=anchor.getBoundingClientRect(),H=host.getBoundingClientRect();
      const left=Math.max(6,Math.min(H.width-m.offsetWidth-6,A.left-H.left));m.style.left=left+'px';m.style.top=Math.max(4,Math.min(H.height-m.offsetHeight-4,A.bottom-H.top+4))+'px';
      open=m;doc.addEventListener('pointerdown',outside,true);const f=m.querySelector('button');if(f)f.focus();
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
    function ping(id,count){
      const changed=id==='props'?count&&count!==seen[id]:count>seen[id];
      if(changed&&hidden(id)&&!dots.has(id)){dots.add(id);paintDots();}
      seen[id]=count;
    }
    return {body,start,render,show,hide,usePreset,button,ping,hidden,lowChanged:drawLow,closeMenu,state:()=>({layout:clone(L),name:named(L)}),set:x=>commit(x),panels:P,words:WORDS};
  }
  const api={fold,group,leader,restoreTarget,WORDS,PRESETS,ORDER,IDS,KEY,fix,put,take,where,named,same,menuItems,load,save,create};
  root.CutDock=api;
  if(typeof module==='object'&&module.exports)module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
