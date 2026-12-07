import {api} from '../api.js';
import {t} from '../i18n.js';
import {canUndo, judge, undo} from '../judgments.js';
import {badge, markOptions, button, el, filters, hash, link, number, reviewLink, shortcuts} from '../ui.js';
import {savedFilters} from '../saved-filters.js';

export async function render(container, params, signal) {
  const saved = params.get('saved');
  params = filters(params);
  const meta = await api('meta', params, {signal});
  if (signal.aborted) return;
  if (Object.values(meta.counts).every(count => count === 0)) {
    container.append(savedFilters(meta, saved, signal), el('p', t('emptyRoot')), el('p', t('emptyImport')));
    return;
  }
  const form = el('form', null, 'filters');
  const kinds = el('div', null, 'segmented');
  kinds.setAttribute('role', 'group');
  kinds.setAttribute('aria-label', t('kind'));
  function change(key, value) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === 'subject' || key === 'root') next.delete('folder');
    return browseHash(next);
  }
  function browseHash(next) {
    if (saved) next.set('saved', saved);
    return hash('browse', next);
  }
  for (const kind of ['', 'still', 'clip', 'longform']) {
    const a = link(kind ? t(kind) : t('all'), change('kind', kind));
    if ((params.get('kind') || '') === kind) a.setAttribute('aria-current', 'true');
    kinds.append(a);
  }
  form.append(kinds);
  function select(key, title, choices) {
    const label = el('label', title);
    const field = el('select');
    field.add(new Option(t('all'), ''));
    for (const [value, name] of choices) field.add(new Option(name, value));
    field.value = params.get(key) || '';
    field.onchange = () => { location.hash = change(key, field.value); };
    label.append(field);
    form.append(label);
    return field;
  }
  if (meta.roots.length > 1) select('root', t('root'), meta.roots.map(r => [r,r]));
  select('subject', t('subject'), meta.subjects.filter(Boolean).map(s => [s, s]));
  const folder = select('folder', t('folder'), []);
  function showFolders(rows) {
    folder.parentElement.hidden = rows.length < 2;
    folder.options.length = 1;
    for (const row of rows) folder.add(new Option(row.folder + ' (' + number(row.count) + ')', row.folder));
    folder.value = params.get('folder') || '';
  }
  showFolders(meta.folders);
  const review = select('reviewed', t('review'), [['yes', t('reviewed')], ['no', t('pending')]]);
  if (meta.missing || params.has('missing')) review.add(new Option(t('missing') + ' (' + number(meta.missing) + ')', 'missing'));
  if (params.get('missing') === 'only') review.value = 'missing';
  review.onchange = () => {
    const next = new URLSearchParams(params);
    next.delete('reviewed');
    next.delete('missing');
    if (review.value === 'missing') next.set('missing', 'only');
    else if (review.value) next.set('reviewed', review.value);
    location.hash = browseHash(next);
  };
  const marks = await api('reasons', {}, {signal});
  markOptions(select('reason', t('reason'), []), marks, params.get('reason'));
  select('status', t('status'), ['full', 'partial', 'unknown'].map(s => [s, t(s)]));
  const search = el('input');
  search.type = 'search';
  search.placeholder = t('search');
  search.setAttribute('aria-label', t('search'));
  search.value = params.get('q') || '';
  form.onsubmit = e => { e.preventDefault(); location.hash = change('q', search.value); };
  search.onsearch = () => { location.hash = change('q', search.value); };
  const size = el('input');
  size.type = 'range';
  size.min = 72;
  size.max = 280;
  size.value = localStorage.getItem('cellSize') || 144;
  const grid = el('div', null, 'grid');
  const resize = () => grid.style.setProperty('--cell', size.value + 'px');
  size.oninput = () => { resize(); localStorage.setItem('cellSize', size.value); };
  resize();
  const sizing = el('label', t('cellSize'));
  sizing.append(size);
  const count = el('output');
  form.append(search, savedFilters(meta, saved, signal), sizing, count);
  const chips = el('div', null, 'chips filters-active');
  const labels = {q: 'search', reviewed: 'review', passed: 'review', missing: 'review'};
  for (const [key, value] of params) {
    const title = t(Object.hasOwn(labels, key) ? labels[key] : key);
    let display = value;
    if (key === 'reason') display = marks.find(r => r.code === value)?.label || value;
    if (key === 'kind' || key === 'status') display = t(value);
    if (key === 'missing') display = t('missing');
    if (key === 'reviewed') display = value === 'yes' ? t('reviewed') : t('pending');
    if (key === 'passed') display = value === '1' ? t('pass') : t('fail');
    if (key === 'cohort') display = t(value === 'conditions' ? 'conditionsScope' : 'independent');
    if (key === 'polarity') display = t(value === '1' ? 'negative_tag' : 'tag');
    chips.append(link(t('removeFilter', {title, value: display}), change(key, '')));
  }
  const more = button(t('more'), load);
  const empty = el('p', t('empty'));
  empty.hidden = true;
  container.append(form, chips, grid, empty, more);
  let after, total;
  const observer = new IntersectionObserver(entries => {
    if (entries.some(e => e.isIntersecting)) load();
  }, {rootMargin: '250px'});
  signal.addEventListener('abort', () => observer.disconnect(), {once: true});
  window.addEventListener('scroll', () => {
    if (after && more.getBoundingClientRect().top < innerHeight + 250) load();
  }, {signal, passive: true});

  function updateTotal() {
    count.value = t('matches', {count: number(total)});
    empty.hidden = total !== 0;
  }
  function mark(cell, asset, passed) {
    const state = passed == null ? 'pending' : passed ? 'pass' : 'fail';
    cell.dataset.mark = state;
    cell.setAttribute('aria-label', asset.relpath + ' · ' + t(state));
  }
  const byCell = new WeakMap();
  function card(asset) {
    const cell = link('', reviewLink(params, asset.id));
    byCell.set(cell, asset);
    cell.tabIndex = grid.childElementCount ? -1 : 0;
    const image = el('img');
    image.alt = '';
    image.loading = 'lazy';
    image.onerror = async () => {
      try {
        const response = await fetch(asset.thumbnail_url, {method:'HEAD', cache:'no-store', signal});
        if (response.status === 404 && cell.parentNode === grid) {
          cell.remove();
          if (grid.firstChild && !grid.querySelector('[tabindex="0"]')) grid.firstChild.tabIndex = 0;
          total--;
          updateTotal();
          return;
        }
      } catch { /* Keep the placeholder for an unavailable thumbnail. */ }
      image.replaceWith(el('span', t('noPreview'), 'placeholder'));
    };
    if (asset.missing_since) cell.append(el('span', asset.relpath, 'placeholder'));
    else {
      image.src = asset.thumbnail_url;
      cell.append(image);
    }
    if (asset.kind !== 'still') {
      const seconds = Math.floor(asset.duration_s || 0);
      const duration = asset.duration_s == null ? '' : Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
      const glyph = el('span', (asset.kind === 'clip' ? '▶ ' : '▤ ') + duration, 'glyph');
      glyph.title = t(asset.kind);
      cell.append(glyph);
    }
    const caption = el('span', asset.relpath.split('/').pop(), 'caption');
    if (asset.latest_verdict) caption.append(badge(asset.latest_verdict));
    if (asset.model) caption.append(el('small', asset.model));
    cell.append(caption);
    mark(cell, asset, asset.latest_verdict?.passed);
    grid.append(cell);
  }
  async function load() {
    if (signal.aborted || more.disabled || after === null) return;
    more.disabled = true;
    observer.disconnect();
    try {
      const query = new URLSearchParams(params);
      if (after) query.set('after', after);
      const data = await api('assets', query);
      if (signal.aborted) return;
      if ('total' in data) { total = data.total; updateTotal(); }
      data.items.forEach(card);
      after = data.next;
      more.hidden = !after;
      if (after) observer.observe(more);
    } catch {
      more.textContent = t('retry');
    } finally {
      more.disabled = false;
    }
  }
  grid.onfocusin = e => {
    const old = grid.querySelector('[tabindex="0"]');
    if (old) old.tabIndex = -1;
    e.target.tabIndex = 0;
  };
  shortcuts(signal, (key, cell) => {
    if (key === 'u' && canUndo()) { undo(); return true; }
    const asset = byCell.get(cell);
    if (!asset) return false;
    if (key === '1' || key === '2') {
      const passed = key === '1';
      judge(asset.id, params, {passed}, async () => {
        if (signal.aborted) return;
        cell.querySelector('.caption .badge')?.remove();
        cell.querySelector('.caption').append(badge({passed}));
        mark(cell, asset, passed);
        if (params.has('reason') || params.get('reviewed') === 'no' || (params.has('passed') && params.get('passed') !== String(+passed))) {
          const next = cell.nextElementSibling || cell.previousElementSibling;
          cell.remove();
          next?.focus();
          total--;
          updateTotal();
          if (!grid.childElementCount && after) load();
        }
        if (['reviewed','passed','reason','day'].some(key => params.has(key))) {
          const refreshed = await api('meta', params);
          if (!signal.aborted) showFolders(refreshed.folders);
        }
      });
      return true;
    }
    const columns = getComputedStyle(grid).gridTemplateColumns.split(' ').length;
    const offset = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columns, ArrowDown: columns}[key];
    if (!offset) return false;
    const index = Array.prototype.indexOf.call(grid.children, cell) + offset;
    if (index >= grid.childElementCount && after) load().then(() => grid.children[index]?.focus());
    else grid.children[index]?.focus();
    return true;
  });
  await load();
}
