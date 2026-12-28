// 「AI 之间的对话」窗口的纯逻辑：不碰 DOM，浏览器里挂在 window.CreatorTalk，node 里 require 也能用。
// 数据是核心时间轴的原样条目（见 界面接口.md「对话」一节），这里只挑 layer 为 chat、audience 为 team 的，
// 判断问的话答了没有，把新来的接到手上那份后面，再把每一条要显示的文字准备好。
(function(root){
  const OWNER='owner',DESK='desk';
  const KINDS={ask:'问',tell:'告诉',answer:'回复'};

  // AI 之间的话：核心标了 team，而且两头都不是用户、也不是软件。说给用户的、用户说的，哪怕标错了也不放进来。
  function isTeam(e){
    return !!e&&e.layer==='chat'&&e.audience==='team'&&Object.prototype.hasOwnProperty.call(KINDS,e.kind)
      &&typeof e.seat==='string'&&e.seat!==''&&e.seat!==OWNER&&e.seat!==DESK&&e.to!==OWNER&&e.to!==DESK;
  }
  // 一条答复答了哪几号：re 加上 covers 里的（没有 covers 就只有 re），去掉重复，re 排最前。
  function coversOf(e){
    const out=[];const add=n=>{if(n!==null&&n!==undefined&&!out.includes(n))out.push(n);};
    add(e.re);
    if(Array.isArray(e.covers))e.covers.forEach(add);
    return out;
  }

  // 页面上怎么称呼：核心给的 names 原样用；没给的照主窗口的办法顶上（Viola、组员 N）。
  function people(seats,given){
    const names=new Map([[OWNER,'你'],[DESK,'软件']]);let n=0;
    for(const [seat,name] of Object.entries(given||{}))if(typeof name==='string'&&name)names.set(seat,name);
    for(const seat of seats||[]){
      if(given&&typeof given[seat]==='string'&&given[seat])continue;
      names.set(seat,seat==='viola'?'Viola':'成员 '+(++n));
    }
    // 来过又走了的席位：称呼留着，但内部名不再去换别人正文里的字（规则和主窗口 chat.js 的 people 一样）
    names.gone=new Set(Array.isArray(seats)?Object.keys(given||{}).filter(s=>s!==OWNER&&s!==DESK&&!seats.includes(s)):[]);
    return names;
  }
  function nameOf(seat,names){
    if(seat===null||seat===undefined||seat==='')return '';
    return names.get(seat)||'一位 AI';
  }
  function escapeRe(s){return s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}
  // 原话里冒出来的内部名字换成页面称呼（只换整词），去掉「（3 号）」「#3」这类编号。规则和主窗口 chat.js 的 tidy 一致。
  function tidy(text,names,here){
    let out=String(text===null||text===undefined?'':text);
    for(const [seat,name] of names){if(!seat||seat===name||(names.gone&&names.gone.has(seat)&&!(here||[]).includes(seat)))continue;out=out.replace(new RegExp('(^|[^A-Za-z0-9_])'+escapeRe(seat)+'(?![A-Za-z0-9_])','g'),(m,pre)=>pre+name);}
    return out.replace(/[（(]\s*\d+\s*号\s*[）)]/g,'').replace(/#(\d+)(?![0-9A-Za-z])/g,'$1');
  }
  // 原话里的本机路径（帮手的回话带完整本机路径、.creator 路径和 file:/// 链接）。folder 是这个项目的文件夹，name 是它的名字：
  // file:/// 网址先解开（%E5… 变回汉字、%20 变回空格），项目文件夹里的写成项目里的路径，软件自己的 .creator 里的只留文件名，
  // 别处的本机路径只留文件名，写到本地文件的 Markdown 链接只留名字（网址不动）；去完以后「名字（名字）」「名字（路径：名字）」只留一个。
  // 主窗口那边是 chat.js 的 localLinks 和 workWords，说法一样
  const FILE_URL=/file:\/\/\/?[^\s<>"'`)\]（）]+/gi;
  const LOCAL_LINK=/\[([^\[\]\n]+)\]\(<?(?!https?:|mailto:)(?:[^)\n\]]|\](?!\())*?>?\)/gi;   // 名字里不带「[」、地址里不跨过下一个「](」：一行满是「[」或「[x](」时每处都往后找到行尾，十万个要算好几秒
  const CREATOR=/(?:\.[\\/])?\.creator(?![\w])(?:[\\/]((?:[^\s，。；：:"'`<>|\\/()（）]+[\\/])*)([^\s，。；：:"'`<>|\\/()（）]*))?/g;
  const LOCAL_PATH=/(?<![A-Za-z0-9])(?:file:\/\/\/?)?[A-Za-z]:[\\/](?:[^\s<>"'`|*?()（）\]\[，。、；：]*[\\/])*([^\s<>"'`|*?()（）\]\[\\/，。、；：]+)/g;
  const ECHO=/(?<![ \t])[ \t]*[（(][ \t]*(?:路径[ \t]*[:：][ \t]*)?`?([^`（）()\n]+?)(?:`[ \t]*)?[）)]/g;   // 前面的空白只从一串的开头起算，后面的空白归到 said 里（用时 trim）：原来一大串空格、或括号里一个字后面一大串空格，十万个要算好几秒
  function plainPaths(text,folder,name){
    let out=String(text===null||text===undefined?'':text).replace(FILE_URL,m=>{try{return decodeURI(m);}catch(e){return m;}});
    const f=String(folder||'').replace(/[\\/]+$/,'');
    if(f){const parts=f.split(/[\\/]+/).filter(Boolean);
      if(parts.length)out=out.replace(new RegExp('(?:file:\\/\\/\\/?)?'+(root.CreatorMac?'\\/?':'')+parts.map(escapeRe).join('[\\\\/]+')+'(?:[\\\\/]+|(?=[\\s)）\\]>，。、；：`]|$))','gi'),m=>/[\\/]$/.test(m)?'':(name||parts[parts.length-1]));}
    out=out.replace(LOCAL_LINK,'$1').replace(CREATOR,(m,dir,file)=>file||'软件的工作文件夹').replace(LOCAL_PATH,'$1');
    if(root.CreatorMac)out=root.CreatorMac.localPaths(out);   // 苹果上的本机路径写法不一样，见 ui/os-mac.js
    return out.replace(ECHO,(m,said,at,whole)=>whole.slice(0,at).replace(/[`*\s]+$/,'').endsWith(said.trim())?'':m);
  }
  function excerpt(text,max){
    const first=String(text||'').split('\n').map(s=>s.trim()).find(Boolean)||'';
    const chars=Array.from(first);
    return chars.length>max?chars.slice(0,max).join('')+'…':first;
  }
  const pad=n=>String(n).padStart(2,'0');
  // 时间写成绝对的（今天只写时分，别的日子带日期），这样不用每秒刷新。
  // 设置页「时间格式」选 12 小时时写「下午 2:05」（ai-talk.js 读主窗口存的 creator-view 再 setClock）。
  let clockFormat='24';
  function setClock(f){clockFormat=f==='12'?'12':'24';return clockFormat;}
  function when(t,now){
    if(typeof t!=='number'||!isFinite(t))return {short:'',full:''};
    const d=new Date(t*1000),n=new Date(now===undefined?Date.now():now),h=d.getHours();
    const hm=clockFormat==='12'?(h<12?'上午 ':'下午 ')+(h%12||12)+':'+pad(d.getMinutes()):pad(h)+':'+pad(d.getMinutes());
    const day=(d.getMonth()+1)+'月'+d.getDate()+'日';
    const sameDay=d.getFullYear()===n.getFullYear()&&d.getMonth()===n.getMonth()&&d.getDate()===n.getDate();
    const year=d.getFullYear()===n.getFullYear()?'':d.getFullYear()+'年';
    return {short:sameDay?hm:year+day+' '+hm,full:d.getFullYear()+'年'+day+' '+hm+':'+pad(d.getSeconds())};
  }

  function createStore(){
    return {historyId:null,count:0,items:[],index:new Map(),byMsg:new Map(),answerOf:new Map(),
      names:people([],{}),namesKey:'',seats:[],projectName:'',folder:'',tick:0};
  }
  function known(store){return store.historyId===null?null:{history:store.historyId,count:store.count};}

  // 收一条条目。changed 收集因为这一条而要重画的旧条目（问被答了、答复终于找到它答的那句）。
  function ingest(store,e,ctx){
    if(!isTeam(e))return;
    const id=e.id===undefined||e.id===null?'#'+store.count+':'+store.items.length:String(e.id);
    if(store.index.has(id))return;
    const item={id,t:e.t,kind:e.kind,seat:e.seat,to:e.to||null,msg:e.msg===undefined?null:e.msg,
      re:e.re===undefined?null:e.re,covers:e.kind==='answer'?coversOf(e):[],text:String(e.text===null||e.text===undefined?'':e.text),answeredBy:null};
    store.index.set(id,store.items.length);store.items.push(item);item.tick=ctx.tick;ctx.added.push(item);
    if(item.msg!==null&&!store.byMsg.has(item.msg))store.byMsg.set(item.msg,item);
    if(item.kind==='answer'){
      for(const m of item.covers){
        if(!store.answerOf.has(m))store.answerOf.set(m,item);
        const q=store.byMsg.get(m);
        if(q&&q.kind==='ask'&&!q.answeredBy){q.answeredBy=item;if(q.tick!==ctx.tick)ctx.changed.add(q);}
      }
    }
    // 先到的答复、后到的问（全量是按时间排的，增量按到达顺序，两边都要对得上）
    if(item.msg!==null&&store.answerOf.has(item.msg)){
      const a=store.answerOf.get(item.msg);
      if(item.kind==='ask'&&!item.answeredBy)item.answeredBy=a;
      if(a!==item&&a.tick!==ctx.tick)ctx.changed.add(a);
    }
  }

  // 收一次 snapshot。只把新来的接上：空闲时这里不碰 items，花的工夫和历史多长无关。
  // 返回 {reset, added, changed, refetch, renamed, meta}：reset 是整份换掉了；refetch 是对不上，下次带 null 重拿整份。
  function apply(store,snap){
    const out={reset:false,added:[],changed:[],refetch:false,renamed:false,meta:false};
    if(!snap||typeof snap!=='object'){out.refetch=true;store.historyId=null;return out;}
    const seats=Array.isArray(snap.seats)?snap.seats.filter(s=>typeof s==='string'):store.seats;
    const given=snap.names&&typeof snap.names==='object'?snap.names:{};
    const key=JSON.stringify([seats,given]);
    if(key!==store.namesKey){store.namesKey=key;store.seats=seats;store.names=people(seats,given);out.renamed=true;out.meta=true;}
    const project=typeof snap.projectName==='string'?snap.projectName:'';
    if(project!==store.projectName){store.projectName=project;out.meta=true;}
    // 项目文件夹：原话里的本机路径按它去掉（plainPaths）；换了项目时历史也换了，整份重画
    const folder=typeof snap.folder==='string'?snap.folder:store.folder;
    if(folder!==store.folder){store.folder=folder;out.meta=true;out.renamed=true;}
    const ctx={added:out.added,changed:new Set(),tick:++store.tick};
    if(Array.isArray(snap.events)){
      const keep={names:store.names,namesKey:store.namesKey,seats:store.seats,projectName:store.projectName,folder:store.folder};
      Object.assign(store,createStore(),keep);
      store.historyId=snap.historyId===undefined?null:String(snap.historyId);
      store.tick=ctx.tick;
      for(const e of snap.events){ingest(store,e,ctx);store.count++;}
      out.reset=true;return out;
    }
    const from=snap.eventsFrom,list=snap.eventsNew;
    if(store.historyId===null||String(snap.historyId)!==store.historyId||!Array.isArray(list)||typeof from!=='number'||from>store.count||from<0){
      out.refetch=true;store.historyId=null;return out;
    }
    // 起点比手上的早：重叠的那几条已经收过，跳过
    for(let i=store.count-from;i<list.length;i++){ingest(store,list[i],ctx);store.count++;}
    out.changed=[...ctx.changed];return out;
  }

  // 一条要显示的全部文字。页面只把这些用 textContent 写出来。
  function view(item,store,now){
    const names=store.names;const w=when(item.t,now);
    const v={id:item.id,kind:item.kind,from:nameOf(item.seat,names),seat:item.seat,verb:KINDS[item.kind],
      to:item.to?nameOf(item.to,names):'',toSeat:item.to,time:w.short,timeFull:w.full,text:plainPaths(tidy(item.text,names,[item.seat,item.to]),store.folder,store.projectName),status:null,quotes:[]};
    if(item.kind==='ask')v.status=item.answeredBy?{done:true,text:'已回复',target:item.answeredBy.id}:{done:false,text:'还没回复',target:null};
    if(item.kind==='answer'){
      for(const m of item.covers){
        const q=store.byMsg.get(m);
        // 引用那一句按画出来的字截（Markdown 记号不露，md.js 在页面里才有）
        const said=q?plainPaths(tidy(q.text,names,[q.seat]),store.folder,store.projectName):'';
        v.quotes.push(q?{text:excerpt(root.CreatorMd?root.CreatorMd.plain(said):said,40),who:nameOf(q.seat,names),target:q.id}:{text:'',who:'',target:null});
      }
    }
    return v;
  }
  // 一条显示出来的全部字，拼成一串（检查用）
  function visibleText(v){
    const quotes=v.quotes.map(q=>q.target?'「'+q.text+'」':'回的那句不在这里').join(' ');
    return [v.from,v.verb,v.to,v.time,v.timeFull,quotes,v.text,v.status?v.status.text:''].filter(Boolean).join(' ');
  }
  // 停在底部才跟着到底；往上翻着的不拽回来。
  function atBottom(m,slack){return m.scrollHeight-m.scrollTop-m.clientHeight<=(slack===undefined?32:slack);}

  const api={isTeam,coversOf,people,tidy,plainPaths,excerpt,when,setClock,createStore,known,apply,view,visibleText,atBottom,KINDS};
  root.CreatorTalk=api;
  if(typeof module!=='undefined'&&module)module.exports=api;
})(typeof window==='undefined'?globalThis:window);
