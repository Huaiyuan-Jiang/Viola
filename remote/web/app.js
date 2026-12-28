// 小薇远控（手机版）。纯原生 ES Module，不引任何外部库、字体或 CDN。
// 接口：登录在 /api/auth/*，电脑清单在 /api/nodes，其余一律走 /api/nodes/<电脑>/v1/* 与 /api/nodes/<电脑>/api/*。
// 页面上的字一律用 textContent 写，不拼 HTML；图标是手写的细线 SVG。

/* ───────────────────────── 纯函数（测试会直接 import） ───────────────────────── */

export const CLIENT_HEADER = 'X-Creator-Client';
export const CLIENT_NAME = 'mobile-pwa';

// 每台电脑上能接的 AI 程序。名字照核心 bases 清单里的 name。
export const BASE_LABELS = Object.freeze({
  antigravity: 'Antigravity',
  claude: 'Claude',
  codex: 'Codex',
  gemini: 'Gemini',
  dsh: 'dsh',
  opencode: 'OpenCode',
  fake: '演示',
});
export const BASE_ORDER = Object.freeze(['antigravity', 'claude', 'codex', 'gemini', 'dsh', 'opencode', 'fake']);

export function baseLabel(name) {
  const key = String(name || '').trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(BASE_LABELS, key)) return BASE_LABELS[key];
  return name ? String(name) : '未选 AI 程序';
}

// 某台电脑上的地址：/api/nodes/<电脑>/<原路径>
export function nodeUrl(node, path, params) {
  if (!node) throw new Error('还没选电脑');
  const p = String(path || '/').startsWith('/') ? String(path || '/') : '/' + path;
  return withQuery('/api/nodes/' + encodeURIComponent(node) + p, params);
}

export function withQuery(path, params) {
  if (!params) return path;
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') q.set(k, String(v));
  const s = q.toString();
  return s ? path + (path.includes('?') ? '&' : '?') + s : path;
}

// 每个请求的 fetch 选项：只走同源凭据；凡是会改东西的请求都带上 X-Creator-Client（后端据此防跨站伪造）
export function requestInit(method, body, signal) {
  const m = String(method || 'GET').toUpperCase();
  const headers = { Accept: 'application/json' };
  if (m !== 'GET' && m !== 'HEAD') {
    headers[CLIENT_HEADER] = CLIENT_NAME;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
  }
  const init = { method: m, headers, credentials: 'same-origin', cache: 'no-store' };
  if (body !== undefined && m !== 'GET' && m !== 'HEAD') init.body = JSON.stringify(body);
  if (signal) init.signal = signal;
  return init;
}

