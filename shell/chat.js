// 把核心的时间线排成群聊的样子。正式数据是核心结构化的 events（桥接原样转来）；旧的文字行只留给兼容和旧测试。
// 只做排版：谁说给谁、默认显不显示、谁在什么状态，都只认核心给的字段。
(function(root){
  const OWNER='owner',DESK='desk';
  // 交付检查的整理在 check-ui.js：主窗口先加载它；没加载的页面（成员互相说话的窗口）不整理检查，也不画那一行
  const checkUI=()=>root.CheckUI||(typeof require==='function'?require('./check-ui.js'):null);
  // 状态词只在 status-words.js 一处定：首页卡片、汇总条和桥接给的 pill 读同一张表
  const STATUS=root.CreatorStatus||(typeof require==='function'?require('./status-words.js'):null);
  // 出错变成字只在这一处（换字以后认字不能失效）：去掉 Electron 加的前缀；桥接在给人看的话和后台原文之间放了记号 RAW（interface_bridge.py 的 CoreFailed），
  // 只认记号、不认前面的字。plainError 只给人看的那句（末尾的冒号换成句号），rawOf 是记号后面的原文（收进「查看详情」）。
  const RAW='\x1e';
  function bare(e){return String(e&&e.message||e).replace(/^Error invoking remote method '[^']*': /,'').replace(/^(Error: )+/,'');}
  function plainError(e){const s=bare(e),i=s.indexOf(RAW);return i<0?s:s.slice(0,i).replace(/[：:]\s*$/,'。');}
  function rawOf(e){const s=bare(e),i=s.indexOf(RAW);return i<0?'':s.slice(i+1).trim();}
  // 出错条和发送键。read：只是读状态没读到，一时的：发送键照样能用（不让用户干等），下一次读到就自己收掉。
  // 别的出错（发话没成、打开项目没成……）：发送键先灰着，免得没看清就重发两遍；读到一次新状态（后台确实连着，对话里看得到那句到没到）就能再发，
  // 那句出错留着等你看完关掉。读状态没读到不管是每秒那次还是发完话、改完成员后那次，读的是同一样东西，一律算 read；已经摆着别的出错时不降级。
  // 事件：failed 别的出错；readFailed 读状态出错；readOk 读到了新状态（不是旧的那份）；别的（cleared）收掉。
  function errorFlow(s,ev){const shown=!!(s&&s.shown),read=!!(s&&s.read),blocked=!!(s&&s.blocked);
    if(ev==='failed')return {shown:true,read:false,blocked:true};
    if(ev==='readFailed')return shown&&!read?{shown,read,blocked}:{shown:true,read:true,blocked:false};
    if(ev==='readOk')return read?{shown:false,read:false,blocked:false}:{shown,read,blocked:false};
    return {shown:false,read:false,blocked:false};}
  // 核心 timeline 的两种行：对话层「时间  名字 [问X（N 号）|回答X的 N 号|告诉X]：正文」，干活层「时间    · 名字：动作」。
  const CHAT=/^(\d{2}:\d{2}:\d{2})  (?! {2}· )([^：]+)：(.*)$/;
  const WORK=/^(\d{2}:\d{2}:\d{2}) {4}· ([^：]+)：(.*)$/;
  const HOW=/^(.+?) (?:问(.+)（(\d+) 号）|回答(.+)的 (\d+) 号|告诉(.+))$/;

  // 页面上怎么称呼每个人：核心给的 names 原样用（哪怕刚好和席位名一样）。只有核心一个名字都没给时才用中文顶着。
  function people(seats,given){
    const names=new Map([[OWNER,'你'],[DESK,'软件']]);let n=0;
    for(const [seat,name] of Object.entries(given||{}))if(typeof name==='string'&&name)names.set(seat,name);
    for(const seat of seats||[]){
      if(given&&typeof given[seat]==='string'&&given[seat])continue;
      names.set(seat,seat==='viola'?'Viola':'成员 '+(++n));
    }
    // 来过又走了的席位（临时帮手、被去掉的成员）：核心还给着它们的称呼，让它们当年说的话、对它们说的话照样认得出是谁。
    // 但它们的内部名不能再拿去换别人正文里的字：名字叫 audio，以后任何一句里的 audio 这个普通单词就不该变成「临时帮手」（tidyPlain 只在这位自己说的、对这位说的那一条里换）
    names.gone=new Set(Array.isArray(seats)?Object.keys(given||{}).filter(s=>s!==OWNER&&s!==DESK&&!seats.includes(s)):[]);
    return names;
  }
  // 行里出现的名字反查席位：核心对没设称呼的席位直接写席位名，Viola默认写「Viola」。
  function seatOf(label,names){
    for(const [seat,name] of names)if(name===label)return seat;
    if(names.has(label))return label;
    return null;
  }
  function escapeRe(s){return s.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');}
  // 正文里冒出来的内部名字换成页面称呼（只换整词）。路径一个字都不动（@「出片/viola.png」被换成「Viola.png」，图就找不到了）：
  // @「…」和 `…` 整段不碰；别处席位名前后挨着路径符号（/ \ -，或者后面跟「.扩展名」）也不换。
  const KEEP=/@「(?:「[^「」\n]*」|[^「」\n]){1,400}」|`[^`\n]*`/g;
  function tidyPlain(text,names,here){
    let out=text;
    for(const [seat,name] of names){if(seat===name||(names.gone&&names.gone.has(seat)&&!(here||[]).includes(seat)))continue;out=out.replace(new RegExp('(^|[^A-Za-z0-9_/\\\\.\\-])'+escapeRe(seat)+'(?![A-Za-z0-9_/\\\\\\-]|\\.[A-Za-z0-9])','g'),(m,pre)=>pre+name);}
    return out;
  }
  function tidyText(text,names,here){
    const t=String(text||'');let out='',last=0,m;KEEP.lastIndex=0;
    while((m=KEEP.exec(t))){out+=tidyPlain(t.slice(last,m.index),names,here)+m[0];last=m.index+m[0].length;}
    return out+tidyPlain(t.slice(last),names,here);
  }
  // here：这条话里说话的和被对话的席位，已经离开的席位只在这两位里才换名（见 people）
  function tidy(text,names,here){
    const value=String(text||''),format=part=>tidyText(part,names,here);
    return globalThis.Ui4aSegments?globalThis.Ui4aSegments.mapMarkdown(value,format):format(value);
  }
  function who(label,names){const seat=seatOf(label.trim(),names);return {seat,name:seat?names.get(seat):tidy(label.trim(),names)};}

  function parse(lines,names){
    const out=[];
    for(const raw of lines||[]){
      if(raw&&typeof raw==='object'){const row=fromObject(raw,names);if(row)out.push(row);continue;}
      const line=String(raw);let m;
      if((m=line.match(WORK))){const w=who(m[2],names);out.push({type:'work',time:m[1],seat:w.seat,name:w.name,text:workWords(tidy(m[3],names,[w.seat]))});continue;}
      if((m=line.match(CHAT))){
        const head=m[2],h=head.match(HOW);const from=who(h?h[1]:head,names);
        const item={type:'msg',time:m[1],seat:from.seat,name:from.name,how:'say',text:''};
        if(h){if(h[2]!==undefined){item.how='ask';item.to=who(h[2],names);item.no=Number(h[3]);}
          else if(h[4]!==undefined){item.how='answer';item.to=who(h[4],names);item.re=Number(h[5]);}
          else{item.how='tell';item.to=who(h[6],names);}}
        item.text=tidy(m[3],names,[item.seat,item.to&&item.to.seat]);
        out.push(item);continue;
      }
      // 正文里的换行：接到上一条后面。
      const last=out[out.length-1];
      if(last&&line.trim())last.text+='\n'+tidy(line,names,[last.seat,last.to&&last.to.seat]);
    }
    return out;
  }
  // 放行那一行里的检查名照交付检查页的叫法写（check-ui.js 的 nameOf，自带检查照模板里的 title）；改了叫法的，页面认是哪条检查用 checkName 里的原名
  function waived(e){const t=String(e.text??''),m=/^放行了(?:一次)?检查「(.+?)」(?=（仅限|：|$)/.exec(t),ck=checkUI(),shown=m&&ck&&ck.nameOf?ck.nameOf(m[1]):null;
    const item={type:'msg',sys:true,kind:'waive',id:e.id,time:clock(e.t),seat:DESK,name:'',how:'say',audience:'owner',files:[],text:'你'+(shown&&shown!==m[1]?t.replace('「'+m[1]+'」','「'+shown+'」'):t)};
    if(shown&&shown!==m[1])item.checkName=m[1];
    if(e.scope?.round)item.waivedRound=e.scope.round;
    return item;}
  // 核心结构化事件（见 界面接口.md）：layer 分对话和干活，chat 层带 audience、to、msg、re、files，text 是完整原文。
  function fromObject(e,names){
    const seat=e.seat||e.sender||null,name=names.get(seat)||tidy(seat||'',names);
    // 核心记的「加了一位」「去掉了一位」：是用户在设置里做的事，不是谁说的话。
    // 照微信群里「某某加入了群聊」那样画成居中的一行小灰字（sys），不是带头像的气泡。
    if(e.kind==='seat_added'||e.kind==='seat_removed'){const t=String(e.text??'').replace(/[。！？]$/,'');return {type:'msg',sys:true,id:e.id,time:clock(e.t),seat:DESK,name:'',how:'say',audience:'owner',files:[],text:tidy('你'+t,names)};}
    // 你放行了一条检查（交付检查页按的，核心记成 owner 说的一句）：也是你做的事、不是对谁说的话，同样画成居中一行小灰字。
    // 画成你的气泡的话，「你最后说的那句」就成了它，页面会一直说Viola还没回话（team-ui.js 的 pending）
    if(e.kind==='waive'&&e.layer==='chat')return waived(e);
    if(e.layer==='chat'){
      const how=['ask','answer','tell'].includes(e.kind)?e.kind:'say';
      const to=e.to?{seat:e.to,name:names.get(e.to)||tidy(e.to,names)}:undefined;
      // 用户自己打的字原样显示，不替换里面的席位名；只整理 AI 和软件说的话。
      // 「检查有变化」是软件告诉你的话：老项目时间线里记的这一条没写 audience，当作给你的，页面自查不再把它数成没标对象的消息
      const audience=e.audience??(e.kind==='checks_changed'?'owner':undefined);
      return {type:'msg',id:e.id,seq:e.seq,job:e.job,time:clock(e.t),sentAt:e.t,seat,name,how,to,no:e.msg,re:e.re,files:e.files||[],...(Array.isArray(e.delivered)&&e.delivered.length?{delivered:e.delivered}:{}),audience,text:seat===OWNER?String(e.text??''):tidy(e.text,names,[seat,e.to]),...(e.kind==='checks_changed'?{kind:e.kind}:{})};
    }
    if(e.kind==='say'&&foreignAside(e.text))return null;   // 记录里还在（convo.events 原样不动），只是不摆给说中文的用户看
    if(e.kind==='say'&&codeAside(e.text))return null;   // 程序自言自语：核心那边干活记录按同一条不给，窗口这边也拦一道
    const w={type:'work',id:e.id,time:clock(e.t),seat,name,kind:e.kind,text:(e.kind==='say'?workSay:String)(workWords(tidy(e.text,names,[seat])))};
    // 跑了检查：每条检查的结果和证据留在这一行上（交付检查页 check-ui.js 用），打回也记着是哪件活（算打回了几次）
    if((e.kind==='checks'||e.kind==='pushback'||e.kind==='start')&&e.job!=null)w.job=e.job;   // 开工那一行也记是哪件活：认这件活是谁派的（untoldEnds）
    if(e.kind==='checks'){const ck=checkUI();w.checks=ck?ck.clean(e.checks):[];const paths=e.looked??e.checked_files;if(ck&&Array.isArray(paths))w.checked_files=ck.checkedFiles(paths);}
    return w;
  }
  // 用户说中文时，AI 干活途中自言自语的英文旁白（「Checking the file」「Step 2 done」）不摆在「干活经过」和成员名下那句里：
  // 用户读不懂，也没有要他知道的事。只靠给 AI 的规矩压不住，所以窗口这边再拦一道；完整记录（核心的时间线、反馈、小人）不动。
  // 「用户说中文」看用户自己最近发的几句：多数带汉字就是；还没发过话、或者说英文，一律不拦。
  // 旁白的判法：一个汉字都没有，并且至少两个英文单词。只有文件名、命令名这种单个词不算。
  let userLang='';
  function setUserLang(lang){userLang=lang==='zh'?'zh':'';return userLang;}
  function userLangOf(...lists){
    let zh=0,seen=0;
    for(const list of lists)for(let i=(list||[]).length-1;i>=0&&seen<5;i--){
      const e=list[i];
      if(!e||e.layer!=='chat'||(e.seat||e.sender)!==OWNER||(e.kind!=='ask'&&e.kind!=='tell'&&e.kind!=='answer'))continue;
      const t=String(e.text||'');if(!/[㐀-鿿]|[A-Za-z]{2}/.test(t))continue;
      seen++;if(/[㐀-鿿]/.test(t))zh++;
    }
    return seen&&zh*2>seen?'zh':'';
  }
  // 文件名、编号这种词（「a=视频1」「片段_v1.mp4」）里的汉字不算说中文：一句英文里夹着这种词，仍算英文旁白
  // 只从一个词的开头起配（前面那个字是空白或标点）：一整个没有空格、没有数字的长词里，每个字都当起点往后找，十万字要算好几秒
  const NAMEISH=/(?<![^\s，。、；：,;:()（）「」"'`])[^\s，。、；：,;:()（）「」"'`]*(?:[0-9_=\\/]|\.[A-Za-z0-9])[^\s，。、；：,;:()（）「」"'`]*/g;
  function foreignAside(text){
    if(userLang!=='zh')return false;
    const t=String(text==null?'':text).replace(NAMEISH,' ');
    return !/[㐀-鿿]/.test(t)&&(t.match(/[A-Za-z][A-Za-z'-]+/g)||[]).length>=2;
  }
  // 干活记录里一条说的话又长又带 Markdown（听写帮手交回的整段听写稿，带小标题、整张表、file:/// 链接）：
  // 只摆第一句有字的话（谁做了什么、做完没有），后面写「……」。完整的话还在记录里（convo.events），也在「AI 之间的对话」里。短的一行原样不动
  const MAX_SAY=120;
  function workSay(text){
    const t=String(text);if(!/\n|^\s*#/.test(t)&&Array.from(t).length<=MAX_SAY)return t;
    const lines=t.split('\n').map(l=>l.replace(/^\s*(?:#{1,6}\s+|[-*>]\s+|\|)/,'').replace(/[*`]+/g,'').trim()).filter(l=>l&&!/^[-|:\s]+$/.test(l));
    if(!lines.length)return t;
    const a=Array.from(lines[0]);return (a.length>MAX_SAY?a.slice(0,MAX_SAY).join(''):lines[0])+(lines.length>1||a.length>MAX_SAY?'……':'');
  }
  // 边说边出的那一段不摆出来的两种：说中文的用户看到英文旁白；这位手上的活是别的 AI 交给它的（听写帮手回Viola的整段听写稿），
  // 那是 AI 之间的话，和对话里一样默认不给你看（收在「AI 之间的对话」），气泡换成三个点和它在做什么
  // 还有一种：它对着程序自言自语（讲转义写错了、换个写法重做之类），用户不用知道。
  function liveHidden(text,aiAsked){if(codeAside(text))return true;return !!aiAsked||foreignAside(text);}
  // 程序自言自语的判法，和核心那边同一条（两边要一致，改一边就改另一边）：去掉首尾空白后只有一行、不超过 80 个字（按字数，不按 UTF-16 长度），
  // 并且带下面这些词之一（不分大小写）。长的、多行的（正式回话）一律不算
  const CODE_TALK=/python|powershell|bash|json|转义|字符串|引号|语法|变量|函数|代码|正则|报错|traceback|syntax|exception|error|`/i;
  function codeAside(text){const t=String(text==null?'':text).trim();return !!t&&!t.includes('\n')&&Array.from(t).length<=80&&CODE_TALK.test(t);}
  // 对这位说的最后一句是别的 AI 说的（不是你、不是软件）：它现在在替别的 AI 干活。
  // 别的 AI 回它的答复（kind answer，比如听写帮手把稿子交回Viola）不算：那是它自己叫人帮忙，手上的活还是原来交给它的那件，
  // 不然帮手答复过一次以后，它对你边说边出的话也会被藏成三个点
  function forAi(seat,events){
    for(let i=(events||[]).length-1;i>=0;i--){const e=events[i];if(!e||e.layer!=='chat'||e.to!==seat||e.kind==='waive')continue;const from=e.seat||e.sender,ai=from!==OWNER&&from!==DESK;
      if(ai&&e.kind==='answer')continue;return ai;}
    return false;
  }
  // 消息上面的时间：设置页「时间格式」选 24 小时（14:05:09）或 12 小时（下午 2:05:09）。换了以后页面要重新排一遍对话（时间是排的时候写进去的）。
  let clockFormat='24';
  function setClock(f){clockFormat=f==='12'?'12':'24';return clockFormat;}
  function clock(t){if(typeof t!=='number')return '';const d=new Date(t*1000),pad=v=>String(v).padStart(2,'0');
    if(clockFormat==='12'){const h=d.getHours();return (h<12?'上午 ':'下午 ')+(h%12||12)+':'+pad(d.getMinutes())+':'+pad(d.getSeconds());}
    return [d.getHours(),d.getMinutes(),d.getSeconds()].map(pad).join(':');}

  // 消息原样留着；相邻的干活记录合成一行，默认收起，不刷屏。等你答复的问题挂在对应那条消息上，正文用核心给的全文。
  // 长项目不每次从头排：base 是已排好的（只按事件排，不含「等你答复」的标记），新来的用 extend 接在后面；
  // mark 每次只动这几个问题，返回给页面画的列表。build 是两步合起来，从头排一次。
  function start(){const base=[];base.asks=new Map();base.marked=[];return base;}
  function extend(base,parsed){
    for(const p of parsed){
      if(p.type==='work'){const last=base[base.length-1];if(last&&last.type==='work'){last.rows.push(p);if(!last.names.includes(p.name))last.names.push(p.name);}else base.push({type:'work',rows:[p],names:[p.name]});
        // 跑了检查也进对话：居中一行小灰字说几条过了几条没过，点「看检查」进交付检查页看证据
        // 一条都没真查（全是跳过：这一轮没交东西、失败了、登录过期中断了）不进对话，免得失败的那轮写「交付已检查：5 条已跳过」；检查页照样留着这一轮
        if(p.checks&&p.checks.length&&checkUI()&&!p.checks.every(c=>c.state==='skipped'))base.push({type:'msg',sys:true,check:p.id,id:p.id+':检查',time:p.time,seat:DESK,name:'',how:'say',audience:OWNER,files:[],text:checkUI().line(p.name,p.checks)});}
      else{base.push(p);if(p.how==='ask'&&p.no!=null&&!base.asks.has(p.no))base.asks.set(p.no,p);}
    }
    return base;
  }
  function mark(base,questions,names){
    for(const m of base.marked){delete m.pending;m.text=m.said;delete m.said;}base.marked=[];const extra=[];
    for(const q of questions||[]){
      let hit=base.asks.get(q.id);
      if(!hit){const seat=q.sender;hit={type:'msg',time:'',seat,name:names.get(seat)||tidy(seat,names),how:'ask',to:{seat:OWNER,name:'你'},no:q.id,text:''};extra.push(hit);}
      else{base.marked.push(hit);hit.said=hit.text;}
      hit.text=tidy(q.text,names,[q.sender]);hit.pending=q.id;
    }
    return extra.length?base.concat(extra):base;
  }
  function build(lines,questions,names){return mark(extend(start(),parse(lines,names)),questions,names);}

  // viola 是内部名，只认小写；给人看的显示名「Viola」「小薇」不算（改名后原来不分大小写，会把显示名也当成内部名）
  // 自动检查：有人等你答复时只有一个能打字的框；问题的文字只出现一次；看得见的字里没有内部用词。
  // 第 2 行起是开发漏底词：桥接、核心、后台、底座。「后台命令」（核心的状态句）、「后台运行」（托盘提示）是正常说法，不算
  const INTERNAL=[/(^|[^A-Za-z])viola(?![A-Za-z])/,/(^|[^A-Za-z])(owner|reviewer|waiting|shell|desk|fake|seat|done|blocked|crashed|handed|noted|idle|cancelled)(?![A-Za-z])/i,/#\d+/,/[（(]\s*\d+\s*号\s*[）)]/,/的 \d+ 号/,
    /核心/,/桥接/,/底座/,/席位/,/后台(?!命令|运行)/];
  function count(hay,needle){if(!needle)return 0;let n=0,i=0;while((i=hay.indexOf(needle,i))>=0){n++;i+=needle.length;}return n;}
  // 「哪条默认给用户看」只在这里判断，只看核心给的 audience：owner 是 true（默认显示），team 是 false（默认收起）。
  // 别的值或没有这一栏返回 null：页面不替核心归类，这种消息照常显示，不算进「AI 之间的消息」。
  // 「AI 之间的话」按钮上的字：没用过的人一看就知道点了会出来什么，所以写出是谁和谁、几句话。
  // 按钮上的字长度固定（不随成员个数变长）：「AI 之间的对话（N 条）」；是谁和谁放进 sideWho，做悬停说明。
  // 不写条数：停下、被拦时条数一下跳几条，拉注意力，他不用数
  function sideLabel(msgs,names,open){return (open?'收起 ':'')+'AI 之间的对话';}
  function sideWho(msgs,names){
    const who=[];for(const m of msgs)for(const s of [m.seat,m.to&&m.to.seat])if(s&&s!==OWNER&&!who.includes(s))who.push(s);
    const ns=who.map(s=>names.get(s)||tidy(s,names));
    return ns.length===2?ns[0]+'和'+ns[1]:ns.length===1?ns[0]+'和别的 AI ':ns.slice(0,4).join('、')+(ns.length>4?' 等 '+ns.length+' 位':'');
  }
  // 说话框对准哪条问题（底部只有一个框）：对准的那条答完或没了就放开。没对准、框也空着时，正好只有一条在等、又没点过叉，才自己对准它。
  // 几条一起在等时不替用户挑（报价、把录音发出去也是这样问的，「可以」不能落到他没在看的那条上）：自己对准的放开，由他点要答的那条下面的「回复」（picked）。
  // 已经在打的字不换对准。
  // to：说话框里 @ 了一位成员（只对它说）。这时不对准任何问题：框空着也不自己变成回复（不然这句会当成回复发给问的人）。
  function replyTarget({questions,replyTo,picked,dismissed,draft,to}){
    if(to)return null;
    const qs=questions||[],empty=!String(draft||'').trim();if(replyTo===undefined||!qs.some(q=>q.id===replyTo&&!q.listen)||empty&&qs.length>1&&replyTo!==picked)replyTo=null;
    return replyTo===null&&empty&&qs.length===1&&!qs[0].listen&&!(dismissed&&dismissed.has(qs[0].id))?qs[0].id:replyTo;
  }
  // 只对谁说的标签现在算不算：to 是在 from 这个项目里选的。现在是这个项目、那位还在：live；
  // 那位被移走或换了项目、框里还有话：gone（标签留着写明不在了，不能发，点 × 才改发给Viola）；框里没话：drop（直接收起）；没选：none
  function talkState({to,from,folder,seats,draft}){
    if(!to)return 'none';
    if(from===folder&&(seats||[]).includes(to))return 'live';
    return String(draft||'').trim()?'gone':'drop';
  }
  // 这句话怎么交：@ 了一位成员就只发给它（ask 带上它）；对准了一条还在的问题就是回复它（answer）；不然是发新话给Viola（ask）。args 是交给 creator 的参数。
  function route(replyTo,questions,to){
    if(to&&to!=='viola')return {method:'ask',to,args:text=>[text,to]};
    const q=(questions||[]).find(x=>x.id===replyTo&&!x.listen);
    return q?{method:'answer',to:q.sender,args:text=>[q.id,text]}:{method:'ask',to:'viola',args:text=>[text,'viola']};
  }
  // 没递到的话还给用户：框是空的就放回框里；框里已经有新打的字就不盖掉，那句留在对话里那条上（标没递到，点一下放回框）。
  function restoreFailed(draft,failed){
    return String(draft||'').trim()?{draft:String(draft),kept:true,note:'没递到的那句留在对话里，点它下面的「放回输入框」拿回来。'}:{draft:String(failed||''),kept:false,note:'话还在框里。'};
  }
  // 发出去还没确认递到的话（桥接回 pending）：桥接后来在快照的 sends 里按 run 给出核心的最后结果；
  // 或者这句原话已经出现在对话里（核心记下了）。两样都没有就继续等，不拿别的消息猜。只看发出以后新来的条目。
  // 先看 run 的明确结果，再认原话；认原话要同一句、同一个收件人（同一句话先给 A、再给Viola，给Viola那条不能当成 A 收到了）。
  // crashed 是「收下了、没答就停了，不知道办成没有」（核心接口），不说没递到、不把话放回框里，按说不准等对话里出现。
  const REFUSED={blocked:1};
  function sameSend(e,said,seat){return e.layer==='chat'&&e.seat==='owner'&&e.text===said&&(!seat||(e.to||'viola')===seat);}
  function settle(note,sends,events,fmt){
    if(!note||(note.kind!=='pending'&&note.kind!=='unsure'))return note;
    const r=note.kind==='pending'&&note.run&&sends?sends[note.run]:null;
    if(r&&REFUSED[r.status])return {...note,kind:'bad',restore:true,text:'没递到'+note.who+'。'+(fmt?fmt(String(r.why||'')):String(r.why||''))};
    for(let i=note.after||0;i<(events||[]).length;i++)if(sameSend(events[i],note.said,note.seat))return note.then||null;
    if(note.kind==='unsure')return note;
    if(r){if(r.status==='unconfirmed'||r.status==='crashed')return unsure(note);
      return note.then||null;}
    return note;
  }
  // 说不准递没递到：一直留着，对话里出现这句话就收（上面 settle 每次都找）
  function unsure(note){return {...note,kind:'unsure',text:'还不知道'+(note.who||'')+'收到没有。'};}
  function toOwner(m){if(!m||m.type!=='msg')return false;return m.audience==='owner'?true:m.audience==='team'?false:null;}
  // 你停掉的（cancelled，原因是「你停掉了。」）不补：那是你按了停，不是出了意外。
  // 同伴停掉的照补：Viola用工具停了成员，成员的答复只回给Viola，你没按停，也没看到原因。核心的原因写「某某停掉了。」。
  const YOU_STOPPED={'你停掉了。':1,'用户停掉了。':1};
  // 旧记录里对用户的旧叫法加「停掉了。」那一句只按指纹认（FNV-1a，32 位），字本身不写进软件
  const OLD_STOPPED=3190940995;
  function fnv(s){let x=2166136261;for(let i=0;i<s.length;i++)x=Math.imul(x^s.charCodeAt(i),16777619)>>>0;return x;}
  function youStopped(last){if(!last||last.status!=='cancelled')return false;const why=String(last.why||'').trim();return !!YOU_STOPPED[why]||fnv(why)===OLD_STOPPED;}
  // 某位的活没好好结束时，核心会替它回一条给问它的人（「没有做成（…）：…」）。用户看得到的最后一条消息就是这位的回复，
  // 并且这条回复在这位最近一次「活结束」之后，才说明这件事对话里已经说了，页面不再另起一行提示（同一件事只在一处）。
  // 更早那件活的回复不算；找不到活结束的记录就当没说过，照样提示。
  // 原来只认最后一条给你看的消息是它的回复，几位一起结束时只有最后一位算说过，前面几位的原话在灰框里又说一遍。
  // 现在它最近一次活结束以后，给你看的话里有它的回复就算说过，后面别人说了什么、你又说了什么都不影响。
  // 结束那一行常常记在它的回话后面，所以往前再看到你上一句话为止：它给你的回话里已经写了「没有做成（…）」就算说过；
  // 结束以后你又说过话，你已经接着往下走了，旧的停下也不再提（同一件事只说一遍）。
  function endTold(items,seat){let said=false,end=-1,after=false;
    for(let i=items.length-1;i>=0;i--){const m=items[i];
      if(m.type==='work'){if((m.rows||[m]).some(r=>r.seat===seat&&r.kind==='end')){end=i;break;}continue;}
      if(m.type==='msg'&&m.seat===OWNER)after=true;
      if(m.type==='msg'&&toOwner(m)!==false&&m.seat===seat&&(m.re!=null||failedReply(m.text)))said=true;}
    if(end<0)return false;if(said||after)return true;
    for(let i=end-1;i>=0;i--){const m=items[i];if(m.type!=='msg')continue;if(m.seat===OWNER)break;if(toOwner(m)!==false&&m.seat===seat&&failedReply(m.text))return true;}
    return false;}
  // 停着、上一件活没好好结束（BAD 那几种）的每一位里，对话里还没说过这件事的（endTold），Viola在前。原来只挑一位，
  // Viola的旧失败已经说过了，成员新撞的额度就没人提。
  const BAD_END={unfinished:1,quota:1,blocked:1,broken:1};
  // 同伴（Viola）停掉的那件活：只有这件活是你自己 @ 这位派的才说；Viola自己派、自己停的不说。
  // 认法：这件活开工那一行（work 层 start，带 job）之前，最后一句发给这位的话是谁说的。找不到开工那一行、或之前没有发给它的话，照旧说（不替你瞒）
  function ownerSent(items,seat,job){
    const at=(items||[]).findIndex(it=>it.type==='work'&&it.rows.some(r=>r.kind==='start'&&r.seat===seat&&r.job===job));
    if(at<0)return true;
    for(let i=at-1;i>=0;i--){const m=items[i];if(m.type==='msg'&&m.to&&m.to.seat===seat)return m.seat===OWNER;}
    return true;
  }
  function untoldEnds(items,seatStates){
    const ended=(seatStates||[]).filter(s=>s.code==='idle'&&s.last&&BAD_END[s.last.code]&&!youStopped(s.last)&&!(s.last.status==='cancelled'&&!ownerSent(items,s.seat,s.last.job))).sort((a,b)=>(a.seat==='viola'?0:1)-(b.seat==='viola'?0:1));
    return ended.filter(s=>!endTold(items,s.seat));
  }
  // waitingFaces：页面上看得见的「等你」小人个数。每个待答问题最多一个，在那条消息上；成员列表不再画。
  // aiTexts：被当成一条消息画出来的 AI 之间的消息（页面按画出来的消息框给）。没打开「AI 之间的消息」时一条都不该有。
  // 只认消息本身被画出来；AI 在给用户的话里自己引用它问过同伴什么，是它自己说的话，不算露出。
  // given：核心明确给的显示名字。这些名字即使是英文、刚好和席位名一样，也是核心给人看的，不算泄露。
  // unlabelled：没有 audience 的对话消息条数。这种消息页面照常显示，但第四条查不到它，所以单独报出来。
  function audit({visibleText,editables,questions,seats,waitingFaces,aiTexts,showingAi,given,unlabelled}){
    const problems=[];const raw=String(visibleText||'');let text=raw;
    for(const n of Object.values(given||{}))if(typeof n==='string'&&/[A-Za-z]/.test(n))text=text.replace(new RegExp('(^|[^A-Za-z0-9_])'+escapeRe(n)+'(?![A-Za-z0-9_])','g'),'$1·');
    if(editables>1)problems.push('能打字的框有 '+editables+' 个');
    if((questions||[]).length&&editables!==1)problems.push('有人等你答复，但能打字的框是 '+editables+' 个');
    for(const q of questions||[]){const n=count(raw,String(q.text).trim());if(n!==1)problems.push('问题「'+q.text+'」出现了 '+n+' 次');}
    if(waitingFaces!==undefined&&waitingFaces>(questions||[]).length)problems.push('「等你」的小人有 '+waitingFaces+' 个，比待答问题多');
    if(unlabelled>0)problems.push('有 '+unlabelled+' 条对话消息核心没标 audience，没法判断该不该默认显示');
    if(!showingAi)for(const t of aiTexts||[])problems.push('AI 之间的消息露在默认视图里：「'+String(t).slice(0,20)+'」');
    for(const re of INTERNAL){const m=text.match(re);if(m)problems.push('露出内部用词：'+m[0].trim());}
    for(const seat of seats||[]){const m=text.match(new RegExp('(^|[^A-Za-z0-9_])'+escapeRe(seat)+'(?![A-Za-z0-9_])'));if(m)problems.push('露出席位名：'+seat);}
    return problems;
  }
  // 给小人的状态：只用核心 seatStates 的码，不解析那句话（界面接口版本 3）。格式「状态码:细分」：
  //   在干活、准备中：working:动作码（look/write/read/run/tool/say，核心的 act）；quiet_s 到 300 秒是 working:quiet（很久没动静）。
  //   在等：waiting:owner（等你）、waiting:desk（等后台命令跑完）、waiting:peer（等别的 AI）。检查交付 checking，被打回在改 fixing。
  //   停着：有上一件是 ended:结束码（done/unfinished/quota/blocked/broken，核心的 last.code）；从没干过活是空字符串，小人画成「还没有状态」。
  const QUIET_S=300;
  function stateToken(s){
    if(!s)return '';const c=String(s.code||'');
    // 停着的只留撞额度（要他换模型或等额度）；做完、没做完、被拦、断了对话里已经说了，头像不再挂
    if(c==='idle')return s.last&&s.last.code==='quota'?'ended:quota':'';
    if(c==='waiting'){const on=s.waiting_on||[];return 'waiting:'+(on.includes('owner')?'owner':on.length&&on.every(x=>x==='desk')?'desk':'peer');}
    if(c==='working'||c==='starting')return c+':'+((s.quiet_s||0)>=QUIET_S?'quiet':String(s.act||''));
    return c;
  }
  // 小人头像该画什么。规矩：「等你」只说一处，就是那条问题消息（标签 + 它的头像角标，头像隔几秒跳一下），成员列表不再画等你；
  // 「在干什么」只在成员列表，消息头像不带干活角标；别的消息头像只认人、静止；成员列表里干活的最多 maxMoving 位在动。
  // 对话最下面「头像 + 三个点在跳」的那几位：核心状态说正在干活、或者在等别的成员和后台命令的每一位（它还没回话，
  // 照聊天软件的样子就是还在打字），加上刚交话、核心还没跟上的那一位（starting，等回话那一行算出来的）。
  // 在问你的（在等你、或者问题没写是谁问的就算都在问）、正在被停下的（stopping）不算：点要马上没。
  // 刚说了话的（spoke，页面按核心记的时间算最近 3 秒）也不算：核心先记下话、过一会儿才把它变回空闲，不然话和点会同时在；
  // 说完 3 秒还在干活，点再出来。
  // Viola排最前，其余照核心给的顺序。
  // 后台连不上、报错时（down）一个点都不出：状态是出错前的旧样子，没法说谁还在回话；连上了照现在的状态再算。
  function typing(seatStates,o){
    if(o.down)return [];
    const qs=o.questions||[],asking=seat=>qs.some(q=>!q.sender||q.sender===seat),stopping=new Set(o.stopping||[]),spoke=new Set(o.spoke||[]);
    const ok=seat=>!asking(seat)&&!stopping.has(seat)&&!spoke.has(seat),out=[];
    const busy=s=>o.active(s.code)||(s.code==='waiting'&&!(s.waiting_on||[]).includes('owner'));
    for(const s of seatStates||[])if(busy(s)&&ok(s.seat)&&!out.includes(s.seat))out.push(s.seat);
    if(o.starting&&ok(o.starting)&&!out.includes(o.starting)&&(seatStates||[]).some(s=>s.seat===o.starting))out.push(o.starting);
    return out.sort((a,b)=>(a==='viola'?0:1)-(b==='viola'?0:1));
  }
  // ── 边说边出（核心写 .creator/live/<席位>.json，live.cjs 读）：用户看到的话只有一份 ──
  // mergeLive：这一次读到的并进页面手上那份。读不出来的（正在被替换、写到一半）留着上一次的，不退回点；同一段读到序号不比上次大的是旧的，不要；
  // 同一件活里它另起了一段（part 变大，重试）而上一段还没说完，上一段记成没说完留着，核心马上把文件盖成新一段时也不丢；换了一件活，旧的半段清掉。
  // 上一段记成没说完：核心在新一段的 cuts 里写了它的原因（两次读之间上一段的 cut 被盖掉时也看得到），就带上
  function cutOf(p,e){const c=(e&&Array.isArray(e.cuts)?e.cuts:[]).find(x=>x&&x.part===p.part&&typeof x.why==='string'&&x.why.trim());return c&&!(p.state==='cut'&&p.why)?{...p,state:'cut',why:c.why}:{...p,state:'cut'};}
  function mergeLive(prev,got){
    const P=prev||{},pc=P.cur||{},pk=P.cut||{},E=(got&&got.entries)||{},bad=new Set((got&&got.unreadable)||[]),cur={},cut={};
    for(const seat of new Set([...Object.keys(pc),...Object.keys(pk),...Object.keys(E),...bad])){
      // keep：要留成没说完的上一份：还写着在说的，或者核心已经标了没说完（cut，带原因）的；不然核心马上盖成新一段时，读到过的那份没说完就丢了
      const p=pc[seat],e=E[seat],open=x=>!!x&&x.state==='speaking'&&!!String(x.text||'').trim(),keep=x=>open(x)||(!!x&&x.state==='cut'&&!!String(x.text||'').trim());let pieces=(pk[seat]||[]).slice();
      if(!e&&bad.has(seat)){if(p)cur[seat]=p;}
      else if(!e){if(keep(p))pieces.push({...p,state:'cut'});}
      else if(p&&e.job===p.job&&(e.part<p.part||(e.part===p.part&&e.seq<=p.seq)))cur[seat]=p;
      else{if(p&&e.job!==p.job)pieces=[];else if(p&&e.part>p.part&&keep(p))pieces.push(cutOf(p,e));cur[seat]=e;}
      if(pieces.length)cut[seat]=pieces.slice(-3);}
    return {cur,cut};
  }
  // speech：对话最下面每一行画什么。typing 是该有点的那几位（typing 算的）；live 是 mergeLive 那份；since(seat) 是你最后一次对这一位说话的时间（秒），
  // spokeAt(seat) 是它最后一次在对话里说话的时间，now 现在（秒）。
  // 字算不算这一轮的：它手上有活就认活的号（你给别的成员发话不影响它）；手上没活才比你对它说话的时间。
  // 有点的那一位：还没字是点；有字照字出；这一段说完换成整段（说完又去动手就回到点）；没说完（停了、重试另起、撞上限，或台子不在了还写着在说）标没说完。
  // 不在干活了、它的话还没进对话：说完的整段留着等它的话进来（最多 HOLD 秒）；还写着在说、过了 GRACE 秒没动静的当没说完（停下时没读到最后那份 cut）；
  // 没说完的一直留着，它一说话就收。只有空白的一段（done 而 said 为 null）去掉。没有这个文件的底座（不能边说边出的）一直是点，话来了整段换上。
  const GRACE=2.5,HOLD=8;
  // 打回以后留着的那段话（比如它说了字幕版做好了，检查因为缺剪映草稿打回，它回去补时这段话被收走，最后只剩补草稿那段，用户会以为字幕没换）：
  // 每位成员被检查打回之前最后说的那段（work 层 say，同一件活里接着来了 pushback）。它发给你的话来了，或者这件活结束了（work 层 end），就不留。
  // 回 {席位: {job, t（打回的时刻）, text}}；speech 只在它还在干这件活时摆出来，打回以后它又说的话不算
  function heldDrafts(events){
    const last={},out={},jobOf=e=>{const m=/^(\d+):/.exec(String(e.id||''));return m?Number(m[1]):null;};
    for(const e of events||[]){
      if(!e||!e.seat||e.seat===OWNER||e.seat===DESK)continue;const seat=e.seat;
      // 程序自言自语、英文旁白不算它说给你的那段（liveHidden 那两种），跳过，留前面那段
      if(e.layer==='work'&&e.kind==='say'&&typeof e.text==='string'&&e.text.trim()){if(!codeAside(e.text)&&!foreignAside(e.text))last[seat]={job:jobOf(e),text:e.text.trim()};}
      else if(e.layer==='work'&&e.kind==='pushback'){const l=last[seat],job=jobOf(e);if(l&&job!==null&&l.job===job&&!out[seat])out[seat]={job,t:e.t,text:l.text};}
      else if((e.layer==='work'&&e.kind==='end')||(e.layer==='chat'&&(e.to||OWNER)===OWNER)){delete out[seat];delete last[seat];}
    }
    return out;
  }
  // hide(seat,text)：这一段不摆出来（liveHidden）。在干活的那位换成三个点，不在干活的那一行不画；完整的话照样进记录、进「AI 之间的对话」
  // held：heldDrafts 那份。它还在干同一件活时，那段话摆在它这一行最前面（kind 是 held，页面下面写一句在补），和正说着的、三个点各是一行；正显示的说完的那段就是它时不再重复。
  // 打回以后它再说的（t 比打回晚的那几段，正说着的、说完的、没说完的都算）不摆：那几轮是说给检查听的，量到的数、「请你确认……我就照办」这类不等你回答的话都在里面，
  // 最后会换成完整的回话（不然会先露出一段带数值的话）。这一行照旧是留着的那段话加三个点，它发给你的回话来了 held 就没了
  function speech({typing,live,seatStates,alive,since,spokeAt,now,hide,held}){
    const by=new Map((seatStates||[]).map(s=>[s.seat,s])),L=live||{},cur=L.cur||{},cuts=L.cut||{},T=typing||[],out=[];
    const hid=new Set(),rows={push(r){if(r.kind!=='dots'&&hide&&hide(r.seat,r.text))hid.add(r.seat);else out.push(r);}};
    const from=typeof since==='function'?since:()=>since||0,said=spokeAt||(()=>0),t0=typeof now==='number'?now:Date.now()/1000;
    const fresh=(e,seat)=>{if(!e||typeof e.t!=='number')return false;const s=by.get(seat);return s&&s.job!==null&&s.job!==undefined?e.job===s.job:e.t>=from(seat);};
    const ended=e=>e.state==='cut'||(e.state==='speaking'&&alive===false);
    const blank=e=>!String(e.text||'').trim()||(e.state==='done'&&(e.said===null||e.said===undefined));
    // why：核心在直播文件里写的没说完的原因（只有 state 是 cut 的那一份带）；窗口自己判成没说完的（停下时没读到最后那份）没有原因
    const add=(seat,kind,text,why)=>rows.push(kind==='dots'?{seat,kind}:kind==='cut'&&typeof why==='string'&&why.trim()?{seat,kind,text,why:why.trim()}:{seat,kind,text});
    const cutWhy=e=>e.state==='cut'?e.why:'';
    for(const seat of new Set([...T,...Object.keys(cuts),...Object.keys(cur)])){
      const busy=T.includes(seat),s=by.get(seat),e=cur[seat],h=held&&held[seat],kept=h&&busy&&s&&s.job!==null&&s.job!==undefined&&Number(s.job)===h.job?h:null;
      if(kept)add(seat,'held',kept.text);
      const later=x=>!!kept&&!!x&&!(typeof kept.t==='number'&&typeof x.t==='number'&&x.t<=kept.t);   // 打回以后说的
      for(const c of cuts[seat]||[])if(fresh(c,seat)&&!blank(c)&&said(seat)<c.t&&!later(c))add(seat,'cut',c.text,cutWhy(c));
      const ok=fresh(e,seat)&&!blank(e)&&(busy||said(seat)<e.t)&&!(kept&&e.state==='done'&&String(e.text||'').trim()===kept.text)&&!later(e);
      if(busy){if(!ok)add(seat,'dots');else if(ended(e))add(seat,'cut',e.text,cutWhy(e));else if(e.state==='done')add(seat,s&&s.act&&s.act!=='say'?'dots':'done',e.text);else add(seat,'speaking',e.text);}
      else if(ok){if(ended(e))add(seat,'cut',e.text,cutWhy(e));else if(e.state==='done'){if(t0-e.t<HOLD)add(seat,'done',e.text);}else add(seat,t0-e.t<GRACE?'speaking':'cut',e.text);}
    }
    for(const seat of hid)if(T.includes(seat)&&!out.some(r=>r.seat===seat))out.push({seat,kind:'dots'});
    return out.sort((a,b)=>(a.seat==='viola'?0:1)-(b.seat==='viola'?0:1));
  }
  // 成员名下那一行：干活时留一句在做什么，不带「在干活，」、文件路径、工具名，也不复述它正在说的话；
  // 只认核心的码（act、code），不拆核心那句话。在等别的成员、后台命令照用核心那句（里面没有路径）。停着只留撞额度。
  // 干活时照核心给的那句（「在剪辑、导出视频」，和对话里三个点旁那句一样）；核心没给就写「在干活」，不写「正在运行命令」这类讲软件过程的话
  function seatLine(s){
    const c=String(s.code||'');
    if(c==='idle')return s.last&&s.last.code==='quota'?String(s.last.text||''):'';
    if(c==='waiting')return String(s.line||'');
    if(c==='working')return plainDoing(s.doing)||'在干活';
    return String(s.text||'');   // starting 准备中、checking 在检查交付、fixing 被打回，在改：核心的状态词
  }
  // 撞额度停着的那位：核心在席位状态里给的重置说法和恢复办法（resets_text / resume_hint，可带 resets_at 的倒计时文字）。
  // 两条都是核心写好的给人看的字，这里只挑出来说；没给就不说。
  // 只在它真因为额度停着时说：上一件活是撞额度结束的、现在没在干活。正常做完、空闲的成员就算带着重置时间也不说「届时可继续」。
  function quotaPaused(s){const last=s&&s.last&&typeof s.last==='object'?s.last:{};return !!s&&(last.status==='quota'||last.code==='quota')&&['idle','quota','quota_paused'].includes(String(s.code||'idle'));}
  function quotaHint(s){
    if(!quotaPaused(s))return '';
    const parts=[String(s.resets_text||''),String(s.resume_hint||'')].filter(x=>x.trim());
    return parts.join(' ');
  }
  // 首页「最近的项目」下面那一条汇总：照卡片上的同一个字眼数（桥接给的 pill，老桥接按字段拼），
  // 读不出来的单独说，不算进空闲；只有每个都确实空闲才说都空闲。上面已经有「最近的项目」小标题，这里不再写一遍。
  function homeStrip(list,total){
    const of=x=>{const p=typeof x.pill==='string'?x.pill:'';
      if(p)return STATUS.pillCode(p)||'idle';
      if(x.error||x.code==='error')return 'unreadable';if(x.quota_paused)return 'quota';if((x.pending_questions||0)>0)return 'wait';
      if((x.active_seats||0)>0||x.state==='working')return 'doing';return x.state==='done'||x.code==='done'?'done':'idle';};
    const n={doing:0,wait:0,quota:0,unreadable:0,done:0,idle:0};(list||[]).forEach(x=>{n[of(x)]++;});
    // 字眼和卡片上的状态词一样，都取自 status-words.js：在干活、等你回复、额度用完、读不出来
    const W=STATUS.pill,parts=[];
    for(const k of ['doing','wait','quota','unreadable'])if(n[k])parts.push(W[k]+' '+n[k]);
    if(parts.length)return parts.join(' · ');
    return (list||[]).length?((total||list.length)>1?'都'+W.idle:W.idle):'';
  }
  function faces(items,seatStates,xr,maxMoving=4){
    const by=new Map((seatStates||[]).map(s=>[s.seat,s]));
    const kind=seat=>by.has(seat)?xr.fromLine(stateToken(by.get(seat))):'none';
    const msgs=items.map(()=>({state:'',still:true}));const badged=new Set();
    for(let i=items.length-1;i>=0;i--){const it=items[i];
      if(it.type==='msg'&&it.pending&&!badged.has(it.seat)&&kind(it.seat)==='you'){msgs[i]={state:stateToken(by.get(it.seat)),still:false};badged.add(it.seat);}}
    let moving=0;const members=new Map();
    for(const s of seatStates||[]){const k=kind(s.seat);
      if(k==='you'){members.set(s.seat,{state:'',still:true,line:''});continue;}
      const work=xr.CAT[k]==='work',move=work&&moving<maxMoving;if(move)moving++;
      members.set(s.seat,{state:stateToken(s),still:!move,line:seatLine(s)});}
    return {msgs,members};
  }
  // 核心在给用户的答复最后可能加一段软件写的话：碰过项目文件夹以外的哪些地方（界面接口.md 最上面）。开头是固定的那句，和前面的话之间空一行。
  // 拆成「答复本身」和「那段话」：页面把答复照常显示，那段话收成一行，想看再点开，路径再多也顶不掉答复。
  // 三类的说法照核心写死的那三种认；认不出就整段原样放进点开以后的地方，不改核心的字。
  const OUTSIDE='软件看到这件活碰过项目文件夹以外的地方（只看得到工具和命令里写明的路径）：';
  const OUTSIDE_HOW=['用写文件工具写了','用读文件工具读了','命令或别的工具里提到的（分不清是读还是写）'];
  const OUTSIDE_SPLIT=new RegExp('；(?=(?:'+OUTSIDE_HOW.map(escapeRe).join('|')+') )');
  const outsideKey=p=>p.replace(/\\/g,'/').replace(/\/+$/,'').toLowerCase();
  function splitOutside(text){
    const t=String(text||''),at=t.lastIndexOf('\n\n'+OUTSIDE);
    if(at<0&&!t.startsWith(OUTSIDE))return null;
    const start=at<0?0:at+2,para=t.slice(start).trim();if(para.includes('\n'))return null;
    const groups=[];let ok=para.endsWith('。');
    if(ok)for(const part of para.slice(OUTSIDE.length,-1).split(OUTSIDE_SPLIT)){   // 只在下一类开头之前切：路径里自己带的全角分号不算
      const how=OUTSIDE_HOW.find(h=>part.startsWith(h+' '));if(!how){ok=false;break;}
      let rest=part.slice(how.length+1),more=0;const m=/ 等 (\d+) 处$/.exec(rest);if(m){more=Number(m[1]);rest=rest.slice(0,m.index);}
      const paths=rest.split('、').filter(Boolean);groups.push({how,paths,total:Math.max(more,paths.length)});
    }
    // 小字上的数是「碰了几个地方」：同一个路径在两类里各列一次（核心有意这样列）只算一处。路径按 Windows 的规矩比（不分大小写、斜杠两种都行）。
    // 某一类只列了前 8 个（「等 N 处」）时，没列出来的可能和别的重复，算不准，就说「至少」：取列出来的不同路径数和每一类总数里大的那个。
    if(!ok||!groups.length)return {main:t.slice(0,at<0?0:at).replace(/\s+$/,''),intro:OUTSIDE,raw:para,groups:null,count:null,exact:false};
    const key=outsideKey,seen=new Map();
    for(const g of groups)for(const p of g.paths){const k=key(p);if(!seen.has(k))seen.set(k,[]);if(!seen.get(k).includes(g.how))seen.get(k).push(g.how);}
    for(const g of groups)g.also=g.paths.map(p=>seen.get(key(p)).filter(h=>h!==g.how));
    const exact=groups.every(g=>g.total===g.paths.length);
    return {main:t.slice(0,at<0?0:at).replace(/\s+$/,''),intro:OUTSIDE,raw:para,groups,exact,count:exact?seen.size:Math.max(seen.size,...groups.map(g=>g.total))};
  }
  // 点开以后同一个地方也列在别的类里时，说一句「同一个地方」用的短说法
  const OUTSIDE_SHORT={'用写文件工具写了':'改了','用读文件工具读了':'读了','命令或别的工具里提到的（分不清是读还是写）':'用到了'};
  // 点开以后每一类的小标题：命令那一类照实说看不出读还是改（只写「用到了」会让人以为动了外面的文件又不知道动了什么）
  const OUTSIDE_HEAD={'命令或别的工具里提到的（分不清是读还是写）':'用到了（看不出是读还是改）'};
  // 收起那一行的说法：只读或只在命令里提到，和真用写文件工具写到项目外，说法分开，免得只提到一下就吓人。
  // 命令里提到的分不清读写，所以没写入时说「没看到写入」，不担保「没写」。认不出分类时照旧只说涉及。
  function outsideSummary(out){
    if(!out||!out.count||!out.groups)return '涉及项目文件夹外的路径，点开看';
    const w=out.groups.find(g=>g.how===OUTSIDE_HOW[0]);
    // 写入以外还有没有：别的类列不全，或列出的路径有不在写入那一类里的，就是有（「至少」的数只是下界，单拿它比会漏）
    const wrote=new Set(w?w.paths.map(outsideKey):[]),other=out.groups.some(g=>g!==w&&(g.total>g.paths.length||g.paths.some(p=>!wrote.has(outsideKey(p)))));
    // 只用读文件工具读了外面的文件：用户不用为此拿主意，不说（页面拿到空串就不画这一行）。
    // 真改了外面的文件要说；命令里用到的外面的路径也要说：核心自己都分不清是读还是写，里面可能就是删除、挪动、导出到外面（README 隐私一节也这样写）
    // 命令里用到几处：有写入时只数不在写入里的（列不全时是下界，说「至少」）；没有写入时就是这一类的总数
    const named=out.groups.find(g=>g.how===OUTSIDE_HOW[2]),cmd=!named?0:w?named.paths.filter(p=>!wrote.has(outsideKey(p))).length:named.total;void other;
    const cmdSaid=cmd?(named.total>named.paths.length?'至少 ':' ')+cmd+' 个地方':'';
    // 不说「命令」（这个词不好懂）；看不出读还是改就照实说
    if(w)return '改了项目文件夹外的'+(w.total===w.paths.length?' ':'至少 ')+w.total+' 个文件'+(cmdSaid?'，还用到了外面'+cmdSaid:'')+'，点开看是哪些';
    if(cmdSaid)return '用到了项目文件夹外的'+cmdSaid+'（看不出是读还是改），点开看是哪些';
    return '';
  }
  // 交回的成片：回话附的文件里第一个视频（核心把视频、音频、字幕排在最前面）。只认还在项目里的相对路径，不认 .creator 里的。
  const VIDEO=/\.(mp4|mov|mkv|webm|avi|m4v)$/i;
  function deliverable(files){const f=(Array.isArray(files)?files:[]).find(p=>typeof p==='string'&&VIDEO.test(p));return f&&!/(^|\/)\.creator\//.test(f)?f:null;}
  // 这一轮改动里的视频（不算 .creator/ 里的）：成片卡从这里挑交的是哪一个（renderer.js 的 message）
  function videosOf(files){return (Array.isArray(files)?files:[]).filter(p=>typeof p==='string'&&VIDEO.test(p)&&!/(^|\/)\.creator\//.test(p));}
  // 回话里点了名的那一个：文件名（带不带后缀都算），前后不紧挨着字母、数字、下划线、连字符（「精华」不算点了「精华_v2」；中文句子里名字前后紧挨着汉字是常事，不算）；点了不止一个、一个都没点就回 null
  function namedVideo(vids,text){const s=String(text||''),edge=/[0-9A-Za-z_-]/;
    const named=n=>{for(let i=s.indexOf(n);i>=0;i=s.indexOf(n,i+1)){const a=s[i-1],b=s[i+n.length];if(!(a&&edge.test(a))&&!(b&&edge.test(b)))return true;}return false;};
    const hit=(vids||[]).filter(p=>{const base=String(p).split('/').pop();return named(base)||named(base.replace(/\.[^.]+$/,''));});
    return hit.length===1?hit[0]:null;}
  // 核心标的交付（这一轮 result 的 delivered：最后那句话点名交出去的文件，按点名先后，成片在前）里第一个视频，而且是这一轮的文件；没有就回 null
  function deliveredVideo(delivered,vids){const own=new Set(vids||[]);return (Array.isArray(delivered)?delivered:[]).find(p=>typeof p==='string'&&own.has(p))||null;}
  // 回话说的是没做成（核心写的「没有做成（被拦）：」这类开头），气泡换一种样子，和交回成片的分得开
  function failedReply(text){return /^\s*没有做成[（(]/.test(String(text||''));}
  // 回话旁边的按钮要认的两种话（AI 是用自己的话说的，所以认关键词）：
  // 一是 AI 问用户转写的事（这台电脑没配转写、又要按讲话加字幕，核心让 AI 先问一句）：问题旁放「打开转写设置」；
  // 二是这次没做成、原因是它用的 AI 账号登录失效或订阅过期：那句话旁放「换一个 AI」。
  function transcribeQuestion(text){const t=String(text||'');return /听不懂视频里说的话/.test(t)||/转写/.test(t)&&/设置|接好|配好|配置|没配|没装|转写程序/.test(t);}
  function loginLost(text){return failedReply(text)&&/登录失效或订阅过期/.test(String(text||''));}
  // 只有「没有可用的 AI」（电脑上没装对应 AI 程序）走这条提示；未登录、额度、状态未查清、其他拦截一律不匹配。
  const NO_AI_WHY=/这台电脑上(?:找不到[^。\n]{1,40}的程序|没装[^。\n]{1,40}|没找到[^。\n]{1,40})|(?:^|[：:]\s*)未安装\s*[^\s。\n]{1,30}|(?:^|[：:，,。\s])没找到这个程序|还没接上任何 AI/;
  const NO_AI_NOT=/登录失效|订阅过期|没登录|未登录|还没有登录|还没登录|没有用[^\n。]{0,12}登录|查不到登录|额度用完|撞额度|额度不够|余额不足/;
  const NO_AI_WORDS={title:'还没接上 AI，现在没法干活。',hint:'先接上一家 AI。接好后，刚才那句话还在。',btn:'去接 AI'};
  function noAiReply(text){
    const s=String(text||'');
    if(!/^\s*没有做成[（(]被拦[）)]\s*[：:]?/.test(s))return false;
    const why=s.replace(/^\s*没有做成[（(]被拦[）)]\s*[：:]?\s*/,'');
    return NO_AI_WHY.test(why)&&!NO_AI_NOT.test(why);
  }
  function isFakeBases(bases){
    return Array.isArray(bases)&&bases.some(b=>b&&(b.name==='fake'||/离线测试/.test(String(b.why||''))));
  }
  // 底座清单里全部明确因未安装而不可用时才判「没接 AI」：假底座/离线测试、有可用、有未查清（usable 为 null）、有已装未登录或需确认的一律返回 false。
  function noAiBases(bases,seatBase){
    if(seatBase==='fake'||!Array.isArray(bases)||!bases.length)return false;
    if(bases.some(b=>!b)||isFakeBases(bases))return false;
    const own=!!seatBase&&seatBase!=='opencode';
    return bases.every(b=>{
      if(b.unseen)return b.unseen===true&&!own;   // 用户没点头让看电脑上的 AI、软件里也没存过他的东西：和没接一样，先去接（存过、认不准接的是哪家的是 'saved'，不拦）；这个项目自己定了用哪家的不拦，照发，真用不了后台会说
      if(b.usable!==false)return false;
      const w=String(b.why||'');
      return /(?:没装|未安装|没找到|找不到)/.test(w)&&!/登录|API Key|按量计费|查不到登录|尚未确认|没在软件里确认/.test(w);
    });
  }
  // 干活记录里一行字（核心写的）：不露「退出码」，不露本机完整路径和软件自己的 .creator 路径（用户点开成员的干活记录就看得到）。
  const WORK_CREATOR=/(?:\.[\\/])?\.creator(?![\w])(?:[\\/]((?:[^\s，。；：:"'`<>|\\/]+[\\/])*)([^\s，。；：:"'`<>|\\/]*))?/g;
  function workWords(text){
    let t=String(text==null?'':text);
    const bg=t.match(/^后台命令(?:结束了，退出码\s*(-?\d+)|超过时间上限，被软件停掉了)/);
    if(bg)t=bg[1]==null?'它在后台跑的命令跑太久，被软件停掉了':bg[1]==='0'?'它在后台跑的命令跑完了':'它在后台跑的命令没有跑成功';
    return localLinks(t).replace(/[（(]\s*退出码\s*-?\d+\s*[）)]/g,'').replace(/[，,]?\s*退出码\s*-?\d+/g,'').replace(WORK_CREATOR,(m,dir,name)=>name||'软件的工作文件夹');
  }
  // 三个点旁边那句：过了一分钟先写开工多久了（整分钟），后面是眼下在做什么。时间说的是整件事，放在前面，不挂在眼下这一步上
  // （帮手走后写成在看画面加上总时长，读起来像看了那么久的画面；在想下一步加上总时长，又会被读成想了那么久、卡死了）
  function doingLine(doing,secs){const d=String(doing||'').trim(),m=Math.floor((secs||0)/60),took=m>=1?'开工 '+m+' 分钟了':'';return d&&took?took+' · '+d:d||took;}
  // 这位手上这件事是什么时候交给它的（秒，没有是 0）：你最后一次对它说话，或者别的 AI 最后一次问它、告诉它事（Viola叫来的听写帮手就是这样）。
  // 别的 AI 回它的答复不算：那是它自己叫人帮忙，手上的还是原来那件（和 forAi 一样）。从最新的往回找，项目历史再长也不漏
  function handedAt(seat,events){
    for(let i=(events||[]).length-1;i>=0;i--){const e=events[i];if(!e||e.layer!=='chat'||typeof e.t!=='number'||e.kind==='waive')continue;const from=e.seat||e.sender;
      if(from===OWNER){if((e.to||'viola')===seat)return e.t;continue;}
      if(from&&from!==DESK&&from!==seat&&e.to===seat&&e.kind!=='answer')return e.t;}
    return 0;
  }
  // 这次画的最后一条是不是 AI 刚交给你的新回话（不是你自己的话、不是换了项目第一次画）：是就滚到底让人看到
  function newReply(prevKey,last,sameFolder){if(!last||!sameFolder||!prevKey)return false;const k=last.id||(last.time+'|'+last.seat+'|'+last.text);return k!==prevKey&&last.type==='msg'&&last.seat!==OWNER&&toOwner(last)!==false;}
  // AI 写到本机文件的链接 [名字](<盘符:/…>)、[名字](file:///…) 只留名字（项目里的文件名再由 preview-ui 变成能点的链接）；
  // 单独写出来的完整本机路径只留最后的文件名。网址不动。
  const LOCAL_LINK=/\[([^\[\]\n]+)\]\(<?(?:file:\/\/\/?)?[A-Za-z]:[\\/](?:[^)\n\]]|\](?!\())*?>?\)/g;   // 名字里不带「[」、地址里不跨过下一个「](」：一行满是「[」或「[x](C:/」时每处都往后找到行尾，十万个要算好几秒
  const LOCAL_PATH=/(?<![A-Za-z0-9])(?:file:\/\/\/?)?[A-Za-z]:[\\/](?:[^\s<>"'`|*?()（）\]\[，。、；：]*[\\/])*([^\s<>"'`|*?()（）\]\[\\/，。、；：]+)/g;
  function localLinks(text){const t=String(text==null?'':text).replace(LOCAL_LINK,'$1').replace(LOCAL_PATH,'$1');return root?.CreatorMac?root.CreatorMac.localPaths(t):t;}   // 苹果上的本机路径写法不一样，见 ui/os-mac.js
  // 三个点旁边、工牌上那一句：去掉本机路径、软件自己的 .creator 里的路径（「在看画面 .creator/scratch/…」）和 Markdown 记号，太长截断
  // 前面的空白只从一串空白的开头起算：一大串空格里每个位置都当起点，十万个空格要算好几秒
  const CREATOR_PATH=/(?<![ \t])[ \t]*(?:\.[\\/])?\.creator[\\/][^\s，。；]*/g;
  // Markdown 链接只留文字（不然进度里会露出半截链接写法，文件名里的下划线也会被当记号删掉）；
  // 半截的链接（截在括号里）也只留文字；下划线只在当强调记号用的时候删（前后不挨着字母、数字、汉字），文件名里的照留
  function plainDoing(text,max){if(foreignAside(text))return '';const t=localLinks(text).replace(/!?\[([^\]\n]*)\]\([^)\n]*\)?/g,'$1').replace(CREATOR_PATH,'').replace(/[*`#>]+/g,'').replace(/(^|[^A-Za-z0-9\u4e00-\u9fff])_+|_+(?=$|[^A-Za-z0-9\u4e00-\u9fff])/g,'$1').replace(/\s+/g,' ').trim(),a=Array.from(t),n=max||40;return a.length>n?a.slice(0,n).join('')+'…':t;}
  // 只收自己与成员已经说过的话，不收动态、附件、内部卡片代码和成员之间的消息。
  // items 包含未展开的早期记录。每次点击取一份独立文本，后续轮询不改变这份内容。
  const copyWords = (root?.CreatorMac ? root.CreatorMac.all : w => w)({
    "copyAll": "复制完整对话",
    "copyHint": "复制全部已记录的文字，包括屏幕外的早期消息，不含 AI 成员私下交流和文件本身。只想复制一段，可以选中后按 Ctrl+C。",
    "copySelection": "复制选中内容",
    "copied": "已复制完整对话",
    "selected": "已复制选中内容",
    "empty": "还没有可复制的对话",
    "failed": "没复制成功，可以选中文字按 Ctrl+C。",
    "me": "我",
    "viola": "Viola",
    "member": "成员"
  });
  function transcript(items) {
    const rows = [];
    for (const m of items || []) {
      if (!m || m.type !== 'msg' || m.sys || m.seat === DESK || toOwner(m) === false) continue;
      const mine = m.seat === OWNER;
      if (!mine && m.to?.seat && m.to.seat !== OWNER && m.audience !== OWNER) continue;
      let text = String(m.text ?? '');
      if (!mine && root.Ui4aSegments && text.includes('ui4a/tsx')) {
        text = root.Ui4aSegments.parseSegments(text).filter(part => part.kind !== 'ui4a').map(part => part.text).join('\n');
      }
      if (!text.trim()) continue;
      const from = mine ? copyWords.me : m.name || (m.seat === 'viola' ? copyWords.viola : copyWords.member);
      const recipient = mine && m.to?.seat && m.to.seat !== 'viola' && m.to.name ? '@' + m.to.name : '';
      rows.push([from, recipient, m.time].filter(Boolean).join('  ') + '\n' + text);
    }
    return {count:rows.length, text:rows.join('\n\n')};
  }

  root.CreatorChat={transcript,copyWords,setUserLang,userLangOf,foreignAside,codeAside,workSay,liveHidden,forAi,workWords,transcribeQuestion,loginLost,noAiReply,isFakeBases,noAiBases,NO_AI_WORDS,localLinks,plainDoing,deliverable,videosOf,namedVideo,deliveredVideo,failedReply,doingLine,handedAt,newReply,setClock,clock,plainError,rawOf,errorFlow,ownerSent,mergeLive,speech,heldDrafts,replyTarget,talkState,route,restoreFailed,untoldEnds,youStopped,sameSend,unsure,people,parse,build,tidy,audit,count,faces,typing,toOwner,stateToken,endTold,start,extend,mark,sideLabel,sideWho,settle,splitOutside,outsideSummary,seatLine,quotaHint,quotaPaused,homeStrip,OUTSIDE,OUTSIDE_SHORT,OUTSIDE_HEAD};
  if(typeof module!=='undefined')module.exports=root.CreatorChat;
})(typeof window==='undefined'?globalThis:window);
