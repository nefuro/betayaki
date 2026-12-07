import * as prefs from './prefs.js';
import {t} from './i18n.js';
import {el} from './ui.js';

export function reviewDivider(layout, signal) {
  return panelDivider(layout, signal, {
    side: 'right', min: 320, initial: () => innerWidth / 2,
    maximum: divider => layout.clientWidth - divider.offsetWidth - innerWidth * 0.3,
    storageKey: 'reviewPanelWidth'
  });
}

export function panelDivider(layout, signal, {side, min, maximum, initial, storageKey, axis = 'x', property = '--panel-width', onSize}) {
  const coordinate = e => axis === 'x' ? e.clientX : e.clientY;
  const decrease = axis === 'x' ? 'ArrowLeft' : 'ArrowUp';
  const increase = axis === 'x' ? 'ArrowRight' : 'ArrowDown';
  const direction = side === 'left' ? 1 : -1;
  const divider = el('div', null, 'panel-divider');
  divider.tabIndex = 0;
  divider.setAttribute('role', 'separator');
  divider.setAttribute('aria-orientation', axis === 'x' ? 'vertical' : 'horizontal');
  divider.setAttribute('aria-label', t('resizePanel'));
  const defaultSize = () => typeof initial === 'function' ? initial() : initial;
  let size, max;
  divider.setAttribute('aria-valuemin', min);
  function apply(value) {
    size = Math.max(min, Math.min(max, Math.round(value)));
    layout.style.setProperty(property, size + 'px');
    divider.setAttribute('aria-valuenow', size);
    onSize?.(size);
  }
  function measure() {
    max = Math.max(min, Math.floor(maximum(divider)));
    divider.setAttribute('aria-valuemax', max);
    apply(prefs.get(storageKey) ?? defaultSize());
  }
  const observer = new ResizeObserver(measure);
  observer.observe(layout);
  signal.addEventListener('abort', () => observer.disconnect(), {once: true});
  prefs.subscribe(storageKey, measure, signal);
  // The router mounts the layout after render returns.
  layout.addEventListener('mounted', measure, {once: true, signal});
  window.addEventListener('resize', measure, {signal});

  function save(value) {
    apply(value);
    prefs.set(storageKey, size);
  }
  divider.ondblclick = () => {
    prefs.reset(storageKey);
    measure();
  };
  divider.onkeydown = e => {
    const values = {[decrease]: size - direction * 16, [increase]: size + direction * 16, Home: min, End: max};
    if (!Object.hasOwn(values, e.key)) return;
    e.preventDefault();
    save(values[e.key]);
  };

  let pointer = null, origin, startSize, nextSize, frame;
  function stop() {
    cancelAnimationFrame(frame);
    frame = null;
    pointer = null;
    divider.classList.remove('dragging');
  }
  divider.onpointerdown = e => {
    if (pointer !== null || e.button !== 0) return;
    // Keep the information control focused while dragging across column widths.
    if (layout.querySelector('.review-info')?.contains(document.activeElement)) e.preventDefault();
    pointer = e.pointerId;
    origin = coordinate(e);
    startSize = size;
    divider.setPointerCapture(pointer);
    divider.classList.add('dragging');
  };
  divider.onpointermove = e => {
    if (e.pointerId !== pointer) return;
    nextSize = startSize + direction * (coordinate(e) - origin);
    if (frame == null) frame = requestAnimationFrame(() => {
      frame = null;
      apply(nextSize);
    });
  };
  divider.onpointerup = e => {
    if (e.pointerId !== pointer) return;
    stop();
    save(startSize + direction * (coordinate(e) - origin));
  };
  divider.onlostpointercapture = e => {
    if (e.pointerId !== pointer) return;
    stop();
    apply(prefs.get(storageKey) ?? defaultSize());
  };
  signal.addEventListener('abort', stop, {once: true});
  return divider;
}
