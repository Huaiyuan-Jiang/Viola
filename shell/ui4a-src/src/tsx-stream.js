// Pure TSX text helpers for UI4A: finds and rewrites import specifiers, turns a growing TSX prefix into code that compiles, picks the component to show and finds top-level declarations.

// Names follow Unicode identifier rules, so `<卡片 />` and `标题="好"` are names while `“`, `，` or `（` are not.
// A lone UTF-16 surrogate has no Unicode class, so both halves of a pair count as name characters.
const ID_START = /[\p{ID_Start}$_]/u;
const ID_PART = /[\p{ID_Continue}$\u200c\u200d]/u;
const isSurrogate = c => c >= '\ud800' && c <= '\udfff';
const isIdStart = c => !!c && (c < '\x80' ? /[A-Za-z_$]/.test(c) : isSurrogate(c) || ID_START.test(c));
const isIdPart = c => !!c && (c < '\x80' ? /[\w$]/.test(c) : isSurrogate(c) || ID_PART.test(c));
// JSX element and attribute names may also contain `-`, `:` and `.`.
const isNamePart = c => isIdPart(c) || c === '-' || c === ':' || c === '.';
const isSpace = c => /\s/.test(c);

// After these words an expression starts, so `<` opens JSX and `/` opens a regular expression.
const BEFORE_EXPRESSION = new Set(['return', 'typeof', 'instanceof', 'in', 'of', 'new', 'delete', 'void', 'throw',
  'case', 'do', 'else', 'yield', 'await']);
// A line that ends with one of these words continues on the next line.
const CONTINUES = new Set(['const', 'let', 'var', 'new', 'typeof', 'instanceof', 'in', 'of', 'extends', 'import', 'export',
  'default', 'function', 'class', 'async', 'await', 'yield', 'void', 'delete', 'throw', 'case', 'do', 'else', 'if', 'for',
  'while', 'switch', 'try', 'catch', 'finally', 'with', 'as', 'satisfies', 'type', 'interface', 'enum', 'declare',
  'abstract', 'implements', 'keyof', 'readonly', 'from']);
const STATEMENT_WORDS = new Set(['else', 'try', 'finally', 'do']);
const DECLARATIONS = new Set(['function', 'class', 'const', 'let', 'var']);

const isWord = (token, value) => token?.t === 'i' && token.v === value;
const isPunct = (token, value) => token?.t === 'p' && token.v === value;

function expressionAllowed(token) {
  if (!token) return true;
  if (token.t === 'p') return !')]}'.includes(token.v);
  if (token.t === 'i') return BEFORE_EXPRESSION.has(token.v);
  return false;
}

function valueLike(token) {
  if (!token) return false;
  if (token.t === 'p') return ')]}'.includes(token.v);
  if (token.t === 'i') return !CONTINUES.has(token.v);
  return true;
}

/**
 * Scans TSX or JavaScript once. Tolerates a source that stops anywhere and reports the open constructs at the end.
 * Frames: root and block (statement lists or braces), paren, bracket, tpl and tplExpr (template literals),
 * tag (an unfinished JSX opening tag), children (JSX content), close (an unfinished closing tag), jsxExpr (JSX braces).
 */
