import {button, el} from './ui.js';

export function choicePopup(anchor, signal, {label, hint, choices, closeKeys = []}) {
  const popup = el('div', null, 'choice-popup');
  popup.popover = 'manual';
  popup.setAttribute('role', 'group');
  popup.setAttribute('aria-label', label);
  const lifetime = new AbortController();
  const options = {signal: lifetime.signal};
  function close(restore = true) {
    lifetime.abort();
    signal.removeEventListener('abort', dispose);
    popup.remove();
    if (restore) anchor.focus({preventScroll: true});
  }
  const dispose = () => close(false);
  signal.addEventListener('abort', dispose, {once:true});
  const buttons = choices.map(({text, action}, index) => button(text, () => {
    close();
    action();
  }, String(index + 1)));
  popup.append(...buttons);
  if (hint) popup.append(el('small', hint));
  document.body.append(popup);
  popup.showPopover();
  function place() {
    const rect = anchor.getBoundingClientRect();
    popup.style.left = Math.max(0, Math.min(rect.left, innerWidth - popup.offsetWidth)) + 'px';
    popup.style.top = Math.max(0, Math.min(innerHeight - popup.offsetHeight,
      rect.bottom + popup.offsetHeight <= innerHeight ? rect.bottom : rect.top - popup.offsetHeight)) + 'px';
  }
  place();
  window.addEventListener('resize', place, options);
  document.addEventListener('scroll', place, {...options, capture:true});
  popup.firstChild.focus({preventScroll:true});
  document.addEventListener('click', event => {
    if (popup.contains(event.target)) return;
    event.stopPropagation();
    event.preventDefault();
    close();
  }, {...options, capture:true});
  document.addEventListener('keydown', event => {
    event.stopImmediatePropagation();
    if (event.repeat) {
      event.preventDefault();
      return;
    }
    if (event.key === 'Escape' || closeKeys.includes(event.key)) close();
    else if (/^[1-9]$/.test(event.key) && buttons[Number(event.key) - 1]) buttons[Number(event.key) - 1].click();
    else if (event.key === 'Enter' && popup.contains(event.target)) event.target.closest('button')?.click();
    else if (event.key === 'Tab') {
      const index = buttons.indexOf(document.activeElement);
      const next = buttons[(index + (event.shiftKey ? -1 : 1) + buttons.length) % buttons.length];
      next.focus();
    } else return;
    event.preventDefault();
  }, {...options, capture:true});
}
