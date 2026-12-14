import * as prefs from './prefs.js';
import {t} from './i18n.js';
import {button, el, preferenceCheckbox} from './ui.js';

export function isManualScroll(scrollTop, expected) {
  return expected === null || Math.abs(scrollTop - expected) > 1;
}

export function followScroll(container, {find, offset = () => 0, name, deferFirst = false, signal}) {
  let current = null;
  let marked = null;
  let suspended = false;
  let ready = !deferFirst;
  let width, height;
  let expected = null;
  const controls = el('span', null, 'follow-controls');
  const {label, input} = preferenceCheckbox(t('followPlayback'), prefs.get('promptFollowPlayback'),
    value => prefs.set('promptFollowPlayback', value));
  const go = button(t('currentSegment'), resume);
  if (name) {
    input.setAttribute('aria-label', t('followPlayback') + ' · ' + name);
    go.setAttribute('aria-label', t('currentSegment') + ' · ' + name);
  }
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
    ready = true;
    suspended = false;
    jump();
  }
  function refresh() {
    marked?.removeAttribute('aria-current');
    marked = find(current);
    marked?.setAttribute('aria-current', 'true');
    go.disabled = !marked;
    if (input.checked && ready && !suspended) jump();
  }
  function setCurrent(id) {
    if (id === current) return;
    if (current !== null) ready = true;
    current = id;
    suspended = false;
    refresh();
  }
  container.addEventListener('scroll', () => {
    if (width !== container.clientWidth || height !== container.clientHeight) return;
    if (isManualScroll(container.scrollTop, expected)) suspended = true;
  }, {signal});
  const observer = new ResizeObserver(() => {
    const wasHidden = height === 0;
    width = container.clientWidth;
    height = container.clientHeight;
    expected = container.scrollTop;
    if (!height || !input.checked) return;
    if (wasHidden) resume();
    else if (ready && !suspended) jump();
  });
  observer.observe(container);
  signal.addEventListener('abort', () => observer.disconnect(), {once: true});
  prefs.subscribe('promptFollowPlayback', value => {
    input.checked = value;
    if (value && ready) resume();
  }, signal);
  return {controls, setCurrent, refresh};
}
