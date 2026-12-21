// 用法：node lite/装进别家自查.cjs <输出文件夹> <场景根>     （会起看不见的软件窗口）
// <场景根> 是 shell/tests/ai_find_matrix.py --only L1 摆好的场景（电脑上装好、登录好的 Claude Code）。每条路起一次新界面：
//   是：第一次打开选 Claude Code →「用它」→ 多出来那一步问要不要把小薇也装进 Claude Code → 点「好」→ 装好、试一句通 → 进小薇
//       → 设置 →「别的 AI 叫小薇」→ 卸掉（我们那一条没了、用户自己的都在）→ 装上（又有了）
//   否：同样走到那一步 → 点「先不用」→ 进小薇，别家的文件一个字节没动，记下不再问
// 家目录是假的（CREATOR_HOOKUP_HOME 指到输出文件夹里），装进去的命令起的是假的小薇服务（tests/fake-mcp-entry.cjs），不花钱。
// 窗口一直不露出来（CREATOR_SMOKE）；不碰真的 %APPDATA%、真的家目录；只结束本脚本起的进程。
const {spawn, spawnSync} = require('node:child_process'); const fs = require('node:fs'); const path = require('node:path'); const os = require('node:os');
const pause = ms => new Promise(r => setTimeout(r, ms));
const SHELL = path.join(__dirname, '..');
const PYTHON = require.main !== module ? '' : (() => { const py = process.env.CREATOR_PYTHON || 'python'; const r = spawnSync(py, ['-c', 'import sys;print(sys.executable)'], {encoding: 'utf8', windowsHide: true}); return (r.stdout || '').trim() || py; })();
// 用户自己的 .claude.json：带别的工具、别的键，装了再卸，这些都得一字不差
const USER_CLAUDE = '{\n  "numStartups": 12,\n  "theme": "dark",\n  "mcpServers": {\n    "my-notes": {\n      "command": "node",\n      "args": ["notes.js"]\n    }\n  },\n  "projects": {}\n}\n';

function runOne(out, scene, way) {
  return new Promise(resolve => {
    const dir = path.join(out, way);
    if (fs.existsSync(dir)) { resolve({pass: false, error: dir + ' 已经有了，换一个输出文件夹（不接着上一次的窗口数据跑）'}); return; }
    fs.mkdirSync(dir, {recursive: true});
    fs.writeFileSync(path.join(dir, 'fixtures.json'), JSON.stringify({recents: []}));
    const home = path.join(dir, '假家目录');
    fs.mkdirSync(path.join(home, '.claude'), {recursive: true});
    fs.writeFileSync(path.join(home, '.claude.json'), USER_CLAUDE);
    const base = JSON.parse(fs.readFileSync(path.join(scene, 'env.json'), 'utf8'));
    const env = {...process.env, ...base, CREATOR_SMOKE: '1', CREATOR_CHECK_DIR: dir, CREATOR_WINDOW_CHECK: __filename, CREATOR_UI: 'lite',
      CREATOR_AVATAR_PACK: path.join(SHELL, '头像包'), CREATOR_WINDOW_RESULT: path.join(dir, 'window-result.json'), CREATOR_PROJECTS_DIR: path.join(dir, '创作者项目'),
      CREATOR_LITE_OUT: dir, CREATOR_LITE_PROFILE: fs.mkdtempSync(path.join(os.tmpdir(), 'oth-profile-')), CREATOR_OTH_WAY: way, CREATOR_OTH_HOME: home,
      CREATOR_HOOKUP_HOME: home, CREATOR_HOOKUP_ENTRY: path.join(SHELL, 'tests', 'fake-mcp-entry.cjs')};
    env.PATH = [base.PATH, path.dirname(PYTHON), path.dirname(process.execPath)].filter(Boolean).join(path.delimiter);
    env.CREATOR_PYTHON = PYTHON;
    for (const k of ['ELECTRON_RUN_AS_NODE', 'CREATOR_BASES', 'CREATOR_TEAM_STUB', 'CREATOR_SLOW_START']) delete env[k];
    fs.mkdirSync(env.CREATOR_USER_DIR, {recursive: true});
    const child = spawn(require(path.join(SHELL, 'node_modules', 'electron')), ['.', '--mute-audio'], {cwd: SHELL, env, stdio: 'inherit'});
    const timeout = setTimeout(() => { if (child.exitCode === null) spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], {windowsHide: true}); }, 300000);
    child.on('exit', c => { clearTimeout(timeout); let r = {}; try { r = JSON.parse(fs.readFileSync(env.CREATOR_WINDOW_RESULT, 'utf8')); } catch {} r.exit = c; r.userDir = env.CREATOR_USER_DIR; resolve(r); });
  });
}

