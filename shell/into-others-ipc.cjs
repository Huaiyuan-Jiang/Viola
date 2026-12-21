'use strict';
// 把小薇装进别家 AI（第一次打开那一步、设置页）：页面经 preload 的 creator.intoOthers(op, payload) 调到这里，背后是 shell/into_others.py。
// 安全：只认主窗口；页面只能给家的编号（固定清单里的），给不了路径和命令；一次只跑一个（两个窗口、连点都排队，不会两个进程同时改同一份别家配置）。
const {spawn} = require('node:child_process');
const path = require('node:path');
const os = require('node:os');

const HOSTS = ['claude', 'codex', 'gemini', 'opencode', 'kimi', 'cursor', 'trae', 'workbuddy', 'codebuddy'];
// 接口约定.md 第 2 节：--from 写的是哪一家
const FROM = {claude: 'claude-code', codex: 'codex', gemini: 'gemini-cli', kimi: 'kimi-code', opencode: 'opencode', cursor: 'cursor', trae: 'trae', workbuddy: 'workbuddy', codebuddy: 'codebuddy'};
const NOT_YET = '这一版的小薇还不能被别的 AI 叫，更新以后再装。';
// 甲的 mcp-entry.cjs（接口约定第 1、3、4 节）：命令向它要，不自己拼。还没合进来时照实说
function entryModule() {
  // 真窗口自查（CREATOR_SMOKE）可以换一个假的入口，起的是不花钱的假小薇服务；正式打开时这个变量不认
  const fake = process.env.CREATOR_SMOKE === '1' && process.env.CREATOR_HOOKUP_ENTRY;
  try { return require(fake || './mcp-entry.cjs'); } catch { return null; }
}
const WAITS = {status: 20000, snippet: 20000, answer: 20000, install: 180000, uninstall: 60000, try: 90000};
const APP = '小薇';

function userDir(env = process.env) { return env.CREATOR_USER_DIR || path.join(env.APPDATA || path.join(os.homedir(), '.config'), APP); }
function ids(v, many) {
  const list = Array.isArray(v) ? v : [v];
  if (!list.length || list.length > HOSTS.length || (!many && list.length !== 1) || !list.every(x => HOSTS.includes(x))) throw Error('参数不对。');
  return [...new Set(list)];
}
// 页面给的 → into_others.py 的参数
function argsOf(op, p) {
  p = p && typeof p === 'object' ? p : {};
  if (op === 'status') return [op];
  if (op === 'snippet') return [op, ...(p.host === undefined ? [] : ids(p.host, false))];
  if (op === 'answer') { if (p.answer !== 'yes' && p.answer !== 'no') throw Error('参数不对。'); return [op, p.answer]; }
  if (op === 'install') return [op, ...ids(p.hosts, true)];
  if (op === 'uninstall' || op === 'try') return [op, ...ids(p.host, false)];
  throw Error('参数不对。');
}

function run(root, python, args, wait, spec) {
  return new Promise((resolve, reject) => {
    const child = spawn(python, ['-B', path.join(root, 'shell', 'into_others.py'), ...args],
      {windowsHide: true, cwd: root, env: {...process.env, CREATOR_USER_DIR: userDir(), PYTHONIOENCODING: 'utf-8', PYTHONDONTWRITEBYTECODE: '1', ...(spec ? {CREATOR_HOOKUP_SPEC: JSON.stringify(spec)} : {})}});
    let out = '', timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, wait);
    child.stdout.on('data', d => { out += d; });
    child.stderr.on('data', () => {});   // 报错的原文多是英文和本机路径，不交给页面
    child.on('error', () => { clearTimeout(timer); reject(Error('这一步没做成，重开小薇再试。')); });
    child.on('close', () => {
      clearTimeout(timer);
      if (timedOut) return reject(Error('等太久了，再试一次。'));
      const line = out.trim().split(/\r?\n/).pop();
      try { resolve(JSON.parse(line)); } catch { reject(Error('这一步没做成，再试一次。')); }
    });
    child.stdin.on('error', () => {}); child.stdin.end();
  });
}

function register({ipcMain, isTrusted, root = path.join(__dirname, '..'), python = process.env.CREATOR_PYTHON || 'python', entry = entryModule}) {
  let chain = Promise.resolve();
  // 装、试：一家一家来，每家先向 mcp-entry 要它那条命令（--from 这一家），交给 into_others.py 写进那家的配置、照写进去的那条试一句
  async function perHost(args) {
    const [op, ...hosts] = args, E = entry(), results = [];
    if (op === 'install') { try { await run(root, python, ['answer', 'yes'], WAITS.answer); } catch { /* 记不下来不挡着装 */ } }
    for (const host of hosts) {
      let spec;
      try {
        if (!E || typeof E.entry !== 'function') throw Error(NOT_YET);
        spec = await E.entry({from: FROM[host]});
      } catch (e) { results.push({id: host, ok: false, why: String(e && e.message || NOT_YET)}); continue; }
      let r;
      try { r = await run(root, python, [op, host], WAITS[op], spec); } catch (e) { r = {why: String(e && e.message || '')}; }
      results.push(...(r && Array.isArray(r.results) ? r.results : [{id: host, ok: false, why: r && r.why || '这一步没做成，再试一次。'}]));
    }
    return {ok: results.every(r => r.ok), results};
  }
  async function snippet(args) {
    const E = entry(), from = args[1] ? FROM[args[1]] : 'other';
    if (E && typeof E.snippet === 'function') { const s = await E.snippet(from); return {ok: true, json: s.json, cli: s.cli}; }
    return run(root, python, args, WAITS.snippet);
  }
  ipcMain.handle('creator:into-others', (event, op, payload) => {
    if (!isTrusted(event)) throw Error('请在小薇的主窗口里操作。');
    const args = argsOf(String(op || ''), payload);
    const job = chain.then(() => args[0] === 'install' || args[0] === 'try' ? perHost(args) : args[0] === 'snippet' ? snippet(args) : run(root, python, args, WAITS[args[0]]));
    chain = job.catch(() => {});
    return job;
  });
}

module.exports = {register, argsOf, HOSTS, FROM};
