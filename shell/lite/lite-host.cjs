// 两套界面并存的主进程这一半：决定开哪一页、切换、新界面坏了退回旧界面、「没有项目也能直接开口」。
// 两套界面用同一个窗口、同一个预载入（preload.cjs 的 creator）、同一个桥接和核心，所以切换只是换页，成员在干的活不受影响（活在主进程和核心里，不在页面里）。
// 旧界面的页面、样式、脚本一个字没改；旧界面里那个「新界面」小按钮是这里在旧页面加载完以后插进去的（injectSwitch），不在旧文件里。
'use strict';
const fs = require('node:fs'), path = require('node:path');
const mode = require('./ui-mode.cjs'), names = require('./project-name.cjs'), workKind = require('./work-kind.cjs');
const bringWords = require('../bring.cjs'), {thumbable} = require('../thumbs.cjs'), presetIpc = require('../preset-ipc.cjs'), defaultTeam = require('../default-team.cjs');

const {mayLeave} = require('../second-page.cjs');
const PAGES = {classic: 'index.html', lite: 'lite/index.html', choose: 'lite/choose.html'};
const READY_MS = 15000;   // 新界面这么久还没说「画好了」，当它坏了
// 小按钮的样式和新界面标题栏里小房子、「换回旧界面」是同一份文件（lite/top-switch.css），两边长得一样、在同一个位置；注释去掉再插
const CHIP_CSS = (() => { try { return fs.readFileSync(path.join(__dirname, 'top-switch.css'), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '').trim(); } catch { return ''; } })();
// 从新界面跳进剪辑页、白模页时，旧界面外面那圈收成新界面的样子（只在这时插，旧界面自己点进去的不插）：左栏（首页、项目总览、额度、浏览器、设置）和标题栏右边的
// 成员动态、待你处理收起来，它们点了都会留在旧界面里；首页、项目对话页、额度页、设置页一律不露（返回时旧界面会先切回项目对话页，接着就换回新界面，不闪一下）。
// 只动旧界面的外框（.app 的列、.rail、.su-live、那四页的容器），不碰剪辑页、白模页里面的任何东西
const FRAME_CSS = '.app{grid-template-columns:0 1fr!important}.app>.rail{display:none!important}.titlebar .su-live{display:none!important}'
  + '#home-page,#project-page,#usage-page,#settings-page{visibility:hidden!important}';
