import {t} from './i18n.js';
import {button, el, hash, link, number, reviewLink, toast} from './ui.js';
import {facetKeys, segmentName, timeline} from './timeline.js';

export function longVideo(item, meta, media, stage, signal) {
  const info = el('section');
  function show(span) {
    const s = span?.segment;
    const details = el('dl');
    function row(key, value) {
      const content = el('dd');
      content.append(value ?? t('unknown'));
      details.append(el('dt', key), content);
    }
    row(t('timeRange'), span ? [number(span.start), number(span.end)].join('–') +
      (span.approximate ? ' · ' + t('approximate') : '') : null);
    row(t('segmentPrompt'), s?.prompt || null);
    for (const key of facetKeys(s, meta.facets)) row(key, s?.facets[key] || null);
    row(t('seed'), s?.seed);
    row(t('clip'), s?.clip ? link(s.clip.relpath, reviewLink({}, s.clip.id)) : null);
    info.replaceChildren(el('h3', s ? segmentName(s.idx) : t('segmentUnknown')), details);
  }
  const track = timeline(item, meta.facets, value => {
    media.currentTime = value;
    track.update(value);
  }, show);
  const update = () => track.update(media.currentTime);
  media.addEventListener('durationchange', () => {
    track.layout(Number.isFinite(media.duration) ? media.duration : item.duration_s);
    update();
  }, {signal});
  for (const event of ['timeupdate', 'seeked', 'seeking']) media.addEventListener(event, update, {signal});
  update();
  const step = dir => track.step(media.currentTime, dir);
  const toggle = () => media.paused ? media.play().catch(() => toast(t('error'))) : media.pause();
  const tools = el('div', null, 'row');
  tools.append(button(t('playPause'), toggle, t('spaceKey')), button(t('prevSegment'), () => step(-1), ','),
    button(t('nextSegment'), () => step(1), '.'));
  stage.classList.add('timeline-stage');
  stage.append(track.element, tools);
  return {info, seekSegment: track.seekSegment, index: () => track.at(media.currentTime)?.segment.idx ?? null, step, toggle};
}

export function videoLinks(panel, item) {
  if (item.kind === 'longform') {
    if (!item.parent) panel.append(el('h3', t('source')), el('p', t('unknown')));
    if (item.segments.length) {
      const clips = el('details');
      clips.append(el('summary', t('segmentClips')));
      for (const s of item.segments) {
        const row = el('p', segmentName(s.idx) + ' · ');
        row.append(s.clip ? link(s.clip.relpath, reviewLink({}, s.clip.id)) : t('unknown'));
        clips.append(row);
      }
      panel.append(clips);
    }
    if (item.siblings?.length) {
      panel.append(el('h3', t('sameSource')));
      for (const other of item.siblings) {
        const row = el('p', null, 'row');
        row.append(link(other.relpath, reviewLink({}, other.id)),
          link(t('compare'), hash('compare', {a: item.id, b: other.id})));
        panel.append(row);
      }
    }
  }
  if (item.kind === 'clip' && item.longforms.length) {
    panel.append(el('h3', t('usedIn')));
    for (const video of item.longforms) {
      for (const idx of video.segment_indices) {
        const row = el('p');
        row.append(link(video.relpath + ' · ' + segmentName(idx), reviewLink({segment: idx}, video.id)));
        panel.append(row);
      }
    }
  }
  if (Object.keys(item.metrics).length) {
    const table = el('table');
    for (const [key, value] of Object.entries(item.metrics)) {
      const tr = table.insertRow();
      tr.append(el('th', key), el('td', number(value)));
    }
    panel.append(el('h3', t('metrics')), table);
  }
}
