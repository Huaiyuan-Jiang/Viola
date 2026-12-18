'use strict';
const fs = require('node:fs');
const path = require('node:path');
const media = require('./media.cjs');
const E = require('./export.cjs');
const guard = require('../files/guard.cjs');

function file(folder, rel) {
  const parts = rel.split('/');
  if (media.kindOf(rel) !== 'video' || parts.some(p => !p || /[:\\\0]/.test(p) || p==='.' || p==='..'))
    throw Error('请给出项目内成片路径。');
  const abs = guard.walk(folder,parts);
  if (!abs || !guard.same(fs.realpathSync.native(abs),abs)) throw Error('成片路径含链接或不存在。');
  const st = fs.lstatSync(abs);
  if (!st.isFile() || st.nlink !== 1) throw Error('请使用单独的成片文件。');
  return abs;
}

function clock(probe, offset, length) {
  const v = probe.streams.find(s=>s.codec_type==='video' && !s.disposition?.attached_pic);
  if (!v) throw Error('成片缺少视频轨。');
  const [num,den] = String(v.avg_frame_rate).split('/').map(Number);
  const [a,b] = String(v.r_frame_rate).split('/').map(Number);
  const start = Number(v.start_time), base = Number(probe.format.start_time);
  const duration = Number(probe.format.duration);
  if (!(Number.isInteger(num) && Number.isInteger(den) && den>0 && num/den>=1 && num/den<=240 &&
        Number.isFinite(start) && Number.isFinite(base) && Number.isFinite(duration) && duration>0 &&
        Number.isFinite(offset) && offset>=0 && Math.abs(num/den-a/b)<.002))
    throw Error('成片起点、时长或固定帧率未核，请换用恒定帧率成片。');
  const warn = Math.abs(duration-length) > .1000001 ?
    '成片总长 '+duration+' 秒，时间线 '+length.toFixed(4)+' 秒，相差超过 0.1 秒。成片秒可能偏，内容对应未核。' : '';
  return {fr:{num,den},start,base,index:v.index,offset,warn,duration};
}

async function inspect(folder, film, length) {
  const abs = file(folder,film.rel);
  const r = await media.run(['-v','error','-protocol_whitelist','file','-show_streams','-show_format',
    '-print_format','json',abs],{exe:E.ffprobe(),max:2000000}).promise;
  if (r.code) throw Error('读不到成片，请检查路径和 ffprobe。');
  return clock(JSON.parse(r.out.toString('utf8')),film.offset,length);
}

function target(clock, at) {
  const {fr,start,base,offset,duration,warn} = clock;
  const frame = Math.floor((at-offset)*fr.num/fr.den+1e-8);
  const time = frame*fr.den/fr.num, pts = start+time;
  if (frame<0 || pts-base>=duration)
    throw Error(warn+'所选 '+at+' 秒不在成片范围内，成片从时间线 '+offset+' 秒开始。');
  return {time:time+offset, film:pts-base, pts, frame};
}

async function read(folder, film, clock, point, W, H) {
  const abs = file(folder,film.rel);
  const {fr,base,index} = clock;
  const half = .45*fr.den/fr.num;
  const seek = Math.max(0,point.pts-base-half);
  // 保留源时间戳，核验实际送出的第一帧。异帧率或跳帧时不冒充目标帧。
  let actual;
  const args = ['-hide_banner','-nostdin','-nostats','-copyts','-threads','1','-protocol_whitelist','file',
    '-ss',seek.toFixed(9),'-i',abs,'-map','0:'+index,'-an','-sn','-dn','-filter_threads','1','-vf',
    'showinfo,scale='+W+':'+H+':force_original_aspect_ratio=decrease,pad='+W+':'+H+':(ow-iw)/2:(oh-ih)/2',
    '-frames:v','1','-threads','1','-pix_fmt','rgb24','-f','rawvideo','pipe:1'];
  const r = await media.run(args,{mode:'lines',max:W*H*3+1024,onLine:line=>{
    const m = /Parsed_showinfo.*\bn:\s*0\s+pts:\s*-?\d+\s+pts_time:\s*([0-9.eE+-]+)/.exec(line);
    if (m && actual===undefined) actual=Number(m[1]);
  }}).promise;
  if (r.code || r.out.length!==W*H*3 || !(Math.abs(actual-point.pts)<half))
    throw Error(clock.warn+'成片在 '+point.film.toFixed(6)+' 秒的帧时间戳未核，请核对成片版本和帧率。');
  return r.out;
}
module.exports = {clock,target,inspect,read};
