import {api, metadata} from '../api.js';
import {t} from '../i18n.js';
import {canUndo, judge, undo} from '../judgments.js';
import {badge, button, el, filters, hash, link, number, reviewLink, shortcuts, toast} from '../ui.js';

function settings(recipe, item) {
  const list = el('dl');
  function row(key, value, caption) {
    const dd = el('dd');
    dd.append(link(caption ?? String(value), hash('browse', {[key]: value})));
    list.append(el('dt', t(key)), dd);
  }
  for (const key of ['model', 'steps', 'cfg', 'sampler', 'scheduler', 'seed', 'size']) {
    const value = recipe[key];
    if (value != null) row(key, value, typeof value === 'number' ? number(value) : value);
  }
  for (const lora of recipe.loras || []) {
    row('lora', lora.name, [lora.name, lora.weight == null ? null : number(lora.weight)].filter(v => v != null).join(' · '));
  }
  list.append(el('dt', t('status')), el('dd', t(item.record_status)));
  return list;
}

function prompt(title, text, tags) {
  const section = el('section');
  const head = el('div', null, 'row');
  const raw = el('pre', text);
  raw.hidden = true;
  const chips = el('div', null, 'chips');
  const tokens = tags.length ? tags.map(r => r.tag) : text.split(',').map(s => s.trim()).filter(Boolean);
  for (const tag of tokens) chips.append(link(tag, hash('browse', {tag})));
  const toggle = button(t('rawText'), () => {
    raw.hidden = !raw.hidden;
    chips.hidden = !raw.hidden;
    toggle.setAttribute('aria-pressed', String(!raw.hidden));
  });
  head.append(el('h3', title), toggle, button(t('copy'), async () => {
    try { await navigator.clipboard.writeText(text); toast(t('copied')); }
    catch { toast(t('copyFailed')); }
  }));
  section.append(head, chips, raw);
  return section;
}

function strip(panel, title, items) {
  if (!items.length) return;
  const list = el('div', null, 'strip');
  for (const asset of new Map(items.map(asset => [asset.id, asset])).values()) {
    const a = link('', reviewLink({}, asset.id));
    const img = el('img');
    img.loading = 'lazy';
    img.src = asset.thumbnail_url;
    img.alt = asset.relpath;
    a.title = asset.relpath;
    a.append(img);
    list.append(a);
  }
  panel.append(el('h3', title), list);
}

function preload(next, signal) {
  if (!next) return;
  const media = next.kind === 'still' ? new Image() : el('video');
  media.preload = 'metadata';
  media.src = next.media_url;
  signal.addEventListener('abort', () => {
    media.removeAttribute('src');
    if (media instanceof HTMLVideoElement) media.load();
  }, {once: true});
}

