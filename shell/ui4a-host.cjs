const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { spawnSync } = require('node:child_process');
const { scrub } = require('./ui4a-contract.js');

const LIMIT = 2 * 1024 * 1024;
const SCHEME = { scheme: 'creator-ui4a', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } };
const FRAME = 'creator-ui4a://runtime/frame.html';
const CSP = "default-src 'none'; script-src creator-ui4a: blob: 'wasm-unsafe-eval'; style-src creator-ui4a: 'unsafe-inline'; font-src creator-ui4a: data:; img-src creator-ui4a: creator-media: data: blob:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; frame-ancestors 'self' file:;";
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.woff2': 'font/woff2' };
const STATE = '.ui4a-state.json';
const AUDIT = '.ui4a-audit.jsonl';
const CANVAS = '.ui4a.tsx';

function parts(rel) {
  if (typeof rel !== 'string' || !rel || /[\\\x00-\x1f?#:<>|"*]/.test(rel)) throw Error('文件路径无效。');
  const names = rel.split('/');
  if (names.some(name => !name || /^[.]$|^[.]{2}$|[. ]$|^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)/i.test(name))) throw Error('文件路径无效。');
  return names;
}

function checkedPath(projectFolder, relPath, writing = false) {
  const names = parts(relPath);
  const given = path.resolve(projectFolder);
  // 项目上面的文件夹可以是目录联接、OneDrive 这类（用户把放项目的文件夹挪到了别的盘），先解开；项目文件夹本身和它里面的照旧逐层查
  let current = fs.realpathSync.native(path.dirname(given));
  const parents = [path.basename(given)].filter(Boolean);
  const chain = [...parents, '.artifacts', ...names];
  for (const [i, name] of chain.entries()) {
    current = path.join(current, name);
    let stat;
    try { stat = fs.lstatSync(current); }
    catch (error) {
      if (writing && i >= parents.length && error.code === 'ENOENT') return path.join(current, ...chain.slice(i + 1));
      throw error;
    }
    const same = path.relative(current, fs.realpathSync.native(current)) === '';
    if (stat.isSymbolicLink() || !same || !(i === chain.length - 1 ? stat.isFile() && stat.nlink === 1 : stat.isDirectory())) {
      throw Error('只能读写项目里的普通文件。');
    }
  }
  return current;
}

function read(project, rel) {
  const file = checkedPath(project, rel);
  const fd = fs.openSync(file, fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0));
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > LIMIT) throw Error('只能读取不超过 2 MB 的文本文件。');
    const current = fs.lstatSync(checkedPath(project, rel));
    if (stat.dev !== current.dev || stat.ino !== current.ino) throw Error('文件刚被换过，请重试。');
    const buffer = Buffer.allocUnsafe(LIMIT + 1);
    let size = 0;
    while (size < buffer.length) {
      const count = fs.readSync(fd, buffer, size, buffer.length - size, null);
      if (!count) break;
      size += count;
    }
    if (size > LIMIT) throw Error('文件超过 2 MB。');
    const source = new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, size));
    return { source, stat, revision: createHash('sha256').update(buffer.subarray(0, size)).digest('hex') };
  } finally { fs.closeSync(fd); }
}

function writeBound(project, op, rel, source) {
  checkedPath(project, rel, true);
  const child = spawnSync(process.env.CREATOR_PYTHON || 'python', [
    '-I', '-B', path.join(__dirname, 'ui4a_files.py'), op, path.resolve(project), rel,
  ], { input: Buffer.from(source), encoding: 'utf8', windowsHide: true, timeout: 10_000 });
  if (child.error || child.status !== 0) {
    let detail;
    try { detail = JSON.parse(child.stderr); } catch {}
    throw Error(typeof detail === 'string' ? detail : '文件写不进去，再试一次。');
  }
}

function atomicWrite(project, rel, source) {
  if (typeof source !== 'string' || Buffer.byteLength(source) > LIMIT) throw Error('只能保存不超过 2 MB 的文本。');
  writeBound(project, 'write', rel, source);
}

