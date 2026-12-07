import {positionLabel, savedComparison} from './player-position.js';
import {segmentName} from './timeline.js';
import {api, mutate} from './api.js';
import {differences, changeSummary} from './comparison-diff.js';
import {t} from './i18n.js';
import {transport} from './transport.js';
import {badge, button, compareMarks, el, hash, link, localTime, number, reviewLink, toast} from './ui.js';

const closedAssets = new Set();

export function reviewComparison(item, facets, media, stage, signal, update) {
  const frame = el('div', null, 'review-frame');
  const sides = el('div', null, 'review-players');
  const side = el('section');
  stage.prepend(frame);
  side.append(media);
  sides.append(side);
  const header = el('div', null, 'comparison-header');
  const label = el('label');
  const previous = el('input');
  previous.type = 'checkbox';
  previous.checked = true;
  try { previous.checked = localStorage.getItem('reviewComparePrevious') !== 'false'; } catch {}
  previous.disabled = !item.previous_version;
  label.title = previous.disabled ? t('noPrevious') + '. ' + t('previousHint') : t('previousHint');
  previous.title = label.title;
  label.append(previous, t('comparePrevious'));
  const legend = el('span', t('diffLegend'));
  const filter = el('label');
  const only = el('input');
  only.type = 'checkbox';
  filter.append(only, t('differencesOnly'));
  filter.hidden = legend.hidden = true;
  only.onchange = () => stage.parentElement.classList.toggle('differences-only', only.checked);
  header.append(label, filter, legend);
  frame.append(header, sides);
  const buttons = new Map();
  const closedKey = 'reviewComparisonClosed.' + item.id;
  try { if (sessionStorage.getItem(closedKey)) closedAssets.add(item.id); } catch {}
  function rememberClosed(closed) {
    if (closed) closedAssets.add(item.id);
    else closedAssets.delete(item.id);
    try {
      if (closed) sessionStorage.setItem(closedKey, '1');
      else sessionStorage.removeItem(closedKey);
    } catch {}
  }
  function automatic() {
    if (previous.checked && item.previous_version && !closedAssets.has(item.id)) {
      open(item.previous_version.id, buttons.get(item.previous_version.id), true);
    }
  }
  previous.onchange = () => {
    try { localStorage.setItem('reviewComparePrevious', previous.checked); } catch {}
    rememberClosed(false);
    if (previous.checked) automatic();
    else close(false);
  };
  let request = 0;
  let session;
  let activeButton;
  let shared;

  const showGood = el('input');
  showGood.type = 'checkbox';
  try { showGood.checked = localStorage.getItem('reviewShowGood') === 'true'; } catch {}
  showGood.onchange = () => {
    try { localStorage.setItem('reviewShowGood', String(showGood.checked)); } catch {}
  };

  function marks(asset, lifetime) {
    const summary = el('span', null, 'sibling-marks');
    const verdict = asset.latest_verdict;
    if (!verdict) return summary;
    const sorted = [...verdict.reasons].sort(compareMarks);
    let expanded = false;
    function draw() {
      const visible = sorted.filter(mark => showGood.checked || mark.polarity === 'bad');
      summary.replaceChildren(badge({outcome: verdict.outcome}));
      for (const mark of expanded ? visible : visible.slice(0, 6)) {
        const chip = el('span', mark.label, 'mark ' + mark.polarity);
        if (mark.segment_idx != null) chip.append(' ', el('small', segmentName(mark.segment_idx)));
        summary.append(chip);
      }
      if (!expanded && visible.length > 6) {
        summary.append(button('+' + number(visible.length - 6), () => { expanded = true; draw(); }));
      }
    }
    showGood.addEventListener('change', draw, {signal: lifetime});
    draw();
    return summary;
  }

  function appendSiblings(panel) {
    const heading = el('div', null, 'row');
    const label = el('label');
    label.append(showGood, t('includeGood'));
    heading.append(el('h3', t('sameSource')), label);
    panel.append(heading);
    for (const other of item.siblings) {
      const row = el('p', null, 'sibling-row');
      const description = el('span');
      description.append(link(other.relpath, reviewLink({}, other.id)), ' ', marks(other, signal));
      const when = el('small', other.generation_time == null ? t('unknown') : localTime(other.generation_time * 1000));
      if (other.id === item.previous_version?.id) when.append(' · ', el('strong', t('previousVersion')));
      description.append(el('br'), when);
      const action = button(t('compare'), () => open(other.id, action));
      buttons.set(other.id, action);
      action.setAttribute('aria-label', t('compare') + ' · ' + other.relpath);
      action.setAttribute('aria-pressed', 'false');
      row.append(description, action);
      panel.append(row);
    }
  }

  function close(manual = true, changing = false) {
    request++;
    if (!session) return false;
    if (manual) rememberClosed(true);
    session.abort();
    session = shared = null;
    filter.hidden = legend.hidden = true;
    if (!signal.aborted && !changing) update(null);
    activeButton?.setAttribute('aria-pressed', 'false');
    return true;
  }
  signal.addEventListener('abort', () => close(false), {once: true});

  async function open(id, action, atStart = false) {
    const token = ++request;
    if (session && action === activeButton) return;
    try {
      const other = await api('assets/' + id);
      if (signal.aborted || token !== request) return;
      close(false, true);
      rememberClosed(false);
      if (atStart) { media.pause(); media.currentTime = 0; }
      session = new AbortController();
      activeButton = action;
      action?.setAttribute('aria-pressed', 'true');
      const muted = media.muted;
      media.controls = false;
      sides.classList.add('compare-players');
      const strip = el('div', null, 'comparison-strip');
      frame.append(strip);
      shared = transport(strip, [item, other], facets, session.signal, {sides, side, media, marks});
      const rows = differences(item, other, facets);
      const changed = changeSummary(rows);
      filter.hidden = legend.hidden = false;
      update(rows);
      const actions = el('div', null, 'row');
      const status = el('span');
      status.setAttribute('role', 'status');
      let timer;
      async function record(winner, undoId) {
        if (actions.inert) return;
        actions.inert = true;
        clearTimeout(timer);
        try {
          if (undoId) {
            await mutate('comparisons/' + undoId, 'DELETE');
            status.replaceChildren(t('undone'));
          } else {
            const result = await mutate('comparisons', 'POST', {a_id: item.id, b_id: id, changed, winner, note: ''});
            status.replaceChildren(savedComparison(winner), ' ', button(t('undo'), () => record(null, result.id)));
          }
          if (strip.isConnected) timer = setTimeout(() => status.replaceChildren(), 8000);
        } catch { if (strip.isConnected) toast(t('error')); }
        finally { actions.inert = false; }
      }
      for (const winner of ['a', 'b', 'draw']) {
        const action = button('', () => record(winner));
        action.append(positionLabel(winner, 'better'));
        actions.append(action);
      }
      actions.append(link(t('fullComparison'), hash('compare', {a: item.id, b: id})),
        button(t('closeComparison'), close), status);
      strip.append(actions);
      session.signal.addEventListener('abort', () => {
        clearTimeout(timer);
        strip.remove();
        sides.classList.remove('compare-players', 'portrait-pair');
        media.controls = true;
        media.muted = muted;
      }, {once: true});
    } catch { if (!signal.aborted) toast(t('error')); }
  }

  function toggle() {
    if (shared) shared();
    else if (media.paused) media.play().catch(() => toast(t('error')));
    else media.pause();
  }
  return {appendSiblings, close, toggle, automatic};
}
