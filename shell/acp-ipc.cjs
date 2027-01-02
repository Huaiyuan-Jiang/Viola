'use strict';
// 会说 ACP 的 AI 程序（tools/acp_seats.py，核心那边 core/bases/acp.py）：设置「AI 服务」页里列出、看完整启动命令、确认、填 Key、试一下、自己加一个。
// 只认受信页面；Key 只经这里进后台、从不回页面；每个操作起一次 python -B -m tools.acp_seats，一行 JSON 进出。
const { spawn } = require('node:child_process');
const path = require('node:path');

const OPS = ['list', 'save', 'remove', 'confirm', 'revoke', 'set-secret', 'clear-secret', 'try', 'homepage'];
const FAILURE = '读不到 AI 程序的接入设置，再试一次。';
const WAIT = { try: 75_000 };   // 「试一下」要等程序起来回话（后台最多等 30 秒）；别的都是读写几个小文件

function pythonRequest(root, python, userDir, op, payload) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-B', '-m', 'tools.acp_seats'], {
      cwd: root,
      env: { ...process.env, CREATOR_USER_DIR: userDir, PYTHONIOENCODING: 'utf-8' },
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'ignore'],
    });
    let output = '';
    let done = false;
    const finish = (fn, value) => { if (!done) { done = true; clearTimeout(timer); fn(value); } };
    const timer = setTimeout(() => { child.kill(); finish(reject, Error(FAILURE)); }, WAIT[op] || 20_000);
    child.on('error', () => finish(reject, Error(FAILURE)));
    child.stdin.on('error', () => finish(reject, Error(FAILURE)));
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      output += chunk;
      if (output.length > 1_000_000) { child.kill(); finish(reject, Error(FAILURE)); }
    });
    child.on('close', () => {
      try {
        const answer = JSON.parse(output);
        if (answer.ok === true) return finish(resolve, answer.value);
        if (answer.ok === false && typeof answer.error === 'string') return finish(reject, Error(answer.error));
      } catch { /* 下面一句话 */ }
      finish(reject, Error(FAILURE));
    });
    child.stdin.end(JSON.stringify({ op, payload }) + '\n', 'utf8');
  });
}

function register({ ipcMain, userDir, root = path.join(__dirname, '..'), python = require('./python-bin.cjs').resolvePython(), isTrusted, openExternal,
                    request = pythonRequest }) {
  if (!path.isAbsolute(userDir) || typeof isTrusted !== 'function') throw Error(FAILURE);
  for (const op of OPS) {
    ipcMain.handle('creator:acp:' + op, (event, payload = {}) => {
      if (!isTrusted(event)) throw Error('请从设置页接 AI 程序。');
      if (!payload || typeof payload !== 'object' || Array.isArray(payload) || Buffer.byteLength(JSON.stringify(payload)) > 64_000) throw Error('接入操作有误。');
      if (op !== 'homepage') return request(root, python, userDir, op, payload);
      if (typeof payload.id !== 'string' || typeof openExternal !== 'function') throw Error('找不到这个程序的官网。');
      return request(root, python, userDir, 'list', {}).then(rows => {   // 只开接入单里写的那个 https 网址，页面给的网址一概不认
        const row = (rows || []).find(r => r.id === payload.id);
        if (!row || !row.homepage || new URL(row.homepage).protocol !== 'https:') throw Error('找不到这个程序的官网。');
        return openExternal(row.homepage).then(() => true);
      });
    });
  }
}

module.exports = { OPS, register, pythonRequest };
