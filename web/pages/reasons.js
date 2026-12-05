import {api, mutate, refreshMeta} from '../api.js';
import {t} from '../i18n.js';
import {button, compareMarks, el, link, reviewLink, toast} from '../ui.js';

export async function render(container, params, signal) {
  const rows = await api('reasons', {}, {signal});
  const picker = el('select');
  for (const value of ['', 'good','bad']) picker.add(new Option(t(value || 'all'), value));
  const label = el('label', t('markPolarity'));
  label.append(picker);
  const table = el('table');
  const categories = el('datalist');
  categories.id = 'mark-categories';
  container.className = 'reason-editor';
  container.append(link(t('returnReview'), reviewLink(params, params.get('id'))), el('h1', t('editReasons')),
    label, categories, table);
  function draw() {
    table.replaceChildren();
    categories.replaceChildren(...Array.from(new Set(rows.map(r => r.category).filter(Boolean)), c => new Option(c)));
    const head = table.createTHead().insertRow();
    for (const key of ['markPolarity','reasonLabel','category','shortcut','active','save']) head.append(el('th',t(key)));
    const body = table.createTBody();
    for (const mark of rows.filter(r => !picker.value || r.polarity === picker.value).sort(compareMarks)) {
      const row = body.insertRow();
      row.insertCell().textContent = t(mark.polarity);
      function field(key, title) {
        const input = el('input');
        input.setAttribute('aria-label', t(title));
        input.value = mark[key] || '';
        row.insertCell().append(input);
        return input;
      }
      const name = field('label','reasonLabel');
      const category = field('category','category');
      category.setAttribute('list', categories.id);
      const key = field('key','shortcut');
      key.maxLength = 1;
      const active = field('active','active');
      active.type = 'checkbox';
      active.checked = Boolean(mark.active);
      row.insertCell().append(button(t('save'), async () => {
        row.inert = true;
        try {
          const changes = {key:key.value || null, active:active.checked};
          if (name.value !== mark.label) changes.label = name.value;
          if (category.value !== mark.category) changes.category = category.value;
          Object.assign(mark, await mutate('reasons/' + mark.code,'PATCH',changes));
          await refreshMeta();
          if (!signal.aborted) { draw(); toast(t('saved')); }
        } catch (e) { toast(t(e.reason || 'error')); }
        finally { row.inert = false; }
      }));
    }
  }
  picker.onchange = draw;
  draw();
}
