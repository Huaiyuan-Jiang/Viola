/* 剪辑页上的那个小弹窗：正在剪辑页里忙，别的片子做好了，角上说一声。点了收起剪辑页、直接进那条片子。
   只在从新界面进来的剪辑页、白模页里会出（主进程定，install.cjs 的 pops）；用旧界面的人看不到。剪辑页自己的东西一样不动。 */
(function () {
  'use strict';
  var api = window.creator; if (!api || !api.film) return;
  var p = window.FilmCards.pop({root: document.body, text: window.FilmWords, cover: function (x) { return x.cover; }, open: function (x) { api.film('go', {folder: x.folder, rel: x.films[0].rel}); },
    api: {showing: function (o) { return api.film('pops', o); }, hold: function (id, on) { return api.film('hold', {id: id, on: on}); }, done: function (id) { return api.film('done', {id: id}); }}});
  api.onFilm(function (m) { if (m.pops) p.look(); });
  window.addEventListener('focus', function () { p.look(); });
})();
