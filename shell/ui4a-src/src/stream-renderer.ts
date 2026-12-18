// Renders TSX that may still be growing: compiles the best finished prefix, keeps component state across versions, remounts when hooks change and falls back to the last good view.
import { Component, createElement, Fragment, useLayoutEffect, type ComponentType, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { createRoot, type Root } from 'react-dom/client';
import { componentFamilies, finalSource, hookTokens, streamingCandidates } from './tsx-stream.js';
import type { TsxCompiler } from './tsx-compiler';

type Impl = (props: object, second?: unknown) => ReactNode;
type Family = { impl: Impl, sig: string, generation: number, proxy: Impl };
type ModuleRecord = { scope: string, hookSig: string, impls: Map<string, Impl> };
type View = { code: string, imports: string, component: ComponentType, record?: ModuleRecord, serial: number, complete: boolean, version: number };
type Options = {
  imports: Record<string, string>;
  compiler: TsxCompiler;
  onRendered: (serial: number) => void;
  onError: (error: unknown, serial: number) => void;
};

const looksLikeComponent = (name: string, value: unknown): value is Impl => typeof value === 'function' && /^[A-Z]/.test(name)
  && !(value.prototype && value.prototype.isReactComponent)
  && /\b_?jsxs?\(|\bjsxDEV\(|createElement\(|\buse(?:[A-Z0-9_$][\w$]*)?\s*\(/.test(Function.prototype.toString.call(value));

/** Gives each top-level component a stable React type, so a new version of the code keeps the old state. */
class Families {
  private families = new Map<string, Family>();
  private proxies = new WeakMap<object, Impl>();
  private records = new Map<string, ModuleRecord>();

  module(token: string, hooks: unknown[]) {
    const scope = token.slice(0, token.lastIndexOf('#'));
    const hookSig = hooks.map(hook => typeof hook === 'function' ? hookTokens(Function.prototype.toString.call(hook)) : '').join(';');
    const record: ModuleRecord = { scope, hookSig, impls: new Map() };
    if (scope === 'entry') this.records.set(token, record);
    return (name: string, value: unknown) => {
      if (!looksLikeComponent(name, value)) return value;
      record.impls.set(name, value);
      const proxy = this.activate(scope, name, value, hookSig);
      this.proxies.set(value, proxy);
      return proxy;
    };
  }

  take(token: string) {
    const record = this.records.get(token);
    this.records.clear();
    return record;
  }

  proxyOf(value: unknown) {
    return (typeof value === 'function' && this.proxies.get(value)) || undefined;
  }

  restore(record: ModuleRecord) {
    for (const [name, impl] of record.impls) this.activate(record.scope, name, impl, record.hookSig);
  }

  remountAll() {
    for (const family of this.families.values()) family.generation++;
  }

  reset() {
    this.families.clear();
    this.records.clear();
  }

  private activate(scope: string, name: string, impl: Impl, hookSig: string) {
    const key = scope + '\0' + name;
    const sig = hookTokens(Function.prototype.toString.call(impl)) + '|' + hookSig;
    const known = this.families.get(key);
    if (known) {
      // Different hook calls cannot reuse the old hook list, so that component starts again.
      if (known.sig !== sig) known.generation++;
      known.impl = impl;
      known.sig = sig;
      return known.proxy;
    }
    const family = { impl, sig, generation: 0 } as Family;
    const Inner = (props: object) => family.impl(props);
    family.proxy = function (this: unknown, props: object, second?: unknown) {
      // React calls a function component with exactly (props, undefined). Any other call is the code's own, such as
      // `{Tag('高光')}`, `Stat('时长', '3:20')`, `Row(item)` or `items.map(Row)`, and behaves like the original function.
      if (arguments.length !== 2 || second !== undefined || !props || typeof props !== 'object' || Array.isArray(props)) {
        return (family.impl as (...args: unknown[]) => ReactNode).apply(this, Array.from(arguments));
      }
      return createElement(Inner, { ...props, key: family.generation });
    };
    Object.defineProperty(Inner, 'name', { value: name });
    Object.defineProperty(family.proxy, 'name', { value: name });
    this.families.set(key, family);
    return family.proxy;
  }
}

const families = new Families();
Object.defineProperty(globalThis, '__ui4aFamilies', { value: Object.freeze({ module: families.module.bind(families) }) });
export const familyToken = (scope: string, id: string | number) => scope + '#' + id;

type BoundaryProps = { owner: StreamRenderer, view: View };
class Boundary extends Component<BoundaryProps, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  componentDidCatch(error: unknown) { this.props.owner.failed(this.props.view, error); }
  render() {
    if (this.state.failed) return null;
    return createElement(Fragment, null, createElement(this.props.view.component), createElement(Committed, this.props));
  }
}

function Committed({ owner, view }: BoundaryProps) {
  useLayoutEffect(() => owner.committed(view), [owner, view]);
  return null;
}

export class StreamRenderer {
  private root: Root;
  private base: Record<string, string>;
  private imports: Record<string, string>;
  private buffer = '';
  private complete = false;
  private serial = 0;
  private force = false;
  private dirty = false;
  private running = false;
  private detached = false;
  private version = 0;
  private key = 0;
  private broken = false;
  private attempt?: View;
  private shown?: View;
  private retried = new Set<number>();

  constructor(target: HTMLElement, private options: Options) {
    this.base = { ...options.imports };
    this.imports = { ...options.imports };
    this.root = createRoot(target, { onCaughtError: () => {}, onRecoverableError: () => {} });
    options.compiler.warm();
  }

  /** Replaces the buffer with finished code. */
  render(source: string, serial: number) {
    this.load(source, true, serial, true);
  }

  /** Finishes a streamed buffer with its complete source. */
  finish(source: string, serial: number) {
    this.load(source, true, serial, false);
  }

  /** Appends streamed text; the view shows the part that can already run. */
  pushCode(delta: string, serial: number) {
    this.load(this.buffer + delta, false, serial, false);
  }

  clear({ preserveVisualState = false } = {}) {
    this.buffer = '';
    this.complete = false;
    if (!preserveVisualState) {
      this.shown = this.attempt = undefined;
      flushSync(() => this.root.render(null));
    }
  }

  setImportMap({ imports }: { imports: Record<string, string> }) {
    this.imports = { ...this.base, ...imports };
  }

  detach() {
    this.detached = true;
    this.root.unmount();
    families.reset();
  }

  private load(source: string, complete: boolean, serial: number, force: boolean) {
    this.buffer = source;
    this.complete = complete;
    this.serial = serial;
    this.force ||= force;
    this.dirty = true;
    if (!this.running) void this.pump();
  }

  private async pump() {
    this.running = true;
    try {
      while (this.dirty && !this.detached) {
        this.dirty = false;
        const force = this.force;
        this.force = false;
        await this.process(this.buffer, this.complete, this.serial, force, this.imports);
      }
    } finally {
      this.running = false;
    }
  }

  private async process(source: string, complete: boolean, serial: number, force: boolean, imports: Record<string, string>) {
    const fail = (error: unknown) => { if (complete && !this.dirty) this.options.onError(error, serial); };
    const importKey = JSON.stringify(imports);
    let candidates: string[];
    // Whatever goes wrong with this card's text stays with this card: it reports once finished and keeps its last view meanwhile.
    try {
      candidates = complete ? [finalSource(source)] : streamingCandidates(source);
    } catch (reason) {
      return fail(reason);
    }
    const unchanged = (code: string) => {
      const shown = this.shown;
      if (force || !shown || this.attempt !== shown || shown.imports !== importKey || shown.code !== code) return false;
      // Nothing new can run yet, so the visible view stands for this version too.
      shown.serial = serial;
      shown.complete = complete;
      this.options.onRendered(serial);
      return true;
    };
    if (candidates.length && unchanged(candidates[0])) return;
    let code = '', js = '', error: unknown;
    for (const candidate of candidates) {
      try {
        ({ code: js } = await this.options.compiler.compile(candidate, { filename: 'ui4a.tsx', lang: 'tsx', importMap: { imports } }));
        code = candidate;
        break;
      } catch (reason) { error ??= reason; }
    }
    if (!code) return complete && fail(error ?? Error('代码是空的。'));
    if (unchanged(code)) return;
    if (this.dirty && !complete) return;
    const version = ++this.version;
    const token = familyToken('entry', version);
    let url: string;
    try {
      url = URL.createObjectURL(new Blob([componentFamilies(js, token)], { type: 'text/javascript' }));
    } catch (reason) {
      return fail(reason);
    }
    let module: { default?: unknown };
    try {
      module = await import(/* @vite-ignore */ url);
    } catch (reason) {
      families.take(token);
      return fail(reason);
    } finally {
      URL.revokeObjectURL(url);
    }
    const record = families.take(token);
    if (this.detached || (this.dirty && !complete)) return;
    const entry = module.default;
    if (typeof entry !== 'function' && !(entry && typeof entry === 'object' && '$$typeof' in entry)) {
      return fail(Error('代码里没有默认导出的组件。'));
    }
    const component = (families.proxyOf(entry) ?? entry) as ComponentType;
    this.commit({ code, imports: importKey, component, record, serial, complete, version });
  }

  private commit(view: View) {
    if (this.detached) return;
    this.attempt = view;
    if (this.broken) {
      this.key++;
      this.broken = false;
    }
    flushSync(() => this.root.render(createElement(Boundary, { key: this.key, owner: this, view })));
  }

  /** @internal Called by the boundary after React commits a view. */
  committed(view: View) {
    if (view !== this.attempt) return;
    this.shown = view;
    this.options.onRendered(view.serial);
  }

  /** @internal Called by the boundary when a view throws while rendering. */
  failed(view: View, error: unknown) {
    this.broken = true;
    if (view !== this.attempt) return;
    queueMicrotask(() => {
      if (view !== this.attempt || this.detached) return;
      if (!this.retried.has(view.version)) {
        // A hook order change that the text check missed: start every component again once.
        this.retried.add(view.version);
        families.remountAll();
        this.commit(view);
        return;
      }
      if (view.complete && view.serial === this.serial && !this.dirty) this.options.onError(error, view.serial);
      const good = this.shown;
      if (good && good !== view) {
        if (good.record) families.restore(good.record);
        this.commit(good);
      }
    });
  }
}
