(function (window) {
  'use strict';

  const settings = window.CreatorSettings;
  const ui = settings.ui;
  const call = (op, payload) => window.creator.routes(op, payload);
  const button = (text, handler) => {
    const node = ui.button('btn sm', text, handler);
    node.type = 'button';
    return node;
  };
  const label = (text, control) => {
    const node = ui.el('label', 'routes-field');
    node.append(ui.el('span', '', text), control);
    return node;
  };
  const input = (type, value = '') => {
    const node = ui.el('input', 'routes-input');
    node.type = type;
    node.value = value;
    return node;
  };
  const keyInput = () => {
    const node = input('password');
    node.placeholder = '粘贴 API Key';
    node.autocomplete = 'new-password';
    node.spellcheck = false;
    node.maxLength = 2560;
    return node;
  };
  const notice = () => {
    const node = ui.el('p', 'routes-note');
    node.setAttribute('role', 'status');
    return node;
  };
  const details = (title, body) => {
    const node = ui.el('details', 'routes-details');
    node.append(ui.el('summary', '', title), body);
    return node;
  };
  function options(select, entries, current) {
    select.replaceChildren(...entries.map(([value, title]) => {
      const node = ui.el('option', '', title);
      node.value = value;
      return node;
    }));
    select.value = current;
  }
  // 后台给的原因是固定的中文（routes_store.py），照着说；不像人话的（英文、程序报错）换一句普通话，不摆原文
  const PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?:^|[^A-Za-z])[A-Za-z]:[\\/]|\\|\/(?:Users|home|tmp|var|private)\//;
  const reason = ui.reason || (error => {
    const said = String(error && error.message || error || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0].trim();
    return said && /[\u4e00-\u9fff]/.test(said) && !PROGRAM.test(said) ? said : '';
  });
  // 「订阅接入」这一家在这台电脑上用不了时的原因（team-ui.js 的 connections，和「AI 服务」里那一行同一份）；能用、看不出、读不出来都回空
  async function routeBlocked() {
    try {
      const T = window.TeamUI && window.TeamUI.Settings;
      const c = T && T.connections ? await T.connections() : null;
      const b = ((c && c.bases) || []).find(x => x.name === 'claude_route');
      return b && b.state === 'out' ? String(b.why || '') : '';
    } catch { return ''; }
  }
  // 填到一半的表（添加订阅、编辑某一条、换某一条的 API Key）：切到别的栏目、别的页再回来，设置页整栏重画，原来填的字跟着没了。
  // 这里只在内存里记着，重画时原样放回去；存好了才清掉，不写进任何文件。键是 add、edit:<编号>、key:<编号>
  const drafts = new Map();
  // 存不下时说出原因，onFail 让调用的地方把刚粘贴的 API Key 放回框里，不用再粘一遍
  async function saveAction(container, status, work, onSuccess, onFail) {
    if (container.inert) return;
    container.inert = true;
    status.textContent = '正在保存…';
    try {
      await work();
      await onSuccess();
    } catch (error) {
      const why = reason(error);
      status.textContent = why ? '没存下来：' + why : '没存下来，再试一次。';
      if (onFail) onFail();
    } finally {
      container.inert = false;
    }
  }
  function editForm(presets, row) {
    const form = ui.el('div', 'routes-form');
    const preset = ui.el('select', 'routes-input');
    // 服务商按怎么收费分两组：买的套餐（列表里「Coding Plan」「Token Plan」这类名字是各家给套餐起的名字）和按用量付费的 API（只摆名字，看不出是什么）
    const groups = [['套餐（按月或按年买的）', presets.filter(p => p.billing !== 'metered')], ['按用量付费', presets.filter(p => p.billing === 'metered')]];
    preset.replaceChildren(...[['', '选一家服务商']].map(([value, title]) => Object.assign(ui.el('option', '', title), {value})),
      ...groups.filter(([, list]) => list.length).map(([title, list]) => { const g = ui.el('optgroup', ''); g.label = title; g.append(...list.map(p => Object.assign(ui.el('option', '', p.title), {value: p.id}))); return g; }),
      ...(row?.preset_id === 'custom' || !window.CreatorCustomRoute ? [Object.assign(ui.el('option', '', '自定义订阅'), {value: 'custom'})] : []));   // 新加自定义订阅走下面那一套入口
    preset.value = row?.preset_id || '';
    const name = input('text', row?.name);
    name.maxLength = 80;
    const address = input('url', row?.base_url);
    const model = input('text', row?.model);
    model.maxLength = 128;
    const listed = ui.el('select', 'routes-input');
    // 自定义订阅讲哪一种接口：OpenAI 兼容（默认）或 Anthropic 兼容，后台照它挑程序
    const protocol = ui.el('select', 'routes-input');
    protocol.replaceChildren(Object.assign(ui.el('option', '', ROUTE_WORDS.protocolOpenai), { value: 'openai-chat' }),
      Object.assign(ui.el('option', '', ROUTE_WORDS.protocolAnthropic), { value: 'anthropic' }),
      Object.assign(ui.el('option', '', ROUTE_WORDS.protocolResponses), { value: 'openai-responses' }));   // 只认 /v1/responses 的中转站
    protocol.value = ['anthropic', 'openai-responses'].includes(row?.protocol) ? row.protocol : 'openai-chat';
    const protocolRow = label(ROUTE_WORDS.protocolLabel, protocol), protocolHint = ui.el('p', 'routes-note', ROUTE_WORDS.protocolHint);
    const key = keyInput();
    // 按量收费的要用户明确同意才能启用：没同意之前按钮写「保存，先不启用」，编辑已存的那条时「启用订阅」也灰着、不勾（新加的一条不摆这一项）；
    // 同意了照 wantEnabled 放回去（新加的默认就是要用）。
    // 这样按钮上的字就说清了先做哪一步、按下去会怎样
    let wantEnabled = row ? row.enabled : true;
    const enabled = input('checkbox');
    enabled.checked = wantEnabled;
    const approval = input('checkbox');
    approval.checked = row?.metered_approved || false;
    const help = notice();
    const status = notice();
    const keyPage = button('打开 API Key 页面', async () => {
      try { await call('key-page', { id: preset.value }); }
      catch { status.textContent = '打不开 API Key 页面。'; }
    });
    const more = ui.el('div', 'routes-form');
    const metered = label('同意按量扣费', approval);
    const save = button(row ? '保存设置' : '保存并启用', () => {
      const current = presets.find(item => item.id === preset.value);
      if (!preset.value || !name.value.trim() || !model.value.trim() || (!row && !key.value.trim()) ||
          (preset.value === 'custom' && !address.value.trim())) {
        status.textContent = '把服务商、模型和 API Key 填完再保存。';
        return;
      }
      if (address.value && !address.checkValidity()) {
        status.textContent = '服务地址格式不对，要以 https:// 开头。';
        return;
      }
      if (enabled.checked && !metered.hidden && !approval.checked) {
        status.textContent = '勾选「同意按量扣费」后才能启用。';
        return;
      }
      const payload = {
        data: {
          name: name.value, preset_id: preset.value, harness: current?.channels[0]?.harness || 'claude_route',
          base_url: address.value, model: model.value, enabled: enabled.checked,
          ...(preset.value === 'custom' ? { protocol: protocol.value } : {}),
        },
        approve_metered: approval.checked,
      };
      let typed = '';
      if (row) payload.id = row.id;
      else {
        typed = key.value;
        payload.key = typed;
        key.value = '';
      }
      return saveAction(form, status, async () => {
        try {
          await call('validate', { data: payload.data });
          const saved = await call('save', payload);
          if (payload.data.enabled && needs(saved)) startInstall(needs(saved));   // 要的程序这台电脑上没有：直接替用户装，不用用户知道装的是什么
        } finally {
          delete payload.key;
        }
      }, () => { drafts.delete(draftKey); return settings.draw(); }, () => { if (typed && !key.value) key.value = typed; typed = ''; remember(); });
    });
    function showBilling() {
      const selected = presets.find(p => p.id === preset.value);
      const custom = address.value.trim() && address.value.trim().replace(/\/+$/, '') !==
        (selected?.channels[0]?.base_url || '').replace(/\/+$/, '');
      metered.hidden = !(custom || preset.value === 'custom' || selected?.billing === 'metered');
      const blocked = !metered.hidden && !approval.checked;
      enabled.disabled = blocked;
      enabled.checked = blocked ? false : wantEnabled;
      if (!row) save.textContent = enabled.checked ? '保存并启用' : '保存，先不启用';
      help.hidden = metered.hidden;
      help.textContent = (custom || preset.value === 'custom' ? '消息和 API Key 会发往这个地址，按对方规则计费。' : '每次调用都会从你的账户余额扣费，不走套餐。') +
        (blocked ? '勾选「同意按量扣费」后才能启用。' : '');
    }
    function update(reset) {
      const selected = presets.find(p => p.id === preset.value);
      if (reset) {
        name.value = selected?.title || (preset.value === 'custom' ? '自定义订阅' : '');
        model.value = selected?.models[0]?.id || '';
        address.value = '';
        approval.checked = false;
        key.value = '';
      }
      address.placeholder = selected?.channels[0]?.base_url || ROUTE_WORDS.addressPlaceholder;
      keyPage.hidden = !selected;

      options(listed, [...(selected?.models || []).map(m => [m.id, m.id]), ['', '自己填写']], model.value);
      if (listed.selectedIndex < 0) listed.value = '';
      listed.hidden = !selected;
      selectedModel.hidden = !selected;
      // 还没选服务商时只摆「服务商」这一项：API Key、更多选项、保存都要先知道是哪一家才说得清
      keyRow.hidden = keyNote.hidden = advanced.hidden = save.hidden = !preset.value;
      keyNote.textContent = 'API Key 是服务商给你的一串密钥，' + (selected ? '点「打开 API Key 页面」去它的网站复制过来。' : '在它的网站上复制过来。') + '软件把它加密存在这台电脑上，不写进项目文件夹。';
      needsClaude.hidden = !(needsClaude.wanted && preset.value);
      codebuddyNote.hidden = preset.value !== 'codebuddy';
      protocolRow.hidden = protocolHint.hidden = preset.value !== 'custom';
      showBilling();
    }
    const selectedModel = label('用哪个模型', listed);   // 原来叫「可选模型」，容易读成可以不选
    preset.onchange = () => update(true);
    listed.onchange = () => {
      model.value = listed.value;
      if (!listed.value) advanced.open = true;
    };
    address.oninput = () => { approval.checked = false; showBilling(); };
    approval.onchange = showBilling;
    enabled.onchange = () => { if (!enabled.disabled) wantEnabled = enabled.checked; showBilling(); };
    model.oninput = () => { listed.value = model.value; };
    more.append(label('订阅名称', name), label('服务地址', address), label('模型名称', model), protocolRow, protocolHint);
    const advanced = details('更多选项', more);
    advanced.open = preset.value === 'custom';
    const updatePreset = preset.onchange;
    preset.onchange = () => { updatePreset(); advanced.open = preset.value === 'custom'; };
    // 这类订阅借 Claude Code 跑：只在这台电脑上用不了它时说（「AI 服务」里「订阅接入」那一家读出来是用不了，原因照核心说的写），
    // 能用、还没读出来都不说。没选服务商就先写「要先装好 Claude Code，这条订阅借它运行」，读着像只能接 Claude
    const needsClaude = ui.el('p', 'routes-note', '');
    needsClaude.hidden = true;
    const codebuddyNote = ui.el('p', 'routes-note', '腾讯云 Coding Plan 套餐规则不支持自动调用，用小薇时建议改用按量付费的 Key。');
    codebuddyNote.hidden = true;
    // 后台自己挑讲得通这家接口的程序、没有就替用户装，原来那句「接好的订阅都要靠 Claude Code」不再对，不摆了
    // 新加的一条不摆「启用订阅」：保存就是要用，按钮上写着「保存并启用」；按用量付费的没同意扣费时按钮写「保存，先不启用」。编辑已有的那条照旧能关掉。
    // 「启用订阅」只在编辑已有的那一条时摆出来
    const enabledRow = label('启用订阅', enabled);
    enabledRow.hidden = !row;
    // API Key 是什么写在框下面，和去哪拿、存在哪一起说
    const keyRow = label('API Key', key);
    const keyNote = ui.el('p', 'routes-note', '');
    form.append(label('服务商', preset), needsClaude, codebuddyNote, selectedModel);
    if (!row) form.append(keyRow, keyNote, keyPage);
    form.append(advanced, help, metered, enabledRow, save, status);
    const draftKey = row ? 'edit:' + row.id : 'add', was = drafts.get(draftKey);
    function remember() {
      drafts.set(draftKey, { preset: preset.value, name: name.value, address: address.value, model: model.value, key: key.value,
        enabled: wantEnabled, approval: approval.checked, more: advanced.open });
    }
    if (was) {
      preset.value = was.preset; name.value = was.name; address.value = was.address; model.value = was.model; key.value = was.key;
      wantEnabled = was.enabled; approval.checked = was.approval; advanced.open = was.more || preset.value === 'custom';
    }
    form.oninput = remember;   // 框里打的字、勾选、换服务商都冒泡到这里（form 是一个 div，没有别的 oninput、onchange）
    form.onchange = remember;
    update(false);
    form.unsaved = !!was;   // 编辑那一条有没存的改动：外面把「编辑订阅」展开着
    return form;
  }

  function confirmAction(container, text, approve, cancel, work) {
    const node = ui.el('div', 'routes-form');
    const status = notice();
    node.append(ui.el('p', '', text), button(approve, () => saveAction(node, status, work, () => settings.draw())),
      button(cancel, () => node.remove()), status);
    container.replaceChildren(node);
  }

  function savedRow(presets, row) {
    const controls = ui.el('div', 'routes-form');
    const key = keyInput();
    key.placeholder = row.has_key ? '已存，填新的 API Key 会换掉旧的' : '粘贴 API Key';
    const keyForm = ui.el('div', 'routes-form');
    const status = notice();
    const confirmation = ui.el('div', '');
    const keyDraft = 'key:' + row.id;
    if (drafts.has(keyDraft)) key.value = drafts.get(keyDraft);
    key.oninput = () => { if (key.value) drafts.set(keyDraft, key.value); else drafts.delete(keyDraft); };
    keyForm.append(label('API Key', key), button('保存 API Key', () => {
      if (!key.value.trim()) {
        status.textContent = '先粘贴 API Key。';
        return;
      }
      let typed = key.value;
      const payload = { id: row.id, endpoint: row.endpoint, key: typed };
      key.value = '';
      return saveAction(keyForm, status, async () => {
        try { await call('set-key', payload); } finally { delete payload.key; }
      }, () => { drafts.delete(keyDraft); return settings.draw(); }, () => { if (typed && !key.value) key.value = typed; typed = ''; });
    }), status);
    if (row.has_key || row.needs_rebind) keyForm.append(button('清除 API Key', () => confirmAction(confirmation,
      '清除后这条订阅会停用，要重新填 API Key 才能用。', '清除 API Key', '取消', () => call('clear-key', { id: row.id }))));
    const keyBox = details(row.has_key ? '换 API Key' : '保存 API Key', keyForm), edit = editForm(presets, row), editBox = details('编辑订阅', edit);
    keyBox.open = drafts.has(keyDraft); editBox.open = edit.unsaved;   // 有没存的字：回来时还展开着
    // 原来存了 Key 就写「已启用」，其实这条订阅要的程序这台电脑上没有，根本用不上。现在照后端给的 usable、why、fix 说：能用就说能用，
    // 用不上就在这一行直接说差什么，按钮就是解决的那一步（装程序、重填 Key、再试一次），排在这一行按钮的最前面；后端没给（老版本）时只说已存好、还没确认能不能用
    const state = routeState(row), program = needs(row);
    let description = state.text;
    if (program && !row.needs_rebind) {
      description = ui.el('div', 'set-desc', state.text);
      const action = ui.el('span', '');
      controls.append(action);
      description.updateInstall = fresh => {
        if (Array.isArray(fresh)) {   // 装完重读的清单：这一行还差什么、怎么解决，以后台说的为准
          const now = fresh.find(item => item && item.id === row.id);
          if (now && now.program_ready) Object.assign(row, now);
        }
        const next = routeState(row);
        description.textContent = next.text;
        action.replaceChildren(...(next.act ? [next.act(keyBox, key)] : []));
      };
      description.updateInstall();
      // 并发搜索可能先后画出两份。只弱引用每行，离开设置后不保留表单。
      const live = (views.get(program) || []).filter(ref => ref.deref());
      views.set(program, [...live, new WeakRef(description)]);
    } else if (state.act) controls.append(state.act(keyBox, key));
    controls.append(keyBox, editBox,
      button('断开', () => confirmAction(confirmation, '会删掉保存的 API Key，并断开这条订阅。', '断开', '不断开',
        () => call('remove', { id: row.id }))), confirmation);
    return {
      key: 'route-' + row.id, name: row.name,
      desc: [description, row.model, row.billing === 'metered' ? '按量' : '套餐'],
      below: controls,
    };
  }

  // 订阅那一行的状态
  const ROUTE_WORDS = {
    ok: '已经可用，新建项目时可以直接选它。',
    installing: title => '正在为你安装所需的 ' + title + '，装好就能用，不用操作。',
    needInstall: title => '需要先安装 ' + title + ' 才能用，软件可以帮你安装。', installBtn: '立即安装',
    badKey: '这个 Key 用不了，可能填错了或已失效，请检查后重新填写。', rekeyBtn: '重填 Key',
    network: '连不上服务地址，暂时用不了，可以稍后重试。', retryBtn: '重试连接',
    unknown: '刚保存，还没试过，还不确定能不能用，可以先试一下。', checkBtn: '试一下',
    protocolLabel: '服务商接口类型', protocolOpenai: 'OpenAI 兼容，大多数服务商用这种接口', protocolAnthropic: 'Anthropic 兼容，Claude 官方用的接口',
    protocolResponses: 'OpenAI Responses，服务商要求用 Responses 或 /v1/responses 时选这种', addressPlaceholder: '填写服务地址',
    protocolHint: '看服务商接入说明，不要只看模型名，写着 Anthropic 或 /v1/messages 选第二种，写着 Responses 或 /v1/responses 选第三种，分不清先选第一种。', installDone: '安装完成，现在可以直接用这条订阅',
    doneNoKey: '安装完成。还没有存 API Key，填上以后才能用。', doneFailed: '安装完成。上次试连没有成功，这条订阅还不能用，先检查 API Key、服务地址和模型名称。',
    doneMetered: '安装完成。这条是按量付费，要在「编辑订阅」里勾选「同意按量扣费」并启用，才会用它。',
  };
  // 程序装好了，这条订阅还差别的吗（先后和后台 routes_store._public 一样）：还缺 Key、上次试连没过、按量付费没确认的，不能说「可以直接用」
  function afterInstall(row) {
    const W = ROUTE_WORDS;
    if (row.has_key === false) return { text: W.doneNoKey, act: rekey };
    if (row.checked && row.checked !== 'ok' && row.checked !== 'busy') return { text: W.doneFailed };
    if (row.billing === 'metered' && !row.metered_approved) return { text: W.doneMetered };
    return { text: W.installDone };
  }
  function rekey(keyBox, key) { return button(ROUTE_WORDS.rekeyBtn, () => { keyBox.open = true; if (key.focus) key.focus(); }); }
  // 代装：后台挑中的程序这台电脑上没有、软件又能代装（row.install）时，走引导装程序的同一条路 creator.onboard('install')，带进度，装完只更新对应的行
  const installs = {};   // 代装编号 → {stage, percent}
  const views = new Map();
  function updateRows(program) {
    for (const ref of views.get(program) || []) ref.deref()?.updateInstall();
  }
  function installed(program) {   // 装好了：先照手上的写，再重读一遍清单，只改用到它的那几行，不重画整页
    updateRows(program);
    call('list').then(rows => { for (const ref of views.get(program) || []) ref.deref()?.updateInstall(rows); }).catch(() => {});
  }
  let unlisten = null;
  function listenInstalls() {
    if (unlisten || !window.creator || typeof window.creator.onOnboard !== 'function') return;
    unlisten = window.creator.onOnboard(e => {
      if (!e || e.type !== 'install' || !installs[e.program]) return;
      const j = installs[e.program];
      j.stage = e.stage;
      if (e.stage === 'download' && e.total) j.percent = Math.round(Number(e.received) / Number(e.total) * 100);
      if (e.stage === 'failed') j.why = typeof e.why === 'string' ? e.why : '';
      if (e.stage === 'done') installed(e.program); else updateRows(e.program);
      if (e.stage === 'done' && window.creatorHomeFresh) window.creatorHomeFresh();   // 代装完：首页那张卡按最新清单重算
    });
  }
  function startInstall(program) {
    if (!program || !window.creator || typeof window.creator.onboard !== 'function') return;
    const j = installs[program];
    if (j && j.stage !== 'failed' && j.stage !== 'done') return;
    installs[program] = { stage: 'queued', percent: null };
    listenInstalls();
    Promise.resolve().then(() => window.creator.onboard('install', { program })).then(r => {
      if (r && r.already) { installs[program].stage = 'done'; installed(program); }
    }).catch(e => { installs[program].stage = 'failed'; installs[program].why = ''; updateRows(program); });
    updateRows(program);
  }
  // 后台定的字段：usable 是 true 或 false（后台当场算），why 用不上时一句，fix 是差的那一步：
  // install（软件要装一个程序：保存并启用时安装，浏览列表时只显示按钮）、program（要的程序软件装不了）、key（还没存 API Key）、enable（没启用）、metered（按量付费还没确认）
  function needs(row) { if (row && row.enabled === false) return null; const f = row && row.fix && typeof row.fix === 'object' ? row.fix : null; return f && f.kind === 'install' && f.program ? f.program : row && row.program_ready === false && row.install ? row.install : null; }
  function routeState(row) {
    const W = ROUTE_WORDS;
    if (row.needs_rebind) return { text: '服务地址变了，先清除旧的 API Key 再重新保存。' };
    if (row.enabled === false && (row.fix?.kind === 'install' || row.program_ready === false)) return { text: '未启用' };
    if (typeof row.usable === 'boolean' && row.fix !== undefined) {
      const fix = row.fix && typeof row.fix === 'object' ? row.fix : {}, why = typeof row.why === 'string' ? row.why.trim() : '';
      const prog = needs(row), j = prog ? installs[prog] : null, title = String(fix.title || fix.program || row.program_title || '');
      if (row.usable) return { text: W.ok };
      if (prog) {
        if (!j) return { text: W.needInstall(title), act: () => button(W.installBtn, () => startInstall(prog)) };
        const k = installs[prog];
        if (k && k.stage === 'done') return afterInstall(row);
        if (k && k.stage === 'failed') return { text: k.why || why || W.needInstall(title), act: () => button(W.installBtn, () => { delete installs[prog]; startInstall(prog); }) };
        return { text: W.installing(title) + (k && Number.isFinite(k.percent) ? '（' + k.percent + '%）' : '') };
      }
      if (fix.kind === 'key') return { text: why || W.badKey, act: (keyBox, key) => button(W.rekeyBtn, () => { keyBox.open = true; if (key.focus) key.focus(); }) };
      return { text: why || W.unknown };   // program、enable、metered：照后台那一句说（「编辑订阅」里能启用、确认按量）
    }
    if (!row.has_key || !row.enabled) return { text: '未启用' };
    if (typeof row.blocked === 'string') {   // 后台：blocked 是空串就是能用
      const title = String(row.program_title || row.program || ''), j = row.install ? installs[row.install] : null;
      if (j && j.stage === 'done' && !row.program_ready) return afterInstall(row);   // 刚装好、清单还没重读
      if (j && j.stage !== 'failed' && j.stage !== 'done') return { text: W.installing(title) + (Number.isFinite(j.percent) ? '（' + j.percent + '%）' : '') };
      if (!row.blocked.trim()) return { text: W.ok };
      if (row.program_ready === false && row.install) return { text: (j && j.why) || row.blocked, act: () => button(W.installBtn, () => startInstall(row.install)) };
      return { text: row.blocked };
    }
    if (row.usable === true) return { text: W.ok };
    const fix = row.fix && typeof row.fix === 'object' ? row.fix : {}, title = String(fix.title || fix.program || '');
    // 后端说还没试（usable 是 null）：给「试一下」；老后端根本没给 usable：只说还不确定，不给按钮
    if (row.usable === null) return { text: W.unknown, act: () => button(W.checkBtn, () => call('check', { id: row.id }).then(() => settings.draw()).catch(() => settings.draw())) };
    if (row.usable !== false) return { text: W.unknown };
    const why = typeof row.why === 'string' && row.why.trim() ? row.why.trim() : '';
    if (fix.kind === 'installing') return { text: W.installing(title) + (Number.isFinite(fix.percent) ? '（' + Math.round(fix.percent) + '%）' : '') };
    if (fix.kind === 'install') return { text: W.needInstall(title), act: () => button(W.installBtn, () => call('fix', { id: row.id }).then(() => settings.draw()).catch(() => settings.draw())) };
    if (fix.kind === 'key') return { text: why || W.badKey, act: (keyBox, key) => button(W.rekeyBtn, () => { keyBox.open = true; if (key.focus) key.focus(); }) };
    if (fix.kind === 'network') return { text: why || W.network, act: () => button(W.retryBtn, () => settings.draw()) };
    return { text: why || W.unknown };
  }

  settings.addPanel({
    id: 'routes', title: '订阅接入', summary: '添加、换 API Key、断开', group: 'AI', after: 'providers',
    icon: 'M7 11l6-6M6 8l-2 2a3 3 0 004 4l2-2m0-4 2-2a3 3 0 014 4l-2 2',
    async build() {
      try {
        const [rows, presets] = await Promise.all([call('list'), call('presets')]);
        return [
          // 这一页是干什么的（原来没有一句说明）
          { title: '', sub: '在别的 AI 公司买了套餐或开通了 API 的，把那家给你的 API Key 填在这里，成员就能用那家的模型。', node: ui.el('div', '') },
          { title: '已保存的订阅', rows: rows.length ? rows.map(row => savedRow(presets, row)) : [
            // 已登录的程序不在这一页：写清它们在哪里看，免得以为自己没有订阅
            { key: 'routes-empty', name: '还没有接好的订阅', desc: '电脑上已经登录好的 Claude Code、Codex、Antigravity 这些不用在这里填，在「AI 服务」里能看到。' },
          ] },
          // words：没选服务商时 API Key 那几项藏着，搜「API Key」「密钥」照样找到这张表
          { title: '添加订阅', rows: [{ key: 'routes-add', name: '', words: 'API Key 密钥 服务商 套餐 按用量付费', below: editForm(presets) }] },
          // 自定义订阅（中转站、自己开通的 API）：只填地址和 Key，软件探格式、列模型、真发一句验过才存（和新手引导同一套 ui/custom-route.js）
          ...(window.CreatorCustomRoute ? [{ title: window.CreatorCustomRoute.W.title, rows: [{ key: 'routes-custom', name: '', words: '自定义 中转 中转站 地址 API Key OpenAI Anthropic 接口',
            below: window.CreatorCustomRoute.form({ el: (tag, cls, text) => ui.el(tag, cls, text), call,
              saved: row => { if (needs(row)) startInstall(needs(row)); settings.draw(); if (window.creatorHomeFresh) window.creatorHomeFresh(); } }) }] }] : []),   // 存好：首页那张卡按最新清单重算
        ];
      } catch {
        return [{ title: '订阅接入', rows: [{ key: 'routes-error', name: '读不到订阅设置。' }] }];
      }
    },
  });
})(window);
