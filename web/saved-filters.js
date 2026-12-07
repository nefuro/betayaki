import {api, mutate} from './api.js';
import {t} from './i18n.js';
import {button, deleteControl, el, hash, link, toast} from './ui.js';

export function savedFilters(meta, saved, signal) {
  const group = el('span', null, 'saved-filters');
  const menu = el('div', null, 'saved-menu');
  const actions = el('span', null, 'row');
  const toggle = button('', () => open(menu.hidden));
  toggle.setAttribute('aria-controls', 'saved-menu');
  menu.id = 'saved-menu';
  menu.hidden = true;
  group.append(toggle, menu, actions);
  let rows = meta.filters;

  function open(show) {
    menu.hidden = !show;
    toggle.setAttribute('aria-expanded', String(show));
    if (show) menu.querySelector('a')?.focus();
  }
  group.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !menu.hidden) {
      event.preventDefault();
      open(false);
      toggle.focus();
    }
  });
  document.addEventListener('pointerdown', event => {
    if (!group.contains(event.target)) open(false);
  }, {signal});

  function target(row) {
    const params = new URLSearchParams(row.query);
    params.set('saved', row.id);
    return hash('browse', params);
  }
  async function write(row, method, data, apply = false) {
    const result = await mutate(row ? 'filters/' + row.id : 'filters', method, data);
    if (signal.aborted) return;
    if (method === 'DELETE' && String(row.id) === saved) {
      location.hash = hash('browse', new URLSearchParams(meta.query));
      return;
    }
    if (apply && target(result) !== location.hash) {
      location.hash = target(result);
      return;
    }
    rows = await api('filters', {}, {signal});
    draw();
    if (menu.hidden) toggle.focus();
    else (menu.querySelector('[data-id="' + row.id + '"] a') || menu.querySelector('a') || toggle).focus();
  }
  function report(error) { if (!signal.aborted) toast(t(error.reason || 'error')); }
  function nameField(host, name, submit, cancel) {
    const input = el('input');
    input.maxLength = 60;
    input.value = name;
    input.setAttribute('aria-label', t('filterName'));
    input.placeholder = t('filterName');
    const confirm = button(t('confirm'), async () => {
      if (!input.value.trim() || confirm.disabled) return;
      confirm.disabled = true;
      try { await submit(input.value); }
      catch (error) { report(error); input.focus(); }
      finally { confirm.disabled = false; }
    });
    input.onkeydown = event => {
      if (event.key === 'Enter') { event.preventDefault(); confirm.click(); }
      if (event.key === 'Escape' && menu.hidden) { event.preventDefault(); cancel(); }
    };
    host.replaceChildren(input, confirm, button(t('cancelDelete'), cancel));
    input.focus();
    input.select();
  }
  function draw() {
    const current = rows.find(row => String(row.id) === saved);
    const modified = current && current.query !== meta.query;
    toggle.textContent = current?.name || t('savedFilters');
    toggle.title = t('savedFilters');
    toggle.setAttribute('aria-expanded', String(!menu.hidden));
    if (modified) toggle.append(el('small', ' • ' + t('filterModified')));
    const create = button(t(modified ? 'saveFilterAs' : 'saveFilter'), () => {
      open(false);
      nameField(actions, '', name => write(null, 'POST', {name, query: meta.query}, true),
        () => { draw(); actions.lastChild.focus(); });
    });
    actions.replaceChildren();
    if (modified) actions.append(button(t('updateFilter', current),
      () => write(current, 'PATCH', {query: meta.query}, true).catch(report)));
    create.disabled = Boolean(current && !modified);
    actions.append(create);
    menu.replaceChildren();
    if (!rows.length) menu.append(el('small', t('noSavedFilters')));
    for (const row of rows) {
      const entry = el('div', null, 'saved-entry');
      entry.dataset.id = row.id;
      const apply = link(row.name, target(row));
      apply.onclick = () => { open(false); toggle.focus(); };
      const rename = button(t('renameFilter'), () => nameField(entry, row.name,
        name => write(row, 'PATCH', {name}), () => { draw(); menu.querySelector('[data-id="' + row.id + '"] a').focus(); }));
      entry.append(apply, rename);
      for (const [step, glyph, label] of [[-1, '↑', 'moveUp'], [1, '↓', 'moveDown']]) {
        const position = row.position + step;
        const move = button(glyph, () => write(row, 'PATCH', {position}).catch(report));
        move.title = t(label);
        move.setAttribute('aria-label', move.title);
        move.disabled = position < 0 || position >= rows.length;
        entry.append(move);
      }
      entry.append(deleteControl('×', t('confirmRemove'), () => write(row, 'DELETE'), t('delete')));
      menu.append(entry);
    }
  }
  draw();
  return group;
}