// 地址里的 #pair=<一次性配对码>（片段不会发给服务器，也不进反代的访问日志）：取出来，并立刻从地址栏抹掉，免得留在历史记录、截图或分享链接里。
// 兼容旧的 ?pair=。两种写法都在时都取、都抹，优先用片段里的。
export function takePairToken(loc, hist) {
  const url = new URL(loc.href);
  const frag = new URLSearchParams(url.hash.replace(/^#/, ''));
  if (!frag.has('pair') && !url.searchParams.has('pair')) return null;
  const token = (frag.has('pair') ? frag.get('pair') : url.searchParams.get('pair')) || '';
  const hadFrag = frag.has('pair');
  frag.delete('pair');
  url.searchParams.delete('pair');
  const rest = hadFrag ? frag.toString() : url.hash.replace(/^#/, '');
  const clean = url.pathname + (url.searchParams.toString() ? '?' + url.searchParams.toString() : '') + (rest ? '#' + rest : '');
  if (hist && typeof hist.replaceState === 'function') hist.replaceState(hist.state ?? null, '', clean);
  return token || null;
}

const IMAGE_EXT = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'avif', 'bmp', 'svg'];
const VIDEO_EXT = ['mp4', 'mov', 'm4v', 'webm', 'mkv'];
const AUDIO_EXT = ['mp3', 'wav', 'm4a', 'aac', 'ogg', 'flac', 'opus'];
const TEXT_EXT = ['txt', 'md', 'markdown', 'json', 'jsonl', 'srt', 'vtt', 'csv', 'log', 'yaml', 'yml', 'toml', 'ini', 'py', 'js', 'ts', 'css', 'html', 'xml'];

export function mediaKind(rel) {
  const m = /\.([a-z0-9]+)$/i.exec(String(rel || ''));
  if (!m) return null;
  const ext = m[1].toLowerCase();
  if (IMAGE_EXT.includes(ext)) return 'image';
  if (VIDEO_EXT.includes(ext)) return 'video';
  if (AUDIO_EXT.includes(ext)) return 'audio';
  if (TEXT_EXT.includes(ext)) return 'text';
  return null;
}

// 消息里提到的项目内相对路径（图片、视频、音频、文字文件）。绝对路径和带 .. 的不认。
const REF_RE = /(?:^|[\s「『“"'(（:：,，、])((?:[\w\u3400-\u9fff.\-]+\/)*[\w\u3400-\u9fff.\-]+\.(?:png|jpe?g|gif|webp|avif|mp4|mov|m4v|webm|mp3|wav|m4a|aac|ogg|flac|txt|md|json|srt|vtt|csv))(?=$|[\s」』”"')）:：,，、。；;!?！？])/gi;
export function findRefs(text) {
  const out = [];
  const seen = new Set();
  const s = String(text || '');
  REF_RE.lastIndex = 0;
  let m;
  while ((m = REF_RE.exec(s))) {
    const rel = m[1].replace(/^\.\//, '');
    if (!rel || rel.startsWith('/') || rel.split('/').includes('..') || seen.has(rel)) continue;
    seen.add(rel);
    out.push({ rel, index: m.index + m[0].length - m[1].length, kind: mediaKind(rel) });
  }
  return out;
}

// 几选一的问题（成员 ask owner 时给了 --choice）：核心在快照的 for_owner 里给 choices（每种一句「叫法：说明」）和 lead（不带编号选项的问话本身），
// 正文里另外写着编了号的选项，给只会显示文字的界面看。手机上把选项画成按钮，点了答的话和电脑上新界面点选项发的一样（界面文字 lite.pickAnswer），
// 成员那边收到的回答不因为从哪答而不同。
export function askChoices(q) {
  const list = q && Array.isArray(q.choices) ? q.choices.filter((c) => typeof c === 'string' && c.trim()) : [];
  return list.map((c) => {
    const s = c.trim(), i = s.search(/[：:]/);
    const name = (i > 0 ? s.slice(0, i) : s).trim(), desc = i > 0 ? s.slice(i + 1).trim() : '';
    return { name, desc, answer: '就按「' + name + '」来。' };
  });
}
// 问题卡上方那段问话：有按钮时只写问话本身（lead），不把编号的选项再写一遍；没有 lead 就照原文
export function askQuestionText(q) {
  const lead = q && typeof q.lead === 'string' ? q.lead.trim() : '';
  return askChoices(q).length && lead ? lead : String((q && q.text) || '');
}

// 正文只有文件名时，按同一条消息的附件匹配。写了目录的优先照完整路径。
export function refChoices(rel, files) {
  if (rel.includes('/')) return [rel];
  const paths = attached(rel, files);
  return paths.length ? paths : [rel];
}
// 这条消息带的、就是它或者路径结尾对得上的那几份
function attached(rel, files) {
  const paths = new Set();
  for (const file of Array.isArray(files) ? files : []) {
    if (typeof file !== 'string') continue;
    const path = file.replace(/\\/g, '/').replace(/^\.\//, '');
    if (/^([A-Za-z]:|\/)/.test(path) || path.split('/').includes('..')) continue;
    if (path === rel || path.endsWith('/' + rel)) paths.add(path);
  }
  return [...paths];
}
// 正文写了目录、照写的却读不到，多半是前面少写了一截：列出附件里结尾对得上的，让人自己点。不自动换过去，免得把旧版当成写的那份放出来
export function refNear(rel, files) {
  return rel.includes('/') ? attached(rel, files).filter((path) => path !== rel) : [];
}
export function refTarget(rel, files) {
  const choices = refChoices(rel, files);
  return choices.length === 1 ? choices[0] : rel;
}

export function rawFileUrl(node, folder, rel, v) {
  return nodeUrl(node, '/api/files/raw', v === undefined || v === null ? { folder, rel } : { folder, rel, v });
}

/* ── 剪辑页：时间线摘要、白模清单（剪辑插件的只读接口，格式见 docs/手机只读数据.md）变成画面要的样子 ── */

// 秒 → 「1:22」；tenth 时带一位小数「0:04.2」；过一小时「1:02:05」
export function fmtTC(sec, tenth) {
  const s = Math.max(0, Number(sec) || 0);
  const whole = tenth ? Math.floor(s * 10 + 1e-6) / 10 : Math.round(s);
  const hh = Math.floor(whole / 3600), mm = Math.floor((whole % 3600) / 60), ss = whole % 60;
  const sec2 = tenth ? ss.toFixed(1).padStart(4, '0') : String(Math.floor(ss)).padStart(2, '0');
  return (hh ? hh + ':' + String(mm).padStart(2, '0') : String(mm)) + ':' + sec2;
}

// 时长：「2.4 秒」「1 分 22 秒」
export function fmtDur(sec) {
  const s = Math.max(0, Number(sec) || 0);
  if (s < 60) return (Math.round(s * 10) / 10) + ' 秒';
  const r = Math.round(s);
  return Math.floor(r / 60) + ' 分' + (r % 60 ? ' ' + (r % 60) + ' 秒' : '钟');
}

// 时间线文件 → 接口的 episode 参数（文件名不带 .json）
export function episodeStem(file) {
  const base = String(file || '').split(/[\\/]/).pop() || '';
  return base.replace(/\.json$/i, '');
}

// 摘要里的时间是带时区的 ISO 字符串或 null；formatAgo 要秒
export function isoSec(iso) {
  const t = iso ? Date.parse(iso) : NaN;
  return isNaN(t) ? 0 : t / 1000;
}

// 刻度：最多 5 个，落在整数秒上
export function rulerTicks(duration) {
  const d = Number(duration) || 0;
  if (d <= 0) return [];
  const steps = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
  const step = steps.find((s) => d / s <= 5) || 3600;
  const out = [];
  for (let t = 0; t < d - step * 0.35; t += step) out.push({ t, at: t / d * 100, label: fmtTC(t) });
  return out;
}

const CLIP_KIND = { video: '视频', image: '图片', audio: '声音', text: '文字', solid: '纯色', adjust: '调节' };
export function clipKindWord(kind) { return CLIP_KIND[kind] || '片段'; }

// 一集 → 画面：头部几行字、总览条（每轨一条，片段按百分比摆）、下面分轨的片段列表
export function timelineView(ep, now) {
  const e = ep || {};
  const dur = Number(e.duration) || 0;
  const tracks = Array.isArray(e.tracks) ? e.tracks : [];
  const meta = [];
  if (dur > 0) meta.push(fmtTC(dur));
  if (e.width && e.height) meta.push(e.width + '×' + e.height);
  if (e.fps) meta.push(Math.round(Number(e.fps) * 100) / 100 + ' 帧');
  const ago = formatAgo(isoSec(e.updated_at), now);
  const lanes = tracks.map((t) => {
    const clips = (Array.isArray(t.clips) ? t.clips : []).map((c) => {
      const start = Math.max(0, Number(c.start) || 0);
      const len = Math.max(0, (Number(c.end) || start) - start);
      return {
        id: String(c.id || ''), kind: c.kind || 'video', name: String(c.name || ''), start, end: start + len, duration: Number(c.duration) || len,
        hidden: !!c.hidden, thumb: c.thumb || null, pending: !!c.thumb_pending, color: /^#[0-9a-f]{6}$/i.test(c.color || '') ? c.color : null,
        left: dur > 0 ? start / dur * 100 : 0, width: dur > 0 ? len / dur * 100 : 0,
      };
    });
    return { id: String(t.id || ''), name: String(t.name || ''), kind: t.kind || 'video', main: !!t.main, hidden: !!t.hidden, muted: !!t.muted, clips };
  });
  const count = lanes.reduce((n, l) => n + l.clips.length, 0);
  return {
    name: String(e.name || episodeStem(e.file) || ''), stem: episodeStem(e.file), file: e.file || '',
    revision: Number.isFinite(e.revision) ? e.revision : null, ago, meta, duration: dur,
    aspect: e.width && e.height ? e.width / e.height : 16 / 9,
    problem: e.problem ? String(e.problem) : null, lanes, count, ticks: rulerTicks(dur),
    pending: lanes.reduce((n, l) => n + l.clips.filter((c) => c.pending).length, 0),
  };
}

// 一场白模 → 画面：头部、预演小片、每一镜
export function previsView(sc, now) {
  const s = sc || {};
  const m = /^(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$/.exec(String(s.aspect || ''));
  const ratio = m && Number(m[2]) > 0 ? Number(m[1]) / Number(m[2]) : 16 / 9;
  const meta = [];
  if (Number(s.duration) > 0) meta.push(fmtDur(s.duration));
  if (s.aspect) meta.push(String(s.aspect));
  if (s.fps) meta.push(Math.round(Number(s.fps) * 100) / 100 + ' 帧');
  const rev = Number.isFinite(s.rev) ? s.rev : null;
  const pv = s.preview && s.preview.file ? { file: s.preview.file, version: Number.isFinite(s.preview.version) ? s.preview.version : null, stale: !!s.preview.stale } : null;
  return {
    name: String(s.name || ''), file: s.file || '', rev, ago: formatAgo(isoSec(s.updated_at), now), meta, ratio, tall: ratio < 1,
    problem: s.problem ? String(s.problem) : null, sheet: s.contact_sheet || null, preview: pv,
    shots: (Array.isArray(s.shots) ? s.shots : []).map((x, i) => ({
      index: Number(x.index) || i + 1, id: String(x.id || ''), name: String(x.name || ''), start: Number(x.start) || 0, end: Number(x.end) || 0,
      duration: Number(x.duration) || 0, note: x.note ? String(x.note) : null, image: x.image || null, stale: !!x.image_stale,
    })),
  };
}

// 剪辑页拿不到数据时怎么说：连不上 / 电脑上的小薇没开 / 那台电脑的小薇太旧 / 别的照接口原话
export function cutFailWords(e) {
  if (!e) return null;
  if (e.status === 0 || (e.status >= 502 && e.status <= 504)) { const w = offlineWords(e); return { kind: 'offline', title: w[0], sub: w[1] }; }
  const code = e.data && e.data.code;
  if ((e.status === 404 && code === 'http_404') || e.status === 405) return { kind: 'old', title: '电脑上的小薇版本太旧了', sub: '把电脑上的小薇更新到新版，就能在手机上看了。' };
  return { kind: 'other', title: '这会儿看不了', sub: e.message || '过会儿再试。' };
}

// 成员（席位）的几个字段：后端不同版本写法不一，这里统一读
export function seatId(s) { return String((s && (s.seat || s.id || s.name)) || ''); }
export function seatTitle(s) { return String((s && (s.title || s.name || s.seat)) || '成员'); }
export function seatAbout(s) { return String((s && (s.about || s.trade || s.role)) || ''); }
export function seatReadOnly(s) { return !!(s && (s.read_only === true || s.readOnly === true)); }
export function seatRunning(s) {
  if (!s) return false;
  if (typeof s.running === 'boolean') return s.running;
  if (typeof s.running === 'number') return s.running > 0;
  return s.code === 'working';
}

// 大头照：Viola 用小薇（g），其余成员按在名单里的位置轮着用 manifest.rotate 里的毛绒角色，与桌面头像包一致；颜色按在名单里的位置轮着用 8 色
export const DEFAULT_PALETTE = Object.freeze([
  { tile: '#dce6ff', ring: '#5b84e8' }, { tile: '#dcefe4', ring: '#3fae74' }, { tile: '#fde6d3', ring: '#e8904a' },
  { tile: '#ece1fa', ring: '#9a6bd8' }, { tile: '#fbefc2', ring: '#d9ad1c' }, { tile: '#d9f1f3', ring: '#2ea3ad' },
  { tile: '#fadde3', ring: '#d85c7b' }, { tile: '#e4e7ec', ring: '#6b7590' },
]);
const CHAR_ID = /^[a-z][a-z0-9_-]{0,15}$/;
function namedCh(seat, assign) {
  const id = seatId(seat);
  const viola = seat && (seat.viola === true || id === 'viola');
  return assign[id] || assign[seatTitle(seat)] || (viola ? assign.viola : null) || null;
}
// 没点名的成员排第几位：点名的（Viola）不数，其余照名单顺序；名单里找不到就按名字落一格，也是固定的
function faceRank(seat, assign, seats) {
  const id = seatId(seat);
  let rank = 0;
  const seen = new Set();
  for (const s of seats || []) {
    const sid = seatId(s);
    if (!sid || seen.has(sid)) continue;
    seen.add(sid);
    if (namedCh(s, assign)) continue;
    if (sid === id) return rank;
    rank++;
  }
  let h = 0;
  for (const c of id) h = (Math.imul(h, 31) + c.charCodeAt(0)) >>> 0;
  return h;
}
export function avatarOf(seat, index, manifest, seats) {
  const assign = (manifest && manifest.assign) || { viola: 'g', Viola: 'g', '*': 'g' };
  const chars = manifest && manifest.characters && typeof manifest.characters === 'object' ? manifest.characters : null;
  const rot = chars && Array.isArray(manifest.rotate) ? manifest.rotate.filter((c) => chars[c]) : [];
  let ch = namedCh(seat, assign);
  if (!ch) ch = rot.length ? rot[faceRank(seat, assign, seats) % rot.length] : (assign['*'] || 'g');
  if (chars ? !chars[ch] : !CHAR_ID.test(String(ch))) ch = chars ? Object.keys(chars)[0] || 'g' : 'g';
  const palette = (manifest && Array.isArray(manifest.palette) && manifest.palette.length) ? manifest.palette : DEFAULT_PALETTE;
  const color = palette[Math.abs(Number(index) || 0) % palette.length];
  let pose = 'idle';
  if (seat) {
    if (seat.code === 'waiting') pose = 'peer';
    else if (seatRunning(seat)) pose = 'work';
    else if (seat.last && ['failed', 'error', 'crashed'].includes(seat.last.status)) pose = 'err';
  }
  // 这个角色还没有这个姿态的图：用干活那一张顶着
  const poses = chars && chars[ch] && Array.isArray(chars[ch].poses) ? chars[ch].poses : null;
  if (poses && !poses.includes(pose)) pose = 'work';
  return { ch, pose, tile: color.tile, ring: color.ring };
}
// 首页一个项目的进度条（数据是电脑那头 remote/progress.py 算好的真实进度）：每一步一格，最后一格是成片；
// 没在做、也没交过东西的项目没有进度条。line 是卡片上那一句，cells 的 state 是 done / now / todo
export function progressView(p) {
  const steps = Array.isArray(p && p.steps) ? p.steps : [];
  const working = p && p.phase === 'working';
  const cells = steps.map((x) => ({ label: String(x.label || ''), state: x.done ? 'done' : x.now ? 'now' : 'todo' }));
  if (p && p.looking) cells.push({ label: '正在看素材，想好怎么做', state: 'now' });
  const film = p && p.film && !working ? p.film : null;
  if (cells.length || film || working) cells.push({ label: '成片', state: film ? 'done' : 'todo', film: true });
  const at = cells.findIndex((c) => c.state === 'now');
  let line = '还没交代活';
  if (working) line = at < 0 ? '小薇在做' : p.planned ? '第 ' + (at + 1) + ' 步，共 ' + (cells.length - 1) + ' 步：' + cells[at].label : cells[at].label;
  else if (film) line = '成片好了';
  else if (p && p.phase === 'waiting') line = '等你回答';
  else if (cells.length) line = '停下了，还没出成片';
  const next = working && p.planned && at >= 0 ? cells.slice(at + 1).find((c) => !c.film && c.state === 'todo') : null;
  return { cells, line, done: cells.filter((c) => c.state === 'done').length, film, next: next ? next.label : '' };
}

export function avatarUrl(node, av, size) {
  return nodeUrl(node, '/api/avatars/' + av.ch + '/' + av.pose + '_' + (size || 'm') + '.webp');
}

// 文字里开头的 @称呼：找出要发给谁，返回去掉称呼后的正文
export function parseMention(text, seats) {
  const s = String(text || '');
  const value = s.trimStart();
  let to = null, length = 0, ambiguous = false;
  if (value.startsWith('@')) for (const seat of seats || []) {
    for (const label of [seatTitle(seat), seatId(seat)]) {
      if (!label || !value.startsWith('@' + label) || /\S/.test(value.charAt(label.length + 1))) continue;
      if (label.length > length) { length = label.length; to = seatId(seat); ambiguous = false; }
      else if (label.length === length && to !== seatId(seat)) ambiguous = true;
    }
  }
  if (ambiguous) return { to: null, text: s.trim(), stale: true };
  return { to, text: (to ? value.slice(length + 1) : value).trim() };
}

export function formatSize(n) {
  if (n === null || n === undefined || isNaN(n)) return '';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = Number(n);
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  return (i ? v.toFixed(v < 10 ? 1 : 0) : String(v)) + ' ' + u[i];
}

export function formatAgo(t, now) {
  if (!t) return '';
  const sec = Math.max(0, Math.round(((now || Date.now()) / 1000) - Number(t)));
  if (sec < 60) return '刚刚';
  if (sec < 3600) return Math.floor(sec / 60) + ' 分钟前';
  if (sec < 86400) return Math.floor(sec / 3600) + ' 小时前';
  if (sec < 86400 * 30) return Math.floor(sec / 86400) + ' 天前';
  const d = new Date(Number(t) * 1000);
  return (d.getMonth() + 1) + ' 月 ' + d.getDate() + ' 日';
}

export function folderName(folder) {
  const parts = String(folder || '').split(/[\\/]+/).filter(Boolean);
  return parts[parts.length - 1] || String(folder || '');
}

/* ───────────────────────── 图标（细线 SVG，24 格） ───────────────────────── */

const ICONS = {
  projects: 'M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z',
  chat: 'M4.5 6.5a2 2 0 0 1 2-2h11a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-6l-4.5 3.5v-3.5h-.5a2 2 0 0 1-2-2z',
  badges: 'M9 2.5h6M12 2.5v4M6.5 6.5h11a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 20V8a1.5 1.5 0 0 1 1.5-1.5zM12 10.5a2.25 2.25 0 1 1 0 4.5 2.25 2.25 0 0 1 0-4.5zM8.5 18.5c.7-1.4 2-2.2 3.5-2.2s2.8.8 3.5 2.2',
  files: 'M7 3.5h6.5l4.5 4.5v11a1.5 1.5 0 0 1-1.5 1.5h-9.5A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5zM13.5 3.5V8H18M8.5 12.5h7M8.5 15.5h5',
  status: 'M3.5 12h3.5l2-5 4 10 2.5-6.5 1.5 1.5h3.5',
  send: 'M5 12h13M12.5 6l6 6-6 6',
  stop: 'M8 7h8a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H8a1 1 0 0 1-1-1V8a1 1 0 0 1 1-1z',
  pen: 'M14.5 5.5l4 4M4.5 19.5l1-4.5L15.7 4.8a1.4 1.4 0 0 1 2 0l1.5 1.5a1.4 1.4 0 0 1 0 2L9 18.5z',
  plus: 'M12 5v14M5 12h14',
  close: 'M6.5 6.5l11 11M17.5 6.5l-11 11',
  refresh: 'M19 12a7 7 0 1 1-2.05-4.95M19 4.5v4h-4',
  search: 'M10.5 4.5a6 6 0 1 1 0 12 6 6 0 0 1 0-12zM15 15l4.5 4.5',
  chevron: 'M9.5 6l6 6-6 6',
  back: 'M14.5 6l-6 6 6 6',
  folder: 'M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z',
  image: 'M5.5 4.5h13a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-13a1 1 0 0 1-1-1v-13a1 1 0 0 1 1-1zM4.5 16l4.5-4.5 4 4 2.5-2.5 4 4M15 8.5a1 1 0 1 1 0 2 1 1 0 0 1 0-2z',
  video: 'M4.5 6.5h10a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1h-10a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1zM15.5 10.5l5-3v9l-5-3',
  audio: 'M9 17.5V6l10-2v11.5M9 17.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0zM19 15.5a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z',
  file: 'M7 3.5h6.5l4.5 4.5v11a1.5 1.5 0 0 1-1.5 1.5h-9.5A1.5 1.5 0 0 1 5.5 19V5A1.5 1.5 0 0 1 7 3.5zM13.5 3.5V8H18',
  at: 'M16 12a4 4 0 1 1-1.2-2.85M16 8.5v4.75a2.25 2.25 0 0 0 4.5 0V12a8.5 8.5 0 1 0-3.3 6.7',
  logout: 'M14 4.5h4a1.5 1.5 0 0 1 1.5 1.5v12a1.5 1.5 0 0 1-1.5 1.5h-4M10 8l-4 4 4 4M6 12h9',
  sun: 'M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4',
  moon: 'M19 14.5A7.5 7.5 0 0 1 9.5 5a7.5 7.5 0 1 0 9.5 9.5z',
  auto: 'M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 3.5v17',
  link: 'M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1',
  copy: 'M9 9h9.5a1 1 0 0 1 1 1v9.5a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1V10a1 1 0 0 1 1-1zM16 9V5.5a1 1 0 0 0-1-1H5.5a1 1 0 0 0-1 1V15a1 1 0 0 0 1 1H8',
  trash: 'M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5a1 1 0 0 0 1 1h7a1 1 0 0 0 1-1l1-12.5M10 11v6M14 11v6',
  lock: 'M7 11h10a1 1 0 0 1 1 1v7a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-7a1 1 0 0 1 1-1zM8.5 11V8a3.5 3.5 0 0 1 7 0v3',
  check: 'M5 12.5l4.5 4.5L19 7.5',
  expand: 'M14.5 4.5h5v5M9.5 19.5h-5v-5M19.5 4.5l-6 6M4.5 19.5l6-6',
  desktop: 'M4.5 5h15a1 1 0 0 1 1 1v9.5a1 1 0 0 1-1 1h-15a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM9 20h6M12 16.5V20',
  shield: 'M12 3.5l7 2.5v5.5c0 4.5-3 7.8-7 9-4-1.2-7-4.5-7-9V6z',
  cloud: 'M7.5 18.5h9.5a4 4 0 0 0 .6-7.95A5.5 5.5 0 0 0 7 9.5a4.5 4.5 0 0 0 .5 9z',
  spark: 'M12 4v4M12 16v4M4 12h4M16 12h4M6.6 6.6l2.1 2.1M15.3 15.3l2.1 2.1M6.6 17.4l2.1-2.1M15.3 8.7l2.1-2.1',
  open: 'M14 4.5h5.5V10M19.5 4.5l-8 8M18 14v4.5a1 1 0 0 1-1 1H5.5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1H10',
  cut: 'M6.5 4.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM6.5 14.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM8.6 8.4L19.5 17M8.6 15.6L19.5 7',
  timeline: 'M4 6.5h9M4 12h16M4 17.5h11M16.5 4.5v4M9 15.5v4',
  cube: 'M12 3.5l7.5 4.25v8.5L12 20.5l-7.5-4.25v-8.5zM4.5 7.75L12 12l7.5-4.25M12 12v8.5',
  alert: 'M12 4l8.5 15h-17zM12 10v4M12 16.6v.4',
  text: 'M5.5 6.5v-1.5h13v1.5M12 5v14M9.5 19h5',
  square: 'M6 5.5h12a.5.5 0 0 1 .5.5v12a.5.5 0 0 1-.5.5H6a.5.5 0 0 1-.5-.5V6a.5.5 0 0 1 .5-.5z',
  play: 'M8.5 5.5v13l10-6.5z',
  tune: 'M4.5 7.5h8M16.5 7.5h3M4.5 16.5h3M11.5 16.5h8M14.5 5v5M9.5 14v5',
};

/* ───────────────────────── 下面是浏览器里才跑的部分 ───────────────────────── */

const HAS_DOM = typeof document !== 'undefined' && typeof window !== 'undefined';

const TABS = [
  { id: 'projects', label: '首页', icon: 'projects' },
  { id: 'chat', label: '对话', icon: 'chat' },
  { id: 'badges', label: '工牌', icon: 'badges' },
  { id: 'files', label: '剪辑', icon: 'cut' },
  { id: 'status', label: '更多', icon: 'status' },
];

const LS = {
  get(k, d) { try { const v = localStorage.getItem('creatorRemote.' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('creatorRemote.' + k, JSON.stringify(v)); } catch { /* 隐身模式存不了就算了 */ } },
};

const S = {
  me: null,
  nodes: [],
  self: '',
  node: null,
  tab: 'projects',
  folderByNode: {},
  project: null, // {node, folder, state, events:[], ids:Set, cursor, names}
  bases: {},     // node -> {list, at, why}
  avatars: {},   // node -> manifest
  files: { key: '', rel: '', items: [], more: 0, next: 0, query: '', found: null },
  composer: { mode: 'ask', to: null, draft: '' },
  composers: new Map(),
  theme: 'auto',
  tunnels: null,
  projects: null,
};

class ApiError extends Error {
  constructor(status, data) {
    super((data && (data.error || data.message || data.why)) || ('请求失败（' + status + '）'));
    this.status = status;
    this.data = data || {};
  }
}

async function api(method, url, body, opts) {
  let res;
  try {
    res = await fetch(url, requestInit(method, body, opts && opts.signal));
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError(0, { error: '连不上这台电脑，检查一下网络。' });
  }
  let data = null;
  const type = res.headers.get('content-type') || '';
  if (type.includes('json')) { try { data = await res.json(); } catch { data = null; } }
  else { try { const t = await res.text(); data = t ? { error: t.slice(0, 200) } : null; } catch { data = null; } }
  if (res.status === 401 && !(opts && opts.quiet401)) { onSignedOut(); }
  if (data && data.code === 'peer_auth_failed') notePeerAuth(data);   // 对端口令失效：本机的登录状态不动
  if (!res.ok || (data && data.ok === false)) throw new ApiError(res.status, data);
  return data || {};
}

let peerAuthAt = 0;
export const PEER_AUTH_TEXT = '这台电脑的口令已失效，重新联机后再试';
function notePeerAuth(data) {
  const now = Date.now();
  if (now - peerAuthAt < 5000) return;
  peerAuthAt = now;
  if (data) data.error = PEER_AUTH_TEXT;
  toast(PEER_AUTH_TEXT, 'bad');
}
const GET = (url, opts) => api('GET', url, undefined, opts);
const POST = (url, body, opts) => api('POST', url, body || {}, opts);
const DEL = (url) => api('DELETE', url);
const nv = (path, params) => nodeUrl(S.node, path, params);

/* ── 小工具 ── */

const $ = (id) => document.getElementById(id);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
      else if (k.startsWith('--')) el.style.setProperty(k, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (v === true) el.setAttribute(k, '');
      else el.setAttribute(k, String(v));
    }
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}

function icon(name, cls) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'ic' + (cls ? ' ' + cls : ''));
  const p = document.createElementNS(ns, 'path');
  p.setAttribute('d', ICONS[name] || ICONS.file);
  svg.append(p);
  return svg;
}

function btn(label, onclick, opt) {
  const o = opt || {};
  const b = h('button', { type: o.type || 'button', class: 'btn ' + (o.cls || ''), 'aria-label': o.aria || null, disabled: o.disabled || null });
  if (o.icon) b.append(icon(o.icon));
  if (label) b.append(h('span', { text: label }));
  if (onclick) b.addEventListener('click', onclick);
  return b;
}

function iconBtn(name, aria, onclick, cls) {
  const b = h('button', { type: 'button', class: 'icon-btn ' + (cls || ''), 'aria-label': aria, title: aria });
  b.append(icon(name));
  if (onclick) b.addEventListener('click', onclick);
  return b;
}

let toastTimer = 0;
function toast(text, kind) {
  const t = $('toast');
  t.textContent = text;
  t.className = 'toast show' + (kind ? ' ' + kind : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.className = 'toast'; }, 2600);
}
function fail(e) {
  if (e && e.name === 'AbortError') return;
  if (e && e.status === 401) return;
  if (e && e.data && e.data.code === 'peer_auth_failed') return;   // 已经提示过了
  toast((e && e.message) || '出了点问题', 'bad');
}

async function busy(button, fn) {
  if (button) { button.disabled = true; button.classList.add('is-busy'); }
  try { return await fn(); } catch (e) { fail(e); return undefined; } finally { if (button) { button.disabled = false; button.classList.remove('is-busy'); } }
}

function empty(iconName, title, sub, action) {
  return h('div', { class: 'empty' }, h('div', { class: 'empty-ic' }, icon(iconName)), h('p', { class: 'empty-title', text: title }), sub ? h('p', { class: 'empty-sub', text: sub }) : null, action || null);
}

/* ── 主题 ── */

function applyTheme(mode) {
  S.theme = mode || 'auto';
  LS.set('theme', S.theme);
  const dark = S.theme === 'dark' || (S.theme === 'auto' && window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
  for (const m of document.querySelectorAll('meta[name="theme-color"]')) m.setAttribute('content', dark ? '#181818' : '#f3f3f6');
}

/* ───────────────────────── 登录 ───────────────────────── */

let loginTimer = 0;

function showLogin(message) {
  stopEvents();
  stopCut();
  closeSheet();
  for (const root of [$('sheet-root'), $('viewer')]) {
    for (const media of root.querySelectorAll('video,audio')) media.pause();
    root.classList.remove('open');
    root.hidden = true;
    root.textContent = '';
  }
  if (viewerClose) viewerClose();
  $('boot').hidden = true;
  $('app').hidden = true;
  $('login').hidden = false;
  $('login-node').textContent = '在手机上照看电脑上的项目';   // the sign-in page names the software only, never the computer
  $('login-error').textContent = message || '';
  setTimeout(() => { try { $('login-pass').focus({ preventScroll: true }); } catch { /* 有的浏览器不让自动聚焦 */ } }, 60);
}

function lockLogin(seconds) {
  const b = $('login-btn');
  clearInterval(loginTimer);
  let left = Math.max(1, Math.ceil(Number(seconds) || 30));
  const tick = () => {
    if (left <= 0) { clearInterval(loginTimer); b.disabled = false; b.textContent = '登录'; return; }
    b.disabled = true;
    b.textContent = left + ' 秒后可再试';
    left--;
  };
  tick();
  loginTimer = setInterval(tick, 1000);
}

async function login(payload) {
  const res = await fetch('/api/auth/login', requestInit('POST', payload));
  let data = {};
  try { data = await res.json(); } catch { /* 空的就算了 */ }
  if (res.status === 429) {
    const ra = Number(data.retryAfter || res.headers.get('Retry-After') || 30);
    return { ok: false, error: data.error || '输错太多次，等一下再试', retryAfter: ra };
  }
  if (!res.ok || data.ok === false) return { ok: false, error: data.error || (res.status === 401 ? '口令不对' : '登录失败（' + res.status + '）') };
  return { ok: true, data };
}

function bindLogin() {
  $('login-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (logoutPending) return;
    const input = $('login-pass');
    const pass = input.value;
    if (!pass) { $('login-error').textContent = '先输口令'; return; }
    const b = $('login-btn');
    b.disabled = true;
    $('login-error').textContent = '';
    try {
      const r = await login({ passcode: pass });
      if (!r.ok) {
        $('login-error').textContent = r.retryAfter ? r.error + '（' + r.retryAfter + ' 秒后可再试）' : r.error;
        if (r.retryAfter) lockLogin(r.retryAfter); else b.disabled = false;
        return;
      }
      input.value = '';
      b.disabled = false;
      await enterApp();
    } catch {
      $('login-error').textContent = '连不上这台电脑，检查一下网络。';
      b.disabled = false;
    }
  });
}

function onSignedOut() {
  if (!$('login').hidden) return;
  S.me = Object.assign({}, S.me || {}, { authenticated: false });
  showLogin('登录过期了，重新输口令。');
}

let logoutPending = false;
async function logout(pair) {
  logoutPending = true;
  LS.set('logoutPending', true);
  S.me = { authenticated: false };
  S.project = chatBuilt = null;
  S.composers.clear();
  S.composer = { mode: S.composer.mode, draft: '' };
  clearInterval(enterApp.timer);
  clearTimeout(refreshTimer);
  clearTimeout(homeTimer);
  showLogin('本页已锁，正在确认退出。');
  $('login-pass').disabled = $('login-btn').disabled = true;
  await confirmLogout(pair);
}

async function confirmLogout(pair) {
  // 多个页面同时恢复时，等先发的那一页确认过，再看还需不需要退出。
  const message = typeof navigator !== 'undefined' && navigator.locks
    ? await navigator.locks.request('creatorRemote.logout', tryLogout) : await tryLogout();
  if (!message) {
    $('login-error').textContent = '本页已锁，电脑尚未确认退出。连上后会自动重试。';
    setTimeout(() => confirmLogout(pair), 5000);
    return;
  }
  logoutPending = false;
  $('login-pass').disabled = $('login-btn').disabled = false;
  if (pair) return startSession(pair);
  showLogin(message);
}

async function tryLogout() {
  if (!LS.get('logoutPending', true)) return '其他页面已完成退出。';
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 10000);
  let confirmed;
  try {
    const result = await POST('/api/auth/logout', {}, { quiet401: true, signal: ctl.signal });
    confirmed = result.ok === true;
  } catch (e) {
    confirmed = e.status === 401 && e.data.code === 'unauthorized';
  } finally { clearTimeout(timer); }
  if (!confirmed) return;
  LS.set('logoutPending', false);
  return '已退出登录';
}

/* ───────────────────────── 启动与外壳 ───────────────────────── */

async function boot() {
  applyTheme(LS.get('theme', 'auto'));
  if (window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { if (S.theme === 'auto') applyTheme('auto'); });
  if ('serviceWorker' in navigator && location.protocol !== 'file:') navigator.serviceWorker.register('/sw.js').catch(() => { /* 没有离线壳也照常能用 */ });
  bindLogin();
  buildTabs();
  S.folderByNode = LS.get('folderByNode', {}) || {};
  S.composer.mode = LS.get('mode', 'ask') === 'tell' ? 'tell' : 'ask';

  const pair = takePairToken(window.location, window.history);
  if (LS.get('logoutPending', false)) return logout(pair);
  return startSession(pair);
}

async function startSession(pair) {
  S.me = await reachComputer();
  if (pair && !S.me.authenticated) {
    const r = await login({ pairToken: pair }).catch(() => ({ ok: false, error: '配对失败，请重新扫码' }));
    if (r.ok) { S.me.authenticated = true; await enterApp(); toast('配对成功'); return; }
    showLogin((r.error || '配对码已失效') + '，请在电脑上重新生成。');
    if (r.retryAfter) lockLogin(r.retryAfter);
    return;
  }
  if (S.me.authenticated || S.me.authEnabled === false) { await enterApp(); return; }
  showLogin('');
}

// 打开页面时连不上电脑：不摆登录框（像是要输口令），单独一页说是哪种连不上、下一步做什么，每 5 秒自己再试，连上就接着进
export function downWords(status) {
  if (status >= 502 && status <= 504) return ['电脑上的小薇没开着', '在电脑上打开小薇，这里会自己连上。'];
  return ['手机连不上电脑', '看看手机上的 Tailscale 是不是连着，电脑是不是开着。'];
}
async function whoAmI() {
  try {
    const r = await fetch('/api/auth/me', requestInit('GET'));
    if (r.status >= 500) return { down: r.status };
    return await r.json();
  } catch { return { down: 0 }; }
}
async function reachComputer() {
  for (;;) {
    const me = await whoAmI();
    if (me && me.down === undefined) { $('down').hidden = true; return me; }
    const [title, text] = downWords(me ? me.down : 0);
    $('boot').hidden = true; $('login').hidden = true; $('app').hidden = true; $('down').hidden = false;
    $('down-title').textContent = title; $('down-text').textContent = text;
    await new Promise((resolve) => { const t = setTimeout(resolve, 5000); $('down-btn').onclick = () => { clearTimeout(t); resolve(); }; });
  }
}

async function enterApp() {
  try { const me = await (await fetch('/api/auth/me', requestInit('GET'))).json(); if (me && me.authenticated) S.me = me; } catch { /* 照旧用手上的 */ }   // signed in now: the computer's name comes with it
  $('boot').hidden = true;
  $('login').hidden = true;
  $('app').hidden = false;
  S.tab = LS.get('tab', 'projects');
  if (!TABS.some((t) => t.id === S.tab)) S.tab = 'projects';
  await loadNodes();
  setTab(S.tab, true);
  clearInterval(enterApp.timer);
  enterApp.timer = setInterval(() => { if (!document.hidden && !$('app').hidden) loadNodes(true).catch(() => {}); }, 20000);
}

function buildTabs() {
  const nav = $('tabs');
  nav.textContent = '';
  for (const t of TABS) {
    const b = h('button', { type: 'button', class: 'tab', 'data-tab': t.id, role: 'tab', 'aria-label': t.label });
    b.append(h('span', { class: 'tab-ic' }, icon(t.icon)), h('span', { class: 'tab-label', text: t.label }));
    b.addEventListener('click', () => setTab(t.id));
    nav.append(b);
  }
}

function setTab(id, force) {
  if (S.tab === id && !force) {
    if (id === 'chat') scrollChat(true);
    return;
  }
  S.tab = id;
  LS.set('tab', id);
  for (const b of document.querySelectorAll('.tab')) {
    const on = b.dataset.tab === id;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  }
  for (const v of document.querySelectorAll('.view')) v.classList.toggle('on', v.dataset.view === id);
  renderHeader();
  renderTab();
}

function renderTab() {
  if (!S.node) { renderNoNode(); return; }
  if (S.tab === 'projects') renderProjects();
  else if (S.tab === 'chat') renderChat();
  else if (S.tab === 'badges') renderBadges();
  else if (S.tab === 'files') renderCut();
  else if (S.tab === 'status') renderStatus();
}

function renderNoNode() {
  const v = document.querySelector('.view.on');
  if (!v) return;
  v.textContent = '';
  if (S.nodes.length) { v.append(empty('desktop', '请重新选择电脑', '在上方选一台电脑，再打开项目。')); return; }
  v.append(empty('desktop', '还没有可用的电脑', '这台电脑的远控服务暂时没有回应，过一会儿再刷新试试。', btn('刷新', () => loadNodes(), { cls: 'btn-primary', icon: 'refresh' })));
}

function currentFolder() { return S.project && S.project.node === S.node ? S.project.folder : null; }

function renderHeader() {
  const tab = TABS.find((t) => t.id === S.tab);
  const folder = currentFolder() || S.folderByNode[S.node];
  const node = S.nodes.find((n) => n.id === S.node);
  $('top-kicker').textContent = (node ? node.name || node.id : '电脑') + ' · ' + (tab ? tab.label : '');
  $('top-name').textContent = (S.tab === 'status' || S.tab === 'projects') ? (S.tab === 'status' ? '状态与连接' : '项目') : (folder ? (S.project && S.project.name) || folderName(folder) : '还没打开项目');
  const pill = $('top-state');
  const st = S.project && S.project.node === S.node && S.project.state;
  if (st && st.project && (S.tab === 'chat' || S.tab === 'badges' || S.tab === 'files')) {
    pill.hidden = false;
    pill.textContent = st.project.text || '';
    pill.className = 'state-pill st-' + (st.project.code || 'idle');
  } else pill.hidden = true;
}

/* ───────────────────────── 电脑切换 ───────────────────────── */

function nodeAddress(id) { return S.nodes.find(n => n.id === id)?.url || ''; }
function nodeIdentity(id) { return JSON.stringify([id, nodeAddress(id)]); }

async function loadNodes(quiet) {
  let changed = false;
  try {
    const data = await GET('/api/nodes');
    const before = nodeIdentity(S.node);
    S.nodes = Array.isArray(data.nodes) ? data.nodes : [];
    S.nodes = S.nodes.filter((n, _, all) => all.filter(other => other.id === n.id).length === 1);
    changed = before !== nodeIdentity(S.node);
    S.self = data.self || (S.nodes.find((n) => n.self) || {}).id || '';
  } catch (e) {
    if (!quiet) fail(e);
    if (!S.nodes.length && S.me && S.me.nodeId) { S.nodes = [{ id: S.me.nodeId, name: S.me.nodeName || S.me.nodeId, self: true, online: true, activeJobs: 0 }]; S.self = S.me.nodeId; }
  }
  const saved = LS.get('node', null);
  if (S.node && (changed || !S.nodes.some((n) => n.id === S.node))) { switchNode(null); return; }
  if (!S.node && !S.chooseNode && S.nodes.length) {
    const id = typeof saved === 'string' ? saved : saved?.id;
    const found = S.nodes.find(n => n.id === id);
    // 旧版只记编号，联机电脑的编号可能已被另一台覆盖。本机仍能按列表里的本机标记认出。
    const matches = found && (typeof saved === 'string' ? id === S.self : saved.url === (found.url || ''));
    if (saved !== null && !matches) {
      switchNode(null, id);
      return;
    }
    S.node = id || S.nodes.find(n => n.id === S.self)?.id || S.nodes[0].id;
  }
  renderNodebar();
  renderHeader();
  if (S.tab === 'status' && quiet) renderNodeList();
}

function renderNodebar() {
  const bar = $('nodebar');
  bar.textContent = '';
  for (const n of S.nodes) {
    const on = n.id === S.node;
    const b = h('button', { type: 'button', class: 'node' + (on ? ' on' : '') + (n.online ? '' : ' off'), 'aria-pressed': on ? 'true' : 'false', title: n.error || '' });
    b.append(h('span', { class: 'node-dot', 'aria-label': n.online ? '在线' : '离线' }), h('span', { class: 'node-name', text: n.name || n.id }));
    if (n.activeJobs > 0) b.append(h('span', { class: 'node-jobs', 'aria-label': n.activeJobs + ' 项工作进行中', text: String(n.activeJobs) }));
    b.addEventListener('click', () => switchNode(n.id));
    bar.append(b);
  }
  if (S.nodes.length < 2) {
    const add = h('button', { type: 'button', class: 'node node-add', 'aria-label': '联机另一台电脑' });
    add.append(icon('plus'), h('span', { class: 'node-name', text: '联机电脑' }));
    add.addEventListener('click', () => openAddNodeSheet());
    bar.append(add);
  }
}

function switchNode(id, previous = S.node) {
  if (id && id === S.node) return;
  stopEvents();
  stopCut();
  chatBuilt = null;
  if (!id && previous) {
    delete S.folderByNode[previous];
    LS.set('folderByNode', S.folderByNode);
  }
  S.chooseNode = !id;
  S.node = id;
  LS.set('node', id ? { id, url: nodeAddress(id) } : '');
  S.project = null;
  dropStaleSheet();
  S.projects = null;
  S.tunnels = null;
  S.files = { key: '', rel: '', items: [], more: 0, next: 0, query: '', found: null };
  renderNodebar();
  if (!id) { setTab('projects', true); return; }
  const remembered = S.folderByNode[id];
  if (remembered && S.tab !== 'projects' && S.tab !== 'status') {
    $('view-' + S.tab).textContent = '';
    renderHeader();
    openProject(remembered, { stay: true, quiet: true });
  }
  else { renderHeader(); renderTab(); }
}

/* ───────────────────────── 项目 ───────────────────────── */

async function loadProjects() {
  const node = S.node;
  const [recent, live] = await Promise.allSettled([GET(nv('/api/projects/recent')), GET(nv('/v1/projects'))]);
  if (node !== S.node) return;
  const map = new Map();
  const key = (f) => String(f || '').replace(/[\\/]+$/, '').toLowerCase();
  if (recent.status === 'fulfilled') for (const p of recent.value.projects || []) map.set(key(p.folder), Object.assign({}, p));
  if (live.status === 'fulfilled') {
    for (const s of live.value.sessions || []) {
      const k = key(s.folder);
      const p = map.get(k) || { folder: s.folder, name: folderName(s.folder), running: 0, waiting: 0, seats: 0 };
      p.open = true;
      if (s.busy && !p.running) p.running = 1;
      p.updated = Math.max(Number(p.updated) || 0, Number(s.last_active_t) || 0);
      map.set(k, p);
    }
  }
  const list = [...map.values()].sort((a, b) => (b.open ? 1 : 0) - (a.open ? 1 : 0) || (Number(b.updated) || 0) - (Number(a.updated) || 0));
  S.projects = { node, list, newIn: recent.status === 'fulfilled' ? recent.value.newProjectsIn : '', error: recent.status === 'rejected' && live.status === 'rejected' ? recent.reason : null };
}

// 首页：最上面是最近几个项目做到哪（真实进度，电脑那头算的 /api/progress），下面是全部最近项目和打开别的项目。
// 开着首页时每 15 秒重读一次进度；进度条只在数变了时动，不整页重画。连不上时顶上一条一直挂着的说明，不用一闪就没的提示
const HOME_EVERY = 15000;
// 首页进度卡上「等你回答」几个：电脑那头算的进度（/api/progress）要过一会儿才算上刚问的那一句，手机刚在对话里看到问题卡就回首页时，
// 读到的进度里还没有它，「去回答」要等下一次读（15 秒）才出来。所以手里有这个项目两分钟内读过的状态时，也数一下状态里等你回答的问题，取大的
export const HOME_ASK_FRESH = 120000;
export function homeWaiting(item, project, node, now) {
  const from = Math.max(0, Number(item && item.waiting) || 0);
  if (!item || !project || project.node !== node || !project.stateAt || now - project.stateAt > HOME_ASK_FRESH) return from;
  if (String(project.folder || '').toLowerCase() !== String(item.folder || '').toLowerCase()) return from;
  const asks = (project.state && Array.isArray(project.state.for_owner)) ? project.state.for_owner.length : 0;
  return Math.max(from, asks);
}
let homeTimer = 0;
const pgSeen = new Map();   // 每个项目上次画出来的每一格状态
async function loadProgress() {
  const node = S.node;
  try { const got = await GET(nv('/api/progress')); if (node === S.node) S.progress = { node, list: got.projects || [], at: Date.now(), error: null }; }
  catch (e) { if (node === S.node) S.progress = { node, list: (S.progress && S.progress.node === node && S.progress.list) || [], at: Date.now(), error: e }; }
}
function offlineWords(e) {
  if (!e) return null;
  if (e.status === 0) return ['手机连不上电脑', '看看手机上的 Tailscale 是不是连着，电脑是不是开着。连上了会自己恢复。'];
  if (e.status === 502 || e.status === 503 || e.status === 504) return ['电脑上的小薇没开着', '在电脑上打开小薇，这里会自己连上。'];
  return ['这会儿查不到进度', e.message || '过会儿再试。'];
}
function progressCard(p, first) {
  const v = progressView(p);
  const card = h('article', { class: 'pg pg-' + (p.phase || 'idle') + (first ? ' pg-in' : ''), 'data-folder': p.folder });
  const av = avatarOf({ seat: 'viola', viola: true, code: p.phase === 'working' ? 'running' : 'idle' }, 0, S.avatars[S.node], []);
  const face = h('span', { class: 'ava md', '--tile': av.tile, '--ring': av.ring });
  const img = h('img', { src: avatarUrl(S.node, av, 's'), alt: '', decoding: 'async' });
  img.addEventListener('error', () => { img.remove(); face.append(h('span', { class: 'ava-letter', text: '薇' })); }, { once: true });
  face.append(img);
  const tags = h('span', { class: 'pg-tags' });
  const waiting = homeWaiting(p, S.project, S.node, Date.now());
  if (waiting > 0 && (p.phase === 'working' || waiting > (p.waiting || 0))) tags.append(h('span', { class: 'tag tag-crit', text: '等你回答 ' + waiting }));
  card.append(
    h('header', { class: 'pg-head' }, h('h3', { class: 'pg-name', text: p.name || folderName(p.folder) }), tags, h('span', { class: 'pg-time', text: formatAgo(p.last) })),
    h('p', { class: 'pg-line' }, face, h('span', { text: v.line })));
  if (v.cells.length) {
    const bar = h('div', { class: 'pg-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': String(v.cells.length), 'aria-valuenow': String(v.done), 'aria-label': v.line });
    // 只有这次刚做完、刚开始的那一格有「涨上去」的动画；数没变的格子原样画，15 秒重读一次时不闪
    const before = pgSeen.get(p.folder) || [];
    v.cells.forEach((c, i) => bar.append(h('span', { class: 'pg-cell ' + c.state + (c.film ? ' film' : '') + (c.state !== 'todo' && before[i] !== c.state ? ' grow' : ''), title: c.label, style: '--d:' + (i * 70) + 'ms' }, h('i'))));
    pgSeen.set(p.folder, v.cells.map((c) => c.state));
    // 条下面说下一步（上面那句已经说了现在这步）；交了成片就写成片的名字
    card.append(bar, h('div', { class: 'pg-legend' }, h('span', { text: v.next ? '下一步：' + v.next : v.film ? v.film.name : '' }), h('span', { class: 'pg-end' }, icon('video'), h('span', { text: '成片' }))));
  }
  const acts = h('div', { class: 'pg-acts' });
  if (v.film) acts.append(btn('看成片', () => openFilm(p), { cls: 'btn-primary', icon: 'video' }));
  if (waiting > 0) acts.append(btn('去回答', () => openProject(p.folder), { cls: v.film ? '' : 'btn-primary', icon: 'chat' }));
  if (!(waiting > 0)) acts.append(btn('打开对话', () => openProject(p.folder), { cls: 'btn-ghost', icon: 'chevron' }));
  card.append(acts);
  return card;
}
async function openFilm(p) {
  const opened = await openProject(p.folder, { stay: true });
  if (opened && opened === S.project && opened.node === S.node) openViewer(p.film.rel);
}
// 手机这边已经知道有问题在等、电脑那头的进度还没算上时，过 2 秒就再读一次，不等 15 秒
export const HOME_SOON = 2000;
function homeAhead() {
  const list = (S.progress && S.progress.node === S.node && S.progress.list) || [];
  return list.some((p) => homeWaiting(p, S.project, S.node, Date.now()) > (Number(p.waiting) || 0));
}
function scheduleHome() {
  clearTimeout(homeTimer);
  homeTimer = setTimeout(async () => {
    if (!S.node || S.tab !== 'projects' || document.hidden || $('app').hidden) { scheduleHome(); return; }
    const was = JSON.stringify(S.progress && S.progress.list), err = S.progress && S.progress.error;
    await loadProgress();
    if (S.node && S.progress && S.tab === 'projects' && (JSON.stringify(S.progress.list) !== was || !!S.progress.error !== !!err)) paintProgress(false);
    scheduleHome();
  }, homeAhead() ? HOME_SOON : HOME_EVERY);
}
function paintProgress(first) {
  const box = $('home-progress');
  if (!box) return;
  const pr = S.progress && S.progress.node === S.node ? S.progress : null;
  box.textContent = '';
  const off = pr && offlineWords(pr.error);
  if (off) box.append(h('div', { class: 'banner warn', role: 'status' }, h('b', { text: off[0] }), h('span', { text: off[1] }), btn('再试一次', async () => { await loadProgress(); paintProgress(false); }, { cls: 'btn-sm' })));
  const list = pr ? pr.list : [];
  if (!pr) { box.append(skeleton(2)); return; }
  if (!list.length && !off) { box.append(empty('projects', '还没有在做的片子', '在电脑上交代一件活，这里就能看到做到哪了。')); return; }
  list.forEach((p, i) => { const c = progressCard(p, first); if (first) c.style.setProperty('--i', String(i)); box.append(c); });
}

async function renderProjects() {
  const v = $('view-projects');
  const first = !S.progress || S.progress.node !== S.node;
  if (!S.avatars[S.node]) loadAvatarManifest().then(() => { if (S.tab === 'projects') paintProgress(false); });
  v.textContent = '';
  v.append(h('section', { id: 'home-progress', class: 'home-progress' }));
  paintProgress(first);
  const lower = h('section', { class: 'home-all' });
  v.append(lower);
  const tasks = [loadProgress().then(() => { if (S.tab === 'projects') paintProgress(first); })];
  if (!S.projects || S.projects.node !== S.node) { lower.append(skeleton(3)); tasks.push(loadProjects().catch((e) => fail(e))); }
  await Promise.all(tasks);
  scheduleHome();
  if (S.tab !== 'projects') return;
  lower.textContent = '';
  const head = h('div', { class: 'section-head' }, h('h2', { text: '全部项目' }), iconBtn('refresh', '刷新', async (ev) => { await busy(ev.currentTarget, async () => { S.projects = null; await renderProjects(); }); }));
  lower.append(head);
  const list = (S.projects && S.projects.list) || [];
  if (S.projects && S.projects.error) lower.append(h('p', { class: 'inline-error', text: S.projects.error.message }));
  if (!list.length) lower.append(empty('projects', '还没有最近项目'));
  const ul = h('div', { class: 'proj-list' });
  for (const p of list) ul.append(projectCard(p));
  lower.append(ul, openForm());
}

function projectCard(p) {
  const cur = currentFolder();
  const isCur = cur && cur.toLowerCase() === String(p.folder).toLowerCase();
  const card = h('button', { type: 'button', class: 'proj' + (isCur ? ' cur' : '') });
  const tags = h('div', { class: 'proj-tags' });
  if (p.running > 0) tags.append(h('span', { class: 'tag tag-busy' }, h('i', { class: 'pulse' }), '在干活' + (p.running > 1 ? ' ' + p.running : '')));
  if (p.waiting > 0) tags.append(h('span', { class: 'tag tag-crit', text: '等你回复 ' + p.waiting }));
  if (p.open) tags.append(h('span', { class: 'tag tag-accent', text: '已打开' }));
  if (p.seats > 0) tags.append(h('span', { class: 'tag', text: p.seats + ' 位成员' }));
  card.append(
    h('span', { class: 'proj-ic' }, icon('projects')),
    h('span', { class: 'proj-main' },
      h('span', { class: 'proj-name', text: p.name || folderName(p.folder) }),
      h('span', { class: 'proj-path', text: p.folder }),
      tags.childNodes.length ? tags : null),
    h('span', { class: 'proj-side' }, h('span', { class: 'proj-time', text: formatAgo(p.updated) }), icon('chevron', 'chev')),
  );
  card.addEventListener('click', () => busy(card, () => openProject(p.folder)));
  return card;
}

// 例子写电脑平常放项目的文件夹，照着填建得成；电脑没报这个位置（旧版、还没建过项目）时只写文件夹名
export function newProjectExample(where) {
  const top = String(where || '小薇项目');
  return '例如 ' + (/[\\/]$/.test(top) ? top : top + (top.startsWith('/') ? '/' : '\\')) + '短片';
}

function openForm() {
  const input = h('input', { type: 'text', class: 'input mono', placeholder: newProjectExample(S.projects && S.projects.newIn),autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'go', 'aria-label': '项目文件夹路径' });
  const name = h('input', { type: 'text', class: 'input', placeholder: '项目名（新建时可选）', autocomplete: 'off', enterkeyhint: 'done', 'aria-label': '项目名' });
  const open = btn('打开', null, { cls: 'btn-primary', icon: 'open' });
  const init = btn('新建', null, { icon: 'plus' });
  open.addEventListener('click', () => { const f = input.value.trim(); if (!f) { toast('先填文件夹路径'); input.focus(); return; } busy(open, () => openProject(f)); });
  init.addEventListener('click', () => {
    const f = input.value.trim();
    if (!f) { toast('先填文件夹路径'); input.focus(); return; }
    busy(init, async () => {
      const identity = nodeIdentity(S.node);
      await POST(nv('/v1/projects/init'), name.value.trim() ? { folder: f, name: name.value.trim() } : { folder: f });
      if (identity !== nodeIdentity(S.node)) return;
      toast('项目已建好');
      await openProject(f);
    });
  });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') open.click(); });
  return h('div', { class: 'card open-card' },
    h('h3', { class: 'card-title', text: '打开或新建项目' }),
    h('p', { class: 'card-sub', text: '填电脑上的文件夹路径' }),
    input, name, h('div', { class: 'row-btns' }, open, init));
}

let opening = 0;
async function openProject(folder, opt) {
  const request = ++opening;
  const o = opt || {};
  const node = S.node, identity = nodeIdentity(node);
  try {
    const got = await POST(nv('/v1/projects/open'), { folder, keep_open: false });
    const real = (got && got.folder) || folder;
    if (request !== opening || identity !== nodeIdentity(S.node) || $('app').hidden) return;
    const key = JSON.stringify([identity, real]);
    const mode = S.composer.mode;
    if (!S.composer.draft && !S.composer.sending) S.composers.delete(S.composer.key);
    S.composer = S.composers.get(key) || { key, draft: '', to: null };
    S.composer.mode = mode;
    S.composers.set(key, S.composer);
    S.folderByNode[node] = real;
    LS.set('folderByNode', S.folderByNode);
    S.project = { node, folder: real, name: (got && got.state && got.state.project && got.state.project.name) || folderName(real), state: (got && got.state) || null, events: [], ids: new Set(), cursor: null, names: {}, loaded: false, opened: {} };
    S.files = { key: '', rel: '', items: [], more: 0, next: 0, query: '', found: null };
    S.projects = null;
    dropStaleSheet();
    const opened = S.project;
    await refreshProject(true);
    if (opened !== S.project || identity !== nodeIdentity(S.node) || $('app').hidden) return;
    // A later click can fail before it replaces this project. Keep its messages live either way.
    startEvents();
    if (request !== opening) return;
    if (o.stay) { renderHeader(); renderTab(); } else setTab('chat', true);
    return opened;
  } catch (e) {
    if (request !== opening || identity !== nodeIdentity(S.node)) return;
    if (o.quiet) { S.project = null; renderHeader(); renderTab(); return; }
    throw e;
  }
}

async function ensureProject() {
  if (S.project && S.project.node === S.node) return true;
  const remembered = S.folderByNode[S.node];
  if (!remembered) return false;
  try { await openProject(remembered, { stay: true, quiet: true }); } catch { return false; }
  return !!(S.project && S.project.node === S.node);
}

function noProject(v) {
  v.textContent = '';
  v.append(empty('projects', '先打开一个项目', '选一个最近项目，或者新建一个。', btn('去选项目', () => setTab('projects'), { cls: 'btn-primary' })));
}

/* ── 项目数据：时间线 + 状态 + 事件流 ── */

let refreshTimer = 0;
let refreshing = null;
function scheduleRefresh(ms) {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => refreshProject(false).catch(() => {}), ms === undefined ? 250 : ms);
}

async function refreshProject(first, retry = false) {
  const p = S.project;
  if (!p) return;
  while (refreshing) { await refreshing; if (S.project !== p) return; }
  const connection = evCtl?.connected ? evCtl : null;
  const missing = retry && connection && connection.missing;
  if (retry && !missing) return;
  refreshing = (async () => {
    const [tl, st, talk] = await Promise.allSettled([
      missing && !missing.timeline ? null : GET(nv('/v1/projects/timeline', { folder: p.folder, after: p.cursor || undefined })),
      missing && !missing.state ? null : GET(nv('/v1/projects/state', { folder: p.folder })),
      first ? POST(nv('/v1/projects/talk'), { folder: p.folder }) : Promise.resolve(null),
    ]);
    if (S.project !== p) return;
    let added = 0;
    if (tl.status === 'fulfilled' && Array.isArray(tl.value?.events)) {
      for (const e of tl.value.events || []) {
        if (!e || p.ids.has(e.id)) continue;
        p.ids.add(e.id);
        p.events.push(e);
        added++;
      }
      if (tl.value.cursor) p.cursor = tl.value.cursor;
      if (added > 1) p.events.sort((a, b) => (a.t - b.t) || ((a.seq || 0) - (b.seq || 0)));
      if (p.events.length > 600) { const cut = p.events.splice(0, p.events.length - 600); for (const e of cut) p.ids.delete(e.id); p.trimmed = true; }
    } else if (first) fail(tl.reason);
    if (st.status === 'fulfilled' && st.value?.state) {
      p.state = st.value.state; p.stateAt = Date.now();
      if (p.state.names) p.names = p.state.names;
      if (p.state.project && p.state.project.name) p.name = p.state.project.name;
    }
    if (talk.status === 'fulfilled' && talk.value && talk.value.talk) {
      const t = talk.value.talk;
      if (t.names && typeof t.names === 'object') p.names = Object.assign({}, t.names, p.names);
      if (t.projectName && !p.name) p.name = t.projectName;
    }
    if (connection && evCtl === connection && connection.connected) {
      const timeline = (!missing || missing.timeline) && !Array.isArray(tl.value?.events);
      const state = (!missing || missing.state) && !st.value?.state;
      if (timeline || state) {
        connection.missing = { timeline, state };
        setLive(false, true);
        pollProject();
      } else {
        connection.missing = null;
        setLive(true);
        clearInterval(pollTimer);
        pollTimer = 0;
      }
    }
    p.loaded = true;
    renderHeader();
    if (S.tab === 'chat') renderChat(added > 0);
    else if (S.tab === 'badges') renderBadges();
  })();
  try { await refreshing; } finally { refreshing = null; }
}

// 事件流：fetch 读 text/event-stream（带 Cookie、能读带名字的事件），断了按 1、2、4……30 秒退避重连
let evCtl = null;
let evRetry = 0;
let evTimer = 0;
let pollTimer = 0;

function pollProject() {
  if (pollTimer) return;
  pollTimer = setInterval(() => {
    if (document.hidden || refreshing || !S.project) return;
    refreshProject(false, !!evCtl?.missing).catch(() => {});
  }, 8000);
}

function stopEvents(keepPolling = false) {
  if (evCtl) { evCtl.abort(); evCtl = null; }
  clearTimeout(evTimer);
  if (!keepPolling) { clearInterval(pollTimer); pollTimer = 0; }
}

function startEvents() {
  const p = S.project;
  stopEvents(!!p && !document.hidden && evCtl?.project === p);
  if (!p || document.hidden) return;
  const ctl = new AbortController();
  evCtl = ctl;
  ctl.project = p;
  setLive(false, p.stale);
  const url = nodeUrl(p.node, '/v1/events', { folder: p.folder });
  (async () => {
    let res;
    try {
      res = await fetch(url, { method: 'GET', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'text/event-stream' }, signal: ctl.signal });
    } catch (e) { if (ctl.signal.aborted) return; return retryEvents(ctl); }
    if (evCtl !== ctl || S.project !== p) return;
    if (res.status === 401) { onSignedOut(); return; }
    if (res.status === 502) {
      const bad = await res.json().catch(() => null);
      if (bad && bad.code === 'peer_auth_failed') { notePeerAuth(bad); return; }   // 对端口令失效：不停重连没有用，本机登录不动
      return retryEvents(ctl);
    }
    if (!res.ok || !res.body) return retryEvents(ctl);
    evRetry = 0;
    ctl.connected = true;
    pollProject();
    scheduleRefresh(50);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true }).replace(/\r\n/g, '\n');
        let i;
        while ((i = buf.indexOf('\n\n')) >= 0) {
          const block = buf.slice(0, i);
          buf = buf.slice(i + 2);
          onEventBlock(block);
        }
      }
    } catch { /* 断了，下面重连 */ }
    if (!ctl.signal.aborted) retryEvents(ctl);
  })();
}

