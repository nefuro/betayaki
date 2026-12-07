import {t} from './i18n.js';
import {el} from './ui.js';

export function reviewDivider(layout, signal) {
  return panelDivider(layout, signal, {
    side: 'right', min: 320, initial: () => innerWidth / 2,
    maximum: divider => layout.clientWidth - divider.offsetWidth - innerWidth * 0.3,
    storageKey: 'reviewPanelWidth'
  });
}

export function panelDivider(layout, signal, {side, min, maximum, initial, storageKey}) {
  const direction = side === 'left' ? 1 : -1;
  const divider = el('div', null, 'panel-divider');
  divider.tabIndex = 0;
  divider.setAttribute('role', 'separator');
  divider.setAttribute('aria-orientation', 'vertical');
  divider.setAttribute('aria-label', t('resizePanel'));
  const defaultWidth = () => typeof initial === 'function' ? initial() : initial;
  let preferred;
  try {
    const saved = Number(localStorage.getItem(storageKey));
    if (Number.isFinite(saved) && saved > 0) preferred = saved;
  } catch { /* Storage may be unavailable. */ }

  let width, max;
  divider.setAttribute('aria-valuemin', min);
  function apply(value) {
    width = Math.max(min, Math.min(max, Math.round(value)));
    layout.style.setProperty('--panel-width', width + 'px');
    divider.setAttribute('aria-valuenow', width);
  }
  function measure() {
    max = Math.max(min, Math.floor(maximum(divider)));
    divider.setAttribute('aria-valuemax', max);
    apply(preferred ?? defaultWidth());
  }
  // The router mounts the layout after render returns.
  layout.addEventListener('mounted', measure, {once: true, signal});
  window.addEventListener('resize', measure, {signal});

  function save(value) {
    apply(value);
    preferred = width;
    try { localStorage.setItem(storageKey, width); } catch { /* Keep the in-page width. */ }
  }
  divider.ondblclick = () => {
    preferred = undefined;
    try { localStorage.removeItem(storageKey); } catch {}
    measure();
  };
  divider.onkeydown = e => {
    const values = {ArrowLeft: width - direction * 16, ArrowRight: width + direction * 16, Home: min, End: max};
    if (!Object.hasOwn(values, e.key)) return;
    e.preventDefault();
    save(values[e.key]);
  };

  let pointer = null, origin, startWidth, nextWidth, frame;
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
    origin = e.clientX;
    startWidth = width;
    divider.setPointerCapture(pointer);
    divider.classList.add('dragging');
  };
  divider.onpointermove = e => {
    if (e.pointerId !== pointer) return;
    nextWidth = startWidth + direction * (e.clientX - origin);
    if (frame == null) frame = requestAnimationFrame(() => {
      frame = null;
      apply(nextWidth);
    });
  };
  divider.onpointerup = e => {
    if (e.pointerId !== pointer) return;
    stop();
    save(startWidth + direction * (e.clientX - origin));
  };
  divider.onlostpointercapture = e => {
    if (e.pointerId !== pointer) return;
    stop();
    apply(preferred ?? defaultWidth());
  };
  signal.addEventListener('abort', stop, {once: true});
  return divider;
}
