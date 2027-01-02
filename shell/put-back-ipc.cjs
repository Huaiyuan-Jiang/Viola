// 「你在成员干活时改的设置被改回了」的横幅背后：creator:putback:list 列出还没处理的几批、restore 放回去、dismiss 不要了。
// 读写都在 put_back.py 里做：它只认窗口钥匙签过名的清单（钥匙经 user_wrote.cjs 的 withKey 交给它，成员拿不到），放回去时还会留回执，
// 有成员正在干活也不会再被改回。页面每次切项目、窗口回到前台时问一次，另外每分钟看一眼「未生效的改动」文件夹变没变，变了才起 Python。
const path = require('node:path');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const {withKey} = require('./user_wrote.cjs');
const {coreDir} = require('./prefs.cjs');

const NAME = /^[0-9]{8}-[0-9]{6}-[0-9]+-[0-9]+$/;

function py(args, timeout = 20000) {
  return new Promise((resolve, reject) => {
    const child = spawn(require('./python-bin.cjs').resolvePython(), ['-B', path.join(__dirname, 'put_back.py'), ...args],
      {windowsHide: true, env: withKey({...process.env, CREATOR_USER_DIR: coreDir(), PYTHONIOENCODING: 'utf-8', PYTHONDONTWRITEBYTECODE: '1'})});
    let out = '';
    const timer = setTimeout(() => child.kill(), timeout);
    child.stdout.on('data', d => { out += d; });
    child.on('error', () => { clearTimeout(timer); reject(Error('软件没能读到被改回的设置，稍后再试。')); });
    child.on('close', () => {
      clearTimeout(timer);
      let got = null; try { got = JSON.parse(out.trim().split('\n').pop()); } catch {}
      if (!got) return reject(Error('软件没能读到被改回的设置，稍后再试。'));
      if (typeof got.error === 'string') return reject(Error(got.error));
      resolve(got);
    });
  });
}

// 「未生效的改动」里有哪几批（只看名字，不起 Python）：和上次一样就不用再问
function seen() { try { return fs.readdirSync(path.join(coreDir(), '未生效的改动')).filter(n => NAME.test(n)).sort().join(','); } catch { return ''; } }

function register({ipcMain, isTrusted, win}) {
  const trusted = event => { if (isTrusted && !isTrusted(event)) throw Error('这个窗口不能做这件事。'); };
  const name = v => { if (typeof v !== 'string' || !NAME.test(v)) throw Error('参数不对。'); return v; };
  ipcMain.handle('creator:putback:list', async event => { trusted(event); return py(['list']); });
  ipcMain.handle('creator:putback:restore', async (event, v) => {
    trusted(event);
    const done = await py(['restore', name(v)]);
    if ((done.restored || []).includes('shell-settings.json')) require('./safe-json.cjs').takeFromDisk();   // 不然下一次记深浅色又把采用的盖回去
    if ((done.restored || []).includes('反馈设置.json')) require('./feedback.cjs').takeFromDisk();
    return done;
  });
  ipcMain.handle('creator:putback:dismiss', async (event, v) => { trusted(event); return py(['dismiss', name(v)]); });
  let last = seen();
  const timer = setInterval(() => {
    const now = seen();
    if (now === last) return;
    last = now;
    const w = typeof win === 'function' ? win() : win;
    if (w && !w.isDestroyed()) w.webContents.send('creator:putback:changed');
  }, 60000);
  if (timer.unref) timer.unref();
}

module.exports = {register, py, seen};
