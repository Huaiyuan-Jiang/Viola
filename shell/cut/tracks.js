// 时间线下半截：轨道、片段、刻度尺、播放头，以及用鼠标在上面做的事（点选、拖动、拖两头、拖播放头、从素材栏拖进来）。
// 只画看得见的那一段（长片子有上千条字幕）；文档一改就整段重画，实时剪辑时可以只换变了的那几个片段（setDoc 带 patch）。改动通过 o.change(新文档, 说法) 交给页面，页面负责撤销和存盘。
// 实时剪辑另有：整条收进一屏（setWhole）、平滑缩放（zoomTo）、给页面画光标用的位置（pointAt 等）、每种改动的动作（animIn、animTrim 等）。
(function(root){
  'use strict';
  const M=root.CutModel;
  const HEAD=132,RULER=28;
  const ROW={video:62,main:70,audio:46,text:30};
  const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const base=p=>String(p||'').split('/').pop();
  const speedOf=o=>Math.max(1,+(o&&o.speed)||1);
  const ease=k=>k<.5?4*k*k*k:1-Math.pow(-2*k+2,3)/2;   // 缓入缓出（三次）
  const pc=v=>Math.max(0,Math.round(v*1e4)/1e4)+'%';
  const ICON={
    lock:'<svg viewBox="0 0 16 16"><rect x="3.5" y="7" width="9" height="6.5" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M5.5 7V5.2a2.5 2.5 0 0 1 5 0V7" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>',
    eye:'<svg viewBox="0 0 16 16"><path d="M1.5 8s2.4-4.5 6.5-4.5S14.5 8 14.5 8s-2.4 4.5-6.5 4.5S1.5 8 1.5 8z" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="8" cy="8" r="2" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>',
    sound:'<svg viewBox="0 0 16 16"><path d="M2.5 6h2.2L8 3.2v9.6L4.7 10H2.5z" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round"/><path d="M10.5 5.5a3.5 3.5 0 0 1 0 5M12.2 3.8a6 6 0 0 1 0 8.4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>'};
  class Tracks{
    constructor(host,o){
      this.host=host;this.o=o;this.doc=null;this.pps=40;this.sel=new Set();this.t=0;this.strips=new Map();this.waves=new Map();this.drag=null;this.flashes=new Map();
      // 整条收进一屏的开关、正在平滑缩放的那一段、跟着缩放挪的临时元素（影子、切口线）、取到过的小图按素材记一份、上一版每个片段的样子
      this.whole=false;this.zoomAnim=null;this.floaters=new Set();this.stripIdx=new Map();this.sig=new Map();this.rm=root.matchMedia?root.matchMedia('(prefers-reduced-motion: reduce)'):null;
      host.classList.add('ct-tl');
      this.scroll=el('div','ct-scroll');this.scroll.tabIndex=-1;
      this.top=el('div','ct-top');this.corner=el('div','ct-corner');this.rulerBox=el('div','ct-ruler');this.ruler=el('canvas');this.rulerBox.append(this.ruler);this.top.append(this.corner,this.rulerBox);
      this.rows=el('div','ct-rows');this.head=el('div','ct-playhead');this.head.append(el('i'));this.snapLine=el('div','ct-snapline hidden');
      this.empty=el('div','ct-tl-empty hidden');
      this.content=el('div','ct-content');this.content.append(this.top,this.rows,this.head,this.snapLine);
      this.scroll.append(this.content);host.append(this.scroll,this.empty);
      // 整条收进一屏时横向钉在 0（缩放动画自己挪的那几帧除外）
      let pending=false;this.scroll.addEventListener('scroll',()=>{if(this.whole&&!this.zoomAnim&&this.scroll.scrollLeft)this.scroll.scrollLeft=0;if(pending)return;pending=true;requestAnimationFrame(()=>{pending=false;this.paint();});});
      new ResizeObserver(()=>this.resized()).observe(this.scroll);
      // 刻度是画布像素。切换配色不会改变时间线的宽度，需要另行重画。
      if(root.MutationObserver){
        const theme=new root.MutationObserver(()=>{
          if(!host.isConnected){theme.disconnect();return;}
          this.rulerKey=null;
          if(this.doc)this.drawRuler();
        });
        theme.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme','data-palette']});
      }
      this.scroll.addEventListener('wheel',e=>this.wheel(e),{passive:false});
      this.scroll.addEventListener('pointerdown',e=>this.down(e));
      this.scroll.addEventListener('contextmenu',e=>this.menu(e));
      this.scroll.addEventListener('dragover',e=>this.dragOver(e));this.scroll.addEventListener('drop',e=>this.dropIn(e));this.scroll.addEventListener('dragleave',()=>this.snapLine.classList.add('hidden'));
    }
    // 显示的顺序：文字轨在最上，叠加的画面轨（越靠上画在越上面），主轨，音频轨在最下（同剪映）
    order(d=this.doc){if(!d)return [];const tx=d.tracks.filter(t=>t.kind==='text').reverse(),vo=d.tracks.filter(t=>t.kind==='video'&&!t.main).reverse(),mn=d.tracks.filter(t=>t.main),au=d.tracks.filter(t=>t.kind==='audio');return [...tx,...vo,...mn,...au];}
    rowH(t){return t.main?ROW.main:ROW[t.kind];}
    // 空间不够时先缩行高。仍放不下时把空音轨排到有声轨下面，滚动后仍能拖入声音。
    fitReadOnly(){
      if(!this.rowEls||!this.doc)return;
      const rows=[...this.rowEls.values()],height=this.scroll.clientHeight;
      const key=[height,...rows.map(r=>!!r.track.clips.length)].join('|');
      if(key===this.fitKey)return;
      this.fitKey=key;
      const min=t=>!t.clips.length?22:t.kind==='text'?24:t.kind==='audio'?33:39;
      const emptyAudio=t=>t.kind==='audio'&&!t.clips.length;
      const room=height-RULER-12;
      const total=(list,h)=>list.reduce((sum,{track})=>sum+h(track)+3,0);
      const packed=total(rows,min)>room&&rows.some(({track})=>track.kind==='audio'&&track.clips.length);
      const first=packed?rows.filter(r=>!emptyAudio(r.track)):rows;
      const need=total(first,t=>this.rowH(t)),base=total(first,min);
      const ratio=need>base&&room<need?Math.max(0,(room-base)/(need-base)):1;
      this.rows.classList.toggle('ct-packed',packed);
      for(const {row,track} of rows){
        const later=packed&&emptyAudio(track);
        row.style.order=later?'1':'';
        row.style.height=(min(track)+Math.floor((this.rowH(track)-min(track))*(later?0:ratio)))+'px';
      }
    }
    clipTip(node,locked){
      for(const n of [node,...(node.querySelectorAll?.('.ct-key,.ct-post')||[])]){
        if(locked){if(n.title)n.dataset.details=n.title;n.removeAttribute('title');}
        else if(n.dataset.details)n.title=n.dataset.details;
      }
    }
    readOnlyChanged(){
      this.fitKey=null;this.fitReadOnly();
      const locked=!!this.o.readonly?.();
      for(const {row,drawn} of this.rowEls?.values()||[]){
        const head=row?.querySelector?.('.ct-head');if(head)head.inert=locked;
        for(const node of drawn.values())this.clipTip(node,locked);
      }
    }
    // 换一版文档。opts.patch：轨道没变（顺序、种类、主轨、锁、隐藏、静音、名字都一样）时只换变了的片段，没变的片段节点不重建、不碰；不然整段重画。
    // 回 {added,changed,removed}（片段 id，换了轨的算 changed）；整条模式下顺带 keepWhole
    setDoc(doc,opts){
      const sig=this.sigs(doc),old=this.sig,diff={added:[],changed:[],removed:[]};
      for(const [id,s] of sig){const p=old.get(id);if(p===undefined)diff.added.push(id);else if(p!==s)diff.changed.push(id);}
      for(const id of old.keys())if(!sig.has(id))diff.removed.push(id);
      let patch=!!(opts&&opts.patch&&doc&&this.doc&&this.rowEls&&this.shapeKey===this.shape(doc));
      if(!patch&&opts&&opts.patch&&doc&&this.doc&&this.rowEls&&this.grow(doc))patch=true;   // 只多了几条轨：新轨长出来，其余照只动变了的片段
      if(this.doc?.markers!==doc?.markers)this.rulerKey=null;
      this.doc=doc;this.sig=sig;for(const id of [...this.sel])if(!sig.has(id))this.sel.delete(id);
      if(patch)this.patch(diff);else this.build();
      if(this.whole)this.holdWhole();
      return diff;}
    // 这一段的素材预览不了、正在准备预览：角标写明（page.js 的 copyNote）。变了就只换角标，不重画轨道
    noteOn(label,c,track){const say=track.kind==='video'&&c.media&&this.o.note&&this.o.note(c.media);if(say)label.prepend(el('b','ct-badge ct-note',say));}
    notes(){for(const t of this.doc?this.doc.tracks:[])for(const c of t.clips){if(!c.media||t.kind!=='video')continue;const label=this.scroll.querySelector('.ct-clip[data-id="'+c.id+'"] .ct-label');if(!label)continue;const was=label.querySelector('.ct-note');if(was)was.remove();if(!(this.o.missing&&this.o.missing(c.media)))this.noteOn(label,c,t);}}
    shape(d){return d?JSON.stringify([this.order(d).map(t=>[t.id,t.kind,!!t.main,!!t.locked,!!t.hidden,!!t.muted,t.name||'']),d.canvas&&d.canvas.fps,d.post_off||[]]):'';}
    sigs(d){const m=new Map();if(d)for(const t of d.tracks)for(const c of t.clips)m.set(c.id,t.id+'\n'+JSON.stringify(c));return m;}
    // 只换变了的：变了的、删掉的片段节点拿掉，缺的由 paint 补上；没变的节点留着不碰
    patch(diff){const gone=new Set(diff.changed.concat(diff.removed));
      for(const t of this.order()){const r=this.rowEls.get(t.id);r.track=t;for(const [id,n] of r.drawn)if(gone.has(id)){n.remove();r.drawn.delete(id);}}
      this.empty.classList.toggle('hidden',this.doc.tracks.some(t=>t.clips.length));
      this.fitReadOnly();this.setWidth(this.width());this.paint(false);this.placeHead();if(this.o.laid)this.o.laid();}
    setTime(t,follow){this.t=t;this.placeHead();if(follow&&!this.whole){const x=t*this.pps,v=this.scroll.scrollLeft,w=this.scroll.clientWidth-HEAD;if(x<v||x>v+w-40)this.scroll.scrollLeft=Math.max(0,x-w*0.15);}}
    // 已经比最小档还小（刚从整条模式出来）时下限就是现在这档：不会因为往小缩反而被放大
    setZoom(pps,anchorT){this.stopZoom();const old=this.pps;pps=Math.max(Math.min(this.minPps(),old),Math.min(600,pps));if(Math.abs(pps-old)<1e-6)return;const a=anchorT==null?this.t:anchorT;const off=a*old-this.scroll.scrollLeft;
      this.pps=pps;
      // 先按新宽度落到锚点，再补齐视口。缩放不改变轨头和片段内容。
      if(this.doc&&this.rowEls){
        this.setWidth(this.width());this.scroll.scrollLeft=Math.max(0,a*pps-off);
        this.paint(false,true);this.placeHead();if(this.o.laid)this.o.laid();
      }
      if(this.o.zoomed)this.o.zoomed(pps);}
    minPps(){const d=this.doc?this.span():60;return Math.max(0.01,(this.scroll.clientWidth-HEAD-60)/Math.max(10,d*1.1));}
    fit(){const d=this.doc?M.duration(this.doc):0;this.setZoom(Math.max(0.01,(this.scroll.clientWidth-HEAD-60)/Math.max(5,d)),0);this.scroll.scrollLeft=0;}
    width(){if(this.whole)return this.scroll.clientWidth;return HEAD+Math.max(this.scroll.clientWidth,((this.doc?this.span():0)+30)*this.pps);}
    build(){
      if(root.__cutTrace)root.__cutTrace.push(['doc','tracks-build',Math.round(performance.now()),[],[],String(new Error().stack).split(String.fromCharCode(10)).slice(2,5).map(s=>s.trim().slice(0,60)).join(' | ')]);   // 自查查「整份重建」用
      const d=this.doc;this.rows.replaceChildren();this.rowEls=new Map();this.shapeKey=this.shape(d);
      this.empty.classList.toggle('hidden',!!(d&&d.tracks.some(t=>t.clips.length)));
      if(!d)return;
      this.setWidth(this.width());
      for(const t of this.order())this.makeRow(t,null);
      this.fitKey=null;this.fitReadOnly();
      this.drawnKey='';this.paint(true);this.placeHead();if(this.o.laid)this.o.laid();
    }
    // 一条轨的那一行（轨头加放片段的那一条）；before：插在哪一行前面（null 放最后）
    makeRow(t,before){
        const row=el('div','ct-row ct-'+t.kind+(t.main?' ct-main':'')+(t.locked?' locked':'')+(t.hidden?' off':''));row.dataset.track=t.id;row.style.height=this.rowH(t)+'px';
        const h=el('div','ct-head');
        const kind=t.main?'主轨':t.kind==='video'?'画面':t.kind==='audio'?'音频':'文字';
        const name=el('button','ct-tname',t.name||kind);name.type='button';
        name.title=[kind,t.name!==kind?t.name:'',!t.locked&&!this.o.readonly?.()?this.o.renameHint:''].filter(Boolean).join(' · ');
        name.setAttribute('aria-label',name.title);name.disabled=!!t.locked;
        const rename=e=>{e.stopPropagation();if(!t.locked&&!this.o.readonly?.())this.o.rename?.(t.id);};
        name.ondblclick=rename;
        name.onclick=e=>{if(!e.detail)rename(e);};   // 键盘和读屏软件的一次激活也能打开
        name.onkeydown=e=>{if(e.key==='F2'){e.preventDefault();rename(e);}};
        h.inert=!!this.o.readonly?.();
        const btn=(key,on,label,icon)=>{const b=el('button','ct-hb'+(on?' on':''));b.type='button';b.innerHTML=icon;b.title=label;b.setAttribute('aria-label',label);b.setAttribute('aria-pressed',String(on));
          b.onclick=e=>{
            e.stopPropagation();
            if(key==='hidden'&&this.o.visibility)return this.o.visibility(t,label);
            this.o.change(M.setTrack(this.doc,t.id,{[key]:!t[key]}),label);
          };return b;};
        h.append(name,btn('locked',t.locked,t.locked?'解锁这条轨':'锁定这条轨',ICON.lock));
        if(t.kind!=='audio')h.append(btn('hidden',t.hidden,t.hidden?'显示这条轨':'隐藏这条轨',ICON.eye));
        if(t.kind!=='text')h.append(btn('muted',t.muted,t.muted?'打开这条轨的声音':'关闭这条轨的声音',ICON.sound));
        const lane=el('div','ct-lane');row.append(h,lane);if(before)this.rows.insertBefore(row,before);else this.rows.append(row);this.rowEls.set(t.id,{row,lane,track:t,drawn:new Map()});return row;
    }
    // 成员干到一半新加了轨：只把新的那几行插进去、从 0 高长出来，下面的轨平稳往下让；别的轨和片段原样不动（不整份重建）。
    // 只认「原来的轨一条没少、先后和样子都没变，只是多了几条」；别的变化照旧整份重建
    grow(doc){const old=this.order(),now=this.order(doc);const key=t=>JSON.stringify([t.id,t.kind,!!t.main,!!t.locked,!!t.hidden,!!t.muted,t.name||'']);
      const was=new Map(old.map(t=>[t.id,key(t)]));const kept=now.filter(t=>was.has(t.id));if(kept.length!==old.length||kept.some((t,i)=>t.id!==old[i].id||key(t)!==was.get(t.id)))return false;
      if(JSON.stringify([this.doc.canvas&&this.doc.canvas.fps,this.doc.post_off||[]])!==JSON.stringify([doc.canvas&&doc.canvas.fps,doc.post_off||[]]))return false;
      const fresh=now.filter(t=>!was.has(t.id));if(!fresh.length)return false;
      for(const t of fresh){const i=now.indexOf(t);const next=now.slice(i+1).find(x=>was.has(x.id));const row=this.makeRow(t,next?this.rowEls.get(next.id).row:null);
        if(!this.reduced()&&row.animate){row.style.overflow='hidden';row.animate([{height:'0px',opacity:0},{opacity:1}],{duration:260,easing:'cubic-bezier(.2,.7,.3,1)'}).finished.then(()=>{row.style.overflow='';},()=>{row.style.overflow='';});}}
      for(const t of now){const r=this.rowEls.get(t.id);if(r)r.track=t;}
      this.shapeKey=this.shape(doc);return true;}
    // 画看得见的那一段片段、刻度尺和波形
    paint(force,zoom=false){
      if(!this.doc)return;const v0=this.scroll.scrollLeft/this.pps,v1=(this.scroll.scrollLeft+this.scroll.clientWidth)/this.pps,pad=(v1-v0)*0.5;
      const a=this.whole?-1e9:v0-pad,b=this.whole?1e9:v1+pad;   /* 整条一屏时全部画上：缩小的过程中片段从右边滑进来，不在中间一下建出来 */
      const waves=[];
      for(const {lane,track,drawn} of this.rowEls.values()){
        const want=new Set(),order=zoom?[]:null;
        for(const c of track.clips){if(c.start+c.duration<a||c.start>b)continue;want.add(c.id);
          let node=drawn.get(c.id);
          // 换缩略图档位时换节点，旧请求即使晚到也不会覆盖新图。
          if(zoom&&node&&node._stripTier!==undefined&&node._stripTier!==this.stripTier(c).key){
            node.remove();drawn.delete(c.id);node=null;
          }
          if(!node||force){if(node)node.remove();node=this.clip(c,track);drawn.set(c.id,node);lane.append(node);}
          else if(zoom&&node!==this.drag?.node)this.fitNode(node,c);
          // 从左侧进入视口或换档的片段仍要按轨内顺序叠放。
          if(order)order.push(node);
          node.classList.toggle('sel',this.sel.has(c.id));
          if(track.kind==='audio'){
            if(this.waves.get(c.media))waves.push([node,c]);
            else this.waveDraw(node,c);
          }}
        for(const [id,node] of drawn)if(!want.has(id)){node.remove();drawn.delete(id);}
        // 先移走离开视口的片段，免得最左边多出一个旧节点就让整排片段重新插入。
        if(order)for(let i=0;i<order.length;i++){
          const node=order[i],at=lane.children[i];
          if(node!==at)lane.insertBefore(node,at||null);
        }
        this.transDraw(lane,track,a,b);
      }
      // 所有片段落位后一起量高度，再写画布，避免每段的画布写入都让下一段重新排版。
      if(waves.length){
        const view={x:this.scroll.scrollLeft,w:this.scroll.clientWidth};
        for(const [node] of waves)node._wh=node.clientHeight||40;
        for(const [node,c] of waves)this.waveDraw(node,c,view);
      }
      this.drawRuler();
    }
    isImage(c){const m=this.doc.media[c.media];return !!(c.freeze&&m&&m.kind==='image')||/\.(jpe?g|png|gif|webp|bmp|avif|jfif)$/i.test(c.media||'');}
    clip(c,track){
      const n=el('div','ct-clip');n.dataset.id=c.id;n.style.left=c.start*this.pps+'px';n.style.width=Math.max(2,c.duration*this.pps)+'px';
      if(c.hidden)n.classList.add('off');if(c.group)n.classList.add('grouped');
      // 实时剪辑：成员刚放上、刚改的片段用它的颜色亮一下（重画时还在亮的接着亮）
      const fl=this.flashes.get(c.id);if(fl&&fl.until>Date.now()){n.classList.add('flash');n.style.setProperty('--flash',fl.color);}
      const missing=this.o.missing&&c.media&&this.o.missing(c.media);if(missing)n.classList.add('bad');
      const label=el('span','ct-label');
      if(track.kind==='text')label.textContent=c.text||'（空文字）';
      else{label.textContent=c.shot||base(c.media);if(c.speed!==1)label.prepend(el('b','ct-badge',(Math.round(c.speed*100)/100)+'x'));
        if(track.kind==='video'&&c.volume===0&&!this.isImage(c))n.classList.add('quiet');
        if(missing)label.prepend(el('b','ct-badge bad',missing));else this.noteOn(label,c,track);if(c.compound)label.prepend(el('b','ct-badge','复合'));}
      n.title=label.textContent+'\n'+(c.shot&&c.media?base(c.media)+'\n':'')+M.timecode(c.start,this.doc.canvas.fps)+' 起，长 '+c.duration.toFixed(2)+' 秒';
      n.append(label,el('i','ct-h l'),el('i','ct-h r'));
      if(c.label&&M.LABELS&&M.LABELS[c.label]){const tag=el('i','ct-tag');tag.style.cssText='position:absolute;left:0;right:0;top:0;height:3px;pointer-events:none;background:'+M.LABELS[c.label];n.append(tag);}   // 颜色标签
      // 关键帧：片段底下一排小菱形（同剪映）
      if(c.keys){const ts=new Set();for(const k of Object.values(c.keys))for(const e of k)ts.add(e[0]);for(const t of ts){const m=el('i','ct-key');m._t=t;m.title='点一下跳到这颗关键帧，左右拖动改时间';m.style.left=t*this.pps+'px';n.append(m);}}
      // 视频后期修过的段：片段顶上一条绿边；这一集改用原片的是灰条，有问题换不进来的是黄条
      if(track.kind==='video'&&!c.solid&&this.o.posts){const off=new Set(this.doc.post_off||[]);
        for(const p of this.o.posts()){if(p.kind!=='replace'||p.media!==c.media)continue;const s0=c.freeze?c.in:Math.max(c.in,p.from),s1=c.freeze?c.in:Math.min(c.in+c.duration*c.speed,p.from+p.duration);
          if(c.freeze?!(c.in>=p.from&&c.in<p.from+p.duration):s1<=s0)continue;const a=c.freeze?0:(s0-c.in)/c.speed,b=c.freeze?c.duration:(s1-c.in)/c.speed;
          // 倒放的片段放的是倒放副本，用不上修过的这段（预览、导出都是），画成灰条，不画绿条
          const band=el('i','ct-post'+(!p.usable?' bad':off.has(p.id)||c.reverse?' off':''));if(c.reverse)band.title='倒放时用不上视频后期修过的这一段';band._a=a;band._b=b;band.style.left=a*this.pps+'px';band.style.width=Math.max(2,(b-a)*this.pps)+'px';n.append(band);
          n.title+='\n视频后期「'+(p.name||p.id)+'」：'+(!p.usable?(p.why||'这一段不换'):off.has(p.id)?'这一集用原片':'用修过的');}}
      if(track.kind==='video'&&!missing&&!c.solid&&!c.adjust)this.stripFor(n,c);
      if(c.adjust){label.textContent='调节';n.title='调节：这段时间它下面的画面一起调色\n'+n.title;n.classList.add('adjust');n.style.background='linear-gradient(90deg,#5b4a8a,#8a5b7a)';}   // 调节片段
      if(c.solid){n.style.background=c.solid;n.classList.add('solid');}
      if(track.kind==='audio'){const cv=el('canvas','ct-wave');n.append(cv);}
      // 音量线：声音片段打了音量关键帧或有淡入淡出时，在片段上画一条线（分贝，-40 到 +12），成员压低原声时看得到线往下走
      if(track.kind==='audio'||track.kind==='video'&&c.volume>0&&c.keys&&c.keys.volume){const env=this.envelope(c);if(env)n.append(env);}
      n.dataset.details=n.title;n.setAttribute('aria-label',n.title);
      if(this.o.readonly?.())this.clipTip(n,true);
      return n;
    }
    // 画面片段上的一串小图：每张大约和行一样高、16:9 宽，按缩放档位取（档位变了才重取）
    // 这一档还没取到时先用手上已有的：同一段换过档位的，或盖住这一段的旧图（切开、改长短以后），不留白；整条收进一屏时有整段盖住的就不再取
    stripTier(c){
      const tile=(ROW.main-18)*16/9;
      const every=Math.max(0.5,Math.pow(2,Math.round(Math.log2(tile/this.pps*c.speed))));
      const D=(this.o.mediaDur&&this.o.mediaDur(c.media))||this.mediaSpan(c.media);
      const whole=D>0&&!c.reverse&&!c.freeze&&c.duration*this.pps<tile&&c.in+c.duration*c.speed<=D+0.05;
      return {every,whole,D,key:whole?every+'|whole|'+D.toFixed(2):String(every)};
    }
    stripFor(n,c){
      const h=ROW.main-18;if(this.isImage(c)){const u=this.o.url(c.media);n.style.backgroundImage='url("'+u+'")';n.classList.add('img');return;}
      const {every,whole,D,key:tier}=this.stripTier(c);n._stripTier=tier;
      const from=c.in,to=c.in+c.duration*c.speed,span=from.toFixed(2)+'|'+to.toFixed(2),key=c.media+'|'+every+'|'+span;
      const apply=(s,f0,f1)=>{if(!s)return;n.style.backgroundImage='url("'+s.url+'")';n.classList.add('strip');n._bg={from:f0,to:f1};this.bgFit(n,c);};
      // 片段比一张小图还窄（缩得很小时几百个短片段都在眼前）：不再一段起一个 ffmpeg，整份素材按这一档取一条，各段摆出自己那一截（bgFit）
      if(whole){const wk=c.media+'|'+tier;let w=this.strips.get(wk);
        if(w===undefined){w=this.o.strip(c.media,{from:0,to:D,every,h}).then(s=>{this.strips.set(wk,s);return s;},()=>{this.strips.set(wk,null);return null;});this.strips.set(wk,w);}
        if(w&&w.then)w.then(s=>apply(s,0,D));else apply(w,0,D);return;}
      const hit=this.strips.get(key);if(hit&&!hit.then){apply(hit,from,to);return;}
      const near=this.nearStrip(c,span,every);if(near)apply(near.s,near.from,near.to);
      if(hit===null)return;
      if(hit===undefined&&this.whole&&near&&near.full){n._stripTier=null;return;}
      if(hit){hit.then(s=>apply(s,from,to));return;}
      const p=this.o.strip(c.media,{from,to,every,h}).then(s=>{this.strips.set(key,s);if(s)this.keepStrip(c.media,from,to,span,every,s);return s;},()=>{this.strips.set(key,null);return null;});this.strips.set(key,p);p.then(s=>apply(s,from,to));
    }
    // 素材时长还不知道时（时间线文件里没写 media，脚本或成员写的常这样）：这一集里用到这份素材的最远处，整条小图取到这里就盖住所有片段
    mediaSpan(media){if(this._spanDoc!==this.doc){this._spanDoc=this.doc;this._span=new Map();for(const t of this.doc.tracks||[])for(const c of t.clips||[])if(c.media){const e=(c.in||0)+(c.duration||0)*(c.speed||1);if(e>(this._span.get(c.media)||0))this._span.set(c.media,e);}}
      return this._span.get(media)||0;}
    keepStrip(media,from,to,span,every,s){let L=this.stripIdx.get(media);if(!L)this.stripIdx.set(media,L=[]);L.push({from,to,span,every,s});if(L.length>40)L.shift();}
    // 手上已有的小图里最合适的一张：同一段的（档位最近的）先，再是整段盖住的（越贴越好），再是重叠最多的；倒放、定格的只认同一段
    nearStrip(c,span,every){const L=this.stripIdx.get(c.media);if(!L)return null;const from=c.in,to=c.in+c.duration*c.speed,crop=!c.reverse&&!c.freeze;let best=null;
      for(const e of L){const same=e.span===span;if(!same&&!crop)continue;const ov=Math.min(e.to,to)-Math.max(e.from,from);if(!same&&ov<=0)continue;
        const full=same||e.from<=from+0.02&&e.to>=to-0.02,r=same?2:full?1:0,v=same?-Math.abs(Math.log2(e.every/every)):full?-(e.to-e.from):ov;
        if(!best||r>best.r||r===best.r&&v>best.v)best={r,v,full,s:e.s,from:e.from,to:e.to};}
      return best;}
    // 小图按它盖住的素材那一段摆：正好是这个片段那一段时用样式表的铺满；借来的旧图、改长短动画里按秒算位置和宽（和铺满时一样扣掉边框）
    bgFit(n,c){const b=n._bg;if(!b)return;const g=n._geo||c;
      if(!n._geo&&Math.abs(b.from-c.in)<0.01&&Math.abs(b.to-(c.in+c.duration*c.speed))<0.01){if(n._bgx){n._bgx=false;n.style.backgroundSize='';n.style.backgroundPosition='';}return;}
      const P=this.pps,W=Math.max(2,c.duration*P),bw=n.classList.contains('sel')?2:1,k=Math.max(0,(W-2*bw)/W);n._bgx=true;
      n.style.backgroundSize=Math.max(1,(b.to-b.from)/c.speed*P*k)+'px 100%';n.style.backgroundPosition=((c.start-g.start)*P+(b.from-c.in)/c.speed*P*k)+'px 0px';}
    // 波形。view={x,w} 是缩放动画每一帧用的（不取数据、不量高度）；比例、滚动位置、片段都没变时不重画
    envelope(c){if(!(c.keys&&c.keys.volume)&&!(c.fade_in>0)&&!(c.fade_out>0))return null;const N=120,pts=[];
      for(let i=0;i<=N;i++){const t=c.start+c.duration*Math.min(i/N,1-1e-6);const v=M.gainAt(c,t);const d=v<=0.0001?-40:Math.max(-40,Math.min(12,20*Math.log10(v)));pts.push((i/N*1000).toFixed(1)+','+((12-d)/52*100).toFixed(2));}
      const NS='http://www.w3.org/2000/svg';const svg=document.createElementNS(NS,'svg');svg.setAttribute('class','ct-env');svg.setAttribute('viewBox','0 0 1000 100');svg.setAttribute('preserveAspectRatio','none');svg.setAttribute('aria-hidden','true');
      const pl=document.createElementNS(NS,'polyline');pl.setAttribute('points',pts.join(' '));pl.setAttribute('vector-effect','non-scaling-stroke');svg.append(pl);return svg;}
    waveDraw(n,c,view){
      const cv=n.querySelector('canvas.ct-wave');if(!cv)return;const w=this.waves.get(c.media);
      if(w===undefined){if(view)return;this.waves.set(c.media,null);this.o.wave(c.media).then(r=>{this.waves.set(c.media,r||false);this.paint();},()=>this.waves.set(c.media,false));return;}
      if(!w)return;
      // 画布只盖住片段看得见的那一截，长音频也不建很宽的画布；改长短动画里片段临时占新旧两段合起来那么长，波形也画满那一段
      const P=this.pps,G=n._geo||c,sh=G.start-c.start,left=G.start*P,cw=G.duration*P,vx=view?view.x:this.scroll.scrollLeft,vw=(view?view.w:this.scroll.clientWidth)-HEAD;
      const x0=Math.max(0,vx-left),x1=Math.min(cw,vx+vw-left),H=view&&n._wh||n.clientHeight||40,key=[P,x0,x1,H,sh,c.in,c.speed,c.volume].join('|');n._wh=H;
      if(n._wk===key&&n._wv===w)return;n._wk=key;n._wv=w;if(x1<=x0){cv.width=0;return;}
      const W=Math.ceil(x1-x0);cv.style.left=x0+'px';cv.style.width=W+'px';cv.width=W;cv.height=H;
      const g=cv.getContext('2d');g.clearRect(0,0,W,H);g.fillStyle='rgba(120,240,214,.85)';
      const vol=Math.min(1.6,c.volume);
      for(let x=0;x<W;x++){const t0=c.in+((x0+x)/P+sh)*c.speed,t1=c.in+((x0+x+1)/P+sh)*c.speed;let i0=Math.max(0,Math.floor(t0*w.rate)),i1=Math.max(i0+1,Math.ceil(t1*w.rate));let m=0;for(let i=i0;i<i1&&i<w.peaks.length;i++)if(w.peaks[i]>m)m=w.peaks[i];
        const hh=Math.max(1,(m/255)*(H-16)*vol);g.fillRect(x,H-4-hh,1,hh);}
    }
    drawRuler(){
      const cv=this.ruler,w=this.scroll.clientWidth-HEAD,dpr=window.devicePixelRatio||1;if(w<=0)return;
      // 宽度、比例、滚动位置都没变就不重画
      const key=[w,dpr,this.pps,this.scroll.scrollLeft,this.doc.canvas.fps,this.review?.start,this.review?.end,this.review?.length].join('|');if(key===this.rulerKey)return;this.rulerKey=key;
      this.rulerBox.style.left=this.scroll.scrollLeft+'px';cv.width=Math.ceil(w*dpr);cv.height=RULER*dpr;cv.style.width=w+'px';cv.style.height=RULER+'px';
      const g=cv.getContext('2d');g.scale(dpr,dpr);g.clearRect(0,0,w,RULER);
      if(this.review&&(this.review.start!=null||this.review.end!=null)){
        const {start,end,length}=this.review,x=t=>Math.round(t*this.pps-this.scroll.scrollLeft);
        const a=x(start??0),b=x(end??length);g.fillStyle=getComputedStyle(cv).color;g.globalAlpha=.18;g.fillRect(a,0,b-a,RULER);
        g.globalAlpha=1;g.fillRect(a,0,b-a,2);
        if(start!=null){g.fillRect(a,0,2,RULER);g.fillRect(a,RULER-3,7,3);}
        if(end!=null){g.fillRect(b-2,0,2,RULER);g.fillRect(b-7,RULER-3,7,3);}
      }
      const fps=this.doc.canvas.fps,steps=[1/fps,2/fps,5/fps,10/fps,0.5,1,2,5,10,15,30,60,120,300,600,1200];const major=steps.find(s=>s*this.pps>=80)||1800;const minor=major/(major>=1?(major%5===0?5:major===2?2:major===1?(this.pps>=fps*8?fps>30?6:5:2):2):2);
      const v0=this.scroll.scrollLeft/this.pps,v1=v0+w/this.pps;const ink=getComputedStyle(cv).getPropertyValue('--c-dim');
      g.strokeStyle=ink;g.fillStyle=ink;g.font='10px "Segoe UI",sans-serif';g.textBaseline='top';
      for(let s=Math.floor(v0/minor)*minor;s<=v1;s+=minor){const x=Math.round((s-v0)*this.pps)+0.5;const big=Math.abs(s/major-Math.round(s/major))<1e-6;g.beginPath();g.moveTo(x,big?RULER-12:RULER-6);g.lineTo(x,RULER);g.stroke();
        if(big)g.fillText(this.label(s,major),x+3,5);}
      for(const n of this.rulerBox.querySelectorAll('.ct-marker'))n.remove();
      for(const m of this.doc.markers||[]){
        if(m.t<v0||m.t>v1)continue;
        const b=el('button','ct-marker');
        b.type='button';b.style.left=Math.max(5,Math.min(w-5,Math.round((m.t-v0)*this.pps)))+'px';
        b.title=M.timecode(m.t,fps)+' '+(m.label||'未命名');
        b.setAttribute('aria-label',b.title);
        b.onpointerdown=e=>e.stopPropagation();
        b.onclick=e=>{e.stopPropagation();this.o.seek(m.t,false);if(e.detail===0)this.o.marker?.(m);};
        b.oncontextmenu=b.ondblclick=e=>{e.preventDefault();e.stopPropagation();this.o.marker?.(m);};
        b.onkeydown=e=>{if(e.key==='Enter'||e.key===' ')e.stopPropagation();};
        this.rulerBox.append(b);
      }
    }
    label(s,step){const fps=this.doc.canvas.fps;const tot=Math.round(s*fps),f=tot%Math.round(fps),sec=Math.floor(tot/Math.round(fps));const mm=String(Math.floor(sec/60)).padStart(2,'0'),ss=String(sec%60).padStart(2,'0');
      return step<1&&f?f+'f':(sec>=3600?Math.floor(sec/3600)+':':'')+mm+':'+ss;}
    placeHead(){this.head.style.transform='translateX('+(HEAD+this.t*this.pps)+'px)';}
    // 鼠标位置换成时间（秒）
    timeAt(clientX){const r=this.scroll.getBoundingClientRect();return Math.max(0,(clientX-r.left-HEAD+this.scroll.scrollLeft)/this.pps);}
    wheel(e){if(e.ctrlKey||e.altKey){e.preventDefault();this.userZoom(this.pps*Math.pow(1.0018,-e.deltaY),this.timeAt(e.clientX));}else if(e.shiftKey){e.preventDefault();if(!this.whole)this.scroll.scrollLeft+=e.deltaY;}}
    rowAt(clientY){for(const r of this.rowEls.values()){const b=r.row.getBoundingClientRect();if(clientY>=b.top&&clientY<b.bottom)return r;}return null;}
    down(e){
      if(e.button!==0||this.drag)return;this.scroll.focus({preventScroll:true});
      const clipEl=e.target.closest('.ct-clip'),inHead=e.target.closest('.ct-head,.ct-corner');if(inHead)return;
      const tr=e.target.closest('.ct-trans');if(tr){this.sel.clear();this.paint();this.o.selectTrans(tr.dataset.id);return;}
      if(!clipEl){
        if(e.target.closest('.ct-lane')&&!e.target.closest('.ct-ruler,.ct-top'))return this.boxSelect(e);
        if(!e.target.closest('.ct-ruler,.ct-lane,.ct-playhead,.ct-top'))return;
        if(!e.shiftKey&&!e.ctrlKey&&this.sel.size){this.sel.clear();this.o.select([]);this.paint();}
        this.scrub(e);return;}
      const id=clipEl.dataset.id,f=M.find(this.doc,id);if(!f)return;
      const key=e.target.closest('.ct-key');
      if(key&&this.o.keyTime&&!e.ctrlKey&&!e.shiftKey){
        this.sel=new Set([id]);this.o.select([id]);this.paint();
        this.o.keyTime(f.clip.start+key._t);
        if(!f.track.locked&&!(this.o.readonly&&this.o.readonly()))this.dragKey(e,key,f.clip);
        return;
      }
      if(e.ctrlKey||e.shiftKey){if(this.sel.has(id))this.sel.delete(id);else this.sel.add(id);}
      else if(!this.sel.has(id)){this.sel.clear();this.sel.add(id);}
      // 组合过的：点一个选中整组
      this.sel=new Set(M.groupOf(this.doc,[...this.sel]));
      this.o.select([...this.sel]);this.paint();
      if(f.track.locked||this.o.readonly&&this.o.readonly())return;   // 有成员在剪这一集时只能选、不能拖
      const mode=e.target.classList.contains('l')?'l':e.target.classList.contains('r')?'r':'move';
      this.drag={mode,id,doc:this.doc,x0:e.clientX,y0:e.clientY,start:f.clip.start,dur:f.clip.duration,track:f.track,node:clipEl,moved:false,pts:M.snapPoints(this.doc,this.t,mode==='move'?[...this.sel]:[id])};
      this.followDrag(e.pointerId);
    }
    followDrag(pointer){
      // 拖过另一段或离开原轨时，松手可能落到别的元素上。整个窗口只跟踪按下的那根指针。
      const target=this.scroll,doc=target.ownerDocument,view=doc.defaultView,drag=this.drag;
      const active=()=>this.drag===drag&&drag.doc===this.doc&&!this.o.readonly?.();
      const move=ev=>{if(ev.pointerId===pointer&&active())this.dragMove(ev);};
      const end=ev=>{
        if(ev.pointerId!=null&&ev.pointerId!==pointer)return;
        if(ev.type==='keydown'&&ev.key!=='Escape')return;
        doc.removeEventListener('pointermove',move,true);
        for(const name of ['pointerup','pointercancel','keydown'])doc.removeEventListener(name,end,true);
        target.removeEventListener('lostpointercapture',end);
        view.removeEventListener('blur',end);
        if(target.hasPointerCapture?.(pointer))target.releasePointerCapture(pointer);
        if(this.drag!==drag)return;
        if(ev.type==='pointerup'&&active()){
          this.dragMove(ev);
          this.dragEnd(ev);
        }else this.dragEnd({type:'pointercancel'});
      };
      doc.addEventListener('pointermove',move,true);
      for(const name of ['pointerup','pointercancel','keydown'])doc.addEventListener(name,end,true);
      target.addEventListener('lostpointercapture',end);
      view.addEventListener('blur',end);
      try{target.setPointerCapture(pointer);}catch{} // 窗口内仍可完成拖动
    }
    dragKey(e,key,clip){
      if(!key.isConnected)return;   // 按下这一下让右栏正填着的数字提交了，整条轨重画过，这颗已经不在页面上：收不到松手，不开始拖
      const doc=this.doc,old=M.r6(clip.start+key._t),fps=doc.canvas.fps;
      let target=old;this.keyDrag=key;   // 记的是哪一颗：拖到一半被重画掉（撤销、成员开始剪）也收不到松手，page.js 看它还在不在页面上
      const move=ev=>{
        const dx=ev.clientX-e.clientX;
        target=Math.abs(dx)<3?old:M.r6(Math.max(clip.start,Math.min(M.end(clip),Math.round((old+dx/this.pps)*fps)/fps)));
        key.style.left=(target-clip.start)*this.pps+'px';
        this.o.keyTime(target);
      };
      const up=ev=>{
        if(this.keyDrag===key)this.keyDrag=null;
        key.removeEventListener('pointermove',move);
        for(const name of ['pointerup','pointercancel','lostpointercapture'])key.removeEventListener(name,up);
        key.style.left=key._t*this.pps+'px';
        if(this.doc!==doc)return;
        if(ev.type!=='pointerup')this.o.keyTime(old);
        else if(old!==target)this.o.keyMove(clip.id,old,target);
      };
      key.addEventListener('pointermove',move);
      for(const name of ['pointerup','pointercancel','lostpointercapture'])key.addEventListener(name,up);
      try{key.setPointerCapture(e.pointerId);}catch{up({type:'pointercancel'});}
    }
    scrub(e){
      const tgt=this.scroll,ends=['pointerup','pointercancel','lostpointercapture'];
      const go=ev=>{if(ev.pointerId===e.pointerId)this.o.seek(this.timeAt(ev.clientX),true);};
      const up=ev=>{
        if(ev.pointerId!==e.pointerId)return;
        tgt.removeEventListener('pointermove',go);
        for(const name of ends)tgt.removeEventListener(name,up);
        this.o.endScrub?.();
      };
      tgt.setPointerCapture(e.pointerId);go(e);
      tgt.addEventListener('pointermove',go);
      for(const name of ends)tgt.addEventListener(name,up);
    }
    snapTo(t,extra){if(!this.o.snapOn())return {t,hit:null};const tol=8/this.pps;let best={t,hit:null,d:tol};
      // 同距时仍按吸附点的原顺序，先看左端再看右端。
      const right=t+extra;
      for(const p of this.drag.pts){
        const leftDist=Math.abs(t-p);
        if(leftDist<best.d)best={t:p,hit:p,d:leftDist};
        if(extra){const d=Math.abs(right-p);if(d<best.d)best={t:p-extra,hit:p,d};}
      }
      return best;}
    dragMove(e){const d=this.drag;if(!d)return;const dx=e.clientX-d.x0;if(!d.moved&&Math.abs(dx)<3&&Math.abs(e.clientY-d.y0)<3)return;d.moved=true;
      const dt=dx/this.pps;let line=null;
      if(d.mode==='move'){const s=this.snapTo(Math.max(0,d.start+dt),d.dur);d.newStart=Math.max(0,s.t);line=s.hit;
        // 先读行坐标，再写片段位置，避免每次移动都触发同步排版。
        const r=this.rowAt(e.clientY);d.toTrack=this.sel.size===1&&r&&r.track.kind===d.track.kind&&!r.track.locked?r.track:d.track;
        const dy=d.toTrack.id===d.track.id?0:this.rowEls.get(d.toTrack.id).row.getBoundingClientRect().top-this.rowEls.get(d.track.id).row.getBoundingClientRect().top;
        d.node.style.left=d.newStart*this.pps+'px';
        // 选中了好几个（或整组）：别的几个跟着一起挪
        if(this.sel.size>1)for(const {drawn} of this.rowEls.values())for(const [cid,node] of drawn)if(cid!==d.id&&this.sel.has(cid))node.style.transform='translateX('+((d.newStart-d.start)*this.pps)+'px)';
        d.node.style.transform='translateY('+dy+'px)';d.node.classList.add('dragging');}
      else if(d.mode==='l'){const s=this.snapTo(Math.min(d.start+d.dur-0.04,Math.max(0,d.start+dt)));d.edge=s.t;line=s.hit;d.node.style.left=s.t*this.pps+'px';d.node.style.width=Math.max(2,(d.start+d.dur-s.t)*this.pps)+'px';}
      else{const s=this.snapTo(Math.max(d.start+0.04,d.start+d.dur+dt));d.edge=s.t;line=s.hit;d.node.style.width=Math.max(2,(s.t-d.start)*this.pps)+'px';}
      this.snapLine.classList.toggle('hidden',line==null);if(line!=null)this.snapLine.style.transform='translateX('+(HEAD+line*this.pps)+'px)';}
    dragEnd(ev){const d=this.drag;this.drag=null;this.snapLine.classList.add('hidden');if(!d||!d.moved)return;
      if(d.doc!==this.doc||ev?.type==='pointercancel'){this.paint(true);return;}
      if(d.mode==='move'&&this.o.move){
        const ids=[d.id,...[...this.sel].filter(id=>id!==d.id)];
        this.o.move(ids,d.newStart,ids.length===1?d.toTrack.id:'');return;
      }
      const magnet={magnet:this.o.magnet()};let next=this.doc,label='';
      if(d.mode==='move'&&this.sel.size>1&&this.sel.has(d.id)){next=M.moveMany(this.doc,[...this.sel],d.newStart-d.start,magnet);label='移动了 '+this.sel.size+' 个片段';}
      else if(d.mode==='move'){next=M.move(this.doc,d.id,d.newStart,d.toTrack.id,magnet);label='移动了片段';}
      else{const f=M.find(this.doc,d.id);next=M.resize(this.doc,d.id,d.mode==='l'?'left':'right',d.edge,this.o.mediaDur(f.clip.media),magnet);label='改了片段长短';}
      this.o.change(next,label);}
    dragOver(e){if(e.dataTransfer.types.includes('application/x-cut-trans')){e.preventDefault();e.dataTransfer.dropEffect='copy';return;}
      if(!e.dataTransfer.types.includes('application/x-cut-media'))return;e.preventDefault();e.dataTransfer.dropEffect='copy';
      const t=this.timeAt(e.clientX);this.snapLine.classList.remove('hidden');this.snapLine.style.transform='translateX('+(HEAD+t*this.pps)+'px)';}
    dropIn(e){const tk=e.dataTransfer.getData('application/x-cut-trans');if(tk){e.preventDefault();const r=this.rowAt(e.clientY);this.o.dropTrans(tk,this.timeAt(e.clientX),r?r.track.id:null);return;}
      const raw=e.dataTransfer.getData('application/x-cut-media');this.snapLine.classList.add('hidden');if(!raw)return;e.preventDefault();
      let item;try{item=JSON.parse(raw);}catch{return;}const r=this.rowAt(e.clientY);this.o.dropMedia(item,this.timeAt(e.clientX),r?r.track.id:null);}
    // 某个片段亮一下（几百毫秒，颜色是那位成员的）。实时剪辑已不用它，改用下面 animTouch 这类安静的动作
    flash(id,color){const until=Date.now()+900;this.flashes.set(id,{color,until});if(this.flashes.size>200)for(const [k,v] of this.flashes)if(v.until<Date.now())this.flashes.delete(k);
      for(const {drawn} of (this.rowEls||new Map()).values()){const n=drawn.get(id);if(n){n.classList.remove('flash');void n.offsetWidth;n.style.setProperty('--flash',color);n.classList.add('flash');}}}
    // 实时剪辑「跟着看」：把某一秒、某条轨滚进看得见的地方（已经看得见就不动；整条模式下不横向滚）
    reveal(t,trackId){const x=t*this.pps,v=this.scroll.scrollLeft,w=this.scroll.clientWidth-HEAD;if(!this.whole&&(x<v+20||x>v+w-60))this.scroll.scrollLeft=Math.max(0,x-w*0.3);
      const r=trackId&&this.rowEls&&this.rowEls.get(trackId);if(r){const sb=this.scroll.getBoundingClientRect(),rb=r.row.getBoundingClientRect();if(rb.top<sb.top+RULER||rb.bottom>sb.bottom)this.scroll.scrollTop+=rb.top-sb.top-RULER-(sb.height-RULER-rb.height)/2;}}
    // 换项目：片段小图、波形的缓存按素材路径记的，清掉
    reset(){this.strips.clear();this.waves.clear();this.stripIdx.clear();}
    select(ids){this.sel=new Set(ids);this.transSel=null;this.paint();}
    selectTrans(id){this.transSel=id;this.paint();}
    // 分割点上的转场：两段之间一个小方块，点它在属性栏改；方块两边一层虚线框标出转场占的时间
    // 这条轨上的转场和上回画的一样时不重建，比例变了只挪位置
    transDraw(lane,track,a,b){const P=this.pps,list=[];
      if(track.kind==='video'){const cs=track.clips;for(let i=0;i+1<cs.length;i++){const c=cs[i],nx=cs[i+1];if(!c.transition)continue;const cut=c.start+c.duration;if(cut<a||cut>b||Math.abs(nx.start-cut)>1e-3)continue;list.push([c,cut,Math.min(c.transition.duration,c.duration,nx.duration)]);}}
      const sig=list.map(([c,cut,d])=>c.id+'|'+cut+'|'+d+'|'+c.transition.kind+'|'+(this.transSel===c.id)).join(','),old=lane._trans;
      if(old&&old.sig===sig){if(old.pps!==P){old.pps=P;old.els.forEach(([span,m],i)=>{const [,cut,d]=list[i];span.style.left=(cut-d/2)*P+'px';span.style.width=Math.max(4,d*P)+'px';m.style.left=cut*P+'px';});}return;}
      for(const n of lane.querySelectorAll('.ct-trans,.ct-trans-span'))n.remove();const els=[];
      for(const [c,cut,d] of list){const span=el('i','ct-trans-span');span.style.left=(cut-d/2)*P+'px';span.style.width=Math.max(4,d*P)+'px';
        const m=el('button','ct-trans'+(this.transSel===c.id?' sel':''));m.type='button';m.dataset.id=c.id;m.style.left=cut*P+'px';
        if(!this.o.readonly?.())m.title=(root.CutFx&&root.CutFx.TRANS_INFO[c.transition.kind]?root.CutFx.TRANS_INFO[c.transition.kind][0]:c.transition.kind)+' '+d.toFixed(1)+' 秒（点一下改）';m.setAttribute('aria-label','转场：'+(m.title||d.toFixed(2)+' 秒'));
        m.innerHTML='<svg viewBox="0 0 16 16"><path d="M2 4h5v8H2zM9 4h5v8H9z" fill="none" stroke="currentColor" stroke-width="1.2"/><path d="M6 8h4" stroke="currentColor" stroke-width="1.2"/></svg>';lane.append(span,m);els.push([span,m]);}
      lane._trans={sig,pps:P,els};}
    // 在轨道空白处拖：框选（同剪映）；不拖只点：播放头跳过去、取消选中
    boxSelect(e){const r0=this.content.getBoundingClientRect(),x0=e.clientX-r0.left,y0=e.clientY-r0.top;const add=e.ctrlKey||e.shiftKey;const base=add?new Set(this.sel):new Set();let box=null;
      const tgt=this.scroll;tgt.setPointerCapture(e.pointerId);
      const mv=ev=>{const r=this.content.getBoundingClientRect(),x=ev.clientX-r.left,y=ev.clientY-r.top;if(!box&&Math.abs(x-x0)<4&&Math.abs(y-y0)<4)return;
        if(!box){box=el('div','ct-box');this.content.append(box);}const L=Math.min(x,x0),T=Math.min(y,y0),W=Math.abs(x-x0),H=Math.abs(y-y0);Object.assign(box.style,{left:L+'px',top:T+'px',width:W+'px',height:H+'px'});
        const t0=Math.max(0,(L-HEAD)/this.pps),t1=Math.max(0,(L+W-HEAD)/this.pps);this.sel=new Set(base);
        for(const {row,track} of this.rowEls.values()){if(track.locked)continue;const rr=row.getBoundingClientRect();const top=rr.top-r.top,bot=rr.bottom-r.top;if(bot<T||top>T+H)continue;
          for(const c of track.clips)if(c.start<t1&&c.start+c.duration>t0)this.sel.add(c.id);}
        this.paint();};
      const up=ev=>{tgt.removeEventListener('pointermove',mv);tgt.removeEventListener('pointerup',up);tgt.removeEventListener('pointercancel',up);
        if(box){box.remove();this.o.select([...this.sel]);}else{if(!add&&this.sel.size){this.sel.clear();this.o.select([]);this.paint();}this.o.seek(this.timeAt(ev.clientX));}};
      tgt.addEventListener('pointermove',mv);tgt.addEventListener('pointerup',up);tgt.addEventListener('pointercancel',up);}
    // 右键：片段上的菜单（没选中的先选中它），空白处的菜单
    menu(e){if(e.target.closest('.ct-head,.ct-corner'))return;e.preventDefault();const clipEl=e.target.closest('.ct-clip');let id=null;
      if(clipEl){id=clipEl.dataset.id;if(!this.sel.has(id)){this.sel=new Set([id]);this.o.select([id]);this.paint();}}
      this.o.context(e.clientX,e.clientY,id,this.timeAt(e.clientX));}

    // ---- 整条收进一屏、平滑缩放（实时剪辑时用） ----
    usable(){return this.scroll.clientWidth-HEAD-24;}
    wholePps(){return this.usable()/Math.max(12,(this.doc?M.duration(this.doc):0)*1.35);}   // 片子平时占时间线宽度的六七成到九成（原来 30 秒起、留五成，右边一半是空的）
    setWidth(w){if(w!==this.cw){this.cw=w;this.content.style.width=w+'px';}}
    reduced(){return !!(this.rm&&this.rm.matches);}
    // 整条收进一屏：横向不滚、没有横向滚动条，比例缩到整集再加一半余量都放得下（300 毫秒平滑过去）。关掉时宽度回到按比例算
    setWhole(on){
      if(!on){if(this.whole){this.stopZoom();this.leaveWhole(false);this.paint();}return Promise.resolve();}
      this.stopZoom();this.whole=true;this.wholeWait=false;this.scroll.style.overflowX='hidden';
      if(!this.doc||!this.rowEls||this.usable()<=0){this.wholeWait=true;return Promise.resolve();}   // 还没有文档或量不出宽度：等有了再缩
      this.paint(false);return this.zoomTo(this.wholePps(),300);}
    leaveWhole(tell){if(!this.whole)return;this.whole=false;this.wholeWait=false;this.scroll.style.overflowX='';this.setWidth(this.width());if(tell&&this.o.wholeChanged)this.o.wholeChanged(false);}
    // 整条模式下片子变长、快装不下了才缩，一次缩到再留一半余量；正在缩就改终点，不另起一段；不会自己放大
    keepWhole(){if(!this.whole||!this.doc)return;const u=this.usable(),end=M.duration(this.doc),cur=this.zoomAnim?this.zoomAnim.to:this.pps;
      if(u<=0||end*cur<=u*0.9)return;const want=u/Math.max(12,end*1.35);if(want<cur)this.zoomTo(want,450);}
    holdWhole(){if(!this.wholeWait)return this.keepWhole();if(this.doc&&this.rowEls&&this.usable()>0){this.wholeWait=false;this.zoomTo(this.wholePps(),300);}}
    resized(){this.fitReadOnly();if(this.whole&&this.doc&&this.rowEls){if(!this.zoomAnim)this.setWidth(this.width());this.holdWhole();}this.paint();}
    // 用户自己放大缩小（按钮、滑杆、Ctrl/Alt 滚轮）：先退出整条模式，告诉页面，再缩放
    userZoom(pps,anchorT){this.stopZoom();this.leaveWhole(true);this.setZoom(pps,anchorT);}
    // 把 a 到 b 秒这段铺满看得见的宽度、两边各留一点（AI 的 cut zoom）：退出整条模式；太短放到最大（每秒 600 像素）也铺不满就居中放
    // 页面上的这一集比 b 短（磁盘上刚加长、这里还没换上）时，宽度和缩放下限先按 b 算（extra），等这一集真到了 b 就不再用
    showRange(a,b){this.extra=b;const span=Math.max(1e-3,b-a)*1.06;this.userZoom((this.scroll.clientWidth-HEAD)/span,a);
      const see=(this.scroll.clientWidth-HEAD)/this.pps;this.setWidth(this.width());this.scroll.scrollLeft=Math.max(0,((a+b)/2-see/2)*this.pps);this.paint();if(this.o.laid)this.o.laid();}
    span(){const d=this.doc?M.duration(this.doc):0;if(this.extra&&d>=this.extra)this.extra=0;return Math.max(d,this.extra||0);}
    // 现在看得见的是第几秒到第几秒、每秒多少像素
    viewRange(){const w=Math.max(0,this.scroll.clientWidth-HEAD),x=this.scroll.scrollLeft;return {from:x/this.pps,to:(x+w)/this.pps,pps:this.pps,whole:!!this.whole};}
    // 平滑缩放到 pps：按对数比例缓入缓出，每帧只挪已有节点（relayout），不重建片段、不重取小图和波形，缩完再补画新进画面的片段。
    // 正在缩时再叫：在当前这段上叠一段到新终点，接着走，不跳。整条模式下顺带把横向滚动收回 0；不然 anchorT（默认播放头）那一秒在屏上的位置不动
    zoomTo(pps,ms,anchorT){pps=Math.max(0.01,Math.min(600,pps));const A=this.zoomAnim,sc=this.scroll;
      if(A){A.segs.push({d:Math.log(pps/A.to),t0:performance.now(),ms:Math.max(1,ms||0)});A.to=pps;return A.done;}
      if(!this.doc||!this.rowEls){this.pps=pps;return Promise.resolve();}
      const a=this.whole?null:anchorT==null?this.t:anchorT,off=a==null?0:a*this.pps-sc.scrollLeft;
      if(this.reduced()||!(ms>0)||Math.abs(Math.log(pps/this.pps))<1e-4&&!(this.whole&&sc.scrollLeft)){
        this.pps=pps;this.relayout(this.whole?0:Math.max(0,a*pps-off));this.paint(false);if(this.o.zoomed)this.o.zoomed(pps);return Promise.resolve();}
      let resolve;const done=new Promise(r=>resolve=r),t0=performance.now();
      this.zoomAnim={base:Math.log(this.pps),to:pps,segs:[{d:Math.log(pps/this.pps),t0,ms}],a,off,s0:this.whole?sc.scrollLeft:0,t0,ms,done,resolve,raf:requestAnimationFrame(()=>this.zoomStep())};
      return done;}
    zoomStep(){const A=this.zoomAnim;if(!A)return;const now=performance.now();let lp=A.base,end=true;
      for(const g of A.segs){const k=Math.min(1,Math.max(0,(now-g.t0)/g.ms));lp+=g.d*ease(k);if(k<1)end=false;}
      this.pps=end?A.to:Math.exp(lp);
      this.relayout(this.whole?A.s0*(1-ease(Math.min(1,(now-A.t0)/A.ms))):A.a==null?null:Math.max(0,A.a*this.pps-A.off));
      if(!end){A.raf=requestAnimationFrame(()=>this.zoomStep());return;}
      this.zoomAnim=null;this.paint(false);if(this.o.zoomed)this.o.zoomed(this.pps);A.resolve();}
    // 停在当前比例（用户自己缩放、整段重画时）
    stopZoom(){const A=this.zoomAnim;if(!A)return;cancelAnimationFrame(A.raf);this.zoomAnim=null;A.resolve();}
    // 缩放动画的一帧：已经画出来的片段、关键帧、后期条、转场、影子和切口线按新比例挪位置改宽，刻度尺、播放头跟上；不建片段节点、不取小图和波形
    relayout(sl){if(!this.doc||!this.rowEls)return;const sc=this.scroll,P=this.pps,cw=sc.clientWidth,s=sl==null?sc.scrollLeft:sl;
      this.setWidth(this.whole?cw+Math.max(0,s):this.width());if(sl!=null&&sc.scrollLeft!==sl)sc.scrollLeft=sl;
      const view={x:s,w:cw},v0=s/P,v1=(s+cw)/P,pad=(v1-v0)*0.5;
      for(const {lane,track,drawn} of this.rowEls.values()){
        for(const c of track.clips){const n=drawn.get(c.id);if(!n||this.drag&&this.drag.node===n)continue;this.fitNode(n,c);if(track.kind==='audio')this.waveDraw(n,c,view);}
        this.transDraw(lane,track,v0-pad,v1+pad);}
      for(const e of this.floaters){if(!e.isConnected){this.floaters.delete(e);continue;}if(e._span){e.style.left=e._span.start*P+'px';e.style.width=Math.max(2,e._span.duration*P)+'px';}else e.style.left=e._at*P+'px';}
      this.drawRuler();this.placeHead();if(this.o.laid)this.o.laid();}
    // 片段节点按当前比例摆（改长短动画里按 _geo 那一段摆，里面的关键帧、后期条跟着错开）
    fitNode(n,c){const P=this.pps,g=n._geo||c,sh=(c.start-g.start)*P;n.style.left=g.start*P+'px';n.style.width=Math.max(2,g.duration*P)+'px';
      for(const k of n.children){if(k._t!=null)k.style.left=k._t*P+sh+'px';else if(k._a!=null){k.style.left=k._a*P+sh+'px';k.style.width=Math.max(2,(k._b-k._a)*P)+'px';}}
      this.bgFit(n,c);}

    // ---- 给页面画光标用的位置（屏幕坐标） ----
    nodeOf(id){if(!this.rowEls)return null;for(const {drawn} of this.rowEls.values()){const n=drawn.get(id);if(n)return n;}return null;}
    clipRect(id){const n=this.nodeOf(id);return n?n.getBoundingClientRect():null;}
    laneRect(trackId){const r=this.rowEls&&this.rowEls.get(trackId);return r?r.lane.getBoundingClientRect():null;}
    // 某条轨上某一秒：x 是那一秒，y 是那条轨的中线；没有这条轨时 y 是刻度尺的中线
    pointAt(trackId,t){const r=trackId!=null&&this.rowEls&&this.rowEls.get(trackId),x=this.content.getBoundingClientRect().left+HEAD+(t||0)*this.pps;
      const b=(r?r.row:this.rulerBox).getBoundingClientRect();return {x,y:b.top+b.height/2};}
    // 改长短：动的是哪一头，那一头改之前、改之后在屏幕上的 x（光标跟着那一头走），y 是那条轨的中线
    planTrim(id,before){const f=this.doc&&M.find(this.doc,id);if(!f||!before)return null;const c=f.clip,b1=before.start+before.duration,a1=c.start+c.duration;
      const left=Math.abs(before.start-c.start)>Math.abs(b1-a1),p0=this.pointAt(f.track.id,left?before.start:b1),p1=this.pointAt(f.track.id,left?c.start:a1);
      return {edge:left?'left':'right',x0:p0.x,x1:p1.x,y:p0.y};}

    // ---- 实时剪辑的动作：都回一个放完才兑现的 Promise，{speed} 越大越快；系统开了「减少动态效果」时什么都不演，直接是最后的样子 ----
    anim(n,kf,ms,easing,fill){const a=n.animate(kf,{duration:Math.max(0,ms),easing:easing||'linear',fill:fill||'none'});return a.finished.then(()=>a,()=>a);}
    // 新片段出现：grow 从左往右长出来，type 文字一截一截打出来，drop 从上面轻轻落下，fade 淡入
    animIn(id,style,o){const n=this.nodeOf(id);if(!n||this.reduced())return Promise.resolve();const R=['inset(0 100% 0 0 round 6px)','inset(0 0% 0 0 round 6px)'];
      const K={grow:[{clipPath:R},260,'cubic-bezier(.2,.7,.3,1)'],type:[{clipPath:R},300,'steps(6,end)'],drop:[[{opacity:0,transform:'translateY(-8px)',offset:0}],180,'ease-out']}[style]||[[{opacity:0,offset:0}],150,'ease-out'];
      return this.anim(n,K[0],K[1]/speedOf(o),K[2]).then(()=>{});}
    // 改长短：片段临时占新旧两段合起来那么长，裁切从旧的那一段滑到新的那一段（那一头被拖着走），放完回到新的样子
    animTrim(id,before,o){const f=this.doc&&M.find(this.doc,id),n=this.nodeOf(id);if(!f||!n||!before||this.reduced())return Promise.resolve();
      const c=f.clip,b0=before.start,b1=b0+before.duration,a0=c.start,a1=a0+c.duration,u0=Math.min(a0,b0),U=Math.max(a1,b1)-u0;if(!(U>0))return Promise.resolve();
      const ins=(s,e)=>'inset(0 '+pc((u0+U-e)/U*100)+' 0 '+pc((s-u0)/U*100)+' round 6px)',ms=380/speedOf(o),P=this.pps,tok={};
      n._geo={start:u0,duration:U};n._geoTok=tok;this.fitNode(n,c);if(f.track.kind==='audio')this.waveDraw(n,c);
      const runs=[this.anim(n,{clipPath:[ins(b0,b1),ins(a0,a1)]},ms,'ease-in-out','forwards')];
      // 动的是左头时片段名跟着左头走
      const lb=n.querySelector('.ct-label');if(lb&&Math.abs(a0-b0)>1e-6)runs.push(this.anim(lb,{translate:[(b0-u0)*P+'px 0px',(a0-u0)*P+'px 0px']},ms,'ease-in-out','forwards'));
      // 放完在同一刻摆回新的样子、撤掉裁切，中间不会露出一帧没裁的长条
      return Promise.all(runs).then(as=>{for(const a of as)a.cancel();if(n._geoTok!==tok)return;n._geo=null;const g=n.isConnected&&this.doc&&M.find(this.doc,id);
        if(g){this.fitNode(n,g.clip);if(g.track.kind==='audio')this.waveDraw(n,g.clip);}});}
    // 挪（含换轨）：节点从改之前的位置滑到现在的位置；beforeRect 是改之前用 clipRect 量的
    animMove(id,beforeRect,o){const n=this.nodeOf(id);if(!n||!beforeRect||this.reduced())return Promise.resolve();const r=n.getBoundingClientRect();
      const dx=beforeRect.left-r.left,dy=beforeRect.top+(beforeRect.height||0)/2-(r.top+r.height/2);if(Math.abs(dx)<0.5&&Math.abs(dy)<0.5)return Promise.resolve();
      n.style.zIndex='3';return this.anim(n,{transform:['translate('+dx+'px,'+dy+'px)','translate(0px,0px)']},400/speedOf(o),'cubic-bezier(.3,.7,.3,1)').then(()=>{n.style.zIndex='';});}
    // 删、换之前留一个影子：同一条轨上一份一模一样、不接鼠标的副本，交给 animOut 淡掉
    ghost(id){if(this.reduced())return null;const n=this.nodeOf(id);if(!n||!n.parentNode)return null;const f=this.doc&&M.find(this.doc,id),G=n._geo||f&&f.clip;
      const g=n.cloneNode(true);g.classList.add('ct-ghost');g.classList.remove('flash','dragging');g.removeAttribute('data-id');g.removeAttribute('title');g.setAttribute('aria-hidden','true');g.style.pointerEvents='none';
      const a=n.querySelectorAll('canvas'),b=g.querySelectorAll('canvas');a.forEach((cv,i)=>{if(cv.width&&cv.height)b[i].getContext('2d').drawImage(cv,0,0);});
      if(G)g._span={start:G.start,duration:G.duration};n.parentNode.append(g);this.floaters.add(g);return g;}
    animOut(g,o){if(!g)return Promise.resolve();const bye=()=>{g.remove();this.floaters.delete(g);};if(this.reduced()){bye();return Promise.resolve();}
      return this.anim(g,[{opacity:0}],220/speedOf(o),'ease-out','forwards').then(bye);}
    // 切开：切口处一条细线淡入，两半各往外让 5 像素再合拢，线淡出
    animSplit(leftId,rightId,cutT,o){const f=this.doc&&M.find(this.doc,leftId||rightId),r=f&&this.rowEls&&this.rowEls.get(f.track.id);if(!r||this.reduced())return Promise.resolve();
      const T=390/speedOf(o),o1=90/390,o2=230/390,line=el('i','ct-cutline');line.setAttribute('aria-hidden','true');
      line.style.cssText='position:absolute;top:0;bottom:0;width:1.5px;margin-left:-.75px;background:rgba(255,255,255,.85);z-index:4;pointer-events:none;opacity:0';line._at=cutT;line.style.left=cutT*this.pps+'px';r.lane.append(line);this.floaters.add(line);
      const side=dx=>[{transform:'translateX(0px)',offset:0},{transform:'translateX(0px)',offset:o1,easing:'ease-out'},{transform:'translateX('+dx+'px)',offset:o2,easing:'ease-in'},{transform:'translateX(0px)',offset:1}];
      const runs=[this.anim(line,[{opacity:0,offset:0},{opacity:1,offset:o1},{opacity:1,offset:o2},{opacity:0,offset:1}],T)];
      for(const [id,dx] of [[leftId,-5],[rightId,5]]){const n=this.nodeOf(id);if(n)runs.push(this.anim(n,side(dx),T));}
      return Promise.all(runs).then(()=>{line.remove();this.floaters.delete(line);});}
    // 改属性：片段里一圈很淡的白边亮起再退掉，不变色
    animTouch(id,o){const n=this.nodeOf(id);if(!n||this.reduced())return Promise.resolve();const m=el('i','ct-touch');m.setAttribute('aria-hidden','true');
      m.style.cssText='position:absolute;inset:0;border-radius:5px;box-shadow:inset 0 0 0 1px rgba(255,255,255,.55);pointer-events:none;z-index:2;opacity:0';n.append(m);
      return this.anim(m,{opacity:[0,1,0]},500/speedOf(o),'ease-in-out').then(()=>m.remove());}
  }
  Tracks.HEAD=HEAD;root.CutTracks=Tracks;
})(window);
