// 右上角的属性栏（同剪映）：选中画面片段有「画面、音频、变速、动画、调节」，音频片段有「音频、变速」，文字有「文本、位置、动画」，
// 点了分割点上的转场是「转场」，什么都没选是「草稿参数」。拖滑块时边拖边看（o.live），松手才算一步（o.commit，进撤销、存盘）。
// 能打关键帧的属性（位置、缩放、旋转、不透明度、音量）右边有个小菱形，同剪映：点一下在播放头这一刻加关键帧，再点删掉；打了关键帧以后改值就在播放头这一刻加或改。
(function(root){
  'use strict';
  const M=root.CutModel;
  const shown=root.CreatorMac?root.CreatorMac.keys:s=>s;   // 界面上的按键写法，苹果上换成 ⌥ ⌘
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const db=v=>v<=0.0001?'静音':(20*Math.log10(v)>=0?'+':'')+(20*Math.log10(v)).toFixed(1)+'dB';
  const RATIOS=[['16:9',16,9],['9:16',9,16],['1:1',1,1],['4:3',4,3],['3:4',3,4],['21:9',21,9]];
  // 转场的名字（全部种类和分类在 fx.js，属性栏按分类一行一行列出来）
  const TRANS=Object.fromEntries((root.CutModel?root.CutModel.TRANS:['dissolve','black','white']).map(k=>[k,root.CutFx&&root.CutFx.TRANS_INFO[k]?root.CutFx.TRANS_INFO[k][0]:k]));
  // 曲线的叫法
  const CW={CV_linear:'匀速',CV_in:'先慢后快',CV_out:'先快后慢',CV_in_out:'两头慢',CV_power:'等功率',K1:'到下个关键帧',K1tip:'设置这一段到下个关键帧之间的变化快慢。',
    F1:'淡入曲线',F2:'淡出曲线',V1:'音量曲线',V1aria:'这个片段从头到尾的音量曲线，包含关键帧、淡入淡出和播放头位置，只能查看。',U1:'改了【属性名】的曲线',U2:'改了【淡入或淡出】曲线'};const cw=(k,vars)=>{let s=CW[k]||'';for(const [a,b] of Object.entries(vars||{}))s=s.split('【'+a+'】').join(b);return s;};
  const CURVE_OPTS=['linear','in','out','in_out'];
  const DIAMOND='<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M6 1.2 10.8 6 6 10.8 1.2 6z" stroke="currentColor" stroke-width="1.2"/></svg>';
  class Inspector{
    constructor(host,o){this.host=host;this.o=o;this.tab={};host.classList.add('ci');}
    // extra：{trans: 片段 id}（选中的是这一段后面的转场）
    show(doc,ids,extra){this.doc=doc;this.ids=ids;this.extra=extra||null;
      // 拖滑块的时候不整个重画（会把正在拖的那个滑块换掉）
      if(this.dragging)return;this.draw();}
    // 播放头动了：打了关键帧的属性显示这一刻的值，菱形跟着变（只在有关键帧时重画）
    time(){if(this.dragging||!this.doc||!this.ids.length)return;const hits=M.findMany(this.doc,this.ids);if(hits.some(f=>f.clip.keys||f.clip.fade_in>0||f.clip.fade_out>0))this.draw();}
    draw(){
      const h=this.host;const keep=h.querySelector('.ci-body');const scroll=keep?keep.scrollTop:0;h.replaceChildren();const doc=this.doc,ids=this.ids;
      if(!doc){return;}
      if(this.extra&&this.extra.trans){const f=M.find(doc,this.extra.trans);if(f&&f.clip.transition)return this.drawTrans(f.clip);}
      if(!ids.length)return this.drawDraft(doc);
      const hits=M.findMany(doc,ids);if(!hits.length)return this.drawDraft(doc);
      const kinds=new Set(hits.map(f=>f.track.kind));
      if(hits.length>1&&kinds.size>1){h.append(this.header(['已选中']),el('div','ci-note','选中了 '+hits.length+' 个片段。只选一种片段，这里能改它们的样子。'));return;}
      const kind=[...kinds][0],c=hits[0].clip;
      const tabs=kind==='video'?(c.solid?['画面','动画','特效','蒙版']:this.isImage(c)?['画面','动画','特效','蒙版','调节']:['画面','音频','变速','动画','特效','蒙版','调节']):kind==='audio'?['音频','变速']:['文本','位置','动画'];
      const cur=tabs.includes(this.tab[kind])?this.tab[kind]:tabs[0];
      h.append(this.header(tabs,cur,t=>{this.tab[kind]=t;const body=h.querySelector('.ci-body');if(body)body.scrollTop=0;this.draw();}));
      const body=el('div','ci-body');h.append(body);
      // 锁住的轨：这里改了也不会生效（model.js 的 setProps、setValue、toggleKey 跳过锁住的轨），先说清楚
      if(hits.some(f=>f.track.locked))body.append(el('div','ci-note','这条轨锁住了，这里改不了。先点轨道左边的锁把它解开。'));
      if(hits.length>1)body.append(el('div','ci-note','改的是选中的 '+hits.length+' 个片段。'));
      if(cur==='动画')this.drawLooks(body,kind,[['push','慢推','从当前大小缓慢放大 6%'],['pull','慢拉','从放大 6% 拉回当前大小'],
        ['pop','弹入','开头弹一下，回到原大小'],['punch','强调','开头放大 14% 再回落'],['rise','上浮','从下方滑入'],['fade','渐显渐隐','两端各 0.3 秒']]);
      if(this.o.effect&&root.CutLive&&['动画','音频','文本','调节'].includes(cur))
        this.shortcuts(body,root.CutLive.w('attrTitle'),[['saved',root.CutLive.w('attrMenu')+'…',root.CutLive.w('attrScope')]]);
      if(cur==='动画'&&kind==='video')this.shortcuts(body,'整条画面轨',[['trackMotion','整轨推拉…','给同一条轨上的图片和定格批量加动画']]);
      if(hits.some(f=>f.clip.keys)&&['画面','位置','音频','动画'].includes(cur)){
        this.shortcuts(body,'关键帧',[['prev','上一颗',shown('Alt + 左方向键')],['next','下一颗',shown('Alt + 右方向键')]]);
        if(cur==='动画'||kind==='audio')this.shortcuts(body,'全部关键帧的曲线',[['linear','匀速'],['ease','两头慢'],['accelerate','先慢后快'],['decelerate','先快后慢']]);
      }
      if(cur==='画面'&&kind==='video'&&hits.length===1){
        const s=this.section(body,'镜名'),field=el('input','ci-text ci-shot');
        field.type='text';field.value=c.shot||'';field.setAttribute('aria-label','镜名');
        field.placeholder=c.media?c.media.split('/').pop():'给这段画面起个名字';
        field.disabled=!!hits[0].track.locked;
        field.addEventListener('keydown',e=>{
          if(e.isComposing)return;
          if(e.key==='Escape'){field.value=c.shot||'';field.blur();}
          else if(e.key==='Enter')field.blur();
        });
        field.addEventListener('input',()=>field.setCustomValidity(Array.from(field.value.trim()).length>200?'镜名最多 200 个字':''));
        field.addEventListener('change',()=>{
          if(!field.reportValidity()||this.ids.length!==1||this.ids[0]!==c.id)return;
          const shot=field.value.trim();
          if(shot!==(c.shot||''))this.o.commit(M.setProps(this.doc,[c.id],{shot:shot||null},{magnet:false}),shot?'改了镜名':'清除了镜名');
        });
        s.append(field);
      }
      if(cur==='画面'||cur==='位置')this.drawPicture(body,c,kind);
      else if(cur==='音频')this.drawAudio(body,c);
      else if(cur==='变速')this.drawSpeed(body,c);
      else if(cur==='文本')this.drawText(body,c);
      else if(cur==='动画')this.drawAnim(body,c);
      else if(cur==='调节')this.drawAdjust(body,c);
      else if(cur==='特效')this.drawFx(body,c,hits);
      else if(cur==='蒙版')this.drawMask(body,c,hits);
      if(kind==='video'&&cur==='画面'&&this.o.posts)this.drawPost(body,c);
      body.scrollTop=scroll;
    }
    isImage(c){const m=this.doc.media[c.media];return !!(c.freeze&&m&&m.kind==='image')||/\.(jpe?g|png|gif|webp|bmp|avif|jfif)$/i.test(c.media||'');}
    header(tabs,cur,pick){const bar=el('div','ci-tabs');bar.setAttribute('role','tablist');for(const t of tabs){const b=el('button','ci-tab'+(t===cur?' on':''),t);b.type='button';b.setAttribute('role','tab');b.setAttribute('aria-selected',String(t===cur));if(pick)b.onclick=()=>pick(t);bar.append(b);}return bar;}
    section(body,title){const s=el('div','ci-sec');if(title)s.append(el('div','ci-sec-h',title));body.append(s);return s;}
    t(){return this.o.time?this.o.time():0;}
    // 一行滑块 + 数字框：get/set 在「显示的数」和「片段里存的数」之间换算。o.key 给了就是能打关键帧的属性，右边放菱形
    slider(sec,label,o){
      const row=el('div','ci-row');const lab=el('label','ci-lab',label);const r=el('input','ci-range');r.type='range';r.min=o.min;r.max=o.max;r.step=o.step;r.value=o.value;
      const box=el('input','ci-num');box.type='text';box.value=o.fmt?o.fmt(o.value):String(o.value);box.setAttribute('aria-label',label);
      const id='ci'+Math.random().toString(36).slice(2,8);r.id=id;lab.htmlFor=id;
      const live=v=>{box.value=o.fmt?o.fmt(v):String(v);this.dragging=true;this.o.live(o.apply(v));};
      const commit=v=>{this.dragging=false;this.o.commit(o.apply(v),o.say||('改了'+label));};
      r.addEventListener('input',()=>live(Number(r.value)));r.addEventListener('change',()=>commit(Number(r.value)));
      // 拖了又拖回原处松手：浏览器不发 change，dragging 会一直留着，属性栏从此不重画。松手以后（等 change 先来）还在拖就照样收尾一次，没变化的 commit 不记步
      r.addEventListener('pointerup',()=>setTimeout(()=>{if(this.dragging)commit(Number(r.value));},0));
      box.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();box.blur();}e.stopPropagation();});
      box.addEventListener('change',()=>{const v=o.parse?o.parse(box.value):Number(box.value);if(Number.isFinite(v)){const c=Math.min(o.max,Math.max(o.min,v));r.value=c;commit(c);}else box.value=o.fmt?o.fmt(Number(r.value)):r.value;});
      row.append(lab,r,box);
      if(o.key){const c=o.clip,inside=this.t()>=c.start-1e-6&&this.t()<=c.start+c.duration+1e-6,on=M.hasKey(c,o.key,this.t()),any=!!(c.keys&&c.keys[o.key]);
        const k=el('button','ci-key'+(on?' on':any?' has':''));k.type='button';k.innerHTML=DIAMOND;k.disabled=!inside;
        k.title=!inside?'播放头不在这个片段上，打不了关键帧':on?'删掉这一刻的关键帧':'在播放头这一刻加关键帧';k.setAttribute('aria-label',label+'：'+k.title);k.setAttribute('aria-pressed',String(on));
        k.onclick=()=>this.o.singleKey(this.ids,o.key,this.t(),on,on?'删了'+label+'的关键帧':'给'+label+'加了关键帧');row.append(k);}
      sec.append(row);if(o.key)this.curveRow(sec,o.clip,o.key,label);return row;}
    // 播放头在这个属性的两个关键帧之间：下面一小行选这一段怎么变（音量多一个等功率，按这一段往上还是往下选对的那一半）
    curveRow(sec,c,p,label){if(!M.keySpan||!CW.K1)return;const i=M.keySpan(c,p,this.t());if(i<0)return;const k=c.keys[p],e=k[i],now=e[2]||'linear';
      const row=el('div','ci-row ci-curve');const lab=el('label','ci-lab',cw('K1'));row.title=cw('K1tip');const sel=el('select','ci-sel');const id='ci'+Math.random().toString(36).slice(2,8);sel.id=id;lab.htmlFor=id;
      const opts=CURVE_OPTS.concat(p==='volume'?['power']:[]);for(const v of opts){const op=el('option','',cw('CV_'+v));op.value=v;sel.append(op);}
      const h=M.handles(now),action=cw('U1',{属性名:label}),at=c.start+e[0];
      if(this.o.effect&&this.ids.length===1){
        const custom=el('option','','自定义');custom.value='custom';sel.append(custom);
      }
      sel.value=h?'custom':/^power/.test(now)?'power':now;sel.addEventListener('keydown',ev=>ev.stopPropagation());
      const graph=()=>this.curveEditor(row,p,at,action,h||[0,1],e,k[i+1]);
      sel.addEventListener('change',()=>{
        this.o.pause?.();
        let v=sel.value;
        if(v==='custom'){
          graph();
          row.nextElementSibling?.scrollIntoView?.({block:'nearest',behavior:'instant'});
          return;
        }
        if(v==='power')v=k[i+1][1]>=e[1]?'power_up':'power_down';
        this.o.commit(M.setKeyCurve(this.doc,this.ids,p,at,v,{magnet:this.o.magnet()}),action);
      });
      row.append(lab,sel);sec.append(row);
      if(h&&this.ids.length===1&&this.o.effect)graph();}
    curveEditor(row,prop,time,label,h,start,end){
      const box=el('div','ci-bezier'),plot=el('div','ci-plot'),origin=this.doc,who=this.ids[0];
      const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
      svg.setAttribute('viewBox','0 0 240 96');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('aria-hidden','true');
      const path=cls=>{const p=document.createElementNS(ns,'path');p.setAttribute('class',cls);p.setAttribute('vector-effect','non-scaling-stroke');svg.append(p);return p;};
      // 两次分割后，控制柄仍属于原曲线。标出这段素材实际使用的区间。
      if(start.length===5&&M.handles(start[2])){
        const span=document.createElementNS(ns,'rect');
        span.setAttribute('x',240*start[3]);span.setAttribute('width',240*(start[4]-start[3]));
        span.setAttribute('height',96);span.setAttribute('fill','var(--c-accent-text)');span.setAttribute('opacity','.15');svg.append(span);
      }
      const axes=path('ci-axes'),arms=path('ci-arms'),line=path('ci-path');
      axes.setAttribute('d','M0 48H240 M120 0V96 M0 96H240V0H0Z');
      plot.append(svg);
      const values=h.slice(),down=end[1]<start[1],y=v=>96*(down?v:1-v);
      const current=()=>origin===this.doc&&who===this.ids[0]&&row.isConnected;
      box.dataset.prop=prop;
      const save=async focus=>{
        if(!current())return;
        await this.o.effect('curve',{prop,time,label,values:values.slice()});
        if(focus==null||this.ids.length!==1||who!==this.ids[0]||document.activeElement!==document.body)return;
        // 提交后属性栏会重画。键盘微调时把焦点还给同一颗控制柄，不打断已切去别处的用户。
        const next=[...this.host.querySelectorAll('.ci-bezier')].find(b=>b.dataset.prop===prop);
        next?.querySelectorAll('.ci-handle')[focus]?.focus({preventScroll:true});
      };
      const knobs=['曲线起点纵向控制柄','曲线终点纵向控制柄'].map((title,i)=>{
        const knob=el('button','ci-handle');knob.type='button';knob.title=title;
        knob.setAttribute('role','slider');knob.setAttribute('aria-label',title);knob.setAttribute('aria-orientation','vertical');
        knob.setAttribute('aria-valuemin','0');knob.setAttribute('aria-valuemax','100');knob.style.left=(i+1)*100/3+'%';
        let pointer=null,was=0,startY=0;
        const move=ev=>{
          if(pointer!==ev.pointerId||!Number.isFinite(ev.clientY))return;
          const height=plot.getBoundingClientRect().height;if(!height)return;
          const v=Math.max(0,Math.min(1,(down?was:1-was)+(ev.clientY-startY)/height));
          values[i]=Math.round((down?v:1-v)*1000)/1000;paint();
        };
        knob.onpointerdown=ev=>{
          if(ev.button!==0||this.dragging||!current())return;
          ev.preventDefault();this.dragging=true;pointer=ev.pointerId;startY=ev.clientY;was=values[i];this.o.pause?.();
          knob.focus({preventScroll:true});
          // 有些窗口合并移动事件后，松手会落到曲线的 SVG 上。按指针编号在捕获阶段收尾。
          for(const [name,fn] of events)root.addEventListener(name,fn,true);
          try{knob.setPointerCapture(pointer);}catch{} // 仍能在窗口里拖动
        };
        const finish=(ev,keep)=>{
          if(pointer===null||ev.pointerId!==pointer)return;
          if(keep&&current())move(ev);
          for(const [name,fn] of events)root.removeEventListener(name,fn,true);
          pointer=null;this.dragging=false;
          if(!current()){this.draw();return;}
          if(keep&&values[i]!==was)save();
          else{values[i]=was;paint();}
        };
        const events=[['pointermove',move],['pointerup',ev=>finish(ev,true)],['pointercancel',ev=>finish(ev,false)],
          ['blur',ev=>{if(ev.target===root)finish({pointerId:pointer},false);}]];
        knob.onlostpointercapture=ev=>finish(ev,false);
        knob.onkeydown=ev=>{
          ev.stopPropagation();
          if(ev.key==='Escape'&&pointer!==null){finish({pointerId:pointer},false);return;}
          if(pointer!==null||!['ArrowUp','ArrowDown','Home','End'].includes(ev.key))return;
          ev.preventDefault();this.o.pause?.();
          const step=(ev.shiftKey ? .1 : .01)*(down?-1:1);
          const v=ev.key==='Home'?0:ev.key==='End'?1:values[i]+(ev.key==='ArrowUp'?step:-step);
          values[i]=Math.max(0,Math.min(1,Math.round(v*1000)/1000));paint();save(i);
        };
        plot.append(knob);return knob;
      });
      function paint(){
        const a=y(values[0]),b=y(values[1]);
        line.setAttribute('d','M0 '+y(0)+'C80 '+a+' 160 '+b+' 240 '+y(1));
        arms.setAttribute('d','M0 '+y(0)+'L80 '+a+' M240 '+y(1)+'L160 '+b);
        knobs.forEach((k,i)=>{k.style.top=y(values[i])/96*100+'%';k.setAttribute('aria-valuenow',String(Math.round(values[i]*1000)/10));});
      }
      const reset=el('button','ci-btn','还原为直线');reset.type='button';
      reset.onclick=()=>{if(current())this.o.commit(M.setKeyCurve(this.doc,this.ids,prop,time,'linear',{magnet:this.o.magnet()}),label);};
      box.append(plot,reset);row.after(box);paint();
    }
    // 淡入（淡出）用哪种曲线：等功率在淡入是进来那一半，在淡出是出去那一半
    fadeCurve(sec,c,which){if(!CW.F1)return;const lenKey='fade_'+which,ck=lenKey+'_curve',pk=lenKey+'_part';const now=c[ck]||'linear';
      const row=el('div','ci-row ci-curve');const lab=el('label','ci-lab',cw(which==='in'?'F1':'F2'));const sel=el('select','ci-sel');const id='ci'+Math.random().toString(36).slice(2,8);sel.id=id;lab.htmlFor=id;
      for(const v of CURVE_OPTS.concat(['power'])){const op=el('option','',cw('CV_'+v));op.value=v;sel.append(op);}sel.value=/^power/.test(now)?'power':now;sel.disabled=!(c[lenKey]>0);
      sel.addEventListener('keydown',ev=>ev.stopPropagation());
      sel.addEventListener('change',()=>{let v=sel.value;if(v==='power')v=which==='in'?'power_up':'power_down';this.o.commit(this.set({[ck]:v==='linear'?null:v,[pk]:null}),cw('U2',{淡入或淡出:which==='in'?'淡入':'淡出'}));});
      row.append(lab,sel);sec.append(row);}
    // 音量线：这段声音从头到尾每一刻多响（分贝，-40 到 +12），关键帧一个小点，播放头一条竖线
    volumeGraph(sec,c){const box=el('div','ci-vol');const cv=el('canvas','ci-vol-c');cv.setAttribute('role','img');cv.setAttribute('aria-label',cw('V1aria'));box.append(cv);sec.append(box);
      const paint=()=>{const W=Math.max(120,box.clientWidth||260),H=56,dpr=(root.devicePixelRatio||1);cv.width=Math.round(W*dpr);cv.height=Math.round(H*dpr);cv.style.width=W+'px';cv.style.height=H+'px';
        const g=cv.getContext&&cv.getContext('2d');if(!g)return;g.setTransform(dpr,0,0,dpr,0,0);g.clearRect(0,0,W,H);const css=getComputedStyle(this.host);const ink=css.getPropertyValue('--c-accent').trim()||'#7aa2ff',dim=css.getPropertyValue('--c-line').trim()||'#444';
        const y=v=>{const d=v<=0.0001?-40:Math.max(-40,Math.min(12,20*Math.log10(v)));return 3+(12-d)/52*(H-6);};const x=t=>(t-c.start)/c.duration*W;
        g.strokeStyle=dim;g.setLineDash([3,3]);g.beginPath();g.moveTo(0,y(1));g.lineTo(W,y(1));g.stroke();g.setLineDash([]);
        g.strokeStyle=ink;g.lineWidth=1.5;g.beginPath();for(let i=0;i<=W;i++){const t=c.start+c.duration*i/W;const v=M.gainAt(c,Math.min(c.start+c.duration-1e-6,t));if(i)g.lineTo(i,y(v));else g.moveTo(i,y(v));}g.stroke();
        g.fillStyle=ink;for(const e of (c.keys&&c.keys.volume)||[]){const t=c.start+e[0];g.beginPath();g.arc(x(t),y(M.gainAt(c,Math.min(c.start+c.duration-1e-6,t))),2.5,0,Math.PI*2);g.fill();}
        const ph=this.t();if(ph>=c.start&&ph<=c.start+c.duration){g.strokeStyle=css.getPropertyValue('--c-text').trim()||'#ddd';g.lineWidth=1;g.beginPath();g.moveTo(Math.round(x(ph))+0.5,0);g.lineTo(Math.round(x(ph))+0.5,H);g.stroke();}};
      if(root.requestAnimationFrame)root.requestAnimationFrame(paint);else paint();}
    set(props){return M.setProps(this.doc,this.ids,props,{magnet:this.o.magnet()});}
    // 值要看片段自己现在的样子才算得出来的属性（裁剪的另外三边、不能比片段长的时长），逐个片段各算各的，不拿第一个片段的去盖别的片段
    each(fn){let d=this.doc;for(const id of this.ids){const f=M.find(d,id);if(!f)continue;d=M.setProps(d,[id],fn(f.clip),{magnet:this.o.magnet()});}return d;}
    // 选中的片段里最长的那一段（滑块的上限按它，才够得着每个片段）
    longest(c){let n=c.duration;for(const id of this.ids){const f=M.find(this.doc,id);if(f&&f.clip.duration>n)n=f.clip.duration;}return n;}
    // 能打关键帧的属性：打了关键帧就在播放头这一刻加（改）关键帧，没打就改片段上的数
    setK(p,v){return M.setValue(this.doc,this.ids,p,v,this.t(),{magnet:this.o.magnet()});}
    v(c,p){return M.valueAt(c,p,Math.min(c.start+c.duration,Math.max(c.start,this.t())));}
    drawMask(body,c,hits){
      const group=this.section(body,'形状'),row=el('div','ci-btns'),m=c.mask;
      const locked=hits.some(f=>f.track.locked);
      const current=clip=>clip.mask||{x:.5,y:.5,w:.8,h:.8,feather:0,invert:false};
      for(const [type,label] of [['none','无'],['ellipse','椭圆'],['rect','矩形'],['linear','线性'],['mirror','镜面']]){
        const active=hits.every(f=>(f.clip.mask?.shape||'none')===type);
        const b=el('button','ci-btn'+(active?' on':''),label);
        b.type='button';b.dataset.mask=type;b.disabled=locked;b.setAttribute('aria-pressed',String(active));
        b.onclick=()=>this.o.commit(this.each(clip=>({mask:type==='none'?null:{...current(clip),shape:type}})),
          type==='none'?'已去掉蒙版':'蒙版已改为'+label);
        row.append(b);
      }
      group.append(row);
      if(!m||hits.some(f=>!f.clip.mask)){
        group.append(el('div','ci-note','选择形状后，蒙版外侧会透出下一层画面。'));return;
      }
      const controls=this.section(body,'位置与大小');
      for(const [key,label] of [['x','中心横坐标'],['y','中心纵坐标'],['w','宽度'],['h','高度'],['feather','边缘羽化']]){
        const line=this.slider(controls,label,{min:key==='w'||key==='h'?1:0,max:100,step:1,
          value:Math.round(100*m[key]),fmt:v=>v+'%',parse:v=>parseFloat(v),say:'已调整'+label,
          apply:v=>this.each(clip=>({mask:{...clip.mask,[key]:v/100}}))});
        if(locked)for(const input of line.querySelectorAll('input'))input.disabled=true;
      }
      {const line=this.slider(controls,'旋转',{min:-180,max:180,step:1,value:Math.round(m.angle||0),fmt:v=>v+'°',parse:v=>parseFloat(v),say:'已调整蒙版旋转',   // 蒙版自己转
        apply:v=>this.each(clip=>{const n={...clip.mask,angle:v};if(!v)delete n.angle;return {mask:n};})});
        if(locked)for(const input of line.querySelectorAll('input'))input.disabled=true;}
      const more=el('div','ci-btns'),inv=el('button','ci-btn'+(m.invert?' on':''),'反转内外'),reset=el('button','ci-btn','还原参数');
      inv.type=reset.type='button';inv.disabled=reset.disabled=locked;inv.setAttribute('aria-pressed',String(m.invert));
      inv.onclick=()=>this.o.commit(this.each(clip=>({mask:{...clip.mask,invert:!m.invert}})),'已反转蒙版内外');
      reset.onclick=()=>this.o.commit(this.each(clip=>({mask:{...current({}),shape:clip.mask.shape}})),'已还原蒙版参数');
      more.append(inv,reset);controls.append(more,el('div','ci-note','画面的位置、缩放和关键帧会带着蒙版一起移动。'));
    }
    drawPicture(body,c,kind){
      const s=this.section(body,'位置大小');
      this.slider(s,'缩放',{min:1,max:400,step:1,value:Math.round(this.v(c,'scale')*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.setK('scale',v/100),key:'scale',clip:c});
      this.slider(s,'位置 X',{min:-200,max:200,step:1,value:Math.round(this.v(c,'x')*100),fmt:v=>String(v),apply:v=>this.setK('x',v/100),say:'改了位置',key:'x',clip:c});
      this.slider(s,'位置 Y',{min:-200,max:200,step:1,value:Math.round(this.v(c,'y')*100),fmt:v=>String(v),apply:v=>this.setK('y',v/100),say:'改了位置',key:'y',clip:c});
      this.slider(s,'旋转',{min:-180,max:180,step:1,value:Math.round(this.v(c,'rotation')),fmt:v=>v+'°',parse:v=>parseFloat(v),apply:v=>this.setK('rotation',v),key:'rotation',clip:c});
      const s2=this.section(body,'混合');
      this.slider(s2,'不透明度',{min:0,max:100,step:1,value:Math.round(this.v(c,'opacity')*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.setK('opacity',v/100),key:'opacity',clip:c});
      if(kind==='video'){const row=el('div','ci-btns');
        const flip=(k,t)=>{const b=el('button','ci-btn'+(c[k]?' on':''),t);b.type='button';b.setAttribute('aria-pressed',String(!!c[k]));b.onclick=()=>this.o.commit(this.set({[k]:!c[k]}),t);return b;};
        row.append(flip('flip_h','左右镜像'),flip('flip_v','上下翻转'));s2.append(row);
        {const r=el('div','ci-row'),sel=el('select','ci-num');sel.setAttribute('aria-label','混合模式');   // 混合模式
          for(const [v,t] of [['','正常'],['multiply','正片叠底'],['screen','滤色'],['overlay','叠加'],['soft_light','柔光'],['hard_light','强光'],['lighten','变亮'],['darken','变暗'],['color_burn','颜色加深'],['color_dodge','颜色减淡'],['linear_burn','线性加深']]){const o=el('option','',t);o.value=v;sel.append(o);}
          sel.value=c.blend||'';sel.onchange=()=>this.o.commit(this.set({blend:sel.value||null}),'混合模式改为'+sel.selectedOptions[0].textContent);
          r.append(el('span','ci-lab','模式'),sel);s2.append(r);}
        if(c.solid){const s3=this.section(body,'颜色');const r=el('div','ci-row');r.append(el('span','ci-lab','颜色'),this.color(c,'solid','纯色片段的颜色'));s3.append(r);}
        else this.drawCrop(body,c);}
      const reset=el('button','ci-reset','重置位置大小');reset.type='button';reset.onclick=()=>this.o.commit(this.resetPicture(kind),'重置了位置大小');body.append(reset);
    }
    resetFields(values){
      return this.each(c=>{
        const keys={...c.keys};
        for(const k of Object.keys(values))delete keys[k];
        return {...values,keys:Object.keys(keys).length?keys:null};
      });
    }
    resetPicture(kind){return this.resetFields({x:0,y:kind==='text'?-.8:0,scale:1,rotation:0,opacity:1,
      ...(kind==='text'?{}:{flip_h:false,flip_v:false})});}
    // 裁剪：从左、右、上、下各裁掉几成（同剪映「裁剪」里拖四条边）
    drawCrop(body,c){const s=this.section(body,'裁剪');const cr=c.crop||{l:0,t:0,r:0,b:0};
      const side=(k,label)=>this.slider(s,label,{min:0,max:90,step:1,value:Math.round((cr[k]||0)*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.each(cl=>({crop:Object.assign({l:0,t:0,r:0,b:0},cl.crop,{[k]:v/100})})),say:'裁剪了画面'});
      if(c.media&&this.o.autoCrop){
        const w=root.CutLive.w,b=el('button','ci-btn ci-auto-crop',w('cropAuto'));
        b.type='button';b.title=w('cropAutoHint');
        b.onclick=async()=>{
          b.disabled=true;b.textContent=w('cropDetecting');
          try{await this.o.autoCrop([...this.ids]);}
          finally{b.disabled=false;b.textContent=w('cropAuto');}
        };
        s.append(b);
      }
      side('l','左边');side('r','右边');side('t','上边');side('b','下边');
      if(c.crop){const b=el('button','ci-reset','不裁剪');b.type='button';b.onclick=()=>this.o.commit(this.set({crop:null}),'取消了裁剪');s.append(b);}}
    shortcuts(body,title,options){
      if(!this.o.effect)return;
      const s=this.section(body,title),row=el('div','ci-btns wrap');
      for(const [style,label,tip] of options){
        const b=el('button','ci-btn',label);b.type='button';b.dataset.effect=style;b.title=tip||label;
        b.onclick=()=>this.o.effect(style);row.append(b);
      }
      s.classList.add('ci-quick');s.append(row);
    }
    drawAudio(body,c){
      this.shortcuts(body,'声音预设',[['clicks','短淡化','两端各淡化 0.01 秒，减轻剪切处的杂音'],['soft','淡入淡出','两端各淡化 0.3 秒'],['music','音乐收尾','保留开头，最后 1.5 秒淡出'],['trackEven','拉齐口播音量…','分析选中片段所在的整条轨，让说话声听起来一样响'],['trackMix','检查口播和配乐…','把选中的轨道当作口播，查找说话声被盖住的地方'],['trackDuck','口播时压低…','按口播片段自动调低这条轨的声音']]);
      if(CW.V1)this.volumeGraph(this.section(body,cw('V1')),c);const s=this.section(body,'基础');
      this.slider(s,'音量',{min:0,max:400,step:1,value:Math.round(this.v(c,'volume')*100),fmt:v=>db(v/100),parse:v=>{const m=/^\s*([+-]?[\d.]+)\s*db\s*$/i.exec(v);return m?Math.round(100*Math.pow(10,Number(m[1])/20)):/静音/.test(v)?0:parseFloat(v);},apply:v=>this.setK('volume',v/100),key:'volume',clip:c});
      this.slider(s,'淡入时长',{min:0,max:10,step:0.01,value:Math.round(c.fade_in*100)/100,fmt:v=>v.toFixed(2)+'s',parse:v=>parseFloat(v),apply:v=>this.each(cl=>({fade_in:Math.min(v,cl.duration)}))});this.fadeCurve(s,c,'in');
      this.slider(s,'淡出时长',{min:0,max:10,step:0.01,value:Math.round(c.fade_out*100)/100,fmt:v=>v.toFixed(2)+'s',parse:v=>parseFloat(v),apply:v=>this.each(cl=>({fade_out:Math.min(v,cl.duration)}))});this.fadeCurve(s,c,'out');}
    drawSpeed(body,c){
      if(c.speed_curve&&this.o.speedShapes&&this.ids.length<=c.speed_curve.count&&
          this.ids.every(id=>{const v=M.find(this.doc,id)?.clip;return v?.speed_curve&&v.group===c.group;}))
        this.speedGraph(body,c);
      const s=this.section(body,'常规变速');
      this.slider(s,'倍数',{min:0.1,max:10,step:0.1,value:c.speed,fmt:v=>v.toFixed(1)+'x',parse:v=>parseFloat(v),apply:v=>this.set({speed:v})});
      s.append(el('div','ci-note','时长 '+c.duration.toFixed(2)+' 秒。变快片段变短，变慢片段变长，声音不变调。'));
      const row=el('div','ci-btns');for(const v of [0.5,1,1.5,2,3]){const b=el('button','ci-btn'+(Math.abs(c.speed-v)<1e-6?' on':''),v+'x');b.type='button';b.onclick=()=>this.o.commit(this.set({speed:v}),'变速到 '+v+'x');row.append(b);}s.append(row);
      if(!c.speed_curve&&this.ids.length===1&&this.o.speedShapes&&!c.reverse&&!c.freeze)this.speedGraph(body,c);
    }
    speedGraph(body,c){
      const host=this.section(body,''),open=el('button','ci-btn','曲线变速');
      open.type='button';open.classList.add('ci-open-ramp');open.setAttribute('aria-expanded','false');
      open.disabled=M.find(this.doc,c.id).track.locked;host.append(open);
      open.onclick=async()=>{
        const origin=this.doc;
        this.o.pause?.();
        if(host.children.length>1){host.lastElementChild.remove();open.setAttribute('aria-expanded','false');return;}
        open.disabled=true;
        let shapes;
        try{shapes=await this.o.speedShapes();}catch{}finally{open.disabled=false;}
        if(!host.isConnected||origin!==this.doc)return;
        open.setAttribute('aria-expanded','true');
        const pane=el('div','ci-ramp');host.append(pane);
        if(!shapes?.valley){pane.append(el('div','ci-note','选中的片段不支持曲线变速，时间线保持原样。'));return;}
        const mode=el('select','ci-sel');mode.setAttribute('aria-label','曲线变速');
        for(const [key,text] of [['accelerate','先慢后快'],['decelerate','先快后慢'],['valley','两头快中间慢'],['montage','蒙太奇'],['hero','英雄时刻'],['bullet','子弹时间'],['jump','跳接'],['flash_in','闪进'],['flash_out','闪出'],['custom','自定义']].filter(([k])=>k==='custom'||shapes[k])){
          const item=el('option','',text);item.value=key;mode.append(item);
        }
        const graph=el('div','ci-speed-graph'),ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
        svg.setAttribute('viewBox','0 0 400 100');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('aria-hidden','true');
        const path=document.createElementNS(ns,'polyline');path.setAttribute('vector-effect','non-scaling-stroke');
        svg.append(path);graph.append(svg);
        const apply=el('button','ci-btn on','应用曲线变速');apply.type='button';
        const fields=Array.from({length:5},(_,i)=>{
          const col=el('label','ci-speed-col'),slider=el('input','ci-speed-point'),value=el('output','');
          slider.type='range';slider.min='0.25';slider.max='4';slider.step='0.05';slider.setAttribute('aria-label','第'+(i+1)+'个速度点');
          slider.oninput=()=>{mode.value='custom';paint();};
          col.append(slider,value);graph.append(col);return {slider,value};
        });
        const points=()=>fields.map(f=>Number(f.slider.value));
        function paint(){
          const values=points();
          path.setAttribute('points',values.map((v,i)=>i*100+','+(4-v)*100/3.75).join(' '));
          fields.forEach(({value},i)=>{value.textContent=String(values[i]);});
          apply.disabled=values.every(v=>v===values[0]);
        }
        mode.onchange=()=>{
          const weights=shapes[mode.value];
          if(weights)fields.forEach(({slider},i)=>{slider.value=String(weights[i]);});
          paint();
        };
        apply.onclick=async()=>{
          if(apply.disabled||origin!==this.doc||!host.isConnected)return;
          apply.disabled=true;
          try{await this.o.speedRamp(c.id,mode.value,mode.value==='custom'?points():null);}
          finally{paint();}
        };
        pane.append(mode,graph,el('div','ci-note','这 5 个数值是相对速度，会自动换算成实际速度，片段时长不变。'),
          el('div','ci-note',c.speed_curve?root.CutLive.w('rampAgain'):'应用后会把片段拆成多个相连的变速段，保留原片段的首尾帧。'),apply);
        if(c.speed_curve){
          const curve=c.speed_curve;
          mode.value=Object.hasOwn(shapes,curve.mode)?curve.mode:'custom';
          fields.forEach(({slider},i)=>{slider.step=Number.isInteger(curve.points[i]*20)?'0.05':'any';slider.value=String(curve.points[i]);});
          paint();
        }else{mode.value='valley';mode.onchange();}
        mode.focus();
      };
    }
    // 预设写成普通关键帧，和手动打点一样可以接着调。
    drawAnim(body,c){const cap=d=>Math.max(0.1,Math.min(10,d)),max=cap(this.longest(c));
      const s=this.section(body,'入场');this.slider(s,'渐显',{min:0,max:Math.round(max*10)/10,step:0.1,value:Math.round((c.alpha_in||0)*10)/10,fmt:v=>v.toFixed(1)+'s',parse:v=>parseFloat(v),apply:v=>this.each(cl=>({alpha_in:v?Math.min(v,cap(cl.duration)):null})),say:'改了渐显'});
      const s2=this.section(body,'出场');this.slider(s2,'渐隐',{min:0,max:Math.round(max*10)/10,step:0.1,value:Math.round((c.alpha_out||0)*10)/10,fmt:v=>v.toFixed(1)+'s',parse:v=>parseFloat(v),apply:v=>this.each(cl=>({alpha_out:v?Math.min(v,cap(cl.duration)):null})),say:'改了渐隐'});
    }
    // 调节：亮度、对比度、饱和度，-50 到 50（同剪映）
    drawAdjust(body,c){const s=this.section(body,'基础');
      const one=(k,label)=>this.slider(s,label,{min:-50,max:50,step:1,value:Math.round((c[k]||0)*50),fmt:v=>String(v),apply:v=>this.set({[k]:v/50}),say:'调了'+label});
      one('brightness','亮度');one('contrast','对比度');one('saturation','饱和度');
      // 补的调节（grade.js）：光感、色温、色调、高光、阴影、暗角 -50 到 50；褪色、锐化、颗粒 0 到 100。HSL、曲线、色轮、LUT 用 cut set 写
      one('light','光感');one('temperature','色温');one('tint','色调');one('highlights','高光');one('shadows','阴影');one('vignette','暗角');
      for(const [k,label] of [['fade','褪色'],['sharpen','锐化'],['grain','颗粒']])this.slider(s,label,{min:0,max:100,step:1,value:Math.round((c[k]||0)*100),fmt:v=>String(v),apply:v=>this.set({[k]:v/100}),say:'调了'+label});
      const ks=['brightness','contrast','saturation','light','temperature','tint','highlights','shadows','vignette','fade','sharpen','grain'];
      if(this.ids.some(id=>{const clip=M.find(this.doc,id)?.clip;return ks.some(k=>clip?.[k]||clip?.keys?.[k]?.length);})){const b=el('button','ci-reset','重置调节');b.type='button';b.onclick=()=>this.o.commit(this.resetFields(Object.fromEntries(ks.map(k=>[k,0]))),'重置了调节');body.append(b);}}
    color(c,k,label){const i=el('input','ci-color');i.type='color';i.value=c[k]||'#000000';i.title=label;i.setAttribute('aria-label',label);
      i.addEventListener('input',()=>{this.dragging=true;this.o.live(this.set({[k]:i.value}));});i.addEventListener('change',()=>{this.dragging=false;this.o.commit(this.set({[k]:i.value}),'改了'+label);});
      i.addEventListener('blur',()=>{if(!this.dragging)return;this.dragging=false;this.o.commit(this.set({[k]:i.value}),'改了'+label);});return i;}
    drawText(body,c){
      const styles=[['outline','白字黑边'],['gold','黄字黑边'],['panel','黑底白字']];
      if(this.ids.length===1&&M.find(this.doc,c.id)?.track.clips.length>1)styles.push(['pasteTrack','统一这条轨的字幕样式…','其他字幕使用这一句的样式，保留各自的文字和时间']);
      this.shortcuts(body,'字幕样式',styles);
      const s=this.section(body,'内容');const ta=el('textarea','ci-text');ta.value=c.text;ta.rows=3;ta.setAttribute('aria-label','文字内容');
      ta.addEventListener('keydown',e=>e.stopPropagation());
      // 选中好几条文字时内容框只看不改：样式能一起改，内容各条不一样，原来打一个字就把每一条都换成第一条的内容
      const many=this.ids.filter(id=>M.find(this.doc,id)).length>1;ta.disabled=many;ta.addEventListener('input',()=>{if(many)return;this.dragging=true;this.o.live(this.set({text:ta.value}));});ta.addEventListener('change',()=>{if(many)return;this.dragging=false;this.o.commit(this.set({text:ta.value}),'改了文字');});
      // 打了字又删回原样：离开时浏览器不发 change，照样收尾，不然 dragging 一直留着、属性栏不再重画
      ta.addEventListener('blur',()=>{if(many||!this.dragging)return;this.dragging=false;this.o.commit(this.set({text:ta.value}),'改了文字');});s.append(ta);
      const s2=this.section(body,'样式');
      // 字体：几种常见的系统字体（导出时文字用同一个函数画，字体和预览一样）；草稿里带来的别的字体名原样留着
      const fr=el('div','ci-row');const sel=el('select','ci-select');sel.setAttribute('aria-label','字体');
      const FONTS=root.CreatorMac?root.CreatorMac.FONTS.slice():[['','系统默认'],['Microsoft YaHei','微软雅黑'],['SimHei','黑体'],['DengXian','等线'],['SimSun','宋体'],['KaiTi','楷体'],['FangSong','仿宋']];
      if(c.font&&!FONTS.some(f=>f[0]===c.font))FONTS.push([c.font,c.font]);for(const [v,t] of FONTS){const op=el('option','',t);op.value=v;op.selected=c.font===v;op.style.fontFamily=v||'inherit';sel.append(op);}
      sel.addEventListener('change',()=>this.o.commit(this.set({font:sel.value}),'换了字体'));sel.addEventListener('keydown',e=>e.stopPropagation());fr.append(el('span','ci-lab','字体'),sel);s2.append(fr);
      this.slider(s2,'字号',{min:1,max:60,step:0.1,value:Math.round(c.size*10)/10,fmt:v=>String(Math.round(v*10)/10),apply:v=>this.set({size:v})});
      const colors=el('div','ci-row');colors.append(el('span','ci-lab','颜色'),this.color(c,'color','文字颜色'));s2.append(colors);
      const btns=el('div','ci-btns wrap');const tog=(k,t)=>{const b=el('button','ci-btn'+(c[k]?' on':''),t);b.type='button';b.setAttribute('aria-pressed',String(!!c[k]));b.onclick=()=>this.o.commit(this.set({[k]:!c[k]}),t);return b;};
      btns.append(tog('bold','粗体'),tog('italic','斜体'),tog('underline','下划线'),tog('vertical','竖排'));for(const [v,t] of [['left','左对齐'],['center','居中'],['right','右对齐']]){const b=el('button','ci-btn'+(c.align===v?' on':''),t);b.type='button';b.onclick=()=>this.o.commit(this.set({align:v}),t);btns.append(b);}s2.append(btns);
      // 字间距、行间距（按字号的几成）
      const sp=this.section(body,'间距');this.slider(sp,'字间距',{min:-20,max:200,step:1,value:Math.round((c.letter_spacing||0)*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.set({letter_spacing:v/100}),say:'改了字间距'});
      this.slider(sp,'行间距',{min:-50,max:300,step:1,value:Math.round((c.line_spacing||0)*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.set({line_spacing:v/100}),say:'改了行间距'});
      const s3=this.section(body,'描边');const sc=el('div','ci-row');sc.append(el('span','ci-lab','颜色'),this.color(c,'stroke_color','描边颜色'));s3.append(sc);
      this.slider(s3,'粗细',{min:0,max:100,step:1,value:Math.round(c.stroke_width*100),fmt:v=>String(v),apply:v=>this.set({stroke_width:v/100}),say:'改了描边粗细'});
      const s4=this.section(body,'背景');const bc=el('div','ci-row');bc.append(el('span','ci-lab','颜色'),this.color(c,'bg_color','背景颜色'));s4.append(bc);
      this.slider(s4,'不透明度',{min:0,max:100,step:1,value:Math.round(c.bg_alpha*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.set({bg_alpha:v/100}),say:'改了背景'});
      const s5=this.section(body,'阴影');this.slider(s5,'浓淡',{min:0,max:100,step:1,value:Math.round(c.shadow*100),fmt:v=>v+'%',parse:v=>parseFloat(v),apply:v=>this.set({shadow:v/100}),say:'改了阴影'});
      const shc=el('div','ci-row');shc.append(el('span','ci-lab','颜色'),this.color({...c,shadow_color:c.shadow_color||'#000000'},'shadow_color','阴影颜色'));s5.append(shc);
      this.slider(s5,'角度',{min:-180,max:180,step:1,value:Math.round(c.shadow_angle??90),fmt:v=>v+'°',parse:v=>parseFloat(v),apply:v=>this.set({shadow_angle:v}),say:'改了阴影角度'});
      this.slider(s5,'距离',{min:0,max:100,step:1,value:Math.round((c.shadow_distance??0.06)*100),fmt:v=>String(v),apply:v=>this.set({shadow_distance:v/100}),say:'改了阴影距离'});
      this.slider(s5,'模糊',{min:0,max:100,step:1,value:Math.round((c.shadow_blur??0.1)*100),fmt:v=>String(v),apply:v=>this.set({shadow_blur:v/100}),say:'改了阴影模糊'});
    }
    // 特效：已加的一个个列出来（强度、去掉），下面按分类点着加；模板加进来也是一个个特效
    drawFx(body,c,hits){const FX=root.CutFx;if(!FX)return;const ids=hits.filter(f=>!f.track.locked).map(f=>f.clip.id),list=c.effects||[];
      const put=(fn,say)=>{let d=this.doc;for(const id of ids){const f=M.find(d,id);if(f)d=M.setProps(d,[id],{effects:fn(f.clip.effects||[])},{magnet:this.o.magnet()});}this.o.commit(d,say);};
      const s=this.section(body,'已加的特效');
      if(!list.length)s.append(el('div','ci-note','还没有特效，点左侧「特效」添加'));
      list.forEach((e,i)=>{const name=(FX.FX_INFO[e.kind]||[e.kind])[0];const row=el('div','ci-fxrow');const th=el('span','ci-fxthumb ci-fxmini');if(root.CutFxThumb)th.append(root.CutFxThumb.make({effects:[{kind:e.kind}]}));
        row.append(th,el('span','ci-fxname',name));const rm=el('button','ci-btn','移除');rm.type='button';rm.onclick=()=>put(es=>es.filter(x=>x.kind!==e.kind),'去掉了特效「'+name+'」');row.append(rm);s.append(row);
        this.slider(s,'强度',{min:0,max:100,step:1,value:Math.round((e.amount==null?0.5:e.amount)*100),fmt:v=>String(v),
          apply:v=>{let d=this.doc;for(const id of ids){const f=M.find(d,id);if(f)d=M.setProps(d,[id],{effects:(f.clip.effects||[]).map(x=>x.kind===e.kind?Object.assign({},x,{amount:v/100}):x)},{magnet:this.o.magnet()});}return d;},say:'改了「'+name+'」的强度'});});
      if(list.length){const b=el('button','ci-reset','清除特效');b.type='button';b.onclick=()=>put(()=>null,'清除了特效');body.append(b);}
      const add=(fx,label)=>put(es=>{const ks=new Set(fx.map(x=>x.kind));return es.filter(x=>!ks.has(x.kind)).concat(fx).slice(-8);},'加了特效「'+label+'」');
      const tpl=this.section(body,'特效模板');tpl.append(this.fxGrid(Object.keys(FX.TEMPLATES).map(n=>[n,FX.TEMPLATES[n][0],{effects:FX.tplEffects(n)}]),[],n=>add(FX.tplEffects(n),FX.TEMPLATES[n][0])));
      for(const [g,gname] of FX.FX_GROUPS){const kinds=Object.keys(FX.FX_INFO).filter(k=>FX.FX_INFO[k][1]===g);
        this.section(body,gname).append(this.fxGrid(kinds.map(k=>[k,FX.FX_INFO[k][0],{effects:[{kind:k}]}]),list.map(e=>e.kind),k=>add([{kind:k}],FX.FX_INFO[k][0])));}}
    // 一键动画：每一种一张带会动小预览的卡。演示片段由 cut 插件按同一份预设算好交来（this.o.demos，fx.py 的 demos），没到之前先放按钮
    drawLooks(body,kind,quick){if(!this.o.effect)return;const D=this.o.demos?this.o.demos():null;
      if(!D){this.shortcuts(body,'一键动画',quick);return;}
      const go=(k,extra)=>this.o.effect(k,extra);
      this.section(body,'一键动画').append(this.fxGrid(quick.map(([k,label])=>[k,label,D.quick[k]?{clip:D.quick[k].clip,kind:'video'}:null]),[],k=>go(k)));
      const want=kind==='text'?'text':'video',rows=Object.values(D.anim).filter(a=>a.kind===want);
      for(const [part,title] of [['in','入场'],['out','出场'],['loop','循环'],['art','花字'],['tpl','文字模板'],['key','关键词高亮']]){const list=rows.filter(a=>a.part===part);if(!list.length)continue;
        const s=this.section(body,title);let words=null;
        if(part==='key'){words=el('input','ci-text');words.type='text';words.placeholder='要突出的词，几个用逗号分开';words.setAttribute('aria-label','要突出的词');words.value=this.hlWords||'';words.oninput=()=>{this.hlWords=words.value;};s.append(words);}
        s.append(this.fxGrid(list.map(a=>[a.name,a.label,a.clips?{clips:a.clips,kind:want}:{clip:a.clip,kind:want}]),[],n=>go('look',part==='tpl'?{name:n,canvas:this.doc.canvas}:part==='key'?{name:n,words:words.value}:{name:n})));}}
    // 一格一格的小卡：会动的小预览加名字（转场、特效、动画都用）。items：[[代号, 名字, 预览 spec]]，on：选中的代号（或代号的列表）
    fxGrid(items,on,pick){const grid=el('div','ci-fxgrid');const ons=Array.isArray(on)?on:[on];
      for(const [k,t,spec] of items){const b=el('button','ci-fxcard'+(ons.includes(k)?' on':''));b.type='button';b.title=t;b.setAttribute('aria-pressed',String(ons.includes(k)));b.setAttribute('aria-label',t);
        const th=el('span','ci-fxthumb');if(root.CutFxThumb&&spec)th.append(root.CutFxThumb.make(spec));b.append(th,el('span','ci-fxname',t));b.onclick=()=>pick(k);grid.append(b);}
      return grid;}
    // 转场（点了分割点上那个小方块）：换种类、改时长、删掉
    drawTrans(c){const h=this.host;h.append(this.header(['转场']));const body=el('div','ci-body');h.append(body);const tr=c.transition;
      // 种类按分类列，每一种一张带会动小预览的卡
      const FX=root.CutFx,groups=FX?FX.TRANS_GROUPS:[['all','种类']];
      for(const [g,gname] of groups){const kinds=Object.keys(TRANS).filter(k=>!FX||(FX.TRANS_INFO[k]||[])[1]===g);if(!kinds.length)continue;
        const s=this.section(body,gname);s.append(this.fxGrid(kinds.map(k=>[k,TRANS[k],{trans:k}]),tr.kind,k=>this.o.commit(M.setTransition(this.doc,c.id,k,tr.duration,{magnet:this.o.magnet()}),'转场换成'+TRANS[k])));}
      const s2=this.section(body,'时长');this.ids=[c.id];
      this.slider(s2,'时长',{min:0.1,max:5,step:0.1,value:tr.duration,fmt:v=>v.toFixed(1)+'s',parse:v=>parseFloat(v),apply:v=>M.setTransition(this.doc,c.id,tr.kind,v,{magnet:this.o.magnet()}),say:'改了转场时长'});
      s2.append(el('div','ci-note','两边的片段比转场短时，按短的那段算。时间线总长不变。'));
      if(this.o.spreadTransition){
        const box=this.section(body,'同一条画面轨'),actions=el('div','ci-btns wrap');
        for(const [mode,label] of [['fill','只补空切点'],['replace','全部用这个'],['clear','清除整轨转场']]){
          const b=el('button','ci-btn',label);b.type='button';b.dataset.spread=mode;
          b.onclick=()=>this.o.spreadTransition(c.id,mode);actions.append(b);
        }
        box.append(actions);
      }
      const del=el('button','ci-reset','删除转场');del.type='button';del.onclick=()=>this.o.commit(M.setTransition(this.doc,c.id,null),'删了转场');body.append(del);}
    // 视频后期修过的段：这一段用修过的还是用原片（只管选中的这一段，后期页的决定不动）
    drawPost(body,c){const ps=(this.o.posts()||[]).filter(p=>p.kind==='replace'&&p.media===c.media&&p.from<c.in+c.duration*c.speed&&p.from+p.duration>c.in);if(!ps.length)return;
      const s=this.section(body,'视频后期');const off=new Set([...(this.doc.post_off||[]),...(c.post_off||[])]);
      for(const p of ps){const row=el('div','ci-post');const name=el('div','ci-post-name',p.name||p.id);
        const st=!p.usable?(p.why||'这一段不换'):off.has(p.id)?'这一段用原片':'用修过的';row.append(name,el('div','ci-post-st'+(p.usable&&!off.has(p.id)?' on':''),st));
        if(p.usable){const b=el('button','ci-btn',off.has(p.id)?'用修过的':'用原片');b.type='button';
          b.onclick=()=>this.o.setRaw([c.id],[p.id],!off.has(p.id));row.append(b);}
        s.append(row);}}
    // 什么都没选：草稿参数（画布比例、分辨率、帧率、背景），同剪映
    drawDraft(doc){const h=this.host;h.append(this.header(['草稿参数']));const body=el('div','ci-body');h.append(body);
      const s=this.section(body,'');const info=(k,v)=>{const r=el('div','ci-kv');r.append(el('span','',k),el('b','',v));s.append(r);};
      info('名称',doc.name);info('时长',M.timecode(M.duration(doc),doc.canvas.fps));info('分辨率',doc.canvas.width+' × '+doc.canvas.height);info('帧率',doc.canvas.fps+' 帧/秒');
      const s2=this.section(body,'画布比例');const row=el('div','ci-btns wrap');
      const long=Math.max(doc.canvas.width,doc.canvas.height);
      for(const [t,a,b] of RATIOS){const w=a>=b?long:Math.round(long*a/b/2)*2,hh=a>=b?Math.round(long*b/a/2)*2:long;const on=w===doc.canvas.width&&hh===doc.canvas.height;
        const btn=el('button','ci-btn'+(on?' on':''),t);btn.type='button';btn.onclick=()=>this.o.changeCanvas({ratio:t});row.append(btn);}
      s2.append(row);
      const s3=this.section(body,'帧率');const row2=el('div','ci-btns wrap');for(const f of [24,25,30,50,60]){const b=el('button','ci-btn'+(doc.canvas.fps===f?' on':''),String(f));b.type='button';b.onclick=()=>this.o.changeCanvas({fps:String(f)});row2.append(b);}s3.append(row2);
      const s5=this.section(body,'分辨率和帧率'),controls=el('div','ci-btns wrap');
      const input=(name,value,mode)=>{
        const field=el('input','ci-num');field.type='text';field.inputMode=mode;field.value=String(value);
        field.setAttribute('aria-label',name);field.maxLength=16;field.addEventListener('focus',()=>field.select());
        field.addEventListener('keydown',e=>{if(e.isComposing)return;
          if(e.key==='Enter'){e.preventDefault();apply.click();}
          if(e.key==='Escape'){field.value=String(value);field.blur();}});
        return field;
      };
      const {width,height,fps}=doc.canvas;
      const word=id=>root.CutLive.w(id);
      const w=input(word('canvasWidth'),width,'numeric'),hgt=input(word('canvasHeight'),height,'numeric'),rate=input(word('canvasFps'),fps,'decimal');
      const apply=el('button','ci-btn',word('canvasApply'));apply.type='button';apply.onclick=()=>{
        const changes={};
        if(w.value.trim()!==String(width)||hgt.value.trim()!==String(height))changes.size=w.value.trim()+'x'+hgt.value.trim();
        if(rate.value.trim()!==String(fps))changes.fps=rate.value.trim();
        if(Object.keys(changes).length)this.o.changeCanvas(changes);
      };
      const res=el('div','ci-btns');res.append(w,el('span','','×'),hgt);
      controls.append(rate,el('span','','帧/秒'),apply);s5.append(res,controls);
      const s4=this.section(body,'背景');const r4=el('div','ci-row');const bg=el('input','ci-color');bg.type='color';bg.value=doc.canvas.background||'#000000';bg.setAttribute('aria-label','画布底色');bg.title='画布底色';
      bg.addEventListener('change',()=>this.o.changeCanvas({background:bg.value}));r4.append(el('span','ci-lab','底色'),bg);s4.append(r4);
      body.append(el('div','ci-note','点下面时间线上的片段，这里改它的样子。'));}
  }
  root.CutInspector=Inspector;
})(window);
