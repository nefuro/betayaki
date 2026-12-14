import {api, refreshMeta} from '../api.js';
import {orderLabel} from '../browse-order.js';
import {libraryFolders} from '../library-folders.js';
import {definitions, get, reset, set, subscribe} from '../prefs.js';
import {t} from '../i18n.js';
import {button, el, hash, link} from '../ui.js';

function translationStatus(translation, status) {
  if (!status) {
    translation.append(el('p', t('translationUnavailable')));
    return;
  }
  translation.append(el('p', t(status.reason || 'translationConfigured')));
  const details = el('dl');
  for (const field of ['host', 'model', 'target', 'key_env', 'cached', 'pending', 'failed']) {
    let value = status[field];
    if (field === 'key_env' && value) value += ' · ' + t(status.key_present ? 'keySet' : 'keyMissing');
    details.append(el('dt', t(`translation_${field}`)), el('dd', String(value || (value === 0 ? 0 : '—'))));
  }
  translation.append(details);
  if (!status.configured) translation.append(el('p', t('translationSetupHint')));
  if (status.host) translation.append(el('p', t('translationPrivacy', {host: status.host})));
}

export async function render(container, params, signal) {
  container.className = 'settings-page';
  container.append(el('h1', t('settingsPage')));
  const [meta, status] = await Promise.all([refreshMeta(), api('translation').catch(() => null)]);
  if (signal.aborted) return;
  container.append(link(t('removedParts') + ' (' + meta.prompt_removals + ')', hash('removals')));
  libraryFolders(container, signal);
  for (const group of ['translationGroup', 'comparisonGroup', 'promptGroup', 'layoutGroup', 'browse']) {
    const section = el('section');
    section.append(el('h2', t(group)));
    if (group === 'translationGroup') translationStatus(section, status);
    for (const [key, spec] of Object.entries(definitions)) {
      if (spec.group !== group) continue;
      if (group === 'translationGroup' && !meta.translation.configured && !meta.translation.cached) continue;
      const row = el('div', null, 'setting-row');
      const title = el('strong', t(spec.label));
      if (group === 'translationGroup' && meta.translation.configured) {
        title.append(' · ', t('translationSendsTo', {host: meta.translation.host}));
      }
      title.id = key + '-label';
      const hint = el('small', t(spec.description));
      const caption = el('div');
      caption.append(title, hint);
      const controls = el('div', null, 'setting-controls');
      const restore = button(t('resetPref'), () => reset(key));
      restore.setAttribute('aria-label', t('resetPref') + ' · ' + t(spec.label));
      let draw;
      if (key === 'compareArrangement') {
        controls.classList.add('arrangements');
        controls.setAttribute('role', 'radiogroup');
        controls.setAttribute('aria-labelledby', title.id);
        const radios = spec.values.map(mode => {
          const label = el('label');
          const radio = el('input');
          radio.type = 'radio';
          radio.name = key;
          radio.value = mode;
          radio.onchange = () => set(key, mode);
          const diagram = el('span', null, 'schematic ' + mode);
          diagram.setAttribute('aria-hidden', 'true');
          diagram.append(el('i'), el('i'));
          const text = el('span', t(mode));
          text.append(el('small', t(mode + 'Hint')));
          label.append(radio, diagram, text);
          controls.append(label);
          return radio;
        });
        draw = value => radios.forEach(radio => radio.checked = radio.value === value);
      } else if (key === 'browseOrder') {
        const current = el('output');
        controls.append(current);
        draw = value => { current.value = orderLabel(...value.split('-')); };
      } else if (key === 'cellSize') {
        const slider = el('input');
        slider.type = 'range';
        slider.min = spec.min;
        slider.max = spec.max;
        slider.oninput = () => set(key, Number(slider.value));
        slider.setAttribute('aria-labelledby', title.id);
        const valueText = el('output');
        controls.append(slider, valueText);
        draw = value => { slider.value = value; valueText.value = value + ' px'; };
      } else if (spec.type === 'number') {
        const current = el('output');
        controls.append(current);
        draw = value => { current.value = value == null ? (key === 'reviewPanelWidth' ? '50%' : '40%') : value + ' px'; };
      } else {
        const field = el('input');
        field.type = 'checkbox';
        field.setAttribute('aria-labelledby', title.id);
        field.onchange = () => set(key, key === 'filterBar' ? (field.checked ? 'shown' : 'hidden') : field.checked);
        controls.append(field);
        draw = value => { field.checked = key === 'filterBar' ? value === 'shown' : value; };
      }
      function update(value) { draw(value); restore.hidden = value === spec.default; }
      subscribe(key, update, signal);
      update(get(key));
      controls.append(restore);
      row.append(caption, controls);
      section.append(row);
    }
    container.append(section);
  }
  const info = el('dl');
  info.append(el('dt', t('languageInfo')), el('dd', document.documentElement.lang),
    el('dt', t('serverInfo')), el('dd', new URL('.', location.href).href));
  container.append(info, el('p', t('browserOnly')));
}
