# UI4A third-party notices

The UI4A design is from Mind Lab. The segment parser adapts `artifacts/src/web/components/chat/segments.ts` from [MindLab-Research/macaron-artifacts](https://github.com/MindLab-Research/macaron-artifacts), revision `fee14ac9fed00851d1a648f2b3f6f46b5cdd0166`, Apache License 2.0. The Viola adaptation removes TypeScript annotations and exports the parser to the browser and CommonJS. The runtime follows the repository's streaming delivery, local module registry and relative import design, with its own Electron sandbox and host bridge. [Apache License 2.0 text](LICENSE-MACARON.txt).

The streaming renderer, the completion of unfinished TSX, import scanning and rewriting, state keeping across code versions and the local module table are written for Viola in `src/stream-renderer.ts`, `src/tsx-stream.js`, `src/tsx-compiler.ts` and `src/delivery.ts`. They contain no code from other projects. TSX is compiled by `@esm.sh/tsx`.

| Package or asset | Declared license |
| --- | --- |
| React, React DOM, React Is, Scheduler | MIT |
| UnoCSS and Headless UI | MIT |
| Recharts | MIT |
| KaTeX CSS and JS | MIT |
| KaTeX WOFF2 fonts in `ui4a-dist/fonts/` | SIL Open Font License 1.1, as written in the font files; license text and copyright notice in [OFL-KaTeX-fonts.txt](../ui4a-dist/fonts/OFL-KaTeX-fonts.txt) |
| Lucide React | ISC, with MIT attribution for Feather-derived artwork |
| TSX WASM and JavaScript loader from `@esm.sh/tsx` | MIT |

The pinned dependency graph and versions are in [package-lock.json](package-lock.json). The [dependency license texts](LICENSES.md) include runtime transitive packages, including the BSD, ISC and MIT notices in Victory Vendor and the Apache 2.0 notices in React Aria packages. Vite is a build dependency and is used to produce the distributable files. The build embeds the `@esm.sh/tsx` WASM in `runtime.js` as bytes, so the runtime never fetches it. See the [design article](https://www.mindlab.im/updates/ui4a-a-component-native-harness-for-generative-ui) and the [upstream KaTeX font project](https://github.com/KaTeX/katex-fonts).
