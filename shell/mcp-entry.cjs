// 别的 AI 软件（Claude Code、Codex 等）里写的那一条：窗口这头拿命令、当场试一句、给不认识的软件一段能复制的接法。
// 背后是 headless/link.py（入口程序、指向）和 headless/mcp.py（MCP 服务）。
//   const E = require('./mcp-entry.cjs')
//   await E.entry({from: 'codex'})            → {name: 'xiaowei', command, args}（入口程序和「指向.txt」顺手备好）
//   await E.tryOnce({command, args})          → {ok: true, version} 或 {ok: false, why}：照别家那样起这条命令，走一遍 MCP 握手、调 xiaowei_try，不起 AI、不花钱
//   await E.snippet('other')                  → {json, cli}：设置页「不认识的工具」那段
'use strict';
const path = require('node:path');
const {spawn} = require('node:child_process');

const ROOT = path.join(__dirname, '..');
const FROM = {'claude-code': 'Claude Code', codex: 'Codex', 'gemini-cli': 'Gemini CLI', opencode: 'OpenCode',
  cursor: 'Cursor', trae: 'Trae', codebuddy: 'CodeBuddy', dsh: 'DeepSeek Harness', other: '别的 AI'};   // headless/link.py FROM，同一份
const NAME = 'xiaowei';
const python = () => require('./python-bin.cjs').resolvePython();

// python -m headless mcp-entry --from X：回一行 JSON
function entry({from = 'other'} = {}) {
  if (!Object.prototype.hasOwnProperty.call(FROM, from)) return Promise.reject(Error('不认识的来源：' + from));
  return new Promise((resolve, reject) => {
    const p = spawn(python(), ['-X', 'utf8', '-B', '-m', 'headless', 'mcp-entry', '--from', from], {cwd: ROOT, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe']});
    const out = [];
    p.stdout.on('data', c => out.push(c));
    p.stderr.on('data', () => {});
    p.on('error', () => reject(Error('小薇的入口程序没放好：找不到软件自带的 Python。')));
    p.on('close', () => {
      let got = null;
      try { got = JSON.parse(Buffer.concat(out).toString('utf8').trim().split(/\r?\n/).pop()); } catch { got = null; }
      if (got && got.ok) resolve({name: got.name, command: got.command, args: got.args});
      else reject(Error(got && got.why || '小薇的入口程序没放好。'));
    });
  });
}

// 起这条命令，像别家那样说 MCP：initialize → tools/list → tools/call xiaowei_try。超时、起不来、回话不对，都回一句大白话
function tryOnce({command, args = []}, {timeoutMs = 20000, env = process.env} = {}) {
  return new Promise(resolve => {
    let done = false, buf = '', err = '';
    let p;
    const finish = r => { if (done) return; done = true; clearTimeout(timer); try { p && p.kill(); } catch {} resolve(r); };
    const timer = setTimeout(() => finish({ok: false, why: '小薇太久没回话。电脑可能很忙，等一会儿再试。'}), timeoutMs);
    try {
      p = spawn(command, args, {windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'], env});
    } catch (e) { finish({ok: false, why: '小薇的入口程序起不来。'}); return; }
    const send = m => { try { p.stdin.write(JSON.stringify(Object.assign({jsonrpc: '2.0'}, m)) + '\n'); } catch {} };
    p.on('error', () => finish({ok: false, why: '小薇的入口程序起不来。'}));
    p.on('close', code => finish({ok: false, why: (err.trim().split(/\r?\n/).pop() || '').slice(0, 200) || '小薇的入口程序没回话就退出了（' + code + '）。'}));
    p.stderr.on('data', c => { err += c.toString('utf8'); if (err.length > 8000) err = err.slice(-4000); });
    p.stdout.on('data', c => {
      buf += c.toString('utf8');
      let at;
      while ((at = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, at).trim(); buf = buf.slice(at + 1);
        if (!line) continue;
        let m; try { m = JSON.parse(line); } catch { finish({ok: false, why: '小薇回的话认不出。'}); return; }
        if (m.id === 1) {
          if (!m.result || !m.result.serverInfo) { finish({ok: false, why: '小薇没接上。'}); return; }
          send({method: 'notifications/initialized'});
          send({id: 2, method: 'tools/list'});
        } else if (m.id === 2) {
          const tools = (m.result && m.result.tools) || [];
          if (!tools.some(t => t.name === 'xiaowei_try')) { finish({ok: false, why: '小薇这边没有可用的功能。'}); return; }
          send({id: 3, method: 'tools/call', params: {name: 'xiaowei_try', arguments: {}}});
        } else if (m.id === 3) {
          const r = m.result || {};
          const got = r.structuredContent || {};
          finish(r.isError || !got.ok ? {ok: false, why: '小薇没试通。'} : {ok: true, version: got.version || ''});
        }
      }
    });
    send({id: 1, method: 'initialize', params: {protocolVersion: '2025-06-18', capabilities: {}, clientInfo: {name: 'xiaowei-self-check', version: '1'}}});
  });
}

// 设置页「不认识的工具」：一段标准的 MCP 配置，和两三行命令行用法
async function snippet(from = 'other') {
  const e = await entry({from});
  const json = JSON.stringify({mcpServers: {[NAME]: {command: e.command, args: e.args}}}, null, 2);
  const q = s => /[\s"]/.test(s) ? '"' + s.replace(/"/g, '\\"') + '"' : s;
  const cli = [
    '能接外部工具的软件：把上面这段加进它的配置。',
    '只能跑命令的软件：' + q(e.command) + ' cli run <项目文件夹> "要做的事"',
    '看还有哪些命令：' + q(e.command) + ' cli --help',
  ].join('\n');
  return {json, cli};
}

module.exports = {entry, tryOnce, snippet, FROM, NAME};
