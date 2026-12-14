import {choicePopup} from './choice-popup.js';
import {state, remove, restore, onChange} from './prompt-removals.js';
import {t} from './i18n.js';
import {button, copyText, el, hash, link, toast} from './ui.js';

// Match the normalization used by importers/prompt.py, retaining first occurrence.
export function promptTags(text) {
  const clean = (text || '').replace(/<[^>]*>/g, '')
    .replace(/:\s*[-+]?(?:\d+(?:\.\d*)?|\.\d+)[ \t]*(?=[\])},\n]|$)/g, '')
    .replace(/\\.|[\[\](){}]/g, match => match.startsWith('\\') ? match : '');
  return [...new Set(clean.split(/[,\n]|\bBREAK\b/).map(tag => tag.trim().replace(/\s+/g, ' ')).filter(Boolean))];
}

export function unitTokens(data, text) {
  if (!data) return promptTags(text).map(text => ({text}));
  const labels = new Set();
  const tokens = [];
  for (const unit of data.units) {
    if (!unit.label || labels.has(unit.label)) continue;
    labels.add(unit.label);
    tokens.push({text: unit.label, unit});
  }
  return tokens;
}

function showError(error) {
  toast(t(error.reason || 'error'));
}

function translationControl(symbol, label, action, className) {
  const control = button(symbol, action);
  control.title = label;
  control.setAttribute('aria-label', label);
  control.className = 'translation-control ' + className;
  control.tabIndex = -1;
  return control;
}

function translationLine(node, unit, context) {
  const feed = context.translations;
  const old = node.querySelector('.unit-translation');
  if (old?.querySelector('textarea') && feed?.enabled()) return;
  if (!feed) return;
  const state = feed.state(unit.key);
  const previous = old?.translationState;
  if (previous && old.lang === feed.target && previous.status === state.status && previous.text === state.text
      && previous.origin === state.origin && previous.reason === state.reason) return;
  old?.remove();
  if (state.status === 'none') return;
  const line = el('div', null, 'unit-translation');
  line.lang = feed.target;
  line.translationState = state;
  node.append(line);
  if (state.status === 'pending') {
    line.classList.add('pending');
    line.textContent = '…';
    line.setAttribute('aria-busy', 'true');
    return;
  }
  if (state.status === 'failed') {
    line.classList.add('failed');
    line.title = ({refused: t('translationRefused'), tooLong: t('translationTooLong')})[state.reason] || state.reason;
    line.append(t('translationFailed'), translationControl('↻', t('retryTranslation'), () => feed.retry(), 'unit-retry'));
    return;
  }
  function draw() {
    line.textContent = state.text;
    if (state.origin === 'manual') {
      line.append(el('small', t('translationEdited')),
        translationControl('↶', t('useMachineTranslation'), () => feed.revert(unit.key).catch(showError), 'unit-revert'));
    }
    line.append(translationControl('✎', t('editTranslation'), edit, 'unit-edit'));
  }
  function edit() {
    const input = el('textarea');
    input.maxLength = 2000;
    input.value = state.text;
    input.setAttribute('aria-label', t('editTranslation'));
    function cancel() {
      draw();
      node.focus();
    }
    async function save() {
      try {
        input.disabled = true;
        await feed.save(context.asset.id, unit.key, input.value);
        line.remove();
        translationLine(node, unit, context);
        node.focus({preventScroll: true});
      } catch (error) {
        input.disabled = false;
        showError(error);
      }
    }
    input.onkeydown = event => {
      event.stopPropagation();
      if (event.isComposing) return;
      if (event.key === 'Escape') cancel();
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        save();
      }
    };
    line.replaceChildren(input, button(t('save'), save), button(t('cancelDelete'), cancel));
    input.focus();
  }
  draw();
}

