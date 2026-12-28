'use strict';
// 内置浏览器的驱动（主进程这边）：成员经 plugins/browser 能做的几种固定动作，都在这里经 Chromium 调试协议做，只挂在网页那一个 webContents 上。
// 不给「在页面里跑一段脚本」「读 Cookie / 存储」这类动作：给了就等于把登录信息交出去。页面里要跑的几段固定脚本都在一个单独的世界（isolated world）里跑，
// 网页自己的脚本看不到、改不了它们。点和输入用协议发真的鼠标、键盘事件，不用脚本的 click()。
// 认「公开发布」的按钮也在这里（publishLike），放在主进程，不放在插件里：成员绕开插件就拿不到管道的钥匙，所以躲不过这一道。

const MAX_ITEMS = 300, MAX_TEXT = 3000, NAME_MAX = 60;

// 在页面里收「能点能填的东西」：按钮、链接、输入框、下拉、勾选、文件选择框，带点击事件或手形光标的块（抖音的下拉是 div）。
// 只回名字、类型和看得见的值；密码框只说是密码框，不回值。元素本身留在这个世界的 window.__v 里，同一次动作里再取。
const COLLECT = `(() => {
  const NAME_MAX = ${NAME_MAX}, MAX_ITEMS = ${MAX_ITEMS};
  const clip = s => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, NAME_MAX);
  const sel = 'a[href],button,input,textarea,select,[contenteditable=""],[contenteditable="true"],[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],[role=option],[role=menuitem],[role=combobox],[role=textbox],[role=switch],[onclick],[tabindex]';
  const seen = new Set(), out = [], els = [];
  const shown = el => { const r = el.getBoundingClientRect(); if (r.width < 1 || r.height < 1) return false; const s = getComputedStyle(el); return s.visibility !== 'hidden' && s.display !== 'none' && Number(s.opacity) > 0.02; };
  const labelOf = el => { if (el.labels && el.labels[0]) return el.labels[0].innerText; const l = el.closest('label'); return l ? l.innerText : ''; };
  const kindOf = el => { const t = el.tagName.toLowerCase(), r = (el.getAttribute('role') || '').toLowerCase(), ty = (el.getAttribute('type') || '').toLowerCase();
    if (t === 'input') return ty === 'file' ? 'file' : ty === 'password' ? 'password' : ['checkbox', 'radio'].includes(ty) ? ty : ['submit', 'button', 'reset', 'image'].includes(ty) ? 'button' : 'input';
    if (t === 'textarea' || el.isContentEditable || r === 'textbox') return 'input';
    if (t === 'select' || r === 'combobox') return 'select';
    if (t === 'a') return 'link'; if (t === 'button') return 'button';
    return r || 'clickable'; };
  const add = el => { if (seen.has(el) || out.length >= MAX_ITEMS) return; seen.add(el); let kind = kindOf(el);
    const field = el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT';
    const name = clip(el.getAttribute('aria-label') || (field ? labelOf(el) || el.getAttribute('placeholder') : '') || el.innerText || el.getAttribute('title') || el.getAttribute('placeholder') || (kind === 'button' ? el.value : '') || el.getAttribute('alt') || ((el.querySelector && el.querySelector('img[alt]')) || {alt: ''}).alt || el.getAttribute('name'));
    let value = '';
    // 密码框点了「显示密码」会变成文字框：照名字和自动填写的标记认出来，一样不给值
    const secret = /password|passwd|pwd|密码|口令|验证码|otp/i.test([el.getAttribute('autocomplete'), el.getAttribute('name'), el.id, el.getAttribute('placeholder')].join(' '));
    if (kind === 'input' && secret) kind = 'password';
    if (kind === 'input') value = clip(el.isContentEditable ? el.innerText : el.value);
    else if (kind === 'select') value = clip(el.selectedOptions && el.selectedOptions[0] ? el.selectedOptions[0].text : '');
    const item = {kind, name}; if (value) item.value = value;
    if (kind === 'checkbox' || kind === 'radio') item.checked = !!el.checked;
    if (el.disabled) item.disabled = true;
    out.push(item); els.push(el); };
  for (const el of document.querySelectorAll(sel)) { if (el.matches('input[type=hidden]')) continue; if (el.matches('input[type=file]') || shown(el)) add(el); }
  // 带手形光标的块：只要最外面那一层，里面的字和图标不再单列
  for (const el of document.querySelectorAll('div,span,li,p,img,svg')) {
    if (out.length >= MAX_ITEMS) break;
    if (seen.has(el) || !shown(el) || getComputedStyle(el).cursor !== 'pointer') continue;
    const up = el.parentElement; if (up && getComputedStyle(up).cursor === 'pointer') continue;
    if (el.closest('a[href],button,[role=button],label')) continue;
    add(el); }
  window.__v = els;
  const text = String(document.body ? document.body.innerText : '').replace(/\\n{3,}/g, '\\n\\n').slice(0, ${MAX_TEXT});
  const login = !!document.querySelector('input[type=password]') || /扫码登录|手机号登录|验证码登录|登录后/.test(text);
  return {title: document.title.slice(0, 120), items: out, text, login};
})()`;

