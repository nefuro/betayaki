import {normalizeOrder} from './browse-order.js';
import {dismissUndo} from './judgments.js';
import {backupTime} from './pages/unresolved.js';
import {api, metadata, mutate, refreshMeta} from './api.js';
import {language, t} from './i18n.js';
import {el, filters, hash, link, number, toast} from './ui.js';

const routes = {removals: 'removals', unresolved: 'unresolved', browse: 'browse', still: 'review', review: 'review', reasons: 'reasons', compare: 'compare', statistics: 'stats', settings: 'settings'};
const main = document.querySelector('main');
let lifetime;

async function counts() {
  const meta = await metadata;
  const nodes = Object.keys(meta.counts).filter(kind => kind !== 'track' || meta.counts.track).map(kind => el('span', t('countKind', {
    kind: t(kind), reviewed: number(meta.reviewed[kind]), total: number(meta.counts[kind])
  })));
  document.querySelector('#counts').replaceChildren(...nodes);
}

async function navigate() {
  lifetime?.abort();
  lifetime = new AbortController();
  const {signal} = lifetime;
  const [page = '', search] = location.hash.slice(1).split('?');
  const name = page || 'browse';
  if (!['review','still','browse'].includes(name)) dismissUndo();
  document.title = t(name === 'reasons' ? 'editReasons' : 'brand');
  const params = new URLSearchParams(search);
  if (['browse', 'review', 'still'].includes(name)) {
    const original = params.toString();
    normalizeOrder(params, name === 'browse');
    if (original !== params.toString()) history.replaceState(null, '', hash(name, params));
  }
  const browse = name === 'compare' ? new URLSearchParams() : filters(params);
  if (name === 'statistics') {
    for (const key of [...browse.keys()]) if (!['subject', 'kind', 'folder'].includes(key)) browse.delete(key);
  }
  const queue = new URLSearchParams(browse);
  if (params.has('saved') && name === 'browse') browse.set('saved', params.get('saved'));
  queue.set('queue', '1');
  const links = [link(t('browse'), hash('browse', browse)), link(t('reviewPage'), hash('review', queue))];
  links.push(link(t('compare'), hash('compare')));
  links.push(link(t('statistics'), hash('statistics', [...browse].filter(([key]) => ['subject','folder'].includes(key)))));
  links.push(link(t('settingsPage'), hash('settings')));
  const meta = await metadata;
  if (signal.aborted) return;
  if (meta.unresolved) {
    const decisions = link(t('unresolved'), hash('unresolved'));
    decisions.append(el('span', number(meta.unresolved), 'badge'));
    links.push(decisions);
  }
  const current = {removals: 4, settings: 4, unresolved: 5, browse: 0, compare: 2, statistics: 3}[name] ?? 1;
  links[current]?.setAttribute('aria-current', 'page');
  document.querySelector('#sections').replaceChildren(...links);
  const container = el('section');
  try {
    if (!Object.hasOwn(routes, name)) throw new Error();
    const module = await import(`./pages/${routes[name]}.js`);
    if (!signal.aborted) await module.render(container, params, signal);
  } catch (error) {
    if (signal.aborted) return;
    console.error(error);
    container.textContent = t('error');
  }
  if (!signal.aborted) {
    main.replaceChildren(container);
    container.dispatchEvent(new Event('mounted'));
  }
}

await language((await metadata.catch(() => ({locale: 'en'}))).locale);
document.title = document.querySelector('#brand').textContent = t('brand');
const reimport = document.querySelector('#reimport');
reimport.textContent = t('reimport');
async function monitor(start, root) {
  reimport.disabled = true;
  try {
    let job;
    if (start) {
      try { job = await mutate('import', 'POST', root ? {root} : {}); }
      catch (error) { if (error.message !== '409' || root) throw error; }
    }
    job ??= await api('import');
    if (!start && job.state !== 'running') return;
    while (job.state === 'running') {
      reimport.classList.add('running');
      await new Promise(resolve => setTimeout(resolve, 400));
      job = await api('import');
    }
    if (job.state === 'done') {
      const meta = await refreshMeta();
      const message = el('span', t('importReport', job.report) + ' ' + backupTime(meta) + ' ');
      message.append(link(t('unresolved'), hash('unresolved')));
      toast(message, null, 10000);
      await navigate();
    } else toast(job.message || t('error'));
  } catch { toast(t('error')); }
  finally { reimport.disabled = false; reimport.classList.remove('running'); }
}
window.addEventListener('import-root', event => monitor(true, event.detail));
reimport.onclick = () => monitor(true);
monitor(false);
counts();
window.addEventListener('metadata', counts);
window.addEventListener('hashchange', navigate);
navigate();
