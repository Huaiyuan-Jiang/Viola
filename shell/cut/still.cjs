'use strict';
// 独立入口只读一份请求。复用导出的取帧和合成，不启动导出任务。
const fs = require('node:fs');
const path = require('node:path');
const M = require('./model.js');
const E = require('./export.cjs');
const media = require('./media.cjs');
const guard = require('../files/guard.cjs');
const GR = require('./grade.js');

function samples(flat, times, fr=E.rational(flat.canvas.fps)) {
  const duration = M.duration(flat);
  const count = Math.round(duration * fr.num / fr.den);
  if (!count || !Array.isArray(times) || !times.length || times.length > 24)
    throw Error('请给出 1 到 24 个时刻，时间线至少要有一帧。');
  const slots = [];
  for (const kind of ['video', 'text']) for (const t of flat.tracks) {
    if (t.hidden || t.kind !== kind) continue;
    for (const s of E.trackSlots(t, fr, count)) slots.push({...s, kind, track:t.id});
  }
  return times.map(at => {
    if (!Number.isFinite(at) || at < 0 || at >= duration)
      throw Error('给了 ' + at + ' 秒，时间线总长 ' + duration + ' 秒。');
    const frame = Math.min(count-1, Math.floor(at * fr.num / fr.den + 1e-8));
    const time = frame * fr.den / fr.num;
    return {frame, time, fr, flat, count, slots:slots.filter(s => s.a <= frame && frame <= s.b)};
  });
}

function checked(folder, rel) {
  const hit = guard.resolve(folder, rel);
  if (!hit || !hit.st.isFile() || !media.kindOf(rel))   // 链接、目录联接 resolve 已经不认。有两个名字的（硬链接）照收，和放进时间线、导出同一个口径：那两处都收，只在这里拦挡不住什么
    throw Error('请把素材换成项目里的普通文件。' + rel);
  return hit.abs;
}

function graph(sample, size, info, texts, luts, cli = E.cliFor(99,0)) {   // cli：按这台电脑的 ffmpeg 版本挑的写法，和导出同一套（7 版起滤镜脚本写 -/filter_complex，旧的 -filter_complex_script 9 版已不认）
  // 调节片段没有素材：和导出一样当一层 adjust，把下面已经合好的画面调色；什么都没调的不进滤镜
  const layers = sample.slots.filter(s => !s.clip.adjust || GR.active(s.clip)).map((s,z) => {
    const c = s.clip, m = info.get(c.media), text = texts.get(c.id);
    const kind = s.kind === 'text' ? 'text' : c.adjust ? 'adjust' : c.solid ? 'solid' :
      m?.kind === 'image' ? 'image' : c.freeze ? 'freeze' : 'video';
    if (kind === 'text' ? !text : kind !== 'solid' && kind !== 'adjust' && !m?.hasVideo)
      throw Error('片段 ' + c.id + ' 缺少画面或文字，请检查素材和字轨。');
    return {...s, z, kind, m, text};
  });
  const {flat,fr,count,frame}=sample;
  if(flat?.canvas.fill){
    const fill=E.fillLayers(flat,flat.tracks,flat.canvas,Object.fromEntries(info),fr,count,size.W,size.H);
    layers.unshift(...fill.filter(l=>l.a<=frame&&frame<=l.b));
    layers.forEach((l,i)=>{l.z=i;});
  }
  if (layers.length > E.LIMIT.inputs) throw Error('同一帧图层太多，请先隐藏不用的轨。');
  const seen = [];   // 每一层真正放的是素材第几秒，见 export.cjs 的 seenTap
  const g = E.videoGraph(sample.frame, sample.frame+1, layers, {...size, fr:sample.fr, rgbStill:true, luts, lost:cli.lost, seen});
  const args = ['-hide_banner','-nostdin','-v','error','-filter_complex_threads','1',
    ...g.inputs.flat(),cli.script,'frame.txt','-map','[vout]',
    '-an','-sn','-dn','-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','pipe:1'];
  return {args, script:g.script, files:g.files || [], seen};
}

