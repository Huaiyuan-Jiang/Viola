// 设置页「外部工具（MCP）」和项目里的外部工具开关用的 IPC，名字都以 creator:mcp: 开头。
// 背后是 shell/import_mcp.py（读写用户目录里的两份文件、凭据管理器）和 shell/mcp_project_guard.py（项目里有没有别家的配置）。
// 窗口切到一个项目时（creator:showing）顺手查一次别家的配置，把结果发 creator:mcp:foreign 给这个窗口，有的话 ui/mcp-settings.js 在对话顶部提示。
const path = require('node:path');
const os = require('node:os');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {withKey} = require('./user_wrote.cjs');

const NAME = '小薇';
const OPS = {   // 渲染进程能调的：通道名 -> (参数) => [import_mcp.py 的参数, 标准输入]
  status: () => [['status']],
  catalog: () => [['catalog']],
  needs: id => [['needs', toolName(id)]],   // 常用工具要先装的 Node.js、uv 在不在
  'install-preset': form => [['install-preset'], form],
  'oauth-logout': name => [['oauth-logout', toolName(name)]],
  scan: () => [['scan']],
  import: names => [['import', ...list(names)]],
  save: form => [['save'], form],
  probe: name => [['probe', text(name)]],
  'probe-new': form => [['probe-new'], form],
  remove: name => [['remove', text(name)]],
  default: (name, on) => [['default', text(name), on ? 'on' : 'off']],
  strict: on => [['strict', on ? 'on' : 'off']],
  project: folder => [['project', text(folder)]],
  'project-set': (folder, name, on) => [['project-set', text(folder), text(name), on ? 'on' : 'off']],
  approve: (folder, name) => [['approve', text(folder), text(name)]],
};
// 连通测试：一般 20 秒为限；npx、uvx 这类第一次要先下载的等到 5 分钟（tools/mcp_launch.py 的 FETCH_S），这里多留半分钟。导入要存几个密钥
const LONG = {probe: 330000, 'probe-new': 330000, import: 120000, needs: 60000};
// 没装 Node.js、uv 时「去下载」打开的官方页，和 shell/mcp_needs.py 的 PAGES 一样；页面只给编号，给不了别的网址
const PAGES = {node: 'https://nodejs.org/zh-cn/download', uv: 'https://docs.astral.sh/uv/getting-started/installation/'};

function text(v) { if (typeof v !== 'string' || !v || v.length > 1000) throw Error('参数不对。'); return v; }
function list(v) { if (!Array.isArray(v) || v.length > 200) throw Error('参数不对。'); return v.map(text); }
function toolName(v) { if (typeof v !== 'string' || !/^[A-Za-z0-9_-]{1,40}$/.test(v) || /\s/.test(v)) throw Error('参数不对。'); return v; }
function userDir() { return process.env.CREATOR_USER_DIR || path.join(process.env.APPDATA || path.join(os.homedir(), '.config'), NAME); }

