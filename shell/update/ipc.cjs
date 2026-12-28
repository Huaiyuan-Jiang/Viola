'use strict';
// 热更新接到窗口上：一个 IPC 频道（creator:update，设置里「关于」的更新那一节用），加上打开软件后的后台定时检查。
// 由 shell/boot.cjs 在加载 main.cjs 之前注册，所以不用改 main.cjs。这里出错（比如新版里这个文件坏了）只是不更新，不影响软件启动。
// 开着时不打扰人：查和下都在后台，不弹窗、不发通知、不动窗口；点叉时这里什么都不做，不拖延关闭；新版本只在下次打开时由 boot.cjs 换上。
const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
const {createUpdater} = require('./updater.cjs');
const FIRST_MS = 60e3, EVERY_MS = 6 * 3600e3;

function register({electron, dir, ctx, boot, fetch = null, schedule = true}) {
  const {ipcMain, app, net} = electron;
  const quiet = boot.quiet();
  const up = createUpdater({appRoot: boot.APP_ROOT, dir, boot, ctx, quiet, fetch: fetch || ((u, o) => net.fetch(u, o))});
  const trusted = e => { const f = e && e.senderFrame; return !!f && f === e.sender.mainFrame && /^file:/.test(f.url || '') && /index\.html/.test(f.url || ''); };
  let entry = null;
  if (!quiet && dir) { try { entry = waitForOther({app, dir, boot, ctx}); if (entry === 'exit') return up; } catch (e) { console.error('更新等待：', e && e.code || e); } }
  try { up.afterStart(); } catch (e) { console.error('更新收拾：', e && e.code || e); }
  up.tidy().catch(e => console.error('更新收拾：', e && e.code || e));   // 不等它：删文件在后台线程里做，窗口照常开
  if (!quiet && dir) {
    const lock = {gaveUp: false};   // 只有入口归这一份、等锁等到上限还没拿到，退出才不算新版没开好（别的那一份拿不到锁是该退的，照旧不算）
    quickClose({app, dir, boot, gaveUp: () => lock.gaveUp});
    if (entry === 'mine' || entry === 'took-over') waitLock({app, state: lock});
  }
  ipcMain.handle('creator:update', async (e, op, value) => {
    if (!trusted(e)) throw Error('这个请求不是从小薇主页面发来的。');
    if (op === 'status') return up.status();
    if (op === 'check') { await up.check(true); return up.status(); }
    if (op === 'auto') return up.setAuto(value === true);
    if (op === 'rollback') { const back = await up.rollbackNow(); if (back !== false) try { require('../tally.cjs').count('act.rollback'); } catch {} return back; }   // 这个请求比统计登记得早，它听不到
    if (op === 'restart') {
      if (quiet) return false;
      return new Promise(done => { if (!app.emit('creator:restart-for-update', done)) done(false); });
    }
    throw Error('软件出了问题，这一步没做成：\x1e不认识的操作。');
  });
  if (schedule && !quiet) {
    app.whenReady().then(() => {
      const tick = () => up.check(false).catch(() => {});
      const a = setTimeout(tick, FIRST_MS), b = setInterval(tick, EVERY_MS);
      if (a.unref) a.unref(); if (b.unref) b.unref();
    });
  }
  return up;
}
// 有更新要换时，boot.cjs 在开窗口之前先换文件（杀毒软件扫文件时可能要几十秒）。用户等不及又双击一次：第二份看到第一份占着（运行中.pid），
// boot 不换文件、直接往下加载程序——这时文件正换到一半，第二份会拿到新旧混着的代码，还可能抢先开出窗口。
// 所以：第一份过了入口就在 已过入口.pid 里写下自己的进程号；第二份看到第一份还活着、却还没过入口，就悄悄等它（没有窗口、不占前台），
// 第一份过了入口，第二份直接退出，窗口由第一份开；第一份在入口里没了（被杀），第二份接过来，自己跑一遍入口的收拾（退回没换完的、再换）；等太久就照旧往下走。
// 第二份还没建任何窗口、还没加载程序，用 process.exit 马上退，不让后面的 main.cjs 跑起来。
// 运行中.pid 是这次开机以前写的：写它的那份早没了，进程号被别的程序占了（强制关机重启后常见，不管它当时过没过入口）。
// 这时不等，也不信 boot 的「另一个小薇开着」，直接接过来跑一遍入口的收拾，免得下好的一直不换、换到一半的没人收拾。
// 对方活着、没过入口、可 pid 文件比等的上限还旧：多半是另一份解压的旧版小薇开着（旧代码不写 已过入口.pid），不等也不接手。
const PASSED = '已过入口.pid';
function waitForOther({app, dir, boot, ctx, root = boot.APP_ROOT, limitMs = 180e3, exit = code => process.exit(code), nap = ms => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms)}) {
  const read = f => { try { return Number(fs.readFileSync(path.join(dir, f), 'utf8')) || 0; } catch { return 0; } };
  const alive = pid => { try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; } };
  const pidFile = path.join(dir, '运行中.pid'), passed = () => { try { fs.writeFileSync(path.join(dir, PASSED), String(process.pid)); } catch {} };
  const since = () => { try { return fs.statSync(pidFile).mtimeMs; } catch { return 0; } };
  const takeOver = () => {
    fs.writeFileSync(pidFile, String(process.pid));
    const r = boot.startup(dir, ctx, root);
    if (!r.busy && r.trial) boot.watch({app, dir, root});   // r.trial：新入口只认这个程序文件夹换上的（旧入口照旧是有没有）
    passed(); return 'took-over';
  };
  const owner = read('运行中.pid');
  if (owner === process.pid) { passed(); return 'mine'; }
  if (!owner || !alive(owner)) return 'none';
  const t = since();
  if (t && t < Date.now() - os.uptime() * 1000) return takeOver();
  if (read(PASSED) === owner || !t || t < Date.now() - limitMs) return 'none';
  for (const end = Date.now() + limitMs; Date.now() < end; nap(200)) {
    if (read(PASSED) === owner) { exit(0); return 'exit'; }
    if (!alive(owner)) return takeOver();
  }
  return 'timeout';
}

