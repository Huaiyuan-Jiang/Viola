// 实时剪辑：把成员正在跑的那件活的记录和改时间线的现场记录合成一份「谁在干什么」，给剪辑页画素材栏、素材条、正在看的画面、成员动态。
// 纯 Node、只读盘、不依赖 Electron；剪辑页的主进程（host.cjs）调 read。
//
// 两处来源：
//   <项目>/.creator/jobs/<编号>/events.jsonl   一件活的记录：每次调工具（kind "tool"，带 name、args、canon、path）、工具结束（tool_end）、
//                                              抽帧（look.evidence）、转写（material.transcribing）、成员自己说的话（say）、等同伴（wait）
//   <项目>/.creator/cut/<集名>.live.jsonl       改时间线的现场记录（plugins/cut/live.py 写的）
// 各家 AI 程序的工具名和参数不一样，核心（core/bases/*.py 的 canon，core/desk/job.py 的 emit）已经替它们标好了 canon（shell、read、read_image、
// write、delegate）。这里先按 canon 和命令本身认，再按各家自己的工具名认：
//   Claude、CodeBuddy  Bash、PowerShell {command, description}；Read、Write、Edit {file_path}；Glob {pattern, path}；Grep {pattern, path}；
//                      WebFetch、WebSearch；Task、Agent；TaskOutput、BashOutput；TodoWrite、ToolSearch；外接工具 mcp__服务__工具
//   Codex              shell {command 字符串或数组，外面常包一层 powershell -Command、bash -lc}；view_image、file_change {path}；web_search；mcp__…
//   dsh                bash、pwsh {command, description, cwd}；read、read_image、write、edit {file_path}；glob、grep {pattern, path}；job_output…
//   Gemini CLI         run_shell_command {command, description, directory}；read_file {file_path 或 absolute_path}；glob；search_file_content；list_directory
//   MiniMax Code       bash {command, description}；read {path}；edit {file_path}；glob、grep（canon 是 read）；task_output
//   OpenCode           bash {command, description}；read、write、edit {filePath，核心补上 path}；glob、grep、list；webfetch
//   Antigravity        run_command {CommandLine，核心补上 command; explanation}；view_file {AbsolutePath → path}；list_dir、find_by_name、grep_search
// 在 Windows 上，名叫 bash 的工具跑的常常是 PowerShell（Get-ChildItem、Select-String 管道、$env: 变量、; 分句、反引号转义），一起认。
// 认不出的老实归 other。what 是照下面那张句子表（TEXT）选一句、用 fill 填好变量的，只带文件名和秒数，不带命令原文（命令里可能有密钥、路径）；
// 每一条另带 key（用的哪一句）和 vars（填进去的变量）。成员自己写的 why、say 不套句子表，原样只去掉项目外的路径和像密钥的字串；
// 活的记录里调工具时写的说明只有是中文才当 why（不然空串）。成员的内部名（英文代号）不进 what：认得称呼的换成称呼，认不得的用不带称呼的那一句。
'use strict';
const fs=require('node:fs');const path=require('node:path');
// 现场记录在隐藏目录里，不能用普通媒体路径解析。逐层拒绝链接、目录联接和别名。
function checked(folder,file,directory=false){
  try{
    const rel=path.relative(folder,file),parts=rel.split(path.sep);
    if(!rel||path.isAbsolute(rel)||parts.some(x=>!x||x==='.'||x==='..'||/[:\0]|[. ]$/.test(x)))return null;
    const b=fs.realpathSync.native(folder);
    let p=b,st;
    for(const seg of parts){
      p=path.join(p,seg);st=fs.lstatSync(p);
      if(st.isSymbolicLink()||path.relative(p,fs.realpathSync.native(p)))return null;
    }
    return (directory?st.isDirectory():st.isFile()&&st.nlink===1)?{file:p,st}:null;
  }catch{return null;}
}

// ---------- 句子表：成员动态里软件替成员拼的那一句 ----------
// 这张表里的句子原样给用户看；键名、变量名和页面那边对得上，不改名、不漏、不加。
// 改字只改这张表。
// 变量填进去的样子：【素材】【文件】【图】【集名】自带书名号；【文件夹】【称呼】自带「」；【谁】是几位称呼（各带「」，顿号连）或「你」；
// 【时刻】是顿号连好的秒数；【起】【止】是秒数（最多一位小数）；【个数】是整数；【位置】是「项目里」或「「某文件夹」里」；【类型】是 .扩展名；
// 【原话】是改时间线那一步本来要做的事（现场记录里那一句）。
const TEXT=Object.freeze({
  'find.folder':'在看【文件夹】里有哪些文件',
  'find.project':'在看项目里有哪些文件',
  'find.outside':'在看项目外有哪些文件',
  'find.ext':'在【位置】找 【类型】 文件',
  'find.media':'在【位置】找素材',
  'find.kinds':'在【位置】找几类文件',
  'find.sfx':'在自带音效库找音效',
  'find.library':'在你的素材库找素材',
  'find.download':'正在从网上下载素材',
  'find.netdisk':'在你的网盘找素材',
  'find.generate':'正在生成图片或视频',
  'find.image':'正在生成图片',
  'find.web_search':'在网上搜资料',
  'find.webpage':'在打开网页看内容',
  'look.moments':'在看【素材】第 【时刻】 秒画面',
  'look.span':'在看【素材】【起】 到 【止】 秒的 【个数】 处画面',
  'look.whole':'在抽看【素材】的画面',
  'look.edges':'在看【素材】开头和结尾',
  'look.generic':'在看【素材】',
  'look.extract':'正在抽【素材】的画面',
  'look.drawn':'在看【素材】抽出来的画面',
  'look.drawn_unknown':'在看抽出来的画面',
  'look.drawn_done':'已抽好【素材】的画面',
  'look.fetch_job':'在取回【素材】抽好的画面',
  'look.wave':'在看【素材】的声音波形图',
  'look.wave_unknown':'在看声音波形图',
  'look.picture':'在看图片【图】',
  'look.picture_unknown':'在看一张图片',
  'look.video':'在看视频【素材】',
  'listen.transcribe':'正在转写【素材】里的讲话',
  'listen.prepare':'第一次转写：正在下载本机转写工具（约 240 MB，只这一次），下好自己接着转【素材】',
  'listen.transcript':'在读【素材】的转写文字稿',
  'listen.fetch_transcript':'在取回【素材】的转写结果',
  'listen.fetch_transcript_unknown':'在取回后台的转写结果',
  'listen.subtitle_file':'在读字幕文件【文件】',
  'listen.audio':'在听【素材】的声音',
  'measure.spec':'在查【素材】的规格',
  'measure.spec_done':'已查好【素材】的规格',
  'measure.silence':'在量【素材】里的说话停顿',
  'measure.scenes':'在找【素材】里的镜头切换点',
  'measure.loudness':'在量【素材】的音量大小',
  'measure.picture_issues':'在查【素材】画面有没有黑屏卡顿',
  'measure.generic':'在检测【素材】',
  'measure.sound_range':'在量【素材】【起】 到 【止】 秒的声音',
  'measure.sound':'在量【素材】的声音',
  'measure.sound_done':'已量好【素材】的声音',
  'measure.fetch_sound':'在取回【素材】的声音测量结果',
  'read.file':'在读【文件】',
  'read.file_unknown':'在读一个文件',
  'read.doc':'在读资料【文件】',
  'read.webpage':'在读一个网页的内容',
  'read.kit_doc':'在看软件使用说明',
  'read.timeline':'在读【集名】的时间线',
  'read.episode_now':'在看这一集目前的剪辑',
  'read.timeline_format':'在看时间线格式说明',
  'read.keep':'正在备份这一集',
  'read.search_in':'在【文件】里找内容',
  'read.search':'在文件里找内容',
  'read.many':'在同时读几个文件',
  'export.episode':'正在导出【集名】成片',
  'export.generic':'正在导出成片',
  'export.wait':'在等【集名】导出完',
  'export.wait_generic':'在等成片导出完',
  // 出片的程序这一遍用的是处理器编码：成员那一行说是处理器在导、会慢
  'export.cpu':'正用处理器导出【集名】成片，慢但没卡住',
  'export.cpu_generic':'正在用处理器导出成片，慢但没卡住',
  'ask.peer':'在请【称呼】帮忙',
  'ask.user':'在问你问题，等你回答',
  'ask.tell_peer':'在告诉【称呼】一件事',
  'ask.tell_user':'在告诉你一件事',
  'ask.answer':'在回答一个问题',
  'ask.wait':'在等【谁】回话',
  'ask.wait_background':'在等后台任务跑完',
  'ask.wait_generic':'在等同伴回话',
  'ask.spawn':'在请临时帮手【称呼】加入',
  'ask.spawn_generic':'在请一位临时帮手加入',
  'ask.retire':'正在让临时帮手离开',
  'ask.cancel':'在叫另一位成员停手',
  'ask.delegate':'在请一位帮手帮忙',
  'other.command':'在运行一条命令',
  'other.tool':'在用一个工具',
  'other.external_tool':'在用一个外部工具',
  'other.kit_help':'在查软件小工具怎么用',
  'other.cut_help':'在查剪辑功能怎么用',
  'other.transcribe_help':'在查转写工具怎么用',
  'other.kit_generic':'在用软件自带的小工具',
  'other.background':'正在把任务放到后台跑',
  'other.self_check':'在自查要交给你的内容',
  'other.post':'在给【素材】做后期处理',
  'other.post_help':'在查后期工具怎么用',
  'other.wordcount':'在数一段文字的字数',
  'other.draftcheck':'在检查一份剪映草稿',
  'other.skills':'在查自己有哪些技能',
  'other.usage':'在查剩余用量额度',
  'other.preference':'在记下你的一条习惯',
  'other.write':'在写【文件】',
  'other.write_unknown':'在写一个文件',
  'other.organize':'在整理文件和文件夹',
  // 成员自己写来跑一步的脚本：说它在做的那一步，不说文件名、扩展名和「小程序」
  'other.write_step':'在准备「【步骤】」',
  'other.write_step_unknown':'在准备处理步骤',
  'other.run_step':'正在做「【步骤】」',
  'other.run_step_unknown':'正在按步骤处理',
  'other.process':'在处理【素材】',
  'other.extract_audio':'正在提取【素材】的声音',
  'other.ffmpeg_info':'在查本机支持的剪辑功能',
  'other.wait_background':'在等后台任务跑完',
  'other.stop_background':'正在停掉一条后台任务',
  'other.list_background':'在看后台有哪些任务在跑',
  'other.present':'正在把做好的文件交给你',
  'other.skill_doc':'在读一项技能说明',
  'other.memory':'在记下以后要用的事',
  'other.fetch_results':'在取回后台抽画面或量声音的结果',
  'cut.failed':'【原话】没成功',
  // 说不出是哪段素材、对方是谁时用的那一句（不往【素材】【称呼】里填字）
  'look.moments_unknown':'在看第 【时刻】 秒画面',
  'look.span_unknown':'在看 【起】 到 【止】 秒的 【个数】 处画面',
  'look.whole_unknown':'在抽看画面',
  'look.edges_unknown':'在看开头和结尾画面',
  'look.generic_unknown':'在看画面',
  'look.extract_unknown':'正在抽画面',
  'look.fetch_job_unknown':'在取回抽好的画面',
  'look.drawn_done_unknown':'已抽好画面',
  'measure.spec_unknown':'在查素材规格',
  'measure.spec_done_unknown':'已查好素材规格',
  'measure.silence_unknown':'在量说话停顿',
  'measure.scenes_unknown':'在找镜头切换点',
  'measure.loudness_unknown':'在量音量大小',
  'measure.picture_issues_unknown':'在查画面有没有黑屏卡顿',
  'measure.generic_unknown':'在检测素材',
  'measure.sound_unknown':'在量声音',
  'measure.sound_range_unknown':'在量 【起】 到 【止】 秒的声音',
  'measure.sound_done_unknown':'已量好声音',
  'measure.fetch_sound_unknown':'在取回声音测量结果',
  'listen.transcribe_unknown':'正在转写讲话',
  'listen.prepare_unknown':'第一次转写：正在下载本机转写工具（约 240 MB，只这一次），下好自己接着转',
  'other.extract_audio_unknown':'正在提取声音',
  'other.process_unknown':'在处理素材',
  'ask.peer_generic':'在请其他成员帮忙',
  'ask.tell_peer_generic':'在告诉其他成员一件事',
  'read.doc_unknown':'在读资料',
  'look.video_unknown':'在看视频',
  'listen.audio_unknown':'在听声音',
  'other.post_unknown':'在做后期处理',
});
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
// 填空：把句子里的【变量名】换成 vars 里的值，没给的换成空串；键不在表里回〔键名〕
function fill(key,vars){key=String(key);if(!own(TEXT,key))return '〔'+key+'〕';const v=vars&&typeof vars==='object'?vars:{};
  return TEXT[key].replace(/【([^【】]+)】/g,(_,n)=>own(v,n)&&v[n]!=null?String(v[n]):'');}
