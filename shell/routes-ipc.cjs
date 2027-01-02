'use strict';

const { spawn } = require('node:child_process');
const path = require('node:path');

const OPS = ['list', 'presets', 'validate', 'save', 'set-key', 'clear-key', 'remove', 'key-page', 'probe', 'try'];
// save and probe may try a custom subscription first (tools/relay_check.py): one short message, both ways of talking
const SLOW = new Set(['save', 'probe', 'try']);
const FAILURE = '读不到订阅设置，再试一次。';

function pythonRequest(root, python, userDir, op, payload) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-B', '-m', 'shell.routes_store'], {
      cwd: root,
      env: { ...process.env, CREATOR_USER_DIR: userDir, PYTHONIOENCODING: 'utf-8' },
      windowsHide: true,
      stdio: ['pipe', 'pipe', 'ignore'],
    });
    let output = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(Error(FAILURE));
    }, SLOW.has(op) ? 90_000 : 10_000);
    const fail = () => {
      clearTimeout(timer);
      reject(Error(FAILURE));
    };
    child.on('error', fail);
    child.stdin.on('error', fail);
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', chunk => {
      output += chunk;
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
    child.stdin.end(JSON.stringify({ op, payload }), 'utf8');
  });
}

function register({ ipcMain, userDir, root = path.join(__dirname, '..'),
                    python = require('./python-bin.cjs').resolvePython(), isTrusted, openExternal, request = pythonRequest }) {
  if (!path.isAbsolute(userDir) || typeof isTrusted !== 'function') throw Error(FAILURE);
  for (const op of OPS) {
    ipcMain.handle('creator:routes:' + op, (event, payload = {}) => {
      if (!isTrusted(event)) throw Error('请从设置页使用订阅接入。');
      if (!payload || typeof payload !== 'object' || Array.isArray(payload) ||
          Buffer.byteLength(JSON.stringify(payload)) > 24_000) throw Error('订阅操作有误。');
      if (op !== 'key-page') return request(root, python, userDir, op, payload);
      if (typeof payload.id !== 'string' || Object.keys(payload).length !== 1 || typeof openExternal !== 'function') {
        throw Error('找不到这条订阅的 API Key 页面。');
      }
      return request(root, python, userDir, 'presets', {}).then(presets => {
        const entry = presets.find(preset => preset.id === payload.id);
        if (!entry || new URL(entry.key_page).protocol !== 'https:') throw Error('找不到这条订阅的 API Key 页面。');
        return openExternal(entry.key_page).then(() => true);
      }).catch(() => { throw Error('打不开 API Key 页面。'); });
    });
  }
}

module.exports = { OPS, register, pythonRequest };
