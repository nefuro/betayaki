import {api, mutate, refreshMeta} from './api.js';
import {t} from './i18n.js';
import {button, el, toast} from './ui.js';

function action(key, run) {
  return button(t(key), async () => {
    try { await run(); } catch (e) { toast(t(e.reason || 'error')); }
  });
}

function field(parent, key, type, value) {
  const label = el('label', t(key) + ' ');
  const input = el('input');
  input.type = type;
  input.value = value;
  label.append(input);
  parent.append(label);
  return input;
}

async function choose(start, accept) {
  const dialog = el('dialog', null, 'folder-chooser');
  dialog.setAttribute('aria-label', t('browseFolder'));
  document.body.append(dialog);
  dialog.onclose = () => dialog.remove();
  async function open(path) {
    const data = await api('fs', path ? {path} : {});
    const crumbs = el('nav');
    crumbs.append(action('folderShortcuts', () => open('')));
    for (const p of data.parents) crumbs.append(button(p, () => load(p)));
    const list = el('div', null, 'folder-entries');
    for (const folder of data.folders) {
      const b = button(folder.name, () => load(folder.path));
      if (folder.target) b.title = folder.target;
      b.disabled = !folder.readable;
      list.append(b);
    }
    list.onkeydown = e => {
      const buttons = [...list.querySelectorAll('button:enabled')];
      const delta = {ArrowDown: 1, ArrowUp: -1}[e.key];
      if (delta) {
        e.preventDefault();
        buttons.at((buttons.indexOf(e.target) + delta) % buttons.length)?.focus();
      }
    };
    dialog.replaceChildren(crumbs);
    const input = field(dialog, 'rootPath', 'text', data.path || '');
    input.onkeydown = e => { if (e.key === 'Enter') load(input.value); };
    dialog.append(action('openFolder', () => open(input.value)), list);
    const use = action('useFolder', () => { accept(data.path); dialog.close(); });
    use.disabled = !data.path;
    dialog.append(use, action('cancelDelete', () => dialog.close()));
  }
  async function load(path) {
    try { await open(path); } catch (e) { toast(t(e.reason || 'error')); }
  }
  try { await open(start); } catch { await open(''); }
  dialog.showModal();
}

// Browsers normalize standalone dot segments before sending a URL.
function rootRoute(name) {
  return ['.', '..'].includes(name) ? 'roots?name=' + name : 'roots/' + encodeURIComponent(name);
}

function editor(parent, root, native, done) {
  const form = el('form', null, 'root-form');
  parent.replaceChildren(form);
  const path = field(form, 'rootPath', 'text', root?.path || '');
  function selected(value) {
    if (!value) return;
    path.value = value;
    path.dispatchEvent(new Event('input', {bubbles: true}));
  }
  form.append(action('browseFolder', async () => {
    if (native) selected((await mutate('fs/pick', 'POST', {path: path.value})).path);
    else await choose(path.value, selected);
  }));
  const name = field(form, 'rootName', 'text', root?.name || '');
  name.required = path.required = true;
  let proposed = name.value;
  path.oninput = () => {
    if (!root && (!name.value || name.value === proposed)) {
      proposed = path.value.split(/[\\/]/).filter(Boolean).at(-1)?.replace(/[^A-Za-z0-9_.-]/g, '-').slice(0, 40) || '';
      name.value = proposed;
    }
  };
  const fixed = field(form, 'fixedSubject', 'radio', 'fixed');
  const subject = field(form, 'subject', 'text', root?.subject || '');
  const level = field(form, 'levelSubject', 'radio', 'level');
  const depth = field(form, 'subjectDepth', 'number', root?.subject_depth ?? 1);
  const folder = field(form, 'folderDepth', 'number', root?.folder_depth ?? 1);
  fixed.name = level.name = 'subject-rule';
  fixed.checked = root?.subject != null;
  level.checked = !fixed.checked;
  name.maxLength = 40;
  subject.maxLength = 60;
  for (const input of [depth, folder]) { input.min = 0; input.max = 8; input.required = true; }
  const output = el('div');
  output.setAttribute('aria-live', 'polite');
  const payload = () => ({path: path.value, subject: fixed.checked ? subject.value : null,
    subject_depth: Number(depth.value), folder_depth: Number(folder.value)});
  let timer, revision = 0;
  function preview() {
    subject.disabled = !fixed.checked;
    depth.disabled = fixed.checked;
    clearTimeout(timer);
    const current = ++revision;
    output.replaceChildren();
    if (path.value) timer = setTimeout(async () => {
      try {
        const data = await mutate('roots/preview', 'POST', payload());
        if (revision !== current) return;
        output.append(el('strong', t('rootPreview')),
          el('p', Object.entries(data.extensions).map(([ext, n]) => ext + ' × ' + n).join(', ')));
        for (const s of data.samples) output.append(el('div', s.path + ' → ' + [s.subject, s.folder].join(' / ')));
      } catch (e) { if (revision === current) output.textContent = t(e.reason || 'error'); }
    }, 250);
  }
  form.oninput = preview;
  preview();
  const save = el('button', t('save'));
  form.append(output, save, action('cancelDelete', () => parent.replaceChildren()));
  form.onsubmit = async e => {
    e.preventDefault();
    save.disabled = true;
    try {
      await mutate(root ? rootRoute(root.name) : 'roots', root ? 'PATCH' : 'POST',
        {...payload(), name: name.value});
      await done(name.value);
    } catch (error) { toast(t(error.reason || 'error')); }
    finally { save.disabled = false; }
  };
  path.focus();
}

export async function libraryFolders(container, signal) {
  const section = el('section');
  container.append(section);
  const start = name => window.dispatchEvent(new CustomEvent('import-root', {detail: name}));
  async function draw() {
    const data = await api('roots', {}, {signal});
    const panel = el('div');
    section.replaceChildren(el('h2', t('libraryFolders')));
    for (const r of data.roots) {
      const row = el('div', null, 'setting-row');
      const caption = el('div');
      const controls = el('div', null, 'setting-controls');
      caption.append(el('strong', r.name), el('div', r.path),
        el('small', [r.subject ?? t('subjectDepth') + ' ' + r.subject_depth, t('folderDepth') + ' ' + r.folder_depth,
          t(r.count === 1 ? 'rootOneAsset' : 'rootAssets', {count: r.count}), t(r.reachable ? 'rootReachable' : 'rootOffline'),
          t(r.source === 'config' ? 'rootConfig' : 'rootLedger')].join(' · ')));
      row.append(caption);
      if (r.source === 'ledger' && data.can_manage) {
        row.append(controls);
        controls.append(action('editRoot', () => edit(r)), action('importNow', () => start(r.name)),
          action('removeRoot', () => {
            row.replaceChildren(caption, el('p', t(r.count === 1 ? 'confirmOneRoot' : 'confirmRoot', {count: r.count})),
              action('removeRoot', async () => {
                await mutate(rootRoute(r.name), 'DELETE', {});
                await refreshMeta(); await draw();
              }), action('cancelDelete', draw));
          }));
      }
      section.append(row);
    }
    function edit(root) {
      editor(panel, root, data.native_picker, async name => { await draw(); start(name); });
    }
    if (data.can_manage) section.append(action('addFolder', () => edit(null)), panel);
    else section.append(el('p', t(data.reason)));
  }
  try { await draw(); } catch (e) { if (!signal.aborted) section.append(el('p', t('error'))); }
}
