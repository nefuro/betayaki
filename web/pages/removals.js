import {api, mutate, refreshMeta} from '../api.js';
import {restore} from '../prompt-removals.js';
import {t} from '../i18n.js';
import {segmentName} from '../timeline.js';
import {button, el, hash, link, localTime, reviewLink, toast} from '../ui.js';

export async function render(container, params, signal) {
  const [meta, rows] = await Promise.all([refreshMeta(), api('prompt-removals', params)]);
  if (signal.aborted) return;
  const subject = el('select');
  for (const name of ['', ...meta.subjects.filter(Boolean)]) {
    const option = el('option', name || t('all'));
    option.value = name;
    subject.append(option);
  }
  subject.value = params.get('subject') || '';
  const search = el('input');
  search.type = 'search';
  search.value = params.get('q') || '';
  const filters = el('div', null, 'row');
  for (const [field, key, title] of [[subject, 'subject', 'subject'], [search, 'q', 'searchParts']]) {
    const label = el('label', t(title));
    label.append(field);
    filters.append(label);
    field.onchange = () => {
      if (field.value) params.set(key, field.value);
      else params.delete(key);
      location.hash = hash('removals', params);
    };
  }
  container.append(el('h1', t('removedParts')), filters);
  const table = el('table');
  const header = table.createTHead().insertRow();
  for (const key of ['unitText','appliesTo','prompt','unitDomain','removedFrom','removalDate','note','restore']) {
    header.append(el('th', t(key)));
  }
  const body = table.createTBody();
  const empty = el('p', t('noRemovedParts'));
  function count() {
    empty.hidden = Boolean(body.rows.length);
    table.hidden = !body.rows.length;
  }
  for (const row of rows) {
    const tr = body.insertRow();
    const source = row.field === 'segment' ? segmentName(row.segment_idx) : t(row.field);
    const note = el('input');
    note.value = row.note || '';
    note.maxLength = 500;
    note.setAttribute('aria-label', t('note') + ' · ' + row.text);
    note.onchange = async () => {
      try {
        await mutate('prompt-removals/' + row.id, 'PATCH', {note: note.value || null});
      } catch { toast(t('error')); }
    };
    const original = el('div', row.text);
    if (row.translation) original.append(el('div', row.translation, 'unit-translation'));
    for (const value of [original, row.scope === 'all' ? t('allSubjects') : t('thisSubjectOnly', {subject: row.subject}),
      t(row.negative ? 'negativePolarity' : 'positivePrompt'), t(row.domain === 'music' ? 'track' : 'visualMarks'),
      row.asset ? link(source + ' · ' + row.asset.relpath, reviewLink({}, row.asset.id)) : source,
      localTime(row.created_at), note, button(t('restore'), async () => {
        try {
          await restore([row]);
          const neighbor = tr.nextElementSibling || tr.previousElementSibling;
          tr.remove();
          count();
          (neighbor?.querySelector('button') || subject).focus();
          await refreshMeta();
        } catch { toast(t('error')); }
      })]) tr.insertCell().append(value);
  }
  count();
  const scroll = el('div', null, 'removals-table');
  scroll.append(table);
  container.append(scroll, empty);
}
