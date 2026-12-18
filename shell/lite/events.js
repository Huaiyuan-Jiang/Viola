// 新界面读对话的增量合并：snapshot(false, known) 后台只给新增的几条（eventsNew、eventsFrom），不用每秒收整份历史。
// 浏览器里是 window.LiteEvents，Node 里 require。tests/lite-events.test.cjs 守着。
// 用法：var feed = LiteEvents.feed(); snap = await creator.snapshot(false, feed.known()); var events = feed.apply(snap);
// 对不上（项目换了、条数不接）时下一次 known() 回 null，后台就给整份。
(function (root, make) {
  if (typeof module === 'object' && module.exports) module.exports = make(); else root.LiteEvents = make();
})(typeof window === 'undefined' ? globalThis : window, function () {
  'use strict';
  // 和旧界面 renderer.js 的 order 同一条规矩：时间、序号、id
  function order(a, b) { return (a.t - b.t) || ((a.seq || 0) - (b.seq || 0)) || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0); }
  function feed() {
    var id = null, events = [];
    return {
      known: function () { return id ? {history: id, count: events.length} : null; },
      apply: function (snap) {
        if (!snap) return events;
        if (Array.isArray(snap.events)) { events = snap.events.slice(); id = snap.historyId || null; return events; }
        if (Array.isArray(snap.eventsNew)) {
          if (!id || snap.historyId !== id || snap.eventsFrom !== events.length) { id = null; return events; }   // 对不上：不接，下次要整份
          if (snap.eventsNew.length) {
            var last = events[events.length - 1];
            events = events.concat(snap.eventsNew);
            if (last && order(snap.eventsNew[0], last) < 0) events.sort(order);   // 新来的比已有的最后一条还早：重排，和旧界面一致
          }
        }
        return events;
      },
      reset: function () { id = null; events = []; },
      get length() { return events.length; }
    };
  }
  return {feed: feed};
});
