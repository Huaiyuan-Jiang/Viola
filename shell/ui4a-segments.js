/* Adapted from Mind Lab Research macaron-artifacts, Apache-2.0. See ui4a-src/THIRD_PARTY_NOTICES.md. */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.Ui4aSegments = factory();
})(globalThis, function () {
  const OPEN = /(?<!`)(`{3,})ui4a\/tsx([^\n]*)(\n|$)/;
  const CODE_LINE = /^(import|export|const|function|type|interface|let|\/\/)\b/;
  const TRAILING_MARKUP = /\n?(?:<\/(?:antml:|｜DSML｜)?(?:parameter|invoke|tool_calls)>\s*)+$/;

  function closer(text, fence) {
    for (let index = text.indexOf(fence); index >= 0; index = text.indexOf(fence, index + 1)) {
      if (text[index - 1] === '`' || text[index + fence.length] === '`') continue;
      if (/^[^\S\n]*(?:\n|$)/.test(text.slice(index + fence.length))) return { index, length: fence.length };
    }
    const short = /(?:^|\n)[^\S\n]*(`{3,})[^\S\n]*(?:\n|$)/.exec(text);
    return short ? { index: short.index + short[0].indexOf('`'), length: short[1].length } : null;
  }

  function split(text, keepRaw) {
    const segments = [];
    let rest = text;
    let markdown = '';
    while (rest) {
      const open = OPEN.exec(rest);
      if (!open) { markdown += rest; break; }
      const trailing = open[2].trim();
      const bodyStart = open.index + open[0].length;
      if (trailing && !CODE_LINE.test(trailing) && !/^[\w-]+=/.test(trailing)) {
        markdown += rest.slice(0, bodyStart);
        rest = rest.slice(bodyStart);
        continue;
      }
      if (/^[^\S\n]*`{3,}ui4a\/tsx/.test(rest.slice(bodyStart))) {
        markdown += rest.slice(0, open.index);
        rest = rest.slice(bodyStart);
        continue;
      }
      markdown += rest.slice(0, open.index);
      if (keepRaw ? markdown : markdown.trim()) segments.push({ kind: 'markdown', text: markdown });
      markdown = '';
      const body = rest.slice(bodyStart);
      const close = closer(body, open[1]);
      const prefix = CODE_LINE.test(trailing) ? trailing + '\n' : '';
      const surface = { kind: 'ui4a', code: (prefix + (close ? body.slice(0, close.index) : body)).replace(TRAILING_MARKUP, ''), complete: Boolean(close) };
      const next = close ? body.slice(close.index + close.length).replace(/^[^\S\n]*\n?/, '') : '';
      if (keepRaw) surface.raw = rest.slice(open.index, rest.length - next.length);
      segments.push(surface);
      if (!close) return segments;
      rest = next;
    }
    if (keepRaw ? markdown : markdown.trim()) segments.push({ kind: 'markdown', text: markdown });
    return segments;
  }

  const parseSegments = text => split(text, false);
  const mapMarkdown = (text, format) => split(text, true).map(segment => segment.kind === 'ui4a' ? segment.raw : format(segment.text)).join('');
  return { parseSegments, mapMarkdown };
});
