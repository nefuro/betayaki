import {api, mutate, refreshMeta} from '../api.js';
import {t} from '../i18n.js';
import {button, el, toast} from '../ui.js';

export function backupTime(meta) {
  return t('lastBackup', {time: meta.newest_backup ? new Date(meta.newest_backup * 1000).toLocaleString() : t('noBackup')});
}

export async function render(container, params, signal) {
  const [items, moves, meta] = await Promise.all(['unresolved','moves','meta'].map(path => api(path, {}, {signal})));
  if (signal.aborted) return;
  container.replaceChildren(el('h1', t('unresolved')), el('p', backupTime(meta)), el('h2', t('decisions')));
  function action(label, path, method, data, confirm = false) {
    const control = button(t(label), async () => {
      if (confirm) {
        confirm = false;
        control.textContent = t('confirmRemove');
        return;
      }
      control.disabled = true;
      try {
        await mutate(path, method, data);
        await refreshMeta();
        window.dispatchEvent(new Event('hashchange'));
      } catch {
        control.disabled = false;
        toast(t('error'));
      }
    });
    return control;
  }
  if (!items.length) container.append(el('p', t('empty')));
  for (const item of items) {
    const block = el('article');
    block.append(el('h3', item.root + '/' + item.relpath));
    for (const candidate of item.candidates) {
      const row = el('p');
      const image = el('img');
      image.src = new URL('../../thumb/' + candidate.id, import.meta.url);
      image.alt = '';
      image.width = 72;
      row.append(image, ' ' + candidate.root + '/' + candidate.relpath + ' \u00b7 ' +
        candidate.signals.map(s => t(s)).join(', ') + ' ',
        action('linkFile', 'unresolved/' + item.id + '/link', 'POST', {candidate_id: candidate.id}));
      block.append(row);
    }
    block.append(action('gone', 'unresolved/' + item.id + '/gone', 'POST', {}),
      action('removeAsset', 'assets/' + item.id, 'DELETE', {}, true));
    container.append(block);
  }
  container.append(el('h2', t('recentMoves')));
  for (const move of moves) {
    const row = el('p', move.from_root + '/' + move.from_relpath + ' \u2192 ' + move.to_root + '/' +
      move.to_relpath + ' \u00b7 ' + t(move.method) + ' \u00b7 ' + move.moved_at + ' ');
    if (move.undone_at) row.append(t('moveUndone'));
    else if (move.survivor_id) row.append(action('undo', 'moves/' + move.id + '/undo', 'POST', {}));
    container.append(row);
  }
}
