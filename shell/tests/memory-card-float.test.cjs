// 出片后页面自己跳到剪辑页：确认卡不能只留在对话页里。在别的项目页（剪辑、看片、检查等）卡浮在当前页，回到对话页放回原处；首页和设置页不浮。
// 不开窗口：w3b-dom.cjs 的小假页面，脚本跑在 vm 里。
const {test} = require('node:test'); const assert = require('node:assert/strict');
const fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const {makeDocument, settle} = require('./w3b-dom.cjs');
const SRC = fs.readFileSync(path.join(__dirname, '..', 'memory-card.js'), 'utf8');
const CARD = () => ({id: 'c1', project: '口播', state: 'open', summary: '这一单剪了一条竖屏口播。', failed: false, items: [
  {id: 1, text: '成片 1080×1920 竖屏（9:16）', topic: '画幅', measured: true, status: 'pending'}]});

function boot() {
  const d = makeDocument(), page = d.node('page'), chat = d.node('chat'); page.append(chat); d.node('nav-settings', 'button');
  chat.after = n => { page.append(n); if (n.id) d.byId[n.id] = n; };
  d.body = d.node('body', 'body'); d.body.append = n => { d.body.children.push(n); n.parent = d.body; if (n.id) d.byId[n.id] = n; };
  const mem = [];
  const creator = {userProfile: async op => op === 'cards' ? {ok: true, cards: [CARD()], waiting: 1} : {ok: true}, onCut() {}, onMemory: fn => mem.push(fn)};
  const ctx = {document: d, creator, setTimeout, JSON, Number, String, Object, Array, Promise, Date};
  ctx.window = ctx; vm.runInNewContext(SRC, ctx);
  return {M: ctx.CreatorMemory, d, mem, host: () => d.getElementById('memory-card'), float: () => d.getElementById('memory-float')};
}

test('在剪辑页时卡浮在当前页，对话页那一处收起；回到对话页放回原处', async () => {
  const t = boot(); await t.M.show('项目/口播'); await settle();
  assert.ok(!t.host().hidden && t.host().querySelector('.mem-card'), '在对话页：卡在对话底下');
  assert.ok(!t.float() || t.float().hidden);
  t.M.pageChanged('cut');   // 出片后页面自己跳到剪辑页
  assert.ok(t.float() && !t.float().hidden && t.float().querySelector('.mem-card'), '剪辑页上卡当下就看得到');
  assert.equal(t.float().querySelector('.mem-title').textContent, '要记住这些习惯吗（口播）');
  assert.ok(t.host().hidden && !t.host().querySelector('.mem-card'), '同一张卡只放一处');
  t.M.pageChanged('project');
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-card'));
  assert.ok(!t.host().hidden && t.host().querySelector('.mem-card'));
});

test('卡在剪辑页上才出来（导出后小薇才写好）：记忆文件一变就直接浮出来', async () => {
  const t = boot(); t.M.pageChanged('cut');
  await t.M.show('项目/口播'); await settle();
  assert.ok(t.float() && !t.float().hidden && t.float().querySelector('.mem-card'));
});

test('首页和设置页不浮；浮着的卡也能点按钮', async () => {
  const t = boot(); await t.M.show('项目/口播'); await settle();
  for (const p of ['home', 'settings', 'usage']) { t.M.pageChanged(p); assert.ok(!t.float() || t.float().hidden, p); }
  t.M.pageChanged('review');
  const labels = t.float().querySelectorAll('.mem-acts button').map(b => b.textContent);
  assert.deepEqual(labels, ['晚点再定', '都不记']);
});

