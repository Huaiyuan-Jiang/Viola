// 设置「自己接的 AI 程序」：会说 ACP 的 AI 程序在这里看完整的启动命令、点一次确认、填要的 API Key、试一下，就能当成员（后台 tools/acp_seats.py，
// 主进程 acp-ipc.cjs）。软件自带接入单的（presets/acp）这台电脑上找得到才列出；用户自己加的放在用户文件夹「接入的AI」里。
// 确认的对话框原样摆出真程序路径、每个参数、要交给它的全部变量和要填的 API Key 名用户看过点了才记下。API Key 只往后台送，从不回页面。
// 摆法：叫「AI 程序」「API Key」；确认和不运行颜色不同、不挨着，对话框打开时焦点在标题上；结果写在固定留好的一行里
// 按钮不跟着挪；API Key 框只用密码框、不给明文显示（录屏不露密钥），空着时「存下」是灰的、存好不回显；完整命令每样一行、等宽、整段折行不截断；只摆人话。
(function (window) {
  'use strict';

  const settings = window.CreatorSettings;
  if (!settings || !window.creator || typeof window.creator.acp !== 'function') return;
  const ui = settings.ui;
  const call = (op, payload) => window.creator.acp(op, payload || {});
  const css = ui.el('style');
  css.textContent = `
    .acp-cmd{margin:.3rem 0;padding:8px 10px;border-radius:var(--r-md,.45rem);background:var(--layer,var(--card));border:1px solid var(--divider,var(--card-stroke));
      color:var(--t1);font-family:var(--mono,ui-monospace,Consolas,monospace);font-size:12.5px;line-height:1.55}
    .acp-cmd div{white-space:pre-wrap;overflow-wrap:anywhere}
    .acp-cmd .acp-k{color:var(--t2)}
    .acp-actions{display:flex;flex-wrap:wrap;gap:.4rem;align-items:center}
    .acp-apart{margin-left:1.2rem}
    .acp-field{display:flex;flex-direction:column;gap:.2rem;margin:.35rem 0;color:var(--t2);font-size:.9em}
    .acp-input{box-sizing:border-box;flex:1 1 14rem;min-width:0;padding:.5rem;border:1px solid var(--card-stroke);border-radius:.45rem;background:var(--card);color:var(--t1)}
    textarea.acp-input{width:100%;min-height:3.6rem;font-family:var(--mono,ui-monospace,Consolas,monospace)}
    .acp-note{margin:.3rem 0;color:var(--t2);font-size:.9em}
    .acp-status{min-height:1.4em;margin:.35rem 0 0;color:var(--t2);font-size:.9em}
    .acp-warn{color:var(--caution-text)}
    .acp-dialog{width:min(44rem,calc(100vw - 2rem));max-height:88vh;overflow:auto;box-sizing:border-box;border:1px solid var(--card-stroke);
      border-radius:.85rem;padding:1rem;background:var(--card-solid);color:var(--t1)}
    .acp-dialog::backdrop{background:rgba(var(--ink),.28)}
    .acp-dialog h3{margin:0 0 .5rem;outline:none}
    .acp-dialog .acp-actions{justify-content:space-between;margin-top:1rem}
  `;
  const doc = window.document;
  if (doc && doc.head) doc.head.append(css);

  const PROGRAM = /\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b/;
  const human = ui.reason || (error => {   // 只摆人话：英文报错、程序原文换成一句普通话
    const said = String(error && error.message || error || '').replace(/^Error invoking remote method '[^']+': (Error: )?/, '').split('\x1e')[0].trim();
    return said && /[一-鿿]/.test(said) && !PROGRAM.test(said) ? said : '';
  });
  const btn = (text, on, cls) => ui.button(cls || 'btn sm', text, on);
  const field = (text, control) => { const n = ui.el('label', 'acp-field'); n.append(ui.el('span', '', text), control); return n; };
  const input = (type, placeholder) => { const n = ui.el('input', 'acp-input'); n.type = type; n.placeholder = placeholder || ''; n.spellcheck = false; return n; };
  const said = {};   // 每一家最近一句结果（试一下、存 API Key），整栏重画时还在；不写进任何文件

  // 完整命令：程序、每个参数、每个变量各占一行，原样，不截断；要填的 API Key 只写变量名
  function whole(row) {
    const box = ui.el('div', '');
    const cmd = ui.el('div', 'acp-cmd');
    const line = (k, v) => { const d = ui.el('div', ''); d.append(ui.el('span', 'acp-k', k), ui.el('span', '', v)); cmd.append(d); };
    line('程序　', row.found || row.program || '（这台电脑上没找到）');
    (row.argv || []).forEach((a, i) => line('参数' + (i + 1) + '　', a));
    Object.entries(row.env || {}).forEach(([k, v]) => line('变量　', k + ' = ' + v));
    (row.secrets || []).forEach(s => line('API Key　', s.name + '（' + (s.has ? '已存' : '还没填') + '）'));
    box.append(cmd);
    if (row.command) {
      const all = ui.el('details', 'set-more'), one = ui.el('div', 'acp-cmd');
      one.append(ui.el('div', '', row.command));
      all.append(ui.el('summary', '', '连成一行的样子'), one);
      box.append(all);
    }
    return box;
  }

  function confirmDialog(row) {
    return new Promise(resolve => {
      const dlg = ui.el('dialog', 'acp-dialog');
      const head = ui.el('h3', '', '让「' + row.title + '」在这台电脑上运行？');
      head.tabIndex = -1;
      dlg.append(head,
        ui.el('p', 'acp-note', '确认以后，它当成员干活时软件会照下面这条命令启动它。它能在项目文件夹里读写文件、运行命令；以后这条命令有一点变化，软件会停下来再问你一次。'),
        whole(row));
      const acts = ui.el('div', 'acp-actions');
      const done = ok => { dlg.close(); dlg.remove(); resolve(ok); };
      acts.append(btn('先不运行', () => done(false), 'btn sm'), btn('确认运行', () => done(true), 'btn sm primary'));   // 两头分开，颜色不同
      dlg.append(acts);
      dlg.addEventListener('cancel', () => done(false));
      doc.body.append(dlg);
      dlg.showModal();
      if (head.focus) head.focus();   // 焦点在标题上，不默认落在「确认运行」
    });
  }

  async function act(id, work, lead) {
    try { said[id] = await work(); } catch (e) { const w = human(e); said[id] = (lead || '没做成') + (w ? '：' + w : '，再试一次。'); }
    settings.draw();
  }

  function keyBox(row, s) {
    const box = input('password', '粘贴 ' + (s.label || s.name));
    box.autocomplete = 'new-password';
    box.maxLength = 2560;
    const save = btn(s.has ? '更换' : '存下', () => {
      const value = box.value.trim();
      box.value = ''; save.disabled = true;
      if (value) act(row.id, () => call('set-secret', { id: row.id, name: s.name, value }).then(() => (s.label || s.name) + ' 已存好。'), '没存下来');
    }, 'btn sm primary');
    save.disabled = true;
    box.oninput = () => { save.disabled = !box.value.trim(); };
    const line = ui.el('div', 'acp-actions');
    line.append(box, save);
    if (s.has) line.append(btn('清除', () => act(row.id, () =>
      call('clear-secret', { id: row.id, name: s.name }).then(() => (s.label || s.name) + ' 已清除。'), '没清除')));
    return field((s.label || s.name) + '（API Key）', line);
  }

  function rowOf(row) {
    const desc = [];
    if (row.problem) desc.push(ui.el('div', 'acp-note acp-warn', '接入单有问题：' + (human(row.problem) || '格式不对')));
    else if (!row.usable && row.why) desc.push(ui.el('div', 'acp-note', human(row.why) || '现在还用不了。'));
    else if (row.usable) desc.push(ui.el('div', 'acp-note', '已经能当成员了：在「AI 服务」里加成员时选「' + row.title + '」。'));
    const more = ui.el('details', 'set-more');
    more.append(ui.el('summary', '', '看启动命令'), whole(row));
    desc.push(more);
    (row.secrets || []).filter(() => row.confirmed).forEach(s => desc.push(keyBox(row, s)));
    const ctl = ui.el('div', 'acp-actions');
    ctl.append(ui.el('span', 'mc-chip ' + (row.usable ? 'ok' : 'out'), row.usable ? '能用' : '还不能用'));
    if (!row.problem && row.found && !row.confirmed) {
      ctl.append(btn('确认运行…', async () => {
        if (await confirmDialog(row)) act(row.id, () => call('confirm', { id: row.id, fingerprint: row.fingerprint }).then(() => '确认好了。'), '没确认上');
      }, 'btn sm primary'));
    }
    if (row.confirmed) {
      ctl.append(btn('试一下', () => { said[row.id] = '正在启动它，最多等半分钟…'; settings.draw();
        act(row.id, () => call('try', { id: row.id }).then(i => '试过了，它回话了' + (i.version ? '（' + (i.name || row.title) + ' ' + i.version + '）' : '') +
          (i.load || i.resume ? '，能接着上一次的对话。' : '，每次都是新对话。')), '没试成'); }));
    }
    if (row.homepage) ctl.append(btn('官网', () => call('homepage', { id: row.id }).catch(() => {}), 'side-link'));
    if (row.confirmed) ctl.append(btn('收回确认', () => act(row.id, () => call('revoke', { id: row.id }).then(() => '收回了，它不会再被启动。')), 'side-link acp-apart'));
    if (row.mine) ctl.append(btn('删掉', () => act(row.id, () => call('remove', { id: row.id }).then(() => '')), 'side-link acp-apart'));
    desc.push(ui.el('div', 'acp-status', said[row.id] || ' '));   // 结果固定写在这一行，按钮不跟着挪
    return { key: 'acp-' + row.id, name: row.title + (row.mine ? '（你加的）' : ''), words: 'ACP AI 程序 接入 成员 启动命令 确认 API Key', desc, control: ctl };
  }

  // 自己加一个：名字、程序、参数（一行一个）、要填的 API Key（一行一个「变量名 说明」）、官网。存下以后在上面确认
  const form = { open: false, draft: [] };
  function addForm() {
    const box = ui.el('div', '');
    const name = input('text', '比如 Qwen Code');
    const id = input('text', '只用小写字母、数字和横线，比如 qwen');
    const program = input('text', '命令名（比如 qwen）或完整路径');
    const args = ui.el('textarea', 'acp-input'); args.placeholder = '一行一个，比如\n--acp';
    const keys = ui.el('textarea', 'acp-input'); keys.placeholder = '一行一个「变量名 说明」，不用就空着，比如\nOPENAI_API_KEY 阿里云百炼的 API Key';
    const home = input('text', 'https:// 开头，可以不填');
    const fields = [name, id, program, args, keys, home];
    fields.forEach((field, i) => {
      field.value = form.draft[i] || '';
      field.oninput = () => { form.draft = fields.map(item => item.value); };
    });
    const status = ui.el('div', 'acp-status', ' ');
    const lines = t => t.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
    const save = btn('存下', async () => {
      const secrets = {};
      lines(keys).forEach(l => { const m = l.match(/^(\S+)\s*(.*)$/); if (m) secrets[m[1]] = m[2] || m[1]; });
      const sheet = { version: 1, id: id.value.trim(), title: name.value.trim(), program: program.value.trim(), args: lines(args), secrets };
      if (home.value.trim()) sheet.homepage = home.value.trim();
      const submitted = form.draft;
      try {
        await call('save', { sheet });
        if (submitted === form.draft) { form.open = false; form.draft = []; }
        said[sheet.id] = '存好了，看一眼启动命令再点「确认运行」。'; settings.draw(); }
      catch (e) { const w = human(e); status.textContent = '没存下来' + (w ? '：' + w : '，再试一次。'); }
    }, 'btn sm primary');
    box.append(ui.el('p', 'acp-note', '照这个 AI 程序官网写的「在编辑器里用 ACP 启动」那条命令填。软件不会替你安装或登录它，先在它自己的命令行里装好、登录好。'),
      field('名字', name), field('编号', id), field('程序', program), field('参数', args), field('要填的 API Key', keys), field('官网', home), save, status);
    return box;
  }

  settings.addPanel({
    id: 'acp', title: '自己接的 AI 程序', summary: '确认一次就能当成员', group: 'AI', after: 'routes',
    icon: 'M4 6.5h12M4 13.5h12M7 4v5M13 11v5',
    async build() {
      let rows;
      try { rows = await call('list'); } catch (e) {
        return [{ title: '', rows: [{ key: 'acp-error', name: '读不到', desc: [human(e) || '读不到这台电脑上的 AI 程序，再打开一次试试。'] }] }];
      }
      const add = ui.el('details', 'set-more');
      add.open = form.open;
      add.addEventListener('toggle', () => { form.open = add.open; });
      add.append(ui.el('summary', '', '自己加一个'), addForm());
      return [
        { title: '', sub: '会说 ACP 的 AI 程序都能接，比如 Qwen Code、Cursor CLI、Goose。装好、登录好以后，在这里看一眼它的启动命令、点「确认运行」，它就能当成员。'
          + 'Claude Code、Codex 这些软件本来就认得的，不用在这里接。', node: ui.el('div', '') },
        { title: '这台电脑上找得到的', rows: rows.length ? rows.map(rowOf) : [{ key: 'acp-none', name: '一个都没找到',
          desc: ['软件认得的这类 AI 程序，这台电脑上一个都没装。装好以后回到这一页就能看到；不在名单上的，用下面「自己加一个」。'] }] },
        { title: '', sub: '', node: add },
      ];
    },
  });
})(window);