// 新界面的字（lite/界面文字.js，原型那边生成的唯一一份）：标题栏按钮和它旁边的状态也从这里取
const TEXT = (() => { try { const s = fs.readFileSync(path.join(__dirname, '界面文字.js'), 'utf8'); return JSON.parse(s.slice(s.indexOf('{'), s.lastIndexOf('}') + 1)); } catch { return {}; } })();
const word = (k, d) => typeof TEXT[k] === 'string' && TEXT[k] ? TEXT[k] : d;
// 插进旧界面标题栏的小按钮：找不到标题栏就什么都不做。点它换到新界面。从新界面跳进剪辑页、白模页来的，字写「回到对话」，
// 旁边再放一句 Viola 现在怎样（在干活、等你回一句；停着不写），每 3 秒读一次 creator.state()（只读状态，不读对话），页面看不见时不读。
// 从新界面跳进来的（stat 有值）：「回到对话」前面再放一颗和新界面同样的小房子，点了回新界面的首页
const HOUSE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 11.5 12 5l8 6.5V19a1 1 0 0 1-1 1h-4.5v-5h-5v5H5a1 1 0 0 1-1-1z"/></svg>';
const chipJs = (text, stat) => `(()=>{if(document.querySelector('.lite-switch'))return;const host=document.querySelector('.tb-left')||document.querySelector('.titlebar');if(!host||!window.creator||!window.creator.lite)return;
${stat ? `const h=document.createElement('button');h.type='button';h.className='lite-house';h.innerHTML=${JSON.stringify(HOUSE_SVG)};h.title=${JSON.stringify(word('top.homeTip', '回到首页'))};h.setAttribute('aria-label',h.title);h.onclick=()=>window.creator.lite.setUi('lite','home');host.appendChild(h);` : ''}
const b=document.createElement('button');b.type='button';b.className='lite-switch';b.textContent=${JSON.stringify(text)};b.title=${JSON.stringify(stat ? word('work.backTip', '回到这条片子的对话页，进度不会丢') : word('lite.chipTip', '换成更简单的新界面，正在干的活不会停'))};b.onclick=()=>window.creator.lite.setUi('lite');host.appendChild(b);
${stat ? `const s=document.createElement('span');s.className='lite-stat';host.appendChild(s);const W=${JSON.stringify(stat)};
const look=()=>{if(document.hidden||!s.isConnected)return;Promise.resolve(window.creator.state&&window.creator.state()).then(r=>{const p=r&&(r.project||(r.state&&r.state.project))||{};
s.className='lite-stat'+(p.code==='needs_you'?' wait':'');s.textContent=p.code==='working'?W.work:p.code==='needs_you'?W.wait:'';},()=>{});};look();setInterval(look,3000);` : ''}})()`;
const CHIP_JS = chipJs(word('lite.chipNew', '新界面'));
const BACK_JS = () => chipJs(word('work.back', '回到对话'), {work: word('peek.work', '正在剪'), wait: word('peek.wait', '等你回一句')});
// 在旧界面里进剪辑页（cut-btn → #cut-page）、白模页（previs-btn → #previs-page）：等旧页面画好、打开那个项目、点它自己的入口按钮，和用户手点一样。
// 回 ok 以前核实两件事：旧界面开着的确实是这个项目（openRecent 打不开时只在旧页面里提示、不抛错，不核实会点进别的项目的剪辑页），点完那一页真的显示出来了
const PAGE_BUTTON = {cut: 'cut-btn', previs: 'previs-btn'}, PAGE_ID = {cut: 'cut-page', previs: 'previs-page'};
// 旧界面第一次进某一页会弹那一页的功能说明框（shell/ui/feature-help.js，已读记在页面本地存储 'creator.featureHelp.v1.<功能>'）。从新界面点「剪辑」「白模」进来的新用户不弹：
// 点入口之前把这一页记成已读（只这一页，只写这一个键，不改旧界面的页面文件）。旧界面自己点进去的行为不变；设置里的功能目录仍能再看。
// 点了这一页没出来（回 ok:false）时把这次写的已读撤掉，原来就记过的不动，用户以后在旧界面第一次进去照样看得到说明框。
// 键名前缀和功能说明框那边是同一个字符串，tests/lite-host.test.cjs 对着 feature-help.js 的源码核
const HELP_SEEN_PREFIX = 'creator.featureHelp.v1.';
const gotoJs = (page, folder) => `(async()=>{const sleep=ms=>new Promise(r=>setTimeout(r,ms));
for(let i=0;i<2000&&!(window.pageReady===true&&window.creatorPage);i++)await sleep(10);
if(!window.creatorPage)return {ok:false,why:'旧界面没画出来'};
const f=${JSON.stringify(folder)},at=()=>{const s=creatorPage.getSnapshot();return !!s&&s.folder===f;};
if(!at())await creatorPage.openRecent(f);
for(let i=0;i<500&&!at();i++)await sleep(10);
if(!at())return {ok:false,why:'这个项目没能在旧界面里打开'};
creatorPage.page('project');
const id=${JSON.stringify(PAGE_BUTTON[page])},pg=${JSON.stringify(PAGE_ID[page])};let b=null,ready=false;
for(let i=0;i<1200&&!ready;i++){b=document.getElementById(id);ready=!!b&&!b.classList.contains('hidden')&&!b.hidden&&!b.disabled&&b.offsetParent!==null;if(!ready)await sleep(10);}
if(!ready)return {ok:false,why:!b?'旧界面里没有这一页的入口':b.classList.contains('hidden')||b.hidden?'这一页现在关着，先去设置「项目」里打开时间线开关再进':'这一页的入口现在点不了'};
const hk=${JSON.stringify(HELP_SEEN_PREFIX + page)};let had=null;try{had=localStorage.getItem(hk);localStorage.setItem(hk,'1');}catch(e){}
b.click();
const seen=()=>{const e=document.getElementById(pg);return !!e&&!e.classList.contains('hidden')&&e.offsetParent!==null;};
for(let i=0;i<600&&!seen();i++)await sleep(10);
if(seen()&&at())return {ok:true};
if(had===null)try{localStorage.removeItem(hk);}catch(e){}
return {ok:false,why:'点了入口，这一页没有出来'};})()`;
// 进旧界面的主页（新界面标题栏的「主页」）：旧主页原样，只是叫它显示主页
const HOME_JS = `(async()=>{const sleep=ms=>new Promise(r=>setTimeout(r,ms));
for(let i=0;i<100&&!(window.creatorPage&&window.pageReady);i++)await sleep(100);
if(!window.creatorPage)return {ok:false,why:'旧界面没有起来'};
creatorPage.page('home');
const seen=()=>{const e=document.getElementById('home-page');return !!e&&!e.classList.contains('hidden')&&e.offsetParent!==null;};
for(let i=0;i<60&&!seen();i++)await sleep(100);
return seen()?{ok:true}:{ok:false,why:'主页没有出来'};})()`;
// 离开旧界面前让剪辑页、白模页把防抖里还没存的改动落盘（它们自己的 leave 会 flush），再等一下存完
const LEAVE_JS = `(async()=>{let saved=null;try{if(window.CutPage&&CutPage.leave)CutPage.leave();if(window.PrevisPage&&PrevisPage.leave)saved=PrevisPage.leave();}catch(e){}
const all=[saved,window.CutPage&&CutPage.act&&CutPage.act.flush?CutPage.act.flush():null];await Promise.race([Promise.allSettled(all),new Promise(r=>setTimeout(r,5000))]);if(window.PrevisPage)await new Promise(r=>setTimeout(r,400));return true;})()`;
// 藏回后面以前：不再盯着「一切回首页就换回新界面」
const DISARM_JS = `(()=>{if(window.__liteBack){window.__liteBack.disconnect();window.__liteBack=null;}return true;})()`;
// 影响旧界面长相、存在页面里的几样设置：备着的那一页是早先加载的，露出来以前对一下，变过就重新加载
const LOOK_JS = `JSON.stringify(['creator-theme','creator-palette','creator-figure-motion','creator-view'].map(k=>localStorage.getItem(k)))`;
// 从新界面跳进剪辑页、白模页以后：旧界面一切回首页、项目对话页、额度页、设置页（剪辑页、白模页的「返回」走的是切回项目对话页，
// 剪辑页里点开的审片、出片记录、定时这几页返回也是），就换回新界面、回到刚才那个项目。只看这四页的容器显没显示，不碰剪辑页、白模页的文件。
// 进页面那一步（gotoJs）自己也会先切到项目对话页，所以等 gotoJs 回 ok 以后才挂上
const OUT_PAGES = ['home-page', 'project-page', 'usage-page', 'settings-page'];
const ARM_JS = `(()=>{if(window.__liteBack)return true;const ids=${JSON.stringify(OUT_PAGES)};
const out=()=>ids.some(id=>{const e=document.getElementById(id);return !!e&&!e.classList.contains('hidden');});
let gone=false;const go=()=>{if(gone||!out())return;gone=true;Promise.resolve(window.creator.lite.setUi('lite')).catch(()=>{gone=false;});};
const mo=new MutationObserver(go);ids.forEach(id=>{const e=document.getElementById(id);if(e)mo.observe(e,{attributes:true,attributeFilter:['class']});});
window.__liteBack=mo;go();return true;})()`;
// 首页四个模式（home-modes.js）：从首页发出去的话带着模式（在项目里说的话不带）。给 Viola 的话后面加一句这个模式怎么做；
// 这句话新建了项目时，在默认那组插件上再开这个模式要用的（默认项目没开 anim、gen、mcp）。只加不减，开不成不挡这句话
const HOME_MODES = {
  mix: {plugins: ['anim', 'gen', 'mcp']},
  cut: {plugins: ['anim']},
  anim: {plugins: ['anim']},
  gen: {plugins: ['gen', 'mcp']},
};
const COPY_CONFIRM_BYTES =500 * 1024 * 1024;   // 项目外的文件加起来超过这么多，先问用户再复制

