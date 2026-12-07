import {wordDiff} from './comparison-diff.js';
import {positionLabel} from './player-position.js';
import {button, el} from './ui.js';
import {t} from './i18n.js';

const signs = {add: '+', del: '−', move: '↔'};

function highlighted(text, mark) {
  return el('span', (signs[mark] || '') + text, mark ? 'diff-' + mark : '');
}

export function comparisonSection(section, rows) {
  const root = el('section', null, 'diff-section');
  const heading = el('h3', t(section === 'prompt' ? 'sharedPrompt' : section));
  const labels = el('div', null, 'diff-pair');
  for (const [side, title] of [['a','underReview'], ['b','compared']]) {
    const label = el('small', t(title) + ' · ');
    label.append(positionLabel(side, 'side'));
    labels.append(label);
  }
  root.append(heading, labels);
  let raw = false;
  const body = el('div');
  function draw() {
    body.replaceChildren();
    for (const row of rows) {
      const group = el('div', null, 'diff-row');
      const identical = row.tags && !raw ? row.tags.every(side => side.every(token => !token.mark)) : !row.differs;
      group.classList.toggle('identical', identical);
      if (row.label !== heading.textContent) group.append(el('strong', row.label));
      const pair = el('div', null, 'diff-pair');
      const tokens = row.tags && (raw ? wordDiff(row.left, row.right) : row.tags);
      for (const [index, value] of [row.left, row.right].entries()) {
        const cell = el('div');
        if (tokens?.[index].length) {
          tokens[index].forEach(({text, mark}, i) => {
            if (i && !raw) cell.append(', ');
            cell.append(highlighted(text, mark));
          });
        } else if (value == null || value === '') cell.append('—');
        else {
          const arrow = index && row.direction ? (row.direction > 0 ? '↑ ' : '↓ ') : '';
          cell.append(highlighted(arrow + value, row.differs ? (index ? 'add' : 'del') : ''));
        }
        pair.append(cell);
      }
      group.append(pair);
      body.append(group);
    }
  }
  if (rows.some(row => row.tags)) {
    const toggle = button(t('rawText'), () => {
      raw = !raw;
      toggle.setAttribute('aria-pressed', raw);
      draw();
    });
    toggle.setAttribute('aria-pressed', 'false');
    root.insertBefore(toggle, labels);
  }
  draw();
  root.append(body);
  return root;
}
