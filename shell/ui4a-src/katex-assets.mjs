import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';

const require = createRequire(import.meta.url);
const katex = dirname(require.resolve('katex'));
export const katexCss = readFileSync(join(katex, 'katex.min.css'), 'utf8')
  .replace(/,url\(fonts\/[^)]+\)\s*format\(["'](?:woff|truetype)["']\)/g, '');
export const fontPattern = /url\(fonts\/([\w-]+\.woff2)\)/g;
export const fontFile = name => join(katex, 'fonts', name);
