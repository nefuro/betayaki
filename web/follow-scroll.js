import * as prefs from './prefs.js';
import {t} from './i18n.js';
import {button, el} from './ui.js';

export function isManualScroll(scrollTop, expected) {
  return expected === null || Math.abs(scrollTop - expected) > 1;
}

export function followScroll(container, {find, offset = () => 0, signal}) {
  let current = null;
  let marked = null;
  let suspended = false;
  let expected = null;
  const controls = el('span', null, 'follow-controls');
  const checkbox = el('input');
  checkbox.type = 'checkbox';
  checkbox.checked = prefs.get('promptFollowPlayback');
  const label = el('label');
  label.append(checkbox, ' ', t('followPlayback'));
  const go = button(t('currentSegment'), resume);
  go.disabled = true;
  controls.append(label, go);

  function jump() {
    const target = find(current);
    if (!target || !container.clientHeight) return;
    const top = target.getBoundingClientRect().top - container.getBoundingClientRect().top;
    container.scrollTop = Math.max(0, top + container.scrollTop - offset());
    expected = container.scrollTop;
  }
  function resume() {
    suspended = false;
    jump();
  }
  function refresh() {
    marked?.removeAttribute('aria-current');
    marked = find(current);
    marked?.setAttribute('aria-current', 'true');
    go.disabled = !marked;
    if (checkbox.checked && !suspended) jump();
  }
  function setCurrent(id) {
    if (id === current) return;
    current = id;
    suspended = false;
    refresh();
  }
  container.addEventListener('scroll', () => {
    if (isManualScroll(container.scrollTop, expected)) suspended = true;
  }, {signal});
  checkbox.onchange = () => prefs.set('promptFollowPlayback', checkbox.checked);
  prefs.subscribe('promptFollowPlayback', value => {
    checkbox.checked = value;
    if (value) resume();
  }, signal);
  return {controls, setCurrent, refresh};
}
