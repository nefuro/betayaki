import {t} from './i18n.js';

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('fill', 'currentColor');
  svg.setAttribute('width', '1em');
  svg.setAttribute('height', '1em');
  svg.setAttribute('viewBox', '0 0 16 16');
  svg.style.verticalAlign = '-0.125em';
  const path = document.createElementNS(svg.namespaceURI, 'path');
  path.setAttribute('d', name === 'check' ? 'M2 8l4 4L14 3l-1.4-1.2L6 9.5 3.3 6.7z' : name === 'pause'
    ? 'M3 2h4v12H3zM9 2h4v12H9z' : 'M4 2v12l10-6z');
  svg.append(path);
  return svg;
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
export function clock(seconds) {
  const whole = Math.floor(seconds);
  return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0');
}

export function badge(verdict) {
  const node = verdict == null ? el('span', t('pending'), 'badge') :
    el('span', t(verdict.outcome), 'badge ' + verdict.outcome);
  for (const r of verdict?.reasons || []) {
    const label = r.label + (r.position_s != null ? ' · ' + clock(r.position_s) : r.segment_idx == null ? '' : ' · ' + t('segmentNumber', {idx:number(r.segment_idx)}));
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

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    let field, previous;
    try {
      previous = document.activeElement;
      field = el('textarea');
      field.value = text;
      field.readOnly = true;
      field.style.top = '0';
      field.style.left = '0';
      field.style.position = 'fixed';
      field.style.opacity = '0';
      document.body.append(field);
      field.select();
      return document.execCommand('copy');
    } catch {
      return false;
    } finally {
      field?.remove();
      previous?.focus?.({preventScroll: true});
    }
  }
}

export function copyButton(source, name) {
  const copy = button(t('copy'), async () => {
    const text = typeof source === 'function' ? source() : source;
    if (text) toast(t(await copyText(text) ? 'copied' : 'copyFailed'));
  });
  copy.setAttribute('aria-label', t('copyNamed', {name}));
  return copy;
}

// A pointer toggle should return keyboard shortcuts to the page.
export function preferenceCheckbox(text, checked, change) {
  const label = el('label');
  const input = el('input');
  input.type = 'checkbox';
  input.checked = checked;
  let pointer = false;
  label.onpointerdown = () => { pointer = true; };
  label.onkeydown = () => { pointer = false; };
  input.onchange = () => {
    change(input.checked);
    if (pointer) input.blur();
    pointer = false;
  };
  label.append(input, ' ', text);
  return {label, input};
}

export function deleteControl(label, confirmation, remove, iconTitle) {
  const control = el('span', null, 'delete-control');
  let timer;
  function reset() {
    clearTimeout(timer);
    timer = undefined;
    action.textContent = label;
    if (iconTitle) {
      action.title = iconTitle;
      action.setAttribute('aria-label', iconTitle);
    }
    action.classList.remove('confirm-delete');
    if (document.activeElement === cancel) action.focus();
    cancel.hidden = true;
  }
  const action = button(label, async () => {
    if (timer === undefined) {
      action.textContent = confirmation;
      action.removeAttribute('title');
      action.removeAttribute('aria-label');
      action.classList.add('confirm-delete');
      cancel.hidden = false;
      timer = setTimeout(reset, 6000);
      return;
    }
    reset();
    action.disabled = true;
    try { await remove(); }
    catch (error) { toast(t(error.reason || 'error')); }
    finally { action.disabled = false; }
  });
  const cancel = button(t('cancelDelete'), reset);
  reset();
  control.append(action, cancel);
  control.onkeydown = event => {
    if (event.repeat && ['Enter', ' '].includes(event.key)) event.preventDefault();
    if (event.key === 'Escape') reset();
  };
  control.onfocusout = event => {
    if (!control.contains(event.relatedTarget)) reset();
  };
  return control;
}

export function localTime(utc) {
  return new Date(utc).toLocaleString();
}

export function number(n) {
  return n.toLocaleString(document.documentElement.lang);
}

export function filters(params) {
  const copy = new URLSearchParams(params);
  for (const key of ['saved', 'id', 'queue', 'after', 'limit', 'level', 'segment', 'domain']) copy.delete(key);
  return copy;
}

export function reviewLink(params, id) {
  const target = new URLSearchParams(params);
  if (id) target.set('id', id);
  else target.delete('id');
  return hash('review', target);
}

export function shortcuts(signal, handle, options = {}) {
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.isComposing || e.repeat) return;
    if (e.shiftKey && !(options.shift && /^[a-z]$/i.test(e.key))) return;
    const transportKey = e.target.closest('.comparison-strip .transport, .track-stage') &&
      (e.key.length === 1 || e.key === 'Escape');
    if (!transportKey && e.target.closest('input, textarea, select, [contenteditable=true]')) {
      if (e.key === 'Escape') e.target.blur();
      return;
    }
    if (handle(e.shiftKey ? e.key.toLowerCase() : e.key, e.target, e.shiftKey)) e.preventDefault();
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
