import {t} from './i18n.js';
import {button, clock, el, icon, number, toast} from './ui.js';
import {draw, loadPeaks} from './waveform.js';

export function trackStage(item, stage, signal, hooks = {}) {
  stage.classList.add('track-stage');
  const media = el('audio');
  media.hidden = true;
  media.preload = 'metadata';
  media.src = item.media_url;
  const wave = el('div', null, 'waveform');
  const canvas = el('canvas');
  const head = el('div', null, 'playhead');
  wave.append(canvas, head);
  const seek = el('input', null, 'track-seek');
  seek.type = 'range';
  seek.min = 0;
  seek.step = 'any';
  seek.setAttribute('aria-label', t('seek'));
  const controls = el('div', null, 'row track-transport');
  const play = button('', toggle);
  const readout = el('output');
  const loop = button(t('loop'), toggleLoop, '/');
  loop.setAttribute('aria-pressed', 'false');
  const rates = [0.5, 1, 1.5, 2];
  const speed = el('select');
  speed.setAttribute('aria-label', t('speed'));
  for (const rate of rates) speed.add(new Option(number(rate) + '×', rate, false, rate === 1));
  speed.onchange = () => { media.playbackRate = Number(speed.value); };
  controls.append(play, button(t('back5'), () => seekBy(-5), ','), button(t('forward5'), () => seekBy(5), '.'),
    readout, loop, speed, el('kbd', '['), el('kbd', ']'));
  const list = el('ol', null, 'pins');
  list.setAttribute('aria-label', t('pins'));
  list.tabIndex = -1;
  list.hidden = true;
  list.addEventListener('blur', () => { list.hidden = !list.childElementCount; }, {signal});
  const status = el('p', null, 'hint');
  status.setAttribute('role', 'status');
  status.hidden = true;
  const audioError = el('p', t('audioUnavailable'), 'hint');
  audioError.setAttribute('role', 'alert');
  audioError.hidden = true;
  media.addEventListener('error', () => { audioError.hidden = false; }, {signal});
  function waveformUnavailable() {
    status.textContent = t('waveformUnavailable');
    status.hidden = false;
  }
  stage.append(el('h2', item.relpath.split('/').pop(), 'path'), wave, seek, controls, status, audioError,
    el('p', t('pinHint'), 'hint'), list, media);

  let data;
  let pins = [];
  let frame;
  function length() {
    return Number.isFinite(media.duration) && media.duration > 0 ? media.duration : item.duration_s || 0;
  }
  function fraction(time) {
    return length() ? Math.min(1, time / length()) : 0;
  }
  function paint() {
    const now = media.currentTime;
    const progress = fraction(now);
    head.style.setProperty('--at', progress);
    seek.value = now;
    readout.value = t('trackTime', {time:clock(now), total:clock(length())});
    draw(canvas, data, progress);
  }
  function layout() {
    seek.max = length();
    for (const {tick, position} of pins) tick.style.setProperty('--at', fraction(position));
    paint();
  }
  function move(seconds) {
    media.currentTime = Math.max(0, Math.min(seconds, length()));
    paint();
  }
  function seekBy(seconds) {
    move(media.currentTime + seconds);
  }
  function scrub(e) {
    const rect = wave.getBoundingClientRect();
    move((e.clientX - rect.left) * length() / rect.width);
  }
  wave.onpointerdown = e => {
    if (!e.isPrimary || e.button || e.target.closest('.pin')) return;
    wave.setPointerCapture(e.pointerId);
    scrub(e);
  };
  wave.onpointermove = e => {
    if (wave.hasPointerCapture(e.pointerId)) scrub(e);
  };
  seek.oninput = () => move(Number(seek.value));
  function toggle() {
    if (!media.paused) media.pause();
    else media.play().catch(error => {
      if (!signal.aborted && error.name !== 'AbortError') toast(t('error'));
    });
  }
  function toggleLoop() {
    media.loop = !media.loop;
    loop.setAttribute('aria-pressed', String(media.loop));
  }
  function stepSpeed(direction) {
    const index = rates.indexOf(media.playbackRate);
    media.playbackRate = rates[Math.min(rates.length - 1, Math.max(0, index + direction))];
    speed.value = media.playbackRate;
  }
  function setPins(entries) {
    for (const {tick} of pins) tick.remove();
    pins = [];
    list.replaceChildren();
    list.hidden = !entries.length;
    for (const [index, pin] of entries.entries()) {
      const position = pin.position_s;
      const time = clock(position);
      const jump = () => move(position);
      const tick = button('', jump);
      tick.className = 'pin ' + pin.polarity;
      tick.title = pin.label + ' · ' + time;
      tick.setAttribute('aria-label', tick.title);
      tick.style.setProperty('--at', fraction(position));
      wave.append(tick);
      pins.push({tick, position});
      const row = el('li');
      const at = button(time, jump);
      at.setAttribute('aria-label', t('seekTo', {time}));
      const remove = button('×', () => {
        hooks.onUnpin?.(pin);
        const next = list.children[index] || list.lastElementChild;
        if (next) next.lastElementChild.focus();
        else {
          list.hidden = false;
          list.focus();
        }
      });
      remove.setAttribute('aria-label', t('removePin', {time}));
      row.append(at, el('span', pin.label, 'mark ' + pin.polarity), remove);
      list.append(row);
    }
  }
  function tick() {
    paint();
    if (!media.paused) frame = requestAnimationFrame(tick);
  }
  function syncPlayback() {
    cancelAnimationFrame(frame);
    const action = media.paused ? 'play' : 'pause';
    play.replaceChildren(icon(action), ' ', t(action), ' ', el('kbd', t('spaceKey')));
    tick();
  }
  for (const event of ['play', 'pause', 'ended']) media.addEventListener(event, syncPlayback, {signal});
  for (const event of ['loadedmetadata', 'durationchange']) media.addEventListener(event, layout, {signal});
  for (const event of ['timeupdate', 'seeked', 'seeking']) media.addEventListener(event, paint, {signal});
  function resizeCanvas() {
    canvas.width = Math.round(wave.clientWidth * devicePixelRatio);
    canvas.height = Math.round(wave.clientHeight * devicePixelRatio);
    paint();
  }
  function watchResolution() {
    const query = matchMedia(`(resolution: ${devicePixelRatio}dppx)`);
    query.addEventListener('change', () => {
      resizeCanvas();
      watchResolution();
    }, {once:true, signal});
  }
  watchResolution();
  const observer = new ResizeObserver(resizeCanvas);
  observer.observe(wave);
  matchMedia('(prefers-color-scheme: light)').addEventListener('change', paint, {signal});
  signal.addEventListener('abort', () => {
    media.pause();
    cancelAnimationFrame(frame);
    observer.disconnect();
  }, {once:true});
  layout();
  syncPlayback();
  if ((item.file_size ?? 0) <= 150 * 1024 * 1024 && (item.duration_s ?? 0) <= 30 * 60) {
    loadPeaks(item.media_url, signal).then(result => {
      if (signal.aborted) return;
      data = result;
      paint();
    }).catch(() => {
      if (!signal.aborted) waveformUnavailable();
    });
  } else waveformUnavailable();
  const lyrics = item.recipe?.lyrics;
  if (lyrics) {
    const section = el('section', null, 'track-lyrics');
    const copy = button(t('copy'), async () => {
      try {
        await navigator.clipboard.writeText(lyrics);
        toast(t('copied'));
      } catch {
        toast(t('copyFailed'));
      }
    });
    const pre = el('pre');
    for (const line of lyrics.split('\n')) {
      if (pre.childNodes.length) pre.append('\n');
      pre.append(el('span', line, /^\s*\[[^\]]*\]\s*$/.test(line) ? 'lyric-section' : ''));
    }
    section.append(el('h3', t('lyrics')), copy, pre);
    stage.append(section);
  }
  const time = () => Math.min(media.currentTime, item.duration_s ?? Infinity);
  return {media, toggle, seekBy, toggleLoop, stepSpeed, time, setPins};
}
