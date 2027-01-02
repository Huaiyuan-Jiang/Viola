'use strict';
// 统一解析后台使用的 Python 解释器：
// 1. 显式设置的 CREATOR_PYTHON 始终优先
// 2. Windows 保持默认 'python'（与原逻辑一致）
// 3. Linux / macOS 依次回退：仓库自带 .venv/bin/python -> PATH 上的 python3 -> 'python'
const fs = require('node:fs');
const path = require('node:path');
const { absExe } = require('./abs-exe.cjs');

const ROOT = path.join(__dirname, '..');

function isExec(file) {
  try {
    if (!fs.statSync(file).isFile()) return false;
    if (process.platform !== 'win32') fs.accessSync(file, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function resolvePython(env = process.env, root = ROOT) {
  const given = env && env.CREATOR_PYTHON;
  if (given) return given;
  if (process.platform === 'win32') return 'python';
  for (const rel of [['.venv', 'bin', 'python'], ['.venv', 'bin', 'python3']]) {
    const cand = path.join(root, ...rel);
    if (isExec(cand)) return cand;
  }
  const py3 = absExe('python3', env, false);
  if (py3) return py3;
  const py = absExe('python', env, false);
  return py || 'python3';
}

module.exports = { resolvePython };
