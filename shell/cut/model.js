// 时间线的数据和改法（页面和主进程都用，node 测试也直接 require）。格式说明见 时间线格式.md。
// 时间一律用秒；同一条轨上的片段按开始时间排好、互不重叠。所有改法都返回新的文档，不改传进来的那份（撤销靠存旧的那份）。
(function(root){
  'use strict';
  const FORMAT='creator-timeline',VERSION=1;
  const ABOUT='小薇的时间线文件。时间单位是秒；start 是片段在时间线上的开始，duration 是在时间线上占多长，in 是从素材的第几秒开始用，speed 是变速倍数（素材用掉的长度 = duration × speed）。'+
    'x、y 是画面中心偏离画布中心多少，向右、向上为正，1 等于半个画布宽（高）；scale 是在「整个放进画布」的大小上再放大多少倍。轨道里排在前面的画在下面，文字轨画在所有画面轨上面。'+
    'keys 是关键帧 {属性:[[片段里的第几秒,值],...]}，默认按直线插值，关键帧第 3 个位置写曲线名（linear、in、out、in_out、power_up、power_down）时，它到下一个关键帧按这条曲线走；fade_in、fade_out、alpha_in、alpha_out 可以配 *_curve 写同样的曲线名；transition 放在分割点前一段上，管它和紧挨着的下一段（dissolve 叠化、black 闪黑、white 闪白、wipe-left 向左擦除等，全部种类见 cut style list transition）；effects 是画面片段上的特效列表（全部种类见 cut fx list）；post_off 是这一集里用户选了用原片的视频后期段。'+
    '改完把 revision 加 1、updated_by 写你的名字、changes 里加一句改了什么；软件里开着这一集时会自动读到你的改动。';
  const KINDS=['video','audio','text'];
  const EPS=1e-6;
  const num=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
  const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
  const r6=v=>Math.abs(v)<4e9||!Number.isFinite(v*1e6)?Math.round(v*1e6)/1e6:v;   // 四十亿以上本来就存不下六位小数，再四舍五入每次都会飘一点
  const str=(v,d)=>typeof v==='string'?v:d;
  const bool=v=>v===true;
  let seq=0;
  function uid(prefix){seq=(seq+1)%1e6;return (prefix||'c')+Date.now().toString(36).slice(-5)+Math.random().toString(36).slice(2,6)+seq.toString(36);}
  const COLOR=/^#[0-9a-fA-F]{6}$/;
  const color=(v,d)=>typeof v==='string'&&COLOR.test(v)?v.toLowerCase():d;
  const LIMITS={speed:[0.1,10],volume:[0,4],scale:[0.01,20],size:[1,200],fade:[0,600]};
  // 曲线：把进度 p（0 到 1）换成 E(p)。只有这六种，别的名字算写错
  const CURVES=['linear','in','out','in_out','power_up','power_down'];
  // 横坐标是 1/3 和 2/3，曲线参数就是时间进度。只接受两个有限的纵坐标。
  function handles(name){
    if(typeof name!=='string'||!name.startsWith('bezier:'))return null;
    const m=/^bezier:(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?):(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$/.exec(name);
    return m?[Number(m[1]),Number(m[2])]:null;
  }
  function curve(name,p){p=Math.min(1,Math.max(0,p));switch(name){case 'in':return p*p*p;case 'out':return 1-Math.pow(1-p,3);case 'in_out':return p<0.5?4*p*p*p:1-4*Math.pow(1-p,3);
    case 'power_up':return Math.sin(Math.PI*p/2);case 'power_down':return 1-Math.cos(Math.PI*p/2);default:{
      const h=handles(name);return h?p*(3*(1-p)*((1-p)*h[0]+p*h[1])+p*p):p;
    }}}
  // 曲线的一截：原来那条曲线从 p0 到 p1 的那一截，重新拉满到 0 到 1（切开前后每一刻的值不变）
  function part(name,p0,p1,s){s=Math.min(1,Math.max(0,s));if(!name||name==='linear')return s;p0=p0==null?0:p0;p1=p1==null?1:p1;const e0=curve(name,p0),e1=curve(name,p1);
    return e1-e0>1e-12?(curve(name,p0+(p1-p0)*s)-e0)/(e1-e0):s;}
  // 读文件时写错的地方记在这里（normalize 开始时清空，交回 dropped），照实报，不悄悄当成匀速
  let BAD=null;const bad=w=>{if(BAD&&BAD.length<50)BAD.push(w);};
  const curveOk=v=>typeof v==='string'&&CURVES.includes(v);
  // 关键帧能动的属性（各类片段各自能用哪几样），和每样的取值范围
  const KEYABLE={video:['x','y','scale','rotation','opacity','volume'],audio:['volume'],text:['x','y','scale','rotation','opacity']};
  const KEYRANGE={x:[-50,50],y:[-50,50],scale:LIMITS.scale,rotation:[-36000,36000],opacity:[0,1],volume:LIMITS.volume,blur:[0,1]};
  KEYABLE.video.push('blur');   // 模糊：0 到 1，1 是标准差为这一层高度的 5%
  // 运动转场：前后两段像叠化一样在分割点前后各多放半个转场、叠在一起，各自在这段里挪、缩放、转。表里每样属性写 [出去那段 从,到]、[进来那段 从,到]；
  // x、y 是加在原位置上的（1 是半个画布，画面放大过的按放大倍数走远一点），scale 乘在原大小上，rotation 加在原角度上。fade：上面那段同时渐隐或渐显。这一段那样属性自己打了关键帧时不动它，只剩叠化。
  const MOVES={'push-left':{x:[[0,-2],[2,0]]},'push-right':{x:[[0,2],[-2,0]]},'push-up':{y:[[0,2],[-2,0]]},'push-down':{y:[[0,-2],[2,0]]},
    'zoom-in':{scale:[[1,1.8],[0.6,1]],fade:1,curve:['in','out']},'zoom-out':{scale:[[1,0.55],[1.7,1]],fade:1,curve:['in','out']},
    'spin':{rotation:[[0,180],[-180,0]],scale:[[1,0.35],[0.35,1]],fade:1},'swing':{rotation:[[0,-12],[12,0]],scale:[[1,1.15],[1.15,1]],fade:1}};
  // 转场和特效（fx.js）：只拷了 model.js 的地方（测试副本）没有 fx.js，就只有上面这些
  const FX=root.CutFx||(()=>{try{return typeof module!=='undefined'&&typeof require==='function'?require('./fx.js'):null;}catch{return null;}})();
  const TRANS=['dissolve','black','white',...Object.keys(MOVES),...(FX?FX.NEW_TRANS.filter(k=>!MOVES[k]):[])];
  // 蒙版也能打关键帧：mask.x、mask.y、mask.w、mask.h、mask.feather、mask.angle，没打的那一样照 mask 里写的
  const MASK_KEYS={'mask.x':[0,1],'mask.y':[0,1],'mask.w':[0.01,1],'mask.h':[0.01,1],'mask.feather':[0,1],'mask.angle':[-360,360]};
  KEYABLE.video.push(...Object.keys(MASK_KEYS));Object.assign(KEYRANGE,MASK_KEYS);
  // 花字的额外画法，文字片段的 fx，都可以不写：fill2 字从上到下渐变到的颜色；stroke2、stroke2_width 描边外面再一圈；depth、depth_color 往右下的立体厚度；glow、glow_size 发光。画法在 text.js 的 fxUnder。
  function fxOf(f){if(!f||typeof f!=='object')return null;const o={};for(const k of ['fill2','stroke2','depth_color','glow']){const v=color(f[k],null);if(v)o[k]=v;}
    for(const k of ['stroke2_width','depth','glow_size']){const v=r6(clamp(num(f[k],0),0,1));if(v>0)o[k]=v;}
    // 关键词高亮：hl 是要突出的词，几个用 | 分开；hl_color 词的颜色，hl_bg 词后面荧光笔的颜色，hl_line 为 true 时词下面画一道线（颜色用 hl_bg，没有就用 hl_color）
    const hl=typeof f.hl==='string'?Array.from(f.hl).slice(0,200).join(''):'';if(hl.trim()){o.hl=hl;for(const k of ['hl_color','hl_bg']){const v=color(f[k],null);if(v)o[k]=v;}if(f.hl_line===true)o.hl_line=true;}
    return Object.keys(o).length?o:null;}
  const overlaps=k=>k==='dissolve'||!!MOVES[k]||!!(FX&&FX.isTrans(k));
  function moveIn(p,k,side,at,d,own){const m=MOVES[k];if(!m)return;const ks=p.keys||{};
    for(const prop of ['x','y','scale','rotation']){if(!m[prop]||(own&&own[prop]&&own[prop].length))continue;const b=prop==='scale'?num(p.scale,1):num(p[prop],0),far=Math.max(1,num(p.scale,1));
      const [f,t]=m[prop][side].map(v=>r6(prop==='scale'?b*v:b+v*(prop==='rotation'?1:far)));ks[prop]=(ks[prop]||[]).concat([[r6(at),f,(m.curve||['in_out','in_out'])[side]],[r6(at+d),t]]);}
    if(Object.keys(ks).length)p.keys=ks;}
  // 调色参数也能打关键帧（grade.js）；只拷了 model.js 的地方（测试副本）没有 grade.js，就不带调色
  const GR=root.CutGrade||(()=>{try{return typeof module!=='undefined'&&typeof require==='function'?require('./grade.js'):null;}catch{return null;}})();if(GR){KEYABLE.video.push(...GR.KEYS);Object.assign(KEYRANGE,GR.KEYRANGE);}
  // 关键帧：{属性: [[片段里的第几秒, 值], ...]}，按时间排好、同一时刻只留一个；空的属性不写
  // 关键帧还可以带曲线：[t, v, 曲线] 或 [t, v, 曲线, p0, p1]。曲线名、p0、p1 写错的，这个关键帧不用，记进 BAD 照实报
  function cleanKeys(kind,k,dur,who){if(!k||typeof k!=='object')return null;const out={};
    for(const p of KEYABLE[kind]){const a=Array.isArray(k[p])?k[p]:[];const seen=new Map();let n=0;
      for(const e of a){n++;if(!Array.isArray(e)||typeof e[0]!=='number'||typeof e[1]!=='number'||!Number.isFinite(e[0])||!Number.isFinite(e[1]))continue;
        if(e.length!==2&&e.length!==3&&e.length!==5){bad((who||'一个片段')+'的 '+p+' 第 '+n+' 个关键帧不是 2、3、5 个数');continue;}
        if(e.length>=3&&!curveOk(e[2])&&!handles(e[2])){bad((who||'一个片段')+'的 '+p+' 第 '+n+' 个关键帧的曲线「'+String(e[2]).slice(0,20)+'」认不出');continue;}
        const p0=r6(e[3]),p1=r6(e[4]);if(e.length===5&&!(typeof e[3]==='number'&&typeof e[4]==='number'&&p0>=0&&p0<p1&&p1<=1)){bad((who||'一个片段')+'的 '+p+' 第 '+n+' 个关键帧的那一截（p0、p1）不对');continue;}
        const t=r6(clamp(e[0],0,dur));const row=[t,clamp(e[1],...KEYRANGE[p])];
        if(e.length>=3&&e[2]!=='linear'){row.push(e[2]);if(e.length===5&&!(p0===0&&p1===1))row.push(p0,p1);}
        seen.set(t,row);}
      if(seen.size){const list=[...seen.values()].sort((x,y)=>x[0]-y[0]);const last=list[list.length-1];if(last.length>2)list[list.length-1]=[last[0],last[1]];out[p]=list;}}
    return Object.keys(out).length?out:null;}
  // 淡入淡出、渐显渐隐的曲线和那一截：linear 不写；写错的照实报，不用
  function cleanRamp(c,out,lenKey,curveKey,partKey,head,who){if(!(out[lenKey]>0))return;const v=c[curveKey];
    if(v!==undefined&&v!==null&&!curveOk(v)){bad((who||'一个片段')+'的 '+curveKey+'「'+String(v).slice(0,20)+'」认不出');return;}
    if(!v||v==='linear')return;out[curveKey]=v;if(c[partKey]===undefined||c[partKey]===null)return;const pv=typeof c[partKey]==='number'?r6(c[partKey]):NaN;
    if(!Number.isFinite(pv)||(head?!(pv>=0&&pv<1):!(pv>0&&pv<=1))){bad((who||'一个片段')+'的 '+partKey+' 不对');return;}
    if(head?pv>0:pv<1)out[partKey]=pv;}
  // 蒙版形状：ellipse 椭圆、rect 矩形、linear 线性（一条线分两半，留线上面那一半）、mirror 镜面（一条横带，带宽是 h）。angle 是蒙版自己转几度（顺时针为正，不写是 0）
  const MASKS=['ellipse','rect','linear','mirror'];
  // 混合模式：这一段怎么和下面已经画好的画面混。正片叠底、滤色、叠加、柔光、强光、变亮、变暗、颜色加深、颜色减淡、线性加深（算式照 W3C 合成规范，剪辑页用画布自带的，导出照同一套算式）
  const BLENDS=['multiply','screen','overlay','soft_light','hard_light','lighten','darken','color_burn','color_dodge','linear_burn'];
  function maskOf(c){const m=c&&c.mask;if(!m||typeof m!=='object'||!MASKS.includes(m.shape))return null;
  const out={shape:m.shape,x:clamp(num(m.x,0.5),0,1),y:clamp(num(m.y,0.5),0,1),w:clamp(num(m.w,1),0.01,1),h:clamp(num(m.h,1),0.01,1),feather:clamp(num(m.feather,0),0,1),invert:m.invert===true};
  const a=r6(clamp(num(m.angle,0),-360,360));if(a)out.angle=a;return out;}
  // 留下几成（0 到 1）。x、y 是这一层里的位置（0 到 1，裁剪以后、翻转旋转以前）；ar 是这一层的宽高比（转角按像素转，不写当 1）。
  // 转角、线性、镜面都按「画面高为 1」的比例算；不转的椭圆、矩形和原来一样
  function maskAlpha(m,x,y,ar){
    ar=ar>0?ar:1;let px=(x-m.x)*ar,py=y-m.y;const a=(m.angle||0)*Math.PI/180;
    if(a){const co=Math.cos(a),si=Math.sin(a);[px,py]=[px*co+py*si,-px*si+py*co];}
    let keep;
    if(m.shape==='linear'){const F=m.feather*0.5;keep=F>0?clamp(0.5-py/F,0,1):Number(py<=0);}
    else{const u=Math.abs(px*2/(m.w*ar)),v=Math.abs(py*2/m.h);
      const r=m.shape==='mirror'?v:m.shape==='rect'?Math.max(u,v):Math.hypot(u,v);
      keep=m.feather>0?clamp((1-r)/m.feather,0,1):Number(r<=1);}
    return m.invert?1-keep:keep;
  }
  // 文字属性：下划线、竖排、字间距、行间距、阴影颜色角度距离模糊。只在写了、不是默认时留，旧文件读进来存回去一个字不变
  const LABELS={red:'#e5484d',orange:'#f76b15',yellow:'#ffc53d',green:'#30a46c',cyan:'#00a2c7',blue:'#3e63dd',purple:'#8e4ec6',pink:'#e93d82',gray:'#8b8d98'};
  function textMore(c,out){if(c.underline===true)out.underline=true;if(c.vertical===true)out.vertical=true;
    const n=(k,lo,hi)=>{const v=c[k];if(typeof v==='number'&&Number.isFinite(v))out[k]=r6(clamp(v,lo,hi));};
    n('letter_spacing',-0.2,2);n('line_spacing',-0.5,3);n('shadow_angle',-360,360);n('shadow_distance',0,1);n('shadow_blur',0,1);n('bg_radius',0,0.5);
    if(typeof c.shadow_color==='string'&&/^#[0-9a-fA-F]{6}$/.test(c.shadow_color))out.shadow_color=c.shadow_color.toLowerCase();}
  function cleanClip(kind,c){
    if(!c||typeof c!=='object')return null;
    const out={id:str(c.id,'')||uid(kind[0]),start:Math.max(0,r6(num(c.start,0))),duration:r6(num(c.duration,0))};
    // 大得离谱的数（超过 1e302）四舍五入时会变成无穷大，存盘时写成 null：当写坏了的片段，照实丢掉并报
    if(!(out.duration>EPS)||!Number.isFinite(out.start+out.duration))return null;
    if(c.hidden===true)out.hidden=true;
    if(kind==='video'&&typeof c.shot==='string'){const s=Array.from(c.shot.replace(/[\x00-\x1f]/g,' ').trim()).slice(0,200).join('').trim();if(s)out.shot=s;}
    if(typeof c.group==='string'&&c.group)out.group=c.group.slice(0,40);
    if(LABELS[c.label])out.label=c.label;   // 颜色标签
    if(kind==='video'&&typeof c.compound==='string'&&c.compound)out.compound=c.compound.slice(0,80);   // 复合片段里面那一集的名字
    // 渐显渐隐可以比片段长（切开以后的前半截走不到头）；from、to 是切开以后接着原来那条线走的起点、终点（0 到 1）
    const lvl=(k)=>{const v=r6(clamp(num(c[k],0),0,1));if(v>0)out[k]=v;};
    const extra=()=>{const ai=r6(clamp(num(c.alpha_in,0),...LIMITS.fade)),ao=r6(clamp(num(c.alpha_out,0),...LIMITS.fade));if(ai>0){out.alpha_in=ai;lvl('alpha_in_from');}if(ao>0){out.alpha_out=ao;lvl('alpha_out_to');}
      const who=out.media?'《'+String(out.media).split('/').pop()+'》':kind==='text'?'文字「'+String(c.text||'').slice(0,12)+'」':'';
      cleanRamp(c,out,'alpha_in','alpha_in_curve','alpha_in_part',true,who);cleanRamp(c,out,'alpha_out','alpha_out_curve','alpha_out_part',false,who);
      if(kind!=='text'){cleanRamp(c,out,'fade_in','fade_in_curve','fade_in_part',true,who);cleanRamp(c,out,'fade_out','fade_out_curve','fade_out_part',false,who);}
      const k=cleanKeys(kind,c.keys,out.duration,who);if(k)out.keys=k;};
    if(kind==='text'){
      Object.assign(out,{text:str(c.text,''),font:str(c.font,''),size:clamp(num(c.size,8),...LIMITS.size),color:color(c.color,'#ffffff'),bold:bool(c.bold),italic:bool(c.italic),
        align:['left','center','right'].includes(c.align)?c.align:'center',stroke_color:color(c.stroke_color,'#000000'),stroke_width:clamp(num(c.stroke_width,0),0,1),
        bg_color:color(c.bg_color,'#000000'),bg_alpha:clamp(num(c.bg_alpha,0),0,1),shadow:clamp(num(c.shadow,0),0,1),line_width:clamp(num(c.line_width,0.82),0.1,1),
        x:num(c.x,0),y:num(c.y,-0.8),scale:clamp(num(c.scale,1),...LIMITS.scale),rotation:num(c.rotation,0),opacity:clamp(num(c.opacity,1),0,1)});const fx=fxOf(c.fx);if(fx)out.fx=fx;
      textMore(c,out);extra();return out;
    }
    out.media=str(c.media,'');
    // 调节片段：画面轨上没有素材，管这一段时间里它下面所有画面的调色（grade.js）
    if(kind==='video'&&!out.media&&c.adjust===true&&GR){Object.assign(out,{adjust:true,in:0,speed:1,volume:0,fade_in:0,fade_out:0,freeze:true});
      for(const k of ['brightness','contrast','saturation']){const v=r6(clamp(num(c[k],0),-1,1));if(v)out[k]=v;}Object.assign(out,GR.clean(c));extra();return out;}
    const curve=c.speed_curve;
    if(curve&&Array.isArray(curve.points)&&curve.points.length===5&&curve.points.every(v=>Number.isFinite(v)&&v>=.25&&v<=4)
        &&Number.isInteger(curve.index)&&Number.isInteger(curve.count)&&curve.index>=0&&curve.index<curve.count&&curve.count<=34)
      out.speed_curve={mode:str(curve.mode,'custom'),points:curve.points.slice(),index:curve.index,count:curve.count};
    const src=c.shot_source;
    if(kind==='video'&&out.media&&src&&src.media===out.media&&typeof src.shot==='string'&&
        Number.isFinite(src.in)&&src.in>=0&&Number.isFinite(src.duration)&&r6(src.duration)>0){
      out.shot_source={media:out.media,shot:Array.from(src.shot).slice(0,200).join(''),in:r6(src.in),duration:r6(src.duration)};
    }
    // 纯色片段（画面轨上，没有素材，整块画布一个颜色）
    const solid=kind==='video'&&!out.media?color(c.solid,null):null;
    if(!out.media&&!solid)return null;
    if(solid){out.solid=solid;out.media='';}
    if(!Number.isFinite(r6(num(c.in,0))))return null;
    Object.assign(out,{in:Math.max(0,r6(num(c.in,0))),speed:clamp(num(c.speed,1),...LIMITS.speed),volume:solid?0:clamp(num(c.volume,1),...LIMITS.volume),
      fade_in:clamp(num(c.fade_in,0),...LIMITS.fade),fade_out:clamp(num(c.fade_out,0),...LIMITS.fade)});
    if(out.fade_in>0)lvl('fade_in_from');if(out.fade_out>0)lvl('fade_out_to');
    if(c.keep_pitch===false)out.keep_pitch=false;   // 变速时跟着变调；不写是不变调
    const pitch=r6(clamp(num(c.pitch,0),-12,12));if(pitch)out.pitch=pitch;   // 升降几个半音
    if(kind==='video'){Object.assign(out,{x:num(c.x,0),y:num(c.y,0),scale:clamp(num(c.scale,1),...LIMITS.scale),rotation:num(c.rotation,0),opacity:clamp(num(c.opacity,1),0,1),
      flip_h:bool(c.flip_h),flip_v:bool(c.flip_v)});
      const mask=maskOf(c);if(mask)out.mask=mask;
      if(BLENDS.includes(c.blend))out.blend=c.blend;   // 混合模式（不写就是正常叠上去）
      const cr=c.crop&&typeof c.crop==='object'?c.crop:null;
      if(cr){let [l,r,t,b]=['l','r','t','b'].map(k=>r6(clamp(num(cr[k],0),0,0.95)));if(l+r>0.95)r=Math.max(0,0.95-l);if(t+b>0.95)b=Math.max(0,0.95-t);
        if(l||r||t||b)out.crop={l:r6(l),t:r6(t),r:r6(r),b:r6(b)};}
      for(const k of ['brightness','contrast','saturation']){const v=r6(clamp(num(c[k],0),-1,1));if(v)out[k]=v;}
      if(GR)Object.assign(out,GR.clean(c));
      {const bl=r6(clamp(num(c.blur,0),0,1));if(bl>0&&!solid)out.blur=bl;}   // 模糊
      if(FX){const e=FX.cleanEffects(c.effects,bad);if(e)out.effects=e;}   // 画面特效（fx.js）
      if(c.reverse===true&&!solid&&c.freeze!==true)out.reverse=true;
      if(c.transition&&typeof c.transition==='object'&&TRANS.includes(c.transition.kind))out.transition={kind:c.transition.kind,duration:r6(clamp(num(c.transition.duration,0.5),0.1,5))};}
    if(c.freeze===true||solid)out.freeze=true;
    if(Array.isArray(c.post_off)){const l=[...new Set(c.post_off.filter(x=>typeof x==='string'&&x))].slice(0,50);if(l.length)out.post_off=l;}   // 这一段不用后期修过的那几件（用户选了「这段用原片」）
    extra();
    return out;
  }
  // 读进来的文档（AI 手写的、旧版本的、写坏一半的）整理成软件认的样子。认不出的片段丢掉并记在 dropped 里，让页面照实说。
  const TIGHT=3,MAX_REVERSE=1200;
  // 页面定下来的一份（换上去给人看的）：从这以后这些片段对象不再改，只会换新的。定了的才记它的文字、才不用重洗
  const settled=new WeakSet(),washed=new WeakMap();
  function keep(doc){if(doc&&Array.isArray(doc.tracks))for(const t of doc.tracks)for(const c of t.clips)settled.add(c);return doc;}
  // 整理过的再整理一遍，一个字都不会变（工程文件拿整理前后的比，数这一版认不出什么）：所以先四舍五入，再判断要不要留、在不在范围里
  function normalize(doc){const outer=BAD;BAD=[];try{return normalize0(doc);}finally{BAD=outer;}}
  function normalize0(doc){
    const d=doc&&typeof doc==='object'?doc:{};const dropped=BAD;
    const cv=d.canvas&&typeof d.canvas==='object'?d.canvas:{};
    const out={format:FORMAT,version:VERSION,about:ABOUT,name:str(d.name,'')||'时间线',revision:Math.max(0,Math.floor(num(d.revision,0))),
      updated_at:str(d.updated_at,''),updated_by:str(d.updated_by,''),
      canvas:{width:clamp(Math.round(num(cv.width,1920)),16,8192),height:clamp(Math.round(num(cv.height,1080)),16,8192),fps:clamp(num(cv.fps,30),1,120),background:color(cv.background,'#000000')},
      source:d.source&&typeof d.source==='object'&&typeof d.source.draft==='string'?{kind:'jianying',draft:d.source.draft,fingerprint:str(d.source.fingerprint,''),imported_at:str(d.source.imported_at,''),ignored:str(d.source.ignored,'')}:null,
      media:{},tracks:[],markers:[],changes:[],post_off:[]};
    // 只用于分辨同一轮手动编辑留下的恢复副本。AI 改版和另开的页面都有自己的进度。
    if(typeof d.episode_id==='string'&&/^[a-z0-9_-]{8,80}$/i.test(d.episode_id))out.episode_id=d.episode_id;
    const edit=d.last_edit;
    if(typeof edit?.id==='string'&&edit.id.length<=80&&Number.isSafeInteger(edit.n)&&edit.n>0)out.last_edit={id:edit.id,n:edit.n};
    const fill=fillOf(cv);if(fill)out.canvas.fill=fill;
    // 保留自动效果的原值，空表表示用户已撤掉自动效果。
    if(d.card_defaults && typeof d.card_defaults==='object' && !Array.isArray(d.card_defaults))
      out.card_defaults=clone(d.card_defaults);
    if(Array.isArray(d.saved_presets))out.saved_presets=clone(d.saved_presets);
    if(d.media&&typeof d.media==='object')for(const [k,v] of Object.entries(d.media))if(v&&typeof v==='object')out.media[k]={kind:['video','audio','image'].includes(v.kind)?v.kind:'video',width:num(v.width,0),height:num(v.height,0),duration:num(v.duration,0),has_audio:v.has_audio!==false};
    // 倒放用的倒着放的副本（软件自己做的，在 时间线/倒放/ 里）：[{from, len, file}]，管素材里 from 起 len 秒这一段
    for(const [k,v] of Object.entries(out.media)){const r=d.media[k]&&d.media[k].reversed;if(Array.isArray(r)){const ok=r.filter(x=>x&&typeof x.file==='string'&&typeof x.from==='number'&&typeof x.len==='number'&&r6(x.len)>0).map(x=>({from:r6(x.from),len:r6(x.len),file:x.file,...(typeof x.want==='number'&&r6(x.want)>r6(x.len)?{want:r6(x.want)}:{}),...(typeof x.of==='string'?{of:x.of.slice(0,64)}:{}),...(x.tight===true||x.tight===TIGHT?{tight:x.tight}:{})}));if(ok.length)v.reversed=ok;}}
    // 片段 id 在整份文档里也不能重：手写或复制出来的两个片段同一个 id 时，选中、改、拖会认错，后一个换一个新的
    const ids=new Set(),cids=new Set();
    for(const t of Array.isArray(d.tracks)?d.tracks:[]){
      if(!t||!KINDS.includes(t.kind)){dropped.push('一条认不出的轨道');continue;}
      let id=str(t.id,'')||uid('t');while(ids.has(id))id=uid('t');ids.add(id);
      const track={id,kind:t.kind,name:str(t.name,''),muted:bool(t.muted),hidden:bool(t.hidden),locked:bool(t.locked),clips:[]};
      if(t.main===true&&t.kind==='video')track.main=true;
      if(t.keep_empty===true)track.keep_empty=true;
      const clips=[];for(const c of Array.isArray(t.clips)?t.clips:[]){const own=settled.has(c);let k=own&&washed.get(c)===t.kind?c:cleanClip(t.kind,c);if(own&&k&&k!==c&&JSON.stringify(k)===clipText(c))k=c;   // 洗完一个字没变：还用原来那个，别的地方认得出它没动过
        if(k){if(cids.has(k.id)){k=Object.assign({},k);while(cids.has(k.id))k.id=uid(t.kind[0]);}washed.set(k,t.kind);cids.add(k.id);clips.push(k);}else dropped.push('一个认不出的片段');}
      clips.sort((a,b)=>a.start-b.start);
      // 同一条轨上叠在一起的：后一个挪到新的一条轨上，不悄悄丢。每一段放进头一条放得下的，上面已经整理好的不再整理：一层层重新整理，叠几层就要把所有关键帧洗几遍
      const rows=[];for(const c of clips){const row=rows.find(r=>c.start>=r.end-EPS);if(row){row.clips.push(c);row.end=c.start+c.duration;}else rows.push({clips:[c],end:c.start+c.duration});}
      track.clips=rows.length?rows[0].clips:[];out.tracks.push(track);
      for(const r of rows.slice(1)){const more={...track,id:uid('t'),clips:r.clips};delete more.main;out.tracks.push(more);}   // 藏起来、静音、锁着的，挪出去的也一样
    }
    // 只限制闲置副本。在用片段可能在后期换片时切成几截，保留相交的原片和处理版。
    if(Object.values(out.media).some(m=>m.reversed?.length>20)){
      const spans=new Map();
      for(const t of out.tracks)for(const c of t.clips)if(c.reverse){
        if(!spans.has(c.media))spans.set(c.media,[]);
        spans.get(c.media).push([c.in,c.in+c.duration*c.speed]);
      }
      for(const [rel,m] of Object.entries(out.media)){
        if(!(m.reversed?.length>20))continue;
        const ranges=(spans.get(rel)||[]).sort((a,b)=>a[0]-b[0]);
        let end=-Infinity;
        for(const r of ranges)r[1]=end=Math.max(end,r[1]);
        let idle=0;
        m.reversed=m.reversed.reverse().filter(x=>{
          if(x.of&&spans.size)return true;
          let lo=0,hi=ranges.length;
          while(lo<hi){const mid=(lo+hi)>>1;if(ranges[mid][0]<x.from+(x.want||x.len))lo=mid+1;else hi=mid;}
          return lo>0&&ranges[lo-1][1]>x.from||++idle<=20;
        }).reverse();
      }
    }
    const vids=out.tracks.filter(t=>t.kind==='video');
    if(vids.length&&!vids.some(t=>t.main))vids[0].main=true;
    let mains=0;for(const t of vids)if(t.main&&mains++)delete t.main;
    for(const v of Array.isArray(d.post_off)?d.post_off:[])if(typeof v==='string'&&v&&!out.post_off.includes(v.slice(0,200)))out.post_off.push(v.slice(0,200));
    for(const m of Array.isArray(d.markers)?d.markers:[])if(m&&typeof m.t==='number'&&m.t>=0&&Number.isFinite(r6(m.t)))out.markers.push({t:r6(m.t),label:str(m.label,'')});
    for(const c of Array.isArray(d.changes)?d.changes.slice(-50):[])if(c&&typeof c.what==='string')out.changes.push({at:str(c.at,''),by:str(c.by,''),what:c.what.slice(0,300)});
    return {doc:out,dropped};
  }
  const end=c=>c.start+c.duration;
  function duration(doc){let e=0;for(const t of doc.tracks)for(const c of t.clips)e=Math.max(e,end(c));return e;}
  const gcd=(a,b)=>b?gcd(b,a%b):a;
  // 帧率写成分数：29.97 这类按 30000/1001 算，第 i 帧的时刻 i×den/num 才是准的
  function rational(fps){fps=clamp(num(fps,30),1,120);const r=Math.round(fps);
    if(r>=10&&Math.abs(fps-r)>2e-3&&Math.abs(fps-r*1000/1001)<2e-3)return {num:r*1000,den:1001};
    if(Math.abs(fps-r)<1e-6)return {num:r,den:1};const n=Math.round(fps*1000),g=gcd(n,1000);return {num:n/g,den:1000/g};}
  // 每条轨上每个片段在第几帧到第几帧露面（含两头）：和 clipAt 同一个规矩（开始 ≤ t + EPS、t < 结束 − EPS，后开始的盖住前面的）
  function trackSlots(track,fr,N){const out=[];const cs=track.clips.filter(c=>c&&!c.hidden&&c.duration>EPS).sort((a,b)=>a.start-b.start);
    const first=c=>Math.max(0,Math.ceil((c.start-EPS)*fr.num/fr.den));const last=c=>Math.ceil((end(c)-EPS)*fr.num/fr.den)-1;
    for(let i=0;i<cs.length;i++){const a=first(cs[i]);let b=Math.min(N-1,last(cs[i]));if(i+1<cs.length)b=Math.min(b,first(cs[i+1])-1);if(b>=a)out.push({clip:cs[i],a,b});}
    return out;}
  // 先按完整时间线排帧，再取选区。只按秒相交会漏掉跨界的字，或画出不足一帧的字。
  function exportTexts(flat,opts){
    if(!opts||opts.from==null&&opts.to==null)return flat;
    const fr=rational(num(opts.fps,0)>0?opts.fps:flat.canvas.fps);
    const D=duration(flat),N=Math.round(D*fr.num/fr.den);
    const a=opts.from??0,b=opts.to??D;
    const Fa=Math.min(N-1,Math.round(a*fr.num/fr.den)),Fb=Math.min(N,Math.max(Fa+1,Math.round(b*fr.num/fr.den)));
    const tracks=[];
    for(const t of flat.tracks)if(t.kind==='text'&&!t.hidden){
      const clips=[];
      for(const s of trackSlots(t,fr,N))if(s.b>=Fa&&s.a<Fb&&s.clip.text)clips.push(s.clip);
      if(clips.length)tracks.push({...t,clips});
    }
    return {canvas:flat.canvas,tracks};
  }
  // 某一刻在这条轨上的片段（没有就是 null）：片段按开始时间排好，二分找
  function clipAt(track,t){const a=track.clips;let lo=0,hi=a.length-1,hit=-1;while(lo<=hi){const m=(lo+hi)>>1;if(a[m].start<=t+EPS){hit=m;lo=m+1;}else hi=m-1;}
    if(hit<0)return null;const c=a[hit];return t<end(c)-EPS?c:null;}
  // 片段在 t 这一刻用到素材的第几秒
  // 倒放的片段：素材 [in, in + 时长×变速] 这一段倒着放，开头放的是这一段的最后一帧
  function sourceTime(c,t){if(c.freeze)return c.in;if(c.reverse)return Math.max(c.in,c.in+(end(c)-t)*c.speed-1e-3);return c.in+(t-c.start)*c.speed;}
  // 关键帧插值：k 是 [[片段里的第几秒, 值], ...]，u 是片段里的第几秒；第一个之前取第一个的值，最后一个之后取最后一个的值，中间按直线算
  // 带曲线时按曲线（那一截）走；prop 是 volume 时，in、out、in_out 那一段在分贝上插值（倍数 0 按 -60 dB 算），正好落在下一个关键帧上取它的倍数
  const dbOf=v=>20*Math.log10(Math.max(v,0.001));
  function interp(k,u,prop){if(u<=k[0][0])return k[0][1];const last=k[k.length-1];if(u>=last[0])return last[1];
    let i=1;while(k[i][0]<u)i++;const a=k[i-1],b=k[i];if(!(b[0]-a[0]>EPS))return b[1];
    const s=(u-a[0])/(b[0]-a[0]),c=a[2]||'linear',P=part(c,a[3],a[4],s);
    if(prop==='volume'&&(c==='in'||c==='out'||c==='in_out')){if(s>=1)return b[1];return Math.pow(10,(dbOf(a[1])+(dbOf(b[1])-dbOf(a[1]))*P)/20);}
    return a[1]+(b[1]-a[1])*P;}
  // 在 u 这一刻要有一个关键帧：已经有（差不到 EPS）就用它；落在一段带曲线的中间就把这一段分成两截，值和曲线一点不变。返回那个关键帧的下标
  function keyAt(k,u,prop){const j=k.findIndex(e=>Math.abs(e[0]-u)<=EPS);if(j>=0)return j;
    if(!k.length){k.push([u,0]);return 0;}
    if(u<k[0][0]){k.unshift([u,k[0][1]]);return 0;}const last=k[k.length-1];if(u>last[0]){k.push([u,last[1]]);return k.length-1;}
    let i=1;while(k[i][0]<u)i++;const a=k[i-1],b=k[i];const vm=interp(k,u,prop);const c=a[2]||'linear';
    if(c==='linear'){k.splice(i,0,[u,r6(vm)]);return i;}
    const p0=a[3]==null?0:a[3],p1=a[4]==null?1:a[4],s=(u-a[0])/(b[0]-a[0]),pm=r6(p0+(p1-p0)*s);
    k[i-1]=[a[0],a[1],c,p0,pm];k.splice(i,0,[u,r6(vm),c,pm,p1]);return i;}
  const DEF={x:0,y:0,scale:1,rotation:0,opacity:1,volume:1,blur:0,brightness:0,contrast:0,saturation:0,temperature:0,tint:0,light:0,highlights:0,shadows:0,fade:0,lut_mix:1};
  // 某个属性在时间线第 t 秒的值：这个属性打了关键帧就按关键帧算，没打就是片段上写的那个数
  // t 这一刻的蒙版（打了关键帧的几样按关键帧算）；没有蒙版回 null
  // 转场展开出来的蒙版（fx.js）要能整个移出画面、盖满四角：读文件时关键帧仍照 MASK_KEYS 的范围，这里放宽
  const MASK_WIDE={'mask.x':[-1,2],'mask.y':[-1,2],'mask.w':[0.001,4],'mask.h':[0.001,8]};
  const maskKeyed=c=>!!(c&&c.mask&&c.keys&&Object.keys(MASK_KEYS).some(p=>c.keys[p]&&c.keys[p].length));
  function maskAt(c,t){const m=maskOf(c);if(!m||!maskKeyed(c))return m;const out={...m};
    for(const p of Object.keys(MASK_KEYS)){const k=c.keys[p];if(k&&k.length)out[p.slice(5)]=r6(clamp(interp(k,t-c.start,p),...(MASK_WIDE[p]||MASK_KEYS[p])));}
    if(!out.angle)delete out.angle;return out;}
  // 背景填充：画面没铺满画布时，空出来的地方垫什么。blur：主轨这一刻的那段画面放大铺满再模糊（amount 是模糊的半径占画布高的几成）；
  // image：一张图铺满整个画布垫在所有画面下面。不写就是只有底色 background
  function fillOf(cv){const f=cv&&cv.fill;if(!f||typeof f!=='object')return null;
    if(f.kind==='blur')return {kind:'blur',amount:r6(clamp(num(f.amount,0.04),0.005,0.2))};
    if(f.kind==='image'&&typeof f.media==='string'&&f.media)return {kind:'image',media:f.media};return null;}
  // 垫背景时把画面放多大：等比铺满画布再多放 8%（模糊以后四边不露底色）
  const FILL_OVER=1.08;
  function fillScale(mw,mh,W,H,over){return Math.max(W/mw,H/mh)/Math.min(W/mw,H/mh)*(over==null?FILL_OVER:over);}
  function valueAt(c,p,t){const k=c.keys&&c.keys[p];if(k&&k.length)return interp(k,t-c.start,p);return c[p]==null?DEF[p]:c[p];}
  // 画面（文字）在 t 这一刻的不透明度：不透明度（含关键帧）乘上开头的渐显、结尾的渐隐
  // 淡入从 from（默认 0）走到 1，淡出从 1 走到 to（默认 0）；切开以后的半截用 from、to 接着原来那条线走
  // 淡入：from + (1 - from)·P(曲线, p0, 1, into / 长)；淡出：1 - (1 - to)·P(曲线, 0, p1, 1 - left / 长)。linear 时和原来的直线一样
  function rampIn(into,len,from,cv,p0){return len>0&&into<len?from+(1-from)*part(cv,p0||0,1,Math.max(0,into/len)):1;}
  function rampOut(left,len,to,cv,p1){return len>0&&left<len?1-(1-to)*part(cv,0,p1==null?1:p1,1-Math.max(0,left/len)):1;}
  function alphaAt(c,t){let a=valueAt(c,'opacity',t);const into=t-c.start,left=end(c)-t;
    a*=rampIn(into,c.alpha_in,c.alpha_in_from||0,c.alpha_in_curve,c.alpha_in_part)*rampOut(left,c.alpha_out,c.alpha_out_to||0,c.alpha_out_curve,c.alpha_out_part);return Math.max(0,Math.min(1,a));}
  // 裁剪以后用到素材的哪一块（素材像素）
  function cropBox(c,mw,mh){const k=c.crop;if(!k)return {sx:0,sy:0,sw:mw,sh:mh};return {sx:mw*k.l,sy:mh*k.t,sw:mw*(1-k.l-k.r),sh:mh*(1-k.t-k.b)};}
  // 画面摆在哪：素材（裁剪以后的那一块）先整个放进画布（不裁、不拉伸），再按 scale 放大，中心按 x、y 挪。预览和导出都只用这一个算法。
  // 给了 t 就按那一刻算（关键帧、渐显渐隐）；纯色片段的素材大小就是画布大小。
  function layout(c,mw,mh,W,H,t){
    if(c.solid){mw=W;mh=H;}
    const box=cropBox(c,mw,mh);const at=t==null?null:t;
    const sc=at==null?(c.scale||1):valueAt(c,'scale',at),x=at==null?(c.x||0):valueAt(c,'x',at),y=at==null?(c.y||0):valueAt(c,'y',at),rot=at==null?(c.rotation||0):valueAt(c,'rotation',at);
    const fit=box.sw>0&&box.sh>0?Math.min(W/box.sw,H/box.sh):1,s=fit*sc;
    return {w:box.sw*s,h:box.sh*s,cx:W/2+x*W/2,cy:H/2-y*H/2,rotation:rot,flipH:!!c.flip_h,flipV:!!c.flip_v,opacity:at==null?(c.opacity==null?1:c.opacity):alphaAt(c,at),crop:box};
  }
  // 调节（亮度、对比度、饱和度）换成浏览器画布的 filter 写法；导出照同一套算式（时间线格式.md「调节」）
  function adjustCss(c){const b=c.brightness||0,k=c.contrast||0,s=c.saturation||0;if(!b&&!k&&!s||GR&&GR.active(c))return 'none';
    return 'brightness('+(1+b)+') contrast('+(1+k)+') saturate('+(1+s)+')';}
  // 文字的像素大小：size 按剪映的数（1080 高的画布上 size 7.2 约等于 54 像素），按画布短边换算
  function textPx(size,W,H){return size*7.5*Math.min(W,H)/1080;}
  // 某一刻的音量（含关键帧、淡入淡出），给预览和导出共用
  function gainAt(c,t){let g=valueAt(c,'volume',t);const into=t-c.start,left=end(c)-t;
    return g*rampIn(into,c.fade_in,c.fade_in_from||0,c.fade_in_curve,c.fade_in_part)*rampOut(left,c.fade_out,c.fade_out_to||0,c.fade_out_curve,c.fade_out_part);}
  // 关键帧跟着片段的一截走：留下片段里 [a, b] 这一段（秒，可以超出原来的两头，超出就是往外拉长），时间改成从这一截的开头算。
  // 这一截外面有关键帧时，在两头补上当时的值，看起来一点不变。
  // 切点落在一段带曲线的中间时，那一段分成两截，切开前后每一刻的值不变
  function cutKeys(keys,a,b){if(!keys)return null;const out={};
    for(const [p,k0] of Object.entries(keys)){if(!k0||!k0.length)continue;const k=k0.map(e=>e.slice());
      const head=k.some(e=>e[0]<=a+EPS),tail=k.some(e=>e[0]>=b-EPS);if(head)keyAt(k,a,p);if(tail)keyAt(k,b,p);
      const n=k.filter(e=>e[0]>=a-EPS&&e[0]<=b+EPS&&(head||e[0]>a+EPS)&&(tail||e[0]<b-EPS)).map(e=>[r6(Math.max(0,e[0]-a))].concat(e.slice(1)));
      if(n.length){const last=n[n.length-1];if(last.length>2)n[n.length-1]=[last[0],last[1]];out[p]=n;}}
    return Object.keys(out).length?out:null;}
  // 片段里 [a, b] 这一截做成一个新片段（a 可以小于 0、b 可以大于时长，就是往两头拉长）：入点、关键帧跟着走；
  // 淡入、渐显只留在包含开头的那一截，淡出、渐隐和转场只留在包含结尾的那一截。
  // 淡入、渐显跨过切点时，后一截从切点那一刻的音量（不透明度）接着往上走；淡出、渐隐同理，前一截停在切点那一刻的值。
  // 前一截的淡入可以比它自己长（走不到头就结束），这样切开前后每一刻的音量、不透明度都不变
  // 切点落在淡入（淡出）里：后一截（前一截）接着原来那条曲线的那一截走
  function headRamp(n,len,from,a,lk,fk,ck,pk){if(!(len>0))return;const cv=n[ck],p0=n[pk]||0;
    if(a<len-EPS){n[lk]=r6(len-a);n[fk]=r6(rampIn(a,len,from,cv,p0));if(!n[fk])delete n[fk];if(cv&&cv!=='linear'){const q=r6(p0+(1-p0)*a/len);if(q>0)n[pk]=q;else delete n[pk];}}
    else{n[lk]=0;delete n[fk];delete n[ck];delete n[pk];}}
  function tailRamp(n,len,to,cut,lk,tk,ck,pk){if(!(len>0))return;const cv=n[ck],p1=n[pk]==null?1:n[pk];
    if(cut<len-EPS){n[lk]=r6(len-cut);n[tk]=r6(rampOut(cut,len,to,cv,p1));if(!n[tk])delete n[tk];if(cv&&cv!=='linear'){const q=r6(p1*(len-cut)/len);if(q<1)n[pk]=q;else delete n[pk];}}
    else{n[lk]=0;delete n[tk];delete n[ck];delete n[pk];}}
  function piece(c,kind,a,b){const n=clone(c);const dur=c.duration;n.start=r6(c.start+a);n.duration=r6(b-a);
    if(kind!=='text'&&!c.freeze)n.in=r6(c.reverse?c.in+(dur-b)*c.speed:c.in+a*c.speed);
    if(a>EPS){headRamp(n,c.fade_in,c.fade_in_from||0,a,'fade_in','fade_in_from','fade_in_curve','fade_in_part');headRamp(n,c.alpha_in,c.alpha_in_from||0,a,'alpha_in','alpha_in_from','alpha_in_curve','alpha_in_part');if(!n.alpha_in)delete n.alpha_in;}
    if(b<dur-EPS){tailRamp(n,c.fade_out,c.fade_out_to||0,dur-b,'fade_out','fade_out_to','fade_out_curve','fade_out_part');tailRamp(n,c.alpha_out,c.alpha_out_to||0,dur-b,'alpha_out','alpha_out_to','alpha_out_curve','alpha_out_part');if(!n.alpha_out)delete n.alpha_out;delete n.transition;}
    const k=cutKeys(c.keys,a,b);if(k)n.keys=k;else delete n.keys;
    if(Array.isArray(c.effects)&&c.fx_t0===undefined){const fx=cutEffects(c.effects,dur,a,b,c.id);if(fx.length)n.effects=fx;else delete n.effects;}   // flatten 里转场切的截记着 fx_t0，照原片段算，不在这里换
    return n;}
  // 画面特效跟着截：from、len 是从片段开头算的，换成从这一截开头算。整个落在这一截外面的删掉（分割后开头那一下闪光在切点又闪一次）；
  // 跨过这一截开头的，from 写成负数接着原来的进度走（fx.js 照负的 from 展开）；没写 len 的照旧播到这一截结尾，片段之后再往外拉长也都有。
  // 跨过这一截结尾的记 whole，len 记成原来实际播的那段：照原来的长度展开、不压进这一截（不然前半段的闪光提前暗完、漏光提前划出去）。
  // 往左拉长时，从片段开头起、到片段结尾或更后的特效还从新的开头起（整段的黑边不缺一截；开头那一下闪光照旧在新的开头）；已经记了 whole 的再切，结尾照 from+len 算
  // 随机的那几种（抖动、故障、胶片、录像带）照 seed 出随机数：切出来的每一截记下原片段的 seed（没记的就是原来的「编号|第几个|种类」），换了编号也一样
  function cutEffects(list,dur,a,b,id){const out=[];
    for(const [i,e] of list.entries()){let f=e.from||0;const L=e.len||(FX&&FX.BURST&&FX.BURST[e.kind])||0,grow=a<-EPS&&f<=EPS&&(!L||e.whole)?-a:0,stop=!L?dur:e.whole?f+L:Math.min(dur,f+L);f-=grow;
      if(stop<=a+EPS||f>=b-EPS)continue;const n=Object.assign({},e),nf=r6(f-a);delete n.whole;if(!n.seed&&id&&FX&&FX.RANDOM&&FX.RANDOM.includes(e.kind))n.seed=id+'|'+i+'|'+e.kind;
      if(Math.abs(nf)>EPS)n.from=nf;else delete n.from;if(L&&(nf<-EPS||grow)||stop>b+EPS)n.len=r6(stop-f);if(stop>b+EPS)n.whole=true;out.push(n);}
    return out;}
  // 一份时间线里最大的一块是 tracks（几百上千个片段）。页面手上的文档只换新的、不在原地改，所以同一份 tracks 写成的文字记着用：
  // 改一刀要比有没有变、记撤销、展开、存盘，原来每一样都把整份从头写一遍。
  // 改一刀通常只换一两个片段，别的还是原来那几百个对象：定下来的片段（keep）各自的文字也记着，拼起来和 JSON.stringify 一字不差。
  const texts=new WeakMap(),words=new WeakMap();
  const clipText=c=>{if(!settled.has(c))return JSON.stringify(c);let s=words.get(c);if(s===undefined)words.set(c,s=JSON.stringify(c));return s;};
  const trackText=t=>{if(!t||!Array.isArray(t.clips))return JSON.stringify(t);let out='';
    for(const k of Object.keys(t)){const v=k==='clips'?'['+t.clips.map(c=>clipText(c)??'null').join(',')+']':JSON.stringify(t[k]);if(v!==undefined)out+=(out?',':'')+JSON.stringify(k)+':'+v;}
    return '{'+out+'}';};
  const tracksText=t=>{let s=texts.get(t);if(s===undefined)texts.set(t,s='['+t.map(x=>trackText(x)??'null').join(',')+']');return s;};
  function docText(doc){const {tracks,...rest}=doc,head=JSON.stringify(rest);if(!Array.isArray(tracks))return JSON.stringify(doc);
    return (head==='{}'?'{':head.slice(0,-1)+',')+'"tracks":'+tracksText(tracks)+'}';}
  function clone(doc){const t=doc&&Array.isArray(doc.tracks)?texts.get(doc.tracks):undefined;if(t===undefined)return JSON.parse(JSON.stringify(doc));
    const {tracks,...rest}=doc,out=JSON.parse(JSON.stringify(rest));out.tracks=JSON.parse(t);return out;}
  // 只抄到「哪条轨上有哪几段」这一层：片段还是原来那几个对象，谁要改哪一段就先换一份新的（own）再改，别的几百段不用重抄、重比、重画
  function light(doc){const {tracks,...rest}=doc,out=JSON.parse(JSON.stringify(rest));out.tracks=tracks.map(t=>Object.assign({},t,{clips:t.clips.slice()}));return out;}
  const own=(t,i)=>t.clips[i]=clone(t.clips[i]);
  function find(doc,id){for(const t of doc.tracks){const i=t.clips.findIndex(c=>c.id===id);if(i>=0)return {track:t,clip:t.clips[i],index:i};}return null;}
  // 多选的顺序由用户决定。保留第一次匹配和重复选择，找不到的略过。
  function findMany(doc,ids){
    if(ids.length<2)return ids.map(id=>find(doc,id)).filter(Boolean);
    const todo=new Set(ids),found=new Map();
    for(const track of doc.tracks){
      for(let index=0;index<track.clips.length&&todo.size;index++){
        const clip=track.clips[index],id=clip.id;
        if(todo.delete(id))found.set(id,{track,clip,index});
      }
      if(!todo.size)break;
    }
    return ids.map(id=>found.get(id)).filter(Boolean);
  }
  const sortTrack=t=>t.clips.sort((a,b)=>a.start-b.start);
  // 主轨磁吸：主轨上的片段从 0 开始一个挨一个，中间不留空
  function pack(track){let at=0;track.clips.forEach((c,i)=>{const s=r6(at);if(c.start!==s)track.clips[i]=Object.assign({},c,{start:s});at+=c.duration;});}
  function fits(track,c,skipId){for(const o of track.clips){if(o.id===skipId||o.id===c.id)continue;if(c.start<end(o)-EPS&&o.start<end(c)-EPS)return false;}return true;}
  // 放到 want 这条轨上；放不下（和别的片段叠）就放到同类的另一条空着的轨上，都放不下新开一条（剪映拖到占着的地方也是新开一条轨）
  function place(doc,c,want,kind){
    const same=doc.tracks.filter(t=>t.kind===kind);
    const order=want?[want,...same.filter(t=>t!==want)]:same;
    for(const t of order){if(t.locked)continue;if(t.main&&want!==t)continue;if(fits(t,c)){t.clips.push(c);sortTrack(t);return t;}}
    const t={id:uid('t'),kind,name:'',muted:false,hidden:false,locked:false,clips:[c]};
    // 新的画面轨放在最上面一条画面轨后面（画在上面），音频轨放最后，文字轨放最前面的文字轨前面
    const idx=kind==='text'?doc.tracks.length:doc.tracks.reduce((m,x,i)=>x.kind===kind?i+1:m,kind==='video'?0:doc.tracks.length);
    doc.tracks.splice(idx,0,t);return t;
  }
  function tidy(doc,o){for(const t of doc.tracks){if(t.locked)continue;if(t.main&&o&&o.magnet)pack(t);else sortTrack(t);}
    doc.tracks=doc.tracks.filter(t=>t.clips.length||t.main||t.keep||t.keep_empty||t.locked);for(const t of doc.tracks)delete t.keep;return doc;}
  // 分割：在 t 处把片段切成两段。ids 不给就切所有轨上压着 t 的片段（剪映没选中片段时 Ctrl+B 切主轨所在那一刻；选中了只切选中的）
  function split(doc,t,ids){
    const d=light(doc);let n=0;
    for(const tr of d.tracks){if(tr.locked)continue;for(let i=0;i<tr.clips.length;i++){const c=tr.clips[i];if(ids&&!ids.includes(c.id))continue;
      if(t>c.start+EPS&&t<end(c)-EPS){const left=r6(t-c.start);
        // 两半各自从 piece 来：入点、关键帧跟着走，淡入渐显留前半段，淡出渐隐和转场留后半段
        const a=piece(c,tr.kind,0,left),b=Object.assign(piece(c,tr.kind,left,c.duration),{id:uid(tr.kind[0])});
        tr.clips.splice(i,1,a,b);n++;i++;}}}
    return {doc:d,count:n};
  }
  // 向左裁剪（Q）：去掉片段在 t 之前的部分；向右裁剪（W）：去掉 t 之后的部分
  function trimTo(doc,id,t,side,o){
    const d=light(doc),f=find(d,id);if(!f||f.track.locked)return {doc,changed:false};const c=f.clip;
    if(!(t>c.start+EPS&&t<end(c)-EPS))return {doc,changed:false};
    f.track.clips[f.index]=side==='left'?piece(c,f.track.kind,t-c.start,c.duration):piece(c,f.track.kind,0,t-c.start);
    return {doc:tidy(d,o),changed:true};
  }
  function remove(doc,ids,o){const d=light(doc);for(const t of d.tracks){if(t.locked)continue;t.clips=t.clips.filter(c=>!ids.includes(c.id));}return tidy(d,o);}
  // 拖动：换开始时间和轨道。主轨开着磁吸时按落下的位置插到相应的顺序里
  function move(doc,id,start,trackId,o){
    const d=light(doc),f=find(d,id);if(!f||f.track.locked)return doc;const c=clone(f.clip);
    f.track.clips.splice(f.index,1);c.start=Math.max(0,r6(start));
    let to=d.tracks.find(t=>t.id===trackId)||f.track;if(to.kind!==f.track.kind||to.locked)to=f.track;
    if(to.main&&o&&o.magnet){const at=to.clips.filter(x=>x.start+x.duration/2<=c.start).length;to.clips.splice(at,0,c);pack(to);}
    else {if(!fits(to,c)){to.keep=true;place(d,c,null,to.kind);}else{to.clips.push(c);sortTrack(to);}}
    f.track.keep=f.track.main;return tidy(d,o);
  }
  // 拖两头改长短：side 'left' 改开始（素材的入点跟着走），'right' 改结束。不超过素材本身的长度，不和邻居叠
  function resize(doc,id,side,t,mediaDur,o){
    const d=light(doc),f=find(d,id);if(!f||f.track.locked)return doc;const c=f.clip,tr=f.track,i=f.index;
    const prev=tr.main&&o&&o.magnet?null:tr.clips[i-1],next=tr.main&&o&&o.magnet?null:tr.clips[i+1];
    const moving=tr.kind!=='text'&&!c.freeze;const media=moving&&mediaDur>0?mediaDur:Infinity;
    // 往外拉长最多拉到素材的头或尾：正着放的片段左边受入点限制、右边受素材结尾限制，倒放的片段反过来
    const headRoom=moving?(c.reverse?(media-c.in)/c.speed-c.duration:c.in/c.speed):Infinity,tailRoom=moving?(c.reverse?c.in/c.speed:(media-c.in)/c.speed-c.duration):Infinity;
    if(side==='left'){let s=Math.max(prev?end(prev):0,t);s=Math.max(s,c.start-headRoom);s=Math.min(s,end(c)-0.04);
      const n=piece(c,tr.kind,s-c.start,c.duration);if(moving)n.in=Math.max(0,n.in);tr.clips[i]=n;}
    else{let e=Math.min(next?next.start:Infinity,t);e=Math.min(e,end(c)+tailRoom);e=Math.max(e,c.start+0.04);const n=piece(c,tr.kind,0,e-c.start);if(moving)n.in=Math.max(0,n.in);tr.clips[i]=n;}
    return tidy(d,o);
  }
  // 素材只有 len 秒、片段用到了它后面：右边缩到素材结尾（替换素材时用）。走 resize，主轨磁吸照样合拢，关键帧、淡出按裁剪的规矩截；够长就原样返回
  function shrinkToMedia(doc,id,len,o){const f=find(doc,id);if(!f||!(len>0))return doc;const c=f.clip;if(c.freeze||c.in+c.duration*c.speed<=len+1e-3)return doc;
    return resize(doc,id,'right',c.start+(len-c.in)/c.speed,len,o);}
  function setProps(doc,ids,props,o){const d=light(doc);
    for(const t of d.tracks)for(let i=0;i<t.clips.length;i++)if(!t.locked&&ids.includes(t.clips[i].id)){const c=own(t,i);
      // 变速：时长跟着变，关键帧的时间按同样的比例拉长缩短
      if('speed' in props&&t.kind!=='text'){const sp=clamp(props.speed,...LIMITS.speed);const k=c.speed/sp;c.duration=r6(c.duration*k);c.speed=sp;
        if(c.keys)for(const p of Object.keys(c.keys))c.keys[p]=c.keys[p].map(e=>[r6(e[0]*k)].concat(e.slice(1)));}
      for(const [k,v] of Object.entries(props))if(k!=='speed'&&k!=='id'&&k!=='start'&&k!=='duration'){if(v===undefined||v===null)delete c[k];else c[k]=v;}}
    if('speed' in props&&o?.magnet)for(const t of d.tracks)if(t.main&&!t.locked)pack(t);
    const n=normalize(d).doc;return tidy(Object.assign(n,{source:d.source}),o);}
  // 改一个能打关键帧的属性：这个属性已经打了关键帧，就在播放头这一刻加（或改）一个关键帧（同剪映）；没打就直接改片段上的数
  function setValue(doc,ids,p,v,t,o){const d=light(doc);
    for(const tr of d.tracks)for(let j=0;j<tr.clips.length;j++)if(!tr.locked&&ids.includes(tr.clips[j].id)){const c=own(tr,j);
      const k=c.keys&&c.keys[p];if(k&&k.length){const u=r6(clamp(t-c.start,0,c.duration));const i=k.findIndex(e=>Math.abs(e[0]-u)<KEYTOL);if(i>=0)k[i]=[k[i][0],v].concat(k[i].slice(2));else{const j=keyAt(k,u,p);k[j]=[k[j][0],v].concat(k[j].slice(2));}}
      else c[p]=v;}
    const n=normalize(d).doc;return tidy(Object.assign(n,{source:d.source}),o);}
  // 关键帧按钮（属性旁边的小菱形）：播放头这一刻有关键帧就删掉，没有就按现在的值加一个。删光了，属性停在删之前那一刻的值
  const KEYTOL=0.000001;   // 60 帧的相邻两帧只差 0.0167 秒，不能误删旁边那颗。
  function hasKey(c,p,t){const k=c.keys&&c.keys[p];return !!(k&&k.some(e=>Math.abs(e[0]-(t-c.start))<KEYTOL));}
  // 删掉第 i 个关键帧时，它前面那一段的曲线怎么办（截断区间 p0、p1 的规矩）：
  // 前一个关键帧和被删的这个本来是同一条曲线分出来的两截（曲线名一样、前一截的 p1 正好是后一截的 p0，加关键帧时就是这样分的），
  // 合回一截 [前一截的 p0, 后一截的 p1]（是 0 到 1 就不写）；别的情况（两截曲线不一样，或本来各是一整条），前一个关键帧留它的曲线名，改成整条曲线，不留旧的 p0、p1
  function dropKey(k,i){const a=k[i-1],m=k[i];k.splice(i,1);if(!a||!a[2])return;
    const p0=a[3]==null?0:a[3],pa=a[4]==null?1:a[4],pm=m[3]==null?0:m[3],p1=m[4]==null?1:m[4];
    if(m[2]===a[2]&&Math.abs(pa-pm)<1e-5)k[i-1]=p0===0&&p1===1?[a[0],a[1],a[2]]:[a[0],a[1],a[2],p0,p1];
    else if(a.length===5)k[i-1]=[a[0],a[1],a[2]];}
  function toggleKey(doc,ids,p,t,o){const d=light(doc);
    for(const tr of d.tracks)for(let j=0;j<tr.clips.length;j++)if(!tr.locked&&ids.includes(tr.clips[j].id)&&KEYABLE[tr.kind].includes(p)&&t>=tr.clips[j].start-EPS&&t<=end(tr.clips[j])+EPS){const c=own(tr,j);
      const u=r6(clamp(t-c.start,0,c.duration)),cur=valueAt(c,p,t);const k=(c.keys&&c.keys[p])||[];const i=k.findIndex(e=>Math.abs(e[0]-u)<KEYTOL);
      if(i>=0){dropKey(k,i);if(!k.length){delete c.keys[p];c[p]=r6(cur);}}
      else{c.keys=c.keys||{};if(k.length)keyAt(k,u,p);else k.push([u,r6(cur)]);c.keys[p]=k;}
      if(c.keys&&!Object.keys(c.keys).length)delete c.keys;}
    const n=normalize(d).doc;return tidy(Object.assign(n,{source:d.source}),o);}
  // 播放头落在属性 p 的哪一段（从这一段开头那个关键帧到下一个之前）；不在两个关键帧之间回 -1
  function keySpan(c,p,t){const k=c.keys&&c.keys[p];if(!k||k.length<2)return -1;const u=t-c.start;for(let i=0;i<k.length-1;i++)if(u>=k[i][0]-KEYTOL&&u<k[i+1][0]-KEYTOL)return i;return -1;}
  // 改这一段的曲线：写在这一段开头那个关键帧上，改成整条曲线（不再是原来的一截）
  function setKeyCurve(doc,ids,p,t,name,o){if(!curveOk(name)&&!handles(name))return doc;const d=light(doc);
    for(const tr of d.tracks)for(let j=0;j<tr.clips.length;j++)if(!tr.locked&&ids.includes(tr.clips[j].id)){const c=own(tr,j);const i=keySpan(c,p,t);if(i<0)continue;const e=c.keys[p][i];c.keys[p][i]=name==='linear'?[e[0],e[1]]:[e[0],e[1],name];}
    const n=normalize(d).doc;return tidy(Object.assign(n,{source:d.source}),o);}
  function setTrack(doc,id,props){const d=light(doc);const t=d.tracks.find(x=>x.id===id);if(t)for(const k of ['muted','hidden','locked','name'])if(k in props)t[k]=props[k];return d;}
  // 加片段：落在 trackId 那条（不给就挑同类的第一条放得下的）。主轨磁吸时插在 start 那个位置
  function add(doc,kind,clip,trackId,o){
    const d=light(doc);const c=cleanClip(kind,Object.assign({},clip,{id:uid(kind[0])}));if(!c)return {doc,id:null};
    let to=d.tracks.find(t=>t.id===trackId&&t.kind===kind);
    if(!to&&kind==='video'&&!d.tracks.some(t=>t.kind==='video')){to={id:uid('t'),kind:'video',main:true,name:'',muted:false,hidden:false,locked:false,clips:[]};d.tracks.splice(0,0,to);}
    if(to&&to.main&&!to.locked&&o&&o.magnet){const at=to.clips.filter(x=>x.start+x.duration/2<=c.start).length;to.clips.splice(at,0,c);pack(to);}
    else place(d,c,to||null,kind);
    return {doc:tidy(d,o),id:c.id};
  }
  // 分离音频：画面片段的声音拿出来放到音频轨上（同样的入点、变速、音量），画面片段静音
  // 图片和定格画面（freeze）本来就没有声音（导出也不取它们的声音），不分
  function detachAudio(doc,ids,o){
    let d=light(doc);const made=[];
    for(const t of d.tracks){if(t.kind!=='video'||t.locked)continue;for(let i=0;i<t.clips.length;i++){let c=t.clips[i];if(!ids.includes(c.id)||c.freeze||c.volume===0&&!(c.keys&&c.keys.volume&&c.keys.volume.length))continue;c=own(t,i);
      made.push({media:c.media,start:c.start,duration:c.duration,in:c.in,speed:c.speed,volume:c.volume,fade_in:c.fade_in,fade_out:c.fade_out,fade_in_from:c.fade_in_from,fade_out_to:c.fade_out_to,fade_in_curve:c.fade_in_curve,fade_out_curve:c.fade_out_curve,fade_in_part:c.fade_in_part,fade_out_part:c.fade_out_part,freeze:c.freeze,keys:c.keys&&c.keys.volume?{volume:c.keys.volume}:undefined});
      c.volume=0;if(c.keys){delete c.keys.volume;if(!Object.keys(c.keys).length)delete c.keys;}}}
    const madeIds=[];for(const m of made){const r=add(d,'audio',m,null,o);d=r.doc;madeIds.push(r.id);}
    return {doc:d,ids:madeIds};
  }
  // 组合（同剪映 Ctrl+G）：几个片段记同一个组号，点一个就选中整组，拖一起走；取消组合（Ctrl+Shift+G）去掉组号
  function group(doc,ids){if(ids.length<2)return doc;const d=light(doc);const g=uid('g');for(const t of d.tracks)t.clips.forEach((c,i)=>{if(ids.includes(c.id))own(t,i).group=g;});return d;}
  function ungroup(doc,ids){const d=light(doc);const gs=new Set();for(const t of d.tracks)for(const c of t.clips)if(ids.includes(c.id)&&c.group)gs.add(c.group);
    for(const t of d.tracks)t.clips.forEach((c,i)=>{if(gs.has(c.group))delete own(t,i).group;});return d;}
  function groupOf(doc,ids){const gs=new Set(),out=new Set(ids);for(const t of doc.tracks)for(const c of t.clips)if(out.has(c.id)&&c.group)gs.add(c.group);if(!gs.size)return ids.slice();
    for(const t of doc.tracks)for(const c of t.clips)if(gs.has(c.group))out.add(c.id);return [...out];}
  // 一起拖：选中的几个片段都挪 dt 秒，各自留在自己的轨上（放不下就去同类的另一条轨）；不会挪到 0 秒以前
  function moveMany(doc,ids,dt,o){const d=light(doc);const set=new Set(ids);const all=[];
    for(const t of d.tracks){if(t.locked)continue;const keep=[];for(const c of t.clips){if(set.has(c.id))all.push({c:clone(c),t});else keep.push(c);}t.clips=keep;}
    if(!all.length)return doc;dt=Math.max(dt,-Math.min(...all.map(x=>x.c.start)));
    // 主轨磁吸：挪的这几个按原来的先后挨在一起，整块插到最前面那一个落下的位置（和拖一个时同一个算法）。原来一个一个插、插一个合拢一次，后面的按合拢后的位置算，几个片段被拆开
    const block=new Map();
    for(const {c,t} of all.sort((a,b)=>a.c.start-b.c.start)){c.start=r6(c.start+dt);
      if(t.main&&o&&o.magnet)(block.get(t)||block.set(t,[]).get(t)).push(c);
      else if(fits(t,c)){t.clips.push(c);sortTrack(t);}else{t.keep=true;place(d,c,null,t.kind);}}
    for(const [t,cs] of block){const at=t.clips.filter(x=>x.start+x.duration/2<=cs[0].start).length;t.clips.splice(at,0,...cs);pack(t);}
    for(const t of d.tracks)if(t.main)t.keep=true;return tidy(d,o);}
  // 主轨联动（同剪映「联动」，默认开）：主轨开着磁吸时删、裁、拖、变速、定格会让后面的片段前后挪，挂在主轨片段上的文字、叠加画面、音频跟着一起挪；
  // 主轨片段删掉了，挂在它上面的也一起删。「挂在上面」指开始时间落在那一段主轨片段里（锁住的轨不动）。
  // 按素材时间对应：一个挂着的片段开始在主轨片段素材的第几秒，改完以后还在那一秒（被裁掉了就贴到裁剩的开头或结尾）。
  // before、after 是改之前和改之后的文档；skip 是这一步自己动过的片段（选中删、拖的那些），不再挪。
  // 倒放开关：只给有素材、不是定格的画面片段
  function setReverse(doc,ids,on,o){const d=light(doc);for(const t of d.tracks){if(t.kind!=='video'||t.locked)continue;t.clips.forEach((c,i)=>{if(ids.includes(c.id)&&c.media&&!c.freeze){c=own(t,i);if(on)c.reverse=true;else delete c.reverse;}});}return tidy(d,o);}
  // 卡着头尾做倒放副本的第几种做法。做法改了、以前做的要重做一次，就加一；reverse.cjs 的文件名跟着换
  // 这份倒放副本管不管得住这一段：秒数盖得住；修过的成片还要是同一版（重做过的成片，照旧版倒的那份不能再用）
  const covers=(x,c,L)=>x.from<=c.in+1e-3&&x.from+(x.want||x.len)>=c.in+L-1e-3&&(!c.post_of||x.of===c.post_of)
    // 这份素材有处理过的那几秒的：只用按这一截卡着头尾做的那种（tight）。以前做的和帧对不齐，帧率会变的片源（手机、录屏）能错开几十帧，离多远都说不准，一律重做。
    // 记的是第几种做法（TIGHT）：头一种（记着 true）碰到停住不动的画面会放错，不露，也重做一次。第二种（记着 2）碰到完整帧隔得很远的 ts、mpg 会放成后面的画面，一样重做一次
    &&(!limOf(c)||x.lent||x.tight===TIGHT&&x.from>=limOf(c)[0]-1e-3&&x.from+x.len<=limOf(c)[1]+1e-3);
  // ts、mpg 没打过码的也照卡着头尾的做法倒，范围是整条片子：直接跳过去读，从下一个完整帧才开始有画面，每一小截前面缺的拿别的格顶，倒出来全错位。以前那样倒好的也重做一次
  const MPEG=/\.(ts|mts|m2ts|mpg|mpeg)$/i,limOf=c=>c.rev_lim||(MPEG.test(c.media||'')?[0,1e6]:null);
  // 这几段用不用原片（on 是用原片）：只管点到的片段，别处一个不动。以前的版本是整集一个开关（doc.post_off），碰到时先换成每一段各记各的
  function useRaw(doc,clips,ids,on,posts){const d=clone(doc),all=[];for(const t of d.tracks)for(const c of t.clips)if(c.media)all.push(c);
    const mark=(c,id,yes)=>{const l=(c.post_off||[]).filter(x=>x!==id);if(yes)l.push(id);if(l.length)c.post_off=l;else delete c.post_off;};
    for(const id of ids)if((d.post_off||[]).includes(id)){d.post_off=d.post_off.filter(x=>x!==id);const at=new Set((posts||[]).filter(p=>p.id===id).map(p=>p.media));for(const c of all)if(!at.size||at.has(c.media))mark(c,id,true);}
    for(const c of all)if(clips.includes(c.id))for(const id of ids)mark(c,id,on);
    return d;}
  // 哪几段记着用原片，放的是素材的第几秒到第几秒：[{id 后期编号, clip, from, to}]
  function rawSegs(doc){const out=[];for(const t of doc.tracks)for(const c of t.clips)for(const id of c.post_off||[])out.push({id,clip:c.id,from:c.in,to:r6(c.freeze?c.in:c.in+c.duration*c.speed)});return out;}
  // 用户在窗口里选过的（post.cjs 的 rawOk）：写的是编号，整件都算；写的是 [编号, 从, 到]，只算那几秒
  function rawAllowed(list,id,from,to){let at=from;const spans=[];for(const x of list||[])if(x===id)return true;else if(Array.isArray(x)&&x[0]===id)spans.push(x);
    for(const [,a,b] of spans.sort((p,q)=>p[1]-q[1]))if(a<=at+.05)at=Math.max(at,b);return at>=to-.05&&spans.some(([,a,b])=>a<=from+.05&&b>=from-.05);}
  // 要哪几段倒放副本还没有：[{media, from, len, of, lim 不许读到这个范围外面}]（同一份素材的几段合成一段做，少做几次）。posts 给了就先换成修过的，照修过的成片去倒
  function reverseNeeds(doc,posts,pending){const want=new Map(),of=new Map();doc=useMended(clone(doc),posts);for(const t of doc.tracks)for(const c of t.clips){if(!c.reverse||c.hidden||pending&&!pending.has(c.id))continue;const L=c.duration*c.speed;const rs=(doc.media[c.media]&&doc.media[c.media].reversed)||[];
      if(rs.some(x=>covers(x,c,L)))continue;if(c.post_of)of.set(c.media,c.post_of);const k=JSON.stringify([c.media,limOf(c)]);(want.get(k)||want.set(k,[]).get(k)).push([c.in,c.in+L]);}
    // 同一份素材里离得近（隔不到 5 秒）的几段合成一段做
    const out=[];for(const [k,spans] of want){const [media,lim]=JSON.parse(k);spans.sort((a,b)=>a[0]-b[0]);let cur=null;for(const [a,b] of spans){if(cur&&a<=cur[1]+5&&r6(b-cur[0])<=MAX_REVERSE)cur[1]=Math.max(cur[1],b);else{if(cur)out.push(cur);cur=[a,b];cur.media=media;cur.lim=lim;}}if(cur)out.push(cur);}
    return out.map(w=>({media:w.media,from:r6(w[0]),len:r6(w[1]-w[0]),...(w.lim?{lim:w.lim}:{}),...(of.has(w.media)?{of:of.get(w.media)}:{})}));}
  // 副本没做成：真缺副本的那几段改成用原片，用以前倒好的那份。whyOf(要做的那一份) 给它没做成的原因。只给出片前那一道去拦、去问，不写回时间线：
  // rev_why 是原因，rev_raw 是软件自己改成用原片的那几件（不是用户选的）。以前那份也盖不住的回 null
  const needKey=w=>JSON.stringify([w.media,w.lim||null]);
  function rawInstead(doc,posts,whyOf,pending){const d=clone(doc);let n=0;for(const t of d.tracks)if(t.kind==='video')for(const c of t.clips){if(!c.reverse||c.hidden||!c.media)continue;
      const one={...d,tracks:[{...t,clips:[c]}]},lack=reverseNeeds(one,posts,pending);if(!lack.length)continue;const was=c.post_off||[],all=(posts||[]).filter(p=>p&&p.usable&&p.kind==='replace'&&p.media===c.media&&!was.includes(p.id));
      // 先只改没做成的那一件，别的处理过的照旧；这样还缺的，才几件一起改
      const only=all.filter(p=>lack.some(w=>w.media===p.output||w.lim&&w.media===p.media&&(Math.abs(p.from-w.lim[1])<1e-3||Math.abs(lasts(p)-w.lim[0])<1e-3)));let ok=false;
      for(const ids of [only,all]){if(!ids.length)continue;c.post_off=[...was,...ids.map(p=>p.id)];c.rev_raw=ids.map(p=>p.id);c.rev_why=whyOf(lack[0])||'';if(!reverseNeeds(one,posts).length){ok=true;break;}}
      if(!ok)return null;n++;}
    return n?d:null;}
  // 做好的一份（r）记进素材表，w 是当初要的那一段：同一份文件的、照旧版成片倒的都换掉。片子没有要的那么长时（少做了几帧），另记当初要的长度 want：能倒的都倒了，算盖住，不够的停在最后一帧，不然会当成没盖住、没完没了地重做
  function keepReversed(m,r,w){const of=w&&w.of,want=w&&w.len>r.len+1e-3?{want:w.len}:{};
    m.reversed=(m.reversed||[]).filter(x=>x.file!==r.file&&(!of||x.of===of)&&(x.tight===TIGHT||!MPEG.test(w&&w.media||''))).concat([{from:r.from,len:r.len,file:r.file,...want,...(of?{of}:{}),...(w&&w.lim?{tight:TIGHT}:{})}]);return m;}
  function link(before,after,skip){
    const bm=before.tracks.find(t=>t.main),am=after.tracks.find(t=>t.main);if(!bm||!am)return {doc:after,moved:0,removed:0};
    const now=new Map(am.clips.map(c=>[c.id,c]));const skipped=new Set(skip||[]),had=new Set(bm.clips.map(c=>c.id));
    // 主轨上每一段改完以后在哪：没变的不用管
    let changed=false;for(const c of bm.clips){const n=now.get(c.id);if(!n||Math.abs(n.start-c.start)>EPS||Math.abs(n.duration-c.duration)>EPS||Math.abs((n.in||0)-(c.in||0))>EPS||n.speed!==c.speed){changed=true;break;}}
    if(!changed)return {doc:after,moved:0,removed:0};
    const owner=t=>{const c=clipAt(bm,t);return c||null;};
    const d=light(after);let moved=0,removed=0;
    for(const tr of d.tracks){if(tr.main||tr.locked)continue;const bt=before.tracks.find(x=>x.id===tr.id);if(!bt)continue;const olds=new Map(bt.clips.map(x=>[x.id,x]));
      const keep=[];
      for(let c of tr.clips){const old=olds.get(c.id);if(!old||skipped.has(c.id)||Math.abs(old.start-c.start)>EPS){keep.push(c);continue;}
        const o=owner(old.start);if(!o){keep.push(c);continue;}const n=now.get(o.id);
        if(!n){if(find(after,o.id)){keep.push(c);continue;}removed++;continue;}
        let t;if(o.freeze||n.freeze)t=n.start+Math.min(old.start-o.start,n.duration-EPS);
        else{const s=o.in+(old.start-o.start)*o.speed;
          // 分割出来的后半段是新片段：素材那一秒落在哪一段就跟哪一段
          const span=x=>!x.freeze&&s>=x.in-EPS&&s<x.in+x.duration*x.speed-EPS;let m=span(n)?n:am.clips.find(x=>!had.has(x.id)&&x.media===o.media&&span(x))||n;
          t=m.start+(s-m.in)/m.speed;t=Math.min(Math.max(t,m.start),m.start+m.duration-1e-3);}
        t=Math.max(0,r6(t));if(Math.abs(t-c.start)>EPS){c=Object.assign({},c,{start:t});moved++;}keep.push(c);}
      tr.clips=keep;}
    // 挪完以后同一条轨上叠在一起的，照常挪到新的一条轨上（不悄悄丢）
    const n=normalize(d).doc;n.source=d.source;return {doc:n,moved,removed};}
  // ---- 放出来的样子（预览和导出都只认这一份）----
  // 做好的那几秒放完以后，最后那张画面还停到素材的第几秒：声音比画面长一小截的（hold）、下一帧来得晚的（until，post.cjs 照素材里每一帧真的时刻读的）
  const lasts=p=>{const e=p.from+p.duration;return Math.max(e,e+(p.hold||0),p.until||e);};
  // 结尾多出来不超过这么一点的，是打码那边往里让出来的：写到毫秒的让 1 毫秒，写两位小数的让 6 毫秒
  const slim=p=>Math.max(1e-3,Math.min(6e-3,(p.frame_dur||0)/2))+2e-6;
  // 定格随片段搬走也用同一终点。下一帧还没来时仍显示上一张，另算命令让出来的几毫秒。入点只存到微秒。
  const freezeEnd=(p,next=Infinity)=>r6(Math.min(next,Math.max(lasts(p)+(p.hold?1e-3:0),p.from+p.duration+(p.still||0),p.asked||0)));
  // 前后紧挨着的另一件处理过的：后面那件从素材第几秒开始，前面那件的最后一张停到第几秒。各管各的那几秒，补的那一小截不占到人家那里去，不然接缝上放哪一件要看谁先轮到
  function nearby(posts,p,off){const by=posts.filter(q=>q!==p&&q.media===p.media&&!(off||[]).includes(q.id)),e=p.from+p.duration+EPS;
    return [Math.min(...by.filter(q=>q.from>p.from&&q.from+q.duration>e).map(q=>q.from)),Math.max(...by.filter(q=>q.from<p.from).map(q=>Math.min(lasts(q),p.from)))];}
  // 停着的那几截原来的声音（useMended 放进 tails 的），一条画面轨配一条声音轨。按先后排：某一刻是哪一段（clipAt）是二分找的
  const tailTracks=tails=>[...new Set(tails.map(x=>x.track))].map(t=>({id:t.id+'~tail',kind:'audio',name:'',muted:t.muted,hidden:false,locked:false,clips:tails.filter(x=>x.track===t).map(x=>x.clip).sort((a,b)=>a.start-b.start)}));
  // 后期修好的那几段换成修过的成片（flatten 第一步）。倒放的片段也换：记着还要倒着放，后面拿成片去倒
  // tails 给了就把画面停着的那一小截原来的声音放进去：定格没有声音，不补的话这一小截是哑的，放慢了更长
  function useMended(d,list,tails){const off=new Set(d.post_off||[]),posts=(list||[]).filter(p=>p&&p.usable&&p.kind==='replace'&&!off.has(p.id));
    if(posts.length)for(const t of d.tracks){if(t.kind==='text')continue;
      for(const p of posts){if(t.kind==='audio'&&p.sound==='不变')continue;const out=[],pe=p.from+p.duration,far=slim(p)+(p.still||0),sides=nearby(posts,p);
        for(const c of t.clips){if(c.media!==p.media||c.solid||c.post||(c.post_off||[]).includes(p.id)){out.push(c);continue;}
          // 定格在补尾时取成片的最后一张。下一件处理过的开始以后，只能用下一件。
          const [next,prev]=c.post_off?nearby(posts,p,c.post_off):sides,stay=Math.min(lasts(p),Math.max(pe,next));
          if(c.freeze){const fd=p.frame_dur||0,on=c.in<freezeEnd(p,next);
            if(on&&c.in>=Math.max(prev-5e-6,p.from-(p.early?p.early+1e-3:.002)))out.push(Object.assign(clone(c),{media:p.output,in:r6(p.out_from+clamp(c.in-p.from,0,Math.max(0,p.duration+(p.still||0)-fd))),post:p.id}));else out.push(c);continue;}
          const s0=Math.max(c.in,p.from),s1=Math.min(c.in+c.duration*c.speed,pe);
          // 画面放完、声音还有一小截（hold），画面还没开始、声音先响（early）：那里放着的是没处理过的最后一帧、第一帧，换成处理好的那一帧停着
          // 头尾只差着一小条的也这样换：处理的那几帧就是照这一段的头尾挑的，头上最多差 1 毫秒，结尾写到毫秒的差 1 毫秒、写两位小数的差 6 毫秒（post 那边让出来的）。
          // 这一条里放着的是没处理过的前一帧、后一帧，出片取的那一刻落在里面就整整露一格。差得更多的是真有一段没处理，照旧放原片，出片前会问
          const v=t.kind==='video',end=c.in+c.duration*c.speed,lead=p.from-(p.early||0)-c.in;
          // 最后那张还停着的那一截一直盖着；这一段到这里就完了的，剩下那一小截也盖上，单独切下来的那一小截也算
          const lo=!v||c.in>=p.from||prev>=p.from-EPS?null:lead<=1.002e-3?Math.max(c.in,prev):p.early?p.from-p.early-1e-3:null,hi=!v||end<=pe||next<=pe+EPS?null:end<=stay+far?Math.min(end,next):stay>Math.max(pe,c.in)+EPS?Math.min(stay+(p.hold?1e-3:0),next):null;
          if(s1-s0<=EPS&&lo==null&&hi==null){out.push(c);continue;}
          // 素材的 [x, y) 在这一段里是哪几秒；倒放时素材的结尾先放出来
          const at=(x,y)=>c.reverse?[(end-y)/c.speed,(end-x)/c.speed]:[(x-c.in)/c.speed,(y-c.in)/c.speed],parts=[];
          const put=(x,y,tag,more)=>{const [a,b]=at(x,y);if(b-a>EPS)parts.push(Object.assign(piece(c,t.kind,Math.max(0,a),Math.min(c.duration,b)),{id:c.id+tag},more));};
          const voice=(x,y,tag,on)=>{if(!tails||!v||c.reverse||p.sound!=='不变'&&!on)return;const [a,b]=at(x,y);if(b-a<=EPS)return;const n=Object.assign(piece(c,t.kind,Math.max(0,a),Math.min(c.duration,b)),{id:c.id+tag});for(const k of ['transition','effects','post_off','raw_span'])delete n[k];tails.push({track:t,clip:n});};
          const stop=x=>({media:p.output,in:r6(x),freeze:true,reverse:undefined,post:p.id}),m0=lo!=null&&s0>=Math.min(end,p.from)-EPS?lo:null,m1=hi!=null&&s1<=Math.max(c.in,pe)+EPS?hi:null;
          const x0=m0!=null?m0:s1-s0>EPS?s0:Math.max(c.in,pe),x1=m1!=null?m1:s1-s0>EPS?s1:Math.min(end,p.from);
          put(c.in,x0,c.reverse?'~b':'~a');
          if(m0!=null){put(m0,Math.min(end,p.from),'~ph',stop(p.out_from));voice(m0,Math.min(end,p.from),'~sh');}
          if(s1-s0>EPS)put(s0,s1,'~p',{media:p.output,in:r6(p.out_from+s0-p.from),post:p.id,...(c.reverse&&p.version?{post_of:p.version}:{})});
          if(m1!=null)put(Math.max(c.in,pe),m1,'~pq',stop(p.out_from+Math.max(0,p.duration+(p.still||0)-(p.frame_dur||5e-3)))),voice(Math.max(c.in,pe),m1,'~sq',!p.hold&&m1<end-EPS);   // 换了声音的那几件只管做好的那几秒：后面还接着放的，这一截自己的声音留着
          put(x1,end,c.reverse?'~a':'~b');
          for(const x of parts)if(x.reverse===undefined)delete x.reverse;out.push(...(c.reverse?parts.reverse():parts));}
        t.clips=out;}}
    // 没处理过的那一截倒着放：记下前后紧挨着哪两段处理过的，做副本、挑副本都不许越过去
    for(const t of d.tracks)if(t.kind==='video')for(const c of t.clips)if(c.reverse&&!c.post&&c.media){const lo=c.in+1e-3,hi=c.in+c.duration*c.speed-1e-3,near=posts.filter(p=>p.media===c.media&&!(c.post_off||[]).includes(p.id));
      const a=near.map(lasts).filter(x=>x<=lo),b=near.map(p=>p.from).filter(x=>x>=hi);if(a.length||b.length)c.rev_lim=[r6(Math.max(0,...a)),r6(Math.min(1e6,...b))];}
    return d;}
  // 倒放的片段换成倒好的副本（flatten 第二步）
  function useReversed(d){
    // 倒放：换成倒着放的副本里对应的那一段（正着放）；还没有副本的先停在开头那一帧，记下 pending_reverse，页面去做副本、导出会先等它
    for(const t of d.tracks){if(t.kind==='text')continue;for(const c of t.clips){if(!c.reverse)continue;const L=c.duration*c.speed;const rs=(d.media[c.media]&&d.media[c.media].reversed)||[];
      const p=rs.find(x=>covers(x,c,L));delete c.reverse;delete c.rev_lim;
      if(p){c.media=p.file;c.in=r6(Math.max(0,p.from+p.len-(c.in+L)));}else{c.pending_reverse=true;c.pending_id=c.id;c.in=r6(Math.max(c.in,c.in+L-1e-3));c.freeze=true;}}}
    return d;}
  // flatten 把时间线文件里的「做法」换成一条条最基本的片段：后期修好的那几段换成修过的成片、转场换成两条叠在一起的片段加渐隐渐显、藏起来的片段去掉。
  // 预览和导出读的都是 flatten 出来的这一份，所以两边算的是同一个东西。o.posts 是后期那边能换进来的段（post.cjs 的 pieces），o.mediaDur(rel) 给素材长度。
  function flatten(doc,o){o=o||{};const d=light(doc);const md=rel=>{const v=o.mediaDur?o.mediaDur(rel):0;return v>0?v:(d.media[rel]&&d.media[rel].duration)||0;};
    for(const t of d.tracks)t.clips=t.clips.filter(c=>!c.hidden);
    // 下面两步（useMended、useReversed）是原地改的，别的文件也直接拿一个片段来用、改完接着读它（mended-out.cjs）。这里的片段和时间线共用，倒放的先换一份新的再给它们改
    for(const t of d.tracks)t.clips.forEach((c,i)=>{if(c.reverse)own(t,i);});
    // 选了用原片的那一段原来是素材的哪几秒：后面转场会把它拉长，核「是不是用户选的」要照原来的算（post-guard.cjs）
    for(const t of d.tracks)t.clips.forEach((c,i)=>{if(c.post_off){c=own(t,i);c.raw_span=[c.in,r6(c.freeze?c.in:c.in+c.duration*c.speed)];}});
    // 特效按原来这一段的开头和长度算：转场、后期换段切出来的每一截都记着
    for(const t of d.tracks)if(t.kind==='video')t.clips.forEach((c,i)=>{if(c.effects){c=own(t,i);c.fx_t0=c.start;c.fx_len=c.duration;c.fx_id=c.id;}});
    const tails=[];useMended(d,o.posts,tails);d.tracks.push(...tailTracks(tails));
    // 导工程会先截出这一段，再倒放。转场拿不到这份副本以外的帧。
    const trimmed=new Set();
    if(o.trimReverse)for(const t of d.tracks)for(const c of t.clips)if(c.reverse&&c.rev_lim)trimmed.add(c);
    useReversed(d);
    const tracks=[];
    for(const t of d.tracks){if(t.kind!=='video'||!t.clips.some(c=>c.transition)){tracks.push(t);continue;}
      const cs=t.clips,n=cs.length;const below={id:t.id+'~below',kind:'video',name:'',muted:true,hidden:t.hidden,locked:false,clips:[]};
      const upper={id:t.id+'~upper',kind:'video',name:'',muted:t.muted,hidden:t.hidden,locked:false,clips:[]};
      // 每个分割点上的转场：只认首尾相接的两段；时长不超过两边各自的长度（一段两头都有转场时各占不到一半）
      const tr=new Array(n).fill(null);
      for(let i=0;i+1<n;i++){const a=cs[i],b=cs[i+1];if(!a.transition||Math.abs(b.start-end(a))>1e-3)continue;const dd=Math.min(a.transition.duration,a.duration,b.duration);if(dd>0.02)tr[i]={kind:a.transition.kind,d:dd,cut:end(a)};}
      const lane=new Array(n).fill(0);for(let i=1;i<n;i++)lane[i]=tr[i-1]&&overlaps(tr[i-1].kind)?1-lane[i-1]:0;
      const base=[],lights=[],ar=d.canvas&&d.canvas.width>0&&d.canvas.height>0?d.canvas.width/d.canvas.height:16/9;
      for(let i=0;i<n;i++){const c=cs[i];const L=tr[i-1],R=tr[i];
        const hl=L&&!trimmed.has(c)&&overlaps(L.kind)?L.d/2:0,hr=R&&!trimmed.has(c)&&overlaps(R.kind)?R.d/2:0;
        let p=hl||hr?piece(c,t.kind,-hl,c.duration+hr):L||R||c.transition?clone(c):c;if(p!==c)delete p.transition;
        // 叠化：两段在分割点前后各叠半个转场；下面那段不透明，上面那段渐显（进来的）或渐隐（出去的），声音交叉淡入淡出
        // 转场（fx.js）：关键帧照表加；在上层的那段要遮的，记下蒙版窗口，等下面切好了再给窗口里那一截带上蒙版。片段自己有蒙版的，那一头照叠化做
        const wins=[];
        const fxT=(T,side,at)=>{if(!FX||!FX.isTrans(T.kind))return false;FX.transKeys(p,T.kind,side,at,T.d,c.keys,ar);if(side===1){const l=FX.transLight(T.kind,c.id,T.cut,T.d,ar);if(l)lights.push(l);}if(lane[i]!==1)return true;
          const w=FX.transMask(T.kind,side,!!c.mask,ar);if(w&&w!=='own')wins.push(Object.assign(w,{t0:p.start+at,t1:p.start+at+T.d,side}));
          else if(w==='own'||FX.transFade(T.kind,ar)){if(side)p.alpha_in=T.d;else p.alpha_out=T.d;}return true;};
        if(hl){p.fade_in=L.d;if(!fxT(L,1,0)){if(lane[i]===1&&(L.kind==='dissolve'||MOVES[L.kind].fade))p.alpha_in=L.d;moveIn(p,L.kind,1,0,L.d,c.keys);}}
        if(hr){p.fade_out=R.d;if(!fxT(R,0,p.duration-R.d)){if(lane[i]===1&&(R.kind==='dissolve'||MOVES[R.kind].fade))p.alpha_out=R.d;moveIn(p,R.kind,0,p.duration-R.d,R.d,c.keys);}}
        // 闪黑、闪白：前一段渐隐、后一段渐显，下面垫一块纯色
        if(L&&!overlaps(L.kind))p.alpha_in=L.d/2;
        if(R&&!overlaps(R.kind)){p.alpha_out=R.d/2;below.clips.push({id:c.id+'~flash',start:r6(R.cut-R.d/2),duration:r6(R.d),media:'',solid:R.kind==='white'?'#ffffff':'#000000',in:0,speed:1,volume:0,fade_in:0,fade_out:0,
          x:0,y:0,scale:1,rotation:0,opacity:1,flip_h:false,flip_v:false,freeze:true});}
        // 往前拉长时素材开头不够：不够的那一截停在第一帧；往后拉长时素材结尾不够：停在最后一帧
        const parts=[];const moving=!p.freeze&&!p.solid;
        if(moving&&p.in<-EPS){const lack=-p.in/p.speed;const head=piece(p,'video',0,lack);head.id=c.id+'~h';head.freeze=true;head.in=0;Object.assign(head,{x:valueAt(p,'x',p.start),y:valueAt(p,'y',p.start),scale:valueAt(p,'scale',p.start),rotation:valueAt(p,'rotation',p.start)});   // 画面停在第一帧，关键帧（转场的推、甩、弹出、模糊）照走，不删，不然前半截整个不动
          parts.push(head);p=Object.assign(piece(p,'video',lack,p.duration),{id:p.id});p.in=Math.max(0,p.in);}
        const len=md(p.media);
        if(moving&&len>0&&p.in+p.duration*p.speed>len+EPS){const keep=Math.max(0,(len-p.in)/p.speed);const fps=d.canvas.fps||30;
          if(keep>EPS){const tail=piece(p,'video',keep,p.duration);tail.id=c.id+'~t';tail.freeze=true;tail.in=r6(Math.max(0,len-1/fps));parts.push(Object.assign(piece(p,'video',0,keep),{id:p.id}),tail);}
          else{p=Object.assign({},p,{freeze:true,in:r6(Math.max(0,len-1/fps))});parts.push(p);}}
        else parts.push(p);
        for(const q of wins.length?FX.maskParts(parts,wins,piece):parts)(lane[i]===1?upper.clips:base).push(q);}
      if(below.clips.length)tracks.push(below);
      tracks.push(Object.assign({},t,{clips:base.sort((a,b)=>a.start-b.start)}));
      if(upper.clips.length)tracks.push(Object.assign(upper,{clips:upper.clips.sort((a,b)=>a.start-b.start)}));
      if(lights.length)tracks.push({id:t.id+'~light',kind:'video',name:'',muted:true,hidden:t.hidden,locked:false,clips:lights.sort((a,b)=>a.start-b.start)});}   // 闪光推近、曝光叠化的那层光（fx.js）
    // 特效（fx.js）最后展开：并进每一截的关键帧和调色，叠的层放在紧挨着它上面
    const AR=d.canvas&&d.canvas.width>0&&d.canvas.height>0?d.canvas.width/d.canvas.height:16/9;
    // 转场把两边的片段各往外多放了一点：多出来的那一点碰到处理过的那几秒，也要换
    useMended({post_off:d.post_off,tracks},o.posts);
    d.tracks=FX?FX.applyEffects(tracks,AR,{valueAt,interp,piece,r6,curve}):tracks;return d;}
  // 分割点上能不能放转场：同一条画面轨上首尾相接的两段
  function transitionAt(doc,trackId,t){const tr=doc.tracks.find(x=>x.id===trackId);if(!tr||tr.kind!=='video')return null;
    for(let i=0;i+1<tr.clips.length;i++){const a=tr.clips[i],b=tr.clips[i+1];if(Math.abs(end(a)-t)<1e-3&&Math.abs(b.start-end(a))<1e-3)return {a,b,index:i};}return null;}
  // 被上层画面整个盖住、成片里看不全的转场：[{key:'前一段编号|盖住它的那段编号', seam:前一段编号, at:切点秒, part:'all'|'head'|'tail', maybe:素材}, …]。只照摆法算，不读画面：
  // 上层那段在转场的前半或后半一直在、不透明、没蒙版没混合、四边都盖到画布边；part 是盖住了整个、前半还是后半。
  // mov、webm、png 这类有的带透明有的不带：maybe 写上它的素材，页面问过像素格式再说（和 plugins/cut/seam_cover.py 同一个意思，那边逐点细算）
  const MAYBE_CLEAR=/\.(mov|webm|mkv|avi|png|webp|gif|apng|tiff?)$/i;
  function wholeCover(doc,c,from,to){const W=doc.canvas.width,H=doc.canvas.height;
    if(c.start>from+1e-3||end(c)<to-1e-3||c.adjust||c.blend||maskOf(c))return false;
    const m=doc.media[c.media]||{},mw=c.solid?W:m.width||W,mh=c.solid?H:m.height||H;
    return [.1,.5,.9].every(k=>{const L=layout(c,mw,mh,W,H,from+(to-from)*k);
      return L.opacity>=.999&&Math.abs(L.rotation%180)<1e-3&&L.cx-L.w/2<=1&&L.cx+L.w/2>=W-1&&L.cy-L.h/2<=1&&L.cy+L.h/2>=H-1;});}
  function coveredSeams(doc){const out=[];
    doc.tracks.forEach((tr,i)=>{if(tr.kind!=='video'||tr.hidden)return;const cs=tr.clips.filter(c=>!c.hidden);
      cs.forEach((a,k)=>{const b=cs[k+1],t=end(a);if(!a.transition||!b||Math.abs(b.start-t)>1e-3)return;
        const d=Math.min(a.transition.duration,a.duration,b.duration)/2;if(d<=.01)return;
        for(const up of doc.tracks.slice(i+1)){if(up.kind!=='video'||up.hidden)continue;
          for(const c of up.clips){if(c.hidden)continue;const head=wholeCover(doc,c,t-d,t),tail=wholeCover(doc,c,t,t+d);if(!head&&!tail)continue;
            out.push({key:a.id+'|'+c.id,seam:a.id,at:t,part:head&&tail?'all':head?'head':'tail',maybe:!c.solid&&MAYBE_CLEAR.test(c.media||'')?c.media:null});}}});});
    return out;}
  function setTransition(doc,clipId,kind,dur,o){const d=light(doc),f=find(d,clipId);if(!f||f.track.locked||f.track.kind!=='video')return doc;f.clip=own(f.track,f.index);
    if(kind)f.clip.transition={kind,duration:r6(clamp(dur||0.5,0.1,5))};else delete f.clip.transition;return tidy(d,o);}
  // 分割点：所有片段的开始和结束，排好去重（↑ ↓ 跳上一个、下一个）
  function cuts(doc){const s=new Set([0]);for(const t of doc.tracks)for(const c of t.clips){s.add(r6(c.start));s.add(r6(end(c)));}return [...s].sort((a,b)=>a-b);}
  // 吸附：拖动时离这些点近（px 换算成秒以内）就贴上去
  function snap(points,t,tol){let best=t,dist=tol;for(const p of points){const d=Math.abs(p-t);if(d<dist){dist=d;best=p;}}return best;}
  function snapPoints(doc,playhead,skipIds){const s=new Set([0,playhead]),skip=skipIds&&new Set(skipIds);for(const t of doc.tracks)for(const c of t.clips){if(skip&&skip.has(c.id))continue;s.add(c.start);s.add(end(c));}for(const m of doc.markers)s.add(m.t);return [...s];}
  // 撤销和恢复：存整份文档的副本。总大小超过上限时丢最旧的
  // 退回去的那一份：轨道和片段还是当时那几个对象，没变过的不用重建
  const back=e=>{const {tracks,...rest}=e.doc;return Object.assign(JSON.parse(JSON.stringify(rest)),{tracks});};
  class History{
    constructor(limit,maxBytes){this.limit=limit||100;this.max=maxBytes||64e6;this.past=[];this.future=[];}
    push(doc,label){const s=docText(doc);this.past.push({s,label,doc});this.future=[];let total=this.past.reduce((n,x)=>n+x.s.length,0);while(this.past.length>this.limit||(total>this.max&&this.past.length>1)){total-=this.past.shift().s.length;}}
    undo(cur){const p=this.past.pop();if(!p)return null;this.future.push({s:docText(cur),label:p.label,doc:cur});return {doc:back(p),label:p.label};}
    redo(cur){const f=this.future.pop();if(!f)return null;this.past.push({s:docText(cur),label:f.label,doc:cur});return {doc:back(f),label:f.label};}
    clear(){this.past=[];this.future=[];}
  }
  // 时间写成 00:00:00:00（时:分:秒:帧，同剪映）
  function timecode(t,fps){const f=Math.max(0,Math.round(t*fps)),fr=Math.round(fps),ff=f%fr,s=Math.floor(f/fr),hh=Math.floor(s/3600),mm=Math.floor(s/60)%60,ss=s%60;const p=n=>String(n).padStart(2,'0');return p(hh)+':'+p(mm)+':'+p(ss)+':'+p(ff);}
  function emptyDoc(name,canvas){return normalize({name,canvas:canvas||{width:1920,height:1080,fps:30},tracks:[{kind:'video',main:true,clips:[]}]}).doc;}
  // SRT 字幕读成文字片段：时间按「时:分:秒,毫秒」，同一条里的几行用换行接起来；读不出时间的条目跳过
  function parseSrt(text){const out=[];const blocks=String(text||'').replace(/^﻿/,'').replace(/\r\n?/g,'\n').split(/\n\s*\n/);
    const ts=s=>{const m=/(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})/.exec(s);return m?(+m[1])*3600+(+m[2])*60+(+m[3])+(+m[4].padEnd(3,'0'))/1000:null;};
    for(const b of blocks){const lines=b.split('\n').filter(l=>l.trim()!=='');const i=lines.findIndex(l=>l.includes('-->'));if(i<0)continue;
      const [a,z]=lines[i].split('-->');const s=ts(a),e=ts(z);const words=lines.slice(i+1).join('\n').replace(/<[^>]*>/g,'').replace(/\{\\[^}]*\}/g,'').trim();
      if(s==null||e==null||!(e>s)||!words)continue;out.push({start:r6(s),duration:r6(e-s),text:words});}
    return out;}
  // 整份字幕加成一条新的文字轨（剪映导入字幕也是新开一条）：白字黑边，放在画面下方
  function addSubtitles(doc,items,style){const d=clone(doc);
    const clips=items.map(x=>Object.assign({start:x.start,duration:x.duration,text:x.text,size:7.2,color:'#ffffff',stroke_color:'#000000',stroke_width:0.35,y:-0.8},style||{}));
    d.tracks.push({kind:'text',name:'字幕',clips});const n=normalize(d).doc;return Object.assign(n,{source:d.source});}
  function folderKey(folder){return (root.CreatorMedia || require('../media-url.js')).key(folder);}
  const api={TIGHT,MAX_REVERSE,slim,freezeEnd,tailTracks,keep,clipText,light,docText,MOVES,fxOf,fillOf,fillScale,FILL_OVER,maskOf,maskAlpha,maskAt,maskKeyed,MASK_KEYS,MASKS,BLENDS,CURVES,handles,curve,part,keyAt,keySpan,setKeyCurve,folderKey,parseSrt,addSubtitles,FORMAT,VERSION,ABOUT,LIMITS,EPS,KEYABLE,TRANS,uid,normalize,duration,clipAt,sourceTime,layout,textPx,gainAt,valueAt,alphaAt,cropBox,adjustCss,interp,cutKeys,piece,setValue,toggleKey,hasKey,flatten,link,setReverse,useMended,useReversed,keepReversed,rawInstead,needKey,useRaw,rawSegs,rawAllowed,reverseNeeds,group,ungroup,groupOf,moveMany,transitionAt,coveredSeams,setTransition,find,split,trimTo,remove,move,resize,shrinkToMedia,setProps,setTrack,add,detachAudio,cuts,snap,snapPoints,History,timecode,emptyDoc,clone,end,pack,r6};
  api.LABELS=LABELS;
  api.findMany=findMany;
  Object.assign(api,{rational,trackSlots,exportTexts});
  root.CutModel=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window==='undefined'?globalThis:window);