export function scan(src) {
  const n = src.length;
  const root = { kind: 'root', start: 0, stmt: true, boundaries: [0] };
  const stack = [root];
  const tokens = [];
  const specs = [];
  const decls = [];
  // Declarations whose statement has not ended yet, and finished `import … from '…'` clauses with the names they mention.
  let open = [];
  const imports = [];
  let importing = null;
  // Where the last `/` that could not close as a regular expression gave up; later slashes before it are division.
  let regexMiss = -1;
  let defaultAt = -1;
  let pendingSpec = null;
  let pendingDefault = -1;
  let typeState = 0;
  let typeOnly = false;
  let decl = null;
  let i = 0;
  const top = () => stack[stack.length - 1];
  const last = (k = 1) => tokens[tokens.length - k];

  const boundary = (frame, pos) => {
    if (frame.boundaries.at(-1) !== pos) frame.boundaries.push(pos);
    if (frame === root && open.length) {
      for (const d of open) if (d.start < pos) d.end = pos;
      open = open.filter(d => d.end === undefined);
    }
  };
  const declared = d => { decls.push(d); open.push(d); };

  const token = tok => {
    if (pendingSpec) {
      if (isPunct(tok, ')')) specs.push(pendingSpec);
      pendingSpec = null;
    }
    if (pendingDefault >= 0) {
      if (!isWord(tok, 'as')) defaultAt = pendingDefault;
      pendingDefault = -1;
    }
    if (importing) {
      // Names in `import a, { b as c } from 'x'`. Inside the braces `from` is a name too.
      if (tok.t === 'i' && !importing.from) {
        if (tok.v === 'from' && !importing.brace) importing.from = true;
        else importing.names.push(tok.v);
      } else if (tok.t === 's' && importing.from) {
        imports.push({ names: importing.names, end: tok.e });
        importing = null;
      } else if (tok.t === 'p' && !importing.from && '{},*'.includes(tok.v)) {
        if (tok.v === '{') importing.brace = true;
        if (tok.v === '}') importing.brace = false;
      } else importing = null;
    }
    if (typeState === 1) typeState = isWord(tok, 'type') ? 2 : 0;
    else if (typeState === 2) {
      if (isPunct(tok, '{') || isPunct(tok, '*') || (tok.t === 'i' && tok.v !== 'from')) typeOnly = true;
      typeState = 0;
    }
    if (decl) {
      if (decl.kind === 'function' && isPunct(tok, '*')) {
        // generator
      } else if (!decl.name && tok.t === 'i') {
        decl.name = tok.v;
        decl.nameEnd = tok.e;
        if (decl.kind === 'function' || decl.kind === 'class') { declared(decl); decl = null; }
      } else if (decl.name) {
        decl.simple = isPunct(tok, '=') || isPunct(tok, ':');
        declared(decl);
        decl = null;
      } else decl = null;
    }
    tokens.push(tok);
    if (tokens.length > 8) tokens.shift();
  };

  const word = (value, s, e) => {
    const prev = last();
    const frame = top();
    if (value === 'function' || value === 'class') frame.fnPending = true;
    const statement = frame === root && prev?.v !== '.' && (value === 'import' || value === 'export');
    if (frame === root && prev?.v !== '.') {
      if (value === 'default' && isWord(prev, 'export')) defaultAt = prev.s;
      if (DECLARATIONS.has(value) && !decl) {
        const prev2 = last(2);
        const exported = isWord(prev, 'export') || (isWord(prev, 'default') && isWord(prev2, 'export'))
          || (isWord(prev, 'async') && (isWord(prev2, 'export') || isWord(prev2, 'default')));
        const atStart = !prev || isPunct(prev, ';') || isPunct(prev, '}') || exported || isWord(prev, 'async')
          || isWord(prev, 'declare') || valueLike(prev);
        if (atStart) {
          token({ t: 'i', v: value, s, e });
          decl = { kind: value, start: s, kwStart: s, kwEnd: e, exported };
          return;
        }
      }
    }
    token({ t: 'i', v: value, s, e });
    // These look at the next token, so they start after this one is recorded.
    if (frame.exportAt !== undefined && value === 'default') pendingDefault = frame.exportAt;
    if (statement) { typeState = 1; typeOnly = false; }
    if (statement && value === 'import') importing = { names: [], from: false, brace: false };
  };

  const string = (s, e) => {
    const value = src.slice(s + 1, e - 1);
    const prev = last(), prev2 = last(2);
    const spec = { value, start: s, end: e };
    let pending = null;
    if (isWord(prev, 'from') && !typeOnly) specs.push({ ...spec, kind: 'static' });
    else if (isWord(prev, 'import') && prev2?.v !== '.') specs.push({ ...spec, kind: 'static' });
    else if (isPunct(prev, '(') && isWord(prev2, 'import') && last(3)?.v !== '.') pending = { ...spec, kind: 'dynamic' };
    else if (isPunct(prev, '(') && isWord(prev2, 'resolve') && isPunct(last(3), '.') && isWord(last(4), 'meta')
      && isPunct(last(5), '.') && isWord(last(6), 'import')) pending = { ...spec, kind: 'resolve' };
    token({ t: 's', v: value, s, e });
    // A dynamic import counts only when the literal is the whole argument.
    pendingSpec = pending;
  };

  const openTag = start => {
    stack.push({ kind: 'tag', start, name: '', nameDone: false, safeEnd: -1 });
    return start + 1;
  };
  const openFragment = start => {
    stack.push({ kind: 'children', start: start + 2, tagStart: start, name: '', childEnd: start + 2 });
    return start + 2;
  };
  const elementDone = pos => {
    const frame = top();
    if (frame.kind === 'children') frame.childEnd = pos;
    else if (frame.kind === 'tag') frame.safeEnd = pos;
    else token({ t: 'x', v: '', s: pos, e: pos });
    return pos;
  };

  const jsxStart = start => {
    const next = src[start + 1];
    if (next === undefined) return openTag(start);
    if (next === '>') return openFragment(start);
    if (!isIdStart(next)) return -1;
    let j = start + 1;
    while (j < n && isNamePart(src[j])) j++;
    let k = j;
    while (k < n && isSpace(src[k])) k++;
    // `<T,>` and `<T extends X>` are generic parameters, not elements.
    if (src[k] === ',' || (src.startsWith('extends', k) && k > j && !isIdPart(src[k + 7] ?? ''))) return -1;
    return openTag(start);
  };

  const scanScript = frame => {
    const c = src[i];
    const kind = frame.kind;
    const lists = kind === 'root' || kind === 'block';
    if (isSpace(c)) {
      if (c === '\n' && lists && valueLike(last())) boundary(frame, i + 1);
      return i + 1;
    }
    if (c === '/' && src[i + 1] === '/') {
      const j = src.indexOf('\n', i);
      return j < 0 ? n : j;
    }
    if (c === '/' && src[i + 1] === '*') {
      const j = src.indexOf('*/', i + 2);
      return j < 0 ? n : j + 2;
    }
    if (c === '"' || c === "'") {
      let j = i + 1;
      while (j < n && src[j] !== c && src[j] !== '\n') j += src[j] === '\\' ? 2 : 1;
      if (j >= n) return n;
      string(i, j + 1);
      return j + 1;
    }
    if (c === '`') {
      stack.push({ kind: 'tpl', start: i });
      return i + 1;
    }
    if (/[0-9]/.test(c) || (c === '.' && /[0-9]/.test(src[i + 1] ?? ''))) {
      let j = i + 1;
      while (j < n && /[\w.]/.test(src[j])) j++;
      token({ t: 'n', v: src.slice(i, j), s: i, e: j });
      return j;
    }
    if (isIdStart(c)) {
      let j = i + 1;
      while (j < n && isIdPart(src[j])) j++;
      word(src.slice(i, j), i, j);
      return j;
    }
    if (c === '/' && i > regexMiss && expressionAllowed(last())) {
      let j = i + 1, inClass = false;
      while (j < n && src[j] !== '\n') {
        const ch = src[j];
        if (ch === '\\') { j += 2; continue; }
        if (inClass) { if (ch === ']') inClass = false; }
        else if (ch === '[') inClass = true;
        else if (ch === '/') break;
        j++;
      }
      if (j >= n) return n;
      if (src[j] === '/') {
        j++;
        while (j < n && isIdPart(src[j])) j++;
        token({ t: 'r', v: '', s: i, e: j });
        return j;
      }
      // No closing slash on this line. Trying again from every later slash on the line would make a long line quadratic.
      regexMiss = j;
    }
    if (c === '{') {
      const prev = last(), prev2 = last(2);
      const arrow = isPunct(prev, '>') && isPunct(prev2, '=') && prev2.e === prev.s;
      const stmt = !!frame.fnPending || !prev || (prev.t === 'p' && ';{})'.includes(prev.v)) || arrow
        || (prev.t === 'i' && STATEMENT_WORDS.has(prev.v));
      frame.fnPending = false;
      const block = { kind: 'block', start: i, stmt, boundaries: [i + 1] };
      if (frame === root && isWord(prev, 'export')) block.exportAt = prev.s;
      token({ t: 'p', v: '{', s: i, e: i + 1 });
      stack.push(block);
      return i + 1;
    }
    if (c === '}') {
      token({ t: 'p', v: '}', s: i, e: i + 1 });
      if (kind === 'block' || kind === 'tplExpr' || kind === 'jsxExpr') {
        stack.pop();
        const below = top();
        if (kind === 'block' && (below.kind === 'root' || below.kind === 'block')) boundary(below, i + 1);
        if (kind === 'jsxExpr') {
          if (below.kind === 'children') below.childEnd = i + 1;
          else if (below.kind === 'tag') below.safeEnd = i + 1;
        }
      }
      return i + 1;
    }
    if (c === '(' || c === '[') {
      token({ t: 'p', v: c, s: i, e: i + 1 });
      stack.push({ kind: c === '(' ? 'paren' : 'bracket', start: i });
      return i + 1;
    }
    if (c === ')' || c === ']') {
      token({ t: 'p', v: c, s: i, e: i + 1 });
      if (kind === (c === ')' ? 'paren' : 'bracket')) stack.pop();
      return i + 1;
    }
    if (c === ';') {
      token({ t: 'p', v: ';', s: i, e: i + 1 });
      if (frame === root) typeOnly = false;
      if (lists) boundary(frame, i + 1);
      return i + 1;
    }
    if (c === '<' && expressionAllowed(last())) {
      const next = jsxStart(i);
      if (next >= 0) return next;
    }
    token({ t: 'p', v: c, s: i, e: i + 1 });
    return i + 1;
  };

  const scanTemplate = frame => {
    let j = i;
    while (j < n) {
      const c = src[j];
      if (c === '\\') { j += 2; continue; }
      if (c === '`') {
        stack.pop();
        token({ t: 't', v: '', s: frame.start, e: j + 1 });
        return j + 1;
      }
      if (c === '$' && src[j + 1] === '{') {
        stack.push({ kind: 'tplExpr', start: j });
        return j + 2;
      }
      j++;
    }
    return n;
  };

  // Every branch moves past at least one character, except the one that only marks the name as finished.
  const scanTag = frame => {
    if (!frame.nameDone) {
      let j = i;
      while (j < n && isNamePart(src[j])) j++;
      frame.name += src.slice(i, j);
      if (j >= n) return n;
      frame.nameDone = true;
      frame.safeEnd = j;
      return j;
    }
    const c = src[i];
    if (isSpace(c)) return i + 1;
    if (c === '/') {
      if (src[i + 1] === '>') {
        stack.pop();
        return elementDone(i + 2);
      }
      // Comments may stand between attributes, for example `<input // 输入框` with the next attribute on the next line.
      if (src[i + 1] === '/') {
        const j = src.indexOf('\n', i);
        return j < 0 ? n : j + 1;
      }
      if (src[i + 1] === '*') {
        const j = src.indexOf('*/', i + 2);
        return j < 0 ? n : j + 2;
      }
      return i + 1;
    }
    if (c === '>') {
      stack.pop();
      stack.push({ kind: 'children', start: i + 1, tagStart: frame.start, name: frame.name, childEnd: i + 1 });
      return i + 1;
    }
    if (c === '{') {
      token({ t: 'p', v: '{', s: i, e: i + 1 });
      stack.push({ kind: 'jsxExpr', start: i, inChildren: false });
      return i + 1;
    }
    if (isIdStart(c)) {
      let j = i + 1;
      while (j < n && isNamePart(src[j])) j++;
      let k = j;
      while (k < n && isSpace(src[k])) k++;
      if (k >= n) return n;
      if (src[k] !== '=') {
        frame.safeEnd = j;
        return k;
      }
      k++;
      while (k < n && isSpace(src[k])) k++;
      if (k >= n) return n;
      const q = src[k];
      if (q === '"' || q === "'") {
        const end = src.indexOf(q, k + 1);
        if (end < 0) {
          frame.inString = q;
          return n;
        }
        frame.safeEnd = end + 1;
        return end + 1;
      }
      if (q === '{') {
        token({ t: 'p', v: '{', s: k, e: k + 1 });
        stack.push({ kind: 'jsxExpr', start: k, inChildren: false });
        return k + 1;
      }
      if (q === '<') {
        const next = jsxStart(k);
        return next >= 0 ? next : k + 1;
      }
      return k;
    }
    return i + 1;
  };

  const scanChildren = () => {
    const c = src[i];
    if (c === '{') {
      token({ t: 'p', v: '{', s: i, e: i + 1 });
      stack.push({ kind: 'jsxExpr', start: i, inChildren: true });
      return i + 1;
    }
    if (c === '<') {
      const next = src[i + 1];
      if (next === '/') {
        stack.push({ kind: 'close', start: i });
        return i + 2;
      }
      if (next === '>') return openFragment(i);
      return openTag(i);
    }
    let j = i + 1;
    while (j < n && src[j] !== '{' && src[j] !== '<') j++;
    return j;
  };

  let stall = 0;
  while (i < n) {
    const at = i;
    const frame = top();
    if (frame.kind === 'tpl') i = scanTemplate(frame);
    else if (frame.kind === 'tag') i = scanTag(frame);
    else if (frame.kind === 'children') i = scanChildren();
    else if (frame.kind === 'close') {
      const j = src.indexOf('>', i);
      if (j < 0) break;
      stack.pop();
      if (top().kind === 'children') stack.pop();
      i = elementDone(j + 1);
    } else i = scanScript(frame);
    // Only the end of a tag name stands still, once. Should a step ever stand still twice, step over one character, so
    // that no source, however broken, can hold the scan in place.
    if (i > at) stall = 0;
    else if (++stall > 1) {
      i = at + 1;
      stall = 0;
    }
  }
  if (decl?.name) decls.push(decl);
  return { stack, specs, decls, imports, defaultAt, lastToken: last(), tail: tokens.slice() };
}

