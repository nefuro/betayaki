import {cleanedCopy, promptUnits} from './prompt-units.js';
import {followScroll} from './follow-scroll.js';
import {t} from './i18n.js';
import {button, copyButton, el, link, number, reviewLink} from './ui.js';
import {facetKeys, segmentName, timeline} from './timeline.js';

export function longVideo(item, meta, media, stage, signal, toggle, translations) {
  const info = el('section', null, 'review-segment');
  const list = el('div', null, 'segment-list');
  const follow = followScroll(list, {
    find: idx => list.querySelector('[data-segment="' + idx + '"]'),
    name: t('segment'),
    signal,
  });
  if (item.segments.length) {
    const header = el('div', null, 'row');
    header.append(el('h3', t('segment')), follow.controls);
    translations?.checkbox(header);
    info.append(header, list);
  } else {
    info.append(el('h3', t('segmentUnknown')));
  }
  const headings = item.segments.map(s => {
    const entry = el('section', null, 'segment-entry');
    entry.dataset.segment = s.idx;
    const heading = el('h4');
    const details = el('dl');
    function row(key, value) {
      const content = el('dd');
      content.append(value ?? t('unknown'));
      details.append(el('dt', key), content);
    }
    for (const key of facetKeys(s, meta.facets)) row(key, s.facets?.[key] || null);
    row(t('seed'), s.seed);
    row(t('clip'), s.clip ? link(s.clip.relpath, reviewLink({}, s.clip.id)) : null);
    const prompt = el('div', null, 'row');
    prompt.append(el('strong', t('segmentPrompt')));
    const context = {asset: item, field: 'segment', segment: s.idx, signal, translations};
    const name = t('segmentPromptOf', {segment: segmentName(s.idx)});
    if (s.prompt) prompt.append(copyButton(s.prompt, name), cleanedCopy(item.prompt_units.segments[s.idx], context, name));
    entry.append(heading, details, prompt, s.prompt ? promptUnits(item.prompt_units.segments[s.idx], context) : el('p', t('unknown')));
    list.append(entry);
    return heading;
  });
  translations?.onChange(() => follow.refresh(), signal);
  function show(span) {
    follow.setCurrent(span?.segment.idx ?? null);
  }
  const track = timeline(item, meta.facets, value => {
    media.currentTime = value;
    track.update(value);
  }, show);
  function updateHeadings() {
    track.spans.forEach(({segment, start, end, approximate}, i) => {
      headings[i].textContent = segmentName(segment.idx) + ' · ' + number(start) + '–' + number(end)
        + (approximate ? ' · ' + t('approximate') : '');
    });
  }
  updateHeadings();
  const update = () => track.update(media.currentTime);
  media.addEventListener('durationchange', () => {
    track.layout(Number.isFinite(media.duration) ? media.duration : item.duration_s);
    updateHeadings();
    update();
  }, {signal});
  for (const event of ['timeupdate', 'seeked', 'seeking']) media.addEventListener(event, update, {signal});
  update();
  const step = dir => track.step(media.currentTime, dir);
  const tools = el('div', null, 'row');
  tools.append(button(t('playPause'), toggle, t('spaceKey')), button(t('prevSegment'), () => step(-1), ','),
    button(t('nextSegment'), () => step(1), '.'));
  stage.classList.add('timeline-stage');
  stage.append(track.element, tools);
  return {info, seekSegment: track.seekSegment, index: () => track.at(media.currentTime)?.segment.idx ?? null, step, toggle};
}

export function videoLinks(panel, item, comparison) {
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
  }
  if (item.siblings?.length) comparison.appendSiblings(panel);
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
}
