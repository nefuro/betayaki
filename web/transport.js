import {t} from './i18n.js';
import {button, el, number, toast} from './ui.js';
import {timeline} from './timeline.js';

export function transport(container, items, facets, signal) {
  const sides = el('div', null, 'compare-players');
  const controls = el('div', null, 'transport');
  const seek = el('input');
  seek.type = 'range';
  seek.min = seek.value = 0;
  seek.step = 'any';
  seek.setAttribute('aria-label', t('seek'));
  const readout = el('output');
  let playing = false;
  let animation = 0;
  let position = 0;
  let extent = 0;
  const players = items.map((item, i) => {
    const side = el('section');
    const media = el('video');
    media.src = item.media_url;
    media.preload = 'auto';
    media.muted = true;
    media.playsInline = true;
    const sound = button(t('unmute'), () => {
      media.muted = !media.muted;
      sound.textContent = media.muted ? t('unmute') : t('mute');
    });
    const head = el('div', null, 'row');
    head.append(el('h2', t(i ? 'right' : 'left') + ' · ' + item.relpath), sound);
    side.append(head, media);
    sides.append(side);
    return media;
  });
  const tracks = items.map(item => timeline(item, facets, move));
  function duration(i) {
    return Number.isFinite(players[i].duration) ? players[i].duration : (items[i].duration_s || tracks[i].duration);
  }
  function paint() {
    seek.value = position;
    readout.value = t('playTime', {time: number(Math.round(position * 10) / 10), total: number(extent)});
    tracks.forEach(track => track.update(position));
  }
  function layout() {
    extent = Math.max(...players.map((_, i) => duration(i)));
    seek.max = extent;
    tracks.forEach((track, i) => track.layout(duration(i), extent));
    paint();
  }
  function pause() {
    playing = false;
    cancelAnimationFrame(animation);
    players.forEach(video => video.pause());
    play.textContent = t('play');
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
    const master = duration(0) >= duration(1) ? 0 : 1;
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
      if (playing && error.name !== 'AbortError') { pause(); toast(t('error')); }
    });
  }
  function toggle() {
    if (playing) { pause(); return; }
    if (!extent) return;
    if (position >= extent) move(0);
    playing = true;
    play.textContent = t('pause');
    players.forEach((video, i) => { if (position < duration(i)) start(video); });
    animation = requestAnimationFrame(tick);
  }
  const play = button(t('play'), toggle);
  const speed = el('select');
  speed.setAttribute('aria-label', t('speed'));
  for (const value of [0.5, 1, 2]) speed.add(new Option(number(value) + '×', value, false, value === 1));
  speed.onchange = () => players.forEach(video => { video.playbackRate = Number(speed.value); });
  seek.oninput = () => move(Number(seek.value));
  controls.append(play, seek, readout, speed);
  container.append(sides, controls);
  tracks.forEach((track, i) => {
    track.element.setAttribute('aria-label', t(i ? 'right' : 'left'));
    container.append(track.element);
    players[i].addEventListener('durationchange', layout, {signal});
  });
  layout();
  signal.addEventListener('abort', pause, {once: true});
  return toggle;
}
