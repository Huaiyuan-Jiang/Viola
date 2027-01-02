const fs = require('node:fs');
const path = require('node:path');
const { createHash } = require('node:crypto');
const { spawn } = require('node:child_process');
const { scrub } = require('./ui4a-contract.js');

const LIMIT = 2 * 1024 * 1024;
const SCHEME = { scheme: 'creator-ui4a', privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } };
const FRAME = 'creator-ui4a://runtime/frame.html';
const CSP = "default-src 'none'; script-src creator-ui4a: blob: 'wasm-unsafe-eval'; style-src creator-ui4a: 'unsafe-inline'; font-src creator-ui4a: data:; img-src creator-ui4a: creator-media: data: blob:; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-src 'none'; frame-ancestors 'self' file:;";
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.woff2': 'font/woff2' };
const STATE = '.ui4a-state.json';
const AUDIT = '.ui4a-audit.jsonl';
const CANVAS = '.ui4a.tsx';
const UNSAVED = 'ui4a-unsaved.json';   // 退出时没写进项目的改动先记在软件自己的文件夹里，下次打开那个项目时补写
const CLOSE_WAIT = 10_000;   // 退出时最多等这么久
const KEEP_UNSAVED = 90 * 24 * 60 * 60 * 1000;   // 记下的一直没补上，放这么久就自己收掉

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
    return { source, stat, revision: digest(buffer.subarray(0, size)) };
  } finally { fs.closeSync(fd); }
}

const digest = data => createHash('sha256').update(data).digest('hex');

// 文件没找着时先看项目文件夹在不在：盘没接上、文件夹挪走了不能当成「项目里原来没有」
function here(project) {
  try { return fs.lstatSync(project).isDirectory(); }
  catch { return false; }
}

const children = new Set();
function writeBound(project, op, rel, source) {
  checkedPath(project, rel, true);
  return new Promise((resolve, reject) => {
    const child = spawn(require('./python-bin.cjs').resolvePython(), [
      '-I', '-B', path.join(__dirname, 'ui4a_files.py'), op, path.resolve(project), rel,
    ], { stdio: ['pipe', 'ignore', 'pipe'], windowsHide: true, timeout: 10_000 });
    children.add(child);
    let stderr = '', failed = false;
    child.once('error', () => { failed = true; });
    child.stdin.once('error', () => { failed = true; });
    child.stderr.setEncoding('utf8');
    child.stderr.on('data', chunk => { if (stderr.length < 65536) stderr += chunk; });
    child.once('close', code => {
      children.delete(child);
      if (!failed && code === 0) return resolve(true);
      let detail;
      try { detail = JSON.parse(stderr); } catch {}
      reject(Error(typeof detail === 'string' ? detail : '文件写不进去，再试一次。'));
    });
    child.stdin.end(Buffer.from(source));
  });
}

function checkText(source) {
  if (typeof source !== 'string' || Buffer.byteLength(source) > LIMIT) throw Error('只能保存不超过 2 MB 的文本。');
}

