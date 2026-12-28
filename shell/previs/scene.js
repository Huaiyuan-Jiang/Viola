// 白模场景的数据和改法：读进来先整理（文件是成员写的，当不可信的输入）、按时间算镜头和物体在哪、两边同时改时合并、页面上每一种改动。
// 格式照 plugins/previs/场景格式.md 第 1 版：米、度、秒，Z 朝上，rot 是 Blender 的 XYZ 欧拉（矩阵 Rz·Ry·Rx）。
// 不碰页面、不碰三维库，Node 里也能跑（测试直接 require）。改动一律返回新的文档，不改传进来的那份。
(function(root){
  'use strict';
  const LIM={objects:2000,cameras:64,shots:200,keys:500,coord:10000,sizeMin:0.001,sizeMax:1000,lensMin:4,lensMax:1200,durMin:0.04,durMax:600,depth:32,
    name:80,note:2000,id:64,time:36000,angle:100000,extraDepth:24,extraBytes:200000};
  const KINDS=['box','cylinder','sphere','cone','plane','stairs','ramp','arch','torus','halfcyl','model','person','light','group'];
  // 带尺寸的基本形状（画法都按 size 撑满外框，pos 是外框底面中心）
  const SHAPES=['box','cylinder','sphere','cone','plane','stairs','ramp','arch','torus','halfcyl','model'];
  // 导入的模型只许放在项目 白模/模型/ 这一层，.obj 或 .glb
  const MODEL_FILE=/^白模\/模型\/(?!\.)[^/\\\x00-\x1f]{1,120}\.(obj|glb)$/i;
  const JOINTS=['hips','spine','head','arm_l','forearm_l','arm_r','forearm_r','thigh_l','shin_l','thigh_r','shin_r'];
  const EASES=['smooth','linear','hold'];
  const DEF={color:'#c8c8c8',person:'#d08a5c',height:1.75,lens:35,sensor:36,world:{sky:'#c9d3dc',ground:'#9a9a92',ambient:0.45}};
  const SIZE={box:[1,1,1],cylinder:[0.6,0.6,1],sphere:[0.6,0.6,0.6],cone:[0.6,0.6,1],plane:[4,4,0],stairs:[1,2,1],ramp:[1,2,0.5],arch:[1.5,0.2,2.6],torus:[1,1,0.2],halfcyl:[2,1,0.5],model:[1,1,1],group:null,person:null,light:null};
  const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
  const isObj=v=>!!v&&typeof v==='object'&&!Array.isArray(v);
  const fin=v=>typeof v==='number'&&Number.isFinite(v);
  const clamp=(v,lo,hi)=>Math.min(hi,Math.max(lo,v));
  const str=(v,max)=>typeof v==='string'?v.slice(0,max):null;
  const color=v=>typeof v==='string'&&/^#[0-9a-fA-F]{6}$/.test(v)?v.toLowerCase():null;
  // 三个数：每个都是有限数才收，超出范围夹到边上；不是三个数就当没写
  function vec(v,lo,hi){if(!Array.isArray(v)||v.length!==3||!v.every(fin))return null;return v.map(x=>clamp(x,lo,hi));}
  const posv=v=>vec(v,-LIM.coord,LIM.coord);const rotv=v=>vec(v,-LIM.angle,LIM.angle);const sizev=v=>vec(v,LIM.sizeMin,LIM.sizeMax);
  // 认不出的字段原样留着，但太深、太大的不留（几千层嵌套写回去时会把存盘搞崩）。不递归，用自己的栈
  function tame(v){if(v===null||typeof v!=='object')return typeof v==='string'?v.length<=LIM.extraBytes:true;
    const stack=[[v,1]];let n=0;while(stack.length){const [x,d]=stack.pop();if(d>LIM.extraDepth)return false;
      for(const k in x){if(!own(x,k))continue;const y=x[k];if(++n>20000)return false;if(typeof y==='string'){if(y.length>LIM.extraBytes)return false;}else if(y&&typeof y==='object')stack.push([y,d+1]);}}
    return true;}
  function extras(raw,known,out){for(const k of Object.keys(raw)){if(known.has(k)||k==='__proto__')continue;if(tame(raw[k]))out[k]=raw[k];}return out;}
  const OBJ_KEYS=new Set(['id','name','kind','parent','pos','rot','size','color','hidden','locked','preset','keys','height','pose','joints','look_at','light','cutaway','steps','opening','file','up','buildScale']);
  const CAM_KEYS=new Set(['id','name','pos','rot','look_at','roll','lens','sensor','preset']);
  const SHOT_KEYS=new Set(['id','name','camera','duration','move','ease','keys','note','handheld']);
  const HANDHELD_KEYS=['breath','light','medium','strong'];
  const TOP_KEYS=new Set(['format','version','name','fps','aspect','world','objects','cameras','shots','rev','updated_by','updated_at']);
  function joints(v){if(!isObj(v))return null;const out={};for(const j of JOINTS)if(own(v,j)){const r=vec(v[j],-360,360);if(r)out[j]=r;}return out;}
  function objKeys(v){if(!Array.isArray(v))return null;const out=[];for(const k of v.slice(0,LIM.keys)){if(!isObj(k)||!fin(k.t))continue;const e={t:clamp(k.t,0,LIM.time)};
    const p=posv(k.pos),r=rotv(k.rot);if(p)e.pos=p;if(r)e.rot=r;const ps=str(k.pose,40);if(ps!=null)e.pose=ps;const j=joints(k.joints);if(j)e.joints=j;if(typeof k.hidden==='boolean')e.hidden=k.hidden;out.push(e);}
    return out.sort((a,b)=>a.t-b.t);}
  function camKeys(v,dur){if(!Array.isArray(v))return null;const out=[];for(const k of v.slice(0,LIM.keys)){if(!isObj(k)||!fin(k.t))continue;const e={t:clamp(k.t,0,dur)};
    const p=posv(k.pos),la=posv(k.look_at),r=rotv(k.rot);if(p)e.pos=p;if(la)e.look_at=la;if(r)e.rot=r;if(fin(k.lens))e.lens=clamp(k.lens,LIM.lensMin,LIM.lensMax);if(fin(k.roll))e.roll=clamp(k.roll,-LIM.angle,LIM.angle);out.push(e);}
    return out.sort((a,b)=>a.t-b.t);}
  function light(v){if(!isObj(v))return {type:'sun',power:1,color:'#ffffff'};const t=['sun','point','spot'].includes(v.type)?v.type:'sun';
    const out={type:t,power:fin(v.power)?clamp(v.power,0,3):1,color:color(v.color)||'#ffffff'};if(t==='spot')out.cone=fin(v.cone)?clamp(v.cone,1,179):45;return out;}
  const idOk=v=>typeof v==='string'&&v.length>0&&v.length<=LIM.id;

  // 读进来的东西整理成编辑页用的文档。不抛错：根本不是一场白模时 error 有值；整理时跳过、改过的件数记进 fixed。
  // readOnly：比这一版新的格式只看不存。
  const overLimit=raw=>['objects','cameras','shots'].some(k=>Array.isArray(raw[k])&&
    (raw[k].length>LIM[k]||raw[k].some(x=>Array.isArray(x?.keys)&&x.keys.length>LIM.keys)));
  function normalize(raw){
    if(!isObj(raw))return {doc:null,error:'notScene',fixed:0};
    if(own(raw,'format')&&raw.format!=='creator-previs')return {doc:null,error:'notScene',fixed:0};
    let fixed=0;const bump=()=>{fixed++;};
    const version=fin(raw.version)&&raw.version>=1?Math.floor(raw.version):1;
    const doc=extras(raw,TOP_KEYS,{});
    doc.format='creator-previs';doc.version=version;doc.name=str(raw.name,LIM.name)||'';
    doc.fps=fin(raw.fps)?clamp(Math.round(raw.fps),1,120):24;
    doc.aspect=typeof raw.aspect==='string'&&/^\d{1,4}(\.\d{1,3})?:\d{1,4}(\.\d{1,3})?$/.test(raw.aspect)&&aspectOf(raw.aspect)>0.1&&aspectOf(raw.aspect)<10?raw.aspect:'16:9';
    const w=isObj(raw.world)?raw.world:{};doc.world=extras(w,new Set(['sky','ground','ambient']),{});
    doc.world.sky=color(w.sky)||DEF.world.sky;doc.world.ground=w.ground===null?null:(color(w.ground)||DEF.world.ground);doc.world.ambient=fin(w.ambient)?clamp(w.ambient,0,1):DEF.world.ambient;
    doc.rev=fin(raw.rev)&&raw.rev>=0?Math.floor(Math.min(raw.rev,Number.MAX_SAFE_INTEGER-1)):0;
    doc.updated_by=str(raw.updated_by,64)||'';if(typeof raw.updated_at==='string')doc.updated_at=raw.updated_at.slice(0,40);
    const seen=new Set();
    const list=(v,max)=>{if(!Array.isArray(v)){if(v!=null)bump();return [];}if(v.length>max)fixed+=v.length-max;return v.slice(0,max);};
    doc.objects=[];
    for(const o of list(raw.objects,LIM.objects)){
      if(!isObj(o)||!idOk(o.id)||seen.has(o.id)){bump();continue;}
      const kind=typeof o.kind==='string'?o.kind.slice(0,32):'box';
      const pos=posv(o.pos);if(own(o,'pos')&&!pos){bump();continue;}   // 位置坏了的那一样不知道摆哪，跳过
      const x=extras(o,OBJ_KEYS,{});x.id=o.id;x.name=str(o.name,LIM.name)||o.id;x.kind=kind;x.parent=idOk(o.parent)?o.parent:null;
      x.pos=pos||[0,0,0];x.rot=rotv(o.rot)||[0,0,0];if(own(o,'rot')&&!rotv(o.rot))bump();
      if(SIZE[kind]!==null){const s=sizev(o.size);if(own(o,'size')&&!s)bump();x.size=s||(SIZE[kind]||[1,1,1]).slice();if(kind==='plane'&&x.size[2]<LIM.sizeMin)x.size[2]=LIM.sizeMin;}
      x.color=color(o.color)||(kind==='person'?DEF.person:kind==='model'?'#9a9a9a':DEF.color);
      if(o.hidden===true)x.hidden=true;if(o.locked===true)x.locked=true;if(o.cutaway===true)x.cutaway=true;
      const pr=str(o.preset,LIM.name);if(pr)x.preset=pr;
      if(kind==='person'){x.height=fin(o.height)?clamp(o.height,0.1,10):DEF.height;if(fin(o.buildScale)&&o.buildScale!==1)x.buildScale=clamp(o.buildScale,0.8,1.25);   // 身形：只把人横向放宽或收窄（默认 1）
const ps=str(o.pose,40);if(ps!=null)x.pose=ps;const j=joints(o.joints);if(j)x.joints=j;}
      if(kind==='light'){x.light=light(o.light);const la=posv(o.look_at);if(la)x.look_at=la;}
      if(kind==='stairs')x.steps=fin(o.steps)?clamp(Math.round(o.steps),2,100):5;
      if(kind==='arch'){const op=Array.isArray(o.opening)&&o.opening.length===2&&o.opening.every(fin)?o.opening.map(v=>clamp(v,0.05,1000)):[0.9,2.1];x.opening=op;}
      if(kind==='model'&&(o.up==='z'||o.up==='y'))x.up=o.up;
      if(kind==='model'){if(typeof o.file==='string'&&MODEL_FILE.test(o.file)&&!o.file.split('/').includes('..'))x.file=o.file;else if(own(o,'file'))bump();}
      const k=objKeys(o.keys);if(k&&k.length)x.keys=k;else if(own(o,'keys')&&!Array.isArray(o.keys))bump();
      seen.add(o.id);doc.objects.push(x);}
    // parent：指到不存在的、指到自己、成环、超过 32 层的都改成没有组
    const byId=new Map(doc.objects.map(o=>[o.id,o]));
    for(const o of doc.objects){if(o.parent==null)continue;const p=byId.get(o.parent);if(!p||p===o){o.parent=null;bump();}}
    for(const o of doc.objects){let d=0,cur=o;const path=new Set([o.id]);while(cur.parent!=null){const p=byId.get(cur.parent);if(!p||path.has(p.id)||++d>LIM.depth){o.parent=null;bump();break;}path.add(p.id);cur=p;}}
    doc.cameras=[];
    for(const c of list(raw.cameras,LIM.cameras)){
      if(!isObj(c)||!idOk(c.id)||seen.has(c.id)){bump();continue;}const pos=posv(c.pos);if(!pos){bump();continue;}
      const x=extras(c,CAM_KEYS,{});x.id=c.id;x.name=str(c.name,LIM.name)||c.id;x.pos=pos;
      const la=posv(c.look_at),r=rotv(c.rot);if(la)x.look_at=la;else x.rot=r||[90,0,0];if(la&&r)x.rot=r;
      if(fin(c.roll))x.roll=clamp(c.roll,-LIM.angle,LIM.angle);
      x.lens=fin(c.lens)?clamp(c.lens,LIM.lensMin,LIM.lensMax):DEF.lens;x.sensor=fin(c.sensor)?clamp(c.sensor,1,100):DEF.sensor;
      const pr=str(c.preset,LIM.name);if(pr)x.preset=pr;seen.add(c.id);doc.cameras.push(x);}
    doc.shots=[];const shotIds=new Set();
    for(const s of list(raw.shots,LIM.shots)){
      if(!isObj(s)||!idOk(s.id)||shotIds.has(s.id)){bump();continue;}
      const x=extras(s,SHOT_KEYS,{});x.id=s.id;x.name=str(s.name,LIM.name)||s.id;x.camera=idOk(s.camera)?s.camera:null;
      x.duration=fin(s.duration)?clamp(s.duration,LIM.durMin,LIM.durMax):3;if(own(s,'duration')&&!fin(s.duration))bump();
      x.ease=EASES.includes(s.ease)?s.ease:'smooth';if(typeof s.handheld==='string'&&(s.handheld==='none'||HANDHELD_KEYS.includes(s.handheld)))x.handheld=s.handheld;const mv=str(s.move,LIM.name);if(mv)x.move=mv;
      const k=camKeys(s.keys,x.duration);if(k&&k.length)x.keys=k;const nt=str(s.note,LIM.note);if(nt)x.note=nt;
      shotIds.add(s.id);doc.shots.push(x);}
    return {doc,fixed,readOnly:version>1||overLimit(raw),error:null};
  }
  function parse(text){let raw;try{raw=JSON.parse(text);}catch{return {doc:null,error:'badJson',fixed:0};}return normalize(raw);}
  function serialize(doc){return JSON.stringify(doc,null,1);}
  function aspectOf(a){const m=/^([\d.]+):([\d.]+)$/.exec(String(a||''));if(!m)return 16/9;const v=Number(m[1])/Number(m[2]);return Number.isFinite(v)&&v>0?v:16/9;}

  // ---------- 旋转：Blender XYZ 欧拉，R = Rz·Ry·Rx，度 ----------
  const D=Math.PI/180;
  function mat(r){const [x,y,z]=r.map(a=>a*D);const cx=Math.cos(x),sx=Math.sin(x),cy=Math.cos(y),sy=Math.sin(y),cz=Math.cos(z),sz=Math.sin(z);
    return [[cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx],[sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx],[-sy,cy*sx,cy*cx]];}
  function euler(m){const sy=clamp(-m[2][0],-1,1);const y=Math.asin(sy);let x,z;
    if(Math.abs(sy)<0.999999){x=Math.atan2(m[2][1],m[2][2]);z=Math.atan2(m[1][0],m[0][0]);}else{x=Math.atan2(-m[1][2],m[1][1]);z=0;}
    return [x/D,y/D,z/D].map(v=>Math.abs(v)<1e-9?0:v);}
  const mul=(a,b)=>a.map((row,i)=>[0,1,2].map(j=>row[0]*b[0][j]+row[1]*b[1][j]+row[2]*b[2][j]));
  const apply=(m,v)=>[0,1,2].map(i=>m[i][0]*v[0]+m[i][1]*v[1]+m[i][2]*v[2]);
  const add=(a,b)=>[a[0]+b[0],a[1]+b[1],a[2]+b[2]];const sub=(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]];const scl=(a,k)=>[a[0]*k,a[1]*k,a[2]*k];
  const len=a=>Math.hypot(a[0],a[1],a[2]);const norm=a=>{const l=len(a)||1;return scl(a,1/l);};
  const cross=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];
  // 镜头朝向：看向 dir 的 Blender 相机 rot（不带滚转）。相机看自己的 -Z
  function lookRot(dir){const d=norm(dir);return [Math.acos(clamp(-d[2],-1,1))/D,0,Math.atan2(-d[0],d[1])/D];}
  // 镜头的三根轴：前、右、上（世界坐标）
  function camAxes(state){let fwd,right,up;
    if(state.look_at){fwd=norm(sub(state.look_at,state.pos));if(len(sub(state.look_at,state.pos))<1e-9)fwd=[0,1,0];
      right=cross(fwd,[0,0,1]);if(len(right)<1e-6)right=[1,0,0];right=norm(right);up=cross(right,fwd);
      const rl=(state.roll||0)*D;if(rl){const c=Math.cos(rl),s=Math.sin(rl);const r2=add(scl(right,c),scl(up,-s)),u2=add(scl(right,s),scl(up,c));right=r2;up=u2;}}
    else{const m=mat(state.rot||[90,0,0]);fwd=apply(m,[0,0,-1]);right=apply(m,[1,0,0]);up=apply(m,[0,1,0]);}
    return {fwd,right,up};}

  // ---------- 时间 ----------
  const total=doc=>doc.shots.reduce((s,x)=>s+x.duration,0);
  // 整场时间 t 落在第几镜、镜内第几秒。t 超出就停在最后一镜的末尾
  function shotAt(doc,t){let start=0;for(let i=0;i<doc.shots.length;i++){const d=doc.shots[i].duration;if(t<start+d||i===doc.shots.length-1)return {index:i,shot:doc.shots[i],local:clamp(t-start,0,d),start};start+=d;}return null;}
  const shotStart=(doc,i)=>doc.shots.slice(0,i).reduce((s,x)=>s+x.duration,0);
  const lerp=(a,b,u)=>a+(b-a)*u;const lerpv=(a,b,u)=>[lerp(a[0],b[0],u),lerp(a[1],b[1],u),lerp(a[2],b[2],u)];
  // 关键帧之间：找到 t 两边的帧和比例
  function bracket(keys,t){if(t<=keys[0].t)return [keys[0],keys[0],0];const last=keys[keys.length-1];if(t>=last.t)return [last,last,0];
    let lo=0,hi=keys.length-1;while(hi-lo>1){const m=(lo+hi)>>1;if(keys[m].t<=t)lo=m;else hi=m;}const a=keys[lo],b=keys[hi];return [a,b,b.t>a.t?(t-a.t)/(b.t-a.t):0];}
  // 手持感（格式第 8 节 handheld）：每档 [位置幅度 米, 角度幅度 度, f0, f1, f2]，两边算法一样
  const HANDHELD={breath:[0.001,0.018,0.08,0.13,0.21],light:[0.0025,0.05,0.12,0.19,0.29],medium:[0.005,0.12,0.22,0.37,0.57],strong:[0.015,0.35,0.34,0.6,0.91]};
  function shake(st,level,t){const h=HANDHELD[level];if(!h)return st;const [pa,aa,f0,f1,f2]=h;const P=2*Math.PI;
    const w=k=>0.5*Math.sin(P*f0*t+1.3*k)+0.3*Math.sin(P*f1*t+2.1*k+0.7)+0.2*Math.sin(P*f2*t+0.9*k+1.9);
    const out={...st,pos:[st.pos[0]+pa*w(0),st.pos[1]+pa*w(1),st.pos[2]+pa*w(2)]};const yaw=aa*w(3),pitch=aa*w(4);
    if(st.look_at){const f=norm(sub(st.look_at,out.pos));let r=cross(f,[0,0,1]);if(len(r)<1e-9)r=[1,0,0];r=norm(r);const u=cross(r,f);const d=len(sub(st.look_at,out.pos));
      out.look_at=add(st.look_at,add(scl(r,d*Math.tan(yaw*D)),scl(u,d*Math.tan(pitch*D))));}
    else if(st.rot){out.rot=[st.rot[0]+pitch,st.rot[1],st.rot[2]-yaw];}
    return out;}
  // 某一镜镜内 local 秒时镜头的样子：{pos, look_at 或 rot, roll, lens, sensor}；带手持感的叠上晃动
  function cameraAt(doc,shot,local){const st=cameraAt0(doc,shot,local);return st&&shot&&shot.handheld&&shot.handheld!=='none'?shake(st,shot.handheld,Math.max(0,local)):st;}
  function cameraAt0(doc,shot,local){const cam=doc.cameras.find(c=>c.id===(shot&&shot.camera));if(!cam)return null;
    const base={pos:cam.pos,look_at:cam.look_at||null,rot:cam.look_at?null:(cam.rot||[90,0,0]),roll:cam.roll||0,lens:cam.lens,sensor:cam.sensor};
    const keys=shot.keys;if(!keys||keys.length<2)return {...base,camera:cam.id};
    const d=shot.duration;let t=clamp(local,0,d);
    if(shot.ease==='smooth'&&d>0){const x=t/d;t=d*x*x*(3-2*x);}
    const full=k=>({pos:k.pos||base.pos,look_at:k.look_at||(k.rot?null:base.look_at),rot:k.rot||(k.look_at?null:base.rot),roll:fin(k.roll)?k.roll:base.roll,lens:fin(k.lens)?k.lens:base.lens});
    const [ka,kb,u0]=bracket(keys,t);const a=full(ka),b=full(kb);const u=shot.ease==='hold'?0:u0;
    const out={pos:lerpv(a.pos,b.pos,u),roll:lerp(a.roll,b.roll,u),lens:lerp(a.lens,b.lens,u),sensor:base.sensor,camera:cam.id,look_at:null,rot:null};
    if(a.look_at&&b.look_at)out.look_at=lerpv(a.look_at,b.look_at,u);
    else if(a.rot&&b.rot)out.rot=lerpv(a.rot,b.rot,u);
    else{const pick=u<0.5?a:b;out.look_at=pick.look_at;out.rot=pick.rot;}
    return out;}
  // 物体在整场时间 t 的样子：位置、朝向直线插，姿势和藏不藏到点直接换
  function objectAt(o,t){if(!o.keys||!o.keys.length)return {pos:o.pos,rot:o.rot,pose:o.pose,joints:o.joints,hidden:!!o.hidden};
    const [a,b,u]=bracket(o.keys,t);const step=[...o.keys].reverse().find(k=>k.t<=t)||o.keys[0];
    return {pos:lerpv(a.pos||o.pos,b.pos||o.pos,u),rot:lerpv(a.rot||o.rot,b.rot||o.rot,u),pose:step.pose!=null?step.pose:o.pose,joints:step.joints||o.joints,hidden:typeof step.hidden==='boolean'?step.hidden:!!o.hidden};}

  // ---------- 画法（格式「画法 draw」一节） ----------
  const drawStyle=doc=>doc&&['rough','detail','block'].includes(doc.draw)?doc.draw:'rough';
  const DECOR=new Set(['盆栽','杯子','手机','书','包','话筒架','笔记本电脑','纸箱']);
  // 糙画法里组（家具）怎么画：每个最外层的组，返回要画的几块外框（组自己坐标里的 min、max 和颜色）；摆设组返回 hide。
  // 外框按零件的 size 和各层 pos、rot 算（不碰三维库）。人、灯不算进去，照常画。带 seats 的：座面高度以下合成一块，以上的各画各的
  function primBox(o){const s=o.size||[1,1,1];if(o.kind==='plane')return [[-s[0]/2,-s[1]/2,0],[s[0]/2,s[1]/2,0]];return [[-s[0]/2,-s[1]/2,0],[s[0]/2,s[1]/2,s[2]]];}
  function groupBlocks(doc){const by=new Map(doc.objects.map(o=>[o.id,o]));const out=new Map();
    const topGroup=o=>{let top=null;for(let p=o.parent&&by.get(o.parent),n=0;p&&n<40;p=p.parent&&by.get(p.parent),n++)if(p.kind==='group')top=p;return top;};
    const parts=new Map();
    for(const o of doc.objects){if(o.hidden||!SHAPES.includes(o.kind))continue;const g=topGroup(o);if(!g)continue;
      // 零件的 8 个角，一层层换到最外层组的坐标里
      const [a,b]=primBox(o);let pts=[];for(const x of [a[0],b[0]])for(const y of [a[1],b[1]])for(const z of [a[2],b[2]])pts.push([x,y,z]);
      for(let q=o;q&&q!==g;q=q.parent&&by.get(q.parent)){const m=mat(q.rot||[0,0,0]);pts=pts.map(p=>add(apply(m,p),q.pos||[0,0,0]));}
      const mn=[0,1,2].map(i=>Math.min(...pts.map(p=>p[i]))),mx=[0,1,2].map(i=>Math.max(...pts.map(p=>p[i])));const s=o.size||[1,1,1];
      if(!parts.has(g.id))parts.set(g.id,[]);parts.get(g.id).push({min:mn,max:mx,color:o.color||DEF.color,vol:Math.abs(s[0]*s[1]*(o.kind==='plane'?0.001:s[2]))});}
    const merge=list=>{const min=[0,1,2].map(i=>Math.min(...list.map(p=>p.min[i]))),max=[0,1,2].map(i=>Math.max(...list.map(p=>p.max[i])));const big=list.reduce((m,p)=>p.vol>m.vol?p:m,list[0]);return {min,max,color:big.color};};
    for(const o of doc.objects){if(o.kind!=='group'||topGroup(o)||o.silhouette===true)continue;
      if(o.preset&&DECOR.has(o.preset)){out.set(o.id,{hide:true,blocks:[]});continue;}const list=parts.get(o.id);if(!list||!list.length){out.set(o.id,{hide:false,blocks:[]});continue;}
      const seats=Array.isArray(o.seats)?o.seats.filter(p=>Array.isArray(p)&&p.length===3&&p.every(fin)):[];
      if(!seats.length){out.set(o.id,{hide:false,blocks:[merge(list)]});continue;}
      const seatZ=Math.max(...seats.map(p=>p[2]));const low=list.filter(p=>p.max[2]<=seatZ+0.02),high=list.filter(p=>p.max[2]>seatZ+0.02);
      out.set(o.id,{hide:false,blocks:[...(low.length?[merge(low)]:[]),...high.map(p=>({min:p.min,max:p.max,color:p.color}))]});}
    return out;}
  // 墙在镜头外面就不画（格式第 4 节 cutaway），照插件 scene.py 的 cut_away、room_center 一样算：每面墙按它在世界里的外框（各层 pos、rot 都换上）；
  // 屋子中心是所有 cutaway 外框合起来的中心（高度取 0）。镜头在墙的外框里（各边放宽 0.05 米）不画；墙薄的那个方向上镜头和屋子中心隔着墙不画；
  // 平放的（天花板、车顶，薄的方向是上下）镜头不在那块地方的正上下方时也不画
  function worldBox(by,o){const s=o.size||[1,1,1];let pts=[];
    for(const x of [-s[0]/2,s[0]/2])for(const y of [-s[1]/2,s[1]/2])for(const z of [0,s[2]])pts.push([x,y,z]);
    for(let q=o,n=0;q&&n<40;q=q.parent&&by.get(q.parent),n++){const m=mat(q.rot||[0,0,0]);pts=pts.map(p=>add(apply(m,p),q.pos||[0,0,0]));}
    return [[0,1,2].map(i=>Math.min(...pts.map(p=>p[i]))),[0,1,2].map(i=>Math.max(...pts.map(p=>p[i])))];}
  // 视图每次接收文档时重算墙的位置。转动视角时只需判断相机在哪一边。
  function prepareCutaway(doc){const walls=doc.objects.filter(o=>o.cutaway&&o.size);if(!walls.length)return ()=>new Set();
    const by=new Map(doc.objects.map(x=>[x.id,x]));
    const boxes=walls.map(w=>worldBox(by,w));const lo=[0,1].map(i=>Math.min(...boxes.map(b=>b[0][i]))),hi=[0,1].map(i=>Math.max(...boxes.map(b=>b[1][i])));
    const center=[(lo[0]+hi[0])/2,(lo[1]+hi[1])/2,0];
    const planes=boxes.map(([a,b],i)=>{
      const ext=[0,1,2].map(j=>b[j]-a[j]);
      const axis=ext.indexOf(Math.min(...ext));
      return {id:walls[i].id,a,b,axis,mid:(a[axis]+b[axis])/2};
    });
    return cam=>{
      const out=new Set();
      if(!cam)return out;
      for(const {id,a,b,axis,mid} of planes){
        const inside=[0,1,2].every(i=>a[i]-0.05<=cam[i]&&cam[i]<=b[i]+0.05);
        const outside=axis===2&&!(lo[0]<=cam[0]&&cam[0]<=hi[0]&&hi[1]>=cam[1]&&cam[1]>=lo[1]);
        if(inside||outside||(cam[axis]-mid)*(center[axis]-mid)<0)out.add(id);
      }
      return out;
    };
  }
  function cutawayHidden(doc,cam){return prepareCutaway(doc)(cam);}
  // 新加的镜头：有房间（所有 cutaway 墙围出来的那块）时放进屋里。从看的那个点沿着往眼睛的方向退，最多退到离墙 0.3 米；高 1.5 米，看那个点。没有房间就照眼下的视角
  function roomBox(doc){const walls=doc.objects.filter(o=>o.cutaway&&o.size);if(!walls.length)return null;const by=new Map(doc.objects.map(x=>[x.id,x]));const boxes=walls.map(w=>worldBox(by,w));
    return {lo:[0,1].map(i=>Math.min(...boxes.map(b=>b[0][i]))),hi:[0,1].map(i=>Math.max(...boxes.map(b=>b[1][i])))};}
  function cameraInside(doc,st){const room=roomBox(doc);if(!st||!room||!st.look_at)return st;const m=0.3;const lo=[room.lo[0]+m,room.lo[1]+m],hi=[room.hi[0]-m,room.hi[1]-m];if(lo[0]>=hi[0]||lo[1]>=hi[1])return st;
    const inRoom=p=>p[0]>=lo[0]&&p[0]<=hi[0]&&p[1]>=lo[1]&&p[1]<=hi[1];if(inRoom(st.pos))return st;
    const t=[clamp(st.look_at[0],lo[0],hi[0]),clamp(st.look_at[1],lo[1],hi[1])];let dx=st.pos[0]-t[0],dy=st.pos[1]-t[1];const L=Math.hypot(dx,dy);if(L<1e-6){dx=0;dy=-1;}else{dx/=L;dy/=L;}
    let k=Infinity;for(const [d,a,lo2,hi2] of [[dx,t[0],lo[0],hi[0]],[dy,t[1],lo[1],hi[1]]]){if(d>1e-9)k=Math.min(k,(hi2-a)/d);else if(d<-1e-9)k=Math.min(k,(lo2-a)/d);}
    if(!Number.isFinite(k))k=0;const pos=[t[0]+dx*k,t[1]+dy*k,1.5];const look=[st.look_at[0],st.look_at[1],Math.max(0.8,Math.min(1.6,st.look_at[2]||1.2))];return {...st,pos,look_at:look};}
  // ---------- 两边同时改：按 id 三方合并 ----------
  // base 是两边上次一致的那份，mine 是页面这边，theirs 是磁盘上（成员改过的）。每样东西逐项比：只有一边改了就要那一边；两边都改了同一项留页面这边（用户刚做的），记进 clashes。
  // 一边删了、另一边没动就删；一边删了、另一边改过就留着。新加的两边都留。
  // 顺序谁挪过照谁的，都挪过照 theirs；新加的，theirs 的在前、页面这边的接在后面。
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  function mergeItem(b,m,t,stat){if(!b){return m;}const out={};const keys=new Set([...Object.keys(b),...Object.keys(m),...Object.keys(t)]);
    for(const k of keys){const bm=!same(b[k],m[k]),bt=!same(b[k],t[k]);let v;if(bm&&bt&&!same(m[k],t[k])){stat.clashes++;v=m[k];}else v=bm?m[k]:t[k];if(v!==undefined)out[k]=v;}return out;}
  function mergeList(bl,ml,tl,stat){const B=new Map(bl.map(x=>[x.id,x])),M=new Map(ml.map(x=>[x.id,x])),T=new Map(tl.map(x=>[x.id,x]));const out=[];
    for(const t of tl){const b=B.get(t.id),m=M.get(t.id);
      if(!m){if(b&&same(b,t))continue;out.push(t);continue;}   // 页面删了：磁盘那份没动就删，动过就留
      out.push(b?mergeItem(b,m,t,stat):m);}
    for(const m of ml){if(T.has(m.id))continue;const b=B.get(m.id);if(b&&same(b,m))continue;   // 磁盘那边删了、页面没动：删
      out.push(m);}
    return mergeOrder(bl,ml,tl,out);}
  // 磁盘那边没挪过顺序：照页面的排（用户拖过的、撤销补回来的都在原位），磁盘那边新加的跟在它原来前面那一样的后面
  function mergeOrder(bl,ml,tl,out){const ids=l=>l.map(x=>x.id),B=new Set(ids(bl)),T=new Set(ids(tl));
    if(!same(ids(bl).filter(id=>T.has(id)),ids(tl).filter(id=>B.has(id))))return out;
    const left=new Map(out.map(x=>[x.id,x])),list=[];for(const {id} of ml)if(left.has(id)){list.push(left.get(id));left.delete(id);}
    let at=0;for(const {id} of tl){if(left.has(id))list.splice(at++,0,left.get(id));else{const i=list.findIndex(x=>x.id===id);if(i>=0)at=i+1;}}
    return list;}
  // 磁盘编号留给下一次合并作基准。页面从同一空场景添加时可能也从 o1、c1、s1 开始。
  function separate(base,mine,theirs){
    const entities=d=>[...d.objects,...d.cameras],shots=d=>d.shots;
    // 读回来的场景已补齐默认值。碰到同号新增时，两边按同一套读法比较。
    let local,disk;
    const mapFor=(list,links)=>{
      const old=new Set(list(base).map(x=>x.id)),other=new Set(list(theirs).map(x=>x.id));
      const added=list(mine).filter(x=>!old.has(x.id)&&other.has(x.id)),map=new Map();
      if(!added.length)return map;
      local=local||normalize(mine).doc;disk=disk||normalize(theirs).doc;
      const index=doc=>new Map(list(doc).map(x=>[x.id,x]));
      const a=index(local),b=index(disk),used=new Set([...old,...other,...a.keys()]);let n=0;
      const split=id=>{
        let next;do{next='local'+(++n);}while(used.has(next));
        used.add(next);map.set(id,next);
      };
      for(const {id} of added)if(!a.has(id)||!same(a.get(id),b.get(id)))split(id);
      // 即使自身字段相同，所属的组、机位或构图对象分开了，引用它们的也要分开。
      let count;
      do{
        count=map.size;
        for(const x of added)if(!map.has(x.id)&&links(x,map))split(x.id);
      }while(count!==map.size);
      return map;
    };
    const ids=mapFor(entities,(x,map)=>map.has(x.parent));
    const cuts=mapFor(shots,x=>ids.has(x.camera)||['on','with'].some(k=>
      Array.isArray(x.framing?.[k])&&x.framing[k].some(id=>ids.has(id))));
    if(!ids.size&&!cuts.size)return null;
    const ref=id=>ids.get(id)||id,shot=id=>cuts.get(id)||id;
    const rewrite=doc=>{
    const local=clone(doc);
    for(const o of entities(local)){o.id=ref(o.id);if(o.parent)o.parent=ref(o.parent);}
    for(const s of local.shots){
      s.id=shot(s.id);s.camera=ref(s.camera);
      for(const k of ['on','with'])if(Array.isArray(s.framing?.[k]))s.framing[k]=s.framing[k].map(ref);
    }
    return local;
    };
    return {ref,shot,rewrite};
  }
  function merge(base,mine,theirs){const stat={clashes:0};
    const renumber=separate(base,mine,theirs);
    if(renumber)mine=renumber.rewrite(mine);
    // 存盘记号（rev、谁存的、什么时候）不算改动，一律跟磁盘那份
    const stamp=d=>({...strip(d),rev:base.rev,updated_by:base.updated_by,updated_at:base.updated_at});
    const out=mergeItem(stamp(base),stamp(mine),strip(theirs),stat);out.updated_by=theirs.updated_by;if(theirs.updated_at!==undefined)out.updated_at=theirs.updated_at;else delete out.updated_at;
    out.objects=mergeList(base.objects,mine.objects,theirs.objects,stat);out.cameras=mergeList(base.cameras,mine.cameras,theirs.cameras,stat);out.shots=mergeList(base.shots,mine.shots,theirs.shots,stat);
    if(overLimit(out))throw Error('场景已满，无法合并。');
    out.rev=theirs.rev;const n=normalize(out);return {doc:n.doc,clashes:stat.clashes,renumber};}
  const strip=d=>{const x={...d};delete x.objects;delete x.cameras;delete x.shots;return x;};
  // 两份之间变了哪几样（给成员改完后闪一下用）：返回 id 列表
  function changed(a,b){if(!a||!b)return [];const out=[];for(const k of ['objects','cameras','shots']){const A=new Map(a[k].map(x=>[x.id,x]));for(const x of b[k]){const y=A.get(x.id);if(!y||!same(x,y))out.push(x.id);}
    const B=new Set(b[k].map(x=>x.id));for(const x of a[k])if(!B.has(x.id))out.push(x.id);}return out;}

  // ---------- 改动 ----------
  const clone=d=>JSON.parse(JSON.stringify(d));
  function newId(doc,prefix){const used=new Set([...doc.objects,...doc.cameras].map(x=>x.id).concat(doc.shots.map(s=>s.id)));let n=1;
    for(const x of used){const m=new RegExp('^'+prefix+'(\\d+)$').exec(x);if(m)n=Math.max(n,Number(m[1])+1);}while(used.has(prefix+n))n++;return prefix+n;}
  function newName(doc,word){const used=new Set([...doc.objects,...doc.cameras,...doc.shots].map(x=>x.name));let n=1;while(used.has(word+' '+n))n++;return word+' '+n;}
  function emptyScene(name){return normalize({format:'creator-previs',version:1,name,fps:24,aspect:'16:9',world:{...DEF.world},objects:[],cameras:[],shots:[],rev:0,updated_by:'user'}).doc;}
  // 加一样东西：kind 之一；word 是默认名字（页面上的字），at 是位置
  function addObject(doc,kind,word,at,extra){const d=clone(doc);const o={id:newId(d,'o'),name:newName(d,word),kind,parent:null,pos:posv(at)||[0,0,0],rot:[0,0,0]};
    if(SIZE[kind])o.size=SIZE[kind].slice();if(kind==='plane')o.size=[4,4,0.001];o.color=kind==='person'?DEF.person:DEF.color;if(kind==='person'){o.height=DEF.height;o.pose='站';o.joints={};}
    if(kind==='light')o.light={type:'sun',power:1,color:'#ffffff'};Object.assign(o,extra||{});
    if(d.objects.length>=LIM.objects)return {doc,id:null};d.objects.push(o);return {doc:d,id:o.id};}
  function addCamera(doc,word,state){const d=clone(doc);if(d.cameras.length>=LIM.cameras)return {doc,id:null};
    const c={id:newId(d,'c'),name:newName(d,word),pos:posv(state&&state.pos)||[0,-6,1.6],lens:state&&fin(state.lens)?clamp(state.lens,LIM.lensMin,LIM.lensMax):DEF.lens,sensor:DEF.sensor};
    if(state&&posv(state.look_at))c.look_at=state.look_at.slice();else c.rot=rotv(state&&state.rot)||[90,0,0];
    d.cameras.push(c);return {doc:d,id:c.id};}
  // 某样东西和它下面所有的（组里的组也算）
  function descendants(doc,ids){const set=new Set(ids);let grew=true;while(grew){grew=false;for(const o of doc.objects)if(o.parent!=null&&set.has(o.parent)&&!set.has(o.id)){set.add(o.id);grew=true;}}return set;}
  function remove(doc,ids){const d=clone(doc);const set=descendants(d,ids);const before=d.objects.length+d.cameras.length;
    d.objects=d.objects.filter(o=>!set.has(o.id));d.cameras=d.cameras.filter(c=>!set.has(c.id));return {doc:d,count:before-d.objects.length-d.cameras.length};}
  // 复制：带着组里的东西一起，换新 id，往 +X 挪半米；返回新的那几样（顶层的）
  function duplicate(doc,ids,offset){let d=clone(doc);const off=offset||[0.5,0,0];const set=descendants(d,ids);const map=new Map();const tops=[];
    const objs=d.objects.filter(o=>set.has(o.id));if(d.objects.length+objs.length>LIM.objects)return {doc,ids:[]};
    for(const o of objs){const id=newId(d,'o');map.set(o.id,id);d.objects.push({id,_tmp:true});}
    d.objects=d.objects.filter(o=>!o._tmp);
    for(const o of objs){const n=clone(o);n.id=map.get(o.id);n.name=newName(d,o.name.replace(/ \d+$/,''));if(map.has(o.parent))n.parent=map.get(o.parent);else{n.pos=add(n.pos,off);tops.push(n.id);if(n.keys)n.keys=n.keys.map(k=>k.pos?{...k,pos:add(k.pos,off)}:k);}d.objects.push(n);}
    for(const c of d.cameras.filter(c=>ids.includes(c.id))){if(d.cameras.length>=LIM.cameras)break;const n=clone(c);n.id=newId(d,'c');n.name=newName(d,c.name.replace(/ \d+$/,''));n.pos=add(n.pos,off);if(n.look_at)n.look_at=add(n.look_at,off);d.cameras.push(n);tops.push(n.id);}
    return {doc:d,ids:tops};}
  // 成组：只组同一个父亲下面的东西（不同组里的不一起组）。组放在它们位置的平均处（高度取最低），组不转
  function group(doc,ids,word){if(doc.objects.length>=LIM.objects)return {doc,id:null,why:'full'};const d=clone(doc);const objs=d.objects.filter(o=>ids.includes(o.id));if(objs.length<1)return {doc,id:null};
    const parent=objs[0].parent;if(!objs.every(o=>o.parent===parent))return {doc,id:null,why:'parents'};
    const c=[objs.reduce((s,o)=>s+o.pos[0],0)/objs.length,objs.reduce((s,o)=>s+o.pos[1],0)/objs.length,Math.min(...objs.map(o=>o.pos[2]))];
    const g={id:newId(d,'o'),name:newName(d,word),kind:'group',parent,pos:c,rot:[0,0,0]};
    for(const o of objs){o.parent=g.id;o.pos=sub(o.pos,c);if(o.keys)o.keys=o.keys.map(k=>k.pos?{...k,pos:sub(k.pos,c)}:k);}
    const at=d.objects.indexOf(objs[0]);d.objects.splice(at,0,g);return {doc:d,id:g.id};}
  // 拆组：组里的东西挂到组的父亲下面，位置和朝向换算成那一层的，样子不变；组本身删掉
  function ungroup(doc,gid){const d=clone(doc);const g=d.objects.find(o=>o.id===gid&&o.kind==='group');if(!g)return {doc,ids:[]};const m=mat(g.rot);const ids=[];
    for(const o of d.objects)if(o.parent===gid){o.parent=g.parent;o.pos=add(g.pos,apply(m,o.pos));o.rot=euler(mul(m,mat(o.rot)));if(o.keys)o.keys=o.keys.map(k=>({...k,...(k.pos?{pos:add(g.pos,apply(m,k.pos))}:{}),...(k.rot?{rot:euler(mul(m,mat(k.rot)))}:{})}));ids.push(o.id);}
    d.objects=d.objects.filter(o=>o!==g);return {doc:d,ids};}
  // 改一样东西的几项（页面上的输入框、拖动结束）。值不合规矩的那一项不改
  function setProps(doc,id,patch){const d=clone(doc);const o=d.objects.find(x=>x.id===id)||d.cameras.find(x=>x.id===id);if(!o)return doc;applyProps(o,patch,d.cameras.includes(o));return d;}
  function applyProps(o,patch,cam){
    for(const [k,v] of Object.entries(patch||{})){
      if(k==='name'){const s=str(v,LIM.name);if(s&&s.trim())o.name=s.trim();}
      else if(k==='pos'){const p=posv(v);if(p){if(o.keys&&o.keys.length&&!cam)o.keys=o.keys.map(x=>x.pos?{...x,pos:add(x.pos,sub(p,o.pos))}:x);o.pos=p;}}
      else if(k==='rot'){const r=rotv(v);if(r){o.rot=r;if(cam)delete o.look_at;}}
      else if(k==='look_at'){const p=posv(v);if(p){o.look_at=p;if(cam)delete o.rot;}}
      else if(k==='size'){const s=sizev(v);if(s&&o.size)o.size=s;}
      else if(k==='color'){const c=color(v);if(c)o.color=c;}
      else if(k==='height'){if(fin(v)&&o.kind==='person')o.height=clamp(v,0.1,10);}
      else if(k==='pose'){const s=str(v,40);if(s!=null)o.pose=s;}
      else if(k==='joints'){const j=joints(v);if(j)o.joints=j;}
      else if(k==='lens'){if(fin(v)&&cam)o.lens=clamp(v,LIM.lensMin,LIM.lensMax);}
      else if(k==='roll'){if(fin(v)&&cam)o.roll=clamp(v,-LIM.angle,LIM.angle);}
      else if(k==='light'){if(o.kind==='light'&&isObj(v))o.light=light({...o.light,...v});}
      else if(k==='steps'){if(fin(v)&&o.kind==='stairs')o.steps=clamp(Math.round(v),2,100);}
      else if(k==='opening'){if(o.kind==='arch'&&Array.isArray(v)&&v.length===2&&v.every(fin))o.opening=v.map(x=>clamp(x,0.05,1000));}
      else if(k==='hidden'||k==='locked'){if(v)o[k]=true;else delete o[k];}}
  }
  // 多选拖动只复制一次文档。摄影机和有走位的物体仍按各自的时间点编辑。
  function editMany(doc,changes){
    if(changes.length<2)return null;
    const indices=new Map(doc.objects.map((o,i)=>[o.id,i]));
    if(changes.some(({id})=>!indices.has(id)||doc.objects[indices.get(id)].keys?.length))return null;
    const d=clone(doc);
    for(const {id,...patch} of changes)applyProps(d.objects[indices.get(id)],patch,false);
    return d;
  }
  // ---------- 走位（物体在整场时间里的关键帧）和关节 ----------
  const KEY_EPS=1/48;   // 半帧以内算「正好在这一刻」
  const keyAt=(o,t)=>o.keys?o.keys.findIndex(k=>Math.abs(k.t-t)<KEY_EPS):-1;
  // 格式第 7 节：有 keys 时物体自己的 pos、rot、pose、joints 同步成第一个关键帧的
  function syncFirst(o){if(!o.keys||!o.keys.length){delete o.keys;return;}o.keys.sort((a,b)=>a.t-b.t);const k=o.keys[0];if(k.pos)o.pos=k.pos.slice();if(k.rot)o.rot=k.rot.slice();if(k.pose!=null)o.pose=k.pose;if(k.joints)o.joints=clone(k.joints);}
  function snapshotAt(o,t){const s=objectAt(o,t);const k={t:clamp(t,0,LIM.time),pos:s.pos.slice(),rot:s.rot.slice()};if(o.kind==='person'){k.pose=s.pose!=null?s.pose:(o.pose||'');k.joints=clone(s.joints||{});}return k;}
  // 在 t 这一刻记下它眼下的样子（已经有这一刻的就照眼下的重记）
  function addKey(doc,id,t){const d=clone(doc);const o=d.objects.find(x=>x.id===id);if(!o)return doc;const k=snapshotAt(o,t);o.keys=(o.keys||[]).filter(x=>Math.abs(x.t-t)>=KEY_EPS);
    if(o.keys.length>=LIM.keys)return doc;o.keys.push(k);syncFirst(o);return d;}
  function delKey(doc,id,t){const d=clone(doc);const o=d.objects.find(x=>x.id===id);if(!o||keyAt(o,t)<0)return doc;o.keys.splice(keyAt(o,t),1);if(!o.keys.length)delete o.keys;else syncFirst(o);return d;}
  // 清掉全部走位：停在 t 这一刻看到的样子
  function clearKeys(doc,id,t){const d=clone(doc);const o=d.objects.find(x=>x.id===id);if(!o||!o.keys)return doc;const k=snapshotAt(o,t);delete o.keys;o.pos=k.pos;o.rot=k.rot;if(k.joints){o.joints=k.joints;o.pose=k.pose;}return d;}
  // 在 t 这一刻改它（拖动、输入框、套姿势、拧关节）：没有走位就直接改；有走位就改这一刻的那个点，这一刻没有点就先在这一刻记一个再改
  function editAt(doc,id,patch,t){const o0=doc.objects.find(x=>x.id===id);if(!o0||!o0.keys||!o0.keys.length)return setProps(doc,id,patch);
    let d=keyAt(o0,t)<0?addKey(doc,id,t):clone(doc);const o=d.objects.find(x=>x.id===id);const k=o.keys[keyAt(o,t)];if(!k)return doc;
    const other={};for(const [f,v] of Object.entries(patch||{})){
      if(f==='pos'){const p=posv(v);if(p)k.pos=p;}else if(f==='rot'){const r=rotv(v);if(r)k.rot=r;}
      else if(f==='joints'){const j=joints(v);if(j)k.joints=j;}else if(f==='pose'){const s=str(v,40);if(s!=null)k.pose=s;}else other[f]=v;}
    syncFirst(o);return Object.keys(other).length?setProps(d,id,other):d;}
  // 拧一个关节：三个度数，全是 0 就去掉这一项；姿势名改成「自定义」（格式第 5 节）
  function setJoint(doc,id,joint,v,t){const o=doc.objects.find(x=>x.id===id);if(!o||o.kind!=='person'||!JOINTS.includes(joint))return doc;const r=vec(v,-360,360);if(!r)return doc;
    const cur={...((o.keys&&o.keys.length?objectAt(o,t||0).joints:o.joints)||{})};if(r.every(x=>x===0))delete cur[joint];else cur[joint]=r;
    return editAt(doc,id,{joints:cur,pose:'自定义'},t||0);}
  // 选中的几样（连同组里的）拿出来做成一件道具：外面包一个组放在原点，顶层几样的位置减去它们的中心（高度不动），id 重编成 p1、p2…；走位不带
  function extractProp(doc,ids){const set=descendants(doc,ids);const objs=doc.objects.filter(o=>set.has(o.id));if(!objs.length)return null;
    const tops=objs.filter(o=>!o.parent||!set.has(o.parent));const cx=tops.reduce((s,o)=>s+o.pos[0],0)/tops.length,cy=tops.reduce((s,o)=>s+o.pos[1],0)/tops.length;
    const map=new Map(objs.map((o,i)=>[o.id,'p'+(i+2)]));const out=[{id:'p1',name:'',kind:'group',pos:[0,0,0],rot:[0,0,0]}];
    for(const o of objs){const n=clone(o);delete n.keys;delete n.preset;n.id=map.get(o.id);if(tops.includes(o)){n.parent='p1';n.pos=[o.pos[0]-cx,o.pos[1]-cy,o.pos[2]];}else n.parent=map.get(o.parent);out.push(n);}
    if(tops.length===1&&tops[0].kind==='group'){const g=out.find(x=>x.id===map.get(tops[0].id));out.shift();g.parent=null;g.pos=[0,0,g.pos[2]];}
    return out;}
  // ---------- 在时间上拖点 ----------
  // 物体、小人的走位点：从 fromT 那一刻挪到 toT（整场秒数）。toT 上已经有别的点就不挪
  function moveKey(doc,id,fromT,toT){if(!fin(toT))return doc;const o0=doc.objects.find(x=>x.id===id);if(!o0||keyAt(o0,fromT)<0)return doc;const t=clamp(toT,0,LIM.time);
    if(o0.keys.some((k,i)=>i!==keyAt(o0,fromT)&&Math.abs(k.t-t)<KEY_EPS))return doc;const d=clone(doc);const o=d.objects.find(x=>x.id===id);o.keys[keyAt(o,fromT)].t=t;syncFirst(o);return d;}
  // 镜头在一镜里的机位点（镜内秒数）
  const shotKeyAt=(s,t)=>s.keys?s.keys.findIndex(k=>Math.abs(k.t-t)<KEY_EPS):-1;
  // 在镜内 local 这一刻记一个机位点，state 是镜头这一刻的样子；点不够两个时另一头补上镜头自己的样子（不然记了也不动）
  function addShotKeyAt(doc,shotId,local,state){const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);if(!s)return doc;const cam=d.cameras.find(c=>c.id===s.camera);if(!cam||!fin(local))return doc;
    const t=clamp(local,0,s.duration);const k={t,...camState({...cam,...state,look_at:state&&state.look_at||null,rot:state&&state.rot||null})};if(!k.look_at)delete k.look_at;if(!k.rot)delete k.rot;
    let keys=(s.keys||[]).filter(x=>Math.abs(x.t-t)>=KEY_EPS);if(keys.length>=LIM.keys)return doc;keys.push(k);
    if(keys.length<2){const other=t>s.duration/2?0:s.duration;keys.push({t:other,...camState(cam)});}
    s.keys=keys.sort((a,b)=>a.t-b.t);s.move='自定义';return d;}
  function moveShotKey(doc,shotId,fromT,toT){const s0=doc.shots.find(x=>x.id===shotId);if(!s0||shotKeyAt(s0,fromT)<0||!fin(toT))return doc;const t=clamp(toT,0,s0.duration);
    if(s0.keys.some((k,i)=>i!==shotKeyAt(s0,fromT)&&Math.abs(k.t-t)<KEY_EPS))return doc;const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);s.keys[shotKeyAt(s,fromT)].t=t;s.keys.sort((a,b)=>a.t-b.t);s.move='自定义';return d;}
  // 删一个机位点；剩不到两个就是镜头不动了，把点清掉
  function delShotKey(doc,shotId,t){const s0=doc.shots.find(x=>x.id===shotId);if(!s0||shotKeyAt(s0,t)<0)return doc;const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);s.keys.splice(shotKeyAt(s,t),1);
    if(s.keys.length<2){delete s.keys;delete s.move;}else s.move='自定义';return d;}
  // 在某一镜的某一刻挪镜头（拖手柄、填数）：这一镜有运动时改这一刻的机位点（没有就新记一个），没有运动时改镜头自己
  function editCamAt(doc,camId,patch,shotId,local){const s=shotId&&doc.shots.find(x=>x.id===shotId);
    if(!s||s.camera!==camId||!s.keys||s.keys.length<2||!fin(local))return setProps(doc,camId,patch);
    const cur=cameraAt0(doc,s,local);if(!cur)return setProps(doc,camId,patch);const st={pos:cur.pos,lens:cur.lens,roll:cur.roll,look_at:cur.look_at,rot:cur.rot};
    if(patch.pos){const p=posv(patch.pos);if(p)st.pos=p;}if(patch.rot){const r=rotv(patch.rot);if(r){st.rot=r;st.look_at=null;}}if(patch.look_at){const p=posv(patch.look_at);if(p){st.look_at=p;st.rot=null;}}
    if(fin(patch.lens))st.lens=clamp(patch.lens,LIM.lensMin,LIM.lensMax);
    const t=clamp(local,0,s.duration);let d=addShotKeyAt(doc,s.id,t,st);const other={...patch};delete other.pos;delete other.rot;delete other.look_at;delete other.lens;return Object.keys(other).length?setProps(d,camId,other):d;}
  function presetMatch(p,q){const words=String(q||'').toLowerCase().split(/\s+/).filter(Boolean);if(!words.length)return true;const hay=[p.name,p.id,p.category,p.about,...(p.aliases||[])].filter(Boolean).join(' ').toLowerCase();return words.every(w=>hay.includes(w));}
  // 走位最晚到哪一刻（拖条的长度用）
  const lastKey=doc=>doc.objects.reduce((m,o)=>o.keys&&o.keys.length?Math.max(m,o.keys[o.keys.length-1].t):m,0);
  // 镜头串
  function addShot(doc,cameraId,word){const d=clone(doc);if(d.shots.length>=LIM.shots)return {doc,id:null};const s={id:newId(d,'s'),name:newName(d,word),camera:cameraId,duration:3,ease:'smooth'};d.shots.push(s);return {doc:d,id:s.id};}
  function removeShot(doc,id){const d=clone(doc);d.shots=d.shots.filter(s=>s.id!==id);return d;}
  function moveShot(doc,id,to){const d=clone(doc);const i=d.shots.findIndex(s=>s.id===id);if(i<0)return doc;const [s]=d.shots.splice(i,1);d.shots.splice(clamp(to,0,d.shots.length),0,s);return d;}
  function setShot(doc,id,patch){const d=clone(doc);const s=d.shots.find(x=>x.id===id);if(!s)return doc;
    if(patch.name!=null){const n=str(patch.name,LIM.name);if(n&&n.trim())s.name=n.trim();}
    if(patch.camera!==undefined&&(patch.camera===null||d.cameras.some(c=>c.id===patch.camera)))s.camera=patch.camera;
    if(fin(patch.duration)){const old=s.duration;s.duration=clamp(patch.duration,LIM.durMin,LIM.durMax);if(s.keys&&old>0)s.keys=s.keys.map(k=>({...k,t:k.t*s.duration/old}));}
    if(EASES.includes(patch.ease))s.ease=patch.ease;return d;}
  // 把镜头眼下的样子记成这一镜开头（at=0）或结尾（at=1）的关键帧；另一头没有时补上镜头自己的样子
  function camState(c){const s={pos:c.pos.slice(),lens:c.lens};if(c.look_at)s.look_at=c.look_at.slice();else s.rot=(c.rot||[90,0,0]).slice();if(c.roll)s.roll=c.roll;return s;}
  function setShotKey(doc,shotId,at,state){const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);if(!s)return doc;const cam=d.cameras.find(c=>c.id===s.camera);if(!cam)return doc;
    const t=at?s.duration:0;let keys=(s.keys||[]).filter(k=>Math.abs(k.t-t)>1e-6);
    const k={t,...camState({...cam,...state,look_at:state.look_at||null,rot:state.rot||null})};if(!k.look_at)delete k.look_at;if(!k.rot)delete k.rot;
    if(keys.length>=LIM.keys)return doc;
    keys.push(k);if(keys.length<2){keys.push({t:at?0:s.duration,...camState(cam)});}
    s.keys=keys.sort((a,b)=>a.t-b.t);s.move='自定义';return d;}
  function clearShotKeys(doc,shotId){const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);if(s){delete s.keys;delete s.move;}return d;}

  // ---------- 预设 ----------
  // 预设库也是外面来的文件：整理一遍，坏的条目跳过
  function presets(raw){const out={scenes:[],props:[],poses:[],rigs:[],moves:[]};if(!isObj(raw))return out;
    const item=v=>isObj(v)&&idOk(v.id)&&typeof v.name==='string';
    for(const s of (Array.isArray(raw.scenes)?raw.scenes:[]).slice(0,200))if(item(s)&&isObj(s.scene))out.scenes.push({id:s.id,name:s.name.slice(0,LIM.name),about:str(s.about,200)||'',scene:s.scene});
    for(const s of (Array.isArray(raw.props)?raw.props:[]).slice(0,500))if(item(s)&&Array.isArray(s.objects))out.props.push({id:s.id,name:s.name.slice(0,LIM.name),about:str(s.about,200)||'',objects:s.objects,category:str(s.category,20)||'',aliases:(Array.isArray(s.aliases)?s.aliases:[]).filter(x=>typeof x==='string').slice(0,20).map(x=>x.slice(0,40))});
    for(const s of (Array.isArray(raw.poses)?raw.poses:[]).slice(0,500))if(item(s)){const j=joints(s.joints);if(j){const e={id:s.id,name:s.name.slice(0,LIM.name),about:str(s.about,200)||'',joints:j};const cy=str(s.cycle,40);if(cy)e.cycle=cy;out.poses.push(e);}}   // cycle：走路循环里的第二帧这类，列表里不列，显示时用它的值
    const SIZES={'特写':0.3,'近景':0.55,'中景':0.85,'全景':1.3,'远景':3.0};
    for(const s of (Array.isArray(raw.rigs)?raw.rigs:[]).slice(0,500))if(item(s)){const r={id:s.id,name:s.name.slice(0,LIM.name),about:str(s.about,200)||'',frame:SIZES[s.size]||(fin(s.size)?clamp(s.size,0.05,20):0.85),
      lens:fin(s.lens)?clamp(s.lens,LIM.lensMin,LIM.lensMax):35,aim:fin(s.aim)?clamp(s.aim,0,2):0.88,angle:fin(s.angle)?clamp(s.angle,-360,360):0,elev:fin(s.elev)?clamp(s.elev,-89,89):0,over:s.over===true};out.rigs.push(r);}
    const MK=['t','fwd','right','up','pan','tilt','orbit','rise','zoom'];
    for(const s of (Array.isArray(raw.moves)?raw.moves:[]).slice(0,500))if(item(s)&&Array.isArray(s.keys)){const keys=[];for(const k of s.keys.slice(0,LIM.keys)){if(!isObj(k)||!fin(k.t))continue;const e={};for(const f of MK)if(fin(k[f]))e[f]=clamp(k[f],f==='zoom'?0.05:-10000,f==='zoom'?20:10000);e.t=clamp(e.t,0,1);keys.push(e);}
      out.moves.push({id:s.id,name:s.name.slice(0,LIM.name),about:str(s.about,200)||'',per:s.per==='dist'?'dist':'m',keys:keys.sort((a,b)=>a.t-b.t)});}
    return out;}
  // 把一组预设里的物体加进来：重新编号、组里的关系照旧，顶层的往 at 挪
  function addObjects(doc,objects,at,tag){let d=clone(doc);const src=normalize({objects}).doc;if(!src||!src.objects.length)return {doc,ids:[]};
    if(d.objects.length+src.objects.length>LIM.objects)return {doc,ids:[],why:'full'};const map=new Map();
    for(const o of src.objects){const id=newId(d,'o');map.set(o.id,id);d.objects.push({id,kind:'group',name:'',pos:[0,0,0],rot:[0,0,0],parent:null,_tmp:1});}
    d.objects=d.objects.filter(o=>!o._tmp);const tops=[];const off=posv(at)||[0,0,0];
    for(const o of src.objects){const n={...o,id:map.get(o.id)};if(o.parent&&map.has(o.parent))n.parent=map.get(o.parent);else{n.parent=null;n.pos=add(n.pos,off);tops.push(n.id);}
      if(tag&&!n.preset)n.preset=tag;const own=String(o.name||'');n.name=newName(d,(tag&&tops.includes(n.id)&&o.kind==='group'&&(!own||own===o.id)?tag:own.replace(/ \d+$/,''))||o.kind);d.objects.push(n);}
    return {doc:d,ids:tops};}
  function applyPose(doc,ids,pose){let d=clone(doc);let n=0;for(const o of d.objects)if(ids.includes(o.id)&&o.kind==='person'){o.joints=clone(pose.joints);o.pose=pose.name;n++;}return {doc:d,count:n};}
  // 机位预设：主体（小人或物体）身高 H，景别决定画面装下多高，按焦距算距离；over 时镜头放在陪体肩后
  function vfov(lens,sensor,aspect){return 2*Math.atan(sensor/aspect/2/lens);}
  function subjectInfo(o){if(!o)return {at:[0,0,0],H:1.75,face:[0,1,0]};const H=o.kind==='person'?o.height:(o.size?o.size[2]||1:1);const z=(o.rot[2]||0)*D;return {at:o.pos,H,face:[-Math.sin(z),Math.cos(z),0]};}
  function rigState(rig,subject,partner,aspect){const s=subjectInfo(subject);const aim=[s.at[0],s.at[1],s.at[2]+rig.aim*s.H];
    const fov=vfov(rig.lens,DEF.sensor,aspect||16/9);
    if(rig.over&&partner){const p=subjectInfo(partner);const back=norm(sub([p.at[0],p.at[1],0],[s.at[0],s.at[1],0]));const side=[back[1],-back[0],0];const shoulder=p.at[2]+0.8*p.H;
      const pos=[p.at[0]+back[0]*0.5+side[0]*0.3,p.at[1]+back[1]*0.5+side[1]*0.3,shoulder+0.1];return {pos,look_at:aim,lens:rig.lens};}
    let frameH=rig.frame*s.H;if(partner){const p=subjectInfo(partner);frameH=Math.max(frameH,rig.frame*p.H+Math.hypot(p.at[0]-s.at[0],p.at[1]-s.at[1])/(aspect||16/9));}
    const dist=frameH/2/Math.tan(fov/2);const a=rig.angle*D,e=rig.elev*D;const f=s.face;const dir=[f[0]*Math.cos(a)-f[1]*Math.sin(a),f[0]*Math.sin(a)+f[1]*Math.cos(a),0];
    const pos=[aim[0]+dir[0]*dist*Math.cos(e),aim[1]+dir[1]*dist*Math.cos(e),aim[2]+dist*Math.sin(e)];return {pos,look_at:aim,lens:rig.lens};}
  // 运动预设：在这一镜的镜头上按顺序做 orbit、rise、fwd/right/up、pan/tilt、zoom，结果写成绝对的关键帧
  function moveKeys(move,cam,duration){const base={pos:cam.pos,look_at:cam.look_at||null,rot:cam.look_at?null:cam.rot,roll:cam.roll||0};const ax=camAxes(base);
    const target=cam.look_at?cam.look_at.slice():add(cam.pos,scl(ax.fwd,5));
    // per 是 dist 时 fwd、right、up 是「镜头到看的那个点的距离」的倍数
    const unit=move.per==='dist'?Math.max(0.01,len(sub(target,cam.pos))):1;
    return move.keys.map(k=>{let pos=cam.pos.slice(),tg=target.slice();
      const rotZ=(p,c,deg)=>{const a=deg*D,dx=p[0]-c[0],dy=p[1]-c[1];return [c[0]+dx*Math.cos(a)-dy*Math.sin(a),c[1]+dx*Math.sin(a)+dy*Math.cos(a),p[2]];};
      if(k.orbit)pos=rotZ(pos,tg,k.orbit);
      if(k.rise){const v=sub(pos,tg);const h=Math.hypot(v[0],v[1]);const r=len(v);const el=Math.atan2(v[2],h)+k.rise*D;const e2=clamp(el,-89*D,89*D);const k2=h>1e-9?r*Math.cos(e2)/h:0;pos=[tg[0]+v[0]*k2,tg[1]+v[1]*k2,tg[2]+r*Math.sin(e2)];}
      const a2=camAxes({pos,look_at:tg});const mv=add(add(scl(a2.fwd,(k.fwd||0)*unit),scl(a2.right,(k.right||0)*unit)),scl([0,0,1],(k.up||0)*unit));pos=add(pos,mv);tg=add(tg,mv);
      if(k.pan)tg=rotZ(tg,pos,-k.pan);
      if(k.tilt){const v=sub(tg,pos);const h=Math.hypot(v[0],v[1]);const r=len(v);const el=clamp(Math.atan2(v[2],h)+k.tilt*D,-89*D,89*D);const k2=h>1e-9?r*Math.cos(el)/h:0;tg=[pos[0]+v[0]*k2,pos[1]+v[1]*k2,pos[2]+r*Math.sin(el)];}
      const out={t:clamp((k.t||0)*duration,0,duration),pos,look_at:tg,lens:clamp(cam.lens*(k.zoom||1),LIM.lensMin,LIM.lensMax)};if(cam.roll)out.roll=cam.roll;return out;});}
  function applyMove(doc,shotId,move){const d=clone(doc);const s=d.shots.find(x=>x.id===shotId);if(!s)return {doc,ok:false};const cam=d.cameras.find(c=>c.id===s.camera);if(!cam)return {doc,ok:false};
    if(move.keys.length<2)delete s.keys;else s.keys=moveKeys(move,cam,s.duration);s.move=move.name;return {doc:d,ok:true};}
  // 文件名（= 场景名）能不能用
  function nameOk(n){return typeof n==='string'&&n.trim().length>0&&n.length<=60&&!/[\\/:*?"<>|\x00-\x1f]/.test(n)&&!n.startsWith('.')&&n.trim()===n;}

  const api={LIM,overLimit,KINDS,JOINTS,DEF,normalize,parse,serialize,aspectOf,mat,euler,lookRot,camAxes,total,shotAt,shotStart,cameraAt,objectAt,merge,changed,
    emptyScene,addObject,addCamera,descendants,remove,duplicate,group,ungroup,setProps,addShot,removeShot,moveShot,setShot,setShotKey,clearShotKeys,camState,
    SHAPES,MODEL_FILE,presets,addObjects,applyPose,rigState,moveKeys,applyMove,vfov,nameOk,clone,newName,presetMatch,addKey,delKey,clearKeys,editAt,setJoint,moveKey,addShotKeyAt,moveShotKey,delShotKey,editCamAt,keyAt,lastKey,KEY_EPS,extractProp,cameraInside,roomBox,shake,HANDHELD,drawStyle,groupBlocks,cutawayHidden,prepareCutaway,editMany,DECOR};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;else root.PrevisScene=api;
})(typeof window!=='undefined'?window:globalThis);
