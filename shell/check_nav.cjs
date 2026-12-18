const fs = require('node:fs'), path = require('node:path'), {spawn, spawnSync} = require('node:child_process');
const pause = ms => new Promise(r => setTimeout(r, ms));
const HIDE = {windowsHide: true};

if (require.main === module) {
  const out = process.argv[2] && path.resolve(process.argv[2]);
  if (!out || out.startsWith(path.resolve(__dirname, '..'))) { console.error('用法：node check_nav.cjs 输出文件夹（不能在仓库里）'); process.exit(2); }
  const run = path.join(out, '_run'); fs.rmSync(run, {recursive: true, force: true}); fs.mkdirSync(run, {recursive: true});
  {const {watchWindows} = require('./watch.cjs'); const watcher = watchWindows(path.join(run, '窗口可见性.json')); let watched = false;
    process.on('beforeExit', async () => { if (watched) return; watched = true; const w = await watcher.stop();
      console.log('这次起的进程里被系统报可见的窗口', w.oursVisible ? w.oursVisible.length : '读不到'); if (!w.ok) process.exitCode = 1; });}
  const core = path.join(run, '核心'); fs.mkdirSync(core, {recursive: true});
  fs.writeFileSync(path.join(core, '默认项目.json'), JSON.stringify({viola: {base: 'fake', model: '自查.json'}, team: {}, plugins: []}));
  const py = process.env.CREATOR_PYTHON || 'python', root = path.join(__dirname, '..');
  const make = (name, turns) => {
    const folder = path.join(run, '项目', name), script = path.join(run, name + '.json');
    fs.mkdirSync(folder, {recursive: true}); fs.writeFileSync(script, JSON.stringify({turns}));
    const r = spawnSync(py, ['-B', '-m', 'core', 'project', folder, '--base', 'fake', '--model', script], {cwd: root, env: {...process.env, CREATOR_USER_DIR: core, PYTHONIOENCODING: 'utf-8'}, encoding: 'utf8', ...HIDE});
    if (r.status !== 0) { console.error('建项目没成：', name, r.stderr); process.exit(1); }
    return folder;
  };
  const late = "import time,pathlib;time.sleep(20);pathlib.Path('片头.txt').write_text('片头：近景开场，三秒后切全景。',encoding='utf-8')";
  const A = make('镜头练习', [{aside: '先看一遍素材，再排片头。', run: [[py, '-c', late]], say: '片头排好了，放在 片头.txt。'}]);
  const B = make('资料笔记', [{say: '笔记整理好了。'}]);
  const C = make('vlog 素材', [{say: '素材分好类了。'}]);
  fs.writeFileSync(path.join(run, 'fixtures.json'), JSON.stringify({recents: [{folder: A}, {folder: B}, {folder: C}]}));
  const env = {...process.env, CREATOR_FAKE_ONLY: '1', CREATOR_SMOKE: '1', CREATOR_CHECK_DIR: run, CREATOR_WINDOW_CHECK: __filename, CREATOR_NAV_OUT: out, CREATOR_USER_DIR: core,
    CREATOR_AVATAR_PACK: '', CREATOR_NAV_PROJECTS: JSON.stringify({A, B, C})};
  delete env.ELECTRON_RUN_AS_NODE; delete env.CREATOR_BASES;
  const child = spawn(require('electron'), ['.', '--mute-audio'], {cwd: __dirname, env, stdio: 'inherit'});
  const timer = setTimeout(() => { console.error('超时，只结束这次起的', child.pid); spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], HIDE); process.exitCode = 1; }, 300000);
  child.on('exit', code => { clearTimeout(timer); console.log('窗口自查退出码', code); process.exitCode = code || process.exitCode || 0; });
}

