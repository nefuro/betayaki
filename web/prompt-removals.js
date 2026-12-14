const entries = new Map();
const events = new EventTarget();

function index(asset, negative, key) {
  return [asset.kind === 'track' ? 'music' : 'visual', Number(negative), key].join('|');
}

function applies(asset, row) {
  return row.scope === 'all' || row.subject === asset.subject;
}

export function seed(asset) {
  const data = asset.prompt_units;
  if (!data) return;
  for (const block of [data.prompt, data.negative, ...Object.values(data.segments)]) {
    for (const unit of block?.units || []) {
      if (!unit.key) continue;
      const id = index(asset, block === data.negative, unit.key);
      const others = (entries.get(id) || []).filter(row => !applies(asset, row));
      if (others.length || unit.removals.length) entries.set(id, [...others, ...unit.removals]);
      else entries.delete(id);
    }
  }
}

export function state(asset, negative, key) {
  return (entries.get(index(asset, negative, key)) || []).filter(row => applies(asset, row));
}

export async function remove(asset, field, segment, key, scope) {
  const {mutate} = await import('./api.js');
  const row = await mutate('prompt-removals', 'POST', {asset: asset.id, field, segment, key, scope});
  const id = index(asset, field === 'negative', key);
  entries.set(id, [...(entries.get(id) || []).filter(r => r.id !== row.id), row]);
  events.dispatchEvent(new Event('change'));
}

export async function restore(rows) {
  const {mutate} = await import('./api.js');
  for (const row of rows) {
    try {
      await mutate('prompt-removals/' + row.id, 'DELETE');
    } catch (error) {
      if (error.status !== 404) throw error;
    }
    for (const [key, list] of entries) {
      if (!list.some(r => r.id === row.id)) continue;
      const remaining = list.filter(r => r.id !== row.id);
      if (remaining.length) entries.set(key, remaining);
      else entries.delete(key);
    }
    events.dispatchEvent(new Event('change'));
  }
}

export function onChange(fn, signal) {
  events.addEventListener('change', fn, {signal});
}