// 一个元素在「会不会发出去」这件事上看起来是什么：它自己（或它所在的按钮、链接），再加上往外几层带点击事件、手形光标、按钮角色的元素
// （点里面的字、图标，事件会冒泡到外层）。外层只看名字短的（20 个字以内），整块表单那种大容器的字不算。
// 名字依次取 aria-label、按钮的 value、文字、title、alt，没有字就看里面的图片 alt（只有图标的按钮）。
const DESCRIBE = `function () {
  const norm = s => String(s || '').replace(/\\s+/g, ' ').trim();
  const BTN = 'button,a[href],[role=button],[role=link],[role=menuitem],input[type=submit],input[type=button],input[type=image]';
  const nameOf = (e, max) => {
    let n = e.getAttribute('aria-label') || (e.tagName === 'INPUT' ? e.value || e.getAttribute('alt') : '') || e.innerText || e.getAttribute('title') || e.getAttribute('alt') || '';
    if (!norm(n) && e.querySelector) { const g = e.querySelector('img[alt],[aria-label],[title]'); if (g) n = g.getAttribute('alt') || g.getAttribute('aria-label') || g.getAttribute('title'); }
    return norm(n).slice(0, max); };
  const kindOf = e => { const t = e.tagName.toLowerCase(), ty = (e.getAttribute('type') || '').toLowerCase(), r = (e.getAttribute('role') || '').toLowerCase();
    if (t === 'label') { const c = e.querySelector('input[type=radio],input[type=checkbox]'); if (c) return c.type.toLowerCase(); }
    return t === 'input' ? (['checkbox', 'radio'].includes(ty) ? ty : ty === 'file' ? 'file' : ty === 'password' ? 'password' : ['submit', 'button', 'image', 'reset'].includes(ty) ? 'button' : 'input')
      : t === 'button' ? 'button' : t === 'a' ? 'link' : t === 'select' ? 'select' : t === 'option' ? 'option' : r || 'clickable'; };
  const box = this.closest ? (this.closest(BTN) || this) : this;
  const lab = this.closest && this.closest('label');
  const inLabel = box === this && !this.matches(BTN) && !!lab && !!lab.querySelector('input[type=radio],input[type=checkbox]');
  const out = [{kind: kindOf(box), name: nameOf(box, 80), inLabel, first: true}];
  for (let e = box.parentElement, i = 0; e && e !== document.body && i < 8; e = e.parentElement, i++) {
    if (!(e.matches(BTN + ',[onclick],[tabindex]') || getComputedStyle(e).cursor === 'pointer')) continue;
    const n = nameOf(e, 200); if (n.length > 20) continue;
    out.push({kind: kindOf(e), name: n});
  }
  return out;
}`;