function unitNode(unit, context, tag, prefix = '') {
  const {asset, field, segment, signal} = context;
  const node = el(tag, prefix, 'unit');
  const rows = state(asset, field === 'negative', unit.key);
  const label = context.links ? link(unit.label, hash('browse', {tag: unit.label})) : el('span', unit.label);
  label.className = 'unit-text';
  if (context.links) label.tabIndex = -1;
  let scope;
  if (rows.length) {
    const del = el('del');
    del.append(label);
    node.append(del);
    node.classList.add('removed');
    scope = rows.some(row => row.scope === 'all') ? t('allSubjects') : t('thisSubjectOnly', {subject: asset.subject});
    if (!context.compact) node.append(el('small', scope, 'unit-scope'));
  } else node.append(label);
  if (!unit.key) return node;
  node.dataset.key = unit.key;
  node.tabIndex = -1;
  function activate() {
    node.focus({preventScroll: true});
    if (rows.length) return restore(rows).catch(showError);
    const scopes = asset.subject ? ['subject', 'all'] : ['all'];
    choicePopup(node, signal, {
      label: t('removeFromFuture'), hint: t('removeHint'),
      choices: scopes.map(scope => ({
        text: scope === 'all' ? t('allSubjects') : t('thisSubjectOnly', {subject: asset.subject}),
        action: () => remove(asset, field, segment, unit.key, scope).catch(showError),
      })),
    });
  }
  const compactRestore = context.compact && rows.length;
  const restoreLabel = compactRestore ? '↶' : t('restore');
  const control = button(rows.length ? restoreLabel : '×', activate);
  if (compactRestore) {
    control.title = scope;
    control.setAttribute('aria-description', scope);
  }
  control.className = rows.length ? 'unit-restore' : 'unit-remove';
  control.setAttribute('aria-label', t(rows.length ? 'restoreUnitNamed' : 'removeUnitNamed', {text: unit.label.slice(0, 80)}));
  control.tabIndex = -1;
  node.append(control);
  node.refreshTranslation = () => translationLine(node, unit, context);
  node.refreshTranslation();
  node.onkeydown = event => {
    const action = event.shiftKey ? '.unit-revert' : '.unit-edit, .unit-retry';
    if (event.key.toLowerCase() === 'e' && event.target === node && node.querySelector(action)) {
      event.preventDefault();
      event.stopPropagation();
      node.querySelector(action).click();
    } else if (event.key === 'Delete') {
      event.preventDefault();
      activate();
    } else if (event.key === 'Enter' && context.links && event.target === node) {
      event.preventDefault();
      label.click();
    }
  };
  return node;
}

export function unitGroup(nodes, selected = 0) {
  nodes.forEach((node, i) => {
    node.tabIndex = i === selected ? 0 : -1;
    node.addEventListener('focusin', () => {
      nodes.forEach(other => { other.tabIndex = other === node ? 0 : -1; });
    });
    node.addEventListener('keydown', event => {
      const steps = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1};
      if (!Object.hasOwn(steps, event.key)) return;
      event.preventDefault();
      nodes[(i + steps[event.key] + nodes.length) % nodes.length].focus();
    });
  });
}

export function promptUnits(data, context) {
  const root = el('div', null, 'units ' + data.mode);
  function draw() {
    const old = [...root.querySelectorAll('[data-key]')];
    const selected = Math.max(0, old.findIndex(node => node.tabIndex === 0));
    const focused = root.contains(document.activeElement);
    const links = context.links && data.mode === 'tags';
    root.replaceChildren(...data.units.filter(unit => unit.label).map(unit =>
      unitNode(unit, {...context, links}, data.mode === 'tags' ? 'span' : 'div')));
    const nodes = [...root.querySelectorAll('[data-key]')];
    unitGroup(nodes, selected);
    if (focused) nodes[selected]?.focus({preventScroll: true});
  }
  context.translations?.onChange(() => {
    for (const node of root.querySelectorAll('[data-key]')) node.refreshTranslation();
  }, context.signal);
  onChange(draw, context.signal);
  draw();
  return root;
}

export function unitCell(cell, context) {
  const prefix = {del: '− ', add: '+ ', move: '↔ '}[cell?.mark] || '';
  return cell?.unit ? unitNode(cell.unit, {...context, compact: true}, 'span', prefix) : (cell ? prefix + cell.text : '');
}

export function removedText(data, asset, negative) {
  const fragment = document.createDocumentFragment();
  for (const unit of data.units) {
    fragment.append(state(asset, negative, unit.key).length ? el('del', unit.text) : unit.text, unit.sep);
  }
  return fragment;
}

export function cleanedCopy(data, {asset, field, segment, signal}, name, subscribe = true) {
  const copy = button(t('copyWithoutRemoved'), async () => {
    try {
      const {api} = await import('./api.js');
      const fresh = await api('assets/' + asset.id + '/prompt-units');
      const block = field === 'segment' ? fresh.segments[segment] : fresh[field];
      const text = block.cleaned ?? block.units.map(unit => unit.text + unit.sep).join('');
      toast(t(await copyText(text) ? 'copied' : 'copyFailed'));
    } catch (error) { showError(error); }
  });
  copy.setAttribute('aria-label', t('copyNamed', {name: t('withoutRemoved', {name})}));
  function draw() {
    copy.hidden = !data?.units.some(u => state(asset, field === 'negative', u.key).length);
  }
  if (subscribe) onChange(draw, signal);
  draw();
  return copy;
}