async function gaps({js, wait, step, tile, bridge, exposeAttempts, A, B, C, win}) {
  const J = JSON.stringify, low = f => String(f || '').toLowerCase();
  const calls = [], hold = {}, fake = {}, orig = bridge.call;
  const gate = name => { let open; const until = new Promise(r => { open = r; }); hold[name] = {until, open}; return hold[name]; };
  bridge.call = async function (method, fields) {
    const f = fields || {};
    calls.push({method, folder: f.folder, text: f.text});
    const h = hold[method];
    if (h) await h.until;
    if (fake[method]) return fake[method](f);
    return orig.call(this, method, fields);
  };
  const T = require('./transport.cjs').Transport.prototype, tcall = T.call;
  T.call = async function (method, fields) { const h = method === 'open' && hold['open:' + low(fields && fields.folder)]; if (h) await h.until; return tcall.call(this, method, fields); };
  const clear = () => { for (const k of Object.keys(hold)) { hold[k].open(); delete hold[k]; } for (const k of Object.keys(fake)) delete fake[k]; };
  const until = async (fn, ms, what) => { const end = Date.now() + ms; while (Date.now() < end) { if (fn()) return; await pause(100); } throw Error('等不到：' + what); };
  const showing = f => `creatorPage.getSnapshot()&&creatorPage.getSnapshot().folder===${J(f)}&&!document.querySelector('#project-page').classList.contains('hidden')`;
  const go = async f => { await js(`${tile(f)}.click()`); await wait(showing(f), 30000, '切到 ' + f); };
  const soft = process.env.CREATOR_NAV_KEEP_GOING === '1', rec = soft ? (name, ok, data) => { try { step(name, ok, data); } catch (e) { } } : step;
  const kase = async (name, fn) => { try { await fn(); } catch (e) { if (!soft) throw e; rec(name, false, {error: String(e && e.message || e)}); } finally { clear(); } };
  try {
    win.setContentSize(1280, 860);
    await kase('切走时没递到的话回原项目', async () => {
      await go(A); await js("document.querySelector('#prompt').value='';0");
      const g2 = gate('ask'); fake.ask = () => ({submitted: false, status: 'blocked', why: '自查造的：没递到。'});
      await js("document.querySelector('#prompt').value='只给镜头练习的话';document.querySelector('#composer').requestSubmit();");
      await until(() => calls.some(c => c.method === 'ask' && c.text === '只给镜头练习的话'), 10000, 'A 的话交出去');
      await go(B); g2.open(); await pause(1500);
      const bBox = await js("document.querySelector('#prompt').value");
      await go(A); const aBox = await js("document.querySelector('#prompt').value");
      rec('A 交出去的话回来说没递到时已经切到 B：话不落进 B 的框，回到 A 的框里', bBox === '' && aBox.includes('只给镜头练习的话'), {bBox, aBox});
      await js("document.querySelector('#prompt').value='';0");
    });
    await kase('首页写给 A 的话交给 A', async () => {
      await go(B); await js("creatorPage.page('home')");
      await js("document.querySelector('#home-target').click()"); await pause(200);
      await js(`[...document.querySelectorAll('#home-pick button')].find(b=>b.textContent.includes('镜头练习')).click()`);
      gate('recentStates'); fake.ask = () => ({submitted: true, status: 'pending'});
      await js("document.querySelector('#home-prompt').value='首页写给镜头练习的话';document.querySelector('#home-prompt').dispatchEvent(new Event('input',{bubbles:true}));document.querySelector('#home-composer').requestSubmit();");
      await wait(showing(A), 30000, '首页发话打开了镜头练习');
      await js(`${tile(B)}.click()`); await wait(showing(B), 30000, '又点了资料笔记');
      clear(); await pause(1500);
      const homeAsks = calls.filter(c => c.method === 'ask' && c.text === '首页写给镜头练习的话').map(c => c.folder);
      rec('首页写给 A 的话：交给 A，不交给中途点开的 B', homeAsks.length === 1 && low(homeAsks[0]) === low(A), homeAsks);
    });
    await kase('主进程换了项目时停下和打开文件交给页面上的项目', async () => {
      await go(A);
      const opened = await js(`creator.openRecent(${J(B)}).then(v=>v.folder)`);
      const activeNow = bridge.pool.list().filter(x => x.active).map(x => x.folder);
      fake.cancel = () => ({ok: true}); fake.resume = () => ({ok: true});
      const before = calls.length, exposedBefore = exposeAttempts.length;
      await js("creator.cancel('viola').then(()=>creator.resume()).then(()=>0)");
      const fileSaid = await js("creator.openFile('片头.txt').then(()=>'开了',e=>String(e&&e.message||e))");
      const mine = calls.slice(before).filter(c => ['cancel', 'resume', 'exists'].includes(c.method)).map(c => [c.method, low(c.folder) === low(A) ? 'A' : c.folder]);
      const opens = exposeAttempts.slice(exposedBefore).map(x => x.call); exposeAttempts.splice(exposedBefore);
      rec('主进程已经换到 B、页面还是 A 时：停下、接着做、打开文件都交给 A', low(opened) === low(B) && low(activeNow[0]) === low(B) && J(mine) === J([['cancel', 'A'], ['resume', 'A'], ['exists', 'A']]) && fileSaid === '开了' && J(opens) === J(['openPath:file']),
        {opened, activeNow, mine, fileSaid, opens});
    });
    await kase('预览、文件链接和媒体按页面项目隔离', async () => {
      const media = require('./media-url.js'), {net} = require('electron');
      const rel = '隔离样本/同名.txt', pic = '隔离样本/同名.png', vid = '隔离样本/同名.mp4';
      for (const [f, mark] of [[A, 'A'], [B, 'B']]) {
        fs.mkdirSync(path.join(f, '隔离样本'), {recursive: true});
        for (const name of [rel, pic, vid]) fs.writeFileSync(path.join(f, name), mark);
        fs.writeFileSync(path.join(f, '隔离样本/不执行.cmd'), '');
      }
      await go(A);
      await js(`creator.openRecent(${J(B)})`);
      const invoke = (op, f, name = rel) => js(`creator.preview(${J(op)}, {folder:${J(f)},rel:${J(name)}})`);
      const read = async url => {
        const res = await net.fetch(url);
        return [res.status, await res.text()];
      };
      const urlsA = [(await invoke('info', A, pic)).url, media.url('f', pic, A), media.url('f', vid, A)];
      const during = await Promise.all(urlsA.map(read));
      const textA = (await invoke('text', A)).text;
      await js(`(async()=>{const t=document.createElement('div'); t.textContent=${J('打开 '+rel)}; document.querySelector('#messages').append(t); await PreviewUI.links(t);const link=t.querySelector('.flink');window.__oldPreviewLink=link;link.click();link.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true}));})()`);
      await wait("PreviewUI.isOpen()&&!document.querySelector('.ctx').classList.contains('hidden')");
      const before = exposeAttempts.length;
      const rejected = await js("creator.openFile('隔离样本/不执行.cmd').then(()=>false,e=>String(e.message).includes('一打开就会运行'))");
      const osCalls = exposeAttempts.slice(before); exposeAttempts.splice(before);
      await go(B);
      const closed = await js("!PreviewUI.isOpen()&&document.querySelector('.ctx').classList.contains('hidden')");
      const staleLink = await js(`PreviewUI.open(${J(rel)},{folder:window.__oldPreviewLink._pvFolder})`);
      const wrong = await invoke('copy', A).then(() => false, e => String(e.message).includes('项目已经换了'));
      const stale = await Promise.all(urlsA.map(read));
      const urlsB = [(await invoke('info', B, pic)).url, media.url('f', pic, B), media.url('f', vid, B)];
      const active = await Promise.all(urlsB.map(read));
      const textB = (await invoke('text', B)).text;
      await go(A);
      const back = await Promise.all(urlsA.map(read));
      const all = (rs, status, body) => rs.every(([code, data]) => code === status && data === body);
      rec('切 A、B 再切回 A，同名预览、链接、菜单、对话图片和视频都认原项目', textA === 'A' && textB === 'B' && closed && staleLink === false && wrong &&
        all(during, 200, 'A') && all(stale, 404, '') && all(active, 200, 'B') && all(back, 200, 'A'), {textA, textB, closed, staleLink, wrong, during, stale, active, back});
      rec('旧文件打开入口拦住脚本，系统没有收到打开请求', rejected && osCalls.length === 0, {rejected, osCalls});
    });
    await kase('连点两个项目停在后点的', async () => {
      await go(A);
      const g5 = gate('open:' + low(C));
      await js(`${tile(C)}.click()`); await pause(200);
      await js(`${tile(B)}.click()`); await wait(showing(B), 30000, '后点的资料笔记');
      g5.open(); await pause(2000);
      const page5 = await js('creatorPage.getSnapshot().folder'), active5 = bridge.pool.list().filter(x => x.active).map(x => x.folder);
      rec('连点两个项目：先点的晚回来不把后点的盖回去（页面、主进程都停在后点的那个）', page5 === B && active5.length === 1 && low(active5[0]) === low(B), {page5, active5});
    });
    await kase('切回项目停在原来看到的地方', async () => {
      win.setContentSize(1280, 420); await go(A); await pause(500);
      await js("(()=>{const s=document.createElement('style');s.id='chk-scroll';s.textContent='#messages{min-height:3000px}';document.head.append(s);return 0;})()"); await pause(200);
      const room = await js("(()=>{const c=document.querySelector('#chat');return c.scrollHeight-c.clientHeight;})()");
      await js("(()=>{const c=document.querySelector('#chat');c.scrollTop=0;c.dispatchEvent(new Event('scroll'));return 0;})()"); await pause(200);
      const top0 = await js("document.querySelector('#chat').scrollTop");
      await go(B); await js("creatorPage.page('home')");
      await js(`creator.openRecent(${J(A)}).then(v=>{creatorPage.redraw(v);return 0;})`); await pause(300);
      await js(`${tile(A)}.click()`); await wait(showing(A), 30000, '从左栏进镜头练习'); await pause(600);
      const [top, room2, err] = await js("(()=>{const c=document.querySelector('#chat');return [c.scrollTop,c.scrollHeight-c.clientHeight,!document.querySelector('#error').classList.contains('hidden')];})()");
      rec('从首页选回 A 再从左栏进去：对话停在原来看到的地方，不跳到最底下', room > 40 && top0 < room - 100 && room2 > 40 && Math.abs(top - top0) < 40, {room, top0, top, room2, err});
      await js("document.getElementById('chk-scroll')?.remove();0");
    });
    win.setContentSize(1280, 860);
  } finally { clear(); bridge.call = orig; T.call = tcall; }
}

