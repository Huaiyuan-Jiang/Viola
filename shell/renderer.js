const $=id=>document.getElementById(id);
// 对话里文件小块用的：名字太长截中间留结尾（扩展名和「横版」「竖版」这类区别多在后面）；哪些是看片用的图
const FileNames=(()=>{
  const w=c=>/[\u2E80-\uFFFF]/.test(c)?1:0.55,width=t=>[...t].reduce((n,c)=>n+w(c),0);
  // 小块最宽 16em：一个汉字算 1，别的算 0.55；超了就前面留 4.5、后面留 10.5，中间写「…」
  const mid=name=>{name=String(name||'');if(width(name)<=15)return name;const cs=[...name];let a='',b='',n=0;
    for(const c of cs){if(n+w(c)>4.5)break;a+=c;n+=w(c);}n=0;for(let i=cs.length-1;i>=0;i--){if(n+w(cs[i])>10.5)break;b=cs[i]+b;n+=w(cs[i]);}return a+'…'+b;};
  // 看片用的图：联系表、静帧、截帧、抽帧、诊断、对比图这类名字，或放在「看片」「诊断」文件夹里的图
  const IMG=/\.(png|jpe?g|webp|bmp|gif)$/i,LOOK=/联系表|静帧|截帧|抽帧|截图|诊断|对比图|看片|contact|still|frame|snapshot/i;
  const isLookImage=p=>IMG.test(p)&&LOOK.test(String(p));
  const TXT={more:n=>'还有 '+n+' 个，点开看',inBig:n=>'还有 '+n+' 个，在右边「文件」旁的「大窗口」里看',
    look:n=>'展开查看【数量】张审片图'.replace('【数量】',n),lookHead:'审片图'};
  const isPrevisStills=rest=>rest.length>0&&rest.every(p=>/^白模[\\/]/.test(p)&&/\.(?:png|jpe?g|webp|avif)$/i.test(p));
  return {mid,isLookImage,isPrevisStills,TXT};
})();
const projectCopy={
  "preview": "进入白模预演",
  "renderFilmTip": "按镜头串在本机生成无声预演小片",
  "renderStore": "保存在白模/出图目录，每次保留新版本",
  "cardVideo": "提交的视频",
  "checkQueued": "重查要求已填入输入框，核对后发给Viola。",
  "revealFailure": "没找到这条通知对应的成员回复。",
  "noWorkProgress": "成员还在工作中，离上次进展已经过去一段时间。",
  "scene": "填入白模示例",
  "sceneHint": "一个项目可以有多场白模预演，先和Viola说怎么搭景。",
  "sceneTask": "请Viola先搭一个白模客厅双人对话场景，安排好机位和走位，方便预演。",
  "references": "附带素材 【数量】",
  "fileRefs": "正文里的素材路径已折叠，展开可查看。",
  "working": "成员正在处理，还没有新进展。",
  "history": "以往工作动态",
  "hold": "交付检查拦下了当前进展，还没交付，先打开检查了解原因。",
  "returnCheck": "打开交付检查",
  "latestReply": "跳到最近成员回复",
  "latestResult": "跳到最新交付消息",
  "latestChecks": "打开最近交付检查",
  "latestFile": "跳到最新成片",
  "outputGroup": "回复附件",
  "motionless": "附件只有静帧，没有附上预演视频。",
  "notReviewed": "这一版还没有审片记录。",
  "noVerdict": "已有记录，还没有可靠结论。",
  "reviewFor": "【文件】 的审片和软件自查",
  "mustSoftware": "软件自查必改 【数量】 项",
  "tipsSoftware": "软件自查建议 【数量】 项",
  "noReviewData": "目前没读到这一版的审片信息，不代表没有问题。",
  "replyTo": "你打的字会用来回答这一条：【问题】",
  "replyMany": "现在有几个问题在等你。要回答哪一个，请点那一条下面的「回复」。直接打字会当成普通的话发出去，不算回答其中任何一个。",
  "replyNone": "这句会当成普通的话发出去，不算回答上面的问题。要回答，请点那一条下面的「回复」。"
};
// 页面骨架：脚本按 id 找元素，下面这几对「外层、里面」的包含关系脚本也靠着（找文件的菜单挂在说话框里、模型说明插在干活记录的头下面、
// 拖文件的那一条在说话框上面、各页按 section 切换）。改摆放可以挪，但这几对要保住；少了或挪错了，页面一打开就报出是哪一个。
// 不开窗口时 tests/skeleton.test.cjs 先核一遍 index.html。以 . 开头的是类名。
const SKELETON=[["home-page","home-composer"],["home-composer","home-target"],["home-composer","home-prompt"],["home-composer","home-submit"],["project-page","chat"],["chat","messages"],["project-page","dock"],["dock","sent-note"],["dock","stops"],["dock","bring"],["dock","composer"],["composer","to-chip"],["composer","reply-chip"],["composer","prompt"],["composer","at-file"],["composer","submit"],["side-members","members"],["side-members","files"],["side-members","file-note"],["side-log","log-face"],["side-log",".log-hd"],["side-log","log-rows"],["side-about","about-back"],["side-about","about-hd"],["side-about","about-rows"],["side-about","about-mention"]];
{const miss=SKELETON.filter(([a,b])=>{const o=$(a),i=b[0]==='.'?o&&o.querySelector(b):$(b);return !o||!i||!o.contains(i);}).map(([a,b])=>(b[0]==='.'?b:'#'+b)+' 应该在 #'+a+' 里面');
  if(miss.length)throw Error('页面骨架不对（index.html）：'+miss.join('；'));}
const icon=name=>window.ICONS[name]||'';
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;};
document.querySelectorAll('[data-icon]').forEach(e=>{e.innerHTML=icon(e.dataset.icon);e.querySelector('svg')?.classList.add('i','s20');});
const Chat=window.CreatorChat;
const SHOW=200;          // 一次画最近这么多条，更早的点按钮再看
const LOG_DIRECT=60;     // 干活记录超过这么多行就只画看得见的
const ui4a=Ui4aClient.controller(document);
async function sendUi4a(text){
  if(currentPage!=='project'||!snapshot)return false;
  return !!(await submitComposer(text,true))?.ok;
}
const canvasUi=new Ui4aClient.Canvas({
  page:$('project-page'),toggle:$('canvas-btn'),api:creator,onSend:sendUi4a,
});
const beatEvery=(ms,fn)=>typeof CreatorBeat!=='undefined'?CreatorBeat.every(ms,fn):setInterval(fn,ms);   // 一秒以上的定时活合成一个心跳（beat.js）
let pollQuiet=0,pollLively=Date.now();   // 空闲时放慢取快照（pollDue）
let recents=[],snapshot=null,currentPage='home',answering=new Set(),polling=false,backendFailed=false,pollFailed=false,sendBlocked=false,slowShown=false;
// answering：哪些项目里有一句话正在发（原来全窗口一个，A 里的话没回来时切到 B 发送键也灰着）
function answeringHere(){return !!snapshot&&answering.has(snapshot.folder);}
// switching：点了另一个项目、它还没打开好：发送键先灰着，免得话发给还开着的旧项目；这期间打的字跟着去新项目
let switching=null;
let replyTo=null,replyPick=null,dismissed=new Set(),showAll=false,names=new Map(),items=[];   // replyPick：用户自己点「回复」选的那一条，软件自己对准的不算（Chat.replyTarget）
// 说话框里 @ 了一位成员：这句话只交给它（席位名）。是状态不是字：名字里可能有空格，不从框里的字再认一遍。发出去、换项目、点叉就清掉。
let talkTo=null,talkFolder=null,talkName='';
// 只对谁说是在哪个项目里选的：只在那个项目里、那位还在时算数。那位被移走、换了项目时框里还有话，标签留着、写明它不在这个项目里，
// 发送键灰着，点 × 才改成发给Viola；不悄悄改发给Viola，也不跟着框里的话进别的项目。框里没话就直接收起。
function setTalk(seat,folder,name){talkTo=seat||null;talkFolder=seat?folder||null:null;talkName=seat?String(name||''):'';}
function talkNow(){return Chat.talkState({to:talkTo,from:talkFolder,folder:snapshot&&snapshot.folder,seats:snapshot&&snapshot.seats,draft:$('prompt').value});}
function talkLive(){return talkNow()==='live';}
// 同名的成员：名字后面带上它在成员栏里排第几位，@ 单子、标签、占位字都这样写，选的时候分得清
function dupHint(seat){const list=((snapshot&&snapshot.seats)||[]).filter(s=>s!=='owner'),n=names.get(seat)||'';return list.filter(s=>(names.get(s)||'')===n).length>1?'第 '+(list.indexOf(seat)+1)+' 位成员':'';}
function memberLabel(seat){const h=dupHint(seat);return (names.get(seat)||'')+(h?'（'+h+'）':'');}
// 对话历史留在页面这边：events 是按时间排好的全部条目，base 是排好的对话。每秒取快照时告诉桥接已有多少条，只拿新来的接上，
// 空闲时取到的是空的，读取量和处理量不随历史长度涨。
let convo={id:null,events:[],base:Chat.start(),namesKey:''};
// AI 之间的消息默认不显示；点顶上「显示Viola和审片之间的 2 句话」这样的按钮再显示，样子比说给你的话淡。
let showAi=false;
// 刚发出去、对方还在忙时的那句说明（核心桥接给的 delivery），对方回了话或停下就收起。
// 发出去的话的说明，可能同时有几条（先发的一条还没确认，又发了一条）；显示最要紧的一条：没递到的、还没确认的、平常的。
let notes=[],sentNote=null;
// 刚按发送、核心还没记下的那几句（和微信一样，按了发送自己的话马上出现在右边，说话框清空）。核心记下了就换成真的那条；
// 没递到：框是空的就收回来、话放回框里；框里已经有新打的字，就留在对话里标「没递到」，点「放回说话框」拿回来。
// 是一张单子：前一句还在等确认时可以接着发下一句，前一句后来才说没递到也找得到。
let opens=0;   // 第几次打开项目（opened）
let mine=[],mineSeq=0,lastSendAt=0,lastSendFolder=null,mineKey='';const SENDING_SAY_MS=1000;
// 你最后一次对每一位说话的时间（项目|席位 → 秒）：边说边出认「这一位这一轮的字」用，给别的成员发话不影响它
const sentTo=new Map();
// 没递到的那句还给用户（Chat.restoreFailed 定怎么还），返回给提示用的那句话
// to：这句原来只对谁说。话放回框里时对准也放回去，不然再发就悄悄变成发给Viola；留在对话里的那条记着，点「放回说话框」时再放回。
// seat：这句实际交给谁（Viola也算），找对话里那一条、页面上那个气泡都认它。toName：选的时候它叫什么（换了项目时名字表已经是别的项目的）
// 那个项目已经不在眼前（等回话的工夫切走了）：放进切走时记下的那个项目的框里（CreatorNav.keep），切回去时在框里，不落进眼前这个项目的框
function giveBackMine(text,folder,to,seat,toName){const here=!!snapshot&&snapshot.folder===folder,k=here?null:CreatorNav.peek(folder)||{reply:null,dismissed:new Set(),showAi:false,showAll:false,atEnd:true};
  const r=Chat.restoreFailed(here?$('prompt').value:k.draft||'',text);
  if(here){$('prompt').value=r.draft;if(!r.kept&&to)setTalk(to,folder,toName);}else CreatorNav.keep(folder,{...k,draft:r.draft,talk:!r.kept&&to?[to,folder,toName]:k.talk||null});
  const x=mine.find(m=>m.text===text&&m.folder===folder&&!m.failed&&(!seat||m.seat===seat));if(x){if(r.kept)x.failed=true;else mine.splice(mine.indexOf(x),1);}
  else if(r.kept)mine.push({folder,text,to,toName,seat,after:here?convo.events.length:Number.MAX_SAFE_INTEGER,failed:true});
  chatKey='';return r.note;}
// 没递到的话回到空着的框里：它原来答的是哪一条（q，不是回答就没有）还对准哪一条，不落到这时正好开着的别的问题上。框里有新写的字时那句不进框，对准不动
function inBox(folder){return String(snapshot&&snapshot.folder===folder?$('prompt').value:(CreatorNav.peek(folder)||{}).draft||'').trim();}
function aimBack(folder,q){const to=q==null?null:q;if(snapshot&&snapshot.folder===folder)replyTo=to;else{const k=CreatorNav.peek(folder);if(k)k.reply=to;}}
// 首页发话时那个项目正有人等你回复：话不直接发，放进项目页的框里，这句说明为什么（用户看一眼再发）。
let homeHeld=null;
const NOT_SENT={blocked:1,cancelled:1};   // cancelled：交出去之前你按了停。crashed 是说不准递没递到，不算没递到
// 头像不每次重画：小人的动作重画一次就从头开始，所以成员列表原地更新，对话只在内容真变了才重画。
// 这几处都只在 key 变了才重画。key 一律带 convo.namesKey（最终显示的名字），只改称呼时也全部重画，不会新旧名字混着。
let chatKey='',memberKey='',logSeat=null,logKey='',logCard=null;

// 深浅色：设置页可选跟随系统 / 浅色 / 深色，存的是选的那一档（'system'|'light'|'dark'），不存算出来的颜色，跟随系统时系统一换就跟着换。
const darkMQ=matchMedia('(prefers-color-scheme:dark)');
function themePref(){let v=null;try{v=localStorage.getItem('creator-theme');}catch{}return v==='light'||v==='dark'?v:'system';}
function theme(value){const pref=value==='light'||value==='dark'?value:'system';try{localStorage.setItem('creator-theme',pref);}catch{}
  document.documentElement.dataset.theme=pref==='system'?(darkMQ.matches?'dark':'light'):pref;if(window.creator&&creator.windowTheme)creator.windowTheme(document.documentElement.dataset.theme);try{syncBadgeWall();}catch{/* 页面还没搭好（启动时第一次设主题） */}}
darkMQ.addEventListener('change',()=>{if(themePref()==='system')theme('system');});
// 小人动不动只由这个开关管，默认开着，不看系统的「少动画」。关掉以后所有头像格都停在当前样子（状态照样画），记在本机。
function figureMotion(on){document.documentElement.classList.toggle('xr-freeze',!on);const b=$('figure-motion');b.setAttribute('aria-pressed',String(on));b.setAttribute('aria-label','头像动不动');
  $('figure-motion-label').textContent=on?'关掉头像动画':'打开头像动画';b.title='';
  try{localStorage.setItem('creator-figure-motion',on?'on':'off');}catch{}}
theme(themePref());
function toggleTheme(){theme(document.documentElement.dataset.theme==='dark'?'light':'dark');}
const plainError=e=>Chat.plainError(e);   // 只在 chat.js 一处（后台原文按记号收起，见那里）
// 发话没成：话还在框里，软件不替你重发（超时那种，话可能已经到了，重发会发两遍）；出错条上的「刷新」只重新连软件后台、重读一遍，不替你重发。
const KEPT='这句可能没发出去，还在输入框里。先看对话里有没有，没有再按发送。';
// 出错条出来之前当场量一下每段对话停没停在最底下（在忙的机器上量过）：窗口在后面或机器忙时滚动的消息会晚到，
// 只靠它记的「停在最底下」可能还是旧的，出错条一出来对话被顶上去，「在等」那一行的停被压住。
// 桥接报软件出错时，后台原文是给开发看的，收进点开以后；认的是桥接放的记号，不是前面那句字。别的出错原样写
function errorText(e,tail){const box=$('error-text');box.replaceChildren();const raw=Chat.rawOf(e);
  box.append(Chat.plainError(e),tail?' '+tail:'');if(raw){const s=el('span','err-kept',raw);s.hidden=true;box.append(s);}}   // 原文不给人看（原来点「查看详情」是一整段 Python 报错），藏着只随反馈带走（feedback-ui 读 error-text 的字）
// 出错条、发送键怎么变只在 chat.js 的 errorFlow 一处：shown 出错条摆着，read 只是读状态没读到，blocked 发送键灰着
function flow(ev){({shown:backendFailed,read:pollFailed,blocked:sendBlocked}=Chat.errorFlow({shown:backendFailed,read:pollFailed,blocked:sendBlocked},ev));}
function fail(e,kept){flow('failed');drawFail(e,kept);}
// 画出错条：出错时旁边一定有「刷新」，前面「状态暂时没更新」那条藏过它也要放出来
function drawFail(e,kept){for(const c of document.querySelectorAll('.chat'))if(c.clientHeight)c.atEnd=c.scrollHeight-c.scrollTop-c.clientHeight<40;errorText(e,kept?KEPT:'');$('retry').classList.remove('hidden');$('error').classList.remove('hidden');placeError();controls();drawTyping();}
// 看片页、文件面板打不开：只说这一件，不挡说话（不当成后台出错）。软件出错（带记号）时「刷新」跟着出来；只是这个文件打不开的不给
function errorNote(e){errorText(e);$('retry').classList.toggle('hidden',!Chat.rawOf(e));$('error').classList.remove('hidden');placeError();}
// 出错条（所有出错提示共用）放在当前页说话框那一块的上方：不挡框里的字、发送键、停的按钮和确认卡；没有说话框的页面贴底。
// 说话框那一块会变高（停的按钮、确认卡出来），跟着挪（原来贴底，压住说话框）。
// 出错条放在哪：有说话框的页（首页、项目页），挪进那一页说话框那一块（.dock）的最上面，占自己的位置，
// 对话那一块跟着变矮，不盖住任何东西（「在等」那一行里的停的按钮、说话框上面那排停的按钮、发送键）；挪之前对话在最底下的，挪完还在最底下。
// 没有说话框的页（设置、额度）贴在页面最底下。
// 没有说话框的页（看片、后期、检查、剪辑、设置、额度）：出错条贴在页面最底下，页面底下让出它的高度，不压住最下面那排按钮
// 让出高度的只是眼前那一页（.err-room 一个简单的类，挂在那一页自己身上）：原来写成 .content.err-on>section:not(.hidden)，窗口自查量到滚大文件夹时每两秒卡近一秒
function errorRoom(on){for(const s of document.querySelectorAll('.err-room'))s.classList.remove('err-room');
  if(on){const pg=['review-page','post-page','timer-page','check-page','cut-page','settings-page','usage-page'].map($).find(p=>p&&!p.classList.contains('hidden'));if(pg)pg.classList.add('err-room');}}
function placeError(){const e=$('error');if(e.classList.contains('hidden')){errorRoom(false);return;}
  const pg=[$('home-page'),$('project-page')].find(p=>!p.classList.contains('hidden')),dock=pg&&pg.querySelector('.dock');
  if(dock&&dock.getClientRects().length){if(e.parentNode!==dock){dock.insertBefore(e,dock.firstChild);e.classList.add('in-dock');}
    const chat=pg.querySelector('.chat');if(chat&&chat.atEnd!==false)chat.scrollTop=chat.scrollHeight;}   // 每次出来都看一眼：对话原来在最底下的，还在最底下
  else if(e.parentNode!==errorHome){errorHome.append(e);e.classList.remove('in-dock');}
  errorRoom(e.parentNode===errorHome);}
const errorHome=$('error').parentNode;
// 每段对话记着用户是不是停在最底下（placeError 用：出错条出来时，停在最底下的滚回最底下，翻上去看早先的话的不动）。
// 出错条第二次出来时它已经在说话框那一块里，原来只在挪进去那一次滚，对话没跟着滚，「在等」那一行的停被挤到看不见（窗口检查 760×620 量到）
for(const c of document.querySelectorAll('.chat')){c.atEnd=true;c.addEventListener('scroll',()=>{c.atEnd=c.scrollHeight-c.scrollTop-c.clientHeight<40;},{passive:true});}
function clearError(){flow('cleared');if(slowShown)staleQuiet=true;slowShown=false;$('error').classList.add('hidden');errorRoom(false);$('retry').classList.remove('hidden');controls();drawTyping();}
// 核心这一下没答上来（机器忙）：桥接给了上一次的状态和一句说明。只提示，不当出错，说话框和「让它停下」照常能点；读到了就自己消失。
// 一闪而过的不说，连着读不到超过 10 秒才说：机器忙时这一下常常下一秒就好了
// 点 × 关掉这条以后（staleQuiet），状态又读到新的之前不再出来（原来一秒后又出来，怎么点都关不掉）；
// 只在对话页说：首页、设置页上看不出说的是哪个项目，看片、后期页上它会压住最下面那排按钮
let staleSince=0,staleQuiet=false;const STALE_SAY_MS=10000;
function slow(text){if(backendFailed&&!pollFailed)return;if(!text){staleSince=0;staleQuiet=false;}else if(!staleSince)staleSince=Date.now();
  if(text&&Date.now()-staleSince>=STALE_SAY_MS&&!staleQuiet&&currentPage==='project'){$('error-text').textContent=text;$('error').classList.remove('hidden');$('retry').classList.add('hidden');slowShown=true;placeError();}else if(!text&&(slowShown||pollFailed))clearError();}
// 答过、核心还没记下的问题（项目|问题号）：机器忙时答复先回 pending，这期间这个问题还在 for_owner 里。不再自动对准它、不再给「回复」，
// 不然接着补的那句又当成答复交给核心，核心看它已经答过就悄悄丢掉。核心记下以后它自己从 for_owner 里没了；没递到就放回来。
const answered=new Set();
function questions(){const qs=snapshot?.for_owner||[],f=snapshot?.folder;return answered.size?qs.filter(q=>!answered.has(f+'|'+q.id)):qs;}
// 核心 seatStates 的状态码：这几种是手上有活（不含在等）。
const ACTIVE={starting:1,working:1,checking:1,fixing:1};
function seatStates(){return snapshot?.seatStates||[];}
function workingRows(){return seatStates().filter(s=>ACTIVE[s.code]);}
// 白模预演页（previs/page.js，index.html 里在本文件前面载入）；只载入本文件的页面（自查、单测的假页面）没有它，就当没有这一页
const Previs=window.PrevisPage||{attach(){},leave(){},forget(){},pause(){}};
var cutLeftAt=0;   // 用户上次从剪辑页切走的时刻（cutPop 用）
// 首次打开由进入动作触发。启动、返回、通知跳转和总教程演示不抢用户焦点。
function featurePage(which,key=which) {
  page(which);
  window.CreatorFeatureHelp?.visit(key);
}
function page(which){
  if(currentPage==='cut'&&which!=='cut'&&CutPage.leave(()=>page(which))===false)return;
  if(which!==currentPage){window.CreatorFeatureHelp?.cancel();window.LiteMembers?.close?.();}const fromCut=currentPage==='cut';if(currentPage==='cut'&&which!=='cut')cutLeftAt=Date.now();if(which!=='project')canvasUi.close(false);else pollLively=Date.now();if(currentPage==='project'&&which!=='project'&&snapshot)chatStash={folder:snapshot.folder,scroll:$('chat').scrollTop,atEnd:nearBottom()};currentPage=which;$('home-page').classList.toggle('hidden',which!=='home');$('project-page').classList.toggle('hidden',which!=='project');$('review-page').classList.toggle('hidden',which!=='review');if(which!=='review')ReviewUI.leave();$('post-page').classList.toggle('hidden',which!=='post');if(which!=='post')PostUI.leave();$('timer-page').classList.toggle('hidden',which!=='timer');$('cut-page').classList.toggle('hidden',which!=='cut');document.body.classList.toggle('on-cut-page',which==='cut');$('previs-page')?.classList.toggle('hidden',which!=='previs');if(which!=='previs')Previs.leave();$('check-page').classList.toggle('hidden',which!=='check');$('nav-home').classList.toggle('sel',which==='home');$('nav-project').classList.toggle('sel',which==='project'||which==='review'||which==='check'||which==='post'||which==='timer'||which==='cut'||which==='previs');$('usage-page').classList.toggle('hidden',which!=='usage');$('nav-usage').classList.toggle('sel',which==='usage');$('settings-page').classList.toggle('hidden',which!=='settings');$('nav-settings').classList.toggle('sel',which==='settings');if(which==='project'){const st=!backScroll&&chatStash&&snapshot&&chatStash.folder===snapshot.folder&&!chatStash.atEnd?chatStash.scroll:null;toBottom();if(backScroll!=null){$('chat').scrollTop=backScroll;backScroll=null;}else if(st!=null)$('chat').scrollTop=st;else if(fromCut)focusAfterCut();}else FilesPanel.pauseAll();controls();drawTyping();placeError();creator.viewing(which,snapshot?.folder||null);if(which!=='project')PreviewUI.forget();drawNav();window.CreatorMemory?.pageChanged?.(which);if(which==='home'&&window.pageReady===true)homeFresh();}

