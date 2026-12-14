import {pinMark, pinsOf, toggleMark, unpin} from '../mark-pins.js';
import {trackStage} from '../track.js';
import * as prefs from '../prefs.js';
import {reviewComparison} from '../review-comparison.js';
import {reviewDivider} from '../divider.js';
import {markGroups} from '../mark-groups.js';
import {translationView} from '../translations.js';
import {longVideo, videoLinks} from '../long-video.js';
import {segmentName} from '../timeline.js';
import {saveTemplate} from '../templates.js';
import {seed} from '../prompt-removals.js';
import {cleanedCopy, promptUnits} from '../prompt-units.js';
import {api, mutate, refreshMeta} from '../api.js';
import {attributeSection, focusAttributeInput} from '../attributes.js';
import {t} from '../i18n.js';
import {canUndo, judge, rejectChoices, takeDraft, undo} from '../judgments.js';
import {badge, clock, compareMarks, button, copyButton, el, filters, hash, icon, link, number, reviewLink, shortcuts, toast, localTime} from '../ui.js';

export const INFO_COLUMN_WIDTHS = [420, 540, 640];

const columnPlans = [
  [["attributes", "related", "takes", "settings", "prompt", "segment", "negative", "metrics", "history", "raw"]],
  [["attributes", "related", "prompt", "negative"], ["takes", "settings", "segment", "metrics", "history", "raw"]],
  [["attributes", "related", "history"], ["takes", "settings", "metrics"], ["prompt", "segment", "negative", "raw"]],
  [["attributes", "related"], ["takes", "settings", "metrics"], ["prompt", "negative"], ["segment", "history", "raw"]]
];

function arrangeInfo(info, sections, signal) {
  let count = 0;
  function arrange(next) {
    if (next === count) return;
    count = next;
    const oldColumns = [...info.children];
    for (const names of columnPlans[count - 1]) {
      const items = names.map(name => sections[name]).filter(Boolean);
      if (!items.length) continue;
      const column = el('div', null, 'info-column');
      info.append(column);
      for (const item of items) {
        if (item.isConnected) column.moveBefore(item, null);
        else column.append(item);
      }
    }
    for (const column of oldColumns) column.remove();
  }
  arrange(1);
  const observer = new ResizeObserver(([entry]) => {
    arrange(1 + INFO_COLUMN_WIDTHS.filter(width => entry.borderBoxSize[0].inlineSize >= width).length);
  });
  observer.observe(info.parentElement, {box:'border-box'});
  signal.addEventListener('abort', () => observer.disconnect(), {once: true});
}

function verdictHistory(item) {
  const history = el('div', null, 'review-history');
  history.append(el('h3', t('history')));
  if (!item.verdicts.length) history.append(el('p', t('pending')));
  for (const v of item.verdicts) {
    const row = el('p');
    row.append(badge(v), ' ', [localTime(v.created_at), v.note].filter(Boolean).join(' · '));
    history.append(row);
  }
  return history;
}

function settings(recipe, item) {
  const list = el('dl');
  function row(key, value, caption) {
    const dd = el('dd');
    dd.append(link(caption ?? String(value), hash('browse', {[key]: value})));
    list.append(el('dt', t(item.kind === 'track' && key === 'size' ? 'requestedLength' : key)), dd);
  }
  if (item.folder) {
    const dd = el('dd');
    dd.append(link(item.folder, hash('browse', {root:item.root, subject:item.subject, folder:item.folder})));
    list.append(el('dt', t('folder')), dd);
  }
  for (const key of ['model', 'steps', 'cfg', 'sampler', 'scheduler', 'seed', 'size']) {
    const value = recipe[key];
    if (value != null) row(key, value, typeof value === 'number' ? number(value) : value);
    else if (item.kind === 'longform') list.append(el('dt', t(key)), el('dd', t('unknown')));
  }
  for (const lora of recipe.loras || []) {
    row('lora', lora.name, [lora.name, lora.weight == null ? null : number(lora.weight)].filter(v => v != null).join(' · '));
  }
  if (item.kind === 'longform' && recipe.loras == null) list.append(el('dt', t('lora')), el('dd', t('unknown')));
  list.append(el('dt', t('status')), el('dd', t(item.record_status)));
  return list;
}

