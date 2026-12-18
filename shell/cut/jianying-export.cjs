// 时间线导出成剪映草稿以后的对照（写草稿的是插件 plugins/draftout，这里只读不写）。
// 用软件自己读剪映草稿的 jianying.cjs 把导出的草稿读回来，和原来的时间线（model.js 整理过的）逐项比：
// 轨道、片段数、每段起止、入点、变速、音量、淡入淡出、位置大小转角不透明度镜像、文字内容和样子。
// 读草稿的功能不读关键帧，所以打了关键帧（或渐显渐隐、带曲线的淡入淡出烘成关键帧）的那几样，按草稿里的关键帧
// 逐帧算出值，和 model.js 的 valueAt、alphaAt、gainAt 比。
// 用法：node shell/cut/jianying-export.cjs <时间线.json> <草稿文件夹> [--json]
'use strict';
const fs=require('node:fs');const path=require('node:path');
const M=require('./model.js');const J=require('./jianying.cjs');
const US=1e6;
const KF={KFTypePositionX:'x',KFTypePositionY:'y',KFTypeScaleX:'scale',KFTypeRotation:'rotation',KFTypeAlpha:'alpha',KFTypeVolume:'volume'};
const TOL={x:0.002,y:0.002,scale:0.002,rotation:0.2,alpha:0.006,volume:0.35};
const plainFade=c=>(!c.fade_in_curve||c.fade_in_curve==='linear')&&(!c.fade_out_curve||c.fade_out_curve==='linear')&&!c.fade_in_from&&!c.fade_out_to&&!c.fade_in_part&&(c.fade_out_part==null||c.fade_out_part===1)
  &&(c.fade_in||0)<=c.duration+1e-6&&(c.fade_out||0)<=c.duration+1e-6&&(c.fade_in||0)+(c.fade_out||0)<=c.duration+1e-6;
const db=v=>20*Math.log10(Math.max(v,1e-3));
// 音量低于 0.01（-40 dB）的两边都当不出声，不比分贝：淡入从零起步时头一帧里差几分贝听不出
// 和导出一样排轨道：主轨、别的画面轨、声音轨、文字轨
function ordered(doc){const v=doc.tracks.filter(t=>t.kind==='video');return [...v.filter(t=>t.main),...v.filter(t=>!t.main),...doc.tracks.filter(t=>t.kind==='audio'),...doc.tracks.filter(t=>t.kind==='text')];}
function sameMedia(orig,back,c,doc){
  if(c.solid)return /^image\/纯色_/.test(back);
  const kind=(doc.media[orig]&&doc.media[orig].kind)||'';
  if(c.freeze&&kind!=='image'&&!/\.(png|jpe?g|webp|bmp|gif|tiff?|heic)$/i.test(orig))return /_定格_/.test(back);
  if(c.reverse)return /_倒放_/.test(back)||path.basename(back)===path.basename(orig);
  const a=path.basename(orig),b=path.basename(back);if(a===b)return true;
  const ext=path.extname(a);return b.endsWith(ext)&&b.slice(0,-ext.length).replace(/_\d+$/,'')===a.slice(0,-ext.length);}