function onEventBlock(block) {
  let type = 'message';
  let data = '';
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue;
    const k = line.indexOf(':');
    const field = k < 0 ? line : line.slice(0, k);
    const val = k < 0 ? '' : line.slice(k + 1).replace(/^ /, '');
    if (field === 'event') type = val;
    else if (field === 'data') data += (data ? '\n' : '') + val;
  }
  if (!data && type === 'message') return;
  scheduleRefresh(type === 'event' ? 120 : 300);
}

function retryEvents(ctl) {
  if (evCtl !== ctl) return;
  ctl.connected = false;
  ctl.missing = null;
  setLive(false, true);
  const wait = Math.min(30000, 1000 * Math.pow(2, evRetry++));
  evTimer = setTimeout(() => { if (evCtl === ctl) startEvents(); }, wait);
  pollProject();
}

function setLive(on, stale = false) {
  if (S.project) { S.project.live = on; S.project.stale = stale; }
  const dot = document.querySelector('.live-dot');
  if (dot) { dot.classList.toggle('on', on); dot.title = on ? '实时连接中' : '正在重连'; }
  const note = document.querySelector('.sync-note');
  if (note) note.hidden = !stale;
}

if (HAS_DOM) {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) { stopEvents(); return; }
    if (S.project && !$('app').hidden) { startEvents(); scheduleRefresh(0); }
    if (!$('app').hidden) loadNodes(true).catch(() => {});
  });
}

