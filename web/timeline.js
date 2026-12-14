import {t} from './i18n.js';
import {button, el, number} from './ui.js';

export function segmentName(idx) {
  return t('segmentNumber', {idx: number(idx)});
}

export function facetKeys(segment, configured) {
  return [...new Set([...configured, ...Object.keys(segment?.facets || {}).sort()])];
}

// Distribute missing boundaries between the nearest recorded times.
export function intervals(segments, duration) {
  let lastTime = 0;
  let lastBoundary = 0;
  segments.forEach((s, i) => {
    if (s.start_s != null) { lastTime = s.start_s; lastBoundary = i; }
    if (s.end_s != null) { lastTime = s.end_s; lastBoundary = i + 1; }
  });
  // Until the media duration is known, give trailing untimed segments equal space.
  const average = lastBoundary && lastTime ? lastTime / lastBoundary : 1;
  let anchorTime = duration > 0 ? duration : lastTime + (segments.length - lastBoundary) * average;
  let anchorIndex = segments.length;
  const anchors = new Array(segments.length);
  for (let i = segments.length - 1; i >= 0; i--) {
    const s = segments[i];
    if (s.end_s != null) { anchorTime = s.end_s; anchorIndex = i + 1; }
    anchors[i] = {time: anchorTime, index: anchorIndex};
    if (s.start_s != null) { anchorTime = s.start_s; anchorIndex = i; }
  }
  const ranges = [];
  let previous = 0;
  for (const [i, segment] of segments.entries()) {
    const start = Math.max(previous, segment.start_s ?? previous);
    const anchor = anchors[i];
    const end = Math.max(start, start + (anchor.time - start) / (anchor.index - i));
    previous = end;
    ranges.push({segment, start, end, approximate: segment.start_s == null || segment.end_s == null});
  }
  return ranges;
}

export function spanAt(spans, time) {
  return spans.find((s, i) => time >= s.start && (time < s.end || (time === s.end && i === spans.length - 1)));
}

export function timeline(item, facets, seek, changed = () => {}) {
  const element = el('div', null, 'timeline');
  let spans = [];
  let active;
  let extent = 0;
  const marked = item.verdicts[0]?.reasons || [];
  const blocks = item.segments.map((s, i) => {
    const block = button('', () => seek(spans[i].start));
    block.className = 'time-block';
    const values = facetKeys(s, facets).map(k => s.facets[k]).filter(Boolean).slice(0, 2);
    block.textContent = values.join(' · ') || segmentName(s.idx);
    for (const mark of marked.filter(r => r.segment_idx === s.idx)) {
      block.classList.add('has-' + mark.polarity);
      block.setAttribute('aria-description', t('markedSegment'));
    }
    element.append(block);
    return block;
  });
  if (!blocks.length) element.append(el('span', t('unknown')));
  function layout(duration, scale) {
    spans = intervals(item.segments, duration);
    extent = Math.max(duration || 0, ...spans.map(s => s.end));
    const total = Math.max(scale || 0, extent) || 1;
    spans.forEach(({segment, start, end, approximate}, i) => {
      const block = blocks[i];
      block.style.setProperty('--start', (100 * start / total) + '%');
      block.style.setProperty('--length', (100 * (end - start) / total) + '%');
      block.classList.toggle('approximate', approximate);
      const label = [segmentName(segment.idx), block.textContent, number(start) + '–' + number(end)];
      if (approximate) label.push(t('approximate'));
      block.title = label.join(' · ');
      block.setAttribute('aria-label', block.title);
    });
  }
  function at(time) {
    return spanAt(spans, time);
  }
  function update(time) {
    const next = at(time) ?? null;
    if (active === next) return;
    active = next;
    blocks.forEach((block, i) => block.setAttribute('aria-current', String(spans[i] === active)));
    changed(active);
  }
  function step(time, direction) {
    const span = direction > 0 ? spans.find(s => s.start > time) :
      spans.filter(s => s.start < (at(time)?.start ?? time)).at(-1);
    if (span) seek(span.start);
  }
  function seekSegment(idx) {
    const span = spans.find(s => s.segment.idx === idx);
    if (span) seek(span.start);
  }
  layout(item.duration_s);
  return {
    element, layout, update, at, step, seekSegment,
    get spans() { return spans; },
    get duration() { return extent; },
  };
}
