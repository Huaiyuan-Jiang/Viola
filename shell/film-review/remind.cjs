'use strict';
// 成片做好了怎么叫人。只算不画：该不该叫、在哪叫、现在该摆出哪几张。文件在不在由外面给的 still 看，时钟也从外面来，测试好走。
// 规矩：对话里的卡一直在，人就在看着那张卡时不再另外叫；人在别处时角上出小弹窗；窗口在后台走系统通知。
// 同一份片子只叫一次；同一条片子马上又出了新版，换成新的那张，不叠两张；正拖着东西时先不出，松手再出。
const HOLD = 20000, MOST = 3;
const stem = f => String(f.episode || title(f.rel));
const title = rel => String(rel).split('/').pop().replace(/\.[^.]+$/, '').replace(/[_\-\s]*v\d+$/i, '').toLowerCase();

// 在哪叫：front 窗口在前面，folder 现在开着的项目，card 那张卡此刻看得见，reviewing 正审着的那条片子
function place(item, {front, folder, card, reviewing}) {
  if (!front) return 'system';
  if (folder === item.folder && (card || reviewing && item.films.some(f => f.rel === reviewing.rel && f.size === reviewing.size && f.mtime === reviewing.mtime))) return 'none';
  return 'pop';
}
function reminders({still, now = Date.now}) {
  let seq = 0, list = [];
  return {
    // 新来的一件：同一个项目里同一条片子还摆着、还排着的旧那张撤掉
    add(item) {
      const names = new Set(item.films.map(stem));
      for (const x of list) if (x.folder === item.folder) x.films = x.films.filter(f => !names.has(stem(f)));
      list = list.filter(x => x.films.length);
      const one = {...item, films: item.films.slice(), id: ++seq, shown: 0};
      list.push(one); return one.id;
    },
    // 此刻该摆出来的，新的在前。busy：手上正拖着东西，还没摆出来的先等着，已经摆着的不动
    showing({busy = false} = {}) {
      list = list.filter(x => (x.films = x.films.filter(f => still(x.folder, f))).length && !(x.shown && now() - x.shown >= HOLD && !x.held));
      const out = list.slice(-MOST).filter(x => x.shown || !busy);
      for (const x of out) if (!x.shown) x.shown = now();
      return out.map(({held: _h, ...x}) => x).reverse();
    },
    hold(id, on) { const x = list.find(y => y.id === id); if (!x) return; if (x.held && !on) x.shown = now() - HOLD + 5000; x.held = on; },   // 鼠标停在上面就不收；挪开以后再留五秒
    done(id) { list = list.filter(x => x.id !== id); },          // 点了进去、关掉
    seen(folder, f) { for (const x of list) if (x.folder === folder) x.films = x.films.filter(y => !(y.rel === f.rel && y.size === f.size && y.mtime === f.mtime)); list = list.filter(x => x.films.length); },   // 从别处点进去看了
    gone(folder) { list = list.filter(x => x.folder !== folder); }   // 项目挪走、删掉
  };
}

module.exports = {place, reminders, title, HOLD, MOST};
