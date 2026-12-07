import {t} from './i18n.js';
import {el} from './ui.js';

const stacked = {
  side: ['top', 'bottom'], better: ['betterTop', 'betterBottom'], wins: ['topWins', 'bottomWins'],
};
const sideBySide = {
  side: ['left', 'right'], better: ['betterLeft', 'betterRight'], wins: ['leftWins', 'rightWins'],
};

export function positionText(winner, kind, portrait) {
  if (winner === 'draw') return t('draw');
  const names = portrait ? sideBySide : stacked;
  return t(names[kind][winner === 'a' ? 0 : 1]);
}

// Only the visible wording participates in the accessible name.
export function positionLabel(winner, kind) {
  if (winner === 'draw') return el('span', t('draw'));
  const label = el('span', null, 'position-label');
  label.append(el('span', positionText(winner, kind, false)), el('span', positionText(winner, kind, true)));
  return label;
}

export function savedComparison(winner) {
  const message = el('span', t('saved') + ' · ');
  message.append(positionLabel(winner, 'wins'));
  return message;
}

// Each candidate is the space left for both videos after its own panel and controls.
export function comparisonArrangement(mode, ratios, areas, previous = null) {
  if (mode === 'auto-landscape') return ratios[0] < 1 ? 'side-by-side' : 'stacked';
  if (mode !== 'auto-portrait') return mode;
  function score(width, height) {
    // Equal displayed area, with each video's original aspect ratio.
    return Math.min(...ratios.map(r => Math.min(width * width / r, height * height * r)));
  }
  const stack = areas.stacked, pair = areas['side-by-side'];
  const a = score(stack.width, Math.max(0, stack.height - stack.gap) / 2);
  const b = score(Math.max(0, pair.width - pair.gap) / 2, pair.height);
  if (previous === 'side-by-side' && a <= b * 1.05) return previous;
  if (previous === 'stacked' && b <= a * 1.05) return previous;
  return b > a ? 'side-by-side' : 'stacked';
}
