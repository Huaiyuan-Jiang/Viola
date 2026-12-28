// 浏览器窗口的工具栏、横条和停在发布前的那张卡。只画主进程给的状态（browser-bar:state），按钮都交回主进程做。字一律用 textContent 写。
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var NOTICE = {holdFailed: '这页已停。没能通知后台，请检查待发布的任务。', blocked: '这类地址打不开，换个普通网页地址试试', failed: '这个网页打不开。检查网络后点刷新', checkonly: '自查时只能打开本机地址'};
  var editing = false;
  function doing(b) { return window.BarWords.doing(b); }   // 横条那句怎么拼在 bar-words.js（bar.html 先加载它）
  $('url').addEventListener('focus', function () { editing = true; this.select(); });
  $('url').addEventListener('blur', function () { editing = false; });
  $('go').addEventListener('submit', function (e) { e.preventDefault(); window.bar.act('go', $('url').value); $('url').blur(); });
  [['back', 'back'], ['forward', 'forward'], ['reload', 'reload'], ['stop', 'stop'], ['dl-folder', 'folder'], ['card-send', 'send'], ['card-hold', 'hold'], ['card-close', 'dismiss'], ['dl-yes', 'dl-yes'], ['dl-no', 'dl-no']]
    .forEach(function (p) { $(p[0]).addEventListener('click', function () { window.bar.act(p[1], this.dataset.card); }); });
  $('banner-btn').addEventListener('click', function () { window.bar.act(this.dataset.act); });

  function draw(s) {
    $('back').disabled = !s.back; $('forward').disabled = !s.forward;
    $('reload').classList.toggle('hidden', !!s.loading); $('stop').classList.toggle('hidden', !s.loading);
    if (!editing) $('url').value = s.url || '';
    $('dl').classList.toggle('hidden', !s.download);
    if (s.download) $('dl-name').textContent = '下载好了：' + s.download.name;
    $('dl-ask').classList.toggle('hidden', !s.dlAsk);
    if (s.dlAsk) $('dl-ask-name').textContent = '网页要下载：' + s.dlAsk.name;
    var b = s.banner;
    $('banner').classList.toggle('hidden', !b);
    $('banner-mark').classList.toggle('hidden', !b || b.mode === 'user');
    document.title = b && b.mode !== 'user' ? '浏览器 · 小薇正在用' : '浏览器';   // 任务栏上也看得出
    if (b) {
      var mine = b.mode === 'user';
      $('banner-text').textContent = mine ? '现在你来操作，用完点右边还给 AI' : doing(b);
      $('banner-btn').textContent = mine ? '还给 AI' : '先让我来';
      $('banner-btn').dataset.act = mine ? 'giveback' : 'takeover';
    }
    $('notice').classList.toggle('hidden', !s.notice);
    $('notice').style.top = (48 + (b ? 36 : 0)) + 'px';
    if (s.notice) $('notice-text').textContent = NOTICE[s.notice] || NOTICE.failed;
    var c = s.card;
    $('card').classList.toggle('hidden', !c);
    if (c) {
      var ask = c.state === 'ask';
      $('card-ask').classList.toggle('hidden', !ask); $('card-done').classList.toggle('hidden', ask);
      if (ask) {
        $('card-send').disabled = !c.account;
        $('card-send').dataset.card = $('card-hold').dataset.card = c.id;
        $('card-title').textContent = c.who + '填好了，等你决定发不发';
        $('card-warn').textContent = (c.warn || []).join('\n'); $('card-warn').classList.toggle('hidden', !(c.warn || []).length);
        $('card-account').textContent = c.account ? '账号：' + c.account : '没认出账号，请接管网页，核对后自行发布。';
      } else {
        $('card-done-text').textContent = c.state === 'unknown' ? '发布结果不确定。请先去平台查看，不要重复发布。' : c.state === 'sent' ? '已经点了发布，在网页上看结果' : c.state === 'held' ? '没有发。' + c.who + '会在对话里等你' : '页面或答复变了，请重新确认。';
      }
    }
  }
  window.bar.onState(draw);
  // 深浅色跟主窗口：设置里换了（存储变化）、选「跟随系统」时系统换了，都当场跟着换；配色由 theme-boot.js 自己跟
  function theme() { var t = null; try { t = localStorage.getItem('creator-theme'); } catch (e) {}
    if (t !== 'dark' && t !== 'light') t = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    document.documentElement.dataset.theme = t; }
  window.addEventListener('storage', function (e) { if (!e || e.key === null || e.key === 'creator-theme') theme(); });
  try { var mm = window.matchMedia('(prefers-color-scheme: dark)'); if (mm.addEventListener) mm.addEventListener('change', theme); } catch (e) {}
})();
