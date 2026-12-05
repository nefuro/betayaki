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
    for (const group of groups) {
      const zone = el('section', null, 'mark-zone');
      zone.dataset.polarity = polarity;
      const heading = el('h4', group.name || t('uncategorised'));
      if (group.name && controls) controls(heading, group);
      const chips = el('div', null, 'chips');
      zone.append(heading, chips);
      list.append(zone);
      for (const mark of marks.filter(m => m.category === group.name)) {
        const chip = chipFor(mark);
        let suppress = false;
        chip.draggable = true;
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
        pending = true;
        try {
          Object.assign(mark, await mutate('reasons/' + mark.code, 'PATCH', {category:group.name}));
          moved();
        } catch (error) {
          original.insertBefore(chip, next?.parentNode === original ? next : null);
          toast(t(error.reason || 'error'));
        } finally { pending = false; }
      };
    }
  };
}
