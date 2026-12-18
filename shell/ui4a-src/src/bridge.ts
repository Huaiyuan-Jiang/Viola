import { useEffect, useRef, useState } from 'react';

type Config = { surfaceId: string, capability: string };
let config: Config | undefined;
const pending = new Map<number, { resolve: (value: any) => void, reject: (error: Error) => void, timer: number }>();
const parentWindow = window.parent;
const send = parentWindow.postMessage.bind(parentWindow);
const jsonStringify = JSON.stringify.bind(JSON);
const jsonParse = JSON.parse.bind(JSON);
const nativeRandom = crypto.randomUUID.bind(crypto);
const getCurrentEvent = Object.getOwnPropertyDescriptor(window, 'event')?.get?.bind(window);
const phaseOf = Object.getOwnPropertyDescriptor(Event.prototype, 'eventPhase')!.get!;
const eventPhase = Function.call.bind(phaseOf) as (event: Event) => number;
const activation = navigator.userActivation;
const isActive = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(activation), 'isActive')!.get!.bind(activation);
const used = new WeakSet<Event>();
const usedHas = used.has.bind(used);
const usedAdd = used.add.bind(used);
let sequence = 0;
let renderSeq = 0;
// Errors that carry words for the user: the host's answers and this bridge's own refusals. Anything else that escapes
// a card is a mistake in the card's code.
const notices = new WeakSet<object>();
const notice = (message: string) => {
  const error = new Error(message);
  notices.add(error);
  return error;
};

/** Tells the host that an operation failed. A notice is shown as written; any other error came from the card's code. */
export function reportOperation(error: unknown) {
  if (typeof error === 'object' && error !== null && notices.has(error)) post('ui4a:operation-error', { message: (error as Error).message });
  else post('ui4a:operation-error', { message: String((error as Error)?.message ?? error).slice(0, 500), program: true });
}

export function setRenderSeq(version: number) { renderSeq = version; }

export function post(type: string, fields: object = {}) {
  send({ ...fields, type, surfaceId: config?.surfaceId }, '*');
}

export function listen(handle: (data: any) => void) {
  window.addEventListener('message', event => {
    if (!event.isTrusted || event.source !== parentWindow || event.origin !== 'file://' && event.origin !== 'null') return;
    const data = event.data;
    if (!data || typeof data !== 'object') return;
    if (!config && data.type === 'ui4a:init' && typeof data.surfaceId === 'string' && typeof data.capability === 'string') {
      config = { surfaceId: data.surfaceId, capability: data.capability };
      event.stopImmediatePropagation();
      post('ui4a:initialized');
      return;
    }
    if (!config || data.surfaceId !== config.surfaceId) return;
    event.stopImmediatePropagation();
    if (data.type === 'ui4a:response') {
      const request = pending.get(data.id);
      if (!request) return;
      pending.delete(data.id);
      clearTimeout(request.timer);
      // The desktop puts the program's own words, such as `EISDIR read`, after the mark \x1e for its details view. The card
      // and its code get the sentence before the mark.
      if (data.error) request.reject(notice(String(data.error).split('\x1e')[0]));
      else request.resolve(data.result);
    } else handle(data);
  }, true);
  post('ui4a:ready');
}

function rpc<T>(op: string, values: object): Promise<T> {
  if (!config) return Promise.reject(notice('界面还在连接。'));
  if (pending.size >= 160) return Promise.reject(notice('界面请求太多，请稍后再试。'));
  return new Promise<T>((resolve, reject) => {
    const id = ++sequence;
    const timer = window.setTimeout(() => {
      pending.delete(id);
      reject(notice('界面请求超时。'));
    }, op === 'action' ? 120_000 : 10_000);
    pending.set(id, { resolve, reject, timer });
    try {
      // No frame-supplied objects or getters are allowed to run while the capability is in the message.
      const copy = jsonParse(jsonStringify(values));
      send({ type: 'ui4a:request', surfaceId: config!.surfaceId, id, op, renderSeq, values: copy, capability: config!.capability }, '*');
    } catch (error) {
      clearTimeout(timer);
      pending.delete(id);
      reject(error);
    }
  });
}

export async function readFile(path: string) {
  const result = await rpc<{ source?: string, missing?: boolean }>('read', { path });
  if (result.missing) throw Object.assign(notice('找不到文件 ' + path), { missing: true });
  return result.source!;
}

type Action = {
  component: string;
  stateRefs?: Record<string, unknown>;
  payload?: Record<string, unknown>;
  noAI?: string[];
  execution?: { type: 'local' | 'sendMessage' | 'fs_write' };
  label?: string;
};

export async function dispatchAction({ component, stateRefs = {}, payload = {}, noAI = [], execution = { type: 'local' }, label }: Action) {
  const event = getCurrentEvent?.();
  if (!event || !event.isTrusted || !eventPhase(event) || !['click', 'keydown', 'submit', 'pointerup'].includes(event.type) || !isActive() || usedHas(event)) {
    throw notice('请直接点击按钮或使用键盘提交。');
  }
  usedAdd(event);
  return rpc('action', {
    component, label, state: stateRefs, payload, execution,
    visibility: { modelVisible: execution.type === 'sendMessage', noAI },
    gesture: { id: nativeRandom(), active: true, type: event.type },
  });
}

export function writeFile(path: string, content: string) {
  return dispatchAction({ component: 'fs', execution: { type: 'fs_write' }, payload: { path, content } });
}

export function sendMessage(text: string) {
  return dispatchAction({ component: 'chat', execution: { type: 'sendMessage' }, payload: { text } });
}

const values = new Map<string, unknown>();
const subscribers = new Map<string, Set<(value: any) => void>>();
const loading = new Map<string, Promise<void>>();
const edited = new Set<string>();
const storeValue = (key: string, value: unknown) => {
  values.set(key, value);
  for (const sink of subscribers.get(key) ?? []) sink(value);
};

export function usePersistedState<T>(key: string, initial: T | (() => T)) {
  const fallback = useRef<{ value: T } | undefined>(undefined);
  fallback.current ??= { value: typeof initial === 'function' ? (initial as () => T)() : initial };
  const get = () => (values.has(key) ? values.get(key) : fallback.current!.value) as T;
  const [value, setValue] = useState(get);
  useEffect(() => {
    const sink = (next: T) => setValue(() => next);
    const set = subscribers.get(key) ?? new Set();
    set.add(sink);
    subscribers.set(key, set);
    sink(get());
    if (!values.has(key) && !loading.has(key)) {
      const job = rpc<{ found: boolean, value: T }>('state-get', { key }).then(result => {
        if (result.found && !values.has(key)) storeValue(key, result.value);
      }).catch(report).finally(() => loading.delete(key));
      loading.set(key, job);
    }
    return () => {
      set.delete(sink);
      if (!set.size) subscribers.delete(key);
    };
  }, [key]);
  return [value, (next: T | ((prev: T) => T)) => {
    const result = typeof next === 'function' ? (next as (prev: T) => T)(get()) : next;
    edited.add(key);
    storeValue(key, result);
    void rpc('state-set', { key, value: result }).catch(report);
  }] as const;
}

export function persistScopeChanges() {
  for (const key of edited) void rpc('state-set', { key, value: values.get(key) }).catch(report);
}

function report(error: unknown) {
  reportOperation(error);
}
