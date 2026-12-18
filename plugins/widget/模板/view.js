// 模板：列出最近的项目和它们现在怎样，点一行打开那个项目。照用户要的改；规矩见 widget 标准（python {kit}/tool.py widget 标准）。
var esc = widget.esc, list = document.getElementById('list');
document.getElementById('title').textContent = '__NAME__';
widget.on('data', function (d) {
  list.innerHTML = (d.projects || []).map(function (p) {
    return '<button class="it ' + esc(p.state) + '" data-id="' + esc(p.id) + '"><span class="nm">' + esc(p.name) + '</span><span class="st">' + esc(p.label) + '</span></button>';
  }).join('');
});
widget.on('size', function (s) { document.body.classList.toggle('compact', !!s.compact); });
list.addEventListener('click', function (e) { var b = e.target.closest('.it'); if (b) widget.act('open-project', {project: b.dataset.id}); });
