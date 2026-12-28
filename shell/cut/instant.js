// 删片段、拖完松手：在页面里当场算好。规则和后台那一份（plugins/cut/ops.py 的 remove_selection、move_clips、put_copy）逐步对应，
// 一样的时间线、一样的动作，两边算出来必须一字不差；改那边的规则要一起改这里。
// 稍有拿不准（片段找不到、轨锁着、时间超范围、可能剪掉口播）就回 null，照旧去问后台：要说的话、要用户确认的都由它来。
(function(root){'use strict';
  const EPS=1e-6,LONGEST=1e6;
  // 和 Python 的 round(v,6) 一样：按这个数在内存里的准确值取舍；正好在中间的取偶数
  const r6=v=>{const half=v*128;if(!Number.isInteger(half)||Number.isInteger(v*64))return Number(v.toFixed(6));
    const n=v*1e6,low=Math.floor(n);return (n-low===0.5?(low%2?low+1:low):Math.round(n))/1e6;};
  const VOICE=/口播|旁白|配音|人声|解说|讲解|主讲|对白|voice|\bvo\b|narrat|speech|dialog|口述|采访|台词|原声|原音|录音|降噪/i;
  const at=(c,start)=>c.start===start?c:Object.assign({},c,{start});
  const fits=(t,start,end)=>t.clips.every(c=>c.start+c.duration<=start+EPS||end<=c.start+EPS);
  // 轨道另起一层来改：片段不动原来那份，换时间就换一份新的
  const fresh=tracks=>tracks.map(t=>Object.assign({},t,{clips:t.clips.slice()}));
  const sound=doc=>Array.isArray(doc.tracks)&&doc.tracks.every(t=>t&&Array.isArray(t.clips)&&t.clips.every(c=>c&&typeof c.id==='string'&&Number.isFinite(c.start)&&Number.isFinite(c.duration)));
  const chosen=(tracks,ids)=>{   // 按 ids 的次序找出每一段和它在的轨；缺一段、锁着、编号写重都回 null
    if(!Array.isArray(ids)||!ids.length||new Set(ids).size!==ids.length)return null;
    const want=new Set(ids),got=new Map();for(const t of tracks)for(const c of t.clips)if(want.has(c.id)&&!got.has(c.id))got.set(c.id,[t,c]);
    const out=ids.map(i=>got.get(i));return out.every(x=>x&&!x[0].locked)?out:null;};
  const place=(t,c)=>{t.clips.push(c);t.clips.sort((a,b)=>a.start-b.start);};
  // 优先放回原轨；放不下找同类的空处，再不行新开一条。空处只找隐藏、静音和原轨一样的，新开的也照原轨：藏起来、关了声音的不会自己冒出来
  function put(tracks,kind,source,clip){
    const same=tracks.filter(t=>t.kind===kind),target=same.find(t=>t.id===source),end=clip.start+clip.duration,off=k=>!!(target&&target[k]);
    if(!(clip.start>=0&&clip.start<end&&end<=LONGEST))return null;
    for(const t of same.slice().sort((a,b)=>(a!==target)-(b!==target))){
      if(t.locked||(t.main&&t!==target)||(t!==target&&(!!t.hidden!==off('hidden')||!!t.muted!==off('muted'))))continue;
      if(fits(t,clip.start,end)){place(t,clip);return t;}}
    let n=1;while(tracks.some(t=>t.id===kind[0]+n))n++;
    const lane={id:kind[0]+n,kind,name:'',muted:off('muted'),hidden:off('hidden'),locked:false,clips:[clip]};if(kind==='video'&&!same.length)lane.main=true;
    let where=kind==='video'?0:tracks.length;tracks.forEach((t,i)=>{if(t.kind===kind)where=i+1;});
    tracks.splice(kind==='text'?tracks.length:where,0,lane);return lane;}
  // 主轨每一段的 [起, 止, 挪了多少（null 是删了）]，按先后排好，二分找盖住某一刻的那一段
  function shifts(spans){let sorted=true;for(let i=1;i<spans.length;i++)if(spans[i][0]<spans[i-1][0]||spans[i-1][1]>spans[i][0]+EPS)sorted=false;
    if(!sorted)return null;
    return t=>{let lo=0,hi=spans.length-1,hit=-1;while(lo<=hi){const m=(lo+hi)>>1;if(spans[m][0]-EPS<=t){hit=m;lo=m+1;}else hi=m-1;}
      // 两段的接缝正好落在误差里时，前一段也可能算数：和后台一样，先到的先用
      for(const i of [hit-1,hit])if(i>=0&&spans[i][0]-EPS<=t&&t<spans[i][1]-EPS)return spans[i][2];
      return 0;};}
  function settle(t,displaced){   // 挪过以后按先后排，压着前一段的先拿出来
    const keep=[];for(const c of t.clips.slice().sort((a,b)=>a.start-b.start)){const last=keep[keep.length-1];if(last&&last.start+last.duration>c.start+EPS)displaced.push([t,c]);else keep.push(c);}
    t.clips=keep;}
  function same(before,after,affected){   // 没碰过的轨道和片段还是原来那一份，画时间线的时候不用逐个比
    return after.map(t=>affected.has(t.id)?t:before.find(b=>b.id===t.id)||t);}
  function remove(doc,ids,magnet,linked){
    if(!sound(doc)||(linked&&!magnet))return null;
    const tracks=fresh(doc.tracks);if(!chosen(tracks,ids))return null;
    const targets=new Set(ids),affected=new Set(),items=[],main=tracks.find(t=>t.main);let shift=null;
    if(magnet&&main&&!main.locked&&main.clips.some(c=>targets.has(c.id))){let pos=0;const spans=[];
      main.clips=main.clips.map(c=>{const gone=targets.has(c.id);spans.push([c.start,c.start+c.duration,gone?null:pos-c.start]);if(gone)return c;const o=at(c,pos);pos=r6(pos+c.duration);if(o!==c)affected.add(main.id);return o;});
      if(linked&&!(shift=shifts(spans)))return null;}
    const moved=new Set(affected);affected.clear();
    const displaced=[];
    for(const t of tracks){if(t.locked)continue;
      const keep=[];let changed=false;
      for(const c of t.clips){const by=shift&&t!==main?shift(c.start):0;
        if(targets.has(c.id)||by===null){items.push({kind:t.kind,trackId:t.id,clip:c});affected.add(t.id);continue;}
        if(Math.abs(by)>EPS){keep.push(at(c,r6(Math.max(0,c.start+by))));affected.add(t.id);changed=true;}else keep.push(c);}
      t.clips=keep;if(changed)settle(t,displaced);}
    for(const [t,c] of displaced){const to=put(tracks,t.kind,t.id,c);if(!to)return null;affected.add(to.id);}
    // 动到的轨里有口播：会不会剪掉人声由后台判断
    for(const t of doc.tracks)if(affected.has(t.id)&&t.kind!=='text'&&(VOICE.test(t.name||'')||t.kind==='audio'&&t.clips.some(c=>VOICE.test(c.media||''))))return null;
    const list=tracks.filter(t=>affected.has(t.id)).map(t=>t.id);for(const id of moved)affected.add(id);
    return {tracks:same(doc.tracks,tracks,affected),items,affected:list};}
  // 整批字幕仍放得回原轨时，一条轨只排一次。任何一处放不下，都交回原来的逐段避让。
  function moveText(before,tracks,picked,delta){
    const moved=new Map(),affected=new Set();
    for(const [t,c] of picked){
      if(t.kind!=='text'||t.main)return null;
      const next=at(c,r6(c.start+delta));
      if(!(next.start>=0&&next.duration>EPS&&next.start+next.duration<=LONGEST))return null;
      moved.set(c,next);affected.add(t.id);
    }
    const lanes=new Map();
    for(const t of tracks)if(affected.has(t.id)){
      if(lanes.has(t.id))return null;
      const clips=t.clips.map(c=>moved.get(c)||c).sort((a,b)=>a.start-b.start);
      for(let i=1;i<clips.length;i++){
        if(clips[i-1].start+clips[i-1].duration>clips[i].start+EPS)return null;
      }
      lanes.set(t.id,clips);
    }
    for(const t of tracks)if(affected.has(t.id))t.clips=lanes.get(t.id);
    return {tracks:same(before,tracks,affected),affected:[...lanes.keys()]};
  }
  function move(doc,ids,to,target,magnet,linked){
    if(!sound(doc)||(linked&&!magnet)||target&&ids.length>1||!(to>=0&&to<=LONGEST))return null;
    const tracks=fresh(doc.tracks),picked=chosen(tracks,ids);if(!picked)return null;
    const delta=r6(Math.max(to-picked[0][1].start,-Math.min(...picked.map(x=>x[1].start))));
    const wanted=target?tracks.find(t=>t.id===target):null;if(target&&(!wanted||wanted.locked||wanted.kind!==picked[0][0].kind))return null;
    if(picked.length>1&&!wanted){
      const batch=moveText(doc.tracks,tracks,picked,delta);
      if(batch)return batch;
    }
    const affected=new Set(),main=tracks.find(t=>t.main),block=[];
    for(const [t,c] of picked){affected.add(t.id);t.clips.splice(t.clips.indexOf(c),1);}
    for(const [t,c0] of picked.slice().sort((a,b)=>a[1].start-b[1].start)){const dest=wanted||t,c=at(c0,r6(c0.start+delta));affected.add(dest.id);
      if(magnet&&dest===main)block.push(c);else{const lane=put(tracks,dest.kind,dest.id,c);if(!lane)return null;affected.add(lane.id);}}
    if(magnet&&main&&affected.has(main.id)){const seq=main.clips;
      if(block.length)seq.splice(seq.filter(c=>c.start+c.duration/2<=block[0].start).length,0,...block);
      let pos=0;main.clips=seq.map(c=>{const o=at(c,pos);pos=r6(pos+c.duration);return o;});if(pos>LONGEST)return null;
      if(linked){const starts=new Map(main.clips.map(c=>[c.id,c.start])),orig=doc.tracks.find(t=>t.id===main.id).clips;
        const shift=shifts(orig.filter(c=>starts.has(c.id)).map(c=>[c.start,c.start+c.duration,starts.get(c.id)-c.start]));if(!shift)return null;
        const skip=new Set(ids),displaced=[];
        for(const t of tracks){if(t===main||t.locked)continue;let changed=false;
          t.clips=t.clips.map(c=>{if(skip.has(c.id))return c;const by=shift(c.start);if(Math.abs(by)<=EPS)return c;changed=true;return at(c,r6(Math.max(0,c.start+by)));});
          if(changed){if(t.clips.some(c=>c.start+c.duration>LONGEST))return null;affected.add(t.id);settle(t,displaced);}}
        for(const [t,c] of displaced){const lane=put(tracks,t.kind,t.id,c);if(!lane)return null;affected.add(lane.id);}}}
    return {tracks:same(doc.tracks,tracks,affected),affected:tracks.filter(t=>affected.has(t.id)).map(t=>t.id)};}
  // 时间线动作（page.js 的 timelineEdit）里能当场算的两种；别的、拿不准的回 null
  function answer(edit){
    try{return edit.style==='removeClips'?remove(edit.doc,edit.ids,edit.magnet===true,edit.linked===true):edit.style==='moveClips'?move(edit.doc,edit.ids,edit.at,edit.target||'',edit.magnet===true,edit.linked===true):null;}
    catch{return null;}}
  const api={answer,r6};root.CutInstant=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window==='undefined'?globalThis:window);