test('浮着的卡默认收成一行（盖不住播放器和时间线），点「展开」才摊开，内容一条不少；对话页里不收', async () => {
  const t = boot(); await t.M.show('项目/口播'); await settle();
  assert.ok(!t.host().querySelector('.mem-hd'), '对话页里：整张卡摊着，没有展开收起的按钮');
  t.M.pageChanged('cut');
  assert.ok(t.float().classList.contains('folded'), '剪辑页上一出来先收成一行');
  const btn = t.float().querySelector('.mem-hd button');
  assert.equal(btn.textContent, '展开');
  assert.equal(btn.getAttribute('aria-expanded'), 'false');
  assert.equal(t.float().querySelector('.mem-title').textContent, '要记住这些习惯吗（口播）', '收着也看得见标题');
  assert.equal(t.float().querySelectorAll('.mem-row').length, 1, '条目都还在，只是没显示');
  btn.click();
  assert.ok(!t.float().classList.contains('folded'), '点了展开：摊开');
  const back = t.float().querySelector('.mem-hd button');
  assert.equal(back.textContent, '收起');
  back.click();
  assert.ok(t.float().classList.contains('folded'), '点收起：又收成一行');
  t.M.pageChanged('review');
  assert.ok(t.float().classList.contains('folded'), '换到别的项目页，照旧收着');
});

test('样式：收起时只剩标题那一行、贴着底边，不盖播放器和时间线；展开才是整张卡', () => {
  const css = fs.readFileSync(path.join(__dirname, '..', 'memory-card.css'), 'utf8');
  assert.match(css, /\.mem-float\.folded\s*\{[^}]*bottom:\s*14px[^}]*width:\s*auto/, '收起：贴底、宽度随内容');
  assert.match(css, /\.mem-float\.folded \.mem-card>:not\(\.mem-hd\)\s*\{\s*display:\s*none/, '收起：除了标题行都先不显示（内容还在）');
  assert.doesNotMatch(css, /\.mem-float\.folded[^{]*\{[^}]*max-height:\s*70vh/);
});

test('样式：剪辑页全屏预览时浮着的卡不显示，不盖全屏底下那排按钮（画幅、预览画质、退出全屏）', () => {
  const css = fs.readFileSync(path.join(__dirname, '..', 'memory-card.css'), 'utf8');
  assert.match(css, /body:has\(\.cut-view\.cut-full\)\s*\.mem-float\s*\{\s*display:\s*none/);
});

function bootTimers() {
  const d = makeDocument(), page = d.node('page'), chat = d.node('chat'); page.append(chat); d.node('nav-settings', 'button');
  chat.after = n => { page.append(n); if (n.id) d.byId[n.id] = n; };
  d.body = d.node('body', 'body'); d.body.append = n => { d.body.children.push(n); n.parent = d.body; if (n.id) d.byId[n.id] = n; };
  let cards = [CARD()], nextId = 1;
  const timers = new Map();
  const fakeSet = (fn, ms) => { const id = nextId++; timers.set(id, {fn, ms}); return id; };
  const fakeClear = id => { timers.delete(id); };
  const creator = {
    userProfile: async (op, p) => {
      if (op === 'cards') return {ok: true, cards: JSON.parse(JSON.stringify(cards)), waiting: cards.length ? 1 : 0};
      if (op === 'later') { cards = cards.map(c => ({...c, state: 'later'})); return {ok: true, waiting: 5}; }
      if (op === 'confirm') { cards = []; return {ok: true, kept: Object.keys(p.memory.keep).length, dropped: 0}; }
      return {ok: true};
    },
    onCut() {}, onMemory() {}
  };
  const ctx = {document: d, creator, setTimeout: fakeSet, clearTimeout: fakeClear, JSON, Number, String, Object, Array, Promise, Date};
  ctx.window = ctx; vm.runInNewContext(SRC, ctx);
  const runDue = ms => { for (const [id, t] of [...timers]) if (t.ms === ms) { timers.delete(id); t.fn(); } };
  return {M: ctx.CreatorMemory, d, timers, runDue, setCards: v => { cards = v; }, float: () => d.getElementById('memory-float'), host: () => d.getElementById('memory-card')};
}

test('浮着的提示条：晚点再定后 8 秒自动消失，不一直盖着时间线；也能点 × 手动关；悬停暂停计时', async () => {
  const t = bootTimers(); t.M.pageChanged('cut'); await t.M.show('项目/口播'); await settle();
  t.float().querySelector('.mem-hd button').click();
  t.float().byText('晚点再定', 'button')[0].click(); await settle(20);
  assert.ok(!t.float().hidden && t.float().classList.contains('note-only'), '只剩提示条时切到贴底 note-only 形态');
  const note = t.float().querySelector('.mem-note'); assert.ok(note);
  assert.match(note.textContent, /还有 5 条等你确认/);
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 1, '起了 8 秒自动消失计时器');
  // 悬停暂停，移开重新计时
  note.fire('mouseenter', {}, false);
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 0, '悬停暂停自动消失');
  note.fire('mouseleave', {}, false);
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 1, '移开鼠标恢复计时');
  // 到点自动消失
  t.runDue(8000);
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-note'), '8 秒后自己消失');
  assert.ok(!t.float().classList.contains('note-only'));

  // 手动关：点击 × 立刻消失并清计时器
  t.setCards([CARD()]); await t.M.refresh(); await settle();
  t.float().querySelector('.mem-hd button').click();
  t.float().querySelectorAll('.mem-acts button').find(b => b.textContent.startsWith('记住勾上的') || b.textContent === '都不记').click(); await settle(20);
  const x = t.float().querySelector('.mem-note .mem-x');
  assert.ok(x, '提示条带手动关闭按钮 ×');
  assert.equal(x.getAttribute('aria-label'), '关闭提示');
  x.click();
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-note'), '点 × 立刻消失');
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 0, '点 × 清掉计时器');
});

