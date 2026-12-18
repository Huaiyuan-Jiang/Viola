// 进度看板：最近几个项目各自怎样、每位成员在干什么。照 首页小组件标准 写，软件自带，也是做小组件的样例。
var esc = widget.esc, row = document.getElementById('row'), last = '';
function lines(p, most) {
  // 在干活、在等的成员排前面；都停着时只写项目那一句
  var busy = p.members.filter(function (m) { return m.state !== 'idle'; });
  if (!busy.length) return p.text ? '<div class="ln">' + esc(p.text) + '</div>' : '';
  return busy.slice(0, most).map(function (m) { return '<div class="ln"><i>' + esc(m.name) + '</i>' + esc(m.line || m.label) + '</div>'; }).join('');
}
function paint(d) {
  var w = d.words || {}, list = d.projects || [], sig = JSON.stringify([list, w]);
  if (sig === last) return; last = sig;
  document.getElementById('title').textContent = w.title || '';
  var doing = list.filter(function (p) { return p.state === 'doing'; }).length, asks = list.reduce(function (n, p) { return n + p.waiting; }, 0);
  document.getElementById('sum').textContent = list.length ? (doing ? doing + ' ' + ((w.st && w.st.doing) || '') : w.idleAll || '') + (asks ? ' · ' + asks + ' ' + (w.waiting || '') : '') : '';
  document.getElementById('empty').hidden = list.length > 0;
  document.getElementById('emptyT').textContent = w.empty || '';
  document.getElementById('emptyS').textContent = w.emptySub || '';
  row.hidden = !list.length;
  row.innerHTML = list.map(function (p) {
    return '<button class="card ' + esc(p.state) + (p.open ? ' open' : '') + '" data-id="' + esc(p.id) + '" title="' + esc(p.name + ' · ' + p.label) + '">' +
      '<div class="top"><span class="dot"></span><span class="nm">' + esc(p.name) + '</span><span class="st">' + esc(p.label) + '</span></div>' +
      lines(p, 2) + (p.waiting ? '<span class="ask">' + p.waiting + ' ' + esc(w.waiting || '') + '</span>' : '') + '</button>';
  }).join('');
}
row.addEventListener('click', function (e) { var b = e.target.closest('.card'); if (b) widget.act('open-project', {project: b.dataset.id}); });
widget.on('size', function (s) { document.body.classList.toggle('compact', !!s.compact); document.body.classList.toggle('narrow', s.w > 0 && s.w < 320); });
widget.on('data', paint);
