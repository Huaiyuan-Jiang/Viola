import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { defineConfig } from 'vite';
import { katexCss, fontPattern, fontFile } from './katex-assets.mjs';
import { patchTsxGlue } from './tsx-glue.mjs';

const require = createRequire(import.meta.url);
const tsxRoot = dirname(require.resolve('@esm.sh/tsx'));
const wasm = readFileSync(join(tsxRoot, 'pkg/tsx_bg.wasm')).toString('base64');

export default defineConfig({
  base: './',
  plugins: [{
    name: 'ui4a-offline-compiler',
    enforce: 'pre',
    resolveId(id) {
      if (id === 'virtual:ui4a-katex-export' || id === 'virtual:ui4a-tsx-wasm') return '\0' + id;
    },
    load(id) {
      // src/tsx-compiler.ts starts the compiler from these bytes. Fetching even a local wasm URL would require connect-src.
      if (id === '\0virtual:ui4a-tsx-wasm') return 'export default ' + JSON.stringify(wasm);
      if (id !== '\0virtual:ui4a-katex-export') return;
      const css = katexCss.replace(fontPattern, (_url, name) => 'url(data:font/woff2;base64,' + readFileSync(fontFile(name)).toString('base64') + ')');
      return 'export default ' + JSON.stringify(css);
    },
    transform(source, id) {
      if (id.endsWith('/@esm.sh/tsx/pkg/tsx.js')) return patchTsxGlue(source);
    },
  }],
  build: {
    outDir: '../ui4a-dist',
    emptyOutDir: true,
    sourcemap: false,
    minify: 'esbuild',
    modulePreload: { polyfill: false },
    rollupOptions: {
      input: 'frame.html',
      output: { entryFileNames: 'runtime.js', assetFileNames: 'runtime[extname]', inlineDynamicImports: true },
    },
  },
});
