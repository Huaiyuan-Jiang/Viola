// 项目对话顶部：成员干活期间只有用户能改的设置被改过，一轮结束软件改回去了。说是哪几项，给「采用改过的版本」和「不采用」。
// 被改回的可能是成员偷改的，也可能是用户在软件外面手动改的，软件分不出，所以字不能默认说是用户改的。
// 列表和恢复都经 put-back-ipc.cjs 交给 put_back.py，只认窗口钥匙签过名的清单。切项目、窗口回到前台、「未生效的改动」有新的一批时各看一次。
(function () {
  'use strict';
  var api = window.creator && window.creator.putBack;
  if (!api) return;
  var WORDS = {   // 给用户看的字（lost 那句在别处）
    said: '仅你能改的设置里，{files}在这轮成员工作期间有变动，已还原。改过的版本已移到「未生效的改动」里', sure: '，不是你自己改的就别采用。',
    restore: '采用改过的版本', dismiss: '不采用', done: '已采用改过的版本，{files}已生效。', ok: '知道了',
    partly: '{files}没能采用，设置可能又改过或暂时读不了。',
    deletes: '采用后会删除{files}，原文件会留在「未生效的改动」里。',
    lost: '另外，{files}你这轮在窗口里改的那版没留下，「采用改过的版本」不包含它们，需要你再设一次。',
    manual: '为防止误点生效，{files}不能在这里一键采用。自己改的请到对应页面重新设，不是就不用管。',   // 花钱同意、预算、密钥、检查确认表、录音能不能发出去（put_back.py 的 MANUAL）
    tools: '外部工具的设置和放行不能在这里一键采用。需要的话，请到「设置 → 外部工具」里自己操作一遍。'
  };
  // 外部工具的几份，文件名看不出改的是什么：说清楚
  var CALLED = {'外部工具.json': '外部工具的设置', '外部工具_挂载.json': '外部工具的设置', '外部工具_放行.json': '外部工具的放行（哪个项目能用哪个工具）',
    '外部工具_改到一半.json': '外部工具设置改到一半的记录', '外部工具_项目开关.json': '外部工具在各个项目里的开关'};
  var checking = false, again = false, lastFocus = 0;

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function called(list) { return (list || []).map(function (f) { return CALLED[f] || f; }).filter(function (n, i, every) { return every.indexOf(n) === i; }); }
  function names(list) {
    var all = called(list);
    return all.slice(0, 4).join('、') + (all.length > 4 ? ' 等' : '');
  }

  async function check() {
    if (checking) { again = true; return; }
    checking = true;
    try {
      var r = await api.call('list').catch(function () { return null; });
      var old = document.querySelector('.put-back-banner'); if (old) old.remove();
      var page = document.getElementById('project-page');
      var it = r && r.items && r.items[0];
      if (!page || !it) return;
      var bar = el('div', 'put-back-banner'); bar.setAttribute('role', 'status');
      var adopt = !it.adoptable || it.adoptable.length > 0;   // 没有能一键采用的：不摆「采用」，只摆「知道了」
      var tools = (it.manual || []).filter(function (f) { return CALLED[f]; }), manual = (it.manual || []).filter(function (f) { return !CALLED[f]; });
      var say = el('span', '', WORDS.said.replace('{files}', names(it.files)) + (adopt ? WORDS.sure : '。') + (it.lost && it.lost.length ? WORDS.lost.replace('{files}', names(it.lost)) : '')
        + (tools.length ? WORDS.tools : '') + (manual.length ? WORDS.manual.replace('{files}', names(manual)) : '')
        + (it.deletes && it.deletes.length ? WORDS.deletes.replace('{files}', called(it.deletes).join('、')) : ''));   // 会删掉的一份不漏，不用「等」带过
      if (it.unverified) say.textContent = '还有一批设置改动无法核实，已保留在「未生效的改动」里。请到设置页核对。';
      var ok = el('button', 'btn sm accent', WORDS.restore), no = el('button', 'btn sm', adopt ? WORDS.dismiss : WORDS.ok);
      ok.type = no.type = 'button';
      ok.onclick = async function () {
        ok.disabled = no.disabled = true;
        try {
          var done = await api.call('restore', it.name);
          if (!(done.restored || []).length && !(done.skipped || []).length) { bar.remove(); check(); return; }   // 只有本来就不放回的几项：没什么可说的
          say.textContent = (done.skipped && done.skipped.length ? WORDS.partly.replace('{files}', names(done.skipped)) : WORDS.done.replace('{files}', names(done.restored)));
          if (done.retry && done.retry.length) {
            ok.textContent = '重试'; ok.disabled = no.disabled = false;
            return;
          }
          ok.remove(); no.textContent = WORDS.ok; no.disabled = false; no.onclick = function () { bar.remove(); check(); };
        } catch (e) { say.textContent = String(e && e.message || e); ok.disabled = no.disabled = false; }
      };
      no.onclick = async function () { no.disabled = true; await api.call('dismiss', it.name).catch(function () {}); bar.remove(); check(); };
      bar.append(say, ...(adopt ? [ok, no] : [no]));
      page.prepend(bar);
    } finally {
      checking = false;
      if (again) { again = false; check(); }
    }
  }

  if (api.onChanged) api.onChanged(check);
  window.addEventListener('focus', function () { if (Date.now() - lastFocus > 30000) { lastFocus = Date.now(); check(); } });   // 回到前台最多半分钟问一次
  setTimeout(check, 2000);
  window.CreatorPutBack = {check: check};
})();