exports.run = async ({win, bridge, exposeAttempts = []}) => {
  const out = process.env.CREATOR_NAV_OUT, {A, B, C} = JSON.parse(process.env.CREATOR_NAV_PROJECTS), core = process.env.CREATOR_USER_DIR;
  const js = code => win.webContents.executeJavaScript(code, true);
  const wait = async (code, ms = 30000, what = code) => { const end = Date.now() + ms; while (Date.now() < end) { if (await js(code)) return; await pause(150); } throw Error('等不到：' + what); };
  const shot = async name => { await win.webContents.capturePage(undefined, {stayHidden: true, stayAwake: true}); win.webContents.invalidate(); await pause(400);
    fs.writeFileSync(path.join(out, name + '.png'), (await win.webContents.capturePage(undefined, {stayHidden: true, stayAwake: true})).toPNG()); result.shots.push(name + '.png'); };
  const result = {shots: [], steps: []};
  const step = (name, ok, data) => { result.steps.push({name, ok: !!ok, data}); if (!ok) throw Error('没过：' + name + ' ' + JSON.stringify(data).slice(0, 800)); };
  const tile = f => `[...document.querySelectorAll('.rp-item')].find(b=>b.dataset.folder===${JSON.stringify(f)})`;
  const stateOf = async f => (await bridge.call('recentStates', {folders: [f]}))[0];
  try {
    win.setContentSize(1280, 860);
    await wait('window.pageReady===true');
    await js("creatorPage.theme('light')");
    await wait(`creatorPage.getSnapshot()&&creatorPage.getSnapshot().folder===${JSON.stringify(A)}`, 30000, '打开镜头练习');
    await js("creatorPage.page('project')"); await wait(`document.querySelectorAll('.rp-item').length===3`, 15000, '左栏三个项目');
    step('左栏列出三个打开过的项目，正开着的是镜头练习', await js(`${tile(A)}.classList.contains('here')&&!!${tile(B)}&&!!${tile(C)}`), null);
    await js("document.querySelector('#prompt').value='做一版片头。';document.querySelector('#composer').requestSubmit();");
    await wait(`(creatorPage.getSnapshot().seatStates||[]).some(s=>s.seat==='viola'&&s.code!=='idle')`, 30000, '镜头练习开始干活');
    await js("document.querySelector('#prompt').value='片头字幕用白字';document.querySelector('#prompt').dispatchEvent(new Event('input',{bubbles:true}));");
    await shot('1_镜头练习在干活');
    const switchedAt = Date.now() / 1000;
    await js(`${tile(B)}.click()`);
    await wait(`creatorPage.getSnapshot().folder===${JSON.stringify(B)}&&!document.querySelector('#project-page').classList.contains('hidden')`, 30000, '切到资料笔记');
    const aBridge = bridge.pool.entry(A), aBusy = aBridge && !aBridge.transport.dead ? (await aBridge.transport.call('busy')).busy : null;
    const aState = await stateOf(A);
    step('切到资料笔记以后：镜头练习的后台桥接还在、手上有活；核心说它还在干活', aBusy === true && aState.state && aState.state.project.code === 'working', {aBusy, code: aState.state && aState.state.project.code});
    step('资料笔记的框是空的（镜头练习写了一半的话没有跟过来）', (await js("document.querySelector('#prompt').value")) === '', null);
    await wait(`${tile(A)}&&${tile(A)}.dataset.state==='working'`, 15000, '左栏镜头练习标着在干活');
    await shot('2_切到资料笔记_镜头练习还在干活');
    await js("document.querySelector('#prompt').value='把笔记整理一下。';document.querySelector('#composer').requestSubmit();");
    await wait(`creatorPage.getSnapshot().events.some(e=>String(e.text||'').includes('笔记整理好了'))`, 40000, '资料笔记回话');
    const aMid = await stateOf(A);
    step('资料笔记做完时镜头练习还在干活（两边同时）', aMid.state && aMid.state.project.code === 'working', {code: aMid.state && aMid.state.project.code});
    const fileA = path.join(A, '片头.txt'), end = Date.now() + 90000;
    while (!fs.existsSync(fileA) && Date.now() < end) await pause(300);
    const made = fs.existsSync(fileA) ? fs.statSync(fileA).mtimeMs / 1000 : null;
    step('镜头练习在后台做完了：片头.txt 是切走以后才写出来的', made && made > switchedAt, {made, switchedAt});
    await wait(`${tile(A)}&&${tile(A)}.dataset.state==='done'`, 30000, '左栏镜头练习标做完了');
    await shot('3_镜头练习在后台做完了');
    await js(`${tile(A)}.click()`);
    await wait(`creatorPage.getSnapshot().folder===${JSON.stringify(A)}`, 30000, '切回镜头练习');
    await wait(`document.querySelector('#messages').textContent.includes('片头排好了')`, 15000, '镜头练习的回话在对话里');
    step('切回镜头练习：框里写了一半的话还在', (await js("document.querySelector('#prompt').value")) === '片头字幕用白字', await js("document.querySelector('#prompt').value"));
    await wait(`${tile(A)}.dataset.state==='idle'`, 10000, '看过了，不再标做完了');
    await shot('4_切回镜头练习_话还在');
    await js("document.querySelector('#rail-add').click()"); await pause(300);
    step('「+」里是新建项目、打开已有的文件夹', JSON.stringify(await js("[...document.querySelectorAll('#rail-menu .menu-item')].map(b=>b.textContent)")) === JSON.stringify(['新建项目', '打开已有的文件夹']), null);
    await shot('5_加号菜单');
    await js("document.querySelector('#rail-menu').remove()");
    step('设置入口带字', (await js("document.querySelector('#nav-settings').innerText.trim()")) === '设置', null);
    await js("window.__prefSeen=[];creator.onPref((k,v)=>window.__prefSeen.push([k,v]));0");
    await js("document.querySelector('#nav-settings').click()"); await wait("document.querySelector('.set-tab-s')", 10000, '设置页');
    result.settingsTabs = await js("[...document.querySelectorAll('.set-tab')].map(b=>b.innerText.replace(/\\n+/g,' / '))");
    await shot('6_设置_通用');
    await js("CreatorSettings.show('chat')"); await wait("document.querySelector('.set-row[data-key=\"progress\"]')", 10000, '对话那一栏');
    await shot('7_设置_对话_途中同步进度');
    await js("document.querySelector('.set-row[data-key=\"progress\"] .st-opt[data-value=\"quiet\"]').click()");
    await wait("document.querySelector('.set-row[data-key=\"progress\"] .st-opt.sel').dataset.value==='quiet'", 10000, '选中做完再说');
    const rules = JSON.parse(fs.readFileSync(path.join(core, '设置里选的规矩.json'), 'utf8'));
    step('选「做完再说」：交给核心的那一句写好了', rules.length === 1 && rules[0].includes('做完了再回话'), rules);
    await shot('8_设置_选了做完再说');
    await js("CreatorSettings.show('projects')"); await wait("document.querySelector('.set-row[data-key=\"timeline\"]')", 10000, '项目那一栏');
    step('时间线默认开：没动过就选着「开」', (await js("creator.pref('timeline')")) === true && (await js("!!document.querySelector('.set-row[data-key=\"timeline\"] .st-opt[data-value=\"on\"].sel')")), null);
    await js("document.querySelector('.set-row[data-key=\"timeline\"] .st-opt[data-value=\"off\"]').click()");
    await wait("window.__prefSeen.some(x=>x[0]==='timeline'&&x[1]===false)", 10000, '页面收到时间线变了');
    step('时间线关掉：存下了，读得到', (await js("creator.pref('timeline')")) === false, null);
    await shot('9_设置_项目_时间线');
    await js("creatorPage.theme('dark')"); await pause(300); await shot('10_设置_项目_深色');
    await js("CreatorSettings.show('chat')"); await pause(400); await shot('11_设置_对话_深色');
    await js("creatorPage.page('project')"); await pause(400); await shot('12_项目页_深色');
    await js("creatorPage.theme('light')");
    await js("Promise.all([creator.setPref('timeline',true),creator.setPref('progress','normal')]).then(()=>0)");
    await gaps({js, wait, step, tile, bridge, exposeAttempts, A, B, C, win});
    step('自查时没有窗口想露出来', exposeAttempts.length === 0, exposeAttempts);
    result.done = true;
  } catch (e) { result.done = false; result.error = String(e && e.stack || e); console.error(e); throw e; }
  finally { fs.writeFileSync(path.join(out, '结果.json'), JSON.stringify(result, null, 2)); }
};
