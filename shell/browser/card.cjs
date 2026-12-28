// 发布前的确认卡：浏览器窗口自己的两个按钮和主窗口里的新界面走同一段。host.cjs 把它的状态用 ctx 交进来，这里不碰 Electron。
// ctx：{st, pending(), setPending(v), wc(), drive, rules, nameOf, setLast(v), now(), push()}
'use strict';

// 主窗口看到的卡：谁在发、哪个网站、哪个账号、要发的内容摘要（标题、话题这类填好的文字框，最多 5 项、每项最多 80 个字，不带密码和整页内容）。
// 没有卡在等、但成员看到的页面要用户登录（还没过期）：回 {state: 'login', site, who}，新界面据此给一个「打开浏览器登录」的入口。都没有是 null
function read(st, now) {
  const c = st && st.card;
  if (!c || c.state !== 'ask') return st && st.login && !(st.login.until < (now || Date.now())) ? {state: 'login', site: String(st.login.site || ''), who: String(st.login.who || '')} : null;
  return {state: 'ask', id: c.id, who: c.who || '', site: c.site || '', account: c.account || '', summary: Array.isArray(c.summary) ? c.summary.slice(0, 5).map(x => ({name: String(x.name || '').slice(0, 40), value: String(x.value || '').slice(0, 80)})) : [], ...(Array.isArray(c.warn) && c.warn.length ? {warn: c.warn.map(String)} : {})};
}

// 点「发出去」或「先不发」；回结果状态：sent 点下去了、unknown 回执丢失、gone 页面变了没点成、held 先不发。没有卡在等回 null
async function submit(p, c) {
  const wc = c.wc(), enter = p.kind === 'enter';
  if (!wc || p.url !== wc.getURL() || !p.draft?.key || !p.draft.account) return false;
  const now = await c.drive.draft(p.selectors, enter);
  if (p.url !== wc.getURL() || now.key !== p.draft.key || (c.projectKey && c.projectKey(p.folder) !== p.project) || (p.busy && c.pending() !== p)) return false;
  if (c.newReply?.(p)) return false;
  try {
    if (enter) { await c.drive.key('Enter'); return true; }
    const result = await c.drive.clickNode(p.node, c.rules, c.nameOf(p.url), p.draft, p.selectors, p.button);
    return result ?? 'unknown';
  } catch { return 'unknown'; }
}

async function decide(act, c, id) {
  const p = c.pending(), wc = c.wc();
  if (!p || !wc || !id || id !== p.id || p.busy) return null;
  if (act === 'send' && !p.draft?.account) return 'ask';
  if (act === 'send' || act === 'hold') c.resolved?.(p, act);
  if (act === 'send') {
    p.busy = true;
    let done = false;
    try { done = c.pending() === p && await submit(p, c); } catch (err) { done = false; }
    const state = done === 'unknown' ? 'unknown' : done ? 'sent' : 'gone';
    if (c.pending() && c.pending() !== p) return state;
    c.setPending(null);
    c.st.card = {state, who: p.who};
    c.setLast({state: c.st.card.state, at: c.now()});
  } else if (act === 'hold') {
    c.st.card = {state: 'held', who: p.who}; c.setPending(null); c.setLast({state: 'held', at: c.now()});
  }
  return c.st.card ? c.st.card.state : null;
}

// 主窗口的 browser:op：card 读卡；card-send、card-hold 点。回 {state, done}：done 为 false 说明这时已经没有卡在等（别人先点了、页面换了），state 是最后一次的结果
async function handle(op, c, id) {
  if (op === 'card') return read(c.st, c.now());
  if (op === 'card-send' || op === 'card-hold') {
    if (!c.pending() || !id || c.pending().id !== id || c.pending().busy) return {state: c.st.card ? c.st.card.state : null, done: false};
    const state = await decide(op === 'card-send' ? 'send' : 'hold', c, id);
    c.push();
    return {state, done: true};
  }
  return undefined;
}
module.exports = {read, submit, decide, handle};
