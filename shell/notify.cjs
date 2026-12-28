// AI 要你的时候叫你：从最近几个项目的核心 state 里找出「该叫你的事」，再合成一条系统通知上的字。
// 这里不碰 Electron，只算；弹不弹、怎么弹在 main.cjs。状态全部以核心为准：等你回复看 for_owner，活结束看各成员的 last。
// 同一件事只叫一次：每个项目第一次看到时只记下现状不叫（打开软件不会把旧事再叫一遍）；查不到的那次什么都不动（不会因为一次没读到，下次把所有问题再叫一遍）。
'use strict';

// 几种事，按要紧排：等你回复最要紧，然后是停下了要你管的，最后是做完；film 是出了成片（话由审片那头写好带来，film-review/install.cjs）。
const ORDER = {ask: 0, failed: 1, quota: 2, film: 3, done: 4};
const MODES = ['all', 'ask', 'off'];   // 都提醒；只提醒等你回复；不提醒

function projectName(row) { return row.name || String(row.folder || '').split(/[\\/]/).filter(Boolean).pop() || '这个项目'; }
function who(state, seat) { return (state.names && state.names[seat]) || null; }

// 一个项目这一刻的样子：没回的问题编号、各成员最近一件结束的活的编号、有没有人在干活。
function shape(state) {
  const ends = {};
  for (const s of state.seats || []) if (s.last && s.last.job != null) ends[s.seat] = s.last.job;
  return {asks: (state.for_owner || []).map(q => q.id), ends, busy: !!(state.project && state.project.code === 'working')};
}

// 结束的活算哪一种。你自己停的（cancelled）不叫：是你按的，你知道。
function endKind(last) {
  if (!last || last.status === 'cancelled') return null;
  if (last.code === 'done') return 'done';
  if (last.code === 'quota') return 'quota';
  return 'failed';   // unfinished、blocked、broken 都是「没做成」
}

// seen：上一次每个项目的样子（folder -> shape）。rows：桥接 recentStates 的结果。返回新的 seen 和这次该叫的事。
function look(seen, rows) {
  const next = Object.assign({}, seen), found = [];
  for (const row of rows || []) {
    if (!row || !row.folder || !row.state) continue;   // 没读到：保留上一次的样子
    const st = row.state, now = shape(st), before = seen[row.folder];
    next[row.folder] = now;
    if (!before) continue;   // 第一次看到：只记下
    const base = {folder: row.folder, project: projectName(row)};
    for (const q of st.for_owner || [])
      if (!before.asks.includes(q.id)) found.push(Object.assign({}, base, {kind: 'ask', question: q.id, who: who(st, q.sender), text: String(q.text || '')}));
    // 活结束：只叫Viola的（组员的活结束是交给Viola的，不是交给你的），组员额度用完例外：那是你要去管的。
    for (const s of st.seats || []) {
      if (!s.last || s.last.job == null || before.ends[s.seat] === s.last.job) continue;
      const kind = endKind(s.last);
      if (!kind || (!s.viola && kind !== 'quota')) continue;
      found.push(Object.assign({}, base, {kind, who: who(st, s.seat), seat: s.seat, job: s.last.job}));
    }
  }
  return {seen: next, events: found};
}

// 筛：开关怎么设；你正看着的那个项目（窗口在前面、开着那个项目）不叫。
function pick(events, {mode = 'all', viewing = null} = {}) {
  if (mode === 'off') return [];
  return events.filter(e => (mode === 'all' || e.kind === 'ask') && e.folder !== viewing);
}

// 只写「Viola」看不出是 AI，只写「第三场片头」看不出是项目名，所以写成「项目「…」：AI 某某…」。
function headline(e) {
  if (e.kind === 'film') return e.title;
  const head = '项目「' + e.project + '」：' + (e.who ? 'AI ' + e.who : '一位 AI');
  if (e.kind === 'ask') return head + '在等你回复';
  if (e.kind === 'done') return e.who ? '【项目】的【成员】已完成当前工作'.replace(/【(项目|成员)】/g, (_, k) => k === '项目' ? e.project : e.who) : head + '做完了';
  if (e.kind === 'quota') return head + '的额度用完了，停下了';
  return head + '没做成';
}
function clip(text, n) { const t = String(text).replace(/\s+/g, ' ').trim(); return t.length > n ? t.slice(0, n - 1) + '…' : t; }

// 合成一条通知：一件事就写那件事；好几件一起来合成一条，最要紧的排前面，点了去最要紧的那件。
function compose(events) {
  if (!events.length) return null;
  const list = [...events].sort((a, b) => ORDER[a.kind] - ORDER[b.kind]), top = list[0];
  const target = {folder: top.folder, question: top.kind === 'ask' ? top.question : null};
  if (top.kind === 'done' && top.job != null) target.completedJob = top.job;
  if (top.kind === 'film') target.film = top.film;
  if (list.length === 1) {
    const body = top.kind === 'film' ? top.body : top.kind === 'ask' ? clip(top.text, 120) : top.kind === 'done' ? "请到项目对话看最后回复，点开可回到项目。"
      : top.kind === 'quota' ? '它用的模型额度用完了。额度恢复以后可以让它接着做。' : '打开项目看它停在哪一步、为什么停下。';
    return {title: headline(top), body, target};
  }
  const lines = list.slice(0, 3).map(headline);
  if (list.length > 3) lines.push('还有 ' + (list.length - 3) + ' 件');
  lines.push('先看第一件。');
  return {title: '有 ' + list.length + ' 件事要你看', body: lines.join('\n'), target};
}

module.exports = {look, pick, compose, headline, MODES, endKind};