// 刚换上新版后，boot.cjs 要窗口开好再活 8 秒才算「开好了」，没确认就退出的算一次失败，连着两次就退回。
// 用户自己点叉、正常退出（窗口载入过、没出过没接住的异常、退出码 0）不算失败：把这次启动 boot 多记的那一次还回去。
// 也不算确认：新版要真的开好 8 秒才确认；开不起来、崩掉、被强制结束的照旧算失败。只改一个小状态文件，不拖慢关闭。
function quickClose({app, dir, boot, root = boot.APP_ROOT, gaveUp = () => false}) {
  const t = boot.readState(dir).trial;
  if (!t || !Number.isInteger(t.seq) || t.seq !== boot.installedSeq(root) || typeof app.on !== 'function' || (boot.mine && !boot.mine(t, root))) return;   // 新入口：别的程序文件夹换上的不归这里还
  let loaded = false, crashed = false;
  process.on('uncaughtExceptionMonitor', () => { crashed = true; });
  app.on('browser-window-created', (_, w) => { try { w.webContents.once('did-finish-load', () => { loaded = true; }); } catch {} });
  app.on('quit', (_, code) => {
    // 入口归这一份、等上一份放锁等到上限还是没拿到就退了（waitLock 留的记号）：新版根本没机会开窗口，也不算失败
    if (!(loaded || gaveUp()) || crashed || code) return;
    try { const s = boot.readState(dir); if (s.trial && s.trial.seq === t.seq && s.trial.fails === t.fails) { s.trial.fails = Math.max(0, (t.fails || 0) - 1); boot.saveState(dir, s); } } catch {}
  });
}
// 「只开一个」的锁（main.cjs 的 requestSingleInstanceLock）：拿不到时主程序把消息转给拿着锁的那份，自己马上退。
// 可入口归这一份（waitForOther 回 mine 或 took-over）时，boot 收拾、换文件那会儿没有别的小薇活着，拿着锁的只能是正在退的上一份：
// 刚点叉还没关完、刚被结束还没退干净，或者老版本正在主线程上核对文件、过几秒才处理关窗。这时退了，用户这次双击就什么都没开出来；
// 刚换上新版的，下次启动还会被记一次「没开好」。所以等它放锁：每 0.3 秒再要一次，最多 limitMs，拿到了照常往下开窗口。
// 只等主程序第一次要锁那一下，之后还原。等到了还拿不到，照旧交给主程序（退出），quickClose 不把它算成失败。
function waitLock({app, state = {}, limitMs = 30e3, every = 300, nap = ms => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms), now = Date.now}) {
  if (!app || typeof app.requestSingleInstanceLock !== 'function') return;
  const lock = app.requestSingleInstanceLock;
  app.requestSingleInstanceLock = function (...a) {
    app.requestSingleInstanceLock = lock;
    for (const end = now() + limitMs; ; nap(every)) { const ok = lock.apply(app, a); if (ok || now() >= end) { state.gaveUp = !ok; return ok; } }
  };
}
module.exports = {register, quickClose, waitForOther, waitLock};