// 要按 Enter 时：回车会让哪些东西动起来。焦点在按钮、链接、带点击的块上，看它；在表单里，看表单里所有按钮（隐式提交按的是第一个，
// 名单里哪个都可能）；单行输入框不在表单里、多行输入框、可编辑块，页面脚本可能拿回车当提交，认不出就当要问。
const ENTER_TARGET = `(() => {
  const f = document.activeElement;
  if (!f || f === document.body || f === document.documentElement) return {safe: true};
  const t = f.tagName.toLowerCase(), ty = (f.type || '').toLowerCase();
  const form = f.form || (f.closest && f.closest('form'));
  const els = form ? Array.from(form.querySelectorAll('button,input[type=submit],input[type=image],[role=button]')) : [];
  if (t === 'textarea' || f.isContentEditable) return {unknown: true};
  // 认得出是搜索框（类型、角色、所在的搜索区、名字里写着搜索）又不在表单里：回车是搜，不是发
  const search = ty === 'search' || (f.getAttribute('role') || '') === 'searchbox' || !!(f.closest && f.closest('[role=search]')) ||
    /搜索|查找|search/i.test([f.getAttribute('placeholder'), f.getAttribute('aria-label'), f.getAttribute('name'), f.id].join(' '));
  if (t === 'input' && !['checkbox', 'radio', 'file', 'submit', 'button', 'image', 'reset'].includes(ty) && !form) return search ? {safe: true} : {unknown: true};
  if (!(t === 'input' && !['submit', 'button', 'image'].includes(ty))) els.unshift(f);
  if (form && !els.length) return {unknown: true};   // 表单里一个按钮都没有：回车照样提交，提交去哪认不出
  window.__enter = els;
  return {count: els.length};
})()`;

// 认发布按钮：名单在 presets/browser_publish.json。名字去掉所有空白再比（「发 布」）。
// 排除只按元素类型（单选、勾选、标签页、下拉选项、输入框是在选方式或填字，不是发出去）和几个明显不会发出去的字。
// 主要发布平台（strict_hosts）上更严：最里面那个按钮、链接、可点的块没有名字（只有图标），或名字里有「确定、完成、发送」这类字，也算。
function publishLike(info, rules, host) {
  if (!info || typeof info.name !== 'string') return false;
  if (info.inLabel || (rules.skip_kinds || []).includes(info.kind)) return false;
  const name = info.name.replace(/\s+/g, '').toLowerCase();
  const has = list => (list || []).some(w => name.includes(String(w).replace(/\s+/g, '').toLowerCase()));
  if (has(rules.words)) return !has(rules.skip_words);
  if (!info.first || !(rules.strict_hosts || []).includes(String(host || '').toLowerCase())) return false;
  if (!['button', 'link', 'clickable', 'menuitem'].includes(info.kind)) return false;
  return !name || has(rules.strict_words);
}
// 一串里（它自己和外面几层）有一个像发布就算
function publishAny(chain, rules, host) { return (Array.isArray(chain) ? chain : [chain]).some(x => publishLike(x, rules, host)); }

const KEYS = {Enter: [13, '\r'], Tab: [9, ''], Escape: [27, ''], ArrowUp: [38, ''], ArrowDown: [40, ''], ArrowLeft: [37, ''], ArrowRight: [39, ''], PageUp: [33, ''], PageDown: [34, '']};
const ALIAS = {enter: 'Enter', tab: 'Tab', esc: 'Escape', escape: 'Escape', up: 'ArrowUp', down: 'ArrowDown', left: 'ArrowLeft', right: 'ArrowRight', pageup: 'PageUp', pagedown: 'PageDown'};
const sleep = ms => new Promise(ok => setTimeout(ok, ms));

