// 安装在窗口捕获阶段，先于输入框、草稿和提交监听。被拦的内容不放入事件或错误。
(function (root) {
  'use strict';
  function sensitive(value) {
    if (!value || typeof value !== 'string') return false;
    const t = value.replace(/[\u200b-\u200d\ufeff]/g, '');
    return /(?:\b(?:sk-|AIza|AKIA|gh[pousr]_|xox[baprs]-)[\w.-]{4,}|(?:api[_ -]?key|access[_ -]?key|password|bearer|token|密钥|口令)\s*["']?\s*[:=： ]\s*["']?[!-~]{4,}|[a-z0-9_+/=-]{28,})/i.test(t);
  }
  function install(win) {
    const safe = new WeakMap();
    const stop = (event, box, clear) => {
      event.preventDefault();
      event.stopImmediatePropagation();
      if (clear) box.value = safe.get(box) ?? '';
      win.dispatchEvent(new win.Event('studio-key-blocked'));
    };
    const inspect = event => {
      const form = event.type === 'submit';
      const box = form ? event.target.querySelector?.('#prompt,#home-prompt') : event.target;
      if (!box || !['prompt', 'home-prompt'].includes(box.id)) return;
      const raw = box.value;
      if (sensitive(raw)) return stop(event, box, true);
      safe.set(box, raw);
      if (form || event.type === 'input') return;
      const transfer = event.clipboardData || event.dataTransfer;
      const insert = transfer?.getData('text/plain') || event.data;
      if (!insert) return;
      const next = raw.slice(0, box.selectionStart) + insert + raw.slice(box.selectionEnd);
      if (sensitive(insert) || sensitive(next)) stop(event, box, false);
    };
    for (const name of ['paste','drop','beforeinput','input','submit']) win.addEventListener(name, inspect, true);
  }

  // 只用软件内置的服务地址。自填地址在订阅设置里单独确认，不能冒用同名服务收走密钥。
  async function providers(api = root.creator) {
    const [presets, rows] = await Promise.all([api.routes('presets'), api.routes('list')]);
    const options = [];
    for (const preset of presets) {
      const plan = preset.billing === 'metered' ? '按量' : '套餐';
      // list 也含首次引导创建的原生程序线路，presets 只列设置页能新建的程序。
      // set-key 会再次核对线路和内置地址，拒绝已经改过的目的地。
      const matches = rows.filter(r=>r.preset_id === preset.id && !r.base_url && !r.needs_rebind &&
        typeof r.endpoint==='string' && r.endpoint.startsWith('https://'));
      for (const row of matches.length ? matches : [null]) {
        const harness = row?.harness || preset.channels[0]?.harness;
        if (!harness) continue;
        const title = [preset.title, plan, row && row.name !== preset.title && !sensitive(row.name) ? row.name : '', row?.harness, sensitive(row?.model)?'':row?.model].filter(Boolean).join(' · ');
        options.push({title, async save(value) {
          if (typeof value!=='string' || !/^[!-~]{1,2560}$/.test(value.trim())) return false;
          const payload = row ? {id:row.id,endpoint:row.endpoint} :
            {data:{preset_id:preset.id,harness,enabled:false},approve_metered:false};
          payload.key = value.trim();
          try {
            const result = await api.routes(row ? 'set-key' : 'save',payload);
            return result?.has_key === true;
          } catch { return false; }
          finally { delete payload.key; }
        }});
      }
    }
    return options;
  }
  const api = {install, sensitive, providers};
  if (typeof module!=='undefined' && module.exports) module.exports = api;
  else if (!root.CreatorStudioGuard) { root.CreatorStudioGuard = api; install(root); }
})(globalThis);