// 草稿片段里的关键帧 → 片段里第 u 秒的值（直线）
function kfAt(list,u){if(u<=list[0][0])return list[0][1];const last=list[list.length-1];if(u>=last[0])return last[1];let i=1;while(list[i][0]<u)i++;const a=list[i-1],b=list[i];return b[0]-a[0]>1e-9?a[1]+(b[1]-a[1])*(u-a[0])/(b[0]-a[0]):b[1];}
function compare(timeline,draftDir){
  const doc=M.normalize(timeline).doc;
  const draft=JSON.parse(fs.readFileSync(path.join(draftDir,'draft_content.json'),'utf8'));
  const root=path.resolve(draftDir);
  const back=J.convert(draft,root,abs=>{const r=path.relative(root,abs);return r.startsWith('..')||path.isAbsolute(r)?null:r.split(path.sep).join('/');},'对照');
  const want=ordered(doc),got=back.doc.tracks,fps=doc.canvas.fps;
  const out={tracks:{want:want.length,got:got.length},clips:{want:0,got:0},fields:0,diffs:[],keys:{checked:0,samples:0,worst:{}},notes:[],skipped:back.skipped,outside:back.outside};
  const diff=(where,what,a,b)=>out.diffs.push({where,what,want:a,got:b});
  const near=(a,b,tol)=>Math.abs((a||0)-(b||0))<=tol;
  // 草稿里同一位置的片段（关键帧要看原始 JSON）
  const rawTracks=draft.tracks||[];
  const mats=new Map();for(const arr of Object.values(draft.materials||{}))if(Array.isArray(arr))for(const m of arr)if(m&&m.id)mats.set(m.id,m);
  for(let ti=0;ti<Math.max(want.length,got.length);ti++){
    const w=want[ti],g=got[ti],raw=rawTracks[ti];const tw=w?(w.name||w.kind):'?';
    if(!w||!g){diff('第 '+(ti+1)+' 条轨','轨道',w?w.kind:'没有',g?g.kind:'没有');continue;}
    if(w.kind!==g.kind)diff(tw,'轨道种类',w.kind,g.kind);
    if((w.name||'')!==(g.name||''))diff(tw,'轨道名',w.name,g.name);
    if(!!w.main!==!!g.main)diff(tw,'主轨',!!w.main,!!g.main);
    out.clips.want+=w.clips.length;out.clips.got+=g.clips.length;
    if(w.clips.length!==g.clips.length){diff(tw,'片段数',w.clips.length,g.clips.length);continue;}
    w.clips.forEach((c,ci)=>{
      const b=g.clips[ci],rs=raw&&raw.segments[ci];const at=tw+' 第 '+(ci+1)+' 段（'+c.start.toFixed(3)+' 秒）';
      const cmp=(what,a,bv,tol)=>{out.fields++;if(tol==null?a!==bv:!near(a,bv,tol))diff(at,what,a,bv);};
      cmp('开始',c.start,b.start,1e-6);cmp('长度',c.duration,b.duration,1e-6);cmp('隐藏',!!(c.hidden||w.hidden),!!b.hidden);
      const keyed=new Set(Object.keys(c.keys||{}));
      if(w.kind!=='text'){
        cmp('素材',true,sameMedia(c.media,b.media||'',c,doc));
        const photo=c.solid||c.freeze||(doc.media[c.media]&&doc.media[c.media].kind==='image');
        // 倒放：草稿里正着放倒放副本，入点是副本里的秒数（副本管素材 from 起 len 秒，倒过来）
        const rv=c.reverse&&((doc.media[c.media]||{}).reversed||[]).find(r=>r.from<=c.in+0.002&&r.from+r.len>=c.in+c.duration*c.speed-0.002);
        const wantIn=rv&&/_倒放_/.test(b.media||'')?Math.max(0,rv.from+rv.len-(c.in+c.duration*c.speed)):c.in;
        if(photo){cmp('定格',true,!!b.freeze);}else{cmp('入点',wantIn,b.in,1e-6);cmp('变速',c.speed,b.speed,1e-9);}
        const baked=keyed.has('volume')||!plainFade(c);
        if(!photo&&!baked){cmp('音量',c.volume,b.volume,1e-6);cmp('淡入',c.fade_in||0,b.fade_in||0,1e-6);cmp('淡出',c.fade_out||0,b.fade_out||0,1e-6);}
      }
      if(w.kind!=='audio'){
        for(const p of ['x','y','scale','rotation'])if(!keyed.has(p))cmp(p,c[p],b[p],1e-9);
        if(!keyed.has('opacity')&&!c.alpha_in&&!c.alpha_out)cmp('不透明度',c.opacity,b.opacity,1e-6);
        if(w.kind==='video'){cmp('左右镜像',!!c.flip_h,!!b.flip_h);cmp('上下翻转',!!c.flip_v,!!b.flip_v);}
      }
      if(w.kind==='text'){
        for(const p of ['text','color','bold','italic','align','stroke_color'])cmp(p,c[p],b[p]);
        cmp('size',c.size,b.size,1e-9);cmp('stroke_width',c.stroke_width,b.stroke_width,1e-6);cmp('shadow',c.shadow,b.shadow,1e-6);cmp('line_width',c.line_width,b.line_width,1e-9);
        cmp('bg_alpha',c.bg_alpha,b.bg_alpha,1e-6);if(c.bg_alpha>0)cmp('bg_color',c.bg_color,b.bg_color);
        if(c.font){out.fields++;if(c.font!==b.font)out.notes.push(at+'：字体 '+c.font+' 没带过去（导出时也说了）');}
      }
      // 关键帧：草稿里的直线关键帧逐帧算，和 model.js 比
      if(!rs)return;
      const src=rs.source_timerange,mat=mats.get(rs.material_id)||{};
      const photo=!src||mat.type==='photo';
      for(const kl of rs.common_keyframes||[]){
        const prop=KF[kl.property_type];if(!prop){diff(at,'认不出的关键帧',kl.property_type,'');continue;}
        const list=(kl.keyframe_list||[]).map(k=>[photo?k.time_offset/US:(k.time_offset-src.start)/US/(rs.speed||1),k.values[0]]).sort((x,y)=>x[0]-y[0]);
        if(!list.length)continue;out.keys.checked++;
        let worst=0;
        for(let u=0;u<=c.duration+1e-9;u+=1/fps){
          const t=c.start+Math.min(u,c.duration-1e-6);const v=kfAt(list,t-c.start);
          const e=prop==='alpha'?M.alphaAt(c,t):prop==='volume'?M.gainAt(c,t):M.valueAt(c,prop,t);
          const err=prop==='volume'?(v<0.01&&e<0.01?0:Math.abs(db(v)-db(e))):Math.abs(v-e);worst=Math.max(worst,err);out.keys.samples++;
          if(err>TOL[prop]){diff(at,'关键帧 '+prop+' 在片段第 '+u.toFixed(3)+' 秒',+e.toFixed(6),+v.toFixed(6));break;}}
        out.keys.worst[prop]=Math.max(out.keys.worst[prop]||0,worst);
      }
      const need=['x','y','scale','rotation'].filter(p=>keyed.has(p)).map(p=>p);
      if(w.kind!=='audio'&&(keyed.has('opacity')||c.alpha_in||c.alpha_out))need.push('alpha');
      if(w.kind!=='text'&&!(c.solid||c.freeze||(doc.media[c.media]&&doc.media[c.media].kind==='image'))&&(keyed.has('volume')||!plainFade(c)))need.push('volume');
      const have=new Set((rs.common_keyframes||[]).map(k=>KF[k.property_type]));
      for(const p of need)if(!have.has(p)){
        // 关键帧烘出来是一条平线时导出写成静态值，这时用读回来的静态值比
        const v=p==='alpha'?b.opacity:p==='volume'?b.volume:b[p];
        const e=p==='alpha'?M.alphaAt(c,c.start):p==='volume'?M.gainAt(c,c.start):M.valueAt(c,p,c.start);
        out.fields++;if(Math.abs(v-e)>TOL[p])diff(at,'少了 '+p+' 的关键帧',e,v);}
    });
  }
  return out;
}
function report(name,r){
  const l=[];
  l.push(name+'：轨道 '+r.tracks.want+' 对 '+r.tracks.got+'，片段 '+r.clips.want+' 对 '+r.clips.got+'，比了 '+r.fields+' 项，关键帧 '+r.keys.checked+' 条（逐帧 '+r.keys.samples+' 个点）。');
  const worst=Object.entries(r.keys.worst).map(([k,v])=>k+' '+(k==='volume'?v.toFixed(3)+' dB':v.toFixed(5))).join('、');if(worst)l.push('关键帧和软件里的最大差：'+worst+'。');
  l.push(r.diffs.length?'对不上 '+r.diffs.length+' 处：':'全部对得上。');
  for(const d of r.diffs.slice(0,40))l.push('- '+d.where+'：'+d.what+'，时间线 '+JSON.stringify(d.want)+'，草稿读回来 '+JSON.stringify(d.got));
  if(r.notes.length)l.push(...r.notes.slice(0,10).map(s=>'- '+s));
  if(r.skipped.length)l.push('读草稿时照实跳过的（读草稿的功能本来就不读这些）：'+r.skipped.map(s=>s.what+' '+s.count).join('、')+'。');
  if(r.outside.length)l.push('读回来时素材不在草稿文件夹里的：'+r.outside.slice(0,5).join('、'));
  return l.join('\n');
}
module.exports={compare,report};
if(require.main===module){
  const [file,dir]=process.argv.slice(2).filter(a=>!a.startsWith('--'));
  if(!file||!dir){console.error('用法：node shell/cut/jianying-export.cjs <时间线.json> <草稿文件夹> [--json]');process.exit(2);}
  const r=compare(JSON.parse(fs.readFileSync(file,'utf8').replace(/^﻿/,'')),dir);
  console.log(process.argv.includes('--json')?JSON.stringify(r,null,1):report(path.basename(file,'.json'),r));
  process.exit(r.diffs.length?1:0);
}
