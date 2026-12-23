'use strict';
// 内置动画渲染不联网（shell/anim_engine.py 用 --require 先加载这个文件，再跑 HyperFrames）。
// HyperFrames 编译时会去 Google Fonts 取电脑上没有的字体、去网上取外链脚本和样式表；它自带的 PRODUCER_RESTRICT_PAGE_NETWORK 只挡内网地址。
// 这里做三件事：
// 1. Node 这边：所有 TCP 连接只许连本机（127.x、::1、localhost），别的地址当场失败。fetch、http、https、tls 最后都走 net.Socket.connect。
// 2. 浏览器那边：起 Edge 或备用浏览器时加一个连不上的代理，本机地址浏览器默认不走代理，照常能连；其余地址都连不上。
// 3. 起浏览器时加 --force_high_performance_gpu：笔记本上有核显又有独立显卡时，Windows 默认把浏览器分到核显，WebGL、WebGPU（3D、图形动画）和页面合成都在核显上跑。
//    核显加独立显卡的电脑上，不加时 MG、3D 场里 WebGL 和 WebGPU 拿到的都是核显，加了都是独立显卡。只有一块显卡的电脑加了没影响。
// 挡住的每一次都在输出里写一行 [anim_offline]，日志里查得到。
const net = require('node:net');
const childProcess = require('node:child_process');
const path = require('node:path');
const util = require('node:util');
const { syncBuiltinESMExports } = require('node:module');

const DEAD_PROXY = '--proxy-server=http://127.0.0.1:9';
const HIGH_GPU = '--force_high_performance_gpu';

function isLocal(host) {
  const h = String(host || 'localhost').trim().toLowerCase().replace(/^\[|\]$/g, '');
  return h === 'localhost' || h === '::1' || /^127\.\d+\.\d+\.\d+$/.test(h) || /^::ffff:127\.\d+\.\d+\.\d+$/.test(h);
}

function targetHost(args) {
  let first = args[0];
  if (Array.isArray(first)) first = first[0];   // net.connect 交进来的是整理过的参数
  if (first && typeof first === 'object') return first.path ? null : (first.host || 'localhost');
  if (typeof first === 'number' || /^\d+$/.test(String(first))) return typeof args[1] === 'string' ? args[1] : 'localhost';
  return null;   // 命名管道
}

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const host = targetHost(args);
  if (host !== null && !isLocal(host)) {
    process.stderr.write(`[anim_offline] 渲染不联网，没有连 ${host}\n`);
    const error = new Error(`connect blocked: ${host} (anim offline)`);
    error.code = 'ECONNREFUSED';
    process.nextTick(() => this.destroy(error));
    return this;
  }
  return connect.apply(this, args);
};

const browser = process.env.HYPERFRAMES_BROWSER_PATH ? path.resolve(process.env.HYPERFRAMES_BROWSER_PATH).toLowerCase() : null;
function withDeadProxy(file, args) {
  if (!browser || typeof file !== 'string' || path.resolve(file).toLowerCase() !== browser || !Array.isArray(args)) return args;
  return args.filter((a) => !String(a).startsWith('--proxy-server=') && a !== HIGH_GPU).concat(DEAD_PROXY, HIGH_GPU);
}
// 插件第一次整页渲、渲完要按段切开存（只复制码流）时，anim_engine.py 在 VIOLA_ANIM_KEYFRAMES 里给每段开头的时刻（秒，逗号分开）。
// HyperFrames 不开放放关键帧的参数，这里给它起的 N 卡编码 ffmpeg 加 -force_key_frames 和 -forced-idr 1：切点是 IDR，后面的帧不往前引用。
// 英特尔、AMD 的不加（保证不了是 IDR，软件在那两种卡上也不给这个变量），插件就不切、每次整页渲。
const keyTimes = String(process.env.VIOLA_ANIM_KEYFRAMES || '').split(',').map((x) => x.trim()).filter((x) => /^\d+(\.\d+)?$/.test(x));
const ffmpegBin = process.env.HYPERFRAMES_FFMPEG_PATH ? path.resolve(process.env.HYPERFRAMES_FFMPEG_PATH).toLowerCase() : null;
function withKeyframes(file, args) {
  if (!keyTimes.length || typeof file !== 'string' || !Array.isArray(args)) return args;
  const exe = path.resolve(file).toLowerCase();
  if (exe !== ffmpegBin && !/^ffmpeg(\.exe)?$/.test(path.basename(exe))) return args;
  const at = args.indexOf('-c:v');
  if (at < 0 || !/^(h264|hevc)_nvenc$/.test(String(args[at + 1]))) return args;
  const extra = ['-force_key_frames', keyTimes.join(','), '-forced-idr', '1'];
  return args.slice(0, at + 2).concat(extra, args.slice(at + 2));
}
for (const name of ['spawn', 'execFile']) {
  const real = childProcess[name];
  const wrapped = function (file, args, ...rest) {
    return real.call(this, file, withKeyframes(file, withDeadProxy(file, args)), ...rest);
  };
  // execFile 带着 util.promisify 专用的那一版（promisify 后回 {stdout, stderr}）；包装时不带过去，promisify(execFile) 就只回 stdout 字符串，
  // HyperFrames 的 `const { stdout } = await promisify(execFile)(ffmpeg, ['-filters'])` 拿到 undefined，认定 ffmpeg 没有 psnr，
  // 快速抓帧一直被关、退回逐帧截图。这里照样带上，也照样挂死代理。
  const custom = real[util.promisify.custom];
  if (custom) {
    wrapped[util.promisify.custom] = function (file, args, ...rest) {
      return custom.call(this, file, withKeyframes(file, withDeadProxy(file, args)), ...rest);
    };
  }
  childProcess[name] = wrapped;
}
syncBuiltinESMExports();   // HyperFrames 用 import 拿 child_process，这样它拿到的也是换过的
