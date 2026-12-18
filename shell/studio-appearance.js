(function(root){
  'use strict';
  // 窗口用语和软件别处一致。
  const T={
    "open": "调整界面外观",
    "title": "界面外观预览",
    "request": "说说想怎么改，比如界面清爽一点",
    "preview": "生成预览",
    "before": "改动前",
    "after": "改动后",
    "apply": "采用预览",
    "discard": "放弃预览",
    "undo": "撤销上一步",
    "reset": "恢复默认",
    "close": "关闭",
    "history": "查看历史",
    "restore": "恢复这一版",
    "empty": "还没有历史版本。",
    "failed": "这次没生成预览，可以再试一次。",
    "changed": "预览已更新，还没用到界面上。",
    "applied": "已换上这个外观。",
    "clean": "清爽",
    "standard": "原样",
    "roomy": "舒展",
    "scope": "只改这台电脑常用工作区的外观，不会动项目内容和安全设置。"
  };
  const names=['clean','standard','roomy'];
  function interpret(raw){
    const text=raw.trim().replace(/[，。！!？?\s]/g,'');
    if(!text||text.length>64||/不要|别|取消|不想|不需要/.test(text))return null;
    if(!text.replace(/我想要?|请|给我|一个|帮我|让|把|将|改成|调成|换成|软件|界面|外观|页面|看起来|变得|改得|调得|更|再|稍微|用|想|要|的|风格|一点点?|一些|些|点|吧|清爽|干净|简洁|简约|舒展|宽松|宽敞|原样|默认|恢复|还原/g,'')){
      const hits=[/清爽|干净|简洁|简约/.test(text),/原样|默认/.test(text),/舒展|宽松|宽敞/.test(text)];
      if(hits.filter(Boolean).length===1)return names[hits.indexOf(true)];
    }
    return null;
  }
  function paint(style){
    // 不拼接选择器和样式文本。只为两处工作区写固定名字的尺寸变量。
    for(const node of document.querySelectorAll('#home-page .wrap, #home-page .home-dock, .talk-main')){
      delete node.dataset.studioLook;
      for(const key of ['width','gap','radius'])node.style.removeProperty('--su-look-'+key);
      if(!style||!names.includes(style.name))continue;
      for(const [key,min,max] of [['width',680,1040],['gap',6,24],['radius',4,20]]){
        const n=style[key];
        if(Number.isInteger(n)&&n>=min&&n<=max)node.style.setProperty('--su-look-'+key,n+'px');
      }
      if(style.name!=='standard'||Object.keys(style).length>1)node.dataset.studioLook=style.name;
    }
  }
  function mount({api,bar,homeStatus,el,box,btn,folder,pageId,available}){
    let current=null,view=null,seq=0,queued;
    const control=(text,fn,cls='')=>btn(text,fn,'','look-button '+cls);
    const project=btn(T.open,open,'','su-link su-look-open');
    const home=btn(T.open,open,'','su-link su-look-open');
    bar.insertBefore(project,bar.querySelector('.su-announce'));
    homeStatus.append(home);
    async function call(o){
      try {
        const data=await api.studio('appearance',o);
        if(data?.ok)return data;
      }catch{}
      return null;
    }
    function update(data){
      current=data;
      for(const button of [project,home]){
        button.classList.toggle('attention',!!data.proposal);
        button.lastChild.textContent=data.proposal?T.title:T.open;
      }
      paint(data.style);
    }
    async function refresh(){
      if(view||document.hidden)return;
      const at=++seq,path=folder();
      const res=await call({action:'read'});
      if(res&&at===seq&&!view&&folder()===path){
        if(!current||current.rev!==res.rev||current.proposal?.id!==res.proposal?.id)update(res);
      }
    }
    function switchPage(){
      ++seq;
      if(view)close(view);
      current=null;
      clearTimeout(queued);queued=setTimeout(refresh,80);
    }
    function close(v){
      if(view!==v)return;
      view=null; ++seq;
      v.input.value='';
      paint(current?.style);
      if(v.dialog.open)v.dialog.close();
      v.dialog.remove();
      refresh();
    }
    async function open(){
      if(!available()||view)return;
      const at=++seq,path=folder(),page=pageId();
      const data=await call({action:'read'});
      if(!data||seq!==at||!available()||path!==folder()||page!==pageId()||view)return;
      update(data);
      const dialog=el('dialog','su-look'),title=el('strong','',T.title),hint=el('p','look-scope',T.scope);
      title.id='su-look-title';dialog.setAttribute('aria-labelledby',title.id);
      const input=el('input','su-input');
      input.type='text'; input.autocomplete='off';input.maxLength=64; input.placeholder=T.request;
      input.setAttribute('aria-label',T.request);
      const status=el('span','look-status');status.setAttribute('role','status');
      const v=view={dialog,input,saving:false};
      let desired=null,choice=null;
      const alive=()=>view===v&&path===folder()&&page===pageId()&&available();
      const exit=()=>{if(!v.saving)close(v);};
      const before=control(T.before,()=>compare(false)),after=control(T.after,()=>compare(true));
      const apply=control(T.apply,()=>commit('apply',choice),'look-use');
      const discard=control(T.discard,()=>choice?.proposal?commit('dismiss',choice):exit());
      const undo=control(T.undo,()=>commit('undo')),reset=control(T.reset,()=>commit('reset'));
      const history=el('details','look-history');
      const header=box('look-row',title,control(T.close,exit));
      const row=box('look-row',before,after,status);
      const presets=box('look-row');
      const actions=box('look-row look-actions',undo,reset,discard,apply);
      const generate=()=>{
        const name=interpret(input.value);
        input.value='';
        if(!name){choose(null,null);status.textContent=T.failed;return;}
        choose({name},current.presets[name]);
      };
      function compare(next){
        if(!alive())return;
        paint(next?desired:current.style);
        before.setAttribute('aria-pressed',String(!next));after.setAttribute('aria-pressed',String(next));
        apply.disabled=!desired||!next;
      }
      function choose(source,style){
        if(!alive())return;
        desired=style;choice=source;
        status.textContent=style?T[style.name]:'';
        apply.lastChild.textContent=choice?.version?T.restore:T.apply;
        after.disabled=!style;
        for(const b of presets.children)b.setAttribute('aria-pressed',String(b.dataset.name===style?.name));
        compare(!!style);
      }
      function draw(){
        undo.disabled=current.current==='factory';
        const list=el('div','look-versions');
        for(const r of [...current.items].reverse()){
          const b=control(T[r.style.name]+' · '+new Date(r.time).toLocaleString(),()=>{
            history.open=false;choose({version:r.id},r.style);
          });
          b.disabled=r.id===current.current;
          list.append(b);
        }
        if(!current.items.length)list.append(el('p','look-scope',T.empty));
        history.replaceChildren(el('summary','',T.history),list);
      }
      async function commit(action,target={}){
        if(!alive()||v.saving||!target)return;
        v.saving=true;content.inert=true;
        const res=await call({action,rev:current.rev,...target});
        if(view!==v)return;
        v.saving=false;content.inert=false;
        if(!alive()){close(v);return;}
        if(!res){
          const fresh=await call({action:'read'});
          if(!alive())return;
          if(fresh)update(fresh);
          draw();choose(null,null);status.textContent=T.failed;return;
        }
        update(res);
        if(action==='dismiss'){exit();return;}
        draw();choose(null,null);status.textContent=T.applied;
      }
      for(const name of names){
        const b=control(T[name],()=>choose({name},current.presets[name]));
        b.dataset.name=name;presets.append(b);
      }
      const content=box('look-inner',header,hint,box('look-row',input,control(T.preview,generate)),presets,row,actions,history);
      dialog.append(content);
      dialog.addEventListener('cancel',e=>{e.preventDefault();exit();});
      dialog.addEventListener('close',()=>close(v),{once:true});
      dialog.addEventListener('keydown',e=>{
        e.stopPropagation();
        if(e.key==='Enter'&&e.target===input&&!e.isComposing){e.preventDefault();generate();}
      });
      document.body.append(dialog);
      try {
        dialog.showModal();draw();
        const p=data.proposal;
        if(p)choose({proposal:p.id},p.style);
        else choose(null,null);
      }catch{close(v);}
    }
    const messages=document.getElementById('messages');
    if(messages)new MutationObserver(()=>{
      clearTimeout(queued);queued=setTimeout(refresh,400);
    }).observe(messages,{childList:true});
    refresh();
    return {open,refresh,switchPage,label:T.open};
  }
  root.CreatorAppearance={mount,interpret,paint};
})(window);