function list(project) {
  let directory;
  try { directory = path.dirname(checkedPath(project, 'canvases/.scan', true)); }
  catch { return []; }
  let entries;
  try { entries = fs.readdirSync(directory, { withFileTypes: true }); }
  catch (error) { if (error.code === 'ENOENT') return []; throw error; }
  return entries.filter(entry => entry.isFile() && entry.name.endsWith(CANVAS)).sort((a, b) => a.name.localeCompare(b.name)).flatMap(entry => {
    const rel = 'canvases/' + entry.name;
    try {
      const { source, stat, revision } = read(project, rel);
      return [{ path: rel, name: entry.name.slice(0, -CANVAS.length), source, mtime: stat.mtimeMs, revision }];
    } catch { return []; }
  });
}

function state(project, op, { scope, key, value }) {
  if (typeof scope !== 'string' || !scope || scope.length > 1200 || typeof key !== 'string' || !key || key.length > 256) throw Error('保存位置无效。');
  let data = {};
  try {
    data = JSON.parse(read(project, STATE).source);
    if (!data || Array.isArray(data) || typeof data !== 'object') throw Error('已保存的状态格式有误。');
  } catch (error) { if (error.code !== 'ENOENT') throw error; }
  const name = JSON.stringify([scope, key]);
  if (op === 'state-get') return Object.hasOwn(data, name) ? { found: true, value: data[name] } : { found: false };
  if (value === undefined) delete data[name];
  else data[name] = value;
  atomicWrite(project, STATE, JSON.stringify(data));
  return true;
}

function audit(project, entry) {
  const raw = JSON.stringify(entry);
  if (!entry || typeof entry !== 'object' || Array.isArray(entry) || Buffer.byteLength(raw) > LIMIT) throw Error('操作记录无效。');
  const clean = scrub(JSON.parse(raw), true);
  const line = JSON.stringify({ ...clean, at: new Date().toISOString() }) + '\n';
  const size = Buffer.byteLength(line);
  if (size > LIMIT) throw Error('操作记录超过 2 MB。');
  writeBound(project, 'audit', AUDIT, line);
  return true;
}

function serve(distDir, request) {
  try {
    // URL normalizes literal and percent-encoded dot segments before pathname is exposed.
    const raw = decodeURIComponent(request.url).replace(/^creator-ui4a:\/\/[^/]+/i, '');
    if (raw.split('/').some(part => part === '.' || part === '..') || raw.includes('\\')) return new Response(null, { status: 404 });
    const url = new URL(request.url);
    if (url.protocol !== SCHEME.scheme + ':' || url.host !== 'runtime' || url.username || url.password || url.search || !['GET', 'HEAD', undefined].includes(request.method)) return new Response(null, { status: 404 });
    const rel = parts(decodeURIComponent(url.pathname.slice(1)));
    if (!/^(?:frame\.html|runtime\.js|runtime\.css|katex\.css|fonts\/[\w-]+\.woff2)$/.test(rel.join('/'))) return new Response(null, { status: 404 });
    const root = fs.realpathSync.native(distDir);
    const file = path.join(root, ...rel);
    if (!fs.lstatSync(file).isFile() || path.relative(file, fs.realpathSync.native(file))) return new Response(null, { status: 404 });
    const headers = { 'Content-Type': MIME[path.extname(file)], 'Access-Control-Allow-Origin': '*', 'X-Content-Type-Options': 'nosniff' };
    if (rel[0] === 'frame.html') headers['Content-Security-Policy'] = CSP;
    return new Response(request.method === 'HEAD' ? null : fs.readFileSync(file), { headers });
  } catch { return new Response(null, { status: 404 }); }
}

