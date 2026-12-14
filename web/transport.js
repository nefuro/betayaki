import {comparisonLayout, diffPanel} from './diff-panel.js';
import {positionLabel} from './player-position.js';
import {t} from './i18n.js';
import {button, el, icon, number, toast} from './ui.js';
import {intervals, spanAt, timeline} from './timeline.js';

export function transport(container, items, facets, signal, rows, review = null, translations = null) {
  const sides = review?.sides ?? el('div', null, 'compare-players');
  const controls = el('div', null, 'transport');
  const seek = el('input');
  seek.type = 'range';
  seek.min = seek.value = 0;
  seek.step = 'any';
  seek.setAttribute('aria-label', t('seek'));
  const readout = el('output');
  let playing = false;
  let animation = 0;
  let position = review?.media.currentTime ?? 0;
  let spans = [];
  let extent = 0;
  const area = review?.rail.parentElement ?? el('div', null, 'player-area');
  const rail = review?.rail ?? el('div', null, 'player-rail');
  const headings = el('div', null, 'comparison-headings');
  const panel = diffPanel(rows, signal, translations);
  rail.append(panel.element);
  if (!review) { area.append(sides, rail); container.append(area); }
  area.before(headings);
  const sounds = [];
  const players = items.map((item, i) => {
    const existing = i === 0 && review;
    const side = existing ? review.side : el('section');
    const media = existing ? review.media : el('video');
    if (!existing) media.src = item.media_url;
    media.preload = 'auto';
    media.muted = !(review && i === 0);
    media.playsInline = true;
    const sound = button(media.muted ? t('unmute') : t('mute'), () => {
      media.muted = !media.muted;
      syncSound(i);
    });
    sounds[i] = sound;
    const head = el('div', null, 'row');
    const which = i ? 'b' : 'a';
    const position = positionLabel(which, 'side');
    position.id = 'comparison-position-' + which;
    const title = el(review ? 'small' : 'h2', null, 'player-label');
    title.id = 'comparison-title-' + which;
    title.title = item.relpath;
    title.append(position);
    if (existing) title.append(' · ' + t('underReview') + (item.latest_verdict ? '' : ' · ' + t('pending')));
    const slash = item.relpath.lastIndexOf('/');
    const path = el('span', null, 'player-path');
    if (slash >= 0) path.append(el('span', item.relpath.slice(0, slash + 1), 'player-folder'));
    path.append(el('span', item.relpath.slice(slash + 1), 'player-file'));
    title.append(' ', path);
    side.setAttribute('aria-labelledby', position.id);
    media.setAttribute('aria-labelledby', title.id);
    sound.id = 'comparison-sound-' + which;
    sound.setAttribute('aria-labelledby', sound.id + ' ' + position.id);
    head.append(title, sound);
    if (review) {
      head.append(review.marks(item, signal));
      signal.addEventListener('abort', () => {
        if (existing) {
          media.removeAttribute('aria-labelledby');
          side.removeAttribute('aria-labelledby');
          head.remove();
        } else { head.remove(); side.remove(); }
      }, {once: true});
    }
    headings.append(head);
    if (!existing) { side.append(media); sides.append(side); }
    return media;
  });
  function syncSound(index) {
    sounds[index].textContent = players[index].muted ? t('unmute') : t('mute');
  }

  comparisonLayout(area, sides, panel.element, items, players, signal);
  signal.addEventListener('abort', () => {
    headings.remove();
    panel.element.remove();
  }, {once: true});
  const tracks = review ? [] : items.map(item => timeline(item, facets, move));
  function duration(i) {
    return Number.isFinite(players[i].duration) ? players[i].duration : (items[i].duration_s || tracks[i]?.duration || 0);
  }
  function paint() {
    panel.setSegment(spanAt(spans, position)?.segment.idx ?? null);
    seek.value = position;
    readout.value = t('playTime', {time: number(Math.round(position * 10) / 10), total: number(extent)});
    tracks.forEach(track => track.update(position));
  }
  function layout() {
    extent = review ? duration(0) : Math.max(...players.map((_, i) => duration(i)));
    spans = intervals(items[0].segments, duration(0));
    seek.max = extent;
    tracks.forEach((track, i) => track.layout(duration(i), extent));
    paint();
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(animation);
    players.forEach(video => video.pause());
    play.replaceChildren(icon('play'), ' ', t('play'));
  }
  function move(time) {
    position = Math.min(extent, Math.max(0, time));
    players.forEach((video, i) => {
      video.currentTime = Math.min(position, duration(i));
      if (playing && position < duration(i) && video.paused) start(video);
    });
    paint();
  }
  function tick() {
    if (!playing) return;
    const master = review || duration(0) >= duration(1) ? 0 : 1;
    position = players[master].currentTime;
    const follower = players[1 - master];
    const target = Math.min(position, duration(1 - master));
    if (!follower.seeking && Math.abs(follower.currentTime - target) > 0.08) follower.currentTime = target;
    if (follower.paused && !follower.seeking && position < duration(1 - master)) start(follower);
    paint();
    if (players[master].ended) pause();
    else animation = requestAnimationFrame(tick);
  }
  function start(video) {
    video.play().catch(error => {
      if (error.name === 'NotAllowedError' && !video.muted && review) {
        video.muted = true;
        syncSound(players.indexOf(video));
        video.play().catch(retry => { if (playing && retry.name !== 'AbortError') { pause(); toast(t('error')); } });
        return;
      }
      if (playing && error.name !== 'AbortError') { pause(); toast(t('error')); }
    });
  }
  function toggle() {
    if (playing) { pause(); return; }
    if (!extent) return;
    if (position >= extent) move(0);
    playing = true;
    play.replaceChildren(icon('pause'), ' ', t('pause'));
    players.forEach((video, i) => { if (position < duration(i)) start(video); });
    animation = requestAnimationFrame(tick);
  }
  const play = button(t('play'), toggle);
  play.replaceChildren(icon('play'), ' ', t('play'));
  const speed = el('select');
  speed.setAttribute('aria-label', t('speed'));
  const rate = players[0].playbackRate;
  for (const value of [...new Set([0.5, 1, 2, rate])].sort((a, b) => a - b)) speed.add(new Option(number(value) + '×', value, false, value === rate));
  speed.onchange = () => players.forEach(video => { video.playbackRate = Number(speed.value); });
  seek.oninput = () => move(Number(seek.value));
  controls.append(play, seek, readout, speed);
  container.append(controls);
  tracks.forEach((track, i) => {
    track.element.setAttribute('aria-labelledby', 'comparison-position-' + (i ? 'b' : 'a'));
    container.append(track.element);
  });
  players.forEach(video => video.addEventListener('durationchange', layout, {signal}));
  layout();
  if (review) {
    const [left, right] = players;
    right.playbackRate = rate;
    function align() {
      right.currentTime = Number.isFinite(right.duration) ? Math.min(left.currentTime, right.duration) : left.currentTime;
      position = left.currentTime;
      paint();
    }
    right.addEventListener('loadedmetadata', align, {signal});
    left.addEventListener('seeking', align, {signal});
    align();
    if (!left.paused) toggle();
    signal.addEventListener('abort', () => {
      playing = false;
      cancelAnimationFrame(animation);
      right.pause();
    }, {once: true});
  } else signal.addEventListener('abort', pause, {once: true});
  return toggle;
}
