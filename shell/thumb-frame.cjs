// 缩略图的兜底取法（10 位的 H.264 成片在文件栏里没有缩略图）。thumb-helper.cjs 先用 Windows 自带的取图，
// Windows 解不了的视频（比如 High 10 的 H.264，软件自己的预览照样能放）取不到；这时如果这台电脑装了 ffmpeg（软件做视频本来就要它，见 README），
// 让它从视频第 1 秒抽一帧，缩成小图。只解码一帧、存成一张 png，不编码视频；不写盘，图从管道拿回来。
// 起的 ffmpeg 不弹窗口（windowsHide），超时、或辅助进程要退出时按自己起的那个进程结束它。没有 ffmpeg、抽不出来都回 null，那一行照旧是图标。
// 纯 Node，单元测试直接加载（测试里用假的 ffmpeg）。
'use strict';
const {spawn} = require('node:child_process');
const {absExe} = require('./abs-exe.cjs');   // 只起找到的绝对路径，不先找当前文件夹

const PNG = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), MAX = 4 * 1024 * 1024;
const running = new Set();

function once(file, size, at, {exe, pre, timeoutMs, still}) {
  const args = [...pre, '-hide_banner', '-loglevel', 'error', '-nostdin', '-ss', String(at), '-i', file, '-frames:v', '1', '-an', '-sn',
    '-vf', `scale=${size}:${size}:force_original_aspect_ratio=decrease,format=${still ? 'rgba' : 'rgb24'}`, '-f', 'image2pipe', '-c:v', 'png', 'pipe:1'];
  return new Promise(resolve => {
    let child, got = [], n = 0, over = false, settled = false, timer = null;
    const done = v => { if (settled) return; settled = true; clearTimeout(timer); if (child) running.delete(child); resolve(v); };
    try { child = spawn(exe, args, {stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true}); } catch { done({png: null, over: true}); return; }
    running.add(child);
    timer = setTimeout(() => { over = true; try { child.kill(); } catch {} }, timeoutMs);
    child.stdout.on('data', d => { n += d.length; if (n > MAX) { over = true; try { child.kill(); } catch {} } else got.push(d); });
    child.on('error', () => { done({png: null, over: true}); });   // 没装 ffmpeg（找不到程序）：不再试
    child.on('close', code => {
      const buf = Buffer.concat(got);
      done({png: !over && code === 0 && buf.length > PNG.length && buf.subarray(0, PNG.length).equals(PNG) ? buf : null, over});
    });
  });
}

// 抽一帧：先试第 1 秒（片头常是黑场），不到 1 秒的片子抽不出来就从头抽（第一次超时、没起来的不再试，主进程那边一张图只等 15 秒）。
// 回 png 的字节，取不到回 null。still：是一张图片，只从头取，透明的地方留着透明（苹果上图片也走这里，见 thumbs.cjs 的 macThumb）
async function frame(file, size, o = {}) {
  const exe = absExe(o.exe || process.env.CREATOR_THUMB_FFMPEG || 'ffmpeg');
  if (!exe) return null;   // 没有 ffmpeg（PATH 上也找不到）：不起程序，那一行照旧是图标
  const opts = {exe, pre: o.pre || [], timeoutMs: o.timeoutMs || 6000, still: !!o.still};
  const px = Math.min(256, Math.max(16, size | 0 || 64));
  if (opts.still) return (await once(file, px, 0, opts)).png;
  const first = await once(file, px, 1, opts);
  return first.png || (first.over ? null : (await once(file, px, 0, opts)).png);
}
// 辅助进程退出前调：结束自己起的、还没抽完的那几个 ffmpeg
function stopAll() { for (const c of running) { try { c.kill(); } catch {} } running.clear(); }

module.exports = {frame, stopAll, running};