test('浮着的提示条：点「去设置里看」后也会关掉提示条；换项目时清掉旧提示和计时器', async () => {
  const t = bootTimers(); t.M.pageChanged('cut'); await t.M.show('项目/口播'); await settle();
  t.float().querySelector('.mem-hd button').click();
  t.float().byText('晚点再定', 'button')[0].click(); await settle(20);
  t.float().querySelector('.mem-note .mem-link').click();
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-note'));
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 0);

  t.setCards([CARD()]); await t.M.refresh(); await settle();
  t.float().querySelector('.mem-hd button').click();
  t.float().byText('晚点再定', 'button')[0].click(); await settle(20);
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 1);
  t.setCards([]); await t.M.show('项目/另一个'); await settle();
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-note'));
  assert.equal([...t.timers.values()].filter(x => x.ms === 8000).length, 0);
});

test('样式：只剩提示条时贴底不挡音轨，提示条自带卡片底色和边框', () => {
  const css = fs.readFileSync(path.join(__dirname, '..', 'memory-card.css'), 'utf8');
  assert.match(css, /\.mem-float\.note-only\s*\{[^}]*right:\s*64px[^}]*bottom:\s*14px[^}]*width:\s*auto/);
  assert.match(css, /\.mem-float \.mem-note\s*\{[^}]*background:\s*var\(--card-solid,var\(--card\)\)[^}]*border:\s*1px solid var\(--card-stroke\)/);
});

test('悬停与焦点同时存在时各自记账：移出鼠标但焦点还在、或失焦但鼠标还在，都不重启计时；换页清掉悬停并恢复计时', async () => {
  const t = bootTimers(); t.M.pageChanged('cut'); await t.M.show('项目/口播'); await settle();
  t.float().querySelector('.mem-hd button').click();
  t.float().byText('晚点再定', 'button')[0].click(); await settle(20);
  const note = t.float().querySelector('.mem-note');
  const count = () => [...t.timers.values()].filter(x => x.ms === 8000).length;
  // 先聚焦再悬停，然后移开鼠标：焦点还在，继续暂停
  note.fire('focusin', {}, false);
  note.fire('mouseenter', {}, false);
  assert.equal(count(), 0);
  note.fire('mouseleave', {}, false);
  assert.equal(count(), 0, '焦点仍在，移开鼠标不应重启计时');
  note.fire('focusout', {}, false);
  assert.equal(count(), 1, '焦点也移出，恢复计时');
  // 悬停期间 Tab 移出焦点：鼠标还在，继续暂停
  note.fire('mouseenter', {}, false);
  note.fire('focusin', {}, false);
  assert.equal(count(), 0);
  note.fire('focusout', {}, false);
  assert.equal(count(), 0, '鼠标仍在，失焦不应重启计时');
  // 此时切页（旧节点被替换，可能收不到 mouseleave）：换页清掉旧的持有状态并恢复计时
  t.M.pageChanged('review');
  assert.equal(count(), 1, '换页后清掉旧悬停并恢复 8 秒计时');
  t.runDue(8000);
  assert.ok(t.float().hidden && !t.float().querySelector('.mem-note'));
});

