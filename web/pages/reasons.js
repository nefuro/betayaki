import {api, mutate, refreshMeta} from '../api.js';
import {t} from '../i18n.js';
import {el, link, reviewLink, shortcuts, toast} from '../ui.js';

export async function render(container, params, signal) {
  const level = params.get('level') || 'still';
  params.delete('level');
  container.className = 'reason-editor';
  container.append(link(t('returnReview'), reviewLink(params, params.get('id'))), el('h1', t('editReasons')));
  const picker = el('select');
  for (const kind of ['still', 'clip', 'longform']) picker.add(new Option(t(kind), kind));
  picker.value = level;
  const label = el('label', t('kind'));
  label.append(picker);
  const list = el('div');
  container.append(label, list);
  const field = (title, value) => {
    const label = el('label', title);
    const input = el('input');
    input.required = true;
    input.value = value;
    label.append(input);
    return [label, input];
  };
  let rows = await api('reasons');
  function draw() {
    list.replaceChildren();
    for (const reason of [...rows.filter(r => r.level === picker.value), null]) {
      const form = el('form', null, 'reason-row');
      const [nameLabel, name] = field(t('reasonLabel'), reason?.label || '');
      const [keyLabel, key] = field(t('shortcut'), reason?.key || '');
      key.maxLength = 1;
      key.pattern = '[a-tv-zA-TV-Z]';
      const save = el('button', reason ? t('save') : t('add'));
      const error = el('span', '', 'error');
      error.setAttribute('role', 'alert');
      async function submit(data) {
        if (form.inert) return;
        form.inert = true;
        try {
          const updated = await mutate(reason ? 'reasons/' + reason.code : 'reasons', reason ? 'PATCH' : 'POST', data);
          if (reason) Object.assign(reason, updated);
          else rows.push(updated);
          await refreshMeta();
          if (!signal.aborted) { draw(); toast(t('saved')); }
        } catch (e) {
          error.textContent = e.message === '409' ? t('reasonConflict') : t('reasonInvalid');
        } finally { form.inert = false; }
      }
      form.onsubmit = e => {
        e.preventDefault();
        submit(reason ? {label: name.value, key: key.value} : {level: picker.value, label: name.value, key: key.value});
      };
      form.append(nameLabel, keyLabel, save);
      if (reason) {
        const toggle = el('button', reason.active ? t('deactivate') : t('reactivate'));
        toggle.type = 'button';
        toggle.onclick = () => submit({active: !reason.active});
        form.append(toggle);
      }
      form.append(error);
      list.append(form);
    }
  }
  picker.onchange = draw;
  draw();
  shortcuts(signal, () => false);
}
