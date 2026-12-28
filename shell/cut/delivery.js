// 剪辑页的整片自查与审片。只传已保存的集、出片编号和具体意见。
(function(root){
  'use strict';
  const labels={pass:'通过',fix:'需要修改',unsure:'暂不确定'};
  const kinds={must:'必须修改',suggest:'建议改进',confirm:'需要确认'};
  const el=(tag,text,cls)=>{
    const node=document.createElement(tag);
    if(text!=null)node.textContent=text;
    if(cls)node.className=cls;
    return node;
  };
  function button(text,cls='cut-tb'){
    const b=el('button',text,cls);b.type='button';return b;
  }
  function select(title,options){
    const s=el('select',null,'ci-text');
    s.setAttribute('aria-label',title);
    for(const [key,text] of options){
      const item=el('option',text);item.value=key;s.append(item);
    }
    return s;
  }
  const time=t=>{
    const ticks=Math.round(t*100);
    return Math.floor(ticks/6000)+':'+(ticks%6000/100).toFixed(2).padStart(5,'0');
  };
  function open(ctx){
    const {folder,file,hash}=ctx;
    const d=el('dialog',null,'cut-dialog'),status=el('div','','cut-ex-state');
    d.style.cssText='width:540px;max-width:92vw;min-width:0;max-height:86vh;overflow:auto;overflow-wrap:anywhere';
    d.setAttribute('aria-label','整片自查与审片');
    status.setAttribute('role','status');
    const picker=el('div',null,'cut-ex-row'),body=el('div'),foot=el('div',null,'cut-ex-foot');
    const close=button('关闭','cut-ex-cancel'),save=button('保存结论和意见','cut-ex-go');
    const refresh=button('重新读取');
    foot.append(close,save);
    d.append(el('h2','整片自查与审片'),el('div',file,'cut-ex-state'),picker,body,status,foot);
    d.addEventListener('keydown',e=>e.stopPropagation());
    let serial=0,selected=null,version,dirty=false,busy=false,view=null;
    const active=n=>n===serial&&d.open&&ctx.current();
    const request=(action,extra={})=>ctx.api.cut('delivery-review',
      {folder,file,hash,action,job:selected?.job,film:selected?.film,...extra});
    const tell=(message,bad=false)=>{
      status.textContent=message;status.classList.toggle('bad',bad);
    };
    const discard=()=>!dirty||root.confirm('还有未保存的意见，确定放弃吗？');
    const lock=value=>{
      busy=value;refresh.disabled=close.disabled=save.disabled=value;
      if(version)version.disabled=value;
      for(const node of body.querySelectorAll('button,select,input,textarea'))node.disabled=value;
    };
    function reset(){
      view=null;dirty=false;save.hidden=true;save.onclick=null;body.replaceChildren();tell('');
    }
    function fail(e){
      tell(ctx.plain(e)||'暂时读不到自查记录，请重新打开。',true);
    }
    close.onclick=()=>{if(!busy&&discard())d.close();};
    d.addEventListener('cancel',e=>{if(busy||!discard())e.preventDefault();});
    let checking=false;
    async function recheck(){
      if(!active(serial)||busy||checking||!view)return;
      const n=serial,record=view;
      checking=true;
      try{
        const guard=await request('watch');
        if(guard===record.guard)return;
      }catch{}finally{checking=false;}
      if(!active(n)||busy)return;
      if(record.state==='listening'&&!dirty)return load(selected);
      view=null;save.hidden=true;
      body.firstChild?.remove();
      tell('成片或意见已有变化，原结论已隐藏。请先复制未保存的意见，再重新读取。',true);
    }
    const poll=setInterval(recheck,3000);
    const watch=setInterval(()=>{
      if(d.open&&ctx.current())return;
      clearInterval(watch);clearInterval(poll);
      if(!d.open)return;
      if(!dirty)return d.close();
      ++serial;view=null;lock(false);
      save.hidden=true;refresh.disabled=true;if(version)version.disabled=true;
      for(const node of body.querySelectorAll('button,select,input'))node.disabled=true;
      for(const node of body.querySelectorAll('textarea'))node.readOnly=true;
      tell('时间线已变化或正在剪辑，请复制未保存的意见后再关闭。',true);
    },250);
    d.addEventListener('close',()=>{++serial;clearInterval(watch);clearInterval(poll);d.remove();});
    ctx.host.append(d);d.showModal();reset();

    async function jump(at,record){
      if(record!==view||busy||!active(serial)||!discard())return;
      const n=++serial;lock(true);
      try{
        const fresh=await request('read');
        if(!active(n))return;
        if(fresh.token!==record.token)throw Error('自查记录已有变化，请先重新读取再定位。');
        d.close();ctx.seek(at);
      }catch(e){if(active(n))fail(e);}
      finally{if(active(n))lock(false);}
    }
    function draw(record){
      view=record;
      const {review,legacy,state,notes,findings}=record;
      const report=el('div');body.append(report);
      if(legacy)report.append(el('div','无法核实这份旧记录是否还对应同名成片，目前只能查看。','cut-ex-warn'));
      if(state!=='done')report.append(el('div','自查还在进行，完成后会自动更新。','cut-ex-warn'));
      const list=el('div');
      list.style.cssText='max-height:30vh;overflow:auto;user-select:text;line-height:1.65';
      const row=(title,item)=>{
        const line=el('div',null,'cut-ex-row');
        const text=el('div',title+' · '+item.say);
        text.style.flex='1';
        if(item.must||title===kinds.must)text.style.color='var(--c-env)';
        if(item.at!=null&&item.at<=record.length){
          const range=time(item.at)+(item.to>item.at?'到'+time(item.to):'');
          const b=button(range);
          b.title='在时间线定位到'+range;
          b.style.color='var(--c-accent-text)';
          b.onclick=()=>jump(item.at,record);line.append(b);
        }
        line.append(text);list.append(line);
      };
      list.append(el('strong','软件自查结果'));
      for(const x of findings)row(x.must?kinds.must:'一般提醒',x);
      for(const note of notes)list.append(el('div',note,'cut-ex-state'));
      if(!findings.length)list.append(el('div','这次自查没列出问题，但不代表整片完全没问题。','cut-ex-state'));
      list.append(el('strong',review?'已记录结论为'+labels[review.verdict]+(review.by?'（'+review.by+'）':''):'尚未记录审片结论'));
      if(review)for(const [key,label] of Object.entries(kinds))
        for(const item of review[key]||[])row(label,item);
      report.append(list);
      if(legacy||state!=='done')return;
      const form=el('div'),fields={};
      const verdict=select('我的结论',[['','请选择结论'],...Object.entries(labels)]);
      function field(label,control){
        const line=el('label',null,'cut-ex-row');
        control.style.cssText='flex:1;min-width:0;padding:6px;background:var(--c-bg);color:var(--c-text);border:1px solid var(--c-faint);border-radius:6px;user-select:text';
        line.append(el('span',label),control);form.append(line);
      }
      field('我的结论',verdict);
      form.append(el('div','每行一条意见，开头可写时间，例如 01:20 或 12-18。','cut-ex-state'));
      for(const [key,label] of Object.entries(kinds)){
        const input=fields[key]=el('textarea');input.maxLength=4000;input.rows=2;
        field(label,input);
      }
      const replace=el('input');replace.type='checkbox';
      if(review){
        const notice=el('label',null,'cut-ex-row');
        notice.append(replace,el('span','保存后，这次的结论和意见会取代原记录，原内容会留在历史里。'));
        form.append(notice);
      }
      form.addEventListener('input',()=>{dirty=true;if(view===record&&!busy)tell('');});
      body.append(form);save.hidden=false;
      save.onclick=async()=>{
        if(busy||!active(serial)||view!==record)return;
        if(!labels[verdict.value])return tell('请先选择一个结论。',true);
        if(review&&!replace.checked)return tell('更新原记录前，请先勾选确认。',true);
        if(verdict.value==='pass'&&fields.must.value.trim())return tell('还有必须修改的意见，不能选通过，请改选需要修改。',true);
        const n=++serial;lock(true);tell('正在保存');
        try{
          const result=await request('save',{token:record.token,verdict:verdict.value,replace:replace.checked,
            must:fields.must.value,suggest:fields.suggest.value,confirm:fields.confirm.value});
          if(!active(n))return;
          if(!result?.saved)throw Error('无法确认是否保存成功，请先重新读取。');
          lock(false);await load(selected,true);
        }catch(e){if(active(n)){lock(false);fail(e);}}
      };
    }
    async function load(item,saved=false){
      const n=++serial;reset();selected=item;
      if(!item)return;
      tell('正在核对成片');
      try{
        const record=await request('read');
        if(!active(n))return;
        if(record.job!==item.job||record.film!==item.film)throw Error('成片文件已有变化，请重新选择版本。');
        draw(record);tell(saved?'已保存':'');
      }catch(e){if(active(n))fail(e);}
    }
    async function start(){
      const n=++serial;tell('正在查找整片自查记录');
      try{
        const rows=await request('list');
        if(!active(n))return;
        if(!rows.length)return tell('当前集没有可查看的整片自查。试看片、只导出选区、只导出声音或排除了轨道的导出，都不算整片记录。');
        version=select('成片版本',[['','成片版本'],...rows.map(x=>[x.job,x.film+' · '+(x.at?new Date(x.at).toLocaleString()+' · ':'')+x.job])]);
        version.style.cssText='min-width:0;flex:1;height:32px';
        version.onchange=()=>{
          if(busy||!discard()){version.value=selected?.job||'';return;}
          load(rows.find(x=>x.job===version.value));
        };
        refresh.onclick=()=>{if(!busy&&discard())load(selected);};
        picker.append(version,refresh);tell('');
        if(rows.length===1){version.value=rows[0].job;await load(rows[0]);}
      }catch(e){if(active(n))fail(e);}
    }
    start();
  }
  root.CutDelivery={open};
})(globalThis);
