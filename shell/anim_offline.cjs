'use strict';
// 内置动画渲染不联网（shell/anim_engine.py 用 --require 先加载这个文件，再跑 HyperFrames）。
// HyperFrames 编译时会去 Google Fonts 取电脑上没有的字体、去网上取外链脚本和样式表；它自带的 PRODUCER_RESTRICT_PAGE_NETWORK 只挡内网地址。
// 这里做两件事：
// 1. Node 这边：所有 TCP 连接只许连本机（127.x、::1、localhost），别的地址当场失败。fetch、http、https、tls 最后都走 net.Socket.connect。
// 2. 浏览器那边：起 Edge 或备用浏览器时加一个连不上的代理，本机地址浏览器默认不走代理，照常能连；其余地址都连不上。
// 挡住的每一次都在输出里写一行 [anim_offline]，日志里查得到。
const net = require('node:net');
const childProcess = require('node:child_process');
const path = require('node:path');
const { syncBuiltinESMExports } = require('node:module');

const DEAD_PROXY = '--proxy-server=http://127.0.0.1:9';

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
  return args.filter((a) => !String(a).startsWith('--proxy-server=')).concat(DEAD_PROXY);
}
for (const name of ['spawn', 'execFile']) {
  const real = childProcess[name];
  childProcess[name] = function (file, args, ...rest) {
    return real.call(this, file, withDeadProxy(file, args), ...rest);
  };
}
syncBuiltinESMExports();   // HyperFrames 用 import 拿 child_process，这样它拿到的也是换过的
