'use strict';
// 内置动画的工具（shell/anim_engine.py）：窗口问「能不能做动画」、叫主进程下载并核对动画工具，进度推回窗口。
// 下载只在主进程这边起（插件按约定不写工作目录以外），一次只下一份；窗口关了或用户点停，就给引擎发 cancel，它删掉半截。
// creator:anim(op, payload)：
//   'status'          → check 的那一行 JSON（ready、missing、download_mb、minutes、browser、encoder、say），外加 code（引擎的退出码）、preparing
//   'prepare'         → {started:true}；payload.only 可选，'hyperframes,sculta,browser' 里挑。进度走 creator:anim-event
//   'cancel-prepare'  → {cancelled:bool}
// creator:anim-event：{type:'prepare', stage:'queued'|'download'|'verify'|'done'|'failed', what, received, total, code, why}
const path = require('node:path');
const { spawn } = require('node:child_process');

const STATUS_WAIT = 60000;   // check 最坏要探三种显卡编码，每种最多 10 秒，再加核对文件
const ONLY = /^(hyperframes|sculta|browser)(,(hyperframes|sculta|browser))*$/;

function engineArgs(root, args) { return ['-B', path.join(root, 'shell', 'anim_engine.py'), ...args]; }

function register({ ipcMain, isTrusted, root = path.join(__dirname, '..'), python = require('./python-bin.cjs').resolvePython(), checking = false, spawnPython = null }) {
  if (typeof isTrusted !== 'function') throw Error('内置动画：缺少窗口校验。');
  const run = spawnPython || (args => spawn(python, engineArgs(root, args), {
    cwd: root, env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
  }));
  let job = null;   // {child, sender, result, cancelled}
  const send = (sender, event) => { try { if (sender && !sender.isDestroyed()) sender.send('creator:anim-event', event); } catch {} };

  function status() {
    return new Promise(resolve => {
      let child;
      try { child = run(['check']); } catch { return resolve({ ready: false, code: -1, say: '动画工具查不了，请重新安装小薇。' }); }
      let out = '';
      const timer = setTimeout(() => { try { child.kill(); } catch {} }, STATUS_WAIT);
      child.stdout.on('data', d => { out += d.toString('utf8'); });
      child.on('error', () => {});
      child.on('close', code => {
        clearTimeout(timer);
        let info = null;
        try { info = JSON.parse(out.trim().split(/\r?\n/).pop()); } catch {}
        resolve(Object.assign(info && typeof info === 'object' ? info : { ready: false, say: '动画工具查不了。' }, { code, preparing: !!job }));
      });
      try { child.stdin.end(); } catch {}
    });
  }

  function prepare(sender, only) {
    if (job) { job.sender = sender; return { started: true }; }
    if (checking) throw Error('自查时不下载动画工具。');
    const args = ['prepare', '--confirm-place'];
    if (only !== undefined) {
      if (typeof only !== 'string' || !ONLY.test(only)) throw Error('要下载的东西写得不对。');
      args.push('--only', only);
    }
    let child;
    try { child = run(args); } catch { child = null; }
    if (!child) { send(sender, { type: 'prepare', stage: 'failed', code: 'unknown', why: '动画工具下载起不来，请重新安装小薇。' }); return { started: false }; }
    job = { child, sender, result: null, cancelled: false };
    send(sender, { type: 'prepare', stage: 'queued' });
    let buf = '';
    child.stdout.on('data', d => {
      buf += d.toString('utf8');
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        let e;
        try { e = JSON.parse(line); } catch { continue; }
        if (!e || typeof e.stage !== 'string') continue;
        if (e.stage === 'placing') {
          job.placing = e.what;
          if (!job.cancelled) { try { child.stdin.write('go\n'); } catch {} }
          continue;
        }
        if (e.what !== job.placing) job.placing = null;
        if (e.stage === 'download') send(job.sender, { type: 'prepare', stage: 'download', what: String(e.what || ''), received: Number(e.received) || 0, total: Number(e.total) || null });
        else if (e.stage === 'verify') send(job.sender, { type: 'prepare', stage: 'verify', what: String(e.what || '') });
        else if (e.stage === 'done' || e.stage === 'failed') job.result = e;
      }
    });
    child.stdin.on('error', () => {});
    child.on('error', () => {});
    child.on('close', () => {
      const j = job;
      job = null;
      const r = j.result || { stage: 'failed', code: j.cancelled ? 'cancelled' : 'unknown', why: '' };
      send(j.sender, !j.cancelled && r.stage === 'done' ? { type: 'prepare', stage: 'done' }
        : { type: 'prepare', stage: 'failed', code: j.cancelled ? 'cancelled' : String(r.code || 'unknown'), why: typeof r.why === 'string' ? r.why : '' });
    });
    return { started: true };
  }

  function cancel() {
    if (job?.placing) return { cancelled: false, why: '正在换入动画工具，这一步不能取消。' };
    if (!job || job.result) return { cancelled: false };
    job.cancelled = true;
    try { job.child.stdin.write('cancel\n'); } catch {}
    return { cancelled: true };
  }

  ipcMain.handle('creator:anim', async (event, op, payload) => {
    if (!isTrusted(event)) throw Error('内置动画：窗口不对。');
    const p = payload && typeof payload === 'object' ? payload : {};
    switch (op) {
      case 'status': return status();
      case 'prepare': return prepare(event.sender, p.only);
      case 'cancel-prepare': return cancel();
      default: throw Error('内置动画操作有误。');
    }
  });

  return {
    status, prepare, cancel,
    shutdown() { if (job) { job.cancelled = true; try { job.child.stdin.end(); } catch {} } },   // 引擎读到 stdin 关了就停下、删半截
  };
}

module.exports = { register, engineArgs };
