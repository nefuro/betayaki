import {t} from './i18n.js';
import {button, el, toast} from './ui.js';

export function trackStage(item, stage, signal) {
  stage.classList.add('track-stage');
  const media = el('audio');
  media.controls = true;
  media.preload = 'metadata';
  media.src = item.media_url;
  signal.addEventListener('abort', () => media.pause(), {once:true});
  stage.append(el('h2', item.relpath.split('/').pop(), 'path'), media);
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
    section.append(el('h3', t('lyrics')), copy, el('pre', lyrics));
    stage.append(section);
  }
  return {media};
}
