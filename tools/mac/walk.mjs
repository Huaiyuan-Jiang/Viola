// 从头走一遍：对着装好的 小薇.app（真窗口，不是自查模式），新建项目、导入视频、剪几刀、加字幕、撤回重做、预览、导出，
// 再用 ffprobe 和 ffmpeg 核对成片，关掉重开看项目还在；最后用假的 AI 程序在界面上说一句话，看回话和它写的文件。
//   node tools/mac/walk.mjs --app /Applications/小薇.app --clip 试片文件夹或文件 --out 输出文件夹
//   node tools/mac/walk.mjs --electron 路径/electron --root 检出 --clip … --out …      （Linux 上套 xvfb-run）
// 可选：--port 9333  --minutes 6（到点就停，走过的都留着）  --ffmpeg --ffprobe（不给就用包里的，再没有用 PATH 里的）
//       --fake-cli 文件夹（不给就看同级的 fake_cli；--no-ai 不走 AI 那段）  --home 文件夹（只给 Linux：放用户数据的地方）  --sound（不静音）
// 出来的：输出文件夹/result.json、index.html（一页看完）、每一步的窗口截图和整屏截图、成片、main.log。退出码 0 是该走通的都走通了。
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { App, Walk, Probe, MAC, CMD, SHIFT, run, sleep, far } from './walk_lib.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const has = n => process.argv.includes('--' + n), arg = (n, d) => { const i = process.argv.indexOf('--' + n); return i < 0 ? d : process.argv[i + 1]; };
const bundle = arg('app') && path.resolve(arg('app')), electron = arg('electron'), root = arg('root') ? path.resolve(arg('root')) : '';
const out = path.resolve(arg('out', 'out/walk')), port = Number(arg('port', 9333)), minutes = Number(arg('minutes', 6));
if (!bundle && !(electron && root)) { console.error('用法：node walk.mjs --app 小薇.app 或 --electron 路径 --root 检出，加 --clip 试片 --out 输出文件夹'); process.exit(2); }
fs.mkdirSync(out, { recursive: true });

// ---- 试片、ffmpeg ----
const res = bundle ? path.join(bundle, 'Contents/Resources/app') : root;
const own = n => { const f = path.join(res, 'runtime/bin', n); return fs.existsSync(f) ? f : n; };
const ffmpeg = arg('ffmpeg') || own('ffmpeg'), ffprobe = arg('ffprobe') || own('ffprobe'), probe = new Probe(ffmpeg, ffprobe);
let clip = arg('clip') && path.resolve(arg('clip'));
if (!clip) { clip = path.join(out, 'clip'); const r = await run('bash', [path.join(HERE, 'make_clip.sh'), clip, ffmpeg], { ms: 120000 }); console.log(r.out.trim() || r.why); }
if (fs.existsSync(clip) && fs.statSync(clip).isDirectory()) clip = path.join(clip, fs.readdirSync(clip).find(f => /\.(mp4|mov)$/i.test(f)) || '没有试片');
if (!fs.existsSync(clip)) { console.error('没有试片：' + clip); process.exit(2); }
const clipName = path.basename(clip);

// ---- 怎么起 ----
// 苹果上从访达双击时系统只给很短的 PATH，照那样起，才试得出软件自己补得对不对
const SHORT = '/usr/bin:/bin:/usr/sbin:/sbin';
const quiet = { ELECTRON_ENABLE_LOGGING: '1', CREATOR_TELEMETRY_ENDPOINT: 'http://127.0.0.1:9/v1/day', CREATOR_TELEMETRY_TEST: '1' };   // 用量统计的地址指到本机一个没人听的口：第一次打开的说明照样出来，一条也发不到线上
let cmd, args = has('sound') ? [] : ['--mute-audio'], env;
if (bundle) {
  const dir = path.join(bundle, 'Contents/MacOS'); cmd = path.join(dir, fs.readdirSync(dir).filter(f => !f.startsWith('.'))[0]);
  env = { HOME: os.homedir(), USER: os.userInfo().username, LOGNAME: os.userInfo().username, SHELL: '/bin/zsh', TMPDIR: process.env.TMPDIR || os.tmpdir(), PATH: SHORT, ...quiet };
} else {
  // Linux：用户数据放进单独的文件夹，按苹果版约定的摆法给那几个环境变量
  const home = path.resolve(arg('home', path.join(out, 'home'))), data = path.join(home, '.config');
  for (const d of [data, path.join(home, 'Documents'), path.join(data, '小薇', '本机')]) fs.mkdirSync(d, { recursive: true });
  cmd = path.resolve(electron); args = [...args, '--no-sandbox', path.join(root, 'shell')];
  env = { ...process.env, HOME: home, XDG_CONFIG_HOME: data, APPDATA: data, LOCALAPPDATA: path.join(data, '小薇', '本机'), CREATOR_PYTHON: process.env.CREATOR_PYTHON || 'python3', PYTHONDONTWRITEBYTECODE: '1', ...quiet };
  for (const k of ['ELECTRON_RUN_AS_NODE', 'CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_USER_DATA', 'CREATOR_CHECK_DIR', 'CREATOR_FAKE_ONLY']) delete env[k];
}
const fake = has('no-ai') ? '' : path.resolve(arg('fake-cli', path.join(HERE, 'fake_cli')));
const app = new App({ cmd, args, env, port, bundle, log: path.join(out, 'main.log'), mark: bundle || path.join(root, 'shell') });
fs.writeFileSync(app.log, '');
const machine = MAC ? 'macOS ' + (await run('/usr/bin/sw_vers', ['-productVersion'])).out.trim() + '（' + os.arch() + '）' : process.platform + ' ' + os.release() + '（不是苹果电脑）';
const version = (() => { try { return fs.readFileSync(path.join(res, '版本.txt'), 'utf8').trim().split('\n')[0].slice(0, 80); } catch { return ''; } })();
const walk = new Walk({ out, app, minutes, ffmpeg, info: { machine, version, at: new Date().toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) + '（北京时间）', app: bundle || root, clip: clipName, honest: [] } });
const honest = s => { if (!walk.info.honest.includes(s)) walk.info.honest.push(s); };
for (const s of ['SIGTERM', 'SIGINT']) process.on(s, () => { walk.log('收到 ' + s + '，把走过的写好就停'); walk.write(); app.end().finally(() => process.exit(1)); });

