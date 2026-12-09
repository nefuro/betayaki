import {orderLabel} from './browse-order.js';
import {t} from './i18n.js';
export {default as FILTER_NAME_KEYS} from './filter-name-keys.json' with {type: 'json'};

const order = ('kind subject folder root reviewed passed outcome flag noflag reason missing status tag polarity model lora steps cfg ' +
  'sampler scheduler size seed method preset asset day offset_minutes source_tag source_model source_lora ' +
  'raw_key raw_value cohort template_name template facet value changed pair condition parent attribute q').split(' ');

export function filterLabels(query, marks) {
  const params = new URLSearchParams(query);
  return order.filter(key => params.has(key)).map(key => {
    const value = params.get(key);
    let label;
    switch (key) {
      case 'kind': case 'status': label = t(value); break;
      case 'subject': case 'folder': label = value; break;
      case 'reason': label = marks.find(mark => mark.code === value)?.label || value; break;
      case 'reviewed': label = t(value === 'yes' ? 'reviewed' : 'pending'); break;
      case 'outcome': label = t(value === 'reject' ? 'rejected' : value); break;
      case 'flag': label = t('unfitOnly'); break;
      case 'noflag': label = t('hideUnfit'); break;
      case 'passed': label = t(value === '1' ? 'pass' : 'fail'); break;
      case 'missing': label = t(value === 'include' ? 'includeMissing' : 'missing'); break;
      case 'polarity': label = t(value === '1' ? 'negative_tag' : 'tag'); break;
      case 'cohort': label = t(value === 'conditions' ? 'conditionsScope' : 'independent'); break;
      case 'q': label = '“' + value + '”'; break;
      default: label = t('filterPart', {title: t(key), value});
    }
    return [key, label];
  });
}

export function filterName(query, marks, limit = 60) {
  const parts = filterLabels(query, marks).map(([,label]) => label);
  const params = new URLSearchParams(query);
  if (params.has('sort')) parts.unshift(orderLabel(params.get('sort'), params.get('dir')));
  const description = parts.join(' · ') || t('all');
  const chars = Array.from(description);
  return chars.length <= limit ? description : chars.slice(0, limit - 1).join('').replace(/[ ·]+$/, '') + '…';
}
