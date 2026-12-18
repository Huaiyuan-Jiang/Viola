// Build-time edits to the wasm-bindgen glue of @esm.sh/tsx (pkg/tsx.js). vite.config.mjs applies them, and the tests
// apply the same edits to a copy, so both run the glue that ships.

/**
 * Drops the fallback WASM URL, since the frame starts the compiler from bytes and has no connect-src, and adds
 * `__ui4aReset`, which forgets a WASM instance after a trap so that the next init starts a fresh one.
 */
export function patchTsxGlue(source) {
  const code = source.replace(/new URL\(["']tsx_bg\.wasm["'], import\.meta\.url\)/g, 'undefined');
  if (code === source) throw Error('Check the new TSX WASM fallback.');
  for (const name of ['let wasmModule, wasm;', 'let cachedDataViewMemory0 = null;', 'let cachedUint8ArrayMemory0 = null;']) {
    if (!code.includes(name)) throw Error('Check the TSX WASM glue before resetting it: ' + name);
  }
  return code + '\nexport function __ui4aReset() { wasm = undefined; wasmModule = undefined; '
    + 'cachedDataViewMemory0 = null; cachedUint8ArrayMemory0 = null; }\n';
}
