import {api} from '../api.js';
import {timeline, segmentName} from '../timeline.js';
import {t} from '../i18n.js';
import {el, markOptions, hash, link, number} from '../ui.js';

const tabs = ['overview', 'conditions', 'ingredients', 'comparisons', 'templates'];
const dimensions = ['tag', 'negative_tag', 'folder', 'model', 'lora', 'steps', 'cfg', 'sampler', 'scheduler', 'size', 'method', 'preset'];
const percent = n => n == null ? '—' : n.toLocaleString(document.documentElement.lang,
  {style: 'percent', maximumFractionDigits: 1});

function rate(value, interval, passed, reviewed) {
  const cell = el('span', percent(value), 'stat-rate');
  if (reviewed != null) cell.append(el('small', number(passed) + '/' + number(reviewed)));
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

function difference(value, maximum) {
  if (value == null) return '—';
  const amount = (100 * value).toLocaleString(document.documentElement.lang,
    {signDisplay: 'exceptZero', maximumFractionDigits: 1});
  const cell = el('span', t('percentagePoints', {amount}), 'stat-difference');
  const track = el('span', null, 'difference-track');
  const fill = el('span', null, value < 0 ? 'difference-negative' : 'difference-positive');
  fill.style.width = (maximum ? 50 * Math.abs(value) / maximum : 0) + '%';
  track.append(fill);
  cell.append(track);
  return cell;
}

function reviewDays(days, browse, offset) {
  const strip = el('div', null, 'review-days');
  const max = Math.max(1, ...days.map(d => d.reviewed));
  for (const {day, reviewed} of days) {
    const date = new Date(day + 'T00:00:00Z').toLocaleDateString(document.documentElement.lang,
      {dateStyle:'medium', timeZone:'UTC'});
    const text = t('dailyCount', {date, count:number(reviewed)});
    const bar = link('', browse({cohort:'independent',day,offset_minutes:offset}));
    bar.title = text;
    bar.setAttribute('aria-label', text);
    const fill = el('span');
    fill.style.height = (100 * reviewed / max) + '%';
    bar.append(fill);
    strip.append(bar);
  }
  return strip;
}

function markBars(groups, browse) {
  const chart = el('div', null, 'failure-reasons');
  for (const polarity of ['good','bad']) {
    const reasons = groups[polarity];
    chart.append(el('h3', t(polarity)));
    if (!reasons.length) { chart.append(el('p', t('emptyStats'))); continue; }
    const max = reasons[0].frequency;
    for (const reason of reasons) {
      const row = link('', browse({cohort:'independent',reason:reason.code}));
      const track = el('span', null, 'reason-track');
      const fill = el('span');
      fill.style.width = (100 * reason.frequency / max) + '%';
      if (polarity === 'good') fill.style.background = 'var(--pass)';
      track.append(fill);
      row.append(el('span',reason.label), track, el('span',number(reason.frequency)));
      chart.append(row);
    }
  }
  return chart;
}

export async function render(container, params, signal) {
  const tab = tabs.includes(params.get('tab')) ? params.get('tab') : 'overview';
  const scope = {};
  for (const key of ['subject','kind','folder']) if (params.get(key)) scope[key] = params.get(key);
  const byKind = ['conditions', 'ingredients'].includes(tab);
  if (byKind && !scope.kind) scope.kind = 'still';
  const meta = await api('meta', scope, {signal});
  if (signal.aborted) return;
  function target(changes) {
    const p = new URLSearchParams(params);
    for (const [key,v] of Object.entries(changes)) v ? p.set(key,v) : p.delete(key);
    if ('kind' in changes && (changes.kind === 'track') !== (scope.kind === 'track') && p.get('outcome') !== 'reject') {
      p.delete('outcome');
    }
    return hash('statistics', p);
  }
  const browse = filters => hash('browse', {...scope, ...filters});
  const nav = el('nav', null, 'segmented stats-tabs');
  nav.setAttribute('aria-label', t('statistics'));
  for (const name of tabs) {
    const a = link(t(name), target({tab:name, template:null, sort:null, group:null,
      kind:name === 'templates' || (name === 'comparisons' && scope.kind !== 'clip')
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
    field.onchange = () => { location.hash = target({...(key === 'subject' ? {folder:null} : {}), [key]:field.value, sort:null, group:null}); };
    label.append(field);
    toolbar.append(label);
    return field;
  }
  select('subject', [['', t('all')], ...meta.subjects.filter(Boolean).map(s => [s,s])]);
  const folders = meta.folders.map(f => f.folder);
  if (scope.folder && !folders.includes(scope.folder)) folders.push(scope.folder);
  select('folder', [['', t('all')], ...folders.map(f => [f,f])]);
  const kinds = ['still', 'clip', 'longform'];
  if (meta.counts.track) kinds.push('track');
  if (byKind) select('kind', kinds.map(k => [k,t(k)]));
  if (tab === 'overview') select('kind', ['', ...kinds].map(k => [k,t(k || 'all')]));
  if (tab === 'comparisons') select('kind', [['',t('longform')],['clip',t('clip')]]);
  let dimension = params.get('dimension') || 'tag';
  if (tab === 'ingredients') {
    const [marks, rawKeys] = await Promise.all([api('reasons', {domain:scope.kind === 'track' ? 'music' : 'visual'}, {signal}), api('stats/raw-keys', scope, {signal})]);
    markOptions(select('outcome', [['', t('rate')], ['reject', t('reject')]]), marks, params.get('outcome'));
    const choices = scope.kind === 'longform' ? [...dimensions.filter(d => d !== 'negative_tag'), 'template'] : [...dimensions];
    if (['clip', 'longform'].includes(scope.kind)) choices.push('source_tag', 'source_model', 'source_lora');
    const field = select('dimension', [...choices.map(d => [d,t(d)]), ...meta.facets.map(f => ['facet:'+f,f])]);
    if (rawKeys.length) {
      const group = el('optgroup');
      group.label = t('recordedFields');
      for (const key of rawKeys) group.append(new Option(key, 'raw:'+key));
      field.append(group);
      if (rawKeys.some(key => 'raw:'+key === dimension)) field.value = dimension;
    }
    dimension = field.value;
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
  container.append(nav, toolbar, el('p', t('missingStats')));
  const id = tab === 'templates' && params.get('template');
  const endpoint = tab === 'templates' ? (id ? 'templates/'+encodeURIComponent(id) : 'templates') : 'stats/'+tab;
  const query = {...scope};
  if (tab === 'overview') query.offset_minutes = -new Date().getTimezoneOffset();
  if (tab === 'ingredients') Object.assign(query, {dimension, outcome:params.get('outcome') || '', all:params.get('all') || '0'});
  const data = await api(endpoint, query, {signal});
  if (signal.aborted) return;
  if (byKind && !data.some(row => row.reviewed || row.with_reviewed || row.without_reviewed)) {
    const {kind, ...otherFilters} = scope;
    const {kinds} = await api('stats/overview', otherFilters, {signal});
    if (signal.aborted) return;
    const reviewed = kinds.filter(row => row.reviewed);
    if (reviewed.length && !reviewed.some(row => row.kind === kind)) {
      const hint = el('p', t('reviewsOtherKind', {kind:t(kind)}));
      for (const row of reviewed) hint.append(' ', link(t(row.kind), target({kind:row.kind})));
      container.append(hint);
      return;
    }
  }

  function table(title, columns, rows, url, custom={}, labels={}) {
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
      th.append(link(t(labels[col] || col), target({group:title,sort:sort===col ? '-'+col : col})));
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
    table('overview', ['kind','assets','reviewed','passed','rejected','rate'], data.kinds,
      r => browse({cohort:'independent',kind:r.kind}), {kind:r=>t(r.kind),rate:r=>rate(r.rate)});
    if (data.folders.length) {
      table('folder', ['folder','kind','assets','reviewed','passed','rejected','rate','without_rate'], data.folders,
        r => browse({cohort:'independent',kind:r.kind,folder:r.folder}), {kind:r=>t(r.kind),rate:r=>rate(r.rate),
          without_rate:r=>rate(r.without_rate,null,r.without_passed,r.without_reviewed)},
        {rate:'withValue',without_rate:'withoutValue'});
    }
    container.append(el('h2',t('dailyReviews')),reviewDays(data.days,browse,query.offset_minutes),
      el('h2',t('reason')),markBars(data,browse));
  } else if (tab === 'conditions') {
    table(tab,['prompt','model','reviewed','passed','rejected','rate','undecided'],data,
      r=>browse({cohort:'independent',missing:'include',condition:r.condition_key}),
      {prompt:r=>{
        const cell = el('span', r.prompt || '—');
        cell.append(el('code',r.condition_key.slice(0,12),'stat-hash'));
        return cell;
      },reviewed:r=>number(r.reviewed)+'/'+number(r.assets),rate:r=>rate(r.rate),undecided},
      {reviewed:'seedsReviewed'});
  } else if (tab === 'ingredients') {
    container.append(el('p',t('ingredientHint'),'stat-hint'));
    const max = data.reduce((m,r)=>Math.max(m,Math.abs(r.difference || 0)),0);
    const rows = data.map(r=>({...r, evidence:r.in_every_result ? t('everyResult') : r.undecided ? t('undecided') : t('decided')}));
    table(tab,['value','with_rate','without_rate','difference','evidence'],rows,r=>{
        let filter = {[dimension]:r.value};
        if (['tag','negative_tag'].includes(dimension)) filter = {tag:r.value,polarity:dimension==='tag' ? 0 : 1};
        if (dimension.startsWith('facet:')) filter = {facet:dimension.slice(6),value:r.value};
        if (dimension === 'template') filter = {template_name:r.value};
        if (dimension.startsWith('raw:')) filter = {raw_key:dimension.slice(4), raw_value:JSON.stringify(r.value)};
        return browse({cohort:'independent',missing:'include',reviewed:'yes',...filter});
      },{with_rate:r=>rate(r.with_rate,r.interval,r.with_passed,r.with_reviewed),
         without_rate:r=>rate(r.without_rate,r.without_interval,r.without_passed,r.without_reviewed),
         difference:r=>difference(r.difference,max)}, {with_rate:'withValue',without_rate:'withoutValue'});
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