test('刷新慢时提示计时在首次绘制后才启动：refresh 返回前不提前删掉提示', async () => {
  const d = makeDocument(), page = d.node('page'), chat = d.node('chat'); page.append(chat); d.node('nav-settings', 'button');
  chat.after = n => { page.append(n); if (n.id) d.byId[n.id] = n; };
  d.body = d.node('body', 'body'); d.body.append = n => { d.body.children.push(n); n.parent = d.body; if (n.id) d.byId[n.id] = n; };
  let cards = [CARD()], nextId = 1, holdRefresh = null;
  const timers = new Map();
  const creator = {
    userProfile: (op) => {
      if (op === 'cards') {
        if (holdRefresh) return new Promise(resolve => { holdRefresh = () => resolve({ok: true, cards: JSON.parse(JSON.stringify(cards)), waiting: 5}); });
        return Promise.resolve({ok: true, cards: JSON.parse(JSON.stringify(cards)), waiting: 1});
      }
      if (op === 'later') { cards = cards.map(c => ({...c, state: 'later'})); holdRefresh = true; return Promise.resolve({ok: true, waiting: 5}); }
      return Promise.resolve({ok: true});
    },
    onCut() {}, onMemory() {}
  };
  const ctx = {document: d, creator, setTimeout: (fn, ms) => { const id = nextId++; timers.set(id, {fn, ms}); return id; }, clearTimeout: id => timers.delete(id), JSON, Number, String, Object, Array, Promise, Date};
  ctx.window = ctx; vm.runInNewContext(SRC, ctx);
  ctx.CreatorMemory.pageChanged('cut'); await ctx.CreatorMemory.show('项目/口播'); await settle();
  d.getElementById('memory-float').querySelector('.mem-hd button').click();
  d.getElementById('memory-float').byText('晚点再定', 'button')[0].click(); await settle(20);
  assert.equal([...timers.values()].filter(x => x.ms === 8000).length, 0, 'refresh 还没回来、提示还没画出来时不起 8 秒计时');
  holdRefresh(); await settle(20);
  assert.ok(!d.getElementById('memory-float').hidden && d.getElementById('memory-float').querySelector('.mem-note'), 'refresh 回来后提示正常出现');
  assert.equal([...timers.values()].filter(x => x.ms === 8000).length, 1, '首次绘制后才起 8 秒计时');
});

test('切项目（甚至切回原项目）后，旧请求的完成回调不会把旧提示写入新状态', async () => {
  const d = makeDocument(), page = d.node('page'), chat = d.node('chat'); page.append(chat); d.node('nav-settings', 'button');
  chat.after = n => { page.append(n); if (n.id) d.byId[n.id] = n; };
  d.body = d.node('body', 'body'); d.body.append = n => { d.body.children.push(n); n.parent = d.body; if (n.id) d.byId[n.id] = n; };
  let finishLater = null, cards = [CARD()];
  const creator = {
    userProfile: op => {
      if (op === 'cards') return Promise.resolve({ok: true, cards: JSON.parse(JSON.stringify(cards)), waiting: cards.length});
      if (op === 'later') return new Promise(resolve => { finishLater = () => resolve({ok: true, waiting: 5}); });
      return Promise.resolve({ok: true});
    },
    onCut() {}, onMemory() {}
  };
  const ctx = {document: d, creator, setTimeout: () => 1, clearTimeout: () => {}, JSON, Number, String, Object, Array, Promise, Date};
  ctx.window = ctx; vm.runInNewContext(SRC, ctx);
  ctx.CreatorMemory.pageChanged('cut'); await ctx.CreatorMemory.show('项目/甲'); await settle();
  d.getElementById('memory-float').querySelector('.mem-hd button').click();
  d.getElementById('memory-float').byText('晚点再定', 'button')[0].click(); await settle(10);
  // 切换项目再切回原项目
  cards = []; await ctx.CreatorMemory.show('项目/乙'); await settle();
  await ctx.CreatorMemory.show('项目/甲'); await settle();
  // 旧 later 请求才返回
  finishLater(); await settle(20);
  assert.ok(d.getElementById('memory-float').hidden && !d.getElementById('memory-float').querySelector('.mem-note'), '旧回调不得把提示写进当前项目');
});