// 一件事：kind、照 key 和 vars 填好的 what，再加上 target、at 这些
const line=(kind,key,vars,more)=>Object.assign({kind,what:fill(key,vars||{}),key,vars:vars||{}},more);
// 说得出是哪段素材（name 是《文件名》）用 key，说不出用 key_unknown（那一句不带【素材】）；extra 是别的变量
const mat=(kind,key,name,more,extra)=>name?line(kind,key,Object.assign({素材:name},extra),more):line(kind,key+'_unknown',Object.assign({},extra),more);

const KINDS=['find','look','listen','measure','read','cut','note','export','ask','say','other'];
const TAIL=1024*1024;   // 一件活的记录只读最后这么多（长活的记录能有几十兆，页面要的是眼下在干什么）
const LIMIT=200;
const VIDEO=/\.(mp4|mov|mkv|webm|avi|m4v|mts|m2ts|flv|wmv|mpe?g|3gp)$/i;
const AUDIO=/\.(mp3|wav|m4a|aac|flac|ogg|opus|wma|aiff?)$/i;
const PICTURE=/\.(png|jpe?g|webp|bmp|gif|tiff?|heic|heif)$/i;
const MEDIA={test:s=>{const t=String(s||'').replace(/["']/g,'');return VIDEO.test(t)||AUDIO.test(t)||PICTURE.test(t);}};

// ---------- 读文件 ----------
// 一份 jsonl 的最后 TAIL 字节，一行一条；从中间读起时丢掉第一行（多半是半行），写到一半的最后一行、坏行都跳过
// 最后几行特别长（Write 的参数带着整份文件）、读到的整行太少时，往前多读一些，最多 8 兆
function tailRows(file,max=TAIL){if(!file)return [];let fd;try{fd=fs.openSync(file,'r');}catch{return [];}
  try{const size=fs.fstatSync(fd).size;let want=max,out=[];
    for(;;){const from=Math.max(0,size-want);const buf=Buffer.alloc(size-from);fs.readSync(fd,buf,0,buf.length,from);
      let text=buf.toString('utf8');if(from>0){const nl=text.indexOf('\n');text=nl<0?'':text.slice(nl+1);}
      out=[];for(const line of text.split(/\r?\n/)){const s=line.trim();if(!s)continue;try{const o=JSON.parse(s);if(o&&typeof o==='object'&&!Array.isArray(o))out.push(o);}catch{}}
      if(from===0||out.length>=20||want>=8*TAIL)return out;want*=2;}}
  catch{return [];}
  finally{try{fs.closeSync(fd);}catch{}}}

// 项目里的相对路径（/ 分隔）；指到项目外面、不存在、认不出来的回空串（不猜）。cwd：相对路径从项目里哪个文件夹算起（命令自己带的工作目录）
const SLASH=s=>path.sep==='/'?s.replace(/\\/g,'/'):s;   // Windows 写法的反斜杠在别的系统上也当分隔符
function inside(folder,p,cwd){if(typeof p!=='string')return '';let s=SLASH(p.trim().replace(/^["']|["']$/g,''));if(!s||/[$%`*?<>|\n]/.test(s))return '';
  const root=path.resolve(folder);let abs;try{abs=path.isAbsolute(s)?path.resolve(s):path.resolve(typeof cwd==='string'&&cwd?path.resolve(root,cwd):root,s);}catch{return '';}
  const rel=path.relative(root,abs);if(!rel||rel.startsWith('..')||path.isAbsolute(rel))return '';
  if(!checked(folder,abs))return '';
  return rel.split(path.sep).join('/');}
// 项目里的一个文件夹（项目本身回空串）；不是文件夹、在外面的也回空串
function dirIn(folder,p,cwd){const s=SLASH(String(p||'').trim().replace(/^["']|["']$/g,'').replace(/[\\/]+$/,''));if(!s||/[$%`*?<>|\n]/.test(s))return '';
  try{const root=path.resolve(folder);const abs=path.resolve(typeof cwd==='string'&&cwd?path.resolve(root,cwd):root,s);const r=path.relative(root,abs);
    return !r||r.startsWith('..')||path.isAbsolute(r)||!checked(folder,abs,true)?'':r.split(path.sep).join('/');}catch{return '';}}
const base=p=>String(p||'').replace(/^["']|["']$/g,'').split(/[\\/]/).pop();
const URLISH=/:\/\/|^[\w.+-]+:[^\\/]|[?&]\w+=|@[\w-]+\./;   // 网址、user:pass@host、?token=…：不拿来当名字
const VARISH=/\$[\w{(:]|%\w+%|`/;   // 命令里的变量（$SRC、${f}、$env:X、%IN%）：不是素材的名字
const book=p=>{const raw=String(p||'');if(URLISH.test(raw)||VARISH.test(raw))return '';const b=base(raw);return b?'《'+b+'》':'';};
// 给人看的秒数：最多一位小数
const sec=v=>{const r=Math.round(v*10)/10;return String(r);};
// 看某段素材的几个时刻：六个以内一个个说（look.moments），多了只说从第几秒到第几秒之间几个时刻（look.span）。回 [键, 变量]
function moments(list,name){const v=x=>name?Object.assign({素材:name},x):x;if(list.length<=6)return [name?'look.moments':'look.moments_unknown',v({时刻:list.map(sec).join('、')})];
  let lo=Infinity,hi=-Infinity;for(const v of list){if(v<lo)lo=v;if(v>hi)hi=v;}
  return [name?'look.span':'look.span_unknown',v({起:sec(lo),止:sec(hi),个数:list.length})];}
const AT_MAX=240;   // look 自己一次最多也只收这么多个时刻
const ok=v=>Number.isFinite(v)&&v>=0&&v<1e6;
// 一个时刻：12.5、1:30、0:01:30.5；认不出回 NaN
const secs=x=>{const p=String(x==null?'':x).trim().split(':');if(!p[0]||p.length>3||p.some(v=>!/^\d+(\.\d+)?$/.test(v)))return NaN;return p.reduce((a,v)=>a*60+Number(v),0);};
const round3=v=>Math.round(v*1000)/1000;

// ---------- 去掉不该给人看的 ----------
// 项目外的路径只留文件名，项目里的换成相对路径；网址只留网站名；像密钥的字串换成省略号。成员自己写的 why、say 和现场记录的话都过一遍
const ABS=/(?:\b[A-Za-z]:[\\/]|\\\\[\w.$-]+[\\/]|~[\\/]|(?<![\w.~-])\/(?:Users|home|root|tmp|var|mnt|opt|private|Volumes|etc|usr|srv|data)\/)[^\s"'`<>|，。；：、！？（）()[\]{}《》「」]*/g;
const SECRET=/\bBearer\s+[^\s"']+|\b(?:api[_-]?key|access[_-]?(?:key|token)|auth[_-]?token|token|secret|password|passwd|pwd)\b\s*[=:]\s*[^\s"',;，。]+/gi;
const KEYS=/\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abprs])[-_][-_A-Za-z0-9]{8,}|\bAKIA[0-9A-Z]{12,}|\bAIza[-_A-Za-z0-9]{20,}|\beyJ[-_A-Za-z0-9]{10,}(?:\.[-_A-Za-z0-9]+)*|\b(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{32,}\b/g;
function scrub(folder,s){return String(s||'').replace(/\[([^\]]*)\]\([^)]*\)/g,'$1')
  .replace(/\bhttps?:\/\/[^\s"'<>()（）]+/gi,m=>{try{return new URL(m).host;}catch{return '一个网址';}})
  .replace(ABS,m=>{const t=m.replace(/[.…]+$/,'');let r='';try{if(path.isAbsolute(t)){const x=path.relative(path.resolve(folder),path.resolve(t));r=!x||x.startsWith('..')||path.isAbsolute(x)?'':x.split(path.sep).join('/');}}catch{}return (r||base(t)||'…')+m.slice(t.length);})
  .replace(SECRET,'…').replace(KEYS,'…');}

// ---------- 拆命令 ----------
// 把一条命令拆成几段（; && || | & 换行、{ } 分开），每段拆成词。认双引号、单引号、PowerShell 的反引号转义和续行、bash 的反斜杠续行、# 注释；
// bash 的 <<EOF … EOF 和 PowerShell 的 @' … '@ 里是要写进文件或喂给程序的正文，不当命令。
// 只为认出在干什么，不求和 shell 一模一样。跟在 | 后面的那段带 piped（它只是在筛前面的输出）
function segments(cmd){const out=[];let seg=[],cur='',q=null,has=false,piped=false;cmd=String(cmd||'');
  const push=()=>{if(has){seg.push(cur);}cur='';has=false;};const end=next=>{push();if(seg.length){seg.piped=piped;out.push(seg);}seg=[];piped=next;};
  const skipTo=(re,from)=>{re.lastIndex=from;const m=re.exec(cmd);return m?m.index+m[0].length-1:cmd.length;};
  for(let i=0;i<cmd.length;i++){const c=cmd[i],n=cmd[i+1];
    if((c==='`'||c==='\\'&&!q)&&(n==='\n'||n==='\r')){i+=n==='\r'&&cmd[i+2]==='\n'?2:1;if(!q)push();continue;}   // 续行
    if(c==='`'&&q!=="'"&&n&&/["'`$ &|;(){}#,]/.test(n)){cur+=n;has=true;i++;continue;}   // PowerShell 的转义
    if(q){if(c===q){if(q==="'"&&n==="'"&&has&&cur){cur+="'";i++;}else q=null;}else if(c==='\\'&&q==='"'&&n==='"'){cur+='"';i++;}else cur+=c;continue;}
    if(c==='<'&&n==='<'&&!has){const m=cmd.slice(i).match(/^<<-?\s*(['"]?)([A-Za-z_]\w*)\1[^\n]*/);if(m){const nl=i+m[0].length;
      push();seg.heredoc=true;i=skipTo(new RegExp('\\n[ \\t]*'+m[2]+'[ \\t]*(?=\\r?\\n|$)','g'),nl);continue;}}
    if(c==='@'&&(n==="'"||n==='"')&&!has&&/^\r?\n/.test(cmd.slice(i+2,i+4))){push();seg.heredoc=true;i=skipTo(new RegExp('\\n'+n+'@','g'),i+2);continue;}
    if(c==='"'||c==="'"){q=c;has=true;continue;}
    if(c==='#'&&!has){const nl=cmd.indexOf('\n',i);i=nl<0?cmd.length:nl-1;continue;}
    if(c===';'||c==='\n'||c==='\r'||c==='|'||c==='&'&&(n==='&'||!has)){end(c==='|'&&n!=='|');if((c==='&'||c==='|')&&n===c)i++;continue;}
    if((c==='{'||c==='}')&&!has){end(false);continue;}
    if(/\s/.test(c)){push();continue;}
    cur+=c;has=true;}
  end(false);return out.map(clip).filter(s=>s.length);}
// 一段里去掉重定向（2>&1、> 文件、2>$null；写到文件的记在 out），再去掉开头不算命令的（& . ( 赋值 do then …）；只是给变量赋值的整段不要
function clip(s){const t=[];for(let i=0;i<s.length;i++){const m=s[i].match(/^(\d|\*)?(>>?|<)(.*)$/);if(!m){t.push(s[i]);continue;}
    const to=m[3]||s[i+1]||'';if(!m[3])i++;if(m[2]!=='<'&&!m[1]&&!/^(&\d|\$null|\/dev\/null|nul)$/i.test(to))t.out=to;}
  while(t.length){const x=t[0];
    if(/^(&|\.|!|\(|\)|do|then|else|time|exec|nohup|env|call|start|try|sudo)$/i.test(x)||/^[A-Za-z_]\w*=/.test(x)){t.shift();continue;}
    if(/^\$[\w:]+$/.test(x)&&t[1]==='='){t.splice(0,2);continue;}
    if(/^\$[\w:]+=/.test(x)){t.length=0;break;}
    if(/^\(+./.test(x)){t[0]=x.replace(/^\(+/,'');continue;}
    break;}
  t.piped=s.piped;t.heredoc=s.heredoc;return t;}
// 命令在哪个参数里：command（多数家）、cmd、CommandLine（Antigravity 原样）；Codex 这类写成数组的：["bash","-lc","…"]、["powershell","-Command","…"] 取出真正的那句
const commandOf=a=>[a.command,a.cmd,a.CommandLine,a.script].find(v=>v!=null);
function commandText(c){if(Array.isArray(c)){const a=c.map(String);const i=a.findIndex(x=>/^(-lc|-c|-Command|\/c|-command)$/i.test(x));return i>=0&&a[i+1]!=null?a.slice(i+1).join(' '):a.join(' ');}
  return typeof c==='string'?c:'';}
const exe=t=>base(t).toLowerCase().replace(/\.(exe|cmd|bat|ps1)$/,'');
// 一个选项后面的值（--at 1,5,9 或 --at 1 5 9）
function option(tokens,name){const i=tokens.findIndex(t=>t.toLowerCase()===name.toLowerCase());if(i<0)return null;const vals=[];for(let j=i+1;j<tokens.length&&!/^--?[A-Za-z]/.test(tokens[j]);j++)vals.push(tokens[j]);return vals;}
// --range 起点..终点 → [起, 止]
function range(tokens){const r=option(tokens,'--range');const m=r&&r.length?String(r[0]).split('..'):[];if(m.length!==2)return null;const a=m[0].trim()?secs(m[0]):0,b=secs(m[1]);return ok(a)&&ok(b)&&b>a?[a,b]:null;}
const helpAsked=rest=>!rest.length||/^(help|-h|--help)$/i.test(rest[0])||rest.some(t=>/^(-h|--help)$/i.test(t));
const episodeOf=x=>x&&!x.startsWith('-')?base(x).replace(/\.json$/i,''):'';
const HELP=()=>line('other','other.kit_help');

// 成员的内部名 → 称呼：称呼表里有的换成称呼；本来就是用户的字（不全是英文字母，比如临时帮手照用户的话起的名）原样；别的内部名（英文代号）回空串，不给人看
const titleOf=(called,n)=>typeof n!=='string'||!n||n.startsWith('-')?'':called&&own(called,n)?called[n]:/[^\x00-\x7f]/.test(n)?n:'';
// 在等谁：成员的称呼，owner 是「你」，desk 是软件替它跑的后台命令（later 交出去的导出这类）。认得出称呼的只说认得的；
// 只在等后台命令的说在等后台；一个称呼都认不出（内部名）就说在等同伴。回一件 ask
function waitWhat(on,called){const list=(Array.isArray(on)?on:[]).filter(v=>typeof v==='string'&&v);
  const ppl=[...new Set(list.filter(n=>n!=='desk').map(n=>n==='owner'?'你':titleOf(called,n)).filter(Boolean))];
  if(ppl.length)return line('ask','ask.wait',{谁:ppl.map(n=>n==='你'?n:'「'+n+'」').join('、')});return list.length&&list.every(n=>n==='desk')?line('ask','ask.wait_background'):line('ask','ask.wait_generic');}

// 小工具（python .creator/kit/tool.py 插件 …，审片员这类用 .creator/kit/<成员>/tool.py）
function kitCall(folder,tokens,called,e,seen){const i=tokens.findIndex(t=>/(^|[\\/])tool\.py$/i.test(t));if(i<0)return null;
  return kitDo(folder,(tokens[i+1]||'').toLowerCase(),tokens.slice(i+2),called,e,seen);}
function kitDo(folder,plugin,rest,called,e,seen){const who=n=>titleOf(called,n);
  const src=rest.find(t=>!t.startsWith('-')&&MEDIA.test(t))||'';const target=inside(folder,src);const name=book(src);
  if(!plugin||plugin.startsWith('-')||plugin==='help')return HELP();
  if(plugin==='look'){const sub=(rest[0]||'').toLowerCase();if(helpAsked(rest))return HELP();
    const file=rest.slice(1).find(t=>!t.startsWith('-'))||'';const t2=inside(folder,file)||target,n2=MEDIA.test(file)?book(file):name;
    if(sub==='job'){const j=lookJob(folder,file,seen);if(!j)return line('other','other.fetch_results');
      return j.cmd==='listen'?mat('measure','measure.fetch_sound',j.name,{target:j.target}):mat('look','look.fetch_job',j.name,{target:j.target,images:j.files.slice(-24)});}
    if(sub==='jobs')return line('other','other.fetch_results');
    if(sub==='probe')return mat('measure','measure.spec',n2,{target:t2});
    if(sub==='listen'){const r=range(rest);return r?mat('measure','measure.sound_range',n2,{target:t2,at:r},{起:sec(r[0]),止:sec(r[1])}):mat('measure','measure.sound',n2,{target:t2,at:[]});}
    if(sub==='edges')return mat('look','look.edges',n2,{target:t2,lookCall:true});
    if(sub==='frames'||sub==='sheet'){const a=option(rest,'--at');let at=a?a.flatMap(x=>x.split(/[,，]/)).slice(0,AT_MAX*4).map(secs).filter(ok):[];
      if(!at.length){const r=range(rest);if(r){const n=Math.max(1,Math.min(240,Number((option(rest,'--n')||[])[0])||12));at=n===1?[r[0]]:Array.from({length:n},(_,k)=>round3(r[0]+(r[1]-r[0])*k/(n-1)));}}
      const [key,vars]=at.length?moments(at,n2):n2?['look.whole',{素材:n2}]:['look.whole_unknown',{}];
      return line('look',key,vars,{target:t2,at:at.slice(0,AT_MAX),lookCall:true});}
    return mat('look','look.generic',n2,{target:t2});}
  if(plugin==='material'){const sub=(rest[0]||'').toLowerCase();if(helpAsked(rest)||sub==='sources')return line('other','other.transcribe_help');
    if(sub==='job'){const id=rest[1]||'';const m=id.match(/^(.+)-[0-9a-f]{10}$/);const from=m?m[1]:'';const tgt=(seen&&seen.get('material:'+id.toLowerCase()))||inside(folder,from);
      return book(from)?line('listen','listen.fetch_transcript',{素材:book(from)},{target:tgt}):line('listen','listen.fetch_transcript_unknown',{},{target:tgt});}
    const arg=rest.find((t,k)=>!t.startsWith('-')&&!/^--(mode|encoding|wait)$/i.test(rest[k-1]||''))||'';
    if(/^https?:\/\//i.test(arg))return line('read','read.webpage');
    if(VIDEO.test(arg)||AUDIO.test(arg))return mat('listen','listen.transcribe',book(arg),{target:inside(folder,arg)});
    return book(arg)?line('read','read.doc',{文件:book(arg)},{target:inside(folder,arg)}):line('read','read.doc_unknown',{},{target:inside(folder,arg)});}
  if(plugin==='cut'){const sub=(rest[0]||'').toLowerCase();if(helpAsked(rest))return line('other','other.cut_help');
    if(sub==='export'){const ep=episodeOf(rest[1]);return ep?line('export','export.episode',{集名:`《${ep}》`},{episode:ep}):line('export','export.generic',{},{episode:ep});}
    if(sub==='wait')return line('export','export.wait_generic',{},{box:/^[0-9a-f]{8}$/i.test(rest[1]||'')?rest[1].toLowerCase():''});
    if(['show','format','keep'].includes(sub))return line('read',sub==='format'?'read.timeline_format':sub==='keep'?'read.keep':'read.episode_now');
    return {skip:true};}   // 改时间线的那些步（还有 cut note），现场记录里有，不在这里重复
  if(['ask','tell','spawn','answer','retire','cancel','later'].includes(plugin)&&!rest.length)return HELP();
  if(plugin==='ask')return rest[0]==='owner'?line('ask','ask.user'):who(rest[0])?line('ask','ask.peer',{称呼:`「${who(rest[0])}」`}):line('ask','ask.peer_generic');
  if(plugin==='tell')return rest[0]==='owner'?line('ask','ask.tell_user'):who(rest[0])?line('ask','ask.tell_peer',{称呼:`「${who(rest[0])}」`}):line('ask','ask.tell_peer_generic');
  if(plugin==='answer')return line('ask','ask.answer');
  if(plugin==='wait')return waitWhat(e&&e.on,called);
  if(plugin==='spawn')return who(rest[0])?line('ask','ask.spawn',{称呼:`「${who(rest[0])}」`}):line('ask','ask.spawn_generic');
  if(plugin==='retire'||plugin==='cancel')return line('ask',plugin==='retire'?'ask.retire':'ask.cancel');
  if(plugin==='sfx')return line('find','find.sfx');
  if(plugin==='assets')return line('find','find.library');
  if(plugin==='fetch')return line('find','find.download');
  if(plugin==='netdisk')return line('find','find.netdisk');
  if(plugin==='gen')return line('find','find.generate');
  if(plugin==='check')return line('other','other.self_check');
  if(plugin==='post')return src?(name?line('other','other.post',{素材:name},{target}):line('other','other.post_unknown',{},{target})):line('other','other.post_help');
  if(plugin==='wc')return line('other','other.wordcount');
  if(plugin==='draftcheck')return line('other','other.draftcheck');
  if(plugin==='skills')return line('other','other.skills');
  if(plugin==='mcp')return line('other','other.external_tool');
  if(plugin==='usage')return line('other','other.usage');
  if(plugin==='propose')return line('other','other.preference');
  // later @插件 …（插件自己的后台等待，比如 later @cut export 集名）或 later 命令 参数…：认里面那条；里面那条认不出（跑一条命令、用小工具）就说在后台跑命令
  if(plugin==='later'){const inner=rest[0].startsWith('@')?kitDo(folder,rest[0].slice(1).toLowerCase(),rest.slice(1),called,e,seen):commandCall(folder,[rest],called,e,seen);
    return inner&&(inner.skip||!['other.command','other.kit_generic'].includes(inner.key))?inner:line('other','other.background');}
  return line('other','other.kit_generic');}

// ffmpeg、ffprobe
const FF_INFO=/^-(encoders|decoders|filters|codecs|formats|hwaccels|version|buildconf|pix_fmts|devices|muxers|demuxers|bsfs|protocols|layouts|sample_fmts)$/;
function ffCall(folder,tokens,cwd){const x=exe(tokens[0]||'');
  if(x==='ffprobe'){const f=tokens.slice(1).filter(t=>!t.startsWith('-')).reverse().find(t=>MEDIA.test(t))||'';return mat('measure','measure.spec',book(f),{target:inside(folder,f,cwd)});}
  if(x!=='ffmpeg')return null;
  const i=tokens.indexOf('-i');if(i<0)return tokens.some(t=>FF_INFO.test(t))?line('other','other.ffmpeg_info'):line('other','other.command');
  const src=tokens[i+1]||'';const target=inside(folder,src,cwd),name=book(src);
  const filters=['-af','-vf','-filter_complex','-filter:a','-filter:v','-lavfi'].map(o=>(option(tokens,o)||[]).join(' ')).join(' ');
  const ss=option(tokens,'-ss');const at=ss&&ss.length?[secs(ss[0])].filter(ok):[];
  if(/silencedetect/.test(filters))return mat('measure','measure.silence',name,{target,at});
  if(/scene|scdet/.test(filters))return mat('measure','measure.scenes',name,{target});
  const outFile=String(tokens[tokens.length-1]||'').replace(/^["']|["']$/g,'');const toNull=outFile==='-'||/^NUL$/i.test(outFile)||/^\/dev\/null$/.test(outFile)||tokens.includes('null');
  if(/ebur128|volumedetect|astats|replaygain/.test(filters)||/loudnorm/.test(filters)&&toNull)return mat('measure','measure.loudness',name,{target});
  if(/blackdetect|freezedetect|blackframe|signalstats|cropdetect/.test(filters))return mat('measure','measure.picture_issues',name,{target});
  const out=String(tokens[tokens.length-1]||'').replace(/^["']|["']$/g,'');
  if(tokens.includes('-frames:v')||tokens.includes('-vframes')||PICTURE.test(out)){if(at.length){const [key,vars]=moments(at,name);return line('look',key,vars,{target,at});}return mat('look','look.extract',name,{target,at});}
  if(out==='-'||/^NUL$/i.test(out)||tokens.includes('null'))return mat('measure','measure.generic',name,{target});
  if(AUDIO.test(out))return mat('other','other.extract_audio',name,{target});
  return mat('other','other.process',name,{target});}

// 找文件：说在哪个文件夹、找哪种文件（*.mp4、-Filter *.png、-Include *.mp4,*.mov、*.{mp4,mov}）
function extsOf(p){const s=String(p||'');const b=s.match(/\*\.\{([A-Za-z0-9,]+)\}$/);if(b)return b[1].toLowerCase().split(',');
  const out=[];for(const part of s.split(',')){const m=part.match(/\*\.([A-Za-z0-9]+)$/);if(m)out.push(m[1].toLowerCase());}return out;}
function findWhat(dir,exts){if(dir&&dir.split('/').some(x=>x.startsWith('.')))dir='';   // 软件自己的隐藏文件夹（.creator 草稿区这类）不把名字给用户看
  const where=dir?`「${dir}」里`:'项目里';const u=[...new Set(exts)];
  if(u.length===1)return line('find','find.ext',{位置:where,类型:'.'+u[0]});
  if(u.length&&u.every(x=>MEDIA.test('.'+x)))return line('find','find.media',{位置:where});
  if(u.length)return line('find','find.kinds',{位置:where});
  return dir?line('find','find.folder',{文件夹:`「${dir}」`}):line('find','find.project');}
const LIST=new Set(['ls','dir','get-childitem','gci','find','tree','fd','get-item','gi','rg']);
function listCall(folder,s,cwd){const x=exe(s[0]||'');if(!LIST.has(x)||(x==='rg'&&!s.includes('--files')))return null;
  let dir='';const exts=[];const ext=option(s,'-e')||option(s,'--extension');if(x==='fd'&&ext)exts.push(...ext.map(v=>v.replace(/^\./,'').toLowerCase()));
  let away=false;
  for(const raw of s.slice(1)){const t=raw.replace(/^["']|["']$/g,'');
    if(/[*?]/.test(t)){exts.push(...extsOf(t));const pre=t.match(/^(.+)[\\/][^\\/]*[*?]/);if(pre&&!dir)dir=dirIn(folder,pre[1],cwd);continue;}
    if((x==='dir'||x==='tree')&&/^\/[A-Za-z](:\S*)?$/.test(t))continue;   // cmd 的 dir /b、tree /f 这类开关，不是项目外的路径
    if(!t.startsWith('-')&&!dir){dir=dirIn(folder,t,cwd);if(!dir&&/^([A-Za-z]:[\\/]|[\\/]|~|\.\.)/.test(t))away=true;}}
  return away&&!dir?line('find','find.outside'):findWhat(dir,exts);}
// 在文件里找字（rg、grep、Select-String、findstr），跟在 | 后面的不算（那只是在筛前面的输出）
const SEARCH=new Set(['rg','grep','egrep','findstr','select-string','sls','ag','ack']);
function searchCall(folder,s,cwd){if(s.piped||!SEARCH.has(exe(s[0]||'')))return null;const f=s.slice(1).map(t=>inside(folder,t,cwd)).find(Boolean);
  return f?line('read','read.search_in',{文件:book(f)},{target:f}):line('read','read.search');}
// 写一个文件（cat > x <<EOF、echo … > x、Set-Content、Out-File、tee）
const ECHO=new Set(['cat','echo','printf','type','write-output','write-host']);const WRITE=new Set(['set-content','add-content','out-file','sc','ac','tee','tee-object']);
// 一步的名字：脚本文件名去掉扩展名，带汉字（「拼检查图」「核对剪点」）才算看得懂；check_cuts 这类不填
const stepOf=f=>{const raw=String(f||'');if(URLISH.test(raw)||VARISH.test(raw))return '';const n=base(raw).replace(SCRIPT,'').trim();return /[\u4e00-\u9fff]/.test(n)?n:'';};
const stepLine=(key,f)=>stepOf(f)?line('other',key,{步骤:stepOf(f)}):line('other',key+'_unknown');
const writing=f=>SCRIPT.test(base(f))?stepLine('other.write_step',f):book(f)?line('other','other.write',{文件:book(f)}):line('other','other.write_unknown');
function writeCall(s){const x=exe(s[0]||'');let f='';if(s.out&&ECHO.has(x))f=s.out;
  else if(WRITE.has(x)){const v=option(s,'-Path')||option(s,'-FilePath')||option(s,'-LiteralPath');f=(v&&v[0])||s.slice(1).find(t=>!t.startsWith('-'))||'';}
  return f?writing(f):null;}
// 读一个文件（cat、type、Get-Content、head、tail）
const READ=new Set(['cat','type','get-content','gc','more','head','tail','less','bat']);
function readCall(folder,s,cwd){if(s.piped||!READ.has(exe(s[0]||'')))return null;const f=s.slice(1).find(t=>!t.startsWith('-')&&inside(folder,t,cwd));
  return f?readFile(folder,inside(folder,f,cwd)):line('read','read.file_unknown');}
// 跑一个脚本（python x.py、node x.js、pwsh -File x.ps1、.\x.ps1）；python -c、node -e 这类现写的只说在跑一条命令
const RUN=new Set(['python','python3','py','pythonw','node','deno','bun','ruby','perl','rscript','bash','sh','zsh','powershell','pwsh','uv']);
const SCRIPT=/\.(py|pyw|js|cjs|mjs|ts|sh|ps1|bat|cmd|rb|pl|r)$/i;
function scriptCall(s){const first=String(s[0]||'').replace(/^["']|["']$/g,'');
  if(SCRIPT.test(first)&&!RUN.has(exe(first)))return stepLine('other.run_step',first);
  if(!RUN.has(exe(first)))return null;
  for(const t of s.slice(1)){if(/^(-c|-e|-m|--eval|-command|-encodedcommand|-lc)$/i.test(t))return line('other','other.command');if(SCRIPT.test(t))return stepLine('other.run_step',t);}
  return line('other','other.command');}
const FILEOPS=new Set(['copy-item','cp','copy','cpi','move-item','mv','move','mi','rename-item','ren','rni','remove-item','rm','del','rmdir','rd','ri','mkdir','md','new-item','ni']);

// 一条 shell 命令在干什么：小工具 > ffmpeg > 按先后第一段认得出的（列文件、找字、写文件、读文件、跑脚本）> 整理文件
// 外面又包了一层 powershell -Command "…"、bash -lc '…'、cmd /c "…" 的，拆开里面那句
const WRAP=new Set(['powershell','pwsh','bash','sh','cmd','zsh']);
function unwrap(segs,depth=0){const out=[];for(const s of segs){const i=s.findIndex((t,k)=>k>0&&/^(-lc|-c|-command|\/c|\/k)$/i.test(t));
  if(depth<3&&WRAP.has(exe(s[0]||''))&&i>=0&&s[i+1]!=null)out.push(...unwrap(segments(s.slice(i+1).join(' ')),depth+1));else out.push(s);}return out;}
function commandCall(folder,segs,called,e,seen,cwd){
  for(const s of segs){const k=kitCall(folder,s,called,e,seen);if(k)return k;}
  for(const s of segs){const k=ffCall(folder,s,cwd);if(k)return k;}
  for(const s of segs){const k=listCall(folder,s,cwd)||searchCall(folder,s,cwd)||writeCall(s)||readCall(folder,s,cwd)||scriptCall(s);if(k)return k;}
  if(segs.some(s=>FILEOPS.has(exe(s[0]||''))))return line('other','other.organize');
  return line('other','other.command');}
// 命令自己带的工作目录（dsh 的 cwd、Gemini 的 directory、Antigravity 的 Cwd）在项目里时，相对路径从那里算
function shellCall(folder,command,called,e,seen){const a=e&&e.args&&typeof e.args==='object'?e.args:{};const cwd=dirIn(folder,[a.cwd,a.directory,a.Cwd,a.workdir].find(v=>typeof v==='string'&&v.trim())||'');
  return commandCall(folder,unwrap(segments(commandText(command))),called,e,seen,cwd);}

// ---------- 不是 shell 的那些工具 ----------
// 文件路径在哪个参数里：file_path（Claude、dsh、Gemini）、path（Codex、MiniMax，OpenCode、Antigravity 核心补上的）、filePath（OpenCode）、
// absolute_path（老版 Gemini）、notebook_path、AbsolutePath、TargetFile。先用参数原样（核心记的 path 是转成小写的），没有再用核心记的
const PATH_KEYS=['file_path','path','filePath','absolute_path','notebook_path','AbsolutePath','TargetFile','Path'];
const pathOf=(e,args)=>{for(const k of PATH_KEYS)if(typeof args[k]==='string'&&args[k].trim())return args[k];return typeof e.path==='string'?e.path:'';};
// 读一个文本文件：转写稿、字幕算在听；小工具的说明、时间线另说
function readFile(folder,p,seen){const s=String(p||'').replace(/\\/g,'/');
  const m=s.match(/\.creator\/scratch\/material\/((.+?)-[0-9a-f]{6,})\//i);
  if(m)return line('listen','listen.transcript',{素材:book(m[2])},{target:(seen&&seen.get('material:'+m[1].toLowerCase()))||inside(folder,m[2])});
  if(/\.(srt|vtt|ass|lrc)$/i.test(s))return line('listen','listen.subtitle_file',{文件:book(s)},{target:inside(folder,p)});
  if(/(^|\/)\.creator\/kit\//.test(s))return line('read','read.kit_doc');
  const tl=s.match(/(^|\/)时间线\/([^/]+)\.json$/);if(tl)return line('read','read.timeline',{集名:`《${tl[2]}》`});
  return book(s)?line('read','read.file',{文件:book(s)},{target:inside(folder,p)}):line('read','read.file_unknown',{},{target:inside(folder,p)});}
// 读一张图、一段视频或声音：抽出来的图说是哪段素材的（同一件活里 look.evidence 记下的），声音波形图另说
const frameAt=f=>{const m=String(f).match(/frame_\d+_(\d{7})\.\w+$/);return m?[Number(m[1])/1000]:null;};
// 记下一批抽出来的图（量声音时还有试听用的声音）是哪段素材的：frame_序号_毫秒.png 自带时刻，sheet_N.png 是那一步第 N 组 24 个时刻，
// 量声音的波形图和试听声音是那一步的起止
function remember(seen,files,target,at,wave){if(!seen)return;at=Array.isArray(at)?at:[];for(const f of files){const k=f.match(/sheet_(\d+)\.\w+$/);
  seen.set(f.toLowerCase(),{target,at:frameAt(f)||(k?at.slice((k[1]-1)*24,k[1]*24):wave?at:[]),wave});}}
// 后台抽帧（一次抽很多帧、整段量声音）：.creator/scratch/look_jobs/<编号>/ 里 request.json 有参数，跑完 response.json 里有抽出来的图
const readJson=(folder,f)=>{try{const hit=checked(folder,f);if(!hit||hit.st.size>8*1024*1024)return null;let t=fs.readFileSync(hit.file,'utf8');if(t.charCodeAt(0)===0xFEFF)t=t.slice(1);return JSON.parse(t);}catch{return null;}};
function lookJob(folder,id,seen){if(!/^[0-9a-f]{24}$/.test(String(id)))return null;const dir=path.join(folder,'.creator','scratch','look_jobs',String(id));
  const req=readJson(folder,path.join(dir,'request.json')),res=readJson(folder,path.join(dir,'response.json'));if(!req||!Array.isArray(req.args))return null;
  const args=req.args.map(String);const text=String(res&&res.text||'');
  const c=kitDo(folder,'look',args,{},null,null);const src=args[1]||'';let all=[...text.matchAll(/"path":\s*"([^"]+)"/g)].map(m=>inside(folder,m[1])).filter(Boolean);
  // frames、sheet、overview 现在默认回几行人话、没有 "path"：从字里认出 .creator/scratch/look_<编号>/ 下的图；单张图多时回话只写第一张，同一文件夹的 result.json 里列着全部
  if(!all.length){const said=[...text.matchAll(/\.creator\/scratch\/look_[0-9a-f]+\/[^\s"'<>|（）()，,。；;：:、]+?\.(?:png|jpe?g)(?![\w.])/gi)].map(m=>inside(folder,m[0])).filter(Boolean);
    const listed=[...new Set(said.map(f=>f.slice(0,f.lastIndexOf('/'))))].flatMap(d=>{const r=readJson(folder,path.join(folder,d,'result.json'));return r&&Array.isArray(r.files)?r.files.map(x=>inside(folder,x&&x.path)).filter(Boolean):[];});
    all=[...new Set(said.concat(listed))];}
  const j={cmd:String(args[0]||'').toLowerCase(),target:c.target||'',name:book(src),at:c.at||[],files:all.filter(f=>PICTURE.test(f))};remember(seen,all,j.target,j.at,j.cmd==='listen');return j;}
function mediaRead(folder,p,seen){const r=inside(folder,p);const s=String(p||'').replace(/\\/g,'/');const got=seen&&r?seen.get(r.toLowerCase()):null;const src=got?got.target:'';
  // 藏起来的文件夹（.creator 这类）里的临时文件不报名字
  const own=s.split('/').slice(0,-1).some(x=>x.startsWith('.')&&x!=='.'&&x!=='..')?'':book(s);
  if(VIDEO.test(s))return own?line('look','look.video',{素材:own},{target:r}):line('look','look.video_unknown',{},{target:r});
  if(AUDIO.test(s))return src&&book(src)?line('listen','listen.audio',{素材:book(src)},{target:src,at:got.at}):own?line('listen','listen.audio',{素材:own},{target:r}):line('listen','listen.audio_unknown',{},{target:r});
  if(!/(^|\/)\.creator\/scratch\//i.test(s))return book(s)?line('look','look.picture',{图:book(s)},{target:r,images:r?[r]:[]}):line('look','look.picture_unknown',{},{target:r,images:r?[r]:[]});
  if(/(^|\/)wave\.(png|jpe?g)$/i.test(s)||got&&got.wave)return line('look',src?'look.wave':'look.wave_unknown',src?{素材:book(src)}:{},{target:src,at:src?got.at:[],images:r?[r]:[]});
  return line('look',src?'look.drawn':'look.drawn_unknown',src?{素材:book(src)}:{},{target:src,at:src&&got.at?got.at:[],images:r?[r]:[]});}

const FIND_NAMES=/^(glob|ls|list|list_directory|list_dir|find_files|find_by_name|file_search|listfiles|list_files)$/i;
const GREP_NAMES=/^(grep|grep_search|search_file_content|search|codebase_search|search_files)$/i;
const READ_NAMES=/^(read|read_file|readfile|view_file|view_content_chunk|view_code_item)$/i;
const SKIP=/^(todo_?write|todo_?read|todo_?list|write_todos|update_plan|think|tool_?search|exit_?plan_?mode|enter_?plan_?mode|working_directory|create_goal|get_goal|update_goal|list_?mcp_?resources)$/i;
function findTool(folder,args){const pat=String([args.pattern,args.glob,args.Pattern,args.include].find(v=>typeof v==='string')||'');let exts=extsOf(pat);
  if(Array.isArray(args.Extensions))exts=exts.concat(args.Extensions.map(x=>String(x).replace(/^\./,'').toLowerCase()));
  const d=[args.path,args.dir_path,args.directory,args.DirectoryPath,args.SearchDirectory].find(v=>typeof v==='string'&&v.trim());
  let dir=d?dirIn(folder,d):'';if(!dir){const pre=pat.replace(/\\/g,'/').match(/^([^*?{]+)\//);if(pre)dir=dirIn(folder,pre[1]);}
  return findWhat(dir,exts);}
function toolCall(folder,e,called,seen){const args=e.args&&typeof e.args==='object'&&!Array.isArray(e.args)?e.args:{};const name=String(e.name||'');const canon=e.canon||null;const p=pathOf(e,args);
  if(canon==='shell')return shellCall(folder,commandOf(args),called,e,seen);
  if(/^mcp__/i.test(name))return line('other','other.external_tool');
  if(SKIP.test(name))return {skip:true};
  if(canon==='read_image'||(canon==='read'||READ_NAMES.test(name))&&MEDIA.test(p))return mediaRead(folder,p,seen);
  if(FIND_NAMES.test(name))return findTool(folder,args);
  if(GREP_NAMES.test(name)){const f=inside(folder,p);return f?line('read','read.search_in',{文件:book(f)},{target:f}):line('read','read.search');}
  if(/^(web_?search|google_web_search|search_web)$/i.test(name))return line('find','find.web_search');
  if(/^(web_?fetch|fetch|read_url_content)$/i.test(name))return line('find','find.webpage');
  if(/^read_many_files$/i.test(name))return line('read','read.many');
  if(canon==='read'||READ_NAMES.test(name))return readFile(folder,p,seen);
  if(canon==='write')return writing(p);
  if(canon==='delegate'||/^(task|agent)$/i.test(name))return line('ask','ask.delegate');
  if(/^(task_?output|bash_?output|job_output|await_background|wait_?for|command_status|read_terminal)$/i.test(name))return line('other','other.wait_background');
  if(/^(kill_?shell|kill_?bash|task_?stop|job_kill)$/i.test(name))return line('other','other.stop_background');
  if(/^(task_?list|job_list)$/i.test(name))return line('other','other.list_background');
  if(/^(ask_?user_?question|ask_user)$/i.test(name))return line('ask','ask.user');
  if(/^generate_image$/i.test(name))return line('find','find.image');
  if(/^present$/i.test(name))return line('other','other.present');
  if(/^skill$/i.test(name))return line('other','other.skill_doc');
  if(/^save_memory$/i.test(name))return line('other','other.memory');
  return line('other','other.tool');}

// 成员调工具时自己写的说明（description、reason、explanation）：只有是中文时才给（去掉空白、标点、符号后汉字过半；先去掉路径、密钥再数），
// 不然给空串（Claude 这类常写英文说明，原样给人看是一行英文）。现场记录里 cut 命令的 --why 是成员照规矩写的，不走这里
const HAN=/\p{Script=Han}/gu;
const chinese=s=>{const t=String(s||'').replace(/[\s\p{P}\p{S}\p{N}]/gu,'');return !!t&&(t.match(HAN)||[]).length*2>t.length;};
const whyOf=(folder,args)=>{const a=args&&typeof args==='object'?args:{};const w=[a.description,a.reason,a.explanation,a.justification].find(v=>typeof v==='string'&&v.trim());
  if(!w)return '';const s=w.trim().split('\n')[0].slice(0,80);return chinese(scrub(folder,s))?s:'';};
const clean=s=>String(s||'').replace(/\s+/g,' ').trim();

// 一件活的记录 → 一条条事。seen：这件活里抽出来的图是哪段素材、哪一秒的，转写编号是哪段素材的（后面读到它们时说得出来）
function fromJob(folder,seat,job,called){const rows=tailRows(checked(folder,path.join(folder,'.creator','jobs',String(job),'events.jsonl'))?.file);const out=[];let open=null;const seen=new Map();const pend=[];
  const item=(t,o)=>Object.assign({t,seat,job,kind:'other',what:'',key:'',vars:{},why:'',target:'',at:[],images:[],progress:null},o);
  for(const e of rows){const t=Number(e.t)||0;
    try{
    if(e.kind==='tool'){const c=toolCall(folder,e,called,seen);if(!c||c.skip){open=null;continue;}
      const it=item(t,{kind:c.kind,what:c.what,key:c.key,vars:c.vars,why:whyOf(folder,e.args),target:c.target||'',at:c.target?(c.at||[]):[],images:c.images||[]});if(c.episode)it.episode=c.episode;if(c.box)it.box=c.box;
      out.push(it);open=it;if(c.lookCall){pend.push(it);if(pend.length>8)pend.shift();}continue;}
    if(e.kind==='look.evidence'){const cmd=String(e.command||'');const src=inside(folder,e.source);const files=(Array.isArray(e.files)?e.files:[]).map(f=>inside(folder,f)).filter(Boolean);const imgs=files.filter(f=>PICTURE.test(f));
      if(cmd!=='listen'&&cmd!=='probe'){const k=pend.findIndex(x=>!x.images.length&&(x.target===src||!x.target||!src));   // 这一批里最早一条还没配上图的、对得上素材的
        if(k>=0){const it=pend.splice(k,1)[0];remember(seen,files,src,it.at,false);it.images=it.images.concat(imgs).slice(-24);if(!it.target&&src){it.target=src;}continue;}}
      const mine=open&&(!open.target||!src||open.target===src);remember(seen,files,src,mine&&(open.kind==='look'||open.kind==='measure')?open.at:[],cmd==='listen');
      if(cmd==='listen'||cmd==='probe'){if(mine&&open.kind==='measure'){if(!open.target)open.target=src;}else out.push(item(t,mat('measure',cmd==='probe'?'measure.spec_done':'measure.sound_done',book(e.source),{target:src})));continue;}
      if(mine&&open.kind==='look'){open.images=open.images.concat(imgs).slice(-24);if(!open.target)open.target=src;}
      else out.push(item(t,mat('look','look.drawn_done',book(e.source),{target:src,images:imgs})));continue;}
    if(e.kind==='look.started'){const j=lookJob(folder,e.job,seen);if(j&&j.cmd!=='listen'&&open&&open.kind==='look'&&(!open.target||open.target===j.target)){open.images=open.images.concat(j.files).slice(-24);if(!open.target)open.target=j.target;}continue;}
    if(e.kind==='material.transcribing'){const target=inside(folder,e.source);if(typeof e.job==='string'&&target)seen.set('material:'+e.job.toLowerCase(),target);
      if(open&&open.kind==='listen'&&(!open.target||open.target===target)){if(!open.target)open.target=target;}
      else out.push(item(t,mat('listen','listen.transcribe',book(e.source),{target})));continue;}
    if(e.kind==='material.preparing'){out.push(item(t,mat('listen','listen.prepare',book(e.source),{target:inside(folder,e.source)})));continue;}   // 这台电脑第一次转写，软件自己在后台下载本机转写工具
    if(e.kind==='say'){const text=clean(scrub(folder,e.text));if(text&&chinese(text))out.push(item(t,{kind:'say',what:text.length>1600?text.slice(0,1599)+'…':text}));continue;}   // 成员自己说的话原样，不套句子表；不是中文的不给（用户是中文用户，英文的话不摆出来）
    if(e.kind==='wait'){out.push(item(t,waitWhat(e.on,called)));continue;}
    }catch{}   // 一行坏了只丢这一行
  }
  return out;}

// 现场记录 → 改时间线的那几步（只要 done 和 fail；aim 只用来更新「这位现在在干什么」）
function fromLive(folder,episode,want){if(!episode||/[\\/]/.test(episode))return {items:[],aims:[]};
  const rows=tailRows(checked(folder,path.join(folder,'.creator','cut',episode+'.live.jsonl'))?.file);const items=[],aims=[];
  for(const r of rows){if(typeof r.seat!=='string'||!r.seat||!want.has(r.seat+'|'+r.job))continue;const t=Number(r.t)||0;
    // what 是 ops.py 写的那一句（cut）或成员自己给的（note），原样；只有 fail 那一行用 cut.failed 包一层
    const it={t,seat:r.seat,job:r.job,kind:r.op==='note'?'note':'cut',what:typeof r.what==='string'?clean(r.what):'',key:'',vars:{},why:typeof r.why==='string'?clean(r.why):'',target:'',at:Number.isFinite(r.at)?[r.at]:[],images:[],progress:null,track:r.track||null,clip:r.clip||null,phase:r.phase};
    if(r.op==='note'){const tgt=inside(folder,r.target);if(tgt)it.target=tgt;}
    if(r.phase==='aim')aims.push(it);else if(r.phase==='done')items.push(it);else if(r.phase==='fail')items.push(Object.assign(it,line(it.kind,'cut.failed',{原话:it.what})));}
  return {items,aims};}

// 导出的进度：cut wait 给了编号就看那一次（.creator/scratch/cut/<编号>/result.json 的 percent），不然看这一集最近一次 cut export
function exportBox(folder,episode,box,after,cache){
  const root=path.join(folder,'.creator','scratch','cut');
  if(!(cache.ok??=!!checked(folder,root,true)))return null;
  const request=dir=>{
    if(!cache.requests.has(dir)){
      const req=readJson(folder,path.join(dir,'request.json'));
      cache.requests.set(dir,req&&typeof req==='object'&&!Array.isArray(req)?{dir,req}:null);
    }
    return cache.requests.get(dir);
  };
  if(box)return request(path.join(root,box));
  if(!cache.list){
    cache.list=[];
    let names;try{names=fs.readdirSync(root);}catch{return null;}
    for(const n of names){
      const dir=path.join(root,n),hit=checked(folder,path.join(dir,'request.json'));
      if(hit)cache.list.push({dir,m:hit.st.mtimeMs});
    }
    cache.list.sort((a,b)=>a.m-b.m);
  }
  // 只在本次刷新共享。按时间找最早符合的请求，下一次要能读到新进度。
  for(const {dir,m} of cache.list){
    if(Number.isFinite(after)&&m<after*1000-2000)continue;
    const b=request(dir);
    if(b&&(!episode||b.req.file==='时间线/'+episode+'.json'))return b;
  }
  return null;
}
// 这一遍用的是不是处理器编码（出片的程序选定编码器后写进 result.json，headless.cjs）
function cpuOf(res){return !!res&&typeof res==='object'&&res.encoder==='libx264'&&res.state!=='done';}
function progressOf(res){
  if(!res||typeof res!=='object')return null;
  if(res.state==='done')return 1;
  // 还没读到有效的进度时只显示正在导出。结束前不从四舍五入猜出 100%。
  return Number.isFinite(res.percent)&&res.percent>0&&res.percent<100?res.percent/100:null;}

// 成员的内部名 → 用户看到的称呼（项目设置里的 title，Viola默认「Viola」）；临时帮手撤回以后项目设置里没有它了，
// 称呼从项目记录（.creator/events.jsonl）里叫它来、撤回它的那一行（seat.spawn、seat.retire 带 title）找。读不到的不在表里（不给人看内部名）
const SPAWNED=new Map();   // 项目记录 → {样子, 临时帮手的称呼}
function spawned(folder){const file=path.join(folder,'.creator','events.jsonl'),st=checked(folder,file)?.st;if(!st)return {};
  const mark=st.size+'|'+st.mtimeMs,hit=SPAWNED.get(file);if(hit&&hit.mark===mark)return hit.names;const names={};
  for(const e of tailRows(file))if((e.kind==='seat.spawn'||e.kind==='seat.retire')&&typeof e.seat==='string'&&typeof e.title==='string'&&e.title.trim())names[e.seat]=e.title.trim();
  SPAWNED.delete(file);SPAWNED.set(file,{mark,names});if(SPAWNED.size>16)SPAWNED.delete(SPAWNED.keys().next().value);return names;}
function titles(folder){const out=Object.assign(Object.create(null),{viola:'Viola'},spawned(folder));try{const p=readJson(folder,path.join(folder,'.creator','project.json'));
  for(const [n,i] of Object.entries(p.seats||{}))if(i&&typeof i.title==='string'&&i.title.trim())out[n]=i.title.trim();}catch{}return out;}

// 对外：read(folder, {jobs:[{seat, job}], episode, limit}) → {seats: {seat: 最近一件事}, items: [按时间先后，最多 limit 条]}
const CACHE=new Map();   // 一件活的记录文件 → {样子, 认出来的事}；文件没变（大小、修改时间）就不再读
function jobItems(folder,seat,job,called){const file=path.join(folder,'.creator','jobs',String(job),'events.jsonl'),st=checked(folder,file)?.st;if(!st)return [];
  const key=file+'|'+seat,mark=st.size+'|'+st.mtimeMs+'|'+JSON.stringify(called);const hit=CACHE.get(key);
  let got=hit&&hit.mark===mark?hit.items:null;if(!got){got=fromJob(folder,seat,job,called);CACHE.delete(key);CACHE.set(key,{mark,items:got});if(CACHE.size>32)CACHE.delete(CACHE.keys().next().value);}
  // 图每次都再查一遍还在不在（记录没变、图被删了的，不给页面一个打不开的路径）
  const here=new Map(),has=f=>{if(!here.has(f)){let ok=false;try{ok=!!checked(folder,path.join(folder,...f.split('/')));}catch{}here.set(f,ok);}return here.get(f);};
  return got.map(x=>Object.assign({},x,{at:x.at.slice(),images:x.images.filter(has)}));}
function read(folder,o){o=o||{};const seenJob=new Set();
  const jobs=(Array.isArray(o.jobs)?o.jobs:[]).filter(j=>j&&typeof j.seat==='string'&&j.seat&&j.job!=null&&/^[\w-]+$/.test(String(j.job))&&!seenJob.has(j.seat+'|'+j.job)&&seenJob.add(j.seat+'|'+j.job));
  const limit=Math.max(1,Math.min(2000,Number(o.limit)||LIMIT));
  const called=titles(folder);let items=[];for(const j of jobs)items=items.concat(jobItems(folder,j.seat,j.job,called));
  const want=new Set(jobs.map(j=>j.seat+'|'+j.job));const live=fromLive(folder,o.episode,want);items=items.concat(live.items);
  items.sort((a,b)=>a.t-b.t);
  // 套句子表的：变量各自去掉不该给人看的，再照表重新填（what 始终正好是 fill(key, vars)）；成员自己的话、现场记录的那一句整句过一遍
  for(const it of items.concat(live.aims)){if(it.key){it.vars=Object.fromEntries(Object.entries(it.vars).map(([k,v])=>[k,typeof v==='string'?scrub(folder,v):v]));it.what=fill(it.key,it.vars);}
    else it.what=scrub(folder,it.what);it.why=scrub(folder,it.why);}
  const cache={requests:new Map()};
  for(const it of items)if(it.kind==='export'){
    const b=exportBox(folder,it.episode||o.episode,it.box,it.t,cache);
    if(b&&!('result' in b))b.result=readJson(folder,path.join(b.dir,'result.json'));
    it.progress=progressOf(b?.result);
    const ep=b&&it.box&&typeof b.req.file==='string'?episodeOf(b.req.file):'';if(ep)Object.assign(it,line(it.kind,'export.wait',{集名:`《${ep}》`}));
    if(b&&cpuOf(b.result)){const e2=ep||(typeof b.req.file==='string'?episodeOf(b.req.file):'');Object.assign(it,e2?line(it.kind,'export.cpu',{集名:`《${e2}》`}):line(it.kind,'export.cpu_generic',{}));it.cpu=true;}
    delete it.episode;delete it.box;}
  for(const it of items){delete it.phase;}
  const seats={};for(const it of items.concat(live.aims)){const s=seats[it.seat];if(!s||it.t>=s.t){const c=Object.assign({},it);delete c.seat;delete c.phase;seats[it.seat]=c;}}   // 先算每位最近一件，再截断：话多的一位不会把别人挤掉
  return {seats,items:items.slice(-limit)};}

module.exports={read,KINDS,TEXT,fill,segments,shellCall,toolCall,inside,tailRows,scrub};
