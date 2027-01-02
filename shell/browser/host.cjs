'use strict';
// 内置浏览器（主进程这边）：一个单独的「浏览器」窗口，上面一条工具栏（bar.html，软件自己的页面），下面是网页（WebContentsView，单独的持久存储）。
// 用户在里面登录一次，关掉软件再开还在；成员经 plugins/browser 走一个本机命名管道来操作它（固定几种动作，见 drive.cjs）。
// 管道名和钥匙只经环境变量 CREATOR_BROWSER 交给桥接（transport.cjs 的 bridgeEnv），桥接只转交给核心，核心一加载就把它从环境里拿掉，成员的进程拿不到。
// 不开 Chromium 的远程调试端口（一开本机谁都能连上读走 Cookie）。登录信息不进日志：这里不打印网址参数、Cookie、输入的字。
const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const os = require('node:os');
const path = require('node:path');
const {Drive, publishAny} = require('./drive.cjs');
const card = require('./card.cjs');
const unmade = require('./unmade.cjs');
const {firstShow} = require('../first-show.cjs');

const ICON = path.join(__dirname, '..', 'icon', process.platform === 'win32' ? 'viola.ico' : 'mark-54.png');   // 这个窗口用系统的标题栏，左上角和任务栏的图标不写就跟着 electron.exe（热更新换不了它）
const PARTITION = 'persist:browser';
const BASE_SOCK_DIR = process.platform !== 'win32' && fs.existsSync('/tmp') ? '/tmp' : os.tmpdir();
let sockDir = null;
let PIPE = process.platform === 'win32'
  ? '\\\\.\\pipe\\viola-browser-' + crypto.randomBytes(12).toString('hex')
  : null;
function cleanupSockDir() {
  if (sockDir) {
    try { fs.rmSync(sockDir, {recursive: true, force: true}); } catch {}
    sockDir = null;
  }
}
function ensurePipe() {
  if (PIPE) return PIPE;
  sockDir = fs.mkdtempSync(path.join(BASE_SOCK_DIR, 'v-br-'));
  fs.chmodSync(sockDir, 0o700);
  PIPE = path.join(sockDir, 's.sock');
  process.once('exit', cleanupSockDir);
  return PIPE;
}
const KEY = crypto.randomBytes(32).toString('hex');
const ENV = 'CREATOR_BROWSER';
const KEEP_DAYS = 30;               // 网站只给了「关掉浏览器就失效」的登录（会话 Cookie）时，替它存这么多天，关掉软件再开还在
const LEASE_MS = 120000;            // 一位成员操作完，这么久之内别的成员来用说它正在用
const LOGIN_MS = 30 * 60000;        // 成员看到登录页以后，主窗口给「打开浏览器登录」的入口留这么久（成员再看到不是登录页就收起）
const BAR = 48, BANNER = 36, CARD = 132, CARD_DONE = 52, WARN = 44;   // WARN：卡上多说一句，多留两行的地方

const MAX_REQ = 256 * 1024;

// 交给桥接的环境：多带管道名和钥匙。只给软件自己的桥接用（transport.cjs），别的程序不给
function withPipe(env) { return {...env, [ENV]: ensurePipe() + '|' + KEY}; }

function rulesOf() {
  try { return JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'presets', 'browser_publish.json'), 'utf8')); }
  catch (e) { return {words: ['发布', '投稿', '发表', '提交', 'post', 'publish', 'submit'], skip_kinds: ['checkbox', 'radio', 'tab', 'option'], skip_words: [], accounts: {}}; }
}
// 去掉 Electron 和软件名，只留和同版本 Chrome 一样的那串，平台不会一眼看出不是常见浏览器
function plainAgent(ua) { return String(ua).replace(/ (?!(?:AppleWebKit|Chrome|Safari)\/)[^\s()]+\/[^\s()]+/g, ''); }
const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]']);
// 本机和局域网的地址：本机回环、0.0.0.0、10.x、172.16–31.x、192.168.x、169.254.x、100.64–127.x、IPv6 的本机、唯一本地、链路本地
// 以及 localhost、.local、.lan、.internal、.home.arpa 这类只在本机或家里网络认得的名字。成员不能借浏览器去碰这台电脑或家里网络上的服务
function privateHost(hostname) {
  const h = String(hostname || '').toLowerCase().replace(/^\[|\]$/g, '').replace(/\.$/, '');
  if (!h || h === 'localhost' || /\.(localhost|local|lan|internal|intranet|home|home\.arpa|corp)$/.test(h) || !h.includes('.') && !h.includes(':')) return true;
  const m = h.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if (m) { const [a, b] = [Number(m[1]), Number(m[2])];
    return a === 0 || a === 10 || a === 127 || a >= 224 || a === 169 && b === 254 || a === 172 && b >= 16 && b <= 31 || a === 192 && b === 168 || a === 100 && b >= 64 && b <= 127; }
  if (/^\d+$/.test(h) || /^0x/i.test(h)) return true;   // 写成一个数、十六进制的 IP
  if (h.includes(':')) return h === '::' || h === '::1' || /^(fc|fd|fe8|fe9|fea|feb)/.test(h) || /^::ffff:/.test(h);
  return false;
}
// 能打开的地址：只认 http、https；自查和测试时只认本机。forAI：成员要开的，本机和局域网的不开（用户自己在地址栏打的照开）。回 null 是能开
function refuse(url, checking, forAI) {
  let u; try { u = new URL(String(url)); } catch (e) { return 'blocked'; }
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return 'blocked';
  if (checking) return LOOPBACK.has(u.hostname) ? null : 'checkonly';
  if (forAI && privateHost(u.hostname)) return 'private';
  return null;
}
// 给成员和记录看的网址：去掉 ? 和 # 后面的部分（里面常有登录用的一次性码）
function bare(url) { try { const u = new URL(url); return u.origin + u.pathname; } catch (e) { return ''; } }
function hostOf(url) { try { return new URL(url).host; } catch (e) { return ''; } }
function nameOf(url) { try { return new URL(url).hostname; } catch (e) { return ''; } }
// 给用户看的网站名：名单里有的写名字（抖音、B 站），没有的写主机名
function siteOf(url, rules) { const h = nameOf(url); return (rules && rules.sites && rules.sites[h]) || h; }

