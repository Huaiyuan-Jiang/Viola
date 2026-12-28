/* 交付检查页（项目里的二级页面）：每一轮交付跑了哪些检查、各自结果和证据，没过或坏了的能放行一次。
   数据是时间线里 work 层 kind 为 checks 的条目（见仓库根目录的 检查约定.md），chat.js 把它的 checks 留在干活记录那一行上（checks、job）。
   检查是用户写的程序，写出什么都有可能：每一项只留页面用的几样，长度都卡住；页面上的字一律用 textContent 写。
   证据图走 creator-media://f/<相对项目的路径>（review.cjs 的 serve；.creator/jobs/<件>/checks/ 下面的图单独认，见 inside.cjs 的 evidence）。 */
(function (root) {
  'use strict';
  const copy = {
    "checkList": "检查记录",
    "roundWho": "第【轮次】轮检查，【成员】",
    "requestHeld": "你还有单独发给别人的草稿，先处理完，才能填入给Viola的检查请求。",
    "roundLabel": "第【轮次】轮检查",
    "taskTag": "工作编号 【编号】",
    "version": "对应文件 【文件】",
    "unknownVersion": "这次没记录对应成片，查的不一定是最新版。可在「交付检查」页用「填入重查请求」请Viola重查。",
    "held": "有【条数】条检查等你确认才会运行，这次没跑。",
    "heldGo": "去交付检查页",
    "skipped": "【检查】已跳过，原因是【原因】。",
    "unknownSkip": "【检查】已跳过，没有提供原因。",
    "issues": "待解决问题",
    "ruleTitle": "检查标准",
    "noChecks": "还没有交付检查记录，这说明不了有没有出成片。",
    "allOn": "开启可用内置检查",
    "allOnHint": "核对后再开启，只影响后续检查，不会立刻重查当前视频。",
    "bulkPartial": "部分检查没开启成功，请核对每个开关。",
    "confirm": "确认执行",
    "cancel": "取消",
    "chooseFilm": "请选择一条成片",
    "unmatchedFilm": "这条记录无法确定对应哪条已交付成片，为免选错暂未自动选中，请手动选择。",
    "checkSelect": "要重查的成片",
    "checkAction": "填入重查请求",
    "checkHint": "只会把请求填进输入框，不会立刻开始检查。重查时只核对已开启的检查。",
    "checkPrompt": "请Viola只核对 【文件】 这一版已开启的交付检查。没过和跳过的项请逐条说明原因，先不要改文件。",
    "noFilm": "对话里还没有明确交付的成片可选。"
  };
  var STATE = {passed: '已通过', failed: '没通过', broken: '检查出错', skipped: '已跳过', waived: '已放行', later: '没查完', stopped: '已停止', unconfirmed: '待同意运行'};
  var SOURCE = {'项目': '这个项目', '项目/检查': '这个项目', '项目/checks': '这个项目', '用户': '所有项目通用'};   // 核心把项目里的两个检查文件夹分开记
  var BAD = {failed: 1, broken: 1};   // 要你看的：没过、检查自己坏了。这两种能放行
  // unconfirmed：项目里的检查文件有新加、改过或删掉的，用户还没同意，这次没运行（原来算成「检查出错」，每条都重复同一段原因）。
  // 不是没过也不是坏了，不能放行，要的是到这一页上面点同意：卡片上一句话加一个按钮（roundInfo 的 held）
  var ORDER = {failed: 0, broken: 1, unconfirmed: 2, waived: 3, later: 4, stopped: 5, passed: 6, skipped: 7};
  var MAX_EVIDENCE = 10;

  // 软件自带的检查在页面上叫什么：文件名是做的人起的，有的和查的内容对不上（「编码器」查的是成片在手机、电脑、平台上能不能直接播放）。
  // 叫法只写在 checks_templates/<名字>.json 的 title 里，核心说检查时也照它；窗口里主进程读好经 preload 给（creator.checkNames，见 check-names.cjs），Node 里跑测试时直接读。
  // 交付检查页的开关、每一轮的结果、对话里「你放行了一次检查」都照它写；不是自带的照文件名写。
  var NAMES = shipped();
  function shipped() {
    var given = root.creator && root.creator.checkNames, out = {};
    if (!given || typeof given !== 'object') try { given = typeof module !== 'undefined' && typeof require === 'function' ? require('./check-names.cjs').read() : null; } catch (e) { given = null; }
    Object.keys(given || {}).forEach(function (k) { if (k !== '__proto__' && typeof given[k] === 'string' && given[k]) out[k] = given[k]; });
    return out;
  }
  function nameOf(name) { return Object.prototype.hasOwnProperty.call(NAMES, name) ? NAMES[name] : name; }
  function str(v, n) { return typeof v === 'string' ? v.trim().slice(0, n) : typeof v === 'number' && isFinite(v) ? String(v) : ''; }
  function label(state) { return STATE[state] || '状态未知'; }

  // 一项证据：label 再加 value（一个数或一小段字）、text（一段文字）、image（一张图）之一
  function proof(x) {
    if (!x || typeof x !== 'object') return null;
    var out = {label: str(x.label, 200)};
    if (typeof x.image === 'string' && x.image.trim()) out.image = x.image.trim().slice(0, 400);
    else if (typeof x.text === 'string' && x.text.trim()) out.text = x.text.trim().slice(0, 4000);
    else if (str(x.value, 300)) out.value = str(x.value, 300);
    else return null;
    return out;
  }
  // 核心给的一条检查，只留页面用的几样
  function clean(c) {
    if (!c || typeof c !== 'object') return null;
    var name = str(c.name, 120); if (!name) return null;
    var list = function (v, n, len) { return Array.isArray(v) ? v.map(function (x) { return typeof x === 'string' ? x.slice(0, len) : str(x, len); }).filter(Boolean).slice(0, n) : []; };
    return {name: name, files:Array.isArray(c.files)?checkedFiles(c.files):null, waivedRound:c.waived_round, title: str(c.title, 120), state: typeof c.state === 'string' ? c.state : '', advisory: c.advisory === true, source: str(c.source, 40), rule: str(c.rule, 1000),
      content_id:c.content_id, check_version:c.check_version, waived_problems: list(c.waived_problems, 10, 1000), problems: list(c.problems, 10, 1000), tell: str(c.tell, 1000), why: typeof c.why === 'string' ? c.why : str(c.why, 1000),
      evidence: Array.isArray(c.evidence) ? c.evidence.slice(0, MAX_EVIDENCE).map(proof).filter(Boolean) : []};
  }
  function cleanAll(v) { return Array.isArray(v) ? v.map(clean).filter(Boolean) : []; }

  // 一轮里各种结果几条：没通过、检查出错在前（「1 条没通过，3 条已通过」）
  function counts(checks) {
    var n = {}; checks.forEach(function (c) { n[c.state] = (n[c.state] || 0) + 1; });
    return Object.keys(n).sort(function (a, b) { return (a in ORDER ? ORDER[a] : 9) - (b in ORDER ? ORDER[b] : 9); })
      .map(function (s) { return n[s] + ' 条' + label(s); }).join('，');
  }
  // 左栏每一轮那一小行：有没过的先说几条没过；每一条都是「已通过」才说全部通过；全跳过、没查完、停了照实说各几条
  function roundSummary(checks) {
    var fails = checks.filter(function (c) { return BAD[c.state]; }).length;
    if (fails) return fails + ' 条' + label('failed');
    if (checks.length && checks.every(function (c) { return c.state === 'passed'; })) return '全部通过';
    return counts(checks) || '没有检查结果';
  }

  // 页面排好的列表（chat.js 的 items）里每一轮交付，最新的在前。
  // 第几次（n）按整个项目往上数：原来按每件活各自数，打回重交是「第 2 轮」，可用户再叫它交一次就是新的一件活，
  // 又从「第 1 轮」数起，排在「第 2 轮」上面，用户看不出先后。用户不知道「件」，只看得到一次次交付。打回了几次（pushed）照旧跟着这件活累计。
  function rounds(items) {
    var out = [], lastOf = {}, pushed = {}, n = 0;
    (items || []).forEach(function (it) {
      if (!it || it.type !== 'work') return;
      (it.rows || []).forEach(function (r) {
        var job = r.job == null ? '' : String(r.job);
        if (r.kind === 'pushback') { pushed[job] = (pushed[job] || 0) + 1; if (lastOf[job]) lastOf[job].pushed = pushed[job]; return; }
        if (!r.checks || !r.checks.length) return;
        var round = {id: r.id, job: r.job == null ? null : r.job, n: ++n, seat: r.seat, name: r.name, time: r.time, checks: r.checks, files: checkedFiles(r.checked_files), pushed: pushed[job] || 0};
        lastOf[job] = round; out.push(round);
      });
    });
    return out.reverse();
  }
  function deliveryKey(r,c) {
    var files=c.files || r.files || r.checked_files || [];
    return JSON.stringify([c.name,r.seat,files.length ? files.slice().sort() : r.job ?? r.id]);
  }
  function selectionKey(name,round) {return round ? JSON.stringify([name,round]) : name;}
  // 按检查、成员和文件记最近一次有结论的结果：过了、放行了就不用管了；没通过、检查出错就是还没解决，记着是哪一轮（latest）。
  // 跳过、没查完、停了不算结论（这一次没查到它，之前没过的还在）。不按「件」分：用户再叫成员交一次是新的一件活，前一件没过的那条在新的这次过了就算解决。
  // 核心每次交付把这件活开工时读到的检查都列上（没轮到的记跳过）：没过以后才开工的一件活交付时根本没有这一条，就是用户把它关掉或删掉了，也不用管了。
  // 开工早于没过的那件活（几位同时在干）用的是旧的那份清单，缺这一条不算。
  // waived：最近一次没过以后，对话里你又放行过这一条（kind 为 waive 的那一行）
  function unsettled(items) {
    var latest = {}, at = {}, waived = {}, started = {}, pos = 0;
    (items || []).forEach(function (it) {
      if (!it) return;
      if (it.type === 'msg' && it.kind === 'waive') { var name = waiveName(it);
        var matches=Object.keys(latest).filter(k=>JSON.parse(k)[0]===name && (!it.waivedRound || latest[k]===it.waivedRound));
        if(matches.length===1)waived[matches[0]]=true; return; }
      if (it.type !== 'work') return;
      (it.rows || []).forEach(function (r) {
        var job = r.job == null ? '' : String(r.job); pos++;
        if (r.kind === 'start' && job) started[job] = pos;
        if (!r.checks || !r.checks.length) return;
        var here = {}; r.checks.forEach(function (c) { if (c) here[c.name] = 1; });
        Object.keys(latest).forEach(function (k) {
          var name=JSON.parse(k)[0];
          if (!here[name] && started[job] > at[k] && deliveryKey(r,{name:name})===k) { delete latest[k]; delete waived[k]; }
        });
        r.checks.forEach(function (c) {
          if (!c) return;
          var k=deliveryKey(r,c);
          if (BAD[c.state]) { latest[k] = r.id; at[k] = pos; delete waived[k]; }
          else if (c.state === 'passed' || c.state === 'waived') { delete latest[k]; delete waived[k]; }
        });
      });
    });
    return {latest: latest, waived: waived};
  }
  // 入口要不要红点：还有没解决的没通过或检查出错（原来按每件活最新一轮算，没过就停了的那件活永远亮着）。
  // 只放行、还没再交的照亮：放行要等下次交付才用得上，这件活要是停了，还得你叫它再交（放行完红点就消，容易以为没事了）；悬停的话说清还差这一步（entry）
  function alarm(items) { return Object.keys(unsettled(items).latest).length > 0; }
  // 检查文件有了变化、之后还没跑过检查：页面顶上那一条（核心的话原样，它在对话里也有）
  function changed(items) {
    var text = '';
    (items || []).forEach(function (it) {
      if (!it) return;
      if (it.type === 'msg' && it.kind === 'checks_changed') text = it.text;
      else if (it.type === 'work' && (it.rows || []).some(function (r) { return r.checks && r.checks.length; })) text = '';
    });
    return text;
  }
  // 对话里那一行（跑了检查要进对话，证据从这一行点进检查页）
  function line(name, checks) { return (name ? name + '的交付' : '交付') + '已检查：' + counts(checks); }

  function mediaUrl(rel) { var M = root.CreatorMedia; return M ? M.url('f', rel, opt && opt.folder()) : ''; }   // 带项目记号（media-url.js）
  // 图在项目文件夹里时核心给相对路径；给了绝对路径就是在项目外，窗口打不开
  function outside(p) { return /^([a-zA-Z]:[\\/]|[\\/])/.test(p) || p.split(/[\\/]/).indexOf('..') >= 0; }

  // ---- 页面 ----
  var host = null, api = null, opt = null, picked = null, key = '', waives = {}, wantApprove = false;   // wantApprove：点了「去确认」，清单读回来、确认栏画出来就滚过去
  // 项目里Viola叫什么就写什么（和看片页一样，总导演的项目不写「Viola」）：先看 opt.viola，没有就从名字表（opt.names 给的 [[席位, 名字], …]）里找
  function violaName() {
    var n = opt && typeof opt.viola === 'function' ? opt.viola() : '';
    if (!(typeof n === 'string' && n.trim()) && opt && typeof opt.names === 'function') {
      try { var pairs = JSON.parse(opt.names()); if (Array.isArray(pairs)) pairs.forEach(function (x) { if (Array.isArray(x) && x[0] === 'viola' && typeof x[1] === 'string') n = x[1]; }); }
      catch (e) { /* 名字表读不出来：照旧写「Viola」 */ }
    }
    return typeof n === 'string' && n.trim() ? n.trim() : 'Viola';
  }
  // 放行过、还没用掉的：核心每放行一次记一张，下次交付这条没通过或检查出错时用掉一张（core/desk/rules.py 的 waive、waiver）。
  // 对话里按先后数：你放行一次（kind 为 waive 的那一行）加一，后来交付里这条算放行过了（state 为 waived）减一，还剩的就是放行过、下次交付才用的。
  // 刚放行完、对话里还没刷出那一行时，页面自己按「项目 + 检查名」记着（granted，值是那时对话里已有几次放行），对话里多出来以后就不用记了。
  var granted = {};
  function waiveName(it) {
    if (!it.waivedRound && /：只放行这几处：/.test(it.text || '')) return ''; // 旧版没记录范围，仍需重新选择。
    if (typeof it.checkName === 'string' && it.checkName) return it.checkName;   // 桥接给了检查名就用它
    var m = /放行了(?:一次)?检查「(.+?)」(?=（仅限|：|$)/.exec(String(it.text || '')); return m ? m[1] : '';
  }
  function waivedLeft(items, folder) {
    var left = {}, said = {};
    (items || []).forEach(function (it) {
      if (!it) return;
      if (it.type === 'msg' && it.kind === 'waive') { var n = selectionKey(waiveName(it),it.waivedRound); if (n) { left[n] = (left[n] || 0) + 1; said[n] = (said[n] || 0) + 1; } }
      else if (it.type === 'work') (it.rows || []).forEach(function (r) { (r.checks || []).forEach(function (c) { if (c && (c.waivedRound || c.state === 'waived')) { var used=selectionKey(c.name,c.waivedRound); if(left[used]) left[used]--; } }); });
    });
    Object.keys(granted).forEach(function (k) {
      var i = k.indexOf('\n'); if (k.slice(0, i) !== folder) return;
      var name = k.slice(i + 1);
      if ((said[name] || 0) > granted[k]) delete granted[k]; else left[name] = (left[name] || 0) + 1;
    });
    return left;
  }
  function waivedWords(c, round) {
    return '已放行。这次只认现在这一份文件里你选中的问题。' + (round.name || '成员') + '要是正在重做，文件变了就要在新的结果上再放行；要是已经停下了，在对话里让它再交一次。';   // 不说「这件活」：用户分不清这条和这件活
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  function button(cls, text, fn) { var b = el('button', cls, text); b.type = 'button'; b.onclick = fn; return b; }
  function tag(state) { return el('span', 'ck-tag ' + (STATE[state] ? state : 'unknown'), label(state)); }

  // 一条检查的短说明（收起的那一行）
  function brief(c) {
    if (c.why) return c.why;
    if (BAD[c.state] && c.problems.length) return c.problems.join('；');
    var v = c.evidence.filter(function (x) { return x.value; }).map(function (x) { return x.label + ' ' + x.value; });
    return v.length ? v.join('，') : c.rule;
  }
  function field(k, v) { var d = el('div', 'ck-field'); d.append(el('div', 'ck-k', k), el('div', 'ck-t', v)); return d; }
  function evidence(c, side) {
    var box = el('div', 'ck-field'), vals = c.evidence.filter(function (x) { return x.value; });
    if (vals.length) { box.append(el('div', 'ck-k', '检查详情')); var g = el('div', 'ck-ev'); vals.forEach(function (x) { g.append(el('span', '', x.label), el('b', '', x.value)); }); box.append(g); }
    c.evidence.filter(function (x) { return x.text; }).forEach(function (x) { box.append(el('div', 'ck-k', x.label || '检查详情'), el('pre', 'ck-text', x.text)); });
    c.evidence.filter(function (x) { return x.image; }).forEach(function (x) {
      var f = el('figure', 'ck-pic'); f.append(el('figcaption', 'ck-k', x.label || '检查详情'));
      if (outside(x.image)) f.append(el('div', 'ck-note', '图片不在项目文件夹内，无法显示：' + x.image));
      else {
        var img = el('img', 'ck-img'); img.alt = x.label || '检查详情图片'; img.loading = 'lazy'; img.src = mediaUrl(x.image.replace(/\\/g, '/'));
        img.title = '放大'; img.onclick = function () { img.classList.toggle('big'); };
        img.onerror = function () { f.replaceChildren(el('figcaption', 'ck-k', x.label || '检查详情'), el('div', 'ck-note', '图片无法显示（可能已删除）：' + x.image)); };
        f.append(img);
      }
      side.append(f);
    });
    return box.children.length ? box : null;
  }
  // 放行：先写一句理由（可以不写），再按「放行一次」。交给核心记下，下一次这条检查交付时没过或坏了算放行一次。
  // 放行过还没用掉的，只说一次「已放行」，不再摆第二个放行按钮（left 见 waivedLeft）。
  // 只看 left，不另记「这一页放行过」：页面开着时放行用掉、同一条又没过，最新那次要能再放行（原来记在页面上，要重进页面才清）
  function waiveBox(c, round, left) {
    var key=selectionKey(c.name,round.id), w = waives[key] || {}, box = el('div', 'ck-acts');
    if (left && (left[key] > 0 || left[c.name] > 0)) { box.append(el('span', 'ck-note ck-done', waivedWords(c, round))); return box; }
    if (!w.open) {
      box.append(button('btn sm', '放行一次', function () { waives[key] = {open: true, text: ''}; draw(true); }));
      var note = c.state === 'broken' ? '这条检查出错了，不算' + (round.name || '成员') + '没通过' : round.pushed ? (round.name || '成员') + '已重做 ' + round.pushed + ' 次，仍没通过' : '';
      if (note) box.append(el('span', 'ck-note', note));
      return box;
    }
    var form = el('div', 'ck-waive'), ta = el('textarea', 'ck-why');
    ta.placeholder = '为什么放行，可以不写'; ta.maxLength = 2000; ta.value = w.text || ''; ta.dataset.check = c.name; ta.oninput = function () { w.text = ta.value; };
    // 没过的地方不止一处（比如成片和草稿里的原录音各算一处）：理由只供阅读，另外把具体问题和文件交给核心。
    // 一个都不勾就是整条放行（原来只能整条一刀切）
    var picks = null;
    if (c.problems.length > 1) {
      w.only = w.only || {};
      picks = el('div', 'ck-picks'); picks.append(el('div', 'ck-note', '只放行其中几处（不勾就是整条）：'));
      c.problems.forEach(function (p, i) {
        var lb = el('label', 'ck-pick'), cb = el('input'); cb.type = 'checkbox'; cb.checked = !!w.only[i]; cb.disabled = !!w.busy;
        cb.onchange = function () { if (cb.checked) w.only[i] = p; else delete w.only[i]; go.textContent = goText(); };
        lb.append(cb, el('span', null, p)); picks.append(lb);
      });
    }
    var goText = function () { var n = Object.keys(w.only || {}).length; return w.busy ? '正在放行…' : n ? '只放行这 ' + n + ' 处' : '放行一次'; };
    var go = button('btn sm primary', goText(), function () { send(c, round, w, folderNow()); });
    go.disabled = !!w.busy;
    var no = button('btn sm', '取消', function () { delete waives[key]; draw(true); }); no.disabled = !!w.busy;
    var acts = el('div', 'ck-acts'); acts.append(go, no);
    if (picks) form.append(picks);
    form.append(ta, acts);
    if (w.error) form.append(el('div', 'ck-note ck-err', w.error));
    box.append(form); return box;
  }
  function folderNow() { return opt.folder(); }
  function send(c, round, w, folder) {
    var name=c.name;
    if (!folder || w.busy) return;
    var selected=selectionKey(name,round.id), said = waivedSaid(selected);
    w.busy = true; w.error = ''; draw(true);
    var only = Object.keys(w.only || {}).map(function (k) { return w.only[k]; });
    var reason = ((only.length ? '只放行这几处：' + only.join('；') + '。' : '') + (w.text || '').trim()).slice(0, 2000);
    var scope={seat:round.seat, job:round.job, files:c.files || round.files, state:c.state,
      problems:only.length ? only : c.problems.slice(), previous:c.waived_problems || [], content_id:c.content_id, check_version:c.check_version, why:c.why, round:round.id};
    Promise.resolve().then(function () { return api.waive(name, reason, folder, scope); }).then(function (r) {
      w.busy = false;
      // 核心回的那句以「已放行，」开头，页面不再拼一遍（只说一次「已放行」）；记下这个项目里这条放行过了，再进来也看得出
      if (r && r.status === 'noted') { w.open = false; granted[folder + '\n' + selected] = said; }
      else w.error = (r && r.why) || '放行失败，请再试一次。';
      draw(true);
    }, function (e) { w.busy = false; w.error = '放行失败：' + (root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, '')); draw(true); });
  }
  // 对话里这条检查已经有几次放行（放行时记下，对话里多出来以后页面就不再自己记）
  function waivedSaid(name) { var n = 0; (opt.items() || []).forEach(function (it) { if (it && it.type === 'msg' && it.kind === 'waive' && selectionKey(waiveName(it),it.waivedRound) === name) n++; }); return n; }
  // canWaive：只在这条检查最近一次没过的那一轮上摆放行（unsettled 的 latest）。后来又交过、这条又有了结果的早先几轮不摆：
  // 再放行也是给下一次交付用，容易以为放的是那一轮；后来这条过了的（换了一件活也算）已经不用管了
  // 只提醒、不拦交付的（核心标的 advisory）没有什么可放行的，不摆
  function checkTitle(c) {
    return Object.prototype.hasOwnProperty.call(NAMES, c.name) ? NAMES[c.name] : c.title || c.name;
  }
  function checkedFiles(paths) {
    if (!Array.isArray(paths)) return [];
    return [...new Set(paths.filter(p => typeof p === 'string' && p.trim() && p.length <= 400 &&
      !outside(p) && !/[:\x00-\x1f]/.test(p)))];
  }
  function roundInfo(round) {
    const info = el('div', 'ck-info');
    info.append(el('b', '', copy.roundLabel.replace('【轮次】', round.n)));
    if (round.job != null) info.append(el('span', 'ck-job', copy.taskTag.replace('【编号】', () => str(round.job, 120))));
    // 没记下查的是哪个文件：这一轮真有检查跑过才说（全没运行、全跳过时说这句没意义）
    if (!round.files.length && round.checks.some(c => c.state !== 'skipped' && c.state !== 'unconfirmed')) info.append(el('div', 'ck-unknown', copy.unknownVersion));
    for (const file of round.files) info.append(el('div', 'ck-file', copy.version.replace('【文件】', () => file)));
    for (const c of round.checks) {
      if (c.state !== 'skipped') continue;
      const why = c.why || (c.problems || []).join('\n');
      const line = (why ? copy.skipped : copy.unknownSkip).replace(/【(检查|原因)】/g, (_, k) => k === '检查' ? checkTitle(c) : why);
      info.append(el('div', 'ck-skip', line));
    }
    const bad = round.checks.filter(c => BAD[c.state]);
    if (bad.length) info.append(el('div', 'ck-issues', copy.issues + ' ' + bad.map(checkTitle).join('、')));
    const held = round.checks.filter(c => c.state === 'unconfirmed');
    if (held.length) {   // 原因只说一次，给一个直接去确认的按钮：打开检查页，滚到「同意运行」那一块
      const row = el('div', 'ck-held'); row.append(el('span', '', copy.held.replace('【条数】', () => String(held.length))));
      row.append(button('btn sm ck-held-go', copy.heldGo, function () { wantApprove = true; open(round.id); }));
      info.append(row);
    }
    return info;
  }

  function openCheck(c, round, canWaive, left) {
    var box = el('div', 'ck-open'), top = el('div', 'ck-top');
    top.append(el('b', '', checkTitle(c)), tag(c.state)); if (c.source) top.append(el('span', 'ck-src', SOURCE[c.source] || c.source));   // 来源叫「这个项目」「所有项目通用」
    var grid = el('div', 'ck-grid'), main = el('div', 'ck-main'), side = el('div', 'ck-side');
    if (c.rule) main.append(field('检查规则', c.rule));
    if (c.problems.length) main.append(field(c.state === 'broken' ? '出错原因' : '没通过原因', c.problems.join('\n')));
    if (c.why) main.append(field(c.state === 'waived' ? '放行理由' : '说明', c.why));
    // 「给成员的修改提示」是写给 AI 的（常是导出参数、编码器这类指令），不摆给用户看（普通用户不会去敲 ffmpeg 指令）
    var ev = evidence(c, side); if (ev) main.append(ev);
    if (BAD[c.state] && canWaive && !c.advisory) main.append(waiveBox(c, round, left));
    grid.append(main); if (side.children.length) { grid.append(side); grid.classList.add('two'); }
    box.append(top, grid); return box;
  }
  function closedCheck(c, round) {
    var d = el('details', 'ck-row'), s = el('summary', 'ck-sum');
    s.append(el('b', '', checkTitle(c)), tag(c.state), el('span', 'ck-v', brief(c)));
    d.append(s);
    d.addEventListener('toggle', function () { if (d.open && d.children.length === 1) d.append(openCheck(c, round, false, {})); });
    return d;
  }

  // ---- 交付时查哪些：软件自带的检查一键开关；用一句话写一条新检查 ----
  // 数据走桥接 creator.checksWorkshop(op, 载荷)：list、toggle、draft。桥接里没有这一项时整条不画，页面其余照旧。
  // 草拟只是在项目里写一份没启用的草稿，要不要用、怎么改由用户（或Viola）定；这里不替它启用。
  // 清单还没读到时先摆出来的：软件现在自带的全部检查，就是 checks_templates/ 里那几份（NAMES 按文件名排好的）；不再自带的不列
  var BUILTIN = Object.keys(NAMES);
  // 草稿怎么变成能用的检查：交给Viola写完（不叫用户自己改 .py、挪文件），写完以后用户在上面的确认栏点头才会运行。
  // 页面上不叫它「草稿」（旁边自带的「附带剪映草稿」字面相近，没看过软件的人分不清）：用户此刻要知道的是它还不会查，叫「还没生效」
  var DRAFT_TAG = '还没生效', DRAFT_TIP = '还没生效，交付时不会查。';
  var FINISH = '让Viola写完这条检查';   // 项目里的Viola叫别的名字时按真名字写（finishLabel）
  function finishLabel() { return '让' + violaName() + '写完这条检查'; }
  // 交给Viola的那段话：走说话框那条路，在对话里算你说的，所以用你的口气说；文件在哪是给 AI 看的，放在最后的括号里。
  // 对话里只显示 finishShown 那一句短话（核心 ask 的 --shown），AI 照样收到整段（原来整段带着 .creator 里的位置显示成你说的话）
  function finishShown(t) { return '请把交付检查里的草稿「' + t.title + '」写完，测好了告诉我。'; }
  function finishWords(t) {
    var stem = String(t.id || '').replace(/^drafts\//, '');
    return '我在交付检查里写了一条草稿「' + t.title + '」' + (t.rule ? '，规则是「' + t.rule + '」' : '') + '。请把它写完，自己测一遍，能用了告诉我，我在交付检查里同意以后它才会运行。' +
      '（草稿在 .creator/checks/drafts/' + stem + '.json，同名 .py 是检查程序；写好以后把这两个文件放进 .creator/checks/。）';
  }
  function finishDraft(t) {
    var folder = ws.folder; if (!folder || ws.busy['finish:' + t.id]) return;
    ws.busy['finish:' + t.id] = true; ws.error = ''; wsBump();
    var myEpoch = ws.epoch, text = finishWords(t), shown = finishShown(t);
    Promise.resolve().then(function () { return opt.send ? opt.send(text, shown) : api.ask(text, 'viola', folder, {shown: shown}); }).then(function (r) {
      if (ws.epoch !== myEpoch) return; delete ws.busy['finish:' + t.id];
      if (r && r.ok === false) ws.error = '没交给' + violaName() + '：' + plain(r.why || '');
      else if (!r || r.unconfirmed || ['pending','unconfirmed','crashed'].includes(r.status)) ws.error='还没确认收到，请先看对话。';
      else ws.note = {saved: '已交给' + violaName() + '写「' + t.title + '」。它写完会在对话里告诉你，到时在这里点「' + APPROVE + '」就能用。'};
      wsBump();
    }, function (e) { if (ws.epoch !== myEpoch) return; delete ws.busy['finish:' + t.id]; ws.error = '没交给' + violaName() + '：' + plain(e); wsBump(); });
  }
  var APPROVE = '同意运行';
  // 项目里没经你同意的检查文件（新加的、手改过的、被删掉的、随项目带来的）：核心给的是「项目/检查/…」「项目/checks/…」，这里先写成 .creator/ 起的位置，
  // 给人看时再换成检查的名字（unsureNames）
  function cleanUnsure(v) { return Array.isArray(v) ? v.map(function (k) { return typeof k==='string' ? k.replace(/^项目\//, '.creator/') : ''; }).filter(Boolean) : []; }
  // 草稿写在哪：只说项目里的相对位置（.creator/ 起），旧桥接回的是整条本机路径也只留 .creator/ 以后那一截
  function relPath(p) { var s = str(p, 400).replace(/\\/g, '/'), i = s.lastIndexOf('/.creator/'); return i >= 0 ? s.slice(i + 1) : /^[A-Za-z]:\/|^\//.test(s) ? s.slice(s.lastIndexOf('/') + 1) : s; }
  // composing：草拟框里输入法正在组字，这时不重画（重画会打断组字）；later：组字时攒下的一次重画，组完字补上
  // approvalVersion：用户眼前这份待确认清单的版本，确认时原样带回去，核对以后文件又变了核心就不批
  // wsSeq：整个页面一直往上数的序号，换项目也不归零。epoch：这一份工坊状态（换项目、切走再切回都换新的），旧状态发出去的请求回来一律不用；
  // listGen：最近一次发出或换上的清单的序号，比它早的清单回话不用，比它早发出的写操作回来也不再拿自己带回的清单盖掉或清空更新的
  var wsSeq = 0;
  function freshWs() { return {folder: null, templates: null, unsure: [], unsureCount: 0, approvalVersion: null, approving: false, loading: false, error: '', busy: {}, note: '', sentence: '', drafting: false, v: 0, epoch: ++wsSeq, listGen: 0, composing: false, later: false}; }
  // gen：带回这份清单的那个请求的序号；换上以后，比它早发出的清单和写操作回来都不再拿自己带回的清单盖它
  function takeList(r, gen) {
    ws.confirmList = null; ws.listGen = gen; ws.loading = false; ws.templates = cleanTemplates(r.templates);   // 换上了新清单：之前发出去还没回来的清单请求作废
    if (Array.isArray(r.unapproved)) { ws.unsure = cleanUnsure(r.unapproved); ws.unsureCount = Math.max(ws.unsure.length, typeof r.unapproved_count === 'number' ? r.unapproved_count : 0); }
    ws.approvalVersion = typeof r.approval_version === 'string' ? r.approval_version : null;
  }
  var ws = freshWs();
  function wsApi() { return api && typeof api.checksWorkshop === 'function' ? api : null; }
  function plain(e) { return root.CreatorChat ? root.CreatorChat.plainError(e) : String(e && e.message || e).replace(/^Error invoking remote method '[^']+': (Error: )?/, ''); }
  function cleanTemplates(v) {
    return Array.isArray(v) ? v.map(function (t) {
      if (!t || typeof t !== 'object') return null;
      var id = str(t.id, 120), title = str(t.title, 60) || id; if (!id || !title) return null;
      if (t.draft !== true) title = nameOf(title);   // 自带的照模板里的叫法写（核心给的已经是；只给了文件名的照 NAMES 换），草稿是用户自己起的名字
      return {id: id, title: title, rule: str(t.rule, 400), tell: str(t.tell, 400), target: str(t.target, 120), enabled: t.enabled === true, draft: t.draft === true};
    }).filter(Boolean).slice(0, 60) : [];
  }
  // 一句话变成草稿的名字：去掉头尾的空白和标点，最多取前 12 个字
  function titleOf(sentence) { return String(sentence || '').trim().replace(/^[\s，。、；：,.;:!！?？]+|[\s，。、；：,.;:!！?？]+$/g, '').slice(0, 12); }
  function wsBump() { ws.v++; draw(true); }
  // 重画时同一个项目只读一次；force：同一个项目再读一遍（「刷新清单」、再进检查页、确认没成），读的时候旧清单照旧画着不闪空
  function loadWorkshop(folder, force) {
    if (!wsApi() || !folder || (ws.folder === folder && !force)) return;
    if (ws.folder !== folder) ws = freshWs();
    ws.folder = folder; ws.loading = true; var myEpoch = ws.epoch, myGen = ++wsSeq; ws.listGen = myGen;
    if (force) wsBump();
    Promise.resolve().then(function () { return api.checksWorkshop('list', {folder: folder}); }).then(function (r) {
      if (ws.epoch !== myEpoch || ws.listGen !== myGen) return;
      ws.loading = false; if (r && r.ok === false) ws.error = '读不到检查清单：' + plain(r.why || ''); else takeList(r || {}, myGen);
      wsBump();
    }, function (e) { if (ws.epoch !== myEpoch || ws.listGen !== myGen) return; ws.loading = false; ws.error = '读不到检查清单：' + plain(e); wsBump(); });
  }
  // 逐项沿用内置开关。项目换过、清单变过或确认已失效时不继续写。
  async function enableBuiltins(state, off) {
    const active = () => ws === state && ws.folder === opt.folder();
    if (!active() || ws.bulk || ws.confirmList !== off || ws.loading || Object.keys(ws.busy).length) return;
    ws.bulk = true; ws.confirmList = null; ws.error = ''; ws.note = ''; wsBump();
    let failed = false;
    for (const t of off) {
      if (!active()) return;
      try {
        const r = await api.checksWorkshop('toggle', {folder: state.folder, templateId: t.id, enabled: true});
        if (!r || r.ok === false) failed = true;
        else if (active()) t.enabled = true;
      } catch { failed = true; }
    }
    if (!active()) return;
    ws.bulk = false;
    if (failed) ws.error = copy.bulkPartial;
    loadWorkshop(ws.folder, true);
    wsBump();
  }
  function toggleTemplate(t) {
    var folder = ws.folder; if (!wsApi() || !folder || ws.bulk || ws.busy[t.id]) return;
    ws.confirmList = null;
    ws.busy[t.id] = true; ws.error = ''; wsBump();
    var want = !t.enabled, myEpoch = ws.epoch, myGen = ++wsSeq;
    Promise.resolve().then(function () { return api.checksWorkshop('toggle', {folder: folder, templateId: t.id, enabled: want}); }).then(function (r) {
      if (ws.epoch !== myEpoch) return; delete ws.busy[t.id];
      var fresh = ws.listGen < myGen;   // 发出以后没有更新的清单：带回的清单才能用
      if (r && r.ok !== false && Array.isArray(r.templates)) { if (fresh) takeList(r, myGen); }
      else if (r && r.ok !== false && r.written === true) {
        // 开关已经存下了，只是清单没重读出来：照存下的样子改这一个，照实说清单没刷新，不说「没改成」
        if (fresh) (ws.templates || []).forEach(function (x) { if (x.id === t.id) x.enabled = want; });
        ws.note = {title: t.title, path: '', tip: '', saved: '「' + t.title + '」已' + (want ? '打开' : '关掉') + '并存下了，只是检查清单这次没刷新出来，过一会儿再进来看。'};
      } else { ws.error = '没改成，再试一次。' + plain((r && r.why) || ''); wsBump(); return; }
      wsBump();
      // 写成了，但写的工夫有人刷新过清单：那份可能是写之前读的，再安静地读一遍，眼前的清单最后总是写完以后的样子
      if (!fresh) quietRefresh(folder, myEpoch);
    }, function (e) { if (ws.epoch !== myEpoch) return; delete ws.busy[t.id]; ws.error = '没改成：' + plain(e); wsBump(); });
  }
  function draftRule() {
    var folder = ws.folder, sentence = ws.sentence.trim(); if (!wsApi() || !folder || ws.drafting) return;
    if (!sentence) { ws.error = '先写一句话，比如「成片不能有超过 2 秒的黑屏」。'; wsBump(); return; }
    var title = titleOf(sentence) || '新规则', sentAs = ws.sentence;   // 送出去的是框里这一版字；草拟回来时框里已经改了（接着写下一条）就不清
    var myEpoch = ws.epoch;
    ws.drafting = true; ws.error = ''; wsBump();
    Promise.resolve().then(function () { return api.checksWorkshop('draft', {folder: folder, title: title, rule: sentence}); }).then(function (r) {
      if (ws.epoch !== myEpoch) return; ws.drafting = false;
      if (!r || r.ok === false || !r.path) { ws.error = draftFailed((r && r.why) || '', true); wsBump(); return; }
      if (ws.sentence === sentAs) ws.sentence = '';
      ws.note = {title: str(r.title, 60) || title, path: relPath(r.path), tip: str(r.note, 400)};
      wsBump();
      quietRefresh(folder, myEpoch);   // 草稿多了一条：安静地再读一遍清单（读不到就算了，上面那句话已经说了草稿在哪）
    }, function (e) { if (ws.epoch !== myEpoch) return; ws.drafting = false; ws.error = draftFailed(e); wsBump(); });
  }
  // 没写成：同名草稿已经有了（核心不盖，免得丢掉里面改过的内容），说清楚怎么办，不叫人去选页面上没有的「替换」；别的照实说
  function draftFailed(e, soft) {
    var t = plain(e), m = /草稿「([^」]*)」已经有了/.exec(t);
    if (m) return '「' + m[1] + '」这条已经写过了，还没生效。换个说法再写，或者让' + violaName() + '改那一条。';
    return soft ? '没写成，再试一次。' + t : '没写成：' + t;
  }
  // 安静地再读一遍清单：不转圈、读不到不报错；读的工夫发出或换上了更新的清单，这份就不用。onDone：换上以后照新清单再做的事（比如重写提示）；
  // onFail：没读出来时收尾（比如把「正在同步」换成读不到的说法），同样只在这次还是最新的一次读时才做
  function quietRefresh(folder, myEpoch, onDone, onFail) {
    var readGen = ++wsSeq;
    var current = function () { return ws.epoch === myEpoch && ws.listGen < readGen; };
    Promise.resolve().then(function () { return api.checksWorkshop('list', {folder: folder}); }).then(function (l) {
      if (!current()) return;
      if (l && l.ok !== false && Array.isArray(l.templates)) { takeList(l, readGen); if (onDone) onDone(); wsBump(); } else if (onFail) { onFail(); wsBump(); }
    }, function () { if (current() && onFail) { onFail(); wsBump(); } });
  }
  // 一键确认：用户自己点，桥接以宿主身份交给核心（成员的程序批不了）；成了换上新清单，说清下次交付会跑
  function approveChecks(version) {
    var folder = ws.folder; if (!wsApi() || !folder || ws.approving || ws.loading || !version || version!==ws.approvalVersion || ws.unsureCount!==ws.unsure.length) return;
    ws.approving = true; ws.error = ''; wsBump();
    var myEpoch = ws.epoch, myGen = ++wsSeq;
    // 带上眼前这份清单的版本：核对以后文件又变了，核心不批，这里说清楚并马上重读清单，让用户看到变了以后的样子
    Promise.resolve().then(function () { return api.checksWorkshop('approve', {folder: folder, version: version}); }).then(function (r) {
      if (ws.epoch !== myEpoch) return; ws.approving = false;
      if (!r || r.ok === false) { ws.error = '没存下你的同意，再试一次。' + plain((r && r.why) || ''); loadWorkshop(folder, true); return; }
      var fresh = ws.listGen < myGen;   // 确认的工夫用户刷新过清单：刷新回来的才是眼前的样子，不拿这次确认的回话盖掉或清空
      // 照眼前（最新）的清单说确认以后的样子
      var told = function () { ws.note = {saved: ws.unsure.length ? '已同意，但又有检查改过了，请再看一遍。' : '已同意。这些检查下次交付时会照常运行。'}; };
      // 补读没成：不一直挂着「正在同步」；眼前那份确认之前读的待确认栏也收掉，确认按钮不再能发第二次请求
      var syncFail = function () { ws.unsure = []; ws.unsureCount = 0; ws.approvalVersion = null; ws.note = {saved: '已同意并存下了，只是检查清单这次没刷新出来，点「刷新清单」再看。'}; };
      if (r.written === true && r.refreshed === false) {   // 确认已经存下了，只是清单没重读出来：不说「没确认成」
        if (fresh) { ws.unsure = []; ws.unsureCount = 0; ws.approvalVersion = null; }
        ws.note = {saved: '已同意并存下了，只是检查清单这次没刷新出来，点「刷新清单」再看。'}; wsBump();
        if (!fresh) quietRefresh(folder, myEpoch, told, syncFail);   // 刷新过的那份可能是确认之前读的：再安静地读一遍
        return;
      }
      if (fresh && Array.isArray(r.templates)) takeList(r, myGen);
      if (fresh && !Array.isArray(r.unapproved)) { ws.unsure = []; ws.unsureCount = 0; }
      if (fresh) told(); else ws.note = {saved: '已同意，正在刷新检查清单…'};   // 眼前的清单可能是确认之前读的：不按它下结论
      wsBump();
      if (!fresh) quietRefresh(folder, myEpoch, told, syncFail);   // 确认的工夫有人刷新过清单：那份可能是确认之前读的，再安静地读一遍，读回来再说
    }, function (e) { if (ws.epoch !== myEpoch) return; ws.approving = false; ws.error = '没存下你的同意：' + plain(e); loadWorkshop(folder, true); });
  }
  // 等你同意的那几个文件换成检查的名字：一条检查常有 .json、.py 两个文件，只列一次；下划线开头的是几条检查共用的程序；删掉的照实说
  var GONE = '（已被删除）';
  function unsureNames(list) {
    var out = [], seen = {};
    list.forEach(function (k) {
      var gone = k.slice(-GONE.length) === GONE, s = gone ? k.slice(0, -GONE.length) : k, base = s.slice(s.lastIndexOf('/') + 1).replace(/\.[^.]*$/, '');
      var name = (s.indexOf('/') < 0 ? s : base.charAt(0) === '_' ? '几条检查共用的程序' : nameOf(base)) + (gone ? '（删掉了）' : '');   // 自带检查照开关上的叫法（NAMES）   // 没有斜杠的是核心的记号（比如项目里的链接），原样说
      if (name && !seen[name]) { seen[name] = 1; out.push(name); }
    });
    return out;
  }
  function approveBar() {
    var bar = el('div', 'ck-ws-approve'), names = unsureNames(ws.unsure); bar.setAttribute('role', 'status');
    bar.append(el('div', 'ck-ws-approve-h', '这几条检查是新加或改过的，你同意以后才会运行：'));
    var ul = el('ul', 'ck-ws-approve-list');
    names.slice(0, 8).forEach(function (k) { ul.append(el('li', null, k)); });
    bar.append(ul);
    // 超过 8 条：先摆前 8 条，其余收在一个能展开的地方，同意之前每一条都看得到；文件多到没列全的照实说
    if (names.length > 8 || ws.unsureCount > ws.unsure.length) {
      var more = el('details', 'ck-ws-approve-more'), rest = el('ul', 'ck-ws-approve-list');
      more.append(el('summary', 'ck-ws-approve-sum', names.length > 8 ? '还有 ' + (names.length - 8) + ' 条，展开看全部' : '还有一些，展开看'));
      names.slice(8).forEach(function (k) { rest.append(el('li', null, k)); });
      if (ws.unsureCount > ws.unsure.length) rest.append(el('li', null, '另有 ' + (ws.unsureCount - ws.unsure.length) + ' 个检查文件太多没列出来。'));
      more.append(rest); bar.append(more);
    }
    var paths=el('details','ck-ws-paths'), version=ws.approvalVersion, state=ws;
    paths.append(el('summary',null,'查看文件路径'),el('pre','ck-text',ws.unsure.join('\n')));
    bar.append(paths);
    var go = button('btn sm ck-ws-approve-go', ws.approving ? '正在保存…' : APPROVE, function(){if(ws===state)approveChecks(version);});
    go.disabled = ws.approving || ws.loading || !version || ws.unsureCount!==ws.unsure.length;
    bar.append(go);
    return bar;
  }
  function workshopBar() {
    var sec = el('section', 'ck-ws'); sec.setAttribute('aria-label', '交付时查哪些');
    var hd = el('div', 'ck-ws-hd'); hd.append(el('h3', 'ck-ws-h', '交付时查哪些'), el('span', 'ck-ws-sub', '打开的下次交付时会查'));
    // 同一个项目里检查文件可能在别处改了：随时能再读一遍清单；再进这一页时也悄悄重读，读的时候按钮上照实说
    var again = button('btn sm ck-ws-refresh', ws.loading && ws.templates ? '正在刷新…' : '刷新清单', function () { ws.error = ''; ws.note = ''; loadWorkshop(ws.folder, true); });
    again.disabled = ws.loading || !!ws.bulk || !ws.folder; hd.append(again);
    const state = ws, off = (ws.templates || []).filter(t => t.id && !t.enabled && !t.draft);
    if (off.length || ws.bulk) {
      const go = button('btn sm ck-all', copy.allOn, () => { if (ws === state) { ws.confirmList = off; wsBump(); } });
      go.disabled = ws.loading || !!ws.bulk || !!ws.confirmList || Object.keys(ws.busy).length > 0;
      hd.append(go);
    }
    if (ws.confirmList) {
      const pending = ws.confirmList, ask = el('div', 'ck-bulk');
      ask.append(el('span', '', copy.allOnHint), el('span', '', pending.map(t => t.title).join('、')),
        button('btn sm accent ck-all-confirm', copy.confirm, () => enableBuiltins(state, pending)),
        button('btn sm', copy.cancel, () => { ws.confirmList = null; wsBump(); }));
      hd.append(ask);
    }
    var list = el('div', 'ck-ws-list'); list.setAttribute('role', 'group'); list.setAttribute('aria-label', '内置检查');
    var items = ws.templates && ws.templates.length ? ws.templates : BUILTIN.map(function (name) { return {id: '', title: nameOf(name), rule: '', tell: '', target: '', enabled: false, draft: false}; });
    items.forEach(function (t) {
      var chip = el('div', 'ck-ws-chip' + (t.enabled ? ' on' : '') + (t.draft ? ' draft' : ''));
      // 悬停只留一句规则：查哪些文件（通配符）、没过时给成员的提示（写给 AI 的做法）不给人看
      chip.dataset.id = t.id; chip.title = t.rule || '';
      // 草稿没有开关（只有自带模板能开关）：放一个「还没生效」标记和一个按钮，点了交给Viola写完；写完以后在上面的确认栏点头才运行
      if (t.draft) {
        var tag = el('span', 'ck-ws-tag ck-ws-draft-tag', DRAFT_TAG); tag.setAttribute('aria-label', t.title + '：' + DRAFT_TIP);
        var fin = button('btn sm ck-ws-finish', ws.busy['finish:' + t.id] ? '正在交给' + violaName() + '…' : finishLabel(), function () { finishDraft(t); });
        fin.disabled = !!ws.busy['finish:' + t.id] || !ws.folder; fin.setAttribute('aria-label', finishLabel() + '：' + t.title);
        chip.append(el('span', 'ck-ws-name', t.title), tag, fin); list.append(chip); return;
      }
      var sw = el('button', 'ck-sw');
      sw.type = 'button'; sw.setAttribute('role', 'switch'); sw.setAttribute('aria-checked', String(t.enabled)); sw.setAttribute('aria-label', t.title + (t.enabled ? '，已开启' : '，已关闭'));
      // 再进检查页时清单在悄悄重读：开关照样能按（读回来的旧清单不会盖掉开关的结果，见 toggleTemplate 的 listGen），不灰着不说话
      sw.disabled = !t.id || !!ws.busy[t.id] || !!ws.bulk; sw.onclick = function () { toggleTemplate(t); };
      sw.append(el('span', 'ck-sw-knob'));
      // 点名字、点整格都能开关（原来只有点开关本体才算，点了名字以为开了）；开关本体照旧自己处理
      chip.onclick = function (ev) { if (ev.target.closest && ev.target.closest('.ck-sw')) return; if (!sw.disabled) toggleTemplate(t); };
      chip.append(el('span', 'ck-ws-name', t.title), sw); list.append(chip);
    });
    var form = el('form', 'ck-ws-draft'), input = el('input', 'ck-ws-input');
    input.type = 'text'; input.maxLength = 300; input.autocomplete = 'off'; input.value = ws.sentence; input.placeholder = '用一句话写一条新检查，比如：成片不能有超过 2 秒的黑屏';
    input.setAttribute('aria-label', '用一句话写一条新检查'); input.oninput = function () { ws.sentence = input.value; };
    input.addEventListener('compositionstart', function () { ws.composing = true; });
    input.addEventListener('compositionend', function () { ws.composing = false; ws.sentence = input.value; if (ws.later) { ws.later = false; draw(true); } });
    input.addEventListener('blur', function () { if (ws.composing) { ws.composing = false; if (ws.later) { ws.later = false; draw(true); } } });
    var go = el('button', 'btn sm', ws.drafting ? '正在写…' : '写成检查'); go.type = 'submit'; go.disabled = ws.drafting || !ws.folder;
    form.onsubmit = function (e) { if (e && e.preventDefault) e.preventDefault(); draftRule(); };
    form.append(input, go);
    sec.append(hd);
    if (ws.unsure.length) sec.append(approveBar());   // 模板区旁、最上面：要用户点头的事先说
    sec.append(list);
    const rules = items.filter(t => !t.draft && t.rule);
    if (rules.length) {
      const details = el('details', 'ck-standards');
      details.append(el('summary', '', copy.ruleTitle));
      details.ontoggle = function () {
        if (!details.open || details.children.length > 1) return;
        for (const t of rules) details.append(field(t.title, t.rule));
      };
      sec.append(details);
    }
    sec.append(form);
    if (ws.loading && !ws.templates) sec.append(el('div', 'ck-note', '正在读检查清单…'));
    if (ws.note) {
      // 写成了、还没生效的那句是黄底（还要你点一下），不是绿底：绿底容易被当成已经好了
      var n = el('div', 'ck-ws-note' + (ws.note.saved ? '' : ' todo')); n.setAttribute('role', 'status');
      if (ws.note.saved) n.append(el('span', null, ws.note.saved));
      // 桥接回的那句（「这条还是草稿。」）不照搬：页面上不说草稿，下一步是点那个按钮
      else n.append(el('span', null, '已记下「' + ws.note.title + '」。它还没生效，点「' + finishLabel() + '」交给' + violaName() + '。'));
      sec.append(n);
    }
    if (ws.error) {
      var bad = el('div', 'ck-note ck-err'); bad.setAttribute('role', 'alert'); bad.append(el('span', null, ws.error));
      if (!ws.templates && !ws.loading) bad.append(button('btn sm', '重新读取', function () { var f = ws.folder; ws.folder = null; loadWorkshop(f); }));
      sec.append(bad);
    }
    return sec;
  }

  function recheckBar(films, folder, round) {
    const bar = el('div', 'ck-recheck');
    if (!films.length) { bar.append(el('span', '', copy.noFilm)); return bar; }
    const choose = el('select', 'ck-choose');
    choose.setAttribute('aria-label', copy.checkSelect);
    // 记录和成片必须一一对应。只有还没有任何记录时，才以最近交付的成片为默认值。
    const match = round ? (round.files.length === 1 && films.includes(round.files[0]) ? round.files[0] : '') : films[0];
    const scope = JSON.stringify([folder, round?.id, round?.files]);
    const manual = ws.filmScope === scope && films.includes(ws.selectedFilm);
    if (!match) {
      const empty = el('option', '', copy.chooseFilm);
      empty.value = ''; empty.disabled = true;
      choose.append(empty);
    }
    for (const path of films) {
      const item = el('option', '', path);
      item.value = path;
      choose.append(item);
    }
    choose.value = manual ? ws.selectedFilm : match;
    const fill = button('btn sm ck-fill', copy.checkAction, () => {
      if (opt.folder() !== folder || opt.heldDraft?.() || !opt.films().includes(choose.value)) return;
      opt.fill(copy.checkPrompt.replace('【文件】', () => choose.value));
    });
    const held = opt.heldDraft?.();
    const hint = el('small');
    function syncChoice() {
      fill.disabled = !!held || !choose.value;
      hint.textContent = held ? copy.requestHeld : choose.value ? copy.checkHint : copy.unmatchedFilm;
    }
    choose.onchange = () => { ws.filmScope = scope; ws.selectedFilm = choose.value; syncChoice(); };
    syncChoice();
    bar.append(el('span', '', copy.checkSelect), choose, fill, hint);
    return bar;
  }

  function attach(o) { host = o.host; api = o.api; opt = o; granted = {}; }   // 重新挂一页：上一页自己记的放行不带过来
  // 打开检查页：id 是对话里那一行指着的那一轮，不给就是最新的
  function open(id) {
    picked = id || null; ws.filmScope = null; waives = {}; key = ''; opt.show();
    if (wsApi() && ws.folder && ws.folder === opt.folder()) loadWorkshop(ws.folder, true);   // 再进同一个项目的检查页：悄悄重读一次清单
    draw(true);
  }
  function forget() { picked = null; waives = {}; key = ''; ws = freshWs(); }
  function draw(force) {
    if (!host) return;
    var items = opt.items(), list = rounds(items), note = changed(items);
    var cur = list.filter(function (r) { return r.id === picked; })[0] || list[0] || null;
    var folder = opt.folder(); if (wsApi()) loadWorkshop(folder);
    var waived = waivedLeft(items, folder);
    const films = opt.films ? opt.films() : [];
    var k = JSON.stringify([folder, films, list.map(function (r) { return [r.id, r.pushed, r.files]; }), cur && cur.id, note, opt.names && opt.names(), wsApi() ? ws.v : 0, waived]);
    if (!force && k === key) return;
    // 输入法正在草拟框里组字：先不重画（重建输入框会打断组字），组完字再补一次
    var ti0 = host.querySelector('.ck-ws-input');
    if (ws.composing && ti0 && document.activeElement === ti0) { ws.later = true; return; }
    key = k;
    var page = el('div', 'ck-page'), hd = el('div', 'ck-hd');
    var back = button('btn sm ck-back', '回到对话', function () { opt.back(); }); back.setAttribute('aria-label', '回到对话');
    hd.append(back, el('h2', '', '交付检查'));   // 标题旁不放条数
    page.append(hd);
    if (note) page.append(el('div', 'ck-warn', note));
    if (wsApi() && folder) page.append(workshopBar());
    if (opt.fill && folder) page.append(recheckBar(films, folder, cur));
    // 正在打的那句话别被重画冲掉：焦点在草拟框里，画完还放回去
    // 光标和选区照原样放回去（在中间改字时不跳到末尾）
    var typing = document.activeElement && document.activeElement.classList && document.activeElement.classList.contains('ck-ws-input');
    var selA = typing ? document.activeElement.selectionStart : null, selB = typing ? document.activeElement.selectionEnd : null;
    var keepTyping = function () { if (!typing) return; var ti = host.querySelector('.ck-ws-input'); if (ti) { ti.focus(); var n = ti.value.length;
      ti.selectionStart = typeof selA === 'number' ? Math.min(selA, n) : n; ti.selectionEnd = typeof selB === 'number' ? Math.min(selB, n) : n; } };
    if (!cur) { page.append(el('div', 'ck-empty', copy.noChecks)); host.replaceChildren(page); keepTyping(); return; }
    var body = el('div', 'ck-body'), left = el('nav', 'ck-card ck-rounds'), right = el('div', 'ck-card ck-list');
    left.setAttribute('aria-label', copy.checkList); left.append(el('div', 'ck-h', copy.checkList));
    list.forEach(function (r) {
      var b = button('ck-round' + (r === cur ? ' sel' : ''), '', function () { picked = r.id; ws.filmScope = null; waives = {}; draw(true); });
      if (r === cur) b.setAttribute('aria-current', 'true');
      b.append(el('span', '', copy.roundWho.replace(/【(轮次|成员)】/g, (_, k) => k === '轮次' ? r.n : r.name || '成员')), el('small', '', (r.time ? r.time + ' · ' : '') + roundSummary(r.checks)));
      if (r.files.length) b.append(el('small', 'ck-round-file', r.files.join('、')));
      left.append(b);
    });
    var checks = cur.checks.slice().sort(function (a, b) { return (a.state in ORDER ? ORDER[a.state] : 9) - (b.state in ORDER ? ORDER[b.state] : 9); });
    right.append(roundInfo(cur));
    var open = unsettled(items).latest;
    checks.forEach(function (c) { right.append(BAD[c.state] ? openCheck(c, cur, open[deliveryKey(cur,c)] === cur.id, waived) : closedCheck(c, cur)); });
    body.append(left, right); page.append(body);
    // 正在写的理由别被重画冲掉：焦点在哪个框，画完还放回去
    // 几条检查同时开着放行框时，放回原来那一条的框（原来一律放回第一个框，接着打的字进了别的检查的理由）；光标和选区照原样，不跳到末尾
    var fa = document.activeElement, focused = fa && fa.classList && fa.classList.contains('ck-why') ? {name: fa.dataset && fa.dataset.check, s: fa.selectionStart, e: fa.selectionEnd} : null;
    host.replaceChildren(page);
    if (focused) {
      var ta = Array.prototype.filter.call(host.querySelectorAll('.ck-why'), function (x) { return x.dataset.check === focused.name; })[0];
      if (ta) { var n = ta.value.length; ta.focus(); ta.selectionStart = typeof focused.s === 'number' ? Math.min(focused.s, n) : n; ta.selectionEnd = typeof focused.e === 'number' ? Math.min(focused.e, n) : n; }
    }
    keepTyping();
    if (wantApprove) {
      var bar = host.querySelector('.ck-ws-approve');
      if (bar) { wantApprove = false; if (bar.scrollIntoView) bar.scrollIntoView({block: 'center'}); var go = bar.querySelector('.ck-ws-approve-go'); if (go && go.focus) go.focus(); }
      else if (!wsApi() || ws.folder && !ws.loading) wantApprove = false;   // 读完了也没有要确认的（别处已经同意过）：不再惦记
    }
  }
  // 项目页上面的「检查」：跑过检查才出现；桥接带检查模板工坊时一直出现（新项目也能进去开关模板）；还有没解决、你也没放行的没通过就带红点（alarm）
  function entry(btn, items) {
    var list = rounds(items), dot = btn.querySelector('.ck-dot'), u = unsettled(items), left = Object.keys(u.latest), on = left.length > 0;
    btn.classList.toggle('hidden', !list.length && !wsApi());
    if (dot) dot.classList.toggle('hidden', !on);
    // 没解决的都放行过了：要的是再交一次，不是再去看原因
    var waiting = on && left.every(function (name) { return u.waived[name]; });
    // 按钮上直接写这一轮的结果（审片员交出结论以后，不用猜去哪看结论）：没解决的几条、要再交一次、或者最近一轮怎么样
    var sum = btn.querySelector('.ck-sum');
    if (!sum && btn.ownerDocument && typeof btn.insertBefore === 'function') { sum = btn.ownerDocument.createElement('span'); sum.className = 'ck-sum'; var d0 = btn.querySelector('.ck-dot'); if (d0) btn.insertBefore(sum, d0); else if (typeof btn.appendChild === 'function') btn.appendChild(sum); else if (typeof btn.append === 'function') btn.append(sum); else sum = null; }
    if (sum) { var said = !list.length ? '' : waiting ? '要再交一次' : on ? left.length + ' 条没过' : roundSummary(list[0].checks); sum.textContent = said ? '· ' + said : ''; sum.classList.toggle('hidden', !said); }
    btn.title = waiting ? '已放行，还要再交一次才算过。' + violaName() + '要是已经停下了，在对话里让它再交一次。' : on ? '有检查没通过，点开看原因' : '每次交付时软件对成片做的检查，点开看每一条的结果';
    if (said) btn.title = said + '\n' + btn.title;
  }

  root.CheckUI = {roundInfo, checkedFiles, attach: attach, open: open, forget: forget, draw: draw, entry: entry, rounds: rounds, alarm: alarm, changed: changed, counts: counts, line: line, roundSummary: roundSummary,
    clean: cleanAll, label: label, outside: outside, mediaUrl: mediaUrl, STATE: STATE,
    BUILTIN: BUILTIN, NAMES: NAMES, nameOf: nameOf, titleOf: titleOf, cleanTemplates: cleanTemplates, finishWords: finishWords, finishShown: finishShown, FINISH: FINISH,
    workshop: function () { return {folder: ws.folder, loading: ws.loading, templates: ws.templates ? ws.templates.slice() : null, error: ws.error, note: ws.note || null, sentence: ws.sentence}; }};
  if (typeof module !== 'undefined') module.exports = root.CheckUI;
})(typeof window === 'undefined' ? globalThis : window);