// 说话框上面那一行：框里的字会拿去回答哪一条（就是 replyTo，发的时候也只认它），还是当普通的话发。几条一起在等时没打字也写着，请他点要答的那一条
function replyLook(){const qs=snapshot&&!talkTo?questions():[],q=qs.find(x=>x.id===replyTo),b=$('reply-line');
  const said=q?[...Chat.tidy(String(q.lead||q.text||''),names).replace(/[*`#>]/g,'').replace(/\s+/g,' ').trim()]:[];
  const words=q?projectCopy.replyTo.replace('【问题】',()=>said.slice(0,80).join('')+(said.length>80?'…':'')):qs.length>1?projectCopy.replyMany:qs.length&&$('prompt').value.trim()?projectCopy.replyNone:'';
  if(b.textContent!==words)b.textContent=words;b.classList.toggle('hidden',!words);}
$('prompt').addEventListener('input',()=>{
  // 删光和下一次粘贴之间未必有项目更新。趁框还空着重选，手点的回复和取消仍由 replyTarget 认。
  if(snapshot&&!$('prompt').value.trim())controls();else replyLook();
});
// 底部只有一个说话的框。只有一个问题在等你时，默认就是回复它；点叉改成发新消息。
function controls(){
  if(talkNow()==='drop')setTalk(null);   // 那位不在了、换了项目，框里也没话：不再对准它
  const live=talkNow()==='live',gone=talkNow()==='gone';
  const qs=questions();replyTo=Chat.replyTarget({questions:qs,replyTo,picked:replyPick,dismissed,draft:$('prompt').value,to:talkTo});
  const q=qs.find(x=>x.id===replyTo);
  $('reply-chip').classList.toggle('hidden',!q);$('reply-name').textContent=q?(names.get(q.sender)||''):'';replyLook();
  $('to-chip').classList.toggle('hidden',!talkTo);$('to-chip').classList.toggle('gone',gone);$('to-words').classList.toggle('hidden',gone);$('to-gone').classList.toggle('hidden',!gone);
  $('to-name').textContent=live?memberLabel(talkTo):'';$('to-gone-name').textContent=gone?talkName:'';
  // AI 在干活时也能说话；只在这句话还没交出去、没有项目或后台出错时不能发。
  const received=notes.filter(n=>n.kind==='pending'&&n.run&&n.folder===snapshot?.folder&&snapshot?.sends?.[n.run]&&snapshot.sends[n.run].status!=='pending').map(n=>n.run);
  const away=notes.filter(n=>!snapshot||n.folder!==snapshot.folder);   // 别的项目的提示留着，切回去还在
  notes=away.concat(notes.filter(n=>snapshot&&n.folder===snapshot.folder).map(n=>Chat.settle(n,snapshot.sends,convo.events,x=>Chat.tidy(x,names))).filter(n=>n&&(n.kind||workingRows().some(s=>s.seat===n.seat))));
  // 没递到的：话放回框里（框是空的才放），一直说明到再发。
  let back=false;
  for(const n of notes)if(n.restore&&n.folder===snapshot?.folder){n.restore=false;back=true;const had=inBox(n.folder);if(n.q!=null)answered.delete(n.folder+'|'+n.q);
    n.text+=giveBackMine(n.said,n.folder,n.to,n.seat,n.toName);if(!had)aimBack(n.folder,n.q);}   // 只对谁说、答的是哪一条也跟着放回
  if(received.length&&creator.ackSends)creator.ackSends(snapshot.folder,received).catch(()=>{});   // 都放回去了才说收到：中途没了，下次还能再拿
  if(back)return controls();   // 上面几样照放回去的重画
  const mk=mine.filter(x=>x.folder===snapshot?.folder).map(x=>x.text+'|'+!!x.failed+'|'+unsureFor(x)).join('\n');if(mk!==mineKey){mineKey=mk;setTimeout(()=>drawChat(true),0);}
  // 说话框上方只说没递到：还没确认、说不准的只标在那条气泡上（「还没确认收到」），这里不再说一遍；pending、unsure 这几条还留着，用来等结果
  sentNote=notes.filter(n=>n.kind==='bad'&&n.folder===snapshot?.folder).pop()||null;
  if(homeHeld&&(homeHeld.folder!==snapshot?.folder||!$('prompt').value.trim()))homeHeld=null;
  if(noAiNote&&noAiNote.page==='project'&&noAiNote.folder!==snapshot?.folder)noAiNote=null;
  const shownNote=sentNote||homeHeld;
  if(!shownNote&&noAiNote&&noAiNote.page==='project'){drawNoAiNote($('sent-note'),true);}
  else{$('sent-note').classList.remove('noai');$('sent-note').textContent=shownNote?shownNote.text:'';$('sent-note').classList.toggle('hidden',!shownNote);$('sent-note').classList.toggle('bad',shownNote?.kind==='bad');}
  // 忙时不另说什么时候看得到
  $('prompt').placeholder=live?'发给 '+memberLabel(talkTo)+'…':q?'写下你的回复':snapshot?.initialized?'跟'+(names.get('viola')||'')+'说要做什么':'发第一条消息，开始这个项目';
  // 贴的图、拖进来的文件还在存或复制时也不能发：不然话先发出去，图后到、落进已经清空的框。
  sendLook();$('submit').disabled=!snapshot||answeringHere()||!!switching||sendBlocked||Drop.busy()||gone;   // 只是读状态没读到（pollFailed）：话照样能发，不让用户干等；别的出错读到新状态就能再发（errorFlow）
  $('nav-project').disabled=!snapshot;
  // 消息上的「回复」只在说话框没对准这条时出现，免得和框里的「回复 某某」重复。
  document.querySelectorAll('.msg .reply').forEach(b=>{b.disabled=answeringHere();b.classList.toggle('hidden',Number(b.dataset.question)===replyTo);});
}

function projectName(p){return p.name||String(p.folder||'').split(/[\\/]/).filter(Boolean).pop()||'';}
// 跨项目只读概要：核心 recentsSummary 一次给最近每个项目的状态；桥接还没有这个通道时（老版本）照原来的样子画。
let recentsInfo=new Map(),recentsSummaryAt=0;
async function loadRecentsSummary(force){
  if(typeof creator.recentsSummary!=='function')return;
  if(!force&&recentsSummaryAt&&Date.now()-recentsSummaryAt<5000)return;
  recentsSummaryAt=Date.now();
  try{const r=await creator.recentsSummary(recents.map(p=>p.folder));
    if(r&&r.ok&&Array.isArray(r.projects))recentsInfo=new Map(r.projects.map(x=>[x.folder,x]));}catch(e){}
}
// 项目卡上的状态一眼看懂（在干活 / 等你回复 / 额度用完 / 做完 / 空闲）：只认概要给的字段，概要说不上来才退回旧那套。字眼都在 status-words.js
const PILL=window.CreatorStatus.pill,PILL_TONE={unreadable:'crit',missing:'crit',quota:'quota',wait:'wait',doing:'go',done:'ok',failed:'crit',idle:''};
function homeStatus(p){
  if(p&&p.missing)return {tone:'crit',label:PILL.missing};   // 文件夹不在了
  const info=p&&recentsInfo.get(p.folder);
  if(info){
    // 桥接给的 pill 是同一张表里的字眼，直接认；老桥接没有 pill 才按字段自己拼
    const code=typeof info.pill==='string'?CreatorStatus.pillCode(info.pill):null;
    if(code)return {tone:PILL_TONE[code],label:PILL[code]};
    if(info.quota_paused)return {tone:'quota',label:PILL.quota};
    if((info.pending_questions||0)>0)return {tone:'wait',label:PILL.wait};
    if((info.active_seats||0)>0||info.state==='working')return {tone:'go',label:PILL.doing};
    if(info.state==='done'||info.code==='done')return {tone:'ok',label:PILL.done};
    return {tone:'',label:PILL.idle};
  }
  if(p&&p.pendingOwnerCount>0)return {tone:'wait',label:PILL.wait};   // 和桥接给的卡片字眼一样
  if(p&&p.pendingOwnerCount===null)return {tone:'',label:'状态暂时读不到'};
  // 概要还没读到这个项目（刚建好、刚打开）：照首页卡片那套字眼写，不先写核心的「停着」再变成「空闲」
  if(p&&p.project)return p.project.code==='working'?{tone:'go',label:PILL.doing}:{tone:'',label:PILL.idle};
  return {tone:'',label:'还没开始'};
}
// 汇总条照卡片的字眼数、读不出来的单说（Chat.homeStrip）；上面已有「最近的项目」小标题，不再写前缀
// 这条只把下面三张卡再说一遍，唯一一张卡写「做完」时它还写「空闲」，当面打架。不再显示（Chat.homeStrip 留着给计划视图那类以后要汇总的地方）
function drawHomeStrip(){const box=$('home-strip');box.classList.add('hidden');box.textContent='';}
// 停在首页时每 5 秒读一次：卡片上没变就不拆了重建（原来每次都换成新按钮，正好赶上时那一下点击会丢、键盘焦点也丢）
function drawRecents(){
  const host=$('recent-projects'),cardsKey=JSON.stringify(recents.slice(0,3).map(p=>[p.folder,projectName(p),homeStatus(p),p.from&&p.from.label]));
  if(host.dataset.key===cardsKey&&host.children.length){drawHomeStrip();drawHomeTarget();drawNav();return;}
  host.dataset.key=cardsKey;host.replaceChildren();
  // 只摆真有的项目（最多三张）：项目不到三个时原来补空白卡，两张没名字的空卡像坏了；「新建项目 / 打开文件夹」那张紧跟在后面（ui/home.css）
  for(const p of recents.slice(0,3)){const card=el('button','ep');
    const cover=el('div','cv');cover.innerHTML=icon('folder_20_regular');cover.querySelector('svg').classList.add('i');
    const name=el('div','nm');name.append(el('span','',projectName(p)));
    if(p.from&&typeof p.from.label==='string')name.append(el('span','src',p.from.made===true?'来自 '+p.from.label:p.from.label+' 接着做过'));   // 别的 AI 建的、接着做的项目（agent-link.cjs），和新界面 home.from、home.carried 同一句
    const st=homeStatus(p),status=el('div','st'+(st.tone?' '+st.tone:''));
    status.append(el('i'),document.createTextNode(st.label));
    card.append(cover,name,status);card.onclick=()=>openRecent(p.folder);host.append(card);}
  drawHomeStrip();
  // 新建项目不用先去别处建文件夹。最后一张卡上下两半：新建项目（软件在「文档/小薇项目」下建好）、打开已有的文件夹。
  const pair=el('div','ep other pair');
  const fresh=el('button','pair-new');fresh.type='button';fresh.id='new-project-btn';fresh.innerHTML='<span class="oi">'+icon('add_20_regular')+'</span><span>新建项目</span>';fresh.onclick=newProject;
  const other=el('button','pair-open');other.type='button';other.id='other';other.innerHTML='<span class="oi">'+icon('folder_open_20_regular')+'</span><span>打开文件夹</span>';other.onclick=choose;
  // 两半挤在一个虚线框里像同一张项目卡，看不出下半块是打开项目还是导入素材。拆成两块各自带边框的按钮，各写一句做什么
  fresh.append(el('span','pair-sub','软件替你建好文件夹'));other.append(el('span','pair-sub','把已有的文件夹当项目打开，放着素材的也行'));
  for(const b of [fresh,other])b.querySelector('svg').classList.add('i','s20');
  // 别人发来的小薇工程文件：一行小按钮，点了选文件，也可以直接拖进窗口
  const P=window.ProjectOpen,viola=el('button','pair-viola',P&&P.t('open')||'');viola.type='button';viola.id='open-viola';viola.title=P&&P.t('openTip')||'';viola.onclick=()=>P.pick(viola);
  pair.append(fresh,other,viola);host.append(pair);
  drawHomeTarget();drawNav();
}

// 首页最下面的说话框。话发给一个项目的Viola：默认是最近打开的那个项目，框左边写着发到哪；
// 点它换成别的最近项目，或者另选一个文件夹（新项目也是这样开）。发出去以后进那个项目，回话在项目页里看。
let homeFolder=null,homeBusy=false,homeSaying='';   // homeSaying：首页这句正在交，框里那行灰字说在做什么
function homeTarget(){return recents.find(p=>p.folder===homeFolder)||recents[0]||null;}
function violaName(p){return (p&&p.names&&p.names.viola)||'Viola';}
function drawHomeTarget(){
  const t=homeTarget(),b=$('home-target');
  $('home-target-name').textContent=t?projectName(t):'选项目';   // 「先选一个项目文件夹」只在框里的提示字说一次
  b.title=t?'这句话发给「'+projectName(t)+'」的'+violaName(t)+'。点一下换项目':'';
  // 还没有能用的 AI 时（首页上面叫你接 AI，下面又叫你先建项目，两个第一步），框里的提示跟着说先接 AI
  const info=TeamUI.Team.info?TeamUI.Team.info():null,noAi=!!(window.CreatorOnboard&&CreatorOnboard.available())&&!!info&&!!info.ready&&info.usable===0;
  if(!booting)$('home-prompt').placeholder=homeSaying?homeSaying:t?'跟'+violaName(t)+'说要做什么':noAi?'先接入 AI 服务、新建项目，再在这里说要做什么':'先新建一个项目，再说要做什么';   // 还没有项目时发送键灰着（原来回车弹出没有标题的选文件夹窗口）
  homeControls();
}
// booting：打开软件、上次的项目和最近列表还没读回来（原来这时在首页框里回车，直接弹出选文件夹的系统窗口）
let booting=true;
function homeControls(){$('home-submit').disabled=homeBusy||booting||!homeTarget()||!$('home-prompt').value.trim();$('home-target').disabled=homeBusy||booting;}
function closeHomePick(){$('home-pick').classList.add('hidden');$('home-target').setAttribute('aria-expanded','false');}
// 选项目菜单里每项下面那行小字：只写上一层和项目文件夹名（「…/上层/项目」），不摆整条本机路径；写法和设置页的短路径一样
function shortFolder(f){const parts=String(f||'').split(/[\\/]+/).filter(Boolean);return parts.length>2?'…/'+parts.slice(-2).join('/'):parts.join('/');}
function openHomePick(){
  const box=$('home-pick'),t=homeTarget();box.replaceChildren(el('div','mh','发到哪个项目'));
  for(const p of recents){const b=el('button','menu-item'+(t&&p.folder===t.folder?' sel':''));b.type='button';b.setAttribute('role','menuitemradio');b.setAttribute('aria-checked',String(!!t&&p.folder===t.folder));
    b.innerHTML=icon('folder_20_regular');const mt=el('div','mt');mt.append(el('div','',projectName(p)),el('div','caption',shortFolder(p.folder)));b.append(mt);
    b.onclick=()=>{homeFolder=p.folder;closeHomePick();drawHomeTarget();$('home-prompt').focus();};box.append(b);}
  if(recents.length)box.append(el('div','menu-sep'));
  const pick=el('button','menu-item');pick.type='button';pick.setAttribute('role','menuitem');pick.innerHTML=icon('folder_open_20_regular');pick.append(el('span','','打开文件夹'));
  pick.onclick=async()=>{closeHomePick();const folder=await pickHomeFolder();if(folder){homeFolder=folder;drawHomeTarget();$('home-prompt').focus();}};box.append(pick);
  box.classList.remove('hidden');$('home-target').setAttribute('aria-expanded','true');
}
// 另选文件夹：和「打开文件夹」同一个系统对话框，选好以后留在首页，框左边换成这个项目。
async function pickHomeFolder(){
  try{
    const value=await opened(selectFolder());if(!value)return null;
    clearError();drawSnapshot(value);recents=await creator.recents();await loadRecentsSummary(true);drawRecents();
    sourceNotice(value);
    // 素材没接全时把任务留在输入框里，选中新项目供用户核对后再发。
    if(value.sourceNotice?.problem){homeFolder=value.folder;drawHomeTarget();return null;}
    return value.folder;
  }catch(e){fail(e);return null;}
}
async function homeSend(){
  const box=$('home-prompt'),text=box.value,chosen=homeTarget(),before=snapshot?.folder;if(homeBusy||booting||!chosen||!text.trim())return;
  // 按下去马上收走，框里说在做什么；没交出去的原样放回来（等的工夫又写的字留在后面）
  let kept=true;const back=()=>{homeSaying='';if(kept){kept=false;box.value=box.value.trim()?text+'\n'+box.value:text;}drawHomeTarget();};
  box.value='';homeSaying='正在打开「'+projectName(homeTarget())+'」，这句话马上交给'+violaName(homeTarget());homeBusy=true;drawHomeTarget();
  // 首页打开项目后会再核对一次接入情况。两处等同一份清单，共用这一次发话的等待时间。
  const opening={folder:homeTarget().folder,seat:'viola',until:Date.now()+3000};
  const blocked=await checkNoAiBeforeSend('viola',!!(noAiNote&&noAiNote.page==='home'),opening.until);
  homeBusy=false;homeControls();
  if(homeTarget()?.folder!==chosen.folder||(snapshot?.folder!==before&&snapshot?.folder!==chosen.folder)){
    back();fail(Error('项目已变，这句话没有发。原话留在首页，请选好项目再发送。'));return;
  }
  if(blocked){back();noAiNote={page:'home',folder:homeTarget()?.folder||null};drawNoAiNote($('home-note'),true);return;}
  if(noAiNote&&noAiNote.page==='home'){noAiNote=null;drawNoAiNote($('home-note'),false);}
  homeBusy=true;homeControls();
  try{
    let folder=chosen.folder;
    if(!folder){folder=await pickHomeFolder();if(!folder)return;homeFolder=folder;}
    // 打开那个项目这一步就没成：话根本没发，不接「话还在框里，软件没有替你重发…」那句；文件夹不在了就问要不要从列表里去掉
    if(snapshot?.folder!==folder){let value;try{value=await opened(creator.openRecent(folder));}catch(e){if(plainError(e).startsWith(FOLDER_GONE))askForget(folder);else errorNote(e);return;}
      if(!value){fail(Error('首页那句话没有发：打开项目的工夫换到了别的项目，话还在首页的框里。'));return;}
      show(value);creator.recents().then(r=>{recents=r;drawRecents();}).catch(()=>{});}
    else page('project');
    kept=false;back();
    // 这个项目正有人等你回复：首页上看不到那个问题，所以不替你发，话放进框里，默认回复那一条，看一眼再发。
    // 框里还有没发的话（比如「没递到」放回来的）：不覆盖，首页这句接在后面，也不替你发。
    const q=questions().find(x=>!dismissed.has(x.id)),draft=$('prompt').value.trim();
    // 首页的话一律给Viola：接进框里时框里原来只对某位说的标签收起，不让首页这句跟着只交给那一位
    if(q||draft){const had=talkTo?(talkLive()?memberLabel(talkTo):talkName):'';setTalk(null);$('prompt').value=draft?draft+' '+text:text;
      homeHeld={folder,text:q?(names.get(q.sender)||'')+'在等你回复上面的问题，你的话先放进框里了，看一眼再发。':'已追加到输入框的草稿后面'+(had?'，原「仅发给 '+had+'」已取消':'')+'，请确认后再发送。'};controls();$('prompt').focus();return;}
    replyTo=null;setTalk(null);$('prompt').value=text;await submitComposer(undefined,false,undefined,opening);
  }catch(e){const mine=kept;back();fail(e,mine);}finally{back();homeBusy=false;homeControls();}
}
$('home-composer').onsubmit=e=>{e.preventDefault();homeSend();};
$('home-prompt').addEventListener('input',homeControls);
// 项目页输入框空着时发送键淡下去（成员在干活时空框配一个醒目的蓝色发送键，看不出能不能直接补一句）；按得到照旧
function sendLook(){const b=$('submit'),p=$('prompt');if(b&&p)b.classList.toggle('empty',!p.value.trim());}
// 等待项目打开时，全选后直接输入和先清空再输入都算给新项目写话。
$('prompt').addEventListener('beforeinput',e=>{
  const p=e.target;
  if(switching)switching.replacing=p.selectionStart===0&&p.selectionEnd===p.value.length&&e.inputType?.startsWith('insert');
});
$('prompt').addEventListener('input',e=>{
  if(switching){
    if(!e.target.value||switching.replacing)switching.rewritten=true;
    switching.replacing=false;
  }
  sendLook();
});sendLook();
// 两个说话框都是多行的（ui/composer.js）：跟着字变高，回车发送、Shift+回车换行
CreatorComposer.multiline($('home-prompt'),$('home-composer'));CreatorComposer.multiline($('prompt'),$('composer'));
$('home-prompt').addEventListener('keydown',e=>{if(e.key==='Escape')closeHomePick();});
$('home-target').onclick=e=>{e.stopPropagation();if($('home-pick').classList.contains('hidden'))openHomePick();else closeHomePick();};
document.addEventListener('mousedown',e=>{if(!e.target.closest('#home-pick,#home-target'))closeHomePick();});

// 头像格：页面给一个按位置定死大小的格子（figure-slot），里面放形象组件。换形象只换格子里的组件，它只认 name 和 state 两个属性；
// 格子多大由所在位置定（style.css 的 --face-*），不由里面的图定。
// 头像一律用头像包的大头照（选的那套读不出来时主进程换成自带的小薇）；自带的也读不出就不画头像，格子空着、不露空框。
const FIGURE='creator-agent-card';
// 标签 creator-agent-card 由 creator-figure.js 定义；没有头像包时它只写名字和状态（style.css 里藏着），不画头像。代码画的小人（agent-card.js）只给自查用（creator.pack() 回 false，见 main.cjs）。
async function usePack(){
  let pack=null;try{pack=await creator.pack();}catch(e){console.error(e);pack=null;}
  if(pack)window.CREATOR_FIGURE_PACK=pack;
  document.documentElement.dataset.figures=pack?'pack':pack===false?'drawn':'none';
  await new Promise(done=>{const s=document.createElement('script');s.src=pack===false?'agent-card.js':'creator-figure.js';s.onload=s.onerror=done;document.head.append(s);});
}
function face(seat,f){
  const slot=el('span','figure-slot');slot.setAttribute('aria-hidden','true');
  const c=document.createElement(FIGURE);c._still=f.still;slot.card=c;slot.append(c);
  if(f.still)c.style.setProperty('--xr-still','1');c.setAttribute('name',seat);c.setAttribute('state',f.state||'');return slot;
}
// 只在状态或动静真变了时才动属性；小人自己再判断要不要重画
function setFace(slot,f){const c=slot.card;if(c.getAttribute('state')===(f.state||'')&&c._still===f.still)return;c._still=f.still;
  if(f.still)c.style.setProperty('--xr-still','1');else c.style.removeProperty('--xr-still');c.setAttribute('state',f.state||'');}
function avatarFor(seat,f){
  if(seat==='owner'){const a=el('span','me-av','你');a.setAttribute('aria-hidden','true');return a;}
  if(!seat||seat==='desk'){const a=el('span','sys-av');a.innerHTML=icon('bot_20_regular');a.setAttribute('aria-hidden','true');return a;}
  return face(seat,f||{state:'',still:true});
}
// 对话照微信、飞书群聊的样子。加了成员、去掉成员这类事（sys），和软件自己说的话（desk），照「某某加入了群聊」画成居中的一行小灰字，不是带头像的气泡。
function sysRow(m){const row=el('div','sys-row'),t=el('div','sysline',m.text);if(m.time)t.title=m.time;row.append(t);
  if(m.check){const b=el('button','btn sm ck-see','查看检查');b.type='button';b.title='查看这一轮每条检查的结果和检查详情';b.onclick=()=>CheckUI.open(m.check);
    const round=chatRounds.get(m.check);
    if(round){t.classList.add('ck-chat');t.append(CheckUI.roundInfo(round));}
    t.append(b);}
  row._k=msgKey(m);return row;}
// 这条消息是不是正边说边出的那一段（.creator/live/ 里读到的）：是就把那一段交给画 Markdown 的，交互视图接着用说的时候那一个
function liveSource(m,eager){
  const parts=liveFolder===snapshot.folder
    ? [...(liveState.cut?.[m.seat]||[]),liveState.cur?.[m.seat]].filter(Boolean)
    : [];
  const fallback=parts.at(-1);
  return parts.find(part=>m.seq>0&&part.said===m.seq)
    || (fallback?.state==='speaking'&&m.job!=null&&fallback.job===m.job
      && eager&&convo.events.findLast(e=>e.layer==='chat'&&e.seat===m.seat)?.id===m.id
      ? fallback:null);
}
// 对话重画时，画出来会一模一样的消息不重建，上一次画的那个原样搬过去（长项目里每来一句话，原来要把最近 200 条、
// 点过「看更早的」就是全部，连 Markdown、头像整段重建）。「一模一样」按 message() 用到的全部东西认：这条消息本身、它的小人状态、
// 是不是最下面那几条、边说边出的是哪一段；换了项目或称呼，整个不认旧的。带交互视图的消息不搬（见 drawChat）。
let msgNodes=new Map(),msgNodesKey='',chatRounds=new Map();
// 把这一次的消息放进对话区：搬过来的那些本来就在原处，不动它们，只插新的、拿掉不要的（全部拿出来再放回去，浏览器要把每一条的样式和排版重算一遍）。
// 对话里有交互视图（ui4a 的 .u4-card、.u4-frame）时照原来整个换：ui4a.replace 会把视图原样挪过去，不重新加载。
let jumpBar=null,replyNode=null,filmNode=null;
function jumpToMessage(node){
  const chat=$('chat');
  if(node?.isConnected===false||!node||currentPage!=='project'||!chat.contains(node))return;
  pinBottom=false;pinTop=node;
  chat.scrollTop+=node.getBoundingClientRect().top-chat.getBoundingClientRect().top-8;
}
function focusAfterCut(){
  const folder=snapshot?.folder;
  requestAnimationFrame(()=>{
    if(currentPage!=='project'||snapshot?.folder!==folder||!replyNode||replyNode!==filmNode&&replyNode.textContent.length<300)return;
    if(replyNode.offsetHeight>$('chat').clientHeight-40)jumpToMessage(replyNode);
  });
}
function syncJumps(){
  const chat=$('chat');
  if(!chat.parentNode)return;
  if(!jumpBar){
    jumpBar=el('div','msg-jumps');chat.parentNode.insertBefore(jumpBar,chat);
  }
  const rows=[...$('messages').children];
  const last=rows.findLast(n=>n.classList.contains('msg')&&!n.classList.contains('side'));
  replyNode=last&&!last.classList.contains('mine')?last:null;
  filmNode=rows.findLast(n=>n.classList.contains('delivered'));
  const latest=chatRounds.values().next().value;
  const buttons=[];
  const shortcut=(word,fn)=>{
    const button=el('button','msg-jump',word);button.type='button';button.onclick=fn;buttons.push(button);
  };
  if(replyNode&&(filmNode||latest||replyNode.textContent.length>300))
    shortcut(replyNode===filmNode?projectCopy.latestResult:projectCopy.latestReply,()=>jumpToMessage(replyNode));
  if(filmNode)shortcut(projectCopy.latestFile,()=>jumpToMessage(filmNode.querySelector('.deliver')));
  if(latest)shortcut(projectCopy.latestChecks,()=>CheckUI.open(latest.id));
  jumpBar.replaceChildren(...buttons);
}
function placeMessages(host,list){
  const ui=n=>n.nodeType===1&&!!n.querySelector('.u4-card,.u4-frame');
  if(ui(host)||list.some(n=>n.parentNode!==host&&ui(n))){const f=document.createDocumentFragment();f.append(...list);ui4a.replace(host,f);return;}
  const keep=new Set(list);for(const c of [...host.childNodes])if(!keep.has(c))c.remove();
  let cur=host.firstChild;for(const n of list){if(n===cur){cur=cur.nextSibling;continue;}host.insertBefore(n,cur);}
  while(cur){const next=cur.nextSibling;cur.remove();cur=next;}
}
function msgSig(m,f,eager){const s=liveSource(m,eager);return JSON.stringify([m,m.check&&chatRounds.get(m.check),f?f.state:'',f?f.still!==false:true,!!eager,s?[s.job,s.part]:null,m&&m.seat==='viola'&&Chat.noAiReply(m.text)?noAiNow('viola'):false]);}
function ownerText(text,at){
  const withRefs=s=>FilesPanel.textWithRefs(s,{text,at});
  if(!String(text||'').trimStart().startsWith('@「'))return withRefs(text);
  const refs=FilesPanel.refsIn?.(text)||[];
  let end=0,count=0;
  for(const ref of refs){
    if(text.slice(end,ref.at).trim())break;
    end=ref.end;count++;
  }
  if(!count||!text.slice(end).trim())return withRefs(text);
  const fragment=document.createDocumentFragment(),details=el('details','msg-refs');
  const summary=el('summary','',projectCopy.references.replace('【数量】',count));
  summary.title=projectCopy.fileRefs;
  details.append(summary,withRefs(text.slice(0,end)));
  fragment.append(withRefs(text.slice(end).trimStart()),details);
  return fragment;
}
function message(m,f,eager){
  if(m.sys||m.seat==='desk')return sysRow(m);
  const box=el('article','msg'+(m.seat==='owner'?' mine':'')+(m.pending?' pending':'')+(Chat.toOwner(m)===false?' side':''));box.dataset.question=m.pending||'';
  box._k=msgKey(m);const known=msgHeights.get(box._k);if(known)box.style.containIntrinsicSize='auto '+known+'px';
  const ai=m.seat&&m.seat!=='owner'&&m.seat!=='desk'&&names.has(m.seat);
  // AI 的头像只在这条消息要画时才放（.msg 是 content-visibility:auto，浏览器判定它到了屏幕附近就发这个事件），滚远了拿掉。
  // 展开几千条时屏幕外有几千个头像，每个都被形象组件盯着进没进视口，滚动时每帧都要算一遍；这样只剩眼前的几十个。头像格大小固定，放不放都不挪位置。
  const av=el(ai?'button':'div','av');
  if(ai)av.dataset.seat=m.seat;
  // 最下面最新的几条（eager，用户聊天时眼睛在的地方）头像直接放：那个事件在窗口藏着、刚画完时不一定来（每个气泡旁边都要有头像）。
  if(ai&&!eager)box.addEventListener('contentvisibilityautostatechange',e=>{if(e.skipped)av.replaceChildren();else if(!av.firstChild)av.append(avatarFor(m.seat,f));});
  else av.append(avatarFor(m.seat,f));
  if(ai){av.type='button';av.title='看'+m.name+'的干活记录';av.setAttribute('aria-label',av.title);av.onclick=()=>openLog(m.seat);}
  // 名字和时间在气泡上面，话在气泡里。自己的话靠右。
  const body=el('div','mb');const head=el('div','mh');if(m.seat!=='owner')head.append(el('b','',m.name));
  if(m.time)head.append(el('span','tm',m.time));body.append(head);
  const bubble=el('div','bubble');
  if(m.how==='answer'&&m.to&&!(m.seat!=='owner'&&m.to.seat==='owner'))bubble.append(el('div','mref','回复 '+m.to.name));
  const text=el('div','mt');
  if((m.how==='ask'||m.how==='tell')&&m.to&&m.to.seat!=='owner'&&!(m.seat==='owner'&&m.to.seat==='viola'))text.append(el('span','at','@'+m.to.name+' '));
  const out=m.seat!=='owner'?Chat.splitOutside(m.text):null;
  const forYou=ai&&Chat.toOwner(m)!==false,noAiMsg=forYou&&m.seat==='viola'&&Chat.noAiReply(m.text)&&noAiNow('viola');
  if(noAiMsg){
    const w=Chat.NO_AI_WORDS;
    text.append(el('div','noai-title',w.title),el('div','noai-hint',w.hint));
    const det=el('details','err-raw'),sum=el('summary','','看细节'),raw=el('div','err-raw-text',m.text);
    det.append(sum,raw);text.append(det);
  }else{
    // 只有 AI 说的话画 Markdown（md.js）；软件自己写的提示、末尾那段项目外路径的说明、用户自己打的字一个字符都不动。@「路径」照旧画成引用。
    const source=liveSource(m,eager);
    text.append(ai?CreatorMd.renderWithUi4a(document,Chat.localLinks(out?out.main:m.text),{
      folder:snapshot.folder,messageId:box._k,onSend:sendUi4a,streamEnded:true,
      fromLive:source&&{seat:m.seat,turn:JSON.stringify([source.job,source.part])},
      textWithRefs:value=>FilesPanel.textWithRefs(value),
    }):m.seat==='owner'?ownerText(m.text,m.sentAt):FilesPanel.textWithRefs(m.text));
  }
  bubble.append(text);
  if(!noAiMsg)PreviewUI.links(text,ai?m.files:null);   // 话里写到的项目里的文件变成能点的链接（preview-ui.js；字一个不动，只是包上）
  // 核心加在答复最后的「碰过项目文件夹以外的地方」：收成一行，点开看（chat.js 的 splitOutside）。答复本身照常在上面，这段话不占地方。
  const outSaid=out&&Chat.outsideSummary(out);   // 只读了、只提到项目外的路径时不说；真改了外面的文件才说
  if(outSaid){const d=el('details','outside'),s=el('summary','',outSaid);d.append(s);
    const list=el('div','outside-list');if(!out.groups)list.append(el('div','outside-intro',out.intro));   // 认得出分类时不写核心那句开头
    if(out.groups)for(const g of out.groups){const h=el('div','outside-how',(Chat.OUTSIDE_HEAD[g.how]||Chat.OUTSIDE_SHORT[g.how]||g.how)+(g.total>g.paths.length?'（共 '+g.total+' 处，这里列 '+g.paths.length+' 处）':''));list.append(h);g.paths.forEach((p,i)=>{const row=el('div','outside-path',p);
      // 同一个路径也在别的类里：核心有意各列一次，这里说明是同一个地方，小字上的数只算一处
      if(g.also[i].length)row.append(el('span','outside-same','（同一个地方，也在「'+g.also[i].map(h=>Chat.OUTSIDE_SHORT[h]||h).join('」「')+'」里）'));list.append(row);});}
    else list.append(el('div','outside-path',out.raw.slice(out.intro.length)));
    d.append(list);bubble.append(d);}
  // 这次干活新建、改动、删掉的文件（核心记的，不是 AI 自己说的）：成片同目录的文件、审片图和过程文件分别列出。
  // 成片卡放哪一个（v1、v2 都在改动里时，按名字排拿第一个会放成 v1，而交的是 v2）：
  // 先认核心标的交付（这条回话带的 delivered）里第一个视频；老记录没有时：只有一个视频就是它；好几个时回话里只点了一个名的就是那个；
  // 不然按修改时间取最新导出的那个（问一次文件栏，先占位，问到了再放卡）。不按名字先后
  const vids=forYou&&!Chat.failedReply(m.text)?Chat.videosOf(m.files):[];
  const made=Chat.deliveredVideo(m.delivered,vids)||(vids.length===1?vids[0]:Chat.namedVideo(vids,m.text)),slot=!made&&vids.length>1?el('div','deliver-slot'):null;
  if(forYou&&Chat.failedReply(m.text))box.classList.add('not-done');
  if(made){box.classList.add('delivered');bubble.append(deliverCard(made,box._k));}else if(slot)bubble.append(slot);
  if(!made&&forYou&&CUT_SAID.test(m.text||''))cutLink(bubble,m.text);
  // 有成片卡时，「还有」不列 时间线/ 下的 json（这一集的时间线和出片记录）：这一集由成片卡上的按钮打开，列成文件用户看不懂
  const filesRow=made=>{
    if(m.seat==='owner')return null;
    const rest=made?m.files.filter(p=>p!==made&&!/^时间线\/.+\.json$/i.test(p)):m.files||[];
    if(!rest.length)return null;
    const row=el('div','mfiles'),folder=snapshot.folder;
    const chip=p=>{
      const b=el('button','mf',FileNames.mid(p.split('/').pop()));
      b.type='button';b.dataset.ref=p;b._pvFolder=folder;b.title=p+PreviewUI.TIP;
      return b;
    };
    const disclose=(items,label,heading)=>{
      const more=el('button','mf-more',label);more.type='button';
      more.onclick=()=>{
        const all=items.slice(0,200).map(chip);
        if(heading)all.unshift(el('span','mf-h',heading));
        if(items.length>200)all.push(el('span','mf-more',FileNames.TXT.inBig(items.length-200)));
        more.replaceWith(...all);
      };
      row.append(more);
    };
    function showChips(main){
      const SHOW=main.length<=4?4:3;
      row.append(...main.slice(0,SHOW).map(chip));
      if(main.length>SHOW)disclose(main.slice(SHOW),FileNames.TXT.more(main.length-SHOW));
    }
    // 只交白模图片时，名称含联系表或静帧的文件也是这次要看的结果。
    if(!made&&forYou&&FileNames.isPrevisStills(rest)){
      row.append(el('span','mf-h',projectCopy.outputGroup),el('span','mf-stills',projectCopy.motionless));
      showChips(rest);
      return row;
    }
    const diag=forYou?rest.filter(FileNames.isLookImage):[],images=new Set(diag);
    const main=rest.filter(p=>!images.has(p));
    if(made){
      const dir=made.slice(0,made.lastIndexOf('/')+1),near=[],far=[];
      for(const p of main)(p.startsWith(dir)&&!p.slice(dir.length).includes('/')?near:far).push(p);
      if(near.length){
        row.append(el('span','mf-h','和成片放在一起的：'),...near.slice(0,10).map(chip));
        if(near.length>10){
          const extra=el('details','mf-extra');
          extra.append(el('summary','',projectCopy.outputGroup+' '+(near.length-10)));
          extra.ontoggle=()=>{if(extra.open&&extra.children.length===1)extra.append(...near.slice(10).map(chip));};
          row.append(extra);
        }
      }
      if(far.length)disclose(far,(near.length?'另有':'')+'做的过程里留下的 '+far.length+' 个文件，点开看','做的过程里留下的：');
    }else if(main.length){
      row.append(el('span','mf-h',forYou?'做好的文件：':'改动了 '+m.files.length+' 个文件：'));
      showChips(main);
    }
    if(diag.length)disclose(diag,FileNames.TXT.look(diag.length),FileNames.TXT.lookHead);
    return row;
  };
  let row=filesRow(made);if(row)bubble.append(row);
  if(slot){const folder=snapshot.folder;newestVideo(folder,vids).then(p=>{if(!p||snapshot?.folder!==folder)return;box.classList.add('delivered');slot.replaceWith(deliverCard(p,box._k));if(box.isConnected)syncJumps();
    const r2=filesRow(p);if(row&&r2)row.replaceWith(r2);else if(row)row.remove();else if(r2)bubble.append(r2);row=r2;}).catch(()=>{});}
  const hearing=m.pending&&questions().find(q=>q.id===m.pending&&q.listen);
  if(hearing){
    const folder=snapshot.folder,buttons=hearing.choices.map((label,i)=>{
      const b=el('button','btn sm',label);
      b.onclick=async()=>{
        buttons.forEach(x=>x.disabled=true);
        try{
          const r=await creator.answer(hearing.id,label,folder,hearing.sender,[hearing.listen,hearing.lead,hearing.choices,i]);
          if(r?.status==='blocked'||r?.submitted===false)throw Error(r.why);
          await refresh(true);
        }catch(e){fail(e);}finally{buttons.forEach(x=>x.disabled=false);}
      };
      return b;
    });
    bubble.replaceChildren(el('div','',hearing.lead),...buttons);
  }else if(m.pending){const b=el('button','btn sm reply','回复');b.dataset.question=String(m.pending);b.onclick=()=>{replyTo=m.pending;setTalk(null);replyPick=m.pending;dismissed.delete(m.pending);controls();$('prompt').focus();};bubble.append(b);}   // 点「回复」就是回这条，不再只对之前选的那位说
  // 问的是转写（没配转写又要按讲话加字幕）：旁边直接给「打开转写设置」，不用自己去找；这次没做成是因为它用的 AI 登录失效或订阅过期：旁边给「换一个 AI」（和工牌上的齿轮是同一个换法）
  if(m.pending&&Chat.transcribeQuestion(m.text)){const b=el('button','btn sm reply','打开转写设置');b.type='button';b.onclick=()=>openTranscribeSettings().catch(fail);bubble.append(b);}
  if(ai&&forYou&&Chat.loginLost(m.text)){const b=el('button','btn sm reply','给'+m.name+'换模型');b.type='button';b.title='把'+m.name+'用的模型换成一个能用的';b.onclick=()=>TeamUI.Team.change(m.seat);bubble.append(b);}
  if(noAiMsg){const b=el('button','btn sm accent reply',Chat.NO_AI_WORDS.btn);b.type='button';b.dataset.act='connect-ai';b.onclick=()=>openConnectAi($('prompt').value.trim()||lastOwnerText());bubble.append(b);}
  body.append(bubble);box.append(av,body);return box;
}
// 谁在剪哪一集：有成员在干活、时间线开着时，隔几秒问一次剪辑那条 IPC：episodes 列出各集，live 回这一集谁在剪（cutting，
// 带上核心状态里各位的 job，和剪辑页一样按 job 对；读过的现场记录位置记着，下次只读新的）。对话里那一位三个点旁边就有「看它剪」
const cutNow={folder:null,at:0,busy:false,eps:[],epsAt:0,off:new Map(),map:new Map(),noPicture:new Map(),popped:false};
function resetCutPop(){cutNow.popped=false;cutNow.noPicture.clear();}
function cutKey(m){return [...m].map(([s,v])=>s+':'+v.file).join('|');}
async function cutEpisodes(folder,fresh){if(cutNow.folder!==folder){resetCutPop();cutNow.folder=folder;cutNow.off=new Map();cutNow.eps=[];cutNow.epsAt=0;cutNow.map=new Map();}
  if(!fresh&&Date.now()-cutNow.epsAt<10000)return cutNow.eps;
  let r=null;try{r=await creator.cut('episodes',{folder});}catch(e){r=null;}
  if(cutNow.folder===folder){cutNow.eps=(r&&Array.isArray(r.items)?r.items:[]).filter(e=>e&&e.kind==='file'&&typeof e.file==='string');cutNow.epsAt=Date.now();}
  return cutNow.eps;}
async function cutOn(){try{return !!(window.CutFlag&&await CutFlag.read(creator));}catch(e){return false;}}
let cutSeatsFake=null;   // 自查用：creatorPage.cutPoll 塞进来的成员状态（不读核心），平时是 null
async function pollCutting(){const f=snapshot?.folder;if(!f||cutNow.busy)return;const seats=cutSeatsFake||seatStates();
  const jobs={};for(const s of seats)jobs[s.seat]=s.job==null?null:s.job;
  const working=seats.some(s=>s.job!=null&&s.code&&s.code!=='idle');
  if(!working){resetCutPop();if(cutNow.map.size){cutNow.map=new Map();drawTyping();document.querySelectorAll('.dl-cut').forEach(paintCutEdit);}return;}
  if(cutNow.folder===f&&Date.now()-cutNow.at<4000)return;
  cutNow.busy=true;cutNow.at=Date.now();
  try{const map=new Map(),active=new Map();
    if(await cutOn()){const eps=await cutEpisodes(f);
      for(const ep of eps.slice(0,30)){let r=null;try{r=await creator.cut('live',{folder:f,file:ep.file,offset:cutNow.off.get(ep.file),jobs});}catch(e){r=null;}
        if(snapshot?.folder!==f||cutNow.folder!==f)return;
        if(r&&typeof r.offset==='number')cutNow.off.set(ep.file,r.offset);
        const cutting=Array.isArray(r?.cutting)?r.cutting.filter(c=>c?.seat):[];
        if(cutting.length)active.set(ep.file,cutting);
        for(const c of cutting)if(!map.has(c.seat))map.set(c.seat,{file:ep.file,name:ep.name||ep.file.replace(/^.*\//,'').replace(/\.json$/i,'')});}}
    if(snapshot?.folder!==f)return;
    const changed=cutKey(map)!==cutKey(cutNow.map);cutNow.map=map;if(changed){drawTyping();document.querySelectorAll('.dl-cut').forEach(paintCutEdit);}
    await cutPop(f,active);}
  finally{cutNow.busy=false;}}
// 手动入口按成员保留。自动切页逐集看画面，同一位成员可能同时剪多集。
let autoCutOpening=false;
function canCutPop(folder){
  if(window.CreatorFeatureHelp?.active()||snapshot?.folder!==folder||cutNow.folder!==folder||cutNow.popped||currentPage!=='project'||!window.CutPage||Date.now()-cutLeftAt<180000)return false;
  const ae=document.activeElement;return !(ae?.id==='prompt'&&ae.value.trim());}
async function cutPop(folder,active){
  if(!active.size){resetCutPop();return;}
  if(!canCutPop(folder)||!window.CutLive)return;
  for(const [file,cutting] of active){
    // 只记还没画面的文件标记。和剪辑页一样，十秒后再比一次内容，防止同大小、同修改时间的改动漏掉。
    const prev=cutNow.noPicture.get(file);
    const force=!!prev&&Date.now()-prev.at>=10000;
    let state;
    try{state=(await creator.cut('peek',{folder,file,stamp:prev?.stamp,hash:prev?.hash,force}))?.file;}
    catch{if(!canCutPop(folder))return;continue;}
    if(!canCutPop(folder))return;
    if(!state)continue;
    if(state.gone||state.broken){cutNow.noPicture.delete(file);continue;}
    if(!state.doc||!CutLive.availability(state.doc).video){
      if(state.stamp&&(state.doc||state.hash&&state.hash===prev?.hash))
        cutNow.noPicture.set(file,{stamp:state.stamp,hash:state.hash,at:Date.now()});
      continue;
    }
    cutNow.noPicture.delete(file);
    const seats=cutSeatsFake||seatStates();
    if(!cutting.some(c=>seats.some(s=>s.seat===c.seat&&s.code!=='idle'&&CutLive.sameJob(s,c))))continue;
    cutNow.popped=true;
    autoCutOpening=true;
    try{Promise.resolve(CutPage.watch(file)).catch(errorNote);}finally{autoCutOpening=false;}
    return;
  }}
beatEvery(5000,()=>{if(currentPage==='project'&&!document.hidden)pollCutting();});
// 成片卡上「在剪辑里改」：有成员正在剪这一集时变灰，悬停说谁在剪（按钮说改，进去却只能看）；没人剪时能按
function paintCutEdit(b){const file=b.dataset.cutFile;if(!file)return;const who=[...cutNow.map].filter(([,v])=>v.file===file).map(([s])=>names.get(s)||s);
  b.disabled=who.length>0;b.title=who.length?who.join('、')+'正在剪这一集，剪完或叫停后就能改':'打开「'+b.dataset.cutName+'」的剪辑页，你可以自己改';}
// 成片是剪辑页哪一集导出来的。先照核心出片时留的记录认（AI 给成片起「某片_精华30秒_字幕_v1」这种名字，集名是「精华30秒」，照名字永远对不上）：
// plugins/cut/main.py 的 keep 在 时间线/备份/ 里存「<集>_成片_<成片名>.json」，重名时成片名后面 _2、_3。
// 没有这份记录的（用户自己在剪辑页导出的）照名字兜底：导出放在 导出/，文件名是那一集的名字（export.cjs 的 cleanName），重名时 _2、_3（uniqueName）。
// 对不上、或者对上不止一集，就不认（不猜）
function cutClean(n){return String(n||'').replace(/[\\/:*?"<>|\x00-\x1f]/g,'').replace(/^[\s.]+|[\s.]+$/g,'').slice(0,80);}
function exportedFrom(rel,eps,records){const m=/^导出\/([^/]+)\.[^./]+$/.exec(String(rel||''));if(!m)return null;const stem=m[1],files=(eps||[]).filter(e=>e&&e.kind==='file'&&e.file);
  const mark='_成片_'+stem;
  for(const r of records||[]){const n=String(r&&r.name||''),k=n.lastIndexOf(mark);if(k<=0||!/^(_\d+)?\.json$/i.test(n.slice(k+mark.length)))continue;
    const hit=files.filter(e=>e.file==='时间线/'+n.slice(0,k)+'.json');if(hit.length===1)return hit[0];}
  for(const n of [stem,stem.replace(/_\d+$/,'')]){const hit=files.filter(e=>cutClean(e.name)===n||e.file==='时间线/'+n+'.json');if(hit.length===1)return hit[0];}
  return null;}
// 出片记录：列 时间线/备份/（同一个项目 10 秒内不重列）；没有这个文件夹就是没有记录
const cutRecords={folder:null,at:0,items:[]};
async function exportRecords(folder){if(cutRecords.folder===folder&&Date.now()-cutRecords.at<10000)return cutRecords.items;
  let r=null;try{r=await creator.list('时间线/备份',0,1000);}catch(e){r=null;}
  if(snapshot?.folder===folder){cutRecords.folder=folder;cutRecords.at=Date.now();cutRecords.items=(r&&Array.isArray(r.items)?r.items:[]).filter(x=>x&&!x.dir&&typeof x.name==='string');}
  return snapshot?.folder===folder?cutRecords.items:[];}
// 成片卡：AI 交回的第一个文件是视频时，回话下面直接放一个能播的播放器，带「打开所在文件夹」。和失败的回话一眼分得开（.delivered）。
// 好几个视频、回话没点名时：问一次它们所在的文件夹，取修改时间最新的那个；一样新、读不到就不认（不摆卡，照旧列成「做好的文件」）。每次交付都按当时的版本比
async function newestVideo(folder,vids){
  const at=new Map();for(const d of [...new Set(vids.map(p=>p.includes('/')?p.slice(0,p.lastIndexOf('/')):''))]){let r=null;try{r=await creator.list(d,0,5000);}catch(e){r=null;}
    for(const x of (r&&Array.isArray(r.items)?r.items:[]))if(x&&!x.dir&&typeof x.path==='string'&&Number.isFinite(Number(x.mtime)))at.set(x.path,Number(x.mtime));}
  const known=vids.filter(p=>at.has(p)).sort((a,b)=>at.get(b)-at.get(a)),pick=known.length===vids.length&&known.length&&(known.length===1||at.get(known[0])>at.get(known[1]))?known[0]:null;
  return snapshot?.folder===folder?pick:null;}
// 回话里叫你去「剪辑」里看（「现在就能去『剪辑』里看」）：这条消息下面就有「打开剪辑」，不用去找刚才那行进度旁的按钮：
// 这句成为正式消息时，进度那一行和按钮会一起消失两三秒。打开哪一集：话里点了名的那一集，不然只有一集时就是它；对不上就不摆。时间线关着不摆
const CUT_SAID=/[「『]剪辑[」』]|剪辑页|在剪辑里|去剪辑/;
function cutLink(bubble,text){if(!window.CutPage)return;const folder=snapshot.folder;const b=el('button','btn sm hidden dl-cut-open','打开剪辑');b.type='button';const row=el('div','dl-acts');row.append(b);bubble.append(row);
  cutOn().then(on=>on?cutEpisodes(folder):[]).then(eps=>{if(snapshot?.folder!==folder)return;const named=eps.filter(e=>e.name&&String(text).includes(e.name));const ep=named.length===1?named[0]:eps.length===1?eps[0]:null;if(!ep)return;
    b.title='打开「'+(ep.name||ep.file)+'」的剪辑页';b.onclick=()=>Promise.resolve(CutPage.open(ep.file)).catch(errorNote);b.classList.remove('hidden');}).catch(()=>{});}
function deliverCard(rel,key){const card=el('div','deliver'),hd=el('div','dl-hd');
  const nm=el('span','dl-name',rel.split('/').pop());nm.title='在项目里的位置：'+rel;hd.append(el('span','dl-tag',projectCopy.cardVideo),nm);const pv=FilesPanel.player(rel,'deliver\0'+key);card.append(hd,pv);
  // 竖屏成片按竖的摆、头上写尺寸（竖片放在横框里只有两百多像素宽，两边黑边像是成片的一部分）
  const size=el('span','dl-size');hd.append(size);const shape=()=>{const w=pv.videoWidth,h=pv.videoHeight;if(!w||!h)return;card.classList.toggle('portrait',h>w);size.textContent=(h>w?'竖屏 ':w>h?'横屏 ':'')+w+' × '+h;};
  if(pv&&pv.addEventListener){pv.addEventListener('loadedmetadata',shape);shape();}
  // 文件入口：「打开所在文件夹」和右下角「打开项目文件夹」太像，改叫「在文件夹里选中它」（打开文件夹并选中这条视频）；旁边能复制完整路径
  const acts=el('div','dl-acts'),open=el('button','btn sm','在文件夹里选中它');open.type='button';open.title='打开它所在的文件夹，并选中这条视频';const folder=snapshot.folder;
  // 交给预览那条「在资源管理器中显示」（原来走来历卡的参考文件接口，每次都报「看来历这一版关掉了」）；文件不在了只说这一件，不当成后台断了
  open.onclick=()=>creator.preview('reveal',{folder,rel}).catch(errorNote);acts.append(open);
  const copy=el('button','btn sm','复制完整路径');copy.type='button';copy.onclick=()=>creator.preview('copy',{folder,rel}).then(()=>{copy.textContent='复制好了';setTimeout(()=>{copy.textContent='复制完整路径';},2000);},errorNote);acts.append(copy);
  // 剪辑页某一集导出来的成片：「在剪辑里改」打开那一集（有成员在剪时剪辑页锁着、说清谁在剪）。时间线关着、对不上哪一集时不摆
  const edit=el('button','btn sm hidden dl-cut','在剪辑里改');   // 和项目页顶上的「剪辑」同一个叫法（不要剪辑、看时间线、去时间线改三种说法）
  edit.type='button';acts.append(edit);
  if(window.CutPage&&/^导出\//.test(rel))cutOn().then(on=>on?Promise.all([cutEpisodes(folder),exportRecords(folder)]):[[],[]]).then(([eps,recs])=>{const ep=exportedFrom(rel,eps,recs);if(!ep||snapshot?.folder!==folder)return;
    edit.dataset.cutFile=ep.file;edit.dataset.cutName=ep.name||'';edit.onclick=()=>{if(!edit.disabled)Promise.resolve(CutPage.open(ep.file)).catch(errorNote);};
    edit.classList.remove('hidden');paintCutEdit(edit);}).catch(()=>{});
  card.append(acts);const rv=reviewBox(folder,rel,pv);if(pv&&pv.parentNode===card)card.insertBefore(rv,pv);else card.insertBefore(rv,acts);return card;}
// 成片卡上的审片记录：收着时一行写清现在能不能发，点开分三段：必须改的、建议、请你自己确认的位置；
// 带秒数的每处一个「听这几秒」，从前 2 秒放到后 2 秒。数据是插件 cut 的交片自查（proof.json，主进程 cut/proof.cjs 只读）：
// findings 是软件自己量出来的，review 是审片员的结论（和交片自查那边约定的样子）。什么都没有时这一块不出来；后台还在听整片时过一会儿再问
function clockOf(t){t=Math.max(0,Math.round(t||0));return Math.floor(t/60)+':'+String(t%60).padStart(2,'0');}
// 那一行和交片自查回给成员的是同一句（plugins/cut/proof.py 的 headline）：「{审片通过|要改|拿不准|还没审片}，{没有必须改的|有 N 处必须改}，有 N 条建议，N 处请你自己听或看」，
// 后两段是 0 就不说；审过了但没有要本人确认的写「没有要你自己听的地方」。每条标是软件量到的还是审片员说的；相邻时间可能有不同的问题，按每条提醒分别列出
function reviewWords(p){const r=p.review||{},f=(p.findings||[]).map(x=>Object.assign({src:'软件量到的'},x)),said=x=>Object.assign({src:'审片员说的'},x);
  if(!p.review&&!f.length)return null;
  const must=(r.must||[]).map(said).concat(f.filter(x=>x.must)),tips=(r.suggest||[]).map(said).concat(f.filter(x=>!x.must)),ask=(r.confirm||[]).map(said);
  const parts=[['必须改的',must],['请你自己确认的',ask],['建议',tips]];
  const pending=p.state==='listening'?'（软件还在听整片，过一会儿会补上）':p.state==='stopped'?'（软件没查完整片就停了）':'';
  if(!p.review){
    const line=[projectCopy.notReviewed,must.length&&projectCopy.mustSoftware.replace('【数量】',must.length),
      tips.length&&projectCopy.tipsSoftware.replace('【数量】',tips.length)].filter(Boolean).join(' ');
    return {line:line+pending,tone:must.length?'must':'ask',parts};
  }
  if(!['pass','fix','unsure'].includes(r.verdict))return {line:projectCopy.noVerdict+pending,tone:must.length?'must':'ask',parts};
  const head=({pass:'审片通过',fix:'要改',unsure:'拿不准'}[r.verdict])+(must.length?'，有 '+must.length+' 处必须改':r.verdict==='pass'?'，没有必须改的':'');
  const tail=[tips.length?'有 '+tips.length+' 条建议':'',ask.length?ask.length+' 处请你自己听或看':p.review?'没有要你自己听的地方':''].filter(Boolean);
  return {line:head+(tail.length?'，'+tail.join('，'):'') +pending,tone:must.length?'must':ask.length||r.verdict!=='pass'?'ask':'ok',parts};}
function reviewBox(folder,rel,pv){const box=el('details','dl-review hidden');
  const play=(a,b)=>{
    if(!pv||typeof pv.play!=='function')return;
    pv._endProof?.();
    const to=(b==null?a:b)+2,ends=['pause','ended','error','emptied'];
    const clear=()=>{
      if(pv._endProof!==clear)return;
      delete pv._endProof;pv.removeEventListener('timeupdate',stop);
      for(const event of ends)pv.removeEventListener(event,clear);
    };
    const stop=()=>{
      if(box.isConnected===false)return clear();
      if(pv.currentTime>=to){clear();pv.pause();}
    };
    pv._endProof=clear;pv.addEventListener('timeupdate',stop);
    for(const event of ends)pv.addEventListener(event,clear);
    try{pv.currentTime=Math.max(0,a-2);Promise.resolve(pv.play()).catch(clear);}catch{clear();}
  };
  const draw=p=>{const w=p&&reviewWords(p)||{line:projectCopy.noReviewData,tone:'ask',parts:[]};box.className='dl-review tone-'+w.tone;const sum=el('summary','',w.line);const body=el('div','dl-rv-body');
    body.append(el('div','dl-rv-file',projectCopy.reviewFor.replace('【文件】',()=>rel)));
    for(const [title,list] of w.parts){if(!list.length)continue;body.append(el('div','dl-rv-h',title));const ul=el('ul','dl-rv-list');
      for(const x of list){const li=el('li');if(x.at!=null)li.append(el('span','dl-rv-at',clockOf(x.at)+(x.to!=null&&x.to>x.at?' 到 '+clockOf(x.to):'')));li.append(el('span','dl-rv-say',x.say));if(x.src)li.append(el('span','dl-rv-src',x.src));
        if(x.at!=null){const b=el('button','btn sm dl-rv-play','听这几秒');b.type='button';b.title='从这段前 2 秒放到后 2 秒';b.onclick=ev=>{ev.preventDefault();play(x.at,x.to);};li.append(b);}ul.append(li);}
      body.append(ul);}
    box.replaceChildren(sum,body);};
  const here=()=>snapshot?.folder===folder&&box.isConnected!==false;
  const later=()=>setTimeout(()=>{if(here())ask();},20000);
  const ask=()=>creator.cut('proof',{folder,film:rel}).then(p=>{
    if(!here())return;
    draw(p);if(p?.state==='listening')later();
  },()=>{if(here()){if(!box.firstChild)draw(null);later();}});
  if(creator&&typeof creator.cut==='function')ask();return box;}
// 在干活、还没说出话的每一位：头像右边一个气泡，三个点在跳。谁出现由 Chat.typing 定，和等回话那一行同一份判断；
// 它一说话，核心的状态同时变回空闲，这一行没了、它的话出来。核心现在不给边说边出的字，所以是「一有话就换上」。
function drawTyping(){const host=$('typing');if(currentPage==='project')pollCutting();
  // 刚说了话、核心还没把它变回空闲的那几位（最近 3 秒、而且在你最后一句之后说的；你又发了话就不算，点马上出。你刚按发送、核心还没记下时按按发送的时刻算）
  // 你放行检查（kind 是 waive）不是对谁说的话，不算你说了一句
  const now=Date.now()/1000,recent=convo.events.slice(-30).map(e=>({who:e.seat||e.sender,e})).filter(x=>x.e.layer==='chat'&&x.who&&x.e.kind!=='waive'),lastMine=recent.map(x=>x.who).lastIndexOf('owner');
  // 说给别的 AI 的话（audience 是 team，审片员把结论交给Viola）默认收着、用户看不到，不算「它的话出来了」：原来这 3 秒里它那一行先没了，什么也没换上，停的按钮却还在，
  // 3 秒后又冒出来。它那一行跟着核心的状态走，和停的按钮、计时同一个来源
  const spoke=recent.filter((x,i)=>i>lastMine&&x.who!=='owner'&&x.e.audience!=='team'&&typeof x.e.t==='number'&&now-x.e.t<3&&x.e.t*1000>(lastSendFolder===snapshot?.folder?lastSendAt:0)).map(x=>x.who);
  const seats=snapshot&&currentPage==='project'?Chat.typing(seatStates(),{questions:questions(),active:c=>!!ACTIVE[c],spoke,down:backendFailed,...TeamUI.Waiting.dots()}):[];
  // 边说边出：每一行画什么由 Chat.speech 定（用户看到的话只有一份，见 chat.js）。认这一位这一轮的字用你对它说话的时间，不用整个项目的
  const here=snapshot&&currentPage==='project'&&!backendFailed;
  const sinceFor=seat=>Math.max(sentTo.get(snapshot.folder+'|'+seat)||0,...recent.filter(x=>x.who==='owner'&&(x.e.to||'viola')===seat&&typeof x.e.t==='number').map(x=>x.e.t),0);
  const saidAt=seat=>Math.max(0,...recent.filter(x=>x.who===seat&&typeof x.e.t==='number').map(x=>x.e.t));
  const rows=here?Chat.speech({typing:seats,live:liveFolder===snapshot.folder?liveState:{},seatStates:seatStates(),alive:!(snapshot.desk&&snapshot.desk.alive===false),since:sinceFor,spokeAt:saidAt,now,
    held:Chat.heldDrafts(convo.events),   // 被检查打回、在补的那一轮：上一轮说的那段留着，下面写一句在补（那段话出现又被收走）
    hide:(seat,text)=>Chat.liveHidden(text,Chat.forAi(seat,convo.events))}):[];   // 英文旁白、帮手回给别的 AI 的话不摆在气泡里（chat.js liveHidden）
  // 什么时候读：有点的那几位里有能边说边出的（底座报 streams 为 false 的不读）、或者还有没收住的一行（正在说、说完等它的话进来），
  // 或者刚换到这个项目（重开窗口、换项目时补读一次）；窗口藏起来不读，回来再读
  const streams=seat=>{const st=seatStates().find(x=>x.seat===seat);return TeamUI.Team.ability(st&&st.base).streams!==false;};
  if(here&&(liveFolder!==snapshot.folder||seats.some(streams)||rows.some(r=>r.kind==='speaking'||r.kind==='done')))pollLive();
  // 每位成员的那一行位置不变：按这个项目里第一次出现的先后排（不然审片员一出来，Viola那行先被挤掉、几秒后又插回审片员上方）
  if(here){rows.forEach(r=>rowOrder(r.seat));rows.sort((a,b)=>rowOrder(a.seat)-rowOrder(b.seat));}
  const plan=rows.length?Chat.faces([],seatStates(),window.XR).members:new Map();
  const key=(snapshot?snapshot.folder:'')+'|'+(chatRounds.keys().next().value||'')+'|'+rows.map(r=>r.seat+':'+r.kind+':'+(r.text||'')+':'+(r.why||'')+':'+(r.kind==='dots'?JSON.stringify(stepsFor(r.seat,now))+'@'+((cutNow.folder===snapshot?.folder&&cutNow.map.get(r.seat))||{}).file:'')+':'+(names.get(r.seat)||'')+':'+((plan.get(r.seat)||{}).state||'')+':'+!!(plan.get(r.seat)||{}).still).join('|');
  if(host.dataset.key===key)return;host.dataset.key=key;const stick=nearBottom();
  // 这一行每分钟重画一次（「开工 N 分钟了」）：焦点在「看它剪」上时，重画完放回同一位的那个按钮
  const ae=document.activeElement,refocus=ae&&ae.classList&&ae.classList.contains('typing-watch')?ae.closest('[data-seat]')?.dataset.seat:null;
  ui4a.replace(host,...rows.map((r,rowIndex)=>{const seat=r.seat,who=names.get(seat)||seat,box=el('div',r.kind==='dots'?'msg typing-row':'msg live-row '+r.kind);box.dataset.seat=seat;
    const av=el('div','av');av.append(avatarFor(seat,plan.get(seat)));const body=el('div','mb'),head=el('div','mh');head.append(el('b','',who));
    let bubble;
    if(r.kind==='dots'){bubble=el('div','bubble typing-bubble');bubble.setAttribute('role','status');const st=stepsFor(seat,now)||{said:'',full:'',done:[]},said=st.said||projectCopy.working;bubble.setAttribute('aria-label',who+(said||'在干活'));
      if(st.done.length){const ol=el('ol','typing-done');ol.setAttribute('aria-label',projectCopy.history);for(const d of st.done){const li=el('li','',d);li.title=d;ol.append(li);}bubble.append(ol);}
      const dots=el('span','typing-dots');for(let i=0;i<3;i++)dots.append(el('span','typing-dot'));bubble.append(dots);if(said)bubble.append(el('span','typing-doing',said));const dd=bubble.querySelector('.typing-doing');if(dd)dd.title=st.full;
      // 进度里说出了问题（拆坏了、不对、要重做……）：下面写一句是它在处理、你暂时不用管（不然用户不知道要不要停下重做）。
      // 它真要你定的时候核心会单独问你（等你回复那一行），这句只在它还在干活时出来
      if(st.quiet)bubble.append(el('div','typing-note',projectCopy.noWorkProgress));
      if((st.handling||TROUBLE.test(st.full))&&!questions().some(q=>(q.sender||'viola')===seat))bubble.append(el('div','typing-note','它发现了问题，正在自己处理，你暂时不用操作；要你定的时候会单独问你。'));
      // 它在剪某一集：「看它剪」打开剪辑页那一集，开着「跟着看」
      const cutIn=cutNow.folder===snapshot.folder&&cutNow.map.get(seat);
      if(cutIn&&window.CutPage){const w=el('button','typing-watch','打开剪辑');w.type='button';w.title='打开「'+cutIn.name+'」的剪辑页，实时看这位成员剪';w.onclick=()=>CutPage.watch(cutIn.file).catch(errorNote);bubble.append(w);}}
    else{bubble=el('div','bubble live-bubble');
      const liveText=Chat.tidy(Chat.localLinks(r.text),names);
      const live=[...(liveState.cut?.[seat]||[]),liveState.cur?.[seat]].findLast(part=>part?.text===r.text);
      const liveTurn=live?JSON.stringify([live.job,live.part]):JSON.stringify([sinceFor(seat),rowIndex]);
      if(Ui4aSegments.parseSegments(liveText).some(part=>part.kind==='ui4a')){
        const mt=el('div','mt');
        mt.append(CreatorMd.renderWithUi4a(document,liveText,{
          folder:snapshot.folder,liveSeat:seat,liveTurn,streamEnded:r.kind!=='speaking',onSend:sendUi4a,
          textWithRefs:value=>FilesPanel.textWithRefs(value),
        }));
        bubble.append(mt);
      }else{
        // 边说边出的这一行也画 Markdown，和说完进对话以后同一个画法（md.js）：不然出字那一两秒里 **…**、- 原样露着，说完才变粗体和列表。
        // 还没写完的记号（只有开头的 **）照原样留着，等它写完下一次画就对了
        const mt=el('div','mt');mt.append(CreatorMd.render(document,liveText,value=>FilesPanel.textWithRefs(value)));bubble.append(mt);
      }
      // 说到一半停了：后面明写没说完，不当成一句完整的回话。核心给了原因就照对话记录里同样的写法「……（没说完：原因）」
      if(r.kind==='cut')bubble.append(el('span','live-cut',r.why?'……（未说完：'+Chat.tidy(r.why,names)+'）':'……（未说完，已中断）'));
      if(r.kind==='held'){
        const note=el('div','held-note',projectCopy.hold),job=seatStates().find(s=>s.seat===seat)?.job;
        const round=[...chatRounds.values()].find(x=>x.job!=null&&String(x.job)===String(job));
        if(round){
          note.append(CheckUI.roundInfo(round));
          const open=el('button','btn sm',projectCopy.returnCheck);open.type='button';open.onclick=()=>CheckUI.open(round.id);note.append(open);
        }
        bubble.prepend(note);
      }
      if(r.kind==='speaking')bubble.setAttribute('aria-busy','true');}
    body.append(head,bubble);box.append(av,body);return box;}));
  host.classList.toggle('hidden',!rows.length);$('empty').classList.toggle('typing-on',rows.length>0);if(stick)toBottom();
  if(refocus){const b=[...host.querySelectorAll('.typing-watch')].find(x=>x.closest('[data-seat]')?.dataset.seat===refocus);if(b)b.focus();}}
// 三个点旁边那句：核心给的 doing（「在剪辑、导出视频」这类），没有就用状态词；在等别的成员时说等的是谁（核心那句「在等听写帮手的答复」，不写「在等同伴回话」）。
// 这件事交给它过了一分钟以上，后面写一共做了多久，让人知道它没卡住：你交给它的从你说话算，别的 AI 叫它来帮忙的从叫它那一刻算（Chat.handedAt）
const rowSeen=new Map();function rowOrder(seat){const k=(snapshot&&snapshot.folder)+'|'+seat;if(!rowSeen.has(k))rowSeen.set(k,rowSeen.size);return rowSeen.get(k);}
function doingOf(seat,now){const s=seatStates().find(x=>x.seat===seat);if(!s)return '';
  const said=s.code==='waiting'?Chat.tidy(Chat.seatLine(s),names)||Chat.plainDoing(s.doing):Chat.plainDoing(s.doing)||Chat.seatLine(s);
  const from=Math.max(sentTo.get(snapshot.folder+'|'+seat)||0,Chat.handedAt(seat,convo.events));
  return Chat.doingLine(said,from?now-from:0);}
// 进度气泡里做过的几步（不然等久了看不出做完了哪几步）：
// 同一位这一件活里说过的具体那句按先后记下（同一句再出现挪到最后，不重复），气泡里摆最近三步做过的，下面一行是正在做的。
// 「在干活」「在想下一步怎么做」这类没内容的话不算一步，十分钟内也不盖掉刚才那句具体的。话里的成员代号（viola）换成称呼
// 进度里说出的问题都是成员自己在处理的：要你定的事成员一律用 ask owner 问，是单独一条「等你回复」，不写在进度里。
// 所以进度那句里认到问题字眼（TROUBLE）就在下面写一行它在处理；这位还有没答的 ask owner 时不写。句末带了「我在处理，你不用管。」的照旧拿出来单独一行（重放里模型几乎不写，留着无妨）
const HANDLING=/[，,。\s]*我在处理[，,]\s*你不用管[。.]?/;
const TROUBLE=/坏了|拆坏|弄坏|出错|错了|不对|有问题|没成|失败|不行|漏了|不够|重做|重新做|重新断|跑偏|对不上|卡住/;
const stepLog=new Map(),STEP_FILLER=new Set(['在干活','在想下一步怎么做','在检查做好的东西','在处理素材']);
function stepsFor(seat,now){const s=seatStates().find(x=>x.seat===seat);if(!s)return null;
  const said0=Chat.tidy(s.code==='waiting'?Chat.seatLine(s)||Chat.plainDoing(s.doing,160):Chat.plainDoing(s.doing,160)||Chat.seatLine(s),names).trim(),handling=HANDLING.test(said0),raw=said0.replace(HANDLING,'').trim();
  const from=Math.max(sentTo.get(snapshot.folder+'|'+seat)||0,Chat.handedAt(seat,convo.events)),k=snapshot.folder+'|'+seat;
  let log=stepLog.get(k);if(!log||log.from!==from){log={from,list:[]};stepLog.set(k,log);}
  if(raw&&!STEP_FILLER.has(raw)){const i=log.list.findIndex(x=>x.text===raw);if(i<0||i!==log.list.length-1){if(i>=0)log.list.splice(i,1);log.list.push({text:raw,t:now});if(log.list.length>12)log.list.shift();}}
  const last=log.list[log.list.length-1],cur=(!raw||STEP_FILLER.has(raw))&&last&&now-last.t<600?last.text:raw;
  return {said:Chat.doingLine(cur,from?now-from:0),full:cur,handling,quiet:Number(s.quiet_s)>=90&&s.code==='working',done:log.list.filter(x=>x.text!==cur).slice(-3).map(x=>x.text)};}
setInterval(()=>{if(currentPage==='project'&&!document.hidden){drawTyping();if(logSeat)drawLog();}},15000);   // 「开工 N 分钟了」每分钟变一次，没有新状态时也要换（三个点旁边和干活记录上面那一行）
// 边说边出：要读的时候每 0.2 秒读一次（核心最多 0.1 秒写一次），一次读完才排下一次。读的是页面当时的项目：换了项目回来的结果不要，
// 换项目时手上那份清掉；读到的并进手上那份（Chat.mergeLive），读不出来的那位留着上一次的字
let liveState={},liveFolder=null,liveTimer=0;
function pollLive(){if(liveTimer||document.hidden)return;liveTimer=setTimeout(async()=>{const folder=snapshot&&snapshot.folder;
  if(folder&&currentPage==='project'&&!backendFailed){try{const v=await creator.live(folder);if(snapshot&&snapshot.folder===folder){liveState=Chat.mergeLive(liveFolder===folder?liveState:{},v);liveFolder=folder;}}catch{}}
  liveTimer=0;drawTyping();},200);}
document.addEventListener('visibilitychange',()=>{if(!document.hidden){drawTyping();refresh();}});
function nearBottom(){const c=$('chat');return c.scrollTop+c.clientHeight>=c.scrollHeight-40;}
function toBottom(){const c=$('chat');c.scrollTop=c.scrollHeight;}
// 消息是 content-visibility:auto（屏幕外的不排版），没画过的先按估的高度占位。所以：
// 1. 重画对话时记下每条消息画过的真实高度，新的那份按它占位，滚动位置不跳；
// 2. 停在最下面时，最下面几条画出真实高度以后对话变高，再贴到底一次；用户自己滚、按键、点了对话，就不再替他贴。
const msgHeights=new Map();let pinBottom=false;
const aiSeen=new Map();   // 每个项目上次点开「AI 之间的对话」时有几句
const msgKey=m=>m.id||(m.time+'|'+m.seat+'|'+m.text);
// 3. 刚来的一条长回话（比对话框还高，比如带成片卡的交付）：贴住它的开头，不贴底。成片卡的播放器读到尺寸以后变高，原来会把上面的提醒文字顶出去
//    （播放器变高时提醒不能被顶走）
let pinTop=null;
function toPinned(){const c=$('chat');if(!pinTop||!pinTop.isConnected||pinTop.offsetHeight<=c.clientHeight-40)return false;c.scrollTop+=pinTop.getBoundingClientRect().top-c.getBoundingClientRect().top-8;return true;}
new ResizeObserver(()=>{if(pinTop&&toPinned())return;if(pinBottom)toBottom();}).observe($('messages'));
for(const t of ['wheel','keydown','pointerdown','touchstart'])$('chat').addEventListener(t,()=>{pinBottom=false;pinTop=null;},{passive:true});
// 贴不贴底跟着对话停在哪：不管怎么翻上去的（滚轮、拖滚动条、程序里改位置）都不再贴，图晚到、变高时不把它拽到底；
// 翻回最底下又贴上，说话框那一块变高、出错条出来以后，「在等」那一行的停照样露在最底下。
$('chat').addEventListener('scroll',()=>{pinBottom=nearBottom();},{passive:true});
// 对话里只有人说的话。干活记录（读写文件、跑命令）不插进对话，点右边成员或消息头像看。
function drawChat(keepScroll,force){
  if(!snapshot)return;
  let notice='';const p=snapshot.process;
  // 系统提示只放两种：窗口停过后台，或者某位停着、上一件活没好好结束（核心 seatStates 的 last）。其余都在对话里。
  // 桥接给的 process.why 是给开发看的原话（会带「核心」这类词），页面按 status 换成自己的话。
  const RESUME_WORDS='接着做刚才没做完的那件活，从停下的地方继续。';
  const STOPPED={stopped:'窗口关闭时停下了这件活。发一条消息，就会接着做。',interrupted:'软件上次意外退出，这件活停在了半路。发一条消息，就会接着做。',crashed:'软件出错停了，这件活停在了半路。发一条消息，就会接着做。'};
  const BAD={unfinished:1,quota:1,blocked:1,broken:1};let resumable='',told=false;
  // 没好好结束的每一位都看：对话里还没说过的都说出来，Viola在前；「接着做」给第一位
  const ended=seatStates().filter(s=>s.code==='idle'&&s.last&&BAD[s.last.code]),untold=mine.some(x=>x.folder===snapshot.folder)?[]:Chat.untoldEnds(items,seatStates());const bad=untold[0]||ended.find(s=>s.seat==='viola')||ended[0];
  // 能接着干的：断了、干活超时（核心说再对它说一句，它会接着做，之前对它说过的话不会丢）。
  // 断了有几种（核心 events.py 的 ENDING）：软件或窗口意外停了它、活停在半路（crashed）用 resume 接着跑；AI 服务报错（channel）、AI 空回（empty）、gate_fault
  // 核心的 resume 接不了（它只接停在半路的活，马上回「没有停在半路的活」），和超时一样替你对它说一句「接着做」（原来断了一律走 resume，按钮一直灰着写「正在接着做…」）。
  // 用户自己停掉的、撞额度、被拦不算：那几种接着干也不会好，答复里有核心写的原因。办法只在这一行提示里一个按钮。
  resumable=bad?(bad.last.code==='broken'?(bad.last.status==='crashed'?'resume':'ask'):bad.last.status==='timeout'?'ask':''):'';
  // 断了以后给它换过模型（比如登录过期换成别家再点「接着做」）：旧会话接不上新模型，改成替你说一句「接着做」，新模型马上开工
  if(bad&&TeamUI.Team.switched(snapshot.folder,bad.seat))resumable='ask';
  if(bad)told=!untold.includes(bad);
  const endLines=untold.map(s=>(names.get(s.seat)||'')+'的任务'+s.last.text+'：'+Chat.tidy(s.last.why,names));
  if(p&&STOPPED[p.status])endLines.unshift(resumable?STOPPED[p.status].replace('发一条消息，就会接着做。','点「接着做」从停下的地方继续。'):STOPPED[p.status]);
  notice=endLines.join('\n');
  // 核心记下的那一条要同一句、同一个收件人才算
  mine=mine.filter(x=>x.folder!==snapshot.folder||!convo.events.slice(x.after).some(e=>Chat.sameSend(e,x.text,x.seat)));   // 别的项目的没递到、发送中留着，切回去还在
  const ours=mine.filter(x=>x.folder===snapshot.folder);
  // 「发送中」超过 1 秒才写（像微信，平时一闪就没）；没递到、还没确认收到照写
  const mineLabel=x=>x.failed?'没递到':unsureFor(x)?'未确认送达':Date.now()-(x.at||0)>=SENDING_SAY_MS?'发送中':'';
  const plan=Chat.faces(items,seatStates(),window.XR).msgs;
  const last=items[items.length-1];const key=JSON.stringify([ours.map(x=>x.text+'|'+mineLabel(x)),snapshot.folder,convo.namesKey,items.length,last&&(last.id||last.time+last.text),questions().map(q=>q.id+q.text),plan.map(f=>f.state),notice,resumable,showAll,showAi]);
  if(!force&&key===chatKey){controls();return;}chatKey=key;
  const lastKey=last?msgKey(last):'',fresh=Chat.newReply(drawnLast,last,snapshot.folder===drawnFolder);drawnLast=lastKey;drawnFolder=snapshot.folder;
  const c=$('chat'),waited=!$('typing').classList.contains('hidden'),stick=!keepScroll&&(nearBottom()||fresh&&c.scrollHeight-c.scrollTop-c.clientHeight<600);const top=c.scrollTop;void waited;   // 往上翻着看早先的话时，回话来了不拽到底（原来 AI 在干活就拽）
  // 默认显示 audience 是 owner 的；team 的收起，点顶上按钮才插回来；核心没标的照常显示，不替它归类。
  const shown=[],side=[];for(let i=0;i<items.length;i++){const it=items[i];if(it.type!=='msg')continue;const to=Chat.toOwner(it);if(to===false)side.push(it);if(to!==false||showAi)shown.push(i);}
  // 按钮直接写点了会出来什么：谁和谁之间、几句话。
  // 「AI 之间的对话」写上一共几句；上次点开以后又多了的，右上角一个小点（审片员交出结论以后，不用猜去哪看）
  const t=$('ai-toggle');t.classList.toggle('hidden',!side.length);t.setAttribute('aria-pressed',String(showAi));t.textContent=Chat.sideLabel(side,names,showAi)+(side.length?' · '+side.length+' 句':'');
  {const seen=aiSeen.get(snapshot.folder);if(seen==null)aiSeen.set(snapshot.folder,side.length);const fresh=side.length-(aiSeen.get(snapshot.folder)||0);t.classList.toggle('has-new',fresh>0);t.title=fresh>0?'成员之间又说了 '+fresh+' 句，点开在另一个窗口看':'成员之间说的话，点开在另一个窗口看';t._sideN=side.length;}
  t.title=showAi?'收起 AI 之间的对话':'在新窗口看'+Chat.sideWho(side,names)+'之间的对话';
  const from=showAll?0:Math.max(0,shown.length-SHOW);$('older').classList.toggle('hidden',from===0);
  if(msgHeights.size>20000)msgHeights.clear();for(const e of $('messages').children)if(e._k)msgHeights.set(e._k,Math.max(20,e.offsetHeight-16));   // 去掉上下 8 像素内边距；搬走能重用的那些以前先记
  const reuse=JSON.stringify([snapshot.folder,convo.namesKey]);if(reuse!==msgNodesKey){msgNodes=new Map();msgNodesKey=reuse;}
  chatRounds=new Map((CheckUI.rounds(items)||[]).map(r=>[r.id,r]));
  const list=[],kept=new Map();for(let j=from;j<shown.length;j++){const i=shown[j],eager=j>=shown.length-8,sig=msgSig(items[i],plan[i],eager);
    let node=msgNodes.get(sig);if(!node||kept.has(sig)||node.querySelector('iframe')||node.querySelector('.fref-cant')||node.querySelector('.fref-stale'))node=message(items[i],plan[i],eager);if(!kept.has(sig))kept.set(sig,node);list.push(node);}
  // 带交互视图（iframe）的照旧重建：搬出文档再放回去它会重新加载，重建时 ui4a.replace 会把它原样挪过去。
  // 里面有图、视频没读出来的（files-panel.js 的 cant 收起来、写着放不了）也重建：原来每来一句话整段重建时会再读一次，AI 刚写完、刚导出完的文件这样就自己好了。
  // 名字里带」的引用画错了地方的（fref-stale，桥接说的和先猜的不一样，见 files-panel.js 的 refsIn）也重建，重建时照桥接说的画
  msgNodes=kept;
  for(const x of ours){const b=message({type:'msg',audience:'owner',seat:'owner',time:'',how:x.to&&x.to!=='viola'?'ask':'say',to:x.to?{seat:x.to,name:names.get(x.to)||''}:null,files:[],text:x.text},{state:'',still:true});b.classList.add('sending');b.classList.toggle('failed',!!x.failed);
    const lab=mineLabel(x);if(lab)b.querySelector('.mh').append(el('span','tm',lab));
    if(x.failed){const back=el('button','btn sm','放回输入框');back.type='button';back.title='把这句放回下面的输入框，框里已经有的字留在后面';
      back.onclick=()=>{const now=$('prompt').value;$('prompt').value=now.trim()?x.text+' '+now:x.text;if(x.to)setTalk(x.to,x.folder,x.toName);replyTo=x.q==null||now.trim()&&replyTo!==x.q?null:x.q;mine.splice(mine.indexOf(x),1);drawChat(true,true);controls();$('prompt').focus();};b.querySelector('.bubble').append(back);}
    list.push(b);}
  placeMessages($('messages'),list);FilesPanel.mark($('messages'));syncJumps();
  // 断在半路的活可以接着干：按钮只放在这一行提示里。
  $('notice').textContent=notice;$('notice').classList.toggle('hidden',!notice&&!resumable);
  if(resumable){const who=names.get(bad.seat)||'',how=resumable;const b=el('button','btn sm resume',told?'让'+who+'接着做':'接着做');
    b.title=how==='ask'?'替你跟'+who+'说「接着做」，它从停下的地方继续':'让'+who+'从停下的地方接着做，做完的不会重做';
    // 点了马上有回应：按钮写「正在接着做…」，它头像旁出三个点（TeamUI.Waiting.sent），不让人对着没动静的界面干等
    // 没做成（机器忙超时、核心说没递到）：按钮放回能按，出错条说原因；这不是后台断了，不挡发送键（原来按钮一直灰着写「正在接着做…」）
    const label=b.textContent,undo=why=>{TeamUI.Waiting.clear();b.disabled=false;b.textContent=label;chatKey='';errorNote(why);};
    const viaAsk=async folder=>{const r=await creator.ask(RESUME_WORDS,bad.seat,folder);if(r&&NOT_SENT[r.status]){undo(Error('没让'+who+'接着做。'+Chat.tidy(String(r.why||''),names)));return false;}TeamUI.Team.switched(folder,bad.seat,true);return true;};
    // resume 交出去了，核心却没接上（它回「没有停在半路的活」，或者后台这条命令跑完了、这位还停着、上一件还是那件）：改成替你说一句「接着做」，不让按钮一直灰着没动静
    const job=bad.last.job,status=bad.last.status,stuck=()=>{const s=seatStates().find(x=>x.seat===bad.seat);return !!s&&s.code==='idle'&&!!s.last&&s.last.job===job&&s.last.status===status;};
    const drawn=++resumeDrawn,watch=folder=>{const t0=Date.now();let over=false;const id=setInterval(async()=>{if(over)return;if(drawn!==resumeDrawn||!snapshot||snapshot.folder!==folder||Date.now()-t0>120000){over=true;clearInterval(id);return;}
      if(snapshot.busy||Date.now()-t0<3000||!stuck())return;over=true;clearInterval(id);try{if(await viaAsk(folder))await refresh(true);}catch(e){undo(e);}},1000);};
    b.onclick=async()=>{b.disabled=true;b.textContent='正在接着做…';TeamUI.Waiting.sent(bad.seat);const folder=snapshot.folder;
      try{if(how==='ask'){if(!await viaAsk(folder))return;}else{const r=await creator.resume();if(r&&r.status==='noted'){if(!await viaAsk(folder))return;}else watch(folder);}await refresh(true);}catch(e){undo(e);}};$('notice').append(' ',b);}
  const empty=!shown.length&&!notice&&!ours.length;$('empty').classList.toggle('hidden',!empty);
  if(empty)drawStart();$('add-media').classList.remove('hidden');   // 右边「文件」下面的「添加素材」从空项目起一直在，中间那个是第一次的大按钮
  pinTop=null;if(stick&&fresh){const boxes=$('messages').querySelectorAll('.msg');const lb=boxes[boxes.length-1];if(lb&&!lb.classList.contains('mine'))pinTop=lb;}
  pinBottom=stick;if(stick){if(!toPinned())toBottom();requestAnimationFrame(()=>{if(pinTop&&toPinned())return;if(pinBottom)toBottom();});}else $('chat').scrollTop=top;
  controls();
}
let drawnLast='',drawnFolder=null,resumeDrawn=0;   // resumeDrawn：「接着做」按钮画了第几次（对话重画、按钮换了新的，旧按钮的 watch 就不再管）
// 空项目的第一屏：一句话说先做什么，一个「添加素材」（原来叫添加视频，文稿看不见），两句点了就放进说话框的例子
const EXAMPLES=['帮我剪一个 30 秒左右的精华','给这个视频加上字幕'];
// 素材加进来以后这一屏换成「已经加了几段录音、几份文稿」和照素材说的例子（files/start.js）；没载入它时照旧
const putExample=t=>{const p=$('prompt');p.value=t;p.focus();p.dispatchEvent(new Event('input',{bubbles:true}));};
function fillRequest(text){
  const draft=$('prompt').value;
  if(!draft.trim()){replyTo=null;setTalk(null);}
  putExample(draft.trim()?draft+'\n'+text:text);
}
// 白模预演成员先不能用（core/for_model/先收起.json）：空页不出这个例子，放开时改成 true
const SCENE_EXAMPLE=false;
function addSceneExample(host){
  const examples=host.querySelector('.start-ex');
  if(!examples||examples.querySelector('.start-scene'))return;
  const scene=el('button','start-chip start-scene',projectCopy.scene);
  scene.type='button';scene.onclick=()=>fillRequest(projectCopy.sceneTask);
  examples.append(scene);
  host.append(el('div','start-tip scene-tip',projectCopy.sceneHint));
}
function drawStart(){const host=$('empty');
  if(!host._sceneObserver&&typeof MutationObserver==='function'){
    host._sceneObserver=new MutationObserver(()=>{if(SCENE_EXAMPLE)addSceneExample(host);});
    host._sceneObserver.observe(host,{childList:true});
  }
  if(window.FilesStart){FilesStart.draw(host,{api:creator,folder:()=>snapshot?.folder||null,pick:()=>Drop.pick(),put:fillRequest});if(SCENE_EXAMPLE)addSceneExample(host);return;}if(host.dataset.drawn==='1')return;host.dataset.drawn='1';host.replaceChildren();
  const add=el('button','btn accent','添加素材');add.type='button';add.id='start-add';add.onclick=()=>Drop.pick();
  const ex=el('div','start-ex');for(const t of EXAMPLES){const b=el('button','start-chip',t);b.type='button';b.onclick=()=>fillRequest(t);ex.append(b);}
  host.append(el('div','start-h','在下面说想怎么做。还没放素材的话，先点「添加素材」'),add,el('div','start-tip','录音、视频、图片、文稿、字幕都能加，可以一次选好几份，也可以直接拖进这个窗口'),ex);if(SCENE_EXAMPLE)addSceneExample(host);}
function drawMembers(){
  const key=snapshot.folder+'|'+convo.namesKey+'|'+seatStates().map(s=>s.seat+':'+s.base+':'+s.model+':'+(s.temp?'1':'0')+':'+(Boolean(s.read_only)?'1':'0')).join('\n');
  if(key!==memberKey){memberKey=key;}   // 工牌墙自己按内容比对着只改变了的那几张；这里的 key 只记「换了项目、换了称呼、换了席位」
  syncBadgeWall();
  // 资源管理器：files-panel.js，点文件放进说话框（@「路径」，指过去不复制），展开过的文件夹变了自己重列。
  FilesPanel.update(snapshot);
  drawLog();
}
// 右边栏换成某位 AI 的干活记录：上面是它和它现在在干什么，下面按时间列它做过的每一步。
function openLog(seat){GenUI.About.hide();logSeat=seat;logKey='';logCard=null;drawLog();if(modelMode)drawModelCard();$('log-back').focus();window.CreatorFeatureHelp?.visit('members');}
function closeLog(){logSeat=null;drawLog();}
function drawLogTools(){const host=$('log-tools'),s=seatStates().find(x=>x.seat===logSeat);const key=logSeat+'|'+(s?s.base+'|'+s.model+'|'+TeamUI.Team.name(s):'');const shown=key+'|'+Boolean(s&&s.read_only);if(host.dataset.key===shown)return;host.dataset.key=shown;host.replaceChildren();if(!s)return;
  const row=el('div','lt-row');row.append(el('span','lt-k','用的模型'),el('b','lt-model',TeamUI.Team.name(s)||'还没读到'));if(s.read_only===true)row.append(el('span','temp-pill ro-pill','只读'));const ch=el('button','side-link','换模型');ch.type='button';ch.onclick=()=>TeamUI.Team.change(logSeat);row.append(ch);host.append(row);
  if(logSeat!=='viola'){const rm=el('button','side-link lt-remove','移除成员');rm.type='button';rm.onclick=()=>TeamUI.Team.remove(logSeat);host.append(rm);}}
function drawLog(){
  $('side-members').classList.toggle('hidden',!!logSeat||GenUI.About.open());$('side-log').classList.toggle('hidden',!logSeat);
  if(!logSeat||!snapshot)return;
  drawLogTools();
  const f=Chat.faces([],seatStates(),window.XR).members.get(logSeat)||{state:'',still:true,line:''};
  // 让它停下：只在打开这位、它手上有活时出现。取消交给核心，结局在下一次状态里看。

  if(!logCard||logCard.card.getAttribute('name')!==logSeat){logCard=face(logSeat,f);$('log-face').replaceChildren(logCard);}else setFace(logCard,f);
  const stNow=seatStates().find(x=>x.seat===logSeat);
  $('log-name').textContent=names.get(logSeat)||'';
  $('log-temp').classList.toggle('hidden',!(stNow&&stNow.temp===true));   // 受控临时工位
  // 手上有活（在干、或者在等别的成员）时，上面那一行和对话里三个点旁边写的一样，带这件事做了多久（等帮手时干活记录一行不动，看不出卡没卡住）
  const busyNow=stNow&&(ACTIVE[stNow.code]||stNow.code==='waiting'&&!(stNow.waiting_on||[]).includes('owner'));
  $('log-line').textContent=busyNow?doingOf(logSeat,Date.now()/1000):f.line?Chat.tidy(f.line,names):'';
  const quota=Chat.quotaHint(stNow);if($('log-quota').textContent!==quota)$('log-quota').textContent=quota;   // 撞额度停着：重置说法和恢复办法
  const rows=[];for(const it of items)if(it.type==='work')for(const r of it.rows)if(r.seat===logSeat)rows.push(r);
  const last=rows[rows.length-1];const key=logSeat+'|'+convo.namesKey+'|'+rows.length+'|'+(last?last.time+last.text:'')+'|'+quota;if(key===logKey)return;
  const box=$('log-rows');const stick=!logKey||box.scrollTop+box.clientHeight>=box.scrollHeight-30;logKey=key;
  const drawRow=r=>{const line=el('div','lr'),t=el('span','',r.text);line.title=r.time+'  '+r.text;line.append(el('span','tm',r.time),t);PreviewUI.links(t);return line;};   // 记录里写到的项目里的文件也能点
  if(rows.length<=LOG_DIRECT){box.win=null;box.classList.remove('windowed');box.replaceChildren(...rows.map(drawRow));}
  else if(box.win)box.win.setRows(rows);
  else{box.classList.add('windowed');box.win=new CreatorTimeline.RowWindow(box,rows,r=>{const line=drawRow(r);line.classList.add('abs');return line;});}
  $('log-note').textContent=rows.length?'':(names.get(logSeat)||'')+'还没有干活记录。';
  if(stick){box.scrollTop=box.scrollHeight;box.win?.render();}
}
function drawSnapshot(value){
  if(snapshot?.folder!==value.folder&&CutPage.forget(value.folder)===false)throw Error('没存上');
  // 换项目（projects-nav.js）：记下要离开的这个项目页上的样子（框里写了一半的话、只对谁说、回复哪条、看到哪里），切回来时放回去
  const leaving=snapshot&&snapshot.folder!==value.folder?snapshot.folder:null;
  // 点了这个项目以后、它打开之前打的字：不算旧项目的草稿，跟着来这个项目
  const sw=leaving&&switching&&(switching.folder===value.folder||switching.picked)?switching:null,typed=$('prompt').value;   // picked：从「打开文件夹」来的，打开好的文件夹写法可能和选的不一样（大小写、斜杠）
  const takeNew=sw&&(sw.rewritten||typed.startsWith(sw.draft));
  const carried=takeNew?(sw.rewritten?typed:typed.slice(sw.draft.length).trim()):'';
  if(leaving)CreatorNav.keep(leaving,{draft:takeNew?sw.draft:typed,talk:talkTo?[talkTo,talkFolder,talkName]:null,reply:replyTo,pick:replyPick,dismissed,showAi,showAll,...($('chat').clientHeight?{scroll:$('chat').scrollTop,atEnd:nearBottom()}:chatStash&&chatStash.folder===leaving?chatStash:{atEnd:true})});
  // 换项目时工牌墙的齿轮弹窗也关掉（原来开着，点保存改到新项目里同一个席位）
  if(snapshot?.folder!==value.folder&&badgeWallCtrl&&badgeWallCtrl.close)badgeWallCtrl.close();
  if(snapshot?.folder!==value.folder)window.LiteMembers?.close?.();   // 点工牌弹出的成员面板也一样
  // 拖文件那一条跟着项目走（drop.js 的 forget）；别家工具配置的黄条是上一个项目的，也收起
  if(snapshot?.folder!==value.folder){resetChatCopy();Drop.forget(value.folder);document.querySelector('.mcp-banner')?.remove();PreviewUI.forget();if(currentPage==='cut')page('project');Previs.forget(value.folder);if(currentPage==='previs')page('project');PostUI.forget(value.folder);if(currentPage==='post')page('project');TimerUI.forget(value.folder);if(currentPage==='timer')page('project');GenUI.About.hide();TeamUI.Team.forget(value.folder);ReviewUI.forget(value.folder);if(currentPage==='review')page('project');CheckUI.forget();if(currentPage==='check')page('project');replyTo=null;dismissed=new Set();showAll=false;showAi=false;logSeat=null;logKey='';$('log-rows').replaceChildren();$('log-rows').win=null;$('log-rows').classList.remove('windowed');}
  // 小人按项目席位顺序固定每位的颜色和头顶配件
  window.XR_SEATS=value.seats||[];
  snapshot=value;if(answered.size){const open=new Set((value.for_owner||[]).map(q=>value.folder+'|'+q.id));for(const k of [...answered])if(k.startsWith(value.folder+'|')&&!open.has(k))answered.delete(k);}canvasUi.setProject(value.folder);names=Chat.people(value.seats,value.names);if(creator.showing)creator.showing(value.folder);
  const namesKey=JSON.stringify([...names]),order=(a,b)=>(a.t-b.t)||((a.seq||0)-(b.seq||0))||(a.id<b.id?-1:a.id>b.id?1:0);
  const lang=Chat.setUserLang(Chat.userLangOf(value.eventsNew,Array.isArray(value.events)?value.events:convo.events));   // 用户说中文时「干活经过」不摆 AI 的英文旁白（chat.js foreignAside）
  if(Array.isArray(value.events)){convo={id:value.historyId||null,events:value.events.slice(),base:null,namesKey};}
  else if(value.eventsFrom!==undefined&&value.eventsFrom!==convo.events.length){convo.id=null;}  // 条数对不上：下次取全部，不接错
  else if(value.eventsNew&&value.eventsNew.length){const fresh=value.eventsNew,last=convo.events[convo.events.length-1];
    convo.events.push(...fresh);
    // 新来的比已有的最后一条还早（很少见）：重新排一次再从头建；否则接在后面。
    if(last&&order(fresh[0],last)<0){convo.events.sort(order);convo.base=null;}else if(convo.base)Chat.extend(convo.base,Chat.parse(fresh,names));}
  if(namesKey!==convo.namesKey){convo.namesKey=namesKey;convo.base=null;}
  if((convo.lang||'')!==lang){convo.lang=lang;convo.base=null;}
  if(!convo.base)convo.base=Chat.extend(Chat.start(),Chat.parse(convo.events.length||!value.timeline?convo.events:value.timeline,names));
  snapshot.events=convo.events;items=Chat.mark(convo.base,questions(),names);
  CheckUI.entry($('check-btn'),items);if(currentPage==='check')CheckUI.draw();   // 检查模板工坊在的这一版：入口一直按得到（CheckUI.entry 里判断）
  $('project-name').textContent=value.name;$('project-name').title=value.folder;
  // 顶上原来的「只在本项目里干活」徽章删了（读起来像软件保证 AI 不出项目文件夹，其实核心只事后记下，回话下面又会说碰过外面，两句打架）
  if(leaving){const k=CreatorNav.take(value.folder);$('prompt').value=k&&k.draft?(carried?k.draft+' '+carried:k.draft):carried;setTalk(...(k&&k.talk?k.talk:[null]));
    replyPick=null;if(k){replyTo=k.reply;replyPick=k.pick;dismissed=k.dismissed;showAi=k.showAi;showAll=k.showAll;}if(carried)replyTo=null;backScroll=k&&!k.atEnd?k.scroll:null;}
  drawChat(false);TeamUI.Waiting.draw();drawMembers();drawStops();controls();drawPlan();drawGoal();drawNav();if(modelMode&&(logSeat||!(snapshot.seats||[]).length))drawModelCard();
  if(leaving)drawNav();
}
// 每次取快照的耗时记在 window.lastRefresh（验收量空闲开销用）：wait 是等桥接回话加传过来的时间，draw 是页面处理的时间。
async function refresh(force=false){if(!snapshot||polling)return;polling=true;try{const t0=performance.now();const next=await creator.snapshot(force,convo.id&&snapshot.historyId===convo.id?{history:convo.id,count:convo.events.length}:null);const t1=performance.now();// 回来的是整份历史、而页面手上的不是这一份（换过项目、桥接重启、条数对不上要重来）：不管 revision，直接用。
    // 问的时候开着的是别的项目（问完以前切走了）：这份是那个项目的，不画（几个项目同时开着、切换时常碰上）
    if(next.folder!==snapshot.folder)return;
    if(next.revision!==snapshot.revision||(Array.isArray(next.events)&&next.historyId!==convo.id)){pollLively=Date.now();drawSnapshot(next);}if(!next.stale&&sendBlocked){flow('readOk');controls();}slow(next.stale);window.lastRefresh={wait:t1-t0,draw:performance.now()-t1};}
  // 刷新出的错（每秒那次、发完话和改完成员后那次都一样，读的是同一样东西）：先如实显示，下一次读到了就自己恢复，不要用户点重试。
  catch(e){flow('readFailed');drawFail(e);}finally{polling=false;}}
function show(value){clearError();drawSnapshot(value);featurePage('project');}
async function selected(value){show(value);recents=await creator.recents();drawRecents();}
// 连点几个项目：只认最后点的那一次，先点的晚回来不画、不报错（主进程那边同样只认最后一次，见 main.cjs 的 open）；opens 记在文件开头
async function opened(job){const my=++opens;try{const v=await job;if(v&&snapshot&&v.folder!==snapshot.folder)await CutPage.flush?.();return my===opens?v:null;}catch(e){if(my===opens)throw e;return null;}}
function newProject(){TeamUI.NewProject.open();}
// 建好了：进项目页。默认成员没排上（setupError）这里不说：第一次发话时桥接会再排，再排也不成才走出错条（STEP_PROJECT）。
async function newProjectOpened(value){++opens;await selected(value);$('prompt').focus();}
// 从「打开文件夹」换项目（原来只修了点最近项目那条路）：选好文件夹、框关掉以后主进程先说要打开哪个（creator:opening），
// 到打开好以前和点最近项目一样，发送键灰着、标题写正在打开，这期间打的字跟着去新项目；没打开成或者取消了，放回原样
function opening(folder){if(!folder||!snapshot||sameFolder(snapshot.folder,folder)||currentPage==='home')return;switching={folder,draft:$('prompt').value,picked:true};
  const p=recents.find(x=>sameFolder(x.folder,folder));$('project-name').textContent='正在打开「'+(p?projectName(p):String(folder).split(/[\\/]/).filter(Boolean).pop()||shortFolder(folder))+'」…';controls();}
if(creator.onOpening)creator.onOpening(opening);
async function selectFolder(){
  const picked=await creator.selectProject();
  return picked?.folderChoice?CreatorOnboard.folderChoice(picked.folderChoice):picked;
}
function sourceNotice(value){
  const result=value.sourceNotice;if(!result)return;
  if(result.problem)errorNote(Error(result.notice));
  else if(window.CreatorTour)CreatorTour.hint(result.notice);
}
async function openFolder(){
  try{
    const value=await opened(selectFolder());if(!value)return false;
    await selected(value);sourceNotice(value);return true;
  }finally{
    if(switching&&switching.picked){switching=null;if(snapshot)$('project-name').textContent=snapshot.name;controls();}
  }
}
async function choose(){try{await openFolder();}catch(e){fail(e);}}
// 最近项目的文件夹不在了（main.cjs、interface_bridge.py 的 GONE_FOLDER 那句开头）：不挂后台出错条，问要不要从列表里去掉
const FOLDER_GONE='找不到这个文件夹了';
function askForget(folder){const p=recents.find(x=>x.folder===folder),name=p?projectName(p):shortFolder(folder);
  TeamUI.sheet('找不到「'+name+'」了',['这个项目的文件夹可能被改名、挪走或删掉了。挪回原来的地方就能接着用。','从列表里去掉以后，首页和左栏不再显示它。'],
    {text:'从列表里去掉',run:async()=>{recents=await creator.forgetRecent(folder);if(homeFolder===folder)homeFolder=null;drawRecents();}},'留着');}
async function openRecent(folder){
  if(snapshot&&snapshot.folder!==folder&&currentPage!=='home'){const p=recents.find(x=>x.folder===folder);switching={folder,draft:$('prompt').value};$('project-name').textContent='正在打开「'+(p?projectName(p):shortFolder(folder))+'」…';controls();}
  try{const value=await opened(creator.openRecent(folder));if(value)await selected(value);}catch(e){if(plainError(e).startsWith(FOLDER_GONE))askForget(folder);else fail(e);}
  finally{if(switching&&switching.folder===folder){switching=null;if(snapshot&&snapshot.folder!==folder)$('project-name').textContent=snapshot.name;controls();}}}
$('composer').onsubmit=e=>{e.preventDefault();submitComposer();};
let noAiNote=null,connectDraft=null,basesReload=null,focusBasesAt=0;
function noAiNow(seat){
  const info=TeamUI.Team.info?TeamUI.Team.info():null;
  if(!info||!info.ready)return false;
  const s=seatStates().find(x=>x.seat===(seat||'viola'));
  return Chat.noAiBases(TeamUI.Team.raw?TeamUI.Team.raw():[],s&&s.base);
}
async function checkNoAiBeforeSend(seat,recheck,until=Date.now()+3000){
  const loadedAt=TeamUI.Team.loadedAt?TeamUI.Team.loadedAt():0;
  const stale=loadedAt>0&&Date.now()-loadedAt>=10000;
  const wait=async p=>{
    let timer;
    try{await Promise.race([Promise.resolve(p).catch(()=>{}),new Promise(r=>{timer=setTimeout(r,Math.max(0,until-Date.now()));})]);}
    finally{clearTimeout(timer);}
  };
  if(basesReload&&Date.now()<until)await wait(basesReload);
  const ready=!!(TeamUI.Team.info&&TeamUI.Team.info().ready);
  if(Date.now()<until){
    if(!ready)await wait(TeamUI.Team.load(false,false));
    else if(recheck||(noAiNow(seat)&&stale))await wait(TeamUI.Team.load(true,true));
  }
  return noAiNow(seat);
}
window.addEventListener('focus',()=>{
  if(noAiNow('viola')&&Date.now()-focusBasesAt>3000){focusBasesAt=Date.now();basesReload=TeamUI.Team.load(true,true).then(()=>{drawOnboard();if(snapshot)drawChat(true,true);controls();}).catch(()=>{});}
});
function lastOwnerText(){
  for(let i=items.length-1;i>=0;i--){const m=items[i];if(m&&m.type==='msg'&&m.seat==='owner'&&String(m.text||'').trim())return String(m.text).trim();}
  return '';
}
function openConnectAi(savedText){
  const box=currentPage==='home'?$('home-prompt'):$('prompt');
  const folder=currentPage==='home'?(homeTarget()?.folder||null):(snapshot?.folder||null);
  connectDraft={page:currentPage,folder,text:String(savedText||(box&&box.value)||'').trim(),fromNoAi:true};
  if(guideReady()){CreatorOnboard.open({from:currentPage==='project'?'project':'home'});return;}
  $('nav-settings').click();
}
function drawNoAiNote(box,on){
  if(!box)return;
  if(!on){box.classList.remove('noai','bad');box.classList.add('hidden');box.replaceChildren();return;}
  if(box.classList.contains('noai')&&!box.classList.contains('hidden'))return;
  const w=Chat.NO_AI_WORDS;
  box.classList.remove('hidden','bad');box.classList.add('noai');
  const txt=el('span','noai-text',w.title+' '+w.hint),b=el('button','btn sm accent',w.btn);
  b.type='button';b.dataset.act='connect-ai';
  b.onclick=()=>openConnectAi(box.id==='home-note'?$('home-prompt').value:$('prompt').value);
  box.replaceChildren(txt,b);
}
// 发出说话框里的话：项目页按发送、首页发话都走这里。
// 看片页发记的条目也走这里（given 是拼好的那段话）：一律发给Viola、不当成回复谁，说话框里写了一半的字不动。回 {ok, unconfirmed, why} 给看片页。
// shown：按钮替你发的长请求在对话里只显示这一句短话，AI 照样收到整段（核心 ask 的 --shown；交付检查页「让Viola写完这条检查」用）
async function submitComposer(given,stay,shown,opening){const own=typeof given==='string',text=own?given:$('prompt').value;
  if(!own&&Drop.busy())return;
  if(switching)return own?{ok:false,why:'正在打开项目，请等打开后再发。'}:undefined;
  if(!snapshot||answeringHere()||!text.trim())return own?{ok:false,why:answeringHere()?'上一句还在发，等它发完再发。':'没有打开的项目。'}:undefined;
  if(!own&&talkTo&&!talkLive())return;   // 只对它说的那位不在这个项目里了：标签上写着，点 × 才改发给Viola
  const replying=own?null:replyTo,toSeat=own?null:talkTo,how0=Chat.route(replying,questions(),toSeat);
  // 看 AI 接好没有的工夫，用户自己点了 ×，或者另选了一条：这句当普通的话。只是框里换了新草稿，还照按下发送时写着的那一条回答
  const dropped=()=>!own&&how0.method==='answer'&&(dismissed.has(replying)||replyTo!==null&&replyTo!==replying);
  if(!own){
    const checkFolder=snapshot.folder;
    answering.add(checkFolder);controls();
    const until=opening&&opening.folder===checkFolder&&opening.seat===how0.to?opening.until:undefined;
    const blocked=await checkNoAiBeforeSend(how0.to,!!(noAiNote&&noAiNote.page==='project'&&noAiNote.folder===checkFolder),until);
    answering.delete(checkFolder);
    if(switching||!snapshot||snapshot.folder!==checkFolder){controls();return;}
    if((toSeat&&!snapshot.seats.includes(toSeat))||(how0.method==='answer'&&!dropped()&&!questions().some(q=>q.id===replying&&q.sender===how0.to))){
      controls();fail(Error('收件人或问题已变，这句话没有发。请确认后再发送。'));return;
    }
    if(blocked){noAiNote={page:'project',folder:checkFolder};controls();return;}
    if(noAiNote&&noAiNote.page==='project'){noAiNote=null;}
  }
  homeHeld=null;answering.add(snapshot.folder);controls();
  const how=dropped()?Chat.route(null,questions(),toSeat):how0,target=how.to,unchanged=!own&&$('prompt').value===text;
  // 答的是哪一条：马上记成答过、放开对准，等的工夫用户新对准的问题不被后面清掉（原来 await 回来以后才清 replyTo，把新对准的也清了）
  const q1=how.method==='answer'?how.args('')[0]:null,answering1=q1!=null?snapshot.folder+'|'+q1:null;if(answering1){answered.add(answering1);if(replyTo===replying)replyTo=null;}
  const unanswer=()=>{if(answering1)answered.delete(answering1);};const toName=toSeat?memberLabel(toSeat):'';if(unchanged&&talkTo===toSeat)setTalk(null);TeamUI.Waiting.sent(target);lastSendAt=Date.now();lastSendFolder=snapshot.folder;sentTo.set(snapshot.folder+'|'+target,lastSendAt/1000);
  const folder=snapshot.folder;
  const mineId=own?0:++mineSeq;
  if(!own){mine.push({id:mineId,folder,text,to:toSeat,toName,q:q1,seat:target,after:convo.events.length,at:Date.now()});if(unchanged)$('prompt').value='';drawChat(false,true);setTimeout(()=>drawChat(true),SENDING_SAY_MS+50);}
  const giveBack=()=>{if(own)return '';const had=inBox(folder),n=giveBackMine(text,folder,toSeat,target,toName);if(!had)aimBack(folder,q1);drawChat(false,true);return n;};
  const here=()=>!!snapshot&&snapshot.folder===folder;
  try{clearError();notes=notes.filter(n=>n.folder!==folder||n.kind==='pending'||n.kind==='unsure');const after=convo.events.length;const words=own&&how.method==='ask'&&typeof shown==='string'&&shown.trim()?shown.trim():'';const sent=await creator[how.method](...how.args(text),folder,words?{shown:words}:how.to);const who=names.get(target)||'';
    // 核心说没递到（台子正好停了、被拒）：话留在框里，如实说没递到，不说已发。
    if(sent&&NOT_SENT[sent.status]){TeamUI.Waiting.clear();unanswer();const back=giveBack();const why=Chat.tidy(String(sent.why||''),names);notes.push({folder,seat:target,kind:'bad',said:own?'':text,text:'没递到'+who+'。'+why+(own&&!stay?'看片记的条目还在看片页里，没有标成已发。':own?'':back)});if(!own&&here())page('project');await refresh(true);return own?{ok:false,why:'没递到'+who+'。'+why}:undefined;}
    // 发给正忙的成员以后不再说它什么时候看到
    const busyNote=null;
    // 机器忙、核心还没回话：说「还没确认递到」，等对话里出现这句话再换成上面那句。
    // 一交就说不准（后台正常退出但没说递没递到）：照实说没法确认，一直留着，等对话里出现这句话再收
    const base={folder,seat:target,to:toSeat,toName,q:q1,mine:mineId,run:sent&&sent.run,said:words||text,who,after,then:busyNote};
    const note=sent&&sent.status==='pending'?{...base,kind:'pending',text:'还没确认'+who+'收到'}:sent&&(sent.status==='unconfirmed'||sent.status==='crashed')?Chat.unsure(base):busyNote;
    if(note)notes.push(note);
    if(here()&&!stay)page('project');await refresh(true);return own?{ok:true,unconfirmed:!!(sent&&(sent.status==='pending'||sent.status==='unconfirmed'||sent.status==='crashed'))}:undefined;}catch(error){TeamUI.Waiting.clear();unanswer();const back=giveBack();if(!here()){notes.push({folder,seat:target,kind:'bad',said:own?'':text,text:'没递到'+(names.get(target)||'')+'。'+plainError(error)+back});return own?{ok:false,why:plainError(error)}:undefined;}fail(error,!own&&$('prompt').value===text);return own?{ok:false,why:plainError(error)}:undefined;}finally{answering.delete(folder);controls();}}
$('reply-cancel').onclick=()=>{if(replyTo!==null)dismissed.add(replyTo);replyTo=null;controls();$('prompt').focus();};
$('to-cancel').onclick=()=>{setTalk(null);controls();$('prompt').focus();};
// 这个气泡说不准递没递到：认它自己那一条（mine 编号），重发同一句时新的那个照常标「发送中」
function unsureFor(x){return notes.some(n=>n.kind==='unsure'&&n.folder===x.folder&&(n.mine?n.mine===x.id:n.said===x.text&&(!n.seat||!x.seat||n.seat===x.seat)));}
// 补进来的更早的话放在上面，刚才看的那条留在原处（原来一下跳到整段对话的第一句）
// 复制整段时直接取项目对话，不展开旧消息，也不读右栏、工作日志或输入草稿。
function attachChatCopy(){
  const chat=$('chat'), words=Chat.copyWords, title=$('project-name');
  const all=el('button','ai-toggle chat-copy'), part=el('button','btn sm chat-selection',words.copySelection);
  const notice=el('span','chat-copy-notice');
  all.id='copy-chat'; part.id='copy-selection'; all.type=part.type='button';
  all.title=words.copyHint; all.setAttribute('aria-label',words.copyAll);
  all.innerHTML='<svg width="16" height="16" viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="6.5" y="6.5" width="10" height="11" rx="2"/><path d="M4.5 13.5a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2"/></svg>';
  all.append(el('span','',words.copyAll));
  notice.setAttribute('role','status'); part.hidden=true;
  title.after(all); all.after(part); part.after(notice);
  let timer,serial=0;
  function selected(){
    const sel=window.getSelection?.();
    if(!sel||sel.isCollapsed||!chat.contains(sel.anchorNode)||!chat.contains(sel.focusNode))return '';
    return sel.toString();
  }
  function showSelection(){
    part.hidden=!selected().trim();
  }
  function feedback(message){
    clearTimeout(timer);notice.textContent=message;
    timer=setTimeout(()=>{notice.textContent='';},3200);
  }
  async function copy(text,success){
    const id=++serial, folder=snapshot?.folder;
    if(!text.trim()){feedback(words.empty);return;}
    try{await navigator.clipboard.writeText(text);}
    catch{success=words.failed;}
    if(id===serial&&snapshot?.folder===folder)feedback(success);
  }
  all.onclick=()=>copy(Chat.transcript(items).text,words.copied);
  part.onmousedown=e=>e.preventDefault();
  part.onclick=()=>copy(selected(),words.selected);
  chat.addEventListener('mouseup',showSelection);
  chat.addEventListener('keyup',showSelection);
  document.addEventListener('selectionchange',()=>{
    if(!part.hidden&&!selected())part.hidden=true;
  });
  chat.addEventListener('contextmenu',e=>{
    if(selected().trim()){e.preventDefault();showSelection();}
  });
  return ()=>{serial++;clearTimeout(timer);notice.textContent='';part.hidden=true;};
}
const resetChatCopy=attachChatCopy();

$('older').onclick=()=>{const c=$('chat'),first=$('messages').children[0],k=first&&first._k,off=first?first.offsetTop-c.scrollTop:0;showAll=true;drawChat(true,true);
  const again=k&&[...$('messages').children].find(x=>x._k===k);if(again)c.scrollTop=again.offsetTop-off;};$('log-back').onclick=closeLog;
// AI 之间的话在单独的窗口里看，不再插进项目页。creatorPage.showAi 留给验收看插回来的样子。
$('ai-toggle').onclick=async()=>{{const t=$('ai-toggle');if(snapshot)aiSeen.set(snapshot.folder,t._sideN||0);t.classList.remove('has-new');}try{await creator.openAiTalk();}catch(e){fail(e);}};
// 让它停下：说话框上方，谁在干活、在等、或者刚交话还在开工（dots().starting），就有一个「让谁停下」，不用先点开成员。只在这一处。
function drawStops(){
  const start=TeamUI.Waiting.dots().starting;
  // 任何时候界面上只有一个停的按钮：在停的那几秒这里的按钮一直是「正在停…」、按不了；没停住时这一位的按钮让给上面那行的「再按一次停下」
  const phase=s=>TeamUI.Stop.phase(s.seat);
  // Viola的那个一直在最右边（挨着发送键）、别的成员往左排（不然新成员一来按钮挪了位置，照原位置点会停错人）
  const host=$('stops');const rows=snapshot?seatStates().filter(s=>(ACTIVE[s.code]||s.code==='waiting'||s.seat===start)&&phase(s)!=='failed').sort((a,b)=>(a.seat==='viola')-(b.seat==='viola')):[];
  const key=convo.namesKey+'|'+rows.map(s=>s.seat+':'+s.code+':'+phase(s)).join('|');if(host.dataset.key===key)return;host.dataset.key=key;
  host.replaceChildren();host.classList.toggle('hidden',!rows.length);
  for(const s of rows){const who=names.get(s.seat)||'';const b=el('button','btn sm stop','让'+TeamUI.sp(who)+'停下');b.type='button';b.dataset.seat=s.seat;
    b.title='点了它马上停，做到一半的东西留着；之后再跟它说话，它会接着做。';
    const going=phase(s)==='stopping'||phase(s)==='unsure';if(going){b.textContent='正在停…';b.disabled=true;}
    b.onclick=()=>{b.disabled=true;b.textContent='正在停…';TeamUI.Stop.run(s.seat,who);};host.append(b);}   // 按完怎么画由停的记录定（drawWaiting 画完会再叫这里）
}
// 首页的状态每次进来都重新问核心，停在首页时每 5 秒再问一次（概要 5 秒一份，不跟着多查）。
// 读不到只当读状态出错（原来走 fail，后面读到了红条也不收，叫人关窗口重开）：下一次读到了自己收起
async function reloadRecents(){try{recents=await creator.recents();}catch(e){flow('readFailed');drawFail(e);return;}if(pollFailed)slow(null);await loadRecentsSummary();drawRecents();}
$('nav-home').onclick=()=>{drawRecents();featurePage('home');reloadRecents();};
beatEvery(5000,()=>{if(currentPage==='home')reloadRecents();});$('nav-project').onclick=()=>{if(snapshot)featurePage('project');};
$('nav-settings').onclick=()=>{const back=currentPage;page('settings');CreatorSettings.open(back);window.CreatorFeatureHelp?.visit('settings');};
// 左栏的项目列表（projects-nav.js）：哪一页都看得到打开过的项目，点一下切过去；不在首页时每 4 秒问一次各项目的状态（首页本来每 5 秒问）
let backScroll=null,chatStash=null;
function drawNav(){const rail=$('rail-projects');if(!rail||!window.CreatorNav)return;rail.closest('.rail').classList.toggle('with-projects',recents.length>0);
  // 正开着的项目按眼前这份状态画（不然交付卡都出来了、成员都空闲，左栏项目角上还转着圈，因为项目列表四秒才读一次）
  const idleHere=snapshot&&seatStates().length>0&&!seatStates().some(s=>ACTIVE[s.code]);
  const list=idleHere?recents.map(r=>r.folder===snapshot.folder&&r.state&&r.state.project&&r.state.project.code==='working'?{...r,state:{...r.state,project:{...r.state.project,code:'idle'}}}:r):recents;
  CreatorNav.draw(rail,{recents:list,current:snapshot&&snapshot.folder,onProject:['project','review','check','post','timer','cut'].includes(currentPage),open:switchTo,add:railAdd});}
function switchTo(folder){if(snapshot&&snapshot.folder===folder){if(!['project','review','check','post','timer','cut'].includes(currentPage))page('project');return;}openRecent(folder);}
// 「+」：新建项目，或打开文件夹（和首页最后一张卡同样两件事）
// 收起只做一次（closeMenu）：菜单里的按钮有焦点，拿掉菜单的那一下浏览器同时发 focusout，下面的 focusout 又来收一次，原来第二次 remove 让第一次抛错，
// 点「新建项目」「打开文件夹」都什么也不出来（加 focusout 时带进来的）。点菜单项先收起再做，收起出了错也照样做
function railAdd(btn){let m=$('rail-menu');if(m){if(m.closeMenu)m.closeMenu();else m.remove();return;}m=el('div','flyout rp-menu');m.id='rail-menu';m.setAttribute('role','menu');
  let shut=false;const off=e=>{if(!m.contains(e.target)&&e.target!==btn)closeMenu();};
  const closeMenu=()=>{if(shut)return;shut=true;document.removeEventListener('mousedown',off,true);m.remove();};m.closeMenu=closeMenu;
  for(const [label,go,ic] of [['新建项目',newProject,'add_20_regular'],['打开文件夹',choose,'folder_open_20_regular']]){const b=el('button','menu-item');b.innerHTML=icon(ic);b.append(el('span','',label));b.type='button';b.setAttribute('role','menuitem');b.onclick=()=>{try{closeMenu();}finally{go();}};m.append(b);}
  const r=btn.getBoundingClientRect();m.style.left=(r.right+8)+'px';m.style.top=Math.max(8,r.top-8)+'px';document.body.append(m);m.querySelector('button').focus();
  document.addEventListener('mousedown',off,true);
  m.onkeydown=e=>{if(e.key==='Escape'){closeMenu();btn.focus();}};
  m.addEventListener('focusout',e=>{if(!m.contains(e.relatedTarget)&&e.relatedTarget!==btn)closeMenu();});}
beatEvery(4000,async()=>{if(currentPage==='home'||document.hidden)return;try{recents=await creator.recents();}catch(e){return;}drawNav();});
// 设置也能用 Ctrl+, 打开（和 VS Code 一样）
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key===','&&currentPage!=='settings'){e.preventDefault();$('nav-settings').click();}});
TeamUI.Waiting.attach({after:()=>{drawTyping();if(snapshot)drawStops();},box:$('waiting'),api:creator,stopLater:()=>snapshot?snapshot.stopLater:null,items:()=>items,events:()=>convo.events,questions:()=>questions(),seatState:s=>seatStates().find(x=>x.seat===s),name:s=>names.get(s),
  active:c=>!!ACTIVE[c],tidy:t=>Chat.tidy(t,names),blocked:()=>!snapshot||currentPage!=='project',notice:()=>!$('notice').classList.contains('hidden'),fail,
  folder:()=>snapshot&&snapshot.folder,busy:()=>!!(snapshot&&snapshot.busy),process:()=>snapshot&&snapshot.process,answering:()=>answeringHere(),refresh:()=>refresh(true)});
TeamUI.NewProject.attach({api:creator,fail,opened:newProjectOpened});
TeamUI.Team.attach({api:creator,seatState:s=>seatStates().find(x=>x.seat===s),seatStates:()=>seatStates(),name:s=>names.get(s)||s,refresh:()=>refresh(true),back:closeLog,tidy:t=>Chat.tidy(t,names),folder:()=>snapshot&&snapshot.folder});
// 设置页（ui/settings.js）。retime：时间格式换了，对话按新格式重排一遍（时间是排的时候写进去的）
CreatorSettings.attach({box:$('settings-page'),api:creator,theme,themePref,motion:()=>!document.documentElement.classList.contains('xr-freeze'),setMotion:figureMotion,notifyModes:()=>NOTIFY_MODES,onNotify:st=>notifyTitle(st),fail,page:to=>{const off=to==='cut'&&!CutPage.state().on,again=snapshot&&(to==='cut'&&!off?CutPage:to==='previs'?Previs:null);if(again)Promise.resolve(again.open()).catch(fail);else page(off?'project':to);},   // 从设置回剪辑页、预演页：走它们自己的打开，不然画面回来了，快捷键和刷新还停着
  retime:()=>{chatKey='';logKey='';if(snapshot)drawSnapshot(snapshot);}});
const afterAsk=()=>window.CreatorOnboard&&typeof CreatorOnboard.whenAsked==='function'?CreatorOnboard.whenAsked():Promise.resolve();   // 第一次打开、用户答「看不看电脑上的 AI」之前，不去问那些程序（onboard.js 的 whenAsked）
afterAsk().then(()=>TeamUI.Team.load()).then(()=>{if(snapshot){controls();drawLog();}drawOnboard();});   // 模型清单到了：打开着的那一位头上的模型名从「换模型」换成真名字（drawLogTools 的 key 带着显示的名字）
$('figure-motion').onclick=()=>figureMotion(document.documentElement.classList.contains('xr-freeze'));
{let saved='on';try{saved=localStorage.getItem('creator-figure-motion')||'on';}catch{}figureMotion(saved!=='off');}
$('open-folder').onclick=()=>creator.openFolder().catch(fail);
$('add-media').onclick=()=>Drop.pick();
// 关掉：收起这条，说话框照常能用；后台真的还没好，下一次出错会再出来
$('error-close').onclick=()=>clearError();
{const ro=new ResizeObserver(()=>placeError());document.querySelectorAll('.dock').forEach(d=>ro.observe(d));window.addEventListener('resize',placeError);}
$('retry').onclick=async()=>{try{clearError();const initial=await creator.bootstrap();recents=initial.recents;await loadRecentsSummary(true);drawRecents();drawOnboard();if(initial.project)drawSnapshot(initial.project);
  if(initial.more)creator.recents().then(r=>{recents=r;drawNav();},()=>{});}catch(e){fail(e);}};   // 左栏其余项目的状态随后补读，同打开软件时
document.querySelectorAll('[data-window]').forEach(b=>b.onclick=()=>creator.windowControl(b.dataset.window));creator.onEvent(message=>{if(message.type==='error')fail(message.message);else if(message.type==='notice')errorNote(message.message);});
// 看来历这一栏关掉（和桥接的 ABOUT_OFF 一起改回来）；关着时文件栏不认来历，点生成的文件照旧提到说话框
const ABOUT_ON=false;
FilesPanel.attach({api:creator,folder:()=>snapshot?.folder||null,host:$('files'),note:$('file-note'),prompt:$('prompt'),menuHost:$('composer'),atButton:$('at-file'),
  // @ 单子里的成员：项目里的每一位。选成员这句只对它说；Viola（plain）不 @ 也是给它的，选了只当普通的提到
  members:()=>snapshot?(snapshot.seats||[]).filter(s=>s!=='owner').map(s=>({seat:s,name:names.get(s)||s,plain:s==='viola',hint:dupHint(s)})):[],
  pickMember:seat=>{setTalk(seat,snapshot&&snapshot.folder,seat?memberLabel(seat):'');if(seat)replyTo=null;controls();},names:()=>Object.fromEntries(names),about:ABOUT_ON?rel=>GenUI.About.show(rel):null,openVideo:rel=>openReview(rel),
  recut:()=>{if(snapshot)drawChat(true,true);}});   // 名字里带」的引用：桥接认出来的和先画的不一样时重画（只重建带 fref-stale 的那几条）
// 工牌墙（ui/badge-wall.js）：右边栏「工牌墙」，每位成员一张挂绳工牌，点工牌 @ 它，齿轮里改称呼、分工、只读、底座和模型。
// 所有动作都走已有的 seat 接口（TeamUI 里的加、换、去掉用的是同一个），这里只接线。
let badgeWallCtrl=null,badgeBases=[],badgeBasesAsked=false,badgeBasesAsking=0;   // asking：正在问几份清单（加成员弹窗里还在查时说在查）
function badgeSeats(){return seatStates().filter(s=>s.seat!=='owner').map(s=>({...s,doing:Chat.plainDoing(s.doing),title:s.title||names.get(s.seat)||s.seat,state:s.state||Chat.stateToken(s)}));}   // 工牌按核心的状态码画（在干活是 working:动作）；原来写成 'work'，工牌认不出，在干活也画成空闲
function badgeFolder(){return snapshot&&snapshot.folder;}
function askBadgeBases(fresh){badgeBasesAsking++;const done=()=>{badgeBasesAsking--;syncBadgeWall();};
  return creator.bases(fresh).then(r=>{if(r&&r.ok&&Array.isArray(r.bases))badgeBases=r.bases;done();},e=>{done();throw e;});}
// 右栏「成员」标题旁的「加成员」（因为工牌墙末尾那张虚线卡把成员区撑出滚动条、底边被切掉）：和那张卡同一个弹窗
{const ma=$('member-add');if(ma)ma.onclick=()=>{syncBadgeWall();if(badgeWallCtrl)badgeWallCtrl.openCreate();};}
function syncBadgeWall(){
  const host=$('members');if(!host||!snapshot||!window.BadgeWall)return;
  if(!badgeWallCtrl)badgeWallCtrl=window.BadgeWall.mount(host,badgeWallCallbacks);
  if(!badgeBasesAsked&&creator.bases){badgeBasesAsked=true;askBadgeBases(false).catch(()=>{badgeBasesAsked=false;});}
  badgeWallCtrl.update({seats:badgeSeats(),bases:badgeBases,basesLoading:badgeBasesAsking>0,pack:window.CREATOR_FIGURE_PACK,activeSeat:logSeat||talkTo||'',theme:document.documentElement.dataset.theme});
  window.LiteMembers?.refresh?.();   // 面板开着：勾和思考档跟着新的状态换
}
// 点工牌底下写着模型的那一条：就地弹出和新界面同一张成员面板（lite/members.js），点了马上存，不用再进编辑弹窗按「保存」。面板上的字也用新界面那一份
if(window.LiteMembers&&window.LITE_TEXT){
  const words=window.LITE_TEXT;
  window.LiteMembers.attach({cards:'#members .bw-bar',api:()=>creator,t:(k,v)=>String(words[k]||'').replace(/\{(\w+)\}/g,(m,n)=>v&&v[n]!=null?v[n]:m),
    esc:s=>String(s==null?'':s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';'),
    seats:()=>badgeSeats().map(s=>({...s,name:s.title})),nameOf:id=>names.get(id)||id,face:()=>'',folder:badgeFolder,
    bases:()=>badgeBases,setBases:b=>{badgeBases=b;syncBadgeWall();},
    state:s=>s.job!==null&&s.job!==undefined?'work':'idle',changed:()=>refresh(true)});
}
const badgeWallCallbacks={
  onQuickModel:window.LiteMembers&&window.LITE_TEXT?(id,bar)=>window.LiteMembers.open(id,bar):null,
  onMention:seat=>{const id=String(seat&&(seat.seat||seat.name)||seat||'');if(!id)return;const prompt=$('prompt');
    // Viola不 @ 也是给它的，只放字；之前点过别的成员（只发给它）的收起，和 @ 单子里选Viola一样（原来话还是只发给前一位）
    if(id==='viola'){const said='@'+(names.get(id)||id)+' ',v=prompt.value;prompt.value=(v&&!/\s$/.test(v)?v+' ':v)+said;setTalk(null);controls();}
    else{setTalk(id,badgeFolder(),memberLabel(id));replyTo=null;controls();}   // 其他成员走已有的「仅发给」，和 @ 单子里选成员一样
    prompt.focus();prompt.dispatchEvent(new Event('input',{bubbles:true}));},
  onAddSeat:async p=>{const r=await creator.seat('add',{base:p.base,model:p.model,title:p.title,trade:p.trade,about:p.about,read_only:p.read_only===true,effort:p.effort,folder:badgeFolder()});await refresh(true);return r;},
  onUpdateSeat:async p=>{const stop=Number.isSafeInteger(p.stop_job);
    const r=await creator.seat('set',{seat:p.seat,base:p.base,model:p.model,title:p.title,trade:p.trade,about:p.about,read_only:p.read_only===true,effort:p.effort,stop,stop_job:p.stop_job,folder:badgeFolder()});await refresh(true);return r;},
  onRemoveSeat:async(name,job)=>{
    await creator.seat('remove',{seat:name,stop:Number.isSafeInteger(job),stop_job:job,folder:badgeFolder()});if(logSeat===name)closeLog();await refresh(true);},
  onStopSeat:name=>TeamUI.Stop.run(name,names.get(name)||name),
  onOpenLog:name=>openLog(name),
  // 打开加成员、齿轮弹窗时重查一次能用的 AI 程序（原来整次运行只读一次，刚装好、刚登录的认不出）；清单到了弹窗自己跟着换
  onDialogOpen:()=>{window.CreatorFeatureHelp?.visit('members');if(creator.bases){askBadgeBases(true).catch(()=>{});syncBadgeWall();}}};
// @ 单子里的成员行换成工牌墙同款（迷你头像、称呼、只读、模型 · 底座）。单子由 files-panel.js 画，这里只在它画完后把成员行的内容换掉，点击和回车还是它原来的。
{const menuHost=$('composer');let upgrading=false;
  const upgradeMentions=()=>{if(upgrading||!window.BadgeWall||!window.BadgeWall.renderMentionItem)return;
    const buttons=[...menuHost.querySelectorAll('.fp-menu .fp-member:not([data-bw])')];if(!buttons.length)return;
    const seats=badgeSeats(),byLabel=new Map(seats.map(s=>[memberLabel(s.seat),s]));upgrading=true;
    try{for(const b of buttons){const label=(b.querySelector('.fp-name')||{}).textContent||'',seat=byLabel.get(label);if(!seat)continue;
      const row=window.BadgeWall.renderMentionItem(seat,{bases:badgeBases,seats,pack:window.CREATOR_FIGURE_PACK,active:b.classList.contains('on')});
      b.dataset.bw='1';b.classList.add('fp-bw');b.replaceChildren(row);}}finally{upgrading=false;}};
  new MutationObserver(upgradeMentions).observe(menuHost,{childList:true,subtree:true});}
// 看片页（review-ui.js）：项目里的二级页面，点文件栏里的视频、对话里指到视频的 @ 进来，「回到对话」回去。
function deliveredFilms(){
  const files=new Set();
  for(let i=items.length-1;i>=0;i--){
    const m=items[i];
    if(m.type!=='msg'||m.sys||m.seat==='owner'||Chat.toOwner(m)===false||Chat.failedReply(m.text))continue;
    const videos=Chat.videosOf(m.files);
    const actual=videos.filter(p=>Array.isArray(m.delivered)&&m.delivered.includes(p));
    const fallback=videos.length===1?videos[0]:Chat.namedVideo(videos,m.text);
    for(const file of actual.length?actual:[fallback])if(file)files.add(file);
  }
  return CheckUI.checkedFiles([...files]);
}
CheckUI.attach({host:$('check-page'),api:creator,films:deliveredFilms,
  heldDraft:()=>!!($('prompt').value.trim()&&(talkTo||replyTo!=null)),
  fill:text=>{page('project');fillRequest(text);homeHeld={folder:snapshot.folder,text:projectCopy.checkQueued};controls();},
  folder:()=>snapshot?.folder||null,items:()=>items,names:()=>convo.namesKey,show:()=>featurePage('check'),back:()=>page('project'),send:(text,shown)=>submitComposer(text,true,shown)});   // 草稿的「让Viola写完这条检查」走说话框那条路，对话里显示一句短话
$('check-btn').onclick=()=>CheckUI.open();
window.PresetUI?.attach({api:creator,host:$('composer'),prompt:$('prompt'),folder:()=>switching?null:snapshot?.folder||null,send:(text,shown)=>talkTo?{ok:false,why:'预设会发给带队成员，请先取消「仅发给」。'}:submitComposer(text,true,shown)});   // 说话框旁「预设」：点一个就照它开工，发话走说话框那条路（shell/ui/preset-ui.js）
// 时间线页（cut/page.js）：设置里打开时间线以后项目页顶上才有「时间线」按钮。页里和Viola说话走的就是这个说话框发话的那条路，发完不跳回对话
CutPage.attach({api:creator,host:$('cut-page'),button:$('cut-btn'),folder:()=>snapshot?.folder||null,show:()=>autoCutOpening?page('cut'):featurePage('cut'),back:()=>page('project'),
  talk:{send:text=>submitComposer(text,true),items:()=>items,viola:()=>names.get('viola')||''}});
// 剪辑页实时显示：核心状态、称呼、「让它停下」交给剪辑页，它不再自己去读这边的全局变量；停走说话框上方「让谁停下」同一条路
CutPage.connect({seats:()=>seatStates(),name:seat=>names.get(seat)||'',stop:(seat,who)=>TeamUI.Stop.run(seat,names.get(seat)||who)});
// 白模预演页（previs/page.js）：项目页顶上「预演」进来；成员在干活时顶栏右边写它在干活，成员改了场景马上跟着变
function showPrevisOutput(host,words){
  if(!host||!words?.render_film)return;
  const film=[...host.querySelectorAll('.bm-top button')].find(b=>b.textContent===words.render_film);
  if(!film)return;
  film.title=projectCopy.renderFilmTip;
  film.setAttribute('aria-label',words.render_film);
  const bar=host.querySelector('.bm-foot-hd');
  if(!bar||host.querySelector('.scene-output')||host.textContent.includes(projectCopy.renderStore))return;
  const store=el('span','scene-output',projectCopy.renderStore);
  store.id='scene-output';
  bar.insertBefore(store,bar.querySelector('.bm-grow'));
  film.setAttribute('aria-describedby',store.id);
}
Previs.attach({api:creator,host:$('previs-page'),button:$('previs-btn'),openFile:rel=>window.PreviewUI?window.PreviewUI.open(rel):creator.openFile(rel),folder:()=>snapshot?.folder||null,show:()=>{featurePage('previs');showPrevisOutput($('previs-page'),window.PrevisWords);},back:()=>page('project'),
  seats:()=>seatStates(),name:seat=>names.get(seat)||'',fail:e=>errorNote(e)});
if(window.PrevisPage&&$('previs-btn'))$('previs-btn').textContent=projectCopy.preview;
ReviewUI.attach({api:creator,box:$('review-page'),show:()=>featurePage('review'),back:()=>page('project'),send:text=>submitComposer(text),
  mention:rel=>{page('project');FilesPanel.insert(rel);},viola:()=>names.get('viola')||''});   // 发送按钮写这个项目里Viola的真名字
async function openReview(rel){if(!snapshot)return;try{await ReviewUI.open(snapshot.folder,rel);}catch(e){errorNote(e);}}
// 在软件里看文件（preview-ui.js）：文件栏、对话里的文件链接和 @ 小块点了进预览，右键出菜单；预览里「边看边记」进看片页（接着预览放到的地方）、「来历」打开来历卡
PostUI.attach({api:creator,host:$('post-page'),entry:$('post-btn'),folder:()=>snapshot?.folder||null,page:()=>currentPage,show:()=>featurePage('post'),back:()=>page('project'),
  mention:rel=>{page('project');FilesPanel.insert(rel);},fail:e=>errorNote(e)});
TimerUI.attach({api:creator,host:$('timer-page'),entry:$('timer-btn'),folder:()=>snapshot?.folder||null,page:()=>currentPage,show:()=>featurePage('timer'),back:()=>page('project'),viola:()=>names.get('viola')||''});   // 定时一页（timer-ui.js）：到点自己做的事，Viola提的在这里同意
PreviewUI.attach({api:creator,chat:$('messages'),log:$('log-rows'),folder:()=>snapshot?.folder||null,visible:()=>currentPage==='project',mention:rel=>{page('project');FilesPanel.insert(rel);},
  onPlay:()=>{PostUI.leave();CutPage.pause();Previs.pause();},
  claim:(folder,rel)=>PostUI.claim(folder,rel),
  review:async(rel,t)=>{const folder=snapshot?.folder;if(!folder||snapshot?.folder!==folder)return;   // 点的就是「边看边记」：后期活的成片也进看片页
  await openReview(rel);const mine=()=>snapshot?.folder===folder&&ReviewUI.state()?.video===rel,v=document.querySelector('#review-page video');if(v&&t>0&&mine()){const go=()=>{if(mine())v.currentTime=t;};if(v.readyState>=1)go();else v.addEventListener('loadedmetadata',go,{once:true});}},
  lineage:{has:rel=>snapshot?creator.assetLineage({folder:snapshot.folder,rel}).then(r=>FilesPanel.hasLineage(r),()=>false):false,show:rel=>FilesPanel.lineage(rel)}});
// 资源管理器（files/）：放不了的格式转一份再放，右键加到时间线、改名（play-ui.js）；右边栏「文件」旁边的大窗口（explorer.js）
const FilesPlayUI=window.FilesPlay||{attach(){}},FilesBig=window.FilesExplorer||{attach(){},close(){},refresh(){},open(){}};   // 整页的假页面、没载入这两个脚本时用替身（照 Previs 的写法）
FilesPlayUI.attach({api:creator,folder:()=>snapshot?.folder||null,preview:PreviewUI,closeExplorer:()=>FilesBig.close(),renamed:()=>FilesBig.refresh()});
FilesBig.attach({api:creator,folder:()=>snapshot?.folder||null,visible:()=>currentPage==='project'});
if(window.CreatorFeatureHelp) {
  document.querySelector('.fx-open')?.addEventListener('click',()=>{
    if(document.querySelector('.fx:not(.hidden)')) window.CreatorFeatureHelp.visit('files');
  });
  $('canvas-btn').addEventListener('click',()=>{
    if($('canvas-btn').getAttribute('aria-expanded')==='true') window.CreatorFeatureHelp.visit('canvas');
  });
}
if(window.FilesAttach)FilesAttach.attach({prompt:$('prompt'),form:$('composer')});   // 说话框上面「这条消息带着」：每份文件写类型、能单独去掉（files/attach.js）
// 点带来历记录的文件：右边栏换成它的来历（gen-ui.js），「‹ 文件」回来
GenUI.About.attach({api:creator,fail:errorNote,box:$('side-about'),mention:rel=>FilesPanel.insert(rel),toggle:on=>{if(on)logSeat=null;$('side-about').classList.toggle('hidden',!on);drawLog();if(!on)$('files').focus();}});
// 把文件拖进对话（drop.js）：只在项目页接，首页拖进来什么都不出。
Drop.attach({api:creator,bar:$('bring'),page:$('project-page'),form:$('composer'),insert:(p,o)=>FilesPanel.insert(p,o),isProject:()=>currentPage==='project'&&!!snapshot,folder:()=>snapshot?.folder||null,changed:()=>controls()});
// 打开小薇工程文件的那张卡（open-project-ui.js）：首页、剪辑页的「文件」、拖进窗口、双击文件都走它。解好以后主进程自己换到剪辑页，这里只重读最近的项目
if(window.ProjectOpen)ProjectOpen.attach({api:creator,btn:{main:'btn accent',side:'btn'},tell:(text,bad)=>{if(bad||!window.CreatorTour)errorNote(Error(text));else CreatorTour.hint(text);},
  // 从新界面进的剪辑页（lite-host.cjs 的 ARM_JS）：这边的设置页一露出来就换回新界面，所以直接回去，更新那一页开在那边
  update:async()=>{if(window.__liteBack)return creator.lite.setUi('lite','update');const back=currentPage;page('settings');await CreatorSettings.show('about',back);},opened:async()=>{recents=await creator.recents();drawRecents();}});
// 右边栏可以拖宽（文件名长时拉开看全），双击恢复；宽度只记在这台电脑上。
(function sideGrip(){const grip=$('side-grip'),page=$('project-page'),KEY='creator.sideWidth',set=w=>{if(w)page.style.setProperty('--side-w',Math.round(Math.min(640,Math.max(220,w)))+'px');else page.style.removeProperty('--side-w');};
  try{set(Number(localStorage.getItem(KEY))||0);}catch(e){}
  grip.onpointerdown=e=>{e.preventDefault();grip.setPointerCapture(e.pointerId);grip.classList.add('drag');
    grip.onpointermove=m=>set(page.getBoundingClientRect().right-m.clientX);
    grip.onpointerup=u=>{set(page.getBoundingClientRect().right-u.clientX);grip.onpointermove=grip.onpointerup=null;grip.classList.remove('drag');try{localStorage.setItem(KEY,parseInt(page.style.getPropertyValue('--side-w'))||'');}catch(e){}};};
  grip.ondblclick=()=>{set(0);try{localStorage.removeItem(KEY);}catch(e){}};})();
drawRecents();$('home-prompt').placeholder='正在打开上次的项目…';$('home-target-name').textContent='';
// 从新界面的一个项目里点「换回旧界面」过来的：接着开那个项目，不用回首页再找一遍。新界面换之前记下是哪一个（lite.js 的 classicBtn），用一次就删
function fromLite(){try{const k='creator-switch-folder',v=JSON.parse(localStorage.getItem(k)||'null');localStorage.removeItem(k);return v&&Date.now()-v.at<60000?v.folder:null;}catch(e){return null;}}
// 上次的项目没打开（文件夹还在、别的原因）：只说这一件，不当成后台断了
// 首页画好以后左栏其余项目的状态再读（main.cjs 的 creator:bootstrap 只先读了首页三张卡要的）
(async()=>{try{await usePack();const quick=typeof creator.bootRecents==='function'?await creator.bootRecents().catch(()=>null):null;if(quick&&Array.isArray(quick.recents)){recents=quick.recents;booting=false;drawRecents();page('home');homeControls();window.homeReady=true;}   // 首页先画出来、能点：上次的项目在后面接着开
    if(typeof location!=='undefined'&&/[?&]behind(?:[=&]|$)/.test(location.search||''))return;   // 备在新界面后面的那一页（second-page.cjs）：不开上次的项目、不弹引导，等新界面叫它开哪个
    const mine=opens,came=fromLite(),initial=await creator.bootstrap();recents=initial.recents;booting=false;await loadRecentsSummary(true);drawRecents();if(initial.project&&(!quick||mine===opens&&!snapshot))drawSnapshot(initial.project);if(!quick||currentPage==='home')page('home');if(came&&mine===opens&&currentPage==='home'&&recents.some(p=>sameFolder(p.folder,came)))await gotoNotice({folder:came}).catch(fail);afterAsk().then(loadUsage);drawOnboard();drawTourTip();if(window.CreatorOnboard)CreatorOnboard.boot();if(initial.restoreError&&(!quick||mine===opens))errorNote(Error(initial.restoreError));
    if(initial.more)creator.recents().then(r=>{recents=r;drawNav();},()=>{});}
  catch(e){booting=false;drawRecents();fail(e);}finally{booting=false;homeControls();window.pageReady=true;}})();
// 每秒取一次快照；没有成员在干活、30 秒里快照没变过、一分钟里没发过话、也没在等回复或报着错时，三秒取一次（空闲时桥接和主进程每秒白忙一次）
function pollDue(){if(workingRows().length||Date.now()-pollLively<30000||Date.now()-lastSendAt<60000||answering.size||pollFailed||slowShown||sendBlocked){pollQuiet=0;return true;}if(++pollQuiet>=3){pollQuiet=0;return true;}return false;}
// 窗口看不见（最小化、在别的窗口后面）时每 10 秒才取一次快照：原来照样每秒到每 3 秒取一次、读到新的照样整页重画。
// 桥接收尾跑完的后台命令、到点的定时事项（interface_bridge.py 的 poll 和 timer_tick）主进程每 30 秒自己也让它看一遍（main.cjs 的 TICK_MS），不只靠这一读；系统通知主进程自己读（main.cjs 的 notifier.tick）。重新看得见马上读一次
let hiddenBeats=0;
beatEvery(1000,()=>{if(document.hidden){if(++hiddenBeats<10)return;hiddenBeats=0;refresh();return;}hiddenBeats=0;if(pollDue())refresh();});
// 页面自查：数能打字的框、看得见的字。只读页面，不改数据。
// 能打字的框：单选、勾选、滑杆（看片对比的进度条 .rv-cmp-seek）都打不了字，不算
const EDITABLE='input:not([type=radio]):not([type=checkbox]):not([type=range]),textarea,[contenteditable=""],[contenteditable=true]';
function auditPage(){
  // 自己说的话、项目里的文件名和路径原样显示。改动文件行连「改动了几个文件」的头一起排除，单独露出的席位名照常查。
  const own=[...document.querySelectorAll('#reply-line, #messages .msg.mine .mt, .plan .said, .plan-home .said, #messages .fref, #messages .mfiles')].map(e=>e.innerText.replace(/…$/,'')).filter(Boolean);
  let visibleText=document.body.innerText;for(const t of own)visibleText=visibleText.split(t).join('');
  const editables=[...document.querySelectorAll(EDITABLE)].filter(e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden')
    // 新建项目框里起名字的那一格不算「跟 AI 说话的地方」（只是起名字）：认固定的标记（格子 data-audit-skip、框 data-audit-host），改了界面上的字也照样认。
    // 带同样标记的格子放在新建项目框外面，或者框里别的文字框，照样算（window-check.cjs 有反向检查）
    .filter(e=>!(e.dataset.auditSkip==='project-name'&&e.closest('[role=dialog][data-audit-host="new-project"]')))
    // 反馈框里写哪里不对的那一格也不算：是写给修软件的人的，不是跟 AI 说话；同样认固定的标记
    .filter(e=>!(e.dataset.auditSkip==='feedback-words'&&e.closest('[role=dialog][data-audit-host="feedback"]'))).length;
  const waitingFaces=[...document.querySelectorAll('.xs-you')].filter(e=>e.getClientRects().length).length;
  const said=new Set(items.filter(m=>m.type==='msg'&&Chat.toOwner(m)!==false).map(m=>m.text));
  // AI 的话按画出来的样子比（Markdown 记号不显示）
  const shown=t=>{const d=document.createElement('div');d.append(CreatorMd.render(document,t));return d.textContent;};
  // AI 之间的消息只看它本身有没有被画成一个消息框；别的话里引用到它的字不算
  const drawn=new Set([...document.querySelectorAll('#messages .msg')].map(b=>b._k));
  const aiTexts=currentPage==='project'?items.filter(m=>m.type==='msg'&&Chat.toOwner(m)===false&&!said.has(m.text)&&drawn.has(msgKey(m))).map(m=>shown(m.text)):[];
  const given=Object.assign({},...recents.map(p=>p.names||{}),snapshot?.names||{});
  const unlabelled=currentPage==='project'?items.filter(m=>m.type==='msg'&&Chat.toOwner(m)===null).length:0;
  return Chat.audit({visibleText,editables,questions:currentPage==='project'?questions().map(q=>Object.assign({},q,{text:shown(q.text)})):[],seats:snapshot?.seats||[],waitingFaces,aiTexts,showingAi:showAi,given,unlabelled});
}
// 计划视图样张（plan.js）：默认关，只有 creatorPage.planPreview('top'|'home') 打开，正式页面默认样子不变。
// 'top'：项目页对话上面一块「这个项目的事」；打开时成员栏里每位的那一句状态让给它（同一句话不说两遍）。'home'：首页列出各项目现在在做的事。
let planMode='',planClosed=false,planDone=null,planHome=null,planHomeAt=0;
function planJump(msg){const e=(snapshot&&snapshot.events||[]).find(x=>x.layer==='chat'&&x.msg===msg);if(!e)return;
  const b=[...document.querySelectorAll('#messages .msg')].find(x=>x._k===e.id);if(b){b.scrollIntoView({block:'center'});b.classList.add('flash');setTimeout(()=>b.classList.remove('flash'),1600);}}
function planFace(seat,state){if(seat==='owner'){const a=el('span','me-av','你');a.setAttribute('aria-hidden','true');return a;}return face(seat,{state,still:true});}
function drawPlan(){
  let host=$('plan');document.body.classList.toggle('plan-on',planMode==='top');
  if(planMode!=='top'||!snapshot){if(host)host.remove();return;}
  if(!host){host=el('div','plan-host');host.id='plan';$('chat').before(host);}
  const now=Date.now()/1000,list=CreatorPlan.tasks(snapshot.events||[],{names:Object.fromEntries(names),seats:seatStates(),for_owner:questions()},now);
  const key=JSON.stringify([planClosed,planDone,innerHeight,list.map(t=>[t.status,t.cols.map(c=>c.map(n=>n.status+n.line))]),Math.floor(now/5)]);if(host._key===key)return;host._key=key;
  host.replaceChildren(CreatorPlan.project(document,list,{face:planFace,jump:planJump,collapsed:planClosed,toggle:()=>{planClosed=!planClosed;drawPlan();},doneOpen:planDone,toggleDone:on=>{planDone=on;drawPlan();},max:Math.round(innerHeight*0.3)},now));
}
async function drawPlanHome(force){
  let host=$('plan-home');
  if(planMode!=='home'){if(host)host.remove();document.body.classList.remove('plan-home-on');return;}
  // 放在「最近的项目」下面、代替那三张项目卡（卡上的名字和状态让给这里，同一个项目不出现两次）；「打开其他项目」留着
  if(!host){host=el('div','plan-home-host');host.id='plan-home';$('recent-projects').before(host);}
  if(force||Date.now()-planHomeAt>5000){planHomeAt=Date.now();try{planHome=await creator.planPeek(recents.map(p=>p.folder));}catch(e){planHome=null;}}
  document.body.classList.toggle('plan-home-on',!!(planHome&&planHome.length));if(!planHome)return;const now=Date.now()/1000;
  host.replaceChildren(CreatorPlan.home(document,planHome.map(p=>({folder:p.folder,name:projectName(recents.find(r=>r.folder===p.folder)||{folder:p.folder}),tasks:CreatorPlan.tasks(p.events,p.state||{},now)})),{face:planFace,open:f=>openRecent(f)},now));
}
// 目标卡顶条：核心把总导演回的五行目标卡记在 .creator/goal.json，这里读出来画成项目页顶上一条可折的条。
// 折着一行目标加预计，展开五行事。桥接还没有 goalCard 通道时（老版本）整条不出。每 30 秒补读一次，换项目马上换。
// 按项目各存一份、每个项目的请求带代次（CreatorPlan.goalStore）：换项目时不闪上一个项目的卡；
// 画卡（paintGoal）不跨 await、每次现找 #goal，晚回来的请求不会再插一个同 id 的容器。
const goals=CreatorPlan.goalStore(f=>creator.goalCard(f).then(r=>r&&r.ok?(r.goal||null):null));const goalOpen=new Map();
function paintGoal(){
  let host=$('goal');const folder=snapshot&&snapshot.folder,data=folder?goals.get(folder):null;
  if(!data){if(host)host.remove();return;}
  // 卡片插进来、展开、收起都会改对话区的高度：原来贴着底（或差一点到底）的，画完还贴底，最新那条不被顶出去一半
  const stick=nearBottom();
  if(host&&host.dataset.folder!==folder){host.remove();host=null;}
  if(!host){host=el('div','goal-host');host.id='goal';$('chat').before(host);}
  const open=!!goalOpen.get(folder),key=folder+'|'+(open?'1':'0')+'|'+JSON.stringify(data);
  if(host._key===key)return;host._key=key;host.dataset.folder=folder;
  host.replaceChildren(CreatorPlan.goalBar(document,data,{collapsed:!open,toggle:()=>{goalOpen.set(folder,!goalOpen.get(folder));paintGoal();}}));
  if(stick)toBottom();
}
async function drawGoal(force){
  paintGoal();   // 先画手上这个项目自己的那份
  window.CreatorMemory?.show(snapshot&&snapshot.folder);   // 知识沉淀确认卡（memory-card.js）
  if(!snapshot||typeof creator.goalCard!=='function')return;
  const folder=snapshot.folder;
  if(!force&&goals.fresh(folder,30000))return;   // 每 30 秒补读一次
  if(await goals.load(folder))paintGoal();
}
var HOME_NO_GUIDE={title:"先装一个 AI 程序",text:"OpenCode 是开源的 AI 程序，装好后退出软件再打开。它自带的模型要不要登录、能不能用，试过一次才知道。"};   // 原样给用户看
// 零配置上手：只接好 0 个或 1 个底座时，首页最上面一条温和的说明，不堆术语。
// 接好两个以上自动不再出；点「知道了」记在本机，不再烦。
function drawOnboard(){
  const box=$('onboard');if(!box)return;
  if($('onboard-install'))$('onboard-install').disabled=false;   // 「试一下」试的时候灰着，每次重画先放开
  drawHomeTarget();   // 框里的提示跟着接没接好 AI 变
  let off=false;try{off=localStorage.getItem('creator-onboard')==='off';}catch(e){}
  const info=TeamUI.Team.info?TeamUI.Team.info():null;
  // 引导接上了、一家都没接好时这张卡一直留着，不给「知道了」：接好一家它自己就没了（原来按了「知道了」，没接 AI 也再不出，和跳过教程是同一个坑）
  const stuck=guideReady()&&!!info&&!!info.ready&&info.usable===0;$('onboard-x').classList.toggle('hidden',stuck);
  // 这里不放「有免费的可以先用」那张卡：没验证过能用的话不说
  // 「就用它」（按钮走 CreatorOnboard.useNow，认出来马上能用的都算）：已经有能用的，可新项目默认那一组的Viola
  // 用的那家这台电脑上用不上，peek 又认出马上能用的几家，就照 WORDS.found 说，按钮让新项目改用它们
  const spare=info&&info.ready&&info.usable>0&&!off?spareNow(info):null;
  if(spare&&spare.length){foundCard(box,spare);return;}
  if((off&&!stuck)||!info||!info.ready||info.usable>0){box.classList.add('hidden');return;}
  // 订阅清单里有一条后台说能用的（usable），首页按最新状态算它一家（成员名单还没跟上时也不说一家都没有）
  if(routeUsable()){box.classList.add('hidden');return;}   // 已经有能用的就不出这张卡，「可以开工了」那种一切正常的话不说   // 清单还没读到：先不出，读到了再说
  delete $('onboard-install').dataset.route;delete $('onboard-install').dataset.mode;
  // 走完一圈引导还是一家都没用上，卡上写每一家具体差什么，按钮回到引导那一屏去补；装好了还没试过的，给「试一下」当场一家家试
  if(guideReady()&&!CreatorOnboard.busy()){const W=CreatorOnboard.WORDS,miss=CreatorOnboard.missing?CreatorOnboard.missing():[],idle=(info&&info.idle)||[];
    if(miss.length){$('onboard-title').textContent=miss.every(r=>r.state==='untried')&&W.homeUntriedTitle?W.homeUntriedTitle:W.homeMissingTitle;$('onboard-text').textContent=miss.slice(0,3).map(r=>r.why).join(' ')+(miss.length>3?' …':'');
      $('onboard-install').textContent=W.homeMissingBtn;$('onboard-install').dataset.mode='missing';$('onboard-install').classList.remove('hidden');box.classList.remove('hidden');return;}}
  // 用户在设置「订阅接入」里存了订阅（有 Key、开着），可它还用不上：这张卡不再叫人从头接 AI，直接说这条订阅差什么，按钮打开设置里那一行
  const sub=pendingRoute();
  if(sub){$('onboard-title').textContent=HOME_ROUTE.title;$('onboard-text').textContent=HOME_ROUTE.text(sub.name||'');
    $('onboard-install').textContent=HOME_ROUTE.btn;$('onboard-install').classList.remove('hidden');$('onboard-install').dataset.route=sub.id;box.classList.remove('hidden');return;}
  // 认出了已装的 AI 程序就直接用：后台认一次程序（CreatorOnboard.peek，30 秒内问过用上次的），有马上能用的几家就说出来，按钮直接用它们（useNow）。字在 onboard.js 的 WORDS.found
  const found=foundNow();
  if(found&&found.length){foundCard(box,found);return;}
  if(guideReady()&&!CreatorOnboard.busy()){const W=CreatorOnboard.WORDS,idle=(info&&info.idle)||[];
    // 看不出能不能用的只有 OpenCode（它自带的免费模型没试过）时，「检测能不能用」当场让它的免费模型真问一句（try-free，不花钱），不进引导
    const onlyOpen=(info.idleNames||[]).length&&(info.idleNames||[]).every(n=>/^opencode$/i.test(n))&&typeof CreatorOnboard.tryFree==='function';
    if(idle.length){$('onboard-title').textContent=W.homeIdleTitle(idle.length);$('onboard-text').textContent=freeTry.why||W.homeIdleText(idle.slice(0,4).join('、')+(idle.length>4?' 等':''));
      $('onboard-install').textContent=freeTry.busy?W.homeTrying:W.homeIdleBtn;$('onboard-install').disabled=!!freeTry.busy;$('onboard-install').dataset.mode=onlyOpen?'try-free':'idle';$('onboard-install').classList.remove('hidden');box.classList.remove('hidden');return;}}
  // 首次引导（ui/onboard.js）接上了：跳过了引导、又还没有能用的 AI 时，这张卡带回引导。后端没接时照旧是下面那张
  if(guideReady()){if(CreatorOnboard.busy()){box.classList.add('hidden');return;}$('onboard-title').textContent='还没有可用的 AI 服务';$('onboard-text').textContent='接通 1 家就能提剪辑需求';$('onboard-install').textContent='接入 AI 服务';$('onboard-install').classList.remove('hidden');box.classList.remove('hidden');return;}
  // 标题一句、正文一句、核心动作一个按钮（安装 OpenCode）；不说「底座」「房间」
  // 没有真发一句验证过，不对用户说没核实过的免费、免注册、装一个就够这类话
  $('onboard-title').textContent=HOME_NO_GUIDE.title;
  $('onboard-text').textContent=HOME_NO_GUIDE.text;
  $('onboard-install').textContent='打开 OpenCode 官网';
  $('onboard-install').classList.remove('hidden');
  box.classList.remove('hidden');
}
const guideReady=()=>!!(window.CreatorOnboard&&CreatorOnboard.available());
// 认程序的 peek：异步的，读到了再画一遍；引导没接上、没有 peek（别的分支还没合进来）、正忙时都不问
function foundCard(box,found){const F=CreatorOnboard.WORDS.found,names=found.map(x=>x.title).join('、');$('onboard-title').textContent=F.homeTitle;$('onboard-text').textContent=typeof F.homeText==='function'?F.homeText(names):String(F.homeText||'');
  $('onboard-install').textContent=typeof F.homeGo==='function'?F.homeGo(found.length):String(F.homeGo||'');$('onboard-install').dataset.mode='found';delete $('onboard-install').dataset.route;$('onboard-install').classList.remove('hidden');box.classList.remove('hidden');}
// 「就用它」要知道新项目默认那一组的Viola用的是哪家（creator.defaultProject，最多 30 秒读一次，读到了再画一遍）；它这台电脑上能用就不出
let violaBase=undefined,violaAt=0,violaLoading=false;
function spareNow(info){
  if(!guideReady()||typeof creator.defaultProject!=='function')return null;
  if(!violaLoading&&Date.now()-violaAt>30000){violaLoading=true;violaAt=Date.now();Promise.resolve().then(()=>creator.defaultProject()).then(d=>{violaBase=d&&d.viola?String(d.viola.base||''):null;},()=>{violaBase=null;}).finally(()=>{violaLoading=false;drawOnboard();});}
  if(!violaBase||(info.usableList||[]).some(b=>b.name===violaBase))return null;
  return foundNow();
}
async function useFound(){try{await CreatorOnboard.useNow();}catch(e){}violaAt=0;foundList=null;try{await TeamUI.Team.load(true,true);}catch(e){}drawOnboard();}
let foundList=null,foundAsking=false;
function foundNow(){
  if(!guideReady()||typeof CreatorOnboard.peek!=='function'||typeof CreatorOnboard.useNow!=='function'||!CreatorOnboard.WORDS.found||CreatorOnboard.busy())return null;
  if(!foundAsking){foundAsking=true;Promise.resolve().then(()=>CreatorOnboard.peek()).then(r=>{const next=Array.isArray(r)?r.filter(x=>x&&x.id&&x.title):[];const changed=JSON.stringify(next)!==JSON.stringify(foundList);foundList=next;if(changed)drawOnboard();},()=>{}).finally(()=>{foundAsking=false;});}
  return foundList;
}
// 设置里存了、还用不上的订阅（creator.routes('list')）：首页那张卡要认得它。最多 30 秒读一次，读到了再画一遍
const HOME_ROUTE={title:'已填订阅，还差一步',text:name=>'你填的 '+name+' 还没准备好，去设置里看看还需要做什么。',btn:'去设置查看'};
let routeRows=null,routeAt=0,routeLoading=false;
// 首页「试一下」OpenCode 自带的免费模型：试的时候按钮写「正在试…」灰着；通了重读成员清单（OpenCode 算能用，这张卡自己没了），没通照后台那句说
const freeTry={busy:false,why:''};
async function tryFreeNow(){if(freeTry.busy)return;freeTry.busy=true;freeTry.why='';drawOnboard();
  let r=null;try{r=await CreatorOnboard.tryFree();}catch(e){r=null;}
  freeTry.busy=false;if(r&&r.ok){try{await TeamUI.Team.load(true,true);}catch(e){}}else freeTry.why=(r&&typeof r.why==='string'&&r.why.trim())||CreatorOnboard.WORDS.homeTryFailed;drawOnboard();}
// 回首页、订阅存好、代装完：成员清单和订阅清单都重读，读完把首页那张卡重画（整窗自查：设置里接好自定义订阅、代装好以后点「首页」，
// 卡还写「还没有可用的 AI 服务」，因为 page('home') 和这几处都不重读也不重画）。两秒内只重读一次；设置那边（ui/routes-settings.js）调 window.creatorHomeFresh
var homeFreshAt=0;   // var：page('home') 在启动时可能比这几行先跑
function homeFresh(force){if(!force&&Date.now()-homeFreshAt<2000)return;homeFreshAt=Date.now();
  Promise.resolve().then(()=>{routeAt=0;return TeamUI.Team.load(true,true);}).catch(()=>{}).then(()=>{try{drawOnboard();}catch(e){}});}
window.creatorHomeFresh=()=>homeFresh(true);
function routeUsable(){pendingRoute();return (routeRows||[]).some(r=>r&&r.usable===true&&r.enabled!==false&&!r.needs_rebind);}
function pendingRoute(){
  if(typeof creator.routes==='function'&&!routeLoading&&Date.now()-routeAt>30000){routeLoading=true;routeAt=Date.now();
    Promise.resolve().then(()=>creator.routes('list')).then(r=>{routeRows=Array.isArray(r)?r:null;},()=>{routeRows=null;}).finally(()=>{routeLoading=false;drawOnboard();});}
  // 后台给 blocked（空串就是能用）；老字段 usable 也认
  return (routeRows||[]).find(r=>r&&r.has_key&&r.enabled&&!r.needs_rebind&&(typeof r.blocked==='string'?!!r.blocked.trim():r.usable===false))||null;
}
async function openRouteSettings(id){const back=currentPage;page('settings');await CreatorSettings.show('routes',back);CreatorSettings.reveal('route-'+id);}
// 新手教程还没看完（看到最后一步按「看完了」才算，ui/tour.js 的 seen）：首页一行「新手教程」，看完、或者按了关掉就不再出（跳过了也找得回来）
// 跳过时停在第几步（CreatorTour.lastAt）：写「看到第 N 步，共 7 步」、按钮「接着看」，从那一步放；没看过写「共 7 步」、按钮「看一遍」
function drawTourTip(){const box=$('tour-tip');if(!box)return;let off=false;try{off=localStorage.getItem('creator-tour-tip')==='off';}catch(e){}
  const T=window.CreatorTour;box.classList.toggle('hidden',off||!T||T.seen()||T.running());if(!T)return;
  const at=T.lastAt?T.lastAt():0,n=(T.STEPS||[]).length;$('tour-tip-text').textContent=at?'上次停在第 '+(at+1)+' 步，共 '+n+' 步':'共 '+n+' 步';$('tour-tip-go').textContent=at?'继续新手教程':'开始教程';}
if($('tour-tip-go'))$('tour-tip-go').onclick=()=>{const T=window.CreatorTour;if(T)T.start({from:'home',at:T.lastAt?T.lastAt():0});drawTourTip();};
// 关掉：提示里带「撤销」（不然关掉了没法撤销）
if($('tour-tip-x'))$('tour-tip-x').onclick=()=>{try{localStorage.setItem('creator-tour-tip','off');}catch(e){}drawTourTip();const T=window.CreatorTour;
  if(T&&T.hint)T.hint(T.HINT.tipOff,{label:T.HINT.undo,run:()=>{try{localStorage.removeItem('creator-tour-tip');}catch(e){}drawTourTip();}});};
$('onboard-install').onclick=async()=>{if($('onboard-install').dataset.route){openRouteSettings($('onboard-install').dataset.route);return;}
  const mode=$('onboard-install').dataset.mode;if(mode==='found'){useFound();return;}if(mode==='try-free'){tryFreeNow();return;}if(mode==='missing'){CreatorOnboard.recheck();return;}if(mode==='idle'){CreatorOnboard.open({from:'home',check:true});return;}if(guideReady()){CreatorOnboard.open({from:'home'});return;}try{await creator.settings('install-opencode');}catch(e){fail(e);}};
// 首次引导和新手教程要用页面的几样：换页、现在在哪一页、开着的项目、新建项目；引导走完或跳过后重读一次接好了哪些（首页那张卡跟着变）
if(window.CreatorTour)CreatorTour.attach({page:p=>page(p),current:()=>currentPage,project:()=>snapshot,changed:()=>drawTourTip()});
if(window.CreatorOnboard)CreatorOnboard.attach({openExisting:openFolder,newProject:()=>{page('home');newProject();},changed:()=>drawOnboard(),refresh:()=>homeFresh(true),closed:async(state,verified)=>{
  routeAt=0;
  const connected=!!verified;
  const saved=connectDraft;connectDraft=null;
  const loadP=TeamUI.Team.load(true,true,{afterVerified:connected});
  basesReload=loadP;
  if(connected){
    noAiNote=null;drawNoAiNote($('home-note'),false);
    if(saved&&saved.fromNoAi&&saved.folder&&creator.lite&&typeof creator.lite.aiUse==='function'){
      try{
        const r=await creator.lite.aiUse(saved.folder);
        if(r&&r.ok===false)errorNote(Error(r.error||'当前项目暂时没换上新接好的 AI。'));
      }catch(e){errorNote(e);}
    }
  }
  if(saved&&saved.text){
    const input=saved.page==='home'?$('home-prompt'):$('prompt');
    if(input&&!input.value.trim()){if(saved.page!=='home')replyTo=null;input.value=saved.text;input.dispatchEvent(new Event('input',{bubbles:true}));}
    if(input)input.focus();
  }
  loadP.then(()=>{if(noAiNote&&TeamUI.Team.info&&TeamUI.Team.info().usable>0){noAiNote=null;drawNoAiNote($('home-note'),false);}drawOnboard();if(snapshot)drawChat(true,true);controls();if(connected&&snapshot)refresh(true);}).catch(()=>{});
  drawOnboard();controls();
}});
$('onboard-x').onclick=()=>{try{localStorage.setItem('creator-onboard','off');}catch(e){}$('onboard').classList.add('hidden');};
beatEvery(2000,()=>{if(planMode==='top')drawPlan();else if(planMode==='home'&&currentPage==='home')drawPlanHome();
  if(usageAt&&!usageFixed&&Date.now()-usageAt>600000)loadUsage();});
// 额度（usage.js）：左边「额度」入口和点进去的额度页。打开软件时查一次，之后每 10 分钟再查；进额度页时超过 2 分钟没查也再查；一次只查一个。
// 入口上的小点只看「项目里用到的」几家（默认项目和最近项目里每位成员用的模型对得上的那家）有没有快用完，不写死任何一家。
// 自查、截图、测试时主进程不联网（见 main.cjs creator:usage），只有显式要真查才查。
let usageData=null,usageAt=0,usageBusy=false,usageErr=false,usageSeats=[],usageFixed=false,usageSpawned=null;
async function usageSeatsNow(){
  const seats=[];const add=(base,model,folder,helper)=>{if(base&&model)seats.push(helper?{base,model,folder:folder||null,helper:true}:{base,model,folder:folder||null});};
  try{const d=await creator.defaultProject();if(d&&d.viola)add(d.viola.base,d.viola.model);for(const v of Object.values((d&&d.team)||{}))add(v.base,v.model);}catch(e){}
  try{for(const r of await creator.usageSeats(recents.map(p=>p.folder)))for(const s of r.seats||[])add(s.base,s.model,r.folder,s.helper===true);}catch(e){}
  return seats;
}
async function loadUsage(){if(usageBusy||usageFixed)return;usageBusy=true;drawUsage();
  try{const [d,seats]=await Promise.all([creator.usage('live'),usageSeatsNow()]);if(usageFixed){usageBusy=false;return;}usageData=d;usageSeats=seats;usageSpawned=!!(d&&d.spawned);usageErr=false;usageAt=Date.now();}catch(e){usageErr=true;}
  usageBusy=false;drawUsage();}
// 用到的几家：打开软件时查的那一份成员，加上这个项目现在的成员（刚加的一位不用等下一次查额度；snapshot.seats 只是席位名，带 base、model 的是 seatStates）
function drawUsage(){
  const list=usageData?CreatorUsage.view(usageData,Date.now()/1000):[],seats=CreatorUsage.seatsNow(usageSeats,snapshot&&snapshot.folder,seatStates()),used=CreatorUsage.usedBy(list,seats),hot=CreatorUsage.sureTight(list,seats);
  const door=$('nav-usage');door.classList.toggle('alert',hot.length>0);
  door.title=hot.length?'要留意：'+hot.map(a=>a.name+' '+a.main.name+(a.main.tone==='out'?'用完了':a.main.text)).join('；'):'各家额度';
  const t=usageAt?new Date(usageAt):null,p=x=>String(x).padStart(2,'0');
  $('usage-body').replaceChildren(CreatorUsage.page(document,list,{used,busy:usageBusy,error:usageErr&&!usageData,checked:t&&usageData?p(t.getHours())+':'+p(t.getMinutes())+' 查的':'',refresh:loadUsage}));
}
$('nav-usage').onclick=()=>{featurePage('usage','quota');if(!usageAt||Date.now()-usageAt>120000)loadUsage();else drawUsage();};
// 模型样张（models.js）：默认关，只有 creatorPage.modelPreview(true) 打开。
// 每位 AI 用的模型只在点开这位时显示一次（成员栏那一行留给额度）；还没建的项目在对话上面列出会有谁、各用什么；换模型在一个面板里选，选中再确认一次。
// 样张不真换：真换要调核心的 project（换Viola、改同伴名单），还没接。
let modelMode=false,modelInv=null,modelDefault=null,modelPickFor=null,modelConfirm=null,modelFast=false;
function modelList(){return modelInv?CreatorModels.catalog(modelInv,usageData?CreatorUsage.view(usageData,Date.now()/1000):[],CreatorUsage.name):[];}
function defaultSeats(){const d=modelDefault||{};const out=[];if(d.viola)out.push({seat:'viola',name:d.viola.title||'Viola',base:d.viola.base,model:d.viola.model});
  for(const [seat,v] of Object.entries(d.team||{}))out.push({seat,name:v.title||seat,base:v.base,model:v.model});return out;}
function pickTarget(){if(!modelPickFor)return null;if(modelPickFor.startsWith('new:'))return {...defaultSeats().find(s=>s.seat===modelPickFor.slice(4)),fresh:true};
  const s=seatStates().find(x=>x.seat===modelPickFor);return s?{...s,name:names.get(s.seat)||s.seat}:null;}
function drawModelCard(){
  const old=document.querySelector('#side-log .mc');if(old)old.remove();
  const list=modelList();
  if(modelMode&&logSeat){const s=seatStates().find(x=>x.seat===logSeat);
    document.querySelector('#side-log .log-hd').after(CreatorModels.seatCard(document,s&&CreatorModels.find(list,s.base,s.model),s&&s.model,{pick:()=>{modelPickFor=logSeat;modelConfirm=null;modelFast=false;drawPicker();}}));}
  let np=$('new-project');const fresh=modelMode&&snapshot&&!(snapshot.seats||[]).length&&modelDefault;
  $('empty').classList.toggle('np-on',!!fresh);   // 卡片已经说了还没开始用，「里还没有消息」不再说一遍
  if(!fresh){if(np)np.remove();}
  else{if(!np){np=el('div','np-host');np.id='new-project';$('chat').before(np);}
    np.replaceChildren(CreatorModels.newProject(document,defaultSeats(),list,{note:modelDefault&&modelDefault.note,pick:seat=>{modelPickFor='new:'+seat;modelConfirm=null;modelFast=false;drawPicker();}}));}
}
function drawPicker(){
  let pk=$('model-picker');const t=modelMode&&pickTarget();
  if(!t){if(pk)pk.remove();return;}
  if(!pk){pk=el('div','mp-host');pk.id='model-picker';document.body.append(pk);}
  const close=()=>{modelPickFor=null;modelConfirm=null;drawPicker();};
  pk.replaceChildren(CreatorModels.picker(document,modelList(),{who:t.name,current:CreatorModels.key(t.base,t.model),confirm:modelConfirm,showFast:modelFast,
    close,choose:k=>{modelConfirm=k;drawPicker();},back:()=>{modelConfirm=null;drawPicker();},apply:close,fastOn:()=>{modelFast=true;drawPicker();},
    when:t.fresh?'这个项目建好时就用它。':undefined}));
}
// 无头验收只调用页面动作，不提供假数据注入入口。

// 系统通知的开关（notify-host.cjs）：三档对所有项目都有效，只在设置页「通用 › 通知」里设（原来项目页顶上还有一份一样的弹层，删了）。
// 项目页顶上的「通知」按钮直接打开设置页的那一节；按钮的悬停提示写现在是哪一档。
const NOTIFY_MODES=[['all','都提醒','等你回复、做完、没做成、额度用完'],['ask','只提醒等你回复的',''],['off','不提醒','']];
function notifyTitle(st){const m=NOTIFY_MODES.find(x=>st&&x[0]===st.mode);$('notify-btn').title=m?'提醒：'+m[1]+'。点一下去设置':'通知设置';}
async function openTranscribeSettings(){const back=currentPage;page('settings');await CreatorSettings.show('general',back);CreatorSettings.reveal('transcribe-bridge')||CreatorSettings.reveal('transcribe');}
async function openNotifySettings(){const back=currentPage;page('settings');await CreatorSettings.show('general',back);CreatorSettings.reveal('notify');if(currentPage==='settings')window.CreatorFeatureHelp?.visit('notify');}
$('notify-btn').onclick=e=>{e.stopPropagation();openNotifySettings();};
creator.notify().then(notifyTitle).catch(()=>{});
// 按任务找明确面向用户的答复，不能把其他并行任务或内部交谈当成这一条。
function completedReply(job){
  return items.findLast(m=>m.type==='msg'&&!m.sys&&m.seat!=='owner'&&m.job!=null&&
    String(m.job)===String(job)&&Chat.toOwner(m)!==false);
}
async function locateReply(folder,job){
  for(let i=0;i<40;i++){
    if(currentPage!=='project'||snapshot?.folder!==folder)return false;
    const reply=completedReply(job);
    if(reply){
      const find=()=>[...$('messages').children].find(x=>x._k===msgKey(reply));
      if(!find()&&!showAll){showAll=true;drawChat(true,true);}
      const node=find();
      if(node){
        jumpToMessage(node);node.classList.add('flash');
        setTimeout(()=>node.classList.remove('flash'),1600);
        return true;
      }
    }
    await new Promise(resolve=>setTimeout(resolve,100));
  }
  return false;
}
// 点了系统通知就回到那个项目，等问题画出来再滚过去。
async function gotoNotice(t){if(!t||!t.folder)return;
  if(snapshot?.folder!==t.folder)await openRecent(t.folder);else page('project');
  if(snapshot?.folder!==t.folder)return;
  if(t.completedJob!=null){
    const found=await locateReply(t.folder,t.completedJob);
    if(!found&&snapshot?.folder===t.folder&&currentPage==='project')errorNote(new Error(projectCopy.revealFailure));
    return found;
  }
  if(t.question==null)return;
  const here=()=>currentPage==='project'&&snapshot?.folder===t.folder;
  for(let i=0;i<40;i++){
    if(!here())return false;
    const e=(snapshot.events||[]).find(x=>x.layer==='chat'&&x.msg===t.question);
    const find=()=>e&&[...document.querySelectorAll('#messages .msg')].find(x=>x._k===e.id);
    if(e&&!showAll&&!find()){showAll=true;drawChat(true,true);}
    const b=find();
    if(b){
      if(!$('prompt').value.trim()&&questions().length===1){dismissed.delete(t.question);controls();}   // 只定位到问题。几张卡一起等时，只有点「回复」才选中其中一张
      b.scrollIntoView({block:'center'});b.classList.add('flash');setTimeout(()=>b.classList.remove('flash'),1600);return true;
    }
    await new Promise(r=>setTimeout(r,100));
  }
  if(here())errorNote(new Error(projectCopy.revealFailure));
  return false;}
creator.onGoto(t=>{gotoNotice(t);});
// 托盘里点退出、还有 AI 在干活：问一句再退，写清会停下谁；不退出就照旧在后台干
// 托盘里点退出、还有活时问一句。主进程说了为什么还不能直接退（main.cjs 的 whatsWorking）：folders 是哪几个项目里还有活，copying 是还有文件在往哪个项目里复制，
// unsure 是电脑忙、3 秒没问清。照实说是哪个项目、哪几位（原来眼前这页不是项目页就一律说「别的项目里还有 AI 在干活」，正在复制、没问清也这样说）
const folderKey=f=>String(f||'').replace(/\\/g,'/').replace(/\/+$/,'').toLowerCase(),sameFolder=(a,b)=>folderKey(a)===folderKey(b);
function quitWords(w){
  if(!w)return '还有 AI 在干活，退出会让这些活停下。';
  const nameOf=f=>{const p=recents.find(x=>sameFolder(x.folder,f));return '「'+(p?projectName(p):snapshot&&sameFolder(snapshot.folder,f)?snapshot.name:shortFolder(f))+'」';};
  const here=snapshot&&snapshot.folder,folders=Array.isArray(w.folders)?w.folders:[],hereBusy=!!here&&folders.some(f=>sameFolder(f,here)),parts=[];
  // 眼前这个项目：只数真在干活的（在等你回复的不算）；数不出是谁（比如刚发的话还没回）就说「还有 AI 在干活」
  if(hereBusy){const who=workingRows().map(s=>memberLabel(s.seat)).filter(Boolean);parts.push(nameOf(here)+'里'+(who.length?who.join('、')+'还在干活':'还有 AI 在干活'));}
  const others=folders.filter(f=>!here||!sameFolder(f,here));
  if(others.length)parts.push(others.map(nameOf).join('')+'里'+(hereBusy?'也':'')+'有 AI 在干活');
  // 停下以后会怎样也说（只说「会停下」，用户不知道做了一半的会不会丢）：做好的文件留在项目里，下次打开能接着做；复制停下时没复制完的那个删掉（bring.cjs）
  const ai=parts.length,copying=typeof w.copying==='string';
  if(copying)parts.push('还有文件在往'+(w.copying?nameOf(w.copying):'项目')+'里复制');
  if(w.exporting)parts.push('正在导出影片，退出会中断导出');
  if(!parts.length)return w.unsure?'电脑这会儿很忙，软件没问清还有没有 AI 在干活。可以等一会儿再退出；现在退出的话，还在干的活会停下，做好的文件都留着。':'还有 AI 在干活，退出会让这些活停下。';
  return parts.join('，')+'。'+(ai?'退出会让这些活停下，做好的文件都留着，下次打开可以接着做。':'')+(copying?(ai?'复制也会停下，':'退出会停止复制，复制好的留着，')+'没复制完的那个不留。':'');
}
creator.onQuitAsk(async w=>{if(document.querySelector('[data-quit-ask]'))return;await refresh(true).catch(()=>{});if(document.querySelector('[data-quit-ask]'))return;
  TeamUI.sheet('退出小薇？',[quitWords(w)],{text:'停下并退出',run:()=>creator.quit()},'不退出',true).dataset.quitAsk='1';});
window.creatorPage={redraw:value=>drawSnapshot(value),openNotifySettings,gotoNotice:t=>gotoNotice(t),
  replyTo:()=>replyTo,homeTarget:()=>homeTarget()&&homeTarget().folder,sentNote:()=>sentNote&&{kind:sentNote.kind||'',text:sentNote.text,notes:notes.length},page,theme,openRecent,refresh,audit:auditPage,getSnapshot:()=>snapshot,openLog,closeLog,recents:()=>recents,showAi:on=>{showAi=!!on;drawChat(true);},planPreview:async mode=>{planMode=mode==='top'||mode==='home'?mode:'';planDone=null;drawPlan();await drawPlanHome(true);return planMode;},planToggle:()=>{planClosed=!planClosed;drawPlan();return planClosed;},planDone:on=>{planDone=on==null?null:!!on;drawPlan();},
  // 自查和截图用：塞一张目标卡看顶条怎么画（不真读核心）；goalShow(null) 收掉
  goalShow:g=>{if(snapshot){goals.set(snapshot.folder,g||null);paintGoal();}},
  // 自查和截图用：塞一份额度数据和成员（不去查），看页面怎么画；state 里 spawned 说这次有没有真起插件
  usageSet:(data,seats,o)=>{usageFixed=true;usageData=data;usageSeats=seats||usageSeats;usageAt=Date.now();usageErr=!!(o&&o.error);drawUsage();},
  usageState:()=>({busy:usageBusy,error:usageErr,has:!!usageData,spawned:usageSpawned,seats:usageSeats.length,at:usageAt}),
  modelPreview:async on=>{modelMode=!!on;modelPickFor=null;modelConfirm=null;
    if(modelMode){try{modelInv=await creator.models();}catch(e){modelInv=null;}try{modelDefault=await creator.defaultProject();}catch(e){modelDefault=null;}if(!usageData)await loadUsage();}
    drawModelCard();drawPicker();return {models:modelInv?modelInv.models.length:0,usage:!!usageData};},
  modelPick:seat=>{modelPickFor=seat;modelConfirm=null;modelFast=false;drawPicker();},modelChoose:k=>{modelConfirm=k;drawPicker();},modelFastOn:()=>{modelFast=true;drawPicker();},
  modelClose:()=>{modelPickFor=null;modelConfirm=null;drawPicker();},
  // 自查用：拿一份假的成员状态问一次谁在剪（现场记录照常读），回问完以后停在哪一页；cutPoll(null) 换回读核心
  cutPoll:async seats=>{cutSeatsFake=seats||null;cutNow.at=0;await pollCutting();return {page:currentPage,popped:!!cutNow.popped};}};
// 反馈按钮：左边栏随时按得到，见 feedback-ui.js
if(window.CreatorFeedback)CreatorFeedback.attach({api:creator,current:()=>({
  page:currentPage,folder:snapshot&&snapshot.folder||null,name:snapshot&&snapshot.name||null,
  transcript:snapshot?.folder&&currentPage!=='home'?Chat.transcript(items):null
})});
