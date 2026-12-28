// 白模预演页的三维画面：照场景文档画出物体、小人、镜头、灯，转视角、选中、拖动，从某个镜头看出去，按时间播。
// 用 three.js（vendor/three.js，MIT，随包带，不从网上拉）。世界坐标照场景格式：Z 朝上、米、度；旋转顺序 'ZYX' 等于 Blender 的 XYZ 欧拉。
// 只在有变化时画一帧（转视角、拖动、播放、闪一下），不动的时候不占显卡，核显上也省电。页面上的字一个也不在这里写。
(function(root){
  'use strict';
  const T=root.THREE,C=root.THREE_CONTROLS,S=root.PrevisScene;
  const mod=root.CreatorMac?root.CreatorMac.mod:e=>e.ctrlKey;   // 苹果上按 Command（ui/os-mac.js）
  const D=Math.PI/180;
  const SKIN='#e9c9a8';
  function create(host,cb){
    if(!T||!C)throw Error('nolib');
    T.Object3D.DEFAULT_UP.set(0,0,1);
    let renderer;
    try{renderer=new T.WebGLRenderer({antialias:true,powerPreference:'default',preserveDrawingBuffer:false});}catch(e){throw Error('nogl');}
    renderer.setPixelRatio(Math.min(1.5,root.devicePixelRatio||1));renderer.setClearColor(0x15171a,1);renderer.autoClear=false;
    const canvas=renderer.domElement;canvas.className='bm-canvas';canvas.tabIndex=0;host.append(canvas);
    const scene=new T.Scene();
    const world=new T.Group();scene.add(world);          // 场景里的东西
    const helpers=new T.Group();scene.add(helpers);      // 网格、坐标轴、地面
    const hemi=new T.HemisphereLight(0xffffff,0x888888,1.2);hemi.position.set(0,0,1);scene.add(hemi);
    const sun=new T.DirectionalLight(0xffffff,1.6);sun.position.set(4,-6,8);scene.add(sun);scene.add(sun.target);
    // 地面网格：three 的网格躺在 XZ 面上，转到 XY 面
    const grid=new T.GridHelper(40,40,0x5b6068,0x3a3e44);grid.rotation.x=Math.PI/2;grid.material.transparent=true;grid.material.opacity=0.55;grid.material.depthWrite=false;helpers.add(grid);
    const axisLine=(a,b,c)=>{const g=new T.BufferGeometry().setFromPoints([new T.Vector3(...a),new T.Vector3(...b)]);const l=new T.Line(g,new T.LineBasicMaterial({color:c,transparent:true,opacity:0.8}));l.renderOrder=1;return l;};
    helpers.add(axisLine([-20,0,0.001],[20,0,0.001],0xc0504d),axisLine([0,-20,0.001],[0,20,0.001],0x6aa84f));
    const ground=new T.Mesh(new T.PlaneGeometry(400,400),new T.MeshLambertMaterial({color:0x9a9a92}));ground.position.z=-0.002;ground.userData.ground=true;helpers.add(ground);
    // 编辑用的视角
    const eye=new T.PerspectiveCamera(50,1,0.05,2000);eye.up.set(0,0,1);eye.position.set(7,-9,6);
    const orbit=new C.OrbitControls(eye,canvas);orbit.target.set(0,0,0.8);orbit.enableDamping=false;orbit.screenSpacePanning=true;orbit.zoomToCursor=true;
    orbit.mouseButtons={LEFT:T.MOUSE.ROTATE,MIDDLE:T.MOUSE.PAN,RIGHT:T.MOUSE.PAN};orbit.update();
    const gizmo=new C.TransformControls(eye,canvas);gizmo.setSpace('local');gizmo.size=0.9;const gizmoHelper=gizmo.getHelper();
    // Three.js 也会更新隐藏子树的矩阵。手柄挂到物件时才接入场景，取消选择就移出。
    gizmo.addEventListener('object-changed',({value})=>{
      if(value)scene.add(gizmoHelper);else scene.remove(gizmoHelper);
    });
    // 从镜头看出去用的视角
    const shotCam=new T.PerspectiveCamera(40,16/9,0.05,2000);shotCam.up.set(0,0,1);shotCam.rotation.order='ZYX';
    const pivot=new T.Object3D();scene.add(pivot);       // 选了好几样时，拖的是这个点
    // 共用的几何体：底面中心在原点，按 size 缩放
    const G={
      box:new T.BoxGeometry(1,1,1).translate(0,0,0.5),
      cylinder:new T.CylinderGeometry(0.5,0.5,1,24).rotateX(Math.PI/2).translate(0,0,0.5),
      cone:new T.CylinderGeometry(0,0.5,1,24).rotateX(Math.PI/2).translate(0,0,0.5),
      sphere:new T.SphereGeometry(0.5,20,12).translate(0,0,0.5),
      plane:new T.PlaneGeometry(1,1),
      // 小人用：单位圆柱（沿 Z，中心在原点）、单位球、单位方块
      ucyl:new T.CylinderGeometry(1,1,1,10).rotateX(Math.PI/2),usph:new T.SphereGeometry(1,12,8),ubox:new T.BoxGeometry(1,1,1),
      oct:new T.OctahedronGeometry(0.15)};
    const mats=new Map();
    function mat(color,state){const k=color+'|'+(state||'');let m=mats.get(k);if(m)return m;
      m=new T.MeshLambertMaterial({color:new T.Color(color),side:T.DoubleSide});
      if(state==='sel'){m.emissive=new T.Color(0xff8a1f);m.emissiveIntensity=0.35;}
      if(state==='flash'){m.emissive=new T.Color(0x3fa7ff);m.emissiveIntensity=0.6;}
      if(state==='ghost'){m.transparent=true;m.opacity=0.35;}
      mats.set(k,m);return m;}
    const lineMats=new Map();const lineMat=c=>{let m=lineMats.get(c);if(!m){m=new T.LineBasicMaterial({color:c});lineMats.set(c,m);}return m;};
    // 每样东西一个节点：node 管位置和朝向（子物体挂在它下面），body 是画出来的形状
    const nodes=new Map();let doc=null,hiddenAt=()=>new Set();let sel=new Set();const flashUntil=new Map();let time=null;let looking=null;let aspect=16/9;let dirty=true;
    let jointEdit=null;const keepJ=o=>!!jointEdit&&jointEdit.id===o.id;
    let style='rough';
    const sigOf=(o,kind)=>JSON.stringify(kind==='cam'?[o.lens,o.sensor,aspect]:[o.kind,o.size,o.color,o.height,o.joints,o.light,o.look_at,keepJ(o),o.kind==='person'?[style,o.buildScale||1]:0,o.steps,o.opening,o.file,o.up,o.kind==='model'?modelSig(modelKey(o)):0]);
    // 小人三种画法（格式「画法」）：detail 是第 5 节带胳膊手脚、脖子、鼻子眼睛的；rough（默认）是几块同色方块、头正面一道深色横条、没有胳膊；
    // block 是摆好姿势以后整个人的外框一块，正面一块深色标记。关节和落地三种都一样
    const light45=hex=>{const c=new T.Color(hex);return '#'+new T.Color(c.r+(1-c.r)*0.45,c.g+(1-c.g)*0.45,c.b+(1-c.b)*0.45).getHexString();};
    function personBody(o,joints,keep,style){const H=o.height||1.75;const g=new T.Group();const body=new T.Group();g.add(body);const cloth=o.color,skin=SKIN;
      const st=keep&&style==='block'?'detail':(style||'rough');const DARK='#222222';
      const J={};const part=(geo,color,sx,sy,sz,x,y,z,parent)=>{const m=new T.Mesh(geo,mat(color));m.scale.set(sx,sy,sz);m.position.set(x,y,z);m.userData.id=o.id;parent.add(m);return m;};
      const joint=(name,parent,x,y,z)=>{const j=new T.Object3D();j.rotation.order='ZYX';j.position.set(x*H,y*H,z*H);const r=joints&&joints[name];if(r)j.rotation.set(r[0]*D,r[1]*D,r[2]*D);parent.add(j);J[name]=j;return j;};
      const det=st!=='rough';   // block 先照 detail 摆，量完外框再换
      const hips=joint('hips',body,0,0,0.53);if(det)part(G.ubox,cloth,0.18*H,0.11*H,0.10*H,0,0,-0.02*H,hips);
      const spine=joint('spine',hips,0,0,0);if(det)part(G.ubox,cloth,0.20*H,0.12*H,0.29*H,0,0,0.145*H,spine);else part(G.ubox,cloth,0.24*H,0.15*H,0.37*H,0,0,0.105*H,spine);
      const head=joint('head',spine,0,0,0.29);
      if(det){part(G.usph,skin,0.075*H,0.075*H,0.075*H,0,0,0.105*H,head);part(G.ubox,skin,0.03*H,0.05*H,0.03*H,0,0.075*H,0.105*H,head);part(G.ucyl,skin,0.03*H,0.03*H,0.05*H,0,0,0.02*H,head);
        for(const x of [-1,1])part(G.ubox,DARK,0.016*H,0.012*H,0.016*H,0.026*H*x,0.068*H,0.12*H,head);}
      else{part(G.ubox,cloth,0.08*H,0.08*H,0.065*H,0,0,0.0125*H,head);   // 头和肩之间补一截衣服同色的短连接
        part(G.ubox,light45(cloth),0.15*H,0.15*H,0.15*H,0,0,0.105*H,head);part(G.ubox,DARK,0.05*H,0.06*H,0.04*H,0,0.075*H,0.105*H,head);}
      for(const [s,x] of [['l',-1],['r',1]]){const arm=joint('arm_'+s,spine,0.115*x,0,0.27);const fa=joint('forearm_'+s,arm,0,0,-0.18);
        if(det){part(G.ucyl,cloth,0.022*H,0.022*H,0.18*H,0,0,-0.09*H,arm);part(G.ucyl,cloth,0.019*H,0.019*H,0.2*H,0,0,-0.1*H,fa);part(G.usph,skin,0.028*H,0.028*H,0.028*H,0,0,-0.23*H,fa);}
        const th=joint('thigh_'+s,hips,0.055*x,0,-0.03);const sh=joint('shin_'+s,th,0,0,-0.235);
        if(det){part(G.ucyl,cloth,0.035*H,0.035*H,0.235*H,0,0,-0.1175*H,th);part(G.ucyl,cloth,0.028*H,0.028*H,0.225*H,0,0,-0.1125*H,sh);part(G.ubox,cloth,0.06*H,0.14*H,0.04*H,0,0.035*H,-0.245*H,sh);}
        else{part(G.ubox,cloth,0.09*H,0.09*H,0.235*H,0,0,-0.1175*H,th);part(G.ubox,cloth,0.08*H,0.08*H,0.265*H,0,0,-0.1325*H,sh);}}
      // 落地：几处关键点减去各自的半径，最低的那处正好贴着 pos 的高度
      g.updateMatrixWorld(true);const inv=new T.Matrix4().copy(g.matrixWorld).invert();const v=new T.Vector3();let low=Infinity;
      const pt=(j,x,y,z,r)=>{v.set(x*H,y*H,z*H);j.localToWorld(v);v.applyMatrix4(inv);low=Math.min(low,v.z-r*H);};
      for(const s of ['l','r']){pt(J['shin_'+s],0,0,-0.225,0.04);pt(J['shin_'+s],0,0.105,-0.225,0.04);pt(J['shin_'+s],0,0,0,0.035);pt(J['forearm_'+s],0,0,-0.23,0.028);pt(J['arm_'+s],0,0,0,0.04);}
      pt(J.hips,0,0,0,0.07);pt(J.head,0,0,0.105,0.075);if(Number.isFinite(low))body.position.z=-low;
      if(keep){g.userData.J=J;return g;}
      if(st==='block'){g.updateMatrixWorld(true);const box=new T.Box3().setFromObject(body);const out=new T.Group();const sz=box.getSize(new T.Vector3()),c=box.getCenter(new T.Vector3());
        const m=new T.Mesh(G.ubox,mat(cloth));m.scale.copy(sz);m.position.copy(c);m.userData.id=o.id;out.add(m);
        const f=new T.Mesh(G.ubox,mat(DARK));f.scale.set(sz.x*0.6,0.01,sz.z*0.08);f.position.set(c.x,box.max.y+0.005,box.min.z+sz.z*0.88);f.userData.id=o.id;out.add(f);return out;}
      return mergeBody(g,o.id);}
    // 小人摆好以后按颜色并成两块（衣服、皮肤），一个小人只画两次，核显上人多也转得动
    function mergeBody(g,id){g.updateMatrixWorld(true);const inv=new T.Matrix4().copy(g.matrixWorld).invert();const by=new Map();
      g.traverse(m=>{if(!m.isMesh)return;const k=m.material.color.getHexString();if(!by.has(k))by.set(k,[]);by.get(k).push(m);});
      const out=new T.Group();const mtx=new T.Matrix4(),nm=new T.Matrix3(),v=new T.Vector3();
      for(const [hex,list] of by){let nv=0,ni=0;for(const m of list){nv+=m.geometry.attributes.position.count;ni+=m.geometry.index?m.geometry.index.count:m.geometry.attributes.position.count;}
        const pos=new Float32Array(nv*3),nor=new Float32Array(nv*3),idx=new Uint32Array(ni);let vo=0,io=0;
        for(const m of list){mtx.multiplyMatrices(inv,m.matrixWorld);nm.getNormalMatrix(mtx);const P=m.geometry.attributes.position,N=m.geometry.attributes.normal;
          for(let i=0;i<P.count;i++){v.fromBufferAttribute(P,i).applyMatrix4(mtx);pos.set([v.x,v.y,v.z],(vo+i)*3);v.fromBufferAttribute(N,i).applyMatrix3(nm).normalize();nor.set([v.x,v.y,v.z],(vo+i)*3);}
          const I=m.geometry.index;if(I)for(let i=0;i<I.count;i++)idx[io+i]=I.getX(i)+vo;else for(let i=0;i<P.count;i++)idx[io+i]=i+vo;io+=I?I.count:P.count;vo+=P.count;}
        const geo=new T.BufferGeometry();geo.setAttribute('position',new T.BufferAttribute(pos,3));geo.setAttribute('normal',new T.BufferAttribute(nor,3));geo.setIndex(new T.BufferAttribute(idx,1));geo.computeBoundingSphere();
        const mesh=new T.Mesh(geo,mat('#'+hex));mesh.userData.id=id;out.add(mesh);}
      return out;}
    function cameraBody(o){const g=new T.Group();const lens=o.lens||35,sensor=o.sensor||36;const d=0.7,hw=d*sensor/2/lens,hh=hw/aspect;
      const pts=[[0,0,0],[-hw,hh,-d],[0,0,0],[hw,hh,-d],[0,0,0],[hw,-hh,-d],[0,0,0],[-hw,-hh,-d],[-hw,hh,-d],[hw,hh,-d],[hw,hh,-d],[hw,-hh,-d],[hw,-hh,-d],[-hw,-hh,-d],[-hw,-hh,-d],[-hw,hh,-d],
        [-hw*0.5,hh*1.1,-d],[0,hh*1.5,-d],[0,hh*1.5,-d],[hw*0.5,hh*1.1,-d],[hw*0.5,hh*1.1,-d],[-hw*0.5,hh*1.1,-d]];
      const geo=new T.BufferGeometry().setFromPoints(pts.map(p=>new T.Vector3(...p)));const lines=new T.LineSegments(geo,lineMat(0x2b2b2b));lines.userData.id=o.id;lines.userData.frustum=true;g.add(lines);
      const box=new T.Mesh(G.ubox,mat('#3d4450'));box.scale.set(0.22,0.16,0.3);box.position.z=0.15;box.userData.id=o.id;g.add(box);
      const hit=new T.Mesh(new T.BoxGeometry(Math.max(hw*2,0.3),Math.max(hh*2,0.3),d),new T.MeshBasicMaterial({visible:false}));hit.position.z=-d/2;hit.userData.id=o.id;g.add(hit);return g;}
    // ---- 新形状：都在「外框底面中心是原点、外框 1×1×1」里做好，再按 size 拉伸（门洞、圆环按真尺寸做，不拉伸） ----
    const unitCache=new Map();
    function unit(key,make){let g=unitCache.get(key);if(!g){g=make();unitCache.set(key,g);}return g;}
    // 把几块方块并成一个几何体（台阶、门洞用）：boxes 是 [cx,cy,cz,sx,sy,sz]，cz 是这一块的中心高度
    function boxesGeo(boxes){const parts=boxes.map(([x,y,z,sx,sy,sz])=>new T.BoxGeometry(sx,sy,sz).translate(x,y,z).toNonIndexed());
      const n=parts.reduce((s,g)=>s+g.attributes.position.count,0);const pos=new Float32Array(n*3),nor=new Float32Array(n*3);let o=0;
      for(const g of parts){pos.set(g.attributes.position.array,o*3);nor.set(g.attributes.normal.array,o*3);o+=g.attributes.position.count;g.dispose();}
      const geo=new T.BufferGeometry();geo.setAttribute('position',new T.BufferAttribute(pos,3));geo.setAttribute('normal',new T.BufferAttribute(nor,3));geo.computeBoundingSphere();return geo;}
    // 台阶：低的一头在 -Y，往 +Y 一级级升高，每级实心到地面
    const stairsGeo=n=>unit('stairs'+n,()=>boxesGeo(Array.from({length:n},(_,i)=>[0,-0.5+(i+0.5)/n,(i+1)/n/2,1,1/n,(i+1)/n])));
    // 斜坡：-Y 那边高 0，+Y 那边高 1 的楔形
    const rampGeo=()=>unit('ramp',()=>{const A=[-0.5,-0.5,0],B=[0.5,-0.5,0],C=[0.5,0.5,0],Dd=[-0.5,0.5,0],E=[0.5,0.5,1],F=[-0.5,0.5,1];
      const tri=[A,C,B, A,Dd,C, Dd,F,E, Dd,E,C, A,B,E, A,E,F, A,F,Dd, B,C,E];const geo=new T.BufferGeometry();geo.setAttribute('position',new T.Float32BufferAttribute(tri.flat(),3));geo.computeVertexNormals();return geo;});
    // 半圆柱：躺着，轴沿 X，平面朝下；外框 1×1×1（高是半径方向）
    const halfGeo=()=>unit('halfcyl',()=>{const sh=new T.Shape();sh.moveTo(0.5,0);sh.absarc(0,0,0.5,0,Math.PI,false);sh.lineTo(0.5,0);
      const g=new T.ExtrudeGeometry(sh,{depth:1,bevelEnabled:false,curveSegments:20});g.applyMatrix4(new T.Matrix4().set(0,0,1,-0.5, 1,0,0,0, 0,2,0,0, 0,0,0,1));g.computeVertexNormals();return g;});
    // 门洞：一块墙板，下方正中挖一个 opening 宽高的洞；按真尺寸做
    // 照场景格式：洞宽夹到墙宽减 0.02 以内、洞高夹到墙高以内；洞和墙一样高时没有上面那块
    function archGeo(s,op){const [w,d,h]=s;const ow=Math.max(0,Math.min(op[0],w-0.02)),oh=Math.max(0,Math.min(op[1],h));const side=(w-ow)/2;
      return boxesGeo([[-(ow+side)/2,0,h/2,side,d,h],[(ow+side)/2,0,h/2,side,d,h],[0,0,oh+(h-oh)/2,ow,d,h-oh]].filter(x=>x[3]>1e-4&&x[5]>1e-4));}
    // 圆环：平躺在 XY 面上，管子粗 size[2]，外缘撑满 size[0]×size[1]
    // 照场景格式：管子粗 t=min(size[2], size[0]/2, size[1]/2)，中心线是半轴 size[0]/2−t/2、size[1]/2−t/2 的椭圆，截面是半径 t/2 的圆，中心高 size[2]/2
    function torusGeo(s){const t=Math.max(0.001,Math.min(s[2],s[0]/2,s[1]/2));const a=Math.max(0,s[0]/2-t/2),b=Math.max(0,s[1]/2-t/2),r=t/2,zc=s[2]/2;const U=40,V=12;
      const pos=[],idx=[];for(let i=0;i<=U;i++){const u=i/U*2*Math.PI;const cx=a*Math.cos(u),cy=b*Math.sin(u);let nx=b*Math.cos(u),ny=a*Math.sin(u);const nl=Math.hypot(nx,ny)||1;nx/=nl;ny/=nl;
        for(let j=0;j<=V;j++){const v=j/V*2*Math.PI;pos.push(cx+r*Math.cos(v)*nx,cy+r*Math.cos(v)*ny,zc+r*Math.sin(v));}}
      for(let i=0;i<U;i++)for(let j=0;j<V;j++){const p=i*(V+1)+j,q=(i+1)*(V+1)+j;idx.push(p,q,p+1,q,q+1,p+1);}
      const g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute(pos,3));g.setIndex(idx);g.computeVertexNormals();return g;}
    // ---- 导入的模型：读到以后并成一个几何体、换成 Z 朝上、缩到外框 1×1×1；读不了、太大都画灰方块 ----
    const models=new Map();   // file → {state:'loading'|'ok'|'bad'|'big', geo, natural:[x,y,z]}
    // 同一个文件按 obj 的 up 不同读成两份（glb 一律 Y 朝上）
    const modelKey=o=>o.file?o.file+(o.up==='z'&&/[.]obj$/i.test(o.file)?'|z':''):'';
    const modelSig=key=>{const m=key&&models.get(key);return m?m.state:'none';};
    function wantModel(o){const key=modelKey(o);if(!key||models.has(key)||!cb.loadModel)return;const token={state:'loading'};models.set(key,token);
      cb.loadModel(o.file,o.up).then(r=>{if(models.get(key)!==token)return;const m=r&&r.geo?{state:'ok',geo:r.geo,natural:r.natural}:{state:r&&r.big?'big':'bad'};models.set(key,m);if(doc)setDoc(doc);})
        .catch(()=>{if(models.get(key)!==token)return;models.set(key,{state:'bad'});if(doc)setDoc(doc);});}
    function shapeBody(o){const g=new T.Group();if(o.kind==='group')return g;
      if(o.kind==='stairs'||o.kind==='ramp'||o.kind==='halfcyl'||o.kind==='arch'||o.kind==='torus'||o.kind==='model'){const s=o.size||[1,1,1];let geo=null,scale=true;
        if(o.kind==='stairs')geo=stairsGeo(o.steps||5);else if(o.kind==='ramp')geo=rampGeo();else if(o.kind==='halfcyl')geo=halfGeo();
        else if(o.kind==='arch'){geo=archGeo(s,o.opening||[0.9,2.1]);scale=false;}else if(o.kind==='torus'){geo=torusGeo(s);scale=false;}
        else{wantModel(o);const m=models.get(modelKey(o));geo=m&&m.state==='ok'?m.geo:G.box;}
        const mesh=new T.Mesh(geo,mat(o.kind==='model'&&!(models.get(modelKey(o))||{}).geo?'#8a8a8a':o.color));if(scale)mesh.scale.set(s[0],s[1],s[2]);mesh.userData.id=o.id;g.add(mesh);return g;}
      if(o.kind==='person'){const pb=personBody(o,o.joints,keepJ(o),style);pb.scale.x=o.buildScale||1;return pb;}
      if(o.kind==='light'){const m=new T.Mesh(G.oct,mat('#ffd34d'));m.userData.id=o.id;g.add(m);return g;}
      const geo=G[o.kind]||G.box;const m=new T.Mesh(geo,mat(S.KINDS.includes(o.kind)?o.color:'#8a8a8a'));const s=o.size||[1,1,1];m.scale.set(s[0],s[1],o.kind==='plane'?1:s[2]);m.userData.id=o.id;g.add(m);return g;}
    const setRot=(n,r)=>{n.rotation.order='ZYX';n.rotation.set(r[0]*D,r[1]*D,r[2]*D);};
    function placeCam(n,state){n.position.set(...state.pos);n.rotation.order='ZYX';
      if(state.look_at){const t=new T.Vector3(...state.look_at);if(t.distanceToSquared(n.position)>1e-12){n.up.set(0,0,1);n.lookAt(t);}if(state.roll)n.rotateZ(state.roll*D);}
      else{const r=state.rot||[90,0,0];n.rotation.set(r[0]*D,r[1]*D,r[2]*D);}}
    // 照文档把画面里的东西对上：变了的才重做形状，组的关系变了才重挂
    function setDoc(next){doc=next;hiddenAt=S.prepareCutaway(doc);style=S.drawStyle(doc);const keep=new Set();
      const all=[...doc.objects.map(o=>[o,'obj']),...doc.cameras.map(c=>[c,'cam'])];
      for(const [o,kind] of all){keep.add(o.id);let e=nodes.get(o.id);const sig=sigOf(o,kind);
        if(!e){const node=new T.Object3D();node.rotation.order='ZYX';node.userData.id=o.id;e={node,body:null,sig:null,kind};nodes.set(o.id,e);}
        if(e.sig!==sig){if(e.body){e.node.remove(e.body);dispose(e.body);}e.body=kind==='cam'?cameraBody(o):shapeBody(o);if(shadows&&kind!=='cam')e.body.traverse(x=>{if(x.isMesh){x.castShadow=x.receiveShadow=true;}});e.node.add(e.body);e.sig=sig;e.blockSig=undefined;e.pose=JSON.stringify(o.joints||null);}
        e.o=o;}
      for(const [id,e] of nodes)if(!keep.has(id)){e.node.removeFromParent();if(e.body)dispose(e.body);nodes.delete(id);sel.delete(id);}
      // 挂到父亲下面（父亲不在就挂到世界上）
      for(const [id,e] of nodes){const p=e.kind==='obj'&&e.o.parent&&nodes.get(e.o.parent);const want=p?p.node:world;if(e.node.parent!==want)want.add(e.node);}
      groupLook();applyTime();restyle();attach();ground.visible=!!doc.world.ground;if(doc.world.ground)ground.material.color.set(doc.world.ground);
      hemi.intensity=0.6+1.4*doc.world.ambient;syncLights();invalidate();}
    const lightsG=new T.Group();scene.add(lightsG);let shadows=false;
    function syncLights(){for(const l of [...lightsG.children]){lightsG.remove(l);if(l.dispose)l.dispose();}
      const ls=doc.objects.filter(o=>o.kind==='light'&&!o.hidden).slice(0,4);sun.visible=!ls.length;
      for(const o of ls){const e=nodes.get(o.id);if(!e)continue;e.node.updateMatrixWorld(true);const p=e.node.getWorldPosition(new T.Vector3());const L=o.light||{type:'sun',power:1,color:'#ffffff'};
        const at=o.look_at?new T.Vector3(...o.look_at):p.clone().add(new T.Vector3(0,0,-1).applyQuaternion(e.node.getWorldQuaternion(new T.Quaternion())));
        let l;if(L.type==='point'){l=new T.PointLight(L.color,25*L.power,0,2);}else if(L.type==='spot'){l=new T.SpotLight(L.color,40*L.power,0,(L.cone||45)/2*D,0.3,2);}else{l=new T.DirectionalLight(L.color,1.6*L.power);}
        l.position.copy(p);if(l.target){l.target.position.copy(at);lightsG.add(l.target);}lightsG.add(l);shadowFor(l);}}
    // 影子：开着时平行光和聚光投影，所有东西投也接；在核显上慢一些，默认关
    function shadowFor(l){l.castShadow=shadows&&!l.isPointLight;if(l.castShadow){l.shadow.mapSize.set(1024,1024);if(l.isDirectionalLight){const c=l.shadow.camera;c.left=c.bottom=-15;c.right=c.top=15;c.near=0.5;c.far=80;c.updateProjectionMatrix();}l.shadow.bias=-0.0005;}}
    function setShadows(on){shadows=!!on;renderer.shadowMap.enabled=shadows;renderer.shadowMap.type=T.PCFShadowMap;shadowFor(sun);ground.receiveShadow=shadows;
      world.traverse(x=>{if(x.isMesh&&x.material&&x.material.visible!==false){x.castShadow=shadows;x.receiveShadow=shadows;}});for(const m of mats.values())m.needsUpdate=true;ground.material.needsUpdate=true;if(doc)syncLights();invalidate();}
    // 糙和方块画法：最外层的组（家具）整件画成几块外框，组里的零件不画；摆设组整组不画。细画法什么都不改
    function groupLook(){const info=style==='detail'?new Map():S.groupBlocks(doc);const by=new Map(doc.objects.map(o=>[o.id,o]));
      const topOf=o=>{let top=null;for(let p=o.parent&&by.get(o.parent),n=0;p&&n<40;p=p.parent&&by.get(p.parent),n++)if(p.kind==='group')top=p;return top;};
      for(const [id,e] of nodes){if(e.kind!=='obj')continue;const o=e.o;
        if(o.kind==='group'){const gi=info.get(id);const sig=JSON.stringify(gi||null);if(e.blockSig!==sig){if(e.body){e.node.remove(e.body);dispose(e.body);}const g=new T.Group();
            if(gi&&!gi.hide)for(const bk of gi.blocks){const m=new T.Mesh(G.ubox,mat(bk.color));m.scale.set(Math.max(0.001,bk.max[0]-bk.min[0]),Math.max(0.001,bk.max[1]-bk.min[1]),Math.max(0.001,bk.max[2]-bk.min[2]));
              m.position.set((bk.min[0]+bk.max[0])/2,(bk.min[1]+bk.max[1])/2,(bk.min[2]+bk.max[2])/2);m.userData.id=id;g.add(m);}
            e.body=g;e.node.add(g);e.blockSig=sig;if(shadows)g.traverse(x=>{if(x.isMesh)x.castShadow=x.receiveShadow=true;});}continue;}
        if(!e.body)continue;const top=['box','cylinder','sphere','cone','plane'].includes(o.kind)?topOf(o):null;
        e.body.visible=!(top&&info.has(top.id));
        if(o.kind==='person'||o.kind==='light'){const t2=topOf(o);e.node.visible=!(t2&&info.get(t2.id)&&info.get(t2.id).hide)&&!o.hidden;}}}
    function dispose(g){g.traverse(x=>{if(x.geometry&&!Object.values(G).includes(x.geometry)&&![...unitCache.values()].includes(x.geometry)&&![...models.values()].some(m=>m.geo===x.geometry))x.geometry.dispose();});}
    // 时间：time 为 null 时照文档摆；有值时照关键帧摆（不改文档）
    function applyTime(){if(!doc)return;for(const [,e] of nodes){const o=e.o;
      if(e.kind==='cam'){const at=time!=null&&cb.camAt?cb.camAt(o.id,time):null;placeCam(e.node,at||o);e.node.visible=!looking;continue;}
      const st=time==null?{pos:o.pos,rot:o.rot,hidden:!!o.hidden,joints:o.joints}:S.objectAt(o,time);
      e.node.position.set(...st.pos);setRot(e.node,st.rot);e.node.visible=!st.hidden&&!(looking&&o.kind==='light');   // 从镜头看出去时灯的记号不画（灯照样打光）
      if(o.kind==='person'){const p=JSON.stringify(st.joints||null);if(p!==e.pose){e.node.remove(e.body);dispose(e.body);e.body=personBody(o,st.joints,keepJ(o),style);e.body.scale.x=o.buildScale||1;if(shadows)e.body.traverse(x=>{if(x.isMesh){x.castShadow=x.receiveShadow=true;}});if(gizmo.object&&gizmo.object.userData.joint)attach();e.node.add(e.body);e.pose=p;restyleOne(o.id);}}}}
    function restyleOne(id){const e=nodes.get(id);if(!e||!e.body)return;const now=performance.now();const fl=(flashUntil.get(id)||0)>now;const on=sel.has(id);
      e.body.traverse(x=>{if(!x.isMesh||!x.material||x.material.visible===false)return;const base=x.userData.base||(x.userData.base=x.material.color.getHexString());x.material=mat('#'+base,fl?'flash':on?'sel':'');});
      e.body.traverse(x=>{if(x.isLineSegments&&x.userData.frustum)x.material=lineMat(on?0xff8a1f:fl?0x3fa7ff:0x2b2b2b);});}
    function restyle(){for(const id of nodes.keys())restyleOne(id);}
    const meshEditOn=()=>false;
    // 选中和拖动
    let mode='translate';
    function attach(){const ids=[...sel].filter(id=>nodes.has(id)&&!(nodes.get(id).o.locked)&&!(looking&&looking.camera===id));gizmo.detach();gizmo.showX=gizmo.showY=gizmo.showZ=true;if(!ids.length||mode==='select'||playing||looking)return;
      if(jointEdit&&ids.length===1&&ids[0]===jointEdit.id){const e=nodes.get(jointEdit.id);const j=e&&e.body&&e.body.userData.J&&e.body.userData.J[jointEdit.joint];if(j){j.userData.joint=jointEdit.joint;j.rotation.order='ZYX';gizmo.attach(j);gizmo.setMode('rotate');gizmo.setSpace('local');return;}}
      if(ids.length===1){const e=nodes.get(ids[0]);if(e.kind==='cam'&&mode==='scale')return;gizmo.attach(e.node);gizmo.setMode(mode);if(mode==='rotate'&&e.kind!=='cam'){gizmo.showX=false;gizmo.showY=false;}return;}
      // 好几样：拖的是放在它们中心的一个点，松手前每一样跟着这个点一起移、转、缩
      const box=new T.Box3();for(const id of ids)box.expandByObject(nodes.get(id).node);const c=box.getCenter(new T.Vector3());pivot.position.copy(c);pivot.rotation.set(0,0,0);pivot.scale.set(1,1,1);pivot.updateMatrixWorld();gizmo.attach(pivot);gizmo.setMode(mode);gizmo.setSpace('world');}
    let multiStart=null;
    gizmo.addEventListener('dragging-changed',ev=>{orbit.enabled=!ev.value&&!looking;
      if(ev.value){if(gizmo.object===pivot){pivot.updateMatrixWorld();multiStart={inv:pivot.matrixWorld.clone().invert(),items:[...sel].filter(id=>nodes.has(id)&&!nodes.get(id).o.locked).map(id=>{const n=nodes.get(id).node;n.updateMatrixWorld();return {id,n,w:n.matrixWorld.clone()};})};}}
      else{finishDrag();gizmo.setSpace('local');}});
    const tmpM=new T.Matrix4(),tmpP=new T.Matrix4();
    gizmo.addEventListener('change',()=>{if(gizmo.object===pivot&&multiStart&&gizmo.dragging){pivot.updateMatrixWorld();const delta=tmpM.multiplyMatrices(pivot.matrixWorld,multiStart.inv);
        for(const it of multiStart.items){const w=new T.Matrix4().multiplyMatrices(delta,it.w);tmpP.copy(it.n.parent.matrixWorld).invert();w.premultiply(tmpP);w.decompose(it.n.position,it.n.quaternion,it.n.scale);it.n.rotation.setFromQuaternion(it.n.quaternion,'ZYX');
          if(nodes.get(it.id).kind==='cam')it.n.scale.set(1,1,1);}}invalidate();});
    // 吸附：开着时移动 0.1 米、旋转 15 度、缩放 0.1 倍一格；拖的时候按住 Ctrl 临时反过来
    let snapOn=false,ctrlDown=false;
    function applySnap(){const on=snapOn!==ctrlDown;gizmo.setTranslationSnap(on?0.1:null);gizmo.setRotationSnap(on?15*D:null);gizmo.setScaleSnap(on?0.1:null);}
    const keySnap=e=>{const c=mod(e);if(c!==ctrlDown){ctrlDown=c;applySnap();}};window.addEventListener('keydown',keySnap,true);window.addEventListener('keyup',keySnap,true);
    function setSnap(on){snapOn=!!on;applySnap();}
    function setJointEdit(v){const old=jointEdit;jointEdit=v&&v.id&&v.joint?{id:v.id,joint:v.joint}:null;if(JSON.stringify(old)===JSON.stringify(jointEdit))return;if(doc)setDoc(doc);}
    // 落地：选中的每一样往下挪，让它在画面里最低的地方正好贴着 z=0；返回每一样的新位置（它父亲坐标里的）
    function groundAll(ids){const out=[];const v=new T.Vector3();for(const id of ids){const e=nodes.get(id);if(!e||e.kind!=='obj')continue;const b3=new T.Box3().expandByObject(e.node);if(b3.isEmpty())continue;
      const w=e.node.getWorldPosition(new T.Vector3());w.z-=b3.min.z;v.copy(w);e.node.parent.worldToLocal(v);out.push({id,pos:[v.x,v.y,v.z].map(x=>Math.round(x*1000)/1000)});}return out;}
    const r3=v=>Math.round(v*1000)/1000;const r2=v=>Math.round(v*100)/100;
    function finishDrag(){const out=[];
      const one=n=>{const e=nodes.get(n.userData.id);if(!e)return;const o=e.o;const ch={id:o.id,pos:[n.position.x,n.position.y,n.position.z].map(r3)};
        if(e.kind==='cam'){if(mode==='rotate')ch.rot=[n.rotation.x,n.rotation.y,n.rotation.z].map(a=>r2(a/D));}
        else ch.rot=[n.rotation.x,n.rotation.y,n.rotation.z].map(a=>r2(a/D));
        if(mode==='scale'&&e.kind==='obj'){const s=n.scale;if(o.kind==='person')ch.height=r3((o.height||1.75)*s.z);else if(o.size)ch.size=[o.size[0]*s.x,o.size[1]*s.y,o.size[2]*s.z].map(r3);n.scale.set(1,1,1);}
        out.push(ch);};
      if(gizmo.object&&gizmo.object.userData.joint&&jointEdit){const j=gizmo.object;if(cb.onJoint)cb.onJoint(jointEdit.id,j.userData.joint,[j.rotation.x,j.rotation.y,j.rotation.z].map(a=>r2(a/D)));return;}
      if(gizmo.object===pivot&&multiStart){for(const it of multiStart.items)one(it.n);multiStart=null;}else if(gizmo.object)one(gizmo.object);
      if(out.length&&cb.onTransform)cb.onTransform(out);}
    // 点选：按下和抬起几乎在同一处才算点（拖是转视角）
    const ray=new T.Raycaster();let down=null;
    canvas.addEventListener('pointerdown',e=>{down={x:e.clientX,y:e.clientY,b:e.button};canvas.focus();});
    // 先于转视角接住：按在东西上（又不在手柄上）就是要拖它，不让转视角那边收到这一下
    let grab=null;
    const ndcOf=(cx,cy)=>{const rect=canvas.getBoundingClientRect();const vp=viewport();return new T.Vector2(((cx-rect.left)-vp.x)/vp.w*2-1,-(((cy-rect.top)-vp.y)/vp.h)*2+1);};
    function topAt(cx,cy){const v=ndcOf(cx,cy);if(Math.abs(v.x)>1||Math.abs(v.y)>1)return null;ray.setFromCamera(v,looking?shotCam:eye);const cp=looking?looking.pos:[eye.position.x,eye.position.y,eye.position.z];const cut=hiddenAt(cp);
      const h=ray.intersectObjects(world.children,true).find(x=>x.object.visible&&x.object.userData.id&&!cut.has(x.object.userData.id)&&visibleUp(x.object));if(!h)return null;
      let e2=nodes.get(h.object.userData.id);while(e2&&e2.kind==='obj'&&e2.o.parent&&nodes.has(e2.o.parent))e2=nodes.get(e2.o.parent);return e2?{id:e2.o.id,point:h.point}:null;}
    canvas.addEventListener('pointerdown',e=>{if(e.button!==0||playing||meshEditOn()||gizmo.axis!==null||gizmo.dragging||e.shiftKey||mod(e)||e.altKey)return;const hit=topAt(e.clientX,e.clientY);if(!hit)return;
      const e0=nodes.get(hit.id);if(!e0||e0.kind!=='obj'||e0.o.locked)return;e.stopImmediatePropagation();
      const ids=sel.has(hit.id)?[...sel].filter(id=>nodes.has(id)&&nodes.get(id).kind==='obj'&&!nodes.get(id).o.locked):[hit.id];
      grab={id:hit.id,x:e.clientX,y:e.clientY,moving:false,plane:new T.Plane(new T.Vector3(0,0,1),-hit.point.z),start:hit.point.clone(),items:ids.map(id=>{const n=nodes.get(id).node;return {id,n,w:n.getWorldPosition(new T.Vector3())};})};
      canvas.setPointerCapture(e.pointerId);},{capture:true});
    canvas.addEventListener('pointermove',e=>{if(!grab)return;if(!grab.moving){if(Math.hypot(e.clientX-grab.x,e.clientY-grab.y)<4)return;grab.moving=true;orbit.enabled=false;if(!sel.has(grab.id)&&cb.onPick)cb.onPick(grab.id,false);}
      ray.setFromCamera(ndcOf(e.clientX,e.clientY),looking?shotCam:eye);const q=new T.Vector3();if(!ray.ray.intersectPlane(grab.plane,q))return;let dx=q.x-grab.start.x,dy=q.y-grab.start.y;
      if(snapOn!==ctrlDown){dx=Math.round(dx*10)/10;dy=Math.round(dy*10)/10;}
      for(const it of grab.items){const w=it.w.clone();w.x+=dx;w.y+=dy;it.n.position.copy(it.n.parent.worldToLocal(w));}if(gizmo.object)gizmo.object.updateMatrixWorld();invalidate();},{capture:true});
    const endGrab=e=>{if(!grab)return;const g=grab;grab=null;try{canvas.releasePointerCapture(e.pointerId);}catch{}orbit.enabled=!looking;
      if(!g.moving){down=null;if(cb.onPick)cb.onPick(g.id,false);return;}down=null;const out=g.items.map(it=>({id:it.id,pos:[it.n.position.x,it.n.position.y,it.n.position.z].map(r3)}));if(cb.onTransform)cb.onTransform(out);};
    canvas.addEventListener('pointerup',endGrab,{capture:true});canvas.addEventListener('pointercancel',endGrab,{capture:true});
    canvas.addEventListener('pointerup',e=>{if(!down||down.b!==0||gizmo.dragging){down=null;return;}if(e.defaultPrevented){down=null;return;}const moved=Math.hypot(e.clientX-down.x,e.clientY-down.y);down=null;if(moved>4)return;
      const rect=canvas.getBoundingClientRect();const vp=viewport();const x=((e.clientX-rect.left)-vp.x)/vp.w*2-1,y=-(((e.clientY-rect.top)-vp.y)/vp.h)*2+1;if(Math.abs(x)>1||Math.abs(y)>1)return;
      ray.setFromCamera(new T.Vector2(x,y),looking?shotCam:eye);ray.params.Line.threshold=0.05;
      const cp=looking?looking.pos:[eye.position.x,eye.position.y,eye.position.z];const cut=hiddenAt(cp);
      const hits=ray.intersectObjects(world.children,true).filter(h=>h.object.visible&&h.object.userData.id&&!cut.has(h.object.userData.id)&&visibleUp(h.object));
      let id=hits.length?hits[0].object.userData.id:null;
      // 点到组里的东西：选最外面那个组；按住 Alt 选点到的那一件
      if(id&&!e.altKey){let e2=nodes.get(id);while(e2&&e2.kind==='obj'&&e2.o.parent&&nodes.has(e2.o.parent))e2=nodes.get(e2.o.parent);if(e2)id=e2.o.id;}
      if(cb.onPick)cb.onPick(id,e.shiftKey||mod(e));});
    const visibleUp=o=>{for(let x=o;x;x=x.parent)if(!x.visible)return false;return true;};
    canvas.addEventListener('contextmenu',e=>e.preventDefault());
    orbit.addEventListener('change',invalidate);
    // 画面大小和画幅：看镜头时按场景的画幅留黑边
    let W=1,Hh=1;
    function resize(){const r=host.getBoundingClientRect();W=Math.max(1,Math.floor(r.width));Hh=Math.max(1,Math.floor(r.height));renderer.setSize(W,Hh,false);canvas.style.width=W+'px';canvas.style.height=Hh+'px';eye.aspect=W/Hh;eye.updateProjectionMatrix();invalidate();}
    function viewport(){if(!looking)return {x:0,y:0,w:W,h:Hh};let w=W,h=W/aspect;if(h>Hh){h=Hh;w=Hh*aspect;}return {x:(W-w)/2,y:(Hh-h)/2,w,h};}
    function configShotCam(st){placeCam(shotCam,st);shotCam.aspect=aspect;const sensorH=(st.sensor||36)/aspect;shotCam.fov=2*Math.atan(sensorH/2/st.lens)/D;shotCam.updateProjectionMatrix();}
    // 画一帧
    let frames=0;
    function draw(){dirty=false;frames++;const now=performance.now();let flashing=false;for(const [id,t] of flashUntil){if(t>now)flashing=true;else{flashUntil.delete(id);restyleOne(id);}}
      renderer.setViewport(0,0,W,Hh);renderer.setScissorTest(false);renderer.setClearColor(0x15171a,1);renderer.clear();
      if(looking){const vp=viewport();renderer.setScissorTest(true);renderer.setScissor(vp.x,Hh-vp.y-vp.h,vp.w,vp.h);renderer.setViewport(vp.x,Hh-vp.y-vp.h,vp.w,vp.h);
        const cut=hiddenAt(looking.pos);for(const id of cut){const e=nodes.get(id);if(e)e.node.visible=false;}
        renderer.setClearColor(doc?doc.world.sky:0x15171a,1);renderer.clear();gizmoHelper.visible=!playing&&!!gizmo.object&&!(gizmo.object.userData&&gizmo.object.userData.id===looking.camera);grid.visible=!playing;renderer.render(scene,shotCam);for(const id of cut){const e=nodes.get(id);if(e)e.node.visible=!e.o.hidden;}renderer.setClearColor(0x15171a,1);}
      else{const cut=hiddenAt([eye.position.x,eye.position.y,eye.position.z]);for(const id of cut){const e=nodes.get(id);if(e)e.node.visible=false;}
        renderer.setClearColor(doc?doc.world.sky:0x15171a,1);renderer.clear();gizmoHelper.visible=!!gizmo.object;grid.visible=true;renderer.render(scene,eye);for(const id of cut){const e=nodes.get(id);if(e)e.node.visible=!e.o.hidden;}}
      if(flashing)dirty=true;if(cb.onFrame)cb.onFrame();}
    let raf=0,alive=true,playing=false,bench=null;
    function loop(){raf=0;if(!alive)return;if(bench){bench.step();}if(dirty||bench)draw();if(dirty||bench||playing)raf=requestAnimationFrame(loop);}
    function invalidate(){dirty=true;if(!raf&&alive)raf=requestAnimationFrame(loop);}
    const ro=new ResizeObserver(resize);ro.observe(host);resize();
    // ---- 给页面用的 ----
    function setSelection(ids){sel=new Set(ids||[]);restyle();attach();invalidate();}
    function setMode(m){mode=m;attach();invalidate();}
    function setTime(t){time=t;applyTime();attach();invalidate();}
    // 从镜头看出去：state 是 cameraAt 的结果（或镜头本身）；null 回到编辑视角
    function look(state){looking=state||null;if(looking)configShotCam(looking);orbit.enabled=!looking&&!gizmo.dragging;applyTime();attach();invalidate();}
    function setAspect(a){if(a>0&&Math.abs(a-aspect)>1e-6){aspect=a;for(const e of nodes.values())if(e.kind==='cam')e.sig=null;if(doc)setDoc(doc);}}
    function setPlaying(p){playing=!!p;attach();invalidate();}
    // 编辑视角眼下的样子，用来「加镜头」「把镜头挪到这里」
    function eyeState(){if(looking){const s={pos:[shotCam.position.x,shotCam.position.y,shotCam.position.z].map(r3),lens:looking.lens};if(looking.look_at)s.look_at=looking.look_at.slice();else s.rot=(looking.rot||[90,0,0]).slice();return s;}
      const lens=36/aspect/2/Math.tan(eye.fov*D/2);return {pos:[eye.position.x,eye.position.y,eye.position.z].map(r3),look_at:[orbit.target.x,orbit.target.y,orbit.target.z].map(r3),lens:Math.round(Math.min(1200,Math.max(4,lens)))};}
    function target(){return [orbit.target.x,orbit.target.y,0].map(r3);}
    function setView(which){const t=orbit.target;const dist=Math.max(4,eye.position.distanceTo(t));
      const dir={top:[0,-0.0001,1],front:[0,-1,0],side:[1,0,0],persp:[0.55,-0.7,0.45]}[which]||[0.55,-0.7,0.45];
      eye.position.set(t.x+dir[0]*dist,t.y+dir[1]*dist,t.z+dir[2]*dist);eye.up.set(0,0,1);orbit.update();invalidate();}
    function frame(ids){const box=new T.Box3();for(const id of ids||[]){const e=nodes.get(id);if(e)box.expandByObject(e.node);}
      if(box.isEmpty()){for(const e of nodes.values())if(e.kind==='obj'&&e.node.parent===world)box.expandByObject(e.node);}if(box.isEmpty())box.set(new T.Vector3(-2,-2,0),new T.Vector3(2,2,2));
      const c=box.getCenter(new T.Vector3()),r=Math.max(0.5,box.getSize(new T.Vector3()).length()/2);const dir=eye.position.clone().sub(orbit.target).normalize();
      orbit.target.copy(c);eye.position.copy(c.clone().add(dir.multiplyScalar(r/Math.tan(eye.fov*D/2)*1.1)));orbit.update();invalidate();}
    function flash(ids,ms){const until=performance.now()+(ms||1200);for(const id of ids)if(nodes.has(id)){flashUntil.set(id,until);restyleOne(id);}invalidate();}
    // 量帧数：连着转视角 ms 毫秒，看一秒能画几帧（自查用）
    function measure(ms){return new Promise(resolve=>{const t0=performance.now();const f0=frames;const a0=Math.atan2(eye.position.y-orbit.target.y,eye.position.x-orbit.target.x);const rad=Math.hypot(eye.position.x-orbit.target.x,eye.position.y-orbit.target.y);
      bench={step(){const t=performance.now()-t0;const a=a0+t/1000;eye.position.x=orbit.target.x+Math.cos(a)*rad;eye.position.y=orbit.target.y+Math.sin(a)*rad;eye.lookAt(orbit.target);
        if(t>=ms){bench=null;orbit.update();resolve({fps:Math.round((frames-f0)/(t/1000)*10)/10,frames:frames-f0,ms:Math.round(t)});}}};invalidate();});}
    function info(){const gl=renderer.getContext();let gpu='';try{const ext=gl.getExtension('WEBGL_debug_renderer_info');gpu=ext?gl.getParameter(ext.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER);}catch{}
      return {gpu,calls:renderer.info.render.calls,triangles:renderer.info.render.triangles,nodes:nodes.size,size:[W,Hh]};}
    function nodeScreen(id,dz){const e=nodes.get(id);if(!e)return null;const v=e.node.getWorldPosition(new T.Vector3());v.z+=dz||0;v.project(looking?shotCam:eye);const vp=viewport();return {x:vp.x+(v.x+1)/2*vp.w,y:vp.y+(1-v.y)/2*vp.h,front:v.z<1};}
    function clearModels(){for(const m of models.values())m.geo?.dispose();models.clear();}
    function dispose2(){clearModels();alive=false;if(raf)cancelAnimationFrame(raf);ro.disconnect();gizmo.dispose();orbit.dispose();renderer.dispose();canvas.remove();}
    function gizmoInfo(){const o=gizmo.object;return o?{joint:o.userData.joint||null,id:o===pivot?'pivot':(o.userData.id||null),mode:gizmo.mode}:null;}
    function dropAt(cx,cy){const v=ndcOf(cx,cy);if(Math.abs(v.x)>1||Math.abs(v.y)>1)return null;const h=topAt(cx,cy);if(h)return {pos:[h.point.x,h.point.y,Math.max(0,h.point.z)].map(r3),id:h.id};
      ray.setFromCamera(v,looking?shotCam:eye);const q=new T.Vector3();if(!ray.ray.intersectPlane(new T.Plane(new T.Vector3(0,0,1),0),q))return null;return {pos:[q.x,q.y,0].map(r3),id:null};}
    function modelInfo(file,up){return models.get(modelKey({file,up}))||null;}
    return {clearModels,dropAt,modelInfo,gizmoInfo,setShadows,setJointEdit,setSnap,groundAll,setDoc,setSelection,setMode,setTime,look,setAspect,setPlaying,eyeState,target,setView,frame,flash,measure,info,nodeScreen,resize,invalidate,dispose:dispose2,canvas,
      get looking(){return looking;},get mode(){return mode;},get dragging(){return gizmo.dragging;}};
  }
  root.PrevisView={create};
})(window);