/* ───────────────────────── 对话 ───────────────────────── */

function nameOf(seat) {
  const p = S.project;
  if (!seat) return '';
  if (seat === 'owner') return '我';
  if (seat === 'desk') return '软件';
  const s = seatsOf().find((x) => seatId(x) === seat);
  if (s) return seatTitle(s);
  return (p && p.names && p.names[seat]) || seat;
}

function seatsOf() { return (S.project && S.project.state && Array.isArray(S.project.state.seats)) ? S.project.state.seats : []; }

function seatIndex(id) { const i = seatsOf().findIndex((s) => seatId(s) === id); return i < 0 ? 0 : i; }

function miniAvatar(id, size) {
  const seat = seatsOf().find((s) => seatId(s) === id) || { seat: id, viola: id === 'viola' };
  const av = avatarOf(seat, seatIndex(id), S.avatars[S.node], seatsOf());
  const box = h('span', { class: 'ava ' + (size || 'sm'), '--tile': av.tile, '--ring': av.ring });
  const img = h('img', { src: avatarUrl(S.node, av, 's'), alt: '', loading: 'lazy', decoding: 'async' });
  img.addEventListener('error', () => { img.remove(); box.append(h('span', { class: 'ava-letter', text: nameOf(id).slice(0, 1) })); }, { once: true });
  box.append(img);
  return box;
}

async function loadAvatarManifest() {
  const node = S.node;
  if (S.avatars[node]) return;
  try { S.avatars[node] = await GET(nodeUrl(node, '/api/avatars/manifest.json')); } catch { S.avatars[node] = { palette: DEFAULT_PALETTE }; }
}

let chatBuilt = null;

// added：这次刷新有没有新消息；不传表示刚切到对话页（直接滚到底）
async function renderChat(added) {
  const v = $('view-chat');
  if (!(await ensureProject())) { chatBuilt = null; noProject(v); return; }
  if (S.tab !== 'chat') return;
  if (!S.avatars[S.node]) loadAvatarManifest().then(() => { if (S.tab === 'chat' && chatBuilt) { chatBuilt.blocks = []; chatBuilt.flow.textContent = ''; paintMessages(); paintMembers(); } });
  const p = S.project;
  let rebuilt = false;
  if (!chatBuilt || chatBuilt.project !== p || !v.contains(chatBuilt.list)) { buildChat(v, p); rebuilt = true; }
  const l = chatBuilt.list;
  const nearBottom = l.scrollHeight - l.scrollTop - l.clientHeight < 160;
  paintMessages();
  if (rebuilt || added === undefined) paintMembers();
  paintComposerState();
  if (S.composer.pending) { const id = S.composer.pending; S.composer.pending = null; mention(id); }
  if (added === undefined || rebuilt || (added && nearBottom)) scrollChat(true);
}

function buildChat(v, p) {
  v.textContent = '';
  const list = h('div', { class: 'msgs', role: 'log', 'aria-live': 'polite' });
  const flow = h('div', { class: 'flow' });
  const tail = h('div', { class: 'tail' });
  list.append(flow, tail);
  const members = h('div', { class: 'members', role: 'toolbar', 'aria-label': '点成员 @ 他' });
  const ta = h('textarea', { class: 'composer-input', rows: '1', placeholder: '说点什么，或者 @ 一位成员', enterkeyhint: 'send', 'aria-label': '消息' });
  const composer = S.composer;
  ta.value = composer.draft;
  ta.addEventListener('input', () => { composer.draft = ta.value; composer.edited = true; autosize(ta); syncTarget(ta); });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && window.matchMedia('(hover: hover)').matches) { e.preventDefault(); send(); } });
  const seg = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': '发送方式' });
  for (const [mode, label, tip] of [['ask', '发话', '交代一件事，成员会开工'], ['tell', '插话', '给正在干活的成员补一句，不会另起一件事']]) {
    const b = h('button', { type: 'button', class: 'seg-b', role: 'radio', 'data-mode': mode, title: tip, text: label });
    b.addEventListener('click', () => { S.composer.mode = mode; LS.set('mode', mode); paintComposerState(); });
    seg.append(b);
  }
  const sendB = h('button', { type: 'button', class: 'send', 'aria-label': '发送' }, icon('send'));
  sendB.disabled = !!composer.sending;
  sendB.addEventListener('click', () => send());
  const stopB = h('button', { type: 'button', class: 'stop', 'aria-label': '停止所有成员的工作' }, icon('stop'));
  stopB.addEventListener('click', () => confirmStop());
  const target = h('div', { class: 'target', hidden: true });
  const liveDot = h('span', { class: 'live-dot' + (p.live ? ' on' : ''), title: p.live ? '实时连接中' : '正在重连' });
  const note = h('p', { class: 'sync-note field-note', text: '正在重新读取，进度可能不是最新的。', hidden: !p.stale });
  const box = h('div', { class: 'composer' },
    members,
    target,
    h('div', { class: 'composer-box' }, note, ta, h('div', { class: 'composer-bar' }, liveDot, seg, h('span', { class: 'grow' }), stopB, sendB)));
  v.append(list, box);
  chatBuilt = { project: p, list, flow, tail, blocks: [], tailSig: '', members, ta, seg, sendB, stopB, target };
  autosize(ta);
  syncTarget(ta);
}

function autosize(ta) {
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 132) + 'px';
}

function recipient(text) {
  const choice = S.composer.choice, value = text.trimStart();
  if (choice && value.startsWith(choice.prefix) && !/\S/.test(value.charAt(choice.prefix.length))) {
    const seat = seatsOf().find(s => seatId(s) === choice.id);
    const stale = !seat || '@' + seatTitle(seat) !== choice.prefix;
    return { to: choice.id, text: value.slice(choice.prefix.length).trim(), stale };
  }
  S.composer.choice = null;
  return parseMention(text, seatsOf());
}

function syncTarget(ta) {
  if (!chatBuilt) return;
  const m = recipient(ta.value);
  S.composer.to = m.to;
  const t = chatBuilt.target;
  if (m.to) {
    t.hidden = false;
    t.textContent = '';
    const seat = seatsOf().find((s) => seatId(s) === m.to);
    t.append(miniAvatar(m.to, 'xs'), h('span', { text: m.stale ? '请重新选择成员' : '发给 ' + nameOf(m.to) }), ...(seatReadOnly(seat) ? [h('span', { class: 'ro', text: '只读' })] : []));
    const x = iconBtn('close', '不指定成员', () => { ta.value = recipient(ta.value).text; S.composer.choice = null; S.composer.draft = ta.value; syncTarget(ta); ta.focus(); }, 'xs');
    t.append(x);
  } else t.hidden = true;
  for (const c of chatBuilt.members.querySelectorAll('.chip')) c.classList.toggle('on', c.dataset.seat === m.to);
}

function paintMembers() {
  if (!chatBuilt) return;
  const box = chatBuilt.members;
  box.textContent = '';
  const seats = seatsOf();
  if (!seats.length) { box.hidden = true; return; }
  box.hidden = false;
  box.append(h('span', { class: 'members-at' }, icon('at')));
  seats.forEach((s) => {
    const id = seatId(s);
    const c = h('button', { type: 'button', class: 'chip' + (seatRunning(s) ? ' busy' : ''), 'data-seat': id, 'aria-label': '@' + seatTitle(s) });
    c.append(miniAvatar(id, 'xs'), h('span', { class: 'chip-name', text: seatTitle(s) }));
    if (seatReadOnly(s)) c.append(h('span', { class: 'ro', text: '只读' }));
    c.addEventListener('click', () => mention(id));
    box.append(c);
  });
  syncTarget(chatBuilt.ta);
}

function mention(id) {
  if (S.tab !== 'chat' || !chatBuilt || chatBuilt.project !== S.project) { S.composer.pending = id; if (S.tab !== 'chat') setTab('chat'); return; }
  const ta = chatBuilt.ta;
  const prefix = '@' + nameOf(id);
  ta.value = prefix + ' ' + recipient(ta.value).text;
  S.composer.choice = { id, prefix };
  S.composer.edited = true;
  S.composer.draft = ta.value;
  autosize(ta);
  syncTarget(ta);
  ta.focus();
  try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch { /* 有的输入法不让设 */ }
}

function paintComposerState() {
  if (!chatBuilt) return;
  for (const b of chatBuilt.seg.querySelectorAll('.seg-b')) {
    const on = b.dataset.mode === S.composer.mode;
    b.classList.toggle('on', on);
    b.setAttribute('aria-checked', on ? 'true' : 'false');
  }
  const st = S.project && S.project.state;
  const working = !!(st && st.project && st.project.code === 'working');
  chatBuilt.stopB.hidden = !working;
  chatBuilt.ta.placeholder = S.composer.mode === 'tell' ? '补一句给正在干活的成员' : '说点什么，或者 @ 一位成员';
}

async function send() {
  const p = S.project;
  if (!currentFolder() || !chatBuilt || chatBuilt.project !== p) return;
  const composer = S.composer;
  if (composer.sending) return;
  const raw = chatBuilt.ta.value;
  const m = recipient(raw);
  if (m.stale) { toast('请重新选择成员'); return; }
  if (!m.text) { toast(m.to ? '写上要对 ' + nameOf(m.to) + ' 说的话' : '先写点什么'); return; }
  const body = { folder: p.folder, text: m.text };
  if (m.to) body.to = m.to;
  const prefix = m.to ? '@' + nameOf(m.to) + ' ' : '';
  composer.sending = true;
  composer.edited = false;
  composer.draft = raw;
  await busy(chatBuilt.sendB, async () => {
    await POST(nv(composer.mode === 'tell' ? '/v1/projects/tell' : '/v1/projects/ask'), body);
    if (!composer.edited && composer.draft === raw) {
      composer.draft = prefix;
      if (S.composer === composer && chatBuilt && chatBuilt.project === S.project && chatBuilt.ta.value === raw) {
        chatBuilt.ta.value = prefix;
        autosize(chatBuilt.ta);
      }
    }
    if (S.project === p) { scheduleRefresh(0); scrollChat(true); }
  });
  composer.sending = false;
  if (S.composer === composer && chatBuilt) chatBuilt.sendB.disabled = false;
}

function confirmStop(seat) {
  const lock = contextOf(seat);
  if (!stillHere(lock)) return;
  const who = seat ? nameOf(seat) : '所有成员';
  openSheet({
    lock, title: '停止' + who + '的工作？',
    body: [h('p', { class: 'sheet-text', text: seat ? '会停下 ' + who + ' 手上正在做的事，已经写好的文件不会删。' : '会停下这个项目里正在做的所有事，已经写好的文件不会删。' })],
    actions: [
      { label: '先不停', cls: 'btn-ghost', close: true },
      { label: '停止', cls: 'btn-danger', icon: 'stop', run: async () => { if (!stillHere(lock)) return; await POST(nodeUrl(lock.nodeId, '/v1/projects/cancel'), { folder: lock.folder, seat }); toast('已停止'); scheduleRefresh(0); } },
    ],
  });
}

function scrollChat(force) {
  if (!chatBuilt) return;
  const l = chatBuilt.list;
  requestAnimationFrame(() => { if (force || l.scrollHeight - l.scrollTop - l.clientHeight < 200) l.scrollTop = l.scrollHeight; });
}

const WORK_ICON = { say: 'chat', wrote: 'pen', did: 'spark', checks: 'shield', end: 'check', trouble: 'status', pushback: 'refresh', wait: 'status', quiet: 'status', start: 'spark', note: 'chat', seat_spawned: 'plus', seat_retired: 'close' };

