// 播放器：按时间线把每一刻的画面画到一块画布上，声音从各片段的素材里放出来。
// 钟是墙上的时间（performance.now），各个素材元素跟着它走，差得多了就跳过去对齐。画面画的顺序和导出一样：画面轨按排的顺序从下往上，文字轨最后。
// 放的是 M.flatten 出来的那一份（转场、后期换段都已经换成最基本的片段），导出也是这一份，所以两边算的是同一个东西。
(function(root){
  'use strict';
  // 画面、声音元素最多留几个：每个都占着一个解码器（2160p 的 HEVC 一个几十 MB），这一刻用不到的超过这个数就放掉，原来留 24 个
  const POOL=6;
  const M=root.CutModel,T=root.CutText;
  const PRELOAD=2.5,DRIFT=0.2,START_WAIT=1200,PLAY_WAIT=900,AWAY=500;
  // 停着时 video 定位到哪：这一刻要的素材时刻再往后一点。导出取「时刻不晚于它的最后一帧」，容差 TEPS（2 微秒，按时间线算）加每份素材的 SLACK
  // （export.cjs：帧时刻按容器的时间单位取整，mkv 是半毫秒，mp4 几乎是 0）；预览照同一个规矩，停的帧才和导出一样。
  // 不往后挪时，浏览器把 currentTime 按微秒往下截断（2/30 秒存成 66666 微秒，素材第 2 帧在 66667 微秒），停在前一帧上：30 帧每秒每三帧错一帧。
  const TEPS=2e-6;
  const BLUR_K=root.CutFx?root.CutFx.BLUR_K:0.05;
  // 蒙版用片段局部坐标。每一层先单独乘透明度，不能把下方轨道一并擦掉。
  // 带羽化、转角、线性、镜面的蒙版画成一张透明度图（ar 是这一层的宽高比，转角按像素转）；没羽化的椭圆、矩形直接用裁剪路径
  const matted=m=>!!(m&&(m.feather||m.angle||m.shape==='linear'||m.shape==='mirror'));
  function matte(player,m,ar,moving){
    const key=JSON.stringify(m)+'|'+(m.angle||m.shape==='linear'||m.shape==='mirror'?ar.toFixed(4):'');
    // 留最近用过的几张：光斑一段有三团光、转场两头各一张，只留一张时每帧互相顶掉、每帧重算
    const memo=player.mattes||(player.mattes=new Map());const hit=memo.get(key);if(hit){memo.delete(key);memo.set(key,hit);return hit;}
    const n=moving?256:768,canvas=document.createElement('canvas');canvas.width=canvas.height=n;   // 蒙版在动：每帧都要重画，用小一点的图
    const g=canvas.getContext('2d'),image=g.createImageData(n,n);
    for(let y=0;y<n;y++)for(let x=0;x<n;x++)
      image.data[4*(y*n+x)+3]=255*M.maskAlpha(m,(x+.5)/n,(y+.5)/n,ar);
    g.putImageData(image,0,0);memo.set(key,canvas);if(memo.size>8)memo.delete(memo.keys().next().value);return canvas;
  }
  // 透明层的预览副本（media.cjs 的 alphaCopy）：一帧并排两半，一半是乘过透明度的颜色，一半是透明那一层。按这一层在画布上的大小取下来，合成一张带透明的图
  function joined(player,el,s,L,k){
    const w=Math.max(1,Math.min(2048,Math.round(L.w*k))),h=Math.max(1,Math.min(2048,Math.round(L.h*k))),b=L.crop;
    const pair=player.joinPair||(player.joinPair=[0,1].map(()=>document.createElement('canvas')));
    const vw=(el.videoWidth||el.displayWidth)/(s.stack==='h'?2:1),vh=(el.videoHeight||el.displayHeight)/(s.stack==='v'?2:1),fx=vw/s.w,fy=vh/s.h;   // 取下来的帧没有 videoWidth，叫 displayWidth
    const [face,cut]=pair.map((cv,i)=>{if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h;}
      const g=cv.getContext('2d',{willReadFrequently:true});g.clearRect(0,0,w,h);g.imageSmoothingQuality='high';
      g.drawImage(el,b.sx*fx+(i&&s.stack==='h'?vw:0),b.sy*fy+(i&&s.stack==='v'?vh:0),b.sw*fx,b.sh*fy,0,0,w,h);return g;});
    const image=face.getImageData(0,0,w,h),d=image.data,a=cut.getImageData(0,0,w,h).data;
    for(let i=0;i<d.length;i+=4){const v=a[i]<4?0:a[i]>251?255:a[i];d[i+3]=v;   // 编码带来的一两级误差：几乎全透明的当全透明，几乎不透明的当不透明
      if(v&&v<255){const q=255/v;d[i]*=q;d[i+1]*=q;d[i+2]*=q;}}   // 画布收的是没乘透明度的颜色，除回去
    face.putImageData(image,0,0);
    return {canvas:pair[0],crop:{sx:0,sy:0,sw:w,sh:h}};
  }
  function drawLayer(g,c,src,L,k){
    g.save();g.translate(L.cx*k,L.cy*k);if(L.rotation)g.rotate(L.rotation*Math.PI/180);g.scale(L.flipH?-1:1,L.flipV?-1:1);
    const w=L.w*k,h=L.h*k,b=L.crop;
    if(c.mask&&!matted(c.mask)){
      const m=c.mask,x=(m.x-.5)*w,y=(m.y-.5)*h;
      g.beginPath();if(m.invert)g.rect(-w/2,-h/2,w,h);
      if(m.shape==='ellipse'){g.moveTo(x+w*m.w/2,y);g.ellipse(x,y,w*m.w/2,h*m.h/2,0,0,Math.PI*2);}
      else g.rect(x-w*m.w/2,y-h*m.h/2,w*m.w,h*m.h);
      g.clip('evenodd');
    }
    if(c.solid){g.fillStyle=c.solid;g.fillRect(-w/2,-h/2,w,h);}
    else{const f=M.adjustCss(c),bl=L.blur>0?'blur('+(L.blur*BLUR_K*h).toFixed(2)+'px)':'';const fl=(f!=='none'?f:'')+(f!=='none'&&bl?' ':'')+bl;if(fl)g.filter=fl;   // 模糊：标准差按这一层画出来的高算，和导出的 gblur 一样
      g.imageSmoothingQuality='high';g.drawImage(src,b.sx,b.sy,b.sw,b.sh,-w/2,-h/2,w,h);}
    g.restore();
  }
  // 线性加深（画布没有这一种）：逐像素照导出的算式算，下面 D、这一层 L（没乘透明度的颜色）、透明度 a（含蒙版、不透明度 op）：D + a ×(max(0, D + L − 1) − D)。
  // 读不了像素（素材跨域、画布被污染）时退回「反相、相加、再反相」，不透明时一样，半透明时偏暗一点
  function linearBurn(ctx,layer,cw,ch,op){
    try{const base=ctx.getImageData(0,0,cw,ch),B=base.data,L=layer.getContext('2d').getImageData(0,0,cw,ch).data;
      for(let i=0;i<B.length;i+=4){const a=L[i+3]/255*op;if(!a)continue;
        for(let c=0;c<3;c++){const D=B[i+c];B[i+c]=Math.round(D+a*(Math.max(0,D+L[i+c]-255)-D));}}
      ctx.putImageData(base,0,0);return;}catch{}
    const flip=()=>{ctx.save();ctx.globalAlpha=1;ctx.globalCompositeOperation='difference';ctx.fillStyle='#fff';ctx.fillRect(0,0,cw,ch);ctx.restore();};
    flip();ctx.save();ctx.filter='invert(1)';ctx.globalCompositeOperation='lighter';ctx.drawImage(layer,0,0);ctx.restore();flip();}
  // 和 clipAt 共用按起点排序的轨道。预载严格取 t 之后的第一段，不加帧容差。
  function preloadClip(clips,t){
    let lo=0,hi=clips.length;
    while(lo<hi){
      const mid=(lo+hi)>>>1;
      if(clips[mid].start<=t)lo=mid+1;else hi=mid;
    }
    const next=clips[lo];
    return next&&next.start-t<PRELOAD?next:null;
  }
  class Player{
    starting=false;held=false;firstMotion=null;   // 等素材到位；第一拍起收住时钟；已经叫它放、还没走起来的那几条
    join=null;lead=0;run=0;   // 循环放时几层画面约在哪一刻碰头（meet）；几层都定好要多久；从叫它们放到真的走起来要多久（秒）
    drawn=0;slow=false;away=false;   // 上一次画是几点；离再上一次有没有隔半秒以上；中间是不是切走了窗口（lookedAway）
    constructor(canvas,o){
      this.canvas=canvas;this.ctx=canvas.getContext('2d');this.url=o.url;this.readLut=o.readLut;this.lutFolder=o.lutFolder;this.warn=o.warn;this.slack=o.slack||null;this.zero=o.zero||null;this.unproxy=o.unproxy||null;this.rescue=o.rescue||null;this.note=o.note||null;this.joint=o.joint||null;this.onTime=o.onTime||(()=>{});this.onState=o.onState||(()=>{});
      this.src=null;this.doc=null;this.posts=[];this.mediaDur=o.mediaDur||null;this.t=0;this.playing=false;this.rate=1;this.range=null;this.wall0=0;this.t0=0;this.pool=new Map();this.images=new Map();this.audio=null;this.raf=0;this.dirty=true;this.missing=new Set();this.volume=1;
      this.scrubbing=false;this.scrubSample=null;
      this.dragFrom=null;this.again=null;   // 放着的时候拖播放头：按下时在哪；松手要接着按几倍放
      this.loop=()=>{this.raf=0;if(this.released)return;this.tick();if(!this.released&&(this.playing||this.dirty||this.waiting()))this.raf=requestAnimationFrame(this.loop);};
    }
    ctxAudio(){if(!this.audio){try{this.audio=new AudioContext();this.master=this.audio.createGain();this.master.gain.value=this.volume;this.master.connect(this.audio.destination);}catch{this.audio=null;}}return this.audio;}
    // 声音这条路（AudioContext）第一次建要占主线程 450 毫秒上下：不放在打开剪辑页的路上，等第一次放、或页面空下来时再建，建好再把已经有的素材元素接上去。
    // 没接上的元素一直是停着的，不会出声；放之前 play() 一定先接好。
    route(p){
      if(p.gain||!this.audio)return;
      try{
        p.src=p.src||this.audio.createMediaElementSource(p.el);
        const gain=this.audio.createGain();gain.gain.value=0;
        gain.connect(this.master);p.src.connect(gain);
        p.gain=gain;p.el.muted=false;
      }catch{p.el.muted=true;}
    }
    warmAudio(){if(!this.ctxAudio())return;for(const p of this.pool.values())this.route(p);}
    setPosts(p){this.posts=Array.isArray(p)?p:[];if(this.src)this.setDoc(this.pendingDoc?.src||this.src,true);}
    // 成员换掉正在看的素材时，保留当前镜头到切点。时间线照常更新，只记最新一版。
    liveCut(doc){
      const t=this.time;
      for(const track of this.doc.tracks){
        if(track.kind!=='video'||track.hidden)continue;
        const c=M.clipAt(track,t);if(!c)continue;
        const next=doc.tracks.find(a=>a.id===track.id&&a.kind==='video'&&!a.hidden);
        const n=next&&M.clipAt(next,t);
        if(!n||n.media!==c.media||n.id!==c.id||n.freeze!==c.freeze||n.speed!==c.speed||
           n.start!==c.start||n.in!==c.in||n.solid!==c.solid)return c.start+c.duration;
      }
      return null;
    }
    applyPending(){if(this.pendingDoc)this.setDoc(this.pendingDoc.src);}
    setDoc(src,member=false){
      const doc=M.flatten(src,{posts:this.posts,mediaDur:this.mediaDur});
      const until=member&&this.playing&&this.rate>0?this.liveCut(doc):null;
      if(until!=null){this.pendingDoc={src,until};return;}
      this.pendingDoc=null;this.scrubSample=null;this.src=src;this.doc=doc;
      if(this.firstMotion){this.firstMotion=null;this.wall0=performance.now();}
      // 每次展开都会得到新轨道。把仍在用的元素接回去，否则成员只改字幕也会让下一次切镜头重建解码器。
      const gone=new Map(this.pool);
      for(const t of doc.tracks)for(const c of t.clips){
        const p=gone.get(c.id);
        if(!p||p.kind!==t.kind||p.media!==c.media)continue;
        p.track=t;p.start=c.start;p.until=c.start+c.duration;gone.delete(c.id);
      }
      for(const [id,p] of gone)this.drop(id,p);
      this.duration=M.duration(doc);
      if(this.range&&this.range.end>this.duration)this.pause();
      if(this.t>this.duration)this.t=this.duration;this.kick();}
    // 新副本转好时让正在播的原片继续。副本读不了时则要立即换回原片。
    swap(media,ready=false){
      this.missing.delete(media);
      for(const [id,p] of this.pool)if(p.media===media&&p.kind==='video'){
        if(ready&&this.playing)p.swapOnPause=true;
        else{this.drop(id,p);this.kick();}
      }
    }
    // 离开剪辑页：画面、声音元素都放掉（每个都占着一个解码器），回来时按需重建
    release(){this.released=true;this.scrubbing=false;this.scrubSample=this.dragFrom=null;this.pause();if(this.raf)cancelAnimationFrame(this.raf);this.raf=0;for(const [id,p] of this.pool)this.drop(id,p);}
    resume(){if(this.released){this.released=false;this.kick();}}
    drop(id,p){p.dropped=true;try{p.el.pause();p.el.removeAttribute('src');p.el.load();}catch{}try{p.gain&&p.gain.disconnect();p.src&&p.src.disconnect();}catch{}this.pool.delete(id);}
    kick(){if(this.released)return;this.dirty=true;if(!this.raf)this.raf=requestAnimationFrame(this.loop);}
    waiting(){for(const p of this.pool.values())if(p.seeking)return true;return false;}
    get time(){
      if(!this.playing)return this.t;
      const {start,end,loop}=this.range||{start:0,end:this.duration};
      const t=this.held||this.firstMotion?this.t0:this.t0+(performance.now()-this.wall0)*this.rate/1000;
      if(loop&&(t>=end||t<start))return start+((t-start)%(end-start)+(end-start))%(end-start);
      return Math.min(end,Math.max(start,t));
    }
    // 按播放、跳转时，第一拍先收住时钟（held）。画面和可听的声音都到达落点，再从这一刻一起走。
    // 放着的途中有谁落后，只拉它自己（catchUp），不收时钟，也不停别的。循环回头也这样，声音不等画面（tick 里的 wrapped）；
    // 声音只在画面素材自己身上的，画面没定好它也出不了声，才照跳转那样收住时钟。
    // 循环的那一段叠了几层画面时，不各拉各的，几层约好一起走（meet），不然盖的那层会错开。
    anchor(t){
      this.firstMotion=null;this.join=null;this.held=false;this.t0=t;this.wall0=performance.now();
      // 图片、文字和空段没有待定位的媒体，直接按下播放的时刻计时。
      this.starting=this.rate>0&&this.doc.tracks.some(track=>{
        if(track.kind==='text')return false;
        const c=M.clipAt(track,t);
        return c&&!c.hidden&&this.needed(c,track)&&(track.kind!=='video'||!this.isImage(c));
      });
      if(this.rate>0)for(const p of this.pool.values())if(!p.el.paused)p.el.pause();
    }
    needed(c,track){
      return track.kind==='video'&&!track.hidden||!track.muted&&!c.freeze&&(c.volume!==0||c.keys?.volume);
    }
    cue(p,c,t,track){
      if(p.error||!this.needed(c,track))return true;
      const el=p.el;if(el.readyState===0)return false;
      const want=M.sourceTime(c,t),goal=this.spot(p,c,want);
      // 拖动、换速或换片时，只有最后的目标有效。暂停时已经定过的帧不再定一次。
      if((p.aimed==null||Math.abs(p.aimed-goal)>1e-7)&&
         Math.abs(el.currentTime-goal)>1e-6&&!(want===0&&el.currentTime===0&&goal<=TEPS)){
        this.go(p,goal);p.aimed=goal;
      }
      return !p.seeking&&!el.seeking&&!(el.readyState<2);
    }
    // play() 已交给浏览器时，素材时钟不一定已经走了。画面要等每一条都动了；只有声音时有一条动了就走，慢的自己跟上来。
    // 都动了，回最慢的那条走了几毫秒（一直没有动的回 Infinity）；还在等，回 null
    moved(list,since){
      const now=performance.now(),sound=list[0]?.[0].kind==='audio';
      let elapsed=Infinity,waiting=false;
      for(const [p,at] of list){
        const el=p.el;
        if(p.error||el.ended||el.paused)continue;
        const delta=(el.currentTime-at)*1000/el.playbackRate;
        if(el.seeking||el.readyState<2||!(delta>0))waiting=true;
        else elapsed=Math.min(elapsed,delta);
      }
      if(waiting&&!(sound&&elapsed!==Infinity)&&now-since<PLAY_WAIT){
        // 先走的那一轨先停在起点附近。后一轨一动就一起继续，不能把已经在起播的慢轨再打断。
        if(elapsed!==Infinity)for(const [p,at] of list){
          const el=p.el;
          if(!el.paused&&!el.seeking&&el.readyState>=2&&el.currentTime>at)el.pause();
        }
        return null;
      }
      return elapsed;
    }
    ran(since,elapsed){if(elapsed!==Infinity&&!this.away)this.run=(performance.now()-since-elapsed)/1000;}
    waitForMotion(){
      const elapsed=this.moved(this.firstMotion,this.wall0),now=performance.now();
      if(elapsed==null)return true;
      this.firstMotion=null;this.ran(this.wall0,elapsed);
      // 以实际走过的时间为准。一直不动的素材超时后不再拦住其余轨道。
      // 声音这时才开始放：最多算走了 40 毫秒，不然它要往前跳，开头少半个字
      this.wall0=elapsed===Infinity?now:Math.max(this.wall0,now-Math.min(elapsed,40));
      return false;
    }
    play(rate=1,range=null){
      this.applyPending();
      if(!this.doc||!this.duration||![1,2,4,-1,-2,-4].includes(rate))return;
      if(range&&!(range.start>=0&&range.start<range.end&&range.end<=this.duration))return;
      if(this.playing)this.pause();
      this.scrubbing=false;this.scrubSample=null;this.dragFrom=null;this.again=null;
      this.warnedAudio=false;this.range=range;this.rate=rate;this.lastFrame=null;this.lead=this.run=0;this.drawn=performance.now();this.slow=false;
      const {start,end}=range||{start:0,end:this.duration};
      if(range||this.t>=end||this.t<=start)this.t=rate>0?start:Math.max(start,end-1/this.doc.canvas.fps);
      if(rate>0){const a=this.ctxAudio();if(a&&a.state==='suspended')a.resume();for(const p of this.pool.values())this.route(p);}
      this.playing=true;this.anchor(this.t);this.onState(true);this.kick();
    }
    shuttle(dir){
      const same=this.playing&&Math.sign(this.rate)===dir;
      this.play(dir*(same?Math.min(4,Math.abs(this.rate)*2):1));
    }
    pause(){
      this.again=null;
      if(!this.playing)return;
      this.t=this.time;this.playing=false;this.starting=false;this.held=false;this.firstMotion=null;this.join=null;this.range=null;this.rate=1;
      for(const [id,p] of this.pool)if(p.swapOnPause)this.drop(id,p);else p.el.pause();
      this.applyPending();this.onState(false);this.kick();
    }
    toggle(){this.playing?this.pause():this.play();}
    seek(t,drag=false){
      this.applyPending();
      t=Math.max(0,Math.min(this.duration||0,t));if(this.range)this.pause();
      if(this.playing){
        // 按住刻度尺真的拖起来了：停下来跟手（每挪一下都从头起播的话，上一次定位总被打断，画面整段停着），松手接着放
        if(drag&&this.dragFrom!=null&&t!==this.dragFrom){const rate=this.rate;this.pause();this.again=rate;}
        else this.anchor(t);
      }
      this.dragFrom=drag?this.dragFrom??t:null;
      this.scrubbing=drag&&!this.playing;
      if(!this.scrubbing)this.scrubSample=null;
      this.t=t;this.kick();this.onTime(t);
    }
    endScrub(){
      const rate=this.again;this.again=this.dragFrom=null;
      if(this.scrubbing){this.scrubbing=false;this.scrubSample=null;this.kick();}
      // 拖到头的就停在那里，不从另一头重放
      if(rate&&(rate>0?this.t<this.duration-M.EPS:this.t>0))this.play(rate);
    }
    setVolume(v){this.volume=v;if(this.master)this.master.gain.value=v;}
    // 某个片段的素材元素：没有就建一个（静音的画面片段也走声音这条路，音量是 0）
    elFor(c,kind,track,t,at){let p=this.pool.get(c.id);
      if(p&&p.media!==c.media){this.drop(c.id,p);p=null;}
      // 只复用同轨、同地址、已暂停的视频。保留当前片段和预载范围内的元素。
      if(p&&p.track===track)return p;
      if(p){p.track=track;p.start=c.start;p.until=c.start+c.duration;return p;}
      const url=this.url(c.media,kind);
      if(track&&kind==='video'&&this.rate>0){
        for(const [id,old] of this.pool){
          if(old.track!==track||(!this.scrubbing&&old.until>t&&old.start-t<PRELOAD)||old.media!==c.media||old.kind!==kind||old.url!==url||
             !old.ready||old.error||old.seeking||!old.el.paused||old.el.seeking||old.el.ended||old.el.readyState<2)continue;
          const lead=this.wrapped&&at==null;   // 循环回头的这一段要往前让一点，留给 sync 去定
          if(at==null)at=M.sourceTime(c,t);
          const goal=this.spot(old,c,at);   // 直接定到要的那一帧（和 sync 一样），不先定到前一帧再定一次
          if(!lead&&old.el.currentTime!==goal)this.put(old,goal);
          old.reverseReady=false;old.aimed=this.playing?null:goal;
          this.pool.delete(id);
          this.pool.set(c.id,old);
          p=old;
          break;
        }
      }
      if(!p){const el=document.createElement(kind==='audio'?'audio':'video');el.crossOrigin='anonymous';el.preload='auto';el.playsInline=true;el.muted=true;el.preservesPitch=true;
        el.src=url;p={el,url,media:c.media,kind,seeking:false,ready:false,joint:kind==='video'&&this.joint?this.joint(c.media):null};
        el.addEventListener('seeked',()=>{const now=performance.now(),gone=this.playing&&!this.slow&&now-this.drawn>AWAY;if(p.asked&&!gone){p.took=now-p.asked;if(kind==='video')this.lead=Math.max(this.lead,p.took/1000);}p.asked=0;});   // 这次定位用了多久，catchUp、meet 用
        // 有声音、画面解不了的（透明层带着声音）浏览器不报错，画面宽是 0
        el.addEventListener('loadeddata',()=>{if(p.dropped)return;p.ready=true;if(kind==='video'&&!el.videoWidth&&this.rescue)this.rescue(c.media);this.kick();});
        el.addEventListener('seeked',()=>{if(p.dropped)return;p.seeking=false;p.reverseReady=this.playing&&this.rate<0;this.kick();});
        el.addEventListener('error',()=>{if(p.dropped)return;if(this.unproxy&&String(el.src).startsWith('creator-cut://p/')){this.unproxy(c.media);return;}p.error=true;p.seeking=false;this.missing.add(c.media);if(kind==='video'&&this.rescue)this.rescue(c.media);this.kick();});   // 小份副本读不了：换回原片，不算素材丢了
        this.pool.set(c.id,p);this.route(p);}
      p.track=track;p.start=c.start;p.until=c.start+c.duration;return p;}
    refreshImages(changed){
      let redraw=false;
      for(const rel of this.images.keys())if(changed.has(rel.toLowerCase())){
        this.images.delete(rel);this.missing.delete(rel);redraw=true;
      }
      if(redraw)this.kick();
    }
    imageFor(media){
      this.frameImages?.add(media);
      let im=this.images.get(media);
      if(im)this.images.delete(media);
      else{
        im=new Image();im.crossOrigin='anonymous';
        im.onload=()=>{if(this.images.get(media)===im)this.kick();};
        im.onerror=()=>{if(this.images.get(media)===im){this.missing.add(media);this.kick();}};
        im.src=this.url(media);
      }
      this.images.set(media,im);
      if(!this.frameImages)this.trimImages();
      return im;
    }
    trimImages(){
      if(this.images.size>POOL)for(const rel of this.images.keys()){
        if(this.images.size<=POOL)break;
        if(!this.frameImages?.has(rel)){this.images.delete(rel);this.missing.delete(rel);}
      }
    }
    isImage(c){if(c.solid||c.adjust)return true;const m=this.doc.media[c.media];return c.freeze&&m&&m.kind==='image'||/\.(jpe?g|png|gif|webp|bmp|avif|jfif)$/i.test(c.media);}
    // 停着时要 video 定位到的时刻（素材的秒）：和导出同一个「不晚于」的余量
    // 2 微秒按素材的秒算、至少 2 微秒：慢放（0.1 倍）时 TEPS×变速 只有 0.2 微秒，盖不住浏览器的微秒截断。导出 export.cjs 同一个算法
    aim(c,want){const s=this.slack?+this.slack(c.media)||0:0;return want+TEPS*Math.max(1,c.freeze?1:(c.speed||1))+(s>0?s:0);}
    // 素材元素放到素材的 want 秒，该给它哪个时刻：画面不管停着还是放着都带余量，声音照原样。入点、接缝的秒数只留六位小数，常比那一帧的时刻小不到一微秒，
    // 不带余量浏览器给的是前一帧：剪掉的、打码盖住的那一帧就在接缝上闪出来
    spot(p,c,want){return Math.max(0,(p.kind==='audio'?want:this.aim(c,want))+this.lag(p));}
    // 素材的秒从文件开头数；开头早于 0 的（带声音的 mkv 常早二十来毫秒），浏览器的 currentTime 却从 0 数起，早的那一截它不放。
    // 这里给出要加上的差（负数），不加的话原片整段早放二十来毫秒，打码开头那一帧就露出来。换上的副本从 0 起，不用加
    lag(p){const z=this.zero&&!String(p.url).startsWith('creator-cut://p/')?+this.zero(p.media)||0:0;return z<0?z:0;}
    // 已经停在差不多的地方，不用再跳：差不到 50 毫秒，而且没落在这一段入点以前（前面是剪掉的）。刚跳过这一处还是没到的（素材到头了）不来回跳
    near(p,c,goal){const at=p.el.currentTime;return Math.abs(at-goal)<=0.05&&(p.kind==='audio'||c.in<1e-6||at>=this.spot(p,c,c.in)-1e-6||p.gave===goal);}
    // 还没读进来的素材定到 0 秒，浏览器不会再报「定位好了」，不能记成正在定位
    put(p,goal){const el=p.el;el.currentTime=goal;p.seeking=goal>0||el.readyState!==0;}
    go(p,goal){p.gave=goal;p.asked=p.el.readyState>0?performance.now():0;this.put(p,goal);p.from=p.el.currentTime;}
    // 放着的途中落后了：只把这一条定到「定位完那时该到的地方」。上一次定位用了多久就往前让多久，不然定完又落后，一直追。
    // 还没走起来的不知道几时会走，定位又快的就不往前让，勤着换画面。这一段剩下的不够它定位，就不追了，等下一段
    catchUp(p,c,want,speed){const took=(p.took||0)/1000,to=want+(took>DRIFT||p.el.currentTime>p.from+1e-3?took*speed:0);if(to<c.in+c.duration*c.speed-.05)this.go(p,this.spot(p,c,to));else if(this.wrapped)this.go(p,this.spot(p,c,want));}
    // 这一刻声音轨上有没有听得见的旁白、音乐
    voiced(t){return this.doc.tracks.some(track=>{const c=track.kind==='audio'&&M.clipAt(track,t);return c&&!c.hidden&&this.needed(c,track);});}
    // 循环的这一段里叠了几层看得见的视频（图片、文字、调节不用定位，不算）
    layered(){
      const r=this.range;if(!r?.loop||this.rate<0)return false;
      return this.doc.tracks.filter(track=>track.kind==='video'&&!track.hidden&&track.clips.some(c=>!c.hidden&&!this.isImage(c)&&c.start<r.end&&c.start+c.duration>r.start)).length>1;
    }
    // 窗口最小化、被别的窗口整个盖住时不画，电脑睡过去也一样。两次画面之间隔了半秒以上，中间那段不是定位用掉的，不能算进用时：
    // 算进去的话，离开一分钟，回来画面就先停一分钟。连着两次都隔这么久的，是电脑真的慢，照常算，不然每次都重约，画面永远不出来
    lookedAway(){
      const now=performance.now(),slow=now-this.drawn>AWAY;
      this.away=slow&&!this.slow;this.slow=slow;this.drawn=now;
      if(this.away)for(const p of this.pool.values())p.asked=0;
    }
    // 几层画面约在同一个时刻碰头：照最近几次里最慢的定位往前让，先到的停着等，到齐了一起走。声音不等它们。
    // at 是约在时间线的哪一刻，due 是那一刻落在墙上时间的几点。离这一圈结尾太近的，约在下一圈开头再过一点（早到一两拍也还在那一圈里）
    meet(t){
      const {start,end}=this.range,len=end-start,edge=Math.min(DRIFT*this.rate,len/4),ahead=this.lead+this.run,now=performance.now();
      const at=(t-start+ahead*this.rate)%len,wait=at<edge/2?edge/2-at:len-at<edge?len-at+edge/2:0;
      return {at:start+(at+wait)%len,due:now+(ahead+wait/this.rate)*1000,since:now,took:null,moving:null};
    }
    // 没到齐就留着上一张，不只画底下那层
    gather(pics,t){
      const j=this.join;if(j.moving)return;
      let ready=true;
      for(const [p,c,track] of pics){
        if(!p.el.paused)p.el.pause();if(p.gain)p.gain.gain.value=0;
        if(!this.cue(p,c,j.at,track))ready=false;
      }
      if(!ready)return;
      const now=performance.now(),late=now-j.due+this.run*1000;
      if(j.took==null){j.took=now-j.since;this.lead=Math.max(j.took/1000,this.lead*.8);}
      if(late<0)return;
      if(late>DRIFT*750){this.join=this.meet(t);return;}   // 这次比哪次都慢，来晚了：照这次的重约。晚得不多就一起走，还在 DRIFT 以内
      j.moving=[];j.since=now;
      for(const [p,c,track] of pics){
        if(this.spent(p,c,j.at))continue;
        this.sync(p,c,j.at,track);
        if(!p.error&&!c.freeze&&!p.el.paused)j.moving.push([p,p.el.currentTime]);
      }
    }
    // 叫它们放了以后，先动的停着等最慢的；都动了就照常往下放
    underway(){
      const j=this.join,ms=j?.moving&&this.moved(j.moving,j.since);if(ms==null)return;
      if(j.took!=null)this.ran(j.since,ms);   // 剪口上起步的可能还在定位，不拿它当起步要多久
      for(const [p] of j.moving)if(p.el.paused&&!p.el.ended){const pr=p.el.play();if(pr&&pr.catch)pr.catch(()=>{});}
      this.join=null;this.holdSince=0;
    }
    // 素材比片段短，这一刻已经放完了：没有东西可等
    spent(p,c,t){return M.sourceTime(c,t)>=p.el.duration-.05;}
    // 把 <video> 手里这一帧连同它自己的时刻一起取下来，画的就是这一张。电脑一卡，currentTime 和真正给出来的画面对不上：钟还没走到打码的开头，
    // 画面已经冲进去好几帧。所以认画面自己的时刻，不认 currentTime。拿不到回 null；没有 VideoFrame 的环境回 undefined，照旧画元素
    grab(p){if(!root.VideoFrame)return undefined;if(p.el.readyState<2)return null;try{return new root.VideoFrame(p.el);}catch{return null;}}
    // 这一帧是不是到了这一段的出点以后：那是剪掉的，或者该换成打好码的那一份了，不画。定格的停在入点，没有放过头这回事：
    // 定好位拿到的就是那一帧（素材第一帧来得比入点晚的，给的是第一帧），还在定位的才看它是不是入点以后的旧画面
    beyond(p,c,f){const s=this.slack?+this.slack(c.media)||0:0,at=f.timestamp/1e6-this.lag(p);return c.freeze?p.seeking&&at>c.in+TEPS+s:at>=c.in+c.duration*c.speed-TEPS-s;}
    astray(p,c,f){if(p.kind==='audio')return false;if(f&&this.beyond(p,c,f))return true;
      if(!this.playing||this.rate<0||c.freeze)return false;const at=p.el.currentTime-this.lag(p);return at<c.in-1e-6||!f&&at>=c.in+c.duration*c.speed-2e-6;}
    // 还在定位、手里是旧的那一帧：它明明白白落在这一段里才算能画
    inside(p,c,f){return !!f&&!this.beyond(p,c,f)&&f.timestamp/1e6-this.lag(p)>=c.in-1e-6;}
    // 让素材元素对上时间 t：放着的跟着放，停着的跳到那一帧
    sync(p,c,t,track){const want=M.sourceTime(c,t);const el=p.el;
      if(!p.gain&&this.playing&&this.rate>0&&!this.warnedAudio){
        this.warnedAudio=true;this.warn?.('预览声音设备连接失败，暂时静音播放。');
      }
      if(p.gain)p.gain.gain.value=track.muted?0:Math.max(0,M.gainAt(c,t));
      if(p.error)return;
      // 倒着找画面时逐帧定位，等这一帧画出来再发下一次定位。音轨等正放再跟上。
      if(this.playing&&this.rate<0){
        if(!el.paused)el.pause();
        if(p.kind==='audio'||p.reverseReady)return;
      }
      const lag=this.lag(p),late=p.lag!=null&&p.lag!==lag;p.lag=lag;   // 放着的时候才问到开头差多少：重新对一次
      const speed=c.freeze?1:Math.min(16,Math.max(.0625,c.speed*(this.rate>0?this.rate:1)));
      if(el.playbackRate!==speed)el.playbackRate=speed;
      const keep=c.keep_pitch!==false;if(el.preservesPitch!==keep)el.preservesPitch=keep;   // 变速时变调（keep_pitch=false）和导出一样
      if(this.playing&&this.rate>0&&!c.freeze){p.aimed=null;if(el.paused){if(want+lag<-1e-6&&el.currentTime<1e-6)return;const goal=this.spot(p,c,want);
          // 几层一起循环时，素材先放完的那层停在最后一帧。再叫它放，浏览器会从头放起，几层就一直等它
          if(p.kind==='video'&&this.spent(p,c,t)&&this.layered()){if(!p.seeking&&el.currentTime<el.duration-.05)this.go(p,goal);return;}
          if(!this.near(p,c,goal)){if(this.wrapped&&p.kind!=='audio')this.catchUp(p,c,want,speed);else this.go(p,goal);}p.from=el.currentTime;const pr=el.play();if(pr&&pr.catch)pr.catch(()=>{});}
        // 倍速下把素材秒换回实际等待时间。不用新定位打断还没完成的定位。
        // 循环回头：声音从头念起，不往前让；画面让出定位要用的时间，定完就跟声音对上
        else if(late||this.wrapped&&p.kind==='audio')this.go(p,this.spot(p,c,want));
        else if(!p.seeking&&!el.seeking&&Math.abs(el.currentTime-lag-want)>(this.wrapped?.01:DRIFT*Math.max(1,speed))){
          if(p.kind==='video'&&!track.hidden&&!this.spent(p,c,t)&&this.voiced(t)&&this.layered())this.join=this.meet(t);else this.catchUp(p,c,want,speed);}}
      // 停着：要的时刻一变就重新定位（原来只在差 10 毫秒以上才定位，120 帧每秒逐帧走一步不到 10 毫秒，预览不动）；
      // 时刻没变就不再定位（定在素材结尾外、浏览器夹回结尾时不会一直重定位）。放过、预载、换片段时 aimed 清掉，回来再定一次
      else{if(!el.paused)el.pause();const goal=this.spot(p,c,want);   // 声音没有帧，不用问余量
        if(!p.seeking&&(p.aimed==null||Math.abs(p.aimed-goal)>1e-7)){p.aimed=goal;this.put(p,goal);}}}
    // 片尾是最后一帧之后的剪点。画面取最后一帧，时间码、剪点和粘贴仍取完整时长。
    displayTime(t){
      if(!this.duration||t<this.duration-M.EPS)return t;
      const fps=this.doc.canvas.fps;
      return Math.max(0,Math.ceil((this.duration-M.EPS)*fps)-1)/fps;
    }
    tick(){
      if(this.pendingDoc&&(this.time>=this.pendingDoc.until-M.EPS||this.time<this.lastFrame))this.applyPending();
      if(!this.doc)return;if(this.starting)this.held=true;
      if(this.playing)this.lookedAway();
      this.underway();
      const still=this.firstMotion&&this.waitForMotion(),cursor=this.time;
      const t=this.displayTime(cursor);
      if(still)return this.show(t,cursor);
      if(this.playing&&!this.range?.loop&&(this.rate>0?cursor>=(this.range?.end??this.duration):cursor<=(this.range?.start??0)))this.pause();
      this.wrapped=!!this.range?.loop&&this.rate>0&&this.lastFrame!=null&&t<this.lastFrame;
      if(this.wrapped&&!this.voiced(t)){this.wrapped=false;this.anchor(t);this.held=this.starting;}
      // 上一圈约的还在等，或者正好约在这一圈开头的，不重约：定位比一圈还长时，每圈重来就永远到不了
      else if(this.wrapped&&!(this.join&&(!this.join.moving||performance.now()<this.join.due+DRIFT*500)))this.join=this.layered()?this.meet(t):null;
      if(this.away&&this.join)this.join=this.meet(t);   // 切走以前约的不算数，从这一刻重约
      this.lastFrame=t;
      // 拖动时指针先走。定位完成后先画出这一帧，再按最新位置发下一次定位（拖过了片段边也一样，不然快拖时每次定位都被打断）。
      // 多轨和字幕都取同一个时间。松手后只等最终位置，跳过尚未完成的中间画面。
      if(this.scrubSample!=null&&this.scrubSample!==t){
        this.dirty=false;this.draw(this.scrubSample);
        if(this.dirty)return;
        this.scrubSample=null;
      }
      const used=new Set(),start=this.starting?[]:null,join=this.join,pics=[],fresh=[];
      let ready=true;
      for(const track of this.doc.tracks){if(track.kind==='text')continue;
        const meets=join&&track.kind==='video'&&!track.hidden,at=meets?join.at:t;   // 约好碰头的几层画面到那一刻去等，声音照旧跟着这一刻走
        const c=M.clipAt(track,at);
        if(c&&!c.hidden&&!(track.kind==='video'&&this.isImage(c))){if(!(track.hidden&&track.kind==='video'&&c.volume===0&&!(c.keys&&c.keys.volume))){const p=this.elFor(c,track.kind,track,at,meets?M.sourceTime(c,at):null);used.add(c.id);
          if(meets)pics.push([p,c,track]);
          else if(start){start.push([p,c,track]);if(!this.cue(p,c,t,track))ready=false;}
          else if(!this.starting){
            const idle=p.el.paused;this.sync(p,c,t,track);
            if(idle&&!p.el.paused&&p.kind==='video'&&!track.hidden)fresh.push([p,p.el.currentTime]);}}}
        // 下一个片段提前建好、跳到入点，切过去时不卡
        const next=this.scrubbing?null:preloadClip(track.clips,at);   // 拖着的时候落点一直在变，预载只会抢解码
        if(next&&!next.hidden&&!(track.kind==='video'&&this.isImage(next))){const p=this.elFor(next,track.kind,track,at,next.in);used.add(next.id);if(!p.el.paused)p.el.pause();if(p.gain)p.gain.gain.value=0;
          const goal=this.spot(p,next,next.in);   // 预载就定到入点那一帧，切过去不用再定一次
          if(!p.seeking&&!this.near(p,next,goal)){this.go(p,goal);p.aimed=this.playing||p.kind==='audio'?null:goal;}}}
      for(const [id,p] of this.pool)if(!used.has(id)){if(!p.el.paused)p.el.pause();if(p.gain)p.gain.gain.value=0;}
      // 不用的元素留着太多会占内存：只留最近用过的 POOL 个
      if(this.pool.size>POOL)for(const [id,p] of this.pool){if(this.pool.size<=POOL)break;if(!used.has(id))this.drop(id,p);}
      // 循环里碰到剪口，几层一起换片：也等都动了再一起往下走
      if(fresh.length>1&&!this.join&&this.voiced(t)&&this.layered()){const now=performance.now();this.join={at:t,due:now,since:now,took:null,moving:fresh};}
      else if(join)this.gather(pics,t);
      if(join||this.join){this.dirty=true;return this.onTime(cursor);}
      if(start){
        // 不等预载和隐藏静音层，坏素材也不能把余下的片子堵住。
        const now=performance.now();
        if(!ready&&now-this.wall0<START_WAIT)return this.show(t,cursor);
        this.starting=this.held=false;this.t0=t;this.wall0=now;
        const moving=[],led=([p,c,track])=>!p.error&&!c.freeze&&this.needed(c,track);
        const picture=start.some(x=>x[0].kind==='video'&&led(x));
        for(const x of start){
          const [p,c,track]=x;
          if(picture&&p.kind==='audio')continue;   // 等画面动了再放声音：先放再停，会漏出半个字
          this.sync(p,c,t,track);
          if(led(x)&&!p.el.paused)moving.push([p,p.el.currentTime]);
        }
        if(moving.length)this.firstMotion=moving;
      }else if(this.starting)return this.show(t,cursor);
      this.dirty=false;this.draw(t);
      this.scrubSample=this.scrubbing&&this.dirty?t:null;
      if(!this.dirty&&this.rate<0)for(const p of this.pool.values())p.reverseReady=false;
      this.onTime(cursor);
    }
    // 时钟收着的时候：画面到了就先画上，没到就留着上一张，记着还没画到这一刻
    show(t,cursor){this.dirty=this.late(t);if(!this.dirty)this.draw(t);this.onTime(cursor);}
    // 画 t 这一刻：画布像素大小由外面定，按比例缩放时间线画布的坐标
    // 正在跳到新位置、还没拿到那一帧的素材：预览先留着上一帧不重画（剪映也是这样）。
    // got 给了就把每层这一刻取下来的帧放进去：{f 那一帧, no 不能画}，查的和画的是同一张。用完要 letGo
    late(t,got){let wait=false;this.unsure=false;for(const track of this.doc.tracks){if(track.kind!=='video'||track.hidden)continue;const c=M.clipAt(track,t);if(!c||c.hidden||this.isImage(c))continue;
        const p=this.pool.get(c.id);if(!p){if(got)got.set(c.id,{f:null,no:true});continue;}if(p.error)continue;
        const f=this.grab(p),blank=f===null&&(p.el.readyState<2||p.el.videoWidth>0),slow=p.seeking||p.el.readyState<2||blank||this.astray(p,c,f),no=slow&&!this.inside(p,c,f)&&(f!==undefined||p.el.readyState<2||this.astray(p,c));
        if(slow)wait=true;if(no)this.unsure=true;
        if(got)got.set(c.id,{f,no});else if(f)f.close();}
      return wait;}
    letGo(got){for(const x of got.values())if(x.f)x.f.close();got.clear();}
    // 要不要接着留上一帧。手里那一帧属于这一段的，最多留 1 秒；不属于的（剪掉的、该打码的）多等一会儿，到 5 秒还没好，那一层和它下面的就空着，也不拿出来画。
    // 等了多久按画的次数逐次累加，一次最多算 0.1 秒：整个软件被卡住几秒，醒来不能当成已经等过了
    holding(t,got){const now=performance.now();if(!this.late(t,got)){this.holdSince=0;return false;}if(!this.holdSince){this.holdSince=now;this.waited=0;}else this.waited+=Math.min(100,now-this.heldAt);this.heldAt=now;return this.waited<(this.unsure?5000:1000);}
    // 预览是不是已经画好 t 这一刻（素材都到位了），验收用
    settled(){if(!this.doc)return false;if(this.playing)return true;return !this.holding(this.displayTime(this.t))&&!this.dirty;}
    draw(t,ctx,size){
      if(this.luts)for(const e of this.luts.values())e.visible=false;
      const got=new Map();
      try{if(ctx)this.late(t,got);else if(this.holding(t,got)){this.dirty=true;return;}
        this.paint(t,ctx,size,got);}finally{this.letGo(got);}
    }
    paint(t,ctx,size,got){
      ctx=ctx||this.ctx;const W=this.doc.canvas.width,H=this.doc.canvas.height;const cw=size?size.w:this.canvas.width,ch=size?size.h:this.canvas.height,k=cw/W;
      ctx.save();ctx.fillStyle=this.doc.canvas.background||'#000';ctx.fillRect(0,0,cw,ch);
      this.frameImages=this.frameSet||(this.frameSet=new Set());this.frameImages.clear();
      // 有一层还没有能画的：它盖着的那几层也不画，不然底下的原画面就露出来了
      let floor=-1;this.doc.tracks.forEach((track,i)=>{if(track.kind!=='video'||track.hidden)return;const c=M.clipAt(track,t);if(c&&!c.hidden&&got.get(c.id)?.no)floor=i;});
      if(this.doc.canvas.fill&&floor<0)this.drawFill(ctx,t,W,H,k,got);
      let say=null,shown=false;   // say：有一段没画面、该说一声；别的画面轨画出东西了就只留片段上的角标，不盖住它
      for(const [i,track] of this.doc.tracks.entries()){if(track.kind!=='video'||track.hidden)continue;const c=M.clipAt(track,t);if(!c||c.hidden)continue;
        if(i<=floor){if(got.get(c.id)?.no&&!say&&ctx===this.ctx&&this.note)say=this.note(c.media);continue;}
        if(c.adjust){if(root.CutGrade)root.CutGrade.adjustCanvas(this,c,ctx,cw,ch,t,this.doc.canvas.fps,M.interp);continue;}   // 调节片段：调它下面已经画好的
        let src=null,joint=null,mw=0,mh=0;
        if(c.solid){mw=W;mh=H;}
        else if(this.isImage(c)){const im=this.imageFor(c.media);if(im.complete&&im.naturalWidth){src=im;mw=im.naturalWidth;mh=im.naturalHeight;}}
        else{const p=this.pool.get(c.id);if(p&&p.el.readyState>=2&&p.el.videoWidth){src=got.get(c.id)?.f||p.el;joint=p.joint;mw=joint?joint.w:p.el.videoWidth;mh=joint?joint.h:p.el.videoHeight;}}
        if(!src&&!c.solid){if(!say&&ctx===this.ctx&&this.note)say=this.note(c.media);continue;}let L=M.layout(c,mw,mh,W,H,t);if(!(L.opacity>0))continue;
        if(joint){const j=joined(this,src,joint,L,k);src=j.canvas;L={...L,crop:j.crop};}
        const d=M.maskKeyed(c)?{...c,mask:M.maskAt(c,t)}:c;   // 蒙版打了关键帧：按这一刻的蒙版画
        const gv=root.CutGrade&&!c.solid&&root.CutGrade.view(this,c,src,L,k,t,this.doc.canvas.fps,M.interp);if(gv){src=gv.canvas;L={...L,crop:gv.crop};}   // 调色（grade.js）
        if(!c.solid){const bv=M.valueAt(c,'blur',t);if(bv>0)L={...L,blur:bv};}
        ctx.save();ctx.globalAlpha=L.opacity;
        if(d.blend&&d.blend!=='linear_burn')ctx.globalCompositeOperation=d.blend.replace('_','-');
        if(matted(d.mask)||d.blend==='linear_burn'){
          const layer=this.maskLayer||(this.maskLayer=document.createElement('canvas'));
          if(layer.width!==cw||layer.height!==ch){layer.width=cw;layer.height=ch;}
          const g=layer.getContext('2d');g.clearRect(0,0,cw,ch);
          drawLayer(g,d,src,L,k);
          if(matted(d.mask)){g.save();g.translate(L.cx*k,L.cy*k);if(L.rotation)g.rotate(L.rotation*Math.PI/180);g.scale(L.flipH?-1:1,L.flipV?-1:1);
          g.globalCompositeOperation='destination-in';
          g.drawImage(matte(this,d.mask,L.w/L.h,d!==c),-L.w*k/2,-L.h*k/2,L.w*k,L.h*k);g.restore();}
          if(d.blend==='linear_burn')linearBurn(ctx,layer,cw,ch,L.opacity);else ctx.drawImage(layer,0,0);
        }else drawLayer(ctx,d,src,L,k);
        ctx.restore();if(src)shown=true;}
      this.trimImages();this.frameImages=null;
      if(say&&!shown)this.tell(ctx,say,cw,ch);
      for(const track of this.doc.tracks){if(track.kind!=='text'||track.hidden)continue;const c=M.clipAt(track,t);if(c)T.draw(ctx,c,W,H,k,t);}
      ctx.restore();
    }
    // 背景填充（和导出 export.cjs 的 fillLayers 同一套）：image 一张图铺满；blur 是主轨这一刻那段画面放大铺满（多放 8%）再模糊，半径 amount × 画布高
    // 这一段暂时没有画面：说清在做什么，不只给一块黑
    tell(g,say,w,h){const size=Math.max(12,Math.round(Math.min(w,h)*.045));g.save();g.fillStyle='#1b1d22';g.fillRect(0,0,w,h);g.fillStyle='#d5d8de';g.font=size+'px "Microsoft YaHei","PingFang SC",sans-serif';g.textAlign='center';g.textBaseline='middle';
      say.split('\n').forEach((line,i,all)=>g.fillText(line,w/2,h/2+(i-(all.length-1)/2)*size*1.6,w*.92));g.restore();}
    drawFill(ctx,t,W,H,k,got){const f=this.doc.canvas.fill;let c,src=null,joint=null,mw=0,mh=0;
      if(f.kind==='image'){const im=this.imageFor(f.media);if(!(im.complete&&im.naturalWidth))return;src=im;mw=im.naturalWidth;mh=im.naturalHeight;c={scale:M.fillScale(mw,mh,W,H,1)};}
      else{const tr=this.doc.tracks.find(x=>x.kind==='video'&&x.main)||this.doc.tracks.find(x=>x.kind==='video');if(!tr||tr.hidden)return;const o=M.clipAt(tr,t);if(!o||o.hidden||o.solid)return;
        if(this.isImage(o)){const im=this.imageFor(o.media);if(im.complete&&im.naturalWidth){src=im;mw=im.naturalWidth;mh=im.naturalHeight;}}
        else{const p=this.pool.get(o.id);if(p&&p.el.readyState>=2&&p.el.videoWidth){src=got.get(o.id)?.f||p.el;joint=p.joint;mw=joint?joint.w:p.el.videoWidth;mh=joint?joint.h:p.el.videoHeight;}}
        if(!src)return;const box=M.cropBox(o,mw,mh);c={crop:o.crop,flip_h:o.flip_h,flip_v:o.flip_v,scale:M.fillScale(box.sw,box.sh,W,H,M.FILL_OVER)};}
      let L=M.layout(c,mw,mh,W,H);if(joint){const j=joined(this,src,joint,L,k);src=j.canvas;L={...L,crop:j.crop};}ctx.save();if(f.kind==='blur')ctx.filter=`blur(${f.amount*H*k}px)`;drawLayer(ctx,c,src,L,k);ctx.restore();}
    // 换项目：素材元素、图片、读不出的记录全清掉（同名素材在两个项目里是两个文件）
    reset(){this.luts=null;this.scrubbing=false;this.scrubSample=null;this.pause();for(const [id,p] of this.pool)this.drop(id,p);this.images.clear();this.missing.clear();this.kick();}
    destroy(){this.pause();for(const [id,p] of this.pool)this.drop(id,p);this.images.clear();if(this.raf)cancelAnimationFrame(this.raf);this.raf=0;if(this.audio){try{this.audio.close();}catch{}this.audio=null;}}
  }
  root.CutPlayer=Player;
})(window);
