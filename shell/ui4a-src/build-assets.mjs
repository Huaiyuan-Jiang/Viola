import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { katexCss, fontPattern, fontFile } from './katex-assets.mjs';

const out = new URL('../ui4a-dist/', import.meta.url);
mkdirSync(new URL('fonts/', out), { recursive: true });
for (const [, font] of katexCss.matchAll(fontPattern)) {
  copyFileSync(fontFile(font), new URL('fonts/' + font, out));
}
writeFileSync(new URL('katex.css', out), katexCss);
// vite 构建会清空 ui4a-dist（emptyOutDir），字体的许可原文从这里放回字体旁边
copyFileSync(new URL('./OFL-KaTeX-fonts.txt', import.meta.url), new URL('fonts/OFL-KaTeX-fonts.txt', out));

const frame = new URL('frame.html', out);
const html = readFileSync(frame, 'utf8');
if (!html.includes('katex.css') || !html.includes('runtime.js') || !html.includes('runtime.css')) throw Error('Incomplete frame build.');
