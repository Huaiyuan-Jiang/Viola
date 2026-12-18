// 「AI 之间的对话」窗口的页面和画面。逻辑在 talk.js（window.CreatorTalk），这里只管 DOM：
// 每秒取一次，只把新来的接到底下，答复到了只换那一条问；停在底部就跟着到底，往上翻着就不动，底下出一个按钮。
// 所有文字都用 textContent 写，不拼 HTML。
(function(root){
  const CHUNK=200;      // 一次画多少条：刚打开画最新的这么多，往上翻再接这么多
  const TRIM_AT=500;    // 停在底部时画着的超过这么多，就把最上面的收起来，只留 KEEP 条
  const KEEP=300;
  const THEME_KEY='creator-theme';

  // 深浅色跟主窗口：读同一个 localStorage 值，只读不写；主窗口切换时跟着换。
  function readTheme(storage,mm){
    try{const v=storage&&storage.getItem(THEME_KEY);if(v==='light'||v==='dark')return v;}catch(e){}
    try{return mm&&mm('(prefers-color-scheme:dark)').matches?'dark':'light';}catch(e){return 'light';}
  }

  function createView(o){
    const doc=o.doc,api=o.api,T=o.T,win=o.win||{};
    const setTimer=o.setTimer||((f,ms)=>setTimeout(f,ms)),clearTimer=o.clearTimer||(t=>clearTimeout(t));
    const $=id=>doc.getElementById(id);
    const list=$('at-list'),rows=$('at-rows'),older=$('at-older'),empty=$('at-empty'),jump=$('at-jump'),
      count=$('at-count'),winTitle=$('win-title'),errBox=$('error'),errText=$('error-text');
    const store=T.createStore();
    const nodes=new Map();          // 条目 id → 画好的那一条
    let start=0;                    // 画着的第一条在 store.items 里的位置
    let unseen=0,timer=null,stopped=false,loaded=false,refetchStreak=0;
    let pinned=true;                // 用户停在底部（滚动时更新）；窗口变小时靠它继续贴着底
    const shown={};                 // 这些字和开关只在真变了时才写，空闲时一次 DOM 都不动

    function el(tag,cls,text){const n=doc.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
    function setText(key,node,text){if(shown[key]===text)return;shown[key]=text;node.textContent=text;}
    function setHidden(key,node,hidden){if(shown[key]===hidden)return;shown[key]=hidden;node.classList.toggle('hidden',hidden);}

    // 头像：和主窗口一样的 32 像素静止小人。格子里的名字是给小人认颜色用的，CSS 不显示，格子对读屏也隐藏。
    function avatar(seat){
      const slot=el('span','figure-slot');slot.setAttribute('aria-hidden','true');
      const c=doc.createElement('creator-agent-card');c.style.setProperty('--xr-still','1');
      c.setAttribute('name',seat);c.setAttribute('state','');slot.append(c);return slot;
    }
    function row(item){
      const v=T.view(item,store,o.now?o.now():undefined);
      const box=el('article','msg at-row k-'+v.kind);box.dataset.id=v.id;
      const av=el('div','av');av.append(avatar(item.seat));
      const body=el('div','mb'),head=el('div','mh');
      head.append(el('b','',v.from),el('span','chip at-kind'+(v.kind==='ask'?' accent':v.kind==='answer'?' outline':''),v.verb));
      if(v.to)head.append(el('b','',v.to));
      if(v.time){const tm=el('span','tm',v.time);tm.setAttribute('title',v.timeFull);head.append(tm);}
      if(v.status){
        if(v.status.done){
          const b=el('button','chip ok at-status',v.status.text);b.type='button';b.setAttribute('title','跳到回复');
          b.addEventListener('click',()=>reveal(v.status.target));head.append(b);
        }else head.append(el('span','chip outline at-status',v.status.text));
      }
      const bubble=el('div','bubble');
      for(const q of v.quotes){
        if(q.target){const b=el('button','at-quote','「'+q.text+'」');b.type='button';b.setAttribute('title','跳到原来那句');
          b.addEventListener('click',()=>reveal(q.target));bubble.append(b);}
        else bubble.append(el('div','at-quote','回的那句不在这里'));
      }
      // AI 写的 Markdown 记号显示成样子，不露记号（md.js，只建元素、只写 textContent）
      const mt=el('div','mt',win.CreatorMd?undefined:v.text);if(win.CreatorMd)mt.append(win.CreatorMd.render(doc,v.text));bubble.append(mt);
      body.append(head,bubble);box.append(av,body);
      return box;
    }
    function rendered(){return store.items.length-start;}
    function counts(){
      setText('count',count,'');
      setText('empty',empty,'这个项目里的 AI 还没有互相说过话。');
      setHidden('emptyHidden',empty,!loaded||store.items.length>0);
      setHidden('olderHidden',older,start<=0);
    }
    function showJump(){
      if(unseen>0)setText('jump',jump,'有 '+unseen+' 条新的，点这里到最新');
      setHidden('jumpHidden',jump,unseen<=0);
    }
    function toBottom(){list.scrollTop=list.scrollHeight;pinned=true;unseen=0;showJump();}
    // 整份重画：刚打开、换了项目、改了称呼时才走这里，只画最新的 CHUNK 条
    function redraw(keepStart){
      rows.replaceChildren();nodes.clear();
      start=keepStart?Math.min(start,store.items.length):Math.max(0,store.items.length-CHUNK);
      const batch=[];
      for(let i=start;i<store.items.length;i++){const n=row(store.items[i]);nodes.set(store.items[i].id,n);batch.push(n);}
      if(batch.length)rows.append(...batch);
      counts();
    }
    // 往上接更早的一段，看着的那一条不动
    function showOlder(){
      if(start<=0)return;
      const before=list.scrollHeight,top=list.scrollTop;
      const s=Math.max(0,start-CHUNK),batch=[];
      for(let i=s;i<start;i++){const n=row(store.items[i]);nodes.set(store.items[i].id,n);batch.push(n);}
      rows.prepend(...batch);start=s;
      list.scrollTop=top+(list.scrollHeight-before);
      counts();
    }
    // 停在底部时，画着的太多就把最上面的收起来（往上翻会再接回来），这样开着一整天也不越来越慢
    function trimTop(){
      if(rendered()<=TRIM_AT)return;
      const to=store.items.length-KEEP;
      for(let i=start;i<to;i++){const n=nodes.get(store.items[i].id);if(n){n.remove();nodes.delete(store.items[i].id);}}
      start=to;counts();
    }
    function reveal(id){
      const idx=store.index.get(id);if(idx===undefined)return;
      while(idx<start)showOlder();
      const n=nodes.get(id);if(!n)return;
      if(typeof n.scrollIntoView==='function')n.scrollIntoView({block:'center'});
      n.classList.add('at-flash');setTimer(()=>n.classList.remove('at-flash'),1600);
    }

    function draw(r){
      if(r.meta){
        win.XR_SEATS=store.seats.slice();
        const title=store.projectName?'AI 之间的对话 · '+store.projectName:'AI 之间的对话';
        setText('title',winTitle,title);if(shown.docTitle!==title){shown.docTitle=title;doc.title=title;}
      }
      const first=!loaded;loaded=true;
      if(r.reset||first){redraw(false);toBottom();return;}
      if(r.renamed){const top=list.scrollTop;redraw(true);list.scrollTop=top;return;}
      if(!r.added.length&&!r.changed.length)return;
      // 先量在不在底部，再动 DOM
      const stick=pinned||T.atBottom({scrollHeight:list.scrollHeight,scrollTop:list.scrollTop,clientHeight:list.clientHeight});
      for(const item of r.changed){
        const old=nodes.get(item.id);if(!old)continue;
        const above=!stick&&typeof old.offsetTop==='number'&&old.offsetTop+old.offsetHeight<=list.scrollTop;
        const h=above?old.offsetHeight:0;
        const n=row(item);old.replaceWith(n);nodes.set(item.id,n);
        if(above)list.scrollTop+=n.offsetHeight-h;
      }
      if(r.added.length){
        const batch=[];
        for(const item of r.added){const n=row(item);nodes.set(item.id,n);batch.push(n);}
        rows.append(...batch);
      }
      counts();
      if(stick){trimTop();toBottom();}
      else if(r.added.length){unseen+=r.added.length;showJump();}
    }

    function showError(text){setText('error',errText,text);setHidden('errorHidden',errBox,false);}
    function hideError(){if(shown.errorHidden===false)setHidden('errorHidden',errBox,true);}

    async function tick(){
      timer=null;if(stopped)return;
      let delay=1000;
      try{
        if(!api||typeof api.snapshot!=='function')throw new Error('没有 aiTalk');
        const snap=await api.snapshot(T.known(store));
        if(stopped)return;
        const r=T.apply(store,snap);
        // 对不上（换了项目、重启过）：马上带 null 再拿一次整份，连着对不上就回到每秒一次
        if(r.refetch)delay=refetchStreak++<2?0:1000;
        else{refetchStreak=0;draw(r);}
        hideError();
      }catch(e){
        showError(api&&typeof api.snapshot==='function'?'暂时读不到对话，每秒会自动再试。':'这个窗口还没接上软件，读不到对话。');
      }
      if(!stopped)timer=setTimer(tick,delay);
    }

    list.addEventListener('scroll',()=>{
      pinned=T.atBottom(list);
      if(pinned){if(unseen){unseen=0;showJump();}}
      else if(list.scrollTop<200&&start>0)showOlder();
    });
    // 窗口变小时不会有滚动事件；原来贴着底的，继续贴着底
    if(typeof win.addEventListener==='function')win.addEventListener('resize',()=>{if(pinned&&loaded)toBottom();});
    older.addEventListener('click',showOlder);
    jump.addEventListener('click',toBottom);
    const caps=typeof doc.querySelectorAll==='function'?doc.querySelectorAll('[data-window]'):[];
    for(const b of caps)b.addEventListener('click',()=>{
      if(!api||typeof api.windowControl!=='function')return;
      Promise.resolve().then(()=>api.windowControl(b.dataset.window)).catch(()=>{});
    });

    return {store,tick,
      // 时间格式换了：已经画出来的那些按新格式重画一遍，停在原来的位置
      relabel(){if(!loaded)return;const top=list.scrollTop;redraw(true);list.scrollTop=top;},
      start(){stopped=false;if(timer===null)tick();},
      stop(){stopped=true;if(timer!==null){clearTimer(timer);timer=null;}},
      visibleText:()=>rows.textContent,
      state:()=>({start,rendered:rendered(),unseen,nodes:nodes.size})};
  }

  const api={createView,readTheme,CHUNK,TRIM_AT,KEEP};
  root.CreatorTalkView=api;
  if(typeof module!=='undefined'&&module)module.exports=api;

  // 只在真页面里自己跑起来；node 测试里没有 document，不会动。
  if(typeof document!=='undefined'&&document&&document.documentElement&&typeof document.addEventListener==='function'){
    const setTheme=()=>{let s=null;try{s=root.localStorage;}catch(e){}document.documentElement.dataset.theme=readTheme(s,root.matchMedia&&root.matchMedia.bind(root));};
    setTheme();
    // 主窗口设置页存的时间格式（creator-view 的 clock），只读不写
    const setClock=()=>{let v=null;try{v=JSON.parse(root.localStorage.getItem('creator-view')||'null');}catch(e){v=null;}
      if(root.CreatorTalk&&root.CreatorTalk.setClock)root.CreatorTalk.setClock(v&&v.clock);};
    setClock();
    if(typeof root.addEventListener==='function')root.addEventListener('storage',e=>{if(!e||e.key===THEME_KEY||e.key===null)setTheme();
      if(!e||e.key==='creator-view'||e.key===null){setClock();if(root.aiTalkPage)root.aiTalkPage.relabel();}});
    // 深浅色选「跟随系统」时存的值不变、不会有 storage 事件，系统一换要自己跟着换
    try{const mm=root.matchMedia&&root.matchMedia('(prefers-color-scheme: dark)');if(mm&&mm.addEventListener)mm.addEventListener('change',setTheme);}catch(e){}
    document.addEventListener('DOMContentLoaded',()=>{
      if(!document.getElementById('at-list')||!root.CreatorTalk)return;
      const view=createView({doc:document,api:root.aiTalk,T:root.CreatorTalk,win:root});
      root.aiTalkPage=view;view.start();
    });
  }
})(typeof window==='undefined'?globalThis:window);
