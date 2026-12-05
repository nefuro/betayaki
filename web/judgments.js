import {mutate, refreshMeta} from './api.js';
import {reviewLink, toast} from './ui.js';
import {t} from './i18n.js';

let last;
let saving = false;
export function canUndo() { return Boolean(last); }

export async function judge(id, params, data, done) {
  if (saving) return;
  saving = true;
  try {
    await mutate('assets/' + id + '/verdict', 'POST', data);
    last = {id, params: new URLSearchParams(params)};
    refreshMeta();
    toast(data.passed ? t('passedToast') : t('failedToast'), () => undo());
    await done();
  } catch (error) {
    toast(t(error.reason === 'mark_unavailable' ? 'mark_unavailable' : 'error'));
  } finally {
    saving = false;
  }
}

export async function undo(fallback) {
  const target = last || fallback;
  if (!target || saving) return;
  saving = true;
  try {
    await mutate('assets/' + target.id + '/verdict', 'DELETE');
    last = null;
    refreshMeta();
    toast(t('undone'));
    const url = reviewLink(target.params, target.id);
    if (location.hash === url) window.dispatchEvent(new Event('hashchange'));
    else location.hash = url;
  } catch {
    toast(t('error'));
  } finally {
    saving = false;
  }
}