// 跑一个 Python 小脚本，回它打印的那一行 JSON；不弹窗口，超时就结束它
function py(script, args, input, timeout = 30000, onAuthorize) {
  return new Promise((resolve, reject) => {
    const child = spawn(require('./python-bin.cjs').resolvePython(), ['-B', path.join(__dirname, script), ...args],
      {windowsHide: true, env: withKey({...process.env, CREATOR_USER_DIR: userDir(), PYTHONIOENCODING: 'utf-8', PYTHONDONTWRITEBYTECODE: '1'})});   // 外部工具的设置是用户在窗口里改的：带回执钥匙
    let line = '', err = '', opening, browserError;
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, timeout);
    createInterface({input: child.stdout, crlfDelay: Infinity}).on('line', next => {
      if (!next.trim()) return;
      if (onAuthorize) {
        let event;
        try { event = JSON.parse(next); } catch { return; }
        if (event.event === 'authorize') {
          if (opening) return;
          opening = Promise.resolve().then(() => onAuthorize(event.url)).catch(() => {
            browserError = Error('打不开登录页面，检查默认浏览器后再试。');
            child.kill();
          });
          return;
        }
      }
      line = next;
    });
    child.stderr.on('data', d => { err += d; });
    child.on('error', () => { clearTimeout(timer); reject(Error('起不了外部工具要用的程序，重开软件再试。')); });
    child.on('close', () => {
      clearTimeout(timer);
      if (timedOut) return reject(Error('外部工具响应超时，再试一次。'));
      if (browserError) return reject(browserError);
      // 程序报错的最后一行多是英文和本机路径，不交给页面
      try { resolve(JSON.parse(line)); } catch { reject(Error(err.trim() ? '外部工具出错了，再试一次。' : '外部工具没有回应，再试一次。')); }
    });
    child.stdin.on('error', () => {});  // The process may exit before it reads a command with no input.
    child.stdin.end(input === undefined ? '' : JSON.stringify(input));
  });
}

function register({ipcMain, openExternal, isTrusted}) {
  let shown = null;
  const logins = new Set();
  function trusted(event) {
    if (isTrusted && !isTrusted(event)) throw Error('这个窗口不能操作外部工具。');
  }
  for (const [op, build] of Object.entries(OPS)) {
    ipcMain.handle('creator:mcp:' + op, (event, ...a) => {
      trusted(event);
      const [args, input] = build(...a);
      return py('import_mcp.py', args, input, LONG[op]);
    });
  }
  ipcMain.handle('creator:mcp:oauth-login', (event, value) => {
    trusted(event);
    const name = toolName(value);
    if (logins.has(name.toLowerCase())) return {ok: false, error: '正在浏览器里登录这个工具。'};
    logins.add(name.toLowerCase());
    const end = Date.now() + 210000;
    return py('../tools/mcp_oauth.py', ['login', '--user-dir', userDir(), '--name', name], undefined, end - Date.now(), url => {
      const target = new URL(url);
      const loopback = process.env.CREATOR_FAKE_ONLY === '1' && target.protocol === 'http:' &&
        ['127.0.0.1', 'localhost'].includes(target.hostname);
      if (target.username || target.password || (target.protocol !== 'https:' && !loopback)) throw Error('登录网址不对。');
      return (openExternal || require('electron').shell.openExternal)(target.href);
    }).then(async login => {
      if (!login.ok) return login;
      try {
        const probe = await py('import_mcp.py', ['probe', name], undefined, Math.max(1, Math.min(LONG.probe, end - Date.now())));
        return {...login, probe};
      } catch (error) {
        return {...login, probe: {ok: false, why: error.message}};
      }
    }).finally(() => logins.delete(name.toLowerCase()));
  });
  ipcMain.handle('creator:mcp:open-page', (event, program) => {
    trusted(event);
    if (!Object.prototype.hasOwnProperty.call(PAGES, program)) throw Error('参数不对。');
    return Promise.resolve((openExternal || require('electron').shell.openExternal)(PAGES[program])).then(() => ({ok: true}));
  });
  ipcMain.handle('creator:mcp:current', event => { trusted(event); return shown; });
  ipcMain.handle('creator:mcp:foreign', (event, folder) => { trusted(event); return py('mcp_project_guard.py', [text(folder)]); });
  ipcMain.on('creator:showing', (event, folder) => {
    if (isTrusted && !isTrusted(event)) return;
    shown = typeof folder === 'string' ? folder : null;
    if (!shown) return;
    const asked = shown;
    py('mcp_project_guard.py', [asked]).then(r => { if (r && !event.sender.isDestroyed()) event.sender.send('creator:mcp:foreign', asked, r); }, () => {});   // 没有别家配置也发（found 为空），换到干净的项目时横幅收起
  });
}

module.exports = {register, OPS, PAGES, userDir, py};
