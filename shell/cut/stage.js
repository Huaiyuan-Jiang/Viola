// 实时剪辑的「演」：AI 用 cut 命令一下就改完一处，页面不照着瞬间变，而是把每一步演成一段看得懂的连贯动作。
// 显示的那一版可以比磁盘上的真文件慢几秒：每位成员一个动作队列，现场记录来一条排一条，一条条演；落后多了平滑加快，不跳到最新；
// 成员收工后把剩下的加快演完，显示的和磁盘上的一致了才解锁。
// 前半是不碰页面的算法（单测 require 同一份）；后半是光标层和排队演的那个「台」，只在页面里用。
(function(root){
  'use strict';
  const near=(a,b)=>Math.abs(a-b)<1e-3;
  const clone=o=>JSON.parse(JSON.stringify(o));
  // ---- 两版时间线之间，片段一个个怎么变了 ----
  // add：新的；remove：没了；change：同一个编号的片段内容或所在的轨变了（fromTrack 是原来那条轨）
  function diffDocs(a,b){const A=new Map(),B=new Map();
    for(const t of (a&&a.tracks)||[])for(const c of t.clips||[])A.set(c.id,{track:t.id,clip:c});
    for(const t of (b&&b.tracks)||[])for(const c of t.clips||[])B.set(c.id,{track:t.id,clip:c});
    const out=[];
    for(const [id,x] of B){const p=A.get(id);if(!p)out.push({type:'add',id,track:x.track,after:x.clip});
      else if(p.track!==x.track||JSON.stringify(p.clip)!==JSON.stringify(x.clip))out.push({type:'change',id,track:x.track,fromTrack:p.track,before:p.clip,after:x.clip});}
    for(const [id,p] of A)if(!B.has(id))out.push({type:'remove',id,track:p.track,before:p.clip});
    return out;}
  // 只留显示的那一版里还没有的变化（别的成员先演了、或者这一版已经演过了的不再演）
  function pending(shown,delta){const S=new Map();for(const t of (shown&&shown.tracks)||[])for(const c of t.clips||[])S.set(c.id,{track:t.id,clip:c});
    return delta.filter(ch=>{const s=S.get(ch.id);if(ch.type==='remove')return !!s;return !s||s.track!==ch.track||JSON.stringify(s.clip)!==JSON.stringify(ch.after);});}
  // 把一组片段变化放到显示的那一版上：只动这几个片段，别的成员同时在改的片段原样不动。轨道还没有的照 ref（磁盘上那一版）补一条空的
  // 显示的那一版里还没有的轨，照 ref（磁盘上那一版）的样子补一条空的，放在 ref 里的先后位置上
  function addTrack(d,tid,ref){if(tid==null||d.tracks.some(t=>t.id===tid))return;const rt=ref&&ref.tracks.find(t=>t.id===tid);if(!rt)return;
    const nt=Object.assign(clone(rt),{clips:[]});const order=ref.tracks.map(t=>t.id);const at=order.indexOf(tid);let i=d.tracks.findIndex(t=>order.indexOf(t.id)>at);if(i<0)i=d.tracks.length;d.tracks.splice(i,0,nt);}
  // 成员新加了一条轨（还没有片段）：显示的那一版只多这一条空轨
  function addTracks(shown,ids,ref){const d=clone(shown);d.tracks=d.tracks||[];for(const id of ids)addTrack(d,id,ref);return d;}
  function applyDelta(shown,delta,ref){const d=clone(shown);d.tracks=d.tracks||[];
    for(const ch of delta)addTrack(d,ch.track,ref);
    for(const ch of delta){for(const t of d.tracks)t.clips=t.clips.filter(c=>c.id!==ch.id);
      if(ch.type!=='remove'){const t=d.tracks.find(x=>x.id===ch.track);if(t){t.clips.push(clone(ch.after));t.clips.sort((a,b)=>a.start-b.start);}}}
    if(ref&&ref.media)d.media=Object.assign({},d.media||{},ref.media);
    return d;}
  // 这一处变化演成哪种动作
  function kindOf(ch,op,trackKind){
    if(ch.type==='add')return op==='split'?'split':trackKind==='text'?'type':'drop';
    if(ch.type==='remove')return 'out';
    const a=ch.before,b=ch.after;
    if(ch.fromTrack!==ch.track)return 'move';
    if(op==='split')return 'split';
    if(near(a.start,b.start)&&!near(a.duration,b.duration))return 'trim';
    if(near(a.start+a.duration,b.start+b.duration)&&!near(a.start,b.start))return 'trim';
    if(!near(a.start,b.start))return 'move';
    return 'touch';}
  // 一步里最要紧的那一处（光标去那里演）：命令说的那个片段优先，其次新放的、改长短的、挪的
  function mainChange(delta,e){if(!delta.length)return null;const byId=e&&e.clip&&delta.find(c=>c.id===e.clip);if(byId)return byId;
    const rank={add:0,change:1,remove:2};return delta.slice().sort((a,b)=>rank[a.type]-rank[b.type])[0];}
  // ---- 光标怎么走：一条带一点弧度的贝塞尔曲线，起步和收尾有缓动，时长跟着距离走 ----
  // bend 在 -1 到 1 之间：弯向哪一边、弯多少（每位成员、每一段都不一样，不像排练过）
  function curve(p0,p3,bend){const dx=p3.x-p0.x,dy=p3.y-p0.y,d=Math.hypot(dx,dy)||1;const nx=-dy/d,ny=dx/d;const k=bend*Math.min(110,d*0.22);
    return [p0,{x:p0.x+dx*0.28+nx*k,y:p0.y+dy*0.28+ny*k},{x:p0.x+dx*0.74+nx*k*0.8,y:p0.y+dy*0.74+ny*k*0.8},p3];}
  function bez(c,t){const u=1-t,a=u*u*u,b=3*u*u*t,g=3*u*t*t,h=t*t*t;return {x:a*c[0].x+b*c[1].x+g*c[2].x+h*c[3].x,y:a*c[0].y+b*c[1].y+g*c[2].y+h*c[3].y};}
  // 起步和收尾慢、中间快；用正弦这一种，最快的那一刻只有平均速度的 1.6 倍（三次方的那种要 3 倍，远的一段会一帧跨太多）
  function ease(t){return 0.5-0.5*Math.cos(Math.PI*Math.min(1,Math.max(0,t)));}
  // 近的两三百毫秒，远的不到一秒；加快时也不快过每毫秒 2.2 像素的峰值（相邻两帧不超过约 40 像素）
  function travelMs(dist,speed){speed=Math.max(1,speed||1);return Math.max(dist*0.8,Math.max(240,Math.min(900,200+dist*0.75))/speed);}
  // 落后多少就加快多少：平滑地加，最多三倍；收工以后至少两倍半把剩下的演完
  function pace(lagS,queued,finishing){let s=1+Math.min(1.5,Math.max(0,(lagS-4)/4))+Math.min(0.5,Math.max(0,(queued-6)/6));if(finishing)s=Math.max(s,2.5);return Math.min(3,s);}
  // 名字算出一个固定的数（每位成员的弧度方向、停顿不一样）
  function hash(s){let h=0x811c9dc5;for(const ch of String(s||''))h=Math.imul(h^ch.charCodeAt(0),0x01000193)>>>0;return h;}
  // 系统开了「减少动态效果」
  const reduced=()=>!!(root.matchMedia&&root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  // 从落盘记录核对归属。漏读版本时，只信明细里能按编号、轨道和起止时间对上的片段。
  function indexDoc(doc){
    const index=new Map();
    for(const t of doc?.tracks||[])for(const clip of t.clips||[])index.set(clip.id,{track:t.id,clip});
    return index;
  }
  function samePlace(entry,track,at,dur){
    return !!entry && entry.track===track && Number.isFinite(at) && at>=0 && Number.isFinite(dur) && dur>0 &&
      near(entry.clip.start,at) && near(entry.clip.duration,dur);
  }
  function landed(e,base,ref,displayed){
    if(!e || e.phase!=='done'||e.op==='note'||e.act||!Number.isSafeInteger(e.rev)||e.rev<1||
       !ref||!Number.isSafeInteger(ref.revision)||ref.revision<e.rev)return [];
    const adjacent=base?.revision===e.rev-1 && ref.revision===e.rev;
    // 旧记录没给改动清单，必须有原始相邻两版，不能把整条轨的差异算给这一位。
    if(e.changes===undefined && e.baseRev===undefined && e.changeCount===undefined){
      if(!adjacent)return [];
      const delta=diffDocs(base,ref);
      if(e.clip&&!delta.some(c=>c.id===e.clip))return [];
      return delta;
    }
    if(e.baseRev!==e.rev-1 || !Array.isArray(e.changes) || !Number.isSafeInteger(e.changeCount) ||
       e.changeCount<e.changes.length || e.changes.length>128 || !e.changes.length)return [];
    const old=indexDoc(base||displayed),now=indexDoc(ref),found=[],ids=new Set();
    for(const a of e.changes){
      if(!a?.clip||!a.track||ids.has(a.clip))return [];
      ids.add(a.clip);
      const x=old.get(a.clip),y=now.get(a.clip);
      if(a.type==='remove'){
        if(y||!samePlace(x,a.track,a.at,a.dur))continue;
        found.push({type:'remove',id:a.clip,track:a.track,before:x.clip});
        continue;
      }
      if(!samePlace(y,a.track,a.at,a.dur))continue;
      if(a.type==='add'){
        if(adjacent && x)continue;
        found.push({type:'add',id:a.clip,track:a.track,after:y.clip});
      }else if(a.type==='change'){
        if(adjacent && (!samePlace(x,a.fromTrack,a.fromAt,a.fromDur) ||
           x.track===y.track && JSON.stringify(x.clip)===JSON.stringify(y.clip)))continue;
        // 不用更晚一版里恰好同位置的内容冒充上一版调色、换源等操作。
        if(ref.revision!==e.rev && a.op!=='move' && a.op!=='trim')continue;
        if(!x && base?.revision===e.baseRev)continue;
        const before=x && samePlace(x,a.fromTrack,a.fromAt,a.fromDur)?x.clip:null;
        // 缺旧位置时只标出有证据的新位置，不演从哪里拖过来。
        found.push({type:'change',id:a.clip,track:a.track,after:y.clip,before,fromTrack:before?x.track:null});
      }
    }
    return found;
  }
  // 新进页面只标记仍在本轮工作的成员最近的实际落点，绝不把旧记录重新播放一遍。
  function recentLandings(events,active,doc,now){
    const used=new Set(),seen=new Set(),out=[];
    const sorted=events.filter(e=>e.phase==='done'&&e.rev>0&&e.rev<=doc?.revision&&e.op!=='note').sort((a,b)=>b.rev-a.rev);
    for(const e of sorted){
      const live=active.some(c=>c.seat===e.seat&&c.job!=null&&e.job!=null&&String(c.job)===String(e.job));
      if(live&&!seen.has(e.seat)&&Number.isFinite(e.t)&&now>=e.t&&now-e.t<=8){
        seen.add(e.seat);
        const list=landed(e,null,doc).filter(ch=>ch.after&&!used.has(ch.id));
        if(list.length)out.push({e,list});
      }
      for(const a of e.changes||[])used.add(a.clip);
      if(e.clip)used.add(e.clip);
    }
    return out;
  }
  const api={landed,recentLandings,diffDocs,pending,applyDelta,addTracks,kindOf,mainChange,curve,bez,ease,travelMs,pace,hash,reduced};

  if(typeof document!=='undefined'){
    const ARROW='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2.2 1.6 13.6 7.1a.5.5 0 0 1-.05.92L8.6 9.6l-2.3 4.7a.5.5 0 0 1-.92-.06L1.5 2.3a.5.5 0 0 1 .7-.7z" fill="var(--c)" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
    function ink(hex){const m=/^#?([0-9a-f]{6})$/i.exec(String(hex||''));if(!m)return '#111';const n=parseInt(m[1],16);const lin=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4);};
      const L=0.2126*lin(n>>16&255)+0.7152*lin(n>>8&255)+0.0722*lin(n&255);return (L+0.05)/0.0605>=1.05/(L+0.05)?'#111':'#fff';}
    api.ink=ink;
    // ---- 光标层：整页一层，光标能从素材栏走到时间线上；位置每一帧用 transform 摆，不走 CSS 过渡 ----
    class Cursors{
      constructor(host){this.host=host;this.box=document.createElement('div');this.box.className='cut-cursors';this.box.setAttribute('aria-hidden','true');host.append(this.box);this.m=new Map();this.marks=new Map();}
      get(seat){return this.m.get(seat);}
      ensure(seat,color,title){let c=this.m.get(seat);
        if(!c){const el=document.createElement('div');el.className='cut-cursor';el.dataset.seat=seat;el.innerHTML=ARROW;const plate=document.createElement('span');plate.className='cut-cursor-name';const icon=document.createElement('i');icon.className='cut-cursor-kind';const name=document.createElement('b');plate.append(icon,name);el.append(plate);el.style.opacity='0';this.box.append(el);
          c={seat,el,plate,icon,name,x:-100,y:-100,shown:false,bend:(hash(seat)%2?1:-1)*(0.55+(hash(seat)%7)/14),moves:0,anchor:null,carry:null};this.m.set(seat,c);}
        c.color=color;c.el.style.setProperty('--c',color);c.el.style.setProperty('--ink',ink(color));c.title=title;return c;}
      // 尖端固定在真实时间与轨道上。同处只挪开名字牌，连线指回同一个剪点。
      arrange(){
        const occupied=[],w=this.host.clientWidth,h=this.host.clientHeight;
        // 同一帧先量完所有名牌。定位期间不再读取布局。
        const pins=Array.from(this.m.values()).filter(c=>c.anchor&&c.shown&&!c.el.hidden);
        const sizes=pins.map(c=>({c,width:c.plate.offsetWidth||100,height:c.plate.offsetHeight||22}));
        for(const {c,width,height} of sizes){
          const fits=(x,y)=>x>=3&&y>=3&&x+width<=w-3&&y+height<=h-3&&
            !occupied.some(r=>x<r.x+r.w+4&&x+width+4>r.x&&y<r.y+r.h+3&&y+height+3>r.y);
          // 优先给相邻轨的指针和片段名称留出位置。拥挤时先保证每个成员的名字能读到。
          const covers=(x,y)=>pins.some(other=>other!==c&&
            x<other.x+76&&x+width>other.x-3&&y<other.y+10&&y+height>other.y-10);
          let x,y;
          outer:for(const avoid of [true,false])for(const dy of [13,-height-5,40,-height-32,67,-height-59,94,-height-86]){
            for(const dx of [12,80,-width-7]){
              const left=c.x+dx,top=c.y+dy;
              if(fits(left,top)&&(!avoid||!covers(left,top))){x=left;y=top;break outer;}
            }
          }
          x??=Math.max(3,Math.min(w-width-3,c.x+12));y??=Math.max(3,Math.min(h-height-3,c.y+13));
          occupied.push({x,y,w:width,h:height});
          c.plate.style.left=(x-c.x)+'px';c.plate.style.top=(y-c.y)+'px';
          const dx=x-c.x+(x<c.x?width-6:6),dy=y-c.y+height/2;
          c.el.style.setProperty('--lead-size',Math.hypot(dx,dy)+'px');
          c.el.style.setProperty('--lead-turn',Math.atan2(dy,dx)+'rad');
        }
      }
      pin(seat,anchor,point){
        const c=this.m.get(seat);if(!c)return;
        c.anchor=anchor;
        c.el.classList.add('pinned');
        c.el.dataset.track=anchor.track||'';
        c.el.dataset.at=String(anchor.at);
        c.el.dataset.clip=anchor.clip||'';
        if(point)this.reflow(point);
        this.wake(c);
      }
      reflow(point){
        let changed=false;
        const positions=[];
        for(const c of this.m.values()){
          if(c.anchor)positions.push({c,p:point(c.anchor)});
        }
        for(const {c,p} of positions){
          if(!p){if(!c.el.hidden){c.el.hidden=true;changed=true;}continue;}
          if(!c.shown||c.el.hidden||Math.abs(c.x-p.x)>.2||Math.abs(c.y-p.y)>.2||c.anchor!==c.lastAnchor){
            c.el.hidden=false;c.shown=true;c.dest=p;c.el.style.opacity='';
            this.put(c,p.x,p.y);c.lastAnchor=c.anchor;changed=true;
          }
        }
        if(changed)this.arrange();
      }
      // 每个改动都留同色边线。轨道补绘复用节点时，用标记持有人防止旧定时器擦掉新颜色。
      mark(seat,id,node){
        const c=this.m.get(seat);if(!c||!node)return;
        const old=this.marks.get(id);if(old)this.unmark(id);
        node.dataset.liveSeat=seat;
        node.style.setProperty('--live-owner',c.color);
        this.marks.set(id,{node,seat,timer:setTimeout(()=>this.unmark(id),4200)});
      }
      unmark(id){
        const mark=this.marks.get(id);if(!mark)return;
        clearTimeout(mark.timer);
        if(mark.node.dataset.liveSeat===mark.seat){
          delete mark.node.dataset.liveSeat;
          mark.node.style.removeProperty('--live-owner');
        }
        this.marks.delete(id);
      }
      detach(c){
        c.anchor=c.lastAnchor=null;c.el.hidden=false;
        c.el.classList.remove('pinned');
        c.plate.style.left=c.plate.style.top='';
        delete c.el.dataset.clip;delete c.el.dataset.track;delete c.el.dataset.at;
      }
      // 名字牌：图标（这件事是哪一类）加称呼；整句放在鼠标停上去的说明里。停止更新后淡出，不在等待和聊天时伪造移动
      label(seat,text,full,icon){const c=this.m.get(seat);if(!c)return;if(c.name.textContent!==c.title)c.name.textContent=c.title;if(icon!=null&&c.iconKey!==icon){c.iconKey=icon;c.icon.innerHTML=icon;}c.plate.title=full||c.title;this.wake(c);}
      wake(c){c.el.classList.remove('quiet');clearTimeout(c.quiet);clearTimeout(c.expire);
        c.quiet=setTimeout(()=>c.el.classList.add('quiet'),4200);
        c.expire=setTimeout(()=>this.remove(c.seat),8000);}
      put(c,x,y){if(root.__cutTrace)root.__cutTrace.push([c.seat,Math.round(performance.now()),Math.round(x),Math.round(y),new Error().stack.split(String.fromCharCode(10))[2].trim().slice(0,60)]);c.x=x;c.y=y;
        // 多个光标同帧移动时，逐个读宽高会迫使浏览器先排完上一个光标和时间码。
        // 保留 clientWidth 的取整和内边距语义，只在容器改变尺寸时重读。
        if(!this.sizeObserver&&root.ResizeObserver){
          const measure=()=>{this.hostWidth=this.host.clientWidth;this.hostHeight=this.host.clientHeight;};
          this.sizeObserver=new root.ResizeObserver(measure);
          this.sizeObserver.observe(this.host);measure();
        }
        const right=(this.hostWidth||this.host.clientWidth)-x,bottom=(this.hostHeight||this.host.clientHeight)-y;
        const flip=right<230,above=bottom<36,corner=right<72&&bottom<96;
        if(flip!==c.flip){c.flip=flip;c.el.classList.toggle('flip',flip);}
        if(above!==c.above){c.above=above;c.el.classList.toggle('above',above);}
        if(corner!==c.corner){c.corner=corner;c.el.classList.toggle('corner',corner);}
        c.el.style.transform='translate3d('+x.toFixed(1)+'px,'+y.toFixed(1)+'px,0)';}
      // 第一次出现：只从已知落点出现
      show(c,p){if(c.shown)return;c.shown=true;this.put(c,p.x,p.y);c.el.style.opacity='';if(reduced())return;c.el.animate([{opacity:0},{opacity:1}],{duration:150});}
      // 走到 p：每一帧按曲线算位置；ms 由距离和速度定
      // 几位要停在同一处（看同一个素材、改同一段）：后到的往下、往上错开一个名字牌的高度，箭头和名字牌不叠在一起
      spot(seat,p){const near=q=>{for(const o of this.m.values()){if(o.seat===seat||!o.shown)continue;const d=o.dest||o;if(Math.abs(d.x-q.x)<90&&Math.abs(d.y-q.y)<22)return true;}return false;};
        for(const dy of [0,22,-22,44,-44]){const q={x:p.x+(dy?8:0),y:p.y+dy};if(!near(q))return q;}return p;}
      travel(seat,p,speed,onFrame,fixed){const c=this.m.get(seat);if(!c||!p)return Promise.resolve();if(c.el.hidden)c.shown=false;this.detach(c);if(!p.exact){if(!fixed)p=this.spot(seat,p);}c.dest=p;this.show(c,p);
        this.wake(c);const p0={x:c.x,y:c.y},dist=Math.hypot(p.x-p0.x,p.y-p0.y);if(dist<1.5||reduced()){this.put(c,p.x,p.y);onFrame&&onFrame(1);return Promise.resolve();}
        c.moves++;const bend=c.bend*((c.moves%3===0)?-0.6:1)*(0.75+((hash(seat+c.moves)%5)/10));const cv=curve(p0,p,fixed?bend*0.25:bend);const ms=fixed?Math.max(fixed,dist*0.8):travelMs(dist,speed);   // 拖着片段那一头走时几乎走直线，和片段一起到
        // 进度按每一帧最多 18 毫秒算：页面一时卡住（隔了几十毫秒才画下一帧）时光标慢一点，不一下跨过去
        return new Promise(done=>{let k=0,last=performance.now();const step=now=>{if(this.m.get(seat)!==c)return done();k=Math.min(1,k+Math.min(18,Math.max(0,now-last))/ms);last=now;const q=bez(cv,ease(k));this.put(c,q.x,q.y);onFrame&&onFrame(k);
          if(k<1)requestAnimationFrame(step);else done();};requestAnimationFrame(step);});}
      // 拖着东西：一个小块跟在光标右下方
      carry(seat,el){const c=this.m.get(seat);if(!c)return;if(c.carry)c.carry.remove();c.carry=el;if(el){el.classList.add('cut-carry');c.el.append(el);}}
      drop(seat){const c=this.m.get(seat);if(!c||!c.carry)return;const el=c.carry;c.carry=null;if(reduced()){el.remove();return;}el.animate([{opacity:1},{opacity:0}],{duration:140,fill:'forwards'}).finished.then(()=>el.remove(),()=>el.remove());}
      fade(seat,on){const c=this.m.get(seat);if(c)c.el.classList.toggle('idle',!!on);}
      remove(seat){const c=this.m.get(seat);if(!c)return;clearTimeout(c.quiet);clearTimeout(c.expire);this.m.delete(seat);for(const [id,mark] of this.marks)if(mark.seat===seat)this.unmark(id);if(reduced()||!c.shown){c.el.remove();return;}c.el.animate([{opacity:1},{opacity:0}],{duration:200,fill:'forwards'}).finished.then(()=>c.el.remove(),()=>c.el.remove());}
      clear(){
        for(const c of this.m.values()){clearTimeout(c.quiet);clearTimeout(c.expire);c.el.remove();}
        this.m.clear();
        for(const id of this.marks.keys())this.unmark(id);
      }
      seats(){return [...this.m.keys()];}
    }
    api.Cursors=Cursors;
    const wait=ms=>new Promise(r=>setTimeout(r,ms));
    // ---- 台：排队、一条条演、和磁盘对齐 ----
    // h：页面给的口子 {shown(), setShown(doc,{changes}), point(target)→{x,y}（相对 host）, color(seat), title(seat,fallback), perform(seat,e,plan,speed,cursors)→Promise, played(e), idle()}
    class Stage{
      constructor(host,h){this.h=h;this.cur=new Cursors(host);this.snaps=new Map();this.latest=new Map();this.target=null;this.q=new Map();this.running=new Set();this.finishing=false;this.newest=0;this.gen=0;this.calm=null;}
      // 磁盘上读到的一版：按 revision 记下（演到那一步时拿它算这一步改了什么）
      disk(doc){if(!doc)return;const r=doc.revision|0;this.snaps.set(r,doc);if(this.snaps.size>120){const ks=[...this.snaps.keys()].sort((a,b)=>a-b);for(const k of ks.slice(0,this.snaps.size-120))this.snaps.delete(k);}
        if(!this.target||r>=(this.target.revision|0)){if(!this.target||this.target!==doc)this.diskAt=performance.now();this.target=doc;}this.later();}
      queued(){let n=0;for(const q of this.q.values())n+=q.length;return n;}
      busy(){return this.queued()>0||this.running.size>0||!!this.syncing;}
      lagS(){let old=Infinity;for(const q of this.q.values())if(q.length)old=Math.min(old,q[0].e.t);return old===Infinity?0:Math.max(0,this.newest-old);}
      speed(){return pace(this.lagS(),this.queued(),this.finishing);}
      // 现场记录来一条：排进这位成员的队；它自己的队一条条演，几位之间同时演
      push(e){this.lastPush=performance.now();this.newest=Math.max(this.newest,e.t||0);const q=this.q.get(e.seat)||[];this.q.set(e.seat,q);let i=q.length;while(i>0&&(q[i-1].e.t||0)>(e.t||0))i--;q.splice(i,0,{e});this.pump(e.seat);}   // 两处来源（现场记录、成员的活）到得有先后，按发生的时刻排
      async pump(seat){if(this.running.has(seat))return;this.running.add(seat);const g=this.gen;
        try{const q=this.q.get(seat);while(q&&q.length&&g===this.gen){const a=q.shift();try{await this.play(a.e,g);}catch(err){if(root.console)console.warn('实时剪辑：这一步没演成',err);}}}
        finally{if(g===this.gen){this.running.delete(seat);this.later();}}}
      async play(e,g){const h=this.h,s=this.speed();
        h.played&&h.played(e,'start');
        // 意图只记在动态里。等成功记录和实际版本都到齐才移动时间线光标。
        // 同一轮读到起止两条时，先标出正在做的这一步。只等这位成员，不占文件锁。
        if(e.phase==='aim'){await wait(200/s);return;}
        if(e.phase!=='done'||e.op==='note'||e.rev==null||e.act){
          if(e.phase==='fail')this.cur.remove(e.seat);
          else if(e.act&&e.kind==='look')await this.cur.travel(e.seat,h.point({e,at:e.at}),s);
          if(g===this.gen)h.played?.(e,'end');
          return;
        }
        const plan=await this.plan(e,g);if(g!==this.gen)return;
        await h.perform(e.seat,e,plan,this.speed(),this.cur);if(g!==this.gen)return;h.played&&h.played(e,'end');await wait(120/this.speed());}
      // 等磁盘赶上该次提交。文件已经跳版时只核对明细，不用相近轨道推断是谁改的。
      async plan(e,g){
        const want=e.rev;
        for(let i=0;i<30&&g===this.gen&&(this.target?.revision??-1)<want;i++){
          this.h.poke?.();await wait(50);
        }
        if(g!==this.gen)return {delta:[]};
        const shown=this.h.shown(),ref=this.snaps.get(want)||this.target;
        const changes=landed(e,this.snaps.get(want-1)||null,ref,shown);
        const fresh=ch=>this.gen===g && (this.latest.get(ch.id)||0)<=want;
        for(const ch of changes)if(fresh(ch))this.latest.set(ch.id,want);
        const marks=changes.filter(fresh);
        const delta=pending(shown,marks).filter(ch=>ch.type!=='change'||ch.before);
        return {delta,ref:ref||shown,marks,fresh};
      }
      // 收工：剩下的加快演完；都演完了，和磁盘上那一版还有差的安静换上（淡入淡出），然后告诉页面可以解锁
      finish(on){this.finishing=!!on;this.later();}
      later(){clearTimeout(this.calm);this.calm=setTimeout(()=>this.settle(),60);}
      // 文件先写、现场记录后写：磁盘上新的一版可能比那一行早到。还在剪时，只有好一会儿（3 秒）没新记录、磁盘也 2 秒没变，才把差的安静换上
      async settle(){if(this.queued()||this.running.size||this.syncing||!this.target)return;const now=performance.now();
        if(!this.finishing&&(now-(this.lastPush||0)<3000||now-(this.diskAt||0)<2000)){clearTimeout(this.calm);this.calm=setTimeout(()=>this.settle(),700);return;}const shown=this.h.shown();const rest=pending(shown,diffDocs(shown,this.target));
        if(rest.length){const was=this.target,g=this.gen;this.syncing=true;try{await this.h.perform(null,null,{delta:rest,ref:was,quiet:true},this.speed(),this.cur);}finally{if(g===this.gen)this.syncing=false;}
          if(g!==this.gen)return;
          if(this.target!==was){this.later();return;}}   // 演的这一会儿磁盘上又来了新的一版：回头再判断一次，不在解锁时把新片段一下换上
        if(!this.busy())this.h.idle&&this.h.idle();}
      // 换集、换项目、解锁后：清空
      reset(){this.gen++;this.syncing=false;this.q.clear();this.running.clear();this.latest.clear();this.snaps.clear();this.target=null;this.finishing=false;this.newest=0;this.cur.clear();clearTimeout(this.calm);}
    }
    api.Stage=Stage;
  }
  root.CutStage=api;
  if(typeof module==='object'&&module.exports)module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
