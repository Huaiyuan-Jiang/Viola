(function () {
  'use strict';

  const settings = window.CreatorSettings;
  const api = window.creator && window.creator.skills;
  if (!settings || !api) return;

  const { el, button } = settings.ui;
  const call = (op, payload) => typeof api === 'function' ? api(op, payload) : api.call(op, payload);
  const icon = 'M4.5 3.5h10a1.5 1.5 0 0 1 1.5 1.5v11.5H5.5a1.5 1.5 0 0 1-1.5-1.5V5a1.5 1.5 0 0 1 .5-1.5zM6.5 14h9.5M7 7.5h6M7 10.5h6';
  const css = el('style');
  css.textContent = `
    .skills-actions[hidden]{display:none}
    .skills-meta,.skills-filters,.skills-actions{display:flex;flex-wrap:wrap;align-items:center;gap:.45rem}
    .skills-filters{margin:.55rem 0}
    .skills-search{width:100%;box-sizing:border-box;padding:.65rem;border:1px solid var(--card-stroke);border-radius:.55rem;background:var(--card);color:var(--t1)}
    .skills-filter[aria-pressed="true"]{color:var(--accent);border-color:var(--accent);background:var(--accent-soft);}
    .skills-row{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:.7rem;padding:.8rem;border-bottom:1px solid var(--card-stroke)}
    .skills-row:last-child{border-bottom:0}
    .skills-info{flex:1 1 14rem;min-width:0}
    .skills-name{font-weight:600;color:var(--t1)}
    .skills-meta{margin:.25rem 0;color:var(--t2);font-size:.85em}
    .skills-tag{border:1px solid var(--caution-stroke);background:var(--caution-bg);color:var(--caution-text);border-radius:.35rem;padding:.12rem .35rem}
    .skills-tag.hook{border-color:var(--crit-stroke);background:var(--crit-bg);color:var(--crit)}
    .skills-enabled{color:var(--accent)}
    .skills-summary,.skills-needs{color:var(--t2);font-size:.9em}
    .skills-status{color:var(--t2)}
    .skills-dialog{width:min(44rem,calc(100vw - 2rem));max-height:88vh;overflow:auto;box-sizing:border-box;border:1px solid var(--card-stroke);border-radius:.85rem;padding:0;background:var(--card-solid);color:var(--t1);box-shadow:var(--sh-dialog)}
    .skills-dialog::backdrop{background:rgba(var(--ink),.28)}
    .skills-dialog-inner{padding:1rem;display:flex;flex-direction:column;gap:.6rem}
    .skills-dialog-head{display:flex;justify-content:space-between;align-items:center;gap:.5rem}
    .skills-dialog p{margin:0}
    .skills-alert{border:1px solid var(--caution-stroke);background:var(--caution-bg);color:var(--caution-text);border-radius:.55rem;padding:.55rem .7rem}
    .skills-alert.hook{border-color:var(--crit-stroke);background:var(--crit-bg);color:var(--crit)}
    .skills-alert-title{font-weight:600}
    .skills-place{display:flex;gap:.55rem;align-items:flex-start;padding:.5rem .6rem;border:1px solid var(--card-stroke);border-radius:.55rem}
    .skills-place[data-off="true"]{opacity:.6}
    .skills-place-text{display:flex;flex-direction:column;gap:.15rem}
    .skills-place-effect{color:var(--t2);font-size:.9em}
    .skills-section{font-weight:600;margin-top:.3rem}
    .skills-dialog pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.9em;margin:0;user-select:text}
    .skills-foot{display:flex;justify-content:flex-end;gap:.5rem;margin-top:.3rem}
  `;
  document.head.append(css);

  // 弹窗的壳：标题、关闭、点背景或按 Esc 关闭，关掉后把焦点还给打开它的按钮。
  function dialog(title, opener, container) {
    const box = el('dialog', 'skills-dialog');
    box.setAttribute('aria-label', title);
    const inner = el('div', 'skills-dialog-inner');
    const heading = el('div', 'skills-dialog-head');
    const dismiss = () => box.dismiss ? box.dismiss() : box.close();
    const close = button('btn sm', '关闭', dismiss);
    heading.append(el('h2', 'set-h', title), close);
    const body = el('div', 'skills-dialog-inner');
    body.setAttribute('aria-live', 'polite');
    inner.append(heading, body);
    box.append(inner);
    box.addEventListener('click', event => { if (event.target === box) dismiss(); });
    box.addEventListener('cancel', event => { event.preventDefault(); dismiss(); });
    box.addEventListener('close', () => { box.remove(); opener.focus(); });
    container.append(box);
    box.showModal();
    close.focus();
    return { box, body };
  }

  // 正在装的那一个（整个窗口同一时刻只装一个）和没装成的原因：放在栏目外面，安装框关了、换栏目再回来都还在
  let job = null;
  const failed = Object.create(null);

  function alertBlock(item) {
    const block = el('div', 'skills-alert' + (item.kind === 'hook' ? ' hook' : ''));
    block.setAttribute('role', 'note');
    block.append(el('p', 'skills-alert-title', item.title), el('p', '', item.text));
    return block;
  }

  async function build() {
    const panel = el('div', 'skills-panel');
    const section = [{
      title: '',
      sub: '技能是给 AI 的做事说明。装上以后，AI 做这类活会照着办。',
      node: panel,
    }];
    const message = el('p', 'skills-status');
    message.setAttribute('role', 'status');
    let folder, data, group = '';
    try {
      folder = await call('current');
      data = await call('status', folder ? { folder } : {});
    } catch (error) {
      message.textContent = error.message || '读不到技能推荐列表。';
      panel.append(message);
      return section;
    }

    const search = el('input', 'skills-search');
    search.type = 'search';
    search.placeholder = '搜索技能';
    search.setAttribute('aria-label', '搜索技能');
    const filters = el('div', 'skills-filters');
    filters.setAttribute('aria-label', '按类别筛选');
    const list = el('div', 'set-card');
    const titles = new Map(data.groups.map(item => [item.id, item.title]));
    for (const item of [{ id: '', title: '全部' }, ...data.groups]) {
      const pick = button('btn sm skills-filter', item.title, () => { group = item.id; draw(); });
      pick.dataset.group = item.id;
      filters.append(pick);
    }
    search.addEventListener('input', draw);
    panel.append(search, filters, message, list);
    draw();
    return section;

    async function refresh() {
      folder = await call('current');
      data = await call('status', folder ? { folder } : {});
      draw();
    }
    // 安装框关了以后才装完：人在这一栏就整栏重画（换栏目再回来时这一份列表已经不是摆着的那份），不在就只画这一份
    async function settle() {
      if (settings.showing && settings.showing('skills')) { settings.draw(); return; }
      try { await refresh(); } catch { draw(); }
    }

    function draw() {
      for (const pick of filters.children) pick.setAttribute('aria-pressed', String(pick.dataset.group === group));
      const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
      const rows = data.skills.filter(skill =>
        (!group || group === skill.group) && words.every(word =>
          [skill.id, skill.title, skill.summary, skill.author].some(field => String(field).toLowerCase().includes(word))));
      list.replaceChildren(...(rows.length ? rows.map(row) : [el('p', 'set-empty', '没找到匹配的技能。')]));
    }

    function row(skill) {
      const item = el('article', 'skills-row');
      item.dataset.skill = skill.id;
      const info = el('div', 'skills-info');
      const meta = el('div', 'skills-meta');
      meta.append(el('span', '', titles.get(skill.group)), el('span', '', '来自 ' + skill.author + '（' + skill.author_note + '）'));
      if (skill.warned) meta.append(el('span', 'skills-tag' + (skill.hooked ? ' hook' : ''), skill.hooked ? '含自动运行的脚本' : '会运行脚本或装程序'));
      info.append(el('div', 'skills-name', skill.title), meta, el('div', 'skills-summary', skill.summary));
      if (skill.requires.length) info.append(el('div', 'skills-needs', '用之前还需要：' + skill.requires.join('；')));
      if (job && job.id === skill.id) info.append(el('p', 'skills-status', '正在安装…'));
      else if (failed[skill.id]) info.append(el('p', 'skills-status', '没装成：' + failed[skill.id]));
      for (const place of skill.placed) {
        const line = el('div', 'skills-meta');
        line.append(el('span', 'skills-enabled', '已装在' + place.where + '：' + place.dir));
        const remove = button('btn sm', '移除…', () => removing(skill, place, remove));
        remove.setAttribute('aria-label', '移除 ' + skill.title + '（' + place.dir + '）');
        line.append(remove);
        info.append(line);
      }
      const actions = el('div', 'skills-actions');
      if (skill.install === 'auto') {
        const add = button('btn sm', skill.placed.length ? '再装到别处…' : '安装…', () => installing(skill, add));
        add.setAttribute('aria-label', '安装 ' + skill.title);
        actions.append(add);
      } else {
        const how = button('btn sm', '怎么安装', () => linking(skill, how));
        how.setAttribute('aria-label', '怎么安装 ' + skill.title);
        actions.append(how);
      }
      item.append(info, actions);
      return item;
    }

    function linking(skill, opener) {
      const { body } = dialog(skill.title, opener, panel);
      const info = skill.link || {};
      body.append(el('p', '', info.reason || '这个技能不提供一键安装。'),
                  el('p', '', '官方页面：' + (info.url || skill.source.url)));
      if (info.how) body.append(el('p', 'skills-section', '官方给的安装方法'), el('pre', '', info.how));
    }

    function removing(skill, place, opener) {
      const { box, body } = dialog('移除「' + skill.title + '」', opener, panel);
      const note = el('p', '', '会删掉软件装进 ' + place.dir + ' 的文件。你自己放进去或改过的文件不会动。');
      const result = el('p', 'skills-status');
      const confirm = button('btn sm', '移除', async () => {
        confirm.disabled = true;
        result.textContent = '正在移除…';
        try {
          const done = await call('remove', { id: skill.id, key: place.key, ...(folder ? { folder } : {}) });
          await refresh();
          if (done && (done.failed || done.modified)) {
            result.textContent = done.failed ? '没能移除全部文件。请关闭占用文件的程序，确认有写入权限后再试。'
              : '技能入口改过，AI 可能还会读取。要移除，请先备份再移走这里的 SKILL.md。';
            confirm.disabled = false;
          } else if (done && done.left_files) {
            result.textContent = '技能入口已移除。文件夹里还有文件，请检查。';
            confirm.hidden = true;
          } else {
            box.close();
          }
        } catch (error) {
          result.textContent = error.message || '没移除成功，再试一次。';
          confirm.disabled = false;
        }
      });
      const foot = el('div', 'skills-foot');
      foot.append(button('btn sm', '取消', () => box.close()), confirm);
      body.append(note, result, foot);
    }

    async function installing(skill, opener) {
      if (job) {
        // 前一个还在装：照样出框，说清在等谁，不让按钮像坏了一样没反应
        const wait = dialog('安装「' + skill.title + '」', opener, panel);
        wait.body.append(el('p', 'skills-status', '「' + job.title + '」还在装，' + (job.id === skill.id ? '请稍等。' : '装好以后再装这个。')));
        return;
      }
      const { box, body } = dialog('安装「' + skill.title + '」', opener, panel);
      let closed = false, active = false;
      box.addEventListener('close', () => { closed = true; if (job && job.id === skill.id) draw(); });
      body.append(el('p', 'skills-status', '正在读取说明…'));
      let plan;
      try {
        plan = await call('plan', { id: skill.id, ...(folder ? { folder } : {}) });
      } catch (error) {
        body.replaceChildren(el('p', 'skills-status', error.message || '读不到这个技能的说明。'));
        return;
      }
      const chosen = new Set();
      const result = el('p', 'skills-status');
      const go = button('btn sm', '安装到所选位置', async () => {
        if (!chosen.size || job) return;
        job = { id: skill.id, title: skill.title };
        active = true;
        delete failed[skill.id];
        go.disabled = true;
        result.textContent = '正在从官方来源下载并核对，请稍等…';
        try {
          const done = await call('install', { id: skill.id, keys: [...chosen], agree: true, ...(folder ? { folder } : {}) });
          active = false;
          job = null;
          if (closed) { await settle(); return; }
          await refresh();
          const end = el('div', 'skills-foot');
          end.append(button('btn sm', '关闭', () => box.close()));
          body.replaceChildren(el('p', '', '已装好：'), ...done.map(item => el('pre', '', item.dir)), end);
        } catch (error) {
          active = false;
          job = null;
          const why = error.message || '没装成功，再试一次。';
          if (closed) { failed[skill.id] = why; await settle(); return; }
          result.textContent = why;
          go.disabled = !chosen.size;
        }
      });
      go.disabled = true;
      const hint = el('p', 'skills-place-effect');
      const sync = () => {
        go.disabled = !!job || !chosen.size;
        const both = chosen.has('project-claude') && chosen.has('project-agents');
        hint.textContent = both ? 'OpenCode 会同时读这两处，同一个技能会出现两次，建议只选一处。' : '';
      };
      const places = (kind, heading) => {
        const rows = plan.targets.filter(target => target.group === kind);
        if (!rows.length) return [];
        return [el('p', 'skills-section', heading), ...rows.map(target => {
          const label = el('label', 'skills-place');
          const box = el('input');
          box.type = 'checkbox';
          const text = el('span', 'skills-place-text');
          text.append(el('span', '', target.label), el('span', 'skills-place-effect', target.effect));
          const blocked = target.state === 'foreign' || target.state === 'modified' || target.state === 'same' || target.state === 'elsewhere';
          if (blocked) {
            box.disabled = true;
            label.dataset.off = 'true';
            text.append(el('span', 'skills-place-effect', {
              same: '这里已经装好了这一版。',
              foreign: '这里已经有一个同名的技能，不是本软件装的，不会去动它。',
              modified: '这里装好的技能里有被改过的文件，不会去覆盖它。',
              elsewhere: '这个文件夹的上层是个指向别处的链接，装进去会写到你没选的地方，所以不装。',
            }[target.state]));
          } else if (target.state === 'older') {
            text.append(el('span', 'skills-place-effect', '这里有旧一版，选中会换成这一版。'));
          }
          box.addEventListener('change', () => {
            if (box.checked) chosen.add(target.key); else chosen.delete(target.key);
            sync();
          });
          label.append(box, text);
          return label;
        })];
      };
      const foot = el('div', 'skills-foot');
      box.dismiss = async () => {
        if (!active) return box.close();
        const stopped = await call('cancel', { id: skill.id }).catch(() => false);
        if (stopped) box.close();
        else if (active) result.textContent = '正在写入文件，已不能取消，请稍等。';
      };
      foot.append(button('btn sm', '取消', box.dismiss), go);
      body.replaceChildren(
        el('p', 'skills-section', '来源和许可'),
        ...plan.facts.map(line => el('p', '', line)),
        ...plan.warnings.map(alertBlock),
        ...(plan.requires.length ? [el('p', 'skills-section', '用它之前还需要'), ...plan.requires.map(line => el('p', '', line))] : []),
        el('p', 'skills-section', '装到哪里？先选，选好之前不会写任何东西。'),
        ...(folder ? [] : [el('p', 'skills-place-effect', '想装进某个项目，请先打开那个项目再来。')]),
        ...places('project', '只放进这个项目'),
        ...places('home', '放进你电脑上的公共位置（软件外面用这些程序也会受影响）'),
        hint,
        el('p', 'skills-place-effect', plan.note),
        result,
        foot);
    }
  }

  settings.addPanel({ id: 'skills', title: '技能推荐', summary: '给成员添现成的做事说明',
                      group: 'AI', after: 'mcp', icon, build });
})();
