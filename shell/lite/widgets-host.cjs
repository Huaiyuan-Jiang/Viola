// 首页小组件的主进程一半：读出要放在首页的小组件、装载前自己再查一遍、去掉一个、拦小组件框的导航。规矩在 plugins/widget/标准.md。
// 小组件有两处来：软件自带的（lite/widgets/，进度看板），成员用 `widget put` 放进用户文件夹（核心的用户目录）里 小组件/ 的。
// 后一处只有软件自己的插件写得进去（项目里的成员写不到用户文件夹），但这里不信插件查过：每次读出来都照 标准.json 再查一遍，不合的不给页面。
// 页面拿到的只有小组件自己的四个文件的字；它们在 lite/widget-frame.html 的沙盒框里跑，这里另外拦那个框的一切导航（框自己换页能把数据带出去）。
'use strict';
const fs = require('node:fs'), path = require('node:path');

const RULES_FILE = path.join(__dirname, '..', '..', 'plugins', 'widget', '标准.json');
const BUILTIN = path.join(__dirname, 'widgets');
// 小组件框的地址：软件自己的协议（和 ui4a 的 creator-ui4a:// 同一个做法），不用 file://。沙盒框没有来处，从 file:// 加载时脚本跑不起来（会整块白）；
// 走协议时框的 CSP 也由这里放在响应头里给
const SCHEME = {scheme: 'creator-widget', privileges: {standard: true, secure: true}};
const FRAME_URL = 'creator-widget://frame/frame.html';
const FRAME_FILE = path.join(__dirname, 'widget-frame.html');
const FRAME = FRAME_URL;
const DIR = '小组件';

let cached = null;
function rules() { if (!cached) cached = JSON.parse(fs.readFileSync(RULES_FILE, 'utf8')); return cached; }

// 一个小组件文件夹里的文件：只认 标准.json 里列的几个名字，只认普通文件（不认链接、子文件夹、别的文件），不超过各自的上限
function readDir(dir, R = rules()) {
  let st; try { st = fs.lstatSync(dir); } catch { throw Error('找不到这个小组件的文件夹。'); }
  if (!st.isDirectory() || st.isSymbolicLink()) throw Error('小组件要是一个普通文件夹。');
  const files = {};
  for (const name of fs.readdirSync(dir)) {
    const spec = Object.hasOwn(R.files, name) && R.files[name];
    if (!spec) throw Error('小组件文件夹里只能有 ' + Object.keys(R.files).join('、') + '，多了「' + name + '」。');
    const f = path.join(dir, name), s = fs.lstatSync(f);
    if (!s.isFile() || s.isSymbolicLink() || s.nlink > 1) throw Error('「' + name + '」要是普通文件。');
    if (s.size > spec.max) throw Error('「' + name + '」太大了，最多 ' + spec.max + ' 字节。');
    files[name] = fs.readFileSync(f, 'utf8');
  }
  return files;
}

// 照 标准.json 查一个小组件（files：文件名 → 文字）。回 {ok, why:[…], spec}；why 是给做的人看的原因
function check(files, R = rules()) {
  const why = [];
  for (const [name, spec] of Object.entries(R.files)) {
    if (spec.need && typeof files[name] !== 'string') why.push('少了 ' + name + '。');
    if (typeof files[name] === 'string' && Buffer.byteLength(files[name]) > spec.max) why.push(name + ' 太大了，最多 ' + spec.max + ' 字节。');
  }
  for (const name of Object.keys(files)) if (!Object.hasOwn(R.files, name)) why.push('不认识的文件 ' + name + '。');
  let spec = null;
  if (typeof files['widget.json'] === 'string') {
    let parsed = false;
    try { spec = JSON.parse(files['widget.json'].replace(/^﻿/, '')); parsed = true; } catch { why.push('widget.json 不是合格的 JSON。'); }
    // 写成 null、数字、列表都不收（null 原来会漏过去）
    if (parsed && (spec === null || typeof spec !== 'object' || Array.isArray(spec))) { why.push('widget.json 要是一个对象。'); spec = null; }
  }
  if (spec) {
    const allowed = ['standard', 'id', 'name', 'size', 'data', 'actions', 'about'];
    for (const k of Object.keys(spec)) if (!allowed.includes(k)) why.push('widget.json 里不认识「' + k + '」。');
    if (spec.standard !== R.standard) why.push('widget.json 的 standard 要写 ' + R.standard + '。');
    if (typeof spec.id !== 'string' || !new RegExp(R.id).test(spec.id)) why.push('id 要是小写英文字母开头、2 到 32 个小写字母数字或减号。');
    if (typeof spec.name !== 'string' || !spec.name.trim() || [...spec.name].length > R.name_max) why.push('name 要写 1 到 ' + R.name_max + ' 个字。');
    if (typeof spec.size !== 'string' || !Object.hasOwn(R.sizes, spec.size)) why.push('size 只能是 ' + Object.keys(R.sizes).join('、') + '。');
    for (const [k, table, what] of [['data', R.data, '数据'], ['actions', R.actions, '动作']]) {
      const v = spec[k] === undefined ? [] : spec[k];
      if (!Array.isArray(v) || v.some(x => typeof x !== 'string')) { why.push(k + ' 要是一个列表。'); continue; }
      for (const x of v) if (!Object.hasOwn(table, x)) why.push('没有叫「' + x + '」的' + what + '，能用的：' + Object.keys(table).join('、') + '。');
    }
    if (spec.about !== undefined && (typeof spec.about !== 'string' || [...spec.about].length > 200)) why.push('about 最多 200 个字。');
  }
  for (const [name, text] of Object.entries(files)) {
    if (typeof text !== 'string') continue;
    for (const b of [...(R.banned.all || []), ...(R.banned[name] || [])]) {
      if (new RegExp(b.re, name === 'view.html' ? 'i' : '').test(text)) why.push(name + '：' + b.why + '。');
    }
  }
  return {ok: why.length === 0, why: [...new Set(why)], spec: why.length ? null : spec};
}

