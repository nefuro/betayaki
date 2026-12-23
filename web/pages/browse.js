import {arrow, defaultDirection, keys, writeOrder} from '../browse-order.js';
import * as prefs from '../prefs.js';
import {api} from '../api.js';
import {t} from '../i18n.js';
import {canUndo, judge, rejectChoices, undo} from '../judgments.js';
import {badge, clock, markOptions, button, el, filters, hash, link, number, reviewLink, shortcuts, toast} from '../ui.js';
import {panelDivider} from '../divider.js';
import {savedFilters} from '../saved-filters.js';
import {filterLabels} from '../filter-names.js';

export function configureReviewFilter(review, params, browseHash) {
  if (params.get('missing') === 'only') review.value = 'missing';
  if (params.get('outcome') === 'reject') review.value = 'reject';
  const passed = params.get('passed');
  if (passed === '1' || passed === '0') review.value = passed;
  review.onchange = () => {
    const next = new URLSearchParams(params);
    for (const key of ['reviewed', 'passed', 'outcome', 'missing']) next.delete(key);
    if (review.value === 'missing') next.set('missing', 'only');
    else if (review.value === 'reject') next.set('outcome', 'reject');
    else if (review.value === '1' || review.value === '0') next.set('passed', review.value);
    else if (review.value) next.set('reviewed', review.value);
    location.hash = browseHash(next);
  };
}

