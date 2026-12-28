(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory(require('./ui4a-segments.js'), require('./ui4a-contract.js'));
  else root.Ui4aClient = factory(root.Ui4aSegments, root.Ui4aContract);
})(globalThis, function (Segments, Contract) {
  const FRAME = 'creator-ui4a://runtime/frame.html';
  const SANDBOX = 'allow-scripts';
  const LIMIT = 2 * 1024 * 1024;
  const controllers = new WeakMap();
  const liveScope = (seat, turn, index) => JSON.stringify(['live', seat, turn, index]);
  const tokens = {
    surface: '--card-solid', 'surface-2': '--g2', 'surface-3': '--g3', border: '--g6',
    fg: '--g12', muted: '--g11', accent: '--accent', 'accent-fg': '--on-accent',
    danger: '--crit', success: '--ok', warn: '--caution-text',
    'series-1': '--accent', 'series-2': '--busy-text', 'series-3': '--quota-text',
    'series-4': '--caution-text', 'series-5': '--ok', 'series-6': '--crit',
  };
  const themeOf = (win, element) => {
    const mode = element.closest('[data-theme]')?.dataset.theme || win.document.documentElement.dataset.theme;
    const style = win.getComputedStyle(element.isConnected ? element : win.document.documentElement);
    return {
      mode: mode === 'dark' ? 'dark' : 'light',
      vars: Object.fromEntries(Object.entries(tokens).map(([name, token]) => [name, style.getPropertyValue(token).trim()])),
    };
  };
  function node(doc, tag, cls, text) {
    const element = doc.createElement(tag);
    if (cls) element.className = cls;
    if (text) element.textContent = text;
    return element;
  }
  // 对话里那张叫交互卡片，项目里存下的一组叫画布
  const nameOf = kind => kind === 'canvas' ? '画布' : '交互卡片';
  const thisOf = kind => kind === 'canvas' ? '这个画布' : '这张交互卡片';
  function button(doc, text, click) {
    const element = node(doc, 'button', 'u4-button', text);
    element.type = 'button';
    element.addEventListener('click', click);
    return element;
  }

  function exportScope(doc) {
    const dialog = node(doc, 'dialog', 'u4-export');
    dialog.setAttribute('aria-label', '导出网页');
    const choices = node(doc, 'div', 'u4-bar');
    choices.append(button(doc, '仅导出当前页', () => dialog.close('current')),
      button(doc, '导出全部标签页', () => dialog.close('all')),
      button(doc, '取消', () => dialog.close()));
    dialog.append(node(doc, 'p', '', '导出全部会包含其他标签页里的文字和填写的内容。'), choices);
    doc.body.append(dialog);
    return new Promise(resolve => {
      dialog.onclose = () => { dialog.remove(); resolve(dialog.returnValue); };
      dialog.showModal();
    });
  }

  async function staticPage(doc, snapshot, kind) {
    const { markup, css, mode } = snapshot ?? {};
    if (typeof markup !== 'string' || typeof css !== 'string' || markup.length + css.length > 4 * LIMIT) {
      throw Error('页面太大，导不出来。');
    }
    // Parse in an inert template and build the head here. The frame cannot supply document policy or scripts.
    const template = doc.createElement('template');
    template.innerHTML = markup;
    for (const element of template.content.querySelectorAll('script, style, template, iframe, frame, frameset, object, embed, meta, link, base, foreignObject, animate, set')) element.remove();
    const URLs = /^(?:href|src|srcset|ping|poster|action|formaction|background|data|cite|longdesc|usemap|manifest|codebase|archive)$/i;
    for (const element of template.content.querySelectorAll('*')) {
      for (const attr of Array.from(element.attributes)) {
        if (/^on/i.test(attr.name) || /^(?:srcdoc|srcset)$/i.test(attr.localName) || (URLs.test(attr.localName)
          && !/^(?:#[\w:.-]+$|data:image\/(?:png|gif|jpeg|webp|avif);base64,)/i.test(attr.value))) {
          element.removeAttributeNode(attr);
        }
      }
    }
    // 无脚本的文件不能切换标签。仅在明确选择全部时展开其他页。
    const content = template.content;
    if (content.querySelector('[role="tablist"],[role="tabpanel"][hidden]')) {
      const scope = await exportScope(doc);
      if (!scope) return null;
      for (const panel of content.querySelectorAll('[role="tabpanel"]')) {
        if (scope === 'all') panel.removeAttribute('hidden');
        const label = content.getElementById(panel.getAttribute('aria-labelledby') || '');
        if (label?.getAttribute('role') === 'tab') panel.prepend(node(doc, 'h2', '', label.textContent));
        panel.removeAttribute('aria-labelledby');
        panel.removeAttribute('role');
      }
      for (const bar of content.querySelectorAll('[role="tablist"],[role="tab"]')) bar.remove();
    }
    for (const hidden of content.querySelectorAll('[hidden],input[type="hidden"]')) hidden.remove();
    const csp = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:; form-action 'none'; base-uri 'none'";
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
      + '<meta name="viewport" content="width=device-width,initial-scale=1">'
      + '<meta http-equiv="Content-Security-Policy" content="' + csp + '">'
      + '<title>' + nameOf(kind) + '</title><style>' + css.replace(/<\/style/gi, '<\\/style')
      + '</style></head><body data-mode="' + (mode === 'dark' ? 'dark' : 'light') + '">' + template.innerHTML + '</body></html>';
  }

  function modelAction(surface, input) {
    if (!input || typeof input !== 'object' || Array.isArray(input)) throw Error('这一步没提交成。');
    const { component, label, state, payload, execution, visibility, gesture } = input;
    const type = execution?.type;
    if (!['local', 'sendMessage', 'fs_write'].includes(type) || typeof component !== 'string' || !component.trim() || component.length > 120
      || gesture?.active !== true || !['click', 'keydown', 'submit', 'pointerup'].includes(gesture.type) || typeof gesture.id !== 'string'
      || !/^[\da-f-]{36}$/i.test(gesture.id) || (label !== undefined && (typeof label !== 'string' || label.length > 240))) {
      throw Error('请直接点击按钮或使用键盘提交。');
    }
    if (surface.gestures.has(gesture.id)) throw Error('这次操作已经提交。');
    surface.gestures.add(gesture.id);
    if (surface.gestures.size > 512) surface.gestures.delete(surface.gestures.values().next().value);
    return {
      version: 1, id: gesture.id, component, label, state, payload, execution: { type },
      origin: { surfaceId: surface.id, kind: surface.kind, path: surface.filename, messageId: surface.messageId },
      visibility: { modelVisible: type === 'sendMessage' && visibility?.modelVisible === true, noAI: visibility?.noAI },
      gesture: { active: true, type: gesture.type },
    };
  }

  class Controller {
    constructor(doc) {
      this.doc = doc;
      this.win = doc.defaultView;
      this.surfaces = new Map();
      this.windows = new Map();
      this.confirmed = new WeakMap();
      this.folder = null;
      this.parking = node(doc, 'div', 'u4-parking');
      this.parking.hidden = true;
      doc.body.append(this.parking);
      this.win.addEventListener('message', event => void this.receive(event));
      const themeObserver = new this.win.MutationObserver(() => {
        for (const surface of this.surfaces.values()) this.syncTheme(surface);
      });
      themeObserver.observe(doc.documentElement, { subtree: true, attributes: true, attributeFilter: ['data-theme', 'data-palette'] });
    }

    setProject(folder) {
      if (this.folder === folder) return;
      for (const surface of this.surfaces.values()) this.drop(surface);
      this.confirmed = new WeakMap();
      this.folder = folder;
    }

    replace(host, ...children) {
      // Chromium's atomic move keeps the browsing context and React state alive across replaceChildren.
      for (const surface of this.surfaces.values()) {
        if (host.contains(surface.frame)) this.parking.moveBefore(surface.frame, null);
      }
      host.replaceChildren(...children);
      this.mount(host);
    }

    mount(host) {
      for (const surface of this.surfaces.values()) {
        if (!host.contains(surface.slot)) continue;
        clearTimeout(surface.collect);
        surface.collect = null;
        if (surface.frame.parentNode === null) {
          surface.slot.append(surface.frame);
          this.windows.set(surface.frame.contentWindow, surface);
        } else if (surface.frame.parentNode !== surface.slot) {
          surface.slot.moveBefore(surface.frame, null);
        }
        this.syncTheme(surface);
      }
      for (const surface of this.surfaces.values()) {
        if (surface.frame.parentNode !== this.parking || surface.collect) continue;
        surface.collect = setTimeout(() => this.drop(surface), 15_000);
      }
    }

    drop(surface) {
      clearTimeout(surface.collect);
      clearTimeout(surface.startTimeout);
      this.windows.delete(surface.frame.contentWindow);
      this.surfaces.delete(surface.key);
      surface.frame.remove();
    }

    post(surface, type, fields = {}) {
      surface.frame.contentWindow?.postMessage({ ...fields, type, surfaceId: surface.id }, '*');
    }

    syncTheme(surface) {
      if (!surface.initialized || !surface.slot.isConnected) return;
      const next = themeOf(this.win, surface.slot);
      const key = JSON.stringify(next);
      if (key !== surface.theme) {
        surface.theme = key;
        this.post(surface, 'ui4a:theme', next);
      }
    }

    syncCode(surface) {
      if (!surface.initialized) return;
      const old = surface.sent;
      const next = surface.data;
      if (old && ['source', 'complete', 'filename', 'revision'].every(k => old[k] === next[k])) return;
      const append = !!old && !old.complete && old.filename === next.filename && old.revision === next.revision && next.source.startsWith(old.source);
      surface.sent = next;
      surface.renderSeq = 0;
      this.post(surface, 'ui4a:code', { ...next, source: append ? next.source.slice(old.source.length) : next.source, append, serial: ++surface.serial });
    }

    visible(surface) {
      return surface.folder === this.folder && surface.frame.isConnected && surface.frame.parentNode !== this.parking
        && surface.frame.parentNode === surface.slot && !surface.frame.closest('[hidden]')
        && surface.frame.checkVisibility({ visibilityProperty: true });
    }

    invalidate(surface) {
      this.confirmed.delete(surface);
      surface.renderSeq = 0;
      surface.sent = null;
    }

    async action(surface, input, renderSeq) {
      const api = surface.opts.api ?? this.win.creator;
      const action = modelAction(surface, input);
      const type = action.execution.type;
      const check = () => {
        if (!this.visible(surface) || (type !== 'local' && (!renderSeq || renderSeq !== surface.renderSeq || renderSeq !== surface.serial))) {
          throw Error('画面已经关闭或更新，重新操作一次。');
        }
      };
      check();
      const clean = Contract.scrub(action);
      const saveAudit = outcome => {
        const entry = { ...action, outcome };
        // The log describes the write and never duplicates the saved document.
        if (type === 'fs_write' && entry.payload) {
          const { content, ...rest } = entry.payload;
          entry.payload = rest;
        }
        return api.ui4a('audit', { folder: surface.folder, entry });
      };
      if (surface.busy) {
        await saveAudit('busy');
        throw Error('上一步还在处理。');
      }
      surface.busy = true;
      try {
        const confirmPolicy = surface.opts.confirmPolicy ?? 'first';
        const needsConfirmation = type !== 'local' && confirmPolicy !== false &&
          (confirmPolicy === 'always' || !this.confirmed.get(surface)?.has(type));
        if (needsConfirmation) {
          const prompt = type === 'sendMessage' ? '允许' + thisOf(surface.kind) + '代你发消息给 AI？'
            : '允许' + thisOf(surface.kind) + '往项目里写文件？';
          const confirm = surface.opts.confirm ?? (text => this.win.confirm(text));
          if (!await confirm(prompt + (confirmPolicy === 'first' ? '本次打开期间，只对这里的同类操作有效。' : ''), clean)) {
            await saveAudit('declined');
            return false;
          }
        }
        check();
        const args = action.payload;
        let run = () => true;
        if (type === 'fs_write') {
          if (typeof args?.path !== 'string' || typeof args?.content !== 'string') throw Error('需要文件路径和文本。');
          run = () => api.ui4a('write', { path: args.path, content: args.content, folder: surface.folder });
        }
        if (type === 'sendMessage') {
          if (typeof surface.opts.onSend !== 'function' || clean.visibility?.modelVisible !== true) throw Error('这条消息发不出去。');
          const text = typeof clean.payload?.text === 'string' ? clean.payload.text.trim()
            : (clean.payload && Object.keys(clean.payload).length ? JSON.stringify(clean.payload) : '');
          if (!text || text.length > 20_000) throw Error('消息最多 20000 字。');
          run = () => surface.opts.onSend(text, clean);
        }
        await saveAudit('approved');
        check();
        const result = await run();
        if (needsConfirmation && this.folder === surface.folder && renderSeq === surface.renderSeq && result !== false) {
          if (!this.confirmed.has(surface)) this.confirmed.set(surface,new Set());
          this.confirmed.get(surface).add(type);
        }
        try { await saveAudit(result === false ? 'failed' : 'completed'); }
        catch {
          surface.error = '这次操作没记下来。';
          surface.paintStatus?.();
        }
        return result;
      } catch (error) {
        try { await saveAudit('failed'); } catch {}
        throw error;
      } finally { surface.busy = false; }
    }

    async receive(event) {
      const surface = this.windows.get(event.source);
      const data = event.data;
      if (!surface || event.origin !== 'null' || surface.folder !== this.folder || !data || typeof data !== 'object') return;
      if (data.type === 'ui4a:ready' && !surface.booting && !surface.initialized) {
        surface.booting = true;
        this.post(surface, 'ui4a:init', { capability: surface.capability });
        return;
      }
      if (data.surfaceId !== surface.id) return;
      if (data.type === 'ui4a:initialized' && surface.booting && !surface.initialized) {
        surface.initialized = true;
        clearTimeout(surface.startTimeout);
        surface.paintStatus();
        this.syncTheme(surface);
        this.syncCode(surface);
      } else if (data.type === 'ui4a:resize' && Number.isFinite(data.height)) {
        surface.frame.style.height = Math.min(2400, Math.max(32, Math.ceil(data.height))) + 'px';
      } else if (data.type === 'ui4a:rendered' && data.serial === surface.serial && surface.sent) {
        surface.renderSeq = data.serial;
        surface.error = '';
        surface.broken = false;
        surface.paintStatus();
      } else if (data.type === 'ui4a:render-error' && data.serial === surface.serial) {
        surface.renderSeq = 0;
        surface.broken = true;   // 画面显示不出来：这时才摆「看代码」
        surface.error = '画面显示不出来。';
        surface.detail = typeof data.message === 'string' ? data.message.slice(0, 500) : '';
        surface.paintStatus();
      } else if (data.type === 'ui4a:operation-error' && typeof data.message === 'string') {
        // 卡片自己的程序出错（比如按钮的代码碰上空值）：卡片上写一句中文，程序的原文只放在悬停里
        surface.error = data.program ? thisOf(surface.kind) + '出错了，刚才的操作可能没做完。' : data.message.slice(0, 180);
        surface.detail = data.program ? data.message.slice(0, 500) : '';
        surface.paintStatus();
      } else if (data.type === 'ui4a:escape') {
        surface.opts.onEscape?.();
      } else if (data.type === 'ui4a:snapshot-result' && surface.exportId && surface.exportId === data.id) {
        surface.exportId = null;
        try {
          const html = await staticPage(this.doc, data.snapshot, surface.kind);
          if (html && this.windows.get(event.source) === surface && this.folder === surface.folder) this.exportPage(surface, html);
        }
        catch (error) { surface.error = error.message; surface.paintStatus(); }
      } else if (data.type === 'ui4a:request' && surface.initialized && data.capability === surface.capability && Number.isSafeInteger(data.id) && data.id > surface.lastRequest) {
        surface.lastRequest = data.id;
        await this.request(surface, data);
      }
    }

    async request(surface, data) {
      try {
        const shut = surface.frame.parentNode === this.parking || !surface.frame.isConnected;
        if (shut && data.op !== 'state-set') throw Error('界面已经关闭。');   // 关掉前改的值照存
        const api = surface.opts.api ?? this.win.creator;
        const values = data.values;
        if (!values || typeof values !== 'object' || JSON.stringify(values).length > LIMIT + 8192) throw Error('请求太大或格式有误。');
        const { op } = data;
        let result;
        if (op === 'action') result = await this.action(surface, values, data.renderSeq);
        else if (op === 'read') result = await api.ui4a(op, { path: values.path, folder: surface.folder });
        else if (op === 'state-get' || op === 'state-set') {
          result = await api.ui4a(op, { scope: surface.scope, key: values.key, value: values.value, folder: surface.folder });
        } else throw Error('无法处理这个请求。');
        this.post(surface, 'ui4a:response', { id: data.id, result });
      } catch (error) {
        this.post(surface, 'ui4a:response', { id: data.id, error: String(error?.message || error).slice(0, 500) });
      }
    }

    exportPage(surface, html) {
      const url = this.win.URL.createObjectURL(new this.win.Blob([html], { type: 'text/html;charset=utf-8' }));
      const anchor = node(this.doc, 'a');
      anchor.href = url;
      anchor.download = (surface.opts.title || nameOf(surface.kind)).replace(/[\\/:*?"<>|]/g, '_') + '.html';
      this.doc.body.append(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => this.win.URL.revokeObjectURL(url), 30_000);
    }

    card(opts, data, index) {
      const kind = opts.kind || 'inline';
      const scope = kind === 'canvas' ? 'canvas:' + data.filename
        : opts.liveSeat ? liveScope(opts.liveSeat, opts.liveTurn, index)
          : JSON.stringify(['message', opts.messageId, index]);
      const key = JSON.stringify([opts.folder, scope]);
      let surface = this.surfaces.get(key);
      if (!surface && opts.fromLive) {
        const oldKey = JSON.stringify([opts.folder, liveScope(opts.fromLive.seat, opts.fromLive.turn, index)]);
        const streamed = this.surfaces.get(oldKey);
        if (streamed?.data.source.trim() && data.source.startsWith(streamed.data.source.trimEnd())) {
          this.surfaces.delete(oldKey);
          Object.assign(streamed, { key, scope });
          this.surfaces.set(key, streamed);
          surface = streamed;
          if (surface.initialized) this.post(surface, 'ui4a:state-scope');
        }
      }
      if (!surface) {
        const frame = node(this.doc, 'iframe', 'u4-frame');
        frame.setAttribute('sandbox', SANDBOX);
        frame.setAttribute('referrerpolicy', 'no-referrer');
        frame.src = FRAME;
        surface = {
          frame, key, scope, kind, folder: opts.folder, id: this.win.crypto.randomUUID(),
          capability: this.win.crypto.randomUUID() + this.win.crypto.randomUUID(), gestures: new Set(),
          mode: 'preview', serial: 0, lastRequest: 0,
        };
        this.surfaces.set(key, surface);
        surface.startTimeout = setTimeout(() => {
          if (surface.initialized || !surface.frame.isConnected) return;
          surface.broken = true;
          surface.error = thisOf(surface.kind) + '打不开。';
          surface.paintStatus();
        }, 12_000);
      }
      surface.opts = opts;
      surface.messageId = opts.messageId;
      surface.filename = data.filename;
      surface.data = data;
      surface.frame.title = opts.title || '交互卡片';

      const doc = this.doc;
      const card = node(doc, 'section', 'u4-card');
      const bar = node(doc, 'div', 'u4-bar');
      const status = node(doc, 'span', 'u4-title');
      status.setAttribute('role', 'status');
      const source = node(doc, 'pre', 'u4-source', data.source);
      const slot = node(doc, 'div', 'u4-slot');
      surface.slot = slot;
      const toggle = button(doc, '', () => {
        surface.mode = surface.mode === 'preview' ? 'source' : 'preview';
        this.invalidate(surface);
        paintMode();
        if (surface.mode === 'preview') this.syncCode(surface);
      });
      // 看代码：平时不摆（普通用户点开只看到一屏程序），画面显示不出来、或者已经在看代码时才出
      function paintMode() {
        const showingSource = surface.mode === 'source';
        source.hidden = !showingSource;
        slot.hidden = showingSource;
        toggle.textContent = showingSource ? '看画面' : '看代码';
        toggle.hidden = !showingSource && !surface.broken;
      }
      const error = node(doc, 'p', 'u4-error');
      surface.paintStatus = () => {
        status.textContent = data.complete ? opts.title || '交互卡片' : opts.streamEnded ? '没写完' : '生成中…';
        error.textContent = surface.error || '';
        error.title = surface.detail || '';
        error.hidden = !surface.error;
        download.disabled = !surface.initialized;
        paintMode();
      };
      const download = button(doc, '导出网页', () => {
        if (!surface.initialized) return;
        surface.exportId = this.win.crypto.randomUUID();
        this.post(surface, 'ui4a:snapshot', { id: surface.exportId });
      });
      bar.append(status, toggle, download);
      card.append(bar, error, slot, source);
      paintMode();
      surface.paintStatus();
      this.syncCode(surface);
      return card;
    }
  }

  function controller(doc) {
    if (!controllers.has(doc)) controllers.set(doc, new Controller(doc));
    return controllers.get(doc);
  }

  function renderMarkdownWithUi4a(doc, text, opts) {
    const markdown = opts.renderMarkdown ?? ((value) => doc.defaultView.CreatorMd.render(doc, value, opts.textWithRefs));
    const segments = Segments.parseSegments(String(text ?? ''));
    if (!opts.folder || !segments.some(segment => segment.kind === 'ui4a')) return markdown(text);
    const parent = doc.createDocumentFragment();
    const ui = controller(doc);
    let i = 0;
    for (const segment of segments) {
      if (segment.kind === 'markdown') parent.append(markdown(segment.text));
      else parent.append(ui.card(opts, { source: segment.code, complete: segment.complete }, i++));
    }
    return parent;
  }

  class Canvas {
    constructor({ page, toggle, ...opts }) {
      const doc = page.ownerDocument;
      this.opts = opts;
      this.ui = controller(doc);
      this.api = opts.api ?? doc.defaultView.creator;
      this.toggle = toggle;
      this.panel = node(doc, 'aside', 'u4-panel');
      this.panel.id = 'creator-canvas-panel';
      this.panel.hidden = true;
      this.panel.setAttribute('aria-label', '项目画布');
      this.select = node(doc, 'select', 'u4-select');
      this.select.setAttribute('aria-label', '选择画布');
      this.select.onchange = () => this.draw();
      this.empty = node(doc, 'p', 'u4-empty', '还没有画布。');
      this.content = node(doc, 'div', 'u4-panel-content');
      const header = node(doc, 'header', 'u4-bar');
      header.append(this.select, button(doc, '关闭', () => this.close()));
      this.panel.append(header, this.empty, this.content);
      page.append(this.panel);
      toggle.setAttribute('aria-controls', this.panel.id);
      toggle.setAttribute('aria-expanded', 'false');
      toggle.onclick = () => this.panel.hidden ? void this.open() : this.close();
      this.off = this.api.onUi4a(event => {
        if (event.type === 'canvases' && event.folder === this.folder) {
          this.generation++;
          this.update(event.canvases);
        }
      });
      this.generation = 0;
      this.keydown = event => { if (event.key === 'Escape' && !this.panel.hidden) this.close(); };
      doc.addEventListener('keydown', this.keydown);
    }

    setProject(folder) {
      if (folder === this.folder) return;
      this.close(false);
      this.generation++;
      this.folder = folder;
      this.ui.setProject(folder);
      this.update([]);
    }

    async open() {
      if (!this.folder) return;
      this.panel.hidden = false;
      this.toggle.setAttribute('aria-expanded', 'true');
      this.panel.querySelector('button').focus();
      if (this.canvases?.size) this.draw();
      const generation = ++this.generation;
      try {
        const canvases = await this.api.ui4a('list', { folder: this.folder });
        if (generation === this.generation) this.update(canvases);
      } catch {
        if (generation === this.generation) this.empty.textContent = '读不到画布列表。';
      }
    }

    close(focus = true) {
      if (this.panel.hidden) return;
      this.panel.hidden = true;
      for (const surface of this.ui.surfaces.values()) {
        if (this.content.contains(surface.frame)) this.ui.invalidate(surface);
      }
      this.generation++;
      this.toggle.setAttribute('aria-expanded', 'false');
      if (focus) this.toggle.focus();
    }

    update(canvases) {
      const previous = this.select.value;
      this.canvases = new Map(canvases.map(canvas => [canvas.path, canvas]));
      const doc = this.panel.ownerDocument;
      this.select.replaceChildren(...canvases.map(canvas => {
        const el = node(doc, 'option', '', canvas.name);
        el.value = canvas.path;
        return el;
      }));
      if (this.canvases.has(previous)) this.select.value = previous;
      this.select.hidden = !canvases.length;
      this.toggle.classList.toggle('hidden', !canvases.length && this.panel.hidden);   // 这个项目还没有画布就不放这个按钮；面板开着时不让按钮消失
      this.empty.hidden = !!canvases.length;
      this.empty.textContent = '还没有画布。';
      if (!this.panel.hidden || !canvases.length) this.draw();
    }

    draw() {
      const file = this.canvases.get(this.select.value);
      if (!file) { this.ui.replace(this.content); return; }
      const card = this.ui.card({ ...this.opts, folder: this.folder, kind: 'canvas', title: file.name, onEscape: () => this.close() },
        { source: file.source, filename: file.path, revision: file.revision, complete: true }, 0);
      this.ui.replace(this.content, card);
    }

    dispose() {
      this.setProject(null);
      this.off?.();
      this.panel.ownerDocument.removeEventListener('keydown', this.keydown);
      this.toggle.onclick = null;
      this.panel.remove();
    }
  }

  return { Canvas, controller, renderMarkdownWithUi4a, stripNoAI: Contract.scrub, modelAction };
});
