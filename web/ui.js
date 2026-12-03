import {t} from './i18n.js';

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function link(label, href) {
  const a = el('a', label);
  a.href = href;
  return a;
}
export function hash(page, params) {
  const search = new URLSearchParams(params).toString();
  return '#' + page + (search ? '?' + search : '');
}
export function badge(verdict) {
  return verdict == null ? el('span', t('pending'), 'badge') :
    verdict.passed ? el('span', t('pass'), 'badge pass') : el('span', t('fail'), 'badge fail');
}
