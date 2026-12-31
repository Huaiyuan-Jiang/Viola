// 剪辑页「文件」菜单里的三件事（页面这一半）：打开小薇工程、导出小薇工程、收回改好的工程。格式和主进程那一半见 工程文件格式.md。
// 和「导出剪辑工程」（export-ui.js 的 handoff，OTIO、FCPXML，给别的剪辑软件）是两回事：这里出的是一个 .viola 文件，对方装了小薇，双击接着剪。
// 导出：先问主进程这一集要带什么（project-plan），把会发出去的说清楚，再导（project-pack）。平时只有两三句话和一个「导出」，别的收着；换不上处理好的画面、要先停下的排在最前面。
// 打开的那张卡两套界面共用，在 ../open-project-ui.js。
(function(root){
  'use strict';
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  // 用户看得到的字都在这里。{} 里的由软件填
  const WORDS={
    menu:'文件',menuTip:'打开、导出、收回小薇工程',
    open:'打开小薇工程',openTip:'对方发来的小薇工程文件（.viola），打开是一个新项目',
    out:'导出小薇工程',outTip:'发给别的装了小薇的电脑，双击接着剪',
    back:'收回小薇工程',backTip:'对方改完发回来的小薇工程文件，收成这一集的新版本',
    // 导出：看清楚的那一屏
    empty:'时间线上还没有东西，先放点素材再导出。',
    looking:'正在看这一集要带哪些素材…',
    lead:'「{name}」会做成一个小薇工程文件，大约 {size}。发给其他装了小薇的 Windows 电脑，对方双击就能接着剪。',
    used:'只带片子里用到的画面，剪口前后各多带 3 秒，对方看得到这几秒。',
    tight:'只带片子里用到的画面，剪口前后不多带。',
    whole:'素材整条都带上，剪掉的内容也在里面，对方看得到。',
    wholeMended:'做过后期处理的素材不会整条带，只带片子里用到的部分。处理过的几秒只放处理好的画面，不带那几秒的原片；同一份素材里没处理过的画面，用到了还是会带上。',
    held:'有 {n} 处现在还不能发出去，处理好再导出：',toPost:'去后期页',
    lost:'这一集少了 {list}，是更新的小薇才有的。点「先更新」，更新后再导出就能补回来。',update:'先更新',
    mended:'有 {n} 段放的是处理好的画面，没处理过的原片不在文件里。',
    forced:'这几处你还没点「用这一版」，或者选了用原片，文件里放的也是处理好的画面：',
    single:'这一集的画面只有一整条视频，对方改不了里面的字幕，也换不了镜头。',
    compounds:'有 {n} 个复合片段会变成一整段，对方拆不开。',
    covers:'有 {n} 处是用贴纸、色块、裁剪这些盖住的，对方挪开就看得见底下的画面。',
    must:'有 {n} 份素材只能整条带，片子里没用到的几秒也会发出去。',
    mustRow:'{name}，{size}。{why}',mustExtra:'多带出去的是它的 {list}。',mustVoice:'静音了的原声也在里面。',
    places:'有 {n} 份素材里写着拍摄地点，对方查得到。',
    fonts:'用了{list}。对方电脑上没有装的话，这几条字会换成微软雅黑。',font:'「{name}」（{n} 条）',
    words:'会一起发出去的文字，共 {n} 项',episode:'集名',tracks:'轨道名',markers:'标记',shots:'镜头名',
    more:'更多选项',carry:'带多少画面',
    optUsed:'只带用到的画面，{size}',optWhole:'带整条素材，{size}',optWholeTip:'对方能重新挑镜头。剪掉的内容也都在里面。',
    optTight:'不留余量',optTightTip:'剪口前后那 3 秒不带，对方看不到，也不能往外拉。',
    optHidden:'带上藏起来的 {n} 段',optSilent:'带上静音了的 {n} 段原声',optSilentTip:'里面说过的话，对方听得到。',
    span:'{a} 到 {b}',jump:'跳到这一秒',sep:'、',
    go:'导出',cancel:'取消',close:'关闭',retry:'再看一遍',
    // 导出：正在做、做完
    preparing:'正在准备…',cut:'正在准备素材，{p}%',write:'正在生成小薇工程文件，{p}%',stop:'停下',stopping:'正在停下…',
    stopped:'已经停下，没有留下文件。',changed:'这一集刚才又改过，上面已经换成新的。看一眼，再点一次「导出」。',
    done:'导出好了，{size}。',where:'存在项目里的「{file}」。',inside:'这个文件里带了什么',big:'文件超过 30 MB，请用网盘发给对方。',reveal:'在文件夹里显示',
    cutOff:'上一次还没导完就换了项目，已经停下了。再点一次「导出」就行。',
    toast:'小薇工程导出好了：{file}',failed:'没导出来：{why}',failedToast:'小薇工程没导出来：{why}',
    // 收回来
    taking:'正在看「{file}」里面是哪一集…',
    same:'这是「{name}」改好的一版。你导出以后，这边没有再改过。',sameHow:'收回来以后，这一集换成对方改好的，你原来那一版存进备份。',
    both:'这是「{name}」改好的一版。你导出以后，这边也改过。',bothHow:'两份都会留着：你的不动，对方的另放成一集。',
    again:'这一版已经收过了，不用再收。',other:'这份小薇工程文件不是从这个项目导出去的，收不进来。可以点「当成新项目打开」。',
    before:'对方是在旧版小薇里改的，少了 {list}。',newer:'里面有 {list}，这一版小薇显示不出来。点「先更新」，更新后再收就全了。',
    take:'收回来',takeAnyway:'先这样收回来',asNew:'当成新项目打开',
    takeStep:'正在收回来，{p}%',takeStopped:'已经停下，这一集没有动。',
    tookVersion:'收好了，「{name}」已经换成对方改好的这一版。你原来那一版在「{backup}」。',tookBeside:'收好了，对方那一版另放成了「{name}」，你的没有动。',
    gone:'有 {n} 份素材没有带过来：{list}。',good:'好',
    // 这一集现在还动不了
    conflict:'这一集两边同时有改动，先选好留哪一份再来。',cutting:'还有成员在剪这一集，等做完再来。',unsaved:'这一集还没存好，过一会儿再来。'};
  const w=(k,v)=>WORDS[k].replace(/\{(\w+)\}/g,(m,n)=>v&&v[n]!=null?v[n]:m);
  const size=n=>root.ProjectOpen.size(n),several=list=>root.ProjectOpen.several(list);
  const BIG=30*(1<<20),FEW=3;   // 单子不超过三条就摊开，多了收起来
  const WHEN=/^第 [\d.]+ 秒到 [\d.]+ 秒的/;   // 主进程那句话开头的时间：按钮上已经写着，不再说一遍
  const at=s=>{s=Math.max(0,Math.floor(s+1e-6));const h=Math.floor(s/3600),m=Math.floor(s/60)%60;return (h?h+':'+String(m).padStart(2,'0'):m)+':'+String(s%60).padStart(2,'0');};
  const span=(a,b)=>at(a)===at(b)?at(a):w('span',{a:at(a),b:at(b)});
  const stem=f=>String(f||'').split('/').pop().replace(/\.json$/i,'');
  // 主进程没成时，有的抛错，有的回 {error, code, rows}（隔着进程抛过来只剩一句话，带不了 code）：两种都当没成
  async function ask(ctx,op,o){let r;
    try{r=await ctx.api.cut(op,{folder:ctx.folder,...o});}catch(e){throw Error(String(e&&e.message||e||'').replace(/^Error invoking remote method '[^']+': (Error: )?/,'').split('\x1e')[0]);}
    if(r&&r.error)throw Object.assign(Error(r.error),{code:r.code,rows:r.rows,running:r.running});return r||{};}

  // ---- 两个框共用的 ----
  // j：ctx 页面交来的（见 page.js 的 projectCtx）；busy 正在做，这时 Esc 不关
  function frame(j,title){const d=j.d=el('dialog','cut-dialog cut-ex cut-pf');d.setAttribute('aria-label',title);
    j.body=el('div','cut-pf-body');j.foot=el('div','cut-ex-foot');d.append(el('h2','',title),j.body,j.foot);
    d.addEventListener('keydown',e=>e.stopPropagation());
    d.addEventListener('cancel',e=>{e.preventDefault();if(!j.busy)shut(j);});
    d.addEventListener('close',()=>{if(d.open)return;d.remove();if(!j.busy&&j.gone)j.gone();});   // 正在做的时候离开剪辑页：框收起来，活接着做
    return present(j);}
  function present(j){if(!j.d.isConnected)j.ctx.host.append(j.d);if(!j.d.open)j.d.showModal();return j;}
  // 关掉以后焦点回到顶栏的「文件」。点了时间跳过去的不回，焦点给时间线
  function shut(j,back=true){if(j.d.open)j.d.close();if(back)j.ctx.from.focus();}
  function buttons(j,...list){j.foot.replaceChildren();let main=null;
    for(const [text,fn,kind] of list){const b=el('button',kind==='main'?'cut-ex-go':'cut-ex-cancel',text);b.type='button';b.onclick=fn;j.foot.append(b);if(kind==='main')main=b;}
    (main||j.foot.children[0]).focus();return j.foot.children;}
  const para=(cls,text)=>text?el('p',cls,text):null;
  const fill=(box,...parts)=>box.replaceChildren(...parts.filter(Boolean));
  function said(text,bad){const p=el('p','cut-ex-state'+(bad?' bad':''),text||'');p.setAttribute('role','status');return p;}
  function progress(j,stop){const line=el('div','cut-ex-bar'),i=el('i');line.append(i);j.bar=i;j.say=said(w('preparing'));
    fill(j.body,line,j.say);const b=buttons(j,[w('stop'),()=>{if(j.stopping)return;j.stopping=true;b[0].disabled=true;j.say.textContent=w('stopping');stop();}]);}
  // 能展开的一条：summary 就是要说的那句
  function fold(text,rows,open,cls){const d=el('details','cut-pf-fold'+(cls?' '+cls:'')),box=el('div','cut-pf-list');d.append(el('summary','',text),box);box.append(...rows);d.open=!!open;return d;}
  function jump(j,x,more){const row=el('span','cut-pf-it'),b=el('button','cut-pf-at',span(x.from,x.to));b.type='button';b.title=w('jump');b.onclick=()=>{shut(j,false);j.ctx.seek(x.from);};
    row.append(b);if(more)row.append(el('span','',more));return row;}

  // ---- 导出 ----
  const jobs=new Map(),broken=new Set();   // jobs：项目文件夹 → 这个项目的那一次导出。正在导时离开剪辑页照样导完，回来点「导出小薇工程」接着看；换了项目主进程就停下，记在 broken 里，回来说一声
  async function out(ctx){
    const old=jobs.get(ctx.folder);if(old&&(old.busy||old.late||old.d.open)){present(old);return;}   // late：离开以后才导完，还没跟用户说过
    if(ctx.empty())return ctx.toast(w('empty'));
    const j={ctx,opt:{mode:'used',margin:3,hidden:false,silent:false},busy:false,stopping:false};
    j.gone=()=>{if(jobs.get(ctx.folder)===j)jobs.delete(ctx.folder);};
    jobs.set(ctx.folder,frame(j,w('out')));
    return look(j,broken.delete(ctx.folder)?w('cutOff'):'');}
  async function look(j,note){
    fill(j.body,said(w('looking')));buttons(j,[w('cancel'),()=>shut(j)]);
    try{const ep=j.ep=await j.ctx.ready();if(ep.why)throw Error(w(ep.why));
      const p=await ask(j.ctx,'project-plan',{file:ep.file,hash:ep.hash,...j.opt});if(!j.d.open)return;
      j.plan=p;plan(j,note);
    }catch(e){if(!j.d.open)return;fill(j.body,said(e.message,true));buttons(j,[w('close'),()=>shut(j)],[w('retry'),()=>look(j),'main']);}}

  // 勾了「不留余量」「带上藏起来的」这些，带的东西就变了：照新选的再问一遍，回来重画，焦点和翻到的地方不动
  async function again(j,i){const my=j.asked=(j.asked||0)+1,p=await ask(j.ctx,'project-plan',{file:j.ep.file,hash:j.ep.hash,...j.opt}).catch(()=>null);
    if(!p||my!==j.asked||!j.d.open||j.busy)return;const top=j.body.scrollTop;j.plan=p;plan(j);j.body.scrollTop=top;const to=j.body.querySelectorAll('input')[i];if(to)to.focus();}

  function plan(j,note,bad){const p=j.plan,o=j.opt,held=p.held||[],lost=p.lost||[],forced=p.forced||[],mended=[...(p.mended_at||[]),...forced];
    const parts=[];
    if(held.length){const box=el('div','cut-ex-warn cut-pf-held');box.setAttribute('role','alert');box.append(el('p','',w('held',{n:held.length})));
      for(const x of held)box.append(jump(j,x,String(x.say||'').replace(WHEN,'')));
      const b=el('button','cut-ex-again',w('toPost'));b.type='button';b.onclick=()=>{shut(j,false);j.ctx.openPost((held.find(x=>x.id)||{}).id);};box.append(b);parts.push(box);}
    if(lost.length){const box=el('div','cut-ex-warn cut-pf-lost'),b=el('button','cut-ex-again',w('update'));b.type='button';b.onclick=()=>{shut(j,false);root.ProjectOpen.update();};
      box.append(el('p','',w('lost',{list:several(lost)})),b);parts.push(box);}
    const lead=el('p','cut-pf-lead'),what=el('p','cut-pf-what');parts.push(lead,what);
    if(p.mended||mended.length)parts.push(para('',w('mended',{n:Math.max(p.mended||0,mended.length)})));
    if(p.mended_at&&p.mended_at.length)parts.push(times(p.mended_at.map(x=>jump(j,x))));
    if(forced.length)parts.push(para('',w('forced')),times(forced.map(x=>jump(j,x,x.job))));
    if(p.single)parts.push(para('',w('single')));
    if(p.compounds)parts.push(para('',w('compounds',{n:p.compounds})));
    const covers=p.covers||[],must=p.must_whole||[],fonts=p.fonts||[];
    if(covers.length)parts.push(fold(w('covers',{n:covers.length}),covers.map(x=>jump(j,x,x.what)),covers.length<=FEW));
    if(must.length)parts.push(fold(w('must',{n:must.length}),must.map(x=>{const row=el('p','',w('mustRow',{name:x.name,size:size(x.bytes),why:x.why?String(x.why).replace(/[。.]$/,'')+'。':''}));
      if(x.extra&&x.extra.length)row.append(w('mustExtra',{list:x.extra.map(([a,b])=>span(a,b)).join(w('sep'))}));if(x.voice)row.append(w('mustVoice'));return row;}),must.length<=FEW));
    const places=el('div');parts.push(places);
    if(fonts.length)parts.push(para('',w('fonts',{list:fonts.map(f=>w('font',{name:f.name,n:f.count})).join('')})));
    const said1=p.words||{},rows=[['episode',said1.episode?[said1.episode]:[]],['tracks',said1.tracks||[]],['markers',said1.markers||[]],['shots',said1.shots||[]]].filter(([,l])=>l.length);
    if(rows.length){const dl=el('dl','cut-pf-words');for(const [k,l] of rows)dl.append(el('dt','',w(k)),el('dd','',l.join(w('sep'))));parts.push(fold(w('words',{n:rows.reduce((n,[,l])=>n+l.length,0)}),[dl],false,'quiet'));}
    // 勾了什么，上面那几句跟着变
    const sum=()=>{const whole=o.mode==='whole';
      lead.textContent=w('lead',{name:p.name,size:size((whole?p.whole:p.used).bytes)});
      what.textContent=whole?w('whole')+(p.mended||mended.length?w('wholeMended'):''):w(o.margin?'used':'tight');
      const where=whole&&p.whole.places||p.places||[];fill(places,where.length?fold(w('places',{n:where.length}),[el('p','',where.join(w('sep')))],where.length<=FEW):null);
      if(tight)tight.disabled=whole;};
    let tight=null;const opts=el('div','cut-pf-opts'),group=el('div');group.setAttribute('role','radiogroup');group.setAttribute('aria-label',w('carry'));
    const option=(box,type,text,tip,on,set)=>{const l=el('label','cut-group'),i=el('input'),t=el('span','',text);i.type=type;i.checked=on;if(type==='radio')i.name='cut-pf-mode';if(tip)t.append(el('small','',tip));l.append(i,t);box.append(l);i.onchange=()=>{set(i.checked);sum();if(type==='checkbox')again(j,[...j.body.querySelectorAll('input')].indexOf(i));};return i;};
    option(group,'radio',w('optUsed',{size:size(p.used.bytes)}),'',o.mode==='used',()=>{o.mode='used';});
    option(group,'radio',w('optWhole',{size:size(p.whole.bytes)}),w('optWholeTip'),o.mode==='whole',()=>{o.mode='whole';});opts.append(group);
    tight=option(opts,'checkbox',w('optTight'),w('optTightTip'),!o.margin,on=>{o.margin=on?0:3;});
    if(p.hidden)option(opts,'checkbox',w('optHidden',{n:p.hidden}),'',o.hidden,on=>{o.hidden=on;});
    if(p.silent)option(opts,'checkbox',w('optSilent',{n:p.silent}),w('optSilentTip'),o.silent,on=>{o.silent=on;});
    parts.push(fold(w('more'),[opts],o.mode!=='used'||!o.margin||o.hidden||o.silent,'quiet'),note?said(note,bad):null);
    fill(j.body,...parts);sum();
    const b=buttons(j,[w('cancel'),()=>shut(j)],[w('go'),()=>pack(j),'main']);
    if(held.length){b[1].disabled=true;b[0].focus();}
    j.body.scrollTop=note?j.body.scrollHeight:0;}
  function times(list){const box=el('div','cut-pf-list');box.append(...list);return box;}

  async function pack(j){
    j.busy=true;j.stopping=false;progress(j,()=>{ask(j.ctx,'project-stop').catch(()=>{});});
    let r=null,e=null;try{r=await ask(j.ctx,'project-pack',{file:j.ep.file,hash:j.ep.hash,...j.opt});}catch(x){e=x;}
    j.busy=false;
    if(!j.d.open&&!j.ctx.here()&&(r||!j.stopping&&e.code!=='STOPPED')){j.late=true;return r?done(j,r):plan(j,w('failed',{why:e.message}),true);}
    if(!j.d.open){jobs.delete(j.ctx.folder);if(e&&e.code==='STOPPED'&&!j.stopping)broken.add(j.ctx.folder);if(j.ctx.here()&&!(e&&j.stopping))j.ctx.toast(r?w('toast',{file:r.file}):w('failedToast',{why:e.message}));return;}
    if(r)return done(j,r);
    if(j.stopping||e.code==='STOPPED')return plan(j,w('stopped'));
    if(e.code==='CHANGED')return look(j,w('changed'));
    if(e.rows&&e.code==='HELD')j.plan={...j.plan,held:e.rows};
    plan(j,w('failed',{why:e.message}),true);
    if(e.running)buttons(j,[w('cancel'),()=>shut(j)],[w('stop'),()=>{fill(j.body,said(w('stopping')));buttons(j,[w('close'),()=>shut(j)]);ask(j.ctx,'project-stop').then(()=>j.d.open&&look(j,w('stopped')),()=>j.d.open&&look(j));},'main']);}   // 前一次的框已经没了（那一页重新加载过），活还在：给一个停下的地方
  function done(j,r){const say=said('');
    fill(j.body,para('cut-pf-lead',w('done',{size:size(r.size)})),para('cut-pf-what',w('where',{file:r.file})),r.size>BIG?para('cut-ex-warn',w('big')):null,r.said&&r.said.length?fold(w('inside'),r.said.map(x=>el('p','',x)),false,'quiet'):null,say);
    buttons(j,[w('close'),()=>shut(j)],[w('reveal'),()=>{j.ctx.api.preview('reveal',{folder:j.ctx.folder,rel:r.file}).catch(e=>{say.className='cut-ex-state bad';say.textContent=e.message;});},'main']);}

  // ---- 收回改好的工程 ----
  let taking=null;
  async function back(ctx){
    if(taking){present(taking);return;}
    const F=ctx.api.projectFile;let picked;try{picked=await F.pick();}catch(e){picked={error:e.message};}
    if(!ctx.here()||taking)return;if(picked.error)return ctx.toast(picked.error);if(!picked.id)return;
    const j={ctx,id:picked.id,file:picked.file,busy:false,stopping:false,kept:false};
    j.gone=()=>{if(taking===j)taking=null;if(!j.kept)F.stop(j.id);};
    taking=frame(j,w('back'));
    return see(j);}
  async function see(j,note,bad){
    fill(j.body,said(w('taking',{file:j.file})));buttons(j,[w('cancel'),()=>shut(j)]);
    let v;try{const ep=await j.ctx.ready();if(ep.why)throw Error(w(ep.why));v=await ask(j.ctx,'project-look-back',{id:j.id});}
    catch(e){if(!j.d.open)return;fill(j.body,said(e.message,true));buttons(j,[w('close'),()=>shut(j)],[w('retry'),()=>see(j),'main']);return;}
    if(!j.d.open)return;
    const quit=[w('cancel'),()=>shut(j)],lost=v.lost||[],before=v.before||[],name=stem(v.timeline)||v.name;
    if(v.match==='other'){fill(j.body,para('',v.why||w('other')));
      return buttons(j,[w('close'),()=>shut(j)],[w('asNew'),()=>{j.kept=true;shut(j,false);root.ProjectOpen.show(j.id,j.file,j.ctx.from);},'main']);}
    if(v.again){fill(j.body,para('cut-pf-lead',w('again')));return buttons(j,[w('close'),()=>shut(j),'main']);}
    fill(j.body,para('cut-pf-lead',w(v.match,{name})),before.length?para('cut-ex-warn',w('before',{list:several(before)})):null,lost.length?para('cut-ex-warn',w('newer',{list:several(lost)})):null,
      para('cut-pf-what',w(v.match+'How')),note?said(note,bad):null);
    const go=()=>take(j);
    if(lost.length)buttons(j,quit,[w('takeAnyway'),go],[w('update'),()=>{shut(j,false);root.ProjectOpen.update();},'main']);
    else buttons(j,quit,[w('take'),go,'main']);}
  async function take(j){
    j.busy=true;j.stopping=false;progress(j,()=>{ask(j.ctx,'project-stop').catch(()=>{});});
    let r=null,e=null;try{r=await ask(j.ctx,'project-take',{id:j.id});}catch(x){e=x;}
    j.busy=false;const here=j.ctx.here();
    const text=r?w(r.as==='beside'?'tookBeside':'tookVersion',{name:stem(r.file),backup:r.backup}):'',gone=r&&r.gone||[];
    if(!j.d.open){j.gone();if(here&&!(e&&j.stopping))j.ctx.toast(r?text:e.message);return;}
    if(!r)return see(j,j.stopping||e.code==='STOPPED'?w('takeStopped'):e.message,!(j.stopping||e.code==='STOPPED'));
    fill(j.body,para('cut-pf-lead',text),gone.length?para('cut-ex-warn',w('gone',{n:gone.length,list:gone.map(x=>x&&x.name||x).join(w('sep'))})):null);
    buttons(j,[w('good'),()=>shut(j),'main']);
    j.ctx.show(r.file);}   // 时间线当场换到收回来的那一份

  // 主进程发来的进度：同一时间只做一件
  function event(m,folder){const j=[jobs.get(folder),taking&&taking.ctx.folder===folder?taking:null].find(x=>x&&x.busy);if(!m||!j||j.stopping||!j.bar)return;
    const p=m.total>0?Math.min(1,Math.max(0,m.done/m.total)):0,shown=j===taking?100*p:m.step==='write'?80+20*p:80*p;
    j.bar.style.width=shown.toFixed(1)+'%';j.say.textContent=w(j===taking?'takeStep':m.step==='write'?'write':'cut',{p:Math.floor(100*p)});}
  function leave(folder){for(const j of [jobs.get(folder),taking])if(j&&j.ctx.folder===folder&&j.d.open)j.d.close();}

  // ---- 顶栏「文件」 ----
  // now() 交出点的时候的项目和那一集；icon 是下拉的小三角；others() 收起别的下拉，hide(菜单, 按钮) 收起这一个
  function menu(now,{icon,others,hide}){
    const box=el('div','cut-file'),button=el('button','cut-back cut-file-btn'),list=el('div','cut-menu cut-out-menu cut-file-menu hidden');
    button.type='button';button.title=w('menuTip');button.append(el('span','',w('menu')));button.insertAdjacentHTML('beforeend',icon);button.setAttribute('aria-haspopup','menu');button.setAttribute('aria-expanded','false');
    list.setAttribute('role','menu');
    for(const [k,fn] of [['open',()=>root.ProjectOpen.pick(button)],['out',()=>out(now())],['back',()=>back(now())]]){
      const b=el('button','cut-menu-row cut-out-row',w(k));b.type='button';b.setAttribute('role','menuitem');b.dataset.sub=w(k+'Tip');b.onclick=()=>{hide(list,button);fn();};list.append(b);}
    button.onclick=e=>{e.stopPropagation();others();const shown=!list.classList.toggle('hidden');button.setAttribute('aria-expanded',String(shown));if(shown&&e.detail===0)list.children[0].focus();};
    box.append(button,list);return {box,button,list};}

  // 验收用
  function state(){const j=[...jobs.values(),taking].find(x=>x&&x.d.open);return j?{busy:j.busy,text:j.d.textContent}:null;}
  root.CutProject={WORDS,menu,out,back,event,leave,state};
})(window);
