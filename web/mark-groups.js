import {mutate} from './api.js';
import {t} from './i18n.js';
import {el, toast} from './ui.js';

// One controller per page keeps unrelated chips out of the current drag.
export function markGroups(root, moved) {
  let drag, pending = false;
  function clear() {
    delete root.dataset.drag;
    root.querySelectorAll('.drop-hover').forEach(zone => zone.classList.remove('drop-hover'));
    drag = null;
  }
  return function render(list, polarity, categories, marks, chipFor, controls) {
    list.replaceChildren();
    const groups = [...categories].sort((a,b) => a.name.localeCompare(b.name, document.documentElement.lang));
    groups.push({name:''});
    const pills = el('div', null, 'empty-categories');
    const zones = [];
    function layout() {
      for (const {zone, chips, filtered} of zones) {
        const empty = !chips.childElementCount;
        if (empty && filtered) { zone.remove(); continue; }
        zone.classList.toggle('mark-pill', empty);
        (empty ? pills : list).append(zone);
      }
      list.append(pills);
    }
    for (const group of groups) {
      const zone = el('div', null, 'mark-zone');
      zone.dataset.polarity = polarity;
      zone.dataset.category = group.name;
      const name = group.name || t('uncategorised');
      const heading = el('div', null, 'mark-heading');
      const label = el('span', name, 'category-name');
      label.title = name;
      if (group.name && controls) {
        const details = el('details');
        const summary = el('summary');
        summary.title = t('categoryOptions', {name});
        summary.setAttribute('aria-label', summary.title);
        summary.append(label);
        const actions = el('div', null, 'category-actions');
        controls(actions, group);
        details.append(summary, actions);
        heading.append(details);
      } else heading.append(label);
      const chips = el('div', null, 'chips');
      zone.append(heading, chips);
      let filtered = false;
      for (const mark of marks.filter(m => m.category === group.name)) {
        const chip = chipFor(mark);
        if (!chip) { filtered = true; continue; }
        let suppress = false;
        if (!chip.querySelector('[draggable=true]')) chip.draggable = true;
        chip.onkeydown = chip.onpointerdown = () => { suppress = false; };
        chip.addEventListener('click', e => {
          if (suppress) { e.stopImmediatePropagation(); e.preventDefault(); }
        }, true);
        chip.ondragstart = e => {
          if (pending) { e.preventDefault(); return; }
          suppress = true;
          drag = {mark, chip, polarity};
          root.dataset.drag = polarity;
          e.dataTransfer.effectAllowed = 'move';
          e.dataTransfer.setData('text/plain', mark.code);
        };
        chip.ondragend = clear;
        chips.append(chip);
      }
      zones.push({zone, chips, filtered});
      zone.ondragover = e => {
        if (!drag) return;
        e.dataTransfer.dropEffect = drag.polarity === polarity ? 'move' : 'none';
        if (drag.polarity !== polarity) return;
        e.preventDefault();
        zone.classList.add('drop-hover');
      };
      zone.ondragleave = e => {
        if (!zone.contains(e.relatedTarget)) zone.classList.remove('drop-hover');
      };
      zone.ondrop = async e => {
        if (drag?.polarity !== polarity) return;
        e.preventDefault();
        const {mark, chip} = drag;
        clear();
        if (mark.category === group.name) return;
        const original = chip.parentNode, next = chip.nextSibling;
        chips.append(chip);
        layout();
        pending = true;
        try {
          Object.assign(mark, await mutate('reasons/' + mark.code, 'PATCH', {category:group.name}));
          moved();
        } catch (error) {
          original.insertBefore(chip, next?.parentNode === original ? next : null);
          layout();
          toast(t(error.reason || 'error'));
        } finally { pending = false; }
      };
    }
    layout();
  };
}