function register({ onProject, protocol, showing, distDir = path.join(__dirname, 'ui4a-dist'), sendEvent }) {
  protocol.handle(SCHEME.scheme, request => serve(distDir, request));
  let projectWatcher, artifactWatcher, timer, current, fingerprint, dependencyGeneration = 0, blockedNavigations = 0;
  const guards = new Map();
  const stop = () => {
    projectWatcher?.close();
    artifactWatcher?.close();
    projectWatcher = artifactWatcher = null;
    clearTimeout(timer);
  };
  const entries = folder => list(folder).map(canvas => ({ ...canvas, revision: canvas.revision + ':' + dependencyGeneration }));
  function watch(folder) {
    if (folder === current) return;
    stop();
    current = folder;
    if (!folder) return;
    const scan = () => {
      if (current !== folder || showing() !== folder) return;
      const canvases = entries(folder);
      const next = JSON.stringify(canvases.map(({ path, revision, mtime }) => [path, revision, mtime]));
      if (next !== fingerprint) {
        fingerprint = next;
        sendEvent({ type: 'canvases', folder, canvases });
      }
    };
    fingerprint = null;
    const scheduleScan = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { try { scan(); } catch {} }, 80);
    };
    let artifactIdentity = null;
    const watchArtifacts = () => {
      let loc, identity = null;
      try {
        loc = path.dirname(checkedPath(folder, '.ui4a-watch', true));
        const stat = fs.lstatSync(loc, { bigint: true });
        if (stat.isDirectory()) identity = stat.dev + ':' + stat.ino;
      } catch {}
      if (identity === artifactIdentity && (identity === null || artifactWatcher)) return false;
      artifactIdentity = identity;
      artifactWatcher?.close();
      artifactWatcher = null;
      if (!identity) return true;
      try {
        artifactWatcher = fs.watch(loc, { recursive: true, persistent: false }, (_type, filename) => {
          if (filename && /(?:^|[/\\])\.ui4a-/i.test(filename)) return;
          if (!filename || (!filename.endsWith(CANVAS) && /\.(?:tsx?|jsx?|json)$/i.test(filename))) dependencyGeneration++;
          scheduleScan();
        });
        const watched = artifactWatcher;
        watched.on('error', () => { watched.close(); if (artifactWatcher === watched) artifactWatcher = null; });
      } catch {}
      return true;
    };
    try {
      projectWatcher = fs.watch(folder, { persistent: false }, (_type, filename) => {
        if (filename && filename.toLowerCase() !== '.artifacts') return;
        if (watchArtifacts()) {
          dependencyGeneration++;
          scheduleScan();
        }
      });
      const watched = projectWatcher;
      watched.on('error', () => watched.close());
    } catch {}
    watchArtifacts();
    scan();
  }
  onProject((folder, op, options, event) => {
    if (!folder || folder !== showing() || options?.folder !== folder || (event?.senderFrame && event.senderFrame !== event.sender.mainFrame)) {
      throw Error('项目已经换了，请回到原项目再试。');
    }
    if (op === 'list') return entries(folder);
    if (op === 'state-get' || op === 'state-set') return state(folder, op, options);
    if (op === 'audit') return audit(folder, options.entry);
    if (op === 'read' || op === 'write') {
      if (parts(options.path).some(name => /^\.ui4a-/i.test(name))) throw Error('这是软件内部文件，不能改。');
      if (op === 'write') { atomicWrite(folder, options.path, options.content); return true; }
      try { return { source: read(folder, options.path).source }; }
      catch (error) { if (error.code === 'ENOENT') return { missing: true }; throw error; }
    }
    throw Error('软件出了问题，这一步没做成。');
  });
  function guard(contents) {
    if (guards.has(contents)) return;
    const isRuntime = frame => frame?.url?.split('#', 1)[0] === FRAME;
    const prevent = event => {
      if (!isRuntime(event.frame) && !isRuntime(event.initiator)) return;
      blockedNavigations++;
      event.preventDefault();
    };
    guards.set(contents, prevent);
    contents.on('will-frame-navigate', prevent);
  }
  return {
    watch, guard,
    get blockedNavigations() { return blockedNavigations; },
    close() {
      watch(null);
      for (const [contents, prevent] of guards) if (!contents.isDestroyed()) contents.removeListener('will-frame-navigate', prevent);
      guards.clear();
      protocol.unhandle?.(SCHEME.scheme);
    },
  };
}

module.exports = { SCHEME, CSP, checkedPath, register, serve };
