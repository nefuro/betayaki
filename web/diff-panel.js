import * as prefs from './prefs.js';
import {panelDivider} from './divider.js';
import {comparisonArrangement} from './player-position.js';
import {t} from './i18n.js';
import {segmentName} from './timeline.js';
import {button, el, toast} from './ui.js';

function valueLines(row) {
  if (row.tags) {
    const edits = row.tags.map(side => side.filter(tag => ['del', 'add'].includes(tag.mark)));
    if (edits.some(side => side.length)) {
      return edits.map(side => side.map(tag => tag.text).join(', '));
    }
    const moved = row.tags[1].filter(tag => tag.mark === 'move');
    return moved.length ? ['↔ ' + t('movedOnly') + ' · ' + moved.map(tag => tag.text).join(', ')] : [];
  }
  return row.differs ? [row.left ?? '', row.right ?? ''] : [];
}

export function diffPanel(rows) {
  const root = el('div', null, 'diff-panel');
  const content = el('section', null, 'diff-content');
  const body = el('div');
  const lines = [];
  function line(parent, tag, text, cls) {
    parent.append(el(tag, text, cls));
    lines.push(text);
  }

  let section, segment, count = 0;
  for (const row of rows) {
    const values = valueLines(row);
    if (!values.length) continue;
    count++;
    if (row.section !== section) {
      section = row.section;
      line(body, 'h3', t(section === 'prompt' ? 'sharedPrompt' : section));
    }
    if (row.segment && row.segment.idx !== segment) {
      const {idx, start_s, end_s} = row.segment;
      segment = idx;
      line(body, 'h4', segmentName(idx) + ' · ' + (start_s ?? '…') + '–' + (end_s ?? '…') + ' s');
    }
    const field = el('div', null, 'diff-field');
    body.append(field);
    if (section !== 'prompt' && section !== 'negative') line(field, 'strong', row.field ?? row.label);
    if (values.length === 1) line(field, 'div', values[0], 'diff-note');
    else {
      line(field, 'div', '− ' + (values[0] || '—'), 'diff-del');
      line(field, 'div', '+ ' + (values[1] || '—'), 'diff-add');
      if (row.numeric && values.every(value => value !== '')) {
        line(field, 'small', values.join(' → '), 'diff-note');
      }
    }
  }
  if (!count) line(body, 'p', t('noPanelDifferences'));
  const title = t('differences') + ' (' + count + ')';
  const legend = '− ' + t('underReview') + ' · + ' + t('compared');
  const heading = el('div', null, 'diff-heading');
  const toggle = button(title, () => {
    const open = root.classList.toggle('expanded');
    toggle.setAttribute('aria-expanded', String(open));
  });
  toggle.className = 'diff-toggle';
  toggle.setAttribute('aria-expanded', 'false');
  const copy = button(t('copyDifferences'), async () => {
    try {
      await navigator.clipboard.writeText([title, legend, ...lines].join('\n'));
      toast(t('copied'));
    } catch { toast(t('copyFailed')); }
  });
  heading.append(el('strong', title), el('small', legend), copy);
  content.setAttribute('aria-label', title);
  content.append(heading, body);
  root.append(toggle, content);
  return root;
}

export function comparisonLayout(area, sides, panel, items, players, signal) {
  const gap = 6;
  const dividers = [];
  const sizes = {};
  let previous, lastMode, pending;
  function schedule() {
    if (pending == null) pending = requestAnimationFrame(() => {
      pending = null;
      arrange();
    });
  }
  function arrange() {
    const width = area.clientWidth, height = area.clientHeight;
    if (!width || !height || sizes.x == null || sizes.y == null) return;
    const mode = prefs.get('compareArrangement');
    const ratios = items.map((item, i) => item.width > 0 && item.height > 0
      ? item.width / item.height : players[i].videoWidth / players[i].videoHeight || 1);
    const playerGap = parseFloat(getComputedStyle(sides).gap);
    const stackCollapsed = width < 450, pairCollapsed = height < 450;
    const buttonHeight = stackCollapsed || pairCollapsed ? railButtonHeight() : 0;
    const areas = {
      stacked: {width: width - (stackCollapsed ? 0 : sizes.x + gap),
        height: height - (stackCollapsed ? buttonHeight : 0), gap: playerGap},
      'side-by-side': {width, height: height - (pairCollapsed ? buttonHeight : sizes.y + gap), gap: playerGap},
    };
    previous = comparisonArrangement(mode, ratios, areas, lastMode === mode ? previous : null);
    lastMode = mode;
    const pair = previous === 'side-by-side';
    const collapsed = pair ? pairCollapsed : stackCollapsed;
    area.classList.toggle('collapsed', collapsed);
    sides.classList.toggle('portrait-pair', pair);
    dividers[0].hidden = collapsed || pair;
    dividers[1].hidden = collapsed || !pair;
  }
  // Measure the collapsed button at the actual rail width before choosing a candidate.
  function railButtonHeight() {
    const toggle = panel.querySelector('.diff-toggle');
    toggle.style.display = 'block';
    const height = toggle.offsetHeight;
    toggle.style.removeProperty('display');
    return height;
  }
  for (const axis of ['x', 'y']) {
    const horizontal = axis === 'x';
    const extent = () => horizontal ? area.clientWidth : area.clientHeight;
    const divider = panelDivider(area, signal, {
      axis, side: horizontal ? 'left' : 'bottom', min: 120,
      storageKey: horizontal ? 'diffPanelWidth' : 'diffPanelHeight',
      property: horizontal ? '--diff-width' : '--diff-height',
      initial: () => extent() * 0.4, maximum: () => extent() * 0.6 - gap,
      onSize: value => { sizes[axis] = value; schedule(); },
    });
    dividers.push(divider);
    area.append(divider);
  }
  prefs.subscribe('compareArrangement', schedule, signal);
  players.forEach(video => video.addEventListener('loadedmetadata', schedule, {signal}));
  signal.addEventListener('abort', () => {
    cancelAnimationFrame(pending);
    dividers.forEach(node => node.remove());
    area.classList.remove('collapsed');
  }, {once: true});
}