// ---- 页面上看什么 ----
const LITE = 'window.liteReady===true', CHOOSE = 'window.chooseReady===true';
const CLASSIC = "window.pageReady===true&&!!window.creatorPage&&!/behind=1/.test(location.search)&&!(window.CutPage&&CutPage.state().visible)";
const CUT = "window.CutPage&&CutPage.state().visible&&CutPage.state().doc&&CutPage.state().ep&&!document.querySelector('#cut-page').classList.contains('cut-opening')";
const name = '苹果走一遍 ' + new Date().toTimeString().slice(0, 8).replace(/:/g, ''), film = '苹果走一遍的成片', words = '这句字幕是走一遍时手动加的';
let folder = '', want = null, starter = [];   // 项目文件夹；剪好以后时间线该是什么样；软件建项目时自己放的那几个文件
// 项目里看得见的文件（不算隐藏的和加进来的素材）
const files = dir => { const got = []; const go = (d, rel) => { for (const e of fs.readdirSync(d, { withFileTypes: true })) { const r = rel ? rel + '/' + e.name : e.name; if (e.name.startsWith('.') || r === '加进来的素材') continue; if (e.isDirectory()) go(path.join(d, e.name), r); else got.push(r); } }; try { go(dir, ''); } catch { /* 还没建好 */ } return got; };
const railItem = '.rp-item[data-tip^="' + name + '"]';
// 剪辑页现在的样子（只读）
const look = pg => pg.eval(`(()=>{const s=CutPage.state(),r=x=>Math.round(x*1000)/1000;return {file:s.file,ep:s.ep&&s.ep.name,time:s.time,playing:s.playing,saving:s.saving,saved:s.saved,settled:s.settled,missing:s.missing,toast:s.toast,bar:s.bar,sel:s.sel,folder:CutPage._inner().S.folder,canvas:s.doc.canvas,
  tracks:s.doc.tracks.map(t=>({kind:t.kind,main:!!t.main,clips:t.clips.map(c=>({id:c.id,start:r(c.start),duration:r(c.duration),in:r(c.in||0),speed:c.speed||1,...(t.kind==='text'?{text:c.text}:{media:c.media})}))}))}})()`);
const main = s => (s.tracks.find(t => t.main) || { clips: [] }).clips, texts = s => s.tracks.filter(t => t.kind === 'text').flatMap(t => t.clips);
const length = s => Math.max(0, ...s.tracks.flatMap(t => t.clips.map(c => c.start + c.duration)));
const shape = s => JSON.stringify(s.tracks.filter(t => t.clips.length).map(t => [t.kind, t.clips.map(c => [c.start, c.duration, c.text ? 0 : c.in, c.text || c.media])]));
const about = (a, b, d = 0.06) => Math.abs(a - b) <= d;
async function waitLook(pg, ok, ms, what) { const end = Date.now() + ms; let s; for (;;) { s = await look(pg); if (ok(s)) return s; if (Date.now() > end) throw Error('等了 ' + Math.round(ms / 1000) + ' 秒没等到' + what + '。现在是 ' + shape(s).slice(0, 200) + (s.toast ? '，页面说「' + s.toast + '」' : '')); await sleep(150); } }
// 在时间线上面的刻度尺那一条点第 t 秒：位置照画面上那一段片段的左边和宽度量
async function seek(pg, t) {
  const p = await pg.eval(`(()=>{const d=CutPage.state().doc,c=d.tracks.flatMap(t=>t.clips).sort((a,b)=>b.duration-a.duration)[0],e=c&&document.querySelector('.ct-clip[data-id="'+c.id+'"]'),r=document.querySelector('.ct-ruler');if(!e||!r)return null;
    const b=e.getBoundingClientRect(),q=r.getBoundingClientRect(),x=b.left+(${t}-c.start)*b.width/c.duration,y=q.top+q.height*0.7,h=document.elementFromPoint(x,y);return {x,y,on:!!h&&!!h.closest('.ct-ruler,.ct-top,.ct-playhead'),hit:h&&h.className};})()`);
  if (!p || !p.on) throw Error('时间线上点不到第 ' + t + ' 秒（' + JSON.stringify(p) + '）');
  await pg.tap(p.x, p.y); await waitLook(pg, s => about(s.time, t, 0.08), 5000, '播放头到第 ' + t + ' 秒');
}
// 播放器画布现在的样子，缩成 48x27 的灰度，再给左上角方块的颜色
const canvas = pg => pg.eval(`(()=>{const c=document.querySelector('.cut-canvas');if(!c||!c.width)return null;const o=document.createElement('canvas');o.width=48;o.height=27;const g=o.getContext('2d',{willReadFrequently:true});g.drawImage(c,0,0,48,27);const d=g.getImageData(0,0,48,27).data,m=[];for(let i=0;i<d.length;i+=4)m.push(Math.round(d[i]*.3+d[i+1]*.59+d[i+2]*.11));
  const k=c.width/1920;o.width=o.height=4;g.drawImage(c,60*k,60*k,160*k,160*k,0,0,4,4);const p=g.getImageData(0,0,4,4).data,n=[0,0,0];for(let i=0;i<p.length;i+=4)for(let j=0;j<3;j++)n[j]+=p[i+j]/16;return {m,patch:n.map(Math.round),w:c.width,h:c.height};})()`);
const moved = (a, b) => a.m.reduce((n, x, i) => n + (Math.abs(x - b.m[i]) > 12 ? 1 : 0), 0) / a.m.length;
// 试片左上角方块第几秒是什么颜色（make_clip.sh 里那一串，次序一样）
const HUES = [[255, 0, 0], [255, 128, 0], [255, 255, 0], [128, 255, 0], [0, 255, 0], [0, 255, 128], [0, 255, 255], [0, 128, 255], [0, 0, 255], [128, 0, 255], [255, 0, 255], [255, 0, 128]];
const second = rgb => HUES.map((h, i) => [h.reduce((n, x, j) => n + (x - rgb[j]) ** 2, 0), i]).sort((a, b) => a[0] - b[0])[0][1];
const srcAt = (s, t) => { const c = main(s).find(x => t >= x.start - 1e-6 && t < x.start + x.duration - 1e-6); return c ? c.in + (t - c.start) * c.speed : null; };

