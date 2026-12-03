import {api, metadata} from '../api.js';
import {t} from '../i18n.js';
import {badge, el, hash, link} from '../ui.js';

export async function render(container, params) {
  const meta = await metadata;
  const form = el('form');
  function filter(key, title, choices) {
    const label = el('label', title);
    const select = el('select');
    select.name = key;
    select.add(new Option(t('all'), ''));
    for (const [value, name] of choices) select.add(new Option(name, value));
    select.value = params.get(key) || '';
    label.append(select);
    form.append(label);
  }
  filter('kind', t('kind'), Object.keys(meta.counts).map(k => [k, t(k)]));
  filter('subject', t('subject'), meta.subjects.filter(Boolean).map(s => [s, s]));
  filter('reviewed', t('review'), [['yes', t('reviewed')], ['no', t('pending')]]);
  filter('status', t('status'), ['full', 'partial', 'unknown'].map(s => [s, t(s)]));
  const search = el('input');
  search.type = 'search';
  search.name = 'q';
  search.value = params.get('q') || '';
  const label = el('label', t('search'));
  label.append(search);
  form.append(label, el('button', t('apply')));
  function apply() {
    const next = new URLSearchParams(params);
    for (const [k, v] of new FormData(form)) v ? next.set(k, v) : next.delete(k);
    next.delete('after');
    location.hash = hash('browse', next);
  }
  form.onsubmit = e => { e.preventDefault(); apply(); };
  form.onchange = e => { if (e.target.tagName === 'SELECT') apply(); };
  const grid = el('div', null, 'grid');
  const more = el('button', t('more'));
  container.append(el('h1', t('browse')), form, grid, more);
  let after = null;
  const observer = new IntersectionObserver(entries => {
    if (!container.isConnected) observer.disconnect();
    else if (entries.some(e => e.isIntersecting)) load();
  }, {rootMargin: '250px'});
  function nearEnd() {
    if (after && more.isConnected && more.getBoundingClientRect().top < innerHeight + 250) load();
  }
  window.addEventListener('scroll', nearEnd, {passive: true});
  window.addEventListener('hashchange', () => {
    window.removeEventListener('scroll', nearEnd);
    observer.disconnect();
  }, {once: true});
  async function load() {
    if (more.disabled) return;
    more.disabled = true;
    observer.disconnect();
    try {
      const query = new URLSearchParams(params);
      if (after) query.set('after', after);
      const data = await api('assets', query);
      if (!container.isConnected) return;
      for (const asset of data.items) {
        const target = new URLSearchParams(params);
        target.set('id', asset.id);
        const card = link('', hash('still', target));
        const img = el('img');
        img.alt = '';
        img.loading = 'lazy';
        img.onerror = () => img.replaceWith(el('div', t('noPreview'), 'placeholder'));
        img.src = asset.thumbnail_url;
        card.append(img, el('strong', asset.relpath), badge(asset.latest_verdict));
        grid.append(card);
      }
      after = data.next;
      if (!after) {
        more.remove();
        if (!grid.childElementCount) grid.append(el('p', t('empty')));
      } else observer.observe(more);
    } catch {
      more.textContent = t('retry');
    } finally {
      more.disabled = false;
    }
  }
  more.onclick = load;
  await load();
}