function atomicWrite(project, rel, source) {
  checkText(source);
  return writeBound(project, 'write', rel, source);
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

function slot({ scope, key }) {
  if (typeof scope !== 'string' || !scope || scope.length > 1200 || typeof key !== 'string' || !key || key.length > 256) throw Error('保存位置无效。');
  return JSON.stringify([scope, key]);
}

// 盘上存着的值：控件对它那份值的 JSON 文本
function states(project) {
  let data = {};
  try {
    data = JSON.parse(read(project, STATE).source);
    if (!data || Array.isArray(data) || typeof data !== 'object') throw Error('已保存的状态格式有误。');
  } catch (error) { if (error.code !== 'ENOENT' || !here(project)) throw error; }
  return new Map(Object.entries(data).map(([name, value]) => [name, JSON.stringify(value)]));
}

function audit(project, entry) {
  const raw = JSON.stringify(entry);
  if (!entry || typeof entry !== 'object' || Array.isArray(entry) || Buffer.byteLength(raw) > LIMIT) throw Error('操作记录无效。');
  const clean = scrub(JSON.parse(raw), true);
  const line = JSON.stringify({ ...clean, at: new Date().toISOString() }) + '\n';
  const size = Buffer.byteLength(line);
  if (size > LIMIT) throw Error('操作记录超过 2 MB。');
  return writeBound(project, 'audit', AUDIT, line);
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

function register({ onProject, protocol, showing, distDir = path.join(__dirname, 'ui4a-dist'), sendEvent, userData, notice }) {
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
    mend(folder);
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
  // 一个项目的读写排成一队，一次只做一件。是不是眼前的项目只在发起时核对：轮到时照发起时那个项目写，切走了、窗口要关了也写完。
  // values 是还没进盘的控件值，同一个控件只留最后一个；files 是还没写完的文件；left 是上次退出时记下、还没补上的文件和不能补的。
  // 每一份都带着 was，就是它头一次要写时盘上的样子：没有 was 是还没试过，undefined 是原来没有，null 是读不出来、说不清。
  const lanes = new Map();
  let closing = false, stopped = false, unsaved, written;
  function verify(folder, options, event) {
    if (!folder || folder !== showing() || options?.folder !== folder || event?.sender?.isDestroyed?.() ||
        (event?.senderFrame && event.senderFrame !== event.sender.mainFrame)) {
      throw Error('项目已经换了，请回到原项目再试。');
    }
  }
  function lane(folder) {
    if (!lanes.has(folder)) {
      const line = { last: null, waiting: false, values: new Map(), files: new Set(), left: [], seen: null, writing: null };
      const { state = [], files = [] } = Object.hasOwn(notes(), folder) ? notes()[folder] : {};
      for (const { name, ...item } of state) {
        if (item.stuck) line.left.push({ name, ...item });
        else line.values.set(name, { ...item, was: item.was, resolve() {}, reject() {} });
      }
      for (const item of files) line.left.push({ ...item, was: item.was });
      lanes.set(folder, line);
    }
    return lanes.get(folder);
  }
  function enqueue(folder, job) {
    const line = lane(folder);
    const run = () => { if (stopped) throw Error('文件写不进去，再试一次。'); return job(); };
    const result = line.last ? line.last.then(run, run) : run();
    if (result && typeof result.then === 'function') {
      line.last = result;
      const done = () => { if (line.last === result) { line.last = null; tell(folder); } };
      result.then(done, done);
    }
    return result;
  }
  const look = folder => { lane(folder).seen = states(folder); return lane(folder).seen; };
  // 试过一次没写成、或者记下来过的，盘上又不是当时那样了：盘上的更新，不能再写。mine 是记的时候前面还有一次正在写的，写成了也算没变过（null 是正在把它去掉）
  const outdated = (item, now) => 'was' in item && now !== item.was && (item.mine === undefined || (now ?? null) !== item.mine);
  // 用户又改了同一个控件、同一个文件，上次没补上的那一份就不用留了
  const forget = (line, key) => { line.left = line.left.filter(item => (item.name ?? item.path) !== key); };
  function keep(folder, options) {
    const name = slot(options), line = lane(folder);
    const text = JSON.stringify(options.value);   // 没有值就是把这一项去掉
    if (text && Buffer.byteLength(text) > LIMIT) throw Error('只能保存不超过 2 MB 的文本。');
    line.values.get(name)?.resolve(true);   // 被同一个控件后来的值换掉，不用再等
    return new Promise((resolve, reject) => {
      line.values.set(name, { text, resolve, reject });
      forget(line, name);
      settle(folder);
      flush(folder);
    });
  }
  // 已经排着一次就不再排，轮到时把攒下的一起写。没写进去的留在 values 里，下次保存或退出时再写。
  function flush(folder) {
    const line = lane(folder);
    if (line.waiting) return;
    line.waiting = true;
    const replies = [];   // 这一件从队里去掉以后再回话，听到「存好了」马上来读的不用再排
    const result = enqueue(folder, async () => {
      line.waiting = false;
      const batch = [...line.values], writing = new Map();
      const drop = (name, item) => { if (line.values.get(name) === item) line.values.delete(name); };
      const stick = (name, { text, at = Date.now() }) => line.left.push({ name, text, was: null, at, stuck: true });
      try {
        const all = new Map(look(folder));
        const bytes = (name, text) => text === undefined ? 0 : Buffer.byteLength(JSON.stringify(name) + ':' + text) + 1;
        let size = 1;
        for (const [name, text] of all) size += bytes(name, text);
        for (const [name, item] of batch) {
          const now = all.get(name);
          if (outdated(item, now)) {
            drop(name, item);
            if (now !== item.text) stick(name, item);
            replies.push(() => item.resolve(true));
            continue;
          }
          const next = size - bytes(name, now) + bytes(name, item.text);
          if (next > LIMIT) {   // 放不下的只退这一个，别的控件照写
            drop(name, item);
            if (item.at) stick(name, item);
            replies.push(() => item.reject(Error('只能保存不超过 2 MB 的文本。')));
            continue;
          }
          size = next;
          item.was = now;
          writing.set(name, item.text);
          if (item.text === undefined) all.delete(name);
          else all.set(name, item.text);
        }
        if (writing.size) {
          line.writing = writing;
          await atomicWrite(folder, STATE, '{' + [...all].map(([name, text]) => JSON.stringify(name) + ':' + text).join(',') + '}');
          line.seen = all;
        }
        for (const [name, item] of batch) { drop(name, item); replies.push(() => item.resolve(true)); }
      } catch (error) {
        for (const [name, item] of batch) {
          if (!('was' in item)) item.was = line.seen ? line.seen.get(name) : null;
          replies.push(() => item.reject(error));
        }
      }
      line.writing = null;
      settle(folder);
    });
    const reply = () => { for (const each of replies) each(); };
    result.then(reply, reply);
  }
  function writeFile(folder, rel, content) {
    checkText(content);
    const line = lane(folder), ahead = [...line.files].filter(item => item.path === rel).pop();
    const item = { path: rel, content, was: revision(folder, rel), mine: ahead && digest(ahead.content) };
    line.files.add(item);
    forget(line, rel);
    settle(folder);
    const done = saved => {
      if (saved) for (const old of line.files) { if (old.path === rel) line.files.delete(old); if (old === item) break; }
      else if (!closing) line.files.delete(item);   // 收尾时没写成的留着记下来：窗口收起来了，报错没人看得到
      settle(folder);
    };
    let result;
    try {
      result = enqueue(folder, () => atomicWrite(folder, rel, content));
    } catch (error) { done(); throw error; }
    result.then(done, () => done(false));
    return result;
  }
  const revision = (folder, rel) => {
    try { return read(folder, rel).revision; }
    catch (error) { return error.code === 'ENOENT' && here(folder) ? undefined : null; }
  };
  function notes() {
    if (unsaved) return unsaved;
    unsaved = {};
    if (!userData) return unsaved;
    try {
      written = fs.readFileSync(path.join(userData, UNSAVED), 'utf8');
      const fresh = item => Date.now() - item.at < KEEP_UNSAVED;
      for (const [folder, { state, files }] of Object.entries(JSON.parse(written))) unsaved[folder] = { state: state.filter(fresh), files: files.filter(fresh) };
      for (const folder of Object.keys(unsaved)) if (!unsaved[folder].state.length && !unsaved[folder].files.length) delete unsaved[folder];
      writeNotes();
    } catch (error) { if (error.code !== 'ENOENT') console.error('没存上的画布改动读不出来：', error.code || error.name); }
    return unsaved;
  }
  function writeNotes() {
    const text = JSON.stringify(unsaved);
    if (!userData || text === (written ?? '{}')) return;
    try {
      const file = path.join(userData, UNSAVED);
      if (text === '{}') fs.rmSync(file, { force: true });
      else {
        fs.mkdirSync(userData, { recursive: true });
        fs.writeFileSync(file + '.tmp', text);
        fs.renameSync(file + '.tmp', file);
      }
      written = text;
    } catch (error) { console.error('没存上的画布改动记不下来：', error.code || error.name); }
  }
  // 把这个项目还没进盘的记下来，进了盘的从记的里头去掉。平时只管上次留下的；开始收尾以后每一份都记，随时被关掉也不丢
  function settle(folder) {
    if (!closing && !Object.hasOwn(notes(), folder) && !lane(folder).left.length) return;
    const line = lane(folder), state = [], files = [];
    let disk;
    const before = name => {
      if (disk === undefined) { try { disk = states(folder); } catch { disk = line.seen; } }
      return disk && disk.get(name);
    };
    for (const [name, item] of line.values) {
      if (!closing && !item.at) continue;
      item.at ??= Date.now();
      const { was, mine } = 'was' in item ? item : { was: before(name), mine: line.writing?.has(name) ? line.writing.get(name) ?? null : undefined };
      if (was !== null) Object.assign(item, { was, mine });   // 头一次记的就定下来，后面再收一次时盘上可能已经是别人改过的
      state.push({ name, text: item.text, was, mine, at: item.at });
    }
    if (closing) for (const item of line.files) files.push(Object.assign(item, { at: item.at ?? Date.now() }));
    for (const item of line.left) (item.name ? state : files).push(item);
    if (state.length || files.length) notes()[folder] = { state, files };
    else delete notes()[folder];
    writeNotes();
  }
  // 上次退出时没写进去的，这个项目再打开时补写
  function mend(folder) {
    if (stopped) return;
    const line = lane(folder);
    if (line.values.size) flush(folder);
    for (const item of line.left) {
      if (item.stuck) continue;
      enqueue(folder, async () => {
        if (!line.left.includes(item)) return;
        const now = revision(folder, item.path);
        if (now === null) return;   // 这会儿读不到，留着下次再看
        if (now !== digest(item.content)) {
          if (outdated(item, now)) { item.stuck = true; return settle(folder); }
          await atomicWrite(folder, item.path, item.content);
        }
        line.left = line.left.filter(other => other !== item);
        settle(folder);
      }).catch(() => {});
    }
    if (!line.last) tell(folder);
  }
  // 不能补的跟用户说一声，只说一次。说过的再留一阵，用户又改了同一处或者放久了就去掉
  function tell(folder) {
    const fresh = lane(folder).left.filter(item => item.stuck && !item.told);
    if (closing || !notice || !fresh.length) return;
    const where = ({ path: rel, name }) => {
      const scope = rel ? '' : JSON.parse(name)[0];
      return rel ? path.basename(rel) : scope.startsWith('canvas:') ? path.basename(scope.slice(7), CANVAS) : '对话里的卡片';
    };
    for (const item of fresh) item.told = true;
    settle(folder);
    notice(`${[...new Set(fresh.map(where))].slice(0, 3).map(name => `「${name}」`).join('')}有 ${fresh.length} 处改动没存上。项目里现在的内容可能比这些改动新，所以没有覆盖，需要的话再改一遍。`);
  }
  async function idle() {
    for (;;) {
      const busy = [...lanes.values()].map(line => line.last).filter(Boolean);
      if (!busy.length) return;
      await Promise.allSettled(busy);
    }
  }
  const within = (job, ms) => {
    let timer;
    return Promise.race([job, new Promise(resolve => { timer = setTimeout(resolve, ms); })]).finally(() => clearTimeout(timer));
  };
  async function finish() {
    if (!stopped) {
      for (const folder of lanes.keys()) mend(folder);
      await within(idle(), CLOSE_WAIT);
    }
    if (stopped || [...lanes.values()].some(line => line.last)) {
      stopped = true;
      for (const child of children) child.kill();
      await within(idle(), 1000);   // 停掉的那次收了尾再记，免得它最后又写了一下
    }
    let count = 0;
    for (const [folder, { values, files }] of lanes) { settle(folder); count += values.size + files.size; }
    if (count) console.error(`画布有 ${count} 处改动没写进项目，先记下了，下次打开那个项目时补写。`);
  }
  function perform(folder, op, options) {
    if (op === 'state-set') return keep(folder, options);
    if (op === 'write' || op === 'read') {
      if (parts(options.path).some(name => /^\.ui4a-/i.test(name))) throw Error('这是软件内部文件，不能改。');
      if (op === 'write') return writeFile(folder, options.path, options.content);
    }
    return enqueue(folder, () => {
      if (op === 'list') return entries(folder);
      if (op === 'audit') return audit(folder, options.entry);
      if (op === 'state-get') {
        const name = slot(options), mine = lane(folder).values.get(name);
        let all;
        try { all = look(folder); }
        catch (error) { if (error.code !== 'ENOENT') throw error; }
        const now = all?.get(name), text = mine && (!all || !outdated(mine, now)) ? mine.text : now;
        return text === undefined ? { found: false } : { found: true, value: JSON.parse(text) };
      }
      if (op === 'read') {
        try { return { source: read(folder, options.path).source }; }
        catch (error) { if (error.code === 'ENOENT') return { missing: true }; throw error; }
      }
      throw Error('软件出了问题，这一步没做成。');
    });
  }
  onProject((folder, op, options, event) => {
    verify(folder, options, event);
    if (!lanes.has(folder)) mend(folder);
    return perform(folder, op, options);
  });
  function guard(contents) {
    if (contents.isDestroyed() || guards.has(contents)) return;
    const isRuntime = frame => frame?.url?.split('#', 1)[0] === FRAME;
    const prevent = event => {
      if (!isRuntime(event.frame) && !isRuntime(event.initiator)) return;
      blockedNavigations++;
      event.preventDefault();
    };
    const release = () => {
      guards.delete(contents);
      contents.removeListener('will-frame-navigate', prevent);
      contents.removeListener('destroyed', release);
    };
    guards.set(contents, release);
    contents.on('will-frame-navigate', prevent);
    contents.once('destroyed', release);
  }
  return {
    watch, guard,
    get blockedNavigations() { return blockedNavigations; },
    // 退出时叫两次：开始收尾叫一次，关窗口前再叫一次，把收尾那几秒里改的也写完
    close() {
      if (!closing) {
        closing = true;
        for (const folder of lanes.keys()) settle(folder);   // 先记下再等：等的时候软件被关掉、电脑被关机也补得回来
        watch(null);
        for (const release of guards.values()) release();
        protocol.unhandle?.(SCHEME.scheme);   // 只许注销一次，再注销会报错，后面的收尾就不走了
      }
      return finish();
    },
  };
}

module.exports = { SCHEME, CSP, checkedPath, register, serve };