async function openCut(pg) {   // 从新界面点「剪辑」。那一页可能是盖上来的一页，也可能是整个窗口换过去，两种都认
  await pg.click('#cut-go', { ms: 25000, name: '剪辑' }); const c = await app.find(CUT, 40000, '剪辑页打开'); await sleep(600); return c;
}
async function backToTalk(pg) {   // 简洁界面可能一直垫在下面，所以先等剪辑页真的收起来，再认它
  await pg.click('.lite-switch', { name: '回到对话' });
  for (let i = 0; i < 60 && !pg.dead && await pg.eval('!!(window.CutPage&&CutPage.state().visible)').catch(e => { if (/不再动手/.test(e.message)) throw e; return false; }); i++) await sleep(200);
  const l = await app.find(LITE + '&&!document.querySelector("#cut-page")', 30000, '回到对话那一页'); await sleep(500); return l;
}
async function quit() {
  if (MAC) {
    const id = (await run('/usr/bin/plutil', ['-extract', 'CFBundleIdentifier', 'raw', path.join(bundle, 'Contents/Info.plist')])).out.trim();
    const r = await run('/usr/bin/osascript', ['-e', 'tell application id "' + id + '" to quit'], { ms: 12000 });   // 和菜单里点「退出」、按 Command+Q 是同一条路
    if (r.ok) return '照系统的「退出」关的';
    app.notes.push('系统的「退出」没成（' + r.why.slice(0, 120) + '），改用别的办法关。');
  }
  const pg = app.now;
  if (pg && !pg.dead && !(await pg.spot({ sel: '[data-window=close]' })).no) { await pg.click('[data-window=close]', { name: '关闭' }).catch(() => {}); return '点窗口的关闭按钮关的'; }
  if (!app.pid) throw Error('查不到它是哪个进程，没法关'); process.kill(app.pid, 'SIGTERM'); return '给主进程发退出信号关的';
}
async function closeApp(d) {
  d.how = await quit(); const t0 = Date.now(); if (!await app.gone(40000)) throw Error('叫它退出以后 40 秒还没退');
  d.quitSeconds = Math.round((Date.now() - t0) / 100) / 10; await sleep(1200); d.left = await app.left();
  return d.how + '，' + d.quitSeconds + ' 秒退干净' + (d.left.length ? '，但是还剩 ' + d.left.length + ' 个自己的进程没收走' : '，没有留下自己的进程');
}

// ================= 走 =================
await walk.step('open', '打开软件，主窗口出来', async d => {
  const t0 = Date.now(); await app.launch('direct');
  const pg = await app.find([CHOOSE, LITE, CLASSIC].map(x => '(' + x + ')').join('||'), 50000, '主窗口的页面');
  d.seconds = Math.round((Date.now() - t0) / 100) / 10; await sleep(1500);
  d.page = await pg.eval('({url:location.href.split("/").slice(-2).join("/"),w:innerWidth,h:innerHeight,words:document.body.innerText.slice(0,300)})');
  return '用了 ' + d.seconds + ' 秒，窗口里能看见内容。';
}, { ms: 60000 });

await walk.step('welcome', '第一次打开的几屏：选界面、先不接 AI', async d => {
  let pg = await app.find([CHOOSE, LITE, CLASSIC].map(x => '(' + x + ')').join('||'), 20000, '主窗口的页面'); const did = [];
  if (await pg.eval('!!(' + CHOOSE + ')')) { d.shot = await walk.snap('选界面'); await pg.click('#pick-lite', { name: '简洁界面' }); did.push('选了简洁界面'); pg = await app.find(LITE, 40000, '新界面画好'); }
  if (!await pg.eval('!!(' + LITE + ')')) { await pg.click('.lite-switch', { ms: 15000, name: '新界面' }); did.push('停在完整界面上，点了「新界面」'); pg = await app.find(LITE, 40000, '新界面画好'); }
  await pg.until("document.body.innerText.trim().length>20&&(!!document.querySelector('[data-act=aiskip]')||!!document.querySelector('#homeHero'))", 20000, '接 AI 那一页或首页');
  if (await pg.sees('.aiask [data-act=aiself]')) { d.ask = await walk.snap('接AI'); await pg.click('.aiask [data-act=aiself]', { name: '我自己填' }); await pg.until("!!document.querySelector('.aichip')", 30000, '各家 AI 的清单'); did.push('没让它查电脑上的 AI'); }
  if (await pg.sees('[data-act=aiskip]')) { await pg.click('[data-act=aiskip]', { name: '先跳过' }); did.push('点了先跳过'); }
  await pg.until("!!document.querySelector('#homeHero')&&document.querySelector('#dock').style.display!=='none'", 20000, '首页');
  for (let i = 0; i < 12; i++) { if (await pg.sees('#tl-hide')) { await pg.tidy(); did.push('看过了统计说明'); break; } await sleep(500); }
  return (did.join('，') || '以前走过这几屏，直接到了首页') + '，到了首页。';
}, { ms: 100000, need: ['open'] });

await walk.step('project', '新建项目', async d => {
  let pg = app.now;
  // 简洁界面里没接 AI 就建不了项目（说一句话才建），所以从左上角换到完整界面，点它的「新建项目」
  if (await pg.eval('!!(' + LITE + ')')) { await pg.click('#classicBtn', { name: '换回旧界面' }); honest('还没接 AI 时，简洁界面自己建不了空项目，新建项目这一步是换到完整界面点的。'); }
  pg = await app.find(CLASSIC, 40000, '完整界面画好'); await sleep(800);
  if (!await pg.sees('#new-project-btn')) await pg.click('#nav-home', { name: '首页' });
  await pg.click('#new-project-btn', { ms: 20000, name: '新建项目' });
  if (!await pg.until("!!document.querySelector('#np-name')", 6000, '新建项目的框').catch(() => false)) {   // 首页的横幅晚到一步，版面下移，偶尔点空
    app.notes.push('第一次点「新建项目」没弹出框，又点了一次。'); await pg.click('#new-project-btn', { name: '新建项目' });
  }
  await pg.fill('#np-name', name, { name: '项目名字' });
  d.where = await pg.eval("document.querySelector('.np-where')?.innerText||''"); await pg.click('.np-sheet .mp-yes', { name: '创建' });
  const s = await pg.until(`(()=>{const s=creatorPage.getSnapshot(),e=document.querySelector('.np-err:not(.hidden)');if(e&&e.innerText)return {bad:e.innerText};return s&&s.name===${JSON.stringify(name)}&&!document.querySelector('#project-page').classList.contains('hidden')?{folder:s.folder}:null;})()`, 60000, '项目建好');
  if (s.bad) throw Error('软件说没建成：' + s.bad);
  folder = s.folder; d.folder = folder; starter = files(folder); if (!fs.existsSync(folder)) throw Error('说建好了，但是磁盘上没有 ' + folder);
  await sleep(800); return '建好了「' + name + '」，文件夹在 ' + folder.replace(os.homedir(), '~') + '。';
}, { ms: 110000, need: ['welcome'] });

