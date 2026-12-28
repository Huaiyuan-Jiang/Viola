'use strict';
// 苹果版的入口：只有苹果包里的 package.json 指到它（tools/make_release_mac.py 写的），Windows 版照旧从 boot.cjs 进。
// 先把环境补齐（mac-runtime.cjs：自带的 Python 和 ffmpeg、用户目录、访达打开时缺的 PATH），再加载主进程。补在最前面，后面每一个模块、每一个子进程看到的都是齐的。
// 不走 boot.cjs：它管的是热更新换文件，.app 里的文件一换签名就坏了，苹果版先不自动更新。
const path = require('node:path');
// 插件出片、取静帧、换后期画面时会把软件自己再起一份（--creator-cut-…），没有窗口：说自己是后台的，程序坞里不多跳一个图标。赶在补环境以前，补环境可能要等几百毫秒
if (process.argv.some(a => a.startsWith('--creator-cut-'))) try { require('electron').app.setActivationPolicy('accessory'); } catch { /* 多跳一个图标，不挡干活 */ }
require('./mac-runtime.cjs').prepare(process.env, path.join(__dirname, '..'));
require('./main.cjs');
