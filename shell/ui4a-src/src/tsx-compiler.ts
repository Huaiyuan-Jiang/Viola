// Compiles TSX, TS and JS modules to browser JavaScript with the bundled @esm.sh/tsx WASM, which starts from bytes embedded at build time.
import init, { transform } from '@esm.sh/tsx';
// Added to the glue by tsx-glue.mjs at build time.
import { __ui4aReset } from '@esm.sh/tsx/pkg/tsx.js';
import wasm from 'virtual:ui4a-tsx-wasm';
import { guardedCompiler } from './compile-guard.js';

export type CompileOptions = {
  filename: string;
  lang?: 'ts' | 'tsx' | 'js' | 'jsx';
  importMap?: { imports: Record<string, string> };
};
export type TsxCompiler = {
  compile(code: string, options: CompileOptions): Promise<{ code: string }>;
  warm(): void;
};

const decoder = new TextDecoder();
let module: Promise<WebAssembly.Module> | undefined;
// The frame CSP has no connect-src, so the WASM must never be fetched, even from a local URL. The module is compiled
// once; a restart after a trap only instantiates it again.
const start = () => init(module ??= WebAssembly.compile(
  (Uint8Array as unknown as { fromBase64(text: string): Uint8Array }).fromBase64(wasm)));
// The glue keeps one instance for the whole frame, so every caller shares one guard.
const guard = guardedCompiler({ start, transform, reset: __ui4aReset });

export function createTsxCompiler(): TsxCompiler {
  return {
    warm() { guard.warm(); },
    async compile(code, options) {
      const result = await guard.compile(code, options);
      return { code: decoder.decode(result.code) };
    },
  };
}
