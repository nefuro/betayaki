import {api} from '../api.js';
import {t} from '../i18n.js';
import {badge, el, hash, link} from '../ui.js';

function prompt(title, value) {
  const section = el('section');
  section.append(el('h3', title));
  const chips = el('div', null, 'chips');
  for (const part of value.split(',').map(s => s.trim()).filter(Boolean)) chips.append(el('span', part));
  const copy = el('button', t('copy'));
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(value);
      copy.textContent = t('copied');
    } catch {
      copy.textContent = t('copyFailed');
    }
  };
  section.append(chips, copy);
  return section;
}

export async function render(container, params) {
  const id = params.get('id');
  params.delete('id');
  const item = await api('assets/' + encodeURIComponent(id), params);
  const nav = el('nav');
  nav.append(link(t('browse'), hash('browse', params)));
  function assetLink(text, id) {
    const target = new URLSearchParams(params);
    target.set('id', id);
    return link(text, hash('still', target));
  }
  if (item.previous) nav.append(assetLink(t('previous'), item.previous));
  if (item.next) nav.append(assetLink(t('next'), item.next));
  const media = el(item.kind === 'still' ? 'img' : 'video');
  media.src = item.media_url;
  media.alt = item.relpath;
  media.controls = true;
  const detail = el('div', null, 'detail');
  const panel = el('article');
  const recipe = item.recipe || {};
  const fields = el('dl');
  for (const key of ['model', 'steps', 'cfg', 'sampler', 'scheduler', 'seed', 'size']) {
    if (recipe[key] != null) fields.append(el('dt', t(key)), el('dd', recipe[key]));
  }
  for (const lora of recipe.loras || []) {
    fields.append(el('dt', t('lora')), el('dd', [lora.name, lora.weight].filter(v => v != null).join(' · ')));
  }
  fields.append(el('dt', t('status')), el('dd', t(item.record_status)));
  panel.append(el('h2', t('settings')), fields);
  if (recipe.prompt) panel.append(prompt(t('prompt'), recipe.prompt));
  if (recipe.negative) panel.append(prompt(t('negative'), recipe.negative));
  if (item.children.length) {
    panel.append(el('h3', t('children')));
    const children = el('ul');
    for (const child of item.children) {
      const li = el('li');
      li.append(assetLink(child.relpath, child.id));
      children.append(li);
    }
    panel.append(children);
  }
  panel.append(el('h3', t('history')));
  if (!item.verdicts.length) panel.append(el('p', t('pending')));
  for (const v of item.verdicts) {
    const row = el('p');
    row.append(badge(v), ' ', [v.created_at, ...v.reasons.map(r => r.label), v.note].filter(Boolean).join(' · '));
    panel.append(row);
  }
  const raw = el('details');
  raw.append(el('summary', t('raw')), el('pre', JSON.stringify(recipe.raw ?? null, null, 2)));
  panel.append(raw);
  detail.append(media, panel);
  container.append(nav, el('h1', item.relpath), detail);
}
