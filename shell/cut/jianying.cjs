// 剪映草稿（明文的 draft_content.json）读成时间线文档。只读不写；认得的部分：画面、图片、音频、文字片段，入点、变速、音量、淡入淡出、位置缩放旋转不透明度镜像、画布大小和帧率。
// 认不得的（特效、滤镜、转场、动画、贴纸、关键帧）不硬猜，记在 skipped 里让页面照实说「这些没带过来」。
// 素材路径：剪映写的是绝对路径或「##_draftpath_placeholder_…##/相对路径」。toRel(绝对路径) 由调用的一方给，在项目文件夹里就回相对路径，不在回 null。
const path=require('node:path');
const M=require('./model.js');
const US=1e6;
const PLACEHOLDER='##_draftpath_placeholder_';
const list=v=>Array.isArray(v)?v:[];
const n=(v,d)=>typeof v==='number'&&Number.isFinite(v)?v:d;
function rgb(c,d){if(!Array.isArray(c)||c.length<3)return d;return '#'+c.slice(0,3).map(x=>Math.round(Math.min(1,Math.max(0,n(x,0)))*255).toString(16).padStart(2,'0')).join('');}
function hexIn(v,d){return typeof v==='string'&&/^#[0-9a-fA-F]{6}$/.test(v)?v.toLowerCase():d;}
function where(draftDir,p){
  if(typeof p!=='string'||!p)return '';
  if(p.startsWith(PLACEHOLDER)&&p.split('##').length>=3)return path.join(draftDir,p.split('##').slice(2).join('##').replace(/^[\\/]+/,''));
  return path.isAbsolute(p)?p:path.join(draftDir,p);
}
// 文字片段的样子：新版剪映 content 是一段 JSON（text + styles），旧版是 <font ...>[字]</font>
function textOf(mat){
  const out={text:'',size:8,color:'#ffffff',bold:false,italic:false,stroke_color:'#000000',stroke_width:0,shadow:0,font:''};
  const c=mat&&mat.content;
  if(typeof c==='string'&&c.trim().startsWith('{')){
    try{const j=JSON.parse(c);out.text=typeof j.text==='string'?j.text:'';const s=list(j.styles)[0];
      if(s){out.size=n(s.size,8);out.bold=s.bold===true;out.italic=s.italic===true;
        out.color=rgb(s.fill&&s.fill.content&&s.fill.content.solid&&s.fill.content.solid.color,'#ffffff');
        const st=list(s.strokes)[0];if(st){out.stroke_color=rgb(st.content&&st.content.solid&&st.content.solid.color,'#000000');out.stroke_width=Math.min(1,n(st.width,0)/0.2);}
        const sh=list(s.shadows)[0];if(sh)out.shadow=Math.min(1,n(sh.alpha,0.5));
        if(s.font&&typeof s.font.path==='string'){const b=path.basename(s.font.path.replace(/\\/g,'/'));if(/\.(ttf|otf|ttc)$/i.test(b))out.font=b.replace(/\.(ttf|otf|ttc)$/i,'');}}}
    catch{out.text='';}
  }else if(typeof c==='string'){const m=/\[([\s\S]*)\]/.exec(c);out.text=m?m[1]:c.replace(/<[^>]*>/g,'');
    const sz=/<size=([\d.]+)>/.exec(c);if(sz)out.size=Number(sz[1]);const col=/<color=\(([\d.]+),\s*([\d.]+),\s*([\d.]+)/.exec(c);if(col)out.color=rgb([+col[1],+col[2],+col[3]],'#ffffff');}
  if(mat){if(typeof mat.text_size==='number'&&!out.size)out.size=mat.text_size;
    if(typeof mat.border_width==='number'&&mat.border_width>0&&!out.stroke_width){out.stroke_width=Math.min(1,mat.border_width/0.2);out.stroke_color=hexIn(mat.border_color,out.stroke_color);}}
  return out;
}
// draft：解析好的 draft_content.json；draftDir：草稿文件夹的绝对路径；toRel：绝对路径 → 项目里的相对路径或 null
function convert(draft,draftDir,toRel,name){
  if(!draft||typeof draft!=='object'||Array.isArray(draft))throw Error('不是剪映草稿的格式。');
  const mats=draft.materials&&typeof draft.materials==='object'?draft.materials:{};
  const byId=new Map();for(const [kind,arr] of Object.entries(mats))for(const m of list(arr))if(m&&typeof m.id==='string')byId.set(m.id,{kind,m});
  const cv=draft.canvas_config||{};
  const doc={name:name||'时间线',canvas:{width:n(cv.width,1920),height:n(cv.height,1080),fps:n(draft.fps,30)},tracks:[],media:{}};
  const outside=new Set(),skipped=new Map();const skip=w=>skipped.set(w,(skipped.get(w)||0)+1);
  const mediaOf=m=>{const abs=where(draftDir,m.path||m.media_path);if(!abs)return null;const rel=toRel(abs);if(!rel){const p=abs.replace(/\\/g,'/');outside.add(p);return p;}return rel;};
  const tracks=list(draft.tracks).filter(t=>t&&typeof t==='object');
  let firstVideo=true;
  for(const t of tracks){
    const kind=t.type==='video'?'video':t.type==='audio'?'audio':t.type==='text'?'text':null;
    if(!kind){if(list(t.segments).length)skip({effect:'特效',filter:'滤镜',sticker:'贴纸',adjust:'调节'}[t.type]||'认不出的轨道');continue;}
    const track={kind,name:typeof t.name==='string'?t.name:'',muted:false,hidden:false,locked:false,clips:[]};
    if(kind==='video'&&firstVideo){track.main=true;firstVideo=false;}
    for(const s of list(t.segments)){
      if(!s||typeof s!=='object')continue;const tr=s.target_timerange||{},sr=s.source_timerange||{};
      const ref=byId.get(s.material_id);if(!ref){skip('找不到素材的片段');continue;}
      const clip={start:n(tr.start,0)/US,duration:n(tr.duration,0)/US};
      if(s.visible===false)clip.hidden=true;
      const refs=list(s.extra_material_refs).map(id=>byId.get(id)).filter(Boolean);
      for(const r of refs){if(['transitions','video_effects','effects','material_animations','filters','masks','beats'].includes(r.kind))skip({transitions:'转场',video_effects:'特效',effects:'特效',material_animations:'动画',filters:'滤镜',masks:'蒙版',beats:'踩点'}[r.kind]);}
      if(list(s.common_keyframes).length)skip('关键帧');
      if(s.reverse===true)skip('倒放');   // 剪映里倒放的片段：这里照正着放读进来，打开时照实说
      const cl=s.clip&&typeof s.clip==='object'?s.clip:null;
      const tf=cl?{x:n(cl.transform&&cl.transform.x,0),y:n(cl.transform&&cl.transform.y,0),scale:n(cl.scale&&cl.scale.x,1),rotation:n(cl.rotation,0),opacity:n(cl.alpha,1),
        flip_h:!!(cl.flip&&cl.flip.horizontal),flip_v:!!(cl.flip&&cl.flip.vertical)}:{};
      if(kind==='text'){
        if(ref.kind!=='texts'){skip('认不出的文字');continue;}
        const st=textOf(ref.m);
        Object.assign(clip,st,{x:tf.x||0,y:cl?tf.y:-0.8,scale:tf.scale||1,rotation:tf.rotation||0,opacity:tf.opacity==null?1:tf.opacity,
          align:['left','center','right'][n(ref.m.alignment,1)]||'center',line_width:n(ref.m.line_max_width,0.82),
          bg_color:hexIn(ref.m.background_color,'#000000'),bg_alpha:typeof ref.m.background_color==='string'&&ref.m.background_color?n(ref.m.background_alpha,1):0});
        track.clips.push(clip);continue;
      }
      const m=ref.m;const media=mediaOf(m);if(!media){skip('没有路径的素材');continue;}
      const speed=n(s.speed,1)||1;
      Object.assign(clip,{media,in:n(sr.start,0)/US,speed,volume:n(s.volume,1)});
      if(m.type==='photo'){clip.in=0;clip.freeze=true;}
      for(const r of refs)if(r.kind==='audio_fades'){clip.fade_in=n(r.m.fade_in_duration,0)/US;clip.fade_out=n(r.m.fade_out_duration,0)/US;}
      if(kind==='video')Object.assign(clip,tf);
      // 视频素材放在音频轨上（剪映里提取的声音）照样当音频片段
      track.clips.push(clip);
      if(!doc.media[media])doc.media[media]={kind:m.type==='photo'?'image':ref.kind==='audios'?'audio':'video',width:n(m.width,0),height:n(m.height,0),duration:n(m.duration,0)/US,has_audio:true};
    }
    doc.tracks.push(track);
  }
  const r=M.normalize(doc);
  return {doc:r.doc,outside:[...outside],skipped:[...skipped].map(([what,count])=>({what,count})),dropped:r.dropped.length};
}
module.exports={convert,textOf,where,PLACEHOLDER};