function prompt(title, text, data, context) {
  const section = el('section');
  const head = el('div', null, 'row');
  const raw = el('pre', text);
  raw.hidden = true;
  const chips = promptUnits(data, {...context, links: true});
  const toggle = button(t('rawText'), () => {
    raw.hidden = !raw.hidden;
    chips.hidden = !raw.hidden;
    toggle.setAttribute('aria-pressed', String(!raw.hidden));
  });
  head.append(el('h3', title), toggle, copyButton(text, title), cleanedCopy(data, context, title));
  context.translations?.checkbox(head);
  section.append(head, chips, raw);
  return section;
}

function resizableSource(link, img, asset, signal) {
  const box = el('div', null, 'source-box');
  const handle = el('button', '↘');
  handle.type = 'button';
  handle.className = 'source-handle';
  handle.setAttribute('aria-label', t('resizeSource'));
  box.append(link, handle);
  let preferred = prefs.get('reviewSourceHeight');
  prefs.subscribe('reviewSourceHeight', value => { preferred = value; measure(); }, signal);
  let ratio, height, max;
  function measure() {
    ratio = asset.width / asset.height || img.naturalWidth / img.naturalHeight || 1;
    max = Math.min(innerHeight * 0.8, box.parentElement.clientWidth / ratio);
    height = Math.min(max, Math.max(80, preferred));
    box.style.width = (height * ratio) + 'px';
    box.style.height = height + 'px';
    const url = Math.max(height, height * ratio) * devicePixelRatio > 512 ? asset.media_url : asset.thumbnail_url;
    if (img.getAttribute('src') !== url) img.src = url;
  }
  img.addEventListener('load', measure, {signal});
  const observer = new ResizeObserver(measure);
  // The strip is assembled before the router mounts the page.
  queueMicrotask(() => { if (!signal.aborted) observer.observe(box.parentElement); });
  signal.addEventListener('abort', () => observer.disconnect(), {once:true});
  window.addEventListener('resize', measure, {signal});
  let start;
  handle.onpointerdown = e => {
    if (e.button || !e.isPrimary) return;
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    start = {y:e.clientY, height};
  };
  handle.onpointermove = e => {
    if (!handle.hasPointerCapture(e.pointerId) || !start) return;
    preferred = Math.min(max, Math.max(80, start.height + e.clientY - start.y));
    measure();
  };
  handle.onpointerup = () => {
    prefs.set('reviewSourceHeight', preferred);
  };
  handle.ondblclick = () => {
    prefs.reset('reviewSourceHeight');
    measure();
  };
  return box;
}

function strip(panel, title, items, sourceId, signal) {
  if (!items.length) return;
  const list = el('div', null, 'strip');
  for (const asset of new Map(items.map(asset => [asset.id, asset])).values()) {
    const a = link('', reviewLink({}, asset.id));
    if (asset.id === sourceId) a.className = 'source-thumb';
    const img = el('img');
    img.loading = asset.id === sourceId ? 'eager' : 'lazy';
    img.src = asset.thumbnail_url;
    img.alt = asset.relpath;
    a.title = asset.relpath;
    a.append(img);
    if (asset.id === sourceId) list.append(resizableSource(a, img, asset, signal));
    else list.append(a);
  }
  panel.append(el('h3', title), list);
}

function preload(next, signal) {
  if (!next) return;
  const media = next.kind === 'still' ? new Image() : el(next.kind === 'track' ? 'audio' : 'video');
  media.preload = 'metadata';
  media.src = next.media_url;
  signal.addEventListener('abort', () => {
    media.removeAttribute('src');
    if (media instanceof HTMLMediaElement) media.load();
  }, {once: true});
}