/** Module names used by static imports, re-exports, literal dynamic imports and import.meta.resolve. Type-only imports are skipped. */
export function moduleSpecifiers(src) {
  return [...new Set(scan(src).specs.map(spec => spec.value))];
}

/** Replaces module names that appear in `imports` and leaves every other character as it was. */
export function rewriteSpecifiers(src, imports) {
  let out = '', at = 0;
  for (const spec of scan(src).specs) {
    if (!Object.hasOwn(imports, spec.value)) continue;
    out += src.slice(at, spec.start) + JSON.stringify(imports[spec.value]);
    at = spec.end;
  }
  return out + src.slice(at);
}

function closer(frame) {
  switch (frame.kind) {
    case 'block': case 'tplExpr': case 'jsxExpr': return '}';
    case 'paren': return ')';
    case 'bracket': return ']';
    case 'tpl': return '`';
    case 'children': return '</' + frame.name + '>';
    default: return '';
  }
}

const isJsx = frame => frame.kind === 'tag' || frame.kind === 'children' || frame.kind === 'close';
const isList = frame => frame.kind === 'root' || (frame.kind === 'block' && frame.stmt);

function partialEntity(src, from) {
  const amp = src.lastIndexOf('&');
  return amp >= from && /^&[#\w]*$/.test(src.slice(amp)) ? amp : src.length;
}

/**
 * Cut points for a growing prefix, best first. Script is rolled back to the last finished statement; JSX keeps its
 * finished children and text, drops an unfinished tag or `{expression`, and closes every open element.
 */
function cuts(src, analysis) {
  const { stack } = analysis;
  const out = [];
  const seen = new Set();
  const add = (cut, depth, extra = '') => {
    let code = src.slice(0, cut) + extra;
    for (let d = depth - 1; d >= 0; d--) code += closer(stack[d]);
    if (!seen.has(code)) {
      seen.add(code);
      out.push({ code, cut });
    }
  };
  const listCuts = (frame, depth) => {
    for (const pos of frame.boundaries.slice(-3).reverse()) add(pos, depth);
  };
  // jsxFrom[d]: a frame at d or deeper is JSX. waitsFrom[d]: every frame from d on only waits for its closer.
  // Worked out once from the top, so a deep stack stays linear.
  const jsxFrom = Array(stack.length + 1).fill(false);
  const waitsFrom = Array(stack.length + 1).fill(true);
  for (let d = stack.length - 1; d >= 0; d--) {
    const f = stack[d];
    jsxFrom[d] = jsxFrom[d + 1] || isJsx(f);
    waitsFrom[d] = waitsFrom[d + 1] && (isList(f) || f.kind === 'paren' || f.kind === 'bracket' || f.kind === 'jsxExpr');
  }
  const jsxAbove = d => jsxFrom[d + 1];
  const end = analysis.lastToken;
  const finished = !!end && !src.slice(end.e).trim();
  // The text so far ends with a finished element, maybe inside closed parentheses: `<p></p>` or `(\n  <ul>…</ul>\n)`.
  let k = analysis.tail.length - 1;
  while (k > 0 && isPunct(analysis.tail[k], ')')) k--;
  const elementEnd = finished && analysis.tail[k]?.t === 'x';
  // `items.map(x => <Row />` can be closed as it stands: the open brackets only wait for their closers.
  const afterElement = d => elementEnd && waitsFrom[d];

  let stop = -1, list = 0;
  for (let d = 0; d < stack.length; d++) {
    const frame = stack[d];
    if (isList(frame)) { list = d; continue; }
    if (frame.kind === 'tag' || frame.kind === 'close') { stop = d; break; }
    if (frame.kind === 'children' || jsxAbove(d) || afterElement(d)) continue;
    stop = frame.kind === 'jsxExpr' ? d : list;
    break;
  }
  const topFrame = stack.at(-1);
  if (stop < 0 && topFrame.kind === 'children') add(partialEntity(src, topFrame.childEnd), stack.length);
  else if (stop < 0) {
    // A statement that ends in a finished element, such as `return <div></div>` or `return (<ul>…</ul>)`, is kept as written.
    if (elementEnd) add(src.length, stack.length);
    listCuts(stack[list], list + 1);
  }
  else {
    const frame = stack[stop];
    if (isList(frame)) listCuts(frame, stop + 1);
    else if (frame.kind === 'tag') {
      if (frame.inString && stop === stack.length - 1) add(src.length, stop, frame.inString + ' />');
      if (frame.nameDone && frame.name && frame.safeEnd > 0) add(frame.safeEnd, stop, ' />');
      add(frame.start, stop);
    } else add(frame.start, stop);
  }
  for (let d = (stop < 0 ? stack.length : stop) - 1; d >= 0 && out.length < 10; d--) {
    const frame = stack[d];
    if (frame.kind === 'children') {
      add(frame.childEnd, d + 1);
      add(frame.tagStart, d);
    } else if (frame.kind === 'jsxExpr') add(frame.start, d);
    else if (isList(frame)) listCuts(frame, d + 1);
  }
  return out;
}

const componentName = d => d.name && /^[A-Z]/.test(d.name)
  && (d.kind === 'function' || (/[a-z]/.test(d.name) && (d.kind !== 'class') && d.simple !== false));

/** Adds `export default` for the last finished top-level component when the code has none. Returns null when there is no component yet. */
function withEntry(code, analysis, cut) {
  if (analysis.defaultAt >= 0 && analysis.defaultAt < cut) return code;
  const found = analysis.decls.filter(d => componentName(d) && d.nameEnd <= cut && d.kind !== 'class');
  if (!found.length) return null;
  const finished = found.filter(d => d.end !== undefined && d.end <= cut);
  return code + '\nexport default ' + (finished.length ? finished : found).at(-1).name + ';\n';
}

const REACT_HOOKS = ['useState', 'useEffect', 'useLayoutEffect', 'useInsertionEffect', 'useMemo', 'useCallback', 'useRef',
  'useReducer', 'useContext', 'useId', 'useTransition', 'useDeferredValue', 'useSyncExternalStore', 'useImperativeHandle',
  'useOptimistic', 'useActionState'];

/**
 * Imports React hooks that the code calls without importing or declaring them, for example a bare `useState(0)`.
 * Names from `import … from '…'` statements that end before `cut` count as imported.
 */
function withHookImports(code, analysis, cut) {
  const bound = new Set(analysis.decls.map(d => d.name));
  for (const { names, end } of analysis.imports) if (end <= cut) for (const name of names) bound.add(name);
  const missing = REACT_HOOKS.filter(hook => !bound.has(hook) && new RegExp('(?<![\\w$.])' + hook + '\\s*\\(').test(code));
  return missing.length ? 'import { ' + missing.join(', ') + " } from 'react';\n" + code : code;
}

/** Code candidates for an unfinished source, best first. Each one ends with a default export. */
export function streamingCandidates(src) {
  const analysis = scan(src);
  const out = [];
  for (const { code, cut } of cuts(src, analysis)) {
    const entry = withEntry(code, analysis, cut);
    if (entry !== null) out.push(withHookImports(entry, analysis, cut));
  }
  return out;
}

/** A finished source, with a default export added when a top-level component can be found and missing hook imports added. */
export function finalSource(src) {
  const analysis = scan(src);
  return withHookImports(withEntry(src, analysis, src.length) ?? src, analysis, src.length);
}

/** Hook calls in a function's text, in order. Two versions with different lists cannot share React state. */
export function hookTokens(text) {
  return (String(text).match(/\buse(?:[A-Z0-9_$][\w$]*)?(?=\s*\()/g) || []).join(',');
}

/**
 * Lets compiled JavaScript register its top-level components and hooks with `globalThis.__ui4aFamilies`, so a new
 * version of a component keeps the React identity, and therefore the state, of the previous one.
 */
export function componentFamilies(js, token) {
  const { decls } = scan(js);
  const names = [], hooks = [], edits = [];
  for (const d of decls) {
    if (!d.name || d.kind === 'class' || (d.kind !== 'function' && !d.simple)) continue;
    if (/^use[A-Z0-9_$]/.test(d.name)) hooks.push(d.name);
    else if (/^[A-Z]/.test(d.name)) {
      names.push(d.name);
      if (d.kind === 'const') edits.push(d);
    }
  }
  if (!names.length) return js;
  let out = '', at = 0;
  for (const d of edits) {
    out += js.slice(at, d.kwStart) + 'let';
    at = d.kwEnd;
  }
  out += js.slice(at);
  return out + '\n;{const __ui4aFamily = globalThis.__ui4aFamilies?.module(' + JSON.stringify(token) + ', ['
    + hooks.join(', ') + ']);\nif (__ui4aFamily) {' + names.map(name => name + ' = __ui4aFamily(' + JSON.stringify(name) + ', ' + name + ');').join(' ') + '}}\n';
}
