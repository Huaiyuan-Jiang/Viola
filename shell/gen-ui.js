/* AI 生成的东西在界面上怎么说、怎么看（gen 插件的数据）。
   不写死任何一家服务：服务名、模型、单位都照记录里写的显示。
   - price / approval：价钱和「谁同意的」的说法，来历和确认卡用同一套。价钱没算全的一定写出来，查不到就写查不到。
   - About：点一个旁边带来历记录（名字.json）的文件，右边栏换成它的来历。 */
(function (root) {
  'use strict';
  function num(n) { return Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100); }
  // p：{amount, unit, how, complete}；refs：带了几张参考图（价钱没算全时说是不是因为它）
  function price(p, refs) {
    if (!p || typeof p.amount !== 'number') return {text: '价钱查不到' + (p && p.how ? '（' + p.how + '）' : ''), whole: false, known: false};
    var base = '约 ' + num(p.amount) + ' ' + (p.unit || '');
    if (p.complete) return {text: base + (p.how ? '（' + p.how + '）' : ''), whole: true, known: true};
    // 「没算全」放在最前面：扫一眼先看到的不能是一个像算全了的数
    return {text: '没算全：' + base + (refs ? '，没算参考图，带上参考图实际可能更多' : '，实际可能更多'), whole: false, known: true};
  }
  function approval(a) {
    if (!a || !a.by) return '记录里没写';
    if (a.said) return '你同意的，你当时说：「' + a.said + '」';
    if (a.by === '免问范围') return '没有问你：在你设的免问范围里';
    return a.by;
  }

  var api = null, box = null, hooks = {}, current = null, asked = 0;
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; }
  function row(dl, label, value) { dl.append(el('dt', null, label)); var dd = el('dd'); if (typeof value === 'string') dd.textContent = value; else dd.append(value); dl.append(dd); }
  function refItem(rel, r, i) {
    var li = el('li', 'fa-ref');
    if (!r.exists) { li.append(el('span', 'fa-ref-name', r.name), el('span', 'fa-ref-note', '找不到了')); if (r.where) li.title = r.where; return li; }
    if (r.inside) {
      var b = el('button', 'fa-ref-open', r.name); b.type = 'button'; b.title = r.rel + '\n点一下在软件里看';
      b.onclick = function () { if (root.PreviewUI) root.PreviewUI.open(r.rel, {from: b}); else api.openFile(r.rel).catch(function (e) { if (hooks.fail) hooks.fail(e); }); }; li.append(b); return li;   // 在软件里看（视频在软件里放），不跳到别的程序
    }
    li.append(el('span', 'fa-ref-name', r.name), el('span', 'fa-ref-note', '在项目外')); li.title = r.where;   // 完整位置放在鼠标停留的提示里，页面上只说在项目外
    var s = el('button', 'side-link fa-ref-show', root.CreatorMac ? root.CreatorMac.say('在文件夹里显示') : '在文件夹里显示'); s.type = 'button';
    s.onclick = function () { api.revealRef(rel, i).catch(function (e) { if (hooks.fail) hooks.fail(e); }); }; li.append(s); return li;
  }
  function draw(info) {
    var head = box.querySelector('#about-hd'), rows = box.querySelector('#about-rows');
    head.replaceChildren(el('b', 'mn', info.name), el('span', 'mstate', '这个文件是怎么生成的'));
    var dl = el('dl', 'fa-rows');
    row(dl, '用的服务', [info.service, info.model].filter(Boolean).join(' · ') || '记录里没写');
    var pr = el('div', 'fa-prompt', info.prompt || '记录里没写'); row(dl, '提示词', pr);
    row(dl, '设置', info.params.length ? info.params.map(function (p) { return p[0] + '=' + p[1]; }).join('、') : '都用默认');
    if (info.refs.length) { var ul = el('ul', 'fa-refs'); info.refs.forEach(function (r, i) { ul.append(refItem(info.rel, r, i)); }); row(dl, '参考', ul); }
    else row(dl, '参考', '没有');
    var p = price(info.price, info.refs.length), pv = el('div');
    pv.append(el('span', p.whole ? null : 'fa-warn', p.text), el('span', 'fa-sub', '这是开始生成之前的报价，实际扣多少以' + (info.service || '那家服务') + '的账单为准'));
    row(dl, '报价', pv);
    row(dl, '谁同意的', approval(info.approval));
    if (info.made) row(dl, '生成于', info.made);
    var ids = (info.job ? [info.job + '（软件里）'] : []).concat(info.remote.map(function (r) { return r + '（' + (info.service || '生成服务') + '那边）'; }));
    if (ids.length) row(dl, '任务号', ids.join('、'));
    rows.replaceChildren(dl);
  }
  // 显示了就回 true；文件没有来历记录（或读不出来）回 false，文件栏照旧把它提到说话框里
  async function show(rel) {
    var mine = ++asked, info = await api.about(rel);
    if (mine !== asked) return true;   // 又点了别的：这次的结果不要了
    if (!info) return false;
    current = info; draw(info); hooks.toggle(true); box.querySelector('#about-back').focus();
    return true;
  }
  function hide() { asked++; if (!current) return; current = null; hooks.toggle(false); }
  function attach(o) {
    api = o.api; box = o.box; hooks = o;
    box.querySelector('#about-back').onclick = function () { hide(); };
    box.querySelector('#about-mention').onclick = function () { var c = current; if (c) { hide(); o.mention(c.rel); } };
    box.querySelector('#about-open').onclick = function () { if (current) api.openFile(current.rel).catch(function (e) { if (o.fail) o.fail(e); }); };
  }
  root.GenUI = {price: price, approval: approval, About: {attach: attach, show: show, hide: hide, open: function () { return !!current; }, current: function () { return current; }}};
})(typeof window === 'undefined' ? globalThis : window);
