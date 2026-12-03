import {api, metadata, mutate} from '../api.js';
import {t} from '../i18n.js';
import {button, el, hash, link, shortcuts, toast, localTime} from '../ui.js';
import {segmentName, facetKeys} from '../timeline.js';
import {transport} from '../transport.js';

function display(value) {
  if (value == null || value === '') return t('unknown');
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

function differences(a, b, facets) {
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

function diffTable(container, rows) {
  const toggle = el('input');
  toggle.type = 'checkbox';
  const label = el('label');
  label.append(toggle, t('showAll'));
  const table = el('table', null, 'diff-table');
  const header = table.createTHead().insertRow();
  header.append(el('th', t('settings')), el('th', t('left')), el('th', t('right')));
  const body = table.createTBody();
  function draw() {
    body.replaceChildren();
    for (const r of rows) {
      if (!r.differs && !toggle.checked) continue;
      const tr = body.insertRow();
      if (r.differs) tr.className = 'different';
      tr.append(el('th', r.label), el('td', display(r.left)), el('td', display(r.right)));
    }
    if (!body.rows.length) {
      const td = body.insertRow().insertCell();
      td.colSpan = 3;
      td.textContent = t('noDifferences');
    }
  }
  toggle.onchange = draw;
  draw();
  container.append(label, table);
}

function outcome(row, left = row.a_id) {
  if (row.winner === 'draw') return t('draw');
  return (row.winner === 'a' ? row.a_id : row.b_id) === left ? t('leftWins') : t('rightWins');
}

export async function render(container, params, signal) {
  container.className = 'compare';
  container.append(el('h1', t('compare')));
  if (!params.has('a') && !params.has('b')) {
    const rows = await api('comparisons');
    container.append(el('p', t('compareGuide')), el('h2', t('recentComparisons')));
    if (!rows.length) container.append(el('p', t('noComparisons')));
    for (const row of rows) {
      const p = el('p');
      p.append(link(row.a_path + ' / ' + row.b_path, hash('compare', {a: row.a_id, b: row.b_id})),
        ' · ', [localTime(row.created_at), outcome(row), row.changed].filter(Boolean).join(' · '));
      container.append(p);
    }
    return;
  }
  const ids = [params.get('a'), params.get('b')];
  if (ids.some(id => !/^[1-9][0-9]*$/.test(id)) || ids[0] === ids[1]) throw new Error();
  const [a, b, meta, comparisons] = await Promise.all([api('assets/' + ids[0]), api('assets/' + ids[1]), metadata,
    api('comparisons', {asset: ids[0]})]);
  if (signal.aborted) return;
  if (a.kind === 'still' || b.kind === 'still') throw new Error();
  const toggle = transport(container, [a, b], meta.facets, signal);
  const rows = differences(a, b, meta.facets);
  container.append(el('h2', t('settingsDiff')));
  diffTable(container, rows);
  const changed = el('input');
  const labels = rows.filter(row => row.differs).map(row => row.label);
  changed.value = labels.slice(0, 3).join(', ') + (labels.length > 3 ? '…' : '');
  const note = el('input');
  const fields = el('div', null, 'row');
  for (const [title, field] of [[t('whatChanged'), changed], [t('note'), note]]) {
    const label = el('label', title);
    label.append(field);
    fields.append(label);
  }
  const actions = el('div', null, 'row');
  const history = el('section');
  let busy = false;
  let pair = comparisons.filter(r => r.a_id === b.id || r.b_id === b.id);
  function drawHistory() {
    history.replaceChildren(el('h2', t('comparisonHistory')));
    if (!pair.length) history.append(el('p', t('noComparisons')));
    for (const row of pair) {
      const p = el('p', [localTime(row.created_at), outcome(row, a.id), row.changed, row.note].filter(Boolean).join(' · '));
      if (row === pair[0]) p.append(' ', button(t('undo'), () => record(null, row.id)));
      history.append(p);
    }
  }
  async function record(winner, undoId) {
    if (busy) return;
    busy = true;
    actions.inert = history.inert = true;
    try {
      if (undoId) await mutate('comparisons/' + undoId, 'DELETE');
      else await mutate('comparisons', 'POST', {a_id: a.id, b_id: b.id, changed: changed.value, winner, note: note.value});
      const fresh = await api('comparisons', {asset: a.id});
      pair = fresh.filter(r => r.a_id === b.id || r.b_id === b.id);
      if (!signal.aborted) { drawHistory(); toast(undoId ? t('undone') : t('saved')); }
    } catch {
      if (!signal.aborted) toast(t('error'));
    } finally {
      actions.inert = history.inert = busy = false;
    }
  }
  for (const [key, title, winner] of [['1', 'leftWins', 'a'], ['2', 'rightWins', 'b'], ['0', 'draw', 'draw']]) {
    actions.append(button(t(title), () => record(winner), key));
  }
  drawHistory();
  container.append(el('h2', t('judgment')), fields, actions, history);
  shortcuts(signal, key => {
    if (key === ' ') toggle();
    else if (key === '1') record('a');
    else if (key === '2') record('b');
    else if (key === '0') record('draw');
    else return false;
    return true;
  });
}