await walk.step('enter', '回到简洁界面，点「剪辑」进剪辑页', async (d, rec) => {
  let pg = app.now;
  try {
    await pg.click('.lite-switch', { ms: 15000, name: '新界面' }); pg = await app.find(LITE, 40000, '新界面画好');
    if (!await pg.until(`!!document.querySelector('#headT')&&document.querySelector('#headT').textContent.includes(${JSON.stringify(name)})`, 12000, '项目名').catch(() => false)) await pg.click(railItem, { ms: 15000, name: '左栏的项目' });
    await pg.until("!document.querySelector('#cut-go').disabled", 15000, '「剪辑」按钮能点'); d.lite = await walk.snap('项目里');
    pg = await openCut(pg); d.behind = /behind=1/.test(pg.url);
  } catch (e) {   // 简洁界面这条路不通：完整界面里也有「剪辑」，照实记下，后面接着走
    if (/不再动手/.test(e.message)) throw e;
    pg = await app.find([LITE, CLASSIC].map(x => '(' + x + ')').join('||'), 15000, '软件的页面'); if (await pg.eval('!!(' + LITE + ')')) { await pg.click('#classicBtn', { name: '换回旧界面' }); pg = await app.find(CLASSIC, 30000, '完整界面画好'); }
    if (!await pg.sees('#cut-btn')) await pg.click({ sel: '#rail-projects button, #recent-projects button, #recent-projects .ep', text: name }, { name: '项目' });
    await pg.click('#cut-btn', { ms: 20000, name: '剪辑' }); await app.find(CUT, 40000, '剪辑页打开'); rec.goOn = true;
    return { ok: false, say: '从简洁界面进剪辑页没走通（' + e.message + '），改从完整界面进来了，后面接着走。' };
  }
  const s = await look(pg); d.ep = s.ep; if (!folder) folder = s.folder;
  return '剪辑页打开了，是空的「' + s.ep + '」。';
}, { ms: 130000, need: ['project'] });

let card = '';   // 素材栏里那张卡
await walk.step('import', '把试片拖进素材栏', async (d, rec) => {
  const pg = app.now, find = `(()=>{const c=[...document.querySelectorAll('.cut-card[data-rel]')].find(c=>c.dataset.rel.split('/').pop().normalize('NFC')===${JSON.stringify(clipName.normalize('NFC'))});return c?c.dataset.rel:'';})()`;
  let bad = '';
  try {
    await pg.drop([clip], '.cut-lib'); await pg.until("!!document.querySelector('.cut-bring:not(.hidden) .accent')||!!(" + find + ')', 12000, '「复制进来」那一问');
    d.asked = await pg.eval("document.querySelector('.cut-bring')?.innerText||''"); if (await pg.sees('.cut-bring .accent')) await pg.click('.cut-bring .accent', { name: '复制进来' });
    card = await pg.until(find, 25000, '素材栏里出现试片');
  } catch (e) { if (/不再动手/.test(e.message)) throw e; bad = e.message; }
  if (bad) {   // 拖放没成：把文件直接放进项目文件夹，等素材栏自己认出来。这不是用户的走法，这一步算没走通，后面接着走
    d.said = await pg.eval("document.querySelector('.cut-bring')?.innerText||''"); const to = path.join(folder, '加进来的素材'); fs.mkdirSync(to, { recursive: true }); fs.copyFileSync(clip, path.join(to, clipName));
    card = await pg.until(find, 20000, '素材栏自己认出项目文件夹里的试片'); rec.goOn = true;
    return { ok: false, say: '拖进来没成（' + bad + '）。改成直接把文件放进项目文件夹，素材栏认出来了，后面接着走。' };
  }
  d.rel = card; if (fs.statSync(path.join(folder, ...card.split('/'))).size !== fs.statSync(clip).size) throw Error('复制进项目的那一份大小不对');
  await pg.until(`[...document.querySelectorAll('.cut-card[data-rel]')].some(c=>c.dataset.rel===${JSON.stringify(card)}&&c.querySelector('.cut-thumb img, .cut-nothumb'))`, 10000, '小图').then(async () => { d.thumb = await pg.eval(`!![...document.querySelectorAll('.cut-card[data-rel]')].find(c=>c.dataset.rel===${JSON.stringify(card)}).querySelector('.cut-thumb img')`); }, () => { d.thumb = false; });
  return '试片复制进了项目的「' + card.split('/')[0] + '」，素材栏里看得见' + (d.thumb ? '，小图也有。' : '，不过没有小图。');
}, { ms: 75000, need: ['enter'] });

