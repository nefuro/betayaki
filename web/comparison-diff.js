import {unitTokens} from './prompt-units.js';
import {t} from './i18n.js';
import {segmentName, facetKeys} from './timeline.js';

export {promptTags} from './prompt-units.js';

export function tagDiff(left, right) {
  const tags = [left, right].map(value => Array.isArray(value) ? value : unitTokens(null, value));
  return tags.map((side, i) => {
    const positions = new Map(tags[1-i].map((tag, index) => [tag.text, index]));
    return side.map((token, index) => ({
      ...token, mark: !positions.has(token.text) ? (i ? 'add' : 'del') : positions.get(token.text) !== index ? 'move' : ''
    }));
  });
}

// Sparse LCS reconstruction shared by wordDiff and prompt tag alignment.
function lcs(a, b) {
  const positions = new Map();
  b.forEach((token, i) => {
    if (!positions.has(token)) positions.set(token, []);
    positions.get(token).push(i);
  });
  const ends = [];
  a.forEach((token, i) => {
    const matches = positions.get(token) || [];
    for (let n = matches.length - 1; n >= 0; n--) {
      const j = matches[n];
      let low = 0, high = ends.length;
      while (low < high) {
        const mid = (low + high) >>> 1;
        if (ends[mid].j < j) low = mid + 1;
        else high = mid;
      }
      ends[low] = {i, j, previous: ends[low - 1]};
    }
  });
  const pairs = [];
  for (let node = ends.at(-1); node; node = node.previous) pairs.push([node.i, node.j]);
  return pairs.reverse();
}

export function alignTags(left, right) {
  const sides = [left, right].map(value => Array.isArray(value) ? value : unitTokens(null, value));
  const [a, b] = sides.map(tokens => tokens.map(token => token.text));
  const common = lcs(a, b);
  const commonTags = new Set(a.filter(tag => b.includes(tag)));
  const inSequence = new Set(common.map(([i]) => a[i]));
  const moved = new Set([...commonTags].filter(tag => !inSequence.has(tag)));
  const rows = [];
  let ai = 0, bi = 0;

  function cell(token, mark) {
    return {...token, mark};
  }
  function gap(aEnd, bEnd) {
    const removed = a.slice(ai, aEnd);
    const added = b.slice(bi, bEnd);
    const count = Math.max(removed.length, added.length);
    for (let n = 0; n < count; n++) {
      const leftTag = removed[n];
      const rightTag = added[n];
      rows.push([
        leftTag == null ? null : cell(sides[0][ai + n], commonTags.has(leftTag) && moved.has(leftTag) ? 'move' : 'del'),
        rightTag == null ? null : cell(sides[1][bi + n], commonTags.has(rightTag) && moved.has(rightTag) ? 'move' : 'add'),
      ]);
    }
  }

  for (const [i, j] of common) {
    gap(i, j);
    rows.push([cell(sides[0][i], ''), cell(sides[1][j], '')]);
    ai = i + 1;
    bi = j + 1;
  }
  gap(a.length, b.length);
  return rows;
}

// Find a longest common sequence of words; retain whitespace from each original.
export function wordDiff(left, right) {
  const sides = [left, right].map(text => (text || '').match(/\s+|\S+/g) || []);
  const words = sides.map(tokens => tokens.filter(token => token.trim()));
  const [a, b] = words;
  const common = [new Set(), new Set()];
  for (const [i, j] of lcs(a, b)) {
    common[0].add(i);
    common[1].add(j);
  }
  return sides.map((tokens, side) => {
    let index = 0;
    return tokens.map(text => ({text, mark: !text.trim() || common[side].has(index++) ? '' : side ? 'add' : 'del'}));
  });
}

function equal(a, b, numeric) {
  if (a == null || b == null) return a == null && b == null;
  if (!numeric) return a === b;
  if (/^[+-]?\d+$/.test(a) && /^[+-]?\d+$/.test(b)) return BigInt(a) === BigInt(b);
  return Number(a) === Number(b);
}

export function differences(a, b, facets) {
  const rows = [];
  function add(section, label, left, right, numeric = false) {
    rows.push({section, label, left, right, numeric, differs: !equal(left, right, numeric)});
  }
  function prompt(section, label, left, right, idx) {
    add(section, label, left, right);
    const row = rows.at(-1);
    row.assets = [a, b];
    row.units = row.assets.map(asset => section === 'segment' ? asset.prompt_units?.segments[idx] : asset.prompt_units?.[section]);
    row.tokens = [left, right].map((value, i) => unitTokens(row.units[i], value));
    row.tags = tagDiff(...row.tokens);
  }
  for (const key of ['model','steps','cfg','sampler','scheduler','seed','size','tool','tool_sha256','method','preset']) {
    add('settings', t(key), a.recipe?.[key], b.recipe?.[key], ['steps','cfg','seed'].includes(key));
  }
  add('settings', t('folder'), a.folder, b.folder);
  add('settings', t('status'), a.record_status && t(a.record_status), b.record_status && t(b.record_status));
  const loras = [a,b].map(item => new Map((item.recipe?.loras || []).map(lora => [lora.name, lora.weight])));
  for (const name of new Set(loras.flatMap(map => [...map.keys()]))) {
    const values = loras.map(map => map.has(name) ? map.get(name) ?? t('present') : null);
    add('settings', t('lora') + ' · ' + name, ...values, values.every(value => value == null || Number.isFinite(Number(value))));
  }
  for (const key of ['prompt','negative']) prompt(key, t(key === 'prompt' ? 'sharedPrompt' : key), a.recipe?.[key], b.recipe?.[key]);
  const maps = [a,b].map(item => new Map(item.segments.map(s => [s.idx,s])));
  for (const idx of [...new Set(maps.flatMap(map => [...map.keys()]))].sort((x,y) => x-y)) {
    const [x,y] = maps.map(map => map.get(idx));
    const first = rows.length;
    const prefix = segmentName(idx) + ' · ';
    if (!x || !y) add('segment', segmentName(idx), x && t('present'), y && t('present'));
    for (const key of ['start_s','end_s','seed']) add('segment', prefix + t(key), x?.[key], y?.[key], true);
    prompt('segment', prefix + t('prompt'), x?.prompt, y?.prompt, idx);
    for (const key of facetKeys({facets:{...x?.facets,...y?.facets}}, facets)) {
      add('segment', prefix + key, x?.facets[key], y?.facets[key]);
    }
    for (const row of rows.slice(first)) {
      row.segment = x ?? y;
      row.field = row.label.startsWith(prefix) ? row.label.slice(prefix.length) : row.label;
    }
  }
  for (const key of new Set([...Object.keys(a.metrics), ...Object.keys(b.metrics)])) {
    add('metrics', key, a.metrics[key], b.metrics[key], true);
    if (a.metrics[key] != null && b.metrics[key] != null) rows.at(-1).direction = Math.sign(b.metrics[key] - a.metrics[key]);
  }
  return rows;
}

export function changeSummary(rows) {
  const labels = rows.filter(row => row.differs).map(row => row.label);
  return labels.slice(0, 3).join(', ') + (labels.length > 3 ? '…' : '');
}