async function render(request, dir, BrowserWindow) {
  if (Array.isArray(request.maskEnds)) return maskEnds(request);
  const {folder, doc, times, film, full} = request;
  const normalized = M.normalize(doc);
  if (normalized.dropped.length) throw Error(normalized.dropped.join('。'));
  const cv = normalized.doc.canvas;
  const side = Math.min(cv.width, cv.height);
  const {width:W,height:H} = E.outSize(cv, full ? side : [1080,720,540,360].find(h => h < side) || side);   // full：cut still --save 存原尺寸那一张
  if (Math.max(W,H) > 4096 || W*H > (full ? 4096*4096 : 4500000))   // full：4K 画布（横竖都是 3840×2160）照原尺寸出
    throw Error(full ? '画布边长超过 4096，存不了原尺寸的那一张；不加 --save 能看缩小的预览。不要为了截图改画布。' : '画幅过大，请缩小画布后重试。');
  const info = new Map();
  const load = async rel => {
    const abs = checked(folder, rel);
    if (!info.has(rel)) {
      const m = await E.mediaInfo(folder, rel);
      if (!m?.hasVideo || !guard.same(abs,m.abs)) throw Error('读不到画面，请检查 ' + rel);
      info.set(rel,m);
    }
  };
  // 转场需要素材总长决定能借多少帧。普通片段只探测所取时刻的素材。
  for (const t of normalized.doc.tracks) if (t.kind === 'video' && !t.hidden && t.clips.some(c => c.transition))
    for (const c of t.clips) if (!c.hidden && c.media && !c.solid) await load(c.media);
  const flat = M.flatten(normalized.doc, {mediaDur:rel => info.get(rel)?.duration || 0});
  const luts = require('./grade-export.cjs').loadLuts(folder, normalized.doc);
  const F = require('./still-film.cjs');
  const clock = film && await F.inspect(folder,film,M.duration(flat));
  const targets = clock && times.map(at=>F.target(clock,at));
  const batch = targets ? samples(flat,targets.map(t=>t.time),clock.fr) : samples(flat,times);
  if (!film) for (const s of batch) await require('./clock.cjs').check(folder, flat, {from:s.time, to:s.time+s.fr.den/s.fr.num});   // 时刻往回跳过的 ts、mpg，和出片一样不放行
  if (!film && cv.fill?.kind === 'image') await load(cv.fill.media);
  const needed = new Set();
  for (const s of batch) for (const {clip:c,kind} of s.slots) {
    if (c.pending_reverse || c.reverse) throw Error('倒放未核，请改看成片。');
    if (kind === 'text') { if (!film) needed.add(c.id); }
    else if (!c.solid && !c.adjust) await load(c.media);
  }
  const words = {...flat, tracks:flat.tracks.filter(t => t.kind === 'text')
    .map(t => ({...t, clips:t.clips.filter(c => needed.has(c.id))}))};
  const texts = new Map();
  for (const t of await require('./headless.cjs').drawTexts(BrowserWindow, words, W, H)) {
    const file = path.join(dir,'word'+texts.size+'.png'), png = Buffer.from(t.png);
    const size = E.pngSize(png);
    if (!size || !(t.scale > 0)) throw Error('请检查文字图层。');
    fs.writeFileSync(file,png,{flag:'wx'});
    texts.set(t.id,{file,...size,scale:t.scale});
  }
  const base = await E.baseProbe();   // 和导出同一份 ffmpeg、同一套版本探测
  const cli = base && base.ffmpeg ? base.cli : E.cliFor(99,0);
  const result = [];
  for (const s of batch) {
    const layers = s.slots.map(({clip:c,kind,track}) => {
      const fixed = kind === 'text' || !!c.solid || !!c.adjust || info.get(c.media)?.kind === 'image';
      if (kind === 'video' && !c.solid && !c.adjust) checked(folder,c.media);
      return {id:c.id,track,media:kind === 'text' ? '文字' : c.adjust ? '调节' : c.solid || c.media,
        source:fixed ? null : M.sourceTime(c,s.time)};
    });
    if (film) {
      const target = targets[result.length];
      if (Math.abs(s.time-target.time)>1e-6) throw Error('成片起点与时间线帧格不符，请核对版本。');
      const pixels = await F.read(folder,film,clock,target,W,H);
      fs.writeFileSync(path.join(dir,result.length+'.rgb'),pixels,{flag:'wx'});
      result.push({time:s.time,frame:s.frame,layers,film:target.film,warn:clock.warn});
      continue;
    }
    const {script,args,files,seen} = await E.aimed([...info.values()],()=>graph(s,{W,H,bg:cv.background},info,texts,luts,cli));
    for (const [f,b] of files) fs.writeFileSync(path.join(dir,f),b);   // 调色烘出的表
    const scriptPath = path.join(dir,'frame.txt');
    fs.writeFileSync(scriptPath,script,{flag:'wx'});
    const r = await media.run(args,{cwd:dir,max:W*H*3+1024}).promise;
    fs.unlinkSync(scriptPath);
    if (r.code || r.out.length !== W*H*3) throw Error('没有取到完整画面，请检查素材和 ffmpeg。');
    fs.writeFileSync(path.join(dir,result.length+'.rgb'),r.out,{flag:'wx'});
    for (const row of seen) {   // source 是要的那一刻，shown 是真正解出来、放在图上的那一帧。整层在画布外面的没有画，也就没有记
      if (!script.includes('file='+row.file+':')) continue;
      const file = path.join(dir,row.file), layer = layers.find(l => l.id === row.id);
      if (layer) layer.shown = E.seenAt(row, fs.readFileSync(file,'utf8'));
      fs.unlinkSync(file);
    }
    result.push({time:s.time,frame:s.frame,layers});
  }
  return {W,H,result};
}

