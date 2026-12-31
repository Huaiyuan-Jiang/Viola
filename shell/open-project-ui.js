// 打开小薇工程（页面这一半）：选文件、拖进来、双击进来，三条路都出同一张卡。先看清楚叫什么、多大、放在哪、少了什么，点「打开」才开始解。
// 两套界面共用：旧界面（index.html，剪辑页也在它里面）和新界面（lite/index.html）各 attach 一次。字全在 lite/界面文字.js 的 vp.* 里，两边同一份。
// 主进程那一半是 open-project.cjs，经 creator.projectFile 来：pick、drop、inspect、open、stop、onEvent。页面只拿到一次性的号，不拿路径。
// 解好以后由主进程换到那一集的剪辑页，这里只把卡收起来。
(function(root){
  'use strict';
  const doc=root.document,MARK=/\.viola$/i;
  const el=(tag,cls,text)=>{const e=doc.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const t=(k,v)=>String((root.LITE_TEXT||{})['vp.'+k]||'').replace(/\{(\w+)\}/g,(m,n)=>v&&v[n]!=null?v[n]:m);
  const size=n=>n>=1<<30?(n/(1<<30)).toFixed(1)+' GB':n>=1<<20?Math.round(n/(1<<20))+' MB':t('tiny');
  function long(sec){const s=Math.max(1,Math.round(Number(sec)||0)),h=Math.floor(s/3600),m=Math.floor(s/60)%60;
    return h?t('hour',{h,m}):m?t('min',{m,s:s%60}):t('sec',{s});}
  const several=list=>list.map(x=>t('count',{n:x.count,what:x.what})).join(t('sep'));

  // o：api；tell 说一句（没有卡可写的时候）；update 去「检查更新」那一页；opened 解好以后各页自己收尾；btn 这套界面里主按钮、普通按钮的样式名
  let o=null,card=null,picking=false;
  const files=()=>o&&o.api&&o.api.projectFile;
  // 主进程每个操作都回一个对象，没成是 {ok:false, code, error}
  async function ask(op,...a){let r;try{r=await files()[op](...a);}catch(e){r=null;console.error(e);}
    return r&&typeof r==='object'?r:{ok:false,code:'FAIL',error:t('fail')};}
  const stop=(id,how)=>{ask('stop',id,how);};

  // 焦点回到打开以前的地方：那个按钮要是重画过，按编号找新的那一个
  function giveFocus(from){const to=from&&from.isConnected?from:from&&from.id&&doc.getElementById(from.id);if(to)to.focus();}
  // left：卡收起来以后要不要告诉主进程（号还在它那里占着）
  function close(c,left=true,how){if(card!==c)return;card=null;c.d.close();c.d.remove();if(left)stop(c.id,how);if(!how)giveFocus(c.from);}

  function draw(c,title,parts,buttons){
    const h=el('h2','',title);h.id='vp-title';
    const acts=el('div','vp-acts');let main=null;
    for(const [text,fn,kind] of buttons){const b=el('button',o.btn[kind||'side'],text);b.type='button';b.onclick=fn;acts.append(b);if(kind==='main')main=b;}
    c.d.replaceChildren(h,...parts.filter(Boolean),acts);
    (main||acts.querySelector('button')).focus();
    return acts;}
  const line=(cls,text)=>text?el('p',cls,text):null;
  const status=text=>{const p=el('p','vp-state',text||'');p.setAttribute('role','status');return p;};

  function show(id,file,from,note){
    if(card&&card.id===id)return;   // 双击进来的，主进程没听到回话会再发一次
    const old=card;if(old)close(old);
    const d=el('dialog','vp-card'),c=card={d,id,file,from:old?old.from:from,note,busy:false,stopping:false};
    d.setAttribute('aria-labelledby','vp-title');
    // Esc 就是取消。正在解的时候不认它，免得碰一下就白等了；要停点「停下」
    d.addEventListener('cancel',e=>{e.preventDefault();if(!c.busy)close(c);});
    d.addEventListener('close',()=>{if(card!==c)return;if(c.busy)d.showModal();else close(c);});   // 连按两下 Esc，浏览器会不问就关：正在解的再摆出来
    d.addEventListener('keydown',e=>e.stopPropagation());
    doc.body.append(d);d.showModal();
    return look(c);}

  async function look(c,said){
    draw(c,t('title',{name:c.name||c.file.replace(MARK,'')}),[status(t('looking'))],[[t('cancel'),()=>close(c)]]);
    const v=await ask('inspect',c.id);if(card!==c)return;
    if(!v.ok)return bad(c,v);
    c.name=v.name;c.v=v;ready(c,said);}

  // 看清楚的那一张
  function ready(c,said){const v=c.v,lost=v.lost||[],before=v.before||[],dropped=v.dropped||[],fonts=v.fonts||[],room=v.enough!==false;
    const facts=el('dl','vp-facts'),fact=(k,x)=>{const dd=el('dd');dd.append(el('bdi','',x));facts.append(el('dt','',t(k)),dd);};
    fact('kLong',long(v.duration));
    fact('kSize',v.free==null?size(v.bytes):t('size',{size:size(v.bytes),free:size(v.free)}));
    fact('kWhere',t('where',{where:v.where||'',folder:v.folder||v.name}));
    const more=lost.length?el('div','vp-warn'):null;if(more)more.append(line('',t('lost',{list:several(lost)})),line('vp-how',t('lostHow')));
    const parts=[
      before.length?line('vp-warn',t('before',{list:several(before)})):null,more,
      room?null:line('vp-warn',t('space')),line('vp-lead',t('lead')),facts,
      dropped.length?line('vp-note',t('dropped',{list:several(dropped)})):null,
      fonts.length?line('vp-note',t('fonts',{list:fonts.map(name=>t('font',{name})).join('')})):null,
      line('vp-note',c.note),status(said)];
    const go=()=>open(c),quit=[t('cancel'),()=>close(c)];
    draw(c,t('title',{name:v.name}),parts,!room?[quit,[t('again'),()=>look(c),'main']]:
      lost.length?[quit,[t('goAnyway'),go],[t('update'),()=>update(c),'main']]:[quit,[t('go'),go,'main']]);}

  // 收起卡片去更新。主进程记着这份文件，更新完重新打开小薇再出这张卡
  function update(c){close(c,true,{again:true});o.update();}

  // 看不成的、打不开的
  function bad(c,r){
    if(r.code==='NEWER')return draw(c,t('badTitle',{file:c.file}),[line('vp-lead',t('newer'))],[[t('close'),()=>close(c)],[t('update'),()=>update(c),'main']]);
    const from=c.from;
    draw(c,t('badTitle',{file:c.file}),[line('vp-lead',r.error||t('fail'))],[[t('pick'),()=>{close(c);pick(from);}],[t('close'),()=>close(c),'main']]);}

  async function open(c){
    c.busy=true;c.stopping=false;
    const bar=el('div','vp-bar'),fill=el('i'),say=status('');bar.append(fill);c.fill=fill;c.say=say;
    const acts=draw(c,t('opening',{name:c.v.name}),[bar,say],[[t('stop'),()=>halt(c)]]);c.halt=acts.querySelector('button');
    step(c,{step:'copy',done:0,total:1});
    const r=await ask('open',c.id);c.busy=false;if(card!==c)return;
    if(r.ok){close(c,false);if(r.notice)o.tell(r.notice);if(o.opened)o.opened(r);return;}
    if(r.code==='STOPPED')return ready(c,t('stopped'));
    if(r.code==='CHANGED')return look(c,t('changed'));
    if(['SPACE','EXPORT','BUSY','PROJECT','SLOW'].includes(r.code))return ready(c,r.error);   // 这几种号还能接着用：留在卡上，改好了再点一次
    bad(c,r);}
  function halt(c){if(c.stopping)return;c.stopping=true;c.halt.disabled=true;c.say.textContent=t('stopping');stop(c.id);}
  function step(c,m){const part=m.total>0?Math.min(1,Math.max(0,m.done/m.total)):0;
    if(m.step==='project')c.halt.disabled=true;   // 建项目这一步停不了，也就一两秒
    if(c.stopping)return;
    c.fill.style.width=Math.round(m.step==='copy'?90*part:m.step==='check'?90+8*part:99)+'%';
    c.say.textContent=m.step==='check'?t('stepCheck',{i:Math.min(m.done+1,m.total),n:m.total}):m.step==='project'?t('stepProject'):t('stepCopy',{p:Math.floor(100*part)});}

  // ---- 三个入口 ----
  async function pick(from){if(picking||!files()||card&&card.busy)return;picking=true;from=from||doc.activeElement;
    try{const r=await ask('pick');if(!r.ok)return o.tell(r.error,true);if(r.id)await show(r.id,r.file,from);}finally{picking=false;}}
  // 拖进来的：有 .viola 就在这里接走，回 true，别的地方不再当素材。一次只开一个
  function drop(list){const all=Array.from(list||[]),one=all.find(f=>MARK.test(f.name));if(!one||!files())return false;
    if(card&&card.busy)return true;
    ask('drop',one).then(r=>r.ok?show(r.id,r.file,doc.activeElement,all.length>1?t('one'):''):o.tell(r.error,true));return true;}
  // 还在窗口上面拖着时看不到文件名，只知道系统认不认得它是图片、视频。认不得的才可能是工程文件
  const maybe=e=>!!files()&&Array.from(e.dataTransfer&&e.dataTransfer.items||[]).some(i=>i.kind==='file'&&!i.type);
  function event(m){if(!m)return;
    if(m.type==='file'){if(!(card&&card.busy))show(m.id,m.file,doc.activeElement,m.more>0?t('more',{n:m.more}):'');}   // 双击进来的
    else if(m.type==='wait')o.tell(m.say);
    else if(m.type==='gone'&&card&&card.id===m.id)close(card,false);   // 换到另一页去了，在那边再出一张
    else if(m.type==='progress'&&card&&card.busy&&card.id===m.id)step(card,m);}

  function attach(opts){o=opts;const f=files();if(f&&f.onEvent)f.onEvent(event);}
  root.ProjectOpen={attach,pick,drop,maybe,show,update:()=>o.update(),t,size,several,state:()=>card?{id:card.id,busy:card.busy,text:card.d.textContent}:null};
})(typeof window!=='undefined'?window:globalThis);