if (require.main === module) {
  const out = process.argv[2] && path.resolve(process.argv[2]), root = process.argv[3] && path.resolve(process.argv[3]);
  if (!out || !root || out.startsWith(path.resolve(SHELL, '..'))) { console.error('用法：node lite/装进别家自查.cjs 输出文件夹（不能在仓库里） 场景根'); process.exit(2); }
  (async () => {
    fs.mkdirSync(out, {recursive: true});
    if (!fs.existsSync(path.join(root, '场景', 'L1', 'env.json'))) {   // 场景还没摆：摆一份（只要 L1）
      const r = spawnSync(PYTHON, ['-X', 'utf8', '-B', path.join(SHELL, 'tests', 'ai_find_matrix.py'), root, '--only', 'L1'], {cwd: path.join(SHELL, '..'), encoding: 'utf8', windowsHide: true, timeout: 600000});
      fs.writeFileSync(path.join(out, '摆场景.log'), (r.stdout || '') + (r.stderr || ''));
      if (!fs.existsSync(path.join(root, '场景', 'L1', 'env.json'))) { console.error('场景没摆成，见 摆场景.log'); process.exit(1); }
    }
    const {watchWindows} = require(path.join(SHELL, 'watch.cjs')); const watcher = watchWindows(path.join(out, '窗口可见性.json'));
    const rows = [];
    for (const way of ['是', '否']) {
      const r = await runOne(out, path.join(root, '场景', 'L1'), way);
      rows.push({way, ...r});
      console.log(r.pass ? '过' : '没过', way, JSON.stringify(r.steps || r.error || '').slice(0, 600));
    }
    const w = await watcher.stop();
    const pass = rows.length === 2 && rows.every(r => r.pass && r.exit === 0) && w.ok && !(w.newConsoles || []).length;
    fs.writeFileSync(path.join(out, '结果.json'), JSON.stringify({pass, windowsShown: w.oursVisible, newConsoles: w.newConsoles, rows}, null, 2));
    console.log(pass ? '全部过' : '有没过的'); process.exitCode = pass ? 0 : 1;
  })();
}