export async function render(container, params, signal) {
  const requestedSegment = params.get('segment');
  params.delete('segment');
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
  const [item, meta] = await Promise.all([api('assets/' + encodeURIComponent(params.get('id')), query), refreshMeta()]);
  if (signal.aborted) return;
  seed(item);
  const draft = takeDraft(item.id);
  if (!draft && queue && !item.position) { await first(); return; }
  const recipe = item.recipe || {};
  if (item.missing_since || item.folder_unconfigured) {
    if (item.folder_unconfigured) container.append(el('p', t('rootUnconfigured')));
    const remove = button(t('removeAsset'), async () => {
      if (!remove.dataset.confirm) {
        remove.dataset.confirm = '1';
        remove.textContent = t('confirmRemove');
        return;
      }
      remove.disabled = true;
      try {
        await mutate('assets/' + item.id, 'DELETE');
        await refreshMeta();
        location.hash = back;
      } catch { remove.disabled = false; toast(t('error')); }
    });
    container.append(el('h1', item.relpath), el('p', t('missing')), settings(recipe, item), verdictHistory(item));
    if (!item.folder_unconfigured) container.append(remove);
    return;
  }
  container.className = 'light-table';
  const stage = el('div', null, 'stage');
  const track = item.kind === 'track';
  const domain = track ? 'music' : 'visual';
  const vocabulary = track ? meta.music : meta;
  let player;
  let media;
  if (track) {
    player = trackStage(item, stage, signal, {onUnpin(pin) {
      unpin(chosen, pin.code, pin.position_s);
      redraw.forEach(draw => draw());
    }});
    media = player.media;
  } else {
    media = el(item.kind === 'still' ? 'img' : 'video');
    if (item.kind === 'still') media.alt = item.relpath;
    else {
      media.controls = true;
      media.loop = media.muted = item.kind === 'clip';
      signal.addEventListener('abort', () => media.pause(), {once: true});
    }
    media.src = item.media_url;
    stage.append(media);
  }
  const view = translationView([item.id], signal, meta.translation);
  const translations = view?.review;
  const comparison = ['clip', 'longform'].includes(item.kind) ? reviewComparison(item, meta.facets, media, stage, signal, view) : null;
  const long = item.kind === 'longform' ? longVideo(item, meta, media, stage, signal, comparison.toggle, translations) : null;
  if (long && requestedSegment != null) {
    media.addEventListener('loadedmetadata', () => long.seekSegment(Number(requestedSegment)), {once: true, signal});
  }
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
  const fields = el('div', null, 'mark-inputs');
  const reasons = el('div', null, 'review-marks');
  const note = el('input');
  note.type = 'text';
  note.placeholder = t('note');
  note.setAttribute('aria-label', t('note'));
  const previous = draft || item.verdicts[0];
  note.value = previous?.note || '';
  const chosen = (previous?.reasons || []).map(r => ({code:r.code, segment_idx:r.segment_idx, position_s:r.position_s ?? null}));
  const inputs = {};
  const marksByCode = new Map();
  const pinToggles = new Map();
  const toggles = new Map();
  const outcomeButtons = {pass:null, fail:null, reject:null};
  function setOutcome(outcome) {
    for (const [name, control] of Object.entries(outcomeButtons)) {
      control.setAttribute('aria-pressed', String(name === outcome));
      control.querySelector('svg')?.remove();
      if (name === outcome) control.prepend(icon('check'), ' ');
    }
  }
  function save(outcome, reject_source = false) {
    const data = {outcome, reject_source, note: note.value, reasons: chosen};
    judge(item, params, data, () => {
      if (signal.aborted) return;
      if (item.next) go(item.next);
      else if (queue) location.hash = reviewLink(params);
      else location.hash = back;
    });
  }
  const pass = button(t('pass'), () => save('pass'), '1');
  const fail = button(t('fail'), () => save('fail'), '2');
  const reject = button(t('reject'), () => rejectChoices(item, reject, signal, both => save('reject', both)), '3');
  Object.assign(outcomeButtons, {pass, fail, reject});
  setOutcome(item.latest_verdict?.outcome);
  controls.append(pass, fail, reject);
  const redraw = [];
  const categories = [...vocabulary.categories];
  const drawGroups = markGroups(reasons, () => { redraw.forEach(draw => draw()); refreshMeta(); });
  const newCategory = el('input');
  newCategory.placeholder = t('addCategory');
  const categoryLabel = el('label', t('category'));
  categoryLabel.append(' ', el('kbd', 'C'), ' ', newCategory);
  newCategory.onkeydown = async e => {
    if (e.key !== 'Enter' || e.isComposing || newCategory.readOnly || !newCategory.value.trim()) return;
    e.preventDefault();
    newCategory.readOnly = true;
    try {
      const category = await mutate('categories?domain=' + domain, 'POST', {name:newCategory.value});
      const created = !categories.some(c => c.name === category.name);
      const current = await refreshMeta();
      const updated = track ? current.music : current;
      categories.splice(0, categories.length, ...updated.categories);
      newCategory.value = '';
      redraw.forEach(draw => draw(updated));
      if (created) {
        const pills = [...reasons.querySelectorAll('.mark-pill')].filter(pill => pill.dataset.category === category.name);
        for (const pill of pills) pill.classList.add('new-category');
        const area = reasons.getBoundingClientRect();
        const bounds = pills.map(pill => pill.getBoundingClientRect());
        if (bounds.length && !bounds.some(r => r.top >= area.top && r.bottom <= area.bottom)) {
          reasons.scrollTop += bounds[0].bottom - area.bottom;
        }
      }
    } catch (error) { toast(t(error.reason || 'error')); }
    finally { newCategory.readOnly = false; }
  };
  for (const polarity of ['good', 'bad']) {
    const group = el('section', null, 'mark-group ' + polarity);
    const heading = el('label', t(polarity));
    const input = el('input');
    inputs[polarity] = input;
    heading.append(' ', el('kbd', polarity[0].toUpperCase()), ' ', input);
    const list = el('div');
    fields.append(heading);
    group.append(el('h3', t(polarity)), list);
    reasons.append(group);
    const marks = [...vocabulary.reasons[polarity]];
    for (const old of previous?.reasons || []) {
      if (old.polarity === polarity && !marks.some(r => r.code === old.code)) marks.push(old);
    }
    let matches = [];
    function select(mark, toggle, pin = false) {
      const index = chosen.findIndex(r => r.code === mark.code);
      if (track && pin) pinMark(chosen, mark.code, player.time());
      else if (track && toggle) toggleMark(chosen, mark.code);
      else if (index < 0) chosen.push({code:mark.code, segment_idx:long?.index() ?? null, position_s:null});
      else if (toggle) {
        for (let i = chosen.length - 1; i >= 0; i--) if (chosen[i].code === mark.code) chosen.splice(i, 1);
      }
      draw();
    }
    function draw(updated) {
      if (updated) {
        const assignments = new Map(updated.reasons[polarity].map(mark => [mark.code, mark.category]));
        for (const mark of marks) if (assignments.has(mark.code)) mark.category = assignments.get(mark.code);
      }
      const query = input.value.trim().toLocaleLowerCase();
      matches = [];
      drawGroups(list, polarity, categories, [...marks].sort(compareMarks), mark => {
        if (!mark.label.toLocaleLowerCase().includes(query)) return null;
        matches.push(mark);
        const chip = button(mark.label, e => select(mark, true, track && e.shiftKey), mark.key?.toUpperCase());
        const attached = chosen.filter(r => r.code === mark.code);
        chip.setAttribute('aria-pressed', String(attached.length > 0));
        for (const r of attached) if (r.segment_idx != null) chip.append(' · ' + segmentName(r.segment_idx));
        if (track) for (const pin of pinsOf(chosen, mark.code)) chip.append(' · ' + clock(pin.position_s));
        return chip;
      });
      if (track) {
        for (const mark of marks) marksByCode.set(mark.code, mark);
        const pins = chosen.filter(r => r.position_s != null && marksByCode.has(r.code))
          .map(r => ({...marksByCode.get(r.code), position_s:r.position_s}))
          .sort((a, b) => a.position_s - b.position_s);
        player.setPins(pins);
      }
    }
    for (const mark of marks) {
      if (!mark.key) continue;
      toggles.set(mark.key, () => select(mark, true));
      if (track) pinToggles.set(mark.key, () => select(mark, true, true));
    }
    redraw.push(draw);
    input.oninput = () => draw();
    input.onkeydown = async e => {
      if (e.key !== 'Enter' || e.isComposing || !input.value.trim() || input.readOnly) return;
      e.preventDefault();
      input.readOnly = true;
      try {
        let mark = matches[0];
        if (!mark) {
          mark = await mutate('reasons','POST',{label:input.value, polarity, domain});
          if (!marks.some(r => r.code === mark.code)) marks.push(mark);
          if (mark.category && !categories.some(c => c.name === mark.category)) {
            categories.push({name:mark.category});
            redraw.forEach(draw => draw());
          }
          refreshMeta();
        }
        input.value = '';
        select(mark,false);
      } catch (e) { toast(t(e.reason === 'invalid_label' ? e.reason : 'error')); }
      finally { input.readOnly = false; }
    };
    draw();
  }
  fields.append(categoryLabel);
  const reverse = button(t('undo'), () => undo({id: item.id, verdictId:item.latest_verdict?.id, params}), 'U');
  reverse.disabled = !item.latest_verdict;
  const actions = el('div', null, 'row');
  const editParams = new URLSearchParams(params);
  editParams.set('domain', domain);
  actions.append(reverse, link(t('editReasons'), hash('reasons', editParams)));
  panel.append(controls, fields, reasons, note, actions);
  const info = el('div', null, 'review-info');
  const sections = {};
  panel.append(info);

  const parameters = el('div', null, 'review-settings');
  parameters.append(el('h2', t('settings')), settings(recipe, item));
  sections.settings = parameters;
  for (const key of ['prompt', 'negative']) {
    const title = long && key === 'prompt' ? t('sharedPrompt') : t(key);
    if (recipe[key] || long) {
      const section = recipe[key]
        ? prompt(title, recipe[key], item.prompt_units[key], {asset: item, field: key, signal, translations})
        : el('div');
      if (!recipe[key]) section.append(el('h3', title), el('p', t('unknown')));
      section.className = 'review-' + key;
      sections[key] = section;
    }
  }
  if (item.kind === 'clip' && item.segments[0]?.prompt) {
    const text = item.segments[0].prompt;
    const segment = el('section', null, 'review-segment');
    const head = el('div', null, 'row');
    const context = {asset: item, field: 'segment', segment: item.segments[0].idx, signal, translations};
    head.append(el('h3', t('segmentPrompt')), copyButton(text, t('segmentPrompt')),
      cleanedCopy(item.prompt_units.segments[context.segment], context, t('segmentPrompt')));
    translations?.checkbox(head);
    segment.append(head, promptUnits(item.prompt_units.segments[context.segment], context));
    sections.segment = segment;
  }
  const related = el('div', null, 'review-related');
  if (!track) sections.attributes = attributeSection(item, signal);
  if (item.kind === 'still') {
    const flag = item.flags.find(f => f.flag === 'unfit_video_source');
    const label = el('label');
    const toggle = el('input');
    toggle.type = 'checkbox';
    toggle.checked = Boolean(flag?.manual);
    toggle.indeterminate = Boolean(flag?.causes.length && !flag.manual);
    toggle.onchange = async () => {
      toggle.disabled = true;
      try { await mutate('assets/' + item.id + '/flags/unfit_video_source', toggle.checked ? 'PUT' : 'DELETE'); }
      catch { toggle.checked = !toggle.checked; toast(t('error')); }
      finally { toggle.indeterminate = Boolean(flag?.causes.length && !toggle.checked); toggle.disabled = false; }
    };
    label.append(toggle, t('unfitSource'));
    related.append(label);
    strip(related, t('rejected'), flag?.causes || []);
  } else if (item.parent?.unfit_video_source) {
    related.append(link(t('unfitSource') + ' · ' + item.parent.relpath, reviewLink(new URLSearchParams(), item.parent.id)));
  }
  const sources = long ? [item.parent].filter(Boolean) : [item.parent, ...item.segments.map(s => s.clip)].filter(Boolean);
  strip(related, t('source'), sources, item.parent?.id, signal);
  strip(related, t('children'), item.children);
  if (item.takes?.length) {
    const takes = el('section', null, 'review-takes');
    takes.append(el('h3', t('takes')));
    for (const take of item.takes) {
      const row = el('p', null, 'sibling-row');
      const description = el('span');
      description.append(link(take.relpath, reviewLink({}, take.id)), ' ', badge(take.latest_verdict), el('br'),
        el('small', take.generation_time == null ? t('unknown') : localTime(take.generation_time * 1000)));
      row.append(description);
      takes.append(row);
    }
    sections.takes = takes;
  }
  videoLinks(related, item, comparison);
  if (related.childElementCount) sections.related = related;

  sections.history = verdictHistory(item);
  if (Object.keys(item.metrics).length) {
    const metrics = el('div', null, 'review-metrics');
    const table = el('table');
    for (const [key, value] of Object.entries(item.metrics)) {
      const tr = table.insertRow();
      tr.append(el('th', key), el('td', number(value)));
    }
    metrics.append(el('h3', t('metrics')), table);
    sections.metrics = metrics;
  }
  const raw = el('details', null, 'review-raw');
  const text = JSON.stringify(recipe.raw ?? null, null, 2);
  raw.append(el('summary', t('raw')), copyButton(text, t('raw')), el('pre', text));
  sections.raw = raw;
  arrangeInfo(info, sections, signal);
  if (long) panel.append(long.info);
  comparison?.automatic();
  if (item.kind === 'longform' && item.segments.length) panel.append(saveTemplate(item.id));
  container.append(stage, reviewDivider(container, signal), panel);
  shortcuts(signal, (key, target, shift) => {
    if (shift) {
      if (!pinToggles.has(key)) return false;
      pinToggles.get(key)();
      return true;
    }
    if (key === 'Escape' && !document.querySelector(':popover-open') && comparison?.close()) return true;
    if (track && key === ' ') player.toggle();
    else if (track && key === ',') player.seekBy(-5);
    else if (track && key === '.') player.seekBy(5);
    else if (track && key === '/') player.toggleLoop();
    else if (track && key === '[') player.stepSpeed(-1);
    else if (track && key === ']') player.stepSpeed(1);
    else if (long && key === ' ') long.toggle();
    else if (long && key === ',') long.step(-1);
    else if (long && key === '.') long.step(1);
    else if (key === '1') save('pass');
    else if (key === '2') save('fail');
    else if (key === '3') reject.click();
    else if (key === 'c') newCategory.focus();
    else if (key === 'a' && item.kind === 'still') focusAttributeInput(panel);
    else if (key === 'g' || key === 'b') inputs[key === 'g' ? 'good' : 'bad'].focus();
    else if (key === 'ArrowLeft') go(item.previous);
    else if (key === 'ArrowRight') go(item.next);
    else if (key === 'u' && canUndo()) undo();
    else if (key === 'u' && !reverse.disabled) reverse.click();
    else if (toggles.has(key)) toggles.get(key)();
    else return false;
    return true;
  }, {shift:track});
  preload(item.next_media, signal);
}