// 用户只回了一句「好」：没在回答问题，或者那个问题不是在问要不要停、要不要改（「先别发好吗」「标题换一个好吗」答「好」就不是要发）
const YES = /^(?:好(?:的|啊|呀|吧|嘞)?|可以(?:的|了|发布?了?|发布?吧)?|行(?:吧|啊)?|嗯+|是的?|对的?|没问题|没错|确认(?:发布)?|确定|发(?:布|出去)?(?:吧|了)?|ok|okay|yes)[。！!.~～\s]*$/i;
const NOT_JUST_SEND = /别|不|没|停|等|晚|明天|后天|改|换|取消|撤|推迟|延期|缓|草稿|先/;
function justYes(e, asked) {
  if (!YES.test(String(e.text || '').trim())) return false;
  return e.re === undefined || e.re === null || asked.has(e.re) && !NOT_JUST_SEND.test(asked.get(e.re));
}

// 片名、文件名的指纹，后台发布拿发布单上的来比（plugins/publish/veto.py 的 mark，写法要一样）
function mark(text) {
  const tight = String(text || '').normalize('NFC').split(/\s+/).filter(Boolean).join(' ');
  return tight ? crypto.createHash('sha256').update(tight).digest('hex') : '';
}

function register({app, ipcMain, BrowserWindow, WebContentsView, session, Notification, shell, checking, keepHidden, isTrusted}) {
  const rules = rulesOf();
  let win = null, opened = null, view = null, drive = null, quitting = false;
  // shown：用户叫出来过几次；summoned：成员开始用浏览器时自己弹出来过几次（自查时窗口不露出来，自查看这两个数）
  const st = {banner: null, card: null, notice: null, download: null, dlAsk: null, user: false, login: null, shown: 0, summoned: 0};
  let who = null, whoAt = 0, pending = null, lastCard = null;
  let pageProject = null, clearing = false;
  let preview = null;
  function selectorsFor(host) {
    const a = rules.accounts || {};
    return [...(a[host] || []), ...(a['*'] || [])];
  }
  const identify = require('../parallel.cjs').projectId;
  const projectKey = folder => typeof folder === 'string' && folder
    ? JSON.stringify([path.resolve(folder).toLowerCase(), identify(folder)]) : '';
  const usedSaid = new Map();   // 用户的原话放行过几次：同一句话只算它在对话里出现的次数
  const aiActive = () => !!who && Date.now() - whoAt < LEASE_MS && !st.user;
  const seen = new Map();   // 管道请求的随机数，防重放

  const ses = session.fromPartition(PARTITION);
  ses.setUserAgent(plainAgent(ses.getUserAgent()));
  ses.setPermissionRequestHandler((wc, perm, ok) => ok(perm === 'clipboard-sanitized-write'));
  ses.setPermissionCheckHandler((wc, perm) => perm === 'clipboard-sanitized-write');
  // 会话 Cookie 加一个到期日原样写回：属性（https、脚本读不到、同站策略、路径、域）都不变，只是关掉再开还在。网站自己删它时一起删掉
  ses.cookies.on('changed', (e, c, cause, removed) => {
    if (removed || !c.session) return;
    const host = c.domain.replace(/^\./, '');
    const keep = {url: (c.secure ? 'https://' : 'http://') + host + (c.path || '/'), name: c.name, value: c.value, path: c.path, secure: c.secure, httpOnly: c.httpOnly,
      expirationDate: Date.now() / 1000 + KEEP_DAYS * 86400};
    if (c.sameSite && c.sameSite !== 'unspecified') keep.sameSite = c.sameSite;
    if (!c.hostOnly) keep.domain = c.domain;
    ses.cookies.set(keep).catch(() => {});
  });
  // 下载：成员正在操作时不下（成员不能借浏览器往项目外面写文件）。别的一律先问（页面自己触发的、成员走开以后触发的分不出是不是用户点的）：
  // 先不下、记下地址，工具栏上问「下载 / 不要」；点「下载」才按原地址再下一次，存进「下载」，同名的另起名字，不覆盖。
  // 不在 will-download 里暂停再接着下（这样主进程会卡住）；要表单提交才给的文件，再下一次可能拿不到，那时网页上自己再点一次
  let dlOk = null;   // 用户点了「下载」的那一个地址，只认紧跟着的一次
  ses.on('will-download', (e, item) => {
    if (checking || aiActive()) { item.cancel(); return; }
    const base = path.basename(item.getFilename()) || '下载', url = item.getURL();
    if (!(dlOk && dlOk.url === url && Date.now() < dlOk.until)) { e.preventDefault(); st.dlAsk = {name: base, url}; push(); return; }
    dlOk = null;
    const ext = path.extname(base), stem = base.slice(0, base.length - ext.length);
    let to = path.join(app.getPath('downloads'), base);
    for (let i = 1; fs.existsSync(to) && i < 1000; i++) to = path.join(app.getPath('downloads'), `${stem} (${i})${ext}`);
    item.setSavePath(to);
    item.once('done', (_, state) => { if (state === 'completed') { st.download = {name: path.basename(to), file: to}; push(); } });
  });
  // 退出前等登录信息写完盘再退，最多等 3 秒
  let flushed = false;
  app.on('before-quit', e => {
    quitting = true;
    if (flushed) return;
    e.preventDefault();
    try { ses.flushStorageData(); } catch (err) { /* 已经关了 */ }
    Promise.race([ses.cookies.flushStore().catch(() => {}), new Promise(ok => setTimeout(ok, 3000))]).then(() => { flushed = true; app.quit(); });
  });

  function layout() {
    if (!win || win.isDestroyed()) return;
    const [w, h] = win.getContentSize();
    const top = BAR + (st.banner ? BANNER : 0), bottom = st.card ? (st.card.state === 'ask' ? CARD + WARN * (st.card.warn || []).length : CARD_DONE) : 0;
    view.setBounds({x: 0, y: top, width: w, height: Math.max(0, h - top - bottom)});
    view.setVisible(!st.notice);
  }
  function push() {
    if (!win || win.isDestroyed()) return;
    const wc = view.webContents, nav = wc.navigationHistory;
    win.webContents.send('browser-bar:state', {url: wc.getURL() && !wc.getURL().startsWith('about:') ? wc.getURL() : '', loading: wc.isLoading(),
      back: nav.canGoBack(), forward: nav.canGoForward(), banner: st.banner, card: st.card, notice: st.notice, download: st.download ? {name: st.download.name} : null, dlAsk: st.dlAsk ? {name: st.dlAsk.name} : null});
    layout();
  }
  function make() {
    if (win && !win.isDestroyed()) return;
    win = new BrowserWindow({width: 1180, height: 820, minWidth: 640, minHeight: 480, show: false, title: '浏览器', autoHideMenuBar: true, icon: ICON,
      webPreferences: {preload: path.join(__dirname, 'preload-bar.cjs'), contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false, backgroundThrottling: false}});
    if (keepHidden) keepHidden(win, 'browser');
    opened = firstShow(win, {quiet: checking, late: 5000});   // 上面那条工具栏画好了才露出来，不闪一下空窗口
    win.setMenu(null);
    win.webContents.setWindowOpenHandler(() => ({action: 'deny'}));
    win.webContents.on('will-navigate', e => e.preventDefault());
    view = new WebContentsView({webPreferences: {partition: PARTITION, contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false, backgroundThrottling: false}});
    win.contentView.addChildView(view);
    const wc = view.webContents;
    if (checking) wc.setAudioMuted(true);
    drive = new Drive(wc);
    // 主框架跳到不能开的地址才拦；网页里的小框（广告、统计）跳到别的协议不管它，免得把整页藏掉。
    // 成员操作时跳去本机和局域网地址也拦（点了一个指向本机的链接、重定向）
    const guard = (e, url) => { if (e.isMainFrame === false) return; const why = refuse(url, checking, aiActive()); if (why) { e.preventDefault(); st.notice = why; push(); } };
    wc.on('will-navigate', guard); wc.on('will-redirect', guard);
    // 网页要开新窗口（扫码登录有时会开弹窗）：在同一个位置打开，后退能回来。成员在操作时，指向本机和局域网的弹窗不开
    wc.setWindowOpenHandler(({url}) => { const why = refuse(url, checking, aiActive()); if (why) { st.notice = why; push(); } else wc.loadURL(url).catch(() => {}); return {action: 'deny'}; });
    // 换了页面，编号和之前的预览都作废
    // 单页应用里改地址（同文档跳转）也算换页：放行作废，挂着的卡作废
    wc.on('did-start-navigation', (e) => {
      if (!e.isMainFrame) return;
      if (!e.isSameDocument) { st.notice = null; drive.forget(); }
      preview = null;
      if (pending) { st.card = {state: 'gone', who: pending.who}; lastCard = {state: 'gone', at: Date.now()}; pending = null; push(); }
    });
    wc.on('did-fail-load', (e, code, desc, url, main) => { if (main && code !== -3) { st.notice = 'failed'; push(); } });
    for (const ev of ['did-navigate', 'did-navigate-in-page', 'did-stop-loading', 'did-start-loading', 'page-title-updated']) wc.on(ev, push);
    wc.on('devtools-opened', () => wc.closeDevTools());
    win.on('resize', layout);
    // 关窗口只是收起来：成员正在用的话还能接着用，登录也还在。退出软件时才真的关
    win.on('close', e => { if (!quitting) { e.preventDefault(); win.hide(); } });
    win.webContents.once('did-finish-load', push);
    win.loadFile(path.join(__dirname, 'bar.html'));
    layout();
  }
  function show() {
    make();
    st.shown += 1;   // 叫出来过几次（自查时窗口不露出来，自查看这个数）
    if (checking) return;
    opened.raise();
  }
  // 成员开始用浏览器（这一回的头一个动作）：窗口自己弹出来给用户看，不抢焦点（用户可能正在对话里打字）。
  // 用户中途把窗口关了，这一回里就不再弹；成员停手超过 LEASE_MS 以后再来用，算新的一回，再弹一次
  function summon() {
    make();
    st.summoned += 1;
    if (checking || (win.isVisible() && !win.isMinimized())) return;
    opened.raise('inactive');
  }
  // 成员停手 LEASE_MS 以后，「正在……」那一条收起（不然一直写着在干活）
  let idle = null;
  function idleLater() {
    clearTimeout(idle);
    idle = setTimeout(() => { if (st.banner && st.banner.mode === 'ai' && !aiActive()) { st.banner = null; push(); } }, LEASE_MS + 500);
    if (idle.unref) idle.unref();
  }
  function notifyHold(title) {
    if (checking || !Notification || !Notification.isSupported()) return;
    const n = new Notification({title: `${title}填好了，等你确认发布`, body: '点这里打开浏览器看一眼'});
    n.on('click', show); n.show();
  }

  // 发布前的确认卡上的「发出去」「先不发」：浏览器窗口自己的按钮（browser-bar:act）和主窗口里的新界面（browser:op 的 card、card-send、card-hold）走同一段（card.cjs）
  // 接管、超时都废掉已经在等的操作。每次向页面发指令时仍查最初那一轮。
  let generation = 0, loading = null;
  function revoke() {
    generation++;
    if (loading) { loading.stop(); loading = null; }
    if (drive) drive.forget();
    preview = null;
    if (pending) { pending = null; st.card = {state:'gone'}; }
  }
  function guarded(epoch) {
    return new Proxy(drive, {get(target, prop, self) {
      if (epoch !== generation || st.user) throw Object.assign(Error('user'), {code:'user'});
      return Reflect.get(target, prop, self);
    }});
  }
  function resolved(p, act) {
    preview = null;
    if (act === 'hold' && path.isAbsolute(p.folder)) {
      // 后台发布进程也要知道用户收回了同意，还要知道收回的是哪个网站、哪条片。只留时间、网站名和片名、文件名的指纹，不写对话和草稿。
      const home = path.join(p.folder,'.creator');
      try {
        if (projectKey(p.folder) !== p.project || fs.lstatSync(home).isSymbolicLink()) throw Error();
        const file = path.join(home,'publish-hold');
        let rows = [];
        try {
          const old = JSON.parse(fs.readFileSync(file,'utf8'));
          rows = Array.isArray(old) ? old : [{t:Math.min(old, Date.now()) || Date.now()}];   // 早先的记录只有一个时间
        } catch (e) { if (e.code && e.code !== 'ENOENT') throw e; }
        rows.push({t:Date.now(), site:siteOf(p.url,rules), title:mark(p.draft?.title), video:mark(p.draft?.video)});
        require('../safe-json.cjs').writeAtomic(file, JSON.stringify(rows.slice(-50)));
      } catch { st.notice = 'holdFailed'; }
    }
  }
  // 出卡以后用户又说了话，不能用旧卡猜测他的选择。只看新增的用户消息。只回一个「好」「可以」的，和点「发出去」是一个意思，不算变了。
  function newReply(p) {
    if (!path.isAbsolute(p.folder)) return false;
    let fd;
    try {
      fd = fs.openSync(path.join(p.folder,'.creator','events.jsonl'),'r');
      const n = fs.fstatSync(fd).size - p.logSize;
      if (n === 0) return false;
      if (n < 0 || n > MAX_REQ) return true;
      const tail = Buffer.alloc(n);
      if (fs.readSync(fd,tail,0,n,p.logSize) !== n) return true;
      const asked = new Map();
      return tail.toString('utf8').split('\n').some(line => {
        if (!line) return false;
        const e = JSON.parse(line);
        if (e.kind !== 'msg') return false;
        asked.set(e.id, String(e.text || ''));
        return e.sender === 'owner' && !justYes(e, asked);
      });
    } catch (e) { return e.code !== 'ENOENT' || p.logSize !== 0; }
    finally { if (fd !== undefined) fs.closeSync(fd); }
  }
  const cardCtx = () => ({st, resolved, newReply, pending: () => pending, setPending: v => { pending = v; }, wc: () => view && view.webContents, drive: drive && guarded(generation), projectKey, rules, nameOf, setLast: v => { lastCard = v; }, now: Date.now, push});
  const cardDecide = (act, id) => {
    if (pending && pending.project !== projectKey(pending.folder)) {
      pending = null; st.card = {state:'gone'}; return;
    }
    return card.decide(act, cardCtx(), id);
  };

  // 工具栏和卡上的按钮
  ipcMain.handle('browser-bar:act', async (e, act, value) => {
    if (!win || e.sender !== win.webContents) return null;
    const wc = view.webContents;
    if (act === 'back') { if (wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack(); }
    else if (act === 'forward') { if (wc.navigationHistory.canGoForward()) wc.navigationHistory.goForward(); }
    else if (act === 'reload') { st.notice = null; wc.reload(); }
    else if (act === 'stop') wc.stop();
    else if (act === 'go') {
      let url = String(value || '').trim(); if (!url) return null;
      if (!/^[a-z][a-z0-9+.-]*:/i.test(url)) url = 'https://' + url;
      const why = refuse(url, checking); st.notice = why;
      if (!why) wc.loadURL(url).catch(() => {});
    }
    else if (act === 'takeover') { revoke(); st.user = true; st.banner = {mode: 'user'}; }
    else if (act === 'giveback') { st.user = false; st.banner = null; }
    else if ((act === 'send' || act === 'hold') && pending) await cardDecide(act, value);
    else if (act === 'dismiss' && !pending) st.card = null;
    else if (act === 'folder' && st.download) { if (!checking) shell.showItemInFolder(st.download.file); }
    else if ((act === 'dl-yes' || act === 'dl-no') && st.dlAsk) { const ask = st.dlAsk; st.dlAsk = null; if (act === 'dl-yes') { dlOk = {url: ask.url, until: Date.now() + 30000}; view.webContents.downloadURL(ask.url); } }
    push();
    return true;
  });

  // 设置里的开关「对话里说了发就直接发」：默认关，关着时每次发布都出卡等用户点「发出去」。记在窗口自己的 shell-settings.json（见 core/gate 的 SHELL_ONLY）
  const settingsFile = () => path.join(app.getPath('userData'), 'shell-settings.json');
  const settings = require('../safe-json.cjs').windowSettingsStore(settingsFile);
  // 这里要认主进程记着的那一份
  const trustWords = () => settings.read().browserTrustWords === true && settings.own().browserTrustWords === true;
  function setTrustWords(on) { settings.update(v=>{v.browserTrustWords=!!on;}); }

  // 主窗口（左栏入口、设置那一栏）
  ipcMain.handle('browser:op', async (e, op, id, folder) => {
    if (isTrusted && !isTrusted(e)) return null;
    if (op === 'open') { show(); return true; }
    if (op === 'clear') {
      if (clearing) return {failed:'storage'};
      clearing = true;
      revoke();
      pageProject = Symbol('cleared');
      who = lastCard = st.login = st.banner = st.card = st.dlAsk = dlOk = null;
      push();
      try {
        if (view) {
          const wc = view.webContents;
          wc.stop();
          await wc.loadURL('about:blank');
          wc.navigationHistory.clear();
        }
        await ses.clearStorageData();
        try { await ses.clearCache(); } catch { return {failed:'cache'}; }
        return true;
      } catch { return {failed:'storage'}; }
      finally { clearing = false; push(); }
    }
    if (op === 'trust-on' || op === 'trust-off') { setTrustWords(op === 'trust-on'); return true; }
    // 新界面（主窗口）要看得到、点得了发布确认卡：card 读卡（谁在发、哪个账号、要发的内容摘要），card-send、card-hold 和浏览器窗口里的两个按钮一样，回 {state, done}
    if (who && who.project !== projectKey(folder) && ['card','card-send','card-hold'].includes(op))
      return op === 'card' ? null : {done:false, state:'gone'};
    if (op === 'card' || op === 'card-send' || op === 'card-hold') return card.handle(op, cardCtx(), id);
    return {open: !!(win && !win.isDestroyed() && win.isVisible()), trust: trustWords(), shown: st.shown};
  });

  // ── 成员的动作（经管道） ──
  async function act(req, epoch = generation) {
    const {op, args = [], seat = '', title = '成员', allow = false, said = null} = req;
    // 只是问一下浏览器开着没有：不起窗口、不占着浏览器
    if (op === 'status') return {ok: true, url: view && who && pageProject === who.project && who.project === projectKey(req.project) ? bare(view.webContents.getURL()) : '', card: who && who.project === projectKey(req.project) ? lastCard : null};
    if (clearing || st.user || generation !== epoch) return {ok: false, code: 'user'};
    const project = projectKey(req.project);
    if (!project) return {ok:false,code:'stale'};
    const changed = who && (who.seat !== seat || who.project !== project);
    if (changed && (pending || Date.now() - whoAt < LEASE_MS)) return {ok: false, code: 'busy', who: who.title};
    // 轮到下个项目时，必须先成功打开自己的页面。旧页面也不留在它的后退历史里。
    if (!pageProject) pageProject = project;
    if (pageProject !== project && op !== 'open') return {ok:false,code:'stale'};
    const fresh = !who || changed || Date.now() - whoAt >= LEASE_MS;
    make();
    const drive = guarded(epoch);
    if (changed) { drive.forget(); preview = lastCard = st.login = st.card = null; }
    who = {seat, title, project}; whoAt = Date.now();
    // 横条写谁在用、在干什么（op 和网站，字由 bar.js 照 op 写）；网站名只要主机名或名单里的名字，不带网址参数
    const url = op === 'open' ? String(args[0] || '') : view.webContents.getURL();
    // wait 还带上要等的字（横条写「正在等…页面出现「…」」，bar-words.js 截到 12 个字）
    st.banner = {mode: 'ai', who: title, op, site: /^https?:/i.test(url) ? siteOf(url, rules) : '', text: op === 'wait' ? String(args[0] == null ? '' : args[0]).slice(0, 200) : ''}; push();
    if (fresh) summon();
    idleLater();
    const wc = view.webContents;
    // 卡挂着等用户决定时，成员只能看，不能改页面
    // 换页（open、back）可以：一换页这张卡就作废了，用户点不到被改过的内容
    if (pending && !['look', 'shot', 'wait', 'scroll', 'open', 'back'].includes(op)) return {ok: false, code: 'pending'};
    // 网页停在本机或局域网的地址上（用户自己开的，或者跳过去的）：成员什么都不能做
    if (op !== 'open' && op !== 'back' && /^https?:/i.test(wc.getURL()) && refuse(wc.getURL(), checking, true)) return {ok: false, code: 'private'};
    if (op === 'open') {
      const why = refuse(args[0], checking, true);
      if (why) { st.notice = why; push(); return {ok: false, code: why}; }
      // 名字是公网的、解析出来却是本机或局域网地址（比如指向 127.0.0.1 的域名）：也不开
      if (!checking && typeof ses.resolveHost === 'function') {
        try { const r = await ses.resolveHost(nameOf(args[0])); if ((r.endpoints || []).some(x => privateHost(x.address))) return {ok: false, code: 'private'}; } catch (e) { /* 解析不了：交给加载去报打不开 */ }
      }
      st.notice = null;
      if (generation !== epoch) return {ok:false,code:'user'};
      st.files = [];
      loading = wc;
      let timer;
      try {
        await Promise.race([wc.loadURL(String(args[0])), new Promise((_, no) => {
          timer = setTimeout(() => no(Error('timeout')), 30000);
        })]);
      } catch {
        if (generation === epoch && loading === wc) wc.stop();
        return {ok:false,code:'failed'};
      } finally {
        clearTimeout(timer);
        if (loading === wc && generation === epoch) loading = null;
      }
      if (generation !== epoch) return {ok:false,code:'user'};
      if (refuse(wc.getURL(), checking, true)) { wc.loadURL('about:blank').catch(() => {}); return {ok: false, code: 'private'}; }   // 跳到了本机或局域网
      if (pageProject !== project) wc.navigationHistory.clear();
      pageProject = project;
      return {ok: true, url: bare(wc.getURL()), host: hostOf(wc.getURL())};
    }
    if (op === 'back') { if (wc.navigationHistory.canGoBack()) wc.navigationHistory.goBack(); await new Promise(ok => setTimeout(ok, 800)); return {ok: true, url: bare(wc.getURL())}; }
    if (!wc.getURL() || wc.getURL().startsWith('about:')) return {ok: false, code: 'empty'};
    if (op === 'look') {
      const canPreview = !pending;   // 出卡时开始的读取，卡片处理完才返回也不能再作直发依据
      const r = await drive.look(); r.url = bare(r.url); r.host = hostOf(wc.getURL());
      // 要用户登录：窗口弹出来，主窗口（新界面）给一个打开浏览器的入口；成员再看到同一个网站不是登录页了，入口收起
      if (generation !== epoch) return {ok:false,code:'user'};
      // 只有看过这一版后才说的「发」，才能用于这次直发。只记消息编号。
      if (canPreview && !pending && !r.login && trustWords() && Array.isArray(req.before)) {
        const draft = await drive.draft(selectorsFor(nameOf(wc.getURL())), false).catch(() => null);
        if (generation !== epoch) return {ok:false,code:'user'};
        if (!draft || wc.getURL() !== url) preview = null;
        else if (!preview || preview.key !== draft.key)
          preview = {key:draft.key, before:new Set(req.before)};
      } else preview = null;
      if (r.login) { st.login = {site: siteOf(wc.getURL(), rules), host: nameOf(wc.getURL()), who: title, until: Date.now() + LOGIN_MS}; push(); show(); }
      else if (st.login && st.login.host === nameOf(wc.getURL())) { st.login = null; push(); }
      return Object.assign({ok: true}, r);
    }
    if (op === 'shot') {
      const png = await drive.shot();
      return generation === epoch ? {ok:true,png} : {ok:false,code:'stale'};
    }
    if (op === 'scroll') { await drive.scroll(args[0] !== 'up'); return {ok: true}; }
    if (op === 'wait') return {ok: true, found: await drive.wait(args[0], Number(args[1]) || 20)};
    if (op === 'type') { await drive.type(args[0], String(args[1] == null ? '' : args[1])); return {ok: true}; }
    if (op === 'upload') { if (args.length !== 2) return {ok:false,code:'nofile'}; if (!fs.existsSync(String(args[1]))) return {ok: false, code: 'nofile'}; const at = Date.now(); await drive.upload(args[0], String(args[1])); st.files = [...(st.files || []), {file: String(args[1]), at}].slice(-20); return {ok: true}; }
    if (op === 'click' || op === 'key') {
      const host = nameOf(wc.getURL());
      const enter = op === 'key' && /^enter$/i.test(String(args[0]));
      let isPublish = false, node = null, button = '', aim = null;
      if (op === 'click') {
        aim = await drive.aim(args[0]);   // 编号那个元素和正中间实际会被点到的那个，两样都看
        const self = publishAny(aim.self, rules, host), under = publishAny(aim.under, rules, host);
        isPublish = self || under;
        node = under ? aim.underNode : aim.node;
        button = ((under ? aim.under : aim.self)[0] || {}).name || '';
      } else if (enter) {
        const t = await drive.enterTarget();
        isPublish = !!t.unknown || (t.chains || []).some(c => publishAny(c, rules, host));
        button = t.unknown ? '回车' : (((t.chains || []).find(c => publishAny(c, rules, host)) || [])[0] || {}).name || '';
      }
      if (req.confirmOnly && !isPublish) return {ok:false,code:'said'};
      // 每次点击都要有本次的同意。网页重画按钮和第二步确认无法可靠区分。
      const words = allow && trustWords();
      const keys = Array.isArray(said?.keys) ? said.keys : [];
      const original = keys.find(k => typeof k === 'string' && k && !usedSaid.has(JSON.stringify([project,k])));
      let byWords = isPublish && words && !!original;
      if (isPublish) {
        const selectors = selectorsFor(host);
        const draft = await drive.draft(selectors, enter);
        if (generation !== epoch || url !== wc.getURL() || projectKey(req.project) !== project) return {ok:false,code:'stale'};
        const p = {folder:req.project, project, logSize:req.logSize || 0, id:crypto.randomUUID(), kind:enter ? 'enter' : 'node', node, who:title, url:wc.getURL(), draft, selectors, button};
        const warn = unmade.warn(st.files);   // 片子里有要遮、没遮好的几秒：说过「直接发」也出一次卡，用户看着这几句再定。那句答应不算用掉
        if (warn.length) byWords = false;
        if (byWords) {
          const sites = said.targets?.[original], scope = said.scope?.[original];
          const site = rules.sites?.[host]?.replace(/\s/g, '');
          if (!site || sites?.length !== 1 || sites[0] !== site || !draft.account ||
              !scope?.title || scope.title !== draft.title || scope.account !== draft.account ||
              !draft.summary?.length || !draft.video || draft.video.replace(/\.[^.]+$/, '') !== scope.title ||
              !preview || preview.key !== draft.key || preview.before.has(original) || !trustWords()) byWords = false;
        }
        preview = null;
        if (!byWords) {
          pending = p;
          st.card = {state:'ask', id:p.id, who:title, account:draft.account, site:siteOf(p.url,rules), summary:draft.summary, warn};
          push(); notifyHold(title);
          return {ok:false,code:'hold',account:draft.account,button};
        }
        usedSaid.set(JSON.stringify([project, original]), 1);
        if (generation !== epoch || !trustWords()) return {ok:false,code:'stale'};
        const result = await card.submit(p, {...cardCtx(),drive});
        if (result === 'unknown') {
          st.card = {state:'unknown',who:title}; lastCard = {state:'unknown',at:Date.now()}; push();
          return {ok:false,code:'unknown'};
        }
        if (!result) return {ok:false,code:'stale'};
        st.card=null; push();
      } else if (op === 'click') await drive.press(aim.objectId, aim); else await drive.key(args[0]);
      return {ok: true, published: isPublish, button};
    }
    return {ok: false, code: 'op'};
  }

  // 管道：一行请求 {body, mac}，body 是 JSON 字符串 {t, nonce, op, args, seat, title, allow}；钥匙签名、30 秒内、随机数没见过才认
  function verify(line) {
    let msg; try { msg = JSON.parse(line); } catch (e) { return null; }
    if (!msg || typeof msg.body !== 'string' || typeof msg.mac !== 'string') return null;
    const want = crypto.createHmac('sha256', KEY).update(msg.body, 'utf8').digest();
    let got; try { got = Buffer.from(msg.mac, 'hex'); } catch (e) { return null; }
    if (got.length !== want.length || !crypto.timingSafeEqual(got, want)) return null;
    let body; try { body = JSON.parse(msg.body); } catch (e) { return null; }
    const now = Date.now();
    if (typeof body.t !== 'number' || Math.abs(now - body.t) > 30000 || typeof body.nonce !== 'string' || seen.has(body.nonce)) return null;
    seen.set(body.nonce, now);
    for (const [k, at] of seen) if (now - at > 120000) seen.delete(k);
    return body;
  }
  let chain = Promise.resolve();   // 一次只做一个动作
  const server = net.createServer(sock => {
    let buf = '';
    sock.setEncoding('utf8');
    sock.on('error', () => {});
    sock.on('data', d => {
      buf += d;
      if (buf.length > MAX_REQ) { sock.destroy(); return; }
      const i = buf.indexOf('\n'); if (i < 0) return;
      const body = verify(buf.slice(0, i)); buf = '';
      if (!body) { sock.end(JSON.stringify({ok: false, code: 'auth'}) + '\n'); return; }
      // 每个动作最多 70 秒：页面卡住、截图等不到画面时也一定回话，插件那头不会挂住
      const epoch = generation;
      chain = chain.then(async () => {
        let timer;
        try {
          return await Promise.race([act(body, epoch), new Promise(resolve => {
            timer = setTimeout(() => {
              if (generation === epoch) { revoke(); push(); }
              resolve({ok:false,code:['click','key'].includes(body.op) ? 'unknown' : 'error'});
            }, 70000);
          })]);
        } finally { clearTimeout(timer); }
      })
        .then(r => r, err => ({ok: false, code: err && err.code ? err.code : 'error'}))
        .then(r => { try { sock.end(JSON.stringify(r) + '\n'); } catch (e) { /* 插件那头已经走了 */ } });
    });
  });
  const pipePath = ensurePipe();
  server.on('error', () => {});
  if (process.platform !== 'win32') { try { fs.unlinkSync(pipePath); } catch {} }
  server.listen(pipePath, () => { if (process.platform !== 'win32') { try { fs.chmodSync(pipePath, 0o600); } catch {} } });
  app.on('will-quit', () => { try { server.close(); } catch (e) { /* 已经关了 */ } cleanupSockDir(); });

  return {show, summon, make, session: ses, view: () => view, win: () => win, state: () => ({...st, pending: !!pending}), pipe: pipePath + '|' + KEY};
}

module.exports = {register, withPipe, plainAgent, refuse, privateHost, bare, siteOf, PARTITION, ENV};
