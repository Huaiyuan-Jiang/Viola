// 把小薇装进别家 AI：页面那一步（shell/lite/into-others.js）和主进程口子（shell/into-others-ipc.cjs）。不起窗口、不碰真的配置。
const test = require('node:test'), assert = require('node:assert/strict');
const O = require('../lite/into-others.js');
const ipc = require('../into-others-ipc.cjs');

const H = (id, found, auto, installed, providers) => ({id, title: id.toUpperCase(), found, auto, installed, providers});
const STATUS = {ok: true, asked: null, hosts: [H('claude', true, true, false, ['claude']), H('codex', false, true, false, ['codex']),
  H('gemini', true, true, true, ['gemini', 'agy']), H('cursor', true, false, false, []), H('opencode', true, true, false, ['opencode'])]};

test('电脑上认出来、还没装的都列；刚选的那一家勾上排最前，其余不勾', () => {
  const ids = (l) => l.map(h => h.id + (h.checked ? '+' : ''));
  assert.deepEqual(ids(O.candidates(STATUS, 'opencode')), ['opencode+', 'claude', 'cursor']);
  assert.deepEqual(ids(O.candidates(STATUS, 'claude')), ['claude+', 'cursor', 'opencode']);
  assert.deepEqual(ids(O.candidates(STATUS, 'deepseek')), ['claude', 'cursor', 'opencode']);   // 选 DeepSeek 的也看得到这一步
  assert.deepEqual(ids(O.candidates(STATUS, 'own-opencode')), ['opencode+', 'claude', 'cursor']);
  assert.deepEqual(O.candidates({hosts: [H('codex', false, true, false, ['codex'])]}, 'codex'), []);   // 一家都没认出：不出这一步
});

function fakeCtx(replies) {
  const calls = [], ctx = {calls, painted: 0, TX: {}, esc: s => String(s), paint() { ctx.painted++; }, openSheet(w) { ctx.sheet = w; }, copyText: s => { ctx.copied = s; return Promise.resolve(); },
    C: {intoOthers(op, p) { calls.push([op, p]); const r = replies[op]; return r instanceof Error ? Promise.reject(r) : Promise.resolve(typeof r === 'function' ? r(p) : r); }}};
  return ctx;
}

test('选好以后：问过就不再问；没对应的软件就不出这一步', async () => {
  let ctx = fakeCtx({status: {...STATUS, asked: 'no'}}), m = O.make(ctx);
  await m.afterPick('claude');
  assert.equal(m.stepOn(), false);
  ctx = fakeCtx({status: STATUS}); m = O.make(ctx);
  const p = m.afterPick('claude');
  assert.equal(m.stepOn(), true);   // 先出「正在看」，不闪回首页
  await p;
  assert.equal(m.stepOn(), true);
  assert.match(m.stepHTML(''), /CLAUDE/);
  assert.match(m.stepHTML(''), /data-act="othyes"/);
  ctx = fakeCtx({status: {ok: true, asked: null, hosts: [H('codex', false, true, false, ['codex'])]}}); m = O.make(ctx);
  await m.afterPick('codex');
  assert.equal(m.stepOn(), false);
});

test('只给勾了的写配置；不能自动写的给复制和去哪粘贴；点「否」记下不再问', async () => {
  const ctx = fakeCtx({status: STATUS, install: p => ({ok: false, results: p.hosts.map(id => ({id, title: id === 'claude' ? 'Claude Code' : id, ok: true, tried: {ok: false, why: '起不来'}}))}), answer: {ok: true}});
  const m = O.make(ctx);
  await m.afterPick('claude');
  assert.match(m.stepHTML(''), /data-v="claude" checked/);
  assert.doesNotMatch(m.stepHTML(''), /data-v="opencode" checked/);
  m.acts.othtick({dataset: {v: 'claude'}});
  assert.match(m.stepHTML(''), /id="oth-yes" disabled/);   // 一家都没勾：「好」点不了
  m.acts.othtick({dataset: {v: 'claude'}}); m.acts.othtick({dataset: {v: 'cursor'}});
  m.acts.othyes();
  assert.match(m.stepHTML(''), /spin/);
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(ctx.calls.find(c => c[0] === 'install')[1], {hosts: ['claude']});   // Cursor 不写文件，OpenCode 没勾
  const html = m.stepHTML('');
  assert.match(html, /Claude Code：装好了，但没叫通。起不来/);
  assert.match(html, /CURSOR：点「复制」[^]*data-act="othcopy" data-v="cursor"/);
  assert.doesNotMatch(html, /复制好了/);   // 还没复制，不说复制好了
  m.acts.othdone();
  assert.equal(m.stepOn(), false);
  await m.afterPick('claude');
  m.acts.othno();
  assert.equal(m.stepOn(), false);
  assert.deepEqual(ctx.calls.at(-1), ['answer', {answer: 'no'}]);
});

