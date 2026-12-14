import {translationView} from '../translations.js';
import {onChange, seed} from '../prompt-removals.js';
import {removedText, cleanedCopy} from '../prompt-units.js';
import * as prefs from '../prefs.js';
import {positionLabel, positionText, savedComparison} from '../player-position.js';
import {api, metadata, mutate} from '../api.js';
import {t} from '../i18n.js';
import {button, copyButton, el, hash, link, shortcuts, toast, localTime} from '../ui.js';
import {differences, changeSummary} from '../comparison-diff.js';
import {transport} from '../transport.js';

function display(value) {
  if (value == null || value === '') return t('unknown');
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

function diffTable(container, rows, signal) {
  const toggle = el('input');
  toggle.type = 'checkbox';
  const label = el('label');
  label.append(toggle, t('showAll'));
  const table = el('table', null, 'diff-table');
  const header = table.createTHead().insertRow();
  header.append(el('th', t('settings')));
  for (const side of ['a', 'b']) header.appendChild(el('th')).append(positionLabel(side, 'side'));
  const body = table.createTBody();
  function draw() {
    body.replaceChildren();
    for (const r of rows) {
      if (!r.differs && !toggle.checked) continue;
      const tr = body.insertRow();
      if (r.differs) tr.className = 'different';
      tr.append(el('th', r.label));
      for (const [i, value] of [r.left, r.right].entries()) {
        const cell = el('td', display(value));
        if (r.tags && value) {
          const name = t(i ? 'sideCompared' : 'sideUnderReview', {name: r.label});
          if (r.units[i]) cell.replaceChildren(removedText(r.units[i], r.assets[i], r.section === 'negative'));
          const context = {asset: r.assets[i], field: r.section, segment: r.segment?.idx, signal};
          cell.append(' ', copyButton(value, name), cleanedCopy(r.units[i], context, name, false));
        }
        tr.append(cell);
      }
    }
    if (!body.rows.length) {
      const td = body.insertRow().insertCell();
      td.colSpan = 3;
      td.textContent = t('noDifferences');
    }
  }
  onChange(draw, signal);
  toggle.onchange = draw;
  draw();
  container.append(label, table);
}

function winnerFor(row, first) {
  if (row.winner === 'draw') return 'draw';
  return (row.winner === 'a' ? row.a_id : row.b_id) === first ? 'a' : 'b';
}

export async function render(container, params, signal) {
  container.className = 'compare';
  container.append(el('h1', t('compare')));
  if (!params.has('a') && !params.has('b')) {
    const rows = await api('comparisons');
    if (signal.aborted) return;
    container.append(el('p', t('compareGuide')), el('h2', t('recentComparisons')));
    if (!rows.length) container.append(el('p', t('noComparisons')));
    const pending = new Map();
    for (const row of rows) {
      const p = el('p');
      const outcome = el('span');
      let portrait = row.a_width > 0 && row.a_height > 0 ? row.a_height > row.a_width : null;
      function describe(mode) {
        if (row.winner === 'draw') outcome.textContent = t('draw');
        else if (mode === 'auto-portrait' || (mode === 'auto-landscape' && portrait === null)) {
          // This list has no player area to measure.
          outcome.textContent = t('winningVideo', {path: row.winner === 'a' ? row.a_path : row.b_path});
        } else {
          outcome.textContent = positionText(row.winner, 'wins', mode === 'side-by-side' ||
            (mode === 'auto-landscape' && portrait));
        }
      }
      describe(prefs.get('compareArrangement'));
      prefs.subscribe('compareArrangement', describe, signal);
      if (row.winner !== 'draw' && portrait === null) {
        if (!pending.has(row.a_id)) pending.set(row.a_id, []);
        pending.get(row.a_id).push(value => {
          portrait = value;
          describe(prefs.get('compareArrangement'));
        });
      }
      p.append(link(row.a_path + ' / ' + row.b_path, hash('compare', {a: row.a_id, b: row.b_id})),
        ' · ', localTime(row.created_at), ' · ', outcome);
      if (row.changed) p.append(' · ' + row.changed);
      container.append(p);
    }
    // Old records may have no dimensions. Read metadata once per distinct first video.
    for (const [id, entries] of pending) {
      const media = el('video');
      media.preload = 'metadata';
      function release() {
        signal.removeEventListener('abort', release);
        media.removeAttribute('src');
        media.load();
      }
      media.onloadedmetadata = () => {
        for (const update of entries) update(media.videoHeight > media.videoWidth);
        release();
      };
      media.src = new URL('../../media/' + id, import.meta.url);
      signal.addEventListener('abort', release, {once: true});
    }
    return;
  }
  const ids = [params.get('a'), params.get('b')];
  if (ids.some(id => !/^[1-9][0-9]*$/.test(id)) || ids[0] === ids[1]) throw new Error();
  const [a, b, meta, comparisons] = await Promise.all([api('assets/' + ids[0]), api('assets/' + ids[1]), metadata,
    api('comparisons', {asset: ids[0]})]);
  if (signal.aborted) return;
  if (a.kind === 'still' || b.kind === 'still') throw new Error();
  seed(a);
  seed(b);
  const rows = differences(a, b, meta.facets);
  const view = translationView([], signal, meta.translation);
  const toggle = transport(container, [a, b], meta.facets, signal, rows, null, view?.pair([a.id, b.id], signal));
  container.append(el('h2', t('settingsDiff')));
  diffTable(container, rows, signal);
  const changed = el('input');
  changed.value = changeSummary(rows);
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
      const p = el('p', localTime(row.created_at) + ' · ');
      p.append(positionLabel(winnerFor(row, a.id), 'wins'));
      for (const detail of [row.changed, row.note]) if (detail) p.append(' · ' + detail);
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
      if (!signal.aborted) { drawHistory(); toast(undoId ? t('undone') : savedComparison(winner)); }
    } catch {
      if (!signal.aborted) toast(t('error'));
    } finally {
      actions.inert = history.inert = busy = false;
    }
  }
  for (const [key, winner] of [['1', 'a'], ['2', 'b'], ['0', 'draw']]) {
    const action = button('', () => record(winner), key);
    action.prepend(positionLabel(winner, 'better'));
    actions.append(action);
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
