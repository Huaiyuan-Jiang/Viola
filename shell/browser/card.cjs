// 发布前的确认卡：浏览器窗口自己的两个按钮和主窗口里的新界面走同一段。host.cjs 把它的状态用 ctx 交进来，这里不碰 Electron。
// ctx：{st, pending(), setPending(v), wc(), drive, rules, nameOf, setGrant(v), setLast(v), GRANT_MS, now(), push()}
'use strict';

// 主窗口看到的卡：谁在发、哪个网站、哪个账号、要发的内容摘要（标题、话题这类填好的文字框，最多 5 项、每项最多 80 个字，不带密码和整页内容）。
// 没有卡在等、但成员看到的页面要用户登录（还没过期）：回 {state: 'login', site, who}，新界面据此给一个「打开浏览器登录」的入口。都没有是 null
function read(st, now) {
  const c = st && st.card;
  if (!c || c.state !== 'ask') return st && st.login && !(st.login.until < (now || Date.now())) ? {state: 'login', site: String(st.login.site || ''), who: String(st.login.who || '')} : null;
  return {state: 'ask', who: c.who || '', site: c.site || '', account: c.account || '', summary: Array.isArray(c.summary) ? c.summary.slice(0, 5).map(x => ({name: String(x.name || '').slice(0, 40), value: String(x.value || '').slice(0, 80)})) : []};
}

// 点「发出去」或「先不发」；回结果状态：sent 点下去了、gone 页面变了没点成、held 先不发。没有卡在等回 null
async function decide(act, c) {
  const p = c.pending(), wc = c.wc();
  if (!p || !wc) return null;
  if (act === 'send') {
    c.setPending(null);
    let done = false, old = null;
    // 点之前记下页面上已有的能点的东西：紧跟着的那一次放行只给点完才冒出来的（二次确认），原来就在的别的发布按钮照样要问；记不下来就不放行
    try { old = await c.drive.nodeIds(); } catch (err) { old = null; }
    try { done = p.url === wc.getURL() && (p.kind === 'enter' ? (await c.drive.key('Enter'), true) : await c.drive.clickNode(p.node, c.rules, c.nameOf(wc.getURL()))); } catch (err) { done = false; }
    if (done) c.setGrant({left: 1, until: c.now() + c.GRANT_MS, url: wc.getURL(), old});
    c.st.card = {state: done ? 'sent' : 'gone', who: p.who};
    c.setLast({state: c.st.card.state, at: c.now()});
  } else if (act === 'hold') {
    c.st.card = {state: 'held', who: p.who}; c.setPending(null); c.setLast({state: 'held', at: c.now()});
  }
  return c.st.card ? c.st.card.state : null;
}

// 主窗口的 browser:op：card 读卡；card-send、card-hold 点。回 {state, done}：done 为 false 说明这时已经没有卡在等（别人先点了、页面换了），state 是最后一次的结果
async function handle(op, c) {
  if (op === 'card') return read(c.st, c.now());
  if (op === 'card-send' || op === 'card-hold') {
    if (!c.pending()) return {state: c.st.card ? c.st.card.state : null, done: false};
    const state = await decide(op === 'card-send' ? 'send' : 'hold', c);
    c.push();
    return {state, done: true};
  }
  return undefined;
}
module.exports = {read, decide, handle};
