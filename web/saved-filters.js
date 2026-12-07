import * as prefs from './prefs.js';
import {api, mutate} from './api.js';
import {t} from './i18n.js';
import {button, deleteControl, el, hash, link, toast} from './ui.js';
import {filterName} from './filter-names.js';

export function savedFilters(meta, saved, marks, signal) {
  const group = el('span', null, 'saved-filters');
  const menu = el('div', null, 'saved-menu');
  const actions = el('span', null, 'row');
  const toggle = button('', () => open(menu.hidden));
  toggle.setAttribute('aria-controls', 'saved-menu');
  menu.id = 'saved-menu';
  menu.hidden = true;
  group.append(toggle, menu, actions);
  let rows = meta.filters;

  const panel = el('aside', null, 'filter-panel');
  panel.id = 'filter-panel';
  panel.setAttribute('aria-label', t('filterBar'));
  const heading = el('div', null, 'panel-tools');
  const find = el('input');
  find.type = 'search';
  find.placeholder = t('searchNames');
  find.setAttribute('aria-label', find.placeholder);
  const count = el('output');
  const entries = el('div', null, 'panel-entries');
  const narrow = matchMedia('(max-width: 899px)');
  let overlay = false;
  const visibility = button('▤', () => {
    if (narrow.matches) overlay = !overlay;
    else prefs.set('filterBar', panel.hidden ? 'shown' : 'hidden');
    showPanel();
    if (overlay) find.focus();
  });
  visibility.title = t('filterBar');
  visibility.setAttribute('aria-label', visibility.title);
  visibility.setAttribute('aria-controls', panel.id);
  function closeOverlay() {
    overlay = false;
    showPanel();
    visibility.focus();
  }
  const close = button('×', closeOverlay);
  close.setAttribute('aria-label', t('closePanel'));
  heading.append(find, count, close);
  panel.append(heading, entries);
  function showPanel() {
    visibility.hidden = !rows.some(row => row.on_bar);
    panel.hidden = visibility.hidden || (narrow.matches ? !overlay : prefs.get('filterBar') === 'hidden');
    visibility.setAttribute('aria-expanded', String(!panel.hidden));
  }
  prefs.subscribe('filterBar', showPanel, signal);
  narrow.addEventListener('change', () => { overlay = false; showPanel(); }, {signal});
  function drawPanel() {
    const term = find.value.trim().toLocaleLowerCase();
    const buttons = rows.filter(row => row.on_bar && row.name.toLocaleLowerCase().includes(term)).map(row => {
      const item = button(row.name, () => {
        recordUse(row);
        if (overlay) closeOverlay();
        location.hash = target(row);
      });
      describe(item, row);
      item.tabIndex = -1;
      return item;
    });
    if (buttons.length) buttons[0].tabIndex = 0;
    entries.replaceChildren(...buttons);
    entries.scrollTop = 0;
    count.value = buttons.length;
  }
  find.oninput = drawPanel;
  entries.onfocusin = event => {
    entries.querySelector('[tabindex="0"]').tabIndex = -1;
    event.target.tabIndex = 0;
  };
  entries.onkeydown = event => {
    if (!['ArrowUp', 'ArrowDown'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'ArrowUp' ? event.target.previousElementSibling : event.target.nextElementSibling;
    next?.focus();
  };
  panel.onkeydown = event => {
    if (overlay && event.key === 'Escape') closeOverlay();
  };

  const search = el('input');
  search.type = 'search';
  search.placeholder = t('searchNames');
  search.setAttribute('aria-label', search.placeholder);
  const sort = el('select');
  sort.setAttribute('aria-label', t('sortOrder'));
  for (const key of ['manualOrder', 'nameOrder', 'recentlyUsed']) sort.add(new Option(t(key), key));
  const list = el('div');
  const tools = el('div', null, 'saved-tools');
  tools.append(search, sort);
  menu.append(tools, list);
  let matches = [], limit = 40;
  search.oninput = sort.onchange = () => { limit = 40; drawList(); menu.scrollTop = 0; };
  function positionMenu() {
    if (menu.hidden) return;
    const rect = toggle.getBoundingClientRect();
    menu.style.left = Math.max(4, Math.min(rect.left, innerWidth - menu.offsetWidth - 4)) + 'px';
    const below = innerHeight - rect.bottom - 4;
    const above = rect.top - 4;
    const upward = above > below;
    menu.style.maxHeight = Math.max(0, Math.min(innerHeight * 0.7, upward ? above : below)) + 'px';
    menu.style.top = (upward ? rect.top - menu.offsetHeight : rect.bottom) + 'px';
  }
  window.addEventListener('resize', positionMenu, {signal});
  window.addEventListener('scroll', positionMenu, {capture: true, signal});
  function open(show) {
    menu.hidden = !show;
    toggle.setAttribute('aria-expanded', String(show));
    if (show) {
      search.value = '';
      limit = 40;
      drawList();
      positionMenu();
      search.focus();
    }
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
  function describe(item, row) {
    item.title = row.name + '\n' + filterName(row.query, marks, Infinity);
    if (String(row.id) === saved) {
      item.setAttribute('aria-current', 'true');
      if (row.query !== meta.query) item.replaceChildren(el('span', row.name), ' •');
    }
  }
  function recordUse(row) {
    mutate('filters/' + row.id + '/use', 'POST', {}).then(result => {
      if (!signal.aborted) row.last_used_at = result.last_used_at;
    }).catch(() => {});
  }
  function applyLink(row) {
    const a = link(row.name, target(row));
    describe(a, row);
    a.onclick = () => {
      recordUse(row);
      open(false);
    };
    return a;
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
  function nameField(host, name, submit, cancel, create = false) {
    const input = el('input');
    input.maxLength = 60;
    input.value = name;
    input.setAttribute('aria-label', t('filterName'));
    input.placeholder = create ? filterName(meta.query, marks) : t('filterName');
    const pin = el('input');
    pin.type = 'checkbox';
    pin.checked = true;
    const label = el('label', t('showOnBar'));
    label.prepend(pin);
    const confirm = button(t('confirm'), async () => {
      if ((!create && !input.value.trim()) || confirm.disabled) return;
      confirm.disabled = true;
      try { await submit(input.value.trim(), pin.checked); }
      catch (error) { report(error); input.focus(); }
      finally { confirm.disabled = false; }
    });
    input.onkeydown = event => {
      if (event.key === 'Enter') { event.preventDefault(); confirm.click(); }
      if (event.key === 'Escape' && menu.hidden) { event.preventDefault(); cancel(); }
    };
    host.replaceChildren(input, ...(create ? [label] : []), confirm, button(t('cancelDelete'), cancel));
    input.focus();
    input.select();
  }
  function draw() {
    const current = rows.find(row => String(row.id) === saved);
    const modified = current && current.query !== meta.query;
    toggle.textContent = t('savedFilters');
    toggle.title = t('savedFilters');
    toggle.setAttribute('aria-expanded', String(!menu.hidden));
    if (modified) toggle.append(el('small', ' • ' + t('filterModified')));
    const create = button(t(modified ? 'saveFilterAs' : 'saveFilter'), () => {
      open(false);
      nameField(actions, '', (name, on_bar) => write(null, 'POST',
        {name: name || filterName(meta.query, marks), auto_name: !name, on_bar, query: meta.query}, true),
        () => { draw(); actions.lastChild.focus(); }, true);
    });
    actions.replaceChildren();
    if (modified) actions.append(button(t('updateFilter', current),
      () => write(current, 'PATCH', {query: meta.query}, true).catch(report)));
    create.disabled = Boolean(current && !modified);
    actions.append(create);
    showPanel();
    drawPanel();
    if (!menu.hidden) drawList();
  }
  menu.onkeydown = event => {
    const active = document.activeElement;
    if (active !== search && !active.matches('.saved-entry a')) return;
    if (event.key === 'Enter' && active === search) {
      event.preventDefault();
      list.querySelector('a')?.click();
    }
    if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
    event.preventDefault();
    const index = matches.findIndex(row => String(row.id) === active.parentElement?.dataset.id);
    const next = Math.max(0, Math.min(matches.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)));
    if (next >= limit) { limit += 40; drawList(); }
    list.children[next]?.querySelector('a')?.focus();
  };
  function drawList() {
    const term = search.value.trim().toLocaleLowerCase();
    matches = rows.filter(row => row.name.toLocaleLowerCase().includes(term));
    if (sort.value === 'nameOrder') matches.sort((a,b) => a.name.localeCompare(b.name, document.documentElement.lang));
    if (sort.value === 'recentlyUsed') matches.sort((a,b) => (b.last_used_at || '').localeCompare(a.last_used_at || ''));
    list.replaceChildren();
    if (!matches.length) list.append(el('small', t('noSavedFilters')));
    for (const row of matches.slice(0, limit)) {
      const entry = el('div', null, 'saved-entry');
      entry.dataset.id = row.id;
      const apply = applyLink(row);
      const pin = el('input');
      pin.type = 'checkbox';
      pin.checked = Boolean(row.on_bar);
      pin.title = t('showOnBar');
      pin.setAttribute('aria-label', pin.title + ' · ' + row.name);
      pin.onchange = () => write(row, 'PATCH', {on_bar: pin.checked}).catch(error => {
        pin.checked = Boolean(row.on_bar);
        report(error);
      });
      const rename = button(t('renameFilter'), () => nameField(entry, row.name,
        name => write(row, 'PATCH', {name}), () => { draw(); menu.querySelector('[data-id="' + row.id + '"] a').focus(); }));
      const membership = el('label', t('showOnBar'));
      membership.prepend(pin);
      entry.append(apply, membership, rename);
      for (const [step, glyph, label] of [[-1, '↑', 'moveUp'], [1, '↓', 'moveDown']]) {
        if (sort.value !== 'manualOrder') break;
        const position = row.position + step;
        const move = button(glyph, () => write(row, 'PATCH', {position}).catch(report));
        move.title = t(label);
        move.setAttribute('aria-label', move.title);
        move.disabled = position < 0 || position >= rows.length;
        entry.append(move);
      }
      entry.append(deleteControl('×', t('confirmRemove'), () => write(row, 'DELETE'), t('delete')));
      list.append(entry);
    }
    if (matches.length > limit) list.append(button(t('more'), () => {
      const next = limit;
      limit += 40;
      drawList();
      list.children[next]?.querySelector('a')?.focus();
    }));
  }
  draw();
  return {group, panel, visibility};
}
