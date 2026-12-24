// 实时剪辑：AI 用 cut 命令改这一集时，页面上看得到谁在哪条轨、哪一秒改；有成员在剪这一集时页面只能看。
// 数据：
//   <项目>/.creator/cut/<集名>.live.jsonl  现场记录，一行一条：{t, seat, title, job, phase: aim|done|fail, op, track, clip, at, dur, what, rev, why}
//   <项目>/.creator/cut/<集名>.busy.json   谁登记过在剪：{seats: {seat: {title, job, since, last, tracks}}}
// 「还在剪」：登记的这位成员，核心状态里同一位的 job 不是 null 且等于登记的 job。拿不到核心状态时退一步：两分钟内动过的算在剪。
// 这份文件前半是不碰页面的算法（主进程 store.cjs 和单测 require 同一份），后半是画在轨道上的光标层（只在页面里用）。
(function(root){
  'use strict';
  const FALLBACK_S=120;   // 拿不到核心状态时，busy.json 里多久内动过算在剪
  const IDLE_S=8;         // 光标多久没动静就淡下去
  const num=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
  const str=v=>typeof v==='string'?v:'';
  // 成员自己写的话常带 Markdown（星号加粗、井号标题、列表、反引号、链接）：页面上只留字，记号不露出来。换行已经被压成空格的也认
  function plain(s){let t=String(s==null?'':s);
    t=t.replace(/!?\[([^\]\n]*)\]\([^)\n]*\)/g,'$1').replace(/`+/g,'');
    t=t.replace(/(\*\*|__|~~)(?=\S)([\s\S]*?\S)\1/g,'$2');
    t=t.replace(/(^|\s)#{1,6}(?=\s)/g,'$1').replace(/(^|\s)(?:[-*+•]|>+)(?=\s)/g,'$1');
    t=t.replace(/(^|\s)(?:-{3,}|_{3,})(?=\s|$)/g,'$1').replace(/\*+/g,'');
    return t.replace(/\s+/g,' ').trim();}
  // 成员说的一大段话：去掉记号，只取第一句
  function said(s){const t=plain(s);const m=/^(.{4,}?(?:[。！？]|[^\d\s][.!?](?=\s)))/.exec(t);return m?m[1]:t;}
  const seconds=v=>Number.isFinite(v)&&v>=0?v:null;
  // 现场记录也可能来自旧版或只写了一半。只有一条成功落盘的命令能说明谁改了哪些片段。
  function readChanges(o,e){
    if(e.phase!=='done'||!e.op||e.op==='note'||e.seat==='owner'||!Number.isSafeInteger(e.job)||e.job<1||
       !Number.isSafeInteger(o.baseRev)||o.baseRev<0||!Number.isSafeInteger(e.rev)||e.rev!==o.baseRev+1||
       !Array.isArray(o.changes)||o.changes.length>128||!Number.isSafeInteger(o.changeCount)||o.changeCount<o.changes.length)return;
    const changes=[],ids=new Set();
    for(const c of o.changes){
      if(!c||!str(c.clip)||ids.has(c.clip)||!str(c.track)||seconds(c.at)==null||!(seconds(c.dur)>0))return;
      const {type,op,clip,track,at,dur,fromTrack,fromAt,fromDur}=c;
      if(type==='add'){
        if(op!=='add'||fromTrack!==null||fromAt!==null||fromDur!==null)return;
      }else{
        if(!str(fromTrack)||seconds(fromAt)==null||!(seconds(fromDur)>0))return;
        if(type==='remove'){
          if(op!=='remove'||track!==fromTrack||at!==fromAt||dur!==fromDur)return;
        }else if(type!=='change'||!['swap','move','trim','set'].includes(op))return;
      }
      ids.add(clip);
      changes.push({type,op,clip,track,at,dur,fromTrack,fromAt,fromDur});
    }
    Object.assign(e,{baseRev:o.baseRev,changeCount:o.changeCount,changes});
  }
  function event(o){if(!o||typeof o!=='object'||Array.isArray(o))return null;const seat=str(o.seat);if(!seat||!['aim','done','fail'].includes(o.phase))return null;
    const e={t:num(o.t,0),seat,title:str(o.title)||seat,job:o.job==null?null:o.job,phase:o.phase,op:str(o.op),track:str(o.track)||null,clip:str(o.clip)||null,
      at:seconds(o.at),dur:seconds(o.dur),what:publicLine(str(o.what)).slice(0,1600),rev:o.rev==null?null:num(o.rev,null),why:publicLine(str(o.why)).slice(0,1600)};
    readChanges(o,e);
    if(e.op==='note'&&e.phase==='done'&&Number.isSafeInteger(o.step)&&Number.isSafeInteger(o.total)&&o.step>0&&o.step<=o.total&&o.total<=9999)
      e.stepLabel=w('stepCount',{当前:o.step,总数:o.total});
    if(e.op==='note'&&Number.isFinite(o.at)&&o.at>=0)e.hasTime=true;
    if(e.phase==='done'&&e.op==='note'&&[1,2,4,-1,-2,-4].includes(o.playRate)&&
       Number.isFinite(o.playFrom)&&o.playFrom>=0&&Number.isFinite(o.playTo)&&o.playTo>o.playFrom&&
       Number.isSafeInteger(o.playRev)&&o.playRev>=0){
      Object.assign(e,{playRate:o.playRate,repeat:o.repeat===true,playFrom:o.playFrom,playTo:o.playTo,playRev:o.playRev});
    }
    return e;}
  function parse(text){const out=[];for(const line of String(text||'').split(/\r?\n/)){const s=line.trim();if(!s)continue;let o;try{o=JSON.parse(s);}catch{continue;}const e=event(o);if(e)out.push(e);}return out;}
  // busy.json 整理成 {seat: {title, job, since, last, tracks}}；不是这个样子的当没人登记
  function seatsOf(busy){const s=busy&&typeof busy==='object'&&busy.seats&&typeof busy.seats==='object'&&!Array.isArray(busy.seats)?busy.seats:{};const out={};
    for(const [seat,v] of Object.entries(s)){if(!seat||!v||typeof v!=='object')continue;out[seat]={title:str(v.title)||seat,job:v.job==null?null:v.job,since:num(v.since,0),last:num(v.last,0),tracks:Array.isArray(v.tracks)?v.tracks.map(String):[]};}
    return out;}
  // 谁还在剪。jobs：核心状态里各位成员手上这一轮活的编号 {seat: job 或 null}；整份拿不到时传 null。now：秒
  function cutting(busy,jobs,now){const out=[];
    for(const [seat,v] of Object.entries(seatsOf(busy))){
      if(jobs&&typeof jobs==='object'){const j=jobs[seat];if(j==null||v.job==null||String(j)!==String(v.job))continue;}
      else if(!(now-v.last<FALLBACK_S))continue;
      out.push(Object.assign({seat},v));}
    return out.sort((a,b)=>a.since-b.since||(a.seat<b.seat?-1:1));}
  // 每位在剪的成员最近一次停在哪（只认这一轮活的记录）
  // 「说一声」（op 是 note）不挪光标：它只说在看什么、量什么、等谁，位置还是上一次改的地方
  function cursors(events,cut){const want=new Map(cut.map(c=>[c.seat,c]));const out=new Map();
    for(const e of events){const c=want.get(e.seat);if(!c||e.op==='note'||e.at==null||c.job!=null&&!sameJob(c,e))continue;const p=out.get(e.seat);if(!p||e.t>=p.t)out.set(e.seat,e);}
    return out;}
  // 每位成员这一轮最近的一条（含「说一声」）：光标名字牌和「在做什么」那一行用它的 what、why
  function latest(events,seat,job){let p=null;for(const e of events){if(e.seat!==seat||job!=null&&!sameJob({job},e))continue;if(!p||e.t>=p.t)p=e;}return p;}
  // 「最近几步」：改完的（done）、没改成的（fail）、说一声的，新的在前；aim 只是要去改，不单列
  function steps(events,n){return events.filter(e=>e.phase!=='aim').slice(-(n||30)).reverse();}
  // ---- 用户看得见的字：都在这张表里，统一写在这里，改字只改这张表 ----
  // 变量写成【称呼】这种，w(编号, {称呼:…}) 换进去
  const WORDS={
    subSnapHint:"使用项目里已有的逐词时间，不重新转写或上传。默认仅核对剪口，勾选后可预览，确认才会移动。",
    subSnapEnable:"把切在词内的口播剪口移到词间停顿处",
    subSnapScope:"确认调整时，同轨后面的声音会一起移动，画面和原有字幕保持原位。",
    subSnapCount:"预计调整【数量】处剪口",
    subSnapLonger:"口播轨总时长预计增加【秒数】秒",
    subSnapShorter:"口播轨总时长预计减少【秒数】秒",
    subSnapSame:"口播时长不变，剪口仍可能调整",
    subSnapKeys:"有【数量】处剪口涉及关键帧，将跳过",
    subSnapGap:"有【数量】处剪口空隙不足，将跳过",
    subSnapSkipped:"涉及关键帧或空隙不足的剪口将跳过，保持不动。",
    subSnapBoth:"调整剪口并生成新字幕",
    subSnapOnly:"仅调整剪口",
    subSnapUndo:"同时调整剪口和生成新字幕会合为一步，可一起撤销。",
    subSnapBothHistory:"调整口播剪口并生成新字幕",
    subSnapOnlyHistory:"调整口播剪口",
    replaceShortSource:"新素材比原片短，无法完成更换，原剪点已保留。请选更长的素材，或先把时间线上的片段裁短。",
    srtMode:'放置方式',
    srtMore:"更多设置",
    srtFirstCue:"起始句子序号",
    srtLastCue:"结束句子序号",
    srtShift:"整段字幕时间偏移",
    srtEarlier:"提前出现",
    srtLater:"延后出现",
    srtSeconds:"偏移秒数",
    srtTrack:"目标轨道",
    srtNewTrack:"新建轨道放字幕",
    srtAppendTrack:"加入所选轨道，保留原字幕",
    srtReplaceTrack:"替换所选轨道的原字幕",
    srtFileHint:"支持项目内的 SRT、VTT 字幕，直接点文件会新建轨道导入，要选起止句、整体提前或推迟，或替换已有轨道内容，先进入更多设置。",
    srtRangeCount:"所选范围内共【数量】句字幕",
    srtReplaceConfirm:"确认删除所选轨道原有的全部【数量】个文字片段，保留轨道本身。",
    cropAuto:"自动去黑边",
    cropAutoHint:"只用当前素材开头 20 秒内的画面检测黑边，有把握才去黑边并按项目画幅从中心裁满画面，无法判定时保持原状，处理后可一次撤销。",
    cropAutoFail:"未能可靠测出黑边范围。已保留原来的手动裁剪设置，仍可自行调整。",
    cropAutoSame:"检测已完成，当前裁剪无需调整。",
    cropDetecting:"正在检测黑边",
    replaceStartSeconds:"新素材截取起点（秒）",
    replaceStartBad:"截取起点无效。秒数可填 0 或正数，但静态图片只能填 0。",
    canvasWidth:"宽",
    canvasHeight:"高",
    rampAgain:"即使只选中一段，修改也会应用到整条曲线，并保留每段原有的画面和音量设置。",
    rampChanged:"这条曲线的变速段有删减、编组被拆开或速度被改过，现在不能安全地整体调整，请先撤销相关改动。",
    attrMenu:"常用属性",
    attrTitle:"本集常用属性",
    attrSaveMenu:"保存常用属性",
    attrApplyMenu:"套用常用属性",
    attrMotion:"缩放运动",
    attrAudio:"声音",
    attrColor:"调色",
    attrPicture:"画面",
    attrText:"文字样式",
    attrName:"常用属性名称",
    attrNameHint:"输入名称，方便下次套用时辨认",
    attrScope:"所选属性只保存在本集，之后可套用到本集其他片段。",
    attrSave:"保存",
    attrApply:"套用到片段",
    attrDelete:"删除",
    attrDeleteConfirm:"确定删除这组常用属性吗？只从本集保存列表移除，之前套用过的片段不会改变。",
    attrEmpty:"本集还没有保存常用属性。右键时间线上的片段，选一组属性并命名保存。",
    canvasFps:"每秒帧数",
    canvasApply:"应用",
    canvasDone:"画布参数已更新。",
    canvasSizeBad:"宽和高请分别填写 16 至 8192 像素，含两端。",
    canvasFpsBad:"每秒帧数请填写 1 至 120，含两端。支持小数，例如 23.976。",
    replaceStartHint:"填写新素材的截取起点秒数。替换后片段时长不变。如果新素材从这个起点到结尾时长不够，原片段不动。",
    replaceSearch:"按文件名或路径搜索素材",
    replaceMore:"显示更多素材",
    replaceNone:"当前搜索没有匹配的素材。",
    keepBackup:"保留当前备份",
    backupDuplicate:"当前内容已有备份，不重复保存。",
    backupSaved:"已保留当前备份，不会导出成片。",
    tableEntry:"用剪辑表另建一集",
    tableTitle:"用剪辑表新建独立一集",
    tableName:"新集名称",
    tablePath:"剪辑表在项目文件夹里的位置",
    tableHint:"可用 CSV 或 TSV，四列按顺序是素材、入点、时长、镜名。",
    tableChoose:"选择剪辑表",
    tableCheck:"核对内容",
    tableCreate:"确认新建一集",
    tableCancel:"取消",
    tableMissing:"还没选剪辑表或位置不对，请重新选择。",
    tableDuplicate:"项目里已经有同名的集了，请换个新名称。",
    tableChanged:"剪辑表内容在核对后变了，请重新核对。",
    trackNew:"新建轨道",
    trackRename:"重命名轨道",
    trackNewHint:"新建画面、音频或文字轨道",
    goneLinked:"挂在这段上的【东西】也一起删了，不想删就点撤销。",
    strayLinked:"【东西】留在原地没动，但底下的画面删了或挪走了，请看一下还对不对。",
    strayLook:"跳过去看",
    seamCovered:"第【秒】秒的转场全被盖住了，导出看不到。把上面那段挪开，或拖到转场这层。",
    seamHeadCovered:"第【秒】秒的转场前一半被盖住了，导出只剩后一半。把上面那段拖到转场这层就能看全。",
    seamTailCovered:"第【秒】秒的转场后一半被盖住了，导出只剩前一半。把上面那段拖到转场这层就能看全。",
    alphaMaking:"透明素材正在准备预览，稍等一下。",
    alphaNone:"「【名字】」预览不了。先看原文件能不能播，原文件没问题，导出就有。",
    mediaGone:"找不到原文件",
    mediaGoneBig:"项目里找不到这段视频的文件，可能被改名、挪走或删掉了\n把文件放回原来的位置，画面就会回来",
    mediaLink:"不读项目外文件",
    mediaLinkBig:"这段视频还在项目外面，项目里只是个链接，为了安全不会读取\n把视频文件本身复制进项目，再换上去就行",
    copyMaking:"正在准备预览",
    copyMakingBig:"正在准备预览画面 【几】%，正在估算时间\n可以先剪别的，导出不受影响，好了会自动出来",
    copyMakingLeft:"正在准备预览画面 【几】%，大约还要【分】分钟\n可以先剪别的，导出不受影响，好了会自动出来",
    copyMakingSoon:"正在准备预览画面 【几】%，不到一分钟就好\n稍等一下，好了会自动出来",
    copyNone:"预览不了",
    copyNoneBig:"这段视频预览不了\n导出直接用原片，文件没坏就不受影响",
    trackRenameHint:"双击重命名轨道",
    trackType:"轨道类型",
    trackPicture:"画面",
    trackAudio:"音频",
    trackText:"文字",
    trackName:"轨道名称",
    trackNameHint:"最多 40 个字",
    trackEmpty:"请先输入轨道名称再继续。",
    trackCreate:"新建",
    trackSave:"保存",
    trackCancel:"取消",
    timelineShort:"时间线已保存",
    readBrief:"现在可以提意见，不会打断当前工作。",
    audioMuted:"只有声音轨，已静音",
    noPicture:"当前时间没有画面，可以跳到第一段画面。",
    checkText:"正在核对转写稿，句子编号对应录音里的分句。",
    checkMaterial:"正在核对素材",
    exportReady:"导出已完成",
    stepCount:"第 【当前】/【总数】 步",
    preparingTitle:"成员正在剪辑",
    preparingHint:"时间线里还没放进片段，所以现在没有可看的画面。",
    soundTitle:"只有音频片段",
    soundHint:"现在可以正常播放声音，时间线里还没放进画面。",
    textTitle:"时间线只有文字",
    emptyTitle:"时间线没有片段",
    emptyHint:"工作已结束，一直没有片段放进来，可以查看最新消息了解原因。",
    readOnly:"成员正在剪辑，时间线现在只读。你可以提出要求，成员会在下一步或本轮结束后收到。提要求不会中断工作，只有主动叫停才会停止。",
    viewTime:"跳到对应时间",
    latest:"回到最新消息",
    lastProgress:"最近进展",
    done:"已完成",
    stopped:"已叫停",
    failed:"失败",
    unknown:"结果不确定",
    longWait:"工作还在进行，但有一段时间没收到新进展，可以查看消息或询问成员。",
    loadingMembers:"还在加载，现在确定不了有没有成员在工作。",
    timelineSaved:"时间线已保存，要拿到视频还得单独导出。",
    exportBusy:"正在导出视频，现在看不到具体进度。",
    firstSound:"跳到第一段声音",
    firstPicture:"跳到第一段画面",
    onlyText:"现在没有画面和声音，只有字幕，预演时还能看字。",
    soundAndText:"有声音和字幕，没有画面",
    soundAndTextHint:"预演时能听声音也能看字，还没放画面。",
    clipCounts:"已加入【画面】段画面、【声音】段声音和【字幕】段字幕",
    A1:'【几位的称呼】正在剪这一集，剪完前只能看、不能改',A1more:'【几位的称呼】等 【人数】 位成员正在剪这一集，剪完前只能看、不能改',A1sep:'、',
    A2:'正在叫停【称呼】，已改好的会保留。',A2last:'正在叫停【称呼】，已改好的会保留，显示完就能改。',A2all:'正在叫停全部成员，已改好的会保留，显示完就能改。',
    A3:'正在把最后几步更新到时间线，还差几秒才能改',
    A4done:'已剪完，现在可以改了',A4stopped:'已叫停，剪好的部分都留着，现在可以改了',
    A5:'看全时间线',A5tip:'把整条时间线缩回一屏',A5tipOff:'整条时间线已经在一屏里',
    A6one:'叫停【称呼】',A6all:'全部叫停',A6tip:'让它立刻停手，已改好的会保留，显示完就能改。之后跟它说还能接着做。',A6tipAll:'让所有成员立刻停手，已改好的会保留，显示完就能改。之后跟它们说还能接着做。',
    A1wait_peer:'【称呼】在等【在等谁】回话，时间线暂时不会变。还没剪完，想改可以先叫停',A1wait_owner:'【称呼】在对话里等你回话，时间线暂时不会变。还没剪完，想改可以先叫停',A1wait_unknown:'【称呼】在等回话，时间线暂时不会变。还没剪完，想改可以先叫停',
    B1wait_peer:'【称呼】在等【在等谁】回话，还没剪完不能改，急着改可以先叫停',B1wait_owner:'【称呼】在对话里等你回话，还没剪完不能改，急着改可以先叫停',B1wait_unknown:'【称呼】在等回话，还没剪完不能改，急着改可以先叫停',
    B1:'【几位的称呼】正在剪，现在不能改，急着改可以先叫停',B1more:'【第一位称呼】等 【人数】 位成员正在剪，现在不能改，急着改可以先叫停',B2:'最后几步正在更新到时间线，等几秒就能改',
    C1:'【称呼】 · 【在做的事】',C2:'【称呼】 · 【在做的事】',C2why:'【原因】',C3:'正在停手',
    D1:'成员动态',D2:'查看成员正在做什么和操作记录',D2open:'收起成员动态，回到属性',D3done:'已剪完',D3stopped:'已叫停',D4:'收起成员动态，回到属性',D4chat:'回到和【称呼】的对话',
    // 右栏对话为主
    G1:'打开成员动态',G1tip:'切换到成员动态，显示「正在看的画面」和「操作记录」',G2:'现在就能跟【称呼】说，比如哪里要改',G3:'正在工作的成员动态',
    // 打开时文件里写错的曲线
    H1:'时间线有 【处数】 处曲线写错没生效，请告诉Viola去改。第一处：【第一处】。',
    
    D5a:'叫停',D5atip:'叫停【称呼】，已剪好的部分会留着',D5b:'【在做的事】 · 【原因】',D5c:'准备开始',D5d:'已停手',D5e:'正在停手',D5f:'【在做的事】 【百分比】%',
    D5g_find:'找素材',D5g_look:'看画面',D5g_listen:'听素材讲话',D5g_measure:'量时间和切点',D5g_read:'读文件',D5g_cut:'改时间线',D5g_note:'说明情况',D5g_export:'导出',D5g_ask:'等成员回话',D5g_say:'汇报进度',D5g_other:'其他操作',
    D6now:'刚刚',D6sec:'【秒数】 秒前',D6min:'【分钟】 分钟前',D6hour:'【小时】 小时前',
    D7:'现在没有成员在剪这一集',
    D8:'正在看的画面',D8who:'【称呼】 · 【素材名】',D8none:'还没有成员在看画面',D8tip:'看大图',D8dlg:'【称呼】 · 【在做的事】',D8close:'关闭',
    D9:'操作记录',D9none:'还没有操作记录',D9fail:'没成功 · 【做的事】',D9tip:'跳到 【几分几秒】 查看',
    E1:'【称呼】在【在干什么】',E1_find:'找',E1_look:'看',E1_listen:'听',E1_measure:'量',E1_read:'读',E2:'素材使用条',E2tipUsed:'已有 【段数】 段用进时间线',E2tipNone:'还没用进时间线',
    F1:'成员正在准备，片段会一段段落到轨道上',F2:'【称呼】正在看这一处的成片',
    D_ariaRow:'【称呼】的动态',D_ariaSteps:'这一集的操作记录',D8aria:'【称呼】正在看的画面大图'};
  function w(id,v){const s=WORDS[id];if(s==null)return '';return s.replace(/【([^】]+)】/g,(m,k)=>v&&v[k]!=null?String(v[k]):m);}
  // 几位的称呼连起来（最多三位）
  function names(list){return list.slice(0,3).map(c=>c.title).join(WORDS.A1sep);}
  // 过了多久：说给人听的粗略说法
  function ago(sec){sec=Math.max(0,Math.round(sec));if(sec<10)return w('D6now');if(sec<60)return w('D6sec',{秒数:sec});const m=Math.floor(sec/60);if(m<60)return w('D6min',{分钟:m});return w('D6hour',{小时:Math.floor(m/60)});}
  // 一步写成一句：没做成的说没做成
  function stepText(e){return e.phase==='fail'?w('D9fail',{做的事:e.what||e.op}):(e.what||e.op);}
  // 被锁时那句话和按钮
  function lockWords(list){if(!list.length)return null;const more=list.length>3;
    const text=w(more?'A1more':'A1',{几位的称呼:names(list),人数:list.length});
    const stops=list.length===1?[[w('A6one',{称呼:list[0].title}),[list[0].seat]]]:[[w('A6all'),list.map(c=>c.seat)]];
    // 小提示只留两秒多：超过三位时只写第一位和人数
    return {text,stops,template:WORDS[more?'A1more':'A1'],stopTip:w(list.length===1?'A6tip':'A6tipAll'),nudge:more?w('B1more',{第一位称呼:list[0].title,人数:list.length}):w('B1',{几位的称呼:names(list)})};}
  // 光标名字牌上那一句的短版：超过 n 个字截断加省略号（整句放在鼠标停上去的提示里）
  function short(s,n){const a=Array.from(String(s||'').trim());n=n||12;return a.length>n?a.slice(0,n-1).join('')+'…':a.join('');}
  // 只按真正放到轨道上的内容判断。时间线有长度，不等于已经有画面。
  function availability(doc){
    const out={video:0,audio:0,text:0,total:0,first:{},muted:0};
    for(const t of doc?.tracks||[])for(const c of t.clips||[]){
      if(!(c.duration>0)||c.hidden)continue;
      out.total++;
      const key=t.kind;
      if(!['video','audio','text'].includes(key)||key!=='audio'&&t.hidden)continue;
      if(key==='audio'&&(t.muted||!(c.keys?.volume?.length?c.keys.volume.some(v=>v[1]>0):c.volume!==0))){
        out.muted++;continue;
      }
      const at=num(c.start,0);
      out[key]++;
      if(!out.first[key]||out.first[key].at>at)out.first[key]={at,track:t.id};
    }
    return out;
  }
  function sameJob(a,b){return !!a&&!!b&&a.job!=null&&b.job!=null&&String(a.job)===String(b.job);}
  // 成员可能在解锁前离开，或已经做完下一件事。只记本轮实际参与剪辑的任务，不保留项目消息正文。
  function rememberEnds(jobs,rows,events,ends){
    if(!jobs?.size)return;
    const missing=new Map();
    for(const [seat,job] of jobs){
      const row=rows?.find(s=>s?.seat===seat),task={job};
      if(!sameJob(task,ends.get(seat)))ends.delete(seat);
      if(sameJob(task,row))continue;
      if(sameJob(task,row?.last))ends.set(seat,{job,status:row.last.status});
      else if(job!=null&&!ends.has(seat))missing.set(seat,task);
    }
    // 临时成员可能在两次刷新之间就已离开。只认核心的任务结束事件，不把单步剪辑、审片或导出当成整件事的结果。
    if(!missing.size||!Array.isArray(events))return;
    for(let i=events.length-1;i>=0&&missing.size;i--){
      const e=events[i];
      if(e?.layer!=='work'||e.kind!=='end'||!sameJob(missing.get(e.seat),e))continue;
      ends.set(e.seat,{job:e.job,status:e.status});missing.delete(e.seat);
    }
  }
  function outcome(jobs,rows,ends){
    if(!jobs?.size)return '';
    const results=[];
    for(const [seat,job] of jobs){
      const row=rows?.find(s=>s?.seat===seat),task={job};
      const last=sameJob(task,row?.last)?row.last:ends?.get(seat);
      const status=!sameJob(task,row)&&sameJob(task,last)?last.status:null;
      results.push(status==='done'?'done':status==='cancelled'?'stopped':
        ['crashed','broken','empty','channel','gate_fault','check_fault','timeout','failed','stuck'].includes(status)?'failed':'unknown');
    }
    return ['failed','unknown','stopped','done'].find(s=>results.includes(s));
  }
  // 不把工作指令和内部表名当成成员给观众的说明。
  function publicLine(value){
    const s=plain(value);
    if(/(?:告诉|通知|提醒|向|给|跟)(?:用户|创作者|作者|本人|对方|客户)(?:说|汇报|反馈|报告|同步|交代|解释|进度|[一初]下|[当前最新]{2}进度)/.test(s))return '';
    if(/(?:逐词时间|转写稿|分句表)\.(?:tsv|csv|json)|^第\s*\d+\s*(?:到|至|-)\s*\d+\s*句[。.]?$/.test(s)&&w('checkText'))return w('checkText');
    if(/《(?:sheet|rows|plan|manifest)(?:\.\w+)?》/i.test(s))return w('checkMaterial')||w('D5g_find');
    return s;
  }
  // 明确点名的单个时间或播放器时间码，不把时长、帧率、文件名和时间区间当跳转点。
  function moments(text,duration){
    const times=[];
    for(const m of str(text).matchAll(/(?:第|在|跳到|定位到)\s*(\d+(?:\.\d+)?)\s*秒(?!钟|长)|(?:^|[\s（(第在到，。])(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d(?:\.\d+)?)(?![:\d])/g)){
      const at=m[1]?+m[1]:(+m[2]||0)*3600+(+m[3])*60+(+m[4]);
      if(at>=0&&at<duration&&!times.includes(at))times.push(at);
      if(times.length===6)break;
    }
    return times;
  }
  function percent(progress){
    if(!Number.isFinite(progress)||progress<=0||progress>=1)return null;
    const n=Math.round(progress*100);
    return n>0?Math.min(99,n):null;
  }
  // 预览小片还要多久（秒）：从真开始动（1%）那一刻起，照走过的快慢往后推。走了 2%、5 秒以上才说，免得一上来乱跳；重新开始就重算
  function pace(p,pct,now){if(!p||pct<1||p.from<1||pct<p.from)return {from:pct,at:now,left:null};const gone=(now-p.at)/1000;return {...p,left:pct-p.from>=2&&gone>=5?gone*(100-pct)/(pct-p.from):p.left};}
  const api={availability,pace,sameJob,rememberEnds,outcome,publicLine,moments,percent,WORDS,w,FALLBACK_S,IDLE_S,plain,said,short,latest,steps,ago,stepText,parse,event,seatsOf,cutting,cursors,lockWords,names};

  // ---- 轨道上的光标层（页面里用）----
  if(typeof document!=='undefined'){
    const ARROW='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.2 1.6 13.6 7.1a.5.5 0 0 1-.05.92L8.6 9.6l-2.3 4.7a.5.5 0 0 1-.92-.06L1.5 2.3a.5.5 0 0 1 .7-.7z" fill="var(--c)" stroke="var(--cut-cursor-edge)" stroke-width="1.1" stroke-linejoin="round"/></svg>';
    // 名字牌上的字：底色亮用深字，底色暗用白字
    function ink(hex){const m=/^#?([0-9a-f]{6})$/i.exec(String(hex||''));if(!m)return '#111';const n=parseInt(m[1],16);const lin=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);};
      const L=0.2126*lin(n>>16&255)+0.7152*lin(n>>8&255)+0.0722*lin(n&255);return (L+0.05)/0.0605>=1.05/(L+0.05)?'#111':'#fff';}
    api.ink=ink;
    class Layer{
      // tracks：CutTracks；o.color(seat) 取色
      constructor(tracks,o){this.t=tracks;this.o=o;this.nodes=new Map();this.at=new Map();this.box=document.createElement('div');this.box.className='ct-cursors';this.box.setAttribute('aria-hidden','true');tracks.content.append(this.box);}
      // 每位一个：{seat,title,track,at,phase,t,what}
      set(list,now){const keep=new Set();
        for(const c of list){keep.add(c.seat);let n=this.nodes.get(c.seat);
          if(!n){n=document.createElement('div');n.className='ct-cursor fresh';n.innerHTML=ARROW;const name=document.createElement('span');name.className='ct-cursor-name';n.append(name);this.box.append(n);this.nodes.set(c.seat,n);requestAnimationFrame(()=>requestAnimationFrame(()=>n.classList.remove('fresh')));}
          const col=this.o.color(c.seat);n.style.setProperty('--c',col);n.style.setProperty('--ink',ink(col));const nm=n.querySelector('.ct-cursor-name');const doing=short(c.what,12);nm.textContent=c.title+(doing?' · '+doing:'');nm.title=c.title+(c.what?'：'+c.what:'')+(c.why?'\n原因：'+c.why:'');n.classList.toggle('stopping',!!c.stopping);
          n.classList.toggle('idle',now-c.t>IDLE_S);n.classList.toggle('fail',c.phase==='fail');n.dataset.seat=c.seat;n.dataset.track=c.track||'';
          this.at.set(c.seat,c);}
        for(const [seat,n] of this.nodes)if(!keep.has(seat)){n.remove();this.nodes.delete(seat);this.at.delete(seat);}
        this.place(true);}
      // 轨道重画、缩放、滚动以后按秒和轨重新摆
      place(anim){const T=this.t,HEAD=root.CutTracks.HEAD;if(!T.rowEls)return;const top0=T.content.getBoundingClientRect().top;const used=new Map();
        for(const [seat,n] of this.nodes){const c=this.at.get(seat);const r=c.track&&T.rowEls.get(c.track);let y;
          if(r){const b=r.row.getBoundingClientRect();y=b.top-top0+Math.max(2,Math.min(b.height-20,b.height*0.5-9));}else y=6;   // 整集的操作、还没画出来的轨：停在刻度尺上
          const x=HEAD+c.at*T.pps;n.classList.toggle('flip',x-T.scroll.scrollLeft>T.scroll.clientWidth-220);const k=Math.round(x/6)+'|'+Math.round(y/6);const stack=used.get(k)||0;used.set(k,stack+1);   // 几位停在同一处时错开一点，名字不叠在一起
          n.classList.toggle('still',!anim);n.style.transform='translate('+(x+stack*4)+'px,'+(y+stack*20)+'px)';}}
      clear(){for(const n of this.nodes.values())n.remove();this.nodes.clear();this.at.clear();}
      where(seat){const c=this.at.get(seat);return c?{track:c.track,at:c.at}:null;}
    }
    api.Layer=Layer;
  }
  root.CutLive=api;
  if(typeof module==='object'&&module.exports)module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
