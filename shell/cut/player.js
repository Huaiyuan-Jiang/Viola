// 播放器：按时间线把每一刻的画面画到一块画布上，声音从各片段的素材里放出来。
// 钟是墙上的时间（performance.now），各个素材元素跟着它走，差得多了就跳过去对齐。画面画的顺序和导出一样：画面轨按排的顺序从下往上，文字轨最后。
// 放的是 M.flatten 出来的那一份（转场、后期换段都已经换成最基本的片段），导出也是这一份，所以两边算的是同一个东西。
(function(root){
  'use strict';
  // 画面、声音元素最多留几个：每个都占着一个解码器（2160p 的 HEVC 一个几十 MB），这一刻用不到的超过这个数就放掉，原来留 24 个
  const POOL=6;
  const M=root.CutModel,T=root.CutText;
  const PRELOAD=2.5,DRIFT=0.2;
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
    const vw=el.videoWidth/(s.stack==='h'?2:1),vh=el.videoHeight/(s.stack==='v'?2:1),fx=vw/s.w,fy=vh/s.h;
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
    constructor(canvas,o){
      this.canvas=canvas;this.ctx=canvas.getContext('2d');this.url=o.url;this.slack=o.slack||null;this.unproxy=o.unproxy||null;this.rescue=o.rescue||null;this.note=o.note||null;this.joint=o.joint||null;this.onTime=o.onTime||(()=>{});this.onState=o.onState||(()=>{});
      this.src=null;this.doc=null;this.posts=[];this.mediaDur=o.mediaDur||null;this.t=0;this.playing=false;this.rate=1;this.range=null;this.wall0=0;this.t0=0;this.pool=new Map();this.images=new Map();this.audio=null;this.raf=0;this.dirty=true;this.missing=new Set();this.volume=1;
      this.scrubbing=false;this.scrubSample=null;
      this.loop=()=>{this.raf=0;this.tick();if(this.playing||this.dirty||this.waiting())this.raf=requestAnimationFrame(this.loop);};
    }
    ctxAudio(){if(!this.audio){try{this.audio=new AudioContext();this.master=this.audio.createGain();this.master.gain.value=this.volume;this.master.connect(this.audio.destination);}catch{this.audio=null;}}return this.audio;}
    // 声音这条路（AudioContext）第一次建要占主线程 450 毫秒上下：不放在打开剪辑页的路上，等第一次放、或页面空下来时再建，建好再把已经有的素材元素接上去。
    // 没接上的元素一直是停着的，不会出声；放之前 play() 一定先接好。
    route(p){const a=this.audio;if(!a||p.src||p.gain)return;try{p.src=a.createMediaElementSource(p.el);p.gain=a.createGain();p.gain.gain.value=0;p.src.connect(p.gain);p.gain.connect(this.master);}catch{}}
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
    release(){this.scrubbing=false;this.scrubSample=null;this.pause();for(const [id,p] of this.pool)this.drop(id,p);}
    drop(id,p){try{p.el.pause();p.el.removeAttribute('src');p.el.load();}catch{}try{p.gain&&p.gain.disconnect();p.src&&p.src.disconnect();}catch{}this.pool.delete(id);}
    kick(){this.dirty=true;if(!this.raf)this.raf=requestAnimationFrame(this.loop);}
    waiting(){for(const p of this.pool.values())if(p.seeking)return true;return false;}
    get time(){
      if(!this.playing)return this.t;
      const {start,end,loop}=this.range||{start:0,end:this.duration};
      const t=this.t0+(performance.now()-this.wall0)*this.rate/1000;
      if(loop&&(t>=end||t<start))return start+((t-start)%(end-start)+(end-start))%(end-start);
      return Math.min(end,Math.max(start,t));
    }
    play(rate=1,range=null){
      this.applyPending();
      if(!this.doc||!this.duration||![1,2,4,-1,-2,-4].includes(rate))return;
      if(range&&!(range.start>=0&&range.start<range.end&&range.end<=this.duration))return;
      if(this.playing)this.pause();
      this.scrubbing=false;this.scrubSample=null;
      this.range=range;this.rate=rate;this.lastFrame=null;
      const {start,end}=range||{start:0,end:this.duration};
      if(range||this.t>=end||this.t<=start)this.t=rate>0?start:Math.max(start,end-1/this.doc.canvas.fps);
      if(rate>0){const a=this.ctxAudio();if(a&&a.state==='suspended')a.resume();for(const p of this.pool.values())this.route(p);}
      this.playing=true;this.t0=this.t;this.wall0=performance.now();this.onState(true);this.kick();
    }
    shuttle(dir){
      const same=this.playing&&Math.sign(this.rate)===dir;
      this.play(dir*(same?Math.min(4,Math.abs(this.rate)*2):1));
    }
    pause(){
      if(!this.playing)return;
      this.t=this.time;this.playing=false;this.range=null;this.rate=1;
      for(const [id,p] of this.pool)if(p.swapOnPause)this.drop(id,p);else p.el.pause();
      this.applyPending();this.onState(false);this.kick();
    }
    toggle(){this.playing?this.pause():this.play();}
    seek(t,drag=false){
      this.applyPending();
      t=Math.max(0,Math.min(this.duration||0,t));if(this.range)this.pause();
      if(this.playing){this.t0=t;this.wall0=performance.now();}
      this.scrubbing=drag&&!this.playing;
      if(!this.scrubbing)this.scrubSample=null;
      this.t=t;this.kick();this.onTime(t);
    }
    endScrub(){
      if(!this.scrubbing)return;
      this.scrubbing=false;this.scrubSample=null;this.kick();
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
          if(old.track!==track||(old.until>t&&old.start-t<PRELOAD)||old.media!==c.media||old.kind!==kind||old.url!==url||
             !old.ready||old.error||old.seeking||!old.el.paused||old.el.seeking||old.el.ended||old.el.readyState<2)continue;
          if(at==null)at=M.sourceTime(c,t);
          const goal=this.aim(c,at);   // 直接定到要的那一帧（和 sync 一样），不先定到前一帧再定一次
          if(old.el.currentTime!==goal){old.el.currentTime=goal;old.seeking=true;}
          old.reverseReady=false;old.aimed=this.playing?null:goal;
          this.pool.delete(id);
          this.pool.set(c.id,old);
          p=old;
          break;
        }
      }
      if(!p){const el=document.createElement(kind==='audio'?'audio':'video');el.crossOrigin='anonymous';el.preload='auto';el.playsInline=true;el.muted=false;el.preservesPitch=true;
        el.src=url;p={el,url,media:c.media,kind,seeking:false,ready:false,joint:kind==='video'&&this.joint?this.joint(c.media):null};
        // 有声音、画面解不了的（透明层带着声音）浏览器不报错，画面宽是 0
        el.addEventListener('loadeddata',()=>{p.ready=true;if(kind==='video'&&!el.videoWidth&&this.rescue)this.rescue(c.media);this.kick();});
        el.addEventListener('seeked',()=>{p.seeking=false;p.reverseReady=this.playing&&this.rate<0;this.kick();});
        el.addEventListener('error',()=>{if(this.unproxy&&String(el.src).startsWith('creator-cut://p/')){this.unproxy(c.media);return;}p.error=true;p.seeking=false;this.missing.add(c.media);if(kind==='video'&&this.rescue)this.rescue(c.media);this.kick();});   // 小份副本读不了：换回原片，不算素材丢了
        this.pool.set(c.id,p);this.route(p);}
      p.track=track;p.start=c.start;p.until=c.start+c.duration;return p;}
    imageFor(media){let im=this.images.get(media);if(!im){im=new Image();im.crossOrigin='anonymous';im.onload=()=>this.kick();im.onerror=()=>{this.missing.add(media);this.kick();};im.src=this.url(media);this.images.set(media,im);}return im;}
    isImage(c){if(c.solid||c.adjust)return true;const m=this.doc.media[c.media];return c.freeze&&m&&m.kind==='image'||/\.(jpe?g|png|gif|webp|bmp|avif|jfif)$/i.test(c.media);}
    // 停着时要 video 定位到的时刻（素材的秒）：和导出同一个「不晚于」的余量
    // 2 微秒按素材的秒算、至少 2 微秒：慢放（0.1 倍）时 TEPS×变速 只有 0.2 微秒，盖不住浏览器的微秒截断。导出 export.cjs 同一个算法
    aim(c,want){const s=this.slack?+this.slack(c.media)||0:0;return want+TEPS*Math.max(1,c.freeze?1:(c.speed||1))+(s>0?s:0);}
    // 素材元素放到素材的 want 秒，该给它哪个时刻：画面不管停着还是放着都带余量，声音照原样。入点、接缝的秒数只留六位小数，常比那一帧的时刻小不到一微秒，
    // 不带余量浏览器给的是前一帧：剪掉的、打码盖住的那一帧就在接缝上闪出来
    spot(p,c,want){return p.kind==='audio'?want:this.aim(c,want);}
    // 已经停在差不多的地方，不用再跳：差不到 50 毫秒，而且没落在这一段入点以前（前面是剪掉的）。刚跳过这一处还是没到的（素材到头了）不来回跳
    near(p,c,goal){const at=p.el.currentTime;return Math.abs(at-goal)<=0.05&&(p.kind==='audio'||c.in<1e-6||at>=this.aim(c,c.in)-1e-6||p.gave===goal);}
    go(p,goal){p.gave=goal;p.el.currentTime=goal;p.seeking=true;}
    // 放着的 <video> 走到这一段外头去了（它自己的钟快了一点，已经放到出点以后）：那一帧是剪掉的，不画
    astray(p,c){if(!this.playing||this.rate<0||c.freeze||p.kind==='audio')return false;const at=p.el.currentTime;return at<c.in-1e-6||at>=c.in+c.duration*c.speed-2e-6;}
    // 让素材元素对上时间 t：放着的跟着放，停着的跳到那一帧
    sync(p,c,t,track){const want=M.sourceTime(c,t);const el=p.el;
      if(p.gain)p.gain.gain.value=track.muted?0:Math.max(0,M.gainAt(c,t));
      if(p.error)return;
      // 倒着找画面时逐帧定位，等这一帧画出来再发下一次定位。音轨等正放再跟上。
      if(this.playing&&this.rate<0){
        if(!el.paused)el.pause();
        if(p.kind==='audio'||p.reverseReady)return;
      }
      const speed=c.freeze?1:Math.min(16,Math.max(.0625,c.speed*(this.rate>0?this.rate:1)));
      if(el.playbackRate!==speed)el.playbackRate=speed;
      const keep=c.keep_pitch!==false;if(el.preservesPitch!==keep)el.preservesPitch=keep;   // 变速时变调（keep_pitch=false）和导出一样
      if(this.playing&&this.rate>0&&!c.freeze){p.aimed=null;if(el.paused){const goal=this.spot(p,c,want);if(!this.near(p,c,goal))this.go(p,goal);const pr=el.play();if(pr&&pr.catch)pr.catch(()=>{});}
        else if(Math.abs(el.currentTime-want)>(this.wrapped ? 0.01 : DRIFT))this.go(p,this.spot(p,c,want));}
      // 停着：要的时刻一变就重新定位（原来只在差 10 毫秒以上才定位，120 帧每秒逐帧走一步不到 10 毫秒，预览不动）；
      // 时刻没变就不再定位（定在素材结尾外、浏览器夹回结尾时不会一直重定位）。放过、预载、换片段时 aimed 清掉，回来再定一次
      else{if(!el.paused)el.pause();const goal=this.spot(p,c,want);   // 声音没有帧，不用问余量
        if(!p.seeking&&(p.aimed==null||Math.abs(p.aimed-goal)>1e-7)){el.currentTime=goal;p.aimed=goal;p.seeking=true;}}}
    // 片尾是最后一帧之后的剪点。画面取最后一帧，时间码、剪点和粘贴仍取完整时长。
    displayTime(t){
      if(!this.duration||t<this.duration-M.EPS)return t;
      const fps=this.doc.canvas.fps;
      return Math.max(0,Math.ceil((this.duration-M.EPS)*fps)-1)/fps;
    }
    tick(){
      if(this.pendingDoc&&(this.time>=this.pendingDoc.until-M.EPS||this.time<this.lastFrame))this.applyPending();
      if(!this.doc)return;const cursor=this.time;
      const t=this.displayTime(cursor);
      if(this.playing&&!this.range?.loop&&(this.rate>0?cursor>=(this.range?.end??this.duration):cursor<=(this.range?.start??0)))this.pause();
      this.wrapped=this.range?.loop&&this.lastFrame!=null&&t<this.lastFrame;
      this.lastFrame=t;
      // 拖动时指针先走。定位完成后先画出这一帧，再按最新位置发下一次定位。
      // 多轨和字幕都取同一个时间。松手后只等最终位置，跳过尚未完成的中间画面。
      if(this.scrubSample!=null&&this.scrubSample!==t){
        const at=this.scrubSample;
        const same=this.doc.tracks.every(track=>track.kind!=='video'||track.hidden||M.clipAt(track,at)===M.clipAt(track,t));
        if(same){
          this.dirty=false;this.draw(at);
          if(this.dirty)return;
        }
        this.scrubSample=null;
      }
      const used=new Set();
      for(const track of this.doc.tracks){if(track.kind==='text')continue;
        const c=M.clipAt(track,t);
        if(c&&!c.hidden&&!(track.kind==='video'&&this.isImage(c))){if(!(track.hidden&&track.kind==='video'&&c.volume===0&&!(c.keys&&c.keys.volume))){const p=this.elFor(c,track.kind,track,t);used.add(c.id);this.sync(p,c,t,track);}}
        // 下一个片段提前建好、跳到入点，切过去时不卡
        const next=preloadClip(track.clips,t);
        if(next&&!next.hidden&&!(track.kind==='video'&&this.isImage(next))){const p=this.elFor(next,track.kind,track,t,next.in);used.add(next.id);if(!p.el.paused)p.el.pause();if(p.gain)p.gain.gain.value=0;
          const goal=this.spot(p,next,next.in);   // 预载就定到入点那一帧，切过去不用再定一次
          if(!p.seeking&&!this.near(p,next,goal)){this.go(p,goal);p.aimed=this.playing||p.kind==='audio'?null:goal;}}}
      for(const [id,p] of this.pool)if(!used.has(id)){if(!p.el.paused)p.el.pause();if(p.gain)p.gain.gain.value=0;}
      // 不用的元素留着太多会占内存：只留最近用过的 POOL 个
      if(this.pool.size>POOL)for(const [id,p] of this.pool){if(this.pool.size<=POOL)break;if(!used.has(id))this.drop(id,p);}
      this.dirty=false;this.draw(t);
      this.scrubSample=this.scrubbing&&this.dirty?t:null;
      if(!this.dirty&&this.rate<0)for(const p of this.pool.values())p.reverseReady=false;
      this.onTime(cursor);
    }
    // 画 t 这一刻：画布像素大小由外面定，按比例缩放时间线画布的坐标
    // 正在跳到新位置、还没拿到那一帧的素材：预览先留着上一帧不重画（剪映也是这样），最多留 1 秒
    holding(t){const now=performance.now();let wait=false;for(const track of this.doc.tracks){if(track.kind!=='video'||track.hidden)continue;const c=M.clipAt(track,t);if(!c||c.hidden||this.isImage(c))continue;
        const p=this.pool.get(c.id);if(p&&!p.error&&(p.seeking||p.el.readyState<2||this.astray(p,c)))wait=true;}
      if(!wait){this.holdSince=0;return false;}if(!this.holdSince)this.holdSince=now;return now-this.holdSince<1000;}
    // 预览是不是已经画好 t 这一刻（素材都到位了），验收用
    settled(){if(!this.doc)return false;if(this.playing)return true;return !this.holding(this.displayTime(this.t))&&!this.dirty;}
    draw(t,ctx,size){
      if(!ctx&&this.holding(t)){this.dirty=true;return;}
      ctx=ctx||this.ctx;const W=this.doc.canvas.width,H=this.doc.canvas.height;const cw=size?size.w:this.canvas.width,ch=size?size.h:this.canvas.height,k=cw/W;
      ctx.save();ctx.fillStyle=this.doc.canvas.background||'#000';ctx.fillRect(0,0,cw,ch);
      if(this.doc.canvas.fill)this.drawFill(ctx,t,W,H,k);
      let say=null,shown=false;   // say：有一段没画面、该说一声；别的画面轨画出东西了就只留片段上的角标，不盖住它
      for(const track of this.doc.tracks){if(track.kind!=='video'||track.hidden)continue;const c=M.clipAt(track,t);if(!c||c.hidden)continue;
        if(c.adjust){if(root.CutGrade)root.CutGrade.adjustCanvas(this,c,ctx,cw,ch,t,this.doc.canvas.fps,M.interp);continue;}   // 调节片段：调它下面已经画好的
        let src=null,joint=null,mw=0,mh=0;
        if(c.solid){mw=W;mh=H;}
        else if(this.isImage(c)){const im=this.imageFor(c.media);if(im.complete&&im.naturalWidth){src=im;mw=im.naturalWidth;mh=im.naturalHeight;}}
        else{const p=this.pool.get(c.id);if(p&&p.el.readyState>=2&&p.el.videoWidth){src=p.el;joint=p.joint;mw=joint?joint.w:p.el.videoWidth;mh=joint?joint.h:p.el.videoHeight;}}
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
      if(say&&!shown)this.tell(ctx,say,cw,ch);
      for(const track of this.doc.tracks){if(track.kind!=='text'||track.hidden)continue;const c=M.clipAt(track,t);if(c)T.draw(ctx,c,W,H,k,t);}
      ctx.restore();
    }
    // 背景填充（和导出 export.cjs 的 fillLayers 同一套）：image 一张图铺满；blur 是主轨这一刻那段画面放大铺满（多放 8%）再模糊，半径 amount × 画布高
    // 这一段暂时没有画面：说清在做什么，不只给一块黑
    tell(g,say,w,h){const size=Math.max(12,Math.round(Math.min(w,h)*.045));g.save();g.fillStyle='#1b1d22';g.fillRect(0,0,w,h);g.fillStyle='#d5d8de';g.font=size+'px "Microsoft YaHei","PingFang SC",sans-serif';g.textAlign='center';g.textBaseline='middle';
      say.split('\n').forEach((line,i,all)=>g.fillText(line,w/2,h/2+(i-(all.length-1)/2)*size*1.6,w*.92));g.restore();}
    drawFill(ctx,t,W,H,k){const f=this.doc.canvas.fill;let c,src=null,joint=null,mw=0,mh=0;
      if(f.kind==='image'){const im=this.imageFor(f.media);if(!(im.complete&&im.naturalWidth))return;src=im;mw=im.naturalWidth;mh=im.naturalHeight;c={scale:M.fillScale(mw,mh,W,H,1)};}
      else{const tr=this.doc.tracks.find(x=>x.kind==='video'&&x.main)||this.doc.tracks.find(x=>x.kind==='video');if(!tr||tr.hidden)return;const o=M.clipAt(tr,t);if(!o||o.hidden||o.solid)return;
        if(this.isImage(o)){const im=this.imageFor(o.media);if(im.complete&&im.naturalWidth){src=im;mw=im.naturalWidth;mh=im.naturalHeight;}}
        else{const p=this.pool.get(o.id);if(p&&p.el.readyState>=2&&p.el.videoWidth){src=p.el;joint=p.joint;mw=joint?joint.w:p.el.videoWidth;mh=joint?joint.h:p.el.videoHeight;}}
        if(!src)return;const box=M.cropBox(o,mw,mh);c={crop:o.crop,flip_h:o.flip_h,flip_v:o.flip_v,scale:M.fillScale(box.sw,box.sh,W,H,M.FILL_OVER)};}
      let L=M.layout(c,mw,mh,W,H);if(joint){const j=joined(this,src,joint,L,k);src=j.canvas;L={...L,crop:j.crop};}ctx.save();if(f.kind==='blur')ctx.filter=`blur(${f.amount*H*k}px)`;drawLayer(ctx,c,src,L,k);ctx.restore();}
    // 换项目：素材元素、图片、读不出的记录全清掉（同名素材在两个项目里是两个文件）
    reset(){this.scrubbing=false;this.scrubSample=null;this.pause();for(const [id,p] of this.pool)this.drop(id,p);this.images.clear();this.missing.clear();this.kick();}
    destroy(){this.pause();for(const [id,p] of this.pool)this.drop(id,p);this.images.clear();if(this.raf)cancelAnimationFrame(this.raf);this.raf=0;if(this.audio){try{this.audio.close();}catch{}this.audio=null;}}
  }
  root.CutPlayer=Player;
})(window);
