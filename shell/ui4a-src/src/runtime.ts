import * as React from 'react';
import * as ReactDOM from 'react-dom';
import * as ReactDOMClient from 'react-dom/client';
import * as JSX from 'react/jsx-runtime';
import * as JSXDev from 'react/jsx-dev-runtime';
import * as Scheduler from 'scheduler';
import * as Icons from 'lucide-react';
import * as Headless from '@headlessui/react';
import { createGenerator } from '@unocss/core';
import { presetWind4 } from '@unocss/preset-wind4';
import { StreamRenderer } from './stream-renderer';
import { createTsxCompiler } from './tsx-compiler';
import { SurfaceDelivery } from './delivery';
import { dispatchAction, listen, persistScopeChanges, post, readFile, reportOperation, sendMessage, setRenderSeq, usePersistedState, writeFile } from './bridge';
import { Badge, Button, Card, Disclosure, Field, Tabs, LaTeX, MathBlock, chartModules } from './ui';
import { colors, ui4aModules } from './manifest';
import baseStyles from './runtime.css?inline';
import mathStyles from 'virtual:ui4a-katex-export';
import './runtime.css';

const target = document.querySelector<HTMLElement>('#surface')!;
const modules = {
  react: React, 'react-dom': ReactDOM, 'react-dom/client': ReactDOMClient,
  'react/jsx-runtime': JSX, 'react/jsx-dev-runtime': JSXDev, scheduler: Scheduler,
  'lucide-react': Icons, '@headlessui/react': Headless,
  '$ui4a/ui': { Badge, Button, Card, Disclosure, Field, Tabs },
  '$ui4a/ui/katex': { LaTeX, MathBlock }, '$ui4a/ui/charts': chartModules,
  '$ui4a/action': { dispatchAction }, '$ui4a/state': { usePersistedState },
  '$ui4a/fs': { readFile, writeFile }, '$ui4a/chat': { sendMessage },
};
for (const [name, exports] of Object.entries(ui4aModules)) {
  if (Object.keys(exports).sort().join() !== Object.keys(modules[name as keyof typeof ui4aModules]).sort().join()) {
    throw Error('The UI4A module manifest differs from its implementation: ' + name);
  }
}

const registry = Object.freeze(modules);
Object.defineProperty(globalThis, '__creatorUi4aModules', { value: registry });
const imports = Object.fromEntries(Object.entries(modules).map(([name, namespace]) => {
  const specifier = JSON.stringify(name);
  const code = [
    'const ns = globalThis.__creatorUi4aModules[' + specifier + '];',
    ...Object.keys(namespace).filter(key => key !== 'default' && /^[A-Za-z_$][\w$]*$/.test(key))
      .map(key => 'export const ' + key + ' = ns.' + key + ';'),
    'export default ns.default ?? ns;',
  ].join('\n');
  return [name, URL.createObjectURL(new Blob([code], { type: 'text/javascript' }))];
}));

const defaults = ['#ffffff', '#f6f7fa', '#eef0f4', '#d0d4de', '#17202c', '#556170', '#445bb5', '#ffffff',
  '#b73549', '#227548', '#916018', '#445bb5', '#007e83', '#a644a0', '#a45928', '#2e784a', '#6855a3'];
const palette = Object.fromEntries(colors.map((name, i) => [name, defaults[i]]));
const uno = createGenerator({
  presets: [presetWind4({ preflights: { reset: false } })],
  theme: { colors: Object.fromEntries(colors.map(name => [name, 'var(--' + name + ')'])) },
});
const rules = document.createElement('style');
document.head.append(rules);
let cssPending = false;
let cssVersion = 0;

function refreshRules() {
  if (cssPending) return;
  cssPending = true;
  requestAnimationFrame(async () => {
    cssPending = false;
    const version = ++cssVersion;
    const classes = Array.from(target.querySelectorAll('[class]'), node => node.getAttribute('class') || '').join(' ');
    const { css } = await (await uno).generate(classes);
    // The frame contains a single surface, so even utility preflights remain outside the desktop DOM.
    if (version === cssVersion && rules.textContent !== css) rules.textContent = css;
  });
}
new MutationObserver(refreshRules).observe(target, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });

async function safeSnapshot() {
  const clone = target.cloneNode(true) as HTMLElement;
  const original = target.querySelectorAll('input,textarea,select,details');
  clone.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement | HTMLDetailsElement>('input,textarea,select,details').forEach((node, i) => {
    const live = original[i];
    if (node instanceof HTMLInputElement && live instanceof HTMLInputElement) {
      if (['password', 'file', 'hidden'].includes(live.type)) node.removeAttribute('value');
      else node.setAttribute('value', live.value);
      node.toggleAttribute('checked', live.checked);
    } else if (node instanceof HTMLTextAreaElement && live instanceof HTMLTextAreaElement) node.textContent = live.value;
    else if (node instanceof HTMLSelectElement && live instanceof HTMLSelectElement) {
      Array.from(node.options).forEach((option, j) => option.toggleAttribute('selected', live.options[j].selected));
    } else if (node instanceof HTMLDetailsElement && live instanceof HTMLDetailsElement) node.open = live.open;
  });
  for (const node of clone.querySelectorAll('script, iframe, frame, frameset, object, embed, base, link, meta, template, style, foreignObject')) node.remove();
  const urlAttrs = /^(?:href|src|srcset|ping|poster|action|formaction|background|data|cite|longdesc|usemap|manifest)$/i;
  for (const node of clone.querySelectorAll('*')) {
    for (const attr of Array.from(node.attributes)) {
      if (/^on/i.test(attr.name) || attr.name === 'srcdoc' || attr.name === 'srcset'
        || (urlAttrs.test(attr.localName) && !/^(?:#[\w:.-]+$|data:image\/(?:png|gif|jpeg|webp|avif);base64,)/i.test(attr.value))) {
        node.removeAttributeNode(attr);
      }
    }
  }
  const theme = ':root{' + colors.map(name => '--' + name + ':' + palette[name]).join(';') + '}';
  const classes = Array.from(clone.querySelectorAll('[class]'), node => node.getAttribute('class') || '').join(' ');
  const { css } = await (await uno).generate(classes);
  return {
    markup: clone.outerHTML, css: theme + baseStyles + (clone.querySelector('.katex') ? mathStyles : '') + css,
    mode: document.body.dataset.mode === 'dark' ? 'dark' : 'light',
  };
}

const compiler = createTsxCompiler();
let delivery: SurfaceDelivery | undefined;
let source = '';
let serial = 0;
let complete = false;
let paint = 0;
const report = (error: unknown, revision: number) => {
  post('ui4a:render-error', { serial: revision, message: String((error as Error)?.message ?? error).slice(0, 500) });
};
const renderer = new StreamRenderer(target, {
  imports, compiler,
  onRendered: version => {
    if (version === serial) {
      setRenderSeq(version);
      post('ui4a:rendered', { serial: version });
    }
  },
  // Errors count only for the newest code once it is complete; a half-written frame is expected to be incomplete.
  onError: (error, version) => { if (complete && version === serial) report(error, serial); },
});
delivery = new SurfaceDelivery(renderer, compiler, imports, report);

new ResizeObserver(() => {
  cancelAnimationFrame(paint);
  paint = requestAnimationFrame(() => post('ui4a:resize', { height: Math.ceil(target.getBoundingClientRect().height) }));
}).observe(target);
// A button handler or timer in the card failed. The host shows a plain sentence and keeps the program's words for the hover.
window.addEventListener('error', event => reportOperation(event.error ?? event.message));
window.addEventListener('unhandledrejection', event => reportOperation(event.reason));
window.addEventListener('keydown', event => {
  if (event.isTrusted && event.key === 'Escape' && !event.defaultPrevented) post('ui4a:escape');
});

listen(data => {
  if (data.type === 'ui4a:code') {
    if (typeof data.source !== 'string' || !Number.isSafeInteger(data.serial) || data.serial <= serial) return;
    serial = data.serial;
    setRenderSeq(0);
    complete = data.complete === true;
    source = data.append ? source + data.source : data.source;
    delivery!.update({ source, serial, complete, filename: data.filename, revision: data.revision });
  } else if (data.type === 'ui4a:theme') {
    document.body.dataset.mode = data.mode === 'dark' ? 'dark' : 'light';
    for (const name of colors) {
      const value = data.vars?.[name];
      if (typeof value === 'string' && value.length < 128 && !/[;{}<>]/.test(value) && CSS.supports('color', value)) palette[name] = value;
      document.documentElement.style.setProperty('--' + name, palette[name]);
    }
  } else if (data.type === 'ui4a:state-scope') {
    persistScopeChanges();
  } else if (data.type === 'ui4a:snapshot') {
    void safeSnapshot().then(
      snapshot => post('ui4a:snapshot-result', { id: data.id, snapshot }),
      () => post('ui4a:operation-error', { message: '无法导出这个页面。' }),
    );
  }
});
window.addEventListener('pagehide', () => {
  renderer.detach();
  delivery?.dispose();
  for (const url of Object.values(imports)) URL.revokeObjectURL(url);
}, { once: true });
