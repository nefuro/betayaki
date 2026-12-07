import {t} from './i18n.js';
import {segmentName, facetKeys} from './timeline.js';

export function differences(a, b, facets) {
  const rows = [];
  const add = (label, left, right) => rows.push({label, left, right, differs: JSON.stringify(left ?? null) !== JSON.stringify(right ?? null)});
  for (const key of ['model', 'steps', 'cfg', 'sampler', 'scheduler', 'seed', 'size', 'loras', 'tool',
    'tool_sha256', 'method', 'preset', 'prompt', 'negative']) {
    add(key === 'prompt' ? t('sharedPrompt') : t(key), a.recipe?.[key], b.recipe?.[key]);
  }
  const maps = [a, b].map(item => new Map(item.segments.map(s => [s.idx, s])));
  const indices = [...new Set([...maps[0].keys(), ...maps[1].keys()])].sort((x, y) => x - y);
  for (const idx of indices) {
    const [x, y] = maps.map(map => map.get(idx));
    const prefix = segmentName(idx) + ' · ';
    if (!x || !y) add(segmentName(idx), x && t('present'), y && t('present'));
    for (const key of ['start_s', 'end_s', 'seed', 'prompt']) {
      add(prefix + t(key), x?.[key], y?.[key]);
    }
    for (const key of facetKeys({facets: {...x?.facets, ...y?.facets}}, facets)) {
      add(prefix + key, x?.facets[key], y?.facets[key]);
    }
  }
  return rows;
}

export function changeSummary(rows) {
  const labels = rows.filter(row => row.differs).map(row => row.label);
  return labels.slice(0, 3).join(', ') + (labels.length > 3 ? '…' : '');
}
