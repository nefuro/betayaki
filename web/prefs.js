import definitions from './preferences.json' with {type: 'json'};
export {definitions};

const values = new Map();
const listeners = new Map();

function decode(key, raw) {
  const spec = definitions[key];
  if (raw == null) return spec.default;
  if (spec.type === 'boolean') return ['true', 'false'].includes(raw) ? raw === 'true' : spec.default;
  if (spec.type === 'choice') return spec.values.includes(raw) ? raw : spec.default;
  const n = Number(raw);
  return Number.isFinite(n) && n >= spec.min && n <= (spec.max ?? Infinity) ? n : spec.default;
}

export function get(key) {
  if (!values.has(key)) {
    let raw;
    try { raw = localStorage.getItem(key); } catch {}
    values.set(key, decode(key, raw));
  }
  return values.get(key);
}

function update(key, value) {
  if (values.has(key) && values.get(key) === value) return;
  values.set(key, value);
  for (const fn of listeners.get(key) ?? []) fn(value);
}

export function set(key, value) {
  value = decode(key, String(value));
  if (value === definitions[key].default) return reset(key);
  try { localStorage.setItem(key, String(value)); } catch {}
  update(key, value);
}

export function reset(key) {
  try { localStorage.removeItem(key); } catch {}
  update(key, definitions[key].default);
}

export function subscribe(key, fn, signal) {
  if (!listeners.has(key)) listeners.set(key, new Set());
  listeners.get(key).add(fn);
  const unsubscribe = () => listeners.get(key).delete(fn);
  signal?.addEventListener('abort', unsubscribe, {once: true});
  return unsubscribe;
}

window.addEventListener('storage', event => {
  try {
    if (event.storageArea !== localStorage) return;
    const keys = event.key === null ? Object.keys(definitions) : [event.key];
    for (const key of keys) {
      // A newer write may have landed while this event was queued.
      if (Object.hasOwn(definitions, key)) update(key, decode(key, localStorage.getItem(key)));
    }
  } catch {}
});
