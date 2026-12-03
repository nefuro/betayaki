import {mutate} from './api.js';
import {t} from './i18n.js';
import {el, hash} from './ui.js';

export function saveTemplate(assetId) {
  const form = el('form', null, 'filters');
  const label = el('label', t('name'));
  const name = el('input');
  name.required = true;
  label.append(name);
  const submit = el('button',t('saveTemplate'));
  submit.type = 'submit';
  const status = el('output');
  form.append(label,submit,status);
  form.onsubmit = async e => {
    e.preventDefault();
    submit.disabled = true;
    try {
      const row = await mutate('templates','POST',{asset_id:assetId,name:name.value.trim()});
      location.hash = hash('statistics',{tab:'templates',template:row.id});
    } catch (error) {
      status.textContent = t(error.message === '409' ? 'duplicateTemplate' : 'error');
    } finally { submit.disabled = false; }
  };
  return form;
}