export async function render(container, params, signal) {
  const saved = params.get('saved');
  params = filters(params);
  const meta = await api('meta', params, {signal});
  if (signal.aborted) return;
  const marks = await api('reasons', {domain:'all'}, {signal});
  if (signal.aborted) return;
  const attributes = await api('attributes', {}, {signal});
  if (signal.aborted) return;
  const {group, panel, visibility} = savedFilters(meta, saved, marks, signal);
  container.className = 'browse-layout';
  const content = el('div', null, 'browse-content');
  const divider = panelDivider(container, signal, {
    side: 'left', min: 160, maximum: () => innerWidth * 0.4, initial: 220, storageKey: 'filterPanelWidth'
  });
  container.append(panel, divider, content);
  const form = el('form', null, 'filters');
  form.append(visibility);
  if (Object.values(meta.counts).every(count => count === 0)) {
    form.append(group);
    content.append(form);
    if (meta.can_manage_roots) content.append(link(t('libraryFolders'), hash('settings')));
    else content.append(el('p', t('emptyRoot')), el('p', t('emptyImport')));
    return;
  }
  const kinds = el('div', null, 'segmented');
  kinds.setAttribute('role', 'group');
  kinds.setAttribute('aria-label', t('kind'));
  function change(key, value) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === 'kind' && (value === 'track') !== (params.get('kind') === 'track')) {
      next.delete('reason');
      if (value === 'track') {
        next.delete('attribute');
        next.delete('flag');
        next.delete('noflag');
      }
    }
    if (key === 'subject' || key === 'root') next.delete('folder');
    return browseHash(next);
  }
  function browseHash(next) {
    if (saved) next.set('saved', saved);
    return hash('browse', next);
  }
  const track = params.get('kind') === 'track';
  const available = ['', 'still', 'clip', 'longform'];
  if (meta.counts.track || track) available.push('track');
  for (const kind of available) {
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
  if (!track) select('attribute', t('attribute'), attributes.map(row => [row.name, `${row.name} (${number(row.count)})`]));
  const folder = select('folder', t('folder'), []);
  function showFolders(rows) {
    folder.parentElement.hidden = rows.length < 2;
    folder.options.length = 1;
    for (const row of rows) folder.add(new Option(row.folder + ' (' + number(row.count) + ')', row.folder));
    folder.value = params.get('folder') || '';
  }
  showFolders(meta.folders);
  const review = select('reviewed', t('review'), [
    ['yes', t('reviewed')], ['no', t('pending')], ['1', t('pass')], ['0', t('fail')], ['reject', t('rejected')]
  ]);
  if (meta.missing || params.has('missing')) review.add(new Option(t('missing') + ' (' + number(meta.missing) + ')', 'missing'));
  configureReviewFilter(review, params, browseHash);
  const source = select('flag', t('videoSource'), [['flag', t('unfitOnly')], ['noflag', t('hideUnfit')]]);
  source.parentElement.hidden = track;
  source.value = params.has('flag') ? 'flag' : params.has('noflag') ? 'noflag' : '';
  source.onchange = () => {
    const next = new URLSearchParams(params);
    next.delete('flag');
    next.delete('noflag');
    if (source.value) next.set(source.value, 'unfit_video_source');
    location.hash = browseHash(next);
  };
  markOptions(select('reason', t('reason'), []), marks.filter(mark => mark.domain === (track ? 'music' : 'visual')), params.get('reason'));
  select('status', t('status'), ['full', 'partial', 'unknown'].map(s => [s, t(s)]));
  const sortKey = params.get('sort') || 'added';
  const direction = params.get('dir') || defaultDirection(sortKey);
  function sortBy(key, dir) {
    prefs.set('browseOrder', key + '-' + dir);
    const next = new URLSearchParams(params);
    writeOrder(next, key, dir);
    location.hash = browseHash(next);
  }
  const sortLabel = el('label', t('browseSort'));
  const sort = el('select');
  for (const key of keys) sort.add(new Option(t(`sort_${key}`), key));
  sort.value = sortKey;
  sort.onchange = () => sortBy(sort.value, defaultDirection(sort.value));
  sortLabel.append(sort);
  const flip = button(arrow(direction), () => sortBy(sortKey, direction === 'asc' ? 'desc' : 'asc'));
  flip.title = t(direction === 'asc' ? 'ascending' : 'descending');
  flip.setAttribute('aria-label', flip.title);
  form.append(sortLabel, flip);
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
  size.value = prefs.get('cellSize');
  const grid = el('div', null, 'grid');
  const resize = () => grid.style.setProperty('--cell', size.value + 'px');
  size.oninput = () => prefs.set('cellSize', size.value);
  prefs.subscribe('cellSize', value => { size.value = value; resize(); }, signal);
  resize();
  const sizing = el('label', t('cellSize'));
  sizing.append(size);
  const count = el('output');
  form.append(search, group, sizing, count);
  const chips = el('div', null, 'chips filters-active');
  for (const [key, label] of filterLabels(meta.query, marks)) {
    chips.append(link(label + ' ×', change(key, '')));
  }
  const more = button(t('more'), load);
  const empty = el('p', t('empty'));
  empty.hidden = true;
  content.append(form, chips, grid, empty, more);
  let after, total;
  const observer = new IntersectionObserver(entries => {
    if (entries.some(e => e.isIntersecting)) load();
  }, {root: content, rootMargin: '250px'});
  signal.addEventListener('abort', () => observer.disconnect(), {once: true});
  content.addEventListener('scroll', () => {
    if (after && more.getBoundingClientRect().top < content.getBoundingClientRect().bottom + 250) load();
  }, {signal, passive: true});

  function updateTotal() {
    count.value = t('matches', {count: number(total)});
    empty.hidden = total !== 0;
  }
  function mark(cell, asset, state = 'pending') {
    cell.dataset.mark = state;
    cell.setAttribute('aria-label', asset.relpath + ' · ' + t(state));
  }
  function flagBadge() {
    const badge = el('span', '⚑', 'source-badge');
    badge.title = t('unfitSource');
    badge.setAttribute('aria-label', badge.title);
    return badge;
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
    if (asset.missing_since || asset.folder_unconfigured) {
      const note = asset.folder_unconfigured ? ' - ' + t('rootUnconfigured') : '';
      cell.append(el('span', asset.relpath + note, 'placeholder'));
    } else if (asset.kind === 'track') {
      const tile = el('span', null, 'track-tile');
      tile.append(el('span', '♪'), el('span', asset.relpath.split('/').pop()));
      cell.append(tile);
    } else {
      image.src = asset.thumbnail_url;
      cell.append(image);
    }
    if (asset.kind !== 'still') {
      const duration = asset.duration_s == null ? '' : clock(asset.duration_s);
      const symbols = {track:'♪ ', clip:'▶ ', longform:'▤ '};
      const glyph = el('span', symbols[asset.kind] + duration, 'glyph');
      glyph.title = t(asset.kind);
      cell.append(glyph);
    }
    const caption = el('span', asset.relpath.split('/').pop(), 'caption');
    if (asset.latest_verdict) caption.append(badge(asset.latest_verdict));
    if (asset.model) caption.append(el('small', asset.model));
    cell.append(caption);
    if (asset.unfit_video_source) cell.append(flagBadge());
    mark(cell, asset, asset.latest_verdict?.outcome);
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
  const audio = new Audio();
  let playing;
  function stop() {
    audio.pause();
    playing?.classList.remove('playing');
    playing = null;
  }
  audio.addEventListener('ended', stop, {signal});
  signal.addEventListener('abort', stop, {once:true});
  grid.addEventListener('focusout', e => {
    if (playing && e.relatedTarget && !playing.contains(e.relatedTarget)) stop();
  }, {signal});
  grid.addEventListener('focusin', e => {
    if (playing && !playing.contains(e.target)) stop();
    const old = grid.querySelector('[tabindex="0"]');
    if (old) old.tabIndex = -1;
    e.target.tabIndex = 0;
  }, {signal});
  shortcuts(signal, (key, cell) => {
    if (key === 'u' && canUndo()) { undo(); return true; }
    const asset = byCell.get(cell);
    if (!asset) return false;
    if (key === ' ' && asset.kind === 'track') {
      const wasPlaying = playing === cell;
      stop();
      if (!wasPlaying) {
        playing = cell;
        cell.classList.add('playing');
        audio.src = asset.media_url;
        audio.currentTime = 0;
        audio.play().catch(error => {
          if (playing !== cell || error.name === 'AbortError') return;
          stop();
          toast(t('error'));
        });
      }
      return true;
    }
    if (['1','2','3'].includes(key)) {
      const outcome = {'1':'pass', '2':'fail', '3':'reject'}[key];
      const save = reject_source => judge(asset, params, {outcome, reject_source}, async () => {
        if (signal.aborted) return;
        if (sortKey === 'reviewed' || reject_source || asset.parent_id && (params.has('flag') || params.has('noflag'))) {
          window.dispatchEvent(new Event('hashchange'));
          return;
        }
        const parent = [...grid.children].find(node => byCell.get(node)?.id === asset.parent_id);
        if (parent) {
          const detail = await api('assets/' + asset.parent_id);
          if (signal.aborted) return;
          parent.querySelector('.source-badge')?.remove();
          if (detail.unfit_video_source) parent.append(flagBadge());
        }
        cell.querySelector('.caption .badge')?.remove();
        cell.querySelector('.caption').append(badge({outcome}));
        mark(cell, asset, outcome);
        const expected = params.get('outcome') || {'0':'fail', '1':'pass'}[params.get('passed')];
        if ((expected && outcome !== expected) || params.has('reason') || params.get('reviewed') === 'no') {
          const next = cell.nextElementSibling || cell.previousElementSibling;
          cell.remove();
          next?.focus();
          total--;
          updateTotal();
          if (!grid.childElementCount && after) load();
        }
        if (['reviewed','passed','outcome','flag','noflag','reason','day'].some(key => params.has(key))) {
          const refreshed = await api('meta', params);
          if (!signal.aborted) showFolders(refreshed.folders);
        }
      });
      if (outcome === 'reject') rejectChoices(asset, cell, signal, save);
      else save(false);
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
