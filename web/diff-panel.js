import {followScroll} from './follow-scroll.js';
import * as prefs from './prefs.js';
import {panelDivider} from './divider.js';
import {comparisonArrangement, positionLabel} from './player-position.js';
import {t} from './i18n.js';
import {segmentName} from './timeline.js';
import {alignTags} from './comparison-diff.js';
import {button, copyButton, el} from './ui.js';

function rowDiffers(row) {
  if (row.tags) return row.tags.some(side => side.some(tag => tag.mark));
  return row.differs;
}

function sectionName(section) {
  return t(section === 'prompt' ? 'sharedPrompt' : section);
}

function segmentHeading(segment) {
  const start = segment.start_s ?? '…';
  const end = segment.end_s ?? '…';
  return segmentName(segment.idx) + ' · ' + start + '–' + end + ' s';
}

function differencesText(rows, title) {
  const lines = [title, '− ' + t('underReview') + ' · + ' + t('compared')];
  let section, segment;
  for (const row of rows) {
    if (!rowDiffers(row)) continue;
    if (row.section !== section) {
      section = row.section;
      lines.push(sectionName(section));
    }
    if (row.segment && row.segment.idx !== segment) {
      segment = row.segment.idx;
      lines.push(segmentHeading(row.segment));
    }
    const isPrompt = Boolean(row.tags);
    if (!['prompt', 'negative'].includes(row.section) || row.section === 'segment') {
      lines.push(row.field ?? row.label);
    }
    if (isPrompt) {
      const removed = row.tags[0].filter(tag => tag.mark === 'del').map(tag => tag.text);
      const added = row.tags[1].filter(tag => tag.mark === 'add').map(tag => tag.text);
      const moved = row.tags[1].filter(tag => tag.mark === 'move').map(tag => tag.text);
      if (removed.length || added.length) {
        lines.push('− ' + removed.join(', '));
        lines.push('+ ' + added.join(', '));
      } else if (moved.length) {
        lines.push('↔ ' + t('movedOnly') + ' · ' + moved.join(', '));
      }
    } else {
      lines.push('− ' + (row.left ?? ''));
      lines.push('+ ' + (row.right ?? ''));
      if (row.numeric && row.left != null && row.right != null) {
        lines.push(row.left + ' → ' + row.right);
      }
    }
  }
  return lines.join('\n');
}

export function diffPanel(rows, signal) {
  const root = el('div', null, 'diff-panel');
  const content = el('section', null, 'diff-content');
  content.tabIndex = 0;
  const differing = rows.filter(rowDiffers);
  const title = t('differences') + ' (' + differing.length + ')';
  const toggle = button(title, () => {
    const open = root.classList.toggle('expanded');
    toggle.setAttribute('aria-expanded', String(open));
    if (open) follow.refresh();
  });
  toggle.className = 'diff-toggle';
  toggle.setAttribute('aria-expanded', 'false');

  const unchanged = el('input');
  unchanged.type = 'checkbox';
  unchanged.checked = prefs.get('showUnchangedDiffFields');
  const unchangedLabel = el('label');
  unchangedLabel.append(unchanged, ' ', t('showUnchangedDiffFields'));

  const heading = el('div', null, 'diff-heading');
  const copy = copyButton(() => differencesText(rows, title), title);
  copy.textContent = t('copyDifferences');
  heading.append(el('strong', title), unchangedLabel, copy);
  content.setAttribute('aria-label', title);

  const sides = el('div', null, 'diff-sides');
  const left = el('strong');
  left.append(positionLabel('a', 'side'), ' ', t('underReview'));
  const right = el('strong');
  right.append(positionLabel('b', 'side'), ' ', t('compared'));
  sides.append(left, right);

  const body = el('div', null, 'diff-grid');
  const follow = followScroll(content, {
    find: idx => body.querySelector('.diff-segment[data-segment="' + idx + '"]'),
    offset: () => parseFloat(getComputedStyle(content).paddingTop) + sides.offsetHeight + 4,
    signal,
  });
  heading.append(follow.controls);
  function render() {
    body.replaceChildren();
    let section, segment, group;
    for (const row of rows) {
      if (!rowDiffers(row) && !unchanged.checked) continue;
      if (row.section !== section) {
        section = row.section;
        body.append(el('h3', sectionName(section), 'diff-span'));
      }
      if (row.segment && row.segment.idx !== segment) {
        segment = row.segment.idx;
        group = el('div', null, 'diff-segment');
        group.dataset.segment = segment;
        body.append(group);
        group.append(el('h4', segmentHeading(row.segment), 'diff-span'));
      }

      const field = el('div', null, 'diff-field');
      (row.segment ? group : body).append(field);
      const showField = !['prompt', 'negative'].includes(row.section) || row.section === 'segment';
      if (showField) field.append(el('strong', row.field ?? row.label));
      if (row.tags) {
        for (const side of ['left', 'right']) {
          const name = t(side === 'left' ? 'sideUnderReview' : 'sideCompared', {name: row.label});
          const copy = copyButton(row[side], name);
          copy.disabled = !row[side];
          const cell = el('div', null, 'diff-cell ' + side + ' diff-copy');
          cell.append(copy);
          field.append(cell);
        }
        for (const [leftCell, rightCell] of alignTags(row.left, row.right)) {
          for (const [cell, side] of [[leftCell, 'left'], [rightCell, 'right']]) {
            const mark = cell?.mark ?? '';
            const prefix = mark === 'del' ? '− ' : mark === 'add' ? '+ ' : mark === 'move' ? '↔ ' : '';
            const className = mark ? 'diff-' + mark : '';
            field.append(el('div', cell ? prefix + cell.text : '', 'diff-cell ' + side + ' ' + className));
          }
        }
      } else {
        const leftText = row.left ?? '—';
        const rightText = row.right ?? '—';
        field.append(
          el('div', (row.differs ? '− ' : '') + leftText, 'diff-cell left ' + (row.differs ? 'diff-del' : '')),
          el('div', (row.differs ? '+ ' : '') + rightText, 'diff-cell right ' + (row.differs ? 'diff-add' : '')),
        );
      }
    }
    if (!body.children.length) body.append(el('p', t('noPanelDifferences'), 'diff-span'));
    follow.refresh();
  }

  unchanged.onchange = () => prefs.set('showUnchangedDiffFields', unchanged.checked);
  prefs.subscribe('showUnchangedDiffFields', value => {
    unchanged.checked = value;
    render();
  }, signal);
  render();
  content.append(heading, sides, body);
  root.append(toggle, content);
  return {element: root, setSegment: follow.setCurrent};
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
      axis, side: horizontal ? 'left' : 'bottom', min: 260,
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
