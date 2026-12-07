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
