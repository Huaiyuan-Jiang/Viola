// 会动的小预览：转场、特效、特效模板、一键动画的卡片上一个小方块，循环演示这一种的效果。
// 演示用的不是另画的动画：搭一份很小的时间线（两张程序画的小图），过 model.js 的 flatten，再用播放器（player.js）的同一个 draw 画出来，
// 所以小方块里看到的就是剪辑页预览和成片里的样子；新加的种类不用另写预览。
// 画法：第一次露出来时把一圈画成几十张小图存着，之后只是按时间换图；露不出来的不画，存着的小图超过上限丢最久没看的。
(function(root){
  'use strict';
  const W=128,H=80,FPS=10,KEEP=48;
  let pics=null;
  // 两张演示图：A 暖色、左上一个太阳、写着 A；B 冷色、右下山、写着 B。两张都不对称，看得出往哪边动
  function picture(a){const c=document.createElement('canvas');c.width=W*2;c.height=H*2;const g=c.getContext('2d');const w=c.width,h=c.height;
    const gr=g.createLinearGradient(0,0,w,h);if(a){gr.addColorStop(0,'#f6b04a');gr.addColorStop(1,'#d9483b');}else{gr.addColorStop(0,'#2f8fd8');gr.addColorStop(1,'#1d3f7a');}
    g.fillStyle=gr;g.fillRect(0,0,w,h);
    if(a){g.fillStyle='#fff3c4';g.beginPath();g.arc(w*0.27,h*0.33,h*0.17,0,Math.PI*2);g.fill();g.fillStyle='rgba(80,20,10,.55)';g.fillRect(0,h*0.78,w,h*0.22);}
    else{g.fillStyle='#bfe6ff';g.beginPath();g.moveTo(w*0.35,h);g.lineTo(w*0.62,h*0.42);g.lineTo(w*0.8,h*0.66);g.lineTo(w*0.9,h*0.5);g.lineTo(w*1.05,h);g.fill();
      g.fillStyle='rgba(255,255,255,.85)';g.beginPath();g.arc(w*0.82,h*0.2,h*0.06,0,Math.PI*2);g.fill();}
    g.fillStyle='rgba(255,255,255,.92)';g.font='bold '+Math.round(h*0.34)+'px sans-serif';g.textBaseline='middle';g.fillText(a?'A':'B',a?w*0.62:w*0.08,h*0.45);
    c.complete=true;c.naturalWidth=c.width;c.naturalHeight=c.height;return c;}
  function pictures(){if(!pics)pics={'a.png':picture(true),'b.png':picture(false)};return pics;}
  const M=()=>root.CutModel;
  const pic=(media,start,dur,more)=>Object.assign({media,start,duration:dur,in:0,speed:1,volume:0},more||{});
  // 一份演示时间线和要画的时刻
  function scene(spec){const m=M();let tracks,times;
    if(spec.trans){const d=Math.min(0.8,spec.duration||0.8);tracks=[{kind:'video',main:true,clips:[pic('a.png',0,1.3,{transition:{kind:spec.trans,duration:d}}),pic('b.png',1.3,1.3)]}];
      times=[...Array(4).fill(1.3-d/2-0.05),...span(1.3-d/2,1.3+d/2,Math.round(d*FPS*1.6)),...Array(6).fill(1.3+d/2+0.05)];}
    else if(spec.effects){const L=spec.len||2.4;tracks=[{kind:'video',main:true,clips:[pic('a.png',0,L,{effects:spec.effects})]}];times=span(0,L-1e-3,Math.round(L*FPS));}
    else if(spec.clip||spec.clips){const cs=(spec.clips||[spec.clip]).map(x=>Object.assign({},x,{start:0})),c=cs[0],L=Math.max(...cs.map(x=>x.duration||1.5));
      if(spec.kind==='text'){tracks=[{kind:'video',main:true,clips:[pic('b.png',0,L)]},...cs.map(x=>({kind:'text',clips:[Object.assign({text:'小薇',size:26,color:'#ffffff',stroke_color:'#000000',stroke_width:0.3,bold:true,y:0},x)]}))];}
      else tracks=[{kind:'video',main:true,clips:[pic('b.png',0,L)]},{kind:'video',clips:[Object.assign(pic('a.png',0,L),{scale:0.62},c,{media:'a.png',in:0,speed:1})]}];
      times=[...span(0,L-1e-3,Math.round(L*FPS)),...Array(4).fill(L-1e-3)];}
    else return null;
    const doc=m.normalize({canvas:{width:W*2,height:H*2,fps:FPS},media:{'a.png':{kind:'image'},'b.png':{kind:'image'}},tracks}).doc;
    return {flat:m.flatten(doc,{}),times};}
  function span(a,b,n){n=Math.max(2,n);return Array.from({length:n},(_,i)=>a+(b-a)*i/(n-1));}
  // 一个借播放器画法的小画家（不放声音、不开素材元素，图都是上面那两张）
  function painter(flat){const P=root.CutPlayer;if(!P)return null;const p=Object.create(P.prototype);const ps=pictures();
    Object.assign(p,{doc:flat,pool:new Map(),images:new Map(),missing:new Set(),imageFor:rel=>ps[rel]||ps['a.png']});return p;}
  // 一张卡的小图分几次画：一次最多画 STEP 张，画完让一下主线程（光斑这种一张要算好几层蒙版，一口气画完会卡一下）
  const STEP=4;
  function baker(spec){const s=scene(spec);if(!s)return null;const p=painter(s.flat);if(!p)return null;const frames=[];let i=0;
    return {frames,step(){for(const end=Math.min(s.times.length,i+STEP);i<end;i++){const t=s.times[i];const c=document.createElement('canvas');c.width=W;c.height=H;const g=c.getContext('2d');
        try{p.draw(t,g,{w:W,h:H});}catch{g.fillStyle='#222';g.fillRect(0,0,W,H);}frames.push(c);}return i>=s.times.length;}};}
  function bake(spec){const b=baker(spec);if(!b)return null;while(!b.step());return b.frames;}
  // ---- 循环：露出来的小方块按时间换图 ----
  // 按小图的帧率（每秒 FPS 张）走，不跟屏幕刷新率空转；系统开了「减少动态效果」时每张卡只画中间那一张、不循环
  const live=new Set(),all=new Set(),baked=new Map();let timer=0,queue=[],idle=0,cur=null;
  // 卡多了清掉已拿掉的那些。不当场清：属性栏、素材库是先在没挂上的格子里建卡、整格建完才挂上，当场清会把这一格刚建的卡也当成拿掉的，之后一直黑着
  let pruneSoon=0;
  function prune(){for(const c of all)if(!c.isConnected){if(io)io.unobserve(c);all.delete(c);live.delete(c);}}
  const still=()=>root.matchMedia&&root.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const io=typeof IntersectionObserver!=='undefined'?new IntersectionObserver(es=>{for(const e of es){const c=e.target;c._seen=e.isIntersecting;if(c._seen){live.add(c);want(c);}else live.delete(c);}kick();}):null;
  function want(c){if(baked.has(c._key))return;if(!queue.includes(c))queue.push(c);if(!idle)idle=setTimeout(work,30);}
  function work(){idle=0;
    if(!cur){let c;while((c=queue.shift())&&!(c.isConnected&&c._seen&&!baked.has(c._key)));if(c){const b=baker(c._spec);if(b)cur={key:c._key,b};}}
    if(cur&&cur.b.step()){baked.set(cur.key,cur.b.frames);cur=null;
      // 超过上限丢最久没看的；正露着的跳过，接着看下一张
      for(const k of [...baked.keys()]){if(baked.size<=KEEP)break;if(![...live].some(x=>x._key===k))baked.delete(k);}}
    if(cur||queue.length)idle=setTimeout(work,16);kick();}
  function kick(){if(!timer&&live.size)timer=setTimeout(tick,0);}
  function tick(){timer=0;const now=(root.performance&&root.performance.now)?root.performance.now():Date.now(),calm=still();let waiting=false;
    for(const c of [...live]){if(!c.isConnected){live.delete(c);continue;}const f=baked.get(c._key);if(!f){waiting=true;continue;}
      const i=calm?Math.floor(f.length/2):Math.floor((now/1000)*FPS)%f.length;if(c._i===i)continue;c._i=i;
      baked.delete(c._key);baked.set(c._key,f);   // 换了图才算看过一次（排到后面）
      const g=c.getContext('2d');g.clearRect(0,0,W,H);g.drawImage(f[i],0,0);}
    if(live.size&&(!calm||waiting))timer=setTimeout(tick,1000/FPS);}
  // spec：{trans:'wipe-left'}、{effects:[{kind:'shake'}]}、{clip:{…关键帧…},kind:'video'|'text'}、文字模板几层 {clips:[…],kind:'text'}
  function make(spec,cls){const c=document.createElement('canvas');c.width=W;c.height=H;c.className='cut-fxthumb'+(cls?' '+cls:'');c.setAttribute('aria-hidden','true');
    c._spec=spec;c._key=JSON.stringify(spec);if(all.size>400&&!pruneSoon)pruneSoon=setTimeout(()=>{pruneSoon=0;prune();},0);all.add(c);if(io)io.observe(c);return c;}
  root.CutFxThumb={make,bake,scene,W,H};
})(window);