// 在隔离世界里给文件和焦点对象编号，正文按完整值比。只把截短的预览送给界面。
function capture(selectors, enter) {
  const ids = window.__draftIds || (window.__draftIds = new WeakMap());
  const id = obj => {
    if (!ids.has(obj)) ids.set(obj, ++window.__draftSerial);
    return ids.get(obj);
  };
  if (!window.__draftSerial) window.__draftSerial = 1;
  const visible = e => !!e.getClientRects().length && getComputedStyle(e).visibility === 'visible';
  const accounts = [...new Set(selectors.flatMap(s => [...document.querySelectorAll(s)]).filter(visible)
    .map(e => [e.innerText.trim(), e.dataset.uid || e.dataset.accountId || e.dataset.account || ''])
    .filter(a => a[0]).map(a => JSON.stringify(a)))];
  const account = accounts.length === 1 ? JSON.parse(accounts[0])[0] : '';
  const fields = [], summary = [], titles = [], videos = [];
  for (const e of document.querySelectorAll('input,textarea,select,[contenteditable],[role=textbox],video,[data-draft-id]')) {
    const name = e.getAttribute('aria-label') || e.labels?.[0]?.innerText || e.placeholder || e.name || '';
    if (/password|passwd|pwd|密码|口令|验证码|otp/i.test([name,e.type,e.autocomplete,e.id,e.name].join(' '))) continue;
    if (e.type === 'file') {
      for (const f of e.files) {
        fields.push([id(f),f.name,f.size,f.lastModified]);
        if (/^video\//i.test(f.type) || /\.(mp4|mov|webm|mkv|m4v)$/i.test(f.name)) videos.push(f.name);
        summary.push({name:name || '文件',value:f.name.slice(0,80)});
      }
    } else if (e.tagName === 'VIDEO') fields.push([e.currentSrc,e.src,e.poster]);
    else if (e.hasAttribute('data-draft-id')) fields.push([e.dataset.draftId,e.innerText]);
    else if (visible(e) && !['button','submit','reset','image'].includes(e.type)) {
      const value = e.value ?? e.innerText;
      fields.push([name,value,e.checked]);
      if (/标题|^title$/i.test(name) && value) titles.push(value);
      if (value && ['text','textarea','search',undefined].includes(e.type))
        summary.push({name:name.slice(0,40),value:value.slice(0,80)});
    }
  }
  const focus = enter ? [document.activeElement,...(document.activeElement.form?.elements || [])]
    .map(e => [id(e), e.type === 'password' ? '' : e.innerText, e.formAction]) : null;
  return {key:JSON.stringify([location.href,accounts,fields,focus]),account,summary:summary.slice(0,5),
    title:titles.length===1 ? titles[0] : '', video:videos.length===1 ? videos[0] : ''};
}

// 按钮的样子写成一串，点之前比两次一样不一样。窗口交回来的对象里几项的先后会变，所以挑出来照固定的先后排，不拿整个对象写成的字串比
const flatten = list => JSON.stringify(list.map(x => [x.kind, x.name, !!x.inLabel, !!x.first]));

class Drive {
  constructor(wc) { this.wc = wc; this.refs = []; this.page = 0; }
  async cdp(method, params) {
    const d = this.wc.debugger;
    if (!d.isAttached()) d.attach('1.3');
    return d.sendCommand(method, params || {});
  }
  // 每个动作在一个新开的单独世界里跑：网页的脚本碰不到这几段
  async world() {
    const tree = await this.cdp('Page.getFrameTree');
    const got = await this.cdp('Page.createIsolatedWorld', {frameId: tree.frameTree.frame.id, worldName: 'viola'});
    return got.executionContextId;
  }
  async evaluate(expression, ctx) {
    const r = await this.cdp('Runtime.evaluate', {expression, contextId: ctx, returnByValue: true, awaitPromise: true});
    if (r.exceptionDetails) throw Error('页面里出了错');
    return r.result.value;
  }
  // 看这一页：编号从 1 起，只在下一次 look 之前有效
  async look() {
    const ctx = await this.world();
    const got = await this.evaluate(COLLECT, ctx);
    const arr = await this.cdp('Runtime.evaluate', {expression: 'window.__v', contextId: ctx, objectGroup: 'viola'});
    const props = await this.cdp('Runtime.getProperties', {objectId: arr.result.objectId, ownProperties: true});
    let refs;
    try { refs = await this.describeAll(props); }
    finally { await this.cdp('Runtime.releaseObjectGroup', {objectGroup: 'viola'}).catch(() => {}); }
    this.refs = refs; this.page = this.wc.getURL();
    return {title: got.title, url: this.wc.getURL(), items: got.items, text: got.text, login: got.login};
  }
  // 编号对应的元素：页面换了、元素不在了都算过期
  async node(ref) {
    const i = Number(ref) - 1;
    if (!Number.isInteger(i) || i < 0 || i >= this.refs.length || this.refs[i] == null || this.page !== this.wc.getURL()) throw Object.assign(Error('stale'), {code: 'stale'});
    const ctx = await this.world();
    let obj;
    try { obj = await this.cdp('DOM.resolveNode', {backendNodeId: this.refs[i], executionContextId: ctx}); } catch (e) { throw Object.assign(Error('stale'), {code: 'stale'}); }
    const on = await this.call(obj.object.objectId, 'function () { return this.isConnected; }');
    if (!on) throw Object.assign(Error('stale'), {code: 'stale'});
    return {objectId: obj.object.objectId, backendNodeId: this.refs[i], ctx};
  }
  async call(objectId, fn) {
    const r = await this.cdp('Runtime.callFunctionOn', {objectId, functionDeclaration: fn, returnByValue: true, awaitPromise: true});
    if (r.exceptionDetails) throw Error('页面里出了错');
    return r.result.value;
  }
  // 点之前先瞄：滚到它、算出正中间、看正中间实际是哪个元素（编号是个大容器，正中间是发布按钮，真鼠标点到的是按钮）。
  // 回它自己和正中间那个元素各自的一串名字，发布闸两样都看；正中间那个像发布时，卡上替用户点的也是它
  async aim(ref) {
    const n = await this.node(ref);
    const at = await this.call(n.objectId, `function () {
      this.scrollIntoView({block: 'center', inline: 'center'});
      const r = this.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
      const hit = document.elementFromPoint(x, y);
      const lab = this.closest('label');
      window.__h = hit;
      // 点下去会牵动的一串：正中间那个和编号那个，各自往外一层层到 body（不算占了大半屏的大容器），给一次放行核对用
      const vw = innerWidth * innerHeight, chain = [];
      for (const s of [hit, this]) for (let e = s; e && e !== document.body && e !== document.documentElement && chain.length < 40; e = e.parentElement) {
        const b = e.getBoundingClientRect(); if (b.width * b.height > vw / 4) break; chain.push(e); }
      window.__hc = chain;
      return {x, y, hit: !!hit && (hit === this || this.contains(hit) || (lab && lab.contains(hit))), self: (${DESCRIBE}).call(this), under: hit ? (${DESCRIBE}).call(hit) : []};
    }`);
    if (!at.hit) throw Object.assign(Error('covered'), {code: 'covered'});
    const h = await this.cdp('Runtime.evaluate', {expression: 'window.__h', contextId: n.ctx});
    at.underNode = h.result.objectId ? (await this.cdp('DOM.describeNode', {objectId: h.result.objectId})).node.backendNodeId : null;
    at.objectId = n.objectId; at.node = n.backendNodeId; at.ctx = n.ctx;
    return at;
  }
  // aim 记下的那一串元素的编号。一次放行要求这一串里没有一个是用户同意前就在页面上的：发布按钮正中间是普通文字（不在 nodeIds 的名单里）时，
  // 也认得出外层那个按钮原来就在。读不出来就抛错，调用方当不放行
  async chainIds(at) {
    const arr = await this.cdp('Runtime.evaluate', {expression: 'window.__hc', contextId: at.ctx, objectGroup: 'viola-hc'});
    if (!arr.result || !arr.result.objectId) throw Error('chain');
    const props = await this.cdp('Runtime.getProperties', {objectId: arr.result.objectId, ownProperties: true});
    const ids = [];
    for (const p of props.result) if (/^\d+$/.test(p.name) && p.value && p.value.objectId) ids.push((await this.cdp('DOM.describeNode', {objectId: p.value.objectId})).node.backendNodeId);
    await this.cdp('Runtime.releaseObjectGroup', {objectGroup: 'viola-hc'}).catch(() => {});
    if (!ids.length) throw Error('chain');
    return ids;
  }
  // 要按 Enter 时回车会让哪些东西动起来：{safe}、{unknown}，或者每个可能被按到的元素的一串名字
  async enterTarget() {
    const ctx = await this.world();
    const got = await this.evaluate(ENTER_TARGET, ctx);
    if (got.safe || got.unknown) return got;
    const arr = await this.cdp('Runtime.evaluate', {expression: 'window.__enter', contextId: ctx, objectGroup: 'viola'});
    const props = await this.cdp('Runtime.getProperties', {objectId: arr.result.objectId, ownProperties: true});
    const chains = [];
    for (const q of props.result) if (/^\d+$/.test(q.name) && q.value && q.value.objectId) chains.push(await this.call(q.value.objectId, DESCRIBE));
    await this.cdp('Runtime.releaseObjectGroup', {objectGroup: 'viola'}).catch(() => {});
    return {chains};
  }
  // 按一下：先发真的鼠标事件；窗口收起来时 Chromium 不收鼠标，这个元素没收到点击就在页面里补一次 click()。
  // 点了马上跳页的按钮、链接，旧页面已经没了，查不了「收到没有」：那就是点到了，不再补
  async press(objectId, at) {
    await this.call(objectId, 'function () { window.__vc = false; this.addEventListener("click", () => { window.__vc = true; }, {once: true, capture: true}); return true; }');
    await this.mouse(at.x, at.y);
    await sleep(120);
    let got = true;
    try { got = await this.call(objectId, 'function () { return window.__vc === true || !this.isConnected; }'); } catch (e) { got = true; }
    if (!got) { try { await this.call(objectId, 'function () { this.click(); return true; }'); } catch (e) { /* 页面在换：已经点到了 */ } }
  }
  async mouse(x, y) {
    await this.cdp('Input.dispatchMouseEvent', {type: 'mouseMoved', x, y});
    await this.cdp('Input.dispatchMouseEvent', {type: 'mousePressed', x, y, button: 'left', clickCount: 1});
    await this.cdp('Input.dispatchMouseEvent', {type: 'mouseReleased', x, y, button: 'left', clickCount: 1});
  }
  // 填字：先清空再输入。密码框不填
  async type(ref, text) {
    const n = await this.node(ref);
    const kind = await this.call(n.objectId, `function () {
      if (this.tagName === 'INPUT' && (this.type || '').toLowerCase() === 'password') return 'password';
      if (/password|passwd|pwd|密码|口令|验证码|otp/i.test([this.getAttribute('autocomplete'), this.getAttribute('name'), this.id, this.getAttribute('placeholder')].join(' '))) return 'password';
      this.scrollIntoView({block: 'center'}); this.focus();
      if (this.isContentEditable) { const r = document.createRange(); r.selectNodeContents(this); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return 'rich'; }
      if (typeof this.select === 'function') { this.select(); return 'plain'; }
      return 'other';
    }`);
    if (kind === 'password') throw Object.assign(Error('password'), {code: 'password'});
    if (kind === 'other') throw Object.assign(Error('not-input'), {code: 'not-input'});
    if (text) {
      await this.cdp('Input.insertText', {text});
      // 窗口没在前面时有的页面收不到输入法那条路：没填进去就换成编辑命令再填一次
      const want = JSON.stringify(text);
      const inside = await this.call(n.objectId, `function () { return String(this.isContentEditable ? this.innerText : this.value).includes(${want}); }`);
      if (!inside) await this.call(n.objectId, `function () { this.focus(); document.execCommand('selectAll'); document.execCommand('insertText', false, ${JSON.stringify(text)}); return true; }`);
    }
    else await this.cdp('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Delete', code: 'Delete', windowsVirtualKeyCode: 46}).then(() => this.cdp('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Delete', code: 'Delete', windowsVirtualKeyCode: 46}));
    return true;
  }
  // 往文件选择框放文件。编号是外面那层「点击上传」的块时，找它里面的文件选择框
  async upload(ref, file) {
    const n = await this.node(ref);
    const ok = await this.call(n.objectId, `function () {
      if (this.tagName === 'INPUT' && (this.type || '').toLowerCase() === 'file') { window.__f = this; return true; }
      const f = this.querySelector && this.querySelector('input[type=file]'); if (f) { window.__f = f; return true; } return false; }`);
    if (!ok) throw Object.assign(Error('not-file'), {code: 'not-file'});
    const f = await this.cdp('Runtime.evaluate', {expression: 'window.__f', contextId: n.ctx});
    await this.cdp('DOM.setFileInputFiles', {files: [file], objectId: f.result.objectId});
    return true;
  }
  async key(name) {
    const k = ALIAS[String(name || '').toLowerCase()] || name;
    if (!KEYS[k]) throw Object.assign(Error('key'), {code: 'key'});
    const [code, text] = KEYS[k];
    await this.cdp('Input.dispatchKeyEvent', {type: 'rawKeyDown', key: k, code: k, windowsVirtualKeyCode: code});
    if (text) await this.cdp('Input.dispatchKeyEvent', {type: 'char', key: k, text, unmodifiedText: text});
    await this.cdp('Input.dispatchKeyEvent', {type: 'keyUp', key: k, code: k, windowsVirtualKeyCode: code});
    return k;
  }
  async scroll(down) { const ctx = await this.world(); await this.evaluate(`window.scrollBy(0, ${down ? 1 : -1} * Math.round(innerHeight * 0.85))`, ctx); }
  // 等页面上出现这几个字，最多 60 秒
  async wait(text, secs) {
    const until = Date.now() + Math.min(60, Math.max(1, secs || 20)) * 1000;
    while (Date.now() < until) {
      try { const ctx = await this.world(); if (await this.evaluate(`String(document.body ? document.body.innerText : '').includes(${JSON.stringify(String(text))})`, ctx)) return true; } catch (e) { /* 页面正在换 */ }
      await sleep(300);
    }
    return false;
  }
  // 截图：窗口收起来时页面没有显示面，第一次取常报错或交回空图，所以不带 stayHidden。
  // 报错或空图就隔一会儿再取，最多五次；还是空的就说没做成，不交回空文件
  async shot() {
    for (let i = 0; i < 5; i++) {
      const img = await Promise.race([this.wc.capturePage().catch(() => null), sleep(4000).then(() => null)]);
      if (img && !img.isEmpty()) return img.toPNG().toString('base64');
      await sleep(400);
    }
    throw Object.assign(Error('shot'), {code: 'error'});
  }
  async draft(selectors, enter) {
    const ctx = await this.world();
    return this.evaluate(`(${capture})(${JSON.stringify(selectors)},${!!enter})`, ctx);
  }
  async clickNode(backendNodeId, rules, host, draft, selectors, button) {
    const ctx = await this.world();
    const obj = await this.cdp('DOM.resolveNode', {backendNodeId, executionContextId: ctx});
    const target = obj.object.objectId;
    const chain = await this.call(target, DESCRIBE);
    if (!publishAny(chain, rules, host) || (chain[0]?.name || '') !== button) return false;
    return this.call(target, `function () {
      if (!this.isConnected || this.disabled) return false;
      this.scrollIntoView({block:'center'});
      const r = this.getBoundingClientRect(), hit = document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
      if (!(hit === this || this.contains(hit))) return false;
      if ((${flatten})((${DESCRIBE}).call(this)) !== ${JSON.stringify(flatten(chain))}) return false;
      if ((${capture})(${JSON.stringify(selectors)},false).key !== ${JSON.stringify(draft.key)}) return false;
      this.click(); return true;
    }`);
  }
  // 枚举页面上可见的控件。新出现的按钮也要单独确认。
  async describeAll(props) {
    const rows = props.result.filter(p => /^\d+$/.test(p.name) && p.value && p.value.objectId);
    const refs = [];
    for (let i = 0; i < rows.length; i += 32) {
      await Promise.all(rows.slice(i, i + 32).map(async p => {
        const {node} = await this.cdp('DOM.describeNode', {objectId:p.value.objectId});
        if (!node || !Number.isInteger(node.backendNodeId)) throw Error('stale');
        refs[Number(p.name)] = node.backendNodeId;
      }));
    }
    return refs;
  }
  async nodeIds() {
    const ctx = await this.world();
    const arr = await this.cdp('Runtime.evaluate', {expression: `Array.from(new Set(Array.from(document.querySelectorAll('button,a[href],input[type=submit],input[type=button],input[type=image],[role=button],[role=link],[role=menuitem],[onclick],[tabindex]')).concat(Array.from(document.querySelectorAll('div,span,li,p,img,svg')).filter(e => getComputedStyle(e).cursor === 'pointer')))).filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width >= 1 && r.height >= 1 && s.visibility !== 'hidden' && s.display !== 'none'; }).slice(0, 2001)`, contextId: ctx, objectGroup: 'viola-ids'});
    try {
      const props = await this.cdp('Runtime.getProperties', {objectId: arr.result.objectId, ownProperties: true});
      if (props.result.length > 2001) return null;
      return new Set(await this.describeAll(props));
    } finally { await this.cdp('Runtime.releaseObjectGroup', {objectGroup: 'viola-ids'}).catch(() => {}); }
  }
  forget() { this.refs = []; this.page = 0; }
}

module.exports = {Drive, publishLike, publishAny, KEYS};
