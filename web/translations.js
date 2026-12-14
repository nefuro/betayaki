import {api, mutate} from './api.js';
import {t} from './i18n.js';
import * as prefs from './prefs.js';
import {preferenceCheckbox} from './ui.js';

export function translationFeed(assetIds, signal, previous) {
  let result = previous ?? {units: {}, pending: [], failed: {}};
  let session;
  let loading = false;
  let unavailable = false;
  const listeners = new Set();
  const notify = () => listeners.forEach(fn => fn());
  const query = {assets: assetIds.join(',')};
  function stop() {
    session?.abort();
    session = null;
    loading = false;
    notify();
  }
  signal.addEventListener('abort', () => session?.abort(), {once: true});
  async function run(retry) {
    session?.abort();
    if (signal.aborted) return;
    session = new AbortController();
    const lifetime = session.signal;
    unavailable = false;
    loading = true;
    notify();
    let polls = 0;
    let errors = 0;
    let initial = true;
    const deadline = Date.now() + 300000;
    while (!lifetime.aborted) {
      try {
        let next;
        if (initial) {
          try {
            next = await mutate('translations', 'POST', {assets: assetIds, retry});
          } catch (error) {
            if (error.status !== 409) throw error;
          }
        }
        next ??= await api('translations', query, {signal: lifetime});
        if (lifetime.aborted) return;
        result = next;
        loading = false;
        initial = false;
        errors = 0;
        notify();
        if (!result.pending.length) return;
      } catch {
        if (lifetime.aborted) return;
        errors++;
      }
      if (errors >= 3 || Date.now() >= deadline) {
        loading = false;
        unavailable = initial;
        for (const key of result.pending) result.failed[key] = 'network';
        result.pending = [];
        notify();
        return;
      }
      await new Promise(resolve => setTimeout(resolve, polls++ < 10 ? 1500 : 3000));
    }
  }
  return {
    get target() { return result.target; },
    get snapshot() { return result; },
    state(key) {
      if (result.units[key]) return {status: 'done', ...result.units[key]};
      if (result.failed[key]) return {status: 'failed', reason: result.failed[key]};
      if (unavailable) return {status: 'failed', reason: 'network'};
      return {status: loading || result.pending.includes(key) ? 'pending' : 'none'};
    },
    onChange(fn) { listeners.add(fn); },
    start: () => run(false),
    stop,
    retry: () => run(true),
    async save(asset, key, text) {
      result.units[key] = await mutate('translations/' + key, 'PUT', {asset, text});
      notify();
    },
    async revert(key) {
      await mutate('translations/' + key, 'DELETE');
      delete result.units[key];
      await run(true);
    },
  };
}

// A pair and its single-review sections share one polling loop.
export function translationView(ids, signal, status) {
  if (!status?.configured && !status?.cached) return null;
  let feed;
  let assets = ids;
  const views = new Set();
  let active;
  signal.addEventListener('abort', () => active?.abort(), {once: true});
  function update() {
    active?.abort();
    active = new AbortController();
    feed = translationFeed(assets, active.signal, feed?.snapshot);
    feed.onChange(() => views.forEach(view => view.notify()));
    if (assets.length && [...views].some(view => view.enabled())) feed.start();
    else views.forEach(view => view.notify());
  }
  function view(pref, lifetime) {
    const listeners = new Set();
    const current = {
      get target() { return feed.target || status.target; },
      enabled: () => prefs.get(pref),
      state: key => prefs.get(pref) ? feed.state(key) : {status: 'none'},
      onChange(fn, scope = lifetime) {
        if (scope.aborted) return;
        listeners.add(fn);
        scope.addEventListener('abort', () => listeners.delete(fn), {once: true});
      },
      notify: () => listeners.forEach(fn => fn()),
      retry: () => feed.retry(),
      save: (...args) => feed.save(...args),
      revert: key => feed.revert(key),
      checkbox(head) {
        const caption = status.configured ? t('showTranslationHost', {host: status.host}) : t('showTranslation');
        const {label, input} = preferenceCheckbox(caption, prefs.get(pref), value => prefs.set(pref, value));
        label.title = status.configured ? t('translationSendsTo', {host: status.host}) : t('translationCached');
        prefs.subscribe(pref, value => { input.checked = value; }, lifetime);
        head.append(label);
      },
    };
    views.add(current);
    prefs.subscribe(pref, update, lifetime);
    lifetime.addEventListener('abort', () => views.delete(current), {once: true});
    return current;
  }
  const review = ids.length && view('showTranslationReview', signal);
  update();
  return {review, pair(pairIds, lifetime) {
    assets = pairIds;
    const diff = view('showTranslationDiff', lifetime);
    update();
    lifetime.addEventListener('abort', () => {
      assets = ids;
      if (!signal.aborted) update();
    }, {once: true});
    return diff;
  }};
}
