// 转场和画面特效：名字、分类、做法。页面、导出、node 测试都用（model.js 的 flatten 调这里）。
// 每一种都展开成时间线里已有的东西：位置、大小、转角、亮度、模糊的关键帧，蒙版关键帧，渐显渐隐，纯色片段和混合模式。
// 预览和导出都只认 flatten 出来的那一份，所以两边算的是同一个东西。给 AI 看的说明在 plugins/cut/fx.py。
(function(root){
  'use strict';
  const r6=v=>Math.round(v*1e6)/1e6;
  const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
  // 模糊：blur 是 0 到 1，1 等于标准差是这一层高度的 5%（剪辑页画布的 blur()、导出的 gblur 都按这个换算）
  const BLUR_K=0.05;

  // ---------- 转场 ----------
  // 每一种写：out 出去那段、in 进来那段在转场里怎么动（每样属性写 [从,到] 或 [[进度,值],...]）。
  // x、y 加在原位置上（1 是半个画布，画面放大过的按放大倍数走远一点），scale 乘在原大小上，rotation、brightness、blur 加在原来的上面。
  // mask：进来那段露出来的区域，形状照 model.js 的 maskAlpha，x、y、w、h、feather、angle 可以写 [从,到]。
  //   两段叠在一起时只有上层那段带蒙版：进来那段在上层照写的用，出去那段在上层反过来用（露出的是同一块）。
  //   when:'out' 只在出去那段在上层时用（进来那段自己滑进来盖住，在上层就不用遮），when:'in' 反过来。
  // fade：上层那段同时渐隐或渐显（同叠化）。light：两段上面再叠一层光（纯色，不透明度从 0 升到 peak 再落回 0，切点上最亮）。curve：一个名字或 [出去那段, 进来那段]。
  // 分类 g：base 基础，wipe 擦除，shape 形状，slide 滑动，move 动感
  function table(ar){ar=ar>0?ar:16/9;const iris=Math.hypot(1,1/ar)/0.85;return {
    'wipe-left':{g:'wipe',mask:{shape:'linear',angle:90,feather:0.04,x:[1.03,-0.03]},curve:'in_out'},
    'wipe-right':{g:'wipe',mask:{shape:'linear',angle:-90,feather:0.04,x:[-0.03,1.03]},curve:'in_out'},
    'wipe-up':{g:'wipe',mask:{shape:'linear',angle:180,feather:0.04,y:[1.03,-0.03]},curve:'in_out'},
    'wipe-down':{g:'wipe',mask:{shape:'linear',angle:0,feather:0.04,y:[-0.03,1.03]},curve:'in_out'},
    'wipe-diag':{g:'wipe',mask:{shape:'linear',angle:-Math.atan2(1,ar)*180/Math.PI,feather:0.05,x:[-0.06,1.06],y:[-0.06,1.06]},curve:'in_out'},
    'soft-wipe':{g:'wipe',mask:{shape:'linear',angle:135,feather:0.6,x:[1.45,-0.45],y:[1.45,-0.45]},curve:'in_out'},
    'iris-open':{g:'shape',mask:{shape:'ellipse',feather:0.12,w:[0.001,iris],h:[0.001,iris*ar]},curve:'in'},
    'iris-close':{g:'shape',mask:{shape:'ellipse',invert:true,feather:0.12,w:[iris,0.001],h:[iris*ar,0.001]},curve:'out'},
    'box-open':{g:'shape',mask:{shape:'rect',feather:0.05,w:[0.001,1.12],h:[0.001,1.12]},curve:'in_out'},
    'barn-h':{g:'shape',mask:{shape:'mirror',feather:0.05,h:[0.001,1.12]},curve:'in_out'},
    'barn-v':{g:'shape',mask:{shape:'mirror',angle:90,feather:0.05,h:[0.001,1.12*ar]},curve:'in_out'},
    'cover-left':{g:'slide',in:{x:[2,0]},mask:{shape:'linear',angle:90,x:[1,0],when:'out'},curve:'in_out'},
    'cover-right':{g:'slide',in:{x:[-2,0]},mask:{shape:'linear',angle:-90,x:[0,1],when:'out'},curve:'in_out'},
    'cover-up':{g:'slide',in:{y:[-2,0]},mask:{shape:'linear',angle:180,y:[1,0],when:'out'},curve:'in_out'},
    'cover-down':{g:'slide',in:{y:[2,0]},mask:{shape:'linear',angle:0,y:[0,1],when:'out'},curve:'in_out'},
    'uncover-left':{g:'slide',out:{x:[0,-2]},mask:{shape:'linear',angle:90,x:[1,0],when:'in'},curve:'in_out'},
    'uncover-right':{g:'slide',out:{x:[0,2]},mask:{shape:'linear',angle:-90,x:[0,1],when:'in'},curve:'in_out'},
    'pop-in':{g:'slide',in:{scale:[[0,0.08],[0.72,1.05],[1,1]]},mask:{shape:'rect',w:[[0,0.08],[0.72,1.05],[1,1.05]],h:[[0,0.08],[0.72,1.05],[1,1.05]],when:'out'},curve:'out'},
    'whip-left':{g:'move',out:{x:[0,-2],blur:[0,1]},in:{x:[2,0],blur:[1,0]},curve:'in_out'},
    'whip-right':{g:'move',out:{x:[0,2],blur:[0,1]},in:{x:[-2,0],blur:[1,0]},curve:'in_out'},
    'flash-zoom':{g:'move',out:{scale:[1,1.6]},in:{scale:[1.3,1]},fade:true,light:{color:'#ffffff',peak:0.92},curve:['in','out']},
    'burn':{g:'move',fade:true,light:{color:'#ffe0b0',peak:0.9,blend:'screen'},curve:['in','out']},
    'blur':{g:'base',out:{blur:[0,1]},in:{blur:[1,0]},fade:true,curve:['in','out']},
    'zoom-blur':{g:'move',out:{scale:[1,1.7],blur:[0,1]},in:{scale:[0.6,1],blur:[1,0]},fade:true,curve:['in','out']},
  };}
  // 名字、分类（界面用；老的 11 种也列在这里，做法还在 model.js）
  const TRANS_INFO={
    dissolve:['叠化','base'],black:['闪黑','base'],white:['闪白','base'],blur:['模糊叠化','base'],
    'wipe-left':['向左擦除','wipe'],'wipe-right':['向右擦除','wipe'],'wipe-up':['向上擦除','wipe'],'wipe-down':['向下擦除','wipe'],'wipe-diag':['斜向擦除','wipe'],'soft-wipe':['柔边擦除','wipe'],
    'iris-open':['圆形展开','shape'],'iris-close':['圆形收拢','shape'],'box-open':['方形展开','shape'],'barn-h':['上下拉开','shape'],'barn-v':['左右拉开','shape'],
    'push-left':['向左推','slide'],'push-right':['向右推','slide'],'push-up':['向上推','slide'],'push-down':['向下推','slide'],
    'cover-left':['向左覆盖','slide'],'cover-right':['向右覆盖','slide'],'cover-up':['向上覆盖','slide'],'cover-down':['向下覆盖','slide'],
    'uncover-left':['向左揭开','slide'],'uncover-right':['向右揭开','slide'],'pop-in':['小窗弹出','slide'],
    'zoom-in':['推近','move'],'zoom-out':['拉远','move'],spin:['旋转','move'],swing:['摇晃','move'],'whip-left':['向左甩','move'],'whip-right':['向右甩','move'],
    'flash-zoom':['闪光推近','move'],burn:['曝光叠化','move'],'zoom-blur':['模糊推近','move']};
  const TRANS_GROUPS=[['base','基础'],['wipe','擦除'],['shape','形状'],['slide','滑动'],['move','动感']];
  const NEW_TRANS=Object.keys(table(16/9));
  const tcache=new Map();
  function trans(kind,ar){const k=(ar||16/9).toFixed(4);if(!tcache.has(k))tcache.set(k,table(ar));return tcache.get(k)[kind]||null;}
  const isTrans=k=>NEW_TRANS.includes(k);
  const pts=v=>Array.isArray(v[0])?v:[[0,v[0]],[1,v[1]]];
  const curveOf=(s,side)=>Array.isArray(s.curve)?s.curve[side]:(s.curve||'in_out');
  // 属性原本是多少、加上去以后怎么算、范围
  const DEF={x:0,y:0,scale:1,rotation:0,brightness:0,blur:0};
  const RANGE={x:[-50,50],y:[-50,50],scale:[0.01,20],rotation:[-36000,36000],brightness:[-1,1],blur:[0,1]};
  function apply(prop,base,v,far){return prop==='scale'?base*v:prop==='x'||prop==='y'?base+v*far:base+v;}
  // 在 p（已经拉长了的那一段）上从 at 秒起、d 秒长的那一截加关键帧。side：0 出去那段，1 进来那段。own：原片段自己的关键帧（自己打了的那样不动）
  function transKeys(p,kind,side,at,d,own,ar){const s=trans(kind,ar);const m=s&&(side?s.in:s.out);if(!m)return;const ks=p.keys||{};const cv=curveOf(s,side);
    for(const prop of Object.keys(m)){if(own&&own[prop]&&own[prop].length)continue;
      const base=typeof p[prop]==='number'?p[prop]:DEF[prop],far=Math.max(1,typeof p.scale==='number'?p.scale:1),list=pts(m[prop]);
      ks[prop]=(ks[prop]||[]).concat(list.map(([q,v],i)=>{const row=[r6(at+q*d),r6(clamp(apply(prop,base,v,far),...RANGE[prop]))];if(i<list.length-1&&cv!=='linear')row.push(cv);return row;}));}
    if(Object.keys(ks).length)p.keys=ks;}
  const transFade=(kind,ar)=>{const s=trans(kind,ar);return !!(s&&s.fade);};
  // 切点上叠的那层光（闪光推近、曝光叠化）：一块纯色，放在这条轨转场两层的上面
  function transLight(kind,id,cut,d,ar){const s=trans(kind,ar);const L=s&&s.light;if(!L)return null;
    const c={id:id+'~light',start:r6(cut-d/2),duration:r6(d),media:'',solid:L.color,in:0,speed:1,volume:0,fade_in:0,fade_out:0,x:0,y:0,scale:1,rotation:0,opacity:1,flip_h:false,flip_v:false,freeze:true,
      keys:{opacity:[[0,0,'in'],[r6(d/2),L.peak,'out'],[r6(d),0]]}};if(L.blend)c.blend=L.blend;return c;}
  // 这一段在上层、这一头的转场要不要蒙版：要的话回 {mask,invert,cv}；片段自己有蒙版时回 'own'（照叠化做）
  function transMask(kind,side,ownMask,ar){const s=trans(kind,ar);if(!s||!s.mask)return null;const w=s.mask.when;
    if(w==='in'&&side!==1||w==='out'&&side!==0)return null;if(ownMask)return 'own';
    return {spec:s.mask,invert:(side===0)!==!!s.mask.invert,cv:w==='in'?curveOf(s,0):w==='out'?curveOf(s,1):curveOf(s,1)};}
  // 把 parts（同一段切出来的几截，时间线上的秒）在蒙版窗口 [t0,t1] 的两头切开，窗口里那一截带上蒙版和蒙版关键帧
  function maskParts(parts,wins,piece){let out=parts;
    for(const w of wins){const next=[];
      for(const q of out){const a=q.start,b=q.start+q.duration;
        if(b<=w.t0+1e-6||a>=w.t1-1e-6){next.push(q);continue;}
        const cuts=[a,Math.max(a,w.t0),Math.min(b,w.t1),b];
        for(let i=0;i<3;i++){const x=cuts[i],y=cuts[i+1];if(y-x<=1e-6)continue;
          const sub=x===a&&y===b?q:Object.assign(piece(q,'video',x-a,y-a),{id:q.id+['~0','~m','~2'][i]});
          if(i===1)putMask(sub,w);next.push(sub);}}
      out=next;}
    return out;}
  // 哪一截在蒙版转场的窗口里、是进来还是出去（applyEffects 给这一截上叠的特效层用；只在同一次 flatten 里有效）
  const TW=new WeakMap();
  function putMask(c,w){TW.set(c,{t0:w.t0,t1:w.t1,side:w.side,cv:w.cv});const s=w.spec,m={shape:s.shape,x:0.5,y:0.5,w:1,h:1,feather:s.feather||0,invert:w.invert};if(s.angle)m.angle=s.angle;
    const ks=c.keys||{};const d=w.t1-w.t0,off=w.t0-c.start;
    for(const p of ['x','y','w','h','feather','angle']){const v=s[p];if(!Array.isArray(v))continue;const list=pts(v);m[p]=list[0][1];
      ks['mask.'+p]=list.map(([q,val],i)=>{const row=[r6(off+q*d),r6(val)];if(i<list.length-1&&w.cv!=='linear')row.push(w.cv);return row;});}
    c.mask=m;c.keys=ks;}

  // ---------- 画面特效 ----------
  // 片段上的 effects：[{kind, amount 强度 0 到 1（不写 0.5）, from 从片段第几秒开始（不写 0）, len 持续几秒（不写：一下子的那几种用自己的长度，别的到片段结尾）}]，最多 8 个，按先后叠。
  // 每一种展开成：关键帧偏移（x、y 加，scale 乘，brightness、blur、opacity 加），调色的固定值（加在原来的上面），叠在这一段上面的层（纯色光、复制的画面）。
  // 转场以后再展开（作用在转场切出来的每一截上），所以特效跟着转场一起动、一起渐隐。
  const FX_GROUPS=[['motion','动感'],['light','光影'],['retro','复古'],['blur','模糊'],['split','分屏'],['film','电影'],['nature','自然'],['frame','边框']];
  const FX_INFO={shake:['抖动','motion'],heartbeat:['心跳','motion'],'zoom-punch':['冲击放大','motion'],flash:['闪光','motion'],strobe:['频闪','motion'],glitch:['信号故障','motion'],
    glow:['柔光','light'],'light-leak':['漏光','light'],bokeh:['光斑','light'],
    film:['胶片','retro'],bw:['黑白','retro'],vhs:['老录像','retro'],vignette:['暗角','retro'],
    blur:['模糊','blur'],'blur-in':['由糊变清','blur'],
    split2:['二分屏','split'],split3:['三分屏','split'],split4:['四分屏','split'],mirror:['对称镜像','split'],
    letterbox:['宽银幕','film'],
    // 补的 15 种（画面特效补到 30 种以上）
    'slow-zoom':['缓慢推近','motion'],'pull-back':['缓慢拉远','motion'],swing:['摇摆','motion'],bounce:['弹跳','motion'],flicker:['忽明忽暗','motion'],'scan-line':['扫描线','motion'],
    ghost:['重影','light'],spotlight:['聚光灯','light'],neon:['霓虹光','light'],'fade-black':['渐暗','light'],
    'old-photo':['老照片','retro'],split9:['九宫格','split'],'split-v':['上下分屏','split'],snow:['飘雪','nature'],'frame-white':['白边框','frame']};
  const BURST={'zoom-punch':0.5,flash:0.45,'blur-in':0.9};   // 一下子的那几种默认多长
  const RANDOM=['shake','glitch','film','vhs'];   // 照 seed 出随机数的那几种（build 里用 R() 的）
  // 特效模板：几样特效配好的一套（展开成 effects 列表，剪辑页里还能一个个改、删）。每样 [种类, 强度, 长度（不写到片段结尾）]，和 plugins/cut/fx.py 一样
  const TEMPLATES={'tpl-hype':['震撼冲击','motion',[['zoom-punch',0.7],['flash',0.6],['shake',0.45,0.6]]],'tpl-beat':['卡点','motion',[['flash',0.7],['zoom-punch',0.5]]],
    'tpl-game':['游戏故障','motion',[['glitch',0.6],['shake',0.3],['strobe',0.3]]],
    'tpl-memory':['回忆','mood',[['film',0.55],['glow',0.4],['vignette',0.5]]],'tpl-suspense':['悬疑','mood',[['bw',0.6],['vignette',0.75],['heartbeat',0.4]]],
    'tpl-dream':['梦幻','mood',[['glow',0.65],['bokeh',0.5],['blur-in',0.6]]],
    'tpl-cinema':['电影感','film',[['letterbox',0.5],['vignette',0.4],['film',0.25]]],'tpl-retro':['复古录像','film',[['vhs',0.6],['vignette',0.45]]],
    'tpl-vlog':['清新日常','daily',[['light-leak',0.45],['glow',0.25]]]};
  const TPL_GROUPS=[['motion','动感'],['mood','情绪'],['film','电影'],['daily','日常']];
  const tplEffects=n=>TEMPLATES[n]?TEMPLATES[n][2].map(([kind,amount,len])=>Object.assign({kind},amount===0.5?{}:{amount},len?{len}:{})):[];
  function cleanEffects(v,bad){if(!Array.isArray(v))return null;const out=[];
    for(const e of v.slice(0,8)){if(!e||typeof e!=='object'||!FX_INFO[e.kind]){if(bad)bad('特效「'+String(e&&e.kind).slice(0,20)+'」认不出，没用');continue;}
      const o={kind:e.kind};const a=typeof e.amount==='number'&&Number.isFinite(e.amount)?r6(clamp(e.amount,0,1)):0.5;if(a!==0.5)o.amount=a;
      if(typeof e.from==='number'&&Number.isFinite(e.from)&&r6(e.from))o.from=r6(clamp(e.from,-3600,3600));   /* 负的：这一段是分割出来的，特效在它开头之前就开始了，接着原来的进度走 */if(typeof e.len==='number'&&e.len>0&&Number.isFinite(e.len))o.len=r6(clamp(e.len,0.05,3600));if(e.whole===true)o.whole=true;if(typeof e.seed==='string'&&e.seed)o.seed=e.seed.slice(0,120);out.push(o);}
    return out.length?out:null;}
  // 照种子出的 0 到 1 的随机数（同一段每次展开一样）
  function rng(seed){let s=0;for(const ch of String(seed))s=(s*31+ch.charCodeAt(0))|0;s=s||1;return ()=>{s^=s<<13;s^=s>>>17;s^=s<<5;return ((s>>>0)%100000)/100000;};}
  const steps=(t0,t1,rate,max)=>{const n=Math.max(2,Math.min(max||60,Math.round((t1-t0)*rate)+1));return Array.from({length:n},(_,i)=>t0+(t1-t0)*i/(n-1));};
  // 一种特效在 [t0,t1]（片段里的秒）上要做什么。回 {keys:{属性:[[秒,偏移],...]}, set:{调色:加多少}, layers:[层]}
  function build(kind,a,t0,t1,ar,seed){const L=t1-t0,R=rng(seed),k={},set={},layers=[];
    const jit=(amp,rate)=>{const ts=steps(t0,t1,rate,60);k.x=ts.map((t,i)=>[t,i===0||i===ts.length-1?0:(R()*2-1)*amp]);k.y=ts.map((t,i)=>[t,i===0||i===ts.length-1?0:(R()*2-1)*amp*ar]);
      k.scale=[[t0,1],[Math.min(t1,t0+0.05),1+amp*1.6],[Math.max(t0,t1-0.05),1+amp*1.6],[t1,1]];};
    switch(kind){
      case 'shake':jit(0.01+0.045*a,14);break;
      case 'heartbeat':{const P=0.85,amp=0.04+0.1*a;k.scale=[[t0,1]];for(let t=t0;t+P*0.5<=t1+1e-6;t+=P)k.scale.push([t+0.08,1+amp],[t+0.22,1],[t+0.32,1+amp*0.55],[t+0.5,1]);break;}
      case 'zoom-punch':{const s=1.1+0.25*a;k.scale=[[t0,1],[t0+L*0.18,s,'out'],[t1,1]];k.scale[0].push('out');break;}
      case 'flash':layers.push({solid:'#ffffff',opacity:1,keys:{opacity:[[t0,0.45+0.5*a,'out'],[t1,0]]}});break;
      case 'strobe':{const P=0.16,hi=0.3+0.55*a,op=[];for(let t=t0;t<t1-1e-6;t+=P){const m=Math.min(t1,t+P/2);op.push([t,hi],[m-0.001,hi],[m,0],[Math.min(t1,t+P)-0.001,0]);}op.push([t1,0]);
        layers.push({solid:'#ffffff',opacity:1,keys:{opacity:op}});break;}
      case 'glitch':{const amp=0.03+0.07*a,bursts=[];for(let t=t0+0.15;t<t1-0.14;t+=0.45+R()*0.5)bursts.push(t);   // 每一下最长 0.13 秒，在结尾前做完
        k.x=[[t0,0]];for(const b of bursts){k.x.push([b,0],[b+0.02,(R()*2-1)*amp],[b+0.07,(R()*2-1)*amp],[b+0.12,0]);}k.x.push([t1,0]);
        for(let n=0;n<2;n++){const op=[[t0,0]];for(const b of bursts){const s=b+R()*0.04;op.push([s,0],[s+0.001,1],[s+0.09,1],[s+0.091,0]);}op.push([t1,0]);
          layers.push({dup:true,x:(n?-1:1)*(0.04+0.08*a),mask:{shape:'rect',x:0.5,y:0.15+R()*0.7,w:1,h:0.05+R()*0.08,feather:0},keys:{opacity:op}});}
        break;}
      case 'glow':layers.push({dup:true,blur:0.45+0.45*a,blend:'screen',opacity:0.3+0.45*a});break;
      // 漏光、光斑：蒙版不动（导出只算一帧），整层挪。层刚好包住那团光，蒙版中心在层中间；层的 x、y 是光团中心在画布上的位置（1 是半个画布，y 往上为正）。
      // 不让蒙版在画布上挪：那样导出要每一帧逐像素重算，很慢
      case 'light-leak':layers.push(blob('#ff8c3a',0.35+0.5*a,0.95,1,1,[[t0,-0.35,'in_out'],[t1,1.35]],[[t0,0.25],[t1,0.6]]));break;
      case 'bokeh':for(const [c,x0,y0,dx,dy,s] of [['#fff1c9',0.18,0.3,0.12,0.08,0.16],['#ffd08a',0.72,0.22,-0.1,0.12,0.11],['#d9f0ff',0.55,0.75,0.08,-0.1,0.2]])
          layers.push(blob(c,0.25+0.5*a,s,s*ar,0.85,[[t0,x0],[t1,x0+dx]],[[t0,y0],[t1,y0+dy]]));break;
      case 'film':Object.assign(set,{fade:0.15+0.25*a,grain:0.25+0.45*a,vignette:0.2+0.35*a,temperature:0.12+0.1*a,saturation:-0.15-0.2*a});
        layers.push({solid:'#000000',opacity:1,keys:{opacity:steps(t0,t1,9,60).map((t,i,arr)=>[t,i===0||i===arr.length-1?0:R()*0.09*(0.5+a)])}});break;   // 胶片的明暗闪烁：一层黑，不透明度轻轻跳
      case 'bw':Object.assign(set,{saturation:-1,contrast:0.05+0.2*a});break;
      case 'vhs':Object.assign(set,{saturation:0.1+0.15*a,tint:0.08+0.1*a,temperature:-0.1,grain:0.35+0.4*a,fade:0.1+0.15*a,sharpen:0});jit(0.004+0.008*a,10);break;
      case 'vignette':set.vignette=0.3+0.6*a;break;
      case 'blur':k.blur=[[t0,0.25+0.6*a],[t1,0.25+0.6*a]];break;
      case 'blur-in':k.blur=[[t0,0.5+0.5*a,'out'],[t1,0]];break;
      case 'split2':for(const x of [-0.5,0.5])layers.push({dup:true,x,mask:{shape:'rect',x:0.5,y:0.5,w:0.5,h:1,feather:0}});break;
      case 'split3':for(const x of [-2/3,0,2/3])layers.push({dup:true,x,mask:{shape:'rect',x:0.5,y:0.5,w:1/3,h:1,feather:0}});break;
      case 'split4':for(const [x,y] of [[-0.5,0.5],[0.5,0.5],[-0.5,-0.5],[0.5,-0.5]])layers.push({dup:true,x,y,scale:0.5});break;
      case 'mirror':layers.push({dup:true,flip:true,mask:{shape:'linear',angle:-90,x:0.5,y:0.5,w:1,h:1,feather:0}});break;
      case 'letterbox':{const h=0.07+0.08*a;for(const y of [h/2,1-h/2])layers.push({solid:'#000000',opacity:1,mask:{shape:'rect',x:0.5,y,w:1.02,h,feather:0}});break;}
      case 'slow-zoom':k.scale=[[t0,1],[t1,1.06+0.14*a]];break;
      case 'pull-back':k.scale=[[t0,1.08+0.14*a],[t1,1]];break;
      case 'swing':{const P=1.4,amp=1.5+3.5*a,ts=steps(t0,t1,8,240);k.rotation=ts.map((t,i)=>[t,i===0||i===ts.length-1?0:amp*Math.sin(2*Math.PI*(t-t0)/P)]);
        const z=1+amp*0.012;k.scale=[[t0,1],[Math.min(t1,t0+0.15),z],[Math.max(t0,t1-0.15),z],[t1,1]];break;}   // 转起来四角会露底：放大一点盖住
      case 'bounce':{const P=0.6,amp=0.03+0.06*a;k.y=[[t0,0]];for(let t=t0;t+P<=t1+1e-6;t+=P)k.y.push([t+P*0.45,amp,'out'],[t+P,0,'in']);k.y.push([t1,0]);
        k.y=k.y.filter((r,i,arr)=>i===0||r[0]-arr[i-1][0]>1e-4);break;}
      case 'flicker':{const ts=steps(t0,t1,7,120);k.brightness=ts.map((t,i)=>[t,i===0||i===ts.length-1?0:-(0.08+0.32*a)*R()*(R()<0.35?2:1)]);break;}
      case 'scan-line':{const P=1.3,my=[];set.saturation=-0.1;   // 一层：亮线从上扫到下，到底立刻回到顶上再扫（一条锯齿状的 mask.y）
        for(let s=t0;s<t1-0.05;s+=P){const e=Math.min(t1,s+P);my.push([s,-0.02],[Math.max(s+0.002,e-0.001),-0.02+1.04*(Math.max(s+0.002,e-0.001)-s)/P]);}
        layers.push({solid:'#bff6ff',blend:'screen',opacity:0.35+0.45*a,mask:{shape:'rect',x:0.5,y:-0.02,w:1.02,h:0.012+0.01*a,feather:0},keys:{'mask.y':my}});break;}
      case 'ghost':for(const [dx,op] of [[0.025+0.05*a,0.38+0.3*a],[-(0.012+0.025*a),0.25+0.2*a]])layers.push({dup:true,x:dx,blend:'screen',opacity:op});break;
      case 'spotlight':layers.push({solid:'#000000',opacity:0.55+0.4*a,mask:{shape:'ellipse',x:0.35,y:0.45,w:0.62,h:0.62*ar,feather:0.6,invert:true},keys:{'mask.x':[[t0,0.35,'in_out'],[t1,0.62]]}});break;
      case 'neon':for(const [c,x0,y0,ph] of [['#ff2bd6',0.12,0.3,0],['#20e0ff',0.88,0.7,0.5]]){const k0=0.3+0.45*a,op=steps(t0,t1,6,90).map((t,i)=>[t,k0*(0.65+0.35*Math.sin(2*Math.PI*((t-t0)/1.6+ph)))]);
          layers.push({solid:c,blend:'screen',opacity:1,mask:{shape:'ellipse',x:x0,y:y0,w:0.9,h:0.9*ar,feather:1},keys:{opacity:op}});}break;
      case 'fade-black':layers.push({solid:'#000000',opacity:1,keys:{opacity:[[t0,0,'in'],[t1,0.75+0.25*a]]}});break;
      case 'old-photo':Object.assign(set,{saturation:-0.65-0.3*a,temperature:0.3+0.2*a,fade:0.2+0.2*a,grain:0.3+0.3*a,vignette:0.35+0.3*a,contrast:-0.05});break;
      case 'split9':for(const y of [-2/3,0,2/3])for(const x of [-2/3,0,2/3])layers.push({dup:true,x,y,scale:1/3});break;
      case 'split-v':for(const y of [0.5,-0.5])layers.push({dup:true,y,mask:{shape:'rect',x:0.5,y:0.5,w:1,h:0.5,feather:0}});break;
      case 'snow':{const op=0.55+0.4*a;for(let i=0;i<8;i++){const x0=(i+0.5)/8+(R()-0.5)*0.05,s=0.008+0.016*R()*(0.6+a),P=2.4+2*R(),ph=R()*P,drift=(R()-0.5)*0.08,mx=[],my=[];
          for(let t=t0-ph;t<t1;t+=P){const s0=Math.max(t0,t),e=Math.max(s0+0.002,Math.min(t1,t+P)-0.001),f0=(s0-t)/P,f1=(e-t)/P;mx.push([s0,x0+drift*f0],[e,x0+drift*f1]);my.push([s0,-0.03+1.06*f0],[e,-0.03+1.06*f1]);}
          const de=l=>l.filter((r,i,arr)=>i===0||r[0]-arr[i-1][0]>1e-4);
          layers.push({solid:'#ffffff',blend:'screen',opacity:op,mask:{shape:'ellipse',x:x0,y:-0.03,w:s,h:s*ar,feather:0.5},keys:{'mask.x':de(mx),'mask.y':de(my)}});}break;}
      case 'frame-white':{const t=0.02+0.03*a;for(const m of [{x:t/2,y:0.5,w:t,h:1.02},{x:1-t/2,y:0.5,w:t,h:1.02},{x:0.5,y:t*ar/2,w:1.02,h:t*ar},{x:0.5,y:1-t*ar/2,w:1.02,h:t*ar}])
          layers.push({solid:'#ffffff',opacity:1,mask:Object.assign({shape:'rect',feather:0},m)});break;}
    }
    // 关键帧时间不倒退（频闪、故障最后一下贴着结尾时会多出一个早一点的点）
    const mono=list=>{let w=0;for(const r of list)if(!w||r[0]>=list[w-1][0])list[w++]=r;list.length=w;};
    for(const list of Object.values(k))mono(list);for(const L of layers)for(const list of Object.values(L.keys||{}))mono(list);
    return {keys:k,set,layers};}
  // 一团光：w、h 是光团占画布宽、高的几成，xs、ys 是光团中心（画布上 0 到 1，y 往下）的关键帧
  function blob(color,opacity,w,h,feather,xs,ys){const S=Math.max(w,h);
    return {solid:color,blend:'screen',opacity,scale:S,mask:{shape:'ellipse',x:0.5,y:0.5,w:w/S,h:h/S,feather},keys:{x:xs.map(r=>[r[0],r6(2*(r[1]-0.5)),...r.slice(2)]),y:ys.map(r=>[r[0],r6(1-2*r[1]),...r.slice(2)])}};}
  const NEUTRAL={x:0,y:0,scale:1,rotation:0,brightness:0,blur:0,opacity:0};
  const GRADE_SET={saturation:[-1,1],contrast:[-1,1],brightness:[-1,1],fade:[0,1],grain:[0,1],vignette:[-1,1],temperature:[-1,1],tint:[-1,1],sharpen:[0,1]};
  // 偏移表 list（片段里的秒，带曲线）在 u 这一刻的值
  function offAt(list,u,interp,prop){if(!list.length||u<list[0][0]-1e-6||u>list[list.length-1][0]+1e-6)return NEUTRAL[prop];if(u<=list[0][0])return list[0][1];if(u>=list[list.length-1][0])return list[list.length-1][1];return interp(list,u,prop);}
  // 把偏移并进 q 已有的值（q 自己、转场加的关键帧都留着）：在两边关键帧的时刻上取值相加（scale 相乘），q 原来那段有曲线的地方每 0.05 秒补一个点
  function mergeKeys(q,prop,list,o0,H){const a=q.start,b=q.start+q.duration,own=q.keys&&q.keys[prop];const ts=new Set();
    for(const [t] of list){const at=t+o0;if(at>a-1e-6&&at<b+1e-6)ts.add(H.r6(at-a));}
    if(list.length)for(const at of [list[0][0]+o0-0.001,list[list.length-1][0]+o0+0.001])if(at>a&&at<b)ts.add(H.r6(at-a));   // 特效前后各补一个原样的点，不让它提前、拖后渐变
    for(let i=0;i+1<list.length;i++)if(list[i][2])for(let t=list[i][0]+0.05;t<list[i+1][0];t+=0.05){const at=t+o0;if(at>a&&at<b)ts.add(H.r6(at-a));}   // 带缓动的一段每 0.05 秒取一个点，切开以后两截还是同一条曲线
    if(!ts.size&&!(list.length&&list[0][0]+o0<a&&list[list.length-1][0]+o0>b))return;
    ts.add(0);ts.add(H.r6(q.duration));
    if(own)for(let i=0;i<own.length;i++){ts.add(own[i][0]);if(own[i][2]&&i+1<own.length)for(let t=own[i][0]+0.05;t<own[i+1][0];t+=0.05)ts.add(H.r6(t));}
    const rows=[...ts].filter(t=>t>=-1e-6&&t<=q.duration+1e-6).sort((x,y)=>x-y).map(t=>{const base=H.valueAt(q,prop,a+t),off=offAt(list,a+t-o0,H.interp,prop);
      const v=prop==='scale'?base*off:base+off;return [H.r6(t),H.r6(clamp(v,...(RANGE[prop]||[0,1])))];});
    // 硬切的那几种（频闪、故障）前后两个点只差 0.001 秒：留着，别的挨得太近的去掉
    q.keys=q.keys||{};q.keys[prop]=rows.filter((r,i)=>i===0||r[0]-rows[i-1][0]>0.0005);}
  // 一层叠在这一截上面的东西。len：原片段的长度
  function layerFor(q,spec,t0,t1,o0,idx,H,len){
    // 不带不透明度关键帧的层（分屏、镜像、柔光、宽银幕、光斑）：从片段开头起的，转场往前拉长的那半截也带着；到片段结尾的，往后拉长的那半截也带着。
    // 只从原片段开头才有的话，转场到切点时会整块蹦出来。闪光、频闪这种带不透明度关键帧的照旧只在原片段里
    const hold=!(spec.keys&&spec.keys.opacity);
    let a=Math.max(q.start,t0+o0),b=Math.min(q.start+q.duration,t1+o0);
    if(hold&&t0<=1e-6)a=Math.min(a,q.start);if(hold&&t1>=len-1e-6)b=Math.max(b,q.start+q.duration);
    if(b-a<=1e-4)return null;
    const tw=TW.get(q);let fade=false;   // 这一截在蒙版转场的窗口里：层自己有蒙版的没法和转场蒙版叠，跟着转场的进度渐显（进来）、渐隐（出去）
    let n;if(spec.dup){n=H.piece(q,'video',a-q.start,b-q.start);delete n.effects;delete n.fx_t0;n.volume=0;n.fade_in=0;n.fade_out=0;
      if(spec.flip)n.flip_h=!n.flip_h;if(spec.blend)n.blend=spec.blend;
      // 模糊加、不透明度乘：这一截自己打了关键帧（由糊变清、渐显）的，每个关键帧上都加、都乘，不然柔光层跟着关键帧走成清晰的、100% 的
      const each=(p,f)=>{if(n.keys&&n.keys[p])n.keys[p]=n.keys[p].map(r=>[r[0],H.r6(f(r[1])),...r.slice(2)]);};
      if(spec.blur){n.blur=H.r6(clamp((n.blur||0)+spec.blur,0,1));each('blur',v=>clamp(v+spec.blur,0,1));}
      if(spec.opacity!=null){n.opacity=H.r6(n.opacity*spec.opacity);each('opacity',v=>v*spec.opacity);}
      if(spec.scale){n.scale=n.scale*spec.scale;n.x=(n.x||0)*spec.scale;n.y=(n.y||0)*spec.scale;if(n.keys)for(const p of ['scale','x','y'])if(n.keys[p])n.keys[p]=n.keys[p].map(r=>[r[0],H.r6(r[1]*spec.scale),...r.slice(2)]);}
      for(const p of ['x','y']){const d=spec[p]||0;if(!d)continue;n[p]=H.r6((n[p]||0)+d);if(n.keys&&n.keys[p])n.keys[p]=n.keys[p].map(r=>[r[0],H.r6(r[1]+d),...r.slice(2)]);}
      if(spec.mask){fade=!!tw;n.mask=Object.assign({invert:false},spec.mask);if(n.keys)for(const p of Object.keys(n.keys))if(p.startsWith('mask.'))delete n.keys[p];}}
    else{n={id:'',start:a,duration:b-a,media:'',solid:spec.solid,in:0,speed:1,volume:0,fade_in:0,fade_out:0,x:0,y:0,scale:spec.scale||1,rotation:0,opacity:spec.opacity,flip_h:false,flip_v:false,freeze:true,
      blend:spec.blend,mask:spec.mask?Object.assign({invert:false},spec.mask):undefined,alpha_in:q.alpha_in&&Math.abs(a-q.start)<1e-6?q.alpha_in:undefined,alpha_out:q.alpha_out&&Math.abs(b-q.start-q.duration)<1e-6?q.alpha_out:undefined};
      if(tw&&spec.mask)fade=true;
      else if(tw&&q.mask){n.mask=Object.assign({},q.mask);const ks={};for(const [p,list] of Object.entries(q.keys||{}))if(p.startsWith('mask.'))ks[p]=list.map(r=>[H.r6(r[0]-(a-q.start)),r[1],...r.slice(2)]);if(Object.keys(ks).length)n.keys=ks;}}   // 纯色层没有自己的蒙版：直接用转场的蒙版
    if(!n.blend)delete n.blend;if(!n.mask)delete n.mask;if(n.alpha_in===undefined)delete n.alpha_in;if(n.alpha_out===undefined)delete n.alpha_out;
    n.id=q.id+'~fx'+idx;n.start=H.r6(a);n.duration=H.r6(b-a);
    if(fade){const D=tw.t1-tw.t0,at=t=>clamp((t-tw.t0)/D,0,1);
      // 跟转场同一条曲线；这一截只占窗口的一部分时（定格补头那一截和后面那一截分开了）接着曲线的那一部分走，两截接得上（和 model.js 的 piece 同一套写法）
      const cv=tw.cv&&tw.cv!=='linear'&&H.curve?tw.cv:null,E=x=>cv?H.curve(cv,x):x;
      for(const k of ['alpha_in_from','alpha_in_curve','alpha_in_part','alpha_out_to','alpha_out_curve','alpha_out_part'])delete n[k];
      if(tw.side===1){n.alpha_in=H.r6(tw.t1-a);const f=at(a);if(cv)n.alpha_in_curve=cv;if(f>1e-6){n.alpha_in_from=H.r6(E(f));if(cv)n.alpha_in_part=H.r6(f);}}
      else{n.alpha_out=H.r6(b-tw.t0);const f=at(b);if(cv)n.alpha_out_curve=cv;if(f<1-1e-6){n.alpha_out_to=H.r6(1-E(f));if(cv)n.alpha_out_part=H.r6(f);}}}
    if(spec.keys){n.keys=n.keys||{};for(const [p,list] of Object.entries(spec.keys)){const off=o0-n.start;
      n.keys[p]=list.map(r=>[H.r6(r[0]+off),p==='opacity'?H.r6(r[1]*(spec.opacity!=null?spec.opacity:1)*(n.opacity||1)):r[1],...r.slice(2)]);if(p==='opacity')n.opacity=1;}}
    return n;}
  // flatten 最后一步：每条画面轨上带 effects 的每一截，并进关键帧和调色，叠的层放在紧挨着它上面的轨。H：model.js 的 valueAt、interp、piece、r6
  function applyEffects(tracks,ar,H){const out=[];
    for(const t of tracks){if(t.kind!=='video'||!t.clips.some(c=>c.effects)){out.push(t);continue;}const over=[];
      for(const q of t.clips){if(!q.effects)continue;const o0=typeof q.fx_t0==='number'?q.fx_t0:q.start,len=typeof q.fx_len==='number'?q.fx_len:q.duration;let li=0;
        // 两遍：先把每一种的关键帧、调色都并进这一截，再建叠的层（复制的画面要带上全部特效，「先分屏再加黑白」也是黑白的分屏）
        const built=[];
        q.effects.forEach((e,ei)=>{const a=e.amount==null?0.5:e.amount,t0=e.whole?e.from||0:Math.min(e.from||0,Math.max(0,len-0.05)),t1=Math.min(e.whole?Infinity:len,e.len||BURST[e.kind]?t0+(e.len||BURST[e.kind]):len);   /* whole：分割出来的这一截只露出特效的前一部分，照原来的起点和长度展开 */if(!(t1-t0>0.02))return;
          const r=build(e.kind,a,t0,t1,ar,e.seed||(q.fx_id||q.id)+'|'+ei+'|'+e.kind);   // seed：切开的片段沿用原片段的随机数
          if(q.solid){r.set={};r.keys={x:r.keys.x,y:r.keys.y,scale:r.keys.scale};}
          for(const [p,list] of Object.entries(r.keys))if(list&&list.length)mergeKeys(q,p,list,o0,H);
          for(const [p,v] of Object.entries(r.set)){const base=typeof q[p]==='number'?q[p]:0;const nv=H.r6(clamp(base+v,...GRADE_SET[p]));if(nv)q[p]=nv;else delete q[p];}
          built.push([r,t0,t1]);});
        for(const [r,t0,t1] of built)for(const L of r.layers){if(L.dup&&q.solid)continue;const n=layerFor(q,L,t0,t1,o0,li,H,len);if(n){(over[li]||(over[li]=[])).push(n);}li++;}
        delete q.effects;delete q.fx_t0;delete q.fx_len;delete q.fx_id;}
      out.push(t);over.forEach((cs,i)=>{if(cs&&cs.length)out.push({id:t.id+'~fx'+i,kind:'video',name:'',muted:true,hidden:t.hidden,locked:false,clips:cs.sort((x,y)=>x.start-y.start)});});}
    return out;}

  const api={BLUR_K,TRANS_INFO,TRANS_GROUPS,NEW_TRANS,trans,isTrans,transKeys,transFade,transLight,transMask,maskParts,FX_INFO,FX_GROUPS,TEMPLATES,TPL_GROUPS,BURST,RANDOM,cleanEffects,applyEffects,build,tplEffects};
  root.CutFx=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window!=='undefined'?window:globalThis);
