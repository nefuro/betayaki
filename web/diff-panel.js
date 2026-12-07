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
