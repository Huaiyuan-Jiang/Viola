// 新样子的四个效果（界面样子）。效果和「什么场合用哪种」取自 react-native-dissolve 的说明（print、gather、dust、stream）；
// 那个库只能用在 React Native 里，这里是网页里自己画的：一张盖在最上面、点不到的画布画颗粒，加两个 CSS 类（ui/skin.css 的 fx-print、fx-gather）。
// 守的规矩：
// - 效果不改东西本身看不看得见、点不点得到：新回话、新成员一到就整个在那里，效果只叠在上面（画布点不到，fx-print 只带一道扫过的光和字色）。
// - 一次只放一个：开新的之前先 stop() 把正在放的整个收掉（颗粒、画布、加在元素上的类）。
// - 状态变了效果让路：用户点了、按了键、往上翻对话、切页、窗口缩放或藏起来，都 stop()（watchYield 一处管）。
// - 放不放听用户目录 local.json 的 dissolveEffects（pack.cjs 的 configuredEffects）："system"（默认）跟着系统的「减少动态效果」，
//   "on" 系统关着也放，"off" 一律不放。只管这四个效果，别的动画照旧跟着系统。
// - 只在用户自己做了这件事、或者新东西真的到了的时候放；一次加载很多条（打开项目、显示更早的消息）不放。颗粒有上限，画完就停，兜底 2.2 秒一定清掉。
// - 等回话的三个点、出错条这些表示状态的东西不碰。只读页面，不改数据和结构；每个入口都包着 try，出了错只是不放效果。
(function (root) {
  'use strict';
  var doc = root.document;
  var RM = root.matchMedia ? root.matchMedia('(prefers-reduced-motion: reduce)') : null;
  var pref = 'system';
  function off() { return pref === 'off' || (pref !== 'on' && !!(RM && RM.matches)); }
  // 设置页改了动效（settings('effects-set')）也走这里：脚本这边和样式表的 data-fx 一起换，不用重开
  function setPref(v) {
    pref = v === 'on' || v === 'off' ? v : 'system';
    if (pref === 'system') doc.documentElement.removeAttribute('data-fx'); else doc.documentElement.setAttribute('data-fx', pref);
    if (off()) stop();
    return pref;
  }
  try {
    var api = root.creator;
    if (api && api.effects) Promise.resolve(api.effects()).then(setPref).catch(function () {});
  } catch (e) { /* 拿不到就跟着系统 */ }
  function css(name) { return getComputedStyle(doc.documentElement).getPropertyValue(name).trim(); }
  function rectOf(e) { var r = e.getBoundingClientRect(); return {left: r.left, top: r.top, width: r.width, height: r.height}; }
  function rand(a, b) { return a + Math.random() * (b - a); }
  function ease(t) { return 1 - Math.pow(1 - t, 3); }

  // ── 正在放的那一个：颗粒（画布）和/或加在一个元素上的类。stop() 全部收掉 ──
  var cv = null, ctx = null, grains = [], raf = 0, last = 0, guard = 0, MAX = 900;
  var marked = null, markTimer = 0, printing = null, PRINT_MS = 900;
  function unmark() {
    clearTimeout(markTimer);
    if (marked) { marked.el.classList.remove(marked.cls); marked.el.style.removeProperty('--fx-delay'); marked = null; }
  }
  function mark(el, cls, ms, lag) {
    unmark(); lag = lag || 0;
    if (lag) el.style.setProperty('--fx-delay', -Math.round(lag) + 'ms');
    el.classList.add(cls); marked = {el: el, cls: cls};
    markTimer = setTimeout(unmark, Math.max(0, ms - lag));
  }
  function stop() {
    cancelAnimationFrame(raf); raf = 0; grains = []; clearTimeout(guard);
    if (cv) { cv.remove(); cv = null; ctx = null; }
    unmark(); printing = null;
  }
  // 画布要用时才建；拿不到 2D 就不放，也不先挂一张空画布。点不到写在这里，不靠样式表
  function canvas() {
    if (!cv) {
      var c = doc.createElement('canvas'), x = c.getContext && c.getContext('2d'); if (!x) return false;
      c.id = 'fx-grains'; c.setAttribute('aria-hidden', 'true');
      var s = {position: 'fixed', left: '0', top: '0', width: '100vw', height: '100vh', 'pointer-events': 'none', 'z-index': '9999'};
      for (var k in s) c.style.setProperty(k, s[k]);
      doc.body.append(c); cv = c; ctx = x;
    }
    var d = root.devicePixelRatio || 1;
    cv.width = Math.round(root.innerWidth * d); cv.height = Math.round(root.innerHeight * d);
    ctx.setTransform(d, 0, 0, d, 0, 0);
    return true;
  }
  function frame(now) {
    var dt = Math.min(0.05, (now - last) / 1000); last = now;
    ctx.clearRect(0, 0, root.innerWidth, root.innerHeight);
    var alive = 0;
    for (var i = 0; i < grains.length; i++) {
      var g = grains[i]; g.age += dt;
      if (g.age < g.delay) { alive++; continue; }
      var t = (g.age - g.delay) / g.life; if (t >= 1) continue; alive++;
      var x, y, a;
      if (g.to) {            // 飞向一个点（gather、stream）：二次曲线，越到越慢
        var e = ease(t);
        x = (1 - e) * (1 - e) * g.x + 2 * (1 - e) * e * g.cx + e * e * g.to[0];
        y = (1 - e) * (1 - e) * g.y + 2 * (1 - e) * e * g.cy + e * e * g.to[1];
        a = t < .2 ? t / .2 : t > .8 ? (1 - t) / .2 : 1;
      } else {               // 被吹走（dust）：带初速度、有一点风和浮力，慢慢淡掉
        g.vx += g.ax * dt; g.vy += g.ay * dt; g.x += g.vx * dt; g.y += g.vy * dt; x = g.x; y = g.y;
        a = 1 - ease(t);
      }
      ctx.globalAlpha = a * g.alpha; ctx.fillStyle = g.color; ctx.fillRect(x, y, g.size, g.size);
    }
    ctx.globalAlpha = 1;
    if (alive) raf = requestAnimationFrame(frame); else stop();
  }
  function play(list) {
    if (!list.length || !canvas()) return;
    grains = list.slice(0, MAX); last = performance.now(); raf = requestAnimationFrame(frame);
    guard = setTimeout(stop, 2200);   // 兜底：最长 2.2 秒一定清掉
  }
  function count(r, per, cap) { return Math.max(24, Math.min(cap, Math.round(r.width * r.height / per))); }

  // dust：一行被吹散到右边（默认的删除）。r 是它被拿掉之前的位置，colors 是它的底色和字色
  function dust(r, colors) {
    if (off() || !r || r.width < 2) return;
    stop();
    var n = count(r, 40, 640), list = [], cs = colors && colors.length ? colors : [css('--t2'), css('--card')];
    for (var i = 0; i < n; i++) {
      var x = r.left + Math.random() * r.width, y = r.top + Math.random() * r.height, k = (x - r.left) / r.width;
      list.push({x: x, y: y, vx: rand(60, 200), vy: rand(-50, 10), ax: rand(120, 260), ay: rand(-30, 0), size: rand(1.8, 3.4), alpha: rand(.65, 1),
        color: cs[i % 3 === 0 ? 0 : (cs.length > 1 ? 1 : 0)], age: 0, delay: (1 - k) * .22 + Math.random() * .08, life: rand(.55, .9)});
    }
    play(list);
  }
  // gather：一团颗粒聚到新来的东西上（新加的成员）。东西本身立刻就在；row 给了就让那一行轻轻落定（fx-gather，不改透明度）
  function gather(r, row) {
    if (off() || !r || r.width < 2) return;
    stop();
    if (row) mark(row, 'fx-gather', 600);
    var n = count(r, 30, 380), list = [], cs = [css('--accent'), css('--accent-line'), css('--t2')];
    for (var i = 0; i < n; i++) {
      var tx = r.left + Math.random() * r.width, ty = r.top + Math.random() * r.height, ang = Math.random() * Math.PI * 2, dist = rand(30, 80);
      var sx = tx + Math.cos(ang) * dist, sy = ty + Math.sin(ang) * dist;
      list.push({x: sx, y: sy, cx: (sx + tx) / 2 + rand(-12, 12), cy: (sy + ty) / 2 + rand(-12, 12), to: [tx, ty], size: rand(1.8, 3.2), alpha: rand(.75, 1),
        color: cs[i % cs.length], age: 0, delay: Math.random() * .12, life: rand(.45, .7)});
    }
    play(list);
  }
  // stream：颗粒从一处飞进另一处（把文件放进说话框）
  function stream(a, b) {
    if (off() || !a || !b) return;
    stop();
    var n = 150, list = [], cs = [css('--accent'), css('--accent-line')];
    var bx = b.left + Math.min(b.width - 24, 48), by = b.top + b.height / 2;
    for (var i = 0; i < n; i++) {
      var sx = a.left + Math.random() * a.width, sy = a.top + Math.random() * a.height, tx = bx + rand(-24, 120), ty = by + rand(-8, 8);
      list.push({x: sx, y: sy, cx: (sx + tx) / 2 - rand(40, 120), cy: Math.min(sy, ty) - rand(10, 60), to: [tx, ty], size: rand(1.8, 3), alpha: rand(.75, 1),
        color: cs[i % 2], age: 0, delay: Math.random() * .2, life: rand(.5, .7)});
    }
    play(list);
  }
  // print：AI 的新回话（ui/skin.css 的 fx-print：一道光从上往下扫过，刚印的字带一点鲸蓝）。内容从第一刻起就整个看得见、点得到
  function print(msg) {
    if (off() || !msg) return;
    stop();
    printing = {key: msg._k, t0: performance.now()};
    mark(msg, 'fx-print', PRINT_MS);
  }

  // ── 状态变了，效果让路：一处管 ──
  var atEnd = true;   // 对话是不是停在底部（和 renderer.js 一样按 40 像素算），滚动时记下
  function watchYield() {
    ['pointerdown', 'click', 'keydown'].forEach(function (t) { doc.addEventListener(t, stop, true); });
    root.addEventListener('resize', stop);
    doc.addEventListener('visibilitychange', stop);
    var mo = new MutationObserver(function (recs) {
      for (var i = 0; i < recs.length; i++) {
        var was = (' ' + (recs[i].oldValue || '') + ' ').indexOf(' hidden ') >= 0;
        if (was !== recs[i].target.classList.contains('hidden')) { stop(); return; }
      }
    });
    ['home-page', 'project-page', 'review-page', 'settings-page', 'usage-page'].forEach(function (id) {
      var p = doc.getElementById(id); if (p) mo.observe(p, {attributes: true, attributeFilter: ['class'], attributeOldValue: true});
    });
    var chat = doc.getElementById('chat');
    if (chat) chat.addEventListener('scroll', function () {
      atEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 40;
      if (!atEnd) stop();
    }, {passive: true});
  }

  // ── 什么时候放 ──
  function folder() { try { var s = root.creatorPage && root.creatorPage.getSnapshot(); return s ? s.folder : null; } catch (e) { return null; } }
  function onProject() { var p = doc.getElementById('project-page'); return !!p && !p.classList.contains('hidden'); }

  // 1. 新回话：对话每次重画都会整份重建（renderer.js 的 drawChat），所以按消息的键比：同一个项目里，比上一次多出一两条 AI 说给你的话，
  //    最下面那条就是新的，而且重画前你正停在底部，才印它。打开项目、显示更早的消息（一下多出很多条）都不放。
  //    正在印的那一条被重画换了节点时，接着印剩下的。
  var keysWas = null, keysFolder = null;
  // 重画之前停没停在底部：滚动时记下的，再按这次新来的几条占的高度倒推一次（滚动事件还没派到时也对）
  function wasAtEnd(chat, list, fresh) {
    if (!atEnd || !chat) return false;
    var added = list[list.length - 1].getBoundingClientRect().bottom - list[list.length - fresh].getBoundingClientRect().top;
    return chat.scrollHeight - chat.scrollTop - chat.clientHeight - added < 40;
  }
  function aiMsgs(host) {
    return Array.prototype.filter.call(host.children, function (m) { var c = m.classList; return c.contains('msg') && !c.contains('mine') && !c.contains('side'); });
  }
  function watchMessages() {
    var host = doc.getElementById('messages'), chat = doc.getElementById('chat'); if (!host) return;
    new MutationObserver(function () {
      try {
        var list = aiMsgs(host), keys = new Set(), f = folder();
        list.forEach(function (m) { if (m._k) keys.add(m._k); });
        var was = keysWas, same = f === keysFolder; keysWas = keys; keysFolder = f;
        if (!was || !same) { stop(); return; }   // 换了项目
        if (!onProject()) return;
        var m = list[list.length - 1], fresh = 0;
        keys.forEach(function (k) { if (!was.has(k)) fresh++; });
        if (fresh >= 1 && fresh <= 2 && m && !was.has(m._k)) { if (wasAtEnd(chat, list, fresh)) print(m); return; }
        if (printing && !(marked && marked.el.isConnected)) {
          var gone = performance.now() - printing.t0, again = null;
          list.forEach(function (x) { if (x._k === printing.key) again = x; });
          if (again && gone < PRINT_MS) mark(again, 'fx-print', PRINT_MS, gone); else stop();
        }
      } catch (e) { /* 只是不放效果 */ }
    }).observe(host, {childList: true});
  }

  // 2. 新加的成员：同一个项目里，成员栏重画以后多出来的那一位
  var seatsWas = null, seatsFolder = null;
  function watchMembers() {
    var host = doc.getElementById('members'); if (!host) return;
    new MutationObserver(function () {
      try {
        var cards = Array.prototype.slice.call(host.querySelectorAll('.mrow creator-agent-card'));
        var now = cards.map(function (c) { return c.getAttribute('name') || ''; }), f = folder();
        var was = seatsWas, same = f === seatsFolder; seatsWas = now; seatsFolder = f;
        if (!was || !same || !was.length || now.length !== was.length + 1 || !onProject()) return;
        if (!was.every(function (s) { return now.indexOf(s) >= 0; })) return;
        var card = cards.filter(function (c) { return was.indexOf(c.getAttribute('name') || '') < 0; })[0];
        var row = card && card.closest('.mrow'); if (!row) return;
        requestAnimationFrame(function () { gather(rectOf(card), row); });
      } catch (e) { /* 只是不放效果 */ }
    }).observe(host, {childList: true});
  }

  // 3. 删一条记下的话（看片页）：按下删除时记下那一条的位置和颜色，它真被拿掉了才吹散
  // 4. 把文件放进说话框：点文件栏里的文件、或「在说话框里提到它」，说话框里的字真变了（插进去或换掉选中的那段）时，颗粒从那一行飞进说话框
  function watchClicks() {
    doc.addEventListener('click', function (ev) {
      try {
        var t = ev.target && ev.target.closest ? ev.target : null; if (!t) return;
        var tool = t.closest('#review-page .rv-item .rv-tool');
        if (tool) {
          var item = tool.closest('.rv-item'), tools = item.querySelectorAll('.rv-tool');
          if (tools.length > 1 && tools[tools.length - 1] === tool) {
            var r = rectOf(item), st = getComputedStyle(item), id = item.dataset.id;
            var colors = [st.color, st.backgroundColor !== 'rgba(0, 0, 0, 0)' ? st.backgroundColor : css('--t3')];
            setTimeout(function () { var still = doc.querySelector('#review-page .rv-item[data-id="' + id + '"]'); if (!still || !still.isConnected) dust(r, colors); }, 0);
          }
          return;
        }
        var row = t.closest('#files .fp-row') || t.closest('#about-mention');
        var box = doc.getElementById('composer'), input = doc.getElementById('prompt');
        if (row && box && input) {
          var before = input.value, from = rectOf(row.id === 'about-mention' ? (doc.getElementById('about-hd') || row) : row);
          setTimeout(function () { if (input.value !== before && onProject()) stream(from, rectOf(box)); }, 0);
        }
      } catch (e) { /* 只是不放效果 */ }
    }, true);
  }

  function start() { try { watchYield(); watchMessages(); watchMembers(); watchClicks(); } catch (e) { /* 只是不放效果 */ } }
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', start); else start();
  root.CreatorFx = {dust: dust, gather: gather, stream: stream, print: print, stop: stop, setPref: setPref, pref: function () { return pref; }};
})(window);
