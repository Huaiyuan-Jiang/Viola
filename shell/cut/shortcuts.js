// 每个操作有固定编号，主键和备用键都能单独改。个人设置只保存在本机。
(function(root){
  'use strict';
  const MAC=root&&root.CreatorMac||null;   // 只有苹果上有（ui/os-mac.js）：存的键名还写 Ctrl，按的是 Command，显示成 ⌘
  const groups=[
    ['片段剪辑',[
      ['split','在播放头处分割','Ctrl+B','分割'],['left','剪掉左侧','Q','向左裁剪'],['right','剪掉右侧','W','向右裁剪'],
      ['del','删除片段','Delete / Backspace','删除'],['ripple','删除并合拢空隙','Shift+Delete / Ctrl+Shift+D','删掉后合拢空隙 波纹删除'],
      ['dissolve','最近接缝处加叠化','Ctrl+D','转场 在最近的切点加叠化'],['attributes','粘贴属性','Ctrl+Alt+V'],
      ['find','查找替换字幕','Ctrl+F','搜索文字 查找和替换字幕'],['prevKey','跳到上一关键帧','Alt+左','菱形 上一个关键帧'],
      ['nextKey','跳到下一关键帧','Alt+右','菱形 下一个关键帧']]],
    ['播放控制',[
      ['play','播放或暂停','空格'],['reverse','倒退播放','J','倒放 快退 连按加速 倒看'],['pause','暂停播放','K','暂停'],
      ['forward','向前播放','L','快进 连按加速 正放'],['in','设置入点','I'],['out','设置出点','O'],
      ['loop','循环播放范围或片段','Shift+空格','循环回看范围或选中片段'],['clear','清除出入点','Alt+X','清除入点和出点'],
      ['prev','后退 1 帧','左','逐帧 方向键 上一帧'],['next','前进 1 帧','右','逐帧 方向键 下一帧'],
      ['back5','后退 5 帧','Shift+左','方向键 五帧'],['ahead5','前进 5 帧','Shift+右','方向键 五帧'],
      ['prevCut','跳到上一切点','上','分割点 方向键 上一个切点'],['nextCut','跳到下一切点','下','分割点 方向键 下一个切点'],
      ['start','跳到开头','Home','开头 跳到片头'],['end','跳到结尾','End','结尾 跳到片尾'],['full','全屏预览','Ctrl+Shift+F']]],
    ['常规编辑',[
      ['undo','撤销','Ctrl+Z'],['redo','重做','Ctrl+Shift+Z / Ctrl+Y','重做 恢复'],
      ['copy','复制','Ctrl+C'],['cut','剪切','Ctrl+X'],['paste','粘贴','Ctrl+V'],
      ['all','全选','Ctrl+A'],['group','编组','Ctrl+G','编组 组合'],['ungroup','取消编组','Ctrl+Shift+G','解组 取消组合']]],
    ['时间线操作',[
      ['snap','开关自动吸附','N','切换自动吸附'],['magnet','开关主轨磁吸','P','切换主轨磁吸'],['mark','添加标记','M','打点'],
      ['zoomIn','放大时间线','Ctrl+=','缩放'],['zoomOut','缩小时间线','Ctrl+-','缩放'],
      ['fit','时间线适配窗口','Shift+Z','缩放 适应 把整条时间线放进一屏'],['export','导出视频','Ctrl+E','导出'],['help','查看快捷键','?','帮助 打开快捷键']]]
  ];
  const rows=groups.flatMap(([,items])=>items);
  // 苹果键盘上的删除键就是 Backspace，笔记本没有 Delete：主键换成它
  if(MAC)for(const r of rows){if(r[0]==='del')r[2]='Backspace / Delete';if(r[0]==='ripple')r[2]='Shift+Backspace / Ctrl+Shift+D';}
  const defaults=Object.fromEntries(rows.map(([id,,keys])=>[id,keys]));
  const storageKey='cut.shortcuts.v1';
  // 成套换键：只写和默认不一样的。Pr 是 Premiere Pro 在 Windows 上的默认键位（对着 Adobe 帮助核过这几个，加上没改的 Q、W、Ctrl+D、M；别的没逐个核）。
  // 删除并合拢空隙的备用键默认是 Ctrl+Shift+D，那在 Pr 里是「加音频过渡」，Pr 用户顺手一按会删掉片段，所以 Pr 键位里换成 Shift+Backspace（不是 Pr 的键，笔记本没有 Delete 键时用）
  const presets={
    default:{},
    pr:{split:'Ctrl+K',ripple:'Shift+Delete / Shift+Backspace',clear:'Ctrl+Shift+X',snap:'S',zoomIn:'=',zoomOut:'-',fit:'\\',export:'Ctrl+M',help:'Ctrl+Alt+K'}
  };
  if(MAC)presets.pr.ripple='Shift+Backspace / Shift+Delete';
  const presetNames={default:'默认键位',pr:'Pr 键位'};
  const mapOf=name=>Object.hasOwn(presets,name)?{...defaults,...presets[name]}:null;
  // 这份键表是哪一套：default、pr，都不是就是 custom（用户自己改过）
  function presetOf(map){for(const name of Object.keys(presets)){const m=mapOf(name);if(rows.every(([id])=>map[id]===m[id]))return name;}return 'custom';}
  const special={' ':'空格',ArrowLeft:'左',ArrowRight:'右',ArrowUp:'上',ArrowDown:'下'};
  const shifted='!@#$%^&*()_+{}|:"<>?',plain="1234567890-=[]\\;',./";
  const reserved=new Set(['Ctrl+,','Ctrl+Alt+,','F5','Ctrl+F5','Shift+F5','Ctrl+Shift+Delete','Ctrl+R','Ctrl+Shift+R','Ctrl+W','Ctrl+Shift+W','Ctrl+Q',
    'Ctrl+T','Ctrl+Shift+T','Ctrl+N','Ctrl+Shift+N','Ctrl+Shift+I','Ctrl+Shift+J','Ctrl+Shift+C',
    'Ctrl+Alt+Delete','Alt+空格','Alt+F4','Ctrl+F4','Shift+F10','Ctrl+空格','Ctrl+Shift+空格']);
  if(MAC)for(const k of ['Ctrl+H','Ctrl+Alt+H','Ctrl+Shift+3','Ctrl+Shift+4','Ctrl+Shift+5'])reserved.add(k);   // 苹果系统自己占着：隐藏窗口、截图
  function composing(e){
    return e.isComposing||e.keyCode===229||!(MAC&&e.altKey&&e.key==='Dead')&&['Process','Dead','Unidentified','Compose'].includes(e.key);   // 苹果上 Option+E 这几个报 Dead，不是在打字
  }
  function chord(e){
    if(composing(e)||e.getModifierState?.('AltGraph')||e.metaKey&&e.ctrlKey||MAC&&e.ctrlKey)return '';
    const ctrl=MAC?MAC.mod(e):e.ctrlKey||e.metaKey, alt=e.altKey;
    let key=MAC&&alt&&MAC.plainKey(e.code)||e.key,shift=e.shiftKey;
    if(typeof key!=='string'||!key)return '';
    if(!ctrl&&!alt&&(key==='?'||key==='/'&&shift))return '?';
    if(ctrl&&!alt&&['+','=','-','_'].includes(key))return ['+','='].includes(key)?'Ctrl+=':'Ctrl+-';
    if(!ctrl&&!alt&&e.code==='NumpadAdd')return '=';   // 小键盘加号当 = 用（Pr 键位里 = 是放大时间线；小键盘减号本来就是 -）
    if(shifted.includes(key)&&key.length===1){key=plain[shifted.indexOf(key)];shift=true;}
    if(/^[a-z]$/i.test(key))key=key.toUpperCase();
    else if(Object.hasOwn(special,key))key=special[key];
    else if(!/^(?:[0-9]|Home|End|Delete|Backspace|PageUp|PageDown|Insert|F[1-9]|F10)$/.test(key)
        &&!(key.length===1&&plain.includes(key)))return '';
    return (ctrl?'Ctrl+':'')+(alt?'Alt+':'')+(shift?'Shift+':'')+key;
  }
  function valid(key){
    if(typeof key!=='string'||!key||reserved.has(key))return false;
    const raw=key.split('+').pop();
    const name=Object.keys(special).find(k=>special[k]===raw)||raw;
    return chord({key:name,[MAC?'metaKey':'ctrlKey']:key.includes('Ctrl+'),altKey:key.includes('Alt+'),shiftKey:key.includes('Shift+')})===key;
  }
  function indexOfKeys(map){
    const index=new Map();
    for(const [id,,original] of rows){
      if(typeof map[id]!=='string')return null;
      const slots=map[id].split(' / ');
      if(slots.length!==original.split(' / ').length)return null;
      for(const key of slots){
        if(!valid(key)||index.has(key))return null;
        index.set(key,id);
      }
    }
    return index;
  }
  function load(storage){
    try{
      const saved=JSON.parse(storage().getItem(storageKey));
      if(saved&&typeof saved==='object'&&!Array.isArray(saved)&&Object.keys(saved).every(id=>Object.hasOwn(defaults,id))){
        const map={...defaults,...saved};
        if(indexOfKeys(map))return map;
      }
    }catch{}
    return {...defaults};
  }
  const labels={'空格':'空格键','左':'左方向键','右':'右方向键','上':'上方向键','下':'下方向键'};
  const display=key=>{const t=key.replace(/空格|左|右|上|下/g,k=>labels[k]);return MAC?MAC.key(t):t;};
  const fold0=t=>t.normalize('NFKC').toLowerCase().replace(/\s+/g,'')
    .replace(/\bspace\b/g,'空格').replaceAll('ctrl++','ctrl+=').replace(/^shift\+\/$/,'?')
    .replaceAll('arrowleft','左').replaceAll('arrowright','右').replaceAll('arrowup','上').replaceAll('arrowdown','下');
  // 苹果上写 cmd、command、ctrl、⌘ 都当同一个键找
  const fold=!MAC?fold0:t=>fold0(t).replace(/command|cmd|ctrl/g,'⌘').replace(/option|opt|alt/g,'⌥').replace(/shift/g,'⇧').replace(/([⌘⌥⇧])\+/g,'$1');
  function matches(query,group,[id,name,,hint=''],map){
    const needle=fold(query);
    return [group,name,hint].some(t=>fold(t).includes(needle))||map[id].split(' / ').some(key=>fold(key).includes(needle)||fold(display(key)).includes(needle));
  }
  function create(storage){
    let current=load(storage),index=indexOfKeys(current),dialogs=0,known=null;   // known：status() 记下的结果，键一改就作废
    function edit(){
      let draft={...current};
      function bind(id,slot,key){
        if(!valid(key))return '这个按键是保留键或不支持，请换一个。';
        const parts=draft[id].split(' / ');
        if(parts[slot]===key)return '';
        const taken=rows.find(([other])=>draft[other].split(' / ').includes(key));
        if(taken)return display(key)+'已被「'+taken[1]+'」占用，请换一个按键。';
        parts[slot]=key;
        draft[id]=parts.join(' / ');
        return '';
      }
      function save(){
        const next=indexOfKeys(draft);
        if(!next)return '还有重复的快捷键，先解决冲突再保存。';
        const changes=Object.fromEntries(Object.entries(draft).filter(([id,v])=>v!==defaults[id]));
        try{
          if(Object.keys(changes).length)storage().setItem(storageKey,JSON.stringify(changes));
          else storage().removeItem(storageKey);
        }catch{return '没保存到这台电脑，原来的快捷键仍然有效。';}
        current={...draft};index=next;known=null;
        return '';
      }
      return {get map(){return draft;},bind,save,reset(){draft={...defaults};},use(name){const m=mapOf(name);if(m)draft=m;return !!m;}};
    }
    // 一下换成一整套（AI 的 cut shortcuts --use 和对话框里的按钮都走这里）：存进这台电脑，回 '' 或说不成的原因
    // 用户正开着快捷键窗口时不换：窗口里是打开时拷的一份，用户点保存会把这里换的悄悄盖回去
    function use(name){
      if(dialogs>0)return '用户正在快捷键窗口里改键，没换。';
      const e=edit();if(!e.use(name))return '没有这套键位。';
      return e.save();
    }
    function hold(on){dialogs=Math.max(0,dialogs+(on?1:-1));}
    // 交给主进程的样子：哪一套、和默认不一样的那些键
    // 用户自己改过（custom）时再给离它最近的那一套（near）和在那一套上改了哪些（own：编号 → [那一套的键, 现在的键]），AI 回话说得准
    function status(){return known||(known=look());}
    function look(){const preset=presetOf(current),out={preset,changed:Object.fromEntries(rows.filter(([id])=>current[id]!==defaults[id]).map(([id])=>[id,current[id]]))};
      if(preset==='custom'){const diff=m=>rows.filter(([id])=>current[id]!==m[id]);let near='default';
        for(const n of Object.keys(presets))if(diff(mapOf(n)).length<diff(mapOf(near)).length)near=n;
        const m=mapOf(near);out.near=near;out.own=Object.fromEntries(diff(m).map(([id])=>[id,[m[id],current[id]]]));}
      return out;}
    // 苹果上两个删除键当一个用：按的那个没绑，就照另一个找
    const swap=k=>k.endsWith('Backspace')?k.slice(0,-9)+'Delete':k.endsWith('Delete')?k.slice(0,-6)+'Backspace':k;
    return {label:id=>current[id],lookup:e=>{const k=chord(e);return index.get(k)||(MAC?index.get(swap(k)):undefined);},edit,use,status,hold};
  }
  function show(model,host,el,btn,onSave){
    const draft=model.edit();
    const d=el('dialog','cut-dialog cut-key-help'),head=el('div','cut-key-head'),q=el('input','cut-key-search');
    const list=el('div','cut-key-list'),count=el('div','cut-key-count'),status=el('div','cut-key-status');
    const reset=btn('ci-btn','恢复默认'),pr=btn('ci-btn','用 Pr 的键位'),cancel=btn('ci-btn','取消'),save=btn('ci-btn','保存');
    const note='选中原按键后按下新键，保存后只对这台电脑生效。';
    let recording=null,resetRequested=false;
    d.setAttribute('aria-label','快捷键');status.setAttribute('role','status');status.textContent=note;
    q.type='search';q.autocomplete='off';q.placeholder='搜索操作名或当前快捷键';q.setAttribute('aria-label','搜索快捷键');
    pr.title='换成 Premiere Pro 的常用快捷键，保存后生效';
    head.append(el('h2','','快捷键'),count,reset,pr,cancel,save);
    d.append(head,q,status,list);
    function stop(message){
      if(recording)recording.button.setAttribute('aria-pressed','false');
      recording=null;save.disabled=false;status.textContent=message;
    }
    function filter(keep=false){
      const top=list.scrollTop;
      let n=0;
      list.replaceChildren();
      for(const [group,items] of groups){
        const section=el('section','cut-key-set');
        section.append(el('h3','',group));
        for(const item of items){
          if(!matches(q.value,group,item,draft.map))continue;
          const [id,name]=item,row=el('div','cut-key-row'),desc=el('span','',name),chords=el('span','cut-chords');
          if(id==='reverse'||id==='forward')desc.append(el('span','cut-key-tip','连按提速'));
          draft.map[id].split(' / ').forEach((key,slot)=>{
            const button=btn('cut-key-bind','','修改「'+name+'」'+(slot?'备用':'主')+'快捷键，当前为'+display(key));
            button.append(el('kbd','',display(key)));button.setAttribute('aria-pressed','false');
            button.onclick=e=>{
              if(!e.isTrusted)return;
              if(recording?.button===button){stop('已取消修改快捷键。');return;}
              stop('请按新键设置「'+name+'」，按 Esc 取消。');
              recording={id,name,slot,button};button.setAttribute('aria-pressed','true');save.disabled=true;
              button.focus();
            };
            chords.append(button);
          });
          row.append(desc,chords);section.append(row);n++;
        }
        if(section.childElementCount>1)list.append(section);
      }
      list.classList.toggle('single',list.childElementCount===1);
      if(!n)list.append(el('p','cut-lib-note','没找到匹配的快捷键，换个词或按键试试。'));
      count.textContent='共'+n+'项';list.scrollTop=keep?top:0;
    }
    q.addEventListener('focus',()=>{if(recording)stop(note);});
    q.addEventListener('input',()=>{stop(note);filter();});
    cancel.onclick=()=>d.close();
    pr.onclick=e=>{
      if(!e.isTrusted)return;
      const own=presetOf(draft.map)==='custom';   // 用户自己改过的键会被换掉：说一声，取消还来得及
      draft.use('pr');resetRequested=true;stop(own?'已换成 Pr 的键位，你改过的也盖掉了。保存后生效，点取消可还原。':'已换成 Pr 的键位，保存后生效。');filter(true);
    };
    reset.onclick=e=>{
      if(!e.isTrusted)return;
      draft.reset();resetRequested=true;stop('已恢复默认快捷键，保存后生效。');filter(true);
    };
    save.onclick=e=>{
      if(!e.isTrusted||recording||!d.open)return;
      if(!resetRequested&&rows.every(([id])=>draft.map[id]===model.label(id))){d.close();return;}
      const error=draft.save();
      if(error){stop(error);return;}
      d.close();onSave();
    };
    d.addEventListener('keydown',e=>{
      e.stopPropagation();
      if(composing(e)||e.defaultPrevented)return;
      if(e.key==='Escape'){
        e.preventDefault();
        if(!e.repeat){if(recording)stop('已取消修改快捷键。');else d.close();}
        return;
      }
      if(!recording)return;
      if(e.key==='Tab'){stop('按 Tab 切走了焦点，已取消修改快捷键。');return;}
      e.preventDefault();
      if(!e.isTrusted||e.repeat||['Control','Meta','Alt','Shift'].includes(e.key))return;
      const {id,name,slot}=recording,key=chord(e),error=draft.bind(id,slot,key);
      if(error){status.textContent=error+'按 Esc 可取消。';return;}
      stop('「'+name+'」已改为'+display(key)+'，保存后生效。');
      filter(true);q.focus({preventScroll:true});
    });
    model.hold&&model.hold(true);
    d.addEventListener('close',()=>{model.hold&&model.hold(false);d.remove();});
    filter();host.append(d);d.showModal();q.focus();
  }
  if(typeof module!=='undefined'&&module.exports)module.exports={create,groups,defaults,presets,presetNames,presetOf,mapOf,chord,composing,matches,show};
  if(root){
    const model=create(()=>root.localStorage);
    root.CutShortcuts=Object.freeze({label:MAC?id=>String(model.label(id)||'').split(' / ').map(display).join(' / '):model.label,lookup:model.lookup,composing,use:model.use,status:model.status,presets:Object.keys(presets),
      show:(...args)=>show(model,...args)});
  }
})(typeof window==='undefined'?null:window);
