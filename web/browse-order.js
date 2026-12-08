import {definitions, get} from './prefs.js';
import {t} from './i18n.js';

export const keys = definitions.browseOrder.values
  .filter(value => value.endsWith('-asc')).map(value => value.split('-')[0]);
export const defaultDirection = key => ['name', 'path'].includes(key) ? 'asc' : 'desc';
export const arrow = dir => dir === 'asc' ? '↑' : '↓';
export const orderLabel = (key, dir) => t(`sort_${key}`) + ' ' + arrow(dir);

export function writeOrder(params, key, dir) {
  params.delete('sort');
  params.delete('dir');
  if (key !== 'added' || dir !== 'desc') {
    params.set('sort', key);
    params.set('dir', dir);
  }
}

export function normalizeOrder(params, remember) {
  let key = params.get('sort') ?? 'added';
  let dir = params.get('dir') ?? defaultDirection(key);
  if (remember && !params.has('saved') && !params.has('sort') && !params.has('dir')) {
    [key, dir] = get('browseOrder').split('-');
  }
  if (!keys.includes(key) || !['asc', 'desc'].includes(dir)) [key, dir] = ['added', 'desc'];
  writeOrder(params, key, dir);
}
