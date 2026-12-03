import {metadata} from './api.js';
import {language, t} from './i18n.js';
import {el, filters, hash, link, number} from './ui.js';

const routes = {browse: 'browse', still: 'review', review: 'review', reasons: 'reasons'};
const main = document.querySelector('main');
let lifetime;

async function counts() {
  const meta = await metadata;
  const nodes = Object.keys(meta.counts).map(kind => el('span', t('countKind', {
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
  const params = new URLSearchParams(search);
  const browse = filters(params);
  const queue = new URLSearchParams(browse);
  queue.set('queue', '1');
  const links = [link(t('browse'), hash('browse', browse)), link(t('reviewPage'), hash('review', queue))];
  links[name === 'browse' ? 0 : 1].setAttribute('aria-current', 'page');
  for (const key of ['compare', 'statistics']) {
    const future = el('a', t(key));
    future.setAttribute('aria-disabled', 'true');
    links.push(future);
  }
  document.querySelector('#sections').replaceChildren(...links);
  const container = el('section');
  try {
    if (!Object.hasOwn(routes, name)) throw new Error();
    const module = await import(`./pages/${routes[name]}.js`);
    if (!signal.aborted) await module.render(container, params, signal);
  } catch {
    container.textContent = t('error');
  }
  if (!signal.aborted) main.replaceChildren(container);
}

await language((await metadata.catch(() => ({locale: 'en'}))).locale);
document.title = document.querySelector('#brand').textContent = t('brand');
counts();
window.addEventListener('metadata', counts);
window.addEventListener('hashchange', navigate);
navigate();
