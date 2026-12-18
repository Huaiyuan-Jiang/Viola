// Runs the @esm.sh/tsx WASM so that one bad source cannot break every later compile in the frame.

/**
 * A trap inside the WASM, such as the stack overflow that code nested about 800 levels deep causes and that shows up
 * as "memory access out of bounds", leaves the instance's memory broken, and every later call fails the same way. After
 * a trap the glue forgets the instance and the next compile starts a fresh one. `start` instantiates the WASM,
 * `transform` is the glue's transform and `reset` forgets the instance.
 */
export function guardedCompiler({ start, transform, reset }) {
  let ready;
  const begin = () => ready ??= start();
  return {
    warm() { void begin().catch(() => {}); },
    async compile(code, options) {
      // A compile that waited while another one trapped waits again for the fresh instance.
      let current;
      do {
        current = begin();
        await current;
      } while (current !== ready);
      try {
        return transform({ filename: options.filename, code, lang: options.lang, importMap: options.importMap });
      } catch (error) {
        if (error instanceof WebAssembly.RuntimeError) {
          reset();
          ready = undefined;
        }
        throw error instanceof Error ? error : Error(String(error));
      }
    },
  };
}
