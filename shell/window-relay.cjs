// 手机远控的服务进程（remote/server.py）是这个窗口起的时候，手机对一个项目说的话和改项目的几件事交给窗口自己办（remote/handoff.py 是另一头）。
// 为什么：一个项目同一时刻只能由一个进程开着（项目锁）。窗口开着这个项目时，服务进程再去开就被挡回「另一个窗口正在使用这个项目」；
// 服务进程开着时，窗口里又打不开。交给窗口以后，打开、交话、补一句、回答、叫停、「同意」检查清单、「放行」一项检查都由窗口里这个项目的桥接来做（没开着就在后台开，
// 和排队的话轮到时一样，不换眼前的页面），活在窗口里跑、窗口里看得到，两边不再抢锁。读状态、读文件还是服务进程自己读，不用锁。
// 只听本机回环地址；每次启动换一个随机口令，只放进起服务进程的那一份环境（serveEnv），不进本进程的 process.env，
// 成员的程序从别的进程继承环境也拿不到。口令不对一律 403，服务进程收到 403 就当窗口不在，照原来自己做。
'use strict';
const http = require('node:http');
const crypto = require('node:crypto');

const MAX_BODY = 64 * 1024;
const KINDS = new Set(['open', 'ask', 'tell', 'answer', 'cancel', 'approve', 'waive']);
// 窗口桥接里的方法名和手机那边不一样的：「同意」清单是检查工坊的 approve
const METHOD = {approve: f => ['checksWorkshop', {op: 'approve', version: f.version}]};
const CLOSING = '电脑上的小薇正在退出，等它重新打开再发。';
const FAILED = '电脑上的小薇没做成这件事。';

// pool：bridges.cjs 的 Bridges（main.cjs 里那一个）；isClosing()：窗口开始退出了没有
function start({pool, isClosing = () => false, host = '127.0.0.1'}) {
  const token = crypto.randomBytes(32).toString('base64url');
  const want = Buffer.from(token);
  let url = null;
  const server = http.createServer((req, res) => {
    const reply = (code, body) => {
      const data = Buffer.from(JSON.stringify(body));
      res.writeHead(code, {'content-type': 'application/json; charset=utf-8', 'content-length': data.length});
      res.end(data);
    };
    const got = Buffer.from(String(req.headers['x-creator-relay'] || ''));
    if (req.method !== 'POST' || req.url !== '/talk' || got.length !== want.length || !crypto.timingSafeEqual(got, want)) {
      req.resume(); reply(403, {ok: false}); return;
    }
    const chunks = []; let size = 0, over = false;
    req.on('data', c => { size += c.length; if (size > MAX_BODY) { over = true; req.destroy(); } else chunks.push(c); });
    req.on('end', () => {
      if (over) return;
      let msg;
      try { msg = JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { reply(400, {ok: false, error: '参数不对。'}); return; }
      talk(msg).then(result => reply(200, {ok: true, result}), err => reply(err.status || 409, {ok: false, error: err.words || FAILED}));
    });
    req.on('error', () => {});
  });

  const refuse = (words, status = 409) => Object.assign(new Error(words), {words, status});
  async function talk(msg) {
    const kind = msg && msg.method, folder = msg && msg.folder, fields = msg && msg.fields;
    if (!KINDS.has(kind) || typeof folder !== 'string' || !folder.trim() || !fields || typeof fields !== 'object' || Array.isArray(fields)) throw refuse('参数不对。', 400);
    if (isClosing()) throw refuse(CLOSING, 503);
    let entry;
    try { entry = await pool.wake(folder); } catch (e) { throw refuse(plain(e)); }
    if (kind === 'open') return {folder: entry.folder};
    const f = {...fields, folder: entry.folder};
    delete f.queue;
    if (kind === 'ask') f.queue = true;   // 同时干活的项目到了上限：和新界面一样排上队，轮到了交出去（parallel.cjs）
    const [method, extra] = METHOD[kind] ? METHOD[kind](f) : [kind, {}];
    let r;
    try { r = await pool.call(method, {...f, ...extra}); } catch (e) { throw refuse(plain(e)); }
    // 没交出去（到了上限、你刚叫停、项目换了）：当成没做成回给手机，手机就把话留在框里；排上队的算交了
    if (r && (r.status === 'blocked' || r.submitted === false)) throw refuse(r.why || FAILED);
    return r && typeof r === 'object' && !Array.isArray(r) ? r : {};
  }

  const ready = new Promise((ok, bad) => {
    server.once('error', bad);
    server.listen(0, host, () => { url = 'http://' + host + ':' + server.address().port; ok(url); });
  });
  ready.catch(e => console.error('窗口转交没开起来，手机的话由远控服务自己做：', e && e.message));
  return {
    ready,
    // 起服务进程时放进它环境的两项；还没开好或开不起来时是空的，服务进程就照原来自己做
    serveEnv: () => url ? {CREATOR_WINDOW_RELAY: url, CREATOR_WINDOW_RELAY_TOKEN: token} : {},
    close: () => new Promise(ok => { url = null; server.close(() => ok()); if (server.closeAllConnections) server.closeAllConnections(); }),
  };
}

// 桥接报的错给手机看：只要第一行，去掉 Electron 和 Error 的前缀
function plain(e) { return String(e && e.message || e || FAILED).replace(/^Error: /, '').split(/\r?\n/)[0].slice(0, 300) || FAILED; }

module.exports = {start, MAX_BODY, KINDS};