export async function render(container, params, signal) {
  const browse = filters(params);
  const query = new URLSearchParams(browse);
  const queue = params.get('queue') === '1' || !params.has('id');
  if (queue) {
    query.set('reviewed', 'no');
    params.set('queue', '1');
  }
  const back = hash('browse', browse);
  function empty() {
    container.className = 'empty-queue';
    container.append(el('h1', t('queueEmpty')), link(t('browse'), back));
    if (canUndo()) container.append(button(t('undo'), () => undo(), 'U'));
    shortcuts(signal, key => {
      if (key !== 'u' || !canUndo()) return false;
      undo();
      return true;
    });
  }
  async function first() {
    const q = new URLSearchParams(query);
    q.set('limit', 1);
    const page = await api('assets', q);
    if (signal.aborted) return;
    if (!page.items.length) { empty(); return; }
    location.replace(reviewLink(params, page.items[0].id));
  }
  if (!params.has('id')) { await first(); return; }
  const [item, meta] = await Promise.all([api('assets/' + encodeURIComponent(params.get('id')), query), metadata]);
  if (signal.aborted) return;
  if (queue && !item.position) { await first(); return; }
  const recipe = item.recipe || {};
  container.className = 'light-table';
  const stage = el('div', null, 'stage');
  const media = el(item.kind === 'still' ? 'img' : 'video');
  if (item.kind === 'still') media.alt = item.relpath;
  else { media.controls = true; media.loop = true; media.muted = true; }
  media.src = item.media_url;
  stage.append(media);
  const panel = el('article', null, 'panel');
  const nav = el('nav', null, 'queue-nav');
  const go = id => { if (id) location.hash = reviewLink(params, id); };
  const prev = button(t('previous'), () => go(item.previous), '←');
  const next = button(t('next'), () => go(item.next), '→');
  prev.disabled = !item.previous;
  next.disabled = !item.next;
  nav.append(prev, el('output', t('position', {position: item.position ? number(item.position) : '—', total: number(item.total)})), next);
  panel.append(nav, el('h1', item.relpath, 'path'));
  const controls = el('div', null, 'verdict-controls');
  const reasons = el('div', null, 'chips');
  const note = el('input');
  note.type = 'text';
  note.placeholder = t('note');
  note.setAttribute('aria-label', t('note'));
  let passed;
  const selected = new Set();
  const reasonButtons = new Map();
  function choose(value) {
    passed = value;
    reasons.hidden = value;
    pass.setAttribute('aria-pressed', String(value));
    fail.setAttribute('aria-pressed', String(!value));
    confirm.disabled = false;
    if (value) { selected.clear(); save(); }
  }
  function save() {
    if (passed == null) return;
    const segment = item.kind === 'longform' && item.segments.find(s =>
      s.start_s != null && s.end_s != null && s.start_s <= media.currentTime && media.currentTime < s.end_s);
    const data = {passed, note: note.value, reasons: [...selected].map(code => ({code, segment_idx: segment ? segment.idx : null}))};
    judge(item.id, params, data, () => {
      if (signal.aborted) return;
      if (item.next) go(item.next);
      else if (queue) location.hash = reviewLink(params);
      else location.hash = back;
    });
  }
  const pass = button(t('pass'), () => choose(true), '1');
  const fail = button(t('fail'), () => choose(false), '2');
  controls.append(pass, fail);
  for (const reason of meta.reasons[item.kind]) {
    const chip = button(reason.label, () => {
      if (selected.has(reason.code)) selected.delete(reason.code);
      else selected.add(reason.code);
      chip.setAttribute('aria-pressed', String(selected.has(reason.code)));
    }, reason.key.toUpperCase());
    chip.setAttribute('aria-pressed', 'false');
    reasonButtons.set(reason.key, chip);
    reasons.append(chip);
  }
  reasons.hidden = true;
  const confirm = button(t('confirm'), save, 'Enter');
  confirm.disabled = true;
  const reverse = button(t('undo'), () => undo({id: item.id, params}), 'U');
  reverse.disabled = !canUndo() && !item.latest_verdict;
  const actions = el('div', null, 'row');
  const editParams = new URLSearchParams(params);
  editParams.set('level', item.kind);
  actions.append(confirm, reverse, link(t('editReasons'), hash('reasons', editParams)));
  panel.append(controls, reasons, note, actions, el('h2', t('settings')), settings(recipe, item));
  for (const key of ['prompt', 'negative']) {
    if (recipe[key]) panel.append(prompt(t(key), recipe[key], item.tags.filter(tag => Boolean(tag.negative) === (key === 'negative'))));
  }
  const sources = [item.parent, ...item.segments.map(s => s.clip)].filter(Boolean);
  strip(panel, t('source'), sources);
  strip(panel, t('children'), [...item.children, ...item.longforms]);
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
  container.append(stage, panel);
  shortcuts(signal, key => {
    if (key === '1') choose(true);
    else if (key === '2') choose(false);
    else if (key === 'Enter' && passed != null) save();
    else if (key === 'ArrowLeft') go(item.previous);
    else if (key === 'ArrowRight') go(item.next);
    else if (key === 'u' && !reverse.disabled) reverse.click();
    else if (passed === false && reasonButtons.has(key)) reasonButtons.get(key).click();
    else return false;
    return true;
  });
  preload(item.next_media, signal);
}