test('设置页：列认出来的和装过的，装好的能试能卸，认得但不能自动装的说要自己接，能复制接法', async () => {
  const ctx = fakeCtx({status: STATUS, snippet: {ok: true, json: '{"mcpServers":{}}'}, uninstall: {ok: true, results: [{id: 'gemini', ok: true}]}});
  const m = O.make(ctx);
  await m.load();
  const html = m.sheetHTML(t => '<h2>' + t + '</h2>');
  assert.match(html, /data-host="claude"[^]*data-act="othon"/);
  assert.match(html, /data-host="gemini"[^]*data-act="othoff"[^]*/);
  assert.match(html, /data-host="cursor"[^]*粘贴进去[^]*data-act="othcopy" data-v="cursor"/);
  assert.doesNotMatch(html, /data-host="codex"/);
  m.acts.othoff({dataset: {v: 'gemini'}});
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(ctx.calls.find(c => c[0] === 'uninstall')[1], {host: 'gemini'});
  assert.match(m.sheetHTML(t => t), /卸掉了/);   // 卸掉的结果不说成「装好了」
  assert.doesNotMatch(m.sheetHTML(t => t), /装好了，能用/);
  m.acts.othcopy({dataset: {v: 'cursor'}});
  await new Promise(r => setTimeout(r, 5));
  assert.equal(ctx.copied, '{"mcpServers":{}}');
  assert.deepEqual(ctx.calls.find(c => c[0] === 'snippet')[1], {host: 'cursor'});
});

test('设置页读状态失败：说清楚、给「再看一次」，不一直转圈', async () => {
  const ctx = fakeCtx({status: Error('等太久了，再试一次。')});
  const m = O.make(ctx);
  await m.load();
  const html = m.sheetHTML(t => t);
  assert.match(html, /等太久了/);
  assert.match(html, /data-act="othreload"/);
  assert.doesNotMatch(html, /spin/);
});

test('界面字不带内部叫法', () => {
  for (const [k, v] of Object.entries(O.WORDS)) assert.doesNotMatch(v, /MCP|ACP|headless|命令行|JSON/i, k);
});

test('主进程口子只收固定的家编号，收不了路径和命令', () => {
  assert.deepEqual(ipc.argsOf('install', {hosts: ['claude', 'codex', 'claude']}), ['install', 'claude', 'codex']);
  assert.deepEqual(ipc.argsOf('uninstall', {host: 'codex'}), ['uninstall', 'codex']);
  assert.deepEqual(ipc.argsOf('answer', {answer: 'no'}), ['answer', 'no']);
  assert.deepEqual(ipc.argsOf('snippet', {}), ['snippet']);
  assert.deepEqual(ipc.argsOf('snippet', {host: 'workbuddy'}), ['snippet', 'workbuddy']);
  for (const [op, p] of [['install', {hosts: ['../x']}], ['install', {hosts: []}], ['uninstall', {host: ['claude', 'codex']}], ['try', {host: 'a/b'}], ['answer', {answer: 'maybe'}], ['rm', {}]])
    assert.throws(() => ipc.argsOf(op, p), /参数不对/);
});

test('主进程口子只认主窗口；命令向 mcp-entry 要（--from 写这一家），要不到就照实说，不起 Python', async () => {
  let handler; const ipcMain = {handle(name, fn) { assert.equal(name, 'creator:into-others'); handler = fn; }};
  const asked = [];
  const E = {entry: async o => { asked.push(o.from); if (o.from === 'codex') throw Error('小薇还没打开过一次'); return {name: 'xiaowei', command: 'x', args: ['--from', o.from]}; },
    snippet: async from => ({json: '{"mcpServers":{"xiaowei":{}}}', cli: from})};
  ipc.register({ipcMain, isTrusted: e => e.ok, python: 'no-such-python-for-test', entry: () => E});
  assert.throws(() => handler({ok: false}, 'status'), /主窗口/);
  const r = await handler({ok: true}, 'install', {hosts: ['codex', 'claude']});
  assert.deepEqual(asked, ['codex', 'claude-code']);   // 「好」先记下答过（起 Python，这里起不来不挡着），再一家一家要命令
  assert.equal(r.ok, false);
  assert.deepEqual(r.results[0], {id: 'codex', ok: false, why: '小薇还没打开过一次'});
  assert.equal(r.results[1].id, 'claude');   // Python 起不来：这一家照实说没做成
  assert.equal((await handler({ok: true}, 'snippet', {host: 'workbuddy'})).cli, 'workbuddy');
  ipc.register({ipcMain, isTrusted: () => true, python: 'no-such-python-for-test', entry: () => null});
  assert.match((await handler({}, 'try', {host: 'claude'})).results[0].why, /更新以后/);
});