function load(dir, builtin, R) {
  const files = readDir(dir, R), r = check(files, R);
  if (!r.ok) return {id: path.basename(dir), bad: r.why};
  const s = r.spec;
  return {id: s.id, name: s.name.trim(), size: s.size, data: s.data || [], actions: s.actions || [], builtin,
    html: files['view.html'], css: files['view.css'] || '', js: files['view.js'] || '', at: builtin ? 0 : fs.statSync(path.join(dir, 'widget.json')).mtimeMs};
}

// 首页要的全部：自带的在前；成员做的按放进来的先后，最多 R.most 个；文件夹名要和 id 一样（插件放的时候就这样放）
function list(root, R = rules()) {
  const widgets = [], bad = [];
  const scan = (base, builtin) => {
    let names = []; try { names = fs.readdirSync(base, {withFileTypes: true}).filter(d => d.isDirectory() && !d.name.startsWith('.')).map(d => d.name).sort(); } catch { return; }
    for (const n of names) {
      let w; try { w = load(path.join(base, n), builtin, R); } catch (e) { w = {id: n, bad: [String(e.message || e)]}; }
      if (!w.bad && w.id !== n) w = {id: n, bad: ['文件夹名要和 widget.json 的 id 一样。']};
      if (w.bad) bad.push(w); else widgets.push(w);
    }
  };
  scan(BUILTIN, true);
  if (root) scan(root, false);
  const mine = widgets.filter(w => !w.builtin).sort((a, b) => a.at - b.at).slice(0, R.most);
  const seen = new Set();
  return {widgets: [...widgets.filter(w => w.builtin), ...mine].filter(w => !seen.has(w.id) && seen.add(w.id)), bad};
}

// 去掉一个成员做的小组件（自带的去不掉）：只删 小组件/<id>/ 这一层里的普通文件和这个文件夹本身
function remove(root, id, R = rules()) {
  if (typeof id !== 'string' || !new RegExp(R.id).test(id)) throw Error('没有这个小组件。');
  if (fs.existsSync(path.join(BUILTIN, id))) throw Error('软件自带的小组件去不掉。');
  const dir = path.join(root, id);
  let st; try { st = fs.lstatSync(dir); } catch { return {ok: true, removed: false}; }
  if (!st.isDirectory() || st.isSymbolicLink()) throw Error('没有这个小组件。');
  if (fs.lstatSync(root).isSymbolicLink()) throw Error('小组件目录是链接，没有去掉。');
  const files = readDir(dir, R);
  if (check(files,R).spec?.id !== id) throw Error('没法确认这是原来的小组件，已保留。');
  for (const n of Object.keys(files)) fs.unlinkSync(path.join(dir,n));
  fs.rmdirSync(dir);
  return {ok: true, removed: true};
}

// 小组件框（和它里面再嵌的任何框）发起的导航一律不许：框换页、meta 刷新、点链接都能把数据带出去
function isFrame(frame) { try { return !!frame && String(frame.url || '').split(/[?#]/, 1)[0] === FRAME_URL; } catch { return false; } }
// 框页面的 CSP（widget-frame.html 里写的那条，再放进响应头）：只许页面里那段运行时（按哈希）和它生成的 blob 脚本，不许任何网络请求、不许嵌框
function frameCsp(html) { const m = String(html).match(/Content-Security-Policy" content="([^"]+)"/); return (m ? m[1] : "default-src 'none'") + "; frame-ancestors 'self' file:"; }
// 主进程在 app ready 以后调一次：只答 creator-widget://frame/frame.html 这一个地址，别的一律 404
function serve(protocol) {
  protocol.handle(SCHEME.scheme, req => {
    let url = ''; try { const u = new URL(req.url); url = u.protocol + '//' + u.host + u.pathname; } catch {}
    if (url !== FRAME_URL) return new Response('', {status: 404});
    const html = fs.readFileSync(FRAME_FILE, 'utf8');
    return new Response(html, {headers: {'content-type': 'text/html; charset=utf-8', 'content-security-policy': frameCsp(html), 'cache-control': 'no-store'}});
  });
}
function guard(contents) {
  let blocked = 0;
  const stop = e => {
    let f = e.frame, hit = isFrame(e.initiator);
    while (f && !hit) { hit = isFrame(f); f = f.parent; }
    if (hit) { blocked++; e.preventDefault(); }
  };
  contents.on('will-frame-navigate', stop);
  return {get blocked() { return blocked; }, off: () => contents.removeListener('will-frame-navigate', stop)};
}

// deps：ipcMain、isTrusted、win()、userDir()（核心的用户目录，见 prefs.cjs 的 coreDir）
function install(deps) {
  const {ipcMain, isTrusted} = deps;
  if (deps.protocol) serve(deps.protocol);
  const root = () => path.join(deps.userDir(), DIR);
  const w = deps.win && deps.win();
  const g = w && !w.isDestroyed() ? guard(w.webContents) : null;
  ipcMain.handle('lite:widgets', (e, op, o) => {
    if (!isTrusted(e)) throw Error('不认识的来路。');
    if (op === 'list') return list(root());
    if (op === 'remove') return remove(root(), o && o.id);
    throw Error('没有这个操作。');
  });
  return {guard: g, root};
}

module.exports = {install, check, readDir, list, remove, guard, isFrame, serve, frameCsp, rules, SCHEME, FRAME, FRAME_URL, DIR, BUILTIN};
