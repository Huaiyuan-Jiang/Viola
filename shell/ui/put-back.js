// 项目对话顶部：成员干活期间只有用户能改的设置被改过，一轮结束软件改回去了。说是哪几项，给「采用改过的版本」和「不采用」。
// 被改回的可能是成员偷改的，也可能是用户在软件外面手动改的，软件分不出，所以字不能默认说是用户改的。
// 列表和恢复都经 put-back-ipc.cjs 交给 put_back.py，只认窗口钥匙签过名的清单。切项目、窗口回到前台、「未生效的改动」有新的一批时各看一次。
(function () {
  'use strict';
  var api = window.creator && window.creator.putBack;
  if (!api) return;
  var WORDS = {   // 给用户看的字（lost 那句在别处）
    said: '仅你能改的设置里，{files}在这轮成员工作期间有变动，已还原。改过的版本已移到「未生效的改动」里，不是你自己改的就别采用。',
    restore: '采用改过的版本', dismiss: '不采用', done: '已采用改过的版本，{files}已生效。', ok: '知道了',
    partly: '{files}改过的版本没采用成功，可能移出后有变动或读不了。',
    lost: '另外，{files}你这轮在窗口里改的那版没留下，「采用改过的版本」不包含它们，需要你再设一次。',
    manual: '为防止误点生效，{files}不能在这里一键采用。自己改的请到对应页面重新设，不是就不用管。'   // 花钱同意、预算、密钥、检查确认表（put_back.py 的 MANUAL）
  };
  var checking = false, again = false, lastFocus = 0;

  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
  function names(list) { var shown = (list || []).slice(0, 4).join('、'); return shown + ((list || []).length > 4 ? ' 等' : ''); }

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
      var say = el('span', '', WORDS.said.replace('{files}', names(it.files)) + (it.lost && it.lost.length ? WORDS.lost.replace('{files}', names(it.lost)) : '')
        + (it.manual && it.manual.length ? WORDS.manual.replace('{files}', names(it.manual)) : ''));
      var adopt = !it.adoptable || it.adoptable.length > 0;   // 没有能一键采用的：不摆「采用」，只摆「知道了」
      var ok = el('button', 'btn sm accent', WORDS.restore), no = el('button', 'btn sm', adopt ? WORDS.dismiss : WORDS.ok);
      ok.type = no.type = 'button';
      ok.onclick = async function () {
        ok.disabled = no.disabled = true;
        try {
          var done = await api.call('restore', it.name);
          if (!(done.restored || []).length && !(done.skipped || []).length) { bar.remove(); check(); return; }   // 只有本来就不放回的几项：没什么可说的
          say.textContent = (done.skipped && done.skipped.length ? WORDS.partly.replace('{files}', names(done.skipped)) : WORDS.done.replace('{files}', names(done.restored)));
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
