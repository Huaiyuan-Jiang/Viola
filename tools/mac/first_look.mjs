// 第一眼：对着装好的 小薇.app，看它能不能打开、有没有报错。不碰界面。
//   node tools/mac/first_look.mjs --app /Applications/小薇.app --out 输出文件夹 [--port 9333]
// 存：整屏截图、页面截图、主进程和页面的报错、起了哪些进程。退出码 0 是主窗口出来了。
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
const arg = (n, d) => { const i = process.argv.indexOf('--' + n); return i < 0 ? d : process.argv[i + 1]; };
const app = arg('app'), out = arg('out', 'out'), port = Number(arg('port', 9333)), waitS = Number(arg('wait', 45));
fs.mkdirSync(out, { recursive: true });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const log = fs.openSync(path.join(out, 'main.log'), 'w');
// 从访达打开时系统只给很短的 PATH：照那样起，才试得出 PATH 补得对不对。用量统计的地址指到本机一个没人听的口：第一次打开的那张说明照样出来，一条也发不出去
const child = spawn(path.join(app, 'Contents/MacOS', fs.readdirSync(path.join(app, 'Contents/MacOS'))[0]), ['--remote-debugging-port=' + port, '--mute-audio'],
  { env: { HOME: process.env.HOME, USER: process.env.USER, SHELL: '/bin/zsh', TMPDIR: process.env.TMPDIR, PATH: '/usr/bin:/bin:/usr/sbin:/sbin', ELECTRON_ENABLE_LOGGING: '1',
    CREATOR_TELEMETRY_ENDPOINT: 'http://127.0.0.1:9/v1/day', CREATOR_TELEMETRY_TEST: '1' }, stdio: ['ignore', log, log], detached: true });
let gone = null; child.on('exit', (c, s) => { gone = { code: c, signal: s }; });
const shot = name => { try { execFileSync('screencapture', ['-x', path.join(out, name)]); } catch (e) { console.log('截屏没成', e.message); } };
const pages = async () => { try { return await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); } catch { return []; } };
async function look(p) {
  const ws = new WebSocket(p.webSocketDebuggerUrl); const wait = new Map(); let id = 0; const lines = [];
  await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
  ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id) { wait.get(d.id)?.(d.result); wait.delete(d.id); }
    else if (d.method === 'Runtime.exceptionThrown') lines.push('异常 ' + JSON.stringify(d.params.exceptionDetails).slice(0, 700));
    else if (d.method === 'Runtime.consoleAPICalled' && ['error', 'warning'].includes(d.params.type)) lines.push(d.params.type + ' ' + JSON.stringify(d.params.args.map(a => a.value ?? a.description)).slice(0, 500));
    else if (d.method === 'Log.entryAdded') lines.push('log ' + JSON.stringify(d.params.entry).slice(0, 400)); };
  const call = (method, params = {}) => new Promise(ok => { const i = ++id; wait.set(i, ok); ws.send(JSON.stringify({ id: i, method, params })); setTimeout(() => ok(null), 8000); });
  await call('Runtime.enable'); await call('Log.enable'); await sleep(500);
  const text = await call('Runtime.evaluate', { expression: 'JSON.stringify({title:document.title,url:location.href,w:innerWidth,h:innerHeight,os:document.documentElement.dataset.os,text:document.body.innerText.slice(0,1500)})', returnByValue: true });
  const png = await call('Page.captureScreenshot', { format: 'png' }); ws.close();
  return { info: text?.result?.value && JSON.parse(text.result.value), png: png?.data, lines };
}
let list = [], t0 = Date.now(), windowAt = null;
while (Date.now() - t0 < waitS * 1000 && !gone) {
  list = (await pages()).filter(p => p.type === 'page');
  if (list.length && !windowAt) { windowAt = Date.now() - t0; console.log('第一个页面', windowAt, 'ms'); }
  if (list.some(p => !/loading/.test(p.url)) && Date.now() - t0 > windowAt + 12000) break;
  await sleep(500);
}
shot('整屏.png');
const report = { gone, windowAt, pages: [] };
for (const [i, p] of list.entries()) { const r = await look(p).catch(e => ({ lines: [String(e)] })); if (r.png) fs.writeFileSync(path.join(out, `页面${i + 1}.png`), Buffer.from(r.png, 'base64')); report.pages.push({ url: p.url, ...r.info, lines: r.lines }); }
try { report.processes = execFileSync('ps', ['-axo', 'pid,ppid,rss,command']).toString().split('\n').filter(l => /小薇|xiaowei|runtime\/python/.test(l)).map(l => l.slice(0, 260)); } catch {}
fs.writeFileSync(path.join(out, 'look.json'), JSON.stringify(report, null, 1));
console.log(JSON.stringify(report, null, 1));
// 要等它真退干净：还在关的时候再开一份，软件会当成用户又双击了一次、关完自己重开，下一步就接错了窗口
const mine = () => { try { return execFileSync('ps', ['-axo', 'pid,ppid,command']).toString().split('\n').filter(l => /小薇\.app\/Contents/.test(l) && !/first_look/.test(l)); } catch { return []; } };
try { process.kill(child.pid, 'SIGTERM'); } catch {}
const q0 = Date.now(); while (mine().length && Date.now() - q0 < 20000) await sleep(300);
report.quitMs = Date.now() - q0; report.left = mine();
console.log('关掉用了', report.quitMs, 'ms，还剩的进程', report.left.length, report.left.slice(0, 8));
for (const l of report.left) try { process.kill(Number(l.trim().split(/\s+/)[0]), 'SIGKILL'); } catch {}
fs.writeFileSync(path.join(out, 'look.json'), JSON.stringify(report, null, 1));
console.log('--- 主进程日志末尾'); console.log(fs.readFileSync(path.join(out, 'main.log'), 'utf8').slice(-6000));
process.exit(report.pages.some(p => !/loading/.test(p.url)) ? 0 : 1);
