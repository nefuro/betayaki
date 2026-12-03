import {api, metadata} from '../api.js';
import {timeline, segmentName} from '../timeline.js';
import {t} from '../i18n.js';
import {el, hash, link, number} from '../ui.js';

const tabs = ['overview', 'conditions', 'ingredients', 'comparisons', 'templates'];
const dimensions = ['tag', 'negative_tag', 'model', 'lora', 'steps', 'cfg', 'sampler', 'scheduler', 'size'];
const percent = n => n == null ? '—' : n.toLocaleString(document.documentElement.lang,
  {style: 'percent', maximumFractionDigits: 1});

function rate(value, interval) {
  const cell = el('span', percent(value), 'stat-rate');
  if (value == null) return cell;
  const track = el('span', null, 'stat-track');
  const fill = el('span', null, 'stat-fill');
  fill.style.width = (100 * value) + '%';
  track.append(fill);
  if (interval) {
    const band = el('span', null, 'stat-interval');
    band.style.left = (100 * interval[0]) + '%';
    band.style.width = (100 * (interval[1] - interval[0])) + '%';
    track.append(band);
    cell.title = t('wilson', {low: percent(interval[0]), high: percent(interval[1])});
  }
  cell.append(track);
  return cell;
}

export async function render(container, params, signal) {
  const meta = await metadata;
  const tab = tabs.includes(params.get('tab')) ? params.get('tab') : 'overview';
  const scope = {};
  for (const key of ['subject','kind']) if (params.get(key)) scope[key] = params.get(key);
  function target(changes) {
    const p = new URLSearchParams(params);
    for (const [key,v] of Object.entries(changes)) v ? p.set(key,v) : p.delete(key);
    return hash('statistics', p);
  }
  const browse = filters => hash('browse', {...scope, ...filters});
  const nav = el('nav', null, 'segmented');
  nav.setAttribute('aria-label', t('statistics'));
  for (const name of tabs) {
    const a = link(t(name), target({tab:name, template:null, sort:null, group:null,
      kind:name === 'templates' || scope.kind === 'longform' || (name === 'comparisons' && scope.kind === 'still')
        ? null : scope.kind}));
    if (tab === name) a.setAttribute('aria-current','page');
    nav.append(a);
  }
  const toolbar = el('div', null, 'filters');
  function select(key, options) {
    const label = el('label', t(key));
    const field = el('select');
    for (const [value,text] of options) field.add(new Option(text, value));
    field.value = options.some(([v])=>v===params.get(key)) ? params.get(key) : options[0][0];
    field.onchange = () => { location.hash = target({[key]:field.value, sort:null, group:null}); };
    label.append(field);
    toolbar.append(label);
  }
  select('subject', [['', t('all')], ...meta.subjects.filter(Boolean).map(s => [s,s])]);
  if (!['comparisons','templates'].includes(tab)) select('kind', ['', 'still','clip'].map(k => [k,t(k || 'all')]));
  if (tab === 'comparisons') select('kind', [['',t('longform')],['clip',t('clip')]]);
  let dimension = params.get('dimension') || 'tag';
  if (tab === 'ingredients') {
    select('dimension', [...dimensions.map(d => [d,t(d)]), ...meta.facets.map(f => ['facet:'+f,f])]);
    if (['tag','negative_tag'].includes(dimension)) {
      const label = el('label', t('rareTags'));
      const box = el('input');
      box.type = 'checkbox';
      box.checked = params.get('all') === '1';
      box.onchange = () => { location.hash = target({all:box.checked ? '1' : null}); };
      label.prepend(box);
      toolbar.append(label);
    }
  }
  container.append(nav, toolbar);
  const id = tab === 'templates' && params.get('template');
  const endpoint = tab === 'templates' ? (id ? 'templates/'+encodeURIComponent(id) : 'templates') : 'stats/'+tab;
  const query = {...scope};
  if (tab === 'ingredients') Object.assign(query, {dimension, all:params.get('all') || '0'});
  const data = await api(endpoint, query, {signal});
  if (signal.aborted) return;

  function table(title, columns, rows, url, custom={}) {
    container.append(el('h2', t(title)));
    if (!rows.length) { container.append(el('p', t('emptyStats'))); return; }
    const sort = params.get('group') === title ? params.get('sort') || '' : '';
    const key = sort.replace(/^-/, '');
    const sorted = [...rows];
    if (columns.includes(key)) sorted.sort((a,b) => {
      const x=a[key], y=b[key];
      if (x == null || y == null) return (x == null) - (y == null);
      const cmp = typeof x === 'string' ? x.localeCompare(y) : Number(x)-Number(y);
      return sort.startsWith('-') ? -cmp : cmp;
    });
    const grid = el('table', null, 'stats-table');
    const head = grid.createTHead().insertRow();
    for (const col of columns) {
      const th = el('th');
      th.scope = 'col';
      if (col === key) th.setAttribute('aria-sort', sort.startsWith('-') ? 'descending' : 'ascending');
      th.append(link(t(col), target({group:title,sort:sort===col ? '-'+col : col})));
      head.append(th);
    }
    const body = grid.createTBody();
    for (const row of sorted) {
      const tr = body.insertRow();
      if (row.undecided) tr.className = 'undecided';
      const href = url(row);
      tr.onclick = e => { if (!e.target.closest('a')) location.hash = href; };
      for (const [i,col] of columns.entries()) {
        const td = tr.insertCell();
        const val = row[col];
        const content = custom[col] ? custom[col](row) : typeof val === 'number' ? number(val) : val ?? '—';
        if (i === 0) {
          const a = link('', href);
          a.append(content);
          td.append(a);
        } else td.append(content);
      }
    }
    const wrap = el('div', null, 'stats-scroll');
    wrap.append(grid);
    container.append(wrap);
  }
  const undecided = r => r.undecided ? t('undecided') : '—';
  if (tab === 'overview') {
    table('overview', ['kind','assets','reviewed','passed'], data.kinds,
      r => browse({cohort:'independent',kind:r.kind}), {kind:r=>t(r.kind)});
    table('dailyReviews', ['day','reviewed'], data.days, r=>browse({cohort:'independent',day:r.day}));
    table('failureReasons',['label','level','failures'], data.reasons,
      r=>browse({cohort:'independent',kind:r.level,reason:r.code}), {level:r=>t(r.level)});
  } else if (tab === 'conditions') {
    table(tab,['condition_key','model','prompt','assets','reviewed','passed','rate','undecided'],data,
      r=>browse({cohort:'conditions',condition:r.condition_key}),
      {condition_key:r=>r.condition_key.slice(0,12),rate:r=>rate(r.rate),undecided});
  } else if (tab === 'ingredients') {
    container.append(el('p',t('ingredientHint')));
    table(tab,['value','with_reviewed','with_passed','with_rate','without_reviewed','without_passed',
      'without_rate','difference','undecided'],data,r=>{
        let filter = {[dimension]:r.value};
        if (['tag','negative_tag'].includes(dimension)) filter = {tag:r.value,polarity:dimension==='tag' ? 0 : 1};
        if (dimension.startsWith('facet:')) filter = {kind:'clip',facet:dimension.slice(6),value:r.value};
        return browse({cohort:'conditions',reviewed:'yes',...filter});
      },{with_rate:r=>rate(r.with_rate,r.interval),without_rate:r=>rate(r.without_rate),
         difference:r=>percent(r.difference),undecided});
  } else if (tab === 'comparisons') {
    table('byChange',['changed','wins','losses','draws'],data.changed,
      r=>browse({kind:scope.kind || 'longform',changed:r.changed}),{changed:r=>r.changed || '—'});
    table('byPair',['first','second','wins','losses','draws'],data.pairs,
      r=>browse({kind:scope.kind || 'longform',pair:[r.first_id,r.second_id].join(',')}));
  } else if (!id) {
    table(tab,['name','uses','wins','losses','draws'],data,r=>target({template:r.id}),
      {uses:r=>link(number(r.uses),browse({kind:'longform',template:r.id}))});
  } else {
    const exportURL = new URL('../../api/templates/'+encodeURIComponent(id)+'/export', import.meta.url);
    container.append(el('h2',data.name), link(t('exportTemplate'),exportURL));
    let end = 0;
    const segments = data.segments.map(s => {
      const start = end;
      end += s.duration_s ?? 1;
      return {...s, start_s:start, end_s:s.duration_s == null ? null : end};
    });
    const summary = el('output');
    const strip = timeline({segments,verdicts:[]},meta.facets,time => strip.update(time),span => {
      if (!span) return;
      const s = span.segment;
      summary.textContent = [segmentName(s.idx),s.duration_s == null ? t('unknown') : t('seconds',{n:number(s.duration_s)}),
        ...Object.entries(s.facets).map(([k,v])=>k+' · '+v)].join(' · ');
    });
    strip.update(0);
    container.append(strip.element, summary);
    table('templateVideos',['relpath','wins','losses','draws'],data.videos,r=>browse({asset:r.id}));
  }
}
