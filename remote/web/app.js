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
  kimi: 'Kimi',
  dsh: 'dsh',
  opencode: 'OpenCode',
  fake: '演示',
});
export const BASE_ORDER = Object.freeze(['antigravity', 'claude', 'codex', 'gemini', 'kimi', 'dsh', 'opencode', 'fake']);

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

export function rawFileUrl(node, folder, rel) {
  return nodeUrl(node, '/api/files/raw', { folder, rel });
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
export function avatarUrl(node, av, size) {
  return nodeUrl(node, '/api/avatars/' + av.ch + '/' + av.pose + '_' + (size || 'm') + '.webp');
}

// 文字里开头的 @称呼：找出要发给谁，返回去掉称呼后的正文
export function parseMention(text, seats) {
  const s = String(text || '');
  const m = /^\s*@(\S+)\s*/.exec(s);
  if (!m) return { to: null, text: s.trim() };
  const who = m[1];
  const hit = (seats || []).find((x) => seatTitle(x) === who || seatId(x) === who);
  if (!hit) return { to: null, text: s.trim() };
  return { to: seatId(hit), text: s.slice(m[0].length).trim() };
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
};

/* ───────────────────────── 下面是浏览器里才跑的部分 ───────────────────────── */

const HAS_DOM = typeof document !== 'undefined' && typeof window !== 'undefined';

const TABS = [
  { id: 'projects', label: '项目', icon: 'projects' },
  { id: 'chat', label: '对话', icon: 'chat' },
  { id: 'badges', label: '工牌', icon: 'badges' },
  { id: 'files', label: '文件', icon: 'files' },
  { id: 'status', label: '状态', icon: 'status' },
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

async function logout() {
  try { await POST('/api/auth/logout', {}); } catch { /* 已经退出也照样回登录页 */ }
  S.me = Object.assign({}, S.me || {}, { authenticated: false });
  showLogin('已退出登录');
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
  try { S.me = await (await fetch('/api/auth/me', requestInit('GET'))).json(); } catch { S.me = null; }
  if (!S.me) { $('boot').hidden = true; showLogin('连不上这台电脑，检查一下网络后刷新'); return; }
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
  else if (S.tab === 'files') renderFiles();
  else if (S.tab === 'status') renderStatus();
}

function renderNoNode() {
  const v = document.querySelector('.view.on');
  if (!v) return;
  v.textContent = '';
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

async function loadNodes(quiet) {
  try {
    const data = await GET('/api/nodes');
    S.nodes = Array.isArray(data.nodes) ? data.nodes : [];
    S.self = data.self || (S.nodes.find((n) => n.self) || {}).id || '';
  } catch (e) {
    if (!quiet) fail(e);
    if (!S.nodes.length && S.me && S.me.nodeId) { S.nodes = [{ id: S.me.nodeId, name: S.me.nodeName || S.me.nodeId, self: true, online: true, activeJobs: 0 }]; S.self = S.me.nodeId; }
  }
  const saved = LS.get('node', null);
  if (!S.node || !S.nodes.some((n) => n.id === S.node)) S.node = S.nodes.some((n) => n.id === saved) ? saved : (S.self || (S.nodes[0] && S.nodes[0].id) || null);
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

function switchNode(id) {
  if (id === S.node) return;
  stopEvents();
  S.node = id;
  LS.set('node', id);
  S.project = null;
  dropStaleSheet();
  S.projects = null;
  S.tunnels = null;
  S.files = { key: '', rel: '', items: [], more: 0, next: 0, query: '', found: null };
  renderNodebar();
  const remembered = S.folderByNode[id];
  if (remembered && S.tab !== 'projects' && S.tab !== 'status') openProject(remembered, { stay: true, quiet: true });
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
  S.projects = { node, list, error: recent.status === 'rejected' && live.status === 'rejected' ? recent.reason : null };
}

async function renderProjects() {
  const v = $('view-projects');
  if (!S.projects || S.projects.node !== S.node) {
    v.textContent = '';
    v.append(skeleton(3));
    try { await loadProjects(); } catch (e) { fail(e); }
    if (S.tab !== 'projects') return;
  }
  v.textContent = '';
  const head = h('div', { class: 'section-head' }, h('h2', { text: '最近的项目' }), iconBtn('refresh', '刷新', async (ev) => { await busy(ev.currentTarget, async () => { S.projects = null; await renderProjects(); }); }));
  v.append(head);
  const list = (S.projects && S.projects.list) || [];
  if (S.projects && S.projects.error) v.append(h('p', { class: 'inline-error', text: S.projects.error.message }));
  if (!list.length) v.append(empty('projects', '还没有最近项目'));
  const ul = h('div', { class: 'proj-list' });
  for (const p of list) ul.append(projectCard(p));
  v.append(ul, openForm());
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

function openForm() {
  const input = h('input', { type: 'text', class: 'input mono', placeholder: '例如 D:\\作品\\新片', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', enterkeyhint: 'go', 'aria-label': '项目文件夹路径' });
  const name = h('input', { type: 'text', class: 'input', placeholder: '项目名（新建时可选）', autocomplete: 'off', enterkeyhint: 'done', 'aria-label': '项目名' });
  const open = btn('打开', null, { cls: 'btn-primary', icon: 'open' });
  const init = btn('新建', null, { icon: 'plus' });
  open.addEventListener('click', () => { const f = input.value.trim(); if (!f) { toast('先填文件夹路径'); input.focus(); return; } busy(open, () => openProject(f)); });
  init.addEventListener('click', () => {
    const f = input.value.trim();
    if (!f) { toast('先填文件夹路径'); input.focus(); return; }
    busy(init, async () => {
      await POST(nv('/v1/projects/init'), name.value.trim() ? { folder: f, name: name.value.trim() } : { folder: f });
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

async function openProject(folder, opt) {
  const o = opt || {};
  const node = S.node;
  try {
    const got = await POST(nv('/v1/projects/open'), { folder });
    const real = (got && got.folder) || folder;
    if (node !== S.node) return;
    S.folderByNode[node] = real;
    LS.set('folderByNode', S.folderByNode);
    S.project = { node, folder: real, name: (got && got.state && got.state.project && got.state.project.name) || folderName(real), state: (got && got.state) || null, events: [], ids: new Set(), cursor: null, names: {}, loaded: false, opened: {} };
    S.files = { key: '', rel: '', items: [], more: 0, next: 0, query: '', found: null };
    S.projects = null;
    dropStaleSheet();
    await refreshProject(true);
    startEvents();
    if (o.stay) { renderHeader(); renderTab(); } else setTab('chat', true);
  } catch (e) {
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

async function refreshProject(first) {
  const p = S.project;
  if (!p) return;
  if (refreshing) { await refreshing; if (S.project !== p) return; }
  refreshing = (async () => {
    const [tl, st, talk] = await Promise.allSettled([
      GET(nv('/v1/projects/timeline', { folder: p.folder, after: p.cursor || undefined })),
      GET(nv('/v1/projects/state', { folder: p.folder })),
      first ? POST(nv('/v1/projects/talk'), { folder: p.folder }) : Promise.resolve(null),
    ]);
    if (S.project !== p) return;
    let added = 0;
    if (tl.status === 'fulfilled') {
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
    if (st.status === 'fulfilled' && st.value.state) {
      p.state = st.value.state;
      if (p.state.names) p.names = p.state.names;
      if (p.state.project && p.state.project.name) p.name = p.state.project.name;
    }
    if (talk.status === 'fulfilled' && talk.value && talk.value.talk) {
      const t = talk.value.talk;
      if (t.names && typeof t.names === 'object') p.names = Object.assign({}, t.names, p.names);
      if (t.projectName && !p.name) p.name = t.projectName;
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

function stopEvents() {
  if (evCtl) { evCtl.abort(); evCtl = null; }
  clearTimeout(evTimer);
  clearInterval(pollTimer);
  pollTimer = 0;
}

function startEvents() {
  stopEvents();
  const p = S.project;
  if (!p || document.hidden) return;
  const ctl = new AbortController();
  evCtl = ctl;
  const url = nodeUrl(p.node, '/v1/events', { folder: p.folder });
  (async () => {
    let res;
    try {
      res = await fetch(url, { method: 'GET', credentials: 'same-origin', cache: 'no-store', headers: { Accept: 'text/event-stream' }, signal: ctl.signal });
    } catch (e) { if (ctl.signal.aborted) return; return retryEvents(ctl); }
    if (res.status === 401) { onSignedOut(); return; }
    if (res.status === 502) {
      const bad = await res.json().catch(() => null);
      if (bad && bad.code === 'peer_auth_failed') { notePeerAuth(bad); return; }   // 对端口令失效：不停重连没有用，本机登录不动
      return retryEvents(ctl);
    }
    if (!res.ok || !res.body) return retryEvents(ctl);
    evRetry = 0;
    setLive(true);
    clearInterval(pollTimer);
    pollTimer = 0;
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
  setLive(false);
  const wait = Math.min(30000, 1000 * Math.pow(2, evRetry++));
  evTimer = setTimeout(() => { if (evCtl === ctl) startEvents(); }, wait);
  if (!pollTimer) pollTimer = setInterval(() => { if (!document.hidden) scheduleRefresh(0); }, 8000);
}

function setLive(on) {
  const dot = document.querySelector('.live-dot');
  if (dot) { dot.classList.toggle('on', on); dot.title = on ? '实时连接中' : '正在重连'; }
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
  ta.value = S.composer.draft || '';
  ta.addEventListener('input', () => { S.composer.draft = ta.value; autosize(ta); syncTarget(ta); });
  ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && window.matchMedia('(hover: hover)').matches) { e.preventDefault(); send(); } });
  const seg = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': '发送方式' });
  for (const [mode, label, tip] of [['ask', '发话', '交代一件事，成员会开工'], ['tell', '插话', '给正在干活的成员补一句，不会另起一件事']]) {
    const b = h('button', { type: 'button', class: 'seg-b', role: 'radio', 'data-mode': mode, title: tip, text: label });
    b.addEventListener('click', () => { S.composer.mode = mode; LS.set('mode', mode); paintComposerState(); });
    seg.append(b);
  }
  const sendB = h('button', { type: 'button', class: 'send', 'aria-label': '发送' }, icon('send'));
  sendB.addEventListener('click', () => send());
  const stopB = h('button', { type: 'button', class: 'stop', 'aria-label': '停止所有成员的工作' }, icon('stop'));
  stopB.addEventListener('click', () => confirmStop());
  const target = h('div', { class: 'target', hidden: true });
  const liveDot = h('span', { class: 'live-dot', title: '实时连接' });
  const composer = h('div', { class: 'composer' },
    members,
    target,
    h('div', { class: 'composer-box' }, ta, h('div', { class: 'composer-bar' }, liveDot, seg, h('span', { class: 'grow' }), stopB, sendB)));
  v.append(list, composer);
  chatBuilt = { project: p, list, flow, tail, blocks: [], tailSig: '', members, ta, seg, sendB, stopB, target };
  autosize(ta);
  syncTarget(ta);
}

function autosize(ta) {
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight, 132) + 'px';
}

function syncTarget(ta) {
  if (!chatBuilt) return;
  const m = parseMention(ta.value, seatsOf());
  S.composer.to = m.to;
  const t = chatBuilt.target;
  if (m.to) {
    t.hidden = false;
    t.textContent = '';
    const seat = seatsOf().find((s) => seatId(s) === m.to);
    t.append(miniAvatar(m.to, 'xs'), h('span', { text: '发给 ' + nameOf(m.to) }), ...(seatReadOnly(seat) ? [h('span', { class: 'ro', text: '只读' })] : []));
    const x = iconBtn('close', '不指定成员', () => { ta.value = ta.value.replace(/^\s*@\S+\s*/, ''); S.composer.draft = ta.value; syncTarget(ta); ta.focus(); }, 'xs');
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
  const body = ta.value.replace(/^\s*@\S+\s*/, '');
  ta.value = '@' + nameOf(id) + ' ' + body;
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
  if (!p || !chatBuilt) return;
  const raw = chatBuilt.ta.value;
  const m = parseMention(raw, seatsOf());
  if (!m.text) { toast(m.to ? '写上要对 ' + nameOf(m.to) + ' 说的话' : '先写点什么'); return; }
  const body = { folder: p.folder, text: m.text };
  if (m.to) body.to = m.to;
  await busy(chatBuilt.sendB, async () => {
    await POST(S.composer.mode === 'tell' ? nv('/v1/projects/tell') : nv('/v1/projects/ask'), body);
    chatBuilt.ta.value = m.to ? '@' + nameOf(m.to) + ' ' : '';
    S.composer.draft = chatBuilt.ta.value;
    autosize(chatBuilt.ta);
    scheduleRefresh(0);
    scrollChat(true);
  });
}

function confirmStop(seat) {
  const who = seat ? nameOf(seat) : '所有成员';
  openSheet({
    title: '停止' + who + '的工作？',
    body: [h('p', { class: 'sheet-text', text: seat ? '会停下 ' + who + ' 手上正在做的事，已经写好的文件不会删。' : '会停下这个项目里正在做的所有事，已经写好的文件不会删。' })],
    actions: [
      { label: '先不停', cls: 'btn-ghost', close: true },
      { label: '停止', cls: 'btn-danger', icon: 'stop', run: async () => { await POST(nv('/v1/projects/cancel'), seat ? { folder: S.project.folder, seat } : { folder: S.project.folder }); toast('已停止'); scheduleRefresh(0); } },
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
  bubble.append(richText(e.text));
  const files = (e.files || []).filter((f) => typeof f === 'string' && mediaKind(f));
  const refs = findRefs(e.text).map((r) => r.rel);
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
function richText(text) {
  const s = String(text || '');
  const box = h('div', { class: 'text' });
  const refs = findRefs(s);
  if (!refs.length) { box.textContent = s; return box; }
  let at = 0;
  const holder = h('div', { class: 'inline-previews' });
  for (const r of refs) {
    if (r.index > at) box.append(document.createTextNode(s.slice(at, r.index)));
    box.append(refChip(r.rel, holder, true));
    at = r.index + r.rel.length;
  }
  if (at < s.length) box.append(document.createTextNode(s.slice(at)));
  return h('div', null, box, holder);
}

function refChip(rel, holder, inline) {
  const kind = mediaKind(rel) || 'file';
  const b = h('button', { type: 'button', class: 'ref' + (inline ? ' inline' : ''), title: rel });
  b.append(icon(kind === 'text' ? 'file' : kind), h('span', { text: inline ? rel : folderName(rel) }));
  b.addEventListener('click', () => {
    if (kind === 'text' || kind === 'file') { openViewer(rel); return; }
    const key = 'pv-' + rel;
    const old = [...holder.children].find((c) => c.dataset.key === key);
    if (old) { old.remove(); b.classList.remove('on'); return; }
    b.classList.add('on');
    holder.append(inlinePreview(rel, kind, key));
  });
  return b;
}

function inlinePreview(rel, kind, key) {
  const url = rawFileUrl(S.node, S.project.folder, rel);
  const box = h('div', { class: 'pv', 'data-key': key });
  let media;
  if (kind === 'image') media = h('img', { src: url, alt: rel, loading: 'lazy', decoding: 'async' });
  else if (kind === 'video') media = h('video', { src: url, controls: true, playsinline: true, preload: 'metadata' });
  else media = h('audio', { src: url, controls: true, preload: 'metadata' });
  media.addEventListener('error', () => { box.textContent = ''; box.append(h('p', { class: 'pv-err', text: '这个文件打不开。' })); }, { once: true });
  box.append(media, h('div', { class: 'pv-bar' }, h('span', { class: 'pv-name', text: rel }), iconBtn('expand', '全屏查看', () => openViewer(rel), 'xs')));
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
    ul.append(h('li', { class: 'act-li k-' + e.kind }, icon(WORK_ICON[e.kind] || 'spark'), h('span', { class: 'act-who', text: nameOf(e.seat) }), h('span', { class: 'act-li-text' }, richText(workWords(e.text))), h('time', { text: clock(e.t) })));
  }
  d.append(ul);
  return d;
}

// 门禁：最近一次检查里没通过的项，可以当场放行
function gateCards() {
  const p = S.project;
  const lastChecks = [...p.events].reverse().find((e) => e.kind === 'checks' && Array.isArray(e.checks));
  if (!lastChecks) return [];
  const waived = new Set(p.events.filter((e) => e.kind === 'waive' && e.t >= lastChecks.t).map((e) => (/「(.+?)」/.exec(e.text) || [])[1]));
  const bad = lastChecks.checks.filter((c) => c && c.state !== 'passed' && !waived.has(c.name));
  if (!bad.length) return [];
  const card = h('div', { class: 'gate' }, h('div', { class: 'gate-hd' }, icon('shield'), h('b', { text: '交付检查没通过' }), h('span', { class: 'gate-sub', text: nameOf(lastChecks.seat) })));
  for (const c of bad) {
    const why = c.why || (c.problems || []).join('；');
    const w = btn('放行', null, { cls: 'btn-sm' });
    w.addEventListener('click', () => waiveSheet(c.name));
    card.append(h('div', { class: 'gate-row' }, h('div', { class: 'gate-main' }, h('b', { text: c.name }), why ? h('p', { class: 'gate-text', text: why }) : null), w));
  }
  return [card];
}

function waiveSheet(name) {
  const reason = h('textarea', { class: 'input', rows: '3', placeholder: '为什么这次放行（可不填）', 'aria-label': '放行理由' });
  openSheet({
    title: '放行「' + name + '」',
    body: [h('p', { class: 'sheet-text', text: '只放行下一次交付，之后照常检查。' }), reason],
    actions: [
      { label: '取消', cls: 'btn-ghost', close: true },
      { label: '放行', cls: 'btn-primary', icon: 'check', run: async () => { await POST(nv('/v1/projects/waive'), { folder: S.project.folder, name, reason: reason.value.trim() }); toast('已放行'); scheduleRefresh(0); } },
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
  go.addEventListener('click', () => {
    const text = ta.value.trim();
    if (!text) { ta.focus(); return; }
    busy(go, async () => {
      const body = { folder: S.project.folder, text, to: q.sender };
      if (q.id !== undefined && q.id !== null) body.question = q.id;
      await POST(nv('/v1/projects/answer'), body);
      delete p.drafts[q.id];
      toast('已回复');
      scheduleRefresh(0);
    });
  });
  return h('div', { class: 'ask' },
    h('div', { class: 'ask-hd' }, miniAvatar(q.sender, 'xs'), h('b', { text: nameOf(q.sender) + ' 在等你回答' }), h('time', { text: clock(q.t) })),
    h('div', { class: 'ask-q' }, richText(q.text)),
    ta, h('div', { class: 'row-btns end' }, go));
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
    h('label', { class: 'switch-row' }, h('span', { class: 'switch-text' }, h('b', { text: '只读' }), h('span', { text: '只看文件给建议，不改项目里的文件' })), ro, h('span', { class: 'switch', 'aria-hidden': 'true' })),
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
  requestAnimationFrame(() => root.classList.add('open'));
}

function closeSheet() {
  const root = $('sheet-root');
  sheetLock = null;
  if (root.hidden) return;
  root.classList.remove('open');
  if (sheetClose) { sheetClose(); sheetClose = null; }
  setTimeout(() => { if (!root.classList.contains('open')) { root.hidden = true; root.textContent = ''; } }, 220);
}

/* ───────────────────────── 文件 ───────────────────────── */

async function renderFiles() {
  const v = $('view-files');
  if (!(await ensureProject())) { noProject(v); return; }
  const key = S.node + '|' + S.project.folder;
  if (S.files.key !== key) { S.files = { key, rel: '', items: [], more: 0, next: 0, query: '', found: null, loaded: false }; }
  v.textContent = '';
  const search = h('input', { type: 'search', class: 'input search-input', placeholder: '搜文件名', value: S.files.query, enterkeyhint: 'search', autocomplete: 'off', 'aria-label': '搜索文件' });
  let timer = 0;
  search.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => runFind(search.value), 260); });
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
  if (!more) { f.rel = rel; f.items = []; f.next = 0; f.found = null; paintCrumbs(); if (f.ui) { f.ui.listBox.textContent = ''; f.ui.listBox.append(skeleton(5, 'row')); } }
  try {
    const got = await GET(nv('/v1/projects/files', { folder, rel: f.rel, offset: more ? f.next : 0, limit: 200 }));
    if (S.files !== f || f.rel !== rel) return;
    f.items = more ? f.items.concat(got.items || []) : (got.items || []);
    f.next = got.next_offset !== undefined ? got.next_offset : f.items.length;
    f.more = got.more || 0;
    f.loaded = true;
  } catch (e) { fail(e); f.loaded = true; }
  paintFiles();
}

async function runFind(q) {
  const f = S.files;
  f.query = String(q || '').trim();
  if (!f.query) { f.found = null; paintCrumbs(); paintFiles(); if (!f.loaded) loadDir(f.rel, false); return; }
  try {
    const got = await GET(nv('/v1/projects/find', { folder: S.project.folder, query: f.query, limit: 40 }));
    if (S.files !== f || f.query !== String(q || '').trim()) return;
    f.found = { items: got.items || [], partial: !!got.partial };
  } catch (e) { fail(e); f.found = { items: [], partial: false }; }
  paintFiles();
}

function fileIcon(it) { if (it.dir) return 'folder'; const k = mediaKind(it.name || it.path); return k === 'text' ? 'file' : k || 'file'; }

function paintFiles() {
  const f = S.files;
  const box = f.ui && f.ui.listBox;
  if (!box) return;
  box.textContent = '';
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
  if (!f.found && f.more > 0) {
    const m = btn('再加载 ' + Math.min(f.more, 200) + ' 个（还有 ' + f.more + ' 个）', null, { cls: 'btn-ghost btn-block' });
    m.addEventListener('click', () => busy(m, () => loadDir(f.rel, true)));
    box.append(m);
  }
}

/* ── 全屏预览 ── */

function openViewer(rel) {
  const v = $('viewer');
  const node = S.node;
  const folder = S.project.folder;
  const url = rawFileUrl(node, folder, rel);
  const kind = mediaKind(rel);
  v.textContent = '';
  v.hidden = false;
  const close = () => { v.classList.remove('open'); for (const m of v.querySelectorAll('video,audio')) m.pause(); setTimeout(() => { if (!v.classList.contains('open')) { v.hidden = true; v.textContent = ''; } }, 200); document.removeEventListener('keydown', onKey); };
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
    }).catch((e) => { pre.textContent = kind ? '读不了这个文件：' + e.message : '这种文件在手机上预览不了。'; });
  }
  v.append(bar, stage);
  requestAnimationFrame(() => v.classList.add('open'));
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
  v.append(sectionTitle('AI 程序', iconBtn('refresh', '重新检测', async (ev) => { await busy(ev.currentTarget, async () => { await paintBases(basesBox, true); toast('已重新检测'); }); })), basesBox,
    sectionTitle('连接通道', iconBtn('refresh', '刷新通道状态', async (ev) => { await busy(ev.currentTarget, () => paintTunnels(tunnelBox)); })), tunnelBox,
    sectionTitle('联机电脑', iconBtn('plus', '联机另一台电脑', () => openAddNodeSheet())), nodesBox,
    sectionTitle('外观'), themeBox,
    h('div', { class: 'logout-wrap' }, btn('退出登录', () => logout(), { cls: 'btn-ghost btn-block danger-text', icon: 'logout' })),
    h('p', { class: 'foot-note', text: '小薇远控 · ' + ((S.me && S.me.nodeName) || '') }));
  paintTheme(themeBox);
  renderNodeList(nodesBox);
  paintBases(basesBox, false);
  paintTunnels(tunnelBox);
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
  box.append(h('div', { class: 'stat-line' }, h('span', { class: 'okdot ' + (d.running !== false ? 'on' : 'no') }), h('span', { text: ' 远控服务' + (d.port ? ' · 端口 ' + d.port : '') + (d.authEnabled === false ? ' · 没设口令' : ' · 口令已启用') })));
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
    sub: cf.running ? (cf.url || '已开启') : cf.installed === false ? '没装 cloudflared' : '公网可达，适合不在同一网络时用',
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
          actions: [{ label: '取消', cls: 'btn-ghost', close: true }, { label: '移除', cls: 'btn-danger', icon: 'trash', run: async () => { await DEL('/api/nodes/' + encodeURIComponent(n.id)); toast('已移除'); if (S.node === n.id) S.node = null; await loadNodes(); renderNodeList(); } }],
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
