import {mutate, refreshMeta} from './api.js';
import {button, el, reviewLink, toast} from './ui.js';
import {t} from './i18n.js';

let last;
let draft;
let notice;
let saving = false;

export function takeDraft(id) {
  if (draft?.id !== id) return;
  const result = draft;
  draft = null;
  return result;
}

export function dismissUndo() {
  notice?.remove();
  notice = null;
  last = null;
}

function showUndo(filename, outcome) {
  notice?.remove();
  const button = document.createElement('button');
  notice = button;
  button.className = 'floating-undo';
  button.textContent = t(outcome) + ' · ' + filename + ' · ' + t('undo') + ' (U)';
  button.onclick = () => undo();
  const bar = document.createElement('span');
  button.append(bar);
  document.body.append(button);
  const countdown = bar.animate([{transform:'scaleX(1)'}, {transform:'scaleX(0)'}], 8000);
  countdown.onfinish = () => {
    if (notice !== button) return;
    dismissUndo();
  };
  function pause() {
    if (button.matches(':hover, :focus')) countdown.pause();
    else countdown.play();
  }
  for (const event of ['mouseenter','mouseleave','focus','blur']) button.addEventListener(event, pause);
}
export function rejectChoices(asset, anchor, signal, save) {
  if (asset.kind === 'still' || !asset.parent_id) { save(false); return; }
  const popup = el('div', null, 'reject-choices');
  popup.popover = 'manual';
  popup.setAttribute('role', 'group');
  popup.setAttribute('aria-label', t('reject'));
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
  for (const [index, label] of ['unfitSource', 'videoAndSource'].entries()) {
    popup.append(button(t(label), () => { close(); save(index === 1); }, String(index + 1)));
  }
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
    if (event.repeat) { event.preventDefault(); return; }
    if (event.key === 'Escape' || event.key === '3') close();
    else if (['1','2'].includes(event.key)) popup.children[Number(event.key) - 1].click();
    else if (event.key === 'Enter' && popup.contains(event.target)) event.target.closest('button')?.click();
    else if (event.key === 'Tab') {
      const next = document.activeElement === popup.firstChild ? popup.lastChild : popup.firstChild;
      next.focus();
    } else return;
    event.preventDefault();
  }, {...options, capture:true});
}

export function canUndo() { return Boolean(last); }

export async function judge(asset, params, data, done) {
  if (saving) return;
  saving = true;
  try {
    const id = asset.id;
    const saved = await mutate('assets/' + id + '/verdict', 'POST', data);
    last = {id, verdictId:saved.id, params: new URLSearchParams(params)};
    refreshMeta();
    let message = data.outcome;
    if (data.reject_source) message = 'rejectedBoth';
    else if (data.outcome === 'reject' && asset.parent_id && asset.kind !== 'still') message = 'unfitSource';
    showUndo(asset.relpath.split('/').pop(), message);
    await done();
  } catch (error) {
    toast(t(error.reason === 'mark_unavailable' ? 'mark_unavailable' : 'error'));
  } finally {
    saving = false;
  }
}

export async function undo(fallback) {
  const target = fallback || last;
  if (!target || saving) return;
  saving = true;
  try {
    const query = target.verdictId ? '?verdict_id=' + target.verdictId : '';
    const removed = await mutate('assets/' + target.id + '/verdict' + query, 'DELETE');
    draft = {...removed, id:target.id};
    dismissUndo();
    refreshMeta();
    toast(t(removed.source_preserved ? 'sourcePreserved' : 'undone'));
    const url = reviewLink(target.params, target.id);
    if (location.hash === url) window.dispatchEvent(new Event('hashchange'));
    else location.hash = url;
  } catch {
    toast(t('error'));
  } finally {
    saving = false;
  }
}
