import {metadata} from './api.js';
import {language, t} from './i18n.js';
import {el} from './ui.js';

const routes = {browse: 'browse', still: 'still'};
const main = document.querySelector('main');

async function navigate() {
  const [page, search] = location.hash.slice(1).split('?');
  const container = el('section');
  main.replaceChildren(container);
  try {
    const name = page || 'browse';
    if (!Object.hasOwn(routes, name)) throw new Error();
    const module = await import(`./pages/${routes[name]}.js`);
    await module.render(container, new URLSearchParams(search));
  } catch {
    container.textContent = t('error');
  }
}

await language((await metadata.catch(() => ({locale: 'en'}))).locale);
document.title = document.querySelector('#brand').textContent = t('brand');
document.querySelector('nav a').textContent = t('browse');
window.addEventListener('hashchange', navigate);
navigate();