await walk.step('place', '双击素材，放上时间线', async d => {
  const pg = app.now; await pg.click({ sel: '.cut-card[data-rel="' + card.replace(/["\\]/g, '\\$&') + '"]' }, { count: 2, name: '试片' });
  let s = await waitLook(pg, s => main(s).length === 1, 25000, '主轨上出现一段'); await pg.key('z', SHIFT); await sleep(700);
  if (!about(length(s), 12, 0.15)) throw Error('放上去的长度是 ' + length(s) + ' 秒，应该是 12 秒');
  s = await waitLook(pg, s => s.settled && !s.missing.length, 20000, '画面读出来'); let c = await canvas(pg); for (const end = Date.now() + 10000; Math.max(...c.m) < 40 && Date.now() < end;) { await sleep(400); c = await canvas(pg); }   // 没有显卡的机器上第一帧要等一会儿
  d.canvas = [c.w, c.h]; d.patch = c.patch;
  if (Math.max(...c.m) < 40) throw Error('播放器里是黑的');
  return '放上去了，12 秒，播放器里有画面。';
}, { ms: 70000, need: ['import'] });

await walk.step('cut', '剪几刀：切两刀、删掉中间一段、剪短开头', async d => {
  const pg = app.now, keys = MAC ? 'Command+B' : 'Ctrl+B';
  await seek(pg, 4); await pg.key('b', CMD); await waitLook(pg, s => main(s).length === 2, 6000, keys + ' 切开成两段');
  await seek(pg, 8); await pg.click('.cut-tool[data-cut-key=split]', { name: '分割' }); let s = await waitLook(pg, s => main(s).length === 3, 6000, '点「分割」切成三段');
  d.three = main(s).map(c => [c.start, c.duration]); d.shot = await walk.snap('切成三段');
  const mid = main(s)[1]; await pg.click({ sel: '.ct-clip[data-id="' + mid.id + '"]', fy: 0.6 }, { name: '中间那一段' }); await waitLook(pg, s => s.sel.includes(mid.id), 4000, '选中中间那一段');
  await pg.key('Backspace'); s = await waitLook(pg, s => main(s).length === 2 && about(length(s), 8, 0.15), 6000, '删掉中间那一段、后面的接上来');
  await seek(pg, 1); await pg.key('q'); s = await waitLook(pg, s => about(length(s), 7, 0.15), 6000, '按 Q 剪掉播放头左边');
  s = await waitLook(pg, s => !s.saving && !!s.file, 10000, '存盘'); d.clips = main(s); d.file = s.file;
  if (!fs.existsSync(path.join(folder, ...s.file.split('/')))) throw Error('说存好了，磁盘上没有 ' + s.file);
  return '第 4 秒用键盘切，第 8 秒点按钮切，删掉中间 4 秒，开头再剪掉 1 秒，剩 7 秒，已经存盘。';
}, { ms: 60000, need: ['place'] });

await walk.step('text', '加一句字幕', async d => {
  const pg = app.now; await seek(pg, 1); await pg.click('.cut-lib-tab[data-k=text]', { name: '文本' }); await pg.click('.cut-lib-new', { name: '默认文本' });
  await waitLook(pg, s => texts(s).length === 1, 6000, '时间线上多出一条文字'); await pg.fill('textarea.ci-text', words, { name: '文字内容' });
  await seek(pg, 2.2); let s = await waitLook(pg, s => texts(s)[0]?.text === words && !s.saving, 10000, '字幕改好、存盘'); d.text = texts(s)[0]; d.settled = await pg.until('CutPage.state().settled', 8000, '画面').catch(() => false);
  const disk = fs.readFileSync(path.join(folder, ...s.file.split('/')), 'utf8'); if (!disk.includes(words)) throw Error('时间线文件里没有这句字幕');
  want = s; return '从第 ' + d.text.start + ' 秒开始放 ' + d.text.duration + ' 秒，写的是「' + words + '」。';
}, { ms: 50000, need: ['cut'] });

await walk.step('undo', '撤回和重做', async d => {
  const pg = app.now, was = await look(pg); if (!want) want = was; const mark = shape(was); let n = 0, s = was;
  while (n < 6 && !(texts(s).length === 0 && about(length(s), 8, 0.15))) { const b = shape(s); await pg.key('z', CMD); s = await waitLook(pg, x => shape(x) !== b, 5000, '第 ' + (n + 1) + ' 次撤回起作用'); n++; }
  if (texts(s).length || !about(length(s), 8, 0.15)) throw Error('撤了 ' + n + ' 次还没回到加字幕、剪开头以前'); d.undone = n; d.shot = await walk.snap('撤回以后');
  for (let i = 0; i < n; i++) { const b = shape(s); await pg.key('z', CMD | SHIFT); s = await waitLook(pg, x => shape(x) !== b, 5000, '第 ' + (i + 1) + ' 次重做起作用'); }
  if (shape(s) !== mark) throw Error('重做回来和原来不一样'); await waitLook(pg, x => !x.saving, 8000, '存盘');
  return '撤回 ' + n + ' 次，字幕没了、开头那 1 秒回来了；再重做 ' + n + ' 次，和撤回以前一模一样。';
}, { ms: 50000, need: ['cut'] });

if (MAC) await walk.step('keyboard', '系统的真键盘：Command+Z 有没有被菜单栏抢走', async d => {
  // 前面的键是从调试口发给页面的，不经过苹果的菜单栏；这里让系统自己敲一次。需要「辅助功能」的许可，没有就只记一笔
  const pg = app.now, was = shape(await look(pg)); const osa = s => run('/usr/bin/osascript', ['-e', s], { ms: 9000 });
  let r = await osa('tell application "System Events" to set frontmost of (first process whose unix id is ' + app.pid + ') to true'); if (!r.ok) return { ok: false, say: '这台机器不让自动程序敲系统键盘，没试成：' + r.why.slice(0, 160) };
  await sleep(500); r = await osa('tell application "System Events" to keystroke "z" using {command down}'); if (!r.ok) return { ok: false, say: '这台机器不让自动程序敲系统键盘，没试成：' + r.why.slice(0, 160) };
  await sleep(1000); const after = shape(await look(pg)); d.undone = after !== was;
  if (d.undone) { await osa('tell application "System Events" to keystroke "z" using {command down, shift down}'); await sleep(1000); d.redone = shape(await look(pg)) === was; for (let i = 0; i < 3 && shape(await look(pg)) !== was; i++) await pg.key('z', CMD | SHIFT); }
  if (shape(await look(pg)) !== was) throw Error('试完没能回到原来的样子');
  return d.undone && d.redone ? '系统键盘敲 Command+Z 撤回了一步，敲 Command+Shift+Z 又回来了。' : { ok: false, say: d.undone ? '系统键盘的 Command+Z 管用，Command+Shift+Z 没有重做。' : '系统键盘敲 Command+Z，剪辑页没有撤回。' };
}, { ms: 40000, need: ['undo'], extra: true });

await walk.step('play', '预览能播：时间在走，画面在变', async d => {
  const pg = app.now, now = await look(pg); if (!want) want = now; await seek(pg, 0.02); await pg.until('CutPage.state().settled', 10000, '第一帧画好'); await pg.click('.cut-play', { name: '播放' });
  await pg.until('CutPage.state().playing', 5000, '开始播放'); const got = []; for (let i = 0; i < 14; i++) { const [s, c] = [await look(pg), await canvas(pg)]; if (!s.playing) break; got.push({ t: s.time, at: Date.now(), c }); await sleep(210); }
  if (got.length < 4) throw Error('一播就停了');
  if ((await look(pg)).playing) await pg.key(' '); await waitLook(pg, x => !x.playing, 5000, '按空格停下'); const wall = (got.at(-1).at - got[0].at) / 1000, ran = got.at(-1).t - got[0].t;
  d.wall = Math.round(wall * 100) / 100; d.ran = Math.round(ran * 100) / 100; d.changed = got.slice(1).filter((g, i) => moved(got[i].c, g.c) > 0.002).length; d.of = got.length - 1; d.back = got.slice(1).some((g, i) => g.t < got[i].t - 0.05);
  await pg.until('CutPage.state().settled', 8000, '停下以后的画面').catch(() => {}); await sleep(300);
  // 停在哪，画布左上角的方块就该是原片那一秒的颜色
  const at = (await look(pg)).time, c = await canvas(pg), src = srcAt(want, at); d.at = at; d.patch = c.patch; d.shows = second(c.patch); d.should = src === null ? null : Math.floor(src + 1e-3);
  if (ran < wall * 0.6) throw Error('过了 ' + d.wall + ' 秒，播放头只走了 ' + d.ran + ' 秒'); if (d.back) throw Error('播放头往回跳过'); if (d.changed < d.of * 0.4) throw Error('时间在走，画面几乎没变（' + d.of + ' 次里变了 ' + d.changed + ' 次）');
  if (src !== null && src % 1 > 0.08 && src % 1 < 0.92 && d.shows !== d.should) throw Error('停在第 ' + at.toFixed(2) + ' 秒，画面是原片第 ' + d.shows + ' 秒的，应该是第 ' + d.should + ' 秒');
  return '播了 ' + d.wall + ' 秒，播放头走了 ' + d.ran + ' 秒，画面一直在变，停下来的那一帧和原片对得上。声音这台机器听不到，要听成片。';
}, { ms: 45000, need: ['cut'] });

let made = '', plan = null;
await walk.step('export', '导出 MP4', async d => {
  const pg = app.now; plan = await look(pg); await pg.click('.cut-export', { name: '导出' }); await pg.until("!!document.querySelector('.cut-ex[open]')", 8000, '导出框'); await pg.fill('.cut-ex[open] input[aria-label="成片名称"]', film, { name: '成片名称' });
  await sleep(2500); const say = sel => pg.eval(`(()=>{const e=document.querySelector('.cut-ex[open] ${sel}');return e&&!e.classList.contains('hidden')?e.innerText.trim():'';})()`);
  d.sum = await say('.cut-ex-sum'); d.cpu = await say('.cut-ex-cpu'); d.why = await say('.cut-ex-why'); d.warn = await say('.cut-ex-warn'); d.shot = await walk.snap('导出框');
  const t0 = Date.now(); await pg.click('.cut-ex[open] .cut-ex-go', { ms: 30000, name: '导出' }); let last = ''; d.progress = [];
  const end = await (async () => { for (;;) { const s = await say('.cut-ex-state'); if (s !== last) { last = s; if (d.progress.length < 40) d.progress.push(s); } if (/^(导出好了|没导出来|已停止导出)/.test(s)) return s; await sleep(400); } })();
  d.seconds = Math.round((Date.now() - t0) / 100) / 10; if (!end.startsWith('导出好了')) throw Error('软件说：' + end.slice(0, 300));
  const dir = path.join(folder, '导出'), f = fs.readdirSync(dir).filter(x => x.normalize('NFC').startsWith(film) && x.endsWith('.mp4')).map(x => path.join(dir, x)).sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs)[0];
  if (!f) throw Error('说导出好了，「导出」文件夹里没有这个文件'); made = f; d.file = path.relative(folder, f); fs.copyFileSync(f, path.join(out, '成片.mp4')); walk.more.film = { copy: '成片.mp4', say: '导出的成片。', pairs: [] };
  return '用了 ' + d.seconds + ' 秒导出 ' + d.file + (d.cpu ? '，这台机器上是用处理器编码的。' : '。');
}, { ms: 150000, need: ['cut'] });

await walk.step('verify', '用 ffprobe 和 ffmpeg 核对成片', async d => {
  const i = d.info = await probe.info(made), long = length(plan), bad = []; d.want = long;
  if (!i.video) bad.push('没有画面'); if (!i.audio) bad.push('没有声音'); if (!about(i.seconds, long, 0.15)) bad.push('长度 ' + i.seconds + ' 秒，应该是 ' + long + ' 秒');
  if (i.video && (i.video.width !== plan.canvas.width || i.video.height !== plan.canvas.height)) bad.push('画面是 ' + i.video.width + 'x' + i.video.height); if (i.video && !about(i.video.fps, plan.canvas.fps, 0.02)) bad.push('帧率是 ' + i.video.fps);
  // 抽几帧：每一段里挑原片整秒过半的地方，方块的颜色要正好是原片那一秒的，整张画面和原片那一帧也要差不多
  const MID = 0.53;   // 不取正好半秒：试片上的数字每 0.1 秒跳一下，差一帧就不是同一个数
  const src = path.join(folder, ...main(plan)[0].media.split('/')), box = [0, 0, 1920, 380], points = [];
  for (const c of main(plan)) for (let k = Math.ceil(c.in - 0.5); k + 0.5 < c.in + c.duration - 0.1; k++) if (k + 0.5 > c.in + 0.1) points.push([c.start + (k + MID - c.in), k + MID]);
  const some = points.filter((_, n) => points.length <= 5 || n % 2 === 0 || n === points.length - 1), marks = []; for (let k = 0; k < 12; k++) marks.push(await probe.patch(src, k + MID)); d.frames = [];
  for (const [t, s] of some) {
    const p = await probe.patch(made, t), near = marks.map((m, k) => [far(m, p), k]).sort((a, b) => a[0] - b[0])[0], A = await probe.pixels(made, t, box, 96, 19), B = await probe.pixels(src, s, box, 96, 19); let diff = 0; for (let k = 0; k < A.length; k++) diff += Math.abs(A[k] - B[k]); diff = Math.round(diff / A.length * 10) / 10;
    d.frames.push({ film: Math.round(t * 100) / 100, source: s, square: near[1], diff }); if (near[1] !== Math.floor(s) || near[0] > 30) bad.push('第 ' + t.toFixed(1) + ' 秒的画面不是原片第 ' + Math.floor(s) + ' 秒那一帧'); else if (diff > 9) bad.push('第 ' + t.toFixed(1) + ' 秒的颜色和原片差得多（' + diff + '）');
  }
  // 字幕：有字幕的那几秒，画面中间多出黑白分明的一片；没字幕的那几秒没有
  const T = texts(plan)[0], inks = async (t, s) => { const b = [360, 400, 1200, 280], A = await probe.pixels(made, t, b, 1200, 280), B = await probe.pixels(src, s, b, 1200, 280); let n = 0; const all = 1200 * 280; for (let k = 0; k < all; k++) if (Math.abs(A[k] - B[k]) > 60) n++; return Math.round(n / all * 10000) / 100; };
  if (T) { const on = points.find(p => p[0] > T.start + 0.2 && p[0] < T.start + T.duration - 0.2), off = points.find(p => p[0] > T.start + T.duration + 0.2 || p[0] < T.start - 0.2);
    d.ink = { on: on && await inks(...on), off: off && await inks(...off) }; if (on && d.ink.on < 0.4) bad.push('有字幕的那几秒看不出字'); if (off && d.ink.off > 0.3) bad.push('没字幕的那几秒中间多了东西'); }
  const [a, b] = [await probe.loud(made), await probe.loud(src)]; d.loud = { film: a, source: b };
  if (a.mean === null || a.mean < -50) bad.push('声音几乎是静音（平均 ' + a.mean + ' dB）'); else if (b.mean !== null && Math.abs(a.mean - b.mean) > 8) bad.push('声音大小和原片差了 ' + Math.round(Math.abs(a.mean - b.mean)) + ' dB');
  const pairs = []; for (const [n, [t, s]] of [points[0], points[Math.floor(points.length / 2)], points.at(-1)].entries()) { const f = '核对_' + (n + 1) + '.jpg'; const r = await probe.pair(src, s, made, t, path.join(out, f)); if (r.ok) pairs.push(f); }
  const say = i.seconds.toFixed(2) + ' 秒，' + (i.video ? i.video.width + 'x' + i.video.height + '，每秒 ' + i.video.fps + ' 帧，' + i.video.codec : '没有画面') + '，声音平均 ' + a.mean + ' dB';
  walk.more.film = { copy: '成片.mp4', pairs, say: '导出的成片：' + say + '。' + (i.video?.encoder ? '编码器是 ' + i.video.encoder.replace(/^Lavc\S*\s*/, '') + '。' : '') };
  if (bad.length) throw Error(bad.join('；') + '。实际是 ' + say); return say + '。抽了 ' + some.length + ' 帧，每一帧都是该在那里的画面' + (T ? '，字幕也在。' : '。');
}, { ms: 90000, need: ['export'] });

await walk.step('watch', '在软件里打开成片', async d => {
  const pg = app.now; await pg.click({ sel: '.cut-ex[open] .cut-ex-go', text: '打开成片' }, { name: '打开成片' });
  d.play = await pg.until("(()=>{const v=document.querySelector('video.pv-video');return v&&v.videoWidth>0&&v.currentTime>0.4?{w:v.videoWidth,h:v.videoHeight,t:v.currentTime,d:v.duration}:null;})()", 15000, '成片在软件里放起来'); await sleep(400);
  return '软件自己的预览里放得出来，' + d.play.w + 'x' + d.play.h + '，' + Math.round(d.play.d * 10) / 10 + ' 秒。';
}, { ms: 30000, need: ['export'], extra: true });

await walk.step('close', '关掉软件', async d => {
  let pg = app.now;   // 先把开着的预览、导出框收起来，回到对话那一页，再退出
  for (let i = 0; i < 3 && await pg.eval("!!document.querySelector('.pv-x')?.offsetParent||!!document.querySelector('dialog[open]')").catch(() => false); i++) { if (await pg.sees('.pv-x')) await pg.click('.pv-x', { name: '关掉预览' }); else if (await pg.sees('.cut-ex[open] .cut-ex-cancel')) await pg.click('.cut-ex[open] .cut-ex-cancel', { name: '关闭' }); else await pg.key('Escape'); await sleep(400); }
  if (await pg.sees('.lite-switch')) { try { pg = await backToTalk(pg); d.back = await walk.snap('回到对话'); } catch (e) { if (/不再动手/.test(e.message)) throw e; app.notes.push('点「回到对话」没回去：' + e.message); } }
  return await closeApp(d);
}, { ms: 100000, need: ['project'] });

await walk.step('reopen', '再打开，项目和剪过的都还在', async d => {
  if (app.alive()) { await app.end(); app.notes.push('上一次没正常关掉，强制关了再开。'); }
  // 苹果上这一次交给系统去开，和用户双击图标是同一条路；系统不肯开就直接起
  let via = 'direct'; if (MAC) try { await app.launch('open', quiet); via = 'open'; } catch (e) { app.notes.push(e.message + ' 改成直接起主程序。'); } if (via === 'direct') await app.launch('direct'); d.via = via;
  let pg = await app.find([CHOOSE, LITE, CLASSIC].map(x => '(' + x + ')').join('||'), 50000, '主窗口的页面'); if (!await pg.eval('!!(' + LITE + ')')) throw Error('重开以后没进简洁界面');
  await pg.until('!!document.querySelector(' + JSON.stringify(railItem) + ')', 20000, '左栏里有这个项目'); d.home = await walk.snap('重开以后');
  await pg.click(railItem, { ms: 15000, name: '左栏的项目' }); await pg.until("!document.querySelector('#cut-go').disabled", 20000, '项目打开');
  pg = await openCut(pg); const s = await waitLook(pg, x => main(x).length > 0, 20000, '上次剪的那一集'); d.ep = s.ep;
  if (want && shape(s) !== shape(want)) throw Error('项目在，时间线和关掉以前不一样：' + shape(s).slice(0, 200)); await pg.until('CutPage.state().settled', 12000, '画面').catch(() => {});
  return (via === 'open' ? '这次是交给系统打开的，和双击图标一样。' : '') + '左栏里有这个项目，点进去，' + (want ? '剪好的 ' + main(s).length + ' 段和字幕一模一样。' : '时间线还在。');
}, { ms: 130000, need: ['project', 'cut'] });

// ================= AI 成员：用假的程序走通整条路 =================
if (fake && fs.existsSync(fake)) {
  honest('AI 那几步用的是假的 AI 程序，只证明找得到程序、开得了工、收得回话、写得出文件，没有用真的 AI 试过。');
  const ask = '看一眼这段试片，写一份说明存进项目里。', stand = path.join(out, '假AI'); let began = 0, home = '';
  // 从 Windows 提交的检出里没有「能执行」这一位：抄一份出来再给，不动检出。家目录也换成空的，不碰真的 ~/.claude、~/.codex
  fs.mkdirSync(path.join(stand, 'bin'), { recursive: true });
  for (const f of fs.readdirSync(fake)) { const from = path.join(fake, f), to = path.join(stand, 'bin', f); if (fs.statSync(from).isFile() && !f.endsWith('.md')) { fs.copyFileSync(from, to); fs.chmodSync(to, 0o755); } }
  const calls = path.join(stand, 'calls.jsonl'), standEnv = { PATH: path.join(stand, 'bin') + path.delimiter + (MAC ? SHORT : process.env.PATH), CLAUDE_CONFIG_DIR: path.join(stand, 'claude'), CODEX_HOME: path.join(stand, 'codex'), FAKE_CLI_LOG: calls };
  const called = () => { try { return fs.readFileSync(calls, 'utf8').trim().split('\n').slice(-12); } catch { return []; } };   // 软件到底叫没叫它，看这一份
  await walk.step('ai-find', '接上 AI：让软件自己找电脑上装的程序', async d => {
    if (app.pid && app.alive()) { await quit(); if (!await app.gone(40000)) await app.end(); } await sleep(500); await app.launch('direct', standEnv);
    let pg = await app.find('(' + LITE + ')||(' + CLASSIC + ')||(' + CHOOSE + ')', 50000, '主窗口的页面'); if (await pg.eval('!!(' + CHOOSE + ')')) { await pg.click('#pick-lite', { name: '简洁界面' }); pg = await app.find(LITE, 40000, '新界面画好'); }
    if (!await pg.eval('!!(' + LITE + ')')) { await pg.click('.lite-switch', { ms: 15000, name: '新界面' }); pg = await app.find(LITE, 40000, '新界面画好'); }
    if (!await pg.sees('[data-act=aiskip]')) {   // 上次跳过了接 AI：在首页拖进试片、说一句，它会说还没接上，点「去接 AI」
      await pg.click('#homeBtn', { ms: 15000, name: '首页' }); await pg.until("!!document.querySelector('#homeHero')", 10000, '首页'); await pg.drop([clip], '#stage'); await pg.until("!!document.querySelector('#staged .sfile')", 8000, '试片放到输入框上面');
      await pg.fill('#say', ask, { name: '输入框' }); await pg.click('#send', { name: '发送' }); began = Date.now();
      const r = await pg.until("document.querySelector('[data-act=goconnect]')?'connect':document.querySelector('.rp-item.sel')&&[...document.querySelectorAll('#col .vi .said')].some(e=>e.innerText.trim()&&!e.closest('.oops'))?'sent':''", 45000, '「还没接上 AI」那一句，或者直接开工'); d.first = r;
      if (r === 'sent') return '电脑上的 AI 程序它已经认得，说完一句直接开工了。';
      d.said = await walk.snap('还没接上AI'); await pg.click('[data-act=goconnect]', { name: '去接 AI' });
    }
    if (await pg.sees('#oth-no')) await pg.tidy();
    await pg.click('[data-act=aifind]', { ms: 15000, name: '帮我找找' }); let got = null, still = 0;
    for (const end = Date.now() + 60000; Date.now() < end;) {   // 找的时候清单还是旧的：有能用的就算找完；一直没有的话，不转圈以后再多等 12 秒
      if (await pg.sees('#oth-no')) { await pg.tidy(); still = 0; }   // 「要不要装进别家 AI」那一页会整页换上来，不关掉读不到清单
      got = await pg.eval("(()=>{const l=[...document.querySelectorAll('.aichip')];return {busy:!l.length||!!document.querySelector('.aidetail .spin,.asklater,.aiask'),all:l.map(b=>b.innerText.trim()),ready:l.filter(b=>b.querySelector('.sd.ready')).map(b=>b.dataset.v)};})()");
      if (!got.busy && got.ready.length) break; if (got.busy) still = 0; else if (!still) still = Date.now(); else if (Date.now() - still > 12000) break; await sleep(300);
    }
    d.ready = got.ready; d.all = got.all; d.found = await walk.snap('找到的AI'); d.calls = called(); if (!got.ready.length) throw Error('放在 PATH 里的程序一个都没认成能用的，页面上写着：' + (await pg.eval("document.querySelector('.aidetail')?.innerText||''")).slice(0, 200));
    const use = ['claude', 'codex'].find(x => got.ready.includes(x)) || got.ready[0]; d.use = use; await pg.click('.aichip[data-v="' + use + '"]', { name: use }); await pg.click('#ai-use', { ms: 15000, name: '就用它' });
    for (let i = 0; i < 80; i++) { if (await pg.sees('#oth-no')) await pg.tidy(); if (await pg.eval("document.querySelector('#dock').style.display!=='none'")) return '找到了 ' + got.ready.length + ' 家能用的，选了 ' + use + '，接上了。'; await sleep(400); }
    throw Error('点了「就用」没往下走：' + (await pg.eval("document.querySelector('.aidetail')?.innerText||''")).slice(0, 200));
  }, { ms: 170000, need: ['open'] });

  await walk.step('ai-talk', '对小薇说一句话，对话里有回话', async d => {
    const pg = app.now; if (!began) began = Date.now();
    if (!await pg.until("!!document.querySelector('.rp-item.sel')", 12000, '项目').catch(() => false)) {   // 接好以后会接着把刚才那句发出去；没发的话自己再点一次
      if (!await pg.sees('#staged .sfile')) { await pg.drop([clip], '#stage'); await pg.until("!!document.querySelector('#staged .sfile')", 8000, '试片放到输入框上面').catch(() => {}); }
      if (!await pg.eval("document.querySelector('#say').value.trim()")) await pg.fill('#say', ask, { name: '输入框' }); await pg.click('#send', { name: '发送' });
      await pg.until("!!document.querySelector('.rp-item.sel')", 40000, '软件自己建好项目');
    }
    home = d.folder = await pg.eval("document.querySelector('.rp-item.sel').dataset.proj"); d.asked = ask;
    const r = await pg.until("(()=>{const bad=document.querySelector('#col .oops'),q=document.querySelector('#col [data-kind=question]'),l=[...document.querySelectorAll('#col .vi .said')].filter(e=>!e.closest('.oops')&&e.innerText.trim()).map(e=>e.innerText.trim());return bad?{bad:bad.innerText}:l.length||q?{said:l,q:q?q.innerText:''}:null;})()", 90000, '小薇回话');
    d.calls = called(); if (r.bad) throw Error('对话里出来的是一句报错：' + r.bad.slice(0, 300)); d.said = r.said; await sleep(1200); return '软件自己建了项目，小薇回了话：「' + (r.said.at(-1) || r.q).replace(/\s+/g, ' ').slice(0, 80) + '」。';
  }, { ms: 140000, need: ['ai-find'] });

  await walk.step('ai-file', '项目里多了它写的文件', async d => {
    const end = Date.now() + 45000; let got = []; for (;;) { got = files(home).filter(f => !starter.includes(f)); if (got.length || Date.now() > end) break; await sleep(500); } d.files = got; d.material = fs.existsSync(path.join(home, '加进来的素材', clipName));
    if (!got.length) throw Error('等了 45 秒，项目文件夹里没有它写的文件'); if (!d.material) app.notes.push('拖进来的试片没有在这个项目的「加进来的素材」里。'); return '多了 ' + got.slice(0, 3).join('、') + (got.length > 3 ? ' 等 ' + got.length + ' 个文件' : '') + (d.material ? '，拖进来的试片也复制进去了。' : '。');
  }, { ms: 60000, need: ['ai-talk'] });
} else if (!has('no-ai')) honest('这一趟没有走 AI 成员那一段：没找到假的 AI 程序。');

// ================= 收尾 =================
if (app.alive() && app.pid) await walk.step('bye', '最后再关一次', closeApp, { ms: 55000, extra: true });
walk.over = true; await app.end(); walk.more.left = MAC || process.platform === 'linux' ? await app.left() : [];
const r = walk.write(); walk.log(r.ok ? '全部走通' : '没走通的：' + r.failed.join('、'), '｜', path.join(out, 'index.html'));
process.exit(r.ok ? 0 : 1);
