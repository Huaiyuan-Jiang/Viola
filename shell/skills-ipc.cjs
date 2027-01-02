'use strict';

const path = require('node:path');
const { spawn } = require('node:child_process');
const { withKey } = require(path.join(__dirname, 'user_wrote.cjs'));

// 装技能要逐个文件下载，比读列表久得多；其余操作都是读写本地小文件。
const LONG = { install: 600_000 };

function pythonRequest(root, python, userDir, op, payload, task) {
  const failure = '技能这一步没做成，再试一次。';
  return new Promise((resolve, reject) => {
    const env = withKey({ ...process.env, PYTHONIOENCODING: 'utf-8' });   // 装了哪些技能的记录只有用户能改：带回执钥匙
    if (userDir) env.CREATOR_USER_DIR = userDir;
    const child = spawn(python, ['-B', '-m', 'shell.skills_store'], {
      cwd: root, env, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
    });
    let output = '';
    if (task) task.cancel = () => {
      task.cancelled = true;
      child.kill();
      return true;
    };
    const fail = () => {
      clearTimeout(timer);
      reject(Error(task?.cancelled ? '已取消安装。' : failure));
    };
    const timer = setTimeout(() => {
      child.kill();
      fail();
    }, LONG[op] || 10_000);
    child.on('error', fail);
    child.stdin.on('error', fail);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      output += chunk;
      // Python 下载完只发 ready，收到允许才会开始写入。两条消息在主进程排队，取消和许可只能有一个生效。
      if (task && /^ready\r?\n/.test(output)) {
        if (task.cancelled) return;
        task.cancel = null;
        output = '';
        child.stdin.end('go\n');
        return;
      }
      if (output.length > 1_000_000) {
        child.kill();
        fail();
      }
    });
    child.on('close', code => {
      clearTimeout(timer);
      if (code !== 0) return fail();
      try {
        const response = JSON.parse(output);
        if (response.ok === true) return resolve(response.value);
        if (response.ok === false && typeof response.error === 'string') return reject(Error(response.error));
        return fail();
      } catch {
        return fail();
      }
    });
    if (task) child.stdin.write(JSON.stringify({ op, payload, confirm: true }) + '\n');
    else child.stdin.end(JSON.stringify({ op, payload }), 'utf8');
  });
}

const OPS = ['status', 'plan', 'install', 'remove', 'current', 'cancel'];

function register({ ipcMain, isTrusted = () => true, userDir, showing,
                    root = path.join(__dirname, '..'), python = require('./python-bin.cjs').resolvePython(),
                    request = pythonRequest }) {
  const shown = new WeakMap(), tasks = new WeakMap();
  const asFolder = value => typeof value === 'string' && path.isAbsolute(value) ? value : null;
  const current = event => asFolder(showing ? showing(event) : shown.get(event.sender));
  if (!showing) {
    ipcMain.on('creator:showing', (event, folder) => {
      if (isTrusted(event) && event.sender) shown.set(event.sender, asFolder(folder));
    });
  }
  for (const op of OPS) {
    ipcMain.handle('creator:skills:' + op, (event, payload = {}) => {
      if (!isTrusted(event)) throw Error('请从设置页使用技能推荐。');
      if (op === 'current') return current(event);
      if (!payload || typeof payload !== 'object' || Array.isArray(payload) ||
          Buffer.byteLength(JSON.stringify(payload)) > 24_000) throw Error('技能操作参数有误。');
      // 项目永远是设置页此刻正在看的那个，页面传别的项目过来就拒绝。
      if (op === 'cancel') {
        const task = tasks.get(event.sender);
        return task?.id === payload.id && !!task?.cancel?.();
      }
      const folder = current(event);
      if (payload.folder != null && payload.folder !== folder) throw Error('已经换了项目，重新打开这一页再试。');
      if (payload.folder == null && folder) payload = { ...payload, folder };
      const dir = typeof userDir === 'function' ? userDir() : userDir;
      if (op !== 'install' || request !== pythonRequest) return request(root, python, dir, op, payload);
      if (tasks.has(event.sender)) throw Error('正在安装技能，请稍等。');
      const task = { id: payload.id };
      tasks.set(event.sender, task);
      return request(root, python, dir, op, payload, task).finally(() => tasks.delete(event.sender));
    });
  }
}

module.exports = { OPS, register, pythonRequest };
