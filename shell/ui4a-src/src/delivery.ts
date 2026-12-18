import { familyToken, type StreamRenderer } from './stream-renderer';
import type { TsxCompiler, CompileOptions } from './tsx-compiler';
import { componentFamilies, moduleSpecifiers, rewriteSpecifiers } from './tsx-stream.js';
import { readFile } from './bridge';

type Frame = { source: string, complete: boolean, filename?: string, revision?: string, serial: number };
const extensions = ['.tsx', '.ts', '.jsx', '.js', '.json'];
const relative = (name: string) => /^\.{1,2}\//.test(name);
const modulesFor = (source: string) => moduleSpecifiers(source);
const rewrite = (source: string, imports: Record<string, string>) => rewriteSpecifiers(source, imports);

function modulePath(filename: string, specifier: string) {
  if (/[\\?:#\x00]/.test(specifier)) throw Error('模块路径无效。');
  const names = filename.split('/').slice(0, -1);
  for (const part of specifier.split('/')) {
    if (part === '..') {
      if (!names.length) throw Error('模块超出了产物目录。');
      names.pop();
    } else if (part && part !== '.') names.push(part);
  }
  return names.join('/');
}

export class SurfaceDelivery {
  private latest?: Frame;
  private delivered?: Frame;
  private signature?: string;
  private prepared?: Record<string, string>;
  private failure?: Error;
  private urls = new Map<string, string>();
  private graph?: Promise<Record<string, string>>;
  private epoch = 0;

  constructor(private renderer: StreamRenderer, private compiler: TsxCompiler,
    private builtins: Record<string, string>, private onError: (error: unknown, serial: number) => void) {}

  update(frame: Frame) {
    this.latest = frame;
    let names: string[];
    try {
      names = modulesFor(frame.source).sort();
    } catch (error) {
      // The card shows its own error instead of throwing in the message handler.
      this.signature = undefined;
      this.prepared = undefined;
      this.failure = error as Error;
      this.epoch++;
      if (frame.complete) this.onError(error, frame.serial);
      return;
    }
    const signature = JSON.stringify([frame.filename, frame.revision, names]);
    if (signature === this.signature) {
      if (this.prepared) this.deliver();
      if (this.failure && frame.complete) this.onError(this.failure, frame.serial);
      return;
    }
    this.signature = signature;
    this.prepared = undefined;
    this.failure = undefined;
    const epoch = ++this.epoch;
    this.graph = this.prepare(names, frame.filename, epoch);
    void this.graph.then(imports => {
      if (epoch !== this.epoch) return;
      this.prepared = imports;
      this.renderer.setImportMap({ imports });
      this.deliver(true);
    }).catch(error => {
      if (epoch !== this.epoch) return;
      this.failure = error;
      if (this.latest?.complete) this.onError(error, this.latest.serial);
    });
  }

  private deliver(force = false) {
    let source: string;
    try {
      source = rewrite(this.latest!.source, this.prepared!);
    } catch (error) {
      if (this.latest!.complete) this.onError(error, this.latest!.serial);
      return;
    }
    const frame = { ...this.latest!, source };
    const previous = this.delivered;
    this.delivered = frame;
    if (frame.complete) {
      if (previous && !previous.complete) this.renderer.finish(frame.source, frame.serial);
      else if (force || frame.serial !== previous?.serial) this.renderer.render(frame.source, frame.serial);
    } else if (!force && previous && !previous.complete && frame.source.startsWith(previous.source)) {
      const delta = frame.source.slice(previous.source.length);
      if (delta) this.renderer.pushCode(delta, frame.serial);
    } else {
      if (previous) this.renderer.clear({ preserveVisualState: true });
      this.renderer.pushCode(frame.source, frame.serial);
    }
  }

  private async prepare(names: string[], filename: string | undefined, epoch: number) {
    const check = () => { if (epoch !== this.epoch) throw Error('源文件已更新。'); };
    const compiled = new Map<string, string>();
    const requested = new Map<string, { file: string, source: string }>();
    const entries = new Set<string>();

    const resolve = async (file: string, specifier: string, ancestors: string[]) => {
      const name = modulePath(file, specifier);
      let entry = requested.get(name);
      if (!entry) {
        const candidates = extensions.some(ext => name.endsWith(ext)) ? [name]
          : [...extensions.map(ext => name + ext), ...extensions.slice(0, -1).map(ext => name + '/index' + ext)];
        for (const candidate of candidates) {
          try { entry = { file: candidate, source: await readFile(candidate) }; break; }
          catch (error) { if (!(error as { missing?: boolean }).missing) throw error; }
        }
        check();
        if (!entry) throw Error('找不到模块 ' + specifier + '。');
        entries.add(entry.file);
        if (entries.size > 128) throw Error('一个画布最多导入 128 个文件。');
        requested.set(name, entry);
      }
      const { file: found, source } = entry;
      if (ancestors.includes(found)) throw Error('检测到循环导入 ' + found + '。');
      if (compiled.has(found)) return compiled.get(found)!;
      const code = found.endsWith('.json') ? 'export default JSON.parse(' + JSON.stringify(source) + ');' : source;
      if (found.endsWith('.json')) JSON.parse(source);
      const imports = await resolveImports(modulesFor(code), found, [...ancestors, found]);
      check();
      const { code: output } = await this.compiler.compile(rewrite(code, imports), {
        filename: found, lang: (found.endsWith('.json') ? 'js' : found.split('.').at(-1)) as CompileOptions['lang'],
        importMap: { imports },
      });
      check();
      // Components in imported files keep their state when the file changes, like the canvas itself.
      const js = found.endsWith('.json') ? output : componentFamilies(output, familyToken(found, 'module'));
      const identity = found + '\0' + js;
      let url = this.urls.get(identity);
      if (!url) {
        url = URL.createObjectURL(new Blob([js], { type: 'text/javascript' }));
        this.urls.set(identity, url);
      }
      compiled.set(found, url);
      return url;
    };

    const resolveImports = async (specifiers: string[], file?: string, ancestors: string[] = []) => {
      const imports: Record<string, string> = Object.assign(Object.create(null), this.builtins);
      for (const specifier of specifiers) {
        if (Object.hasOwn(imports, specifier)) continue;
        if (!relative(specifier)) throw Error('离线界面不提供模块 ' + specifier + '。');
        if (!file) throw Error('相对导入只能用在项目画布里。');
        imports[specifier] = await resolve(file, specifier, ancestors);
      }
      return imports;
    };
    return resolveImports(names, filename, filename ? [filename] : []);
  }

  dispose() {
    this.epoch++;
    for (const url of this.urls.values()) URL.revokeObjectURL(url);
    this.urls.clear();
  }
}
