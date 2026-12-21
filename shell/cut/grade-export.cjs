'use strict';
// 调色（grade.js）在导出时的滤镜：颜色部分烘成 .cube 交给 lut3d（调色参数打了关键帧就按时刻烘几张，用 enable 分段换），
// 锐化用 3×3 卷积，暗角算一帧系数图再乘上去，颗粒用 noise。预览照 grade.js 的 applyImage 算同一套。
const fs=require('node:fs');
const G=require('./grade.js');
const M=require('./model.js');
const inside=require('../inside.cjs');
const fx=(v,d=6)=>{const s=Number(v).toFixed(d);return s.includes('.')?s.replace(/0+$/,'').replace(/\.$/,''):s;};
const MAX_STEPS=48;   // 一层在这一段里最多换几张表

// 时间线里用到的 .cube 读好、查好（导出和取图开始前调一次）。读不了就拒绝，说是哪一份
function loadLuts(folder,doc){const out=new Map();
  for(const t of doc.tracks||[])for(const c of t.clips||[]){const rel=c&&c.lut;if(!rel||out.has(rel))continue;
    const hit=inside.parts(rel)?inside.stat(folder,rel):null;if(!hit||!hit.st.isFile())throw Error('调色用的 LUT 文件 '+rel+' 不在项目里或不存在，没有开始。');
    if(hit.st.size>32e6)throw Error('LUT 文件 '+rel+' 太大（超过 32 MB），没有开始。');
    try{out.set(rel,G.parseCube(fs.readFileSync(hit.abs,'utf8')));}catch(e){throw Error('LUT 文件 '+rel+' 读不出来：'+e.message);}}
  return out;}

const sig=p=>G.KEYS.map(k=>fx(p[k],3)).join(',');
// 这一层（w×h 像素，第 a 到 b 格，这一段从第 F0 格起）的调色滤镜。files 收要写进临时文件夹的表
function chain(c,o){const {w,h,a,b,F0,fr,tag,files,luts}=o;const D=fr.den/fr.num;const parts=[];
  const cube=c.lut?luts&&luts.get(c.lut):null;if(c.lut&&!cube)throw Error('LUT 文件 '+c.lut+' 没读到，导不了。');
  if(G.colorActive(c)){
    if(!G.dynamic(c)){const p=G.paramsAt(c,a*D,M.interp);const name='gr'+tag+'.cube';files.set(name,G.cubeText(G.lut(p,33,cube)));parts.push(`lut3d=file=${name}:interp=trilinear`);}
    else{const nf=b-a+1,stride=Math.max(1,Math.ceil(nf/MAX_STEPS));const segs=[];
      for(let i=0;i<nf;i+=stride){const mid=Math.min(b,a+i+Math.floor(stride/2));const p=G.paramsAt(c,mid*D,M.interp);const s=sig(p);
        const last=segs[segs.length-1];if(last&&last.s===s){last.to=Math.min(b,a+i+stride-1);continue;}segs.push({s,p,from:a+i,to:Math.min(b,a+i+stride-1)});}
      segs.forEach((g,i)=>{const name='gr'+tag+'_'+i+'.cube';files.set(name,G.cubeText(G.lut(g.p,17,cube)));
        const en=segs.length>1?`:enable='between(t,${fx((g.from-F0-0.5)*D)},${fx((g.to-F0+0.5)*D)})'`:'';parts.push(`lut3d=file=${name}:interp=trilinear${en}`);});}}
  if(c.sharpen>0){const K=Math.round(100*G.sharpenAmount(c.sharpen)),m=`0 ${-K} 0 ${-K} ${100+4*K} ${-K} 0 ${-K} 0`;
    parts.push(`convolution=0m='${m}':1m='${m}':2m='${m}':3m='0 0 0 0 1 0 0 0 0':0rdiv=0.01:1rdiv=0.01:2rdiv=0.01:3rdiv=1`);}
  if(c.vignette){const v=c.vignette,t=`vg${tag}_`;
    const r=`min(1,hypot((X+0.5)/${w}*2-1,(Y+0.5)/${h}*2-1)/sqrt(2))`,s=`(${r})*(${r})`,W=`(${s})*(${s})*(3-2*(${s}))`;
    const lum=v>0?`255*(1-${fx(v,6)}*${W})`:`255*(${fx(-v,6)}*${W})`;
    // 系数图按这一段的帧率出、合完再标回这一段的时间单位：不然 blend 的输出换成两边的公倍数（1/150），图片加了推拉以后 loop、setpts=N 算出的时刻全错，
    // 第二帧起整段是黑的（「悬疑」「复古录像」两套特效模板导出整段黑）
    parts.push(`null[${t}a];color=c=black:s=${w}x${h}:r=${fr.num}/${fr.den},trim=end_frame=1,format=gray,geq=lum='${lum}',format=gbrap[${t}m];[${t}a][${t}m]`+
      (v>0?'blend=all_mode=multiply':'blend=c0_mode=screen:c1_mode=screen:c2_mode=screen:c3_mode=multiply')+`,settb=${fr.den}/${fr.num}`);}
  if(c.grain>0){const S=Math.max(1,Math.round(G.grainAmp(c.grain)*255));parts.push(`noise=c0s=${S}:c1s=${S}:c2s=${S}:allf=t+u`);}
  return parts;}
// 调节片段：把它下面已经合好的画面（cur）分一份出来调色，在它那几格上盖回去
function adjust(L,F0,F1,cur,out,o){const {W,H,fr,files,luts}=o;const D=fr.den/fr.num;const a=Math.max(L.a,F0),b=Math.min(L.b,F1-1),t=`ad${L.z}f${F0}_`;
  const parts=chain(L.clip,{w:W,h:H,a,b,F0,fr,tag:'a'+L.z+'f'+F0,files,luts});
  if(!parts.length)return [`[${cur}]null[${out}]`];
  return [`[${cur}]split=2[${t}x][${t}y]`,`[${t}y]format=gbrap,${parts.join(',')},format=gbrp[${t}z]`,
    `[${t}x][${t}z]overlay=x=0:y=0:format=gbrp:enable='between(t,${fx((a-F0-0.5)*D)},${fx((b-F0+0.5)*D)})'[${out}]`];}
module.exports={loadLuts,chain,adjust,MAX_STEPS};
