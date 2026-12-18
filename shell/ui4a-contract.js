(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.Ui4aContract = factory();
})(globalThis, function () {
  const secretKey = /^(?:authorization|password|passwd|bearer|(?:access|refresh)[_-]?token|api[_-]?key|secret|token|cookie|credentials?)$/i;
  const tokenValue = /(?:s[k]-[A-Za-z0-9_-]{12,}|[Bb]earer\s+[A-Za-z0-9._-]{12,}|(?:gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{12,})/g;
  const marked = value => value?.visibility?.noAI === true || value?.noAI === true;
  function scrub(value, redact = false) {
    if (Array.isArray(value)) return value.map(item => marked(item) ? null : scrub(item, redact));
    if (typeof value === 'string') return redact ? value.replace(tokenValue, '[已脱敏]') : value;
    if (!value || typeof value !== 'object') return value;
    const visibility = value.visibility;
    const excluded = [
      ...(Array.isArray(value.noAI) ? value.noAI : []),
      ...(Array.isArray(visibility?.noAI) ? visibility.noAI : []),
      ...(marked(value) ? ['payload', 'state', 'label', 'visibility.modelVisible'] : []),
    ].filter(key => typeof key === 'string');
    function clean(child, parts) {
      if (!parts.length || !child || typeof child !== 'object') return;
      const [key, ...rest] = parts;
      if (!Object.hasOwn(child, key)) return;
      if (rest.length) clean(child[key], rest);
      else if (Array.isArray(child)) child[key] = null;
      else delete child[key];
    }
    const result = Object.create(null);
    for (const [key, child] of Object.entries(value)) {
      if (key === 'noAI' || (key !== 'visibility' && (excluded.includes(key) || marked(child)))) continue;
      result[key] = redact && secretKey.test(key) ? '[已脱敏]' : scrub(child, redact);
    }
    for (const field of excluded) {
      for (const section of [result, result.payload, result.state, result.execution]) clean(section, field.split('.'));
    }
    return result;
  }
  return { scrub };
});
