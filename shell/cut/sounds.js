// 素材面板「音频」那一栏里的自带音效：分类列出来，左边的三角先听，点名字放在播放头的位置，按一次撤销就没了。
// 声音由 plugins/sfx/window.py 现场合成（和成员用的 sfx get 是同一份），不联网、不花钱。试听不往项目里写东西。
// lane、crowded、put 只算时间线，不碰页面，测试直接调。
(function(root){
  'use strict';
  const WORDS={
    head:n=>n?'自带音效（'+n+' 个）':'自带音效',
    hint:'点三角试听，点名字放到播放头的位置。',
    loading:'正在列出音效…',failed:'音效没列出来，收起再打开试一次。',
    hear:name=>'试听「'+name+'」',stop:name=>'停下「'+name+'」',use:name=>'把「'+name+'」放到播放头的位置',
    mute:'暂时试听不了，可以直接点名字放进时间线再听。',
    added:(name,track)=>'「'+name+'」放好了，在「'+track+'」轨上。按撤销就能拿掉。',
    quiet:'这里还有别的声音，音效音量先调低了一点。',
  };
  const NAME='音效',SPOKEN=/口播|旁白|配音|人声|音乐|配乐|BGM/i,EPS=1e-6;
  const over=(c,at,len)=>c.start<at+len-EPS&&c.start+c.duration>at+EPS;
  // 放哪条轨：名字带「音效」、那几秒空着、没锁、没静音的。别的轨不借：没起名的多半是用户自己的录音，塞进它的空当里，以后挪录音会一起乱
  function lane(doc,at,len){
    return doc.tracks.find(t=>t.kind==='audio'&&!t.locked&&!t.muted&&(t.name||'').includes(NAME)&&!SPOKEN.test(t.name)&&!t.clips.some(c=>over(c,at,len)))||null;
  }
  // 那几秒还有没有别的声音在响
  function crowded(doc,at,len){
    return doc.tracks.some(t=>(t.kind==='audio'||t.kind==='video')&&!t.muted&&t.clips.some(c=>c.media&&!c.hidden&&!c.freeze&&c.volume!==0&&over(c,at,len)&&
      (doc.media[c.media]||{}).kind!=='image'&&(doc.media[c.media]||{}).has_audio!==false));
  }
  // 放进时间线：回 {doc,id,on（轨的编号）,track（轨名）,low（音量压低了没有）}。整件事是一次改动，撤销一次就回去
  function put(M,doc,made,at,o){
    const d=M.clone(doc),low=made.volume>0&&made.volume<1&&crowded(d,at,made.seconds);
    d.media[made.rel]={kind:'audio',width:0,height:0,duration:made.seconds,has_audio:true};
    let t=lane(d,at,made.seconds);
    if(!t){
      let n=1,name=NAME;while(d.tracks.some(x=>x.name===name))name=NAME+' '+(++n);
      t={id:M.uid('t'),kind:'audio',name,muted:false,hidden:false,locked:false,clips:[]};
      d.tracks.splice(d.tracks.reduce((m,x,i)=>x.kind==='audio'?i+1:m,d.tracks.length),0,t);   // 接在最后一条声音轨后面，和新拖进来的声音一样
    }
    const r=M.add(d,'audio',{media:made.rel,start:at,duration:made.seconds,in:0,volume:low?made.volume:1},t.id,o);
    const home=r.doc.tracks.find(x=>x.clips.some(c=>c.id===r.id));
    return {doc:r.doc,id:r.id,on:home?home.id:null,track:home?home.name:'',low};
  }
  // o：el、btn、play 和 pause（图标）、call(edit) 问主进程、audio() 回 {ctx,out}、blocked() 现在能不能改、add(音效) 放进时间线
  function make(o){
    const {el,btn}=o,node=el('details','cut-sounds'),head=el('summary','',WORDS.head(0)),body=el('div','cut-sounds-body');
    node.append(head,body);
    let rows=null,loading=false,playing=null,turn=0,met=false;const heard=new Map(),buttons=new Map();
    function stop(){
      turn++;const was=playing;playing=null;if(!was)return;
      try{if(was.src){was.src.onended=null;was.src.stop();}}catch{}
      mark(was.id,false);
    }
    function mark(id,on){
      const b=buttons.get(id),row=rows&&rows.find(x=>x.id===id);if(!b||!row)return;
      b.innerHTML=on?o.pause:o.play;b.title=(on?WORDS.stop:WORDS.hear)(row.name);b.setAttribute('aria-label',b.title);b.classList.toggle('on',on);
    }
    async function hear(row){
      const same=playing&&playing.id===row.id;stop();if(same)return;
      const mine=turn;playing={id:row.id,src:null};mark(row.id,true);
      const quit=text=>{if(mine===turn)stop();if(text)o.toast(text);};
      const a=o.audio();if(!a)return quit(WORDS.mute);
      let buffer=heard.get(row.id);
      if(!buffer){
        try{
          const got=await o.call({action:'hear',id:row.id});if(got.message)return quit(got.message);
          const raw=atob(got.wav),bytes=new Uint8Array(raw.length);for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
          buffer=await a.ctx.decodeAudioData(bytes.buffer);heard.set(row.id,buffer);
        }catch{return quit(WORDS.mute);}
      }
      if(mine!==turn)return;   // 等的时候又点了别的，或者停了
      if(a.ctx.state==='suspended')await a.ctx.resume().catch(()=>{});
      if(mine!==turn)return;
      const src=a.ctx.createBufferSource();src.buffer=buffer;src.connect(a.out);src.onended=()=>{if(mine===turn)stop();};
      playing.src=src;src.start();
    }
    let busy=false;
    async function use(row,b){
      if(busy||o.blocked())return;busy=true;b.disabled=true;stop();
      try{await o.add(row);}finally{busy=false;b.disabled=false;}
    }
    function draw(){
      body.replaceChildren(el('div','cut-lib-note',WORDS.hint));buttons.clear();head.textContent=WORDS.head(rows.length);
      for(const cat of [...new Set(rows.map(x=>x.cat))]){
        const grid=el('div','cut-sounds-grid');body.append(el('div','cut-lib-h',cat),grid);
        for(const row of rows.filter(x=>x.cat===cat)){
          const line=el('div','cut-sound'),play=btn('cut-sound-play',''),name=btn('cut-sound-name','',WORDS.use(row.name));
          name.append(el('span','',row.name),el('small','',(Math.round(row.seconds*10)/10)+' 秒'));
          buttons.set(row.id,play);line.append(play,name);grid.append(line);mark(row.id,!!(playing&&playing.id===row.id));
          play.onclick=()=>hear(row);name.onclick=()=>use(row,name);
        }
      }
    }
    async function load(){
      if(rows||loading)return;loading=true;body.replaceChildren(el('div','cut-lib-note',WORDS.loading));
      let got=null;try{got=await o.call({action:'list'});}catch{}
      loading=false;
      if(!got||!Array.isArray(got.sounds)||!got.sounds.length){body.replaceChildren(el('div','cut-lib-note',got&&got.message||WORDS.failed));return;}
      rows=got.sounds;draw();
    }
    node.addEventListener('toggle',()=>{if(node.open){met=true;load();}else stop();});
    // 项目里一个声音都没有，这一栏空着：头一回自己打开。用户收起以后不再替用户打开
    function welcome(){if(!met){met=true;node.open=true;}}
    return {node,stop,load,hear,use,welcome};
  }
  const api={WORDS,lane,crowded,put,make};
  root.CutSounds=api;if(typeof module!=='undefined')module.exports=api;
})(typeof window==='undefined'?globalThis:window);
