// 头像包：从一个文件夹读大头照形象（一份 manifest.json 加一组图）。只读清单和图，不跑包里的任何东西。
// 读不了、读坏了、缺图就返回 error，软件退回代码画的小人。纯 Node，不依赖 Electron，单元测试直接加载。
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');

const ID = /^[a-z][a-z0-9_-]{0,15}$/;
const POSE = /^[a-z][a-z0-9]{0,15}$/;
const SIZE_KEYS = ['s', 'm', 'b'];
// 每个角色至少要有干活那一张（三种尺寸）。组件（creator-figure.js）和手机网页遇到角色没有的姿态，就用这一张顶着；
// 其余姿态的图以后放进角色文件夹、在 poses 里登记，不改代码就会用上。
const NEEDED = ['work'];
const COLOR = /^#[0-9a-fA-F]{6}$/;

// 一张头像图最多这么大：再大的（或者一边读一边还在长的）不读进主进程，免得卡住窗口
const MAX_PACK_IMAGE_BYTES = 16 * 1024 * 1024;
// PNG 解压出来的扫描线最多这么大：小小的压缩数据也解不出几个 G 来卡住主进程
const MAX_PACK_PIXEL_BYTES = 64 * 1024 * 1024;
const PNG_DEPTHS = {0: [1, 2, 4, 8, 16], 2: [8, 16], 3: [1, 2, 4, 8], 4: [8, 16], 6: [8, 16]};
const PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4};

// WebP 的两种图像帧：认得出返回帧里写的 {w, h}，块太短、不是关键帧、没有签名都给 null
function vp8l(bytes, data, sz) {
  if (sz < 5 || bytes[data] !== 0x2f) return null;
  const v = bytes.readUInt32LE(data + 1); return {w: (v & 0x3fff) + 1, h: ((v >> 14) & 0x3fff) + 1};
}
function vp8(bytes, data, sz) {
  if (sz < 10 || (bytes[data] & 1) !== 0 || bytes[data + 3] !== 0x9d || bytes[data + 4] !== 0x01 || bytes[data + 5] !== 0x2a) return null;
  return {w: bytes.readUInt16LE(data + 6) & 0x3fff, h: bytes.readUInt16LE(data + 8) & 0x3fff};
}

function pngImage(bytes, ok) {
  if (bytes.length < 45 || bytes.readUInt32BE(0) !== 0x89504e47 || bytes.readUInt32BE(4) !== 0x0d0a1a0a
      || bytes.readUInt32BE(8) !== 13 || bytes.toString('ascii', 12, 16) !== 'IHDR') return null;
  const w = bytes.readUInt32BE(16), h = bytes.readUInt32BE(20), depth = bytes[24], color = bytes[25], inter = bytes[28];
  if (!ok(w, h) || bytes[26] !== 0 || bytes[27] !== 0 || (inter !== 0 && inter !== 1) || !(PNG_DEPTHS[color] || []).includes(depth)) return null;
  const idats = []; let o = 8, ended = false;
  while (o + 12 <= bytes.length) {   // 一块一块走：[长度][类型][数据][CRC]，哪块越界都不认
    const len = bytes.readUInt32BE(o), type = bytes.toString('ascii', o + 4, o + 8);
    if (o + 12 + len > bytes.length) return null;
    if (type === 'IDAT' && len) idats.push(bytes.subarray(o + 8, o + 8 + len));
    o += 12 + len;
    if (type === 'IEND') { ended = len === 0 && o === bytes.length; break; }
  }
  if (!ended || !idats.length) return null;
  const expected = h * (1 + Math.ceil(w * PNG_CHANNELS[color] * depth / 8));
  if (inter === 0 && expected > MAX_PACK_PIXEL_BYTES) return null;
  const pixels = zlib.inflateSync(Buffer.concat(idats), {maxOutputLength: inter === 0 ? expected : MAX_PACK_PIXEL_BYTES});   // 坏的、截断的压缩数据直接抛
  return (inter === 0 ? pixels.length === expected : pixels.length > 0) ? {type: 'image/png', w, h} : null;
}

