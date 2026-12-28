// 设置「关于」里的「更新」一节：当前有没有新版本、开关、检查更新、重启并更新、换回上一个版本。
// 数据走 window.creator.update(op)（shell/update/ipc.cjs）；没有更新地址时只写一行说明，不摆开关和按钮。
(function (root) {
  'use strict';
  var doc = root.document;
  var WORDS = '版本 关于 更新 升级 新版本 自动更新 检查更新 重启 换回 退回 恢复 旧版本';
  var ask = null, timer = null;   // ask：现在摆着哪个确认（restart、rollback）

  function el(tag, cls, text) { var e = doc.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = root.CreatorMac ? root.CreatorMac.say(text) : text; return e; }
  function button(cls, text, on) { var b = el('button', cls, text); b.type = 'button'; if (on) b.onclick = on; return b; }
  function pad(n) { return String(n).padStart(2, '0'); }
  // 今天写「今天 14:20」，昨天写「昨天 14:20」，更早写「12 月 14 日」
  function when(ms, now) {
    var d = new Date(ms), n = new Date(now || Date.now()), day = function (x) { return new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime(); };
    var hm = pad(d.getHours()) + ':' + pad(d.getMinutes()), diff = Math.round((day(n) - day(d)) / 864e5);
    return diff === 0 ? '今天 ' + hm : diff === 1 ? '昨天 ' + hm : (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日';
  }
  var APPLY_FAILED = '更新没能装上，已经保持原来的版本，不影响使用。可以稍后再点「检查更新」重试。';
  var BROKEN = '上次的更新没能完整装上，也没能换回原来的版本，软件可能不能正常用。请向给你软件的人要一份完整安装包，重新解压。';
  function text(s, now) {
    var v = s.version2 || '';
    switch (s.state) {
      case 'no-source': return '这一版还没有设置更新地址，暂时不会检查更新。';
      case 'off-unchecked': return '自动更新已关闭。想看有没有新版本，点「检查更新」。';
      case 'unchecked': return '还没检查过。';
      case 'checking': return '正在检查…';
      case 'latest': return '已经是最新版本。' + (s.lastCheck ? '上次检查：' + when(s.lastCheck, now) : '');
      case 'downloading': return '发现新版本 ' + v + '，正在下载（' + (s.done || 0) + ' / ' + (s.total || 0) + '）。';
      case 'ready': return '新版本 ' + v + ' 已经下好，下次打开小薇时自动换上。';
      case 'updated': return '已更新到 ' + v + '。';
      case 'needs-full': return '新版本 ' + v + ' 没法直接更新，找给你软件的人要一份完整安装包。';
      case 'offline': return '这次没连上更新地址，不影响使用，过会儿会自动再试。';
      case 'bad-package': return '下好的更新文件没通过安全检查，没有安装，不影响使用。可以稍后再点「检查更新」重试。';
      case 'disk': return '磁盘空间不够，没能下载更新。清理出一些空间后，再点「检查更新」。';
      case 'no-permission': return '没有权限修改小薇所在的文件夹，更新没装上。把整个小薇文件夹挪到桌面或文档里再试。';
      case 'rolled-back': return '上次的更新没能正常打开，已经自动换回原来的 ' + v + '。出问题的那一版不会再自动安装。';
      case 'broken-files': return BROKEN;
      case 'rolled-back-manual': return '已经换回上一个版本 ' + v + '。刚才换掉的那一版不会再自动安装。';
      default: return APPLY_FAILED;
    }
  }
  function api() { return root.creator && typeof root.creator.update === 'function' ? root.creator : null; }
  function redraw() { if (root.CreatorSettings) root.CreatorSettings.draw(); }
  function again(s) {   // 检查和下载时每一两秒看一次进度，设置页不在「关于」就不看了
    clearTimeout(timer);
    if ((s.state === 'checking' || s.state === 'downloading') && root.CreatorSettings && root.CreatorSettings.showing('about')) timer = setTimeout(redraw, 1200);
  }
  function confirmBox(kind, s) {
    var box = el('div', 'set-desc'); box.setAttribute('role', 'alertdialog');
    var title = kind === 'restart' ? '现在重启小薇？' : '换回上一个版本？';
    var body = kind === 'restart' ? '正在干活的 AI 会先停下来，小薇关掉再重新打开就会换上新版本。'
      : '小薇会换回 ' + (s.rollbackTo || s.version) + '，重新打开后生效，不会影响你的项目和设置。现在用的这一版之后不会再自动安装。';
    var go = function () {
      ask = null;
      var job = kind === 'restart' ? api().update('restart') : api().update('rollback');
      Promise.resolve(job).then(redraw, redraw);
    };
    var strong = el('div', '', title); strong.style.fontWeight = '600';
    box.append(strong, el('div', '', body), button('btn sm accent', kind === 'restart' ? '重启并更新' : '换回去', go),
      button('btn sm', kind === 'restart' ? '先不重启' : '取消', function () { ask = null; redraw(); }));
    return box;
  }
  async function sections(h) {
    var a = api(); if (!a) return null;
    var s; try { s = await a.update('status'); } catch (e) { return null; }
    if (!s || typeof s !== 'object') return null;
    again(s);
    var rows = [], busy = s.state === 'checking' || s.state === 'downloading';
    if (s.hasSource) {
      var seg = root.CreatorSettings && root.CreatorSettings.ui && root.CreatorSettings.ui.seg;
      if (seg) rows.push({key: 'update-auto', name: '自动检查并下载更新', words: WORDS, desc: [s.autoUnreadable ? '暂时读不到更新设置，已暂停自动检查。' : '小薇开着时在后台检查并下载。关掉后，只有点「检查更新」才会检查。我们会用检查更新的次数估算有多少台电脑在用，不记是谁。'],
        control: [seg('自动检查并下载更新', [['on', '开'], ['off', '关']], s.auto ? 'on' : 'off', function (v) { a.update('auto', v === 'on').then(redraw, redraw); })]});
    }
    var desc = [];
    if (s.state === 'ready' && s.notes) desc.push(el('div', 'set-desc', s.notes));
    if (ask) desc.push(confirmBox(ask, s));
    if (s.canRollback && !ask) desc.push(button('side-link', '换回上一个版本', function () { ask = 'rollback'; redraw(); }));
    var ctl = [];
    if (s.hasSource) {
      var check = button('btn sm' + (s.state === 'ready' ? '' : ' accent'), busy ? '正在检查…' : '检查更新', function () { a.update('check').then(redraw, redraw); redraw(); });
      if (busy) check.disabled = true;
      if (s.state === 'ready') ctl.push(button('btn sm accent', '现在重启并更新', function () { ask = 'restart'; redraw(); }));
      ctl.push(check);
    }
    rows.push({key: 'update-status', name: text(s), words: WORDS, desc: desc, control: ctl});
    return {note: s.updatedAt ? '更新于 ' + (new Date(s.updatedAt).getMonth() + 1) + ' 月 ' + new Date(s.updatedAt).getDate() + ' 日' : '',
      sections: [{title: '更新', sub: '新版本下好后，下次打开自动换上。更新不会打断你，也不影响你的项目和设置。', rows: rows}]};
  }
  root.UpdateSettings = {sections: sections, text: text, when: when};
})(window);
