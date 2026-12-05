import {t} from './i18n.js';

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function link(label, href) {
  const a = el('a', label);
  a.href = href;
  return a;
}
export function hash(page, params) {
  const search = new URLSearchParams(params).toString();
  return '#' + page + (search ? '?' + search : '');
}
export function badge(verdict) {
  const node = verdict == null ? el('span', t('pending'), 'badge') :
    verdict.passed ? el('span', t('pass'), 'badge pass') : el('span', t('fail'), 'badge fail');
  for (const r of verdict?.reasons || []) {
    const label = r.label + (r.segment_idx == null ? '' : ' · ' + t('segmentNumber', {idx:number(r.segment_idx)}));
    node.append(' ', el('small', label, 'mark ' + r.polarity));
  }
  return node;
}



export function compareMarks(a, b) {
  const collator = markCollator ||= new Intl.Collator(document.documentElement.lang);
  return Number(!a.category) - Number(!b.category) || collator.compare(a.category,b.category) ||
    collator.compare(a.label,b.label);
}
let markCollator;

export function markOptions(select, marks, selected) {
  for (const polarity of ['good', 'bad']) {
    const group = el('optgroup');
    group.label = t(polarity);
    for (const mark of marks.filter(r => r.polarity === polarity).sort(compareMarks)) {
      group.append(new Option(mark.label, mark.code));
    }
    select.append(group);
  }
  select.value = selected || '';
}

export function button(text, action, key) {
  const node = el('button', text);
  node.type = 'button';
  if (key) node.append(' ', el('kbd', key));
  node.onclick = action;
  return node;
}

export function localTime(utc) {
  return new Date(utc).toLocaleString();
}

export function number(n) {
  return n.toLocaleString(document.documentElement.lang);
}

export function filters(params) {
  const copy = new URLSearchParams(params);
  for (const key of ['id', 'queue', 'after', 'limit', 'level', 'segment']) copy.delete(key);
  return copy;
}

export function reviewLink(params, id) {
  const target = new URLSearchParams(params);
  if (id) target.set('id', id);
  else target.delete('id');
  return hash('review', target);
}

export function shortcuts(signal, handle) {
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.isComposing || e.repeat) return;
    if (e.target.closest('input, textarea, select, [contenteditable=true]')) {
      if (e.key === 'Escape') e.target.blur();
      return;
    }
    if (handle(e.key, e.target)) e.preventDefault();
  }, {signal});
}

let timer;
export function toast(message, undo, duration = 1000) {
  const node = document.querySelector('#toast');
  node.replaceChildren(message);
  if (undo) node.append(button(t('undo'), undo, 'U'));
  node.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => { node.hidden = true; }, duration);
}