function webpImage(bytes, ok) {
  if (bytes.length < 30 || bytes.toString('ascii', 0, 4) !== 'RIFF' || bytes.toString('ascii', 8, 12) !== 'WEBP') return null;
  const riff = bytes.readUInt32LE(4), riffEnd = 8 + riff;
  if (riff < 22 || riffEnd > bytes.length) return null;   // 声明的长度要装得进文件
  let o = 12, w = 0, h = 0, extended = false, hasPayload = false;
  // 帧里的图不能比画布大；帧认不出来整张不认
  const frame = (tag, data, sz) => {
    const f = tag === 'VP8L' ? vp8l(bytes, data, sz) : vp8(bytes, data, sz);
    return !!f && f.w >= 1 && f.h >= 1 && f.w <= w && f.h <= h;
  };
  while (o + 8 <= riffEnd) {   // 每一块都要装在声明的长度里，块和块之间按两字节对齐，最后正好走到头
    const tag = bytes.toString('ascii', o, o + 4), sz = bytes.readUInt32LE(o + 4), data = o + 8, dataEnd = data + sz;
    if (dataEnd > riffEnd) return null;
    if (o === 12) {
      if (tag === 'VP8X') { if (sz !== 10) return null; extended = true; w = 1 + bytes.readUIntLE(data + 4, 3); h = 1 + bytes.readUIntLE(data + 7, 3); }
      else if (tag === 'VP8L' || tag === 'VP8 ') {
        const f = tag === 'VP8L' ? vp8l(bytes, data, sz) : vp8(bytes, data, sz);
        if (!f) return null; w = f.w; h = f.h; hasPayload = true;
      } else return null;
    } else if (extended && (tag === 'VP8L' || tag === 'VP8 ')) {
      if (!frame(tag, data, sz)) return null; hasPayload = true;
    } else if (extended && tag === 'ANMF') {
      if (sz < 24) return null;
      let p = data + 16, found = false;
      while (p + 8 <= dataEnd) {
        const t = bytes.toString('ascii', p, p + 4), s = bytes.readUInt32LE(p + 4);
        if (p + 8 + s > dataEnd) return null;
        if (t === 'VP8L' || t === 'VP8 ') { if (!frame(t, p + 8, s)) return null; found = true; }
        p += 8 + s + (s & 1);
      }
      if (!found) return null; hasPayload = true;
    } else if (!extended) return null;   // 简单格式只有一块图像帧，后面不许再拼东西
    o = dataEnd + (sz & 1);
  }
  return o === riffEnd && hasPayload && ok(w, h) ? {type: 'image/webp', w, h} : null;
}

// 按整个文件认图：bytes 是完整的文件内容。PNG 要签名、合法的 IHDR、一块块不越界、有图像数据、以 IEND 收尾，
// 图像数据要解得开、解出来的长度和宽高对得上；WebP 要 RIFF 声明的长度装得进文件、每块都装得下，而且真有一帧认得出的图（VP8L / VP8 / 动图帧）。
// 宽高都要是正数。认得出返回 {type, w, h}，假头、只剩文件头、截断、空容器、解不开的一律 null。
function imageHeader(bytes) {
  const ok = (w, h) => w > 0 && h > 0 && w <= 65535 && h <= 65535;
  try { return pngImage(bytes, ok) || webpImage(bytes, ok); } catch { return null; }
}

// 从打开的文件里分块读完整份，最多 MAX_PACK_IMAGE_BYTES；空的、太大的、打开以后还在长的都给 null。读包和协议给图共用这一份。
function readBounded(fd, size) {
  if (size <= 0 || size > MAX_PACK_IMAGE_BYTES) return null;
  const chunks = []; let total = 0;
  for (;;) {
    const chunk = Buffer.alloc(Math.min(1 << 20, MAX_PACK_IMAGE_BYTES + 1 - total));
    const n = fs.readSync(fd, chunk, 0, chunk.length, null);
    if (!n) break;
    chunks.push(chunk.subarray(0, n)); total += n;
    if (total > MAX_PACK_IMAGE_BYTES) return null;   // 打开以后还在长
  }
  return total ? Buffer.concat(chunks, total) : null;
}

function imageSize(file) {
  // 读包时和协议给图一样核整个文件：只有文件头、图像数据坏了的不登记。
  const fd = fs.openSync(file, 'r'); let bytes = null;
  try { const st = fs.fstatSync(fd); bytes = st.isFile() ? readBounded(fd, st.size) : null; } finally { fs.closeSync(fd); }
  const hdr = bytes && imageHeader(bytes);
  return hdr ? {w: hdr.w, h: hdr.h} : null;
}

// 包里的一样东西（清单、角色文件夹、图）：它自己不是链接或目录联接，真实位置也还在包的真实根目录 realRoot 里（Windows 不分大小写），
// 才返回它的真实路径；否则（指到包外、读不了、不在）返回 null。读之前、登记之前、协议给图之前都先过这一道。
function inPack(realRoot, full) {
  try {
    if (fs.lstatSync(full).isSymbolicLink()) return null;
    const real = fs.realpathSync.native(full), fold = s => process.platform === 'win32' ? s.toLowerCase() : s;
    const rel = path.relative(fold(realRoot), fold(real));
    return rel && rel.split(path.sep)[0] !== '..' && !path.isAbsolute(rel) ? real : null;
  } catch { return null; }
}