exports.run = async ({win, exposeAttempts}) => {
  const js = code => win.webContents.executeJavaScript(code, true);
  const wait = async (src, ms = 20000) => { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(src)) return true; } catch {} await pause(150); } return false; };
  const out = process.env.CREATOR_LITE_OUT, way = process.env.CREATOR_OTH_WAY, home = process.env.CREATOR_OTH_HOME;
  const file = path.join(home, '.claude.json'), read = () => fs.readFileSync(file, 'utf8');
  const result = {steps: []}; const step = (n, ok, detail) => { result.steps.push(detail === undefined ? [n, !!ok] : [n, !!ok, detail]); return ok; };
  // 截图：照 认AI自查.cjs 的办法，拍到当时的画面才存
  const capture = () => win.webContents.capturePage(undefined, {stayHidden: true, stayAwake: true});
  const corner = img => { const s = img.getSize(), b = img.toBitmap(), i = ((s.height - 12) * s.width + 12) * 4; return [b[i + 2], b[i + 1], b[i]]; };
  const shot = async name => {
    const c = [40 + Math.floor(Math.random() * 180), 40 + Math.floor(Math.random() * 180), 40 + Math.floor(Math.random() * 180)], hit = img => corner(img).every((v, k) => Math.abs(v - c[k]) <= 3);
    await js(`(()=>{let m=document.createElement('div');m.id='__shotMark';m.style.cssText='position:fixed;left:10px;bottom:10px;width:4px;height:4px;z-index:2147483647;pointer-events:none;background:rgb(${c.join(',')})';document.documentElement.appendChild(m);return true;})()`);
    let fresh = false, img = null;
    for (let i = 0; i < 40 && !fresh; i++) { win.webContents.invalidate(); await pause(150); fresh = hit(await capture()); }
    await js("(()=>{const m=document.getElementById('__shotMark');if(m)m.remove();return true;})()");
    for (let i = 0; i < 40 && fresh && !img; i++) { win.webContents.invalidate(); await pause(150); const x = await capture(); if (!hit(x)) img = x; }
    if (!img) { result.staleShot = true; img = await capture(); }
    fs.writeFileSync(path.join(out, name + '.png'), img.toPNG());
  };
  const mine = () => { try { return JSON.parse(read()).mcpServers.xiaowei || null; } catch { return null; } };
  const userKept = () => { try { const d = JSON.parse(read()); return d.numStartups === 12 && d.theme === 'dark' && JSON.stringify(d.mcpServers['my-notes']) === '{"command":"node","args":["notes.js"]}' && JSON.stringify(d.projects) === '{}'; } catch { return false; } };
  const text = sel => js(`(document.querySelector(${JSON.stringify(sel)})||{}).innerText||''`);
  try {
    win.setContentSize(1280, 900);
    step('停在「先给我接上一个 AI」', await wait("window.liteReady===true&&window.liteDebug.mode()==='connect'&&!!document.querySelector('.aichip')", 60000));
    step('Claude Code 那张卡在', await wait("!!document.querySelector('.aichip[data-v=\"claude\"]')", 30000), await js("[...document.querySelectorAll('.aichip')].map(c=>c.dataset.v)"));
    await js("document.querySelector('.aichip[data-v=\"claude\"]').click()");
    step('能用，有「用它」', await wait("!!document.getElementById('ai-use')", 30000), await text('.aidetail'));
    await shot('1_选好AI');
    await js("document.getElementById('ai-use').click()");
    step('多出一步：问要不要把小薇也装进 Claude Code', await wait("!!document.getElementById('oth-yes')", 60000), await text('#othStep'));
    result.ask = await text('#othStep');
    result.ticks = await js("[...document.querySelectorAll('#othStep [data-act=othtick]')].map(x=>x.dataset.v+(x.checked?'+':''))");
    step('列出认出来的、刚选的 Claude Code 勾上', result.ticks.includes('claude+'), result.ticks);
    await shot('2_问一句');
    if (way === '是') {
      await js("document.getElementById('oth-yes').click()");
      step('装好、试一句通', await wait("!!document.getElementById('oth-go')", 120000), await text('#othStep'));
      result.done = await text('#othStep');
      step('说的是装好了、能用', /装好了，能用/.test(result.done), result.done);
      step('Claude Code 的配置里有了小薇那一条', !!mine(), mine());
      step('用户自己的东西都在', userKept());
      await shot('3_装好了');
      await js("document.getElementById('oth-go').click()");
      step('进了小薇', await wait("window.liteDebug.mode()!=='connect'", 20000));
      await js("document.getElementById('gearBtn').click()");
      step('设置里有「别的 AI 叫小薇」', await wait("!!document.querySelector('[data-act=othopen]')", 20000));
      await js("document.querySelector('[data-act=othopen]').click()");
      step('看得到装在 Claude Code', await wait("!!document.querySelector('#othSheet [data-host=claude] [data-act=othoff]')", 30000), await text('#othSheet'));
      await shot('4_设置里看得到');
      await js("document.querySelector('#othSheet [data-host=claude] [data-act=othoff]').click()");
      step('卸掉了', await wait("!!document.querySelector('#othSheet [data-host=claude] [data-act=othon]')", 60000), await text('#othSheet'));
      step('配置里小薇那一条没了', !mine());
      step('卸掉后用户自己的东西都在', userKept());
      step('卸掉后文件和装之前一字不差', read() === USER_CLAUDE);
      await shot('5_卸掉');
      await js("document.querySelector('#othSheet [data-host=claude] [data-act=othon]').click()");
      step('又装上了', await wait("!!document.querySelector('#othSheet [data-host=claude] [data-act=othoff]')", 120000), await text('#othSheet'));
      step('配置里又有了', !!mine());
      await shot('6_再装上');
      const backups = path.join(process.env.CREATOR_USER_DIR || '', '装进别家的备份', 'claude');
      result.backups = fs.existsSync(backups) ? fs.readdirSync(backups) : [];
      step('每次改之前都留了备份（装、卸、再装 = 3 份）', result.backups.length === 3, result.backups);
    } else {
      await js("document.getElementById('oth-no').click()");
      step('进了小薇', await wait("window.liteDebug.mode()!=='connect'", 20000));
      await pause(1500);
      step('别家的文件一字不差', read() === USER_CLAUDE);
      let asked = null; try { asked = JSON.parse(fs.readFileSync(path.join(process.env.CREATOR_USER_DIR || '', '装进别家.json'), 'utf8')).asked; } catch {}
      step('记下了不再问', asked === 'no', asked);
      await shot('3_没装');
    }
    step('页面里没有脚本报错', !(await js('window.__liteErrors||[]')).length, await js('window.__liteErrors||[]'));
    step('截图拍到的是当时的画面', !result.staleShot);
    step('全程没有任何窗口被露出来', (exposeAttempts || []).length === 0, exposeAttempts);
  } catch (e) { result.error = String(e && e.stack || e); }
  result.pass = result.steps.every(s => s[1]) && !result.error;
  fs.writeFileSync(process.env.CREATOR_WINDOW_RESULT, JSON.stringify(result, null, 2));
};
