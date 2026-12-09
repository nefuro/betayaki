import {api, mutate} from './api.js';
import {t} from './i18n.js';
import {button, el, link, reviewLink, toast} from './ui.js';

export function attributeSection(item, signal) {
  const section = el('section', null, 'review-attributes');
  const title = item.kind === 'still' ? t('attribute') : t('attributesFromSource');
  const heading = el('h3', title);
  if (item.kind === 'still') heading.append(el('kbd', 'F2'));
  section.append(heading);
  let names = [...(item.attributes || [])];
  const chips = el('div', null, 'chips');
  const feedback = el('p');
  feedback.setAttribute('role', 'alert');
  feedback.hidden = true;
  section.append(chips);

  function draw() {
    chips.replaceChildren();
    for (const name of names) {
      if (item.kind === 'still') {
        const chip = el('span', null, 'attribute-chip');
        chip.append(name, button(t('removeAttribute', {name}), async () => {
          try {
            const result = await mutate(`assets/${item.id}/attributes/${encodeURIComponent(name)}`, 'DELETE', {});
            names = result.attributes;
            feedback.hidden = true;
            draw();
          } catch (error) {
            feedback.textContent = t(error.reason || 'error');
            feedback.hidden = false;
          }
        }));
        chips.append(chip);
      } else {
        chips.append(el('span', name, 'chip'));
      }
    }
  }
  draw();

  if (item.kind !== 'still') {
    if (item.attribute_source) {
      const source = link(item.attribute_source.relpath, reviewLink({}, item.attribute_source.id));
      section.append(el('p', t('attributeSource')), source);
    } else {
      section.append(el('p', t('noAttributeSource')));
    }
    return section;
  }

  const input = el('input');
  input.type = 'text';
  input.setAttribute('aria-label', t('attribute'));
  input.setAttribute('aria-keyshortcuts', 'F2');
  input.placeholder = t('addAttribute');
  input.setAttribute('list', `attribute-suggestions-${item.id}`);
  const suggestions = el('datalist');
  suggestions.id = `attribute-suggestions-${item.id}`;
  section.append(input, suggestions, feedback);
  api('attributes', {}, {signal}).then(rows => {
    if (!signal.aborted) suggestions.replaceChildren(...rows.map(row => new Option(row.name, row.name)));
  }).catch(() => {});

  async function add(values) {
    const pending = values.split(',').map(value => value.trim()).filter(Boolean);
    input.value = '';
    for (const name of pending) {
      try {
        const result = await mutate(`assets/${item.id}/attributes/${encodeURIComponent(name)}`, 'PUT', {});
        names = result.attributes;
        feedback.hidden = true;
        draw();
      } catch (error) {
        feedback.textContent = t(error.reason || 'error');
        feedback.hidden = false;
        toast(feedback.textContent);
        break;
      }
    }
  }
  input.addEventListener('input', () => {
    if (input.value.includes(',')) add(input.value);
  }, {signal});
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing && input.value.trim()) {
      event.preventDefault();
      add(input.value);
    }
  }, {signal});
  input.dataset.shortcut = 'F2';
  return section;
}

export function focusAttributeInput(container) {
  container.querySelector('.review-attributes input')?.focus();
}
