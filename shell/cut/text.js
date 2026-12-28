// 文字片段画在画布上：预览每一帧、导出时给每条文字画的透明图都只用这里的 block()，所以导出来的字和预览里一模一样。
// draw(ctx,c,W,H,k,t)：ctx 是 2D 画布；c 是文字片段；W、H 是时间线画布的大小；k 是时间线画布的一个像素在这块画布上是几个像素；t 是时间线上的第几秒（关键帧、渐显渐隐按它算）。
(function(root){
  'use strict';
  const M=root.CutModel||(typeof require==='function'?require('./model.js'):null);
  const MAC=typeof navigator!=='undefined'&&/Mac/.test(navigator.platform||'');
  // 苹果的苹方是按需下载的，没下的电脑靠后面那两种自带的
  const FALLBACK='"Microsoft YaHei","PingFang SC",'+(MAC?'"Hiragino Sans GB","Songti SC",':'')+'"Noto Sans CJK SC","Source Han Sans SC",sans-serif';
  // 花字样式里写的是 Windows 的字体名，苹果上换成自带的同一类；别的系统上是空表，画出来和原来一样
  const SAME=MAC?{KaiTi:'Kaiti SC',SimSun:'Songti SC',FangSong:'STFangsong',SimHei:'Heiti SC'}:{};
  function rgba(hex,a){const n=parseInt(String(hex||'#000000').slice(1),16);return 'rgba('+(n>>16&255)+','+(n>>8&255)+','+(n&255)+','+a+')';}
  // 断行：中日韩文字一个字一断，英文按词断；原文里的换行照留
  function wrap(ctx,text,max){const out=[];
    for(const para of String(text).split(/\r?\n/)){
      const tokens=para.match(/[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|./gu)||[''];let line='';
      for(const tok of tokens){const next=line+tok;if(line&&ctx.measureText(next.trimEnd()).width>max){out.push(line.trimEnd());line=tok.trimStart();}else line=next;}
      out.push(line.trimEnd());}
    return out;}
  // 一条文字在锚点（片段 x、y 指的那一点）周围怎么排：字号 px、断好的行、最宽一行、背景块、描边粗细，以及画出来最远伸到锚点外多少（半宽、半高）
  function measure(ctx,c,px,W,k,H){
    ctx.font=(c.italic?'italic ':'')+(c.bold?'bold ':'')+px.toFixed(2)+'px '+(c.font?'"'+c.font.replace(/"/g,'')+'",'+(SAME[c.font]?'"'+SAME[c.font]+'",':''):'')+FALLBACK;
    // 字间距、行间距按字号的几倍；没写就是 0，排出来和原来一模一样
    const ls=(c.letter_spacing||0)*px;if('letterSpacing' in ctx)ctx.letterSpacing=ls.toFixed(2)+'px';
    const lh=px*Math.max(0.5,1.25+(c.line_spacing||0));
    const f=c.fx||{},fxReach=(f.stroke2_width||0)*px*0.3+(f.depth||0)*px*0.25+(f.glow?(f.glow_size||0.3)*px*0.9:0)+(f.hl&&f.hl_bg&&!f.hl_line?px*0.05:0);   // 花字伸出去的
    const shadowReach=c.shadow>0?((c.shadow_distance??0.06)+(c.shadow_blur??0.1)+0.04)*px:0;
    if(c.vertical){
      // 竖排：从右往左一列一列排，一列最多占画布高的 line_width 那么多，每个字占一格（字号加字间距）
      const step=Math.max(px*0.3,px+ls),max=Math.max(1,Math.floor((c.line_width||0.82)*(H||W)*k/step));const cols=[];
      for(const para of String(c.text).split(/\r?\n/)){const chars=Array.from(para.replace(/\s+/g,' '));if(!chars.length){cols.push([]);continue;}
        for(let i=0;i<chars.length;i+=max)cols.push(chars.slice(i,i+max));}
      const longest=Math.max(1,...cols.map(x=>x.length)),maxW=Math.max(1,cols.length*lh),total=longest*step;
      const pad=px*0.25,sw=(c.stroke_width||0)*px*0.3;const reach=Math.max(sw,shadowReach)+2+fxReach;
      return {px,lines:cols.map(x=>x.join('')),cols,vertical:true,step,lh,total,maxW,pad,sw,ls:0,hw:maxW/2+(c.bg_alpha>0?pad:0)+reach,hh:total/2+(c.bg_alpha>0?pad*0.6:0)+reach+(c.shadow>0?px*0.06:0)};}
    const lines=wrap(ctx,c.text,(c.line_width||0.82)*W*k);const total=lh*lines.length;
    const widths=lines.map(l=>ctx.measureText(l).width-(l?ls:0)),maxW=Math.max(1,...widths);const pad=px*0.25,sw=(c.stroke_width||0)*px*0.3;
    const reach=Math.max(sw,shadowReach)+2+fxReach;
    return {px,lines,lh,total,maxW,pad,sw,ls,hw:maxW/2+(c.bg_alpha>0?pad:0)+reach,hh:total/2+(c.bg_alpha>0?pad*0.6:0)+reach+(c.shadow>0?px*0.06:0)};}
  // 花字：发光、立体厚度、外面第二圈描边画在原来的阴影、描边、字下面；字的渐变见 block 里的 fillStyle。字段说明见 model.js 的 fxOf
  // 关键词在这一行里的位置：[左边的横坐标, 宽]（横坐标和 ax 同一套，按对齐方式算出这一行从哪开始）
  function spans(ctx,c,s,ax){const f=c.fx;if(!f||!f.hl)return [];const w=ctx.measureText(s).width,al=c.align||'center',x0=al==='left'?ax:al==='right'?ax-w:ax-w/2,out=[];
    for(const word of f.hl.split('|')){if(!word)continue;let i=s.indexOf(word);while(i>=0){out.push([x0+ctx.measureText(s.slice(0,i)).width,ctx.measureText(word).width,word]);i=s.indexOf(word,i+word.length);}}return out;}
  const PEN=0.05;   // 荧光笔比词左右各宽出字号的几倍
  function fxOver(ctx,c,m,s,ax,y){const f=c.fx,px=m.px;ctx.save();ctx.textAlign='left';
    for(const [x,w,word] of spans(ctx,c,s,ax)){
      // 荧光笔垫满整个字高，画在描边、阴影上面，再把词重写一遍：深色底条、黑描边都不会从字里透出来
      if(f.hl_bg&&!f.hl_line){ctx.fillStyle=f.hl_bg;ctx.fillRect(x-px*PEN,y-px*0.58,w+px*PEN*2,px*1.16);ctx.fillStyle=f.hl_color||c.color||'#ffffff';ctx.fillText(word,x,y);}
      else if(f.hl_color){ctx.fillStyle=f.hl_color;ctx.fillText(word,x,y);}
      if(f.hl_line){ctx.fillStyle=f.hl_bg||f.hl_color||c.color||'#ffffff';ctx.fillRect(x,y+px*0.52,w,Math.max(2,px*0.09));}}ctx.restore();}
  function fxUnder(ctx,c,m,s,ax,y){const f=c.fx,px=m.px,outer=m.sw+(f.stroke2_width||0)*px*0.3;ctx.save();ctx.lineJoin='round';
    if(f.glow){ctx.shadowColor=f.glow;ctx.shadowBlur=px*(f.glow_size||0.3)*0.9;ctx.fillStyle=f.glow;ctx.fillText(s,ax,y);ctx.fillText(s,ax,y);ctx.shadowBlur=0;}
    if(f.depth){const n=Math.max(1,Math.round(f.depth*px*0.25));ctx.fillStyle=f.depth_color||'#000000';ctx.strokeStyle=f.stroke2||f.depth_color||'#000000';ctx.lineWidth=outer*2;
      for(let k=n;k>=1;k--){if(outer>0)ctx.strokeText(s,ax+k*0.7,y+k);ctx.fillText(s,ax+k*0.7,y+k);}}
    if(f.stroke2&&outer>0){ctx.lineWidth=outer*2;ctx.strokeStyle=f.stroke2;ctx.strokeText(s,ax,y);}ctx.restore();}
  function fxFill(ctx,c,y,px){if(!c.fx||!c.fx.fill2)return c.color||'#ffffff';const g=ctx.createLinearGradient(0,y-px*0.5,0,y+px*0.5);g.addColorStop(0,c.color||'#ffffff');g.addColorStop(1,c.fx.fill2);return g;}
  // 以锚点为原点画整块文字（不管位置、旋转、不透明度，那些由调用的一方先摆好）
  function block(ctx,c,m){
    ctx.textBaseline='middle';const align=c.align||'center';ctx.textAlign=m.vertical?'center':align;
    const ax=align==='left'?-m.maxW/2:align==='right'?m.maxW/2:0,px=m.px;
    // 字间距会在每行最后一个字后面也留一份空：居中往右挪半份、右对齐挪一份，字块还是正的
    const shift=m.ls?(align==='center'?m.ls/2:align==='right'?m.ls:0):0;
    if(c.bg_alpha>0){const pad=m.pad;ctx.fillStyle=rgba(c.bg_color,c.bg_alpha);
      const x=-m.maxW/2-pad,y=-m.total/2-pad*0.6,w=m.maxW+pad*2,h=m.total+pad*1.2,r=c.bg_radius!=null?Math.min(c.bg_radius*h,w/2,h/2):Math.min(pad,h/2);   // bg_radius：圆角占框高几成，不写照原来字号的四分之一
      ctx.beginPath();ctx.moveTo(x+r,y);ctx.arcTo(x+w,y,x+w,y+h,r);ctx.arcTo(x+w,y+h,x,y+h,r);ctx.arcTo(x,y+h,x,y,r);ctx.arcTo(x,y,x+w,y,r);ctx.closePath();ctx.fill();}
    // 阴影：浓淡 shadow，颜色、角度（0 向右、90 向下）、距离、模糊按字号的几倍；没写的照原来（黑、正下方 0.06、模糊 0.1）
    const sa=(c.shadow_angle??90)*Math.PI/180,sd=(c.shadow_distance??0.06)*px;
    const shade=(paint)=>{if(!(c.shadow>0))return;ctx.save();ctx.shadowColor=rgba(c.shadow_color||'#000000',c.shadow);ctx.shadowBlur=px*(c.shadow_blur??0.1);
      ctx.shadowOffsetX=Math.cos(sa)*sd;ctx.shadowOffsetY=Math.sin(sa)*sd;ctx.fillStyle=rgba(c.shadow_color||'#000000',c.shadow);paint();ctx.restore();};
    const glyph=(text,x,y,fill)=>{shade(()=>ctx.fillText(text,x,y));
      if(m.sw>0){ctx.lineJoin='round';ctx.lineWidth=m.sw*2;ctx.strokeStyle=c.stroke_color||'#000000';ctx.strokeText(text,x,y);}
      ctx.fillStyle=fill||c.color||'#ffffff';ctx.fillText(text,x,y);};
    const ul=Math.max(1,px*0.06);
    if(m.vertical){
      // 按原段落找关键词，自动换列可以跨列，手动换行不连词。
      const f=c.fx,marked=new Set();
      let pos=0;
      if(f?.hl)for(const para of String(c.text).split(/\r?\n/)){
        const s=para.replace(/\s+/g,' ');
        for(const word of f.hl.split('|').filter(Boolean)){
          for(let i=s.indexOf(word);i>=0;i=s.indexOf(word,i+word.length))
            for(let j=i;j<i+word.length;j++)marked.add(pos+j);
        }
        pos+=s.length;
      }
      pos=0;
      for(let i=0;i<m.cols.length;i++){const x=m.maxW/2-m.lh*(i+0.5),n=m.cols[i].length;
        const top=align==='left'?-m.total/2:align==='right'?m.total/2-n*m.step:-n*m.step/2;
        for(let j=0;j<n;j++){
          const ch=m.cols[i][j],y=top+m.step*(j+0.5),hit=marked.has(pos);
          pos+=ch.length;
          if(f)fxUnder(ctx,c,m,ch,x,y);
          if(hit&&f.hl_bg&&!f.hl_line){
            ctx.fillStyle=f.hl_bg;ctx.fillRect(x-px*.58,y-m.step/2-px*PEN,px*1.16,m.step+px*PEN*2);
          }
          glyph(ch,x,y,hit&&f.hl_color||fxFill(ctx,c,y,px));
          if(hit&&f.hl_line){
            ctx.fillStyle=f.hl_bg||f.hl_color||c.color||'#ffffff';
            ctx.fillRect(x+px*.52,y-m.step/2,Math.max(2,px*.09),m.step);
          }
        }
        if(c.underline&&n){ctx.fillStyle=c.color||'#ffffff';ctx.fillRect(x+px*0.55,top,ul,n*m.step);}}
      return;}
    for(let i=0;i<m.lines.length;i++){const y=-m.total/2+m.lh*(i+0.5);
      const x=ax+shift;if(c.fx)fxUnder(ctx,c,m,m.lines[i],x,y);
      glyph(m.lines[i],x,y,fxFill(ctx,c,y,px));if(c.fx&&c.fx.hl)fxOver(ctx,c,m,m.lines[i],x,y);
      if(c.underline&&m.lines[i]){const w=ctx.measureText(m.lines[i]).width-m.ls,x0=align==='left'?ax:align==='right'?ax-w:-w/2;
        ctx.fillStyle=c.color||'#ffffff';ctx.fillRect(x0,y+px*0.55,w,ul);}}}
  function draw(ctx,c,W,H,k,t){
    if(!c||!c.text||c.hidden)return;const at=t==null?c.start:t;
    // 断行按缩放 1 倍排（同剪映：缩放是把排好的整块字放大缩小，不改断行），再整块缩放；导出的图也这样排，所以缩放打了关键帧时两边断行一样
    const sc=M.valueAt(c,'scale',at);const px=M.textPx(c.size,W,H)*k;if(!(px*sc>0.5))return;
    const a=M.alphaAt(c,at);if(!(a>0))return;
    const x=M.valueAt(c,'x',at),y=M.valueAt(c,'y',at),rot=M.valueAt(c,'rotation',at);
    ctx.save();ctx.globalAlpha=a;ctx.translate((W/2+x*W/2)*k,(H/2-y*H/2)*k);if(rot)ctx.rotate(rot*Math.PI/180);
    ctx.scale(sc,sc);block(ctx,c,measure(ctx,c,px,W,k,H));ctx.restore();}
  // 导出用：把一条文字画成一张透明图（导出分辨率 OW×OH 上），锚点正好在图的正中心；按片段整段里最大的缩放画，导出时只缩小不放大，字不糊。
  // 回 {canvas, scale}：scale 是画这张图时用的片段缩放，导出按 valueAt(c,'scale',t)/scale 缩放、按 rotation 转、按 alphaAt 定不透明度。
  function image(c,OW,OH,doc){
    const W=doc.canvas.width,H=doc.canvas.height,k=OW/W;const ks=c.keys&&c.keys.scale;const scale=ks&&ks.length?Math.max(c.scale||1,...ks.map(e=>e[1])):(c.scale||1);
    const probe=document.createElement('canvas').getContext('2d');const px=M.textPx(c.size,W,H)*k;const m=measure(probe,c,px,W,k,H);
    const cw=Math.max(2,Math.ceil(m.hw*scale)*2),ch=Math.max(2,Math.ceil(m.hh*scale)*2);const cv=document.createElement('canvas');cv.width=cw;cv.height=ch;
    const g=cv.getContext('2d');g.translate(cw/2,ch/2);g.scale(scale,scale);block(g,c,measure(g,c,px,W,k,H));return {canvas:cv,scale};}
  const api={draw,wrap,rgba,measure,block,image};root.CutText=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window==='undefined'?globalThis:window);
