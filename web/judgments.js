import {choicePopup} from './choice-popup.js';
import {mutate, refreshMeta} from './api.js';
import {el, reviewLink, toast} from './ui.js';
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
  choicePopup(anchor, signal, {
    label: t('reject'),
    choices: ['unfitSource', 'videoAndSource'].map((key, i) => ({text: t(key), action: () => save(i === 1)})),
    closeKeys: ['3'],
  });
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