// 干活记录里的一行字（核心写的）：不露「退出码」，不露本机完整路径和软件自己的 .creator 路径。和电脑版 chat.js 的 workWords 是同一套规矩。
// workWords:begin
const WORK_CREATOR = /(?:\.[\\/])?\.creator(?![\w])(?:[\\/]((?:[^\s，。；：:"'`<>|\\/]+[\\/])*)([^\s，。；：:"'`<>|\\/]*))?/g;
const WORK_LOCAL = /(?<![A-Za-z0-9])(?:file:\/\/\/?)?[A-Za-z]:[\\/](?:[^\s<>"'`|*?()（）\][，。、；：]*[\\/])*([^\s<>"'`|*?()（）\][\\/，。、；：]+)/g;
export function workWords(text) {
  let t = String(text == null ? '' : text);
  const bg = t.match(/^后台命令(?:结束了，退出码\s*(-?\d+)|超过时间上限，被软件停掉了)/);
  if (bg) t = bg[1] == null ? '它在后台跑的命令跑太久，被软件停掉了' : bg[1] === '0' ? '它在后台跑的命令跑完了' : '它在后台跑的命令没有跑成功';
  return t.replace(WORK_LOCAL, '$1').replace(/[（(]\s*退出码\s*-?\d+\s*[）)]/g, '').replace(/[，,]?\s*退出码\s*-?\d+/g, '').replace(WORK_CREATOR, (m, dir, name) => name || '软件的工作文件夹');
}
// workWords:end

// 消息分段：连续的成员活动收成一条可展开的活动条，其余每条一段。每段有固定的 key，
// 刷新时只重画变了的尾巴，已经展开的活动条、气泡里打开的预览、写了一半的回复都不会被冲掉。
export function blocksOf(events) {
  const out = [];
  for (const e of events) {
    const last = out[out.length - 1];
    if (e.layer === 'work') {
      if (last && last.work) { last.events.push(e); continue; }
      out.push({ key: 'w:' + e.id, work: true, events: [e] });
    } else out.push({ key: 'c:' + e.id, work: false, events: [e] });
  }
  return out;
}

function paintMessages() {
  const p = S.project;
  const cb = chatBuilt;
  if (!p.loaded) { cb.flow.textContent = ''; cb.blocks = []; cb.flow.append(skeleton(3, 'msg')); return; }
  const next = blocksOf(p.events);
  let same = 0;
  while (same < cb.blocks.length && same < next.length && cb.blocks[same].key === next[same].key && cb.blocks[same].n === next[same].events.length) same++;
  if (p.trimmed && !cb.trimmedShown) same = 0;
  if (same === 0) {
    cb.flow.textContent = '';
    cb.blocks = [];
    if (p.trimmed) { cb.flow.append(h('p', { class: 'sys', text: '更早的记录在电脑上查看' })); cb.trimmedShown = true; }
    if (!next.length) cb.flow.append(h('div', { class: 'flow-empty' }, empty('chat', '还没有对话', '直接说要做什么')));
  } else if (same < cb.blocks.length) {
    const kids = [...cb.flow.children].filter((c) => c.dataset.block !== undefined);
    for (let i = same; i < kids.length; i++) kids[i].remove();
    cb.blocks.length = same;
  }
  for (let i = same; i < next.length; i++) {
    const blk = next[i];
    const el = blk.work ? workFold(blk.events, blk.key) : chatItem(blk.events[0]);
    el.dataset.block = blk.key;
    cb.flow.append(el);
    cb.blocks.push({ key: blk.key, n: blk.events.length });
  }
  // 尾部：门禁卡片和等你回答的问题，内容变了才重画；写了一半的回复存在 p.drafts 里
  const asks = (p.state && p.state.for_owner) || [];
  const lastChecks = [...p.events].reverse().find((e) => e.kind === 'checks');
  const sig = JSON.stringify([asks.map((q) => q.id), lastChecks && lastChecks.id, p.events.filter((e) => e.kind === 'waive').length]);
  if (sig !== cb.tailSig) {
    cb.tailSig = sig;
    cb.tail.textContent = '';
    for (const card of gateCards()) cb.tail.append(card);
    for (const q of asks) cb.tail.append(askCard(q));
  }
}

function chatItem(e) {
  if (e.kind === 'seat_added' || e.kind === 'seat_removed' || e.kind === 'waive' || (e.kind === 'checks_changed' && !e.version)) return h('p', { class: 'sys', text: e.text });
  if (e.kind === 'checks_changed' && e.version) {
    const ok = btn('同意新检查', null, { cls: 'btn-primary btn-sm', icon: 'check' });
    ok.addEventListener('click', () => busy(ok, async () => { await POST(nv('/v1/checks/approve'), { folder: S.project.folder, version: e.version }); toast('已同意'); scheduleRefresh(0); }));
    return h('div', { class: 'gate' }, h('div', { class: 'gate-hd' }, icon('shield'), h('b', { text: '检查规则有改动' })), h('p', { class: 'gate-text', text: e.text }), h('div', { class: 'row-btns' }, ok));
  }
  const mine = e.seat === 'owner';
  const row = h('div', { class: 'msg' + (mine ? ' mine' : '') });
  const bubble = h('div', { class: 'bubble' });
  if (!mine) row.append(miniAvatar(e.seat));
  const meta = h('div', { class: 'msg-meta' });
  if (!mine) meta.append(h('b', { text: nameOf(e.seat) }));
  if (e.to && e.to !== 'owner' && mine) meta.append(h('span', { text: '对 ' + nameOf(e.to) + (e.kind === 'tell' ? ' 插话' : '') }));
  else if (e.to && e.to !== 'owner' && !mine) meta.append(h('span', { text: '→ ' + nameOf(e.to) }));
  if (e.kind === 'ask' && e.to === 'owner') meta.append(h('span', { class: 'tag tag-crit sm', text: '问你' }));
  meta.append(h('time', { text: clock(e.t) }));
  const files = (e.files || []).filter((f) => typeof f === 'string' && mediaKind(f));
  bubble.append(richText(e.text, files));
  const refs = findRefs(e.text).map((r) => r.rel);   // 附件那排照旧：正文小片先读照写的，带来的那份在这排里一直点得到
  const extra = files.filter((f) => !refs.includes(f));
  if (extra.length) bubble.append(h('div', { class: 'refs' }, extra.slice(0, 8).map((f) => refChip(f, bubble))));
  row.append(h('div', { class: 'msg-col' }, meta, bubble));
  return row;
}

function clock(t) {
  if (!t) return '';
  const d = new Date(Number(t) * 1000);
  const now = new Date();
  const hm = String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  return d.toDateString() === now.toDateString() ? hm : (d.getMonth() + 1) + '/' + d.getDate() + ' ' + hm;
}

// 正文：文字原样，里面提到的项目文件变成可点的小片，点了在气泡里就地预览
function richText(text, files) {
  const s = String(text || '');
  const box = h('div', { class: 'text' });
  const refs = findRefs(s);
  if (!refs.length) { box.textContent = s; return box; }
  let at = 0;
  const holder = h('div', { class: 'inline-previews' });
  for (const r of refs) {
    if (r.index > at) box.append(document.createTextNode(s.slice(at, r.index)));
    box.append(refChip(r.rel, holder, true, refChoices(r.rel, files), refNear(r.rel, files)));
    at = r.index + r.rel.length;
  }
  if (at < s.length) box.append(document.createTextNode(s.slice(at)));
  return h('div', null, box, holder);
}

function refChip(rel, holder, inline, choices = [rel], near = []) {
  const kind = mediaKind(rel) || 'file';
  const b = h('button', { type: 'button', class: 'ref' + (inline ? ' inline' : ''), title: rel });
  b.append(icon(kind === 'text' ? 'file' : kind), h('span', { text: inline ? rel : folderName(rel) }));
  const project = S.project;
  function show(path) {
    if (S.project !== project) return;
    if (kind === 'text' || kind === 'file') { openViewer(path, undefined, near); return; }
    const key = 'pv-' + path;
    const old = [...holder.children].find((c) => c.dataset.key === key);
    if (old) { old.remove(); b.classList.remove('on'); return; }
    b.classList.add('on');
    holder.append(inlinePreview(path, kind, key, near));
  }
  b.addEventListener('click', () => {
    if (choices.length === 1) return show(choices[0]);
    openSheet({ lock: contextOf(), title: '请选择要打开的文件',
      actions: choices.map(path => ({ label: path, run: () => show(path) })) });
  });
  return b;
}

// 照写的那份打不开时，列出附件里对得上的几份，点哪份看哪份
function nearFiles(near) {
  const holder = h('div', { class: 'inline-previews' });
  return near.length ? [h('p', { class: 'pv-err', text: '这条消息带的文件里有名字对得上的，点开看：' }), h('div', { class: 'refs' }, near.map((path) => refChip(path, holder, true))), holder] : [];
}

function inlinePreview(rel, kind, key, near = []) {
  const box = h('div', { class: 'pv', 'data-key': key });
  const url = rawFileUrl(S.node, S.project.folder, rel);
  let media;
  if (kind === 'image') media = h('img', { src: url, alt: rel, loading: 'lazy', decoding: 'async' });
  else if (kind === 'video') media = h('video', { src: url, controls: true, playsinline: true, preload: 'metadata' });
  else media = h('audio', { src: url, controls: true, preload: 'metadata' });
  const name = h('span', { class: 'pv-name', text: rel });
  media.addEventListener('error', () => {
    box.textContent = ''; box.append(h('p', { class: 'pv-err', text: '这个文件打不开。' }), ...nearFiles(near));
  });
  if (kind !== 'audio') unmadeNote(S.node, S.project.folder, rel, (n) => box.append(n));
  box.append(media, h('div', { class: 'pv-bar' }, name, iconBtn('expand', '全屏查看', () => openViewer(rel), 'xs')));
  return box;
}

function workFold(items, key) {
  const who = [...new Set(items.map((e) => e.seat).filter((s) => s && s !== 'desk'))];
  const last = items[items.length - 1];
  const p = S.project;
  p.openFolds = p.openFolds || new Set();
  const d = h('details', { class: 'act', open: p.openFolds.has(key) || null });
  d.addEventListener('toggle', () => { if (d.open) p.openFolds.add(key); else p.openFolds.delete(key); });
  const sum = h('summary', null,
    h('span', { class: 'act-avas' }, who.slice(0, 3).map((id) => miniAvatar(id, 'xs'))),
    h('span', { class: 'act-text' }, h('b', { text: who.length ? who.map(nameOf).slice(0, 2).join('、') + (who.length > 2 ? ' 等' : '') : '软件' }), h('span', { text: ' · ' + items.length + ' 条活动' })),
    h('span', { class: 'act-last', text: workWords(last.text) }),
    icon('chevron', 'chev'));
  d.append(sum);
  const ul = h('ul', { class: 'act-list' });
  for (const e of items.slice(-80)) {
    ul.append(h('li', { class: 'act-li k-' + e.kind }, icon(WORK_ICON[e.kind] || 'spark'), h('span', { class: 'act-who', text: nameOf(e.seat) }), h('span', { class: 'act-li-text' }, richText(workWords(e.text), e.files)), h('time', { text: clock(e.t) })));
  }
  d.append(ul);
  return d;
}

// 门禁：最近一次检查里没通过的项，可以当场放行
function gateFailures(p) {
  const lastChecks = [...p.events].reverse().find((e) => e.kind === 'checks' && Array.isArray(e.checks));
  if (!lastChecks || !lastChecks.seat || !lastChecks.id) return { bad: [] };
  const grants = p.events.filter(e => e.kind === 'waive' &&
    (e.scope ? e.scope.round === lastChecks.id : e.t >= lastChecks.t && !/：只放行这几处：/.test(e.text)));
  const bad = [];
  for (const c of lastChecks.checks) {
    if (!c || c.saving || c.advisory || !['failed', 'broken'].includes(c.state)) continue;   // advisory：只提醒、没拦交付的，没有什么可放行的
    const remaining = [...(c.problems || [])], given = [];
    let whole = false;
    for (const e of grants) {
      if ((/「(.+?)」/.exec(e.text) || [])[1] !== c.name) continue;
      const s = e.scope;
      if (!s) { whole = true; break; }
      if (s.seat !== lastChecks.seat || s.state !== c.state || s.content_id !== c.content_id ||
          s.check_version !== c.check_version || JSON.stringify(s.files) !== JSON.stringify(c.files || lastChecks.looked || [])) continue;
      if (!c.problems?.length && !s.problems?.length && (s.why || '') === (c.why || '')) whole = true;
      for (const problem of s.problems || []) {
        const i = remaining.indexOf(problem);
        if (i >= 0) given.push(...remaining.splice(i, 1));
      }
    }
    if (!whole && (!c.problems?.length || remaining.length)) bad.push({ ...c, problems: remaining, waived_problems: [...(c.waived_problems || []), ...given], original: c });   // 同一轮里已经放过的几处一起交代，下次交付不会又拦下来
  }
  return { lastChecks, bad };
}

function gateCards() {
  const p = S.project;
  const { lastChecks, bad } = gateFailures(p);
  if (!bad.length) return [];
  const card = h('div', { class: 'gate' }, h('div', { class: 'gate-hd' }, icon('shield'), h('b', { text: '交付检查没通过' }), h('span', { class: 'gate-sub', text: nameOf(lastChecks.seat) })));
  for (const c of bad) {
    const why = (c.problems || []).join('；') || c.why;
    const w = btn('放行', null, { cls: 'btn-sm' });
    w.addEventListener('click', () => waiveSheet(p, lastChecks, c));
    card.append(h('div', { class: 'gate-row' }, h('div', { class: 'gate-main' }, h('b', { text: c.name }), why ? h('p', { class: 'gate-text', text: why }) : null), w));
  }
  return [card];
}

function waiveSheet(p, round, check) {
  const name = check.name;
  const scope = { seat: round.seat, job: round.job, files: check.files || round.looked || [],
    content_id: check.content_id, check_version: check.check_version,
    previous: check.waived_problems || [], problems: check.problems || [], state: check.state, why: check.why || '', round: round.id };
  const reason = h('textarea', { class: 'input', rows: '3', placeholder: '为什么这次放行（可不填）', 'aria-label': '放行理由' });
  openSheet({
    lock: contextOf(), title: '放行「' + name + '」',
    body: [h('p', { class: 'sheet-text', text: '只放行这位成员这次检查列出的问题一次，其他问题照常检查。只认现在这一份文件，成员要是正在重做，文件变了就要在新的结果上再放行。' }), reason],
    actions: [
      { label: '取消', cls: 'btn-ghost', close: true },
      { label: '放行', cls: 'btn-primary', icon: 'check', run: async () => {
        if (S.project !== p || !gateFailures(p).bad.some(c => c.original === check.original &&
          JSON.stringify(c.problems) === JSON.stringify(scope.problems))) { toast('检查已更新，请重新查看。'); return; }
        if (check.original.saving) return;
        check.original.saving = true;
        try {
          await POST(nv('/v1/projects/waive'), { folder: p.folder, name, reason: reason.value.trim(), scope });
        } catch (e) { check.original.saving = false; throw e; }
        if (S.project === p) { toast('已放行'); scheduleRefresh(0); }
      } },
    ],
  });
}

function askCard(q) {
  const p = S.project;
  p.drafts = p.drafts || {};
  const ta = h('textarea', { class: 'input', rows: '2', placeholder: '回复 ' + nameOf(q.sender), 'aria-label': '回复内容' });
  ta.value = p.drafts[q.id] || '';
  ta.addEventListener('input', () => { p.drafts[q.id] = ta.value; });
  const go = btn('回复', null, { cls: 'btn-primary btn-sm', icon: 'send' });
  const opts = askChoices(q).map((o) => h('button', { type: 'button', class: 'ask-opt' }, h('b', { text: o.name }), o.desc ? h('span', { text: o.desc }) : null));
  // 点选项和打字回走同一条路：交成对这一号问题的回答。交出去之前整张卡的按钮都点不了，一个问题不会被答两次
  let sending = false;
  const answer = (text, button) => {
    if (sending || S.project !== p || !currentFolder()) return;
    sending = true;
    for (const b of [go, ...opts]) b.disabled = true;
    busy(button, async () => {
      const body = { folder: S.project.folder, text, to: q.sender };
      if (q.id !== undefined && q.id !== null) body.question = q.id;
      if (q.listen && opts.includes(button)) body.listenPick = [q.listen, q.lead, q.choices, opts.indexOf(button)];
      await POST(nv('/v1/projects/answer'), body);
      delete p.drafts[q.id];
      toast('已回复');
      scheduleRefresh(0);
    }).finally(() => { sending = false; for (const b of [go, ...opts]) b.disabled = false; });
  };
  askChoices(q).forEach((o, i) => opts[i].addEventListener('click', () => answer(o.answer, opts[i])));
  go.addEventListener('click', () => {
    const text = ta.value.trim();
    if (!text) { ta.focus(); return; }
    answer(text, go);
  });
  return h('div', { class: 'ask' },
    h('div', { class: 'ask-hd' }, miniAvatar(q.sender, 'xs'), h('b', { text: nameOf(q.sender) + ' 在等你回答' }), h('time', { text: clock(q.t) })),
    q.listen ? h('div', { class: 'ask-q', text: q.lead }) : h('div', { class: 'ask-q' }, richText(askQuestionText(q))),
    opts.length ? h('div', { class: 'ask-opts' }, opts) : null,
    q.listen ? null : ta, q.listen ? null : h('div', { class: 'row-btns end' }, go));
}

/* ───────────────────────── 工牌 ───────────────────────── */

async function renderBadges() {
  const v = $('view-badges');
  if (!(await ensureProject())) { noProject(v); return; }
  await loadAvatarManifest();
  if (S.tab !== 'badges') return;
  if (!S.bases[S.node]) loadBases(false).then(() => { if (S.tab === 'badges') renderBadges(); }).catch(() => {});
  v.textContent = '';
  const seats = seatsOf();
  v.append(h('div', { class: 'section-head' }, h('h2', { text: '成员工牌' }), h('span', { class: 'muted', text: seats.length + ' 位' })));
  const grid = h('div', { class: 'wall' });
  seats.forEach((s, i) => grid.append(badge(s, i)));
  const add = h('button', { type: 'button', class: 'badge add', 'aria-label': '加成员' });
  add.append(h('span', { class: 'lanyard' }, h('i', { class: 'strap' }), h('i', { class: 'clip' })),
    h('span', { class: 'b-card' }, h('span', { class: 'add-ic' }, icon('plus')), h('span', { class: 'add-t', text: '加成员' }), h('span', { class: 'add-s', text: '选 AI 程序和模型' })));
  add.addEventListener('click', () => seatSheet(null));
  grid.append(add);
  v.append(grid);
}

function badge(s, i) {
  const id = seatId(s);
  const av = avatarOf(s, i, S.avatars[S.node], seatsOf());
  const code = s.code === 'waiting' ? 'waiting' : seatRunning(s) ? 'working' : (s.last && s.last.status === 'quota') ? 'quota' : 'idle';
  const card = h('article', { class: 'badge', '--tile': av.tile, '--ring': av.ring });
  const photo = h('span', { class: 'photo' });
  const img = h('img', { src: avatarUrl(S.node, av, 'b'), alt: '', loading: 'lazy', decoding: 'async' });
  img.addEventListener('error', () => { img.remove(); photo.append(h('span', { class: 'ava-letter big', text: seatTitle(s).slice(0, 1) })); }, { once: true });
  photo.append(img);
  const dot = h('span', { class: 'b-dot st-' + code, title: s.line || s.text || '' });
  const main = h('button', { type: 'button', class: 'b-main', 'aria-label': '@' + seatTitle(s) + '，去对话' },
    h('span', { class: 'photo-wrap' }, photo, dot),
    h('span', { class: 'b-name' }, h('span', { class: 'b-title', text: seatTitle(s) }), seatReadOnly(s) ? h('span', { class: 'ro', text: '只读' }) : null),
    h('span', { class: 'b-about', text: seatAbout(s) || (s.viola ? 'Viola' : '未写分工') }));
  main.addEventListener('click', () => mention(id));
  const edit = iconBtn('pen', '编辑 ' + seatTitle(s), () => seatSheet(s), 'b-edit');
  const foot = h('span', { class: 'b-foot' }, h('b', { text: modelTitle(s.base, s.model) }), h('span', { text: ' · ' + baseLabel(s.base) }));
  card.append(h('span', { class: 'lanyard', 'aria-hidden': 'true' }, h('i', { class: 'strap' }), h('i', { class: 'clip' })),
    h('div', { class: 'b-card' }, edit, main, s.line ? h('span', { class: 'b-line st-' + code, text: s.line }) : null, foot));
  return card;
}

function modelTitle(base, model) {
  const b = (S.bases[S.node] && S.bases[S.node].list || []).find((x) => x.name === base);
  const m = b && (b.models || []).find((x) => x.id === model);
  const t = (m && m.title) || model || '默认模型';
  return String(t).replace(/\s*\[免费\]\s*$/, '');
}

async function loadBases(fresh, forNode) {
  const node = forNode || S.node;
  if (!fresh && S.bases[node] && Date.now() - S.bases[node].at < 5 * 60 * 1000) return S.bases[node];
  const got = await GET(nodeUrl(node, '/v1/bases', { fresh: fresh ? 1 : 0 }));
  const list = Array.isArray(got.bases) ? got.bases : Array.isArray(got.result) ? got.result : [];
  list.sort((a, b) => (BASE_ORDER.indexOf(a.name) + 1 || 99) - (BASE_ORDER.indexOf(b.name) + 1 || 99));
  S.bases[node] = { list, at: Date.now(), why: got.why || '' };
  return S.bases[node];
}

// 工牌底栏打开时锁定 { nodeId, folder, seat }：之后的请求都用这份，不跟着页面当前的电脑和项目走
function contextOf(seat) { return { nodeId: S.node, folder: S.project ? S.project.folder : null, seat: seat ? seatId(seat) : null }; }
export function contextHolds(ctx, state) {
  return !!ctx && !!ctx.folder && state.node === ctx.nodeId && !!state.project && state.project.node === ctx.nodeId && state.project.folder === ctx.folder;
}
const stillHere = (ctx) => contextHolds(ctx, S);
const SWITCHED = '已经换了电脑或项目，重新打开再改。';

async function seatSheet(s) {
  const isNew = !s;
  const ctx = contextOf(s);
  if (!ctx.folder) return;
  let bases = { list: [] };
  try { bases = await loadBases(false, ctx.nodeId); } catch (e) { fail(e); }
  if (!stillHere(ctx)) return;   // 等底座的时候用户切走了：不再弹旧电脑的表单
  const list = bases.list.filter((b) => b.name !== 'fake' || (s && s.base === 'fake'));
  const title = h('input', { type: 'text', class: 'input', value: s ? seatTitle(s) : '', placeholder: '例如：剪辑、审稿、调研', maxlength: '30', autocomplete: 'off', enterkeyhint: 'next', 'aria-label': '称呼' });
  const about = h('textarea', { class: 'input', rows: '3', maxlength: '400', placeholder: '写清负责什么、交出什么', 'aria-label': '分工' });
  about.value = s ? seatAbout(s) : '';
  const ro = h('input', { type: 'checkbox', class: 'switch-input', role: 'switch', 'aria-label': '只读' });
  ro.checked = s ? seatReadOnly(s) : false;
  const baseSel = h('select', { class: 'input select', 'aria-label': 'AI 程序' });
  const modelSel = h('select', { class: 'input select', 'aria-label': '模型' });
  const baseNote = h('p', { class: 'field-note' });
  for (const b of list) {
    const o = h('option', { value: b.name, text: baseLabel(b.name) + (b.title && baseLabel(b.name) !== b.title ? '（' + b.title + '）' : '') + (b.usable === false ? ' · 用不了' : '') });
    if (b.usable === false && !(s && s.base === b.name)) o.disabled = true;
    baseSel.append(o);
  }
  if (s && s.base && !list.some((b) => b.name === s.base)) baseSel.append(h('option', { value: s.base, text: baseLabel(s.base) }));
  const fillModels = (keep) => {
    const b = list.find((x) => x.name === baseSel.value);
    modelSel.textContent = '';
    const models = (b && b.models) || [];
    if (!models.length) modelSel.append(h('option', { value: '', text: b && b.free_model ? '由程序自选' : '默认模型' }));
    for (const m of models) modelSel.append(h('option', { value: m.id, text: String(m.title || m.id) }));
    if (keep && ![...modelSel.options].some((o) => o.value === keep)) modelSel.append(h('option', { value: keep, text: keep }));
    if (keep) modelSel.value = keep;
    baseNote.textContent = b && b.usable === false ? (b.why || '暂时用不了') : (b ? models.length + ' 个模型可选' : '');
  };
  if (s && s.base) baseSel.value = s.base;
  else { const first = list.find((b) => b.usable !== false); if (first) baseSel.value = first.name; }
  fillModels(s && s.model);
  baseSel.addEventListener('change', () => fillModels(null));

  const body = [
    field('称呼', title),
    field('分工', about),
    h('label', { class: 'switch-row' }, h('span', { class: 'switch-text' }, h('b', { text: '只读' }), h('span', { text: '让它只看不改。Antigravity 真的只能看项目文件；别家改了，会停下它并告诉你，运行命令、看项目外文件不事先拦。' })), ro, h('span', { class: 'switch', 'aria-hidden': 'true' })),
    h('div', { class: 'two' }, field('AI 程序', baseSel), field('模型', modelSel)),
    baseNote,
  ];
  const actions = [];
  if (!isNew) {
    const id = seatId(s);
    const extra = h('div', { class: 'sheet-extra' });
    if (seatRunning(s)) extra.append(btn('停止当前工作', () => { closeSheet(); confirmStop(id); }, { cls: 'btn-ghost', icon: 'stop' }));
    if (!s.viola && id !== 'viola') {
      const del = btn('移除成员', null, { cls: 'btn-ghost danger-text', icon: 'trash' });
      let armed = false;
      del.addEventListener('click', () => {
        if (!armed) { armed = true; del.querySelector('span').textContent = '再点一次确认移除'; del.classList.add('armed'); setTimeout(() => { armed = false; del.querySelector('span').textContent = '移除成员'; del.classList.remove('armed'); }, 4000); return; }
        busy(del, async () => {
          if (!stillHere(ctx)) { closeSheet(); toast(SWITCHED, 'bad'); return; }
          await POST(nodeUrl(ctx.nodeId, '/v1/seats/remove'), { folder: ctx.folder, seat: ctx.seat, stop: true });
          closeSheet(); toast('已移除');
          if (stillHere(ctx)) await refreshProject(false);
        });
      });
      extra.append(del);
    }
    if (extra.childNodes.length) body.push(extra);
  }
  actions.push({ label: '取消', cls: 'btn-ghost', close: true });
  actions.push({
    label: isNew ? '加入项目' : '保存', cls: 'btn-primary', icon: 'check',
    run: async () => {
      if (!stillHere(ctx)) throw new ApiError(0, { error: SWITCHED });
      const t = title.value.trim();
      if (isNew) {
        if (!baseSel.value) throw new ApiError(0, { error: '这台电脑还没有能用的 AI 程序' });
        const req = { folder: ctx.folder, base: baseSel.value, model: modelSel.value || undefined, read_only: ro.checked };
        if (t) req.title = t;
        if (about.value.trim()) req.about = about.value.trim();
        await POST(nodeUrl(ctx.nodeId, '/v1/seats/add'), req);
        toast('已加入');
      } else {
        const req = { folder: ctx.folder, seat: ctx.seat };
        if (t && t !== seatTitle(s)) req.title = t;
        if (about.value.trim() !== seatAbout(s)) req.about = about.value.trim();
        if (ro.checked !== seatReadOnly(s)) req.read_only = ro.checked;
        if (baseSel.value && baseSel.value !== s.base) req.base = baseSel.value;
        if (modelSel.value !== (s.model || '') && (modelSel.value || req.base)) req.model = modelSel.value || undefined;
        if (Object.keys(req).length === 2) return;
        await POST(nodeUrl(ctx.nodeId, '/v1/seats/set'), req);
        toast('已保存');
      }
      if (stillHere(ctx)) await refreshProject(false);
    },
  });
  openSheet({ title: isNew ? '加成员' : '编辑「' + seatTitle(s) + '」', head: s ? miniAvatar(seatId(s), 'md') : null, body, actions, lock: ctx });
}

function field(label, control) { return h('label', { class: 'field' }, h('span', { class: 'field-label', text: label }), control); }

/* ── 底部抽屉 ── */

let sheetClose = null;
let sheetLock = null;
function dropStaleSheet() { if (sheetLock && !stillHere(sheetLock)) closeSheet(); }
function openSheet(o) {
  if ($('app').hidden) return;
  const root = $('sheet-root');
  sheetLock = o.lock || null;
  root.textContent = '';
  root.hidden = false;
  const mask = h('div', { class: 'sheet-mask' });
  const sheet = h('div', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': o.title });
  const grab = h('div', { class: 'sheet-grab', 'aria-hidden': 'true' });
  const hd = h('div', { class: 'sheet-hd' }, o.head || null, h('h2', { text: o.title }), iconBtn('close', '关闭', () => closeSheet(), 'xs'));
  const body = h('div', { class: 'sheet-body' }, o.body || []);
  const foot = h('div', { class: 'sheet-foot' });
  const err = h('p', { class: 'inline-error', role: 'alert' });
  for (const a of o.actions || []) {
    const b = btn(a.label, null, { cls: a.cls, icon: a.icon });
    b.addEventListener('click', async () => {
      if (a.close) { closeSheet(); return; }
      err.textContent = '';
      b.disabled = true;
      b.classList.add('is-busy');
      try { await a.run(); closeSheet(); } catch (e) { if (e && e.status !== 401) err.textContent = e.message || '没做成'; } finally { b.disabled = false; b.classList.remove('is-busy'); }
    });
    foot.append(b);
  }
  sheet.append(grab, hd, body, err, foot);
  root.append(mask, sheet);
  mask.addEventListener('click', () => closeSheet());
  // 往下拖把手关掉
  let y0 = null;
  const down = (e) => { y0 = e.touches ? e.touches[0].clientY : e.clientY; sheet.style.transition = 'none'; };
  const move = (e) => { if (y0 === null) return; const dy = (e.touches ? e.touches[0].clientY : e.clientY) - y0; if (dy > 0) sheet.style.transform = 'translateY(' + dy + 'px)'; };
  const up = (e) => { if (y0 === null) return; const dy = ((e.changedTouches ? e.changedTouches[0].clientY : e.clientY) - y0); y0 = null; sheet.style.transition = ''; if (dy > 90) closeSheet(); else sheet.style.transform = ''; };
  for (const el of [grab, hd]) { el.addEventListener('touchstart', down, { passive: true }); el.addEventListener('touchmove', move, { passive: true }); el.addEventListener('touchend', up); }
  const onKey = (e) => { if (e.key === 'Escape') closeSheet(); };
  document.addEventListener('keydown', onKey);
  sheetClose = () => document.removeEventListener('keydown', onKey);
  requestAnimationFrame(() => { if (!root.hidden) root.classList.add('open'); });
}

function closeSheet() {
  const root = $('sheet-root');
  sheetLock = null;
  if (root.hidden) return;
  root.classList.remove('open');
  if (sheetClose) { sheetClose(); sheetClose = null; }
  setTimeout(() => { if (!root.classList.contains('open')) { root.hidden = true; root.textContent = ''; } }, 220);
}

/* ───────────────────────── 剪辑：时间线 / 白模 / 文件（只看不改） ───────────────────────── */

const CUT_SEGS = [
  { id: 'timeline', label: '时间线', icon: 'timeline' },
  { id: 'previs', label: '白模', icon: 'cube' },
  { id: 'files', label: '文件', icon: 'folder' },
];
const CUT_IDLE_MS = 15000;      // 没有缩略图在排队时，多久问一次有没有新改动
const CUT_THUMB_WAIT = 6;       // 有缩略图在排队时，让电脑等出图再回（秒，接口最多 10）
const CUT_ROWS = 200;           // 一条轨一次最多列这么多段
let cut = { key: '', seg: 'timeline', gen: 0, timer: 0, sleeping: -1, tl: null, pv: null, open: {} };
let cutRenders = 0;

function cutLive(gen) { return gen === cut.gen && S.tab === 'files' && !!cut.body && cut.body.isConnected; }
function stopCut() { cut.gen++; clearTimeout(cut.timer); cut.sleeping = -1; }

async function renderCut() {
  const v = $('view-files');
  const mine = ++cutRenders;
  stopCut();
  const ok = await ensureProject();
  if (mine !== cutRenders) return;   // 打开项目的途中已经重画过一遍了
  if (!ok) { noProject(v); return; }
  if (S.tab !== 'files') return;
  const key = S.node + '|' + S.project.folder;
  if (cut.key !== key) {
    cut.key = key;
    cut.tl = { list: null, ep: LS.get('cutEp.' + key, null), err: null, at: 0, n: 0 };
    cut.pv = { list: null, scene: LS.get('cutScene.' + key, null), err: null, at: 0 };
    cut.open = {};
  }
  cut.seg = CUT_SEGS.some((s) => s.id === LS.get('cutSeg', 'timeline')) ? LS.get('cutSeg', 'timeline') : 'timeline';
  v.textContent = '';
  const seg = h('div', { class: 'seg wide cut-seg', role: 'tablist', 'aria-label': '看哪一样' }, h('i', { class: 'cut-pill', 'aria-hidden': 'true' }));
  for (const s of CUT_SEGS) {
    const b = h('button', { type: 'button', class: 'seg-b', role: 'tab', 'data-seg': s.id }, icon(s.icon), h('span', { text: s.label }));
    b.addEventListener('click', () => switchCut(s.id));
    seg.append(b);
  }
  const body = h('div', { class: 'cut-body' });
  v.append(seg, body);
  cut.body = body;
  cut.segEl = seg;
  paintCutSeg(true);
}

function switchCut(id) {
  if (cut.seg === id) return;
  cut.seg = id;
  LS.set('cutSeg', id);
  paintCutSeg(false);
}

function paintCutSeg(first) {
  stopCut();
  const i = CUT_SEGS.findIndex((s) => s.id === cut.seg);
  cut.segEl.style.setProperty('--seg-i', String(i));
  cut.segEl.classList.toggle('no-anim', !!first);
  for (const b of cut.segEl.querySelectorAll('.seg-b')) {
    const on = b.dataset.seg === cut.seg;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  }
  const body = cut.body;
  body.textContent = '';
  body.classList.remove('cut-in');
  void body.offsetWidth;   // 重新触发淡入
  body.classList.add('cut-in');
  const gen = cut.gen;
  if (cut.seg === 'timeline') showTimeline(gen);
  else if (cut.seg === 'previs') showPrevis(gen);
  else renderFiles(body);
}

if (HAS_DOM) {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden || cut.sleeping !== cut.gen) return;
    cut.sleeping = -1;
    if (cut.seg === 'timeline') tickTimeline(cut.gen); else if (cut.seg === 'previs') tickPrevis(cut.gen);
  });
}

function cutLater(gen, fn, ms) {
  clearTimeout(cut.timer);
  cut.timer = setTimeout(() => {
    if (!cutLive(gen)) return;
    if (document.hidden) { cut.sleeping = gen; return; }   // 手机锁屏、切走时不问，回来再接着问
    fn(gen);
  }, ms);
}

function imgFade(src, alt, cls) {
  const im = h('img', { class: 'fade' + (cls ? ' ' + cls : ''), src, alt: alt || '', loading: 'lazy', decoding: 'async', draggable: 'false' });
  const done = () => im.classList.add('ld');
  if (im.complete && im.naturalWidth) done();
  else { im.addEventListener('load', done, { once: true }); im.addEventListener('error', () => im.classList.add('bad'), { once: true }); }
  return im;
}

function cutFailBox(e, retry) {
  const w = cutFailWords(e);
  const act = w.kind === 'old' ? null : btn('再试一次', retry, { cls: 'btn-ghost', icon: 'refresh' });
  return empty(w.kind === 'old' ? 'desktop' : 'cloud', w.title, w.sub, act);
}

function cutStaleNote(err, at) {
  const w = cutFailWords(err);
  const ago = formatAgo(at / 1000) || '刚刚';
  return h('p', { class: 'cut-stale', role: 'status' }, icon('cloud'), h('span', { text: w.title + '，下面是' + ago + '的样子。' }));
}

function cutChips(items, on, pick) {
  const row = h('div', { class: 'cut-chips', role: 'tablist' });
  for (const it of items) {
    const b = h('button', { type: 'button', class: 'chip cut-chip' + (it.id === on ? ' on' : ''), role: 'tab', 'aria-selected': it.id === on ? 'true' : 'false' },
      it.bad ? h('i', { class: 'cut-dot', 'aria-label': '看不了' }) : null, h('span', { class: 'chip-name', text: it.label }));
    b.addEventListener('click', () => { if (it.id !== on) pick(it.id); });
    row.append(b);
  }
  requestAnimationFrame(() => { const el = row.querySelector('.on'); if (el) row.scrollLeft = Math.max(0, el.offsetLeft - 16); });
  return row;
}

function cutProblem(text) { return h('p', { class: 'cut-problem', role: 'status' }, icon('alert'), h('span', { text })); }

/* ── 时间线 ── */

async function showTimeline(gen) {
  const t = cut.tl;
  if (t.list) paintTimeline(true);
  else cut.body.append(skeleton(1, 'tl'), skeleton(4, 'row'));
  await tickTimeline(gen, true);
}

function currentEpisode() {
  const t = cut.tl;
  if (!t.list || !t.list.length) return null;
  return t.list.find((e) => episodeStem(e.file) === t.ep) || null;
}

async function tickTimeline(gen, first) {
  const t = cut.tl;
  if (!cutLive(gen)) return;
  const folder = S.project.folder;
  const ep = currentEpisode();
  const pending = ep ? timelineView(ep).pending : 0;
  // 头一回、每四回、或者记着的那集没了：问全部集（集的名单可能变了）；平时只问正在看的那一集
  const all = first || !ep || t.n % 4 === 0;
  t.n++;
  const before = ep ? JSON.stringify(ep) : '';
  const beforeList = t.list ? t.list.map((e) => e.file).join('|') : null;
  try {
    const got = await GET(nv('/v1/projects/mobile/timeline', all ? { folder } : { folder, episode: t.ep, wait: pending ? CUT_THUMB_WAIT : undefined }));
    if (!cutLive(gen) || cut.tl !== t) return;
    const eps = Array.isArray(got.episodes) ? got.episodes : [];
    // 一次要全部集时，电脑只给最近改过的那一集出缩略图（别的集只带现成的）：正在看的那集版本没变就留着手上那份，下面马上单独再问它
    if (all) t.list = eps.map((e) => (ep && episodeStem(e.file) === episodeStem(ep.file) && e.revision === ep.revision && !e.problem && !ep.problem ? ep : e));
    else if (eps[0]) t.list = t.list.map((e) => (episodeStem(e.file) === episodeStem(eps[0].file) ? eps[0] : e));
    if (!t.list.some((e) => episodeStem(e.file) === t.ep)) {
      const good = t.list.find((e) => !e.problem) || t.list[0];
      t.ep = good ? episodeStem(good.file) : null;
    }
    const hadErr = !!t.err;
    t.err = null;
    t.at = Date.now();
    const now = currentEpisode();
    const listChanged = beforeList !== t.list.map((e) => e.file).join('|');
    if (first || hadErr || listChanged || !now || !ep || episodeStem(now.file) !== episodeStem(ep.file)) paintTimeline(first);
    else if (JSON.stringify(now) !== before) {
      const a = timelineView(ep), b = timelineView(now);
      if (a.revision === b.revision && a.problem === b.problem && a.count === b.count) applyThumbs(b);
      else paintTimeline(false);
    }
  } catch (e) {
    if (!cutLive(gen) || cut.tl !== t) return;
    if (e.status === 404 && e.data && e.data.code === 'not_found' && !all) { t.ep = null; t.n = 0; cutLater(gen, tickTimeline, 0); return; }   // 这一集被删了或改了名：重新问全部
    t.err = e;
    paintTimeline(false);
  }
  const still = currentEpisode();
  const wait = t.err || !still ? CUT_IDLE_MS : all || timelineView(still).pending ? 400 : CUT_IDLE_MS;
  cutLater(gen, tickTimeline, wait);
}

function pickEpisode(stem) {
  cut.tl.ep = stem;
  LS.set('cutEp.' + cut.key, stem);
  cut.tl.n = 1;
  paintTimeline(true);
  const gen = cut.gen;
  cutLater(gen, tickTimeline, 0);
}

function paintTimeline(anim) {
  const t = cut.tl;
  const body = cut.body;
  if (!body) return;
  const view = $('view-files');
  const keep = view.scrollTop;
  body.textContent = '';
  if (!t.list) { if (t.err) body.append(cutFailBox(t.err, () => { clearTimeout(cut.timer); body.textContent = ''; body.append(skeleton(1, 'tl'), skeleton(4, 'row')); tickTimeline(cut.gen, true); })); return; }
  if (t.err) body.append(cutStaleNote(t.err, t.at));
  if (!t.list.length) { body.append(empty('timeline', '这个项目还没有时间线', '在电脑剪辑页开始剪后，这里就能看到。')); return; }
  if (t.list.length > 1) body.append(cutChips(t.list.map((e) => ({ id: episodeStem(e.file), label: e.name || episodeStem(e.file), bad: !!e.problem })), t.ep, pickEpisode));
  const ep = currentEpisode() || t.list[0];
  const vw = timelineView(ep);
  cut.tl.view = vw;
  body.append(tlCard(vw, anim), ...tlTracks(vw));
  if (!anim) view.scrollTop = keep;
}

const thumbOf = (rel) => rawFileUrl(S.node, S.project.folder, rel);

function tlCard(vw, anim) {
  const card = h('article', { class: 'pg tl-card' + (anim ? ' pg-in' : '') });
  card.append(h('div', { class: 'pg-head' }, h('h2', { class: 'pg-name', text: vw.name }), vw.revision !== null ? h('span', { class: 'tag sm', text: '第 ' + vw.revision + ' 版' }) : null));
  const meta = vw.meta.concat(vw.ago ? [vw.ago + '改过'] : []);
  if (meta.length) card.append(h('p', { class: 'cut-meta', text: meta.join(' · ') }));
  if (vw.problem) card.append(cutProblem(vw.problem));
  if (!vw.count) { if (!vw.problem) card.append(h('p', { class: 'cut-none', text: '这一集还是空的，一段都没有。' })); return card; }
  const map = h('div', { class: 'tl-map' + (anim ? ' grow' : ''), role: 'group', 'aria-label': '整集一览，点一下看那一段' });
  vw.lanes.forEach((l, li) => {
    const lane = h('div', { class: 'tl-lane k-' + l.kind + (l.main ? ' main' : '') + (l.hidden || l.muted ? ' dim' : ''), 'data-lane': l.id, '--i': String(li) });
    for (const c of l.clips) {
      const el = h('i', { class: 'tl-c k-' + c.kind + (c.hidden ? ' off' : ''), 'data-clip': c.id, style: { left: c.left + '%', width: c.width + '%' } });
      if (c.kind === 'solid' && c.color) el.style.background = c.color;
      if (l.main && c.thumb && c.width > 3) el.style.backgroundImage = 'url("' + thumbOf(c.thumb) + '")';
      lane.append(el);
    }
    map.append(lane);
  });
  map.append(h('i', { class: 'tl-cursor', 'aria-hidden': 'true' }));
  map.addEventListener('click', (e) => {
    const lane = e.target.closest('.tl-lane');
    if (!lane) return;
    const r = map.getBoundingClientRect();
    const at = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * vw.duration;
    const l = vw.lanes.find((x) => x.id === lane.dataset.lane);
    if (!l || !l.clips.length) return;
    const solid = l.clips.filter((c) => c.kind !== 'adjust');
    const pool = solid.length ? solid : l.clips;
    const hit = pool.find((c) => at >= c.start && at < c.end) || pool.reduce((a, c) => (Math.min(Math.abs(c.start - at), Math.abs(c.end - at)) < Math.min(Math.abs(a.start - at), Math.abs(a.end - at)) ? c : a));
    focusClip(l.id, hit.id, true);
  });
  const ruler = h('div', { class: 'tl-ruler', 'aria-hidden': 'true' }, vw.ticks.map((tk) => h('span', { style: { left: tk.at + '%' }, text: tk.label })), h('span', { class: 'end', text: fmtTC(vw.duration) }));
  card.append(map, ruler);
  return card;
}

const KIND_ICON = { video: 'video', image: 'image', audio: 'audio', text: 'text', solid: 'square', adjust: 'tune' };

function tlTracks(vw) {
  const order = vw.lanes.filter((l) => l.main).concat(vw.lanes.filter((l) => !l.main));
  return order.filter((l) => l.clips.length).map((l) => {
    const open = cut.open[l.id] !== undefined ? cut.open[l.id] : l.main;
    const sec = h('section', { class: 'tl-track' + (open ? ' open' : ''), 'data-track': l.id });
    const head = h('button', { type: 'button', class: 'tl-th', 'aria-expanded': open ? 'true' : 'false' },
      h('span', { class: 'file-ic k-' + (l.kind === 'text' ? 'text' : l.kind) }, icon(l.kind === 'text' ? 'text' : l.kind)),
      h('span', { class: 'tl-th-name', text: l.name || (l.kind === 'audio' ? '声音' : l.kind === 'text' ? '文字' : '画面') }),
      l.main ? h('span', { class: 'tag sm tag-accent', text: '主轨' }) : null,
      l.hidden ? h('span', { class: 'tag sm', text: '已隐藏' }) : null,
      l.muted ? h('span', { class: 'tag sm', text: '静音' }) : null,
      h('span', { class: 'tl-th-n', text: l.clips.length + ' 段' }),
      icon('chevron', 'chev'));
    const rows = h('div', { class: 'tl-rows' });
    head.addEventListener('click', () => {
      const now = !sec.classList.contains('open');
      cut.open[l.id] = now;
      sec.classList.toggle('open', now);
      head.setAttribute('aria-expanded', now ? 'true' : 'false');
      if (now && !rows.childElementCount) fillRows(rows, l, vw, CUT_ROWS);
    });
    if (open) fillRows(rows, l, vw, CUT_ROWS);
    sec.append(head, rows);
    return sec;
  });
}

function fillRows(box, l, vw, limit) {
  vw = cut.tl.view || vw;
  l = vw.lanes.find(lane => lane.id === l.id);
  box.textContent = '';
  if (!l) return;
  for (const c of l.clips.slice(0, limit)) box.append(clipRow(c, l, vw));
  if (l.clips.length > limit) {
    const more = btn('再显示 ' + Math.min(CUT_ROWS, l.clips.length - limit) + ' 段（还有 ' + (l.clips.length - limit) + ' 段）', () => fillRows(box, l, vw, limit + CUT_ROWS), { cls: 'btn-ghost btn-block' });
    box.append(more);
  }
}

function clipThumb(c, big) {
  const box = h('span', { class: 'clip-th k-' + c.kind + (big ? ' big' : ''), 'data-thumb': c.id });
  if (c.thumb) box.append(imgFade(thumbOf(c.thumb), ''));
  else if (c.pending) box.classList.add('wait');
  else if (c.kind === 'solid' && c.color) box.style.background = c.color;
  else box.append(icon(KIND_ICON[c.kind] || 'file'));
  return box;
}

function clipRow(c, l, vw) {
  const row = h('button', { type: 'button', class: 'clip-row' + (c.hidden ? ' off' : ''), 'data-row': c.id },
    clipThumb(c),
    h('span', { class: 'clip-main' }, h('span', { class: 'clip-name', text: c.name || clipKindWord(c.kind) }), h('span', { class: 'clip-sub', text: fmtTC(c.start, true) + ' – ' + fmtTC(c.end, true) + ' · ' + fmtDur(c.duration) })),
    c.hidden ? h('span', { class: 'tag sm', text: '已隐藏' }) : null);
  row.addEventListener('click', () => {
    const view = cut.tl.view || vw;
    const lane = view.lanes.find(x => x.id === l.id);
    const clip = lane?.clips.find(x => x.id === c.id);
    if (!clip) return;
    focusClip(lane.id, clip.id, false);
    clipSheet(clip, lane, view);
  });
  return row;
}

function clipSheet(c, l, vw) {
  const pic = c.thumb || c.pending || (c.kind === 'solid' && c.color) ? h('div', { class: 'clip-big', style: { aspectRatio: String(vw.aspect) } }, clipThumb(c, true)) : null;
  const facts = [
    ['类型', clipKindWord(c.kind)],
    ['位置', fmtTC(c.start, true) + ' – ' + fmtTC(c.end, true)],
    ['时长', fmtDur(c.duration)],
    ['所在轨道', (l.name || '') + (l.hidden ? '（已隐藏）' : l.muted ? '（静音）' : '')],
  ];
  if (c.hidden) facts.push(['状态', '已隐藏，成片里没有']);
  if (c.kind === 'text') facts.unshift(['文字', c.name]);
  const body = [pic, h('dl', { class: 'facts' }, facts.flatMap(([k, v]) => [h('dt', { text: k }), h('dd', { text: v })])),
    c.thumb ? h('p', { class: 'field-note', text: '图是素材正中间那一帧，没套裁剪、调色和字幕。' }) : null];
  openSheet({ title: c.kind === 'text' ? '字幕' : (c.name || clipKindWord(c.kind)), body });
}

function focusClip(trackId, clipId, scroll) {
  const body = cut.body;
  if (!body) return;
  const vw = cut.tl.view;
  for (const el of body.querySelectorAll('.tl-c.sel')) el.classList.remove('sel');
  const lane = body.querySelector('.tl-lane[data-lane="' + CSS.escape(trackId) + '"]');
  const mark = lane && lane.querySelector('.tl-c[data-clip="' + CSS.escape(clipId) + '"]');
  if (mark) mark.classList.add('sel');
  const l = vw && vw.lanes.find((x) => x.id === trackId);
  const c = l && l.clips.find((x) => x.id === clipId);
  const cursor = body.querySelector('.tl-cursor');
  if (cursor && c) { cursor.style.left = (c.left + c.width / 2) + '%'; cursor.classList.add('on'); }
  if (!scroll) return;
  const sec = body.querySelector('.tl-track[data-track="' + CSS.escape(trackId) + '"]');
  if (sec && !sec.classList.contains('open')) sec.querySelector('.tl-th').click();
  let row = sec && sec.querySelector('.clip-row[data-row="' + CSS.escape(clipId) + '"]');
  if (!row && sec && l) { fillRows(sec.querySelector('.tl-rows'), l, vw, l.clips.findIndex((x) => x.id === clipId) + CUT_ROWS); row = sec.querySelector('.clip-row[data-row="' + CSS.escape(clipId) + '"]'); }
  if (!row) return;
  row.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
  row.classList.remove('flash');
  void row.offsetWidth;
  row.classList.add('flash');
}

// 缩略图陆续出好：只换图，不重画（不跳、不丢滚动位置）
function applyThumbs(vw) {
  const body = cut.body;
  cut.tl.view = vw;
  for (const l of vw.lanes) for (const c of l.clips) {
    if (!c.thumb) continue;
    const url = thumbOf(c.thumb);
    for (const box of body.querySelectorAll('.clip-th[data-thumb="' + CSS.escape(c.id) + '"]')) {
      const im = box.querySelector('img');
      if (im && im.getAttribute('src') === url) continue;
      box.textContent = '';
      box.classList.remove('wait');
      box.style.background = '';
      box.append(imgFade(url, ''));
    }
    if (l.main && c.width > 3) {
      const mark = body.querySelector('.tl-lane[data-lane="' + CSS.escape(l.id) + '"] .tl-c[data-clip="' + CSS.escape(c.id) + '"]');
      if (mark) mark.style.backgroundImage = 'url("' + url + '")';
    }
  }
}

/* ── 白模 ── */

async function showPrevis(gen) {
  if (cut.pv.list) paintPrevis(true);
  else cut.body.append(skeleton(1, 'tl'), skeleton(2, 'card'));
  await tickPrevis(gen, true);
}

async function tickPrevis(gen, first) {
  const p = cut.pv;
  if (!cutLive(gen)) return;
  const before = p.list ? JSON.stringify(p.list) : '';
  try {
    const got = await GET(nv('/v1/projects/mobile/previs', { folder: S.project.folder }));
    if (!cutLive(gen) || cut.pv !== p) return;
    const hadErr = !!p.err;
    p.list = Array.isArray(got.scenes) ? got.scenes : [];
    p.err = null;
    p.at = Date.now();
    if (!p.list.some((s) => s.file === p.scene)) { const good = p.list.find((s) => !s.problem) || p.list[0]; p.scene = good ? good.file : null; }
    if (first || hadErr || JSON.stringify(p.list) !== before) paintPrevis(first);
  } catch (e) {
    if (!cutLive(gen) || cut.pv !== p) return;
    p.err = e;
    paintPrevis(false);
  }
  cutLater(gen, tickPrevis, CUT_IDLE_MS);
}

function pickScene(file) {
  cut.pv.scene = file;
  LS.set('cutScene.' + cut.key, file);
  paintPrevis(true);
}

function paintPrevis(anim) {
  const p = cut.pv;
  const body = cut.body;
  if (!body) return;
  const view = $('view-files');
  const keep = view.scrollTop;
  body.textContent = '';
  if (!p.list) { if (p.err) body.append(cutFailBox(p.err, () => { clearTimeout(cut.timer); body.textContent = ''; body.append(skeleton(1, 'tl')); tickPrevis(cut.gen, true); })); return; }
  if (p.err) body.append(cutStaleNote(p.err, p.at));
  if (!p.list.length) { body.append(empty('cube', '这个项目还没有白模', '在电脑白模页搭好场景后，这里就能看到。')); return; }
  if (p.list.length > 1) body.append(cutChips(p.list.map((s) => ({ id: s.file, label: s.name || folderName(s.file), bad: !!s.problem })), p.scene, pickScene));
  const sc = p.list.find((s) => s.file === p.scene) || p.list[0];
  const vw = previsView(sc);
  const card = h('article', { class: 'pg pv-card' + (anim ? ' pg-in' : '') });
  card.append(h('div', { class: 'pg-head' }, h('h2', { class: 'pg-name', text: vw.name }), vw.rev !== null ? h('span', { class: 'tag sm', text: '第 ' + vw.rev + ' 版' }) : null));
  const meta = vw.meta.concat(vw.ago ? [vw.ago + '改过'] : []);
  if (meta.length) card.append(h('p', { class: 'cut-meta', text: meta.join(' · ') }));
  if (vw.problem) card.append(cutProblem(vw.problem));
  const pic = (rel) => rawFileUrl(S.node, S.project.folder, rel, vw.rev === null ? undefined : vw.rev);
  if (vw.preview) {
    const poster = (vw.shots.find((x) => x.image) || {}).image || vw.sheet;   // 联系表格子数不满时有空格，先用第一镜的图
    const film = h('button', { type: 'button', class: 'pv-film' + (vw.tall ? ' tall' : ''), style: { aspectRatio: vw.tall ? '4 / 3' : String(vw.ratio) }, 'aria-label': '播放预演小片' },
      poster ? imgFade(pic(poster), '') : null,
      h('span', { class: 'pv-play', 'aria-hidden': 'true' }, icon('play')),
      h('span', { class: 'pv-cap' }, h('b', { text: '预演小片' + (vw.preview.version !== null ? ' 第 ' + vw.preview.version + ' 版' : '') }), vw.preview.stale ? h('span', { class: 'tag sm tag-warn', text: '可能不是最新' }) : null));
    film.addEventListener('click', () => openViewer(vw.preview.file));
    card.append(film);
  } else if (vw.shots.length) card.append(h('p', { class: 'cut-none', text: '这一场还没出过预演小片。' }));
  body.append(card);
  if (!vw.shots.length) { if (!vw.problem) body.append(h('p', { class: 'cut-none pad', text: '这一场还没有镜头。' })); if (!anim) view.scrollTop = keep; return; }
  body.append(sectionTitle(vw.shots.length + ' 个镜头'));
  const grid = h('div', { class: 'pv-shots' + (vw.tall ? ' tall' : '') });
  vw.shots.forEach((x, i) => {
    const frame = h('span', { class: 'shot-img', style: { aspectRatio: String(vw.ratio) } },
      x.image ? imgFade(pic(x.image), '') : h('span', { class: 'shot-none' }, icon('cube'), h('span', { text: '还没出图' })),
      h('span', { class: 'shot-no', text: '镜 ' + x.index }),
      x.image && x.stale ? h('span', { class: 'tag sm tag-warn shot-stale', text: '可能不是最新' }) : null);
    const info = h('span', { class: 'shot-info' }, h('b', { class: 'shot-name', text: x.name || '镜 ' + x.index }), h('span', { class: 'shot-sub' }, h('span', { text: fmtTC(x.start) + ' – ' + fmtTC(x.end) }), h('span', { class: 'shot-dur', text: fmtDur(x.duration) })), x.note ? h('span', { class: 'shot-note', text: x.note }) : null);
    const el = x.image ? h('button', { type: 'button', class: 'shot' + (anim ? ' pg-in' : ''), '--i': String(Math.min(i, 8)), 'aria-label': '看大图：' + (x.name || '镜 ' + x.index) }, frame, info) : h('div', { class: 'shot' + (anim ? ' pg-in' : ''), '--i': String(Math.min(i, 8)) }, frame, info);
    if (x.image) el.addEventListener('click', () => openViewer(x.image, vw.rev === null ? undefined : vw.rev));
    grid.append(el);
  });
  body.append(grid);
  if (!anim) view.scrollTop = keep;
}

/* ── 文件 ── */

async function renderFiles(v) {
  const key = S.node + '|' + S.project.folder;
  if (S.files.key !== key) { S.files = { key, rel: '', items: [], more: 0, next: 0, query: '', found: null, loaded: false }; }
  v.textContent = '';
  const search = h('input', { type: 'search', class: 'input search-input', placeholder: '搜文件名', value: S.files.query, enterkeyhint: 'search', autocomplete: 'off', 'aria-label': '搜索文件' });
  let timer = 0;
  const active = S.files;
  search.addEventListener('input', () => {
    clearTimeout(timer);
    const request = active.request = {};
    timer = setTimeout(() => { if (S.files === active && active.request === request) runFind(search.value); }, 260);
  });
  v.append(h('div', { class: 'search' }, icon('search'), search));
  const crumbs = h('nav', { class: 'crumbs', 'aria-label': '所在位置' });
  const listBox = h('div', { class: 'file-list' });
  v.append(crumbs, listBox);
  S.files.ui = { crumbs, listBox };
  paintCrumbs();
  if (S.files.query) { await runFind(S.files.query); return; }
  if (!S.files.loaded) await loadDir(S.files.rel, false);
  else paintFiles();
}

function paintCrumbs() {
  const c = S.files.ui && S.files.ui.crumbs;
  if (!c) return;
  c.textContent = '';
  const parts = S.files.rel ? S.files.rel.split('/') : [];
  const go = (rel) => () => { S.files.query = ''; loadDir(rel, false); };
  c.append(h('button', { type: 'button', class: 'crumb' + (parts.length ? '' : ' on'), text: S.project.name || folderName(S.project.folder), onclick: go('') }));
  parts.forEach((p, i) => {
    c.append(icon('chevron', 'crumb-sep'));
    c.append(h('button', { type: 'button', class: 'crumb' + (i === parts.length - 1 ? ' on' : ''), text: p, onclick: go(parts.slice(0, i + 1).join('/')) }));
  });
  requestAnimationFrame(() => { c.scrollLeft = c.scrollWidth; });
}

async function loadDir(rel, more) {
  const f = S.files;
  const folder = S.project.folder;
  const request = f.request = {};
  f.retry = null;
  if (!more) { f.loaded = false; f.more = 0; f.rel = rel; f.items = []; f.next = 0; f.found = null; paintCrumbs(); if (f.ui) { f.ui.listBox.textContent = ''; f.ui.listBox.append(skeleton(5, 'row')); } }
  try {
    const got = await GET(nv('/v1/projects/files', { folder, rel: f.rel, offset: more ? f.next : 0, limit: 200 }));
    if (S.files !== f || f.request !== request) return;
    f.items = more ? f.items.concat(got.items || []) : (got.items || []);
    f.next = got.next_offset !== undefined ? got.next_offset : f.items.length;
    f.more = got.more || 0;
    f.loaded = true;
  } catch (e) {
    if (S.files !== f || f.request !== request) return;
    fail(e);
    f.retry = () => loadDir(rel, more);
  }
  paintFiles();
}

async function runFind(q) {
  const f = S.files;
  const request = f.request = {};
  f.retry = null;
  f.query = String(q || '').trim();
  if (!f.query) { f.found = null; paintCrumbs(); if (!f.loaded) return loadDir(f.rel, false); paintFiles(); return; }
  try {
    const got = await GET(nv('/v1/projects/find', { folder: S.project.folder, query: f.query, limit: 40 }));
    if (S.files !== f || f.request !== request) return;
    f.found = { items: got.items || [], partial: !!got.partial };
  } catch (e) {
    if (S.files !== f || f.request !== request) return;
    fail(e);
    f.found = null;
    f.retry = () => runFind(q);
  }
  paintFiles();
}

function fileIcon(it) { if (it.dir) return 'folder'; const k = mediaKind(it.name || it.path); return k === 'text' ? 'file' : k || 'file'; }

function paintFiles() {
  const f = S.files;
  const box = f.ui && f.ui.listBox;
  if (!box) return;
  box.textContent = '';
  if (f.retry) {
    const button = btn('读取失败，点此重试', f.retry, { cls: 'btn-ghost btn-block' });
    box.append(button);
    if (f.query || !f.items.length) return;
  }
  // 点开头的（.creator 里是软件和 AI 的中间文件）不给人看，和桌面的文件栏一样
  const items = (f.found ? f.found.items : f.items).filter((it) => !String(it && it.name || '').startsWith('.'));
  if (f.found) box.append(h('p', { class: 'list-note', text: items.length ? '找到 ' + items.length + ' 个' + (f.found.partial ? '（文件太多，只搜了一部分）' : '') : '没找到「' + f.query + '」' }));
  else if (!items.length) { box.append(empty('files', '这个文件夹是空的')); return; }
  for (const it of items) {
    const row = h('button', { type: 'button', class: 'file' + (it.dir ? ' dir' : '') });
    const kind = fileIcon(it);
    row.append(h('span', { class: 'file-ic k-' + kind }, icon(kind)),
      h('span', { class: 'file-main' }, h('span', { class: 'file-name', text: it.name }), h('span', { class: 'file-sub', text: f.found ? it.path : it.dir ? '文件夹' : [formatSize(it.size), formatAgo(it.mtime)].filter(Boolean).join(' · ') })),
      ...(it.dir ? [icon('chevron', 'chev')] : []));
    row.addEventListener('click', () => { if (it.dir) { f.query = ''; loadDir(it.path, false); const s = document.querySelector('.search-input'); if (s) s.value = ''; } else openViewer(it.path); });
    box.append(row);
  }
  if (!f.retry && !f.found && f.more > 0) {
    const m = btn('再加载 ' + Math.min(f.more, 200) + ' 个（还有 ' + f.more + ' 个）', null, { cls: 'btn-ghost btn-block' });
    m.addEventListener('click', () => busy(m, () => loadDir(f.rel, true)));
    box.append(m);
  }
}

// 片子里有要遮、可是没做成的几秒：存到手机、转给别人以前先说一声。没有的、问不到的，一个字都不多
function unmadeNote(node, folder, rel, put) {
  api('GET', nodeUrl(node, '/api/files/unmade', { folder, rel })).then((r) => {
    if (r && Array.isArray(r.said) && r.said.length) put(h('div', { class: 'unmade', role: 'note' }, ...r.said.slice(0, 6).map((t) => h('p', { text: String(t) }))));
  }).catch(() => {});
}

/* ── 全屏预览 ── */

let viewerClose = null;
function openViewer(rel, ver, near = []) {
  if ($('app').hidden) return;
  if (viewerClose) viewerClose();
  const v = $('viewer');
  const node = S.node;
  const folder = S.project.folder;
  const url = rawFileUrl(node, folder, rel, ver);
  const kind = mediaKind(rel);
  v.textContent = '';
  v.hidden = false;
  const close = () => { v.classList.remove('open'); for (const m of v.querySelectorAll('video,audio')) m.pause(); setTimeout(() => { if (!v.classList.contains('open')) { v.hidden = true; v.textContent = ''; } }, 200); document.removeEventListener('keydown', onKey); viewerClose = null; };
  viewerClose = close;
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);
  const bar = h('div', { class: 'viewer-bar' }, iconBtn('back', '返回', close), h('div', { class: 'viewer-title' }, h('b', { text: folderName(rel) }), h('span', { text: rel })), h('a', { class: 'icon-btn', href: url, target: '_blank', rel: 'noopener', 'aria-label': '在新页面打开', title: '在新页面打开' }, icon('open')));
  const stage = h('div', { class: 'viewer-stage k-' + (kind || 'file') });
  if (kind === 'image') stage.append(h('img', { src: url, alt: rel, decoding: 'async' }));
  else if (kind === 'video') stage.append(h('video', { src: url, controls: true, playsinline: true, preload: 'metadata', autoplay: true }));
  else if (kind === 'audio') stage.append(h('div', { class: 'audio-card' }, h('span', { class: 'audio-ic' }, icon('audio')), h('b', { text: folderName(rel) }), h('audio', { src: url, controls: true, preload: 'metadata', autoplay: true })));
  else {
    const pre = h('pre', { class: 'code', text: '正在读取…' });
    stage.append(pre);
    readText(url).then((t) => {
      let s = t.text;
      if (/\.json$/i.test(rel)) { try { s = JSON.stringify(JSON.parse(s), null, 2); } catch { /* 不是规整 JSON 就原样 */ } }
      pre.textContent = s + (t.cut ? '\n\n…（文件较大，只显示前 256 KB）' : '');
      if (/\.(md|markdown)$/i.test(rel)) pre.classList.add('md');
    }).catch((e) => { pre.textContent = kind ? '读不了这个文件：' + e.message : '这种文件在手机上预览不了。'; if (kind) stage.append(...nearFiles(near)); });
  }
  v.append(bar, stage);
  if (kind === 'video' || kind === 'image') unmadeNote(node, folder, rel, (n) => { if (stage.isConnected) v.insertBefore(n, stage); });
  requestAnimationFrame(() => { if (!v.hidden && viewerClose === close) v.classList.add('open'); });
}

async function readText(url) {
  const res = await fetch(url, { credentials: 'same-origin', cache: 'no-store', headers: { Range: 'bytes=0-262143' } });
  if (res.status === 401) { onSignedOut(); throw new Error('登录已过期'); }
  if (!res.ok) throw new Error('电脑回了 ' + res.status);
  const type = res.headers.get('content-type') || '';
  if (/image|video|audio|octet-stream|zip|pdf/.test(type)) throw new Error('不是文字文件');
  const buf = await res.arrayBuffer();
  const total = Number((res.headers.get('content-range') || '').split('/')[1]) || buf.byteLength;
  return { text: new TextDecoder('utf-8', { fatal: false }).decode(buf.slice(0, 262144)), cut: total > 262144 || buf.byteLength > 262144 };
}

/* ───────────────────────── 状态 ───────────────────────── */

async function renderStatus() {
  const v = $('view-status');
  v.textContent = '';
  const basesBox = h('div', { class: 'card' });
  const tunnelBox = h('div', { class: 'card' });
  const nodesBox = h('div', { class: 'card', id: 'nodes-card' });
  const themeBox = h('div', { class: 'card' });
  const widgetBox = h('div', { class: 'card widget-card' });
  v.append(sectionTitle('桌面小组件'), widgetBox, sectionTitle('外观'), themeBox,
    sectionTitle('AI 程序', iconBtn('refresh', '重新检测', async (ev) => { await busy(ev.currentTarget, async () => { await paintBases(basesBox, true); toast('已重新检测'); }); })), basesBox,
    sectionTitle('连接通道', iconBtn('refresh', '刷新通道状态', async (ev) => { await busy(ev.currentTarget, () => paintTunnels(tunnelBox)); })), tunnelBox,
    sectionTitle('联机电脑', iconBtn('plus', '联机另一台电脑', () => openAddNodeSheet())), nodesBox,
    h('div', { class: 'logout-wrap' }, btn('退出登录', () => logout(), { cls: 'btn-ghost btn-block danger-text', icon: 'logout' })),
    h('p', { class: 'foot-note', text: '小薇远控 · ' + ((S.me && S.me.nodeName) || '') }));
  paintTheme(themeBox);
  paintWidget(widgetBox);
  renderNodeList(nodesBox);
  paintBases(basesBox, false);
  paintTunnels(tunnelBox);
}

// 安卓桌面小组件：手机上装了「小薇」安卓程序，点一下把这台电脑的地址和一把只能看进度的钥匙交给它（viola-remote:// 链接）。
// 钥匙由口令算出来，电脑上换口令就收回了；地址就是现在打开这个网页的地址
export function widgetLink(origin, key, name) {
  return 'viola-remote://connect?u=' + encodeURIComponent(origin) + '&k=' + encodeURIComponent(key) + '&n=' + encodeURIComponent(name || '');
}
function paintWidget(box) {
  box.textContent = '';
  const android = /Android/i.test(navigator.userAgent || '');
  const note = h('p', { class: 'field-note', text: android ? '先装好「小薇」安卓程序，再点上面的按钮就能连上。' : '只有安卓手机能放。' });
  // 钥匙先取好，按钮是一个真链接：有的手机浏览器只在「手指点下去的那一下」放行跳到别的程序，等取完钥匙再跳会被拦
  // 钥匙取的是这台电脑（手机网页所在的那台）的，和链接里的地址对得上；选着联机的另一台电脑也一样
  const go = h('a', { class: 'btn btn-primary btn-block', role: 'button', 'aria-disabled': 'true' }, icon('spark'), h('span', { text: '放到桌面小组件' }));
  go.addEventListener('click', (ev) => {
    if (go.getAttribute('aria-disabled') === 'true') { ev.preventDefault(); return; }
    setTimeout(() => { if (!document.hidden) note.textContent = '没反应的话，是手机上还没装「小薇」安卓程序。装好再点一次。'; }, 1600);
  });
  box.append(h('p', { class: 'widget-lead', text: '在手机桌面放一条进度条，不打开也看得到片子做到哪。' }), go, note);
  if (!android) return;
  GET(nodeUrl(S.self || S.node, '/api/widget-key')).then((got) => {
    if (!got.key) { note.textContent = '电脑上还没设口令，先在电脑上点一次「用手机看」。'; return; }
    go.href = widgetLink(location.origin, got.key, got.nodeName || (S.me && S.me.nodeName) || '');
    go.removeAttribute('aria-disabled');
  }, (e) => { note.textContent = e.message; });
}

function sectionTitle(text, action) { return h('div', { class: 'section-head' }, h('h2', { text }), action || null); }

async function paintBases(box, fresh) {
  box.textContent = '';
  box.append(skeleton(4, 'row'));
  let got;
  try { got = await loadBases(fresh); } catch (e) { box.textContent = ''; box.append(h('p', { class: 'inline-error', text: e.message })); return; }
  box.textContent = '';
  const names = new Set(got.list.map((b) => b.name));
  const rows = got.list.filter((b) => b.name !== 'fake');
  for (const n of BASE_ORDER) if (n !== 'fake' && !names.has(n)) rows.push({ name: n, usable: false, why: '没装或没登录', models: [], missing: true });
  const ready = rows.filter((b) => b.usable !== false).length;
  box.append(h('div', { class: 'stat-line' }, h('b', { text: ready + ' / ' + rows.length }), h('span', { text: ' 个 AI 程序能用' }), got.why ? h('span', { class: 'muted', text: ' · ' + got.why }) : null));
  for (const b of rows) {
    const ok = b.usable !== false;
    const n = (b.models || []).length;
    box.append(h('div', { class: 'base-row' + (ok ? '' : ' off') },
      h('span', { class: 'base-mark b-' + b.name, text: baseLabel(b.name).slice(0, 1) }),
      h('span', { class: 'base-main' }, h('b', { text: baseLabel(b.name) }), h('span', { class: 'base-sub', text: ok ? (b.title || '') + (b.title ? ' · ' : '') + (n ? n + ' 个模型' : b.free_model ? '程序自选模型' : '默认模型') : (b.why || '用不了') })),
      h('span', { class: 'okdot ' + (ok ? 'on' : 'no'), 'aria-label': ok ? '能用' : '用不了' })));
  }
}

async function paintTunnels(box) {
  box.textContent = '';
  box.append(skeleton(2, 'row'));
  let t;
  try { t = await GET(nv('/api/tunnels/status')); } catch (e) { box.textContent = ''; box.append(h('p', { class: 'inline-error', text: e.message })); return; }
  S.tunnels = t;
  box.textContent = '';
  const d = t.daemon || {};
  box.append(h('div', { class: 'stat-line' }, h('span', { class: 'okdot ' + (d.running !== false ? 'on' : 'no') }), h('span', { text: (d.running !== false ? ' 电脑上的小薇开着' : ' 电脑上的小薇没开') + (d.authEnabled === false ? ' · 没设口令' : ' · 要口令才能进') })));
  const ts = t.tailscale || {};
  box.append(tunnelRow({
    icon: 'shield', name: 'Tailscale', role: '主通道 · :8443', on: !!ts.running, installed: ts.installed !== false, url: ts.url, error: ts.error,
    sub: ts.running ? (ts.url || ts.tailnetIp || '已开启') : ts.installed === false ? '没装 Tailscale' : '只在自己的设备之间可见',
    toggle: (on) => POST(nv('/api/tunnels/tailscale'), { action: on ? 'start' : 'stop' }),
  }, box));
  const cf = t.cloudflare || {};
  const noAuth = d.authEnabled === false;
  box.append(tunnelRow({
    icon: 'cloud', name: 'Cloudflare', role: '备用通道' + (cf.mode ? ' · ' + (cf.mode === 'named' ? '固定域名' : '临时域名') : ''), on: !!cf.running, installed: cf.installed !== false, url: cf.url, error: cf.error || (noAuth ? '要先在电脑上生成口令才能开' : ''),
    disabled: noAuth && !cf.running,
    sub: cf.running ? (cf.url || '已开启') : cf.installed === false ? '没装 Cloudflare' : '公网可达，适合不在同一网络时用',
    toggle: (on) => POST(nv('/api/tunnels/cloudflare'), on ? { action: 'start', mode: cf.mode === 'named' ? 'named' : 'quick' } : { action: 'stop' }),
  }, box));
}

function tunnelRow(o, box) {
  const sw = h('input', { type: 'checkbox', class: 'switch-input', role: 'switch', 'aria-label': '开关 ' + o.name, disabled: (!o.installed || o.disabled) ? true : null });
  sw.checked = o.on;
  sw.addEventListener('change', async () => {
    sw.disabled = true;
    try { await o.toggle(sw.checked); toast(o.name + (sw.checked ? ' 已开启' : ' 已关闭')); } catch (e) { sw.checked = !sw.checked; fail(e); }
    await paintTunnels(box);
  });
  const row = h('div', { class: 'tunnel' },
    h('span', { class: 'tunnel-ic' + (o.on ? ' on' : '') }, icon(o.icon)),
    h('span', { class: 'tunnel-main' }, h('span', { class: 'tunnel-name' }, h('b', { text: o.name }), h('span', { class: 'muted', text: ' ' + o.role })), h('span', { class: 'tunnel-sub', text: o.sub })),
    h('label', { class: 'switch-wrap' }, sw, h('span', { class: 'switch', 'aria-hidden': 'true' })));
  const wrap = h('div', { class: 'tunnel-wrap' }, row);
  if (o.url && o.on) {
    const copy = iconBtn('copy', '复制地址', async () => { try { await navigator.clipboard.writeText(o.url); toast('地址已复制'); } catch { toast('复制不了，长按地址手动复制'); } }, 'xs');
    wrap.append(h('div', { class: 'url-line' }, icon('link'), h('span', { class: 'mono url', text: o.url }), copy));
  }
  if (o.error) wrap.append(h('p', { class: 'field-note warn', text: o.error }));
  return wrap;
}

function renderNodeList(box) {
  box = box || $('nodes-card');
  if (!box) return;
  box.textContent = '';
  for (const n of S.nodes) {
    const row = h('div', { class: 'node-row' },
      h('span', { class: 'okdot ' + (n.online ? 'on' : 'no') }),
      h('span', { class: 'node-main' },
        h('span', { class: 'node-title' }, h('b', { text: n.name || n.id }), n.self ? h('span', { class: 'tag tag-accent sm', text: '本机' }) : null, n.id === S.node ? h('span', { class: 'tag sm', text: '正在看' }) : null),
        h('span', { class: 'node-sub', text: n.online ? [n.activeJobs ? n.activeJobs + ' 项工作进行中' : '空闲', n.openProjects ? n.openProjects + ' 个项目打开' : '', n.basesReady ? n.basesReady + ' 个 AI 程序能用' : ''].filter(Boolean).join(' · ') : (n.error || '离线') })));
    if (!n.self) {
      const rm = iconBtn('trash', '移除 ' + (n.name || n.id), () => {
        openSheet({
          title: '移除「' + (n.name || n.id) + '」？',
          body: [h('p', { class: 'sheet-text', text: '只是在这里断开联机，那台电脑上的项目和文件都不受影响。之后可以重新联机。' })],
          actions: [{ label: '取消', cls: 'btn-ghost', close: true }, { label: '移除', cls: 'btn-danger', icon: 'trash', run: async () => { await DEL('/api/nodes/' + encodeURIComponent(n.id)); toast('已移除'); if (S.node === n.id) switchNode(null); await loadNodes(); renderNodeList(); } }],
        });
      }, 'xs');
      row.append(rm);
    }
    box.append(row);
  }
  if (!S.nodes.length) box.append(h('p', { class: 'muted', text: '还没有联机电脑' }));
}

function openAddNodeSheet() {
  const name = h('input', { type: 'text', class: 'input', placeholder: '例如 工作室电脑', autocomplete: 'off', autocapitalize: 'off', 'aria-label': '电脑名称' });
  const url = h('input', { type: 'url', class: 'input mono', placeholder: 'https://pc.xxx.ts.net:8443', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', inputmode: 'url', 'aria-label': '地址' });
  const token = h('input', { type: 'password', class: 'input mono', placeholder: '那台电脑「手机与远控」里的口令', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', 'aria-label': '口令' });
  openSheet({
    title: '联机另一台电脑',
    body: [h('p', { class: 'sheet-text', text: '支持 Tailscale 或 https:// 地址。口令存在系统凭据管理器里，不会明文保存。' }), field('名称', name), field('地址', url), field('口令', token)],
    actions: [
      { label: '取消', cls: 'btn-ghost', close: true },
      { label: '联机', cls: 'btn-primary', icon: 'link', run: async () => {
        if (!name.value.trim() || !url.value.trim() || !token.value) throw new ApiError(0, { error: '名称、地址和口令都要填' });
        await POST('/api/nodes', { name: name.value.trim(), url: url.value.trim(), token: token.value });
        token.value = '';
        toast('已联机');
        await loadNodes();
        renderNodeList();
      } },
    ],
  });
}

function paintTheme(box) {
  box.textContent = '';
  const seg = h('div', { class: 'seg wide', role: 'radiogroup', 'aria-label': '外观' });
  for (const [mode, label, ic] of [['auto', '跟随系统', 'auto'], ['light', '浅色', 'sun'], ['dark', '深色', 'moon']]) {
    const b = h('button', { type: 'button', class: 'seg-b' + (S.theme === mode ? ' on' : ''), role: 'radio', 'aria-checked': S.theme === mode ? 'true' : 'false' }, icon(ic), h('span', { text: label }));
    b.addEventListener('click', () => { applyTheme(mode); paintTheme(box); });
    seg.append(b);
  }
  box.append(seg);
}

/* ── 骨架占位 ── */

function skeleton(n, kind) {
  const box = h('div', { class: 'skel-wrap', 'aria-hidden': 'true' });
  for (let i = 0; i < n; i++) box.append(h('div', { class: 'skel ' + (kind || 'card') }));
  return box;
}

if (HAS_DOM) {
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => boot());
  else boot();
}
