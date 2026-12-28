/* 审片在对话里和角上的那几样：成片卡上写什么、按钮叫什么；交给小薇那条话画成一张单子；片子做好了角上出的小弹窗。
   新界面和剪辑页都用这一份（剪辑页只用小弹窗）。字在 words.js。小弹窗不抢光标，不挡正在做的事，出不出、出几张、什么时候收由主进程定（remind.cjs）。 */
(function (root) {
  'use strict';
  var esc = function (s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) { return {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]; }); };
  var fill = function (s) { var i = 1, a = arguments; return String(s).replace(/【[^】]*】/g, function (m) { return i < a.length ? a[i++] : m.slice(1, -1); }); };
  // 十分之一秒的整数写成 0:03.2
  function say(n) { var m = Math.floor(n / 600), s = (n - m * 600) / 10; return m + ':' + (s < 10 ? '0' : '') + s.toFixed(1); }
  var at = function (t) { return say(Math.round(t * 10)); };
  // 几种结果各有几条连成一句，没有的那种不写
  function tally(c, W) {
    var a = String(W.a4).split('，');
    return [[c.yes, a[0]], [c.no, a[1]], [c.same, a[2]], [c.claimed, W.d27], [c.unsaid, W.d28]].filter(function (x) { return x[0]; }).map(function (x) { return fill(x[1], x[0]); }).join('，');
  }
  // 圈了的那张图缩得很小时，只看圈的那一块附近，不然圈细得看不见
  function zoom(r, size) {
    if (!Array.isArray(r) || !Array.isArray(size)) return ''; var W = size[0], H = size[1], k = Math.max(0.34, Math.min(1, Math.max(r[2] / W, r[3] / H) * 2.2)), w = W * k, h = H * k, x = Math.max(0, Math.min(W - w, r[0] + r[2] / 2 - w / 2)), y = Math.max(0, Math.min(H - h, r[1] + r[3] / 2 - h / 2));
    return ' style="object-view-box:inset(' + [y / H, 1 - (x + w) / W, 1 - (y + h) / H, x / W].map(function (v) { return (Math.max(0, v) * 100).toFixed(2) + '%'; }).join(' ') + ')"';
  }
  // 一张成片卡：s 是主进程 cards 给的那一条，newest 是不是这条片子最新的一版。旧的几版只留「再看一遍」
  function card(s, newest, W) {
    var shape = !s.width ? '' : W[s.height > s.width ? 'b28' : s.height === s.width ? 'b29' : 'b27'], long = s.seconds ? (Math.round(s.seconds * 10) / 10).toFixed(1) + ' ' + W.b22 : '', drafts = newest && s.drafts;
    return {tag: s.final ? W.a11 : '', undo: newest && s.final ? W.d23 : '', lit: !!(newest && (drafts || !s.final)),
      sub: drafts ? fill(W.a10, s.drafts) : s.round ? tally(s.round, W) : [shape, long].filter(Boolean).join('，'),
      go: !newest ? W.a8 : drafts ? W.a7 : s.final ? W.a8 : s.round ? W.a6 : W.a5};
  }
  // 单子上一条意见的图
  function pic(src, box, size) { return '<img src="' + esc(src) + '" alt="" loading="lazy"' + zoom(box, size) + '>'; }
  // 交给小薇的那条话：每条一张图、时间和那句话，准确位置折起来。round 是账上的那一轮，raw 是原话。
  // 交出去以后又出过别的成片（round.past），那时的截图就不直接摆着：要求打码的脸，改好以后不能还在对话里露着。点一下才拿出来看（chat.js）
  function asked(round, raw, W, url) {
    return '<div class="fr-asked"><div class="fr-asked-h">' + esc(fill(W.a12, round.notes.length)) + '</div>' + round.notes.map(function (n) {
      return '<div class="fr-asked-r">' + (!n.frame ? '<span class="fr-noimg"></span>' : round.past ? '<button type="button" class="fr-shut" data-film-pic="' + esc(JSON.stringify([url(n.frame), n.box, n.size])) + '">' + esc(W.e22) + '</button>' : pic(url(n.frame), n.box, n.size)) + '<div><div class="fr-asked-t">' + at(n.t) + (n.end_t == null ? '' : ' ' + esc(W.b21) + ' ' + at(n.end_t)) + '</div><div>' + esc(n.text) + '</div></div></div>';
    }).join('') + '<details><summary>' + esc(W.a13) + '</summary><pre>' + esc(raw) + '</pre></details></div>';
  }
  function title(x, W) { var f = x.films[0]; return fill(x.films.length > 1 ? W.a14 : x.round ? W.a3 : W.a1, f.name, x.films.length); }

  // 角上的小弹窗。o：root 挂在哪，text 字，api {showing({busy}), hold(id, on), done(id)}，cover(那一件) 封面地址，open(那一件) 点了进去
  function pop(o) {
    var W = o.text, box = document.createElement('div'), timer = 0, busy = false, seen = ''; box.className = 'fr-pops'; box.setAttribute('role', 'status'); o.root.appendChild(box);
    async function look() {
      clearTimeout(timer); var list; try { list = await o.api.showing({busy: busy}); } catch (e) { list = []; }
      var key = JSON.stringify(list.map(function (x) { return [x.id, x.films.map(function (f) { return f.rel; }), !!(o.cover && o.cover(x))]; }));
      if (key !== seen) {
        seen = key; box.innerHTML = list.map(function (x) {
          var src = o.cover && o.cover(x);
          return '<div class="fr-pop" data-id="' + x.id + '">' + (src ? '<img src="' + esc(src) + '" alt="">' : '<span class="fr-noimg"></span>') + '<div><div class="fr-pop-h">' + esc(title(x, W)) + '</div><div class="fr-pop-s">' + esc(x.round && tally(x.round, W) || W.a2) + '</div><button class="fr-pop-go">' + esc(x.round ? W.a6 : W.a5) + '</button></div>' +
            '<button class="fr-pop-x" aria-label="' + esc(W.b35) + '"><svg class="fr-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>';
        }).join(''); box._list = list;
      }
      clearTimeout(timer); if (list.length) timer = setTimeout(look, 1000);
    }
    var which = function (e) { var p = e.target.closest && e.target.closest('.fr-pop'); return p && (box._list || []).filter(function (x) { return String(x.id) === p.dataset.id; })[0]; };
    box.addEventListener('click', async function (e) { var x = which(e); if (!x) return; if (e.target.closest('.fr-pop-x')) { await o.api.done(x.id); look(); } else if (e.target.closest('.fr-pop-go, img, .fr-noimg')) { await o.api.done(x.id); look(); o.open(x); } });
    // 点它的时候光标留在原来打字的地方
    box.addEventListener('mousedown', function (e) { e.preventDefault(); });
    box.addEventListener('mouseover', function (e) { var x = which(e); if (x) o.api.hold(x.id, true); });
    box.addEventListener('mouseout', function (e) { var x = which(e), to = e.relatedTarget; if (x && !(to && to.closest && to.closest('.fr-pop') === e.target.closest('.fr-pop'))) o.api.hold(x.id, false); });
    // 手上正按着、拖着东西：先不出，松手再出
    root.addEventListener('pointerdown', function (e) { if (!box.contains(e.target)) busy = true; }, true);
    ['pointerup', 'pointercancel', 'blur', 'dragend', 'drop'].forEach(function (k) { root.addEventListener(k, function () { if (busy) { busy = false; look(); } }, true); });
    return {look: look, el: box};
  }
  root.FilmCards = {fill: fill, say: say, at: at, zoom: zoom, tally: tally, card: card, pic: pic, asked: asked, title: title, pop: pop};
  if (typeof module === 'object' && module.exports) module.exports = root.FilmCards;   // 主进程写系统通知用同一份说法
})(typeof window === 'undefined' ? globalThis : window);
