import {markGroups} from '../mark-groups.js';
import {api, mutate, refreshMeta} from '../api.js';
import {t} from '../i18n.js';
import {button, deleteControl, compareMarks, el, hash, link, reviewLink, toast} from '../ui.js';

export async function render(container, params, signal) {
  const domain = params.get('domain') === 'music' ? 'music' : 'visual';
  const back = new URLSearchParams(params);
  back.delete('domain');
  const domains = el('nav', null, 'segmented');
  domains.setAttribute('aria-label', t('markDomain'));
  for (const [value, key] of [['visual', 'visualMarks'], ['music', 'track']]) {
    const next = new URLSearchParams(back);
    next.set('domain', value);
    const a = link(t(key), hash('reasons', next));
    if (value === domain) a.setAttribute('aria-current', 'true');
    domains.append(a);
  }
  let [rows, groups] = await Promise.all(['reasons','categories'].map(path => api(path, {domain}, {signal})));
  const picker = el('select');
  for (const value of ['', 'good','bad']) picker.add(new Option(t(value || 'all'), value));
  const label = el('label', t('markPolarity'));
  label.append(picker);
  const table = el('table');
  const filter = el('input');
  filter.type = 'search';
  const filterLabel = el('label', t('filterLabel'));
  filterLabel.append(filter);
  const filters = el('div', null, 'filters');
  filters.append(label, filterLabel);
  const scroll = el('div', null, 'marks-scroll');
  scroll.append(table);
  const board = el('div', null, 'mark-board');
  async function reload() {
    const [meta, marks] = await Promise.all([refreshMeta(), api('reasons', {domain})]);
    rows = marks;
    groups = (domain === 'music' ? meta.music : meta).categories;
    if (!signal.aborted) draw();
  }
  const drawGroups = markGroups(board, () => reload().catch(() => toast(t('error'))));
  function markDelete(mark, compact = false) {
    return deleteControl(compact ? '×' : t('delete'), t('confirmMarkDelete', {count:mark.uses}), async () => {
      const {detached} = await mutate('reasons/' + mark.code, 'DELETE');
      await reload();
      toast(t('markDeleted', {count:detached}));
    }, compact ? t('deleteMark') : undefined);
  }
  function categoryControls(heading, group) {
    if (group.source !== 'user') heading.append(' ', el('small', t('fromConfig')));
    async function change(method, name) {
      // A trailing encoded space keeps dot-only names from becoming URL navigation.
      const segment = /^\.{1,2}$/.test(group.name) ? group.name + ' ' : group.name;
      const path = 'categories/' + encodeURIComponent(segment) + '?domain=' + domain;
      try {
        const result = await mutate(path, method, method === 'PATCH' ? {name} : undefined);
        await reload();
        if (method === 'DELETE') toast(t('categoryDeleted', {count:result.uncategorised}));
      } catch (error) { toast(t(error.reason || 'error')); }
    }
    heading.append(' ', deleteControl(t('removeCategory'),
      t('confirmCategoryDelete', {count:group.good + group.bad}), () => change('DELETE')));
    if (group.source === 'config') return;
    heading.append(' ', button(t('renameCategory'), () => {
      const form = el('form');
      const input = el('input');
      input.value = group.name;
      input.setAttribute('aria-label', t('renameCategory'));
      const submit = el('button', t('save'));
      form.append(input, submit);
      form.onsubmit = event => { event.preventDefault(); change('PATCH', input.value); };
      form.onkeydown = event => { if (event.key === 'Escape') draw(); };
      heading.replaceChildren(form);
      input.select();
    }));
  }
  container.className = 'reason-editor';
  container.append(link(t('returnReview'), reviewLink(back, params.get('id'))), el('h1', t('editReasons')),
    domains, el('p', t('dragMark')), board, el('h2', t('allMarks')), filters, scroll);
  function draw() {
    table.replaceChildren();
    board.replaceChildren();
    for (const polarity of ['good','bad']) {
      const column = el('section', null, 'mark-group ' + polarity);
      const list = el('div');
      column.append(el('h3', t(polarity)), list);
      board.append(column);
      drawGroups(list, polarity, groups, rows.filter(r => r.polarity === polarity).sort(compareMarks),
        mark => {
          const chip = el('span', null, 'edit-chip');
          const name = button(mark.label, () => {
            const category = document.getElementById('category-' + mark.code);
            if (picker.value && picker.value !== polarity) picker.value = '';
            if (!matchesLabel(mark.label)) filter.value = '';
            filterRows();
            category.focus();
          });
          name.draggable = true;
          chip.append(name, markDelete(mark, true));
          return chip;
        }, categoryControls);
    }
    const head = table.createTHead().insertRow();
    for (const key of ['markPolarity','reasonLabel','category','shortcut','active','save','delete']) head.append(el('th',t(key)));
    const body = table.createTBody();
    for (const mark of [...rows].sort(compareMarks)) {
      const row = body.insertRow();
      row.dataset.polarity = mark.polarity;
      row.dataset.label = mark.label;
      row.insertCell().textContent = t(mark.polarity);
      function field(key, title) {
        const input = el('input');
        input.setAttribute('aria-label', t(title));
        input.value = mark[key] || '';
        row.insertCell().append(input);
        return input;
      }
      const name = field('label','reasonLabel');
      const category = el('select');
      category.id = 'category-' + mark.code;
      category.setAttribute('aria-label', t('category') + ' · ' + mark.label);
      category.add(new Option(t('byRule'), ''));
      category.add(new Option(t('uncategorised'), ''));
      for (const group of groups) category.add(new Option(group.name, group.name));
      if (mark.category_source === 'rule') category.selectedIndex = 0;
      else if (mark.category) category.value = mark.category;
      else category.selectedIndex = 1;
      row.insertCell().append(category);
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
          const selected = category.selectedIndex === 0 ? null : category.value;
          if (selected !== (mark.category_source === 'rule' ? null : mark.category)) changes.category = selected;
          Object.assign(mark, await mutate('reasons/' + mark.code,'PATCH',changes));
          await reload();
          if (!signal.aborted) toast(t('saved'));
        } catch (e) { toast(t(e.reason || 'error')); }
        finally { row.inert = false; }
      }));
      row.insertCell().append(markDelete(mark));
    }
    filterRows();
  }
  function matchesLabel(value) {
    return value.toLocaleLowerCase().includes(filter.value.trim().toLocaleLowerCase());
  }
  function filterRows() {
    for (const row of table.tBodies[0].rows) {
      row.hidden = Boolean(picker.value && row.dataset.polarity !== picker.value) || !matchesLabel(row.dataset.label);
    }
  }
  picker.onchange = filterRows;
  filter.oninput = filterRows;
  draw();
}