function clean(e) { return String(e && e.message || e || '').replace(/^Error invoking remote method '[^']*': /, '').replace(/^(\w*Error: )+/, ''); }

// deps：ipcMain、win()、userData、checking、isTrusted、dir（shell 文件夹）、bridge、open、projectSteps、projectsDir、madeFolders、bring、createProject、log
function install(deps) {
  const {ipcMain, userData, isTrusted, dir, bridge, bring, createProject, madeFolders, projectSteps} = deps;
  const win = deps.win, log = deps.log || (() => {});
  const fsx = deps.fs || fs;
  // 说话框旁「预设」点的那一个：页面只交编号，这里对着软件自带的清单（presets/预设/，和旧界面同一份）认，认不出就不发
  const presets = deps.presets || (() => presetIpc.list(path.join(dir, '..', 'presets', '预设')));
  let current = null, token = 0, readyTimer = null, readyAt = 0, queue = Promise.resolve(), jump = false, copying = null, jumpError = null;
  let liteLoads = 0;   // 这次启动新界面加载过几次：第 1 次是「打开软件」，页面照设置决定先到首页还是最近的项目；以后（从旧界面、剪辑页切回来）回到原来的项目
  // 从新界面跳进旧界面那两页时记下回哪：armed 是进页面成功了、返回会换回新界面；back 是换回新界面时页面要回到的地方（那个项目，或点小房子时的首页）
  let armed = false, back = null;
  // switching：正在换页（离开旧页面前先等剪辑页、白模页存盘，再加载）。这时再来的换页请求（双击小房子、点了「返回」又点小房子）不再换一次，
  // 只有点了小房子时把要回的地方改成首页。jumpSeq：每次跳进剪辑页、白模页领一个号，用户换页、再跳一次都会把号往前推；跳页等旧页面回话回来时号对不上，这次就作废
  let switching = null, jumpSeq = 0;
  let loaded = 0, entering = 0;   // loaded：哪一次加载（token）已经完了；entering：正在进剪辑页、白模页。双击进来的工程文件要等页面停稳了才交给它（steady）
  // 备在后面的那一页（second-page.cjs）：没有、用不了时是 null，照原来整页换
  const second = () => { const s = deps.second && deps.second(); return s && deps.secondOff !== true ? s : null; };
  let look = null;   // 备着的那一页加载时的长相设置（LOOK_JS）
  // 自查要看的：每一次换页的记录
  const history = [];

  const alive = () => { const w = win(); return w && !w.isDestroyed() ? w : null; };
  // 告诉核心用户此刻在哪套界面（ui-mode.cjs 的 tellCore）：跳进旧界面的剪辑页、白模页还算新界面。没给 coreDir（单元测试）不写
  const face = () => { if (deps.coreDir) mode.tellCore(deps.coreDir(), current === 'lite' || current === 'classic' && jump ? 'lite' : 'classic'); };
  function clearTimer() { if (readyTimer) { clearTimeout(readyTimer); readyTimer = null; } }

  async function load(ui, accepted, query) {
    const w = alive(); if (!w) return;
    if (current === 'classic' && !await mayLeave(w.webContents, false, undefined, accepted)) return;
    const mine = ++token; clearTimer();
    current = ui; history.push({ui, at: Date.now()}); face(); if (ui === 'lite') liteLoads++;
    // 自查窗口里给新界面带 ?check=1：页面只在这时挂自查用的 window.liteDebug
    try { await w.loadFile(path.join(dir, PAGES[ui]), ui === 'lite' && deps.checking ? {query: {check: '1'}} : ui === 'classic' && query ? {query} : undefined); }
    catch (e) {
      if (mine !== token) return;   // 加载被别的事打断了（比如 did-fail-load 已经退回旧界面），这次的拒绝不再往外抛
      if (ui !== 'classic') return fallback('页面没能打开：' + clean(e));
      jump = false;
      throw e;
    }
    if (mine !== token) return;
    loaded = mine;
    // 页面在 loadFile 还没回来时就说了「画好了」（脚本一跑就报）：这一次不再起 15 秒的表
    if (ui === 'lite' && readyAt !== mine) readyTimer = setTimeout(() => { if (current === 'lite' && mine === token) fallback('新界面 ' + (READY_MS / 1000) + ' 秒内没画好'); }, READY_MS);
    if (readyTimer && readyTimer.unref) readyTimer.unref();
  }
  function injectSwitch(w) {
    if (w.isDestroyed() || w.webContents.getURL().indexOf('/lite/') >= 0) return;
    w.webContents.insertCSS(jump ? CHIP_CSS + FRAME_CSS : CHIP_CSS).then(() => w.webContents.executeJavaScript(jump ? BACK_JS() : CHIP_JS))
      .then(() => { if (jump && armed) return w.webContents.executeJavaScript(ARM_JS); }).catch(() => {});   // 跳进来以后旧页面又整页重载了：照样一离开那两页就回新界面
  }
  // 新界面坏了：记一笔，这一次回旧界面。连续坏两次以后启动时直接开旧界面（ui-mode.cjs）。
  async function fallback(why) {
    if (current === 'classic') return;
    const s = second(); if (s) { if (await s.drop() === false) return; look = null; }
    mode.recordFallback(userData(), why); log('lite fallback', why); jump = false; armed = false; back = null;
    const w = alive(); if (!w) return;
    const mine = ++token; clearTimer(); current = 'classic'; history.push({ui: 'classic', at: Date.now(), fallback: String(why).slice(0, 200)}); face();
    try { await w.loadFile(path.join(dir, PAGES.classic)); if (mine === token) loaded = mine; }
    catch (e) { log('fallback load failed', clean(e)); }
  }
  // 画面没了、用户点了「恢复画面」（main.cjs）：眼前这套整页再加载一次，不换界面，后台不动。眼前是盖在上面的剪辑页、白模页：收起来回新界面，和点「回到对话」一样
  const redraw = () => { const s = second(); if (s && s.shown) { switchTo('lite'); return; } load(current || 'classic').catch(e => log('redraw failed', clean(e))); };
  async function start() {
    let ui = mode.decide({ud: userData(), env: process.env, checking: !!deps.checking});
    // 全新的用户是双击工程文件打开软件的：先不问用哪套界面，直接开新界面，好马上看到那个文件。记下来，不然下次会因为已经有项目被当成老用户
    if (ui === 'choose' && deps.fileWaiting && deps.fileWaiting()) { ui = 'lite'; try { mode.write(userData(), ui, 'file'); } catch (e) { log('ui mode', clean(e)); } }
    const w = alive();
    if (w) {
      // 旧页面每次加载完（含用户在旧界面里按刷新）都插一次「新界面」小按钮
      w.webContents.on('did-finish-load', () => { if (current === 'classic' && deps.injectSwitch !== false) injectSwitch(w); });
      w.webContents.on('render-process-gone', (_e, d) => { if (current && current !== 'classic') fallback('页面进程退出了：' + (d && d.reason)); });
      w.webContents.on('did-fail-load', (_e, code, desc, _url, main) => { if (main && code !== -3 && current && current !== 'classic') fallback('页面没加载成：' + desc); });
      // Ctrl+Shift+U：两套界面里都能换到另一套（和旧界面里的小按钮是同一件事，页面加载失败时也还能用）
      shortcut(w.webContents);
      const s = second(); if (s) s.onGone = why => { if (jump) { const f = back && back.folder; jump = false; armed = false; back = null; look = null; jumpSeq++; current = 'lite'; face(); tellLite({on: false, to: 'chat', folder: f, error: '那一页退出了：' + (why || '')}); const b = alive(); if (b && b.webContents.isCrashed && b.webContents.isCrashed()) load('lite').catch(e => log('redraw failed', clean(e))); } };   // 下面的新界面也没了：重新加载，不露一片空白
    }
    await load(ui);
    return ui;
  }
  // 进了一个项目、空下来以后备好剪辑页那一页（页面叫 lite:prepare）；空着的时候先把同一个项目打开好，点进去就不用再等
  async function readyCut(o) {
    if (current !== 'lite') return false;
    const folder = knownFolder(o && o.folder), s = await prepare();
    // 等那一页加载的工夫用户可能换了项目：不把他离开的那个又当成眼前的打开
    if (!s || !s.page || s.shown || current !== 'lite' || deps.isShowing && !deps.isShowing(folder)) return false;
    return s.page.executeJavaScript(`(async()=>{if(!window.creatorPage)return false;const f=${JSON.stringify(folder)},s=creatorPage.getSnapshot();if(!s||s.folder!==f)await creatorPage.openRecent(f);return true;})()`).catch(() => false);
  }
  const keyed = new WeakSet();   // 同一页清空了再加载，快捷键只挂一次
  function shortcut(wc) {
    if (keyed.has(wc)) return; keyed.add(wc);
    wc.on('before-input-event', (e, input) => {
      if (input.type === 'keyDown' && input.control && input.shift && !input.alt && String(input.key).toLowerCase() === 'u' && (current === 'classic' || current === 'lite')) { e.preventDefault(); const w = alive(); if (current === 'lite' && w) leaveLite(w); else switchTo('lite'); }
    });
  }
  // 新界面里按快捷键：点它自己那颗「换回旧界面」，正开着哪个项目照样带过去；页面坏了、一秒没回话就直接换
  function leaveLite(w) {
    let left = null;
    Promise.race([w.webContents.executeJavaScript("(()=>{const b=document.getElementById('classicBtn');if(!b||!b.onclick)return false;b.click();return true;})()"), new Promise(r => { left = setTimeout(() => r(false), 1000); })])
      .catch(() => false).then(ok => { clearTimeout(left); if (!ok && current === 'lite') switchTo('classic'); });
  }
  // to：从新界面跳进来的人回新界面时去哪：'home' 是点了旧界面标题栏里的小房子，'update' 是剪辑页里点了「先更新」（回那个项目，再打开更新那一页），别的（「回到对话」、剪辑页白模页的返回）回刚才那个项目
  // 备好后面那一页：加载、插上「回到对话」那几颗按钮和外框样式，都只做一次
  async function behind() {
    const s = second(); if (!s) return null;
    if (s.page && s.ready && look !== null) { const now = await s.page.executeJavaScript(LOOK_JS).catch(() => ''); if (now !== look && !s.shown && await s.drop() === false) return s; }
    const fresh = !s.ready; if (!await s.prepare()) return null;
    if (fresh || look === null) { const wc = s.page; if (!wc) return null; look = await wc.executeJavaScript(LOOK_JS); await wc.insertCSS(CHIP_CSS + FRAME_CSS); await wc.executeJavaScript(BACK_JS()); shortcut(wc); }
    return s;
  }
  let preparing = null;
  const prepare = () => preparing || (preparing = behind().catch(e => { log('second page', clean(e)); const s = second(); if (s) s.drop(); look = null; return null; }).finally(() => { preparing = null; }));
  // 新界面被盖住、露出来：告诉它停下轮询和动画，或者回到哪儿
  const tellLite = m => { const w = alive(); if (w && !w.webContents.isDestroyed()) w.webContents.send('lite:covered', m); };
  // 从后面那一页回新界面：先藏，改动照样在后面存完；回来的地方和原来一样（那个项目，点小房子是首页）
  function uncover(to, error) {
    const s = second(); if (!s || !s.shown) return false;
    // 盖着的工夫下面的新界面崩了：露出来是一片空白。改走整页重新加载那条路；剪辑页没存的照样叫它存
    const below = alive(); if (below && below.webContents.isCrashed && below.webContents.isCrashed()) { const p = s.page; if (p && !p.isDestroyed()) p.executeJavaScript(LEAVE_JS).catch(() => {}); s.hide(); return false; }
    const wc = s.page, where = back || {folder: null, to: 'chat'}; jump = false; armed = false; back = null; jumpSeq++; current = 'lite'; face();
    tellLite({on: false, to: wayBack(to), folder: where.folder, error: error || null}); s.hide();
    if (wc && !wc.isDestroyed()) wc.executeJavaScript(DISARM_JS).then(() => wc.executeJavaScript(LEAVE_JS)).catch(() => {});
    return true;
  }
  const wayBack = to => ['home', 'update'].includes(to) ? to : 'chat';
  async function switchTo(ui, to) {
    if (!mode.UIS.includes(ui)) throw Error('没有这套界面。');
    if (ui === 'lite' && uncover(to)) { mode.write(userData(), ui, 'user'); return {ok: true, ui}; }
    const accepted = [];
    if (current === 'classic' && !await mayLeave(alive()?.webContents, 'switch', undefined, accepted)) return {ok: false};
    if (ui === 'classic') { const s = second(); if (s) { if (await s.drop('switch') === false) return {ok: false}; look = null; } }   // 真的换到旧界面：主窗口自己加载它，备着的那一页不留
    if (switching) { if (switching === 'lite' && ui === 'lite' && to === 'home' && back) back.to = 'home'; return {ok: true, ui: switching}; }
    if (ui === 'lite' && jump && back) back.to = wayBack(to); else back = null;
    mode.write(userData(), ui, 'user'); jump = false; armed = false; jumpSeq++; switching = ui;
    // 先回话再换页：发话的那个页面马上就没了，回话要在它没了之前发出去
    setImmediate(async () => {
      try { const w = alive(); if (current === 'classic' && ui === 'lite' && w && !(w.webContents.isCrashed && w.webContents.isCrashed())) await w.webContents.executeJavaScript(LEAVE_JS).catch(() => {}); await load(ui, accepted); }   // 页面进程没了的不等它答话：它永远不回，窗口会一直空着
      catch (e) { log('switch failed', clean(e)); }
      finally { switching = null; }
    });
    return {ok: true, ui};
  }

  // 从新界面跳进现有的剪辑页、白模页（旧界面里那两页）。选哪套界面的记录不改：下次打开软件还是新界面。回来点标题栏里的「回到对话」，项目和对话都还在。
  function knownFolder(folder) {
    if (typeof folder !== 'string' || !folder) throw Error('先选项目。');
    const e = bridge.pool.entry(folder);
    if (e) return e.folder;
    if (deps.recentHas && deps.recentHas(folder)) return folder;
    throw Error('这个项目不在最近的项目里了，先选一个项目。');
  }
  // enter：reply 马上回给页面；landed 等真的进去了（或没进去）才回 {ok, why}。query 是整页换时给旧界面那一页带的
  function openClassic(o) { return enter(o).reply; }
  function enter(o, query) {
    o = o && typeof o === 'object' ? o : {};
    if (o.page !== 'home' && !Object.hasOwn(PAGE_BUTTON, o.page)) throw Error('只能进主页（home）、剪辑页（cut）或白模页（previs）。');
    const folder = o.page === 'home' ? null : knownFolder(o.folder);
    const mine = ++jumpSeq, gone = () => mine !== jumpSeq, no = why => ({ok: false, why});
    entering++;
    const landed = new Promise(r => setImmediate(r)).then(async () => {
      if (folder && current === 'lite') {
        const s = await prepare(); if (gone()) return no('去了别处');
        if (s && s.page) {
          jump = true; armed = false; back = {folder, to: 'chat'}; current = 'classic'; face();
          tellLite({on: true}); const wc = s.page;
          if (s.show()) {
            let r; try { r = await wc.executeJavaScript(gotoJs(o.page, folder)); } catch (e) { r = {ok: false, why: clean(e)}; }
            if (gone()) return no('去了别处');
            if (!r || r.ok !== true) { const why = (r && r.why) || '没能进去'; uncover('chat', why); return no(why); }
            armed = true; await wc.executeJavaScript(ARM_JS).catch(() => {}); return {ok: true};
          }
          jump = false; back = null; current = 'lite'; face(); tellLite({on: false, to: 'chat', folder});   // 没露出来：照原来的办法
        }
      }
      try {
        if (gone()) return no('去了别处');
        jump = true; armed = false; back = folder ? {folder, to: 'chat'} : null; await load('classic', undefined, query);
        const w = alive(); if (gone() || !w || current !== 'classic') return no('去了别处');
        const r = await w.webContents.executeJavaScript(o.page === 'home' ? HOME_JS : gotoJs(o.page, folder));
        if (gone()) return no('去了别处');   // 等旧页面的这一两秒里用户点了小房子、「回到对话」，或又跳了一次：这次作废，不报错、不再换页
        if (!r || r.ok !== true) { const why = jumpError = (r && r.why) || '没能进去'; jump = false; await load('lite'); return no(why); }   // 进不去：回到新界面，页面从 creator.lite.ui() 里拿到原因（back 留着，回那个项目）
        if (folder && jump && current === 'classic') { armed = true; await w.webContents.executeJavaScript(ARM_JS); }
        return {ok: true};
      } catch (e) { if (gone()) return no('去了别处'); log('open classic failed', clean(e)); jumpError = '没能进去：' + clean(e); jump = false; try { await load('lite'); } catch {} return no(clean(e)); }
    }).catch(e => no(clean(e))).finally(() => { entering--; });
    return {reply: {ok: true, page: o.page}, landed};
  }
  // 打开工程文件建好新项目以后，停在它的剪辑页（open-project.cjs）。人在哪套界面就留在哪套：新界面里和点「剪辑」一样，回来是新项目的对话页；
  // 旧界面、或者已经在盖着新界面的剪辑页里，就在那一页里换过去。整页换时带 behind：不开上次的项目、不弹第一次打开的引导（还没接 AI 的人会被它挡住）
  async function toCut(folder) {
    if (current === 'lite') return enter({page: 'cut', folder}, {behind: '1'}).landed;
    const s = second(), w = alive(), wc = current !== 'classic' ? null : s && s.shown ? s.page : w && w.webContents;
    if (!wc) return {ok: false, why: '页面还没好'};
    const mine = ++jumpSeq; entering++;
    try {
      folder = knownFolder(folder);
      if (jump) { armed = false; back = {folder, to: 'chat'}; await wc.executeJavaScript(DISARM_JS); }   // 换项目时会路过对话页，先别当成用户要回新界面
      const r = await wc.executeJavaScript(gotoJs('cut', folder));
      if (mine !== jumpSeq) return {ok: false, why: '去了别处'};
      if (jump) { armed = true; await wc.executeJavaScript(ARM_JS); }
      return r && r.ok === true ? {ok: true} : {ok: false, why: (r && r.why) || '没能进去'};
    } catch (e) { return {ok: false, why: clean(e)}; } finally { entering--; }
  }
  const steady = () => loaded === token && !switching && !entering && (current === 'classic' || current === 'lite' && readyAt === token);
  function kindOf(o) { try { return workKind.kind(knownFolder(o && o.folder)); } catch { return null; } }
  // 左栏项目的小图：「加进来的素材」里最早放进去的那张图、那段视频的画面（只看这个文件夹和它下面一层）；素材里没有带画面的（比如只有一段口播），
  // 用「导出」里最新的那条片子；都没有就给 null，页面照旧留空白。小图走文件面板同一个取图进程（thumbs.cjs），只放内存
  async function cover(o) {
    if (!deps.thumbs) return null;
    let folder; try { folder = knownFolder(o && o.folder); } catch { return null; }
    const files = sub => { const out = [], dirs = [[sub, 0]];
      while (dirs.length) { const [rel, depth] = dirs.shift(); let list = []; try { list = fsx.readdirSync(path.join(folder, rel), {withFileTypes: true}); } catch { continue; }
        for (const d of list) { if (d.name.startsWith('.')) continue; const r = rel + '/' + d.name;
          if (d.isDirectory()) { if (depth < 1) dirs.push([r, depth + 1]); }
          else if (thumbable(d.name)) { try { const s = fsx.statSync(path.join(folder, r)); out.push({rel: r, born: s.birthtimeMs || s.mtimeMs, at: s.mtimeMs}); } catch {} } } }
      return out; };
    const first = [bringWords.FOLDER, bringWords.OLD_FOLDER].flatMap(files).sort((a, b) => a.born - b.born || (a.rel < b.rel ? -1 : 1))[0]
      || files('导出').sort((a, b) => b.at - a.at)[0];
    if (!first) return null;
    try { return await deps.thumbs.get(folder, first.rel, 96); } catch { return null; }
  }

  // 选好的 AI 在这个项目里生效：onboard 的 apply 只改新项目的默认一组，这里把当前项目的 Viola 也换成默认那一组里的 Viola。
  // 不带 stop：成员正在干活时核心不让换就照实回错，不悄悄把活停掉
  async function aiUse(o) {
    o = o && typeof o === 'object' ? o : {};
    // 读默认一组出错（电脑忙、后台没及时回）：照实说这个项目没换成，不当成「没有默认一组」回 ok（页面会说接好了）
    // 没开项目时没有要换的（选好的已经由 onboard 的 apply 存进默认一组）：读不到只是少回显一下用的是哪家，不算没做成
    let d; try { d = await bridge.call('defaults'); } catch (e) { return o.folder ? {ok: false, applied: false, error: defaultTeam.UNREAD} : {ok: true, applied: false, why: 'no-project'}; }
    const v = d && d.viola;
    if (!v || !v.base || !v.model) return {ok: true, applied: false, why: 'no-defaults'};
    if (!o.folder) return {ok: true, applied: false, base: v.base, model: v.model, why: 'no-project'};
    const folder = knownFolder(o.folder);
    try { await bridge.call('seat', {op: 'set', seat: 'viola', base: v.base, model: v.model, title: null, trade: null, about: null, read_only: null, stop: false, folder}); }
    catch (e) { return {ok: false, applied: false, base: v.base, model: v.model, error: clean(e)}; }
    return {ok: true, applied: true, base: v.base, model: v.model};
  }
  async function aiCurrent(o) {
    // 读默认一组出错带上 defaultsError：页面分得清「还没选 AI」和「这次没读到」
    let defaultsError = null;
    const d = await bridge.call('defaults').catch(() => { defaultsError = defaultTeam.UNREAD; return null; });
    let viola = null;
    try {
      const folder = o && o.folder ? knownFolder(o.folder) : null;
      const st = folder ? await bridge.call('state', {folder}) : null;
      const s = st && (st.seats || []).find(x => x.viola || x.seat === 'viola');
      if (s) viola = {base: s.base, model: s.model, name: s.name};
    } catch { viola = null; }
    return {defaults: d && d.viola ? {base: d.viola.base, model: d.viola.model} : null, viola, ...(defaultsError ? {defaultsError} : {})};
  }

  // 「没有项目也能直接开口」：用户说第一句话、或拖进第一个文件，没有项目就自己建一个，把话交给 Viola。有项目就直接交给那个项目。
  // 拖进来的路径先整理：只收绝对路径、按真实路径、最多 bring.MAX_ITEMS 个、只要文件；别的算「没放进来」
  function normalize(paths) {
    const files = [], realOf = {}; let skipped = Math.max(0, paths.length - bring.MAX_ITEMS);
    const real = fsx.realpathSync && (fsx.realpathSync.native || fsx.realpathSync);
    for (const raw of paths.slice(0, bring.MAX_ITEMS)) {
      try {
        if (!path.isAbsolute(raw)) { skipped++; continue; }
        const p = real ? real(raw) : raw;
        if (fsx.statSync(p).isFile()) { files.push(p); realOf[raw] = p; } else skipped++;
      } catch { skipped++; }
    }
    return {files, skipped, realOf};
  }
  // 第一句话要建项目、放素材，加起来要好几秒：做到哪一步告诉页面，页面照着说（lite.js 的 sendStep）
  const tellStep = (step, n) => { const w = alive(); if (w) w.webContents.send('lite:copy-progress', n ? {step, n} : {step}); };
  async function newProject(text, paths) {
    tellStep('make');
    const root = deps.projectsDir();
    const name = names.nameFor({text, paths, root, exists: n => fsx.existsSync(path.join(root, n))});
    const r = await createProject({name, root, made: madeFolders, ...projectSteps});
    if (!r.value) throw Error(r.failed || '项目没建成。');
    // The home-page subscription is for one newly created project, never a reopened project.
    const model = deps.takeHomeModel && deps.takeHomeModel();
    if (model) await bridge.call('seat', {op: 'set', seat: 'viola', base: 'dsh_key', model, folder: r.value.folder,
      title: null, trade: null, about: null, read_only: null, stop: false});
    return r.value.folder;
  }
  const {projectId} = require('../parallel.cjs');
  async function doSay(o) {
    let {text, paths, folder} = o;
    text = typeof text === 'string' && text.trim() ? text : '';
    paths = (Array.isArray(paths) ? paths : []).filter(p => typeof p === 'string' && p);
    let preset = null;
    if (o.preset != null) { preset = presets().find(p => p.id === o.preset) || null; if (!preset) throw Error(word('preset.gone', '这个预设找不到了，重新点「预设」看看。')); }
    if (!text && !paths.length && !preset) throw Error('先说点什么，或者拖一个文件进来。');
    if (text.length > 16000) throw Error('一次最多说 16000 个字。');
    // 没有可以放进来的文件、也没有话：不建空项目（点了预设就是一句话：「用预设「名字」开工。」）
    const pre = normalize(paths), usable = pre.files;
    if (!text && !usable.length && !preset) throw Error('文件夹和找不到的文件放不进来，拖单个文件，或者说一句话。');
    let f = null, created = false;
    if (typeof folder === 'string' && folder) {
      // 只认已经开着的、或者在最近项目里的（和 creator:open-recent 一样）；给了却打不开就报错，不悄悄另建一个把话岔过去
      const entry = bridge.pool.entry(folder);
      if (entry) f = entry.folder;
      else if (deps.recentHas && deps.recentHas(folder)) {
        if (!fsx.existsSync(folder)) throw Error('这个项目的文件夹找不到了，可能被改名、挪走或删掉了。');
        f = (await deps.open(folder)).folder;
      } else throw Error('这个项目不在最近的项目里了，先选一个项目，或者不指定项目让软件新建一个。');
    }
    if (f && o.projectId && o.projectId !== projectId(f)) throw Error('项目已更换或暂时读不到，请重新打开。');
    // 文件：项目里的直接引用，项目外的复制进项目（原文件不动）。项目外的加起来很大时先问用户（回 needConfirm，页面带 copy:'yes' 再说一遍），复制有进度（lite:copy-progress）、能取消（lite:cancel-copy）
    let rels = [], brought = 0; const took = {}; let skipped = pre.skipped, copyError = null, cancelled = false;   // took：真实路径 → 项目里的相对路径，重名改过名的也对得上
    if (paths.length) {
      const items = f ? bring.classify(f, usable) : usable.map(p => ({path: p, inside: false}));
      const outside = [];
      for (const i of items) {
        if (i.missing || i.dir) skipped++;
        else if (i.inside) { rels.push(i.rel); took[i.path] = i.rel; }
        else outside.push(i.path);
      }
      const refsLength = rels.concat(outside.map(p => (f ? bring.folderOf(f) : bring.FOLDER) + '/' + path.basename(p)))
        .map(rel => '@「' + rel + '」').join(' ').length;
      if (refsLength && (text.length || (preset ? preset.name.length + 10 : 10)) + 1 + refsLength > 16000)
        throw Error('文字和素材路径合计超过 16000 个字，请缩短文字或分批添加素材。');
      const total = outside.reduce((n, p) => { try { return n + fsx.statSync(p).size; } catch { return n; } }, 0), free = f ? bring.free(f) : bring.free(deps.projectsDir());
      if (total > COPY_CONFIRM_BYTES && o.copy !== 'yes') return {ok: false, folder: f, name: f ? path.basename(f) : null, created: false, copied: [], skipped, copyError: null, asked: false, error: null, needConfirm: {count: outside.length, bytes: total, free}};
      if (!f) { f = await newProject(text, paths); created = true; }
      if (outside.length && free != null && total >= free) copyError = '盘上空间不够了，没有复制这些文件。';
      else if (outside.length) {
        const ctl = new AbortController(); ctl.folder = f; copying = ctl; tellStep('copy', outside.length);
        const tell = p => { const w = alive(); if (w) w.webContents.send('lite:copy-progress', {folder: f, ...p}); };
        const placed = list => { for (const c of list || []) if (c && typeof c.rel === 'string') { rels.push(c.rel); took[c.from] = c.rel; brought++; } };
        try { placed(await bring.copyInto(f, outside, {signal: ctl.signal, onProgress: tell})); if (ctl.signal.aborted) cancelled = true; }   // 停下已经答应了，就算刚好都放好了也不发
        catch (e) {
          placed(e && e.done);   // 停下、出错之前已经复制好的照样算
          if (e && e.name === 'AbortError') cancelled = true; else copyError = clean(bring.told ? bring.told(e) : e);
        }
        finally { copying = null; }
      }
    }
    if (!f) { f = await newProject(text, paths); created = true; }
    const homeMode = !o.folder && typeof o.mode === 'string' && Object.prototype.hasOwnProperty.call(HOME_MODES, o.mode) ? HOME_MODES[o.mode] : null;
    let modeOn = !!homeMode;   // 插件没开成就不给 Viola 加那句模式的话，免得叫它用没开的插件
    if (created && homeMode) { try { const r = await bridge.call('modePlugins', {folder: f, add: homeMode.plugins}); if (r && r.ok === false) modeOn = false; } catch (e) { modeOn = false; log("首页模式开插件没成：" + clean(e)); } }
    rels = usable.map(p => took[p]).filter(Boolean);
    const refs = rels.map(r => '@「' + r + '」').join(' ');
    // 点了预设：对话里这句是「用预设「名字」开工。」，用户在说话框里另外写的跟在后面；项目名照旧从用户自己的话或文件取
    const said = preset ? word('preset.say', '用预设「{name}」开工。').replace('{name}', preset.name) + (text ? '\n' + text : '') : text;
    let body = said ? (refs ? said + '\n' + refs : said) : refs ? '这是我放进来的素材：' + refs : '';
    if (body.length > 16000 && preset && text) body = text + (refs ? '\n' + refs : '');
    if (body.length > 16000) throw Error('文字和素材路径合计超过 16000 个字，请缩短文字或分批添加素材。');
    const currentProject = projectId(f);
    if (o.projectId && o.projectId !== currentProject) throw Error('项目已更换或暂时读不到，请重新打开。');
    const out = {ok: true, projectId:currentProject, folder: f, name: path.basename(f), created, copied: rels, brought, skipped, copyError, asked: false, error: null,
      files: paths.map(p => ({path: p, rel: took[pre.realOf[p]] || null}))};   // rel 是空的：这一个没放进来，页面把它留在输入框上面
    if (cancelled) { out.ok = false; out.cancelled = true; out.error = '复制停下了，已经复制好的留在项目里，话没有发出去。'; return out; }
    if (copyError || skipped || out.files.some(file => !file.rel)) {
      out.ok = false;
      out.error = (copyError || '有素材没能放进项目。') + '这句话没发。请检查附件，去掉不需要的再发。';
      return out;
    }
    if (!body) { out.ok = false; out.error = copyError || '文件没放进来。'; return out; }
    tellStep('hand');
    // 说话框上面写着在回答哪一条时，页面带着那条的号（answer）交过来：核心把问题拿掉，选项卡跟着收起。没带的就是一句普通的话。
    // 问题在这期间已经被答掉（点了选项、另一处答了）：核心说没有这号问题，留给用户决定是否另发。
    // 核心回了没递到（blocked、cancelled）：照实说，话留在框里，页面把卡放回去（和旧界面 NOT_SENT 一样）
    const q = preset ? NaN : Number(o.answer);   // 点预设是开一件新活，不当成回答
    if (!created && Number.isInteger(q) && q > 0) {
      const gone = e => /没有等你回答|没有这个问题编号|这不是发给你回答的问题|没有发给你的 \d+ 号问题/.test(String(e && (e.why || e.message) || e || ''));
      try {
        const r = await bridge.call('answer', {question: q, text: body, folder: f, to: typeof o.to === 'string' && o.to ? o.to : null});
        if (!(r && (r.submitted === false || ['blocked', 'cancelled', 'crashed', 'unconfirmed'].includes(r.status)))) { out.asked = true; out.answered = q; if (r && (r.status === 'pending' || r.unseen)) out.run = r.run; return out; }
        if (!gone(r)) { out.ok = false; out.error = clean(r.why || '没递到。'); return out; }
      } catch (e) { if (!gone(e)) { out.ok = false; out.error = clean(e); return out; } }
      out.ok = false;
      out.error = '这个问题已经处理过了，回复没发。要另发一条，请再点发送。';
      return out;
    }
    // queue：同时在剪的项目到了上限时这句排进队，前面做完一个就自己交出去（parallel.cjs）；页面从快照的 queued 画「排队中」
    // 后台明说没交出去（status blocked，比如项目刚换了）：原来当成交出去了、清了说话框，现在照实说、话留在框里
    try {
      // 结构化编号只决定读哪份做法。正文保留输入内容和素材引用，不把工具命令写成用户授权。
      const ask = {text: body, to: 'viola', folder: f, queue: true};
      if (modeOn || preset) {
        ask.workflow = (modeOn ? o.mode : 'mix') + (preset ? ':' + preset.id : '');
        const label = body.replace(/\s+/g, ' ').trim();
        const title = said.replace(/\s+/g, ' ').trim();
        if (label && label.length <= 200) ask.shown = label;
        else if (preset && title && title.length <= 200) ask.shown = title;
      }
      const r = await bridge.call('ask', ask);
      if (r && (r.submitted === false || ['blocked', 'cancelled', 'crashed', 'unconfirmed'].includes(r.status))) { out.ok = false; out.error = clean(r.why || '这句话没有交出去。'); }
      else { out.asked = true; if (r && r.status === 'queued') out.queued = r.queued || true; if (r && (r.status === 'pending' || r.unseen)) out.run = r.run; }   // pending：核心还没回话；unseen：项目停着，后台刚起来，话还没进项目记录。结果晚一点在快照的 sends 里，页面按 run 对
    }
    catch (e) { out.ok = false; out.error = clean(e); }   // 项目已经建好了，话没交出去：把项目告诉页面，话由页面留着
    return out;
  }
  function say(o) {   // 排队做：连着说两句不会建两个项目
    const run = () => doSay(o || {}), p = queue.then(run, run), page = liteLoads; queue = p.catch(() => {});
    p.then(r => owe(o, r, page), e => owe(o, {ok: false, error: clean(e)}, page));
    return p;
  }
  // 复制大文件的工夫用户去了剪辑页或旧界面：发话的那一页收不到结果了。没交出去的话和文件先记着，新界面回来画好了再还给它，不悄悄丢掉
  const owed = [];
  function owe(o, r, page) {
    o = o || {};
    if (page === liteLoads && (current === 'lite' || (second() && second().shown))) return;   // 剪辑页只是盖在上面，发话的那一页还在，自己收得到
    const files = (r.files || (o.paths || []).map(p => ({path: p, rel: null}))).filter(x => r.ok === false || !x.rel);
    // 核心还没回话的那一句：页面走了就没人记着它，交给回来的那一页接着等结果
    const wait = r.ok !== false && r.run ? {run: r.run, folder: r.folder, text: String(o.text || ''), files: r.files || [], q: r.answered} : null;
    if (r.ok !== false && !files.length && !wait) return;
    owed.push({wait, folder: r.folder || o.folder || null, text: r.ok === false ? String(o.text || '') : '', files, error: r.error || r.copyError || null, skipped: r.skipped || 0, ...(r.ok === false && Number(o.answer) ? {q: Number(o.answer)} : {})});
    payBack();
  }
  function payBack() { const w = alive(); while (w && current === 'lite' && readyAt === token && owed.length) w.webContents.send('lite:copy-progress', {missed: owed.shift()}); }

  const guard = (fn) => (e, ...a) => { if (!isTrusted(e)) throw Error('不认识的来路。'); return fn(...a); };
  // back：从剪辑页、白模页回来时页面要回到哪（{folder, to:'chat'|'home'}），只给一次；launch：这次是不是打开软件后头一次加载新界面
  ipcMain.handle('lite:ui', guard(() => { const e = jumpError, b = current === 'lite' ? back : null; jumpError = null; if (b) back = null; return {ui: current, saved: mode.read(userData()).ui, jumpError: e, back: b, launch: liteLoads <= 1, fake: process.env.CREATOR_FAKE_ONLY === '1'}; }));
  ipcMain.handle('lite:set-ui', guard((ui, to) => switchTo(ui, to)));
  ipcMain.handle('lite:ready', guard(() => { if (current === 'lite') { readyAt = token; clearTimer(); mode.recordReady(userData()); payBack(); } return true; }));
  ipcMain.handle('lite:fail', guard(why => { if (current === 'lite') fallback('页面自己报错：' + String(why || '').slice(0, 300)); return true; }));
  ipcMain.handle('lite:project-id', guard(folder => projectId(knownFolder(folder))));
  ipcMain.handle('lite:say', guard(o => say(o)));
  ipcMain.handle('lite:warm', guard(() => { if (bridge.pool.warm) bridge.pool.warm(); return true; }));   // 用户在首页开始写字了：先起好下一个新项目要用的后台
  ipcMain.handle('lite:cancel-copy', guard(() => { if (copying) copying.abort(); return !!copying; }));
  ipcMain.handle('lite:open-classic', guard(o => openClassic(o)));
  ipcMain.handle('lite:prepare', guard(o => readyCut(o)));
  ipcMain.handle('lite:work-kind', guard(o => kindOf(o)));
  ipcMain.handle('lite:cover', guard(o => cover(o)));
  ipcMain.handle('lite:ai-use', guard(o => aiUse(o)));
  ipcMain.handle('lite:ai-current', guard(o => aiCurrent(o)));
  // 项目收进归档、在归档里删（archive-host.cjs）：成员在干活、正在往这个项目里复制文件时不收不删；收和删都先关掉这个项目的桥接
  const busyIn = async f => { if (copying && copying.folder === f) return true; const e = bridge.pool.entry(f); if (!e || !e.transport || e.transport.dead) return false; try { const r = await e.transport.call('busy'); return !!(r && r.busy); } catch { return true; } };
  // 自查（CREATOR_SMOKE + CREATOR_CHECK_DIR）才有：归档的钟能往后拨（CREATOR_ARCHIVE_CLOCK 指的文件里写毫秒数），页面能叫一次 sweep，验「到 90 天自动删」不用真等
  const checking = process.env.CREATOR_SMOKE === '1' && !!process.env.CREATOR_CHECK_DIR, clockFile = checking ? process.env.CREATOR_ARCHIVE_CLOCK || '' : '';
  const archiveNow = clockFile ? () => { let add = 0; try { add = Number(fs.readFileSync(clockFile, 'utf8').trim()) || 0; } catch {} return Date.now() + add; } : undefined;
  const shelf = deps.recentsHook ? require('./archive-host.cjs').install({ipcMain, isTrusted, userData, recents: deps.recentsHook, madeFolders, log, busy: busyIn, release: f => bridge.pool.drop ? bridge.pool.drop(f) : false,
    forget: f => bridge.pool.gate ? bridge.pool.gate.drop(f) : null,   // 删掉的项目：排队里记着没交成的话一起清掉
    now: archiveNow, checkOps: checking}) : null;
  return {shelf, copyingFolder: () => copying ? copying.folder || '' : null, abortCopy: () => { if (copying) copying.abort(); }, start, redraw, switchTo, fallback, say, openClassic, toCut, steady, aiUse, aiCurrent, kindOf, cover, history, get current() { return current; },
    get inLite() { return current === 'lite' || current === 'classic' && jump; }};   // 新界面，或者从它那里进的剪辑页、白模页
}
module.exports = {install, PAGES, CHIP_JS, CHIP_CSS, FRAME_CSS, ARM_JS, CHIP_CSS, READY_MS, gotoJs, chipJs, LEAVE_JS, COPY_CONFIRM_BYTES};