// 和预览用同一份下一帧时刻、取帧余量和定格终点。只回时间，文件能否替换由截图的 masked.safe 核。
async function maskEnds({folder, media:rel, freeze, maskEnds:spans}) {
  const post = require('./post.cjs'), hit = post.fileAt(folder, rel);
  if (!hit || !guard.same(checked(folder, rel), hit.abs) ||
      !spans.every(s => Number.isFinite(s.end) && Number.isFinite(s.fd) && s.fd > 0))
    throw Error('请把素材换成项目里的普通文件。' + rel);
  const info = await post.probe(hit);
  const until = info.video ? await post.lasting(hit, info, spans.map(({end, fd}) => ({end, fd, hide:true}))) : [];
  return {ends:spans.map((s, i) => {
    const stay = until[i] || s.end;
    return freeze ? M.freezeEnd({from:0, duration:s.end, until:stay, asked:s.end+post.freezeTip(s)}) : stay;
  })};
}

function start() {
  const {app,BrowserWindow} = require('electron');
  require('./headless.cjs').behind(app);   // 苹果：不进程序坞
  const dir = process.cwd();
  const drive=path.parse(dir).root;
  const req=guard.resolve(dir,'request.json');
  if(!guard.walk(drive,dir.slice(drive.length).split(path.sep).filter(Boolean))||
      !guard.same(fs.realpathSync.native(dir),dir)||!req||req.st.nlink!==1||!req.st.isFile()||
      fs.lstatSync(path.join(dir,'profile'),{throwIfNoEntry:false})){app.exit(2);return;}
  app.disableHardwareAcceleration();
  require('../quiet.cjs').quiet(app,{always:true});
  app.setPath('userData',path.join(dir,'profile'));
  app.on('window-all-closed',()=>{});
  const finish = data => {
    fs.writeFileSync(path.join(dir,'response.json'),JSON.stringify(data),{flag:'wx'});
    app.exit(data.error ? 1 : 0);
  };
  const timer = setInterval(()=>{
    if (fs.existsSync(path.join(dir,'stop'))) {
      clearInterval(timer);
      media.killAll();
      setTimeout(()=>app.exit(1),500);
    }
  },200);
  app.whenReady().then(()=>render(JSON.parse(fs.readFileSync(req.abs,'utf8')),
    dir,BrowserWindow)).then(finish,e=>finish({error:String(e.message || e).slice(0,500)}));
}
module.exports = {checked, start,samples,graph,render};