// 协议给图用：先过 inPack，再按核过的真实路径打开（不跟链接），核打开的是普通文件、就是刚才核过的那一个（打开之后再核一次还在包里），
// 字节从这个打开的文件里分块读出来，最多 MAX_PACK_IMAGE_BYTES；返回 {bytes, type}，type 按文件头认（PNG 或 WebP）。
// 中间被换成别的、读不了、是空的、太大、认不出是什么图，都给 null（协议回 404）。
function packAsset(realRoot, full) {
  const real = inPack(realRoot, full); if (!real) return null;
  let fd = null;
  try {
    fd = fs.openSync(real, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
    const got = fs.fstatSync(fd), now = fs.lstatSync(real);
    if (!got.isFile() || !now.isFile() || got.ino !== now.ino || got.dev !== now.dev || inPack(realRoot, full) !== real) return null;
    const bytes = readBounded(fd, got.size);   // 空的、太大的、打开以后还在长的不读
    if (!bytes) return null;
    const hdr = imageHeader(bytes);   // 假头、截断、空容器、解不开的都不当成图
    return hdr ? {bytes, type: hdr.type} : null;
  } catch { return null; } finally { if (fd !== null) try { fs.closeSync(fd); } catch {} }
}

function packBytes(realRoot, full) {
  const a = packAsset(realRoot, full); return a ? a.bytes : null;
}

// 读一个头像包文件夹。返回 {manifest, files, root} 或 {error: 一句说清哪里不对的话}。
// files 是「角色/图_尺寸.webp」到本机真实路径的对应，主进程只按它给图，别的路径一律不给；root 是包的真实根目录，给图时再核一次。
function readPack(root) {
  try {
    if (!root || typeof root !== 'string') return {error: '没配头像包。'};
    root = path.resolve(root);
    if (!fs.statSync(root, {throwIfNoEntry: false})?.isDirectory()) return {error: '头像包文件夹不在：' + root};
    const realRoot = fs.realpathSync.native(root);   // 配的路径本身可以是链接：它指到哪，包就在哪；包里面的东西不许再指出去
    const listed = inPack(realRoot, path.join(realRoot, 'manifest.json'));
    if (!listed) return {error: 'manifest.json 不在头像包里，或者是指到包外面的链接，没有读。'};
    let raw;
    try { raw = JSON.parse(fs.readFileSync(listed, 'utf8')); } catch (e) { return {error: 'manifest.json 读不了：' + e.message}; }
    if (!raw || raw.format !== 'creator-figure-pack' || raw.version !== 1) return {error: 'manifest.json 要写 "format": "creator-figure-pack" 和 "version": 1。'};
    const sizes = raw.sizes || {};
    for (const k of SIZE_KEYS) if (!(Number.isInteger(sizes[k]) && sizes[k] >= 32 && sizes[k] <= 1024)) throw Error(`sizes.${k} 要写 32 到 1024 的整数像素。`);
    const chars = raw.characters;
    if (!chars || typeof chars !== 'object' || !Object.keys(chars).length) throw Error('manifest.json 里没有 characters。');
    const files = {}, characters = {};
    for (const [id, c] of Object.entries(chars)) {
      if (!ID.test(id)) throw Error('角色编号只用小写英文字母开头：' + id);
      const poses = Array.isArray(c?.poses) ? c.poses : [];
      const missing = NEEDED.filter(p => !poses.includes(p));
      if (missing.length) throw Error(`${id} 少了这些图：${missing.join('、')}`);
      const dir = path.join(realRoot, id);
      if (fs.lstatSync(dir, {throwIfNoEntry: false}) && !inPack(realRoot, dir)) throw Error(`${id} 文件夹是指到头像包外面的链接，没有用。`);
      for (const pose of poses) {
        if (!POSE.test(pose)) throw Error(`${id} 的图名只用小写英文字母和数字：${pose}`);
        for (const k of SIZE_KEYS) {
          const rel = `${id}/${pose}_${k}.webp`, full = inPack(realRoot, path.join(dir, `${pose}_${k}.webp`));
          if (!full) throw Error(fs.lstatSync(path.join(dir, `${pose}_${k}.webp`), {throwIfNoEntry: false}) ? `图 ${rel} 是指到头像包外面的链接，没有用。` : '找不到图 ' + rel);
          if (!fs.statSync(full).isFile()) throw Error('找不到图 ' + rel);
          const size = imageSize(full);
          if (!size) throw Error('认不出图的格式（要 WebP）：' + rel);
          if (size.w !== sizes[k] || size.h !== sizes[k]) throw Error(`${rel} 应该是 ${sizes[k]}×${sizes[k]}，实际 ${size.w}×${size.h}`);
          files[rel] = full;
        }
      }
      characters[id] = {name: typeof c.name === 'string' ? c.name.slice(0, 40) : id, poses: poses.slice()};
    }
    const assign = {};
    for (const [seat, id] of Object.entries(raw.assign || {})) {
      if (!characters[id]) throw Error(`assign 里 ${seat} 用的角色 ${id} 没有定义。`);
      assign[String(seat).slice(0, 40)] = id;
    }
    if (!assign['*']) throw Error('assign 要写 "*"（其余席位用哪位）。');
    // rotate：没点名的成员轮着用的角色（按成员在名单里的位置）。没写就都用 assign["*"]，旧的头像包照旧能用。
    const rotate = [];
    if (raw.rotate !== undefined) {
      if (!Array.isArray(raw.rotate) || raw.rotate.length > 16) throw Error('rotate 要写角色编号的列表（最多 16 个）。');
      for (const id of raw.rotate) { if (!Object.hasOwn(characters, id)) throw Error(`rotate 里的角色 ${id} 没有定义。`); if (!rotate.includes(id)) rotate.push(id); }
    }
    const palette = Array.isArray(raw.palette) ? raw.palette : [];
    if (!palette.length || !palette.every(p => p && COLOR.test(p.tile) && COLOR.test(p.ring))) throw Error('palette 要写至少一组 {"tile": "#rrggbb", "ring": "#rrggbb"}。');
    const manifest = {format: raw.format, version: 1, name: String(raw.name || '').slice(0, 40), sizes: {s: sizes.s, m: sizes.m, b: sizes.b},
                      characters, assign, ...(rotate.length ? {rotate} : {}), palette: palette.map(p => ({tile: p.tile, ring: p.ring}))};
    return {manifest, files, root: realRoot};
  } catch (e) { return {error: e.message}; }
}

// 本机配置里写的头像包路径：环境变量 CREATOR_AVATAR_PACK 优先（只给自查用，空字符串表示不用），其次用户目录里的 local.json，
// 都没写就用软件自带的那一包（shell/头像包，Viola 是小薇，其余成员轮着用四个毛绒新角色），不再退回空的小人。
const BUILT_IN = path.join(__dirname, '头像包');
function configuredPack(userData, env = process.env) {
  if (env.CREATOR_AVATAR_PACK !== undefined) return env.CREATOR_AVATAR_PACK || null;
  try { const v = JSON.parse(fs.readFileSync(path.join(userData, 'local.json'), 'utf8')); if (typeof v.avatarPack === 'string' && v.avatarPack) return v.avatarPack; }
  catch {}
  return BUILT_IN;
}

// 新样子那四个效果（ui/motion.js）放不放：同一个 local.json 里的 dissolveEffects。
// "system"（不写也是它）跟着系统的「减少动态效果」；"on" 系统关着也放；"off" 一律不放。别的值当没写。
function configuredEffects(userData) {
  try { const v = JSON.parse(fs.readFileSync(path.join(userData, 'local.json'), 'utf8')).dissolveEffects; if (v === 'on' || v === 'off') return v; }
  catch {}
  return 'system';
}

// 真正拿来用的那一包：老用户的 local.json 里常记着以前那套小人（没有小薇）的包。带队的 Viola 要是小薇：记下的包里带队不是「小薇」
// 就用软件自带的那一包（包坏了、读不出来照旧交给 readPack 去报错）。环境变量（只给自查用）照旧原样用。
// 用户这一版在设置里亲手选的包（settings.cjs 的 choosePack 同时记下 avatarPackPicked）照用，不换（原来选了重开还是自带的）。
function effectivePack(userData, env = process.env) {
  const where = configuredPack(userData, env);
  if (!where || where === BUILT_IN || env.CREATOR_AVATAR_PACK !== undefined) return where;
  try { if (JSON.parse(fs.readFileSync(path.join(userData, 'local.json'), 'utf8')).avatarPackPicked === where) return where; } catch {}
  try {
    const m = JSON.parse(fs.readFileSync(path.join(where, 'manifest.json'), 'utf8')), a = m && m.assign || {};
    const ch = m && m.characters && m.characters[a.viola || a.Viola];
    if (!ch || ch.name !== '小薇') return BUILT_IN;
  } catch {}
  return where;
}

module.exports = {readPack, inPack, packBytes, packAsset, configuredPack, effectivePack, configuredEffects, imageSize, imageHeader, NEEDED, BUILT_IN, MAX_PACK_IMAGE_BYTES};
