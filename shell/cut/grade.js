// 调色：色温、色调、光感、高光、阴影、褪色、HSL、曲线、色轮、LUT、锐化、暗角、颗粒。预览（player.js）和导出（export.cjs）共用这一份算式。
// 颜色部分逐像素按 pixel() 算；预览和导出都先把它烘成一张 3D 表（lut()），所以两边是同一个东西。Python 那边（plugins/cut/grade.py）照同一套式子量调色前后的亮度、饱和度、偏色，
// 两边用同一批对照数对账。写法见 时间线格式.md「调色」。
(function(root){
  'use strict';
  const num=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
  const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
  const c01=v=>v<0?0:v>1?1:v;
  const r6=v=>Math.round(v*1e6)/1e6;
  // 一个数的调节：名字 → 范围。0 是不变
  const NUMS={temperature:[-1,1],tint:[-1,1],light:[-1,1],highlights:[-1,1],shadows:[-1,1],fade:[0,1],sharpen:[0,1],vignette:[-1,1],grain:[0,1],lut_mix:[0,1]};
  // 能打关键帧的：颜色类的都能；锐化、暗角、颗粒是按画面位置算的，不打关键帧
  const KEYS=['brightness','contrast','saturation','temperature','tint','light','highlights','shadows','fade','lut_mix'];
  const KEYRANGE={brightness:[-1,1],contrast:[-1,1],saturation:[-1,1],temperature:[-1,1],tint:[-1,1],light:[-1,1],highlights:[-1,1],shadows:[-1,1],fade:[0,1],lut_mix:[0,1]};
  const BANDS=['red','orange','yellow','green','cyan','blue','purple','magenta'];
  const CENTER={red:0,orange:30,yellow:60,green:120,cyan:180,blue:240,purple:270,magenta:300};
  const WHEELS=['shadows','midtones','highlights'];
  const CHANNELS=['all','r','g','b'];
  const COLOR_FIELDS=['temperature','tint','light','highlights','shadows','fade','hsl','curves','wheels','lut'];
  const SPATIAL=['sharpen','vignette','grain'];
  const FIELDS=Object.keys(NUMS).concat(['hsl','curves','wheels','lut']);

  // ---- 读文件时整理：认不出的丢掉，记进 bad ----
  function cleanHsl(v){if(!v||typeof v!=='object'||Array.isArray(v))return null;const out={};
    for(const b of BANDS){const x=v[b];if(!x||typeof x!=='object')continue;const o={};
      for(const k of ['h','s','l']){const n=clamp(num(x[k],0),-1,1);if(n)o[k]=r6(n);}
      if(Object.keys(o).length)out[b]=o;}
    return Object.keys(out).length?out:null;}
  function cleanCurve(a){if(!Array.isArray(a)||a.length<2||a.length>16)return null;const pts=[];
    for(const p of a){if(!Array.isArray(p)||p.length!==2)return null;const x=num(p[0],NaN),y=num(p[1],NaN);if(!(x>=0&&x<=1&&y>=0&&y<=1))return null;pts.push([r6(x),r6(y)]);}
    pts.sort((p,q)=>p[0]-q[0]);for(let i=1;i<pts.length;i++)if(!(pts[i][0]-pts[i-1][0]>=0.01))return null;
    if(pts.length===2&&pts[0][0]===0&&pts[0][1]===0&&pts[1][0]===1&&pts[1][1]===1)return null;   // 一条直线就是没调
    return pts;}
  function cleanCurves(v){if(!v||typeof v!=='object'||Array.isArray(v))return null;const out={};
    for(const ch of CHANNELS){const c=cleanCurve(v[ch]);if(c)out[ch]=c;}return Object.keys(out).length?out:null;}
  function cleanWheels(v){if(!v||typeof v!=='object'||Array.isArray(v))return null;const out={};
    for(const w of WHEELS){const x=v[w];if(!x||typeof x!=='object')continue;
      const hue=((num(x.hue,0)%360)+360)%360,amount=clamp(num(x.amount,0),0,1),luma=clamp(num(x.luma,0),-1,1);
      if(amount||luma)out[w]={hue:r6(hue),amount:r6(amount),luma:r6(luma)};}
    return Object.keys(out).length?out:null;}
  const LUT_RE=/^[^\\:*?"<>|\x00-\x1f]+\.cube$/i;
  function cleanLut(v){return typeof v==='string'&&LUT_RE.test(v)&&!v.startsWith('/')&&!v.split('/').includes('..')?v:null;}
  // 片段上的调色字段整理成软件认的样子（model.js 的 normalize 调）
  function clean(c){const out={};
    for(const [k,[a,b]] of Object.entries(NUMS)){if(k==='lut_mix')continue;const v=clamp(num(c[k],0),a,b);if(v)out[k]=r6(v);}
    const h=cleanHsl(c.hsl);if(h)out.hsl=h;const cu=cleanCurves(c.curves);if(cu)out.curves=cu;const w=cleanWheels(c.wheels);if(w)out.wheels=w;
    const l=cleanLut(c.lut);if(l){out.lut=l;const m=clamp(num(c.lut_mix,1),0,1);if(m!==1)out.lut_mix=r6(m);}
    return out;}
  const hasKeys=c=>!!(c.keys&&KEYS.some(p=>c.keys[p]&&c.keys[p].length));
  // 这一段要不要走调色这条路（走了以后亮度、对比度、饱和度也算在表里，浏览器的 filter 不再用）
  function active(c){if(!c||c.solid)return false;if(c.adjust)return colorActive(c)||SPATIAL.some(k=>c[k]);return COLOR_FIELDS.some(k=>c[k]!=null&&c[k]!==0)||hasKeys(c)||SPATIAL.some(k=>c[k]);}
  function colorActive(c){return COLOR_FIELDS.some(k=>c[k]!=null&&c[k]!==0)||hasKeys(c)||!!(c.brightness||c.contrast||c.saturation);}
  // 片段里第 u 秒（从片段开头算）各个数的值：有关键帧照关键帧（插值用 model.js 的 interp），没有用片段上写的
  function paramsAt(c,t,interp){const p={};
    for(const k of KEYS){const kk=c.keys&&c.keys[k];p[k]=kk&&kk.length&&interp?interp(kk,t-(c.start||0),k):num(c[k],k==='lut_mix'?1:0);}
    for(const k of ['sharpen','vignette','grain'])p[k]=num(c[k],0);
    p.hsl=c.hsl||null;p.curves=c.curves||null;p.wheels=c.wheels||null;p.lut=c.lut||null;if(!c.lut)p.lut_mix=0;
    return p;}
  // 这一段的关键帧会不会让颜色变（会变就要按时刻烘几张表）
  function dynamic(c){return !!(c.keys&&KEYS.some(k=>c.keys[k]&&c.keys[k].length>1&&c.keys[k].some(e=>e[1]!==c.keys[k][0][1])));}

  // ---- 曲线：单调三次插值（Fritsch-Carlson），点之外按端点取平 ----
  function spline(pts){const n=pts.length,xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]),d=[],m=new Array(n);
    for(let i=0;i<n-1;i++)d.push((ys[i+1]-ys[i])/(xs[i+1]-xs[i]));
    m[0]=d[0];m[n-1]=d[n-2];for(let i=1;i<n-1;i++)m[i]=d[i-1]*d[i]<=0?0:(d[i-1]+d[i])/2;
    for(let i=0;i<n-1;i++){if(d[i]===0){m[i]=0;m[i+1]=0;continue;}const a=m[i]/d[i],b=m[i+1]/d[i],s=a*a+b*b;if(s>9){const t=3/Math.sqrt(s);m[i]=t*a*d[i];m[i+1]=t*b*d[i];}}
    return x=>{if(x<=xs[0])return ys[0];if(x>=xs[n-1])return ys[n-1];let i=0;while(i<n-2&&x>xs[i+1])i++;
      const h=xs[i+1]-xs[i],t=(x-xs[i])/h,t2=t*t,t3=t2*t;
      return (2*t3-3*t2+1)*ys[i]+(t3-2*t2+t)*h*m[i]+(-2*t3+3*t2)*ys[i+1]+(t3-t2)*h*m[i+1];};}

  // ---- 色相 ↔ RGB ----
  function hueRgb(h){h=((h%360)+360)%360/60;const x=1-Math.abs(h%2-1);const i=Math.floor(h);
    return [[1,x,0],[x,1,0],[0,1,x],[0,x,1],[x,0,1],[1,0,x]][i%6];}
  function wheelOffset(w){if(!w)return [0,0,0];const c=hueRgb(w.hue),m=(c[0]+c[1]+c[2])/3;return c.map(v=>(v-m)*w.amount*0.3+w.luma*0.25);}
  function rgb2hsl(r,g,b){const mx=Math.max(r,g,b),mn=Math.min(r,g,b),l=(mx+mn)/2;if(mx-mn<1e-9)return [0,0,l];const d=mx-mn;
    const s=l>0.5?d/(2-mx-mn):d/(mx+mn);let h;if(mx===r)h=((g-b)/d+(g<b?6:0));else if(mx===g)h=(b-r)/d+2;else h=(r-g)/d+4;return [h*60,s,l];}
  function hsl2rgb(h,s,l){if(s<=0)return [l,l,l];const q=l<0.5?l*(1+s):l+s-l*s,p=2*l-q;
    const f=t=>{t=((t%1)+1)%1;return t<1/6?p+(q-p)*6*t:t<1/2?q:t<2/3?p+(q-p)*(2/3-t)*6:p;};h/=360;return [f(h+1/3),f(h),f(h-1/3)];}
  // 八个颜色各管一段色相：落在两个相邻颜色中间就按离谁近分（加起来是 1）
  function bandWeights(h){const out={};const cs=BANDS.map(b=>CENTER[b]);
    for(let i=0;i<cs.length;i++){const a=cs[i],z=i+1<cs.length?cs[i+1]:360;if(h>=a&&h<z){const t=(h-a)/(z-a);out[BANDS[i]]=1-t;out[BANDS[(i+1)%cs.length]]=(out[BANDS[(i+1)%cs.length]]||0)+t;return out;}}
    out.red=1;return out;}

  // ---- LUT 文件（.cube）读成 {size, data(Float32Array, r 变得最快)} ----
  function parseCube(text){const lines=String(text||'').split(/\r?\n/);let size=0,dmin=[0,0,0],dmax=[1,1,1];const vals=[];
    for(const raw of lines){const s=raw.trim();if(!s||s[0]==='#')continue;const w=s.split(/\s+/);const k=w[0].toUpperCase();
      if(k==='LUT_3D_SIZE'){size=parseInt(w[1],10);continue;}if(k==='LUT_1D_SIZE')throw Error('这是一维 LUT（LUT_1D_SIZE），只认三维的 .cube（LUT_3D_SIZE）。');
      if(k==='DOMAIN_MIN'){dmin=w.slice(1,4).map(Number);continue;}if(k==='DOMAIN_MAX'){dmax=w.slice(1,4).map(Number);continue;}
      if(k==='TITLE'||/^[A-Z_]+$/.test(k))continue;
      if(w.length<3)throw Error('.cube 里有一行不是三个数：'+s.slice(0,40));const a=+w[0],b=+w[1],c=+w[2];if(![a,b,c].every(Number.isFinite))throw Error('.cube 里有一行读不出数：'+s.slice(0,40));vals.push(a,b,c);}
    if(!(size>=2&&size<=129))throw Error('.cube 里没有写 LUT_3D_SIZE（2 到 129）。');
    if(vals.length!==size*size*size*3)throw Error('.cube 的数不够：LUT_3D_SIZE '+size+' 要 '+size*size*size+' 行，实际 '+vals.length/3+' 行。');
    if(!dmin.every(Number.isFinite)||!dmax.every(Number.isFinite)||dmin.some((v,i)=>!(dmax[i]>v)))throw Error('.cube 的 DOMAIN_MIN、DOMAIN_MAX 不对。');
    return {size,data:Float32Array.from(vals),dmin,dmax};}
  // 三线性取值（和 Python 那边同一套）
  function sampleCube(L,r,g,b){const n=L.size,d=L.data;const u=[r,g,b].map((v,i)=>c01((v-L.dmin[i])/(L.dmax[i]-L.dmin[i]))*(n-1));
    const i0=u.map(v=>Math.min(n-2,Math.floor(v))),f=u.map((v,i)=>v-i0[i]);const out=[0,0,0];
    for(let dz=0;dz<2;dz++)for(let dy=0;dy<2;dy++)for(let dx=0;dx<2;dx++){const w=(dx?f[0]:1-f[0])*(dy?f[1]:1-f[1])*(dz?f[2]:1-f[2]);if(!w)continue;
      const o=3*((i0[0]+dx)+(i0[1]+dy)*n+(i0[2]+dz)*n*n);out[0]+=w*d[o];out[1]+=w*d[o+1];out[2]+=w*d[o+2];}
    return out;}

  // ---- 一个像素（0 到 1 的 r、g、b）怎么变。顺序：LUT → 亮度对比度 → 光感 → 色温色调 → 高光阴影 → 曲线 → 色轮 → HSL → 饱和度 → 褪色 ----
  // 准备一次（曲线、色轮先算好），返回逐像素的函数
  function prepare(p,cube){
    const b=p.brightness||0,k=p.contrast||0,S=1+(p.saturation||0),light=p.light||0,T=p.temperature||0,Ti=p.tint||0,hi=p.highlights||0,sh=p.shadows||0,fade=p.fade||0;
    const mix=cube&&p.lut?clamp(p.lut_mix==null?1:p.lut_mix,0,1):0;
    const gam=Math.pow(2,-light);
    const gr=1+0.2*T+0.05*Ti,gg=1-0.2*Ti,gb=1-0.2*T+0.05*Ti;
    const cv=p.curves||{},fa=cv.all?spline(cv.all):null,fc=[cv.r,cv.g,cv.b].map(x=>x?spline(x):null);
    const wh=p.wheels||{},oS=wheelOffset(wh.shadows),oM=wheelOffset(wh.midtones),oH=wheelOffset(wh.highlights);
    const wOn=!!(wh.shadows||wh.midtones||wh.highlights);
    const hsl=p.hsl&&Object.keys(p.hsl).length?p.hsl:null;
    const sm=[0.213+0.787*S,0.715-0.715*S,0.072-0.072*S,0.213-0.213*S,0.715+0.285*S,0.072-0.072*S,0.213-0.213*S,0.715-0.715*S,0.072+0.928*S];
    return function(r,g,bl){
      if(mix>0){const o=sampleCube(cube,r,g,bl);r=r+(c01(o[0])-r)*mix;g=g+(c01(o[1])-g)*mix;bl=bl+(c01(o[2])-bl)*mix;}
      if(b||k){const f=v=>c01((c01(v*(1+b))-0.5)*(1+k)+0.5);r=f(r);g=f(g);bl=f(bl);}
      if(light){r=Math.pow(r,gam);g=Math.pow(g,gam);bl=Math.pow(bl,gam);}
      if(T||Ti){r=c01(r*gr);g=c01(g*gg);bl=c01(bl*gb);}
      if(hi||sh){const L=0.2126*r+0.7152*g+0.0722*bl;
        const wH=L<=0.5?0:L>=1?1:((L-0.5)/0.5)**2*(3-2*(L-0.5)/0.5),wS=L>=0.5?0:L<=0?1:1-((L/0.5)**2*(3-2*L/0.5));
        const f=v=>{if(hi){const d=hi*wH*0.5;v=hi>0?v+(1-v)*d:v*(1+d);}if(sh){const d=sh*wS*0.5;v=sh>0?v+(1-v)*d:v*(1+d);}return c01(v);};r=f(r);g=f(g);bl=f(bl);}
      if(fa){r=c01(fa(r));g=c01(fa(g));bl=c01(fa(bl));}
      if(fc[0])r=c01(fc[0](r));if(fc[1])g=c01(fc[1](g));if(fc[2])bl=c01(fc[2](bl));
      if(wOn){const one=(v,i)=>{v=v+oS[i]*(1-v);v=c01(v);v=Math.pow(v,Math.pow(2,-2*oM[i]));v=v*(1+oH[i]);return c01(v);};r=one(r,0);g=one(g,1);bl=one(bl,2);}
      if(hsl){let [h,s,l]=rgb2hsl(r,g,bl);if(s>0){const w=bandWeights(h);let dh=0,ds=0,dl=0;
          for(const [band,x] of Object.entries(w)){const q=hsl[band];if(!q)continue;dh+=x*(q.h||0);ds+=x*(q.s||0);dl+=x*(q.l||0);}
          if(dh||ds||dl){const s0=s;h=h+30*dh;s=c01(s*(1+ds));l=c01(l+0.25*dl*s0);[r,g,bl]=hsl2rgb(h,s,l);}}}
      if(S!==1){const R=sm[0]*r+sm[1]*g+sm[2]*bl,G=sm[3]*r+sm[4]*g+sm[5]*bl,B=sm[6]*r+sm[7]*g+sm[8]*bl;r=c01(R);g=c01(G);bl=c01(B);}
      if(fade){const f=v=>0.2*fade+v*(1-0.3*fade);r=f(r);g=f(g);bl=f(bl);}
      return [r,g,bl];};}
  function pixel(p,rgb,cube){return prepare(p,cube)(rgb[0],rgb[1],rgb[2]);}
  // 烘成 n×n×n 的表：Float32Array，r 变得最快（和 .cube 一样）
  function lut(p,n,cube){n=n||33;const f=prepare(p,cube),out=new Float32Array(n*n*n*3);let o=0;
    for(let bz=0;bz<n;bz++)for(let gy=0;gy<n;gy++)for(let rx=0;rx<n;rx++){const v=f(rx/(n-1),gy/(n-1),bz/(n-1));out[o++]=v[0];out[o++]=v[1];out[o++]=v[2];}
    return {size:n,data:out};}
  function cubeText(t){const n=t.size,d=t.data;const lines=['# 小薇调色烘出的表','LUT_3D_SIZE '+n];
    for(let i=0;i<d.length;i+=3)lines.push(d[i].toFixed(5)+' '+d[i+1].toFixed(5)+' '+d[i+2].toFixed(5));return lines.join('\n')+'\n';}
  // 暗角：从中心到四角 r 从 0 到 1，权重 w = r 的平方再平滑；正数变暗（乘 1 − v·w），负数变亮（往白里推 −v·w）
  function vignetteWeight(u,v){const x=(u-0.5)*2,y=(v-0.5)*2,r=Math.min(1,Math.sqrt(x*x+y*y)/Math.SQRT2);const s=r*r;return s*s*(3-2*s);}
  function grainAmp(g){return 0.18*g;}   // 颗粒：每个通道加 ±(0.18 × 颗粒) 以内的均匀噪点（导出用 ffmpeg 的 noise，强度 = 这个数 × 255）
  function sharpenAmount(s){return 1.5*s;}   // 锐化：3×3 的拉普拉斯，中心 1 + 4a，上下左右 −a

  // ---- 预览：把一层画面按调色改掉（ImageData 上就地改）。lutCache 是这一段的表（按参数缓存） ----
  function applyImage(img,p,table,seed){const d=img.data,w=img.width,h=img.height;
    if(table){const n=table.size,t=table.data,n1=n-1;
      for(let i=0;i<d.length;i+=4){if(!d[i+3])continue;
        const ur=d[i]/255*n1,ug=d[i+1]/255*n1,ub=d[i+2]/255*n1;const r0=Math.min(n-2,ur|0),g0=Math.min(n-2,ug|0),b0=Math.min(n-2,ub|0);
        const fr=ur-r0,fg=ug-g0,fb=ub-b0;const o=3*(r0+g0*n+b0*n*n),sx=3,sy=3*n,sz=3*n*n;
        for(let ch=0;ch<3;ch++){const q=o+ch;
          const c00=t[q]*(1-fr)+t[q+sx]*fr,c10=t[q+sy]*(1-fr)+t[q+sy+sx]*fr,c01_=t[q+sz]*(1-fr)+t[q+sz+sx]*fr,c11=t[q+sz+sy]*(1-fr)+t[q+sz+sy+sx]*fr;
          const c0=c00*(1-fg)+c10*fg,c1=c01_*(1-fg)+c11*fg;d[i+ch]=(c0*(1-fb)+c1*fb)*255+0.5;}}}
    if(p.sharpen>0){const a=sharpenAmount(p.sharpen),src=new Uint8ClampedArray(d);
      for(let y=1;y<h-1;y++)for(let x=1;x<w-1;x++){const i=4*(y*w+x);for(let ch=0;ch<3;ch++){const j=i+ch;
        d[j]=src[j]*(1+4*a)-a*(src[j-4]+src[j+4]+src[j-4*w]+src[j+4*w]);}}}
    if(p.vignette){const v=p.vignette;for(let y=0;y<h;y++)for(let x=0;x<w;x++){const ww=vignetteWeight((x+0.5)/w,(y+0.5)/h);if(!ww)continue;const i=4*(y*w+x);
      for(let ch=0;ch<3;ch++){const c=d[i+ch];d[i+ch]=v>0?c*(1-v*ww):c+(255-c)*(-v*ww);}}}
    if(p.grain>0){const A=grainAmp(p.grain)*255;let s=(seed>>>0)||1;const rnd=()=>{s^=s<<13;s^=s>>>17;s^=s<<5;return (s>>>0)/4294967296;};
      for(let i=0;i<d.length;i+=4)for(let ch=0;ch<3;ch++)d[i+ch]=d[i+ch]+(rnd()*2-1)*A;}
    return img;}

  // ---- 预览（player.js 调）：这一层先画到一块和它在画布上一样大的离屏画布上，按 applyImage 改好再交回去贴。
  // 用户带的 .cube 第一次要先读，读好之前这一层不调（读好会叫 kick 重画）。表按参数缓存，静止的 33 格、打了关键帧在变的 17 格（导出同样）
  const CACHE=new Map();
  let serial=0;
  async function readCube(player,rel,e){
    if(e.loading)return;
    const current=()=>player.luts?.get(rel)===e&&e.folder===player.lutFolder();
    e.loading=true;
    try{
      const result=await player.readLut(rel,e.stamp);
      if(!current()||!result)return;
      Object.assign(e,{data:result.cube,stamp:result.stamp,version:++serial,ok:true,bad:false});
      player.kick?.();
    }catch{
      if(!current()||e.bad)return;
      Object.assign(e,{ok:false,bad:true,data:null,stamp:null});
      player.warn?.('预览没有套用调色表「'+rel+'」，请检查文件。软件会自动重试。');
      player.kick?.();
    }finally{e.loading=false;}
  }
  function cubeFor(player,rel){
    const folder=player.lutFolder(),map=player.luts||(player.luts=new Map());
    let e=map.get(rel);
    if(!e||e.folder!==folder){
      e={folder};map.set(rel,e);readCube(player,rel,e);
    }
    e.visible=true;e.used=Date.now();return e;
  }
  async function refreshLuts(player){
    for(const [rel,e] of [...player.luts]){
      if(player.luts?.get(rel)!==e)continue;
      if(e.folder!==player.lutFolder()||!e.visible&&Date.now()-e.used>3000)player.luts.delete(rel);
      else if(e.visible)await readCube(player,rel,e);
    }
  }
  function view(player,c,src,L,k,t,fps,interp){if(!active(c)||typeof document==='undefined')return null;
    let cube=null;if(c.lut){const e=cubeFor(player,c.lut);if(!e.ok)return null;cube=e.data;}
    const w=Math.max(1,Math.min(2048,Math.round(L.w*k))),h=Math.max(1,Math.min(2048,Math.round(L.h*k)));
    const cv=player.gradeCanvas||(player.gradeCanvas=document.createElement('canvas'));if(cv.width!==w||cv.height!==h){cv.width=w;cv.height=h;}
    const g=cv.getContext('2d',{willReadFrequently:true});g.clearRect(0,0,w,h);const b=L.crop;g.imageSmoothingQuality='high';g.drawImage(src,b.sx,b.sy,b.sw,b.sh,0,0,w,h);
    const p=paramsAt(c,t,interp);let table=null;
    if(colorActive(c)){const n=dynamic(c)?17:33,key=n+'|'+JSON.stringify(p)+'|'+(c.lut?player.luts.get(c.lut).version:'');table=CACHE.get(key);
      if(!table){table=lut(p,n,cube);CACHE.set(key,table);if(CACHE.size>24)CACHE.delete(CACHE.keys().next().value);}}
    const img=g.getImageData(0,0,w,h);applyImage(img,p,table,1+Math.floor(t*(fps||30)));g.putImageData(img,0,0);
    return {canvas:cv,crop:{sx:0,sy:0,sw:w,sh:h}};}
  // 调节片段：把画布上已经画好的（它下面那些轨）整块按它的调色改掉
  function adjustCanvas(player,c,ctx,cw,ch,t,fps,interp){if(!active(c)||cw<1||ch<1)return false;
    let cube=null;if(c.lut){const e=cubeFor(player,c.lut);if(!e.ok)return false;cube=e.data;}
    const p=paramsAt(c,t,interp);let table=null;
    if(colorActive(c)){const n=dynamic(c)?17:33,key=n+'|'+JSON.stringify(p)+'|'+(c.lut?player.luts.get(c.lut).version:'');table=CACHE.get(key);
      if(!table){table=lut(p,n,cube);CACHE.set(key,table);if(CACHE.size>24)CACHE.delete(CACHE.keys().next().value);}}
    const img=ctx.getImageData(0,0,cw,ch);applyImage(img,p,table,7+Math.floor(t*(fps||30)));ctx.putImageData(img,0,0);return true;}
  const api={NUMS,KEYS,KEYRANGE,BANDS,CENTER,WHEELS,CHANNELS,FIELDS,COLOR_FIELDS,SPATIAL,clean,active,colorActive,dynamic,paramsAt,prepare,pixel,lut,cubeText,parseCube,sampleCube,
    spline,bandWeights,vignetteWeight,grainAmp,sharpenAmount,applyImage,rgb2hsl,hsl2rgb,view,adjustCanvas,refreshLuts};
  root.CutGrade=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window==='undefined'?globalThis:window);
