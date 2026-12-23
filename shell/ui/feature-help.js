// 逐功能教程使用本机的独立阅读标记。这里不接收项目、聊天或凭据数据。
(function (win) {
  'use strict';
  const {ui,features}=win.CreatorFeatureCopy, doc=win.document;
  const groups={
    main:['home','project','members','aiTalk','files','cut','previs','review','check','post','timer','canvas','quota','settings'],
    studio:['board','inbox','manager','search','lanes','flows','clients','queueTab','versions','automation','usage','key','notify']
  };
  const paths={
    home:'M3 11l9-8 9 8M5 10v11h5v-7h4v7h5V10',
    project:'M3 4h18v13H10l-5 4v-4H3zM7 9h10M7 13h6',
    members:'M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M2 20a7 6 0 0 1 14 0M17 5a3 3 0 0 1 0 6M18 14q4 1 4 6',
    aiTalk:'M2 3h14v11H9l-4 3v-3H2zM19 8h3v10h-3v3l-4-3h-4',
    files:'M2 6h8l2 2h10v12H2zM2 11h20',
    cut:'M8 7a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 8l13 12M8 16 21 4',
    previs:'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5M12 12v10',
    review:'M3 4h18v16H3zM10 8l6 4-6 4z',
    check:'M4 3h16v18H4zM8 12l3 3 6-7',
    post:'M12 3v18M3 6h18v12H3zM7 10v4M17 10v4M15 12h4',
    timer:'M21 13a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 8v5l4 2M2 6l4-4M18 2l4 4',
    canvas:'M3 4h18v13H3zM12 17v4M8 21h8M7 12l3-4 3 4 4-3',
    quota:'M3 17a10 10 0 1 1 18 0M12 15l5-6M5 20h14',
    settings:'M3 6h5m4 0h9M3 12h12m4 0h2M3 18h3m4 0h11M8 4v4h4V4zM15 10v4h4v-4zM6 16v4h4v-4z',
    board:'M3 4h18v16H3zM3 10h18M10 10v10',
    inbox:'M6 4h12l4 10v6H2v-6zM2 14h6l2 3h4l2-3h6',
    manager:'M3 5h7l2 3h9v12H3zM12 11v6M9 14h6',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
    lanes:'M2 10h4v4H2zM6 12h10M10 12V7q0-3 3-3h3M10 12v5q0 3 3 3h3M16 2h6v4h-6zM16 10h6v4h-6zM16 18h6v4h-6z',
    flows:'M3 11a9 9 0 0 1 16-5l2 2m-6 0h6V2M21 13a9 9 0 0 1-16 5l-2-2m6 0H3v6M10 9l5 3-5 3z',
    clients:'M5 3h15v18H5zM3 7h4M3 12h4M3 17h4M15 9a2 2 0 1 1-4 0 2 2 0 1 1 4 0M9 17a4 4 0 0 1 8 0',
    queueTab:'M3 5h18M3 11h8M3 17h5M22 16a5 5 0 1 1-10 0 5 5 0 1 1 10 0M17 13v3l2 1',
    versions:'M4 3v5h5M4 8a9 9 0 1 1 0 8M12 7v5l4 2',
    automation:'M7 2v4M17 2v4M3 9h18M3 5h18v15H3zM8 13h2v3H8zM14 13h2',
    usage:'M4 20V9h3v11zM11 20V4h3v16zM18 20v-7h3v7z',
    key:'M14 14a6 6 0 1 0-4-4l-7 7v4h4v-3h3v-2zM16 7h.1',
    notify:'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zM10 20q2 3 4 0',
    book:'M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14',
    close:'M6 6l12 12M18 6 6 18',
    more:'M6 9l6 6 6-6'
  };
  const seen=new Set(), prefix='creator.featureHelp.v1.';
  let current=null, note=null;
  // 开、关时在 window 上发一声：教程挡着页面期间，别的部件可以停表（memory-card.js 的浮动提示）。
  const told=()=>win.dispatchEvent?.(new win.Event('creator-feature-help'));
  function read(key) {
    if (seen.has(key)) return true;
    try { return win.localStorage.getItem(prefix+key)==='1'; } catch { return false; }
  }
  function record(key) {
    seen.add(key);
    try { win.localStorage.setItem(prefix+key,'1'); } catch { /* 存储被禁止时在当前窗口记住。 */ }
  }
  function el(tag,cls,text) {
    const n=doc.createElement(tag);
    n.className=cls;
    if(text) n.textContent=text;
    return n;
  }
  function icon(key) {
    const svg=doc.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    svg.setAttribute('class','fh-icon');
    const path=doc.createElementNS('http://www.w3.org/2000/svg','path');
    path.setAttribute('d',paths[key]);
    svg.append(path);
    return svg;
  }
  function button(cls,label,click,glyph) {
    const b=el('button',cls);
    b.type='button'; b.onclick=click;
    if(glyph) b.append(icon(glyph));
    if(label) b.append(el('span','',label));
    return b;
  }
  function finish(save) {
    const c=current;
    if(!c) return;
    current=null;
    if(save && c.key) record(c.key);
    if(c.dialog.open) c.dialog.close();
    c.dialog.remove();
    if(c.back?.isConnected) c.back.focus({preventScroll:true});
    told();
  }
  // 外部切换项目、关闭所属窗口不算看完。
  function cancel(parent) {
    if(note && (!parent || note.parent===parent)) endNote(false);
    if(current && (!parent || current.parent===parent)) finish(false);
  }
  function header(c,key,title) {
    const head=el('header','fh-header'), mark=el('span','fh-mark');
    mark.append(icon(key));
    const heading=el('h2','fh-title',title); heading.id='fh-title';
    const close=button('fh-close',null,()=>finish(true),'close');
    close.title=ui.close;close.setAttribute('aria-label',ui.close);
    head.append(mark,heading,close);
    c.dialog.replaceChildren(head);
    c.dialog.setAttribute('aria-labelledby',heading.id);
    c.dialog.setAttribute('aria-describedby','fh-purpose');
  }
  function detail(c,key) {
    const f=features[key], d=c.dialog;
    c.key=key;
    d.dataset.feature=key;
    header(c,key,f.name);
    const lead=el('p','fh-purpose',f.purpose);lead.id='fh-purpose';
    const body=el('div','fh-content');
    body.append(lead,el('h3','fh-label',ui.when),el('p','fh-copy',f.when),
      el('h3','fh-label',ui.result),el('p','fh-copy',f.result));
    const foot=el('footer','fh-foot');
    const done=button('fh-done',ui.ack,()=>{
      if(!c.catalog) return finish(true);
      record(key);
      contents(c,key);
    });
    done.autofocus=true;
    foot.append(done);
    d.append(body,foot);
    if(d.open) done.focus();
  }
  function contents(c,backTo) {
    const d=c.dialog;
    c.key=null;
    d.dataset.feature='catalog';
    header(c,'book',ui.catalog);
    const body=el('div','fh-content'), lead=el('p','fh-catalog-hint',ui.catalogHint);
    lead.id='fh-purpose';body.append(lead);
    let focus;
    for(const [group,keys] of Object.entries(groups)) {
      const grid=el('div','fh-grid');
      for(const k of keys) {
        const b=button('fh-topic',features[k].name,()=>detail(c,k),k);
        b.dataset.topic=k;grid.append(b);
        if(k===backTo || !focus) focus=b;
      }
      body.append(el('h3','fh-label',ui[group]),grid);
    }
    d.append(body);
    if(d.open) focus.focus(); else focus.autofocus=true;
  }
  // 第一次走到一处：右下角放一张小卡，不挡着页面，照常点、照常用；看完点「知道了」，不管它也会自己收。整篇在「功能教程」里随时能看
  function endNote(save) {
    const n=note;
    if(!n) return;
    note=null;clearInterval(n.timer);
    // 换页时已经摆了几秒的算看过，不会每次来都再摆一遍
    if(save || n.shown>=4000) record(n.key);
    keepEnd(()=>n.box.remove());
  }
  // 摆上、收走小卡，对话会变矮变高：原来停在最新一句的还停在最新一句，往回翻着的不动。
  // 项目页的对话自己记着是不是在最底下（atEnd）；剪辑页的照它跟新话的算法，离底 60 像素以内
  function keepEnd(move) {
    const ends=[...doc.querySelectorAll('#project-page .chat,#cut-page .cut-chat-list')].filter(c=>c.atEnd??c.scrollHeight-c.scrollTop-c.clientHeight<60);
    move();
    for(const c of ends) c.scrollTop=c.scrollHeight;
  }
  // 右下角已经摆着「记下了什么」那张卡：先让它，这一处下次来再说
  const taken=()=>{const m=doc.getElementById?.('memory-float');return !!m&&!m.hidden;};
  // 小卡不浮在页面上：摆进眼前这一处，占自己的位置，发送键、停的按钮、片段、选项都不压住。
  // 每处写着摆进哪一块、排在谁前面；都不在眼前时排在整页下面（.content），页面跟着变矮，看完就还回去
  const SPOTS=[['.fx .fx-card'],['#home-page .dock',':first'],['#project-page .dock',':first'],['#cut-page .cut-chat','.cut-chat-form'],['#review-page .rv-side','.rv-send'],['.at-main','#error']];
  function spot(parent) {
    if(parent) return [parent.querySelector('.su-main')||parent,null];
    for(const [where,before] of SPOTS) {
      const at=doc.querySelector(where);
      if(!at?.getClientRects?.().length) continue;
      const r=at.getBoundingClientRect();
      if(!at.contains(doc.elementFromPoint(r.left+r.width/2,r.top+r.height/2))) continue;   // 被别的东西盖着，或者滚到窗口外面了
      const err=at.querySelector('#error');   // 出错条挪进说话框那一块时总在最上面，小卡排在它后面
      return [at,before===':first'?(err?err.nextSibling:at.firstChild):before&&at.querySelector(before)];
    }
    return [doc.querySelector('.content')||doc.body,null];
  }
  // 摆好了回 true；加成员的弹窗（.bw-mask）盖着整页时看不清也按不到，先收着，弹窗关了再摆
  function place(n) {
    if(!n.parent && doc.querySelector('.bw-mask')) {
      if(n.on) keepEnd(()=>n.box.remove());
      n.on=null;return false;
    }
    const [at,before]=spot(n.parent);
    if(n.on===at && n.box.isConnected!==false) { fit(n);return true; }
    n.on=at;n.box.classList.toggle('fh-in',at!==doc.body);
    keepEnd(()=>at.insertBefore(n.box,before||null));
    fit(n);
    return true;
  }
  // 剪辑页右栏矮的时候，整张小卡会把对话挤没。量一下对话还剩多高：露不全最新一句（很长的按三行算），就收成标题加一句话（.fh-short），点小箭头看全文。
  // 收了就不来回变，窗口大小变了才重新量。别处的小卡不收；选中片段、小卡先让开的时候（offsetParent 是 null）不量，不然属性收走以后它就一直收着
  function fit(n) {
    const list=n.on.classList?.contains('cut-chat')?n.on.querySelector('.cut-chat-list'):null, c=n.box.classList, size=list?win.innerWidth+'x'+win.innerHeight:'';
    const tight=()=>{const m=[...list.querySelectorAll('.cut-msg')].pop();return list.clientHeight<Math.min(m?m.offsetHeight:58,102)+12;};
    if(list && n.box.offsetParent===null) return;
    if(n.size===size && (!list || c.contains('fh-short') || !tight())) return;
    n.size=size;
    keepEnd(()=>{c.remove('fh-short');if(list && tight()) c.add('fh-short');});
  }
  function tell(key,parent) {
    if(taken() || current || win.CreatorTour?.running() || win.CreatorOnboard?.busy()) return;
    if(parent ? !parent.open : doc.querySelector('dialog[open]')) return;
    endNote(false);
    const f=features[key], box=el('aside','fh-note'), head=el('header','fh-note-head'), mark=el('span','fh-mark');
    mark.append(icon(key));
    const close=button('fh-close',null,()=>endNote(true),'close');
    close.title=ui.close;close.setAttribute('aria-label',ui.close);
    // 收起来的小卡才看得见的小箭头：看全文、收回去。全文自己会滚，键盘也要能停上去
    const copy=el('p','fh-copy',f.result), more=button('fh-more',null,()=>keepEnd(()=>open(!box.classList.contains('fh-open'))),'more');
    const open=on=>{box.classList.toggle('fh-open',on);more.title=on?ui.less:ui.more;more.setAttribute('aria-label',more.title);more.setAttribute('aria-expanded',String(on));if(on) copy.setAttribute('tabindex','0');else copy.removeAttribute('tabindex');};
    open(false);
    head.append(mark,el('b','fh-note-title',f.name),more,close);
    const foot=el('div','fh-note-foot');foot.append(button('fh-done',ui.ack,()=>endNote(true)));
    box.setAttribute('role','status');box.dataset.feature=key;
    box.append(head,el('p','fh-note-lead',f.purpose),copy,foot);
    const n=note={box,key,parent,shown:0,left:20000};   // shown：露在外面多少毫秒了
    n.timer=setInterval(()=>{
      if(taken()) { if(note===n) endNote(false); return; }
      if(!place(n)) return;   // 页面刚打开时那一块可能还没画好，或者重画了、被盖住了：换到该在的地方。被弹窗盖着的时候不算时间
      n.shown+=500;
      if(doc.hasFocus&&!doc.hasFocus() || box.matches(':hover') || box.contains(doc.activeElement)) return;
      n.left-=500;
      if(n.left<=0 && note===n) endNote(true);
    },500);
    place(n);
  }
  function show(key,parent) {
    endNote(false);
    if(current || win.CreatorTour?.running() || win.CreatorOnboard?.busy()) return;
    if(parent ? !parent.open : doc.querySelector('dialog[open]')) return;
    const dialog=el('dialog','fh-dialog');
    const c={dialog,back:doc.activeElement,parent,catalog:!key};
    if(key) detail(c,key);else contents(c);
    dialog.addEventListener('cancel',e=>{e.preventDefault();finish(true);});
    dialog.addEventListener('close',()=>{if(current===c) finish(false);});
    dialog.addEventListener('keydown',e=>e.stopPropagation());
    doc.body.append(dialog);
    try { dialog.showModal(); current=c; } catch { dialog.remove(); return; }
    told();
  }
  function visit(key,parent) {
    if(Object.hasOwn(features,key) && !read(key)) tell(key,parent);
  }
  function replay(key,parent) {
    if(Object.hasOwn(features,key)) show(key,parent);
  }
  function catalogButton() {
    return button('set-act fh-catalog',ui.catalog,()=>show(null),'book');
  }
  // 剪辑和预演在 document 的捕获阶段收快捷键。按键留给最上层的原生对话框。
  // 焦点在右下角那张小卡上时，按键只归小卡：空格是按下按钮，不是播放；Delete 不删底下选中的片段。
  win.addEventListener('keydown',e=>{
    if(note?.box.contains(e.target)) {
      e.stopPropagation();
      if(e.key==='Escape' && !e.isComposing) { e.preventDefault(); endNote(true); }
      return;
    }
    if(!current?.dialog.contains(e.target)) return;
    e.stopPropagation();
    // 同一次转义不能把下层协作窗口也关掉。
    if(e.key==='Escape' && !e.isComposing) { e.preventDefault(); finish(true); }
  },true);
  win.CreatorFeatureHelp={visit,replay,cancel,catalogButton,active:()=>!!current};
  if(doc.getElementById('at-rows')) visit('aiTalk');
})(window);
