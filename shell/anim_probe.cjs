'use strict';
// anim check 用：把装配好的动画页面在渲染用的同一个浏览器里真加载一遍，看页面脚本有没有报错、每场有没有登记上，再把每场的动画走几步（开头、中间、末尾）。
// 手写场用了 anime.js v3 的写法这类错：页面一报错，HyperFrames 停在准备阶段很久一帧不截；在检查这一步就该拦下。
// 用法（anim_engine.py 的 probe 起它，Electron 当 Node 跑，--require anim_offline.cjs 先挡住联网）：
//   node anim_probe.cjs <index.html> <浏览器> <puppeteer-core 目录> <结果.json>
// 结果：{loaded, walked, registered:[场号], errors:[{kind, message, stack, url, line, col}], fatal}
// walked：每场的动画真走完了几步，registered 才作数（40 秒超时、走动画时卡死都是 false，不能拿「没登记上」拦人）
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { pathToFileURL } = require('node:url');

const [index, exe, pptrDir, out] = process.argv.slice(2);
const result = { loaded: false, walked: false, registered: [], errors: [], fatal: '' };
let finished = false;
function finish(code) {
  if (finished) return;
  finished = true;
  try { fs.writeFileSync(out, JSON.stringify(result), 'utf8'); } catch (e) { /* 写不了就只靠退出码 */ }
  process.exit(code);
}
setTimeout(() => { result.fatal = result.fatal || '页面 40 秒还没加载完'; finish(3); }, 40000).unref();

(async () => {
  const puppeteer = require(pptrDir);
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'viola-anim-probe-'));
  let browser;
  try {
    browser = await puppeteer.launch({
      executablePath: exe, headless: true, userDataDir: profile,
      // --enable-unsafe-swiftshader：没有能用的显卡 3D 时让 WebGL 退到软件画（HyperFrames 渲染时也带），不然新版浏览器建不了 WebGL，3D 场在这里误报错
      args: ['--proxy-server=http://127.0.0.1:9', '--allow-file-access-from-files', '--force_high_performance_gpu', '--enable-unsafe-swiftshader',
        '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--mute-audio'],
    });
    const page = await browser.newPage();
    await page.setViewport({ width: 1280, height: 720 });
    page.on('pageerror', (err) => result.errors.push({ kind: 'pageerror', message: String(err && err.message || err), stack: String(err && err.stack || '') }));
    page.on('console', (msg) => {
      if (msg.type() !== 'error') return;
      const at = msg.location() || {};
      result.errors.push({ kind: 'console', message: msg.text(), url: at.url || '', line: at.lineNumber, col: at.columnNumber });
    });
    page.on('requestfailed', (req) => {
      const u = req.url();
      if (u.startsWith('file:')) result.errors.push({ kind: 'missing', message: '找不到文件', url: u });
    });
    await page.goto(pathToFileURL(path.resolve(index)).href, { waitUntil: 'load', timeout: 30000 });
    result.loaded = true;
    await new Promise((r) => setTimeout(r, 800));   // 3D 场、字体之类异步起来的再等一下
    result.settled = await page.evaluate(() => Promise.race([Promise.allSettled(Object.values((window.__hf && window.__hf.buildReady) || {})).then(() => true), new Promise((r) => setTimeout(() => r(false), 15000))]));   // 模型读完，读不出来的报错才在
    const walked = await page.evaluate(() => {
      const errs = [];
      const list = window.__hfAnime || [];
      const root = document.getElementById('root');
      const total = root ? parseFloat(root.dataset.duration || '0') * 1000 : 0;
      for (const ms of [0, total * 0.25, total * 0.5, total * 0.75, Math.max(0, total - 1)]) {
        for (const a of list) {
          try { a.seek(ms); } catch (e) { errs.push({ kind: 'seek', message: String(e && e.message || e), stack: String(e && e.stack || ''), at: ms }); }
        }
      }
      return { registered: window.__violaScenes || [], errs };
    });
    result.registered = walked.registered;
    result.walked = true;
    result.errors.push(...walked.errs);
    await new Promise((r) => setTimeout(r, 200));
  } catch (e) {
    result.fatal = String(e && e.message || e).slice(0, 300);
  }
  try { if (browser) await browser.close(); } catch (e) { /* 关不掉就算了，起它的 Node 退出时系统收 */ }
  try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) { /* 被占着就留给系统清 */ }
  finish(result.fatal ? 2 : 0);
})();
