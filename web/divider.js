import {t} from './i18n.js';
import {el} from './ui.js';

export function reviewDivider(layout, signal) {
  const divider = el('div', null, 'review-divider');
  divider.tabIndex = 0;
  divider.setAttribute('role', 'separator');
  divider.setAttribute('aria-orientation', 'vertical');
  divider.setAttribute('aria-label', t('resizePanel'));
  const min = 320;
  const initial = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--panel'));
  let preferred = initial;
  try {
    const saved = Number(localStorage.getItem('reviewPanelWidth'));
    if (Number.isFinite(saved) && saved > 0) preferred = saved;
  } catch { /* Storage may be unavailable. */ }

  let width, max;
  divider.setAttribute('aria-valuemin', min);
  function apply(value) {
    width = Math.max(min, Math.min(max, Math.round(value)));
    layout.style.setProperty('--review-panel', width + 'px');
    divider.setAttribute('aria-valuenow', width);
  }
  function measure() {
    max = Math.max(min, Math.floor(layout.clientWidth - divider.offsetWidth - innerWidth * 0.3));
    divider.setAttribute('aria-valuemax', max);
    apply(preferred);
  }
  // The router mounts the layout after render returns.
  const mounted = setTimeout(measure, 0);
  window.addEventListener('resize', measure, {signal});

  function save(value) {
    apply(value);
    preferred = width;
    try { localStorage.setItem('reviewPanelWidth', width); } catch { /* Keep the in-page width. */ }
  }
  divider.ondblclick = () => save(initial);
  divider.onkeydown = e => {
    const values = {ArrowLeft: width + 16, ArrowRight: width - 16, Home: min, End: max};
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
    nextWidth = startWidth + origin - e.clientX;
    if (frame == null) frame = requestAnimationFrame(() => {
      frame = null;
      apply(nextWidth);
    });
  };
  divider.onpointerup = e => {
    if (e.pointerId !== pointer) return;
    stop();
    save(startWidth + origin - e.clientX);
  };
  divider.onlostpointercapture = e => {
    if (e.pointerId !== pointer) return;
    stop();
    apply(preferred);
  };
  signal.addEventListener('abort', () => { clearTimeout(mounted); stop(); }, {once: true});
  return divider;
}
