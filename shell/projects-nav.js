// 左栏的项目列表。
// 在哪一页都看得到打开过的项目，点一下就切过去；不在眼前的项目在干活、在等你回复、做完了、没做成，看图块右上角的标就知道。
// 切走时这个项目里在干活的 AI 不停（每个项目各一个后台桥接，见 bridges.cjs）；切回来时说话框里写了一半的话、对话看到哪里都还在（keep / take）。
// 页面接上：renderer.js 调 draw；状态全看核心给的 state（和系统通知同一套说法，见 notify.cjs）。
(function (root) {
  'use strict';
  var SEEN_KEY = 'creator-nav-seen', ORDER_KEY = 'creator-nav-order';

  // 结束的活算哪一种（和 notify.cjs 的 endKind 一样，tests/projects-nav.test.cjs 对过）：你自己停的不标
  function endKind(last) {
    if (!last || last.status === 'cancelled') return null;
    if (last.code === 'done') return 'done';
    if (last.code === 'quota') return 'quota';
    return 'failed';
  }
  // 结束的活看哪一件：Viola的；组员的只看额度用完（和系统通知一样：组员做完、没做成是交给Viola的，额度用完是你要去管的）。取编号最大的那件
  function lastEnd(st) {
    var best = null;
    ((st && st.seats) || []).forEach(function (s) { var l = s.last; if (l && l.job != null && (s.viola || s.seat === 'viola' || l.code === 'quota') && (!best || l.job > best.job)) best = l; });
    return best;
  }
  function endKey(st) { var l = lastEnd(st); return l ? l.job + ':' + (l.status || l.code || '') : ''; }

  // 一个项目现在该标什么。p：最近项目那一条（folder、name、state、pendingOwnerCount、error、down）；seen：上次看这个项目时Viola最后一件活的记号。
  // 回 {kind, label, count}：kind 是 ask（等你回复）、working（在干活）、done（做完了）、quota、failed、unknown（读不到）、down（后台断了）、idle（不标）
  function status(p, seen) {
    if (!p) return {kind: 'idle', label: ''};
    if (p.down) return {kind: 'down', label: '连接断了，点一下重新连上'};
    if (p.missing) return {kind: 'missing', label: '找不到这个文件夹了，点一下看怎么办'};   // 文件夹被改名、挪走、删掉
    var st = p.state;
    if (p.error || (!st && p.pendingOwnerCount === null)) return {kind: 'unknown', label: '现在读不到它的状态'};
    var asks = st && Array.isArray(st.for_owner) ? st.for_owner.length : (p.pendingOwnerCount || 0);
    if (asks > 0) return {kind: 'ask', label: '在等你回复', count: asks};
    if (st && st.project && st.project.code === 'working') return {kind: 'working', label: 'AI 在干活'};
    var last = lastEnd(st), key = endKey(st), kind = endKind(last);
    if (last && key !== seen && kind) return {kind: kind, label: kind === 'done' ? '做完了，还没看' : kind === 'quota' ? '额度用完了，停下了' : '没做完，停下了'};
    return {kind: 'idle', label: ''};
  }

  // 最近项目多了去掉哪几个（main.cjs 的 remember，多到 MAX_RECENTS 个才会去）：先去最久没打开、手上没事的；还在干活、在等你回复的不去掉
  // （它做完、提问还要在左栏和系统通知里出现，通知只看最近项目），这样的多了会超过 max 个。list 的第一个是刚打开的，永远留着
  function trim(list, max) {
    var out = list.slice();
    for (var i = out.length - 1; out.length > max && i > 0; i--) { var k = status(out[i]).kind; if (k !== 'working' && k !== 'ask') out.splice(i, 1); }
    return out;
  }
  // 这次查哪几个项目的状态（main.cjs 的 refreshRecents）：最近打开的前 head 个每次都查；还在干活、在等你回复的也每次查
  // （它做完、提问要马上出现在左栏和系统通知里）；其余的从第 at 个起轮着查 more 个，几轮下来每个都查到。
  // 项目多了不会每几秒起一大串核心（左栏不再只记 12 个以后）。回 {folders, at：下一轮从哪接着查}
  function toRead(list, head, at, more) {
    var out = [], rest = [];
    (list || []).forEach(function (p, i) { var k = status(p).kind; if (i < head || k === 'working' || k === 'ask') out.push(p.folder); else rest.push(p.folder); });
    if (!rest.length) return {folders: out, at: 0};
    var start = (at > 0 ? at : 0) % rest.length, n = Math.min(more > 0 ? more : 0, rest.length);
    for (var j = 0; j < n; j++) out.push(rest[(start + j) % rest.length]);
    return {folders: out, at: (start + n) % rest.length};
  }
  // 读回来的状态叠到最近项目那一条上（main.cjs 的 refreshRecents）：这次读到了，上一次没读到时留下的 error、找不到文件夹时留下的 missing 去掉
  // 。这次还是找不到，读到的那份自己带着 missing
  function merge(p, row) { if (!row) return p; var out = {}; Object.keys(p).forEach(function (k) { if (k !== 'error' && k !== 'missing') out[k] = p[k]; }); Object.keys(row).forEach(function (k) { out[k] = row[k]; }); return out; }

  function store() { try { return root.localStorage; } catch (e) { return null; } }
  function load(key) { var s = store(), v = null; try { v = JSON.parse((s && s.getItem(key)) || 'null'); } catch (e) { v = null; } return v; }
  function save(key, v) { var s = store(); try { if (s) s.setItem(key, JSON.stringify(v)); } catch (e) { /* 存不下：这次照样用 */ } }

  // 记下「看过了」：正开着、在看的那个项目，Viola最后一件活的记号；第一次见到的项目也只记下（打开软件不把旧结果再标一遍）
  function noteSeen(recents, viewing) {
    var seen = load(SEEN_KEY) || {}, changed = false;
    (recents || []).forEach(function (p) {
      if (!p || !p.state) return;
      var key = endKey(p.state);
      if (!(p.folder in seen) || p.folder === viewing) { if (seen[p.folder] !== key) { seen[p.folder] = key; changed = true; } }
    });
    if (changed) save(SEEN_KEY, seen);
    return seen;
  }

  // 列表的先后不跟着「最近打开」跳：点一下切过去，图块不挪位置。新出现的放最上面，不在最近列表里的去掉
  function order(recents) {
    var have = (recents || []).map(function (p) { return p.folder; }), old = (load(ORDER_KEY) || []).filter(function (f) { return have.indexOf(f) >= 0; });
    var fresh = have.filter(function (f) { return old.indexOf(f) < 0; }), next = fresh.concat(old);
    if (JSON.stringify(next) !== JSON.stringify(load(ORDER_KEY) || [])) save(ORDER_KEY, next);
    return next.map(function (f) { return recents.filter(function (p) { return p.folder === f; })[0]; });
  }

  function nameOf(p) { return p.name || String(p.folder || '').split(/[\\/]/).filter(Boolean).pop() || ''; }
  // 图块上的那个字：名字里第一个看得出来的字（英文取大写）
  function initial(name) { var m = String(name || '').match(/[\p{L}\p{N}]/u); return m ? m[0].toUpperCase() : '·'; }
  // 每个项目一个固定的颜色（按名字算，不随先后变）
  function hue(folder) { var h = 0, s = String(folder || ''); for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0; return h % 6; }

  // 切走时记下这个项目页面上的样子，切回来时拿回来（只在这次打开软件期间记着）
  var kept = {};
  function keep(folder, state) { if (folder) kept[folder] = state; }
  function take(folder) { var v = kept[folder] || null; delete kept[folder]; return v; }
  function peek(folder) { return kept[folder] || null; }   // 只看不拿（没递到的话要还给不在眼前的项目时用）

  // 画左栏那一列。o：{recents, current（正开着的项目）, onProject（在项目页、看片页、检查页时为 true）, open(folder), add（新建或打开别的）, doc}
  function draw(host, o) {
    var doc = o.doc || root.document, list = order(o.recents || []), seen = noteSeen(o.recents, o.onProject ? o.current : null);
    var key = JSON.stringify([o.current, o.onProject, list.map(function (p) { var s = status(p, seen[p.folder]); return [p.folder, nameOf(p), s.kind, s.count || 0]; })]);
    if (host.dataset.key === key) return;
    host.dataset.key = key;
    host.replaceChildren();
    host.classList.toggle('hidden', !list.length);
    if (!list.length) return;
    var head = doc.createElement('div'); head.className = 'rp-h'; head.textContent = '项目'; head.setAttribute('aria-hidden', 'true');
    var box = doc.createElement('div'); box.className = 'rp-list'; box.setAttribute('role', 'list');
    list.forEach(function (p) {
      var name = nameOf(p), here = p.folder === o.current, st = status(p, seen[p.folder]);
      if (here && o.onProject && (st.kind === 'done' || st.kind === 'quota' || st.kind === 'failed')) st = {kind: 'idle', label: ''};   // 正看着的不用再标
      var b = doc.createElement('button'); b.type = 'button'; b.className = 'rp-item' + (here && o.onProject ? ' sel' : '') + (here ? ' here' : '');
      b.dataset.folder = p.folder; b.dataset.state = st.kind; b.setAttribute('role', 'listitem');
      var tip = name + (st.label ? '：' + st.label : '');
      b.title = tip + '\n存在 ' + p.folder;   // 悬停时看得到完整名字和存在哪
      b.setAttribute('aria-label', '项目 ' + tip + (here ? '（正开着）' : ''));
      if (here && o.onProject) b.setAttribute('aria-current', 'page');
      var tile = doc.createElement('span'); tile.className = 'rp-tile h' + hue(p.folder); tile.textContent = initial(name);
      if (st.kind !== 'idle') {
        var badge = doc.createElement('span'); badge.className = 'rp-badge ' + st.kind; badge.setAttribute('aria-hidden', 'true');
        if (st.kind === 'ask') badge.textContent = st.count > 9 ? '9+' : String(st.count);
        else if (st.kind === 'done') badge.textContent = '✓';
        else if (st.kind !== 'working') badge.textContent = '!';
        tile.append(badge);
      }
      var lb = doc.createElement('span'); lb.className = 'rp-lb'; lb.textContent = name;
      b.append(tile, lb);
      b.onclick = function () { if (o.open) o.open(p.folder); };
      box.append(b);
    });
    var add = doc.createElement('button'); add.type = 'button'; add.className = 'rp-add'; add.id = 'rail-add';
    add.title = '新建项目，或打开文件夹'; add.setAttribute('aria-label', '新建项目，或打开文件夹'); add.setAttribute('aria-haspopup', 'menu');
    add.innerHTML = '<svg viewBox="0 0 20 20" width="20" height="20" aria-hidden="true"><path d="M10 4.5v11M4.5 10h11" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" fill="none"/></svg>';
    add.onclick = function (ev) { if (o.add) o.add(add, ev); };
    host.append(head, box, add);
    var sel = box.querySelector('.rp-item.here'); if (sel && sel.scrollIntoView && o.scroll !== false) sel.scrollIntoView({block: 'nearest'});
    // 项目多了列表放不下时自己滚，滚动条是藏着的：上面、下面还有没露出来的项目，那一头就淡出去，让人看得出还能滚
    edges(box); box.onscroll = function () { edges(box); };
    if (host.ro && host.ro.disconnect) host.ro.disconnect();
    // 窗口变矮、列表跟着变短时，正开着的那个还留在看得见的地方（不然拉小窗口以后它可能被挤到列表外面，要自己去滚）
    if (root.ResizeObserver) { host.ro = new root.ResizeObserver(function () { edges(box); if (sel && sel.scrollIntoView && o.scroll !== false) sel.scrollIntoView({block: 'nearest'}); }); host.ro.observe(box); }
  }
  function edges(box) {
    var up = box.scrollTop > 1, down = box.scrollTop + box.clientHeight < box.scrollHeight - 1;
    box.classList.toggle('more-up', up); box.classList.toggle('more-down', down);
  }

  var api = {status: status, endKind: endKind, endKey: endKey, order: order, noteSeen: noteSeen, initial: initial, keep: keep, take: take, peek: peek, draw: draw, trim: trim, toRead: toRead, merge: merge, SEEN_KEY: SEEN_KEY, ORDER_KEY: ORDER_KEY};
  root.CreatorNav = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
